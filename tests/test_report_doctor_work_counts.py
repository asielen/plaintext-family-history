"""
test_report_doctor_work_counts.py - `fha report` and `fha doctor` do not do
the same work again for every place name, photo or source.

On a large archive the two commands took over a minute, most of it spent on
work already done a moment before: the list of places prepared anew for every
place name, a photo folder listed again for every source, every photo measured
against every place. A test that times them would pass or fail with the
computer, so these count the work at two sizes instead: how often something is
prepared, compared, listed or asked of the system.

Work left out must not change an answer. Each shortcut is therefore also held
to the plain way of doing it, kept here as the reference, on many made-up
cases. The random ones start from a fixed number, so a failure repeats.
"""

from __future__ import annotations

import contextlib
import datetime
import io
import os
import random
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

import _lib  # noqa: E402
import doctor  # noqa: E402
import index as index_mod  # noqa: E402
import photoindex  # noqa: E402
import places  # noqa: E402
import report  # noqa: E402

CFG = {'roots': {'photos': 'photos', 'documents': 'documents'}}
PERSON = 'p-de957bcda1'


def _quiet(call, *args, **kwargs):
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return call(*args, **kwargs)


def _exif(paths, fields=None):
    """A stand-in for exiftool: no photo carries any metadata."""
    return [{'SourceFile': str(p)} for p in paths]


class _Archives(unittest.TestCase):
    """Made-up archives of a chosen size."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        patch = mock.patch.object(photoindex, '_run_exiftool', _exif)
        patch.start()
        self.addCleanup(patch.stop)

    def archive(self, name: str, *, places_n: int = 0, texts: int = 0, photos: int = 0,
                sources: int = 0, backs: bool = False, claims_of_first: int = 3) -> Path:
        """`places_n` registered places, `texts` place names without a link
        (three claims each, `claims_of_first` for the first), `photos` photos in one folder, and `sources`
        photo records that each list one of them."""
        root = self.base / name
        for folder in ('people', 'sources/photos', 'sources/other', 'places', 'photos/album'):
            (root / folder).mkdir(parents=True)
        (root / 'fha.yaml').write_text(
            'roots:\n  photos: photos\n  documents: documents\n', encoding='utf-8')
        (root / 'people' / f'hartley__thomas_{PERSON}.md').write_text(
            f'---\nid: {PERSON}\nname: Thomas Hartley\nliving: false\ntier: stub\n---\n\n',
            encoding='utf-8')
        (root / 'places' / 'places.yaml').write_text(''.join(
            f'- id: l-{i:010d}\n  name: Fairview {i}\n'
            f'  hierarchy: Fairview {i}, Breton County, Kansas, USA\n'
            for i in range(places_n)) or '[]\n', encoding='utf-8')
        for t in range(texts):
            claims = ''.join(
                f'- id: c-{t:07d}{i:03d}\n  type: residence\n  value: Lived there\n'
                f'  persons: [{PERSON}]\n  place_text: "Easton {t}, New York"\n'
                f'  status: accepted\n  reviewed: 2026-07-02\n'
                for i in range(claims_of_first if t == 0 else 3))
            (root / 'sources' / 'other' / f'letter-{t}_s-{t:010d}.md').write_text(
                f'---\nid: s-{t:010d}\ntitle: Letter {t}\nsource_type: other\n---\n\n'
                f'## Claims\n```yaml\n{claims}```\n', encoding='utf-8')
        for i in range(photos):
            (root / 'photos' / 'album' / f'hartley-{i:05d}.jpg').write_bytes(b'x')
            if backs and i % 4 == 0:
                (root / 'photos' / 'album' / f'hartley-{i:05d}-back.jpg').write_bytes(b'x')
        for i in range(sources):
            sid = f's-9{i:09d}'
            (root / 'sources' / 'photos' / f'photo-{i}_{sid}.md').write_text(
                f'---\nid: {sid}\ntitle: Photo {i}\nsource_type: photo\nfiles:\n'
                f'  - file: photos/album/hartley-{i:05d}.jpg\n    is_primary: true\n---\n\n',
                encoding='utf-8')
        return root


# ── The list of places ───────────────────────────────────────────────────────

class PlacesPreparedOnceTests(_Archives):
    def _prepared(self, name: str, texts: int) -> int:
        # The first name has so many claims that the report's banner looks it up too.
        root = self.archive(name, places_n=5, texts=texts, claims_of_first=20)
        spy = mock.Mock(wraps=_lib.prepare_place_registry)
        with mock.patch.object(_lib, 'prepare_place_registry', spy), \
                mock.patch.object(report, 'prepare_place_registry', spy):
            result = _quiet(report.run_report, root, CFG, full=True)
        self.assertEqual(len(result['place_escalations']), 1)
        self.assertEqual('\n'.join(result['sections']['place-candidates']).count(
            'fha confirm place'), texts)
        return spy.call_count

    def test_once_a_report_however_many_names_have_no_link(self) -> None:
        self.assertEqual([self._prepared('small', 3), self._prepared('large', 30)], [1, 1])


def _plain_match(root: Path, text: str, rows: list[dict], prepared: list[dict]) -> dict:
    """`match_place_text_to_registry` with every place compared in full."""
    miss = {'tier': None, 'place_id': None, 'name': None, 'registry_error': None,
            'ambiguous_ids': None}
    if not _lib.normalize_place_text(text):
        return miss
    key = _lib.place_text_cluster_key(text)
    fits: dict[str, str] = {}
    near: dict[str, str] = {}
    for place in prepared:
        name = _lib.place_text_fits(text, place)
        if name is not None:
            fits.setdefault(place['id'], name)
        elif key in place['tokens']:
            near.setdefault(place['id'], place['tokens'][key])
    for hits, tier in ((fits, 'exact'), (near, 'near')):
        if len(hits) == 1:
            (pid, name), = hits.items()
            return {**miss, 'tier': tier, 'place_id': _lib.fmt_id_display(pid), 'name': name}
        if hits:
            return {**miss, 'ambiguous_ids': sorted(_lib.fmt_id_display(p) for p in hits)}
    return miss


class PlaceComparisonTests(unittest.TestCase):
    TOWNS = ['Fairview', 'Easton', 'St. Mary', 'Łódź', 'Orléans', 'Topeka Co.', 'Cole County',
             'New York', '214 N 5th St', 'Kansas']
    ABOVE = ['Breton County', 'Breton Co.', 'Breton', 'parafia Tykwin', 'Kansas', 'New York',
             'USA', 'U.S.', 'Łódź', 'Washington County']

    def _comparisons(self, places_n: int, texts: int) -> int:
        rows = [{'id': f'l-{i:010d}', 'name': f'Fairview {i}, Kansas'} for i in range(places_n)]
        prepared = _lib.prepare_place_registry(rows)
        with mock.patch.object(_lib, 'place_text_fits', wraps=_lib.place_text_fits) as spy:
            for i in range(texts):
                found = _lib.match_place_text_to_registry(
                    Path('.'), f'Fairview {i}, Kansas', registry=(rows, None), prepared=prepared)
                self.assertEqual(found['tier'], 'exact')
        return spy.call_count

    def test_one_full_comparison_per_name_however_many_places(self) -> None:
        self.assertEqual(self._comparisons(20, 10), 10)
        self.assertEqual(self._comparisons(200, 100), 100)

    def _spelt(self, rnd: random.Random, text: str) -> str:
        """The same name as another hand might write it."""
        plain = str.maketrans('Łłóźé', 'Lloze')
        ways = [
            lambda t: t, str.upper, str.lower, str.swapcase,
            lambda t: t.translate(plain),
            lambda t: t.replace('County', 'Co.'), lambda t: t.replace('Co.', 'County'),
            lambda t: t.replace('St.', 'St'), lambda t: t.replace('St', 'Street'),
            lambda t: t.replace(', ', ',  '), lambda t: f'  {t} ', lambda t: f'{t},',
            lambda t: t.replace(',', ''), lambda t: f'412 Mill Road, {t}', lambda t: f', {t}',
        ]
        for _ in range(rnd.randint(0, 3)):
            text = rnd.choice(ways)(text)
        return text

    def _name(self, rnd: random.Random) -> list[str]:
        return [rnd.choice(self.TOWNS)] + rnd.sample(self.ABOVE, rnd.randint(0, 3))

    def test_the_answer_is_the_one_a_full_comparison_gives(self) -> None:
        rnd = random.Random(1871)
        seen: set = set()
        for _ in range(60):
            rows = []
            for i in range(rnd.randint(0, 12)):
                parts = self._name(rnd)
                row = {'id': f'l-{i:010d}', 'name': parts[0]}
                if rnd.random() < .7:
                    row['hierarchy'] = ', '.join(parts)
                if rnd.random() < .4:
                    row['alt_names'] = [self._spelt(rnd, ', '.join(self._name(rnd)))]
                if rnd.random() < .3:
                    row['name'] = ', '.join(parts)
                rows.append(row)
            prepared = _lib.prepare_place_registry(rows)
            names = [', '.join(self._name(rnd)) for _ in range(40)]
            names += [p['hierarchy'] for p in rows if 'hierarchy' in p]
            texts = [self._spelt(rnd, n) for n in names]
            for n in names[:15]:
                parts = n.split(', ')
                rnd.shuffle(parts)
                texts.append(', '.join(parts))
                texts.append(', '.join(parts[:1]))
            for text in [*texts, '', '   ', ',', ' , ,', '.', '?, Kansas']:
                want = _plain_match(Path('.'), text, rows, prepared)
                got = _lib.match_place_text_to_registry(
                    Path('.'), text, registry=(rows, None), prepared=prepared)
                self.assertEqual(got, want, (text, rows))
                seen.add((got['tier'], bool(got['ambiguous_ids'])))
        # Every kind of answer came up, so the comparison compared something.
        self.assertEqual(seen, {('exact', False), ('near', False), (None, False), (None, True)})


# ── The photo folder ─────────────────────────────────────────────────────────

class _PlainEntry:
    """A file as `os.walk` names it, its time asked of the system."""

    def __init__(self, folder: str, name: str) -> None:
        self.name = name
        self.path = os.path.join(folder, name)

    def stat(self):
        return Path(self.path).stat()


def _plain_walk(root, on_error=None):
    for folder, dirnames, names in os.walk(root, onerror=on_error):
        yield folder, dirnames, [_PlainEntry(folder, n) for n in names]


def _denying(shut: set[str]):
    """`os.scandir` that will not list the folders in `shut` (taking away the
    permission does nothing for an administrator, or on Windows)."""
    real = os.scandir

    def scandir(path='.'):
        if os.path.normcase(os.fspath(path)) in shut:
            raise PermissionError(13, 'Permission denied', os.fspath(path))
        return real(path)

    return scandir


class PhotoTimesFromTheListingTests(_Archives):
    def _asked(self, name: str, photos: int) -> int:
        root = self.archive(name, photos=photos)
        _quiet(index_mod.build_index, root, CFG)
        _quiet(photoindex.run_scan, root, CFG)
        real = os.stat
        asked = []

        def counting(path, *args, **kwargs):
            if str(path).endswith('.jpg'):
                asked.append(path)
            return real(path, *args, **kwargs)

        with mock.patch('os.stat', counting):
            self.assertEqual(_lib.photoindex_status(root, CFG)[0], 'fresh')
        return len(asked)

    def test_no_photo_is_asked_about_on_its_own(self) -> None:
        self.assertEqual([self._asked('small', 5), self._asked('large', 50)], [0, 0])

    def _change(self, rnd: random.Random, photos: Path, shut: set[str], n: int) -> str:
        """One thing that can happen to a photo library."""
        files = [p for p in sorted(photos.rglob('*')) if p.is_file() and not p.is_symlink()]
        folders = [photos] + [p for p in sorted(photos.rglob('*'))
                              if p.is_dir() and not p.is_symlink()]
        folder = rnd.choice(folders)
        kind = rnd.choice(['add', 'edit', 'delete', 'rename', 'folder', 'shut', 'open', 'link',
                           'file link', 'broken link', 'old', 'odd time', 'other file', 'calm'])
        if kind == 'add':
            (folder / rnd.choice([f'new-{n}.jpg', f'NEW-{n}.JPG', f'été-{n}.tif'])).write_bytes(b'n')
        elif kind == 'edit' and files:
            later = time.time() + rnd.choice([-90, 0, 90])
            os.utime(rnd.choice(files), (later, later))
        elif kind == 'delete' and files:
            rnd.choice(files).unlink()
        elif kind == 'rename' and files:
            rnd.choice(files).rename(folder / f'moved-{n}.jpg')
        elif kind == 'folder':
            new = folder / rnd.choice([f'album {n}', f'Skipped {n}'])
            new.mkdir()
            (new / 'picnic.jpg').write_bytes(b'n')
        elif kind == 'shut':
            shut.add(os.path.normcase(str(folder)))
        elif kind == 'open':
            shut.clear()
        elif kind in ('link', 'file link', 'broken link'):
            target = {'link': self.base / 'elsewhere', 'broken link': self.base / 'gone.jpg',
                      'file link': self.base / 'elsewhere' / 'far.jpg'}[kind]
            try:
                os.symlink(target, folder / f'{kind}-{n}.jpg', target_is_directory=kind == 'link')
            except (OSError, NotImplementedError):
                return 'calm'   # Windows without the right to make links
        elif kind == 'old':
            # Everything as old as it was: only the list of names can tell.
            for p in [*files, *folders]:
                if p.exists():
                    os.utime(p, (1_600_000_000, 1_600_000_000))
        elif kind == 'odd time' and files:
            try:
                when = rnd.choice([0, 1, 1_700_000_000.123456, 4_102_444_800])
                os.utime(rnd.choice(files), (when, when))
            except OSError:
                return 'calm'
        elif kind == 'other file':
            (folder / rnd.choice(['Thumbs.db', 'notes.pdf', f'x{n}.tif_original'])).write_bytes(b'n')
        return kind

    def test_it_notices_what_asking_for_each_photo_noticed(self) -> None:
        (self.base / 'elsewhere').mkdir()
        (self.base / 'elsewhere' / 'far.jpg').write_bytes(b'x')
        rnd = random.Random(1880)
        answers: set = set()
        kinds: set[str] = set()
        for run in range(12):
            root = self.archive(f'run{run}', photos=6)
            cfg = {**CFG, 'photos_ignore': ['Skipped*', '*.tif']} if run % 2 else CFG
            _quiet(index_mod.build_index, root, cfg)
            _quiet(photoindex.run_scan, root, cfg)
            shut: set[str] = set()
            for n in range(18):
                kinds.add(self._change(rnd, root / 'photos', shut, n))
                now = time.time() + 5
                with mock.patch('os.scandir', _denying(shut)), \
                        mock.patch.object(_lib.time, 'time', return_value=now):
                    got = _lib.photoindex_status(root, cfg)
                    errors: list = []
                    listed = [(f, sorted(d), sorted((e.name, e.path) for e in files))
                              for f, d, files in _lib._walk_file_entries(root / 'photos', errors.append)]
                    plain_errors: list = []
                    plain = [(f, sorted(d), sorted((e.name, e.path) for e in files))
                             for f, d, files in _plain_walk(root / 'photos', plain_errors.append)]
                    with mock.patch.object(_lib, '_walk_file_entries', _plain_walk):
                        want = _lib.photoindex_status(root, cfg)
                self.assertEqual(got, want)
                self.assertEqual(listed, plain)
                self.assertEqual([e.filename for e in errors], [e.filename for e in plain_errors])
                answers.add(got[0])
                if n % 6 == 5 and not shut:
                    _quiet(photoindex.run_scan, root, cfg)
        self.assertEqual(answers, {'fresh', 'stale'})
        self.assertGreater(len(kinds), 10)

    def _library(self) -> tuple[Path, Path]:
        root = self.archive('one', photos=4)
        cfg = {**CFG, 'photos_ignore': ['Skipped*']}
        _quiet(index_mod.build_index, root, cfg)
        _quiet(photoindex.run_scan, root, cfg)
        self.cfg = cfg
        self.assertEqual(self._status(root), 'fresh')
        return root, root / 'photos'

    def _status(self, root: Path) -> str:
        return _lib.photoindex_status(root, self.cfg)[0]

    def test_a_folder_that_cannot_be_listed(self) -> None:
        root, photos = self._library()
        with mock.patch('os.scandir', _denying({os.path.normcase(str(photos / 'album'))})):
            self.assertEqual(self._status(root), 'stale')

    def test_an_ignored_folder_is_not_entered(self) -> None:
        root, photos = self._library()
        (photos / 'Skipped 1').mkdir()
        (photos / 'Skipped 1' / 'x.jpg').write_bytes(b'x')
        later = time.time() + 60
        os.utime(photos / 'Skipped 1' / 'x.jpg', (later, later))
        os.utime(photos, (1_600_000_000, 1_600_000_000))
        with mock.patch('os.scandir', _denying({os.path.normcase(str(photos / 'Skipped 1'))})):
            self.assertEqual(self._status(root), 'fresh')

    def test_a_change_to_an_ignored_file_does_not_count(self) -> None:
        # `photos_ignore:` can name files too, such as a scanner's raw `.tif`.
        root = self.archive('raw', photos=2)
        self.cfg = {**CFG, 'photos_ignore': ['*.tif']}
        raw = root / 'photos' / 'album' / 'hartley-00000.tif'
        raw.write_bytes(b'x')
        _quiet(index_mod.build_index, root, self.cfg)
        _quiet(photoindex.run_scan, root, self.cfg)
        later = time.time() + 60
        os.utime(raw, (later, later))
        self.assertEqual(self._status(root), 'fresh')
        os.utime(raw.with_suffix('.jpg'), (later, later))
        self.assertEqual(self._status(root), 'stale')

    def test_a_photo_whose_time_went_back(self) -> None:
        root, photos = self._library()
        os.utime(photos / 'album' / 'hartley-00001.jpg', (1, 1))
        self.assertEqual(self._status(root), 'stale')

    def test_a_link_to_a_folder_is_not_entered(self) -> None:
        root, photos = self._library()
        away = self.base / 'away'
        away.mkdir()
        try:
            os.symlink(away, photos / 'linked', target_is_directory=True)
        except (OSError, NotImplementedError) as e:
            self.skipTest(f'links are not available here ({e})')
        (away / 'far.jpg').write_bytes(b'x')
        entered = [f for f, _d, _e in _lib._walk_file_entries(photos)]
        self.assertEqual(sorted(entered), sorted([str(photos), str(photos / 'album')]))


class PhotoCatalogAskedOnceTests(_Archives):
    def test_a_report_checks_the_photo_catalog_once(self) -> None:
        for name, photos in (('small', 3), ('large', 30)):
            root = self.archive(name, photos=photos)
            with mock.patch.object(_lib, '_walk_file_entries',
                                   wraps=_lib._walk_file_entries) as spy:
                result = _quiet(report.run_report, root, CFG, full=True)
            self.assertEqual(spy.call_count, 1)
            self.assertIn('photos/album/hartley-00000.jpg',
                          '\n'.join(result['sections']['photo-triage']))


# ── Photos far from every known place ────────────────────────────────────────

def _plain_clusters(points, known, threshold):
    """`places._gps_clusters` with every pair of points measured."""
    near = places._GPS_CLUSTER_RADIUS_M
    remaining = [p for p in points if not any(
        places._haversine_meters(p[1], p[2], *k) <= near for k in known)]
    out = []
    while remaining:
        seed = remaining.pop(0)
        cluster, rest = [seed], []
        for p in remaining:
            close = places._haversine_meters(seed[1], seed[2], p[1], p[2]) <= near
            (cluster if close else rest).append(p)
        remaining = rest
        if len(cluster) >= threshold:
            out.append({'paths': sorted(p[0] for p in cluster), 'photo_count': len(cluster),
                        'lat': sum(p[1] for p in cluster) / len(cluster),
                        'lon': sum(p[2] for p in cluster) / len(cluster)})
    out.sort(key=lambda c: -c['photo_count'])
    return out


class PhotoClusterTests(_Archives):
    def _clusters(self, points, known, threshold=3, status='fresh'):
        root = self.base / 'gps'
        shutil.rmtree(root, ignore_errors=True)
        (root / '.cache').mkdir(parents=True)
        conn = sqlite3.connect(str(root / '.cache' / 'photos.sqlite'))
        conn.execute('CREATE TABLE photos(path TEXT, group_id TEXT, gps_lat REAL, gps_lon REAL, '
                     'is_primary INTEGER)')
        conn.executemany('INSERT INTO photos VALUES (?,?,?,?,1)',
                         [(p, p, lat, lon) for p, lat, lon in points])
        conn.commit()
        conn.close()
        return places._gps_clusters(root, CFG, known, threshold, status)

    def _measured(self, towns: int) -> int:
        points = [(f'photos/{t:04d}-{i}.jpg', 30 + t * .01, -95.6)
                  for t in range(towns) for i in range(4)]
        known = [(30 + t * .01, -90.0) for t in range(towns)]
        with mock.patch.object(places, '_haversine_meters',
                               wraps=places._haversine_meters) as spy:
            self.assertEqual(len(self._clusters(points, known)), towns)
        return spy.call_count

    def test_ten_times_the_photos_and_places_is_ten_times_the_measuring(self) -> None:
        self.assertEqual(self._measured(100), 10 * self._measured(10))

    def test_a_photo_catalog_that_is_out_of_date_is_not_used(self) -> None:
        points = [(f'photos/{i}.jpg', 40.0, -95.6) for i in range(3)]
        self.assertEqual(len(self._clusters(points, [])), 1)
        said = io.StringIO()
        with contextlib.redirect_stderr(said):
            self.assertEqual(self._clusters(points, [], status='stale'), [])
        self.assertIn('Run `fha photoindex`', said.getvalue())

    def test_a_latitude_that_does_not_exist_is_measured_against_everything(self) -> None:
        # A mistyped 400 comes out, once measured, as the same spot as 40.
        points = [(f'photos/{i}.jpg', 40.0, -95.6) for i in range(3)]
        self.assertEqual(self._clusters(points, [(400.0, -95.6)]), [])
        self.assertEqual(len(self._clusters(points, [(41.0, -95.6)])), 1)

    def test_the_clusters_are_those_of_measuring_every_pair(self) -> None:
        rnd = random.Random(1895)
        found = 0
        for _ in range(150):
            # Towns a few hundred metres apart at most, at the equator, the
            # poles, the date line and at latitudes nobody can stand on.
            lat0 = rnd.choice([39.8, 0.0, -0.001, 89.9995, -89.9995, 90.5, 200.0])
            lon0 = rnd.choice([-95.6, 0.0, 179.9995, -180.0])
            size = rnd.choice([.001, .003, .01])

            def spot():
                return lat0 + rnd.uniform(-size, size), lon0 + rnd.uniform(-size, size)

            points = [(f'photos/{i:03d}.jpg', *spot()) for i in range(rnd.randint(0, 40))]
            points += [(f'photos/again-{p[0][7:]}', *p[1:]) for p in points[:5]]
            points.sort()
            known = [spot() for _ in range(rnd.randint(0, 4))]
            want = _plain_clusters(points, known, 3)
            self.assertEqual(self._clusters(points, known), want)
            found += len(want)
        self.assertGreater(found, 100)


# ── Back scans ───────────────────────────────────────────────────────────────

class BackScanFolderTests(_Archives):
    def _check(self, root: Path):
        lines: list[str] = []
        doctor._check_orphaned_back_photos(root, CFG, lines, [])
        return lines

    def _work(self, name: str, n: int) -> tuple[int, int]:
        root = self.archive(name, photos=n, sources=n, backs=True)
        listed, asked = [], []
        scandir, listdir, stat = os.scandir, os.listdir, os.stat
        album = str(root / 'photos' / 'album')

        def count(real, into, wanted):
            def call(path='.', *args, **kwargs):
                if wanted(str(path)):
                    into.append(path)
                return real(path, *args, **kwargs)
            return call

        with mock.patch('os.scandir', count(scandir, listed, lambda p: p == album)), \
                mock.patch('os.listdir', count(listdir, listed, lambda p: p == album)), \
                mock.patch('os.stat', count(stat, asked, lambda p: p.endswith('.jpg'))):
            lines = self._check(root)
        self.assertEqual(len(lines), n // 4)
        return len(listed), len(asked)

    def test_a_folder_is_listed_once_however_many_sources_use_it(self) -> None:
        small_listed, small_asked = self._work('small', 8)
        large_listed, large_asked = self._work('large', 80)
        self.assertEqual(large_listed, small_listed)
        self.assertLessEqual(large_asked, 10 * small_asked)

    def test_the_back_of_a_photo_listed_with_capitals_is_found(self) -> None:
        root = self.archive('capitals', photos=1, sources=1)
        album = root / 'photos' / 'album'
        (album / 'hartley-00000.jpg').rename(album / 'Hartley-00000.JPG')
        record, = (root / 'sources' / 'photos').glob('*.md')
        record.write_text(record.read_text(encoding='utf-8').replace(
            'hartley-00000.jpg', 'Hartley-00000.JPG'), encoding='utf-8')
        (album / 'hartley-00000-back.jpg').write_bytes(b'x')
        self.assertIn('orphaned back scan: photos/album/hartley-00000-back.jpg',
                      '\n'.join(self._check(root)))

    def test_every_kind_of_back_is_still_found(self) -> None:
        root = self.archive('kinds', photos=6, sources=6)
        album = root / 'photos' / 'album'
        for name in ('hartley-00000-BACK.jpg', 'HARTLEY-00001-back.jpeg', 'hartley-00002_back.png',
                     'hartley-00003-back.md', 'hartley-00004b-back.jpg',
                     'hartley-00005-back.jpg', 'hartley-00005_back.tif'):
            (album / name).write_bytes(b'x')
        (album / 'hartley-00003-back.jpg').mkdir()   # a folder named like a back
        said = '\n'.join(self._check(root))
        for name in ('hartley-00000-BACK.jpg', 'HARTLEY-00001-back.jpeg', 'hartley-00002_back.png'):
            self.assertIn(f'orphaned back scan: photos/album/{name}', said)
        self.assertIn('ambiguous back scan', said)
        self.assertNotIn('hartley-00003-back', said)
        self.assertNotIn('hartley-00004b-back', said)


# ── This week in the family ──────────────────────────────────────────────────

class CalendarReadOnceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        root = Path(tmp.name) / 'archive'
        shutil.copytree(ROOT / 'example-archive', root,
                        ignore=shutil.ignore_patterns('generated', '.cache'))
        _quiet(index_mod.build_index, root, _lib.load_fha_yaml(root))
        cls.conn = sqlite3.connect(str(root / '.cache' / 'index.sqlite'))
        cls.conn.row_factory = sqlite3.Row
        cls.addClassCleanup(cls.conn.close)

    def _reads(self, call) -> int:
        said: list[str] = []
        self.conn.set_trace_callback(said.append)
        try:
            call()
        finally:
            self.conn.set_trace_callback(None)
        return sum('FROM claims c' in s for s in said)

    def test_every_claim_is_read_once_however_many_days_are_asked_for(self) -> None:
        start = datetime.date(2026, 12, 24)
        for days in (7, 70):
            self.assertEqual(self._reads(
                lambda: _lib.family_calendar_week(self.conn, start, days=days)), 1)
        self.assertEqual(self._reads(lambda: _lib.family_calendar_year(self.conn, 2026)), 1)

    def test_a_long_week_holds_what_each_day_holds(self) -> None:
        start = datetime.date(2026, 7, 1)
        one_by_one = []
        for offset in range(366):
            day = start + datetime.timedelta(days=offset)
            one_by_one += _lib.family_calendar_events(
                self.conn, month=day.month, day=day.day, this_year=day.year)
        self.assertTrue(one_by_one)
        self.assertEqual(_lib.family_calendar_week(self.conn, start, days=366), one_by_one)


if __name__ == '__main__':
    unittest.main()
