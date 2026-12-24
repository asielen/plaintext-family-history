"""A command is killed while exiftool writes into a photo: what `fha undo` makes
of that photo (`torn_photos` in tools/undo.py).

What the owner gets: no undo ever costs him a picture. exiftool makes the new
version of a photo in a file beside it, and copies that over the photo. When
the computer goes off in the middle of that, the photo is part the old one and
part the new. `fha undo` then puts the whole one back that it had kept, and
tells him so. A scan that was copied into the library is whole itself, and goes
back to the inbox. Should the photo be whole nowhere, or hold anything that is
of neither, the undo touches nothing and says how to settle it.

Most of these have a made-up exiftool that works the same way
(`made_up_exiftool` in tests/test_undo_random.py). The last ones kill the real
one, where it is installed.
"""

import contextlib
import io
import itertools
import os
import random
import re
import shutil
import signal
import subprocess
import sys
import time
import unittest
from fractions import Fraction
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
TOOLS = HERE.parent / 'tools'
for folder in (TOOLS, HERE):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

import _lib  # noqa: E402
import test_undo_random  # noqa: E402
import undo  # noqa: E402
import undo_log  # noqa: E402
from keyword_fixture_files import EXIFTOOL, fixture_bytes  # noqa: E402
from test_undo_random import SwitchedOff, Trouble, made_up_exiftool  # noqa: E402
from test_undo_recorder import SmallArchive  # noqa: E402

WORDS = ['-at=100', '-drop=20', '-words=' + b'Thomas Hartley and Margaret, 1931'.hex()]
AT_THE_END = ['-at=250000', *WORDS[1:]]       # as in a PDF


class Photos(SmallArchive):
    PHOTO = os.urandom(300_000)

    def setUp(self) -> None:
        super().setUp()
        self.photo.write_bytes(self.PHOTO)
        self.beside = self.photo.with_name('wedding.jpg_exiftool_tmp')
        self.before = self.look()
        for patch in (mock.patch.object(undo, 'pid_is_running', return_value=False),
                      mock.patch.object(test_undo_random, 'PIECE', 65536)):
            patch.start()
            self.addCleanup(patch.stop)

    def write(self, photo: Path, words=WORDS) -> None:
        """What `_lib.write_embedded_keywords` does with exiftool."""
        with _lib.outside_write(photo), undo_log._recorder._ours():
            made_up_exiftool([*words, str(photo)])

    # Commands that write into a photo. `now()` comes before the write that the
    # test is about.
    def once(self, now) -> None:
        now()
        self.write(self.photo)

    def near_the_end(self, now) -> None:
        now()
        self.write(self.photo, AT_THE_END)

    def twice(self, now) -> None:
        self.write(self.photo, ['-at=5000', '-drop=0', f'-words={b"SOURCE: s-7k2m9q4w1e".hex()}'])
        now()
        self.write(self.photo)

    def after_a_move(self, now) -> None:
        self.photo.rename(self.photos / 'moved.jpg')
        now()
        self.write(self.photos / 'moved.jpg')

    def into_a_copy(self, now) -> None:
        """As `fha process` files a photo out of the inbox."""
        shutil.copy2(self.photo, self.photos / 'filed.jpg')
        self.photo.rename(self.photos / 'parked.jpg')
        now()
        self.write(self.photos / 'filed.jpg')

    def cut_off(self, command, moment: int, early: bool = False) -> bool:
        """The command, killed at one of the things that exiftool does. False
        when that has no more to do by then."""
        with Trouble('off', random.Random(1), 10 ** 9) as trouble, self.command('process', 'inbox'):
            trouble.early, trouble.in_the_log, trouble.in_a_photo = early, False, True
            command(lambda: setattr(trouble, 'at', trouble.moments + moment))
        return trouble.came

    def exiftool_fails(self, command, line: int = 0, after: int = 4) -> bool:
        """It copied one piece of its own file, or (`after` 3) none. With a
        `line`, the command is killed when it writes that many more in its log."""
        left = 10 ** 9

        def now() -> None:
            nonlocal left
            left = after

        def moment(do) -> None:
            nonlocal left
            left -= 1
            if left < 0:
                if line:
                    trouble.at = Fraction(trouble.moments + line, 3)
                raise OSError('the drive did not answer')
            do()
        with Trouble('off', random.Random(1), 10 ** 9) as trouble, self.command():
            trouble.in_the_log, trouble.cuts = True, False
            with mock.patch.object(Trouble, 'now', moment), contextlib.suppress(OSError):
                command(now)
            for more in ('x.md', 'y.md'):
                (self.root / 'people' / more).write_text('two', encoding='utf-8')
        return trouble.came

    def start_again(self) -> None:
        """As if nothing had been kept yet."""
        shutil.rmtree(self.root / '.cache')

    def assert_refused(self, *words: str) -> str:
        """The undo says why not, and touches nothing at all."""
        now = self.look()
        said = self.take_back()
        for word in words:
            self.assertIn(word, said)
        self.assertIn('Nothing was changed.', said)
        self.assertEqual(self.look(), now)
        return said

    def earlier_copy(self, said: str) -> Path:
        """The photo as it was before the command, that he is told of."""
        copy = self.root / said.partition('the earlier one, from before the command: ')[2].splitlines()[0]
        self.assertEqual(copy.read_bytes(), self.PHOTO)
        return copy

    def assert_undone(self, n: int = 1) -> None:
        self.assertEqual(self.take_back(n), '')
        self.assertEqual(self.look(), self.before)

    def assert_undone_and_redone(self, n: int = 1) -> None:
        now = self.look()
        self.assert_undone(n)
        self.assertEqual(self.take_back(n, redo=True), '')
        self.assertEqual(self.look(), now)
        self.assert_undone(n)

    def assert_undone_for_good(self, photo: Path) -> None:
        """The whole photo is back, as he was told, and the damaged one never
        comes again."""
        damaged = f'{self.name(photo)} was damaged when the writing into it was cut off'
        kept = f'{damaged}. fha kept it as it was before, and puts that one back.'
        self.assertEqual([said for said in undo.plan_undo(self.root).data['cut'] if 'damaged' in said],
                         [] if photo.name == 'filed.jpg' else [kept])     # (that is a copy, and goes)
        self.assert_undone()
        self.assertRegex(self.take_back(redo=True), rf'^Change 1 .+ cannot be made again: {re.escape(damaged)}\.$')
        self.assertEqual(self.look(), self.before)
        self.assertEqual(list((self.root / '.cache' / 'undo').glob('*.aside')), [])

    def assert_undone_with_a_copy(self, photo: Path) -> None:
        """exiftool had come to its end, and the log does not say so. He is not
        asked whose work that is, and it is kept for him where he hears that it is."""
        now, name = photo.read_bytes(), self.name(photo)
        place, moment = f'.cache/undo/earlier/000001/{name}', 1
        while True:                           # (the undo is cut off as well, for as long as it has enough to do)
            plan = undo.plan_undo(self.root)
            self.assertTrue(plan.ok, plan.messages)
            self.assertIn(f'fha cannot tell whether somebody has changed {name} since. So a copy of it as it is now '
                          f'goes to {place} first.', plan.data['cut'])
            with Trouble('off', random.Random(1), moment) as trouble, contextlib.suppress(SwitchedOff):
                trouble.early = trouble.in_the_log = False
                result = undo.run_undo(self.root, 1)
            if not trouble.came:
                break
            moment += 3
        self.assertGreater(moment, 1)
        self.assertTrue(result.ok, result.messages)
        self.assertIn(f'{name} as it was until now is in {place}, in case somebody had changed it.',
                      [m.text for m in result.messages])
        self.assertEqual(self.look(), self.before)
        self.assertEqual((self.root / place).read_bytes(), now)
        self.assertNotIn('cannot tell', ''.join(undo.plan_undo(self.root, redo=True).data['cut']))

    def name(self, photo: Path) -> str:
        return f'photos/{photo.relative_to(self.photos).as_posix()}'

    def whole_nowhere(self, photo: Path) -> str:
        return self.assert_refused(f'being written into {self.name(photo)}, which may be damaged.\n'
                                   f'{photo}_exiftool_tmp may be the only whole copy')

    def he_makes_it_right(self, photo: Path) -> None:
        """Nothing shows whose work the photo is, so it is left alone. He does
        as he is told: puts the earlier one in its place, or takes away one
        that the command had made. The rest is done for him."""
        said = self.assert_refused(f'\n  {self.name(photo)}  (the command was cut off while writing '
                                   'this, and it may have been changed since)')
        self.assertIn('files it touched may have been changed since.\nfha cannot tell whether somebody '
                      'changed these, and leaves them alone:\n', said)
        if photo.name == 'filed.jpg':
            self.assertIn(f'  1. Move {self.name(photo)} out of the archive', said)
            photo.unlink()
        else:
            shutil.copy2(self.earlier_copy(said), photo)
        self.assert_undone()


class TestAtEveryMoment(Photos):
    """Whenever it is killed: the photo goes back exactly, and at once, also
    when it is part the old one and part the new one, or when exiftool had
    finished it and nothing says so. He is asked only when it was written into
    a second time, and is torn: what it was in between is whole nowhere."""

    @mock.patch.object(os, 'fsync', new=lambda _fd: None)     # which takes most of the time
    def play(self, command, photo: Path, twice: bool = False) -> None:
        beside = photo.with_name(photo.name + '_exiftool_tmp')
        found = set()
        for early in (True, False):
            for moment in itertools.count(1):
                came = self.cut_off(command, moment, early)
                _photo, old, new = made_up_exiftool.last
                now = photo.read_bytes()
                what = ('untouched' if now == old else 'finished' if now == new else 'torn')
                if beside.exists() and beside.read_bytes() == new:
                    what += ', and the new one is beside it'
                with self.subTest(early=early, moment=moment, what=what):
                    found.add(what)
                    if came and what == 'finished':
                        self.assert_undone_with_a_copy(photo)
                    elif came and twice and what.startswith('torn'):
                        self.he_makes_it_right(photo)
                    elif what.startswith('torn'):
                        self.assert_undone_for_good(photo)
                    else:
                        self.assert_undone_and_redone()
                self.start_again()
                if not came:
                    break
        self.assertEqual(found, {'untouched', 'untouched, and the new one is beside it',
                                 'torn, and the new one is beside it',
                                 'finished, and the new one is beside it', 'finished'})

    def test_a_photo_that_is_written_into(self):
        self.play(self.once, self.photo)

    def test_a_document_that_is_written_into_near_the_end(self):
        """What is copied over it at first is what was there. Only its date is
        another then, and that goes back as well."""
        self.play(self.near_the_end, self.photo)

    def test_one_that_is_written_into_a_second_time(self):
        self.play(self.twice, self.photo, twice=True)

    def test_one_that_was_moved_before(self):
        self.play(self.after_a_move, self.photos / 'moved.jpg')

    def test_a_copy_that_the_command_made(self):
        self.play(self.into_a_copy, self.photos / 'filed.jpg')

    def test_a_copy_that_it_wrote_into_a_second_time(self):
        """The scan is as the first one found it, not the second."""
        def command(now):
            self.into_a_copy(lambda: None)
            now()
            self.write(self.photos / 'filed.jpg', AT_THE_END)
        self.play(command, self.photos / 'filed.jpg', twice=True)


class TestExiftoolWentOnByItself(Photos):
    """He closes the window in the middle of a pile. exiftool may live on, and
    finish the photo it was at. Nothing shows then that nobody else did that."""

    def finished(self) -> bytes:
        """fha is gone, and exiftool was done with the photo. Returns what is in that."""
        self.assertTrue(self.cut_off(self.once, 9))
        new = made_up_exiftool.last[2]
        self.assertEqual((self.photo.read_bytes(), self.beside.exists()), (new, False))
        return new

    def test_he_wrote_something_in_it_at_once(self):
        """With another program, which may even put the date back. What he wrote
        is in the copy."""
        self.finished()
        date = self.photo.stat().st_mtime_ns
        for his in (b'Thomas Hartman', b'Thomas Hartley and all of us'):
            self.photo.write_bytes(self.photo.read_bytes().replace(b'Thomas Hartley', his))
        os.utime(self.photo, ns=(date, date))
        self.assert_undone_with_a_copy(self.photo)

    def test_later_it_is_his(self):
        """Or another picture altogether. That one is left alone, as ever."""
        for seconds, his in ((130, None), (-10, None), (0, os.urandom(len(self.PHOTO))), (0, b'cropped'), (0, b'')):
            with self.subTest(seconds=seconds, his=his and his[:9]):
                new = self.finished()
                self.photo.write_bytes(new if his is None else his)
                then = undo._History(self.root).glance(1)['at'] + seconds
                os.utime(self.photo, (then, then))
                self.he_makes_it_right(self.photo)
                self.start_again()

    def test_he_has_moved_it_since(self):
        """Before exiftool had written in it: he hears where it is, and no
        second one is put in its old place."""
        for moment in (1, 2):
            with self.subTest(moment=moment):
                self.assertTrue(self.cut_off(self.once, moment))
                now = self.photos / 'wedding.jpg'
                self.photo.rename(now)
                self.assert_refused('  photos/1962/wedding.jpg  (it is photos/wedding.jpg now)\n',
                                    '\n  1. Move photos/wedding.jpg back to where it was.\n')
                now.rename(self.photo)
                self.assert_undone()
                self.start_again()

    def test_he_has_deleted_it_since(self):
        """Or moved it to where fha does not find it, or cannot know it."""
        self.finished()
        self.photo.rename(self.photos / '1962' / 'the wedding.jpg')
        plan = undo.plan_undo(self.root, 1).data
        self.assertIn('photos/1962/wedding.jpg is not there any more. The earlier one comes back, and if you moved '
                      'this one, it stays where it is now.', plan['cut'])
        self.assertEqual(plan['what'], [('Put back the earlier keywords and caption of', ['photos/1962/wedding.jpg'])])
        self.assertNotIn('does not find', undo.run_undo(self.root, 1).messages[0].text)
        (self.photos / '1962' / 'the wedding.jpg').unlink()
        self.assertEqual(self.look(), self.before)

    def test_until_he_asks_for_it_the_whole_one_stays(self):
        self.finished()
        with mock.patch.multiple(undo_log, KEEP_BYTES=150_000, KEEP_CHANGES=1, KEEP_DAYS=-1):
            for name in 'xyz':
                with self.command():
                    (self.root / 'people' / f'{name}.md').write_text(name, encoding='utf-8')
        self.assertEqual((self.root / '.cache' / 'undo' / '000001.1.aside').read_bytes(), self.PHOTO)
        self.assertEqual(self.take_back(1), '')
        self.assertEqual(self.photo.read_bytes(), self.PHOTO)

    def test_he_takes_an_older_change_back_first(self):
        """How the photo was then is written down before that, and also that
        nobody knows whose work it is."""
        with self.command():
            (self.root / 'people' / 'a.md').write_text('one', encoding='utf-8')
        self.finished()
        self.assertEqual(self.take_back(1), '')
        self.assertIn('fha cannot tell whether somebody has changed photos/1962/wedding.jpg since',
                      ''.join(undo.plan_undo(self.root, 2).data['cut']))
        self.assertEqual(self.take_back(2), '')
        self.assertEqual(self.look(), self.before)


class TestHeWentOnWithThePhoto(Photos):
    """It is half written, and he has done something with it since, or the power
    cut has. Whether that is so shows from what is in it, never from its date."""

    def setUp(self) -> None:
        super().setUp()
        self.half_way()
        _photo, self.old, self.new = made_up_exiftool.last

    def half_way(self) -> None:
        self.assertTrue(self.cut_off(self.once, 4))
        self.assertNotIn(self.photo.read_bytes(), made_up_exiftool.last[1:])
        self.assertTrue(self.beside.exists())

    def he_puts_there(self, data: bytes, date: float | None = None) -> None:
        self.photo.write_bytes(data)
        if date is not None:
            os.utime(self.photo, (date, date))

    def test_a_caption_of_his_own(self):
        """As long as the one before, by a program that puts the date back."""
        self.he_puts_there(self.photo.read_bytes().replace(b'Thomas Hartley', b'Thomas Hartman'),
                           self.photo.stat().st_mtime)
        self.he_makes_it_right(self.photo)

    def test_an_older_picture(self):
        for his in (os.urandom(len(self.new)), self.new[:100_000]):     # one is the start of this one
            with self.subTest(size=len(his)):
                self.he_puts_there(his, 1_000_000_000)
                self.he_makes_it_right(self.photo)
                self.start_again()
                self.half_way()

    def test_he_deleted_it(self):
        self.photo.unlink()
        self.assert_undone()

    def test_another_program_has_it_open(self):
        with mock.patch.object(undo, '_sha_of', side_effect=PermissionError(
                13, 'Permission denied', str(self.photo))):
            self.assert_refused(f'{self.photo} cannot be read just now (Permission denied)',
                                'close it there, then run this again')
        self.assert_undone_for_good(self.photo)

    def test_a_power_cut_left_some_of_either(self):
        """In any order: a disk writes what it is given in the order it likes."""
        rng = random.Random(1)
        for size in (len(self.old), len(self.new)):
            mixed = b''.join(rng.choice((self.old, self.new))[at:at + 4096]
                             for at in range(0, 204_800, 4096)) + self.new[204_800:size]
            with self.subTest(size=size):
                self.he_puts_there(mixed)
                self.assert_undone_for_good(self.photo)
                self.start_again()
                self.half_way()
                self.he_puts_there(mixed[:70_000] + bytes(4096) + mixed[74_096:])     # and of neither
                self.he_makes_it_right(self.photo)
                self.start_again()
                self.half_way()

    def test_the_writing_ended_at_any_byte(self):
        for one, other in ((self.new, self.old), (self.old, self.new)):
            for at in (5_001, 70_001):
                with self.subTest(at=at):
                    self.he_puts_there(one[:at] + other[at:])
                    self.assert_undone_for_good(self.photo)
                    self.start_again()
                    self.half_way()


class TestTheFileBesideIt(Photos):
    def test_one_that_was_there_before_the_command(self):
        """exiftool stops at it, and it is not the command's to delete."""
        self.beside.write_bytes(b'from another day')
        self.before = self.look()
        self.assertFalse(self.cut_off(self.once, 1))
        self.assertEqual(self.look(), self.before)
        self.assertEqual(self.numbers(), [])
        with self.command():
            self.photo.rename(self.photos / 'moved.jpg')
            self.write(self.photos / 'moved.jpg')
        self.assert_undone_and_redone()

    def test_one_that_the_command_cleared_away_first(self):
        self.beside.write_bytes(b'from another day')
        self.before = self.look()
        with self.command():
            self.beside.unlink()
            self.write(self.photo)
        self.assert_undone_and_redone()

    def test_one_that_was_there_when_the_command_was_killed(self):
        self.beside.write_bytes(b'from another day')
        self.before = self.look()
        with Trouble('off', random.Random(1), 10 ** 9) as trouble, self.command():
            trouble.early = trouble.in_the_log = False
            (self.root / 'people' / 'a.md').write_text('one', encoding='utf-8')
            with _lib.outside_write(self.photo):
                trouble.at = trouble.moments + 1
        self.assert_undone_and_redone()

    def test_one_that_came_along_in_a_folder(self):
        self.beside.write_bytes(b'from another day')
        self.before = self.look()
        with self.command():
            (self.photos / '1962').rename(self.photos / '1963')
            (self.photos / '1963' / 'wedding.jpg').write_bytes(b'cropped')
        self.assert_undone_and_redone()

    def test_one_that_a_later_command_left(self):
        """The earlier command had finished with the photo, so that one is not
        about to be settled: the later one is taken back first."""
        for later in (lambda: self.cut_off(self.once, 4), lambda: self.beside.write_bytes(b'from elsewhere')):
            with self.subTest(later=later), self.command():
                self.once(lambda: None)
            with self.subTest(later=later):
                later()
                said = self.take_back(1)
                self.assertNotIn('may be the only whole copy', said)
                if said:
                    self.assertRegex(said, r'Take that back first:\n  \S*fha undo 2 ')
                else:
                    self.assertEqual((self.photo.read_bytes(), self.beside.read_bytes()),
                                     (self.PHOTO, b'from elsewhere'))
            self.start_again()
            self.beside.unlink()
            self.photo.write_bytes(self.PHOTO)

    def test_one_from_before_that_gave_way_to_another(self):
        """fha deletes one that is the same as the photo before it has exiftool
        write (`_lib.half_written`). The one that exiftool then leaves is its own."""
        def command(now):
            self.beside.unlink()
            self.once(now)
        for died in (lambda: self.cut_off(command, 4), lambda: self.exiftool_fails(command)):
            shutil.copy2(self.photo, self.beside)
            self.before = self.look()
            with self.subTest(died=died):
                died()
                self.assert_undone_for_good(self.photo)
            self.start_again()

    def test_an_older_command_had_moved_it(self):
        """That one knows a big file by its size and date, and here the newer
        one had changed no more than the date when it was killed."""
        os.utime(self.photo, (10 ** 9, 10 ** 9))
        self.before, moved = self.look(), self.photos / 'moved.jpg'
        with self.command():
            self.photo.rename(moved)
        after = self.look()
        self.assertTrue(self.cut_off(lambda now: [now(), self.write(moved, AT_THE_END)], 4))
        self.assertEqual(moved.read_bytes(), self.PHOTO)
        self.assertRegex(self.take_back(1), r'Take that back first:\n  \S*fha undo 2 ')
        self.assertEqual(self.take_back(2), '')
        self.assertEqual(self.look(), after)
        self.assertEqual(self.take_back(1), '')
        self.assertEqual(self.look(), self.before)

    def test_he_takes_an_older_change_back_first(self):
        """That does not settle whose work the photo is now, or that it is
        damaged."""
        for his in (b'', b'his own words'):
            with self.command():
                (self.root / 'people' / 'a.md').write_text('one', encoding='utf-8')
            self.assertTrue(self.cut_off(self.once, 4))
            self.photo.write_bytes(self.photo.read_bytes() + his)
            self.assertEqual(self.take_back(1), '')
            said = self.take_back(2)
            if his:
                self.assertIn('may have been changed since', said)
                shutil.copy2(self.earlier_copy(said), self.photo)
                said = self.take_back(2)
            self.assertEqual((said, self.look()), ('', self.before))
            self.assertEqual('was damaged' in self.take_back(2, redo=True), not his)
            self.start_again()

    @mock.patch.object(os, 'fsync', new=lambda _fd: None)
    def test_exiftool_failed_and_the_command_went_on(self):
        """The drive did not answer while it copied, say. The command ended by
        itself, or was killed at a line of its log after that: he had closed
        the window, and that ends exiftool first."""
        for command, name in ((self.once, '1962/wedding.jpg'), (self.after_a_move, 'moved.jpg'),
                              (self.twice, '1962/wedding.jpg'), (self.into_a_copy, 'filed.jpg')):
            photo, came, asked = self.photos / name, 0, 0
            for line in range(12):
                with self.subTest(command=command.__name__, line=line):
                    came += self.exiftool_fails(command, line)
                    self.assertNotIn(photo.read_bytes(), made_up_exiftool.last[1:])
                    self.assertTrue(photo.with_name(f'{photo.name}_exiftool_tmp').exists())
                    if command == self.twice and not undo.plan_undo(self.root).ok:
                        asked += 1            # the log does not say yet that it is as exiftool left it
                        self.he_makes_it_right(photo)
                    else:
                        self.assert_undone_for_good(photo)
                self.start_again()
            self.assertGreaterEqual(came, 5)
            self.assertLess(asked, came)

    @mock.patch.object(os, 'fsync', new=lambda _fd: None)
    def test_exiftool_failed_before_it_had_copied_anything(self):
        """The photo is as it was, and he need not look at it."""
        for line in range(8):
            with self.subTest(line=line):
                self.exiftool_fails(self.once, line, after=2)
                self.assertTrue(self.beside.exists())
                self.assertEqual(self.photo.read_bytes(), self.PHOTO)
                self.assert_undone_and_redone()
            self.start_again()

    def test_he_goes_another_way_about_it(self):
        """What he makes of the photo is his, and he is told each time where
        the earlier one is. Or he looks at both, and puts the new one there."""
        self.exiftool_fails(self.once)
        copies = set()
        for his in (b'cropped', self.PHOTO[:200_000]):
            self.photo.write_bytes(his)
            copies.add(self.earlier_copy(self.assert_refused('Keep a copy of photos/1962/wedding.jpg outside')))
        self.assertEqual(len(copies), 1)
        shutil.copy2(copies.pop(), self.photo)
        self.assert_undone_and_redone()
        self.start_again()
        self.exiftool_fails(self.once)
        self.photo.write_bytes(self.beside.read_bytes())
        self.beside.unlink()
        self.assert_undone_and_redone()


class TestUntilThatIsSettled(Photos):
    """What is kept of a photo that may be damaged stays, however much he does in
    the meantime, however long he waits, and however big the photo is."""

    def a_lot_of_commands(self) -> None:
        """More than the history holds, each of them later than it reaches back."""
        with mock.patch.multiple(undo_log, KEEP_BYTES=150_000, KEEP_CHANGES=1, KEEP_DAYS=-1):
            for _ in range(3):
                with self.command():
                    (self.elsewhere / 'scan').write_bytes(os.urandom(100_000))
                    os.replace(self.elsewhere / 'scan', self.root / 'sources' / 'scan.pdf')

    def assert_it_stays(self) -> None:
        for _ in range(2):
            self.a_lot_of_commands()
            self.assertEqual((self.root / '.cache' / 'undo' / '000001.1.aside').read_bytes(), self.PHOTO)
        self.assertEqual(self.numbers()[0], 1)
        self.assertLess(len(self.numbers()), 5)              # those before it are gone, and those after

    def assert_the_photo_goes_back(self) -> None:
        self.assertEqual(self.take_back(1), '')
        self.assertEqual(self.look()['photos'], self.before['photos'])
        self.assertIn('was damaged', self.take_back(1, redo=True))
        self.a_lot_of_commands()              # it is settled, and it goes
        self.assertGreater(self.numbers()[0], 1)
        self.assertEqual(list((self.root / '.cache' / 'undo').glob('*.aside')), [])

    def test_when_the_command_was_killed(self):
        self.assertTrue(self.cut_off(self.once, 4))
        self.assert_it_stays()
        self.assert_the_photo_goes_back()

    def test_when_it_was_killed_and_he_has_changed_the_photo(self):
        self.assertTrue(self.cut_off(self.after_a_move, 4))
        moved = self.photos / 'moved.jpg'
        moved.write_bytes(b'cropped')
        self.assert_it_stays()
        shutil.copy2(self.earlier_copy(self.take_back(1)), moved)
        self.assertEqual(self.take_back(1), '')
        self.assertEqual(self.look()['photos'], self.before['photos'])

    def test_when_exiftool_alone_failed(self):
        """The photo is more than the history may hold. The rest of the change
        is kept all the same."""
        with mock.patch.object(undo_log, 'KEEP_BYTES', len(self.PHOTO) - 1):
            self.exiftool_fails(self.once)
        self.assert_it_stays()
        self.assert_the_photo_goes_back()
        self.assertFalse((self.root / 'people' / 'x.md').exists())

    def test_when_the_command_changed_too_much_after_that(self):
        aside, left = self.root / '.cache' / 'undo' / '000001.1.aside', [True] * 4

        def moment(do) -> None:
            if not left:
                raise OSError('the drive did not answer')
            left.pop()
            do()
        with mock.patch.object(undo_log, 'KEEP_BYTES', 1000), self.command():
            with mock.patch.object(Trouble, 'now', moment), contextlib.suppress(OSError):
                self.write(self.photo)
            (self.elsewhere / 'scan').write_bytes(os.urandom(100_000))
            os.replace(self.elsewhere / 'scan', self.root / 'sources' / 'census.md')
            (self.root / 'sources' / 'census.md').unlink()
        self.a_lot_of_commands()
        self.assertIn('it is too big', self.take_back(1))
        self.assertEqual(aside.read_bytes(), self.PHOTO)

    def test_the_drive_with_the_photos_is_not_plugged_in(self):
        self.assertTrue(self.cut_off(self.once, 4))
        self.photos.rename(self.top / 'away')
        self.a_lot_of_commands()
        (self.top / 'away').rename(self.photos)
        self.assert_the_photo_goes_back()


class TestAScanThatIsNotWhole(Photos):
    """The copy in the library is half written, and nothing shows that the scan
    it was made from is still as it was. Then the file beside the copy may be
    all there is."""

    @mock.patch.object(os, 'fsync', new=lambda _fd: None)
    def test_he_has_changed_it_since(self):
        parked, spare = self.photos / 'parked.jpg', self.elsewhere / 'spare.jpg'
        for died in (lambda: self.cut_off(self.into_a_copy, 4), lambda: self.exiftool_fails(self.into_a_copy)):
            for his in (b'cropped', b'', self.PHOTO[:200_000], bytes(len(self.PHOTO)), None):
                with self.subTest(his=his and his[:9]):
                    died()
                    shutil.move(parked, spare)
                    if his is not None:
                        parked.write_bytes(his)
                        shutil.copystat(spare, parked)       # (its date does not say it)
                    self.whole_nowhere(self.photos / 'filed.jpg')
                    shutil.move(spare, parked)
                    self.assert_undone_for_good(self.photos / 'filed.jpg')
                self.start_again()

    def test_he_has_changed_the_copy_since(self):
        """The scan is whole, and what he has made of the copy is his."""
        filed = self.photos / 'filed.jpg'
        for died in (lambda: self.cut_off(self.into_a_copy, 4), lambda: self.exiftool_fails(self.into_a_copy)):
            for his in (b'cropped', os.urandom(len(self.PHOTO))):
                with self.subTest(size=len(his)):
                    died()
                    filed.write_bytes(his)
                    self.assert_refused('changed since', '\n  photos/filed.jpg')
                    self.assertEqual(filed.read_bytes(), his)
                    filed.unlink()
                    self.assert_undone()
                self.start_again()

    def test_another_copy_does_not_stand_for_it(self):
        """The photo is written into where it lies. A copy of it that the
        command had made first does not mean that this one can go back."""
        def command(now):
            shutil.copy2(self.photo, self.photos / 'copy.jpg')
            self.once(now)
        self.assertTrue(self.cut_off(command, 4))
        aside, away = next((self.root / '.cache' / 'undo').glob('*.aside')), self.elsewhere / 'aside'
        shutil.move(aside, away)
        self.whole_nowhere(self.photo)
        shutil.move(away, aside)
        self.assert_undone_for_good(self.photo)

    def test_the_command_had_changed_it_first(self):
        """What counts is the scan as exiftool found it."""
        def command(now):
            self.photo.write_bytes(self.PHOTO[::-1])
            self.into_a_copy(now)
        self.assertTrue(self.cut_off(command, 4))
        self.assert_undone_for_good(self.photos / 'filed.jpg')

    def test_a_file_from_another_day_beside_the_copy(self):
        filed, beside = self.photos / 'filed.jpg', self.photos / 'filed.jpg_exiftool_tmp'
        beside.write_bytes(b'from another day')
        self.before = self.look()
        with self.command():
            self.into_a_copy(lambda: None)
        self.assert_undone()
        self.start_again()

        def command(now):
            beside.unlink()                   # for another to come in its place
            self.into_a_copy(now)
        self.assertTrue(self.cut_off(command, 4))
        self.assert_undone_for_good(filed)


class TestWhatIsKeptOfIt(Photos):
    def test_nothing_whole_once_exiftool_is_done(self):
        for command in (self.once, self.twice, self.after_a_move, self.into_a_copy):
            with self.subTest(command=command.__name__):
                with self.command():
                    command(lambda: None)
                    kept = self.root / '.cache' / 'undo'
                    self.assertEqual(sorted(p.name for p in kept.iterdir()), ['000001.change', '000001.open'])
                self.assertLess(self.kept_bytes(), 10_000)
                self.assert_undone_and_redone()
                self.start_again()

    def test_there_is_no_earlier_copy_to_point_him_to(self):
        for command, name, did in ((self.once, '1962/wedding.jpg', 'wrote words into it'),
                                   (self.after_a_move, 'moved.jpg',
                                    'moved it from photos/1962/wedding.jpg and wrote words into it')):
            with self.command():
                command(lambda: None)
            (self.photos / name).write_bytes(b'cropped')
            with self.subTest(command=command.__name__):
                self.assert_refused(f'  photos/{name}\n    no earlier copy of it is kept, because that '
                                    f'command only {did}\n')
            self.start_again()
            (self.photos / name).unlink()
            self.photo.write_bytes(self.PHOTO)

    def test_the_whole_one_goes_last(self):
        """Only when the disk holds the new photo, and the log what differs."""
        order, unlink, sync = [], os.unlink, undo_log._Log.sync

        def note(path) -> None:
            order.append(Path(path).suffix)
            unlink(path)

        def note_sync(log) -> None:
            order.append(log.path.read_bytes().splitlines()[-1][:7].decode())
            sync(log)

        for command in (self.once, self.twice):
            with self.subTest(command=command.__name__):
                with (mock.patch.object(undo_log, '_to_the_disk', lambda _path: order.append('photo')),
                      mock.patch.object(undo_log._Log, 'sync', note_sync),
                      mock.patch.object(os, 'unlink', note), self.command()):
                    command(order.clear)
                    self.assertEqual(order[-3:], ['photo', '{"left"', '.aside'])
                self.start_again()

    def test_a_copy_of_a_scan_is_not_written_out_again(self):
        """That scan is the whole one, and it may have 80 MB."""
        with self.command():
            shutil.copy2(self.photo, self.photos / 'filed.jpg')
            self.photo.rename(self.photos / 'parked.jpg')
            with _lib.outside_write(self.photos / 'filed.jpg'):
                self.assertLess(self.kept_bytes(), 5000)

    @unittest.skipUnless(os.name == 'nt', 'only Windows keeps these with a file')
    def test_what_it_has_besides_its_bytes(self):
        """It goes back into the file that is there, which keeps the day it was
        made, who may read it, and what another program has tied to it."""
        note = Path(f'{self.photo}:note')
        note.write_text('from the attic', encoding='utf-8')
        subprocess.run(['icacls', str(self.photo), '/grant', '*S-1-1-0:(R)'], check=True, capture_output=True)

        def besides() -> tuple:
            who = subprocess.run(['icacls', str(self.photo)], check=True, capture_output=True).stdout
            return self.photo.stat().st_birthtime_ns, who, note.exists() and note.read_text(encoding='utf-8')
        before, self.before = besides(), self.look()
        with self.command():
            self.once(lambda: None)
        self.assertEqual(besides(), before)
        now = self.look()
        for redo, wanted in ((False, self.before), (True, now)):
            self.assertEqual((self.take_back(1, redo=redo), self.look(), besides()), ('', wanted, before))

    def test_what_differs_is_never_put_into_another_picture(self):
        """Should everything before that be fooled: the photo that comes out
        is compared with the one there was before it takes its place."""
        with self.command():
            self.once(lambda: None)
        for his in (os.urandom(300_013), b'small', self.PHOTO):
            self.photo.write_bytes(his)
            with (self.subTest(size=len(his)), mock.patch.object(undo, '_same', return_value=True),
                  mock.patch.object(undo_log, '_same', return_value=True)):
                said = undo.run_undo(self.root, 1).messages[0].text
                self.assertIn('Nothing has been taken back', said)
                self.assertEqual(self.photo.read_bytes(), his)


# Has exiftool stop, once it has copied so many pieces back over the photo,
# until it is told to go on. exiftool reads this file from the folder that
# EXIFTOOL_HOME names, and this takes the place of Perl's own `read`.
STOPS_THERE = r"""
BEGIN {
    my $pieces = 0;
    *CORE::GLOBAL::read = sub (*\$$;$) {
        my ($from, $into, $size, $at) = @_;
        no strict 'refs';
        my $copying = !ref($from) && $from =~ /NEW_FILE$/;
        $from = 'main::' . $from unless ref $from or $from =~ /::/;
        if ($copying and $pieces++ == $ENV{FHA_TEST_PIECES}) {
            open my $here, '>', "$ENV{EXIFTOOL_HOME}/stopped";
            close $here;
            for (1 .. 600) {
                last if -e "$ENV{EXIFTOOL_HOME}/go on";
                select(undef, undef, undef, 0.1);
            }
        }
        return CORE::read($from, $$into, $size, $at || 0);
    };
}
1;
"""


@unittest.skipUnless(EXIFTOOL, 'exiftool is not installed')
class TestTheRealExiftool(SmallArchive):
    """A command that writes two names into a photo, and is killed while
    exiftool copies the new version back over it."""

    SCRIPT = """
import subprocess, sys
sys.path.insert(0, sys.argv[1])
import _lib, undo_log
root, photo, tell = sys.argv[2:]

class Popen(subprocess.Popen):
    def __init__(self, *args, **more):
        super().__init__(*args, **more)
        with open(tell, 'w') as fh:
            fh.write(str(self.pid))

subprocess.Popen = Popen
with undo_log.recording(['process', 'inbox'], archive_root=root):
    _lib.write_embedded_keywords(photo, add=['Thomas Hartley', 'Zażółć'], command='fha process',
                                 backup=_lib.OriginalBackup(root, {}))
"""

    def setUp(self) -> None:
        super().setUp()
        picture = fixture_bytes('.jpg')       # a small one, and half a megabyte of comments in it
        comments = b''.join(b'\xff\xfe\xff\xff' + os.urandom(65533) for _ in range(9))
        self.old = picture[:20] + comments + picture[20:]
        self.photo.write_bytes(self.old)
        self.beside = self.photo.with_name('wedding.jpg_exiftool_tmp')
        self.before = self.look()
        self.tell = self.top / 'tell'
        self.tell.mkdir()
        (self.tell / '.ExifTool_config').write_text(STOPS_THERE, encoding='utf-8')

    def wait(self, ready) -> None:
        for _ in range(600):
            if ready():
                return
            time.sleep(0.1)
        self.fail('that did not happen within a minute')

    def killed_after(self, pieces: int, exiftool_too: bool = True) -> None:
        """The command, killed when so many pieces were copied back. (On its
        own first: should exiftool go a moment before it, it still tidies up.)"""
        exiftool = self.tell / 'exiftool'
        process = subprocess.Popen(
            [sys.executable, '-c', self.SCRIPT, str(TOOLS), str(self.root), str(self.photo), str(exiftool)],
            env={**os.environ, 'EXIFTOOL_HOME': str(self.tell), 'FHA_TEST_PIECES': str(pieces)},
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=os.name != 'nt')
        with process:
            self.wait(lambda: (self.tell / 'stopped').exists() or process.poll() is not None)
            if not (self.tell / 'stopped').exists():
                self.skipTest('this exiftool copies in another way')
            if exiftool_too and os.name != 'nt':
                os.killpg(process.pid, signal.SIGKILL)
            process.kill()
            if exiftool_too and os.name == 'nt':      # exiftool.exe starts another program
                subprocess.run(['taskkill', '/T', '/F', '/PID', exiftool.read_text()], check=True,
                               capture_output=True)
        if not exiftool_too:
            (self.tell / 'go on').touch()
            self.wait(lambda: not self.beside.exists())
        self.wait(self.can_be_read)

    def can_be_read(self) -> bool:
        with contextlib.suppress(PermissionError):
            return bool(self.photo.read_bytes())
        return False

    def test_before_the_first_piece(self):
        self.killed_after(0)
        self.assertEqual(self.photo.read_bytes(), self.old)
        self.assertGreater(self.beside.stat().st_size, len(self.old))
        self.assertEqual(self.take_back(), '')
        self.assertEqual(self.look(), self.before)

    def test_after_five_of_ten(self):
        self.killed_after(5)
        new = self.beside.read_bytes()
        self.assertEqual(self.photo.read_bytes(), new[:5 * 65536] + self.old[5 * 65536:])
        self.assertEqual(self.take_back(), '')
        self.assertEqual(self.look(), self.before)
        self.assertIn('photos/1962/wedding.jpg was damaged', self.take_back(redo=True))
        self.assertEqual(self.look(), self.before)

    def test_exiftool_went_on_to_its_end_without_the_command(self):
        self.killed_after(5, exiftool_too=False)
        new = self.photo.read_bytes()
        self.assertGreater(len(new), len(self.old))
        self.assertEqual(self.take_back(), '')
        self.assertEqual(self.look(), self.before)
        self.assertEqual((self.root / '.cache/undo/earlier/000001/photos/1962/wedding.jpg').read_bytes(), new)


class TestWhatHeReads(Photos):
    def test_before_he_says_yes(self):
        self.cut_off(self.once, 4)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            undo._standalone_main(['--dry-run', '--root', str(self.root)])
        self.assertRegex(out.getvalue(), r"""^Change 1, today at \d\d:\d\d:
  .*
  fha process inbox
  That command was cut off before it finished\. This takes back what it did do\.
  photos/1962/wedding\.jpg was damaged when the writing into it was cut off\. fha kept it as it was \
before, and puts that one back\.

To take it back, this will:
  Put back the earlier keywords and caption of:
    photos/1962/wedding\.jpg
  Delete, because this command made them:
    photos/1962/wedding\.jpg_exiftool_tmp
""".replace('\\\n', ''))

    def cut_off_and_whole_nowhere(self) -> str:
        self.cut_off(self.once, 4)
        (self.root / '.cache' / 'undo' / '000001.1.aside').unlink()
        return self.take_back()

    def test_a_photo_that_is_whole_nowhere(self):
        said = self.cut_off_and_whole_nowhere()
        self.assertRegex(said, r'^Change 1 \(`fha process inbox`, today at \d\d:\d\d\) cannot be taken back yet\.')
        self.assertEqual(said.partition(' yet. ')[2], f"""\
It stopped while words were being written into photos/1962/wedding.jpg, which may be damaged.
{self.photo}_exiftool_tmp may be the only whole copy, so do not delete it. Copy it out of the archive, \
to your desktop for instance, rename that copy to wedding.jpg, and look at it and at {self.photo} side \
by side. Both may open, so look at the lower part of the picture: grey, smeared or missing means that \
one is damaged. If wedding.jpg is damaged or gone, put the good copy in its place. Then move \
wedding.jpg_exiftool_tmp out of the archive too and run this again.
Nothing was changed.""")

    def test_a_document_that_is_whole_nowhere(self):
        self.photo = self.photo.rename(self.photo.with_name('letter.pdf'))
        said = self.cut_off_and_whole_nowhere()
        self.assertIn('Both may open, so look at the last pages: grey, smeared or missing', said)
        self.assertNotIn('picture', said)
