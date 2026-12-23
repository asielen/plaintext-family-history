"""`fha process` with many files, ended part way by a closed window, a power cut
or a time limit: the item it was at goes back where it was (TOOLING §6).

Each run here is stopped at one step after another, for every kind of item, and
the whole archive is compared byte by byte. exiftool is played by `InTheFile`,
which keeps the keywords in the file itself, as exiftool does.
"""
import itertools
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT))

import doctor
import process
from _lib import EXIT_CLEAN, EXIT_FAILURE, EXIT_WARNINGS
from tests.test_loose_files import _png
from tests.test_process_batch import BatchBase
from tests.test_process_more_and_people import SID, THOMAS

MARK = b'\nKEYWORDS '


class Cut(BaseException):
    """The power goes: no code of the run comes after it."""


class InTheFile:
    """Keywords in the file's own bytes. Taking one out of a PDF leaves the PDF
    longer than it was, as exiftool does."""

    def read(self, path):
        body, _, words = Path(path).read_bytes().partition(MARK)
        return json.loads(words) if words else []

    def write(self, path, words):
        body = Path(path).read_bytes().partition(MARK)[0]
        if words or Path(path).suffix == '.pdf':
            body += MARK + json.dumps(words).encode()
        Path(path).write_bytes(body)

    def embed(self, path, sid, extra_keywords=None, **_k):
        self.write(path, [*self.read(path), f'SOURCE: {sid}', *(extra_keywords or [])])

    def remove(self, path, sid, extra_keywords=None, **_k):
        gone = {f'SOURCE: {sid}', *(extra_keywords or [])}
        self.write(path, [w for w in self.read(path) if w not in gone])


class CutShortBase(BatchBase):
    def setUp(self):
        super().setUp()
        own = Path(self._tmp.name, 'temp')      # a run that is stopped may leave a safety copy there
        own.mkdir()
        patch = mock.patch.object(tempfile, 'tempdir', str(own))
        patch.start()
        self.addCleanup(patch.stop)
        self.store = InTheFile()
        for name, fake in (('_run_exiftool_read_keywords', self.store.read),
                           ('_run_exiftool_embed_source', self.store.embed),
                           ('_run_exiftool_remove_source', self.store.remove)):
            setattr(process, name, fake)        # Base puts the real ones back

    def bytes_of_all(self):
        """Every file with its bytes, and every folder."""
        return {p.relative_to(self.archive).as_posix(): p.read_bytes() if p.is_file() else None
                for p in self.archive.rglob('*') if '.cache' not in p.parts}

    def next_image(self):
        """A source with one image of a film, and a captured folder with the next."""
        name = f'documents/letter/lodge-letter_{SID}.json'
        self.file(name, b'{"image": {"dgs": "8000011", "imageNumber": 11}}')
        self.source(f'files:\n  - file: {name}\n    is_primary: true\n')
        self.file('inbox/next/notes.md', f'---\ntitle: Page two\nattach_to: {SID}\n---\nMine.\n'.encode())
        self.file('inbox/next/data.json', b'{"image": {"dgs": "8000011", "imageNumber": 12}}')

    def logs(self):
        return list((self.archive / '.cache').glob('filing-*'))

    def cut_at(self, number, written, *argv):
        """File until step `number`, and stop just before it is written down, or
        just after, when it is not taken yet. Returns the step's name."""
        real, count, name = process._step, itertools.count(1), []

        def step(what, *rest):
            here = next(count) == number
            if here:
                name.append(what)
            if here and not written:
                raise Cut
            real(what, *rest)
            if here:
                raise Cut
        with mock.patch.object(process, '_step', step), self.assertRaises(Cut):
            self.run_cli(*argv, '--yes')
        return name[0]


class EveryStep(CutShortBase):
    def every_step(self, *argv):
        """Stop at each step in turn, put it back, and compare the archive."""
        self.answer = 'n'
        before, names = self.bytes_of_all(), []
        for number, written in ((n, w) for n in itertools.count(2) for w in (False, True)):
            names.append(self.cut_at(number, written, *argv))
            _rc, out, err = self.run_cli(*argv)
            if written and names[-1] == 'done':
                break
            after = self.bytes_of_all()
            if names[-1] == 'done':         # the copy of a PDF as it was is deleted by then
                after = {name: held and held.removesuffix(MARK + b'[]') for name, held in after.items()}
            self.assertEqual(after, before, f'step {number} {names} {out}{err}')
            self.assertIn('That one is back where it was.', out)
        self.assertIn('after 1 of 1. Nothing was left half done.', out)
        self.assertEqual((self.logs(), len(self.records())), ([], 1))
        self.assertIn('write' if 'write' in names else 'replace', names)

    def test_a_photo_with_notes(self):
        self.person()
        self.file('inbox/scans/farm.png', _png(1))
        self.file('inbox/scans/farm.notes.md', b'---\ntitle: The farm\n---\nWho is in it.\n')
        self.every_step('inbox/scans/*', '--people', THOMAS)

    def test_a_photo_he_had_tagged_already(self):
        self.person()
        photo = self.file('photos/Trip/farm.png', _png(1))
        self.store.write(photo, [THOMAS, 'DATE: YMD'])
        self.every_step('photos/Trip/*', '--people', THOMAS)

    def test_the_variations_of_one_photo(self):
        self.file('inbox/IMG_5.png', _png(1))
        self.file('inbox/IMG_5-back.png', _png(2))
        self.every_step('inbox/*', '--variants', 'one')

    def test_a_letter_with_its_back_and_notes(self):
        self.file('inbox/letter.pdf', b'%PDF-1 front')
        self.file('inbox/letter-back.pdf', b'%PDF-1 back')
        self.file('inbox/letter.notes.md', '\ufeff---\r\ntitle: A letter\r\n---\r\nFrom Zoë.\n'.encode())
        self.every_step('inbox/*')

    def test_a_letter_in_his_documents_folder(self):
        self.file('documents/Ada/letter.pdf', b'%PDF-1 letter')
        self.every_step('documents/Ada/*')

    def test_a_capture_folder(self):
        self.file('inbox/deed/notes.md', b'---\ntitle: Farm deed\nsource_type: land-record\n---\nMine.\n')
        self.file('inbox/deed/one.pdf', b'%PDF-1 one')
        self.file('inbox/deed/two.txt', b'two')
        self.every_step('inbox/*')

    def test_a_capture_folder_of_photos(self):
        self.file('inbox/reunion/notes.md', b'---\ntitle: The reunion\n---\nMine.\n')
        self.file('inbox/reunion/table.png', _png(1))
        self.file('inbox/reunion/porch.png', _png(2))
        self.every_step('inbox/*')

    def test_a_capture_that_joins_a_source_whose_file_moves_with_it(self):
        self.next_image()
        self.file('inbox/next/page.pdf', b'%PDF-1 two')
        self.every_step('inbox/*')

    def test_notes_whose_file_is_kept_elsewhere(self):
        self.file('inbox/will.notes.md',
                  b'---\ntitle: A will\nasset_elsewhere: true\nasset_path: the courthouse\n---\nMine.\n')
        self.every_step('inbox/*')

    def test_what_exiftool_was_writing_goes_too(self):
        self.file('inbox/farm.png', _png(1))
        self.file('photos/Trip/porch.png', _png(2))
        before = self.bytes_of_all()

        def half(path, *_a, **_k):
            path.with_name(f'{path.name}_exiftool_tmp').write_bytes(b'half')
            raise Cut
        for name in ('inbox/*', 'photos/Trip/*'):
            with mock.patch.object(process, '_run_exiftool_embed_source', half), self.assertRaises(Cut):
                self.run_cli(name, '--yes')
            self.answer = 'n'
            self.run_cli('inbox/*')
            self.assertEqual(self.bytes_of_all(), before)

    def test_half_a_copy_goes_too(self):
        self.file('inbox/farm.png', _png(1))
        before = self.bytes_of_all()

        def half(source, dest):
            Path(dest).write_bytes(Path(source).read_bytes()[:20])
            raise Cut
        with mock.patch.object(process.shutil, 'copy2', half), self.assertRaises(Cut):
            self.run_cli('inbox/*')
        self.assertIn('photos/_from-archive/farm.png', self.bytes_of_all())
        self.answer = 'n'
        self.run_cli('inbox/*')
        self.assertEqual(self.bytes_of_all(), before)


class WhatHeIsTold(CutShortBase):
    def cut_in_the_second(self):
        """Three letters, stopped when the second one's original is put aside."""
        names = self.three_letters()
        real, seen = process._step, []

        def step(what, *rest):
            real(what, *rest)
            seen.append(what)
            if seen.count('move') == 4:                     # two for each letter
                raise Cut
        with mock.patch.object(process, '_step', step), self.assertRaises(Cut):
            self.run_cli('inbox/scans/*')
        self.assertFalse((self.archive / names[1]).exists())
        self.indexed.clear()
        return names

    def test_the_next_run_says_so_and_files_it_with_the_rest(self):
        self.cut_in_the_second()
        rc, out, err = self.run_cli('inbox/scans/*')
        self.assertEqual((rc, len(self.records())), (EXIT_CLEAN, 3), out + err)
        said = out.split('Looking at')[0]
        self.assertIn('was cut short at inbox/scans/birch.txt, after 1 of 3.', said)
        self.assertIn('That one is back where it was.', said)
        self.assertEqual(len(self.indexed), 2)              # the one filed before it was not in the index
        self.assertEqual(self.logs(), [])
        self.assertNotIn('cut short', self.run_cli('inbox/scans/*')[1])

    def test_a_dry_run_writes_nothing_and_gives_the_command(self):
        self.cut_in_the_second()
        before = self.bytes_of_all()
        rc, out, _err = self.run_cli('inbox/scans/*', '--dry-run')
        self.assertEqual((rc, self.bytes_of_all(), len(self.logs())), (EXIT_WARNINGS, before, 1))
        self.assertIn('cut short at inbox/scans/birch.txt', out)
        self.assertRegex(out, r'fha process "inbox/scans/\*" --root \S+\n')
        self.assertNotIn('to file', out)
        _rc, out, _err = self.run_cli('inbox/scans/cedar.txt', '--dry-run')
        self.assertRegex(out, r'fha process "inbox/scans/\*" --root \S+\n')
        self.assertEqual((self.bytes_of_all(), len(self.logs())), (before, 1))

    def test_filing_one_file_puts_it_back_too(self):
        names = self.cut_in_the_second()
        rc, out, err = self.run_cli(names[2])
        self.assertEqual((rc, len(self.records())), (EXIT_CLEAN, 2), err)
        self.assertIn('That one is back where it was.', out)
        self.assertTrue((self.archive / names[1]).is_file())

    def test_doctor_names_it(self):
        def lines():
            no_captures = {'capture_staging': str(self.archive.parent / 'none')}
            return '\n'.join(doctor.run_doctor(self.archive, no_captures).data['lines'])
        self.cut_in_the_second()
        said = lines()
        self.assertIn('was cut short at inbox/scans/birch.txt, after 1 of 3.', said)
        self.assertIn('fha process "inbox/scans/*"', said.split('cut short')[1].split('\n')[0])
        self.answer = 'n'
        self.run_cli('inbox/scans/*')
        self.assertNotIn('cut short', lines())

    def test_between_two_items_nothing_is_half_done(self):
        names = self.three_letters()
        real = process._step

        def step(what, name, other=None):
            if (what, name) == ('item', names[1]):
                raise Cut
            real(what, name, other)
        with mock.patch.object(process, '_step', step), self.assertRaises(Cut):
            self.run_cli(*names)
        self.assertEqual(self.indexed, [])
        rc, out, _err = self.run_cli('inbox/scans/*')
        self.assertEqual((rc, len(self.records()), len(self.indexed)), (EXIT_CLEAN, 3, 2))
        self.assertIn('after 1 of 3. Nothing was left half done.', out)

    def test_when_he_put_it_all_back_himself_there_is_nothing_to_do(self):
        """From a backup, say. The files are the same, but not their dates."""
        self.person()
        self.next_image()
        self.file('inbox/farm.png', _png(1))
        self.file('inbox/farm.notes.md', b'---\ntitle: The farm\n---\nWho is in it.\n')
        before = self.bytes_of_all()
        week_ago = time.time() - 7 * 86400
        for name in ('inbox/farm*', 'inbox/next*'):
            step = next(n for n in range(5, 20) if self.cut_at(n, False, name) == 'done')
            for path in [p for p in self.archive.iterdir() if p.name != '.cache']:
                shutil.rmtree(path) if path.is_dir() else path.unlink()
            for old, held in before.items():
                if held is None:
                    (self.archive / old).mkdir(parents=True, exist_ok=True)
            for old, held in before.items():
                if held is not None:
                    os.utime(self.file(old, held), (week_ago, week_ago))
            self.answer = 'n'
            _rc, out, err = self.run_cli(name)
            self.assertIn('That one is back where it was.', out, f'{step} {err}')
            self.assertEqual((self.bytes_of_all(), self.logs()), (before, []))

    def test_a_document_he_changed_since_is_not_touched(self):
        self.file('inbox/ash.txt', b'letter')
        self.assertEqual(self.cut_at(9, False, 'inbox/*'), 'done')
        [filed] = (self.archive / 'documents/other').iterdir()
        filed.write_bytes(b'letter, and what he read in it')
        os.utime(filed, (time.time() + 3600, time.time() + 3600))
        before = self.bytes_of_all()
        rc, _out, err = self.run_cli('inbox/*')
        self.assertEqual((rc, self.bytes_of_all(), len(self.logs())), (EXIT_FAILURE, before, 1))
        self.assertIn(f'documents/other/{filed.name} was changed since', err)

    def test_a_record_he_changed_since_is_not_touched(self):
        """With an old editor, which saved it in letters of its own."""
        self.next_image()
        next(n for n in range(5, 20) if self.cut_at(n, False, 'inbox/*') == 'done')
        record = self.archive / f'sources/letter/lodge-letter_{SID}.md'
        record.write_bytes(record.read_bytes() + 'From the café.'.encode('cp1252'))
        os.utime(record, (time.time() + 3600, time.time() + 3600))
        before = self.bytes_of_all()
        rc, _out, err = self.run_cli('inbox/*')
        self.assertEqual((rc, self.bytes_of_all(), len(self.logs())), (EXIT_FAILURE, before, 1))
        self.assertIn(f'sources/letter/{record.name} was changed since', err)

    def test_when_the_last_lines_never_reached_the_disk_it_says_what_is_missing(self):
        self.file('inbox/ash.txt', b'letter')
        self.cut_at(9, False, 'inbox/*')
        [log] = self.logs()
        log.write_text(''.join(log.read_text(encoding='utf-8').splitlines(True)[:2]), encoding='utf-8')
        before = self.bytes_of_all()
        rc, out, err = self.run_cli('inbox/*')
        self.assertEqual((rc, self.bytes_of_all(), out), (EXIT_FAILURE, before, ''))
        self.assertIn('inbox/ash.txt is not there any more. Look in inbox/processed.', err)

    def test_a_file_changed_since_is_not_touched(self):
        self.file('inbox/farm.png', _png(1))
        with mock.patch.object(process, '_run_exiftool_embed_source', side_effect=Cut), self.assertRaises(Cut):
            self.run_cli('inbox/*')
        photo = self.archive / 'photos/_from-archive/farm.png'
        photo.write_bytes(_png(1) + b'his caption')
        os.utime(photo, (time.time() + 3600, time.time() + 3600))
        before = self.bytes_of_all()
        rc, _out, err = self.run_cli('inbox/*')
        self.assertEqual((rc, self.bytes_of_all(), len(self.logs())), (EXIT_FAILURE, before, 1))
        for said in ('photos/_from-archive/farm.png was changed since', '  inbox/processed/farm.png\n',
                     'delete .cache/filing-'):
            self.assertIn(said, err)

    def test_another_file_with_its_name_is_not_taken_for_it(self):
        """His camera began at IMG_1 again, and he put the next photos in the inbox."""
        self.file('inbox/IMG_1.png', _png(1))
        with mock.patch.object(process, '_run_exiftool_embed_source', side_effect=Cut), self.assertRaises(Cut):
            self.run_cli('inbox/*')
        week_ago = time.time() - 7 * 86400
        os.utime(self.file('inbox/IMG_1.png', _png(2)), (week_ago, week_ago))
        before = self.bytes_of_all()
        rc, _out, err = self.run_cli('inbox/*')
        self.assertEqual((rc, self.bytes_of_all(), len(self.logs())), (EXIT_FAILURE, before, 1))
        self.assertIn('inbox/IMG_1.png is another file now', err)
        self.assertIn('  inbox/processed/IMG_1.png\n', err)
        (self.archive / 'inbox/IMG_1.png').rename(self.archive / 'inbox/IMG_9.png')
        rc, out, err = self.run_cli('inbox/*')
        self.assertIn('That one is back where it was.', out, err)
        self.assertEqual((rc, len(self.records()), self.logs()), (EXIT_CLEAN, 2, []))

    def test_notes_he_wrote_since_and_the_old_ones_are_both_kept(self):
        self.file('inbox/farm.png', _png(1))
        self.file('inbox/farm.notes.md', b'---\ntitle: The farm\n---\nWho is in it.\n')
        self.assertEqual(self.cut_at(11, False, 'inbox/*'), 'done')
        self.file('inbox/farm.notes.md', b'New ones.\n')
        before = self.bytes_of_all()
        rc, _out, err = self.run_cli('inbox/*')
        self.assertEqual((rc, self.bytes_of_all(), len(self.logs())), (EXIT_FAILURE, before, 1))
        self.assertIn('inbox/farm.notes.md is another file now', err)

    def test_a_scan_dated_in_the_future_goes_back_too(self):
        photo = self.file('inbox/farm.png', _png(1))
        os.utime(photo, (time.time() + 10**7, time.time() + 10**7))     # the scanner's clock is wrong
        before = self.bytes_of_all()
        with mock.patch.object(process, '_run_exiftool_embed_source', side_effect=Cut), self.assertRaises(Cut):
            self.run_cli('inbox/*')
        self.answer = 'n'
        _rc, out, err = self.run_cli('inbox/*')
        self.assertIn('That one is back where it was.', out, err)
        self.assertEqual(self.bytes_of_all(), before)

    def test_putting_it_back_can_be_cut_short_too(self):
        """The keyword was taken out again, an hour later; then the power went."""
        self.file('photos/Trip/farm.png', _png(1))
        self.file('photos/Trip/farm.notes.md', b'---\ntitle: The farm\n---\n')
        before = self.bytes_of_all()
        with mock.patch.object(process, '_write_new_record', side_effect=Cut), self.assertRaises(Cut):
            self.run_cli('photos/Trip/*')
        [log] = self.logs()
        os.utime(log, (time.time() - 3600, time.time() - 3600))
        os.utime(self.archive / 'photos/Trip/farm.png', (time.time() - 7200, time.time() - 7200))

        def removed(*args, **kwargs):
            self.store.remove(*args, **kwargs)
            raise Cut
        with mock.patch.object(process, '_run_exiftool_remove_source', removed), self.assertRaises(Cut):
            self.run_cli('photos/Trip/*')
        self.answer = 'n'
        _rc, out, err = self.run_cli('photos/Trip/*')
        self.assertIn('That one is back where it was.', out, err)
        self.assertEqual((self.bytes_of_all(), self.logs()), (before, []))

    def test_a_second_try_begins_where_the_first_stopped(self):
        """One photo of a capture was open in another program."""
        self.file('inbox/reunion/notes.md', b'---\ntitle: The reunion\n---\nMine.\n')
        for n, name in enumerate(('porch.png', 'table.png')):
            photo = self.file(f'inbox/reunion/{name}', _png(n + 1))
            os.utime(photo, (time.time() - 7 * 86400, time.time() - 7 * 86400))
        before = self.bytes_of_all()
        with mock.patch.object(process, '_write_new_record', side_effect=Cut), self.assertRaises(Cut):
            self.run_cli('inbox/*')
        real = process._move_file

        def move(old, new):
            if new.name == 'porch.png':
                raise PermissionError('it is open in another program')
            real(old, new)
        with mock.patch.object(process, '_move_file', move):
            rc, _out, err = self.run_cli('inbox/*')
        self.assertEqual((rc, len(self.logs())), (EXIT_FAILURE, 1))
        self.assertIn('inbox/reunion/porch.png could not be put back (it is open in another program)', err)
        self.assertTrue((self.archive / 'inbox/reunion/table.png').is_file())
        self.answer = 'n'
        _rc, out, err = self.run_cli('inbox/*')
        self.assertIn('That one is back where it was.', out, err)
        self.assertEqual((self.bytes_of_all(), self.logs()), (before, []))

    def test_the_only_copy_left_is_never_deleted(self):
        self.file('inbox/farm.png', _png(1))
        with mock.patch.object(process, '_run_exiftool_embed_source', side_effect=Cut), self.assertRaises(Cut):
            self.run_cli('inbox/*')
        (self.archive / 'inbox/processed/farm.png').unlink()        # he tidied up
        rc, _out, err = self.run_cli('inbox/*')
        self.assertEqual(rc, EXIT_FAILURE)
        self.assertIn('inbox/farm.png is not there any more', err)
        self.assertEqual((self.archive / 'photos/_from-archive/farm.png').read_bytes(), _png(1))

    def test_with_nowhere_to_write_the_steps_they_are_filed_all_the_same(self):
        self.three_letters()
        with mock.patch.object(process, 'filing_log_path', lambda _root: self.archive / 'fha.yaml/filing'):
            rc, out, err = self.run_cli('inbox/scans/*')
        self.assertEqual((rc, len(self.records())), (EXIT_CLEAN, 3), out + err)

    def test_a_run_that_is_still_going_is_left_alone(self):
        self.cut_in_the_second()
        [log] = self.logs()
        head, rest = log.read_text(encoding='utf-8').split('\n', 1)
        alive = {**json.loads(head), 'pid': os.getppid(), 'started_at': time.time()}
        log.write_text(json.dumps(alive) + '\n' + rest, encoding='utf-8')
        before = self.bytes_of_all()
        self.answer = 'n'
        _rc, out, _err = self.run_cli('inbox/scans/*')
        self.assertEqual((self.bytes_of_all(), len(self.logs())), (before, 1))
        self.assertNotIn('cut short', out)

    def test_an_item_that_could_not_be_put_back_is_tried_again(self):
        """A photo that is open in another program, say."""
        self.file('inbox/farm.png', _png(1))
        with mock.patch.object(process, '_run_exiftool_embed_source', side_effect=OSError('it is in use')), \
                mock.patch.object(process._InboxRelocation, '__call__', side_effect=OSError('it is in use')):
            rc, out, _err = self.run_cli('inbox/*')
        self.assertIn('run the command again', out)
        self.assertEqual((rc, len(self.logs())), (EXIT_FAILURE, 1))
        rc, out, _err = self.run_cli('inbox/*')
        self.assertEqual((rc, len(self.records())), (EXIT_CLEAN, 1))
        self.assertIn('That one is back where it was.', out)


if __name__ == '__main__':
    unittest.main()
