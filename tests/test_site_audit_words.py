"""
test_site_audit_words.py: what a relative reads on the shared family site,
in words she can follow without knowing how the archive stores things.

What must hold, from TOOLING §12 and docs/DESIGN_RATIONALE.md §35:

- every date a record gives reads in words on a shared build ("about 1840",
  "February or March 1871"), the stored form kept in the markup, while the
  owner's linked preview keeps the stored form he edits;
- a timeline line says what happened without the archive's type word in
  front when its mark or its words already say it, and an undated line has
  no "(undated)" in front;
- the home page's family lines put the home person's own name first among
  names that tie on the count;
- a search with one slip of the keys offers "Did you mean ...?";
- a shared question naming an ancestor who has died and has no page of
  their own is published, a question that is held back says why in the
  build, and the Questions and "Records differ" pages offer a way to answer;
- the menu leaves out a page with nothing on it;
- a place's History never opens with the day a note was typed;
- the surname page, the discoveries page and the build's photo warning say
  plainly what they mean.

Temp fixtures and a copy of example-archive only.

Run: py -3.14 -m pytest tests/test_site_audit_words.py
"""

from __future__ import annotations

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

import test_site_search as base  # noqa: E402  (its fixture helpers and site module)
from example_site import example_site  # noqa: E402

site = base.site
humanize_edtf = site._humanize_edtf
SEARCH_JS = base.SEARCH_JS
THOMAS_EA = 'p-de957bcda1'      # Thomas Edward Hartley in example-archive
FAIRVIEW_EA = 'l-7c1a9f4e22'
MARRIAGE_NOTICE = 's-ea61339378'

THOMAS, MARGARET, STUB, UNK = base.THOMAS, base.MARGARET, base.STUB, base.UNK


def _words(html: str) -> str:
    """The text a reader sees: tags (and their attributes) gone."""
    body = html.split('<main', 1)[-1]
    body = re.sub(r'<script\b.*?</script>|<style\b.*?</style>', ' ', body, flags=re.S)
    return re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', body))


def _between(html: str, start: str, end: str) -> str:
    i = html.index(start)
    return html[i:html.index(end, i)]


class HumanizerTests(unittest.TestCase):
    def test_two_months_of_one_year_read_as_a_person_says_them(self):
        self.assertEqual(humanize_edtf('1871-02/1871-03'), 'February or March 1871')
        self.assertEqual(humanize_edtf('1871-02/1871-05'), 'February to May 1871')

    def test_other_ranges_read_as_before(self):
        self.assertEqual(humanize_edtf('1840~'), 'about 1840')
        self.assertEqual(humanize_edtf('1870/1875'), '1870 to 1875')
        self.assertEqual(humanize_edtf('1871-12/1872-01'), 'December 1871 to January 1872')


class DiscoveryLineTests(unittest.TestCase):
    def test_a_picture_line_is_left_as_written(self):
        line = '![[disc-visit.jpg|A visit]]'
        self.assertEqual(site._discovery_line_words(line), line)

    def test_links_after_the_last_sentence_are_set_apart(self):
        self.assertEqual(
            site._discovery_line_words('- 2026-07-03: Proved it. [[p-aaaaaaaaaa]] [[s-bbbbbbbbbb]]'),
            '- 3 July 2026: Proved it. See: [[p-aaaaaaaaaa]] · [[s-bbbbbbbbbb]]')


class ExampleSiteTests(unittest.TestCase):
    """The shared site built from example-archive exactly as it is."""

    @classmethod
    def setUpClass(cls):
        cls.out, cls.result = example_site(site)

    def page(self, rel):
        return (self.out / rel).read_text(encoding='utf-8')

    def test_key_facts_read_dates_in_words_and_keep_the_stored_form(self):
        html = self.page(f'persons/{THOMAS_EA}.html')
        facts = _words(_between(html, 'Key facts', '</dl>'))
        self.assertIn('about 1840', facts)
        self.assertIn('February or March 1871', facts)
        self.assertNotIn('1840~', facts)
        self.assertNotIn('1871-02/1871-03', facts)
        self.assertIn('title="1840~"', html)
        self.assertIn('title="1871-02/1871-03"', html)

    def test_timeline_lines_read_as_a_life_not_as_records(self):
        html = self.page(f'persons/{THOMAS_EA}.html')
        timeline = _words(_between(html, 'id="timeline"', 'class="note glance-note'))
        self.assertIn('June 1880 - bookkeeper, Plains Junction Railroad', timeline)
        self.assertIn('February or March 1871 - Hartley-Cole wedding', timeline)
        for machine in ('occupation:', 'relationship:', 'event:', 'birth:', 'residence:',
                        '(undated)', '1880-06'):
            self.assertNotIn(machine, timeline)
        # The undated lines still sit under their own heading.
        self.assertIn('Undated', timeline)

    def test_place_timeline_drops_the_type_word_the_line_already_says(self):
        html = self.page(f'places/{FAIRVIEW_EA}.html')
        timeline = _words(_between(html, 'id="timeline"', 'id="history"')
                          if 'id="history"' in html else html)
        self.assertNotIn('wedding: Hartley-Cole wedding', timeline)
        self.assertNotIn('funeral: Funeral of', timeline)
        self.assertNotIn('Thomas Hartley - occupation:', timeline)
        self.assertIn('February or March 1871: Hartley-Cole wedding', timeline)

    def test_source_page_dates_read_in_words(self):
        html = self.page(f'sources/{MARRIAGE_NOTICE}.html')
        text = _words(html)
        self.assertIn('March 1871', text)
        self.assertIn('February or March 1871', text)
        self.assertNotIn('1871-02/1871-03', text)
        self.assertNotRegex(text, r'\b1871-03\b')

    def test_facts_last_checked_reads_its_day_in_words(self):
        for rel in (f'persons/{THOMAS_EA}.html', f'places/{FAIRVIEW_EA}.html'):
            with self.subTest(rel):
                para = re.search(r'<p class="cite-page">(.*?)</p>', self.page(rel), re.S)
                cite = re.search(r'Facts last checked ([^.<]+)\.', para.group(1))
                self.assertIsNotNone(cite)
                self.assertRegex(cite.group(1), r'^\d{1,2} [A-Z][a-z]+ \d{4}$')

    def test_graves_and_family_pages_read_dates_in_words(self):
        self.assertNotRegex(_words(self.page('graves.html')), r'\d{4}-\d{2}-\d{2}')
        fam = next((self.out / 'families').glob('p-cd795c61e0_p-de957bcda1.html'))
        text = _words(fam.read_text(encoding='utf-8'))
        self.assertIn('February or March 1871', text)
        self.assertNotIn('1871-02/1871-03', text)

    def test_the_home_persons_own_name_leads_the_family_lines(self):
        html = self.page('index.html')
        lines = _between(html, 'id="family-lines"', '</ul>')
        self.assertIn('surnames/hartley.html', lines)
        self.assertLess(lines.index('surnames/hartley.html'), lines.index('surnames/bradford.html'))

    def test_discoveries_read_the_day_in_words_and_set_the_links_apart(self):
        html = self.page('discoveries.html')
        text = _words(html)
        self.assertIn('class="index-lede"', html)
        self.assertIn('3 July 2026: Proved the parents', text)
        self.assertNotIn('2026-07-03', text)
        self.assertRegex(text, r'See: Thomas Edward Hartley · Parents of Thomas Edward Hartley')
        self.assertIn('3 July 2026', _words(self.page('index.html')))

    def test_place_history_shows_the_note_without_the_day_it_was_typed(self):
        text = _words(self.page(f'places/{FAIRVIEW_EA}.html'))
        self.assertIn('A fictional town, laid out on the Kansas River', text)
        self.assertNotIn('2026-06-12:', text)

    def test_surname_page_for_one_person_says_it_once(self):
        html = self.page('surnames/hartley.html')
        text = _words(html)
        self.assertNotIn('from 1840 to 1840', text)
        self.assertNotIn('Most often found in', text)
        self.assertIn('b. abt. 1840', text)
        self.assertNotIn('data-index-count', html)

    def test_menu_leaves_out_records_differ_when_nothing_differs(self):
        for rel in ('index.html', f'persons/{THOMAS_EA}.html'):
            self.assertNotIn('>Records differ</a>', self.page(rel))
        # The page itself is still written, so an old link opens it.
        self.assertIn('Nothing to look into just now', self.page('records-differ.html'))

    def test_a_build_without_a_photo_catalog_says_what_it_left_out(self):
        # example_site builds with no `fha photoindex`, and the archive has photos.
        messages = '\n'.join(self.result['messages'])
        self.assertIn('so this site was built without its photo section', messages)
        self.assertIn('Run `fha photoindex`, then `fha site` again', messages)


class LinkedPreviewTests(base._Base):
    def test_the_owners_preview_keeps_the_stored_form(self):
        self.person(THOMAS, 'Thomas Edward Hartley', sex='M')
        self.source('s-aaaaaaaaaa', 'Easton birth register')
        self.claim('c-aaaaaaaaaa', 's-aaaaaaaaaa', 'birth', '1840~', [THOMAS])
        self.build(linked=True)
        html = (self.out / 'persons' / f'{THOMAS}.html').read_text(encoding='utf-8')
        self.assertIn('1840~', _words(_between(html, 'Key facts', '</dl>')))

    def test_a_shared_build_with_no_photos_says_nothing_about_photos(self):
        self.person(THOMAS, 'Thomas Edward Hartley', sex='M')
        res = self.build()
        self.assertFalse(any('photo section' in m for m in res['messages']))


class QuestionsTests(base._Base):
    def setUp(self):
        super().setUp()
        self.person(THOMAS, 'Thomas Edward Hartley', sex='M')
        self.person(STUB, 'Margaret A. Cole', tier='stub')
        self.person(UNK, 'Ida Mae Castle', living='unknown', tier='stub')

    def questions(self, *blocks):
        path = self.root / 'notes' / 'questions.md'
        path.parent.mkdir(parents=True, exist_ok=True)
        text = '# Open Questions\n\n'
        for heading, refs in blocks:
            text += (f'## Q: {heading}\n- origin: human\n- status: open\n'
                     f'- refs: [{", ".join(refs)}]\n- share: family\n\n')
        path.write_text(text, encoding='utf-8')

    def page(self, rel='questions.html'):
        return (self.out / rel).read_text(encoding='utf-8')

    def test_a_question_about_an_ancestor_with_no_page_is_shared(self):
        self.config('site:\n  questions_page: true\n')
        self.questions(('Who were Margaret A. Cole\'s parents?', [THOMAS, STUB]))
        res = self.build()
        text = _words(self.page())
        self.assertIn("Who were Margaret A. Cole's parents?", text)
        self.assertIn('Margaret A. Cole', text.split('About', 1)[1])
        self.assertIn('>Questions</a>', self.page('index.html'))
        self.assertFalse(any('left off the Questions page' in m for m in res['messages']))

    def test_a_question_held_back_says_which_and_why_in_the_build(self):
        self.config('site:\n  questions_page: true\n')
        self.questions(('Where was Ida Mae Castle born?', [UNK]))
        res = self.build()
        self.assertNotIn('Ida Mae Castle', self.page())
        line = next(m for m in res['messages'] if 'left off the Questions page' in m)
        self.assertIn('"Where was Ida Mae Castle born?"', line)
        self.assertIn(f'fha person set-living {UNK} false', line)
        # An empty list keeps the page but leaves it off the menu.
        self.assertNotIn('>Questions</a>', self.page('index.html'))
        self.assertIn('There are no questions to share just now.', self.page())

    def test_a_question_offers_an_email_when_an_address_is_set(self):
        self.config('site:\n  questions_page: true\n  contact_email: keeper@example.com\n')
        self.questions(('Where did Thomas Edward Hartley go to school?', [THOMAS]))
        self.build()
        html = self.page()
        self.assertIn('href="mailto:keeper@example.com?subject=About%20the%20question', html)
        self.assertIn('Tell me what you know', html)
        self.assertNotIn('please say so', html)

    def test_without_an_address_the_page_says_whom_to_tell(self):
        self.config('site:\n  questions_page: true\n')
        self.questions(('Where did Thomas Edward Hartley go to school?', [THOMAS]))
        self.build()
        html = self.page()
        self.assertIn('tell the family member who shared this site with you', html)
        self.assertNotIn('mailto:', html)


class RecordsDifferContactTests(unittest.TestCase):
    """The records-differ fixture (Thomas's birth: 1840 on two records,
    1838 on an obituary), with and without a contact address."""

    def _build(self, config):
        import test_site_records_differ as rd
        case = rd.RecordsDifferPageTests('test_nothing_unsettled_says_so_plainly')
        case.setUp()
        self.addCleanup(case.tearDown)
        case.differ()
        case.config(config)
        case.build()
        return case

    def test_each_person_offers_the_email_of_their_own_page(self):
        case = self._build('site:\n  contact_email: keeper@example.com\n')
        html = case.page()
        self.assertIn('href="mailto:keeper@example.com?subject=', html)
        self.assertIn('Tell me what you know', html)
        self.assertIn('>Records differ</a>', case.page('index.html'))

    def test_without_an_address_the_page_says_whom_to_tell(self):
        case = self._build('')
        html = case.page()
        self.assertIn('tell the family member who shared this site with you', html)
        self.assertNotIn('please say so', html)


@unittest.skipUnless(shutil.which('node'), 'node is not installed')
class NearMatchTests(unittest.TestCase):
    """The search page's "Did you mean ...?" over example-archive's own lists."""

    @classmethod
    def setUpClass(cls):
        cls.out, _ = example_site(site)

    def near(self, query):
        script = (
            'const s = require(process.argv[1]); const vm = require("vm");'
            'const fs = require("fs"); const ctx = {window: {}}; vm.createContext(ctx);'
            'for (const f of ["search-data.js", "sources-data.js"])'
            '  vm.runInContext(fs.readFileSync(process.argv[2] + "/data/" + f, "utf8"), ctx);'
            'const data = s.collect(ctx.window);'
            'const found = s.search(data, process.argv[3]);'
            'const any = Object.values(found).some(l => l.length);'
            'const near = s.nearMatches(data, process.argv[3]);'
            'process.stdout.write(JSON.stringify({any, near}));')
        r = subprocess.run(['node', '-e', script, str(SEARCH_JS), str(self.out), query],
                           capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_one_slip_finds_the_name_and_says_how_it_is_spelled(self):
        for typed, meant, who in (('Hartly', 'Hartley', 'Thomas Edward Hartley'),
                                  ('Lindquist', 'Lindqvist', 'Harold Lindqvist'),
                                  ('Bradfurd', 'Bradford', 'James Robert Bradford')):
            with self.subTest(typed):
                got = self.near(typed)
                self.assertFalse(got['any'])
                self.assertEqual(got['near']['words'], meant)
                self.assertIn(who, [p['name'] for p in got['near']['people']])

    def test_a_swapped_pair_finds_a_place(self):
        got = self.near('Fairveiw')
        self.assertEqual(got['near']['words'], 'Fairview')
        self.assertIn('Fairview', [p['name'] for p in got['near']['places']])

    def test_nothing_close_offers_nothing(self):
        self.assertIsNone(self.near('Zebulon')['near'])

    def test_the_search_page_shows_did_you_mean(self):
        js = SEARCH_JS.read_text(encoding='utf-8')
        self.assertIn('Did you mean ', js)


if __name__ == '__main__':
    unittest.main()
