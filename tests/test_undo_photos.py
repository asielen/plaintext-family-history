"""A command is killed while exiftool writes into a photo: what `fha undo` makes
of that photo (`torn_photos` in tools/undo.py).

What the owner gets: no undo ever costs him a picture. exiftool makes the new
version of a photo in a file beside it, and copies that over the photo. When
the computer goes off in the middle of that, the file beside it may be the only
whole copy. `fha undo` then touches nothing, names both files, and says how to
settle it. In every other case the photo goes back exactly as it was. So does a
scan that was copied into the library, when the copy is the one that is half
written: the scan itself is whole, and the log can tell.

Most of these have a made-up exiftool that works the same way
(`made_up_exiftool` in tests/test_undo_random.py). The last ones kill the real
one, where it is installed.
"""

import contextlib
import itertools
import os
import random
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
from keyword_fixture_files import EXIFTOOL, fixture_bytes  # noqa: E402
from test_undo_random import Trouble, made_up_exiftool  # noqa: E402
from test_undo_recorder import SmallArchive  # noqa: E402

EXIFTOOL_ITSELF = undo._exiftool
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
                      mock.patch.object(undo, '_exiftool', made_up_exiftool),
                      mock.patch.object(test_undo_random, 'PIECE', 65536)):
            patch.start()
            self.addCleanup(patch.stop)

    def write(self, photo: Path, words=WORDS) -> None:
        """What `_lib.write_embedded_keywords` does with exiftool."""
        with _lib.outside_write(photo, words), undo._recorder._ours():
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
            trouble.in_the_log = True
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
        """The whole earlier photo that he is told of."""
        copy = self.root / said.partition(': .cache/')[2].splitlines()[0].join(('.cache/', ''))
        self.assertEqual(copy.read_bytes(), made_up_exiftool.last[1])
        return copy

    def assert_undone_and_redone(self, n: int = 1) -> None:
        now = self.look()
        self.assertEqual(self.take_back(n), '')
        self.assertEqual(self.look(), self.before)
        self.assertEqual(self.take_back(n, redo=True), '')
        self.assertEqual(self.look(), now)
        self.assertEqual(self.take_back(n), '')
        self.assertEqual(self.look(), self.before)


    def names(self, photo: Path, beside: Path) -> str:
        return self.assert_refused(
            'may be the only whole copy', *(f'\n  photos/{path.relative_to(self.photos).as_posix()}\n'
                                            for path in (photo, beside)))

    # The ways he may settle a photo that is part the old one and part the new.
    def he_keeps_the_new_one(self, photo: Path, beside: Path) -> None:
        self.names(photo, beside)
        photo.write_bytes(beside.read_bytes())
        beside.unlink()

    def he_puts_the_earlier_one_back(self, photo: Path, beside: Path) -> None:
        said = self.names(photo, beside)
        shutil.copy2(self.earlier_copy(said), photo)
        beside.unlink()

    def he_takes_the_file_beside_it_away(self, photo: Path, beside: Path) -> None:
        self.names(photo, beside)
        beside.unlink()

    WAYS = he_keeps_the_new_one, he_puts_the_earlier_one_back, he_takes_the_file_beside_it_away

    def he_has_nothing_to_settle(self, photo: Path, beside: Path) -> None:
        """It is a copy of a scan that is whole."""
        self.assertEqual((self.photos / 'parked.jpg').read_bytes(), self.PHOTO)
        self.assertTrue(beside.exists())


class TestAtEveryMoment(Photos):
    """Whenever it is killed: the photo goes back exactly, at once, or, when it
    is part the old one and part the new one, after he has settled it."""

    @mock.patch.object(os, 'fsync', new=lambda _fd: None)     # which takes most of the time
    def play(self, command, photo: Path, ways=Photos.WAYS) -> None:
        beside = photo.with_name(photo.name + '_exiftool_tmp')
        found = set()
        settling = itertools.cycle(ways)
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
                    if what.startswith('torn'):
                        next(settling)(self, photo, beside)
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
        self.play(self.twice, self.photo)

    def test_one_that_was_moved_before(self):
        self.play(self.after_a_move, self.photos / 'moved.jpg')

    def test_a_copy_that_the_command_made(self):
        self.play(self.into_a_copy, self.photos / 'filed.jpg', [Photos.he_has_nothing_to_settle])

    def test_a_copy_that_it_wrote_into_a_second_time(self):
        """The scan is as the first one found it, not the second."""
        def command(now):
            self.into_a_copy(lambda: None)
            now()
            self.write(self.photos / 'filed.jpg', AT_THE_END)
        self.play(command, self.photos / 'filed.jpg', [Photos.he_has_nothing_to_settle])


class TestHeWentOnWithThePhoto(Photos):
    """exiftool had finished when the command was killed, and has left nothing
    beside the photo. Whether somebody has changed it since shows from what is
    in it, never from its date."""

    def setUp(self) -> None:
        super().setUp()
        self.assertTrue(self.cut_off(self.once, 9))
        self.assertFalse(self.beside.exists())
        _photo, self.old, self.new = made_up_exiftool.last
        self.assertEqual(self.photo.read_bytes(), self.new)

    def he_puts_there(self, data: bytes, date: float | None = None) -> None:
        self.photo.write_bytes(data)
        if date is not None:
            os.utime(self.photo, (date, date))

    def assert_left_alone(self) -> None:
        his = self.photo.read_bytes()
        said = self.assert_refused('photos/1962/wedding.jpg  (the command was cut off while writing '
                                   'this, and it may have been changed since)')
        self.assertEqual(self.photo.read_bytes(), his)
        self.earlier_copy(said)

    def test_nothing(self):
        self.assert_undone_and_redone()

    def test_a_caption_of_his_own(self):
        """As long as the one before, by a program that puts the date back."""
        self.he_puts_there(self.new.replace(b'Thomas Hartley', b'Thomas Hartman'),
                           self.photo.stat().st_mtime)
        self.assert_left_alone()

    def test_an_older_picture(self):
        for his in (os.urandom(len(self.new)), self.new[:100_000]):     # one is the start of this one
            with self.subTest(size=len(his)):
                self.he_puts_there(his, 1_000_000_000)
                self.assert_left_alone()

    def test_he_deleted_it(self):
        self.photo.unlink()
        self.assertEqual(self.take_back(), '')
        self.assertEqual(self.look(), self.before)

    def test_exiftool_is_not_there_any_more(self):
        """Then nothing says whose work the photo is, so it is left alone. He
        can put the earlier one there himself, and the rest is done for him."""
        with mock.patch.object(subprocess, 'run', side_effect=FileNotFoundError), mock.patch.object(
                undo, '_exiftool', EXIFTOOL_ITSELF):
            self.assert_left_alone()
            shutil.copy2(self.earlier_copy(self.take_back()), self.photo)
            self.assertEqual(self.take_back(), '')
        self.assertEqual(self.look(), self.before)

    def test_another_program_has_it_open(self):
        with mock.patch.object(undo, '_sha_of', side_effect=PermissionError(
                13, 'Permission denied', str(self.photo))):
            self.assert_refused(f'{self.photo} cannot be read just now (Permission denied)',
                                'close it there, then run this again')
        self.assert_undone_and_redone()

    def test_what_an_undo_left_that_was_cut_off_while_it_asked_exiftool(self):
        for name in ('000001.again.jpg', '000001.again.jpg_exiftool_tmp'):
            (self.root / '.cache' / 'undo' / name).write_bytes(b'half')
        self.assert_undone_and_redone()

    def test_the_photo_that_was_kept_is_damaged(self):
        """A power cut can do that too. It never goes over a good one."""
        aside = self.root / '.cache' / 'undo' / '000001.1.aside'
        self.assertEqual(aside.read_bytes(), self.old)
        for data in (b'', self.old[:70_000], bytes(len(self.old))):
            with self.subTest(size=len(data)):
                aside.write_bytes(data)
                said = self.assert_refused('  photos/1962/wedding.jpg')
                self.assertNotIn('.cache/', said)
        aside.unlink()
        self.assert_refused('  photos/1962/wedding.jpg')

    def test_a_power_cut_left_some_of_either(self):
        """In any order: a disk writes what it is given in the order it likes."""
        rng = random.Random(1)
        for size in (len(self.old), len(self.new)):
            mixed = b''.join(rng.choice((self.old, self.new))[at:at + 4096]
                             for at in range(0, 204_800, 4096)) + self.new[204_800:size]
            with self.subTest(size=size):
                self.he_puts_there(mixed)
                self.assert_undone_and_redone()
                self.start_again()
                self.assertTrue(self.cut_off(self.once, 9))
                self.he_puts_there(mixed[:70_000] + bytes(4096) + mixed[74_096:])     # and of neither
                self.assert_left_alone()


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
            with _lib.outside_write(self.photo, WORDS):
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
                self.he_puts_the_earlier_one_back(self.photo, self.beside)
                self.assertEqual(self.take_back(), '')
                self.assertEqual(self.look(), self.before)
            self.start_again()

    def test_the_photo_is_gone(self):
        self.assertTrue(self.cut_off(self.once, 4))
        self.photo.unlink()
        self.assert_refused('may be the only whole copy', 'wedding.jpg_exiftool_tmp')
        shutil.copy2(self.beside, self.elsewhere / 'wedding.jpg')
        self.beside.unlink()
        self.assertEqual(self.take_back(), '')
        self.assertEqual(self.look()['photos'], self.before['photos'])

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
        """That does not settle which of the two is whole, or whose work the
        photo is now."""
        for moment, words in ((4, 'may be the only whole copy'), (9, 'may have been changed since')):
            with self.command():
                (self.root / 'people' / 'a.md').write_text('one', encoding='utf-8')
            self.assertTrue(self.cut_off(self.once, moment))
            if moment == 9:
                self.photo.write_bytes(self.photo.read_bytes() + b'his own words')
            self.assertEqual(self.take_back(1), '')
            said = self.take_back(2)
            self.assertIn(words, said)
            shutil.copy2(self.earlier_copy(said), self.photo)
            self.beside.unlink(missing_ok=True)
            self.assertEqual(self.take_back(2), '')
            self.assertEqual(self.look(), self.before)
            self.start_again()

    @mock.patch.object(os, 'fsync', new=lambda _fd: None)
    def test_exiftool_failed_and_the_command_went_on(self):
        """The drive did not answer while it copied, say. The command ended by
        itself, or was killed at a line of its log after that: he had closed
        the window, and that ends exiftool first. (Of one that was written into
        twice there is no earlier one to give, only the one from before the
        command.)"""
        for command, name, ways in ((self.once, '1962/wedding.jpg', self.WAYS),
                                    (self.after_a_move, 'moved.jpg', self.WAYS),
                                    (self.twice, '1962/wedding.jpg', self.WAYS[::2]),
                                    (self.into_a_copy, 'filed.jpg', [Photos.he_has_nothing_to_settle])):
            photo, came = self.photos / name, 0
            for line, way in itertools.product(range(8), ways):
                with self.subTest(command=command.__name__, way=way.__name__, line=line):
                    came += self.exiftool_fails(command, line)
                    self.assertNotIn(photo.read_bytes(), made_up_exiftool.last[1:])
                    way(self, photo, photo.with_name(f'{photo.name}_exiftool_tmp'))
                    self.assert_undone_and_redone()
                self.start_again()
            self.assertGreaterEqual(came, 5 * len(ways))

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
        """The earlier photo that he was told of is still there, and good."""
        self.exiftool_fails(self.once)
        copy = self.earlier_copy(self.assert_refused('may be the only whole copy'))
        self.beside.unlink()
        for his in (b'cropped', self.PHOTO[:200_000]):
            self.photo.write_bytes(his)
            said = self.assert_refused('photos/1962/wedding.jpg back yourself')
            self.assertEqual(self.earlier_copy(said), copy)
        shutil.copy2(copy, self.photo)
        self.assert_undone_and_redone()


class TestUntilThatIsSettled(Photos):
    """What is kept of a photo that may be damaged stays, however much he does in
    the meantime, however long he waits, and however big the photo is."""

    def a_lot_of_commands(self) -> None:
        """More than the history holds, each of them later than it reaches back."""
        with mock.patch.multiple(undo, KEEP_BYTES=150_000, KEEP_CHANGES=1, KEEP_DAYS=-1):
            for _ in range(3):
                with self.command():
                    (self.elsewhere / 'scan').write_bytes(os.urandom(100_000))
                    os.replace(self.elsewhere / 'scan', self.root / 'sources' / 'scan.pdf')

    def assert_it_stays(self) -> None:
        for _ in range(2):
            self.a_lot_of_commands()
            self.earlier_copy(self.names(self.photo, self.beside))
        self.assertEqual(self.numbers()[0], 1)
        self.assertLess(len(self.numbers()), 5)              # those before it are gone, and those after

    def test_when_the_command_was_killed(self):
        self.assertTrue(self.cut_off(self.once, 4))
        self.assert_it_stays()
        self.he_puts_the_earlier_one_back(self.photo, self.beside)
        self.a_lot_of_commands()
        self.assertGreater(self.numbers()[0], 1)
        self.assertEqual(list((self.root / '.cache' / 'undo').glob('*.aside')), [])

    def test_when_exiftool_alone_failed(self):
        """The photo is more than the history may hold. The rest of the change
        is kept all the same."""
        with mock.patch.object(undo, 'KEEP_BYTES', len(self.PHOTO) - 1):
            self.exiftool_fails(self.once)
        self.assert_it_stays()
        self.he_keeps_the_new_one(self.photo, self.beside)
        self.assertEqual(self.take_back(), '')
        self.assertEqual(self.look()['photos'], self.before['photos'])
        self.assertFalse((self.root / 'people' / 'x.md').exists())

    def test_when_the_command_changed_too_much_after_that(self):
        aside, left = self.root / '.cache' / 'undo' / '000001.1.aside', [True] * 4

        def moment(do) -> None:
            if not left:
                raise OSError('the drive did not answer')
            left.pop()
            do()
        with mock.patch.object(undo, 'KEEP_BYTES', 1000), self.command():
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
        self.earlier_copy(self.names(self.photo, self.beside))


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
                    self.names(self.photos / 'filed.jpg', self.photos / 'filed.jpg_exiftool_tmp')
                    shutil.move(spare, parked)
                    self.assert_undone_and_redone()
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
                    self.assertEqual(self.take_back(), '')
                    self.assertEqual(self.look(), self.before)
                self.start_again()

    def test_another_copy_does_not_stand_for_it(self):
        """The photo is written into where it lies. A copy of it that the
        command had made first does not mean that this one goes back."""
        def command(now):
            shutil.copy2(self.photo, self.photos / 'copy.jpg')
            self.once(now)
        self.assertTrue(self.cut_off(command, 4))
        self.he_puts_the_earlier_one_back(self.photo, self.beside)
        self.assert_undone_and_redone()

    def test_the_command_had_changed_it_first(self):
        """What counts is the scan as exiftool found it."""
        def command(now):
            self.photo.write_bytes(self.PHOTO[::-1])
            self.into_a_copy(now)
        self.assertTrue(self.cut_off(command, 4))
        self.assert_undone_and_redone()

    def test_a_file_from_another_day_beside_the_copy(self):
        filed, beside = self.photos / 'filed.jpg', self.photos / 'filed.jpg_exiftool_tmp'
        beside.write_bytes(b'from another day')
        self.before = self.look()
        with self.command():
            self.into_a_copy(lambda: None)
        self.assertEqual(self.take_back(), '')
        self.assertEqual(self.look(), self.before)
        self.start_again()

        def command(now):
            beside.unlink()                   # for another to come in its place
            self.into_a_copy(now)
        self.assertTrue(self.cut_off(command, 4))
        self.he_takes_the_file_beside_it_away(filed, beside)
        self.assertEqual(self.take_back(), '')
        self.assertEqual(self.look(), self.before)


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
                                   (self.after_a_move, 'moved.jpg', 'moved it and wrote words into it')):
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
        order, unlink, sync = [], os.unlink, undo._Log.sync

        def note(path) -> None:
            order.append(Path(path).suffix)
            unlink(path)

        def note_sync(log) -> None:
            order.append(log.path.read_bytes().splitlines()[-1][:7].decode())
            sync(log)

        for command, whole in ((self.once, '.aside'), (self.twice, '.before'), (self.into_a_copy, '.before')):
            with self.subTest(command=command.__name__):
                with (mock.patch.object(undo, '_to_the_disk', lambda _path: order.append('photo')),
                      mock.patch.object(undo._Log, 'sync', note_sync),
                      mock.patch.object(os, 'unlink', note), self.command()):
                    command(order.clear)
                    self.assertEqual(order[-3:], ['photo', '{"left"', whole])
                self.start_again()

    def test_what_differs_is_never_put_into_another_picture(self):
        """Should everything before that be fooled: the photo that comes out
        is compared with the one there was before it takes its place."""
        with self.command():
            self.once(lambda: None)
        for his in (os.urandom(300_013), b'small', self.PHOTO):
            self.photo.write_bytes(his)
            with self.subTest(size=len(his)), mock.patch.object(undo, '_same', return_value=True):
                said = undo.run_undo(self.root, 1).messages[0].text
                self.assertIn('Nothing has been taken back', said)
                self.assertEqual(self.photo.read_bytes(), his)

    def test_the_whole_one_is_damaged(self):
        """A power cut can leave a file empty, short, or full of zeros. That
        never goes in the place of a photo, and he is not pointed to it."""
        for command, ending in ((self.once, 'aside'), (self.into_a_copy, 'before')):
            for damage in (lambda data: b'', lambda data: data[:-1], lambda data: bytes(len(data))):
                self.assertTrue(self.cut_off(command, 9))
                whole = next((self.root / '.cache' / 'undo').glob(f'*.{ending}'))
                whole.write_bytes(damage(whole.read_bytes()))
                with self.subTest(command=command.__name__, size=whole.stat().st_size):
                    self.assertNotIn('.cache', self.assert_refused('may have been changed since'))
                self.start_again()
                self.photo.write_bytes(self.PHOTO)
                for path in self.photos.glob('*.jpg'):
                    path.unlink()

    def test_what_exiftool_is_told_with_the_files_that_names(self):
        words, args = self.elsewhere / 'wörds.txt', self.elsewhere / 'x.args'
        words.write_bytes('Łódź,\r\n1931'.encode())
        args.write_bytes(f'-charset\nUTF8\n-UserComment<={words}\n'.encode())
        told = undo._in_full(['-@', args, '-Title=Łódź'])
        self.assertEqual(told, {'args': ['-@', str(args), '-Title=Łódź'], 'files': {
            str(args): args.read_bytes().decode(), str(words): 'Łódź,\r\n1931'}})
        words.unlink()
        self.assertEqual(undo._in_full(['-@', args]), {})
        self.assertEqual(undo._in_full([]), {})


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
import _lib, undo
root, photo, tell = sys.argv[2:]

class Popen(subprocess.Popen):
    def __init__(self, *args, **more):
        super().__init__(*args, **more)
        with open(tell, 'w') as fh:
            fh.write(str(self.pid))

subprocess.Popen = Popen
with undo.recording(['process', 'inbox'], archive_root=root):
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
        new, now = self.beside.read_bytes(), self.look()
        self.assertEqual(self.photo.read_bytes(), new[:5 * 65536] + self.old[5 * 65536:])
        said = self.take_back()
        for word in ('may be the only whole copy', '/wedding.jpg\n', '/wedding.jpg_exiftool_tmp\n'):
            self.assertIn(word, said)
        self.assertEqual(self.look(), now)
        self.photo.write_bytes(new)           # he looked at both, and does as he was told
        self.beside.unlink()
        self.assertEqual(self.take_back(), '')
        self.assertEqual(self.look(), self.before)

    def test_after_five_of_ten_and_he_only_deletes_the_file_beside_it(self):
        self.killed_after(5)
        self.beside.unlink()
        self.assertEqual(self.take_back(), '')
        self.assertEqual(self.look(), self.before)

    def test_exiftool_went_on_to_its_end_without_the_command(self):
        self.killed_after(5, exiftool_too=False)
        his = self.photo.read_bytes()
        self.assertGreater(len(his), len(self.old))
        self.assertEqual(self.take_back(), '')
        self.assertEqual(self.look(), self.before)
        self.assertEqual(self.take_back(redo=True), '')
        self.assertEqual(self.photo.read_bytes(), his)


class TestWhatHeReads(Photos):
    def test_a_torn_photo(self):
        self.cut_off(self.once, 4)
        self.assertEqual(self.take_back(), """\
This change cannot be taken back yet. It stopped while words were being written into a photo, and \
the photo may be damaged. The second of these may be the only whole copy:
  photos/1962/wedding.jpg
  photos/1962/wedding.jpg_exiftool_tmp
To settle it, copy the second file to another folder, give the copy the photo's own ending (.jpg), \
and look at it and the photo side by side. Both may open, so look at the lower part of each: grey, \
smeared or missing means that one is damaged. If the photo is the damaged one, put the good copy in \
its place. Then move the second file to another folder and run this again.
The photo as it was before that is kept here: .cache/undo/earlier/000001/photos/1962/wedding.jpg
Nothing was changed.""")

    def test_a_torn_document(self):
        self.photo = self.photo.rename(self.photo.with_name('letter.pdf'))
        self.cut_off(self.once, 4)
        said = self.take_back()
        self.assertIn('give the copy the document\'s own ending (.pdf), and look at it and the '
                      'document side by side. Both may open, so look at the last pages of each', said)
        self.assertNotIn('the photo', said)
