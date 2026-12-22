"""`fha process` with several files at once: one preview, one yes, each item
filed in turn, and a failure that touches only its own item (TOOLING §6).

No exiftool is run: the keyword seams are the in-memory `FakePhotoStore`, and
the one read of the whole batch is counted here.
"""
import argparse
import contextlib
import io
import signal
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT))

import process
from _lib import EXIT_CLEAN, EXIT_ERRORS, EXIT_FAILURE, EXIT_WARNINGS, link_field_refs
from tests.test_loose_files import _png
from tests.test_process_more_and_people import THOMAS, Base


class BatchBase(Base):
    def setUp(self):
        super().setUp()
        self.reads, self.indexed, self.asked = [], [], []
        self.answer = 'y'
        self.at_keyboard = True
        for name, fake in (
                ('_read_many_keywords', self.read_many),
                ('print_index_after_write', lambda *a, **k: self.indexed.append(a)),
                ('_stdin_is_interactive', lambda: self.at_keyboard),
                ('_prompt', self.ask)):
            patch = mock.patch.object(process, name, fake)
            patch.start()
            self.addCleanup(patch.stop)

    def read_many(self, paths):
        self.reads.append(list(paths))
        return {p: self.store.read(p) for p in paths}

    def ask(self, question):
        self.asked.append(question)
        if self.answer is None:
            raise EOFError
        return self.answer

    def run_cli(self, *argv):
        parser = argparse.ArgumentParser()
        process._add_arguments(parser)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = process._cmd_process(parser.parse_args([*argv, '--root', str(self.archive)]))
        self.assertIsNone(process._RUN)
        return int(rc), out.getvalue(), err.getvalue()

    def tree(self):
        return sorted(p.relative_to(self.archive).as_posix() for p in self.archive.rglob('*')
                      if p.is_file() and '.cache' not in p.parts)

    def records(self):
        return sorted((self.archive / 'sources').rglob('*.md'))

    def three_letters(self):
        for n, name in enumerate(('ash', 'birch', 'cedar')):
            self.file(f'inbox/scans/{name}.txt', b'letter' * (n + 1))
        return [f'inbox/scans/{name}.txt' for name in ('ash', 'birch', 'cedar')]


class OnePreviewOneYes(BatchBase):
    def test_files_photos_and_a_capture_folder_go_in_on_one_yes(self):
        self.file('inbox/scans/ash.txt')
        self.file('inbox/scans/farm.png', _png(1))
        self.file('inbox/deed/notes.md', b'---\ntitle: Farm deed\nsource_type: land-record\n---\nMine.\n')
        self.file('inbox/deed/one.txt', b'one')
        self.file('inbox/deed/two.txt', b'two')
        rc, out, err = self.run_cli('inbox/scans/*', 'inbox/deed')
        self.assertEqual(rc, EXIT_CLEAN, err)
        self.assertEqual(len(self.asked), 1)
        self.assertIn('these 3 items', self.asked[0])
        for said in ('ash (other)', 'farm (photo)', 'Farm deed (land-record)', 'inbox/deed (2 files)',
                     'goes to photos/_from-archive/farm.png', 'Filed 3 of 3.'):
            self.assertIn(said, out)
        self.assertEqual(len(self.records()), 3)
        self.assertFalse((self.archive / 'inbox/deed').exists())
        self.assertTrue((self.archive / 'inbox/processed/scans/ash.txt').is_file())

    def test_the_preview_names_the_very_ids_that_are_filed(self):
        _rc, out, _err = self.run_cli(*self.three_letters())
        for record in self.records():
            sid = record.stem.rsplit('_', 1)[1]
            self.assertIn(f'_{sid}.txt', out.split('Filed 3')[0].split('1 of 3')[0])

    def test_no_or_enter_files_nothing(self):
        names = self.three_letters()
        before = self.tree()
        for self.answer in ('n', ''):
            rc, out, _err = self.run_cli(*names)
            self.assertEqual(rc, EXIT_CLEAN)
            self.assertIn('Nothing was filed.', out)
        self.assertEqual((self.tree(), self.indexed), (before, []))

    def test_with_no_one_to_answer_it_shows_the_preview_and_names_yes(self):
        names = self.three_letters()
        before = self.tree()
        for self.at_keyboard, self.answer in ((False, 'y'), (True, None)):
            rc, out, err = self.run_cli(*names)
            self.assertEqual(rc, EXIT_ERRORS)
            self.assertIn('3 items to file', out)
            self.assertIn('--yes', err)
        self.assertEqual(self.tree(), before)

    def test_yes_files_without_asking(self):
        rc, _out, _err = self.run_cli(*self.three_letters(), '--yes')
        self.assertEqual((rc, self.asked, len(self.records())), (EXIT_CLEAN, [], 3))

    def test_a_dry_run_writes_nothing_even_with_yes(self):
        names = self.three_letters()
        before = self.tree()
        rc, out, _err = self.run_cli(*names, '--dry-run', '--yes')
        self.assertEqual((rc, self.tree(), self.asked), (EXIT_CLEAN, before, []))
        self.assertIn('nothing was written', out)

    def test_one_file_is_filed_as_it_always_was(self):
        self.file('inbox/ash.txt')
        rc, out, _err = self.run_cli('inbox/ash.txt')
        self.assertEqual((rc, self.asked, self.reads), (EXIT_CLEAN, [], []))
        self.assertIn('Minted s-', out)
        self.assertNotIn('to file:', out)

    def test_what_is_for_one_source_is_refused(self):
        names = self.three_letters()
        before = self.tree()
        for flag in (['--title', 'Lodge letters'], ['--slug', 'lodge'], ['--more', 'x.txt', 'back']):
            rc, _out, err = self.run_cli(*names, *flag)
            self.assertEqual(rc, EXIT_ERRORS)
            self.assertIn(f'{flag[0]} is for one source', err)
        self.assertEqual(self.tree(), before)

    def test_type_date_and_people_go_to_every_item(self):
        self.person()
        self.run_cli(*self.three_letters(), '--type', 'letter', '--date', '1880', '--people', THOMAS)
        for path in self.records():
            meta = process.read_record(path)['meta']
            self.assertEqual((meta['source_type'], str(meta['source_date'])), ('letter', '1880'))
            self.assertEqual([r.lower() for r in link_field_refs(meta['people'])], [THOMAS])

    def test_a_wrong_type_or_person_is_said_once(self):
        names = self.three_letters()
        for flag in (['--type', 'lettr'], ['--people', 'p-aaaaaaaaaa'], ['--date', 'someday']):
            rc, out, err = self.run_cli(*names, *flag)
            self.assertEqual((rc, out, err.count('ERROR')), (EXIT_ERRORS, '', 1))


class WhatIsOneItem(BatchBase):
    def test_a_back_its_notes_and_a_name_said_twice_are_one_item(self):
        self.file('inbox/will.pdf', b'%PDF-1 front')
        self.file('inbox/will-back.pdf', b'%PDF-1 the back')
        self.file('inbox/will.notes.md', b'---\ntitle: The will\n---\nMine.\n')
        rc, out, err = self.run_cli('inbox/*', 'inbox/will.pdf')
        self.assertEqual(rc, EXIT_CLEAN, err)
        self.assertIn('Filed 1 of 1', out)
        self.assertEqual([f.get('role') for f in self.record()['meta']['files']], [None, 'back'])

    def test_a_file_of_a_capture_folder_brings_the_whole_folder(self):
        self.file('inbox/deed/notes.md', b'---\ntitle: Farm deed\n---\nMine.\n')
        self.file('inbox/deed/one.txt', b'one')
        self.file('inbox/deed/two.txt', b'two')
        rc, _out, _err = self.run_cli('inbox/deed/*')
        self.assertEqual((rc, len(self.records())), (EXIT_CLEAN, 1))
        self.assertEqual(len(self.record()['meta']['files']), 2)

    def test_the_front_and_back_of_a_photo_wait_for_his_word(self):
        def photos():
            self.file('inbox/farm.png', _png(1))
            self.file('inbox/farm-back.png', _png(2))
        photos()
        rc, out, _err = self.run_cli('inbox/farm*')
        self.assertEqual((rc, self.records()), (EXIT_ERRORS, []))
        self.assertIn('--variants one', out)
        rc, out, _err = self.run_cli('inbox/farm*', '--variants', 'one')
        self.assertEqual((rc, len(self.records())), (EXIT_CLEAN, 1))
        self.assertIn('farm.png with farm-back.png', out)
        self.assertEqual([f['file'] for f in self.record()['meta']['files']],
                         ['photos/_from-archive/farm.png', 'photos/_from-archive/farm-back.png'])
        self.assertEqual([n for n in self.tree() if n.startswith('inbox')],
                         ['inbox/processed/farm-back.png', 'inbox/processed/farm.png'])

    def test_separate_gives_each_photo_of_a_set_its_own_source(self):
        self.file('inbox/farm.png', _png(1))
        self.file('inbox/farm-back.png', _png(2))
        rc, _out, err = self.run_cli('inbox/farm*', '--variants', 'separate')
        self.assertEqual((rc, len(self.records())), (EXIT_CLEAN, 2), err)

    def test_an_inbox_folder_named_alone_says_how_to_file_it_all(self):
        self.file('inbox/farm/IMG_1.png', _png(1))
        for extra in ([], ['--type', 'letter']):
            rc, _out, err = self.run_cli('inbox/farm', *extra)
            self.assertEqual(rc, EXIT_ERRORS)
            self.assertIn('fha process "inbox/farm/*"', err)

    def test_what_cannot_be_filed_is_named_and_the_rest_goes_in(self):
        self.three_letters()
        rc, out, _err = self.run_cli('inbox/scans/ash.txt', 'inbox/scans', 'inbox/nosuch.txt', 'inbox/*.wav')
        self.assertEqual((rc, len(self.records())), (EXIT_WARNINGS, 1))
        self.assertIn('fha process "inbox/scans/*"', out)
        self.assertIn('file not found: inbox/nosuch.txt', out)
        self.assertIn('nothing there matches', out)


class Doubles(BatchBase):
    def test_the_same_bytes_twice_are_filed_once(self):
        self.file('inbox/ash.txt', b'one letter')
        self.file('inbox/copy.txt', b'one letter')
        rc, out, _err = self.run_cli('inbox/*')
        self.assertEqual((rc, len(self.records())), (EXIT_WARNINGS, 1))
        self.assertIn('it is the same file as inbox/ash.txt, which is in this batch too', out)
        self.assertTrue((self.archive / 'inbox/copy.txt').is_file())

    def test_a_picture_he_has_with_another_caption_is_left_out(self):
        self.file('photos/1880/farm.png', _png(1, b'a caption'))
        self.file('inbox/photo.png', _png(1))
        self.file('inbox/other.png', _png(2))
        self.file('fha.yaml', b'roots:\n  photos: photos\n  documents: documents\nphotos_filing_folder: "1880"\n')
        rc, out, _err = self.run_cli('inbox/*')
        self.assertEqual((rc, len(self.records())), (EXIT_WARNINGS, 1))
        self.assertIn('the same picture as photos/1880/farm.png, which you already have', out)
        self.assertTrue((self.archive / 'inbox/photo.png').is_file())

    def test_a_filed_letter_is_known_again(self):
        self.file('documents/letter/lodge.txt', b'the lodge letter')
        self.file('inbox/again.txt', b'the lodge letter')
        self.file('inbox/new.txt', b'another one')
        _rc, out, _err = self.run_cli('inbox/*')
        self.assertIn('the same file as documents/letter/lodge.txt', out)
        self.assertEqual(len(self.records()), 1)

    def test_a_capture_folder_with_one_page_he_has_is_filed_and_said(self):
        self.file('documents/letter/lodge.txt', b'the lodge letter')
        self.file('inbox/deed/notes.md', b'---\ntitle: Farm deed\n---\nMine.\n')
        self.file('inbox/deed/one.txt', b'the lodge letter')
        self.file('inbox/deed/two.txt', b'two')
        rc, out, _err = self.run_cli('inbox/deed', 'inbox/deed/one.txt')
        self.assertEqual((rc, len(self.records())), (EXIT_CLEAN, 1))
        self.assertIn('inbox/deed: one.txt is the same file as documents/letter/lodge.txt', out)

    def test_two_photos_of_one_name_do_not_meet(self):
        self.file('inbox/a/IMG_1.png', _png(1))
        self.file('inbox/b/IMG_1.png', _png(2))
        rc, out, _err = self.run_cli('inbox/a/IMG_1.png', 'inbox/b/IMG_1.png')
        self.assertEqual((rc, len(self.records())), (EXIT_WARNINGS, 1))
        self.assertEqual((self.archive / 'photos/_from-archive/IMG_1.png').read_bytes(), _png(1))
        self.assertEqual((self.archive / 'inbox/b/IMG_1.png').read_bytes(), _png(2))
        self.assertIn('fha process "inbox/b/IMG_1.png" --type photo --dest b', out)

    def test_two_letters_of_one_name_are_both_filed(self):
        self.file('inbox/a/page.txt', b'one')
        self.file('inbox/b/page.txt', b'two')
        rc, _out, _err = self.run_cli('inbox/a/page.txt', 'inbox/b/page.txt')
        self.assertEqual((rc, len(self.records())), (EXIT_CLEAN, 2))
        self.assertEqual({p.read_bytes() for p in (self.archive / 'documents').rglob('*.txt')}, {b'one', b'two'})


class PartWay(BatchBase):
    def test_one_failure_in_the_middle_stays_where_it_was_and_the_rest_go_in(self):
        for n in (1, 2, 3):
            self.file(f'inbox/IMG_{n}.png', _png(n))
        self.store.fail_paths.add(str(self.archive / 'photos/_from-archive/IMG_2.png'))
        rc, out, _err = self.run_cli('inbox/*')
        self.assertEqual((rc, len(self.records()), len(self.indexed)), (EXIT_FAILURE, 2, 1))
        self.assertIn('Filed 2 of 3.', out)
        failed = out.split('Failed, and left where they were:')[1]
        self.assertIn('inbox/IMG_2.png', failed)
        self.assertIn('simulated exiftool failure', failed)
        self.assertNotIn('IMG_1', failed)
        self.assertTrue((self.archive / 'inbox/IMG_2.png').is_file())
        self.assertFalse((self.archive / 'photos/_from-archive/IMG_2.png').exists())
        self.assertFalse((self.archive / 'inbox/processed/IMG_2.png').exists())

    def test_an_error_nobody_planned_for_undoes_its_item_too(self):
        names = self.three_letters()
        real = process.process_document

        def broken(root, config, path, **kwargs):
            if path.name == 'birch.txt' and not kwargs['dry_run']:
                raise OSError('the disk went away')
            return real(root, config, path, **kwargs)
        with mock.patch.object(process, 'process_document', broken):
            rc, out, _err = self.run_cli(*names)
        self.assertEqual((rc, len(self.records())), (EXIT_FAILURE, 2))
        self.assertIn('the disk went away', out)
        self.assertTrue((self.archive / names[1]).is_file())
        self.assertFalse((self.archive / 'documents/birch.txt').exists())

    def test_it_stops_when_an_item_could_not_be_put_back(self):
        names = self.three_letters()
        real = process.process_document

        def broken(root, config, path, **kwargs):
            if path.name == 'birch.txt' and not kwargs['dry_run']:
                (self.archive / 'inbox/processed/scans/birch.txt').unlink()     # nothing to put back
                raise OSError('the disk went away')
            return real(root, config, path, **kwargs)
        with mock.patch.object(process, 'process_document', broken):
            _rc, out, _err = self.run_cli(*names)
        self.assertEqual((len(self.records()), len(self.indexed)), (1, 1))
        self.assertIn('could not be put back', out)
        self.assertIn('cedar.txt', out.split('Not reached')[1])

    def test_ctrl_c_finishes_the_item_in_hand_and_leaves_the_rest(self):
        names = self.three_letters()
        real = process.process_document

        def interrupted(root, config, path, **kwargs):
            if path.name == 'birch.txt' and not kwargs['dry_run']:
                signal.raise_signal(signal.SIGINT)
            return real(root, config, path, **kwargs)
        before = signal.getsignal(signal.SIGINT)
        with mock.patch.object(process, 'process_document', interrupted):
            rc, out, err = self.run_cli(*names)
        self.assertEqual((rc, len(self.records()), len(self.indexed)), (EXIT_WARNINGS, 2, 1))
        self.assertIn('Filed 2 of 3.', out)
        self.assertIn('cedar.txt', out.split('Not reached')[1])
        self.assertIn('Stopping as soon as', err)
        self.assertTrue((self.archive / names[2]).is_file())
        self.assertIs(signal.getsignal(signal.SIGINT), before)

    def test_ctrl_c_at_the_preview_or_the_question_files_nothing(self):
        names = self.three_letters()
        before = self.tree()
        for where in ('process_document', '_prompt'):
            with mock.patch.object(process, where, side_effect=KeyboardInterrupt):
                rc, out, _err = self.run_cli(*names)
            self.assertEqual((rc, self.tree()), (EXIT_WARNINGS, before))
            self.assertIn('Nothing was filed', out)


class OneLook(BatchBase):
    def test_one_keyword_read_one_id_scan_and_one_index_update(self):
        for n in range(6):
            self.file(f'inbox/IMG_{n}.png', _png(n))
        self.file('inbox/will.pdf', b'%PDF-1 will')
        alone = []
        process._run_exiftool_read_keywords = self.kept_reader(alone)
        with mock.patch.object(process, 'scan_ids_in_tree', wraps=process.scan_ids_in_tree) as scans, \
                mock.patch.object(process, 'mint_ids', wraps=process.mint_ids) as mints:
            rc, _out, err = self.run_cli('inbox/*')
        self.assertEqual((rc, len(self.records())), (EXIT_CLEAN, 7), err)
        self.assertEqual((len(self.reads), len(self.reads[0]), len(self.indexed)), (1, 7, 1))
        self.assertEqual(alone, [])
        self.assertEqual((scans.call_count, mints.call_count), (1, 7))
        self.assertTrue(all(call.kwargs.get('existing') for call in mints.call_args_list))

    def kept_reader(self, alone):
        """The real reader, with the one-file exiftool start under it counted."""
        patch = mock.patch.object(process, 'read_embedded_keywords',
                                  lambda path, **_k: alone.append(path) or [])
        patch.start()
        self.addCleanup(patch.stop)
        return REAL_READER

    def test_a_file_changed_after_the_read_is_read_again(self):
        path = self.file('inbox/IMG_1.png', _png(1))
        run = process._BatchRun(self.archive, process.load_fha_yaml(self.archive), [])
        run.remember(path, ['DATE: YMD'])
        self.assertEqual(run.recall(path), ['DATE: YMD'])
        path.write_bytes(_png(2) + b'more')
        self.assertIsNone(run.recall(path))

    def test_photos_wait_when_exiftool_is_missing_and_letters_go_in(self):
        self.file('inbox/farm.png', _png(1))
        self.file('inbox/ash.txt')
        with mock.patch.object(process, '_read_many_keywords',
                               side_effect=process.ExiftoolUnavailableError('exiftool is not here')):
            rc, out, _err = self.run_cli('inbox/*')
        self.assertEqual((rc, len(self.records())), (EXIT_WARNINGS, 1))
        self.assertIn('exiftool is not here', out)
        self.assertTrue((self.archive / 'inbox/farm.png').is_file())


REAL_READER = process._run_exiftool_read_keywords


if __name__ == '__main__':
    unittest.main()
