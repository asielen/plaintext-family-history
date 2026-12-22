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
import shutil
import sqlite3
import struct
import sys
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import capture
import lint
import packet
import process
import report
import source
from _lib import (EXIT_CLEAN, EXIT_ERRORS, EXIT_WARNINGS, load_fha_yaml, picture_fingerprint, read_record,
                  source_needs_details)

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
                  'snap.webp': (b'RIFFxxxxWEBP', 'only when it is a photo or PDF'),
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

    def test_a_staging_folder_inside_the_inbox_is_not_its_own_duplicate(self) -> None:
        self.staging = self.inbox / 'incoming'
        self.staging.mkdir()
        self.drop('farm.png', _png(1))
        res, _out, err = self.ingest()
        self.assertEqual((res.exit_code, err), (EXIT_CLEAN, ''))
        self.assertEqual(len(self.stubs()), 1)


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
            self.assertIn('caption or keywords can differ, so look at those before you delete', err)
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
        filed.write_bytes(PDF + b'% SOURCE: s-2b3c4d5e6f\n%%EOF\n')
        self.drop('probate.pdf', PDF)
        self.assert_duplicate_of('probate.pdf', 'documents/other/probate_s-2b3c4d5e6f.pdf')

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

    def _catalog(self, *paths: Path) -> None:
        db = self.archive / '.cache' / 'photos.sqlite'
        db.parent.mkdir(exist_ok=True)
        conn = sqlite3.connect(db)
        conn.execute('CREATE TABLE photos(path TEXT PRIMARY KEY, size INTEGER, fingerprint TEXT)')
        conn.executemany('INSERT INTO photos VALUES (?, ?, ?)', [
            (p.relative_to(self.archive).as_posix(), p.stat().st_size, picture_fingerprint(p)) for p in paths])
        conn.commit()
        conn.close()

    def test_a_photo_in_the_library_is_found_through_the_catalog(self) -> None:
        held = self.archive / 'photos' / 'hartley.png'
        held.write_bytes(_png(1, b'Thomas and Margaret'))
        self._catalog(held)
        self.drop('farm.png', _png(1))
        self.assert_duplicate_of('farm.png', 'photos/hartley.png')

    def test_a_photo_gone_from_the_library_does_not_block_a_new_copy(self) -> None:
        held = self.archive / 'photos' / 'hartley.png'
        held.write_bytes(_png(1))
        self._catalog(held)
        held.unlink()
        self.drop('farm.png', _png(1))
        res, out, _err = self.ingest()
        self.assertEqual(res.exit_code, EXIT_CLEAN)
        self.assertIn('checked through its catalog, last updated', out)

    def test_the_photo_library_is_never_read(self) -> None:
        held = self.archive / 'photos' / 'hartley.png'
        held.write_bytes(_png(2))
        self._catalog(held)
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

    def test_when_a_source_stops_needing_details(self) -> None:
        base = {**MARK, 'title': 'IMG 0001', 'files': [{'file': 'photos/x/IMG_0001-2.jpg'}]}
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


class BundleLeftoverTests(LooseBase):
    """Bundles that wait, and a photo nobody listed."""

    def test_only_the_back_of_a_photo_waits_for_its_front(self) -> None:
        folder = self.bundle('back', {'schema': 2, 'title': 'Hartley farm',
                                      'assets': [{'file': 'farm-back.png', 'role': 'back'}]}, farm_back__png=_png(1))
        res, _out, err = self.ingest()
        self.assertEqual(res.exit_code, EXIT_ERRORS)
        self.assertIn('the only picture here is the back of a photo (farm-back.png)', err)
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


if __name__ == '__main__':
    unittest.main()
