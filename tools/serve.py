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
    exception rides in through `gather_review`'s own `cooccur.run_cooccur` call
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
  _workbench_context        - the bar/CSRF/counts baked into every page
  gather_review / gather_inbox - the two serve-rendered pages' data
  VERBS + _verb_*           - the /api/run parity table (the one mutation door)
  _asked_on_the_page        - a claim refused with a question this page has no
                              field for: the whole command to run instead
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
    PARKED_CLAIM_SQL,
    configure_utf8_stdout,
    cooccur_dismissed_paths,
    ASSET_ROOT_ALIASES,
    EXIT_CLEAN,
    EXIT_FAILURE,
    FhaConfigError,
    fmt_id_display,
    is_working_copy,
    load_fha_yaml,
    load_site_module,
    LOG_ENTRY_NO_SECTION,
    LOG_ENTRY_NOT_FOUND,
    LOG_ENTRY_PARTIAL,
    LOG_ENTRY_SPANS,
    manifest_diff,
    manifest_has_changed,
    open_index_db,
    pip_command,
    read_text_exact,
    reapply_newline,
    resolve_path,
    resolve_root_arg,
    Result,
    VENDOR_DIR,
    write_text_exact_atomic,
    yaml_inline,)
from _lib import (  # noqa: E402 - one long run at a time
    heavy_run_busy_text, heavy_run_lock_or_busy, heavy_run_lock_or_refusal)
from _lib import (  # noqa: E402 - a look at the lock file, never taking it
    _heavy_run_read, _heavy_run_stale_reason, heavy_run_lock_path)

configure_utf8_stdout()

# The engines serve drives in-process. Front-door imports (see module docstring).
import site_home  # noqa: E402 - the home page words, written the same way as `fha site home`
import site_css  # noqa: E402 - the owner's extra style sheets, linked on its pages too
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
import undo as undo_mod  # noqa: E402 - keeps what each action changes, for `fha undo`
import xref as xref_mod  # noqa: E402

try:
    import jinja2
except ImportError:  # pragma: no cover - preflight reports this plainly
    jinja2 = None

DEFAULT_PORT = 8765
_ASSET_ALIASES = ASSET_ROOT_ALIASES   # one shared constant with site.py's href writer
_MAX_UPLOAD_BYTES = 1 * 1024 * 1024 * 1024   # 1 GiB
_TEMPLATES_DIR = Path(__file__).parent / 'templates'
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
    are known not to include it, so the next round builds again; a build
    that overlapped a full index rebuild is thrown away unseen.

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
        self._mtime_memo: tuple[float, float] | None = None
        self._inbox_count_memo: tuple[float, int] | None = None
        # #48: the path-set snapshot inputs were built from, captured right
        # after a successful rebuild (see `ensure_snapshot`) so `snapshot_is_
        # stale` can detect a DELETED record - nothing else's mtime moves
        # when a file disappears, so `_mtime_memo` alone cannot see one. None
        # until the first rebuild; `snapshot_is_stale` already treats a
        # missing `.built` marker as unconditionally stale before this is
        # ever consulted, so None here never needs its own special case.
        self._snapshot_manifest: dict[str, float] | None = None
        self._manifest_memo: tuple[float, dict] | None = None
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
        # Counts every write serve makes (`invalidate_snapshot`), so a cache
        # or a build can tell whether a save landed since it started.
        self.write_gen = 0
        # The write count the pages on show were built from (None: not
        # built by this session), and how many full index rebuilds serve has
        # run (a build that overlaps one read a half-filled index).
        self._snapshot_write_gen: int | None = None
        self._full_reindexes = 0
        # Background page builds (`ensure_snapshot`): one thread at a time.
        self._build_cond = threading.Condition()
        self._build_running = False
        self._build_started_at = 0.0
        self._build_started_mono = 0.0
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
        # it rather than read a half-filled index; `index_lock` is held over
        # every full index rebuild serve runs, for the same reason.
        self._index_ready = threading.Event()
        self._index_ready.set()
        self.index_lock = threading.RLock()
        self._reindexing = 0   # full index rebuilds running now
        # The security token and port the pages on show were built with.
        # Pages left by the previous session are shown at once (with this
        # session's token put in) while fresh ones build; see `_adopt_pages`.
        self.snapshot_token: str | None = None
        self.snapshot_port: int | None = None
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
        never deleted by a save) records the token and port they carry. With
        it, those pages can be shown at once, the token swapped for this
        session's (`_page_for_this_session`), while a fresh build runs: on a
        large archive the workbench opens in seconds instead of after a
        full rebuild."""
        session_file = self.snapshot_dir / '.session'
        try:
            lines = session_file.read_text(encoding='utf-8').splitlines()
            token = lines[0].strip()
            port = int(lines[1].strip())
            built_on = lines[2].strip() if len(lines) > 2 else ''
        except (OSError, IndexError, ValueError):
            return
        if not re.fullmatch(r'[0-9a-f]{32}', token):
            return
        if not (self.snapshot_dir / 'index.html').is_file():
            return
        self.snapshot_token = token
        self.snapshot_port = port
        self.snapshot_built_on = built_on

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
_SNAPSHOT_INPUTS = ('sources', 'people', 'places', 'notes')


def _newest_mtime_under(base: Path) -> float:
    """Newest mtime of every file/dir under `base` (0.0 if `base` is absent).

    A directory's OWN mtime does not change when a file inside it is edited
    (only when an entry is added/removed/renamed) - so a single `os.stat` on
    a folder misses an in-place edit to a file it contains. Walking the small
    tree and taking the max over every file (and dir, to still catch a rename)
    is the only cheap way to answer "did anything in here change." Shared by
    the record-tree walk and the design/ walk in `_newest_input_mtime`."""
    newest = 0.0
    if not base.exists():
        return newest
    for dirpath, _dirs, files in os.walk(base):
        try:
            newest = max(newest, os.stat(dirpath).st_mtime)
        except OSError:
            pass
        for f in files:
            try:
                newest = max(newest, os.stat(os.path.join(dirpath, f)).st_mtime)
            except OSError:
                pass
    return newest


def _newest_input_mtime(state: ServeState) -> float:
    """Newest mtime across the record trees + design/ + fha.yaml + the index +
    the photo catalog. A cheap scandir walk of these small trees only
    (contract SS2) - the photos/documents ASSET roots themselves are never
    walked (could be huge; irrelevant to page HTML structure). `.cache/
    photos.sqlite` is a single stat, not a walk - the workbench renders photo
    strips, portraits, and captions straight from it, so a `fha photoindex
    scan`/`tag-person`/`set-summary` run while serve stays open must mark the
    snapshot stale exactly like an edited record does; without it those pages
    would keep serving the pre-update catalog until an unrelated watched file
    happened to change. `design/` is walked file-by-file like the record
    trees (see `_newest_mtime_under`), not single-`os.stat`'d on the
    directory: editing `design/custom.css` must mark the snapshot stale, and a
    directory-level stat would miss that edit."""
    newest = 0.0
    root = state.archive_root
    for name in _SNAPSHOT_INPUTS:
        newest = max(newest, _newest_mtime_under(root / name))
    # The design package installs under .fha/design/ (uncluttered archive root);
    # older flat archives keep it at design/. Watch both - a missing path
    # contributes 0 - so editing custom.css marks the snapshot stale either way.
    newest = max(newest, _newest_mtime_under(root / 'design'))
    newest = max(newest, _newest_mtime_under(root / VENDOR_DIR / 'design'))
    for extra in (root / 'fha.yaml', root / '.cache' / 'index.sqlite',
                  root / '.cache' / 'photos.sqlite'):
        try:
            newest = max(newest, os.stat(extra).st_mtime)
        except OSError:
            pass
    return newest


def _path_manifest_under(base: Path, root: Path) -> dict[str, float]:
    """{path: mtime} for every file under `base`, keyed relative to `root`.

    The #48 path-set counterpart to `_newest_mtime_under`, which reduces the
    same walk to a single running max - so a DELETED record is detectable
    even though removing a file raises no other file's mtime (nothing this
    process's own snapshot-input walk can see, unlike the archive's shared
    `.cache/index_manifest.json`/`.cache/photos_manifest.json`: serve's
    snapshot is an in-memory-only third scope, per #48's design, with no
    cache file of its own to persist a manifest beside).
    """
    manifest: dict[str, float] = {}
    if not base.exists():
        return manifest
    for dirpath, _dirs, files in os.walk(base):
        for f in files:
            p = Path(dirpath) / f
            try:
                mtime = p.stat().st_mtime
            except OSError:
                continue
            try:
                key = p.relative_to(root).as_posix()
            except ValueError:
                key = str(p).replace('\\', '/')
            manifest[key] = mtime
    return manifest


def _snapshot_input_manifest(state: ServeState) -> dict[str, float]:
    """The #48 path-set counterpart to `_newest_input_mtime`: the SAME input
    set (record trees + design/ + fha.yaml + the index + the photo catalog)
    as {path: mtime} instead of one max. Called both right after a rebuild
    (to capture what the new snapshot was built from, on `state.
    _snapshot_manifest`) and on every staleness check (to compare a fresh
    listing against that capture) - see `snapshot_is_stale`.
    """
    root = state.archive_root
    manifest: dict[str, float] = {}
    for name in _SNAPSHOT_INPUTS:
        manifest.update(_path_manifest_under(root / name, root))
    manifest.update(_path_manifest_under(root / 'design', root))
    manifest.update(_path_manifest_under(root / VENDOR_DIR / 'design', root))
    for extra in (root / 'fha.yaml', root / '.cache' / 'index.sqlite',
                  root / '.cache' / 'photos.sqlite'):
        try:
            key = extra.relative_to(root).as_posix()
        except ValueError:
            key = str(extra).replace('\\', '/')
        try:
            manifest[key] = extra.stat().st_mtime
        except OSError:
            pass
    return manifest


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
    (`_newest_input_mtime_cached`, `_snapshot_input_manifest_cached`,
    `_cached_inbox_count`). `attr` names one of ServeState's `_*_memo` slots
    (each `(monotonic_ts, value) | None`); `compute` is called with no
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


def _newest_input_mtime_cached(state: ServeState) -> float:
    """Memoized `_newest_input_mtime` (see `_memoized`/`_MEMO_TTL`).

    Without this, `snapshot_is_stale` walks the full record tree on EVERY
    page GET, and TWICE on a stale hit (`ensure_snapshot` calls it once
    before taking the lock, then again just inside the lock for the
    double-check). The memo collapses that to at most one real walk per TTL
    window, shared by every thread and both call sites."""
    return _memoized(state, '_mtime_memo', lambda: _newest_input_mtime(state))


def _snapshot_input_manifest_cached(state: ServeState) -> dict[str, float]:
    """Memoized `_snapshot_input_manifest` (see `_memoized`/`_MEMO_TTL`) - the
    #48 counterpart to `_newest_input_mtime_cached`, same TTL-collapsing
    reason: without it `snapshot_is_stale` would pay for a second full walk
    of the record trees on every page GET, on top of the one
    `_newest_input_mtime_cached` already does."""
    return _memoized(state, '_manifest_memo', lambda: _snapshot_input_manifest(state))


def snapshot_is_stale(state: ServeState) -> bool:
    """True when the snapshot is missing, older than the newest record input,
    built by a DIFFERENT serve process, or the #48 path manifest disagrees
    with a fresh listing. The session check matters because the per-process
    CSRF token is baked into the snapshot's pages: a restarted serve mints a
    new token, so a snapshot left by the previous session would 403 every
    Apply until something else invalidated it. The marker records which
    session built it; a marker from another session is always stale.

    #48: the mtime watermark (`_newest_input_mtime_cached`) is ADDITIVE with
    the manifest check, never replaced by it - a DELETED record never raises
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
    if marker_session != state.csrf_token:
        return True
    # A save that landed while these pages were being built is not in them
    # (the build runs beside saves - see `ensure_snapshot`).
    if state._snapshot_write_gen is not None and state._snapshot_write_gen != state.write_gen:
        return True
    if datetime.date.fromtimestamp(built) != datetime.date.today():
        return True
    if _newest_input_mtime_cached(state) > built:
        return True
    current_manifest = _snapshot_input_manifest_cached(state)
    return manifest_has_changed(manifest_diff(state._snapshot_manifest, current_manifest))


def invalidate_snapshot(state: ServeState) -> None:
    """Delete the build marker so the next page GET rebuilds, and drop every
    render-time memo (the staleness probe, the #48 manifest probe, the review
    queue and the inbox count), and count the write (`state.write_gen`), so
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
        state._manifest_memo = None
        state._review_memo = None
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
                    and failed[1] == _snapshot_input_manifest_cached(state)):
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
            if result is not None and result.ok and status not in ('busy', 'discarded'):
                state._last_build_seconds = time.monotonic() - started
            if result is not None and not result.ok and status != 'busy':
                # Said in the terminal too: the browser may show only the
                # pages it already has.
                for m in result.messages:
                    print(f'fha serve: the workbench pages could not be rebuilt: {m.text}',
                          file=sys.stderr)
                inputs = state._build_inputs
                if inputs is None:
                    inputs = (state.write_gen, _snapshot_input_manifest(state))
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
    (3) Under `state.lock` again: switch to the new pages, or throw them
    away if serve rebuilt the whole index while they were being written.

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
            manifest = _snapshot_input_manifest(state)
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
                manifest.update({k: v for k, v in _snapshot_input_manifest(state).items()
                                 if k.startswith('.cache/')})
            else:
                conn.close()
            # The pages count as built at this moment: anything changed
            # after it is newer than they are.
            stamp = time.time()
            state._build_inputs = (write_gen, manifest)
            full_reindexes = state._full_reindexes
            # Build in place only when nothing is on show from this folder;
            # otherwise into the other one, so the pages on show stay whole.
            out_dir = state.spare_snapshot_dir if _pages_on_show(state) else state.snapshot_dir
        except BaseException:
            held.close()
            raise
        finally:
            state._index_ready.set()

    result: Result | None = None
    discarded = False
    try:
        review_count, inbox_count = _counts(state)
        ctx = {
            'port': state.port,
            'csrf_token': state.csrf_token,
            'review_count': review_count,
            'inbox_count': inbox_count,
        }
        result = _build_snapshot_pages(state, out_dir, ctx)
    finally:
        # The heavy-run lock is let go under `state.lock` (see above),
        # however the build ended.
        with state.lock:
            try:
                discarded = state._full_reindexes != full_reindexes
                if (not discarded and result is not None and result.ok
                        and result.data.get('status') != 'working-copy'):
                    _show_new_pages(state, out_dir, write_gen, manifest, stamp)
            finally:
                held.close()
    if discarded:
        # The index was emptied and refilled while these pages were read
        # from it: some may be missing records. Never shown; the loop
        # builds again.
        return Result(ok=True, exit_code=EXIT_CLEAN, data={'status': 'discarded'})
    return result


def _show_new_pages(state: ServeState, out_dir: Path, write_gen: int,
                    manifest: dict[str, float], stamp: float) -> None:
    """Switch to the pages just built in `out_dir` and stamp them current
    as of `stamp`, built from `manifest` (both taken before the build read
    anything - see `_build_once`). Caller holds `state.lock`."""
    _switch_to(state, out_dir)
    # First line: the building session's token (see snapshot_is_stale);
    # second: a human-readable build time for anyone poking at .cache. The
    # file's time is the build's start, which `snapshot_is_stale` compares.
    state.marker.write_text(f'{state.csrf_token}\n{stamp}\n', encoding='utf-8')
    os.utime(state.marker, (stamp, stamp))
    # The token and port these pages carry, kept through saves, so the next
    # session can show them while it builds its own (`_adopt_pages`).
    today = datetime.date.today().isoformat()
    (out_dir / '.session').write_text(f'{state.csrf_token}\n{state.port}\n{today}\n',
                                      encoding='utf-8')
    state.snapshot_token = state.csrf_token
    state.snapshot_port = state.port
    state.snapshot_built_on = today
    state.pages_built_this_session = True
    state._snapshot_write_gen = write_gen
    # #48: what this rebuild was built from, so the NEXT staleness check
    # can catch a deletion, or an edit made while it ran (see
    # snapshot_is_stale / _snapshot_input_manifest). In-memory only -
    # serve's snapshot is a third freshness scope with no cache file of its
    # own to keep a manifest beside (unlike index.sqlite/photos.sqlite), and
    # it is rebuilt from scratch every process start regardless.
    state._snapshot_manifest = manifest
    with state._memo_lock:
        state._mtime_memo = None
        state._manifest_memo = None


def _build_snapshot_pages(state: ServeState, out_dir: Path, ctx: dict) -> Result:
    """Write every workbench page into `out_dir`: today a full linked,
    workbench-mode `fha site` build.

    THE HOOK for a targeted site build (#679): when `fha site` can rebuild
    only the pages a change touched, call it here. `out_dir` is the folder
    NOT on show (see `_build_once`), so a targeted build must start from a
    copy of the pages on show (`state.snapshot_dir`), not from `out_dir`'s
    older contents."""
    return state.site_mod.run_site(
        state.archive_root, out_dir,
        linked=True, workbench=True, workbench_context=ctx,
    )


def _switch_to(state: ServeState, out_dir: Path) -> None:
    """Show the pages in `out_dir` from now on, and remember that for the
    next session. Caller holds `state.lock`."""
    out_dir.mkdir(parents=True, exist_ok=True)
    index = state._snapshot_dirs.index(out_dir)
    if index != state._current:
        # The old folder must never read as current again: its pages are
        # rebuilt before they are shown next.
        for name in ('.built', '.session'):
            try:
                (state.snapshot_dir / name).unlink()
            except OSError:
                pass
        state._current = index
    try:
        state._current_pointer.parent.mkdir(parents=True, exist_ok=True)
        state._current_pointer.write_text(out_dir.name + '\n', encoding='utf-8')
    except OSError:
        pass   # the next session builds afresh; nothing is lost


def _full_index_rebuild(state: ServeState) -> Result:
    """Rebuild the whole index, the heavy-run lock held by the caller. A full
    rebuild covers every save `pending_reindex` was holding, so a successful
    one settles them all: otherwise the next page load would run a second
    full rebuild, which takes minutes on a large archive."""
    # Counted before it starts: a page build running beside it reads a
    # half-filled index from here on (`_build_once` throws its pages away).
    state._full_reindexes += 1
    state._reindexing += 1
    try:
        # A page build's index check waits for it (`index_lock`); a review
        # gather does not wait, it checks afterwards (`_cached_review_data`).
        with state.index_lock:
            build = index_mod.build_index(state.archive_root, state.fha_config)
    finally:
        state._reindexing -= 1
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
    the index directly, are drawn as usual. A build whose pages were thrown
    away (`_build_once`, 'discarded') counts too: nothing new is on show."""
    return rebuild is not None and rebuild.data.get('status') in ('building', 'discarded')


def _pages_on_show(state: ServeState) -> bool:
    """True when there are built pages fit to serve while a rebuild waits or
    runs: pages this session built, or pages the previous session finished
    and left with their `.session` note (`ServeState._adopt_pages`), whose
    security token is swapped for this session's as they are sent
    (`_page_for_this_session`). Pages with no such note are never served
    as they are: every Apply on them would be refused.

    Read from `state.pages_built_this_session` / `state.snapshot_token`,
    never from the `.built` marker: every save deletes the marker to force a
    rebuild, and a save must not hide the pages."""
    return ((state.pages_built_this_session or state.snapshot_token is not None)
            and (state.snapshot_dir / 'index.html').is_file())


def _page_for_this_session(state: ServeState, page: bytes) -> bytes:
    """`page` as this session must send it: pages the previous session built
    carry its security token and port, swapped here for this session's, so
    their buttons work. Pages this session built are sent as they are."""
    token = state.snapshot_token
    if token and token != state.csrf_token:
        page = page.replace(token.encode('ascii'), state.csrf_token.encode('ascii'))
        if state.snapshot_port and state.snapshot_port != state.port:
            page = page.replace(f'127.0.0.1:{state.snapshot_port}'.encode('ascii'),
                                f'127.0.0.1:{state.port}'.encode('ascii'))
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

    On a large archive one gather takes tens of seconds (xref and
    co-occurrence detection over every claim). The old one-second memo meant
    every page with the servebar count, /inbox included, paid that again;
    now it is paid once after each change. One gather at a time: a second
    caller waits for the first and takes its answer rather than starting the
    same work over. The key is read BEFORE the gather, so a change that
    lands during it leaves the stored key behind and the next caller gathers
    again. A gather that fails is not kept.

    A gather never trusts an index that was being emptied and refilled
    while it read (the queue would read as clear). It first waits for a
    page build's index check (`state._index_ready`) and for any full index
    rebuild to end (`state.index_lock`), then gathers WITHOUT holding
    anything a save needs, so a save that rebuilds the index never waits
    behind it. If a full rebuild started or ran while it read
    (`state._full_reindexes`, `state._reindexing`), the result is thrown
    away and it gathers again, as a page build throws its pages away.

    The same holds for a rebuild serve did not start (`fha index` in a
    terminal): `_index_settled` sees it, before and after the gather.

    `wait` bounds the wait for the index, in seconds (None: up to
    `_INDEX_WAIT_LONGEST`). When it runs out, `_IndexBusy` is raised: the page says the
    index is being brought up to date instead of hanging for minutes."""
    deadline = None if wait is None else time.monotonic() + wait
    while True:
        if not _wait_for_index(state, deadline):
            raise _IndexBusy()
        key = _review_inputs_key(state)
        with state._memo_lock:
            memo = state._review_memo
            if memo is not None and memo[0] == key:
                return memo[1]
        with state._review_compute_lock:
            if not _wait_for_index(state, deadline):
                raise _IndexBusy()
            key = _review_inputs_key(state)
            with state._memo_lock:
                memo = state._review_memo
                if memo is not None and memo[0] == key:
                    return memo[1]
            rebuilds = state._full_reindexes
            if state._reindexing:
                continue
            data = gather_review(state)
            if (state._full_reindexes != rebuilds or state._reindexing
                    or not state._index_ready.is_set() or not _index_settled(state)):
                continue   # read while the index was rebuilt: gather again
            with state._memo_lock:
                state._review_memo = (key, data)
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
    """Wait until no page build is checking the index, no full index
    rebuild is running in serve, and the index is not being emptied and
    refilled by anything else (`_index_settled`), or until `deadline`
    (monotonic; None: up to `_INDEX_WAIT_LONGEST`). False when it ran out."""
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
    """False while the index may be half-built by something serve does not
    run itself: `fha index` in a terminal (the review-claims skill runs one
    after registering a place) empties the tables and refills them, and a
    queue read then says "nothing waiting".

    Three signs, each checked without waiting or taking anything: another
    process holds the heavy-run lock for `fha index`; the index file is
    unreadable or lacks its tables; or it has no sources while the
    archive's sources/ folder has records (the refill is not committed yet).
    An index that was never built counts as settled: nothing is mid-refill.
    """
    root = state.archive_root
    lock = heavy_run_lock_path(root)
    raw, holder = _heavy_run_read(lock)
    if (raw is not None and holder and holder.get('command') == 'fha index'
            and holder.get('pid') != os.getpid()
            and _heavy_run_stale_reason(lock, holder) is None):
        return False
    db = root / '.cache' / 'index.sqlite'
    if not db.is_file():
        # Never built: nothing is half-filled, and the gather reads an empty
        # queue as before (the next page build makes the index).
        return True
    try:
        conn = sqlite3.connect(str(db), timeout=1)
        try:
            has_sources = conn.execute('SELECT EXISTS(SELECT 1 FROM sources)').fetchone()[0]
            conn.execute('SELECT 1 FROM claims LIMIT 1').fetchall()
            conn.execute('SELECT 1 FROM persons LIMIT 1').fetchall()
        finally:
            conn.close()
    except sqlite3.Error:
        return False
    return bool(has_sources) or not _has_a_record(root / 'sources')


def _has_a_record(base: Path) -> bool:
    """Whether any `.md` file sits under `base` (stops at the first)."""
    for _dirpath, _dirs, files in os.walk(base):
        if any(f.endswith('.md') for f in files):
            return True
    return False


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
    """The bar/CSRF/counts baked into every rendered page.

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

def gather_review(state: ServeState) -> dict:
    """Freshly query the review queue: suggested claims, xref candidates, and
    co-occurrence candidates (contract SS9). Reuses the same engines `fha report`
    reads - xref.run_xref and cooccur.run_cooccur - so detection is never
    reinvented. Returns {'items': [...], 'sources': [...], 'persons': [...]} where
    each item is a self-contained dict the template renders and whose action
    buttons carry the /api/run verb + fixed args. Also carries 'remembered':
    the not-connected / not-the-same-person pairs, each with its Undo; they
    are not review items and do not change the count."""
    root = state.archive_root
    items: list[dict] = []
    sources: dict[str, str] = {}
    persons: dict[str, str] = {}

    conn = open_index_db(root, ('persons', 'sources', 'claims'), strict=False)
    if conn is not None:
        try:
            rows = conn.execute(
                "SELECT c.id, c.type, c.value, c.date_edtf, c.place_text, c.place_id, c.confidence, "
                "c.evidence, c.anchor, c.notes, "
                "c.source_id, s.title AS source_title "
                "FROM claims c LEFT JOIN sources s ON c.source_id = s.id "
                # Never-reviewed drafts only: one the reviewer parked ("not
                # sure yet" - still suggested, now dated, SPEC §8.1) leaves
                # the queue; `fha report` §1b brings it back for a second look.
                f"WHERE c.status = 'suggested' AND NOT {PARKED_CLAIM_SQL} "
                "ORDER BY c.source_id, c.id"
            ).fetchall()
            for r in rows:
                cid = r['id']
                people = [
                    pr['person_id'] for pr in conn.execute(
                        'SELECT person_id FROM claim_persons WHERE claim_id = ? '
                        'ORDER BY rowid', (cid,))
                ]
                pnames = []
                for pid in people:
                    nm = conn.execute('SELECT name FROM persons WHERE id = ?', (pid,)).fetchone()
                    label = (nm['name'] if nm and nm['name'] else fmt_id_display(pid))
                    pnames.append(label)
                    persons[pid] = label
                sid = r['source_id']
                stitle = r['source_title'] or (fmt_id_display(sid) if sid else 'no source')
                if sid:
                    sources[sid] = stitle
                # The evidence excerpt + locator the reviewer judges from
                # (the wireframe's blockquote.citation on every queue item -
                # without it the queue demands opening each source by hand).
                excerpt = (r['evidence'] or '').strip()
                cite_bits = [stitle]
                if r['anchor']:
                    cite_bits.append(str(r['anchor']))
                # Place display: the as-written text, else the registry name
                # resolved from place_id (the same fallback the site's
                # `_place_label` gives the source/person claim editors). A
                # lookup-backed claim carries ONLY place_id, and without this
                # the queue row said nothing about WHERE and the editor's
                # visible Place field opened blank while the hidden L-id
                # silently posted - the reviewer could not see which place
                # they were accepting (P2 codex finding, round 6, PR #31).
                place_label = (r['place_text'] or '').strip()
                if not place_label and r['place_id']:
                    prow = conn.execute('SELECT name FROM places WHERE id = ?',
                                        (r['place_id'],)).fetchone()
                    place_label = ((prow['name'] if prow and prow['name'] else '')
                                   or fmt_id_display(r['place_id']))
                items.append({
                    'kind': 'suggested claim',
                    'group_source': sid or 'unsourced',
                    'group_source_title': stitle,
                    'group_persons': people,
                    'claim_id': fmt_id_display(cid),
                    'headline': r['value'] or f'{r["type"]} claim',
                    'meta': ' - '.join(x for x in (
                        r['type'],
                        f'date {r["date_edtf"]}' if r['date_edtf'] else None,
                        place_label or None,
                        ', '.join(pnames) if pnames else None,
                        f'confidence {r["confidence"]}' if r['confidence'] else None,
                    ) if x),
                    'person_labels': pnames,
                    'actions': 'claim',
                    'excerpt': excerpt,
                    'cite': ' - '.join(cite_bits) if excerpt else '',
                    'note': (r['notes'] or '').strip(),
                    # Raw (not display-formatted) fields so the "edit & accept"
                    # modal can prefill with the claim's current data instead
                    # of opening blank (same gap the biography editor already
                    # had fixed for it).
                    'claim_type': r['type'] or '', 'value_raw': r['value'] or '',
                    'date_raw': r['date_edtf'] or '', 'place_text_raw': place_label,
                    'place_id_raw': fmt_id_display(r['place_id']) if r['place_id'] else '',
                    'persons_ids': ','.join(fmt_id_display(pid) for pid in people),
                })
        except Exception:
            pass
        finally:
            conn.close()

    # Corroboration / contradiction candidates (xref).
    try:
        xr = xref_mod.run_xref(root)
        if xr.get('status') == 'ok':
            for grp in xr.get('groups', []):
                pid = grp.get('person_id')
                pname = grp.get('person_name') or (fmt_id_display(pid) if pid else '')
                if pid:
                    persons[pid] = pname
                for pair in grp.get('pairs', []):
                    ca = pair['claim_a']
                    cb = pair['claim_b']
                    kind = pair.get('kind', 'corroboration')
                    ca_src = ca.get('source_id')
                    if ca_src:
                        # Register the source so the review page has a slot to
                        # render this item into (its group_source below).
                        sources.setdefault(ca_src, ca.get('source_title') or fmt_id_display(ca_src))
                    # Wireframe: the chip is the noun, the headline names the
                    # relation, the pair rows are headed by their SOURCE titles
                    # (corroboration is about independent sources - hiding
                    # which two defeats the judgment), and the meta says what
                    # matched.
                    noun, question = {
                        'contradicts': ('contradiction', 'Do these two claims contradict each other?'),
                        xref_mod.MAY_DISAGREE: ('possible contradiction',
                                                'The dates agree. Can both places be right, such as '
                                                'a town and the county it is in?'),
                    }.get(kind, ('corroboration', 'Do these two claims corroborate each other?'))
                    ca_title = ca.get('source_title') or (fmt_id_display(ca_src) if ca_src else 'no source')
                    cb_src = cb.get('source_id')
                    cb_title = cb.get('source_title') or (fmt_id_display(cb_src) if cb_src else 'no source')
                    # The place, unless the claim's own words already say it.
                    at_a, at_b = (
                        f' @ {place}' if (place := c.get('place_shown') or '')
                        and place not in (c.get('value') or '') else '' for c in (ca, cb))
                    items.append({
                        'kind': noun,
                        'group_source': ca_src or 'unsourced',
                        'group_source_title': ca.get('source_title') or '',
                        'group_persons': [pid] if pid else [],
                        'claim_a': fmt_id_display(ca['id']),
                        'claim_b': fmt_id_display(cb['id']),
                        'headline': question,
                        'pair_a': f'{ca.get("value") or ca.get("type")}{at_a} ({fmt_id_display(ca["id"])})',
                        'pair_b': f'{cb.get("value") or cb.get("type")}{at_b} ({fmt_id_display(cb["id"])})',
                        'pair_a_source': ca_title,
                        'pair_b_source': cb_title,
                        'pairs_with': cb_title,
                        'meta': (f'proposed by fha xref - {noun} candidate for {pname}'
                                 f' - matched on person + {ca.get("type") or "claim"} type + date or place'),
                        'actions': 'xref',
                    })
    except Exception:
        pass

    # Co-occurrence candidates.
    try:
        co = cooccur.run_cooccur(root, threshold=2)
        if co.get('migrated_legacy_dismissed'):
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
        if co.get('status') == 'ok':
            for c in co.get('person_pairs', [])[:25]:
                pa, pb = c['person_a'], c['person_b']
                persons[pa] = c.get('name_a') or fmt_id_display(pa)
                persons[pb] = c.get('name_b') or fmt_id_display(pb)
                src_ids = c.get('source_ids') or []
                src_id = src_ids[0] if src_ids else None
                if src_id:
                    sources.setdefault(src_id, fmt_id_display(src_id))
                src_title = sources.get(src_id, '') if src_id else ''
                headline = f'{persons[pa]} & {persons[pb]} appear together'
                if src_title and not src_title.upper().startswith('S-'):
                    headline += f' in {src_title}'
                items.append({
                    'kind': 'co-occurrence',
                    'group_source': src_id or 'unsourced',
                    'group_source_title': src_title,
                    # Both people - the by-person view must list the pair under
                    # each of them (wireframe note: "real serve would list an
                    # item under every person it touches").
                    'group_persons': [pa, pb],
                    'person_a': fmt_id_display(pa),
                    'person_b': fmt_id_display(pb),
                    'source_id': fmt_id_display(src_id) if src_id else '',
                    'headline': headline,
                    'meta': (f'{c.get("source_count", 0)} source(s) - '
                             f'{fmt_id_display(pa)} & {fmt_id_display(pb)}'),
                    'actions': 'cooccur',
                    'pair_title': f'{persons[pa]} & {persons[pb]}',
                })
    except Exception:
        pass

    # A co-occurrence-only source registered above knows only its S-id; give
    # its section header the real title (wireframe shows the full source title).
    # Same pass: whether each by-person header's person has a page to link
    # ('open person', wireframe) and whether they are a stub.
    person_rows: dict[str, dict] = {}
    conn2 = open_index_db(root, ('sources', 'persons'), strict=False)
    if conn2 is not None:
        try:
            for sid, t in list(sources.items()):
                if t != fmt_id_display(sid):
                    continue
                row = conn2.execute('SELECT title FROM sources WHERE id = ?', (sid,)).fetchone()
                if row and row['title']:
                    sources[sid] = row['title']
                    # The co-occurrence loop above froze its headline while
                    # this source was still the S-id placeholder (a
                    # co-occurrence-only source has no suggested claim to
                    # register the real title first), which left its intended
                    # 'in <title>' suffix dead for exactly the case it
                    # targets - patch those items now that the title exists.
                    for it in items:
                        if (it.get('kind') == 'co-occurrence'
                                and it.get('group_source') == sid):
                            it['group_source_title'] = row['title']
                            suffix = f' in {row["title"]}'
                            if not it['headline'].endswith(suffix):
                                it['headline'] += suffix
            for pid in persons:
                row = conn2.execute('SELECT tier FROM persons WHERE id = ?', (pid,)).fetchone()
                if row is not None:
                    person_rows[pid] = {'has_page': True,
                                        'stub': (row['tier'] or '') == 'stub'}
        except Exception:
            pass
        finally:
            conn2.close()

    # The pairs he told the archive to remember (not connected, not the same
    # person), so a wrong click can be undone. Never part of `items`: the
    # review count stays what is waiting on his judgment.
    remembered: dict = {'not_connected': [], 'not_same_person': []}
    try:
        remembered = confirm.run_list_dismissed(root).data
    except Exception:
        pass
    # A person deleted since the decision has no page: show the id unlinked
    # rather than a link that lands on "Not found". Undo still works.
    known: set[str] = set()
    conn3 = open_index_db(root, ('persons',), strict=False)
    if conn3 is not None:
        try:
            known = {r[0].lower() for r in conn3.execute('SELECT id FROM persons')}
        except Exception:
            pass
        finally:
            conn3.close()
    for entries in remembered.values():
        for e in entries if isinstance(entries, list) else []:
            if isinstance(e, dict):
                e['has_page_a'] = str(e.get('person_a', '')).lower() in known
                e['has_page_b'] = str(e.get('person_b', '')).lower() in known

    return {
        'items': items,
        'remembered': remembered,
        'sources': [{'id': sid, 'title': t} for sid, t in sources.items()],
        'persons': [{'id': pid, 'name': n,
                     'has_page': person_rows.get(pid, {}).get('has_page', False),
                     'stub': person_rows.get(pid, {}).get('stub', False)}
                    for pid, n in persons.items()],
    }


# How many review items one /review page draws. A large archive can have
# twenty thousand waiting; drawn on one page that was a 77 MB page taking
# minutes to render, and no browser handles it well.
_REVIEW_PAGE_SIZE = 100


def _requested_page(query: str) -> int:
    """The `?page=` number of a /review request: 1 when absent or not a
    whole number. A number past the end is brought back by `_review_page`."""
    raw = (parse_qs(query).get('page') or ['1'])[0]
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


def _asked_on_the_page(result: Result) -> Result:
    """Word the question a claim was refused with for this page.

    `fha claim` will not put an event on the wrong person: it asks who is who,
    and prints the command that says it. This page has no field for a part
    yet, nor for confirming the death of someone marked as living, so telling
    him to add a flag would leave him with nothing to do here. The page says
    what it cannot do and shows the same command, whole and not as a preview,
    to run in the archive folder. A batch leaves the question with the claim
    it stopped at."""
    for data in (result.data, *(result.data.get('results') or ())):
        ask = data.pop('ask', None)
        if not ask:
            continue
        cannot = ('record the death of someone marked as living' if ask['living']
                  else 'change who is who on a claim')
        lines = [ask['why']]
        if ask['ways']:
            lines.append(f'This page cannot {cannot} yet. Run '
                         f'{"this" if len(ask["ways"]) == 1 else "the one that fits"} '
                         'in the archive folder:')
            for when, command in ask['ways']:
                lines += [when, '  ' + command.removesuffix(' --dry-run')]
        else:
            lines.append(f'This page cannot {cannot} yet. Do it in the archive folder with '
                         '`fha claim`, or in the source file.')
        for msg in result.messages:
            if msg.level == 'error' and msg.text.startswith(ask['why']):
                msg.text = '\n'.join(lines)
    return result


def _verb_claim_review(state, kw, dry_run):
    # Grouped review (TOOLING §3b): a `claim_ids` list routes to run_claim_batch,
    # the same one-breath grouped verdict the CLI reaches - status-only gate,
    # all-or-nothing validation, and all-ID echo included. A single `claim_id`
    # keeps the surgical field-edit form. A multi-source batch returns data with
    # no `source_id`, so _reindex_after correctly falls through to a full rebuild.
    claim_ids = kw.get('claim_ids')
    if claim_ids:
        return _asked_on_the_page(claim.run_claim_batch(
            state.archive_root, claim_ids=list(claim_ids),
            status=kw.get('status'), value=kw.get('value'), date=kw.get('date'),
            claim_type=kw.get('claim_type'), place=kw.get('place'),
            place_text=kw.get('place_text'), persons=kw.get('persons'),
            confidence=kw.get('confidence'), information=kw.get('information'),
            evidence=kw.get('evidence'), anchor=kw.get('anchor'), notes=kw.get('notes'),
            dry_run=dry_run, keep_living=bool(kw.get('keep_living', False))))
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
    return _asked_on_the_page(claim.run_claim(
        state.archive_root, claim_id=kw.get('claim_id', ''),
        status=kw.get('status'), value=kw.get('value'), date=kw.get('date'),
        claim_type=kw.get('claim_type'), place=kw.get('place'),
        place_text=kw.get('place_text'), persons=kw.get('persons'),
        confidence=kw.get('confidence'), information=kw.get('information'),
        evidence=kw.get('evidence'), anchor=kw.get('anchor'), notes=kw.get('notes'),
        dry_run=dry_run, keep_living=bool(kw.get('keep_living', False))))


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
    return ' '.join(parts)


def _verb_claim_new(state, kw, dry_run):
    return _asked_on_the_page(claim.run_claim_new(
        state.archive_root, source_id=kw.get('source_id', ''),
        claim_type=kw.get('claim_type', ''), value=kw.get('value', ''),
        date=kw.get('date'), place=kw.get('place'), place_text=kw.get('place_text'),
        persons=kw.get('persons'), subtype=kw.get('subtype'),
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
        keep_living=bool(kw.get('keep_living', False))))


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
    if kw.get('subtype'):
        parts += ['--subtype', kw['subtype']]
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
            command = re.search(r'`(fha process [^`]+)`', line) if folder_refused else None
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
                               'confidence': 'str', 'information': 'str', 'evidence': 'str',
                               'anchor': 'str', 'notes': 'str', 'keep_living': 'bool'},
                     'run': _verb_claim_review, 'echo': _echo_claim_review, 'reindex': 'source'},
    'claim.new': {'schema': {'source_id': 'str', 'claim_type': 'str', 'value': 'str',
                            'date': 'str', 'place': 'str', 'place_text': 'str',
                            'persons': 'list', 'subtype': 'str', 'status': 'str',
                            'confidence': 'str', 'negated': 'bool', 'claim_id': 'str',
                            'information': 'str', 'evidence': 'str', 'anchor': 'str',
                            'notes': 'str', 'keep_living': 'bool'},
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
                with undo_mod.recording([verb], archive_root=state.archive_root, quiet=True,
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
          undo_mod.recording(['upload'], archive_root=state.archive_root, line=line)):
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

    def _send(self, code: int, body: bytes, content_type: str) -> None:
        self.send_response(code)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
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
                        '  /review      the review queue\n'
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
            if path == '/review':
                rebuild = ensure_snapshot(self.state, retry=retry)
                if _snapshot_rebuild_failed(rebuild) and not _snapshot_busy(rebuild):
                    self._refuse_failed_rebuild(rebuild, path)
                    return
                # The whole queue is gathered once per change and kept
                # (`_cached_review_data`); one page of it is drawn. Its total
                # IS the servebar's review count - threaded through.
                try:
                    review_data = _cached_review_data(self.state, wait=_INDEX_WAIT_SECONDS)
                except _IndexBusy:
                    self._refuse_index_busy()
                    return
                page = _review_page(review_data, _requested_page(parsed.query))
                self._render_page('review.html', page, title='Review',
                                  review_count=page['total_items'])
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
            # Static snapshot file.
            rebuild = ensure_snapshot(self.state, retry=retry)
            busy = _snapshot_busy(rebuild)
            building = _snapshot_building(rebuild)
            if _snapshot_rebuild_failed(rebuild) and not busy:
                self._refuse_failed_rebuild(rebuild, path)
                return
            resolved = _resolve_snapshot_request(self.state, path)
            # Only a page carries a session's security token. Style sheets,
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
            if is_page and (busy or building
                            or (self.state.snapshot_token or self.state.csrf_token)
                            != self.state.csrf_token):
                # The page as last built, marked as maybe out of date, with
                # this session's token in it.
                try:
                    page = resolved.read_bytes()
                except OSError:
                    self._not_found()
                    return
                page = _page_for_this_session(self.state, page)
                if busy:
                    page = _with_busy_note(page, busy)
                elif building:
                    page = _insert_note(page, _building_page_note(self.state))
                self._send(200, page, 'text/html; charset=utf-8')
                return
            self._send_file(resolved)
        except Exception:  # noqa: BLE001 - never leak a traceback to the browser
            traceback.print_exc()
            self._reject(500, 'fha serve hit an internal error - see the terminal it runs in.')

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
    # being worked out (tens of seconds on a large archive): the banner does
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
