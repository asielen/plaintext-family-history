"""
test_site_audit_shortfalls.py - the family site fixes a before/after check of
the December 2026 site audit found still letting a reader down (TOOLING §12,
docs/DESIGN.md).

A relative on a slow line waited eleven seconds for a person page's first
words; the research labels under a name printed; a given name broke in the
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

from example_site import example_site  # noqa: E402
import _lib  # noqa: E402
import test_site_search as base  # noqa: E402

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
HAS_NODE = shutil.which('node') is not None


def _print_css() -> str:
    return '\n'.join(re.findall(r'@media print\s*\{(.*?)\n\}', CSS, flags=re.S))


def _screen_css() -> str:
    return '\n'.join(re.findall(r'@media screen\s*\{(.*?)\n\}', CSS, flags=re.S))


def _themes() -> dict[str, str]:
    """The stylesheet's three sets of colour tokens: light (`:root`), dark
    and paper."""
    light = re.search(r'\n:root\s*\{(.*?)\n\}', CSS, re.S).group(1)
    dark = re.search(r'prefers-color-scheme: dark\)\s*\{\s*html:root\s*\{(.*?)\}', CSS, re.S).group(1)
    paper = re.search(r'@media print\s*\{.*?\n  html:root\s*\{(.*?)\}', CSS, re.S).group(1)
    return {'light': light, 'dark': dark, 'print': light + paper}


def _token(block: str, name: str, theme: str) -> str:
    found = re.findall(re.escape(name) + r':\s*(#[0-9a-fA-F]{3,6})', block)
    if not found:
        raise AssertionError(f'{name} not set in the {theme} theme')
    return found[-1]


def _contrast(a: str, b: str) -> float:
    def lum(c):
        c = c.lstrip('#')
        if len(c) == 3:
            c = ''.join(x * 2 for x in c)
        vals = [int(c[i:i + 2], 16) / 255 for i in (0, 2, 4)]
        vals = [v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4 for v in vals]
        return 0.2126 * vals[0] + 0.7152 * vals[1] + 0.0722 * vals[2]
    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def _site_js(script: str) -> object:
    """Run vendor/fha-site.js in node against a small stand-in page: two
    lazy chart scripts and a Print button, then `script`, which writes its
    answer with out(...)."""
    prelude = r'''
const L = {}; const on = (k, t, f) => (L[k + t] = L[k + t] || []).push(f);
const fire = (k, t, e) => (L[k + t] || []).slice().forEach(f => f(e || {type: t}));
const inserted = []; let printed = 0;
function el(attrs) { return { attrs, listeners: {}, getAttribute(n) { return this.attrs[n]; },
  addEventListener(t, f) { (this.listeners[t] = this.listeners[t] || []).push(f); },
  fireEl(t) { (this.listeners[t] || []).forEach(f => f({type: t})); },
  closest() { return null; },
  get parentNode() { return { insertBefore(s) { inserted.push(s); } }; } }; }
const lazy = [el({type: 'fha/lazy', 'data-src': 'vendor/d3.min.js', 'data-near': '.person-map'}),
              el({type: 'fha/lazy', 'data-src': 'vendor/fha-map.js', 'data-near': '.person-map'})];
const button = el({}); button.innerHTML = '<span>Print this page</span>'; button.textContent = 'Print this page';
global.window = { addEventListener: (t, f) => on('w', t, f), print() { printed++; },
                  setTimeout: (f, ms) => setTimeout(f, ms), clearTimeout: t => clearTimeout(t) };
global.document = { readyState: 'loading', addEventListener: (t, f) => on('d', t, f),
  dispatchEvent: e => fire('d', e.type, e),
  createElement: () => { const s = el({}); return s; },
  querySelector: () => null,
  querySelectorAll: sel => sel.indexOf('fha/lazy') >= 0 ? lazy : sel === '[data-fha-print]' ? [button] : [] };
const out = v => process.stdout.write(JSON.stringify(v));
require(process.argv[1]);
'''
    r = subprocess.run(['node', '-e', prelude + script, str(VENDOR / 'fha-site.js')],
                       capture_output=True, text=True, encoding='utf-8')
    if r.returncode:
        raise AssertionError(r.stderr)
    return json.loads(r.stdout)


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
        # The family tree's drawing first (it is the nearest), D3 before
        # everything drawn with it, the outline before the map.
        self.assertEqual(names, ['fha-frame.js', 'fha-charts.js', 'd3.min.js', 'fha-swarm.js', 'topojson-client.min.js',
                                 'fha-world.js', 'fha-map.js'])
        for src, near in _lazy(html):
            self.assertTrue((page.parent / src).resolve().is_file(), src)
            self.assertEqual(near, '.family-tree, .swarm, .person-map')
        # The sections it waits for are on the page, and the lists a reader
        # without script gets are still there.
        self.assertIn('<section id="shared-records" class="section section-shared-records swarm"', html)
        self.assertIn('<section id="life-map" class="section section-life-map person-map"', html)
        self.assertIn('<ol class="person-map-stops">', html)

    def test_the_family_map_and_gallery_wait_too(self):
        html = (self.out / 'map.html').read_text(encoding='utf-8')
        self.assertEqual([s.rsplit('/', 1)[1] for s, _ in _lazy(html)],
                         ['d3.min.js', 'topojson-client.min.js', 'fha-world.js', 'fha-map.js'])
        gallery = (TEMPLATES / 'photo-gallery.html').read_text(encoding='utf-8')
        self.assertNotIn('<script src="{{ root_prefix }}/vendor/d3.min.js"', gallery)
        self.assertIn('data-src="{{ root_prefix }}/vendor/fha-map.js" data-near=".gallery-page"', gallery)

    @unittest.skipUnless(HAS_NODE, 'node is not installed')
    def test_nothing_loads_until_asked_then_in_the_order_listed(self):
        got = _site_js('const before = inserted.length; fire("w", "beforeprint");'
                       'out([before, inserted.map(s => s.src), inserted.map(s => s.async)]);')
        self.assertEqual(got, [0, ['vendor/d3.min.js', 'vendor/fha-map.js'], [False, False]])

    @unittest.skipUnless(HAS_NODE, 'node is not installed')
    def test_they_start_once_the_page_has_loaded(self):
        got = _site_js('fire("w", "load"); setTimeout(() => out(inserted.length), 400);')
        self.assertEqual(got, 2)

    @unittest.skipUnless(HAS_NODE, 'node is not installed')
    def test_the_print_button_waits_for_the_charts_and_says_so(self):
        got = _site_js(
            'button.fireEl("click");'
            'const waiting = [printed, button.textContent, inserted.length];'
            'inserted[inserted.length - 1].fireEl("load");'
            'setTimeout(() => out([waiting, printed, button.innerHTML, window.FHA_LAZY_LOADED]), 200);')
        waiting, printed, label, loaded = got
        self.assertEqual(waiting[0], 0)                     # not printed yet
        self.assertIn('ready to print', waiting[1])         # and says why
        self.assertEqual(waiting[2], 2)                     # the charts were asked for
        self.assertEqual(printed, 1)
        self.assertEqual(label, '<span>Print this page</span>')
        self.assertTrue(loaded)

    @unittest.skipUnless(HAS_NODE, 'node is not installed')
    def test_once_the_charts_are_in_the_button_prints_at_once(self):
        got = _site_js('fire("w", "beforeprint"); inserted[1].fireEl("load");'
                       'button.fireEl("click"); out(printed);')
        self.assertEqual(got, 1)

    @unittest.skipUnless(HAS_NODE, 'node is not installed')
    def test_a_second_press_while_waiting_prints_once_and_the_label_comes_back(self):
        got = _site_js(
            'button.fireEl("click"); button.fireEl("click");'
            'inserted[inserted.length - 1].fireEl("load");'
            'setTimeout(() => { const first = [printed, button.innerHTML];'
            '  button.fireEl("click"); out([first, printed, button.innerHTML]); }, 200);')
        first, printed, label = got
        self.assertEqual(first, [1, '<span>Print this page</span>'])
        self.assertEqual(printed, 2)          # a later press prints again, once
        self.assertEqual(label, '<span>Print this page</span>')

    @unittest.skipUnless(HAS_NODE, 'node is not installed')
    def test_a_chart_that_never_arrives_does_not_hold_the_page_back(self):
        # The wait is cut short at about eight seconds: the stand-in clock
        # runs any wait of a second or more at once, and says how long it was.
        got = _site_js(
            'const waits = []; const real = window.setTimeout;'
            'window.setTimeout = (f, ms) => { if (ms >= 1000) { waits.push(ms); return real(f, 0); }'
            '  return real(f, ms); };'
            'window.clearTimeout = () => {};'
            'button.fireEl("click");'
            'setTimeout(() => out([printed, button.innerHTML, waits, !!window.FHA_LAZY_LOADED]), 100);')
        printed, label, waits, loaded = got
        self.assertEqual(printed, 1)
        self.assertEqual(label, '<span>Print this page</span>')
        self.assertTrue(any(5000 <= w <= 10000 for w in waits), waits)
        self.assertFalse(loaded)              # the map never came; the page printed anyway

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


class TagsOpenTheirPageTests(unittest.TestCase):
    """The owner's tags (SPEC §9) show on the shared page, each opening the
    page of everyone carrying it (plan H)."""

    def test_a_relative_sees_the_tags_as_links(self):
        out = example_site(site)[0]
        html = (out / THOMAS).read_text(encoding='utf-8')
        self.assertIn('<a href="../tags/freemason.html">Freemason</a>', html)
        self.assertIn('Charley Layng', (out / 'tags' / 'freemason.html').read_text(encoding='utf-8'))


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


class EmptyMonthsShowNoGridOnScreenTests(unittest.TestCase):

    def _month(self, days=None, month_only=None, page=None):
        entry = {'month': 3, 'days': days or {}, 'month_only': month_only or []}
        if page:
            return page(2026, entry)
        return _lib.wall_month_squares_html(2026, entry) + _lib.wall_month_days_html(entry)

    def _ev(self):
        return {'type': 'birth', 'word': 'birth', 'year': 1840, 'people': [{'name': 'Thomas Hartley'}]}

    def test_a_month_with_nothing_is_marked_and_still_has_its_grid_for_paper(self):
        html = self._month()
        self.assertIn('<div class="wall-month-block wall-no-days">', html)
        self.assertIn('<table class="wall-month">', html)          # paper keeps it
        self.assertIn('Nothing on file for March yet.', html)
        self.assertNotIn('wall-legend', html)                      # no line to explain

    def test_a_month_with_only_undated_days_keeps_its_list_without_a_grid(self):
        html = self._month(month_only=[self._ev()])
        self.assertIn('<div class="wall-month-block wall-no-days">', html)
        self.assertIn('Also in March, day not recorded:', html)

    def test_a_month_with_a_dated_day_keeps_its_grid(self):
        self.assertIn('<div class="wall-month-block">', self._month(days={3: [self._ev()]}))

    def test_the_private_calendar_is_unchanged(self):
        self.assertIn('<section class="wall-month-block">', self._month(page=_lib.wall_month_html))

    def test_only_the_screen_hides_the_empty_grid(self):
        screen = _screen_css()
        self.assertRegex(screen, r'\.wall-calendar \.wall-no-days \.wall-month\s*\{\s*display:\s*none')
        self.assertNotIn('wall-no-days', _print_css())


class QuietStatisticsTests(unittest.TestCase):

    def test_a_bar_is_a_quiet_grey_not_the_red(self):
        svg = site._stats_bar_svg([('1800s', 68), ('1900s', 74)], 74, 'Age at death', ' years')
        self.assertNotIn('--accent', svg)
        self.assertEqual(svg.count('<rect class="stats-bar"'), 2)

    def test_a_bar_stands_out_3_to_1_on_screen_dark_and_paper(self):
        # A bar is a shape that carries the number (WCAG 1.4.11): at least
        # 3:1 against the page in every theme the stylesheet has.
        token = re.search(r'\.stats-chart \.stats-bar\s*\{\s*fill:\s*var\((--[\w-]+)\)', CSS).group(1)
        self.assertNotEqual(token, '--accent')
        for name, block in _themes().items():
            with self.subTest(name):
                ratio = _contrast(_token(block, token, name), _token(block, '--paper', name))
                self.assertGreaterEqual(ratio, 3.0, f'{name}: {ratio:.2f}')

    def test_the_birthday_squares_stand_out_and_an_empty_day_has_no_fill(self):
        # Every filled square is outlined in the full colour, so even the
        # palest is a shape of at least 3:1 in every theme.
        self.assertRegex(CSS, r'\.heat-day\s*\{[^}]*stroke:\s*var\(--heat\)')
        self.assertRegex(CSS, r'\.heat-0\s*\{\s*fill:\s*none')
        shades = [float(re.search(rf'\.heat-{i}\s*\{{\s*fill-opacity:\s*([\d.]+)', CSS).group(1))
                  for i in range(1, 6)]
        self.assertEqual(shades, sorted(set(shades)))
        for name, block in _themes().items():
            with self.subTest(name):
                last = re.findall(r'--heat:\s*(#[0-9a-f]{6}|var\((--[\w-]+)\))', block)[-1]
                heat = _token(block, last[1], name) if last[1] else last[0]
                self.assertGreaterEqual(_contrast(heat, _token(block, '--paper', name)), 3.0)

    def test_the_two_lines_stand_out_3_to_1_in_every_theme(self):
        for cls, token in (('stats-line', '--heat'), ('stats-line-2', '--muted')):
            self.assertRegex(CSS, rf'\.{cls}\s*\{{[^}}]*stroke:\s*var\({token}\)'
                             if cls == 'stats-line-2' else r'\.stats-line, \.stats-line-2 \{[^}]*var\(--heat\)')
        self.assertRegex(CSS, r'\.stats-label \{[^}]*stroke:\s*var\(--paper\)')

    def test_a_table_is_only_as_wide_as_its_words(self):
        tpl = (TEMPLATES / 'statistics.html').read_text(encoding='utf-8')
        self.assertNotIn('<table class="claims">', tpl)
        self.assertEqual(tpl.count('<table class="claims stats-table">'), 7)
        self.assertRegex(CSS, r'table\.stats-table\s*\{\s*width:\s*auto;\s*min-width:\s*min\(100%, 22rem\)')


class PopupOpenButtonReadableTests(unittest.TestCase):
    """On a photo's pop-up the "See the photo's page" button is a link that is
    also a `ctl`. The later `a.ctl { color: var(--ink) }` used to win over its
    own colour, so in the dark theme its words were light on light and
    vanished."""

    def _rule(self, selector: str) -> str:
        return re.search(r'(?m)^' + re.escape(selector) + r'\s*\{([^}]*)\}', CSS).group(1)

    def _decl(self, body: str, prop: str) -> str:
        return re.search(r'(?:^|[;\s])' + prop + r':\s*([^;]+)', body).group(1).strip()

    def test_its_colour_rule_outranks_the_plain_control_link(self):
        # a.ctl is 1 class + 1 type; the button's rule must carry more.
        self.assertRegex(CSS, r'(?m)^\.popup a\.popup-open\s*\{')
        self.assertNotRegex(CSS, r'(?m)^a\.popup-open\s*\{')

    def test_its_words_stand_out_in_light_and_dark(self):
        body = self._rule('.popup a.popup-open')
        fg = re.fullmatch(r'var\((--[\w-]+)\)', self._decl(body, 'color')).group(1)
        bg = re.fullmatch(r'var\((--[\w-]+)\)', self._decl(body, 'background')).group(1)
        # The pop-up sets its own table colours, whatever the page's theme.
        table = re.search(r'\.ws, \.popup\s*\{([^}]*)\}', CSS).group(1)
        for name in ('light', 'dark'):
            with self.subTest(name):
                ratio = _contrast(_token(table, fg, name), _token(table, bg, name))
                self.assertGreaterEqual(ratio, 4.5, f'{name}: {ratio:.2f}')

    def test_no_theme_gives_the_pop_up_other_table_colours(self):
        for name, block in _themes().items():
            for token in ('--table:', '--table-ink:'):
                self.assertNotIn(token, block, name)


class RecordNumbersDoNotOverlapTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.out = example_site(site)[0]
        cls.html = (cls.out / THOMAS).read_text(encoding='utf-8')

    def test_numbers_side_by_side_are_one_run_with_commas(self):
        # Prose, roles and event lines said "3 6"; a run is "3,6" everywhere,
        # so the stylesheet can space the second number's target off.
        self.assertNotRegex(self.html, r'</a></sup>\s+<sup class="fn-ref">')
        self.assertRegex(self.html, r'</a></sup><sup class="fn-sep">,</sup><sup class="fn-ref">')

    def test_no_page_puts_two_numbers_side_by_side_without_a_comma(self):
        # A place's timeline said "4 5", its two targets overlapping.
        for page in sorted(self.out.rglob('*.html')):
            with self.subTest(page.name):
                self.assertNotRegex(page.read_text(encoding='utf-8'),
                                    r'</a></sup>\s+<sup class="fn-ref">')

    def test_a_number_reaches_back_less_than_the_space_before_it(self):
        # The target starts a hair before the number (0.2em, about 2.5px),
        # less than the 4.5px between a place's link and its number, so a tap
        # on the end of "Fairview" opens the place, not the footnote.
        self.assertRegex(CSS, r'\.fn-ref\s*\{\s*--fn-back:\s*0\.2em;')

    def test_a_prose_run_reads_with_commas(self):
        cite = '<sup class="fn-ref"><a href="x.html" aria-label="Source 1: A">1</a></sup>'
        two = '<sup class="fn-ref"><a href="y.html" aria-label="Source 2: B">2</a></sup>'
        tokens = {'c-a': cite, 'c-b': two}
        out = site._inline_html('Born 1840 [[c-a]] [[c-b]] in Easton [[c-a]].',
                                lambda t, d=None: tokens.get(t, ''))
        # The number after "Easton" is held to it by a no-break space.
        self.assertIn(cite + '<sup class="fn-sep">,</sup>' + two + ' in Easton ' + cite, out)


class FilesListKeepsItsPlaceTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.out = example_site(site)[0]

    def test_a_scan_is_saved_from_the_viewer_and_there_is_no_files_list(self):
        # The viewer's Download button saves the web copy it shows.
        seen = 0
        for page in sorted((self.out / 'sources').glob('*.html')):
            html = page.read_text(encoding='utf-8')
            if 'data-viewer-download' not in html:
                continue
            seen += 1
            self.assertNotIn('<ul class="files">', html, page.name)
            full = re.search(r'<a class="ib ib-dark" href="([^"]+)"[^>]*data-viewer-download', html).group(1)
            self.assertTrue((page.parent / full).resolve().is_file(), full)
        self.assertGreater(seen, 0)

    def test_a_photo_strip_says_its_size_too(self):
        # The test build has no photo catalog, so no strips: the committed
        # showcase (rebuilt and checked by CI) has Thomas's.
        html = (ROOT / 'example-archive' / 'generated' / 'site' / THOMAS).read_text(encoding='utf-8')
        strip = re.split(r'<ul class="pcards pcards-strip"[^>]*>', html, maxsplit=1)[1].split('</ul>', 1)[0]
        imgs = re.findall(r'<span class="pcard-pic"><img ([^>]*)>', strip)
        self.assertTrue(imgs)
        for img in imgs:
            w = int(re.search(r'width="(\d+)"', img).group(1))
            h = int(re.search(r'height="(\d+)"', img).group(1))
            # One row (9rem) tall, as wide as its shape between 2:3 and 16:9.
            self.assertEqual(h, 144)
            self.assertTrue(96 <= w <= 256, w)


class OneLinePerEventTests(unittest.TestCase):
    """Two of a person's own timeline lines merge only when they look the
    same on the page, record numbers aside, and are about the same people.
    Checked against the person template's own line, so a part added to the
    line later cannot be missed."""

    PEOPLE = (('p-de957bcda1', 'deceased'),)

    @classmethod
    def setUpClass(cls):
        import jinja2
        page = (TEMPLATES / 'person.html').read_text(encoding='utf-8')
        # The one macro that draws every timeline line; an own line (kind
        # 'own') takes its last branch, and the parts after it.
        own = page.split('{%- macro tl_line(e) -%}', 1)[1]
        cls.template_line = own.split('{%- endmacro %}', 1)[0].strip()
        cls.template = jinja2.Environment(autoescape=False).from_string(cls.template_line)

    def entry(self, sid='s1', anchor='r1', **parts):
        e = {'kind': 'own', 'mark': '../assets/symbols/mark-buried.svg',
             'date': '<time datetime="1949-01-03">3 January 1949</time>', 'type_word': '',
             'value': 'Buried', 'place': '<a href="../places/l-7c1a9f4e22.html">Fairview Cemetery</a>',
             'place_short': '<a href="../places/l-7c1a9f4e22.html">Fairview Cemetery</a>',
             'place_prep': 'at', 'place_redundant': False, 'age_text': '', 'listen': None, 'unconfirmed': False,
             'parked': '', 'confidence': '', 'same_as': self.PEOPLE}
        e.update(parts)
        cite = f'<sup class="fn-ref"><a href="#{anchor}">{sid}</a></sup>'
        e['cites'] = [(sid, cite)]
        e['source_html'] = cite
        return e

    def shown(self, e) -> str:
        # No record pictures here (see test_every_part_of_the_line_is_checked).
        return self.template.render(e={**e, 'source_html': ''}, tl_thumb=lambda t: '')

    # A pair for each part of the line: (what both lines share, what the
    # second line has instead).
    PARTS = {
        'mark': ({}, {'mark': '../assets/symbols/mark-died.svg'}),
        'date': ({}, {'date': '<time datetime="1949-01">January 1949</time>'}),
        'type_word': ({}, {'type_word': 'burial'}),
        'value': ({}, {'value': 'Buried beside his wife'}),
        'place_short': ({}, {'place_short': '<a href="../places/l-7c1a9f4e22.html">St. Mark&#39;s Churchyard</a>'}),
        'place_prep': ({}, {'place_prep': 'in'}),
        'place_redundant': ({}, {'place_redundant': True}),
        'age_text': ({}, {'age_text': 'age 108'}),
        'listen': ({}, {'listen': {'href': '../sources/s2.html#play-rec-1-60', 'audio_id': 'rec-1',
                                   'seconds': 60}}),
        'unconfirmed': ({}, {'unconfirmed': True}),
        'parked': ({'unconfirmed': True, 'parked': '2026-11-01'}, {'parked': '2026-12-01'}),
        'confidence': ({}, {'confidence': 'low'}),
        'identity': ({}, {'identity': True}),
    }

    def test_every_part_of_the_line_is_checked(self):
        # `sentence` and `family_tie` belong to event, family and place
        # history lines, never an own line. The record's small picture
        # (`record_thumb`) is chosen after lines merge, from the merged
        # line's records, so it never tells two apart.
        used = (set(re.findall(r'\be\.(\w+)', self.template_line))
                - {'source_html', 'kind', 'sentence', 'family_tie', 'record_thumb'})
        self.assertEqual(used, set(self.PARTS))

    def test_lines_a_reader_could_tell_apart_stay_apart(self):
        for part, (both, other) in self.PARTS.items():
            with self.subTest(part):
                a = self.entry(**both)
                b = self.entry('s2', 'r2', **{**both, **other})
                self.assertNotEqual(self.shown(a), self.shown(b))
                self.assertEqual(len(site._merge_agreeing_lines([a, b])), 2)

    def test_a_line_about_other_people_stays_apart(self):
        a = self.entry()
        b = self.entry('s2', 'r2', same_as=(('p-agg57k0gwy', 'deceased'), ('p-de957bcda1', 'informant')))
        self.assertEqual(self.shown(a), self.shown(b))
        self.assertEqual(len(site._merge_agreeing_lines([a, b])), 2)

    def test_the_same_line_from_two_records_shows_once_with_each_number_once(self):
        out = site._merge_agreeing_lines([self.entry('s1', 'r1'), self.entry('s2', 'r2', value='Buried '),
                                          self.entry('s2', 'r3')])
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]['source_html'],
                         '<sup class="fn-ref"><a href="#r1">s1</a></sup><sup class="fn-sep">,</sup>'
                         '<sup class="fn-ref"><a href="#r2">s2</a></sup>')

    # How a sentence writes the name it opens with (owner's decision): one
    # man's name spelled two ways is one line; anything else still splits.
    NAMES = {'p-de957bcda1': ['Thomas Edward Hartley', 'T. E. Hartley']}

    def named(self, sid, anchor, value, people=None, **parts):
        aside = site._set_aside_opening_name(value, people or self.NAMES)
        return self.entry(sid, anchor, value=value, value_key=aside[0] if aside else None,
                          title_name=bool(aside) and aside[2] == 'Thomas Edward Hartley', **parts)

    def test_the_ways_a_record_writes_his_name(self):
        key = site._set_aside_opening_name('Thomas Hartley born about 1840', self.NAMES)[0]
        for written in ('Thomas E. Hartley', 'Thomas Edward Hartley', 'T. E. Hartley', 'Thomas E Hartley',
                        'T. Hartley'):
            with self.subTest(written):
                aside = site._set_aside_opening_name(f'{written} born about 1840', self.NAMES)
                self.assertEqual(aside[0], key)
                self.assertEqual(aside[2], written)
        # Not his recorded name, or not where the sentence opens: left as written.
        for value in ('Edward Hartley born about 1840', 'Hartley born about 1840',
                      'Tom Hartley born about 1840', 'Thomas Cole born about 1840',
                      'Born to Thomas Hartley about 1840', '<a href="x">Thomas Hartley</a> born',
                      'thomas hartley born about 1840', 'Thomas Thomas Hartley born',
                      'Thomas e. Hartley born'):
            with self.subTest(value):
                self.assertIsNone(site._set_aside_opening_name(value, self.NAMES))

    def test_a_word_after_the_name_stays_in_the_sentence(self):
        # The name is one name, ending at its first surname: a trade, a
        # township or a second spelling after it is the record's own word.
        pairs = (
            ({'p-aaaaaaaaaa': ['John Mason']}, 'John Mason mason in Leeds', 'John Mason in Leeds'),
            ({'p-aaaaaaaaaa': ['William Baker']}, 'William Baker baker at Leeds', 'William Baker at Leeds'),
            (self.NAMES, 'Thomas Hartley Hartley township', 'Thomas Hartley township'),
            (self.NAMES, 'Thomas Hartley T Hartley born', 'Thomas Hartley born'),
        )
        for names, one, other in pairs:
            with self.subTest(one):
                a = site._set_aside_opening_name(one, names)
                b = site._set_aside_opening_name(other, names)
                self.assertIsNotNone(b)
                self.assertNotEqual(a and a[0], b[0])

    def test_a_name_two_of_the_lines_people_share_is_left_as_written(self):
        two = {**self.NAMES, 'p-075114a0f8': ['Thomas Hartley']}
        self.assertIsNone(site._set_aside_opening_name('Thomas Hartley born about 1840', two))

    def test_one_mans_name_spelled_two_ways_is_one_line(self):
        out = site._merge_agreeing_lines([
            self.named('s1', 'r1', 'Thomas Hartley buried'),
            self.named('s2', 'r2', 'Thomas E. Hartley buried')])
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]['value'], 'Thomas Hartley buried')
        self.assertEqual(len(out[0]['cites']), 2)

    def test_the_merged_line_prefers_the_name_as_the_page_title_gives_it(self):
        out = site._merge_agreeing_lines([
            self.named('s1', 'r1', 'Thomas E. Hartley buried'),
            self.named('s2', 'r2', 'Thomas Edward Hartley buried'),
            self.named('s3', 'r3', 'Thomas Hartley buried')])
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]['value'], 'Thomas Edward Hartley buried')
        self.assertEqual([s for s, _c in out[0]['cites']], ['s1', 's2', 's3'])

    def test_a_name_spelled_differently_never_hides_another_difference(self):
        for part, (both, other) in self.PARTS.items():
            with self.subTest(part):
                rest = {**both, **other}
                words = 'Thomas E. Hartley ' + rest.pop('value', 'Buried').lower()
                a = self.named('s1', 'r1', 'Thomas Hartley buried', **both)
                b = self.named('s2', 'r2', words, **rest)
                self.assertEqual(len(site._merge_agreeing_lines([a, b])), 2)
        for words in ('Thomas E. Hartley buried beside his wife', 'Thomas E. Hartley, buried',
                      'Edward Hartley buried'):
            with self.subTest(words):
                a = self.named('s1', 'r1', 'Thomas Hartley buried')
                self.assertEqual(len(site._merge_agreeing_lines([a, self.named('s2', 'r2', words)])), 2)

    def test_a_name_spelled_differently_about_other_people_stays_apart(self):
        a = self.named('s1', 'r1', 'Thomas Hartley buried')
        b = self.named('s2', 'r2', 'Thomas E. Hartley buried',
                       same_as=(('p-agg57k0gwy', 'deceased'), ('p-de957bcda1', 'informant')))
        self.assertEqual(len(site._merge_agreeing_lines([a, b])), 2)


class AboutThisRecordTests(unittest.TestCase):

    def test_an_interview_by_someone_who_was_there_is_not_called_secondhand(self):
        words = site._record_kind_words('authored', {'primary'})
        self.assertEqual(words, "Someone's own account · told by people who were there")
        for teller in ({'secondary'}, {'primary', 'secondary'}, set()):
            self.assertTrue(site._record_kind_words('authored', teller).startswith("Someone's own account"))
            self.assertNotIn('other records', site._record_kind_words('authored', teller))


class OneLinePerEventPageTests(base._Base):
    """On a built person page every record of one fact is one row now
    (TOOLING §12, "Life at a glance: one row per fact"): the row counts the
    records that agree, those that differ go to "Notes on the facts", and a
    record he only reported is no row of his life."""

    def setUp(self):
        super().setUp()
        # These tests read the timeline's rows, so the person gets the full
        # layout whatever the count of their facts (#838).
        self.config(f'root_person: {base.THOMAS}\npromotion:\n  claims_threshold: 1\n')
        self.person(base.THOMAS, 'Thomas Edward Hartley', sex='M')

    def line(self, cid, sid, ctype, date, persons, words, place, roles=None):
        self.claim(cid, sid, ctype, date, persons, roles=roles)
        self.conn.execute('UPDATE claims SET value = ?, place_text = ? WHERE id = ?', (words, place, cid))

    def timeline(self) -> list[str]:
        self.build()
        html = (self.out / 'persons' / f'{base.THOMAS}.html').read_text(encoding='utf-8')
        if '<div class="timeline">' not in html:
            return []            # no row at all: the page has no timeline
        timeline = html.split('<div class="timeline">', 1)[1]
        timeline = timeline.split('</section>', 1)[0].split('<section id="records"', 1)[0]
        return re.findall(r'<li[^>]*>(.*?)</li>', timeline, re.S)

    def numbers(self, line: str) -> list[str]:
        return re.findall(r'class="fn-ref"><a[^>]*>(\d+)</a>', line)

    def test_two_deaths_he_reported_are_no_rows_of_his_life(self):
        self.person(base.MARGARET, 'Margaret Cole')
        self.person(base.JOSEFA, 'Josefa Hartley')
        self.source('s-aaaaaaaaaa', 'Death register', date='1918')
        for cid, dead in (('c-aaaaaaaaaa', base.MARGARET), ('c-bbbbbbbbbb', base.JOSEFA)):
            self.line(cid, 's-aaaaaaaaaa', 'death', '1918-10-12', [dead, base.THOMAS],
                      'died of influenza', 'Fairview', roles={dead: 'deceased', base.THOMAS: 'informant'})
        # Deaths he only reported are no rows of his life.
        self.assertEqual([x for x in self.timeline() if 'influenza' in x or 'died' in x], [])

    def test_records_that_tell_it_differently_are_one_row(self):
        self.source('s-aaaaaaaaaa', 'Death certificate', date='1918')
        self.source('s-bbbbbbbbbb', 'Obituary', source_type='newspaper', date='1918')
        self.line('c-aaaaaaaaaa', 's-aaaaaaaaaa', 'death', '1918-10-12', [base.THOMAS],
                  'died of pneumonia at his home', 'Fairview')
        self.line('c-bbbbbbbbbb', 's-bbbbbbbbbb', 'death', '1918-10-12', [base.THOMAS],
                  'killed by a fall at the railroad depot', 'Fairview')
        lines = self.timeline()
        # One death row, in the timeline's words; how each record tells it
        # stays in Records and "Notes on the facts".
        self.assertEqual(len([x for x in lines if '>Died' in x]), 1, lines)
        self.assertFalse([x for x in lines if 'pneumonia' in x or 'railroad depot' in x])

    def test_two_burial_places_at_one_place_id_are_one_row(self):
        self.place('l-7c1a9f4e22', 'Fairview')
        self.source('s-aaaaaaaaaa', 'Cemetery register', date='1949')
        self.source('s-bbbbbbbbbb', 'Parish register', date='1949')
        for cid, sid, where in (('c-aaaaaaaaaa', 's-aaaaaaaaaa', 'Fairview Cemetery, Fairview, Kansas'),
                                ('c-bbbbbbbbbb', 's-bbbbbbbbbb', "St. Mark's Churchyard, Fairview, Kansas")):
            self.line(cid, sid, 'burial', '1949-01-03', [base.THOMAS], 'Buried', where)
            self.conn.execute('UPDATE claims SET place_id = ? WHERE id = ?', ('l-7c1a9f4e22', cid))
        lines = [x for x in self.timeline() if 'Buried' in x]
        self.assertEqual(len(lines), 1, lines)

    def test_two_claims_from_one_record_give_one_number(self):
        self.source('s-aaaaaaaaaa', 'Birth register', date='1840')
        for cid in ('c-aaaaaaaaaa', 'c-bbbbbbbbbb'):
            self.line(cid, 's-aaaaaaaaaa', 'birth', '1840', [base.THOMAS], 'born in New York', 'New York')
        lines = [x for x in self.timeline() if 'orn in New York' in x]
        self.assertEqual(len(lines), 1)
        self.assertEqual(len(self.numbers(lines[0])), 1)

    def test_the_same_sentence_from_two_records_is_one_line_with_two_numbers(self):
        self.source('s-aaaaaaaaaa', 'Birth register', date='1840')
        self.source('s-bbbbbbbbbb', '1850 census', source_type='census', date='1850')
        self.line('c-aaaaaaaaaa', 's-aaaaaaaaaa', 'birth', '1840', [base.THOMAS], 'born in New York', 'New York')
        self.line('c-bbbbbbbbbb', 's-bbbbbbbbbb', 'birth', '1840', [base.THOMAS], 'born in  New York', 'New York')
        lines = [x for x in self.timeline() if 'orn in' in x]
        self.assertEqual(len(lines), 1)
        self.assertIn('(2 records)', lines[0])

    # His name spelled two ways by two records (owner's decision).

    def two_births(self, first, second, *, date2='1840~', place2='New York', persons2=None,
                   roles2=None):
        self.source('s-aaaaaaaaaa', '1880 census', source_type='census', date='1880')
        self.source('s-bbbbbbbbbb', '1850 census', source_type='census', date='1850')
        self.line('c-aaaaaaaaaa', 's-aaaaaaaaaa', 'birth', '1840~', [base.THOMAS], first, 'New York')
        self.line('c-bbbbbbbbbb', 's-bbbbbbbbbb', 'birth', date2, persons2 or [base.THOMAS], second,
                  place2, roles=roles2)
        return [x for x in self.timeline() if 'born' in x.lower() and 'tl-date' in x]

    def test_his_name_spelled_two_ways_is_one_line_with_two_numbers(self):
        lines = self.two_births('Thomas Hartley born about 1840 in New York',
                                'Thomas E. Hartley born about 1840 in New York')
        self.assertEqual(len(lines), 1)
        self.assertIn('(2 records)', lines[0])
        # The line is said short, without his name (plan A).
        self.assertIn('Born in New York', lines[0])

    def test_the_merged_line_shows_his_name_as_the_page_title_gives_it(self):
        # The row says the birth the timeline's way, never a record's
        # spelling of his name.
        lines = self.two_births('Thomas Hartley born about 1840 in New York, a twin',
                                'Thomas Edward Hartley born about 1840 in New York, a twin')
        self.assertEqual(len(lines), 1)
        self.assertIn('(2 records)', lines[0])
        self.assertIn('Born in New York', lines[0])
        self.assertNotIn('Hartley born', lines[0])

    def test_the_owners_preview_has_the_same_one_row(self):
        # One render for both sites: the preview's timeline is the same
        # summary (its Records list keeps every record).
        self.two_births('Thomas Hartley born about 1840 in New York',
                        'Thomas E. Hartley born about 1840 in New York')
        self.build(linked=True)
        html = (self.out / 'persons' / f'{base.THOMAS}.html').read_text(encoding='utf-8')
        html = html.split('<section id="records"', 1)[0]    # the timeline, not what each record says
        self.assertEqual(len(re.findall(r'Born in New York', html)), 1)

    def test_his_name_spelled_two_ways_with_anything_else_different_is_still_one_row(self):
        # Whatever else differs, his birth is one row; the records that
        # disagree with the one shown go to "Notes on the facts".
        first = 'Thomas Hartley born about 1840 in New York'
        cases = {
            'wording': dict(second='Thomas E. Hartley born about 1840 in New York City'),
            'cause': dict(second='Thomas E. Hartley born about 1840 in New York, a twin'),
            'date': dict(second='Thomas E. Hartley born about 1840 in New York', date2='1841~'),
            'precision': dict(second='Thomas E. Hartley born about 1840 in New York', date2='1840'),
            'place': dict(second='Thomas E. Hartley born about 1840', place2='Easton, New York'),
            'another person': dict(second='Thomas E. Hartley born about 1840 in New York',
                                   persons2=[base.THOMAS, base.MARGARET],
                                   roles2={base.MARGARET: 'informant'}),
        }
        for what, case in cases.items():
            with self.subTest(what):
                self.tearDown()
                self.setUp()
                self.person(base.MARGARET, 'Margaret Cole')
                self.assertEqual(len(self.two_births(first, **case)), 1)

    def test_two_deaths_he_reported_with_his_name_spelled_two_ways_are_no_rows(self):
        self.person(base.MARGARET, 'Margaret Cole')
        self.person(base.JOSEFA, 'Josefa Hartley')
        self.source('s-aaaaaaaaaa', 'Death register', date='1918')
        for cid, dead, words in (('c-aaaaaaaaaa', base.MARGARET, 'Thomas Hartley reported a death'),
                                 ('c-bbbbbbbbbb', base.JOSEFA, 'Thomas E. Hartley reported a death')):
            self.line(cid, 's-aaaaaaaaaa', 'death', '1918-10-12', [dead, base.THOMAS],
                      words, 'Fairview', roles={dead: 'deceased', base.THOMAS: 'informant'})
        self.assertEqual(len([x for x in self.timeline() if 'reported a death' in x.lower()]), 0)

    def test_two_burials_in_one_town_with_his_name_spelled_two_ways_are_one_row(self):
        self.place('l-7c1a9f4e22', 'Fairview')
        self.source('s-aaaaaaaaaa', 'Cemetery register', date='1949')
        self.source('s-bbbbbbbbbb', 'Parish register', date='1949')
        for cid, sid, words, where in (
                ('c-aaaaaaaaaa', 's-aaaaaaaaaa', 'Thomas Hartley buried', 'Fairview Cemetery, Fairview, Kansas'),
                ('c-bbbbbbbbbb', 's-bbbbbbbbbb', 'Thomas E. Hartley buried',
                 "St. Mark's Churchyard, Fairview, Kansas")):
            self.line(cid, sid, 'burial', '1949-01-03', [base.THOMAS], words, where)
            self.conn.execute('UPDATE claims SET place_id = ? WHERE id = ?', ('l-7c1a9f4e22', cid))
        self.assertEqual(len([x for x in self.timeline() if 'buried' in x.lower()]), 1)


class ThomasBirthIsOneLineTests(unittest.TestCase):
    """The example archive: the 1850 and 1880 censuses write Thomas's name
    two ways, and his shared page says he was born about 1840 once."""

    def test_one_birth_line_with_both_records(self):
        html = (example_site(site)[0] / THOMAS).read_text(encoding='utf-8')
        timeline = html.split('<div class="timeline">', 1)[1].split('</section>', 1)[0]
        lines = [x for x in re.findall(r'<li[^>]*>(.*?)</li>', timeline, re.S)
                 if 'Born in New York' in x]
        self.assertEqual(len(lines), 1)
        self.assertIn('(2 records)', lines[0])


class BuiltStylesheetLeavesItsNotesOutTests(unittest.TestCase):

    def test_notes_go_and_nothing_else_changes(self):
        css = ('a { color: red; } /* a note */\n'
               "b::after { content: '/* not a note */'; }\n"
               'c { background: url(data:x/*y*/z); }\n'
               'd/**/e { margin: 0; }\n')
        built = site._css_without_comments(css)
        body = built.split('\n', 1)[1]
        self.assertEqual(body, "a { color: red; }\n"
                               "b::after { content: '/* not a note */'; }\n"
                               'c { background: url(data:x/*y*/z); }\n'
                               'd e { margin: 0; }\n')
        self.assertEqual(site._css_without_comments(css), built)       # the same every build

    def test_the_built_site_gets_the_short_copy(self):
        out = example_site(site)[0]
        built = (out / 'assets' / 'styles.css').read_text(encoding='utf-8')
        self.assertLess(len(built), len(CSS) * 0.8)
        self.assertEqual(built.count('/*'), 1)                          # the line naming the source
        squash = lambda s: re.sub(r'\s+', '', s)
        self.assertEqual(squash(built.split('\n', 1)[1]), squash(re.sub(r'/\*.*?\*/', '', CSS, flags=re.S)))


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
