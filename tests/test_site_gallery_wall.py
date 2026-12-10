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
import tempfile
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

    def test_a_panorama_shows_people_not_the_space_between_them(self):
        # Two people at either end of a panorama do not both fit in its 2:1
        # tile: it shows the first of them, not the empty middle.
        ends = [(0.05, 0.5, 0.06, 0.2), (0.95, 0.5, 0.06, 0.2)]
        self.assertEqual(site_mod._tile_shape((3200, 700), ends)['focus'], '0% 50%')
        # A pair close together on the right beats one alone on the left.
        pair = [(0.1, 0.5, 0.06, 0.2), (0.7, 0.5, 0.06, 0.2), (0.8, 0.5, 0.06, 0.2)]
        self.assertEqual(site_mod._tile_shape((3200, 700), pair)['focus'], '94% 50%')
        # A 3:1 panorama of three people where only two fit: the pair is
        # shown with the third left wholly out, not cut through at the edge
        # (centring the pair would show a sliver of the third face).
        three = [(0.15, 0.5, 0.1, 0.2), (0.65, 0.5, 0.1, 0.2), (0.77, 0.5, 0.1, 0.2)]
        at = site_mod._tile_shape((3000, 1000), three)['focus']
        left = int(at.split('%')[0]) / 100 * (1 - 2 / 3)
        self.assertLessEqual(left, 0.1)                 # the first face whole
        self.assertGreaterEqual(left + 2 / 3, 0.7)      # the second whole
        self.assertLessEqual(left + 2 / 3, 0.72 + 0.005)  # the third not cut
        # Faces that all fit are centred together.
        both = [(0.4, 0.5, 0.06, 0.2), (0.6, 0.5, 0.06, 0.2)]
        self.assertEqual(site_mod._tile_shape((3200, 700), both)['focus'], '50% 50%')

    def test_one_rule_says_when_a_small_copy_is_too_short(self):
        # The wall and the strips ask the same question of a picture's small
        # copy (at most 320 on its long side, never enlarged).
        self.assertTrue(site_mod._small_copy_too_short((3200, 700), 144))   # 320 by 70
        self.assertFalse(site_mod._small_copy_too_short((800, 600), 144))   # 320 by 240
        self.assertTrue(site_mod._small_copy_too_short((320, 80), 160))
        self.assertFalse(site_mod._small_copy_too_short(None, 144))

    def test_a_small_decade_shares_its_heading_with_one_neighbour(self):
        # Decided by the build, never more than two decades to a heading.
        heads = site_mod._decade_headings({1860: 2, 1870: 2, 1880: 2, 1890: 30})
        self.assertEqual(heads, {1860: '1860s and 1870s', 1870: '1860s and 1870s',
                                 1880: '1880s and 1890s', 1890: '1880s and 1890s'})
        self.assertEqual(site_mod._decade_headings({1900: 40, 1910: 7}), {1900: '1900s', 1910: '1910s'})
        self.assertEqual(site_mod._decade_headings({1900: 1}), {1900: '1900s'})

    def test_only_neighbouring_decades_share_a_heading(self):
        self.assertEqual(site_mod._decade_headings({1880: 2, 1930: 2}), {1880: '1880s', 1930: '1930s'})

    def test_a_photos_year_reads_a_decade_too(self):
        self.assertEqual(site_mod._photo_year('1901~'), '1901')
        self.assertEqual(site_mod._photo_year('[1880..1889]'), '1880')
        self.assertEqual(site_mod._photo_year('188X'), '1880')
        self.assertEqual(site_mod._photo_year(''), '')


@unittest.skipUnless(tg.HAS_NODE, 'node is not installed')
class WallScriptTests(unittest.TestCase):
    """The browser's layout of the wall, and the order it hands on."""

    def test_the_script_works_headings_out_over_the_photos_left(self):
        # The page's headings and the script's follow one rule; choosing a
        # decade shows it under its own name.
        got = _node('const cfg = g.galleryConfig();'
                    'const list = [{d: 1860}, {d: 1870}];'
                    'const all = cfg.group("old", {}, list), one = cfg.group("old", {decade: "1870"}, list);'
                    'return [all({d: 1870}), one({d: 1870}), all({})];')
        self.assertEqual(got, ['1860s and 1870s', '1870s', 'No date yet'])

    def test_paper_shows_the_tiles_drawn_not_every_photo(self):
        # The lists print every row; a wall of pictures not yet fetched
        # would print as empty boxes, so the gallery opts out.
        self.assertIs(_node('return g.galleryConfig().printAll;'), False)

    def test_no_script_moves_a_tile_once_it_is_drawn(self):
        # The owner's rule: no cropping to even the columns, so nothing in
        # the gallery script sets a tile's span except in drawing a new one.
        js = (VENDOR / 'fha-gallery.js').read_text(encoding='utf-8')
        self.assertEqual(js.count("setProperty('--span'"), 1)
        self.assertNotIn('wallEven', js)
        self.assertNotIn('joinGroups', js)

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


# A list in a fake page: three rows drawn, then "Show more" pressed.
_GROW = r"""
function node(tag) {
  return {tag, children: [], attrs: {}, handlers: {}, hidden: false, className: '', textContent: '',
    parentNode: null, style: {setProperty() {}},
    setAttribute(k, v) { this.attrs[k] = String(v); }, getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; },
    hasAttribute(k) { return k in this.attrs; }, removeAttribute(k) { delete this.attrs[k]; },
    appendChild(c) { this.children.push(c); c.parentNode = this; return c; },
    removeChild(c) { this.children.splice(this.children.indexOf(c), 1); c.parentNode = null; },
    get firstChild() { return this.children[0] || null; },
    insertBefore(c) { this.children.push(c); c.parentNode = this; },
    addEventListener(t, fn) { (this.handlers[t] = this.handlers[t] || []).push(fn); },
    querySelector() { return null; }, querySelectorAll() { return []; },
    classList: {toggle() {}, add() {}, remove() {}, contains() { return false; }},
    fire(t) { (this.handlers[t] || []).forEach(fn => fn({preventDefault() {}})); }};
}
global.window = {location: {hash: '', pathname: '/g.html', search: ''}, addEventListener() {},
  history: {replaceState(_s, _t, url) { window.location.hash = url.indexOf('#') >= 0 ? url.slice(url.indexOf('#')) : ''; },
            pushState() {}}, dispatchEvent() {}};
global.document = {createElement: node, addEventListener() {}, querySelectorAll: () => [], activeElement: null};
global.Event = function () {};
require(require("path").resolve(process.argv[2]));
const list = node('ul'), more = node('button');
more.setAttribute('data-step', '3');
const root = node('article'); root.setAttribute('data-page-size', '3');
root.querySelector = sel => sel === '[data-index-list]' ? list : sel === '[data-index-more]' ? more : null;
const bar = node('div'); bar.setAttribute('inert', '');
root.querySelectorAll = sel => sel === '[data-index-tools]' ? [bar] : [];
const rows = []; for (let i = 0; i < 8; i++) rows.push({i});
window.FhaIndex.lister(root, rows, {render: r => { const li = node('li'); li.row = r.i; return li; },
  filters: {}, sorts: {}, noun: ['photo', 'photos']});
const before = list.children.slice();
more.fire('click');
const after = list.children;
process.stdout.write(JSON.stringify({before: before.length, after: after.length,
  kept: before.every((li, n) => after[n] === li), bound: !bar.hasAttribute('inert') && !bar.hidden}));
"""


@unittest.skipUnless(tg.HAS_NODE, 'node is not installed')
class GrowTests(unittest.TestCase):
    """Loading more photos as the reader scrolls keeps their place."""

    def test_show_more_adds_rows_and_keeps_the_ones_drawn(self):
        # The rows already on the page are the same elements after "Show
        # more", so the tile a keyboard reader is on keeps focus and
        # nothing on the screen moves; only the next rows are added.
        r = subprocess.run(['node', '-e', _GROW, 'x', str(VENDOR / 'fha-index.js')],
                           capture_output=True, text=True, check=True)
        got = json.loads(r.stdout)
        self.assertEqual((got['before'], got['after'], got['kept']), (3, 6, True))

    def test_the_filter_bar_works_once_the_script_binds_it(self):
        # The gallery's bar is drawn from the first paint with its controls
        # inert (so the wall never drops when the script arrives); binding
        # the list makes them work.
        r = subprocess.run(['node', '-e', _GROW, 'x', str(VENDOR / 'fha-index.js')],
                           capture_output=True, text=True, check=True)
        self.assertTrue(json.loads(r.stdout)['bound'])


@unittest.skipUnless(tg._PIL, 'Pillow not installed')
class TileSizeEveryMachineTests(unittest.TestCase):
    """A tile's width and height are its small copy's on every machine.
    They are worked out from the original (`_small_copy_size`), so a build
    whose picture workers have not written the small copy yet (CI, with no
    saved pictures) writes the same numbers as one that finds it at once."""

    @classmethod
    def setUpClass(cls) -> None:
        from PIL import Image
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        root = Path(tmp.name)
        tg._make_archive(root, big=0)
        # Two photos larger than the small copy: one upright 900 by 1350,
        # one stored 1600 by 700 and turned by its Exif Orientation.
        Image.new('RGB', (900, 1350), (90, 80, 70)).save(root / 'photos' / 'trip.jpg', format='JPEG')
        exif = Image.Exif()
        exif[0x0112] = 6
        Image.new('RGB', (1600, 700), (60, 70, 80)).save(root / 'photos' / 'wedding.jpg', format='JPEG', exif=exif)
        manifest = {tg.path_to_alias(p, 'photos', {}, root): p.stat().st_mtime
                    for p in (root / 'photos').rglob('*') if p.is_file()}
        manifest.update(tg.photoindex_record_manifest(root))
        tg.write_path_manifest(tg.photoindex_manifest_path(root), manifest)
        cls.made = root / '.cache' / 'made'
        tg._build(root, cls.made)
        # The same build with the small copies never landing, as when a
        # picture worker is still making them while the page is written.
        cls.waiting = root / '.cache' / 'waiting'
        with unittest.mock.patch.object(site_mod, '_make_derivative', lambda *a, **k: True):
            tg._build(root, cls.waiting)

    def test_a_tile_has_the_same_size_whether_or_not_its_copy_was_made(self):
        made, waiting = tg._data(self.made, THOMAS), tg._data(self.waiting, THOMAS)
        self.assertEqual([(i['t'], i['wh'], i['s']) for i in made],
                         [(i['t'], i['wh'], i['s']) for i in waiting])
        page = 'galleries/' + THOMAS + '.html'
        sizes = re.compile(r'<img src="[^"]+" alt="" width="\d+" height="\d+"')
        self.assertEqual(sizes.findall((self.made / page).read_text(encoding='utf-8')),
                         sizes.findall((self.waiting / page).read_text(encoding='utf-8')))

    def test_a_tiles_size_is_the_size_of_the_file_it_shows(self):
        from PIL import Image
        items = tg._data(self.made, THOMAS)
        self.assertTrue(any(max(i['wh']) == site_mod._THUMB_MAX_PX for i in items))
        for i in items:
            with Image.open(self.made / 'galleries' / i['t']) as im:
                self.assertEqual(list(im.size), i['wh'], i['t'])

    def test_the_rule_is_pillows_own(self):
        from PIL import Image
        for size in [(900, 1350), (1600, 700), (3200, 700), (321, 320), (1000, 333), (333, 1000),
                     (641, 961), (1279, 853), (100, 80), (320, 320), (4000, 2999)]:
            im = Image.new('L', size)
            im.thumbnail((site_mod._THUMB_MAX_PX, site_mod._THUMB_MAX_PX))
            self.assertEqual(site_mod._thumb_box(size, site_mod._THUMB_MAX_PX), im.size, size)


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

    def test_the_filter_bar_holds_its_place_before_the_script_arrives(self):
        # On a slow line the wall must not drop when the script binds the
        # bar: the bar is in the page from the first paint (inert, not
        # hidden), and with script off it is not drawn at all.
        html = self.page(f'galleries/{THOMAS}.html')
        bar = re.search(r'<div class="fbar"[^>]*>', html).group(0)
        self.assertNotIn(' hidden', bar)
        self.assertIn(' inert', bar)
        head = html[:html.index('</head>')]
        self.assertRegex(head, r'<noscript><style>\.fbar\[data-reserve\] \{ display: none; \}[^<]*</style></noscript>')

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
        # Its kind leads the line under the cover; nothing sits over the picture.
        self.assertRegex(card, r'<span class="pcard-sub"><span class="pcard-kind">Person · </span>')
        self.assertNotIn('pcard-badge', card)
        # The "From the latest years" strip opens each photo through All photos.
        self.assertIn(f'#in={site_mod._ALL_PHOTOS_GALLERY}"', html)

    def test_a_portrait_is_a_persons_cover(self):
        with unittest.mock.patch.object(site_mod._SiteBuilder, '_profile_photo_href',
                                        lambda self, pid, page_dir: 'portrait.jpg'):
            b = site_mod._SiteBuilder.__new__(site_mod._SiteBuilder)
            b._galleries = lambda: {THOMAS: {'kind': 'person', 'keys': []}}
            self.assertEqual(site_mod._SiteBuilder._gallery_cover(b, THOMAS, self.out),
                             [{'src': 'portrait.jpg', 'focus': ''}])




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
        strip = html[html.index('class="pcards pcards-strip'):]
        strip = strip[:strip.index('</ul>')]
        self.assertIn(f'data-popup-gallery="{tg.tep.FAIRVIEW}"', strip)
        self.assertIn('data-popup="', strip)
        self.assertIn('vendor/fha-popup.js', html)


if __name__ == '__main__':
    unittest.main()
