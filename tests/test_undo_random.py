"""Random commands on a small archive, taken back and made again.

tests/test_undo_commands.py shows that every command there is can be undone.
This shows it for whatever a command may do to files tomorrow. Each round makes
a small archive and lets one to three made-up commands write, rename, swap,
copy and delete files and folders in it. Then all of them are taken back, put
back again, and taken back once more. Every time the whole tree must be exactly
as it was then: bytes, dates and read-only marks.

The rounds are played with trouble on the way as well, at a random moment: a
file that cannot be written, Ctrl+C, and the computer switched off, while an
undo is at work, while that is being put right, or while the command itself is
running. An undo then says nothing was done, and nothing is, or it says to run
it again, and that finishes it. When the end of the log of a command is lost
with the power, every file that is not as it was is named, and he makes those
right himself.

Some of the commands do what they do in parts (`_lib.one_part`). One of those
that is switched off leaves two changes: the parts that were finished, and what
it had begun after them. So does one that says a part failed and is not put
back.

What he changes himself in between is in tests/test_undo.py and, for an undo
that was cut off, in tests/test_undo_recorder.py (`TestAnUndoThatWasCutOff`).

The suite plays a few rounds of each. To play more:

    py -3.14 tests/test_undo_random.py off 0 2000
"""

from __future__ import annotations

import contextlib
import errno
import os
import random
import re
import shutil
import stat
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import _lib  # noqa: E402
import undo  # noqa: E402
import undo_log  # noqa: E402

FILE_NAMES = ('a.md', 'b.md', 'c.jpg', 'D.md', 'd.md', 'é.md', 'n0.md', 'n1.md', 'n2.md', 'n3.md')
FOLDER_NAMES = ('w', 'x', 'y', 'z')


def photograph(root: Path) -> dict:
    """Every folder and file: {name: (bytes, whether it can be written, its date)}."""
    out = {}
    for here, folders, files in os.walk(root):
        if '.cache' in folders:
            folders.remove('.cache')
        inside = os.path.relpath(here, root).replace(os.sep, '/')
        out[f'{inside}/'] = 'folder'
        for name in files:
            path = Path(here, name)
            st = path.stat()
            out[f'{inside}/{name}'] = (path.read_bytes(), bool(st.st_mode & stat.S_IWUSR),
                                       st.st_mtime_ns)
    return out


PIECE = 16384


def made_up_exiftool(args: list[str], folder: str | Path = '.', moment=None) -> None:
    """`exiftool -at=500 -drop=3 -words=6162 wedding.jpg`, but made up.

    Like the real one it makes the new version in a file beside the photo,
    copies that over the photo a piece at a time, and deletes it. `moment`
    does each of these things, or has the computer go off there."""
    moment = moment or Trouble.now
    *said, name = args
    said = dict(word[1:].split('=') for word in said)
    photo, beside = Path(folder, name), Path(folder, name + '_exiftool_tmp')
    if beside.exists():
        return                                # the real one stops there too
    old, at = photo.read_bytes(), int(said['at'])
    new = old[:at] + bytes.fromhex(said['words']) + old[at + int(said['drop']):]
    made_up_exiftool.last = photo, old, new
    moment(lambda: beside.write_bytes(new[:len(new) // 2]))
    moment(lambda: beside.write_bytes(new))
    with open(photo, 'r+b', buffering=0) as fh:
        for n in range(0, len(new), PIECE):
            moment(lambda n=n: fh.write(new[n:n + PIECE]))
        moment(lambda: fh.truncate(len(new)))
    moment(beside.unlink)


made_up_exiftool.last = None


def settle_the_photo(root: Path) -> str:
    """The computer went off. If that was while exiftool was at a photo, the
    undo puts the whole earlier one back by itself, also when the one there is
    part the old one and part the new, or when exiftool had just finished and
    nothing says so. It asks him only when the photo as exiftool found it is
    whole nowhere. Then he does what he is told; returns what that was."""
    photo, old, new = made_up_exiftool.last or (root / 'none', b'', b'')
    beside, did = photo.with_name(photo.name + '_exiftool_tmp'), []
    is_whole = any(path.read_bytes() == old for path in [
        *(root / '.cache').rglob('*.aside'), *(p for p in root.rglob('*') if '.cache' not in p.parts)]
        if path.is_file())
    now = photo.read_bytes() if photo.exists() else old
    by_itself = now == old or (now == new) + beside.exists() + is_whole > 1
    for _ in range(3):
        now, plan = photograph(root), undo.plan_undo(root)
        said = plan.messages[0].text if plan.messages else ''
        # (Its name is perhaps spelled as it was before the command.)
        name = undo_log._fold(photo.relative_to(root).as_posix())
        if plan.ok or not re.search(f'(\n  |written into ){re.escape(name)}', undo_log._fold(said)):
            return ' and '.join(did)
        if by_itself and not did or photograph(root) != now:
            raise AssertionError(f'{photo.name} can go back by itself, and the undo says: {said}')
        if 'may be the only whole copy' in said:
            did.append('puts the new one in its place')
            photo.write_bytes(beside.read_bytes())
            beside.unlink()
        elif earlier := re.search('the earlier one, from before the command: (.+)', said):
            did.append('puts the earlier one back')
            shutil.copy2(root / earlier[1], photo)
        else:
            did.append('moves it away')
            photo.unlink()
    raise AssertionError(f'he {", ".join(did)}, and still the undo says: {said}')


class SwitchedOff(BaseException):
    """The computer went off. Nothing that comes after this happens."""


class Trouble:
    """Something goes wrong at a random moment while a `with` block runs.

    A moment is a file operation Python announces, before or after the undo
    history has noted it, or, for `off`, a line of the log that is only half
    written, or a piece of a photo exiftool is at. `error` fails that
    operation, once or from then on; `ctrl-c` interrupts there; after `off`
    nothing else happens at all, but that a file which was being written may
    have some of its new text, and what the disk had not been told to hold may
    be gone from the log."""

    now = staticmethod(lambda do: do())       # `moment` of the one there is now

    def __init__(self, kind: str, rng: random.Random, at: int | None = None) -> None:
        self.kind, self.rng = kind, rng
        self.at = at or rng.randrange(1, rng.choice((5, 12, 30, 60)))
        self.early = rng.random() < .5
        self.in_the_log = kind == 'off' and rng.random() < .4
        self.in_a_photo = kind == 'off' and at is None and rng.random() < .3
        if self.in_a_photo:
            self.at = rng.randrange(1, 12)
        self.left = rng.choice((1, 1, 1, 3, 10 ** 6)) if kind == 'error' else 1
        self.came = self.off = False
        self.moments = 0
        self.last: tuple = ('', ())           # what was announced before this
        self.logs: dict = {}                  # each log written to: how much the disk holds for sure
        self.cuts = True                      # whether the rest of it may be gone
        self.lost: set[int] = set()           # the changes that this has happened to

    def moment(self, do, of_exiftool: bool = False) -> None:
        """One file operation: `do` it, or have the trouble strike."""
        if self.off:
            raise SwitchedOff
        self.moments += of_exiftool or not self.in_a_photo
        if self.in_the_log or self.moments < self.at or not self.left:
            return do()
        self.left -= 1
        self.came = True
        if not self.early:
            do()
        self.off = self.kind == 'off'
        raise {'off': SwitchedOff(), 'ctrl-c': KeyboardInterrupt(),
               'error': OSError(errno.EIO, 'the drive did not answer')}[self.kind]

    def half_written(self, event: str, args: tuple) -> None:
        """It went off when this had been noted, and it had begun to do it."""
        if event == 'shutil.copyfile':
            source, path = map(Path, args)
            data = source.read_bytes()
        elif event == 'open' and args[2] & (os.O_TRUNC | os.O_APPEND):
            path = Path(args[0])
            data = (path.read_bytes() if args[2] & os.O_APPEND else b'') + self.rng.randbytes(500)
        else:
            return
        if path.exists() or self.rng.random() < .8:
            path.write_bytes(data[:self.rng.randrange(len(data) + 1)])

    def __enter__(self) -> 'Trouble':
        real = {name: getattr(undo_log._Recorder, name) for name in (
            'see', 'close', 'finish', '_go_on', '_not_put_back')}
        write, close, sync = undo_log._Log._write, undo_log._Log.close, undo_log._Log.sync
        patiently, put_right = undo_log._patiently, undo._put_right

        def see(recorder, event, args):
            if threading.get_ident() in recorder._inside or args and isinstance(args[0], int):
                return                        # (a file that is open already)
            was_off, last, self.last = self.off, self.last, (event, args)
            what = last if event == 'open' and last[0] == 'shutil.copyfile' and (
                str(last[1][1]) == args[0]) else self.last  # (the copy, opening the file it makes)
            try:
                self.moment(lambda: real['see'](recorder, event, args))
            except SwitchedOff:
                if not (was_off or self.early or self.in_the_log):
                    with recorder._ours():
                        self.half_written(*what)
                raise

        def unless_off(do):
            def done(*args):
                if self.off:
                    raise SwitchedOff
                return do(*args)
            return done

        def write_some(log, data):
            self.logs.setdefault(log, log.size)
            if self.in_the_log and not self.off:
                self.moments += 1
                if self.moments == self.at * 3:
                    self.came = self.off = True
                    write(log, data[:self.rng.randrange(len(data) + 1)])
            unless_off(write)(log, data)

        def sync_all(log):
            unless_off(sync)(log)
            self.logs[log] = os.fstat(log.fd).st_size

        def outside_a_recording(func, *paths):
            if undo_log._recorder is None and self.kind == 'off':
                self.moment(lambda: patiently(func, *paths))
                if not self.early or not self.came:
                    return
            patiently(func, *paths)

        self.patches = [
            mock.patch.object(undo_log._Recorder, 'see', see),
            mock.patch.object(undo_log._Recorder, 'close', unless_off(real['close'])),
            mock.patch.object(undo_log._Recorder, 'finish', unless_off(real['finish'])),
            mock.patch.object(undo_log._Recorder, '_go_on', unless_off(real['_go_on'])),
            mock.patch.object(undo_log._Recorder, '_not_put_back', unless_off(real['_not_put_back'])),
            mock.patch.object(undo_log._Log, '_write', write_some),
            mock.patch.object(undo_log._Log, 'close', unless_off(close)),
            mock.patch.object(undo_log._Log, 'sync', sync_all),
            *(mock.patch.object(tool, '_patiently', outside_a_recording) for tool in (undo_log, undo)),
            mock.patch.object(undo, '_put_right', unless_off(put_right)),
            mock.patch.object(Trouble, 'now', lambda do: self.moment(do, True)),
        ]
        for patch in self.patches:
            patch.start()
        return self

    def __exit__(self, _kind, error, _trace) -> bool:
        for patch in self.patches:
            patch.stop()
        for log, held in self.logs.items():
            if self.off and log.fd >= 0:
                size = os.fstat(log.fd).st_size
                if self.cuts and self.rng.random() < .5:
                    # (A log that was given up began again, shorter.)
                    left = self.rng.randrange(min(held, size), size + 1)
                    os.ftruncate(log.fd, left)
                    self.lost |= {log.number} if left < size and log.path.suffix == '.change' else set()
                os.close(log.fd)
                log.fd = -1
        return isinstance(error, SwitchedOff)


class MadeUpCommand:
    """A command that does a few things to files, taken from a hat."""

    def __init__(self, root: Path, rng: random.Random) -> None:
        self.root, self.rng = root, rng
        self.did: list[str] = []
        self.began = [(p, p.read_bytes()) for p in self.everything()
                      if p.is_file() and p.name != 'fha.yaml']
        self.kinds = [name for name in sorted(dir(self)) if name.startswith('do_')]
        self.kinds += ['do_have_exiftool_write'] * 3 + ['do_put_back']

    def one_thing(self) -> None:
        kind = self.rng.choice(self.kinds)
        with contextlib.suppress(PermissionError, StopIteration):
            getattr(self, kind)()

    def more_than_folders(self, before: dict) -> None:
        """A folder that came or went is no change by itself, so nothing would
        be kept of it. When there was nothing else, something is written as well."""
        def files(state: dict) -> dict:
            return {name: what[:2] for name, what in state.items() if what != 'folder'}
        now = photograph(self.root)
        if files(now) == files(before) and now.keys() != before.keys():
            path = self.unlocked(self.root / 'more.md')
            self.say('append to', path)
            with open(path, 'ab') as fh:
                fh.write(b'more\n')

    # -- Picking --------------------------------------------------------------

    def say(self, what: str, *paths: Path) -> None:
        self.did.append(' '.join([what, *(p.relative_to(self.root).as_posix() for p in paths)]))

    def everything(self) -> list[Path]:
        return sorted(p for p in self.root.rglob('*') if '.cache' not in p.parts)

    def a_file(self) -> Path:
        files = [p for p in self.everything() if p.is_file() and p.name != 'fha.yaml']
        return self.rng.choice(files) if files else next(iter(()))

    def a_folder(self) -> Path:
        folders = [p for p in self.everything() if p.is_dir()]
        return self.rng.choice(folders) if folders else next(iter(()))

    def a_new_file(self) -> Path:
        path = self.a_folder() / self.rng.choice(FILE_NAMES)
        return path if not path.exists() else next(iter(()))

    def a_new_folder(self, beside: Path) -> Path:
        path = beside / self.rng.choice(FOLDER_NAMES)
        return path if not path.exists() else next(iter(()))

    def some_bytes(self) -> bytes:
        kind = self.rng.random()
        if kind < .1:
            return b''
        if kind < .2:
            return self.rng.randbytes(self.rng.choice((10, 70_000, 200_000)))
        return f'text {self.rng.randrange(10 ** 6)}\n'.encode() * self.rng.choice((1, 3, 50))

    def unlocked(self, path: Path) -> Path:
        if path.exists() and not path.stat().st_mode & stat.S_IWUSR:
            self.say('unlock', path)
            path.chmod(0o666)
        return path

    # -- What a command may do -------------------------------------------------

    def do_write(self) -> None:
        path = self.unlocked(self.a_file())
        self.say('write', path)
        path.write_bytes(self.some_bytes())

    def do_write_the_same(self) -> None:
        path = self.unlocked(self.a_file())
        self.say('write the same in', path)
        path.write_bytes(path.read_bytes())

    def do_write_and_replace(self) -> None:
        path = self.unlocked(self.a_folder() / self.rng.choice(FILE_NAMES))
        if path.is_dir():
            return
        self.say('write and replace', path)
        spare = path.with_name(path.name + '.tmp')
        spare.write_bytes(self.some_bytes())
        os.replace(spare, path)

    def do_append(self) -> None:
        path = self.unlocked(self.a_file())
        self.say('append to', path)
        with open(path, 'ab') as fh:
            fh.write(self.some_bytes())

    def do_make(self) -> None:
        path = self.a_new_file()
        self.say('make', path)
        path.write_bytes(self.some_bytes())

    def do_delete(self) -> None:
        path = self.unlocked(self.a_file())
        self.say('delete', path)
        path.unlink()

    def do_delete_and_make(self) -> None:
        path = self.unlocked(self.a_file())
        self.say('delete and make', path)
        path.unlink()
        path.write_bytes(self.some_bytes())

    def do_use_a_spare(self) -> None:
        path = self.a_new_file()
        self.say('make and delete', path)
        path.write_bytes(b'x')
        path.unlink()

    def do_rename(self) -> None:
        path, to = self.a_file(), self.a_new_file()
        self.say('rename', path, to)
        path.rename(to)

    def do_rename_over(self) -> None:
        path, to = self.a_file(), self.unlocked(self.a_file())
        self.say('rename over', path, to)
        os.replace(path, to)

    def do_put_back(self) -> None:
        """A file goes back to where it was when the command began. That folder
        may be another one by now."""
        home, data = self.rng.choice(self.began or [(self.root, b'')])
        now = [p for p in self.everything() if p.is_file() and p.read_bytes() == data]
        if now and home.parent.is_dir() and not home.exists():
            self.say('put back', now[0], home)
            now[0].rename(home)

    def do_swap(self) -> None:
        self.swap(self.a_file(), self.a_file())

    def do_swap_folders(self) -> None:
        self.swap(self.a_folder(), self.a_folder())

    def swap(self, path: Path, other: Path) -> None:
        if path.is_relative_to(other) or other.is_relative_to(path):
            return
        self.say('swap folders' if path.is_dir() else 'swap', path, other)
        spare = path.with_name(path.name + '.swap')
        path.rename(spare)
        other.rename(path)
        spare.rename(other)

    def do_change_the_case(self) -> None:
        path = self.a_file()
        self.say('change the case of', path)
        os.replace(path, path.with_name(path.name.swapcase()))

    def do_change_the_case_of_a_folder(self) -> None:
        path = self.a_folder()
        self.say('change the case of the folder', path)
        path.rename(path.with_name(path.name.swapcase()))

    def do_rename_a_folder(self) -> None:
        path = self.a_folder()
        to = self.a_new_folder(path.parent)
        self.say('rename the folder', path, to)
        path.rename(to)

    def do_move_a_folder(self) -> None:
        path = self.a_folder()
        to = self.a_new_folder(self.a_folder())
        if not to.is_relative_to(path):
            self.say('move the folder', path, to)
            path.rename(to)

    def do_copy(self) -> None:
        path, to = self.a_file(), self.a_new_file()
        self.say('copy', path, to)
        shutil.copy2(path, to)

    def do_move_between_drives(self) -> None:
        path, to = self.a_file(), self.a_new_file()
        self.say('copy and delete', path, to)
        shutil.copy2(path, to)
        self.unlocked(path).unlink()

    def do_make_a_folder(self) -> None:
        path = self.a_new_folder(self.a_folder())
        self.say('make the folder', path)
        path.mkdir()

    def do_remove_a_folder(self) -> None:
        path = self.a_folder()
        if not any(path.iterdir()):
            self.say('remove the folder', path)
            path.rmdir()

    def do_delete_a_folder(self) -> None:
        if self.rng.random() < .6:
            return
        path = self.a_folder()
        for inside in path.rglob('*'):
            if inside.is_file():
                self.unlocked(inside)
        self.say('delete the folder', path)
        shutil.rmtree(path)

    def do_set_the_date(self) -> None:
        path = self.unlocked(self.a_file())
        self.say('set the date of', path)
        os.utime(path, (self.rng.randrange(10 ** 9), self.rng.randrange(10 ** 9)))

    def do_set_the_mode(self) -> None:
        path = self.a_file()
        self.say('set the mode of', path)
        path.chmod(self.rng.choice((0o444, 0o666)))

    def do_have_exiftool_write(self) -> None:
        """What another program writes is not announced; `_lib.outside_write` says it."""
        path = self.unlocked(max(self.a_file(), self.a_file(), self.a_file(),
                                 key=lambda p: p.stat().st_size))
        if path.name.endswith('_exiftool_tmp'):
            return                            # its own file, left there by a command that was killed
        self.say('have exiftool write', path)
        args = [f'-at={self.rng.randrange(path.stat().st_size + 1)}', f'-drop={self.rng.randrange(50)}',
                f'-words={self.rng.randbytes(self.rng.randrange(400)).hex()}']
        with _lib.outside_write(path), undo_log._recorder._ours():
            made_up_exiftool([*args, str(path)])


class Round:
    """One small archive, a few random commands, and the undoing of them."""

    def __init__(self, seed: int, trouble: str, folder: Path) -> None:
        self.rng, self.trouble = random.Random(f'{trouble} {seed}'), trouble
        self.root = folder / f'archive {seed}'
        self.story = [f'round {seed}, trouble {trouble}']
        self.over = False                     # putting it back again would not give the same now
        self.settled = False                  # an undo that was cut off has been put right
        self.lost: set[int] = set()           # the changes with a log that has lost its end

    def play(self) -> None:
        for sub in ('people', 'sources/census', 'notes'):
            (self.root / sub).mkdir(parents=True)
        (self.root / 'fha.yaml').write_text('archive_name: Hartley\n', encoding='utf-8')
        for n, name in enumerate(('people/a.md', 'people/b.md', 'sources/census/c.jpg',
                                  'sources/n1.md', 'notes/é.md')):
            path = self.root / name
            path.write_bytes(self.rng.randbytes(100_000) if name.endswith('.jpg')
                             else f'file {n}\n'.encode() * 20)
            os.utime(path, ns=(10 ** 18, 10 ** 18 + n * 10 ** 9 + 7 * 10 ** 8))
        # A small limit on what an undo keeps for --redo, now and then.
        limit = self.rng.choice((undo._UNDO_KEEPS_BYTES,) * 4 + (0, 100))
        with (mock.patch.object(undo, '_UNDO_KEEPS_BYTES', limit),
              mock.patch.object(undo, 'pid_is_running', lambda _pid: self.trouble != 'off'),
              mock.patch.object(os, 'fsync', lambda _fd: None)):      # which takes most of the time
            self.run_commands()
            for redo in (False, True, False):
                for n in range(len(self.numbers))[::1 if redo else -1]:
                    before, after = self.states[n], self.states[n + 1]
                    self.carry(self.numbers[n], redo, *((before, after) if redo
                                                       else (after, before)))
                if self.over:
                    break
        self.clear()

    def clear(self) -> None:
        for here, _folders, files in os.walk(self.root):
            for name in files:
                os.chmod(os.path.join(here, name), 0o666)
        shutil.rmtree(self.root)

    def run_commands(self) -> None:
        self.numbers, self.states = [], [photograph(self.root)]
        for n in range(self.rng.choice((1, 1, 2, 3))):
            self.story.append(f'command {n + 1}')
            command = MadeUpCommand(self.root, self.rng)
            if 'and there the computer was switched off' in ' '.join(self.story):
                # The last thing a killed command wrote is known by its date
                # only, so that counts as changed when it has another one since.
                command.kinds.remove('do_set_the_date')
                command.kinds.remove('do_write_the_same')
            trouble = contextlib.nullcontext()
            if self.trouble == 'off' and self.rng.random() < .5:
                trouble = Trouble('off', self.rng)
            things, in_parts = self.rng.choice((1, 2, 3, 5, 9)), self.rng.random() < .4
            finished, failed = {0: self.states[-1]}, False      # how everything was after so many parts
            made_up_exiftool.last = None
            with trouble, undo_log.recording(['test', str(n)], archive_root=self.root,
                                         quiet=True) as recorder:
                time.sleep(.02)               # the clock that files are dated by is a little behind
                while things > 0:
                    now, things = self.rng.choice((1, 1, 2, 4)), things - 1
                    if not in_parts:
                        command.one_thing()
                        if not things:
                            command.more_than_folders(finished[0])
                        continue
                    with _lib.one_part('a part', 9) as not_put_back:
                        for _ in range(now):
                            command.one_thing()
                        command.more_than_folders(finished[recorder._done])
                        failed = failed or self.rng.random() < .1 and not_put_back()
                    if not failed:
                        finished[recorder._done] = photograph(self.root)
                    command.did.append(f'({recorder._done} parts are finished)'
                                       if not failed else '(this one has failed)')
            self.story += [f'    {what}' for what in command.did]
            if getattr(trouble, 'came', False):
                self.story.append('    and there the computer was switched off')
                if way := settle_the_photo(self.root):
                    self.story.append(f'    while exiftool was at a photo: he {way}')
            elif recorder.notice:
                self.fail(recorder.notice)
            now, history = photograph(self.root), undo._History(self.root)
            kept = [k for k in history.numbers if k not in self.numbers and history.glance(k)]
            self.lost |= getattr(trouble, 'lost', set())
            if kept:
                if part := history.glance(kept[-1]).get('part'):
                    self.story.append(f'    ({part["parts"]} parts are a change by themselves)')
                    if len(kept) > 1:
                        self.states.append(finished[part['parts']])
                    else:                     # those had changed nothing
                        self.compare(self.states[-1], finished[part['parts']], 'the parts', dates=False)
                        self.states[-1] = finished[part['parts']]
                self.numbers += kept
                self.states.append(now)
            else:
                if getattr(trouble, 'lost', ()):
                    # No more than a new file or folder had been made by then, or a mark set.
                    for name in sorted(now.keys() - self.states[-1].keys(), reverse=True):
                        (self.root / name).rmdir() if now[name] == 'folder' else (self.root / name).unlink()
                    self.he_sets_the_marks(self.states[-1])
                    now = photograph(self.root)
                self.compare(self.states[-1], now, 'nothing was kept', dates=False)
                self.states[-1] = now

    def carry(self, n: int, redo: bool, before: dict, after: dict) -> None:
        """Take change `n` back or put it back again, through all the trouble."""
        what, before = f'{"redo" if redo else "undo"} {n}', dict(before)
        looks, stays = not redo and n in self.lost, []
        if looks:
            self.he_makes_way(n, after)
        for left in (3, 2, 1, 0):
            if left < 3:
                history = undo._History(self.root)
                if history.undone(n) != redo and not history.cut_off(n):
                    self.compare(after, photograph(self.root), f'{what}, which was done', before, stays=stays)
                    return                    # it went off after the last file
                self.settled = self.settled or bool(history.cut_off(n))
            plan = undo.plan_undo(self.root, n, redo=redo)
            if redo and not plan.ok and re.search('too big to keep|was damaged when', plan.messages[0].text):
                self.story.append(f'{what} is not possible any more')
                # So that the rounds can go on, make it the state it would be.
                self.numbers, self.states = self.numbers[:self.numbers.index(n)], self.states
                raise _NoRedo
            if not plan.ok:
                self.fail(f'{what} is refused: {plan.messages[0].text}')
            if not (plan.data['what'] or plan.data['staying'] or plan.data['nothing_left']
                    or plan.data['state'].startswith('partly')):
                self.fail(f'{what}: he is not shown what will happen')
            stays += plan.data['staying']
            trouble, result = contextlib.nullcontext(), None
            if left and self.trouble != 'none':
                trouble = Trouble(self.trouble, self.rng)
            with trouble:
                result = undo.run_undo(self.root, n, redo=redo)
            if result is None:
                self.story.append(f'{what} was switched off at moment {trouble.moments}')
                if self.rng.random() < .25 and undo._History(self.root).cut_off(n):
                    # He changes his mind.
                    result = undo.run_undo(self.root, n, redo=not redo)
                    if not result.ok and 'cut off has been finished' in result.messages[0].text:
                        self.compare(after, photograph(self.root), f'{what}, past the point of return', before,
                                     stays=result.messages[0].text.splitlines())
                        return
                    if not result.ok:
                        self.fail(f'the other way about: {result.messages[0].text}')
                    if undo._History(self.root).undone(n) != redo:
                        self.fail('the other way about is not where it says it is')
                    self.compare(before, photograph(self.root), f'{what}, then the other way', after)
            elif result.ok:
                if looks:
                    self.he_makes_right('\n'.join(m.text for m in result.messages), after)
                    self.he_sets_the_marks(after)
                self.compare(after, photograph(self.root), what, before,
                             stays=[m.text for m in result.messages if ' stays' in m.text])
                return
            else:
                said = result.messages[0].text
                self.story.append(f'{what}: {said}')
                if 'Nothing' in said:
                    self.compare(before, photograph(self.root), f'{what} after "{said}"', after,
                                 stays=said.splitlines())
                elif not re.search('Some of the files|could not be put right|what was moved aside', said):
                    self.fail(f'{what}: {said}')
        self.fail(f'{what} does not get done')

    def he_makes_way(self, n: int, want: dict) -> None:
        """The end of a log is lost. If that said something more of a file that
        it speaks of before, the undo is refused, and he does as he is told."""
        for _ in range(9):
            plan = undo.plan_undo(self.root, n)
            if plan.ok:
                return
            self.story.append(f'undo {n}: {plan.messages[0].text}')
            self.he_makes_right(plan.messages[0].text, want)

    def he_makes_right(self, said: str, want: dict) -> None:
        """What he is told to look at, he makes as it was. Nothing but that:
        the rest has to be right by itself."""
        self.over = self.settled = True
        state = {undo_log._fold(name.removeprefix('./')): (name, it) for name, it in want.items()}
        for name in re.findall(r'^  (\S.*?)(?:  \(.*\))?$', said, re.M):
            path, (_name, it) = self.root / name, state.get(undo_log._fold(name), (name, None))
            if path.is_file():
                path.chmod(0o666)
                path.unlink()
            if isinstance(it, tuple):
                path = self.root / _name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(it[0])
                os.utime(path, ns=(it[2], it[2]))
                path.chmod(0o666 if it[1] else 0o444)

    def he_sets_the_marks(self, want: dict) -> None:
        """The end of a log is lost, and nothing else shows when a read-only
        mark was set."""
        for name, it in want.items():
            if isinstance(it, tuple) and (path := self.root / name).is_file() and path.read_bytes() == it[0]:
                path.chmod(0o666 if it[1] else 0o444)

    def compare(self, want: dict, have: dict, what: str, other: dict | None = None, *,
                dates: bool = True, stays=()) -> None:
        """`other` is the state on the other side of the change. A file that
        is the same in both may have either date (the command only touched
        it), and keeps the one it has from here on. `stays` is what was said
        about folders that could not be deleted, and files that are the only
        copy: he does that now."""
        there = {k.lower(): v for k, v in (other or {}).items()}
        for name in re.findall('^(.+) stays, because it is the only copy', '\n'.join(stays), re.M):
            if len(have.pop(f'./{name}' if '/' not in name else name)[0]) <= undo._UNDO_KEEPS_BYTES:
                self.fail(f'{what}: {name} could have been kept')
            (self.root / name).chmod(0o666)
            (self.root / name).unlink()
            self.over = True
        said = {line.partition('/ stays, ')[0].lower() for line in stays if '/ stays, ' in line}
        for name in sorted(have.keys() - want.keys(), key=len, reverse=True):
            # What is left of an undo that was put right may be taken for his.
            if have[name] == 'folder' and not any((self.root / name).iterdir()) and (
                    self.settled or name.removeprefix('./').rstrip('/').lower() in said):
                (self.root / name).rmdir()
                del have[name]
                self.over = True
        wrong = []
        for name in sorted(want.keys() | have.keys()):
            a, b = want.get(name), have.get(name)
            if a == b:
                continue
            if isinstance(a, tuple) and isinstance(b, tuple) and a[:2] == b[:2] and (
                    not dates or (there.get(name.lower()) or ())[:2] == a[:2]
                    or (self.trouble != 'none' and abs(a[2] - b[2]) < 2 * 10 ** 9)):
                want[name] = b
                continue
            a, b = (f'{len(it[0])} bytes {it[0][:20]!r} {it[1:]}' if isinstance(it, tuple) else it
                    for it in (a, b))
            wrong.append(f'{name}: it should be {a}, and it is {b}')
        if wrong:
            self.fail(f'{what}: the archive is not as it was\n  ' + '\n  '.join(wrong[:8]))

    def fail(self, why: str) -> None:
        raise AssertionError('\n'.join([*self.story, why]))


class _NoRedo(Exception):
    """This change cannot be made again, as it said it could not."""


def play(seed: int, trouble: str, folder: Path) -> None:
    this = Round(seed, trouble, folder)
    try:
        this.play()
    except _NoRedo:
        this.clear()


class TestRandomCommands(unittest.TestCase):
    ROUNDS = 12

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory(prefix='fha-undo-test-')
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def rounds(self, trouble: str) -> None:
        for seed in range(self.ROUNDS):
            play(seed, trouble, self.folder)

    def test_undo_and_redo_are_exact(self) -> None:
        self.rounds('none')

    def test_an_undo_that_fails_part_way_puts_itself_back(self) -> None:
        self.rounds('error')

    def test_an_undo_stopped_with_ctrl_c_puts_itself_back(self) -> None:
        self.rounds('ctrl-c')

    def test_the_computer_switched_off_at_any_moment(self) -> None:
        self.rounds('off')


def _main(trouble: str, first: str, last: str, most_failures: str = '3') -> None:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    failures, began = 0, time.time()
    with tempfile.TemporaryDirectory(prefix='fha-undo-test-', ignore_cleanup_errors=True) as folder:
        for seed in range(int(first), int(last)):
            try:
                play(seed, trouble, Path(folder))
            except AssertionError as e:
                failures += 1
                print(e, '\n', flush=True)
                if failures >= int(most_failures):
                    break
    print(f'{seed - int(first) + 1} rounds, {failures} failed, {time.time() - began:.0f} s')


if __name__ == '__main__':
    if len(sys.argv) > 2 and not sys.argv[1].startswith('-'):
        _main(*sys.argv[1:])
    else:
        unittest.main()
