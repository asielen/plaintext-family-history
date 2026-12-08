"""
test_site_audit_shortfalls.py - the family site fixes a before/after check of
the December 2026 site audit found still letting a reader down (TOOLING §12,
docs/DESIGN.md).

A relative on a slow line waited eleven seconds for a person page's first
words; the research labels under a name printed; "Wilhelmina" broke in the
middle on a phone; the wall calendar drew twelve empty grids; the statistics
bars were solid red under full-width tables; two record numbers' tap targets
overlapped; a source's Files list jumped as its pictures arrived, having no
size;
and a long title or surname pushed three index pages sideways on a phone.

Most of these are only visible in a browser; the before and after
measurements are in the change's description. These tests hold what can be
read from the built example site, the stylesheet and the scripts.
"""

from __future__ import annotations

import importlib.util
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

from example_site import example_site  # noqa: E402
import _lib  # noqa: E402

if 'fha_site' in sys.modules:
    site = sys.modules['fha_site']
else:
    _spec = importlib.util.spec_from_file_location('fha_site', ROOT / 'tools' / 'site.py')
    site = importlib.util.module_from_spec(_spec)
    sys.modules['fha_site'] = site
    _spec.loader.exec_module(site)

CSS = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')
TEMPLATES = ROOT / 'tools' / 'templates'
VENDOR = TEMPLATES / 'vendor'
THOMAS = 'persons/p-de957bcda1.html'


def _print_css() -> str:
    return '\n'.join(re.findall(r'@media print\s*\{(.*?)\n\}', CSS, flags=re.S))


def _screen_css() -> str:
    return '\n'.join(re.findall(r'@media screen\s*\{(.*?)\n\}', CSS, flags=re.S))


def _lazy(html: str) -> list[tuple[str, str]]:
    return re.findall(r'<script type="fha/lazy" data-src="([^"]+)" data-near="([^"]+)"></script>', html)


class ChartScriptsWaitForTheWordsTests(unittest.TestCase):
    """A person page's first words no longer wait for D3 and the world map."""

    @classmethod
    def setUpClass(cls):
        cls.out = example_site(site)[0]

    def test_a_person_page_lists_its_chart_scripts_in_order_for_later(self):
        page = self.out / THOMAS
        html = page.read_text(encoding='utf-8')
        self.assertNotIn('<script src="../vendor/d3.min.js"', html)
        names = [src.rsplit('/', 1)[1] for src, _near in _lazy(html)]
        # D3 before everything drawn with it; the outline before the map.
        self.assertEqual(names, ['d3.min.js', 'fha-swarm.js', 'topojson-client.min.js',
                                 'fha-world.js', 'fha-map.js'])
        for src, near in _lazy(html):
            self.assertTrue((page.parent / src).resolve().is_file(), src)
            self.assertEqual(near, '.swarm, .person-map')
        # The sections it waits for are on the page, and the lists a reader
        # without script gets are still there.
        self.assertIn('<div class="swarm" data-swarm>', html)
        self.assertIn('<section class="person-map"', html)
        self.assertIn('<ol class="person-map-stops">', html)

    def test_the_family_map_and_gallery_wait_too(self):
        html = (self.out / 'map.html').read_text(encoding='utf-8')
        self.assertEqual([s.rsplit('/', 1)[1] for s, _ in _lazy(html)],
                         ['d3.min.js', 'topojson-client.min.js', 'fha-world.js', 'fha-map.js'])
        gallery = (TEMPLATES / 'photo-gallery.html').read_text(encoding='utf-8')
        self.assertNotIn('<script src="{{ root_prefix }}/vendor/d3.min.js"', gallery)
        self.assertIn('data-src="{{ root_prefix }}/vendor/fha-map.js" data-near=".gallery-page"', gallery)

    def test_the_site_script_loads_them_in_order_when_near_or_idle(self):
        js = (VENDOR / 'fha-site.js').read_text(encoding='utf-8')
        self.assertIn("querySelectorAll('script[type=\"fha/lazy\"][data-src]')", js)
        self.assertIn('new IntersectionObserver', js)
        self.assertIn('s.async = false;', js)          # in the order listed
        self.assertIn("window.addEventListener('load', whenIdle)", js)
        self.assertIn("new Event('fha:lazy-loaded')", js)

    def test_the_chart_scripts_draw_when_they_arrive_late(self):
        # A script added after the page was read never hears DOMContentLoaded.
        map_js = (VENDOR / 'fha-map.js').read_text(encoding='utf-8')
        boot = map_js[map_js.index('function whenReady'):]
        self.assertNotIn("document.addEventListener('DOMContentLoaded', function", boot)
        self.assertEqual(boot.count('whenReady(function'), 2)
        swarm = (VENDOR / 'fha-swarm.js').read_text(encoding='utf-8')
        self.assertIn("if (document.readyState === 'loading')", swarm)
        gallery = (VENDOR / 'fha-gallery.js').read_text(encoding='utf-8')
        self.assertIn("document.addEventListener('fha:lazy-loaded'", gallery)


class ResearchLabelsStayOffPaperTests(unittest.TestCase):

    def test_the_tags_under_a_name_do_not_print(self):
        self.assertRegex(_print_css(), r'\.tag-pills[^{}]*\{\s*display:\s*none !important')
        # On screen they stay (whether they show is the owner's call).
        self.assertRegex(CSS, r'\nul\.tag-pills\s*\{[^}]*display:\s*flex')


class LongNamesBreakOnlyWhenTheyMustTests(unittest.TestCase):

    def test_a_heading_breaks_only_a_word_longer_than_its_line(self):
        rule = re.search(r'\nh1, h2, h3, h4\s*\{\s*(overflow-wrap:[^;]*);', CSS)
        self.assertIsNotNone(rule)
        self.assertEqual(rule.group(1), 'overflow-wrap: break-word')
        self.assertNotRegex(CSS, r'\nh1[^{]*\{[^}]*overflow-wrap:\s*anywhere')

    def test_the_portrait_goes_above_the_name_on_the_narrowest_phones(self):
        m = re.search(r'@media screen and \(max-width: 22\.5rem\)\s*\{\s*\.person-portrait\s*\{([^}]*)\}', CSS)
        self.assertIsNotNone(m)
        self.assertIn('float: none', m.group(1))


class EmptyMonthsAreALineOnScreenTests(unittest.TestCase):

    def _month(self, days=None, month_only=None, day_list=True):
        entry = {'month': 3, 'days': days or {}, 'month_only': month_only or []}
        return _lib.wall_month_html(2026, entry, day_list=day_list)

    def _ev(self):
        return {'type': 'birth', 'word': 'birth', 'year': 1840, 'people': [{'name': 'Thomas Hartley'}]}

    def test_a_month_with_nothing_is_marked_and_still_has_its_grid_for_paper(self):
        html = self._month()
        self.assertIn('<section class="wall-month-block wall-no-days wall-nothing">', html)
        self.assertIn('<table class="wall-month">', html)          # paper keeps it
        self.assertIn('Nothing on file for March yet.', html)

    def test_a_month_with_only_undated_days_keeps_its_list_without_a_grid(self):
        html = self._month(month_only=[self._ev()])
        self.assertIn('<section class="wall-month-block wall-no-days">', html)
        self.assertIn('Also in March, day not recorded:', html)

    def test_a_month_with_a_dated_day_keeps_its_grid(self):
        self.assertIn('<section class="wall-month-block">', self._month(days={3: [self._ev()]}))

    def test_the_private_calendar_is_unchanged(self):
        self.assertIn('<section class="wall-month-block">', self._month(day_list=False))

    def test_only_the_screen_hides_the_empty_grid(self):
        screen = _screen_css()
        self.assertRegex(screen, r'\.wall-calendar \.wall-no-days \.wall-month\s*\{\s*display:\s*none')
        self.assertRegex(screen, r'\.wall-calendar \.wall-nothing\s*\{\s*display:\s*flex')
        self.assertNotIn('wall-no-days', _print_css())


class QuietStatisticsTests(unittest.TestCase):

    def test_a_bar_is_a_quiet_grey_not_the_red(self):
        svg = site._stats_bar_svg([('1800s', 68), ('1900s', 74)], 74, 'Age at death', ' years')
        self.assertNotIn('--accent', svg)
        self.assertEqual(svg.count('<rect class="stats-bar"'), 2)
        self.assertRegex(CSS, r'\.stats-chart \.stats-bar\s*\{\s*fill:\s*var\(--rule-strong\)')

    def test_a_table_is_only_as_wide_as_its_words(self):
        tpl = (TEMPLATES / 'statistics.html').read_text(encoding='utf-8')
        self.assertNotIn('<table class="claims">', tpl)
        self.assertEqual(tpl.count('<table class="claims stats-table">'), 4)
        self.assertRegex(CSS, r'table\.stats-table\s*\{\s*width:\s*auto;\s*min-width:\s*min\(100%, 22rem\)')


class RecordNumbersDoNotOverlapTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.html = (example_site(site)[0] / THOMAS).read_text(encoding='utf-8')

    def test_numbers_side_by_side_are_one_run_with_commas(self):
        # Prose, roles and event lines said "3 6"; a run is "3,6" everywhere,
        # so the stylesheet can space the second number's target off.
        self.assertNotRegex(self.html, r'</a></sup>\s+<sup class="fn-ref">')
        self.assertRegex(self.html, r'</a></sup><sup class="fn-sep">,</sup><sup class="fn-ref">')

    def test_a_number_after_the_first_in_a_run_stands_off(self):
        self.assertRegex(CSS, r'\.fn-sep \+ \.fn-ref a\s*\{\s*margin-left:\s*calc\(var\(--fn-pad\) - 0\.15em\)')

    def test_a_prose_run_reads_with_commas(self):
        cite = '<sup class="fn-ref"><a href="x.html" aria-label="Source 1: A">1</a></sup>'
        two = '<sup class="fn-ref"><a href="y.html" aria-label="Source 2: B">2</a></sup>'
        tokens = {'c-a': cite, 'c-b': two}
        out = site._inline_html('Born 1840 [[c-a]] [[c-b]] in Easton [[c-a]].',
                                lambda t, d=None: tokens.get(t, ''))
        self.assertIn(cite + '<sup class="fn-sep">,</sup>' + two + ' in Easton ' + cite, out)


class FilesListKeepsItsPlaceTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.out = example_site(site)[0]

    def test_a_files_tile_says_its_size_and_waits_until_near(self):
        seen = 0
        for page in sorted((self.out / 'sources').glob('*.html')):
            html = page.read_text(encoding='utf-8')
            if '<ul class="files">' not in html:
                continue
            block = html.split('<ul class="files">', 1)[1].split('</ul>', 1)[0]
            for href, img in re.findall(r'<a href="([^"]+)"[^>]*><img class="thumb" ([^>]*)>', block):
                seen += 1
                src = re.search(r'src="([^"]+)"', img).group(1)
                path = (page.parent / src).resolve()
                self.assertTrue(path.is_file(), src)
                self.assertEqual(src, href)                    # the web copy, linked
                w = int(re.search(r'width="(\d+)"', img).group(1))
                h = int(re.search(r'height="(\d+)"', img).group(1))
                # The size it is drawn at: inside 10rem, the picture's shape.
                self.assertEqual(max(w, h), 160)
                pw, ph = site._picture_size(path)
                self.assertAlmostEqual(w / h, pw / ph, delta=0.02)
                self.assertIn('loading="lazy"', img)
        self.assertGreater(seen, 0)

    def test_the_height_follows_the_width(self):
        self.assertRegex(CSS, r'img\.thumb\s*\{\s*height:\s*auto;\s*max-width:\s*10rem')


class IndexLinesStayOnThePhoneTests(unittest.TestCase):

    def test_an_index_entry_takes_the_width_and_wraps(self):
        m = re.search(r'@media \(max-width: 32rem\)\s*\{\s*\.index-row\s*\{([^}]*)\}', CSS)
        self.assertIsNotNone(m)
        self.assertIn('align-items: stretch', m.group(1))

    def test_a_long_name_in_a_leader_row_may_wrap(self):
        rule = re.search(r'\nul\.leaders \.nm\s*\{([^}]*)\}', CSS)
        self.assertIsNotNone(rule)
        self.assertNotIn('nowrap', rule.group(1))
        self.assertIn('min-width: 0', rule.group(1))


if __name__ == '__main__':
    unittest.main()
