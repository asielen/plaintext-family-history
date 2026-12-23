"""Photo galleries on the family site (TOOLING §12, "Galleries").

A person, place or event may have hundreds of photographs, so a relative
browses them in a gallery: one tile per physical photo (its back and other
versions inside), oldest first under decade headings, filtered by album and
decade, sixty at a time. The owner's albums listed in fha.yaml are galleries
too. A photo showing a living person is in no gallery and counted nowhere.

The paging is tested on a gallery a little over one page long on every
run, and on one of several thousand photos when FHA_SCALE_TESTS=1 is set.
"""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import index as index_mod  # noqa: E402
import lint  # noqa: E402
from photoindex import _DDL as PHOTOS_DDL  # noqa: E402
from _lib import (  # noqa: E402
    load_fha_yaml, path_to_alias, photoindex_manifest_path, photoindex_record_manifest,
    write_path_manifest,
)
import test_event_privacy as tep  # noqa: E402

site_mod = tep.site_mod
MF = site_mod.media_file_name
THOMAS, MARGARET, LIVIA = tep.THOMAS, tep.MARGARET, tep.LIVIA
INDEX_JS = ROOT / 'tools' / 'templates' / 'vendor' / 'fha-index.js'
GALLERY_JS = ROOT / 'tools' / 'templates' / 'vendor' / 'fha-gallery.js'
HAS_NODE = shutil.which('node') is not None
MARK = 'PUBLISH: Family Site'
BIG = 2500   # "several thousand" photos of one person, for the scale run
PAGED = 70   # just over one page of sixty, for the paging on every run
SCALE = os.environ.get('FHA_SCALE_TESTS') == '1'

try:
    from PIL import Image
    _PIL = True
except ImportError:   # pragma: no cover - Pillow ships with the tools
    _PIL = False


def _photos(big: int) -> list[tuple]:
    """(path, group, is_primary, role, keywords, people, edtf) for the
    fixture photos, plus `big` more photos of Thomas across 1880-2009, a
    third of them in the Farm album."""
    rows = [
        ('photos/family.jpg', 'g-family', 1, None, [MARK, 'ALBUM: The Farm'], [THOMAS], '1901~'),
        ('photos/family-back.jpg', 'g-family', 0, 'back', [], [], None),
        ('photos/family-crop.jpg', 'g-family', 0, 'crop', [], [], None),
        ('photos/wedding.jpg', 'g-wedding', 1, None, [MARK], [THOMAS, MARGARET], '1871'),
        ('photos/garden.jpg', 'g-garden', 1, None, [MARK, 'ALBUM: The Farm'], [THOMAS, LIVIA], '1990'),
        ('photos/barn.jpg', 'g-barn', 1, None, [MARK, 'ALBUM: the  farm'], [], None),
        ('photos/trip.jpg', 'g-trip', 1, None, [MARK, 'ALBUM: Holidays'], [THOMAS], '1925'),
        ('photos/unmarked.jpg', 'g-unmarked', 1, None, [], [THOMAS], '1930'),
    ]
    if big:
        for i in range(big):
            year = 1880 + i % 130
            kws = [MARK] + (['ALBUM: The Farm'] if i % 3 == 0 else [])
            rows.append((f'photos/big/b{i:05d}.jpg', f'g-big-{i:05d}', 1, None, kws, [THOMAS],
                         str(year) if i % 10 else None))
    return rows


def _build_catalog(root: Path, big: int, sideways: bool = False) -> None:
    """A fresh photo catalog as `fha photoindex` leaves it, written by hand.
    With `sideways`, the family photo is one taken with the phone held
    sideways: 400 by 200 stored pixels with Exif Orientation 6, so upright it
    is 200 wide and 400 tall."""
    (root / 'photos' / 'big').mkdir(parents=True, exist_ok=True)
    (root / '.cache').mkdir(exist_ok=True)
    tiny = io.BytesIO()
    Image.new('RGB', (12, 9), (80, 90, 60)).save(tiny, format='JPEG')
    conn = sqlite3.connect(str(root / '.cache' / 'photos.sqlite'))
    conn.executescript(PHOTOS_DDL)
    stored = io.BytesIO()
    exif = Image.Exif()
    exif[0x0112] = 6
    Image.new('RGB', (400, 200), (80, 90, 60)).save(stored, format='JPEG', exif=exif)
    for path, group, primary, role, kws, people, edtf in _photos(big):
        sideways_one = sideways and path == 'photos/family.jpg'
        (root / path).write_bytes((stored if sideways_one else tiny).getvalue())
        conn.execute('INSERT INTO photos(path, group_id, is_primary, variant_role, caption, edtf) '
                     'VALUES (?,?,?,?,?,?)', (path, group, primary, role, '', edtf))
        if primary:
            conn.execute('INSERT INTO photo_groups(group_id, primary_path, edtf_resolved) '
                         'VALUES (?,?,?)', (group, path, edtf))
        for kw in kws:
            conn.execute('INSERT INTO photo_keywords(path, keyword) VALUES (?,?)', (path, kw))
        for pid in people:
            conn.execute('INSERT INTO photo_people(path, person_ref, via) VALUES (?,?,?)',
                         (path, pid, 'pid-keyword'))
    conn.commit()
    conn.close()
    future = time.time() + 10_000
    os.utime(root / '.cache' / 'photos.sqlite', (future, future))
    manifest = {path_to_alias(p, 'photos', {}, root): p.stat().st_mtime
                for p in (root / 'photos').rglob('*') if p.is_file()}
    manifest.update(photoindex_record_manifest(root))
    write_path_manifest(photoindex_manifest_path(root), manifest)


def _make_archive(root: Path, *, big: int, sideways: bool = False) -> None:
    tep.build_fixture_archive(root)
    (root / 'fha.yaml').write_text(
        'roots:\n  documents: documents\n  photos: photos\n'
        'site:\n  albums: [The Farm, Holidays, Christmases]\n', encoding='utf-8')
    index_mod.build_index(root, load_fha_yaml(root))
    _build_catalog(root, big, sideways)


def _build(root: Path, out: Path, *, linked: bool = False, dry_run: bool = False):
    cfg = load_fha_yaml(root)
    conn = sqlite3.connect(str(root / '.cache' / 'index.sqlite'))
    conn.row_factory = sqlite3.Row
    builder = site_mod._SiteBuilder(conn, root, cfg, out, linked=linked)
    try:
        builder.prepare()
        if dry_run:
            return builder._page_count(), builder
        with redirect_stdout(io.StringIO()):
            pages = builder.run()
        return pages, builder
    finally:
        builder.close()
        conn.close()


def _data(out: Path, gid: str) -> list[dict]:
    text = (out / 'data' / f'gallery-{gid}.js').read_text(encoding='utf-8')
    return json.loads(text[text.index('{'):text.rindex('}') + 1])['items']


class _Galleries(unittest.TestCase):
    big = 0
    linked = False
    sideways = False

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.root = Path(cls._tmp.name)
        _make_archive(cls.root, big=cls.big, sideways=cls.sideways)
        cls.out = cls.root / '.cache' / 'site'
        cls.pages, builder = _build(cls.root, cls.out, linked=cls.linked)
        cls.farm = site_mod._album_gallery_id('The Farm')

    def page(self, rel: str) -> str:
        return (self.out / rel).read_text(encoding='utf-8')

    def everything(self) -> str:
        """Every photo page, gallery, gallery data file and the Photos
        index the build wrote, as one text."""
        files = (sorted((self.out / 'galleries').glob('*.html'))
                 + sorted((self.out / 'photos').glob('*.html'))
                 + sorted((self.out / 'data').glob('gallery-*.js'))
                 + [self.out / 'photos.html'])
        return ''.join(p.read_text(encoding='utf-8') for p in files if p.is_file())


@unittest.skipUnless(_PIL, 'Pillow not installed')
class ShowsOnceTests(unittest.TestCase):
    """"Each photo shows once, with its back and other versions inside" is
    said only where it explains something: there is more than one photo, and
    one of them has a back or another version. One photo on its own, or
    photos with nothing behind them, need no telling."""

    FAMILY = ('photos/family.jpg', 'g-family', 1, None, [MARK, 'ALBUM: The Farm'], [THOMAS], '1901~')
    BACK = ('photos/family-back.jpg', 'g-family', 0, 'back', [], [], None)
    BARN = ('photos/barn.jpg', 'g-barn', 1, None, [MARK, 'ALBUM: The Farm'], [], None)
    WEDDING = ('photos/wedding.jpg', 'g-wedding', 1, None, [MARK, 'ALBUM: Holidays'], [MARGARET], '1871')
    TRIP = ('photos/trip.jpg', 'g-trip', 1, None, [MARK, 'ALBUM: Holidays'], [MARGARET], '1925')
    SAID = 'with its back and other versions inside'

    def site(self, *rows) -> Path:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        with mock.patch.object(sys.modules[__name__], '_photos', lambda big: list(rows)):
            _make_archive(root, big=0)
        _build(root, root / '.cache' / 'site')
        return root / '.cache' / 'site'

    def lede(self, out: Path, rel: str) -> str:
        page = (out / rel).read_text(encoding='utf-8')
        return re.search(r'<p class="index-lede">(.*?)</p>', page, re.S).group(1)

    def album(self, title: str) -> str:
        return f'galleries/{site_mod._album_gallery_id(title)}.html'

    def test_a_gallery_says_it_only_when_it_helps(self):
        out = self.site(self.FAMILY, self.BACK, self.BARN, self.WEDDING, self.TRIP)
        # One photo with its back: nothing to tell apart.
        self.assertEqual(self.lede(out, f'galleries/{THOMAS}.html'),
                         '1 photo (2 files with backs and versions), 1 album.')
        # Two photos, one with a back.
        self.assertEqual(self.lede(out, self.album('The Farm')),
                         '2 photos (3 files with backs and versions). '
                         'Each photo shows once, with its back and other versions inside.')
        # Two photos with nothing behind either.
        self.assertEqual(self.lede(out, self.album('Holidays')), '2 photos.')
        # The Photos page counts them all, so it says it too.
        self.assertIn(self.SAID, self.lede(out, 'photos.html'))

    def test_the_photos_page_is_quiet_when_no_photo_has_a_back(self):
        out = self.site(self.FAMILY, self.BARN)
        self.assertNotIn(self.SAID, self.lede(out, 'photos.html'))

    def test_the_photos_page_of_one_photo_speaks_of_one(self):
        out = self.site(self.FAMILY, self.BACK)
        self.assertEqual(self.lede(out, 'photos.html'),
                         '1 photo, in a gallery for each person, place and event it belongs to '
                         'and in the family’s albums.')


@unittest.skipUnless(_PIL, 'Pillow not installed')
class GalleryTests(_Galleries):

    def test_a_person_with_photos_has_a_gallery_with_one_tile_per_photo(self):
        items = _data(self.out, THOMAS)
        pages = [i['h'] for i in items]
        self.assertEqual(len(pages), len(set(pages)))
        self.assertIn('../photos/' + site_mod.photo_page_name('g-family'), pages)
        self.assertEqual(len(items), 3)   # family, wedding, trip

    def test_a_tile_says_when_the_photo_has_more_files(self):
        family = next(i for i in _data(self.out, THOMAS)
                      if i['h'].endswith(site_mod.photo_page_name('g-family')))
        self.assertEqual(family['n'], '3 versions')
        self.assertEqual(family['y'], '1901')
        self.assertEqual(family['d'], 1900)

    def test_the_gallery_says_what_it_counts(self):
        html = self.page(f'galleries/{THOMAS}.html')
        self.assertIn('3 photos (5 files with backs and versions), 2 albums.', html)
        self.assertIn('Each photo shows once, with its back and other versions inside.', html)

    def test_tiles_are_oldest_first_under_decade_headings(self):
        html = self.page(f'galleries/{THOMAS}.html')
        groups = re.findall(r'class="index-group-name">([^<]+)<', html)
        # One photo a decade, none ten years from another: each stands alone.
        self.assertEqual(groups, ['1870s', '1900s', '1920s'])

    def test_tiles_have_their_pictures_size_so_nothing_jumps(self):
        # Each tile is its picture's own shape: the <img> carries the small
        # picture's real width and height, and its <li> spans the grid rows
        # that shape needs, so the wall is laid out before any picture loads.
        html = self.page(f'galleries/{THOMAS}.html')
        wall = html[html.index('is-wall'):]
        tiles = re.findall(r'<li class="ptile" style="--span: (\d+)" data-span="\1">.*?<img src="([^"]+)" '
                           r'alt="" width="(\d+)" height="(\d+)"', wall, re.S)
        self.assertEqual(len(tiles), 3)
        for span, src, w, h in tiles:
            with Image.open(self.out / 'galleries' / src) as im:
                self.assertEqual((int(w), int(h)), im.size)
            ratio = max(0.5, min(2.0, int(w) / int(h)))
            self.assertEqual(int(span), round(40 / ratio) + 1)

    def test_a_tile_is_one_small_picture(self):
        family = next(i for i in _data(self.out, THOMAS)
                      if i['h'].endswith(site_mod.photo_page_name('g-family')))
        self.assertEqual(family['t'], '../media/thumbs/' + MF('photos/family.jpg'))
        with Image.open(self.out / 'media' / 'thumbs' / MF('photos/family.jpg')) as im:
            self.assertLessEqual(max(im.size), site_mod._THUMB_MAX_PX)

    def test_the_person_page_links_its_gallery(self):
        html = self.page(f'persons/{THOMAS}.html')
        # "All 3 photos" on the heading's line; no "See all" line under the strip.
        self.assertIn(f'<a class="sect-more" href="../galleries/{THOMAS}.html">All 3 photos '
                      '<span aria-hidden="true">&rarr;</span></a>', html)
        self.assertNotIn('See all', html)

    def test_a_listed_album_is_a_gallery_of_its_own(self):
        items = _data(self.out, self.farm)
        pages = sorted(i['h'] for i in items)
        self.assertEqual(pages, sorted('../photos/' + site_mod.photo_page_name(g)
                                       for g in ('g-family', 'g-barn')))
        self.assertRegex(self.page(f'galleries/{self.farm}.html'), r'<h1(?: class="has-symbol")?>(?:<img class="page-symbol[^>]*>)?Album: The Farm</h1>')

    def test_an_album_photo_with_no_other_home_has_a_page(self):
        barn = self.page('photos/' + site_mod.photo_page_name('g-barn'))
        self.assertIn(f'href="../galleries/{self.farm}.html">The Farm</a>', barn)

    def test_an_album_nobody_carries_has_no_gallery(self):
        self.assertFalse((self.out / 'galleries' / (site_mod._album_gallery_id('Christmases')
                                                     + '.html')).exists())

    def test_the_photos_index_lists_every_gallery_with_its_count(self):
        html = self.page('photos.html')
        # A picture card per gallery: its name and, under it, its kind and
        # the count (nothing over the cover's picture).
        card = html[html.index(f'href="galleries/{THOMAS}.html"'):]
        card = card[:card.index('</a>')]
        self.assertIn('<span class="pcard-title">Thomas Hartley</span>', card)
        self.assertRegex(card, '<span class="pcard-sub"><span class="pcard-kind">Person · </span>3\u00a0photos · [^<]*2\u00a0albums</span>')
        self.assertIn(f'href="galleries/{self.farm}.html"', html)
        self.assertIn('<span class="pcard-title">The Farm</span>', html)
        self.assertIn('/photos.html">Photos</a>', self.page('index.html'))

    def test_the_dry_run_counts_the_galleries(self):
        preview, _ = _build(self.root, self.root / '.cache' / 'site-dry', dry_run=True)
        self.assertEqual(preview, self.pages)


@unittest.skipUnless(_PIL, 'Pillow not installed')
class SidewaysGalleryTests(_Galleries):
    """A photo taken with the phone held sideways is upright in its tile."""
    sideways = True

    def test_the_tile_picture_is_upright(self):
        with Image.open(self.out / 'media' / 'thumbs' / MF('photos/family.jpg')) as im:
            self.assertGreater(im.height, im.width, 'the tile is lying on its side')


@unittest.skipUnless(_PIL, 'Pillow not installed')
class GalleryPrivacyTests(_Galleries):
    """A photo showing a living person is in no gallery, tile or count."""

    def test_the_living_persons_photo_is_in_no_gallery(self):
        garden = '../photos/' + site_mod.photo_page_name('g-garden')
        for gid in (THOMAS, self.farm):
            self.assertNotIn(garden, [i['h'] for i in _data(self.out, gid)])
        self.assertFalse(list((self.out / 'media').rglob(MF('photos/garden.jpg'))))

    def test_no_gallery_names_or_counts_the_living_person(self):
        text = self.everything()
        self.assertNotIn('Livia', text)
        self.assertFalse((self.out / 'galleries' / f'{LIVIA}.html').exists())

    def test_the_album_count_leaves_the_withheld_photo_out(self):
        self.assertIn('2 photos', self.page(f'galleries/{self.farm}.html'))

    def test_an_unmarked_photo_is_in_no_gallery(self):
        self.assertNotIn(site_mod.photo_page_name('g-unmarked'), self.everything())


@unittest.skipUnless(_PIL, 'Pillow not installed')
class LinkedPreviewGalleryTests(_Galleries):
    linked = True

    def test_the_preview_gallery_shows_every_photo(self):
        pages = [i['h'] for i in _data(self.out, THOMAS)]
        self.assertIn('../photos/' + site_mod.photo_page_name('g-garden'), pages)
        self.assertIn('../photos/' + site_mod.photo_page_name('g-unmarked'), pages)


@unittest.skipUnless(_PIL, 'Pillow not installed')
class PagedGalleryTests(_Galleries):
    """A gallery longer than one page stays quick to open: the page holds
    sixty, the data file holds them all."""
    big = PAGED

    def test_the_page_holds_sixty_tiles_and_the_data_file_all(self):
        html = self.page(f'galleries/{THOMAS}.html')
        self.assertEqual(html.count('class="ptile"'), site_mod._GALLERY_PAGE_SIZE)
        # The first screen's pictures come with the page; the rest wait
        # until the reader scrolls to them.
        imgs = re.findall(r'<img src="[^"]*thumbs[^>]*>', html[html.index('is-wall'):])
        self.assertEqual(sum('loading="lazy"' not in i for i in imgs), site_mod._GALLERY_EAGER)
        self.assertIn(f'Showing 60 of {self.big + 3:,} photos', html)
        self.assertIn('data-index-more', html)
        self.assertEqual(len(_data(self.out, THOMAS)), self.big + 3)

    def test_the_person_page_strip_stays_short(self):
        html = self.page(f'persons/{THOMAS}.html')
        strip = html[html.index('class="pcards pcards-strip"'):]
        strip = strip[:strip.index('</ul>')]
        # Seven photos, then a last tile that opens the gallery.
        self.assertEqual(strip.count('class="pcard is-strip"'), site_mod._STRIP_MAX - 1)
        self.assertIn(f'+{self.big + 3 - (site_mod._STRIP_MAX - 1):,} more', strip)
        self.assertIn(f'href="../galleries/{THOMAS}.html"><span class="pcard-body">', strip)
        self.assertIn(f'All {self.big + 3:,} photos', html)

    @unittest.skipUnless(HAS_NODE, 'node is not installed')
    def test_the_browser_filters_sorts_and_pages_the_whole_list(self):
        items = _data(self.out, THOMAS)
        script = (
            'const idx = require(process.argv[1]); const gal = require(process.argv[2]);'
            'const fs = require("fs");'
            'const items = gal.numbered(JSON.parse(fs.readFileSync(process.argv[3], "utf8")));'
            'const cfg = gal.galleryConfig();'
            'const n = s => idx.select(items, s, cfg);'
            'const t0 = Date.now();'
            'const out = {all: n({}).length, d1900: n({decade: "1900"}).length,'
            ' undated: n({decade: "undated"}).length, farm: n({album: "The Farm"}).length,'
            ' newest: n({sort: "new"})[0].y, oldest: n({})[0].y, lastOld: n({}).slice(-1)[0].y || "",'
            ' byAlbum: n({sort: "album"})[0].a[0],'
            ' counts: idx.groupCounts(n({}), cfg.group("old"))["1900s"]};'
            'out.ms = Date.now() - t0; console.log(JSON.stringify(out));')
        data = self.root / 'items.json'
        data.write_text(json.dumps(items), encoding='utf-8')
        r = subprocess.run(['node', '-e', script, str(INDEX_JS), str(GALLERY_JS), str(data)],
                           capture_output=True, text=True, check=True)
        got = json.loads(r.stdout)
        expect_1900 = sum(1 for i in items if i.get('d') == 1900)
        self.assertEqual(got['all'], self.big + 3)
        self.assertEqual(got['d1900'], expect_1900)
        self.assertEqual(got['counts'], expect_1900)
        self.assertEqual(got['undated'], sum(1 for i in items if 'd' not in i))
        self.assertEqual(got['farm'], sum(1 for i in items if 'The Farm' in i.get('a', [])))
        self.assertEqual(got['newest'], max(i['y'] for i in items if 'y' in i))
        self.assertEqual(got['oldest'], min(i['y'] for i in items if 'y' in i))
        self.assertEqual(got['lastOld'], '')   # undated last
        self.assertEqual(got['byAlbum'], 'Holidays')
        self.assertLess(got['ms'], 2000)


@unittest.skipUnless(SCALE, 'scale test, run only on request: set FHA_SCALE_TESTS=1 and run '
                     'tests/test_site_galleries.py::ThousandsOfPhotosTests')
class ThousandsOfPhotosTests(PagedGalleryTests):
    """The same checks on a gallery of several thousand photos, the size a
    real family's scanned albums reach. Building it takes a minute or more,
    so it runs only when asked for."""
    big = BIG


class AlbumLintTests(unittest.TestCase):
    """A photo whose only home is a listed album has a place on the site."""

    def test_no_w194_for_a_listed_album_photo(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _make_archive(root, big=0)
            findings, _reg = lint._run_lint_core(root, load_fha_yaml(root))
            w194 = [f.message for f in findings if f.code == 'W194']
            self.assertFalse([m for m in w194 if 'barn.jpg' in m], w194)
            w195 = [f.message for f in findings if f.code == 'W195']
            self.assertEqual(len(w195), 1, w195)
            self.assertIn('Christmases', w195[0])
            self.assertIn('no gallery for it', w195[0])


if __name__ == '__main__':
    unittest.main()
