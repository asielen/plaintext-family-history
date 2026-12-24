"""What happened between a command and its undo: whose work each file is now
(tools/undo.py).

What the owner gets: however a command ended, and whatever he did after that,
`fha undo` never takes his own work for the command's. It says which file is in
the way, keeps out of it, and works again as soon as that is settled. And it
works in the archive it is run in: a copy, or one whose folder has another name
now.

Most of these have a command that is killed just as it begins to write a file.
That is where it is hardest to tell: the log does not say what the command left
there.
"""

import contextlib
import os
import shutil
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
import undo_log  # noqa: E402
from test_undo_recorder import SmallArchive  # noqa: E402

CUT_OFF = '  (the command was cut off while writing this, and it may have been changed since)'


class Since(SmallArchive):
    def setUp(self) -> None:
        super().setUp()
        self.census = self.root / 'sources' / 'census.md'
        self.log = self.root / '.cache' / 'undo' / '000001.change'
        # The made-up commands are killed, and this process is not.
        running = mock.patch.object(undo, 'pid_is_running', return_value=False)
        running.start()
        self.addCleanup(running.stop)

    def start_again(self) -> None:
        self.doCleanups()
        self.setUp()

    def killed_at(self, write, *, early: bool = False, moment: int = 1) -> float:
        """A command that has written one record, and is killed just as it
        begins to `write` the next file. Returns when that was."""
        with self.the_computer_goes_off(early=early) as now, self.command('process', 'inbox'):
            (self.root / 'people' / 'b.md').write_text('Margaret\n', encoding='utf-8')
            now(moment)
            write()
        return self.log.stat().st_mtime

    def assert_refused(self, *words: str) -> str:
        """The undo says why not, and touches nothing at all."""
        now = self.look()
        said = self.take_back()
        for word in words:
            self.assertIn(word, said)
        self.assertIn('Nothing was changed.', said)
        self.assertEqual(self.look(), now)
        return said


class TestTheFileItWasWriting(Since):
    def left_there(self, path: Path, data: bytes, date: float) -> None:
        path.write_bytes(data)
        os.utime(path, (date, date))

    def test_a_record_that_was_there(self):
        """Half written by the command, or something else since: its date says."""
        for later, own in ((0, True), (1.9, True), (3, False), (-1, False), (-10 ** 8, False)):
            with self.subTest(seconds_later=later):
                cut = self.killed_at(lambda: self.census.write_text('the new text', encoding='utf-8'))
                self.left_there(self.census, b'the n', cut + later)
                if own:
                    self.assert_undone_and_redone()
                else:
                    said = self.assert_refused('sources/census.md' + CUT_OFF)
                    copy = self.root / said.partition('the earlier one, from before the command: ')[2].splitlines()[0]
                    shutil.copyfile(copy, self.census)       # he does as he was told
                    self.assertEqual(self.take_back(), '')
                    self.assertEqual(self.look(), self.before)
            self.start_again()

    def test_one_that_was_not_there(self):
        """The computer went off before the command had made it, perhaps, and he
        has put an older picture there since."""
        for later, own in ((1, True), (5, False), (-10 ** 8, False)):
            with self.subTest(seconds_later=later):
                new = self.photos / '1962' / 'letter.jpg'
                cut = self.killed_at(lambda path=new: path.write_bytes(b'new'))
                self.left_there(new, b'a picture', cut + later)
                if own:
                    self.assert_undone_and_redone()
                else:
                    self.assert_refused('photos/1962/letter.jpg' + CUT_OFF)
                    new.rename(self.elsewhere / 'letter.jpg')
                    self.assertEqual(self.take_back(), '')
                    self.assertEqual({**self.look(), 'elsewhere': {}}, {**self.before, 'elsewhere': {}})
            self.start_again()

    def test_a_copy_shows_by_what_is_in_it(self):
        """Its date says nothing: the system gives it that of the first one."""
        whole = self.photo.read_bytes()
        for what, data, own in (
                ('nothing yet', b'', True), ('a start', whole[:100_000], True), ('all', whole, True),
                ('a start and nothing', whole[:65_536] + bytes(len(whole) - 65_536), True),
                ('some of it, after a power cut', whole[:4096] + bytes(8192) + whole[12_288:], True),
                ('another picture', os.urandom(len(whole)), False), ('more than all', whole + b'x', False)):
            with self.subTest(what):
                self.photo.write_bytes(whole)
                self.before = self.look()
                copy = self.photos / 'copy.jpg'
                self.killed_at(lambda path=copy: shutil.copyfile(self.photo, path),
                               moment=2)      # it says that it copies, and then opens the new file
                self.left_there(copy, data, 1e9)
                if own:
                    self.assert_undone_and_redone()
                else:
                    self.assert_refused('photos/copy.jpg' + CUT_OFF)
            self.start_again()

    def test_a_copy_of_a_file_that_is_gone(self):
        copy = self.photos / 'copy.jpg'
        self.killed_at(lambda: shutil.copyfile(self.photo, copy))
        self.photo.rename(copy)
        self.assert_refused('photos/copy.jpg' + CUT_OFF)

    def test_a_copy_it_then_wrote_into(self):
        """That is no copy any more, and shows by its date like any other file."""
        copy = self.photos / 'copy.jpg'
        with self.the_computer_goes_off() as now, self.command('process', 'inbox'):
            shutil.copyfile(self.photo, copy)
            now()
            copy.write_bytes(b'the picture with a caption')
        self.left_there(copy, b'the pict', self.log.stat().st_mtime)
        self.assert_undone_and_redone()

    def test_a_list_it_had_open(self):
        """It wrote some more lines after the last thing the log says."""
        found = self.root / 'sources' / 'list.csv'
        with self.the_computer_goes_off(early=True) as now, self.command():
            with open(found, 'w', encoding='utf-8') as fh:
                for n in range(3):
                    (self.root / 'people' / f'{n}.md').write_text('new', encoding='utf-8')
                    fh.write(f'{n}\n')
                    fh.flush()
                now()
                (self.root / 'people' / 'last.md').write_text('new', encoding='utf-8')
        self.assertEqual(found.read_text(encoding='utf-8'), '0\n1\n2\n')
        self.assert_undone_and_redone()

    def test_later_commands_were_at_it_as_well(self):
        """Taken back in whatever order he likes."""
        for order in ((3, 2, 1), (1, 3, 2)):
            with self.subTest(order=order):
                with self.command():
                    (self.root / 'people' / 'a.md').write_text('one', encoding='utf-8')
                cut = self.killed_at(lambda: self.census.write_text('the new text', encoding='utf-8'))
                self.left_there(self.census, b'the n', cut + 1)
                with self.command():
                    self.census.write_text('the new text, and more', encoding='utf-8')
                for n in order:
                    self.assertEqual(self.take_back(n), '')
                self.assertEqual(self.look(), self.before)
            self.start_again()

    def test_an_older_command_is_no_newer_change(self):
        """He has changed a record that a killed command and a later one wrote
        too. Told to take back the killed one first, he would hear there that
        the later one has to go first."""
        self.killed_at(lambda: self.census.write_text('new', encoding='utf-8'))
        with self.command():
            self.census.write_text('newer', encoding='utf-8')
        self.census.write_text('his own words', encoding='utf-8')
        said = self.take_back(2)
        self.assertIn('Somebody changed these by hand or with another program', said)
        self.assertNotIn('undo 1', said)

    def test_one_that_took_the_place_of_a_file_it_had_written(self):
        new, other = (self.root / 'people' / name for name in ('b.md', 'c.md'))
        with self.the_computer_goes_off(early=True) as now, self.command():
            new.write_text('Margaret\n', encoding='utf-8')
            other.write_text('Rose\n', encoding='utf-8')
            self.census.replace(new)
            now()
            other.unlink()
        self.assert_undone_and_redone()


class TestAFileItHadJustFinished(Since):
    """The command had just finished with a file when it was killed, and he has
    put another one in its place."""

    def assert_his(self, name: str, do, dates: tuple[float, ...], said: str = '',
                   last_line_lost: bool = False) -> None:
        """`dates`: how many seconds after that the other one is dated."""
        for seconds in dates:
            with self.subTest(seconds_later=seconds):
                folder, _slash, leaf = name.partition('/')
                path = (self.photos if folder == 'photos' else self.root / folder) / leaf
                with self.the_computer_goes_off(early=True) as now, self.command('process', 'inbox'):
                    do(path)
                    (self.root / 'people' / 'next.md').write_text('Rose\n', encoding='utf-8')
                    now()
                    (self.root / 'people' / 'a.md').unlink()
                stopped = self.log.stat().st_mtime
                if last_line_lost:            # a power cut can do that
                    self.log.write_bytes(self.log.read_bytes().rpartition(b'\n{')[0] + b'\n')
                    os.utime(self.log, (stopped, stopped))
                path.write_bytes(b'another one')
                os.utime(path, (stopped + seconds, stopped + seconds))
                self.assert_refused(f'  {name}{said}\n')
            self.start_again()

    def test_a_copy(self):
        """The system gives it the old date of the first one, so no date says
        that something there is the command's. What is in it does."""
        def copy(path: Path) -> None:
            os.utime(self.photo, (1e9, 1e9))
            shutil.copy2(self.photo, path)
        self.assert_his('photos/copy.jpg', copy, (-10 ** 8, -30, 0, 1))

    def test_a_record_that_got_an_older_date(self):
        def write(path: Path) -> None:
            path.write_text('Margaret\n', encoding='utf-8')
            os.utime(path, (1e9, 1e9))
        self.assert_his('people/b.md', write, (-10 ** 8, -30), CUT_OFF)

    def test_one_that_another_took_the_place_of(self):
        def write_and_replace(path: Path) -> None:
            path.write_text('Margaret\n', encoding='utf-8')
            self.census.replace(path)
        self.assert_his('people/b.md', write_and_replace, (0, 1), last_line_lost=True)


class TestTheFileItWasDeleting(Since):
    """A scan was filed, and the command was killed when it had just deleted
    the one in the inbox. A scanner gives the next one the same name again."""

    def test_the_next_scan_has_that_name(self):
        def copy_and_delete(path: Path, to: Path) -> None:
            shutil.copy2(path, to)            # as to another drive
            path.unlink()
        for move in (copy_and_delete, os.rename):
            with self.subTest(move.__name__):
                scan, filed = self.root / 'inbox' / 'scan0001.jpg', self.photos / '1931.jpg'
                scan.parent.mkdir()
                scan.write_bytes(b'the first scan')
                self.before = self.look()
                with self.the_computer_goes_off(early=True) as now, self.command('process', 'inbox'):
                    move(scan, filed)
                    now()
                    (self.root / 'sources' / 'scan.md').write_text('new', encoding='utf-8')
                scan.write_bytes(b'another scan')
                self.assert_refused('  inbox/scan0001.jpg  (there is a new file with that name)')
                scan.rename(self.elsewhere / 'scan0002.jpg')
                self.assertEqual(self.take_back(), '')
                self.assertEqual(scan.read_bytes(), b'the first scan')
            self.start_again()

    def test_something_he_made_with_the_name_of_a_folder(self):
        with self.the_computer_goes_off() as now, self.command():
            (self.root / 'people' / 'a.md').unlink()
            now()
            (self.root / 'letters').mkdir()
        (self.root / 'letters').write_text('a list of letters', encoding='utf-8')
        self.assertEqual(self.take_back(), '')
        self.assertEqual((self.root / 'letters').read_text(encoding='utf-8'), 'a list of letters')


class TestAFileItHadFinished(Since):
    """What is in it says whether somebody has changed it since. A record, and
    a photo that was copied out of the inbox and then had its ID written in it."""

    def setUp(self) -> None:
        super().setUp()
        self.finished = self.root / 'people' / 'b.md', self.photos / '1962' / 'filed.jpg'
        record, filed = self.finished
        with self.the_computer_goes_off() as now, self.command('process', 'inbox'):
            record.write_text('Margaret\n', encoding='utf-8')
            shutil.copy2(self.photo, filed)
            with _lib.outside_write(filed), undo_log._recorder._ours():
                filed.write_bytes(filed.read_bytes() + b'SOURCE: s-7k2m9q4w1e')
            now()
            self.census.write_text('the new text', encoding='utf-8')

    def assert_his(self, n: int, data: bytes, date: float) -> None:
        self.finished[n].write_bytes(data)
        os.utime(self.finished[n], (date, date))
        self.assert_refused('  people/b.md\n' if n == 0 else '  photos/1962/filed.jpg\n')
        self.start_again()

    def test_touched_by_a_backup_program(self):
        for date in (time.time() + 3600, 1e9):
            for path in self.finished:
                os.utime(path, (date, date))
            self.assert_undone_and_redone()
            self.start_again()

    def test_changed_by_a_program_that_puts_the_date_back(self):
        for n in (0, 1):
            data, date = self.finished[n].read_bytes(), self.finished[n].stat().st_mtime
            self.assert_his(n, data[:-3] + b'his', date)

    def test_an_older_one_in_its_place(self):
        for n in (0, 1):
            self.assert_his(n, b'another one', 1e9)


class TestHeWroteTheRecordHimself(Since):
    """A photo was filed, and the command was killed before it had made the
    record. So he made one. Now the photo has to stay where that says it is."""

    def setUp(self) -> None:
        super().setUp()
        (self.root / 'inbox').mkdir()
        shutil.copy2(self.photo, self.root / 'inbox' / 'letter.jpg')
        self.before = self.look()
        self.his = self.root / 'sources' / 'letter.md'

    def file_it(self, now=lambda: None) -> None:
        with self.command('process', 'inbox/letter.jpg'):
            [self.sid] = _lib.mint_ids('S', 1, self.root)
            (self.root / 'inbox' / 'letter.jpg').rename(self.photos / '1962' / 'letter.jpg')
            now()
            (self.root / 'sources' / f'letter_{self.sid}.md').write_text(
                f'id: {self.sid}\nfiles:\n- file: photos/1962/letter.jpg\n', encoding='utf-8')

    def assert_it_waits_for(self, *names: str) -> None:
        self.assert_refused(' cannot be taken back, because other records name what it made:'
                            f'\n  sources/letter.md names {", ".join(names)}\n'
                            'Take those mentions out first, then run this again.')
        self.his.unlink()
        self.assertEqual(self.take_back(), '')
        self.assertEqual(self.look(), self.before)

    def test_with_the_id_that_is_in_the_photo(self):
        with self.the_computer_goes_off() as now:
            self.file_it(now)
        self.his.write_text(f'id: {self.sid.upper()}\ntitle: A letter\n', encoding='utf-8')
        self.assert_it_waits_for(self.sid)

    def test_with_the_place_of_the_photo(self):
        for spelled in ('photos/1962/letter.jpg', 'Photos\\1962\\Letter.jpg')[:1 + (os.name == 'nt')]:
            with self.the_computer_goes_off() as now:
                self.file_it(now)
            self.his.write_text(f'---\ntitle: A letter\nfiles:\n- file: {spelled}\n---\n', encoding='utf-8')
            self.assert_it_waits_for('photos/1962/letter.jpg')
            self.start_again()

    def test_with_a_link_to_the_file(self):
        with self.the_computer_goes_off() as now:
            self.file_it(now)
        self.his.write_text(f'---\nid: s-7k2m9q4w1e\n---\n\nSee [[letter_{self.sid}|the letter]].\n', encoding='utf-8')
        self.assert_it_waits_for(self.sid)

    def test_the_command_had_finished(self):
        """Its own record is no obstacle. One that he wrote afterwards is."""
        self.file_it()
        self.assert_undone_and_redone()
        self.assertEqual(self.take_back(redo=True), '')
        self.his.write_text('---\nid: s-7k2m9q4w1e\n---\n\nSee photos/1962/letter.jpg.\n', encoding='utf-8')
        self.assert_it_waits_for('photos/1962/letter.jpg')

    def test_a_note_of_his_is_no_record(self):
        self.file_it()
        self.his.write_text('See photos/1962/letter.jpg.\n', encoding='utf-8')
        done = undo.run_undo(self.root, 1)
        self.assertIn('sources/letter.md still names photos/1962/letter.jpg, and stays as it is.',
                      [message.text for message in done.messages])
        self.his.unlink()
        self.assertEqual(self.look(), self.before)

    def test_a_record_from_before_is_no_obstacle(self):
        self.his.write_text('It should be in photos/1962/letter.jpg\n', encoding='utf-8')
        os.utime(self.his, (1e9, 1e9))
        self.before = self.look()
        self.file_it()
        self.assert_undone_and_redone()

    def test_a_photo_that_has_not_moved_is_no_obstacle(self):
        with self.command():
            self.photo.write_bytes(b'with a caption')
        self.his.write_text('See photos/1962/wedding.jpg.\n', encoding='utf-8')
        self.assertEqual(self.take_back(), '')
        self.his.unlink()
        self.assertEqual(self.look(), self.before)

    def test_nothing_is_kept_of_a_command_that_only_makes_ids(self):
        with self.command('id', 'mint'):
            _lib.mint_ids('S', 3, self.root)
        self.assertEqual(self.numbers(), [])


class TestHeMovedThePhotoHeFiled(Since):
    """He drags it to a folder of its own, as the help tells him to. An undo
    would leave it there, with the ID of a record that is gone."""

    def setUp(self) -> None:
        super().setUp()
        self.scan = self.root / 'inbox' / 'porch.jpg'
        self.parked = self.root / 'inbox' / 'processed' / 'porch.jpg'
        self.filed = self.photos / '_from-archive' / 'porch.jpg'
        for path in (self.parked, self.filed):
            path.parent.mkdir(parents=True)
        shutil.copy2(self.photo, self.scan)   # he has one that is the same
        time.sleep(0.1)
        self.before = self.look()

    def file_it(self, *, words: bool = True, to: Path | None = None) -> None:
        """As `fha process` does: a photo, or a document (without `words`)."""
        filed = to or self.filed
        with self.command('process', 'inbox/porch.jpg'):
            [self.sid] = _lib.mint_ids('S', 1, self.root)
            shutil.copy2(self.scan, filed)
            self.scan.rename(self.parked)
            if words:
                with _lib.outside_write(filed), undo_log._recorder._ours():
                    filed.write_bytes(f'<rdf:li>SOURCE: {self.sid}</rdf:li>'.encode() + self.photo.read_bytes())
            (self.root / 'sources' / f'porch_{self.sid}.md').write_text(
                f'id: {self.sid}\nfiles:\n- file: photos/_from-archive/{filed.name}\n', encoding='utf-8')

    def he_moves_it(self, name: str) -> Path:
        self.filed.rename(there := self.photos / name)
        return there

    def said_of_it(self, name: str, step: str) -> None:
        self.assert_refused(f'  photos/_from-archive/porch.jpg  (it is photos/{name} now)\n',
                            f'  1. {step}\n  2. Run this again.\n')

    def test_to_another_folder_or_with_another_name(self):
        for name in ('1962/porch.jpg', 'the porch.jpg'):
            with self.subTest(name):
                self.file_it()
                there = self.he_moves_it(name)
                self.said_of_it(name, f'Move photos/{name} back to where it was.')
                there.rename(self.filed)
                self.assert_undone_and_redone()
            self.start_again()

    def test_nothing_says_that_it_is_the_one(self):
        """No ID is in it. He may have had it before, so it stays, and he hears
        that it is the same."""
        for name in ('the porch.jpg', '1962/porch.jpg'):
            with self.subTest(name):
                self.file_it(words=False)
                there = self.he_moves_it(name)
                said = f'photos/_from-archive/porch.jpg (photos/{name} is the same)'
                self.assertIn(said, str(undo.plan_undo(self.root, 1).data['what']))
                done = undo.run_undo(self.root, 1)
                self.assertTrue(done.ok, done.messages)
                self.assertIn(f'fha does not find {said} any more: if you moved it, it stays where it is now. Every other ',
                              done.messages[0].text)
                there.unlink()
                self.assertEqual(self.look(), self.before)
            self.start_again()

    def test_a_photo_that_he_had_in_his_library(self):
        """That has the same name, and no record names it. It is not the one he
        has deleted, and to move it would take it out of his library."""
        for words in (True, False):
            with self.subTest(words=words):
                shutil.copy2(self.photo, older := self.photos / '1962' / 'porch.jpg')
                self.before = self.look()
                self.file_it(words=words)
                self.parked.unlink()
                self.assert_refused('  inbox/processed/porch.jpg  (deleted or moved)\n'
                                    '    the same file is at photos/1962/porch.jpg\n',
                                    '\n  1. Copy photos/1962/porch.jpg to inbox/processed/porch.jpg.\n  2. Run this again.\n')
                shutil.copy2(older, self.parked)
                self.assertEqual(self.take_back(), '')
                self.assertEqual(self.look(), self.before)
            self.start_again()

    def test_a_scan_that_he_had_filed_before(self):
        """With the ID of that record in its name. The one that is filed there
        stays, and a copy of it takes the place of the one that is gone."""
        older = self.root / 'documents' / 'letter_s-7k2m9q4w1e.pdf'
        older.parent.mkdir()
        shutil.copy2(self.photo, older)
        (self.root / 'sources' / 'letter.md').write_text(f'files:\n- file: documents/{older.name}\n', encoding='utf-8')
        shutil.copy2(self.photo, self.root / 'inbox' / older.name)
        self.before = self.look()
        with self.command('process', f'inbox/{older.name}'):
            (self.root / 'inbox' / older.name).rename(parked := self.parked.with_name(older.name))
        parked.unlink()
        self.assert_refused(f'  inbox/processed/{older.name}  (deleted or moved)\n    the same file is at '
                            f'documents/{older.name}\n',
                            f'\n  1. Copy documents/{older.name} to inbox/processed/{older.name}.\n  2. Run this again.\n')
        shutil.copy2(older, parked)
        self.assertEqual(self.take_back(), '')
        self.assertEqual(self.look(), self.before)

    def test_a_whole_folder_of_them(self):
        """He reads thirty names, and then how many more there are."""
        with self.command():
            for n in range(33):
                (self.filed.parent / f'{n}.jpg').write_bytes(f'photo {n}'.encode())
        self.filed.parent.rename(self.photos / '1963')
        said = self.assert_refused('  photos/_from-archive/7.jpg  (it is photos/1963/7.jpg now)\n', '\n  and 3 more\n',
                                   '\nTo have it taken back all the same:\n  1. Move ', ' and 30 more back to where '
                                   'they were.\n  2. Run this again.\n')
        self.assertEqual(said.count(' now)'), 30)
        (self.photos / '1963').rename(self.filed.parent)
        self.assert_undone_and_redone()

    def test_a_big_scan_that_only_moved(self):
        """That is known by its size and date (`_COMPARE_MOVED_BYTES`)."""
        self.scan.unlink()
        self.before = self.look()
        with self.command():
            self.photo.rename(self.photos / 'moved.jpg')
        for name in ('1962/moved.jpg', '1962/the wedding.jpg'):
            (self.photos / 'moved.jpg').rename(self.photos / name)
            self.assert_refused(f'  photos/moved.jpg  (deleted or moved)\n    the same file is at photos/{name}\n'
                                '    no earlier copy of it is kept, ',
                                f'  1. Copy photos/{name} to photos/moved.jpg.\n  2. Run this again.\n')
            (self.photos / name).rename(self.photos / 'moved.jpg')
        self.assert_undone_and_redone()

    def test_and_another_program_wrote_a_caption_in_it(self):
        self.file_it()
        there = self.he_moves_it('1962/porch.jpg')
        there.write_bytes(there.read_bytes() + b'The porch in summer')
        self.said_of_it('1962/porch.jpg', 'Move photos/1962/porch.jpg out of the archive, to your desktop for '
                                          'instance.')
        there.rename(self.elsewhere / 'porch.jpg')
        self.assertEqual(self.take_back(), '')
        self.assertEqual({**self.look(), 'elsewhere': {}}, {**self.before, 'elsewhere': {}})

    def assert_he_deleted_it(self, n: int = 1) -> None:
        self.filed.unlink()
        said = [heading for heading, _names in undo.plan_undo(self.root, n).data['what']]
        self.assertIn('Leave these out, because fha does not find them any more', ' '.join(said))

    def test_another_photo_is_not_taken_for_it(self):
        """One with that name, and one that he had before with the same in it."""
        for words in (True, False):
            with self.subTest(words=words):
                (self.photos / '1962' / 'porch.jpg').write_bytes(b'the porch of the neighbors')
                self.before = self.look()
                self.file_it(words=words)
                self.assert_he_deleted_it()
                self.assertEqual(self.take_back(), '')
                self.assertEqual(self.look(), self.before)
            self.start_again()

    def test_nor_is_one_that_he_has_filed_since(self):
        """He took the first filing back by hand, and then did it again."""
        self.file_it(words=False)
        (self.root / 'sources' / f'porch_{self.sid}.md').unlink()
        self.parked.rename(self.scan)
        self.file_it(words=False, to=self.photos / '_from-archive' / 'the porch.jpg')
        self.assert_he_deleted_it()


class TestHeSavesAFileJustThen(Since):
    """In his editor, when `fha undo` has looked at every file and has begun to
    put them back. It looks at each one again before it touches that."""

    def assert_left_alone(self, command, his: Path) -> None:
        """The undo stops there. What it has done before that is put back, and
        his words are in the file."""
        first, other = self.root / 'people' / 'a.md', self.root / 'people' / 'c.md'
        other.write_text('Calvin\n', encoding='utf-8')
        with self.command():
            first.rename(first.with_name('aa.md'))
            other.write_text('Calvin Hartley\n', encoding='utf-8')
            command()
        now = {}

        def he_saves(_plan) -> None:
            his.write_text('his own words', encoding='utf-8')
            now.update(self.look())
        with mock.patch.object(undo, '_refuse_open_files', he_saves):
            result = undo.run_undo(self.root, 1)
        self.assertRegex(result.messages[0].text, f'{his.name} has just changed. Nothing has been taken back: '
                                                  'every file is as it was when you started.$')
        self.assertEqual(self.look(), now)

    def test_one_that_the_command_wrote(self):
        self.assert_left_alone(lambda: self.census.write_text('the new text', encoding='utf-8'), self.census)

    def test_one_that_it_made(self):
        letter = self.root / 'sources' / 'letter.md'
        self.assert_left_alone(lambda: letter.write_text('a letter', encoding='utf-8'), letter)

    def test_a_new_one_with_the_name_of_one_that_it_deleted(self):
        self.assert_left_alone(self.census.unlink, self.census)

    def test_one_that_it_moved(self):
        moved = self.census.with_name('1880.md')
        self.assert_left_alone(lambda: self.census.rename(moved), moved)

    def test_a_new_one_in_the_old_place_of_that(self):
        self.assert_left_alone(lambda: self.census.rename(self.census.with_name('1880.md')), self.census)

    def test_one_that_it_only_gave_another_date(self):
        self.assert_left_alone(lambda: os.utime(self.census, (1e9, 1e9)), self.census)


class TestInACopyOfTheArchive(Since):
    """He has a copy of his archive in another folder, its history included.
    The photos are on another drive, and both archives use them there."""

    def copy_it(self) -> None:
        self.first, self.root = self.root, self.top / 'copy'
        shutil.copytree(self.first, self.root)

    def in_the_first(self) -> dict:
        self.first, self.root = self.root, self.first
        try:
            return self.look()['archive']
        finally:
            self.first, self.root = self.root, self.first

    def test_records_go_back_in_the_copy_alone(self):
        with self.command():
            (self.root / 'people').rename(self.root / 'folk')
            self.census.unlink()
        self.copy_it()
        now = self.in_the_first()
        self.assert_undone_and_redone()
        self.assertEqual(self.in_the_first(), now)

    def test_photos_that_both_use_stay_for_the_first(self):
        with self.command():
            self.photo.rename(self.photos / 'wedding.jpg')
        self.copy_it()
        self.assert_refused(
            f' was made in another copy of this archive, which is still there: {self.first}.',
            'It changed files that lie outside both (photos/1962/wedding.jpg, photos/wedding.jpg), so '
            'taking it back here would change them for that copy too. Do it there instead.')
        self.first.rename(self.top / 'not used any more')
        self.assert_undone_and_redone()

    def test_so_does_one_that_was_taken_back_in_the_first(self):
        with self.command():
            self.photo.rename(self.photos / 'wedding.jpg')
        self.assertEqual(self.take_back(), '')
        self.copy_it()
        now = self.look()
        self.assertIn('so making it again here would change them', self.take_back(redo=True))
        self.assertEqual(self.look(), now)

    def test_so_does_an_undo_that_was_cut_off_in_the_first(self):
        with self.command():
            self.photo.rename(self.photos / 'wedding.jpg')
            self.census.unlink()
        move = undo._move
        with self.the_computer_goes_off(early=True) as now, mock.patch.object(
                undo, '_move', lambda *paths: (move(*paths), now())):
            undo.run_undo(self.root, 1)
        self.copy_it()
        before = self.look()
        self.assertNotIn('./wedding.jpg', before['photos'])      # that was back already
        for do in (undo.plan_undo, undo.run_undo):
            self.assertIn('Do it there instead.', do(self.root, 1).messages[0].text)
            self.assertEqual(self.look(), before)

    def test_so_does_the_folder_a_scan_was_moved_in_from(self):
        scan = self.elsewhere / 'scan.pdf'
        scan.write_bytes(b'%PDF')
        with self.command():
            shutil.move(scan, self.root / 'sources' / 'census.pdf')
        self.copy_it()
        self.assert_refused(f'files that lie outside both ({scan})')

    def test_a_copy_with_photos_of_its_own(self):
        with self.command():
            self.photo.rename(self.photos / 'wedding.jpg')
        self.copy_it()
        now = self.look()['photos']
        shutil.copytree(self.photos, self.top / 'more photos')
        settings = self.root / 'fha.yaml'
        settings.write_text(settings.read_text(encoding='utf-8').replace(
            self.photos.as_posix(), (self.top / 'more photos').as_posix()), encoding='utf-8')
        self.assertEqual(self.take_back(), '')
        self.assertEqual(self.look()['photos'], now)
        self.assertTrue((self.top / 'more photos' / '1962' / 'wedding.jpg').exists())

    def test_what_a_killed_command_was_at_is_looked_for_in_the_copy(self):
        """The first one is gone, and so is every path in it."""
        copy = self.root / 'people' / 'census.md'
        self.killed_at(lambda: shutil.copyfile(self.census, copy))
        copy.write_bytes(b'cens')
        os.utime(copy, (1e9, 1e9))
        self.copy_it()
        shutil.rmtree(self.first)
        self.assert_undone_and_redone()


class TestReadOnlyFiles(Since):
    def set_read_only(self, path: Path, on: bool = True) -> None:
        path.chmod(0o444 if on else 0o666)

    def test_one_that_the_command_unlocked_and_wrote_into(self):
        """As the tools do with a photo from a CD. It is locked again."""
        for at_the_end in (False, True):
            self.set_read_only(self.census)
            self.before = self.look()
            with (self.the_computer_goes_off() if at_the_end else contextlib.nullcontext(lambda: None)) as now:
                with self.command():
                    self.set_read_only(self.census, False)
                    self.census.write_text('new', encoding='utf-8')
                    now()
                    self.set_read_only(self.census)
                    (self.root / 'people' / 'a.md').unlink()
            with self.subTest(killed=at_the_end):
                self.assert_undone_and_redone()
            self.set_read_only(self.census, False)
            self.start_again()

    def test_one_that_he_locked_since(self):
        with self.command():
            self.census.write_text('new', encoding='utf-8')
        self.set_read_only(self.census)
        self.addCleanup(self.set_read_only, self.census, False)
        self.assert_refused('  sources/census.md  (marked read-only)\n')
        self.set_read_only(self.census, False)
        self.assert_undone_and_redone()

    def test_the_history_itself(self):
        """The whole archive was copied back from a CD, say."""
        self.killed_at(lambda: self.census.write_text('new', encoding='utf-8'))
        for redo in (False, True, False):
            for path in self.log.parent.iterdir():
                self.set_read_only(path)
            self.assertEqual(self.take_back(redo=redo), '')
        self.assertEqual(self.look(), self.before)
        for path in self.log.parent.iterdir():
            self.set_read_only(path)
        with mock.patch.object(undo_log, 'KEEP_BYTES', 10), self.command():
            (self.root / 'people' / 'a.md').unlink()
        self.assertEqual([p.name for p in self.log.parent.iterdir()], ['000002.change'])


class TestKeptBytesThatAreDamaged(Since):
    """A power cut can leave zeros where the earlier text of a file was. That
    never goes into a record or a photo."""

    def damage(self, what: bytes) -> None:
        """Some of the bytes that were kept read as zeros now."""
        log = self.log.read_bytes()
        self.assertEqual(log.count(what), 1)
        self.log.write_bytes(log.replace(what, bytes(len(what))))

    def test_a_record_and_a_photo(self):
        photo = self.photo.read_bytes()
        for path, data in ((self.census, b'census\n'), (self.photo, photo[5000:9000])):
            with self.subTest(path.name):
                self.census.write_bytes(b'census\n')
                self.photo.write_bytes(photo)
                with self.command():
                    (self.root / 'people' / 'a.md').write_text('new', encoding='utf-8')
                    path.unlink()
                now = self.look()
                self.damage(data)
                said = undo.run_undo(self.root, 1).messages[0].text
                self.assertRegex(said, 'did not come out as it was|is damaged')
                self.assertIn('Nothing has been taken back: every file is as it was', said)
                self.assertEqual(self.look(), now)
            shutil.rmtree(self.root / '.cache')


class TestLeftovers(Since):
    """Whatever lies in `.cache/undo`, the next command does its work, and that
    can be taken back."""

    def assert_a_command_is_kept(self) -> None:
        with self.command() as kept:
            self.census.write_text('new', encoding='utf-8')
        self.assertIsNone(kept.notice)
        n = self.numbers()[-1]
        self.assertTrue(undo.run_list(self.root).ok)
        self.assert_undone_and_redone(n)

    def test_the_log_of_a_command_that_was_killed(self):
        self.killed_at(lambda: self.census.write_text('new', encoding='utf-8'))
        self.before = self.look()
        self.assert_a_command_is_kept()
        self.assertEqual(self.numbers(), [1, 2])

    def test_older_ones_that_would_not_go(self):
        for trouble in (OSError('the drive did not answer'), ValueError('what is that?')):
            with self.subTest(trouble), mock.patch.object(undo_log, '_tidy', side_effect=trouble):
                self.assert_a_command_is_kept()
            self.start_again()

    def test_no_folder_can_be_made(self):
        """Then his command goes on, and says once that this one cannot be
        taken back."""
        (self.root / '.cache').mkdir()
        (self.root / '.cache' / 'undo').write_text('a file', encoding='utf-8')
        with self.command() as kept:
            self.census.write_text('new', encoding='utf-8')
            (self.root / 'people' / 'a.md').unlink()
        self.assertEqual(self.census.read_text(encoding='utf-8'), 'new')
        self.assertIn('This change cannot be taken back with `fha undo`, because', kept.notice)
        self.assertIn('There is nothing to take back', self.take_back(None))


if __name__ == '__main__':
    unittest.main()
