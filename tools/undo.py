#!/usr/bin/env python3
"""
undo.py - fha undo: take back the last change an fha command made (TOOLING §3h).

  fha undo [N] [--yes] [--dry-run] [--no-wait] [--root PATH]
  fha undo --list
  fha undo --redo

"I just did the wrong thing. Put it back." Every fha command that changes the
archive, and every action in the workbench, is remembered. `fha undo` shows the
last one (when, the command, each file and what happens to it), asks, and puts
every file back as it was. It is all or nothing, and it never undoes a file
that somebody has changed since.

HOW A CHANGE IS REMEMBERED. About sixty places in the tools write, rename or
delete a file, and an undo that misses one of them is worse than none. So no
tool is asked to report what it does. While a command runs, Python itself
announces every file it is about to open for writing, rename, delete or copy
(`sys.addaudithook`), and `_Recorder` keeps the earlier bytes before the
command touches them. A command written tomorrow is covered without a line
here. One writer is outside Python: exiftool. The two places that start it to
write say so, with `_lib.outside_write` (tests/test_undo_recorder.py fails
when a tool starts another program that nobody has looked at).

WHERE IT IS KEPT. `.cache/undo/000412.change`, one file for each change: lines
of JSON, some followed by the earlier bytes of a file. It is written in order
as the command runs, each entry before the write it describes, so it can be
read after a crash or a power cut and that command can be taken back too. A
file that is only moved is remembered as a move, not copied. Of a photo or a
PDF that exiftool wrote keywords or a caption into, only the bytes that differ
are kept, which is under a kilobyte as a rule (`_differences`); so it goes back
byte for byte, whatever was written into it, and without exiftool.
`000412.undo` is the undo of 412, kept the same way: it is what puts a failed
undo back, and what `--redo` uses. Once that file is finished the change counts
as undone.

WHAT IS NOT KEPT. `.cache/`, `generated/`, `out/`, `.git/` and `.fha/` (apart
from the few files in `_KEPT_ANYWAY`), anything outside the archive and the
folders fha.yaml maps, and `fha install`, `fha update-tools` and `fha capture
--ingest`, which bring files in from somewhere else.

CODE MAP
--------
  Reading the disk
    _look / _sha_of / _long  - one path as it is now
    _Places                  - which paths are kept, and what they are called
  Remembering
    recording                - the `with` block fha.py and serve.py open
    _audit                   - Python's announcements, handed to the recorder
    _Item / _Step / _Change  - one file, one write, one change
    _Log                     - the file a change is written to
    _Recorder                - watches one command and keeps what it changes
    _differences             - what sets two versions of a photo apart
    _tidy                    - drops the oldest changes
  Taking back
    _History                 - the changes kept in .cache/undo
    _plan / _Plan            - what putting a change back would do, or why not
    _carry_out               - do it, checking each file again first
    run_undo / run_list      - the engine -> Result
  Interface
    _print_plan / _print_list / _cmd_undo / register
"""

from __future__ import annotations

import argparse
import collections
import contextlib
import dataclasses
import datetime
import errno
import hashlib
import json
import mmap
import os
import re
import shutil
import signal
import stat
import sys
import tempfile
import threading
import time
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import _lib  # noqa: E402
from _lib import (  # noqa: E402
    EXIT_CLEAN,
    EXIT_ERRORS,
    EXIT_FAILURE,
    EXIT_WARNINGS,
    GeneratedRegionStamps,
    Result,
    add_no_wait_argument,
    configure_utf8_stdout,
    fha_launcher,
    find_archive_root,
    get_roots,
    heavy_run_lock_or_refusal,
    index_after_write,
    is_generated_text,
    load_fha_yaml,
    pid_is_running,
    process_start_time,
    resolve_path,
    resolve_root_arg,
    result_fail,
    shell_quote,
)

configure_utf8_stdout()

HISTORY_FOLDER = 'undo'                       # under .cache/
_FORMAT = 1                                   # of a log: another number, and it is not read
KEEP_CHANGES = 50                             # the newest this many, and
KEEP_DAYS = 30                                # anything newer than this,
KEEP_BYTES = 300 * 1024 * 1024                # but never more than this in all
_COMPARE_BYTES = 64 * 1024 * 1024             # a bigger file is known by size and time,
_COMPARE_MOVED_BYTES = 256 * 1024             # and one that was only moved from this size on
_UNDO_KEEPS_BYTES = 64 * 1024 * 1024          # a bigger file is not kept for --redo

# Folders at the top of the archive that hold nothing an undo should touch: what
# is made again from the records, and the tools themselves. The files in them
# that are his, or that say a command has done its work already, are kept.
_MADE_FOR_HIM = frozenset({'generated', 'out'})
_NOT_KEPT = _MADE_FOR_HIM | {'.cache', '.git', '.fha'}
_KEPT_ANYWAY = ('.fha/design/custom.css', '.fha/design/css/', '.fha/obsidian-bases.txt',
                '.cache/convert_mapping.csv')
_KEPT_FOLDERS = ('.fha', '.fha/design', '.fha/design/css')    # those files' own folders, if new

# Commands that bring files in from somewhere else. They are watched, so
# `fha undo` can say it is passing one over, but there is nothing to put back.
_NOT_COVERED = ('install', 'update-tools')
# Commands that open a recording of their own.
_OWN_RECORDING = ('undo', 'serve')


# ── One path as it is now ─────────────────────────────────────────────────────

_NONE = ('none',)
_NOT_THERE = {errno.ENOENT, errno.ENOTDIR, errno.EINVAL, errno.ENAMETOOLONG}


def _long(path: str) -> str:
    """The path in the spelling Windows accepts whatever its length."""
    if os.name != 'nt' or len(path) < 240 or path.startswith('\\\\?\\'):
        return path
    if path.startswith('\\\\'):
        return '\\\\?\\UNC\\' + path[2:]
    return '\\\\?\\' + path


def _short(path: str) -> str:
    """`_long` taken off again."""
    if os.name == 'nt' and path.startswith('\\\\?\\'):
        return '\\\\' + path[8:] if path.startswith('\\\\?\\UNC\\') else path[4:]
    return path


def _look(path: str) -> tuple:
    """What is at a path: ('none',), ('file', size, time, mode), ('folder',),
    or ('link',) for a link of any kind."""
    try:
        st = os.lstat(_long(path))
    except OSError as e:
        if e.errno in _NOT_THERE:
            return _NONE
        raise
    if stat.S_ISLNK(st.st_mode) or (
            getattr(st, 'st_reparse_tag', 0) == getattr(stat, 'IO_REPARSE_TAG_MOUNT_POINT', -1)):
        return ('link',)
    if stat.S_ISDIR(st.st_mode):
        return ('folder',)
    return ('file', st.st_size, st.st_mtime_ns, stat.S_IMODE(st.st_mode))


def _sha_of(path: str) -> str | None:
    """The file's fingerprint, or None when it is too big to read for one."""
    with open(_long(path), 'rb') as fh:
        if os.fstat(fh.fileno()).st_size > _COMPARE_BYTES:
            return None
        return hashlib.file_digest(fh, 'sha256').hexdigest()


def _below(path: str, top: str) -> str | None:
    """`path` as said from the folder `top`, with forward slashes, or None when
    it is not inside it."""
    start = os.path.normcase(top).rstrip(os.sep) + os.sep
    if not os.path.normcase(path).startswith(start):
        return None
    return path[len(start):].replace(os.sep, '/')


if sys.platform == 'darwin':
    import unicodedata

    def _fold(rel: str) -> str:
        """One spelling for names a Mac takes as the same file."""
        return unicodedata.normalize('NFC', rel).lower()
elif os.name == 'nt':
    def _fold(rel: str) -> str:
        """One spelling for names Windows takes as the same file."""
        return os.path.normcase(rel).replace('\\', '/')
else:
    def _fold(rel: str) -> str:
        """Every spelling is a file of its own here."""
        return rel


class _Places:
    """The folders a change is kept for, and what the history calls each file.

    A file is named by a pair: ('', 'people/x.md') in the archive,
    ('photos', '1962/x.jpg') in a folder fha.yaml puts elsewhere, and
    ('outside', 'C:/Users/…/scan.pdf') for the other end of a move into or out
    of the archive. The pair is what the history keeps, so an archive that has
    moved to another drive since can still take a change back."""

    def __init__(self, archive_root: str | Path) -> None:
        self.archive_root = Path(archive_root)
        self._typed = os.path.abspath(archive_root)
        self._config = load_fha_yaml(archive_root)
        tops = {'': os.path.realpath(self._typed)}
        roots = get_roots(self._config)
        for alias in (roots if isinstance(roots, dict) else ()):
            try:
                top = os.path.realpath(resolve_path(str(alias), self._config, self.archive_root))
            except (OSError, ValueError):
                continue
            if _below(top, tops['']) is None:
                tops[str(alias)] = top
        self.tops = tops
        # The longest first, so a file in a folder inside another gets the
        # nearer name.
        self._order = sorted(tops.items(), key=lambda t: len(t[1]), reverse=True)
        self._real: dict[str, str] = {}
        self._temp = os.path.realpath(tempfile.gettempdir())

    def name_of(self, path: str) -> tuple[str, str] | str | None:
        """The pair that names a file the history covers; 'made' for a file
        that is made for him to take away or look at (a site page, a backup, an
        export); None for one that does not matter (`.cache`, temporary files)."""
        full = os.path.abspath(_short(path))
        if full.startswith('\\\\.\\'):
            return None                       # a device, such as NUL
        folder, leaf = os.path.split(full)
        real = self._real.get(folder)
        if real is None:
            real = _short(os.path.realpath(folder))
            if os.path.isdir(real):
                self._real[folder] = real
        full_real = os.path.join(real, leaf)
        base, rel = next(((base, rel) for base, top in self._order
                          if (rel := _below(full_real, top)) is not None),
                         ('', _below(full, self._typed)))
        if rel is None:
            return None if _below(full_real, self._temp) is not None else 'made'
        if '__pycache__' in rel:
            return None                       # Python's own copies of the tools
        if base == '':
            low = rel.lower()
            first = low.split('/', 1)[0]
            if first in _NOT_KEPT and not low.startswith(_KEPT_ANYWAY) and low not in _KEPT_FOLDERS:
                return 'made' if first in _MADE_FOR_HIM else None
        return base, rel

    def full(self, path: str) -> str:
        """One spelling for a full path, however it was typed."""
        folder, leaf = os.path.split(os.path.abspath(_short(path)))
        return _fold(os.path.join(self._real.get(folder) or _short(os.path.realpath(folder)), leaf))

    def path_of(self, base: str, rel: str) -> str:
        """The full path of a named file, on this computer and today."""
        if base == 'outside':
            return os.path.normpath(rel)
        if base in self.tops:
            return os.path.normpath(os.path.join(self.tops[base], rel))
        return os.path.normpath(resolve_path(f'{base}/{rel}', self._config, self.archive_root))

    def is_photo(self, path: str) -> bool:
        """Whether a file is in the folder the photo catalog is made from."""
        top = os.path.realpath(resolve_path('photos', self._config, self.archive_root))
        return _below(path, top) is not None

    def missing(self, base: str) -> str | None:
        """The folder a named file lives under, when it is not there now (a
        drive that is not plugged in)."""
        if base == 'outside':
            return None
        top = self.path_of(base, '')
        return None if os.path.isdir(top) else top


# ── A change ──────────────────────────────────────────────────────────────────

@dataclasses.dataclass(slots=True, eq=False)
class _Item:
    """One path a command touched: what was there before, and what it left.

    `holds` and `edits` say whose original is at this path now: `holds` when
    it is untouched (the item's own number when nothing happened to the file,
    another's when that file was moved here), `edits` when it is that file
    with other keywords or another caption in it. With neither, the command
    wrote what is here, or nothing is."""
    n: int
    base: str
    rel: str                                  # as spelled before the command
    path: str
    was: tuple
    now: tuple
    holds: int | None = None
    edits: int | None = None
    spelled: str | None = None                # the last part of the name, if its case changed
    sha: str | None = None                    # of what the command left here
    kept: dict | None = None                  # where the earlier bytes are
    lost: str | None = None                   # why they could not be kept
    copy_of: str | None = None                # the file this one is a fresh copy of
    touched: bool = False                     # its times or mode were set by the command

    @property
    def shown(self) -> str:
        """The name he sees: the archive's own way of saying a path."""
        if self.base == 'outside':
            return self.path
        return f'{self.base}/{self.rel}' if self.base else self.rel


@dataclasses.dataclass(slots=True, eq=False)
class _Step:
    """One write that has been announced and may or may not have happened."""
    kind: str                                 # write, outside, copy, rename, remove, mkdir, rmdir, link
    pairs: list                               # [(item, item or None), …]
    before: dict = dataclasses.field(default_factory=dict)  # number -> (now, holds, edits)
    source: str | None = None                 # copy: the file it is a copy of
    n: int = 0


def _outcome(step: _Step) -> list[tuple]:
    """What became of a step, told from the disk: [(item, now, holds, edits), …].

    The announcement comes before the write and nothing says whether it then
    worked, so every step is judged by what it left. Asking twice gives the
    same answer, because it is worked out from `step.before`."""
    out = []
    for a, b in step.pairs:
        a_now, *a_whose = step.before[a.n]
        there = _look(a.path)
        if step.kind == 'rename' and b is not None and b is not a:
            if there == _NONE and a_now != _NONE and _look(b.path) != _NONE:
                out += [(a, _NONE, None, None), (b, a_now, *a_whose)]
        elif step.kind in ('remove', 'rmdir'):
            if there == _NONE and a_now != _NONE:
                out.append((a, _NONE, None, None))
                if b is not None:             # its copy elsewhere is the file itself now
                    out.append((b, step.before[b.n][0], *a_whose))
        elif step.kind in ('write', 'outside', 'copy', 'link'):
            # A file opened for writing and not written is the usual case (the
            # atomic writers ask first whether they may). One changed in the
            # last seconds could have the same size and time by chance.
            same = there == a_now and there != _NONE and (
                there[0] != 'file' or time.time() - there[2] / 1e9 > 3)
            out.append((a, there, *(a_whose if same else (None, None))))
        elif step.kind == 'mkdir':
            if a_now == _NONE and there != _NONE:
                out.append((a, there, None, None))
    return out


class _Change:
    """The files one command touched, whether read back from its log or being
    written now."""

    def __init__(self, places: _Places | None) -> None:
        self.places = places
        self.items: list[_Item] = []
        self.by_key: dict[tuple[str, str], _Item] = {}
        self.waiting: dict[int, _Step] = {}   # announced, not yet judged
        self.path: Path | None = None         # its log

    def key(self, base: str, rel: str) -> tuple[str, str]:
        return base, _fold(rel)

    def original(self, item: _Item) -> _Item | None:
        """The item whose file is at this path, untouched or with other
        keywords."""
        n = item.holds or item.edits
        return self.items[n - 1] if n else None

    def carriers(self) -> dict[int, _Item]:
        """Where each file from before the command is now: {number: item}."""
        return {n: i for i in self.items if (n := i.holds or i.edits) and i.now != _NONE}

    def apply_outcome(self, step: _Step) -> list[tuple]:
        found = _outcome(step)
        for item, now, holds, edits in found:
            item.now, item.holds, item.edits = now, holds, edits
        return found

    def is_changed(self, item: _Item) -> bool:
        """Whether the command left this path other than it found it."""
        if item.was[0] != item.now[0] or item.spelled:
            return True
        return item.was[0] == 'file' and (item.holds != item.n or item.was[3] != item.now[3])

    def changed(self) -> list[_Item]:
        return [i for i in self.items if self.is_changed(i)]

    def as_left(self, item: _Item, there: tuple, careful: bool = False) -> bool:
        """Whether a path is still as the command left it."""
        return _same(item.now, there, item.path, item.sha, careful)

    def as_before(self, item: _Item, there: tuple, careful: bool = False) -> bool:
        """Whether a path is as it was before the command."""
        return _same(item.was, there, item.path, item.kept['sha'] if item.kept else None, careful)

    def aside(self, item: _Item) -> str:
        """Where a photo is kept whole while exiftool is writing into it."""
        return str(self.path.with_suffix(f'.{item.n}.aside'))

    def earlier(self, item: _Item, made_from: str | None = None):
        """The bytes a file held before the command, a piece at a time.
        `made_from` is the file it is now, when only the differences are kept."""
        kept = item.kept
        if 'aside' in kept:
            yield from _read(self.aside(item))
            return
        with open(self.path, 'rb') as fh:
            fh.seek(kept['at'])
            if kept['len'] > _COMPARE_BYTES and not kept['z']:
                yield from _pieces(fh, kept['len'])
                return
            data = fh.read(kept['len'])
        if kept['z']:
            data = zlib.decompress(data)
        if 'pieces' not in kept:
            yield data
            return
        with open(_long(made_from), 'rb') as fh:
            at = 0
            for size, place in kept['pieces']:
                if place < 0:
                    yield data[at:at + size]
                    at += size
                else:
                    fh.seek(place)
                    yield from _pieces(fh, size)


def _same(then: tuple, there: tuple, path: str, sha: str | None, careful: bool = False) -> bool:
    """Whether a path is still as it was seen `then`. A file that was only
    touched (a backup program does that) is still the same file. `careful`
    reads it even when its size and time are the same: some photo programs
    write keywords and put the old time back."""
    if then[0] != there[0] or then[0] != 'file':
        return then[0] == there[0]
    if then[1] != there[1] or (then[3] & stat.S_IWUSR and not there[3] & stat.S_IWUSR):
        return False                          # another size, or made read-only since
    if sha is not None and there[1] <= _COMPARE_BYTES and (careful or then[2] != there[2]):
        return _sha_of(path) == sha
    return abs(then[2] - there[2]) <= 2_000_000_000   # what a USB stick can tell apart


# ── Remembering ───────────────────────────────────────────────────────────────

_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
_WINDOWS_WRITE = 0x40000000 | 0x10000000      # GENERIC_WRITE, GENERIC_ALL

# Python's announcements the recorder listens to: what to do, which of the
# arguments are paths, and which name a folder handle (an announcement with
# one of those says a name inside an open folder; only `shutil.rmtree` does
# that, and it announces the whole folder first).
_WATCHED: dict[str, tuple[str, tuple[int, ...], tuple[int, ...]]] = {
    'open': ('_on_write', (0,), ()),
    'os.truncate': ('_on_write', (0,), ()),
    'sqlite3.connect': ('_on_write', (0,), ()),
    '_winapi.CreateFile': ('_on_write', (0,), ()),
    'shutil.copyfile': ('_on_copy', (0, 1), ()),
    '_winapi.CopyFile2': ('_on_copy', (0, 1), ()),
    'os.rename': ('_on_rename', (0, 1), (2, 3)),
    'os.remove': ('_on_remove', (0,), (1,)),
    'shutil.rmtree': ('_on_rmtree', (0,), (1,)),
    'os.mkdir': ('_on_mkdir', (0,), (2,)),
    'os.rmdir': ('_on_rmdir', (0,), (1,)),
    'os.link': ('_on_link', (1,), (2, 3)),
    'os.symlink': ('_on_link', (1,), (2,)),
    '_winapi.CreateJunction': ('_on_link', (1,), ()),
    'os.chmod': ('_on_times', (0,), (2,)),
    'os.utime': ('_on_times', (0,), (3,)),
}

_recorder: '_Recorder | None' = None          # the change being remembered now
_one_at_a_time = threading.RLock()
_listening = False


def _audit(event: str, args: tuple) -> None:
    """Every announcement Python makes, all day long: get out quickly unless a
    command is being remembered and this is a write."""
    recorder = _recorder
    if recorder is None or event not in _WATCHED:
        return
    if event == 'open':
        if not (isinstance(args[2], int) and args[2] & _WRITE_FLAGS):
            return
    elif event == '_winapi.CreateFile' and not args[1] & _WINDOWS_WRITE:
        return
    recorder.see(event, args)


@contextlib.contextmanager
def recording(words, *, archive_root: str | Path | None = None, line='',
              quiet: bool = False):
    """Remember what the code inside the `with` block changes in the archive.

    `words` is the command as typed, without `fha`; `line` is that command as
    he should read it, when the words are not what he typed (the workbench),
    or a function that says it once the first write is announced.
    A recording inside another is part of the outer one. A command that
    changes nothing leaves nothing behind. `quiet` keeps the one line there
    may be to say (a change too big to keep) for the caller to show, in
    `.notice`."""
    global _recorder
    words = [str(w) for w in words]
    verb = _verb(words)
    if verb in _OWN_RECORDING:
        yield None
        return
    with _one_at_a_time:
        if _recorder is not None:
            yield _recorder
            return
        covered = not (verb in _NOT_COVERED or (verb == 'capture' and any(
            len(w) > 2 and '--ingest'.startswith(w.split('=', 1)[0]) for w in words)))
        recorder = _Recorder(words, archive_root=archive_root, line=line, covered=covered)
        try:
            with _listen(recorder):
                yield recorder
        finally:
            recorder.finish()
            if recorder.notice and not quiet:
                print(recorder.notice, file=sys.stderr, flush=True)


@contextlib.contextmanager
def _listen(recorder: '_Recorder'):
    """Hand Python's announcements to `recorder` for a `with` block."""
    global _recorder, _listening
    if not _listening:
        sys.addaudithook(_audit)              # for good: Python has no way to take one off
        _listening = True
    outside, _lib.outside_write_watcher = _lib.outside_write_watcher, recorder.outside_write
    _recorder = recorder
    try:
        yield
    finally:
        _recorder = None
        _lib.outside_write_watcher = outside


@contextlib.contextmanager
def _no_ctrl_c(*, forget: bool = False):
    """Finish what is inside before listening to Ctrl+C again. One that comes
    meanwhile counts afterwards, unless it is to be forgotten."""
    came = []
    earlier = None
    if threading.current_thread() is threading.main_thread():
        earlier = signal.getsignal(signal.SIGINT)
    if earlier is None:                       # not the thread Ctrl+C goes to
        yield
        return
    signal.signal(signal.SIGINT, lambda *_args: came.append(True))
    try:
        yield
    finally:
        signal.signal(signal.SIGINT, earlier)
    if came and not forget and callable(earlier):
        earlier(signal.SIGINT, None)


def _verb(words: list[str]) -> str:
    """The command's own word, past any `--root PATH` typed before it."""
    skip = False
    for word in words:
        if skip or word.startswith('-'):
            skip = word in ('--root', '--spec-root')
            continue
        return word
    return ''


def _root_in(words: list[str]) -> Path | None:
    """The archive a typed command works on: its `--root` (which argparse also
    takes cut short), else the one it was run in."""
    found = None
    for i, word in enumerate(words):
        name, equals, value = word.partition('=')
        if len(name) > 2 and '--root'.startswith(name):
            given = value if equals else (words[i + 1] if i + 1 < len(words) else '')
            if given and (Path(given) / 'fha.yaml').is_file():
                found = Path(given).resolve()
    return found or find_archive_root()


def _history_numbers(folder: Path) -> list[int]:
    """The numbers of the changes kept, oldest first."""
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    return sorted(int(name[:-7]) for name in names
                  if name.endswith('.change') and name[:-7].isdigit())


class _Log:
    """The file one change is written to, in order, while the command runs.

    Each entry is one line of JSON; a `keep` line is followed by the earlier
    bytes of a file. An entry goes to the disk before the write it describes.
    A line that was cut off is the last thing in the file and is not read."""

    def __init__(self, path: Path, *, number: int | None) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        flags = os.O_CREAT | os.O_EXCL | os.O_RDWR | getattr(os, 'O_BINARY', 0)
        while True:
            self.number = number or (_history_numbers(path.parent) or [0])[-1] + 1
            self.path = path.parent / f'{self.number:06d}{path.suffix}'
            try:
                self.fd = os.open(self.path, flags, 0o600)
                break
            except FileExistsError:
                if number:
                    raise                     # else another command took the number: the next one
        self.size = 0
        self._untidy = False
        self._waited = 0.0
        self._synced = 0.0

    def add(self, entry: dict, body=None, *, sync: bool = False) -> int:
        """Write one entry; returns where its body starts."""
        if self._untidy:                      # the last one broke off (a file he could not read)
            os.ftruncate(self.fd, self.size)
        self._untidy = True
        os.lseek(self.fd, self.size, os.SEEK_SET)
        line = json.dumps(entry, separators=(',', ':')).encode('ascii') + b'\n'
        start = end = self.size + len(line)
        self._write(line)
        if body is not None:
            for piece in body:
                self._write(piece)
                end += len(piece)
            self._write(b'\n')
            end += 1
        if sync and (self._waited < 3 or time.monotonic() - self._synced > 0.25):
            self.sync()
        self.size, self._untidy = end, False
        return start

    def _write(self, data: bytes) -> None:
        left = memoryview(data)
        while left:
            left = left[os.write(self.fd, left):]

    def sync(self) -> None:
        """Have the disk itself hold what was written, so a power cut cannot
        take it. A command that rewrites thousands of records would wait
        minutes for that, so after three seconds of waiting in all, `add` does
        it four times a second instead of at every file."""
        now = time.monotonic()
        os.fsync(self.fd)
        self._synced = time.monotonic()
        self._waited += self._synced - now

    def start_again(self) -> None:
        os.ftruncate(self.fd, 0)
        self.size, self._untidy = 0, False

    def close(self) -> None:
        if self.fd >= 0:
            if self._untidy:
                os.ftruncate(self.fd, self.size)
            os.close(self.fd)
            self.fd = -1

    def remove(self) -> None:
        self.close()
        os.unlink(self.path)
        for folder in (self.path.parent, self.path.parent.parent):
            try:
                os.rmdir(folder)              # only when this made it and nothing else is in it
            except OSError:
                break


class _Recorder(_Change):
    """Watches one command and keeps what it changes, as it was."""

    def __init__(self, words, *, archive_root=None, line='', covered: bool = True,
                 undo_of: int | None = None) -> None:
        super().__init__(None)
        self.words = list(words)
        self.line = line
        self.covered = covered
        self.undo_of = undo_of                # the number of the change this takes back
        self.started = time.time()
        self.notice: str | None = None
        self.log: _Log | None = None
        self.stub: str | None = None          # why the earlier files are not kept
        self.finishing = False                # an undo past the point of being put back
        self.like: str | None = None          # an undo: the version of a file that stays
        self._root = Path(archive_root) if archive_root else None
        self._off = False
        self._elsewhere = False               # it made a file that is not covered
        self._made: set[str] = set()          # files outside that this command made
        self._copies: dict[str, _Item] = {}   # a file -> the copy it made of it
        self._listed: dict[str, dict[str, str]] = {}
        self._writing: set[int] = set()       # items still being written, as far as we know
        self._told: set[int] = set()          # items the log says something happened to
        self._asides: set[str] = set()        # photos kept whole while exiftool is at them
        self._steps = 0
        self._lock = threading.RLock()
        self._inside: set[int] = set()        # threads doing our own reading and writing

    # -- Hearing about a write ------------------------------------------------

    def see(self, event: str, args: tuple) -> None:
        """One write is about to happen. Never raises, except for a Ctrl+C that
        came while this was working: the note is finished first."""
        me = threading.get_ident()
        if me in self._inside:
            return
        with self._lock, _no_ctrl_c():
            self._inside.add(me)
            try:
                self._handle(event, args, me)
            except Exception as e:  # noqa: BLE001 - his command goes on whatever happens here
                self._give_up(f'something went wrong while its earlier files were kept ({e})')
            finally:
                self._inside.discard(me)

    @contextlib.contextmanager
    def outside_write(self, path: str | Path):
        """exiftool runs inside this (`_lib.outside_write`)."""
        self.see('outside', (str(path),))
        try:
            yield
        finally:
            self.see('outside', ())           # it is done: look at the file now

    def _handle(self, event: str, args: tuple, me: int) -> None:
        if self._off:
            return
        if self.places is None:
            root = self._root or _root_in(self.words)
            if root is None:
                self._off = True
                return
            self.places = _Places(root)
        if event == 'outside':
            self._on_outside(args[0], me) if args else self._settle(me)
            return
        method, paths, handles = _WATCHED[event]
        if any(len(args) > i and args[i] not in (-1, None) for i in handles):
            return
        names = []
        for i in paths:
            if isinstance(args[i], int) or args[i] is None:
                return                        # a file already open: its opening was announced
            names.append(os.fsdecode(args[i]))
        if event == 'sqlite3.connect' and (not names[0] or names[0].startswith((':', 'file:'))):
            return                            # in memory, or opened for reading only
        getattr(self, method)(*names, me)

    def _covers(self, path: str) -> tuple[str, str] | None:
        """The name of a file to keep, or None (noting what was made elsewhere)."""
        name = self.places.name_of(path)
        if isinstance(name, tuple) and self.covered:
            return name
        if name is not None:
            self._elsewhere = True
        self._made.add(self.places.full(path))
        return None

    def _on_write(self, path: str, me: int, source: str | None = None) -> None:
        name = self._covers(path)
        if name is None:
            return
        waiting = self.waiting.get(me)
        if (source is None and waiting is not None and waiting.kind == 'copy'
                and self.by_key.get(self.key(*name)) is waiting.pairs[0][0]):
            return                            # the copy just announced, opening its file
        item = self._item(*name)
        self._settle(me, item)
        there = _look(item.path)
        if there == ('folder',):
            return                            # tempfile asking whether it may write here
        self._keep(item, there)
        self._begin(_Step('copy' if source else 'write', [(item, None)], source=source), me)

    def _on_copy(self, source: str, path: str, me: int) -> None:
        self._on_write(path, me, source=self.places.full(source))

    def _on_rename(self, source: str, path: str, me: int) -> None:
        a_name, b_name = self.places.name_of(source), self.places.name_of(path)
        if not (isinstance(a_name, tuple) or isinstance(b_name, tuple)) or not self.covered:
            self._covers(path)
            return
        if not isinstance(b_name, tuple):
            b_name = ('outside', os.path.abspath(path).replace(os.sep, '/'))
        if not isinstance(a_name, tuple):
            if self.places.full(source) in self._made:
                self._on_write(path, me)      # made by this command, then put in place
                return
            a_name = ('outside', os.path.abspath(source).replace(os.sep, '/'))
        a, b = self._item(*a_name), self._item(*b_name)
        self._settle(me, a, b)
        pairs = [(a, b)]
        if _look(a.path) == ('folder',) and a is not b:
            for rel in _all_under(a.path):
                pairs.append((self._item(a_name[0], f'{a_name[1]}/{rel}'),
                              self._item(b_name[0], f'{b_name[1]}/{rel}')))
        elif a is not b:
            self._keep(b, _look(b.path))
        for item, _b in pairs:
            if item.touched or item.holds is None:
                item.now = _look(item.path)
        if a is b:
            leaf = os.path.basename(path)
            a.spelled = None if leaf == a.rel.rsplit('/', 1)[-1] else leaf
        self._begin(_Step('rename', pairs), me)

    def _on_remove(self, path: str, me: int) -> None:
        name = self.places.name_of(path)
        if not isinstance(name, tuple) or not self.covered:
            # A file outside matters only as the end of a move between drives:
            # copied into the archive, and now deleted where it was.
            full = self.places.full(path)
            if full in self._made or full not in self._copies:
                self._covers(path)
                return
            name = ('outside', os.path.abspath(path).replace(os.sep, '/'))
        item = self._item(*name)
        self._settle(me, item)
        there = _look(item.path)
        if there == _NONE:
            return
        copy = self._good_copy(item, there)
        if copy is None:
            self._keep(item, there)
        self._begin(_Step('remove', [(item, copy)]), me)

    def _on_rmtree(self, path: str, me: int) -> None:
        name = self._covers(path)
        if name is None:
            return
        items = [self._item(*name)]
        self._settle(me, *items)
        items += [self._item(name[0], f'{name[1]}/{rel}') for rel in _all_under(items[0].path)]
        for item in items:
            self._keep(item, _look(item.path))
        self._begin(_Step('remove', [(item, None) for item in items]), me)

    def _on_mkdir(self, path: str, me: int) -> None:
        name = self.places.name_of(path)
        if not isinstance(name, tuple) or not self.covered:
            return                            # a folder alone is not a file made for him
        self._settle(me)
        if _look(self.places.path_of(*name)) != _NONE:
            return                            # "make it if it is not there", and it is
        self._begin(_Step('mkdir', [(self._item(*name), None)]), me)

    def _on_rmdir(self, path: str, me: int) -> None:
        name = self.places.name_of(path)
        if isinstance(name, tuple) and self.covered:
            item = self._item(*name)
            self._settle(me, item)
            self._begin(_Step('rmdir', [(item, None)]), me)

    def _on_link(self, path: str, me: int) -> None:
        name = self._covers(path)
        if name is not None:
            item = self._item(*name)
            self._settle(me, item)
            self._begin(_Step('link', [(item, None)]), me)

    def _on_times(self, path: str, me: int) -> None:
        """The mode or the times of a file are about to be set."""
        name = self.places.name_of(path)
        if isinstance(name, tuple) and self.covered:
            item = self._item(*name)
            self._settle(me, item)
            item.touched = True

    def _on_outside(self, path: str, me: int) -> None:
        name = self._covers(path)
        if name is None:
            return
        item = self._item(*name)
        self._settle(me, item)
        self._keep(item, _look(item.path), outside=True)
        self._begin(_Step('outside', [(item, None)]), me)

    def open_log(self) -> None:
        """Start the log of an undo now: its being there, unfinished, is what
        says that an undo was under way."""
        self.places = _Places(self._root)
        self._note({'undo': self.undo_of}, sync=True)

    def past_return(self) -> None:
        """An undo is about to delete files too big to keep a second time: from
        here on one that is cut off is finished, not put back."""
        self.finishing = True
        with self._lock:
            self._inside.add(threading.get_ident())
            try:
                self._note({'finishing': True}, sync=True)
            finally:
                self._inside.discard(threading.get_ident())

    # -- Keeping it ------------------------------------------------------------

    def _item(self, base: str, rel: str) -> _Item:
        """The item for a path, looked at now if this is the first time."""
        key = self.key(base, rel)
        item = self.by_key.get(key)
        if item is not None:
            return item
        path = self.places.path_of(base, rel)
        was = _look(path)
        if was != _NONE and _fold('A') == _fold('a'):
            rel = self._as_on_disk(path, rel)
            path = self.places.path_of(base, rel)
        n = len(self.items) + 1
        item = _Item(n, base, rel, path, was, was, holds=None if was == _NONE else n)
        self._note({'item': n, 'base': base, 'path': rel, 'was': was})
        self.items.append(item)
        self.by_key[key] = item
        return item

    def _as_on_disk(self, path: str, rel: str) -> str:
        """`rel` with its last part spelled as the folder spells it."""
        folder, leaf = os.path.split(path)
        names = self._listed.get(folder)
        if names is None:
            names = self._listed[folder] = {_fold(n): n for n in os.listdir(_long(folder))}
        return rel[:len(rel) - len(leaf)] + names.get(_fold(leaf), leaf)

    def _keep(self, item: _Item, there: tuple, *, outside: bool = False) -> None:
        """What is at this path is about to go. If it is the only place that
        holds a file from before the command, have that file's bytes in the
        log first."""
        owner = self.original(item)
        if owner is None or there[0] != 'file' or self.stub:
            return
        if item.holds:
            if owner.kept or owner.lost:
                return
            if owner is item and there != item.was and not item.touched:
                item.was = item.now = there   # changed by someone else since it was first looked at
                self._note({'was': item.n, 'is': there})
            data, size = _read(item.path, there[1]), there[1]
        else:                                 # made from what is here, so while it is here
            data, size = self.earlier(owner, item.path), owner.kept['size']
        try:
            if outside:
                self._put_aside(owner, data)
            elif self.like and item.holds and size > 65536 and self._put_differences(owner, item):
                pass
            elif self.undo_of is not None and size > _UNDO_KEEPS_BYTES:
                owner.lost = 'it is too big'
            elif self._fits(size):
                self._put_in_log(owner, data, size)
        except OSError as e:
            if e.errno == errno.ENOSPC:
                raise
            owner.lost = f'{item.shown} could not be read ({e.strerror or e})'
        if owner.lost:
            self._note({'lost': owner.n, 'why': owner.lost})

    def _fits(self, size: int) -> bool:
        """Whether there is room for this much more; if not, keep nothing."""
        if self.log.size + size <= KEEP_BYTES:
            return True
        self._give_up('it is too big: the files it changed or deleted come to more than '
                      f'{KEEP_BYTES // (1024 * 1024)} MB')
        return False

    def _put_in_log(self, owner: _Item, data, size: int) -> None:
        """Keep a file whole."""
        if size > _COMPARE_BYTES:             # a piece at a time, as it is
            kept = {'len': size, 'size': size, 'z': 0, 'sha': None}
            body = data
        else:
            whole = b''.join(data)
            packed = zlib.compress(whole, 1) if _squeezes(whole) else whole
            kept = {'len': len(packed), 'size': len(whole), 'z': int(packed is not whole),
                    'sha': hashlib.sha256(whole).hexdigest()}
            body = (packed,)
        owner.kept = {**kept, 'at': self._note({'keep': owner.n, **kept}, body)}

    def _put_aside(self, owner: _Item, data) -> None:
        """Keep a photo whole in a file of its own while exiftool is at it.
        Which of its bytes are worth keeping is only known afterwards."""
        sha, size = hashlib.sha256(), 0
        path = self.aside(owner)
        self._asides.add(path)
        with open(path, 'wb') as fh:
            for piece in data:
                fh.write(piece)
                sha.update(piece)
                size += len(piece)
            fh.flush()
            os.fsync(fh.fileno())
        owner.kept = {'aside': owner.n, 'size': size, 'sha': sha.hexdigest()}
        self._note(owner.kept)

    def _sum_up(self, item: _Item, owner: _Item) -> None:
        """exiftool is done with a photo: keep what it changed, and let go of
        the whole one."""
        path = self.aside(owner)
        if item.holds:                        # it changed nothing
            owner.kept = None
            self._note({'unkept': owner.n})
        else:
            found = _differences(path, item.path)
            size = owner.kept['size']
            if found:
                self._put_pieces(owner, item, *found)
            elif self._fits(size):
                self._put_in_log(owner, _read(path, size), size)
            if item.now[0] == 'file':
                item.sha = _sha_of(item.path)
        if not self.stub:
            self.log.sync()                   # before the whole one goes
        os.unlink(path)
        self._asides.discard(path)

    def _put_differences(self, owner: _Item, item: _Item) -> bool:
        """An undo is about to put a file's earlier version in its place. That
        one stays, so keep only what sets the two apart, if that is little."""
        name = self.places.name_of(self.like)
        found = _differences(item.path, self.like) if isinstance(name, tuple) else None
        if found is None:
            return False
        self._put_pieces(owner, self._item(*name), *found)
        return True

    def _put_pieces(self, owner: _Item, on: _Item, kept: dict, data: bytes) -> None:
        """Keep how to make a file from another version of it."""
        packed = zlib.compress(data)
        kept = {**kept, 'len': len(packed), 'z': 1}
        owner.kept = {**kept, 'at': self._note({'keep': owner.n, 'on': on.n, **kept}, (packed,))}
        on.edits = owner.n

    def _begin(self, step: _Step, me: int) -> None:
        """Say what is about to happen, on the disk, before it does."""
        self._steps += 1
        step.n = self._steps
        items = [i for pair in step.pairs for i in pair if i is not None]
        step.before = {i.n: (i.now, i.holds, i.edits) for i in items}
        self._note({'do': step.kind, 'n': step.n, 'source': step.source,
                    'pairs': [[a.n, b.n if b else 0] for a, b in step.pairs]},
                   sync=step.kind not in ('mkdir', 'rmdir'))
        self.waiting[me] = step

    def _settle(self, me: int, *next_ones: _Item) -> None:
        """Judge the last write this thread announced, now that it is over, and
        look again at files that were still being written. `next_ones` are what
        this thread is about to change: another thread's write to one of those
        is over as well."""
        for n in list(self._writing):
            item = self.items[n - 1]
            there = _look(item.path)
            if there == item.now:
                self._writing.discard(n)      # two looks alike: it is written
            else:
                item.now, item.holds, item.edits, item.sha = there, None, None, None
        for thread, step in list(self.waiting.items()):
            if (thread != me and not any(i in pair for i in next_ones for pair in step.pairs)
                    and (step.kind in ('write', 'outside', 'copy') or not _outcome(step))):
                continue                      # another thread may be in the middle of it
            first = step.pairs[0][0]
            _now, holds, edits = step.before[first.n]
            found = self.apply_outcome(step)
            for item, *_state in found:
                self._told.add(item.n)
                item.sha = None
                self._writing.discard(item.n)
            if step.kind in ('write', 'copy'):
                for item, now, *_whose in found:
                    self._writing.add(item.n)
                    self._is_copy_of(item, step.source if now[0] == 'file' else None)
            elif step.kind == 'rename':
                for a, b in step.pairs:
                    if b is not None and b is not a and a.now == _NONE:
                        self._is_copy_of(b, a.copy_of)
                        a.copy_of = None
            self._note({'done': step.n, 'now': [[i.n, *state] for i, *state in found]})
            del self.waiting[thread]
            owner = self.items[(holds or edits) - 1] if holds or edits else None
            if step.kind == 'outside' and owner is not None and owner.kept:
                self._sum_up(first, owner)

    def _is_copy_of(self, item: _Item, source: str | None) -> None:
        item.copy_of = source
        if source is not None:
            self._copies[source] = item

    def _good_copy(self, item: _Item, there: tuple) -> _Item | None:
        """The copy the command made of this file and has not changed since:
        copying a file to another drive and deleting it is moving it."""
        full = self.places.full(item.path)
        copy = self._copies.get(full)
        if (copy is None or copy.copy_of != full or there[0] != 'file'
                or self.original(item) is None):
            return None
        at = _look(copy.path)
        if at[0] != 'file' or at[1] != there[1]:
            return None
        if at[1] > _COMPARE_BYTES:
            return copy if abs(at[2] - there[2]) < 2_000_000_000 else None
        return copy if _sha_of(copy.path) == _sha_of(item.path) else None

    def _note(self, entry: dict, body=None, *, sync: bool = False) -> int:
        """Write one entry in the log, starting it if this is the first."""
        if self.stub:
            return 0
        if self.log is None:
            folder = self.places.archive_root / '.cache' / HISTORY_FOLDER
            self.log = _Log(folder / ('x.undo' if self.undo_of else 'x.change'),
                            number=self.undo_of)
            self.path = self.log.path
            self.log.add(self._head())
        return self.log.add(entry, body, sync=sync)

    def _head(self) -> dict:
        return {'fha': _FORMAT, 'words': self.words, 'line': self._line(), 'at': self.started,
                'pid': os.getpid(), 'born': process_start_time(os.getpid())}

    def _line(self) -> str:
        line = self.line() if callable(self.line) else self.line
        return line or ' '.join(['fha', *(shell_quote(w) for w in self.words)])

    def _give_up(self, why: str) -> None:
        """Stop keeping earlier files, and give the disk back what they took:
        his command matters more than its undo."""
        if self.stub:
            return
        self.stub = why
        if self.log is not None:
            try:
                self.log.start_again()
                self.log.add({**self._head(), 'stub': why})
            except OSError:
                pass

    # -- When the command has finished -----------------------------------------

    def finish(self, *, whole: bool = True) -> None:
        """Look at every file once more and close the log. A command that
        changed nothing leaves none. `whole=False` is for an undo that failed
        part way: its log stays open-ended, so it can be put back."""
        me = threading.get_ident()
        with self._lock, _no_ctrl_c():
            self._inside.add(me)
            try:
                try:
                    self._finish(whole)
                except Exception as e:  # noqa: BLE001 - the command itself has done its work
                    self._give_up(f'something went wrong while its earlier files were kept ({e})')
                    self.notice = self._notice()
                if self.log is not None:
                    with contextlib.suppress(OSError):
                        self.log.close()
                for path in list(self._asides) if whole or self.stub else ():
                    with contextlib.suppress(OSError):
                        os.unlink(path)
            finally:
                self._inside.discard(me)

    def _finish(self, whole: bool) -> None:
        if self.places is None:
            return
        for thread in list(self.waiting):
            self._settle(thread)
        for item in self.items:
            if item.was == _NONE and item.now == _NONE and item.n not in self._writing:
                continue                      # a temporary file, long gone
            there = _look(item.path)
            if there == item.now:
                continue
            if item.n in self._writing or (item.touched and there[:2] == item.now[:2]):
                item.now = there
            elif item.n in self._told and there[0] == item.now[0] == 'file':
                # Somebody else has written it since the command did. Nothing
                # matches this look, so an undo will leave it alone and say so.
                item.now, item.sha = ('file', -1, 0, 0), None
                if item.holds == item.n:
                    item.holds = None
        for item in self.items:
            if item.now[0] != 'file' or item.holds == item.n or (
                    item.holds and item.now[1] > _COMPARE_MOVED_BYTES):
                continue
            if item.sha is None and _look(item.path) == item.now:
                item.sha = _sha_of(item.path)
            if not item.holds and item.kept and item.sha and item.sha == item.kept['sha']:
                item.holds, item.edits = item.n, None   # written again just as it was
        changed = self.changed()
        if not changed and self.undo_of is None:
            if self.log is not None:
                self.log.remove()
                self.log = None
            self._note_passed_over()
            return
        here = self.carriers()
        gone = [i for i in changed if i.lost and i.n not in here]
        if gone and self.undo_of is None:
            self._give_up(gone[0].lost)
        files = [i for i in changed if 'file' in (i.was[0], i.now[0])
                 and (i.was[0] == 'file' or self.original(i) is None)]
        if self.stub:
            self.notice = self._notice()
            if self.log is None:
                return
            with contextlib.suppress(OSError):
                self.log.add({'end': time.time(), 'files': len(files), 'stub': self.stub})
        elif whole:
            for item in self.items:
                if item.n in self._told or self.is_changed(item):
                    self._note({'final': item.n, 'now': [item.now, item.holds, item.edits],
                                'sha': item.sha, 'spelled': item.spelled})
            self._note({'end': time.time(), 'files': len(files)}, sync=True)
        if self.undo_of is None:
            _tidy(self.log.path.parent, self.log.number)

    def _notice(self) -> str:
        return (f'This change cannot be taken back with `fha undo`, because {self.stub}. '
                'The change itself was made.')

    def _note_passed_over(self) -> None:
        """Remember a command `fha undo` does not cover, when there is a change
        it could be asked to pass over to reach."""
        if not self._elsewhere or self.undo_of is not None:
            return
        folder = self.places.archive_root / '.cache' / HISTORY_FOLDER
        if not _history_numbers(folder):
            return
        path = folder / 'passed-over.json'
        try:
            seen = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            seen = {}
        seen[_verb(self.words)] = {'at': time.time(), 'line': self._line(), 'covered': self.covered}
        temp = path.with_suffix(f'.{os.getpid()}.tmp')
        with contextlib.suppress(OSError):
            temp.write_text(json.dumps(seen), encoding='utf-8')
            os.replace(temp, path)


def _all_under(folder: str) -> list[str]:
    """Every path in a folder, parents first, as said from the folder."""
    top = _long(folder)
    out = []

    def failed(e: OSError) -> None:
        raise e
    for here, dirs, files in os.walk(top, onerror=failed):
        inside = '' if here == top else os.path.relpath(here, top).replace(os.sep, '/') + '/'
        out += [inside + name for name in dirs + files]
    return out


def _read(path: str, size: int | None = None):
    """A file's bytes, a piece at a time: `size` of them, or all."""
    with open(_long(path), 'rb') as fh:
        yield from _pieces(fh, os.fstat(fh.fileno()).st_size if size is None else size)


def _pieces(fh, size: int):
    """The next `size` bytes, a piece at a time; an error if there are fewer."""
    while size:
        piece = fh.read(min(size, 1 << 20))
        if not piece:
            raise OSError('it got shorter while it was being read')
        size -= len(piece)
        yield piece


def _alike(a, i: int, b, j: int, most: int, way: int) -> int:
    """How many bytes are the same after a[i] and b[j] (`way` 1), or before
    them (`way` -1): at most `most`."""
    n, size = 0, 65536
    while n < most:
        size = min(size, most - n)
        x, y = (i + n, j + n) if way > 0 else (i - n - size, j - n - size)
        if a[x:x + size] == b[y:y + size]:
            n += size
        elif size == 1:
            break
        else:
            size //= 2
    return n


def _differences(want: str, have: str) -> tuple[dict, bytes] | None:
    """How to make the file `want` from the file `have`, another version of the
    same photo: pieces of [length, place in `have`], place -1 for bytes that
    are not in it, and those bytes. None when too much of it is different.

    exiftool rewrites the keywords and leaves the picture alone, so nearly all
    of the bytes are the same: at the start, at the end, and in some kinds of
    file in the middle, moved along a little."""
    try:
        with (open(_long(want), 'rb') as a, open(_long(have), 'rb') as b,
              mmap.mmap(a.fileno(), 0, access=mmap.ACCESS_READ) as old,
              mmap.mmap(b.fileno(), 0, access=mmap.ACCESS_READ) as new):
            size, other = len(old), len(new)
            head = _alike(old, 0, new, 0, min(size, other), 1)
            tail = _alike(old, size, new, other, min(size, other) - head, -1)
            pieces = [[head, 0]]
            at = done = head
            end = size - tail
            while end - at > 65536:           # look for the middle of the picture
                place = new.find(old[at:at + 64], head, other - tail)
                if place < 0:
                    at += 4096
                    if at - done > size // 2:
                        return None
                    continue
                back = _alike(old, at, new, place, min(at - done, place), -1)
                run = _alike(old, at, new, place, min(end - at, other - place), 1)
                pieces += [[at - back - done, -1], [back + run, place - back]]
                at = done = at + run
            pieces += [[end - done, -1], [tail, other - tail]]
            pieces = [p for p in pieces if p[0]]
            data, at = [], 0
            for length, place in pieces:
                if place < 0:
                    data.append(old[at:at + length])
                at += length
            left = b''.join(data)
            if len(left) > size // 2:
                return None
            return {'pieces': pieces, 'size': size, 'sha': hashlib.sha256(old).hexdigest()}, left
    except (OSError, ValueError):             # gone, or empty, or on a drive that cannot do this
        return None


def _squeezes(data: bytes) -> bool:
    """Whether compressing is worth it: records yes, photos and PDFs no."""
    if not data:
        return False
    sample = data[:65536]
    return len(zlib.compress(sample, 1)) < len(sample) * 0.9


def _tidy(folder: Path, newest: int) -> None:
    """Drop the oldest changes: past the last KEEP_CHANGES and KEEP_DAYS old,
    and past KEEP_BYTES in all. The newest always stays."""
    files: dict[int, list[Path]] = {}
    for name in os.listdir(folder):
        number = name.split('.', 1)[0]
        if number.isdigit():
            files.setdefault(int(number), []).append(folder / name)
    total = 0
    for place, n in enumerate(sorted(files, reverse=True)):
        size = made = 0
        for path in files[n]:
            with contextlib.suppress(OSError):
                st = path.stat()
                size, made = size + st.st_size, max(made, st.st_mtime)
        old = place >= KEEP_CHANGES and time.time() - made > KEEP_DAYS * 86400
        if n == newest or not (old or total + size > KEEP_BYTES):
            total += size
            continue
        shutil.rmtree(folder / 'earlier' / f'{n:06d}', ignore_errors=True)
        for path in sorted(files[n], key=lambda p: p.suffix == '.change'):   # that one last
            with contextlib.suppress(OSError):
                path.unlink()


# ── Taking back ───────────────────────────────────────────────────────────────

class _Kept(_Change):
    """A change read back from its log in `.cache/undo`."""

    def __init__(self, path: Path, places: _Places) -> None:
        super().__init__(places)
        self.path = path
        self.number = int(path.stem)
        self.head: dict = {}
        self.end: dict | None = None
        self.stub: str | None = None
        self.finishing = False                # an undo past the point of being put back
        self._last_done = 0
        self._read()

    def _read(self) -> None:
        size = self.path.stat().st_size
        with open(self.path, 'rb') as fh:
            for line in iter(fh.readline, b''):
                try:
                    entry = json.loads(line) if line.endswith(b'\n') else None
                except ValueError:
                    entry = None
                at = fh.tell()
                if entry is None or at + entry.get('len', -1) + 1 > size:
                    break                     # the command was cut off while writing this
                self._take(entry, at)
                if 'len' in entry:
                    fh.seek(at + entry['len'] + 1)
        if self.end is None and not _at_work(self.head):
            self._judge_cut_short()
        for item in self.items:
            if item.kept and 'aside' in item.kept and not os.path.exists(self.aside(item)):
                item.kept = None

    def _take(self, entry: dict, at: int) -> None:
        """One line of the log."""
        if 'fha' in entry:
            if entry['fha'] != _FORMAT:
                raise _Refused(f'Change {self.number} was kept by another version of fha, which '
                               'this one cannot read. Nothing was changed.')
            self.head, self.stub = entry, entry.get('stub')
        elif 'item' in entry:
            n, was = entry['item'], tuple(entry['was'])
            item = _Item(n, entry['base'], entry['path'],
                         self.places.path_of(entry['base'], entry['path']), was, was,
                         holds=None if was == _NONE else n)
            self.items[n - 1:n] = [item]
            self.by_key[self.key(item.base, item.rel)] = item
        elif 'was' in entry:
            item = self.items[entry['was'] - 1]
            item.was = item.now = tuple(entry['is'])
        elif 'keep' in entry:
            self.items[entry['keep'] - 1].kept = {**entry, 'at': at}
            if 'on' in entry:
                self.items[entry['on'] - 1].edits = entry['keep']
        elif 'aside' in entry:
            self.items[entry['aside'] - 1].kept = entry
        elif 'unkept' in entry:
            self.items[entry['unkept'] - 1].kept = None
        elif 'lost' in entry:
            self.items[entry['lost'] - 1].lost = entry['why']
        elif 'do' in entry:
            pairs = [(self.items[a - 1], self.items[b - 1] if b else None)
                     for a, b in entry['pairs']]
            step = _Step(entry['do'], pairs, source=entry['source'], n=entry['n'])
            step.before = {i.n: (i.now, i.holds, i.edits) for pair in pairs for i in pair if i}
            self.waiting[step.n] = step
        elif 'done' in entry:
            self.waiting.pop(entry['done'], None)
            self._last_done = entry['done']
            for n, now, holds, edits in entry['now']:
                item = self.items[n - 1]
                item.now, item.holds, item.edits = tuple(now), holds, edits
        elif 'final' in entry:
            item = self.items[entry['final'] - 1]
            now, item.holds, item.edits = entry['now']
            item.now, item.sha, item.spelled = tuple(now), entry['sha'], entry['spelled']
        elif 'finishing' in entry:
            self.finishing = True
        elif 'end' in entry:
            self.end, self.stub = entry, entry.get('stub')

    def _judge_cut_short(self) -> None:
        """The command was cut off: its last write may or may not have
        happened, so look. A file written after it was cut off is somebody
        else's, not this command's."""
        stopped = self.path.stat().st_mtime + 10
        for step in self.waiting.values():
            if step.n > self._last_done:
                self.apply_outcome(step)
        for item in self.items:
            if item.now[0] != 'file' or item.holds:
                continue
            there = _look(item.path)
            if there[0] == 'file' and there[2] / 1e9 <= stopped:
                item.now = there
            elif item.now[2] / 1e9 > stopped:
                item.now = ('file', -1, 0, 0)


def _at_work(head: dict) -> bool:
    """Whether the command that began a log is still running."""
    pid, born = head.get('pid'), head.get('born')
    if not pid_is_running(pid):
        return False
    now = process_start_time(pid)
    return born is None or now is None or abs(now - born) < 2


class _History:
    """The changes kept in `.cache/undo`."""

    def __init__(self, archive_root: str | Path) -> None:
        self.archive_root = Path(archive_root)
        self.folder = self.archive_root / '.cache' / HISTORY_FOLDER
        self.places = _Places(archive_root)
        self.numbers = [n for n in _history_numbers(self.folder) if self.glance(n)]

    def path(self, n: int, ending: str = '.change') -> Path:
        return self.folder / f'{n:06d}{ending}'

    def glance(self, n: int) -> dict | None:
        """A change's first and last lines: enough to list it by."""
        try:
            head, end = _ends(self.path(n))
        except (OSError, ValueError):
            return None                       # gone meanwhile, or cut off before its first line
        out = {**head, **end, 'n': n, 'state': ''}
        if self.undone(n):
            out['state'] = 'taken back'
        elif self.path(n, '.undo').exists() or self.path(n, '.redo').exists():
            out['state'] = 'partly taken back'
        elif out.get('stub'):
            out['state'] = 'cannot be taken back'
        elif not end:
            out['state'] = 'still running' if _at_work(head) else 'cut short'
        return out

    def undone(self, n: int) -> bool:
        """Whether change `n` has been taken back: its undo is finished."""
        try:
            return bool(_ends(self.path(n, '.undo'))[1])
        except (OSError, ValueError):
            return False

    def change(self, n: int, ending: str = '.change') -> _Kept:
        try:
            return _Kept(self.path(n, ending), self.places)
        except (LookupError, TypeError, ValueError, AttributeError) as e:
            raise _Refused(f'What was kept of change {n} is damaged, so it cannot be used. '
                           'Nothing was changed.') from e

    def last(self) -> int | None:
        """The change `fha undo` takes back: one whose undo was cut off part
        way, else the newest that still stands."""
        standing = [n for n in self.numbers if not self.undone(n)]
        partly = [n for n in standing
                  if self.path(n, '.undo').exists() or self.path(n, '.redo').exists()]
        return max(partly or standing, default=None)

    def last_undone(self) -> int | None:
        """The change `fha undo --redo` puts back: the last one taken back."""
        partly = [n for n in self.numbers if self.path(n, '.redo').exists()]
        undone = [n for n in self.numbers if self.undone(n)]
        return max(partly, default=None) or max(
            undone, default=None, key=lambda n: _ends(self.path(n, '.undo'))[0]['at'])

    def newer_than(self, change: _Kept) -> list[_Kept]:
        """Every change that still stands and was made after this one, or
        while it was being made."""
        out = []
        for n in self.numbers:
            entry = self.glance(n)
            if n != change.number and entry and entry['state'] != 'taken back' and (
                    entry.get('end', time.time()) > change.head['at']):
                with contextlib.suppress(_Refused):
                    out.append(self.change(n))
        return out

    def passed_over(self, since: float) -> list[dict]:
        """Commands since then that `fha undo` does not cover."""
        try:
            seen = json.loads((self.folder / 'passed-over.json').read_text(encoding='utf-8'))
            return sorted((e for e in seen.values() if e['at'] > since), key=lambda e: e['at'])
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return []


def _ends(path: Path) -> tuple[dict, dict]:
    """The first line of a log, and its last one if that is its end."""
    with open(path, 'rb') as fh:
        head = json.loads(fh.readline())
        if not isinstance(head, dict) or not {'at', 'line', 'words'} <= head.keys():
            raise ValueError('not a log')
        fh.seek(max(0, os.fstat(fh.fileno()).st_size - 4096))
        try:
            end = json.loads(fh.read().rstrip(b'\n').rsplit(b'\n', 1)[-1])
        except ValueError:
            end = {}
    return head, end if isinstance(end, dict) and 'end' in end else {}


# What happens to a file, as he reads it before he says yes: for an undo, and
# for putting an undone change back.
_WORDS = {
    'text': ('Put back the earlier text of', 'Change the text again of'),
    'photo': ('Put back the earlier keywords and caption of',
              'Change the keywords and caption again of'),
    'file': ('Put back the earlier', 'Change again'),
    'name': ('Put back the earlier name of', 'Change the name again of'),
    'move': ('Move back', 'Move again'),
    'bring': ('Bring back, because this command deleted them', 'Delete again'),
    'delete': ('Delete, because this command made them', 'Bring back, because this command made them'),
    'make': ('Put back these folders', 'Remove these folders again'),
    'empty': ('Remove these folders', 'Make these folders again'),
}
_TEXT_SUFFIXES = ('.md', '.yaml', '.yml', '.txt', '.css', '.json')


def _describe(change: _Change, redo: bool = False) -> list[tuple[str, list[str]]]:
    """What taking a change back (or putting it back again) does to each file:
    [(a heading, the files)]. Told from the change alone, so it reads the same
    however often it is started."""
    out: dict[str, list[str]] = {}
    changed = change.changed()
    carriers = change.carriers()
    moved = {_fold(k.path): _fold(own.path) for k in changed    # folders: new place -> old place
             if k.now == ('folder',) and (own := change.original(k)) and own is not k}
    holding = collections.Counter(folder for i in changed if i.now[0] == 'file'
                                  for folder in _above(_fold(i.path)))
    above_a_change = {folder for i in changed for folder in _above(_fold(i.path))}

    def say(key: str, what: str) -> None:
        out.setdefault(_WORDS[key][redo], []).append(what)

    def say_move(k: _Item, own: _Item, note: str) -> None:
        src, dst = (own, k) if redo else (k, own)
        slash = '/' if k.now == ('folder',) else ''
        say('move', f'{src.shown}{slash}  to  {dst.shown}{slash}{note}')

    def carried(k: _Item, own: _Item) -> bool:
        """Whether a file only came along in a folder that was moved."""
        path, home = _fold(k.path), _fold(own.path)
        return any(folder in moved and home == moved[folder] + path[len(folder):]
                   for folder in _above(path))
    for k in changed:
        own = change.original(k)
        if _fold(k.path) in moved and not carried(k, own):
            inside = holding[_fold(k.path)]
            say_move(k, own, f'  ({_count(inside, "file")})' if inside else '')
    # A record written in one folder and deleted from another has moved, as he
    # sees it.
    gone = {os.path.basename(i.path): i for i in changed
            if i.was[0] == 'file' and i.now == _NONE and i.n not in carriers}
    rewritten = {i.n: before for i in changed if i.was == _NONE and i.now[0] == 'file'
                 and change.original(i) is None
                 and (before := gone.get(os.path.basename(i.path)))}
    for item in changed:
        if item.n in rewritten:
            say_move(item, rewritten[item.n], '  (with the text it had then)' if redo else
                     '  (with the text it had before)')
            continue
        if item in rewritten.values():
            continue
        own = change.original(item)
        if item.now[0] == 'file' and own is not None and own is not item:
            if not carried(item, own):
                say_move(item, own, '' if item.holds else
                         '  (with the keywords and caption it had then)' if redo else
                         '  (with the keywords and caption it had before)')
            elif item.edits:
                say('photo', own.shown)
        if item.was[0] == 'file':
            if own is item:
                say('photo' if item.edits else 'name' if item.spelled else 'file', item.shown)
            elif item.n not in carriers:
                text = item.rel.lower().endswith(_TEXT_SUFFIXES)
                say('bring' if item.now == _NONE else 'text' if text else 'file', item.shown)
        elif item.was == _NONE and item.now[0] == 'file' and own is None:
            say('delete', item.shown)
        elif 'folder' in (item.was[0], item.now[0]) and item.was[0] != item.now[0]:
            if item.n in carriers or own is not None or _fold(item.path) in above_a_change:
                continue                      # said already, or plain from the files in it
            say('make' if item.was[0] == 'folder' else 'empty', f'{item.shown}/')
    return list(out.items())


@dataclasses.dataclass
class _Plan:
    """What is left to do to put one change back, worked out from the disk as
    it is now. A step is ('folder', from, to), ('make', folder), ('write',
    path, what is there, item, the version it is made from), ('move', from,
    to, what is there, what is at the other end) or ('delete', path, what is
    there)."""
    change: _Change
    steps: list = dataclasses.field(default_factory=list)
    last: list = dataclasses.field(default_factory=list)      # after these there is no way back
    tidy: list = dataclasses.field(default_factory=list)      # dates, modes, and folders left empty
    conflicts: list = dataclasses.field(default_factory=list) # (item, what is there now)
    missing: list = dataclasses.field(default_factory=list)   # folders on a drive that is not there
    staying: list = dataclasses.field(default_factory=list)   # folders that hold other files now


def _depth(item: _Item) -> int:
    return item.rel.count('/')


class _Spot:
    """A file or folder in the plan's own picture of the disk: moving a folder
    in it takes everything inside along, however much that is."""
    __slots__ = ('name', 'within', 'inside')

    def __init__(self, name: str = '', within: '_Spot | None' = None) -> None:
        self.name, self.within = name, within
        self.inside: dict[str, _Spot] = {}

    @property
    def path(self) -> str:
        names, spot = [], self
        while spot.within is not None:
            names.append(spot.name)
            spot = spot.within
        return os.path.join(*reversed(names))

    def find(self, path: str, make: bool = False) -> '_Spot | None':
        """What is at a path, looked for from the top."""
        spot = self
        for name in Path(path).parts:
            below = spot.inside.get(_fold(name))
            if below is None:
                if not make:
                    return None
                below = spot.inside[_fold(name)] = _Spot(name, spot)
            spot = below
        return spot

    def move(self, spot: '_Spot', path: str) -> None:
        del spot.within.inside[_fold(spot.name)]
        folder, spot.name = os.path.split(path)
        spot.within = self.find(folder, make=True)
        spot.within.inside[_fold(spot.name)] = spot


def _at_home(path: str, home: str) -> bool:
    """Whether a path is the one meant, the case of its own name included."""
    return _fold(path) == _fold(home) and os.path.basename(path) == os.path.basename(home)


def _above(path: str):
    """Every folder a path is in (as `_fold` spells them), the nearest first."""
    while path := path.rpartition('/')[0]:
        yield path


def _plan_folders(plan: '_Plan', disk: _Spot, homes: dict[str, tuple[_Item, _Spot]]) -> None:
    """Move whole folders back where that can be done, taking along what he
    has put in them since. `homes` says which: {its old path: (its item, where
    it is now)}, and is left holding the ones that cannot be: another folder
    has the old place now, so their files go home one by one."""
    moving = True
    while moving:
        moving = False
        for old, (own, spot) in sorted(homes.items(), key=lambda home: _depth(home[1][0])):
            src, dst = spot.path, own.path
            if (disk.find(dst) not in (None, spot) or _below(dst, src) is not None
                    or any(folder in homes for folder in _above(old))):
                continue
            if not _at_home(src, dst):
                plan.steps.append(('folder', src, dst))
                disk.move(spot, dst)
            del homes[old]
            moving = True


def _plan(change: _Change, careful: bool = False) -> _Plan:
    """Work out how to put a change back, from what is on the disk now.

    Every file from before the change is somewhere: at home, or where the
    command moved it, as it was or with other keywords in it, or only in the
    log. So find each of them first, then say how it gets home. That way it
    does not matter how far an earlier try came."""
    plan = _Plan(change)
    changed = change.changed()
    plan.missing = sorted({top for i in changed if (top := change.places.missing(i.base))})
    if plan.missing:
        return plan
    carriers = change.carriers()
    found: dict[int, tuple] = {}              # a path -> (what is there, whose file, other keywords?)
    for item in changed:
        there = _look(item.path)
        kinds = {item.was[0], item.now[0]}
        own, k = change.original(item), carriers.get(item.n)
        if 'link' in kinds or {'file', 'folder'} <= kinds:
            plan.conflicts.append((item, ('link',)))
        elif change.as_left(item, there, careful):
            found[item.n] = there, item.holds or item.edits, bool(item.edits)
        elif change.as_before(item, there, careful):
            found[item.n] = there, None if there == _NONE else item.n, False
        elif k is not None and k.edits and _same(k.now, there, item.path, k.sha, careful):
            found[item.n] = there, item.n, True          # home, its earlier keywords not back yet
        elif item.edits and own.kept and _same(own.was, there, item.path, own.kept['sha'], careful):
            found[item.n] = there, item.edits, False     # its earlier keywords back, not home yet
        else:
            plan.conflicts.append((item, there))
    where: dict[int, _Item] = {}              # a file from before -> the path it is at now
    for item in changed:
        n = found[item.n][1] if item.n in found else None
        if n and (n not in where or n == item.n):
            where[n] = item
    trouble = {item.n for item, _there in plan.conflicts}
    for item in changed:
        k = carriers.get(item.n, item)
        if (item.was[0] == 'file' and item.n not in where and not item.kept
                and not trouble & {item.n, k.n}):
            trouble.add(k.n)
            plan.conflicts.append((k, _look(k.path)))    # moved by the command, deleted since
    if plan.conflicts:
        return plan

    disk = _Spot()
    spots: dict[int, _Spot] = {}
    for item in changed:
        if found[item.n][0] != _NONE:
            spots[item.n] = disk.find(item.path, make=True)
            if item.spelled:
                spots[item.n].name = item.spelled
    homes = {_fold(own.path): (own, spots[k.n]) for n, k in where.items()
             if found[k.n][0] == ('folder',) and (own := change.items[n - 1])}
    for own, _spot in homes.values():
        if _look(own.path) != _NONE:
            disk.find(own.path, make=True)    # a new folder with the old name, perhaps
    _plan_folders(plan, disk, homes)
    file_by_file = {own.n for own, _spot in homes.values()}
    for item in sorted(changed, key=_depth):
        if item.was == ('folder',) and (item.n not in where or item.n in file_by_file):
            plan.steps.append(('make', item.path))

    def at(item: _Item) -> str:
        """Where the thing at a path is, once those folders have moved."""
        return spots[item.n].path

    # Now the files, wherever they are once those folders are back.
    files = {_fold(at(i)): i for i in changed if found[i.n][0][0] == 'file'}
    moves = []
    for n, k in where.items():
        there, _n, edited = found[k.n]
        if there[0] != 'file':
            continue
        src, own = at(k), change.items[n - 1]
        if edited:
            plan.steps.append(('write', src, there, own, src))
            there = own.was
        elif there[2:] != own.was[2:]:
            plan.tidy.append(('as', own.path, own.was))
        if not _at_home(src, own.path):
            moves.append((src, own.path, there))
    leaving = {_fold(src) for src, _dst, _there in moves}
    late: set[str] = set()                    # places that are only free after the last steps

    def add(step: tuple, path: str) -> bool:
        """Add a step that writes over or deletes what is at a path. A file
        too big to be kept a second time goes last, when nothing that can
        fail comes after it; so does whatever has to wait for one of those."""
        gone = None if _fold(path) in leaving else files.get(_fold(path))
        big = gone is not None and found[gone.n][1] is None and (
            found[gone.n][0][1] > _UNDO_KEEPS_BYTES)
        (plan.last if big or _fold(path) in late else plan.steps).append(step)
        return big or _fold(path) in late

    def is_at(path: str) -> tuple:
        """What will be at a path when a file is put there."""
        gone = None if _fold(path) in leaving else files.get(_fold(path))
        return _NONE if gone is None else found[gone.n][0]

    # No file may land on another that has yet to go home; two that swapped
    # places go by way of a spare name.
    while moves:
        taken = {_fold(src) for src, _dst, _there in moves}
        waiting = []
        for src, dst, there in moves:
            if _fold(dst) in taken and _fold(dst) != _fold(src):
                waiting.append((src, dst, there))
            elif add(('move', src, dst, there, is_at(dst)), dst):
                late.add(_fold(src))
        if len(waiting) == len(moves):
            src, dst, there = moves[0]
            spare = f'{src}.fha-undo'
            plan.steps.append(('move', src, spare, there, _NONE))
            waiting[0] = (spare, dst, there)
        moves = waiting
    filled = {_fold(step[2]) for step in plan.steps + plan.last if step[0] == 'move'}
    for item in changed:
        if item.was[0] == 'file' and item.n not in where:
            add(('write', item.path, is_at(item.path), item, None), item.path)
            filled.add(_fold(item.path))
    for path, item in files.items():          # what the command made, wherever that is now
        if where.get(found[item.n][1]) is not item and path not in filled:
            add(('delete', at(item), found[item.n][0]), at(item))

    going = {_fold(i.path) for i in changed if i.was == _NONE and found[i.n][0] != _NONE}
    for item in sorted(changed, key=_depth, reverse=True):
        whose = found[item.n][1]
        if item.was != _NONE or found[item.n][0] != ('folder',) or (
                where.get(whose) is item and whose not in file_by_file):
            continue
        if all(_fold(os.path.join(item.path, name)) in going for name in _names_in(item.path)):
            plan.tidy.append(('empty', at(item), item))
        else:
            going.discard(_fold(item.path))
            plan.staying.append(item)
    return plan


def _names_in(folder: str) -> list[str]:
    try:
        return os.listdir(_long(folder))
    except OSError:
        return []


def _count(n: int, what: str) -> str:
    return f'{n:,} {what}' + ('' if n == 1 else 's')


# ── Doing it ──────────────────────────────────────────────────────────────────

class _Changed(Exception):
    """A file is not as it was a moment ago."""


def _patiently(func, *paths: str) -> None:
    """Do one thing to a file, waiting out a program that has it open for a
    moment (`_lib.replace_with_retry` says why Windows needs that)."""
    for attempt in range(1, _lib.REPLACE_RETRY_ATTEMPTS + 1):
        try:
            func(*(_long(p) for p in paths))
            return
        except PermissionError:
            if os.name != 'nt' or attempt == _lib.REPLACE_RETRY_ATTEMPTS:
                raise
            time.sleep(_lib.REPLACE_RETRY_DELAY_SECONDS)


def _unlock(path: str) -> None:
    """Windows will not delete or replace a file marked read-only."""
    st = _look(path)
    if os.name == 'nt' and st[0] == 'file' and not st[3] & stat.S_IWUSR:
        os.chmod(_long(path), st[3] | stat.S_IWUSR)


def _carry_out(plan: _Plan, recorder: '_Recorder | None' = None) -> list[str]:
    """Do what the plan says, looking at each file again just before it is
    touched. Returns the folders that had to stay."""
    for step in plan.steps:
        _do(plan.change, step, recorder)
    if plan.last:
        if recorder is not None:
            recorder.past_return()
        for step in plan.last:
            _do(plan.change, step, recorder)
    stayed = [f'{i.shown}/' for i in plan.staying]
    for what, path, how in plan.tidy:
        if what == 'as':
            _unlock(path)
            os.utime(_long(path), ns=(how[2], how[2]))
            os.chmod(_long(path), how[3])
        else:
            try:
                _patiently(os.rmdir, path)
            except OSError:
                if _look(path) != _NONE:
                    stayed.append(f'{how.shown}/')
    return stayed


def _do(change: _Change, step: tuple, recorder: '_Recorder | None') -> None:
    """One step of a plan (`_Plan` says what they are)."""
    what, path, *rest = step
    if what == 'folder':
        if _fold(path) != _fold(rest[0]) and _look(rest[0]) != _NONE:
            raise _Changed(f'there is a folder {rest[0]} again')
        os.makedirs(_long(os.path.dirname(rest[0])), exist_ok=True)
        _patiently(os.rename, path, rest[0])
    elif what == 'make':
        os.makedirs(_long(path), exist_ok=True)
    elif what == 'write':
        there, item, made_from = rest
        _check(path, there)
        _unlock(path)
        _write_back(change, item, path, made_from, recorder)
    elif what == 'move':
        dst, there, there_too = rest
        _check(path, there)
        if _fold(path) != _fold(dst):
            _check(dst, there_too)
            _unlock(dst)
        os.makedirs(_long(os.path.dirname(dst)), exist_ok=True)
        _move(path, dst)
    elif what == 'delete':
        _check(path, rest[0])
        _unlock(path)
        _patiently(os.remove, path)


def _check(path: str, there: tuple) -> None:
    """Stop if a file is not what it was when the plan was made."""
    if not _same(there, _look(path), path, None):
        raise _Changed(f'{path} has just changed')


def _move(src: str, dst: str) -> None:
    try:
        _patiently(os.replace, src, dst)
    except OSError as e:
        if e.errno != errno.EXDEV:
            raise
        # Two drives: copy it, look at the copy, and only then let go of it.
        spare = os.path.join(os.path.dirname(dst), '.fha-undo-copy.tmp')
        shutil.copy2(_long(src), _long(spare))
        if _look(spare)[:2] != _look(src)[:2]:
            raise OSError(errno.EIO, 'the copy came out different', dst) from None
        _patiently(os.replace, spare, dst)
        _unlock(src)
        _patiently(os.remove, src)


def _write_back(change: _Change, item: _Item, path: str, made_from: str | None,
                recorder: '_Recorder | None') -> None:
    """Put a file's earlier bytes back, whole or not at all, with the date and
    mode it had, so whatever compares dates sees the file it knew."""
    folder = os.path.dirname(path)
    os.makedirs(_long(folder), exist_ok=True)
    spare = os.path.join(folder, f'.fha-undo-{item.n}.tmp')
    sha = hashlib.sha256()
    try:
        with open(_long(spare), 'wb') as fh:
            for piece in change.earlier(item, made_from):
                fh.write(piece)
                sha.update(piece)
            fh.flush()
            os.fsync(fh.fileno())
        if item.kept['sha'] not in (None, sha.hexdigest()):
            raise _Changed(f'the earlier {path} did not come out as it was')
        os.utime(_long(spare), ns=(item.was[2], item.was[2]))
        os.chmod(_long(spare), item.was[3])
        if recorder is not None:
            recorder.like = spare
        _patiently(os.replace, spare, path)
    except BaseException:
        with contextlib.suppress(OSError):
            _unlock(spare)
            os.unlink(_long(spare))
        raise
    finally:
        if recorder is not None:
            recorder.like = None


# ── Whether it may be done ────────────────────────────────────────────────────

class _Refused(Exception):
    """The plain reason an undo does not start. Nothing has been changed."""


class _Nothing(_Refused):
    """There is nothing to take back, or to put back again."""


class _Failed(Exception):
    """An undo that stopped part way, and what became of the files."""


def _number(entry: dict) -> str:
    return f'{fha_launcher()} undo {entry["n"]}'


def _refuse_conflicts(history: _History, plan: _Plan, *, redo: bool, copies: bool) -> None:
    """Stop when a file is not as the command left it, saying which newer
    change to take back first, or that somebody changed it by hand."""
    word = 'put back again' if redo else 'taken back'
    if plan.missing:
        raise _Refused(f'This change cannot be {word} now, because this folder is not there: '
                       + ', '.join(plan.missing) + '. Is its drive plugged in?')
    if not plan.conflicts:
        return
    change = plan.change
    newer = history.newer_than(change)
    by_change: dict[int, list[str]] = {}
    by_hand = []
    for item, there in plan.conflicts:
        whose = [c.number for c in newer
                 if (other := c.by_key.get(c.key(item.base, item.rel))) and c.is_changed(other)]
        if whose:
            by_change.setdefault(max(whose), []).append(item.shown)
        else:
            by_hand.append((item, there))
    out = [f'This change cannot be {word}, because files it touched have been changed since.']
    if by_change:
        out.append('A newer fha command changed them. Take that back first'
                   + (', the newest first:' if len(by_change) > 1 else ':'))
        for n in sorted(by_change, reverse=True):
            entry = history.glance(n)
            out.append(f'  {_number(entry)}    ({_cut(entry["line"], 60)}: {_some(by_change[n])})')
    if by_hand:
        out.append('Somebody changed these by hand or with another program, and that is left alone:')
        for item, there in by_hand:
            out.append(f'  {item.shown}{_since(item, there)}')
            copy = _earlier_copy(history, change, item) if copies and not redo else None
            if copy:
                out.append(f'    as it was before the command: {copy}')
    out.append('Nothing was changed.')
    raise _Refused('\n'.join(out))


def _since(item: _Item, there: tuple) -> str:
    """What happened to a file since the command, in a few words."""
    if there == ('link',):
        return '  (a link, which cannot be put back)'
    if there == _NONE:
        return '  (deleted or moved)' if item.now != _NONE else '  (its earlier text was not kept)'
    if item.now == _NONE:
        return '  (there is a new file with that name)'
    return ''


def _earlier_copy(history: _History, change: _Change, item: _Item) -> str | None:
    """Write out the text a file had before the command, for him to copy from
    by hand, and say where it is."""
    if item.was[0] != 'file' or not item.kept or 'pieces' in item.kept or item.base == 'outside':
        return None
    path = history.folder / 'earlier' / f'{change.number:06d}' / item.base / item.rel
    try:
        os.makedirs(_long(str(path.parent)), exist_ok=True)
        with open(_long(str(path)), 'wb') as fh:
            for piece in change.earlier(item):
                fh.write(piece)
    except (OSError, zlib.error):
        return None
    return path.relative_to(history.archive_root).as_posix()


# A line that gives something its id: a record's own `id:`, a claim's, a place's.
_ID_LINE_RE = re.compile(
    r'^[ \t]*(?:-[ \t]+)?id:[ \t]*["\']?([pscleh]-[0-9a-hjkmnp-tv-z]{10})\b', re.I | re.M)
_NAME_LINE_RE = re.compile(r'^(?:name|title):[ \t]*["\']?(.+?)["\']?[ \t]*$', re.M)
_RECORD_SUFFIXES = ('.md', '.yaml', '.yml')


def _refuse_named_since(history: _History, change: _Change) -> None:
    """Stop when a record the command made is named by another record now:
    taking it back would leave that record pointing at nothing."""
    made: dict[str, str] = {}                 # id -> how he knows it
    before = set()
    for item in change.changed():
        if not item.rel.lower().endswith(_RECORD_SUFFIXES):
            continue
        if item.now[0] == 'file' and item.holds is None and item.edits is None:
            text = _text_of(_read(item.path))
            names = _NAME_LINE_RE.search(text)
            for i, m in enumerate(_ID_LINE_RE.finditer(text)):
                rid = m.group(1).lower()
                made[rid] = f'{names.group(1)} ({rid})' if names and not i else rid
        if item.kept and 'pieces' not in item.kept:
            before |= {m.lower() for m in _ID_LINE_RE.findall(_text_of(change.earlier(item)))}
    made = {rid: name for rid, name in made.items() if rid not in before}
    if not made:
        return
    any_of = re.compile(r'\b(?:' + '|'.join(made) + r')\b', re.I)
    newer = history.newer_than(change)
    done = change.end['end'] if change.end else change.path.stat().st_mtime
    named = []
    for rel, path in _records_since(history.archive_root, done):
        item = change.by_key.get(change.key('', rel))
        if item is not None and change.is_changed(item):
            continue
        text = _text_of(_read(path))
        found = {m.lower() for m in any_of.findall(text)}
        if not found or is_generated_text(text):
            continue
        since = [(c, other) for c in newer
                 if (other := c.by_key.get(c.key('', rel))) and c.is_changed(other)]
        if since:
            # Named there already when the command ended (`fha stubs` makes the
            # record for a name that is waiting for one): no obstacle.
            c, other = since[0]
            if (other.kept and 'pieces' not in other.kept and not _since_then(other.was[2], done)
                    and any_of.search(_text_of(c.earlier(other)))):
                continue
        named.append((rel, sorted(made[rid] for rid in found),
                      max((c.number for c, _other in since), default=None)))
    if not named:
        return
    out = ['This change cannot be taken back, because it made records that other records name now:']
    for rel, names, _n in named[:_LONG_LIST]:
        out.append(f'  {rel} names {", ".join(names)}')
    if len(named) > _LONG_LIST:
        out.append(f'  and {_count(len(named) - _LONG_LIST, "more record")}')
    numbers = sorted({n for _rel, _names, n in named if n}, reverse=True)
    if numbers:
        out.append('Take back the newer changes that did that first'
                   + (', the newest first:' if len(numbers) > 1 else ':'))
        for n in numbers:
            entry = history.glance(n)
            out.append(f'  {_number(entry)}    ({_cut(entry["line"], 60)})')
    else:
        out.append('Take those mentions out first, then run this again.')
    out.append('Nothing was changed.')
    raise _Refused('\n'.join(out))


def _text_of(data) -> str:
    return b''.join(data).decode('utf-8', 'replace')


def _since_then(mtime_ns: int, at: float) -> bool:
    """Whether a file was written after a moment. The clock files are dated by
    ticks a little behind, and a USB stick may round to two seconds."""
    return mtime_ns / 1e9 >= at - (0.05 if mtime_ns % 1_000_000_000 else 2)


def _records_since(archive_root: Path, at: float):
    """The record files written since then: (name in the archive, path)."""
    waiting = [archive_root]
    while waiting:
        folder = waiting.pop()
        try:
            entries = list(os.scandir(_long(str(folder))))
        except OSError:
            continue
        for entry in entries:
            path = folder / entry.name
            if entry.is_dir(follow_symlinks=False):
                if folder != archive_root or entry.name.lower() not in _NOT_KEPT | {
                        'photos', 'tools', 'docs'}:
                    waiting.append(path)
            elif (entry.name.lower().endswith(_RECORD_SUFFIXES)
                    and _since_then(entry.stat(follow_symlinks=False).st_mtime_ns, at)):
                yield path.relative_to(archive_root).as_posix(), _long(str(path))


def _refuse_open_files(plan: _Plan) -> None:
    """Stop when another program has one of the files open. Windows would
    refuse to replace it half way through; a rename to its own name asks."""
    if os.name != 'nt':
        return
    paths = [step[1] for step in plan.steps + plan.last if step[0] in ('move', 'delete', 'write')]
    busy = []
    for path in paths:
        if _look(path)[0] == 'file':
            try:
                name = os.path.realpath(_long(path))      # spelled as it is, or this would respell it
                _patiently(os.rename, name, name)
            except PermissionError:
                busy.append(path)
            except OSError:
                pass                          # the undo itself will say what is wrong
    if busy:
        raise _Refused('Another program has a file open that this has to put back: '
                       + ', '.join(busy) + '. Close it there, then run this again. '
                       'Nothing was changed.')


# ── The engine ────────────────────────────────────────────────────────────────

_LONG_LIST = 30                               # files named under one heading


def _when(at: float) -> str:
    """'today at 15:04', 'yesterday at 15:04' or '2026-12-20 at 15:04'."""
    when = datetime.datetime.fromtimestamp(at)
    days = (datetime.date.today() - when.date()).days
    day = {0: 'today', 1: 'yesterday'}.get(days, f'{when:%Y-%m-%d}')
    return f'{day} at {when:%H:%M}'


def _cut(text: str, length: int) -> str:
    text = ' '.join(text.split())
    return text if len(text) <= length else text[:length - 1].rstrip() + '…'


def _some(names: list[str]) -> str:
    return ', '.join(names[:3]) + (f' and {len(names) - 3} more' if len(names) > 3 else '')


# Said here where a command's own line of help cannot be found (it has a parser
# of its own, or reads its second word itself) or is not in plain words.
_PLAIN = {
    'claim new': 'Write down a new claim in a source record.',
    'confirm merge': 'Make two records of one person into one.',
    'convert-mining': 'Bring an old research export into the archive.',
    'gedcom import': 'Bring a tree from another genealogy program into the archive.',
    'process refile': 'Move a filed scan or photo to the other folder.',
    'site hide': 'Leave a part off a page of the family site.',
    'site home': 'Write the words on the home page of the family site.',
    'site look': 'Change how the family site looks.',
    'site set': 'Change a setting of the family site.',
    'site unhide': 'Put a part back on a page of the family site.',
    'site unset': 'Put a setting of the family site back to what it is by itself.',
    'views brackets': 'File people in the couple folders, or put the names on those folders right.',
}


def _in_plain_words(line: str) -> str:
    """The command's own line of help: what it does, for somebody who does not
    read command lines."""
    first, *words = line.split()
    if first != 'fha':                        # a file dropped on the workbench's inbox
        return ''
    try:
        verb = _verb(words)
        rest = words[words.index(verb):]
        said = _PLAIN.get(' '.join(rest[:2])) or _PLAIN.get(verb)
        if said:
            return said
        import fha                            # the dispatcher holds every command's parser
        parser, said = fha.build_full_parser(verb), ''
        while True:
            sub = next((a for a in parser._actions
                        if isinstance(a, argparse._SubParsersAction)), None)
            word = next((w for w in rest if sub and w in sub.choices), None)
            if word is None:
                return said
            said = next((c.help for c in sub._choices_actions if c.dest == word), '') or said
            rest = rest[rest.index(word) + 1:]
            parser = sub.choices[word]
    except Exception:  # noqa: BLE001 - the command line itself is shown in any case
        return ''


def run_list(archive_root: str | Path, limit: int = 20) -> Result:
    """The last changes, newest first."""
    history = _History(archive_root)
    result = Result()
    result.data['changes'] = [history.glance(n) for n in reversed(history.numbers[-limit:])]
    result.data['older'] = max(0, len(history.numbers) - limit)
    return result


def _choose(history: _History, number: int | None, redo: bool) -> int:
    """The change asked for, or the reason there is none to take back."""
    if redo:
        n = history.last_undone() if number is None else number
        if n is None:
            raise _Nothing('Nothing has been taken back, so there is nothing to put back again.')
    else:
        n = history.last() if number is None else number
        if n is None:
            raise _Nothing('There is nothing to take back: no fha command has changed this '
                           'archive since its undo history began.')
    if n not in history.numbers:
        raise LookupError(f'There is no change {n}. `{fha_launcher()} undo --list` shows the '
                          'ones that are kept.')
    entry = history.glance(n)
    state = entry['state']
    said = f'Change {n} (`{_cut(entry["line"], 80)}`, {_when(entry["at"])})'
    if redo and state not in ('taken back', 'partly taken back'):
        raise _Refused(f'{said} has not been taken back.')
    if not redo and state == 'taken back':
        raise _Refused(f'{said} has already been taken back. To put it back again: '
                       f'{fha_launcher()} undo --redo {n}')
    if state == 'still running':
        raise _Refused(f'{said} is still running. Wait until it has finished.')
    if state == 'cannot be taken back':
        before = next((m for m in reversed(history.numbers) if m < n and not history.undone(m)),
                      None)
        raise _Refused(f'{said} cannot be taken back, because {entry["stub"]}. '
                       'Nothing was changed.'
                       + (f' The change before it can: {fha_launcher()} undo {before}'
                          if before else ''))
    return n


def plan_undo(archive_root: str | Path, number: int | None = None, *, redo: bool = False,
              copies: bool = True) -> Result:
    """What `fha undo` would do, for him to look at. Changes nothing in the
    archive. (`copies` writes the earlier text of a file somebody has changed
    since into `.cache/undo/earlier`, where the refusal says it is.)"""
    result = Result()
    try:
        history = _History(archive_root)
        n = _choose(history, number, redo)
        change = history.change(n)
        entry = history.glance(n)
        log = change
        if redo:
            log = history.change(n, '.redo' if history.path(n, '.redo').exists() else '.undo')
            _refuse_unkept(log)
        plan = _plan(log)
        _refuse_conflicts(history, plan, redo=redo, copies=copies)
        if not redo:
            _refuse_named_since(history, change)
    except LookupError as e:
        return result_fail(result, 'not-found', e.args[0], exit_code=EXIT_WARNINGS,
                           level='warning')
    except _Nothing as e:
        return result_fail(result, 'nothing', str(e), exit_code=EXIT_CLEAN, level='info')
    except _Refused as e:
        return result_fail(result, 'refused', str(e), exit_code=EXIT_ERRORS)
    before = None
    if entry['words'][:1] == ['views'] and 'brackets' not in entry['words'] and not redo:
        before = history.glance(max((m for m in history.numbers if m < n and not history.undone(m)),
                                    default=0))
    result.data.update(
        number=n, redo=redo, line=entry['line'], when=_when(entry['at']),
        plain=_in_plain_words(entry['line']), state=entry['state'], before=before,
        what=_describe(change, redo),
        staying=[] if redo else [f'{i.shown}/' for i in plan.staying],
        nothing_left=not (plan.steps or plan.last or plan.tidy),
        passed_over=[] if redo or number else history.passed_over(entry.get('end', entry['at'])))
    return result


def _refuse_unkept(undo: _Kept) -> None:
    lost = next((i for i in undo.changed() if i.lost), None)
    if undo.stub or lost:
        raise _Refused('This change cannot be put back again: '
                       + (undo.stub or f'{lost.shown} was too big to keep') + '.')


def run_undo(archive_root: str | Path, number: int, *, redo: bool = False) -> Result:
    """Take change `number` back (or put it back again): every file, or none.

    The caller holds the heavy-run lock and has his yes. Everything is looked
    at again here, because he may have taken a while to answer."""
    result = Result()
    try:
        history = _History(archive_root)
        n = _choose(history, number, redo)
        change = history.change(n)
        stayed = (_put_back_again if redo else _take_back)(history, change)
    except LookupError as e:
        return result_fail(result, 'not-found', e.args[0], exit_code=EXIT_WARNINGS,
                           level='warning')
    except _Refused as e:
        return result_fail(result, 'refused', str(e), exit_code=EXIT_ERRORS)
    except _Failed as e:
        return result_fail(result, 'failed', str(e), exit_code=EXIT_FAILURE)
    except KeyboardInterrupt:                 # before the first file was touched
        return result_fail(result, 'failed', 'Stopped (Ctrl+C). Nothing was changed.')
    result.data.update(number=n, redo=redo, line=change.head['line'])
    changed = [i for i in change.changed() if i.base != 'outside']
    for item in changed:
        if item.path not in result.changed:
            result.note_changed(item.path)
    # The lists fha writes into a record are what they were, so what it last
    # wrote there is no longer known. Better that than "you changed this by hand".
    GeneratedRegionStamps(history.archive_root).forget([i.path for i in changed])
    result.add('info', 'Put back again. Every file is as that command left it.' if redo else
               'Taken back. Every file is as it was before that command.')
    for folder in stayed:
        result.add('info', f'{folder} stays, because it holds other files now.')
    result.add('info', f'To take it back again: {fha_launcher()} undo {n}' if redo else
               f'To put it back again: {fha_launcher()} undo --redo')
    cache = history.archive_root / '.cache'
    if not (cache / 'index.sqlite').exists():     # some commands drop it, and ask for a new one
        result.add('info', f'Next: run `{fha_launcher()} index` to make the search index again.')
    if (cache / 'photos.sqlite').exists() and any(
            history.places.is_photo(i.path) for i in changed if 'file' in (i.was[0], i.now[0])):
        result.add('info', f'Next: run `{fha_launcher()} photoindex` to refresh the photo catalog.')
    return result


def _why(e: BaseException) -> str:
    return 'Stopped (Ctrl+C).' if isinstance(e, KeyboardInterrupt) else f'This went wrong: {e}.'


def _take_back(history: _History, change: _Kept) -> list[str]:
    """Take a change back. Returns the folders that had to stay."""
    n = change.number
    undo, redo = history.path(n, '.undo'), history.path(n, '.redo')

    def plan_now(of: _Change) -> _Plan:
        plan = _plan(of, careful=True)
        _refuse_conflicts(history, plan, redo=False, copies=True)
        _refuse_open_files(plan)
        return plan

    def carry_on(of: _Change) -> list[str]:
        """Finish something that was cut off."""
        plan = plan_now(of)
        try:
            return _carry_out(plan)
        except BaseException as e:
            raise _Failed(f'{_why(e)} Run this again to finish: {fha_launcher()} undo {n}') from e
    if redo.exists():                         # a --redo that was cut off: back to undone
        stayed = carry_on(change)
        os.replace(redo, undo)
        return stayed
    if undo.exists():                         # an undo that was cut off
        begun = history.change(n, '.undo')
        if begun.finishing:
            stayed = carry_on(change)
            with open(undo, 'ab') as fh:
                fh.write(b'\n' + json.dumps({'end': time.time(), 'stub': 'a file was too big to '
                                             'keep'}).encode('ascii') + b'\n')
            return stayed
        carry_on(begun)
        undo.unlink()
    plan = plan_now(change)
    _refuse_named_since(history, change)
    recorder = _Recorder(['undo', str(n)], archive_root=history.archive_root, undo_of=n)
    try:
        with _one_at_a_time, _listen(recorder):
            recorder.open_log()
            stayed = _carry_out(plan, recorder)
        recorder.finish()
        return stayed
    except BaseException as e:
        raise _Failed(_put_right(history, recorder, e)) from e


def _put_right(history: _History, recorder: _Recorder, e: BaseException) -> str:
    """An undo stopped part way: put its files back as they were before it
    started. Returns what to tell him."""
    why = _why(e)
    again = f'{fha_launcher()} undo {recorder.undo_of}'
    with _no_ctrl_c(forget=True):
        recorder.finish(whole=False)
        if recorder.finishing or recorder.stub:
            return (f'{why} Some of the files have been put back and some have not. '
                    f'Run this again to finish: {again}')
        try:
            back = _plan(recorder)
            if back.conflicts or back.missing:
                raise OSError('a file changed meanwhile')
            _carry_out(back)
            history.path(recorder.undo_of, '.undo').unlink(missing_ok=True)
        except Exception as second:  # noqa: BLE001 - he must hear where his files are
            return (f'{why} Some of the files have been put back and some have not, and that '
                    f'could not be put right just now ({second}). Run this again to finish: {again}')
    return f'{why} Nothing has been taken back: every file is as it was when you started.'


def _put_back_again(history: _History, change: _Kept) -> list[str]:
    """--redo: put back what the last undo took away. The two logs hold both
    states of every file between them, so neither direction needs a third."""
    n = change.number
    undo, redo = history.path(n, '.undo'), history.path(n, '.redo')
    log = history.change(n, '.redo' if redo.exists() else '.undo')
    _refuse_unkept(log)
    plan = _plan(log, careful=True)
    _refuse_conflicts(history, plan, redo=True, copies=False)
    _refuse_open_files(plan)
    if not redo.exists():
        os.replace(undo, redo)
        log.path = redo                       # its earlier bytes are read from there
    try:
        _carry_out(plan)
        redo.unlink()
        return []
    except BaseException as e:
        why = _why(e)
        with _no_ctrl_c(forget=True):
            try:
                _carry_out(_plan(change))
                os.replace(redo, undo)
            except Exception as second:  # noqa: BLE001
                raise _Failed(f'{why} Some of the files have been changed again and some have '
                              f'not ({second}). Run this again to finish: '
                              f'{fha_launcher()} undo --redo {n}') from e
        raise _Failed(f'{why} Nothing has been put back again: every file is as it was when '
                      'you started.') from e


# ── Interface ─────────────────────────────────────────────────────────────────

def _stdin_is_interactive() -> bool:
    """Whether there is somebody to ask (tests patch this)."""
    return sys.stdin is not None and sys.stdin.isatty()


def _prompt(message: str) -> str:
    """Read one line from the keyboard (tests patch this)."""
    return input(message)


def _print_plan(data: dict) -> None:
    n = data['number']
    print(f'Change {n}, {data["when"]}' + (', which was taken back' if data['redo'] else '') + ':')
    if data['plain']:
        print(f'  {data["plain"]}')
    print(f'  {_cut(data["line"], 200)}')
    if data['state'] == 'cut short':
        print('  That command was cut off before it finished. This takes back what it did do.')
    elif data['state'] == 'partly taken back':
        print('  An earlier `fha undo` was cut off part way through this. This puts that right '
              'first.')
    for entry in data['passed_over']:
        print(f'Passed over: `{_cut(entry["line"], 80)}`, {_when(entry["at"])}. '
              + ('It made files that can be made again, and changed none of your records.'
                 if entry['covered'] else '`fha undo` does not cover it.'))
    if data['before']:
        print('  It only wrote lists that fha makes from your records. The change before it is '
              f'{data["before"]["n"]}, `{_cut(data["before"]["line"], 80)}`.')
    print()
    print('To put it back again, this will:' if data['redo'] else 'To take it back, this will:')
    for heading, names in data['what']:
        print(f'  {heading}:')
        for name in names[:_LONG_LIST]:
            print(f'    {name}')
        if len(names) > _LONG_LIST:
            print(f'    and {len(names) - _LONG_LIST:,} more')
    for folder in data['staying']:
        print(f'  {folder} stays, because it holds other files now.')
    if data['nothing_left']:
        print('  Every file is already like that, so nothing is left to do but note it.')


def _print_list(data: dict) -> None:
    changes = data['changes']
    if not changes:
        print('fha has kept no changes for this archive yet.')
        return
    wide = max(len(_when(c['at'])) for c in changes)
    for c in changes:
        files = c.get('files')
        print(f'{c["n"]:>5}  {_when(c["at"]):<{wide}}  '
              f'{_count(files, "file") if files is not None else "?":>10}  '
              f'{_cut(c["line"], 90)}' + (f'  [{c["state"]}]' if c['state'] else ''))
    if data['older']:
        print(f'       and {_count(data["older"], "older change")}')
    print(f'\nTo take one back: {fha_launcher()} undo NUMBER')


def _print_messages(result: Result) -> int:
    for m in result.messages:
        stream = sys.stdout if m.level == 'info' else sys.stderr
        print({'error': 'ERROR: ', 'warning': 'WARNING: '}.get(m.level, '') + m.text, file=stream)
    return result.exit_code


def _cmd_undo(args: argparse.Namespace) -> int:
    archive_root = resolve_root_arg(args)
    if archive_root is None:
        return EXIT_FAILURE
    redo, dry_run = bool(args.redo), bool(getattr(args, 'dry_run', False))
    if args.list_changes:
        if redo or args.number is not None:
            print('ERROR: --list stands alone. Nothing was changed.', file=sys.stderr)
            return EXIT_ERRORS
        result = run_list(archive_root)
        _print_list(result.data)
        return result.exit_code
    try:
        plan = plan_undo(archive_root, args.number, redo=redo, copies=not dry_run)
        if not plan.ok:
            return _print_messages(plan)
        _print_plan(plan.data)
        n = plan.data['number']
        if dry_run:
            print('\nNothing was changed (--dry-run).')
            return EXIT_CLEAN
        if not args.yes:
            command = f'{fha_launcher()} undo {"--redo " if redo else ""}{n} --yes'
            answer = None
            if _stdin_is_interactive():
                with contextlib.suppress(EOFError):
                    answer = _prompt('\nPut this change back again? [y/N] ' if redo
                                     else '\nTake this change back? [y/N] ')
            if answer is None:
                print(f'\nNothing was changed. To do it: {command}')
                return EXIT_CLEAN
            if answer.strip().lower() not in ('y', 'yes'):
                print('Nothing was changed.')
                return EXIT_CLEAN
    except KeyboardInterrupt:
        print('\nStopped (Ctrl+C). Nothing was changed.', file=sys.stderr)
        return EXIT_FAILURE
    print()
    # Taken only after the answer: a question waiting at the keyboard must not
    # hold up another command.
    with heavy_run_lock_or_refusal(archive_root, 'fha undo', wait=not args.no_wait) as refused:
        if refused:
            print(refused, file=sys.stderr)
            return EXIT_FAILURE
        result = run_undo(archive_root, n, redo=redo)
        if result.ok:
            result = index_after_write(result, archive_root, command='fha undo')
    return _print_messages(result)


_CLI_DESCRIPTION = """\
Take back the last change an fha command made. Shows when it was made, the
command, and what happens to each file, then asks.

  fha undo           Take back the last change
  fha undo --list    The last 20 changes, with their numbers
  fha undo 412       Take back change 412
  fha undo --redo    Put back the change you last took back

Run it twice and it goes back two steps. Every file goes back, or none does.
A file you have changed by hand since is never touched: the undo is refused,
and it says where the earlier text is, so you can copy from it.

The last 50 changes are kept, and any from the last 30 days, up to 300 MB in
all. They are in .cache/undo, so they go when you delete the .cache folder.
Actions in the workbench (fha serve) are kept too. Files that are made again
from your records (the index, the site, reports, exports) are not, nor are
fha install, fha update-tools and fha capture --ingest."""


def _add_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument('number', metavar='NUMBER', nargs='?', type=int,
                   help='Which change (its number in --list); the last one if left out')
    p.add_argument('--list', action='store_true', dest='list_changes',
                   help='Show the last 20 changes, with their numbers')
    p.add_argument('--redo', action='store_true',
                   help='Put back the change you last took back')
    p.add_argument('--yes', action='store_true', help='Do it without asking')
    p.add_argument('--dry-run', action='store_true', help='Only show what it would do')
    p.add_argument('--root', metavar='PATH', help='Archive root (overrides auto-detection)')
    add_no_wait_argument(p)


def register(subparsers: argparse._SubParsersAction) -> None:
    p = subparsers.add_parser(
        'undo', help='Take back the last change an fha command made.',
        description=_CLI_DESCRIPTION, formatter_class=argparse.RawDescriptionHelpFormatter)
    _add_arguments(p)
    p.set_defaults(func=_cmd_undo)


def _standalone_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog='fha undo', description=_CLI_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    _add_arguments(parser)
    return _cmd_undo(parser.parse_args(argv))


if __name__ == '__main__':
    sys.exit(_standalone_main())
