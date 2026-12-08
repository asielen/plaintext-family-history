"""
test_site_fact_notes.py: how firmly each key fact on a person page is known
(#705; TOOLING §7d, SPEC §21).

What a relative sees: Key facts stay as quiet as before, each fact followed
by a small letter, amber when the records disagree. Under the page, "Notes
on the facts" says for each fact how it is known ("Well supported. Three
records agree on the year.", "One record.", "Two records disagree.",
"Settled 4 October 2026.") and lists each record in its own words, linked to
that claim's row on the record's page.

What must hold: the rule is `_lib.fact_certainty`, beside `fha compare`'s
agree/disagree rule, so the page and the tool never tell two stories; two
claims from one record, or an index and the original it was made from,
count once; a low-confidence record never raises a fact; a version the
owner set aside is counted, never shown; the shared site's anchors carry no
claim id; a withheld source shows only as "Restricted".

Run: py -3.14 -m pytest tests/test_site_fact_notes.py
"""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import _lib  # noqa: E402
import test_site_search as base  # noqa: E402  (its fixture helpers)

THOMAS = base.THOMAS
MARGARET = base.MARGARET
REGISTER, CENSUS, CENSUS2, OBIT, INDEX, PROOF, SEALED = (
    's-aaaaaaaaaa', 's-cccccccccc', 's-dddddddddd', 's-eeeeeeeeee', 's-ffffffffff',
    's-gggggggggg', 's-hhhhhhhhhh')


def rec(cid, sid, lo, hi, *, confidence='medium', source_class='original', place=None,
        ctype='birth', **extra):
    return {'id': cid, 'type': ctype, 'date_min': lo, 'date_max': hi, 'place_id': None,
            'place_text': place, 'source_id': sid, 'confidence': confidence,
            'source_class': source_class, 'source_type': extra.pop('source_type', 'census'),
            'original_source': extra.pop('original_source', ''), **extra}


class FactCertaintyRuleTests(unittest.TestCase):
    """`_lib.fact_certainty`, the one rule the page reads."""

    def level(self, picked, others=(), set_aside=()):
        return _lib.fact_certainty(None, picked, list(others), list(set_aside))

    def test_one_record(self):
        found = self.level(rec('c-1', REGISTER, '1840-03-03', '1840-03-03'))
        self.assertEqual(found['level'], _lib.CERTAINTY_ONE_RECORD)
        self.assertEqual(found['pieces'], 1)

    def test_one_high_confidence_original_is_well_supported(self):
        found = self.level(rec('c-1', REGISTER, '1840-03-03', '1840-03-03', confidence='high'))
        self.assertEqual(found['level'], _lib.CERTAINTY_WELL_SUPPORTED)

    def test_three_censuses_agree_on_the_year(self):
        found = self.level(rec('c-1', CENSUS, '1839-01-01', '1840-12-31'),
                           [rec('c-2', CENSUS2, '1839-01-01', '1840-12-31'),
                            rec('c-3', OBIT, '1839-06-01', '1840-05-31')])
        self.assertEqual(found['level'], _lib.CERTAINTY_WELL_SUPPORTED)
        self.assertEqual(found['pieces'], 3)
        self.assertTrue(found['years_only'])

    def test_two_claims_from_one_record_count_once(self):
        found = self.level(rec('c-1', CENSUS, '1840-01-01', '1840-12-31'),
                           [rec('c-2', CENSUS, '1840-01-01', '1840-12-31')])
        self.assertEqual(found['level'], _lib.CERTAINTY_ONE_RECORD)

    def test_an_index_and_its_obtained_original_are_one_piece_of_evidence(self):
        found = self.level(rec('c-1', REGISTER, '1840-03-03', '1840-03-03'),
                           [rec('c-2', INDEX, '1840-03-03', '1840-03-03',
                                source_class='derivative', original_source=REGISTER)])
        self.assertEqual(found['pieces'], 1)
        self.assertEqual(found['level'], _lib.CERTAINTY_ONE_RECORD)
        self.assertEqual(len(found['agreeing']), 2)   # both stay listed and linked

    def test_a_derivative_without_its_original_counts_half(self):
        two_indexes = self.level(
            rec('c-1', INDEX, '1840-03-03', '1840-03-03', source_class='derivative'),
            [rec('c-2', CENSUS, '1840-03-03', '1840-03-03', source_class='derivative')])
        self.assertEqual(two_indexes['level'], _lib.CERTAINTY_AGREE)
        made_up = self.level(
            rec('c-1', REGISTER, '1840-03-03', '1840-03-03'),
            [rec('c-2', INDEX, '1840-03-03', '1840-03-03', source_class='derivative'),
             rec('c-3', CENSUS, '1840-03-03', '1840-03-03', source_class='derivative')])
        self.assertEqual(made_up['level'], _lib.CERTAINTY_WELL_SUPPORTED)
        self.assertFalse(made_up['years_only'])

    def test_low_confidence_records_never_raise_a_fact(self):
        found = self.level(rec('c-1', CENSUS, '1840-01-01', '1840-12-31', confidence='low'),
                           [rec('c-2', OBIT, '1840-01-01', '1840-12-31', confidence='low'),
                            rec('c-3', INDEX, '1840-01-01', '1840-12-31', confidence='low')])
        self.assertEqual(found['level'], _lib.CERTAINTY_AGREE)

    def test_a_record_that_rules_it_out_and_was_not_ruled_on(self):
        found = self.level(rec('c-1', REGISTER, '1840-03-03', '1840-03-03', confidence='high'),
                           [rec('c-2', OBIT, '1838-01-01', '1838-12-31')])
        self.assertEqual(found['level'], _lib.CERTAINTY_DISAGREE)
        self.assertEqual([r['id'] for r in found['disagreeing']], ['c-2'])

    def test_a_version_set_aside_settles_it(self):
        found = self.level(rec('c-1', REGISTER, '1840-03-03', '1840-03-03'), [],
                           [rec('c-2', OBIT, '1838-01-01', '1838-12-31', reviewed='2026-10-04'),
                            rec('c-3', CENSUS, '1840-01-01', '1840-12-31', reviewed='2026-11-01')])
        self.assertEqual(found['level'], _lib.CERTAINTY_SETTLED)
        # Only the set-aside version that disagrees was a ruling on this fact.
        self.assertEqual([r['id'] for r in found['set_aside']], ['c-2'])
        self.assertEqual(found['settled_on'], '2026-10-04')

    def test_a_proof_argument_with_nothing_ruled_out_is_support_not_a_ruling(self):
        found = self.level(rec('c-1', PROOF, '1840-03-03', '1840-03-03', source_class='authored',
                               source_type='proof-argument'),
                           [rec('c-2', REGISTER, '1840-03-03', '1840-03-03')])
        self.assertEqual(found['level'], _lib.CERTAINTY_WELL_SUPPORTED)
        self.assertEqual(found['proof'], PROOF)

    def test_a_record_with_no_date_or_place_mentions_the_fact_without_confirming_it(self):
        found = self.level(rec('c-1', REGISTER, '1840-03-03', '1840-03-03'),
                           [rec('c-2', OBIT, None, None)])
        self.assertEqual(found['level'], _lib.CERTAINTY_ONE_RECORD)
        self.assertEqual(found['pieces'], 1)
        self.assertEqual([r['id'] for r in found['mentions']], ['c-2'])
        self.assertEqual([r['id'] for r in found['agreeing']], ['c-1'])

    def test_records_are_held_against_each_other_not_only_the_one_shown(self):
        # The page shows a dated record with no place; two others say
        # Easton and Fairview, which rule each other out.
        found = self.level(rec('c-1', REGISTER, '1840-03-03', '1840-03-03'),
                           [rec('c-2', CENSUS, '1840-01-01', '1840-12-31', place='Easton'),
                            rec('c-3', OBIT, '1840-01-01', '1840-12-31', place='Fairview')])
        self.assertEqual(found['level'], _lib.CERTAINTY_DISAGREE)
        self.assertEqual(len(found['versions']), 2)
        self.assertEqual([r['id'] for r in found['versions'][0]], ['c-1', 'c-2'])

    def test_another_marriage_is_not_held_against_this_one(self):
        one = frozenset({THOMAS, MARGARET})
        found = self.level(rec('c-1', REGISTER, '1866-01-01', '1866-12-31', ctype='marriage',
                               couple=one),
                           [rec('c-2', OBIT, '1880-01-01', '1880-12-31', ctype='marriage',
                                couple=frozenset({THOMAS, 'p-zzzzzzzzzz'}))])
        self.assertEqual(found['level'], _lib.CERTAINTY_ONE_RECORD)


def _notes(page: str) -> str:
    m = re.search(r'<ol class="fact-notes">(.*?)</ol>', page, re.S)
    return m.group(1) if m else ''


def _note(page: str, key: str) -> str:
    m = re.search(rf'<li id="fact-{key}"[^>]*>(.*?)</li>\s*(?=<li id="fact-|$)', _notes(page) + '\n',
                  re.S)
    return m.group(1) if m else ''


def _fold(page: str) -> str:
    m = re.search(r'<details class="set-aside" id="set-aside">(.*?)</details>', page, re.S)
    return m.group(1) if m else ''


class FactNotesPageTests(base._Base):
    def page(self, rel, out=None) -> str:
        return ((out or self.out) / rel).read_text(encoding='utf-8')

    def person_page(self, out=None) -> str:
        return self.page(f'persons/{THOMAS}.html', out)

    def dated(self, cid, sid, edtf, lo, hi, *, ctype='birth', place=None, status='accepted',
              confidence='medium', reviewed=None):
        self.claim(cid, sid, ctype, edtf, [THOMAS], status=status)
        self.conn.execute('UPDATE claims SET value = ?, date_min = ?, date_max = ?, place_text = ?, '
                          'confidence = ?, reviewed = ? WHERE id = ?',
                          (f'{ctype} {edtf}', lo, hi, place, confidence, reviewed, cid))

    def seed(self):
        """Thomas's birth from a register (3 March 1840) and an 1850 census
        (about 1840), and an obituary that says 1838."""
        self.config(f'root_person: {THOMAS}\n')
        self.person(THOMAS, 'Thomas Edward Hartley', sex='M')
        self.source(REGISTER, 'Easton birth register', date='1840')
        self.dated('c-aaaaaaaaaa', REGISTER, '1840-03-03', '1840-03-03', '1840-03-03')
        self.source(CENSUS, '1850 census', source_type='census', date='1850')
        self.dated('c-bbbbbbbbbb', CENSUS, '1840~', '1839-01-01', '1841-12-31')
        self.source(OBIT, 'Fairview Herald obituary', source_type='newspaper', date='1920')

    def test_records_that_agree_are_named_and_linked_to_their_rows(self):
        self.seed()
        self.build()
        page = self.person_page()
        self.assertIn('<sup class="fact-ref"><a href="#fact-a"', page)
        note = _note(page, 'a')
        # Two medium-confidence originals agree; the census gives only the year.
        self.assertIn('Well supported. Two records agree on the year.', note)
        anchor = re.search(r'href="\.\./sources/s-aaaaaaaaaa\.html#(r-[0-9a-f]{8})"', note).group(1)
        self.assertIn('Easton birth register</a>: &ldquo;birth 1840-03-03&rdquo;', note)
        self.assertIn(f'<tr id="{anchor}"', self.page(f'sources/{REGISTER}.html'))
        # The shared site names the row without the claim's id.
        self.assertNotIn('c-aaaaaaaaaa', page)
        self.assertIn('<script src="../vendor/fha-facts.js" defer></script>', page)
        self.assertLess(page.index('id="fact-notes"'), page.index('id="records"'))

    def test_records_that_disagree_show_in_amber_and_say_what_the_page_uses(self):
        self.seed()
        self.dated('c-eeeeeeeeee', OBIT, '1838', '1838-01-01', '1838-12-31', confidence='low')
        self.build()
        page = self.person_page()
        self.assertIn('<sup class="fact-ref fact-ref-conflict"><a href="#fact-a"', page)
        note = _note(page, 'a')
        self.assertIn('The records disagree.', note)
        self.assertIn('Fairview Herald obituary</a>: &ldquo;birth 1838&rdquo;, low confidence', note)
        self.assertIn('The page uses 1840-03-03. Not settled yet.', note)

    def test_a_version_set_aside_is_counted_not_shown(self):
        self.seed()
        self.dated('c-eeeeeeeeee', OBIT, '1838', '1838-01-01', '1838-12-31', status='disputed',
                   reviewed='2026-10-04')
        self.build()
        page = self.person_page()
        note = _note(page, 'a')
        self.assertIn('Settled 4 October 2026.', note)
        self.assertIn('<a href="#set-aside">One version set aside</a>, listed under Sources.', note)
        self.assertNotIn('1838', note)
        self.assertNotIn('Fairview Herald', note)
        self.assertNotIn('fact-ref-conflict', page)
        # Under Sources, folded: the version, its record and the day it was ruled on.
        fold = _fold(page)
        self.assertLess(page.index('id="records"'), page.index('id="set-aside"'))
        self.assertIn(f'<a href="../sources/{OBIT}.html">Fairview Herald obituary</a>', fold)
        self.assertIn('&ldquo;birth 1838&rdquo;, set aside 4 October 2026', fold)

    def test_the_fold_links_the_written_argument_and_leaves_out_unreviewed_drafts(self):
        self.seed()
        self.dated('c-eeeeeeeeee', OBIT, '1838', '1838-01-01', '1838-12-31', status='superseded',
                   reviewed='2026-10-04')
        self.dated('c-ffffffffff', OBIT, '1837', '1837-01-01', '1837-12-31', status='suggested')
        self.source(PROOF, 'Why Thomas was born in 1840', source_type='proof-argument')
        self.dated('c-gggggggggg', PROOF, '1840-03-03', '1840-03-03', '1840-03-03')
        self.build()
        page = self.person_page()
        fold = _fold(page)
        self.assertIn(f'set aside 4 October 2026 (<a href="../sources/{PROOF}.html">why</a>)', fold)
        self.assertNotIn('1837', page)
        self.assertIn('a written argument', _note(page, 'a'))

    def test_a_set_aside_version_from_a_hard_restricted_record_stays_home(self):
        self.seed()
        self.source(SEALED, 'Sealed adoption file', restricted=1)
        self.dated('c-hhhhhhhhhh', SEALED, '1838', '1838-01-01', '1838-12-31', status='disputed',
                   reviewed='2026-10-04')
        self.build()
        page = self.person_page()
        self.assertNotIn('set-aside', page)
        self.assertNotIn('Sealed adoption', page)

    def test_a_record_withheld_for_a_living_person_shows_only_as_restricted(self):
        self.seed()
        self.person(base.LIVE, 'Walter Livesey', living='true', sex='M')
        self.source(SEALED, 'Livesey family letter', source_type='letter')
        self.dated('c-hhhhhhhhhh', SEALED, '1840', '1840-01-01', '1840-12-31')
        self.claim('c-jjjjjjjjjj', SEALED, 'residence', '1990', [base.LIVE])
        self.build()
        page = self.person_page()
        note = _note(page, 'a')
        self.assertIn('Restricted - not included in this publication', note)
        self.assertNotIn('Livesey', page)

    def test_a_hard_restricted_record_is_left_out_of_the_note(self):
        self.seed()
        self.source(SEALED, 'Sealed adoption file', restricted=1)
        self.dated('c-hhhhhhhhhh', SEALED, '1838', '1838-01-01', '1838-12-31')
        self.build()
        page = self.person_page()
        self.assertNotIn('Sealed adoption', page)
        self.assertNotIn('fact-ref-conflict', page)   # what may not show cannot disagree
        self.assertNotIn('Restricted', _note(page, 'a'))

    def test_the_owners_preview_names_the_row_by_its_claim(self):
        self.seed()
        out = self.root / 'linked'
        self.build(linked=True, out=out)
        note = _note(self.person_page(out), 'a')
        self.assertIn(f'sources/{REGISTER}.html#c-aaaaaaaaaa"', note)
        self.assertIn('<tr id="c-aaaaaaaaaa"', self.page(f'sources/{REGISTER}.html', out))

    def test_each_fact_gets_its_own_letter(self):
        self.seed()
        self.dated('c-dddddddddd', REGISTER, '1901', '1901-01-01', '1901-12-31', ctype='death')
        self.build()
        page = self.person_page()
        self.assertIn('href="#fact-b"', page)
        self.assertIn('<span class="fact-note-label">Died.</span> One record.', _note(page, 'b'))

    def test_a_page_with_no_key_facts_has_no_notes(self):
        self.config(f'root_person: {THOMAS}\n')
        self.person(THOMAS, 'Thomas Edward Hartley', sex='M')
        self.build()
        page = self.person_page()
        self.assertNotIn('fact-notes', page)
        self.assertNotIn('fha-facts.js', page)


if __name__ == '__main__':
    unittest.main()
