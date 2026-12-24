"""A file that two records list stays on both when `fha process` moves it
(TOOLING §6, "A file that another record lists too").

One DNA inventory covers several kits, one census page shows two households, so
SPEC §12.1 lets two records list one file. Every command here moves or renames
such a file for the one record, and the other has to say where it is now. A
kill or a disk that fails part way leaves both and the file agreeing.

No exiftool is run: keywords are played as in tests/test_filing_cut_short.py.
"""
import contextlib
import io
import itertools
import os
import random
import re
import sqlite3
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT))

import _lib
import index
import process
import undo_log
from _lib import EXIT_CLEAN, EXIT_ERRORS, EXIT_FAILURE, EXIT_WARNINGS, read_record
from tests.test_filing_cut_short import CutShortBase
from tests.test_loose_files import _png
from tests.test_undo_random import Trouble, photograph

ONE, OTHER, THIRD = 's-1a2b3c4d5e', 's-2b3c4d5e6f', 's-3c4d5e6f7g'
SCAN = f'documents/census/hartley_{ONE}.png'
MOVED = 'photos/Trip/page.png'
NO_WORDS = SCAN[:-4] + '.txt'        # a scan that nothing is written into


class SharedBase(CutShortBase):
    def write_record(self, name, files, *, kind='census', extra='', newline='\n', claims=''):
        text = (f'---\nid: {name.rpartition("_")[2]}\ntitle: {name}\nsource_type: {kind}\n{extra}people: []\n'
                f'files:\n{files}created: 2026-07-01\n---\n\n## Claims\n```yaml\n{claims}```\n\n## Notes\nMine.\n')
        return self.file(f'sources/{kind}/{name}.md', text.replace('\n', newline).encode())

    def two_records(self, spelled=SCAN, *, scan=SCAN, **options):
        self.file(scan, _png(1))
        self.a = self.write_record(f'hartley_{ONE}', f'  - file: {scan}\n    original_filename: page{scan[-4:]}\n')
        self.b = self.write_record(f'bradford_{OTHER}', f'  - file: {spelled}  # the same page\n    role: page-2\n',
                                   extra='restricted: true\n', **options)

    def refile(self, *argv, trouble=contextlib.nullcontext()):
        """`fha process refile`, remembered for `fha undo`."""
        words = ['refile', *(argv or (ONE, '--to', 'photos', '--dest', 'Trip'))]
        code, out, err = None, io.StringIO(), io.StringIO()
        with (trouble, undo_log.recording(['process', *words], archive_root=self.archive, quiet=True) as kept,
              contextlib.redirect_stdout(out), contextlib.redirect_stderr(err)):
            code = process._standalone_main([*words, '--root', str(self.archive)])
            kept.failed = code == EXIT_FAILURE
        return code, out.getvalue(), err.getvalue()

    def lists(self, record):
        return [entry['file'] for entry in read_record(record)['meta']['files']]

    def assert_agree(self):
        """Each file a record lists is there."""
        for record in self.records():
            for file in self.lists(record):
                self.assertTrue((self.archive / file).is_file(), f'{record.name}: {file}')


class Refile(SharedBase):
    def test_both_records_say_where_it_is(self):
        self.two_records()
        before = self.b.read_bytes()
        code, out, _err = self.refile(ONE, '--to', 'photos', '--dest', 'Trip', '--dry-run')
        self.assertEqual((code, self.b.read_bytes()), (EXIT_CLEAN, before))
        self.assertIn(f'sources/census/bradford_{OTHER}.md too', out)
        code, out, err = self.refile()
        self.assertEqual(code, EXIT_CLEAN, err)
        self.assertEqual((self.lists(self.a), self.lists(self.b)), ([MOVED], [MOVED]))
        self.assertIn(f'sources/census/bradford_{OTHER}.md too', out)
        self.assertEqual(self.b.read_bytes(), before.replace(SCAN.encode(), MOVED.encode()))
        self.assert_agree()

    def test_however_the_other_one_spells_it(self):
        for spelled in (SCAN.replace('/', '\\'), SCAN.replace('census', 'Census'), f'"{SCAN}"',
                        SCAN.replace('documents/', './documents//')):
            with self.subTest(spelled=spelled):
                self.start_again()
                self.two_records(spelled)
                self.assertEqual(self.refile()[0], EXIT_CLEAN)
                self.assertEqual(self.lists(self.b), [MOVED])

    def test_windows_line_ends_and_obsidian_links(self):
        self.file('fha.yaml', b'roots:\n  photos: photos\n  documents: documents\nlinks: obsidian\n')
        self.two_records(newline='\r\n')
        before = self.b.read_bytes()
        self.assertEqual(self.refile()[0], EXIT_CLEAN)
        self.assertEqual(self.b.read_bytes(), before.replace(SCAN.encode(), MOVED.encode()))

    def test_out_of_the_photo_library_and_with_a_new_type(self):
        self.two_records()
        self.refile()
        code, _out, err = self.refile(ONE, '--to', 'documents', '--type', 'letter', '--yes')
        self.assertEqual(code, EXIT_CLEAN, err)
        self.assertEqual(self.lists(self.b), [f'documents/letter/hartley_{ONE}.png'])
        self.assert_agree()

    def test_a_file_whose_name_only_looks_the_same(self):
        self.two_records(SCAN.replace('hartley', 'Hartley'))
        other = self.archive / SCAN.replace('hartley', 'Hartley')
        if other.exists():
            self.skipTest('this drive does not tell capitals apart')
        other.write_bytes(_png(2))
        self.assertEqual(self.refile()[0], EXIT_CLEAN)
        self.assertEqual(self.lists(self.b), [SCAN.replace('hartley', 'Hartley')])

    def test_one_that_cannot_be_changed_stops_it_before_anything_moves(self):
        files = f'  - file: {SCAN}\n'
        for why, make in {
            'not text': lambda: self.b.write_bytes(self.b.read_bytes() + b'\xff'),
            'broken header': lambda: self.b.write_bytes(self.b.read_bytes().replace(b'people: []', b'people: [')),
            'twice': lambda: self.write_record(f'bradford_{OTHER}', files * 2),
            'on one line': lambda: self.b.write_bytes(re.sub(
                rb'files:\n.*\n.*\n', f'files: [{{file: {SCAN}}}]\n'.encode(), self.b.read_bytes())),
        }.items():
            with self.subTest(why=why):
                self.start_again()
                self.two_records()
                make()
                before = photograph(self.archive)
                for more in ((), ('--dry-run',)):
                    code, _out, err = self.refile(ONE, '--to', 'photos', '--dest', 'Trip', *more)
                    self.assertEqual(code, EXIT_FAILURE)
                    self.assertIn(f'sources/census/bradford_{OTHER}.md', err)
                    self.assertEqual(photograph(self.archive), before)

    def test_a_read_only_one_stops_it_too(self):
        self.two_records()
        before = photograph(self.archive)
        with mock.patch.object(process, '_refuse_unwritable_target', side_effect=PermissionError('read-only')):
            code, _out, err = self.refile()
        self.assertEqual((code, photograph(self.archive)), (EXIT_FAILURE, before))
        self.assertIn(f'bradford_{OTHER}.md', err)

    def test_one_that_cannot_be_opened_stops_it_too(self):
        self.two_records()
        before, real = photograph(self.archive), Path.read_bytes

        def read(path):
            if path == self.b:
                raise PermissionError('another program has it open')
            return real(path)
        with mock.patch.object(Path, 'read_bytes', read):
            code, _out, err = self.refile()
        self.assertEqual((code, photograph(self.archive)), (EXIT_FAILURE, before))
        self.assertIn(f'bradford_{OTHER}.md', err)

    def test_one_whose_claims_would_not_survive_stops_it_too(self):
        self.two_records()
        before, real = photograph(self.archive), _lib.claims_edit_problem

        def problem(text, *args, **kwargs):
            return 'broken' if MOVED in text and OTHER in text else real(text, *args, **kwargs)
        with mock.patch.object(process, 'claims_edit_problem', problem):
            code, _out, err = self.refile()
        self.assertEqual((code, photograph(self.archive)), (EXIT_FAILURE, before))
        self.assertIn(f'bradford_{OTHER}.md', err)

    def test_the_disk_fails_at_any_moment(self):
        """Once: the command puts everything back, or it was done already."""
        for at in itertools.count(1):
            self.start_again()
            self.two_records(NO_WORDS, scan=NO_WORDS)
            before = self.held()
            trouble = Trouble('error', random.Random(at), at)
            trouble.left = 1
            code, _out, err = self.refile(trouble=trouble)
            if not trouble.came:
                break
            with self.subTest(at=at, doing=trouble.last):
                self.assert_agree()
                self.assertEqual(self.lists(self.a), self.lists(self.b), err)
                if code != EXIT_CLEAN:
                    self.assertEqual(self.held(), before)
        self.assertGreater(at, 5)

    def test_the_file_cannot_go_back(self):
        """Then it stays at its new place, and both records say so."""
        self.two_records()
        self.third = self.write_record(f'mill_{THIRD}', f'  - file: {SCAN}\n')
        real_move, real_write, moves, writes = process._move_file, process.write_text_exact_atomic, [], []

        def move(src, dest):
            moves.append(dest)
            if len(moves) > 1:
                raise OSError('the drive is gone')
            real_move(src, dest)

        def write(path, text):
            writes.append(path)
            if len(writes) == 3:
                raise OSError('the disk is full')
            real_write(path, text)
        with mock.patch.object(process, '_move_file', move), mock.patch.object(process, 'write_text_exact_atomic', write):
            code, _out, _err = self.refile()
        self.assertEqual(code, EXIT_FAILURE)
        self.assertEqual([self.lists(r) for r in (self.a, self.b, self.third)], [[MOVED]] * 3)
        self.assert_agree()

    def test_another_record_cannot_be_put_back(self):
        self.two_records()
        self.third = self.write_record(f'mill_{THIRD}', f'  - file: {SCAN}\n')
        real, writes = process.write_text_exact_atomic, []

        def write(path, text):
            writes.append(path)
            if len(writes) in (3, 5):       # the third record, and then the second one on the way back
                raise OSError('the disk is full')
            real(path, text)
        with mock.patch.object(process, 'write_text_exact_atomic', write):
            code, _out, err = self.refile()
        self.assertEqual(code, EXIT_FAILURE)
        self.assertIn('put back the files: line of sources/', err)
        self.assertNotIn('Nothing was left changed', err)

    def test_it_is_killed_at_any_moment_and_undone(self):
        for at in itertools.count(1):
            self.start_again()
            self.two_records(NO_WORDS, scan=NO_WORDS)
            before = photograph(self.archive)
            trouble = Trouble('off', random.Random(at), at)
            trouble.early, trouble.in_the_log, trouble.cuts = at % 2 == 0, False, False
            self.refile(trouble=trouble)
            if not trouble.came:
                break
            with self.subTest(at=at, doing=trouble.last):
                if photograph(self.archive) != before:
                    self.assertEqual(self.undo()[0], EXIT_CLEAN)
                self.assertEqual(photograph(self.archive), before)
        self.assertGreater(at, 5)
        self.assertNotEqual(photograph(self.archive), before)
        code, said = self.undo()
        self.assertEqual((code, photograph(self.archive)), (EXIT_CLEAN, before), said)


class TheOtherMoves(SharedBase):
    """A filed file that `--more`, a filing by name, a pile or a folder renames."""

    LOOSE = 'documents/Trip/page.txt'

    def listed_by_hand(self, name=LOOSE):
        self.file(name, b'a page')
        return self.write_record(f'bradford_{OTHER}', f'  - file: {name}\n')

    def test_more(self):
        self.two_records()
        b = self.listed_by_hand()
        argv = [ONE, '--more', self.LOOSE, 'transcript']
        before = photograph(self.archive)
        code, out, err = self.run_cli(*argv, '--dry-run')
        self.assertIn(f'bradford_{OTHER}.md too', out, err)
        self.assertEqual(photograph(self.archive), before)
        code, out, err = self.run_cli(*argv)
        self.assertEqual(code, EXIT_CLEAN, err)
        self.assertEqual(self.lists(b), self.lists(self.a)[1:])
        self.assert_agree()
        self.assertEqual((self.undo()[0], photograph(self.archive)), (EXIT_CLEAN, before))

    def test_a_document_that_a_record_lists_by_hand_is_not_filed_again(self):
        """Its name has no id, so only the record says so, copy or no copy."""
        for copy in (False, True):
            for names in ([self.LOOSE], [str(self.archive / self.LOOSE)]):
                for more in ([], ['--dry-run']):
                    with self.subTest(copy=copy, names=names, more=more):
                        self.start_again()
                        self.listed_by_hand()
                        if copy:
                            self.file('documents/Trip/copy.txt', b'a page')
                        names = [self.LOOSE] if names == [self.LOOSE] else [str(self.archive / self.LOOSE)]
                        before = photograph(self.archive)
                        code, out, err = self.run_cli(*names, *more)
                        self.assertEqual((code, photograph(self.archive)), (EXIT_ERRORS, before), out + err)
                        self.assertIn(f'it is listed in sources/census/bradford_{OTHER}.md', err)
                        self.assertEqual('there is nothing to file' in out, copy)

    def test_a_photo_that_a_record_lists_by_hand_is_not_filed_again(self):
        self.listed_by_hand('photos/Trip/farm.png')
        before = photograph(self.archive)
        for names in (['photos/Trip/farm.png'], ['photos/Trip/*', '--yes']):
            code, out, err = self.run_cli(*names)
            self.assertEqual((code, photograph(self.archive)), (EXIT_ERRORS, before))
            self.assertIn(f'it is listed in sources/census/bradford_{OTHER}.md', out + err)

    def test_a_pile_leaves_such_a_file_and_files_the_others(self):
        b = self.listed_by_hand()
        self.file('documents/loose/copy.txt', b'a page')
        self.file('documents/Trip/two.txt', b'two')
        for more, count in ((['--dry-run'], 1), (['--yes'], 2)):
            code, out, err = self.run_cli('documents/Trip/*', *more)
            self.assertEqual((code, len(self.records())), (EXIT_WARNINGS, count), out + err)
            left = out.split('Left where it is')[1]
            self.assertIn(self.LOOSE, left)
            self.assertIn(f'it is listed in sources/census/bradford_{OTHER}.md', left)
            self.assertNotIn('copy.txt', out)
        self.assertEqual(self.lists(b), [self.LOOSE])
        self.assert_agree()

    def test_a_file_that_kept_the_id_of_a_lost_source(self):
        """It is filed again under that id, and the other record follows it."""
        name = f'documents/page_{THIRD}.txt'
        b = self.listed_by_hand(name)
        code, out, err = self.run_cli(name, '--type', 'letter')
        self.assertEqual(code, EXIT_CLEAN, out + err)
        self.assertEqual(self.lists(b), [f'documents/letter/page_{THIRD}.txt'])
        self.assert_agree()

    def test_a_folder_filed_where_it_lies(self):
        names = [f'documents/Trip/{name}.txt' for name in ('one', 'two')]
        for name in names:
            self.file(name, name.encode())
        self.file('documents/Trip/notes.md', b'---\ntitle: The trip\nsource_type: letter\n---\nMine.\n')
        b = self.write_record(f'bradford_{OTHER}', ''.join(f'  - file: {name}\n' for name in names))
        before = photograph(self.archive)
        code, out, err = self.run_cli('documents/Trip')
        self.assertEqual(code, EXIT_CLEAN, out + err)
        self.assertFalse(set(self.lists(b)) & set(names))
        self.assert_agree()
        self.assertEqual((self.undo()[0], photograph(self.archive)), (EXIT_CLEAN, before))

    def test_a_folder_that_joins_a_record_that_lists_its_file(self):
        self.next_image()
        (self.archive / 'inbox/next').rename(self.archive / 'documents/next')
        [record] = self.records()
        record.write_bytes(record.read_bytes().replace(
            b'files:\n', b'files:\n  - file: documents/next/data.json\n    role: page-2\n'))
        before = photograph(self.archive)
        code, _out, err = self.run_cli('documents/next')
        self.assertEqual((code, photograph(self.archive)), (EXIT_ERRORS, before))
        self.assertIn('lists a file of next already', err)

    def test_a_pile_asks_again_when_another_command_had_its_turn(self):
        """He lists the second file on a record while the first is being filed."""
        for name in ('one', 'two'):
            self.file(f'documents/Trip/{name}.txt', name.encode())
        turns, real = [0], process.between_two_parts

        def others(stopping):
            if len(self.records()) == 1 and not turns[0]:
                self.b = self.write_record(f'bradford_{OTHER}', '  - file: documents/Trip/two.txt\n')
                turns[0] = 1
            return real(stopping)
        with (mock.patch.object(process, 'between_two_parts', others),
              mock.patch.object(process, 'turns_had', lambda: turns[0])):
            code, out, err = self.run_cli('documents/Trip/*', '--yes')
        self.assertEqual((code, turns), (EXIT_ERRORS, [1]), out + err)
        self.assertIn('documents/Trip/two.txt has a source already', out)
        self.assertEqual((len(self.records()), self.lists(self.b)), (2, ['documents/Trip/two.txt']))
        self.assert_agree()

    def test_a_pile_asks_the_records_once(self):
        for name in ('one', 'two', 'three'):
            self.file(f'documents/Trip/{name}.txt', name.encode())
        real, asked = process.records_listing, []

        def listing(root, aliases, *args, **kwargs):
            asked.append(sorted(aliases))
            return real(root, aliases, *args, **kwargs)
        with mock.patch.object(process, 'records_listing', listing):
            code, out, err = self.run_cli('documents/Trip/*', '--yes')
        self.assertEqual((code, len(asked)), (EXIT_CLEAN, 1), out + err)


class TypedByHand(SharedBase):
    """A record that he typed himself lists files whose names carry no id."""

    def by_hand(self, *files, sid=ONE):
        for file in files:
            self.file(file, file.encode())
        return self.write_record(f'hartley_{sid}', ''.join(f'  - file: {file}\n' for file in files))

    def test_a_page_is_added_to_it(self):
        main = 'documents/T/one.txt'
        for name in (ONE, main):
            with self.subTest(name=name):
                self.start_again()
                record = self.by_hand(main)
                self.file('inbox/two.txt', b'two')
                self.file('inbox/three.txt', b'three')
                before = photograph(self.archive)
                said = 'one.txt has no id in its name.'
                code, out, err = self.run_cli(name, '--more', 'inbox/two.txt', 'page-2', '--dry-run')
                self.assertEqual((code, photograph(self.archive)), (EXIT_CLEAN, before), err)
                self.assertIn(said, out)
                code, out, err = self.run_cli(name, '--more', 'inbox/two.txt', 'page-2')
                self.assertEqual(code, EXIT_CLEAN, out + err)
                self.assertIn(said, out)
                one_more = photograph(self.archive)
                self.assertEqual(self.run_cli(name, '--more', 'inbox/three.txt', 'page-3')[0], EXIT_CLEAN)
                self.assertEqual(self.lists(record), [
                    main, f'documents/T/hartley-page-2_{ONE}.txt', f'documents/T/hartley-page-3_{ONE}.txt'])
                self.assertEqual((self.archive / main).read_bytes(), main.encode())
                self.assert_agree()
                for then in (one_more, before):
                    self.assertEqual((self.undo()[0], photograph(self.archive)), (EXIT_CLEAN, then))

    def test_a_file_that_is_on_it_already(self):
        self.by_hand('documents/T/a.txt', 'documents/T/b.txt', 'photos/Trip/farm.png')
        text = self.records()[0].read_text(encoding='utf-8')
        for file in ('documents/T/b.txt', 'documents/T/a.txt', 'photos/Trip/farm.png'):
            # (The first one is the main file, which is found where the record says it is.)
            for spelled in (file, *([] if file.endswith('a.txt') else [
                    file.replace('/', '\\'), './' + file.replace('T', 't', 1)])):
                for more in ([], ['--dry-run']):
                    with self.subTest(file=file, spelled=spelled, more=more):
                        self.records()[0].write_text(text.replace(file, spelled), encoding='utf-8')
                        before = photograph(self.archive)
                        code, out, err = self.run_cli(ONE, '--more', file, 'page-2', *more)
                        self.assertEqual((code, photograph(self.archive)), (EXIT_ERRORS, before), out + err)
                        self.assertIn(f'{file} is on this source already: sources/census/hartley_{ONE}.md', err)

    def test_one_with_several_files(self):
        """Any of them names the source, and a new page lies beside the one he named."""
        record = self.by_hand('documents/T/one.txt', 'documents/U/two.txt')
        self.file('inbox/three.txt', b'three')
        code, out, err = self.run_cli('documents/U/two.txt', '--more', 'inbox/three.txt', 'page-3')
        self.assertEqual(code, EXIT_CLEAN, out + err)
        self.assertEqual(Path(self.lists(record)[2]).parent, Path('documents/U'))
        self.assert_agree()

    def test_one_whose_main_file_is_a_photo(self):
        for name in (ONE, 'photos/Trip/farm.png'):
            with self.subTest(name=name):
                self.start_again()
                record = self.by_hand('photos/Trip/farm.png')
                self.file('inbox/farm-back.png', _png(2))
                before = photograph(self.archive)
                code, out, err = self.run_cli(name, '--more', 'inbox/farm-back.png', 'back')
                self.assertEqual(code, EXIT_CLEAN, out + err)
                self.assertEqual(self.lists(record), ['photos/Trip/farm.png', 'photos/Trip/farm-back.png'])
                self.assertEqual((self.undo()[0], photograph(self.archive)), (EXIT_CLEAN, before))

    def test_one_whose_main_file_is_missing(self):
        self.by_hand('documents/T/one.txt')
        (self.archive / 'documents/T/one.txt').unlink()
        self.file('inbox/two.txt', b'two')
        before = photograph(self.archive)
        code, _out, err = self.run_cli(ONE, '--more', 'inbox/two.txt', 'page-2')
        self.assertEqual((code, photograph(self.archive)), (EXIT_ERRORS, before))
        self.assertIn('is not there now', err)

    def test_a_file_on_two_records_needs_the_id(self):
        one, other = (self.by_hand('documents/T/one.txt', sid=sid) for sid in (ONE, OTHER))
        self.file('inbox/two.txt', b'two')
        before = photograph(self.archive)
        code, _out, err = self.run_cli('documents/T/one.txt', '--more', 'inbox/two.txt', 'page-2')
        self.assertEqual((code, photograph(self.archive)), (EXIT_ERRORS, before))
        self.assertIn('more than one record', err)
        self.assertEqual(self.run_cli(OTHER, '--more', 'inbox/two.txt', 'page-2')[0], EXIT_CLEAN)
        self.assertEqual([len(self.lists(record)) for record in (one, other)], [1, 2])

    def test_the_source_he_names_gets_the_page_whatever_id_its_file_carries(self):
        self.two_records()
        self.file('inbox/two.txt', b'two')
        self.assertEqual(self.run_cli(OTHER, '--more', 'inbox/two.txt', 'page-3')[0], EXIT_CLEAN)
        self.assertEqual([len(self.lists(record)) for record in (self.a, self.b)], [1, 2])

    def test_a_set_with_a_photo_that_it_lists(self):
        for name in ('photos/T/p.png', 'inbox/p.png'):
            for answer in ('one', 'separate', None):
                if name.startswith('inbox') and answer == 'separate':
                    continue                    # each is filed by its own name then
                with self.subTest(name=name, answer=answer):
                    self.start_again()
                    self.by_hand('photos/T/p-back.png')
                    self.file(name, _png(1))
                    before = photograph(self.archive)
                    code, out, err = self.run_cli(
                        name, *(['--variants', answer] if answer else []),
                        *(['--dest', 'T'] if name.startswith('inbox') else []))
                    self.assertEqual((code, self.held()), (EXIT_ERRORS, {
                        at: it[0] for at, it in before.items() if it != 'folder'}), out + err)
                    self.assertIn('photos/T/p-back.png has a source already', err)
                    self.assertIn('--more', err)
                    self.assertEqual(self.asked, [])

    def test_a_set_in_a_pile(self):
        """Also when he has another copy of both, which no record lists."""
        for copies in (False, True):
            with self.subTest(copies=copies):
                self.start_again()
                self.by_hand('photos/T/p-back.png')
                self.file('photos/T/p-back.png', _png(2))
                self.file('photos/T/p.png', _png(1))
                self.file('photos/T/q.png', _png(3))
                if copies:
                    self.file('photos/U/p.png', _png(1))
                    self.file('photos/U/p-back.png', _png(2))
                    self.catalog('photos/U/p.png', 'photos/U/p-back.png')
                code, out, err = self.run_cli('photos/T/*', '--variants', 'one', '--yes')
                self.assertEqual((code, len(self.records())), (EXIT_WARNINGS, 2), out + err)
                self.assertIn('photos/T/p-back.png has a source already', out.split('Left where')[1])

    def test_a_pile_does_not_ask_what_a_set_is_that_cannot_be_filed(self):
        self.by_hand('photos/T/p-back.png')
        self.file('photos/T/p.png', _png(1))
        for names in (['photos/T/*'], ['photos/T/p.png', 'photos/T/p-back.png']):
            _code, out, _err = self.run_cli(*names)
            self.assertIn(f'photos/T/p-back.png has a source already: it is listed in sources/census/hartley_{ONE}.md',
                          out)
            self.assertIn('To add p.png to that source, attach it with --more.', out)
            self.assertNotIn('--variants', out)
        # What it says to do works, and so does a source of its own in a pile.
        self.assertEqual(self.run_cli('photos/T/*', '--variants', 'separate', '--dry-run')[0], EXIT_WARNINGS)
        self.assertEqual(self.run_cli(ONE, '--more', 'photos/T/p.png', 'front')[0], EXIT_CLEAN)

    def test_a_copy_that_he_put_on_a_record_by_hand_is_not_offered(self):
        """Nor one with a photo beside it that is on record."""
        for listed, others in ((['photos/T/p.png'], []), (['photos/T/p-back.png'], ['photos/T/p.png'])):
            for names in (['inbox/x/p.png'], ['inbox/x/*']):
                with self.subTest(listed=listed, names=names):
                    self.start_again()
                    self.by_hand(*listed)
                    for name in others or listed:
                        self.file(name, _png(1))
                    self.file('inbox/x/p.png', _png(1))
                    self.catalog(*listed, *others)
                    _code, out, err = self.run_cli(*names, '--dry-run')
                    self.assertIn('which you already have', out)
                    self.assertNotIn('process photos/T', out + err)

    def test_a_folder_with_another_photo_of_the_set_is_not_offered(self):
        self.by_hand('photos/x/p-back.png')
        self.file('photos/_from-archive/p.png', _png(5))
        self.file('inbox/x/p.png', _png(1))
        _code, _out, err = self.run_cli('inbox/x/p.png')
        self.assertIn('--dest x-2 ', err)

    def test_a_photo_chosen_in_a_folder(self):
        self.by_hand('photos/T/p-back.png')
        self.file('photos/T/p.png', _png(1))
        before = photograph(self.archive)
        self.answer = '1'
        code, out, err = self.run_cli('photos/T', '--variants', 'one')
        self.assertEqual((code, photograph(self.archive)), (EXIT_ERRORS, before), out + err)
        self.assertIn('photos/T/p-back.png has a source already', err)
        self.file('photos/T/q.png', _png(3))
        self.answer = 'all'
        code, out, err = self.run_cli('photos/T', '--variants', 'one')
        self.assertEqual((code, len(self.records())), (EXIT_WARNINGS, 2), out + err)

    def test_a_name_that_differs_only_in_capitals(self):
        """The record may be typed so. Where the drive has two such files, it means the other."""
        self.write_record(f'hartley_{ONE}', '  - file: documents/T/Page.txt\n')
        self.file('documents/T/page.txt', b'a page')
        code, _out, err = self.run_cli('documents/T/page.txt')
        self.assertEqual(code, EXIT_ERRORS)
        self.assertIn('has a source already', err)
        if (self.archive / 'documents/T/Page.txt').exists():
            return                              # one file on this drive
        self.file('documents/T/Page.txt', b'another')
        self.assertEqual(self.run_cli('documents/T/page.txt')[0], EXIT_CLEAN)


class WhoListsIt(SharedBase):
    """`_lib.records_listing`: the index says which records to open."""

    def found(self, alias=SCAN):
        return [(record.name, spelled) for record, _alias, spelled in _lib.records_listing(
            self.archive, [alias], self.a)]

    def test_with_an_index_only_the_records_that_may_are_opened(self):
        self.two_records()
        for n in range(4):
            self.write_record(f'other-{n}_s-4d5e6f7g8{n}', f'  - file: documents/census/{n}.txt\n')
        self.make_index()
        opened, real = [], Path.read_bytes
        with mock.patch.object(Path, 'read_bytes', lambda path: opened.append(path.name) or real(path)):
            self.assertEqual(self.found(), [(self.b.name, [SCAN])])
        self.assertEqual([name for name in opened if name.endswith('.md')], [self.b.name])
        # One he has edited since, and one he has made, are opened too.
        late = self.write_record(f'other-1_s-4d5e6f7g81', f'  - file: {SCAN}\n')
        new = self.write_record(f'mill_{THIRD}', f'  - file: {SCAN}\n')
        self.assertEqual(sorted(name for name, _spelled in self.found()), sorted([self.b.name, late.name, new.name]))

    def test_a_record_with_another_size_and_its_old_time_is_opened(self):
        """A drive that counts time in whole seconds, or a program that keeps the old one."""
        self.two_records()
        other = self.write_record('other_s-4d5e6f7g81', '  - file: documents/census/1.txt\n')
        self.make_index()
        then = other.stat()
        self.write_record('other_s-4d5e6f7g81', f'  - file: {SCAN}\n')
        os.utime(other, ns=(then.st_atime_ns, then.st_mtime_ns))
        self.assertNotEqual(other.stat().st_size, then.st_size)
        self.assertEqual(sorted(name for name, _spelled in self.found()), sorted([self.b.name, other.name]))

    def make_index(self):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            index.build_index(self.archive, _lib.load_fha_yaml(self.archive))

    def test_a_path_that_a_yaml_program_wrote(self):
        """Escaped, it follows. Folded over two lines it stops the move."""
        name = f'documents/census/José and the old farm by the river_{ONE}.txt'
        for indexed in (False, True):
            for spelled in ('"' + name.replace('é', r'\xE9') + '"', name.replace(' farm', '\n      farm')):
                with self.subTest(indexed=indexed, spelled=spelled):
                    self.start_again()
                    self.two_records(spelled, scan=name)
                    if indexed:
                        self.make_index()
                    before = photograph(self.archive)
                    code, _out, err = self.refile()
                    if '\n' not in spelled:
                        self.assertEqual((code, self.lists(self.b)), (EXIT_CLEAN, ['photos/Trip/page.txt']), err)
                    else:
                        self.assertEqual((code, photograph(self.archive)), (EXIT_FAILURE, before))
                        self.assertIn(f'bradford_{OTHER}.md', err)
                        self.assertIn('on one line', err)

    def test_a_record_the_index_names_is_read_whatever_its_text_looks_like(self):
        """Even one with a spelling that the look at the text does not know."""
        name = f'documents/census/José_{ONE}.txt'
        self.two_records('"' + name.replace('é', r'\xE9') + '"', scan=name)
        real = re.search
        with mock.patch.object(_lib.re, 'search', lambda pattern, *rest: (
                None if pattern == r'"[^"]*\\' else real(pattern, *rest))):
            self.assertEqual(self.found(name), [])
            self.make_index()
            self.assertEqual(self.found(name), [(self.b.name, [name])])

    def test_an_index_that_other_tools_made_is_not_believed(self):
        self.two_records()
        self.make_index()
        with contextlib.closing(sqlite3.connect(self.archive / '.cache/index.sqlite')) as conn, conn:
            conn.execute('DELETE FROM source_files')
            conn.execute("UPDATE meta SET value = 'others' WHERE key = ?", (_lib.TOOLS_FINGERPRINT_KEY,))
        self.assertEqual(self.found(), [(self.b.name, [SCAN])])

    def test_a_long_look_is_said_before_it_starts(self):
        self.two_records()
        for n in range(_lib._HELD_RECORDS_BEHIND):
            self.write_record(f'other-{n}_s-4d5e6f{n:04}', f'  - file: documents/census/{n}.txt\n')
        # One that waits in the inbox and one in the documents folder join a source with one
        # file of its own, and one is filed that he has already.
        own = f'documents/census/page_{THIRD}.txt'
        self.file(own, b'its own')
        self.write_record(f'page_{THIRD}', f'  - file: {own}\n    is_primary: true\n')
        self.file('inbox/three.txt', b'three')
        self.file('documents/four.txt', b'four')
        self.file('documents/Trip/five.txt', b'five')
        self.file('documents/Trip/again.txt', b'five')
        for argv in (['--more', 'inbox/three.txt', 'transcript'], ['--more', 'documents/four.txt', 'transcript'], None):
            with self.subTest(argv=argv):
                _code, out, err = self.run_cli(*([THIRD, *argv] if argv else ['documents/Trip/five.txt']), '--dry-run')
                self.assertEqual(out.count('Looking through 20'), 1, out + err)
                self.assertIn('fha index', out)
                self.assertIn('Would', out)
        self.assertRegex(self.refile(ONE, '--to', 'photos', '--dest', 'Trip', '--dry-run')[1],
                         r'(?m)^Looking through 20\d source records .*fha index')
        # In a pile too: for what lies in the documents folder, and for the copies he has.
        for name in ('six', 'seven'):
            self.file(f'documents/Trip/{name}.txt', name.encode())
            self.file(f'inbox/{name}.txt', name.encode())
        for names in (['documents/Trip/s*.txt'], ['inbox/s*.txt']):
            with self.subTest(names=names):
                _code, out, err = self.run_cli(*names, '--dry-run')
                self.assertEqual(out.count('Looking through 20'), 1, out + err)
        self.make_index()
        self.assertNotIn('Looking through', self.refile(ONE, '--to', 'photos', '--dest', 'Trip', '--dry-run')[1])

    def test_an_apostrophe_in_a_quoted_path(self):
        self.two_records("'documents/census/O''Brien #2.jpg'")
        self.assertEqual(self.found("documents/census/O'Brien #2.jpg"),
                         [(self.b.name, ["documents/census/O'Brien #2.jpg"])])


if __name__ == '__main__':
    unittest.main()
