"""
test_site_print.py: pages print cleanly (TOOLING 12 "Pages", 7 D11 rule 2).

What a relative sees: printing a person page gives the page, not the menu bar
or the zoom buttons, with the family chart and the fan both on the paper. The
stylesheets are checked by text, the site by building a copy of the
example archive, and the browser helper by `node --check` where node exists.
"""

import contextlib
import importlib.util
import io
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

from example_site import example_site  # noqa: E402

_spec = importlib.util.spec_from_file_location('fha_site', ROOT / 'tools' / 'site.py')
site = importlib.util.module_from_spec(_spec)
sys.modules['fha_site'] = site
_spec.loader.exec_module(site)

STYLES = ROOT / 'design' / 'styles.css'
VIEW_CSS = ROOT / 'design' / 'view.css'
VENDOR = ROOT / 'tools' / 'templates' / 'vendor'


def _print_block(css: str) -> str:
    """The text inside the last `@media print { ... }` block, braces matched."""
    start = css.rfind('@media print')
    if start < 0:
        return ''
    open_at = css.index('{', start)
    depth = 0
    for i in range(open_at, len(css)):
        if css[i] == '{':
            depth += 1
        elif css[i] == '}':
            depth -= 1
            if depth == 0:
                return css[open_at + 1:i]
    return ''


def _hidden_selectors(block: str) -> list[str]:
    """Every selector in a print-block rule that sets `display: none`."""
    out = []
    block = re.sub(r'/\*.*?\*/', '', block, flags=re.S)
    for sel, body in re.findall(r'([^{}]+)\{([^}]*)\}', block):
        if re.search(r'display:\s*none', body):
            out += [s.strip() for s in sel.split(',') if s.strip()]
    return out


class PrintStylesheetTests(unittest.TestCase):
    def test_stylesheet_has_a_print_section(self):
        block = _print_block(STYLES.read_text(encoding='utf-8'))
        self.assertTrue(block, 'design/styles.css has no @media print block')
        hide = re.search(r'([^{}]*)\{[^}]*display:\s*none', block)
        self.assertIn('.site-nav', hide.group(1))
        self.assertRegex(block, r'\.print-only\s*\{[^}]*display:\s*block')

    def test_print_hides_the_chart_buttons_and_the_explorer(self):
        block = _print_block(STYLES.read_text(encoding='utf-8'))
        self.assertIn('.fha-tree-controls', block)
        self.assertIn('.fha-tree-explorer', block)

    def test_view_css_has_print_rules_and_stays_self_contained(self):
        css = VIEW_CSS.read_text(encoding='utf-8')
        self.assertTrue(_print_block(css), 'design/view.css has no @media print block')
        rules = re.sub(r'/\*.*?\*/', '', css, flags=re.S)   # the header comment names both
        self.assertNotIn('url(', rules)
        self.assertNotIn('@import', rules)

    def test_a_private_banner_is_not_hidden_on_paper(self):
        block = _print_block(VIEW_CSS.read_text(encoding='utf-8'))
        self.assertNotIn('view-banner', block)


class PrintHelperScriptTests(unittest.TestCase):
    def test_tree_records_its_full_view_box(self):
        js = (VENDOR / 'fha-tree.js').read_text(encoding='utf-8')
        wrap = js[js.index('function wrapStatic'):]
        self.assertIn('dataset.fhaViewbox', wrap)

    def test_helper_opens_charts_and_restores_the_view(self):
        js = (VENDOR / 'fha-site.js').read_text(encoding='utf-8')
        for needle in ('beforeprint', 'afterprint', 'data-fha-viewbox', 'fha-tree-explorer'):
            self.assertIn(needle, js)

    @unittest.skipUnless(shutil.which('node'), 'node is not installed')
    def test_scripts_parse(self):
        for name in ('fha-site.js', 'fha-tree.js'):
            r = subprocess.run(['node', '--check', str(VENDOR / name)],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, name + ': ' + r.stderr)


class DatesLegendTests(unittest.TestCase):
    LEGEND = '<p class="print-only print-dates">Dates: ...</p>'

    def _page(self, body):
        return f'<html><body><main>{body}\n  <div class="print-foot">\n    {self.LEGEND}\n  </div></main></body></html>'

    def test_marked_dates_keep_the_legend(self):
        for body in ('born 1840~', 'born 1840-03?', 'some time in the 193X years',
                     'married 1871-02/1871-03', 'died 1920/..', 'died ../1920',
                     'died [..1920]', 'born [1920..]'):
            self.assertIn(self.LEGEND, site._drop_unneeded_dates_legend(self._page(body)), body)

    def test_plain_dates_drop_the_legend(self):
        for body in ('born 12 March 1840', 'lived 1880 to 1885', 'married 1871, lived 1880-1885',
                     '<a href="x?y=1840~">a link</a>'):
            self.assertNotIn(self.LEGEND, site._drop_unneeded_dates_legend(self._page(body)), body)

    def test_a_page_without_a_legend_is_unchanged(self):
        page = '<main>born 1840~</main>'
        self.assertEqual(site._drop_unneeded_dates_legend(page), page)


class PrintSiteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # The example archive's shared site, built once per test process and
        # read by other modules too: read it, never write to it.
        cls.out1, cls.res = example_site(site)
        cls.out2, _res = example_site(site, copy=2)

    def _pages(self):
        pages = sorted(self.out1.rglob('*.html'))
        self.assertGreater(len(pages), 5)
        return pages

    def test_every_page_loads_the_print_helper(self):
        self.assertEqual(self.res['status'], 'ok', self.res['messages'])
        self.assertTrue((self.out1 / 'vendor' / 'fha-site.js').is_file())
        for page in self._pages():
            rel = page.relative_to(self.out1)
            prefix = '/'.join(['..'] * (len(rel.parts) - 1)) or '.'
            html = page.read_text(encoding='utf-8')
            self.assertIn(f'<script src="{prefix}/vendor/fha-site.js" defer></script>', html, rel)

    def test_print_only_footer_line_once_per_page(self):
        for page in self._pages():
            html = page.read_text(encoding='utf-8')
            self.assertEqual(len(re.findall(r'<p class="print-only">Printed from [^<]+\.</p>', html)),
                             1, page.name)

    def _person_pages(self):
        pages = [p for p in self._pages() if '<article class="person">' in p.read_text(encoding='utf-8')]
        self.assertGreater(len(pages), 3, 'the example site has too few person pages')
        return pages

    def test_person_page_offers_a_print_button_that_never_reaches_paper(self):
        # #707: a relative who doesn't know the browser's Print menu gets a
        # button, shown only once the script that makes it work has run, and
        # the button itself stays off the handout.
        for page in self._person_pages():
            html = page.read_text(encoding='utf-8')
            self.assertRegex(html, r'<p class="print-page" hidden><button type="button" class="print-button" '
                                   r'data-fha-print><span class="print-button-label"><svg class="icon icon-print"[^>]*>.*?</svg>'
                                   r'Print this page</span></button></p>')
        self.assertIn('.print-page', _hidden_selectors(_print_block(STYLES.read_text(encoding='utf-8'))))
        js = (VENDOR / 'fha-site.js').read_text(encoding='utf-8')
        self.assertIn('data-fha-print', js)
        self.assertIn('window.print()', js)

    def test_printed_person_page_names_the_person_and_the_checked_date(self):
        # #707: the handout's foot says whose page it is and when its facts
        # were last checked, so a sheet passed on still carries both.
        dated = 0
        for page in self._person_pages():
            html = page.read_text(encoding='utf-8')
            name = re.search(r'<h1>([^<]+)</h1>', html).group(1)
            note = re.search(r'<p class="print-only">([^<]+)</p>', html).group(1)
            self.assertTrue(note.startswith('Printed from '), page.name)
            self.assertIn(': ' + name, note, page.name)
            cite = re.search(r'Facts last checked (\d{1,2} [A-Z][a-z]+ \d{4})\.',
                             html[:html.index('class="print-only"')])
            if cite:
                dated += 1
                self.assertIn('Facts last checked ' + cite.group(1) + '.', note, page.name)
        self.assertGreater(dated, 0, 'no example person page carries a last-checked date')

    def test_wide_tables_and_photos_are_not_cut_on_paper(self):
        block = _print_block(STYLES.read_text(encoding='utf-8'))
        self.assertRegex(block, r'\.table-scroll\s*\{[^}]*overflow:\s*visible')
        self.assertRegex(block, r'(^|[\s,])img\s*,[^{]*\{[^}]*break-inside:\s*avoid')
        # A photo takes at most about a third of the sheet, over the
        # screen's own caps (an embedded photo's 30rem).
        self.assertRegex(block, r'main img:not\(\.person-portrait\)\s*\{[^}]*max-height:\s*3\.3in !important')

    def test_screen_only_parts_of_a_person_page_stay_off_paper(self):
        # The "who shares records" bubbles say "click a bubble"; the family
        # group sheet and Charts links lead nowhere on paper; an empty photo
        # box is a placeholder; the build's own note means nothing to a
        # relative, and the footer line already carries the cite line's facts.
        # The cite line and the graves page's map note are off paper everywhere.
        hidden = _hidden_selectors(_print_block(STYLES.read_text(encoding='utf-8')))
        for sel in ('.swarm', '.ftree-links', '.portrait-empty', '.cite-page', '.graves-map-note',
                    '.site-footer', '.screen-only', '.elsewhere',
                    '.source-scan figcaption a[data-scan-full]', '.place-map:has(> iframe)'):
            self.assertIn(sel, hidden)
        self.assertRegex(_print_block(STYLES.read_text(encoding='utf-8')),
                         r'\.print-only-inline\s*\{[^}]*display:\s*inline')
        html = next(p for p in self._person_pages()
                    if 'class="swarm"' in p.read_text(encoding='utf-8')).read_text(encoding='utf-8')
        self.assertRegex(html, r'<div class="swarm"[^>]*>\s*<h3')     # its heading goes with it
        self.assertIn('class="ftree-links"', html)

    def test_life_at_a_glance_can_break_across_sheets(self):
        # The grid does not split across pages, so a long timeline used to
        # move whole to the next sheet and leave half a page empty.
        block = _print_block(STYLES.read_text(encoding='utf-8'))
        self.assertRegex(block, r'\.life-tl\s*\{[^}]*display:\s*block')
        # ...but each line, and each row of a place page's "Who was here"
        # chart, stays whole, a place keeps with its first line, and the
        # year scale keeps with the first row.
        self.assertRegex(block, r'ul\.tl li\s*\{[^}]*break-inside:\s*avoid')
        self.assertRegex(block, r'\.tl-place\s*\{[^}]*break-after:\s*avoid')
        self.assertRegex(block, r'\.who-row\s*\{[^}]*break-inside:\s*avoid')
        self.assertRegex(block, r'\.who-axis\s*\{[^}]*break-after:\s*avoid')

    def test_a_heading_never_ends_a_sheet(self):
        # "Files" and "Who was here, when" sat alone at the foot of a sheet.
        block = _print_block(STYLES.read_text(encoding='utf-8'))
        self.assertRegex(block, r'(^|\s)h2, h3, h4[^{]*\{[^}]*break-after:\s*avoid')

    def test_the_other_children_row_has_no_bar_tying_it_to_one_parent(self):
        # Harold's "His other children" hung under a stub bar beneath Ida,
        # reading as hers; the caption says whose they are.
        css = STYLES.read_text(encoding='utf-8')
        self.assertRegex(css, r'\.ftree-extra \.ftree-stem\s*\{[^}]*display:\s*none')
        self.assertRegex(css, r'\.ftree-extra \.ftree-kids\s*\{[^}]*border-top:\s*0')

    def test_a_wide_family_tree_is_scaled_to_the_paper(self):
        # A tree wider than the paper was cut at the right edge ("Har").
        js = (VENDOR / 'fha-site.js').read_text(encoding='utf-8')
        # The print helper's own listener is the last; the chart loader before it
        # also listens, to start the charts.
        before = js[js.rindex("'beforeprint'"):js.index("'afterprint'")]
        restore = js[js.index('function restore'):js.rindex("'beforeprint'")]
        self.assertIn(".ftree-scroll", before)
        self.assertIn('style.zoom =', before)
        self.assertIn("style.zoom = ''", restore)
        # Never below a readable size: past the floor the tree wraps instead.
        self.assertRegex(js, r'MIN_ZOOM = 0\.[89]')
        self.assertIn("classList.add('ftree-print-wrap')", before)
        css = STYLES.read_text(encoding='utf-8')
        self.assertRegex(css, r'\.ftree-print-wrap \.ftree-hg\s*\{[^}]*flex-wrap:\s*wrap')
        # Type stays full size on paper: no shrunken root.
        self.assertNotRegex(_print_block(css), r'(^|\s)html\s*\{[^}]*font-size')

    def test_a_second_beforeprint_starts_from_the_screen_state(self):
        js = (VENDOR / 'fha-site.js').read_text(encoding='utf-8')
        before = js[js.rindex("'beforeprint'"):]
        self.assertLess(before.index('restore();'), before.index("querySelectorAll('details"))
        self.assertIn("addEventListener('afterprint', restore)", js)

    def test_the_family_tree_is_not_cut_through_a_box(self):
        block = _print_block(STYLES.read_text(encoding='utf-8'))
        self.assertRegex(block, r'\.ftree-view, \.ftree-node\s*\{[^}]*break-inside:\s*avoid')
        self.assertRegex(block, r'\.ftree-scroll\s*\{[^}]*overflow:\s*visible')

    def test_a_record_scan_may_fill_the_sheet(self):
        # The 3.3in photo cap is for photos on a person or story page; a
        # record's scan is the record.
        block = _print_block(STYLES.read_text(encoding='utf-8'))
        self.assertRegex(block, r'main \.photo-frame img\s*\{[^}]*max-height:\s*8\.5in !important')
        self.assertGreater(block.index('main .scan-view img'), block.index('main img:not(.person-portrait)'))

    def test_a_turned_scan_prints_as_the_file_is(self):
        # Rotate is for reading on the screen: on paper the scan comes out
        # the way the file holds it, in its ordinary frame, never cut by the
        # turned frame the screen drew for it.
        block = re.sub(r'/\*.*?\*/', '', _print_block(STYLES.read_text(encoding='utf-8')), flags=re.S)
        self.assertRegex(block, r'\.scan-view img\s*\{[^}]*transform:\s*none !important')
        self.assertRegex(block, r'\.scan-view\.is-sideways img\s*\{[^}]*position:\s*static !important')
        self.assertRegex(block, r'\.scan-view\.is-sideways a\[data-scan-full\]\s*\{[^}]*'
                                r'aspect-ratio:\s*auto !important')

    def test_a_record_says_what_it_is_before_its_scan(self):
        # A relative held a sheet that was all scan, with the title on the
        # next one: on paper the title comes first and the scan is capped so
        # both fit on one Letter sheet.
        block = _print_block(STYLES.read_text(encoding='utf-8'))
        # Scoped to a source with a scan: a text-only source must stay a plain
        # block, or Chrome moves the whole article past the header.
        self.assertRegex(block, r'article\.source:has\(\.source-scan\)\s*\{[^}]*display:\s*flex;[^}]*flex-direction:\s*column')
        self.assertNotRegex(block, r'article\.source\s*\{[^}]*display:\s*flex')
        self.assertRegex(block, r'article\.source:has\(\.source-scan\) > h1\s*\{[^}]*order:\s*-1')
        self.assertRegex(block, r'main \.scan-view img\s*\{[^}]*max-height:\s*7in !important')
        src = (ROOT / 'tools' / 'templates' / 'source.html').read_text(encoding='utf-8')
        self.assertIn('<p class="page-kind">', src)
        self.assertRegex(src, r'\n  <h1\b')   # a direct child of the article, so `order` reaches it

    def test_the_foot_of_the_sheet_keeps_with_the_page_and_explains_dates(self):
        # A foot alone on a sheet wasted a page; the dates link cannot be
        # followed on paper, so a page that shows a marked date spells the
        # marks out, and a page of plain dates doesn't carry the legend.
        # The shared site writes its dates in words ("about 1840"), so none
        # of the example's pages needs it; the rule itself is checked on
        # pages made up for it (DatesLegendTests).
        block = _print_block(STYLES.read_text(encoding='utf-8'))
        self.assertRegex(block, r'\.print-foot\s*\{[^}]*break-before:\s*avoid')
        js = (VENDOR / 'fha-site.js').read_text(encoding='utf-8')
        self.assertIn("document.querySelector('main > .print-foot')", js)
        legend = 'class="print-only print-dates">Dates: ~ means about;'
        with_legend = without = 0
        for page in self._pages():
            html = page.read_text(encoding='utf-8')
            main = html[html.index('<main'):html.index('</main>')]
            self.assertIn('<div class="print-foot">', main, page.name)
            if legend in main:
                with_legend += 1
            else:
                without += 1
        self.assertEqual(with_legend, 0)
        self.assertGreater(without, 0)
        # The page that explains dates needs no legend at its foot.
        self.assertNotIn(legend, (self.out1 / 'dates.html').read_text(encoding='utf-8'))

    def test_printed_check_date_reads_as_words(self):
        for page in self._person_pages():
            note = re.search(r'<p class="print-only">([^<]+)</p>', page.read_text(encoding='utf-8')).group(1)
            self.assertNotRegex(note, r'checked \d{4}-\d{2}-\d{2}', page.name)

    def test_calendar_keeps_its_all_months_heading_on_paper(self):
        # The whole year prints under "All months"; without that heading the
        # list reads as more of "This month in the family", current month twice.
        block = _print_block(STYLES.read_text(encoding='utf-8'))
        hidden = [re.sub(r'\s+', ' ', s) for s in _hidden_selectors(block)]
        for sel in ('.cal-all', '.cal-all > summary', 'details.cal-all'):
            self.assertNotIn(sel, hidden)

    def test_two_builds_are_byte_identical(self):
        a = {p.relative_to(self.out1): p.read_bytes() for p in self.out1.rglob('*') if p.is_file()}
        b = {p.relative_to(self.out2): p.read_bytes() for p in self.out2.rglob('*') if p.is_file()}
        self.assertEqual(sorted(a), sorted(b))
        self.assertEqual([k for k in a if a[k] != b[k]], [])


class PrintWorkbenchTests(unittest.TestCase):
    """He prints Grandpa's page from `fha serve` to hand to a cousin: the
    paper carries no "edit", "add" or "change..." links, no "Add a
    milestone..." buttons and no "add" beside an unknown ancestor in the family chart."""

    @classmethod
    def setUpClass(cls):
        import index as index_mod
        cls._tmp = tempfile.TemporaryDirectory()
        tmp = Path(cls._tmp.name)
        root = tmp / 'archive'
        shutil.copytree(ROOT / 'example-archive', root,
                        ignore=shutil.ignore_patterns('generated', '.cache'))
        quiet = dict(stdout=io.StringIO(), stderr=io.StringIO())
        with contextlib.redirect_stdout(quiet['stdout']), contextlib.redirect_stderr(quiet['stderr']):
            index_mod.build_index(root, {})
            cls.out = tmp / 'wb'
            cls.res = site.run_site(root, cls.out, linked=True, workbench=True,
                                    workbench_context={'port': 8765, 'csrf_token': '0' * 32,
                                                       'review_count': 0, 'inbox_count': 0})
        cls.hidden = _hidden_selectors(_print_block(STYLES.read_text(encoding='utf-8')))

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_edit_controls_are_hidden_on_paper(self):
        self.assertEqual(self.res['status'], 'ok', self.res['messages'])
        for sel in ('[data-wb-open]:not(.ped-empty)', '[data-wb-open-file]', '.wb-record', '.wb-pointer',
                    '.wb-fill', '.wb-fill-note', '[data-wb-open] + .wb-later', '.wb-add-hint'):
            self.assertIn(sel, self.hidden)

    def test_every_edit_control_is_one_the_print_rules_reach(self):
        # A control the rules above do not reach would still print. The only
        # data-wb-open element left on paper is the empty ancestor card, and
        # its "add" words sit in .wb-add-hint so only "Unknown" prints.
        pages = sorted(self.out.rglob('*.html'))
        self.assertGreater(len(pages), 5)
        for page in pages:
            html = page.read_text(encoding='utf-8')
            for tag in re.findall(r'<[a-z]+\b[^>]*\bdata-wb-open=[^>]*>', html):
                if 'ped-empty' in tag:
                    continue
                self.assertRegex(tag, r'^<(a|button)\b', (page.name, tag))
            self.assertNotIn('Unknown &mdash; add', html, page.name)
            for card in re.findall(r'<div [^>]*class="ped-node ped-empty"[^>]*data-wb-open[^>]*>.*?</div>',
                                   html, re.S):
                self.assertIn('class="wb-add-hint"', card, page.name)


if __name__ == '__main__':
    unittest.main()
