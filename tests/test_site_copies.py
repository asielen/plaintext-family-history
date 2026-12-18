"""Copies of one record on the family site (SPEC §8.5, Appendix A.6; TOOLING §12).

What a relative sees: Ethel Hartley's birth was typed on two cards, the
county clerk's and the state's copy, filed as two sources joined by
`copy_of:`. Her page lists them as one record with its copy, counts them as
one record, and a fact's note never counts them as two records that agree or
disagree. Each card's own page names the other copy. The chart of who shares
records with her counts the two cards as one shared record. Without the link
the cards are two records, as before.

The pages are built from a synthetic .cache/index.sqlite the way
tests/test_site_search.py does. Example-archive names only.
"""

import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import test_site_search as base   # noqa: E402  (its fixture helpers)

ETHEL = 'p-aaaaaaaaaa'
THOMAS = 'p-bbbbbbbbbb'
COUNTY = 's-1111111111'
STATE = 's-2222222222'
CENSUS = 's-3333333333'


class _Copies(base._Base):
    def seed(self, link: bool = True) -> None:
        self.person(ETHEL, 'Ethel Hartley')
        self.person(THOMAS, 'Thomas Edward Hartley', sex='M')
        self.source(COUNTY, 'Birth card, county copy', date='1921')
        self.source(STATE, 'Birth card, state copy', date='1921',
                    extra=f'copy_of: {COUNTY}' if link else '')
        if link:
            self.conn.execute('INSERT INTO source_copies(source_id, copy_of) VALUES (?,?)',
                              (STATE, COUNTY))
        self.source(CENSUS, '1930 census, Fairview', source_type='census', date='1930')
        for cid, sid, year in (('c-1111111111', COUNTY, '1921'), ('c-2222222222', STATE, '1921'),
                               ('c-3333333333', CENSUS, '1922')):
            self.claim(cid, sid, 'birth', year, [ETHEL, THOMAS],
                       roles={ETHEL: 'child', THOMAS: 'parent'})

    def page(self, rel: str) -> str:
        return (self.out / rel).read_text(encoding='utf-8')

    def records_heading(self) -> str:
        m = re.search(r'<h2 class="section-heading"[^>]*>Records</h2><span class="sect-count">([^<]*)<',
                      self.page(f'persons/{ETHEL}.html'))
        self.assertIsNotNone(m)
        return m.group(1)

    def swarm_sources(self) -> int:
        page = self.page(f'persons/{ETHEL}.html')
        m = re.search(r'<script type="application/json" class="swarm-data">(.*?)</script>',
                      page, re.S)
        self.assertIsNotNone(m)
        return {n['id']: n for n in json.loads(m.group(1))['nodes']}[THOMAS]['s']


class PersonPageTests(_Copies):
    def test_the_copies_are_one_record_with_its_copy(self) -> None:
        self.seed()
        self.build()
        self.assertEqual(self.records_heading(), '2 records')
        page = self.page(f'persons/{ETHEL}.html')
        m = re.search(r'Another copy of this record: (.*?)</small>', page, re.S)
        self.assertIsNotNone(m, 'the row names the other copy')
        # The copy keeps its footnote anchor inside the row that holds it.
        self.assertRegex(m.group(1), r'<span id="fn-\d+"><a href="[^"]*s-\d+\.html">'
                                     r'Birth card, (county|state) copy</a> <sup>\d+</sup></span>')

    def test_without_the_link_they_are_two_records(self) -> None:
        self.seed(link=False)
        self.build()
        self.assertEqual(self.records_heading(), '3 records')
        self.assertNotIn('Another copy of this record', self.page(f'persons/{ETHEL}.html'))

    def test_a_fact_note_counts_the_copies_once(self) -> None:
        self.seed()
        self.build()
        page = self.page(f'persons/{ETHEL}.html')
        self.assertIn('Two records disagree.', page)
        self.assertIn('(another copy of Birth card, county copy, counted once)', page)

    def test_a_fact_note_without_the_link_counts_three(self) -> None:
        self.seed(link=False)
        self.build()
        page = self.page(f'persons/{ETHEL}.html')
        self.assertIn('The records disagree.', page)
        self.assertNotIn('another copy of', page)

    def test_the_shared_records_chart_counts_the_copies_once(self) -> None:
        self.seed()
        self.build()
        self.assertEqual(self.swarm_sources(), 2)

    def test_the_chart_without_the_link_counts_both_cards(self) -> None:
        self.seed(link=False)
        self.build()
        self.assertEqual(self.swarm_sources(), 3)


class DisagreeingCopyTests(_Copies):
    """The state's copy was typed 1922 where the county's card says 1921:
    folded into one row, the copy's differing reading stays on it."""

    def seed_typo(self) -> None:
        self.seed()
        self.conn.execute("UPDATE claims SET date_edtf = '1922', date_min = '1922-01-01', "
                          "date_max = '1922-01-01' WHERE id = 'c-2222222222'")
        self.conn.execute("UPDATE claims SET date_edtf = '1921', date_min = '1921-01-01', "
                          "date_max = '1921-01-01' WHERE id = 'c-3333333333'")

    def copy_row(self) -> str:
        page = self.page(f'persons/{ETHEL}.html')
        rows = re.findall(r'<li class="rrow".*?</li>\s*(?=<li class="rrow"|</ul>)', page, re.S)
        found = [r for r in rows if 'Another copy of this record' in r]
        self.assertEqual(len(found), 1)
        return found[0]

    def test_the_row_keeps_the_copys_differing_reading(self) -> None:
        self.seed_typo()
        self.build()
        row = self.copy_row()
        self.assertIn('rrow-differ', row)
        self.assertIn('says-conflicts', row)
        self.assertIn('<small>1922</small>', row.split('rrow-says', 1)[1])


class PartlyReadCopyTests(_Copies):
    """The county's card was read for Ethel's birth and the state's copy
    only for where the family lived: folded into one row, both facts stay on
    it and the row counts two facts."""

    def seed_split(self) -> None:
        self.person(ETHEL, 'Ethel Hartley')
        self.source(COUNTY, 'Birth card, county copy', date='1921')
        self.source(STATE, 'Birth card, state copy', date='1921', extra=f'copy_of: {COUNTY}')
        self.conn.execute('INSERT INTO source_copies(source_id, copy_of) VALUES (?,?)',
                          (STATE, COUNTY))
        self.source(CENSUS, '1930 census, Fairview', source_type='census', date='1930')
        self.claim('c-1111111111', COUNTY, 'birth', '1921', [ETHEL])
        self.claim('c-2222222222', STATE, 'residence', '1921', [ETHEL])
        self.claim('c-3333333333', CENSUS, 'census', '1930', [ETHEL])

    def test_the_row_keeps_every_copys_facts(self) -> None:
        self.seed_split()
        self.build()
        page = self.page(f'persons/{ETHEL}.html')
        rows = re.findall(r'<li class="rrow".*?</li>\s*(?=<li class="rrow"|</ul>)', page, re.S)
        found = [r for r in rows if 'Another copy of this record' in r]
        self.assertEqual(len(found), 1)
        says = found[0].split('rrow-says', 1)[1]
        self.assertIn('birth record', says)
        self.assertIn('residence record', says)
        self.assertIn('<span class="rrow-n">2 facts</span>', found[0])


    def test_one_fact_worded_two_ways_counts_once(self) -> None:
        # The two copies were drafted separately: the same birth, the same
        # year, in different words. The folded row gives it once.
        self.person(ETHEL, 'Ethel Hartley')
        self.source(COUNTY, 'Birth card, county copy', date='1921')
        self.source(STATE, 'Birth card, state copy', date='1921', extra=f'copy_of: {COUNTY}')
        self.conn.execute('INSERT INTO source_copies(source_id, copy_of) VALUES (?,?)',
                          (STATE, COUNTY))
        self.claim('c-1111111111', COUNTY, 'birth', '1921', [ETHEL])
        self.claim('c-2222222222', STATE, 'birth', '1921', [ETHEL])
        self.conn.execute("UPDATE claims SET value = 'Ethel Hartley was born in 1921' "
                          "WHERE id = 'c-2222222222'")
        self.build()
        page = self.page(f'persons/{ETHEL}.html')
        rows = re.findall(r'<li class="rrow".*?</li>\s*(?=<li class="rrow"|</ul>)', page, re.S)
        found = [r for r in rows if 'Another copy of this record' in r]
        self.assertEqual(len(found), 1)
        self.assertIn('<span class="rrow-n">1 fact</span>', found[0])
        self.assertNotIn('Ethel Hartley was born in 1921', found[0])

    def test_two_different_occupations_both_stay(self) -> None:
        # One copy was read for "farmer", the other for "carpenter", same
        # year and place: two facts, both kept on the folded row.
        self.person(ETHEL, 'Ethel Hartley')
        self.source(COUNTY, 'Birth card, county copy', date='1921')
        self.source(STATE, 'Birth card, state copy', date='1921', extra=f'copy_of: {COUNTY}')
        self.conn.execute('INSERT INTO source_copies(source_id, copy_of) VALUES (?,?)',
                          (STATE, COUNTY))
        self.claim('c-1111111111', COUNTY, 'occupation', '1921', [ETHEL])
        self.claim('c-2222222222', STATE, 'occupation', '1921', [ETHEL])
        self.conn.execute("UPDATE claims SET value = 'farmer' WHERE id = 'c-1111111111'")
        self.conn.execute("UPDATE claims SET value = 'carpenter' WHERE id = 'c-2222222222'")
        self.build()
        page = self.page(f'persons/{ETHEL}.html')
        rows = re.findall(r'<li class="rrow".*?</li>\s*(?=<li class="rrow"|</ul>)', page, re.S)
        found = [r for r in rows if 'Another copy of this record' in r]
        self.assertEqual(len(found), 1)
        self.assertIn('farmer', found[0])
        self.assertIn('carpenter', found[0])
        self.assertIn('<span class="rrow-n">2 facts</span>', found[0])

class PlacePageTests(_Copies):
    FAIRVIEW = 'l-aaaaaaaaaa'

    def place_records(self, link: bool) -> str:
        self.seed(link=link)
        self.place(self.FAIRVIEW, 'Fairview')
        self.conn.execute('UPDATE claims SET place_id = ?', (self.FAIRVIEW,))
        self.build()
        page = self.page(f'places/{self.FAIRVIEW}.html')
        m = re.search(r'<a href="#records">(\d+ records?)</a>', page)
        self.assertIsNotNone(m)
        return m.group(1)

    def test_the_copies_count_once(self) -> None:
        self.assertEqual(self.place_records(link=True), '2 records')
        self.assertIn('Another copy of this record', self.page(f'places/{self.FAIRVIEW}.html'))

    def test_without_the_link_they_count_twice(self) -> None:
        self.assertEqual(self.place_records(link=False), '3 records')

    def test_a_copy_is_not_listed_again_as_related(self) -> None:
        self.place_records(link=True)
        county = self.page(f'sources/{COUNTY}.html')
        related = county.split('id="related-head"', 1)[1] if 'id="related-head"' in county else ''
        self.assertNotIn(f'{STATE}.html', related)

    def test_an_unlinked_card_is_related(self) -> None:
        self.place_records(link=False)
        county = self.page(f'sources/{COUNTY}.html')
        self.assertIn(f'{STATE}.html', county.split('id="related-head"', 1)[1])


class SourcePageTests(_Copies):
    def test_each_copy_names_the_other(self) -> None:
        self.seed()
        self.build()
        county = self.page(f'sources/{COUNTY}.html')
        state = self.page(f'sources/{STATE}.html')
        self.assertRegex(county, r'Another copy of this record</dt><dd>.*Birth card, state copy')
        self.assertRegex(state, r'Another copy of this record</dt><dd>.*Birth card, county copy')
        self.assertNotIn('Another copy of this record', self.page(f'sources/{CENSUS}.html'))

    def test_the_next_record_is_never_its_own_copy(self) -> None:
        self.seed()
        self.conn.execute("UPDATE sources SET date_min = date_edtf || '-01-01', "
                          "date_max = date_edtf || '-12-31'")
        self.build()
        for sid in (COUNTY, STATE):
            page = self.page(f'sources/{sid}.html')
            m = re.search(r'class="step-next" rel="next" href="([^"]+)"', page)
            self.assertIsNotNone(m, sid)
            self.assertEqual(m.group(1), f'{CENSUS}.html')
        census = self.page(f'sources/{CENSUS}.html')
        m = re.search(r'class="step-prev" rel="prev" href="([^"]+)"', census)
        self.assertEqual(m.group(1), f'{COUNTY}.html')

    def test_a_withheld_copy_is_not_named(self) -> None:
        self.seed()
        self.conn.execute('UPDATE sources SET restricted = 1 WHERE id = ?', (STATE,))
        self.build()
        county = self.page(f'sources/{COUNTY}.html')
        self.assertNotIn('Another copy of this record', county)
        self.assertNotIn('state copy', county)

    def test_the_preview_names_a_withheld_copy(self) -> None:
        self.seed()
        self.conn.execute('UPDATE sources SET restricted = 1 WHERE id = ?', (STATE,))
        out = self.root / 'preview'
        self.build(linked=True, out=out)
        county = (out / 'sources' / f'{COUNTY}.html').read_text(encoding='utf-8')
        self.assertRegex(county, r'Another copy of this record</dt><dd>.*Birth card, state copy')


if __name__ == '__main__':
    unittest.main()
