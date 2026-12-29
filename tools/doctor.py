#!/usr/bin/env python3
"""
doctor.py - fha doctor: archive health check.

  fha doctor [--root PATH]

Runs a structured suite of checks and prints a health report.  Safe to run on
a fresh archive before any indexes are built - absent caches contribute exit
code 1 (warning), not 2 (error).  Design decision D5, TOOLING §3a.

Checks (in order):
  1. Archive root present, fha.yaml parses              [fatal exit 2 if bad]
  2. Mapped roots (photos/, documents/, …) reachable
  3. exiftool on PATH; ffprobe on PATH (`fha media probe`'s primary backend, #44)
     pdftotext on PATH (optional third reader for `fha source extract`, #281)
     ffmpeg on PATH (optional: `fha site` and `fha packet` share recordings only as its stripped copy)
  4. Python deps (PyYAML; Jinja2/Pillow for `fha site`; pypdf for `fha source extract`;
                  PyAV as ffprobe's fallback for `fha media probe`)
  5. Index freshness    (.cache/index.sqlite vs newest record mtime)
  6. Photoindex freshness  (.cache/photos.sqlite vs photos root mtime)
  7. Lint summary       (E/W counts of the last whole check, or of one run now;
                         import-and-call, no shell-out)
  8. Inbox aging        (items older than 14 days)
  8b. Staged captures   (browser-companion bundles waiting for `fha capture --ingest`)
  9. Counts             (restricted sources, living/unknown persons)
 10. E018 findings      (agent-instruction drift details)
 11. Tools version      (.plaintext-version + pending update backups)
 12. Backup recency     (reads .cache/last_backup.json, the `fha backup` stamp;
                         always printed, info-level - never changes the exit code)
 13. Sources swallowed by .gitignore (#57: an unanchored pattern like `photos/`
                         also matches `sources/photos/`, silently untracking
                         SOURCE RECORDS, not the binary asset it was meant for;
                         asks `git check-ignore`, never a hand-rolled parser)
 14. Orphaned back-scan photos (#113: a `-back`/`_back` sibling sitting on
                         disk beside a photo a source already lists, but not
                         itself listed - often the only surviving caption or
                         provenance note for that print)
 15. Main image names the back (#200: a record written while a filename
                         bug was live marks a photo's back - or a copy - as
                         its main image, with the front scan listed beside
                         it; names the `fha source set-primary` fix)
 16. Unresolved companion owners (#193/#179 followup: a mid-graduation
                         research companion whose frontmatter id: names no
                         profile anywhere - a state lint's own profile/
                         companion classification reads as a profile
                         missing fields, not the real problem)

Exit codes: 0 = all pass; 1 = warnings only; 2 = errors.  TOOLING §3a.
"""

from __future__ import annotations

import argparse
import datetime
import json
import re
import shlex
import subprocess
import os
import shutil
import sqlite3
import sys
import time
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).parent))

try:
    import yaml  # noqa: F401 - imported for side-effect check; _lib also uses it
except ImportError:
    # Built inline rather than via `_lib.pip_command`: _lib imports yaml too, so
    # at this point it is exactly the module that cannot be loaded. Same rule
    # though - name the interpreter that is actually short of the package, or the
    # fix can land in a different one and the retry fails identically.
    _exe = f'"{sys.executable}"' if ' ' in sys.executable else sys.executable
    print(
        'ERROR: PyYAML is required but not installed. '
        f'Install it with: {_exe} -m pip install pyyaml',
        file=sys.stderr,
    )
    sys.exit(2)

from _lib import (
    JPEG_ALIAS_SUFFIXES,
    PHOTO_EXTENSIONS,
    OriginalBackup,
    carries_person_record_fields,
    files_entry_is_main,
    COMPANION_KINDS,
    configure_utf8_stdout,
    db_mtime,
    EXIT_CLEAN,
    EXIT_ERRORS,
    EXIT_FAILURE,
    EXIT_WARNINGS,
    find_person_record_path,
    fmt_id_display,
    FhaConfigError,
    format_roots_orphan_warning,
    get_roots,
    grouping_stem,
    id_type_of,
    INDEX_SCHEMA_VERSION,
    inbox_triage_dirs,
    intake_default_rules,
    is_back_scan_candidate,
    is_fixture_path,
    is_valid_id,
    is_working_copy,
    jpeg_filing_name,
    load_fha_yaml,
    files_newer_than_index,
    record_freshness_snapshot,
    index_rebuild_reminder,
    sqlite_readonly_uri,
    normalize_id,
    parse_filename,
    parse_media_filename,
    path_to_alias_mapper,
    PHOTOINDEX_SCHEMA_VERSION,
    photo_reconcile_route,
    photoindex_status,
    PYPDF_FIRST_BAD,
    PYPDF_REQUIREMENT,
    pip_command,
    probe_sqlite,
    read_record,
    record_manifest_is_stale,
    resolve_path,
    resolve_root_arg,
    Result,
    roots_change_orphans,
    select_variation_primary,
    shell_quote,
    fha_launcher,
    sqlite_cache_schema_status,
    undecodable_file_recorder,
    VENDOR_DIR,
    browser_ext_doctor_check,
)
from _lib import heavy_run_lock_or_busy  # one long run at a time
from _lib import unfinished_set_aside_text, unfinished_set_asides  # a set-aside cut off

configure_utf8_stdout()

# ── CODE MAP ──────────────────────────────────────────────────────────────────
#
#  Freshness helpers (newest_record_mtime/newest_record_mtime_with_unreadable_dirs
#  imported from _lib)
#    _fmt_delta                - format a timedelta as a readable lag string
#    _format_unreadable_dirs   - display-string formatting for WHICH record
#                                folder is holding the index stale (the walk
#                                itself lives in _lib's shared watermark walk -
#                                audit finding: this used to re-walk
#                                sources/people/notes a second time itself)
#    _index_freshness          - .cache/index.sqlite age vs newest record
#    _photoindex_freshness     - .cache/photos.sqlite age vs photos root
#
#  Count helpers
#    _is_restricted_value      - restricted marker predicate (mirrors index.py)
#    _counts_from_index        - SQL queries against the fresh index
#    _index_rows               - the index rows that say what their files say
#    _counts_from_scan         - quick file walk when index is absent or stale
#
#  Git-asked checks (never a hand-rolled parser - precedent commit 0f92e0a)
#    _check_sources_gitignore  - #57: is anything under sources/ git-ignored?
#    _classify_gitignore_source - which file holds the pattern (root /
#                               nested / .git/info/exclude / global), since
#                               the remedy that works differs by location
#                               (PR #60 review, finding 1)
#
#  Orphaned back-scan check (#113)
#    _source_records           - every source's file list, from the index where it can
#    _check_orphaned_back_photos - an unlisted -back/_back sibling on disk
#                               beside a photo a source DOES list; its local
#                               _find_back_on_disk scans the directory via
#                               parse_media_filename (#145 followup, finding 2)
#
#  Main-image check (#200)
#    _main_image_rank          - 0 plain / 1 front / 2 other: select_variation_primary's order
#    _what_the_scan_is         - "the back of the photo", for the finding's wording
#    _check_wrong_main_image   - a record marking a back/copy is_primary while
#                               its plain front scan is listed beside it
#
#  Photos filed with the documents
#    _check_photos_filed_as_documents - a .webp/.jfif photo source whose file is
#                               under documents/, with the refile preview
#
#  Unresolved companion-owner check (#193/#179 followup, round 4, finding 4)
#    _check_unresolved_companion_owners - a mid-graduation research companion
#                               (id-less filename) whose frontmatter DOES carry
#                               a valid P-id, but that id names no profile
#                               anywhere - the state lint.py's own is_companion
#                               test falls through (it requires parse_filename
#                               to succeed on the FILENAME first), so lint
#                               misreports it as a profile missing required
#                               fields instead of the real problem
#
#  What was cut off part way
#    _check_cut_off            - an undo, a filing or the last command that a power
#                               cut stopped; `fha undo` settles it
#
#  Top-level
#    run_doctor                - orchestrate all checks; return a Result (no printing)
#    _cmd_doctor               - render a doctor Result to stdout → exit code
#    register                  - attach 'doctor' to the main fha parser
#    _run_doctor               - argparse → run_doctor → _cmd_doctor bridge
#    _standalone_main          - for `python tools/doctor.py` direct invocation
#
# ─────────────────────────────────────────────────────────────────────────────

_OK   = '✓'
_BAD  = '✗'
_WARN = '⚠'


class _LintSkipped(Exception):
    """The lint pass did not run: another long fha command holds the archive.
    A health check answers at once, so it reports that rather than wait."""


def _lint_skipped_text(skipped: _LintSkipped) -> str:
    return (f'not checked, because another fha command is working on this archive '
            f'({skipped}).')


def _installed_version(package: str) -> tuple[int, ...] | None:
    """The installed package's version as numbers, e.g. (7, 2, 0), read from
    its install metadata without importing it; None when that cannot be read."""
    import importlib.metadata
    try:
        raw = importlib.metadata.version(package)
    except Exception:
        return None
    parts = []
    for piece in str(raw).split('.'):
        digits = re.match(r'\d+', piece)
        if not digits:
            break
        parts.append(int(digits.group()))
    return tuple(parts) or None

# How to spell the launcher in a command meant to be copied and run as it stands.
#
# `fha` is a FILE at the archive root - tools/scaffold.py ships `fha` (POSIX sh)
# and `fha.cmd` and nothing else - never a program on PATH, so a bare `fha …`
# is a command-not-found for everyone except a Windows Command Prompt user.
# Doctor's next steps are the report's whole point: they are already filled in
# with this archive's --root and are meant to be pasted back, so each one
# carries the prefix this machine's shell needs.
#
# Windows gets the PowerShell spelling because cmd.exe resolves a
# path-qualified `.\fha` through PATHEXT exactly as it resolves the bare name,
# while PowerShell refuses the bare form - `.\fha` strands nobody. This is the
# convention commit 7c6ee13 settled for the browser companion's copy card and
# f1a246d reused for the recordings skill's attach line; GETTING_STARTED.md and
# CHEATSHEET.md carry the same two spellings plus the bare cmd.exe one.
# `_lib.fha_launcher` holds the spelling, shared with every printed command
# that carries a `shell_quote` value (#400).
_LAUNCHER = fha_launcher()


# ── Freshness helpers (db_mtime / probe_sqlite live in _lib, shared with find) ──

def _fmt_delta(seconds: float) -> str:
    """Format a lag in seconds as 'Xh YmZs', 'YmZs', or 'Zs'."""
    total = int(seconds)
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f'{hours}h{minutes:02d}m{secs:02d}s'
    if minutes:
        return f'{minutes}m{secs:02d}s'
    return f'{secs}s'


def _format_unreadable_dirs(unreadable: list[Path], archive_root: Path) -> list[str]:
    """Record folders this machine cannot list, named as the human filed them.

    `newest_record_mtime` holds the index behind a folder it could not open -
    correctly, since records nobody read may have changed - but it reports one
    number and cannot say which folder. That leaves `fha doctor` printing
    "index is stale, run fha index" for a staleness `fha index` cannot clear:
    the human runs it, it stays stale, and the tool that exists to explain the
    archive to him has nothing more to say. So doctor names the folders.

    Pure formatting only - `unreadable` is `_index_freshness`'s own walk's
    already-collected list (via `record_freshness_snapshot`),
    not a fresh walk of its own. This used to re-walk sources/people/notes a
    SECOND time from scratch just to recover this list (audit finding: the
    same duplicate-expensive-walk shape already fixed once in report.py's
    places.run_candidates() history) - the one walk `_index_freshness`
    already makes is exactly the three record trees the watermark reads, so
    reusing its result cannot disagree about what "a record folder" means
    either.
    """
    shown = []
    for path in unreadable:
        try:
            shown.append(path.relative_to(archive_root).as_posix())
        except ValueError:
            shown.append(str(path).replace('\\', '/'))
    return sorted(shown)


def _index_freshness(archive_root: Path, snapshot=None) -> tuple[str, str, list[str]]:
    """
    Check .cache/index.sqlite against the newest record mtime. `snapshot` is a
    `record_freshness_snapshot` the caller already has.

    Returns (status, detail, unreadable_dirs):
      'fresh'  → detail = '', unreadable_dirs = []
      'stale'  → detail = human-readable lag (e.g. '5m32s'), unreadable_dirs
                 names any sources/people/notes folder that would not list
                 this walk (usually empty; see `_format_unreadable_dirs`)
      'absent' → detail = '', unreadable_dirs = []

    #48: ORs a path-manifest check onto the mtime watermark below - a
    DELETED source/person/notes file never raises any remaining file's
    mtime, so the watermark alone would keep reading 'fresh' over a record
    it lost (this is the eleven-signals-disagreeing bug: `fha doctor` and
    `fha find`/`open_index_db` must agree on the same archive state, and
    before this fix only the watermark half was shared between them).
    A manifest-only deletion has no later mtime to measure a lag against, so
    its detail reports the catalog's own age instead - the same shape
    `photoindex_status` already uses for its config-drift case.
    """
    db_path = archive_root / '.cache' / 'index.sqlite'
    mtime = db_mtime(db_path)
    if mtime is None:
        return ('absent', '', [])

    schema_status, schema_detail = sqlite_cache_schema_status(
        db_path,
        INDEX_SCHEMA_VERSION,
        ('persons', 'sources', 'claims'),
    )
    if schema_status in {'unreadable', 'old-schema'}:
        return (schema_status, schema_detail, [])

    snapshot = snapshot or record_freshness_snapshot(archive_root)
    record_mtime, unreadable = snapshot.newest, snapshot.unreadable
    unreadable_dirs = _format_unreadable_dirs(unreadable, archive_root)
    if record_mtime != 0.0 and mtime < record_mtime:
        return ('stale', _fmt_delta(record_mtime - mtime), unreadable_dirs)

    if record_manifest_is_stale(archive_root, snapshot.manifest):
        return ('stale', _fmt_delta(max(0.0, time.time() - mtime)), unreadable_dirs)

    return ('fresh', '', [])


def _photoindex_freshness(archive_root: Path, fha_config: dict) -> tuple[str, str]:
    """
    Check .cache/photos.sqlite against the newest catalogued photo or folder
    in the photos root (a Thumbs.db or PDF never counts, #202).

    Delegates to the shared _lib.photoindex_status so find and doctor agree on
    whether photos.sqlite is usable.  The shared helper probes the schema BEFORE
    the empty/missing-photo-root short-circuit, so a corrupt DB is reported
    'unreadable' rather than 'fresh'.  Returns (status, detail) with status in
    {'fresh', 'stale', 'unreadable', 'absent'}.
    """
    status, lag = photoindex_status(archive_root, fha_config)
    if status == 'stale':
        return ('stale', _fmt_delta(lag))
    return (status, '')


# ── Count helpers ─────────────────────────────────────────────────────────────

def _is_restricted_value(value) -> bool:
    """True when a `restricted:` value marks a source as restricted.

    Mirrors the predicate the index builder uses to fill sources.restricted
    (index.py `_is_restricted_value`; duplicated per tool because tools never
    import tools - TOOLING §15): the boolean `true` or any free-text type
    (`dna`, `by-request`, `deadname`, ...) all count; only an absent or
    explicitly-false value does not. The scan path must count with exactly
    these semantics or the two count paths would disagree on any archive
    that uses typed markers. (`read_record` coerces YAML booleans to the
    strings 'true'/'false'.)"""
    return value not in (None, False, '', 'false')


def _counts_from_index(archive_root: Path) -> dict | None:
    """
    Query restricted / living counts directly from the fresh index.
    Returns None if the index can't be opened (fall back to scan).
    """
    db_path = archive_root / '.cache' / 'index.sqlite'
    status, _detail = sqlite_cache_schema_status(
        db_path,
        INDEX_SCHEMA_VERSION,
        ('persons', 'sources'),
    )
    if status != 'fresh':
        return None
    try:
        conn = sqlite3.connect(str(db_path))
        restricted = conn.execute(
            "SELECT COUNT(*) FROM sources WHERE restricted = 1"
        ).fetchone()[0]
        row = conn.execute(
            "SELECT SUM(living='true'), SUM(living='unknown') FROM persons"
        ).fetchone()
        conn.close()
        return {
            'restricted': restricted,
            'living': row[0] or 0,
            'unknown': row[1] or 0,
            # Parity with `_counts_from_scan`'s shape (the two must stay
            # comparable key-for-key). Always 0 here: this path reads rows,
            # not files, so it cannot tell whether a record was skipped for
            # its encoding - `fha index` said so when it built these rows, and
            # `fha lint` names the files as W128.
            'unread': 0,
        }
    except Exception:
        return None


def _index_rows(archive_root: Path, now: dict[str, float] | None, sql: str) -> dict[str, tuple]:
    """{record file: the rest of its row} for the rows `sql` gives, the path
    first, so that doctor need not open every record of a big archive again.
    Only rows that say what the file says (`_lib.files_newer_than_index`): a
    file left out is one to read. `now` is the record files and their times;
    empty without it, or without an index these tools can use."""
    if now is None:
        return {}
    try:
        conn = sqlite3.connect(
            sqlite_readonly_uri(archive_root / '.cache' / 'index.sqlite'), uri=True)
        try:
            newer = files_newer_than_index(archive_root, conn, now)
            if newer is None:
                return {}
            rows = {Path(path).as_posix(): tuple(rest) for path, *rest in conn.execute(sql)}
        finally:
            conn.close()
    except sqlite3.Error:
        return {}
    return {rel: row for rel, row in rows.items() if rel not in newer}


def _counts_from_scan(archive_root: Path, now: dict[str, float] | None = None) -> dict:
    """
    Quick-scan counts when the index is absent or stale. With `now`, a file the
    index has read as it is now is counted from its row (`_index_rows`).  Parses only
    frontmatter of profile files (skips companion files to avoid double-counting
    person records that share a P-id with timeline/research/etc. companions).

    A record whose bytes will not decode as UTF-8 is skipped and counted in
    `unread`, never allowed to raise (#68). `fha doctor` is the command every
    error message in this suite points at - including the one a decode crash
    itself prints - so a traceback here left the human with the recovery
    command telling them to run the recovery command. These are counts of
    PRIVACY-bearing records, though, so a skip cannot pass in silence either:
    the caller prints `unread` as the same kind of "counted low" caveat the
    unreadable-folder case gets, because a low number a human reads as a total
    is worse than no number.
    """
    restricted = living_true = living_unknown = 0
    unread: list[Path] = []
    note_unread = undecodable_file_recorder(unread)

    sources_dir = archive_root / 'sources'
    if sources_dir.is_dir():
        rows = _index_rows(archive_root, now, 'SELECT path, restricted FROM sources')
        for p in sources_dir.rglob('*.md'):
            row = rows.get(p.relative_to(archive_root).as_posix())
            if row is not None:
                restricted += row[0]
                continue
            rec = read_record(p, on_decode_error=note_unread)
            if rec['undecodable']:
                continue
            # Same predicate the index write uses - a typed value
            # (`restricted: by-request`) counts, matching WHERE restricted = 1
            # on the index path.
            if _is_restricted_value(rec['meta'].get('restricted')):
                restricted += 1

    people_dir = archive_root / 'people'
    if people_dir.is_dir():
        rows = _index_rows(archive_root, now, 'SELECT path, living FROM persons')
        for p in people_dir.rglob('*.md'):
            parsed = parse_filename(p)
            if not parsed or parsed.get('kind') != 'profile':
                continue
            row = rows.get(p.relative_to(archive_root).as_posix())
            if row is not None:
                living_val = row[0]
            else:
                rec = read_record(p, on_decode_error=note_unread)
                if rec['undecodable']:
                    continue
                living_val = str(rec['meta'].get('living', '')).lower()
            if living_val == 'true':
                living_true += 1
            elif living_val == 'unknown':
                living_unknown += 1

    return {'restricted': restricted, 'living': living_true,
            'unknown': living_unknown, 'unread': len(unread)}


# ── Sources swallowed by .gitignore (#57) ───────────────────────────────────

def _check_sources_gitignore(archive_root: Path, roots: dict,
                              lines: list[str], checks: list[dict]) -> int:
    """Ask git whether an unanchored `.gitignore` pattern is untracking sources/.

    #57: a `.gitignore` pattern without a leading slash (`photos/`) matches a
    directory of that name at ANY depth, so it also catches `sources/photos/` -
    the SOURCE RECORDS (.md files carrying claims) that document each photo,
    not the binary asset the pattern was meant for. Nothing else surfaces
    this: `fha lint` is clean, `git status` shows nothing, the files read
    fine on disk. An archive made from a template carrying that mistake
    silently drops its photo (or document, or inbox-named) source records
    from version control forever, and `fha update-tools` never touches a
    committed `.gitignore` - it is the archive's own file - so an archive
    already exposed stays exposed until something tells the owner.

    ASK GIT, do not reimplement it - same reasoning as the .gitattributes
    check below (precedent commit 0f92e0a): three hand-rolled parsers in
    this codebase's history were each wrong in a different way, and `git
    check-ignore` already implements precedence, negation and anchoring
    correctly. Probes every mapped-root alias name (`roots:` keys - normally
    `photos`/`documents`, the exact names the bug collides with) as a
    sources/ subfolder, plus every subfolder that actually exists under
    sources/ today, so a custom source_type folder name is covered too. One
    batched `git check-ignore -v` call answers for every probe at once - it
    exits 0 if ANY probe is ignored, 1 if none are, and either way prints one
    line per ignored probe naming the exact pattern and line number that did it.

    `-v` ALSO prints a line for a probe that matched a `!`-negated pattern -
    the probe is NOT ignored (a whitelist-style `.gitignore`, `*` followed by
    `!sources/**`, is a normal way to track only sources/ in an otherwise-
    ignored tree), but git still exits 0 and still names the matching rule.
    Those lines are not findings and are filtered out below before the
    anchoring advice is built - anchoring a negated pattern by prefixing `/`
    would turn `!sources/**` into `/!sources/**`, which git parses as a
    LITERAL path named "!sources/**" rather than a negation, silencing the
    unignore rule and re-ignoring the very file this check exists to
    protect. Verified against real git, not reasoned about (PR #60 review).
    """
    sources_dir = archive_root / 'sources'
    probe_names: set[str] = set(roots.keys()) if isinstance(roots, dict) else set()
    if sources_dir.is_dir():
        probe_names.update(p.name for p in sources_dir.iterdir() if p.is_dir())
    if not probe_names:
        return EXIT_CLEAN

    probes = [f'sources/{name}/probe.md' for name in sorted(probe_names)]
    try:
        # `-c core.quotePath=false` (must precede the subcommand) stops git
        # from C-quoting a non-ASCII path (`"sources/f\303\266tos/probe.md"`)
        # - PR #60 review, finding 2b. Left unquoted, the trailing
        # `/probe.md` strip below (path.endswith(...)) matches again; quoted,
        # it silently didn't, and the raw quoted probe path leaked into the
        # report. `encoding='utf-8'` (PR #60 review, finding 2a) replaces the
        # implicit locale-codepage decode, which mangled `fötos/` into
        # `fÃ¶tos/` on a Windows cp1252 console - an instruction to edit a
        # string that does not exist in the file. Both verified against a
        # real repo with a non-ASCII, git-tracked folder, not reasoned about.
        out = subprocess.run(
            ['git', '-c', 'core.quotePath=false', 'check-ignore', '-v', '--'] + probes,
            cwd=str(archive_root), capture_output=True, text=True,
            encoding='utf-8', errors='replace', timeout=15,
        )
    except (OSError, subprocess.SubprocessError, UnicodeDecodeError):
        return EXIT_CLEAN          # no usable git: this check cannot answer, so it says nothing

    if out.returncode not in (0, 1):
        return EXIT_CLEAN          # not a git repo (or another answer git can't give) - say nothing

    # -v prints one "source:line:pattern\tpath" line per IGNORED probe and
    # nothing for the rest, so the exit code alone can't tell us which
    # sources/ subfolder (if any) is affected - parse the matched lines.
    findings: list[tuple[str, str, str, str]] = []
    for line in out.stdout.splitlines():
        if not line.strip() or '\t' not in line:
            continue
        rule, path = line.split('\t', 1)
        m = re.match(r'^(?P<file>.+):(?P<lineno>\d+):(?P<pattern>.*)$', rule)
        if not m:
            continue
        pattern = m.group('pattern')
        if pattern.startswith('!'):
            continue        # negated: probe is NOT ignored - not a finding, see docstring
        findings.append((path, m.group('file'), m.group('lineno'), pattern))

    if not findings:
        return EXIT_CLEAN

    for path, gi_file, lineno, pattern in findings:
        rel_dir = path[:-len('/probe.md')] if path.endswith('/probe.md') else path
        kind = _classify_gitignore_source(gi_file)
        if kind == 'root':
            # git already resolves `gi_file` relative to the REPOSITORY root
            # (verified: even run from an archive with no `.git` of its own,
            # nested inside a parent repo, `check-ignore -v` still prints
            # `.gitignore`, not `../.gitignore`) - so a bare `.gitignore`
            # here really is the top-of-tree file, and a leading `/` really
            # does anchor to it. Unchanged from round 1.
            anchored = pattern if pattern.startswith('/') else f'/{pattern}'
            remedy = (
                f'anchor it to the archive root - change `{pattern}` to '
                f'`{anchored}` in {gi_file} so it stops matching {rel_dir}/'
            )
        elif kind == 'nested':
            # PR #60 review, finding 1: a leading `/` in a NESTED .gitignore
            # anchors to THAT FILE's own directory, not the archive root - so
            # the round-1 advice was a no-op here (verified against real
            # git: `git add -n` still refused after "fixing" it). The
            # working fix has to happen in the file that actually holds the
            # pattern: delete the line, or negate it in place. `!{pattern}`
            # on the next line, in the SAME file, is verified to un-ignore
            # the path again regardless of whether `pattern` already carries
            # a leading slash.
            containing_dir = gi_file.rsplit('/', 1)[0]
            remedy = (
                f'{gi_file} is not the repository\'s top .gitignore, so a '
                f'leading slash there only reaches {containing_dir}/, not the '
                f'archive root - remove the `{pattern}` line (line {lineno}) '
                f'from {gi_file}, or add `!{pattern}` on the next line in the '
                f'same file, to stop it matching {rel_dir}/'
            )
        else:
            # kind in ('local_exclude', 'global'): the pattern is not even in
            # a file the archive carries - `.git/info/exclude` is per-clone
            # and never committed, and a global `core.excludesFile` is a
            # machine-wide setting outside the archive entirely. Anchoring
            # (round 1's advice) is not "wrong" in the sense of failing to
            # match - it does - but instructing a non-technical owner to
            # hand-edit either is a dead end (AGENTS.md: no hand-editing
            # hidden/vendored internals; a global file also risks changing
            # behavior for every OTHER repo on the machine). A negation in
            # the archive's OWN root .gitignore overrides both - verified
            # against real git - and is a file the owner already knows.
            where = (
                'this repository\'s local exclude list (.git/info/exclude - '
                'not part of the archive, and not shared with any copy of it)'
                if kind == 'local_exclude' else
                f'a git setting on this computer that applies to every '
                f'repository ({gi_file}), not to this archive'
            )
            remedy = (
                f'the pattern lives in {where} - add `!{rel_dir}/` to the '
                f'.gitignore at the archive root instead, so it stops '
                f'matching {rel_dir}/ there'
            )
        lines.append(
            f'sources ignored: {rel_dir}/ is caught by {gi_file}:{lineno} '
            f'(pattern `{pattern}`)  next: {remedy}'
        )
    checks.append({
        'id': 'sources_gitignore', 'status': 'warn',
        'detail': f'{len(findings)} sources/ subfolder(s) ignored: '
                  + ', '.join(f[0].rsplit("/probe.md", 1)[0] for f in findings),
        'next_step': 'anchor or remove the offending .gitignore pattern(s) - see report for where',
    })
    return EXIT_WARNINGS


def _classify_gitignore_source(gi_file: str) -> str:
    """Where a `check-ignore -v` source file actually lives (PR #60 review,
    finding 1) - the remedy that works differs by location, so the report
    text has to know which one it is looking at.

    `check-ignore -v` prints `gi_file` relative to the REPOSITORY root, not
    the current directory and not the archive root (verified against real
    git - run from an archive nested inside a parent repo with no `.git` of
    its own, it still prints `.gitignore`, never `../.gitignore`). So:

      - `.gitignore` (no directory component) is the repo's own top-level
        file - a leading `/` genuinely anchors there.
      - `.git/info/exclude` is the repo-local exclude list - never
        committed, never shared with a clone.
      - an absolute path is a machine-global `core.excludesFile` - same
        problem, wider: it is not this archive's file at all.
      - anything else (a directory component, e.g. `sources/.gitignore`) is
        a NESTED .gitignore - a leading `/` only anchors within its own
        folder, so it cannot reach the archive root.
    """
    posix = gi_file.replace('\\', '/')
    if Path(gi_file).is_absolute():
        return 'global'
    if posix == '.git/info/exclude':
        return 'local_exclude'
    if posix == '.gitignore':
        return 'root'
    return 'nested'


# ── Orphaned back-scan check (#113) ─────────────────────────────────────────

def _source_records(archive_root: Path, now: dict[str, float] | None = None,
                    ) -> list[tuple[Path, dict]]:
    """Every source file with the parts of its record the photo checks read
    (`id`, `source_type`, `files`), in path order: from the index where its row
    can be trusted (`_index_rows`), else from the file."""
    rows = _index_rows(archive_root, now, 'SELECT path, id, source_type, files FROM sources')
    out = []
    for path in sorted((archive_root / 'sources').rglob('*.md')):
        row = rows.get(path.relative_to(archive_root).as_posix())
        if row is None:
            out.append((path, read_record(path, on_decode_error=lambda p: None)))
        else:
            sid, kind, files = row
            out.append((path, {'meta': {'id': sid, 'source_type': kind,
                                        'files': json.loads(files) if files else None}}))
    return out


def _check_orphaned_back_photos(archive_root: Path, fha_config: dict,
                                 lines: list[str], checks: list[dict],
                                 records: list[tuple[Path, dict]] | None = None) -> int:
    """#113: flag a `-back`/`_back` photo sibling sitting on disk, unlisted,
    beside a photo a source's `files:` DOES list.

    A real migration found this happen for real: a role-inference mistake (or
    a human simply overlooking it) filed a print's front but never noticed
    its back scan sitting right beside it - the back is frequently the ONLY
    surviving caption or provenance note for that item, so an unlisted one is
    not cosmetic. `fha process`'s own import now pulls an unambiguous back
    sibling in automatically for a plain document scan (#113's companion
    fix), but that guards only the moment of import; this check is the
    standing safety net - for photos filed before the fix existed, for a
    photo variation SET where the human answered "separate" or "skip" to the
    one/separate/skip prompt (leaving the back its own ordinary, unmentioned
    file), and for anything hand-filed outside `fha process` altogether.

    Photos are never renamed (SPEC §12.1), so the check is a plain filename
    comparison, never an exiftool call: for every photo file a source DOES
    list, compute its `base_id` (`_lib.grouping_stem` - the same key `fha
    process`'s own variation grouping uses) and look beside it on disk for a
    `part_kind == 'back'` sibling sharing that `base_id`, via a directory
    scan + `parse_media_filename` (`_find_back_on_disk`, a local twin of
    `process.py`'s own `_find_back_sibling` - #145 followup review, finding
    2) rather than hand-building one or two lowercase, same-extension
    candidate paths: a back scan saved in a different CASE
    (`scan-BACK.jpg`) or a different EXTENSION (`scan-back.jpeg` beside a
    `.jpg` primary) is found the same way `fha process` finds it at import
    time. A `role: back` file already listed for a base_id is recognized by
    its RECORDED role, not by re-deriving one from the back file's own name
    (a human may have filed a back scan under a slightly different name than
    the grammar would predict) - but listing one back does not stop this
    check from looking for MORE: `_find_back_on_disk` still runs for every
    group regardless of whether it already has a listed back, and the
    `listed` filter below drops only the candidate(s) actually named in
    `files:`, so a SECOND, still-unlisted back-shaped file beside an
    already-attached one is still reported (issue #169 followup review,
    finding 3 - the earlier code exited the whole group the moment ANY back
    was listed, so attaching one of two candidates per this very check's own
    advice made the other invisible on every later run instead of surfacing
    on its own as the advice promised).

    A copy-lettered listed file (`x-00100b.jpg` - TOOLING §6's copy-print
    grammar, #113) is skipped when building the base_id candidates: it names
    a SEPARATE physical print from the group's plain/unlettered scan, and
    #113's own `fha process` fix never infers ITS back from a different
    print's back either. Folding the letter off via `grouping_stem` for this
    comparison would collapse `x-00100b.jpg` and `x-00100.jpg` onto the same
    key and recommend attaching the unlettered print's back scan to the
    COPY's source instead - corrupting the association #113 exists to keep
    straight. Only a plain listed file (no variant letter) is ever a
    candidate here.

    Candidates are keyed by `(parent folder, base_id)`, not `base_id` alone:
    two listed photos sharing a basename from DIFFERENT folders (an unusual
    but legal `files:` shape - the same base name reused across two album
    folders) are physically distinct siblings with physically distinct
    potential backs, and collapsing them onto one dict key would silently
    check only whichever one was encountered first.

    Scoped to the photos root only. A documents-root file is RENAMED on
    import (`{slug}_{S-id}.ext`), so its original folder no longer holds a
    filename-comparable sibling once processed - there is no reliable
    after-the-fact filename check for a document the way there is for a
    photo, which is exactly why the document side of #113 is fixed at
    IMPORT time instead (`process_document`'s own back-sibling pull-in).

    The suggested repair command names the source's REAL listed primary path
    (already in hand - this check is iterating the record's own `files:` to
    find the orphan) rather than a placeholder a human would have to fill
    in by hand, and quotes both file arguments with `_lib.shell_quote` so a
    path containing spaces still runs when copied verbatim - UNLESS that
    primary is itself missing from disk (#145 followup review, finding 5):
    `fha process {primary} --more ...` needs an existing FILE argument, so
    naming a vanished primary there would hand back a command that fails the
    moment it is run. That case routes to the missing-file recovery path
    instead, mirroring lint.py's own E011 guidance for a missing inventory
    file (`fha reconcile` re-ties a MOVED photo by the SOURCE: keyword
    inside it; it cannot help a truly deleted file or a changed `roots:`
    mapping). The missing-primary
    check runs BEFORE the ambiguous-candidate branch below and covers BOTH
    the one-candidate and 2+-candidate shapes (issue #169 followup review,
    finding 6): a missing primary with multiple unlisted back candidates is
    just as unable to support a real `fha process {primary} --more ...`
    command as the one-candidate case is, so it gets the same reconciliation
    recovery text rather than the ambiguity branch's own (would-be-broken,
    for the identical reason) command suggestion.

    The ambiguous-candidate finding (issue #169, finding 2) is counted and
    reported SEPARATELY from the plain orphaned-back-scan count in the
    structured `checks` list this function appends to (issue #169 followup
    review, finding 5) - `attach each` is wrong advice when doctor could not
    tell which candidate is real, so `ambiguous_back_photos` carries its own
    count and its own next_step, distinct from `orphaned_back_photos`. Its
    recovery text also never tells the human to rename or delete a file
    inside the photos root to disambiguate (issue #169 followup review,
    finding 1) - photos-root files are never renamed by this tool
    (AGENTS.md), so the fix is always to attach the correct candidate, never
    to touch the other one to make the finding go away.
    `ambiguous_back_photos`'s own structured `next_step` names `{_LAUNCHER}`
    and `--root` the same way its detailed report text does (issue #169
    followup review round 2, post-merge Codex pass on #175) - a headless
    consumer that reads only that field, not the human-readable report, used
    to get a bare `fha process ...` that cannot run from a shell without
    `fha` on PATH.

    A GROUP that already lists a `role: back` entry is no longer skipped
    entirely once its OTHER candidates are considered (the removal of the
    old `has_back` group-skip, above, means a leftover unlisted candidate
    now resurfaces instead of staying invisible forever) - but that leftover
    candidate reaching the single-candidate branch does NOT mean it is safe
    to hand a ready "next: attach it" command the way a genuinely un-backed
    group's orphan gets (issue #169 followup review round 2): the owner may
    have already resolved an earlier ambiguous pairing by attaching the
    OTHER candidate, in which case this one is exactly the file they
    implicitly rejected. Its own `duplicate_back_photos` finding instead
    reports it for investigation, naming the already-listed back scan so a
    human can compare the two by hand.

    Finally, `sample_path` records whichever entry's OWN `role:` is
    `primary` for a group's `disk_path`, not simply whichever entry the
    `files:` list happens to name FIRST (issue #169 followup review round
    2): a hand-authored list that orders `role: back` ahead of `role:
    primary` for the same base_id would otherwise leave the BACK file as
    `disk_path`, and every existence check and repair command below would
    then silently operate as though the back scan were the primary.
    """
    sources_dir = archive_root / 'sources'
    if not sources_dir.is_dir():
        return EXIT_CLEAN
    try:
        resolve_path('photos', fha_config, archive_root)
    except FhaConfigError:
        return EXIT_CLEAN          # no usable photos root: nothing to check

    def _find_back_on_disk(parent_dir: Path, base_id: str) -> list[Path]:
        """Scan `parent_dir` for every `part_kind == 'back'` sibling sharing
        `base_id` (case-insensitive) - a LOCAL TWIN of `process.py`'s own
        `_find_back_sibling`, which scans a directory with the same
        `parse_media_filename` parser instead of hand-building one or two
        lowercase, same-extension candidate paths and probing each with
        `.is_file()` (#145 followup review, finding 2). Tools never import
        tools (TOOLING §15), so this is a duplicate of that scan, not a
        cross-module call - but it needs to recognize exactly the same
        back-sibling SHAPES `fha process` now does at import time, or a
        photo filed before this check last ran (or filed with a back saved
        in a different case/extension) reports clean here while genuinely
        carrying an unlisted back scan.

        Two gaps the old two-candidate guess could not see, both real on an
        actual filesystem: a back scan saved in a DIFFERENT CASE than the
        primary (`scan-BACK.jpg` beside `scan.jpg`, on a case-sensitive
        filesystem where a lowercase guess never matches), and one saved
        with a DIFFERENT EXTENSION (`scan-back.jpeg` beside a `scan.jpg`
        primary). Both parse to `part_kind == 'back'` with the same
        `grouping_stem`, so the scan finds them.

        Returns every match, not just a lone one: ambiguity (more than one
        candidate) is left for the CALLER to report as its own finding
        (issue #169, finding 2) rather than resolved - or silently
        refused - here. `process.py`'s `_find_back_sibling` now refuses on
        ambiguity at import time (#145 finding 4), which is right for a
        ONE-TIME import; this check instead re-scans an archive that may
        have been evolving for years, on every `fha doctor` run, so
        hard-refusing every run until a human resolves the ambiguity would
        make doctor itself unusable for an unrelated reason. Collapsing
        "two different unlisted candidates" into the same empty result as
        "genuinely nothing found" would just trade that unusable-doctor
        failure mode for a silently-clean one instead - so the caller gets
        the full list and names every candidate in its finding, and a human
        resolves it by hand from there.
        """
        if parent_dir not in backs_by_folder:
            backs_by_folder[parent_dir] = _backs_in(parent_dir)
        return backs_by_folder[parent_dir].get(base_id.lower(), [])

    # Each photo folder is listed once however many sources list a photo in
    # it: one folder can hold thousands of photos, each with its own source.
    backs_by_folder: dict[Path, dict[str, list[Path]]] = {}

    def _backs_in(folder: Path) -> dict[str, list[Path]]:
        """Every back scan in `folder`, by the lowercase name it shares with its front."""
        try:
            siblings = list(folder.iterdir())
        except OSError:
            return {}
        backs: dict[str, list[Path]] = {}
        for candidate in siblings:
            # A note beside a scan (`x-back.md`, a Lightroom `x-back.xmp`) is
            # not a scan of the back: the shared rule `process` files by (#276).
            if not is_back_scan_candidate(candidate):
                continue
            candidate_parsed = parse_media_filename(candidate.stem)
            if candidate_parsed.part_kind != 'back' or not candidate.is_file():
                continue
            # The back of print B ('x-01400b-back') belongs to print B, and a
            # crop of a back is a detail of it, not a second back. Neither is
            # print A's orphaned back; suggesting it would file print B's
            # writing on print A's record (#209 audit; the same rule
            # `process._find_back_sibling` applies).
            if (candidate_parsed.variant_id is not None or candidate_parsed.is_crop
                    or candidate_parsed.is_restored):
                continue
            backs.setdefault(grouping_stem(candidate_parsed).lower(), []).append(candidate)
        return backs

    findings: list[str] = []
    # Counted separately from `findings` (issue #169 followup review, finding
    # 5): an ambiguous finding and a genuinely-resolvable orphaned one need
    # DIFFERENT next-step advice ("attach each" is flatly wrong for an
    # ambiguous pair - neither can be safely attached without a human
    # choosing which is real), so a structured Result.data['checks'] consumer
    # needs its own count and instruction for each, not one shared bucket
    # that silently mislabels the ambiguous ones.
    n_ambiguous = 0
    # A THIRD bucket, distinct from both of the above (issue #169 followup
    # review round 2): a single leftover unlisted candidate in a group that
    # ALREADY lists a back is not the same situation as a group with no back
    # at all - see `duplicate_back_photos` below.
    n_needs_investigation = 0
    if records is None:
        records = _source_records(archive_root)
    # Every photos-root file ANY source lists. A back already filed on its
    # own record (print B's back on print B's source) is not an orphan of
    # this one, even when the names line up (#209 audit).
    listed_anywhere: set[str] = set()
    for _rp, _rec in records:
        # The same guards the main loop applies: one hand-damaged record
        # (`files: 1`, a meta that is not a mapping) must not stop doctor
        # (#209 review).
        if _rec.get('undecodable') or _rec.get('parse_errors'):
            continue
        _meta = _rec.get('meta')
        _files = _meta.get('files') if isinstance(_meta, dict) else None
        if not isinstance(_files, list):
            continue
        for _item in _files:
            if isinstance(_item, dict) and str(_item.get('file') or '').startswith('photos/'):
                listed_anywhere.add(str(_item['file']))
    alias_of = path_to_alias_mapper('photos', fha_config, archive_root)
    route = None   # photo_reconcile_route, worked out on first need (it walks photos/)
    for record_path, rec in records:
        if rec.get('undecodable') or rec.get('parse_errors'):
            continue                # unreadable/malformed - not this check's job
        entries = (rec.get('meta') or {}).get('files')
        if not isinstance(entries, list) or not entries:
            continue

        listed: set[str] = set()
        # (parent folder, base_id) -> one on-disk Path sharing that key, so two
        # same-named siblings from different folders are tracked independently.
        sample_path: dict[tuple[Path, str], Path] = {}
        # Which keys already list a `role: back` entry, and under which
        # alias(es) - issue #169 followup review round 2 (see this function's
        # own docstring): the group is no longer skipped outright just
        # because it has a listed back, but a leftover unlisted candidate in
        # such a group still needs to be told apart from one in a group with
        # no back at all.
        back_aliases: dict[tuple[Path, str], list[str]] = {}
        for item in entries:
            if not isinstance(item, dict):
                continue
            file_alias = item.get('file')
            if not file_alias or not str(file_alias).startswith('photos/'):
                continue               # a documents-root entry: not this check's job
            listed.add(str(file_alias))
            try:
                on_disk = resolve_path(str(file_alias), fha_config, archive_root)
            except FhaConfigError:
                continue
            parsed = parse_media_filename(on_disk.stem)
            if parsed.variant_id is not None:
                continue            # a copy-letter print - never a back candidate (#113)
            key = (on_disk.parent, grouping_stem(parsed))
            role = str(item.get('role') or '').strip().lower()
            if role == 'back':
                back_aliases.setdefault(key, []).append(str(file_alias))
            # The main-file entry (`is_primary: true`) always claims `disk_path` for
            # its key, even when a differently-roled entry for the same
            # base_id was listed EARLIER in the files: list (issue #169
            # followup review round 2): plain `setdefault` instead kept
            # whichever entry came first, so a hand-authored list ordering
            # `role: back` ahead of the main file silently left the BACK
            # file as `disk_path` - every existence check and repair command
            # below then operated as though the back scan were the primary.
            # A non-primary entry only fills the slot as a fallback, so a
            # group that never marks a main file at all keeps its old
            # first-entry-wins behavior.
            if files_entry_is_main(item) or key not in sample_path:
                sample_path[key] = on_disk

        for (parent_dir, base_id), disk_path in sample_path.items():
            key = (parent_dir, base_id)
            candidates = _find_back_on_disk(parent_dir, base_id)
            # A candidate already listed under some OTHER role (an
            # `attachment`, say, rather than `back`) is not orphaned - drop
            # it before judging ambiguity, or a second, genuinely-unlisted
            # candidate would be reported as "ambiguous" against a file
            # that needs no attention at all.
            unlisted = [
                c for c in candidates
                if alias_of(c) not in listed and alias_of(c) not in listed_anywhere
            ]
            if not unlisted:
                continue
            primary_alias = alias_of(disk_path)
            candidate_aliases = sorted(alias_of(c) for c in unlisted)

            if not disk_path.is_file():
                # #145 followup review, finding 5, and issue #169 followup
                # review, finding 6: the LISTED primary is itself missing
                # from disk (moved, deleted, or the roots: mapping changed),
                # so `fha process {primary_alias} --more ...` would fail
                # immediately - its positional FILE argument does not exist.
                # This check runs BEFORE the ambiguity branch below (not
                # after, and not only for the single-candidate case) so a
                # missing primary with 2+ unlisted back candidates ALSO
                # routes here rather than into the ambiguity branch's own
                # `fha process {primary_alias} --more ...` suggestion, which
                # would be exactly as broken for the same reason. Route to
                # the missing-file recovery path instead, mirroring lint.py's
                # own E011 guidance for a missing inventory file: `fha
                # reconcile` re-ties a MOVED photo by the SOURCE: keyword
                # inside it (#289; --with-exif reads that keyword when the
                # catalog has not caught up with the move); it cannot help if
                # the file is simply gone, or if roots: changed instead.
                names = ', '.join(candidate_aliases)
                what = (f'{names} sits' if len(candidate_aliases) == 1 else
                        f'{len(candidate_aliases)} unlisted back-shaped files ({names}) sit')
                # Routed the way lint's E011 is (_lib.photo_reconcile_route):
                # name the reconcile command that can work here, or the hand
                # edit when neither a current catalog nor exiftool exists.
                if route is None:
                    route = photo_reconcile_route(archive_root, fha_config)
                if route == 'none':
                    fix = (f'edit the `file: {primary_alias}` line in {record_path.name} '
                           "to the photo's new path under photos/ (exiftool is not "
                           'installed and the photo catalog is not current, so reconcile '
                           'cannot find it)')
                else:
                    flag = '' if route == 'catalog' else ' --with-exif'
                    fix = (f'run `{_LAUNCHER} reconcile{flag} --root "{archive_root}"` '
                           '(preview with --dry-run) to re-tie it')
                findings.append(
                    f'orphaned back scan: {what} on disk, but its listed '
                    f"primary {primary_alias} is missing from disk, so {record_path.name}'s "
                    'own entry needs fixing first - next: if the primary was moved within '
                    f'the photos root, {fix}, then re-run `fha doctor`; if it '
                    'was deleted or the roots: mapping changed, fix the record by hand.'
                )
                continue

            if len(unlisted) > 1:
                # Issue #169, finding 2: two (or more) DIFFERENT unlisted
                # back candidates (e.g. `scan-back.jpg` and `scan_back.jpeg`)
                # must not read as "no back scan" - `_find_back_on_disk`'s
                # own docstring explains why doctor still refuses to GUESS
                # which one is real; this finding instead names all of them
                # so a human can tell doctor is not clean here.
                n_ambiguous += 1
                names = ', '.join(candidate_aliases)
                # One complete, fully-quoted command PER candidate (issue #169
                # followup review, finding 4) - the earlier text spliced the
                # literal placeholder `<the file>` into the middle of a
                # command, even though this whole report is introduced with
                # "every `next:` below is a command you can copy" (the
                # preamble printed once at the top of `fha doctor`'s output).
                # Copying `<the file>` verbatim hands a shell `<the` as input
                # redirection and `fha` never even runs. Every candidate's
                # real alias is already in hand here, so there is no need for
                # a fill-in-the-blank placeholder at all - name the command
                # for each candidate and let the human pick which one to run.
                commands = ' or '.join(
                    f'`{_LAUNCHER} process {shell_quote(primary_alias)} --more '
                    f'{shell_quote(alias)} back --root "{archive_root}"`'
                    for alias in candidate_aliases
                )
                findings.append(
                    f'ambiguous back scan: {len(candidate_aliases)} unlisted back-shaped '
                    f"files sit on disk for {primary_alias} in {record_path.name}'s files: "
                    f'({names}) - doctor cannot tell which (if any) is the real back scan, '
                    'so it is not attaching either  next: figure out which one is right, '
                    f'then run the matching command: {commands} - never rename a file '
                    'under the photos root to force a resolution (AGENTS.md: photos are '
                    'never renamed); once the real one is attached and listed under role: '
                    "back, the other stops matching this ambiguous pairing and its own "
                    'unlisted-file finding surfaces on its own on the next `fha doctor` run '
                    'to investigate from there.'
                )
                continue

            candidate_alias = candidate_aliases[0]
            if key in back_aliases:
                # Issue #169 followup review round 2: this group ALREADY
                # lists a back scan - this leftover unlisted candidate may
                # be exactly the wrong/duplicate file an owner implicitly
                # rejected when they resolved an earlier ambiguous pairing
                # by attaching the OTHER candidate. A ready "next: attach
                # it" command here would read as doctor vouching for this
                # file being the real back scan, which is a judgment doctor
                # cannot make from a filename alone - so it gets its own,
                # investigate-first finding instead of the plain orphan
                # finding below.
                n_needs_investigation += 1
                already = ', '.join(sorted(back_aliases[key]))
                findings.append(
                    f'unlisted back-shaped file: {candidate_alias} sits on disk but is '
                    f"not listed in {record_path.name}'s files: - a back scan is "
                    f'ALREADY listed for {primary_alias} ({already})  next: needs '
                    'investigation, not an automatic attach - this may be a duplicate '
                    'scan or an incorrect candidate already rejected when an earlier '
                    'ambiguous pairing was resolved; compare it by hand against the '
                    f'listed back scan, and only attach it (`{_LAUNCHER} process '
                    f'{shell_quote(primary_alias)} --more {shell_quote(candidate_alias)} '
                    f'back --root "{archive_root}"`) if it turns out to be the correct '
                    'one after all.'
                )
                continue

            findings.append(
                f'orphaned back scan: {candidate_alias} sits on disk but is not '
                f'listed in {record_path.name}\'s files:  next: attach it - '
                f'`{_LAUNCHER} process {shell_quote(primary_alias)} --more '
                f'{shell_quote(candidate_alias)} back --root "{archive_root}"`'
            )

    if not findings:
        return EXIT_CLEAN
    lines.extend(findings)
    n_orphaned = len(findings) - n_ambiguous - n_needs_investigation
    if n_orphaned:
        checks.append({
            'id': 'orphaned_back_photos', 'status': 'warn',
            'detail': f'{n_orphaned} back scan(s) on disk but unlisted',
            'next_step': 'attach each with `fha process <primary> --more <back file> back`',
        })
    if n_needs_investigation:
        # A separate check id again, for the same reason ambiguous_back_
        # photos gets its own below (issue #169 followup review round 2):
        # "attach each" is exactly as wrong here as it is for a genuinely
        # ambiguous pair - a leftover unlisted candidate in a group that
        # ALREADY lists a back may be a rejected duplicate, so a headless
        # consumer of this field must not read it as a ready-to-run attach.
        # Non-command prose (finding 3's own alternative, applied here from
        # the start) rather than a `fha process ...` template, since this
        # bucket's whole point is that attaching is NOT the default action.
        checks.append({
            'id': 'duplicate_back_photos', 'status': 'warn',
            'detail': f'{n_needs_investigation} unlisted back-shaped file(s) where a '
                     'back scan is already listed',
            'next_step': ('investigate by hand before attaching anything - see the '
                          'detailed report for each candidate and its already-listed '
                          'back scan; it may be a duplicate or a previously-rejected '
                          'file'),
        })
    if n_ambiguous:
        # A separate check id, not folded into orphaned_back_photos above
        # (issue #169 followup review, finding 5): "attach each" is wrong
        # advice for an ambiguous pair - neither candidate can be safely
        # attached without a human first deciding which one is the real back
        # scan, so a headless consumer of Result.data['checks'] needs its
        # own count and its own, non-"attach each" next step here.
        #
        # The command template names `{_LAUNCHER}` and `--root` (issue #169
        # followup review round 2, post-merge Codex pass on #175), matching
        # the detailed report's own per-candidate commands above - a bare
        # `fha process ...` is a command-not-found on macOS, on Linux, and
        # in PowerShell (`fha` is a launcher FILE at the archive root, not a
        # program on PATH), so a headless consumer that renders or executes
        # only this structured field, never the human-readable report, used
        # to receive guidance that could not be copied as promised.
        checks.append({
            'id': 'ambiguous_back_photos', 'status': 'warn',
            'detail': f'{n_ambiguous} primary(ies) with 2+ unlisted back-shaped '
                     'candidates on disk',
            'next_step': ('resolve each by hand - see report for the candidate filenames; '
                          f'attach the correct one via `{_LAUNCHER} process <primary> '
                          f'--more <file> back --root "{archive_root}"` - never rename a '
                          'photos-root file to disambiguate'),
        })
    return EXIT_WARNINGS


# ── Main image names the back (#200) ─────────────────────────────────────────

def _main_image_rank(parsed) -> int:
    """How strongly a filename says "this is the photo's main image".

    0 a plain scan, 1 a front (copy a or none), 2 any other picture-side scan
    (a front or plain scan with a copy letter: 'Reunion-1950s.jpg', print B),
    3 anything else (a back, negative, crop, page, black-and-white copy),
    4 something kept with the photo (its envelope, folder, mount, note) - the
    same tiers `_lib.select_variation_primary` picks in, which takes the
    alphabetically-first file of the best tier present. Two files of the same
    tier are an even choice for the filename rule, so a record that names
    either one is right by the rule's own lights. Tier 2 matters: without it a
    bug-era record naming 'Reunion-1950s-back.jpg' over 'Reunion-1950s.jpg'
    ranked even and was never reported (#210 audit). Members of one folder
    group share a base name, so the selector's attachment rule never applies
    here.
    """
    if parsed.is_crop or parsed.is_restored:
        return 3
    if parsed.variant_id is None and parsed.part_kind == 'none':
        return 0
    if parsed.variant_id in (None, 'a') and parsed.part_kind == 'front':
        return 1
    if parsed.part_kind in ('none', 'front'):
        return 2
    if parsed.part_kind == 'attached':
        return 4    # the envelope, folder or note: never above the photo's own scans
    return 3


def _what_the_scan_is(parsed) -> str:
    """A plain description of a scan that should not be the main image."""
    if parsed.part_kind == 'attached':
        return f"the photo's {parsed.attached.replace('-', ' ')}"
    if parsed.part_kind == 'back':
        return 'the back of the photo'
    if parsed.part_kind == 'negative':
        return 'the negative'
    if parsed.part_kind == 'page':
        return f'page {parsed.page_num}'
    if parsed.variant_id:
        return f'print {parsed.variant_id.upper()} (a second copy)'
    if parsed.is_crop:
        return 'a cropped copy'
    if parsed.is_restored:
        return 'a restored copy'
    if parsed.part_kind == 'bw':
        return 'a black-and-white copy'
    return 'another scan of the photo'


def _check_wrong_main_image(archive_root: Path, lines: list[str], checks: list[dict],
                            records: list[tuple[Path, dict]] | None = None) -> int:
    """#200: a source record that names a photo's back (or a copy) as its
    main image, when the front scan is listed right beside it.

    While the filename bug was live, `fha process` read the plain front scan
    `Smith-Farm-01400.tif` as photo `Smith` with a made-up role, so a
    front/back pair processed as ONE source got a record with `is_primary:
    true` and `role: primary` on the back. The parser is fixed and the photo
    catalog now picks the front, but the record on disk still says the back -
    and so does everything that reads the record. This check finds those
    records; `fha source set-primary` is the fix it names, one record at a
    time, on the human's say-so.

    Filename comparison only, like the #113 back-scan check above: photos
    are never renamed, so the names in `files:` still say what each scan is,
    and no exiftool call is needed. For each record, the photos-root entries
    are grouped by (folder, `_lib.grouping_stem`) - the key `fha process`
    groups variation siblings by. In a group of two or more holding the one
    entry marked `is_primary: true`, the filename rule's own pick
    (`_lib.select_variation_primary`) is compared with the marked one.

    The false-positive guard: a record is reported only when the marked file
    ranks WORSE by that rule than the rule's pick (`_main_image_rank`). Two
    plain scans, or two fronts, are an even choice the human may have made by
    hand, so naming the other one is not a mistake and is not reported. The
    bug-era shape - a back, or another suffixed scan, chosen over a plain
    front - always ranks worse, so it is always reported.

    Read-only: doctor never edits a record. The next step is a complete
    command, spelled with the launcher and the archive's --root like every
    other doctor next step.
    """
    sources_dir = archive_root / 'sources'
    if not sources_dir.is_dir():
        return EXIT_CLEAN

    def _is_true(value) -> bool:
        # The same spellings `fha source set-primary` accepts; read_record
        # hands a YAML boolean back as the string 'true'.
        return value is True or str(value).strip().lower() in ('true', 'yes', '1')

    def _parsed(alias: str):
        return parse_media_filename(PurePosixPath(alias).stem)

    findings: list[str] = []
    commands: list[str] = []
    # Plain `fha lint` only reports; `--fix-ids` is what gives a record its
    # ID (#210 audit). Also the next step when that is the only finding.
    lint_fix = f'{_LAUNCHER} lint --fix-ids --root "{archive_root}"'
    needs_id = 0
    for record_path, rec in _source_records(archive_root) if records is None else records:
        if rec.get('undecodable') or rec.get('parse_errors'):
            continue                # unreadable/malformed - lint's job, not this check's
        entries = (rec.get('meta') or {}).get('files')
        if not isinstance(entries, list) or len(entries) < 2:
            continue

        aliases: list[str] = []
        marked: set[str] = set()
        # Every listed file's name, documents-root entries included:
        # `fha source set-primary --file NAME` matches against all of them,
        # so a bare name is only safe to suggest when no entry of any root
        # shares it (#210 review).
        all_names: list[str] = []
        for item in entries:
            if not isinstance(item, dict) or not item.get('file'):
                continue
            all_names.append(PurePosixPath(str(item['file']).replace('\\', '/')).name.casefold())
            alias = str(item['file']).replace('\\', '/')
            if alias.split('/', 1)[0].lower() != 'photos':
                continue            # a documents-root entry: renamed on import, no sibling grammar
            if PurePosixPath(alias).suffix.lower() not in PHOTO_EXTENSIONS:
                continue            # a metadata companion (.xmp, .txt): never a main image (#210 review)
            aliases.append(alias)
            if _is_true(item.get('is_primary')):
                marked.add(alias)

        groups: dict[tuple[str, str], list[str]] = {}
        for alias in aliases:
            p = PurePosixPath(alias)
            key = (p.parent.as_posix(), grouping_stem(parse_media_filename(p.stem)))
            groups.setdefault(key, []).append(alias)

        for members in groups.values():
            in_group = [a for a in members if a in marked]
            if len(members) < 2 or len(in_group) != 1:
                continue            # nothing to compare, or not this group's main image
            chosen = in_group[0]
            best =select_variation_primary(members, _parsed)
            if best == chosen or _main_image_rank(_parsed(chosen)) <= _main_image_rank(_parsed(best)):
                continue

            chosen_name = PurePosixPath(chosen).name
            best_name = PurePosixPath(best).name
            # The bare filename when it is unique on the record (easier to read
            # and type); the full path when another listed file shares it.
            file_arg = best_name if all_names.count(best_name.casefold()) == 1 else best
            parsed_id = parse_filename(record_path)
            sid = parsed_id.get('id_str') if parsed_id and parsed_id.get('id_type') == 'S' else None
            meta_id = str((rec.get('meta') or {}).get('id') or '').strip()
            if sid is None and is_valid_id(meta_id) and id_type_of(meta_id) == 'S':
                # The record HAS an ID; only its file name lost it (renamed by
                # hand). `--fix-ids` mints IDs for records without one, so it
                # would leave this file alone and doctor would repeat itself
                # (#210 audit). The fix is the rename.
                findings.append(
                    f'main image: {record_path.name} names {_what_the_scan_is(_parsed(chosen))} '
                    f'({chosen_name}) as its main image, but the front scan {best_name} '
                    "is listed beside it  next: this record's file name has lost its "
                    f'source ID (the record itself says {fmt_id_display(meta_id)}), so the '
                    'fix cannot find it yet. Rename the file so its name ends in '
                    f'_{fmt_id_display(meta_id)}.md, then run doctor again for the fix.')
                continue
            if sid is None:
                needs_id += 1
                findings.append(
                    f'main image: {record_path.name} names {_what_the_scan_is(_parsed(chosen))} '
                    f'({chosen_name}) as its main image, but the front scan {best_name} '
                    'is listed beside it  next: this record\'s filename carries no '
                    f'source ID yet, so run `{lint_fix}` (add --dry-run first to '
                    'preview; it gives the record one), then run doctor again for the fix.')
                continue
            command = (f'{_LAUNCHER} source set-primary {fmt_id_display(sid)} '
                       f'--file {shell_quote(file_arg)} --root "{archive_root}"')
            commands.append(command)
            findings.append(
                f'main image: {record_path.name} names {_what_the_scan_is(_parsed(chosen))} '
                f'({chosen_name}) as its main image, but the front scan {best_name} '
                'is listed beside it - an older `fha process` mixed the two up '
                f'(#200)  next: make the front the main image - `{command}` (add '
                '--dry-run first to preview; no photo is renamed, only the record\'s '
                'file list changes). If you chose this scan on purpose, leave it.')

    if not findings:
        return EXIT_CLEAN
    lines.extend(findings)
    checks.append({
        'id': 'wrong_main_image', 'status': 'warn',
        'detail': f'{len(findings)} source(s) name a back or copy as the main image '
                  'while the front scan is listed beside it',
        'next_step': (commands[0] if len(commands) == 1 and not needs_id else
                      lint_fix if needs_id and not commands else
                      f'{_LAUNCHER} source set-primary <S-id> --file <front scan> '
                      f'--root "{archive_root}" - one per record; see the report'),
    })
    return EXIT_WARNINGS


# ── Photos filed with the documents ───────────────────────────────────────────

_ONCE_TAKEN_FOR_DOCUMENTS = JPEG_ALIAS_SUFFIXES | {'.webp'}


def _check_photos_filed_as_documents(archive_root: Path, fha_config: dict, lines: list[str],
                                     checks: list[dict],
                                     records: list[tuple[Path, dict]] | None = None) -> int:
    """A photo saved from a website that sits in the documents folder.

    `fha process` once took a `.webp`, `.jfif` or `.jpe` for a document, so a
    photo in one of those kinds is missing from the photo library and from
    every photo search. Listed only where the record itself is typed `photo`:
    a census page saved as `.webp` belongs with the documents. The step it
    names is the `fha process refile` preview, one file at a time; doctor
    moves nothing. A `.jfif` that is not a JPEG inside is left alone.
    """
    findings: list[str] = []
    commands: list[str] = []
    for record_path, rec in _source_records(archive_root) if records is None else records:
        meta = rec.get('meta') or {}
        if (rec.get('undecodable') or rec.get('parse_errors') or not isinstance(meta.get('files'), list)
                or str(meta.get('source_type') or '').strip().lower() != 'photo'):
            continue
        parsed_id = parse_filename(record_path)
        sid = parsed_id.get('id_str') if parsed_id and parsed_id.get('id_type') == 'S' else None
        if sid is None:
            continue                # refile finds a record by the id in its name; lint reports this one
        entries = [e for e in meta['files'] if isinstance(e, dict) and e.get('file')]
        for entry in entries:
            alias = str(entry['file']).replace('\\', '/')
            suffix = PurePosixPath(alias).suffix.lower()
            if alias.split('/', 1)[0].lower() != 'documents' or suffix not in _ONCE_TAKEN_FOR_DOCUMENTS:
                continue
            path = resolve_path(alias, fha_config, archive_root)
            if not path.is_file() or (suffix != '.webp' and jpeg_filing_name(path) == path.name):
                continue
            which = f' --file {shell_quote(path.name)}' if len(entries) > 1 else ''
            command = (f'{_LAUNCHER} process refile {fmt_id_display(sid)} --to photos{which} '
                       f'--root "{archive_root}" --dry-run')
            commands.append(command)
            findings.append(
                f'photo with the documents: {path.name}, of {record_path.name}, is a photo filed in '
                f'your documents folder, so photo searches miss it  next: see the move with `{command}`, '
                'then run it again without --dry-run. If you keep it there on purpose, leave it.')
    if not findings:
        return EXIT_CLEAN
    lines.extend(findings)
    checks.append({
        'id': 'photos_filed_as_documents', 'status': 'warn',
        'detail': f'{len(findings)} photo(s) saved as .webp or .jfif are filed with the documents '
                  'instead of the photo library',
        'next_step': (commands[0] if len(commands) == 1 else
                      f'{_LAUNCHER} process refile <s-id> --to photos --root "{archive_root}" --dry-run '
                      '- one per photo; see the report'),
    })
    return EXIT_WARNINGS


# ── Unresolved companion-owner check (#193/#179 followup, round 4, finding 4) ──

def _check_unresolved_companion_owners(archive_root: Path, lines: list[str],
                                        checks: list[dict]) -> int:
    """A mid-graduation research companion (SPEC §16: named before its id was
    minted, `{surname}__{given}_research.md`, no trailing `_P-…`) whose own
    frontmatter DOES carry a syntactically valid `id:`, but that id names no
    profile record anywhere in the archive - the person it claims to belong
    to has no page for `fha doctor` (or anyone) to point at.

    `fha site`'s Open Questions build already detects exactly this state for
    itself (`site.py`'s `_origin_id_from_frontmatter_is_by_request`) and
    withholds the companion's questions with a "restore or create the
    profile" warning - but that only reaches someone who runs `fha site`.
    Doctor's own lint summary (`run_lint_silent`, the E:/W: counts above)
    does NOT substitute for it: `lint.py`'s `is_companion` test requires
    `parse_filename` to succeed on the FILENAME first
    (`parsed and parsed.get('is_companion', False)`), and an id-less
    filename never reaches that - so a file that IS a companion by its
    CONTENT still gets registered as pid's PROFILE and judged against
    `REQUIRED_PERSON_FIELDS`, reporting E010 "missing required field:
    'sex'" and the like. That is real, but it names the wrong disease: a
    human chasing E010 here goes looking for vitals to add to a profile
    that both (a) is actually a companion note and (b) is not even the
    person's real record, while the genuinely different problem - no
    profile exists for this id, or this file's filename itself needs a
    real id - goes unmentioned. This check names that problem directly, so
    a human who runs `fha doctor` first (never `fha site`) is not left
    chasing lint's misreading.

    Detection mirrors `site.py`'s own check rather than reaching into
    lint.py's registry (tools never import tools, TOOLING §15 - and
    lint's own classification is precisely the thing this state falls
    through, so borrowing it would just re-import the bug). A candidate is
    a `people/**/*.md` file whose FILENAME carries no parseable id at all
    (`parse_filename` returns None - both the ordinary id-bearing case and
    the "kind slot is really the last given name" ambiguity already
    resolve through that filename path and are not this state), whose
    frontmatter does NOT assert the SPEC §9 person-record fields
    (`carries_person_record_fields` - a real hand-authored, id-less
    PROFILE is `fha lint`'s already-mintable `idless_records` case, a
    different and already-served state, not this one), and whose stem
    ends in a SPEC §13 companion-kind suffix (`COMPANION_KINDS`) - the
    same `is_person_file_kind` fallback shape `site.py` reads for a
    mid-graduation companion. Among those, only a SYNTACTICALLY VALID
    `id:` (`is_valid_id` + `id_type_of`, not a bare prefix guess - see
    `site.py` round 4 finding 2 for why a prefix guess is wrong here too)
    is this check's business: an id-less or malformed `id:` is a distinct,
    already-named problem (`fha lint`'s E002, or its auto-mintable
    `idless_records` listing). `find_person_record_path` is the same
    profile-only, companion-excluding, index-independent scan `fha claim`/
    `fha person set-living`/`fha confirm merge` already trust to answer
    "does this id name a real record" - reused here rather than a fresh
    SQL lookup, since a stale or absent index must never mask this state
    (the archive's own files are the truth doctor is built to check).
    """
    people_dir = archive_root / 'people'
    if not people_dir.is_dir():
        return EXIT_CLEAN
    unresolved: list[tuple[Path, str]] = []
    for path in sorted(people_dir.rglob('*.md')):
        if parse_filename(path) is not None:
            continue   # filename already carries a parseable id - not this state
        stem = path.stem
        if not any(stem.endswith(f'_{kind}') for kind in COMPANION_KINDS):
            continue   # not shaped like a companion at all
        try:
            rec = read_record(path)
        except Exception:
            continue   # unreadable/undecodable - other checks above already surface this
        if rec.get('parse_errors'):
            continue   # malformed frontmatter - `fha lint` already surfaces this, distinctly
        meta = rec['meta']
        if carries_person_record_fields(meta):
            continue   # a real hand-authored profile with no filename id yet - a different state
        pid = normalize_id(str(meta.get('id') or ''))
        if not (is_valid_id(pid) and id_type_of(pid) == 'P'):
            continue   # no id, or a malformed one - fha lint (E002) already names this
        if find_person_record_path(archive_root, pid) is not None:
            continue   # resolves to a real profile - nothing wrong here
        unresolved.append((path, pid))

    if not unresolved:
        return EXIT_CLEAN
    for path, pid in unresolved:
        try:
            rel = path.relative_to(archive_root).as_posix()
        except ValueError:
            rel = str(path)
        lines.append(
            f'unresolved companion owner: {rel} is a research companion for '
            f'{fmt_id_display(pid)}, but no profile record exists for that id '
            'anywhere in the archive  next: find that person\'s real, EXISTING '
            "P-id (their actual profile) and put it in this file's `id:` line, "
            'renaming the file to match SPEC §13 - `fha lint` alone reports '
            'this file as a profile missing required fields, which is not the '
            'real problem here'
        )
    checks.append({
        'id': 'unresolved_companion_owners', 'status': 'warn',
        'detail': f'{len(unresolved)} research companion(s) whose frontmatter '
                 'id resolves to no profile',
        'next_step': "find the owner's real P-id, put it on the companion "
                     'file, and rename it to match SPEC §13',
    })
    return EXIT_WARNINGS


# ── What was cut off part way (fha undo, TOOLING §3h) ─────────────────────────

def _check_cut_off(archive_root: Path, lines: list[str], checks: list[dict]) -> int:
    """After a power cut or a closed window, say what was left half done: an
    undo, a filing, or the last command. `fha undo` settles them all. Guarded
    like the lint import below: a broken undo.py must not take the whole
    report with it."""
    worst = EXIT_CLEAN
    try:
        from undo import cut_off_now
        found = [cut for cut in cut_off_now(archive_root, typed_root=archive_root) if 'text' in cut]
    except Exception as exc:
        lines.append(f'undo: {_WARN} check skipped ({exc})  '
                     f'next: run `{_LAUNCHER} undo --list --root "{archive_root}"`')
        checks.append({'id': 'undo', 'status': 'warn', 'detail': f'check skipped: {exc}',
                       'next_step': 'fha undo --list'})
        return EXIT_WARNINGS
    for cut in found:
        bad = cut['level'] == 'error'
        lines.append(f'undo: {_BAD if bad else _WARN} {cut["text"]}  next: run `{cut["command"]}` {cut["how"]}')
        checks.append({'id': 'undo_cut_off' if bad else 'command_cut_off', 'status': cut['level'],
                       'detail': cut['text'], 'next_step': cut['command']})
        worst = max(worst, EXIT_ERRORS if bad else EXIT_WARNINGS)
    return worst


# ── Tools-version check (fha install / fha update-tools, TOOLING §13c) ───────────

def _check_tools_version(archive_root: Path, lines: list[str], checks: list[dict]) -> int:
    """Report the vendored-tools version stamp and any pending update backups.

    `fha install` writes `.plaintext-version` (the manifest version + per-file
    checksums received); `fha update-tools` moves anything it can't safely
    overwrite into `.plaintext-backup/{date}/`. Both are plain artifacts this
    check reads directly rather than importing scaffold.py (tools never import
    tools). The three states a human could otherwise be stuck on:
      - absent stamp   → informational (a hand-assembled archive is fine)
      - unreadable stamp → warning, with the exact recovery command
      - pending backups  → reminder to reconcile + prune (informational)

    Per the structured-result contract the report text accumulates in `lines`
    (rendered later by `_cmd_doctor`) and the structured status lands in `checks`;
    returns the worst exit contribution (EXIT_CLEAN or EXIT_WARNINGS).
    """
    worst = EXIT_CLEAN
    stamp_path = archive_root / '.plaintext-version'
    if not stamp_path.is_file():
        # `fha install` REFUSES an unstamped archive that still holds a flat
        # tools/fha.py, because installing beside it would leave those files
        # in place but unused. Advising it anyway would send the owner to a
        # command guaranteed to refuse - so say what actually works instead.
        legacy_tools = (archive_root / 'tools' / 'fha.py').is_file()
        vendored = (archive_root / VENDOR_DIR / 'tools').is_dir()
        if legacy_tools and not vendored:
            lines.append(
                'tools version: not stamped, and tools/ sits at the archive root '
                '(the tools now live under .fha/)  '
                'next: move or delete the old tools/ folder, copying across any '
                'edits you made to it, then run `fha install` - it refuses while '
                'both could be present'
            )
            checks.append({'id': 'tools_version', 'status': 'info',
                           'detail': 'not stamped; legacy flat tools/',
                           'next_step': 'reconcile tools/ by hand, then install'})
        else:
            lines.append(
                'tools version: not stamped (no .plaintext-version)  '
                'next: no action needed if you copied the tools by hand; '
                'or run `fha install` from a tools clone to stamp it'
            )
            checks.append({'id': 'tools_version', 'status': 'info',
                           'detail': 'not stamped', 'next_step': None})
    else:
        try:
            stamp = json.loads(stamp_path.read_text(encoding='utf-8'))
            if not isinstance(stamp, dict):
                raise ValueError(f'expected a JSON object, got {type(stamp).__name__}')
            ver = stamp.get('manifest_version', '?')
            spec = stamp.get('spec_version', '?')
            installed = stamp.get('installed', '?')
            lines.append(
                f'tools version: {_OK} manifest {ver}, spec {spec} '
                f'(installed {installed})  next: `fha update-tools --repo PATH` '
                f'to pull improvements'
            )
            checks.append({'id': 'tools_version', 'status': 'ok',
                           'detail': f'manifest {ver}, spec {spec}',
                           'next_step': 'fha update-tools --repo PATH'})
        except (ValueError, OSError) as exc:
            lines.append(
                f'tools version: {_WARN} .plaintext-version is unreadable ({exc})  '
                f'next: delete {stamp_path} and run '
                f'`fha update-tools --repo PATH` to rewrite it (your tool files '
                f'are not affected)'
            )
            checks.append({'id': 'tools_version', 'status': 'warn',
                           'detail': f'unreadable ({exc})',
                           'next_step': f'delete {stamp_path} and run fha update-tools'})
            worst = max(worst, EXIT_WARNINGS)

    backup_dir = archive_root / '.plaintext-backup'
    if backup_dir.is_dir():
        pending = sum(1 for p in backup_dir.rglob('*') if p.is_file())
        if pending:
            lines.append(
                f'update backups: {pending} file(s) saved under {backup_dir}  '
                f'next: compare them to the current tools, fold in any edits you '
                f'want to keep, then delete the backup folder'
            )
            checks.append({'id': 'update_backups', 'status': 'info',
                           'detail': f'{pending} pending', 'next_step': None})
    return worst


# ── Backup recency (fha backup stamp, TOOLING §13e) ─────────────────────────────

def _check_backup_stamp(archive_root: Path, lines: list[str], checks: list[dict],
                        backup_cmd: str) -> None:
    """Report the last `fha backup` run from `.cache/last_backup.json`.

    The stamp is a per-copy, per-machine fact (the TOOLING §13d rationale that
    keeps WORKING_COPY out of fha.yaml), written by `fha backup` after a
    verified zip and read here as a plain artifact (tools never import tools).
    Three states, all deliberately info-level with a CLEAN exit contribution -
    a reminder that turns every fresh archive's doctor red trains people to
    ignore red (the same alarm-blindness reasoning as the detectors' exit-0
    posture, TOOLING §14a):
      - stamp present  → the real date, age, zip path, and whether assets rode
        along (a timezone-aware date - a hand-edit or a foreign tool's stamp -
        is converted to local time rather than crashing the arithmetic)
      - stamp absent   → an honest "no backup recorded" naming the command
      - stamp unreadable → treated as absent (the cache is disposable; the next
        backup rewrites it) with the cause shown; any parse or date-arithmetic
        failure lands here, never as an uncaught exception
      - stamp says `complete: false` → the date, plus the plain fact that the
        zip is missing folders `fha backup` could not read at the time (only
        an --allow-incomplete run can write such a stamp). Still info-level:
        the human asked for that zip, and telling him what he has is the job -
        an older stamp without the key was complete and is read that way.
    A restored archive has no `.cache/`, so it lands on "no backup recorded"
    and prompts a fresh one - correct for a copy that just survived a disaster.
    """
    stamp_path = archive_root / '.cache' / 'last_backup.json'
    if not stamp_path.is_file():
        lines.append(
            f'last backup: none recorded  next: run `{backup_cmd}` - it writes a '
            f'dated zip beside your archive (restore = unzip)'
        )
        checks.append({'id': 'backup', 'status': 'info',
                       'detail': 'no backup recorded', 'next_step': backup_cmd})
        return
    try:
        stamp = json.loads(stamp_path.read_text(encoding='utf-8'))
        if not isinstance(stamp, dict):
            raise ValueError(f'expected a JSON object, got {type(stamp).__name__}')
        when = datetime.datetime.fromisoformat(str(stamp['date']))
        if when.tzinfo is not None:
            # fha backup writes naive local times, but a hand-edited or
            # foreign stamp may carry a timezone. Convert to local naive so
            # the age subtraction never mixes aware and naive datetimes
            # (that mix raises TypeError, and an uncaught one would kill
            # the whole doctor run over a disposable cache file).
            when = when.astimezone().replace(tzinfo=None)
        age_days = (datetime.datetime.now() - when).days
    except (KeyError, ValueError, OSError, TypeError, OverflowError) as exc:
        lines.append(
            f'last backup: the note at {stamp_path} is unreadable ({exc}) - '
            f'treating it as none recorded  next: run `{backup_cmd}` to write a '
            f'fresh backup (and a fresh note)'
        )
        checks.append({'id': 'backup', 'status': 'info',
                       'detail': f'stamp unreadable ({exc})', 'next_step': backup_cmd})
        return
    if age_days <= 0:
        age = 'today'
    elif age_days == 1:
        age = '1 day ago'
    else:
        age = f'{age_days} days ago'
    scope = ('assets included' if stamp.get('assets_included')
             else 'records only - photos and documents not included')
    zip_name = stamp.get('zip', '?')
    detail = f'{when.date().isoformat()} ({age}) -> {zip_name} ({scope})'
    # `fha backup` refuses to write a zip it could not fill, so the only way
    # `complete: false` reaches this stamp is the human's own
    # --allow-incomplete. He is owed the reminder anyway: this is the line he
    # reads to decide whether he is covered, and "last backup: 3 days ago" over
    # a zip missing half the photos is the same false comfort one layer out.
    # An older stamp (written before the key existed) has no opinion and is
    # treated as complete, which is what it was.
    if stamp.get('complete') is False:
        missing = stamp.get('unreadable_dirs') or []
        named = f' ({", ".join(str(m) for m in missing[:3])})' if missing else ''
        lines.append(
            f'last backup: {detail}  INCOMPLETE - folder(s) could not be read '
            f'when it was made{named}, so they are not in that zip  next: run '
            f'`{backup_cmd}` once they can be read again for a complete one')
        # Info-level like the other three states (this check never moves the
        # exit code - see the docstring): the human chose this backup
        # knowingly, and the line says so in words where he will read it.
        checks.append({'id': 'backup', 'status': 'info',
                       'detail': f'{detail} - incomplete',
                       'next_step': backup_cmd})
        return
    lines.append(f'last backup: {detail}  next: run `{backup_cmd}` any time for a fresh one')
    checks.append({'id': 'backup', 'status': 'ok', 'detail': detail,
                   'next_step': backup_cmd})


def _suggest_originals_backup_folder(archive_root: Path, fha_config: dict) -> Path | None:
    """A folder `originals_backup:` could name that the guard would accept.

    Tried in order: beside the archive (`<archive>-originals`), then beside
    the photos root (`<photos>-originals`). Each is checked by the real rule
    (`OriginalBackup`'s own outside-the-archive-and-every-root test), never a
    copy of it, so the suggestion is never one the next write would refuse.
    None when neither passes - the line then asks for any folder outside.
    """
    archive = Path(archive_root).resolve()
    photos = resolve_path('photos', fha_config, archive_root).resolve()
    for candidate in (archive.parent / f'{archive.name}-originals',
                      photos.parent / f'{photos.name}-originals'):
        probe = OriginalBackup(archive_root, {**fha_config, 'originals_backup': str(candidate)})
        if probe.refusal is None:
            return candidate
    return None


def _first_file_in_path(dest: Path) -> Path | None:
    """The first existing path component of `dest` that is a file, or None.

    Walks up from `dest` to the nearest thing that exists; only that one is
    looked at (everything above an existing folder is a folder). One `stat`
    or two, never a walk of the tree.
    """
    probe = Path(dest)
    while not probe.exists():
        if probe.parent == probe:
            return None
        probe = probe.parent
    return None if probe.is_dir() else probe


def _check_browser_extensions(archive_root: Path, fha_config: dict, lines: list[str],
                              checks: list[dict]) -> int:
    """Report the `browser_extensions:` folder (TOOLING §13c), when one is set.

    `fha update-tools` refuses a folder it cannot use (inside the archive's
    record folders or the photos/documents/inbox roots, the archive itself, a
    drive that is not connected) and reads an add-on's own folder as its
    parent - each with a plain message. Doctor reports the same reading
    (`_lib.browser_ext_doctor_check`, one source of truth) so the owner can
    find and fix it without running an update. Nothing is shown when the
    setting is absent or `none`: the add-ons are optional.

    Returns the exit-code contribution.
    """
    found = browser_ext_doctor_check(archive_root, fha_config)
    if found is None:
        return EXIT_CLEAN
    status, detail, next_step = found
    if status == 'ok':
        lines.append(f'browser add-ons: {_OK} {detail}  next: no action needed')
        checks.append({'id': 'browser_extensions', 'status': 'ok', 'detail': detail,
                       'next_step': None})
        return EXIT_CLEAN
    lines.append(f'browser add-ons: {_WARN} {detail}  next: {next_step}')
    checks.append({'id': 'browser_extensions', 'status': 'warn', 'detail': detail,
                   'next_step': next_step})
    return EXIT_WARNINGS


def _check_originals_backup(archive_root: Path, fha_config: dict, lines: list[str],
                            checks: list[dict]) -> int:
    """Report whether `originals_backup:` (TOOLING §13f) is set up (#252 item 5).

    fha writes keywords into original photos and scans; without this setting
    there is no pristine copy of any of them, and the only notice was a
    once-per-run warning that is easy to miss - 275 originals were written to
    on a real archive before anyone noticed. So doctor says it plainly:

      - set and usable   -> ok, naming the folder;
      - set but unusable (malformed, or inside the archive or an asset root)
                         -> warn with the guard's own sentence, because every
                            keyword write will be REFUSED until it is fixed;
      - unset            -> info with a ready-to-paste line naming a folder
                            the guard accepts. Info, not a warning, like the
                            "no backup recorded" line: safety copies are opt-in,
                            and a reminder that turns every fresh archive's
                            doctor amber trains people to ignore amber.

    Returns the exit-code contribution.
    """
    backup = OriginalBackup(archive_root, fha_config)
    if backup.refusal is not None:
        lines.append(
            f'safety copies: {_WARN} {backup.refusal}  next: fix originals_backup: in '
            f'{archive_root / "fha.yaml"} - until then fha refuses to write keywords '
            'into photos and scans')
        checks.append({'id': 'originals_backup', 'status': 'warn',
                       'detail': backup.refusal,
                       'next_step': 'fix originals_backup: in fha.yaml'})
        return EXIT_WARNINGS
    if backup.dest is not None and (blocker := _first_file_in_path(backup.dest)) is not None:
        # #253 review: the setting reads fine, but a FILE sits where the folder
        # (or one of the folders above it) has to be, so every copy - and
        # with it every keyword write - would be refused. A folder that does
        # not exist yet is fine: the first copy creates it.
        reason = (f'{backup.dest} is a file, not a folder' if blocker == backup.dest
                  else f'{blocker} is a file, so the folder {backup.dest} cannot be made under it')
        lines.append(
            f'safety copies: {_WARN} originals_backup: points at {backup.dest}, but {reason}  '
            f'next: point originals_backup: in {archive_root / "fha.yaml"} at a folder '
            '(or a place one can be made) - until then fha refuses to write keywords '
            'into photos and scans')
        checks.append({'id': 'originals_backup', 'status': 'warn', 'detail': reason,
                       'next_step': 'fix originals_backup: in fha.yaml'})
        return EXIT_WARNINGS
    if backup.dest is not None:
        lines.append(
            f'safety copies: {_OK} on - one pristine copy of each photo or scan is kept '
            f'in {backup.dest} before fha first writes into it  next: no action needed')
        checks.append({'id': 'originals_backup', 'status': 'ok',
                       'detail': str(backup.dest), 'next_step': None})
        return EXIT_CLEAN
    suggestion = _suggest_originals_backup_folder(archive_root, fha_config)
    example = (suggestion.as_posix() if suggestion is not None
               else 'D:/PhotoOriginals')
    lines.append(
        'safety copies: not set up - fha writes ID keywords into your photos and '
        'scans. `fha undo` can take that back for about a month, but after that no '
        'copy of a file as it was is left  next: add '
        f'this line to {archive_root / "fha.yaml"}:\n'
        f'    originals_backup: {example}\n'
        '  (any folder outside your archive and your photo and document folders '
        'works; copies are made once per file, the first time fha writes into it)')
    checks.append({'id': 'originals_backup', 'status': 'info',
                   'detail': 'not set up',
                   'next_step': f'add `originals_backup: {example}` to fha.yaml'})
    return EXIT_CLEAN


# ── Main report ───────────────────────────────────────────────────────────────

def _legacy_doctor_report_before_next_step_audit(archive_root: Path, fha_config: dict) -> int:
    """
    Run all health checks and print a structured report.

    Returns exit code: 0 (clean), 1 (warnings), 2 (errors).
    Keeps a running worst-code so every check contributes before we return.
    """
    worst = EXIT_CLEAN

    # ── 1. Archive root + fha.yaml (already verified by caller) ────────────
    print(f'archive root: {_OK} {archive_root}')
    print(f'fha.yaml:     {_OK} loaded')
    print()

    # ── 2. Mapped roots reachable ───────────────────────────────────────────
    # Fixture archives (example-archive/, tests/) may legitimately have missing
    # roots (no photos dir yet, missing-fixture assets) - same grace given to
    # E011 in lint.  Missing roots in fixture context → warning, not error.
    roots = get_roots(fha_config)
    is_fixture = is_fixture_path(archive_root)
    if roots:
        print('mapped roots:')
        for alias in roots:
            resolved = resolve_path(alias, fha_config, archive_root)
            if os.path.isdir(resolved):
                print(f'  {alias} → {resolved}  {_OK}')
            else:
                suffix = '  (fixture - expected)' if is_fixture else '  not reachable'
                print(f'  {alias} → {resolved}  {_BAD}{suffix}')
                worst = max(worst, EXIT_WARNINGS if is_fixture else EXIT_ERRORS)
        print()

    # ── 3. exiftool on PATH ─────────────────────────────────────────────────
    exiftool_path = shutil.which('exiftool')
    if exiftool_path:
        print(f'exiftool:  {_OK} {exiftool_path}')
    else:
        print(f'exiftool:  {_BAD} not found on PATH')
        worst = max(worst, EXIT_WARNINGS)

    # ── 4. Python deps (PyYAML) ─────────────────────────────────────────────
    # yaml is imported at module level; reaching here guarantees it loaded.
    print(f'python deps (PyYAML): {_OK}')
    print()

    # ── 5. Index freshness ──────────────────────────────────────────────────
    idx_status, idx_delta, _idx_unreadable = _index_freshness(archive_root)
    if idx_status == 'fresh':
        print(f'index: {_OK} fresh')
    elif idx_status == 'stale':
        print(f'index: {_WARN} stale by {idx_delta} - run fha index')
        worst = max(worst, EXIT_WARNINGS)
    else:
        print('index: not yet built - run fha index')
        worst = max(worst, EXIT_WARNINGS)

    # ── 6. Photoindex freshness ─────────────────────────────────────────────
    photo_status, photo_delta = _photoindex_freshness(archive_root, fha_config)
    if photo_status == 'fresh':
        print(f'photoindex: {_OK} fresh')
    elif photo_status == 'stale':
        print(f'photoindex: {_WARN} stale by {photo_delta} - run fha photoindex')
        worst = max(worst, EXIT_WARNINGS)
    elif photo_status == 'unreadable':
        print(f'photoindex: {_BAD} unreadable/corrupt - rebuild with fha photoindex')
        worst = max(worst, EXIT_WARNINGS)
    else:
        print('photoindex: not yet built - run fha photoindex')
        worst = max(worst, EXIT_WARNINGS)
    print()

    # ── 7. Lint summary (import-and-call, no shell-out) ─────────────────────
    e018_findings: list = []
    try:
        from lint import run_lint_silent
        with heavy_run_lock_or_busy(archive_root, 'fha doctor') as busy:
            if busy:
                raise _LintSkipped(busy)
            n_errors, n_warnings, e018_findings = run_lint_silent(archive_root, fha_config)
        symbol = _OK if n_errors == 0 else _BAD
        print(f'lint: E:{n_errors} W:{n_warnings}  {symbol}')
        if n_errors > 0:
            worst = max(worst, EXIT_ERRORS)
        elif n_warnings > 0:
            worst = max(worst, EXIT_WARNINGS)
    except _LintSkipped as skipped:
        print(f'lint: {_WARN} {_lint_skipped_text(skipped)}')
    except Exception as exc:
        print(f'lint: {_BAD} lint machinery failed: {exc}')
        worst = max(worst, EXIT_WARNINGS)
    print()

    # ── 8. Inbox aging ──────────────────────────────────────────────────────
    inbox_dir = archive_root / 'inbox'
    if inbox_dir.is_dir():
        now = datetime.datetime.now().timestamp()
        cutoff = now - 14 * 86400
        aged: list[tuple[int, str]] = []
        for item in inbox_dir.iterdir():
            try:
                mtime = item.stat().st_mtime
                if mtime < cutoff:
                    age_days = int((now - mtime) / 86400)
                    aged.append((age_days, item.name))
            except OSError:
                pass
        if aged:
            aged.sort(reverse=True)
            oldest_days, oldest_name = aged[0]
            print(f'inbox: {len(aged)} item(s) older than 14 days '
                  f'(oldest: {oldest_name}, {oldest_days} days)')
            worst = max(worst, EXIT_WARNINGS)
        else:
            print(f'inbox: {_OK} no items older than 14 days')
        print()

    # ── 9. Counts ───────────────────────────────────────────────────────────
    if idx_status == 'fresh':
        counts = _counts_from_index(archive_root)
        if counts is None:
            counts = _counts_from_scan(archive_root)
            label = 'counts (scanned - index unreadable):'
        else:
            label = 'counts (from index):'
    else:
        counts = _counts_from_scan(archive_root)
        label = 'counts (scanned - index not fresh):'

    print(label)
    print(f'  sources restricted:  {counts["restricted"]}')
    print(f'  persons living:      {counts["living"]}')
    print(f'  persons unknown:    {counts["unknown"]}')
    if counts.get('unread'):
        print(f'  (counted low: {counts["unread"]} file(s) are not saved as UTF-8 '
              'text, so nothing in them is in these numbers - re-save them as '
              'UTF-8; `fha lint` names them as W128)')
    print()

    # ── 10. E018 findings ───────────────────────────────────────────────────
    if e018_findings:
        print(f'E018 agent-instruction drift ({len(e018_findings)} finding(s)):')
        for f in e018_findings:
            try:
                rel = Path(f.path).relative_to(archive_root)
            except (ValueError, AttributeError):
                rel = f.path
            print(f'  {rel}: {f.message}')
    else:
        print('E018 findings: none')
    print()

    # ── 11. Backup reminder (always printed) ────────────────────────────────
    print('─' * 60)
    print('Backup policy must cover both the archive root and all mapped asset roots.')

    return worst


# ── CLI ───────────────────────────────────────────────────────────────────────

def run_doctor(archive_root: Path, fha_config: dict, live: bool = False) -> Result:
    """Run all health checks and return a structured `Result` (no printing).

    The lint summary comes from the last whole check when one is kept and a
    new one would take long (`last_check`); `live` checks every record now.

    Per the structured-result contract (_lib.py), this compute layer gathers two
    things and returns them in the Result for `_cmd_doctor` to render:
      - data['lines']:  the exact report text, one entry per output line (a blank
        entry is a blank line), so the human report renders byte-for-byte as
        before - the worst-code ladder and the one-next-step-per-line voice are
        unchanged.
      - data['checks']: each check as {id, status, detail, next_step}, so a
        headless consumer can read the health report as data instead of parsing
        text.
      - data['last_check']: when that check ended and whether it ran now;
        None when it could not run.
    The 0/1/2 exit-code ladder (clean / warnings / errors) becomes the Result's
    exit_code. Doctor performs no archive mutations, so `changed` stays empty.
    """
    worst = EXIT_CLEAN
    lines: list[str] = []
    checks: list[dict] = []
    root_arg = str(archive_root)
    roots = get_roots(fha_config)
    if not isinstance(roots, dict):
        # A hand-edited `roots: []` reached `.items()` and raised, so `fha
        # doctor` died with a traceback whose advice was to run `fha doctor`.
        # The diagnostic tool has to survive the thing it diagnoses.
        lines.append(
            "fha.yaml: `roots:` is not a mapping  next: it should read like\n"
            "  roots:\n    photos: photos\n    documents: documents"
        )
        checks.append({'id': 'roots_shape', 'status': 'warn',
                       'detail': f'roots is {type(roots).__name__}, not a mapping',
                       'next_step': 'fix the roots: block in fha.yaml'})
        worst = max(worst, EXIT_WARNINGS)
        roots = {}
    # A set-aside cut off part way leaves records half changed: said first,
    # since every other check reads those records.
    cut_off = unfinished_set_asides(archive_root)
    if cut_off:
        lines.append('set-aside: ' + unfinished_set_aside_text(archive_root, cut_off)
                     + f'  next: {_LAUNCHER} set-aside --resume-undo --root "{root_arg}"')
        checks.append({'id': 'set_aside_unfinished', 'status': 'error',
                       'detail': ', '.join(f.name for f in cut_off),
                       'next_step': 'fha set-aside --resume-undo'})
        worst = max(worst, EXIT_ERRORS)
    worst = max(worst, _check_cut_off(archive_root, lines, checks))
    is_fixture = is_fixture_path(archive_root)
    wc_mode = is_working_copy(archive_root)
    # Spelled with the launcher (see _LAUNCHER): every one of these is printed
    # as a copy-me next step, not as prose about a command.
    index_cmd = f'{_LAUNCHER} index --root "{root_arg}"'
    photoindex_cmd = f'{_LAUNCHER} photoindex --root "{root_arg}"'
    lint_cmd = f'{_LAUNCHER} lint --root "{root_arg}"'
    doctor_cmd = f'{_LAUNCHER} doctor --root "{root_arg}"'
    # docs/ stays at the archive root in every layout (only tools/ and design/
    # are vendored under .fha/), so this path needs no layout probe.
    troubleshooting = archive_root / 'docs' / 'TROUBLESHOOTING.md'

    # Original evidence is immutable, and git is the one thing in an archive that
    # rewrites bytes without being asked. `.gitattributes` ships with the DEFAULT
    # asset folders marked `-text`, but it cannot know where this owner pointed
    # `roots:` - and a CRLF GEDCOM or transcript under a custom root would be
    # silently normalized on checkout. Only meaningful for a git-tracked archive
    # with roots INSIDE it; an external drive is not git's business.
    ga = archive_root / '.gitattributes'
    if isinstance(roots, dict) and (archive_root / '.git').exists() and ga.is_file():
        # ASK GIT, do not reimplement it.
        #
        # Three versions of this check parsed `.gitattributes` by hand and three
        # were wrong: a substring match found the example inside a comment; a
        # bare split misread quoted patterns; and matching on pattern PRESENCE
        # ignored both attribute values and rule order, so `media/** -text`
        # followed by `*.txt text eol=lf` read as protected while git normalizes
        # `media/x.txt`. Precedence, negation, quoting and macros are git's
        # semantics, and the only thing that implements them correctly is git.
        #
        # `check-attr` answers for a PATH, and different extensions can resolve
        # differently under the same root, so probe a representative spread. The
        # question being asked is "could anything ordinary in here be rewritten?"
        unprotected = []
        for name, target in sorted(roots.items()):
            if not target:
                continue
            # Relative does not mean inside: `../FamilyPhotos` is an ordinary way
            # to keep originals beside the archive, and git cannot govern files
            # outside the repository - advising a pattern for one is advice that
            # cannot work. Resolve and test containment.
            resolved = (archive_root / target).resolve()
            try:
                inside = resolved.is_relative_to(archive_root.resolve())
            except AttributeError:                     # Python < 3.9
                inside = str(resolved).startswith(str(archive_root.resolve()) + os.sep)
            if not inside or not resolved.is_dir():
                continue
            rel = resolved.relative_to(archive_root.resolve()).as_posix()
            if not rel:
                continue
            probes = [f'{rel}/probe.{ext}' for ext in
                      ('txt', 'csv', 'md', 'ged', 'jpg')] + [f'{rel}/probe']
            try:
                out = subprocess.run(
                    ['git', 'check-attr', 'text', '--'] + probes,
                    cwd=str(archive_root), capture_output=True, text=True,
                    encoding='utf-8', errors='replace', timeout=15,
                )
            except (OSError, subprocess.SubprocessError, UnicodeDecodeError):
                break          # no usable git: this check cannot answer, so it says nothing
            if out.returncode != 0:
                break
            # "path: text: unset" is the protected answer. Anything else - set,
            # or unspecified under a `* text=auto` rule - means git may rewrite.
            exposed = [ln.rsplit(': ', 2)[0] for ln in out.stdout.splitlines()
                       if ln.strip() and not ln.endswith(': unset')]
            if exposed:
                unprotected.append((name, rel))
        if unprotected:
            worst = max(worst, EXIT_WARNINGS)
            for name, target in unprotected:
                # Quote the SUGGESTION too. Git parses the second token of a
                # rule as an attribute name, so `Family Photos/** -text` is not
                # merely ugly - it is invalid, and git says so while still
                # normalizing the file the rule was meant to protect.
                pattern = f'{target}/**'
                if any(c.isspace() for c in pattern):
                    pattern = f'"{pattern}"'
                lines.append(
                    f'originals ({name}): {target}/ is not protected in '
                    f'.gitattributes  next: add `{pattern} -text` to it so a '
                    f'checkout cannot rewrite your originals'
                )
            checks.append({
                'id': 'originals_gitattributes', 'status': 'warn',
                'detail': f'{len(unprotected)} asset root(s) unprotected',
                'next_step': 'add `<root>/** -text` to .gitattributes',
            })

    # #57: an unanchored .gitignore pattern can silently untrack sources/.
    # No `(archive_root / '.git').exists()` gate here (PR #60 review): an
    # archive kept as a records folder INSIDE a larger personal git repo -
    # a normal way to keep one - has no `.git` of its own at the archive
    # root, yet its files are still subject to a `.gitignore` higher up the
    # tree, and that is exactly where #57 bites. `git check-ignore` already
    # walks up to find the enclosing repo on its own; `_check_sources_
    # gitignore` already degrades silently (EXIT_CLEAN, no finding) whenever
    # git cannot answer - no repo anywhere above, no git binary, a timeout -
    # so a local `.git` gate here was redundant when present and wrong when
    # the archive is nested.
    if isinstance(roots, dict):
        worst = max(worst, _check_sources_gitignore(archive_root, roots, lines, checks))

    # #113: a -back/_back photo sibling sitting on disk but not in its
    # source's files: - see _check_orphaned_back_photos for the full case.
    snapshot = record_freshness_snapshot(archive_root)
    records = _source_records(archive_root, snapshot.manifest)
    worst = max(worst, _check_orphaned_back_photos(
        archive_root, fha_config, lines, checks, records))

    # #200: a record that names a photo's back as its main image while the
    # front is listed beside it - see _check_wrong_main_image.
    worst = max(worst, _check_wrong_main_image(archive_root, lines, checks, records))

    # A .webp or .jfif photo an earlier fha filed with the documents.
    worst = max(worst, _check_photos_filed_as_documents(
        archive_root, fha_config, lines, checks, records))

    # #193/#179 followup, round 4, finding 4: a mid-graduation research
    # companion whose frontmatter id: resolves to no profile anywhere - a
    # state lint's own profile/companion classification falls through (see
    # _check_unresolved_companion_owners for the full case).
    worst = max(worst, _check_unresolved_companion_owners(archive_root, lines, checks))

    if wc_mode:
        lines.append(
            '[working copy] photos and documents live on the main machine - '
            'asset features are paused here'
        )
        lines.append('')
        checks.append({'id': 'working_copy', 'status': 'info',
                       'detail': 'working-copy mode active', 'next_step': None})

    # Said once, at the top, so the reader knows why every command below starts
    # with `./` (or `.\`) and can retype it for a shell this machine is not
    # running - the same gloss docs/TROUBLESHOOTING.md gives its bare commands.
    lines.append(
        '(Every `next:` below is a command you can copy. `fha` is the launcher '
        'file in the archive folder, not a program on your PATH, so it is '
        f'written `{_LAUNCHER}` here; the Windows Command Prompt also takes a '
        'bare `fha`.)')
    lines.append('')
    lines.append(f'archive root: {_OK} {archive_root}  next: no action needed')
    lines.append(f'fha.yaml:     {_OK} {archive_root / "fha.yaml"} loaded  next: no action needed')
    lines.append('')
    checks.append({'id': 'archive_root', 'status': 'ok', 'detail': str(archive_root), 'next_step': None})
    checks.append({'id': 'fha_yaml', 'status': 'ok', 'detail': 'loaded', 'next_step': None})

    if roots:
        lines.append('mapped roots:')
        for alias in roots:
            resolved = resolve_path(alias, fha_config, archive_root)
            if os.path.isdir(resolved):
                lines.append(f'  {alias} -> {resolved}  {_OK}  next: no action needed')
                checks.append({'id': f'root:{alias}', 'status': 'ok', 'detail': str(resolved), 'next_step': None})
            elif wc_mode and alias in ('photos', 'documents'):
                lines.append(
                    f'  {alias} -> {resolved}  (not present - assumed on main machine)'
                )
                checks.append({'id': f'root:{alias}', 'status': 'info',
                               'detail': f'{resolved} absent - working-copy mode', 'next_step': None})
            elif is_fixture:
                lines.append(
                    f'  {alias} -> {resolved}  {_WARN} fixture path is missing  '
                    f'next: add fixture files or rerun `{doctor_cmd}` on a real archive'
                )
                checks.append({'id': f'root:{alias}', 'status': 'warn',
                               'detail': f'{resolved} fixture path is missing', 'next_step': doctor_cmd})
                worst = max(worst, EXIT_WARNINGS)
            else:
                lines.append(
                    f'  {alias} -> {resolved}  {_BAD} not reachable  '
                    f'next: fix roots in {archive_root / "fha.yaml"} or create that folder, '
                    f'then run `{doctor_cmd}`'
                )
                checks.append({'id': f'root:{alias}', 'status': 'error',
                               'detail': f'{resolved} not reachable', 'next_step': doctor_cmd})
                worst = max(worst, EXIT_ERRORS)
        lines.append('')

    # A root that resolves fine can still be the WRONG root: narrowing
    # `photos:` to a subfolder orphans every filed asset under the alias, and
    # until now the first sign was a wall of lint E011 pointing at
    # `fha reconcile`, which cannot help because nothing moved (#36). Outside
    # the `if roots:` block on purpose: deleting the whole roots: mapping is
    # a change too (every alias falls back to an internal folder), and lint
    # and index report it - doctor must not stay silent on the same fha.yaml.
    orphaning = roots_change_orphans(archive_root, fha_config)
    if orphaning:
        for item in orphaning:
            lines.append(
                f"{_WARN} {format_roots_orphan_warning(item, archive_root)}  "
                f'next: revert the {item["alias"]}: value in fha.yaml, or re-point '
                'the records; use photos_ignore: to exclude a subtree'
            )
            checks.append({
                'id': f'root_change:{item["alias"]}', 'status': 'warn',
                'detail': f"{item['orphaned']} filed file(s) orphaned by the change "
                          f"{item['old']!r} -> {item['new']!r}",
                'next_step': 'revert the roots: value or re-point the records',
            })
            worst = max(worst, EXIT_WARNINGS)
        lines.append('')

    exiftool_path = shutil.which('exiftool')
    if exiftool_path:
        lines.append(f'exiftool:  {_OK} {exiftool_path}  next: no action needed')
        checks.append({'id': 'exiftool', 'status': 'ok', 'detail': exiftool_path, 'next_step': None})
    else:
        lines.append(
            f'exiftool:  {_WARN} not found on PATH  next: install exiftool, '
            f'then run `{doctor_cmd}`'
        )
        checks.append({'id': 'exiftool', 'status': 'warn', 'detail': 'not found on PATH', 'next_step': doctor_cmd})
        worst = max(worst, EXIT_WARNINGS)
    worst = max(worst, _check_originals_backup(archive_root, fha_config, lines, checks))
    worst = max(worst, _check_browser_extensions(archive_root, fha_config, lines, checks))

    # ffprobe (part of ffmpeg) is `fha media probe`'s primary backend (#44) -
    # reported the same way exiftool is above, because both are external
    # binaries one archive feature depends on and neither ships with Python.
    # PyAV is that verb's fallback when ffprobe is missing (already the
    # import-recordings skill's own fallback for decoding, `transcribe_audio.py`
    # `prepare_audio`), so its absence alone is informational like Pillow/pypdf
    # below - only when BOTH are missing does `fha media probe` actually stop.
    ffprobe_path = shutil.which('ffprobe')
    if ffprobe_path:
        lines.append(f'ffprobe:   {_OK} {ffprobe_path}  next: no action needed')
        checks.append({'id': 'ffprobe', 'status': 'ok', 'detail': ffprobe_path, 'next_step': None})
    else:
        lines.append(
            f'ffprobe:   {_WARN} not found on PATH (fha media probe)  '
            f'next: install ffmpeg, then run `{doctor_cmd}`'
        )
        checks.append({'id': 'ffprobe', 'status': 'warn', 'detail': 'not found on PATH',
                       'next_step': doctor_cmd})
        worst = max(worst, EXIT_WARNINGS)
    # So he knows why a family recording does not play on the shared site or
    # go in a packet: both share only a tag-stripped copy that ffmpeg makes
    # (TOOLING §12 Recordings). Optional like Pillow, so its absence is information.
    ffmpeg_path = shutil.which('ffmpeg')
    if ffmpeg_path:
        lines.append(f'ffmpeg (recordings on the site and in packets): {_OK} {ffmpeg_path}  next: no action needed')
        checks.append({'id': 'ffmpeg', 'status': 'ok', 'detail': ffmpeg_path, 'next_step': None})
    else:
        lines.append(
            'ffmpeg (recordings on the site and in packets): not found on PATH (optional)  '
            'next: install ffmpeg to share family recordings on the site and in packets'
        )
        checks.append({'id': 'ffmpeg', 'status': 'info', 'detail': 'not found on PATH (optional)',
                       'next_step': 'install ffmpeg'})

    lines.append(f'python deps (PyYAML): {_OK}  next: no action needed')
    checks.append({'id': 'pyyaml', 'status': 'ok', 'detail': 'installed', 'next_step': None})

    # Publication deps (fha site). Jinja2 is required for `fha site`, like
    # exiftool is for photos - its absence is a warning, not a hard error,
    # because the rest of the suite runs without it. Pillow is purely optional
    # (standalone-site image derivatives) so its absence is informational only.
    import importlib.util as _ilu
    if _ilu.find_spec('jinja2') is not None:
        lines.append(f'jinja2 (fha site): {_OK}  next: no action needed')
        checks.append({'id': 'jinja2', 'status': 'ok', 'detail': 'installed', 'next_step': None})
    else:
        lines.append(
            f'jinja2 (fha site): {_WARN} not installed  '
            f'next: `{pip_command("jinja2")}` to build the family website'
        )
        checks.append({'id': 'jinja2', 'status': 'warn', 'detail': 'not installed',
                       'next_step': pip_command('jinja2')})
        worst = max(worst, EXIT_WARNINGS)
    if _ilu.find_spec('PIL') is not None:
        lines.append(f'pillow (fha site images): {_OK}  next: no action needed')
        checks.append({'id': 'pillow', 'status': 'ok', 'detail': 'installed', 'next_step': None})
    else:
        lines.append(
            'pillow (fha site images): not installed (optional)  '
            f'next: `{pip_command("pillow")}` for photos in the standalone site'
        )
        checks.append({'id': 'pillow', 'status': 'info', 'detail': 'not installed (optional)',
                       'next_step': pip_command('pillow')})
    # Without pypdfium2 a record kept as a PDF is a plain link in his own
    # preview and nothing on the family site, so its absence is worth knowing
    # and never a warning.
    if _ilu.find_spec('pypdfium2') is not None:
        lines.append(f'pypdfium2 (first pages of PDFs on the site): {_OK}  next: no action needed')
        checks.append({'id': 'pypdfium2', 'status': 'ok', 'detail': 'installed', 'next_step': None})
    else:
        lines.append(
            'pypdfium2 (first pages of PDFs on the site): not installed (optional)  '
            f'next: `{pip_command("pypdfium2")}`, then `fha site pictures`, to see a PDF\'s first '
            'page on its record\'s page'
        )
        checks.append({'id': 'pypdfium2', 'status': 'info', 'detail': 'not installed (optional)',
                       'next_step': pip_command('pypdfium2')})
    # pypdf mirrors Pillow's posture: purely optional (`fha source extract`
    # PDF text layers, TOOLING §3d) - absence is informational, never a warning.
    # A pypdf at or past PYPDF_FIRST_BAD splits words in his PDF text apart,
    # so searches miss pages: that one IS a warning, with the capped command.
    pypdf_cmd = pip_command(PYPDF_REQUIREMENT)
    if _ilu.find_spec('pypdf') is not None:
        pypdf_version = _installed_version('pypdf')
        if pypdf_version is not None and pypdf_version >= PYPDF_FIRST_BAD:
            shown = '.'.join(str(n) for n in pypdf_version)
            lines.append(
                f'pypdf (fha source extract): {_WARN} version {shown} gives PDF text with '
                'words split apart, so searches miss pages  '
                f'next: `{pypdf_cmd}`'
            )
            checks.append({'id': 'pypdf', 'status': 'warn',
                           'detail': f'version {shown} splits words apart',
                           'next_step': pypdf_cmd})
            worst = max(worst, EXIT_WARNINGS)
        else:
            lines.append(f'pypdf (fha source extract): {_OK}  next: no action needed')
            checks.append({'id': 'pypdf', 'status': 'ok', 'detail': 'installed', 'next_step': None})
    else:
        lines.append(
            'pypdf (fha source extract): not installed (optional)  '
            f'next: `{pypdf_cmd}` to dump PDF text layers'
        )
        checks.append({'id': 'pypdf', 'status': 'info', 'detail': 'not installed (optional)',
                       'next_step': pypdf_cmd})
    # pdftotext (poppler) is `fha source extract`'s optional third reader for
    # a page whose words run together (#281) - an external binary like
    # ffprobe, but optional like pypdf: absence is informational only.
    pdftotext_path = shutil.which('pdftotext')
    if pdftotext_path:
        lines.append(f'pdftotext (fha source extract): {_OK} {pdftotext_path}  '
                     'next: no action needed')
        checks.append({'id': 'pdftotext', 'status': 'ok', 'detail': pdftotext_path,
                       'next_step': None})
    else:
        lines.append(
            'pdftotext (fha source extract): not found on PATH (optional)  '
            'next: install poppler (it includes pdftotext) to give '
            '`fha source extract` one more reader for pages whose words run together'
        )
        checks.append({'id': 'pdftotext', 'status': 'info', 'detail': 'not found on PATH (optional)',
                       'next_step': 'install poppler'})
    # PyAV mirrors Pillow/pypdf's posture: purely optional, since ffprobe
    # (checked above) is `fha media probe`'s primary backend and PyAV is only
    # the fallback - absence is informational, never a warning, on its own.
    if _ilu.find_spec('av') is not None:
        lines.append(f'PyAV (fha media probe fallback): {_OK}  next: no action needed')
        checks.append({'id': 'pyav', 'status': 'ok', 'detail': 'installed', 'next_step': None})
    else:
        lines.append(
            'PyAV (fha media probe fallback): not installed (optional - only used when '
            f'ffprobe is missing)  next: `{pip_command("av")}` if you also do not have ffmpeg'
        )
        checks.append({'id': 'pyav', 'status': 'info', 'detail': 'not installed (optional)',
                       'next_step': pip_command('av')})
    lines.append('')

    # `unreadable_dirs` rides along on `_index_freshness`'s own walk (audit
    # finding: this used to call `_unreadable_record_dirs`, a second,
    # independent walk of the exact same sources/people/notes trees, purely
    # to recover which folder would not list - `_index_freshness` already
    # had that answer from computing the watermark and was discarding it).
    # A record folder that will not list holds the index at 'stale' forever
    # (`_lib.newest_record_mtime` reports 'now' rather than a watermark it
    # cannot stand behind), so "run fha index" alone would be an instruction
    # to loop; when the index reads fresh, that same rule guarantees every
    # record folder opened, so `unreadable_dirs` is always `[]` there.
    idx_status, idx_delta, unreadable_dirs = _index_freshness(archive_root, snapshot)
    idx_path = archive_root / '.cache' / 'index.sqlite'
    unreadable_cause = ''
    if unreadable_dirs:
        listed = ', '.join(unreadable_dirs[:5])
        if len(unreadable_dirs) > 5:
            listed += f' and {len(unreadable_dirs) - 5} more'
        unreadable_cause = (
            f' - and it will stay that way: {len(unreadable_dirs)} folder(s) '
            f'could not be opened ({listed}), so nothing filed in them can be '
            f'indexed, searched, or exported. This is usually a folder whose '
            f'permissions changed, or a drive or network share that is not '
            f'connected'
        )
    if idx_status == 'fresh':
        lines.append(f'index: {_OK} fresh at {idx_path}  next: no action needed')
        checks.append({'id': 'index', 'status': 'ok', 'detail': 'fresh', 'next_step': None})
    elif idx_status == 'stale':
        if unreadable_dirs:
            lines.append(
                f'index: {_WARN} stale by {idx_delta} at {idx_path}'
                f'{unreadable_cause}  next: reconnect it (or restore your '
                f'access to the folder), then run `{index_cmd}`')
            checks.append({'id': 'index', 'status': 'warn',
                           'detail': f'stale by {idx_delta}; '
                                     f'{len(unreadable_dirs)} unreadable folder(s)',
                           'unreadable_dirs': unreadable_dirs,
                           'next_step': index_cmd})
        else:
            lines.append(f'index: {_WARN} stale by {idx_delta} at {idx_path}  next: run `{index_cmd}`')
            checks.append({'id': 'index', 'status': 'warn', 'detail': f'stale by {idx_delta}', 'next_step': index_cmd})
        worst = max(worst, EXIT_WARNINGS)
    elif idx_status in {'unreadable', 'old-schema'}:
        detail = f' ({idx_delta})' if idx_delta else ''
        lines.append(
            f'index: {_WARN} search index is out of date or unreadable{detail}: '
            f'{idx_path}  next: run `{index_cmd}`'
        )
        checks.append({'id': 'index', 'status': 'warn',
                       'detail': f'out of date or unreadable{detail}', 'next_step': index_cmd})
        worst = max(worst, EXIT_WARNINGS)
    else:
        lines.append(f'index: {_WARN} not yet built at {idx_path}  next: run `{index_cmd}`')
        checks.append({'id': 'index', 'status': 'warn', 'detail': 'not yet built', 'next_step': index_cmd})
        worst = max(worst, EXIT_WARNINGS)
    # Only said, and no warning: the index is in use and right as far as is known.
    reminder = index_rebuild_reminder(archive_root) if idx_path.is_file() else ''
    if reminder:
        lines.append(f'  {reminder.replace("`fha index`", f"`{index_cmd}`")}')
        checks.append({'id': 'index_rebuild', 'status': 'info', 'detail': reminder,
                       'next_step': index_cmd})
    # Only said as well: nothing needs the helper, on or off.
    import helper
    helper_said = helper.doctor_line(archive_root)
    lines.append(f'helper: {helper_said}')
    checks.append({'id': 'helper', 'status': 'info', 'detail': helper_said, 'next_step': None})

    photo_status, photo_delta = _photoindex_freshness(archive_root, fha_config)
    photo_path = archive_root / '.cache' / 'photos.sqlite'
    if wc_mode and photo_status in {'unreadable', 'old-schema', 'stale'}:
        if photo_status == 'stale':
            label = f'stale by {photo_delta}'
        elif photo_status == 'old-schema':
            label = 'out of date'
        else:
            label = 'unreadable'
        lines.append(
            f'photoindex: {_WARN} {label}: {photo_path}'
            f'  next: copy a fresh cache from the main machine'
        )
        checks.append({'id': 'photoindex', 'status': 'warn', 'detail': label,
                       'next_step': 'copy cache from main machine'})
        worst = max(worst, EXIT_WARNINGS)
    elif wc_mode:
        lines.append(
            f'photoindex: (paused in working-copy mode - run `{photoindex_cmd}` on the main machine)'
        )
        checks.append({'id': 'photoindex', 'status': 'info',
                       'detail': 'paused - working-copy mode', 'next_step': None})
    elif photo_status == 'fresh':
        lines.append(f'photoindex: {_OK} fresh at {photo_path}  next: no action needed')
        checks.append({'id': 'photoindex', 'status': 'ok', 'detail': 'fresh', 'next_step': None})
    elif photo_status == 'stale':
        lines.append(f'photoindex: {_WARN} stale by {photo_delta} at {photo_path}  next: run `{photoindex_cmd}`')
        checks.append({'id': 'photoindex', 'status': 'warn', 'detail': f'stale by {photo_delta}', 'next_step': photoindex_cmd})
        worst = max(worst, EXIT_WARNINGS)
    elif photo_status in {'unreadable', 'old-schema'}:
        label = 'out of date' if photo_status == 'old-schema' else 'unreadable'
        lines.append(f'photoindex: {_WARN} {label}: {photo_path}  next: run `{photoindex_cmd}`')
        checks.append({'id': 'photoindex', 'status': 'warn', 'detail': label, 'next_step': photoindex_cmd})
        worst = max(worst, EXIT_WARNINGS)
    else:
        lines.append(f'photoindex: {_WARN} not yet built at {photo_path}  next: run `{photoindex_cmd}`')
        checks.append({'id': 'photoindex', 'status': 'warn', 'detail': 'not yet built', 'next_step': photoindex_cmd})
        worst = max(worst, EXIT_WARNINGS)
    lines.append('')

    e018_findings: list = []
    left_out: list | tuple = ()
    instructions_changed = False
    check_info: dict | None = None
    try:
        import last_check
        kept = None if live else last_check.kept_for_today(archive_root)
        if kept is not None:
            n_errors = sum(1 for f in kept.findings if f.severity == 'E')
            n_warnings = sum(1 for f in kept.findings if f.severity == 'W')
            e018_findings = [f for f in kept.findings if f.code == 'E018']
            instructions_changed = kept.instructions_changed
            check_info = kept.as_dict()
        else:
            from lint import run_lint_silent
            with heavy_run_lock_or_busy(archive_root, 'fha doctor') as busy:
                if busy:
                    raise _LintSkipped(busy)
                n_errors, n_warnings, e018_findings = run_lint_silent(archive_root, fha_config)
            check_info = last_check.checked_now()
        # What the last check said of records changed since may still be so:
        # neither counted as wrong nor taken for mended.
        left_out = kept.left_out if kept is not None else ()
        # Nor is a tick right while a record changed since waits for its check:
        # the error may be in that one.
        unchecked = kept.changed if kept is not None and not n_errors and not left_out else 0
        symbol = _BAD if n_errors else _WARN if left_out else _OK
        outdated = kept is not None and bool(last_check.out_of_date(kept))
        clean = (n_errors == 0 and n_warnings == 0 and not outdated and not left_out
                 and not unchecked)
        detail = f'E:{n_errors} W:{n_warnings}'
        if unchecked:
            detail += (f' at the last whole check; {unchecked} changed '
                       f'{"record" if unchecked == 1 else "records"} not checked yet')
            lines.append(f'lint: {detail}  next: run `{lint_cmd}`')
        else:
            action = 'no action needed' if clean else f'run `{lint_cmd}` for details'
            lines.append(f'lint: {detail}  {symbol}  next: {action}')
        if kept is not None:
            lines.append(f'  {last_check.describe(kept, lint_cmd)}')
        checks.append({'id': 'lint', 'status': ('error' if n_errors else
                                                'warn' if outdated or left_out or unchecked
                                                else 'ok'),
                       'detail': detail,
                       'next_step': None if clean else lint_cmd})
        if n_errors > 0:
            worst = max(worst, EXIT_ERRORS)
        elif not clean:
            worst = max(worst, EXIT_WARNINGS)
    except _LintSkipped as skipped:
        lines.append(f'lint: {_WARN} {_lint_skipped_text(skipped)}  next: run `{lint_cmd}` when it finishes')
        checks.append({'id': 'lint', 'status': 'warn', 'detail': 'skipped: another fha command was working',
                       'next_step': lint_cmd})
    except Exception as exc:
        lines.append(
            f'lint: {_BAD} lint machinery failed: {exc}  '
            f'next: run `{lint_cmd}`; if it still fails see {troubleshooting}'
        )
        checks.append({'id': 'lint', 'status': 'warn', 'detail': f'machinery failed: {exc}', 'next_step': lint_cmd})
        worst = max(worst, EXIT_WARNINGS)
    lines.append('')

    # The configured inbox, which may live outside the archive (roots: inbox:).
    # A folder listed in `inbox_triage_dirs:` (#290) is a holding stage, not
    # an item: what waits inside it is what ages, so it is looked into.
    inbox_dir = resolve_path('inbox', fha_config, archive_root)
    if inbox_dir.is_dir():
        now = datetime.datetime.now().timestamp()
        cutoff = now - 14 * 86400
        aged: list[tuple[int, Path]] = []
        triage_folded = {n.casefold() for n in inbox_triage_dirs(fha_config)[0]}
        inbox_items: list[Path] = []
        def _waiting(entry: Path) -> bool:
            # Not material waiting on the human: the parked originals of
            # items already filed, hidden files a system writes (.DS_Store),
            # and the capture templates (_TEMPLATE*). Counting them gave a
            # "process it" next step that cannot be acted on.
            name = entry.name
            return not (name.startswith('.') or name.startswith('_TEMPLATE')
                        or (entry.is_dir() and name == 'processed'))
        try:
            for entry in inbox_dir.iterdir():
                if not _waiting(entry):
                    continue
                if entry.is_dir() and entry.name.casefold() in triage_folded:
                    inbox_items.extend(e for e in entry.iterdir() if _waiting(e))
                else:
                    inbox_items.append(entry)
        except OSError:
            pass
        for item in inbox_items:
            try:
                mtime = item.stat().st_mtime
                if mtime < cutoff:
                    age_days = int((now - mtime) / 86400)
                    aged.append((age_days, item))
            except OSError:
                pass
        if aged:
            aged.sort(reverse=True)
            oldest_days, oldest_path = aged[0]
            lines.append(
                f'inbox: {len(aged)} item(s) older than 14 days '
                f'(oldest: {oldest_path}, {oldest_days} days)  '
                f'next: preview filing with `fha process "{oldest_path}" --root "{root_arg}" --dry-run`'
            )
            checks.append({'id': 'inbox', 'status': 'warn',
                           'detail': f'{len(aged)} item(s) older than 14 days', 'next_step': 'fha process'})
            worst = max(worst, EXIT_WARNINGS)
        else:
            lines.append(f'inbox: {_OK} no items older than 14 days  next: no action needed')
            checks.append({'id': 'inbox', 'status': 'ok', 'detail': 'no aged items', 'next_step': None})
        lines.append('')

    # `inbox_triage_dirs:` (#290) - only reported when it needs fixing: a
    # malformed value does not stop `fha process` (it parks as before), so
    # this is where the human hears about it while it is still cheap.
    _triage_names, triage_warning = inbox_triage_dirs(fha_config)
    if triage_warning:
        lines.append(f'inbox_triage_dirs: {triage_warning}  next: fix the line in fha.yaml')
        checks.append({'id': 'inbox_triage_dirs', 'status': 'warn', 'detail': triage_warning,
                       'next_step': 'edit inbox_triage_dirs in fha.yaml'})
        worst = max(worst, EXIT_WARNINGS)
        lines.append('')

    # `intake_defaults:` (#294) - a bad rule is skipped by `fha process`, so
    # items it was meant for are filed by extension; say so while it is cheap.
    intake_warnings = intake_default_rules(fha_config)[1]
    if intake_warnings:
        for warning in intake_warnings:
            lines.append(f'intake_defaults: {warning}  next: fix the rule in fha.yaml')
        checks.append({'id': 'intake_defaults', 'status': 'warn',
                       'detail': f'{len(intake_warnings)} rule(s) ignored',
                       'next_step': 'edit intake_defaults in fha.yaml'})
        worst = max(worst, EXIT_WARNINGS)
        lines.append('')

    # ── Staged captures waiting to be ingested ───────────────────────────────
    # The browser companion drops bundles in a Downloads-tree staging folder
    # (TOOLING_INGESTION §6); nothing sweeps them automatically. Only surface
    # this when the folder exists at all (most machines never run the companion).
    # Guarded like the lint import above: doctor is the tool a human reaches
    # for when something is broken, so a broken/missing capture.py (a partial
    # tools update, say) must degrade this one check to a warning line, never
    # kill the whole health report.
    staging_dir = None
    pending: list = []
    try:
        from capture import staged_bundles
        staging_dir, pending = staged_bundles(fha_config, archive_root=archive_root)
    except Exception as exc:
        lines.append(
            f'staged captures: {_WARN} check skipped ({exc})  '
            f'next: if you use the browser companion, run '
            f'`fha capture --ingest --root "{root_arg}"` by hand; '
            f'otherwise no action needed'
        )
        lines.append('')
        checks.append({'id': 'staged-captures', 'status': 'warn',
                       'detail': f'check skipped: {exc}',
                       'next_step': f'fha capture --ingest --root "{root_arg}"'})
        worst = max(worst, EXIT_WARNINGS)
    if staging_dir is not None and staging_dir.is_dir():
        ingest_cmd = f'{_LAUNCHER} capture --ingest --root "{root_arg}"'
        if pending:
            lines.append(
                f'staged captures: {len(pending)} item(s) in {staging_dir} '
                f'waiting to be filed  next: run `{ingest_cmd}`'
            )
            checks.append({'id': 'staged-captures', 'status': 'warn',
                           'detail': f'{len(pending)} item(s) waiting',
                           'next_step': 'fha capture --ingest'})
            worst = max(worst, EXIT_WARNINGS)
        else:
            lines.append(f'staged captures: {_OK} none waiting  next: no action needed')
            checks.append({'id': 'staged-captures', 'status': 'ok',
                           'detail': 'none waiting', 'next_step': None})
        lines.append('')

    if idx_status == 'fresh':
        counts = _counts_from_index(archive_root)
        if counts is None:
            counts = _counts_from_scan(archive_root, snapshot.manifest)
            label = 'counts (scanned - index unreadable):'
        else:
            label = 'counts (from index):'
    else:
        counts = _counts_from_scan(archive_root, snapshot.manifest)
        label = 'counts (scanned - index not fresh):'

    lines.append(label)
    lines.append(f'  sources restricted:  {counts["restricted"]}')
    lines.append(f'  persons living:      {counts["living"]}')
    lines.append(f'  persons unknown:     {counts["unknown"]}')
    if counts.get('unread'):
        # Same reasoning as the unreadable-folder caveat below, one level down
        # (#68): a privacy count taken over files nobody could read is a floor.
        lines.append(
            f'  (counted low: {counts["unread"]} file(s) are not saved as UTF-8 '
            'text, so nothing in them is in these numbers - re-save them as '
            'UTF-8; `fha lint` names them as W128)')
    if counts is not None and label.startswith('counts (scanned') and unreadable_dirs:
        # These are counts of PRIVACY-bearing records, read by a human
        # deciding what is safe to share. Counted by walking the same folders
        # that would not open, so they are floors, not totals - saying so is
        # the difference between a low number and a wrong one.
        lines.append(
            f'  (counted low: {len(unreadable_dirs)} folder(s) above could not '
            f'be opened, so anything filed in them is not in these numbers)')
    lines.append(f'  next: run `{index_cmd}` if these counts look wrong')
    lines.append('')
    checks.append({'id': 'counts', 'status': 'info', 'detail': counts, 'next_step': None})

    if e018_findings:
        lines.append(f'E018 agent-instruction drift ({len(e018_findings)} finding(s)):')
        for f in e018_findings:
            try:
                rel = Path(f.path).relative_to(archive_root)
            except (ValueError, AttributeError):
                rel = f.path
            lines.append(f'  {rel}: {f.message}')
        lines.append(f'  next: run `{lint_cmd}` and repair the listed instruction files')
        checks.append({'id': 'e018', 'status': 'warn', 'detail': f'{len(e018_findings)} finding(s)', 'next_step': lint_cmd})
    elif instructions_changed:
        lines.append(f'E018 findings: {_WARN} the instruction files have changed since the last '
                     f'whole check  next: run `{lint_cmd}` to check them again')
        checks.append({'id': 'e018', 'status': 'warn', 'detail': 'changed since the last check',
                       'next_step': lint_cmd})
    else:
        lines.append('E018 findings: none  next: no action needed')
        checks.append({'id': 'e018', 'status': 'ok', 'detail': 'none', 'next_step': None})
    lines.append('')

    # ── 11. Tools version (fha install / fha update-tools footprints) ────────
    # Self-contained reads (tools never import tools): .plaintext-version and
    # .plaintext-backup/ are plain JSON / a folder. Surfaces the two new states
    # the scaffolding tools can leave behind so a human is never stuck wondering.
    worst = max(worst, _check_tools_version(archive_root, lines, checks))
    lines.append('')

    # ── 12. Backup recency (always printed; info-level, CLEAN contribution) ──
    # Real state first (the fha backup stamp), then the always-printed list of
    # paths a full backup must cover - the reminder names the command and the
    # date instead of restating policy with no state behind it.
    backup_cmd = f'{_LAUNCHER} backup --root "{root_arg}"'
    lines.append('-' * 60)
    _check_backup_stamp(archive_root, lines, checks, backup_cmd)
    lines.append('Backup policy must cover both the archive root and all mapped asset roots.')
    lines.append(f'Archive root: {archive_root}')
    for alias in roots:
        lines.append(f'Asset root {alias}: {resolve_path(alias, fha_config, archive_root)}')
    lines.append(
        f'Next: `{backup_cmd}` zips the records; cover the asset roots with '
        f'`--include-assets` or your own copy of those folders. More help: {troubleshooting}'
    )

    return Result(
        ok=(worst not in (EXIT_ERRORS, EXIT_FAILURE)),
        exit_code=worst,
        data={'checks': checks, 'lines': lines, 'counts': counts, 'last_check': check_info},
    )


def _cmd_doctor(result: Result) -> int:
    """Render a doctor Result to stdout and return its exit code.

    The only layer that prints the health report; the line buffer in
    data['lines'] reproduces the historical output byte-for-byte.
    """
    print('\n'.join(result.data['lines']))
    return result.exit_code


# User-facing --help text (the module docstring stays developer-facing).
_CLI_DESCRIPTION = """\
Check that the tools, dependencies, and file paths are all wired correctly.

  fha doctor
  fha doctor --live    Check every record now, however long it takes

Run this when something's broken, or when setting up on a new machine. Safe on a
fresh archive: missing caches are warnings, not errors."""


def register(subparsers: argparse._SubParsersAction) -> None:
    """Register 'doctor' onto the main fha parser."""
    p = subparsers.add_parser(
        'doctor',
        help='Archive health check: what is wrong with this archive?',
        description=_CLI_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument('--root', metavar='PATH', help='Archive root')
    p.add_argument('--live', action='store_true',
                   help='Check every record now instead of showing what the last whole check found')
    p.set_defaults(func=_run_doctor)


def _run_doctor(args: argparse.Namespace) -> int:
    archive_root = resolve_root_arg(args)
    if archive_root is None:
        return EXIT_FAILURE

    fha_yaml_path = archive_root / 'fha.yaml'
    if not fha_yaml_path.exists():
        print(f'ERROR: {archive_root}/fha.yaml not found - is this an archive root?',
              file=sys.stderr)
        return EXIT_ERRORS

    try:
        fha_config = load_fha_yaml(archive_root, strict=True)
    except FhaConfigError as exc:
        print(f'ERROR: fha.yaml: {exc}', file=sys.stderr)
        return EXIT_ERRORS

    return _cmd_doctor(run_doctor(archive_root, fha_config, live=getattr(args, 'live', False)))


def _standalone_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog='fha doctor',
        description=_CLI_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument('--root', metavar='PATH', help='Archive root')
    parser.add_argument('--live', action='store_true')
    args = parser.parse_args(argv)
    return _run_doctor(args)


if __name__ == '__main__':
    sys.exit(_standalone_main())
