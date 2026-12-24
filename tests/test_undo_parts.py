"""A command that does many separate things and is killed in the middle: what
`fha undo` takes back (`_lib.one_part`, tools/undo.py).

What the owner gets: he files fifty scans, and the computer goes off at the
twelfth. `fha undo` puts that one back and leaves the eleven that were done.
Asked once more, it takes those back too.

The command here is made up. It files letters the way `fha process` does: each
one is moved out of the inbox, gets a record, and is added to a list that all
of them share. One is a photo, which gets a keyword from outside Python.
"""

import contextlib
import io
import itertools
import os
import random
import shutil
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
TOOLS = HERE.parent / 'tools'
for folder in (TOOLS, HERE):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

import _lib  # noqa: E402
import undo  # noqa: E402
from test_undo_random import Trouble, made_up_exiftool, settle_the_photo  # noqa: E402
from test_undo_recorder import SmallArchive  # noqa: E402

LETTERS = ('1912.txt', 'wedding.jpg', '1931.txt')


def file_one(root: Path, name: str, before_the_list=lambda: None, after_it=lambda: None) -> None:
    """File one letter out of the inbox."""
    filed, record = root / 'letters' / name, root / 'sources' / f'{name}.md'
    filed.parent.mkdir(exist_ok=True)
    (root / 'inbox' / name).rename(filed)
    if name.endswith('.jpg'):
        with _lib.outside_write(filed), undo._recorder._ours():
            made_up_exiftool(['-at=500', '-drop=9', f'-words={b"a new keyword".hex()}', str(filed)])
    spare = record.with_suffix('.tmp')
    spare.write_text(f'files: letters/{name}\n', encoding='utf-8')
    os.replace(spare, record)
    before_the_list()
    with open(root / 'sources' / 'list.md', 'a', encoding='utf-8') as fh:
        fh.write(f'{name}\n')
    after_it()
    (root / 'sources').touch()


class Letters(SmallArchive):
    def setUp(self) -> None:
        super().setUp()
        (self.root / 'inbox').mkdir()
        for name in LETTERS:
            (self.root / 'inbox' / name).write_bytes(
                os.urandom(40_000) if name.endswith('.jpg') else f'letter {name}\n'.encode())
        (self.root / 'sources' / 'list.md').write_text('all letters\n', encoding='utf-8')
        self.before = self.look()
        self.after = [self.before]            # [n]: how everything was when n of them were filed
        # Only the made-up command is ever killed here, and this process is not.
        patch = mock.patch.object(undo, 'pid_is_running', return_value=False)
        patch.start()
        self.addCleanup(patch.stop)

    def file_them(self, do=file_one) -> None:
        """The command."""
        self.after, made_up_exiftool.last = [self.look()], None
        with self.command('process', 'inbox'):
            for name in LETTERS:
                with _lib.one_part(name, len(LETTERS)):
                    do(self.root, name)
                self.after.append(self.look())

    def killed_at(self, name: str, moment: str = 'before_the_list', how: str = 'off') -> None:
        """The command, killed when it had got so far with one letter."""
        with self.the_computer_goes_off(how) as now:
            self.file_them(lambda root, this: file_one(
                root, this, **({moment: now} if this == name else {})))

    def undo(self, *words: str, answer: str = 'y') -> str:
        """`fha undo` as he types it, and what it says."""
        out = io.StringIO()

        def ask(question: str) -> str:
            print(question + answer)
            return answer
        with (contextlib.redirect_stdout(out), contextlib.redirect_stderr(out),
              mock.patch.object(undo, '_stdin_is_interactive', return_value=True),
              mock.patch.object(undo, '_prompt', ask)):
            undo._standalone_main([*words, '--root', str(self.root)])
        return out.getvalue().replace(_lib.fha_launcher(), 'fha')


class TestKilled(Letters):
    @mock.patch.object(os, 'fsync', new=lambda _fd: None)     # which takes most of the time
    def test_at_any_moment(self):
        """The unfinished letter goes back first, then the finished ones, and
        everything is exactly as it was then. Both can be put back again, but
        for a photo that was half written."""
        seen = set()
        for early, in_the_log in ((False, False), (True, False), (True, True)):
            for moment in itertools.count(1):
                trouble = Trouble('off', random.Random(moment), moment)
                trouble.early, trouble.in_the_log, trouble.cuts = early, in_the_log, False
                with trouble:
                    self.file_them()
                with self.subTest(early=early, in_the_log=in_the_log, moment=moment):
                    settle_the_photo(self.root)
                    seen.add(self.take_it_back_step_by_step())
                self.assertEqual(self.look(), self.before)
                shutil.rmtree(self.root / '.cache', ignore_errors=True)
                if not trouble.came:
                    break
        self.assertEqual(seen, {(), (0,), (0, 1), (0, 2)})

    def take_it_back_step_by_step(self) -> tuple[int, ...]:
        """Returns how many letters were filed at each step on the way back."""
        history, killed = undo._History(self.root), self.look()
        numbers, steps = self.numbers(), [0]
        if len(numbers) == 2:
            steps.append(history.marks[numbers[0]]['parts'])
            self.assertEqual(steps[1], len(self.after) - 1)     # every one that was finished
        states = [*(self.after[step] for step in steps), killed]
        if not numbers:
            self.assertEqual(killed, self.before)
            return ()
        photo, *whole = made_up_exiftool.last or (self.root / 'none',)
        half = photo.exists() and photo.read_bytes() not in whole
        for redo in (False, True, False):
            for k in range(len(numbers))[::1 if redo else -1]:
                said = self.take_back(numbers[k], redo=redo)
                if redo and half and k == len(numbers) - 1:
                    self.assertIn('letters/wedding.jpg was damaged when the writing into it', said)
                    numbers.pop()
                else:
                    self.assertEqual(said, '')
                    self.assertEqual(self.look(), states[k + redo])
        return tuple(steps)

    def test_what_he_reads(self):
        self.killed_at('1931.txt')
        said = self.undo('--list').splitlines()
        self.assertRegex(said[0], r'^    2  today at \d\d:\d\d     2 files  fha process inbox  '
                                  r'\[cut short at 1931\.txt, after 2 of 3\]$')
        self.assertRegex(said[1], r'^    1  today at \d\d:\d\d     5 files  fha process inbox  '
                                  r'\[cut short after 2 of 3\]$')
        said = self.undo()
        self.assertIn('  That command was cut short at 1931.txt, after 2 of 3. This puts 1931.txt back. '
                      'The 2 before that stay as they are.\n', said)
        self.assertIn('  Move back:\n    letters/1931.txt  to  inbox/1931.txt\n', said)
        self.assertIn('Put 1931.txt back? [y/N] y\n', said)
        self.assertIn('Taken back. Every file is as it was before the command came to 1931.txt.\n'
                      'To take back the 2 before that as well: fha undo 1\n', said)
        self.assertEqual(self.look(), self.after[2])
        said = self.undo()
        self.assertIn('  That command was cut short after 2 of 3. This takes back the 2 that were '
                      'finished.\n', said)
        self.assertIn('Take this change back? [y/N] y\n', said)
        self.assertIn('Taken back. Every file is as it was before that command.\n', said)
        self.assertEqual(self.look(), self.before)
        self.assertIn('There is nothing more to take back', self.undo())

    def test_after_the_first_one(self):
        self.killed_at('wedding.jpg')
        said = self.undo(answer='n')
        self.assertIn('  That command was cut short at wedding.jpg, after 1 of 3. This puts '
                      'wedding.jpg back. The one before that stays as it is.\n', said)
        self.assertIn('This takes back the one that was finished. What it had begun after that is '
                      'change 2.\n', self.undo('1', '--dry-run'))
        self.assertIn('To take back the one before that as well: fha undo 1\n', self.undo())

    def test_in_the_first_one(self):
        """Nothing was finished, so there is one change."""
        self.killed_at('1912.txt')
        self.assertEqual(self.numbers(), [1])
        self.assertIn('  [cut short at 1912.txt]\n', self.undo('--list'))
        said = self.undo()
        self.assertIn('  That command was cut short at 1912.txt. This puts 1912.txt back.\n', said)
        self.assertIn('Put 1912.txt back? [y/N] y\n', said)
        self.assertIn('Taken back. Every file is as it was before that command.\n', said)
        self.assertEqual(self.look(), self.before)

    def test_in_the_first_one_when_it_had_done_something_before(self):
        """That is a change of its own, and stays."""
        with self.the_computer_goes_off() as now, self.command('process', 'inbox'):
            (self.root / 'sources' / 'begun.md').write_text('.', encoding='utf-8')
            begun = self.look()
            with _lib.one_part('1912.txt', 3):
                file_one(self.root, '1912.txt', now)
        said = self.undo()
        self.assertIn('  That command was cut short at 1912.txt. This puts 1912.txt back.\n', said)
        self.assertEqual(self.look(), begun)
        self.assertIn('  That command was cut off before it finished. This takes back what it did '
                      'do.\n', self.undo())
        self.assertEqual(self.look(), self.before)

    def test_after_the_last_one(self):
        """What a command does when all the parts are over is not one of them."""
        with self.the_computer_goes_off() as now, self.command('process', 'inbox'):
            for name in LETTERS:
                with _lib.one_part(name, len(LETTERS)):
                    file_one(self.root, name)
            filed = self.look()
            (self.root / 'sources' / 'done.md').write_text('.', encoding='utf-8')
            now()
            (self.root / 'sources' / 'done.md').unlink()
        said = self.undo()
        self.assertIn('  That command was cut short after 3 of 3. This takes back what it had begun '
                      'after that. The 3 before that stay as they are.\n', said)
        self.assertIn('Taken back. Every file is as it was before that.\n', said)
        self.assertEqual(self.look(), filed)
        self.undo()
        self.assertEqual(self.look(), self.before)

    def test_the_finished_ones_first(self):
        """He can ask for that, as for any older change."""
        self.killed_at('1931.txt')
        self.assertEqual(self.take_back(1), '')
        self.assertEqual((self.look()['archive']['letters/1931.txt'], self.numbers()),
                         (self.before['archive']['inbox/1931.txt'], [1, 2]))
        self.assertEqual(self.take_back(2), '')
        now = self.look()
        self.assertEqual(now['archive'].pop('letters/'), 'folder')      # had to stay, as was said
        self.assertEqual(now, self.before)

    def test_a_lot_of_other_commands_after_that(self):
        """More than the history holds. This is not settled, so it stays."""
        def others() -> None:
            with mock.patch.multiple(undo, KEEP_BYTES=10, KEEP_CHANGES=1, KEEP_DAYS=-1):
                for text in ('one', 'two', 'three'):
                    with self.command():
                        (self.root / 'people' / 'a.md').write_text(text, encoding='utf-8')
        self.killed_at('1931.txt')
        others()
        self.assertEqual(self.numbers()[:2], [1, 2])
        self.assertEqual(self.take_back(2), '')
        after = self.look()
        self.assertEqual({k: v for k, v in after['archive'].items() if k != 'people/a.md'},
                         {k: v for k, v in self.after[2]['archive'].items() if k != 'people/a.md'})
        others()                              # it is settled, and it goes
        self.assertGreater(self.numbers()[0], 2)

    def test_the_log_of_the_unfinished_one_is_lost(self):
        """Then the whole command is one change, and nothing is forgotten."""
        self.killed_at('1931.txt')
        (self.root / '.cache' / 'undo' / '000002.change').unlink()
        self.assertEqual(self.numbers(), [1])
        self.assertIn('cut off before it finished', self.undo())
        self.assertEqual(self.look(), self.before)

    def test_between_two_of_them(self):
        """What it does there belongs to the finished ones."""
        with self.the_computer_goes_off() as now, self.command('process', 'inbox'):
            for name in LETTERS:
                (self.root / 'sources' / f'about {name}.md').write_text('.', encoding='utf-8')
                begun = self.look()
                with _lib.one_part(name, len(LETTERS)):
                    file_one(self.root, name, **({'after_it': now} if name == '1931.txt' else {}))
        self.assertIn('Put 1931.txt back? [y/N]', self.undo())
        self.assertEqual(self.look(), begun)
        self.undo()
        self.assertEqual(self.look(), self.before)

    def test_in_a_half_of_one(self):
        """A part inside a part is no part of its own."""
        with self.the_computer_goes_off() as now, self.command('process', 'inbox'):
            for name in LETTERS:
                begun = self.look()
                with _lib.one_part(name, 3):
                    with _lib.one_part('the first half', 2):
                        file_one(self.root, name)
                    if name == '1931.txt':
                        now()
                    with _lib.one_part('the other half', 2):
                        (self.root / 'letters' / name).touch()
        self.assertIn('Put 1931.txt back? [y/N]', self.undo())
        self.assertEqual(self.look(), begun)

    def test_the_finished_ones_had_changed_nothing(self):
        """The first letters were left alone, so there is only the one to put back."""
        def leave_two(root: Path, name: str) -> None:
            path = root / 'inbox' / name
            path.rename(path.with_suffix('.busy'))
            path.with_suffix('.busy').rename(path)
            if name == LETTERS[-1]:
                file_one(root, name, after_it=now)
        with self.the_computer_goes_off() as now:
            self.file_them(leave_two)
        self.assertEqual(self.numbers(), [2])
        said = self.undo()
        self.assertIn('  That command was cut short at 1931.txt. This puts 1931.txt back.\n', said)
        self.assertNotIn('as well', said)
        self.assertEqual(self.look(), self.before)

    def test_a_real_process(self):
        script = f"""
import sys, time
sys.path[:0] = sys.argv[1:3]
import _lib, undo
from pathlib import Path
from test_undo_parts import file_one
with undo.recording(['process', 'inbox'], archive_root=sys.argv[3]):
    for name in {LETTERS!r}:
        with _lib.one_part(name, {len(LETTERS)}):
            file_one(Path(sys.argv[3]), name)
            print(name, flush=True)
            if name == {LETTERS[1]!r}:
                time.sleep(60)
"""
        process = subprocess.Popen([sys.executable, '-c', script, str(TOOLS), str(HERE), str(self.root)],
                                   stdout=subprocess.PIPE, text=True)
        with process:
            while process.stdout.readline() != 'wedding.jpg\n':
                pass
            process.kill()
        self.assertIn('Put wedding.jpg back? [y/N]', self.undo())
        self.assertEqual({p.name for p in (self.root / 'inbox').iterdir()}, set(LETTERS[1:]))
        self.undo()
        self.assertEqual(self.look(), self.before)


    def test_he_wrote_the_record_of_the_unfinished_one_himself(self):
        """The command had made an ID for each letter before it began. The one
        he has used himself since then is in no file name yet."""
        ids, sources = {}, self.root / 'sources'
        with self.the_computer_goes_off() as now, self.command('process', 'inbox'):
            ids |= zip(LETTERS, _lib.mint_ids('S', len(LETTERS), self.root), strict=True)
            for name in LETTERS:
                with _lib.one_part(name, len(LETTERS)):
                    if name == '1931.txt':
                        (self.root / 'inbox' / name).rename(self.root / 'letters' / name)
                        now()
                    file_one(self.root, name)
                    (sources / f'{name}.md').rename(sources / f'{name}_{ids[name]}.md')

        def undo_when_he_names(rid: str) -> str:
            his = self.root / 'people' / 'c.md'
            his.write_text(f'Seen: {rid}\n', encoding='utf-8')
            os.utime(his, (time.time() + 60,) * 2)
            return self.undo(answer='n')
        for name in LETTERS[:2]:              # that is a matter for the change before this one
            self.assertIn('Put 1931.txt back? [y/N]', undo_when_he_names(ids[name]))
        self.assertIn(f'  people/c.md names {ids["1931.txt"]}\n', undo_when_he_names(ids['1931.txt']))


class TestNotKilled(Letters):
    """It is one change, taken back whole, however it ended."""

    def assert_one_change(self) -> None:
        self.assertEqual([p.name for p in (self.root / '.cache' / 'undo').iterdir()],
                         ['000001.change'])
        self.assertIn('Take this change back? [y/N]', self.undo(answer='n'))
        self.assert_undone_and_redone()

    def test_it_came_to_its_end(self):
        self.file_them()
        self.assert_one_change()

    def test_a_letter_that_could_not_be_filed(self):
        def fail(root: Path, name: str) -> None:
            file_one(root, name)
            if name == LETTERS[1]:
                raise OSError('the drive did not answer')
        with self.assertRaises(OSError):
            self.file_them(fail)
        self.assert_one_change()

    def test_ctrl_c(self):
        with self.assertRaises(KeyboardInterrupt):
            self.killed_at('wedding.jpg', how='ctrl-c')
        self.assert_one_change()

    def test_it_did_more_when_they_were_over(self):
        with self.command('process', 'inbox'):
            for name in LETTERS:
                with _lib.one_part(name, len(LETTERS)):
                    file_one(self.root, name)
            (self.root / 'sources' / 'list.md').write_text('all of them\n', encoding='utf-8')
        self.assert_one_change()

    def test_a_photo_that_exiftool_left_as_it_was(self):
        """It had been saved just before, so its date did not say that. Then a
        later part changes it after all."""
        def write_words(photo: Path) -> None:
            with _lib.outside_write(photo), undo._recorder._ours():
                made_up_exiftool(['-at=500', '-drop=9', f'-words={b"a new keyword".hex()}', str(photo)])
        for change_it in (Path.unlink, lambda photo: photo.write_bytes(b'new'), write_words):
            photo = self.root / 'inbox' / 'wedding.jpg'
            photo.touch()
            self.before = self.look()
            with self.subTest(change_it.__name__), self.command('process', 'inbox'):
                with _lib.one_part('wedding.jpg', 2), _lib.outside_write(photo):
                    pass
                with _lib.one_part('1931.txt', 2):
                    change_it(photo)
            with self.subTest(change_it.__name__):
                self.assert_undone_and_redone()
            self.doCleanups()
            self.setUp()

    def test_a_photo_is_written_out_only_once(self):
        """The log of the whole command and the one of that part both need it
        whole until exiftool is done, and a scan may have 80 MB. The disk is
        waited for before that, after it (for the photo as well), and when the
        part is finished."""
        photos = [self.photos / f'{n}.jpg' for n in range(3)]
        for photo in photos:
            photo.write_bytes(os.urandom(40_000))
        self.before, whole, waits = self.look(), [], []
        with (mock.patch.object(os, 'fsync', waits.append),
              mock.patch.object(undo, '_HOLD_SECONDS', 10 ** 6, create=True),
              self.command('process', 'photos')):
            for photo in photos:
                with (_lib.one_part(photo.name, len(photos)), _lib.outside_write(photo),
                      undo._recorder._ours()):
                    asides = [p.stat() for p in (self.root / '.cache' / 'undo').glob('*.aside')]
                    whole.append((len(asides), len({(st.st_dev, st.st_ino) for st in asides})))
                    made_up_exiftool(['-at=500', '-drop=9', f'-words={b"a caption".hex()}', str(photo)])
        self.assertEqual(whole, [(1, 1), (2, 1), (2, 1)])      # (so many names, for one file)
        self.assertLessEqual(len(waits), 5 * len(photos) + 1)
        self.assert_undone_and_redone()

    def test_he_looks_while_it_is_at_work(self):
        """`fha undo --list` in another window, just when a letter is finished:
        the log of that part goes while he looks."""
        ends, seen, said = undo._ends, set(), []

        def once(path: Path) -> tuple:
            if path.name == '000002.change' and path.name in seen:
                raise FileNotFoundError(path)
            seen.add(path.name)
            return ends(path)

        def file_and_look(root: Path, name: str) -> None:
            file_one(root, name)
            with (mock.patch.object(undo, '_ends', once),
                  mock.patch.object(undo, 'pid_is_running', return_value=True)):
                said.append(self.undo('--list'))
        self.file_them(file_and_look)
        self.assertIn('000002.change', seen)
        for what in said:
            self.assertRegex(what, r'^ +1  today .*  fha process inbox  \[still running\]\n\nTo take')

    def test_the_log_of_a_part_that_would_not_go(self):
        """A virus scanner had it open just then. It counts for nothing."""
        with mock.patch.object(undo._Log, 'remove', undo._Log.close):
            self.file_them()
        self.assertEqual(self.numbers(), [1])
        self.assert_undone_and_redone()

    def test_only_the_file_beside_that_log_would_not_go(self):
        """Another command has the same number then."""
        beside = self.root / '.cache' / 'undo' / '000001.part'
        beside.parent.mkdir(parents=True)
        beside.touch()
        self.file_them()
        self.assertEqual(self.numbers(), [1])
        self.assert_undone_and_redone()

    def test_nothing_is_kept_when_nothing_changed(self):
        self.file_them(lambda root, name: (root / 'inbox' / name).stat())
        self.assertFalse((self.root / '.cache').exists())

    def test_it_costs_nothing_when_nothing_is_kept(self):
        with _lib.one_part('1912.txt', 3) as not_put_back:
            self.assertFalse(not_put_back())


class TestOneThatFailed(Letters):
    """One letter could not be filed, nor could everything be put back, and the
    command says so. `fha undo` puts it back then, as if the command had been
    killed in it."""

    def stop_at(self, failing: str, then=lambda: None) -> bool:
        """The command, which stops at that letter. Returns whether it was told
        that `fha undo` can put it back."""
        self.after = [self.look()]
        with self.command('process', 'inbox'):
            for name in LETTERS:
                with _lib.one_part(name, len(LETTERS)) as not_put_back:
                    file_one(self.root, name)
                    if name == failing:
                        told = not_put_back()
                if name == failing:
                    break
                self.after.append(self.look())
            then()
        return told

    def markers(self) -> list[str]:
        return sorted(p.name for p in (self.root / '.cache' / 'undo').iterdir() if p.suffix != '.change')

    def test_a_later_one(self):
        self.assertTrue(self.stop_at('1931.txt'))
        failed = self.look()
        self.assertEqual((self.numbers(), self.markers()), ([1, 2], ['000002.open', '000002.part']))
        said = self.undo('--list').splitlines()
        self.assertRegex(said[0], r'^    2  .*     3 files  .*  \[cut short at 1931\.txt, after 2 of 3\]$')
        self.assertRegex(said[1], r'^    1  .*     5 files  .*  \[cut short after 2 of 3\]$')
        said = self.undo()
        self.assertIn('  That command was cut short at 1931.txt, after 2 of 3. This puts 1931.txt back. '
                      'The 2 before that stay as they are.\n', said)
        self.assertEqual(self.look(), self.after[2])
        self.undo()
        self.assertEqual(self.look(), self.before)
        self.assertEqual(self.take_back(1, redo=True), '')
        self.assertEqual(self.look(), self.after[2])
        self.assertEqual(self.take_back(2, redo=True), '')
        self.assertEqual(self.look(), failed)

    def test_the_first_one(self):
        self.assertTrue(self.stop_at('1912.txt'))
        self.assertEqual((self.numbers(), self.markers()), ([1], ['000001.open']))
        self.assertIn('  That command was cut short at 1912.txt. This puts 1912.txt back.\n', self.undo())
        self.assertEqual(self.look(), self.before)

    def test_what_the_command_still_does_belongs_to_it(self):
        def more() -> None:
            with _lib.one_part('another', 3):
                (self.root / 'sources' / 'done.md').write_text('.', encoding='utf-8')
            (self.root / 'sources' / 'list.md').write_text('all of them\n', encoding='utf-8')
        self.stop_at('1931.txt', more)
        self.undo()
        self.assertEqual(self.look(), self.after[2])

    def test_it_was_put_back(self):
        """Then it does not count, and the rest are done."""
        def there_and_back(root: Path, name: str) -> None:
            if name == 'wedding.jpg':
                (root / 'inbox' / name).rename(root / 'inbox' / 'busy')
                (root / 'inbox' / 'busy').rename(root / 'inbox' / name)
                self.assertFalse(self.not_put_back())
            else:
                file_one(root, name, **({'after_it': now} if name == '1931.txt' else {}))
        with self.the_computer_goes_off() as now, self.command('process', 'inbox'):
            for name in LETTERS:
                with _lib.one_part(name, len(LETTERS)) as self.not_put_back:
                    there_and_back(self.root, name)
        self.assertIn('  That command was cut short at 1931.txt, after 1 of 3. ', self.undo())

    def test_the_command_put_it_back_after_all(self):
        with self.command('process', 'inbox'):
            for name in LETTERS[:2]:
                with _lib.one_part(name, len(LETTERS)):
                    file_one(self.root, name)
            before = self.look()
            with _lib.one_part('1931.txt', len(LETTERS)) as not_put_back:
                (self.root / 'inbox' / '1931.txt').rename(self.root / 'letters' / '1931.txt')
                self.assertTrue(not_put_back())
            (self.root / 'letters' / '1931.txt').rename(self.root / 'inbox' / '1931.txt')
        self.assertEqual(self.look(), before)
        self.assertEqual((self.numbers(), self.markers()), ([1], []))
        self.assertIn('Take this change back? [y/N]', self.undo(answer='n'))
        self.assert_undone_and_redone()

    def test_it_could_not_be_kept(self):
        """Then `fha undo` cannot put that one back alone, and says nothing else."""
        def fail(recorder, *args) -> None:
            if recorder.part and recorder.part['name'] == '1931.txt':
                raise OSError('out of luck')
            keep(recorder, *args)
        keep = undo._Recorder._handle
        with mock.patch.object(undo._Recorder, '_handle', fail):
            self.assertFalse(self.stop_at('1931.txt'))
        self.assertEqual(self.numbers(), [1])
        self.assertIn('Take this change back? [y/N]', self.undo())
        self.assertEqual(self.look(), self.before)


class TestWhenSomethingCannotBeKept(Letters):
    def test_the_whole_is_too_big_but_not_the_part(self):
        """Whether that came out in this part or before."""
        for moment in LETTERS[1:]:
            def file_and_delete(root: Path, name: str, moment: str = moment) -> None:
                if name == moment:
                    undo.KEEP_BYTES = undo._recorder.log.size + 10
                    (root / 'people' / 'a.md').write_bytes(b'x' * 99)
                    (root / 'people' / 'a.md').unlink()
                file_one(root, name, **({'after_it': now} if name == '1931.txt' else {}))
            with self.subTest(moment), mock.patch.object(undo, 'KEEP_BYTES', undo.KEEP_BYTES):
                (self.root / 'people' / 'a.md').write_bytes(b'Thomas\n' * 9)
                self.before = self.look()
                with self.the_computer_goes_off() as now:
                    self.file_them(file_and_delete)
                self.assertEqual(self.take_back(2), '')
                self.assertEqual(self.look(), self.after[2])
                self.assertIn('cannot be taken back, because it is too big', self.take_back(1))
            self.doCleanups()
            self.setUp()

    def test_the_part_alone_could_not_be_kept(self):
        """Then the whole command is taken back, that part with it."""
        keep = undo._Recorder._handle

        def not_the_part(recorder, *args) -> None:
            if recorder.part and recorder.part['name'] == '1931.txt' and len(recorder.items) > 2:
                raise OSError('out of luck')
            keep(recorder, *args)
        with mock.patch.object(undo._Recorder, '_handle', not_the_part):
            self.killed_at('1931.txt')
        self.assertEqual(self.numbers(), [1])
        self.undo()
        self.assertEqual(self.look(), self.before)


if __name__ == '__main__':
    unittest.main()
