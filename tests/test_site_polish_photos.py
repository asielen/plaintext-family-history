"""Polish on the Photos page and the galleries (site audit C, 9 December 2026).

What a relative gets: every picture and pop-up on the Photos page opens a
real picture, and a gallery's pop-up names the album or filter it is
showing. Checked on the example site's committed build, so these run
without exiftool.
"""
from __future__ import annotations

import html
import json
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import test_site_galleries as tg  # noqa: E402
from _cdp import Cdp  # noqa: E402

VENDOR = ROOT / 'tools' / 'templates' / 'vendor'
CHROME = next((c for c in (shutil.which('chrome'), shutil.which('google-chrome'), shutil.which('chromium'),
                           r'C:\Program Files\Google\Chrome\Application\chrome.exe')
               if c and Path(c).is_file()), None)
SITE = ROOT / 'example-archive' / 'generated' / 'site'
TEMPLATES = ROOT / 'tools' / 'templates'


def _media_paths(page: Path) -> list[str]:
    """Every picture or media path a page names: <img src>, links into
    media/, and the web picture and versions in each data-popup."""
    text = page.read_text(encoding='utf-8')
    found = re.findall(r'<img[^>]*?\ssrc="([^"]+)"', text)
    found += re.findall(r'href="([^"#]*media/[^"]+)"', text)
    for raw in re.findall(r"data-popup='([^']*)'", text):
        item = json.loads(html.unescape(raw))
        found.append(item.get('w', ''))
        found += [v[1] for v in item.get('v', [])]
    return [p for p in found if p and not p.startswith(('data:', 'http', '//'))]


def _gallery_data_paths(js: Path) -> list[str]:
    text = js.read_text(encoding='utf-8')
    body = text[text.index('{'):text.rindex('}') + 1]
    data = json.loads(body)
    out = []
    for it in data.get('items', []):
        out += [it.get('t', ''), it.get('w', '')]
        out += [v[1] for v in it.get('v', [])]
    return [p for p in out if p]


class MediaPathsResolveTests(unittest.TestCase):
    def _check(self, page: Path) -> None:
        paths = _media_paths(page)
        self.assertTrue(paths, f'{page.name} names no pictures')
        missing = [p for p in paths if not (page.parent / p.split('?')[0]).resolve().is_file()]
        self.assertEqual(missing, [], f'{page.relative_to(SITE)} points at pictures that are not in the site')

    def test_photos_page_pictures_and_popups_exist(self):
        self._check(SITE / 'photos.html')

    def test_a_gallery_page_pictures_and_popups_exist(self):
        self._check(SITE / 'galleries' / 'all.html')

    def test_a_person_gallery_and_its_data_exist(self):
        pages = [p for p in (SITE / 'galleries').glob('p-*.html')]
        self.assertTrue(pages)
        for page in pages:
            self._check(page)

    def test_every_page_with_a_pop_up_opens_real_pictures(self):
        """The sweep: any page at any depth that carries a pop-up."""
        for page in SITE.rglob('*.html'):
            if "data-popup='" not in page.read_text(encoding='utf-8'):
                continue
            for p in _media_paths(page):
                self.assertTrue((page.parent / p).resolve().is_file(), f'{page.relative_to(SITE)}: {p}')

    def test_gallery_data_files_point_at_real_pictures(self):
        for js in (SITE / 'data').glob('gallery-*.js'):
            try:
                paths = _gallery_data_paths(js)
            except (ValueError, KeyError):
                continue
            for p in paths:
                self.assertTrue((SITE / 'galleries' / p).resolve().is_file(), f'{js.name}: {p}')


class RebaseTests(unittest.TestCase):
    def test_a_photos_link_is_rewritten_for_the_page_it_lands_on(self):
        import test_site_galleries as tg
        rebase, out = tg.site_mod._rebase_href, Path('/s')
        self.assertEqual(rebase('../media/people/a.jpg', out / 'photos', out), 'media/people/a.jpg')
        self.assertEqual(rebase('../media/people/a.jpg', out / 'photos', out / 'galleries'), '../media/people/a.jpg')
        self.assertEqual(rebase('file:///x/a.jpg', out / 'photos', out), 'file:///x/a.jpg')


def _node(body: str):
    script = ('const g = require(process.argv[1]);'
              'console.log(JSON.stringify((() => {' + body + '})()));')
    r = subprocess.run(['node', '-e', script, str(VENDOR / 'fha-gallery.js')],
                       capture_output=True, text=True, check=True)
    return json.loads(r.stdout)


@unittest.skipUnless(tg.HAS_NODE, 'node is not installed')
class PopupNameAndHeadingTests(unittest.TestCase):
    ROWS = ('[{d: 1880, p: [["Thomas Hartley", "../persons/p-aaaaaaaaaa.html"]],'
            ' pl: [["Brno", "../places/l-bbbbbbbbbb.html"]]}]')

    def test_the_pop_up_names_the_album_or_filter_it_is_showing(self):
        got = _node(f'const rows = {self.ROWS}; const t = (s) => g.popupTitle(s, rows, "All photos");'
                    'return [t({}), t({album: "Brno Years"}), t({person: "p-aaaaaaaaaa"}),'
                    ' t({place: "l-bbbbbbbbbb"}), t({decade: "1880"}), t({album: "Farm", decade: "1880"}),'
                    ' t({place: "none"}), t({has: "back"}), t({sort: "new"})];')
        self.assertEqual(got, ['All photos', 'Brno Years', 'Thomas Hartley', 'Brno', '1880s',
                               'Farm, 1880s', 'Not on the map', 'With a back', 'All photos'])

    def test_a_join_never_spans_decades_far_apart(self):
        got = _node('return g.decadeHeadings({1880: 2, 1930: 2, 1940: 30});')
        self.assertEqual(got, {'1880': '1880s', '1930': '1930s and 1940s', '1940': '1930s and 1940s'})

    def test_headings_follow_the_photos_the_choices_leave(self):
        # 1880s and 1890s are two small decades and share a heading; with only
        # the 1890s left the heading names the 1890s alone, not a decade
        # that is no longer there.
        got = _node('const cfg = g.galleryConfig();'
                    'const all = [{d: 1880}, {d: 1880}, {d: 1890}];'
                    'const left = [{d: 1890}];'
                    'return [cfg.group("old", {}, all)({d: 1890}), cfg.group("old", {album: "x"}, left)({d: 1890})];')
        self.assertEqual(got, ['1880s and 1890s', '1890s'])


@unittest.skipUnless(tg._PIL, 'Pillow not installed')
class WallTellsWhereItStopsTests(tg._Galleries):
    big = 130

    def test_a_long_gallery_says_it_shows_only_its_first_photos(self):
        page = self.page(f'galleries/{tg.THOMAS}.html')
        self.assertRegex(page, r'data-gallery-cut>Only the first 60 of 13\d photos are shown here')
        self.assertIn('p.gallery-cut[data-gallery-cut] { display: block; }', page)   # with script off

    def test_a_short_gallery_says_nothing(self):
        self.assertNotIn('<p class="gallery-cut"', self.page(f'galleries/{tg.site_mod._album_gallery_id("Holidays")}.html'))


@unittest.skipUnless(tg._PIL and CHROME, 'Pillow or Chrome is not installed')
class PhonePaperAndOwnerCardTests(tg._Galleries):
    big = 130

    def _open(self, rel, *, phone=False, paper=False, width=1050):
        cdp = Cdp(CHROME, width=width, shared=True)   # a fresh tab of the run's one Chrome
        self.addCleanup(cdp.close)
        if phone:
            cdp.phone()
        if paper:
            cdp.paper()
        cdp.open((self.out / rel).as_uri())
        return cdp

    def test_on_a_phone_a_wide_photos_caption_is_one_line_and_leaves_the_picture(self):
        cdp = self._open(f'galleries/{tg.THOMAS}.html', phone=True)
        got = cdp.value("""JSON.stringify((function () {
            var li = document.querySelector('.ptile');
            li.style.setProperty('--span', '21');          /* a 2:1 tile, about 4rem tall */
            var tile = li.querySelector('.pcard'), body = li.querySelector('.pcard-body'),
                sub = li.querySelector('.pcard-sub');
            return {tile: tile.getBoundingClientRect().height, body: body.getBoundingClientRect().height,
                    sub: sub ? getComputedStyle(sub).display : 'none',
                    lines: Math.round(li.querySelector('.pcard-title').getBoundingClientRect().height /
                                      parseFloat(getComputedStyle(li.querySelector('.pcard-title')).lineHeight)) }; }()))""")
        got = json.loads(got)
        self.assertLessEqual(got['body'] / got['tile'], 0.6, got)
        self.assertEqual(got['sub'], 'none', got)
        self.assertEqual(got['lines'], 1, got)

    def test_on_paper_the_photos_page_is_a_name_list_without_pictures(self):
        cdp = self._open('photos.html', paper=True)
        got = json.loads(cdp.value("""JSON.stringify((function () {
            var ul = document.querySelector('ul.gallery-cards'), pic = ul.querySelector('.pcard-pic');
            return {cols: getComputedStyle(ul).columnCount, pic: getComputedStyle(pic).display,
                    rows: ul.querySelectorAll('li:not(.index-group)').length,
                    height: ul.getBoundingClientRect().height}; }()))"""))
        self.assertEqual(got['cols'], '3')
        self.assertEqual(got['pic'], 'none')
        self.assertLess(got['height'], 40 * got['rows'] / 3 + 200, got)

    def test_with_script_off_the_cut_off_line_shows_on_screen(self):
        # The page's own rule must beat the style sheet's `display: none`.
        cdp = Cdp(CHROME, shared=True)
        self.addCleanup(cdp.close)
        cdp.send('Emulation.setScriptExecutionDisabled', value=True)
        cdp.send('Page.enable')
        cdp.send('Page.navigate', url=(self.out / 'galleries' / f'{tg.THOMAS}.html').as_uri())
        got = cdp.wait_for("document.readyState === 'complete' && (function () { var n = document.querySelector('[data-gallery-cut]');"
                           " return n && getComputedStyle(n).display + '|' + n.textContent; }())", 20, 'the page')
        self.assertRegex(got, r'^block\|Only the first 60 of 13\d photos are shown here\. The rest show when scripts')

    def test_a_gallery_card_names_its_kind_only_where_no_heading_does(self):
        cdp = self._open('photos.html')
        got = json.loads(cdp.value("""JSON.stringify(function () {
            var k = document.querySelector('.gallery-cards .pcard-kind'), ul = document.querySelector('.gallery-cards');
            var shown = getComputedStyle(k).display;
            Array.prototype.forEach.call(ul.querySelectorAll('.index-group'), function (g) { g.remove(); });
            return [shown, getComputedStyle(k).display]; }())"""))
        self.assertEqual(got, ['none', 'inline'])

    def test_on_screen_with_script_the_cut_off_line_stays_out_of_the_way(self):
        cdp = self._open(f'galleries/{tg.THOMAS}.html')
        self.assertEqual(cdp.value("getComputedStyle(document.querySelector('[data-gallery-cut]')).display"), 'none')

    def test_on_paper_a_cut_off_gallery_says_how_much_is_printed(self):
        cdp = self._open(f'galleries/{tg.THOMAS}.html', paper=True)
        got = cdp.value("""(function () { var n = document.querySelector('[data-gallery-cut]');
            return getComputedStyle(n).display + '|' + n.textContent; }())""")
        self.assertRegex(got, r'^block\|Only the first 60 of 13\d photos are printed here')

    def test_on_paper_a_decade_heading_holds_the_room_of_its_first_row(self):
        # Chrome ignores `break-after: avoid` before a column-spanning
        # heading, so the heading reserves a row's room itself: it is at
        # least a capped tile and its caption tall (a heading with less left on the sheet starts the
        # next one), and the first row sits right under its rule anyway.
        cdp = self._open(f'galleries/{tg.THOMAS}.html', paper=True)
        got = json.loads(cdp.value("""JSON.stringify((function () {
            var h = document.querySelector('ul.is-wall > .index-group'), t = document.querySelector('ul.is-wall > .ptile'),
                hr = h.getBoundingClientRect(),
                cap = parseFloat(getComputedStyle(t.querySelector('img')).maxHeight);
            return {cap: cap, height: hr.height, gap: t.getBoundingClientRect().top - hr.top}; }()))"""))
        self.assertGreater(got['height'], got['cap'] + 30, got)      # the tile cap and a caption
        self.assertLess(got['gap'], 70, got)

    def test_on_paper_a_tall_first_photo_is_capped_whole_and_fits_its_headings_room(self):
        cdp = self._open(f'galleries/{tg.THOMAS}.html', paper=True)
        cdp.value("""(function () { var img = document.querySelector('ul.is-wall > .ptile img');
            img.src = 'data:image/svg+xml,' + encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" width="100" height="400"/>'); }())""")
        got = json.loads(cdp.wait_for("""(function () { var img = document.querySelector('ul.is-wall > .ptile img');
            if (!img.complete || img.naturalHeight !== 400) return '';
            var tile = img.closest('.ptile').getBoundingClientRect(), r = img.getBoundingClientRect(),
                h = document.querySelector('ul.is-wall > .index-group').getBoundingClientRect();
            var cap = parseFloat(getComputedStyle(img).maxHeight);
            return JSON.stringify({cap: cap, img: r.height, ratio: r.width / r.height, tile: tile.height, heading: h.height}); }())""",
                                      10, 'the tall picture'))
        self.assertLess(got['cap'], 400, got)                                 # a cap, in print
        self.assertAlmostEqual(got['img'], got['cap'], delta=2, msg=got)     # held to it
        self.assertAlmostEqual(got['ratio'], 0.25, delta=0.01, msg=got)      # scaled whole, not cropped
        self.assertLessEqual(got['tile'], got['heading'], got)               # the heading's reserve holds the tile

    def test_the_owner_cards_years_sit_beside_the_name(self):
        cdp = self._open(f'galleries/{tg.THOMAS}.html')
        got = json.loads(cdp.value("""JSON.stringify((function () {
            var row = document.querySelector('.gallery-owner .prow'), a = row.querySelector('a'),
                y = row.querySelector('.prow-years');
            y.textContent = '1849 to 1904';                  /* the fixture's person has no years */
            return {gap: y.getBoundingClientRect().left - a.getBoundingClientRect().right,
                    years: y.textContent.trim()}; }()))"""))
        self.assertLess(got['gap'], 60, got)


if __name__ == '__main__':
    unittest.main()
