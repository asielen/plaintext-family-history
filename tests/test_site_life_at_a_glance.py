"""test_site_life_at_a_glance.py - "Life at a glance" and the life story on a
person page (#606).

- A census, or a residence from a census record, makes no timeline line: it
  feeds the place strip beside the timeline (TOOLING §12).
- The strip draws `_lib.place_spans` (the span rule): one span for two
  records at one place twenty years apart with nothing between, a mark for a
  record alone, and only accepted claims the page may show.
- With no written biography, the life story is told chapter by chapter from
  the records, one chapter per place lived, each saying it was generated.
- On a shared build nothing about a living relative reaches the strip.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_site import _Base  # noqa: E402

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
        start = page.index('class="lived-strip"')
        return page[start:page.index('</ol>', start)]

    def test_a_census_makes_no_line_and_feeds_the_strip(self):
        self._thomas()
        self._run(linked=False)
        page = self._read(f'persons/{TOM}.html')
        timeline = page[page.index('<div class="timeline">'):]
        timeline = timeline[:timeline.index('</div>')]
        self.assertNotIn('1860 census', timeline)
        self.assertNotIn('Living in Madison', timeline)
        self.assertIn('Elected Clerk of the District Court', timeline)
        strip = self._strip(page)
        # Two Madison records five years apart: one span. Fairview 1874 and
        # 1880: one span.
        self.assertIn('1860 to 65', strip)
        self.assertIn('Madison, Wisconsin', strip)
        self.assertIn('1874 to 80', strip)
        self.assertLess(strip.index('Madison'), strip.index('Fairview'))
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
        self.assertNotIn('Census 1856', page[page.index('<div class="timeline">'):])

    def test_a_suggested_claim_does_not_count(self):
        self._thomas()
        self._claim('c-0000000005', 'residence', 'Back in Madison', '1890',
                    'Madison, Wisconsin', source='s-2222222222', status='suggested')
        self._run(linked=True)
        strip = self._strip(self._read(f'persons/{TOM}.html'))
        self.assertNotIn('1890', strip)

    def test_twenty_one_years_apart_stay_two_marks(self):
        self._seed_person(TOM, 'Thomas Hartley', surname='Hartley')
        self._seed_source('s-1111111111', 'Census', source_type='census', people=(TOM,))
        self._claim('c-0000000001', 'census', 'Census', '1860', 'Madison')
        self._claim('c-0000000002', 'census', 'Census', '1881', 'Madison')
        self._run(linked=False)
        strip = self._strip(self._read(f'persons/{TOM}.html'))
        self.assertEqual(strip.count('lived-mark'), 2)
        self.assertNotIn('lived-span', strip)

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
        self.assertNotIn('lived-strip', page)

    def test_a_restricted_record_adds_nothing(self):
        self._seed_person(TOM, 'Thomas Hartley', surname='Hartley')
        self._seed_source('s-1111111111', 'Sealed', source_type='letter', restricted=1,
                          people=(TOM,))
        self._claim('c-0000000001', 'residence', 'Lived', '1880', 'Hiddenvale')
        self._run(linked=False)
        self.assertNotIn('Hiddenvale', self._read(f'persons/{TOM}.html'))

    def test_no_biography_tells_the_life_chapter_by_chapter(self):
        self._thomas()
        self._run(linked=False)
        page = self._read(f'persons/{TOM}.html')
        story = page[page.index('id="life-story"'):]
        self.assertIn('Generated from records, no biography written for this chapter yet.',
                      story)
        # The chapter for Fairview holds the 1874 election; the strip links it.
        self.assertIn('Fairview, Ohio <span class="chapter-years">1874 to 80</span>', story)
        self.assertLess(story.index('Fairview, Ohio'), story.index('Elected Clerk'))
        strip = self._strip(page)
        anchor = strip[strip.index('href="#chapter-') + 7:]
        anchor = anchor[:anchor.index('"')]
        self.assertIn(f'id="{anchor}"', story)
        # Life at a glance comes before the life story, as the menu says.
        self.assertLess(page.index('Life at a glance</h2>'), page.index('Life story</h2>'))

    def test_a_written_biography_is_the_life_story(self):
        self._seed_person(TOM, 'Thomas Hartley', surname='Hartley',
                          body='# Thomas\n\n## Biography\nThomas kept the books.\n')
        self._seed_source('s-1111111111', 'Census', source_type='census', people=(TOM,))
        self._claim('c-0000000001', 'census', 'Census', '1860', 'Madison')
        self._run(linked=False)
        page = self._read(f'persons/{TOM}.html')
        self.assertIn('Thomas kept the books.', page)
        self.assertNotIn('Generated from records', page)
        # No chapter to jump to: the strip names the years without a link.
        self.assertNotIn('href="#chapter-', page)


if __name__ == '__main__':
    unittest.main()
