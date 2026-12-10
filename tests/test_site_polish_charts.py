"""
test_site_polish_charts.py: the site audit's polish findings on the event,
story, family sheet, tag, charts and related pages.

What a relative gets:
- An event's "What the records say" reads as one plain sentence per record,
  with no archive type word and no date or place said twice.
- A guest list with few relatives names the tie under the name, not in a
  column that is mostly empty.
- The family sheet names each child's husband or wife once, with a link to
  their own family sheet beside the name.
- A tag page lists people the way the People page does, with plain years.
- The Descendants chart shows a child's other parent even when no marriage
  is recorded, drawn without "m.".
- Chart names are never smaller than about 12px: a big chart opens at a
  readable size and pans; Fit still shows it whole. On a phone the fan opens
  at 4 generations.
- Chart years read "1849 to 1904" and "born about 1840", the related page
  says "4th great-grandson", and a saved chart carries its title.
- A story's sources are the same rows as an event's, and print cleanly.
"""

import contextlib
import importlib.util
import io
import json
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

_spec = importlib.util.spec_from_file_location('fha_site_polish_charts', ROOT / 'tools' / 'site.py')
site = importlib.util.module_from_spec(_spec)
sys.modules['fha_site_polish_charts'] = site
_spec.loader.exec_module(site)

from test_site_event_story_family_fixes import CHROME, measure  # noqa: E402

VENDOR = ROOT / 'tools' / 'templates' / 'vendor'
CHARTS_JS = VENDOR / 'fha-charts.js'
RELATE_JS = VENDOR / 'fha-relate.js'
CSS = ROOT / 'design' / 'styles.css'
HAS_NODE = shutil.which('node') is not None

THOMAS = 'p-de957bcda1'
CHARLEY = 'p-ajnng40q36'
BRADFORD = 'p-2b3c4d5e6f'
WEDDING = 'e-5h4rq3mh5j'
STRANGERS = 'e-str4ng3r01'
FAMILY = 'families/p-cd795c61e0_p-de957bcda1.html'
STORY = 'stories/how-the-hartleys-came-to-fairview.html'


def node(js_file: Path, script: str) -> object:
    """Run `script` in node with `js_file` loaded as `M`; it answers with
    `out(value)`."""
    prelude = ("const M = require(process.argv[1]);"
               "const out = v => process.stdout.write(JSON.stringify(v));")
    r = subprocess.run(['node', '-e', prelude + script, str(js_file)],
                       capture_output=True, text=True, encoding='utf-8')
    if r.returncode:
        raise AssertionError(r.stderr)
    return json.loads(r.stdout)


class _Site(unittest.TestCase):
    """The example archive plus one event whose guests are mostly not the
    subject's family, built to a temporary folder."""

    out: Path

    @classmethod
    def setUpClass(cls):
        import index as index_mod
        cls._tmp = tempfile.TemporaryDirectory()
        tmp = Path(cls._tmp.name)
        root = tmp / 'archive'
        shutil.copytree(ROOT / 'example-archive', root, ignore=shutil.ignore_patterns('generated', '.cache'))
        # Twelve lodge brothers with no family on file, and Thomas.
        brothers = [f'p-b0b0b0{n:04d}' for n in range(12)]
        for n, pid in enumerate(brothers):
            (root / 'people' / 'connections' / f'brother__lodge{n}_{pid}.md').write_text(
                f'---\nid: {pid}\naliases: [{pid}, Lodge Brother {n}]\nname: Lodge Brother {n}\nsex: M\n'
                f'living: false\nbirth: 1840\ndeath: 1900\ncreated: 2026-12-09\ntier: curated\n---\n\n'
                f'# Lodge Brother {n}\n',
                encoding='utf-8', newline='')
        guests = ''.join(f'  - "[[{p}|Guest]]"\n' for p in brothers + [THOMAS])
        (root / 'events' / f'lodge-dinner_{STRANGERS}.md').write_text(
            f'---\nid: {STRANGERS}\naliases:\n  - {STRANGERS}\ntitle: Lodge dinner\nkind: gathering\n'
            f'date: 1899-06\nplace: "[[l-7c1a9f4e22|Fairview]]"\nsubjects:\n  - "[[{CHARLEY}|Subject]]"\n'
            f'people:\n{guests}claims:\n  - "[[c-60730c8524]]"\ncreated: 2026-12-09\n---\n\n## Story\nA dinner.\n',
            encoding='utf-8', newline='')
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            index_mod.build_index(root, {})
            cls.out = tmp / 'site'
            site.run_site(root, cls.out, linked=False)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def page(self, rel: str) -> str:
        return (self.out / rel).read_text(encoding='utf-8')


class EventPageTests(_Site):

    def _records(self) -> str:
        page = self.page(f'events/{WEDDING}.html')
        return page.split('id="what-the-records-say"', 1)[1].split('</section>', 1)[0]

    def test_a_record_reads_as_one_plain_sentence(self):
        rows = re.findall(r'<li>(.*?)</li>', self._records(), re.S)
        self.assertTrue(rows)
        for row in rows:
            text = re.sub(r'<sup.*?</sup>', '', row, flags=re.S)
            text = re.sub(r'<[^>]+>', '', text)
            self.assertNotRegex(text, r'(?i)\bmarriage:', 'no archive type word')
            self.assertNotIn('Feb/Mar', text, 'the date is said once, in words')
            self.assertEqual(text.count('Fairview'), 1, text)

    def test_a_mostly_empty_relationship_column_becomes_a_line_under_the_name(self):
        page = self.page(f'events/{STRANGERS}.html')
        self.assertIn('event-people no-kin', page)
        self.assertNotIn('<th>Relationship</th>', page)

    def test_a_guest_list_of_relatives_keeps_its_relationship_column(self):
        # The test event's guests are mostly Hartleys: a page whose subject
        # is their own kin keeps the column.
        self.assertNotIn('no-kin', self.page(f'events/{WEDDING}.html'))


class FamilySheetTests(_Site):

    def test_a_childs_spouse_is_named_once_with_their_family_sheet_beside(self):
        page = self.page(FAMILY)
        table = page.split('class="claims family-children', 1)[1].split('</table>', 1)[0]
        calvin = table.split('Calvin George Hartley', 1)[1].split('</tr>', 1)[0]
        self.assertEqual(calvin.count('>Harriet Frances Webb<'), 1, 'named once on the page')
        self.assertIn('class="fgs-down"', calvin)
        self.assertIn('Family sheet', calvin)
        self.assertNotIn('Their family', table)

    def test_the_family_sheet_link_does_not_print(self):
        self.assertRegex(CSS.read_text(encoding='utf-8'), r'@media print \{ a\.fgs-down \{ display: none; \} \}')


class TagPageTests(_Site):

    def test_a_tag_page_uses_the_shared_person_rows_and_header(self):
        page = self.page('tags/freemason.html')
        main = page.split('<main', 1)[1].split('</main>', 1)[0]
        self.assertIn('class="prow"', main)
        crumbs = main.split('<nav class="crumbs"', 1)[1].split('</nav>', 1)[0]
        self.assertIn('href="../people.html">People</a>', crumbs)
        self.assertIn('page-person.svg', main.split('</h1>', 1)[0])
        self.assertIn('are marked', main)
        self.assertNotIn('carry this tag', main)
        self.assertNotIn('b. abt.', main)
        self.assertIn('born about 1840', main)


class StoryPageTests(_Site):

    def test_a_storys_sources_are_record_rows(self):
        page = self.page(STORY)
        self.assertIn('<li class="rrow" id="fn-1">', page)

    def test_a_story_prints_its_panel_first_and_its_pictures_small(self):
        css = CSS.read_text(encoding='utf-8')
        self.assertRegex(css, r'\.story-pcards \.pcard-pic\s*\{\s*max-height: 2\.4in')


class WordsTests(unittest.TestCase):

    def test_chart_years_read_in_words(self):
        words = site._chart_years_words
        self.assertEqual(words('1849–1904'), '1849 to 1904')
        self.assertEqual(words('b. abt. 1840'), 'born about 1840')
        self.assertEqual(words('d. bef. 1920'), 'died before 1920')
        self.assertEqual(words('abt. 1850–bef. 1920'), 'about 1850 to before 1920')

    def test_long_greats_are_counted(self):
        greats = site._counted_greats
        self.assertEqual(greats('great-great-grandson'), 'great-great-grandson')
        self.assertEqual(greats('great-great-great-grandson'), '3rd great-grandson')
        self.assertEqual(greats('great-great-great-great-grandfather'), '4th great-grandfather')


@unittest.skipUnless(HAS_NODE, 'node is not installed')
class ChartScriptTests(unittest.TestCase):

    def test_chart_years_read_in_words(self):
        got = node(CHARTS_JS, "out(['1849–1904', 'b. abt. 1840', 'abt. 1850–bef. 1920'].map(M.wordYears));")
        self.assertEqual(got, ['1849 to 1904', 'born about 1840', 'about 1850 to before 1920'])

    def test_the_related_page_counts_long_greats(self):
        got = node(RELATE_JS, "out([M.countedGreats('her great-great-great-great-grandson'),"
                              " M.countedGreats('his great-great-grandfather')]);")
        self.assertEqual(got, ['her 4th great-grandson', 'his great-great-grandfather'])

    def test_a_child_by_a_partner_never_married_shows_both_parents(self):
        rows = node(CHARTS_JS, """
            const data = {people: {
              a: {n: 'Josiah', sp: [['w', '1872', '']], b: 1845},
              r: {n: 'Ruth'}, w: {n: 'Anna'},
              k1: {n: 'Amos', p: [['a', '', '', ''], ['r', '', '', '']], b: 1866},
              k2: {n: 'Henry', p: [['a', '', '', ''], ['w', '', '', '']], b: 1874},
              k3: {n: 'Lone', p: [['a', '', '', '']], b: 1880}}};
            const s = {root: 'a', gen: 4, dates: true, hide: false};
            out(M.descendantRows(data, s).map(r => [r.kind, r.key, r.year || '', !!r.unwed]));""")
        self.assertEqual(rows, [
            ['person', 'a', '', False], ['person', 'k3', '', False],
            ['wed', 'r', '', True], ['person', 'k1', '', False],
            ['wed', 'w', '1872', False], ['person', 'k2', '', False]])

    def test_a_chart_opens_with_names_at_least_12px(self):
        got = node(CHARTS_JS, """out([M.MIN_NAME_PX, M.zoomScale(2000, 1000, 12, 0),
            M.zoomScale(500, 1000, 12, 0), M.zoomScale(2000, 1000, 12, 'fit'), M.zoomScale(2000, 1000, 12, 0.7)]);""")
        self.assertEqual(got[0], 12)
        self.assertEqual(got[1], 1, 'a wide chart opens at full size and pans')
        self.assertEqual(got[2], 1.4)
        self.assertEqual(got[3], 0.5, 'Fit still shows it whole')
        self.assertEqual(got[4], 0.7, 'a chosen zoom stands')

    def test_a_phone_fan_opens_at_four_generations(self):
        got = node(CHARTS_JS, "out([M.fanGen('fan', 6, true), M.fanGen('fan', 6, false),"
                              " M.fanGen('pedigree', 6, true), M.fanGen('fan', 3, true)]);")
        self.assertEqual(got, [4, 6, 6, 3])


@unittest.skipUnless(CHROME, 'Chrome is not installed')
class ChartsInChromeTests(_Site):

    NAME_PX = '''
        var svg = d.querySelector('[data-chart-body] svg');
        var vb = svg.getAttribute('viewBox').split(/\\s+/).map(Number);
        var scale = svg.getBoundingClientRect().width / vb[2];
        var least = 99;
        svg.querySelectorAll('text').forEach(function (t) {
          if (/chart-years|chart-caption|chart-mark/.test(t.getAttribute('class') || '')) return;
          if (!t.textContent.trim() || !/[A-Za-z]{2}/.test(t.textContent)) return;
          var fs = parseFloat(t.getAttribute('font-size') || w.getComputedStyle(t).fontSize);
          least = Math.min(least, fs * scale);
        });
    '''

    def test_names_open_at_12px_and_fit_shows_the_whole_chart(self):
        for kind in ('pedigree', 'fan'):
            with self.subTest(kind=kind):
                got = measure(self.out, f'charts.html#start={BRADFORD}&type={kind}&gen=6', self.NAME_PX + '''
                    var opened = least;
                    d.querySelector('[data-chart-zoom="fit"]').click();
                    var room = d.querySelector('[data-chart-body]').clientWidth;
                    return {opened: opened, fit: d.querySelector('[data-chart-body] svg').getBoundingClientRect().width, room: room};
                ''', width=1440)
                self.assertGreaterEqual(got['opened'], 11.9)
                self.assertLessEqual(got['fit'], got['room'] + 1)

    def test_a_phone_fan_opens_at_four_generations(self):
        got = measure(self.out, f'charts.html#start={BRADFORD}&type=fan', self.NAME_PX + '''
            return {gen: d.querySelector('[data-chart-gen]').value, least: least};
        ''', width=390)
        self.assertEqual(got['gen'], '4')
        self.assertGreaterEqual(got['least'], 11.9)

    def test_a_saved_chart_carries_its_title_and_the_site_font(self):
        got = measure(self.out, f'charts.html#start={THOMAS}&type=pedigree', '''
            var svg = d.querySelector('[data-chart-body] svg');
            return w.FhaSaveChart.svgFor(svg.getAttribute('data-fha-chart'), ['Ancestors of Thomas', 'From the archive.']);
        ''')
        self.assertIn('Ancestors of Thomas', got)
        self.assertIn('From the archive.', got)
        self.assertNotIn('Georgia', got)

    def test_the_charts_page_passes_its_title_to_the_save(self):
        js = CHARTS_JS.read_text(encoding='utf-8')
        self.assertRegex(js, r'var caption = \[chartTitle\(data, state\)')


class PrintAndStripRulesTests(unittest.TestCase):

    def setUp(self):
        self.css = CSS.read_text(encoding='utf-8')

    def test_the_photo_strip_keeps_one_row_on_screen(self):
        self.assertRegex(self.css, r'ul\.pcards\.pcards-strip \{ flex-wrap: nowrap; overflow-x: auto;')

    def test_the_more_photos_links_do_not_print(self):
        self.assertRegex(self.css, r'ul\.pcards\.pcards-strip > li:has\(> \.pcard\.is-words\) \{ display: none; \}')

    def test_a_printed_chart_says_where_it_came_from_once(self):
        self.assertIn('.charts-page .print-only { display: none !important; }', self.css)


if __name__ == '__main__':
    unittest.main()
