#!/usr/bin/env python3
"""
turns.py - one fha command at a time changes an archive (TOOLING §1).

Two commands that changed the same person at the same moment used to lose one
of the two edits, while both said it was saved: each had read the record before
the other wrote it. With a few assistants at work in one archive that happens
sooner or later. So a command that writes has the archive to itself from its
first look at the records until it ends. The next one says in a line who it
waits for, and starts by itself when that one is done. That can take minutes,
so it says once a minute that it still waits, and how to stop the other one
should that hang.

WHO NEVER WAITS. A command that only reads, a preview, `fha index` and a site
build (`writes` tells them apart). Those that read or rebuild the whole archive
have a lock of their own among themselves, `_lib.heavy_run_lock`.

A LONG COMMAND LETS OTHERS IN, or a note would wait ten minutes for a filing of
300 scans (`_lib.let_others_in`, `have_turn_back`, `between_two_parts`): while
it only looks, asks, waits for a long run or updates the index, and every few
seconds between two of the things it does. It looks at each thing again just
before it does it, so it never writes over what somebody did meanwhile. What
`fha undo` makes of a file that two commands changed by turns is in undo_log.py
(`_Item.shared`).

A QUESTION otherwise keeps the turn: what he says yes to must still be true
when he answers. So the command that waits says what the other one is asking.
Nobody may be there to answer, so when the question has been open for a minute
it stops, and says so.

A BUTTON in the workbench waits no longer than a minute for anybody, or it
would seem to hang. Meanwhile the page says who it waits for (`tell`). It has a
lock of its own to take along with the turn, and never holds one of the two
while it waits for the other (`along_with`).

THE LOCK is a byte of `.cache/writing.lock` that the computer itself keeps
locked for the process that holds it. It is let go the moment that process
ends, however it ends, so there is never one left behind to judge.

fha.py takes a turn for each command and serve.py for each action in the
workbench. A command inside another is part of the outer one's turn. (One that
it starts as a program of its own is not: that would wait for it for ever.)

CODE MAP
--------
  verb_in / archive_in / writes  - what a typed command is, and where it works
  my_turn                        - the `with` block a front door opens
  _Turn                          - the lock itself
"""

from __future__ import annotations

import builtins
import contextlib
import datetime
import json
import math
import os
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import _lib  # noqa: E402
from _lib import configure_utf8_stdout, find_archive_root, shell_quote  # noqa: E402

configure_utf8_stdout()

A_MINUTE = 60
_LOOK_AGAIN_SECONDS = 0.1
_A_FEW_SECONDS = 5                            # how long the others wait for a long command, or little more
_LOCKED_BYTE = 1 << 30                        # far past the text in the file, which others read


# ── What a typed command is ───────────────────────────────────────────────────

# The commands that only read, or only make what can be made again, each with
# the words that have it write into the archive after all. A command that is
# not here writes, as far as this knows: waiting for nothing costs a moment,
# and the other mistake could cost an edit. tests/test_undo_commands.py holds
# every command there is to this list.
_REPAIRS = ('--fix', '--mint', '--spawn', '--format-w')
_READS: dict[str, tuple[str, ...]] = {
    **dict.fromkeys(('backup', 'brief', 'calendar', 'claim list', 'compare', 'cooccur', 'date', 'doctor',
                     'find', 'id', 'index', 'media', 'metrics', 'packet', 'relate', 'report', 'repositories',
                     'search', 'wikitree', 'xref', 'views ahnentafel', 'views ahnentafel-index',
                     'views descendants', 'views family-sheet', 'views register', 'views tree',
                     'places lint', 'working-copy status'), ()),
    'helper': (),                             # it works ahead for the others, and changes no record
    'install': (),                            # makes a new archive, where nobody is at work yet
    'lint': _REPAIRS,
    'check': _REPAIRS,
    'convert-mining': ('--apply',),
    'gedcom': ('--apply',),                   # `fha gedcom import`
    'normalize-links': ('--write',),
    'person split': (),                       # the plan only; --apply is refused
    'photoindex': ('tag-person', 'untag-person', 'publish', 'set-summary'),
    'places candidates': ('--register',),
    'places link': ('--apply',),
    'reorganize': ('--apply',),
    'set-aside': ('--apply', '--resume-undo'),
    'site': ('set', 'unset', 'look', 'home', 'hide', 'unhide'),
    'views brackets': ('--fix', '--realign'),
    'index.rebuild': (),                      # in the workbench
    'site.publish': (),
}
# With one of these a command only shows something. `fha capture --host` is the
# browser's own way in: it answers questions while he looks at a page, and adds
# new files to the inbox, never touching one that is there.
_SHOWS = ('--list', '--show', '--help', '-h', '--host')
# Commands that take a turn themselves when they are about to write: one runs
# all day, the other asks first, and then looks again before it does anything.
_OWN_TURNS = ('serve', 'undo')


def verb_in(words: list[str]) -> str:
    """The command's own word, past any `--root PATH` typed before it."""
    return (words_in(words) or [''])[0]


def words_in(words: list[str]) -> list[str]:
    """The words that are not options, nor the path after `--root`."""
    out, skip = [], False
    for word in words:
        if skip or word.startswith('-'):
            skip = word in ('--root', '--spec-root')
        else:
            out.append(word)
    return out


def archive_in(words: list[str]) -> Path | None:
    """The archive a typed command works on: its `--root` (which argparse also
    takes cut short), else the one it was run in."""
    found = None
    for given in typed_after('--root', words):
        if given and (Path(given) / 'fha.yaml').is_file():
            found = Path(given).resolve()
    return found or find_archive_root()


def typed_after(option: str, words: list[str]) -> list[str]:
    """What was typed after an option, each time that it is there."""
    out = []
    for i, word in enumerate(words):
        name, equals, value = word.partition('=')
        if len(name) > 2 and option.startswith(name):
            out.append(value if equals else words[i + 1] if i + 1 < len(words) else '')
    return out


def writes(words: list[str]) -> bool:
    """Whether a typed command may write into the archive."""
    if any(word in _SHOWS or word.startswith('--dry') for word in words):
        return False
    plain = words_in(words)
    these = _READS.get(' '.join(plain[:2]), _READS.get(' '.join(plain[:1])))
    if these is None:
        return bool(plain)
    options = [word.partition('=')[0] for word in words if word.startswith('--') and len(word) > 3]
    return any(this in plain[1:] or any(this.startswith(o) or o.startswith(this) for o in options)
               for this in these)                 # (argparse takes `--app` for `--apply`)


# ── Whose turn it is ──────────────────────────────────────────────────────────

class _Turn:
    """The lock of one archive, held by this command or not. This one waits
    `at_most` so many seconds for another that is at work, and `tell`s him so."""

    def __init__(self, archive_root: Path, command: str, at_most: float = math.inf, *,
                 along_with=None, tell=None) -> None:
        self.path = archive_root / '.cache' / 'writing.lock'
        self.at_most, self.along_with = at_most, along_with
        self.tell = tell or (lambda line: print(line, file=sys.stderr, flush=True))
        self.here = False                     # it is this one's turn now
        self.since: float | None = None       # when the others last had time to have theirs
        self.left = 0.0                       # and when it let them in, the last time
        self.count = 0                        # how many turns it has had
        self.fd = -1
        self.info = {'command': shorten(command, 300), 'pid': os.getpid(), 'asks': None,
                     'started': datetime.datetime.now().isoformat(timespec='seconds')}
        self.other: dict | None = None        # the same about the command that holds it
        self._made_folder = False
        self._no_file_since: float | None = None

    def take(self) -> bool:
        """Take the lock if nobody has it. Where there can be none (a drive
        that knows no locks, a folder nobody may write in) nobody waits."""
        try:
            if not self.path.parent.exists():
                self.path.parent.mkdir()
                self._made_folder = True
            fd = os.open(self.path, os.O_RDWR | os.O_CREAT | getattr(os, 'O_BINARY', 0), 0o600)
        except (FileExistsError, FileNotFoundError, PermissionError):
            # Another command makes or removes it right now, unless it stays so.
            self._no_file_since = self._no_file_since or time.monotonic()
            return time.monotonic() - self._no_file_since > 3
        except OSError:
            return True
        self._no_file_since = None
        try:
            self._lock(fd)
            if os.name != 'nt' and not os.path.samestat(os.fstat(fd), os.stat(self.path)):
                raise FileNotFoundError
            self.fd = fd
        except (BlockingIOError, PermissionError):
            self.other = self._read(fd)
            return False
        except FileNotFoundError:             # the one before has just removed this file
            return False
        except OSError:
            return True
        finally:                              # (after a Ctrl+C as well, or nobody could have it any more)
            if self.fd != fd:
                os.close(fd)
        self.note()
        return True

    @staticmethod
    def _lock(fd: int, take: bool = True) -> None:
        if os.name == 'nt':
            import msvcrt
            os.lseek(fd, _LOCKED_BYTE, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK if take else msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB if take else fcntl.LOCK_UN)

    @staticmethod
    def _read(fd: int) -> dict:
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            info = json.loads(os.read(fd, 10_000))
            return info if isinstance(info, dict) else {}
        except (OSError, ValueError):         # it is being written
            return {}

    def note(self, **more) -> None:
        """Say in the file who has the lock, for the command that waits."""
        self.info.update(more)
        if self.fd >= 0:
            with contextlib.suppress(OSError):
                os.ftruncate(self.fd, 0)
                os.lseek(self.fd, 0, os.SEEK_SET)
                os.write(self.fd, json.dumps(self.info).encode('ascii'))

    def let_go(self) -> None:
        """Let go of the lock, whatever comes in the middle of that, and leave
        no file behind. While somebody waits Windows will not delete it; the
        last one to have a turn does."""
        fd, self.fd = self.fd, -1
        if fd >= 0:
            try:
                if os.name != 'nt':           # first, or it could be the next one's
                    with contextlib.suppress(OSError):
                        os.unlink(self.path)
            finally:
                try:
                    with contextlib.suppress(OSError):
                        self._lock(fd, take=False)
                finally:
                    os.close(fd)
            if os.name == 'nt':               # there an open file cannot be deleted
                with contextlib.suppress(OSError):
                    os.unlink(self.path)
        if self._made_folder:
            self._made_folder = False
            with contextlib.suppress(OSError):
                self.path.parent.rmdir()      # only when nothing else is in it

    def let_others_in(self) -> bool:
        """`_lib.let_others_in`."""
        if not self.here:
            return False
        if _lib.others_watcher is not None:   # before anybody can change what this one has written
            _lib.others_watcher()
        self.here, self.left = False, time.monotonic()
        self.let_go()
        return True

    def have_it_back(self) -> str | None:
        """`_lib.have_turn_back`."""
        return None if self.here else self.wait()

    def between_two_parts(self, stopping) -> str | None:
        """`_lib.between_two_parts`."""
        if time.monotonic() - self.since >= _A_FEW_SECONDS:
            self.let_others_in()
            time.sleep(2 * _LOOK_AGAIN_SECONDS)     # whoever waits looks more often than that
        return None if self.here else self.wait(stopping)

    def wait(self, stopping=None) -> str | None:
        """Wait until it is this command's turn. Returns None when it is, or
        what to tell him when it will not be. `stopping` comes with a command
        that has done a part of its work (`_lib.between_two_parts`)."""
        again, part_done = self.since is not None, stopping is not None
        at_most = math.inf if again and not self.at_most else self.at_most     # (`--no-wait` is for the start)
        nothing, then = ('', '') if part_done else ('Nothing was changed. ', ' Then try again.')
        began, minutes, told = time.monotonic(), 0, None
        try:
            while not (self.take() if again else self._take_both()):
                waited, other = time.monotonic() - began, self.other or {}
                asks = other.get('asks') is not None
                if part_done and stopping():
                    return 'It was stopped.'
                if asks and at_most and time.time() - other.get('asked', 0) >= A_MINUTE:
                    return (f'{nothing}A{self._busy()} Nobody has answered for over a minute. Answer it in '
                            f'its window, or close that window.{then}')
                if waited >= at_most:
                    return (f'{nothing}{"After a minute a" if at_most else "A"}{self._busy()} '
                            'Try again when that is done.')
                if self.other is not None and (told is None or asks and not told) and (
                        waited >= _A_FEW_SECONDS or not part_done):       # (a short one that was let in)
                    told = asks
                    self.tell(f'A{self._busy()}' + (
                        f' This one {"goes on" if again else "starts"} by itself when that is done. '
                        'Press Ctrl+C to stop waiting.' if at_most == math.inf else ''))
                elif waited // A_MINUTE > minutes:
                    minutes = int(waited // A_MINUTE)
                    self.tell(f'Still waiting after {minutes} minute{"s" if minutes > 1 else ""}. '
                              f'A{self._busy()}{self._if_it_hangs()}')
                time.sleep(_LOOK_AGAIN_SECONDS)
        except KeyboardInterrupt:
            if again:
                raise                         # the command says itself what it has done so far
            return _lib.HEAVY_RUN_STOPPED_TEXT
        self.here, now = True, time.monotonic()
        self.count += 1
        if not again or now - self.left >= 2 * _LOOK_AGAIN_SECONDS:
            self.since = now                  # (a shorter while they do not even notice)
        return None

    def _take_both(self) -> bool:
        """The lock, and the one that goes `along_with` it, or neither. While
        it waits for that one it does not hold the turn, and the other way
        round, or everybody would wait along with it."""
        if self.along_with is None:
            return self.take()
        self.along_with.acquire()
        taken = False
        try:
            taken = self.take()
            return taken
        finally:
            if not taken:
                self.along_with.release()

    def _busy(self) -> str:
        """What the other command is at, which one it is and since when: a
        sentence, but for its first letter."""
        other = self.other or {}
        command, asks = other.get('command'), other.get('asks')
        return ('nother fha command is ' + ('still working in this archive' if asks is None else
                                            f'waiting for an answer to "{shorten(asks, 90)}"' if asks else
                                            'waiting for an answer')
                + (f': {_lib._heavy_run_holder_text({**other, "command": shorten(command, 90)})}.'
                   if command else '.'))

    def _if_it_hangs(self) -> str:
        """How he can end the other command."""
        pid = (self.other or {}).get('pid')
        stop = 'taskkill /F /T /PID' if os.name == 'nt' else 'kill'
        return f' If it hangs, press Ctrl+C in its window, or run `{stop} {pid}`.' if pid else ''


def shorten(text: str, length: int) -> str:
    text = ' '.join(str(text).split())
    return text if len(text) <= length else text[:length - 1].rstrip() + '…'


_mine = threading.local()                     # `.turns`: the ones this thread has, each under its archive


@contextlib.contextmanager
def my_turn(words, *, archive_root: str | Path | None = None, command: str = '',
            at_most: float = math.inf, along_with=None, tell=None):
    """Have the archive for one writing command, for a `with` block. `words` is
    the command as typed, without `fha`; `command` is what to call it for
    whoever waits, when that is not what was typed. It waits `at_most` so many
    seconds while another command works. `along_with` is a lock of the program's
    own to have for the block as well, and `tell` takes the lines that say who
    it waits for, in place of the terminal.

    Yields None when it may go ahead, or what to tell him when it is not to
    have its turn: then it must do nothing (and has neither lock). A command
    that only reads goes ahead at once."""
    words = [str(w) for w in words]
    root = None
    if writes(words) and (archive_root is not None or verb_in(words) not in _OWN_TURNS):
        root = Path(archive_root) if archive_root else archive_in(words)      # none: the command says so
    key = os.path.normcase(os.path.abspath(root)) if root else None
    mine = _mine.__dict__.setdefault('turns', {})
    if key is None or key in mine:            # (inside another command, which has the turn)
        with along_with or contextlib.nullcontext():
            yield None
        return
    turn = _Turn(root, command or ' '.join(['fha', *(shell_quote(w) for w in words)]),
                 0 if '--no-wait' in words else at_most, along_with=along_with, tell=tell)
    refused = turn.wait()
    if refused:
        turn.let_go()
        yield refused
        return
    mine[key] = turn
    before, _lib._this_turn.now = getattr(_lib._this_turn, 'now', None), turn
    ask, builtins.input = builtins.input, _noting_questions(turn, builtins.input)
    try:
        yield None
    finally:
        builtins.input = ask
        _lib._this_turn.now = before
        del mine[key]
        try:
            turn.let_go()
        finally:
            if along_with is not None:
                along_with.release()


def _noting_questions(turn: _Turn, ask):
    """`input`, saying in the lock what is asked, and since when, until there is an answer."""
    def ask_and_note(*prompt):
        turn.note(asks=shorten(str(prompt[0]).strip().rpartition('\n')[2], 300) if prompt else '',
                  asked=time.time())
        try:
            return ask(*prompt)
        finally:
            turn.note(asks=None)
    return ask_and_note
