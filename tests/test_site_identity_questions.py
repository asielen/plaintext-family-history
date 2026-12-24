"""
test_site_identity_questions.py - a key fact that may be another person's.

When the owner has written down an open question (SPEC §17b) whose `refs:`
name a person and the record behind one of their accepted vital facts (or
the fact's claim itself), the person page marks that fact "may belong to a
different person of this name" and keeps it out of the years under the
name, the age at death, the chart boxes and the end of the last place box,
until the question is closed (TOOLING §12, "A fact that may be another
person's"). A closed question, or an open one about some other record,
changes nothing. Expected answers come from SPEC §17b and TOOLING §12, not
from the code's output. Temp fixtures only; example-archive style names.
"""

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tests'))
sys.path.insert(0, str(ROOT / 'tools'))

from test_site_rings_calendar import DAD, ME, _Base   # noqa: E402

import _lib   # noqa: E402

BIRTH_S, DEATH_S, OTHER_S, HOME_S = 's-1111111111', 's-2222222222', 's-3333333333', 's-4444444444'
BIRTH_C, DEATH_C, OTHER_C, HOME_C = 'c-1111111111', 'c-2222222222', 'c-3333333333', 'c-4444444444'
EASTON = 'l-1111111111'
MARK = 'may belong to a different person of this name'


def q(heading, *, refs, status='open', share=''):
    lines = [f'## Q: {heading}', '- origin: human', f'- status: {status}',
             f'- refs: [{", ".join(refs)}]']
    if share:
        lines.append(f'- share: {share}')
    lines.append('- context:\n  - 2026-06-12 (human): SECRETCONTEXT')
    return '\n'.join(lines) + '\n\n'


class _IdBase(_Base):
    def setUp(self) -> None:
        super().setUp()
        self.place(EASTON, 'Easton', 'Easton, Breton County, Kansas')
        self.person(ME, 'Thomas Hartley')
        self.source(BIRTH_S, 'Birth register')
        self.claim(BIRTH_C, BIRTH_S, 'birth', '1702-04-01', [ME])
        self.source(HOME_S, 'Tax list')
        self.claim(HOME_C, HOME_S, 'residence', '1740', [ME], place_id=EASTON)
        self.source(DEATH_S, 'A family tree page')
        self.claim(DEATH_C, DEATH_S, 'death', '1761-03-02', [ME], place_id=EASTON)
        self.source(OTHER_S, 'A census')
        self.claim(OTHER_C, OTHER_S, 'census', '1750', [ME], place_id=EASTON)

    def questions(self, *blocks):
        path = self.root / 'notes' / 'questions.md'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('# Open Questions\n\n' + ''.join(blocks), encoding='utf-8')

    def person_page(self):
        return self.page(f'persons/{ME}.html')

    def header(self, html):
        """The page header, from the name to the Key facts."""
        return html.split('Key facts', 1)[0]

    def key_facts(self, html):
        return html.split('Key facts', 1)[1].split('</dl>', 1)[0]


class MarkedFactTests(_IdBase):
    def test_open_question_on_person_and_source_marks_the_death(self):
        self.questions(q('Was the Thomas Hartley who died in 1761 our Thomas?',
                         refs=[ME, DEATH_S]))
        self.build()
        html = self.person_page()
        self.assertIn(MARK, self.key_facts(html))
        # Lifespan shows the birth only, and no age at death.
        head = self.header(html)
        self.assertNotIn('1761', head)
        self.assertIn('1702', head)
        self.assertNotIn('aged 58', head)

    def test_open_question_naming_the_claim_marks_the_death(self):
        # The second shape (#837): the question names the claim itself.
        self.questions(q('Did Thomas die in Easton or in Fairview?', refs=[ME, DEATH_C]))
        self.build()
        html = self.person_page()
        self.assertIn(MARK, self.key_facts(html))
        self.assertNotIn('1761', self.header(html))

    def test_a_question_asked_before_a_merge_still_marks_the_death(self):
        # The record or the person it names was merged into another since.
        joined, twin = 's-5555555555', 'p-5555555555'
        self.conn.execute('INSERT INTO aliases VALUES (?, ?, ?)', (joined, DEATH_S, 'stem'))
        self.person(twin, 'Thos Hartley')
        self.conn.execute("UPDATE persons SET status = 'merged', merged_into = ? WHERE id = ?", (ME, twin))
        for refs in ([ME, joined], [twin, DEATH_S]):
            with self.subTest(refs=refs):
                self.questions(q('Was the Thomas Hartley who died in 1761 our Thomas?', refs=refs))
                self.build()
                html = self.person_page()
                self.assertIn(MARK, self.key_facts(html))
                self.assertNotIn('1761', self.header(html))

    def test_closed_question_renders_as_today(self):
        self.questions(q('Was the Thomas Hartley who died in 1761 our Thomas?',
                         refs=[ME, DEATH_S], status='closed (not pursuing)'))
        self.build()
        html = self.person_page()
        self.assertNotIn(MARK, html)
        self.assertIn('1761', self.header(html))

    def test_unrelated_open_question_changes_nothing(self):
        self.questions(q('Who else was in the 1750 household?', refs=[ME, OTHER_S]))
        self.build()
        html = self.person_page()
        self.assertNotIn(MARK, html)
        self.assertIn('1761', self.header(html))

    def test_question_naming_the_source_but_not_the_person_changes_nothing(self):
        self.person(DAD, 'Caleb Hartley')
        self.questions(q('Whose tree page is this?', refs=[DAD, DEATH_S]))
        self.build()
        self.assertNotIn(MARK, self.person_page())

    def test_timeline_death_line_is_marked_without_an_age(self):
        self.questions(q('Was the Thomas Hartley who died in 1761 our Thomas?',
                         refs=[ME, DEATH_S]))
        self.build()
        html = self.person_page()
        glance = html.split('Life at a glance', 1)[1]
        self.assertIn(MARK, glance)
        self.assertNotIn('aged 58', glance)

    def test_chart_data_leaves_the_death_year_out(self):
        self.questions(q('Was the Thomas Hartley who died in 1761 our Thomas?',
                         refs=[ME, DEATH_S]))
        self.build()
        data = (self.out / 'data' / 'chart-data.js').read_text(encoding='utf-8')
        self.assertIn('1702', data)
        self.assertNotIn('1761', data)

    def test_chart_data_keeps_the_death_year_when_closed(self):
        self.questions(q('Was the Thomas Hartley who died in 1761 our Thomas?',
                         refs=[ME, DEATH_S], status='answered'))
        self.build()
        data = (self.out / 'data' / 'chart-data.js').read_text(encoding='utf-8')
        self.assertIn('1761', data)

    def test_last_place_box_does_not_run_to_the_death(self):
        self.questions(q('Was the Thomas Hartley who died in 1761 our Thomas?',
                         refs=[ME, DEATH_S]))
        self.build()
        html = self.person_page()
        self.assertFalse(re.search(r'1740[^<]{0,12}1761', html), 'a place box still ends at 1761')

    def test_last_place_box_runs_to_the_death_when_closed(self):
        self.questions(q('Was the Thomas Hartley who died in 1761 our Thomas?',
                         refs=[ME, DEATH_S], status='resolved'))
        self.build()
        self.assertTrue(re.search(r'1740[^<]{0,12}1761', self.person_page()))


class ElsewhereOnTheSiteTests(_IdBase):
    """The same years printed beyond the person's own page."""
    HEADING = 'Was the Thomas Hartley who died in 1761 our Thomas?'

    def seed_father(self):
        self.person(DAD, 'Caleb Hartley')
        self.source('s-5555555555', 'A will', source_type='probate')
        self.claim('c-5555555555', 's-5555555555', 'relationship', None, [DAD, ME],
                   roles={DAD: 'parent', ME: 'child'})
        for a, rel, b in ((ME, 'parent', DAD), (DAD, 'child', ME)):
            self.conn.execute(
                'INSERT INTO relationships(person_id, rel, other_id, claim_id) VALUES (?,?,?,?)',
                (a, rel, b, 'c-5555555555'))

    def test_fathers_page_leaves_the_sons_death_year_out(self):
        self.seed_father()
        self.questions(q(self.HEADING, refs=[ME, DEATH_S]))
        self.build()
        html = self.page(f'persons/{DAD}.html')
        self.assertIn('Thomas Hartley', html)
        self.assertNotIn('1761', html)

    def test_fathers_page_keeps_it_when_closed(self):
        self.seed_father()
        self.questions(q(self.HEADING, refs=[ME, DEATH_S], status='closed'))
        self.build()
        self.assertIn('1761', self.page(f'persons/{DAD}.html'))

    def test_search_data_leaves_the_death_year_out(self):
        self.questions(q(self.HEADING, refs=[ME, DEATH_S]))
        self.build()
        data = (self.out / 'data' / 'search-data.js').read_text(encoding='utf-8')
        self.assertIn('Thomas Hartley', data)
        self.assertNotIn('1761', data)


class PlaceSourceAndRelatedTests(_IdBase):
    """The place, source and relationship pages read the same rule (#837
    audit): the doubtful death sets no year in "Who was here, when", its
    line on the place's timeline and the source page is marked, and the
    relationship page's data file does not date a life from it."""
    HEADING = 'Was the Thomas Hartley who died in 1761 our Thomas?'

    def place_page(self):
        pages = list((self.out / 'places').glob('*.html'))
        page = next(p for p in pages if 'Easton' in p.read_text(encoding='utf-8')
                    and p.name != 'index.html')
        return page.read_text(encoding='utf-8')

    def who_was_here(self, html):
        return html.split('id="who-was-here-head"', 1)[1].split('</section>', 1)[0]

    def test_who_was_here_stops_before_the_doubtful_death(self):
        self.questions(q(self.HEADING, refs=[ME, DEATH_S]))
        self.build()
        who = self.who_was_here(self.place_page())
        self.assertIn('Thomas Hartley', who)
        self.assertNotIn('1761', who)

    def test_who_was_here_keeps_the_death_when_closed(self):
        self.questions(q(self.HEADING, refs=[ME, DEATH_S], status='closed'))
        self.build()
        self.assertIn('1761', self.who_was_here(self.place_page()))

    def test_place_timeline_marks_the_death_line(self):
        self.questions(q(self.HEADING, refs=[ME, DEATH_S]))
        self.build()
        timeline = self.place_page().split('id="timeline-head"', 1)[1].split('</section>', 1)[0]
        line = next(li for li in timeline.split('<li')[1:] if '1761' in li)
        self.assertIn(MARK, line)

    def test_source_page_marks_the_claim(self):
        self.questions(q(self.HEADING, refs=[ME, DEATH_S]))
        self.build()
        html = self.page(f'sources/{DEATH_S}.html')
        self.assertIn(MARK, html)
        other = self.page(f'sources/{BIRTH_S}.html')
        self.assertNotIn(MARK, other)

    def test_related_data_does_not_date_the_death(self):
        self.questions(q(self.HEADING, refs=[ME, DEATH_S]))
        self.build()
        data = (self.out / 'data' / 'related-data.js').read_text(encoding='utf-8')
        self.assertIn('1702-04-01', data)
        self.assertNotIn('1761', data)

    def test_related_data_keeps_the_death_when_closed(self):
        self.questions(q(self.HEADING, refs=[ME, DEATH_S], status='closed'))
        self.build()
        data = (self.out / 'data' / 'related-data.js').read_text(encoding='utf-8')
        self.assertIn('1761', data)


class WhatTheMarkSaysTests(_IdBase):
    HEADING = 'Was the Thomas Hartley who died in 1761 our Thomas?'

    def test_shared_build_unshared_question_plain_mark_no_text(self):
        self.config('site:\n  questions_page: true\n')
        self.questions(q(self.HEADING, refs=[ME, DEATH_S]))
        self.build()
        html = self.person_page()
        self.assertIn(MARK, self.key_facts(html))
        self.assertNotIn(self.HEADING, html)
        self.assertNotIn('questions.html', self.key_facts(html))
        self.assertNotIn('SECRETCONTEXT', html)

    def test_shared_build_shared_question_links_the_question(self):
        self.config('site:\n  questions_page: true\n')
        self.questions(q(self.HEADING, refs=[ME, DEATH_S], share='family'))
        self.build()
        facts = self.key_facts(self.person_page())
        self.assertIn(MARK, facts)
        self.assertIn(self.HEADING, facts)
        self.assertIn('questions.html#question-1', facts)
        self.assertNotIn('SECRETCONTEXT', facts)

    def test_a_shared_question_stays_shared_once_its_record_was_merged(self):
        joined = 's-5555555555'
        self.conn.execute('INSERT INTO aliases VALUES (?, ?, ?)', (joined, DEATH_S, 'stem'))
        self.config('site:\n  questions_page: true\n')
        for heading in (self.HEADING, f'Is the Thomas of [[{joined}|the tree page]] ours?'):
            with self.subTest(heading=heading):
                self.questions(q(heading, refs=[ME, joined], share='family'))
                self.build()
                page = self.page('questions.html')
                self.assertIn(re.split(r' \[\[', heading)[0], page)
                self.assertIn(f'sources/{DEATH_S}.html', page)

    def test_shared_question_without_a_questions_page_is_a_plain_mark(self):
        self.questions(q(self.HEADING, refs=[ME, DEATH_S], share='family'))
        self.build()
        facts = self.key_facts(self.person_page())
        self.assertIn(MARK, facts)
        self.assertNotIn(self.HEADING, facts)

    def test_owner_preview_names_the_question(self):
        self.questions(q(self.HEADING, refs=[ME, DEATH_S]))
        self.build(linked=True)
        facts = self.key_facts(self.person_page())
        self.assertIn(MARK, facts)
        self.assertIn(self.HEADING, facts)


class IdentityOpenVitalsTests(unittest.TestCase):
    """`_lib.identity_open_vitals`, the one rule the site and `fha claim` share."""

    def info(self, refs, status='open'):
        return {'status': status, 'refs': refs, 'heading': 'Q', 'file': 'notes/questions.md'}

    def test_person_and_source(self):
        found = _lib.identity_open_vitals(
            {'a': self.info(['p-aaaaaaaaaa', 's-2222222222'])},
            [('c-2222222222', 'death', 's-2222222222', ['p-aaaaaaaaaa'])])
        self.assertEqual(list(found), ['c-2222222222'])
        self.assertEqual(list(found['c-2222222222']), ['p-aaaaaaaaaa'])

    def test_wikilink_refs_count(self):
        found = _lib.identity_open_vitals(
            {'a': self.info(['[[p-aaaaaaaaaa|Thomas]]', '[[s-2222222222]]'])},
            [('c-2222222222', 'burial', 's-2222222222', ['p-aaaaaaaaaa'])])
        self.assertIn('c-2222222222', found)

    def test_other_types_and_closed_questions_do_not_count(self):
        claims = [('c-2222222222', 'residence', 's-2222222222', ['p-aaaaaaaaaa'])]
        self.assertEqual(_lib.identity_open_vitals(
            {'a': self.info(['p-aaaaaaaaaa', 's-2222222222'])}, claims), {})
        claims = [('c-2222222222', 'death', 's-2222222222', ['p-aaaaaaaaaa'])]
        self.assertEqual(_lib.identity_open_vitals(
            {'a': self.info(['p-aaaaaaaaaa', 's-2222222222'], status='closed')}, claims), {})

    def test_marriage_is_marked_only_for_the_person_the_question_names(self):
        found = _lib.identity_open_vitals(
            {'a': self.info(['p-aaaaaaaaaa', 's-2222222222'])},
            [('c-2222222222', 'marriage', 's-2222222222', ['p-aaaaaaaaaa', 'p-bbbbbbbbbb'])])
        self.assertEqual(list(found['c-2222222222']), ['p-aaaaaaaaaa'])


if __name__ == '__main__':
    unittest.main()
