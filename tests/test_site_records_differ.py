"""
test_site_records_differ.py: the "Where the records differ" page of the
family site (records-differ.html; SPEC §8.5, TOOLING §12).

What a relative sees: one page, linked from every page's menu beside
Questions, listing every key fact whose records still disagree, grouped by
person. Each fact gives its versions with the records behind each, and a
link to the note on the person's page. When nothing is unsettled the page
says so.

What must hold: a fact is listed exactly when its Key facts row says
"records differ" (`_lib.fact_certainty`, the rule the person page and
`fha compare` share); accepted records only, so a suggested draft never
makes a fact differ and a set-aside version settles it; and the shared
site's rules hold, so a living person, a restricted record and a record
not cleared for publication never appear, and a record withheld for naming
a living person shows only as "a restricted record".

Run: py -3.14 -m pytest tests/test_site_records_differ.py
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import test_site_fact_notes as fn  # noqa: E402  (its fixture helpers)
import test_site_search as base  # noqa: E402

THOMAS = base.THOMAS
MARGARET = base.MARGARET
LIVE = base.LIVE
REGISTER, CENSUS, OBIT, SEALED = fn.REGISTER, fn.CENSUS, fn.OBIT, fn.SEALED
PAGE = 'records-differ.html'


class RecordsDifferPageTests(base._Base):
    seed = fn.FactNotesPageTests.seed

    def page(self, rel=PAGE, out=None) -> str:
        return ((out or self.out) / rel).read_text(encoding='utf-8')

    def dated(self, cid, sid, edtf, lo, hi, *, ctype='birth', place=None, status='accepted',
              confidence='medium', reviewed=None, pid=THOMAS):
        self.claim(cid, sid, ctype, edtf, [pid], status=status)
        self.conn.execute('UPDATE claims SET value = ?, date_min = ?, date_max = ?, place_text = ?, '
                          'confidence = ?, reviewed = ? WHERE id = ?',
                          (f'{ctype} {edtf}', lo, hi, place, confidence, reviewed, cid))

    def differ(self):
        """Thomas's birth: a register and a census say 1840, an obituary 1838."""
        self.seed()
        self.dated('c-eeeeeeeeee', OBIT, '1838', '1838-01-01', '1838-12-31', confidence='low')

    def test_a_birth_whose_records_differ_is_listed_with_its_versions(self):
        self.differ()
        self.build()
        html = self.page()
        self.assertRegex(html, r'<h1(?: class="has-symbol")?>(?:<img class="page-symbol[^>]*>)?Where the records differ</h1>')
        self.assertIn(f'<a href="persons/{THOMAS}.html">Thomas Edward Hartley</a>', html)
        self.assertIn('Birth', html)
        # Each version with the records behind it, each record opening its
        # claim's own row on the record's page.
        self.assertRegex(html, r'<p class="differ-label">3 March 1840</p>\s*<p class="differ-records">'
                               r'<a href="sources/s-aaaaaaaaaa\.html#r-[0-9a-f]{8}">Easton birth register</a>, '
                               r'<a href="sources/s-cccccccccc\.html#r-[0-9a-f]{8}">1850 census</a>\.')
        self.assertRegex(html, r'<p class="differ-label">1838</p>\s*<p class="differ-records">'
                               r'<a href="sources/s-eeeeeeeeee\.html#r-[0-9a-f]{8}">Fairview Herald obituary</a>'
                               r' \(low confidence\)\.')
        # The full note is on the person's page.
        self.assertIn(f'<a href="persons/{THOMAS}.html#note-birth">', html)
        self.assertIn(f'id="note-birth"', self.page(f'persons/{THOMAS}.html'))
        # No claim id, and no word about which version the person page leads with.
        self.assertNotIn('c-aaaaaaaaaa', html)
        self.assertNotIn('The page shows', html)

    def test_versions_are_listed_oldest_first_not_by_which_the_page_shows(self):
        self.differ()
        self.build()
        html = self.page()
        self.assertLess(html.index('>1838</p>'), html.index('>3 March 1840</p>'))

    def test_the_person_row_does_not_say_which_year_the_page_picks(self):
        # The years are one of the answers in dispute; the row names none.
        self.differ()
        self.build()
        html = self.page()
        self.assertNotIn('born 3 March 1840', html)
        self.assertNotIn('born 1838', html)

    def test_the_footer_links_the_page_beside_questions(self):
        self.differ()
        self.build()
        for rel in ('index.html', f'persons/{THOMAS}.html', PAGE):
            self.assertIn('records-differ.html">Where the records differ</a>', self.page(rel))
        self.assertIn('<a href="../records-differ.html">Where the records differ</a>',
                      self.page(f'persons/{THOMAS}.html'))

    def test_nothing_unsettled_says_so_plainly(self):
        self.seed()
        self.build()
        html = self.page()
        self.assertIn('class="empty"', html)
        self.assertIn('Nothing to look into just now', html)
        self.assertNotIn('Thomas Edward Hartley</a>', html.split('<main', 1)[1])

    def test_a_settled_fact_is_not_listed(self):
        self.seed()
        self.dated('c-eeeeeeeeee', OBIT, '1838', '1838-01-01', '1838-12-31', status='disputed',
                   reviewed='2026-10-04')
        self.build()
        self.assertIn('Nothing to look into just now', self.page())

    def test_an_unreviewed_draft_never_makes_a_fact_differ(self):
        self.seed()
        self.dated('c-eeeeeeeeee', OBIT, '1838', '1838-01-01', '1838-12-31', status='suggested')
        self.build()
        html = self.page()
        self.assertIn('Nothing to look into just now', html)
        self.assertNotIn('Fairview Herald', html)

    def test_a_burial_is_listed_only_where_key_facts_shows_it(self):
        # Key facts shows died or buried, never both.
        self.seed()
        self.dated('c-kkkkkkkkkk', OBIT, '1920', '1920-01-01', '1920-12-31', ctype='death')
        self.dated('c-mmmmmmmmmm', OBIT, '1920', '1920-01-01', '1920-12-31', ctype='burial')
        self.dated('c-nnnnnnnnnn', CENSUS, '1925', '1925-01-01', '1925-12-31', ctype='burial')
        self.build()
        self.assertIn('Nothing to look into just now', self.page())

    def test_a_living_person_is_never_on_the_shared_page(self):
        self.seed()
        self.person(LIVE, 'Walter Livesey', living='true', sex='M')
        self.dated('c-pppppppppp', REGISTER, '1951', '1951-01-01', '1951-12-31', pid=LIVE)
        self.dated('c-qqqqqqqqqq', CENSUS, '1949', '1949-01-01', '1949-12-31', pid=LIVE)
        self.build()
        html = self.page()
        self.assertNotIn('Livesey', html)
        self.assertNotIn(LIVE, html)
        self.assertIn('Nothing to look into just now', html)
        # The owner's own preview lists him.
        out = self.root / 'linked'
        self.build(linked=True, out=out)
        self.assertIn('Walter Livesey', self.page(out=out))

    def test_a_restricted_record_never_makes_a_fact_differ(self):
        self.seed()
        self.source(SEALED, 'Sealed adoption file', restricted=1)
        self.dated('c-hhhhhhhhhh', SEALED, '1838', '1838-01-01', '1838-12-31')
        self.build()
        html = self.page()
        self.assertNotIn('Sealed adoption', html)
        self.assertIn('Nothing to look into just now', html)

    def test_a_record_not_cleared_for_publication_never_makes_a_fact_differ(self):
        self.seed()
        self.source(SEALED, 'Private letter', source_type='letter')
        self.conn.execute('UPDATE sources SET publication_ok = 0 WHERE id = ?', (SEALED,))
        self.dated('c-hhhhhhhhhh', SEALED, '1838', '1838-01-01', '1838-12-31')
        self.build()
        html = self.page()
        self.assertNotIn('Private letter', html)
        self.assertIn('Nothing to look into just now', html)

    def test_a_record_naming_a_living_person_with_a_kept_fact_is_cited(self):
        # SPEC 21: the source of a kept claim keeps its page and citation;
        # the living person on it is never listed, linked or labelled.
        self.seed()
        self.person(LIVE, 'Walter Livesey', living='true', sex='M')
        self.source(SEALED, 'Family letter', source_type='letter')
        self.dated('c-hhhhhhhhhh', SEALED, '1838', '1838-01-01', '1838-12-31')
        self.claim('c-jjjjjjjjjj', SEALED, 'residence', '1990', [LIVE])
        self.build()
        html = self.page()
        self.assertRegex(html, r'<p class="differ-label">1838</p>\s*<p class="differ-records">'
                               rf'<a href="sources/{SEALED}\.html#r-[0-9a-f]+">Family letter</a>\.</p>')
        self.assertNotIn('Livesey', html)
        self.assertNotIn(LIVE, html)

    def test_a_record_withheld_for_naming_a_living_person_reads_withheld(self):
        # A photograph naming a living person stays home even with a kept
        # fact; it is "withheld", never "restricted", the owner's own mark.
        self.seed()
        self.person(LIVE, 'Walter Livesey', living='true', sex='M')
        self.source(SEALED, 'Livesey family photograph', source_type='photo')
        self.dated('c-hhhhhhhhhh', SEALED, '1838', '1838-01-01', '1838-12-31')
        self.claim('c-jjjjjjjjjj', SEALED, 'residence', '1990', [LIVE])
        self.build()
        html = self.page()
        self.assertRegex(html, r'<p class="differ-label">1838</p>\s*<p class="differ-records">a withheld record\.</p>')
        self.assertNotIn('Livesey', html)
        self.assertNotIn(SEALED, html)

    def test_two_withheld_records_in_one_version_are_named_once(self):
        self.seed()
        self.person(LIVE, 'Walter Livesey', living='true', sex='M')
        for sid, cid, rid in ((SEALED, 'c-hhhhhhhhhh', 'c-jjjjjjjjjj'),
                              ('s-kkkkkkkkkk', 'c-kkkkkkkkkk', 'c-mmmmmmmmmm')):
            self.source(sid, 'Livesey family photograph', source_type='photo')
            self.dated(cid, sid, '1838', '1838-01-01', '1838-12-31')
            self.claim(rid, sid, 'residence', '1990', [LIVE])
        self.build()
        html = self.page()
        self.assertRegex(html, r'<p class="differ-label">1838</p>\s*<p class="differ-records">withheld records\.</p>')
        self.assertNotIn('a withheld record, a withheld record', html)

    def test_people_are_listed_by_name(self):
        self.differ()
        self.person(MARGARET, 'Margaret A. Cole', sex='F')
        self.dated('c-rrrrrrrrrr', REGISTER, '1845', '1845-01-01', '1845-12-31', pid=MARGARET)
        self.dated('c-ssssssssss', CENSUS, '1843', '1843-01-01', '1843-12-31', pid=MARGARET)
        self.build()
        html = self.page()
        self.assertLess(html.index('Margaret A. Cole</a>'), html.index('Thomas Edward Hartley</a>'))

    def test_rebuild_is_byte_identical(self):
        self.differ()
        self.build()
        first = (self.out / PAGE).read_bytes()
        self.build()
        self.assertEqual(first, (self.out / PAGE).read_bytes())


if __name__ == '__main__':
    unittest.main()
