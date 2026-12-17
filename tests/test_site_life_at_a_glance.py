"""test_site_life_at_a_glance.py - "Life at a glance" and the life story on a
person page (#606).

- A census, or a residence from a census record, makes no timeline line: it
  feeds the places down the timeline's edge (TOOLING §12).
- The places are `_lib.place_spans` (the span rule): one span for two
  records at one place twenty years apart with nothing between, a single
  record boxed lighter, and only accepted claims the page may show.
- With no written biography, the life story is told chapter by chapter from
  the records, one chapter per place lived, each saying it was generated.
- On a shared build nothing about a living relative reaches the strip.
"""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_site import _Base  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from _lib import edtf_bounds  # noqa: E402

TOM = 'p-aaaaaaaaaa'


class LifeAtAGlanceTests(_Base):

    def _claim(self, cid, ctype, value, date, place, *, source='s-1111111111',
               status='accepted', persons=(TOM,), roles=None):
        self._seed_claim(cid, source, ctype, value, status=status, date_edtf=date,
                         place_text=place, persons=persons, roles=roles)

    def _thomas(self):
        self._seed_person(TOM, 'Thomas Hartley', surname='Hartley')
        self._seed_source('s-1111111111', 'Census 1860', source_type='census', people=(TOM,))
        self._seed_source('s-2222222222', 'Newspaper', source_type='newspaper', people=(TOM,))
        self._claim('c-0000000001', 'census', 'Thomas in the 1860 census', '1860',
                    'Madison, Wisconsin')
        self._claim('c-0000000002', 'residence', 'Living in Madison', '1865',
                    'Madison, Wisconsin', source='s-1111111111')
        self._claim('c-0000000003', 'occupation', 'Elected Clerk of the District Court',
                    '1874-11', 'Fairview, Ohio', source='s-2222222222')
        self._claim('c-0000000004', 'residence', 'Living in Fairview', '1880',
                    'Fairview, Ohio', source='s-2222222222')

    def _strip(self, page):
        """The places down the timeline's edge, one box each (plan A)."""
        return ' '.join(re.findall(r'<p class="tl-place[^"]*".*?</p>', page, re.S))

    def test_a_census_makes_no_line_and_feeds_the_strip(self):
        self._thomas()
        self._run(linked=False)
        page = self._read(f'persons/{TOM}.html')
        timeline = page[page.index('<div class="timeline">'):]
        timeline = timeline[:timeline.index('</div>')]
        self.assertNotIn('1860 census', timeline)
        # One newspaper item about a job makes no row of its own (TOOLING
        # §12, "Life at a glance: one row per fact"); it stays in Records.
        self.assertNotIn('Clerk of the District Court', timeline)
        self.assertIn('Living in Fairview', timeline)
        # The census and the residence make Madison a town he lived in. The
        # clerk's notice in the paper never opens a town, so it sits in the
        # Madison box; the paper's 1880 residence opens Fairview.
        # Years in full.
        strip = self._strip(page)
        self.assertIn('Madison', strip)
        self.assertIn('1860 to 1880', strip)
        self.assertIn('Fairview', strip)
        self.assertIn('Life at a glance</h2>', page)

    def test_a_census_still_places_the_person_for_place_history(self):
        # The census makes no line, but she was recorded at Fairview, so the
        # grey "Place history" line about Fairview's change stays.
        self._seed_person(TOM, 'Jane Doe', surname='Doe')
        self._seed_source('s-1111111111', 'Census', source_type='census', people=(TOM,))
        self.conn.execute('INSERT INTO places(id, name, hierarchy) VALUES (?,?,?)',
                          ('l-1111111111', 'Fairview', 'Fairview, Kansas, USA'))
        self.conn.execute(
            'INSERT INTO place_history(place_id, period_edtf, date_min, date_max, hierarchy) '
            'VALUES (?,?,?,?,?)', ('l-1111111111', '1858-01-01/1861-01-28', '1858-01-01',
                                   '1861-01-28', 'Fairview, Kansas Territory'))
        for cid, y in (('c-0000000001', 1856), ('c-0000000002', 1875)):
            self._claim(cid, 'census', f'Census {y}', str(y), None)
            self.conn.execute("UPDATE claims SET place_id = 'l-1111111111', date_max = ? "
                              "WHERE id = ?", (f'{y}-12-31', cid))
        self._run(linked=True)
        page = self._read(f'persons/{TOM}.html')
        self.assertIn('class="tl-context"', page)
        timeline = page[page.index('<div class="timeline">'):page.index('<section id="records"')]
        self.assertNotIn('Census 1856', timeline)

    def test_a_suggested_claim_does_not_count(self):
        self._thomas()
        self._claim('c-0000000005', 'residence', 'Back in Madison', '1890',
                    'Madison, Wisconsin', source='s-2222222222', status='suggested')
        self._run(linked=True)
        strip = self._strip(self._read(f'persons/{TOM}.html'))
        self.assertNotIn('1890', strip)

    def test_twenty_one_years_apart_in_one_town_is_one_box(self):
        self._seed_person(TOM, 'Thomas Hartley', surname='Hartley')
        self._seed_source('s-1111111111', 'Census', source_type='census', people=(TOM,))
        self._claim('c-0000000001', 'census', 'Census', '1860', 'Madison, Wisconsin')
        self._claim('c-0000000002', 'census', 'Census', '1881', 'Madison, Wisconsin')
        self._run(linked=False)
        page = self._read(f'persons/{TOM}.html')
        # A box is a town, from the first record there until the next town
        # begins: two censuses in one town and none elsewhere are one box,
        # with one home row dated "in" the first record's year, a date inside
        # one year (TOOLING §12, "Life at a glance: one row per fact"); the
        # strip gives the years.
        self.assertEqual(page.count('Living in Madison'), 1)
        self.assertEqual(re.findall(r'<span class="tl-place-years">([^<]*)</span>', self._strip(page)),
                         ['1860 to 1881'])
        self.assertIn('in 1860</span><span class="tl-what">Living in Madison', page)

    def _home_row_date(self, date):
        self._seed_person(TOM, 'Thomas Hartley', surname='Hartley')
        self._seed_source('s-1111111111', 'Letters', source_type='letter', people=(TOM,))
        self._claim('c-0000000001', 'residence', 'Living in California', date, 'California')
        lo, hi = edtf_bounds(date)
        self.conn.execute('UPDATE claims SET date_min = ?, date_max = ?', (lo, hi))
        self._run(linked=False)
        page = self._read(f'persons/{TOM}.html')
        m = re.search(r'<span class="tl-date">([^<]*)</span><span class="tl-what">Living in California',
                      page)
        self.assertIsNotNone(m, 'no home row')
        return m.group(1)

    def test_on_or_after_a_date_lives_there_from_its_year(self):
        # "[1927-12..]" is on or after December 1927: never "by 1927" (#845).
        self.assertEqual(self._home_row_date('[1927-12..]'), 'from 1927')

    def test_on_or_before_a_date_lives_there_by_its_year(self):
        self.assertEqual(self._home_row_date('[..1928]'), 'by 1928')

    def test_an_exact_date_is_in_its_year(self):
        self.assertEqual(self._home_row_date('1930-04-10'), 'in 1930')

    def test_a_living_wifes_household_record_adds_nothing(self):
        # Their marriage record is hers too, and she is living: withheld for
        # her sake, so it places him nowhere on the shared site.
        self._seed_person(TOM, 'Thomas Hartley', surname='Hartley')
        self._seed_person('p-bbbbbbbbbb', 'Living Wife', surname='Hartley', sex='F',
                          living='true')
        self._seed_source('s-1111111111', 'Marriage', source_type='vital-record',
                          people=(TOM, 'p-bbbbbbbbbb'))
        self._claim('c-0000000001', 'marriage', 'Married', '1990', 'Secretville',
                    persons=(TOM, 'p-bbbbbbbbbb'),
                    roles={TOM: 'spouse', 'p-bbbbbbbbbb': 'spouse'})
        self._run(linked=False)
        page = self._read(f'persons/{TOM}.html')
        self.assertNotIn('Secretville', page)
        self.assertNotIn('tl-place', page)

    def test_a_restricted_record_adds_nothing(self):
        self._seed_person(TOM, 'Thomas Hartley', surname='Hartley')
        self._seed_source('s-1111111111', 'Sealed', source_type='letter', restricted=1,
                          people=(TOM,))
        self._claim('c-0000000001', 'residence', 'Lived', '1880', 'Hiddenvale')
        self._run(linked=False)
        self.assertNotIn('Hiddenvale', self._read(f'persons/{TOM}.html'))

    def test_no_biography_means_no_generated_chapters(self):
        # The timeline and the strip already tell an unwritten life; the
        # page adds no chapters that would only repeat them.
        self._thomas()
        self._run(linked=False)
        page = self._read(f'persons/{TOM}.html')
        self.assertNotIn('Generated from records', page)
        self.assertNotIn('id="life-story"', page)
        self.assertNotIn('href="#chapter-', page)

    def test_a_written_biography_is_the_life_story_with_no_jump_links(self):
        self._seed_person(TOM, 'Thomas Hartley', surname='Hartley',
                          body='# Thomas\n\n## Biography\nThomas kept the books.\n')
        self._seed_source('s-1111111111', 'Census', source_type='census', people=(TOM,))
        self._claim('c-0000000001', 'census', 'Census', '1860', 'Madison')
        self._run(linked=False)
        page = self._read(f'persons/{TOM}.html')
        story = page[page.index('id="life-story"'):]
        self.assertIn('Thomas kept the books.', story)
        self.assertNotIn('href="#', self._strip(page))
        self.assertLess(page.index('Life at a glance</h2>'), page.index('Life story</h2>'))

    def test_an_address_counts_as_its_town(self):
        """214 North 5th Street is within Fairview and has no place inside
        it: the strip says Fairview, and the 1871 and 1885 records join."""
        self._seed_person(TOM, 'Thomas Hartley', surname='Hartley')
        self._seed_source('s-2222222222', 'Notes', source_type='other', people=(TOM,))
        self.conn.execute("INSERT INTO places(id, name, hierarchy) VALUES "
                          "('l-1111111111', 'Fairview', 'Fairview, Kansas')")
        self.conn.execute("INSERT INTO places(id, name, hierarchy, within) VALUES "
                          "('l-2222222222', '214 N 5th St', '214 N 5th St, Fairview, Kansas', "
                          "'l-1111111111')")
        self._claim('c-0000000001', 'residence', 'Married there', '1871', None,
                    source='s-2222222222')
        self._claim('c-0000000002', 'residence', 'Lived at 214 North 5th Street', '1885', None,
                    source='s-2222222222')
        self.conn.execute("UPDATE claims SET place_id = 'l-1111111111' WHERE id = 'c-0000000001'")
        self.conn.execute("UPDATE claims SET place_id = 'l-2222222222', "
                          "place_text = '214 North 5th Street' WHERE id = 'c-0000000002'")
        self._run(linked=False)
        strip = self._strip(self._read(f'persons/{TOM}.html'))
        self.assertIn('1871 to 1885', strip)
        self.assertIn('Fairview', strip)
        self.assertNotIn('5th', strip)

    def test_a_town_with_places_inside_it_is_not_folded(self):
        self._seed_person(TOM, 'Thomas Hartley', surname='Hartley')
        self._seed_source('s-2222222222', 'Notes', source_type='other', people=(TOM,))
        self.conn.execute("INSERT INTO places(id, name, hierarchy) VALUES "
                          "('l-0000000001', 'Kansas', 'Kansas')")
        self.conn.execute("INSERT INTO places(id, name, hierarchy, within) VALUES "
                          "('l-1111111111', 'Fairview', 'Fairview, Kansas', 'l-0000000001')")
        self.conn.execute("INSERT INTO places(id, name, hierarchy, within) VALUES "
                          "('l-2222222222', '214 N 5th St', '214 N 5th St', 'l-1111111111')")
        self._claim('c-0000000001', 'residence', 'Lived', '1871', None, source='s-2222222222')
        self.conn.execute("UPDATE claims SET place_id = 'l-1111111111' WHERE id = 'c-0000000001'")
        self._run(linked=False)
        strip = self._strip(self._read(f'persons/{TOM}.html'))
        self.assertIn('Fairview', strip)

    def test_someone_known_only_from_censuses_is_not_almost_nothing(self):
        self._seed_person(TOM, 'Thomas Hartley', surname='Hartley')
        self._seed_source('s-1111111111', 'Census', source_type='census', people=(TOM,))
        self._claim('c-0000000001', 'census', 'Census', '1860', 'Madison')
        self._claim('c-0000000002', 'census', 'Census', '1870', 'Madison')
        self._run(linked=False)
        page = self._read(f'persons/{TOM}.html')
        self.assertIn('in 1860</span><span class="tl-what">Living in Madison', page)
        self.assertIn('1860 to 1870', self._strip(page))
        self.assertIn('Life at a glance', page)
        self.assertNotIn('Almost nothing is recorded', page)
        self.assertNotIn('No dated events recorded yet', page)
        # The stay is the one timeline line: no box, no family lines.
        self.assertEqual(self._timeline_part(page).count('<li'), 1)
        self.assertNotIn('<p class="tl-place">', self._strip(page))
        self.assertNotIn('lighter lines', page)

    def test_one_note_explains_the_family_lines_and_the_strip(self):
        self._thomas()
        self._seed_person('p-bbbbbbbbbb', 'Ethel Hartley', surname='Hartley', sex='F')
        self._seed_rel(TOM, 'child', 'p-bbbbbbbbbb')
        self._seed_rel('p-bbbbbbbbbb', 'parent', TOM)
        self._seed_claim('c-0000000009', 's-2222222222', 'birth', 'Ethel born', date_edtf='1872',
                         persons=('p-bbbbbbbbbb',), roles={'p-bbbbbbbbbb': 'child'})
        self._seed_claim('c-0000000010', 's-2222222222', 'birth', 'Thomas born',
                         date_edtf='1840', persons=(TOM,), roles={TOM: 'child'})
        self._run(linked=False)
        page = self._read(f'persons/{TOM}.html')
        self.assertEqual(page.count('class="note glance-note'), 1)
        self.assertEqual(page.count('lighter lines'), 1)
        # The places sit beside the timeline on a wide screen, above it on a
        # phone and on paper (#707), so the note names them by what they are,
        # never by where they sit.
        self.assertIn('The towns with their years are where the records place', page)
        self.assertNotIn('beside the timeline', page)
        self.assertNotIn('above the timeline', page)

class AgesNoteTests(unittest.TestCase):
    """The final audit: Thomas's page explained ages ("5 or 6" means...)
    that his timeline never shows."""

    @classmethod
    def setUpClass(cls):
        from example_site import example_site
        from test_site import site
        cls.out, _ = example_site(site)

    def _page(self, pid):
        return (self.out / 'persons' / f'{pid}.html').read_text(encoding='utf-8')

    def test_the_ages_sentence_only_where_the_timeline_shows_ages(self):
        thomas = self._page('p-de957bcda1')
        self.assertNotIn('tl-age', thomas)
        self.assertNotIn('The ages are', thomas)
        self.assertIn('glance-note', thomas)        # the family lines still explained
        susan = self._page('p-f6atty1zaf')
        self.assertIn('The ages are', susan)


if __name__ == '__main__':
    unittest.main()
