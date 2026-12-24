#!/usr/bin/env python3
"""
undo_log.py - remembers what an fha command changes, for `fha undo` (TOOLING §3h).

fha.py has a `recording` around each command and serve.py around each action,
so every command loads this file. What takes a change back is in undo.py, which
is loaded only when it is wanted.

A LOG, `.cache/undo/000412.change`, has one line of JSON for each thing, and some
are followed by the bytes of a file. The files have numbers:

  {"fha": 1, "line": "fha photoindex publish farm.jpg", "tops": {…}, …}
  {"item": 1, "base": "photos", "path": "farm.jpg", "was": ["file", 91302, …]}
                              a file it is about to touch, and how that was
  {"keep": 1, "sha": …}       what was in it: this line has the bytes behind it
  {"aside": 1, "sha": …}      or a file of their own, while exiftool is at a photo
  {"do": "outside", "n": 1, "pairs": [[1, 0]]}
                              what it is about to do, to which: write, copy,
                              rename, delete, mkdir, times, outside (exiftool)
  {"done": 1, "now": …}       that is over, and how it left them
  {"left": 1, "sha": …}       what was in the file then, to know it by
  {"look": 1, "now": …}       it had more to write: how the file is now
  {"mark": 3, "of": 50, …}    the third of its fifty parts is finished
  {"final": 1, …}             how each file is at the end of the command
  {"end": …, "files": 1}      and that it came to its end

An undo keeps one in the same way (`000412.undo`), and so does `--redo`
(`000412.redo`). When that is finished both go, and the date of an empty
`000412.again` says when it was.

CODE MAP
--------
  _look / _sha_of / _Places   - one path as it is now, which paths are kept, and
                                what they are called
  _Item / _Step / _Change     - one file, one write, one change
  recording                   - the `with` block fha.py and serve.py open
  _Recorder / _Log            - watches one command, and the file it writes to
  _differences                - what sets two versions of a photo apart
  _tidy                       - drops the oldest changes
  _ends / _finished           - the first and the last line of a log
"""

from __future__ import annotations

import contextlib
import dataclasses
import errno
import hashlib
import json
import mmap
import os
import re
import shutil
import signal
import sqlite3
import stat
import sys
import tempfile
import threading
import time
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import _lib  # noqa: E402
import turns  # noqa: E402
from _lib import (  # noqa: E402
    GENERATED_REGION_STAMPS_NAME,
    ID_RE,
    GeneratedRegionStamps,
    configure_utf8_stdout,
    fha_launcher,
    get_roots,
    load_fha_yaml,
    path_to_alias,
    process_start_time,
    resolve_path,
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
_SPARE_BYTES = 8 * 1024 * 1024                # what is always left free of the drive
_HOLD_SECONDS = 2                             # the disk itself holds what is in a log after so long
_BESIDE = _lib.EXIFTOOL_TMP_SUFFIX            # exiftool makes the new version in <photo>_exiftool_tmp

# Folders at the top of the archive that hold nothing an undo should touch: what
# is made again from the records, and the tools themselves. The files in them
# that are his, or that say a command has done its work already, are kept.
_MADE_FOR_HIM = frozenset({'generated', 'out'})
_NOT_KEPT = _MADE_FOR_HIM | {'.cache', '.git', '.fha'}
_KEPT_ANYWAY = ('.fha/design/custom.css', '.fha/design/css/', '.fha/obsidian-bases.txt',
                '.cache/convert_mapping.csv', '.cache/cooccur_dismissed.json')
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


def _sha_of(path: str, most: int = _COMPARE_BYTES) -> str | None:
    """The file's fingerprint, or None when it is too big to read for one."""
    with open(_long(path), 'rb') as fh:
        if os.fstat(fh.fileno()).st_size > most:
            return None
        return hashlib.file_digest(fh, 'sha256').hexdigest()


def _below(path: str, top: str) -> str | None:
    """`path` as said from the folder `top`, with forward slashes, or None when
    it is not inside it."""
    start = os.path.normcase(top).rstrip(os.sep) + os.sep
    if not os.path.normcase(path).startswith(start):
        return None
    return path[len(start):].replace(os.sep, '/')


def _fold(rel: str) -> str:
    """One spelling for names that this computer takes as the same file."""
    if os.name == 'nt':
        return os.path.normcase(rel).replace('\\', '/')
    if sys.platform == 'darwin':
        import unicodedata
        return unicodedata.normalize('NFC', rel).lower()
    return rel                                # each is a file of its own


def _names_in(folder: str) -> list[str]:
    try:
        return os.listdir(_long(folder))
    except OSError:
        return []


def _as_spelled(path: str, seen: dict[str, dict[str, str]]) -> str:
    """The last part of a path as its folder spells it. `seen` has what is in
    each folder that was looked through before."""
    folder, leaf = os.path.split(path)
    if folder not in seen:
        seen[folder] = {_fold(name): name for name in _names_in(folder)}
    return seen[folder].get(_fold(leaf), leaf)


def _free_at(folder: str | Path) -> int:
    """How much room there is on the drive a folder is on."""
    try:
        return shutil.disk_usage(folder).free
    except OSError:                           # a kind of drive that does not say
        return KEEP_BYTES * 1000


def _patiently(func, *paths: str) -> None:
    """Do one thing to a file, waiting out a program that has it open."""
    _lib.patiently(func, *map(_long, paths))


def _unlock(path: str) -> None:
    """Windows will not delete or replace a file marked read-only."""
    st = _look(path)
    if os.name == 'nt' and st[0] == 'file' and not st[3] & stat.S_IWUSR:
        os.chmod(_long(path), st[3] | stat.S_IWUSR)


def _delete(path: str | Path) -> None:
    """Delete a file, also one marked read-only."""
    _unlock(str(path))
    _patiently(os.remove, str(path))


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

    def read_again(self, items: list['_Item']) -> list[str]:
        """Have the photo catalog forget the dates of these photos. They are
        about to get the ones that it has noted, so it would take them for read,
        and a photo that he took back from the family site would still go out on
        it. Returns what to tell him when the catalog cannot be written."""
        catalog = self.archive_root / '.cache' / 'photos.sqlite'
        photos = [(path_to_alias(i.path, 'photos', self._config, self.archive_root),)
                  for i in items if self.is_photo(i.path)]
        if photos and catalog.exists():
            try:
                with contextlib.closing(sqlite3.connect(catalog)) as db, db:
                    db.executemany('UPDATE photos SET mtime=NULL WHERE path=?', photos)
            except sqlite3.Error as e:
                return [f'The photo catalog could not be told of this ({e}). Run `{fha_launcher()} '
                        'photoindex --full`, which reads every photo again.']
        return []

    def shown(self, path: str) -> str:
        """The name he sees for a path: the archive's own way of saying it."""
        name = self.name_of(path)
        return '/'.join(part for part in name if part) if isinstance(name, tuple) else path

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
    shared: bool = False                      # another command changed it between two writes of this one

    @property
    def shown(self) -> str:
        """The name he sees: the archive's own way of saying a path."""
        if self.base == 'outside':
            return self.path
        return f'{self.base}/{self.rel}' if self.base else self.rel

    @property
    def only_a_folder(self) -> bool:
        """Whether only a folder came or went here. When that is all, the
        command did nothing: it made the folder for a file it had no room for, say."""
        return not self.spelled and {self.was[0], self.now[0]} == {'none', 'folder'}

    def final(self) -> dict:
        """The line of the log that says how the command left it."""
        return {'final': self.n, 'now': [self.now, self.holds, self.edits], 'sha': self.sha,
                'spelled': self.spelled}


@dataclasses.dataclass(slots=True, eq=False)
class _Step:
    """One write that has been announced and may or may not have happened."""
    kind: str                                 # what `_outcome` lists
    pairs: list                               # [(item, item or None), …]
    before: dict = dataclasses.field(default_factory=dict)  # number -> (now, holds, edits)
    source: str | None = None                 # copy: the file it is a copy of
    sha: str | None = None                    # outside: of what exiftool found in the photo
    opens: bool = False                       # copy: it has yet to open the file it makes
    n: int = 0
    at: float = 0.0                           # when it was announced


# The kinds that take a while: whether one is over cannot be seen on the disk.
_WRITES = ('write', 'copy', 'outside', 'times')


def _still_open(step: _Step, now: tuple | list) -> bool:
    """Whether more may be written in a file though the step is over: it was
    opened, and nothing says when it is closed. A copy that is there is whole."""
    return step.kind == 'write' or step.kind == 'copy' and now[0] == 'none'


def _outcome(step: _Step) -> list[tuple]:
    """What became of a step, told from the disk: [(item, now, holds, edits), …].

    The announcement comes before the write and nothing says whether it then
    worked, so every step is judged by what it left. Asking twice gives the
    same answer, because it is worked out from `step.before`."""
    out = []
    if step.kind == 'rename':                 # a folder goes with all that is in it, or not at all
        for a, b in step.pairs if _has_moved(step) else ():
            out += [(a, _NONE, None, None), (b, *step.before[a.n])]
        return out
    for a, b in step.pairs:
        a_now, *a_whose = step.before[a.n]
        there = _look(a.path)
        if step.kind in ('remove', 'rmdir'):
            # Another file with that name is a new one of his. Were it taken
            # for the one that was to go, an undo would delete that one's copy.
            if a_now != _NONE and (there == _NONE or a_now[0] == 'file' and there != a_now):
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
        elif step.kind == 'times':            # its date or mode is set, not what is in it
            if there[:2] == a_now[:2]:
                out.append((a, there, *a_whose))
        elif step.kind == 'mkdir':
            if a_now == _NONE and there == ('folder',):
                out.append((a, there, None, None))
    return out


def _has_moved(step: _Step) -> bool:
    """Whether a file or folder that was to be renamed has the new name now."""
    first, to = step.pairs[0]
    if to is None or to is first:             # only the case of its name: `respell` reads that
        return False
    if _look(first.path) == _NONE:
        return step.before[first.n][0] != _NONE != _look(to.path)
    # Something has the old name. That may be a new file: his, after the power
    # went just when the command was at this.
    return any(before[0] == 'file' and _look(b.path) == before != step.before[b.n][0]
               and _look(a.path) != before
               for a, b in step.pairs for before in (step.before[a.n][0],))


class _Change:
    """The files one command touched, whether read back from its log or being
    written now."""

    def __init__(self, places: _Places | None) -> None:
        self.places = places
        self.items: list[_Item] = []
        self.by_key: dict[tuple[str, str], _Item] = {}
        self.waiting: dict[int, _Step] = {}   # announced, not yet judged
        self._from: dict[tuple, tuple] = {}   # a path a file was moved or copied to -> where that was at first
        self._moved: dict[tuple, tuple] = {}  # that place -> where the command has moved the file itself
        self._noted: dict[tuple, set[str]] = {}    # and what was in it when exiftool began on it, or on a copy
        self._beside: dict[int, _Item] = {}   # a file that exiftool was to make -> the photo it was to go over
        self.stamps: dict[str, dict] = {}     # what fha had last written in the lists of its records
        self.unsure: list[int] = []           # photos somebody may have changed or moved (`undo.torn_photos`)
        self.path: Path | None = None         # its log
        self.is_undo = False                  # what an undo did, not a command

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

    def follow(self, step: _Step, source: tuple[str, str] | None) -> None:
        """Something is about to happen: remember where each file comes from
        (`source` is that of a copy), and what exiftool finds in a photo."""
        came = [(self.key(*source), step.pairs[0][0])] if source else [
            (self.key(a.base, a.rel), b) for a, b in step.pairs if step.kind == 'rename']
        for was_at, item in came:
            # (A document put back from a copy in the temporary folder is the one it was.)
            if was_at[0] != 'outside' or step.before[item.n][0] == _NONE:
                key = self.key(item.base, item.rel)
                home = self._from[key] = self._from.get(was_at, was_at)
                if not source and self._moved.get(home, home) == was_at:
                    self._moved[home] = key
        if step.kind == 'outside':
            photo, *besides = (item for item, _none in step.pairs)
            self._beside |= {beside.n: photo for beside in besides}
            if step.sha:
                self._noted.setdefault(self.first_at(photo), set()).add(step.sha)

    def first_at(self, item: _Item) -> tuple[str, str]:
        """Where the file at a path, or the one it is a copy of, was at first."""
        key = self.key(item.base, item.rel)
        return self._from.get(key, key)

    def places_of(self, base: str, rel: str) -> list[_Item]:
        """The paths a file from before the command was at, was moved to or
        was copied to. (Also one that cannot be told by what is in it now: a
        photo that was cut off while it was written.)"""
        return [i for i in self.items if self.first_at(i) == self.key(base, rel)]

    def has_original(self, item: _Item) -> bool:
        """Whether a file the command made is a copy of one from before it, or
        what exiftool left beside such a file or copy, and that one is in its
        place, whole, once this has been taken back."""
        own = self.by_key.get(self.first_at(self._beside.get(item.n, item)))
        return own is not None and own.was[0] == 'file' and (
            self.is_changed(own) or self.as_before(own, _look(own.path)))

    def photo_of(self, beside: _Item) -> _Item | None:
        """The photo or document this command had exiftool make this file
        beside; None for any other file."""
        return None if self.original(beside) else self._beside.get(beside.n)

    def whole(self, photo: _Item, kept: bool = True) -> str | None:
        """Where a photo is whole, as the log noted it before exiftool ran: that
        photo itself, the scan it is a copy of, wherever the command has moved
        that, or, for an undo, the one that is `kept` beside the log."""
        home = self.first_at(photo)
        paths, own = [photo.path, self.places.path_of(*self._moved.get(home, home))], self.by_key.get(home)
        if kept and own and 'aside' in (own.kept or ()):
            paths.append(self.aside(own))
        return next((path for path in dict.fromkeys(paths) if _look(path)[0] == 'file'
                     and _sha_of(path, sys.maxsize) in self._noted.get(home, ())), None)

    def can_go(self, beside: _Item) -> bool:
        """Whether the command can delete a file that exiftool left, because the
        scan is whole. (Not one where another lay before the command.)"""
        photo = self.photo_of(beside)
        return photo is not None and beside.was == _NONE and self.whole(photo, kept=False) is not None

    def is_changed(self, item: _Item) -> bool:
        """Whether the command left this path other than it found it."""
        if item.was[0] != item.now[0] or item.spelled:
            return True
        return item.was[0] == 'file' and (item.holds != item.n or item.was[3] != item.now[3])

    def changed(self) -> list[_Item]:
        return [i for i in self.items if self.is_changed(i)]

    def respell(self, items: list[_Item] | None = None) -> None:
        """Find the names that are spelled in another case now, where that is
        the same file: the folder they are in says."""
        if _fold('A') != _fold('a'):
            return
        seen: dict[str, dict[str, str]] = {}
        for item in self.items if items is None else items:
            if item.now != _NONE:
                name = _as_spelled(item.path, seen)
                item.spelled = None if name == os.path.basename(item.path) else name

    def is_dated(self, item: _Item) -> bool:
        """Whether only the date of a file is another. It was written again as
        it was, say, or exiftool was cut off when it had not come to anything
        new in it. An older change that moved the file may know it by that date."""
        return (item.was[0] == item.now[0] == 'file' and item.was[2] != item.now[2]
                and not self.is_changed(item))

    def dated(self) -> list[_Item]:
        return [i for i in self.items if self.is_dated(i)]

    def count_files(self) -> int:
        """How many files it changed: one that moved counts once."""
        return sum(1 for i in self.changed() if 'file' in (i.was[0], i.now[0])
                   and (i.was[0] == 'file' or self.original(i) is None))

    def as_left(self, item: _Item, there: tuple, careful: bool = False) -> bool:
        """Whether a path is still as the command left it, and nobody else's
        work is in that."""
        return not item.shared and _same(item.now, there, item.path, item.sha, careful)

    def as_before(self, item: _Item, there: tuple, careful: bool = False) -> bool:
        """Whether a path is as it was before the command."""
        return _same(item.was, there, item.path, item.kept['sha'] if item.kept else None, careful)

    def aside(self, item: _Item) -> str:
        """Where a photo is kept whole, as it was before the command, while
        exiftool is writing into it."""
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
            data = fh.read(kept['len'])
        if kept['z']:
            try:
                data = zlib.decompress(data)
            except zlib.error:
                raise _Damaged(int(self.path.stem)) from None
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
    'shutil.copyfile': ('_on_copyfile', (0, 1), ()),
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
    changes nothing leaves nothing behind. The caller sets `.failed` when the
    command says that it went wrong (an exception says so by itself); if it
    then left something changed, he is told how to put that back. `quiet` keeps
    that line, or the one for a change too big to keep, for the caller to show,
    in `.notice`. A command he typed that changed something and has not said
    how to undo it (`_lib.to_undo`) ends with a line that does (`.way_back`)."""
    global _recorder
    words = [str(w) for w in words]
    verb = turns.verb_in(words)
    if verb in _OWN_RECORDING or os.environ.get(_lib.HELPER_CHORE_ENV):    # (a helper's chore changes no record)
        yield None
        return
    with _one_at_a_time:
        if _recorder is not None:
            yield _recorder
            return
        covered = not (verb in _NOT_COVERED or (verb == 'capture' and any(
            w == '--host' or (len(w) > 2 and '--ingest'.startswith(w.split('=', 1)[0]))
            for w in words)))
        recorder = _Recorder(words, archive_root=archive_root, line=line, covered=covered)
        _lib.way_back_named = quiet or bool(line) or _writes_lists(words) or any(
            w == '--quiet' or w.split('=', 1)[0] == '--json' for w in words)
        try:
            with _listen(recorder):
                yield recorder
        except (Exception, KeyboardInterrupt):
            recorder.failed = True
            raise
        finally:
            recorder.finish()
            if recorder.notice and not quiet:
                print(recorder.notice, file=sys.stderr, flush=True)
            elif recorder.way_back and not _lib.way_back_named:
                with contextlib.suppress(OSError):     # (a pipe that nobody reads any more)
                    print(f'To undo: {recorder.way_back}', flush=True)


def _writes_lists(words: list[str]) -> bool:
    """Whether a command only writes the lists again that fha makes itself."""
    return words[:1] == ['views'] and 'brackets' not in words


@contextlib.contextmanager
def _listen(recorder: '_Recorder'):
    """Hand Python's announcements to `recorder` for a `with` block."""
    global _recorder, _listening
    # Or a command whose first write is a temporary file would hang: Python then
    # tries out the folder for them and holds a lock meanwhile, and `_Places`
    # asks for that folder too.
    tempfile.gettempdir()
    if not _listening:
        sys.addaudithook(_audit)              # for good: Python has no way to take one off
        _listening = True
    watchers = {'outside_write_watcher': recorder.outside_write, 'where_whole': recorder.where_whole,
                'part_watcher': recorder.one_part, 'minted_watcher': recorder.minted,
                'others_watcher': recorder.others, 'look_away': recorder._ours}
    before = {name: getattr(_lib, name) for name in watchers}
    vars(_lib).update(watchers)
    _recorder = recorder
    try:
        yield
    finally:
        _recorder = None
        vars(_lib).update(before)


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


_LOG_RE = re.compile(r'([0-9]{6,12})\.(change|open|part|undo|redo|again)')


def _history_numbers(folder: Path, *endings: str) -> list[int]:
    """The numbers of the changes kept, oldest first, or of those with a file
    of one of these `endings`. The names say it; no file is opened."""
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    return sorted({int(m[1]) for name in names
                   if (m := _LOG_RE.fullmatch(name)) and m[2] in (endings or ('change',))})


class _Log:
    """The file one change is written to, in order, while the command runs.

    Each entry is one line of JSON; a `keep` line is followed by the earlier
    bytes of a file. An entry is written before the write it describes. A line
    that was cut off is the last thing in the file and is not read."""

    def __init__(self, folder: Path, ending: str, number: int | None = None, *,
                 size: int | None = None, part: bool = False) -> None:
        """A new log, for the next change or for `number`; with a `size`, one
        that was cut off there and is now gone on with. For who looks through
        thousands of logs, an empty file beside it says that the command has
        not come to its end (`.open`), and another that the log is only for
        one `part` of it."""
        folder.mkdir(parents=True, exist_ok=True)
        flags = os.O_RDWR | getattr(os, 'O_BINARY', 0) | (
            os.O_CREAT | os.O_EXCL if size is None else 0)
        while True:
            self.number = number or (_history_numbers(folder) or [0])[-1] + 1
            self.path = folder / f'{self.number:06d}{ending}'
            if size is not None:              # marked read-only, perhaps
                with contextlib.suppress(OSError):
                    os.chmod(self.path, 0o600)
            try:
                self.fd = os.open(self.path, flags, 0o600)
                break
            except FileExistsError:
                if number:
                    raise                     # else another command took the number: the next one
        self.beside = [self.path.with_suffix(name) for name in ('.open', '.part')[:1 + part]
                       if ending == '.change' and size is None]
        for path in self.beside:
            os.close(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600))
        self.size = size or 0
        self._untidy = size is not None
        self.synced = time.monotonic()        # when the disk was last told to hold it,
        self.held = False                     # and whether it ever was

    def add(self, entry: dict, body=None, *, sync: bool = False) -> int:
        """Write one entry; returns where its body starts."""
        if self._untidy:                      # the last one broke off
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
        if sync:
            self.sync()
        self.size, self._untidy = end, False
        return start

    def _write(self, data: bytes) -> None:
        left = memoryview(data)
        while left:
            left = left[os.write(self.fd, left):]

    def sync(self) -> None:
        """Have the disk itself hold what was written, so a power cut cannot
        take it. That takes as long as writing a record."""
        now = time.monotonic()
        os.fsync(self.fd)
        self.synced, self.held = time.monotonic(), True
        if self.synced - now > 0.5:           # what follows is written after this (`undo._Kept`)
            os.utime(self.path)

    def start_again(self) -> None:
        os.ftruncate(self.fd, 0)
        self.size, self._untidy = 0, False

    def close(self) -> None:
        if self.fd >= 0:
            if self._untidy:
                os.ftruncate(self.fd, self.size)
            os.close(self.fd)
            self.fd = -1

    def ended(self) -> None:
        """The command came to its end, and the log says so too."""
        for path in self.beside[:1]:
            with contextlib.suppress(OSError):
                os.unlink(path)

    def remove(self) -> None:
        self.close()
        for path in (self.path, *self.beside):
            with contextlib.suppress(FileNotFoundError):
                os.unlink(path)
        for folder in (self.path.parent, self.path.parent.parent):
            try:
                os.rmdir(folder)              # only when this made it and nothing else is in it
            except OSError:
                break


class _Recorder(_Change):
    """Watches one command, or one undo, and keeps what it changes, as it was.

    A command goes on whatever goes wrong here; it then cannot be taken back,
    and says so. An undo does not: it stops before a write that could not be
    noted, so it can always be put back."""

    def __init__(self, words, *, archive_root=None, line='', covered: bool = True,
                 undo_of: int | None = None, ending: str = '.change') -> None:
        super().__init__(None)
        self.words = list(words)
        self.line = line
        self.covered = covered
        self.undo_of = undo_of                # the number of the change this takes back, or
        self.ending = ending                  # with '.redo' makes a change again
        self.is_undo = undo_of is not None
        self.started = time.time()
        self.notice: str | None = None
        self.failed = False                   # the command went wrong, or he stopped it
        self.log: _Log | None = None
        self.stub: str | None = None          # why the earlier files are not kept
        self.finishing = False                # an undo past the point of being put back
        self.ended = False                    # the log says how everything was left
        self._like: str | None = None         # an undo: the file about to go in the place of another
        self._remade = False                  # and whether it was made from that one
        self._ready: int | None = None        # and which original it is, if it is one
        self._root = Path(archive_root) if archive_root else None
        self._off = False
        self._missed_one = False              # a write went by without being noted
        self._elsewhere = False               # it made a file that is not covered
        self._made: set[str] = set()          # files outside that this command made
        self._copies: dict[str, _Item] = {}   # a file -> the copy it made of it
        self._listed: dict[str, dict[str, str]] = {}    # for `_as_spelled`
        self._writing: set[int] = set()       # items still being written, as far as we know
        self._in_place: set[int] = set()      # items opened and written, not renamed into place
        self._told: set[int] = set()          # items the log says something happened to
        self._before_others: set[int] = set() # those of them from before others were let in, not looked at since
        self._theirs: set[int] = set()        # and those that had been changed by then
        self._let_in = False                  # others have been let in
        self._asides: set[str] = set()        # photos kept whole while exiftool is at them
        self._steps = 0
        self._ids: list[str] = []             # that it has minted and the log does not say yet
        self._unused: set[str] = set()        # those of sources that no file has in its name yet
        self.part: dict | None = None         # when this keeps one part of a command: which
        self._at: dict | None = None          # the part the command is at: `name`, `of`, `files`
        self._part_failed = False             # that one could not be put back
        self._done = 0                        # how many of its parts have changed something
        self._filed: set[tuple] = set()       # the size and date of each file those were made of
        self._mark: dict = {}                 # the line of the log that said so last
        self._then: dict[int, tuple] = {}     # what they had made of each file by then
        self._since: set[int] = set()         # items something has happened to after that
        self._inner: _Recorder | None = None  # keeps what comes after it by itself
        self._outer: _Recorder | None = None  # and this is the one of the whole command
        self._lock = threading.RLock()
        self._inside: set[int] = set()        # threads doing our own reading and writing

    # -- Hearing about a write ------------------------------------------------

    @contextlib.contextmanager
    def _ours(self):
        """Our own reading and writing is inside: it is not the command's. A
        Ctrl+C counts once that is done."""
        me = threading.get_ident()
        with self._lock, _no_ctrl_c():
            first = me not in self._inside
            self._inside.add(me)
            try:
                yield me
            finally:
                if first:
                    self._inside.discard(me)

    def see(self, event: str, args: tuple) -> None:
        """One write is about to happen. While a command runs this raises
        nothing but a Ctrl+C that came while it was working."""
        if threading.get_ident() in self._inside:
            return
        with self._ours() as me:
            self._missed_one |= not self._or_give_up(self._handle, event, args, me)
            if self._inner is not None:
                self._inner.see(event, args)

    def _or_give_up(self, do, *args) -> bool:
        """Do a thing of our own, and return whether that worked. His command
        goes on when it does not, and cannot be taken back then. On a full disk
        it is the log that fails, so the thing is done once more without it: or
        nobody could say at the end whether any file is different at all."""
        try:
            do(*args)
            return True
        except Exception as e:  # noqa: BLE001 - whatever it is
            if self.undo_of is not None:
                raise
            self._give_up(f'something went wrong while its earlier files were kept ({e})')
        with contextlib.suppress(Exception):
            do(*args)
            return True
        return False

    @contextlib.contextmanager
    def outside_write(self, path: str | Path):
        """exiftool runs inside this (`_lib.outside_write`)."""
        self.see('outside', (str(path),))
        try:
            yield
        finally:
            self.see('outside', ())           # it is done: look at the file now

    def where_whole(self, photo: str | Path) -> str:
        """Where a photo that exiftool has just stopped in is whole
        (`_lib.where_whole`). When that is the scan it is a copy of, the
        command can delete what exiftool left beside it."""
        with self._ours(), contextlib.suppress(Exception):
            base, rel = self.places.name_of(str(photo))
            beside = self.by_key[self.key(base, rel + _BESIDE)]
            return 'scan' if self.can_go(beside) else 'kept' if self.whole(self.photo_of(beside)) else ''
        return ''

    def minted(self, ids) -> None:
        """The command has new IDs (`_lib.mint_ids`), and is about to use them."""
        with self._ours():
            self._ids += ids
            self._unused |= {rid for rid in map(str.lower, ids) if rid.startswith('s-')}
            if self._inner is not None:
                self._inner.minted(ids)

    def others(self) -> None:
        """Other commands may write from here on (`_lib.let_others_in`). What
        this one has written is closed, so look at it before they do."""
        def look() -> None:
            self.look_over([self.items[n - 1] for n in self._in_place | self._writing])
            self._in_place.clear()
            self._writing.clear()
            self._before_others, self._let_in = set(self._told), True

        with self._ours():
            self._or_give_up(look)
            if self._inner is not None:
                self._inner.others()

    def _handle(self, event: str, args: tuple, me: int) -> None:
        if self._off:
            return
        if self.places is None:
            root = self._root or turns.archive_in(self.words)
            if root is None:
                self._off = True
                return
            self.places = _Places(root)
        if event == 'outside':
            self._on_outside(*args, me) if args else self._judge_last_write(me)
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
        getattr(self, method)(*names, me, **({'flags': args[2]} if event == 'open' else {}))

    def _covers(self, path: str, me: int) -> tuple[str, str] | None:
        """The name of a file to keep, or None (noting what was made elsewhere)."""
        name = self.places.name_of(path)
        if isinstance(name, tuple) and self.covered:
            return name
        if name is not None:
            self._elsewhere = True
        self._made.add(self.places.full(path))
        step = self.waiting.get(me)
        if step is None or step.kind != 'outside':     # (starting exiftool opens a file or two)
            self._judge_last_write(me)        # what this thread did before that is over
        return None

    def _pair(self, path: str) -> tuple[str, str]:
        """The pair that names a file, also one that is not covered."""
        name = self.places.name_of(path)
        return name if isinstance(name, tuple) else (
            'outside', os.path.abspath(path).replace(os.sep, '/'))

    def _on_write(self, path: str, me: int, source: str | None = None, flags: int = os.O_TRUNC) -> None:
        name = self._covers(path, me)
        if name is None:
            return
        waiting = self.waiting.get(me)
        if (source is None and waiting is not None and waiting.opens
                and self.by_key.get(self.key(*name)) is waiting.pairs[0][0]):
            waiting.opens = False             # the copy just announced, opening its file
            return
        item = self._item(*name)
        self._judge_last_write(me, item)
        there = _look(item.path)
        if there == ('folder',):
            return                            # tempfile asking whether it may write here
        self._keep(item, there)
        over = flags & (os.O_TRUNC | os.O_RDWR)       # (else it is added to, or only asked about)
        self._begin(_Step('copy' if source else 'write', [(item, None)], source=source), me,
                    sync=bool(over) and self._was_there(item) if over or flags & os.O_CREAT else None)

    def _on_copy(self, source: str, path: str, me: int) -> None:
        self._on_write(path, me, source=self.places.full(source))

    def _on_copyfile(self, source: str, path: str, me: int) -> None:
        """Python copies this one itself, and says so once more when it opens
        the new file."""
        self._on_copy(source, path, me)
        if me in self.waiting:
            self.waiting[me].opens = True

    def _on_rename(self, source: str, path: str, me: int) -> None:
        a_name, b_name = self.places.name_of(source), self.places.name_of(path)
        if not (isinstance(a_name, tuple) or isinstance(b_name, tuple)) or not self.covered:
            if self.covered and os.path.basename(path) == GENERATED_REGION_STAMPS_NAME:
                self._on_stamps(path, source)
            self._covers(path, me)
            return
        if not isinstance(a_name, tuple) and self.places.full(source) in self._made:
            self._on_write(path, me)          # made by this command, then put in place
            return
        a_name, b_name = self._pair(source), self._pair(path)
        a, b = self._item(*a_name), self._item(*b_name)
        self._judge_last_write(me, a, b)
        pairs = [(a, b)]
        if _look(a.path) == ('folder',) and a is not b:
            for rel in _all_under(a.path):
                pairs.append((self._item(a_name[0], f'{a_name[1]}/{rel}'),
                              self._item(b_name[0], f'{b_name[1]}/{rel}')))
        elif a is not b:
            self._keep(b, _look(b.path))
        for item, _b in pairs:
            if item.holds is None and item.edits is None:
                self._look_again(item)
        self._begin(_Step('rename', pairs), me, sync=any(self._was_there(item) for item, _b in pairs))

    def _on_stamps(self, path: str, new: str) -> None:
        """`_lib.GeneratedRegionStamps` is about to be saved. Note what it said
        of the records of this change: with their earlier text goes what fha
        had last written there, or a line of his own in a list would not be
        known as his any more."""
        was, now = map(GeneratedRegionStamps.read, (path, new))
        gone = {k: was.get(k, {}) for k in was.keys() | now.keys()
                if was.get(k) != now.get(k) and self.key('', k) in self.by_key}
        if gone:
            self.stamps = gone | self.stamps
            self._note({'stamps': gone})

    def _on_remove(self, path: str, me: int) -> None:
        name = self.places.name_of(path)
        if not isinstance(name, tuple) or not self.covered:
            # A file outside matters only as the end of a move between drives:
            # copied into the archive, and now deleted where it was.
            full = self.places.full(path)
            if full in self._made or full not in self._copies:
                self._covers(path, me)
                return
            name = self._pair(path)
        item = self._item(*name)
        self._judge_last_write(me, item)
        there = _look(item.path)
        if there == _NONE:
            return
        copy = self._good_copy(item, there)
        if copy is None:
            self._keep(item, there)
        elif self._alone:
            _to_the_disk(copy.path)           # it is about to be the only one
        self._begin(_Step('remove', [(item, copy)]), me, sync=self._was_there(item))

    def _on_rmtree(self, path: str, me: int) -> None:
        name = self._covers(path, me)
        if name is None:
            return
        items = [self._item(*name)]
        self._judge_last_write(me, *items)
        items += [self._item(name[0], f'{name[1]}/{rel}') for rel in _all_under(items[0].path)]
        for item in items:
            self._keep(item, _look(item.path))
        self._begin(_Step('remove', [(item, None) for item in items]), me,
                    sync=any(map(self._was_there, items)))

    def _on_mkdir(self, path: str, me: int) -> None:
        name = self.places.name_of(path)
        if not isinstance(name, tuple) or not self.covered:
            return                            # a folder alone is not a file made for him
        self._judge_last_write(me)
        if _look(self.places.path_of(*name)) != _NONE:
            return                            # "make it if it is not there", and it is
        self._begin(_Step('mkdir', [(self._item(*name), None)]), me)

    def _on_rmdir(self, path: str, me: int, kind: str = 'rmdir') -> None:
        name = self.places.name_of(path)
        if isinstance(name, tuple) and self.covered:
            item = self._item(*name)
            self._judge_last_write(me, item)
            self._begin(_Step(kind, [(item, None)]), me)

    def _on_times(self, path: str, me: int) -> None:
        """The mode or the times of a file are about to be set."""
        self._on_rmdir(path, me, 'times')

    def _on_link(self, path: str, me: int) -> None:
        name = self._covers(path, me)
        if name is not None:
            item = self._item(*name)
            self._judge_last_write(me, item)
            self._begin(_Step('link', [(item, None)]), me)

    def _on_outside(self, path: str, me: int) -> None:
        name = self._covers(path, me)
        if name is None:
            return
        item, beside = self._item(*name), self._item(name[0], name[1] + _BESIDE)
        self._judge_last_write(me, item, beside)
        there = _look(item.path)
        self._keep(item, there, outside=True)
        sha, owner = None, self.original(item)
        if there[0] == 'file' and not self.stub:
            sha = (owner.kept['sha'] if item.holds and 'aside' in (owner.kept or ()) else
                   item.now == there and item.sha or _sha_of(item.path, sys.maxsize))
        # A file beside it that is there already is not of this command, and
        # exiftool stops at that.
        self._begin(_Step('outside', [(i, None) for i in (item, beside)
                                      if i is item or _look(i.path) == _NONE], sha=sha), me, sync=True)

    # -- A command in many parts ----------------------------------------------

    @contextlib.contextmanager
    def one_part(self, name: str, of: int, files=()):
        """One of many separate things is done inside this (`_lib.one_part`)."""
        if self._at is not None:              # inside another one: it belongs to that
            yield self._not_put_back
            return
        try:
            self._go_on({'name': str(name), 'of': of,
                         'files': [(str(f), *(_lib.size_and_time(Path(f)) or ())) for f in files]})
            yield self._not_put_back
        finally:
            self._go_on(None)

    def _not_put_back(self) -> bool:
        """The part it is at failed. Returns whether it has left anything that
        `fha undo` can put back by itself."""
        kept = self._inner or self
        with self._ours(), contextlib.suppress(Exception):
            self._part_failed = kept.log is not None and not kept.stub and self._after_the_mark()[1]
        return self._part_failed

    def _go_on(self, part: dict | None) -> None:
        """A part begins, or one has ended. Whatever was done before this
        moment is finished, unless that part failed and left something: then
        what the command still does belongs to it.

        From the end of the first part on there are two logs: that of the whole
        command, with a mark in it after every part, and one of the part it is
        at, with a `.part` beside it, which goes when that part is finished. So
        a command that was killed leaves two changes: the unfinished part, to be
        taken back first, and the log of the whole, read up to its last mark."""
        if part is None and self._part_failed:
            return

        def mark() -> None:
            if self.log is not None and (part is None or not self._inner or self._inner.log):
                items, changed = self._after_the_mark()
                if part is None and changed:
                    self._done += 1
                    self._filed |= {f[1:] for f in self._at['files'] if f[1:]}
                self._note_mark(items, (part or self._at)['of'])

        with self._ours():
            self._or_give_up(mark)
            self._at = part
            if self._inner is not None:
                self._inner.part |= part or {'name': None, 'files': []}

    def _after_the_mark(self) -> tuple[list[_Item], bool]:
        """The items something has happened to since the last mark, and whether
        any of them is not as it was then."""
        items = [self.items[n - 1] for n in sorted(self._since)]
        self.look_over(items)
        left = {i.n: self.is_changed(i) and not i.only_a_folder
                and (i.sha or i.now, i.holds, i.edits, i.spelled) for i in items}
        changed = any(how != self._then.get(n, False) for n, how in left.items())
        self._then |= left
        return items, changed

    def _note_mark(self, items: list[_Item], of: int) -> None:
        """Note how everything was left so far, so that it can be taken back
        without what comes next, and start another log for that."""
        for item in items:
            if item.n in self._told or self.is_changed(item):
                self._note(item.final())
        self._mark = {'mark': self._mark.get('mark', 0) + 1, 'parts': self._done, 'of': of,
                      'at': time.time(), 'files': any(self._then.values())}
        self.log.add(self._mark)
        self.log.sync()                       # only then is the log of the part not needed any more
        self._since.clear()
        before, self._inner = self._inner, _Recorder(self.words, line=self.line, covered=self.covered)
        self._inner.places, self._inner.started, self._inner._outer = self.places, self._mark['at'], self
        self._inner.part = {'whole': self.log.number, 'after': self._mark['mark'],
                            'parts': self._done, 'of': of, 'name': None, 'files': []}
        self._unused -= {m.group().lower() for item in items for m in ID_RE.finditer(item.rel)}
        self._inner.minted(sorted(self._unused))      # the next part may use them
        if before is not None:
            before.drop()

    @property
    def _alone(self) -> bool:
        """Whether this log is the one that counts if the command is cut off
        now: there is none for the part that it is at."""
        return self._inner is None or bool(self._inner.stub)

    def drop(self) -> None:
        """Let go of the log of one part: that is finished, and in the log of
        the whole command. (Should it not go, the last mark there says that it
        counts for nothing.)"""
        with self._ours():
            if self.log is not None:
                with contextlib.suppress(OSError):
                    self.log.remove()
            self.close()

    # -- For an undo ----------------------------------------------------------

    def open_log(self, spoiled: str) -> None:
        """Start the log now: its being there, unfinished, is what says that an
        undo was under way. `spoiled` is why that change cannot be made again."""
        with self._ours():
            self.places = _Places(self._root)
            self._note({'undo': self.undo_of, **({'stub': spoiled} if spoiled else {})}, sync=True)

    def go_on(self, begun) -> None:
        """Take up the log of an undo that was cut off, to put it back."""
        with self._ours():
            self.places, self.items, self.by_key = begun.places, begun.items, begun.by_key
            self.log, self.path = begun.go_on(), begun.path
            self._steps, self.stamps = begun.last_step, begun.stamps
            self._told = {i.n for i in self.items}
            # How all of them are now. (No step has the number 0.)
            self._note({'done': 0, 'now': [[i.n, i.now, i.holds, i.edits] for i in self.items]})
            for item in self.items:
                if item.sha:
                    self._note({'left': item.n, 'sha': item.sha})
            self.log.sync()

    @contextlib.contextmanager
    def replacing(self, spare: str, original: _Item | None, remade: bool):
        """An undo has a file ready, and puts it in the place of the one there
        now. That one can be kept as what differs from it. When an undo is
        being put back, the file is `original` itself. `remade` when it was
        made from the one that it replaces."""
        with self._ours() as me:
            self._like, self._remade = spare, remade
            if original is not None:
                ready = self._item(*self.places.name_of(spare))
                self._judge_last_write(me, ready)
                self._writing.discard(ready.n)
                ready.now, ready.holds = _look(ready.path), original.n
                self._ready = original.n
                self._note({'done': self._steps, 'now': [[ready.n, ready.now, original.n, None]]})
        try:
            yield
        finally:
            self._like = self._ready = None

    def past_return(self, plan) -> None:
        """Every file is in its place, and what was moved aside is about to be
        deleted: from here on an undo that is cut off is finished, not put back."""
        with self._ours():
            self._note({'finishing': {'aside': plan.aside, 'tidy': plan.tidy, 'staying': plan.staying}},
                       sync=True)
            self.finishing = True

    # -- Keeping it ------------------------------------------------------------

    def _item(self, base: str, rel: str) -> _Item:
        """The item for a path, looked at now if this is the first time."""
        key = self.key(base, rel)
        item = self.by_key.get(key)
        if item is not None:
            if item.n in self._before_others:
                self._before_others.discard(item.n)
                if not self.as_left(item, _look(item.path)):
                    self._theirs.add(item.n)
            return item
        path = self.places.path_of(base, rel)
        was = _look(path)
        if was != _NONE and _fold('A') == _fold('a'):
            rel = rel[:rel.rfind('/') + 1] + _as_spelled(path, self._listed)
            path = self.places.path_of(base, rel)
        n = len(self.items) + 1
        item = _Item(n, base, rel, path, was, was, holds=None if was == _NONE else n)
        self._note({'item': n, 'base': base, 'path': rel, 'was': was})
        self.items.append(item)
        self.by_key[key] = item
        return item

    def _keep(self, item: _Item, there: tuple, *, outside: bool = False) -> None:
        """What is at this path is about to go. If it is the only place that
        holds a file from before the command, have that file's bytes in the
        log first."""
        owner = self.original(item)
        if (owner is None or there[0] != 'file' or self.stub or owner.n == self._ready
                or 'aside' in (owner.kept or ())):     # whole in a file of its own, since exiftool failed
            return
        if item.holds:
            if owner.lost or owner.kept and 'pieces' not in owner.kept:
                return                        # (pieces of what is here are not enough to make it again)
            if owner is item and there != item.now:
                item.was = item.now = there   # changed by someone else since it was last looked at
                self._note({'was': item.n, 'is': there})
            data, size = _read(item.path, there[1]), there[1]
        else:                                 # made from what is here, so while it is here
            data, size = self.earlier(owner, item.path), owner.kept['size']
        try:
            if outside:
                if self._has_room(2 * size):  # for exiftool to make a whole one as well
                    self._put_aside(owner, item, data)
            elif self.finishing:
                owner.lost = f'{owner.shown} was too big to keep'
            elif self._like and item.holds and self._put_version(owner, item, data, size):
                pass
            elif self.undo_of is not None or self._fits(size):
                self._put_in_log(owner, data)
        except OSError as e:
            if e.errno == errno.ENOSPC or self.undo_of is not None:
                raise
            owner.lost = f'{item.shown} could not be read ({e.strerror or e})'
        if owner.lost:
            self._note({'lost': owner.n, 'why': owner.lost})

    def _fits(self, size: int) -> bool:
        """Whether this much more may be kept; if not, keep nothing."""
        if self.log.size + size > KEEP_BYTES:
            self._give_up('it is too big: the files it changed or deleted come to more than '
                          f'{KEEP_BYTES // (1024 * 1024)} MB')
        return self._has_room(size)

    def _has_room(self, size: int) -> bool:
        """Whether the drive can spare this much; if not, keep nothing. What
        is left of it is for his command."""
        if not self.stub and _free_at(self.path.parent) < size + _SPARE_BYTES:
            self._give_up('there is too little room on the drive to keep the earlier files')
        return not self.stub

    def _put_in_log(self, owner: _Item, data) -> None:
        """Keep a file whole."""
        whole = b''.join(data)
        packed = zlib.compress(whole, 1) if _squeezes(whole) else whole
        kept = {'len': len(packed), 'size': len(whole), 'z': int(packed is not whole),
                'sha': hashlib.sha256(whole).hexdigest()}
        owner.kept = {**kept, 'at': self._note({'keep': owner.n, **kept}, (packed,))}

    def _put_aside(self, owner: _Item, item: _Item, data) -> None:
        """Keep a photo whole in a file of its own while exiftool is at it.
        Which of its bytes are worth keeping is only known afterwards. When
        the log of the whole command has just done so, that same file gets a
        second name for this one."""
        path, size, sha = self.aside(owner), 0, None
        whole = self._outer and self._outer.by_key.get(self.key(item.base, item.rel))
        whole = whole and item.holds and whole.holds and self._outer.original(whole)
        if whole and 'aside' in (whole.kept or ()):
            with contextlib.suppress(OSError):          # not every kind of drive can do that
                os.link(self._outer.aside(whole), path)
                self._asides.add(path)
                size, sha = whole.kept['size'], whole.kept['sha']
        if sha is None:
            found = hashlib.sha256()
            self._asides.add(path)
            with open(path, 'wb') as fh:
                for piece in data:
                    fh.write(piece)
                    found.update(piece)
                    size += len(piece)
                fh.flush()
                os.fsync(fh.fileno())
            sha = found.hexdigest()
        owner.kept = {'aside': owner.n, 'size': size, 'sha': sha}
        self._note(owner.kept)

    def _delete_spares(self, *paths: str) -> None:
        for path in paths:
            with contextlib.suppress(OSError):
                os.unlink(path)
                self._asides.discard(path)

    def _sum_up(self, item: _Item, owner: _Item, beside: list[_Item]) -> None:
        """exiftool is done with a photo: keep what it changed, and let go of
        the whole one, once the disk itself holds the new one and what the log
        says of it. (The log of one part sees to that for the one of the whole
        command.) If exiftool failed, and has left its own file `beside` the
        photo, that may be damaged, and the whole one stays (`undo._waits`)."""
        path = self.aside(owner)
        if item.holds:                        # it changed nothing
            owner.kept = None
            self._note({'unkept': owner.n})
        elif beside:
            self._asides.discard(path)
            item.edits = owner.n
            self._note({**owner.kept, 'on': item.n})
            return
        elif found := _differences(path, item.path):
            self._put_pieces(owner, item, *found)
        elif self._fits(owner.kept['size']):
            self._put_in_log(owner, _read(path))
        self._fingerprint(item)
        if self._alone:
            if item.now[0] == 'file' and not item.holds:
                _to_the_disk(item.path)
            if not self.stub:
                self.log.sync()
        self._delete_spares(path)             # (when a virus scanner has it open, `close` does that)

    def _put_version(self, owner: _Item, item: _Item, data, size: int) -> bool:
        """An undo is about to put a file's earlier version in its place. That
        one stays, so of a photo keep only what sets the two apart, if that is
        little. When it was made from this one, say in any case that the two
        belong together: the log of the command cannot make it a second time
        without this one, so neither may go while the other is needed."""
        name = self.places.name_of(self._like)
        if not isinstance(name, tuple) or not (self._remade or size > 65536):
            return False
        found = _differences(item.path, self._like) if size > 65536 else None
        if found:
            self._put_pieces(owner, self._item(*name), *found)
        elif self._remade:
            self._put_in_log(owner, data)
            self._item(*name).edits = owner.n
        else:
            return False
        return True

    def _put_pieces(self, owner: _Item, on: _Item, kept: dict, data: bytes) -> None:
        """Keep how to make a file from another version of it."""
        packed = zlib.compress(data)
        kept = {**kept, 'len': len(packed), 'z': 1}
        owner.kept = {**kept, 'at': self._note({'keep': owner.n, 'on': on.n, **kept}, (packed,))}
        on.edits = owner.n

    def _was_there(self, item: _Item) -> bool:
        """Whether a file from before the command is at this path, or was."""
        return item.was != _NONE or self.original(item) is not None

    def _begin(self, step: _Step, me: int, *, sync: bool | None = False) -> None:
        """Say what is about to happen, before it does. The disk itself holds
        that (`sync`) before a file from before the command moves, is deleted
        or is written over where it lies, and before exiftool runs: only the
        log could tell then what there was. A record gets a new file in its
        place, so after a power cut the one or the other is there, whole.
        Only the first of those waits, or there might be no log at all, and any
        that the command had moved. Which others were written when the end of
        the log is lost, their dates say (`undo._after_the_log`). An undo waits
        every time: it has to know exactly how far it came."""
        self._steps += 1
        step.n, step.at = self._steps, round(time.time(), 3)
        items = [i for pair in step.pairs for i in pair if i is not None]
        step.before = {i.n: (i.now, i.holds, i.edits) for i in items}
        self._since |= step.before.keys()
        for a, b in step.pairs if self._theirs else ():
            copy = self._copies.get(full := self.places.full(a.path))    # (a file goes to another drive as one)
            for item in filter(None, (a, b, copy if copy and copy.copy_of == full else None)):
                if not item.shared and (a.shared or item.n in self._theirs):
                    item.shared = True        # nobody can take the two apart, so neither is taken back
                    self._note({'shared': item.n})
        if self._ids:
            self._note({'ids': self._ids})
            self._ids = []
        source = self._pair(step.source) if step.source else None
        self.follow(step, source)
        was_there = any(map(self._was_there, items))
        if self.is_undo:
            sync = was_there or step.kind != 'times'      # (the date and mode of its spare file can)
        elif was_there and sync is not None and step.kind != 'times':
            sync = sync or not (self.log and self.log.held) or any(
                (i.holds or i.edits) not in (None, i.n) for i in items)
        self._note({'do': step.kind, 'n': step.n, 'at': step.at, **({'source': source} if source else {}),
                    'pairs': [[a.n, b.n if b else 0] for a, b in step.pairs],
                    'open': sorted(self._writing), **({'sha': step.sha} if step.sha else {})},
                   sync=bool(sync) and self._alone)
        self.waiting[me] = step

    def _look_again(self, item: _Item) -> bool:
        """Look at a file the command wrote: it may have had more to write.
        Returns whether it had."""
        there = _look(item.path)
        if there == item.now:
            return False
        item.now, item.holds, item.edits, item.sha = there, None, None, None
        self._note({'look': item.n, 'now': there})
        self._since.add(item.n)
        return True

    def _fingerprint(self, item: _Item, sha: str | None = None) -> None:
        """Note what is in a file that the command has written. Should it be
        killed later on, that says whether somebody has changed the file since."""
        if item.now[0] != 'file' or item.sha or item.holds:
            return
        if sha is None:
            with contextlib.suppress(OSError):
                sha = _sha_of(item.path)
        if sha:
            item.sha = sha
            self._note({'left': item.n, 'sha': sha})

    def _judge_last_write(self, me: int, *next_ones: _Item) -> None:
        """Judge the last write this thread announced, now that it is over, and
        look again at files that were still being written. `next_ones` are what
        this thread is about to change: another thread's write to one of those
        is over as well."""
        for n in list(self._writing):
            if (not any(n in step.before for step in self.waiting.values())
                    and not self._look_again(self.items[n - 1])):
                self._writing.discard(n)      # two looks alike: it is written
                self._fingerprint(self.items[n - 1])
        for thread, step in list(self.waiting.items()):
            if (thread != me and not any(i in pair for i in next_ones for pair in step.pairs)
                    and (step.kind in _WRITES or not _outcome(step))):
                continue                      # another thread may be in the middle of it
            first = step.pairs[0][0]
            _now, holds, edits = step.before[first.n]
            shas = {a.n: a.sha for a, _b in step.pairs}
            found = self.apply_outcome(step)
            self._since |= {item.n for item, *_state in found}
            for item, *_state in found if step.kind != 'times' else ():
                self._told.add(item.n)
                item.sha = None
                self._writing.discard(item.n)
                self._in_place.discard(item.n)
            if step.kind in ('write', 'copy'):
                for item, now, *_whose in found:
                    if _still_open(step, now):
                        self._writing.add(item.n)
                        self._in_place.add(item.n)
                    self._is_copy_of(item, step.source if now[0] == 'file' else None)
            elif step.kind == 'rename':
                for a, b in step.pairs:
                    if b is not None and b is not a and a.now == _NONE:
                        self._is_copy_of(b, a.copy_of)
                        a.copy_of = None
            self._note({'done': step.n, 'at': round(time.time(), 3),
                        'now': [[i.n, *state] for i, *state in found]})
            if step.kind in ('write', 'copy'):
                self._fingerprint(first)
            elif step.kind == 'rename':
                for a, b in step.pairs:
                    if b is not None and a.now == _NONE:
                        self._fingerprint(b, shas[a.n])
            del self.waiting[thread]
            owner = self.items[(holds or edits) - 1] if holds or edits else None
            if step.kind == 'outside':
                beside = [a for a, _none in step.pairs[1:] if a.now != _NONE]
                if owner is not None and 'aside' in (owner.kept or ()):
                    self._sum_up(first, owner, beside)
                for i in (*beside, first):
                    self._fingerprint(i)

    def _is_copy_of(self, item: _Item, source: str | None) -> None:
        item.copy_of = source
        if source is not None:
            self._copies[source] = item

    def _good_copy(self, item: _Item, there: tuple) -> _Item | None:
        """The copy the command made of this file and has not changed since:
        copying a file to another drive and deleting it is moving it."""
        full = self.places.full(item.path)
        copy = self._copies.get(full)
        if (copy in (None, item) or copy.copy_of != full or there[0] != 'file'
                or self.original(item) is None):
            return None
        at = _look(copy.path)
        if at[0] != 'file' or at[1] != there[1]:
            return None
        if at[1] > _COMPARE_BYTES:
            return copy if abs(at[2] - there[2]) < 2_000_000_000 else None
        with contextlib.suppress(OSError):    # one that cannot be read just now does not count
            return copy if _sha_of(copy.path) == _sha_of(item.path) else None
        return None

    def _note(self, entry: dict, body=None, *, sync: bool = False) -> int:
        """Write one entry in the log, starting it if this is the first."""
        if self.stub:
            return 0
        if self.log is None:
            self.log = _Log(self.places.archive_root / '.cache' / HISTORY_FOLDER, self.ending,
                            self.undo_of, part=self.part is not None)
            self.path = self.log.path
            self.log.add(self._head())
        late = time.monotonic() - self.log.synced > _HOLD_SECONDS and self._alone
        return self.log.add(entry, body, sync=sync or late)

    def _head(self) -> dict:
        key, part = ('part', self.part) if self.part else ('first', self._at)
        return {'fha': _FORMAT, 'words': self.words, 'line': self._line(), 'at': self.started,
                'pid': os.getpid(), 'born': process_start_time(os.getpid()), 'tops': self.places.tops,
                **({key: {**part, 'files': [(*self._pair(f), *seen) for f, *seen in part['files']]}}
                   if part else {})}

    def _line(self) -> str:
        line = self.line() if callable(self.line) else self.line
        return line or ' '.join(['fha', *(shell_quote(w) for w in self.words)])

    def _give_up(self, why: str) -> None:
        """Stop keeping earlier files, and give the disk back what they took:
        his command matters more than its undo. (Not of a photo that may be
        damaged: the log goes on saying where that is.)"""
        if self.stub:
            return
        self.stub = why
        self._delete_spares(*self._asides)
        if self.log is not None:
            try:
                if any('aside' in (i.kept or ()) for i in self.items):
                    self.log.add({'stub': why})
                else:
                    self.log.start_again()
                    self.log.add({**self._head(), 'stub': why})
                    if self._mark:            # the part it is at has a log of its own
                        self.log.add(self._mark)
                self.log.sync()
            except OSError:
                pass

    # -- When the command has finished -----------------------------------------

    def finish(self) -> None:
        """Look at every file once more and close the log. A command that
        changed nothing leaves none."""
        with self._ours():
            cut, inner = self._at is not None, self._inner    # by a part that failed
            if cut and inner is not None:
                inner._at = self._at
                inner.finish()
                cut = inner.log is not None   # else it was put back after all
            alone = cut and inner is not None and inner.ended

            def end() -> None:
                if self.places is not None:
                    self.look_over()
                    self._finish(cut, up_to=self._mark['mark'] if alone else 0)

            if not self._or_give_up(end):
                self.notice = self._notice()
            if inner is not None and not alone:
                inner.drop()                  # it is one change
            if cut and self.failed and not self.notice:
                self.notice = ('To put that one back as it was: '
                               + self._undo_it((inner if alone else self).log.number))
            self.close()

    def _undo_it(self, number: int) -> str:
        """The command that takes this back, with the `--root` that he typed."""
        typed = [root for root in turns.typed_after('--root', self.words) if root]
        return f'{fha_launcher()} undo {number}' + (
            f' --root {_lib.shell_quote(os.path.abspath(typed[-1]))}' if typed else '')

    @property
    def way_back(self) -> str:
        """What he types to undo this, once it is done; `''` when it changed
        nothing, or `notice` says what there is to say."""
        return self._undo_it(self.log.number) if self.ended and not (self.failed or self.notice) else ''

    def close(self) -> None:
        """Let go of the log."""
        with self._ours():
            self._delete_spares(*self._asides)
            if self.log is not None:
                with contextlib.suppress(OSError):
                    self.log.close()

    def look_over(self, items: list[_Item] | None = None) -> None:
        """Judge the last writes, and look at every file once more, or at some
        of them."""
        with self._ours():
            for thread in list(self.waiting):
                self._judge_last_write(thread)
            items = self.items if items is None else items
            for item in items:
                if item.was == _NONE and item.now == _NONE and item.n not in self._in_place:
                    continue                  # a temporary file, long gone
                there = _look(item.path)
                if there == item.now:
                    continue
                if item.n in self._in_place:  # closed only at the end, it may have changed until then
                    self._look_again(item)
                elif item.n in self._told and self._only_touched(item, there):
                    item.now = there          # (else an undo sees that somebody has written it since)
                elif (there == _NONE and item.now[0] == 'file' and item.holds == item.n
                        and not self._let_in):
                    # Gone, and nobody announced it: whatever did that, an undo
                    # that keeps quiet about it would be worse than none.
                    item.now, item.holds = there, None
                    if not item.kept:
                        item.lost = f'{item.shown} is gone, and what was in it was not kept'
                        self._note({'lost': item.n, 'why': item.lost})
            self.respell(items)
            for item in items:
                if (item.now[0] != 'file' or (item.holds and item.now[1] > _COMPARE_MOVED_BYTES)
                        or (item.holds == item.n and not self.is_changed(item))):
                    continue
                if item.sha is None and _look(item.path) == item.now:
                    with contextlib.suppress(OSError):      # its size and date have to do then
                        item.sha = _sha_of(item.path)
                if not item.holds and item.kept and item.sha and item.sha == item.kept['sha']:
                    item.holds, item.edits = item.n, None   # written again just as it was

    def _only_touched(self, item: _Item, there: tuple) -> bool:
        """Whether another program has given a file another date and left what
        is in it alone."""
        with contextlib.suppress(OSError):    # that program may have it open
            return self.as_left(item, there)
        return False

    def _finish(self, cut: bool = False, up_to: int = 0) -> None:
        """Close the log. `cut` when a part of the command failed and is not
        put back, `up_to` the mark before it when it has a log of its own."""
        # (Of a file that somebody wrote just before, size and date have to do
        # when nothing was kept: `_outcome`.)
        changed = [i for i in self.changed() if not self.stub or i.now != i.was or i.spelled]
        if all(i.only_a_folder for i in changed) and not self._missed_one and self.undo_of is None:
            if self.log is not None:
                self.log.remove()
                self.log = None
            self._note_passed_over()
            return
        here = self.carriers()
        gone = [i for i in changed if i.lost and i.n not in here]
        if gone and self.undo_of is None:
            self._give_up(gone[0].lost)
        end = {'end': time.time(), 'files': self.count_files(), **({'cut': True} if cut else {}),
               **({'up_to': up_to} if up_to else {})}
        if self.stub:
            self.notice = self._notice()
            if self.log is None:
                return
            with contextlib.suppress(OSError):
                self.log.add({**end, 'stub': self.stub})
        else:
            for item in self.items:
                if item.n in self._told or self.is_changed(item):
                    self._note(item.final())
            self._note(end, sync=True)
            self.ended = True
            if self.failed and not (self._at or self._mark):    # (or `finish` says it of the part that failed)
                self.notice = ('Not all of this was done. To put back what was changed: '
                               + self._undo_it(self.log.number))
        if not cut or up_to:
            self.log.ended()
        self._forget_cut_filings()
        if self.undo_of is None:
            with contextlib.suppress(OSError, ValueError):     # the next command tries again
                _tidy(self.log.path.parent, self.log.number)

    def _forget_cut_filings(self) -> None:
        """Of a filing that was cut short before, this one may have filed a
        file, from wherever that was by now. Then he has dealt with it, and
        nobody speaks of it any more (`undo.cut_off_now`)."""
        folder = self.log.path.parent
        for n in _history_numbers(folder, 'open') if self._filed else ():
            from undo import _Kept            # only now: every command loads this file
            with contextlib.suppress(_Refused, OSError, *_UNREADABLE):
                cut = _Kept(folder / f'{n:06d}.change', self.places)
                if any(self._filed & {tuple(seen), *(i.now[1:3] for i in cut.places_of(base, rel))}
                       for base, rel, *seen in cut.at.get('files', ())):
                    os.unlink(cut.path.with_suffix('.open'))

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
            seen = dict(json.loads(path.read_text(encoding='utf-8')))
        except (OSError, ValueError, TypeError):
            seen = {}
        seen[turns.verb_in(self.words)] = {'at': time.time(), 'line': self._line(),
                                           'covered': self.covered}
        temp = path.with_suffix(f'.{os.getpid()}.tmp')
        with contextlib.suppress(OSError):
            temp.write_text(json.dumps(seen), encoding='utf-8')
            os.replace(temp, path)


def _all_under(folder: str) -> list[str]:
    """Every path in a folder, parents first, as said from the folder."""
    top = _long(folder)
    out = []

    def stop(e: OSError) -> None:
        raise e
    for here, dirs, files in os.walk(top, onerror=stop):
        dirs.sort()                           # (a disk may have them in any order)
        inside = '' if here == top else os.path.relpath(here, top).replace(os.sep, '/') + '/'
        out += [inside + name for name in dirs + sorted(files)]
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


def _to_the_disk(path: str) -> None:
    """Have the disk itself hold what another program wrote."""
    with contextlib.suppress(OSError), open(_long(path), 'r+b') as fh:
        os.fsync(fh.fileno())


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
                if place < 0:                 # twice as far each time: in a big file, looking takes long
                    at += max(4096, at - done)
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
    if not 0 < len(data) <= _COMPARE_BYTES:
        return False
    sample = data[:65536]
    return len(zlib.compress(sample, 1)) < len(sample) * 0.9


# ── The logs there are ────────────────────────────────────────────────────────

class _Refused(Exception):
    """The plain reason an undo does not start. Nothing has been changed."""


_UNREADABLE = (LookupError, TypeError, ValueError, AttributeError)    # what reading a damaged log may raise


class _Damaged(_Refused):
    """What was kept of a change cannot be read any more."""

    def __init__(self, n: int) -> None:
        self.why = f'What was kept of change {n} is damaged'
        super().__init__(f'{self.why}, so it cannot be used. Nothing was changed.')


def _ends(path: Path) -> tuple[dict, dict]:
    """The first line of a log, and its last one if that is its end. A line
    counts once its newline is there: before that it was cut off."""
    with open(path, 'rb') as fh:
        first = fh.readline()
        head = json.loads(first) if first.endswith(b'\n') else None
        if not isinstance(head, dict) or not {'at', 'line', 'words'} <= head.keys():
            raise ValueError('not a log')
        fh.seek(max(0, os.fstat(fh.fileno()).st_size - 4096))
        last = fh.read().split(b'\n')[-2:]    # what is after the last newline should be nothing
    try:
        end = json.loads(last[0]) if not last[-1] else {}
    except ValueError:
        end = {}
    return head, end if isinstance(end, dict) and 'end' in end else {}


def _finished(path: Path) -> bool:
    """Whether a log was written to its end."""
    try:
        return bool(_ends(path)[1])
    except (OSError, ValueError):
        return False


def _tidy(folder: Path, newest: int) -> None:
    """Drop the oldest changes: past the last KEEP_CHANGES and KEEP_DAYS old,
    and past KEEP_BYTES in all, but before that costs him a change the undos let
    go of what they keep for a --redo. The newest always stays. So does one whose
    undo was cut off, until that is finished, one that is still being made or
    that `_waits`, and with the log of one part the one of the parts before it,
    which says where it belongs."""
    def look() -> dict[int, list[tuple[str, os.stat_result]]]:
        files = {}
        with os.scandir(folder) as entries:   # Windows gives size and date with the names, at no cost
            for entry in entries:
                if m := re.match(r'([0-9]{6,12})\.', entry.name):
                    with contextlib.suppress(OSError):
                        n = int(m[1])         # (of a file that is open they are out of date)
                        st = os.stat(entry.path) if n == newest else entry.stat()
                        files.setdefault(n, []).append((entry.path, st))
        return files

    def size_of(n: int) -> int:               # (a photo that may be damaged does not push the others out)
        return sum(st.st_size for path, st in files[n] if not path.endswith('.aside'))
    files = look()
    if (over := sum(map(size_of, files)) - KEEP_BYTES) > 0:
        from undo import _make_room           # only now: every command loads this file
        _make_room(folder, over)
        files = look()
    total, full, stay = 0, False, {newest}
    for place, n in enumerate(sorted(files, reverse=True)):
        size = size_of(n)
        made = max(st.st_mtime for _path, st in files[n])
        full = full or total + size > KEEP_BYTES
        old = place >= KEEP_CHANGES and time.time() - made > KEEP_DAYS * 86400
        kinds, waits = {os.path.splitext(path)[1]: Path(path) for path, _st in files[n]}, False
        if (full or old) and kinds.keys() & {'.aside', '.open'}:
            from undo import _waits
            waits = _waits(folder, n)
        if n in stay or waits or not (full or old) or any(
                not _finished(kinds[ending]) for ending in ('.undo', '.redo') if ending in kinds):
            total += size
            if '.part' in kinds:
                with contextlib.suppress(OSError, *_UNREADABLE):
                    stay.add(_ends(kinds['.change'])[0]['part']['whole'])
            continue
        shutil.rmtree(folder / 'earlier' / f'{n:06d}', ignore_errors=True)
        for path, _st in sorted(files[n], key=lambda f: f[0].endswith('.change')):    # that one last
            with contextlib.suppress(OSError):
                _delete(Path(path))
