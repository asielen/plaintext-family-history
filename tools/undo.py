#!/usr/bin/env python3
"""
undo.py - fha undo: take back the last change an fha command made (TOOLING §3h).

  fha undo [N] [--yes] [--dry-run] [--no-wait] [--root PATH]
  fha undo --list
  fha undo --redo

Every command that changes the archive is remembered while it runs, in a log
that is written before each thing it does. `fha undo` reads that and puts every
file back as it was, or none. TOOLING §3h says what it does and why.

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
(`000412.redo`).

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
    _Recorder.one_part / _go_on / _note_mark
                             - a command in many parts, each with a log of its own
    _differences             - what sets two versions of a photo apart
    _Change.follow / whole   - where a scan went, and where a photo is whole that
                               exiftool stopped in
    _tidy                    - drops the oldest changes
  Taking back
    _History / _Kept         - the changes kept in .cache/undo, and one of them
    _Kept.torn_photos        - a photo that is half written, and may be whole nowhere
    _plan / _Plan            - what putting a change back would do
    _refuse_shared / _refuse_torn / _refuse_conflicts / _refuse_named_since
                             - the reasons not to do it, in words
    _carry_out               - do it, checking each file again first
    _carry                   - one whole undo or --redo, with a log of its own
    _put_right               - one that stopped part way: put its files back
    _settle_cut_off          - the same, or on to the end, for one that was killed
    cut_off_now / _cut_filing / _where_now
                             - what was cut off and is not settled, for others to say
    plan_undo / run_undo / run_list - the engine -> Result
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
import functools
import hashlib
import itertools
import json
import math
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
    EXIT_CLEAN,
    EXIT_ERRORS,
    EXIT_FAILURE,
    EXIT_WARNINGS,
    GENERATED_REGION_STAMPS_NAME,
    ID_RE,
    GeneratedRegionStamps,
    Result,
    add_no_wait_argument,
    configure_utf8_stdout,
    fha_launcher,
    get_roots,
    heavy_run_lock_or_refusal,
    index_after_write,
    is_generated_text,
    is_working_copy,
    load_fha_yaml,
    path_to_alias,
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
_SPARE_BYTES = 8 * 1024 * 1024                # what is always left free of the drive
_HOLD_SECONDS = 2                             # the disk itself holds what is in a log after so long, and
_JUST_AFTER = 10                              # so long after its last line the rest was done, if that is lost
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
_CHANGED_SINCE = ('file', -1, 0, 0)           # no file looks like this, so it is left alone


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


def _size_and_date(path) -> tuple:
    """What a file is told from others by at a glance; nothing when it is not
    there."""
    with contextlib.suppress(OSError):
        return _look(str(path))[1:3]
    return ()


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
        names: dict[str, dict[str, str]] = {}
        for item in self.items if items is None else items:
            if item.now != _NONE:
                folder, leaf = os.path.split(item.path)
                if folder not in names:
                    names[folder] = {_fold(name): name for name in _names_in(folder)}
                name = names[folder].get(_fold(leaf), leaf)
                item.spelled = None if name == leaf else name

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
            if kept['len'] > _COMPARE_BYTES and not kept['z']:
                yield from _pieces(fh, kept['len'])
                return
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
    how to undo it (`_lib.to_undo`) ends with a line that does."""
    global _recorder
    words = [str(w) for w in words]
    verb = turns.verb_in(words)
    if verb in _OWN_RECORDING:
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
            elif recorder.ended and not recorder.failed and not _lib.way_back_named:
                with contextlib.suppress(OSError):     # (a pipe that nobody reads any more)
                    print(f'To undo: {fha_launcher()} undo {recorder.log.number}', flush=True)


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
                'others_watcher': recorder.others}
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


_LOG_RE = re.compile(r'([0-9]{6,12})\.(change|open|part|undo|redo)')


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
        if self.synced - now > 0.5:           # what follows is written after this (`_judge_cut_short`)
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
        self._listed: dict[str, dict[str, str]] = {}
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
        self._failed = False                  # that one could not be put back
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
            try:
                self._handle(event, args, me)
            except Exception as e:  # noqa: BLE001 - his command goes on whatever happens here
                if self.undo_of is not None:
                    raise
                self._missed_one = True
                self._give_up(f'something went wrong while its earlier files were kept ({e})')
            if self._inner is not None:
                self._inner.see(event, args)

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
        with self._ours():
            try:
                self.look_over([self.items[n - 1] for n in self._in_place | self._writing])
                self._in_place.clear()
                self._writing.clear()
                self._before_others, self._let_in = set(self._told), True
            except Exception as e:  # noqa: BLE001 - as in `see`
                self._missed_one = True
                self._give_up(f'something went wrong while its earlier files were kept ({e})')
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
            self._on_outside(*args, me) if args else self._settle(me)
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
            self._settle(me)                  # what this thread did before that is over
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
        self._settle(me, item)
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
        self._settle(me, a, b)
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
        self._settle(me, item)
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
        self._settle(me, *items)
        items += [self._item(name[0], f'{name[1]}/{rel}') for rel in _all_under(items[0].path)]
        for item in items:
            self._keep(item, _look(item.path))
        self._begin(_Step('remove', [(item, None) for item in items]), me,
                    sync=any(map(self._was_there, items)))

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
        name = self._covers(path, me)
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
            self._begin(_Step('times', [(item, None)]), me)

    def _on_outside(self, path: str, me: int) -> None:
        name = self._covers(path, me)
        if name is None:
            return
        item, beside = self._item(*name), self._item(name[0], name[1] + _BESIDE)
        self._settle(me, item, beside)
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
            self._go_on({'name': str(name), 'of': of, 'files': [(str(f), *_size_and_date(f)) for f in files]})
            yield self._not_put_back
        finally:
            self._go_on(None)

    def _not_put_back(self) -> bool:
        """The part it is at failed. Returns whether it has left anything that
        `fha undo` can put back by itself."""
        kept = self._inner or self
        with self._ours(), contextlib.suppress(Exception):
            self._failed = kept.log is not None and not kept.stub and self._after_the_mark()[1]
        return self._failed

    def _go_on(self, part: dict | None) -> None:
        """A part begins, or one has ended. Whatever was done before this
        moment is finished, unless that part failed and left something: then
        what the command still does belongs to it.

        From the end of the first part on there are two logs: that of the whole
        command, with a mark in it after every part, and one of the part it is
        at, with a `.part` beside it, which goes when that part is finished. So
        a command that was killed leaves two changes: the unfinished part, to be
        taken back first, and the log of the whole, read up to its last mark."""
        if part is None and self._failed:
            return
        with self._ours():
            try:
                if self.log is not None and (part is None or not self._inner or self._inner.log):
                    items, changed = self._after_the_mark()
                    if part is None and changed:
                        self._done += 1
                        self._filed |= {f[1:] for f in self._at['files'] if f[1:]}
                    self._note_mark(items, (part or self._at)['of'])
            except Exception as e:  # noqa: BLE001 - as in `see`
                self._missed_one = True
                self._give_up(f'something went wrong while its earlier files were kept ({e})')
            self._at = part
            if self._inner is not None:
                self._inner.part |= part or {'name': None, 'files': []}

    def _after_the_mark(self) -> tuple[list[_Item], bool]:
        """The items something has happened to since the last mark, and whether
        any of them is not as it was then."""
        items = [self.items[n - 1] for n in sorted(self._since)]
        self.look_over(items)
        left = {i.n: self.is_changed(i) and (i.sha or i.now, i.holds, i.edits, i.spelled) for i in items}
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

    def go_on(self, begun: '_Kept') -> None:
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
                self._settle(me, ready)
                self._writing.discard(ready.n)
                ready.now, ready.holds = _look(ready.path), original.n
                self._ready = original.n
                self._note({'done': self._steps, 'now': [[ready.n, ready.now, original.n, None]]})
        try:
            yield
        finally:
            self._like = self._ready = None

    def past_return(self, plan: '_Plan') -> None:
        """Only files too big to keep a second time are left to do: from here
        on an undo that is cut off is finished, not put back."""
        with self._ours():
            self._note({'finishing': {'last': plan.last, 'tidy': plan.tidy, 'staying': plan.staying,
                                      'done': 0}}, sync=True)
            self.finishing = True

    def at_step(self, n: int) -> None:
        """All of the last steps before number `n` are done."""
        with self._ours():
            self._note({'step': n}, sync=True)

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
                owner.lost = f'{item.shown} was too big to keep'
            elif self._like and item.holds and self._put_version(owner, item, data, size):
                pass
            elif self.undo_of is not None or self._fits(size):
                self._put_in_log(owner, data, size)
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

    def _put_in_log(self, owner: _Item, data, size: int) -> None:
        """Keep a file whole."""
        sha = hashlib.sha256()
        keep = {'keep': owner.n}
        if size > _COMPARE_BYTES:             # a piece at a time, as it is, and then the fingerprint
            def passing():
                for piece in data:
                    sha.update(piece)
                    yield piece
            kept = {'len': size, 'size': size, 'z': 0, 'sha': None}
            kept['at'] = self._note({**keep, **kept}, passing())
            kept['sha'] = sha.hexdigest()
            self._note({'kept': owner.n, 'sha': kept['sha']})
        else:
            whole = b''.join(data)
            sha.update(whole)
            packed = zlib.compress(whole, 1) if _squeezes(whole) else whole
            kept = {'len': len(packed), 'size': len(whole), 'z': int(packed is not whole),
                    'sha': sha.hexdigest()}
            kept['at'] = self._note({**keep, **kept}, (packed,))
        owner.kept = kept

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
        photo, that may be damaged, and the whole one stays (`_waits`)."""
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
            self._put_in_log(owner, _read(path, owner.kept['size']), owner.kept['size'])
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
            self._put_in_log(owner, data, size)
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
        the log is lost, their dates say (`_after_the_log`). An undo waits every
        time: it has to know exactly how far it came."""
        self._steps += 1
        step.n, step.at = self._steps, round(time.time(), 3)
        items = [i for pair in step.pairs for i in pair if i is not None]
        step.before = {i.n: (i.now, i.holds, i.edits) for i in items}
        self._since |= step.before.keys()
        for a, b in step.pairs if self._theirs else ():
            for item in filter(None, (a, b)):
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

    def _settle(self, me: int, *next_ones: _Item) -> None:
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
            try:
                if self.places is not None:
                    self.look_over()
                    self._finish(cut, up_to=self._mark['mark'] if alone else 0)
            except Exception as e:  # noqa: BLE001 - the command itself has done its work
                if self.undo_of is not None:
                    raise
                self._give_up(f'something went wrong while its earlier files were kept ({e})')
                self.notice = self._notice()
            if inner is not None and not alone:
                inner.drop()                  # it is one change
            if cut and self.failed and not self.notice:
                self.notice = ('To put that one back as it was: '
                               f'{fha_launcher()} undo {(inner if alone else self).log.number}')
            self.close()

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
                self._settle(thread)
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
        changed = self.changed()
        if not changed and not self._missed_one and self.undo_of is None:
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
                               f'{fha_launcher()} undo {self.log.number}')
        if not cut or up_to:
            self.log.ended()
        self._settle_filings()
        if self.undo_of is None:
            with contextlib.suppress(OSError, ValueError):     # the next command tries again
                _tidy(self.log.path.parent, self.log.number)

    def _settle_filings(self) -> None:
        """Of a filing that was cut short before, this one may have filed a
        file, from wherever that was by now. Then he has dealt with it, and
        nobody speaks of it any more (`cut_off_now`)."""
        folder = self.log.path.parent
        for n in _history_numbers(folder, 'open') if self._filed else ():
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


def _to_the_disk(path: str) -> None:
    """Have the disk itself hold what another program wrote."""
    with contextlib.suppress(OSError), open(_long(path), 'r+b') as fh:
        os.fsync(fh.fileno())


def _is_made_of(path: str, new: str, old: str | None = None) -> bool:
    """Whether every bit of a file is what one of two others has at the same
    place: the one that was being copied over the other when that was cut off.
    Without an `old` one there was nothing yet, and what is not written may
    read as zeros. False as well when one of them cannot be read."""
    try:
        with (open(_long(path), 'rb') as fh, open(_long(new), 'rb') as a,
              open(_long(old), 'rb') if old else contextlib.nullcontext() as b):
            size, other, before = (os.fstat(f.fileno()).st_size if f else 0 for f in (fh, a, b))
            if not min(other, before) <= size <= max(other, before):
                return False
            while piece := fh.read(65536):
                one, two = a.read(65536), b.read(65536) if b else bytes(len(piece))
                # Where the shorter one ends, the longer one goes on.
                either = (one + two[len(one):])[:len(piece)], (two + one[len(two):])[:len(piece)]
                for at in range(0, len(piece), 512) if piece not in either else ():
                    part, x, y = (data[at:at + 512] for data in (piece, *either))
                    # (The writing may have ended in the middle of it.)
                    if not any(part[(n := len(os.path.commonprefix((part, p)))):] == q[n:]
                               for p, q in ((x, y), (y, x))):
                        return False
    except OSError:
        return False
    return True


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
    if not data:
        return False
    sample = data[:65536]
    return len(zlib.compress(sample, 1)) < len(sample) * 0.9


def _tidy(folder: Path, newest: int) -> None:
    """Drop the oldest changes: past the last KEEP_CHANGES and KEEP_DAYS old,
    and past KEEP_BYTES in all. The newest always stays. So does one whose undo
    was cut off, until that is finished, one that is still being made or that
    `_waits`, and with the log of one part the one of the parts before it, which
    says where it belongs."""
    files: dict[int, list[tuple[str, os.stat_result]]] = {}
    with os.scandir(folder) as entries:       # Windows gives size and date with the names, at no cost
        for entry in entries:
            if m := re.match(r'([0-9]{6,12})\.', entry.name):
                with contextlib.suppress(OSError):
                    n = int(m[1])             # (of a file that is open they are out of date)
                    st = os.stat(entry.path) if n == newest else entry.stat()
                    files.setdefault(n, []).append((entry.path, st))
    total, full, stay = 0, False, {newest}
    for place, n in enumerate(sorted(files, reverse=True)):
        # (A photo that may be damaged does not push the others out.)
        size = sum(st.st_size for path, st in files[n] if not path.endswith('.aside'))
        made = max(st.st_mtime for _path, st in files[n])
        full = full or total + size > KEEP_BYTES
        old = place >= KEEP_CHANGES and time.time() - made > KEEP_DAYS * 86400
        kinds = {os.path.splitext(path)[1]: Path(path) for path, _st in files[n]}
        if n in stay or not (full or old) or any(
                not _finished(kinds[ending]) for ending in ('.undo', '.redo') if ending in kinds) or (
                kinds.keys() & {'.aside', '.open'} and _waits(folder, n)):
            total += size
            if '.part' in kinds:
                with contextlib.suppress(OSError, *_UNREADABLE):
                    stay.add(_ends(kinds['.change'])[0]['part']['whole'])
            continue
        shutil.rmtree(folder / 'earlier' / f'{n:06d}', ignore_errors=True)
        for path, _st in sorted(files[n], key=lambda f: f[0].endswith('.change')):    # that one last
            with contextlib.suppress(OSError):
                _delete(Path(path))


def _waits(folder: Path, n: int) -> bool:
    """Whether a change is not settled yet: its command is still at work, or was
    cut off, and a photo may be damaged or a filing is neither finished nor put
    back. What is kept of it may be the only way then. (So it stays as well when
    that cannot be told now, because his photos are on a drive that is not
    plugged in, say.)"""
    history = _History(folder.parent.parent)
    try:
        head, end = _ends(history.path(n))
        if not end and _at_work(head):
            return True
        entry = history.glance(n)
        if entry is None or entry['state'] == 'taken back':
            return False
        change = history.change(n)
        return bool(any(history.places.missing(i.base) for i in change.items) or change.torn_photos()
                    or any('aside' in ((change.original(i) or i).kept or ()) for i in change.items
                           if i in change.damaged or i.now == _CHANGED_SINCE)
                    or entry['state'] == 'cut short' and _is_filing(entry['words'])
                    and change.at.get('name') and 'text' in _cut_filing(history, entry, change))
    except (_Refused, ValueError):            # he has gone on with it some other way, or it never began
        return False
    except OSError:
        return True


def _delete(path: Path) -> None:
    """Delete a file of the history, also one marked read-only."""
    _unlock(str(path))
    _patiently(os.unlink, str(path))


# ── Taking back ───────────────────────────────────────────────────────────────

def _entries(path: Path):
    """What the lines of a log say, up to one that was cut off: each with the
    place in the file where the bytes it speaks of begin, and where the next
    line does."""
    size = path.stat().st_size
    with open(path, 'rb') as fh:
        for line in iter(fh.readline, b''):
            try:
                entry = json.loads(line) if line.endswith(b'\n') else None
            except ValueError:
                entry = None
            at = fh.tell()
            if entry is None or at + entry.get('len', -1) + 1 > size:
                return                        # it was cut off while writing this
            if 'len' in entry:
                fh.seek(at + entry['len'] + 1)
            yield entry, at, fh.tell()


class _Kept(_Change):
    """A change, or an undo, read back from its log in `.cache/undo`."""

    def __init__(self, path: Path, places: _Places, up_to: int = 0) -> None:
        """All of it, or `up_to` a mark: only the parts that were finished
        then, when the one after them is a change by itself."""
        super().__init__(places)
        self.path = path
        self.is_undo = path.suffix != '.change'
        self.number = int(path.stem)
        self.head: dict = {}
        self.end: dict | None = None
        self.stub: str | None = None
        self.finishing: dict | None = None    # an undo: the steps left past the point of return
        self.good = 0                         # how far the log is whole
        self.since: float | None = None       # of one that was cut off: when it says something last
        self.last_step = 0
        self.mark: dict | None = None         # a part was finished, and nothing begun after that
        self._first: dict | None = None       # or it had not come to the end of this one yet
        self._open: set[int] = set()          # items that were still being written then
        self._begun: dict[int, float] = {}    # when the command began to write each of its items
        self.ids: set[str] = set()            # that the command minted
        self._at_photos: list[_Step] = []     # exiftool was at these when it was cut off
        self._failed: _Step | None = None     # or had just stopped, and left its own file there
        self.damaged: list[_Item] = []        # and these it left half written (`torn_photos`)
        self._read(up_to)

    def _read(self, up_to: int) -> None:
        for entry, at, after in _entries(self.path):
            self._take(entry, at)
            self.good = after
            if up_to and entry.get('mark') == up_to:
                self.end = {'end': entry['at']}
                break
        self.unended = self.end is None or bool(up_to)    # its log does not say how it ended
        if self.end is None:
            if _finished(self.path):
                raise ValueError('a line in the middle cannot be read')
            # Only one undo runs at a time, so the log of one that is not
            # finished was cut off; a command may still be at work.
            if self.path.suffix != '.change' or not _at_work(self.head):
                self._judge_cut_short()
        else:
            self.since = self.end.get('since')
        for item in self.items:
            if item.kept and 'aside' in item.kept and not os.path.exists(self.aside(item)):
                item.kept = None

    def finish(self, log: _Log | None = None, **more) -> None:
        """Write down how something that was cut off stands now, so that it is
        not judged by the disk again when that has changed."""
        end = {'end': self.end['end'] if self.end else self.path.stat().st_mtime,
               'files': self.count_files(), 'since': self.since, **more}
        log = log or self.go_on()
        try:
            for item in self.items:
                log.add(item.final())
            log.add(end, sync=True)
        finally:
            log.close()
        self.end, self.unended = end, False

    def go_on(self) -> _Log:
        """The log itself, to be gone on with where it broke off."""
        return _Log(self.path.parent, self.path.suffix, self.number, size=self.good)

    @property
    def at(self) -> dict:
        """How far a command in many parts was when it was cut off: the `name`
        and the `files` of the part it was at, after so many `parts` `of` all.
        With no name in it, it was between two of them, or this is the log of
        those that were finished."""
        if not self.unended and not self.end.get('cut'):
            return {}
        return self.head.get('part') or self.mark or {'parts': 0, **(self._first or {})}

    def _take(self, entry: dict, at: int) -> None:
        """One line of the log."""
        self.since = entry.get('at', self.since)
        if 'fha' in entry:
            if entry['fha'] != _FORMAT:
                raise _Refused(f'Change {self.number} was kept by another version of fha, which '
                               'this one cannot read. Nothing was changed.')
            self.head, self.stub, self._first = entry, entry.get('stub'), entry.get('first')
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
        elif 'keep' in entry or 'aside' in entry:
            n = entry.get('keep') or entry['aside']
            self.items[n - 1].kept = {**entry, 'at': at}
            if 'on' in entry:
                self.items[entry['on'] - 1].edits = n
        elif 'kept' in entry:
            self.items[entry['kept'] - 1].kept['sha'] = entry['sha']
        elif 'unkept' in entry:
            self.items[entry['unkept'] - 1].kept = None
        elif 'left' in entry:
            item = self.items[entry['left'] - 1]
            item.sha = entry['sha']
            if self._failed and item is self._failed.pairs[0][0]:
                self._failed = None
        elif 'lost' in entry:
            self.items[entry['lost'] - 1].lost = entry['why']
        elif 'shared' in entry:
            self.items[entry['shared'] - 1].shared = True
        elif 'look' in entry:
            item = self.items[entry['look'] - 1]
            item.now, item.holds, item.edits, item.sha = tuple(entry['now']), None, None, None
        elif 'do' in entry:
            pairs = [(self.items[a - 1], self.items[b - 1] if b else None)
                     for a, b in entry['pairs']]
            step = _Step(entry['do'], pairs, sha=entry.get('sha'), n=entry['n'], at=entry['at'],
                         source=self.places.path_of(*entry['source']) if 'source' in entry else None)
            step.before = {i.n: (i.now, i.holds, i.edits) for pair in pairs for i in pair if i}
            self.follow(step, entry.get('source'))
            self.waiting[step.n] = step
            self.last_step = step.n
            self.mark = None
            self._open = set(entry['open'])
            if step.kind == 'write':
                self._begun |= dict.fromkeys(step.before, step.at)
        elif 'done' in entry:
            step = self.waiting.pop(entry['done'], None)
            if step is None:                  # an undo that was cut off is being put back (`go_on`)
                self.waiting.clear()
                self._open = set()
            for n, now, holds, edits in entry['now']:
                item = self.items[n - 1]
                item.now, item.holds, item.edits = tuple(now), holds, edits
                if step is None or step.kind != 'times':
                    item.sha = None           # it had one if a part was finished before this
                    self._open.discard(n)
                    if step and _still_open(step, now):
                        self._open.add(n)
            if step and step.kind == 'outside' and any(b.now != _NONE for b, _none in step.pairs[1:]):
                self._failed = step           # until the log says what that left in the photo
        elif 'mark' in entry:
            self.mark, self._first = entry, None
            self._open = set()                # how each of them was left has just been said
        elif 'final' in entry:
            item = self.items[entry['final'] - 1]
            now, item.holds, item.edits = entry['now']
            item.now, item.sha, item.spelled = tuple(now), entry['sha'], entry['spelled']
        elif 'ids' in entry:
            self.ids.update(rid.lower() for rid in entry['ids'])
        elif 'stamps' in entry:
            self.stamps = entry['stamps'] | self.stamps
        elif 'finishing' in entry:
            self.finishing = entry['finishing']
        elif 'step' in entry:
            self.finishing['done'] = entry['step']
        elif 'end' in entry:
            self.end, self.stub = entry, entry.get('stub', self.stub)
        elif 'stub' in entry:
            self.stub = entry['stub']

    def _judge_cut_short(self) -> None:
        """The command was cut off: its last write may or may not have
        happened, so look.

        Of every other file the log says what the command left in it. Of one
        that it was writing just then it does not, and the file may be the
        command's work or somebody else's. A copy that was under way shows by
        what is in it. Any other file is taken for the command's own when it
        was written while the command was at it, and for changed since when it
        is older than that or more than two seconds later."""
        noted = {}                            # number -> (its state then, since when, what it is a copy of)
        for item in (self.items[n - 1] for n in self._open):
            if not self.as_left(item, _look(item.path)):     # (it may have had more to write)
                # Its date may be older than the command, which can set that.
                since = max(self._begun.get(item.n, 0), item.now[2] / 1e9 if item.now[0] == 'file' else 0)
                noted[item.n] = (item.now, None, None), since, None
        for item in self.items:               # a file that an undo made, whatever date it has given it since
            if _SPARE_RE.search(item.rel) and not (item.holds or item.edits):
                noted[item.n] = ((), None, None), 0, None
        if self._failed:
            self._at_photos.append(self._failed)
        for step in self.waiting.values():
            if step.kind == 'outside':
                self._at_photos.append(step)            # `torn_photos` looks at those
            elif step.kind in ('write', 'copy'):
                noted |= {n: (before, step.at, step.source) for n, before in step.before.items()}
            for item, *_state in self.apply_outcome(step):
                if step.kind not in _WRITES:
                    noted.pop(item.n, None)   # moved, or another file is there now
                if step.kind != 'times':
                    item.sha = None
        self.respell()
        stopped = self.path.stat().st_mtime
        for n, ((then, holds, _edits), since, source) in noted.items():
            item = self.items[n - 1]
            there = _look(item.path)
            if there == then:                 # it was about to begin, unless this is by chance
                kept = self.items[holds - 1].kept if holds else None
                if kept and _sha_of(item.path) == kept['sha']:
                    item.holds = holds
                continue
            if there[0] != 'file':
                continue
            if _SPARE_RE.search(item.rel):
                own = True                    # an undo gave it that name
            elif source:
                own = _is_made_of(item.path, source)
            else:
                coarse = 0.05 if there[2] % 1_000_000_000 else 2     # a USB stick may round so much
                own = since - coarse <= there[2] / 1e9 <= stopped + 2 + coarse
            item.now, item.holds, item.edits = (there, None, None) if own else (
                _CHANGED_SINCE, item.holds, item.edits)
            item.sha = None

    def torn_photos(self) -> list[tuple[_Item, _Item]]:
        """The photos that may be damaged, and are whole nowhere unless in the
        file that exiftool left beside them (TOOLING §3h says how that
        comes about). Those that are half written, and whole elsewhere, are put
        in `damaged`.

        Of a photo exiftool was at when the command was cut off, this first
        makes sure what is there now: the photo as it was, or nothing but bytes
        of that and of the new one, which is beside it still. Anything else is
        taken for changed since."""
        while self._at_photos:
            step = self._at_photos.pop()
            photo = step.pairs[0][0]
            there, beside = _look(photo.path), self.by_key[self.key(photo.base, photo.rel + _BESIDE)].path
            if there[0] != 'file':
                continue
            _now, holds, edits = step.before[photo.n]
            photo.now, photo.sha = there, _sha_of(photo.path, sys.maxsize)
            if photo.sha == step.sha:
                photo.holds, photo.edits = holds, edits
                continue
            photo.holds, photo.edits = None, holds or edits
            if _look(beside)[0] != 'file' or photo.sha != _sha_of(beside, sys.maxsize) and not (
                    (whole := self.whole(photo)) and _is_made_of(photo.path, beside, whole)):
                photo.now, photo.sha = _CHANGED_SINCE, None
        torn = []
        for beside in self.items:
            photo, left = self.photo_of(beside), _look(beside.path)[0] == 'file'
            if photo is None or beside.now[0] != 'file':
                continue                      # what is there now, if anything, is of a later command
            if _look(photo.path)[0] != 'file':       # perhaps the command itself has put it back
                home = self.first_at(photo)
                photo = self.by_key.get(self._moved.get(home, home), photo)
            there = _look(photo.path)
            sha = _sha_of(photo.path, sys.maxsize) if there[0] == 'file' else None
            new = _sha_of(beside.path, sys.maxsize) if left else beside.sha
            if not left:                      # he has done with it, and may have put it in the photo's place
                if sha == new:
                    photo.now, photo.holds, photo.sha = there, None, sha
                beside.now, beside.sha = _NONE, None
            as_left = self.as_left(photo, there, careful=True)
            if sha == new or photo.holds and as_left:   # (the command has put another file in its place)
                continue
            whole = self.whole(photo)
            if whole is None and left:
                torn.append((photo, beside))
            elif whole != photo.path and as_left and photo not in self.damaged:
                self.damaged.append(photo)
        return torn


def _at_work(head: dict) -> bool:
    """Whether the command that began a log is still running."""
    pid, born = head.get('pid'), head.get('born')
    if not pid_is_running(pid):
        return False
    now = process_start_time(pid)
    return born is None or now is None or abs(now - born) < 2


class _History:
    """The changes kept in `.cache/undo`.

    There may be thousands, and opening them all takes half a minute where a
    virus scanner looks at each, so a log is opened only when it matters. One
    that is in `numbers` may turn out to be none: `glance` says None then."""

    def __init__(self, archive_root: str | Path) -> None:
        self.archive_root = Path(archive_root)
        self.folder = self.archive_root / '.cache' / HISTORY_FOLDER
        self.places = _Places(archive_root)
        self.numbers = _history_numbers(self.folder)
        self.open = _history_numbers(self.folder, 'open')                 # still running, or cut off
        self.touched = _history_numbers(self.folder, 'undo', 'redo')      # taken back, or begun to be
        self.marks: dict[int, dict] = {}      # a command cut off in one of its parts -> its last mark
        self.parts: dict[int, int] = {}       # the log of that part -> the one of the whole command
        for n in _history_numbers(self.folder, 'part'):
            with contextlib.suppress(OSError, ValueError, LookupError):   # (gone, or never begun)
                head, end = _ends(self.path(n))
                part = head['part']
                mark = self._last_mark(part['whole'])
                if mark and mark['mark'] == part['after'] and 'stub' not in {**head, **end}:
                    self.marks[part['whole']], self.parts[n] = mark, part['whole']
        # Finished parts that changed nothing are no change.
        self.numbers = [n for n in self.numbers if n not in self.marks or self.marks[n]['files']]

    def path(self, n: int, ending: str = '.change') -> Path:
        return self.folder / f'{n:06d}{ending}'

    def _last_mark(self, n: int) -> dict | None:
        """What the log of a command says of the last part that it finished,
        when the command was cut off after that."""
        mark = None
        with contextlib.suppress(OSError, ValueError, AttributeError):
            head, end = _ends(self.path(n))
            if end.get('cut') if end else not _at_work(head):
                for entry, _at, _after in _entries(self.path(n)):
                    mark = entry if 'mark' in entry else mark
        return mark

    def glance(self, n: int) -> dict | None:
        """A change's first and last lines: enough to list it by."""
        try:
            head, end = _ends(self.path(n))
        except (OSError, ValueError):
            return None                       # gone meanwhile, or cut off before its first line
        if 'part' in head and n not in self.parts:
            return None                       # that part was finished, or is not over: all is in the whole
        if n in self.marks and not end:
            end = {'end': self.marks[n]['at'], 'cut': True}
        out = {**head, **end, 'n': n, 'state': ''}
        if self.cut_off(n):
            out['state'] = 'partly taken back'
        elif self.undone(n):
            out['state'] = 'taken back'
        elif out.get('stub'):
            out['state'] = 'cannot be taken back'
        elif not end and _at_work(head):
            out['state'] = 'still running'
        elif not end or end.get('cut'):
            out['state'] = 'cut short'
        return out

    def named(self, n: int) -> str:
        """A change as he knows it: its number, what he typed and when."""
        entry = self.glance(n)
        return f'Change {n} (`{_cut(entry["line"], 80)}`, {_when(entry["at"])})'

    def undone(self, n: int) -> bool:
        """Whether change `n` has been taken back: its undo is finished, and
        it has not been made again since."""
        return _finished(self.path(n, '.undo')) and not _finished(self.path(n, '.redo'))

    def cut_off(self, n: int) -> str | None:
        """The ending of the log of an undo of `n`, or of a --redo of it, that
        was cut off part way."""
        return next((ending for ending in ('.redo', '.undo')
                     if (path := self.path(n, ending)).exists() and not _finished(path)), None)

    def can_redo(self, n: int) -> bool:
        """Whether change `n`, which was taken back, can be made again."""
        try:
            return not _unkept(self.change(n, '.undo'))
        except _Refused:                      # that log is damaged
            return False

    def last_cut_off(self) -> tuple[int, float] | tuple[None, float]:
        """The change whose undo was cut off part way, and when that undo was
        begun: the latest, should there be two."""
        begun = [(_began(self.path(n, ending)), n) for n in self.touched
                 if (ending := self.cut_off(n)) and self.glance(n)]
        return max(begun)[::-1] if begun else (None, 0.0)

    def change(self, n: int, ending: str = '.change') -> _Kept:
        try:
            end = _ends(self.path(n))[1] if ending == '.change' else {}
            up_to = end.get('up_to', 0) if end else self.marks.get(n, {}).get('mark', 0)
            return _Kept(self.path(n, ending), self.places, 0 if ending != '.change' else up_to)
        except _UNREADABLE as e:
            raise _Damaged(n) from e

    def last(self, before: float = math.inf) -> int | None:
        """The change `fha undo` takes back: the newest that still stands (of
        those `before` that number)."""
        return next((n for n in reversed(self.numbers)
                     if n < before and not self.undone(n) and self.glance(n)), None)

    def last_undone(self) -> int | None:
        """The change `fha undo --redo` makes again: the last one taken back."""
        return max((n for n in self.touched if self.undone(n) and self.glance(n)), default=None,
                   key=lambda n: _began(self.path(n, '.undo')))

    def newer_than(self, change: _Kept) -> list[_Kept]:
        """Every change that still stands and was made after this one, or
        while it was being made."""
        out, began = [], change.head['at']
        for n in self.numbers:
            if n == change.number or n < change.number and self._written(n) + 2 < began:
                continue                      # (that one had ended by then: no need to open it)
            entry = self.glance(n)
            if entry and entry['state'] != 'taken back' and self._ended(entry) > began:
                with contextlib.suppress(_Refused):
                    out.append(self.change(n))
        return out

    def _written(self, n: int) -> float:
        """When something was last added to a log."""
        with contextlib.suppress(OSError):
            return self.path(n).stat().st_mtime
        return 0.0                            # it is gone

    def _ended(self, entry: dict) -> float:
        """When a command ended: now if it is still at work, and with the last
        line of its log if it was killed."""
        if 'end' in entry or entry['state'] == 'still running':
            return entry.get('end', time.time())
        return self._written(entry['n'])

    def settle_newer(self, n: int) -> None:
        """Write down how a command that was cut off later than change `n` left
        its files. Only the disk says so, and to undo `n` may change that. (It
        does not say so while a still newer change to them stands.)"""
        for m in self.numbers:
            if (m > n and (self.glance(m) or {}).get('state') == 'cut short'
                    and not _finished(self.path(m))):
                with contextlib.suppress(_Refused, OSError):
                    other = self.change(m)
                    if not (any(other.by_key.keys() & c.by_key.keys() for c in self.newer_than(other))
                            or other.torn_photos()):
                        other.finish(cut=True)

    def passed_over(self, since: float) -> list[dict]:
        """Commands since then that `fha undo` does not cover."""
        try:
            seen = json.loads((self.folder / 'passed-over.json').read_text(encoding='utf-8'))
            return sorted((e for e in seen.values() if e['at'] > since), key=lambda e: e['at'])
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return []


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


def _began(path: Path) -> float:
    """When a log was started."""
    try:
        return _ends(path)[0]['at']
    except (OSError, ValueError):             # cut off in its very first line
        return path.stat().st_mtime


# What happens to a file, as he reads it before he says yes: for an undo, and
# for making the change again.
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


def _where_cut(at: dict) -> str:
    """How far a command in many parts was when it was cut off (`_Kept.at`):
    ' at letter.jpg, after 11 of 50'."""
    name, done = at.get('name'), at.get('parts')
    return ','.join([f' at {name}'] * bool(name) + [f' after {done} of {at.get("of")}'] * bool(done))


def _the_ones(n: int) -> str:
    return 'the one' if n == 1 else f'the {n:,}'


def _about_the_cut(history: _History, change: _Kept) -> str:
    """What he should know before a command that was cut off is taken back."""
    part, name, done = change.head.get('part'), change.at.get('name'), change.at.get('parts')
    if not name and not done:
        return 'That command was cut off before it finished. This takes back what it did do.'
    said = f'That command was cut short{_where_cut(change.at)}. This '
    if not name and not part:
        rest = next((n for n, whole in history.parts.items()
                     if whole == change.number and not history.undone(n)), None)
        return (f'{said}takes back {_the_ones(done)} that ' + ('was' if done == 1 else 'were')
                + ' finished.' + (f' What it had begun after that is change {rest}.' if rest else ''))
    stay = '' if not _before_that(history, change) else (
        f' {_the_ones(done).capitalize()} before that '
        + ('stays as it is.' if done == 1 else 'stay as they are.'))
    return said + (f'puts {name} back.' if name else 'takes back what it had begun after that.') + stay


def _before_that(history: _History, change: _Kept) -> int | None:
    """The change that has the finished parts, when this is the one after them."""
    part = change.head.get('part')
    return part['whole'] if part and part['parts'] and part['whole'] in history.numbers and (
        not history.undone(part['whole'])) else None


def _describe(change: _Change, redo: bool = False, staying=()) -> list[tuple[str, list[str]]]:
    """What taking a change back (or making it again) does to each file:
    [(a heading, the files)]. Told from the change alone, so it reads the same
    however often it is started. Of the files that the command made, those
    `staying` (their numbers) are left out."""
    out: dict[str, list[str]] = {}
    changed = change.changed()
    carriers = change.carriers()
    moved = {_fold(k.path): _fold(own.path) for k in changed    # folders: new place -> old place
             if k.now == ('folder',) and k.was == _NONE and (own := change.original(k))}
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
            if item.n not in staying:
                say('delete', item.shown)
        elif item.was == item.now == ('folder',):
            say('name', f'{item.shown}/')
        elif 'folder' in (item.was[0], item.now[0]):
            if item.n in carriers or own is not None or _fold(item.path) in above_a_change:
                continue                      # said already, or plain from the files in it
            say('make' if item.was[0] == 'folder' else 'empty', f'{item.shown}/')
    return list(out.items())


@dataclasses.dataclass
class _Plan:
    """How to put one change back, worked out from the disk as it is now. A
    step is ('folder', from, to), ('make', folder), ('write', path, what is
    there, the number of the item, the version it is made from), ('move',
    from, to, what is there, what is at the other end) or ('delete', path,
    what is there)."""
    change: _Change
    steps: list = dataclasses.field(default_factory=list)
    last: list = dataclasses.field(default_factory=list)      # after these there is no way back
    done: int = 0                                             # how many of those are done already
    tidy: list = dataclasses.field(default_factory=list)      # ('as', file, as it was, as it is now)
                                                              # or ('empty', folder)
    conflicts: list = dataclasses.field(default_factory=list) # (item, what is there now)
    missing: list = dataclasses.field(default_factory=list)   # folders on a drive that is not there
    staying: list = dataclasses.field(default_factory=list)   # (a folder that holds other files now, 0)
                                                              # or (the only copy of a file, its number)
    left: list = dataclasses.field(default_factory=list)      # of files changed after it was cut off
    need: int = 0                                             # bytes that must be free on the drive


def _depth(item: _Item) -> int:
    return item.rel.count('/')


class _Spot:
    """A file or folder in the plan's own picture of the disk: moving a folder
    in it takes everything inside along, however much that is. `here` is where
    it is on the disk itself, where nothing has moved yet."""
    __slots__ = ('name', 'within', 'inside', 'here')

    def __init__(self, name: str = '', within: '_Spot | None' = None) -> None:
        self.name, self.within = name, within
        self.inside: dict[str, _Spot] = {}
        self.here = os.path.join(within.here, name) if within else ''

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

    def on_disk(self, path: str) -> str:
        """Where on the disk itself the thing is that has this path once
        everything has moved."""
        spot, names = self, list(Path(path).parts)
        while names and (below := spot.inside.get(_fold(names[0]))):
            spot = below
            del names[0]
        return os.path.join(spot.here, *names)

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


def _plan(change: _Change, careful: bool = False, mending: bool = False) -> _Plan:
    """Work out how to put a change back, from what is on the disk now.

    Every file from before the change is somewhere: where the command moved
    it, as it was or with other keywords in it, or only in the log, or he has
    put it back himself. So find each of them first, then say how it gets
    home.

    `mending` puts back an undo that stopped part way. A file that somebody
    has changed since then is left as it is, and one that had been moved goes
    back with the change in it: when the undo is asked for once more, the
    usual rules say what to do about it."""
    plan = _Plan(change)
    changed = change.changed()
    plan.missing = sorted({top for i in changed if (top := change.places.missing(i.base))})
    if plan.missing:
        return plan
    carriers = change.carriers()
    found: dict[int, tuple] = {}              # a path -> (what is there, whose file, other keywords?)
    his = set()                               # moved by the undo, and changed by somebody since
    for item in changed:
        there = _look(item.path)
        kinds = {item.was[0], item.now[0]}
        if 'link' in kinds or {'file', 'folder'} <= kinds:
            plan.conflicts.append((item, ('link',)))
        elif change.as_left(item, there, careful):
            found[item.n] = there, item.holds or item.edits, bool(item.edits)
        elif change.as_before(item, there, careful):
            found[item.n] = there, None if there == _NONE else item.n, False
        elif (item.edits and there[0] == 'file' and (kept := change.items[item.edits - 1].kept)
                and kept['size'] == there[1] and _sha_of(item.path, sys.maxsize) == kept['sha']):
            found[item.n] = there, item.edits, False    # he has put the earlier one there himself
        elif (mending and there[0] == item.now[0] == 'file'
                and (n := item.holds or item.edits) not in (None, item.n)):
            found[item.n] = there, n, False
            his.add(n)
        else:
            plan.conflicts.append((item, there))
    where: dict[int, _Item] = {}              # a file from before -> the path it is at now
    for item in changed:
        n = found[item.n][1] if item.n in found else None
        # A folder in the place of another one goes home file by file: one that
        # belongs there may be in it again.
        if n and (n == item.n or (item.was != ('folder',) and n not in where
                                  and change.items[n - 1].holds != n)):
            where[n] = item                   # (else that one is at home, and this a copy of it)
    trouble = {item.n for item, _there in plan.conflicts}
    lost = [i for i in changed if i.was[0] == 'file' and i.n not in where
            and (not i.kept or 'pieces' in i.kept)]
    for item in lost if not mending else ():
        k = carriers.get(item.n, item)
        if not trouble & {item.n, k.n}:
            trouble.add(k.n)
            plan.conflicts.append((k, _look(k.path)))    # it is only there, and was deleted since
    if plan.conflicts and not mending:
        return plan
    changed = [i for i in changed if i.n in found]

    disk = _Spot()
    left = [disk.find(item.path, make=True) for item, there in plan.conflicts if there != _NONE]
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
            there = disk.find(item.path)      # another folder, its name in another case perhaps
            if there is None or _at_home(there.path, item.path):
                plan.steps.append(('make', item.path))
            else:
                plan.steps.append(('folder', there.path, item.path))
                there.name = os.path.basename(item.path)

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
            plan.steps.append(('write', src, there, own.n, src))
            there = own.was
        elif there[2:] != own.was[2:] and n not in his:
            plan.tidy.append(('as', own.path, own.was, there))
        if not _at_home(src, own.path):
            moves.append((src, own.path, there))
    if {_fold(spot.path) for spot in left} & {_fold(dst) for _src, dst, _there in moves}:
        return plan                           # another file has to go where he made this one
    plan.conflicts = []
    leaving = {_fold(src) for src, _dst, _there in moves}
    for path in [dst for _src, dst, _there in moves] + [
            i.path for i in changed if i.was[0] == 'file' and i.n not in where]:
        # A folder that goes home may bring a new file of his to a place where
        # another has to go.
        here = disk.on_disk(path)
        if (_fold(here) != _fold(path) and _fold(path) not in leaving and _fold(path) not in files
                and (there := _look(here)) != _NONE):
            name = change.places.name_of(here)
            base, rel = name if isinstance(name, tuple) else ('outside', here)
            plan.conflicts.append((_Item(0, base, rel, here, _NONE, _NONE), there))
    if plan.conflicts:
        return plan
    late: set[str] = set()                    # places that are only free after the last steps
    plan.need = _SPARE_BYTES + sum(i.was[1] for i in changed if i.was[0] == 'file' and (
        i.n not in where or found[where[i.n].n][2]))
    room = min(KEEP_BYTES, _free_at(change.places.archive_root) - plan.need)

    def is_big(size: int) -> bool:
        return size > max(0, min(room, _UNDO_KEEPS_BYTES))

    def add(step: tuple, path: str) -> bool:
        """Add a step that writes over or deletes what is at a path. A file
        too big to be kept a second time goes last, when nothing that can
        fail comes after it; so does whatever has to wait for one of those."""
        nonlocal room
        gone = None if _fold(path) in leaving else files.get(_fold(path))
        size = found[gone.n][0][1] if gone is not None and found[gone.n][1] is None else 0
        big = is_big(size)
        room -= 0 if big else size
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
            spare = _spare_beside(src)
            plan.steps.append(('move', src, spare, there, _NONE))
            waiting[0] = (spare, dst, there)
        moves = waiting
    filled = {_fold(step[2]) for step in plan.steps + plan.last if step[0] == 'move'}
    for item in changed:
        if item.was[0] == 'file' and item.n not in where and item not in lost:
            add(('write', item.path, is_at(item.path), item.n, None), item.path)
            filled.add(_fold(item.path))
    only = set()                              # it cannot be kept, and nobody has another
    for path, item in files.items():          # what the command made, wherever that is now
        there = found[item.n][0]
        if where.get(found[item.n][1]) is item or path in filled:
            continue
        # (What an undo has made is in the log of the command.)
        if is_big(there[1]) and not (change.is_undo or change.has_original(item)):
            only.add(item.n)
            plan.staying.append((at(item), item.n))
        else:
            add(('delete', at(item), there), at(item))

    going = {_fold(i.path) for i in changed if i.was == _NONE and found[i.n][0] != _NONE and i.n not in only}
    were_there = {_fold(i.path) for i in changed if i.was == ('folder',)}
    for item in sorted(changed, key=_depth, reverse=True):
        whose = found[item.n][1]
        if item.was != _NONE or found[item.n][0] != ('folder',) or _fold(at(item)) in were_there or (
                where.get(whose) is item and whose not in file_by_file):
            continue
        if all(_fold(os.path.join(item.path, name)) in going for name in _names_in(item.path)):
            plan.tidy.append(('empty', at(item)))
        else:
            going.discard(_fold(item.path))
            plan.staying.append((at(item), 0))
    for item in change.dated():
        if _look(item.path) == item.now:
            plan.tidy.append(('as', item.path, item.was, item.now))
    return plan


_SPARE_RE = re.compile(r'\.fha-undo\d*\.tmp$')


def _spare_beside(path: str) -> str:
    """A name in the same folder that nothing has: an undo that was cut off may
    have left one of these."""
    folder, name = os.path.split(path)
    n = 0
    while _look(spare := os.path.join(folder, f'.{name}.fha-undo{n or ""}.tmp')) != _NONE:
        n += 1
    return spare


def _names_in(folder: str) -> list[str]:
    try:
        return os.listdir(_long(folder))
    except OSError:
        return []


def _free_at(folder: str | Path) -> int:
    """How much room there is on the drive a folder is on."""
    try:
        return shutil.disk_usage(folder).free
    except OSError:                           # a kind of drive that does not say
        return KEEP_BYTES * 1000


def _count(n: int, what: str) -> str:
    return f'{n:,} {what}' + ('' if n == 1 else 's')


# ── Doing it ──────────────────────────────────────────────────────────────────

class _Changed(Exception):
    """A file (`path`) is not as it was a moment ago."""

    def __init__(self, why: str, path: str = '') -> None:
        super().__init__(why)
        self.path = path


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


def _replace(spare: str, path: str) -> None:
    """Put a file in the place of another. On Windows the new one takes over
    what a file has besides its bytes: the day it was made, who may read it."""
    when, put = _look(spare)[2], False
    if os.name == 'nt' and _look(path)[0] == 'file':
        import ctypes
        sys.audit('os.rename', spare, path, -1, -1)       # as `os.replace` does
        put = ctypes.windll.kernel32.ReplaceFileW(path, spare, None, 2, None, None)    # 2: as far as it can
    if not put:
        os.replace(spare, path)
    if _look(path)[2] != when:                # what another program had tied to it came along
        os.utime(path, ns=(when, when))


def _unlock(path: str) -> None:
    """Windows will not delete or replace a file marked read-only."""
    st = _look(path)
    if os.name == 'nt' and st[0] == 'file' and not st[3] & stat.S_IWUSR:
        os.chmod(_long(path), st[3] | stat.S_IWUSR)


def _carry_out(plan: _Plan, recorder: '_Recorder | None', log: _Log | None = None) -> list[str]:
    """Do what the plan says, looking at each file again just before it is
    touched. Returns what to say about the folders that had to stay. With a
    `log` and no recorder, this does the last steps of an undo that was cut
    off in the middle of them, and goes on noting how far it is in that log;
    a file that was changed since stays as it is, and is put in `plan.left`."""
    waiting = []                              # files that had to go in the place of one of those
    for step in plan.steps:
        _do(plan.change, step, recorder)
    if plan.last and recorder not in (None, plan.change):
        recorder.past_return(plan)
    for n, step in enumerate(plan.last):
        if n < plan.done:
            continue
        if log is not None:
            log.add({'step': n}, sync=True)
            if n == plan.done and _is_done(plan.change, step):
                continue                      # the one it was cut off in, or just after
        elif recorder is not plan.change:
            recorder.at_step(n)
        try:
            _do(plan.change, step, recorder)
        except _Changed as e:
            if log is None:
                raise
            path = e.path or step[1]
            if path not in waiting:
                plan.left.append(path)
            if step[0] == 'move' and path != step[1]:
                waiting.append(step[1])
    stayed = [_stays(plan.change, *it) for it in plan.staying]
    for what, path, *states in plan.tidy:
        if what == 'as':
            there, was = _look(path), states[0]
            if any(_same(tuple(state), there, path, None) for state in states):
                _unlock(path)
                os.utime(_long(path), ns=(was[2], was[2]))
                os.chmod(_long(path), was[3])
            elif log is None:
                raise _Changed(f'{path} has just changed', path)
            else:
                plan.left.append(path)
        else:
            try:
                _patiently(os.rmdir, path)
            except OSError as e:
                if _look(path) != _NONE:
                    stayed.append(_stays(plan.change, path, e=None if _names_in(path) else e))
    GeneratedRegionStamps(plan.change.places.archive_root).put_back(plan.change.stamps)
    name = plan.change.places.shown
    return [f'{name(path)} is left as it is, because it was '
            f'{"changed" if _look(path) != _NONE else "deleted"} after the undo was cut off.'
            for path in plan.left] + [
        f'{name(path)} stays where it is, because of that.' for path in waiting] + stayed


def _stays(change: _Change, path: str, n: int = 0, e: OSError | None = None) -> str:
    """Why a folder, or file number `n`, is still there after an undo."""
    name = change.places.shown(path)
    if n:
        return (f'{name} stays, because it is the only copy fha knows of, and with '
                f'{change.items[n - 1].now[1] / 1e6:,.0f} MB too big to keep another. If you do not want it, '
                'delete it yourself.')
    return f'{name}/ stays, ' + (
        f'though it is empty now ({e.strerror or e}).' if e else 'because it holds other files now.')


def _is_done(change: _Change, step: tuple) -> bool:
    """Whether the step an undo was cut off in had been done."""
    what, path, *rest = step
    there = _look(path)
    if what == 'write':
        item = change.items[rest[1] - 1]
        return change.as_before(item, there, careful=True) and _same(item.was, there, path, None)
    return there == _NONE                     # moved away, or deleted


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
        there, n, made_from = rest
        if made_from or _look(path) != _NONE:
            _check(path, there)
        _unlock(path)
        _write_back(change, change.items[n - 1], path, made_from, recorder)
    elif what == 'move':
        dst, there, there_too = rest
        _check(path, there)
        if _fold(path) != _fold(dst):
            _check(dst, there_too)
            _unlock(dst)
        os.makedirs(_long(os.path.dirname(dst)), exist_ok=True)
        _move(path, dst, recorder)
    elif what == 'delete':
        _check(path, rest[0])
        _unlock(path)
        _patiently(os.remove, path)


def _check(path: str, there: tuple) -> None:
    """Stop if a file is not what it was when the plan was made."""
    if not _same(there, _look(path), path, None):
        raise _Changed(f'{path} has just changed', path)


def _move(src: str, dst: str, recorder: '_Recorder | None') -> None:
    try:
        _patiently(os.replace, src, dst)
    except OSError as e:
        if e.errno != errno.EXDEV:
            raise
        # Two drives: copy it, look at the copy, and only then let go of it.
        spare = _spare_beside(dst)
        with _or_without(spare):
            shutil.copy2(_long(src), _long(spare))
            if _look(spare)[:2] != _look(src)[:2]:
                raise OSError(errno.EIO, 'the copy came out different', dst) from None
            _patiently(os.replace, spare, dst)
        if recorder is None:                  # (else that is done by `_on_remove`)
            _to_the_disk(dst)
        _unlock(src)
        _patiently(os.remove, src)


@contextlib.contextmanager
def _or_without(spare: str):
    """Put a file in its place by way of a spare one. When that goes wrong the
    spare one does not stay: the drive may be full."""
    try:
        yield
    except BaseException:
        with contextlib.suppress(OSError):
            _unlock(spare)
            os.unlink(_long(spare))
        raise


def _write_back(change: _Change, item: _Item, path: str, made_from: str | None,
                recorder: '_Recorder | None') -> None:
    """Put a file's earlier bytes back, whole or not at all, with the date and
    mode it had, so whatever compares dates sees the file it knew."""
    os.makedirs(_long(os.path.dirname(path)), exist_ok=True)
    spare = _spare_beside(path)
    sha = hashlib.sha256()
    with _or_without(spare):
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
        with (contextlib.nullcontext() if recorder is None else
              recorder.replacing(spare, item if recorder is change else None, bool(made_from))):
            _patiently(_replace, spare, path)


# ── Whether it may be done ────────────────────────────────────────────────────

class _Refused(Exception):
    """The plain reason an undo does not start. Nothing has been changed."""


class _Nothing(_Refused):
    """There is nothing to take back, or to make again."""


_UNREADABLE = (LookupError, TypeError, ValueError, AttributeError)    # what reading a damaged log may raise


class _Damaged(_Refused):
    """What was kept of a change cannot be read any more."""

    def __init__(self, n: int) -> None:
        self.why = f'What was kept of change {n} is damaged'
        super().__init__(f'{self.why}, so it cannot be used. Nothing was changed.')


class _Failed(Exception):
    """An undo that stopped part way, and what became of the files."""


def _unread(e: OSError) -> _Refused:
    """What to say when a file cannot be looked at before an undo starts."""
    name = _short(os.fsdecode(e.filename)) if e.filename else 'A file'
    return _Refused(f'{name} cannot be read just now ({e.strerror or e}). If another program has it '
                    'open, close it there, then run this again. Nothing was changed.')


def _refuse_shared(history: _History, log: _Kept) -> None:
    """Stop in a copy of the archive when the change was made in the first one,
    that is still there, and files outside both are part of it. A photo folder
    on another drive belongs to both, and the first one would miss what this
    takes out of it."""
    then, places = log.head.get('tops') or {}, history.places
    first = then.get('', '')
    if not first or not os.path.isfile(os.path.join(first, 'fha.yaml')) or _is_same_folder(
            first, places.tops['']):
        return
    both = {'outside', *(base for base in then
                         if base and _is_same_folder(then[base], places.path_of(base, '')))}
    shared = [i.shown for i in log.changed() if i.base in both]
    if shared:
        what = 'making it again' if log.is_undo else 'taking it back'
        raise _Refused(
            f'{history.named(log.number)} was made in another copy of this archive, which is still there: {first}. It '
            f'changed files that lie outside both ({_some(shared)}), so {what} here would change them '
            'for that copy too. Do it there instead. If you do not use that copy any more, rename its '
            'folder and run this again. Nothing was changed.')


def _is_same_folder(one: str, other: str) -> bool:
    try:
        return os.path.samefile(one, other)
    except OSError:                           # one of them is not there now
        return os.path.normcase(one) == os.path.normcase(other)


def _refuse_torn(history: _History, change: _Kept) -> None:
    """Stop when a photo may be damaged and the file beside it may be the only
    whole copy. Which of the two is good is for him to see."""
    if not (torn := change.torn_photos()):
        return
    ending = Path(torn[0][0].path).suffix
    what, part = (('document', 'the last pages') if ending.lower() == '.pdf'
                  else ('photo', 'the lower part'))
    out = [f'{history.named(change.number)} cannot be taken back yet. It stopped while words were being written into a '
           f'{what}, and the {what} may be damaged. The second of these may be the only whole copy:']
    for photo, beside in torn:
        out += [f'  {photo.shown}', f'  {beside.shown}']
    # Half a picture still opens, so "does it open?" is the wrong question.
    out.append(f'To settle it, copy the second file out of the archive, to your desktop for instance, give '
               f'the copy the {what}\'s own ending ({ending}), and look at it and the {what} side by side. '
               f'Both may open, so look at {part} of each: grey, smeared or missing means that one is '
               f'damaged. If the {what} is the damaged one, put the good copy in its place. Then move the '
               'second file out of the archive too, and run this again.\nNothing was changed.')
    raise _Refused('\n'.join(out))


def _damage(change: _Kept) -> dict[int, str]:
    """What to say of each photo that was left half written."""
    return {i.n: f'{i.shown} was damaged when the writing into it was cut off' for i in change.damaged}


def _refuse_conflicts(history: _History, plan: _Plan, *, redo: bool = False,
                      copies: bool = False) -> None:
    """Stop when a file is not as the command left it, saying which newer
    changes to take back first, or that somebody changed it by hand."""
    word, this = 'made again' if redo else 'taken back', history.named(plan.change.number)
    if plan.missing:
        raise _Refused(f'{this} cannot be {word} now, because this folder is not there: '
                       + ', '.join(plan.missing) + '. Is its drive plugged in?')
    made = [i for i in plan.change.changed() if i.was == _NONE and i.now[0] == 'file' and _look(i.path) == _NONE]
    newer = history.newer_than(plan.change) if made else []
    here = {}                                 # a file it made, and a newer command moved -> where that is
    for item in made:
        at = item
        for c in newer:
            if own := c.by_key.get(c.key(at.base, at.rel)):
                at = c.carriers().get(own.n, own)
        if at.path != item.path and _look(at.path)[0] == 'file':
            here[item.n] = at.shown
            plan.conflicts.append((item, _NONE))
    if not plan.conflicts:
        return

    @functools.cache
    def waits_for_this(newer: _Kept) -> bool:
        """Whether that one cannot be taken back first either: the one of the
        two let the other in, and went on after that."""
        return any(c and c.number == plan.change.number
                   for _item, _there, c in _in_the_way(history, _plan(newer)))
    by_change: dict[int, list[str]] = {}
    by_turns: dict[str, int] = {}             # a file -> the other one that changed it
    by_hand = []
    for item, there, newest in _in_the_way(history, plan):
        if newest and not waits_for_this(newest):
            by_change.setdefault(newest.number, []).append(
                item.shown + (f', which is {here[item.n]} now' if item.n in here else ''))
        else:
            by_hand.append((item, there))
            by_turns |= {item.shown: newest.number} if newest else {}
    out = [f'{this} cannot be {word}, because files it touched have been changed since.']
    if by_change:
        out += _those_first(history, plan.change, by_change, 'changed them',
                            {plan.change.key(i.base, i.rel) for i, _there in plan.conflicts})
    if by_hand:
        out.append('Somebody changed these by hand or with another program'
                   + ', or two fha commands did by turns' * bool(by_turns) + ', and that is left alone:')
        words, others, gone, new = [], [], [], []    # what he can do about each of them
        for item, there in by_hand:
            out.append(f'  {item.shown}' + (
                f'  (change {n} changed it too, by turns with this one: {_cut(history.glance(n)["line"], 60)})'
                if (n := by_turns.get(item.shown)) else _since(item, there)))
            copy = _earlier_copy(history, plan.change, item) if copies and not redo else None
            did = ['moved it'] * ((item.holds or item.edits) not in (None, item.n)) + (
                ['wrote words into it'] * bool(item.edits))
            if copy:
                out.append(f'    the earlier one, from before the command: {copy}')
            elif did and copies and not redo:
                out.append('    no earlier copy of it is kept, because that command only '
                           + ' and '.join(did))
            if there[0] == 'file' and _NONE in (item.was, item.now) and not (item.holds or item.edits):
                new.append(item.shown)
            elif copy:
                (gone if there == _NONE else words if item.now != _CHANGED_SINCE and
                 item.rel.lower().endswith(_TEXT_SUFFIXES) else others).append(item.shown)
        rest = {i.n for i in plan.change.changed()} - {i.n for i, _there in plan.conflicts}
        earlier = len(words + others + gone)
        if words and not rest and len(by_hand) == 1:
            out.append('Your own words are only in that file. To undo it by hand, open both files and copy '
                       'what you want from the earlier one.')
        elif earlier + len(new) == len(plan.conflicts):
            steps = [f'Copy your own words out of {_some(words)}.'] * bool(words) + [
                f'Keep a copy of {_some(others)} outside the archive, on your desktop for instance.'
            ] * bool(others) + [
                f'Put the earlier {"file in its place" if earlier == 1 else "files in their places"}.'
            ] * bool(earlier) + [
                f'Move {_some(new)} out of the archive, to your desktop for instance.'] * bool(new) + [
                'Run this again.'] + ['Type your words back in.'] * bool(words)
            out += [f'To have {"the rest" if rest else "it"} {word} all the same:',
                    *(f'  {n}. {step}' for n, step in enumerate(steps, 1))]
    if not redo and (folder := _set_aside_folder(plan.change)):
        out.append('Or put this set-aside back around those changes, which leaves them as they are '
                   'and lists what is left to do by hand:\n'
                   f'  {fha_launcher()} set-aside --undo {folder}')
    out.append('Nothing was changed.')
    raise _Refused('\n'.join(out))


def _those_first(history: _History, change: _Kept, files: dict[int, list[str]], did: str,
                 keys: set = frozenset()) -> list[str]:
    """What to type before `change` can be taken back, the newest first: for
    the changes in the way (`files`: their numbers, and what to name of each),
    those that changed the same files (`keys`) before them, and each later one
    that is in the way of these."""
    keys, out = set(keys), []
    for c in sorted(history.newer_than(change), key=lambda c: history._ended(history.glance(c.number))):
        its = {c.key(i.base, i.rel): i.shown for i in c.changed()}
        if c.number in files or keys & its.keys():
            named = files.get(c.number) or [its[key] for key in its if key in keys]
            out.insert(0, f'  {fha_launcher()} undo {c.number}    ({_cut(c.head["line"], 60)}: {_some(named)})')
            keys |= its.keys()
    return [f'A newer fha command {did}. Take that back first:' if len(out) == 1 else
            f'Newer fha commands {did}. Take these back first, from the top down:', *out[:_LONG_LIST],
            *[f'  and {len(out) - _LONG_LIST:,} more after those'] * (len(out) > _LONG_LIST)]


def _in_the_way(history: _History, plan: _Plan):
    """Each file that is not as a change left it: (its item, what is there now,
    the newest change that did something to it since, or None)."""
    newer = history.newer_than(plan.change) if plan.conflicts else []
    for item, there in plan.conflicts:
        yield item, there, max((c for c in newer if (other := c.by_key.get(c.key(item.base, item.rel)))
                                and (c.is_changed(other) or c.is_dated(other) and other.now == there)),
                               key=lambda c: c.number, default=None)


def _set_aside_folder(change: _Kept) -> str | None:
    """The dated folder, if the change was a `fha set-aside`: that command has
    an undo of its own, which can work around what has changed since."""
    words = change.head['words']
    if turns.verb_in(words) != 'set-aside' or any(w.startswith(('--u', '--res')) for w in words):
        return None
    return next((i.rel.split('/')[1] for i in change.items if i.rel.startswith('set-aside/')), None)


def _since(item: _Item, there: tuple) -> str:
    """What happened to a file since the command, in a few words."""
    if there == ('link',):
        return '  (a link, which cannot be put back)'
    if there == _NONE:
        return '  (deleted or moved)' if item.now != _NONE else '  (its earlier text was not kept)'
    if item.now == _NONE:
        return '  (there is a new file with that name)'
    if item.now == _CHANGED_SINCE:
        return '  (the command was cut off while writing this, and it may have been changed since)'
    if there[0] == item.now[0] == 'file' and item.now[3] & ~there[3] & stat.S_IWUSR:
        return '  (marked read-only)'
    return ''


def _earlier_copy(history: _History, change: _Kept, item: _Item) -> str | None:
    """Write out a file as it was before the command, for him to copy from by
    hand, and say where it is."""
    was = change.original(item) or item
    if was.was[0] != 'file' or not was.kept or was.base == 'outside':
        return None
    path = history.folder / 'earlier' / f'{change.number:06d}' / was.base / was.rel
    sha, found = was.kept['sha'], hashlib.sha256()
    try:
        if sha and _look(str(path))[0] == 'file' and _sha_of(str(path), sys.maxsize) == sha:
            return path.relative_to(history.archive_root).as_posix()     # he has been told of it before
        os.makedirs(_long(str(path.parent)), exist_ok=True)
        with open(_long(str(path)), 'wb') as fh:
            for piece in change.earlier(was, item.path):
                fh.write(piece)
                found.update(piece)
        os.utime(_long(str(path)), ns=(was.was[2], was.was[2]))
        if sha in (None, found.hexdigest()):
            return path.relative_to(history.archive_root).as_posix()
    except (OSError, _Damaged):
        pass
    with contextlib.suppress(OSError):        # it cannot be made any more
        os.unlink(_long(str(path)))
    return None


# A line that gives something its id: a record's own `id:`, a claim's, a place's.
_ID_LINE_RE = re.compile(
    r'^[ \t]*(?:-[ \t]+)?id:[ \t]*["\']?([pscleh]-[0-9a-hjkmnp-tv-z]{10})\b', re.I | re.M)
_NAME_LINE_RE = re.compile(r'^(?:name|title):[ \t]*["\']?(.+?)["\']?[ \t]*$', re.M)
_RECORD_SUFFIXES = ('.md', '.yaml', '.yml')


def _refuse_named_since(history: _History, change: _Kept) -> None:
    """Stop when something the command made is named by another record now:
    taking it back would leave that record pointing at nothing.

    That is a record it made, by its ID, and a photo or scan it filed, by its
    place. An ID it had only begun to use counts as well: when a filing was cut
    short, he may have written the record himself."""
    made = {rid: rid for rid in change.ids}   # id -> how he knows it
    filed: dict[str, dict[str, str]] = {}     # folder -> {a file that is new in it: its name for him}
    before = set()
    for item in change.changed():
        if not item.rel.lower().endswith(_RECORD_SUFFIXES):
            if item.was == _NONE and item.now[0] == 'file' and item.base != 'outside':
                name = _fold(item.shown)
                filed.setdefault(name.rpartition('/')[0], {})[name] = item.shown
            continue
        if (item.now[0] == _look(item.path)[0] == 'file'
                and item.holds is None and item.edits is None):
            text = _text_of(_read(item.path))
            names = _NAME_LINE_RE.search(text)
            for i, m in enumerate(_ID_LINE_RE.finditer(text)):
                rid = m.group(1).lower()
                made[rid] = f'{names.group(1)} ({rid})' if names and not i else rid
        if item.kept and 'pieces' not in item.kept:
            before |= {m.lower() for m in _ID_LINE_RE.findall(_text_of(change.earlier(item)))}
    made = {rid: name for rid, name in made.items() if rid not in before}
    if not made and not filed:
        return

    def named_in(text: str) -> set[str]:
        """Which of those a record names, as he knows them."""
        low = _fold(text)
        return {made[rid] for m in ID_RE.finditer(text) if (rid := m.group().lower()) in made} | {
            shown for folder, files in filed.items() if folder in low
            for name, shown in files.items() if name in low}
    newer = history.newer_than(change)
    done = change.end['end'] if change.end else change.path.stat().st_mtime
    named = []
    for rel, path in _records_since(history.archive_root, done):
        item = change.by_key.get(change.key('', rel))
        if item is not None and change.is_changed(item):
            continue
        text = _text_of(_read(path))
        found = named_in(text)
        if not found or is_generated_text(text):
            continue
        since = [(c, other) for c in newer
                 if (other := c.by_key.get(c.key('', rel))) and c.is_changed(other)]
        if since:
            # Named there already when the command ended (`fha stubs` makes the
            # record for a name that is waiting for one): no obstacle.
            c, other = since[0]
            if (other.kept and 'pieces' not in other.kept and not _since_then(other.was[2], done)
                    and named_in(_text_of(c.earlier(other)))):
                continue
        named.append((rel, sorted(found), max((c.number for c, _other in since), default=None)))
    if not named:
        return
    out = [f'{history.named(change.number)} cannot be taken back, because other records name what it made:']
    for rel, names, _n in named[:_LONG_LIST]:
        out.append(f'  {rel} names {", ".join(names)}')
    if len(named) > _LONG_LIST:
        out.append(f'  and {_count(len(named) - _LONG_LIST, "more record")}')
    numbers: dict[int, list[str]] = {}
    for rel, _names, n in named:
        if n:
            numbers.setdefault(n, []).append(rel)
    if numbers:
        out += _those_first(history, change, numbers, 'did that')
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


def _files_in(top: str, but: frozenset[str] = frozenset()):
    """Every file in a folder and the ones in it, but not in those named `but`
    at the top: its path, and what the system says of it, which on Windows
    comes with the names at no cost."""
    waiting = [top]
    while waiting:
        folder = waiting.pop()
        with contextlib.suppress(OSError), os.scandir(_long(folder)) as entries:
            for entry in entries:
                path = os.path.join(folder, entry.name)
                if not entry.is_dir(follow_symlinks=False):
                    yield path, entry.stat(follow_symlinks=False)
                elif folder != top or entry.name.lower() not in but:
                    waiting.append(path)


def _records_since(archive_root: Path, at: float):
    """The record files written since then: (name in the archive, path)."""
    for path, st in _files_in(str(archive_root), _NOT_KEPT | {'photos', 'tools', 'docs'}):
        if path.lower().endswith(_RECORD_SUFFIXES) and _since_then(st.st_mtime_ns, at):
            yield _below(path, str(archive_root)), _long(path)


def _after_the_log(history: _History, change: _Kept) -> list[str]:
    """The files that were written just after the last thing that the log of a
    command says, when that was cut off. If the power went, the end of the log
    may be lost (`_Recorder._begin`), and these are what it would have named."""
    if change.since is None:
        return []
    newer, out = {key for c in history.newer_than(change) for key in c.by_key}, []

    def is_known(key: tuple[str, str]) -> bool:
        """Whether a log does say what happened to a file."""
        item = change.by_key.get(key)
        return key in newer or item is not None and (
            change.is_changed(item) or change.as_before(item, _look(item.path)))
    for base, top in history.places.tops.items():
        for path, st in _files_in(top, frozenset() if base else _NOT_KEPT):
            # (A copy has the date of what it was made from, and one of its own beside that.)
            if any(change.head['at'] <= at / 1e9 < change.since + _JUST_AFTER and _since_then(at, change.since)
                   for at in (st.st_mtime_ns, st.st_ctime_ns)):
                name = history.places.name_of(path)
                if isinstance(name, tuple) and not is_known(change.key(*name)):
                    out.append('/'.join(filter(None, name)))
    return sorted(out)


def _refuse_no_room(plan: _Plan) -> None:
    """Stop when the drive is too full for the earlier files to come back."""
    free = _free_at(plan.change.places.archive_root)
    if free < plan.need:
        raise _Refused(f'The drive is too full for this: it needs {plan.need / 1e6:,.0f} MB free, '
                       f'and there are {free / 1e6:,.0f} MB. Make some room, then run this again. '
                       'Nothing was changed.')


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
        verb = turns.verb_in(words)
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
    result.data['changes'] = list(itertools.islice(
        filter(None, map(history.glance, reversed(history.numbers))), limit))
    for entry in result.data['changes']:
        if entry['state'] == 'cut short':
            with contextlib.suppress(_Refused, OSError):
                change = history.change(entry['n'])
                entry |= {'files': change.count_files(), 'where': _where_cut(change.at)}
    result.data['older'] = max(0, len(history.numbers) - limit)
    return result


def _is_filing(words: list[str]) -> bool:
    return turns.verb_in(words).split('.')[0] == 'process'    # (`process.file` in the workbench)


def cut_off_now(archive_root: str | Path, *, filings: bool = False,
                typed_root: str | Path | None = None) -> list[dict]:
    """What was cut off part way and `fha undo` still has to settle: an undo,
    filings, and the last command, whatever that was. `fha doctor` says it
    first, because records may be half changed; `fha process` asks for the
    `filings` alone.

    Each has its `level`, what happened as `text`, and the `command` with
    `how` it helps, as in "Run `command` how". There is no `text` when there is
    nothing to take back, or he has gone on with it some other way. A filing has
    two more: where its `files` are (`_where_now`), and `why` they wait."""
    history, out = _History(archive_root), []
    partly, _begun = history.last_cut_off()
    here = not is_working_copy(archive_root)  # else his photos and documents are on another computer
    for n in dict.fromkeys([*filter(None, [partly]), *reversed(history.open)]):
        with contextlib.suppress(_Refused, OSError):
            entry = history.glance(n)
            if entry is None or n in history.marks or n != partly and entry['state'] != 'cut short':
                continue                      # only what was finished, still at work, or taken back
            change, filing = history.change(n), here and _is_filing(entry['words'])
            found = None
            if n == partly and (filing or not filings):
                found = {'level': 'error', 'text': f'An undo of change {n} was cut off part way, so some '
                         'of its files are back and some are not.', 'how': 'to finish it',
                         'why': 'an undo of this was cut off part way, and has to be finished first.',
                         'files': [{_real(i.path) for i in change.changed()}]}
            elif n != partly and filing and change.at.get('name'):
                found = _cut_filing(history, entry, change)
            elif (n == history.last() and not (filings or change.mark)
                    and turns.verb_in(entry['words']) != 'set-aside'):
                found = {'text': 'The last command was cut off before it finished: '
                         f'`{_cut(entry["line"], 80)}`, {_when(entry["at"])}.',
                         'how': 'if you want it undone: it shows what it will put back, and asks'}
            if found:                         # (of a set-aside the doctor speaks by itself)
                out.append({'level': 'warn', **found, 'command': f'{fha_launcher()} undo {n}' + (
                    f' --root {shell_quote(str(typed_root))}' if typed_root else '')})
    return out


def _cut_filing(history: _History, entry: dict, cut: _Kept) -> dict:
    """What `cut_off_now` says of a filing."""
    _refuse_shared(history, cut)
    _refuse_unkept(history, cut)
    torn = cut.torn_photos()
    _refuse_named_since(history, cut)         # he has put it on record himself
    plan, name, done = _plan(cut), cut.at['name'], cut.at['parts']
    when = re.sub('^(?=[0-9])', 'on ', _when(history._ended(entry)))
    files, apart = _where_now(cut, cut.at['files'])
    out = {'how': ('to see what you have to do first' if torn or plan.conflicts
                   else 'to put that one back, then the same command again'),
           'why': f'the filing of {name} was cut short, and has to be put back first.', 'files': files}
    if torn or plan.missing or plan.last or any(step[0] != 'make' for step in plan.steps) or (
            # Another file with the name of one that is to go back, or one that it was cut off
            # in and that is not what it wrote: `fha undo` says to move it.
            plan.conflicts and all(item.now in (_NONE, _CHANGED_SINCE) for item, _there in plan.conflicts)):
        out['text'] = f'A filing was cut short {when}, at {name}' + (
            f' ({done} of {cut.at["of"]} {"was" if done == 1 else "were"} filed)' if done else '') + '.'
    elif not apart:
        out['files'] = []                     # it is as if nothing had happened
    return out


def _where_now(cut: _Kept, own) -> tuple[list[set[str]], bool]:
    """For each file that something was made of, as the log names it, the
    places where it or a copy of it is now, and whether any of them is not
    where it was."""
    out, apart = [], False
    for base, rel, *seen in own:
        home, here = cut.places.path_of(base, rel), []
        for path, item in [(home, None), *((i.path, i) for i in cut.places_of(base, rel))]:
            there = _look(path)
            # (Another file may have the name it had by now.)
            if there[0] == 'file' and (_fold(path) != _fold(home) or list(there[1:3]) == seen
                                       or item is not None and cut.as_left(item, there)):
                here.append(path)
        apart = apart or home not in here
        out.append(set(map(_real, here)))
    return list(filter(None, out)), apart


def _real(path: str) -> str:
    """One spelling for a file, whichever way he gets to it."""
    return os.path.normcase(os.path.realpath(path))


def _choose(history: _History, number: int | None, redo: bool) -> int:
    """The change asked for, or the reason there is none to take back."""
    partly, begun = history.last_cut_off()
    if redo:
        n = number or partly or history.last_undone()
        if n is None:
            raise _Nothing('Nothing has been taken back, so there is nothing to make again.')
    else:
        n = number or partly or history.last()
        if n is None and (gone := history.last_undone()):
            raise _Nothing('There is nothing more to take back.' + (
                f' To make the change again that you took back last: {fha_launcher()} undo --redo'
                if history.can_redo(gone) else ''))
        if n is None:
            raise _Nothing('There is nothing to take back: no fha command has changed this '
                           'archive since its undo history began.')
    entry = history.glance(n) if n in history.numbers else None
    if entry is None:
        raise LookupError(f'There is no change {n}. `{fha_launcher()} undo --list` shows the '
                          'ones that are kept.')
    state = entry['state']
    if partly not in (None, n) and (redo or entry['at'] < begun):
        raise _Refused(f'An undo of change {partly} was cut off part way. Finish that first: '
                       f'{fha_launcher()} undo {partly}')
    said = history.named(n)
    if redo and state not in ('taken back', 'partly taken back'):
        raise _Refused(f'{said} has not been taken back.')
    if not redo and state == 'taken back':
        raise _Refused(f'{said} has already been taken back.' + (
            f' To make it again: {fha_launcher()} undo --redo {n}' if history.can_redo(n) else ''))
    if state == 'still running':
        raise _Refused(f'{said} is still running. Wait until it has finished.')
    if state == 'cannot be taken back':
        before = history.last(before=n)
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
        plan, staying = None, ()
        if history.cut_off(n):                # what is left to do shows once that is put right
            begun, _of = _cut_off_undo(history, n)
            _refuse_shared(history, begun)
            if begun.finishing is None:
                _refuse_conflicts(history, _plan(begun, mending=True), redo=redo)
        else:
            log = history.change(n, '.undo') if redo else change
            _refuse_shared(history, log)
            _refuse_unkept(history, log)
            _refuse_torn(history, log)
            plan = _plan(log)
            _refuse_conflicts(history, plan, redo=redo, copies=copies)
            staying = [n for _path, n in plan.staying]
            if redo:                          # what that undo has not touched is there already
                undone = {log.key(i.base, i.rel) for i in log.changed()}
                staying = [i.n for i in change.items if change.key(i.base, i.rel) not in undone]
            else:
                _refuse_named_since(history, change)
    except LookupError as e:
        return result_fail(result, 'not-found', e.args[0], exit_code=EXIT_WARNINGS,
                           level='warning')
    except _Nothing as e:
        return result_fail(result, 'nothing', str(e), exit_code=EXIT_CLEAN, level='info')
    except (_Refused, OSError) as e:
        return result_fail(result, 'refused', str(_unread(e) if isinstance(e, OSError) else e),
                           exit_code=EXIT_ERRORS)
    before = None
    if _writes_lists(entry['words']) and not redo:
        before = history.glance(history.last(before=n) or 0)
    result.data.update(
        number=n, redo=redo, line=entry['line'], when=_when(entry['at']),
        plain=_in_plain_words(entry['line']), state=entry['state'], before=before,
        cut=[_about_the_cut(history, change)] * (entry['state'] == 'cut short') + [
            f'{said}. fha kept it as it was before, and puts that one back.'
            for n, said in _damage(change).items() if change.original(change.items[n - 1])],
        part=change.at.get('name'),
        what=_describe(change, redo, staying),
        staying=[_stays(change, *it) for it in plan.staying] if plan and not redo else [],
        nothing_left=plan is not None and not (plan.steps or plan.last or plan.staying) and all(
            step[0] == 'as' and _look(step[1])[3:] == step[2][3:] for step in plan.tidy),
        passed_over=[] if redo or number else history.passed_over(entry.get('end', entry['at'])))
    return result


def _unkept(undo: _Kept) -> str | None:
    """Why making it again would miss a file: one that was too big to keep."""
    here = undo.carriers()
    return undo.stub or next((i.lost for i in undo.changed() if i.lost and i.n not in here), None)


def _refuse_unkept(history: _History, undo: _Kept) -> None:
    if why := _unkept(undo):
        raise _Refused(f'{history.named(undo.number)} cannot be made again: {why}.')


def run_undo(archive_root: str | Path, number: int, *, redo: bool = False) -> Result:
    """Take change `number` back (or make it again): every file, or none.

    The caller holds the heavy-run lock and has his yes. Everything is looked
    at again here, because he may have taken a while to answer."""
    result = Result()
    try:
        history = _History(archive_root)
        n = _choose(history, number, redo)
        change = history.change(n)
        stayed = _carry(history, n, redo)
    except LookupError as e:
        return result_fail(result, 'not-found', e.args[0], exit_code=EXIT_WARNINGS,
                           level='warning')
    except (_Refused, OSError) as e:          # (an error here is from before the first change)
        return result_fail(result, 'refused', str(_unread(e) if isinstance(e, OSError) else e),
                           exit_code=EXIT_ERRORS)
    except _Failed as e:
        return result_fail(result, 'failed', str(e), exit_code=EXIT_FAILURE)
    except KeyboardInterrupt:                 # before the first file was touched
        return result_fail(result, 'failed', 'Stopped (Ctrl+C). Nothing was changed.')
    result.data.update(number=n, redo=redo, line=change.head['line'])
    changed = [i for i in change.changed() if i.base != 'outside']
    for item in [*changed, *change.dated()]:
        if item.base != 'outside':
            result.note_changed(item.path)
    part = change.head.get('part') or {}
    left = [i.shown for i in changed if i.was == _NONE and _look(i.path)[0] == 'file']
    if redo:
        result.add('info', 'Made again. Every file is as it was before you took it back.')
    elif after := _after_the_log(history, change):
        result.exit_code = EXIT_WARNINGS
        result.add('warning', 'Taken back, as far as fha had noted what that command did. It was cut off, '
                   'and these were written just after that. Look at each of them: it may be as the command '
                   'left it.\n' + '\n'.join(f'  {name}' for name in after))
    else:
        result.add('info', (f'Taken back, all but {_some(left)}. Every other file' if left else
                            'Taken back. Every file') + ' is as it was before '
                   + (f'the command came to {part["name"]}.' if part.get('name') else
                      'that command.' if not part else 'that.'))
    for folder in stayed:
        result.add('info', folder)
    if not redo and (whole := _before_that(history, change)):
        result.add('info', f'To take back {_the_ones(part["parts"])} before that as well: '
                   f'{fha_launcher()} undo {whole}')
    name, again = change.at.get('name', ''), f'To make the change again: {fha_launcher()} undo --redo'
    if redo:
        again = f'To take it back again: {fha_launcher()} undo {n}'
    elif name and _is_filing(change.head['words']):      # (--redo would bring half a filing back)
        again = (f'{name} is in your inbox again. ' * name.startswith('inbox/') + 'To file it'
                 + ' and the rest' * (change.at['of'] > change.at['parts'] + 1) + ', run the filing again.')
    elif not history.can_redo(n):
        again = ('To file it again, run the filing again.' if _is_filing(change.head['words']) else
                 'To do it again, run that command again.')
    result.add('info', again)
    cache = history.archive_root / '.cache'
    if not (cache / 'index.sqlite').exists():     # some commands drop it, and ask for a new one
        result.add('info', f'Next: run `{fha_launcher()} index` to make the search index again.')
    if (cache / 'photos.sqlite').exists() and any(
            history.places.is_photo(i.path) for i in changed if 'file' in (i.was[0], i.now[0])):
        result.add('info', f'Next: run `{fha_launcher()} photoindex` to refresh the photo catalog.')
    return result


def _why(e: BaseException) -> str:
    if isinstance(e, KeyboardInterrupt):
        return 'Stopped (Ctrl+C).'
    return f'{e.why}.' if isinstance(e, _Damaged) else f'This went wrong: {e}.'


def _carry(history: _History, n: int, redo: bool) -> list[str]:
    """Take change `n` back, or make it again (`redo`). Returns what to say
    about the folders that had to stay.

    Both keep a log of their own while they work, the same way a command does:
    `.undo` and `.redo`. It says exactly how far they came, so one that stops
    part way is put back from it, at once or, if it was killed, the next time."""
    settled, stayed_then = _settle_cut_off(history, n)
    if history.undone(n) != redo:
        return stayed_then                    # that was all there was left to do
    try:
        log = history.change(n, '.undo' if redo else '.change')
        _refuse_shared(history, log)
        _refuse_unkept(history, log)
        _refuse_torn(history, log)
        plan = _plan(log, careful=True)
        _refuse_conflicts(history, plan, redo=redo, copies=True)
        _refuse_no_room(plan)
        _refuse_open_files(plan)
        if not redo:
            _refuse_named_since(history, log)
            if log.unended:
                log.finish(cut=True)
        history.settle_newer(n)
    except (_Refused, OSError) as e:
        why = str(_unread(e) if isinstance(e, OSError) else e)
        raise _Refused(settled + why.replace('Nothing was', 'Nothing else was') if settled
                       else why) from e
    more, spoiled = history.places.read_again(log.changed()), '. '.join(_damage(log).values())
    recorder = _Recorder(['undo', str(n)], archive_root=history.archive_root, undo_of=n,
                         ending='.redo' if redo else '.undo')
    try:
        with _one_at_a_time, _listen(recorder):
            recorder.open_log(spoiled)
            stayed = _carry_out(plan, recorder)
        with _no_ctrl_c(forget=True):         # it is done, so it is too late to stop it
            recorder.finish()
            if redo:
                _forget_undo(history, n)
            for item in log.items if spoiled else ():     # nobody will ask for that one again
                if 'aside' in (item.kept or ()):
                    with contextlib.suppress(OSError):
                        _delete(Path(log.aside(item)))
    except BaseException as e:
        if not recorder.ended:
            raise _Failed('\n'.join([_put_right(recorder, e), *stayed_then])) from e
    return stayed + more                      # (the others were wanted again, and are in use)


def _put_right(recorder: _Recorder, e: BaseException) -> str:
    """An undo stopped part way: put its files back as they were before it
    started. Returns what to tell him."""
    redo = recorder.ending == '.redo'
    word = 'made again' if redo else 'taken back'
    also = ''
    with _no_ctrl_c(forget=True):
        try:
            if not recorder.finishing:
                stayed = _put_back(recorder)
                return '\n'.join([f'{_why(e)} Nothing has been {word}: every file is as it was '
                                  'when you started.', *stayed])
        except Exception as second:  # noqa: BLE001 - he must hear where his files are
            also = f', and that could not be put right just now ({second})'
        finally:
            recorder.close()
    return (f'{_why(e)} Some of the files have been {word} and some have not{also}. Run this again '
            f'to finish: {fha_launcher()} undo {"--redo " if redo else ""}{recorder.undo_of}')


def _put_back(recorder: _Recorder) -> list[str]:
    """Put back what an undo has done so far, and let go of its log. This is
    noted in the same log, so it can be cut off as well."""
    if recorder.log is None:
        return []                             # it had not begun
    recorder.look_over()
    plan = _plan(recorder, careful=True, mending=True)
    if plan.missing or plan.conflicts:
        raise _Changed(f'{", ".join(plan.missing)} is not there' if plan.missing else
                       f'{", ".join(i.shown for i, _there in plan.conflicts)} has changed since')
    with _one_at_a_time, _listen(recorder):
        stayed = _carry_out(plan, recorder)
    recorder.log.remove()
    return stayed


def _cut_off_undo(history: _History, n: int) -> tuple[_Kept, _Kept]:
    """The log of an undo of change `n`, or of a --redo of it, that was cut off
    part way, and the log it was working from."""
    ending = history.cut_off(n)
    return (history.change(n, ending),
            history.change(n, '.undo' if ending == '.redo' else '.change'))


def _settle_cut_off(history: _History, n: int) -> tuple[str, list[str]]:
    """Put right an undo of change `n`, or a --redo of it, that was killed part
    way: back to how it was before that, or on to the end where only files too
    big to keep twice were left. Returns what was done, if there was one, and
    what to say about the folders that had to stay."""
    found, said, stayed = history.cut_off(n), '', []
    if found:
        begun, of = _cut_off_undo(history, n)
        _refuse_shared(history, begun)
        try:
            if begun.finishing is not None:
                log, plan = begun.go_on(), _Plan(of, **begun.finishing)
                try:
                    stayed = _carry_out(plan, None, log)
                    for item in begun.items:  # what the write that was cut off left behind
                        if _SPARE_RE.search(item.rel) and _look(item.path)[0] == 'file':
                            _unlock(item.path)
                            _patiently(os.remove, item.path)
                    begun.finish(log, stub='a file was too big to keep')
                finally:
                    log.close()
                said = 'The undo that was cut off has been finished.\n'
                if plan.left:
                    raise _Failed(said + '\n'.join(stayed))
            else:
                recorder = _Recorder(begun.head.get('words', ()), undo_of=n, ending=found)
                try:
                    recorder.go_on(begun)
                    stayed = _put_back(recorder)
                    said = 'The undo that was cut off has been put right first.\n'
                finally:
                    recorder.close()
        except (_Changed, OSError, KeyboardInterrupt) as e:
            raise _Failed(f'An undo of this change was cut off part way, and that could not be put '
                          f'right just now. {_why(e)} Run this again to finish: '
                          f'{fha_launcher()} undo {n}') from e
    if history.path(n, '.redo').exists():
        _forget_undo(history, n)              # it was made again, but for this
    return said, stayed


def _forget_undo(history: _History, n: int) -> None:
    """Change `n` stands again: let go of its undo, in the order that never
    says otherwise."""
    with contextlib.suppress(OSError):
        for ending in ('.undo', '.redo'):
            if (path := history.path(n, ending)).exists():
                _delete(path)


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
    for said in data['cut']:
        print(f'  {said}')
    if data['state'] == 'partly taken back':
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
    print('To make it again, this will:' if data['redo'] else 'To take it back, this will:')
    for heading, names in data['what']:
        print(f'  {heading}:')
        for name in names[:_LONG_LIST]:
            print(f'    {name}')
        if len(names) > _LONG_LIST:
            print(f'    and {len(names) - _LONG_LIST:,} more')
    for folder in data['staying']:
        print(f'  {folder}')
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
              f'{_cut(c["line"], 90)}'
              + (f'  [{c["state"]}{c.get("where", "")}]' if c['state'] else ''))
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
                    answer = _prompt('\nMake this change again? [y/N] ' if redo else
                                     f'\nPut {plan.data["part"]} back? [y/N] ' if plan.data['part']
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
    # Both only after the answer: `run_undo` looks at everything again, so a
    # question waiting at the keyboard need not hold up another command.
    words = ['undo', '--no-wait'] if args.no_wait else ['undo']
    with contextlib.ExitStack() as held:
        refused = (held.enter_context(turns.my_turn(words, archive_root=archive_root))
                   or held.enter_context(heavy_run_lock_or_refusal(
                       archive_root, 'fha undo', wait=not args.no_wait)))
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

  fha undo              Take back the last change
  fha undo --list       The last 20 changes, with their numbers
  fha undo 412          Take back change 412
  fha undo --redo       Make the change again that you last took back
  fha undo --redo 412   Make change 412 again

Run it twice and it goes back two steps. Every file goes back, or none does.
A file you have changed by hand since is never touched: the undo is refused,
and it says where the earlier text is, so you can copy from it.

The last 50 changes are kept, and any from the last 30 days, up to 300 MB in
all. They are in .cache/undo. Do not delete that folder, or the whole .cache
folder: nothing brings them back. (.cache/index.sqlite may go: fha index makes
it again.)

Actions in the workbench (fha serve) are kept too. Files that are made again
from your records (the index, the site, reports, exports) are not, nor are
fha install, fha update-tools and fha capture --ingest."""


def _add_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument('number', metavar='NUMBER', nargs='?', type=int,
                   help='Which change (its number in --list); the last one if left out')
    p.add_argument('--list', action='store_true', dest='list_changes',
                   help='Show the last 20 changes, with their numbers')
    p.add_argument('--redo', action='store_true',
                   help='Make the change again that you last took back, or the one with that number')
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
