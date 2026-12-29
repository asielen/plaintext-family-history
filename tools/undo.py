#!/usr/bin/env python3
"""
undo.py - fha undo: take back the last change an fha command made (TOOLING §3h).

  fha undo [N] [--yes] [--dry-run] [--no-wait] [--root PATH]
  fha undo --list
  fha undo --redo

Every command that changes the archive is remembered while it runs, in a log
that is written before each thing it does (undo_log.py says what is in one).
`fha undo` reads that and puts every file back as it was, or none. TOOLING §3h
says what it does and why.

CODE MAP
--------
  _History / _Kept            - the changes in .cache/undo, and one of them
  _describe                   - what happens to each file, in words
  _plan / _Plan               - what putting a change back would do
  _refuse_...                 - the reasons not to do it, in words
  _carry                      - one whole undo or --redo, with a log of its own
  _put_right / _put_right_cut_off - one that stopped part way, or was killed
  cut_off_now                 - what was cut off and is not settled, for others
  plan_undo / run_undo / run_list - the engine -> Result
  _cmd_undo / register        - the interface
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
import os
import re
import shutil
import stat
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import _lib  # noqa: E402
import turns  # noqa: E402
from _lib import (  # noqa: E402
    EXIT_CLEAN,
    EXIT_ERRORS,
    EXIT_FAILURE,
    EXIT_WARNINGS,
    FRONT_RE,
    ID_RE,
    GeneratedRegionStamps,
    Result,
    add_no_wait_argument,
    configure_utf8_stdout,
    fha_launcher,
    heavy_run_lock_or_refusal,
    index_after_write,
    is_generated_text,
    is_working_copy,
    pid_is_running,
    process_start_time,
    resolve_root_arg,
    result_fail,
    same_place,
    shell_quote,
)
from turns import shorten  # noqa: E402
from undo_log import (  # noqa: E402
    _BESIDE, _COMPARE_MOVED_BYTES, _FORMAT, HISTORY_FOLDER, KEEP_BYTES, _NONE, _NOT_KEPT, _SPARE_BYTES, _UNREADABLE,
    _WRITES, _Change, _Damaged, _Item, _Log, _Places, _Recorder, _Refused, _Step, _below, _delete,
    _differences, _ends, _finished, _fold, _free_at, _history_numbers, _listen, _long, _look, _names_in,
    _no_ctrl_c, _one_at_a_time, _patiently, _read, _same, _sha_of, _short, _still_open, _to_the_disk,
    _unlock, _writes_lists,
)

configure_utf8_stdout()

_UNDO_KEEPS_BYTES = 64 * 1024 * 1024          # a bigger file is not kept for --redo
_JUST_AFTER = 10                              # seconds in which the rest was done, when a log has lost its end
_CHANGED_SINCE = ('file', -1, 0, 0)           # no file looks like this, so it is left alone
_RAN_ON = 120                                 # seconds in which exiftool is done with a photo, if fha is gone


# ── Taking back ───────────────────────────────────────────────────────────────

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


def _keep_nothing(path: Path, why: str) -> None:
    """Let go of the files in the log of an undo that has finished. What it did
    can still be read there, but it cannot be made again: `why`."""
    lines = [{'lost': entry['keep'], 'why': why} if 'keep' in entry else entry for entry, _at, _after in _entries(path)]
    if 'end' not in lines[-1]:
        return                                # (a line before that is damaged)
    st, new = path.stat(), path.with_suffix('.new')
    new.write_text(''.join(json.dumps(line, separators=(',', ':')) + '\n' for line in lines),
                   encoding='ascii', newline='\n')
    _to_the_disk(str(new))
    os.utime(new, ns=(st.st_atime_ns, st.st_mtime_ns))
    os.replace(new, path)


def _make_room(folder: Path, much: int) -> None:
    """Let go of what the undos keep for a --redo, from the oldest on, until
    that is so many bytes less. (A small log is not worth it to open it.)"""
    for path in (folder / f'{n:06d}.undo' for n in _history_numbers(folder, 'undo')):
        with contextlib.suppress(OSError):
            size = path.stat().st_size
            if much > 0 and size > _COMPARE_MOVED_BYTES and _finished(path) and not path.with_suffix('.redo').exists():
                _keep_nothing(path, 'there was no room to keep what it had made')
                much -= size - path.stat().st_size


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
        self.finishing: dict | None = None    # an undo that had only `_finish_up` to do
        self.good = 0                         # how far the log is whole
        self.since: float | None = None       # of one that was cut off: when it says something last
        self.last_step = 0
        self.mark: dict | None = None         # a part was finished, and nothing begun after that
        self._first: dict | None = None       # or it had not come to the end of this one yet
        self._open: set[int] = set()          # items that were still being written then
        self._begun: dict[int, float] = {}    # when the command began to write each of its items
        self.ids: set[str] = set()            # that the command minted
        self._at_photos: list[_Step] = []     # exiftool was at these when it was cut off
        self._exiftool_failed: _Step | None = None    # or had just stopped, and left its own file there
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

    def finish(self, **more) -> None:
        """Write down how something that was cut off stands now, so that it is
        not judged by the disk again when that has changed."""
        end = {'end': self.end['end'] if self.end else self.path.stat().st_mtime,
               'files': self.count_files(), 'since': self.since,
               **({'unsure': self.unsure} if self.unsure else {}), **more}
        log = self.go_on()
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
        elif 'unkept' in entry:
            self.items[entry['unkept'] - 1].kept = None
        elif 'left' in entry:
            item = self.items[entry['left'] - 1]
            item.sha = entry['sha']
            if self._exiftool_failed and item is self._exiftool_failed.pairs[0][0]:
                self._exiftool_failed = None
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
                self._exiftool_failed = step  # until the log says what that left in the photo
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
        elif 'end' in entry:
            self.end, self.stub = entry, entry.get('stub', self.stub)
            self.unsure = entry.get('unsure', [])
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
        if self._exiftool_failed:
            self._at_photos.append(self._exiftool_failed)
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
        of that and of the new one, which is beside it still. With nothing beside
        it, exiftool may have gone on to its end by itself, as it does when he
        closes the window. A photo that was written then, and is mostly the
        whole one, is taken for its work, but it is `unsure`: an undo leaves a
        copy of it for him. So is one that is not there any more: he has moved
        or deleted it, because exiftool does neither. Anything else is taken for
        changed since."""
        while self._at_photos:
            step = self._at_photos.pop()
            photo = step.pairs[0][0]
            there, beside = _look(photo.path), self.by_key[self.key(photo.base, photo.rel + _BESIDE)].path
            now, holds, edits = step.before[photo.n]
            if there[0] != 'file':
                if step.n in self.waiting:
                    photo.now, photo.holds, photo.edits = now, None, holds or edits
                    self.unsure.append(photo.n)
                continue
            photo.now, photo.sha = there, _sha_of(photo.path, sys.maxsize)
            if photo.sha == step.sha:
                photo.holds, photo.edits = holds, edits
                continue
            photo.holds, photo.edits = None, holds or edits
            whole, left = self.whole(photo), _look(beside)[0] == 'file'
            if left and (photo.sha == _sha_of(beside, sys.maxsize)
                         or whole and _is_made_of(photo.path, beside, whole)):
                continue
            if whole and not left and photo.base != 'outside' and (
                    step.at - 2 <= there[2] / 1e9 <= step.at + _RAN_ON) and _differences(whole, photo.path):
                self.unsure.append(photo.n)
                continue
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
        self.again = _history_numbers(self.folder, 'again')               # and then made again (`_carry`)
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
        return f'Change {n} (`{shorten(entry["line"], 80)}`, {_when(entry["at"])})'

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
        """What was done since a change (or an undo), and still stands: every
        change made after it or while it was being made, and of an older one that
        was taken back since, the log of that. The one that ended last is last.
        Of two changes the higher number began later, also when the clock says
        otherwise, because somebody has set that back."""
        out, began, turned = [], change.head['at'], {*self.touched, *self.again}
        last, latest = began, began           # when the ones so far began, and when they ended
        for n in self.numbers:
            if n == change.number or (n < change.number and n not in turned and self._written(n) + 2 < began):
                continue                      # (that one had ended by then: no need to open it)
            entry, ending = self.glance(n), '.change'
            later = n > change.number and not change.is_undo
            if entry and entry['state'] == 'taken back' and entry['at'] < began and not later:
                entry, ending = {'end': _began(self.path(n, '.undo'))}, '.undo'
            if not entry or entry.get('state') == 'taken back' or (
                    n < change.number and n not in turned and entry['at'] > began):
                continue
            ended = self._ended(entry)
            if later:
                if entry['at'] < last:        # set back since the one before it
                    ended = max(ended, latest)
                last, latest = max(last, entry['at']), max(latest, ended)
            if later or ended > began:
                with contextlib.suppress(_Refused):
                    out.append((ended, n, self.change(n, ending)))
        return [c for _ended, _n, c in sorted(out, key=lambda it: it[:2])]

    def _written(self, n: int, ending: str = '.change') -> float:
        """When something was last added to a log."""
        with contextlib.suppress(OSError):
            return self.path(n, ending).stat().st_mtime
        return 0.0                            # it is gone

    def _ended(self, entry: dict) -> float:
        """When a command ended: now if it is still at work, and with the last
        line of its log if it was killed. When its change was taken back and made
        again, that counts."""
        if 'end' in entry or entry['state'] == 'still running':
            again = self._written(entry['n'], '.again') if entry.get('n') in self.again else 0
            return max(entry.get('end', time.time()), again)
        return self._written(entry['n'])

    def note_cut_short_since(self, n: int) -> None:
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
    however often it is started. Files that are left as they are (their
    numbers, `staying`) are left out."""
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
        if item.n in staying:
            continue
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
        elif item.was == item.now == ('folder',):
            say('name', f'{item.shown}/')
        elif 'folder' in (item.was[0], item.now[0]):
            if item.n in carriers or own is not None or _fold(item.path) in above_a_change:
                continue                      # said already, or plain from the files in it
            say('make' if item.was[0] == 'folder' else 'empty', f'{item.shown}/')
    return list(out.items())


@dataclasses.dataclass
class _Plan:
    """How to put one change back, worked out from the disk as it is now."""
    change: _Change
    # ('folder', from, to), ('make', folder), ('write', path, what is there, the number of the item,
    # the version it is made from), ('move', from, to, what is there, what is at the other end) or
    # ('delete', path, what is there)
    steps: list = dataclasses.field(default_factory=list)
    # (a file too big to keep twice, which a step moves out of the way, what is there)
    aside: list = dataclasses.field(default_factory=list)
    # ('as', file, as it was, as it is now) or ('empty', folder)
    tidy: list = dataclasses.field(default_factory=list)
    conflicts: list = dataclasses.field(default_factory=list) # (item, what is there now)
    nowhere: list = dataclasses.field(default_factory=list)   # files the change left that are not found now
    same: dict = dataclasses.field(default_factory=dict)      # and where another is that is the same, by number
    missing: list = dataclasses.field(default_factory=list)   # folders on a drive that is not there
    # (a folder that holds other files now, 0) or (the only copy of a file, its number)
    staying: list = dataclasses.field(default_factory=list)
    need: int = 0                             # bytes that must be free on the drive


def _depth(item: _Item) -> int:
    return item.rel.count('/')


def _within(path: str, top: str) -> tuple[str, ...] | None:
    """What a path says after the folder `top`, or None when it is not that
    folder nor in it."""
    parts, above = Path(path).parts, Path(top).parts
    return parts[len(above):] if [*map(_fold, parts[:len(above)])] == [*map(_fold, above)] else None


def _at_home(path: str, home: str) -> bool:
    """Whether a path is the one meant, the case of its own name included."""
    return _fold(path) == _fold(home) and os.path.basename(path) == os.path.basename(home)


def _above(path: str):
    """Every folder a path is in (as `_fold` spells them), the nearest first."""
    while path := path.rpartition('/')[0]:
        yield path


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
        elif change.as_before(item, there, careful) or there == _NONE and item.n in change.unsure:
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

    homes: list[tuple[str, str]] = []         # the folders that move, in this order: (from, to)

    def at(item: _Item) -> str:
        """Where the thing at a path is, once those folders have moved."""
        path = os.path.join(os.path.dirname(item.path), item.spelled or os.path.basename(item.path))
        for src, dst in homes:
            if (inside := _within(path, src)) is not None:
                path = os.path.join(dst, *inside)
        return path

    def was_at(path: str) -> str | None:
        """Where on the disk itself the thing is that has this path by then;
        None when it has moved away from there."""
        for src, dst in reversed(homes):
            if (inside := _within(path, dst)) is not None:
                path = os.path.join(src, *inside)
            elif _within(path, src) is not None:
                return None
        return path
    # A folder goes home whole, the outer ones first, with what he has put in it
    # since. When another one has its name, the files in it go home one by one.
    one_by_one: dict[str, int] = {}
    for own, k in sorted(((change.items[n - 1], k) for n, k in where.items()
                          if found[k.n][0] == ('folder',)), key=lambda home: _depth(home[0])):
        src, there = at(k), was_at(own.path)
        if there and _fold(there) != _fold(k.path) and _look(there) != _NONE or any(
                folder in one_by_one for folder in _above(_fold(own.path))):
            one_by_one[_fold(own.path)] = own.n
        elif not _at_home(src, own.path):
            homes.append((src, own.path))
            plan.steps.append(('folder', src, own.path))
    for item in sorted(changed, key=_depth):
        if item.was == ('folder',) and (item.n not in where or _fold(item.path) in one_by_one):
            there = at(item) if found[item.n][0] != _NONE else ''
            if _fold(there) != _fold(item.path) or _at_home(there, item.path):
                plan.steps.append(('make', item.path))
            else:                             # another folder, its name in another case
                homes.append((there, item.path))
                plan.steps.append(('folder', there, item.path))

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
    if {_fold(at(item)) for item, there in plan.conflicts if there != _NONE} & {
            _fold(dst) for _src, dst, _there in moves}:
        return plan                           # another file has to go where he made this one
    plan.conflicts = []
    leaving = {_fold(src) for src, _dst, _there in moves}
    for path in [dst for _src, dst, _there in moves] + [
            i.path for i in changed if i.was[0] == 'file' and i.n not in where]:
        # A folder that goes home may bring a new file of his to a place where
        # another has to go.
        here = was_at(path)
        if (here and _fold(here) != _fold(path) and _fold(path) not in leaving
                and _fold(path) not in files and (there := _look(here)) != _NONE):
            name = change.places.name_of(here)
            base, rel = name if isinstance(name, tuple) else ('outside', here)
            plan.conflicts.append((_Item(0, base, rel, here, _NONE, _NONE), there))
    if plan.conflicts:
        return plan
    plan.need = _SPARE_BYTES + sum(i.was[1] for i in changed if i.was[0] == 'file' and (
        i.n not in where or found[where[i.n].n][2]))
    room = min(KEEP_BYTES, _free_at(change.places.archive_root) - plan.need)

    def is_big(size: int) -> bool:
        return size > max(0, min(room, _UNDO_KEEPS_BYTES))

    def is_at(path: str) -> tuple:
        """What will be at a path when a step writes over it or deletes it.
        One too big to be kept a second time is moved aside before that, and
        deleted when all else is done."""
        nonlocal room
        gone = None if _fold(path) in leaving else files.get(_fold(path))
        there, whose, _edited = (_NONE, None, False) if gone is None else found[gone.n]
        size = there[1] if there[0] == 'file' and whose is None and not mending else 0
        if is_big(size):
            plan.aside.append((_spare_beside(path), there))
            plan.steps.append(('move', path, plan.aside[-1][0], there, _NONE))
            return _NONE
        room -= size
        return there

    # No file may land on another that has yet to go home; two that swapped
    # places go by way of a spare name.
    while moves:
        taken = {_fold(src) for src, _dst, _there in moves}
        waiting = []
        for src, dst, there in moves:
            if _fold(dst) in taken and _fold(dst) != _fold(src):
                waiting.append((src, dst, there))
            else:
                plan.steps.append(('move', src, dst, there, is_at(dst)))
        if len(waiting) == len(moves):
            src, dst, there = moves[0]
            spare = _spare_beside(src)
            plan.steps.append(('move', src, spare, there, _NONE))
            waiting[0] = (spare, dst, there)
        moves = waiting
    filled = {_fold(step[2]) for step in plan.steps if step[0] == 'move'}
    for item in changed:
        if item.was[0] == 'file' and item.n not in where and item not in lost:
            plan.steps.append(('write', item.path, is_at(item.path), item.n, None))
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
        elif (there := is_at(at(item))) != _NONE:
            plan.steps.append(('delete', at(item), there))

    going = {_fold(i.path) for i in changed if i.was == _NONE and found[i.n][0] != _NONE and i.n not in only}
    were_there = {_fold(i.path) for i in changed if i.was == ('folder',)}
    for item in sorted(changed, key=_depth, reverse=True):
        whose = found[item.n][1]
        if item.was != _NONE or found[item.n][0] != ('folder',) or _fold(at(item)) in were_there or (
                where.get(whose) is item and whose not in one_by_one.values()):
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


def _count(n: int, what: str) -> str:
    return f'{n:,} {what}' + ('' if n == 1 else 's')


# ── Doing it ──────────────────────────────────────────────────────────────────

class _Changed(Exception):
    """A file is not as it was a moment ago."""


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


def _carry_out(plan: _Plan, recorder: '_Recorder') -> list[str]:
    """Do what the plan says, looking at each file again just before it is
    touched. Returns what to say about the files and folders that had to stay."""
    for step in plan.steps:
        _do(plan.change, step, recorder)
    if plan.aside:
        recorder.past_return(plan)
    return _finish_up(plan)


def _finish_up(plan: _Plan) -> list[str]:
    """What is still to be done when every file is in its place: delete what
    was moved aside, set the dates, delete the folders that are empty now."""
    stayed = [_stays(plan.change, *it) for it in plan.staying]
    for path, there in plan.aside:            # (it is gone already when this was cut off before)
        if _same(tuple(there), now := _look(path), path, None):
            _delete(path)
        elif now != _NONE:
            stayed.append(f'{plan.change.places.shown(path)} stays, because it has changed.')
    for what, path, *states in plan.tidy:
        if what == 'as':
            there, was = _look(path), states[0]
            if any(_same(tuple(state), there, path, None) for state in states):
                _unlock(path)
                os.utime(_long(path), ns=(was[2], was[2]))
                os.chmod(_long(path), was[3])
            elif not plan.aside:              # (else it is too late to put everything back)
                raise _Changed(f'{path} has just changed')
        else:
            try:
                _patiently(os.rmdir, path)
            except OSError as e:
                if _look(path) != _NONE:
                    stayed.append(_stays(plan.change, path, e=None if _names_in(path) else e))
    GeneratedRegionStamps(plan.change.places.archive_root).put_back(plan.change.stamps)
    return stayed


def _stays(change: _Change, path: str, n: int = 0, e: OSError | None = None) -> str:
    """Why a folder, or file number `n`, is still there after an undo."""
    name = change.places.shown(path)
    if n:
        return (f'{name} stays, because it is the only copy fha knows of, and with '
                f'{change.items[n - 1].now[1] / 1e6:,.0f} MB too big to keep another. If you do not want it, '
                'delete it yourself.')
    return f'{name}/ stays, ' + (
        f'though it is empty now ({e.strerror or e}).' if e else 'because it holds other files now.')


def _do(change: _Change, step: tuple, recorder: '_Recorder') -> None:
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
        _move(path, dst)
    elif what == 'delete':
        _check(path, rest[0])
        _delete(path)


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
        spare = _spare_beside(dst)
        with _or_without(spare):
            shutil.copy2(_long(src), _long(spare))
            if _look(spare)[:2] != _look(src)[:2]:
                raise OSError(errno.EIO, 'the copy came out different', dst) from None
            _patiently(os.replace, spare, dst)
        _delete(src)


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
                recorder: '_Recorder') -> None:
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
        if item.kept['sha'] != sha.hexdigest():
            raise _Changed(f'the earlier {path} did not come out as it was')
        os.utime(_long(spare), ns=(item.was[2], item.was[2]))
        os.chmod(_long(spare), item.was[3])
        with recorder.replacing(spare, item if recorder is change else None, bool(made_from)):
            _patiently(_replace, spare, path)


# ── Whether it may be done ────────────────────────────────────────────────────

class _Nothing(_Refused):
    """There is nothing to take back, or to make again."""


class _StoppedPartWay(Exception):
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
    if not first or not os.path.isfile(os.path.join(first, 'fha.yaml')) or same_place(
            first, places.tops['']):
        return
    both = {'outside', *(base for base in then
                         if base and same_place(then[base], places.path_of(base, '')))}
    shared = [i.shown for i in log.changed() if i.base in both]
    if shared:
        what = 'making it again' if log.is_undo else 'taking it back'
        raise _Refused(
            f'{history.named(log.number)} was made in another copy of this archive, which is still there: {first}. It '
            f'changed files that lie outside both ({_some(shared)}), so {what} here would change them '
            'for that copy too. Do it there instead. If you do not use that copy any more, rename its '
            'folder and run this again. Nothing was changed.')


def _refuse_torn(history: _History, change: _Kept) -> None:
    """Stop when a photo may be damaged and the file beside it may be the only
    whole copy. Which of the two is good is for him to see."""
    if torn := change.torn_photos():
        raise _Refused('\n'.join([
            f'{history.named(change.number)} cannot be taken back yet. It stopped while words were being written '
            f'into {_some([photo.shown for photo, _beside in torn])}, which may be damaged.',
            *(_lib.settle_words(Path(photo.path)) for photo, _beside in torn), 'Nothing was changed.']))


def _damage(change: _Kept) -> dict[int, str]:
    """What to say of each photo that was left half written."""
    return {i.n: f'{i.shown} was damaged when the writing into it was cut off' for i in change.damaged}


def _refuse_conflicts(history: _History, plan: _Plan, *, redo: bool = False,
                      copies: bool = False, mending: bool = False) -> None:
    """Stop when a file is not as the command left it, saying which newer
    changes to take back first, or that somebody changed it by hand or moved it.
    (`mending` puts back an undo that stopped part way. The one that follows it
    looks for what he has moved.)"""
    word, this = 'made again' if redo else 'taken back', history.named(plan.change.number)
    if plan.missing:
        raise _Refused(f'{this} cannot be {word} now, because this folder is not there: '
                       + ', '.join(plan.missing) + '. Is its drive plugged in?')
    here, moved = _look_for_gone(history, plan, mending)
    if not plan.conflicts:
        return

    @functools.cache
    def waits_for_this(newer: _Kept) -> bool:
        """Whether that one cannot be taken back first either: the one of the
        two let the other in, and went on after that."""
        its = _plan(newer)
        _look_for_gone(history, its, True)
        return any(c.number == plan.change.number for c, _names in _to_go_first(
            history, newer, {}, {newer.key(i.base, i.rel) for i, _there in its.conflicts}))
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
    unsure = all(item.now == _CHANGED_SINCE for item, _there in by_hand)
    out = [f'{this} cannot be {word}, because files it touched '
           f'{"may " * (unsure and not by_change)}have been changed since.']
    if by_change:
        first = _to_go_first(history, plan.change, by_change,
                             {plan.change.key(i.base, i.rel) for i, _there in plan.conflicts})
        out += [*_those_first(history, first, 'changed them'), *_goes_too(first, plan.change.number, word)]
    if by_hand:
        out += _by_hand(history, plan, by_hand, by_turns, moved, unsure, copies and not redo)
    if redo and copies and (its := [copy for item, _there in plan.conflicts if item.rel.lower().endswith(
            _TEXT_SUFFIXES) and (copy := _earlier_copy(history, plan.change, item))]):
        out.append(f'What change {plan.change.number} had written is kept, for you to copy from: {_some(its)}')
    if not redo and (folder := _set_aside_folder(plan.change)):
        out.append('Or put this set-aside back around those changes, which leaves them as they are '
                   'and lists what is left to do by hand:\n'
                   f'  {fha_launcher()} set-aside --undo {folder}')
    out.append('Nothing was changed.')
    raise _Refused('\n'.join(out))


def _by_hand(history: _History, plan: _Plan, by_hand: list, by_turns: dict[str, int],
             moved: dict[int, tuple[str, bool]], unsure: bool, copies: bool) -> list[str]:
    """What to say of files that somebody has changed by hand, or moved: what
    is the matter with each, where the earlier one is, and what he can do."""
    change, lines = plan.change, []
    back, lost, words, others, gone, new = [], [], [], [], [], []      # what he can do about each of them
    for item, there in by_hand:
        now, untouched = moved.get(item.n, (None, False))
        own, copy = change.original(item), None
        lines.append(f'  {item.shown}' + (
            f'  (change {n} changed it too, by turns with this one: {shorten(history.glance(n)["line"], 60)})'
            if (n := by_turns.get(item.shown)) else f'  (it is {now} now)' if now else
            '  (deleted or moved)' if item.n in plan.same else _since(item, there)))
        if now:                               # (one that it made, and he wrote in, has to go in any case)
            (back if untouched or item.was != _NONE or own else new).append(now)
            continue
        if copies:
            copy = _earlier_copy(history, change, item)
        if own and any(i.holds == own.n and i is not item and change.as_left(i, _look(i.path)) for i in change.items):
            own = None                        # this is a copy of a scan, and that is whole
        if item.n in plan.same:
            lines[-1] += f'\n    the same file is at {plan.same[item.n]}'
        if copy:
            lines[-1] += f'\n    the earlier one, from before the command: {copy}'
        if there[0] == 'file' and _NONE in (item.was, item.now) and not own:
            new.append(item.shown)
        elif copy:
            (gone if there == _NONE else words if item.now != _CHANGED_SINCE and
             item.rel.lower().endswith(_TEXT_SUFFIXES) else others).append(item.shown)
        elif copies and own and (item.edits or own is not item):
            lines[-1] += '\n    no earlier copy of it is kept, because that command only ' + ' and '.join(
                [f'moved it from {own.shown}'] * (own is not item) + ['wrote words into it'] * bool(item.edits))
            lost.append((item, there))
    out = ['fha cannot tell whether somebody changed these, and leaves them alone:' if unsure else
           'Somebody changed these by hand or with another program'
           + ', or two fha commands did by turns' * bool(by_turns or any(i.shared for i, _there in by_hand))
           + ', and that is left alone:',
           *lines[:_LONG_LIST], *[f'  and {len(lines) - _LONG_LIST:,} more'] * (len(lines) > _LONG_LIST)]
    rest = {i.n for i in change.changed()} - {i.n for i, _there in plan.conflicts}
    earlier = len(words + others + gone)
    if words and not rest and len(by_hand) == 1:
        return [*out, 'Your own words are only in that file. To undo it by hand, open both files and copy '
                      'what you want from the earlier one.']
    if change.is_undo and len(new + back) < len(by_hand):
        return [*out, 'To do it again, run that command again.']
    if earlier + len(new + back + lost) < len(plan.conflicts):
        return out + ['That change can only be undone by hand.'] * (copies and len(by_hand) == len(plan.conflicts))

    def they(names: list, one: str, more: str) -> str:
        return one if len(names) == 1 else more
    keep = others + [item.shown for item, there in lost if there[0] == 'file']
    first, or_else = _get_back(change, [item for item, _there in lost], plan.same) if lost else ([], [])
    steps = [f'Move {_some(back)} back to where {they(back, "it was", "they were")}.'] * bool(back) + [
        f'Copy your own words out of {_some(words)}.'] * bool(words) + [
        f'Keep a copy of {_some(keep)} outside the archive, on your desktop for instance.'] * bool(keep) + first + [
        f'Put the earlier {"file in its place" if earlier == 1 else "files in their places"}.'] * bool(earlier) + [
        f'Move {_some(new)} out of the archive, to your desktop for instance.'] * bool(new) + [
        'Run this again.'] + ['Type your words back in.'] * bool(words)
    out += [f'To have {"the rest" if rest and len(back) < len(plan.conflicts) else "it"} '
            f'{"made again" if change.is_undo else "taken back"} all the same:',
            *(f'  {n}. {step}' for n, step in enumerate(steps, 1)), *or_else]
    return out


def _get_back(change: _Kept, lost: list[_Item], same_as: dict[int, str]) -> tuple[list[str], list[str]]:
    """How he gets files back that a command only moved, and that have been
    deleted or changed since: what to do, and what else if that fails. (The scan
    of a document is the same as the copy of it that was filed, and he may have
    another: `same_as`. A photo has a keyword in it then.)"""
    filed = [(item, i) for item in lost if (own := change.original(item))
             for i in change.places_of(own.base, own.rel) if i is not item and i.now[0] == 'file']
    same = {item.shown: i.shown for item, i in filed
            if i.now[:2] == item.now[:2] and not i.edits and change.as_left(i, _look(i.path))} | {
                item.shown: same_as[item.n] for item in lost if item.n in same_as}
    if len(same) == len(lost) <= 3:
        return [f'Copy {copy} to {name}.' for name, copy in same.items()], []
    names = {_fold(i.shown) for _item, i in filed}
    made = [rid for i in change.changed() if i.was == _NONE and i.rel.startswith('sources/')
            and _look(i.path)[0] == 'file' and any(name in _fold(_text_of(_read(i.path))) for name in names)
            for rid in sorted(_ids_in(os.path.basename(i.rel)))]
    it, was, record = ('it', 'it was', 'record') if len(lost) == 1 else ('them', 'they were', 'records')
    return [f'Put {_some([item.shown for item in lost])} back as {was}. The recycle bin or a backup may have {it}.'
            ], [f'If you cannot get {it} back, ' + (
                f'take the {record} out of the archive instead:\n  {fha_launcher()} set-aside '
                f'{" ".join(made if len(made) <= 3 else ["S-ID"])} --alone --reason "Filed by mistake"' if made else
                'that change can only be undone by hand.')]


def _look_for_gone(history: _History, plan: _Plan,
                   mending: bool) -> tuple[dict[int, str], dict[int, tuple[str, bool]]]:
    """Look for each file that is not where the change left it: to undo the rest
    without that one would leave it where it is, with nothing it belongs to.
    Returns where newer commands have put them, and where he has (`_moved_to`),
    both by their numbers. Those, and what a newer command has deleted, are in
    the way of the undo. Any other is no obstacle, and `nowhere` when it does
    not come back either."""
    change, here, his = plan.change, {}, {}
    at_home = {i.n for i in change.items if i.was[0] == 'file' and change.as_before(i, _look(i.path))}
    gone = [i for i in change.changed() if i.now[0] == 'file' and _look(i.path) == _NONE
            and (i.holds or i.edits) not in at_home]
    newer = history.newer_than(change) if gone else []
    for item in gone:
        at = item
        for c in newer:
            if (own := c.by_key.get(c.key(at.base, at.rel))) and c.is_changed(own):
                at = c.carriers().get(own.n, own)
        own = change.by_key.get(change.key(at.base, at.rel))
        if at is item or own and own is not item and change.is_changed(own):    # (it had it again after that one)
            his[item.n] = item
        elif at.path != item.path and _look(at.path)[0] == 'file':
            here[item.n] = at.shown
    moved, plan.same = ({}, {}) if mending else _moved_to(history, change, newer, his.values())
    known = {i.n for i, _there in plan.conflicts}
    plan.nowhere = [i for i in his.values() if i.n not in moved.keys() | known and i.was == _NONE]
    plan.conflicts += [(i, _NONE) for i in gone if i.n not in known and (i.n not in his or i.n in moved)]
    return here, moved


def _not_found(plan: _Plan) -> list[str]:
    """The files that fha does not find, as he reads it."""
    return [i.shown + (f' ({plan.same[i.n]} is the same)' if i.n in plan.same else '') for i in plan.nowhere]


def _moved_to(history: _History, change: _Kept, newer: list[_Kept],
              gone) -> tuple[dict[int, tuple[str, bool]], dict[int, str]]:
    """Where he has put files that are not where a change left them: {the
    number of each: (its name now, whether that is all he did to it)}. And, for
    others of them, where there is one that is the same.

    A file is known by what is in it. One that he has written in as well is
    known by an ID: a record by its own, any other by one that the command has
    made and that is in its name or in it. But a scan that the command only
    moved or copied he may have had all along as well, in his photo library or
    for another record, and there it has to stay. So without such an ID nobody
    says that it is the one, only that it is the same."""
    names, sizes, records = {}, {}, {}        # its name, size or own ID -> the files that it may be
    for item in gone:
        name = _fold(os.path.basename(item.path))
        names.setdefault(name, []).append(item)
        sizes.setdefault(item.now[1] or None, []).append(item)
        if name.endswith(_RECORD_SUFFIXES) and (
                (_lib.parse_filename(name) or {}).get('kind') not in _lib.COMPANION_KINDS):
            for rid in _ids_in(name):
                records.setdefault(rid, []).append(item)
    done = change.end['end'] if change.end else change.path.stat().st_mtime

    def by_id(path: str, name: str, st: os.stat_result) -> list[_Item]:
        """Which of them a file is, as an ID says."""
        out = []
        if records and name.endswith(_RECORD_SUFFIXES) and (
                _ids_in(name) & records.keys() or _since_then(st.st_mtime_ns, done)):
            own = _ID_LINE_RE.search(text := _text_of(_read(path)))
            # (A person's research file has the same ID, but no name.)
            out += records.get(own.group(1).lower(), []) if own and _NAME_LINE_RE.search(text) else []
        if name in names and change.ids and (
                change.ids & _ids_in(name) or change.ids & _ids_in(_text_of(_read(path)))):
            out += names[name]
        return out

    def is_another(path: str) -> bool:
        """Whether a command has put that file there, as it is."""
        if not isinstance(name := history.places.name_of(path), tuple):
            return False
        there, own = _look(path), change.by_key.get(change.key(*name))
        return own is not None and (change.as_left(own, there) or change.as_before(own, there)) or any(
            (made := c.by_key.get(c.key(*name))) and made.was == _NONE and c.original(made) is None
            for c in newer)

    def is_older(item: _Item) -> bool:
        """Whether what the command left there is what somebody else had made."""
        own = change.by_key.get(change.first_at(item))
        return bool(item.holds) or own not in (None, item) and not item.edits and own.was[:2] == ('file', item.now[1])
    moved, same_as = {}, {}                   # its number -> [(written in, or with another name; where it is)]
    for base, top in history.places.tops.items() if names else ():
        for path, st in _files_in(top, frozenset() if base else _NOT_KEPT):
            name = _fold(os.path.basename(path))
            known, named = by_id(path, name, st), names.get(name, ())
            for item in {i.n: i for i in [*known, *sizes.get(st.st_size, ())]}.values():
                same = st.st_size == item.now[1] and (_sha_of(path, sys.maxsize) == item.sha if item.sha else
                                                      item in named or st.st_mtime_ns == item.now[2])
                # (A copy that he had before is older than what the command made.)
                if not (item in known or same and (item in named or item.was != _NONE or change.original(item)
                                                   or _since_then(st.st_ctime_ns, change.head['at']))
                        ) or is_another(path):
                    continue
                if item in known or not is_older(item):
                    moved.setdefault(item.n, []).append((not same, history.places.shown(path)))
                else:
                    same_as.setdefault(item.n, []).append((item not in named, history.places.shown(path)))
    return ({n: (min(its)[1], not min(its)[0]) for n, its in moved.items()},
            {n: min(its)[1] for n, its in same_as.items() if n not in moved})


def _ids_in(text: str) -> set[str]:
    return {m.group().lower() for m in ID_RE.finditer(text)}


def _to_go_first(history: _History, change: _Kept, files: dict[int, list[str]],
                 keys: set = frozenset()) -> list[tuple[_Kept, list[str]]]:
    """What has to go before `change` can be taken back, or made again: the
    newest last, each with what to name of it. Those are the ones in the way
    (`files`: their numbers, and what to name), those that changed the same files
    (`keys`) before them, and each later one that is in the way of these."""
    keys, out = set(keys), []
    for c in history.newer_than(change):
        its = {c.key(i.base, i.rel): i.shown for i in c.changed()}
        if c.number in files or keys & its.keys():
            out.append((c, files.get(c.number) or [its[key] for key in its if key in keys]))
            keys |= its.keys()
    return out


def _those_first(history: _History, first: list[tuple[_Kept, list[str]]], did: str) -> list[str]:
    """What to type for that, the newest first. To be rid of an undo, he makes
    that change again."""
    out = [f'  {fha_launcher()} undo {"--redo " * c.is_undo}{c.number}    ({"you took back " * c.is_undo}'
           f'{shorten(history.glance(c.number)["line"], 60)}: {_some(names)})' for c, names in reversed(first)]
    one, undone = len(first) == 1, sum(c.is_undo for c, _names in first)
    if undone == len(first):
        start = f'fha undo {did}. Make ' + ('that change again first:' if one else
                                            'these changes again first, from the top down:')
    elif undone:
        start = f'Newer fha commands {did}. Do this first, from the top down:'
    else:
        start = f'A newer fha command {did}. Take that back first:' if one else (
            f'Newer fha commands {did}. Take these back first, from the top down:')
    return [start, *out[:_LONG_LIST],
            *[f'  and {len(out) - _LONG_LIST:,} more after those'] * (len(out) > _LONG_LIST)]


def _goes_too(first: list[tuple[_Kept, list[str]]], n: int, word: str) -> list[str]:
    """What it costs him to take those back: they cannot be made again once
    change `n` is `word`, because their files are not as they left them then."""
    theirs = [c for c, _names in first if not c.is_undo and not _writes_lists(c.head['words'])]
    files = list(dict.fromkeys(i.shown for c in theirs for i in c.changed() if i.now[0] == 'file' and (
        i.edits or i.rel.lower().endswith(_TEXT_SUFFIXES))))
    return [f'What {"that one" if len(theirs) == 1 else "they"} wrote goes too, and once change {n} is {word} it '
            f'cannot be made again. So first copy out what you want to keep, from {_some(files)}.'] * bool(files)


def _in_the_way(history: _History, plan: _Plan):
    """Each file that is not as a change left it: (its item, what is there now,
    the newest change that did something to it since, or None). An undo counts
    when the file is as that left it."""
    newer = history.newer_than(plan.change) if plan.conflicts else []
    for item, there in plan.conflicts:
        yield item, there, max((c for c in newer if (other := c.by_key.get(c.key(item.base, item.rel)))
                                and (c.is_changed(other) and (not c.is_undo or c.as_left(other, there))
                                     or c.is_dated(other) and other.now == there)),
                               key=lambda c: c.head['at'], default=None)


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
        return ('  (deleted, or moved out of the archive)' if item.now != _NONE else
                '  (its earlier text was not kept)')
    if item.shared:
        return '  (another fha command changed it too, by turns with this one)'
    if item.now == _NONE:
        return '  (there is a new file with that name)'
    if item.now == _CHANGED_SINCE:
        return '  (the command was cut off while writing this, and it may have been changed since)'
    if there[0] == item.now[0] == 'file' and item.now[3] & ~there[3] & stat.S_IWUSR:
        return '  (marked read-only)'
    return ''


def _place_of_copy(history: _History, change: _Kept, item: _Item) -> Path:
    return history.folder / 'earlier' / f'{change.number:06d}' / item.base / item.rel


def _unsure(history: _History, change: _Kept) -> list[tuple[_Item, Path, str]]:
    """The photos that somebody may have changed after the command was cut off,
    each with the place for a copy of it, and that place as he reads it."""
    return [(i, path := _place_of_copy(history, change, i), path.relative_to(history.archive_root).as_posix())
            for i in change.items if i.n in change.unsure and _look(i.path)[0] == 'file']


def _earlier_copy(history: _History, change: _Kept, item: _Item) -> str | None:
    """Write out a file as it was before the command, for him to copy from by
    hand, and say where it is."""
    was = change.original(item) or item
    if was.was[0] != 'file' or not was.kept or was.base == 'outside':
        return None
    path = _place_of_copy(history, change, was)
    sha, found = was.kept['sha'], hashlib.sha256()
    try:
        if _look(str(path))[0] == 'file' and _sha_of(str(path), sys.maxsize) == sha:
            return path.relative_to(history.archive_root).as_posix()     # he has been told of it before
        os.makedirs(_long(str(path.parent)), exist_ok=True)
        with open(_long(str(path)), 'wb') as fh:
            for piece in change.earlier(was, item.path):
                fh.write(piece)
                found.update(piece)
        os.utime(_long(str(path)), ns=(was.was[2], was.was[2]))
        if sha == found.hexdigest():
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
# What stands in a file for `fha claim new --from-file` (§3b), and in no record.
_DRAFTS_RE = [re.compile(rf'(?:^|[{{,])[- \t]*["\']?{key}["\']?[ \t]*:', re.M) for key in ('source', 'facts')]


def _is_drafts(text: str) -> bool:
    """Whether this is the file of drafts that `fha claim new --from-file` works
    from, or a copy of one, whatever its name. The new IDs are noted in it, and
    that is no part of the change (`_lib.not_for_undo`)."""
    return not FRONT_RE.match(text) and all(key.search(text) for key in _DRAFTS_RE)


def _what_ties(rel: str, text: str) -> str:
    """The part of a file that ties something to the IDs and places in it: all
    of a record, which has an `id:` of its own at the top, and of a YAML file.
    Any other text only mentions them (a note, the log of tool problems, what
    one assistant hands over to the next), unless it is in the lists above it."""
    front, his_note = FRONT_RE.match(text), _fold(rel).startswith('notes/')
    lists = front.group() if front else ''
    if his_note or rel.lower().endswith('.md') and not _ID_LINE_RE.search(
            lists or re.split(r'\n\s*\n', text, maxsplit=1)[0]):
        return lists
    return text


def _refuse_named_since(history: _History, change: _Kept) -> list[str]:
    """Stop when something the command made is named by another record now:
    taking it back would leave that record pointing at nothing.

    That is a record it made, by its ID, and a photo or scan it filed, by its
    place. An ID it had only begun to use counts as well: when a filing was cut
    short, he may have written the record himself. A file that only mentions it
    (`_what_ties`) stops nobody, and what to say of those is returned."""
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
        return []

    def named_in(text: str) -> set[str]:
        """Which of those a record names, as he knows them."""
        low = _fold(text)
        return {made[rid] for m in ID_RE.finditer(text) if (rid := m.group().lower()) in made} | {
            shown for folder, files in filed.items() if folder in low
            for name, shown in files.items() if name in low}
    newer = history.newer_than(change)
    done = change.end['end'] if change.end else change.path.stat().st_mtime
    named, notes = [], {}
    for rel, path in _records_since(history.archive_root, done, newer):
        item = change.by_key.get(change.key('', rel))
        if item is not None and change.is_changed(item):
            continue
        text = _text_of(_read(path))
        found = named_in(text)
        if not found or is_generated_text(text) or _is_drafts(text):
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
        if not named_in(_what_ties(rel, text)):
            notes[rel] = found
            continue
        named.append((rel, sorted(found), max((c.number for c, _other in since), default=None)))
    if not named:
        still, stay = ('names', 'stays as it is') if len(notes) == 1 else ('name', 'stay as they are')
        return [f'{_some(list(notes))} still {still} {_some(sorted(set().union(*notes.values())))}, and {stay}.'
                ] * bool(notes)
    out = [f'{history.named(change.number)} cannot be taken back, because other records name what it made:']
    for rel, names, _n in named[:_LONG_LIST]:
        out.append(f'  {rel} names {_some(names)}')
    if len(named) > _LONG_LIST:
        out.append(f'  and {_count(len(named) - _LONG_LIST, "more record")}')
    numbers: dict[int, list[str]] = {}
    for rel, _names, n in named:
        if n:
            numbers.setdefault(n, []).append(rel)
    if numbers:
        out += _those_first(history, _to_go_first(history, change, numbers), 'did that')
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


def _records_since(archive_root: Path, at: float, newer: list[_Kept]) -> list[tuple[str, str]]:
    """The record files written since then, in order: (name in the archive,
    path). What `newer` changes wrote is among them whatever its date."""
    found = {}
    for path, st in _files_in(str(archive_root), _NOT_KEPT | {'photos', 'tools', 'docs'}):
        if path.lower().endswith(_RECORD_SUFFIXES) and _since_then(st.st_mtime_ns, at):
            rel = _below(path, str(archive_root))
            found[_fold(rel)] = rel, _long(path)
    for item in (i for c in newer for i in c.changed() if not i.base and i.rel.lower().endswith(_RECORD_SUFFIXES)):
        if _fold(item.rel) not in found and _look(item.path)[0] == 'file':
            found[_fold(item.rel)] = item.rel, _long(item.path)
    return sorted(found.values())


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

    def is_drafts(path: str, size: int) -> bool:
        with contextlib.suppress(OSError):    # (they stand at the start of a file, if at all)
            return _is_drafts(_text_of(_read(path, min(size, 1 << 20))))
        return False
    for base, top in history.places.tops.items():
        for path, st in _files_in(top, frozenset() if base else _NOT_KEPT):
            # (A copy has the date of what it was made from, and one of its own beside that. The files
            # of the part before this one were written just before it began, and are no work of its own.)
            if any(change.head['at'] <= at / 1e9 < change.since + _JUST_AFTER and _since_then(at, change.since)
                   for at in (st.st_mtime_ns, st.st_ctime_ns)):
                name = history.places.name_of(path)
                if isinstance(name, tuple) and not is_known(change.key(*name)) and not is_drafts(path, st.st_size):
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
    paths = [step[1] for step in plan.steps if step[0] in ('move', 'delete', 'write')]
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


def _some(names: list[str]) -> str:
    return ', '.join(names[:3]) + (f' and {len(names) - 3} more' if len(names) > 3 else '')


# Said here where a command has no line of help to show: it has a parser of its
# own, or reads its second word itself.
_PLAIN = {
    'claim new': 'Write down a new claim in a source record.',
    'convert-mining': 'Bring an old research export into the archive.',
    'gedcom import': 'Bring a tree from another genealogy program into the archive.',
    'process refile': 'Move a filed scan or photo to the other folder.',
    'site hide': 'Leave a part off a page of the family site.',
    'site home': 'Write the words on the home page of the family site.',
    'site look': 'Change how the family site looks.',
    'site set': 'Change a setting of the family site.',
    'site unhide': 'Put a part back on a page of the family site.',
    'site unset': 'Put a setting of the family site back to what it is by itself.',
}


def _in_plain_words(line: str) -> str:
    """The command's own line of help: what it does, for somebody who does not
    read command lines."""
    first, *words = line.split()
    words = turns.words_in(words)[:2]
    said = _PLAIN.get(' '.join(words)) or _PLAIN.get(words[0] if words else '', '')
    if said or first != 'fha':                # (a file dropped on the workbench's inbox)
        return said
    with contextlib.suppress(Exception):      # the command line itself is shown in any case
        import fha                            # the dispatcher holds every command's parser
        parser = fha.build_full_parser(words[0])
        for word in words:                    # the second one may be the name of a file
            sub = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
            said = next(c.help for c in sub._choices_actions if c.dest == word)
            parser = sub.choices[word]
    return said


_LISTED = 20                                  # how many changes `--list` shows by itself


def run_list(archive_root: str | Path, limit: int = _LISTED) -> Result:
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
                         f'`{shorten(entry["line"], 80)}`, {_when(entry["at"])}.',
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
    if torn or plan.missing or any(step[0] != 'make' for step in plan.steps) or (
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
                           if i in change.damaged or i.n in change.unsure or i.now == _CHANGED_SINCE)
                    or entry['state'] == 'cut short' and _is_filing(entry['words'])
                    and change.at.get('name') and 'text' in _cut_filing(history, entry, change))
    except (_Refused, ValueError):            # he has gone on with it some other way, or it never began
        return False
    except OSError:
        return True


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
                f' To make the change again that you took back last: {fha_launcher()} undo --redo {gone}'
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
        plan, staying, nowhere, notes = None, (), [], []
        if cut := history.cut_off(n):         # what is left to do shows once that is put right
            begun = history.change(n, cut)
            _refuse_shared(history, begun)
            if begun.finishing is None:
                _refuse_conflicts(history, _plan(begun, mending=True), redo=redo, mending=True)
        else:
            log = history.change(n, '.undo') if redo else change
            _refuse_shared(history, log)
            _refuse_unkept(history, log)
            _refuse_torn(history, log)
            plan = _plan(log)
            _refuse_conflicts(history, plan, redo=redo, copies=copies)
            nowhere = _not_found(plan)
            staying = [n for _path, n in plan.staying] + [i.n for i in plan.nowhere]
            if redo:                          # what that undo has not touched is there already
                undone = {log.key(i.base, i.rel) for i in log.changed() if i not in plan.nowhere}
                staying = [i.n for i in change.items if change.key(i.base, i.rel) not in undone]
            else:
                notes = _refuse_named_since(history, change)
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
            for n, said in _damage(change).items() if change.original(change.items[n - 1])] + [
            f'fha cannot tell whether somebody has changed {item.shown} since. So a copy of it as it is now '
            f'goes to {place} first.' for item, _path, place in _unsure(history, change) if not redo] + [
            f'{i.shown} is not there any more. The earlier one comes back, and if you moved this one, it stays '
            'where it is now.' for i in change.items if not redo and i.n in change.unsure and i.was[0] == 'file'
            and _look(i.path) == _NONE],
        part=change.at.get('name'),
        what=_describe(change, redo, staying) + [
            ('Leave these out, because fha does not find them any more (one that you moved stays where it is now)',
             nowhere)] * bool(nowhere),
        staying=[_stays(change, *it) for it in plan.staying] + notes if plan and not redo else [],
        nothing_left=plan is not None and not (plan.steps or plan.staying) and all(
            step[0] == 'as' and _look(step[1])[3:] == step[2][3:] for step in plan.tidy), nowhere=nowhere,
        passed_over=[] if redo or number else history.passed_over(entry.get('end', entry['at'])))
    return result


def _unkept(undo: _Kept) -> str | None:
    """Why making it again would miss a file: one that was too big to keep."""
    here = undo.carriers()
    return undo.stub or next((i.lost for i in undo.changed() if i.lost and i.n not in here), None)


def _refuse_unkept(history: _History, undo: _Kept) -> None:
    if why := _unkept(undo):
        raise _Refused(f'{history.named(undo.number)} cannot be made again: {why}.')


_PRIVACY_RE = re.compile(r'\brestricted:[^,}\n]*|^[ \t-]*living:.*', re.M)


def _privacy_in(items: list[_Item]) -> dict[str, list[str]]:
    """What each record of a change says of who and what is private."""
    out = {}
    for item in items:
        if item.path.endswith(('.md', '.yaml')):
            with contextlib.suppress(OSError):    # not there, before the undo or after it
                out[item.path] = _PRIVACY_RE.findall(_text_of(_read(item.path)))
    return out


def _shown_otherwise(archive_root: Path, items: list[_Item]) -> bool:
    """Whether a site that he shares shows these records as something else than
    they are now. A build notes the date and size that each file had, and an
    undo brings the old date back too, so a site from before the change is right
    again. One that cannot tell counts as out of date. (The preview is his own.)"""
    import site_changes                       # only now: those are big files
    import site_journal
    from set_aside import _site_targets
    on_it = [i for i in items if not i.base and i.rel.split('/')[0] in (
        *site_changes._INPUT_DIRS, *site_changes._INPUT_FILES)]
    for target, mode in _site_targets(archive_root).items() if on_it else ():
        if mode not in ('standalone', None):
            continue
        key = target.removeprefix('site-')
        if (archive_root / site_journal.JOURNAL_DIR / f'touched-{key}.txt').exists():
            return True      # pages were changed since the build the journal is of (`site_touched`)
        noted, last = {}, b''
        with contextlib.suppress(OSError, ValueError, TypeError, KeyError), open(
                archive_root / site_journal.JOURNAL_DIR / f'journal-{key}.jsonl', 'rb') as fh:
            noted = dict(json.loads(fh.readline())['inputs'])
            for last in fh:                   # (its last line says that it was finished)
                pass
        if not last.startswith(b'{"t":"end"') or any(
                noted.get(i.rel) != site_journal.file_sig(i.path) for i in on_it):
            return True
    return False


def run_undo(archive_root: str | Path, number: int, *, redo: bool = False) -> Result:
    """Take change `number` back (or make it again): every file, or none.

    The caller holds the heavy-run lock and has his yes. Everything is looked
    at again here, because he may have taken a while to answer."""
    result = Result()
    try:
        history = _History(archive_root)
        n = _choose(history, number, redo)
        change = history.change(n)
        private = _privacy_in(change.changed())
        stayed, nowhere = _carry(history, n, redo)
    except LookupError as e:
        return result_fail(result, 'not-found', e.args[0], exit_code=EXIT_WARNINGS,
                           level='warning')
    except (_Refused, OSError) as e:          # (an error here is from before the first change)
        return result_fail(result, 'refused', str(_unread(e) if isinstance(e, OSError) else e),
                           exit_code=EXIT_ERRORS)
    except _StoppedPartWay as e:
        return result_fail(result, 'failed', str(e), exit_code=EXIT_FAILURE)
    except KeyboardInterrupt:                 # before the first file was touched
        return result_fail(result, 'failed', 'Stopped (Ctrl+C). Nothing was changed.')
    result.data.update(number=n, redo=redo, line=change.head['line'])
    changed = [i for i in change.changed() if i.base != 'outside']
    for item in [*changed, *change.dated()]:
        if item.base != 'outside':
            result.note_changed(item.path)
    part = change.head.get('part') or {}
    left = [i.shown for i in changed if not redo and i.was == _NONE and _look(i.path)[0] == 'file']
    also = f'Every {"other " if left or nowhere else ""}file is as it was before '
    if nowhere:
        also = (f'fha does not find {_some(nowhere)} any more: if you moved '
                + ('it, it stays where it is now. ' if len(nowhere) == 1 else 'them, they stay where they are now. ')
                + also)
    if redo:
        result.add('info', f'Made again. {also}you took it back.')
    elif after := _after_the_log(history, change):
        result.exit_code = EXIT_WARNINGS
        result.add('warning', 'Taken back, as far as fha had noted what that command did. It was cut off, '
                   'and these were written just after that. Look at each of them: it may be as the command '
                   'left it.\n' + '\n'.join(f'  {name}' for name in after))
    else:
        result.add('info', 'Taken back' + f', all but {_some(left)}' * bool(left) + f'. {also}'
                   + (f'the command came to {part["name"]}.' if part.get('name') else
                      'that command.' if not part else 'that.'))
    for folder in stayed:
        result.add('info', folder)
    if not redo and (whole := _before_that(history, change)):
        result.add('info', f'To take back {_the_ones(part["parts"])} before that as well: '
                   f'{fha_launcher()} undo {whole}')
    name, again = change.at.get('name', ''), f'To make the change again: {fha_launcher()} undo --redo {n}'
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
    # (The catalog ties no photo to somebody set aside, and he may have made it before they were back.)
    back = any(i.rel.startswith('set-aside/') and i.rel.endswith('/MANIFEST.md') and _look(i.path) == _NONE
               for i in changed)
    if (cache / 'photos.sqlite').exists() and (back or any(
            history.places.is_photo(i.path) for i in changed if 'file' in (i.was[0], i.now[0]))):
        result.add('info', f'Next: run `{fha_launcher()} photoindex` to refresh the photo catalog.')
    now, aside = _privacy_in(changed), any(i.rel.startswith('set-aside/') for i in changed)
    theirs = [i for i in changed if private.get(i.path) != now.get(i.path)
              and (aside or i.path in private and i.path in now)]
    if theirs and _shown_otherwise(history.archive_root, theirs):
        result.add('info', 'This changes who or what is kept off the shared site, and the one you built earlier '
                   'still shows things as they were. Run `fha site --full` before you share it again.')
    return result


def _why(e: BaseException) -> str:
    if isinstance(e, KeyboardInterrupt):
        return 'Stopped (Ctrl+C).'
    return f'{e.why}.' if isinstance(e, _Damaged) else f'This went wrong: {e}.'


def _carry(history: _History, n: int, redo: bool) -> tuple[list[str], list[str]]:
    """Take change `n` back, or make it again (`redo`). Returns what to say
    about the folders that had to stay, of copies that were made for him and of
    notes that still name something, and the files that are `nowhere`.

    Both keep a log of their own while they work, the same way a command does:
    `.undo` and `.redo`. It says exactly how far they came, so one that stops
    part way is put back from it, at once or, if it was killed, the next time."""
    settled, stayed_then = _put_right_cut_off(history, n)
    if history.undone(n) != redo:
        return stayed_then, []                # that was all there was left to do
    also = []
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
            also = _refuse_named_since(history, log)
            for item, path, place in _unsure(history, log):
                os.makedirs(_long(str(path.parent)), exist_ok=True)
                shutil.copy2(_long(item.path), _long(str(path)))
                also.append(f'{item.shown} as it was until now is in {place}, in case somebody had changed it.')
            if log.unended:
                log.finish(cut=True)
        history.note_cut_short_since(n)
    except (_Refused, OSError) as e:
        why = str(_unread(e) if isinstance(e, OSError) else e)
        if settled:
            why = '\n'.join([settled, *stayed_then, why.replace('Nothing was', 'Nothing else was')])
        raise _Refused(why) from e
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
                history.path(n, '.again').touch()     # (its date says when, `newer_than`)
            elif why := _unkept(recorder):    # then what it did keep is good for nothing
                _keep_nothing(history.path(n, '.undo'), why)
            for item in log.items if spoiled else ():     # nobody will ask for that one again
                if 'aside' in (item.kept or ()):
                    with contextlib.suppress(OSError):
                        _delete(Path(log.aside(item)))
    except BaseException as e:
        if not recorder.ended:
            raise _StoppedPartWay('\n'.join([_put_right(recorder, e), *stayed_then])) from e
    # (The other folders were wanted again, and are in use.)
    return stayed + more + also, _not_found(plan)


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
    how = (f'The files have been {word}, but what was moved aside for that is still there' if recorder.finishing
           else f'Some of the files have been {word} and some have not{also}')
    return (f'{_why(e)} {how}. Run this again to finish: '
            f'{fha_launcher()} undo {"--redo " if redo else ""}{recorder.undo_of}')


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


def _put_right_cut_off(history: _History, n: int) -> tuple[str, list[str]]:
    """Put right an undo of change `n`, or a --redo of it, that was killed part
    way: back to how it was before that, or on to the end where only files too
    big to keep twice were left. Returns what was done, if there was one, and
    what to say about the folders that had to stay."""
    found, said, stayed = history.cut_off(n), '', []
    if found:
        begun = history.change(n, found)
        _refuse_shared(history, begun)
        try:
            if begun.finishing is not None:
                of = history.change(n, '.undo' if found == '.redo' else '.change')
                stayed = _finish_up(_Plan(of, **begun.finishing))
                begun.finish(stub='a file was too big to keep')
                said = 'The undo that was cut off has been finished.'
            else:
                recorder = _Recorder(begun.head.get('words', ()), undo_of=n, ending=found)
                try:
                    recorder.go_on(begun)
                    stayed = _put_back(recorder)
                    said = 'The undo that was cut off has been put right first.'
                finally:
                    recorder.close()
        except (_Changed, OSError, KeyboardInterrupt) as e:
            raise _StoppedPartWay(f'An undo of this change was cut off part way, and that could not be put '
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
    print(f'  {shorten(data["line"], 200)}')
    for said in data['cut']:
        print(f'  {said}')
    if data['state'] == 'partly taken back':
        print('  An earlier `fha undo` was cut off part way through this. This puts that right '
              'first.')
    for entry in data['passed_over']:
        print(f'Passed over: `{shorten(entry["line"], 80)}`, {_when(entry["at"])}. '
              + ('It made files that can be made again, and changed none of your records.'
                 if entry['covered'] else '`fha undo` does not cover it.'))
    if data['before']:
        print('  It only wrote lists that fha makes from your records. The change before it is '
              f'{data["before"]["n"]}, `{shorten(data["before"]["line"], 80)}`.')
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
        print('  ' + ('There is nothing else to put back' if data['nowhere'] else 'That has been done already')
              + ', so this only notes it.')


def _print_list(data: dict) -> None:
    changes = data['changes']
    if not changes:
        print('fha has kept no changes for this archive yet.')
        return
    import textwrap
    wide = max(len(_when(c['at'])) for c in changes)
    for c in changes:
        files = c.get('files')
        start = (f'{c["n"]:>5}  {_when(c["at"]):<{wide}}  '
                 f'{_count(files, "file") if files is not None else "?":>10}  ')
        state = f'  [{c["state"]}{c.get("where", "")}]' if c['state'] else ''
        print(textwrap.fill(start + shorten(c['line'], 90) + state, 80, break_long_words=False,
                            break_on_hyphens=False, subsequent_indent=' ' * len(start)))
    if data['older']:
        print(f'       and {_count(data["older"], "older change")}. '
              f'To see them: {fha_launcher()} undo --list {len(changes) + data["older"]}')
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
    if args.list_changes is not None:
        if redo or args.number is not None:
            print('ERROR: --list stands alone. Nothing was changed.', file=sys.stderr)
            return EXIT_ERRORS
        if args.list_changes < 1:
            print('ERROR: --list must be 1 or more, for example --list 60.', file=sys.stderr)
            return EXIT_ERRORS
        result = run_list(archive_root, args.list_changes)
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
  fha undo --list 60    The last 60 of them
  fha undo 412          Take back change 412
  fha undo --redo       Make the change again that you last took back
  fha undo --redo 412   Make change 412 again

Run it twice and it goes back two steps. Every file goes back, or none does.
A file you have changed by hand since is never touched: the undo is refused,
and it says where the earlier text is, so you can copy from it. If you have
moved one of the files, it says where that is now: move it back first. If a
newer command changed one, that change has to be taken back first, and what you
wrote with it goes too: copy your words out of the file before that.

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
    p.add_argument('--list', nargs='?', type=int, const=_LISTED, metavar='N', dest='list_changes',
                   help=f'Show the last {_LISTED} changes, with their numbers, or the last N')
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
