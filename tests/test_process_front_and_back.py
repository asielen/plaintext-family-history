"""A front and a back that came into the inbox together (TOOLING §6).

Every scan here goes in the way he does it: dropped into a folder, brought in
by `fha capture --ingest`, then filed by `fha process`. So the file names and
the notes beside them are the ones the capture tool writes. No exiftool is run.
"""
import re
import shlex
import sys
import unittest
import zlib
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT))

import process
from _lib import EXIT_CLEAN, EXIT_ERRORS, EXIT_FAILURE, EXIT_WARNINGS, fha_launcher, read_record, shell_quote
from tests.test_webp_jfif_photos import JPEG, PhotoKindBase


def picture(name: str) -> bytes:
    """A JPEG of its own for each name: two of one picture count as a double."""
    said = zlib.crc32(name.encode()).to_bytes(4, 'big').hex().encode()
    return JPEG[:-2] + said + JPEG[-2:]


class FrontAndBack(PhotoKindBase):
    def setUp(self) -> None:
        super().setUp()
        for name, fake in (('_read_many_keywords', lambda paths: {p: self.store.read(p) for p in paths}),
                           ('print_index_after_write', lambda *a, **k: None)):
            patch = mock.patch.object(process, name, fake)
            patch.start()
            self.addCleanup(patch.stop)

    def bring_in(self, *names: str) -> None:
        for name in names:
            self.drop(name, b'%PDF-1.4 ' + name.encode() if name.endswith('.pdf') else picture(name))
        res, out, err = self.ingest()
        self.assertEqual(res.exit_code, EXIT_CLEAN, out + err)

    @property
    def root(self) -> str:
        return f' --root {shell_quote(str(self.archive))}'

    def notes(self, stem: str) -> Path:
        return self.inbox / f'{stem}.notes.md'

    def edit(self, stem: str, old: str, new: str) -> None:
        text = self.notes(stem).read_text(encoding='utf-8')
        self.assertIn(old, text)
        self.notes(stem).write_text(text.replace(old, new), encoding='utf-8')

    def filed(self) -> list[list[str]]:
        """The files of each record, by the names they had in the inbox."""
        return sorted([f.get('original_filename') or Path(f['file']).name for f in read_record(p)['meta']['files']]
                      for p in (self.archive / 'sources').rglob('*.md'))

    def file_all(self, *options: str) -> tuple[int, str]:
        """The preview and then the filing, which must agree on what goes in."""
        before = self.tree()
        rc, shown, err = self.run_process('inbox/*', *options, '--dry-run')
        self.assertEqual(self.tree(), before)
        self.assertNotIn('went wrong', err)
        rc, out, err = self.run_process('inbox/*', *options, '--yes')
        items = [re.sub(r's-[0-9a-z]{10}', 's-', text.partition('\nThis was a preview')[0]) for text in (shown, out)]
        self.assertTrue(items[1].startswith(items[0].rstrip()), f'{shown}\n---\n{out}')
        return rc, out + err

    def test_a_letter_whose_type_is_in_the_notes_of_its_front_does_not_stop_the_others(self) -> None:
        self.bring_in('letter-front.jpg', 'letter-back.jpg', 'letter-envelope.jpg', 'farm.jpg')
        self.edit('letter-front', 'source_type: photo', 'source_type: letter')
        rc, said = self.file_all()
        self.assertEqual(rc, EXIT_CLEAN, said)
        self.assertEqual(self.filed(), [['farm.jpg'], ['letter-envelope.jpg'], ['letter-front.jpg', 'letter-back.jpg']])

    def test_a_pdf_that_takes_the_back_does_not_stop_the_others(self) -> None:
        self.bring_in('letter.pdf', 'letter-front.jpg', 'letter-back.jpg', 'farm.jpg')
        rc, said = self.file_all()
        self.assertEqual(rc, EXIT_CLEAN, said)
        self.assertEqual(sum(self.filed(), []).count('letter-back.jpg'), 1)
        self.assertIn(['farm.jpg'], self.filed())

    def test_an_apostrophe_or_an_accent_in_the_name_is_no_note_of_his(self) -> None:
        for name in ("Grandma's letter", 'Müller letter', 'José', 'Suwałki 1912', 'Letter (Topeka), 1888'):
            with self.subTest(name):
                self.setUp()
                self.bring_in(f'{name} front.jpg', f'{name} back.jpg')
                rc, said = self.file_all('--type', 'letter')
                self.assertEqual(rc, EXIT_CLEAN, said)
                [files] = self.filed()
                self.assertEqual(len(files), 2)
                self.assertEqual([p.name for p in self.inbox.iterdir()], ['processed'])

    def test_a_title_he_wrote_is_still_a_note_of_his(self) -> None:
        self.bring_in('muller front.jpg', 'muller back.jpg')
        self.edit('muller-back', 'title: muller back', 'title: Müller back')
        rc, said = self.file_all('--type', 'letter')
        self.assertEqual((rc, self.filed()), (EXIT_ERRORS, []), said)

    def test_a_back_waits_with_the_front_it_stops(self) -> None:
        self.bring_in('letter-front.jpg', 'letter-back.jpg', 'farm.jpg')
        self.edit('letter-back', '*(no notes came with this file)*', 'In the hand of Margaret Hartley.')
        for _time in range(2):
            rc, said = self.file_all('--type', 'letter')
            self.assertIn('letter-front.jpg with letter-back.jpg', said)
            self.assertEqual(self.filed(), [['farm.jpg']])
        self.assertIn('Margaret', self.notes('letter-back').read_text(encoding='utf-8'))

    def test_two_backs_wait_with_the_front_they_stop(self) -> None:
        self.bring_in('letter-front.jpg', 'letter-back.jpg')
        self.put('inbox/letter_back.pdf', b'%PDF-1.4 another')
        rc, said = self.file_all('--type', 'letter')
        self.assertIn('more than one possible back', said)
        self.assertEqual((rc, self.filed()), (EXIT_ERRORS, []), said)

    def test_a_photo_and_its_back_filed_as_a_document_wait_together(self) -> None:
        """He wrote the type in the notes of the back only, or the back is a PDF."""
        for back, wrote in (('letter-back.jpg', 'letter'), ('letter-back.pdf', None)):
            with self.subTest(back):
                self.setUp()
                self.bring_in('letter-front.jpg', back, 'farm.jpg')
                if wrote:
                    self.edit('letter-back', 'source_type: photo', f'source_type: {wrote}')
                rc, said = self.file_all()
                self.assertEqual((rc, self.filed()), (EXIT_WARNINGS, [['farm.jpg']]), said)
                self.assertIn('--type letter', said)
                rc, said = self.file_all('--type', 'letter')
                self.assertEqual(rc, EXIT_CLEAN, said)
                self.assertEqual(self.filed(), [['farm.jpg'], ['letter-front.jpg', back]])

    def test_a_reason_or_a_type_he_wrote_for_the_back_is_not_dropped(self) -> None:
        for old, new in (('filed from a bare file; no title, date or people recorded', 'ask Aunt Rose who wrote this'),
                         ('source_type: photo', 'source_type: postcard')):
            with self.subTest(new):
                self.setUp()
                self.bring_in('letter-front.jpg', 'letter-back.jpg')
                self.edit('letter-front', 'source_type: photo', 'source_type: letter')
                self.edit('letter-back', old, new)
                before = self.tree()
                rc, said = self.file_all()
                self.assertEqual((rc, self.tree()), (EXIT_ERRORS, before), said)
                self.assertIn('letter-back.jpg has notes of its own', said)

    def test_the_same_type_in_both_notes_is_nothing_to_lose(self) -> None:
        self.bring_in('letter-front.jpg', 'letter-back.jpg')
        for stem in ('letter-front', 'letter-back'):
            self.edit(stem, 'source_type: photo', 'source_type: letter')
        rc, said = self.file_all()
        self.assertEqual((rc, self.filed()), (EXIT_CLEAN, [['letter-front.jpg', 'letter-back.jpg']]), said)

    def test_doing_what_the_message_says_files_the_two(self) -> None:
        for options in (['--type', 'letter'], ['--variants', 'one']):
            with self.subTest(options):
                self.setUp()
                self.bring_in('farm.jpg', 'farm-back.jpg')
                words = 'In the hand of Margaret Hartley.'
                self.edit('farm-back', '*(no notes came with this file)*', words)
                rc, said = self.file_all(*options)
                self.assertEqual((rc, self.filed()), (EXIT_ERRORS, []), said)
                self.assertIn('Copy what they say into farm.notes.md', said)
                self.assertIn('delete farm-back.notes.md', said)
                self.edit('farm', '*(no notes came with this file)*', words)
                self.notes('farm-back').unlink()
                rc, said = self.file_all(*options)
                self.assertEqual(rc, EXIT_CLEAN, said)
                [record] = (self.archive / 'sources').rglob('*.md')
                self.assertIn(words, record.read_text(encoding='utf-8'))
                self.assertEqual(len(self.record()['files']), 2)

    def test_a_second_letter_of_the_same_name_is_renamed_front_and_back(self) -> None:
        self.bring_in('letter-front.pdf', 'letter-back.pdf')
        self.assertEqual(self.file_all()[0], EXIT_CLEAN)
        for name in ('letter-front.pdf', 'letter-back.pdf'):
            self.drop(name, b'%PDF-1.4 another ' + name.encode())
        self.ingest()
        rc, shown, err = self.run_process('inbox/*', '--yes')
        told = shown + err
        self.assertIn('letter-back.pdf is its back, so give both the same new beginning, such as '
                      'letter-2-front.pdf and letter-2-back.pdf.', told)
        for side in ('front', 'back'):
            (self.inbox / f'letter-{side}.pdf').rename(self.inbox / f'letter-2-{side}.pdf')
        self.notes('letter-front').rename(self.notes('letter-2-front'))
        self.notes('letter-back').unlink()
        self.assertEqual(self.file_all()[0], EXIT_CLEAN)
        self.assertEqual(self.filed(), [['letter-2-front.pdf', 'letter-2-back.pdf'],
                                        ['letter-front.pdf', 'letter-back.pdf']])

    def test_empty_notes_of_a_back_go_with_a_photo_set(self) -> None:
        self.bring_in('farm.jpg', 'farm-back.jfif')
        rc, said = self.file_all('--variants', 'one')
        self.assertEqual(rc, EXIT_CLEAN, said)
        self.assertIn('nothing in it but the file name', said)
        self.assertEqual(self.filed(), [['farm.jpg', 'farm-back.jfif']])
        self.assertEqual([p.name for p in self.inbox.iterdir()], ['processed'])
        self.assertEqual(len(list((self.inbox / 'processed').iterdir())), 4)
        self.assertEqual(list((self.archive / 'photos').rglob('*.md')), [])

    def test_a_filing_that_is_undone_brings_the_notes_of_the_back_back(self) -> None:
        """They can hold the only word of what the scan was once called."""
        unlink = Path.unlink
        for folder in ('documents', 'photos/1880', 'inbox'):
            for options in (['--type', 'letter'], ['--variants', 'one']):
                if (folder, options[0]) in (('documents', '--variants'), ('photos/1880', '--type')):
                    continue
                with self.subTest(folder=folder, options=options):
                    self.setUp()
                    names = [f'{folder}/letter-{side}.jpg' for side in ('front', 'back')]
                    for name in names:
                        photo = self.put(name, picture(name))
                        photo.with_suffix('.notes.md').write_bytes(b'---\noriginal_filename: scan-002.jpg\n---\n')
                    before = self.contents()
                    gone = []

                    def held(path, *args, **kwargs):
                        if path.name == 'letter-front.notes.md' and len(gone) == 1:
                            gone.append('the front could not')
                            raise PermissionError(13, 'another program has it open', str(path))
                        unlink(path, *args, **kwargs)
                        gone.extend(['the back'] if path.name == 'letter-back.notes.md' and not gone else [])

                    with mock.patch.object(Path, 'unlink', held):
                        rc, out, err = self.run_process(*names, *options, '--yes')
                    self.assertEqual((rc, len(gone)), (EXIT_FAILURE, 2), out + err)
                    self.assertEqual(self.contents(), before)

    def contents(self) -> dict[str, bytes]:
        return {p.relative_to(self.archive).as_posix(): p.read_bytes() for p in self.archive.rglob('*')
                if p.is_file() and '.cache' not in p.parts}

    def test_a_notes_file_lying_where_the_back_lands_stays(self) -> None:
        his = self.put('documents/letter-back.notes.md', b'Ask Thomas Hartley about this one.\n')
        self.put('inbox/letter.jpg', JPEG)
        self.put('inbox/letter-back.jpg', JPEG + b'back')
        rc, out, err = self.run_process(str(self.inbox / 'letter.jpg'), '--type', 'letter')
        self.assertEqual(rc, EXIT_CLEAN, out + err)
        self.assertEqual(len(self.record()['files']), 2)
        self.assertEqual(his.read_bytes(), b'Ask Thomas Hartley about this one.\n')

    def test_a_back_that_is_already_in_the_documents_folder_stays_there(self) -> None:
        """Another record lists it, or it lies loose. The new front is filed alone."""
        for front in ('letter-front.jpg', 'letter.jpg'):
            for listed in (True, False):
                for pile in (False, True):
                    with self.subTest(front=front, listed=listed, pile=pile):
                        self.setUp()
                        back = self.put('documents/letter-back.jpg', picture('another letter'))
                        before = back.read_bytes()
                        if listed:
                            self.photo_record(('documents/letter-back.jpg', None), source_type='letter')
                        self.put(f'inbox/{front}', picture(front))
                        if pile:
                            self.put('inbox/farm.jpg', picture('farm'))
                            rc, said = self.file_all('--type', 'letter')
                        else:
                            rc, shown, err = self.run_process(f'inbox/{front}', '--type', 'letter', '--dry-run')
                            self.assertNotIn('letter-back', shown + err)
                            rc, out, err = self.run_process(f'inbox/{front}', '--type', 'letter')
                            said = out + err
                        self.assertEqual(rc, EXIT_CLEAN, said)
                        self.assertEqual(back.read_bytes(), before)
                        self.assertIn([front], self.filed())

    def test_a_back_on_a_record_stays_when_the_front_beside_it_is_filed(self) -> None:
        back = self.put('documents/letter-back.jpg', picture('another letter'))
        self.photo_record(('documents/letter-back.jpg', None), source_type='letter')
        self.put('documents/letter-front.jpg', picture('front'))
        before = self.tree()
        for options in (['--dry-run'], []):
            rc, out, err = self.run_process('documents/letter-front.jpg', '--type', 'letter', *options)
            self.assertEqual((rc, self.tree()), (EXIT_ERRORS, before), out + err)
            self.assertIn('a record lists it already', err)
        self.assertTrue(back.is_file())
        with self.assertRaisesRegex(process.ProcessError, 'a record lists it already'):
            process.process_document(self.archive, self.config, self.archive / 'documents/letter-front.jpg',
                                     source_type='letter', slug=None, title=None, source_date=None, dry_run=True)

    def run_printed(self, said: str, ending: str, naming: str = '') -> tuple[int, str]:
        """Run the one command in the output that ends so, before its `--root`, (and names that file),
        as he would paste it."""
        [command] = [c for c in re.findall(r'`([^`]+)`', said) if c.endswith(ending + self.root) and naming in f' {c} ']
        self.assertTrue(command.startswith(f'{fha_launcher()} process '), command)
        words = shlex.split(command.removeprefix(f'{fha_launcher()} process '))
        rc, out, err = self.run_process(*words, *(['--yes'] if len([w for w in words if '/' in w]) > 1 else []))
        return rc, out + err

    def test_the_printed_command_files_the_two_sides_and_no_other_photo(self) -> None:
        for name in ('letter', "Hartley's letter"):
            with self.subTest(name):
                self.setUp()
                for file in (f'{name}-front.jpg', f'{name}-back.pdf', 'farm.jpg'):
                    self.put(f'inbox/{file}', b'%PDF-1.4 back' if file.endswith('.pdf') else picture(file))
                _rc, said, _err = self.run_process('inbox/*', '--dry-run')
                self.assertIn(f'process {shell_quote(f"inbox/{name}-front.jpg")} --type letter{self.root}`', said)
                rc, said = self.run_printed(said, '--type letter')
                self.assertEqual((rc, self.filed()), (EXIT_CLEAN, [[f'{name}-front.jpg', f'{name}-back.pdf']]), said)
                self.assertTrue((self.inbox / 'farm.jpg').is_file())

    def test_the_printed_command_answers_for_one_set_of_photos_only(self) -> None:
        for answer, records in (('one', [['farm.jpg', 'farm-back.jpg']]), ('separate', [['farm-back.jpg'], ['farm.jpg']])):
            with self.subTest(answer):
                self.setUp()
                self.bring_in('farm.jpg', 'farm-back.jpg', 'house.jpg', 'house-b.jpg')
                _rc, said, _err = self.run_process('inbox/*', '--dry-run')
                rc, said = self.run_printed(said, f'--variants {answer}', ' inbox/farm.jpg ')
                self.assertEqual((rc, self.filed()), (EXIT_CLEAN, records), said)
                self.assertTrue((self.inbox / 'house-b.jpg').is_file())

    def test_a_printed_command_keeps_what_he_typed(self) -> None:
        self.put('inbox/farm.jpg', picture('farm'))
        self.put('inbox/farm-back.jpg', picture('back'))
        _rc, said, _err = self.run_process('inbox/*', '--date', '1901', '--dest', 'Farm visit', '--dry-run')
        rc, said = self.run_printed(said, '--variants one')
        self.assertEqual(rc, EXIT_CLEAN, said)
        self.assertEqual(self.record()['source_date'], '1901')
        self.assertEqual([f['file'] for f in self.record()['files']],
                         ['photos/Farm visit/farm.jpg', 'photos/Farm visit/farm-back.jpg'])

    def test_the_command_for_a_letter_keeps_what_fits_a_letter(self) -> None:
        self.put('inbox/letter-front.jpg', picture('front'))
        self.put('inbox/letter-back.pdf', b'%PDF-1.4 back')
        _rc, said, _err = self.run_process('inbox/*', '--date', '1901', '--physical-location', 'Aunt Ruth',
                                           '--dest', 'Farm visit', '--dry-run')
        rc, said = self.run_printed(said, f'--physical-location {shell_quote("Aunt Ruth")}')
        self.assertEqual(rc, EXIT_CLEAN, said)
        record = self.record()
        self.assertEqual((record['source_type'], record['source_date'], len(record['files'])), ('letter', '1901', 2))
        self.assertEqual(record['physical_location']['holder'], 'Aunt Ruth')

    def test_a_set_with_notes_of_its_own_gets_a_command_for_that_set(self) -> None:
        self.bring_in('farm.jpg', 'farm-back.jpg', 'house.jpg')
        self.edit('farm-back', '*(no notes came with this file)*', 'In the hand of Margaret Hartley.')
        _rc, said, _err = self.run_process('inbox/*', '--variants', 'one', '--dry-run')
        rc, said = self.run_printed(said, '--variants separate')
        self.assertEqual((rc, self.filed()), (EXIT_CLEAN, [['farm-back.jpg'], ['farm.jpg']]), said)

    def test_two_sides_that_would_be_two_records_are_named_with_the_way_to_join_them(self) -> None:
        for front, back, name in (('Thomas J front.jpg', 'Thomas J back.jpg', 'Thomas-J-scan'),
                                  ('front (1).jpg', 'back (1).jpg', '1'), ('front.jpg', 'back.pdf', 'scan'),
                                  ('Müller 1b front.jpg', 'müller 1b Back.jpg', 'Müller-1b-scan')):
            with self.subTest(front):
                self.setUp()
                self.put(f'inbox/{front}', picture(front))
                self.put(f'inbox/{back}', picture(back))
                rc, said, err = self.run_process('inbox/*', '--type', 'letter', '--dry-run')
                self.assertEqual(rc, EXIT_CLEAN, said + err)
                self.assertIn(f'inbox/{front} and inbox/{back} would be two records', said)
                new = [f'{name}-front.jpg', f'{name}-back{Path(back).suffix}']
                self.assertIn(' and '.join(new), said)
                for old, to in zip((front, back), new):
                    (self.inbox / old).rename(self.inbox / to)
                rc, said = self.file_all('--type', 'letter')
                self.assertEqual((rc, self.filed()), (EXIT_CLEAN, [new]), said)

    def test_two_captured_sides_are_joined_by_doing_what_the_line_says(self) -> None:
        self.bring_in('Thomas J front.jpg', 'Thomas J back.jpg')
        _rc, said, _err = self.run_process('inbox/*', '--type', 'letter', '--dry-run')
        self.assertIn('Give thomas-j-front.notes.md the name thomas-j-scan-front.notes.md', said)
        self.assertIn('Copy anything you wrote in thomas-j-back.notes.md', said)
        self.notes('thomas-j-back').unlink()
        for old in ('front.jpg', 'back.jpg', 'front.notes.md'):
            (self.inbox / f'thomas-j-{old}').rename(self.inbox / f'thomas-j-scan-{old}')
        rc, said = self.file_all('--type', 'letter')
        self.assertEqual((rc, len(self.filed())), (EXIT_CLEAN, 1), said)
        self.assertEqual(len(self.record()['files']), 2)

    def test_nothing_is_said_of_names_that_differ_in_more_than_the_side(self) -> None:
        for name in ('Thomas J front.jpg', 'Margaret back.jpg', 'backyard.jpg', 'frontyard.jpg'):
            self.put(f'inbox/{name}', picture(name))
        _rc, said, _err = self.run_process('inbox/*', '--type', 'letter', '--dry-run')
        self.assertNotIn('two sides', said)


if __name__ == '__main__':
    unittest.main()
