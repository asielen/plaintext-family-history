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
import time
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
import source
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


@contextlib.contextmanager
def each_picture_takes(seconds: float, also=lambda path: None):
    """Reading a picture moves the index's clock on by `seconds`, without the
    wait. Yields the names of the pictures read; `also` runs at each."""
    now, read = [0.0], []
    real = index.kept_fingerprint

    def slow(path):
        also(path)
        read.append(Path(path).name)
        now[0] += seconds
        return real(path)
    clock = mock.Mock(wraps=time)
    clock.monotonic = lambda: now[0]
    with mock.patch.object(index, 'time', clock), mock.patch.object(index, 'kept_fingerprint', slow):
        yield read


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

    def test_a_file_no_record_lists_is_missed_until_the_next_full_index_or_report(self):
        """Laid by hand into a source's folder, or moved there from another
        source. `fha lint` names it too (E011) when it carries the id."""
        words = b'words on the back, laid here by hand'
        for n, see in enumerate((lambda: self.build(), lambda: index.refresh_index(self.root, self.config))):
            with self.subTest(n=n):
                laid = self.folder(1) / f'back-{n}.txt'
                laid.write_bytes(words + b'.' * n)
                self.filed(7 + n, moved__png=_png(50 + n))
                self.build()
                laid_later = self.folder(2 + n) / f'later-{n}.txt'
                laid_later.write_bytes(b'laid here after the index' + b'.' * n)
                moved = (self.folder(7 + n) / 'moved.png').rename(self.folder(2 + n) / f'moved-{n}.png')
                self.assertIsNone(self.held(laid_later.read_bytes(), 'back.txt'))
                self.assertIsNone(self.held(_png(50 + n), 'back.png'))
                see()
                self.assertEqual(self.same_without_index(laid.read_bytes(), 'back.txt'), laid)
                self.assertEqual(self.same_without_index(laid_later.read_bytes(), 'back.txt'), laid_later)
                self.assertEqual(self.same_without_index(_png(50 + n, b'a caption'), 'back.png'), moved)
        self.all_found()

    def test_a_folder_with_such_a_file_stays_closed_for_any_other(self):
        (self.folder(1) / 'back.txt').write_bytes(b'words on the back, laid here by hand')
        self.build()
        with opened(self.root) as found:
            self.assertIsNone(self.held(b'new', 'new.txt'))
        self.assertFalse([p for p in found if _sid(1) in p])
        self.record(2, self.folder(2) / 'deed.pdf', self.folder(2) / 'gone.pdf')
        with opened(self.root) as found:
            index.update_index(self.root, self.config, changed=True)
        self.assertFalse([p for p in found if p.startswith('documents') and _sid(1) in p],
                         'a quick update looked in the folder of another source')

    def test_a_damaged_list_of_such_files_is_no_list(self):
        for text in ('', '[]', '{"documents/letter": "x"}', '{"documents/letter/a": null}'):
            _lib.loose_files_path(self.root).write_text(text, encoding='utf-8')
            self.all_found()

    def test_a_file_in_no_folder_of_a_filed_source_is_always_found(self):
        loose = self.root / 'documents' / 'letter' / 'loose.txt'
        loose.write_bytes(b'in no folder of a source')
        self.assertEqual(self.same_without_index(b'in no folder of a source', 'a.txt'), loose)
        nobody = self.root / 'documents' / 'letter' / f'gone_{_sid(99)}'
        nobody.mkdir()
        (nobody / 'page.txt').write_bytes(b'its record was lost')
        self.assertEqual(self.same_without_index(b'its record was lost', 'b.txt'), nobody / 'page.txt')

    def test_pictures_of_nearly_the_same_size_without_a_fingerprint(self):
        """The index knows only their size, so they are read, as with no index."""
        for n, shade in ((5, 60), (6, 61), (7, 62)):
            self.filed(n, scan__png=_png(shade, b'c' * (900 + n)))
        self.build(fill=False)
        self.assertEqual(self.same_without_index(_png(61, b'another caption' * 60), 'a.png'),
                         self.folder(6) / 'scan.png')
        self.assertIsNone(self.same_without_index(_png(63, b'c' * 905), 'b.png'))
        # Its caption grew since the index saw it, and the new copy's is longer still.
        (self.folder(6) / 'scan.png').write_bytes(_png(61, b'c' * 60_000))
        self.assertEqual(self.same_without_index(_png(61, b'c' * 110_000), 'c.png'), self.folder(6) / 'scan.png')

    def test_a_record_that_waits_for_a_full_rebuild(self):
        """Two records hold one id, so the index keeps what it had of them,
        although it has noted both as read."""
        more = self.folder(1) / 'more.txt'
        more.write_bytes(b'listed while its record waits')
        record = self.record(1, self.folder(1) / 'scan.png', self.folder(1) / 'words.txt', more)
        shutil.copy2(record, record.with_name('copy of it.md'))
        index.update_index(self.root, self.config, changed=True, allow_full_rebuild=False)
        self.assertTrue(_lib.index_pending_count(self.root)[0])
        self.assertNotIn('more.txt', self.rows())
        self.assertEqual(self.same_without_index(more.read_bytes(), 'again.txt'), more)
        self.all_found()

    def test_a_damaged_list_of_what_waits_and_every_folder_is_listed(self):
        _lib.pending_rebuild_path(self.root, _lib.INDEX_PENDING_TARGET).write_text('cut o', encoding='utf-8')
        with opened(self.root) as found:
            self.held(b'new', 'new.txt')
        self.assertIn(os.path.relpath(self.folder(4), self.root), found)
        self.all_found()

    def test_a_tiff_whose_keyword_was_cleared(self):
        """Its record stays as it was, but the index reads the new size."""
        scan, = self.filed(5, **{f'map_{_sid(5)}__tif': self.tiff + b'with a stray name'})
        self.build()

        def edit(path, **_kw):
            path.write_bytes(self.tiff + b'without')
            fields['subject'].clear()
        fields = {'keywords': [], 'subject': ['Margaret Hartley'], 'hierarchical': []}
        with mock.patch.object(source, '_run_exiftool_read_keyword_fields',
                               lambda p: {k: list(v) for k, v in fields.items()}), \
                mock.patch.object(source, '_run_exiftool_edit_keyword_fields', edit), \
                contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(out):
            code = source._standalone_main(['clear-keyword', _sid(5), '--keyword', 'Margaret Hartley',
                                            '--root', str(self.root)])
        self.assertEqual(code, EXIT_CLEAN, out.getvalue())
        self.assertNotIn('index', out.getvalue())
        self.assertEqual(self.same_without_index(self.tiff + b'without', 'again.tif'), scan)
        assert_matches_full_rebuild(self, self.root)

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

    def test_a_quick_update_reads_pictures_for_two_seconds_and_the_answer_stays(self):
        """A tagging program changed all the photos of a source: accepting a
        fact on it, or a report, does not wait for all of them."""
        photos = self.filed(2, **{f'p{n}__png': _png(100 + n) for n in range(9)})
        self.update()
        record = next((self.root / 'sources').rglob('letter-2_*.md'))
        for shift, action in enumerate((self.update, lambda: index.refresh_index(self.root, self.config)), 1):
            with self.subTest(shift=shift):
                for photo in photos:
                    os.utime(photo, (shift, shift))
                record.write_text(record.read_text(encoding='utf-8') + '\nA line.\n', encoding='utf-8')
                with each_picture_takes(0.5) as read:
                    action()
                self.assertEqual(len(read), 4)
                self.assertEqual(sum(self.rows()[p.name][2] is None for p in photos), 5)
                for n, photo in enumerate(photos):
                    self.assertEqual(self.same_without_index(_png(100 + n, b'a caption'), 'again.png'), photo)
                assert_matches_full_rebuild(self, self.root)
                index.fill_fingerprints(self.root, self.config)
                self.assertFalse([p for p in photos if self.rows()[p.name][2] is None])

    def test_two_files_of_one_size_and_time_keep_their_own_fingerprints(self):
        """As when a program unpacks a folder and gives every file one time."""
        photos = self.filed(2, **{f'p{n}__png': _png(100 + n) for n in range(3)})
        self.assertEqual(len({p.stat().st_size for p in photos}), 1)
        for photo in photos:
            os.utime(photo, (1, 1))
        self.build()
        self.build()
        self.update()
        self.assertEqual([self.rows()[p.name][2] for p in photos], [picture_fingerprint(p) for p in photos])
        self.record(2, *photos[:2], photos[2].rename(photos[2].with_name('farm.png')))
        self.update()
        self.assertEqual(self.rows()['farm.png'][2], picture_fingerprint(self.folder(2) / 'farm.png'))

    def test_a_photo_added_later_does_not_get_the_fingerprint_of_the_one_beside_it(self):
        """Two photos from one zip file have one time, and uncompressed ones
        of one format have one size too. The second is filed a day later."""
        first, = self.filed(2, first__png=_png(101))
        os.utime(first, (1, 1))
        self.build()
        second = first.with_name('second.png')
        second.write_bytes(_png(102))
        os.utime(second, (1, 1))
        self.assertEqual(second.stat().st_size, first.stat().st_size)
        self.record(2, first, second)
        self.update()
        self.assertEqual(self.rows()['second.png'][2], picture_fingerprint(second))
        self.assertEqual(self.same_without_index(_png(102, b'a caption'), 'again.png'), second)

    def test_a_report_sees_a_file_changed_by_hand(self):
        self.words.write_bytes(b'other words, typed again')
        self.scan.write_bytes(_png(5, b'better'))
        index.refresh_index(self.root, self.config)
        self.assertEqual(self.rows()['scan.png'][2], picture_fingerprint(self.scan))
        assert_matches_full_rebuild(self, self.root)


class ReadingPicturesAfterwards(ArchiveBase):
    """`fha index` reads pictures once everything else is done, and nobody waits for it."""

    def setUp(self):
        super().setUp()
        self.filed(1, **{f'p{n}__png': _png(n) for n in range(6)})
        self.out = io.StringIO()

    def run_index(self, *words: str) -> int:
        with contextlib.redirect_stdout(self.out), contextlib.redirect_stderr(self.out):
            return index._standalone_main([*words, '--root', str(self.root)])

    def test_another_command_can_save_and_its_result_is_in_the_index(self):
        self.build(fill=False)
        for words in ((), ('--catch-up',)):
            seen = []

            def in_a_second_window(_path):
                self.assertIn('still to be read', self.out.getvalue())
                self.assertFalse(_lib.heavy_run_lock_path(self.root).exists())
                if not seen:
                    n = 2 + len(words)
                    self.filed(n, note__txt=b'saved meanwhile')
                    seen.append(_lib.write_through_index(self.root, 'fha claim', [
                        self.root / 'sources' / 'letter' / f'letter-{n}_{_sid(n)}.md'])[0])
                    with contextlib.closing(sqlite3.connect(self.db)) as conn:
                        seen.append(conn.execute('SELECT COUNT(*) FROM sources').fetchone()[0])
            with self.subTest(words=words), contextlib.closing(sqlite3.connect(self.db)) as conn:
                with conn:
                    conn.execute('UPDATE source_files SET fingerprint = NULL')
                with each_picture_takes(0.1, in_a_second_window) as read:
                    self.assertEqual(self.run_index(*words), EXIT_CLEAN)
                self.assertEqual((seen, len(read)), (['updated', 2 + len(words)], 6))
                self.assertEqual([name for name, row in self.rows().items() if row[2] is None], ['note.txt'])

    def test_it_says_so_after_every_other_result_and_only_when_there_are_any(self):
        self.run_index()
        first, second = self.out.getvalue().strip().splitlines()
        self.assertTrue(first.startswith('Index rebuilt'))
        for words in ('6 filed pictures', 'go on working', 'Ctrl+C'):
            self.assertIn(words, second)
        self.out.truncate(0)
        self.run_index()
        self.assertNotIn('still to be read', self.out.getvalue())
        self.out.truncate(0)
        self.run_index('--changed')
        self.run_index(_sid(1))
        self.assertNotIn('still to be read', self.out.getvalue())

    def test_what_was_read_is_saved_every_second_with_the_index_closed_between(self):
        self.build(fill=False)
        unsaved = []

        def look(_path):
            with contextlib.closing(sqlite3.connect(self.db, timeout=0)) as conn, conn:
                conn.execute('BEGIN IMMEDIATE')         # refused while anyone is writing
                saved = conn.execute("SELECT COUNT(*) FROM source_files WHERE fingerprint != ''").fetchone()[0]
            unsaved.append(len(unsaved) - saved)
        with each_picture_takes(0.4, look):
            index.fill_fingerprints(self.root, self.config)
        self.assertEqual(unsaved, [0, 1, 2, 0, 1, 2])

    def test_ctrl_c_ends_it_with_the_exit_code_of_the_index(self):
        def stop(_path):
            raise KeyboardInterrupt
        with each_picture_takes(0.1, stop):
            self.assertEqual(self.run_index(), EXIT_CLEAN)
            broken = self.root / 'sources' / 'letter' / f'broken_{_sid(8)}.md'
            broken.write_text(f'---\nid: {_sid(8)}\ntitle: [\n---\n', encoding='utf-8')
            self.assertEqual(self.run_index(), EXIT_WARNINGS)
        self.assertNotIn('Traceback', self.out.getvalue())
        self.assertFalse(_lib.heavy_run_lock_path(self.root).exists())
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
