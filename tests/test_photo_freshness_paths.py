"""
test_photo_freshness_paths.py - #679: checking the photo catalog is current
must give the same answer, faster.

Every photo-aware command (`fha photoindex`, `fha find`, `fha report`,
`fha site`) first asks whether the photo catalog is up to date. That check
names every photo under the photos folder the way the catalog stores it, and
it used to ask the operating system for each photo's real path twice: 6-15
seconds per command on a library of 24,000 photos. `path_to_alias_mapper`
asks once per folder instead. A scan also looked up each photo source by
walking all of `sources/` once per source; `find_source_records` walks once.

What these tests hold to: the faster ways answer exactly what the old ones
did, for photos added, removed, edited and moved; for a photos root outside
the archive, reached through a symlink or a Windows junction, or spelt in a
different case; and for a photo that is itself a symlink. Where a test can
compare against the old function directly it does, so a difference anywhere
shows up as a failed equality, not a missed assertion.

Synthetic tmp archives only.
"""

import contextlib
import io
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import photoindex
from _lib import (
    find_source_record,
    find_source_records,
    path_to_alias,
    path_to_alias_mapper,
    photoindex_manifest_path,
    photoindex_status,
    read_path_manifest,
)


def _symlink_or_skip(test: unittest.TestCase, link: Path, target: Path, *, is_dir: bool) -> None:
    try:
        os.symlink(target, link, target_is_directory=is_dir)
    except (OSError, NotImplementedError) as e:
        test.skipTest(f'symlinks not available here ({e})')


def _junction_or_skip(test: unittest.TestCase, link: Path, target: Path) -> None:
    if os.name != 'nt':
        test.skipTest('junctions are Windows-only')
    try:
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
    except (ImportError, OSError) as e:
        test.skipTest(f'could not make a junction ({e})')


def _scandir_denying(unreadable: Path):
    """os.scandir that refuses to list one folder (the seam the other
    unreadable-folder tests use; chmod means nothing to root or Windows)."""
    real_scandir = os.scandir
    target = unreadable.resolve()

    def scandir(path='.'):
        try:
            denied = Path(path).resolve() == target
        except (TypeError, ValueError, OSError):
            denied = False
        if denied:
            err = PermissionError(13, 'Permission denied')
            err.filename = str(path)
            raise err
        return real_scandir(path)

    return scandir


def _files_under(root: Path) -> list[Path]:
    out = []
    for dirpath, _dirs, names in os.walk(root):
        out += [Path(dirpath) / n for n in names]
    return out


class PathToAliasMapperTests(unittest.TestCase):
    """The mapper answers what `path_to_alias` answers, path for path."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.archive = self.base / 'archive'
        self.archive.mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _photos(self, folder: Path) -> list[Path]:
        (folder / 'Hartley 1902').mkdir(parents=True)
        (folder / 'Hartley 1902' / 'wedding.jpg').write_bytes(b'x')
        (folder / 'Hartley 1902' / 'wedding-back.jpg').write_bytes(b'x')
        (folder / 'portrait.jpg').write_bytes(b'x')
        return _files_under(folder)

    def _assert_same(self, cfg: dict, paths: list[Path]) -> None:
        alias_of = path_to_alias_mapper('photos', cfg, self.archive)
        for p in paths:
            with self.subTest(path=str(p)):
                self.assertEqual(alias_of(p), path_to_alias(p, 'photos', cfg, self.archive))
        # Asked a second time, from the remembered folder listing.
        for p in paths:
            self.assertEqual(alias_of(p), path_to_alias(p, 'photos', cfg, self.archive))

    def test_root_inside_the_archive(self) -> None:
        paths = self._photos(self.archive / 'photos')
        cfg = {'roots': {'photos': 'photos'}}
        self._assert_same(cfg, paths)
        alias_of = path_to_alias_mapper('photos', cfg, self.archive)
        self.assertEqual(alias_of(self.archive / 'photos' / 'Hartley 1902' / 'wedding.jpg'),
                         'photos/Hartley 1902/wedding.jpg')
        self.assertEqual(alias_of(self.archive / 'photos' / 'portrait.jpg'), 'photos/portrait.jpg')

    def test_root_outside_the_archive(self) -> None:
        # The owner's real layout: the photos live on another drive.
        library = self.base / 'Family Photos'
        paths = self._photos(library)
        self._assert_same({'roots': {'photos': str(library)}}, paths)

    def test_relative_root_with_dot_dot(self) -> None:
        paths = self._photos(self.base / 'shared-photos')
        self._assert_same({'roots': {'photos': '../shared-photos'}}, paths)

    def test_a_file_outside_the_root(self) -> None:
        # path_to_alias falls back to the absolute path; so must the mapper.
        stray = self.base / 'elsewhere'
        stray.mkdir()
        (stray / 'stray.jpg').write_bytes(b'x')
        self._photos(self.archive / 'photos')
        self._assert_same({'roots': {'photos': 'photos'}}, [stray / 'stray.jpg'])

    def test_root_through_a_directory_symlink(self) -> None:
        real = self.base / 'real-photos'
        self._photos(real)
        link = self.base / 'linked-photos'
        _symlink_or_skip(self, link, real, is_dir=True)
        cfg = {'roots': {'photos': str(link)}}
        # Paths spelt through the link, as a walk of the configured root gives them.
        self._assert_same(cfg, _files_under(link))

    def test_root_through_a_junction(self) -> None:
        real = self.base / 'real-photos'
        self._photos(real)
        link = self.base / 'junction-photos'
        _junction_or_skip(self, link, real)
        cfg = {'roots': {'photos': str(link)}}
        self._assert_same(cfg, _files_under(link))

    def test_a_subfolder_that_is_a_junction(self) -> None:
        root = self.archive / 'photos'
        self._photos(root)
        outside = self.base / 'scans'
        outside.mkdir()
        (outside / 'letter.jpg').write_bytes(b'x')
        _junction_or_skip(self, root / 'scans', outside)
        self._assert_same({'roots': {'photos': 'photos'}}, _files_under(root))

    def test_a_photo_that_is_a_symlink(self) -> None:
        # Its real path is wherever it points, inside the root or out of it.
        root = self.archive / 'photos'
        self._photos(root)
        outside = self.base / 'outside.jpg'
        outside.write_bytes(b'x')
        _symlink_or_skip(self, root / 'to-outside.jpg', outside, is_dir=False)
        _symlink_or_skip(self, root / 'to-wedding.jpg',
                         root / 'Hartley 1902' / 'wedding.jpg', is_dir=False)
        _symlink_or_skip(self, root / 'dangling.jpg', self.base / 'gone.jpg', is_dir=False)
        self._assert_same({'roots': {'photos': 'photos'}}, _files_under(root))

    def test_a_name_in_another_case_and_a_missing_file(self) -> None:
        # On Windows the real path carries the case on disk, not the case
        # asked about; a file that is not there keeps the name as given.
        root = self.archive / 'photos'
        self._photos(root)
        self._assert_same({'roots': {'photos': 'photos'}}, [
            root / 'PORTRAIT.JPG',
            root / 'hartley 1902' / 'Wedding.jpg',
            root / 'not-there.jpg',
            root / 'no-such-folder' / 'x.jpg',
        ])

    def test_root_spelt_in_another_case(self) -> None:
        library = self.base / 'Family Photos'
        paths = self._photos(library)
        respelt = self.base / 'FAMILY PHOTOS'
        if not respelt.exists():
            self.skipTest('case-sensitive file system')
        self._assert_same({'roots': {'photos': str(respelt)}}, paths)
        self._assert_same({'roots': {'photos': str(respelt)}}, _files_under(respelt))

    def test_a_folder_that_will_not_list_goes_the_exact_way(self) -> None:
        root = self.archive / 'photos'
        paths = self._photos(root)
        with mock.patch('os.scandir', new=_scandir_denying(root / 'Hartley 1902')):
            self._assert_same({'roots': {'photos': 'photos'}}, paths)

    def test_one_real_path_lookup_per_folder(self) -> None:
        # The point of the change: the cost no longer grows with the photos.
        root = self.archive / 'photos'
        for i in range(40):
            (root / 'album').mkdir(parents=True, exist_ok=True)
            (root / 'album' / f'p{i:02d}.jpg').write_bytes(b'x')
        cfg = {'roots': {'photos': 'photos'}}
        alias_of = path_to_alias_mapper('photos', cfg, self.archive)
        real = os.path.realpath
        with mock.patch('os.path.realpath', side_effect=real) as spy:
            for p in _files_under(root):
                alias_of(p)
        self.assertLessEqual(spy.call_count, 2)


class _ScannedArchive(unittest.TestCase):
    """A scanned catalog over a configurable photos root, for status checks."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.archive = self.base / 'archive'
        (self.archive / 'people').mkdir(parents=True)
        (self.archive / 'sources' / 'photos').mkdir(parents=True)
        (self.archive / 'people' / 'hartley__john_P-aaaaaaaaaa.md').write_text(
            '---\nid: P-aaaaaaaaaa\nname: John Hartley\nliving: false\ntier: stub\n'
            '---\n\n', encoding='utf-8')
        self._orig_run_exiftool = photoindex._run_exiftool
        photoindex._run_exiftool = lambda paths: [{'SourceFile': str(p)} for p in paths]

    def tearDown(self) -> None:
        photoindex._run_exiftool = self._orig_run_exiftool
        self._tmp.cleanup()

    def _library(self, folder: Path) -> Path:
        (folder / 'Hartley 1902').mkdir(parents=True)
        (folder / 'Hartley 1902' / 'wedding.jpg').write_bytes(b'x')
        (folder / 'Hartley 1902' / 'wedding-back.jpg').write_bytes(b'x')
        (folder / 'portrait.jpg').write_bytes(b'x')
        return folder

    def _scan(self, photos_value: str) -> dict:
        cfg = {'roots': {'photos': photos_value}}
        (self.archive / 'fha.yaml').write_text(
            f"roots:\n  photos: '{photos_value}'\n", encoding='utf-8')
        with contextlib.redirect_stdout(io.StringIO()):
            photoindex.run_scan(self.archive, cfg)
        return cfg

    def _status(self, cfg: dict) -> str:
        return photoindex_status(self.archive, cfg)[0]

    @staticmethod
    def _age(path: Path, seconds: float) -> None:
        then = time.time() - seconds
        os.utime(path, (then, then))


class PhotoFreshnessVerdictTests(_ScannedArchive):
    """`photoindex_status` still sees every change, and nothing that is not one."""

    def setUp(self) -> None:
        super().setUp()
        self.root = self._library(self.archive / 'photos')
        self.cfg = self._scan('photos')

    def test_a_clean_scan_reads_fresh(self) -> None:
        self.assertEqual(self._status(self.cfg), 'fresh')

    def test_an_added_photo(self) -> None:
        new = self.root / 'Hartley 1902' / 'reception.jpg'
        new.write_bytes(b'y')
        later = time.time() + 60
        os.utime(new, (later, later))
        self.assertEqual(self._status(self.cfg), 'stale')

    def test_an_added_photo_with_an_old_date(self) -> None:
        # A photo copied in keeps its old file date, and the folder's own
        # date is put back here, so only the list of names can see it.
        folder = self.root / 'Hartley 1902'
        new = folder / 'reception.jpg'
        new.write_bytes(b'y')
        self._age(new, 10 * 86400)
        self._age(folder, 10 * 86400)
        self._age(self.root, 10 * 86400)
        self.assertEqual(self._status(self.cfg), 'stale')

    def test_a_removed_photo(self) -> None:
        (self.root / 'portrait.jpg').unlink()
        self._age(self.root, 10 * 86400)
        self.assertEqual(self._status(self.cfg), 'stale')

    def test_an_edited_photo(self) -> None:
        edited = self.root / 'portrait.jpg'
        edited.write_bytes(b'retouched')
        later = time.time() + 60
        os.utime(edited, (later, later))
        self.assertEqual(self._status(self.cfg), 'stale')

    def test_a_moved_photo(self) -> None:
        # Moved between folders with every date put back: only the names
        # tell, and they tell only if they are spelt as the scan spelt them.
        (self.root / 'Hartley 1902' / 'wedding-back.jpg').rename(self.root / 'wedding-back.jpg')
        self._age(self.root / 'wedding-back.jpg', 10 * 86400)
        self._age(self.root / 'Hartley 1902', 10 * 86400)
        self._age(self.root, 10 * 86400)
        self.assertEqual(self._status(self.cfg), 'stale')

    def test_a_rescan_reads_fresh_again(self) -> None:
        (self.root / 'portrait.jpg').unlink()
        self.assertEqual(self._status(self.cfg), 'stale')
        self._scan('photos')
        self.assertEqual(self._status(self.cfg), 'fresh')


class PhotoFreshnessRootLayoutTests(_ScannedArchive):
    """A scan followed by a check must read fresh on every root layout: the
    check and the scan have to spell each photo the same way, or a current
    catalog reads out of date forever."""

    def _fresh_then_stale_on_delete(self, cfg: dict, a_photo: Path) -> None:
        self.assertEqual(self._status(cfg), 'fresh')
        stored = read_path_manifest(photoindex_manifest_path(self.archive))
        self.assertIn('photos/portrait.jpg', stored)
        a_photo.unlink()
        self.assertEqual(self._status(cfg), 'stale')

    def test_root_outside_the_archive(self) -> None:
        library = self._library(self.base / 'Family Photos')
        cfg = self._scan(str(library))
        self._fresh_then_stale_on_delete(cfg, library / 'portrait.jpg')

    def test_root_through_a_symlink(self) -> None:
        real = self._library(self.base / 'real-photos')
        link = self.base / 'linked-photos'
        _symlink_or_skip(self, link, real, is_dir=True)
        cfg = self._scan(str(link))
        self._fresh_then_stale_on_delete(cfg, real / 'portrait.jpg')

    def test_root_through_a_junction(self) -> None:
        real = self._library(self.base / 'real-photos')
        link = self.base / 'junction-photos'
        _junction_or_skip(self, link, real)
        cfg = self._scan(str(link))
        self._fresh_then_stale_on_delete(cfg, real / 'portrait.jpg')

    def test_root_spelt_in_another_case(self) -> None:
        library = self._library(self.base / 'Family Photos')
        respelt = self.base / 'FAMILY PHOTOS'
        if not respelt.exists():
            self.skipTest('case-sensitive file system')
        cfg = self._scan(str(respelt))
        self._fresh_then_stale_on_delete(cfg, library / 'portrait.jpg')

    def test_a_photo_that_is_a_symlink(self) -> None:
        library = self._library(self.archive / 'photos')
        outside = self.base / 'loose.jpg'
        outside.write_bytes(b'x')
        _symlink_or_skip(self, library / 'loose-link.jpg', outside, is_dir=False)
        cfg = self._scan('photos')
        self._fresh_then_stale_on_delete(cfg, library / 'portrait.jpg')


class FindSourceRecordsTests(unittest.TestCase):
    """One walk answers what one walk per source answered."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.archive = Path(self._tmp.name)
        self.sources = self.archive / 'sources'
        for sub in ('a-photos', 'b-census', 'c-letters'):
            (self.sources / sub).mkdir(parents=True)
        self._write('a-photos', 'wedding_S-1111111111.md', 'S-1111111111', 'P-aaaaaaaaaa')
        self._write('b-census', 'census_S-2222222222.md', 'S-2222222222', 'P-bbbbbbbbbb')
        self._write('c-letters', 'letter_S-3333333333.md', 'S-3333333333', 'P-cccccccccc')
        # A duplicate id in a later folder: the first one in walk order wins.
        self._write('c-letters', 'copy_S-1111111111.md', 'S-1111111111', 'P-dddddddddd')
        (self.sources / 'b-census' / 'broken_S-4444444444.md').write_text(
            '---\nid: S-4444444444\npeople: [unclosed\n---\n', encoding='utf-8')

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _write(self, sub: str, name: str, sid: str, pid: str) -> None:
        (self.sources / sub / name).write_text(
            f'---\nid: {sid}\ntitle: T\nsource_type: photograph\n'
            f'people:\n  - {pid}\n---\n\nx\n', encoding='utf-8')

    def _one_at_a_time(self, sids: list[str]) -> tuple[dict, list]:
        unreadable: list = []
        out = {sid: find_source_record(self.archive, sid, unreadable=unreadable) for sid in sids}
        return out, unreadable

    def _batch(self, sids: list[str]) -> tuple[dict, list]:
        unreadable: list = []
        return find_source_records(self.archive, sids, unreadable=unreadable), unreadable

    def _assert_same(self, sids: list[str]) -> None:
        old, old_unreadable = self._one_at_a_time(sids)
        new, new_unreadable = self._batch(sids)
        self.assertEqual(new, old)
        self.assertEqual(new_unreadable, old_unreadable)

    def test_found_missing_duplicate_unparseable_and_case(self) -> None:
        self._assert_same(['S-1111111111', 's-2222222222', 'S-3333333333',
                           'S-4444444444', 'S-5555555555'])
        new, _ = self._batch(['s-2222222222'])
        self.assertEqual(new['s-2222222222']['meta']['people'], ['P-bbbbbbbbbb'])

    def test_no_sources_folder(self) -> None:
        empty = tempfile.TemporaryDirectory()
        self.addCleanup(empty.cleanup)
        self.assertEqual(find_source_records(empty.name, ['S-1111111111']),
                         {'S-1111111111': None})

    def test_unreadable_folder_is_reported_exactly_when_the_old_walks_saw_it(self) -> None:
        # Each folder in turn shut, against each set of ids: the folder is
        # reported only when it could have hidden a record that was asked for.
        id_sets = (['S-1111111111'], ['S-2222222222'], ['S-3333333333'],
                   ['S-1111111111', 'S-3333333333'], ['S-5555555555'])
        for sub in ('a-photos', 'b-census', 'c-letters'):
            for sids in id_sets:
                with self.subTest(shut=sub, sids=sids), \
                        mock.patch('os.scandir', new=_scandir_denying(self.sources / sub)):
                    self._assert_same(sids)

    def test_a_scan_reads_sources_once(self) -> None:
        # The regression guard for the speed: one walk of sources/ per scan.
        calls = []
        real = photoindex.find_source_records

        def spy(*a, **k):
            calls.append(a)
            return real(*a, **k)

        archive = Path(tempfile.mkdtemp(dir=self._tmp.name))
        photos = archive / 'photos'
        photos.mkdir()
        for i, sid in enumerate(('S-1111111111', 'S-2222222222', 'S-3333333333')):
            (photos / f'p{i}.jpg').write_bytes(b'x')
            self._write_into(archive, sid)
        keywords = {f'p{i}.jpg': sid for i, sid in
                    enumerate(('S-1111111111', 'S-2222222222', 'S-3333333333'))}
        orig = photoindex._run_exiftool
        photoindex._run_exiftool = lambda paths: [
            {'SourceFile': str(p), 'Keywords': [f'SOURCE: {keywords[Path(p).name]}']}
            for p in paths]
        try:
            with mock.patch.object(photoindex, 'find_source_records', side_effect=spy), \
                    contextlib.redirect_stdout(io.StringIO()):
                photoindex.run_scan(archive, {'roots': {'photos': 'photos'}})
        finally:
            photoindex._run_exiftool = orig
        self.assertEqual(len(calls), 1)

    @staticmethod
    def _write_into(archive: Path, sid: str) -> None:
        folder = archive / 'sources' / 'photos'
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f'photo_{sid}.md').write_text(
            f'---\nid: {sid}\ntitle: T\nsource_type: photograph\n'
            'people:\n  - P-aaaaaaaaaa\n---\n\nx\n', encoding='utf-8')


if __name__ == '__main__':
    unittest.main()
