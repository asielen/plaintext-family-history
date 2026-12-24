"""
last_check.py - what the last whole check of the archive found, kept so that
`fha report` and `fha doctor` answer at once (TOOLING §3, "The kept check").

What the owner gains: "What should I work on?" does not wait while every
record is read and checked again, minutes on a big archive. The report shows
what the last whole check found, says when that was, and leaves out what it
said about records that have changed since.

How. Every whole check (`fha lint`, or one that the report or doctor ran
itself) ends by writing `.cache/findings.sqlite`, in one transaction: a check
cut short leaves the one before it. The file has three tables:
  - run: one row, when the check began and ended, how long it took, which
    tools made it, and that it was whole;
  - findings: one row each (record id, path, code, severity, message),
    `names`, the ids of the records it is about, and `missing`, the file it
    says is not on the disk;
  - files: each record file and its time as the check began, so a file saved,
    added, moved or deleted since is known without opening any other.

Its messages can name living people. `.cache/` is private: it stays out of
Git, backups, packets and the site, like the index.

CODE MAP
  LastCheck, KeptFinding  - a check, as the report and doctor read it
  files_now               - the record files and their times, from a listing
  made                    - a LastCheck from a check that has just run
  save / load             - the file, written and read
  _sound                  - whether what was read can be what `save` wrote
  when_and_counts         - its date and how much it found, for `fha helper`
  kept_for_today          - the kept check, or None when it is time to run one
  _named_by               - the ids that a few changed files hold and name
  when_text / describe    - the plain words about its age

A module for other tools, not a command. It imports `_lib` alone; `lint.py`, `report.py`,
`doctor.py` and `helper.py` import it.
"""

from __future__ import annotations

import datetime
import os
import sqlite3
import sys
import time
from pathlib import Path
from typing import NamedTuple

from _lib import (
    ID_RE,
    code_file_hash,
    normalize_id,
    parse_filename,
    record_freshness_snapshot,
    sqlite_readonly_uri,
)

CHECK_FILE = '.cache/findings.sqlite'
INSTRUCTIONS = 'AGENTS.md'
_VERSION = 2
# A check quicker than this is run again each time: nobody minds the wait, and
# a fresh answer needs no words about its age.
QUICK_SECONDS = 15
OLD_AFTER_DAYS = 7
# How long to wait for another program that holds the file. Going on without
# reading it costs little. Not saving it can lose a check that took hours.
READ_WAIT_SECONDS = 1
SAVE_WAIT_SECONDS = 30
# How many missing files are looked for again when a kept check is shown.
LOOK_AGAIN_FOR = 300

_TABLES = """
CREATE TABLE run(began REAL, ended REAL, seconds REAL, tools TEXT, whole INTEGER);
CREATE TABLE findings(record_id TEXT, path TEXT, code TEXT, severity TEXT, message TEXT,
  names TEXT, missing TEXT);
CREATE TABLE files(path TEXT PRIMARY KEY, mtime REAL);
"""


class KeptFinding(NamedTuple):
    """One finding, with the attributes of `_lib.Finding` and two more."""
    record_id: str   # the record whose file it is on; '' for any other file
    path: str        # absolute, as a live check gives it
    code: str
    severity: str
    message: str
    names: str       # ids of the records it is about, separated by spaces
    missing: str = ''  # the file it says is not on the disk


class LastCheck(NamedTuple):
    """What a whole check found, and what is known of it now."""
    ended: float
    seconds: float
    tools: str
    findings: list[KeptFinding]
    left_out: list[KeptFinding] | tuple = ()   # on what has changed since: may be over
    changed: int = 0                   # records changed since
    settings_changed: bool = False     # fha.yaml has changed since
    instructions_changed: bool = False # AGENTS.md has changed since
    back: int = 0                      # missing files that are on the disk again
    not_looked_for: int = 0            # missing files past `LOOK_AGAIN_FOR`
    live: bool = False                 # it ran just now, for this answer

    def as_dict(self) -> dict:
        """The check's date and state, for the JSON-like `Result.data`."""
        return {'date': datetime.datetime.fromtimestamp(self.ended).astimezone()
                        .isoformat(timespec='seconds'),
                'live': self.live, 'records_changed_since': self.changed,
                'findings_left_out': len(self.left_out)}


def checked_now() -> dict:
    """`LastCheck.as_dict` for a check that ended this moment."""
    return LastCheck(time.time(), 0.0, '', [], live=True).as_dict()


def _key(path: str | Path, archive_root: Path) -> str:
    """A path as the kept file writes it: from the archive's folder, with `/`."""
    path = Path(path)
    if path.is_absolute() and path.is_relative_to(archive_root):
        path = path.relative_to(archive_root)
    return path.as_posix()


def _mtime(path: Path) -> float | None:
    try:
        return os.stat(path).st_mtime
    except OSError:
        return None


def files_now(archive_root: Path) -> dict[str, float]:
    """Every record file and its time, from folder listings, and AGENTS.md,
    whose words lint checks too (E018). Opens none."""
    files = {rel: mtime for rel, (mtime, _size)
             in record_freshness_snapshot(archive_root).manifest.items()}
    instructions = _mtime(archive_root / INSTRUCTIONS)
    if instructions is not None:
        files[INSTRUCTIONS] = instructions
    return files


# Taken once, as this file loads, like the index's own mark: an update of the
# tools can put new files on the disk while an older check is still at work.
_TOOLS = code_file_hash(Path(__file__).resolve().parent / name for name in ('lint.py', '_lib.py'))


def _tools() -> str:
    return _TOOLS


def made(archive_root: Path, seconds: float, findings: list, registry) -> LastCheck:
    """The check that has just run, as a kept one is read back. `registry` is
    lint's: it says which record each file holds and which source a claim is in."""
    owner = {str(path): rid
             for table in (registry.person_profile_paths, registry.person_companion_paths,
                           registry.event_paths)
             for rid, paths in table.items() for path in paths}
    owner.update((str(path), sid) for sid, path in registry.source_paths.items())
    rows = []
    for f in findings:
        rid = owner.get(f.path, '')
        names = {normalize_id(m.group(0)) for m in ID_RE.finditer(f.message)}
        names |= {registry.claim_ids[n] for n in names if n in registry.claim_ids}
        rows.append(KeptFinding(rid, f.path, f.code, f.severity, f.message,
                                ' '.join(sorted(names | {rid} - {''})), f.missing))
    return LastCheck(time.time(), seconds, _tools(), rows, live=True)


def save(archive_root: Path, check: LastCheck, files: dict[str, float]) -> str:
    """Keep `check`, in place of the one before. `files` is `files_now` from
    before it began. Returns '' or, when it could not be kept, why."""
    path = archive_root / CHECK_FILE
    if not path.parent.is_dir():
        return ''   # no index yet either: there is nothing to answer quickly from
    rows = [f._replace(path=_key(f.path, archive_root),
                       missing=_key(f.missing, archive_root) if f.missing else '')
            for f in check.findings]
    # A finding can be on a file that is no record (README.md, a folder).
    watched = {f.path: _mtime(archive_root / f.path) for f in rows if f.path != '.'} | files
    for again in (True, False):
        try:
            conn = sqlite3.connect(str(path), timeout=SAVE_WAIT_SECONDS, isolation_level=None)
            try:
                conn.execute('BEGIN IMMEDIATE')
                for table in ('run', 'findings', 'files'):
                    conn.execute(f'DROP TABLE IF EXISTS {table}')
                for statement in _TABLES.split(';')[:-1]:
                    conn.execute(statement)
                conn.execute('INSERT INTO run VALUES (?,?,?,?,1)',
                             (check.ended - check.seconds, check.ended, check.seconds,
                              check.tools))
                conn.executemany('INSERT INTO findings VALUES (?,?,?,?,?,?,?)', rows)
                conn.executemany('INSERT INTO files VALUES (?,?)', watched.items())
                conn.execute(f'PRAGMA user_version={_VERSION}')
                conn.execute('COMMIT')
            finally:
                conn.close()   # undoes a write that did not finish
            return ''
        except sqlite3.OperationalError as exc:
            return str(exc)    # locked, read-only or full: the one before stays
        except sqlite3.DatabaseError as exc:
            # A damaged file. It holds nothing of the owner's: make it again.
            if not again:
                return str(exc)
            try:
                path.unlink()
                path.with_name(path.name + '-journal').unlink(missing_ok=True)
            except OSError as err:
                return str(err)
    return ''


def load(archive_root: Path) -> LastCheck | None:
    """The kept check, with what it said about records changed since moved to
    `left_out`, and what it said is missing and is back on the disk; None when
    there is none that can be read."""
    path = archive_root / CHECK_FILE
    if not path.is_file():
        return None
    try:
        conn = sqlite3.connect(str(path), timeout=READ_WAIT_SECONDS, isolation_level=None)
        try:
            conn.execute('BEGIN')   # one run's rows, even while another is written
            if conn.execute('PRAGMA user_version').fetchone()[0] != _VERSION:
                return None
            run = conn.execute('SELECT ended, seconds, tools FROM run WHERE whole=1').fetchone()
            rows = [KeptFinding(*row) for row in conn.execute('SELECT * FROM findings')]
            then = dict(conn.execute('SELECT path, mtime FROM files'))
        finally:
            conn.close()
    except (sqlite3.Error, TypeError) as exc:
        if getattr(exc, 'sqlite_errorcode', None) in (sqlite3.SQLITE_BUSY,
                                                      sqlite3.SQLITE_CANTOPEN):
            print('NOTE: another program is using the file that holds the last whole check '
                  f'({CHECK_FILE}), so this command goes on without it.', file=sys.stderr)
        return None
    if run is None or not _sound(run, rows, then):
        return None

    now = files_now(archive_root)
    now.update((p, _mtime(archive_root / p)) for p in then if p not in now)
    changed = {p for p in then.keys() | now.keys() if then.get(p) != now.get(p)}
    about = _named_by(archive_root, changed - {INSTRUCTIONS})   # its ids are examples
    # A folder of records (a couple's folder, say) changes with a file in it.
    folders = {p.as_posix() for c in changed for p in Path(c).parents} - {'.'}
    standing, left_out = [], []
    looked_for = back = not_looked_for = 0
    for f in rows:
        gone = f.path in changed or f.path in folders or not about.isdisjoint(f.names.split())
        if f.missing and not gone:
            if looked_for < LOOK_AGAIN_FOR:
                looked_for += 1
                gone = (archive_root / f.missing).exists()
                back += gone
            else:
                not_looked_for += 1
        (left_out if gone else standing).append(
            f._replace(path=str(archive_root / f.path)))
    records = {_id_in_name(p) or p for p in changed if p.endswith(('.md', '.yaml'))}
    return LastCheck(*run, findings=standing, left_out=left_out, changed=len(records),
                     settings_changed='fha.yaml' in changed,
                     instructions_changed=INSTRUCTIONS in changed,
                     back=back, not_looked_for=not_looked_for)


def _sound(run: tuple, rows: list[KeptFinding], then: dict) -> bool:
    """Whether every value read is of the kind `save` writes. A file that
    opens can still hold nonsense (another program, a half-repaired disk), and
    a check with one impossible value in it is no check to go by."""
    ended, seconds, tools = run
    words = [tools, *(value for row in rows for value in row), *then]
    numbers = [ended, seconds, *(mtime for mtime in then.values() if mtime is not None)]
    if not (all(isinstance(w, str) and '\0' not in w for w in words)
            and all(isinstance(n, (int, float)) for n in numbers)
            and all(f.severity in ('E', 'W') for f in rows)):
        return False
    try:
        datetime.datetime.fromtimestamp(ended).astimezone()
    except (ValueError, OverflowError, OSError):
        return False   # no date at all
    return True


def when_and_counts(archive_root: Path) -> tuple[float, int, int] | None:
    """When the last whole check ended, and how many errors and warnings it
    found then; None when there is none. Looks at no record, unlike `load`."""
    path = archive_root / CHECK_FILE
    if not path.is_file():
        return None
    try:
        conn = sqlite3.connect(str(path), timeout=30)
        try:
            if conn.execute('PRAGMA user_version').fetchone()[0] != _VERSION:
                return None
            run = conn.execute('SELECT ended, seconds, tools FROM run WHERE whole=1').fetchone()
            found = dict(conn.execute('SELECT severity, count(*) FROM findings GROUP BY severity'))
        finally:
            conn.close()
    except sqlite3.Error:
        return None
    return (run[0], found.get('E', 0), found.get('W', 0)) if run and _sound(run, [], {}) else None


def kept_for_today(archive_root: Path) -> LastCheck | None:
    """The kept check when it is worth showing. None when there is none, or
    when the last one was so quick that running it again costs nothing."""
    check = load(archive_root)
    return check if check and check.seconds >= QUICK_SECONDS else None


def _id_in_name(rel: str) -> str:
    parsed = parse_filename(Path(rel))
    return normalize_id(parsed['id_str']) if parsed else ''


# Files that name many records and are saved often. A question can settle a
# contradiction between two claims, and the place list what is said of a
# place; neither settles anything else about the people they mention.
_ONLY_THESE_IDS = {'notes': 'c-', 'places': 'l-'}


def _named_by(archive_root: Path, changed: set[str]) -> set[str]:
    """The ids of the records that the changed files hold and name. Accepting
    a birth is saved in the source, and settles a gap told of the person: so
    what a changed record names may have changed with it.

    Opens the changed files and no others. A name written without its id is
    looked up in the index, when there is one."""
    ids: set[str] = set()
    names: set[str] = set()
    try:
        conn = sqlite3.connect(sqlite_readonly_uri(archive_root / '.cache' / 'index.sqlite'),
                               uri=True)
    except sqlite3.Error:
        conn = None
    for rel in changed:
        ids.add(_id_in_name(rel))
        only = _ONLY_THESE_IDS.get(rel.split('/')[0], '')
        try:
            text = (archive_root / rel).read_text(encoding='utf-8', errors='replace')
        except OSError:
            continue   # deleted, or a folder
        ids |= {i for i in (normalize_id(m.group(0)) for m in ID_RE.finditer(text))
                if i.startswith(only)}
        if conn is None or only:
            continue
        try:
            names.update(row[0] for row in conn.execute(
                'SELECT a.canonical_id FROM names_in_links n JOIN aliases a ON a.alias = n.name '
                'WHERE n.path = ?1 UNION '
                'SELECT a.canonical_id FROM sources s '
                'JOIN names_in_sources n ON n.source_id = s.id '
                'JOIN aliases a ON a.alias = n.name WHERE s.path = ?1', (str(Path(rel)),)))
        except sqlite3.Error:
            pass       # an index from other tools: the ids in the text still count
    if conn is not None:
        conn.close()
    return (ids | names) - {''}


def when_text(ended: float, now: datetime.datetime | None = None) -> str:
    """When the check ended, as one would say it: "last night at 02:14"."""
    now = now or datetime.datetime.now()
    then = datetime.datetime.fromtimestamp(ended)
    days = (now.date() - then.date()).days
    clock = f'{then:%H:%M}'
    if (days == 0 and then.hour < 6) or (days == 1 and then.hour >= 18):
        return f'last night at {clock}'
    if days == 0:
        return f'today at {clock}'
    if days == 1:
        return f'yesterday at {clock}'
    date = f'{then.day} {then:%B %Y} at {clock}'
    return f'{days} days ago, on {date}' if days > 1 else f'on {date}'


def out_of_date(check: LastCheck, now: float | None = None) -> str:
    """Why the owner should run a new check, or '' when he need not."""
    if check.tools != _tools():
        return 'It was made by another version of the tools'
    if check.settings_changed:
        return 'The settings in fha.yaml have changed since'
    age = (now or time.time()) - check.ended
    if age < 0:
        return "By this computer's clock its date is still to come"
    if age > OLD_AFTER_DAYS * 86400:
        return 'The check is more than seven days old'
    return ''


def describe(check: LastCheck, command: str = 'fha lint') -> str:
    """The sentences the report and doctor print about a kept check."""
    text = f'Last whole check: {when_text(check.ended)}.'
    since = []
    if check.changed:
        since.append('1 record has changed since' if check.changed == 1
                     else f'{check.changed} records have changed since')
    if check.back:
        since.append('1 missing file is back' if check.back == 1
                     else f'{check.back} missing files are back')
    if check.changed and not check.left_out:
        since.append('is not checked yet' if check.changed == 1 else 'are not checked yet')
    news = ' and '.join(since)
    if check.left_out:
        news += ((', so ' if news else '') + f'{len(check.left_out)} finding(s) about what '
                 'changed are left out until the next check')
    if news:
        text += f' {news}.'
    if check.not_looked_for:
        text += (f' Only {LOOK_AGAIN_FOR} of the missing files were looked for again, '
                 'so more may be back.')
    why = out_of_date(check)
    return text + (f' {why}: run `{command}` for a new one.' if why else '')
