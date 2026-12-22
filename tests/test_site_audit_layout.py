"""
test_site_audit_layout.py - the family site's layout and reading fixes from
the December 2026 site audit (TOOLING §12, docs/DESIGN.md).

A relative reads the site on a phone, with a keyboard, with a screen reader,
or on paper. These tests hold the pieces that make that work: a skip link,
a tab picture, one title form, record numbers that say where they go, files
named in words, small pictures in the strips, headings a screen reader can
jump by, and the stylesheet rules that keep long words, controls, contrast and
print in order. The built-site checks read the shared example-archive build;
the stylesheet checks read design/styles.css.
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

if 'fha_site' in sys.modules:
    site = sys.modules['fha_site']
else:
    _spec = importlib.util.spec_from_file_location('fha_site', ROOT / 'tools' / 'site.py')
    site = importlib.util.module_from_spec(_spec)
    sys.modules['fha_site'] = site
    _spec.loader.exec_module(site)

CSS = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')
VENDOR = ROOT / 'tools' / 'templates' / 'vendor'
HAS_NODE = shutil.which('node') is not None
TITLE = 'The Hartley Family Archive'


def _site():
    return example_site(site)[0]


def _print_css() -> str:
    start = CSS.index('@media print')
    return CSS[start:]


class SkipLinkAndTitleTests(unittest.TestCase):
    """Every page: a keyboard reader's first stop, a tab picture, a title."""

    @classmethod
    def setUpClass(cls):
        cls.out = _site()
        cls.pages = sorted(cls.out.rglob('*.html'))

    def test_every_page_starts_with_a_skip_link_to_main(self):
        for p in self.pages:
            html = p.read_text(encoding='utf-8')
            if '<main' not in html:
                continue
            body = html.split('<body', 1)[1]
            body = body[body.index('>') + 1:].lstrip()
            self.assertTrue(body.startswith('<a class="skip-link" href="#main">'), p.name)
            self.assertIn('<main id="main" tabindex="-1">', html, p.name)

    def test_the_skip_link_shows_only_with_focus_and_never_prints(self):
        self.assertRegex(CSS, r'\.skip-link:not\(:focus\)\s*\{[^}]*clip:')
        self.assertRegex(_print_css(), r'\.skip-link[^{]*\{\s*display:\s*none')

    def test_every_page_has_the_home_charm_as_its_tab_picture(self):
        for p in self.pages:
            html = p.read_text(encoding='utf-8')
            if '<main' not in html:
                continue
            m = re.search(r'<link rel="icon" type="image/svg\+xml" href="([^"]+)">', html)
            self.assertIsNotNone(m, p.name)
            if p.name == '404.html':
                # A host shows it at any depth, so its picture is written from
                # the host's root (`/./assets/...`), which no path from the
                # file can follow; it must name the same file the others use.
                self.assertTrue(m.group(1).startswith('/'), m.group(1))
                self.assertTrue((p.parent / m.group(1).lstrip('/.').lstrip('/')).is_file(), m.group(1))
                continue
            self.assertTrue((p.parent / m.group(1)).resolve().is_file(), (p.name, m.group(1)))

    def test_titles_use_one_separator(self):
        for p in self.pages:
            m = re.search(r'<title>([^<]*)</title>', p.read_text(encoding='utf-8'))
            if not m or m.group(1) == TITLE:
                continue
            self.assertTrue(m.group(1).endswith(' - ' + TITLE), (p.name, m.group(1)))

    def test_the_hidden_search_button_is_out_of_the_tab_order(self):
        # Enter sends the search; a hidden button taking focus hid the ring.
        html = (self.out / 'index.html').read_text(encoding='utf-8')
        for b in re.findall(r'<button type="submit" class="visually-hidden"[^>]*>', html):
            self.assertIn('tabindex="-1"', b)


class PageMarkupTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.out = _site()

    def _read(self, rel):
        return (self.out / rel).read_text(encoding='utf-8')

    def test_chart_and_map_scripts_wait_for_the_page(self):
        # On a slow line the 280 KB of D3 and the world outline held up the
        # first words of a person page for 11 seconds, deferred or not. No
        # page asks for them with a plain script tag: each lists them for
        # fha-site.js to load once the words are on the screen.
        pages = ([self.out / 'map.html'] + sorted((self.out / 'persons').glob('*.html'))
                 + sorted((self.out / 'galleries').glob('*.html')))
        lazy = 0
        for p in pages:
            html = p.read_text(encoding='utf-8')
            self.assertNotRegex(html, r'<script src="[^"]*(?:d3\.min|fha-swarm|fha-map|topojson|fha-world)',
                                p.name)
            lazy += len(re.findall(r'<script type="fha/lazy" data-src="', html))
        self.assertGreater(lazy, 0)

    def test_a_record_number_says_which_record_it_opens(self):
        html = self._read('persons/p-2b3c4d5e6f.html')
        refs = re.findall(r'<sup class="fn-ref"><a ([^>]*)>(\d+)</a></sup>', html)
        self.assertTrue(refs)
        for attrs, n in refs:
            m = re.search(r'aria-label="Source (\d+): ([^"]+)"', attrs)
            self.assertIsNotNone(m, attrs)
            self.assertEqual(m.group(1), n)

    def test_a_record_number_is_easy_to_tap(self):
        # 24px wide: a hair back from the digit and the rest to its right,
        # pulled back by an equal margin so the line does not move.
        self.assertIn('--fn-reach: calc(24.25px - 1ch - var(--fn-back))', CSS)
        self.assertRegex(CSS, r'\.fn-ref a\s*\{[^}]*padding:\s*var\(--fn-pad-y\) var\(--fn-reach\) '
                              r'var\(--fn-pad-y\) var\(--fn-back\);'
                              r'\s*margin:\s*0 calc\(-1 \* var\(--fn-reach\)\) 0 calc\(-1 \* var\(--fn-back\)\)')

    def test_key_facts_family_and_roles_are_headings(self):
        for rel in ('persons/p-2b3c4d5e6f.html', 'places/l-7c1a9f4e22.html'):
            html = self._read(rel)
            self.assertIn('<h2 class="section-heading facts-head"', html, rel)
            self.assertNotRegex(html, r'<p class="facts-head"[^>]*>(Key facts|Family|Roles)<', rel)

    def test_photo_page_headings_never_skip_a_level(self):
        # The page's sections are h2 under its h1, and the groups of "Where
        # this photo appears" are h3 under theirs: a screen reader's list of
        # headings skips no level. (This reads the template.)
        tpl = (ROOT / 'tools' / 'templates' / 'photo.html').read_text(encoding='utf-8')
        self.assertNotIn('<h4', tpl)
        before, appears = tpl.split('>Where this photo appears</h2>', 1)
        self.assertNotIn('<h3', before)
        self.assertIn('<h3 class="appears-h">', appears)

    def test_files_are_named_in_words_not_by_file_name_or_role_key(self):
        pages = sorted((self.out / 'sources').glob('*.html'))
        for p in pages:
            html = p.read_text(encoding='utf-8')
            self.assertNotIn('role: ', html, p.name)
            if '<ul class="files">' not in html:
                continue
            block = html.split('<ul class="files">', 1)[1].split('</ul>', 1)[0]
            words = re.sub(r'<[^>]+>', ' ', block)
            self.assertNotRegex(words, r'\S+\.(?:jpe?g|png|tiff?|pdf|txt|md|gif|webp)\b', p.name)
            for alt in re.findall(r'alt="([^"]*)"', block):
                self.assertNotRegex(alt, r'\.(?:jpe?g|png|tiff?|gif|webp)\b', p.name)

    def test_one_photo_is_not_see_all_one_photo(self):
        # The example build has no photo catalog, so this reads the
        # templates that write "All N photos" by a strip's heading (person,
        # place and event pages alike). One photo is already in the strip,
        # so it gets no link at all (plan B).
        for name in ('person.html', 'place.html', 'event.html'):
            tpl = (ROOT / 'tools' / 'templates' / name).read_text(encoding='utf-8')
            before =tpl.split('photos <span aria-hidden="true">&rarr;</span></a>', 1)[0]
            guard = before.rsplit('{%- if ', 1)[1]
            self.assertIn('.count > 1 %}', guard, name)
            self.assertNotIn('See the photo', tpl, name)


class ReadsAsOneSiteTests(unittest.TestCase):
    """The December 2026 look at the whole site: a record page that ran off a
    phone, and lines that read or sat differently from the same line elsewhere."""

    @classmethod
    def setUpClass(cls):
        cls.out = _site()

    def test_the_long_line_of_the_marks_key_wraps_on_a_phone(self):
        page = (self.out / 'sources' / 's-7k2m9q4w1e.html').read_text(encoding='utf-8')
        legend = re.search(r'mark-legend">(.*?)</p>', page, re.S).group(1)
        self.assertIn('no mark: a fact', legend)
        for kept_whole in re.findall(r'<span class="legend-item">(.*?)</span>\s*(?:&middot;|$)', legend, re.S):
            self.assertNotIn('no mark', kept_whole)

    def test_one_grave_is_not_said_to_be_sorted_by_place(self):
        page = (self.out / 'graves.html').read_text(encoding='utf-8')
        self.assertIn('1 grave in the family’s records.</p>', page)

    def test_every_page_is_cited_in_the_same_form(self):
        page = (self.out / 'families' / 'p-cd795c61e0_p-de957bcda1.html').read_text(encoding='utf-8')
        self.assertIn('<p class="cite-page family-cite">Cite this page: “Thomas Edward Hartley &amp; Margaret A. Cole, '
                      'family group.” The Hartley Family Archive. Last updated', page)
        # The citation line is for the screen; the paper's own line says the same.
        self.assertRegex(page, r'print-only">Printed from The Hartley Family Archive: Thomas Edward Hartley '
                               r'&amp; Margaret A\. Cole, family group\. Last updated')

    def test_the_link_after_a_list_stands_clear_of_its_last_row(self):
        for name, words in (('born/1850.html', 'People by when they were born'),
                            ('people-by-time.html', 'Everyone, by family name'),
                            ('surnames/hartley.html', 'All family names'),
                            ('tags/freemason.html', 'Everyone on this site'),
                            ('index.html', 'All stories &amp; events')):
            page = (self.out / name).read_text(encoding='utf-8')
            self.assertRegex(page, r'<p class="after-list"><a href="[^"]+">' + words + '</a></p>', name)
        self.assertRegex(CSS, r'\.after-list \{ margin: var\(--space-3\) 0 0; \}')

    def test_years_in_a_town_read_in_words_when_pointed_at(self):
        page = (self.out / 'places' / 'l-7c1a9f4e22.html').read_text(encoding='utf-8')
        self.assertIn('lived 1880 to 1885', page)
        self.assertNotIn('1880–1885', page)

    def test_a_town_s_decades_come_in_order(self):
        # "About 1980" at Fairview was drawn above the June 1979 wedding, so
        # the page read 1980s, 1970s, 2010s with the 1970s heading twice.
        out = example_site(site, linked=True)[0]
        page = (out / 'places' / 'l-7c1a9f4e22.html').read_text(encoding='utf-8')
        timeline = page[page.index('id="timeline"'):page.index('id="history"')]
        decades = re.findall(r'<h3[^>]*>(\d{4}s)</h3>', timeline)
        self.assertIn('1980s', decades)
        self.assertEqual(decades, sorted(set(decades)))


class FileKindTests(unittest.TestCase):

    def test_a_role_reads_as_words(self):
        self.assertEqual(site._file_kind('front', None), 'Front')
        self.assertEqual(site._file_kind('page-2', None), 'Page 2')
        self.assertEqual(site._file_kind('front', 'b'), 'Front, copy b')
        self.assertEqual(site._file_kind(None, None), '')

    def test_the_shared_note_keeps_the_date_only(self):
        self.assertEqual(site._role_note('front', 'b', '1916-02-26', shared=True),
                         '26 February 1916')
        self.assertEqual(site._role_note('front', 'b', None), 'role: front · copy: b')


class StylesheetTests(unittest.TestCase):
    """Rules a reader sees on a screen; checked in the stylesheet."""

    def test_long_words_wrap_instead_of_pushing_the_page_wide(self):
        self.assertRegex(CSS, r'\nmain\s*\{\s*overflow-wrap:\s*break-word')

    def test_quiet_text_uses_the_muted_colour_not_the_faint_rule(self):
        self.assertRegex(CSS, r'\.alt-sep\s*\{\s*color:\s*var\(--muted\)')
        self.assertRegex(CSS, r'\.index-az span\s*\{\s*color:\s*var\(--muted\)')
        self.assertRegex(CSS, r'::placeholder\s*\{\s*color:\s*var\(--muted\);\s*opacity:\s*1')

    def test_search_boxes_use_16px_so_a_phone_does_not_zoom(self):
        self.assertRegex(CSS, r'\.site-search input\s*\{[^}]*font-size:\s*max\(1rem, 16px\)')
        self.assertRegex(CSS, r'\.index-picker input\s*\{[^}]*font-size:\s*max\(1rem, 16px\)')

    def test_the_header_search_lines_up_with_the_sheet(self):
        self.assertRegex(CSS, r'\.site-search\s*\{[^}]*max-width:\s*var\(--content-max\)')

    def test_photo_buttons_are_big_enough_to_tap(self):
        # The photo page's tools and the pop-up's buttons grow to 44 pixels
        # under a finger.
        self.assertRegex(CSS, r'@media \(pointer: coarse\) \{\s*\.ws-tools \.ib, \.popup \.ib \{ width: 2\.75rem; '
                              r'height: 2\.75rem; \}')

    def test_a_table_caption_sits_above_the_table(self):
        self.assertRegex(CSS, r'caption\.note\s*\{\s*display:\s*table-caption')

    def test_long_name_lists_run_in_columns(self):
        self.assertRegex(CSS, r'\.index-list\s*\{\s*columns:')
        self.assertRegex(CSS, r'\.index-list li\s*\{\s*break-inside:\s*avoid')

    def test_map_controls_are_drawn_in_the_site_style(self):
        self.assertRegex(CSS, r'main select\s*\{[^}]*border-bottom')
        self.assertIn('.map-years input[type="range"]::-webkit-slider-thumb', CSS)
        self.assertIn('.map-years input[type="range"]::-moz-range-thumb', CSS)

    def test_map_labels_keep_their_size_on_a_small_screen(self):
        self.assertRegex(CSS, r'\.map-label\s*\{[^}]*font-size:\s*calc\([^)]*var\(--map-px')
        self.assertIn("'--map-px'", (VENDOR / 'fha-map.js').read_text(encoding='utf-8'))

    def test_the_print_button_is_the_button_the_family_sheet_has(self):
        # One control for one job: a person page's "Print this page" and a
        # family sheet's "Print this sheet" are the same bordered button.
        templates = ROOT / 'tools' / 'templates'
        button = '<button type="button" class="ctl" data-fha-print>{{ icon(\'print\') }}Print this '
        for page in ('person.html', 'family.html'):
            self.assertIn(button, (templates / page).read_text(encoding='utf-8'), page)
        self.assertNotIn('.print-button', CSS)

    def test_a_key_fact_icon_sits_on_the_first_line(self):
        self.assertRegex(CSS, r'\.summary dt \.icon\s*\{\s*align-self:\s*flex-start')


class PrintTests(unittest.TestCase):

    def test_screen_only_links_and_legends_do_not_print(self):
        rule = re.search(r'\n  ([^{\n]*\.photo-strip-more[^{\n]*)\{\s*display:\s*none', _print_css())
        self.assertIsNotNone(rule)
        self.assertIn('.badge-legend-note', rule.group(1))

    def test_a_census_household_wraps_to_the_paper(self):
        pr = _print_css()
        self.assertRegex(pr, r'\.household-table td, \.household-table th\s*\{\s*white-space:\s*normal')
        self.assertRegex(pr, r'\.household-table td\.household-name\s*\{\s*min-width:\s*0')


def _node(script: str, payload) -> object:
    prelude = ('const d3 = require(process.argv[1]); const S = require(process.argv[2]);'
               'const input = JSON.parse(require("fs").readFileSync(0, "utf8"));')
    r = subprocess.run(['node', '-e', prelude + script, str(VENDOR / 'd3.min.js'),
                        str(VENDOR / 'fha-swarm.js')],
                       input=json.dumps(payload), capture_output=True, text=True, encoding='utf-8')
    if r.returncode:
        raise AssertionError(r.stderr)
    return json.loads(r.stdout)


@unittest.skipUnless(HAS_NODE, 'node is not installed')
class SwarmFitTests(unittest.TestCase):

    def test_the_name_in_the_middle_breaks_into_short_lines(self):
        out = _node('process.stdout.write(JSON.stringify(input.map(S.hubLines)));',
                    ['Louisa Denton', 'Thomas Edward Hartley',
                     'Louisa Montgomery-Fitzwilliam', 'Anna Maria Louisa Catherine Denton'])
        self.assertEqual(out[0], ['Louisa Denton'])
        self.assertEqual(out[1], ['Thomas Edward', 'Hartley'])
        self.assertEqual(out[2], ['Louisa', 'Montgomery-', 'Fitzwilliam'])
        self.assertEqual(out[3], ['Anna Denton'])
        for lines in out:
            self.assertLessEqual(len(lines), 3)

    def test_a_small_family_gets_a_short_drawing(self):
        nodes = [{'n': f'P{i}', 'g': 'immediate', 's': 1, 'p': 0} for i in range(4)]
        top, height = _node('process.stdout.write(JSON.stringify('
                            'S.extent(S.layout(d3, input))));', nodes)
        self.assertGreaterEqual(top, 0)
        self.assertLess(height, 640)


if __name__ == '__main__':
    unittest.main()


@unittest.skipUnless(HAS_NODE, 'node is not installed')
class MapLabelSideTests(unittest.TestCase):
    """On a phone a place's name keeps its size while the map shrinks, so a
    name to the right of a pin near the right edge was cut short ("Easto")."""

    def _map(self, script):
        r = subprocess.run(['node', '-e', 'const M = require(process.argv[1]);' + script,
                            str(VENDOR / 'fha-map.js')],
                           capture_output=True, text=True, encoding='utf-8')
        if r.returncode:
            raise AssertionError(r.stderr)
        return json.loads(r.stdout)

    def test_only_a_name_that_would_be_cut_or_cover_a_pin_moves_left(self):
        # Easton, near the right edge on a phone: its name would run past
        # the edge, so it goes left of its pin and reads whole.
        self.assertEqual(self._map('process.stdout.write(JSON.stringify('
                                   'M.labelSide(930, 8, 150, 960, [])));'), 'end')
        # Columbus (x 500) and Pittsburgh (x 580) on one line. On a wide
        # screen Columbus's name ends before Pittsburgh's pin: both names
        # stay on the right, so they never point at each other.
        wide = self._map('process.stdout.write(JSON.stringify(['
                         'M.labelSide(500, 8, 60, 960, [580]), M.labelSide(580, 8, 70, 960, [500])]));')
        self.assertEqual(wide, ['start', 'start'])
        # On a phone the words are bigger in the drawing's units: Columbus's
        # name would run over Pittsburgh's pin, so it goes left, away from
        # Pittsburgh's name, and the two do not overprint.
        phone = self._map('process.stdout.write(JSON.stringify(['
                          'M.labelSide(500, 20, 200, 960, [580]), M.labelSide(580, 20, 230, 960, [500])]));')
        self.assertEqual(phone, ['end', 'start'])
        # A name with no room on either side stays on the right.
        self.assertEqual(self._map('process.stdout.write(JSON.stringify('
                                   'M.labelSide(20, 8, 200, 120, [])));'), 'start')

    def test_every_map_places_its_names_by_measuring_them(self):
        js = (VENDOR / 'fha-map.js').read_text(encoding='utf-8')
        self.assertNotIn('LABEL_RIGHT', js)
        # The family map, after a zoom and when the words change size, and
        # the person life map.
        self.assertIn("if (event.transform.toString() !== began) relabel();", js)
        self.assertIn("view.onFit(function () { sideLabels(view.pins.selectAll('text.map-label')", js)
        gallery = (VENDOR / 'fha-gallery.js').read_text(encoding='utf-8')
        self.assertIn("api.sideLabels(view.pins.selectAll('text.map-label'), view.width)", gallery)
        self.assertIn(".attr('data-gap', api.pinRadius(pin.count) + 3)", gallery)

    def test_paper_does_not_keep_a_phone_s_word_size(self):
        js = (VENDOR / 'fha-map.js').read_text(encoding='utf-8')
        self.assertIn("addEventListener('beforeprint'", js)
        self.assertIn("addEventListener('afterprint', fitWords)", js)


class SwarmSettlesOnceTests(unittest.TestCase):

    def test_a_still_chart_reuses_the_layout_that_sized_it(self):
        # The 300-step layout ran twice for a reader who asks for less motion.
        js = (VENDOR / 'fha-swarm.js').read_text(encoding='utf-8')
        body = js[js.index('function draw(d3, box)'):]
        self.assertEqual(body.count('layout(d3'), 1)
        self.assertNotIn('sim.tick()', body)
        self.assertIn('still ? settled', body)
