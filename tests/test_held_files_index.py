"""Is this file in the archive already? Answered from the index, without opening
every source's folder (TOOLING §6 "Doubles", TOOLING_INGESTION §6).

Speed is counted here, never timed: which files and folders are opened. That
the answer is the same is asked twice each time, with the index and without it
(without one, every folder is listed).
"""
import contextlib
import io
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))

import _lib
import capture
import index
import process
from _lib import EXIT_CLEAN, EXIT_WARNINGS, HeldFiles, load_fha_yaml, picture_fingerprint
from index_equivalence import assert_matches_full_rebuild
from tests.test_loose_files import _png, _retagged
from tests.test_process_batch import BatchBase

_OPENED: list[str] | None = None        # what was opened, while a test counts


def _hear(event: str, args: tuple) -> None:
    if _OPENED is not None and event in ('open', 'os.scandir', 'os.listdir'):
        if isinstance(args[0], (str, os.PathLike)):
            _OPENED.append(os.fspath(args[0]))


sys.addaudithook(_hear)


@contextlib.contextmanager
def opened(root: Path):
    """The files and folders under `root` opened meanwhile."""
    global _OPENED
    found: list[str] = []
    _OPENED = found
    try:
        yield found
    finally:
        _OPENED = None
        found[:] = [os.path.relpath(p, root) for p in found if p.startswith(str(root))]


def _sid(n: int) -> str:
    return 's-' + ''.join('0123456789abcdefghjkmnpqrstvwxyz'[n // 32 ** k % 32] for k in range(9, -1, -1))


def _pdf(n: int) -> bytes:
    return b'%PDF-1.4\n' + b'%d ' % n * (n + 9) + b'\ntrailer\nstartxref\n9\n%%EOF\n'


class ArchiveBase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / 'archive'
        self.new = self.root / 'inbox' / 'new'
        for folder in ('inbox/new', 'photos', 'people', 'documents/letter', 'sources/letter'):
            (self.root / folder).mkdir(parents=True)
        (self.root / 'fha.yaml').write_text('roots:\n  photos: photos\n  documents: documents\n', encoding='utf-8')
        self.config = load_fha_yaml(self.root)
        self.db = self.root / '.cache' / 'index.sqlite'

    def folder(self, n: int) -> Path:
        return self.root / 'documents' / 'letter' / f'letter-{n}_{_sid(n)}'

    def record(self, n: int, *files: Path) -> Path:
        path = self.root / 'sources' / 'letter' / f'letter-{n}_{_sid(n)}.md'
        path.write_text(f'---\nid: {_sid(n)}\ntitle: Letter {n}\nsource_type: letter\npeople: []\nfiles:\n' + ''.join(
            f'  - file: {f.relative_to(self.root).as_posix()}\n' for f in files) + '---\n\n## Claims\n```yaml\n```\n',
            encoding='utf-8')
        return path

    def filed(self, n: int, **files: bytes) -> list[Path]:
        """Source `n` with these files in a folder of its own."""
        self.folder(n).mkdir()
        paths = []
        for name, data in files.items():
            paths.append(self.folder(n) / f'{name.replace("__", ".")}')
            paths[-1].write_bytes(data)
        self.record(n, *paths)
        return paths

    def build(self, fill: bool = True) -> None:
        index.build_index(self.root, self.config)
        if fill:
            index.fill_fingerprints(self.root, self.config)

    def rows(self) -> dict[str, tuple]:
        with contextlib.closing(sqlite3.connect(self.db)) as conn:
            return {Path(path).name: rest for path, *rest in conn.execute(
                'SELECT path, size, mtime_ns, fingerprint FROM source_files')}

    def held(self, data: bytes, name: str) -> Path | None:
        """The copy found of a new file, as `fha process` asks."""
        path = self.new / name
        path.write_bytes(data)
        held = HeldFiles(self.root, self.config, self.root / 'inbox', inbox=False, every_kind=True)
        with contextlib.closing(held):
            held.wait_for([path])
            return held.find(path, len(data))

    def same_without_index(self, data: bytes, name: str) -> Path | None:
        """The copy found, once with the index and once with every folder listed."""
        with_index = self.held(data, name)
        with mock.patch.object(HeldFiles, '_read_index', lambda *a: None):
            self.assertEqual(with_index, self.held(data, name))
        return with_index


class WhatIsOpened(ArchiveBase):
    """The number of files and folders opened does not grow with the archive."""

    def sources(self, first: int, last: int) -> None:
        for n in range(first, last):
            self.filed(n, scan__png=_png(n % 200, b'c' * (4 * n + 900)), words__txt=b'w' * (4 * n + 1))
        self.build()

    def look(self, action) -> list[str]:
        with opened(self.root) as found, contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            action()
        return sorted(found)

    def five_new(self) -> list[Path]:
        paths = [self.new / f'new-{k}.{ending}' for k, ending in enumerate(('png', 'png', 'png', 'pdf', 'txt'))]
        for k, path in enumerate(paths):
            path.write_bytes(_png(210 + k, b'c' * 9000) if k < 3 else b'n' * (4 * k + 2))
        return paths

    def test_a_preview_of_five_files_looks_the_same_in_200_and_1000_records(self):
        paths = self.five_new()

        def ask() -> None:
            held = HeldFiles(self.root, self.config, self.root / 'inbox', inbox=False, every_kind=True)
            with contextlib.closing(held):
                held.wait_for(paths)
                self.assertEqual([held.find(p, p.stat().st_size) for p in paths], [None] * 5)

        def preview() -> None:
            args = process.argparse.ArgumentParser()
            process._add_arguments(args)
            # The scan for ids already given out reads the archive by itself (`scan_ids_in_tree`).
            with mock.patch.object(process, 'scan_ids_in_tree', return_value=set()), \
                    mock.patch.object(process, '_read_many_keywords', lambda ps: {p: [] for p in ps}), \
                    mock.patch.object(process, '_run_exiftool_read_keywords', lambda p: []):
                self.assertEqual(process._cmd_process(args.parse_args(
                    [*map(str, paths), '--dry-run', '--root', str(self.root)])), EXIT_CLEAN)

        def ingest() -> None:
            capture.run_ingest(self.root, self.config, staging_dir=str(staging), dry_run=True)

        staging = self.root.parent / 'staging'
        shutil.copytree(self.new, staging)
        self.sources(0, 200)
        with mock.patch.object(capture, '_SETTLE_WAIT_SECONDS', 0):
            small = [self.look(action) for action in (ask, preview, ingest)]
            self.sources(200, 1000)
            large = [self.look(action) for action in (ask, preview, ingest)]
        self.assertEqual(small, large)
        for seen in small:
            self.assertFalse([p for p in seen if _sid(0)[:8] in p], 'a source folder or record was opened')

    def test_only_the_folder_that_may_hold_it_is_opened(self):
        self.sources(0, 30)
        with opened(self.root) as found:
            copy = self.held((self.folder(7) / 'scan.png').read_bytes(), 'again.png')
        self.assertEqual(copy, self.folder(7) / 'scan.png')
        self.assertEqual({Path(p).parts[2] for p in found if p.startswith(os.path.join('documents', 'letter', ''))},
                         {self.folder(7).name})

    def test_a_picture_of_a_similar_size_is_not_read_when_its_fingerprint_is_kept(self):
        self.sources(0, 30)
        with mock.patch.object(_lib, '_HELD_COMPARE_SECONDS', -1):      # no time to read any
            path = self.new / 'other.png'
            path.write_bytes(_png(201, b'c' * 1001))
            held = HeldFiles(self.root, self.config, self.root / 'inbox', inbox=False, every_kind=True)
            with contextlib.closing(held):
                self.assertIsNone(held.find(path, path.stat().st_size))
        self.assertFalse([note for note in held.notes if 'about the same size' in note])


class TheSameAnswer(ArchiveBase):
    def setUp(self):
        super().setUp()
        self.scan, self.deed, self.words, self.tiff = _png(1), _pdf(3), b'the lodge letter', b'II*\0' + b'scan' * 9
        self.filed(1, scan__png=self.scan, words__txt=self.words)
        self.filed(2, deed__pdf=self.deed)
        self.filed(3, map__tif=self.tiff)
        self.filed(4, other__png=_png(9, b'c' * 50))
        self.build()

    def all_found(self, **where: Path) -> None:
        places = {'scan': self.folder(1) / 'scan.png', 'words': self.folder(1) / 'words.txt',
                  'deed': self.folder(2) / 'deed.pdf', 'tiff': self.folder(3) / 'map.tif', **where}
        for what, ending in (('scan', 'png'), ('words', 'txt'), ('deed', 'pdf'), ('tiff', 'tif')):
            with self.subTest(what=what):
                self.assertEqual(self.same_without_index(getattr(self, what), f'again.{ending}'), places[what])

    def test_nothing_changed(self):
        self.all_found()
        self.assertIsNone(self.same_without_index(_png(200), 'new.png'))

    def test_the_filed_file_was_renamed_by_hand(self):
        places = {}
        for what, n, name in (('scan', 1, 'scan.png'), ('deed', 2, 'deed.pdf'), ('tiff', 3, 'map.tif')):
            places[what] = (self.folder(n) / name).rename(self.folder(n) / f'his own {name}')
        self.all_found(**places)

    def test_it_was_renamed_before_its_picture_had_a_fingerprint(self):
        self.db.unlink()
        self.build(fill=False)
        self.all_found(scan=(self.folder(1) / 'scan.png').rename(self.folder(1) / 'mine.png'))

    def test_its_folder_was_moved_or_renamed(self):
        for name in (f'documents/other/letter-1_{_sid(1)}', 'documents/letter/his own name'):
            with self.subTest(name=name):
                now = self.root / name
                now.parent.mkdir(exist_ok=True)
                next((self.root / 'documents').rglob('scan.png')).parent.rename(now)
                self.all_found(scan=now / 'scan.png', words=now / 'words.txt')

    def test_a_source_set_aside_is_not_the_archives(self):
        aside = self.root / 'documents' / _lib.DOCUMENTS_SET_ASIDE_DIR / 'letter'
        aside.mkdir(parents=True)
        self.folder(1).rename(aside / self.folder(1).name)
        self.assertIsNone(self.same_without_index(self.scan, 'again.png'))

    def test_a_keyword_was_written_into_it(self):
        (self.folder(1) / 'scan.png').write_bytes(_png(1, b'SOURCE: ' + b'x' * 400))
        (self.folder(2) / 'deed.pdf').write_bytes(_retagged(self.deed))
        self.all_found()
        for change in (lambda: None, lambda: self.db.unlink()):
            change()
            self.build()
            self.all_found()

    def test_it_was_replaced_by_the_same_picture(self):
        (self.folder(1) / 'scan.png').unlink()
        (self.folder(1) / 'scan.png').write_bytes(_png(1, b'saved again by another program'))
        self.all_found()

    def test_it_was_replaced_by_another_picture(self):
        """The old picture is held no more, and never said to be. The new one is
        known as soon as the index has seen it, by a report or a full index."""
        for shade, see in ((77, lambda: self.build()), (78, lambda: index.refresh_index(self.root, self.config))):
            with self.subTest(shade=shade):
                new = _png(shade, b'a better scan' * shade)
                (self.folder(1) / 'scan.png').write_bytes(new)
                self.assertIsNone(self.same_without_index(self.scan, 'again.png'))
                self.assertIsNone(self.held(new, 'better.png'))
                see()
                self.assertEqual(self.same_without_index(new, 'better.png'), self.folder(1) / 'scan.png')

    def test_a_file_no_record_lists_is_found_only_when_its_folder_is_opened(self):
        """The one copy that is missed. `fha lint` names it (E011) when it carries the id."""
        (self.folder(1) / f'back_{_sid(1)}.txt').write_bytes(b'words on the back, laid here by hand')
        self.assertIsNone(self.held(b'words on the back, laid here by hand', 'back.txt'))
        loose = self.root / 'documents' / 'letter' / 'loose.txt'
        loose.write_bytes(b'in no folder of a source')
        self.assertEqual(self.same_without_index(b'in no folder of a source', 'a.txt'), loose)
        nobody = self.root / 'documents' / 'letter' / f'gone_{_sid(99)}'
        nobody.mkdir()
        (nobody / 'page.txt').write_bytes(b'its record was lost')
        self.assertEqual(self.same_without_index(b'its record was lost', 'b.txt'), nobody / 'page.txt')

    def test_the_file_is_gone(self):
        (self.folder(1) / 'scan.png').unlink()
        self.assertIsNone(self.same_without_index(self.scan, 'again.png'))

    def test_the_record_was_renamed_or_lost(self):
        record = self.root / 'sources' / 'letter' / f'letter-1_{_sid(1)}.md'
        record = record.rename(record.with_name(f'lodge-letter_{_sid(1)}.md'))
        self.all_found()
        record.unlink()
        self.all_found()

    def test_the_index_is_one_change_behind(self):
        self.filed(5, page__txt=b'filed after the index')
        more = self.folder(1) / 'more.txt'
        more.write_bytes(b'added to a source it knows')
        self.record(1, self.folder(1) / 'scan.png', self.folder(1) / 'words.txt', more)
        lent = self.folder(2) / 'lent.txt'
        lent.write_bytes(b'listed by a new record, in the folder of another')
        self.record(6, lent)
        self.all_found()
        for data, place in ((b'filed after the index', self.folder(5) / 'page.txt'),
                            (more.read_bytes(), more), (lent.read_bytes(), lent)):
            self.assertEqual(self.same_without_index(data, 'again.txt'), place)

    def test_too_many_changes_and_every_folder_is_listed(self):
        self.filed(5, page__txt=b'filed after the index')
        with mock.patch.object(_lib, '_HELD_RECORDS_BEHIND', 0), opened(self.root) as found:
            self.held(b'new', 'new.txt')
        for n in range(1, 6):
            self.assertIn(os.path.relpath(self.folder(n), self.root), found)

    def test_an_index_that_cannot_be_trusted(self):
        def damaged():
            self.db.write_bytes(b'not a database')

        def older():
            with contextlib.closing(sqlite3.connect(self.db)) as conn, conn:
                conn.execute("UPDATE meta SET value = '1' WHERE key = 'schema_version'")

        def without_the_columns():
            with contextlib.closing(sqlite3.connect(self.db)) as conn, conn:
                conn.execute('ALTER TABLE source_files DROP COLUMN size')

        def other_settings():
            os.utime(self.root / 'fha.yaml', (1, 1))

        for change in (damaged, older, without_the_columns, other_settings,
                       lambda: shutil.rmtree(self.root / '.cache')):
            with self.subTest(change=change.__name__):
                shutil.rmtree(self.root / '.cache', ignore_errors=True)
                self.build()
                change()
                with opened(self.root) as found:
                    self.held(b'new', 'new.txt')
                self.assertIn(os.path.relpath(self.folder(4), self.root), found)
                self.all_found()

    def test_of_two_copies_the_same_one_is_named(self):
        for n in range(5, 9):
            self.filed(n, scan__png=_png(1, b'c' * n), words__txt=self.words, deed__pdf=_retagged(self.deed))
        self.build()
        for data, name in ((self.scan, 'a.png'), (self.words, 'a.txt'), (self.deed, 'a.pdf')):
            self.assertIsNotNone(self.same_without_index(data, name))


class WhatTheIndexKeeps(ArchiveBase):
    def setUp(self):
        super().setUp()
        self.scan, self.words = self.filed(1, scan__png=_png(1), words__txt=b'words')
        self.build(fill=False)
        self.read: list[str] = []
        real = index.kept_fingerprint
        spy = mock.patch.object(index, 'kept_fingerprint', lambda p: self.read.append(Path(p).name) or real(p))
        spy.start()
        self.addCleanup(spy.stop)

    def update(self) -> None:
        self.assertEqual(index.update_index(self.root, self.config, changed=True,
                                            allow_full_rebuild=False).exit_code, EXIT_CLEAN)

    def test_a_rebuild_reads_no_picture_and_filling_reads_each_once(self):
        self.assertEqual(self.rows()['scan.png'][2], None)
        self.assertEqual(self.rows()['words.txt'][0], 5)
        for _again in range(2):
            index.fill_fingerprints(self.root, self.config)
            index.build_index(self.root, self.config)
        self.assertEqual(self.read, ['scan.png'])
        self.assertEqual(self.rows()['scan.png'][2], picture_fingerprint(self.scan))
        assert_matches_full_rebuild(self, self.root)

    def test_filling_stops_when_its_time_is_up_and_leaves_the_index_fresh(self):
        with mock.patch.object(index, '_FILL_SECONDS', -1):
            self.assertEqual(index.fill_fingerprints(self.root, self.config), 0)
        index.fill_fingerprints(self.root, self.config)
        assert_matches_full_rebuild(self, self.root)

    def test_fha_index_fills_and_a_quick_update_does_not(self):
        record = next((self.root / 'sources').rglob('*.md'))
        record.write_text(record.read_text(encoding='utf-8') + '\nA line.\n', encoding='utf-8')
        with contextlib.redirect_stdout(io.StringIO()):
            index._standalone_main(['--changed', '--root', str(self.root)])
            self.assertEqual(self.read, [])
            index._standalone_main(['--root', str(self.root)])
        self.assertEqual(self.read, ['scan.png'])

    def test_a_quick_update_reads_the_new_picture_only(self):
        self.filed(2, new__png=_png(2), torn__png=b'\x89PNG\r\n\x1a\ncut off')
        self.update()
        self.assertEqual(self.read, ['new.png', 'torn.png'])
        self.assertEqual([self.rows()[name][2] for name in ('scan.png', 'new.png', 'torn.png')],
                         [None, picture_fingerprint(self.folder(2) / 'new.png'), ''])
        assert_matches_full_rebuild(self, self.root)
        self.assertEqual(self.read, ['new.png', 'torn.png'])

    def test_a_picture_another_program_has_open_waits(self):
        real = open

        def locked(path, *args, **kwargs):
            if str(path) == str(self.scan):
                raise PermissionError(13, 'in use', str(path))
            return real(path, *args, **kwargs)
        with mock.patch('builtins.open', locked):
            index.fill_fingerprints(self.root, self.config)
        self.assertIsNone(self.rows()['scan.png'][2])

    def test_a_fingerprint_made_by_an_older_rule_is_made_again(self):
        with contextlib.closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("UPDATE source_files SET fingerprint = 'png-picture-v1:0' WHERE path LIKE '%scan.png'")
        self.assertEqual(self.same_without_index(_png(1, b'c'), 'again.png'), self.scan)
        index.build_index(self.root, self.config)
        index.fill_fingerprints(self.root, self.config)
        self.assertEqual(self.rows()['scan.png'][2], picture_fingerprint(self.scan))

    def test_a_renamed_file_keeps_its_fingerprint(self):
        index.fill_fingerprints(self.root, self.config)
        self.record(1, self.scan.rename(self.scan.with_name('farm.png')), self.words)
        self.update()
        self.assertEqual(self.read, ['scan.png'])
        self.assertEqual(self.rows()['farm.png'][2], picture_fingerprint(self.scan.with_name('farm.png')))
        assert_matches_full_rebuild(self, self.root)

    def test_many_new_pictures_wait_for_the_filling(self):
        for n in range(2, 6):
            self.filed(n, **{f'p{n}__png': _png(n)})
        with mock.patch.object(index, '_PICTURES_PER_UPDATE', 2):
            self.update()
        self.assertEqual(len(self.read), 2)
        assert_matches_full_rebuild(self, self.root)
        index.fill_fingerprints(self.root, self.config)
        self.assertEqual(sorted(self.read), ['p2.png', 'p3.png', 'p4.png', 'p5.png', 'scan.png'])

    def test_a_report_sees_a_file_changed_by_hand(self):
        self.words.write_bytes(b'other words, typed again')
        self.scan.write_bytes(_png(5, b'better'))
        index.refresh_index(self.root, self.config)
        self.assertEqual(self.rows()['scan.png'][2], picture_fingerprint(self.scan))
        assert_matches_full_rebuild(self, self.root)


class OneRunAfterAnother(BatchBase):
    def test_the_second_run_knows_what_the_first_one_filed(self):
        with mock.patch.object(process, 'print_index_after_write', _lib.print_index_after_write):
            config = load_fha_yaml(self.archive)
            index.build_index(self.archive, config)
            for shade in (1, 2):
                self.file(f'inbox/deed-{shade}/notes.md', b'---\ntitle: Farm deed %d\nsource_type: land-record\n---\n'
                          % shade)
                self.file(f'inbox/deed-{shade}/one.png', _png(shade, b'c' * shade))
                self.file(f'inbox/deed-{shade}/two.txt', b'two' * shade)
            rc, out, err = self.run_cli('inbox/deed-1', 'inbox/deed-2')
            self.assertEqual(rc, EXIT_CLEAN, out + err)
            self.file('inbox/again.png', _png(2))
            self.file('inbox/again.txt', b'two' * 2)
            self.file('inbox/new.png', _png(3))
            with mock.patch.object(_lib.HeldFiles, 'filed_by_name', return_value=None):
                rc, out, err = self.run_cli('inbox/again.png', 'inbox/again.txt', 'inbox/new.png')
        self.assertEqual((rc, len(self.records())), (EXIT_WARNINGS, 3), out + err)
        self.assertIn('the same picture as documents/land-record/', out)
        self.assertIn('the same file as documents/land-record/', out)
        assert_matches_full_rebuild(self, self.archive, config)


if __name__ == '__main__':
    unittest.main()
