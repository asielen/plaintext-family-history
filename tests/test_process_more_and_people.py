"""`fha process --more` named by a source's id and out of a capture folder,
`--people` on documents and capture folders, and what becomes of the lines of a
notes file (TOOLING §6).

No exiftool is run: the keyword seams are the in-memory `FakePhotoStore`.
"""
import argparse
import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT))

import process
from _lib import EXIT_CLEAN, EXIT_ERRORS, link_field_refs, read_record
from tests.test_process import FakePhotoStore, _make_archive

SID = 's-4f5f215e60'
THOMAS = 'p-de957bcda1'


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.archive = _make_archive(Path(self._tmp.name).resolve())
        self.store = FakePhotoStore()
        for name, fake in (('_run_exiftool_read_keywords', self.store.read),
                           ('_run_exiftool_embed_source', self.store.embed),
                           ('_run_exiftool_remove_source', self.store.remove)):
            self.addCleanup(setattr, process, name, getattr(process, name))
            setattr(process, name, fake)

    def run_process(self, *argv):
        parser = argparse.ArgumentParser()
        process._add_arguments(parser)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = process._run_process(parser.parse_args([*argv, '--root', str(self.archive)]))
        return rc, out.getvalue(), err.getvalue()

    def file(self, rel, data=b'data'):
        path = self.archive / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def person(self, pid=THOMAS, name='Thomas Hartley'):
        self.file(f'people/hartley__thomas_{pid}.md',
                  f'---\nid: {pid}\nname: {name}\n---\n'.encode())

    def source(self, files):
        self.file(f'sources/letter/lodge-letter_{SID}.md', (
            f'---\nid: {SID}\ntitle: Lodge letter\nsource_type: letter\npeople: []\n{files}---\n\n'
            '## Claims\n```yaml\n```\n\n## Notes\n').encode())

    def filed_letter(self):
        self.file(f'documents/letter/lodge-letter_{SID}.txt')
        self.source(f'files:\n  - file: documents/letter/lodge-letter_{SID}.txt\n    is_primary: true\n')

    def record(self, sid=None):
        for path in (self.archive / 'sources').rglob('*.md'):
            if sid is None or sid in path.name:
                return read_record(path)
        self.fail('no source record')


class MoreById(Base):
    def test_the_source_id_finds_its_main_file(self):
        self.filed_letter()
        self.file('inbox/envelope.txt')
        rc, out, err = self.run_process(SID, '--more', 'inbox/envelope.txt', 'envelope')
        self.assertEqual((rc, err), (EXIT_CLEAN, ''))
        self.assertIn('Lodge letter', out)
        files = self.record()['meta']['files']
        self.assertEqual([f.get('role') for f in files], [None, 'envelope'])
        self.assertTrue((self.archive / files[1]['file']).is_file())

    def test_an_id_with_no_source_says_how_to_find_it(self):
        self.file('inbox/envelope.txt')
        rc, _out, err = self.run_process(SID, '--more', 'inbox/envelope.txt', 'envelope')
        self.assertEqual(rc, EXIT_ERRORS)
        self.assertIn(f'fha find {SID}', err)
        self.assertTrue((self.archive / 'inbox/envelope.txt').is_file())

    def test_a_source_with_no_file_or_a_missing_one_is_refused(self):
        self.file('inbox/envelope.txt')
        self.source('')
        self.assertIn('lists no file', self.run_process(SID, '--more', 'inbox/envelope.txt', 'x')[2])
        self.source('files:\n  - file: documents/letter/gone.txt\n    is_primary: true\n')
        self.assertIn('fha reconcile', self.run_process(SID, '--more', 'inbox/envelope.txt', 'x')[2])


class MoreOutOfACaptureFolder(Base):
    main = f'documents/letter/lodge-letter_{SID}.txt'

    def setUp(self):
        super().setUp()
        self.filed_letter()
        self.notes = self.file('inbox/deed/notes.md', (
            b'---\ntitle: Deed\nfiles:\n  - file: record.txt\n    role: record:b\n'
            b'    original_filename: download.txt\n---\nMy notes.\n'))
        self.file('inbox/deed/record.txt')

    def test_the_last_file_takes_the_notes_with_it(self):
        rc, out, err = self.run_process(self.main, '--more', 'inbox/deed/record.txt', 'record:b')
        self.assertEqual((rc, err), (EXIT_CLEAN, ''))
        self.assertFalse((self.archive / 'inbox/deed').exists())
        parked = self.archive / 'inbox/processed/deed'
        self.assertEqual(sorted(p.name for p in parked.iterdir()), ['notes.md', 'record.txt'])
        self.assertIn('not added to the record', out)
        self.assertIn('role: record, copy: b', out)

    def test_the_label_and_first_name_in_the_notes_are_kept(self):
        self.run_process(self.main, '--more', 'inbox/deed/record.txt', 'record')
        entry = self.record()['meta']['files'][1]
        self.assertEqual((entry['role'], entry['copy'], entry['original_filename']),
                         ('record', 'b', 'download.txt'))

    def test_a_file_nobody_filed_stays_in_the_inbox_with_its_notes(self):
        self.file('inbox/deed/page.txt')
        rc, out, _err = self.run_process(self.main, '--more', 'inbox/deed/record.txt', 'record:b')
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertIn('Still waiting in inbox/deed: page.txt', out)
        self.assertEqual(sorted(p.name for p in (self.archive / 'inbox/deed').iterdir()),
                         ['notes.md', 'page.txt'])

    def test_a_preview_moves_nothing(self):
        rc, out, _err = self.run_process(self.main, '--more', 'inbox/deed/record.txt', 'record:b', '--dry-run')
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertIn('inbox/processed/deed/notes.md', out)
        self.assertTrue(self.notes.is_file())

    def test_a_folder_filed_whole_reads_the_label_too(self):
        rc, _out, err = self.run_process('inbox/deed', '--type', 'land-record')
        self.assertEqual((rc, err), (EXIT_CLEAN, ''))
        record = next((self.archive / 'sources/land-record').glob('*.md'))
        entry = read_record(record)['meta']['files'][0]
        self.assertEqual((entry['role'], entry['copy']), ('record', 'b'))


class PeopleOnEverything(Base):
    def setUp(self):
        super().setUp()
        self.person()

    def people_of(self, folder):
        meta = read_record(next((self.archive / 'sources' / folder).glob('*.md')))['meta']
        return link_field_refs(meta['people'])

    def test_a_document_lists_the_people(self):
        self.file('inbox/letter.txt')
        rc, _out, err = self.run_process('inbox/letter.txt', '--type', 'letter', '--people', THOMAS)
        self.assertEqual((rc, err), (EXIT_CLEAN, ''))
        self.assertEqual(self.people_of('letter'), [THOMAS])
        self.assertIn('Thomas Hartley', next((self.archive / 'sources/letter').glob('*.md')).read_text())

    def test_a_captured_folder_lists_them_and_tags_only_its_photos(self):
        self.file('inbox/farm/notes.md', b'---\ntitle: The farm\nsource_type: photo\n---\n')
        self.file('inbox/farm/farm.jpg', b'\xff\xd8\xff')
        self.file('inbox/farm/page.txt')
        rc, _out, err = self.run_process('inbox/farm', '--people', THOMAS)
        self.assertEqual(rc, EXIT_CLEAN, err)
        self.assertEqual(self.people_of('photos'), [THOMAS])
        photo = self.archive / 'photos/_from-archive/farm.jpg'
        self.assertIn(THOMAS, self.store.read(photo))
        self.assertEqual([p for p in self.store.keywords if p.endswith('.txt')], [])

    def test_a_capture_that_fails_takes_back_only_the_tags_it_added(self):
        self.file('inbox/farm/notes.md', b'---\ntitle: The farm\nsource_type: photo\n---\n')
        photo = self.file('inbox/farm/farm.jpg', b'\xff\xd8\xff')
        self.person('p-ab3c8f0e12', 'Ada Hartley')
        self.store.keywords[str(photo)] = [THOMAS]
        moved = self.archive / 'photos/_from-archive/farm.jpg'
        self.store.keywords[str(moved)] = [THOMAS]
        (self.archive / 'sources/photos').write_text('in the way')
        rc, _out, _err = self.run_process('inbox/farm', '--people', f'{THOMAS},p-ab3c8f0e12')
        self.assertNotEqual(rc, EXIT_CLEAN)
        self.assertEqual(self.store.read(moved), [THOMAS])
        self.assertTrue(photo.is_file())

    def test_a_source_kept_elsewhere_lists_them(self):
        self.file('inbox/deed.notes.md', b'---\ntitle: Deed\nasset_elsewhere: true\n'
                                         b'external_links: [https://example.org/deed]\n---\n')
        rc, _out, err = self.run_process('inbox/deed.notes.md', '--people', THOMAS)
        self.assertEqual((rc, err), (EXIT_CLEAN, ''))
        self.assertEqual(self.people_of('other'), [THOMAS])

    def test_a_folder_of_separate_photos_is_still_refused(self):
        self.file('photos/1880/farm.jpg', b'\xff\xd8\xff')
        rc, _out, err = self.run_process('photos/1880', '--people', THOMAS)
        self.assertEqual(rc, EXIT_ERRORS)
        self.assertIn('separate photos', err)


class NoLineOfHisNotesIsLost(Base):
    """fha deletes a notes file once the source is written, so what he wrote in it is in the record by then."""

    kinds = {
        'a photo': ('photos/Trip/farm.jpg',),
        'a document': ('inbox/farm.txt',),
        'a set': ('photos/Trip/farm.jpg', 'photos/Trip/farm-back.jpg'),
        'a folder': ('inbox/farm/page.txt',),
        'notes alone': (),
    }

    def filed_with(self, kind, lines, *options):
        """The record of one item of this kind whose notes say this at the top, and what its Notes say.
        What the preview said, and then the filing, is in `said`."""
        self.setUp()
        files = self.kinds[kind]
        for name in files:
            self.file(name, name.encode())
        name = files[0] if files else 'inbox/farm.notes.md'
        if kind == 'a folder':
            name = 'inbox/farm'
        elif not files:
            lines += 'asset_elsewhere: true\n'
        notes = 'inbox/farm/notes.md' if kind == 'a folder' else f'{name.partition(".")[0]}.notes.md'
        self.file(notes, f'---\n{lines}---\nWords below the line.\n'.encode())
        argv = [name, *(('--variants', 'one') if kind == 'a set' else ()), *options]
        self.said = [self.run_process(*argv, '--dry-run')[1]] if options else []
        rc, out, err = self.run_process(*argv)
        self.said.append(out)
        self.assertEqual((rc, (self.archive / notes).exists()), (EXIT_CLEAN, False), err)
        record = self.record()
        self.assertEqual(record['parse_errors'], [])
        return record['meta'], record['body'].split('## Notes\n', 1)[1]

    def test_what_a_record_has_no_field_for_is_in_its_notes_as_he_wrote_it(self):
        for kind in self.kinds:
            with self.subTest(kind):
                meta, notes = self.filed_with(kind, (
                    '# Ada told me this in 1994\n'
                    '## and Jan agrees\n'
                    'title: The farm   # he wrote #4 on the back\n'
                    'photographer: Uncle Jan\n'
                    'source_class: a print of a print\n'
                    'measurements:\n'
                    '  width: 20 cm\n'
                    '  # of the frame\n'
                    '  height: 30 cm\n'
                    'physical_location: {holder: Sam Rivera, as_of: 2025-05}\n'
                    'external_links: [{url: https://example.org/farm, accessed: 2026-05-02}]\n'
                    'story: |\n'
                    '  He bought it in 1888.\n'
                    '\n'
                    '  # 4 was his number.\n'))
                self.assertEqual(notes, (
                    'Words below the line.\n\n'
                    'Ada told me this in 1994\n'
                    'and Jan agrees\n\n'
                    'title: The farm   # he wrote #4 on the back\n\n'
                    'photographer: Uncle Jan\n\n'
                    'source_class: a print of a print\n\n'
                    'measurements:\n'
                    '  width: 20 cm\n'
                    '  of the frame\n'
                    '  height: 30 cm\n\n'
                    'story: |\n'
                    '  He bought it in 1888.\n'
                    '\n'
                    '  # 4 was his number.\n'))
                self.assertEqual((meta['title'], meta['source_class'], meta['physical_location'], meta['external_links']),
                                 ('The farm', 'original', {'holder': 'Sam Rivera', 'as_of': '2025-05'},
                                  [{'url': 'https://example.org/farm', 'accessed': '2026-05-02'}]))

    def test_what_fha_cannot_use_is_in_its_notes_under_a_name_it_reads_too(self):
        """Something it does not take there, or the same name twice: the last of them is the one it reads."""
        typed = ('people: Thomas Hartley', 'people: Margaret Cole', 'external_ids: LZ12-345',
                 'external_links:\n  - url: https://example.org/farm\n    note: Ada sent me this page',
                 'needs_info: who is the man on the left?', "asset_elsewhere: in Ruth's attic",
                 'noted: Ada read it to me', 'files:\n  - file: page.txt\n    note: the corner is torn',
                 'asset_path: E:/old box 3/farm.tif', 'original_filename: scan 12.jfif')
        used = {'a folder': (), 'notes alone': ('asset_path',)}
        for kind in self.kinds:
            with self.subTest(kind):
                _meta, notes = self.filed_with(kind, '\n'.join(typed) + '\n')
                has_a_place = ('people: Margaret', *used.get(kind, ('original_filename',)))
                self.assertEqual(notes.split('\n\n'), [
                    'Words below the line.', *(lines for lines in typed if not lines.startswith(has_a_place)),
                    'Captured people mentioned on source page (unreconciled): Margaret Cole\n'])

    def test_what_a_record_has_a_field_for_is_in_that_field(self):
        for kind in self.kinds:
            with self.subTest(kind):
                meta, notes = self.filed_with(kind, (
                    'source_type: letter\n'
                    'restricted: by-request\n'
                    'people: Thomas Hartley\n'
                    'physical_location: Aunt Rose\n'
                    'external_links: https://example.org/farm\n'
                    'needs_info_reason: who is the man on the left?\n'))
                self.assertEqual((meta['source_type'], meta['restricted'], meta['external_links'],
                                  meta['physical_location'], meta['needs_info'], meta['needs_info_reason']),
                                 ('letter', 'by-request', [{'url': 'https://example.org/farm'}],
                                  {'holder': 'Aunt Rose', 'as_of': process._today()[:7]},
                                  'true', 'who is the man on the left?'))
                self.assertIn('Thomas Hartley', notes)
                self.assertNotIn('T, h, o', notes)

    def test_what_an_option_replaces_is_said_and_is_in_its_notes(self):
        lines = 'title: The farm\nsource_date: 1888\nsource_type: letter\nexternal_links: https://example.org/farm\n'
        for kind in self.kinds:
            with self.subTest(kind):
                meta, notes = self.filed_with(
                    kind, lines, '--title', 'The old farm', '--date', '1900', '--type', 'census')
                self.assertEqual((meta['title'], meta['source_date'], meta['source_type'], notes), (
                    'The old farm', '1900', 'census',
                    'Words below the line.\n\ntitle: The farm\n\nsource_date: 1888\n\nsource_type: letter\n'))
                for said in self.said:
                    for words in ('its notes say The farm, and --title makes that The old farm\n',
                                  'its notes say 1888, and --date makes that 1900\n',
                                  'its notes say letter, and --type makes that census\n'):
                        self.assertEqual(said.count(words), 1, said)
                _meta, notes = self.filed_with(
                    kind, lines, '--title', 'The farm', '--date', '1888', '--type', 'letter')
                self.assertEqual((notes, [s for s in self.said if 'its notes say' in s]), ('Words below the line.\n', []))

    def test_who_keeps_the_original_is_not_lost_to_the_option(self):
        lines = 'physical_location:\n  holder: Aunt Ada\n  as_of: 2019-05\n'
        meta, notes = self.filed_with('a document', lines, '--physical-location', 'Aunt Ruth')
        self.assertEqual((meta['physical_location']['holder'], notes),
                         ('Aunt Ruth', f'Words below the line.\n\n{lines}'))
        for said in self.said:
            self.assertIn('its notes say Aunt Ada, and --physical-location makes that Aunt Ruth\n', said)
        meta, notes = self.filed_with('a document', lines, '--physical-location', 'Aunt Ada')
        self.assertEqual((meta['physical_location'], notes),
                         ({'holder': 'Aunt Ada', 'as_of': '2019-05'}, 'Words below the line.\n'))

    def test_a_line_end_of_another_program_does_not_lose_the_next_line(self):
        for end in ('\x85', '\u2028', '\u2029'):
            with self.subTest(ascii(end)):
                _meta, notes = self.filed_with(
                    'a document', f'title: The farm{end}  by the river\nphotographer: Uncle Jan\n')
                self.assertEqual(notes, 'Words below the line.\n\nphotographer: Uncle Jan\n')

    @unittest.skipUnless(os.name == 'nt', 'only Windows takes the two names for one file')
    def test_a_file_named_in_capitals_keeps_its_role(self):
        meta, _notes = self.filed_with('a folder', 'files:\n  - file: PAGE.TXT\n    role: transcript\n')
        self.assertEqual(meta['files'][0].get('role'), 'transcript')


if __name__ == '__main__':
    unittest.main()
