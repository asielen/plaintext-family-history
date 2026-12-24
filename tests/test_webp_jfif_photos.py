"""Tests for photos saved from a website as `.jfif`, `.jpe` or `.webp`.

Chrome on Windows saves a photo as `.jfif`, and many sites serve `.webp`. Such a
photo belongs in the photo library with every other one. A `.jfif` or `.jpe` is a
JPEG under another name, so its copy in the archive is named `.jpg`, with the old
name kept in the record. A `.webp` is kept exactly as it was saved.

Run: py -3.14 -m pytest tests/test_webp_jfif_photos.py   (from the repo root)
"""

import contextlib
import importlib.util
import io
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))
sys.path.insert(0, str(ROOT))

import _lib
import capture
import doctor
import find
import index
import lint
import packet
import photoindex
import process
import source
from _lib import EXIT_CLEAN, EXIT_ERRORS, OriginalBackup, photoindex_status, read_record
from keyword_fixture_files import EXIFTOOL, fixture_bytes, read_fields
from tests import test_loose_files
from tests.test_process import FakePhotoStore

JPEG = fixture_bytes('.jpg')
WEBP = fixture_bytes('.webp')
PNG = fixture_bytes('.png')
SID = 's-abc123defg'


class PhotoKindBase(test_loose_files.LooseBase):
    def setUp(self) -> None:
        super().setUp()
        self.store = FakePhotoStore()
        for name, fake in (('_run_exiftool_read_keywords', self.store.read),
                           ('_run_exiftool_embed_source', self.store.embed),
                           ('_run_exiftool_remove_source', self.store.remove)):
            patch = mock.patch.object(process, name, fake)
            patch.start()
            self.addCleanup(patch.stop)

    def put(self, rel: str, data: bytes) -> Path:
        path = self.archive / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def run_process(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = process._standalone_main([*argv, '--root', str(self.archive)])
        return rc, out.getvalue(), err.getvalue()

    def record(self) -> dict:
        path, = (self.archive / 'sources').rglob('*.md')
        return read_record(path)['meta']

    def photo_record(self, *files: tuple[str, str | None], source_type: str = 'photo') -> None:
        """A photo source listing each (path, original name); the first is the main file."""
        listed = ''.join(f'  - file: {alias}\n' + ('' if i else '    is_primary: true\n')
                         + (f'    original_filename: {old}\n' if old else '')
                         for i, (alias, old) in enumerate(files))
        self.put(f'sources/photos/farm_{SID}.md', (
            f'---\nid: {SID}\ntitle: Farm\nsource_type: {source_type}\nfiles:\n{listed}---\n\n'
            '## Claims\n```yaml\n```\n\n## Notes\n').encode())


class CaptureTests(PhotoKindBase):
    def test_a_loose_jfif_comes_in_as_jpg_with_its_old_name_kept(self) -> None:
        for ext in ('.jfif', '.JPE'):
            with self.subTest(ext=ext):
                self.setUp()
                self.drop(f'Hartley Farm{ext}', JPEG)
                res, out, err = self.ingest()
                self.assertEqual((res.exit_code, err), (EXIT_CLEAN, ''))
                photo = self.inbox / 'hartley-farm.jpg'
                self.assertEqual(photo.read_bytes(), JPEG)
                self.assertIn(f'Hartley Farm{ext} is a JPEG photo under another name', out)
                self.assertIn('named hartley-farm.jpg', out)
                self.assertEqual(read_record(self.stubs()[0])['meta']['original_filename'], f'Hartley Farm{ext}')
                self.assertEqual((self.staging / '.ingested' / f'Hartley Farm{ext}').read_bytes(), JPEG)
                rc, _out, err = self.run_process(str(photo))
                self.assertEqual(rc, EXIT_CLEAN, err)
                entry, = self.record()['files']
                self.assertEqual((entry['file'], entry['original_filename']),
                                 ('photos/_from-archive/hartley-farm.jpg', f'Hartley Farm{ext}'))

    def test_a_dry_run_names_the_new_name_and_writes_nothing(self) -> None:
        self.drop('farm.jfif', JPEG)
        before = self.tree()
        _res, out, _err = self.ingest(dry_run=True)
        self.assertIn('[dry-run] farm.jfif is a JPEG photo under another name', out)
        self.assertEqual(self.tree(), before)

    def test_a_jfif_that_is_not_a_jpeg_keeps_its_name(self) -> None:
        self.drop('farm.jfif', PNG)
        _res, out, _err = self.ingest()
        self.assertTrue((self.inbox / 'farm.jfif').is_file())
        self.assertNotIn('is a JPEG', out)

    def test_a_loose_picture_of_any_kind_the_site_shows_comes_in(self) -> None:
        for name, data in (('farm.heif', b'\0\0\0\x18ftypheif' + bytes(40)),
                           ('farm.heic', b'\0\0\0\x18ftypheic' + bytes(40)),
                           ('farm.gif', b'GIF89a' + bytes(40)), ('farm.bmp', b'BM' + bytes(40))):
            with self.subTest(name=name):
                self.setUp()
                self.drop(name, data)
                res, _out, err = self.ingest()
                self.assertEqual((res.exit_code, err), (EXIT_CLEAN, ''))
                self.assertEqual((self.inbox / name).read_bytes(), data)

    def test_a_loose_webp_comes_in_as_it_is(self) -> None:
        self.drop('farm.webp', WEBP)
        res, _out, err = self.ingest()
        self.assertEqual((res.exit_code, err), (EXIT_CLEAN, ''))
        self.assertNotIn('original_filename', read_record(self.stubs()[0])['meta'])
        rc, _out, err = self.run_process(str(self.inbox / 'farm.webp'))
        self.assertEqual(rc, EXIT_CLEAN, err)
        self.assertEqual([f['file'] for f in self.record()['files']], ['photos/_from-archive/farm.webp'])
        self.assertEqual((self.archive / 'photos/_from-archive/farm.webp').read_bytes(), WEBP)

    def test_a_bundle_names_every_jfif_jpg_whether_or_not_it_has_a_page(self) -> None:
        files = {'farm.jfif': JPEG, 'farm.jpg': JPEG + b'x', 'farm-back.jpe': JPEG + b'y'}
        for page in (True, False):
            with self.subTest(page=page):
                self.setUp()
                folder = self.bundle('farm', {
                    'title': 'Hartley farm', 'source_type': 'photo',
                    'assets': [{'file': 'farm.jfif', 'role': 'front', 'is_primary': True},
                               {'file': 'farm.jpg', 'role': 'record'}, {'file': 'farm-back.jpe', 'role': 'back'}]})
                for name, data in files.items():
                    (folder / name).write_bytes(data)
                if page:
                    (folder / 'page.html').write_text('<html><title>Farm</title></html>', encoding='utf-8')
                res, out, err = self.ingest()
                self.assertEqual(res.exit_code, EXIT_CLEAN, err)
                self.assertIn('farm.jfif is a JPEG photo under another name, so its copy in the archive '
                              'is named farm-2.jpg', out)
                item = self.inbox / 'hartley-farm'
                self.assertEqual({p.name: p.read_bytes() for p in item.iterdir() if p.suffix != '.md'},
                                 {'farm-2.jpg': files['farm.jfif'], 'farm.jpg': files['farm.jpg'],
                                  'farm-back.jpg': files['farm-back.jpe']})
                listed = {f['file']: f for f in read_record(item / 'notes.md')['meta']['files']}
                self.assertEqual((listed['farm-2.jpg']['original_filename'], listed['farm-2.jpg']['is_primary']),
                                 ('farm.jfif', 'true'))
                self.assertNotIn('original_filename', listed['farm.jpg'])
                rc, _out, err = self.run_process(str(item))
                self.assertEqual(rc, EXIT_CLEAN, err)
                filed = {f['file'].rsplit('/', 1)[1]: f for f in self.record()['files']}
                self.assertEqual(set(filed), {'farm-2.jpg', 'farm.jpg', 'farm-back.jpg'})
                self.assertEqual((filed['farm-2.jpg']['original_filename'], filed['farm-2.jpg']['is_primary']),
                                 ('farm.jfif', 'true'))
                self.assertNotIn('original_filename', filed['farm.jpg'])


class ProcessTests(PhotoKindBase):
    def test_a_jfif_from_the_inbox_is_filed_as_a_jpg_photo(self) -> None:
        self.put('inbox/farm.jfif', JPEG)
        rc, out, err = self.run_process(str(self.inbox / 'farm.jfif'), '--dry-run')
        self.assertEqual(rc, EXIT_CLEAN, err)
        self.assertIn('[dry-run] farm.jfif is a JPEG photo under another name', out)
        self.assertEqual(list((self.archive / 'photos').rglob('*')), [])
        rc, out, err = self.run_process(str(self.inbox / 'farm.jfif'))
        self.assertEqual(rc, EXIT_CLEAN, err)
        self.assertIn('is named farm.jpg. The photo itself is not changed.', out)
        self.assertEqual((self.archive / 'photos/_from-archive/farm.jpg').read_bytes(), JPEG)
        self.assertEqual((self.inbox / 'processed' / 'farm.jfif').read_bytes(), JPEG)
        meta = self.record()
        self.assertEqual(meta['source_type'], 'photo')
        self.assertEqual(meta['files'], [{'file': 'photos/_from-archive/farm.jpg', 'is_primary': 'true',
                                          'original_filename': 'farm.jfif'}])

    def test_a_taken_name_is_refused_and_nothing_moves(self) -> None:
        self.put('photos/_from-archive/farm.jpg', JPEG + b'other')
        self.put('inbox/farm.jfif', JPEG)
        before = self.tree()
        rc, _out, err = self.run_process(str(self.inbox / 'farm.jfif'))
        self.assertEqual(rc, EXIT_ERRORS)
        self.assertIn('farm.jfif is a JPEG, so it is filed as farm.jpg, and destination already exists', err)
        self.assertEqual(self.tree(), before)

    def test_a_record_saved_as_jfif_is_a_jpg_document_with_its_back(self) -> None:
        self.put('inbox/card.jfif', JPEG)
        self.put('inbox/card-back.jfif', JPEG + b'b')
        rc, _out, err = self.run_process(str(self.inbox / 'card.jfif'), '--type', 'census')
        self.assertEqual(rc, EXIT_CLEAN, err)
        front, back = self.record()['files']
        self.assertEqual((front['original_filename'], back['original_filename'], back['role']),
                         ('card.jfif', 'card-back.jfif', 'back'))
        for entry in (front, back):
            self.assertRegex(entry['file'], r'^documents/census/.*\.jpg$')
            self.assertTrue((self.archive / entry['file']).is_file())

    def test_a_jfif_that_is_not_a_jpeg_is_a_document_as_before(self) -> None:
        self.put('inbox/farm.jfif', b'<html>')
        rc, _out, err = self.run_process(str(self.inbox / 'farm.jfif'))
        self.assertEqual(rc, EXIT_CLEAN, err)
        self.assertRegex(self.record()['files'][0]['file'], r'^documents/.*\.jfif$')

    def test_a_file_already_in_the_library_or_the_documents_keeps_its_ending(self) -> None:
        for rel in ('photos/1920/farm.jfif', 'documents/letters/farm.jfif'):
            with self.subTest(rel=rel):
                self.setUp()
                rc, out, err = self.run_process(str(self.put(rel, JPEG)))
                self.assertEqual(rc, EXIT_CLEAN, err)
                self.assertEqual(Path(self.record()['files'][0]['file']).suffix, '.jfif')
                self.assertNotIn('is a JPEG', out)

    def test_more_files_a_jfif_back_as_jpg(self) -> None:
        self.put('inbox/farm.jpg', JPEG)
        self.assertEqual(self.run_process(str(self.inbox / 'farm.jpg'))[0], EXIT_CLEAN)
        self.put('inbox/farm-back.jfif', JPEG + b'b')
        rc, _out, err = self.run_process('photos/_from-archive/farm.jpg', '--more', 'inbox/farm-back.jfif', 'back')
        self.assertEqual(rc, EXIT_CLEAN, err)
        self.assertEqual(self.record()['files'][1], {'file': 'photos/_from-archive/farm-back.jpg', 'role': 'back',
                                                     'original_filename': 'farm-back.jfif'})

    def captured_back(self) -> None:
        """A back that `fha capture` brought in as `.jpg`, with its notes file."""
        self.put('inbox/farm-back.jpg', JPEG + b'b')
        self.put('inbox/farm-back.notes.md', b'---\ntitle: Farm back\noriginal_filename: farm-back.jfif\n---\n')

    def test_more_keeps_the_name_a_captured_file_was_saved_under(self) -> None:
        for source_type, root in (('photo', 'photos'), ('letter', 'documents')):
            with self.subTest(source_type=source_type):
                self.setUp()
                self.put('inbox/farm.jpg', JPEG)
                self.assertEqual(self.run_process(str(self.inbox / 'farm.jpg'), '--type', source_type)[0], EXIT_CLEAN)
                self.captured_back()
                rc, _out, err = self.run_process(self.record()['files'][0]['file'],
                                                 '--more', 'inbox/farm-back.jpg', 'back')
                self.assertEqual(rc, EXIT_CLEAN, err)
                back = self.record()['files'][1]
                self.assertEqual((back['file'].split('/')[0], back['original_filename']), (root, 'farm-back.jfif'))

    def test_a_captured_back_found_beside_its_front_keeps_the_name_it_was_saved_under(self) -> None:
        self.put('inbox/farm.jpg', JPEG)
        self.captured_back()
        rc, _out, err = self.run_process(str(self.inbox / 'farm.jpg'), '--type', 'letter')
        self.assertEqual(rc, EXIT_CLEAN, err)
        self.assertEqual(self.record()['files'][1]['original_filename'], 'farm-back.jfif')

    def test_a_front_and_back_dropped_in_together_are_filed_as_one(self) -> None:
        """`fha capture --ingest` writes a notes file beside each, with nothing in it but the file name."""
        for name in ('letter-front.jpg', 'letter-back.jpg'):
            self.put(f'inbox/{name}', JPEG + name.encode())
            self.put(f'inbox/{Path(name).stem}.notes.md', (
                f'---\ntitle: {Path(name).stem.replace("-", " ")}\nsource_type: photo\nneeds_info: true\n'
                'needs_info_reason: filed from a bare file; no title, date or people recorded\n---\n\n'
                '*(no notes came with this file)*\n').encode())
        for command in ([str(self.inbox / 'letter-front.jpg')], [str(self.inbox / '*.*')]):
            rc, out, err = self.run_process(*command, '--type', 'letter', '--dry-run')
            self.assertEqual(rc, EXIT_CLEAN, out + err)
        rc, _out, err = self.run_process(str(self.inbox / 'letter-front.jpg'), '--type', 'letter')
        self.assertEqual(rc, EXIT_CLEAN, err)
        self.assertEqual([f['original_filename'] for f in self.record()['files']], ['letter-front.jpg', 'letter-back.jpg'])
        self.assertEqual([p.name for p in self.inbox.iterdir()], ['processed'])
        self.assertEqual(len(list((self.inbox / 'processed').iterdir())), 4)
        self.assertEqual([p for p in (self.archive / 'documents').rglob('*.md')], [])

    def test_a_back_with_words_of_its_own_is_not_taken_without_them(self) -> None:
        for front in ('title: Farm back\ncitation: Page 2\n---\n', 'title: The barn in 1912\n---\n',
                      'title: Farm back\n---\n\nIn the hand of Margaret Cole.\n'):
            with self.subTest(front):
                self.setUp()
                self.put('inbox/farm.jpg', JPEG)
                self.captured_back()
                self.put('inbox/farm-back.notes.md', ('---\n' + front).encode())
                before = self.tree()
                rc, _out, err = self.run_process(str(self.inbox / 'farm.jpg'), '--type', 'letter')
                self.assertEqual((rc, self.tree()), (EXIT_ERRORS, before))
                self.assertIn('farm-back.jpg has notes of its own', err)

    def test_a_bundle_folder_made_by_hand_files_its_jfif_as_jpg(self) -> None:
        self.put('inbox/farm/notes.md', b'---\ntitle: Hartley farm\n---\n\nThe farm.\n')
        self.put('inbox/farm/farm.jfif', JPEG)
        self.put('inbox/farm/farm.webp', WEBP)
        rc, out, err = self.run_process(str(self.inbox / 'farm'))
        self.assertEqual(rc, EXIT_CLEAN, err)
        self.assertIn('is named farm.jpg', out)
        self.assertEqual({f['file']: f.get('original_filename') for f in self.record()['files']},
                         {'photos/_from-archive/farm.jpg': 'farm.jfif', 'photos/_from-archive/farm.webp': None})


class WrongShelfTests(PhotoKindBase):
    """Photos an earlier fha filed with the documents: listed, then moved."""

    def found(self) -> list[str]:
        res = doctor.run_doctor(self.archive, self.config)
        listed = any(c['id'] == 'photos_filed_as_documents' for c in res.data['checks'])
        lines = [ln for ln in res.data['lines'] if ln.startswith('photo with the documents')]
        self.assertEqual(listed, bool(lines))
        return lines

    def test_doctor_lists_them_and_its_command_moves_them(self) -> None:
        jfif, webp = f'documents/photos/farm_{SID}.jfif', f'documents/photos/farm-back_{SID}.webp'
        self.put(jfif, JPEG)
        self.put(webp, WEBP)
        self.photo_record((jfif, 'Hartley Farm.jfif'), (webp, None))
        lines = self.found()
        self.assertEqual(len(lines), 2)
        for line, name in zip(lines, (jfif, webp)):
            self.assertIn(f'process refile {SID} --to photos --file {Path(name).name} ', line)
            self.assertIn('--dry-run', line)
        before = self.tree()
        rc, out, err = self.run_process('refile', SID, '--to', 'photos', '--file', Path(jfif).name, '--dry-run')
        self.assertEqual((rc, self.tree()), (EXIT_CLEAN, before), err)
        self.assertIn('Hartley Farm.jpg', out)
        for name in (jfif, webp):
            rc, _out, err = self.run_process('refile', SID, '--to', 'photos', '--file', Path(name).name)
            self.assertEqual(rc, EXIT_CLEAN, err)
        entries = self.record()['files']
        self.assertEqual([e['file'] for e in entries],
                         ['photos/_from-archive/Hartley Farm.jpg', 'photos/_from-archive/farm-back.webp'])
        self.assertEqual(entries[0]['original_filename'], 'Hartley Farm.jfif')
        for entry, data in zip(entries, (JPEG, WEBP)):
            path = self.archive / entry['file']
            self.assertEqual(path.read_bytes(), data)
            self.assertIn(f'SOURCE: {SID}', self.store.read(path))
        self.assertEqual(self.found(), [])

    def test_a_jfif_first_filed_as_a_document_enters_the_library_as_jpg(self) -> None:
        self.put('inbox/farm.jfif', JPEG)
        rc, _out, err = self.run_process(str(self.inbox / 'farm.jfif'), '--type', 'letter')
        self.assertEqual(rc, EXIT_CLEAN, err)
        filed = Path(self.record()['files'][0]['file'])
        self.assertEqual((filed.parts[0], filed.suffix), ('documents', '.jpg'))
        sid = self.record()['id']
        rc, _out, err = self.run_process('refile', sid, '--to', 'photos')
        self.assertEqual(rc, EXIT_CLEAN, err)
        entry, = self.record()['files']
        self.assertEqual((entry['file'], entry['original_filename']),
                         ('photos/_from-archive/farm.jpg', 'farm.jfif'))
        self.assertEqual((self.archive / entry['file']).read_bytes(), JPEG)

    def test_a_record_or_a_file_that_is_no_jpeg_is_not_listed(self) -> None:
        page, odd = f'documents/photos/farm_{SID}.webp', f'documents/photos/farm_{SID}.jfif'
        self.put(page, WEBP)
        self.put(odd, b'<html>')
        self.photo_record((page, None), source_type='census')
        self.assertEqual(self.found(), [])
        self.photo_record((odd, None))
        self.assertEqual(self.found(), [])


class EveryToolTests(PhotoKindBase):
    def test_every_tool_goes_by_the_one_list_of_photo_kinds(self) -> None:
        site = SitePictureTests.load_site()
        held = _lib.PHOTO_EXTENSIONS
        self.assertEqual(held, _lib.PICTURE_SUFFIXES | _lib.CAMERA_RAW_SUFFIXES)
        self.assertEqual(site._IMAGE_SUFFIXES, _lib.PICTURE_SUFFIXES)
        self.assertEqual(packet._IMAGE_SUFFIXES, _lib.PICTURE_SUFFIXES)
        self.assertEqual(set(capture._LOOSE_SUFFIXES), _lib.PICTURE_SUFFIXES | {'.pdf'})
        # What the site can make a picture of, the catalog holds: that is where
        # the living people tagged in a photo are read from.
        self.assertEqual(site._PHOTO_SUFFIXES - site._NEVER_READ_SUFFIXES - held, frozenset())
        for ext in sorted(held):
            with self.subTest(ext=ext):
                self.assertTrue(_lib.is_catalogued_photo_name(f'farm{ext.upper()}'))
                self.assertTrue(_lib.is_back_scan_candidate(f'farm-back{ext}'))
                self.assertTrue(process._is_photo_ext(Path(f'farm{ext}')))
                self.assertTrue(source._is_image_alias(f'photos/farm{ext}'))
                self.assertIn(f"'%{ext}'", find._PHOTO_FILE_SQL)
                self.assertIn(ext[1:], lint._W137_EXTENSIONS)
                self.assertIn(ext, _lib.DOCUMENT_SUFFIXES)

    def test_a_webp_is_a_photo_to_every_tool_that_asks(self) -> None:
        self.assertTrue(_lib.is_catalogued_photo_name('farm.webp'))
        self.assertTrue(_lib.is_back_scan_candidate('farm-back.webp'))
        self.assertTrue(_lib.is_back_scan_candidate('farm-back.jfif'))
        self.assertTrue(process._document_takes_keyword(Path('census.webp')))
        self.assertTrue(source._is_image_alias('photos/farm.webp'))
        self.assertIn("'%.webp'", find._PHOTO_FILE_SQL)
        for name in ('farm.webp', 'farm.jfif', 'farm.jpe'):
            self.assertTrue(packet._is_image_path(Path(name)), name)

    def test_photos_in_the_library_before_an_update_only_need_a_scan(self) -> None:
        """The catalog reads as out of date, the ordinary state `fha photoindex`
        clears, and never as damaged."""
        self.put('photos/farm.jpg', JPEG)
        new = {'.webp': WEBP, '.jfif': JPEG, '.jpe': JPEG}
        for ext, data in new.items():
            self.put(f'photos/yard{ext}', data)
        before = _lib.PHOTO_EXTENSIONS - set(new)
        rows = mock.patch.object(photoindex, '_run_exiftool',
                                 lambda paths: [{'SourceFile': str(p)} for p in paths])
        with rows, contextlib.redirect_stdout(io.StringIO()):
            with mock.patch.object(_lib, 'PHOTO_EXTENSIONS', before):
                photoindex.run_scan(self.archive, self.config)
                self.assertEqual(photoindex_status(self.archive, self.config)[0], 'fresh')
            self.assertEqual(photoindex_status(self.archive, self.config)[0], 'stale')
            photoindex.run_scan(self.archive, self.config)
        self.assertEqual(photoindex_status(self.archive, self.config)[0], 'fresh')
        with contextlib.closing(sqlite3.connect(self.archive / '.cache' / 'photos.sqlite')) as conn:
            held = {path for path, in conn.execute('SELECT path FROM photos')}
        self.assertEqual(held, {'photos/farm.jpg', *(f'photos/yard{ext}' for ext in new)})

    @unittest.skipUnless(EXIFTOOL, 'exiftool is not installed')
    def test_exiftool_reads_and_writes_keywords_under_every_jpeg_name(self) -> None:
        backup = OriginalBackup(self.archive, self.config)
        for ext in sorted(_lib.JPEG_SUFFIXES):
            with self.subTest(ext=ext):
                photo = self.put(f'photos/farm{ext}', JPEG)
                self.assertIsNone(_lib.write_embedded_keywords(
                    photo, add=['SOURCE: ' + SID], backup=backup, command='fha process'))
                self.assertEqual(read_fields(photo), dict.fromkeys(
                    ('IPTC:Keywords', 'XMP-dc:Subject', 'XMP-lr:HierarchicalSubject'), ['SOURCE: ' + SID]))
                self.assertEqual(_lib.read_embedded_keywords(photo, command='fha process'), ['SOURCE: ' + SID])

    def test_an_exiftool_too_old_for_webp_says_what_to_do(self) -> None:
        photo = self.put('photos/farm.webp', WEBP)
        backup = OriginalBackup(self.archive, self.config)
        for text in ('Error: Writing of WEBP files is not yet supported - farm.webp',
                     "Error: Can't currently write RIFF WEBP files - farm.webp"):
            proc = subprocess.CompletedProcess([], 1, '    0 image files updated\n', text)
            with mock.patch.object(_lib.subprocess, 'run', return_value=proc):
                err = _lib.write_embedded_keywords(photo, add=['SOURCE: ' + SID], backup=backup, command='fha process')
                self.assertIn('too old to write into a WebP photo. Install the current version', err)
                err = photoindex._run_exiftool_write_comment([(photo, 'Farm')], backup=backup)[photo]
                self.assertIn('too old to write into a WebP photo', err)

    @unittest.skipUnless(EXIFTOOL, 'exiftool is not installed')
    def test_a_real_webp_takes_a_keyword_and_a_summary(self) -> None:
        photo = self.put('photos/farm.webp', WEBP)
        backup = OriginalBackup(self.archive, self.config)
        self.assertIsNone(_lib.write_embedded_keywords(
            photo, add=['SOURCE: ' + SID, 'Łódź'], backup=backup, command='fha process'))
        self.assertEqual(read_fields(photo), {
            'IPTC:Keywords': [], 'XMP-dc:Subject': ['SOURCE: ' + SID, 'Łódź'],
            'XMP-lr:HierarchicalSubject': ['SOURCE: ' + SID, 'Łódź']})
        self.assertIsNone(photoindex._run_exiftool_write_comment([(photo, 'The farm')], backup=backup)[photo])
        said = subprocess.run(['exiftool', '-s3', '-UserComment', str(photo)], capture_output=True, text=True)
        self.assertEqual(said.stdout.strip(), 'The farm')


class SitePictureTests(unittest.TestCase):
    @staticmethod
    def load_site():
        """`tools/site.py`, whose name Python's own `site` module has."""
        if 'fha_site_webp' not in sys.modules:
            spec = importlib.util.spec_from_file_location('fha_site_webp', ROOT / 'tools' / 'site.py')
            sys.modules['fha_site_webp'] = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(sys.modules['fha_site_webp'])
        return sys.modules['fha_site_webp']

    @classmethod
    def setUpClass(cls) -> None:
        cls.site = cls.load_site()

    def test_a_photo_of_someone_living_is_held_back_whatever_its_ending(self) -> None:
        """Each kind once with a living person tagged in it and once with nobody:
        the shared site shows the second and holds no trace of the first."""
        kinds = {'jpg': JPEG, 'jfif': JPEG, 'jpe': JPEG, 'webp': WEBP}
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / 'archive'
            for folder in ('photos', 'documents', 'inbox', 'people', 'sources/photos'):
                (root / folder).mkdir(parents=True)
            (root / 'fha.yaml').write_text('roots:\n  photos: photos\n  documents: documents\n', encoding='utf-8')
            (root / 'people' / 'hartley__margaret_p-aaaaaaaaaa.md').write_text(
                '---\nid: p-aaaaaaaaaa\nname: Margaret Hartley\nliving: true\n---\n\n# Margaret Hartley\n',
                encoding='utf-8')
            tagged = {}
            for n, (ext, data) in enumerate(kinds.items()):
                for who, code in (('living', 'b'), ('nobody', 'c')):
                    sid = f's-{code * 9}{n + 2}'
                    photo = root / 'photos' / f'{who}{n}.{ext}'
                    photo.write_bytes(data)
                    tagged[photo.name] = [f'SOURCE: {sid}'] + (['p-aaaaaaaaaa'] if who == 'living' else [])
                    (root / 'sources' / 'photos' / f'{who}-{ext}_{sid}.md').write_text(
                        f'---\nid: {sid}\ntitle: Farm\nsource_type: photo\nfiles:\n  - file: photos/{photo.name}\n'
                        '    is_primary: true\n---\n\n## Claims\n```yaml\n```\n', encoding='utf-8')
            rows = mock.patch.object(photoindex, '_run_exiftool', lambda paths: [
                {'SourceFile': str(p), 'XMP-dc:Subject': tagged[Path(p).name]} for p in paths])
            config = _lib.load_fha_yaml(root, strict=True)
            with rows, contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                index.build_index(root, config)
                photoindex.run_scan(root, config)
                res = self.site.run_site(root, root / 'out', linked=False)
            self.assertEqual(res['status'], 'ok', res['messages'])
            media = {p.parent.name for p in (root / 'out' / 'media').rglob('*') if p.is_file()}
            for n, ext in enumerate(kinds):
                with self.subTest(ext=ext):
                    self.assertNotIn(f's-{"b" * 9}{n + 2}', media)
                    self.assertIn(f's-{"c" * 9}{n + 2}', media)

    def test_the_site_draws_these_photos(self) -> None:
        for name in ('farm.webp', 'farm.jfif', 'farm.jpe'):
            self.assertEqual(self.site._file_word(name), 'Picture')

    def test_the_shared_copy_holds_no_caption_or_place(self) -> None:
        try:
            from PIL import Image
        except ImportError:
            self.skipTest('Pillow is not installed')
        with tempfile.TemporaryDirectory() as td:
            photo, copy = Path(td) / 'farm.webp', Path(td) / 'copy.jpg'
            exif = Image.Exif()
            exif[0x010E] = 'Secret caption'
            exif.get_ifd(0x8825)[1] = 'N'
            exif.get_ifd(0x8825)[2] = (41.0, 30.0, 0.0)
            Image.new('RGB', (900, 600), (150, 120, 80)).save(
                photo, 'WEBP', exif=exif, xmp=b'<x:xmpmeta>Secret keyword</x:xmpmeta>')
            self.assertIn(b'Secret keyword', photo.read_bytes())
            self.assertTrue(self.site._make_derivative(photo, copy, 300))
            self.assertNotIn(b'Secret', copy.read_bytes())
            with Image.open(copy) as im:
                self.assertEqual((im.format, max(im.size), dict(im.getexif())), ('JPEG', 300, {}))


if __name__ == '__main__':
    unittest.main()
