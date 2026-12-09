"""The gallery wall and the Photos page (TOOLING §12, "Galleries").

What a relative gets: every photo in a gallery in its own shape, none cut
to a square, in even columns with no gaps; a photo opens in the pop-up and
its Previous and Next, there and on the photo page, run through the photos
in the order the gallery shows them after his choices; with script off a
photo is still a plain link to its page. The Photos page shows each
gallery as a picture card with a cover chosen by one rule, and a way
straight into all the photos.

What must never show: anybody or anything in the data a gallery page
carries for its filters and pop-up that the page itself does not show.

Built on the fixture archive of tests/test_site_galleries.py. Invented
names only.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import test_site_galleries as tg  # noqa: E402

site_mod = tg.site_mod
THOMAS, MARGARET, LIVIA = tg.THOMAS, tg.MARGARET, tg.LIVIA
VENDOR = ROOT / 'tools' / 'templates' / 'vendor'


def _node(body: str):
    """Run `body` in node with g (fha-gallery.js), idx (fha-index.js) and
    ph (fha-photo.js) loaded; it returns a value, printed back as JSON."""
    script = ('const g = require(process.argv[1]); const idx = require(process.argv[2]);'
              'const ph = require(process.argv[3]);'
              'console.log(JSON.stringify((() => {' + body + '})()));')
    r = subprocess.run(['node', '-e', script, str(VENDOR / 'fha-gallery.js'),
                        str(VENDOR / 'fha-index.js'), str(VENDOR / 'fha-photo.js')],
                       capture_output=True, text=True, check=True)
    return json.loads(r.stdout)


class TileShapeTests(unittest.TestCase):
    """A tile is its photo's own shape, clamped at 1:2 and 2:1."""

    def test_a_tile_spans_the_rows_its_shape_needs(self):
        # 40 grid rows to a column's width, plus one for the gap below.
        self.assertEqual(site_mod._tile_shape((800, 800))['span'], 41)
        self.assertEqual(site_mod._tile_shape((600, 900))['span'], 61)
        self.assertEqual(site_mod._tile_shape((1600, 900))['span'], 23)
        self.assertFalse(site_mod._tile_shape((600, 900))['cropped'])

    def test_a_tile_of_unknown_size_is_drawn_four_by_three(self):
        self.assertEqual(site_mod._tile_shape(None)['span'], 31)

    def test_only_a_shape_past_the_limits_is_cropped(self):
        pano = site_mod._tile_shape((3200, 700))
        self.assertEqual((pano['span'], pano['ratio'], pano['cropped']), (21, 2.0, True))
        booth = site_mod._tile_shape((300, 1200))
        self.assertEqual((booth['span'], booth['ratio'], booth['cropped']), (81, 0.5, True))

    def test_a_cropped_tile_keeps_its_marked_faces_in_view(self):
        # A panorama with the faces at its left end slides left; a photo
        # booth strip with them near the top slides up; no faces, no slide.
        self.assertEqual(site_mod._tile_shape((3200, 700), (0.1, 0.5))['focus'], '0% 50%')
        self.assertEqual(site_mod._tile_shape((300, 1200), (0.5, 0.3))['focus'], '50% 10%')
        self.assertEqual(site_mod._tile_shape((3200, 700))['focus'], '')
        self.assertEqual(site_mod._tile_shape((800, 800), (0.1, 0.1))['focus'], '')

    def test_a_photos_year_reads_a_decade_too(self):
        self.assertEqual(site_mod._photo_year('1901~'), '1901')
        self.assertEqual(site_mod._photo_year('[1880..1889]'), '1880')
        self.assertEqual(site_mod._photo_year('188X'), '1880')
        self.assertEqual(site_mod._photo_year(''), '')


@unittest.skipUnless(tg.HAS_NODE, 'node is not installed')
class WallScriptTests(unittest.TestCase):
    """The browser's layout of the wall, and the order it hands on."""

    def test_the_wall_is_laid_out_in_reading_order(self):
        # Each tile takes the next column free at its height, so reading
        # and tab order run left to right.
        got = _node('return g.wallPlaces([30, 60, 30, 30, 30], 3);')
        self.assertEqual(got['places'], [{'col': 0, 'row': 0}, {'col': 1, 'row': 0}, {'col': 2, 'row': 0},
                                         {'col': 0, 'row': 30}, {'col': 2, 'row': 30}])
        self.assertEqual(got['foot'], [60, 60, 60])

    def test_column_ends_meet_within_the_crop_limit(self):
        # Column ends 61, 41, 51: the longest gives up a sixth of its tile
        # and the shortest grows by a fifth, so all three end at 51.
        got = _node('return g.wallEven([61, 41, 51], 3, 0.2);')
        self.assertEqual(got, [-10, 10, 0])
        # Ends 81 and 31 are too far apart for any level: nothing moves.
        self.assertEqual(_node('return g.wallEven([81, 31], 2, 0.2);'), [0, 0])
        self.assertEqual(_node('return g.wallEven([61], 3, 0.2);'), [0])

    def test_small_decades_share_one_heading(self):
        got = _node('return g.joinGroups([{label: "1860s", count: 4}, {label: "1870s", count: 3},'
                    ' {label: "1880s", count: 9}, {label: "1890s", count: 2},'
                    ' {label: "No date yet", count: 5}], 3);')
        self.assertEqual([(r['label'], r['count']) for r in got],
                         [('1860s to 1890s', 18), ('No date yet', 5)])
        alone = _node('return g.joinGroups([{label: "1860s", count: 40}], 3);')
        self.assertEqual(alone[0]['label'], '1860s')

    def test_the_photo_page_follows_the_galleries_order_after_filters(self):
        # The wall is filtered to the Farm album, newest first; the pop-up
        # hands those choices on (never the look of the wall) and the photo
        # page works out its Previous and Next from them.
        got = _node(
            'const rows = g.numbered(['
            ' {h: "../photos/a.html", y: 1901, d: 1900, a: ["Farm"]},'
            ' {h: "../photos/b.html", y: 1925, d: 1920, a: ["Trip"]},'
            ' {h: "../photos/c.html", y: 1871, d: 1870, a: ["Farm"]},'
            ' {h: "../photos/d.html", y: 1950, d: 1950, a: ["Farm"]}]);'
            'const cfg = g.galleryConfig();'
            'const state = {album: "Farm", sort: "new", tile: "l", view: "grid"};'
            'const by = g.orderKey(state, idx.hashOf);'
            'const hash = "#in=t&by=" + encodeURIComponent(by);'
            'const back = idx.parseHash(ph.orderOf(hash));'
            'return [by, g.trailOf(rows, back, cfg, idx.select, "a.html")];')
        by, trail = got
        self.assertNotIn('tile', by)
        self.assertNotIn('view', by)
        self.assertEqual(trail, {'at': 2, 'count': 3, 'prev': '../photos/d.html',
                                 'next': '../photos/c.html'})

    def test_the_wall_opens_the_pop_up_with_its_choices(self):
        js = (VENDOR / 'fha-gallery.js').read_text(encoding='utf-8')
        call = js[js.index('FhaPopup.open('):]
        self.assertIn('by: orderKey(', call[:call.index('});')])


@unittest.skipUnless(tg._PIL, 'Pillow not installed')
class GalleryWallBuildTests(tg._Galleries):

    def tiles(self, gid: str) -> list[str]:
        html = self.page(f'galleries/{gid}.html')
        return re.findall(r'<li class="ptile".*?</li>', html, re.S)

    def test_with_script_off_every_tile_is_a_link_to_its_photo_page(self):
        tiles = self.tiles(THOMAS)
        self.assertEqual(len(tiles), 3)
        for t in tiles:
            self.assertRegex(t, r'<a class="pcard[^"]*" href="\.\./photos/[^"#]+\.html"')
            # One stop for a keyboard: one link, its words said once.
            self.assertEqual(t.count('<a '), 1)
            self.assertIn('aria-label="', t)
            self.assertIn('<span class="pcard-body" aria-hidden="true">', t)

    def test_a_tile_with_a_back_and_versions_says_so(self):
        family = next(t for t in self.tiles(THOMAS) if site_mod.photo_page_name('g-family') in t)
        self.assertTrue(re.search(r'aria-label="([^"]+)"', family).group(1).endswith('3 versions, with the back'))

    def test_all_photos_is_a_gallery_of_every_shown_photo(self):
        items = tg._data(self.out, site_mod._ALL_PHOTOS_GALLERY)
        pages = sorted(i['h'] for i in items)
        self.assertEqual(pages, sorted('../photos/' + site_mod.photo_page_name(g)
                                       for g in ('g-family', 'g-wedding', 'g-trip', 'g-barn')))
        self.assertIn('<h1', self.page('galleries/all.html'))

    def test_the_galleries_data_names_only_what_its_tiles_show(self):
        # Every person and place the filters offer is on a tile the page
        # shows; the data file holds only the fields the wall and pop-up
        # draw; the living person is in neither.
        fields = {'h', 't', 'w', 'c', 'y', 'd', 'dt', 'a', 'n', 'v', 'p', 'pl', 'l', 'bk', 'rc',
                  'ls', 'wh', 's', 'f', 'ct', 'e'}
        for gid in (THOMAS, self.farm, site_mod._ALL_PHOTOS_GALLERY):
            items = tg._data(self.out, gid)
            for item in items:
                self.assertLessEqual(set(item), fields, f'{gid}: {sorted(set(item) - fields)}')
            shown = {h for i in items for _n, h in i.get('p', [])}
            html = self.page(f'galleries/{gid}.html')
            m = re.search(r'data-picker-options="person">(.*?)</script>', html, re.S)
            offered = json.loads(m.group(1)) if m else []
            for o in offered:
                self.assertTrue(any(o['value'] in h for h in shown), o)
            text = html + json.dumps(items)
            self.assertNotIn(LIVIA, text)
            self.assertNotIn('Livia', text)

    def test_the_photos_page_cards_and_their_covers(self):
        html = self.page('photos.html')
        self.assertIn('href="galleries/all.html"', html)
        card = re.search(rf'<li data-f-kind="person"[^>]*>\s*<a class="pcard" href="galleries/{THOMAS}\.html".*?</a>',
                         html, re.S).group(0)
        # Thomas has no portrait: his cover is his gallery's first photos,
        # oldest first, as one mosaic.
        self.assertIn('class="pcard-pic is-mosaic n-3"', card)
        srcs = re.findall(r'<img src="([^"]+)"', card)
        firsts = [i['t'].replace('../', '') for i in tg._data(self.out, THOMAS)[:3]]
        self.assertEqual(srcs, firsts)
        self.assertIn('<span class="pcard-badge-words">Person</span>', card)
        # A Latest photos strip opens each photo through All photos.
        self.assertIn(f'#in={site_mod._ALL_PHOTOS_GALLERY}"', html)

    def test_a_portrait_is_a_persons_cover(self):
        with unittest.mock.patch.object(site_mod._SiteBuilder, '_profile_photo_href',
                                        lambda self, pid, page_dir: 'portrait.jpg'):
            b = site_mod._SiteBuilder.__new__(site_mod._SiteBuilder)
            b._galleries = lambda: {THOMAS: {'kind': 'person', 'keys': []}}
            self.assertEqual(site_mod._SiteBuilder._gallery_cover(b, THOMAS, self.out),
                             [{'src': 'portrait.jpg', 'focus': ''}])


if __name__ == '__main__':
    unittest.main()


@unittest.skipUnless(tg._PIL, 'Pillow not installed')
class PlaceStripPopupTests(tg._Galleries):
    """A place page's photos open in the pop-up, one after another."""

    @classmethod
    def setUpClass(cls) -> None:
        plain = tg._photos

        def tied(big):
            return [(p, g, pr, r, kws + (['RELATED: ' + tg.tep.FAIRVIEW] if g == 'g-wedding' else []), ppl, e)
                    for p, g, pr, r, kws, ppl, e in plain(big)]
        fixture = tg.tep.build_fixture_archive

        def with_place(root):
            fixture(root)
            (root / 'places' / 'places.yaml').write_text(
                f'- id: {tg.tep.FAIRVIEW}\n  name: Fairview\n', encoding='utf-8')
        with unittest.mock.patch.object(tg, '_photos', tied), \
                unittest.mock.patch.object(tg.tep, 'build_fixture_archive', with_place):
            super().setUpClass()

    def test_the_place_strip_opens_in_the_pop_up(self):
        html = self.page(f'places/{tg.tep.FAIRVIEW}.html')
        strip = html[html.index('class="photo-strip"'):]
        strip = strip[:strip.index('</div>')]
        self.assertIn(f'data-popup-gallery="{tg.tep.FAIRVIEW}"', strip)
        self.assertIn("data-popup='", strip)
        self.assertIn('vendor/fha-popup.js', html)
