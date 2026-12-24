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
- Chart names open at 14px or more: a big chart opens at a readable size
  and is dragged; Fit still shows it whole. On a phone every chart opens
  at 3 generations.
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
import math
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
from example_site import example_copy, quick_build  # noqa: E402
from _cdp import PAGE_READY, Cdp  # noqa: E402  (one Chrome for the whole run)

# The charts page has drawn its chart (`d` is the page's document).
CHART_READY = "!!d.querySelector('[data-chart-body] svg')"


def print_pdf(url: str, ready: str = 'true') -> bytes:
    """`url` printed by a tab of the run's one Chrome once its own scripts
    have run (PAGE_READY) and `ready` (over `w` and `d`, the page's window
    and document) is true: no fixed wait."""
    cdp = Cdp(CHROME, shared=True)
    try:
        cdp.open(url)
        cdp.wait_for(f'(function (w, d) {{ return {PAGE_READY} && !!({ready}); }})(window, document)', 60,
                     'the page to be ready to print')
        return cdp.pdf()
    finally:
        cdp.close()

_BUILT: dict[str, Path] = {}   # the one edited site of this run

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
DIFFERS = 's-d1ffe40002'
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
        # One site for the whole run: every class here reads it and none writes.
        if 'out' not in _BUILT:
            _BUILT['out'] = cls._make()
        cls.out = _BUILT['out']

    @classmethod
    def _make(cls) -> Path:
        """A copy of the shared example site, the edits below, and the quick build."""
        root, out = example_copy(site)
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
        # Four generations of Hartleys above Caleb, so Thomas has a
        # great-great-great-grandfather.
        line = ['p-075114a0f8'] + [f'p-a0a0a0{n:04d}' for n in range(4)]
        claims = ''
        for n, pid in enumerate(line[1:]):
            (root / 'people' / 'connections' / f'hartley__elder{n}_{pid}.md').write_text(
                f'---\nid: {pid}\naliases: [{pid}, Elder Hartley {n}]\nname: Elder Hartley {n}\nsex: M\n'
                f'living: false\nbirth: {1780 - 30 * n}\ndeath: {1850 - 30 * n}\ncreated: 2026-12-09\ntier: curated\n'
                f'---\n\n# Elder Hartley {n}\n', encoding='utf-8', newline='')
            claims += (f'- value: {line[n]} is a child of {pid}\n  id: c-a0a0a0{n:04d}\n  type: relationship\n'
                       f'  persons:\n    - "[[{line[n]}|Child]]"\n    - "[[{pid}|Elder Hartley {n}]]"\n'
                       f'  status: accepted\n  reviewed: 2026-12-09\n  reviewed_by: human\n  confidence: high\n'
                       f'  subtype: biological\n  roles:\n    child: {line[n]}\n    parent: [{pid}]\n'
                       f'  information: primary\n  evidence: direct\n')
        (root / 'sources' / 'other' / 'elder-hartleys_s-a0a0a00001.md').write_text(
            '---\nid: s-a0a0a00001\naliases: [s-a0a0a00001]\ntitle: Hartley family Bible\nsource_type: other\n'
            'source_class: original\ncitation: Test record.\ncreated: 2026-12-09\n---\n\n## Claims\n\n```yaml\n'
            + claims + '```\n', encoding='utf-8', newline='')
        # Two records give Lodge Brother 0 different births; the second, a
        # newspaper, differs from his page. The story, the lodge dinner and
        # Fairview all cite it, though none of them is about his birth.
        def birth(sid, cid, date, title, stype, info):
            (root / 'sources' / 'other' / f'brother-birth_{sid}.md').write_text(
                f'---\nid: {sid}\naliases: [{sid}]\ntitle: {title}\nsource_type: {stype}\n'
                f'source_class: original\ncitation: Test record.\ncreated: 2026-12-09\n---\n\n## Claims\n\n```yaml\n'
                f'- value: Lodge Brother 0 born\n  id: {cid}\n  type: birth\n  date: {date}\n'
                f'  place: "[[l-7c1a9f4e22|Fairview]]"\n'
                f'  persons:\n    - "[[{brothers[0]}|Lodge Brother 0]]"\n  status: accepted\n'
                f'  reviewed: 2026-12-09\n  reviewed_by: human\n  confidence: {"high" if info == "primary" else "low"}\n'
                f'  roles:\n    child: {brothers[0]}\n  information: {info}\n  evidence: direct\n```\n',
                encoding='utf-8', newline='')
        birth('s-d1ffe40001', 'c-d1ffe40001', '1840-03-03', 'Birth register', 'vital', 'primary')
        birth(DIFFERS, 'c-d1ffe40002', '1835', 'Lodge notes', 'other', 'secondary')
        # Two brothers with the same job, each in a record that opens with
        # his name and the archive's type word.
        jobs = ''.join(
            f'- value: "Lodge Brother {n} - occupation: bookkeeper, Plains Junction Railroad"\n'
            f'  id: c-j0b0000{n:03d}\n  type: occupation\n  date: 1899\n'
            f'  persons:\n    - "[[{brothers[n]}|Lodge Brother {n}]]"\n  status: accepted\n'
            f'  reviewed: 2026-12-09\n  reviewed_by: human\n  confidence: high\n'
            f'  information: primary\n  evidence: direct\n' for n in (1, 2)) + (
            f'- value: Fairview Cemetery\n  id: c-j0b0000003\n  type: burial\n  date: 1900\n'
            f'  persons:\n    - "[[{brothers[4]}|Lodge Brother 4]]"\n  status: accepted\n'
            f'  reviewed: 2026-12-09\n  reviewed_by: human\n  confidence: high\n'
            f'  roles:\n    deceased: {brothers[4]}\n  information: primary\n  evidence: direct\n')
        (root / 'sources' / 'other' / 'lodge-jobs_s-j0b0000001.md').write_text(
            '---\nid: s-j0b0000001\naliases: [s-j0b0000001]\ntitle: Railroad payroll\nsource_type: other\n'
            'source_class: original\ncitation: Test record.\ncreated: 2026-12-09\n---\n\n## Claims\n\n```yaml\n'
            + jobs + '```\n', encoding='utf-8', newline='')
        ev = root / 'events' / f'lodge-dinner_{STRANGERS}.md'
        ev.write_text(ev.read_text(encoding='utf-8').replace(
            '  - "[[c-60730c8524]]"\n', '  - "[[c-60730c8524]]"\n  - "[[c-d1ffe40002]]"\n'
            '  - "[[c-j0b0000001]]"\n  - "[[c-j0b0000002]]"\n  - "[[c-j0b0000003]]"\n'),
            encoding='utf-8', newline='')
        # A long story naming fourteen people, with three figures.
        named = ''.join(f'  - "[[{p}|Someone]]"\n' for p in brothers + [THOMAS, 'p-cd795c61e0'])
        paras = '\n\n'.join(f'Paragraph {n}. ' + 'The lodge met on the first Monday of the month above the bank. ' * 8
                            for n in range(24))
        fig = '\n\n![[s-a4pr5tpsmt|Thomas Edward Hartley, about 1895]]\n\n'
        (root / 'notes' / 'narratives' / 'the-lodge-years.md').write_text(
            f'---\ntitle: The lodge years\nsummary: Thomas and the men of the Fairview lodge.\nauthor: Alex Bradford\n'
            f'date: 1880/1900\nshare: true\npeople:\n{named}created: 2026-12-09\n---\n\n# The lodge years\n\n'
            f'StoryStartsHere. The lodge kept its own notes [[{DIFFERS}]]. {paras[:4000]}{fig}{paras[4000:9000]}{fig}{paras[9000:]}{fig}', encoding='utf-8', newline='')
        quick_build(site, root, out)
        return out

    def page(self, rel: str) -> str:
        return (self.out / rel).read_text(encoding='utf-8')


class EventPageTests(_Site):

    def _records(self) -> str:
        page = self.page(f'events/{WEDDING}.html')
        return page.split('id="what-the-records-say"', 1)[1].split('</section>', 1)[0]

    def test_a_record_about_one_guest_still_says_whose_it_is(self):
        # Two brothers held the same job; each line names its own man,
        # linked to his page, and not the archive's "- occupation:".
        page = self.page(f'events/{STRANGERS}.html')
        said = page.split('id="what-the-records-say"', 1)[1].split('</section>', 1)[0]
        rows = [re.sub(r'<sup.*?</sup>', '', r, flags=re.S) for r in re.findall(r'<li>(.*?)</li>', said, re.S)]
        for n in (1, 2):
            with self.subTest(brother=n):
                row = next(r for r in rows if 'Plains Junction' in r and f'Lodge Brother {n}' in r)
                self.assertRegex(row, rf'<a href="[^"]*p-b0b0b0000{n}\.html">Lodge Brother {n}</a>')
                self.assertNotIn(' - occupation:', re.sub(r'<[^>]+>', '', row))
                self.assertIn('bookkeeper, Plains Junction Railroad', row)

    def test_a_record_whose_words_do_not_say_its_kind_keeps_it(self):
        # A burial record that gives only the cemetery says it is a burial;
        # a wedding record that says "married" needs no "Marriage:".
        page = self.page(f'events/{STRANGERS}.html')
        said = page.split('id="what-the-records-say"', 1)[1].split('</section>', 1)[0]
        rows = [re.sub(r'<[^>]+>', '', re.sub(r'<sup.*?</sup>', '', r, flags=re.S))
                for r in re.findall(r'<li>(.*?)</li>', said, re.S)]
        self.assertIn('Burial: Fairview Cemetery', next(r for r in rows if 'Cemetery' in r))
        wed = next(r for r in rows if 'married' in r)
        self.assertNotIn('Marriage:', wed)

    def test_a_record_reads_as_one_plain_sentence(self):
        rows = re.findall(r'<li>(.*?)</li>', self._records(), re.S)
        self.assertTrue(rows)
        for row in rows:
            text = re.sub(r'<sup.*?</sup>', '', row, flags=re.S)
            text = re.sub(r'<[^>]+>', '', text)
            self.assertNotRegex(text, r'(?i)\bmarriage:', 'no archive type word')
            self.assertNotIn('Feb/Mar', text, 'the date is said once, in words')
            self.assertEqual(text.count('Fairview'), 1, text)

    def test_a_burial_says_its_date_once(self):
        page = self.page('events/e-p2kzccfeth.html')
        records = page.split('id="what-the-records-say"', 1)[1].split('</section>', 1)[0]
        rows = re.findall(r'<li>(.*?)</li>', records, re.S)
        self.assertTrue(rows)
        for row in rows:
            text = re.sub(r'<[^>]+>', '', re.sub(r'<sup.*?</sup>', '', row, flags=re.S))
            self.assertEqual(text.count('9 November 2015'), 1, text)
            self.assertNotIn('burial:', text.lower())

    def test_no_guest_list_has_a_relationship_column(self):
        # How a guest is related to the home person is the relationship
        # page's answer, whether the guests are strangers or Hartleys.
        for eid in (STRANGERS, WEDDING):
            page = self.page(f'events/{eid}.html')
            self.assertNotIn('<th>Relationship</th>', page)
            self.assertNotIn('ep-kin', page)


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
        self.assertIn('about 1840', main)
        thomas = main.split('Thomas Edward Hartley</a>', 1)[1].split('</li>', 1)[0]
        self.assertEqual(re.sub(r'<[^>]+>', ' ', thomas).count('born'), 1, 'born is said once')


class CountedGreatsTests(_Site):

    def test_a_far_ancestor_is_a_3rd_great_grandfather_on_the_relationship_page(self):
        # Only the relationship page says how someone is related to the home
        # person; its list for a reader without script counts the greats.
        related = self.page('related.html')
        row = related[related.index('Elder Hartley 3</a>'):]
        self.assertIn('3rd great-grandfather', row[:row.index('</li>')])
        self.assertNotIn('great-great-great', related)


class StoryPageTests(_Site):

    def test_a_storys_sources_are_record_rows(self):
        page = self.page(STORY)
        self.assertIn('<li class="rrow" id="fn-1">', page)

    @unittest.skipUnless(CHROME and importlib.util.find_spec('pypdf'), 'Chrome or pypdf is not installed')
    def test_a_long_story_starts_on_its_first_sheet(self):
        # The panel of fourteen people and the story share sheet 1: the
        # story's first words are on it, not on a later sheet.
        import pypdf
        pdf = print_pdf((self.out / 'stories' / 'the-lodge-years.html').as_uri())
        first = pypdf.PdfReader(io.BytesIO(pdf)).pages[0].extract_text()
        self.assertIn('Lodge Brother', first)
        self.assertIn('StoryStartsHere', first)

    def test_a_story_prints_its_panel_first_and_its_pictures_small(self):
        css = CSS.read_text(encoding='utf-8')
        self.assertRegex(css, r'\.story-pcards \.pcard-pic\s*\{\s*max-height: 2\.4in')


class DiffersBadgeTests(_Site):
    """A record whose fact differs from a person's page is flagged where that
    person's facts are: on their page and in the Sources list. A story, an
    event or a place page that cites it for something else does not say it
    differs "from this page"."""

    def _row(self, rel: str) -> str:
        page = self.page(rel)
        at = page.index(f'{DIFFERS}.html">')
        return page[page.rindex('<li', 0, at):page.index('</li>', at)]

    def test_the_sources_list_and_his_page_flag_it(self):
        self.assertIn('rrow-differ', self._row('sources.html'))
        self.assertIn('differs from what this page says', self._row('persons/p-b0b0b00000.html'))

    def test_a_story_event_or_place_citing_it_does_not(self):
        for rel in ('stories/the-lodge-years.html', f'events/{STRANGERS}.html', 'places/l-7c1a9f4e22.html'):
            with self.subTest(rel):
                row = self._row(rel)
                self.assertIn('rrow-num', row)
                self.assertNotIn('rrow-differ', row)
                self.assertNotIn('this page', row)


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

    def test_an_adopted_child_hangs_under_the_adoptive_couple(self):
        # Both birth parents and both adoptive parents are recorded, and the
        # adoptive parents' marriage is not. From the adoptive father the
        # child sits under him and the adoptive mother, never his birth
        # father, and the adoptive mother is not left out.
        rows = node(CHARTS_JS, """
            const data = {people: {
              af: {n: 'Adoptive father'}, am: {n: 'Adoptive mother'},
              bf: {n: 'Birth father'}, bm: {n: 'Birth mother'},
              k: {n: 'Child', p: [['bf', '', '', ''], ['bm', '', '', ''],
                                  ['af', 'adopted', '', ''], ['am', 'adopted', '', '']], b: 1900}}};
            const s = {root: 'af', gen: 4, dates: true, hide: false};
            out(M.descendantRows(data, s).map(r => [r.kind, r.key, r.beside ? r.beside.key : null]));""")
        self.assertEqual(rows, [['person', 'af', 'am'], ['person', 'k', None]])

    def test_a_co_parent_on_weak_proof_is_drawn_faded(self):
        # The father's tie to the child is firm; the mother's rests on a
        # family story. Her box and the couple's line are faded, and the key
        # says what faded means.
        got = node(CHARTS_JS, """
            const data = {start: 'a', people: {
              a: {n: 'Josiah', s: 'm'}, r: {n: 'Ruth', s: 'f'},
              k: {n: 'Amos', p: [['a', '', '', 'm'], ['r', '', 'w', 'f']], b: 1866}}};
            const d = M.draw(data, {root: 'a', type: 'descendants', gen: 4, dates: true, hide: false});
            out({svg: d.svg, weak: d.marks.weak});""")
        ruth = re.search(r'<g [^>]*>(?:(?!</g>).)*?Ruth', got['svg'], re.S).group(0)
        self.assertIn('chart-weak', ruth.split('>', 1)[0])
        self.assertRegex(got['svg'], r'class="chart-marriage[^"]*chart-line-weak')
        self.assertTrue(got['weak'])

    def test_two_co_parents_of_one_kind_draw_no_couple(self):
        # Two adoptive mothers recorded beside the adoptive father: the ties
        # do not say which is his partner, so the child hangs from him alone.
        rows = node(CHARTS_JS, """
            const data = {people: {
              af: {n: 'Father'}, m1: {n: 'One'}, m2: {n: 'Two'},
              k: {n: 'Child', p: [['af', 'adopted', '', ''], ['m1', 'adopted', '', ''],
                                  ['m2', 'adopted', '', '']], b: 1900}}};
            const s = {root: 'af', gen: 4, dates: true, hide: false};
            out(M.descendantRows(data, s).map(r => [r.kind, r.key, r.beside ? r.beside.key : null]));""")
        self.assertEqual(rows, [['person', 'af', None], ['person', 'k', None]])

    def test_the_family_sheets_name_the_couples_the_chart_draws(self):
        # The family group pages (#751) read the chart's own rule for a
        # couple never recorded married: from every start, the chart's
        # unmarried couples are exactly the ones `_chart_unwed_unions` names.
        people = {
            'a': {'n': 'Josiah', 'sp': [['w', '1872', '']]}, 'r': {'n': 'Ruth'},
            'w': {'n': 'Anna', 'sp': [['a', '1872', '']]}, 's': {'n': 'Step'}, 'af': {'n': 'Adoptive'},
            'm1': {'n': 'One'}, 'm2': {'n': 'Two'}, 'x1': {'pv': 1},
            'k1': {'n': 'Amos', 'p': [['a', '', ''], ['r', '', '']], 'b': 1866},
            'k2': {'n': 'Henry', 'p': [['a', '', ''], ['w', '', '']], 'b': 1874},
            'k3': {'n': 'Lone', 'p': [['a', '', ''], ['s', 'step', '']], 'b': 1880},
            'k4': {'n': 'Adopted', 'p': [['af', 'adoptive', ''], ['m1', 'adoptive', ''],
                                        ['m2', 'adoptive', '']], 'b': 1890},
            'k5': {'n': 'Mixed', 'p': [['r', '', ''], ['m1', 'adoptive', '']], 'b': 1891},
            'k6': {'n': 'Hidden', 'p': [['m2', '', ''], ['x1', '', '']], 'b': 1892},
            'f1': {'n': 'Foster one'}, 'f2': {'n': 'Foster two'},
            'k7': {'n': 'Fostered', 'p': [['f1', 'foster', ''], ['f2', 'foster', '']], 'b': 1893},
            'g1': {'n': 'Guardian'}, 'k8': {'n': 'Ward', 'p': [['f1', 'guardian', ''],
                                                              ['g1', 'guardian', '']], 'b': 1894},
            'k9': {'n': 'Kept home', 'p': [['g1', '', ''], ['w', '', '']], 'pv': 1},
        }
        js = node(CHARTS_JS, f"""
            const data = {{people: {json.dumps(people)}}};
            const got = {{}};
            Object.keys(data.people).sort().forEach(function (root) {{
              got[root] = M.descendantRows(data, {{root: root, gen: 2, dates: true, hide: false}})
                .filter(r => r.kind === 'wed' && r.unwed || r.beside && r.beside.unwed)
                .map(r => r.kind === 'wed' ? r.key : r.beside.key).sort();
            }});
            out(got);""")
        kids: dict = {}
        for key in sorted(people):
            for t in people[key].get('p') or []:
                kids.setdefault(t[0], []).append(key)
        py = {root: sorted(site._chart_unwed_unions(people, root, kids.get(root, [])))
              for root in sorted(people)}
        self.assertEqual(py, js)
        self.assertEqual(py['a'], ['r'])
        self.assertEqual(py['m2'], ['x1'])
        self.assertEqual(py['f1'], ['f2', 'g1'])
        # The pages are the chart's couples less those with no child the
        # page can show by birth or adoption: the foster and guardian
        # couples and the one whose only child is a Private card.
        sheets = {root: sorted(o for o, cs in site._chart_unwed_unions(
                      people, root, kids.get(root, [])).items()
                      if any(site._unwed_sheet_child(people, c, root, o) for c in cs))
                  for root in sorted(people)}
        self.assertEqual(sheets['a'], ['r'])
        for root in ('f1', 'f2', 'g1', 'w'):
            self.assertEqual(sheets[root], [], root)
        self.assertEqual(py['g1'], ['f1', 'w'])

    def test_an_about_marriage_year_still_orders_the_families(self):
        # The first family's child was born in 1866; the marriage is dated
        # "abt. 1872", so the unmarried couple comes first.
        rows = node(CHARTS_JS, """
            const data = {people: {
              a: {n: 'Josiah', sp: [['w', 'abt. 1872', '']], b: 1845},
              r: {n: 'Ruth'}, w: {n: 'Anna'},
              k1: {n: 'Amos', p: [['a', '', '', ''], ['r', '', '', '']], b: 1866},
              k2: {n: 'Henry', p: [['a', '', '', ''], ['w', '', '', '']], b: 1874}}};
            const s = {root: 'a', gen: 4, dates: true, hide: false};
            out(M.descendantRows(data, s).map(r => [r.kind, r.key, r.beside ? r.beside.key : r.year || '']));""")
        self.assertEqual(rows, [['person', 'a', 'r'], ['person', 'k1', ''],
                                ['wed', 'w', 'abt. 1872'], ['person', 'k2', '']])

    def test_a_phone_opens_every_chart_at_three_generations(self):
        # So the person it starts from and both parents are on the first
        # screen; a wide screen keeps the site's own number.
        got = node(CHARTS_JS, "out([M.fanGen('fan', 6, true), M.fanGen('fan', 6, false),"
                              " M.fanGen('pedigree', 6, true), M.fanGen('fan', 3, true),"
                              " M.fanGen('pedigree', 6, false), M.fanGen('descendants', 6, true)]);")
        self.assertEqual(got, [3, 6, 3, 3, 6, 3])
        # The reader's own choice holds on a phone too.
        got = node(CHARTS_JS, "out(['#type=fan', '#type=fan&gen=4'].map("
                              "h => M.initialState({people: {}, generations: 5}, h, true).gen));")
        self.assertEqual(got, [3, 4])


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

    def test_names_open_at_14px_and_fit_shows_the_whole_chart(self):
        for kind in ('pedigree', 'fan'):
            with self.subTest(kind=kind):
                got = measure(self.out, f'charts.html#start={BRADFORD}&type={kind}&gen=6', self.NAME_PX + '''
                    var opened = least;
                    d.querySelector('[data-chart-zoom="fit"]').click();
                    var room = d.querySelector('[data-chart-body]').clientWidth;
                    return {opened: opened, fit: d.querySelector('[data-chart-body] svg').getBoundingClientRect().width, room: room};
                ''', width=1440)
                self.assertGreaterEqual(got['opened'], 13.9)
                self.assertLessEqual(got['fit'], got['room'] + 1)

    def test_a_phone_fan_opens_at_three_generations(self):
        got = measure(self.out, f'charts.html#start={BRADFORD}&type=fan', self.NAME_PX + '''
            return {gen: d.querySelector('[data-chart-gen]').value, least: least};
        ''', width=390)
        self.assertEqual(got['gen'], '3')
        self.assertGreaterEqual(got['least'], 13.9)

    def test_a_phone_sees_the_chart_first(self):
        got = measure(self.out, f'charts.html#start={BRADFORD}&type=pedigree', self.NAME_PX + '''
            var body = d.querySelector('[data-chart-body]');
            return {gen: d.querySelector('[data-chart-gen]').value, least: least, top: svg.getBoundingClientRect().top + w.scrollY,
                    scrolls: body.scrollWidth > body.clientWidth, shadow: w.getComputedStyle(body).backgroundImage};
        ''', width=390)
        self.assertEqual(got['gen'], '3')
        self.assertGreaterEqual(got['least'], 13.9)
        # The chart starts on a phone's first screen (844px tall).
        self.assertLess(got['top'], 600)
        # Wider than the phone, it is dragged sideways, a shadow at the edge.
        self.assertTrue(got['scrolls'])
        self.assertIn('linear-gradient', got['shadow'])

    def test_a_narrow_saved_chart_holds_its_whole_caption(self):
        # A man with no wife, children or parents on file: each chart of him
        # is one box wide, narrower than its own title. The saved drawing
        # (the PNG is drawn from the same copy) holds every caption line.
        lone = 'p-b0b0b00003'
        for kind in ('descendants', 'pedigree', 'fan'):
            with self.subTest(kind=kind):
                got = measure(self.out, f'charts.html#start={lone}&type={kind}&gen=4', '''
                    var svg = d.querySelector('[data-chart-body] svg');
                    var lines = ['Descendants of Lodge Brother 3, 4 generations', 'From The Hartley Family Archive.'];
                    var text = w.FhaSaveChart.svgFor(svg.getAttribute('data-fha-chart'), lines);
                    var box = d.createElement('div');
                    box.innerHTML = text.replace(/^<\\?xml[^>]*>/, '');
                    d.body.appendChild(box);
                    var saved = box.querySelector('svg');
                    var vb = saved.getAttribute('viewBox').split(/\\s+/).map(Number);
                    var out = [];
                    saved.querySelectorAll('text').forEach(function (t) {
                      if (lines.indexOf(t.textContent) < 0) return;
                      var b = t.getBBox();
                      out.push([t.textContent, b.x >= vb[0] - 0.5, b.x + b.width <= vb[0] + vb[2] + 0.5]);
                    });
                    return {texts: out, width: +saved.getAttribute('width'), vbw: vb[2]};
                ''')
                self.assertEqual(len(got['texts']), 2)
                for line, left, right in got['texts']:
                    self.assertTrue(left and right, line)
                self.assertEqual(got['width'], math.ceil(got['vbw']))

    def test_a_saved_chart_carries_its_title_and_the_site_font(self):
        got = measure(self.out, f'charts.html#start={THOMAS}&type=pedigree', '''
            var svg = d.querySelector('[data-chart-body] svg');
            return w.FhaSaveChart.svgFor(svg.getAttribute('data-fha-chart'), ['Ancestors of Thomas', 'From the archive.']);
        ''')
        self.assertIn('Ancestors of Thomas', got)
        self.assertIn('From the archive.', got)
        self.assertNotIn('Georgia', got)

    def test_a_printed_chart_and_its_key_fit_one_sheet(self):
        # Letter landscape, the default paper: the chart, its title, key and
        # credit on sheet 1, never a blank first sheet.
        for frag in (f'start={BRADFORD}&type=pedigree&gen=6', 'start=p-075114a0f8&type=descendants&gen=4',
                     f'start={BRADFORD}&type=fan&gen=6'):
            with self.subTest(chart=frag):
                pdf = print_pdf((self.out / 'charts.html').as_uri() + '#' + frag, CHART_READY)
                sheets = len(re.findall(rb'/Type\s*/Page[^s]', pdf))
                self.assertEqual(sheets, 1)

    def test_a_tall_relationship_tree_prints_on_one_sheet(self):
        # Edith and her 5th great-grandfather: nine people in one column.
        # The related page has no chart key above the drawing, so the print
        # cap there is the sheet's height alone.
        if not importlib.util.find_spec('pypdf'):
            self.skipTest('pypdf is not installed')
        import pypdf
        pdf = print_pdf((self.out / 'related.html').as_uri() + '#a=p-a0a0a00003&b=p-5e6f7g8h9j',
                        "!!d.querySelector('[data-relate-tree] svg')")
        text = '\n'.join(p.extract_text() for p in pypdf.PdfReader(io.BytesIO(pdf)).pages)
        sheets = len(re.findall(rb'/Type\s*/Page[^s]', pdf))
        self.assertIn('Elder Hartley 3', text)
        self.assertEqual(sheets, 1)

    def test_print_rules_never_lean_on_a_page_scoped_variable_alone(self):
        # A var() with no fallback whose property is set only under a page's
        # own selector voids the whole declaration on every other page.
        css = CSS.read_text(encoding='utf-8')
        self.assertNotRegex(css, r'var\(--chart-head-h\)')

    def test_the_charts_page_passes_its_title_to_the_save(self):
        js = CHARTS_JS.read_text(encoding='utf-8')
        self.assertRegex(js, r'var caption = \[chartTitle\(data, state\)')


def _fan_tree(gen: int, root_name: str = 'Caleb Comstock Hartley', full: bool = True) -> str:
    """JavaScript that sets `data` (and `G`): a tree `gen` generations deep
    with long names, whole or only the start person's parents."""
    return f"""
        const names = ['Thomas Edward Hartley', 'Caleb Comstock Hartley', 'Chastina Augusta Reed',
                       'Jeremiah Hartley', 'Abigail Montgomery', 'Bartholomew Reed',
                       'Wilhelmina Catherine Stanton'];
        const G = {gen}, people = {{}};
        for (let n = 1; n < Math.pow(2, G); n++) {{
          people['p' + n] = {{n: names[n % names.length], y: '1801–1870', s: n % 2 ? 'f' : 'm',
            p: n < Math.pow(2, G - 1) && ({'true' if full else 'n < 2'}) ? [['p' + 2 * n, '', ''], ['p' + (2 * n + 1), '', '']] : []}};
        }}
        people.p1.n = {json.dumps(root_name)};
        const data = {{start: 'p1', fan_degrees: 180, people: people}};"""


@unittest.skipUnless(HAS_NODE, 'node is not installed')
class ChildOrderTests(_Site):

    def test_one_mans_children_come_in_one_order_on_both_charts(self):
        # The person page's family tree read Calvin, Ethel, Frances and the
        # Charts page's descendants Frances, Ethel, Calvin: none of the three
        # has a birth date, and the two charts broke the tie differently.
        page = (self.out / 'persons' / f'{THOMAS}.html').read_text(encoding='utf-8')
        model = json.loads(re.search(r'<script type="application/json" class="ptree-data">(.*?)</script>',
                                     page, re.S).group(1))

        def names(cells):
            out = []
            for c in cells:
                if isinstance(c, dict):
                    if c.get('type') == 'union':
                        out += [b.get('name') for b in c.get('children', [])]
                    for v in c.values():
                        if isinstance(v, (list, dict)):
                            out += names(v if isinstance(v, list) else [v])
            return out
        tree = [n for n in names(model if isinstance(model, list) else [model]) if n]
        data = (self.out / 'data' / 'chart-data.js').read_text(encoding='utf-8')
        payload = data[data.index('{'):data.rindex('}') + 1]
        script = (f'const D = {payload};'
                  f'out(M.childrenIndex(D)["{THOMAS}"].map(k => D.people[k[0]].n));')
        chart = node(CHARTS_JS, script)
        self.assertEqual(len(chart), 3)
        self.assertEqual([n for n in tree if n in chart][:3], chart)
        self.assertEqual(chart, ['Calvin George Hartley', 'Ethel Hartley', 'Frances Hartley'])


@unittest.skipUnless(HAS_NODE, 'node is not installed')
class FinalAuditChartScriptTests(unittest.TestCase):
    """The final audit's chart findings, in the chart script alone."""

    NODES = r"""
        function cells(svg) {
          const out = [], re = /<g class="chart-node[^"]*" data-id="p(\d+)"[^>]*>([\s\S]*?)<\/g>/g;
          let m;
          while ((m = re.exec(svg))) {
            const lines = [...m[2].matchAll(/<(tspan|text)(?! class="chart-years")(?:\s[^>]*)?>([^<]+)<\/(?:tspan|text)>/g)]
              .map(x => x[2]).filter(x => !/^\d{4} to \d{4}$/.test(x));
            out.push([+m[1], lines]);
          }
          return out;
        }"""

    def test_fan_names_are_whole_but_in_the_outer_ring_of_six(self):
        # "Thomas Edward H…" in the second ring: a name is cut only when its
        # cell truly cannot hold it, the outermost ring of a 6-generation fan.
        for gen in (3, 4, 5, 6):
            with self.subTest(gen=gen):
                got = node(CHARTS_JS, _fan_tree(gen) + self.NODES + """
                    const d = M.draw(data, {root: 'p1', type: 'fan', gen: G, dates: true, hide: false});
                    out(cells(d.svg).map(c => [c[0], c[1].join(' ')]));""")
                self.assertEqual(len(got), 2 ** gen - 1)
                for pid, text in got:
                    if pid.bit_length() - 1 < 5:
                        self.assertNotIn('…', text, (gen, pid))
                        self.assertTrue(text, (gen, pid))

    def test_the_hub_name_is_never_trimmed(self):
        name = 'Wilhelmina Catherine Augusta Montgomery-Stanton'
        got = node(CHARTS_JS, _fan_tree(6, name) + self.NODES + """
            const d = M.draw(data, {root: 'p1', type: 'fan', gen: G, dates: true, hide: false});
            out(cells(d.svg).filter(c => c[0] === 1)[0][1]);""")
        self.assertEqual(' '.join(got), name)

    def test_the_fan_is_as_big_as_the_rings_it_draws(self):
        # Six generations asked for, two on file: the frame is the two.
        got = node(CHARTS_JS, _fan_tree(6, full=False) + """
            const vb = s => s.match(/viewBox="([^"]*)"/)[1];
            out([vb(M.draw(data, {root: 'p1', type: 'fan', gen: 6, dates: true, hide: false}).svg),
                 vb(M.draw(data, {root: 'p1', type: 'fan', gen: 2, dates: true, hide: false}).svg)]);""")
        self.assertEqual(got[0], got[1])

    def test_a_printed_pedigree_keeps_names_at_8pt_and_years_at_7pt(self):
        # Names were 6.3pt and years 5.2pt. Up to five generations fit one
        # sheet; six take two, one side each, before anything goes below.
        for gen, halves in ((4, False), (5, False), (6, True)):
            with self.subTest(gen=gen):
                got = node(CHARTS_JS, _fan_tree(gen) + r"""
                    const s = {root: 'p1', type: 'pedigree', gen: G, dates: true, hide: false, paper: 'letter'};
                    const plan = M.pedigreePrintPlan(data, s);
                    const marks = () => ({});
                    const svgs = plan.halves ? [1, 2].map(h => M.pedigreeSvg(data, s, marks(), {paper: true, half: h, bw: plan.bw}))
                                             : [M.pedigreeSvg(data, s, marks(), {paper: true, bw: plan.bw})];
                    const years = svgs[0].match(/class="chart-years"[^>]*font-size="([\d.]+)"/);
                    out({plan: plan, scales: svgs.map(v => M.paperScale(v, 'letter', plan.orient)),
                         years: years ? years[1] : null});""")
                self.assertEqual(got['plan']['halves'], halves)
                self.assertIsNotNone(got['years'])
                for scale in got['scales']:
                    self.assertGreaterEqual(12 * scale * 0.75, 7.99)
                    self.assertGreaterEqual(float(got['years']) * scale * 0.75, 6.99)


    def test_a_printed_pedigree_cuts_a_name_only_when_its_box_cannot_hold_it(self):
        # Delta audit: "Philippa Louisa Montgomery" (26 letters) printed as
        # "Philippa Louisa Montgo…" even at 3 and 4 generations, with half
        # the sheet empty. The box widens where the sheet has room, or the
        # name takes two lines; only the packed last column of a full
        # 6-generation chart may still cut it.
        name = 'Philippa Louisa Montgomery'
        for gen in (3, 4, 5, 6):
            for full in (True, False):
                with self.subTest(gen=gen, full=full):
                    got = node(CHARTS_JS, _fan_tree(gen, name, full=full).replace(
                        "people.p1.n", "for (const k in people) people[k].n = " + json.dumps(name) + ";\n        people.p1.n") + r"""
                        const s = {root: 'p1', type: 'pedigree', gen: G, dates: true, hide: false, paper: 'letter'};
                        const plan = M.pedigreePrintPlan(data, s);
                        const svgs = plan.halves ? [1, 2].map(h => M.pedigreeSvg(data, s, {}, {paper: true, half: h, bw: plan.bw}))
                                                 : [M.pedigreeSvg(data, s, {}, {paper: true, bw: plan.bw})];
                        const cut = [];
                        svgs.forEach(v => {
                          const xs = [...v.matchAll(/<text x="([\d.]+)"[^>]*>([^<]*)<\/text>/g)];
                          xs.forEach(m => { if (m[2].includes('…')) cut.push(+m[1]); });
                        });
                        const lastX = Math.max(...svgs.map(v => Math.max(...[...v.matchAll(/<text x="([\d.]+)"/g)].map(m => +m[1]))));
                        out({cut: cut, lastX: lastX, scales: svgs.map(v => M.paperScale(v, 'letter', plan.orient))});""")
                    for scale in got['scales']:
                        self.assertGreaterEqual(12 * scale * 0.75, 7.99)
                    if gen == 6 and full:
                        self.assertTrue(all(x == got['lastX'] for x in got['cut']), got)
                    else:
                        self.assertEqual(got['cut'], [], got)


@unittest.skipUnless(CHROME, 'Chrome is not installed')
class FinalAuditChartsInChromeTests(_Site):

    def test_a_chart_refits_when_the_window_narrows(self):
        # Loaded wide, then narrowed to a phone: the fan stayed at its wide
        # size, the start person off to the right.
        got = measure(self.out, f'charts.html#start={BRADFORD}&type=fan&gen=5', """
            w.__wideChart = d.querySelector('[data-chart-body] svg').getBoundingClientRect().width;
            w.frameElement.style.width = '390px';
            // A resize of its own, as before: the frame's change sends one late or not at all.
            w.dispatchEvent(new w.Event('resize'));
            return {gen: d.querySelector('[data-chart-gen]').value};
        """, width=1440, then_ready="""
            // The page has fitted the chart to its new room (it waits for the
            // window to settle first): it is no longer drawn at its wide size.
            d.querySelector('[data-chart-body] svg').getBoundingClientRect().width !== w.__wideChart
        """, then="""
            var holder = d.querySelector('[data-chart-body]');
            var root = holder.querySelector('[data-id="' + first.start + '"]') || holder.querySelector('.chart-root');
            var h = holder.getBoundingClientRect(), r = root.getBoundingClientRect();
            return {gen: d.querySelector('[data-chart-gen]').value, was: first.gen,
                    mid: r.left + r.width / 2, left: h.left, right: h.right, start: d.location.hash};
        """.replace('first.start', repr(BRADFORD)))
        self.assertEqual(got['gen'], got['was'])
        self.assertIn(BRADFORD, got['start'])
        self.assertGreater(got['mid'], got['left'])
        self.assertLess(got['mid'], got['right'])

    def test_a_saved_picture_carries_no_selection(self):
        got = measure(self.out, f'charts.html#start={THOMAS}&type=pedigree', """
            var svg = d.querySelector('[data-chart-body] svg');
            var box = svg.querySelector('.chart-root');
            box.dispatchEvent(new w.MouseEvent('click', {bubbles: true, cancelable: true, detail: 1}));
            var picked = svg.querySelectorAll('.chart-selected').length;
            var saved = w.FhaSaveChart.svgFor(svg.getAttribute('data-fha-chart'), ['A chart']);
            return {picked: picked, saved: saved.indexOf('chart-selected') >= 0,
                    after: d.querySelectorAll('[data-chart-body] svg .chart-selected').length};
        """)
        self.assertGreater(got['picked'], 0)
        self.assertFalse(got['saved'])
        self.assertEqual(got['after'], got['picked'])

    SWARM = '''
        var svg = d.querySelector('.swarm-chart svg'), s = svg.getBoundingClientRect();
        var vb = svg.viewBox.baseVal, k = s.width / vb.width;
        var col = d.querySelector('.swarm').getBoundingClientRect().width;
        var circles = [].map.call(svg.querySelectorAll('.swarm-node circle, .swarm-hub circle'), function (c) {
            var r = c.getBoundingClientRect();
            return {x: r.left + r.width / 2, y: r.top + r.height / 2, r: r.width / 2,
                    own: c.parentNode.classList.contains('swarm-node') ? c.parentNode : null};
        });
        var names = [].map.call(svg.querySelectorAll('.swarm-node text'), function (t) {
            var b = t.getBoundingClientRect();
            return {text: t.textContent, px: parseFloat(t.getAttribute('font-size')) * k,
                    box: [b.left, b.top, b.right, b.bottom], own: t.parentNode};
        });
        var clash = [];
        names.forEach(function (a, i) {
            names.slice(i + 1).forEach(function (b) {
                if (a.box[0] < b.box[2] && a.box[2] > b.box[0] && a.box[1] < b.box[3] && a.box[3] > b.box[1])
                    clash.push(a.text + ' / ' + b.text);
            });
            circles.forEach(function (c) {
                if (c.own === a.own) return;
                var nx = Math.max(a.box[0], Math.min(c.x, a.box[2])), ny = Math.max(a.box[1], Math.min(c.y, a.box[3]));
                if (Math.hypot(c.x - nx, c.y - ny) < c.r - 1) clash.push(a.text + ' on a bubble');
            });
            if (a.box[0] < s.left - 1 || a.box[2] > s.right + 1) clash.push(a.text + ' cut off');
        });
        var sizes = [].map.call(svg.querySelectorAll('.swarm-node'), function (g) {
            return [g.querySelector('circle').getBoundingClientRect().width, !!g.querySelector('text')];
        }).sort(function (a, b) { return b[0] - a[0]; });
        return {svg: s.width, col: col, k: k, names: names.map(function (n) { return n.text; }),
                least: Math.min.apply(null, names.map(function (n) { return n.px; })),
                clash: clash, biggestNamed: sizes[0][1], lede: d.querySelector('.swarm-lede').textContent};
    '''

    # The bubbles have come to rest: drawn, and not one moved over the last
    # five looks (a quarter of a second or more). The page's simulation moves
    # them every frame until it settles; with reduced motion asked for, as
    # some machines ask, they are placed at rest at once.
    SWARM_AT_REST = '''(function () {
        var now = [].map.call(d.querySelectorAll('.swarm-chart svg .swarm-node'), function (g) {
            return g.getAttribute('transform'); }).join('|');
        var same = !!now && now.indexOf('null') < 0 && now === w.__fhaSwarmWas;
        w.__fhaSwarmWas = now;
        w.__fhaSwarmSame = same ? (w.__fhaSwarmSame || 0) + 1 : 0;
        return w.__fhaSwarmSame >= 5; })()'''

    def _swarm_tab(self, width, height, phone):
        cdp = Cdp(CHROME, width, height, shared=True)
        self.addCleanup(cdp.close)
        if phone:
            cdp.phone()
        cdp.open((self.out / f'persons/{THOMAS}.html').as_uri())
        cdp.value("document.querySelector('.swarm').scrollIntoView()")
        cdp.wait_for(f'(function (w, d) {{ return {self.SWARM_AT_REST}; }})(window, document)', 60, 'the bubbles to settle')
        cdp.value("document.querySelector('.swarm-chart').scrollIntoView({block: 'center', behavior: 'instant'})")
        cdp.frames(3)
        return cdp

    BUBBLE = '''(function (n) { var g = [].filter.call(document.querySelectorAll('.swarm-chart .swarm-node[role="link"]'),
        function (g) { return g.querySelector('circle').getBoundingClientRect().width > 14; })[n].querySelector('circle').getBoundingClientRect();
        return [g.left + g.width / 2, g.top + g.height / 2]; })'''

    def test_a_first_tap_names_the_bubble_and_a_second_opens_it(self):
        cdp = self._swarm_tab(390, 844, True)

        def touch(x, y):
            cdp.send('Input.dispatchTouchEvent', type='touchStart', touchPoints=[{'x': x, 'y': y}])
            cdp.send('Input.dispatchTouchEvent', type='touchEnd', touchPoints=[])

        def tap(x, y):
            touch(x, y)
            cdp.frames(8)
        tip = "(function () { var t = document.querySelector('.swarm-tip'); return t.hidden ? '' : t.textContent; })()"
        tap(*cdp.value(self.BUBBLE + '(0)'))
        first = cdp.value(tip)
        self.assertIn('Tap again to open the page', first)
        self.assertIn(THOMAS, cdp.value('location.href'))
        # Another bubble is named in turn, and a tap beside them closes it.
        tap(*cdp.value(self.BUBBLE + '(1)'))
        second = cdp.value(tip)
        self.assertIn('Tap again', second)
        self.assertNotEqual(first, second)
        x, y = cdp.value("(function () { var r = document.querySelector('.swarm-chart').getBoundingClientRect(); return [r.left + 3, r.top + 3]; })()")
        tap(x, y)
        self.assertEqual(cdp.value(tip), '')
        self.assertIn(THOMAS, cdp.value('location.href'))
        x, y = cdp.value(self.BUBBLE + '(1)')
        tap(x, y)
        touch(x, y)             # this one leaves the page, so it has no frames to wait for
        cdp.wait_for(f"location.href.indexOf('{THOMAS}') < 0", 10, "the person's page to open")

    def test_a_mouse_click_on_a_bubble_opens_the_page_at_once(self):
        cdp = self._swarm_tab(1440, 900, False)
        x, y = cdp.value(self.BUBBLE + '(0)')
        cdp.send('Input.dispatchMouseEvent', type='mouseMoved', x=x, y=y)
        cdp.frames(2)
        self.assertNotIn('Tap', cdp.value("document.querySelector('.swarm-tip').textContent"))
        for kind, held in (('mousePressed', 1), ('mouseReleased', 0)):
            cdp.send('Input.dispatchMouseEvent', type=kind, x=x, y=y, button='left', buttons=held, clickCount=1)
        cdp.wait_for(f"location.href.indexOf('{THOMAS}') < 0", 10, "the person's page to open")

    # The fold of names under the bubbles, as the reader sees it.
    NAMES = '''(function () { var fold = document.querySelector('.swarm-top'), chart = document.querySelector('.swarm-chart');
        var s = document.querySelector('.swarm').getBoundingClientRect(), c = chart.getBoundingClientRect(), g = chart.querySelector('svg').getBoundingClientRect();
        var f = fold.getBoundingClientRect(), t = fold.querySelector('summary').getBoundingClientRect();
        var li = [].filter.call(fold.querySelectorAll('li'), function (x) { return x.checkVisibility(); });
        return {under: f.top - c.bottom, tall: f.height, line: [t.left + t.width / 2, t.top + t.height / 2, t.height],
                says: fold.querySelector('summary').innerText.trim(),
                middle: (g.left + g.right) / 2 - (s.left + s.right) / 2, wide: c.width, room: Math.min(s.width, 896),
                names: li.map(function (x) { return x.innerText.replace(/\\s+/g, ' ').trim(); }),
                columns: new Set(li.map(function (x) { return Math.round(x.getBoundingClientRect().left); })).size,
                above: [scrollY, c.top, t.top]}; })()'''

    def test_the_names_are_a_closed_fold_under_the_bubbles(self):
        for width, height, phone, columns in ((1440, 900, False, 2), (390, 844, True, 1)):
            with self.subTest(width=width):
                cdp = self._swarm_tab(width, height, phone)
                shut = cdp.value(self.NAMES)
                self.assertEqual(shut['names'], [])
                self.assertEqual(shut['says'], 'See everyone as a list')
                # One line right under the bubbles, which have the whole
                # column and stand in the middle of it.
                self.assertGreaterEqual(shut['under'], 0)
                self.assertLess(shut['under'], 24)
                self.assertLess(shut['tall'], 46)
                self.assertAlmostEqual(shut['wide'], shut['room'], delta=1)
                self.assertAlmostEqual(shut['middle'], 0, delta=1)
                x, y, tall = shut['line']
                if phone:
                    self.assertGreaterEqual(tall, 44)       # room for a finger
                    cdp.send('Input.dispatchTouchEvent', type='touchStart', touchPoints=[{'x': x, 'y': y}])
                    cdp.send('Input.dispatchTouchEvent', type='touchEnd', touchPoints=[])
                else:
                    for kind, held in (('mousePressed', 1), ('mouseReleased', 0)):
                        cdp.send('Input.dispatchMouseEvent', type=kind, x=x, y=y, button='left', buttons=held, clickCount=1)
                cdp.wait_for("document.querySelector('.swarm-top').open", 5, 'the names to open')
                cdp.frames(3)
                seen = cdp.value(self.NAMES)
                self.assertEqual(seen['above'], shut['above'])      # nothing above the names moved
                self.assertEqual(seen['columns'], columns)
                self.assertEqual(len(seen['names']), 9)
                self.assertEqual(seen['names'][0], 'Margaret A. Cole wife, 3 shared sources')
                # The next page starts with them closed again.
                cdp.open((self.out / f'persons/{THOMAS}.html').as_uri())
                self.assertFalse(cdp.value("document.querySelector('.swarm-top').open"))

    def test_the_names_print_only_when_the_reader_has_opened_them(self):
        cdp = self._swarm_tab(1440, 900, False)
        cdp.paper()
        on_paper = '''(function () { window.dispatchEvent(new Event('beforeprint'));
            var out = ['.swarm h2', '.swarm-top summary', '.swarm-top li a', '.swarm-chart svg', '.swarm-lede'].map(function (s) {
                return document.querySelector(s).checkVisibility(); });
            window.dispatchEvent(new Event('afterprint'));
            return out.concat(document.querySelector('.swarm-top').open); })()'''
        self.assertEqual(cdp.value(on_paper), [False] * 6)
        cdp.value("document.querySelector('.swarm-top').open = true")
        self.assertEqual(cdp.value(on_paper), [True, True, True, False, False, True])
        # Nothing is pressed on paper: a title stands over the names there.
        self.assertEqual(cdp.value("document.querySelector('.swarm-top summary').innerText.trim()"), 'Everyone, those who share most first')

    def test_the_largest_bubbles_carry_names_that_touch_nothing(self):
        # The audit's phone saw nine dots and no names, the whole chart 120px
        # tall, and a lede telling a reader to "click or tap".
        for width in (390, 1440):
            with self.subTest(width=width):
                got = measure(self.out, f'persons/{THOMAS}.html', self.SWARM, width=width,
                              ready=self.SWARM_AT_REST)
                self.assertNotIn('error', got)
                if width == 390:
                    # The drawing takes the column and is cut to its rings.
                    self.assertGreater(got['svg'], got['col'] - 2)
                    self.assertGreater(got['k'], 0.6)
                else:
                    self.assertLessEqual(got['k'], 1.001)
                self.assertGreaterEqual(len(got['names']), 5, got)
                self.assertIn('Margaret A. Cole', got['names'])
                self.assertTrue(got['biggestNamed'])
                self.assertGreaterEqual(got['least'], 11.99)
                self.assertEqual(got['clash'], [])
                self.assertIn('the bigger the bubble', got['lede'])
                self.assertNotIn('Click', got['lede'])


@unittest.skipUnless(CHROME, 'Chrome is not installed')
class StripInChromeTests(unittest.TestCase):
    """The shared photo strip, drawn by the real card macro and stylesheet
    on a bare page: pictures of the given widths (144 tall), with or
    without a "+N more" tile."""

    def strip(self, widths, more=False, width=1050, script=''):
        import jinja2
        env = jinja2.Environment(loader=jinja2.FileSystemLoader(str(ROOT / 'tools' / 'templates')),
                                 autoescape=True)
        tiles = [{'page_href': 'x.html', 'label': f'Photo {n}', 'href': 'p.svg', 'standin': False,
                  'box': (w, 144), 'cropped': False, 'focus': None, 'cap': 'A caption', 'popup_json': None}
                 for n, w in enumerate(widths)]
        strip = {'tiles': tiles, 'more': 5 if more else 0, 'caps': True,
                 'gallery': {'id': 'g', 'href': 'g.html'}}
        body = env.from_string(
            "{% from '_page.html' import photo_strip %}<main id=main style='padding:0 20px'>"
            "{{ photo_strip(strip, 'Photos') }}</main>").render(strip=strip)
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            (out / 'p.svg').write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><rect width="10" height="10"/></svg>',
                                       encoding='utf-8')
            (out / 'page.html').write_text(
                f'<!doctype html><html><head><meta name="viewport" content="width=device-width">'
                f'<link rel="stylesheet" href="{CSS.as_uri()}"></head><body>{body}'
                f'<script src="{(VENDOR / "fha-site.js").as_uri()}"></script></body></html>', encoding='utf-8')
            return measure(out, 'page.html', '''
                var u = d.querySelector('ul.pcards-strip'), ub = u.getBoundingClientRect();
                var tiles = [].slice.call(u.querySelectorAll('.pcard.is-strip:not(.is-words)'));
                var more = u.querySelector('.pcard.is-words');
                var res = {sw: u.scrollWidth, cw: u.clientWidth, seen: [], cover: false, room: 99,
                           shape: tiles.map(function (t) { var i = t.querySelector('img').getBoundingClientRect();
                             return [i.width, i.height, +t.querySelector('img').getAttribute('width') / 144]; })};
                tiles.forEach(function (t) {
                  t.focus();
                  var b = t.getBoundingClientRect(), r = more && more.getBoundingClientRect();
                  res.seen.push(b.left >= ub.left - 0.5 && b.right <= ub.right + 0.5);
                  res.room = Math.min(res.room, b.top - ub.top, b.left - ub.left, ub.right - b.right);
                  if (r && b.right > r.left + 0.5 && b.left < r.right - 0.5) res.cover = true;
                });
            ''' + script + 'return res;', width=width)

    def test_photos_that_nearly_fit_a_phone_fit_whole_with_no_scrolling(self):
        for n in (1, 2, 3):
            with self.subTest(photos=n):
                # 180, 110 and 230 wide at 144 tall: the three miss a
                # phone's column at its 104px row by about 45px.
                got = self.strip([180, 110, 230][:n], width=390)
                self.assertLessEqual(got['sw'], got['cw'], got)
                if n == 3:
                    self.assertLess(got['shape'][0][1], 103, 'the row is drawn lower')
                for w, h, ratio in got['shape']:     # each picture whole, in its own shape
                    self.assertAlmostEqual(w, h * ratio, delta=1, msg=got)

    def test_a_row_far_too_wide_keeps_its_height_and_scrolls(self):
        got = self.strip([200, 110, 190, 150, 220, 130, 200, 160], width=390)
        self.assertGreater(got['sw'], got['cw'])
        self.assertAlmostEqual(got['shape'][0][1], 104, delta=1, msg=got)   # 6.5rem, the phone's row

    def test_every_tile_shows_whole_with_room_for_its_focus_ring_when_focused(self):
        got = self.strip([200, 110, 190, 150, 220, 130, 200, 160], more=True, width=1050)
        self.assertGreater(got['sw'], got['cw'], 'the long strip scrolls')
        self.assertTrue(all(got['seen']), got)
        self.assertGreaterEqual(got['room'], 3.9, 'room for a 2px ring 2px out')

    def test_the_more_tile_never_covers_a_picture(self):
        got = self.strip([200, 110, 190, 150, 220, 130, 200, 160], more=True, width=1050)
        self.assertFalse(got['cover'], got)


class PrintAndStripRulesTests(unittest.TestCase):

    def setUp(self):
        self.css = CSS.read_text(encoding='utf-8')

    def test_the_photo_strip_keeps_one_row_on_screen(self):
        self.assertRegex(self.css, r'ul\.pcards\.pcards-strip \{ flex-wrap: nowrap; overflow-x: auto;')

    def test_the_more_photos_links_do_not_print(self):
        self.assertRegex(self.css, r'ul\.pcards\.pcards-strip > li:has\(> \.pcard\.is-words\) \{ display: none; \}')

    def test_a_printed_chart_says_where_it_came_from_once(self):
        self.assertIn('.charts-page .print-only, .charts-page .print-foot { display: none !important; }', self.css)


if __name__ == '__main__':
    unittest.main()
