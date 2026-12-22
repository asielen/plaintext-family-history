"""Tests for loose files in the staging folder, and the `needs_info:` mark.

He drops a photo or a PDF straight into the capture folder, with no add-on and
no folder around it. `fha capture --ingest` brings it into the inbox under its
file name and marks it (TOOLING_INGESTION §6, SPEC §14), `fha process` carries
the mark to the record, and `fha lint` and `fha report` list the source until it
is described.

Run: python -m unittest tests.test_loose_files -v   (from the repo root)
"""

import argparse
import contextlib
import io
import json
import os
import shutil
import sqlite3
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile
import zlib
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import capture
import index
import lint
import packet
import process
import report
import source
from _lib import (EXIT_CLEAN, EXIT_ERRORS, EXIT_WARNINGS, load_fha_yaml, picture_fingerprint, read_record,
                  source_needs_details)
from tests.keyword_fixture_files import EXIFTOOL, fixture_bytes

PDF = b'%PDF-1.4\n% fictional probate file\n%%EOF\n'
MARK = {'needs_info': 'true', 'needs_info_reason': 'filed from a bare file; no title, date or people recorded'}


def _png(shade: int, text: bytes = b'') -> bytes:
    """A small real PNG; `text` adds a caption chunk, which is no part of the picture."""
    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack('>I', len(body)) + kind + body + struct.pack('>I', zlib.crc32(kind + body))
    rows = b''.join(b'\0' + bytes([shade, i, 9]) * 8 for i in range(8))
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', 8, 8, 8, 2, 0, 0, 0))
            + (chunk(b'tEXt', b'Comment\0' + text) if text else b'')
            + chunk(b'IDAT', zlib.compress(rows)) + chunk(b'IEND', b''))



def _retagged(pdf: bytes) -> bytes:
    """`pdf` as exiftool leaves it after writing a keyword."""
    return pdf + (b'%%BeginExifToolUpdate\n4 0 obj\n<<\n/Keywords (SOURCE: s-2b3c4d5e6f)\n>>\nendobj\nxref\n4 1\n'
                  b'0000000099 00000 n \ntrailer\n<<\n/Size 5\n>>\n%%EndExifToolUpdate %d\nstartxref\n99\n%%%%EOF\n'
                  % len(pdf))


# A changed page the way other programs save one: added at the end.
CHANGED_PAGE = b'3 0 obj\n<< /Type /Page /Rotate 90 >>\nendobj\ntrailer\n<< /Size 4 >>\nstartxref\n60\n%%EOF\n'


class LooseBase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.archive = Path(tmp.name) / 'archive'
        self.staging = Path(tmp.name) / 'staging'
        self.inbox = self.archive / 'inbox'
        for folder in (self.inbox, self.archive / 'photos', self.archive / 'documents', self.staging):
            folder.mkdir(parents=True)
        (self.archive / 'fha.yaml').write_text(
            'roots:\n  photos: photos\n  documents: documents\n', encoding='utf-8')
        self.config = load_fha_yaml(self.archive, strict=True)
        wait = mock.patch.object(capture, '_SETTLE_WAIT_SECONDS', 0)
        wait.start()
        self.addCleanup(wait.stop)

    def drop(self, name: str, data: bytes) -> Path:
        path = self.staging / name
        path.write_bytes(data)
        return path

    def ingest(self, **kwargs):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            res = capture.run_ingest(self.archive, self.config, staging_dir=str(self.staging), **kwargs)
        return res, out.getvalue(), err.getvalue()

    def stubs(self) -> list[Path]:
        return sorted(self.inbox.glob('*.notes.md'))

    def process(self, item: Path) -> Path:
        """`fha process` on an inbox item, without exiftool; the new record."""
        before = set((self.archive / 'sources').rglob('*.md'))
        args = argparse.Namespace(root=str(self.archive), file=str(item), source_type=None, title=None,
                                  slug=None, source_date=None, more=None, people=None, dry_run=False)
        with mock.patch.object(process, '_run_exiftool_embed_source', return_value=None), \
                mock.patch.object(process, '_run_exiftool_read_keywords', return_value=[]), \
                mock.patch.object(process, '_run_exiftool_remove_source', return_value=None), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(process.run_process(args).exit_code, EXIT_CLEAN)
        record, = set((self.archive / 'sources').rglob('*.md')) - before
        return record

    def catalog(self, *paths: Path) -> None:
        db = self.archive / '.cache' / 'photos.sqlite'
        db.parent.mkdir(exist_ok=True)
        conn = sqlite3.connect(db)
        conn.execute('CREATE TABLE photos(path TEXT PRIMARY KEY, size INTEGER, fingerprint TEXT)')
        conn.executemany('INSERT INTO photos VALUES (?, ?, ?)', [
            (p.relative_to(self.archive.resolve() if p.is_relative_to(self.archive.resolve()) else self.archive)
             .as_posix(), p.stat().st_size, picture_fingerprint(p)) for p in paths])
        conn.commit()
        conn.close()

    def filed(self, name: str = 'thomas_hartley-farm.png', data: bytes = _png(1)) -> Path:
        self.drop(name, data)
        self.ingest()
        stub, = self.stubs()
        return self.process(stub.with_name(stub.name.replace('.notes.md', Path(name).suffix)))

    def bundle(self, name: str, cap: dict, **files: bytes) -> Path:
        folder = self.staging / name
        folder.mkdir()
        (folder / 'capture.json').write_text(json.dumps(cap), encoding='utf-8')
        for key, data in files.items():
            (folder / key.replace('__', '.').replace('_', '-')).write_bytes(data)
        return folder

    def tree(self) -> dict:
        return {p: p.read_bytes() for root in (self.archive, self.staging)
                for p in root.rglob('*') if p.is_file()}


class LooseIntakeTests(LooseBase):
    def test_a_lone_photo_becomes_one_source_marked_as_needing_details(self) -> None:
        photo = self.drop('Thomas_Hartley-farm.png', _png(1))
        res, _out, err = self.ingest()
        self.assertEqual((res.exit_code, err), (EXIT_CLEAN, ''))
        stub, = self.stubs()
        self.assertEqual(read_record(stub)['meta'], {'title': 'Thomas Hartley farm', 'source_type': 'photo', **MARK})
        self.assertFalse(photo.exists())
        self.assertTrue((self.staging / '.ingested' / photo.name).is_file(), 'the original is kept')
        self.assertFalse((self.archive / 'notes' / 'research-log.md').exists(), 'dropping a photo is no search')
        meta = read_record(self.process(self.inbox / 'thomas-hartley-farm.png'))['meta']
        self.assertEqual({k: meta.get(k) for k in MARK}, MARK)
        self.assertEqual(meta['source_type'], 'photo')
        self.assertEqual([f['file'] for f in meta['files']], ['photos/_from-archive/thomas-hartley-farm.png'])

    def test_a_lone_pdf_becomes_one_source_marked_as_needing_details(self) -> None:
        meta = read_record(self.filed('probate.pdf', PDF))['meta']
        self.assertEqual({k: meta.get(k) for k in MARK}, MARK)
        self.assertEqual(meta['source_type'], 'other')
        entry, = meta['files']
        self.assertEqual((self.archive / entry['file']).read_bytes(), PDF)

    def test_a_dry_run_writes_nothing_and_still_sees_the_second_copy(self) -> None:
        self.drop('farm.png', _png(1))
        self.drop('farm (1).png', _png(1))
        self.drop('empty.jpg', b'')
        before = self.tree()
        res, out, err = self.ingest(dry_run=True)
        self.assertEqual(self.tree(), before)
        self.assertEqual(sorted(p.name for p in self.staging.iterdir()), ['empty.jpg', 'farm (1).png', 'farm.png'])
        self.assertIn('Would stage stub inbox/farm.notes.md', out)
        self.assertIn('farm (1).png is a duplicate', err)
        self.assertEqual(res.exit_code, EXIT_WARNINGS)

    def test_files_that_cannot_be_taken_are_named_and_left_where_they_are(self) -> None:
        wanted = {'empty.jpg': (b'', '0 bytes'), 'letter.docx': (b'PK', 'only when it is a photo or PDF'),
                  'farm.avif': (b'\0\0\0 ftypavif', 'only when it is a photo or PDF'),
                  'page.jpg': (b'<html>Not found</html>', 'not a photo or PDF inside')}
        for name, (data, _why) in wanted.items():
            self.drop(name, data)
        self.drop('farm.png', _png(1))
        res, _out, err = self.ingest()
        for name, (data, why) in wanted.items():
            line = next(ln for ln in err.splitlines() if f'WARNING: {name} was not brought in' in ln)
            self.assertIn(why, line)
            self.assertEqual((self.staging / name).read_bytes(), data)
        self.assertEqual(len(self.stubs()), 1, 'the good photo is not held up')
        self.assertEqual(res.exit_code, EXIT_WARNINGS)

    def test_a_file_that_cannot_be_read_is_named_and_left(self) -> None:
        photo = self.drop('farm.png', _png(1))
        real = open

        def locked(path, *args, **kwargs):
            if Path(str(path)) == photo.resolve():
                raise PermissionError('in use')
            return real(path, *args, **kwargs)
        with mock.patch('builtins.open', locked):
            res, _out, err = self.ingest()
        self.assertIn('farm.png was not brought in: it could not be read', err)
        self.assertEqual(res.exit_code, EXIT_WARNINGS)
        self.assertTrue(photo.is_file())
        self.assertEqual(self.stubs(), [])

    def test_a_file_still_being_copied_waits_for_the_next_run(self) -> None:
        photo = self.drop('farm.png', _png(1)[:40])

        def copying(_seconds):
            photo.write_bytes(_png(1))
        with mock.patch.object(capture.time, 'sleep', copying):
            _res, _out, err = self.ingest()
        self.assertIn('farm.png was not brought in: it is still being copied', err)
        self.assertEqual(self.stubs(), [])
        self.ingest()
        self.assertEqual(len(self.stubs()), 1)

    def test_system_files_and_unfinished_downloads_are_not_mentioned(self) -> None:
        for name in ('Thumbs.db', 'desktop.ini', '.DS_Store', 'farm.jpg.crdownload', '_ancestry-batch-ledger.json',
                     'batch-add (1).txt'):
            self.drop(name, b'x')
        res, out, err = self.ingest()
        self.assertEqual((res.exit_code, err), (EXIT_CLEAN, ''))
        self.assertIn('No staged bundles', out)

    def test_doctor_counts_a_waiting_photo(self) -> None:
        photo = self.drop('farm.png', _png(1))
        self.drop('letter.docx', b'PK')
        _staging, waiting = capture.staged_bundles(self.config, str(self.staging), self.archive)
        self.assertEqual([p.name for p in waiting], [photo.name])

    def test_photos_already_in_the_inbox_are_not_swept_out_of_it(self) -> None:
        # Some have the add-on save straight into the archive's inbox.
        self.staging = self.inbox
        self.drop('farm.png', _png(1))
        self.drop('farm.notes.md', b'Grandma\'s photo')
        before = self.tree()
        self.ingest()
        self.assertEqual(self.tree(), before)
        self.assertEqual(capture.staged_bundles(self.config, str(self.inbox), self.archive)[1], [])

    def test_files_lying_in_the_archive_are_never_swept_out_of_it(self) -> None:
        # Swept from there, a photo is found in the archive, called a duplicate of itself and set aside.
        for where, said in (('photos', 'is your photo library'), ('photos/1925', 'is inside your photo library'),
                            ('PHOTOS/1925', 'is inside your photo library'),
                            ('documents', 'is your documents folder'), ('documents/other', 'is inside your documents'),
                            ('notes', 'is inside your archive'), ('.', 'is your archive'), ('..', 'has your archive'),
                            ('inbox', "is your archive's inbox"), ('inbox/processed', "is inside your archive's inbox")):
            with self.subTest(where=where):
                self.setUp()
                (self.archive / 'photos' / '1925').mkdir()
                self.staging = self.archive / where
                if not self.staging.is_dir():
                    if where.startswith('PHOTOS'):
                        continue                        # a system where letter case makes another folder
                    self.staging.mkdir()
                held = self.drop('farm.png', _png(1))
                self.drop('probate.pdf', PDF)
                if 'photos' in where.lower():
                    self.catalog(held)
                before = self.tree()
                res, out, err = self.ingest()
                self.assertEqual(self.tree(), before)
                self.assertIn(said, out + err)
                inbox = where.startswith('inbox')
                self.assertEqual(err == '', inbox, 'the inbox is an ordinary place for them')
                self.assertIn('fha process' if inbox else 'a folder of their own outside the archive', out + err)
                _staging, waiting = capture.staged_bundles(self.config, str(self.staging), self.archive)
                self.assertEqual([p.name for p in waiting if p.is_file()], [])

    def test_a_link_into_the_photo_library_is_seen_through(self) -> None:
        album = self.archive / 'photos' / '1925'
        album.mkdir()
        self.staging = self.staging / 'link'
        try:
            os.symlink(album, self.staging, target_is_directory=True)
        except OSError:
            if sys.platform != 'win32':
                raise
            import _winapi
            _winapi.CreateJunction(str(album), str(self.staging))
        self.addCleanup(lambda: os.path.lexists(self.staging) and (
            os.unlink(self.staging) if self.staging.is_symlink() else os.rmdir(self.staging)))
        held = self.drop('farm.png', _png(1))
        self.catalog(album / 'farm.png')
        _res, _out, err = self.ingest()
        self.assertTrue(held.is_file())
        self.assertIn('is inside your photo library', err)

    def test_a_bundle_still_comes_in_from_a_folder_in_the_archive(self) -> None:
        self.staging = self.archive / 'documents'
        self.drop('probate.pdf', PDF)
        self.bundle('farm', {'title': 'Hartley farm'}, farm__png=_png(1))
        res, _out, err = self.ingest()
        self.assertEqual([p.name for p in self.stubs()], ['hartley-farm.notes.md'])
        self.assertTrue((self.staging / 'probate.pdf').is_file())
        self.assertIn('were left alone', err)
        self.assertEqual(res.exit_code, EXIT_WARNINGS)

    def test_a_file_that_is_the_archives_own_through_a_link_stays(self) -> None:
        held = self.archive / 'documents' / 'probate.pdf'
        held.write_bytes(PDF)
        os.link(held, self.staging / 'probate.pdf')
        res, _out, err = self.ingest()
        self.assertIn('it is the very file your archive holds at documents/probate.pdf', err)
        self.assertTrue((self.staging / 'probate.pdf').is_file())
        self.assertEqual((res.exit_code, self.stubs()), (EXIT_WARNINGS, []))

    def test_he_is_warned_when_the_capture_folder_is_downloads_itself(self) -> None:
        self.drop('farm.png', _png(1))
        with mock.patch.object(capture, 'downloads_dir', return_value=self.staging):
            _res, _out, err = self.ingest()
        self.assertIn('your capture folder is the Downloads folder itself', err)
        self.assertEqual(len(self.stubs()), 1)
        self.drop('deed.png', _png(2))
        with mock.patch.object(capture, 'downloads_dir', return_value=self.staging.parent):
            self.assertNotIn('Downloads', self.ingest()[2])


class DuplicateTests(LooseBase):
    def assert_duplicate_of(self, name: str, held: str) -> None:
        count = len(self.stubs())
        res, _out, err = self.ingest()
        self.assertIn(f'{name} is a duplicate', err)
        self.assertIn(f'already at {held}', err)
        same = (self.archive / held).read_bytes() == (self.staging / '.not-filed' / name).read_bytes()
        if same or name.endswith('.pdf'):
            self.assertIn('you can delete it there', err)
        else:
            self.assertIn('its caption, its keywords or its rotation can differ, so look at those before you', err)
        self.assertEqual(res.exit_code, EXIT_WARNINGS)
        self.assertEqual(len(self.stubs()), count, 'not brought in twice')
        self.assertFalse((self.staging / name).exists())
        self.assertTrue((self.staging / '.not-filed' / name).is_file(), 'set aside, not deleted')
        res, _out, err = self.ingest()
        self.assertEqual((res.exit_code, err), (EXIT_CLEAN, ''), 'said once')

    def test_two_copies_in_one_run_keep_the_plain_name(self) -> None:
        self.drop('farm (1).png', _png(1))
        self.drop('farm.png', _png(1))
        self.assertEqual(len(self.stubs()), 0)
        res, _out, err = self.ingest()
        self.assertEqual([p.name for p in self.stubs()], ['farm.notes.md'])
        self.assertIn('farm (1).png is a duplicate', err)
        self.assertEqual(res.exit_code, EXIT_WARNINGS)

    def test_dropped_again_while_the_first_waits_in_the_inbox(self) -> None:
        self.drop('farm.png', _png(1))
        self.ingest()
        self.drop('farm-again.png', _png(1))
        self.assert_duplicate_of('farm-again.png', 'inbox/farm.png')

    def test_a_filed_pdf_that_gained_a_keyword_is_still_the_same(self) -> None:
        # exiftool adds a keyword at a PDF's end and leaves the rest alone.
        filed = self.archive / 'documents' / 'other' / 'probate_s-2b3c4d5e6f.pdf'
        filed.parent.mkdir()
        filed.write_bytes(_retagged(PDF))
        self.drop('probate.pdf', PDF)
        self.assert_duplicate_of('probate.pdf', 'documents/other/probate_s-2b3c4d5e6f.pdf')

    @unittest.skipUnless(EXIFTOOL, 'exiftool is not installed')
    def test_a_pdf_exiftool_really_tagged_is_still_the_same(self) -> None:
        plain = fixture_bytes('.pdf')
        for times in (1, 2):
            with self.subTest(times=times):
                self.setUp()
                filed = self.archive / 'documents' / 'probate_s-2b3c4d5e6f.pdf'
                filed.write_bytes(plain)
                for keyword in ('SOURCE: s-2b3c4d5e6f', 'Fairview')[:times]:
                    subprocess.run([EXIFTOOL, '-q', '-overwrite_original', f'-XMP-dc:Subject+={keyword}',
                                    f'-PDF:Keywords+={keyword}', str(filed)], check=True)
                self.assertGreater(filed.stat().st_size, len(plain))
                self.drop('probate.pdf', plain)
                self.assert_duplicate_of('probate.pdf', 'documents/probate_s-2b3c4d5e6f.pdf')

    @unittest.skipUnless(EXIFTOOL, 'exiftool is not installed')
    def test_a_pdf_changed_between_two_real_tags_is_not_the_same(self) -> None:
        plain = fixture_bytes('.pdf')
        filed = self.archive / 'documents' / 'probate.pdf'
        tag = [EXIFTOOL, '-q', '-overwrite_original', '-XMP-dc:Subject+=SOURCE: s-2b3c4d5e6f', str(filed)]
        filed.write_bytes(plain)
        subprocess.run(tag, check=True)
        start = filed.read_bytes().rsplit(b'startxref', 1)[1].split()[0]
        filed.write_bytes(filed.read_bytes() + b'xref\n0 0\ntrailer\n<< /Size 9 /Root 1 0 R /Prev ' + start
                          + b' >>\nstartxref\n%d\n%%%%EOF\n' % filed.stat().st_size)
        subprocess.run([*tag[:3], '-XMP-dc:Subject+=Fairview', str(filed)], check=True)
        self.assertEqual(filed.read_bytes().count(b'%BeginExifToolUpdate'), 2)
        self.drop('probate.pdf', plain)
        self.assertNotIn('is a duplicate', self.ingest()[2])
        self.assertEqual((self.inbox / 'probate.pdf').read_bytes(), plain)

    def test_a_filed_pdf_changed_by_another_program_is_not_a_copy(self) -> None:
        for name, filed_bytes in (('changed', PDF + CHANGED_PAGE), ('changed, then tagged', _retagged(PDF + CHANGED_PAGE)),
                                  ('tagged, then changed', _retagged(PDF) + CHANGED_PAGE)):
            with self.subTest(name=name):
                self.setUp()
                (self.archive / 'documents' / 'will.pdf').write_bytes(filed_bytes)
                self.drop('probate.pdf', PDF)
                res, out, err = self.ingest()
                self.assertEqual((res.exit_code, err), (EXIT_CLEAN, ''))
                self.assertEqual((self.inbox / 'probate.pdf').read_bytes(), PDF)
                self.assertIn('documents/will.pdf holds this PDF with something added to it later', out)

    def test_photos_the_archive_leaves_out_are_not_copies(self) -> None:
        self.config['photos_ignore'] = ['_from-archive/Bulk Export', 'Phone']
        for rel, cataloged in (('photos/_from-archive/Bulk Export/x/farm.png', False),
                               ('photos/Phone/x/farm.png', True), ('documents/_set-aside/2026-12-01/farm.png', False),
                               ('documents/_TEMPLATE.png', False), ('photos/_from-archive/Kept/farm.png', False)):
            with self.subTest(rel=rel):
                shutil.rmtree(self.archive)
                shutil.rmtree(self.staging / '.ingested', ignore_errors=True)
                shutil.rmtree(self.staging / '.not-filed', ignore_errors=True)
                for folder in (self.inbox, self.archive / 'photos', self.archive / 'documents'):
                    folder.mkdir(parents=True)
                held = self.archive / rel
                held.parent.mkdir(parents=True, exist_ok=True)
                held.write_bytes(_png(1))
                if cataloged:                   # by a scan from before the folder was left out
                    self.catalog(held)
                self.drop('farm.png', _png(1))
                res, _out, err = self.ingest()
                self.assertEqual('is a duplicate' in err, 'Kept' in rel, err)

    def test_a_filed_photo_in_a_folder_left_out_still_counts(self) -> None:
        for cataloged in (False, True):
            with self.subTest(cataloged=cataloged):
                self.setUp()
                self.config['photos_ignore'] = ['1880s']
                self._filed_then_dropped_again(_png(1), 'photos/1880s')
                if cataloged:                   # found by its row and its record, with no original kept
                    self.catalog(self.archive / 'photos' / '1880s' / 'farm.png')
                    shutil.rmtree(self.staging / '.ingested')
                    shutil.rmtree(self.inbox / 'processed', ignore_errors=True)
                self.assert_duplicate_of('farm (1).png', 'photos/1880s/farm.png')

    def test_a_template_record_names_no_filed_copy(self) -> None:
        self.drop('farm.png', _png(1))
        self.ingest()
        for item in self.inbox.iterdir():
            item.unlink()
        sources = self.archive / 'sources'
        sources.mkdir()
        (sources / '_TEMPLATE.source.md').write_text(
            '---\nid: s-0000000000\nfiles:\n  - file: photos/1880s/farm.png\n---\n', encoding='utf-8')
        self.drop('farm.png', _png(1))
        _res, out, _err = self.ingest()
        self.assertIn('no copy was found', out)

    def test_a_longer_pdf_that_differs_is_not_the_same(self) -> None:
        other = self.archive / 'documents' / 'will.pdf'
        other.write_bytes(PDF.replace(b'probate', b'another') + b'% more\n')
        self.drop('probate.pdf', PDF)
        res, _out, err = self.ingest()
        self.assertEqual((res.exit_code, err), (EXIT_CLEAN, ''))

    def test_a_filed_scan_that_gained_a_keyword_is_still_the_same(self) -> None:
        (self.archive / 'documents' / 'census.png').write_bytes(_png(1, b'SOURCE: s-2b3c4d5e6f'))
        self.drop('census-page.png', _png(1))
        self.assert_duplicate_of('census-page.png', 'documents/census.png')

    def test_a_photo_in_the_library_is_found_through_the_catalog(self) -> None:
        held = self.archive / 'photos' / 'hartley.png'
        held.write_bytes(_png(1, b'Thomas and Margaret'))
        self.catalog(held)
        self.drop('farm.png', _png(1))
        self.assert_duplicate_of('farm.png', 'photos/hartley.png')

    def test_a_photo_gone_from_the_library_does_not_block_a_new_copy(self) -> None:
        held = self.archive / 'photos' / 'hartley.png'
        held.write_bytes(_png(1))
        self.catalog(held)
        held.unlink()
        self.drop('farm.png', _png(1))
        res, out, _err = self.ingest()
        self.assertEqual(res.exit_code, EXIT_CLEAN)
        self.assertIn('checked through its catalog, last updated', out)

    def test_a_library_photo_cropped_since_the_scan_is_not_a_copy(self) -> None:
        held = self.archive / 'photos' / 'hartley.png'
        held.write_bytes(_png(1))
        self.catalog(held)
        held.write_bytes(_png(7, b'cropped'))
        self.drop('farm.png', _png(1))
        res, _out, err = self.ingest()
        self.assertEqual((res.exit_code, err), (EXIT_CLEAN, ''))
        self.assertEqual(len(self.stubs()), 1)

    def test_a_file_that_came_in_before_and_is_gone_comes_in_again(self) -> None:
        for kept in ('.ingested', 'processed'):
            with self.subTest(kept=kept):
                self.setUp()
                self.drop('farm.png', _png(1))
                self.ingest()
                (self.inbox / 'farm.notes.md').unlink()
                if kept == 'processed':
                    (self.inbox / kept).mkdir()
                    (self.inbox / 'farm.png').rename(self.inbox / kept / 'farm.png')
                    (self.staging / '.ingested' / 'farm.png').unlink()
                else:
                    (self.inbox / 'farm.png').unlink()
                self.drop('farm.png', _png(1))
                res, out, err = self.ingest()
                self.assertEqual((res.exit_code, err), (EXIT_CLEAN, ''))
                self.assertIn('It came in once before', out)
                self.assertIn(f'{kept}/farm.png', out)
                self.assertEqual(len(self.stubs()), 1)

    def _filed_then_dropped_again(self, data: bytes, move_to: str | None = None, name: str = 'farm.png'):
        """File a photo, let no photo scan run, and drop the same one again."""
        self.filed(name, data)
        filed = self.archive / 'photos' / '_from-archive' / name
        filed.write_bytes(data + b'keyword' if name.endswith('.tif') else _png(1, b'SOURCE: s-2b3c4d5e6f'))
        if move_to:
            to = self.archive / move_to / name
            to.parent.mkdir(parents=True)
            filed.rename(to)
            record, = (self.archive / 'sources').rglob('*.md')
            record.write_text(record.read_text(encoding='utf-8').replace('photos/_from-archive', move_to),
                              encoding='utf-8')
        self.drop(f'farm (1){Path(name).suffix}', data)

    def test_a_photo_filed_since_the_last_scan_is_found(self) -> None:
        for move_to, held in ((None, 'photos/_from-archive/farm.png'), ('photos/1880s', 'photos/1880s/farm.png')):
            for cataloged in (False, True):
                with self.subTest(held=held, cataloged=cataloged):
                    self.setUp()
                    if cataloged:
                        other = self.archive / 'photos' / 'hartley.png'
                        other.write_bytes(_png(9))
                        self.catalog(other)
                    self._filed_then_dropped_again(_png(1), move_to)
                    self.assert_duplicate_of('farm (1).png', held)

    def test_the_filing_folder_named_in_fha_yaml_is_the_one_looked_in(self) -> None:
        self.config['photos_filing_folder'] = 'new scans'
        held = self.archive / 'photos' / 'new scans' / 'hartley.png'
        held.parent.mkdir()
        held.write_bytes(_png(1, b'SOURCE: s-2b3c4d5e6f'))
        self.drop('farm.png', _png(1))
        self.assert_duplicate_of('farm.png', 'photos/new scans/hartley.png')

    def test_a_filed_tiff_that_cannot_be_compared_is_named(self) -> None:
        self._filed_then_dropped_again(b'II*\0' + b'picture' * 9, name='farm.tif')
        _res, out, _err = self.ingest()
        self.assertIn('photos/_from-archive/farm.tif may be its filed copy', out)
        self.assertNotIn('no copy was found', out)

    def _numbered_scans(self, ending: str) -> dict[str, bytes]:
        """File scan-001 to scan-003, each changed by filing, and return what was dropped."""
        head = b'II*\0' if ending == '.tif' else b'\0\0\0\x18ftypheic'
        scans = {f'scan-00{n}{ending}': head + bytes([n]) * 60 for n in (1, 2, 3)}
        for name, data in scans.items():
            self.filed(name, data)
            (self.archive / 'photos' / '_from-archive' / name).write_bytes(data + b'keyword')
        return scans

    def test_of_numbered_scans_the_one_with_the_same_number_is_named(self) -> None:
        for ending in ('.tif', '.heic'):
            with self.subTest(ending=ending):
                self.setUp()
                scans = self._numbered_scans(ending)
                self.drop(f'scan-003{ending}', scans[f'scan-003{ending}'])
                _res, out, _err = self.ingest()
                self.assertIn(f'photos/_from-archive/scan-003{ending} may be its filed copy', out)
                self.assertNotIn('scan-001', out)
                self.assertNotIn('scan-002', out)

    def test_every_scan_is_named_when_no_record_has_the_number(self) -> None:
        for ending in ('.tif', '.heic'):
            with self.subTest(ending=ending):
                self.setUp()
                scans = self._numbered_scans(ending)
                for record in (self.archive / 'sources').rglob('*.md'):
                    if f'scan-003{ending}' in record.read_text(encoding='utf-8'):
                        record.unlink()
                self.drop(f'scan-003{ending}', scans[f'scan-003{ending}'])
                _res, out, _err = self.ingest()
                self.assertIn('one of these may be its filed copy: '
                              f'photos/_from-archive/scan-001{ending}, photos/_from-archive/scan-002{ending}. ', out)

    def test_a_filed_copy_on_a_drive_that_is_not_there_is_named(self) -> None:
        for name, data, held in (('deed.pdf', PDF, 'documents'), ('farm.png', _png(1), 'photos')):
            with self.subTest(name=name):
                self.setUp()
                record = self.filed(name, data)
                listed = read_record(record)['meta']['files'][0]['file']
                (self.archive / listed).unlink()
                if held == 'documents':         # a drive of its own, while the documents folder is there
                    self.config['roots']['scans'] = str(self.archive / 'unplugged')
                    text = record.read_text(encoding='utf-8')
                    record.write_text(text.replace(listed, 'scans/deed.pdf'), encoding='utf-8')
                    listed = 'scans/deed.pdf'
                self.drop(name, data)
                _res, out, _err = self.ingest()
                self.assertIn(f'your source records list {listed}, which may be its filed copy but is not there', out)
                self.assertNotIn('no copy was found', out)

    def test_a_file_a_record_names_is_compared_however_long_the_rest_took(self) -> None:
        self._filed_then_dropped_again(_png(1), 'photos/1880s')
        with mock.patch.object(capture, '_COMPARE_BUDGET_SECONDS', -1):
            self.assert_duplicate_of('farm (1).png', 'photos/1880s/farm.png')

    def test_no_copy_was_found_is_not_said_when_the_time_ran_out(self) -> None:
        self.drop('farm.png', _png(1))
        self.ingest()
        for item in self.inbox.iterdir():
            item.unlink()
        (self.archive / 'documents' / 'deed.png').write_bytes(_png(9))
        self.drop('farm.png', _png(1))
        with mock.patch.object(capture, '_COMPARE_BUDGET_SECONDS', -1):
            _res, out, _err = self.ingest()
        self.assertIn('Some files of about the same size were not compared', out)
        self.assertNotIn('no copy was found', out)

    def test_no_copy_was_found_is_said_only_when_everything_was_looked_at(self) -> None:
        for library, said in ((None, 'no copy was found'), ('photo', 'a filed copy may be in your photo library'),
                              ('gone', 'a filed copy may be in your photo library')):
            with self.subTest(library=library):
                self.setUp()
                self.drop('farm.png', _png(1))
                self.ingest()
                for item in self.inbox.iterdir():
                    item.unlink()
                if library == 'photo':
                    (self.archive / 'photos' / 'hartley.png').write_bytes(_png(9))
                elif library == 'gone':
                    (self.archive / 'photos').rmdir()
                self.drop('farm.png', _png(1))
                _res, out, _err = self.ingest()
                self.assertIn(said, out)
                self.assertEqual('no copy was found' in out, library is None)
                self.assertEqual('Run `fha photoindex`, then look for it' in out, library is not None)

    def test_a_folder_that_is_not_there_is_never_said_to_be_checked(self) -> None:
        held = self.archive / 'photos' / 'hartley.png'
        held.write_bytes(_png(2))
        self.catalog(held)
        shutil.rmtree(self.archive / 'photos')
        shutil.rmtree(self.archive / 'documents')
        self.drop('farm.png', _png(1))
        _res, out, _err = self.ingest()
        self.assertIn('Your photo library was not checked for copies', out)
        self.assertIn('Your documents folder was not checked for copies', out)
        self.assertNotIn('was checked', out)

    def test_a_duplicate_another_program_has_open_leaves_no_copy_behind(self) -> None:
        (self.archive / 'documents' / 'farm.png').write_bytes(_png(1))
        photo = self.drop('farm.png', _png(1))
        real_rename, real_unlink = os.rename, os.unlink

        def locked(real):
            def call(path, *args, **kwargs):
                if Path(path) == photo:
                    raise PermissionError(13, '[WinError 32] in use', str(path))
                return real(path, *args, **kwargs)
            return call
        with mock.patch.object(os, 'rename', locked(real_rename)), mock.patch.object(os, 'unlink', locked(real_unlink)):
            for _sweep in range(2):
                res, _out, err = self.ingest()
                self.assertIn('Close that program, then re-run `fha capture --ingest`', err)
                self.assertNotIn('WinError', err)
                self.assertEqual(res.exit_code, EXIT_WARNINGS)
        self.assertTrue(photo.is_file())
        self.assertEqual(list((self.staging / '.not-filed').iterdir()), [])

    def test_a_photo_library_file_is_read_only_when_the_catalog_says_it_matches(self) -> None:
        held = self.archive / 'photos' / 'hartley.png'
        held.write_bytes(_png(2))
        self.catalog(held)
        self.drop('farm.png', _png(1))
        seen = []
        real = capture.picture_fingerprint
        with mock.patch.object(capture, 'picture_fingerprint', lambda p: seen.append(Path(p).name) or real(p)):
            self.ingest()
        self.assertNotIn('hartley.png', seen)

    def test_he_is_told_when_the_photo_library_was_not_checked(self) -> None:
        (self.archive / 'photos' / 'hartley.png').write_bytes(_png(2))
        self.drop('farm.png', _png(1))
        _res, out, _err = self.ingest()
        self.assertIn('photo library was not checked for copies, because there is no photo catalog yet', out)


class MarkTests(LooseBase):
    def test_a_photo_with_its_own_details_is_not_marked(self) -> None:
        said = {'details': {'title': 'Hartley farm', 'date': '1925', 'linkedTo': ['Thomas Hartley']}}
        self.bundle('photo', {}, IMG_0001__png=_png(1), photo_data__json=json.dumps(said).encode())
        self.ingest()
        folder, = [p for p in self.inbox.iterdir() if p.is_dir()]
        record = self.process(folder)
        meta = read_record(record)['meta']
        self.assertEqual((meta['title'], str(meta['source_date'])), ('Hartley farm', '1925'))
        self.assertIn('Thomas Hartley', record.read_text(encoding='utf-8'))
        self.assertNotIn('needs_info', record.read_text(encoding='utf-8'))

    def test_a_bundle_named_by_its_file_is_marked_through_to_the_record(self) -> None:
        self.bundle('photo', {}, farm__png=_png(1), farm_back__png=_png(2))
        self.ingest()
        folder, = [p for p in self.inbox.iterdir() if p.is_dir()]
        meta = read_record(self.process(folder))['meta']
        self.assertEqual({k: meta.get(k) for k in MARK}, MARK)

    def test_the_reason_does_not_deny_a_date_it_has(self) -> None:
        self.bundle('photo', {'source_date': '1925', 'needs_info': 'x'}, farm__png=_png(1))
        self.ingest()
        meta = read_record(self.stubs()[0])['meta']
        self.assertEqual(meta['needs_info_reason'], 'came in without a title, so its file name stands in for one')

    def test_a_second_photo_of_the_same_name_keeps_its_own_file_name_as_title(self) -> None:
        self.filed('farm.png', _png(1))
        self.drop('farm.png', _png(2))
        (self.inbox / 'farm.notes.md').write_text('---\ntitle: x\n---\n', encoding='utf-8')
        self.ingest()
        meta = read_record(self.process(self.inbox / 'farm-2.png'))['meta']
        self.assertEqual(meta['title'], 'farm 2')
        self.assertIsNotNone(source_needs_details({**meta, 'source_date': '1901'}))

    def test_a_title_without_the_files_number_is_one_he_wrote(self) -> None:
        for name, title in (('farm-1925.png', 'Farm'), ('smith-2.png', 'Smith')):
            with self.subTest(name=name):
                self.setUp()
                meta = {**read_record(self.filed(name))['meta'], 'source_date': '1925'}
                self.assertIsNotNone(source_needs_details(meta))
                self.assertIsNone(source_needs_details({**meta, 'title': title}))

    def test_when_a_source_stops_needing_details(self) -> None:
        base = {**MARK, 'title': 'IMG 0001', 'files': [{'file': 'photos/x/IMG_0001.jpg'}]}
        filed = {**MARK, 'title': 'old deed', 'files': [
            {'file': 'documents/other/deed_s-2b3c4d5e6f.pdf', 'original_filename': 'Old_deed.pdf'}]}
        claim = [{'id': 'c-2b3c4d5e6f'}]
        for meta, claims, listed in (
                (base, [], True), ({**base, 'source_date': '1901'}, [], True), (base, claim, True),
                ({**base, 'title': 'Hartley farm'}, [], True),
                ({**base, 'title': 'Hartley farm', 'source_date': '1901'}, [], False),
                ({**base, 'title': 'Hartley farm'}, claim, False),
                (filed, claim, True), ({**filed, 'title': 'Deed to the farm'}, claim, False),
                ({**base, 'needs_info': 'false'}, [], False), ({'title': 'IMG 0001'}, [], False)):
            with self.subTest(title=meta['title'], date=meta.get('source_date'), claims=len(claims)):
                self.assertEqual(source_needs_details(meta, claims) is not None, listed)

    def lint_out(self) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = lint._standalone_main(['--root', str(self.archive)])
        return code, out.getvalue()

    def test_lint_and_report_list_it_until_the_mark_is_cleared(self) -> None:
        record = self.filed()
        sid = read_record(record)['meta']['id']
        line = f'Thomas hartley farm, {sid} (thomas-hartley-farm.png): {MARK["needs_info_reason"]}'.lower()
        code, out = self.lint_out()
        self.assertEqual(code, EXIT_CLEAN, 'information never changes the exit code')
        self.assertIn('Sources needing details (informational, not errors):', out)
        self.assertEqual(out.lower().count(line), 1)
        body = self.report()
        self.assertIn('## 1c. Sources needing details', body)
        self.assertIn(line, body.lower())

        before = record.read_text(encoding='utf-8')
        res = source.run_source_clear_needs_info(self.archive, sid, dry_run=True)
        self.assertEqual((res.data['status'], record.read_text(encoding='utf-8')), ('dry-run', before))
        res = source.run_source_clear_needs_info(self.archive, sid)
        self.assertEqual(res.data['status'], 'ok')
        want = '\n'.join(ln for ln in before.split('\n') if not ln.startswith('needs_info'))
        self.assertEqual(record.read_text(encoding='utf-8'), want, 'only the mark went')
        self.assertEqual(source.run_source_clear_needs_info(self.archive, sid).data['status'], 'already')
        self.assertNotIn('Sources needing details', self.lint_out()[1])
        self.assertNotIn('Sources needing details', self.report())

    def report(self) -> str:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()), \
                mock.patch.object(report.photoindex, 'run_scan', side_effect=RuntimeError('no exiftool')):
            return report.run_report(self.archive, self.config)['markdown']

    def test_a_packet_copy_leaves_the_mark_out(self) -> None:
        text = self.filed().read_text(encoding='utf-8')
        self.assertIn('needs_info_reason', text)
        out = packet._strip_needs_info(text)
        self.assertNotIn('needs_info', out)
        self.assertNotIn('bare file', out)
        self.assertIn('created:', out)

    def test_no_packet_holds_the_mark_however_the_field_name_is_typed(self) -> None:
        archive = self.archive.parent / 'example'
        shutil.copytree(ROOT / 'example-archive', archive, ignore=shutil.ignore_patterns('generated', '.cache'))
        for number, name in enumerate(('census/1880-census-fairview-hartley-household_s-4f5f215e60.md',
                                       'newspaper/1871-marriage-notice-fairview_s-ea61339378.md',
                                       'other/hartley-family-notes_s-fa1234567b.md')):
            record = archive / 'sources' / name
            quote = ('"', "'", '')[number]
            text = record.read_text(encoding='utf-8')
            self.assertTrue(text.startswith('---\n'))
            record.write_text(f'---\n{quote}needs_info{quote}: true\n{quote}needs_info_reason{quote}: '
                              'filed from a bare file\n' + text[4:], encoding='utf-8')
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            index.build_index(archive, {})
            made = packet.run_packet(archive, 'p-de957bcda1', archive.parent / 'out', no_photos=True)
        self.assertEqual(made['status'], 'ok', made['messages'])
        copies = {p.name: p.read_bytes() for p in made['packet_dir'].rglob('*') if p.is_file()}
        with zipfile.ZipFile(made['zip_path']) as zf:
            zipped = {name: zf.read(name) for name in zf.namelist()}
        for held in (copies, zipped):
            for sid in (b's-4f5f215e60', b's-ea61339378', b's-fa1234567b'):
                self.assertTrue(any(b'id: ' + sid in data for data in held.values()), sid)
            self.assertEqual([name for name, data in held.items()
                              if b'needs_info' in data or b'bare file' in data], [])


class BundleLeftoverTests(LooseBase):
    """Bundles that wait, and a photo nobody listed."""

    def test_only_the_back_of_a_photo_waits_for_its_front(self) -> None:
        folder = self.bundle('back', {'schema': 2, 'title': 'Hartley farm',
                                      'assets': [{'file': 'farm-back.png', 'role': 'back'}]}, farm_back__png=_png(1))
        res, _out, err = self.ingest()
        self.assertEqual(res.exit_code, EXIT_ERRORS)
        self.assertIn('the only picture here is the back of a photo (farm-back.png)', err)
        self.assertIn('copy out any title or notes you want to keep, and delete this folder', err)
        self.assertTrue(folder.is_dir())
        self.assertEqual(self.stubs(), [])
        shutil.copy(folder / 'farm-back.png', folder / 'farm.png')
        self.assertEqual(self.ingest()[0].exit_code, EXIT_CLEAN)

    def test_a_listed_file_still_downloading_is_waited_for(self) -> None:
        folder = self.bundle('two', {'schema': 2, 'title': 'Hartley farm', 'assets': [
            {'file': 'farm.png', 'role': 'front'}, {'file': 'farm-back.png', 'role': 'back'}]},
            farm__png=_png(1), farm_back__png__crdownload=b'part')
        res, _out, err = self.ingest()
        self.assertEqual(res.exit_code, EXIT_ERRORS)
        self.assertIn('a download here has not finished (farm-back.png.crdownload)', err)
        self.assertTrue(folder.is_dir())
        self.assertEqual(list(self.inbox.iterdir()), [])

    def test_a_photo_nobody_listed_beside_a_saved_page_is_named(self) -> None:
        self.bundle('page', {'title': 'Hartley farm'}, page__html=b'<title>Hartley farm</title>',
                    farm__png=_png(1), notes__txt=b'x')
        res, out, _err = self.ingest()
        self.assertEqual(res.exit_code, EXIT_CLEAN)
        self.assertIn('Not brought in: farm.png. Kept in', out)

    def test_a_saved_page_is_not_opened_again_to_see_whether_it_is_a_photo(self) -> None:
        self.bundle('page', {'title': 'Hartley farm'}, page__html=b'<title>Hartley farm</title>')
        with mock.patch.object(capture, '_is_picture', side_effect=AssertionError('opened')):
            self.assertEqual(self.ingest()[0].exit_code, EXIT_CLEAN)


if __name__ == '__main__':
    unittest.main()
