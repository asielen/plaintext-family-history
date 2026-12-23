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
- a nickname or a slip of the keys finds the name, under "Close matches",
  counted apart from what was typed and never in its way;
- a shared question naming an ancestor who has died and is still a stub
  is published with her name linked to her page, a question that is held back says why in the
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
from _cdp import Cdp  # noqa: E402
from example_site import example_site  # noqa: E402

site = base.site
CHROME = base.CHROME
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


class DateWordingTests(unittest.TestCase):
    """SPEC §11's marks, every one in words a relative reads right."""

    def test_an_open_bound_says_it_includes_its_day(self):
        for raw, words in (('[1880-09-30..]', 'on or after 30 September 1880'),
                           ('[..1880-09-30]', 'on or before 30 September 1880'),
                           ('[1920..]', 'after 1920'),
                           ('[..1880-03]', 'before March 1880'),
                           ('[..1920]/1930', '1920 or earlier to 1930'),
                           ('1910/[1920..]', '1910 to 1920 or later')):
            with self.subTest(raw):
                self.assertEqual(humanize_edtf(raw), words)

    def test_about_and_unconfirmed_keep_both(self):
        for raw in ('1850?~', '1850~?', '1850%'):
            with self.subTest(raw):
                self.assertEqual(humanize_edtf(raw), 'about 1850 (unconfirmed)')
        self.assertEqual(humanize_edtf('1850-03~?'), 'about March 1850 (unconfirmed)')
        self.assertEqual(humanize_edtf('1850?'), '1850 (unconfirmed)')
        self.assertEqual(humanize_edtf('1850-03-02~'), 'about 2 March 1850')

    def test_a_date_that_is_not_one_is_shown_as_typed(self):
        for raw in ('1850-21', '1850-02-30', '1950/1940'):
            with self.subTest(raw):
                self.assertEqual(humanize_edtf(raw), raw)
        # Not dates the archive can read, with a slash or not a date at all:
        # shown as typed, never turned into "12 to 25/1880".
        for raw in ('12/25/1880', '2/3/1850', '1850/51', '1871-02/03',
                    '<script>x</script>'):
            with self.subTest(raw):
                self.assertEqual(humanize_edtf(raw), raw)
        # The open shapes and lists the site words on purpose keep their words
        # (the roles panel reads them).
        for raw, words in (('[1870,1880]', '1870 or 1880'), ('1920/..', 'after 1920'),
                           ('../1920', 'before 1920'), ('[1920..]', 'after 1920'),
                           ('[..1920]', 'before 1920'),
                           ('[..1920]/1930', '1920 or earlier to 1930'),
                           ('1880/[1920..]', '1880 to 1920 or later'),
                           ('1880/1920', '1880 to 1920')):
            with self.subTest(raw):
                self.assertEqual(humanize_edtf(raw), words)

    def test_a_date_that_is_not_one_is_escaped_on_the_page(self):
        b = object.__new__(site._SiteBuilder)
        b.linked = False
        out = str(b._date_html('<script>x</script>'))
        self.assertEqual(out, '&lt;script&gt;x&lt;/script&gt;')
        self.assertNotIn('<time', str(b._date_html('12/25/1880')))


class PlaceNoteStampTests(unittest.TestCase):
    def test_the_day_fha_places_note_stamped_is_taken_off(self):
        self.assertEqual(site._drop_note_stamp('2026-08-01: Laid out in the 1850s.', '2026-06-12'),
                         'Laid out in the 1850s.')

    def test_a_history_date_he_typed_stays(self):
        line = '1869-05-10: The first train arrived.'
        self.assertEqual(site._drop_note_stamp(line, '2026-06-12'), line)

    def test_with_nothing_reviewed_every_date_stays(self):
        line = '2026-08-01: Laid out in the 1850s.'
        self.assertEqual(site._drop_note_stamp(line, None), line)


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
        # One row per fact, verb first (TOOLING §12, "Life at a glance: one
        # row per fact"): the job word, and a span inside one year as its
        # year.
        self.assertIn('June 1880 Worked as a bookkeeper in Fairview', timeline)
        # His own wedding says whom he married (plan A).
        self.assertIn('1871 Married Margaret A. Cole in Fairview', timeline)
        for machine in ('occupation:', 'relationship:', 'event:', 'birth:', 'residence:',
                        '(undated)', '1880-06'):
            self.assertNotIn(machine, timeline)
        # A family page leaves undated lines out (plan A); the workbench
        # keeps them.
        self.assertNotIn('Undated', timeline)

    def test_place_timeline_drops_the_type_word_the_line_already_says(self):
        html = self.page(f'places/{FAIRVIEW_EA}.html')
        timeline = _words(_between(html, 'id="timeline"', 'id="history"')
                          if 'id="history"' in html else html)
        self.assertNotIn('wedding: Hartley-Cole wedding', timeline)
        self.assertNotIn('funeral: Funeral of', timeline)
        self.assertNotIn('Thomas Hartley - occupation:', timeline)
        # The wedding reads as the person page says it (plan W2).
        self.assertIn('February or March 1871 Thomas Edward Hartley married Margaret A. Cole', timeline)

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
        # With every person the site shows counted, the Hartleys lead on
        # their own numbers as well as being the home person's name.
        self.assertEqual(re.findall(r'surnames/([a-z-]+)\.html', lines)[0], 'hartley')

    def test_discoveries_read_the_day_in_words_and_set_the_links_apart(self):
        html = self.page('discoveries.html')
        text = _words(html)
        self.assertIn('class="index-lede"', html)
        # A card: the day in words, then the headline.
        self.assertIn('3 July 2026 Proved the parents', text)
        self.assertNotIn('2026-07-03', text)
        self.assertRegex(text, r'See: Thomas Edward Hartley · Parents of Thomas Edward Hartley')
        self.assertNotIn('Proved the parents', _words(self.page('index.html')))   # not on the home page (#851)

    def test_place_history_shows_the_note_without_the_day_it_was_typed(self):
        text = _words(self.page(f'places/{FAIRVIEW_EA}.html'))
        self.assertIn('A fictional town, laid out on the Kansas River', text)
        self.assertNotIn('2026-06-12:', text)

    def test_surname_page_for_one_person_says_it_once(self):
        # Ida Mae Castle is the one Castle on the site.
        html = self.page('surnames/castle.html')
        text = _words(html)
        self.assertIn('1 person on this site carries this name', text)
        # Her years are in her one row, so the facts line does not say them again.
        self.assertEqual(text.count('1881 to 1962'), 1)
        self.assertNotIn('From 1881', text)
        self.assertNotIn('Most often found in', text)
        self.assertNotIn('data-index-count', html)
        # Thomas's estimated birth year is never printed as a span of one year.
        text = _words(self.page('surnames/hartley.html'))
        self.assertNotIn('from 1840 to 1840', text)
        # His row says "born" once: "born in New York" beside "about 1840".
        self.assertIn('born in New York about 1840', text)
        self.assertNotIn('born in New York born', text)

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

    def test_photos_he_set_aside_with_photos_ignore_are_not_missed(self):
        self.config("photos_ignore:\n  - 'Bulk Export'\n")
        bulk = self.root / 'photos' / 'Bulk Export'
        bulk.mkdir(parents=True)
        (bulk / 'IMG_0001.jpg').write_bytes(b'not really a picture')
        self.person(THOMAS, 'Thomas Edward Hartley', sex='M')
        res = self.build()
        self.assertFalse(any('photo section' in m for m in res['messages']), res['messages'])
        # The same photo outside the ignored folder is missed, and said.
        (self.root / 'photos' / 'IMG_0002.jpg').write_bytes(b'not really a picture')
        res = self.build()
        self.assertTrue(any('photo section' in m for m in res['messages']), res['messages'])

    def test_a_date_that_is_not_one_reads_as_typed_and_marks_read_in_words(self):
        self.person(THOMAS, 'Thomas Edward Hartley', sex='M')
        self.source('s-aaaaaaaaaa', 'Easton birth register')
        self.claim('c-aaaaaaaaaa', 's-aaaaaaaaaa', 'birth', '1850-02-30', [THOMAS])
        self.claim('c-bbbbbbbbbb', 's-aaaaaaaaaa', 'burial', '[1880-09-30..]', [THOMAS])
        self.build()
        html = (self.out / 'persons' / f'{THOMAS}.html').read_text(encoding='utf-8')
        facts = _words(_between(html, 'Key facts', '</dl>'))
        self.assertIn('1850-02-30', facts)
        self.assertNotIn('30 February 1850', facts)
        self.assertIn('on or after 30 September 1880', facts)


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

    def test_a_question_about_a_stub_is_shared_and_links_her_page(self):
        self.config('site:\n  questions_page: true\n')
        self.questions(('Who were Margaret A. Cole\'s parents?', [THOMAS, STUB]))
        res = self.build()
        text = _words(self.page())
        self.assertIn('Who were Margaret A. Cole’s parents?', text)
        self.assertIn('Margaret A. Cole', text.split('About', 1)[1])
        # A stub has a page of her own on the shared site (TOOLING §12).
        about = self.page().split('About', 1)[1]
        self.assertIn(f'persons/{STUB}.html">Margaret A. Cole</a>', about)
        self.assertIn('>Questions</a>', self.page('index.html'))
        self.assertFalse(any('left off the Questions page' in m
                             for m in res['messages'] + res['notes']))

    def test_a_question_held_back_says_which_and_why_in_the_build(self):
        self.config('site:\n  questions_page: true\n')
        self.questions(('Where was Ida Mae Castle born?', [UNK]))
        res = self.build()
        self.assertNotIn('Ida Mae Castle', self.page())
        # A note, not a warning: the rule worked, so the build ends cleanly.
        self.assertFalse(any('Questions page' in m for m in res['messages']), res['messages'])
        line = next(m for m in res['notes'] if 'left off the Questions page' in m)
        self.assertIn('"Where was Ida Mae Castle born?"', line)
        self.assertIn(f'fha person set-living {UNK} false', line)
        # An empty list keeps the page but leaves it off the menu.
        self.assertNotIn('>Questions</a>', self.page('index.html'))
        self.assertIn('There are no questions to share just now.', self.page())

    def test_someone_who_asked_to_be_left_out_is_named_as_that(self):
        self.person('p-kkkkkkkkkk', 'Rosa Bradford', tier='stub',
                    extra='restricted: by-request\n')
        self.config('site:\n  questions_page: true\n')
        self.questions(('Where did Rosa Bradford live?', ['p-kkkkkkkkkk']))
        res = self.build()
        line = next(m for m in res['notes'] if 'left off the Questions page' in m)
        self.assertIn('who asked to be left out', line)
        self.assertNotIn('marked private', line)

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
        self.assertIn('>Where the records differ</a>', case.page('index.html'))

    def test_without_an_address_the_page_says_whom_to_tell(self):
        case = self._build('')
        html = case.page()
        self.assertIn('tell the family member who shared this site with you', html)
        self.assertNotIn('please say so', html)


@unittest.skipUnless(shutil.which('node'), 'node is not installed')
class CloseMatchTests(unittest.TestCase):
    """Nicknames and near spellings over example-archive's own lists: a
    cousin who types the name everybody used finds the person, in a group of
    their own under whatever is spelled as she typed it."""

    @classmethod
    def setUpClass(cls):
        cls.out, _ = example_site(site)

    def run_node(self, body, *args):
        script = (
            'const s = require(process.argv[1]); const vm = require("vm");'
            'const fs = require("fs"); const ctx = {window: {}}; vm.createContext(ctx);'
            'for (const f of ["search-data.js", "sources-data.js"])'
            '  vm.runInContext(fs.readFileSync(process.argv[2] + "/data/" + f, "utf8"), ctx);'
            'const data = s.collect(ctx.window); const q = process.argv[3];' + body)
        r = subprocess.run(['node', '-e', script, str(SEARCH_JS), str(self.out), *args],
                           capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def ask(self, query):
        return self.run_node(
            'const found = s.search(data, q);'
            'process.stdout.write(JSON.stringify({found, close: s.closeMatches(data, q, found), '
            'box: s.suggestions(data, q)}));', query)

    def test_a_nickname_or_an_old_short_form_finds_the_full_name(self):
        for typed, who in (('Tom Hartley', 'Thomas Edward Hartley'), ('Thos Hartley', 'Thomas Edward Hartley'),
                           ('Peggy Cole', 'Margaret A. Cole')):
            with self.subTest(typed):
                got = self.ask(typed)
                self.assertEqual(got['found']['people'], [])
                self.assertEqual(got['close']['people'][0]['name'], who)

    def test_a_nickname_with_a_married_surname_finds_her_and_says_why(self):
        got = self.ask('Peggy Hartley')['close']['people']
        self.assertEqual([p['name'] for p in got], ['Margaret A. Cole'])

    def test_a_near_spelling_finds_the_name(self):
        for typed, who in (('marget', 'Margaret A. Cole'), ('Hartly', 'Thomas Edward Hartley'),
                           ('Lindquist', 'Harold Lindqvist'), ('Bradfurd', 'James Robert Bradford')):
            with self.subTest(typed):
                self.assertIn(who, [p['name'] for p in self.ask(typed)['close']['people']])
        self.assertIn('Fairview', [p['name'] for p in self.ask('Fairveiw')['close']['places']])

    def test_close_matches_come_after_exact_ones_and_never_repeat_them(self):
        got = self.ask('Mary')
        exact = {p['href'] for p in got['found']['people']}
        close = {p['href'] for p in got['close']['people']}
        self.assertTrue(exact and close)
        self.assertEqual(exact & close, set())
        groups = [o['group'] for o in got['box'] if o['group']]
        self.assertEqual(groups[0], 'People')
        self.assertEqual(groups[-1], 'Close matches')
        self.assertEqual(groups.count('Close matches'), 1)

    def test_nothing_close_offers_nothing(self):
        # Four letters are too few for a slip: "Cola" is not taken for Cole.
        for typed in ('Zebulon', 'Cola'):
            with self.subTest(typed):
                got = self.ask(typed)
                self.assertEqual(got['close'], {'people': [], 'places': []})
                self.assertEqual(got['box'], [])

    def test_a_nickname_is_a_persons_and_never_a_places(self):
        # Molly is Mary Cole. She is not St. Mary's, which has no nickname. A
        # place a letter away from what was typed is offered as before.
        for typed, want in (('Molly', [['Molly Creek'], ['Mary Cole'], []]),
                            ('Fairvew', [[], [], ['Fairview']])):
            with self.subTest(typed):
                self.assertEqual(self.run_node(
                    'const row = n => ({name: n, href: n, t: s.fold(n, data.fold).join(" ")});'
                    'const d = {fold: data.fold, people: [row("Mary Cole")],'
                    ' places: ["St. Mary\'s", "Molly Creek", "Fairview"].map(row)};'
                    'const found = s.search(d, q), close = s.closeMatches(d, q, found);'
                    'process.stdout.write(JSON.stringify([found.places, close.people, close.places]'
                    '.map(l => l.map(p => p.name))));', typed), want)

    def test_a_shared_short_form_does_not_join_two_names(self):
        names = self.run_node(
            'const d = {fold: data.fold, people: ["Albert Avery", "Herbert Avery", "Bert Avery"].map('
            '(n, i) => ({name: n, href: String(i), t: s.fold(n, data.fold).join(" ")})), places: []};'
            'const ask = w => s.closeMatches(d, w, s.search(d, w)).people.map(p => p.name);'
            'process.stdout.write(JSON.stringify([ask("Bert"), ask("Albert")]));', '')
        self.assertEqual(names, [['Albert Avery', 'Herbert Avery'], ['Bert Avery']])

    def test_the_words_it_was_found_by_are_the_ones_set_in_bold(self):
        got = self.run_node(
            'const e = s.closeMatches(data, q, s.search(data, q)).people[0];'
            'process.stdout.write(JSON.stringify(s.matchSegments(e.name, q, data.fold, e.near)'
            '.filter(x => x.hit).map(x => x.text)));', 'Tom Hartley')
        self.assertEqual(got, ['Thomas', 'Hartley'])

    def test_it_stays_quick_with_twenty_thousand_people(self):
        ms = self.run_node(
            'const first = ["Thomas", "Margaret", "William", "Caleb", "Louisa"], last = ["Hartley", "Bradford", "Cole", "Avery"];'
            'const people = []; for (let i = 0; i < 20000; i++) { const n = first[i % 5] + " " + '
            'String.fromCharCode(97 + i % 26, 97 + (i >> 3) % 26, 97 + (i >> 5) % 26) + "ton " + last[i % 4];'
            'people.push({name: n, href: String(i), t: s.fold(n, data.fold).join(" ")}); }'
            'const d = {fold: data.fold, people, places: [], sources: [], events: [], organizations: []};'
            's.suggestions(d, "Tom Hartly"); const t = process.hrtime.bigint(); s.suggestions(d, "Marget Bradfurd");'
            'process.stdout.write(JSON.stringify(Number(process.hrtime.bigint() - t) / 1e6));', '')
        self.assertLess(ms, 400)


@unittest.skipUnless(CHROME, 'Chrome is not installed')
class CloseMatchesOnTheSearchPageTests(unittest.TestCase):
    """The search page over a list made up for it: twelve people named Davis
    among a hundred and fifteen named David, and more Hartleys than one page."""

    @classmethod
    def setUpClass(cls):
        built, _ = example_site(site)
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.out = Path(cls._tmp.name)
        for name in ('assets', 'vendor'):
            shutil.copytree(built / name, cls.out / name)
        shutil.copy(built / 'search.html', cls.out)
        names = [f'Person{i} {last}' for last, n in (('Davis', 12), ('David', 115), ('Hartley', 60), ('Hartlay', 30),
                                                    ('Whitfield', 1), ('Whitfeld', 11)) for i in range(n)]
        people = [{'name': n, 'href': f'persons/{i}.html', 't': site._search_tokens(n), 'years': ''}
                  for i, n in enumerate(names)]
        (cls.out / 'data').mkdir()
        for file, name, data in (('search-data.js', 'FHA_SEARCH', {
                'v': 1, 'fold': site._search_fold_table(), 'people': people, 'places': [], 'events': [], 'organizations': []}),
                ('sources-data.js', 'FHA_SOURCES', {'v': 1, 'sources': [], 'tags': []})):
            (cls.out / 'data' / file).write_text(site._search_data_js(data, name), encoding='utf-8')

    def ask(self, words: str) -> Cdp:
        cdp = Cdp(CHROME, 1050, 900, shared=True)
        self.addCleanup(cdp.close)
        cdp.open((self.out / 'search.html').as_uri() + f'#q={words}')
        cdp.wait_for("!!document.querySelector('.search-rows li')", 20, 'the results')
        return cdp

    def shown(self, cdp: Cdp) -> dict:
        return json.loads(cdp.value("""JSON.stringify((function () {
            function text(s) { var n = document.querySelector(s); return n && n.offsetParent ? n.textContent.trim() : ''; }
            return {count: text('[data-index-count]'), heading: text('.index-group'), more: text('[data-index-more]'),
                    rows: document.querySelectorAll('.search-rows .prow').length,
                    all: text('.fbar-pills [data-value=""]'), people: text('.fbar-pills [data-value="people"]')}; }()))"""))

    def press_more(self, cdp: Cdp) -> dict:
        cdp.value("document.querySelector('[data-index-more]').click()")
        return self.shown(cdp)

    def test_the_count_is_of_what_was_typed_and_ten_close_ones_follow(self):
        cdp = self.ask('Davis')
        self.assertEqual(self.shown(cdp), {
            'count': '12 results', 'heading': 'Close matches115', 'rows': 12 + 10,
            'more': 'Show the other 105 close matches', 'all': 'All 12', 'people': 'People 12'})
        self.assertEqual(self.press_more(cdp), {
            'count': '12 results', 'heading': 'Close matches115', 'rows': 12 + 115, 'more': '',
            'all': 'All 12', 'people': 'People 12'})
        # Asked for once, not for the next words typed.
        cdp.value("(function () { var q = document.querySelector('[data-index-q]'); q.value = 'Hartley';"
                  " q.dispatchEvent(new Event('input', {bubbles: true})); }())")
        cdp.wait_for("location.hash === '#q=Hartley'", 20, 'the new words')

    def test_one_left_over_is_called_the_other(self):
        cdp = self.ask('Whitfield')
        got = self.shown(cdp)
        self.assertEqual((got['count'], got['heading'], got['rows'], got['more']),
                         ('1 result', 'Close matches11', 11, 'Show the other close match'))
        self.assertEqual((self.press_more(cdp)['rows'], self.shown(cdp)['more']), (12, ''))

    def test_close_ones_wait_until_everything_found_is_shown(self):
        cdp = self.ask('Hartley')
        got = self.shown(cdp)
        self.assertEqual((got['count'], got['heading'], got['rows'], got['more']),
                         ('Showing 50 of 60 results', '', 50, 'Show 10 more'))
        got = self.press_more(cdp)
        self.assertEqual((got['count'], got['heading'], got['rows'], got['more']),
                         ('60 results', 'Close matches30', 70, 'Show the other 20 close matches'))

    def test_close_ones_alone_are_the_list(self):
        cdp = self.ask('Davit')
        self.assertEqual(self.shown(cdp), {
            'count': 'Nothing here is spelled like that.', 'heading': 'Close matches127', 'rows': 50, 'more': 'Show 50 more',
            'all': '', 'people': ''})
        self.assertEqual(self.press_more(cdp)['rows'], 100)

    def test_paper_says_how_many_close_ones_it_leaves_out(self):
        cdp = self.ask('Davis')
        said = """[].map.call(document.querySelectorAll('.search-page p'), function (p) { return p.textContent; })
            .filter(function (t) { return / on the site\\.$/.test(t); }).join('|')"""
        for _ in range(2):
            cdp.value("window.dispatchEvent(new Event('beforeprint'))")
            self.assertEqual((self.shown(cdp)['rows'], cdp.value(said)), (22, '105 more close matches are on the site.'))
            cdp.value("window.dispatchEvent(new Event('afterprint'))")
            self.assertEqual(cdp.value(said), '')
        self.press_more(cdp)
        cdp.value("window.dispatchEvent(new Event('beforeprint'))")
        self.assertEqual((self.shown(cdp)['rows'], cdp.value(said)), (127, ''))

    def test_a_kind_already_chosen_stays_in_sight(self):
        # "Places" chosen, and only people come close: the buttons say why the list is empty.
        cdp = self.ask('Davit')
        cdp.value("location.hash = '#q=Davit&kind=places'")
        cdp.wait_for("!document.querySelector('.search-rows li')", 20, 'the empty list')
        self.assertEqual(self.shown(cdp)['all'], 'All 0')
        self.assertEqual(cdp.value("""(function (p) { return p.offsetParent && p.textContent.trim(); }
            (document.querySelector('.fbar-pills [data-value="places"]')))"""), 'Places 0')

    def test_a_phone_offers_filters_only_when_there_is_a_kind_to_choose(self):
        cdp = self.ask('Davit')
        cdp.phone()
        filters = "!!document.querySelector('[data-fbar-toggle]').offsetParent"
        self.assertFalse(cdp.value(filters))
        cdp.value("location.hash = '#q=Davis'")
        cdp.wait_for("document.querySelector('[data-index-count]').textContent === '12 results'", 20, 'the results')
        self.assertTrue(cdp.value(filters))
        cdp.value("location.hash = '#q=Davit&kind=people'")
        cdp.wait_for("/^Show 127/.test(document.querySelector('[data-fbar-done]').textContent)", 20, 'the close ones')
        self.assertTrue(cdp.value(filters))
        self.assertEqual(cdp.value("document.querySelector('[data-fbar-done]').textContent"), 'Show 127 close matches')


if __name__ == '__main__':
    unittest.main()
