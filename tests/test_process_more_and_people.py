"""`fha process --more` named by a source's id and out of a capture folder, and
`--people` on documents and capture folders (TOOLING §6).

No exiftool is run: the keyword seams are the in-memory `FakePhotoStore`.
"""
import argparse
import contextlib
import io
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


if __name__ == '__main__':
    unittest.main()
