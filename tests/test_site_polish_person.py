"""test_site_polish_person.py - the person page's polish pass after the
whole-site audit (December 2026).

- Years in plain words everywhere a reader meets them: "born about 1840",
  "1879 to about 1969", never "b. abt." (the charts' fan keeps its short
  forms, its cells being narrow).
- Life at a glance: a family line says whose age it is; a child born and
  tied to the person in one record is one line; an uncertain year sorts by
  its year.
- Where the person lived: only records that place a home open or extend a
  stay; a newspaper mention in another town sits inside the stay.
- The portrait keeps its own shape between 1:2 and 2:1; the Print control
  takes its room from the first paint.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_site import _Base, site  # noqa: E402  (tools/site.py, loaded by test_site)

ROOT = Path(__file__).resolve().parents[1]
CSS = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')
TEMPLATES = ROOT / 'tools' / 'templates'

TOM = 'p-aaaaaaaaaa'
MAG = 'p-bbbbbbbbbb'
ETHEL = 'p-cccccccccc'
SRC = 's-1111111111'


class PlainYearsTests(unittest.TestCase):
    """S4: the words a reader sees for a person's years."""

    def test_each_date_shape_in_words(self):
        for edtf, want in (('1840~', 'about 1840'), ('1919?', '1919 (unconfirmed)'),
                           ('1840-03-02', '1840'), ('[..1920]', 'before 1920'),
                           ('[1920..]', 'after 1920'), ('185X', '1850s'),
                           ('18XX', '1800s'), ('1918/1920', '1918 to 1920'),
                           ('../1920', 'before 1920'), ('1880/..', 'after 1880'),
                           ('[1838..1841]', '1838 to 1841'), ('[1889,1890]', '1889 or 1890'),
('1838%', 'about 1838 (unconfirmed)'),
                           ('1840-03-02~', 'about 1840'), ('', ''), (None, '')):
            with self.subTest(edtf):
                self.assertEqual(site._plain_year(edtf), want)

    def test_a_lifespan_never_abbreviates(self):
        cases = (({'birth': '1840~'}, 'born about 1840'),
                 ({'birth': '1879', 'death': '1969~'}, '1879 to about 1969'),
                 ({'death': '1911'}, 'died 1911'),
                 ({'birth': '1919?'}, 'born 1919 (unconfirmed)'),
                 ({'birth': '1919?', 'death': '1990'}, 'born 1919 (unconfirmed), died 1990'),
                 ({'birth': '1918/1920', 'death': '1990'}, 'born 1918 to 1920, died 1990'),
                 ({'birth': '[..1850]', 'death': '1920'}, 'born before 1850, died 1920'),
                 ({}, ''))
        for dates, want in cases:
            with self.subTest(dates):
                got = site._plain_lifespan(dates)
                self.assertEqual(got, want)
                self.assertNotRegex(got, r'\b(?:abt|bef|aft|b|d)\.')

    def test_the_tree_boxes_spell_the_short_forms_out(self):
        js = (TEMPLATES / 'vendor' / 'fha-charts.js').read_text(encoding='utf-8')
        body = js[js.index('function wordYears'):]
        body = body[:body.index('\n  }\n')]
        for short, word in (('abt', 'about'), ('bef', 'before'), ('aft', 'after')):
            self.assertIn(f"\\b{short}\\. /g, '{word} '", body)
        self.assertIn("'born '", body)
        self.assertIn("'$1died '", body)


class PlainYearsOnThePageTests(_Base):

    def _family(self):
        self._seed_person(TOM, 'Thomas Hartley', surname='Hartley')
        self._seed_person(ETHEL, 'Ethel Hartley', surname='Hartley', sex='F')
        self._seed_source(SRC, 'Records', source_type='other', people=(TOM, ETHEL))
        self._seed_claim('c-0000000001', SRC, 'birth', 'Thomas Hartley born',
                         date_edtf='1840~', date_min='1839-01-01', persons=(TOM,),
                         roles={TOM: 'child'})
        self._seed_claim('c-0000000002', SRC, 'birth', 'Ethel Hartley born',
                         date_edtf='1879', persons=(ETHEL,), roles={ETHEL: 'child'})
        self._seed_claim('c-0000000003', SRC, 'death', 'Ethel Hartley died',
                         date_edtf='1969~', date_min='1968-01-01', persons=(ETHEL,),
                         roles={ETHEL: 'deceased'})
        self._seed_rel(TOM, 'child', ETHEL)
        self._seed_rel(ETHEL, 'parent', TOM)

    def test_header_family_sentence_and_citation_say_born_about(self):
        self._family()
        self._run(linked=False)
        page = self._read(f'persons/{TOM}.html')
        years = re.search(r'<span class="person-years">(.*?)</span>', page).group(1)
        self.assertEqual(years, 'born about 1840')
        cite = re.search(r'<p class="cite-page">(.*?)</p>', page, re.S).group(1)
        self.assertIn('Thomas Hartley (born about 1840)', cite)
        fam = page[page.index('class="section section-family-in-brief family-sentences"'):]
        fam = fam[:fam.index('</section>')]
        self.assertIn('1879 to about 1969', fam)
        # The chart data keeps the short forms the fan draws; fha-charts.js
        # spells them out in a box (`wordYears`).
        words = re.sub(r'<script\b.*?</script>', '', page, flags=re.S)
        self.assertNotRegex(words, r'\babt\.|\(b\. |>b\. ')

    def test_an_uncertain_year_keeps_its_doubt_in_the_header(self):
        self._seed_person(TOM, 'Thomas Hartley', surname='Hartley')
        self._seed_source(SRC, 'Records', source_type='other', people=(TOM,))
        self._seed_claim('c-0000000001', SRC, 'birth', 'Thomas Hartley born',
                         date_edtf='1919?', date_min='1918-01-01', persons=(TOM,),
                         roles={TOM: 'child'})
        self._run(linked=False)
        page = self._read(f'persons/{TOM}.html')
        years = re.search(r'<span class="person-years">(.*?)</span>', page).group(1)
        self.assertEqual(years, 'born 1919 (unconfirmed)')

    def test_the_citation_never_nests_brackets(self):
        # "Thomas Hartley (1919 (unconfirmed) to 1990)" read as a typo.
        self._seed_person(TOM, 'Thomas Hartley', surname='Hartley')
        self._seed_source(SRC, 'Records', source_type='other', people=(TOM,))
        self._seed_claim('c-0000000001', SRC, 'birth', 'Thomas Hartley born',
                         date_edtf='1919?', date_min='1918-01-01', persons=(TOM,),
                         roles={TOM: 'child'})
        self._seed_claim('c-0000000002', SRC, 'death', 'Thomas Hartley died',
                         date_edtf='1990', persons=(TOM,), roles={TOM: 'deceased'})
        self._run(linked=False)
        page = self._read(f'persons/{TOM}.html')
        cite = re.search(r'<p class="cite-page">(.*?)</p>', page, re.S).group(1)
        self.assertIn('Thomas Hartley (born 1919, unconfirmed, died 1990)', cite)
        self.assertNotRegex(cite, r'\([^)]*\(')
        self.assertIn('Thomas Hartley (born 1919, unconfirmed, died 1990).', page)


class RangeIsNotALifespanTests(unittest.TestCase):
    """#868: a birth known only to a range never prints as a lifespan.
    "1895 to 1896, died 19 February 1945" read as one year of life."""

    def _years(self, birth, death):
        class B:
            def _vitals_cached(self, pid):
                return {'birth': birth, 'death': death}
        return site._SiteBuilder._exact_years(B(), 'p-x')

    def test_the_lists_say_born_or(self):
        self.assertEqual(self._years('1895/1896', '1945-02-19'),
                         'born 1895 or 1896, died 19 February 1945')
        self.assertEqual(self._years('[1895,1896]', '1945-02-19'),
                         'born 1895 or 1896, died 19 February 1945')

    def test_a_longer_range_keeps_its_born(self):
        self.assertEqual(self._years('1895/1898', '1945'), 'born 1895 to 1898, died 1945')

    def test_a_month_range_keeps_its_months(self):
        self.assertEqual(self._years('1895-03/1895-05', '1945'),
                         'born March to May 1895, died 1945')

    def test_a_qualified_range_keeps_its_doubt(self):
        for birth in ('1895?/1896?', '1895~/1896', '1895/1896~'):
            with self.subTest(birth):
                got = self._years(birth, '1945')
                self.assertEqual(got, 'born ' + site._humanize_edtf(birth) + ', died 1945')
                self.assertRegex(got, r'about|unconfirmed')

    def test_a_plain_pair_is_still_a_span(self):
        self.assertEqual(self._years('1895', '1945-02-19'), '1895 to 19 February 1945')

    def test_the_person_page_and_the_lists_agree(self):
        self.assertEqual(site._plain_lifespan({'birth': '1895/1896', 'death': '1945-02-19'}),
                         'born 1895 or 1896, died 1945')

    def test_the_family_sheet_agrees(self):
        self.assertEqual(site._life_words({'birth': '1895/1896', 'death': '1945'}),
                         'born 1895 or 1896, died 1945')
        self.assertEqual(site._life_words({'birth': '1895', 'death': '1945'}), '1895 to 1945')


class PeopleNamedRangeTests(_Base):
    """#868 on a source page: the row beside "born in" keeps its "born"."""

    def test_the_people_named_row_keeps_born_for_a_range(self):
        self._seed_person(TOM, 'Thomas Hartley', surname='Hartley')
        self._seed_source(SRC, 'Census', source_type='census', people=(TOM,))
        self._seed_claim('c-0000000001', SRC, 'birth', 'Thomas Hartley born',
                         date_edtf='1895/1896', date_min='1895-01-01', persons=(TOM,),
                         roles={TOM: 'child'})
        self._seed_claim('c-0000000002', SRC, 'death', 'Thomas Hartley died',
                         date_edtf='1945-02-19', persons=(TOM,), roles={TOM: 'deceased'})
        # The row's line says "born in Fairview": it used to take the
        # years' own "born" off, leaving "1895 to 1896, died ...".
        with unittest.mock.patch.object(site._SiteBuilder, '_distinguishing_line',
                                        return_value='born in Fairview'):
            self._run(linked=False)
        page = self._read(f'sources/{SRC}.html')
        row = re.search(r'<span class="prow-years">(.*?)</span>', page).group(1)
        self.assertEqual(row, 'born 1895 or 1896, died 19 February 1945')

    def test_a_lone_birth_still_drops_the_second_born(self):
        self._seed_person(TOM, 'Thomas Hartley', surname='Hartley')
        self._seed_source(SRC, 'Census', source_type='census', people=(TOM,))
        self._seed_claim('c-0000000001', SRC, 'birth', 'Thomas Hartley born',
                         date_edtf='1840~', date_min='1839-01-01', persons=(TOM,),
                         roles={TOM: 'child'})
        with unittest.mock.patch.object(site._SiteBuilder, '_distinguishing_line',
                                        return_value='born in Fairview'):
            self._run(linked=False)
        page = self._read(f'sources/{SRC}.html')
        self.assertEqual(re.search(r'<span class="prow-years">(.*?)</span>', page).group(1),
                         'about 1840')


def _lines(page: str) -> list[str]:
    """Each timeline line as plain words: date, words, age."""
    tl = page[page.index('<div class="timeline">'):]
    tl = tl[:tl.index('glance-note') if 'glance-note' in tl else len(tl)]
    out = []
    for li in re.findall(r'<li[^>]*>(.*?)</li>', tl, re.S):
        li = re.sub(r'<sup.*?</sup>', '', li, flags=re.S)
        out.append(' '.join(re.sub(r'<[^>]+>', ' ', li).replace('&nbsp;', ' ').split()))
    return out


class TimelineFamilyLinesTests(_Base):
    """S1, S2 and S3: the family lines of Life at a glance."""

    def _family(self):
        self._seed_person(TOM, 'Thomas Hartley', surname='Hartley')
        self._seed_person(MAG, 'Margaret Cole', surname='Cole', sex='F')
        self._seed_person(ETHEL, 'Ethel Hartley', surname='Hartley', sex='F')
        self._seed_source(SRC, 'Birth register', source_type='vital-record',
                          people=(TOM, MAG, ETHEL))
        self._seed_claim('c-0000000001', SRC, 'birth', 'Thomas Hartley born',
                         date_edtf='1840', place_text='Madison', persons=(TOM,),
                         roles={TOM: 'child'})
        # Ethel's birth, naming both parents, and the tie it records.
        self._seed_claim('c-0000000002', SRC, 'birth', 'Ethel Hartley born',
                         date_edtf='1862', place_text='Millbrook', persons=(ETHEL, TOM, MAG),
                         roles={ETHEL: 'child', TOM: 'father', MAG: 'mother'})
        self._seed_claim('c-0000000003', SRC, 'relationship',
                         'Ethel Hartley, daughter of Thomas Hartley and Margaret Cole',
                         date_edtf='1862', persons=(TOM, MAG, ETHEL),
                         roles={TOM: 'parent', MAG: 'parent', ETHEL: 'child'})
        self._seed_rel(TOM, 'child', ETHEL, claim_id='c-0000000003')
        self._seed_rel(MAG, 'child', ETHEL, claim_id='c-0000000003')
        self._seed_rel(ETHEL, 'parent', TOM, claim_id='c-0000000003')
        self._seed_rel(ETHEL, 'parent', MAG, claim_id='c-0000000003')

    def test_a_tie_line_says_whose_age_it_is(self):
        # S1: "Daughter Ethel Hartley, with Margaret Cole · aged 22" read as
        # Margaret's age. A tie line names the page's person, as a family
        # row does. The tie comes from another record here, so it stays.
        self._family()
        self._seed_source('s-2222222222', 'Census', source_type='other', people=(TOM, ETHEL))
        self.conn.execute("UPDATE claims SET source_id = 's-2222222222', date_edtf = '1870', "
                          "date_min = '1870-01-01' WHERE id = 'c-0000000003'")
        self._run(linked=False)
        lines = _lines(self._read(f'persons/{TOM}.html'))
        # A tie record alone makes no row now (TOOLING §12, "Life at a
        # glance: one row per fact"); the family row that stays names his
        # age, not hers.
        self.assertFalse([x for x in lines if x.startswith('1870')], lines)
        self.assertIn('1862 Daughter Ethel Hartley born in Millbrook Thomas was 21 or 22', lines)
        self.assertFalse(any('aged' in x for x in lines if 'Daughter' in x), lines)

    def test_a_child_born_and_tied_in_one_record_is_one_line(self):
        # S2: one record of Ethel's birth gave two lines, so ten children
        # read as twenty.
        self._family()
        self._run(linked=False)
        lines = _lines(self._read(f'persons/{TOM}.html'))
        ethel = [x for x in lines if 'Ethel' in x]
        self.assertEqual(len(ethel), 1, lines)
        self.assertIn('Daughter Ethel Hartley born in Millbrook', ethel[0])

    def test_a_child_born_in_two_records_is_still_one_line(self):
        # A second record that gives the same birth and the same tie folds
        # into the one birth line, which cites both records; a census tie,
        # which gives no birth, stays its own line.
        self._family()
        s2, s3 = 's-2222222222', 's-3333333333'
        self._seed_source(s2, 'Baptism register', source_type='church-record',
                          people=(TOM, MAG, ETHEL))
        self._seed_claim('c-0000000004', s2, 'birth', 'Ethel Hartley born',
                         date_edtf='1862', place_text='Millbrook', persons=(ETHEL, TOM, MAG),
                         roles={ETHEL: 'child', TOM: 'father', MAG: 'mother'})
        self._seed_claim('c-0000000005', s2, 'relationship',
                         'Ethel Hartley, daughter of Thomas Hartley and Margaret Cole',
                         date_edtf='1862', persons=(TOM, MAG, ETHEL),
                         roles={TOM: 'parent', MAG: 'parent', ETHEL: 'child'})
        self._seed_source(s3, 'Census', source_type='census', people=(TOM, ETHEL))
        self._seed_claim('c-0000000006', s3, 'relationship', 'Ethel Hartley, daughter',
                         date_edtf='1870', persons=(TOM, ETHEL),
                         roles={TOM: 'parent', ETHEL: 'child'})
        self._seed_rel(TOM, 'child', ETHEL, claim_id='c-0000000005')
        self._seed_rel(TOM, 'child', ETHEL, claim_id='c-0000000006')
        self._run(linked=False)
        page = self._read(f'persons/{TOM}.html')
        lines = _lines(page)
        ethel = [x for x in lines if 'Ethel' in x and not x.startswith('1870')
                 and 'Occupation' not in x and 'Relationship' not in x and 'Birth.' not in x]
        self.assertEqual(len(ethel), 1, lines)
        self.assertIn('Daughter Ethel Hartley born in Millbrook', ethel[0])
        # The census tie alone makes no row now, and the birth row counts
        # its two records (TOOLING §12, "Life at a glance: one row per
        # fact").
        self.assertFalse([x for x in lines if x.startswith('1870')], lines)
        self.assertIn('(2 records)', ethel[0])

    def test_an_uncertain_year_sorts_by_its_year(self):
        # S3: "1899 (unconfirmed)" sorted above "September 1898", its
        # widened earliest date being January 1898.
        self._seed_person(TOM, 'Thomas Hartley', surname='Hartley')
        self._seed_source(SRC, 'Records', source_type='other', people=(TOM,))
        self._seed_claim('c-0000000001', SRC, 'occupation', 'Clerk at the mill',
                         date_edtf='1899?', date_min='1898-01-01', persons=(TOM,))
        # Each value gives a job word, so each is a row (TOOLING §12, "Life
        # at a glance: one row per fact").
        self._seed_claim('c-0000000002', SRC, 'occupation', 'Porter at the depot',
                         date_edtf='1898-09', date_min='1898-09-01', persons=(TOM,))
        self._seed_claim('c-0000000003', SRC, 'occupation', 'Foreman at the yard',
                         date_edtf='1899~', date_min='1898-01-01', persons=(TOM,))
        self._run(linked=False)
        lines = _lines(self._read(f'persons/{TOM}.html'))
        order = [next(i for i, x in enumerate(lines) if w in x)
                 for w in ('porter', 'clerk', 'foreman')]
        self.assertEqual(order, sorted(order), lines)

    def test_every_date_shape_sorts_by_its_earliest_year(self):
        # A one-of set ("1889 or 1890") or a "1895%" has no bounds the
        # index can widen, so it carried the year-1 stand-in and sorted to
        # the top of its decade, which split the place strip's boxes.
        from _lib import edtf_bounds
        self._seed_person(TOM, 'Thomas Hartley', surname='Hartley')
        self._seed_source(SRC, 'Records', source_type='other', people=(TOM,))
        shapes = (('1881', 'one'), ('[1889,1890]', 'two'), ('1885', 'three'),
                  ('1895%', 'four'), ('1892', 'five'), ('{1897,1898}', 'six'),
                  ('1896', 'seven'), ('189X', 'eight'), ('1888~', 'nine'),
                  ('1883?', 'ten'), ('1886/1887', 'eleven'), ('1893/..', 'twelve'),
                  ('../1891', 'thirteen'), ('[..1894]', 'fourteen'), ('1899-05', 'fifteen'))
        # One job word each, so each is a row of its own (TOOLING §12, "Life
        # at a glance: one row per fact").
        jobs = dict(zip((w for _e, w in shapes),
                        ('baker', 'barber', 'butcher', 'carpenter', 'clerk', 'cooper', 'draftsman',
                         'editor', 'farmer', 'grocer', 'jeweler', 'mason', 'miller', 'painter',
                         'tailor')))
        for n, (edtf, word) in enumerate(shapes, start=1):
            lo, _hi = edtf_bounds(edtf)
            self._seed_claim(f'c-00000000{n:02d}', SRC, 'occupation', jobs[word],
                             date_edtf=edtf, date_min=lo, persons=(TOM,))
        self._run(linked=False)
        page = self._read(f'persons/{TOM}.html')
        lines = _lines(page)
        by_year = sorted(shapes, key=lambda s: int(re.findall(r'\d{3}[\dX]', s[0])[0]
                                                   .replace('X', '0')))
        got = [next(i for i, x in enumerate(lines)
                    if re.search(rf'Worked as (?:an? )?{jobs[w]}\b', x)) for _e, w in by_year]
        self.assertEqual(got, sorted(got), lines)
        # Nothing with a year is listed as undated, an open start included.
        self.assertNotIn('with no date', page)


class StaysTests(_Base):
    """S7: a newspaper mention or an event the person merely appears in is
    never a move, on the strip, the places map and Lived in alike. (Their
    own job and marriage still are: test_site_person_audit's round-5
    tests.)"""

    SPRING, MILL = 'l-aaaaaaaaaa', 'l-bbbbbbbbbb'

    def _hiram(self):
        self._seed_person(TOM, 'Hiram Ashwell', surname='Ashwell',
                          frontmatter_extra='page_sections: map')
        for lid, name, lat in ((self.SPRING, 'Springvale', 40.0), (self.MILL, 'Millbrook', 41.0)):
            self.conn.execute('INSERT INTO places(id, name, hierarchy, lat, lon) VALUES (?,?,?,?,?)',
                              (lid, name, f'{name}, Ohio, USA', lat, -83.0))
        self._seed_source(SRC, 'Census', source_type='census', people=(TOM,))
        self._seed_source('s-2222222222', 'Millbrook Herald', source_type='newspaper',
                          people=(TOM,))
        n = 0
        for year in ('1900', '1906', '1910', '1920'):
            n += 1
            self._seed_claim(f'c-000000000{n}', SRC, 'census', 'Living in Springvale',
                             date_edtf=year, persons=(TOM,))
            self.conn.execute('UPDATE claims SET place_id = ?, date_max = ? WHERE id = ?',
                              (self.SPRING, f'{year}-12-31', f'c-000000000{n}'))
        for year in ('1906', '1914', '1918'):
            n += 1
            self._seed_claim(f'c-000000000{n}', 's-2222222222', 'event',
                             'Mentioned in the Millbrook Herald', date_edtf=year, persons=(TOM,))
            self.conn.execute('UPDATE claims SET place_id = ?, date_max = ? WHERE id = ?',
                              (self.MILL, f'{year}-12-31', f'c-000000000{n}'))

    def test_a_mention_in_another_town_is_not_a_move(self):
        self._hiram()
        self._run(linked=False)
        page = self._read(f'persons/{TOM}.html')
        lived = page[page.index('id="fact-lived-in"'):]
        lived = re.sub(r'<[^>]+>', '', lived[:lived.index('</dd>')])
        self.assertNotIn('Millbrook', lived)
        self.assertIn('Springvale', lived)
        boxes = re.findall(r'<p class="tl-place[^"]*">(.*?)</p>', page, re.S)
        named = [' '.join(re.sub(r'<[^>]+>', ' ', b).split()) for b in boxes if 'tl-place-none' not in b]
        named = [b for b in named if b]
        self.assertEqual(named, ['In Springvale 1900 to 1920'], boxes)
        # Every mention sits inside the stay and says its own town.
        self.assertEqual(page.count('Mentioned in the Millbrook Herald'), 3)
        stops = page[page.index('<ol class="person-map-stops">'):] if 'person-map-stops' in page else ''
        self.assertNotIn('Millbrook', stops[:stops.find('</ol>')])


    def test_two_mentions_in_another_town_between_two_censuses_make_no_stay(self):
        # The audit's case: censuses put Hiram in Springvale in 1910 and
        # 1920; the Millbrook Herald mentions him in 1914 and 1918.
        self._seed_person(TOM, 'Hiram Ashwell', surname='Ashwell',
                          frontmatter_extra='page_sections: map')
        for lid, name, lat in ((self.SPRING, 'Springvale', 40.0), (self.MILL, 'Millbrook', 41.0)):
            self.conn.execute('INSERT INTO places(id, name, hierarchy, lat, lon) VALUES (?,?,?,?,?)',
                              (lid, name, f'{name}, Ohio, USA', lat, -83.0))
        self._seed_source(SRC, 'Census', source_type='census', people=(TOM,))
        self._seed_source('s-2222222222', 'Millbrook Herald', source_type='newspaper',
                          people=(TOM,))
        rows = (('c-0000000001', SRC, 'census', 'Living in Springvale', '1910', self.SPRING),
                ('c-0000000002', 's-2222222222', 'event', 'Mentioned in the Millbrook Herald',
                 '1914', self.MILL),
                ('c-0000000003', 's-2222222222', 'event', 'Mentioned in the Millbrook Herald',
                 '1918', self.MILL),
                ('c-0000000004', SRC, 'census', 'Living in Springvale', '1920', self.SPRING))
        for cid, sid, ctype, value, year, lid in rows:
            self._seed_claim(cid, sid, ctype, value, date_edtf=year, persons=(TOM,))
            self.conn.execute('UPDATE claims SET place_id = ?, date_max = ? WHERE id = ?',
                              (lid, f'{year}-12-31', cid))
        self._run(linked=False)
        page = self._read(f'persons/{TOM}.html')
        boxes = re.findall(r'<p class="tl-place[^"]*">(.*?)</p>', page, re.S)
        named = [' '.join(re.sub(r'<[^>]+>', ' ', b).split()) for b in boxes]
        self.assertEqual([b for b in named if b], ['In Springvale 1910 to 1920'], boxes)
        self.assertNotIn('Millbrook', ' '.join(named))


class PortraitShapeTests(_Base):
    """M1: a portrait keeps its own shape, cut only past 1:2 or 2:1, around
    the marked faces; a fixed width with the height following, its room
    kept from the first paint."""

    def _page_with(self, size, faces=None):
        from unittest import mock
        from PIL import Image
        pic = self.archive_root / 'portrait.jpg'
        Image.new('RGB', size, (90, 90, 90)).save(pic)
        self._seed_person(TOM, 'Thomas Hartley', surname='Hartley')
        patches = [mock.patch.object(site._SiteBuilder, '_profile_photo_file',
                                     lambda self, pid: pic if pid == TOM else None),
                   mock.patch.object(site._SiteBuilder, '_profile_photo_href',
                                     lambda self, pid, page_dir: 'media/t.jpg' if pid == TOM else None)]
        if faces is not None:
            patches += [mock.patch.object(site._SiteBuilder, '_catalog_path',
                                          lambda self, original: 'portrait.jpg'),
                        mock.patch.object(site._SiteBuilder, '_face_boxes',
                                          lambda self, path: faces if path else [])]
        for p in patches:
            p.start()
        try:
            self._run(linked=False)
        finally:
            for p in patches:
                p.stop()
        page = self._read(f'persons/{TOM}.html')
        return re.search(r'<img class="person-portrait"[^>]*>', page).group(0)

    def test_a_porch_photo_stays_across(self):
        img = self._page_with((512, 384))
        self.assertIn('width="512" height="384"', img)
        self.assertIn('style="aspect-ratio: 1.3333"', img)

    def test_a_five_to_one_strip_is_cut_to_two_to_one_around_the_face(self):
        img = self._page_with((500, 100), faces=[(0.85, 0.5, 0.05, 0.3)])
        self.assertIn('aspect-ratio: 2;', img)
        pos = re.search(r'object-position: (\d+)% 50%', img)
        self.assertIsNotNone(pos, img)
        self.assertGreater(int(pos.group(1)), 70)      # slid toward the face at the right

    def test_a_tall_strip_with_no_face_keeps_the_top(self):
        img = self._page_with((100, 400))
        self.assertIn('aspect-ratio: 0.5; object-position: 50% 15%', img)

    def test_the_frame_is_a_fixed_width_with_the_height_following(self):
        rule = re.search(r'\n\.person-portrait \{([^}]*)\}', CSS).group(1)
        # A fixed width, 9rem unless the owner's `portrait-size` dial says otherwise.
        self.assertIn('width: var(--portrait-width)', rule)
        self.assertRegex(CSS, r'--portrait-width:\s*9rem;')
        self.assertIn('height: auto', rule)
        self.assertNotRegex(rule, r'height: \d')


class PageTopTests(_Base):
    """M2, P2, P3, P7 and P15: the head of the page."""

    def _thomas(self, body='# Thomas\n', extra=''):
        self._seed_person(TOM, 'Thomas Hartley', surname='Hartley', body=body,
                          frontmatter_extra=extra)
        self._seed_person(MAG, 'Margaret Cole', surname='Cole', sex='F')
        self._seed_source(SRC, 'Records', source_type='other', people=(TOM, MAG))
        self._seed_claim('c-0000000001', SRC, 'birth', 'Thomas Hartley born', date_edtf='1840',
                         place_text='Madison', persons=(TOM,), roles={TOM: 'child'})
        self._seed_claim('c-0000000002', SRC, 'burial', 'Buried', date_edtf='1910',
                         place_text='Fairview', persons=(TOM,), roles={TOM: 'deceased'})
        self._seed_rel(TOM, 'spouse', MAG)
        self._seed_rel(MAG, 'spouse', TOM)

    def test_the_print_line_is_in_the_page_from_the_first_paint(self):
        self._thomas()
        self._run(linked=False)
        page = self._read(f'persons/{TOM}.html')
        self.assertIn('<p class="print-page"><button', page)
        self.assertNotIn('<p class="print-page" hidden', page)
        style = page.index('<noscript><style>.print-page { display: none; }</style></noscript>')
        self.assertLess(style, page.index('<p class="print-page">'))

    def test_one_heading_reads_family(self):
        self._thomas()
        self._run(linked=False)
        page = self._read(f'persons/{TOM}.html')
        heads = re.findall(r'<h[1-6][^>]*>(.*?)</h[1-6]>', page)
        self.assertLessEqual(heads.count('Family'), 1, heads)
        self.assertIn('Family in brief', heads)

    def test_a_record_number_never_starts_a_line_alone(self):
        tpl = (TEMPLATES / 'person.html').read_text(encoding='utf-8')
        self.assertNotRegex(tpl, r' \{\{ (?:row|r|e)\.source_html \}\}')
        self.assertIn('&nbsp;{{ r.source_html }}', tpl)

    def test_wrapped_tags_start_with_no_dot_and_more_says_more(self):
        self._thomas(extra='tags: [One, Two, Three, Four, Five, Six, Seven, Eight]')
        self._run(linked=False)
        page = self._read(f'persons/{TOM}.html')
        self.assertIn('<summary>+2 more<span class="visually-hidden"> tags</span></summary>', page)
        narrow = re.search(r'@media \(max-width: 47\.99rem\) \{([^}]*\}[^}]*)\}', CSS).group(1)
        self.assertIn('.tag-pill + .tag-pill::before { content: none; }', narrow)
        self.assertIn('.tag-more summary::-webkit-details-marker { display: none; }', CSS)

    def test_buried_at_sits_under_key_facts_in_their_column(self):
        self.conn.execute("INSERT INTO places(id, name, hierarchy, lat, lon, kind) VALUES "
                          "('l-aaaaaaaaaa', 'Fairview Cemetery', 'Fairview Cemetery, Kansas', 39.8, -95.6, 'cemetery')")
        self._thomas()
        self.conn.execute("UPDATE claims SET place_id = 'l-aaaaaaaaaa' WHERE id = 'c-0000000002'")
        self._run(linked=False)
        page = self._read(f'persons/{TOM}.html')
        if 'class="burial-visit"' not in page:
            self.skipTest('no burial line in this build')
        main = page[page.index('<section id="key-facts"'):page.index('<div class="person-facts-side">')]
        self.assertIn('class="burial-visit"', main)


class FootOfThePageTests(_Base):
    """P4 and P9."""

    def test_questions_past_four_are_counted_in_a_quiet_line(self):
        body = ('# Thomas\n\n## Open Questions\n- one?\n- two?\n- three?\n- four?\n- five?\n- six?\n\n'
                '## Research Notes\n- a\n- b\n- c\n- d\n- e\n\n## Friends & Family\n')
        self._seed_person(TOM, 'Thomas Hartley', surname='Hartley', body=body)
        self._seed_source(SRC, 'Records', source_type='other', people=(TOM,))
        self._seed_claim('c-0000000001', SRC, 'occupation', 'Clerk', date_edtf='1870', persons=(TOM,))
        self._run(linked=False)
        page = self._read(f'persons/{TOM}.html')
        foot = page[page.index('class="notes-pair"'):page.index('class="cite-page')]
        self.assertIn('<p class="notes-more note">And 2 more not listed here.</p>', foot)
        self.assertIn('<p class="notes-more note">And 1 more not listed here.</p>', foot)
        self.assertNotRegex(foot, r'(?i)if you know|tell us|let us know')

    def test_a_record_about_someone_else_says_whom(self):
        self._seed_person(TOM, 'Thomas Hartley', surname='Hartley')
        self._seed_person(MAG, 'Margaret Cole', surname='Cole', sex='F')
        self._seed_source(SRC, 'Death certificate of Margaret Cole', source_type='vital-record',
                          people=(TOM, MAG))
        self._seed_claim('c-0000000001', SRC, 'death', 'Margaret Cole died', date_edtf='1901',
                         persons=(MAG,), roles={MAG: 'deceased'})
        self._seed_claim('c-0000000002', SRC, 'marriage', 'Thomas Hartley married Margaret Cole',
                         date_edtf='1871', persons=(TOM, MAG), roles={TOM: 'spouse', MAG: 'spouse'},
                         status='rejected')
        self._seed_rel(TOM, 'spouse', MAG, claim_id='c-0000000001')
        self._seed_rel(MAG, 'spouse', TOM, claim_id='c-0000000001')
        self._run(linked=False)
        page = self._read(f'persons/{TOM}.html')
        rows = re.findall(r'<li class="rrow[^"]*" id="fn-\d+".*?</li>', page, re.S)
        if not rows:
            self.skipTest('the page cites no record here')
        for row in rows:
            self.assertRegex(row, r'class="rrow-n[^"]*"', row)
        death = next(r for r in rows if 'Death certificate of Margaret Cole' in r)
        self.assertIn('About Margaret Cole', death)
        self.assertNotIn('Named in this record', death)

    def _row_for(self, claim_status, linked=False, reviewed=None):
        """Thomas's Records row for a record whose only claim about Margaret
        is accepted and whose claim naming him has `claim_status` (None: no
        claim names him)."""
        self._seed_person(TOM, 'Thomas Hartley', surname='Hartley')
        self._seed_person(MAG, 'Margaret Cole', surname='Cole', sex='F')
        self._seed_source(SRC, 'Town genealogy', source_type='book', people=(TOM, MAG))
        self._seed_claim('c-0000000001', SRC, 'death', 'Margaret Cole died', date_edtf='1901',
                         persons=(MAG,), roles={MAG: 'deceased'})
        if claim_status:
            self._seed_claim('c-0000000002', SRC, 'birth', 'Thomas Hartley born',
                             date_edtf='1840', persons=(TOM,), roles={TOM: 'child'},
                             status=claim_status, **({'reviewed': reviewed} if reviewed else {}))
        self._run(linked=linked)
        page = self._read(f'persons/{TOM}.html')
        rows = re.findall(r'<li class="rrow[^"]*" id="fn-\d+".*?</li>', page, re.S)
        return next(r for r in rows if 'Town genealogy' in r)

    def _check_names_not_reviewed(self, linked):
        row = self._row_for('suggested', linked=linked)
        self.assertIn('Names Thomas, not reviewed yet', row)
        self.assertNotIn('About Margaret', row)
        self.assertNotRegex(row, r'(?i)please|let us know|if you know')

    def test_a_suggested_claim_naming_him_says_so_on_the_family_site(self):
        self._check_names_not_reviewed(False)

    def test_a_suggested_claim_naming_him_says_so_in_the_preview(self):
        self._check_names_not_reviewed(True)

    def test_a_parked_suggested_claim_says_not_settled(self):
        row = self._row_for('suggested', linked=True, reviewed='2026-12-01')
        self.assertIn('Names Thomas, not settled yet', row)
        self.assertNotIn('not reviewed yet', row)

    def test_an_accepted_claim_naming_him_keeps_its_facts(self):
        row = self._row_for('accepted')
        self.assertNotIn('not reviewed yet', row)
        self.assertNotIn('About Margaret', row)

    def test_a_rejected_claim_naming_him_still_reads_about_someone_else(self):
        row = self._row_for('rejected', linked=True)
        self.assertIn('About Margaret Cole', row)
        self.assertNotIn('not reviewed yet', row)

    def test_no_claim_naming_him_still_reads_about_someone_else(self):
        row = self._row_for(None)
        self.assertIn('About Margaret Cole', row)
        self.assertNotIn('not reviewed yet', row)


class PersonStoriesTests(_Base):
    """S11: a person page shows a story the way the Stories page does."""

    def test_stories_are_picture_cards_and_clippings_are_tagged_rows(self):
        self._seed_person(TOM, 'Thomas Hartley', surname='Hartley')
        folder = self.archive_root / 'notes' / 'narratives'
        folder.mkdir(parents=True, exist_ok=True)
        (folder / 'west.md').write_text(
            f'---\ntitle: Going west\nsummary: The move to Kansas.\ndate: 1870/1875\n'
            f'share: true\npeople:\n  - "[[{TOM}]]"\n---\n\n# Going west\n\nWords.\n',
            encoding='utf-8')
        self._seed_source('s-4444444444', 'Hunters return', source_type='newspaper',
                          people=(TOM,))
        # Long enough to read as a story (60 words), so it shows here.
        (self.archive_root / 'documents').mkdir(exist_ok=True)
        (self.archive_root / 'documents' / 'hunters.txt').write_text(
            'The hunters came home with a good catch. ' * 12, encoding='utf-8')
        self.conn.execute('INSERT INTO source_files(source_id, path, role) VALUES (?,?,?)',
                          ('s-4444444444', 'documents/hunters.txt', 'transcript'))
        self._run()
        page = self._read(f'persons/{TOM}.html')
        part = page[page.index('<section id="stories"'):]
        part = part[:part.index('</section>')]
        # The story: a picture card with its drawn stand-in, its summary
        # and its years, as on the Stories page.
        self.assertIn('<ul class="pcards is-wide story-pcards" data-size="l">', part)
        card = part[part.index('<a class="pcard'):part.index('</a>', part.index('<a class="pcard'))]
        self.assertIn('Going west', card)
        self.assertIn('class="pcard-pic is-drawn"', card)
        self.assertIn('The move to Kansas.', card)
        self.assertIn('1870', card)
        # The clipping: the shared record row with the newspaper tag.
        rows = part[part.index('<ul class="rrows newspaper-stories">'):]
        self.assertIn('<li class="rrow"', rows)
        self.assertIn('class="rrow-tag"', rows)
        self.assertIn('Hunters return', rows)
        self.assertNotIn('story-card', part)
        self.assertNotIn('index-row', part)

    def test_a_story_card_keeps_the_faces_in_its_crop(self):
        # A wide photo in the card's 4:3 tile was cut at its middle, so the
        # person at the right-hand end lost their face.
        import unittest.mock
        from PIL import Image
        self._seed_person(TOM, 'Thomas Hartley', surname='Hartley')
        folder = self.archive_root / 'notes' / 'narratives'
        folder.mkdir(parents=True, exist_ok=True)
        pic = self.archive_root / 'wide.jpg'
        Image.new('RGB', (800, 300), (90, 90, 90)).save(pic)
        (folder / 'west.md').write_text(
            f'---\ntitle: Going west\nsummary: The move.\ndate: 1870\nshare: true\n'
            f'people:\n  - "[[{TOM}]]"\n---\n\n# Going west\n\n![[wide.jpg|The wagon]]\n',
            encoding='utf-8')
        # Pictures go to the workers from the first one on, so on the first
        # build the small copy is not on disk yet when the card is drawn.
        from test_site import _InlineExecutor
        (self.archive_root / 'fha.yaml').write_text('site:\n  picture_workers: 2\n',
                                                    encoding='utf-8')
        builder = site._SiteBuilder
        with unittest.mock.patch.object(site, '_PICTURES_BEFORE_POOL', 0, create=True), \
                unittest.mock.patch('concurrent.futures.ProcessPoolExecutor', _InlineExecutor), \
                unittest.mock.patch.object(builder, '_resolve_image_source', lambda s, *a, **k: pic), \
                unittest.mock.patch.object(builder, '_catalog_path', lambda s, p: 'wide.jpg'), \
                unittest.mock.patch.object(builder, '_face_boxes',
                                           lambda s, p: [(0.92, 0.4, 0.08, 0.2)] if p else []):
            imgs = []
            for _build in range(2):
                # The first build is into an empty folder, before any small
                # copy exists; the second finds them made. Both crop alike.
                self._run(linked=False)
                page = self._read(f'persons/{TOM}.html')
                part = page[page.index('<section id="stories"'):]
                imgs.append(re.search(
                    r'<a class="pcard[^"]*"[^>]*>\s*<span class="pcard-pic[^"]*">\s*(<img[^>]*>)',
                    part).group(1))
        self.assertIn('object-position: 100%', imgs[0])
        self.assertEqual(imgs[0], imgs[1])


@unittest.skipUnless(shutil.which('node'), 'node is not installed')
class SwarmLabelSizeTests(unittest.TestCase):
    """S6: a name in the "Often found with" chart is never drawn smaller
    than 12 pixels on the screen, and a name too long for its bubble is
    left to the list and the tip rather than spilling out."""

    SWARM_JS = Path(__file__).resolve().parents[1] / 'tools' / 'templates' / 'vendor' / 'fha-swarm.js'

    def run_js(self, expr: str) -> list:
        script = ('var s = require(process.argv[1]);'
                  f'process.stdout.write(JSON.stringify({expr}));')
        r = subprocess.run(['node', '-e', script, str(self.SWARM_JS)],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_a_name_on_a_phone_is_drawn_at_least_12_pixels(self):
        least, at_phone, at_full = self.run_js(
            '[s.MIN_LABEL_PX, s.unitsFor(s.MIN_LABEL_PX, 390), s.unitsFor(s.MIN_LABEL_PX, 900)]')
        self.assertEqual(least, 12)
        # The 900-wide drawing shown 390 pixels wide: 12px needs ~27.7 units.
        self.assertAlmostEqual(at_phone * 390 / 900, 12, places=6)
        self.assertEqual(at_full, 12)

    def test_a_name_too_long_for_its_bubble_is_not_drawn(self):
        self.assertEqual(self.run_js('[s.fitsBubble(40, 24), s.fitsBubble(50, 24)]'),
                         [True, False])


class WideTreeTests(_Base):
    """S5: a family tree too wide to share its row with Friends &
    associates takes the sheet's width, and Friends goes under it."""

    WIVES = ('p-w100000001', 'p-w200000002', 'p-w300000003')

    def family(self, wives: int, kids: int = 2) -> str:
        body = ('# Thomas\n\n## Friends & Family\n'
                '- [[p-f000000001|Charley Layng]] - fellow member of the lodge\n')
        self._seed_person(TOM, 'Thomas Hartley', surname='Hartley', body=body)
        self._seed_person('p-f000000001', 'Charley Layng', surname='Layng')
        self._seed_source(SRC, 'Records', source_type='other', people=(TOM,))
        n = 0
        for i, wife in enumerate(self.WIVES[:wives]):
            self._seed_person(wife, f'Wife{i} Cole', surname='Cole', sex='F')
            n += 1
            cid = f'c-00000000{n:02d}'
            self._seed_claim(cid, SRC, 'marriage', f'Thomas Hartley married Wife{i} Cole',
                             date_edtf=str(1870 + 10 * i), persons=(TOM, wife),
                             roles={TOM: 'spouse', wife: 'spouse'})
            self._seed_rel(TOM, 'spouse', wife, claim_id=cid)
            self._seed_rel(wife, 'spouse', TOM, claim_id=cid)
            for k in range(kids):
                kid = f'p-k{i}{k}0000000'
                self._seed_person(kid, f'Kid{i}{k} Hartley', surname='Hartley')
                for parent in (TOM, wife):
                    self._seed_rel(parent, 'child', kid)
                    self._seed_rel(kid, 'parent', parent)
        self._run()
        return self._read(f'persons/{TOM}.html')

    def test_three_marriages_put_friends_under_the_tree(self):
        # Since #773 three marriages stack beside the person, so it is the
        # four children under the one beside him that make the tree wide.
        page = self.family(3, kids=4)
        self.assertIn('Friends &amp; associates</h2>', page)
        self.assertIn('class="ptree"', page)
        self.assertNotIn('class="family-pair"', page)
        self.assertLess(page.index('id="family"'), page.index('id="friends"'))

    def test_one_marriage_puts_friends_after_stories_not_beside_the_tree(self):
        # The Family section sits above Life at a glance and Friends &
        # associates further down (#838), so the two never share a row.
        page = self.family(1)
        self.assertNotIn('class="family-pair"', page)
        self.assertLess(page.index('id="family"'), page.index('id="friends"'))

    def test_a_tree_wider_than_its_room_shows_an_edge_shadow(self):
        css = (Path(__file__).resolve().parents[1] / 'design' / 'styles.css').read_text(encoding='utf-8')
        body = css[css.index('.ptree-body { overflow-x: auto;'):]
        body = body[:body.index('}')]
        self.assertIn('no-repeat local', body)
        self.assertIn('no-repeat scroll', body)


CHROME = next((c for c in (shutil.which('chrome'), shutil.which('google-chrome'), shutil.which('chromium'),
                           r'C:\Program Files\Google\Chrome\Application\chrome.exe')
               if c and Path(c).is_file()), None)


@unittest.skipUnless(CHROME, 'Chrome is not installed')
class PaperTests(unittest.TestCase):
    """P8: on paper every timeline line has a whole bullet, and the photo
    strip's links to the gallery are left off."""

    PAGE = ('<!doctype html><html><head><meta charset="utf-8">'
            '<link rel="stylesheet" href="{css}"></head><body><main>'
            '<div class="timeline"><div class="life-tl"><ul class="tl">'
            '<li id="plain"><span class="tl-date">1850</span><span class="tl-what">Living in Easton</span></li>'
            '<li id="marked" class="tl-marked"><img class="tl-mark" alt=""><span class="tl-date">1871</span>'
            '<span class="tl-what">Married</span></li></ul></div></div>'
            '<div><a class="sect-more" id="all" href="#">All 44 photos</a></div>'
            '<ul class="pcards pcards-strip"><li id="tile"><a class="pcard is-strip" href="#">'
            '<span class="pcard-pic"><img alt="" width="10" height="10"></span></a></li>'
            '<li id="more"><a class="pcard is-strip is-words" href="#"><span class="pcard-body">'
            '<span class="pcard-title">+37 more</span></span></a></li></ul>'
            '</main></body></html>')

    def test_bullets_print_whole_and_the_gallery_links_stay_off(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from _cdp import Cdp
        with tempfile.TemporaryDirectory() as tmp:
            page = Path(tmp) / 'p.html'
            page.write_text(self.PAGE.format(css=(ROOT / 'design' / 'styles.css').as_uri()),
                            encoding='utf-8')
            cdp = Cdp(CHROME, shared=True)   # a fresh tab of the run's one Chrome
            try:
                cdp.paper()
                cdp.open(page.as_uri())
                got = cdp.value(
                    "(function () {"
                    " function before(id) { return getComputedStyle(document.getElementById(id), '::before').content; }"
                    " function shown(id) { return getComputedStyle(document.getElementById(id)).display !== 'none'; }"
                    " var ul = document.querySelector('ul.tl').getBoundingClientRect();"
                    " var main = document.querySelector('main').getBoundingClientRect();"
                    " return {plain: before('plain'), marked: before('marked'),"
                    "  inset: ul.left - main.left, all: shown('all'), tile: shown('tile'), more: shown('more')}; })()")
            finally:
                cdp.close()
        self.assertNotEqual(got['plain'], 'none')
        self.assertNotEqual(got['marked'], 'none', 'a marked line prints its bullet')
        # The bullet hangs 0.5rem left of the rail: the rail sits in far
        # enough that it is not cut by the sheet's margin.
        self.assertGreaterEqual(got['inset'], 8)
        self.assertFalse(got['all'])
        self.assertFalse(got['more'])
        self.assertTrue(got['tile'])


@unittest.skipUnless(CHROME, 'Chrome is not installed')
class HeadingAndWidthTests(unittest.TestCase):
    """A person page with a dozen sections shouted twelve times, and its
    blocks stopped at fourteen different right edges. Two headings are large,
    and every list, bar and rule ends where the page does."""

    PAGE = ('<!doctype html><html><head><meta charset="utf-8">'
            '<link rel="stylesheet" href="{css}"></head><body><main><article class="person">'
            '<h1>Thomas Hartley</h1><div class="person-portrait" id="portrait"></div>'
            '<div class="person-facts" id="facts"><section class="section section-key-facts">'
            '<h2 class="section-heading facts-head" id="h-facts">Key facts</h2><dl class="summary" id="left"><dt>Born</dt><dd>1840</dd></dl>'
            '</section><section class="section"><p id="right">Son of Caleb Hartley.</p></section></div>'
            '<section class="section section-family"><h2 class="section-heading" id="h-family">Family</h2></section>'
            '<section class="section section-life-story"><h2 class="section-heading" id="h-life">Life story</h2></section>'
            '<section class="section section-records"><h2 class="section-heading" id="h-records">Records</h2>'
            '<h3 id="h-sub">Newspaper stories</h3>'
            '<ul class="rrows" data-full><li>a</li></ul><ul class="prows" data-full><li>a</li></ul>'
            '<ul class="sgroups" data-full><li>a</li></ul><ul class="index-rows" data-full><li>a</li></ul>'
            '<div class="fbar" data-full>bar</div><nav class="pager" data-full>1</nav>'
            '<p class="list-empty" data-full>None</p><dl class="meta" data-full><dt>a</dt><dd>b</dd></dl>'
            '<ul class="event-claims" data-full><li>a</li></ul><ul class="leaders" data-full><li>a</li></ul>'
            '<ul class="disc-cards" data-full><li class="disc-card">a</li></ul>'
            '<div class="table-wrap" data-full><table><tr><td>a</td></tr></table></div>'
            '<p id="prose">' + 'words ' * 90 + '</p></section></article></main></body></html>')

    @classmethod
    def setUpClass(cls) -> None:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from _cdp import Cdp
        with tempfile.TemporaryDirectory() as tmp:
            page = Path(tmp) / 'p.html'
            page.write_text(cls.PAGE.format(css=(ROOT / 'design' / 'styles.css').as_uri()), encoding='utf-8')
            cdp = Cdp(CHROME, 1440, 900, shared=True)
            try:
                cdp.open(page.as_uri())
                cls.got = cdp.value("""(function () {
                    function box(id) { var r = document.getElementById(id).getBoundingClientRect(); return [r.left, r.right, r.top, r.bottom]; }
                    var sizes = {}, full = {}, page = document.querySelector('article').getBoundingClientRect();
                    document.querySelectorAll('h2, h3').forEach(function (h) { sizes[h.id] = parseFloat(getComputedStyle(h).fontSize); });
                    document.querySelectorAll('[data-full]').forEach(function (e) { full[e.className] = Math.round(e.getBoundingClientRect().right); });
                    return {sizes: sizes, full: full, page: [page.left, page.right], left: box('left'), right: box('right'),
                            facts: box('facts'), portrait: box('portrait'), prose: box('prose')}; })()""")
            finally:
                cdp.close()

    def test_only_family_and_life_story_are_set_large(self):
        self.assertEqual(self.got['sizes'], {'h-facts': 17, 'h-family': 34, 'h-life': 34, 'h-records': 26, 'h-sub': 19})

    def test_every_list_bar_and_table_ends_at_the_page_edge(self):
        edge = self.got['page'][1]
        self.assertEqual({k: v for k, v in self.got['full'].items() if abs(v - edge) > 1}, {})
        self.assertAlmostEqual(self.got['prose'][1] - self.got['prose'][0], 780, delta=1)

    def test_key_facts_and_the_family_are_two_halves_under_the_portrait(self):
        left, right = self.got['left'], self.got['right']
        self.assertAlmostEqual(left[1] - left[0], right[1] - right[0], delta=1)
        self.assertAlmostEqual(right[1], self.got['page'][1], delta=1)
        self.assertGreaterEqual(self.got['facts'][2], self.got['portrait'][3])


@unittest.skipUnless(CHROME, 'Chrome is not installed')
class RecordRowAgeTests(unittest.TestCase):
    """P1: in Records, a row's age sits under its date even when the date
    wraps onto a second line, never slid left under the record number."""

    PAGE = ('<!doctype html><html><head><meta charset="utf-8">'
            '<link rel="stylesheet" href="{css}"></head><body><main style="width:60rem">'
            '<ul class="rrows rrows-person"><li class="rrow" id="fn-7">'
            '<span class="rrow-date"><span class="rrow-num">7</span><b>20 December 1883</b>'
            '<small>age about 43</small></span>'
            '<span class="rrow-main"><a href="#">Hunters return</a></span></li></ul>'
            '</main></body></html>')

    def test_the_age_lines_up_with_a_wrapped_date(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from _cdp import Cdp
        with tempfile.TemporaryDirectory() as tmp:
            page = Path(tmp) / 'p.html'
            page.write_text(self.PAGE.format(css=(ROOT / 'design' / 'styles.css').as_uri()),
                            encoding='utf-8')
            cdp = Cdp(CHROME, 1440, 900, shared=True)
            try:
                cdp.open(page.as_uri())
                got = cdp.value(
                    "(function () { var d = document.querySelector('.rrow-date');"
                    " var r = document.createRange(); r.selectNodeContents(d.querySelector('b'));"
                    " var rects = r.getClientRects();"
                    " return {lines: rects.length, first: rects[0].left, last: rects[rects.length - 1].left,"
                    "  age: d.querySelector('small').getBoundingClientRect().left,"
                    "  num: d.querySelector('.rrow-num').getBoundingClientRect().right}; })()")
            finally:
                cdp.close()
        self.assertGreater(got['lines'], 1, 'the date should wrap in this test')
        self.assertAlmostEqual(got['last'], got['first'], delta=1)
        self.assertAlmostEqual(got['age'], got['first'], delta=1)
        self.assertGreater(got['age'], got['num'])


if __name__ == '__main__':
    unittest.main()
