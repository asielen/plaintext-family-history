#!/usr/bin/env python3
"""
fha serve - the localhost workbench (plan 17, Wave 3).

A human-started, foreground, 127.0.0.1-only web front door onto a family
archive. It serves the linked (unredacted) `fha site` build over HTTP and adds
an editing layer whose every button is a documented `fha` command, run
in-process and echoed after each apply (the parity rule made visible).

Guardrails restated (plan 17):
  - Parity: every button = one `fha` command; the CLI equivalent is echoed.
  - Front door: serve owns no state; `fha site` never depends on it; kill it and
    the archive is unchanged. The ONLY thing serve writes outside the record
    tree it mutates through the engines is its disposable snapshot under
    `.cache/serve/` (SPEC 5.6 disposability).
  - Not a daemon: foreground, 127.0.0.1 only, no auth, no network, no watching.
  - Human gate: every write is dry-run-preview -> explicit confirm, through the
    Result engines. The server defaults dry_run to true unless a POST explicitly
    says {"dry_run": false} (defense in depth behind the JS two-step). One
    exception rides in through `gather_together`'s `cooccur.run_cooccur` call
    (#48): carrying an older archive's `.cache/cooccur_dismissed.json` forward
    to its durable home needs no confirm (it decides nothing a human has not
    already decided), but it is never silent either - it prints to this
    foreground server's own console the moment it happens.
  - Mechanical/generative boundary: serve never reads evidence to draft anything.
    Stage B stays with the AI skills.

Import exception (the tools-never-import-tools rule): serve.py is a FRONT DOOR
like fha.py, NOT an engine module. It is sanctioned to import the tool engines
(person, claim, source, confirm, process, capture, find, index, cooccur, xref)
and drive their run_* functions in-process. The rule that binds engine modules
does not bind dispatchers. site.py is loaded by path under a private name
(`fha_site`) exactly as fha.py does, because its stem shadows stdlib `site`.

Security is the whole trust boundary (there is no auth by design). See
`run_serve_preflight` and the `_Handler` methods; the invariants are:
  1. bind 127.0.0.1 only;  2. Host-header allowlist on every request;
  3. per-process CSRF token compared with hmac.compare_digest on every POST;
  4. canonical-path confinement (resolve + is_relative_to) on snapshot files,
     /root/ aliases, /api/open, /api/upload, and the `process.file` /api/run
     arg (`capture.path` is deliberately UNconfined - see _verb_capture_path);
  5. no-store + nosniff headers;  6. one global mutation lock held across
     mutate -> reindex -> snapshot-invalidate;  7. no state outside .cache/serve/.

Code map:
  _load_site_module         - import tools/site.py under a private name
  run_serve_preflight       - engine: archive/jinja/index/port checks -> Result
  ServeState                - shared per-process state (config, token, lock, dirs)
  _memoized / _MEMO_TTL     - generic short-TTL cache for the render-time
                              memos below, guarded by state._memo_lock (NOT the
                              mutation lock - see _memoized's docstring)
  snapshot_is_stale / ensure_snapshot / invalidate_snapshot - refresh-on-use;
                              the rebuild runs on a background thread
                              (_build_loop / _build_once) into the folder not
                              on show; _build_snapshot_pages is the build hook
  _cached_review_data       - the review queue, kept until the next write
  _cached_review_count / _cached_inbox_count / _counts - the servebar counts
  _review_page              - one page of /review (next/previous links)
  _add_other_records        - what other records say, for the facts on one page
  gather_pairs / gather_pairs_of - /review/pairs: person by person, or one
                              person's (or one fact's) pairs
  gather_together / _cached_together - /review/together, kept until the next write
  _workbench_context        - the bar/CSRF/counts of a page serve draws itself
  _fill_page                - the same, put into a built page as it is sent
  gather_review / gather_inbox - the two serve-rendered pages' data
  VERBS + _verb_*           - the /api/run parity table (the one mutation door)
  _asked_on_the_page        - a claim refused with a question: the tick box for a
                              death, else the likeliest part for each person
  _parts_given              - who is who, as the page sends it, read as --role is
  _turn_for                 - the archive and the mutation lock for one action,
                              and the line that says what it waits for
  run_api_pickfile          - /api/pickfile: native OS file-picker, returns the
                              chosen path only (a browser page cannot read one)
  _reindex_after            - post-write reindex policy (upsert vs full)
  _ThreadTee                - per-thread stdout/stderr router (process.py's
                              prints, captured without racing concurrent GETs)
  _Handler                  - the http.server request handler (routes + security)
  _cmd_serve / register     - the serving loop and CLI wiring
"""

from __future__ import annotations

import argparse
import functools
import contextlib
import dataclasses
import datetime
import hmac
import io
from html import escape as html_escape
import json
import mimetypes
import os
import re
import secrets
import shutil
import socket
import sqlite3
import sys
import threading
import time
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

sys.path.insert(0, str(Path(__file__).parent))

from _lib import (  # noqa: E402
    scan_caches_read_only,
    configure_utf8_stdout,
    cooccur_dismissed_paths,
    ASSET_ROOT_ALIASES,
    claim_role_lines,
    event_role_gaps,
    is_valid_id,
    EXIT_CLEAN,
    EXIT_FAILURE,
    FhaConfigError,
    fmt_id_display,
    index_has_our_rules,
    index_person_survivor,
    is_working_copy,
    load_fha_yaml,
    load_site_module,
    LOG_ENTRY_NO_SECTION,
    LOG_ENTRY_NOT_FOUND,
    LOG_ENTRY_PARTIAL,
    LOG_ENTRY_SPANS,
    manifest_diff,
    manifest_has_changed,
    normalize_id,
    open_index_db,
    pip_command,
    read_text_exact,
    reapply_newline,
    records_already_checked,
    resolve_path,
    resolve_root_arg,
    Result,
    VENDOR_DIR,
    write_text_exact_atomic,
    yaml_inline,
    RELATIONSHIP_NATURES,
    SOCIAL_TIE_SUBTYPES,
    claim_person_pids,
    claim_persons_with_roles,
    record_display_names,
    relationship_claim_records_tie,
    relationship_no_tie,
)
from _lib import (  # noqa: E402 - one long run at a time
    heavy_run_busy_text, heavy_run_lock_or_busy, heavy_run_lock_or_refusal)
from _lib import (  # noqa: E402 - a look at the lock file, never taking it
    _heavy_run_read, _heavy_run_stale_reason, heavy_run_lock_path)

configure_utf8_stdout()

# The engines serve drives in-process. Front-door imports (see module docstring).
import site_home  # noqa: E402 - the home page words, written the same way as `fha site home`
import site_css  # noqa: E402 - the owner's extra style sheets, linked on its pages too
import site_journal  # noqa: E402 - copying the pages on show, for a quick build
import site_own_pages  # noqa: E402 - his own pages kept outside notes
import site_sections  # noqa: E402 - page types for the workbench pages
import capture  # noqa: E402
import claim  # noqa: E402
import confirm  # noqa: E402
import cooccur  # noqa: E402
import find as find_mod  # noqa: E402
import index as index_mod  # noqa: E402
import person  # noqa: E402
import places as places_mod  # noqa: E402
import process as process_mod  # noqa: E402
import source as source_mod  # noqa: E402
import turns  # noqa: E402 - an action waits its turn, like a command that writes
import undo_log  # noqa: E402 - keeps what each action changes, for `fha undo`
import xref as xref_mod  # noqa: E402

try:
    import jinja2
except ImportError:  # pragma: no cover - preflight reports this plainly
    jinja2 = None

DEFAULT_PORT = 8765
_ASSET_ALIASES = ASSET_ROOT_ALIASES   # one shared constant with site.py's href writer
_MAX_UPLOAD_BYTES = 1 * 1024 * 1024 * 1024   # 1 GiB
_TEMPLATES_DIR = Path(__file__).parent / 'templates'


def _tool_files() -> dict[str, tuple[int, int]]:
    """Every tool file on disk with its time and size."""
    found = {}
    for path in Path(__file__).parent.glob('*.py'):
        try:
            st = path.stat()
        except OSError:
            continue
        found[path.name] = (st.st_mtime_ns, st.st_size)
    return found


_TOOL_FILES_AT_START = _tool_files()   # what this program was loaded from
_TOOLS_UPDATED_TEXT = ('The tools were updated while the workbench was running. '
                       'Press Ctrl+C in the window where `fha serve` runs, then '
                       'start `fha serve` again.')


def _tools_updated() -> bool:
    """Whether the tools on disk are other than the ones running here."""
    return _tool_files() != _TOOL_FILES_AT_START


_STREAM_CHUNK_SIZE = 64 * 1024   # 64 KiB - amortizes syscall overhead without
                                 # holding a large per-request buffer in RAM.


def _load_site_module():
    """Import tools/site.py under a private module name.

    Thin wrapper over the one canonical loader (`_lib.load_site_module`, which
    documents the stdlib `site` name-collision quirk); fha.py delegates to the
    same helper, so the workaround has exactly one home."""
    return load_site_module()


# ── Preflight ────────────────────────────────────────────────────────────────

def run_serve_preflight(archive_root: Path, *, port: int = DEFAULT_PORT) -> Result:
    """Check everything serve needs before binding a socket; return a Result.

    Testable engine half of `fha serve` (the serving loop is in `_cmd_serve`).
    `data` carries {'status', 'archive_root', 'port', 'fha_config',
    'index_built'}. Refusals name the fix (AGENTS.md next-step rule): missing
    jinja2, a busy port (EADDRINUSE), an unreadable config, working-copy mode.
    A missing/stale index is not a refusal - it is rebuilt here and reported
    in `index_built`, so the first page render is never blocked on it."""
    result = Result(data={'status': None, 'archive_root': str(archive_root),
                          'port': port, 'fha_config': None, 'index_built': False})
    if jinja2 is None:
        result.ok = False
        result.exit_code = EXIT_FAILURE
        result.data['status'] = 'no-jinja'
        result.add('error',
                   'fha serve needs Jinja2 to render pages. Install it with '
                   f'`{pip_command("jinja2")}`, then run `fha serve` again.',
                   next_step=pip_command('jinja2'))
        return result

    if is_working_copy(archive_root):
        # `fha site`'s own build treats working-copy mode as a clean, ok=True
        # warning (TOOLING §13d - the photo/document files are assumed
        # present elsewhere, not missing). `ensure_snapshot` only ever checks
        # `result.ok`, though, so if serve got this far it would stamp the
        # `.built` marker over a snapshot that was never actually written
        # (run_site returns zero pages here) - every workbench page then
        # 404s against an empty snapshot dir until the process is restarted.
        # Refusing here, before a socket is even bound, means the human
        # never reaches that broken, hard-to-diagnose state.
        result.ok = False
        result.exit_code = EXIT_FAILURE
        result.data['status'] = 'working-copy'
        result.add('error',
                   'fha serve is not available in working-copy mode - the photo '
                   'and document files are on the main machine, so the workbench '
                   'snapshot can never build here. Run `fha serve` on the main '
                   'machine instead.')
        return result

    try:
        fha_config = load_fha_yaml(archive_root, strict=True)
    except FhaConfigError as e:
        result.ok = False
        result.exit_code = EXIT_FAILURE
        result.data['status'] = 'bad-config'
        result.add('error', str(e))
        return result
    result.data['fha_config'] = fha_config

    # Bring the index up to date when absent/stale so the first render and the
    # review page have a query surface. open_index_db with strict=True returns
    # None on a missing or stale db. A stale one is caught up with a targeted
    # update; only an index that cannot be trusted at all (none, another
    # schema, other tools) is rebuilt whole (#699).
    conn = open_index_db(archive_root, ('persons', 'sources', 'claims'), strict=True)
    if conn is not None and not index_has_our_rules(conn):
        conn.close()
        conn = None
    if conn is None:
        # Starting up in a terminal, like any CLI command: wait its turn.
        with heavy_run_lock_or_refusal(archive_root, 'fha serve') as refused:
            if refused:      # Ctrl+C while waiting
                result.ok = False
                result.exit_code = EXIT_FAILURE
                result.data['status'] = 'stopped'
                result.add('error', refused)
                return result
            build = index_mod.update_index(archive_root, fha_config, changed=True)
        result.data['index_built'] = True
        if not build.ok:
            result.ok = False
            result.exit_code = EXIT_FAILURE
            result.data['status'] = 'index-failed'
            result.add('error',
                       'could not build the search index. Run `fha index` and read '
                       'its message, then try `fha serve` again.',
                       next_step='fha index')
            return result
    else:
        conn.close()

    # Is the port bindable? Probe on 127.0.0.1 only (never 0.0.0.0). Deliberately
    # WITHOUT SO_REUSEADDR: http.server's ThreadingHTTPServer binds with
    # allow_reuse_address=True, and on Windows a second SO_REUSEADDR socket can
    # bind a port another SO_REUSEADDR socket already holds - so a probe that set
    # it would fail to notice a serve window already listening. Port 0 means "any
    # free port" (tests), which always binds.
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        probe.bind(('127.0.0.1', port))
    except OSError:
        result.ok = False
        result.exit_code = EXIT_FAILURE
        result.data['status'] = 'port-busy'
        result.add('error',
                   f'port {port} is busy - close the other serve window or pass '
                   f'`--port {port + 1}`.',
                   next_step=f'fha serve --port {port + 1}')
        return result
    finally:
        probe.close()

    result.data['status'] = 'ok'
    result.add('info', f'serve preflight ok on 127.0.0.1:{port}')
    return result


# ── Shared per-process state ───────────────────────────────────────────────────

class ServeState:
    """Everything one serve process shares across request threads.

    The single `lock` serializes every mutation: a write, its reindex, and the
    snapshot invalidation all happen while one thread holds it (contract
    SS5.6). The page rebuild takes it only to check the index before it
    starts and to switch the pages over when it ends; the build itself runs
    on a background thread without it (`_build_once`), so a save is never
    kept waiting minutes behind a rebuild on a large archive. A write that
    lands during a build is counted (`write_gen`) and the pages it produced
    are known not to include it, so the next round builds again.

    `_memo_lock` is a SEPARATE, smaller lock guarding the short-TTL caches
    read on every page GET: the record-tree staleness probe (`_mtime_memo`)
    and the inbox count (`_inbox_count_memo`) - see `_memoized`'s docstring
    for why these are not just folded into `lock`. Each memo slot is
    `(monotonic_ts, value) | None`. The review queue has its own cache,
    `_review_memo`, kept until the next write (`_cached_review_data`)."""

    def __init__(self, archive_root: Path, fha_config: dict, port: int):
        self.archive_root = archive_root
        self.fha_config = fha_config
        self.port = port
        self.csrf_token = secrets.token_hex(16)
        # Which session built the pages on disk (`.built`, `.session`). Not
        # a secret, unlike the token, which is never written to disk.
        self.session_id = secrets.token_hex(8)
        self.lock = threading.Lock()
        # What each thread that he waits for is itself kept waiting by, for
        # the page to say (`_turn_for`, /api/waiting).
        self.waiting: dict[int, str] = {}
        self.site_mod = _load_site_module()
        # Two folders the pages are built into in turn (see `snapshot_dir`):
        # a rebuild writes into the one not being shown, so the pages already
        # built stay readable while a long rebuild runs. Which one is shown is
        # kept in `.cache/serve/current` so the next session finds them.
        serve_dir = archive_root / '.cache' / 'serve'
        self._snapshot_dirs = (serve_dir / 'site', serve_dir / 'site-b')
        self._current_pointer = serve_dir / 'current'
        self._current = 0
        try:
            if self._current_pointer.read_text(encoding='utf-8').strip() == 'site-b':
                self._current = 1
        except OSError:
            pass
        self.env = jinja2.Environment(
            loader=jinja2.FileSystemLoader(str(_TEMPLATES_DIR)),
            autoescape=jinja2.select_autoescape(['html']),
        )
        site_sections.install(self.env)
        self._memo_lock = threading.Lock()
        self._mtime_memo: tuple[float, tuple[float, dict]] | None = None   # `_input_times`
        self._inbox_count_memo: tuple[float, int] | None = None
        # #48: the path-set snapshot inputs were built from, captured right
        # after a successful rebuild (see `ensure_snapshot`) so `snapshot_is_
        # stale` can detect a DELETED record - nothing else's mtime moves
        # when a file disappears, so `_mtime_memo` alone cannot see one. None
        # until the first rebuild; `snapshot_is_stale` already treats a
        # missing `.built` marker as unconditionally stale before this is
        # ever consulted, so None here never needs its own special case.
        self._snapshot_manifest: dict[str, float] | None = None
        self._snapshot_newest = 0.0   # the newest time among them, folders included
        # Whether this session has built the pages on disk. Kept apart from
        # the `.built` marker, which every save deletes to force a rebuild:
        # while another long command holds the archive, the pages this
        # session built are still the ones to show (with a note).
        self.pages_built_this_session = False
        # Reindex work a save could not do because another long command held
        # the archive: (policy, the save's source_id and person flags). That
        # command may already have read the saved file, and then its index
        # looks fresh without the change, so this list, not the index's own
        # freshness check, is what makes sure it is done. Consumed by
        # `ensure_snapshot` once the lock is free, before the next rebuild.
        self.pending_reindex: list[tuple[str, dict]] = []
        # Guards the native file-picker dialog (/api/pickfile): one at a time,
        # never under the mutation `lock` - a dialog can sit open for minutes
        # and must not block writes or page renders while it does.
        self.pick_lock = threading.Lock()
        # The review queue, kept until serve writes something or what the
        # queue is read from changes (`_cached_review_data`): (key, data).
        self._review_memo: tuple[tuple, dict] | None = None
        self._review_compute_lock = threading.Lock()
        # The same for the people who keep appearing together (`_cached_together`).
        self._together_memo: tuple[tuple, dict] | None = None
        self._together_compute_lock = threading.Lock()
        # Counts every write serve makes (`invalidate_snapshot`), so a cache
        # or a build can tell whether a save landed since it started.
        self.write_gen = 0
        # The write count the pages on show were built from (None: not
        # built by this session).
        self._snapshot_write_gen: int | None = None
        # Background page builds (`ensure_snapshot`): one thread at a time.
        self._build_cond = threading.Condition()
        self._build_running = False
        self._build_started_at = 0.0
        self._build_started_mono = 0.0
        self._quick_restarts = 0      # in a row (`_MAX_QUICK_RESTARTS`)
        self._last_build_result: Result | None = None
        self._last_build_seconds: float | None = None
        # A build that failed, with what it was built from: (write count,
        # input listing, Result). While nothing has changed since, the
        # failure is shown instead of starting the same doomed build again
        # (`ensure_snapshot`); a change or a "Try again" clears it.
        self._failed_build: tuple[int, dict, Result] | None = None
        self._build_inputs: tuple[int, dict] | None = None
        # The index check and rebuild a page build starts with (step 1 of
        # `_build_once`). Clear while it runs, so /review and /inbox wait for
        # it rather than show a queue without the latest change; `index_lock`
        # is held over every index update serve runs, for the same reason.
        self._index_ready = threading.Event()
        self._index_ready.set()
        self.index_lock = threading.RLock()
        # Pages left by the previous session are shown at once while fresh
        # ones build (`_adopt_pages`). `snapshot_counts` is the review and
        # inbox counts of the pages on show, put in as a page is sent.
        self.pages_adopted = False
        self.snapshot_counts: tuple[int, int] | None = None
        self.snapshot_built_on = ''
        self._adopt_pages()

    @property
    def snapshot_dir(self) -> Path:
        """The folder the pages on show are served from."""
        return self._snapshot_dirs[self._current]

    @property
    def spare_snapshot_dir(self) -> Path:
        """The other folder: where a rebuild writes while pages are on show."""
        return self._snapshot_dirs[1 - self._current]

    @property
    def marker(self) -> Path:
        """`.built`: these pages are current. Every save deletes it."""
        return self.snapshot_dir / '.built'

    def _adopt_pages(self) -> None:
        """Take on the pages an earlier session finished building, if any.

        `.session` (written beside the pages by every finished build, and
        never deleted by a save) says they are whole, with their counts and
        the day they were built. With it, those pages can be shown at once,
        this session's values put in as they are sent (`_fill_page`), while a
        fresh build runs: on a large archive the workbench opens in seconds
        instead of after a full rebuild."""
        session_file = self.snapshot_dir / '.session'
        try:
            _session, counts, built_on = session_file.read_text(encoding='utf-8').splitlines()[:3]
        except (OSError, ValueError):
            return
        if not (self.snapshot_dir / 'index.html').is_file():
            return
        self.pages_adopted = True
        self.snapshot_built_on = built_on.strip()
        # Pages from tools that wrote the counts into them name none here.
        if re.fullmatch(r'\d+ \d+', counts):
            review, inbox = counts.split()
            self.snapshot_counts = (int(review), int(inbox))

    @property
    def site_title(self) -> str:
        site_cfg = self.fha_config.get('site') if isinstance(self.fha_config.get('site'), dict) else {}
        return (str(site_cfg.get('archive_name')
                    or self.fha_config.get('archive_name') or '').strip()
                or 'Family History Archive')


# ── Snapshot: refresh-on-use, no watcher ───────────────────────────────────────

# Record trees whose mtimes decide snapshot staleness. Never the photos/documents
# roots (those can be huge and never change the rendered HTML structure enough to
# matter for a private preview).
_SNAPSHOT_INPUTS = ('sources', 'people', 'events', 'places', 'notes')


def _input_times_under(base: Path, key: str) -> tuple[float, dict[str, float]]:
    """(newest time of every file and folder under `base`, {path: time} of its
    files), the paths written from the archive's root, where `base` is `key`.
    (0.0, {}) when `base` is absent.

    One `os.scandir` listing answers both. On Windows it carries each file's
    time, so no file is asked for by itself: with 163,000 record files those
    questions took most of a minute. A folder's own time (a file added, removed
    or swapped in) is still asked for, since the listing above it may hold an
    old one; there are far fewer folders than files.

    The files are those `os.walk` gives: a linked folder is not entered, a
    folder that will not open is left out whole, and a file that cannot be read
    (a link to nothing, one deleted meanwhile) does not count."""
    newest, times = 0.0, {}
    folders = [(os.fspath(base), key)]
    while folders:
        folder, name = folders.pop()
        files, inside = [], []
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    try:
                        is_dir = entry.is_dir()
                    except OSError:
                        is_dir = False
                    if not is_dir:
                        files.append(entry)
                    elif not entry.is_symlink():
                        inside.append((entry.path, f'{name}/{entry.name}'))
        except OSError:
            continue
        folders.extend(inside)
        try:
            newest = max(newest, os.stat(folder).st_mtime)
        except OSError:
            pass
        for entry in files:
            try:
                times[f'{name}/{entry.name}'] = entry.stat().st_mtime
            except OSError:
                pass
    return max(newest, max(times.values(), default=0.0)), times


def _input_times(state: ServeState) -> tuple[float, dict[str, float]]:
    """(newest time, {path: time}) of everything the workbench pages are built
    from: the record trees, design/, fha.yaml, the index and the photo catalog.

    `snapshot_is_stale` needs both. The newest time notices a change in place,
    and an entry added to a folder. The list notices a DELETED file (#48),
    which makes nothing else newer; it is kept with the pages built from it
    (`state._snapshot_manifest`), in memory only.

    Only these small trees are listed (contract SS2); the photos/documents
    ASSET roots never are (could be huge; irrelevant to page HTML structure).
    `.cache/photos.sqlite` is a single stat: the workbench renders photo
    strips, portraits, and captions straight from it, so a `fha photoindex
    scan`/`tag-person`/`set-summary` run while serve stays open must mark the
    snapshot stale exactly like an edited record does. The design package
    installs under .fha/design/ (uncluttered archive root) and older flat
    archives keep it at design/; both are listed file by file, so that editing
    custom.css marks the snapshot stale either way."""
    root = state.archive_root
    newest, times = 0.0, {}
    for name in (*_SNAPSHOT_INPUTS, 'design', f'{VENDOR_DIR}/design'):
        newest_here, times_here = _input_times_under(root / name, name)
        newest = max(newest, newest_here)
        times.update(times_here)
    for name in ('fha.yaml', '.cache/index.sqlite', '.cache/photos.sqlite'):
        try:
            times[name] = os.stat(root / name).st_mtime
        except OSError:
            continue
        newest = max(newest, times[name])
    for path in site_own_pages.files_elsewhere(root):     # his own pages (SPEC §12.5)
        try:
            times[str(path)] = os.stat(path).st_mtime
        except OSError:
            continue
        newest = max(newest, times[str(path)])
    return newest, times


# TTL for the small render-time memos below (staleness probes + the inbox
# count; the review queue has its own cache, `_cached_review_data`). A page
# GET can land seconds after a hand-edit made outside serve (a text editor
# save, a git checkout) - the memo trades that gap for collapsing every
# request within the window onto one real recompute. 1.0s
# was picked to sit comfortably under a human's click-to-click cadence: a
# reload right after your own edit still shows it (that path also goes
# through `invalidate_snapshot`, which drops the memo immediately and does
# not wait out the TTL at all - see below); the TTL only covers an edit made
# by something OTHER than this serve session.
_MEMO_TTL = 1.0


def _memoized(state: ServeState, attr: str, compute) -> object:
    """Generic TTL memo shared by the staleness probes and the inbox count
    (`_input_times_cached`, `_cached_inbox_count`). `attr` names one of
    ServeState's `_*_memo` slots (each `(monotonic_ts, value) | None`); `compute` is called with no
    arguments on a cache miss.

    Why `state._memo_lock` and not `state.lock`: `state.lock` is held for an
    entire mutate -> reindex -> snapshot-invalidate sequence (an engine call,
    a full index rebuild - potentially seconds). These memos are read on
    EVERY GET, including ones that never touch a mutation; routing them
    through `state.lock` would stall every concurrent page render behind
    whatever POST happens to be mid-write, for no benefit (nothing here
    conflicts with a write - the memo is read-mostly derived data, not the
    write path itself). `_memo_lock` is only ever held for the length of one
    dict/tuple read or one write-back, NEVER around `compute()` - so the
    worst a race at the exact TTL boundary can cost is a duplicate
    recompute (two threads both miss the cache and both walk/query), never a
    torn read of a half-written memo tuple."""
    with state._memo_lock:
        cached = getattr(state, attr)
        now = time.monotonic()
        if cached is not None and (now - cached[0]) < _MEMO_TTL:
            return cached[1]
    value = compute()
    with state._memo_lock:
        setattr(state, attr, (time.monotonic(), value))
    return value


def _input_times_cached(state: ServeState) -> tuple[float, dict[str, float]]:
    """Memoized `_input_times` (see `_memoized`/`_MEMO_TTL`): one listing for
    everything a page request asks, shared by every thread. Without it
    `ensure_snapshot` would list the record folders again just inside the lock,
    for its double-check."""
    return _memoized(state, '_mtime_memo', lambda: _input_times(state))


def snapshot_is_stale(state: ServeState) -> bool:
    """True when the snapshot is missing, older than the newest record input,
    built by a DIFFERENT serve process, or the #48 path manifest disagrees
    with a fresh listing. The session check matters because the path
    manifest is kept in memory only: a record deleted while serve was closed
    would otherwise go unseen. The marker records which session built it; a
    marker from another session is always stale.

    #48: the newest time is ADDITIVE with the manifest check (both from one
    listing, `_input_times`), never replaced by it - a DELETED record never raises
    any remaining file's mtime, so the watermark alone would keep serving a
    snapshot built from a source that no longer exists. `state.
    _snapshot_manifest` is None only before the very first rebuild, when
    `state.marker.exists()` is already False and this never gets that far.

    A snapshot built on an earlier day is stale too: the home page's "This
    week in the family" counts from the day it was built, so a workbench
    left open overnight would otherwise show yesterday's week.
    """
    if not state.marker.exists():
        return True
    try:
        built = state.marker.stat().st_mtime
        marker_session = state.marker.read_text(encoding='utf-8').splitlines()[0].strip()
    except (OSError, IndexError):
        return True
    if marker_session != state.session_id:
        return True
    # A save that landed while these pages were being built is not in them
    # (the build runs beside saves - see `ensure_snapshot`).
    if state._snapshot_write_gen is not None and state._snapshot_write_gen != state.write_gen:
        return True
    if datetime.date.fromtimestamp(built) != datetime.date.today():
        return True
    # Newer than the pages, and than anything they were built from: a record
    # a wrong clock dated in the future stays newer than every build, and
    # the listing sees each change to it.
    newest, current_manifest = _input_times_cached(state)
    return newest > max(built, state._snapshot_newest) or manifest_has_changed(
        manifest_diff(state._snapshot_manifest, current_manifest))


def invalidate_snapshot(state: ServeState) -> None:
    """Delete the build marker so the next page GET rebuilds, and drop every
    render-time memo (the staleness probe, the review queue, the list of people
    who appear together and the inbox count), and count the write (`state.write_gen`), so
    a build that was running when it landed is known not to include it.
    Every write path serve has comes through here: /api/run, /api/upload and
    /api/reindex. Caller holds the lock.

    Dropping the memos here (rather than letting the TTL expire on its own)
    matters for a write SERVE ITSELF just made: the record is already on disk
    by the time this runs, and the human who just clicked Apply expects the
    very next page load to reflect it - not up to `_MEMO_TTL` seconds of
    staleness on top of a change they just watched happen."""
    try:
        state.marker.unlink()
    except FileNotFoundError:
        pass
    state.write_gen += 1
    with state._memo_lock:
        state._mtime_memo = None
        state._review_memo = None
        state._together_memo = None
        state._inbox_count_memo = None


# How long a page request waits for a page rebuild to finish before it shows
# the pages it already has. A small archive rebuilds in a few seconds, well
# inside this, so every page after a save is fresh exactly as before; a large
# one (minutes) shows the pages it has, with a note, while the build runs on.
_BUILD_WAIT_SECONDS = 20.0
# Once a build has taken longer than this, later page requests do not wait
# for the next one at all: waiting 20 seconds for a build known to take ten
# minutes would only add 20 seconds to every page after every save.
_SLOW_BUILD_SECONDS = 20.0
# A build that ends with the pages already out of date again (a save landed
# while it ran) starts over at once, but not forever.
_MAX_BUILDS_PER_RUN = 3


def ensure_snapshot(state: ServeState, wait: float | None = None, *,
                    retry: bool = False) -> Result | None:
    """Bring the workbench pages up to date if they are stale. Cheap when
    they are fresh (a scandir staleness probe, then `None` - the common case,
    so most callers need not thread anything through their hot path).

    The rebuild runs on a background thread (`_build_loop`). The caller waits
    for it up to `wait` seconds (default `_BUILD_WAIT_SECONDS`, or none at
    all once a build has proved slow - `_build_wait`). A small archive's
    build finishes well inside that, so the caller gets the build's Result
    exactly as before. On a large archive, where a full rebuild takes
    minutes, the caller gets a Result with status 'building' instead and
    shows the pages it already has with a note (`_snapshot_building`); the
    build carries on and the next page load after it finishes is fresh.

    Returns the `run_site` `Result` whenever a rebuild was actually
    attempted and finished, so a caller CAN tell success from a
    refusal/zero-pages outcome and refuse the request instead of silently
    serving whatever snapshot files are still sitting on disk from an
    earlier, now-stale build (P2 codex finding, round 6, PR #30 - a genuine
    `run_site` failure, e.g. `fha.yaml` edited into a bad state mid-session,
    used to just fall through here with no signal at all).

    `run_serve_preflight` already refuses to start `fha serve` at all in
    working-copy mode - but the archive can transition into that mode
    DURING a long-running serve session (a `WORKING_COPY` marker dropped in
    while the process is up), and `run_site` reports that case as `ok=True`
    with zero pages written (TOOLING §13d: a clean warning, not a failure,
    for `fha site`'s own CLI). Checking `result.data['status']` here too -
    not just `result.ok` - means the `.built` marker is never stamped over a
    snapshot that was never actually written; without this, every workbench
    page would 404 against an empty snapshot dir until the process restarts.
    Callers apply the same `status != 'working-copy'` check to the returned
    Result before trusting it to serve, for the identical reason.

    A build that FAILED is kept with what it was built from
    (`state._failed_build`): until serve writes something or an input
    changes, every request gets that failure back, and no new build starts.
    `retry=True` (the "Try again" link on the failure page) starts one anyway."""
    if not snapshot_is_stale(state) and not state.pending_reindex:
        return None
    if wait is None:
        wait = _build_wait(state)
    with state._build_cond:
        failed = state._failed_build
        if failed is not None and not state._build_running:
            if (not retry and failed[0] == state.write_gen
                    and failed[1] == _input_times_cached(state)[1]):
                # The last build failed and nothing has changed since: show
                # why, rather than start the same build again on every reload.
                return failed[2]
            state._failed_build = None
        if not state._build_running:
            # Page requests read the index once this build has checked it.
            state._index_ready.clear()
            state._build_running = True
            state._build_started_at = time.time()
            state._build_started_mono = time.monotonic()
            threading.Thread(target=_build_loop, args=(state,), daemon=True,
                             name='fha-serve-build').start()
        # Counted from when the build started, not from this request: once a
        # build has run past the wait, every request is answered at once
        # instead of each waiting its own `wait` seconds.
        deadline = state._build_started_mono + wait
        while state._build_running:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return Result(ok=True, exit_code=EXIT_CLEAN, data={
                    'status': 'building', 'started': state._build_started_at})
            state._build_cond.wait(remaining)
        return state._last_build_result


def _build_wait(state: ServeState) -> float:
    """How long a page request waits for a rebuild (see the constants)."""
    last = state._last_build_seconds
    if last is not None and last > _SLOW_BUILD_SECONDS:
        return 0.0
    return _BUILD_WAIT_SECONDS


def _build_loop(state: ServeState) -> None:
    """The background build thread `ensure_snapshot` starts: build until the
    pages are current, a build fails, or another command holds the archive.

    The stop decision is taken under `_build_cond`, the same lock
    `ensure_snapshot` starts a thread under, so a save that lands just as
    the loop decides to stop always finds either this thread still running
    (and is picked up by its next round) or no thread (and starts one)."""
    result: Result | None = None
    rounds = 0
    try:
        while True:
            started = time.monotonic()
            try:
                result = _build_once(state)
            except Exception as e:  # noqa: BLE001 - reported, never raised on a thread
                traceback.print_exc()
                result = Result(ok=False, exit_code=EXIT_FAILURE).add(
                    'error', f'the workbench pages could not be rebuilt ({e}) - '
                             'see the terminal fha serve runs in.')
            status = result.data.get('status') if result is not None else None
            if status == 'records-moving':
                # Nothing was written. Begin again with the index caught up.
                state._quick_restarts += 1
                continue
            state._quick_restarts = 0
            if result is not None and result.ok and status != 'busy':
                state._last_build_seconds = time.monotonic() - started
            if result is not None and not result.ok and status != 'busy':
                # Said in the terminal too: the browser may show only the
                # pages it already has.
                for m in result.messages:
                    print(f'fha serve: the workbench pages could not be rebuilt: {m.text}',
                          file=sys.stderr)
                inputs = state._build_inputs
                if inputs is None:
                    inputs = (state.write_gen, _input_times(state)[1])
                state._failed_build = (inputs[0], inputs[1], result)
            rounds += 1
            with state._build_cond:
                again = (rounds < _MAX_BUILDS_PER_RUN
                         and (result is None or result.ok)
                         and status not in ('busy', 'working-copy')
                         and (snapshot_is_stale(state) or bool(state.pending_reindex)))
                if not again:
                    state._last_build_result = result
                    state._build_running = False
                    state._build_cond.notify_all()
                    return
    except BaseException:
        with state._build_cond:
            state._last_build_result = result
            state._build_running = False
            state._build_cond.notify_all()
        raise


def _build_once(state: ServeState) -> Result | None:
    """One rebuild of the workbench pages; None when they turned out fresh.

    Three steps. (1) Under `state.lock` and the heavy-run lock: index work a
    busy save left behind, then the index freshness check (and a full index
    rebuild if a record was edited outside serve). (2) Without `state.lock`:
    the build itself, into the folder NOT on show, so the pages on show stay
    whole and saves are never held up behind a long build. The heavy-run
    lock stays held, so no other fha command rebuilds the index under it.
    (3) Under `state.lock` again: switch to the new pages.

    Holding the heavy-run lock across (2) without `state.lock` is safe
    because every other use of it inside serve runs under `state.lock`, and
    (3) releases it under `state.lock`: an inner use always ends first, which
    is what its per-process re-entry count needs."""
    held = contextlib.ExitStack()
    state._index_ready.clear()
    state._build_inputs = None
    with state.lock, state.index_lock:
        try:
            busy = held.enter_context(heavy_run_lock_or_busy(state.archive_root, 'fha serve'))
            if busy:
                # The pages already built keep being served (`_snapshot_busy`).
                held.close()
                result = _heavy_busy_result(busy)
                result.data.update({'status': 'busy', 'holder': busy})
                return result
            _catch_up_pending_reindex(state)
            if not snapshot_is_stale(state):
                held.close()
                return None   # another build finished while this one waited
            # What these pages are built from, listed BEFORE the index is
            # checked and read: a record edited outside serve from here on
            # (`fha claim` in a terminal during a long build) then differs
            # from this listing, and the pages are known not to include it.
            # Listed after the build, as it was, the edit was taken in and
            # lost.
            write_gen = state.write_gen
            newest, manifest = _input_times(state)
            # A record edited outside serve (a text editor save, a git checkout)
            # is exactly what makes `snapshot_is_stale` true in the first place -
            # but `run_site` below only WARNS on a stale `.cache/index.sqlite`
            # and still renders from its old rows (strict=False: a read-only
            # caller gets a slightly stale answer rather than none). Without
            # this, the rebuilt snapshot would be stamped fresh while quietly
            # showing pre-edit data, and `_counts` just below would undercount
            # the review/inbox queues the same way. Mirrors the same
            # open-or-rebuild check `run_serve_preflight` already does at
            # startup, just re-run here since the archive can go stale again at
            # any point during a long-running session.
            conn = open_index_db(state.archive_root, ('persons', 'sources', 'claims'), strict=True)
            if conn is None:
                _index_catch_up(state)
                # The index this build just updated is not an outside change.
                for name in ('.cache/index.sqlite', '.cache/photos.sqlite'):
                    try:
                        manifest[name] = os.stat(state.archive_root / name).st_mtime
                    except OSError:
                        pass
            else:
                conn.close()
            # The pages count as built at this moment: anything changed
            # after it is newer than they are.
            stamp = time.time()
            state._build_inputs = (write_gen, manifest)
            # Build in place only when nothing is on show from this folder;
            # otherwise into the other one, so the pages on show stay whole.
            out_dir = state.spare_snapshot_dir if _pages_on_show(state) else state.snapshot_dir
        except BaseException:
            held.close()
            raise
        finally:
            state._index_ready.set()

    result: Result | None = None
    try:
        counts = _counts(state)
        result = _build_snapshot_pages(state, out_dir)
    finally:
        # The heavy-run lock is let go under `state.lock` (see above),
        # however the build ended.
        with state.lock:
            try:
                if result is not None and result.ok and result.data.get('status') != 'working-copy':
                    _show_new_pages(state, out_dir, write_gen, manifest, stamp, counts)
                    state._snapshot_newest = newest
            finally:
                held.close()
    return result


def _show_new_pages(state: ServeState, out_dir: Path, write_gen: int,
                    manifest: dict[str, float], stamp: float, counts: tuple[int, int]) -> None:
    """Switch to the pages just built in `out_dir` and stamp them current
    as of `stamp`, built from `manifest` (both taken before the build read
    anything - see `_build_once`), with `counts` in their bar. Caller holds
    `state.lock`."""
    # Kept through saves, so the next session can show these pages while it
    # builds its own (`_adopt_pages`). Written before the switch, so stopping
    # at any moment leaves a whole folder for that session to start from.
    today = datetime.date.today().isoformat()
    (out_dir / '.session').write_text(f'{state.session_id}\n{counts[0]} {counts[1]}\n{today}\n',
                                      encoding='utf-8')
    _switch_to(state, out_dir)
    # First line: the building session (see snapshot_is_stale);
    # second: a human-readable build time for anyone poking at .cache. The
    # file's time is the build's start, which `snapshot_is_stale` compares.
    state.marker.write_text(f'{state.session_id}\n{stamp}\n', encoding='utf-8')
    os.utime(state.marker, (stamp, stamp))
    state.snapshot_counts = counts
    state.snapshot_built_on = today
    state.pages_built_this_session = True
    state._snapshot_write_gen = write_gen
    # #48: what this rebuild was built from, so the NEXT staleness check
    # can catch a deletion, or an edit made while it ran (see
    # snapshot_is_stale / _input_times). In-memory only -
    # serve's snapshot is a third freshness scope with no cache file of its
    # own to keep a manifest beside (unlike index.sqlite/photos.sqlite), and
    # it is rebuilt from scratch every process start regardless.
    state._snapshot_manifest = manifest
    with state._memo_lock:
        state._mtime_memo = None


# The notes kept beside the pages in their folder, never part of the site.
_FOLDER_NOTES = ('.built', '.session')
# How often in a row a quick build begins again because a record was saved
# while it worked out what to draw, before every page is built instead.
_MAX_QUICK_RESTARTS = 3


def _build_snapshot_pages(state: ServeState, out_dir: Path) -> Result:
    """Bring the workbench pages in `out_dir` up to date: a linked,
    workbench-mode `fha site` build.

    `out_dir` is the folder NOT on show (see `_build_once`). It is first made
    a copy of the pages on show, and the quick build (`site_changes`) then
    draws only the pages the changes since reach; it builds every page when
    it cannot tell. With nothing on show, or when the copy fails (a file held
    open), every page is built. Status 'records-moving': a record was saved
    while it worked out what to draw, and `_build_loop` begins again."""
    for name in _FOLDER_NOTES:
        (out_dir / name).unlink(missing_ok=True)
    quick = (out_dir != state.snapshot_dir and _pages_on_show(state)
             and state._quick_restarts < _MAX_QUICK_RESTARTS)
    if quick:
        try:
            site_journal.copy_site(state.archive_root, state.snapshot_dir, out_dir, _FOLDER_NOTES)
        except OSError as e:
            print(f'fha serve: the pages on show could not be copied ({e}), so every page is '
                  'built again.', file=sys.stderr)
            quick = False
    return state.site_mod.run_site(state.archive_root, out_dir, linked=True, workbench=True,
                                   changed=quick)


def _switch_to(state: ServeState, out_dir: Path) -> None:
    """Show the pages in `out_dir` from now on, and remember that for the
    next session. Caller holds `state.lock`."""
    out_dir.mkdir(parents=True, exist_ok=True)
    old_dir = state.snapshot_dir
    state._current = state._snapshot_dirs.index(out_dir)
    try:
        state._current_pointer.parent.mkdir(parents=True, exist_ok=True)
        state._current_pointer.write_text(out_dir.name + '\n', encoding='utf-8')
    except OSError:
        pass   # the next session builds afresh; nothing is lost
    if old_dir != out_dir:
        # The old folder must never read as current again: its pages are
        # rebuilt before they are shown next.
        for name in _FOLDER_NOTES:
            try:
                (old_dir / name).unlink()
            except OSError:
                pass


def _full_index_rebuild(state: ServeState) -> Result:
    """Rebuild the whole index, the heavy-run lock held by the caller. A full
    rebuild covers every save `pending_reindex` was holding, so a successful
    one settles them all: otherwise the next page load would run a second
    full rebuild, which takes minutes on a large archive."""
    with state.index_lock:
        build = index_mod.build_index(state.archive_root, state.fha_config)
    if getattr(build, 'ok', False):
        state.pending_reindex = []
    return build


def _index_catch_up(state: ServeState, written=()) -> Result:
    """Bring the index up to date after a save, the heavy-run lock held by
    the caller: a targeted update (`index.update_index`) reads what the save
    `written` and every record file changed since the index last read it,
    places and fha.yaml included, in a second or two on a large archive.
    What it cannot settle waits in the pending-rebuild log for the next full
    `fha index` (#699). Only an index that cannot be trusted at all (none,
    another schema, other tools) is rebuilt whole (`_full_index_rebuild`).
    A success settles every save `pending_reindex` was holding, since the
    update reads every changed file."""
    try:
        config = load_fha_yaml(state.archive_root)
    except Exception:  # noqa: BLE001 - the settings serve started with still work
        config = state.fha_config
    with state.index_lock:
        outcome = index_mod.update_index(
            state.archive_root, config, changed=True, paths=list(written or ()),
            allow_full_rebuild=False)
    if outcome.data.get('fallback'):
        return _full_index_rebuild(state)
    if outcome.exit_code != EXIT_FAILURE:
        state.pending_reindex = []
    return outcome


def _catch_up_pending_reindex(state: ServeState) -> None:
    """Do the reindex work saves had to skip while another long command held
    the archive (`state.pending_reindex`). Caller holds both locks.

    One targeted update reads every file those saves wrote, and every other
    record changed since. Cleared only once it has run, so a failure here is
    tried again on the next page load."""
    pending = list(state.pending_reindex)
    if not pending:
        return
    written: list[str] = []
    for _policy, data in pending:
        written += [p for p in (data.get('changed') or []) if p not in written]
    _index_catch_up(state, written)
    state.pending_reindex = []


def _heavy_busy_result(holder: str) -> Result:
    """The refusal for a rebuild that would have to wait on another long fha
    command (heavy_run_lock_or_busy): who is busy, and to try again later."""
    return Result(ok=False, exit_code=EXIT_FAILURE).add('error', heavy_run_busy_text(holder))


def _snapshot_failure_message(rebuild: Result) -> str:
    """Plain refusal text for a failed/zero-pages snapshot rebuild - the
    first error message `run_site` recorded, or a generic fallback naming
    where to look."""
    for m in rebuild.messages:
        if m.level == 'error':
            return m.text
    return 'the workbench snapshot could not be rebuilt - check the terminal fha serve runs in.'


def _snapshot_rebuild_failed(rebuild: Result | None) -> bool:
    """True when `ensure_snapshot` attempted a rebuild that did NOT leave a
    snapshot safe to serve as fresh - `None` (nothing needed rebuilding,
    already fresh) is not a failure. Shared by every `do_GET` route that
    calls `ensure_snapshot` before reading `.cache/serve/site/`, so a
    genuine `run_site` refusal (or a working-copy transition mid-session)
    refuses the request instead of silently falling through to whatever
    snapshot files an earlier, now-stale build left on disk."""
    return rebuild is not None and (not rebuild.ok or rebuild.data.get('status') == 'working-copy')


def _snapshot_busy(rebuild: Result | None) -> str | None:
    """Who holds the archive when `ensure_snapshot` skipped a rebuild because
    another long fha command was working, else None. Such a skip is not a
    failure: the pages already built are served as they are, marked as maybe
    out of date (`_busy_page_note`), and pages that read the index directly
    (/review, /inbox) are not held up at all."""
    if rebuild is not None and rebuild.data.get('status') == 'busy':
        return rebuild.data.get('holder') or 'another fha command'
    return None


def _snapshot_building(rebuild: Result | None) -> bool:
    """True when `ensure_snapshot` stopped waiting for a rebuild that is still
    running (a large archive). Not a failure: the pages on show are served
    with a note (`_building_page_note`), and /review and /inbox, which read
    the index directly, are drawn as usual."""
    return rebuild is not None and rebuild.data.get('status') == 'building'


def _pages_on_show(state: ServeState) -> bool:
    """True when there are built pages fit to serve while a rebuild waits or
    runs: pages this session built, or pages the previous session finished
    and left with their `.session` note (`ServeState._adopt_pages`). Pages
    with no such note may be half written and are never served.

    Read from `state.pages_built_this_session` / `state.pages_adopted`,
    never from the `.built` marker: every save deletes the marker to force a
    rebuild, and a save must not hide the pages."""
    return ((state.pages_built_this_session or state.pages_adopted)
            and (state.snapshot_dir / 'index.html').is_file())


# What differs between two sessions, or two builds of the same records, is
# left empty in the pages on disk (base.html, _servebar.html) and put in as a
# page is sent. Each place is the first match on the page: the head and the
# bar come before anything a record says, and a record's own words are
# escaped, so they can never look like one. Whatever an older page holds
# there is replaced.
_TOKEN_PLACE = re.compile(rb'(<meta name="fha-csrf" content=")[^"]*')
_PORT_PLACE = re.compile(rb'(<span>127\.0\.0\.1:)\d*(?= - this machine only)')
_REVIEW_PLACE = re.compile(rb'(data-wb-counts="review">)\d*')
_INBOX_PLACE = re.compile(rb'(data-wb-counts="inbox">)\d*')


# One of the owner's own pages (SPEC §12.5) is somebody else's work, perhaps
# with scripts in it. The workbench can change the archive, so such a page is
# opened as if from another website: its scripts and links work, and they can
# read nothing here and send nothing the workbench acts on.
_OWN_PAGE_HEADERS = (('Content-Security-Policy',
                      'sandbox allow-scripts allow-popups allow-popups-to-escape-sandbox '
                      'allow-downloads allow-modals'),)


def _is_own_page(state: ServeState, resolved: Path) -> bool:
    """Is this page of the snapshot (`_resolve_snapshot_request`) a copy of a
    page of the owner's own? The list of them there is the tools' work."""
    folder = state.snapshot_dir.resolve() / site_own_pages.SITE_FOLDER
    return folder in resolved.parents and resolved != folder / 'index.html'


def _fill_page(state: ServeState, page: bytes) -> bytes:
    """`page`, as read from disk, with this session's security token, its
    port and the bar's counts put in. The files on disk never hold the
    token."""
    values = [(_TOKEN_PLACE, state.csrf_token), (_PORT_PLACE, state.port)]
    if state.snapshot_counts is not None:
        values += zip((_REVIEW_PLACE, _INBOX_PLACE), state.snapshot_counts)
    for place, value in values:
        page = place.sub(lambda m, v=value: m[1] + str(v).encode('ascii'), page, count=1)
    return page


def _note_html(text: str) -> bytes:
    """The small notice put at the top of a page that may be out of date."""
    return ('<p class="fha-busy-note" role="status" style="margin:0;padding:.5em 1em;'
            'background:#fff3cd;color:#3d2e00;font:14px/1.4 sans-serif">'
            f'{html_escape(text)}</p>').encode('utf-8')


def _busy_page_note(holder: str) -> bytes:
    """The notice on a built page served while another long fha command keeps
    the workbench from rebuilding it."""
    return _note_html(f'Another fha command is working on this archive ({holder}). '
                      'These pages may be out of date until it finishes; reload then.')


def _building_page_note(state: ServeState) -> bytes:
    """The notice on a built page served while the workbench rebuilds its
    pages in the background (a large archive takes minutes)."""
    if state.pages_built_this_session or not state.snapshot_built_on:
        when = 'They show the archive as it was before your latest change'
    else:
        when = f'They show the archive as it was on {state.snapshot_built_on}'
    return _note_html('The workbench is rebuilding its pages, which can take a few minutes '
                      f'on an archive this size. {when}; reload in a while to see it now. '
                      'Review and Inbox always show the archive as it is now.')


def _insert_note(page: bytes, note: bytes) -> bytes:
    """`page` with `note` just inside <body> (or at the start)."""
    m = re.search(rb'<body[^>]*>', page, re.I)
    at = m.end() if m else 0
    return page[:at] + note + page[at:]


def _with_busy_note(page: bytes, holder: str) -> bytes:
    """`page` with `_busy_page_note` just inside <body> (or at the start)."""
    return _insert_note(page, _busy_page_note(holder))


# ── Page context + counts ───────────────────────────────────────────────────────

def _review_inputs_key(state: ServeState) -> tuple:
    """What the review queue was read from, cheaply: serve's write count and
    the size and time of every file `gather_review` reads. Those are the
    index (`.cache/index.sqlite` and its `-wal` journal, where a write lands
    first), the dismissed-pairs file in both its homes, and fha.yaml.

    A change made outside serve reaches the queue through the index: `fha
    claim` in a terminal updates it, and a record edited by hand is indexed
    by the next page load's freshness check (`ensure_snapshot`), so the key
    moves either way. `gather_review` itself never refreshes the index, so
    while the key holds still it would read exactly the same rows."""
    root = state.archive_root
    parts: list = [state.write_gen]
    for path in (root / '.cache' / 'index.sqlite', root / '.cache' / 'index.sqlite-wal',
                 *cooccur_dismissed_paths(root), root / 'fha.yaml'):
        try:
            st = os.stat(path)
        except OSError:
            parts.append(None)
            continue
        # An empty journal is the same as none: SQLite makes one for any
        # reader and deletes it when the last one closes, and a reader
        # changes nothing.
        parts.append((st.st_mtime_ns, st.st_size) if st.st_size else None)
    return tuple(parts)


def _cached_review_data(state: ServeState, wait: float | None = None) -> dict:
    """The review queue (`gather_review`), kept until serve writes something
    or what the queue is read from changes (`_review_inputs_key`).

    Every page with the servebar count needs it, /inbox included, so it is read
    once after each change. One gather at a time: a second
    caller waits for the first and takes its answer rather than starting the
    same work over. The key is read BEFORE the gather, so a change that
    lands during it leaves the stored key behind and the next caller gathers
    again. A gather that fails is not kept.

    So that the queue has the latest change in it, a gather first waits for
    a page build's index check (`state._index_ready`), for an index update
    serve is running (`state.index_lock`) and for an `fha index` in a
    terminal (`_index_settled`). It then gathers WITHOUT holding anything a
    save needs, so a save never waits behind it.

    `wait` bounds the wait for the index, in seconds (None: up to
    `_INDEX_WAIT_LONGEST`). When it runs out, `_IndexBusy` is raised: the page says the
    index is being brought up to date instead of hanging for minutes."""
    return _kept(state, '_review_memo', state._review_compute_lock,
                 lambda: gather_review(state), wait)


def _cached_together(state: ServeState, wait: float | None = None) -> dict:
    """The people who keep appearing together (`gather_together`), kept as the
    review queue is: it reads the people of every record. A lock of its own, so
    that /review never waits for it."""
    return _kept(state, '_together_memo', state._together_compute_lock,
                 lambda: gather_together(state), wait)


def _kept(state: ServeState, attr: str, lock: threading.Lock, gather, wait: float | None) -> dict:
    """What `gather` returned last, while nothing it reads has changed; see
    `_cached_review_data`. `attr` is the slot of ServeState it is kept in."""
    deadline = None if wait is None else time.monotonic() + wait
    if not _wait_for_index(state, deadline):
        raise _IndexBusy()
    key = _review_inputs_key(state)
    with state._memo_lock:
        memo = getattr(state, attr)
        if memo is not None and memo[0] == key:
            return memo[1]
    with lock:
        if not _wait_for_index(state, deadline):
            raise _IndexBusy()
        key = _review_inputs_key(state)
        with state._memo_lock:
            memo = getattr(state, attr)
            if memo is not None and memo[0] == key:
                return memo[1]
        data = gather()
        with state._memo_lock:
            setattr(state, attr, (key, data))
        return data


class _IndexBusy(Exception):
    """The index is being rebuilt and did not finish within the wait."""


# How long /review and /inbox wait for the index to be brought up to date
# before they answer "reload shortly" instead (a full rebuild of a large
# archive's index takes minutes).
_INDEX_WAIT_SECONDS = 5.0


# With no deadline (the page build's own count, the start-up banner), how
# long to wait at most for an index another command is rebuilding.
_INDEX_WAIT_LONGEST = 120.0


def _wait_for_index(state: ServeState, deadline: float | None) -> bool:
    """Wait until no page build is checking the index, serve is not updating
    it, and nothing else is rebuilding it (`_index_settled`), or until
    `deadline` (monotonic; None: up to `_INDEX_WAIT_LONGEST`). False when it
    ran out."""
    if deadline is None:
        deadline = time.monotonic() + _INDEX_WAIT_LONGEST

    def left() -> float:
        return max(0.0, deadline - time.monotonic())
    if not state._index_ready.wait(left()):
        return False
    if not state.index_lock.acquire(timeout=left()):
        return False
    state.index_lock.release()
    while not _index_settled(state):
        if left() <= 0:
            return False
        time.sleep(min(0.25, left()))
    return True


def _index_settled(state: ServeState) -> bool:
    """False while something serve does not run itself brings the index up to
    date: another process holds the heavy-run lock for `fha index`, and what
    he saved since it began is not in the queue; or the index cannot be read
    yet (one from an older version, or the first one being made), and the
    queue would say "nothing waiting". Checked without waiting or taking
    anything. An index that was never built counts as settled."""
    root = state.archive_root
    lock = heavy_run_lock_path(root)
    raw, holder = _heavy_run_read(lock)
    if (raw is not None and holder and holder.get('command') == 'fha index'
            and holder.get('pid') != os.getpid()
            and _heavy_run_stale_reason(lock, holder) is None):
        return False
    db = root / '.cache' / 'index.sqlite'
    if not db.is_file():
        # The gather reads an empty queue; the next page build makes the index.
        return True
    try:
        conn = sqlite3.connect(str(db), timeout=1)
        try:
            for table in ('sources', 'claims', 'persons'):
                conn.execute(f'SELECT 1 FROM {table} LIMIT 1').fetchall()
        finally:
            conn.close()
    except sqlite3.Error:
        return False
    return True


def _cached_review_count(state: ServeState) -> int:
    """The review-queue count for the servebar (`_cached_review_data`). A
    caller that already has the items in hand should pass its own count
    straight into `_workbench_context` instead of coming through here - see
    that function's `review_count` parameter."""
    try:
        return len(_cached_review_data(state)['items'])
    except Exception:
        return 0


def _peek_review_count(state: ServeState) -> int | None:
    """The review count if it is already known, else None (never gathers)."""
    with state._memo_lock:
        memo = state._review_memo
    if memo is not None and memo[0] == _review_inputs_key(state):
        return len(memo[1]['items'])
    return None


def _cached_inbox_count(state: ServeState) -> int:
    """Memoized inbox count (see `_memoized`). Unlike the review queue it
    keeps only the short TTL: it is one listing of the inbox folder, as
    cheap as any key that could tell it changed, and the browser companion
    drops files there without telling serve."""
    def compute() -> int:
        try:
            return len(gather_inbox(state)['items'])
        except Exception:
            return 0
    return _memoized(state, '_inbox_count_memo', compute)


def _counts(state: ServeState) -> tuple[int, int]:
    """(review_count, inbox_count) for the bar - each memoized independently
    so a caller that already has one half in hand (see `_workbench_context`)
    can skip just that half's recompute rather than pay for both again."""
    return _cached_review_count(state), _cached_inbox_count(state)


def _extra_css_or_none() -> list[str]:
    """The extra style sheets for serve's own pages; none while the folder
    cannot be read (the pages still show, the site build says why)."""
    try:
        return site_css.css_names()
    except site_css.CssFolderError:
        return []


def _workbench_context(state: ServeState, *, review_count: int | None = None,
                       inbox_count: int | None = None) -> dict:
    """The bar/CSRF/counts of a page serve draws itself (/review, /inbox).

    `review_count`/`inbox_count` let a caller that already gathered one
    queue's items this request (the /review and /inbox routes themselves,
    which need the full item list anyway to render their own content) pass
    that count straight through instead of triggering a second
    gather_review/gather_inbox via the cache - only the OTHER, not-already-
    in-hand half still goes through `_cached_review_count`/`_cached_inbox_count`."""
    if review_count is None:
        review_count = _cached_review_count(state)
    if inbox_count is None:
        inbox_count = _cached_inbox_count(state)
    return {
        'workbench': True,
        'csrf_token': state.csrf_token,
        'port': state.port,
        'review_count': review_count,
        'inbox_count': inbox_count,
        'site_title': state.site_title,
        'footer_note': '',
        'root_prefix': '.',
        'extra_css': _extra_css_or_none(),
    }


# ── Review page data ─────────────────────────────────────────────────────────────

def gather_review(state: ServeState, *, parked: bool = False) -> dict:
    """The open facts he has not looked at yet, or (`parked`) those he looked at
    and left open ("Not sure yet": still suggested, dated, SPEC §8.1), read
    from the index with the same reader as `fha claim list`.

    Returns {'items': [...], 'sources': [...], 'persons': [...]} where each item
    is a self-contained dict the template renders and whose action buttons carry
    the /api/run verb + fixed args. What other records say about a fact is
    not here: it is worked out for the page being drawn (`_add_other_records`).
    'parked_count' is how many he left open. 'remembered' holds the
    not-connected / not-the-same-person pairs, each with its Undo; they are not
    review items and do not change the count."""
    root = state.archive_root
    items: list[dict] = []
    sources: dict[str, str] = {}
    persons: dict[str, str] = {}
    person_rows: dict[str, dict] = {}
    parked_count = 0

    with records_already_checked():
        conn = open_index_db(root, ('persons', 'sources', 'claims'), strict=False)
        if conn is not None:
            try:
                parked_count = claim.count_open_facts(conn)[2]
                for fact in claim.read_open_facts(conn, looked_at=parked):
                    items.append(_open_fact_item(fact, sources, persons))
                person_rows = _person_rows(conn, persons)
            except sqlite3.Error:
                pass
            finally:
                conn.close()
        remembered = _remembered_decisions(root)

    return {
        'items': items,
        'parked': parked,
        'parked_count': parked_count,
        'remembered': remembered,
        'sources': [{'id': sid, 'title': t} for sid, t in sources.items()],
        'persons': [{'id': pid, 'name': n, **person_rows.get(pid, _NO_PAGE)}
                    for pid, n in persons.items()],
    }


def _open_fact_item(fact: dict, sources: dict[str, str], persons: dict[str, str]) -> dict:
    """One open fact as review.html draws it. Its record and its people are
    added to `sources` and `persons`, the page's group headings."""
    people = [pid for pid, _name in fact['people']]
    pnames = [name or fmt_id_display(pid) for pid, name in fact['people']]
    persons.update(zip(people, pnames))
    sid = fact['source_id']
    stitle = fact['source_title'] or (fmt_id_display(sid) if sid else 'no source')
    if sid:
        sources[sid] = stitle
    # The evidence excerpt + locator the reviewer judges from (the wireframe's
    # blockquote.citation on every queue item - without it the queue demands
    # opening each source by hand).
    excerpt = (fact['evidence'] or '').strip()
    cite_bits = [stitle]
    if fact['anchor']:
        cite_bits.append(str(fact['anchor']))
    # Place display: the as-written text, else the registry name resolved from
    # place_id (the same fallback the site's `_place_label` gives the
    # source/person claim editors). A lookup-backed claim carries ONLY
    # place_id, and without this the queue row said nothing about WHERE and the
    # editor's visible Place field opened blank while the hidden L-id silently
    # posted - the reviewer could not see which place they were accepting (P2
    # codex finding, round 6, PR #31).
    place_label = (fact['place_text'] or '').strip()
    if not place_label and fact['place_id']:
        place_label = fact['place_name'] or fmt_id_display(fact['place_id'])
    return {
        'kind': 'suggested claim',
        'group_source': sid or 'unsourced',
        'group_source_title': stitle,
        'group_persons': people,
        'claim_id': fmt_id_display(fact['id']),
        'headline': _said(fact),
        'meta': ' - '.join(x for x in (
            fact['type'],
            f'date {fact["date_edtf"]}' if fact['date_edtf'] else None,
            place_label or None,
            ', '.join(pnames) if pnames else None,
            f'confidence {fact["confidence"]}' if fact['confidence'] else None,
        ) if x),
        'person_labels': pnames,
        'actions': 'claim',
        'looked_at': fact['reviewed'] or '',
        'excerpt': excerpt,
        'cite': ' - '.join(cite_bits) if excerpt else '',
        'note': (fact['notes'] or '').strip(),
        # Raw (not display-formatted) fields so the "edit & accept" modal can
        # prefill with the claim's current data instead of opening blank (same
        # gap the biography editor already had fixed for it).
        'claim_type': fact['type'] or '', 'value_raw': fact['value'] or '',
        'date_raw': fact['date_edtf'] or '', 'place_text_raw': place_label,
        'place_id_raw': fmt_id_display(fact['place_id']) if fact['place_id'] else '',
        'persons_ids': ','.join(fmt_id_display(pid) for pid in people),
        'roles': fact['roles'],
    }


# A person the index does not hold: no page to link to.
_NO_PAGE = {'has_page': False, 'stub': False}


def _person_rows(conn: sqlite3.Connection, ids) -> dict[str, dict]:
    """{p-id: whether they have a page to link to ('open person', wireframe)
    and whether they are a stub}, for those of `ids` the index holds."""
    return {pid: {'has_page': True, 'stub': tier == 'stub'} for pid, tier in conn.execute(
        'SELECT id, tier FROM persons WHERE id IN (SELECT value FROM json_each(?))',
        (json.dumps(sorted(ids)),))}


def _remembered_decisions(root: Path) -> dict:
    """The pairs he told the archive to remember (not connected, not the same
    person), so a wrong click can be undone. A person deleted since the decision
    has no page: the id is shown unlinked rather than a link that lands on
    "Not found". Undo still works."""
    try:
        remembered = confirm.run_list_dismissed(root).data
    except Exception:  # noqa: BLE001 - the page is worth showing without them
        return {'not_connected': [], 'not_same_person': []}
    entries = [e for listed in remembered.values() for e in listed]
    if not entries:
        return remembered
    known: dict[str, dict] = {}
    conn = open_index_db(root, ('persons',), strict=False)
    if conn is not None:
        try:
            known = _person_rows(conn, {normalize_id(e[side]) for e in entries
                                        for side in ('person_a', 'person_b')})
        except sqlite3.Error:
            pass
        finally:
            conn.close()
    for e in entries:
        e['has_page_a'] = normalize_id(e['person_a']) in known
        e['has_page_b'] = normalize_id(e['person_b']) in known
    return remembered


# How many of the other records' facts are shown beside one open fact; the rest
# are a link away. Three keeps a page of a hundred facts readable.
_BESIDE_ONE_FACT = 3


def _add_other_records(state: ServeState, items: list[dict]) -> None:
    """Give each open fact on one page what other records already say about the
    same thing: `others`, at most `_BESIDE_ONE_FACT` pairs, those that conflict
    first (the order `run_xref(around=...)` gives), and `others_more`, how many
    more there are. Only the facts drawn are asked about, so the work does not
    grow with the queue or the archive."""
    by_id = {normalize_id(it['claim_id']): it for it in items}
    if not by_id:
        return
    beside: dict[str, dict[frozenset, dict]] = {cid: {} for cid in by_id}
    for _group, pair in _pairs_around(state, list(by_id)):
        ids = pair['claim_a']['id'], pair['claim_b']['id']
        # Two people on both facts make the pair twice; it is shown once.
        for mine, other in ((ids[0], pair['claim_b']), (ids[1], pair['claim_a'])):
            if mine in beside:
                beside[mine].setdefault(frozenset(ids), _other_record(pair, other))
    for cid, found in beside.items():
        by_id[cid]['others'] = list(found.values())[:_BESIDE_ONE_FACT]
        by_id[cid]['others_more'] = max(0, len(found) - _BESIDE_ONE_FACT)


def _pairs_around(state: ServeState, ids: list[str]) -> list[tuple[dict, dict]]:
    """(the group it stands under, the pair) for every pair of records around
    these people, records or facts, those that conflict first. A fact asked for
    counts though he has not looked at it yet. Always around something: the
    whole list is tens of thousands of pairs in a large archive."""
    with records_already_checked():
        found = xref_mod.run_xref(state.archive_root, ids, with_drafts=True)
    return [(group, pair) for group in found['groups'] for pair in group['pairs']]


def _other_record(pair: dict, other: dict) -> dict:
    """One line of what another record says, beside an open fact."""
    return {
        'says': {'contradicts': 'Conflicts',
                 xref_mod.MAY_DISAGREE: 'May conflict: same date, check the places',
                 }.get(pair['kind'], 'Agrees'),
        'conflict': pair['kind'] != 'corroborates',
        'source_id': other['source_id'],
        'source_title': other.get('source_title') or fmt_id_display(other['source_id']),
        'text': _fact_words(other),
        'date': other.get('date_edtf') or '',
        'claim_a': fmt_id_display(pair['claim_a']['id']),
        'claim_b': fmt_id_display(pair['claim_b']['id']),
    }


def _said(fact: dict) -> str:
    """A fact's own words, with a plain note when it says that something was
    looked for and did not happen (the note `fha claim list` shows)."""
    said = fact['value'] or f'{fact["type"]} claim'
    return f'{said} [{claim.DID_NOT_HAPPEN}]' if fact['negated'] else said


def _fact_words(fact: dict) -> str:
    """What a fact says, with its place unless its own words already name it."""
    place = fact.get('place_shown') or ''
    at = f' @ {place}' if place and place not in (fact.get('value') or '') else ''
    return f'{_said(fact)}{at}'


def _when_and_id(fact: dict) -> str:
    """The date, which is often what two records differ in, and the claim id."""
    return ', '.join(x for x in (fact.get('date_edtf'), fmt_id_display(fact['id'])) if x)


# ── The pairs of records ─────────────────────────────────────────────────────

# One page of /review/pairs: people are added until this many pairs are on it.
_PAIRS_PAGE_SIZE = 100
# A person with more pairs than this shows the first ones there, and a link to a
# page of their own with all of them.
_PAIRS_PER_PERSON = 20
# People are worked out this many at a time, and one page looks at no more than
# `_PAIRS_PEOPLE_LOOKED_AT`: where hardly anybody has a pair, the page says how
# far it got instead of going through everyone.
_PAIRS_PEOPLE_AT_ONCE = 25
_PAIRS_PEOPLE_LOOKED_AT = 500
# The people behind one, in the order of the lookup `idx_persons_by_name`.
_PEOPLE_AFTER = "COALESCE(merged_into, '') = '' AND (name, id) > (?, ?)"


def gather_pairs(state: ServeState, after: str = '') -> dict:
    """One page of the pairs of records that may agree or conflict, person by
    person in the order of their names, starting behind the person `after`
    ('' or an id nobody has: at the first).

    Only as many people as fill the page are worked out, and no total is, so
    a page costs the same in an archive of any size. 'next_after' is the last
    person looked at, for the "next" link; '' when that was everybody."""
    people: list[dict] = []
    shown = looked_at = 0
    conn = _open_for_pairs(state)
    if conn is None:
        return {'people': [], 'next_after': ''}
    try:
        start = conn.execute('SELECT name, id FROM persons WHERE id = ?',
                             (normalize_id(after),)).fetchone() if after else None
        at = tuple(start) if start else ('', '')
        while shown < _PAIRS_PAGE_SIZE and looked_at < _PAIRS_PEOPLE_LOOKED_AT:
            batch = conn.execute(
                f'SELECT name, id, tier FROM persons WHERE {_PEOPLE_AFTER} '
                'ORDER BY name, id LIMIT ?', (*at, _PAIRS_PEOPLE_AT_ONCE)).fetchall()
            if not batch:
                return {'people': people, 'next_after': ''}
            pairs: dict[str, list[dict]] = {}
            for group, pair in _pairs_around(state, [row['id'] for row in batch]):
                pairs.setdefault(group['person_id'], []).append(pair)
            for row in batch:
                at = (row['name'], row['id'])
                looked_at += 1
                if found := pairs.get(row['id']):
                    here = found[:_PAIRS_PER_PERSON]
                    people.append({
                        'id': row['id'], 'name': row['name'], 'stub': row['tier'] == 'stub',
                        'items': [_pair_item(p, row['name']) for p in here],
                        'more': len(found) - len(here)})
                    shown += len(here)
                    if shown >= _PAIRS_PAGE_SIZE:
                        break
        rest = conn.execute(f'SELECT 1 FROM persons WHERE {_PEOPLE_AFTER} LIMIT 1', at).fetchone()
        return {'people': people, 'next_after': fmt_id_display(at[1]) if rest else ''}
    finally:
        conn.close()


def gather_pairs_of(state: ServeState, asked: str, page: int) -> dict:
    """Every pair of one person, or around one fact, a page at a time.
    'heading' says whose; None when the index holds no such record."""
    given = normalize_id(asked)
    conn = _open_for_pairs(state)
    if conn is None:
        return {'heading': None}
    try:
        record = index_person_survivor(conn, given)
        person = conn.execute('SELECT name FROM persons WHERE id = ?', (record,)).fetchone()
        fact = None if person else conn.execute(
            'SELECT value, type, negated, source_id FROM claims WHERE id = ?', (given,)).fetchone()
    finally:
        conn.close()
    if person is None and fact is None:
        return {'heading': None}
    # A pair around one fact stands under each person on both sides: once is enough.
    found: dict[frozenset, tuple[dict, dict]] = {}
    for group, pair in _pairs_around(state, [record if person else given]):
        found.setdefault(frozenset((pair['claim_a']['id'], pair['claim_b']['id'])), (group, pair))
    pairs = list(found.values())
    pages = max(1, -(-len(pairs) // _PAIRS_PAGE_SIZE))
    page = min(max(1, page), pages)
    first = (page - 1) * _PAIRS_PAGE_SIZE
    here = pairs[first:first + _PAIRS_PAGE_SIZE]
    return {
        'heading': person['name'] if person else _said(fact),
        'link': f'persons/{record}.html' if person else f'sources/{fact["source_id"]}.html',
        'asked': f'{"person" if person else "fact"}={fmt_id_display(record if person else given)}',
        'items': [_pair_item(p, g['person_name']) for g, p in here],
        'total_items': len(pairs), 'page': page, 'pages': pages,
        'first': first + 1 if here else 0, 'last': first + len(here),
    }


def _open_for_pairs(state: ServeState) -> sqlite3.Connection | None:
    with records_already_checked():
        return open_index_db(state.archive_root, ('persons', 'sources', 'claims'), strict=False)


def _pair_item(pair: dict, pname: str) -> dict:
    """One pair of records as the pages draw it (`queue_item`)."""
    # Wireframe: the chip is the noun, the headline names the relation, the pair
    # rows are headed by their SOURCE titles (corroboration is about
    # independent sources - hiding which two defeats the judgment), and the
    # meta says what matched.
    ca, cb = pair['claim_a'], pair['claim_b']
    noun, question = {
        'contradicts': ('contradiction', 'Do these two claims contradict each other?'),
        xref_mod.MAY_DISAGREE: ('possible contradiction',
                                'The dates agree. Can both places be right, such as '
                                'a town and the county it is in?'),
    }.get(pair['kind'], ('corroboration', 'Do these two claims corroborate each other?'))
    titles = [c.get('source_title') or fmt_id_display(c['source_id']) for c in (ca, cb)]
    return {
        'kind': noun,
        'claim_a': fmt_id_display(ca['id']),
        'claim_b': fmt_id_display(cb['id']),
        'headline': question,
        'pair_a': f'{_fact_words(ca)} ({_when_and_id(ca)})',
        'pair_b': f'{_fact_words(cb)} ({_when_and_id(cb)})',
        'pair_a_source': titles[0],
        'pair_b_source': titles[1],
        'meta': (f'proposed by fha xref - {noun} candidate for {pname}'
                 f' - matched on person + {ca.get("type") or "claim"} type + date or place'),
        'actions': 'xref',
    }


# ── People who keep appearing together ───────────────────────────────────────

# How many pairs of people the page lists: those with the most records together.
# Each decision brings up the next.
_TOGETHER_SHOWN = 25


def gather_together(state: ServeState) -> dict:
    """People the records keep naming together, from `cooccur.run_cooccur`, the
    engine of `fha cooccur`, asked for the pairs of people alone. It goes through
    the people of every record, so it runs only when the page is opened, and the
    answer is kept (`_cached_together`).
    'total' is how many pairs there are."""
    root = state.archive_root
    items: list[dict] = []
    with records_already_checked():
        found = cooccur.run_cooccur(root, threshold=2, people_only=True)
        conn = open_index_db(root, ('sources',), strict=False)
    if found.get('migrated_legacy_dismissed'):
        # The one write `fha cooccur` can make on its own (#48) - a
        # housekeeping carry-forward of a human's earlier dismissal, not
        # a new one, so it needs no confirm step. But this module's own
        # "human gate: every write is dry-run-preview -> explicit
        # confirm" line is about writes serve.py originates, not this -
        # so the one place left to surface it is the console this
        # foreground, human-started server already prints its banner to.
        print(
            'fha serve: moved this archive\'s earlier dismissed-pairs file from '
            '.cache/cooccur_dismissed.json to its durable home '
            '(notes/cooccur_dismissed.json) - a one-time housekeeping move, '
            'nothing to do.', file=sys.stderr,
        )
    pairs = found.get('person_pairs') or []
    titles: dict[str, str] = {}
    if conn is not None:
        try:
            titles = dict(tuple(row) for row in conn.execute(
                'SELECT id, title FROM sources WHERE id IN (SELECT value FROM json_each(?))',
                (json.dumps([c['source_ids'][0] for c in pairs[:_TOGETHER_SHOWN]
                             if c.get('source_ids')]),)))
        except sqlite3.Error:
            pass
        finally:
            conn.close()
    for c in pairs[:_TOGETHER_SHOWN]:
        pa, pb = c['person_a'], c['person_b']
        both = f'{c.get("name_a") or fmt_id_display(pa)} & {c.get("name_b") or fmt_id_display(pb)}'
        src_id = (c.get('source_ids') or [None])[0]
        title = titles.get(src_id)
        items.append({
            'kind': 'co-occurrence',
            'person_a': fmt_id_display(pa),
            'person_b': fmt_id_display(pb),
            'source_id': fmt_id_display(src_id) if src_id else '',
            'headline': f'{both} appear together' + (f' in {title}' if title else ''),
            'meta': (f'{c.get("source_count", 0)} source(s) - '
                     f'{fmt_id_display(pa)} & {fmt_id_display(pb)}'),
            'actions': 'cooccur',
            'pair_title': both,
        })
    return {'items': items, 'total': len(pairs)}


# How many review items one /review page draws. A large archive can have
# twenty thousand waiting; drawn on one page that was a 77 MB page taking
# minutes to render, and no browser handles it well.
_REVIEW_PAGE_SIZE = 100


def _requested_page(raw: str) -> int:
    """The `?page=` number of a /review request: 1 when absent or not a
    whole number. A number past the end is brought back by `_review_page`."""
    try:
        return max(1, int(raw))
    except ValueError:
        return 1


def _review_page(data: dict, page: int, page_size: int | None = None) -> dict:
    """One page of the review queue `gather_review` returned, for review.html.

    Pages follow the page's "by source" order, the order he reads it in:
    each source's items in turn, then the unsourced ones. So page 1, then
    page 2, and so on, show exactly the full list, item for item; a source
    whose items run over a page break is headed again on the next page.
    Inside a page the items keep the queue's own order, and only the
    sources and people this page's items belong to are passed on, which is
    what keeps one page quick to draw (the template matches every item
    against every source and person). With everything on one page the
    template gets exactly what it got before paging.

    `total_items` is the whole queue (the servebar count); `first`/`last`
    number the items shown; `page`/`pages` drive the next/previous links."""
    size = page_size or _REVIEW_PAGE_SIZE
    items = data['items']
    sources = data.get('sources') or []
    rank = {s['id']: i for i, s in enumerate(sources)}
    unsourced, unknown = len(rank), len(rank) + 1

    def by_source(i: int) -> int:
        group = items[i].get('group_source')
        if group in rank:
            return rank[group]
        return unsourced if group == 'unsourced' else unknown

    order = sorted(range(len(items)), key=by_source)   # stable: queue order within a source
    total = len(items)
    pages = max(1, -(-total // size))
    page = min(max(1, page), pages)
    picked = sorted(order[(page - 1) * size:page * size])
    chunk = [items[i] for i in picked]
    source_ids = {it.get('group_source') for it in chunk}
    person_ids = {pid for it in chunk for pid in (it.get('group_persons') or [])}
    return {
        'items': chunk,
        'remembered': data.get('remembered'),
        'parked': data.get('parked', False),
        'parked_count': data.get('parked_count', 0),
        'sources': [s for s in sources if s['id'] in source_ids],
        'persons': [p for p in data.get('persons') or [] if p['id'] in person_ids],
        'total_items': total,
        'page': page,
        'pages': pages,
        'first': (page - 1) * size + 1 if chunk else 0,
        'last': (page - 1) * size + len(chunk),
    }


# ── Inbox page data ─────────────────────────────────────────────────────────────

def gather_inbox(state: ServeState) -> dict:
    """Group top-level inbox entries (contract SS10): an asset + its `.notes.md`
    sidecar is one item, a bundle folder is one item, a lone stub is one item.
    Returns {'items': [...]}, each with the paths for the open-file and
    file-as-a-source buttons.

    Pairing uses `fha process`'s own rule (`_find_sidecar`/`_companion_for_sidecar`
    in process.py, SPEC §12.1): a sidecar `{stem}.notes.md` pairs with the ONE
    other file whose stem equals `stem` exactly - never a prefix/startswith
    match, which would wrongly pair `photo.notes.md` with `photo.raw.jpg` too
    (both start with `photo.`, only one has stem `photo`). Precomputed into
    `companion_of_sidecar`/`sidecar_of_companion` before the display pass below
    so the pairing is independent of iteration order (the old code scanned a
    `set`, whose iteration order is not the display order, and so could pick a
    different "companion" from one run to the next). When more than one file
    shares the sidecar's exact stem, that is the same ambiguity
    `_companion_for_sidecar` refuses on - list the sidecar on its own rather
    than guess which asset it belongs to."""
    try:
        inbox = resolve_path('inbox', state.fha_config, state.archive_root)
    except Exception:
        return {'items': []}
    if not inbox.is_dir():
        return {'items': []}

    entries = sorted(inbox.iterdir(), key=lambda p: p.name.lower())
    # #109: inbox/processed/ is where `fha process` parks originals it has
    # ALREADY filed (process.py's `_relocate_from_inbox`) - an audit trail,
    # not new material waiting on the human. Left in, it would show up as a
    # bogus "bundle" item below (and inflate the /inbox badge count) inviting
    # a re-process of something already done. Reach into process.py's own
    # constant rather than repeating the literal, so the two can never drift.
    entries = [p for p in entries
               if not (p.is_dir() and p.name == process_mod._INBOX_PROCESSED_DIRNAME)]
    files_only = [p for p in entries if p.is_file() and not p.name.startswith('.')]
    sidecar_files = [p for p in files_only if p.name.endswith('.notes.md')]
    asset_files = [p for p in files_only if not p.name.endswith('.notes.md')]

    companion_of_sidecar: dict[str, str] = {}
    sidecar_of_companion: dict[str, str] = {}
    for s in sidecar_files:
        base = s.name[:-len('.notes.md')]
        candidates = sorted(a.name for a in asset_files if a.stem == base)
        if len(candidates) == 1:
            companion_of_sidecar[s.name] = candidates[0]
            sidecar_of_companion[candidates[0]] = s.name

    items: list[dict] = []
    consumed: set[str] = set()
    for p in entries:
        if p.name in consumed or p.name.startswith('.'):
            continue
        rel = _inbox_rel(p, inbox)
        if p.is_dir():
            files = [f.name for f in sorted(p.iterdir()) if f.is_file()][:8]
            items.append({
                'name': p.name + '/', 'kind': 'bundle',
                'files': files, 'open_path': rel,
                'process_path': rel, 'sidecar': None,
            })
            consumed.add(p.name)
            continue
        if p.name.endswith('.notes.md'):
            companion = companion_of_sidecar.get(p.name)
            if companion is not None:
                consumed.add(companion)
                consumed.add(p.name)
                items.append({
                    'name': companion, 'kind': 'asset+note',
                    'files': [companion, p.name], 'open_path': _inbox_rel(inbox / companion, inbox),
                    'process_path': _inbox_rel(inbox / companion, inbox),
                    'sidecar': _inbox_rel(p, inbox),
                })
            else:
                consumed.add(p.name)
                items.append({
                    'name': p.name, 'kind': 'note',
                    'files': [p.name], 'open_path': rel, 'process_path': rel, 'sidecar': None,
                })
            continue
        # A bare asset: look for its sidecar (the precomputed exact-stem match).
        sidecar = sidecar_of_companion.get(p.name)
        if sidecar is not None:
            consumed.add(sidecar)
            items.append({
                'name': p.name, 'kind': 'asset+note',
                'files': [p.name, sidecar], 'open_path': rel, 'process_path': rel,
                'sidecar': _inbox_rel(inbox / sidecar, inbox),
            })
        else:
            items.append({
                'name': p.name, 'kind': 'asset',
                'files': [p.name], 'open_path': rel, 'process_path': rel, 'sidecar': None,
            })
        consumed.add(p.name)

    # Wireframe (inbox.html): each item is annotated in plain language with
    # the date it landed, not a machine token - 'a capture bundle from the
    # browser companion, 2026-06-30' beats 'bundle'.
    kind_phrases = {
        'bundle': 'a capture bundle (files that belong together)',
        'asset+note': 'a file with a note beside it',
        'note': 'loose notes dropped in by hand',
        'asset': 'a file waiting for context',
    }
    for item in items:
        item['kind_phrase'] = kind_phrases.get(item['kind'], item['kind'])
        try:
            target = inbox / item['name'].rstrip('/')
            item['landed'] = datetime.date.fromtimestamp(target.stat().st_mtime).isoformat()
        except OSError:
            item['landed'] = ''

    return {'items': items}


def _inbox_rel(p: Path, inbox: Path) -> str:
    """Forward-slash inbox-relative path (`inbox/foo.md`) for process/open args."""
    try:
        return 'inbox/' + p.relative_to(inbox).as_posix()
    except ValueError:
        return 'inbox/' + p.name


# ── /api/run - the parity table (whitelist) ─────────────────────────────────────

def _q(value: str) -> str:
    """Double-quote a CLI echo argument the way a POSIX shell needs it: the
    banner's "this button is exactly" command is meant to be copy-pasted and
    re-run verbatim, so it must be safe even when the value holds shell
    metacharacters. Inside double quotes only backslash, `"`, `$` and `` ` ``
    are special (`&`, `;`, `(`, spaces, etc. are already literal there), so
    escaping those four and always quoting - rather than only when a space or
    quote is present - closes both the unquoted-`&`-style operator case and
    the `$(...)`/backtick command-substitution case."""
    s = str(value)
    escaped = s.replace('\\', '\\\\').replace('"', '\\"').replace('$', '\\$').replace('`', '\\`')
    return '"' + escaped + '"'


def _as_list(value) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    return [v.strip() for v in str(value).split(',') if v.strip()]


def _coerce(schema: dict, args: dict) -> tuple[dict, str | None]:
    """Validate `args` against a verb's schema (whitelist). Unknown keys are a
    plain refusal (the /api/run 400). Returns (clean_kwargs, error)."""
    extra = [k for k in args if k not in schema]
    if extra:
        return {}, ('unexpected field(s): ' + ', '.join(sorted(extra))
                    + '. Allowed: ' + ', '.join(sorted(schema)) + '.')
    out: dict = {}
    for name, kind in schema.items():
        if name not in args:
            continue
        v = args[name]
        if kind == 'bool':
            out[name] = (v is True or str(v).strip().lower() in ('true', '1', 'yes', 'on'))
        elif kind == 'list':
            out[name] = _as_list(v)
        else:
            out[name] = None if v is None else str(v)
    return out, None


# "Say who is who with `fha claim c-… --role …`", in a line the engine adds to a
# claim it did take (`claim._role_command`).
_WITH_A_ROLE_COMMAND = re.compile(r'with (?:`[^`]* --role …`|--role)(?=[.,])')


def _asked_on_the_page(result: Result) -> Result:
    """Word the question a claim was refused with for this page.

    `fha claim` will not put an event on the wrong person: it asks who is who,
    and prints the command that says it. The page asks the same with what he
    has in front of him:
      - the death of someone marked as living: the tick box "Yes, this is their
        death" (`confirm_deceased_offer` in the data tells workbench.js to
        show it);
      - a part nobody gave: the list of parts beside each name. `who_is_who`
        in the data has the claim and the likeliest parts, in the form `--role`
        takes, and workbench.js opens the form with them filled in, for his yes
        or a change, and says so there. They are a guess, so nothing is written
        with them until he previews and applies;
      - a part nobody on the claim can have, such as the child on a birth that
        names two parents: add that person first.
    Any other refusal about parts is said in the page's own words
    (`_Ask.page`). A batch leaves the question with the claim it stopped at,
    and the page's answer names that claim. A line about parts on a claim that
    was taken points to the same list, not to a command."""
    for data in (result.data, *(result.data.get('results') or ())):
        ask = data.pop('ask', None)
        if not ask:
            continue
        lines = [ask['page'] or ask['why']]
        cid = data.get('claim_id') or ''
        if data is not result.data and cid not in lines[0]:
            lines[0] = f'{cid}: {lines[0]}'
        parts = {word: known for word, ids in ask['roles'].items()
                 if (known := [p for p in ids if p != 'p-…'])}
        if ask['tick']:
            result.data['confirm_deceased_offer'] = True
            lines.append('If you have checked that it really is their death, tick "Yes, this is '
                         'their death". If it is about someone else, change who the claim names.')
        elif ask['roles']:
            result.data['who_is_who'] = {
                'claim_id': cid, 'roles': claim_role_lines(
                    (pid, word) for word, ids in parts.items() for pid in ids)}
            missing = next((word for word, ids in ask['roles'].items() if 'p-…' in ids), None)
            if missing:
                part = claim._PAGE_PARTS.get(missing, missing.replace('_', ' '))
                lines.append(
                    f'If {"" if part.startswith("the ") else "the "}{part} is not on this claim yet, add '
                    f'them under People, choose "{part}" beside their name, and preview again. (Somebody '
                    'with no record in the archive needs one first.) If they are on it already, change '
                    'the part beside their name.')
            else:
                lines.append('Say who is who in the list beside each name, then preview again.')
            if ask['living']:
                lines.append('If it is about someone else, change who the claim names.')
        for msg in result.messages:
            if msg.level == 'error' and msg.text.startswith(ask['why']):
                msg.text = '\n'.join(lines)
    for msg in result.messages:
        msg.text = _WITH_A_ROLE_COMMAND.sub('in the list beside each name', msg.text)
    return result


def _parts_given(
    state, kw: dict, found: tuple[Path, dict] | None = None,
) -> tuple[dict[str, list[str]] | None, Result | None]:
    """(who is who, a refusal), from the page's `roles`: one `part:p-id,p-id`
    for each part, read by the parser of `--role`. None when the page sent no
    parts, which leaves the claim's own as they are. An empty list says that
    everybody's part was taken away (`_no_part_left`). `found` is the record
    and the claim being corrected."""
    if 'roles' not in kw:
        return None, None
    roles, problem = claim._parse_role_args(kw['roles'])
    if roles and problem is None:
        return roles, None
    if problem is None:
        return None, _no_part_left(state, kw, found)
    refused = Result(ok=False, exit_code=EXIT_FAILURE,
                     data={'status': 'failed', 'claim_id': kw.get('claim_id', '')})
    refused.add('error', 'One of the parts does not say who has it. Choose a part beside each name '
                         'again. Nothing was changed.')
    return None, refused


def _no_part_left(state, kw: dict, found: tuple[Path, dict] | None) -> Result:
    """He took everybody's part away. A claim can often stand without any, but
    `fha claim` has no way to take the last one off, so say where he can."""
    result = Result(ok=False, exit_code=EXIT_FAILURE,
                    data={'status': 'failed', 'claim_id': kw.get('claim_id', '')})
    lodger = 'choose "other" beside a name and type the word the record uses, such as lodger'
    if found is None:
        result.add('error', 'Nobody on this claim has a part now, and it has to say who is who. Choose at '
                            f'least one in the list beside the names, or {lodger}. Nothing was changed.')
        return result
    path, was = found
    ctype = str(kw.get('claim_type') or was.get('type') or '').strip().lower()
    people = kw.get('persons') or claim._claim_people(was)[0]
    needed = ctype == 'relationship' or event_role_gaps(ctype, [(p, None) for p in people]) is not None
    result.add('error', (
        f'A {ctype} that names several people has to say who is who before it can be accepted, and nobody '
        'has a part now. Choose one in the list beside each name. ' if needed else
        'Nobody on this claim has a part now. The claim can stand that way, but this page has no way to take '
        f'the last part off. To do that, open {path.relative_to(state.archive_root).as_posix()} and delete the roles: '
        f'lines under {fmt_id_display(normalize_id(kw["claim_id"]))}. Then change the people here. ') +
        f'If the record does say what part somebody had, {lodger}. Nothing was changed.')
    return result


# The parts that tie people together, and those each kind of relationship can be
# saved with from the page. "sibling" and "spouse" are kinds the page has and the
# archive writes no word for: the parts say it all.
_FAMILY_PARTS = {'child', 'parent', 'spouse', 'sibling'}
_POWER_PARTS = {'enslaver', 'enslaved', 'employer', 'employee'}
_TIE_PARTS = _FAMILY_PARTS | _POWER_PARTS | SOCIAL_TIE_SUBTYPES | {'member'}
_NO_WORD_KINDS = ('sibling', 'spouse')


def _kind_problem(root: Path, said: dict, kind: str | None = None, *, new: bool = False) -> str | None:
    """Why the page will not save this relationship claim, or None.

    The engine takes any parts with any kind, and reports what makes no tie. On
    the page somebody chose the kind from one list and the parts from another,
    so two that do not agree are a slip: "friends" with a parent and a child
    would be written on both records as a parent who is a friend. The same goes
    for one friend alone, and for friends with no kind, which tie nobody. `kind`
    is what the page calls it when the claim has no word for it. A claim that
    names only an enslaver, an employee or a member is whole, and is saved."""
    word = kind or claim.relationship_nature_word(said.get('subtype'))
    find = claim._name_finder(root)
    who: dict[str, set[str]] = {}
    for part, ids in claim._written_roles(said, find, names=True).items():
        if (meaning := claim.role_meaning(part)) in _TIE_PARTS:
            who.setdefault(meaning, set()).update(ids)
    end = 'Nothing was changed.'

    def label(part: str) -> str:
        return f'"{claim._PAGE_PARTS.get(part, part)}"'

    if not word:
        if new:
            return f'What kind of relationship is it? Choose one from the list under "Kind of relationship". {end}'
        loose = [p for p in ('friend', 'associate', 'neighbor', 'member') if p in who]
        if loose:
            chosen = {'member': 'member of a lodge, church, unit or other group'}.get(loose[0], loose[0] + 's')
            return (f'With the part {label(loose[0])} this claim would tie nobody together, because it does not '
                    'say what kind of relationship it is, and this page cannot give a kind to a claim that is '
                    'already here. On the page of its record, press "Add a claim", choose relationship and the '
                    f'kind "{chosen}", and save that. Then set this claim to rejected. {end}')
        return None
    if not (who or new):
        return None     # only words of his own (uncle, host): the preview says it makes no tie
    if word in _NO_WORD_KINDS or word in RELATIONSHIP_NATURES:
        needs = (word,) if word in _NO_WORD_KINDS else claim.relationship_kind_parts(word)
        if word in SOCIAL_TIE_SUBTYPES:
            fits = SOCIAL_TIE_SUBTYPES
        elif needs == ('child', 'parent'):
            fits = _FAMILY_PARTS        # "Ann, daughter of Cara, married Bob" (SPEC §8.3)
        else:
            fits = set(needs)
        astray = sorted(set(who) - set(fits))
        whole = who.keys() & fits if needs != ('child', 'parent') else (
            {'child', 'parent'} <= who.keys() or 'sibling' in who)
        if astray or not whole:
            wrong = f'but somebody here is {label(astray[0])}' if astray else 'and nobody here has them'
            other = (', or choose another kind.' if new else
                     '. This page cannot change the kind: for another one, use "Add a claim" and set this claim '
                     'to rejected.')
            several = f'the part{"s" if len(needs) > 1 else ""} {" and ".join(map(label, needs))}'
            return f'This kind of relationship goes with {several}, {wrong}. Change the parts beside the names{other} {end}'
        alone = who.keys() & SOCIAL_TIE_SUBTYPES
        if (alone and len(set().union(*(who[p] for p in alone))) == 1
                and not relationship_claim_records_tie(claim_persons_with_roles(said), word)):
            part = label(min(alone))
            return (f'This names one person as {min(alone)} and nobody beside them, so it would record no tie. '
                    f'Add the other person under People, choose {part} beside their name, and preview again. {end}')
    return None


def _refused_kind(result: Result, problem: str) -> Result:
    """The engine's trial of a claim, turned into the page's refusal of it."""
    refused = Result(ok=False, exit_code=EXIT_FAILURE, data={
        **{k: result.data.get(k) for k in ('claim_id', 'source_id')}, 'status': 'failed'})
    refused.add('error', problem)
    return refused


def _say_no_tie(root: Path, result: Result, said: dict) -> None:
    """Say in the preview that this relationship makes no tie, where the engine
    had no ties to look at: a claim left suggested, or one with a date put right."""
    if not result.ok or result.data.get('ties'):
        return
    # Somebody given by name is on the claim as much as one given by p-id.
    roles = claim._written_roles(said, claim._name_finder(root))
    said = {**said, 'roles': roles,
            'persons': list(dict.fromkeys([*claim_person_pids(said), *claim._role_people(roles)]))}
    names = record_display_names(root, claim_person_pids(said))
    text = relationship_no_tie(said, lambda pid: names.get(normalize_id(pid)) or fmt_id_display(pid))
    if text:
        result.data['ties'] = [{'people': [fmt_id_display(p) for p in claim_person_pids(said)],
                                'tie': 'none', 'record': 'unchanged', 'text': text}]


def _echo_parts(kw: dict) -> list[str]:
    """`--role child:p-a --role parent:p-b,p-c`, as `fha claim` takes it."""
    return [word for part in kw.get('roles') or ()
            for word in ('--role', part if re.fullmatch(r'[\w:,-]+', part) else _q(part))]


def _is_relationship(said: dict) -> bool:
    return str(said.get('type') or '').strip().lower() == 'relationship'


def _verb_claim_review(state, kw, dry_run):
    # Grouped review (TOOLING §3b): a `claim_ids` list routes to run_claim_batch,
    # the same one-breath grouped verdict the CLI reaches - status-only gate,
    # all-or-nothing validation, and all-ID echo included. A single `claim_id`
    # keeps the surgical field-edit form. A multi-source batch returns data with
    # no `source_id`, so _reindex_after correctly falls through to a full rebuild.
    # `roles_as_opened`: he changed nobody's part, so what he typed in the file
    # stays as it is, a name too (`child: "[[Ada Jane Hartley]]"`).
    shown = kw.pop('roles', None) if kw.pop('roles_as_opened', False) else None
    cid = kw.get('claim_id', '')
    found = (claim._find_claim_record(state.archive_root, cid)
             if is_valid_id(cid) and (shown or 'roles' in kw) else None)
    roles, refused = _parts_given(state, kw, found)
    if refused is not None:
        return refused
    claim_ids = kw.get('claim_ids')
    if claim_ids:
        for each in claim_ids if kw.get('status') == 'accepted' else ():
            held = claim._find_claim_record(state.archive_root, each) if is_valid_id(each) else None
            if held and _is_relationship(held[1]) and held[1].get('status') != 'accepted':
                problem = _kind_problem(state.archive_root, held[1])
                if problem:
                    return _refused_kind(Result(data={'claim_id': each}), f'{fmt_id_display(each)}: {problem}')
        return _asked_on_the_page(claim.run_claim_batch(
            state.archive_root, claim_ids=list(claim_ids),
            status=kw.get('status'), value=kw.get('value'), date=kw.get('date'),
            claim_type=kw.get('claim_type'), place=kw.get('place'),
            place_text=kw.get('place_text'), persons=kw.get('persons'), roles=roles,
            confidence=kw.get('confidence'), information=kw.get('information'),
            evidence=kw.get('evidence'), anchor=kw.get('anchor'), notes=kw.get('notes'),
            dry_run=dry_run, keep_living=bool(kw.get('keep_living', False)),
            confirm_deceased=bool(kw.get('confirm_deceased', False))))
    if 'persons' in kw and not kw['persons']:
        # The engine's own refusal names the CLI flag (`--persons was
        # empty`); an /api/run caller sent a field, not a flag, so it gets
        # the same rule in its own words (PR #284 re-review).
        refused = Result(ok=False, exit_code=EXIT_FAILURE,
                         data={'status': 'failed', 'claim_id': kw.get('claim_id', '')})
        refused.add('error', 'The persons list was empty, but a claim must name at '
                             'least one person. Choose who this claim is about, or leave '
                             'the persons field out to keep the list as it is. Nothing '
                             'was changed.')
        return refused

    held = found or (claim._find_claim_record(state.archive_root, cid) if is_valid_id(cid) else None)
    was = held[1] if held else {}
    if _is_relationship(was) and str(kw.get('claim_type') or '').strip().lower() == 'relationship':
        # The type it has, sent with the rest of the form, is no change of type:
        # the date of a claim that names one side only can be put right.
        del kw['claim_type']

    def run(roles: dict[str, list[str]] | None) -> Result:
        if not (_is_relationship(was) if kw.get('claim_type') is None else
                _is_relationship({'type': kw['claim_type']})):
            return engine(roles)
        trial = engine(roles, _trial=claim._name_finder(state.archive_root))
        said = trial.data.get('claim')
        if not trial.ok or said is None:
            return engine(roles)        # refused, and it says why
        # What he did not touch is not questioned: only new parts, people or
        # type, or accepting it.
        if (any(was.get(f) != said.get(f) for f in claim._TIE_FIELDS)
                or said.get('status') == 'accepted' != was.get('status')):
            problem = _kind_problem(state.archive_root, said)
            if problem:
                return _refused_kind(trial, problem)
        result = engine(roles)
        if dry_run:
            _say_no_tie(state.archive_root, result, said)
        return result

    def engine(roles: dict[str, list[str]] | None, **more) -> Result:
        return claim.run_claim(
            state.archive_root, claim_id=cid,
            status=kw.get('status'), value=kw.get('value'), date=kw.get('date'),
            claim_type=kw.get('claim_type'), place=kw.get('place'),
            place_text=kw.get('place_text'), persons=kw.get('persons'), roles=roles,
            confidence=kw.get('confidence'), information=kw.get('information'),
            evidence=kw.get('evidence'), anchor=kw.get('anchor'), notes=kw.get('notes'),
            dry_run=dry_run, keep_living=bool(kw.get('keep_living', False)),
            confirm_deceased=bool(kw.get('confirm_deceased', False)),
            _record_hint=held[0] if held else None, **more)

    result = run(roles)
    named = claim._names_with_a_part(found[1]) if found else []
    if named:
        find = claim._name_finder(state.archive_root)
        lost = claim._names_with_a_part(found[1], find)
        ask = result.data.get('ask')
        if shown and ask and not ask['tick'] and not lost:
            # Accepting reads p-ids alone, so it asks for the part of somebody
            # given by name, which his page shows. What it shows is the answer.
            kw['roles'] = shown
            roles, refused = _parts_given(state, kw, found)
            if refused is not None:
                return refused
            result = run(roles)
        given = {normalize_id(p) for ids in (roles or {}).values() for p in ids}
        names = [name for name in named if name not in lost and normalize_id(find(name)) in given]
        if dry_run and result.ok and names:
            result.add('warning', f'This claim gives a part to {claim._and(names)} by name. Apply writes '
                                  f'{"the name" if len(names) == 1 else "each name"} as a link to their record.')
    return _asked_on_the_page(result)


def _echo_claim_review(kw):
    claim_ids = kw.get('claim_ids')
    # Space-separated, matching the CLI's `nargs='+'` positional: the batch
    # parser reads several C-ids as separate argv tokens, so a comma join would
    # emit `fha claim C-a,C-b` - one malformed id that the CLI then refuses,
    # failing to reproduce the workbench action the echo advertises.
    parts = ['fha claim', ' '.join(claim_ids) if claim_ids else kw.get('claim_id', '?')]
    if kw.get('status'):
        parts += ['--status', kw['status']]
    if kw.get('value'):
        parts += ['--value', _q(kw['value'])]
    if kw.get('date'):
        parts += ['--date', _q(kw['date'])]
    if kw.get('claim_type'):
        parts += ['--type', kw['claim_type']]
    if kw.get('place'):
        parts += ['--place', kw['place']]
    if kw.get('place_text'):
        parts += ['--place-text', _q(kw['place_text'])]
    if kw.get('persons'):
        parts += ['--persons', ','.join(kw['persons'])]
    parts += _echo_parts(kw)
    if kw.get('confidence'):
        parts += ['--confidence', kw['confidence']]
    if kw.get('information'):
        parts += ['--information', kw['information']]
    if kw.get('evidence'):
        parts += ['--evidence', kw['evidence']]
    if kw.get('anchor'):
        parts += ['--anchor', _q(kw['anchor'])]
    if kw.get('notes'):
        parts += ['--notes', _q(kw['notes'])]
    if kw.get('keep_living'):
        parts += ['--keep-living']
    if kw.get('confirm_deceased'):
        parts += ['--confirm-deceased']
    return ' '.join(parts)


def _verb_claim_new(state, kw, dry_run):
    roles, refused = _parts_given(state, kw)
    if refused is not None:
        return refused
    tie = _is_relationship({'type': kw.get('claim_type')})
    # A couple and full brothers and sisters are kinds on the page, but the
    # archive has no word for them, so none is written or echoed.
    kind = kw.pop('subtype') if tie and kw.get('subtype') in _NO_WORD_KINDS else None
    run = functools.partial(
        claim.run_claim_new,
        state.archive_root, source_id=kw.get('source_id', ''),
        claim_type=kw.get('claim_type', ''), value=kw.get('value', ''),
        date=kw.get('date'), place=kw.get('place'), place_text=kw.get('place_text'),
        persons=kw.get('persons'), roles=roles, subtype=kw.get('subtype'),
        status=kw.get('status') or 'accepted', confidence=kw.get('confidence'),
        information=kw.get('information'), evidence=kw.get('evidence'),
        anchor=kw.get('anchor'), notes=kw.get('notes'),
        # A confirmed absence (SPEC 8.6): the browser front door must reach the
        # same `--negated` authoring path the CLI does, or the workbench can
        # advertise "record a confirmed absence" yet be physically unable to
        # write one. The schema coerces this to a real bool before we see it, so
        # a missing key reads as False and mints an ordinary positive claim.
        negated=bool(kw.get('negated', False)),
        dry_run=dry_run,
        # Threaded back in by the workbench's Apply step from the id its own
        # earlier dry-run preview minted and showed the human, so Apply
        # commits exactly that claim instead of `run_claim_new` minting a
        # second, different C-id (P2 codex finding, round 5, PR #30). The
        # CLI (`fha claim new`) never sends this - the schema key exists
        # only for this verb's own round-trip.
        claim_id=kw.get('claim_id'),
        keep_living=bool(kw.get('keep_living', False)),
        confirm_deceased=bool(kw.get('confirm_deceased', False)))
    said = None
    if tie:
        trial = run(_trial=claim._name_finder(state.archive_root))
        said = trial.data.get('claim') if trial.ok else None
        problem = said and _kind_problem(state.archive_root, said, kind, new=True)
        if problem:
            return _refused_kind(trial, problem)
    result = run()
    if said and dry_run:
        _say_no_tie(state.archive_root, result, said)
    return _asked_on_the_page(result)


def _echo_claim_new(kw):
    parts = ['fha claim new', '--source', kw.get('source_id', '?'),
             '--type', kw.get('claim_type', '?'), '--value', _q(kw.get('value', ''))]
    if kw.get('date'):
        parts += ['--date', _q(kw['date'])]
    if kw.get('place'):
        parts += ['--place', kw['place']]
    if kw.get('place_text'):
        parts += ['--place-text', _q(kw['place_text'])]
    if kw.get('persons'):
        parts += ['--persons', ','.join(kw['persons'])]
    parts += _echo_parts(kw)
    if kw.get('subtype'):
        word = kw['subtype']
        parts += ['--subtype', word if re.fullmatch(r'[\w-]+', word) else _q(word)]
    if kw.get('status'):
        parts += ['--status', kw['status']]
    if kw.get('confidence'):
        parts += ['--confidence', kw['confidence']]
    if kw.get('information'):
        parts += ['--information', kw['information']]
    if kw.get('evidence'):
        parts += ['--evidence', kw['evidence']]
    if kw.get('anchor'):
        parts += ['--anchor', _q(kw['anchor'])]
    if kw.get('notes'):
        parts += ['--notes', _q(kw['notes'])]
    # `--negated` is a bare flag on the CLI, so the echo shows it only when set -
    # the workbench's "this button is exactly:" line must match the command the
    # verb will actually run, including the confirmed-absence flag.
    if kw.get('negated'):
        parts += ['--negated']
    if kw.get('keep_living'):
        parts += ['--keep-living']
    if kw.get('confirm_deceased'):
        parts += ['--confirm-deceased']
    return ' '.join(parts)


def _verb_xref(state, kw, dry_run):
    return confirm.run_confirm_xref(
        state.archive_root, claim_a=kw.get('claim_a', ''), claim_b=kw.get('claim_b', ''),
        relation=kw.get('relation', ''), dry_run=dry_run)


def _echo_xref(kw):
    return (f'fha confirm xref {kw.get("claim_a", "?")} {kw.get("claim_b", "?")} '
            f'--as {kw.get("relation", "?")}')


def _verb_cooccur(state, kw, dry_run):
    return confirm.run_confirm_cooccur(
        state.archive_root, person_a=kw.get('person_a', ''), person_b=kw.get('person_b', ''),
        source_id=kw.get('source_id', ''), subtype=kw.get('subtype', ''),
        accept=bool(kw.get('accept', True)), dry_run=dry_run)


def _echo_cooccur(kw):
    parts = ['fha confirm cooccur', kw.get('person_a', '?'), kw.get('person_b', '?'),
             '--source', kw.get('source_id', '?'), '--subtype', kw.get('subtype', '?')]
    if kw.get('accept', True):
        parts.append('--accept')
    return ' '.join(parts)


def _verb_dismiss(state, kw, dry_run):
    return confirm.run_dismiss(
        state.archive_root, person_a=kw.get('person_a', ''),
        person_b=kw.get('person_b', ''),
        not_same_person=bool(kw.get('not_same_person', False)), dry_run=dry_run)


def _echo_dismiss(kw):
    flag = ' --not-same-person' if kw.get('not_same_person') else ''
    return f'fha confirm dismiss {kw.get("person_a", "?")} {kw.get("person_b", "?")}{flag}'


def _verb_undismiss(state, kw, dry_run):
    # Undo a wrong "not connected" / "not the same person" click: the pair goes
    # back so the report may suggest it again. Only on his click.
    return confirm.run_undismiss(
        state.archive_root, person_a=kw.get('person_a', ''),
        person_b=kw.get('person_b', ''),
        not_same_person=bool(kw.get('not_same_person', False)), dry_run=dry_run)


def _echo_undismiss(kw):
    flag = ' --not-same-person' if kw.get('not_same_person') else ''
    return f'fha confirm undismiss {kw.get("person_a", "?")} {kw.get("person_b", "?")}{flag}'


def _verb_search(state, kw, dry_run):
    return confirm.run_confirm_search(
        state.archive_root, kw.get('person_id', ''), repository=kw.get('repository', ''),
        result=kw.get('result', ''), terms=kw.get('terms', ''), dry_run=dry_run)


def _echo_search(kw):
    parts = ['fha confirm search', kw.get('person_id', '?'),
             '--repository', _q(kw.get('repository', '?'))]
    if kw.get('terms'):
        parts += ['--terms', _q(kw['terms'])]
    parts += ['--result', kw.get('result', '?')]
    return ' '.join(parts)


def _verb_set_living(state, kw, dry_run):
    return person.run_set_living(
        state.archive_root, kw.get('person_id', ''), kw.get('value', ''), dry_run=dry_run)


def _echo_set_living(kw):
    return f'fha person set-living {kw.get("person_id", "?")} {kw.get("value", "?")}'


def _verb_set_profile_photo(state, kw, dry_run):
    return person.run_set_profile_photo(
        state.archive_root, kw.get('person_id', ''), kw.get('value', ''), dry_run=dry_run)


def _echo_set_profile_photo(kw):
    return f'fha person set-profile-photo {kw.get("person_id", "?")} {_q(kw.get("value", "?"))}'


def _verb_set_sex(state, kw, dry_run):
    return person.run_set_sex(
        state.archive_root, kw['person_id'], kw['value'], dry_run=dry_run)


def _echo_set_sex(kw):
    return f'fha person set-sex {kw.get("person_id", "?")} {kw.get("value", "?")}'


def _verb_person_new(state, kw, dry_run):
    return person.run_new(
        state.archive_root, kw.get('name', ''), sex=kw.get('sex'), gender=kw.get('gender'),
        birth=kw.get('birth'), death=kw.get('death'), dry_run=dry_run,
        birth_place=kw.get('birth_place'), death_place=kw.get('death_place'),
        surname=kw.get('surname'), force=bool(kw.get('force', False)),
        # Threaded back in by the workbench's Apply step from the id its own
        # earlier dry-run preview minted and showed the human, so Apply
        # commits exactly that person instead of `run_new` minting a second,
        # different P-id (P2 codex finding, round 5, PR #30). The mint '+'
        # next to a claim-named person with no record passes it too, so the
        # stub REUSES the P-id every claim already points at (plan-17
        # wireframe: "every claim that names them keeps pointing at them").
        person_id=kw.get('person_id'))


def _echo_person_new(kw):
    parts = ['fha person new', _q(kw.get('name', ''))]
    for flag in ('sex', 'gender', 'birth', 'birth-place', 'death', 'death-place'):
        key = flag.replace('-', '_')
        if kw.get(key):
            parts += [f'--{flag}', _q(kw[key])]
    # An empty surname is a real value ("no surname", issue #292), so the
    # echo keeps it: `--surname ""` is the command the button ran.
    if kw.get('surname') is not None:
        parts += ['--surname', _q(kw['surname'])]
    if kw.get('force'):
        parts.append('--force')
    return ' '.join(parts)


def _verb_add_family(state, kw, dry_run):
    """The wireframe's combined add-family flow: link an existing person when
    the lookup resolved one (`target_id`), else mint a stub from the typed
    name FIRST and relate the subject to the fresh stub - two engine calls,
    one button, echoing both commands (exactly the wireframe's dry-run,
    person.html:316-322). The minted id round-trips via data['new_person_id']
    so Apply commits the same stub the preview showed.

    Both paths relate with reciprocal=True (owner decision, review
    2026-07-16): the tie lands on BOTH records - subject and existing person,
    or subject and fresh stub - so it shows from either person's page. The
    flag is written into `kw` so the CLI echo names it."""
    kw['reciprocal'] = True
    target = str(kw.get('target_id') or '').strip()
    if target:
        return person.run_relate(
            state.archive_root, kw.get('person_id', ''), kw.get('relation_type', ''),
            target, reciprocal=True, dry_run=dry_run)
    name = str(kw.get('name') or '').strip()
    minted = person.run_new(
        state.archive_root, name, sex=kw.get('sex'), gender=kw.get('gender'),
        birth=kw.get('birth'), death=kw.get('death'),
        birth_place=kw.get('birth_place'), death_place=kw.get('death_place'),
        surname=kw.get('surname'), force=bool(kw.get('force', False)),
        dry_run=dry_run, person_id=kw.get('new_person_id'))
    if not minted.ok or not minted.data.get('person_id'):
        return minted
    new_pid = minted.data['person_id']
    minted.data['new_person_id'] = new_pid
    # Dry-run: the stub does not exist on disk yet, so run_relate would refuse
    # the target as unknown - narrate the second step instead of running it.
    # Live: the stub was just written, so the relate runs for real.
    if dry_run:
        minted.add('info',
                   f'[dry-run] Would then record {kw.get("relation_type", "?")}: '
                   f'{new_pid} on {kw.get("person_id", "?")} as a hypothesis '
                   '(unsourced family-tie belief, SPEC §9), and the mirror-image '
                   'tie on the new record - it shows from both pages.')
        return minted
    related = person.run_relate(
        state.archive_root, kw.get('person_id', ''), kw.get('relation_type', ''),
        new_pid, reciprocal=True, dry_run=False)
    for m in related.messages:
        minted.messages.append(m)
    for p in related.changed:
        minted.note_changed(p)
    if not related.ok:
        minted.ok = False
        minted.exit_code = max(minted.exit_code, related.exit_code)
        # The combined action failed halfway: the stub is on disk but the tie
        # it was minted FOR was refused (stale subject page, merged person,
        # bad relation - run_relate itself is all-or-nothing, so `changed`
        # empty means the tie landed nowhere). A failed apply must not leave
        # the archive mutated (P2 codex finding, round 1, PR #31): unlink the
        # stub written moments ago and report the roll-back, so the human
        # retries from a clean state instead of collecting orphan records.
        if not related.changed:
            stub_path = Path(str(minted.data.get('path') or ''))
            if stub_path.is_file():
                with contextlib.suppress(OSError):
                    stub_path.unlink()
            if not stub_path.exists():
                minted.changed = [c for c in minted.changed if c != str(stub_path)]
                minted.data['status'] = 'refused'
                minted.data['new_person_id'] = None
                minted.add('info',
                           'The new record was rolled back - the family link it '
                           'was created for could not be recorded, so nothing '
                           'was kept.')
    return minted


def _echo_add_family(kw):
    if str(kw.get('target_id') or '').strip():
        return _echo_relate(kw)
    mint = _echo_person_new(kw)
    rel = (f'fha person relate {kw.get("person_id", "?")} '
           f'--{kw.get("relation_type", "sibling")} <new P-id> --reciprocal')
    return f'{mint} && {rel}'


def _verb_relate(state, kw, dry_run):
    """Record an unsourced family tie - mirrored on BOTH records by default.

    The workbench default is reciprocal=True (owner decision, review
    2026-07-16): a tie written to one file only shows on one person's page
    only, which reads as silent failure from the other tab. An explicit
    {"reciprocal": false} still records a one-sided belief. The effective
    value is written back into `kw` so the CLI echo shows the --reciprocal
    that actually ran."""
    kw['reciprocal'] = bool(kw.get('reciprocal', True))
    return person.run_relate(
        state.archive_root, kw.get('person_id', ''), kw.get('relation_type', ''),
        kw.get('target_id', ''), subtype=kw.get('subtype'),
        reciprocal=kw['reciprocal'], dry_run=dry_run)


def _echo_relate(kw):
    parts = ['fha person relate', kw.get('person_id', '?'),
             f'--{kw.get("relation_type", "spouse")}', kw.get('target_id', '?')]
    if kw.get('subtype'):
        parts += ['--subtype', kw['subtype']]
    if kw.get('reciprocal'):
        parts.append('--reciprocal')
    return ' '.join(parts)


def _verb_estimate(state, kw, dry_run):
    return person.run_estimate(
        state.archive_root, kw.get('person_id', ''),
        birth=kw.get('birth'), death=kw.get('death'),
        birth_place=kw.get('birth_place'), death_place=kw.get('death_place'),
        dry_run=dry_run)


def _echo_estimate(kw):
    parts = ['fha person estimate', kw.get('person_id', '?')]
    if kw.get('birth'):
        parts += ['--birth', _q(kw['birth'])]
    if kw.get('birth_place'):
        parts += ['--birth-place', _q(kw['birth_place'])]
    if kw.get('death'):
        parts += ['--death', _q(kw['death'])]
    if kw.get('death_place'):
        parts += ['--death-place', _q(kw['death_place'])]
    return ' '.join(parts)


def _verb_person_edit(state, kw, dry_run):
    return person.run_edit(
        state.archive_root, kw.get('person_id', ''), kw.get('section', ''),
        text=kw.get('text'), append=bool(kw.get('append', False)), dry_run=dry_run)


def _echo_person_edit(kw):
    parts = ['fha person edit', kw.get('person_id', '?'), '--section', kw.get('section', '?'),
             '--text', _q(kw.get('text', ''))]
    if kw.get('append'):
        parts.append('--append')
    return ' '.join(parts)


def _verb_person_note(state, kw, dry_run):
    return person.run_note(
        state.archive_root, kw.get('person_id', ''), kw.get('section', ''),
        kw.get('text', ''), dry_run=dry_run)


def _echo_person_note(kw):
    return (f'fha person note {kw.get("person_id", "?")} --section '
            f'{kw.get("section", "?")} --text {_q(kw.get("text", ""))}')


def _stale_entry_wording(result: Result, noun: str, where: str) -> Result:
    """Re-word an edit-note miss for the workbench's per-entry edit button.

    The engines word a miss for the command line ("--old-text must be the
    whole paragraph"), because that is where a partial or mistyped quote
    happens. The workbench button always sends one whole entry exactly as
    it was rendered, so if the engine cannot find it (or finds it only
    inside a longer paragraph) the file changed after the page loaded - and
    the honest next step is to reload. The same holds when the text now
    covers several entries (the entry was split since the page loaded).
    The engine's `data['reason']` says which miss it was; an ambiguous
    duplicate keeps the engine's own words - reloading would not help."""
    reason = result.data.get('reason')
    if reason not in (LOG_ENTRY_NO_SECTION, LOG_ENTRY_NOT_FOUND, LOG_ENTRY_PARTIAL,
                      LOG_ENTRY_SPANS):
        return result
    if reason == LOG_ENTRY_NO_SECTION:
        text = (f'{where} is no longer on this record - the {noun} may have '
                'been removed since this page was loaded. Reload the page.')
    else:
        text = (f'that {noun} was not found in {where} - it may have been '
                'edited since this page was loaded. Reload the page and try again.')
    for i, msg in enumerate(result.messages):
        if msg.level == 'error':
            result.messages[i] = dataclasses.replace(msg, text=text, next_step=None)
            break
    return result


def _verb_person_edit_note(state, kw, dry_run):
    section = kw.get('section', '')
    result = person.run_edit_note(
        state.archive_root, kw.get('person_id', ''), section,
        old_text=kw.get('old_text', ''), text=kw.get('text', ''), dry_run=dry_run)
    heading = person.SECTION_HEADINGS.get(section, section)
    return _stale_entry_wording(result, 'entry', f'## {heading}')


def _echo_person_edit_note(kw):
    return (f'fha person edit-note {kw.get("person_id", "?")} --section '
            f'{kw.get("section", "?")} --old-text {_q(kw.get("old_text", ""))} '
            f'--text {_q(kw.get("text", ""))}')


def _verb_source_note(state, kw, dry_run):
    return source_mod.run_source_note(
        state.archive_root, kw.get('source_id', ''), text=kw.get('text', ''), dry_run=dry_run)


def _echo_source_note(kw):
    return f'fha source note {kw.get("source_id", "?")} --text {_q(kw.get("text", ""))}'


def _verb_source_edit_note(state, kw, dry_run):
    result = source_mod.run_source_edit_note(
        state.archive_root, kw.get('source_id', ''),
        old_text=kw.get('old_text', ''), text=kw.get('text', ''), dry_run=dry_run)
    return _stale_entry_wording(result, 'entry', '## Notes')


def _echo_source_edit_note(kw):
    return (f'fha source edit-note {kw.get("source_id", "?")} '
            f'--old-text {_q(kw.get("old_text", ""))} --text {_q(kw.get("text", ""))}')


# ── Per-thread stdout/stderr routing (process.py's own prints) ────────────────

class _ThreadTee(io.TextIOBase):
    """A stdout/stderr stand-in that routes each write by the CALLING thread.

    `fha serve` runs every HTTP request on its own thread (ThreadingHTTPServer).
    `_verb_process` drives `process.py`'s `run_process`, which still legitimately
    prints (refactoring it to the Result contract is its own project - out of
    scope here) - that output has to be folded into THIS request's Result
    without swallowing, or being swallowed by, whatever any OTHER thread prints
    at the same moment (a concurrent GET rebuilding the snapshot, a traceback
    logged by the request handler). `contextlib.redirect_stdout` swaps
    `sys.stdout` for the whole PROCESS, so two concurrent `process.file` calls
    would race on the same buffer - each could capture (or lose) lines the
    other thread printed. A `threading.local` override fixes that: a write
    goes to the CALLING thread's buffer if one was installed with
    `set_buffer`, else straight through to the real stream underneath - so an
    unrelated thread with no buffer set is completely unaffected.

    Installed ONCE, over `sys.stdout`/`sys.stderr`, at server startup
    (`_cmd_serve`, before `serve_forever`) and restored in `finally` on exit."""

    def __init__(self, real: io.TextIOBase) -> None:
        super().__init__()
        self._real = real
        self._local = threading.local()

    def set_buffer(self, buf: io.StringIO | None) -> None:
        """Install (`buf`) or clear (`None`) the CALLING thread's capture buffer."""
        self._local.buf = buf

    def write(self, s: str) -> int:
        buf = getattr(self._local, 'buf', None)
        return (buf if buf is not None else self._real).write(s)

    def flush(self) -> None:
        buf = getattr(self._local, 'buf', None)
        (buf if buf is not None else self._real).flush()

    @property
    def encoding(self) -> str:  # some libraries probe this before writing
        return getattr(self._real, 'encoding', 'utf-8')


def _classify_captured_line(line: str) -> str:
    """process.py's own message-level convention: an `ERROR:`/`WARNING:` prefix
    on a printed line IS its severity (there is no structured level to read
    since these are plain prints, not a Result); anything else is 'info'."""
    if line.startswith('ERROR'):
        return 'error'
    if line.startswith('WARNING'):
        return 'warning'
    return 'info'


def _verb_place_set(state, kw, dry_run):
    """Registry place edit (coordinates / aka / names-over-time) - the place
    page's edit buttons. The three modals share this one verb, each sending
    only its own field(s); the engine replaces exactly the fields given.
    The dry-run preview + the human's own Apply ARE the confirmation the
    AGENTS.md coordinate rule requires (see places.py's write-backs section)."""
    coords = None
    if str(kw.get('lat') or '').strip() or str(kw.get('lon') or '').strip():
        coords = f"{kw.get('lat', '')}, {kw.get('lon', '')}"
    aka = kw.get('aka')
    history = kw.get('history')
    return places_mod.run_place_set(
        state.archive_root, kw.get('place_id', ''),
        coords=coords,
        # One alias per LINE (the modal's textarea) - never a comma split,
        # which silently rewrote a single "Washington, D.C." into two
        # aliases on an untouched round-trip (P2 codex finding, round 2,
        # PR #31). Mirrors the CLI's repeatable, verbatim --aka.
        aka=[a.strip() for a in str(aka).split('\n')] if aka is not None else None,
        history=str(history).split('\n') if history is not None else None,
        dry_run=dry_run)


def _echo_place_set(kw):
    parts = ['fha places set', kw.get('place_id', '?')]
    if str(kw.get('lat') or '').strip() or str(kw.get('lon') or '').strip():
        parts += ['--coords', _q(f'{kw.get("lat", "")}, {kw.get("lon", "")}')]
    if kw.get('aka') is not None:
        names = [n.strip() for n in str(kw['aka']).split('\n') if n.strip()]
        for name in names:
            parts += ['--aka', _q(name)]
        if not names:   # an emptied textarea clears the list - `--aka -` is the CLI spelling
            parts += ['--aka', '-']
    if kw.get('history') is not None:
        lines = [ln.strip() for ln in str(kw['history']).split('\n') if ln.strip()]
        for line in lines:
            parts += ['--history', _q(line)]
        if not lines:
            parts += ['--history', '-']
    return ' '.join(parts)


def _verb_place_note(state, kw, dry_run):
    return places_mod.run_place_note(
        state.archive_root, kw.get('place_id', ''), kw.get('text', ''), dry_run=dry_run)


def _echo_place_note(kw):
    return f'fha places note {kw.get("place_id", "?")} --text {_q(kw.get("text", ""))}'


def _verb_place_edit_note(state, kw, dry_run):
    result = places_mod.run_place_edit_note(
        state.archive_root, kw.get('place_id', ''),
        kw.get('old_text', ''), kw.get('text', ''), dry_run=dry_run)
    return _stale_entry_wording(result, 'note', "this place's notes")


def _echo_place_edit_note(kw):
    return (f'fha places edit-note {kw.get("place_id", "?")} '
            f'--old-text {_q(kw.get("old_text", ""))} --text {_q(kw.get("text", ""))}')


def _verb_process(state, kw, dry_run):
    """Stage A filing. Confine the path, then drive run_process with the
    modal's type - blank ("archive default / by file") means no --type, so a
    stub hint, an `intake_defaults:` rule or the file decides, and the engine
    says which. stdin is swapped to EOF so an unexpected prompt
    fails cleanly (a plain message) instead of hanging a request thread - it is
    scoped to this one call because nothing else in serve ever reads stdin.
    stdout/stderr are captured through THIS thread's `_ThreadTee` buffer
    (installed once at server startup, see `_cmd_serve`) rather than a
    process-global `contextlib.redirect_stdout` - a concurrent GET on another
    thread can never write into, or lose output to, this request's buffer. If
    no tee is installed (serve not started through `_cmd_serve`, e.g. a test
    driving this function directly) the buffer simply captures nothing and the
    generic 'filed'/'preview complete' message is used instead - a graceful
    fallback, not a silent bug, since process.py's own exit code still governs
    the Result either way."""
    raw = kw.get('file', '')
    confined, err = _confine_asset_path(state, raw)
    if err:
        return Result(ok=False, exit_code=EXIT_FAILURE).add('error', err)
    ns = argparse.Namespace(
        # A blank type ("archive default / by file") is no --type at all, so an
        # `intake_defaults:` rule or the file itself decides (#294).
        file=str(confined), source_type=kw.get('source_type') or None, title=kw.get('title'),
        slug=kw.get('slug'), source_date=None, more=None, people=None,
        dry_run=dry_run, root=str(state.archive_root),
        # Threaded back in by the workbench's Apply step from the id its own
        # earlier dry-run preview minted and showed the human, so Apply
        # commits exactly that source instead of `_mint_one_source_id`
        # minting a second, different S-id (P2 codex finding, round 7, PR
        # #30 - the same preview/apply mismatch already fixed for
        # person.new/claim.new). Not a real `fha process` CLI flag - this
        # Namespace attribute exists only for this verb's own round-trip.
        source_id=kw.get('source_id'),
        # The workbench cannot send --dest, so the engine must not tell the
        # human to add it - that advice would be a dead end here (PR #287).
        offer_dest=False,
    )
    buf = io.StringIO()
    out_tee = sys.stdout if isinstance(sys.stdout, _ThreadTee) else None
    err_tee = sys.stderr if isinstance(sys.stderr, _ThreadTee) else None
    if out_tee is not None:
        out_tee.set_buffer(buf)
    if err_tee is not None:
        err_tee.set_buffer(buf)
    old_stdin = sys.stdin
    sys.stdin = io.StringIO('')
    try:
        res = process_mod.run_process(ns)
    except EOFError:
        return Result(ok=False, exit_code=EXIT_FAILURE).add(
            'error', 'this item needs the command line (it has variations or a bundle '
                     'that must be chosen interactively). Run it in a terminal.',
            next_step=f'fha process {_q(raw)}'
                      + (f' --type {kw["source_type"]}' if kw.get('source_type') else ''))
    except Exception as e:  # noqa: BLE001 - a filing failure becomes a plain message
        return Result(ok=False, exit_code=EXIT_FAILURE).add('error', f'could not file: {e}')
    finally:
        sys.stdin = old_stdin
        if out_tee is not None:
            out_tee.set_buffer(None)
        if err_tee is not None:
            err_tee.set_buffer(None)
    out = Result(ok=res.ok, exit_code=res.exit_code, data=dict(res.data or {}))
    # An inbox folder with no notes.md is filed one file at a time; the
    # engine's refusal already names the per-file command, so it becomes the
    # message's next step (no file listing of our own).
    folder_refused = (not res.ok and confined.is_dir()
                      and not (confined / 'notes.md').is_file())
    for line in buf.getvalue().splitlines():
        if line.strip():
            level = _classify_captured_line(line)
            command = re.search(r'`(?:\.[\\/])?(fha process [^`]+)`', line) if folder_refused else None
            if level == 'error' and command:
                out.add(level, line, next_step=command.group(1))
            else:
                out.add(level, line)
    if not out.messages:
        out.add('info', 'filed' if not dry_run else 'preview complete')
    return out


def _echo_process(kw):
    parts = ['fha process', _q(kw.get('file', ''))]
    if kw.get('source_type'):
        parts += ['--type', kw['source_type']]
    if kw.get('title'):
        parts += ['--title', _q(kw['title'])]
    if kw.get('slug'):
        parts += ['--slug', kw['slug']]
    return ' '.join(parts)


def _verb_capture_path(state, kw, dry_run):
    """Register a must-never-move asset via `fha capture --path` (TOOLING §13b).

    Deliberately has NO `_confine_asset_path` gate (unlike `_verb_process`):
    pointing at a file OUTSIDE the archive tree is the whole point of this
    verb - a photo still living in someone else's library, registered without
    ever being moved, renamed, or opened. The engine only ever
    `.exists()`-checks the target path; it never reads or writes it. CSRF
    already gates the POST, so confinement would protect nothing here that
    isn't already protected - the write this verb performs is the pointer
    stub in inbox/, which `run_capture_path` itself confines.

    A RELATIVE path is resolved against `state.archive_root` for the ENGINE'S
    existence check only (`run_capture_path`'s `check_path`): a bare relative
    path resolved against this PROCESS's own current directory - the
    server's launch directory, not the browser's - would be meaningless for
    a value a human typed into a form. The raw, as-typed value is still what
    gets passed as `path` (and so stored as the record's `asset_path`,
    TOOLING §13b) - resolving it to an archive-root-absolute string before
    the engine ever saw it used to overwrite that field with a machine-
    specific path the human never typed (P2 codex finding, round 6, PR #30).
    An absolute path (the common case, since the point of `--path` is a file
    living elsewhere) needs no `check_path` override - `path` alone already
    resolves the same way from any cwd.

    Reads `Result.messages` straight from the engine with no redirect: since
    `run_capture_path` follows the house engine contract (returns a Result,
    never prints), there is nothing here to capture."""
    raw = kw.get('path', '')
    check_path = None
    if raw and not Path(raw).is_absolute():
        check_path = state.archive_root / raw
    try:
        return capture.run_capture_path(
            state.archive_root, state.fha_config, path=raw, check_path=check_path,
            note=kw.get('note'), title=kw.get('title'), dry_run=dry_run)
    except Exception as e:  # noqa: BLE001
        return Result(ok=False, exit_code=EXIT_FAILURE).add('error', f'could not register: {e}')


def _echo_capture_path(kw):
    parts = ['fha capture', '--path', _q(kw.get('path', ''))]
    if kw.get('note'):
        parts += ['--note', _q(kw['note'])]
    if kw.get('title'):
        parts += ['--title', _q(kw['title'])]
    return ' '.join(parts)


def _verb_publish(state, kw, dry_run):
    out_dir = state.archive_root / 'generated' / 'site'
    with heavy_run_lock_or_busy(state.archive_root, 'fha serve') as busy:
        if busy:
            return _heavy_busy_result(busy)
        result = state.site_mod.run_site(state.archive_root, out_dir, linked=False,
                                         dry_run=dry_run)
    if not result.ok:
        for why in result.get('messages') or []:    # why it was refused, which `fha site` prints itself
            result.add('error', why)
    if dry_run:
        # Wireframe (home.html Publish dry run): tell the human when the
        # shareable snapshot was last built, so "rebuild or not" is judgeable.
        try:
            marker = out_dir / 'index.html'
            if marker.is_file():
                built = datetime.date.fromtimestamp(marker.stat().st_mtime).isoformat()
                result.add('info', f'Last built: {built}.')
            else:
                result.add('info', 'Never built yet - this will be the first snapshot.')
        except OSError:
            pass
    return result


def _echo_publish(kw):
    # Publish builds every page (`run_site`'s own default), which on the
    # command line is `--full`: plain `fha site` is the quick build.
    return 'fha site --full'


def _verb_index(state, kw, dry_run):
    if dry_run:
        return Result(ok=True, exit_code=EXIT_CLEAN).add(
            'info', 'would rebuild the search index (.cache/index.sqlite).')
    with heavy_run_lock_or_busy(state.archive_root, 'fha serve') as busy:
        if busy:
            return _heavy_busy_result(busy)
        return _full_index_rebuild(state)


def _echo_index(kw):
    return 'fha index'


def _verb_home_edit(state, kw, dry_run):
    """Bounded write of notes/home.md - parity with editing the file directly.
    Dry-run shows a unified diff (contract SS6). The write itself is
    `site_home.edit_home`, the one `fha site home` uses too: it keeps a CRLF
    file's line endings and writes atomically."""
    return site_home.edit_home(state.archive_root, kw.get('text'), dry_run)


def _echo_home_edit(kw):
    return '# notes/home.md is yours - same as editing it in any text editor'


# key -> (schema, run, echo, reindex-policy). reindex: 'source' or 'full' (a
# targeted index update of what the save wrote, `_index_catch_up`; the two
# names are kept for what the save touches), or 'none'. line: the command
# `fha undo` shows for it, where the echo is not one.
VERBS: dict[str, dict] = {
    'claim.review': {'schema': {'claim_id': 'str', 'claim_ids': 'list', 'status': 'str',
                               'value': 'str', 'date': 'str', 'claim_type': 'str',
                               'place': 'str', 'place_text': 'str', 'persons': 'list',
                               'roles': 'list', 'roles_as_opened': 'bool',
                               'confidence': 'str', 'information': 'str', 'evidence': 'str',
                               'anchor': 'str', 'notes': 'str', 'keep_living': 'bool',
                               'confirm_deceased': 'bool'},
                     'run': _verb_claim_review, 'echo': _echo_claim_review, 'reindex': 'source'},
    'claim.new': {'schema': {'source_id': 'str', 'claim_type': 'str', 'value': 'str',
                            'date': 'str', 'place': 'str', 'place_text': 'str',
                            'persons': 'list', 'roles': 'list', 'subtype': 'str', 'status': 'str',
                            'confidence': 'str', 'negated': 'bool', 'claim_id': 'str',
                            'information': 'str', 'evidence': 'str', 'anchor': 'str',
                            'notes': 'str', 'keep_living': 'bool', 'confirm_deceased': 'bool'},
                  'run': _verb_claim_new, 'echo': _echo_claim_new, 'reindex': 'source'},
    'confirm.xref': {'schema': {'claim_a': 'str', 'claim_b': 'str', 'relation': 'str'},
                     'run': _verb_xref, 'echo': _echo_xref, 'reindex': 'full'},
    'confirm.cooccur': {'schema': {'person_a': 'str', 'person_b': 'str', 'source_id': 'str',
                                  'subtype': 'str', 'accept': 'bool'},
                        'run': _verb_cooccur, 'echo': _echo_cooccur, 'reindex': 'source'},
    'confirm.dismiss': {'schema': {'person_a': 'str', 'person_b': 'str',
                                  'not_same_person': 'bool'},
                        'run': _verb_dismiss, 'echo': _echo_dismiss, 'reindex': 'none'},
    # The workbench's "Nothing found" after a search-link click. The writer puts
    # its own search_log row in the index, as capture does, so no rebuild.
    'confirm.search': {'schema': {'person_id': 'str', 'repository': 'str', 'terms': 'str',
                                  'result': 'str'},
                       'run': _verb_search, 'echo': _echo_search, 'reindex': 'none'},
    'confirm.undismiss': {'schema': {'person_a': 'str', 'person_b': 'str',
                                    'not_same_person': 'bool'},
                          'run': _verb_undismiss, 'echo': _echo_undismiss,
                          'reindex': 'none'},
    'person.set-living': {'schema': {'person_id': 'str', 'value': 'str'},
                          'run': _verb_set_living, 'echo': _echo_set_living, 'reindex': 'full'},
    'person.set-profile-photo': {'schema': {'person_id': 'str', 'value': 'str'},
                                 'run': _verb_set_profile_photo, 'echo': _echo_set_profile_photo,
                                 'reindex': 'full'},
    'person.set-sex': {'schema': {'person_id': 'str', 'value': 'str'},
                       'run': _verb_set_sex, 'echo': _echo_set_sex, 'reindex': 'full'},
    'person.new': {'schema': {'name': 'str', 'sex': 'str', 'gender': 'str',
                             'birth': 'str', 'death': 'str', 'person_id': 'str',
                             'birth_place': 'str', 'death_place': 'str',
                             'surname': 'str', 'force': 'bool'},
                   'run': _verb_person_new, 'echo': _echo_person_new, 'reindex': 'full'},
    'person.relate': {'schema': {'person_id': 'str', 'relation_type': 'str', 'target_id': 'str',
                                'subtype': 'str', 'reciprocal': 'bool'},
                      'run': _verb_relate, 'echo': _echo_relate, 'reindex': 'full'},
    # The wireframe's combined add-family: link an existing person, or mint a
    # stub from a typed name and relate to it in one apply (two engine calls,
    # both echoed - the wireframe's own dry-run shows two commands).
    'person.add_family': {'schema': {'person_id': 'str', 'relation_type': 'str',
                                    'target_id': 'str', 'name': 'str', 'sex': 'str',
                                    'gender': 'str', 'birth': 'str', 'birth_place': 'str',
                                    'death': 'str', 'death_place': 'str',
                                    'new_person_id': 'str', 'surname': 'str',
                                    'force': 'bool'},
                          'run': _verb_add_family, 'echo': _echo_add_family, 'reindex': 'full'},
    'person.estimate': {'schema': {'person_id': 'str', 'birth': 'str', 'death': 'str',
                                  'birth_place': 'str', 'death_place': 'str'},
                        'run': _verb_estimate, 'echo': _echo_estimate, 'reindex': 'full'},
    'person.edit': {'schema': {'person_id': 'str', 'section': 'str', 'text': 'str', 'append': 'bool'},
                    'run': _verb_person_edit, 'echo': _echo_person_edit, 'reindex': 'full'},
    'person.note': {'schema': {'person_id': 'str', 'section': 'str', 'text': 'str'},
                    'run': _verb_person_note, 'echo': _echo_person_note, 'reindex': 'full'},
    'person.edit_note': {'schema': {'person_id': 'str', 'section': 'str',
                                    'old_text': 'str', 'text': 'str'},
                         'run': _verb_person_edit_note, 'echo': _echo_person_edit_note,
                         'reindex': 'full'},
    'source.note': {'schema': {'source_id': 'str', 'text': 'str'},
                    'run': _verb_source_note, 'echo': _echo_source_note, 'reindex': 'source'},
    'source.edit_note': {'schema': {'source_id': 'str', 'old_text': 'str', 'text': 'str'},
                         'run': _verb_source_edit_note, 'echo': _echo_source_edit_note,
                         'reindex': 'source'},
    'place.set': {'schema': {'place_id': 'str', 'lat': 'str', 'lon': 'str',
                             'aka': 'str', 'history': 'str'},
                  'run': _verb_place_set, 'echo': _echo_place_set, 'reindex': 'full'},
    'place.note': {'schema': {'place_id': 'str', 'text': 'str'},
                   'run': _verb_place_note, 'echo': _echo_place_note, 'reindex': 'full'},
    'place.edit_note': {'schema': {'place_id': 'str', 'old_text': 'str', 'text': 'str'},
                        'run': _verb_place_edit_note, 'echo': _echo_place_edit_note,
                        'reindex': 'full'},
    'process.file': {'schema': {'file': 'str', 'source_type': 'str', 'title': 'str', 'slug': 'str',
                                'source_id': 'str'},
                     'run': _verb_process, 'echo': _echo_process, 'reindex': 'full'},
    'capture.path': {'schema': {'path': 'str', 'note': 'str', 'title': 'str'},
                     'run': _verb_capture_path, 'echo': _echo_capture_path, 'reindex': 'full'},
    'site.publish': {'schema': {}, 'run': _verb_publish, 'echo': _echo_publish, 'reindex': 'none'},
    'index.rebuild': {'schema': {}, 'run': _verb_index, 'echo': _echo_index, 'reindex': 'none'},
    'home.edit': {'schema': {'text': 'str'}, 'run': _verb_home_edit, 'echo': _echo_home_edit,
                  'line': 'fha site home', 'reindex': 'full'},
}


def _reindex_after(state: ServeState, verb: str, result: Result) -> None:
    """Post-write reindex policy (contract SS6). Caller holds the lock.
    Every saving verb brings the index up to date with one targeted update
    of what it wrote (`_index_catch_up`); publish/index.rebuild need no
    extra reindex.

    Reads the save's `Result.changed` (the files it wrote); the update also
    finds every record file changed since the index last read it, so a save
    whose engine lists nothing is still read."""
    policy = VERBS[verb]['reindex']
    if policy == 'none':
        return
    with heavy_run_lock_or_busy(state.archive_root, 'fha serve') as busy:
        if busy:
            # The write itself is saved. Remember the reindex it still needs:
            # the other command may already have read this file, and then its
            # index looks fresh without the change (`state.pending_reindex`).
            state.pending_reindex.append((policy, {
                'changed': [str(p) for p in (getattr(result, 'changed', None) or [])]}))
            result.add('info', f'Saved. The search index catches up once the other '
                               f'fha command working on this archive finishes ({busy}).')
            return
        _reindex_after_locked(state, policy, result)


def _reindex_after_locked(state: ServeState, policy: str, result) -> None:
    """`_reindex_after`'s work, run with the heavy-run lock held. `result` is
    the save's Result.

    Every save is read by one targeted update (`_index_catch_up`): the files
    it wrote and anything else changed since, so a death that also marks the
    person as no longer living (#246), or a relationship claim that rewrites
    a person's relationships: list, is read with the source it came from.
    No save waits on a full rebuild (#699): a place, home-page or process
    save used to start one, minutes on a large archive."""
    _index_catch_up(state, getattr(result, 'changed', None) or [])


@contextlib.contextmanager
def _turn_for(state: ServeState, words: list[str], line: str):
    """The archive and `state.lock` for one thing he asks for on a page. Yields
    as `turns.my_turn` does: None, or what to tell him when another command
    has the archive for too long. While it waits he can look at pages, and
    `state.waiting` has a line for him that says what for."""
    me, then = threading.get_ident(), 'What you asked for is done right after that.'
    state.waiting[me] = f'The workbench is still bringing the search index up to date. {then}'
    try:
        with turns.my_turn(words, archive_root=state.archive_root, command=line, at_most=turns.A_MINUTE,
                           along_with=state.lock,
                           tell=lambda who: state.waiting.update({me: f'{who} {then}'})) as refused:
            del state.waiting[me]
            yield refused
    finally:
        state.waiting.pop(me, None)


def run_api_run(state: ServeState, verb: str, args: dict, dry_run: bool) -> tuple[int, dict]:
    """Execute one /api/run request. Returns (http_status, payload). The whole
    mutate -> reindex -> invalidate sequence is under the global lock so a
    rebuild can never interleave a write."""
    spec = VERBS.get(verb)
    if spec is None:
        return 400, {'ok': False, 'exit_code': EXIT_FAILURE,
                     'messages': [{'level': 'error',
                                   'text': f'unknown verb {verb!r}. This build allows: '
                                           + ', '.join(sorted(VERBS)) + '.',
                                   'next_step': None}],
                     'changed': [], 'data': {}, 'cli_echo': ''}
    kw, err = _coerce(spec['schema'], args)
    if err:
        return 400, {'ok': False, 'exit_code': EXIT_FAILURE,
                     'messages': [{'level': 'error', 'text': err, 'next_step': None}],
                     'changed': [], 'data': {}, 'cli_echo': ''}

    with _turn_for(state, [verb, '--dry-run'] if dry_run else [verb],
                   spec.get('line') or spec['echo'](kw)) as refused:
        if refused:
            return 200, {**_msg_payload(False, refused), 'cli_echo': spec['echo'](kw)}
        kept = None
        try:
            if dry_run:
                # A preview writes nothing, the scan caches in .cache/ included.
                with scan_caches_read_only():
                    result = spec['run'](state, kw, dry_run)
            else:
                with undo_log.recording([verb], archive_root=state.archive_root, quiet=True,
                                        line=lambda: spec.get('line') or spec['echo'](kw)) as kept:
                    result = spec['run'](state, kw, dry_run)
                    kept.failed = result.exit_code == EXIT_FAILURE
                if kept.notice:
                    result.add('warning', kept.notice)
        except Exception as e:  # noqa: BLE001 - never leak a traceback to the browser
            traceback.print_exc()
            said = [f'the {verb} engine failed: {e}'] + ([kept.notice] if kept and kept.notice else [])
            return 500, {'ok': False, 'exit_code': EXIT_FAILURE,
                         'messages': [{'level': 'error', 'text': text, 'next_step': None} for text in said],
                         'changed': [], 'data': {}, 'cli_echo': spec['echo'](kw)}
        if not dry_run and result.ok:
            try:
                _reindex_after(state, verb, result)
                if verb != 'site.publish':
                    invalidate_snapshot(state)
            except Exception as e:  # noqa: BLE001 - the engine write already
                # landed on disk by this point; letting this escape (like the
                # engine-call except above does) would answer 500/'internal
                # error' and the do_POST wrapper's generic message, so the
                # browser reports "Nothing was written" for a change that
                # already happened - inviting a human to retry it. Surface
                # this as a warning on the still-successful result instead:
                # `changed` below already lists what the engine wrote: only
                # the follow-up refresh failed, and the human needs to know
                # to run it by hand.
                traceback.print_exc()
                result.add(
                    'warning',
                    f'saved, but the search index/snapshot could not refresh '
                    f'automatically ({e}). Run `fha index`, or restart fha serve, '
                    f'to bring the view up to date.',
                    next_step='fha index')

    payload = result.as_dict()
    payload['cli_echo'] = spec['echo'](kw)
    payload['undo'] = kept.way_back if kept else ''
    return 200, payload


# ── Path confinement ─────────────────────────────────────────────────────────────

def _confine_asset_path(state: ServeState, raw: str, must_exist: bool = True
                        ) -> tuple[Path | None, str | None]:
    """Confine a path-shaped /api/run arg (`process.file`'s `file`) to the
    archive tree or an allowed asset root before the engine ever sees it
    (defense in depth). Returns (resolved, error).

    NOT used by `capture.path`: registering a file OUTSIDE the archive tree
    is that verb's whole purpose (see `_verb_capture_path`'s docstring), so
    confining it here would refuse the feature it exists to provide."""
    if not raw or '\x00' in raw:
        return None, 'no path was given.'
    root = state.archive_root.resolve()
    candidate = Path(raw)
    if not candidate.is_absolute():
        candidate = _alias_prefixed_path(state, raw)
    try:
        resolved = candidate.resolve()
    except OSError as e:
        return None, f'that path could not be resolved ({e}).'
    bases = [root]
    for alias in _ASSET_ALIASES:
        try:
            bases.append(resolve_path(alias, state.fha_config, state.archive_root).resolve())
        except Exception:
            pass
    if not any(_within(resolved, b) for b in bases):
        return None, ('that path is outside the archive and its asset folders - '
                      'serve only files things from inside the archive.')
    if must_exist and not resolved.exists():
        return None, f'no file at {raw} (checked under the archive).'
    return resolved, None


def _within(path: Path, base: Path) -> bool:
    try:
        return path == base or path.is_relative_to(base)
    except (ValueError, OSError):
        return False


def _resolve_root_request(state: ServeState, alias: str, relpath: str) -> Path | None:
    """Resolve a GET /root/<alias>/<relpath> to a confined, existing FILE, or
    None. Only photos/documents/inbox aliases; canonical-path confinement to the
    alias's resolved base; no directory listings."""
    if alias not in _ASSET_ALIASES:
        return None
    if '\x00' in relpath or '\\' in relpath:
        return None
    try:
        base = resolve_path(alias, state.fha_config, state.archive_root).resolve()
    except Exception:
        return None
    candidate = (base / relpath)
    try:
        resolved = candidate.resolve()
    except OSError:
        return None
    if not _within(resolved, base):
        return None
    if not resolved.is_file():
        return None
    return resolved


def _resolve_snapshot_request(state: ServeState, url_path: str) -> Path | None:
    """Resolve a static GET to a file under the snapshot site dir, or None. `/`
    maps to index.html. Canonical-path confinement rejects .., encoded dots,
    backslashes, drive letters, NUL."""
    rel = unquote(url_path.lstrip('/'))
    if rel == '' or rel.endswith('/'):
        rel = rel + 'index.html'
    if '\x00' in rel or '\\' in rel:
        return None
    site_dir = state.snapshot_dir.resolve()
    candidate = site_dir / rel
    try:
        resolved = candidate.resolve()
    except OSError:
        return None
    if not _within(resolved, site_dir):
        return None
    if not resolved.is_file():
        return None
    return resolved


# ── Multipart upload parsing ───────────────────────────────────────────────────

def _parse_multipart(content_type: str, body: bytes) -> dict:
    """Minimal multipart/form-data parser (the cgi module is gone in 3.13+).
    Returns {'file': (filename, bytes) | None, 'text': {name: value}}."""
    out = {'file': None, 'text': {}}
    marker = 'boundary='
    idx = content_type.find(marker)
    if idx < 0:
        return out
    boundary = content_type[idx + len(marker):].strip().strip('"')
    if not boundary:
        return out
    delim = ('--' + boundary).encode('latin-1')
    parts = body.split(delim)
    for part in parts:
        if part in (b'', b'--', b'--\r\n', b'\r\n'):
            continue
        part = part.lstrip(b'\r\n')
        if part.startswith(b'--'):
            continue
        header_blob, _, content = part.partition(b'\r\n\r\n')
        if not _:
            continue
        content = content[:-2] if content.endswith(b'\r\n') else content
        headers = header_blob.decode('latin-1', 'replace')
        name = _header_param(headers, 'name')
        filename = _header_param(headers, 'filename')
        if name is None:
            continue
        if filename is not None:
            out['file'] = (filename, content)
        else:
            out['text'][name] = content.decode('utf-8', 'replace')
    return out


def _header_param(headers: str, key: str) -> str | None:
    token = key + '="'
    i = headers.find(token)
    if i < 0:
        return None
    i += len(token)
    j = headers.find('"', i)
    return headers[i:j] if j > i - 1 else None


# Win32 reserved device names: writing to `CON.part` (any extension) hits the
# console device on classic Windows semantics, not a file. Self-inflicted at
# worst (uploads are CSRF-gated), but a plain refusal beats a hung write.
_WIN_RESERVED_NAMES = frozenset(
    {'CON', 'PRN', 'AUX', 'NUL'}
    | {f'COM{i}' for i in range(1, 10)} | {f'LPT{i}' for i in range(1, 10)}
)


def _sanitize_basename(name: str) -> str | None:
    """Basename only, path separators + NUL stripped; reject empty/dot names,
    Windows reserved device names, and trailing dots (Win32 silently strips
    them, which would make the name collide with its dotless sibling)."""
    if not name or '\x00' in name:
        return None
    base = os.path.basename(name.replace('\\', '/'))
    base = base.strip().rstrip('.')
    if base in ('', '.', '..'):
        return None
    if base.split('.')[0].upper() in _WIN_RESERVED_NAMES:
        return None
    return base


def run_api_upload(state: ServeState, filename: str, data: bytes,
                   what: str = '', who: str = '') -> tuple[int, dict]:
    """Write uploaded bytes into inbox/<basename> (collision -> ` -2` stem) plus
    an optional `.notes.md` sidecar. Basename-only, sanitized, confined to the
    resolved inbox root.

    The sidecar is named `<stem>.notes.md` (process.py's `_find_sidecar` rule,
    SPEC §12.1 - `photo.jpg` <-> `photo.notes.md`), never `<full name>.notes.md`,
    or `fha process` would never find it. Its content follows what
    `_read_sidecar` actually consumes: the "what" text becomes the PROSE BODY
    (that is what lands in the scaffolded record's `## Notes`), and the "who"
    hint is written under `people:` - the one frontmatter key `_read_sidecar`
    reads for unresolved names, which it folds into that same body as an
    "unreconciled" line. A sidecar written any other way would sit in the
    inbox looking filed but silently never feed the fields it looks like it
    should."""
    base = _sanitize_basename(filename)
    if base is None:
        return 400, _msg_payload(False, 'that file name is not allowed. Give a plain file name.')
    try:
        inbox = resolve_path('inbox', state.fha_config, state.archive_root).resolve()
    except Exception:
        return 500, _msg_payload(False, 'could not find the inbox folder.')

    # One line per field, collapsed before it goes anywhere near YAML or a
    # record body: a raw newline in a browser-typed note would otherwise
    # inject extra keys into the sidecar's frontmatter.
    what_line = ' '.join(what.split())
    who_line = ' '.join(who.split())
    has_note = bool(what_line or who_line)

    def _sidecar_name(dest_name: str) -> str:
        return os.path.splitext(dest_name)[0] + '.notes.md'

    line = f'Put {base} in the inbox (in the workbench)'
    with (_turn_for(state, ['upload'], line) as refused,
          contextlib.nullcontext() if refused else
          undo_log.recording(['upload'], archive_root=state.archive_root, line=line) as kept):
        if refused:
            return 200, _msg_payload(False, refused)
        inbox.mkdir(parents=True, exist_ok=True)
        dest = inbox / base
        stem, ext = os.path.splitext(base)
        n = 2
        # A note's sidecar shares the ASSET's stem, not its full name (same
        # rule as above) - so a pre-existing sidecar at the stem's name must
        # bump the destination exactly like a collision on the asset name
        # itself, regardless of whether THIS upload adds a note: `_find_sidecar`/
        # `gather_inbox` pair an asset with any same-stem sidecar it finds,
        # so filing a bare `foo.jpg` next to an unrelated pre-existing
        # `foo.notes.md` would silently attach that stranger's note to this
        # source. The write below lands at `dest.name + '.part'` first
        # (write-then-atomic-replace); a PRE-EXISTING file at that exact
        # `.part` name - a genuine partial download someone left in the
        # inbox - must bump the destination too, or the write below clobbers
        # it before the rename ever happens.
        while (dest.exists() or (inbox / _sidecar_name(dest.name)).exists()
               or (inbox / (dest.name + '.part')).exists()):
            dest = inbox / f'{stem} -{n}{ext}'
            n += 1
        # Confirm the final destination is still inside the inbox (belt + braces).
        if not _within(dest.resolve() if dest.exists() else dest, inbox):
            return 400, _msg_payload(False, 'refused - the destination escaped the inbox.')
        tmp = inbox / (dest.name + '.part')
        try:
            tmp.write_bytes(data)
            tmp.replace(dest)
        except OSError as e:
            with contextlib.suppress(OSError):
                tmp.unlink()
            return 500, _msg_payload(False, f'could not write the file: {e}')
        written = [str(dest)]
        sidecar_error: str | None = None
        if has_note:
            sidecar = inbox / _sidecar_name(dest.name)
            lines = ['---', f'noted: {time.strftime("%Y-%m-%d")}']
            if who_line:
                lines.append(f'people: {yaml_inline([who_line])}')
            lines.append('---')
            lines.append('')
            lines.append(what_line if what_line else '*(uploaded with a name hint - no note given)*')
            lines.append('')
            try:
                sidecar.write_text('\n'.join(lines), encoding='utf-8')
                written.append(str(sidecar))
            except OSError as e:
                # The asset itself is already safely saved (written above) -
                # only the note sidecar failed. Report it as a warning rather
                # than swallowing it: a silent 200 here would tell the human
                # their note was kept when it was actually lost.
                sidecar_error = str(e)
        snapshot_error: str | None = None
        try:
            invalidate_snapshot(state)
        except Exception as e:  # noqa: BLE001 - the file(s) already landed on
            # disk by this point; letting this escape (uncaught, like an
            # engine exception) would answer do_POST's generic 500/'internal
            # error', and the workbench renders that as "Upload refused" for
            # a file that is actually already safely in the inbox - inviting
            # a human to re-upload it and create a duplicate. Report it as a
            # warning on the still-successful response instead (same shape
            # as round 5's run_api_run reindex/snapshot-invalidation fix).
            traceback.print_exc()
            snapshot_error = str(e)

    if sidecar_error is not None:
        payload = _msg_payload(
            True,
            f'added inbox/{dest.name}, but the note could not be saved: '
            f'{sidecar_error}. The file itself is safe - add the note by hand '
            f'beside it (inbox/{_sidecar_name(dest.name)}), or re-upload once '
            'the problem is fixed.',
        )
        payload['messages'][0]['level'] = 'warning'
    else:
        payload = _msg_payload(True, f'added inbox/{dest.name}'
                               + (' with a note beside it' if len(written) > 1 else ''))
        # Wireframe (inbox.html Applied step): say what happens next, not just
        # what landed - the guidance is the difference between an inbox that
        # teaches and a bare confirmation.
        payload['messages'].append({
            'level': 'info',
            'text': 'It waits there until you click "File as a source...", run '
                    '`fha process`, or ask Claude to process the inbox.',
            'next_step': None,
        })
    if snapshot_error is not None:
        payload['messages'].append({
            'level': 'warning',
            'text': f'the file was saved, but the workbench view could not refresh '
                    f'automatically ({snapshot_error}). Reload the page, or restart '
                    'fha serve, to see it.',
            'next_step': None,
        })
    payload['changed'] = written
    payload['undo'] = kept.way_back
    return 200, payload


def _alias_prefixed_path(state: ServeState, raw: str) -> Path:
    """Resolve a RELATIVE path that may be alias-prefixed (`inbox/foo.jpg`,
    `documents/census/x.jpg` - the shape `gather_inbox`/`gather_review` hand
    to the open/process APIs) through that alias's CONFIGURED root, falling
    back to a plain archive-root join for anything else.

    `fha.yaml`'s `roots:` mapping may point photos/documents/inbox OUTSIDE
    the archive root (AGENTS_TOOLING's config-surface check) - `Path(raw)`
    joined straight onto `archive_root` silently produces the wrong location
    (and then a false "file not found") whenever the alias in question is
    remapped, because the string's `<alias>/` prefix was never resolved
    through `resolve_path`, only assumed to mean `archive_root/<alias>/…`."""
    for alias in _ASSET_ALIASES:
        prefix = alias + '/'
        if raw == alias or raw.startswith(prefix):
            try:
                base = resolve_path(alias, state.fha_config, state.archive_root)
            except Exception:
                break
            rest = raw[len(prefix):] if raw.startswith(prefix) else ''
            return (base / rest) if rest else base
    return state.archive_root / raw


def run_api_open(state: ServeState, path: str) -> tuple[int, dict]:
    """OS-open a record/asset file after confinement (contract SS8). The target
    must resolve under the archive root or an allowed asset root."""
    if not path or '\x00' in path:
        return 400, _msg_payload(False, 'no path was given.')
    root = state.archive_root.resolve()
    candidate = Path(path)
    if not candidate.is_absolute():
        candidate = _alias_prefixed_path(state, path)
    try:
        resolved = candidate.resolve()
    except OSError as e:
        return 400, _msg_payload(False, f'that path could not be resolved ({e}).')
    bases = [root]
    for alias in _ASSET_ALIASES:
        try:
            bases.append(resolve_path(alias, state.fha_config, state.archive_root).resolve())
        except Exception:
            pass
    if not any(_within(resolved, b) for b in bases):
        return 403, _msg_payload(False, 'that file is outside the archive - serve will not open it.')
    if not resolved.exists():
        return 404, _msg_payload(False, f'no file at {path}.')
    try:
        _os_open(resolved)
    except Exception as e:  # noqa: BLE001
        return 500, _msg_payload(False, f'could not open the file ({e}). Open it from Explorer instead.')
    return 200, _msg_payload(True, f'opened {resolved.name} in your usual editor.')


# The tkinter one-shot behind /api/pickfile. Runs in a SUBPROCESS, not this
# process: Tk is not thread-safe, and every serve request runs on its own
# thread - a fresh interpreter per pick sidesteps the whole class of
# Tk-reused-across-threads crashes for the price of one process spawn.
# The chosen path is the subprocess's single stdout line ('' on cancel).
_PICKFILE_SNIPPET = (
    'import tkinter, tkinter.filedialog\n'
    'root = tkinter.Tk()\n'
    'root.withdraw()\n'
    'root.attributes("-topmost", True)\n'
    'print(tkinter.filedialog.askopenfilename(parent=root) or "")\n'
)


def run_api_pickfile(state: ServeState) -> tuple[int, dict]:
    """Open the OS's own file-picker window and return the chosen path.

    Exists because a browser cannot hand a page the full path of a local
    file (a security rule of every browser) - but the register-by-path flow
    needs exactly that path, unmoved and uncopied. serve runs on the same
    machine as the browser, so IT opens the native dialog and passes the
    choice back. Nothing is read, moved, or registered here - the path just
    lands in the form field, and registering still goes through the normal
    capture.path preview/apply.

    One dialog at a time (`state.pick_lock`); a second click while one is
    open gets a plain pointer to the existing window rather than a stack of
    dialogs. Machines without tkinter (some minimal Pythons) get a plain
    "type the path instead" - the text field keeps working either way."""
    import subprocess
    if not state.pick_lock.acquire(blocking=False):
        return 200, _msg_payload(False, 'a file-picker window is already open - look for it '
                                        'on your desktop (it may be behind this window).')
    try:
        proc = subprocess.run(
            [sys.executable, '-c', _PICKFILE_SNIPPET],
            capture_output=True, text=True, timeout=600,
        )
        if proc.returncode != 0:
            return 200, _msg_payload(False, 'this computer could not open a file-picker window. '
                                            'Type or paste the full path into the field instead.')
        path = (proc.stdout or '').strip()
        payload = _msg_payload(True, f'picked {path}' if path else 'no file chosen.')
        payload['data'] = {'path': path}
        return 200, payload
    except subprocess.TimeoutExpired:
        return 200, _msg_payload(False, 'the file-picker window sat unanswered for 10 minutes '
                                        'and was closed. Click browse again, or type the path.')
    except Exception as e:  # noqa: BLE001 - a picker failure becomes a plain message
        return 200, _msg_payload(False, f'could not open a file picker ({e}). Type or paste '
                                        'the full path into the field instead.')
    finally:
        state.pick_lock.release()


def _os_open(path: Path) -> None:
    """Open a file with the OS default handler. Windows is the target
    (os.startfile); other platforms fall back to open/xdg-open."""
    if sys.platform.startswith('win'):
        os.startfile(str(path))  # type: ignore[attr-defined]  # noqa: S606 - Windows default handler
    elif sys.platform == 'darwin':
        import subprocess
        subprocess.Popen(['open', str(path)])
    else:
        import subprocess
        subprocess.Popen(['xdg-open', str(path)])


def _msg_payload(ok: bool, text: str) -> dict:
    return {'ok': ok, 'exit_code': EXIT_CLEAN if ok else EXIT_FAILURE,
            'messages': [{'level': 'info' if ok else 'error', 'text': text, 'next_step': None}],
            'changed': [], 'data': {}}


# ── The HTTP handler ────────────────────────────────────────────────────────────

def _parse_byte_range(header: str | None, size: int):
    """Read one `Range: bytes=...` header against a file of `size` bytes.

    Returns `(first, last)` (inclusive) for a single satisfiable range,
    'unsatisfiable' when it starts past the end (answer 416), or None when
    the whole file should be sent: no header, another unit, several ranges,
    or text that is not a range at all (RFC 9110 says to ignore those)."""
    if not header:
        return None
    unit, _, spec = header.partition('=')
    if unit.strip().lower() != 'bytes':
        return None
    spec = spec.strip()
    if not spec or ',' in spec:
        return None
    first, dash, last = spec.partition('-')
    first, last = first.strip(), last.strip()
    if not dash or not (first.isascii() and last.isascii()):
        return None
    if first == '':                       # suffix: the last n bytes
        if not last.isdigit():
            return None
        n = int(last)
        if n == 0 or size == 0:
            return 'unsatisfiable'
        return max(size - n, 0), size - 1
    if not first.isdigit() or (last and not last.isdigit()):
        return None
    a = int(first)
    b = int(last) if last else size - 1
    if last and b < a:
        return None
    if a >= size:
        return 'unsatisfiable'
    return a, min(b, size - 1)


class _Handler(BaseHTTPRequestHandler):
    server_version = 'fha-serve'
    protocol_version = 'HTTP/1.1'

    @property
    def state(self) -> ServeState:
        return self.server.state  # type: ignore[attr-defined]

    # -- security gates --

    def _host_ok(self) -> bool:
        """Host header hostname must be 127.0.0.1 or localhost (DNS-rebinding
        defense). The port part (if present) is whatever port actually reached
        this 127.0.0.1-bound socket, so the hostname is the real check: a page on
        evil.com that rebinds DNS to 127.0.0.1 still sends `Host: evil.com` and is
        refused here."""
        host = (self.headers.get('Host') or '').strip().lower()
        if not host:
            return False
        # Strip the optional :port (rsplit so an IPv6 literal would not be
        # mangled; only bracketless localhost/127.0.0.1 are allowed anyway).
        hostname = host.rsplit(':', 1)[0] if ':' in host and not host.endswith(':') else host
        hostname = hostname.strip('[]')
        return hostname in ('127.0.0.1', 'localhost')

    def _csrf_ok(self) -> bool:
        token = self.headers.get('X-FHA-CSRF') or ''
        # Compare as bytes: compare_digest on str raises TypeError for
        # non-ASCII, and a garbage header must be a plain 403, not an error.
        return hmac.compare_digest(token.encode('utf-8', 'replace'),
                                   self.state.csrf_token.encode('utf-8'))

    # -- response helpers --

    def _send(self, code: int, body: bytes, content_type: str, headers: tuple = ()) -> None:
        # Every page with a note goes out here, so an update of the tools under
        # a running workbench is said on whichever page he opens next.
        if content_type.startswith('text/html') and _tools_updated():
            body = _insert_note(body, _note_html(_TOOLS_UPDATED_TEXT))
        self.send_response(code)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        for name, value in headers:
            self.send_header(name, value)
        if self.close_connection:
            # A caller (currently only `_read_body`'s over-cap/unparseable
            # path) already decided this socket must not be reused for
            # keep-alive - setting the flag alone stops THIS server's loop
            # from reading another request off it (see BaseHTTPRequestHandler
            # .handle), but the client also needs the header to know not to
            # try. Sending it here, once, covers every 4xx/5xx this method
            # renders rather than repeating the header at each call site.
            self.send_header('Connection', 'close')
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(body)

    def _send_json(self, code: int, payload: dict) -> None:
        self._send(code, json.dumps(payload).encode('utf-8'), 'application/json; charset=utf-8')

    def _send_text(self, code: int, text: str) -> None:
        self._send(code, text.encode('utf-8'), 'text/plain; charset=utf-8')

    def _reject(self, code: int, text: str) -> None:
        self._send_text(code, text)

    def _not_found(self) -> None:
        self._send_text(404, 'Not found.\n\nfha serve serves this archive at:\n'
                        '  /            the home page\n'
                        '  /persons/... /sources/... /places/...   record pages\n'
                        '  /review      the open facts waiting for your yes or no\n'
                        '  /review/pairs      records that agree or conflict\n'
                        '  /review/together   people who keep appearing together\n'
                        '  /inbox       the inbox\n'
                        '  /root/{photos,documents,inbox}/...   asset files\n')

    # -- routing --

    def do_HEAD(self) -> None:
        self.do_GET()

    def do_GET(self) -> None:
        if not self._host_ok():
            self._reject(403, 'Refused: unexpected Host header (fha serve is 127.0.0.1 only).')
            return
        parsed = urlsplit(self.path)
        path = parsed.path
        # The "Try again" link on a failed-rebuild page (`_refuse_failed_rebuild`).
        retry = 'retry' in parse_qs(parsed.query)
        try:
            if path == '/api/find':
                self._handle_find(parse_qs(parsed.query))
                return
            if path == '/api/waiting':
                self._send_json(200, {'text': (list(self.state.waiting.values()) or [''])[-1]})
                return
            if path.startswith('/root/'):
                self._handle_root_asset(path)
                return
            if path in ('/review', '/review/pairs', '/review/together'):
                rebuild = ensure_snapshot(self.state, retry=retry)
                if _snapshot_rebuild_failed(rebuild) and not _snapshot_busy(rebuild):
                    self._refuse_failed_rebuild(rebuild, path)
                    return
                try:
                    self._handle_review(path, parse_qs(parsed.query))
                except _IndexBusy:
                    self._refuse_index_busy()
                return
            if path == '/inbox':
                rebuild = ensure_snapshot(self.state, retry=retry)
                if _snapshot_rebuild_failed(rebuild) and not _snapshot_busy(rebuild):
                    self._refuse_failed_rebuild(rebuild, path)
                    return
                inbox_data = gather_inbox(self.state)
                try:
                    review_count = len(_cached_review_data(
                        self.state, wait=_INDEX_WAIT_SECONDS)['items'])
                except _IndexBusy:
                    # The inbox itself is a folder listing; only the bar's
                    # review count needs the index. Show the last one known.
                    memo = self.state._review_memo
                    if memo is None:
                        self._refuse_index_busy()
                        return
                    review_count = len(memo[1]['items'])
                self._render_page('inbox.html', inbox_data, title='Inbox',
                                  review_count=review_count,
                                  inbox_count=len(inbox_data['items']))
                return
            if path.startswith('/api/'):
                self._not_found()
                return
            # Static snapshot file. A style sheet, script or picture belongs to
            # a page that asked for the state of the files a moment ago: it is
            # sent as it is, without listing every record file again for it.
            resolved = _resolve_snapshot_request(self.state, path)
            if (resolved is not None and resolved.suffix.lower() not in ('.html', '.htm')
                    and _pages_on_show(self.state)):
                self._send_file(resolved)
                return
            rebuild = ensure_snapshot(self.state, retry=retry)
            busy = _snapshot_busy(rebuild)
            building = _snapshot_building(rebuild)
            if _snapshot_rebuild_failed(rebuild) and not busy:
                self._refuse_failed_rebuild(rebuild, path)
                return
            resolved = _resolve_snapshot_request(self.state, path)
            # Only a page is filled in for this session. Style sheets,
            # scripts and pictures are served as they are, whoever built
            # them: /review and /inbox are drawn live and need them.
            is_page = resolved is None or resolved.suffix.lower() in ('.html', '.htm')
            if (busy or building) and is_page and not _pages_on_show(self.state):
                if busy:
                    self._reject(503, f'Another fha command is working on this archive ({busy}). '
                                      'The workbench pages are built once it is done: reload '
                                      'this page when it finishes.')
                else:
                    self._reject(503, 'The workbench is building its pages, which can take a '
                                      'few minutes on an archive this size: reload this page '
                                      'in a while. Review and Inbox open as soon as the '
                                      'search index is up to date: /review, /inbox.')
                return
            if resolved is None:
                self._not_found()
                return
            if is_page:
                # The page as last built, with this session's values in it and
                # the note it needs (`_send` adds the one about updated tools).
                try:
                    page = resolved.read_bytes()
                except OSError:
                    self._not_found()
                    return
                own = _is_own_page(self.state, resolved)
                if not own:         # the token is for the tools' own pages
                    page = _fill_page(self.state, page)
                if busy:
                    page = _with_busy_note(page, busy)
                elif building:
                    page = _insert_note(page, _building_page_note(self.state))
                self._send(200, page, 'text/html; charset=utf-8',
                           _OWN_PAGE_HEADERS if own else ())
                return
            self._send_file(resolved)
        except Exception:  # noqa: BLE001 - never leak a traceback to the browser
            traceback.print_exc()
            self._reject(500, 'fha serve hit an internal error - see the terminal it runs in.')

    def _handle_review(self, path: str, query: dict) -> None:
        """/review and the two pages behind it. The servebar's number is always
        the open facts he has not looked at, the length of the queue that is
        gathered once per change and kept (`_cached_review_data`). Raises
        `_IndexBusy` when the index is not ready in time."""
        state = self.state
        queue = _cached_review_data(state, wait=_INDEX_WAIT_SECONDS)
        waiting = len(queue['items'])

        def asked(name: str) -> str:
            return (query.get(name) or [''])[0]

        if path == '/review':
            parked = asked('show') == 'parked'
            page = _review_page(gather_review(state, parked=True) if parked else queue,
                                _requested_page(asked('page')))
            # A copy: the queue's own items are kept, and what other records
            # say is worked out afresh for each page drawn.
            page['items'] = [dict(item) for item in page['items']]
            _add_other_records(state, page['items'])
            self._render_page('review.html', page, title='Review', review_count=waiting)
            return
        # One folder further down than /review, for the links in the page.
        deeper = {'root_prefix': '..', 'page_type': 'review'}
        if path == '/review/together':
            data = {**_cached_together(state, wait=_INDEX_WAIT_SECONDS),
                    'remembered': queue['remembered']}
            self._render_page('workbench/review_together.html', {**data, **deeper},
                              title='People who keep appearing together', review_count=waiting)
            return
        one = asked('person') or asked('fact')
        data = (gather_pairs_of(state, one, _requested_page(asked('page'))) if one
                else gather_pairs(state, asked('after')))
        self._render_page('workbench/review_pairs.html', {**data, **deeper, 'one': one, 'at_start': not asked('after')},
                          title='Records that agree or conflict', review_count=waiting)

    def do_POST(self) -> None:
        if not self._host_ok():
            self._reject(403, 'Refused: unexpected Host header (fha serve is 127.0.0.1 only).')
            return
        if not self._csrf_ok():
            self._reject(403, 'Refused: missing or wrong security token. Restart the page you '
                              'opened from fha serve (reload it) and try again.')
            return
        parsed = urlsplit(self.path)
        path = parsed.path
        try:
            if path == '/api/run':
                self._handle_run()
            elif path == '/api/upload':
                self._handle_upload()
            elif path == '/api/open':
                self._handle_open()
            elif path == '/api/pickfile':
                self._handle_pickfile()
            elif path == '/api/reindex':
                self._handle_reindex()
            else:
                self._not_found()
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            self._send_json(500, _msg_payload(False, 'fha serve hit an internal error - see the terminal.'))

    # -- handlers --

    def _read_body(self, cap: int = _MAX_UPLOAD_BYTES) -> bytes | None:
        """Read exactly Content-Length bytes, or None when the declared
        length is unusable (unparseable) or over `cap`.

        A `None` return is always followed by the caller sending a 4xx with
        NOTHING drained from the socket. On HTTP/1.1 keep-alive that is a
        desync bug: the next request `handle_one_request` reads off this same
        connection would start mid-body of the one just refused, and every
        request after that misreads too. Actually draining an over-cap body
        (which this cap exists precisely to avoid reading - up to a GiB) is
        worse than the fix: `self.close_connection = True` tells
        `BaseHTTPRequestHandler.handle`'s loop to close the socket after this
        response instead of waiting for another request on it, and `_send`
        mirrors that with a `Connection: close` header so the CLIENT also
        knows not to reuse it."""
        try:
            length = int(self.headers.get('Content-Length') or 0)
        except ValueError:
            self.close_connection = True
            return None
        if length < 0 or length > cap:
            self.close_connection = True
            return None
        return self.rfile.read(length) if length else b''

    def _handle_run(self) -> None:
        body = self._read_body(cap=32 * 1024 * 1024)
        if body is None:
            self._send_json(413, _msg_payload(False, 'request too large.'))
            return
        try:
            req = json.loads(body or b'{}')
        except json.JSONDecodeError:
            self._send_json(400, _msg_payload(False, 'the request body was not valid JSON.'))
            return
        verb = req.get('verb')
        args = req.get('args') or {}
        # Defense in depth: dry_run defaults to TRUE. Only an explicit false runs.
        dry_run = not (req.get('dry_run') is False)
        if not isinstance(args, dict):
            self._send_json(400, _msg_payload(False, '"args" must be an object.'))
            return
        code, payload = run_api_run(self.state, verb, args, dry_run)
        self._send_json(code, payload)

    def _handle_upload(self) -> None:
        ctype = self.headers.get('Content-Type') or ''
        if 'multipart/form-data' not in ctype:
            self._send_json(400, _msg_payload(False, 'upload must be multipart/form-data.'))
            return
        body = self._read_body()
        if body is None:
            self._send_json(413, _msg_payload(False, 'that file is too large (limit 1 GiB).'))
            return
        parsed = _parse_multipart(ctype, body)
        if not parsed['file']:
            self._send_json(400, _msg_payload(False, 'no file was in the upload.'))
            return
        filename, data = parsed['file']
        text = parsed['text']
        # Wireframe: the File field is editable, so 'IMG_2043.jpg' can land as
        # a meaningful name. A typed override goes through the exact same
        # `_sanitize_basename` confinement as the multipart name.
        typed = (text.get('filename') or '').strip()
        if typed:
            filename = typed
        code, payload = run_api_upload(self.state, filename, data,
                                       what=text.get('what', ''), who=text.get('who', ''))
        self._send_json(code, payload)

    def _handle_open(self) -> None:
        body = self._read_body(cap=64 * 1024)
        try:
            req = json.loads(body or b'{}')
        except json.JSONDecodeError:
            self._send_json(400, _msg_payload(False, 'the request body was not valid JSON.'))
            return
        code, payload = run_api_open(self.state, req.get('path', ''))
        self._send_json(code, payload)

    def _handle_pickfile(self) -> None:
        # No fields are read from the body, but it must still be drained so a
        # stray Content-Length can't desync the next keep-alive request (see
        # `_read_body`'s docstring - same shape as `_handle_reindex`).
        body = self._read_body(cap=64 * 1024)
        if body is None:
            self._send_json(413, _msg_payload(False, 'request too large.'))
            return
        code, payload = run_api_pickfile(self.state)
        self._send_json(code, payload)

    def _handle_reindex(self) -> None:
        # This route reads no fields from a body - but unlike the other POST
        # handlers it never called `_read_body` at all, so any body the
        # caller sent (a stray Content-Length from a generic fetch()
        # wrapper) was left undrained on the socket, desyncing the next
        # request on the same keep-alive connection (see `_read_body`'s
        # docstring). A small bound is enough since none is ever expected.
        body = self._read_body(cap=64 * 1024)
        if body is None:
            self._send_json(413, _msg_payload(False, 'request too large.'))
            return
        with self.state.lock, heavy_run_lock_or_busy(self.state.archive_root, 'fha serve') as busy:
            if not busy:
                _full_index_rebuild(self.state)
                invalidate_snapshot(self.state)
        if busy:
            self._send_json(200, _msg_payload(False, heavy_run_busy_text(busy)))
            return
        self._send_json(200, _msg_payload(True, 'index rebuilt; pages will refresh.'))

    def _handle_find(self, query: dict) -> None:
        q = (query.get('q', [''])[0] or '').strip()
        kind_raw = query.get('kind', [None])[0]
        try:
            limit = int(query.get('limit', ['20'])[0])
        except ValueError:
            limit = 20
        limit = max(1, min(limit, 50))
        # Same validation the CLI's --kind gets: an unknown kind is a plain
        # 400 naming the valid list, never a silent empty result set (the
        # "unknown verb is a plain 400" rule; catches a typo'd data-wb-kind).
        kinds, kind_err = find_mod._parse_kind_filter(kind_raw or None)
        if kind_err is not None:
            self._reject(400, kind_err)
            return
        # `coverage` is the same sentence `fha find --text` prints and
        # `fha find --json` puts on stderr (find._searchable_text_note, D14):
        # how many of this archive's sources hold no text a search can read.
        # The workbench box would otherwise be the one search surface that
        # answers with silence and no caveat - and silence read as a finding is
        # what #46 is a record of. Null when there is nothing to caveat; the
        # front end renders it only for the whole-archive search bar.
        #
        # A `kind`-filtered request therefore gets no coverage at all: the
        # engine skips the count for a filtered search (see
        # search_json_with_coverage), because the person and place pickers ask
        # "which record do you mean", never "what does the archive say", and
        # the count is two indexed scans per debounced keystroke. It is skipped
        # rather than recomputed over the filtered rows - a filtered count
        # would be a second, different answer to the same question.
        results, coverage = find_mod.search_json_with_coverage(
            self.state.archive_root, self.state.fha_config,
            q, kinds=kinds, limit=limit)
        self._send_json(200, {'results': results, 'coverage': coverage})

    def _handle_root_asset(self, path: str) -> None:
        rest = unquote(path[len('/root/'):])
        alias, _, relpath = rest.partition('/')
        resolved = _resolve_root_request(self.state, alias, relpath)
        if resolved is None:
            self._reject(404, 'Not found or not allowed.')
            return
        self._send_file(resolved)

    def _send_file(self, path: Path) -> None:
        """Stream `path` to the client in `_STREAM_CHUNK_SIZE` chunks instead
        of reading it whole into memory first.

        For someone playing a long interview recording in the workbench, this
        is what lets the slider jump to a moment: a browser can only seek an
        `<audio>`/`<video>` element when the server answers `Range` requests.
        One `bytes=a-b`, `a-` or `-n` range gets a 206 with Content-Range;
        a start past the end gets 416. Several ranges, a malformed header or
        an `If-Range` are answered with the whole file and a 200, which HTTP
        allows and every player copes with. HEAD sends headers only."""
        ctype, _ = mimetypes.guess_type(str(path))
        try:
            size = path.stat().st_size
            f = path.open('rb')
        except OSError:
            self._not_found()
            return
        try:
            start, length = 0, size
            status = 200
            rng = None
            if 'If-Range' not in self.headers:
                rng = _parse_byte_range(self.headers.get('Range'), size)
            if rng == 'unsatisfiable':
                self.send_response(416)
                self.send_header('Content-Range', f'bytes */{size}')
                self.send_header('Content-Length', '0')
                self.send_header('Cache-Control', 'no-store')
                self.send_header('X-Content-Type-Options', 'nosniff')
                self.end_headers()
                return
            if rng is not None:
                start, end = rng
                length = end - start + 1
                status = 206
            self.send_response(status)
            self.send_header('Content-Type', ctype or 'application/octet-stream')
            self.send_header('Content-Length', str(length))
            self.send_header('Accept-Ranges', 'bytes')
            if status == 206:
                self.send_header('Content-Range', f'bytes {start}-{start + length - 1}/{size}')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.end_headers()
            if self.command != 'HEAD':
                try:
                    if start:
                        f.seek(start)
                    remaining = length
                    while remaining > 0:
                        chunk = f.read(min(_STREAM_CHUNK_SIZE, remaining))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        remaining -= len(chunk)
                except (ConnectionAbortedError, BrokenPipeError, ConnectionResetError):
                    # The client went away mid-download (closed tab, or a
                    # player dropping the connection to seek) - not a server
                    # error, nothing to log or retry.
                    pass
        finally:
            f.close()

    def _refuse_index_busy(self) -> None:
        """503 while the search index is being rebuilt (minutes on a large
        archive): say so, and reload by itself, rather than leave the page
        spinning with no word of why."""
        body = ('<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
                '<meta http-equiv="refresh" content="5"><title>fha serve</title></head>'
                '<body style="font:16px/1.5 sans-serif;max-width:44em;margin:2em auto;padding:0 1em">'
                '<h1>One moment</h1><p>The index is being brought up to date; this page will '
                'be ready in a moment. It reloads by itself every few seconds, or reload it '
                'shortly. Nothing you saved is lost.</p></body></html>')
        self._send(503, body.encode('utf-8'), 'text/html; charset=utf-8')

    def _refuse_failed_rebuild(self, rebuild: Result, path: str) -> None:
        """503 for a page rebuild that failed: what went wrong, in the
        build's own words, and a "Try again" link. A reload alone does not
        start the same build again while nothing has changed
        (`ensure_snapshot`), so the link is how to retry once it is fixed."""
        lines = [m.text for m in rebuild.messages if m.level == 'error'] or [
            _snapshot_failure_message(rebuild)]
        items = ''.join(f'<li>{html_escape(t)}</li>' for t in lines)
        body = ('<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
                '<title>fha serve</title></head><body style="font:16px/1.5 sans-serif;'
                'max-width:44em;margin:2em auto;padding:0 1em">'
                '<h1>fha serve could not refresh its view</h1>'
                f'<ul>{items}</ul>'
                '<p>The archive itself is unchanged. Once the problem above is fixed, '
                f'<a href="{html_escape(path)}?retry=1">try again</a>.</p></body></html>')
        self._send(503, body.encode('utf-8'), 'text/html; charset=utf-8')

    def _render_page(self, template: str, data: dict, *, title: str,
                     review_count: int | None = None, inbox_count: int | None = None) -> None:
        ctx = _workbench_context(self.state, review_count=review_count, inbox_count=inbox_count)
        ctx.update(data)
        ctx['page_title'] = title
        ctx.setdefault('page_type', site_sections.page_type(template))
        try:
            tmpl = self.state.env.get_template(template)
            html_out = tmpl.render(**ctx)
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            self._reject(500, f'could not render {template}: {e}')
            return
        self._send(200, html_out.encode('utf-8'), 'text/html; charset=utf-8')

    def log_message(self, fmt, *args):  # noqa: A003 - quiet the default stderr spam
        pass


# ── Serving loop + CLI ──────────────────────────────────────────────────────────

def _first_snapshot(state: ServeState) -> bool:
    """Build the first snapshot up front so the first page render is instant.

    When another long fha command holds the archive, serve starts anyway and
    says so: the review and inbox pages work at once, and the built pages
    come on the first page load after that command finishes.

    On a large archive the build takes minutes, so serve waits only
    `_BUILD_WAIT_SECONDS` for it, then starts anyway and lets it finish in
    the background: the pages the last session left are shown meanwhile,
    with a note, or a "reload in a while" page when there are none. Returns
    True when the build is still running."""
    rebuild = ensure_snapshot(state)
    busy = _snapshot_busy(rebuild)
    if busy:
        print(f'  Another fha command is working on this archive ({busy}); the '
              'workbench pages will be ready once it finishes.')
    if not _snapshot_building(rebuild):
        return False
    if _pages_on_show(state):
        print('  Building fresh pages in the background (a few minutes on an archive this '
              'size). Until then you see the pages from your last session, marked as such.')
    else:
        print('  Building the workbench pages in the background (a few minutes on an '
              'archive this size). Review and Inbox open as soon as the search index is '
              'up to date.')
    return True


def _resolved_port(args: argparse.Namespace) -> int:
    """The bind port `_cmd_serve` uses: `--port`'s value, or DEFAULT_PORT when
    `--port` is genuinely ABSENT.

    `int(getattr(args, 'port', None) or DEFAULT_PORT)` looks equivalent but is
    not: `0 or DEFAULT_PORT` evaluates to `DEFAULT_PORT` because `0` is falsy,
    so an explicit `--port 0` (a legal bind request - "any free port," what the
    test suite passes) silently became 8765 and never reached preflight/bind.
    Only `None` (the argument truly not given) should fall back; any int the
    user typed, including 0, must pass through untouched."""
    port = getattr(args, 'port', None)
    return DEFAULT_PORT if port is None else int(port)


def _cmd_serve(args: argparse.Namespace) -> int:
    archive_root = resolve_root_arg(args)
    if archive_root is None:
        return EXIT_FAILURE
    port = _resolved_port(args)

    pre = run_serve_preflight(archive_root, port=port)
    for m in pre.messages:
        if m.level in ('error', 'warning'):
            prefix = 'ERROR' if m.level == 'error' else 'WARNING'
            print(f'{prefix}: {m.text}', file=sys.stderr)
    if not pre.ok:
        return pre.exit_code

    fha_config = pre.data['fha_config']

    # Bind BEFORE building state/snapshot: `--port 0` asks the OS for a free
    # port, and only the bound socket knows what it actually got. Binding
    # first (rather than after ensure_snapshot) keeps the snapshot's embedded
    # `port:` context - which workbench pages read to build their own API
    # URLs - and the printed/opened URL honest for the ephemeral-port path
    # the test suite relies on; building the snapshot against the requested
    # port (still 0) would bake a dead URL into every rendered page.
    try:
        httpd = ThreadingHTTPServer(('127.0.0.1', port), _Handler)
    except OSError:
        print(f'ERROR: port {port} is busy - close the other serve window or pass '
              f'`--port {port + 1}`.', file=sys.stderr)
        return EXIT_FAILURE
    port = httpd.server_address[1]

    state = ServeState(archive_root, fha_config, port)
    httpd.state = state  # type: ignore[attr-defined]

    building = _first_snapshot(state)
    # While the pages build in the background the review count may still be
    # being worked out (it waits for the index): the banner does
    # not wait for it, the servebar shows it once known.
    review_count = _peek_review_count(state) if building else _cached_review_count(state)
    inbox_count = _cached_inbox_count(state)

    url = f'http://127.0.0.1:{port}/'
    print('')
    print(f'  {state.site_title}')
    print(f'  serving at  {url}')
    print('  this machine only - no network, no auth')
    print('  linked view (unredacted - private; sharing still goes through '
          '`fha site --full`)')
    print(f'  Review: {"still counting" if review_count is None else review_count}'
          f'   Inbox: {inbox_count}')
    if pre.data.get('index_built'):
        print('  (rebuilt the search index first)')
    print('  stop: Ctrl-C (nothing is lost)')
    print('')
    sys.stdout.flush()   # block-buffered when piped; show the banner at once

    if not getattr(args, 'no_browser', False):
        try:
            webbrowser.open(url)
        except Exception:  # noqa: BLE001 - a headless box just skips this
            pass

    # Install the per-thread stdout/stderr router ONCE, for the life of the
    # serve loop (see _ThreadTee's docstring): every request runs on its own
    # thread, and _verb_process needs to capture process.py's prints into
    # THAT thread's Result without racing a concurrent GET on another thread.
    # Restored in `finally` so a crash or Ctrl-C never leaves the real
    # terminal streams wrapped.
    real_stdout, real_stderr = sys.stdout, sys.stderr
    sys.stdout = _ThreadTee(real_stdout)
    sys.stderr = _ThreadTee(real_stderr)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print('\nfha serve stopped. Nothing was lost.', file=sys.stderr)
    finally:
        httpd.server_close()
        sys.stdout, sys.stderr = real_stdout, real_stderr
    return EXIT_CLEAN


def register(subs: argparse._SubParsersAction) -> argparse.ArgumentParser:
    p = subs.add_parser(
        'serve',
        help='Open the localhost workbench, a private, editable view of the archive.',
        description=(
            'Start a local, private web workbench for this archive.\n\n'
            '  fha serve                 open it in your browser on 127.0.0.1:8765\n'
            '  fha serve --port 8766     use a different port\n'
            '  fha serve --no-browser    start it but do not open a browser\n\n'
            'It runs on this machine only, with no network and no login. Every button is an '
            'fha command, previewed before it writes. Stop it with Ctrl-C; nothing is lost.'),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument('--port', type=int, default=DEFAULT_PORT,
                   help=f'Port to listen on (default {DEFAULT_PORT}).')
    p.add_argument('--no-browser', action='store_true', dest='no_browser',
                   help='Do not open a web browser on startup.')
    p.add_argument('--root', metavar='PATH', help='Archive root (auto-detected if omitted).')
    p.set_defaults(func=_cmd_serve)
    return p


def _standalone_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog='fha serve')
    parser.add_argument('--port', type=int, default=DEFAULT_PORT)
    parser.add_argument('--no-browser', action='store_true', dest='no_browser')
    parser.add_argument('--root', metavar='PATH')
    parser.set_defaults(func=_cmd_serve)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == '__main__':
    sys.exit(_standalone_main())
