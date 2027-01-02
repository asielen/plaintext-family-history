"""
test_site_fact_notes.py: how firmly each key fact on a person page is known
(#705; TOOLING §7d, SPEC §21).

What a relative sees: each Key fact carries one record number per record
that supports it, each linking to that claim's own row on the record's page
(and the row links back). Only where it matters a word follows: "records
differ" or "settled", which opens a small pop-up with the fact's note and
links to it under "Notes on the facts": the versions with their records,
the day it was settled and by what, what was set aside. Under Sources, a
filter shows the versions set aside under their record.

What must hold: the rule is `_lib.fact_certainty`, beside `fha compare`'s
agree/disagree rule, so the page and the tool never tell two stories; every
record is held against every other; a record with no date or place is not
one that agrees; two claims from one record, or an index and the original
it was made from, count once; a proof argument alone settles nothing; no
word outside Key facts; the shared site's anchors carry no claim id; a
withheld source is only the "Restricted" footnote, and a set-aside version
from one never shows.

Run: py -3.14 -m pytest tests/test_site_fact_notes.py
"""

from __future__ import annotations

import hashlib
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
        # Easton and Fairview in one state, which rule each other out.
        found = self.level(rec('c-1', REGISTER, '1840-03-03', '1840-03-03'),
                           [rec('c-2', CENSUS, '1840-01-01', '1840-12-31', place='Easton, Ohio'),
                            rec('c-3', OBIT, '1840-01-01', '1840-12-31', place='Fairview, Ohio')])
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


def _key_facts(page: str) -> str:
    m = re.search(r'<dl class="summary">(.*?)</dl>', page, re.S)
    return m.group(1) if m else ''


def _fact(page: str, ftype: str) -> str:
    """One Key fact's dd."""
    m = re.search(rf'<dt id="fact-{ftype}">.*?</dt>\s*<dd>(.*?)</dd>', page, re.S)
    return m.group(1) if m else ''


def _note(page: str, ftype: str) -> str:
    m = re.search(rf'<li id="note-{ftype}"[^>]*>(.*?)<p class="fact-note-back">', page, re.S)
    return m.group(1) if m else ''


def _row_links(dd: str) -> list[tuple[str, str]]:
    return re.findall(r'<sup class="fn-ref"><a href="([^"]+)"[^>]*>(\d+)</a></sup>', dd)


def _cited_records(page: str, dd: str) -> list[str]:
    """The record page each of a fact's numbers stands for: a number goes
    to its row in Records (`#fn-N`), and the row links the record."""
    out = []
    for href, n in _row_links(dd):
        assert href == f'#fn-{n}', href
        row = re.search(rf'<li class="rrow[^"]*" id="fn-{n}"[^>]*>.*?<span class="rrow-main"><a href="([^"]+)"',
                        page, re.S)
        out.append(row.group(1) if row else '')
    return out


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
        (about 1840); an obituary source with no claim yet."""
        self.config(f'root_person: {THOMAS}\n')
        self.person(THOMAS, 'Thomas Edward Hartley', sex='M')
        self.source(REGISTER, 'Easton birth register', date='1840')
        self.dated('c-aaaaaaaaaa', REGISTER, '1840-03-03', '1840-03-03', '1840-03-03')
        self.source(CENSUS, '1850 census', source_type='census', date='1850')
        self.dated('c-bbbbbbbbbb', CENSUS, '1840~', '1839-01-01', '1841-12-31')
        self.source(OBIT, 'Fairview Herald obituary', source_type='newspaper', date='1920')

    def proof(self, sid, title, body=''):
        """A proof argument concluding Thomas was born 3 March 1840."""
        self.source(sid, title, source_type='proof-argument')
        if body:
            path = self.root / f'sources/proof-argument/src_{sid}.md'
            path.write_text(path.read_text(encoding='utf-8') + body, encoding='utf-8')
        self.dated('c-' + sid[2:], sid, '1840-03-03', '1840-03-03', '1840-03-03')

    def test_each_record_of_a_fact_has_its_number_linking_to_its_row(self):
        self.seed()
        self.build()
        page = self.person_page()
        links = _row_links(_fact(page, 'birth'))
        self.assertEqual([n for _href, n in links], ['1', '2'])
        # Each number goes to the row of the same number in Records
        # (docs/DESIGN.md "Source citations"; audit P5), whose title opens
        # the record.
        self.assertEqual(_cited_records(page, _fact(page, 'birth')),
                         [f'../sources/{REGISTER}.html', f'../sources/{CENSUS}.html'])
        # The numbers are the Records rows'.
        self.assertRegex(page, r'(?s)<li class="rrow" id="fn-1"[^>]*>.*?<span class="rrow-num">1</span>.*?'
                               r'<a href="\.\./sources/s-aaaaaaaaaa\.html">Easton birth register')
        # Two records that agree need no word and no note; no claim id shows.
        self.assertNotIn('fact-word', page)
        self.assertNotIn('Notes on the facts', page)
        self.assertNotIn('c-aaaaaaaaaa', page)
        # The row offers the way back to the fact.
        row = self.page(f'sources/{REGISTER}.html')
        self.assertIn(f'<span class="row-back"><a href="../persons/{THOMAS}.html#fact-birth">'
                      'Back to Thomas Edward Hartley</a></span>', row)

    def test_records_that_differ_get_a_word_and_a_note_by_version(self):
        self.seed()
        self.dated('c-eeeeeeeeee', OBIT, '1838', '1838-01-01', '1838-12-31', confidence='low')
        self.build()
        page = self.person_page()
        dd = _fact(page, 'birth')
        self.assertIn('<a class="fact-word fact-word-disagree" href="#note-birth" '
                      'data-fact-note="note-birth">records differ</a>', dd)
        self.assertEqual(len(_row_links(dd)), 2)   # the version the page shows
        note = _note(page, 'birth')
        self.assertIn('The records disagree.', note)
        self.assertRegex(note, r'<span class="fact-version">3 March 1840</span>: '
                               r'<a href="\.\./sources/s-aaaaaaaaaa\.html#r-[0-9a-f]{8}">Easton birth register</a>, '
                               r'<a href="[^"]+">1850 census</a>\.')
        self.assertRegex(note, r'<span class="fact-version">1838</span>: <a href="[^"]+">'
                               r'Fairview Herald obituary</a> \(low confidence\)\.')
        self.assertIn('The page shows 3 March 1840. Not settled yet.', note)
        self.assertIn('<script src="../vendor/fha-facts.js" defer></script>', page)
        self.assertLess(page.index('id="fact-notes"'), page.index('id="records"'))

    def test_a_version_many_records_give_folds_the_ones_past_three(self):
        """Twelve censuses that agree were twelve titles in one sentence."""
        self.seed()   # two records give 3 March 1840
        self.dated('c-eeeeeeeeee', OBIT, '1838', '1838-01-01', '1838-12-31', confidence='low')

        def more(n):
            sid = f's-dddddddd{n:02d}'
            self.source(sid, f'Letter {n}', source_type='letter', date='1880')
            self.dated(f'c-dddddddd{n:02d}', sid, '1840-03-03', '1840-03-03', '1840-03-03')

        def titles(text):
            return re.findall(r'<a href="[^"]+">([^<]+)</a>', text)
        more(1)
        more(2)
        self.build()
        note = _note(self.person_page(), 'birth')
        self.assertNotIn('note-more', note)   # four: "and 1 more" saves nothing
        more(3)
        self.build()
        line = re.search(r'3 March 1840</span>: (.*?)</li>', _note(self.person_page(), 'birth'), re.S).group(1)
        shown, rest = line.split('<details class="note-more"><summary>and 2 more</summary>')
        self.assertEqual((len(titles(shown)), len(titles(rest))), (3, 2))
        self.assertTrue(rest.strip().endswith('</details>.'), rest)
        self.assertEqual(len(set(titles(line))), 5)

    def test_a_place_only_record_is_not_listed_as_supporting_a_day(self):
        # A census that says only "Kansas" fits the 3 March 1840 version, but
        # it gives no day, so the note must not print it under that date.
        self.seed()
        self.dated('c-eeeeeeeeee', OBIT, '1838', '1838-01-01', '1838-12-31', confidence='low')
        self.source(CENSUS2, '1860 census', source_type='census', date='1860')
        self.dated('c-cccccccccc', CENSUS2, '', None, None, place='Kansas')
        self.build()
        note = _note(self.person_page(), 'birth')
        self.assertRegex(note, r'<span class="fact-version">3 March 1840, Kansas</span>: '
                               r'<a href="[^"]+">Easton birth register</a>, '
                               r'<a href="[^"]+">1850 census</a>\.')
        self.assertRegex(note, r'Gives the place only: <a href="[^"]+">1860 census</a>\.')

    def test_a_settled_fact_names_the_ruling_and_lists_the_version_set_aside(self):
        self.seed()
        self.dated('c-eeeeeeeeee', OBIT, '1838', '1838-01-01', '1838-12-31', status='disputed',
                   reviewed='2026-10-04')
        self.build()
        page = self.person_page()
        self.assertIn('>settled</a>', _fact(page, 'birth'))
        note = _note(page, 'birth')
        self.assertRegex(note, r'Settled 4 October 2026, by <a href="\.\./sources/s-aaaaaaaaaa\.html#r-'
                               r'[0-9a-f]{8}">Easton birth register</a> \(Fairview Herald obituary: 1838\)\.')
        self.assertIn('<a href="#set-aside">See it under Records</a>', note)
        # Under Records: the switch, the version under its record, and the
        # fold for a reader without script.
        self.assertIn('data-aside-switch hidden>', page)
        self.assertIn('<button type="button" data-aside="all" aria-pressed="false">Including set aside</button>', page)
        only = re.search(r'<ul class="set-aside-rows set-aside-only">(.*?)</ul>\s*</li>', page, re.S).group(1)
        self.assertIn(f'<a href="../sources/{OBIT}.html">Fairview Herald obituary</a>', only)
        self.assertIn('&ldquo;birth 1838&rdquo;, <span class="set-aside-word">set aside</span> '
                      '4 October 2026', only)
        self.assertIn('<noscript>\n  <details class="set-aside" id="set-aside">', page)

    def test_a_set_aside_version_sits_under_its_record_in_the_sources_list(self):
        self.seed()
        self.dated('c-ffffffffff', CENSUS, '1837', '1837-01-01', '1837-12-31', status='superseded',
                   reviewed='2026-10-04')
        self.build()
        page = self.person_page()
        census = re.search(r'<li class="rrow" id="fn-2"[^>]*>(.*?)</li>\s*(?:<li class="rrow|</ul>)', page, re.S).group(1)
        self.assertIn('<ul class="set-aside-rows">', census)
        self.assertIn('&ldquo;birth 1837&rdquo;', census)

    def test_why_links_only_the_proof_that_set_it_aside(self):
        self.seed()
        self.dated('c-eeeeeeeeee', OBIT, '1838', '1838-01-01', '1838-12-31', status='superseded',
                   reviewed='2026-10-04')
        self.dated('c-ffffffffff', OBIT, '1837', '1837-01-01', '1837-12-31', status='suggested')
        self.proof('s-kkkkkkkkkk', 'An unrelated argument')
        self.proof(PROOF, 'Why Thomas was born in 1840',
                   body='\nThe obituary [[c-eeeeeeeeee]] is forty years late.\n')
        rel = f'sources/proof-argument/src_{PROOF}.md'
        self.conn.execute("INSERT INTO citations(token, kind, path, line) VALUES (?, 'C', ?, 12)",
                          ('c-eeeeeeeeee', rel))
        self.build()
        page = self.person_page()
        only = re.search(r'<ul class="set-aside-rows set-aside-only">(.*?)</ul>\s*</li>', page, re.S).group(1)
        self.assertIn(f'set aside</span> 4 October 2026 (<a href="../sources/{PROOF}.html">why</a>)', only)
        self.assertNotIn('s-kkkkkkkkkk.html">why', page)
        self.assertNotIn('1837', page)   # a suggested claim is not set aside

    def test_a_proof_argument_alone_is_no_ruling(self):
        self.seed()
        self.proof(PROOF, 'Why Thomas was born in 1840')
        self.build()
        page = self.person_page()
        self.assertNotIn('fact-word', page)
        self.assertEqual(len(_row_links(_fact(page, 'birth'))), 3)

    def test_a_record_with_no_date_or_place_is_not_a_record_that_agrees(self):
        self.seed()
        self.dated('c-eeeeeeeeee', OBIT, None, None, None)
        self.build()
        dd = _fact(self.person_page(), 'birth')
        self.assertNotIn(OBIT, dd)

    def test_an_index_and_the_original_it_was_made_from_count_once(self):
        # The index names the original it was made from in its own record
        # (`original.obtained:`), read from the file by the build.
        self.seed()
        self.source(INDEX, 'Easton register index', source_type='vital-record',
                    extra=f'source_class: derivative\noriginal:\n  repository: Easton clerk\n'
                          f'  obtained: "[[{REGISTER}]]"')
        self.conn.execute("UPDATE sources SET source_class = 'derivative' WHERE id = ?", (INDEX,))
        self.dated('c-gggggggggg', INDEX, '1840-03-03', '1840-03-03', '1840-03-03')
        self.conn.execute("DELETE FROM claims WHERE id = 'c-bbbbbbbbbb'")
        self.dated('c-eeeeeeeeee', OBIT, '1838', '1838-01-01', '1838-12-31')
        self.build()
        note = _note(self.person_page(), 'birth')
        self.assertIn('Two records disagree.', note)
        self.assertIn('Easton register index</a> (made from Easton birth register, counted once)', note)

    def test_a_record_withheld_for_a_living_person_cites_only_the_withheld_footnote(self):
        # A photograph naming a living person stays home even with a kept
        # fact (a letter would keep its page, SPEC 21); its citation reads
        # "Withheld", never "Restricted", which is the owner's own mark.
        self.seed()
        self.person(base.LIVE, 'Walter Livesey', living='true', sex='M')
        self.source(SEALED, 'Livesey family photograph', source_type='photo')
        self.dated('c-hhhhhhhhhh', SEALED, '1840', '1840-01-01', '1840-12-31')
        self.claim('c-jjjjjjjjjj', SEALED, 'residence', '1990', [base.LIVE])
        self.build()
        page = self.person_page()
        dd = _fact(page, 'birth')
        n = re.search(r'<a href="#fn-(\d+)" aria-label="Source \d+: Withheld[^"]*">\1</a>', dd).group(1)
        # Its link is named only as withheld, as the Sources list names it.
        self.assertIn(f'aria-label="Source {n}: Withheld from this publication', dd)
        self.assertIn(f'<li class="rrow is-restricted" id="fn-{n}" data-f-type="Withheld" data-s-num="{n}">'
                      '<span class="rrow-pic" aria-hidden="true"></span><span class="rrow-date">'
                      f'<span class="rrow-num">{n}</span></span><span class="rrow-main">'
                      '<span class="redacted">Withheld from this publication', page)
        self.assertNotIn('Restricted', page)
        self.assertNotIn('Livesey', page)

    def test_a_set_aside_version_from_a_withheld_record_stays_off_the_page(self):
        self.seed()
        self.person(base.LIVE, 'Walter Livesey', living='true', sex='M')
        self.source(SEALED, 'Livesey family letter', source_type='letter')
        self.dated('c-hhhhhhhhhh', SEALED, '1838', '1838-01-01', '1838-12-31', status='disputed',
                   reviewed='2026-10-04')
        self.claim('c-jjjjjjjjjj', SEALED, 'residence', '1990', [base.LIVE])
        self.build()
        page = self.person_page()
        self.assertNotIn('settled', _fact(page, 'birth'))
        self.assertNotIn('set-aside', page)
        self.assertNotIn('Restricted', page)

    def test_a_hard_restricted_record_never_makes_a_fact_differ(self):
        self.seed()
        self.source(SEALED, 'Sealed adoption file', restricted=1)
        self.dated('c-hhhhhhhhhh', SEALED, '1838', '1838-01-01', '1838-12-31')
        self.build()
        page = self.person_page()
        self.assertNotIn('Sealed adoption', page)
        self.assertNotIn('fact-word', page)

    def test_the_owners_preview_names_the_row_by_its_claim(self):
        self.seed()
        out = self.root / 'linked'
        self.build(linked=True, out=out)
        page = self.person_page(out)
        dd = _fact(page, 'birth')
        self.assertEqual(_cited_records(page, dd)[0], f'../sources/{REGISTER}.html')
        self.assertIn('<tr id="c-aaaaaaaaaa"', self.page(f'sources/{REGISTER}.html', out))

    def test_no_word_outside_key_facts_and_prose_cites_the_claims_row(self):
        self.seed()
        self.dated('c-eeeeeeeeee', OBIT, '1838', '1838-01-01', '1838-12-31')
        path = next((self.root / 'people').glob(f'*_{THOMAS}.md'))
        path.write_text(path.read_text(encoding='utf-8')
                        + '\n## Biography\n\nThomas was born in 1840. [[c-aaaaaaaaaa]]\n',
                        encoding='utf-8')
        self.build()
        page = self.person_page()
        outside = page.replace(_key_facts(page), '')
        notes = re.search(r'<ul class="fact-notes">.*?</ul>\s*(?=</section>)', page, re.S).group(0)
        outside = outside.replace(notes, '')
        # The footer's link to the "Where the records differ" page is not a note.
        outside = re.sub(r'<p class="footer-row">.*?</p>', '', outside, flags=re.S)
        self.assertNotIn('fact-word', outside)
        self.assertNotIn('records differ', outside)
        self.assertNotIn('settled', outside.lower().replace('unsettled', ''))
        bio = re.search(r'Thomas was born in 1840\.(.*?)</p>', page, re.S).group(1)
        self.assertRegex(bio, r'<sup class="fn-ref"><a href="#fn-1"[^>]*>1</a></sup>')

    def test_a_row_goes_back_only_to_a_fact_key_facts_shows(self):
        # Key facts shows died or buried, never both, and one marriage: a
        # burial row of someone whose death is known, or another couple's
        # marriage, has nothing to go back to.
        self.seed()
        self.dated('c-kkkkkkkkkk', OBIT, '1920', '1920-01-01', '1920-12-31', ctype='death')
        self.dated('c-mmmmmmmmmm', OBIT, '1920', '1920-01-01', '1920-12-31', ctype='burial')
        self.person(MARGARET, 'Margaret A. Cole', sex='F')
        self.person(base.JOSEFA, 'Josefa Nuñez', sex='F')
        self.marriage('c-nnnnnnnnna', REGISTER, THOMAS, MARGARET)
        self.marriage('c-nnnnnnnnnb', CENSUS, THOMAS, base.JOSEFA)
        self.build()

        def back(sid, cid):
            """The row of one claim on its record's page."""
            anchor = 'r-' + hashlib.sha1(cid.encode()).hexdigest()[:8]
            return re.search(rf'<tr id="{anchor}".*?</tr>',
                             self.page(f'sources/{sid}.html'), re.S).group(0)
        self.assertIn('#fact-death">Back to Thomas', back(OBIT, 'c-kkkkkkkkkk'))
        self.assertNotIn('Back to', back(OBIT, 'c-mmmmmmmmmm'))
        self.assertIn(f'{THOMAS}.html#fact-marriage">Back to Thomas', back(REGISTER, 'c-nnnnnnnnna'))
        other = back(CENSUS, 'c-nnnnnnnnnb')
        self.assertNotIn('Back to Thomas', other)
        self.assertIn(f'{base.JOSEFA}.html#fact-marriage">Back to Josefa', other)

    def test_the_note_says_what_the_key_facts_row_shows_and_no_more(self):
        # The census gives a place the register does not; Key facts shows
        # the register's date alone, so the note must not promise a place.
        self.seed()
        self.conn.execute("UPDATE claims SET place_text = 'Easton' WHERE id = 'c-bbbbbbbbbb'")
        self.dated('c-eeeeeeeeee', OBIT, '1838', '1838-01-01', '1838-12-31')
        self.build()
        page = self.person_page()
        self.assertNotIn('Easton', _fact(page, 'birth').split('fn-ref')[0])
        self.assertIn('The page shows 3 March 1840. Not settled yet.', _note(page, 'birth'))

    def test_every_record_number_goes_to_its_row_in_records(self):
        # A number with no claim behind it goes to its row in Records, as one
        # with a claim does (docs/DESIGN.md "Source citations"; audit P5):
        # the row names the record and opens its page, and the list turns
        # to the page of rows that holds it.
        self.seed()
        path = next((self.root / 'people').glob(f'*_{THOMAS}.md'))
        path.write_text(path.read_text(encoding='utf-8')
                        + f'\n## Biography\n\nThomas was counted in 1850. [[{CENSUS}]]\n',
                        encoding='utf-8')
        self.build()
        page = self.person_page()
        bio = re.search(r'Thomas was counted in 1850\.(.*?)</p>', page, re.S).group(1)
        self.assertRegex(bio, r'<sup class="fn-ref"><a href="#fn-2"[^>]*>2</a></sup>')
        self.assertEqual(_cited_records(page, bio), [f'../sources/{CENSUS}.html'])
        # Every number on the page has its row.
        for n in set(re.findall(r'<a href="#fn-(\d+)"', page)):
            self.assertIn(f'id="fn-{n}"', page)
        self.assertNotRegex(page, r'<sup class="fn-ref"><a href="\.\./')

    def seed_outlier(self, census_status='accepted'):
        """Thomas's birth from two censuses (about 1840) and a low-confidence
        obituary that is more exact (12 March 1838)."""
        self.config(f'root_person: {THOMAS}\n')
        self.person(THOMAS, 'Thomas Edward Hartley', sex='M')
        self.source(CENSUS, '1850 census', source_type='census', date='1850')
        self.dated('c-bbbbbbbbbb', CENSUS, '1840~', '1839-01-01', '1841-12-31',
                   status=census_status, reviewed='2026-10-04')
        self.source(CENSUS2, '1880 census', source_type='census', date='1880')
        self.dated('c-cccccccccc', CENSUS2, '1840~', '1839-01-01', '1841-12-31',
                   status=census_status, reviewed='2026-10-04')
        self.source(OBIT, 'Fairview Herald obituary', source_type='newspaper', date='1920')
        self.dated('c-eeeeeeeeee', OBIT, '1838-03-12', '1838-03-12', '1838-03-12',
                   confidence='low')
        self.dated('c-kkkkkkkkkk', OBIT, '1920', '1920-01-01', '1920-12-31', ctype='death')

    def test_the_page_leads_with_the_version_more_records_support(self):
        # The obituary is more exact but low confidence; the two censuses
        # agree. The page, the years under the name and the charts lead with
        # about 1840, and the note still lists the obituary.
        self.seed_outlier()
        self.build()
        page = self.person_page()
        dd = _fact(page, 'birth')
        self.assertIn('records differ', dd)
        self.assertNotIn('1838', dd)
        self.assertEqual(_cited_records(page, dd),
                         [f'../sources/{CENSUS}.html', f'../sources/{CENSUS2}.html'])
        note = _note(page, 'birth')
        self.assertRegex(note, r'<span class="fact-version">12 March 1838</span>: <a href="[^"]+">'
                               r'Fairview Herald obituary</a> \(low confidence\)\.')
        self.assertIn('The page shows about 1840. Not settled yet.', note)
        years = re.search(r'<span class="person-years">(.*?)</span>', page).group(1)
        self.assertNotIn('1838', years)
        self.assertIn('1840', years)
        self.assertNotIn('1838', (self.out / 'data' / 'chart-data.js').read_text(encoding='utf-8'))

    def test_a_record_that_fits_both_versions_supports_both(self):
        # The 1850 census's "1838/1841" fits the obituary and the 1880
        # census alike. It counts for both, so the two censuses lead and
        # the note says the page shows about 1840.
        self.config(f'root_person: {THOMAS}\n')
        self.person(THOMAS, 'Thomas Edward Hartley', sex='M')
        self.source(OBIT, 'Fairview Herald obituary', source_type='newspaper', date='1920')
        self.dated('c-eeeeeeeeee', OBIT, '1838-03-12', '1838-03-12', '1838-03-12',
                   confidence='low')
        self.source(CENSUS2, '1880 census', source_type='census', date='1880')
        self.dated('c-cccccccccc', CENSUS2, '1840~', '1839-01-01', '1841-12-31')
        self.source(CENSUS, '1850 census', source_type='census', date='1850')
        self.dated('c-bbbbbbbbbb', CENSUS, '1838/1841', '1838-01-01', '1841-12-31')
        self.build()
        page = self.person_page()
        self.assertNotIn('1838', _fact(page, 'birth').split('fn-ref')[0])
        self.assertIn('The page shows about 1840. Not settled yet.', _note(page, 'birth'))
        self.assertIn('1840', re.search(r'<span class="person-years">(.*?)</span>', page).group(1))

    def test_the_owners_ruling_still_decides_what_the_page_shows(self):
        # He set the two censuses aside: the obituary is now the only
        # accepted version, so the page shows it, settled.
        self.seed_outlier(census_status='disputed')
        self.build()
        page = self.person_page()
        dd = _fact(page, 'birth')
        self.assertIn('>settled</a>', dd)
        self.assertEqual(_cited_records(page, dd), [f'../sources/{OBIT}.html'])
        self.assertIn('1838', re.search(r'<span class="person-years">(.*?)</span>', page).group(1))

    def test_a_page_with_no_key_facts_has_no_notes(self):
        self.config(f'root_person: {THOMAS}\n')
        self.person(THOMAS, 'Thomas Edward Hartley', sex='M')
        self.build()
        page = self.person_page()
        self.assertNotIn('fact-notes', page)
        self.assertNotIn('fha-facts.js', page)


class PopUpRulesTests(unittest.TestCase):
    """The pop-up's open/close rules (`reduce` in vendor/fha-facts.js), run
    in node: the pointer can cross the gap to the pop-up, a tap opens it
    rather than jumping down the page, and Esc gives focus back."""

    @classmethod
    def setUpClass(cls):
        if shutil.which('node') is None:
            raise unittest.SkipTest('node is not installed')
        r = subprocess.run(['node', str(ROOT / 'tests' / 'js' / 'facts_harness.js')],
                           capture_output=True, text=True, check=True)
        cls.out = json.loads(r.stdout)

    def opens(self, name):
        return [s['open'] for s in self.out[name]]

    def test_the_pointer_can_reach_the_pop_up(self):
        self.assertEqual(self.opens('mouse_crosses_the_gap'), ['note-birth'] * 4)
        self.assertEqual(self.opens('mouse_leaves'), ['note-birth', 'note-birth', None])
        self.assertGreaterEqual(self.out['delay'], 200)

    def test_a_tap_opens_it_and_a_tap_elsewhere_closes_it(self):
        self.assertEqual(self.opens('tap_opens_then_outside_closes'),
                         [None, 'note-birth', 'note-birth', 'note-birth', None])

    def test_escape_closes_it_and_gives_focus_back(self):
        self.assertEqual(self.out['escape_returns_focus'][-1],
                         {'open': None, 'closing': False, 'refocus': 'note-death'})
        self.assertEqual(self.opens('focus_leaves'), ['note-death', None])


if __name__ == '__main__':
    unittest.main()
