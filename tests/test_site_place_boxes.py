"""
test_site_place_boxes.py: the place boxes beside a person's timeline are the
towns the person lived in (TOOLING §12, "Place boxes: the towns a person
lived in").

What the family gains: a man who lived in one town for twenty years shows
one box for it, "Millbrook 1865 to 1886", beside the lines of those years,
not a box for the house, another for the ward and another for the hotel, and
not a new box each time a wedding or a newspaper item names somewhere else.

Two levels: the rule itself on made-up records (`site_towns.town_boxes` and
`site.timeline_periods`), and the busy-person archive's page, built.
"""

import importlib.util
import re
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import busy_person   # noqa: E402
import site_towns    # noqa: E402
from site_towns import BIRTH, CENSUS, DEATH, HOME, NEWS, OTHER, Mark, Town, town_boxes   # noqa: E402

_spec = importlib.util.spec_from_file_location('fha_site_place_boxes', ROOT / 'tools' / 'site.py')
site = importlib.util.module_from_spec(_spec)
sys.modules['fha_site_place_boxes'] = site
_spec.loader.exec_module(site)


def town(name, state='Kansas', lid=None):
    return Town('town', name, site_towns._town_key(name, state, None), state, None, None, lid)


def state(name):
    return Town('state', name, ('', site_towns._fold(name)), name)


def country(name):
    return Town('country', name, ('', site_towns._country_key(name)), None, None, name)


MILLBROOK, STOWBRIDGE, PELLHAM = town('Millbrook'), town('Stowbridge'), town('Pellham')
ASHFORD = town('Ashford', 'Ohio')


def mark(date, kind, where, reach=None, cid=''):
    year = int(date[:4])
    return Mark(f'{year:04d} {date}', year, reach or year, kind, where, cid or f'c-{date}-{kind}')


def boxes(marks, death=None):
    return [(b.town.name, b.lo, b.hi) for b in town_boxes(marks, death)]


class TownBoxRuleTests(unittest.TestCase):
    """The rule on made-up records."""

    def test_records_in_one_town_are_one_box(self):
        # The house, the ward and the hotel are all Millbrook by the time
        # they reach the rule (`TownReader`): one box.
        marks = [mark('1865-01-01', HOME, MILLBROOK), mark('1871-01-01', HOME, MILLBROOK),
                 mark('1876-01-01', HOME, MILLBROOK), mark('1882-01-01', HOME, MILLBROOK)]
        self.assertEqual(boxes(marks), [('Millbrook', 1865, None)])

    def test_a_county_record_between_two_records_in_a_town_does_not_split_it(self):
        marks = [mark('1880-06-01', CENSUS, MILLBROOK),
                 mark('1885-01-01', HOME, state('Kansas')),
                 mark('1886-01-01', HOME, MILLBROOK), mark('1890-01-01', HOME, MILLBROOK)]
        self.assertEqual(boxes(marks), [('Millbrook', 1880, None)])

    def test_a_state_record_in_the_towns_own_state_stays_in_it(self):
        # The soldiers' home record names only its county and California,
        # the state Easton is in (#836): no move.
        easton = town('Easton', 'California')
        marks = [mark('1904-01-01', HOME, easton), mark('1907-01-01', HOME, state('California')),
                 mark('1910-01-01', HOME, easton)]
        self.assertEqual(boxes(marks, 1920), [('Easton', 1904, 1920)])
        # A residence that names only another state is still a stay there.
        ohio = town('Easton', 'Ohio')
        plain = [mark('1904-01-01', HOME, ohio), mark('1907-01-01', HOME, state('California')),
                 mark('1910-01-01', HOME, ohio)]
        self.assertEqual(boxes(plain, 1920), [('Easton', 1904, 1907), ('California', 1907, 1910),
                                              ('Easton', 1910, 1920)])

    def test_a_county_record_between_two_towns_stays_with_the_town_before(self):
        marks = [mark('1880-06-01', CENSUS, MILLBROOK),
                 mark('1885-01-01', HOME, state('Kansas')),
                 mark('1886-01-01', HOME, STOWBRIDGE), mark('1890-01-01', HOME, STOWBRIDGE)]
        self.assertEqual(boxes(marks, 1906), [('Millbrook', 1880, 1886), ('Stowbridge', 1886, 1906)])

    def test_a_state_birth_before_the_first_town_opens_that_town_at_the_birth(self):
        marks = [mark('1838-03-14', BIRTH, state('Ohio')), mark('1838-03-14', BIRTH, ASHFORD),
                 mark('1840-01-01', BIRTH, state('Ohio')),
                 mark('1865-01-01', HOME, MILLBROOK), mark('1870-06-01', CENSUS, MILLBROOK)]
        # The Ohio records join Ashford; only births put him there, so the
        # box ends at the last of them (#834).
        self.assertEqual(boxes(marks), [('Ashford', 1838, 1840), ('Millbrook', 1865, None)])

    def test_a_single_visit_elsewhere_opens_no_box(self):
        marks = [mark('1870-06-01', CENSUS, MILLBROOK),
                 mark('1875-07-04', OTHER, PELLHAM),
                 mark('1880-06-01', CENSUS, MILLBROOK)]
        self.assertEqual(boxes(marks), [('Millbrook', 1870, None)])

    def test_a_wedding_far_from_home_is_a_visit(self):
        # Married in another town between two homes: the marriage is one
        # record there, so the man never moved.
        marks = [mark('1880-01-01', HOME, MILLBROOK), mark('1890-01-01', HOME, MILLBROOK),
                 mark('1906-02-28', OTHER, town('Seattle', 'Washington')),
                 mark('1906-02-28', OTHER, town('Seattle', 'Washington'), cid='c-second-record'),
                 mark('1910-01-01', HOME, MILLBROOK)]
        self.assertEqual(boxes(marks, 1918), [('Millbrook', 1880, 1918)])

    def test_residence_a_then_b_then_a_is_three_boxes(self):
        marks = [mark('1870-01-01', HOME, MILLBROOK), mark('1872-01-01', HOME, MILLBROOK),
                 mark('1875-01-01', HOME, STOWBRIDGE),
                 mark('1880-01-01', HOME, MILLBROOK), mark('1884-01-01', HOME, MILLBROOK)]
        self.assertEqual(boxes(marks, 1890), [('Millbrook', 1870, 1875), ('Stowbridge', 1875, 1880),
                                              ('Millbrook', 1880, 1890)])

    def test_a_residence_away_shorter_than_two_years_is_a_visit(self):
        marks = [mark('1870-01-01', HOME, MILLBROOK), mark('1875-03-01', HOME, STOWBRIDGE),
                 mark('1876-02-01', HOME, MILLBROOK), mark('1884-01-01', HOME, MILLBROOK)]
        self.assertEqual(boxes(marks, 1890), [('Millbrook', 1870, 1890)])

    def test_a_census_away_inside_a_year_is_a_visit(self):
        # The family wintered in Stowbridge when the census came round: a
        # census away is judged like a residence, so it opens no box.
        marks = [mark('1880-01-01', HOME, MILLBROOK), mark('1880-04-09', CENSUS, STOWBRIDGE),
                 mark('1881-01-01', HOME, MILLBROOK)]
        self.assertEqual(boxes(marks, 1890), [('Millbrook', 1880, 1890)])

    def test_a_home_back_in_the_old_state_makes_the_year_away_two(self):
        # Directory years in San Diego with a residence back in Millbrook
        # between them: the move out west is not confirmed in one year.
        away = town('San Diego', 'California')
        marks = [mark('1880-01-01', HOME, MILLBROOK), mark('1887-01-01', HOME, away),
                 mark('1887-04-26', HOME, MILLBROOK), mark('1888-04-01', HOME, away),
                 mark('1888-07-19', HOME, MILLBROOK), mark('1895-01-01', HOME, MILLBROOK)]
        self.assertEqual(boxes(marks, 1900), [('Millbrook', 1880, 1900)])

    def test_a_year_in_another_state_is_a_move(self):
        # A posting out west for a year, between two stretches at home.
        away = town('San Diego', 'California')
        marks = [mark('1880-01-01', HOME, MILLBROOK), mark('1885-01-01', HOME, MILLBROOK),
                 mark('1887-03-01', HOME, away),
                 mark('1888-05-01', HOME, MILLBROOK), mark('1895-01-01', HOME, MILLBROOK)]
        self.assertEqual(boxes(marks, 1900), [('Millbrook', 1880, 1887), ('San Diego', 1887, 1888),
                                              ('Millbrook', 1888, 1900)])

    def test_single_records_that_alternate_make_one_box(self):
        # A job in Millbrook, then Stowbridge, then Millbrook, then
        # Stowbridge, one record each: never four boxes.
        marks = [mark('1880-01-01', OTHER, MILLBROOK), mark('1881-01-01', OTHER, STOWBRIDGE),
                 mark('1882-01-01', OTHER, MILLBROOK), mark('1883-01-01', OTHER, STOWBRIDGE)]
        self.assertEqual(boxes(marks), [('Millbrook', 1880, None)])

    def test_homes_that_alternate_while_moving_make_two_boxes(self):
        # Moving from Millbrook to Stowbridge, the records go back and
        # forth for a year: the move is dated by the first Stowbridge home.
        marks = [mark('1880-06-01', CENSUS, MILLBROOK), mark('1884-01-01', HOME, MILLBROOK),
                 mark('1885-03-01', HOME, STOWBRIDGE), mark('1885-09-01', HOME, MILLBROOK),
                 mark('1886-02-01', HOME, STOWBRIDGE), mark('1890-01-01', HOME, STOWBRIDGE)]
        self.assertEqual(boxes(marks, 1906), [('Millbrook', 1880, 1885), ('Stowbridge', 1885, 1906)])

    def test_records_of_the_old_town_inside_a_residence_of_years_stay_in_the_new_box(self):
        # She lived in Stowbridge 1913 to 1919 by one record, and was
        # married and wrote letters in Millbrook meanwhile.
        marks = [mark('1908-06-01', HOME, MILLBROOK), mark('1910-04-27', CENSUS, MILLBROOK),
                 mark('1913-01-01', HOME, STOWBRIDGE, reach=1919),
                 mark('1913-07-30', OTHER, MILLBROOK), mark('1914-11-12', OTHER, MILLBROOK),
                 mark('1915-03-23', HOME, STOWBRIDGE), mark('1916-02-01', HOME, STOWBRIDGE),
                 mark('1920-01-05', CENSUS, town('Quillan'))]
        self.assertEqual(boxes(marks, 1970), [('Millbrook', 1908, 1913), ('Stowbridge', 1913, 1920),
                                              ('Quillan', 1920, 1970)])

    def test_a_census_back_home_is_never_folded_into_the_move(self):
        # A Stowbridge home in January 1885, then the June 1885 census still
        # at Millbrook: the census wins, and he moves in 1886. A plain
        # residence back home in its place is part of the move, dated by the
        # first Stowbridge record.
        def life(back_home):
            return [mark('1880-06-01', CENSUS, MILLBROOK),
                    mark('1885-01-01', HOME, STOWBRIDGE),
                    mark('1885-06-01', back_home, MILLBROOK),
                    mark('1886-01-01', HOME, STOWBRIDGE), mark('1890-01-01', HOME, STOWBRIDGE)]
        self.assertEqual(boxes(life(CENSUS), 1906), [('Millbrook', 1880, 1886), ('Stowbridge', 1886, 1906)])
        self.assertEqual(boxes(life(HOME), 1906), [('Millbrook', 1880, 1885), ('Stowbridge', 1885, 1906)])

    def test_a_life_known_only_by_its_state_is_a_state_box(self):
        marks = [mark('1850-01-01', BIRTH, state('Vermont')), mark('1860-01-01', HOME, state('Vermont')),
                 mark('1870-06-01', CENSUS, state('Vermont'))]
        self.assertEqual(boxes(marks, 1880), [('Vermont', 1850, 1880)])
        self.assertEqual(boxes([mark('1881-01-01', BIRTH, country('England')),
                                mark('1900-01-01', HOME, country('England'))]),
                         [('England', 1881, None)])

    def test_the_box_ends_at_the_death(self):
        marks = [mark('1886-01-01', HOME, STOWBRIDGE), mark('1906-02-11', DEATH, STOWBRIDGE),
                 # A memorial years later in another town is no move.
                 mark('1920-05-30', HOME, MILLBROOK), mark('1921-05-30', HOME, MILLBROOK)]
        self.assertEqual(boxes(marks, 1906), [('Stowbridge', 1886, 1906)])

    def test_a_death_in_another_town_closes_the_life_there(self):
        # A death opens a town when the person's other records there would
        # open it, or hold a home record there (any date): he died back in
        # the town he grew up in.
        marks = [mark('1870-06-01', CENSUS, MILLBROOK), mark('1886-01-01', HOME, STOWBRIDGE),
                 mark('1900-06-01', CENSUS, STOWBRIDGE), mark('1906-02-11', DEATH, MILLBROOK)]
        self.assertEqual(boxes(marks, 1906), [('Millbrook', 1870, 1886), ('Stowbridge', 1886, 1906),
                                              ('Millbrook', 1906, 1906)])

    def test_a_death_alone_in_the_hospital_town_opens_no_box(self):
        bergen = town('Bergen', 'Ohio')
        marks = [mark('1900-03-01', BIRTH, ASHFORD), mark('1910-04-15', CENSUS, ASHFORD),
                 mark('1920-01-05', CENSUS, ASHFORD), mark('1950-07-09', DEATH, bergen)]
        self.assertEqual(boxes(marks, 1950), [('Ashford', 1900, 1950)])

    def test_a_home_record_back_in_the_old_town_dates_the_move_later(self):
        # The TOOLING example: the 1885 Stowbridge residence is too short a
        # stay once the 1886 Millbrook directory entry stands between.
        marks = [mark('1870-06-01', CENSUS, MILLBROOK), mark('1885-01-01', HOME, STOWBRIDGE),
                 mark('1886-01-01', HOME, MILLBROOK), mark('1890-06-01', CENSUS, STOWBRIDGE)]
        self.assertEqual(boxes(marks), [('Millbrook', 1870, 1890), ('Stowbridge', 1890, None)])

    def test_a_birth_next_door_joins_the_home_town_box(self):
        bergen = town('Bergen', 'Ohio')
        marks = [mark('1920-05-02', BIRTH, bergen), mark('1921-01-01', HOME, ASHFORD),
                 mark('1930-04-01', CENSUS, ASHFORD)]
        self.assertEqual(boxes(marks), [('Ashford', 1920, None)])

    def test_a_birth_long_before_the_next_town_is_its_own_box(self):
        # Its own box, but only for the birth year: nothing says he grew up
        # there (#834).
        bergen = town('Bergen', 'Ohio')
        marks = [mark('1900-05-02', BIRTH, bergen), mark('1920-01-05', CENSUS, ASHFORD)]
        self.assertEqual(boxes(marks), [('Bergen', 1900, 1900), ('Ashford', 1920, None)])
        self.assertEqual([b.lived for b in town_boxes(marks)], [False, True])

    def test_a_birth_and_a_distant_death_is_no_lifelong_box(self):
        # #834: born in Millbrook, died in Stowbridge, nothing else. The
        # Millbrook box is the birth year only, and says no one lived there.
        marks = [mark('1702-12-13', BIRTH, MILLBROOK), mark('1761-10-27', DEATH, STOWBRIDGE)]
        self.assertEqual(boxes(marks, 1761), [('Millbrook', 1702, 1702)])
        self.assertFalse(town_boxes(marks, 1761)[0].lived)

    def test_a_birth_box_ends_at_the_last_record_placing_him_there(self):
        # Born in Millbrook and married there; nothing else says he lived
        # there, so the box runs to the wedding, not to the next town.
        marks = [mark('1840-02-01', BIRTH, MILLBROOK), mark('1862-05-01', OTHER, MILLBROOK),
                 mark('1880-06-01', CENSUS, STOWBRIDGE)]
        self.assertEqual(boxes(marks), [('Millbrook', 1840, 1862), ('Stowbridge', 1880, None)])
        self.assertEqual([b.lived for b in town_boxes(marks)], [False, True])

    def test_a_birth_then_a_home_in_the_same_town_is_a_box_as_before(self):
        marks = [mark('1840-02-01', BIRTH, MILLBROOK), mark('1880-06-01', HOME, MILLBROOK)]
        self.assertEqual(boxes(marks, 1890), [('Millbrook', 1840, 1890)])
        self.assertTrue(town_boxes(marks, 1890)[0].lived)

    def test_a_birth_and_a_career_there_over_years_lived_there(self):
        # The obituary's teaching career in his birth town, 1978 to 2012.
        marks = [mark('1955-03-15', BIRTH, MILLBROOK), mark('1978-01-01', NEWS, MILLBROOK, 2012)]
        self.assertEqual(boxes(marks, 2015), [('Millbrook', 1955, 2015)])
        self.assertTrue(town_boxes(marks, 2015)[0].lived)

    def test_an_uncertain_wedding_date_is_no_stay_in_the_birth_town(self):
        # "1860/1862" is one wedding on an unknown day, not two years there.
        wed = Mark('1860 1860-01-01', 1860, 1862, OTHER, MILLBROOK, 'c-wed', stay=False)
        marks = [mark('1840-02-01', BIRTH, MILLBROOK), wed,
                 mark('1870-06-01', CENSUS, STOWBRIDGE), mark('1880-06-01', CENSUS, STOWBRIDGE)]
        self.assertEqual([b.lived for b in town_boxes(marks, 1890)], [False, True])
        self.assertEqual(boxes(marks, 1890)[0], ('Millbrook', 1840, 1862))

    def test_born_and_died_in_one_town_lived_there(self):
        marks = [mark('1840-02-01', BIRTH, MILLBROOK), mark('1901-05-01', DEATH, MILLBROOK)]
        self.assertEqual(boxes(marks, 1901), [('Millbrook', 1840, 1901)])
        self.assertTrue(town_boxes(marks, 1901)[0].lived)

    def test_the_papers_at_home_date_the_move_later(self):
        # The Millbrook paper still has him at home in 1881, after the 1880
        # Stowbridge residence: that was too short a stay, and he moves in
        # 1886.
        marks = [mark('1870-06-01', CENSUS, MILLBROOK), mark('1880-01-01', HOME, STOWBRIDGE),
                 mark('1881-03-01', NEWS, MILLBROOK), mark('1886-01-01', HOME, STOWBRIDGE)]
        self.assertEqual(boxes(marks), [('Millbrook', 1870, 1886), ('Stowbridge', 1886, None)])

    def test_a_box_never_opens_at_a_newspaper_item(self):
        # Back to Millbrook: the paper's notice a year before the census
        # sits in the Stowbridge box; the Millbrook box opens at the census.
        marks = [mark('1870-06-01', CENSUS, MILLBROOK), mark('1880-06-01', CENSUS, STOWBRIDGE),
                 mark('1889-05-01', NEWS, MILLBROOK), mark('1890-06-01', CENSUS, MILLBROOK)]
        self.assertEqual(boxes(marks), [('Millbrook', 1870, 1880), ('Stowbridge', 1880, 1890),
                                        ('Millbrook', 1890, None)])

    def test_a_town_known_only_from_the_papers_is_a_visit(self):
        marks = [mark('1870-06-01', CENSUS, MILLBROOK), mark('1875-01-01', NEWS, PELLHAM),
                 mark('1877-01-01', NEWS, PELLHAM), mark('1880-06-01', CENSUS, MILLBROOK)]
        self.assertEqual(boxes(marks), [('Millbrook', 1870, None)])

    def test_a_stay_the_papers_alone_give_is_no_box(self):
        # The papers name him in Millbrook again in 1890 and 1925, but
        # nothing else does: he stays in Stowbridge.
        marks = [mark('1870-06-01', CENSUS, MILLBROOK), mark('1880-06-01', CENSUS, STOWBRIDGE),
                 mark('1890-01-01', NEWS, MILLBROOK), mark('1900-06-01', CENSUS, STOWBRIDGE),
                 mark('1925-01-01', NEWS, MILLBROOK)]
        self.assertEqual(boxes(marks), [('Millbrook', 1870, 1880), ('Stowbridge', 1880, None)])

    def test_a_newspaper_item_never_lengthens_a_stay(self):
        # The Stowbridge stay is the 1859 residence; the 1855 notice in the
        # Stowbridge paper does not make it four years long. A year before
        # the 1860 census at home, it is a visit.
        marks = [mark('1850-06-01', CENSUS, MILLBROOK), mark('1855-01-01', NEWS, STOWBRIDGE),
                 mark('1859-01-01', HOME, STOWBRIDGE), mark('1860-06-01', CENSUS, MILLBROOK),
                 mark('1880-06-01', CENSUS, STOWBRIDGE)]
        self.assertEqual(boxes(marks), [('Millbrook', 1850, 1880), ('Stowbridge', 1880, None)])

    def test_a_newspaper_item_never_dates_the_next_town_after_a_birth(self):
        # Born in Stowbridge; the Millbrook paper names him a year later,
        # but the first Millbrook record of his own is the 1860 census.
        marks = [mark('1850-03-01', BIRTH, STOWBRIDGE), mark('1851-01-01', NEWS, MILLBROOK),
                 mark('1860-06-01', CENSUS, MILLBROOK)]
        self.assertEqual(boxes(marks), [('Stowbridge', 1850, 1850), ('Millbrook', 1860, None)])

    def test_the_first_box_never_opens_at_a_newspaper_item(self):
        marks = [mark('1849-05-01', OTHER, STOWBRIDGE), mark('1852-01-01', NEWS, MILLBROOK),
                 mark('1860-06-01', CENSUS, PELLHAM), mark('1870-06-01', CENSUS, MILLBROOK)]
        self.assertEqual(boxes(marks), [('Pellham', 1860, 1870), ('Millbrook', 1870, None)])

    def test_a_stray_record_does_not_let_a_death_open_a_town(self):
        # A newspaper item or a single visit in the hospital town is not
        # living there: the death sits in the home town's box.
        for stray in (NEWS, OTHER):
            with self.subTest(stray=stray):
                marks = [mark('1900-06-01', CENSUS, MILLBROOK), mark('1905-01-01', stray, PELLHAM),
                         mark('1910-04-15', CENSUS, MILLBROOK), mark('1920-02-01', DEATH, PELLHAM)]
                self.assertEqual(boxes(marks, 1920), [('Millbrook', 1900, 1920)])

    def test_a_placeholder_year_is_left_out(self):
        marks = [mark('0001-01-01', HOME, PELLHAM), mark('1880-06-01', CENSUS, MILLBROOK)]
        self.assertEqual(boxes(marks), [('Millbrook', 1880, None)])

    def test_a_registered_town_names_its_box(self):
        written = Town('town', 'MILLBROOK', MILLBROOK.key, 'Kansas')
        registered = town('Millbrook', lid='l-0000000001')
        got = town_boxes([mark('1880-06-01', CENSUS, written), mark('1882-01-01', HOME, registered)])
        self.assertEqual(got[0].town.name, 'Millbrook')
        self.assertEqual(got[0].town.place_id, 'l-0000000001')

    def test_a_box_lists_the_records_that_put_the_person_there(self):
        marks = [mark('1880-06-01', CENSUS, MILLBROOK, cid='c-0000000001'),
                 mark('1882-01-01', OTHER, PELLHAM, cid='c-0000000002'),
                 mark('1884-01-01', HOME, MILLBROOK, cid='c-0000000003')]
        self.assertEqual(town_boxes(marks)[0].claims, ['c-0000000001', 'c-0000000003'])


class TimelinePeriodsTests(unittest.TestCase):
    """The timeline's lines laid into the boxes (`site.timeline_periods`)."""

    @staticmethod
    def _box(name, start, lo, hi):
        return {'key': name, 'short': name, 'start': start, 'lo': lo, 'hi': hi, 'claims': []}

    @staticmethod
    def _line(n, year, when=None):
        return {'n': n, 'year': year, 'when': when or f'{year:04d} {year}-06-01'}

    def _laid(self, entries, boxes, home_line=None):
        return [([e['n'] for e in p['entries']], (p['span'] or {}).get('key'), p['lo'], p['hi'])
                for p in site.timeline_periods(entries, boxes, home_line)]

    def test_a_line_sits_in_the_box_its_date_falls_in_whatever_place_it_names(self):
        # A family row in another town, a visit, a newspaper item: all in
        # the box of the town he lived in then.
        boxes = [self._box('Ashford', '1838 1838-03-14', 1838, 1865),
                 self._box('Millbrook', '1865 1865-01-01', 1865, 1886),
                 self._box('Stowbridge', '1886 1886-01-01', 1886, 1906)]
        entries = [self._line(1, 1838, '1838 1838-03-14'), self._line(2, 1862),
                   self._line(3, 1865, '1865 1865-02-08'), self._line(4, 1875),
                   self._line(5, 1885), self._line(6, 1886, '1886 1886-03-01'),
                   self._line(7, 1906, '1906 1906-02-15')]
        self.assertEqual(self._laid(entries, boxes),
                         [([1, 2], 'Ashford', 1838, 1865), ([3, 4, 5], 'Millbrook', 1865, 1886),
                          ([6, 7], 'Stowbridge', 1886, 1906)])

    def test_each_box_is_drawn_once(self):
        # A line whose date sorts it back into an earlier box (a decade
        # heading put it later) stays in the box the lines have reached.
        boxes = [self._box('Millbrook', '1865 1865-01-01', 1865, 1886),
                 self._box('Stowbridge', '1886 1886-01-01', 1886, 1906)]
        entries = [self._line(1, 1870), self._line(2, 1890), self._line(3, 1885), self._line(4, 1895)]
        laid = self._laid(entries, boxes)
        self.assertEqual([k for _n, k, _lo, _hi in laid], ['Millbrook', 'Stowbridge'])

    def test_lines_before_the_first_box_and_after_the_death_sit_outside(self):
        boxes = [self._box('Millbrook', '1865 1865-01-01', 1865, 1906)]
        entries = [self._line(1, 1860), self._line(2, 1870), self._line(3, 1906),
                   self._line(4, 1920)]
        self.assertEqual(self._laid(entries, boxes),
                         [([1], None, None, None), ([2, 3], 'Millbrook', 1865, 1906),
                          ([4], None, None, None)])

    def test_an_open_last_box_runs_to_its_last_line(self):
        boxes = [self._box('Millbrook', '1865 1865-01-01', 1865, None)]
        self.assertEqual(self._laid([self._line(1, 1870), self._line(2, 1931)], boxes),
                         [([1, 2], 'Millbrook', 1865, 1931)])

    def test_a_box_no_line_falls_in_gets_its_living_in_line(self):
        # Two censuses in Stowbridge make no line of their own.
        boxes = [self._box('Millbrook', '1865 1865-01-01', 1865, 1890),
                 self._box('Stowbridge', '1890 1890-06-01', 1890, 1906)]
        entries = [self._line(1, 1870)]
        laid = self._laid(entries, boxes, lambda b: {'n': 'Living in ' + b['short'], 'year': b['lo'],
                                                     'when': b['start']})
        self.assertEqual(laid, [([1], 'Millbrook', 1865, 1890),
                                (['Living in Stowbridge'], 'Stowbridge', 1890, 1906)])
        self.assertEqual(self._laid(entries, boxes)[1:], [])

    def test_lines_after_a_closed_box_sit_outside_until_the_next_box(self):
        # A birth-town box closes at the birth year (#834): the years until
        # the next town are in no box.
        boxes = [dict(self._box('Bergen', '1900 1900-05-02', 1900, 1900), closed=True),
                 self._box('Ashford', '1920 1920-01-05', 1920, 1950)]
        entries = [self._line(1, 1900, '1900 1900-05-02'), self._line(2, 1900, '1900 1900-09-01'),
                   self._line(3, 1912), self._line(4, 1930)]
        self.assertEqual(self._laid(entries, boxes),
                         [([1, 2], 'Bergen', 1900, 1900), ([3], None, None, None),
                          ([4], 'Ashford', 1920, 1950)])

    def test_with_no_boxes_one_plain_period_holds_every_dated_line(self):
        self.assertEqual(self._laid([self._line(1, 1870), {'n': 2, 'year': None}], []),
                         [([1], None, None, None)])


class NewspaperMarkTests(unittest.TestCase):
    """A residence from a newspaper is a home record; any other newspaper
    item never opens a town."""

    def _page(self, claims):
        from test_site import _Base

        class Probe(_Base):
            def runTest(self):
                pass
        probe = Probe()
        probe.setUp()
        try:
            pid = 'p-aaaaaaaaaa'
            probe._seed_person(pid, 'Thomas Hartley', surname='Hartley')
            probe._seed_source('s-1111111111', 'Fairview Herald', source_type='newspaper',
                               people=(pid,))
            for n, (ctype, value, date) in enumerate(claims, 1):
                probe._seed_claim(f'c-000000000{n}', 's-1111111111', ctype, value,
                                  date_edtf=date, place_text='Topeka, Kansas', persons=(pid,))
            probe._run(linked=False)
            return probe._read(f'persons/{pid}.html')
        finally:
            probe.tearDown()

    def test_a_newspaper_residence_opens_its_town(self):
        page = self._page([('residence', 'Living in Topeka', '1890')])
        self.assertIn('Living in Topeka', page)
        self.assertRegex(page, r'class="tl-place[^"]*"><span><span class="visually-hidden">In '
                               r'</span>Topeka')

    def test_newspaper_items_alone_open_no_box(self):
        page = self._page([('occupation', 'Clerk at the Topeka mill', '1890'),
                           ('event', 'Spoke at the Topeka fair', '1893')])
        self.assertIn('Clerk at the Topeka mill', page)
        self.assertNotIn('class="tl-place', page)


class LivedInEvidenceTests(unittest.TestCase):
    """Only records that can say someone lived somewhere make a town a home
    (#834, #846): a birth alone gives a box for the birth year and no
    "Lived in"; an event (a trip, a visit) never opens a box."""

    def _page(self, claims):
        from test_site import _Base

        class Probe(_Base):
            def runTest(self):
                pass
        probe = Probe()
        probe.setUp()
        try:
            pid = 'p-aaaaaaaaaa'
            probe._seed_person(pid, 'Thomas Hartley', surname='Hartley')
            probe._seed_source('s-1111111111', 'Family papers', source_type='other',
                               people=(pid,))
            for n, (ctype, value, date, where, *sub) in enumerate(claims, 1):
                probe._seed_claim(f'c-{n:010d}', 's-1111111111', ctype, value,
                                  date_edtf=date, place_text=where, persons=(pid,),
                                  subtype=sub[0] if sub else None)
            probe._run(linked=False)
            return probe._read(f'persons/{pid}.html')
        finally:
            probe.tearDown()

    @staticmethod
    def _boxes(page):
        out = []
        for m in re.finditer(r'<p class="tl-place(?![^"]*tl-place-none)[^"]*">(.*?)</p>', page, re.S):
            out.append(' '.join(re.sub(r'<[^>]+>', ' ', m.group(1)).split()).replace('In ', '', 1))
        return out

    @staticmethod
    def _lived(page):
        m = re.search(r'<dt id="fact-lived-in">.*?</dt>\s*<dd>(.*?)</dd>', page, re.S)
        return ' '.join(re.sub(r'<[^>]+>', ' ', m.group(1)).split()) if m else ''

    def test_a_birth_and_a_distant_death_say_nowhere_was_home(self):
        page = self._page([('birth', 'Born', '1702-12-13', 'Fairview, Kansas'),
                           ('death', 'Died', '1761-10-27', 'Easton, Kansas')])
        self.assertEqual(self._lived(page), '')
        self.assertEqual(self._boxes(page), ['Fairview 1702'])
        self.assertIn('Easton', page)   # the death line is still there

    def test_a_birth_and_a_home_forty_years_on_in_that_town_is_a_box_as_before(self):
        page = self._page([('birth', 'Born', '1840-02-01', 'Fairview, Kansas'),
                           ('residence', 'Living in Fairview', '1880', 'Fairview, Kansas'),
                           ('death', 'Died', '1890-03-01', 'Fairview, Kansas')])
        self.assertEqual(self._lived(page), 'Fairview')
        self.assertEqual(self._boxes(page), ['Fairview 1840 to 1890'])

    def test_a_birth_and_censuses_elsewhere_are_unchanged(self):
        page = self._page([('birth', 'Born', '1840-02-01', 'Fairview, Kansas'),
                           ('census', 'In the census', '1841', 'Easton, Kansas'),
                           ('census', 'In the census', '1850', 'Easton, Kansas')])
        self.assertEqual(self._lived(page), 'Easton')
        self.assertEqual(self._boxes(page), ['Easton 1840 to 1850'])

    def test_events_abroad_open_no_box_and_no_lived_in(self):
        page = self._page([
            ('residence', 'Living in Fairview', '1962', 'Fairview, Kansas'),
            ('event', 'A student from Troyes stayed with her', '1976', 'Troyes, France (1977 visit)',
             'visit'),
            ('event', 'Trip to France', '1977', 'Troyes, France', 'trip'),
            ('residence', 'Living in Fairview', '1979', 'Fairview, Kansas')])
        self.assertEqual(self._lived(page), 'Fairview')
        self.assertEqual(len(self._boxes(page)), 1)
        self.assertTrue(self._boxes(page)[0].startswith('Fairview 1962'))
        self.assertIn('Troyes', page)   # still on the timeline

    def test_an_uncertain_wedding_date_in_the_birth_town_is_no_home(self):
        page = self._page([('birth', 'Born', '1840', 'Fairview, Kansas'),
                           ('marriage', 'Married', '1860/1862', 'Fairview, Kansas'),
                           ('census', 'In the census', '1870', 'Easton, Kansas'),
                           ('census', 'In the census', '1880', 'Easton, Kansas'),
                           ('death', 'Died', '1890', 'Easton, Kansas')])
        self.assertEqual(self._lived(page), 'Easton')

    def test_a_residence_abroad_is_a_box_as_before(self):
        page = self._page([('residence', 'Living in Troyes', '1976', 'Troyes, France')])
        self.assertEqual(self._lived(page), 'Troyes')
        self.assertEqual(self._boxes(page), ['Troyes 1976'])


class InstitutionInACountyTests(unittest.TestCase):
    """A residence written as an institution and its county ("Soldiers'
    Home, Riverton [County], California") names no town: it sits with the
    town in its own state and never splits the long stay at the home in
    two (#836). A county or state record in another state is still a stay
    there, and a bracketed parish abroad is still a village."""

    def _page(self, records, places=()):
        from test_site import _Base

        class Probe(_Base):
            def runTest(self):
                pass
        probe = Probe()
        probe.setUp()
        try:
            pid = 'p-aaaaaaaaaa'
            probe._seed_person(pid, 'Thomas Hartley', surname='Hartley')
            probe._seed_source('s-1111111111', 'Home register', source_type='other', people=(pid,))
            for lid, name, hierarchy in places:
                probe.conn.execute('INSERT INTO places(id, name, hierarchy) VALUES (?,?,?)',
                                   (lid, name, hierarchy))
            for n, (ctype, date, where) in enumerate(records, 1):
                cid = f'c-{n:010d}'
                lid = where if str(where).startswith('l-') else None
                probe._seed_claim(cid, 's-1111111111', ctype, 'Living there', date_edtf=date,
                                  place_text=None if lid else where, persons=(pid,))
                if lid:
                    probe.conn.execute('UPDATE claims SET place_id = ? WHERE id = ?', (lid, cid))
            probe._run(linked=False)
            return probe._read(f'persons/{pid}.html')
        finally:
            probe.tearDown()

    def test_one_easton_box_from_1904(self):
        page = self._page([('residence', '1904', 'l-hs0wwyd15z'),
                           ('residence', '1907', "Soldiers' Home, Riverton [County], California"),
                           ('residence', '1910', 'l-hs0wwyd15z')],
                          [('l-hs0wwyd15z', 'Easton', 'Easton, Riverton County, California, USA')])
        self.assertEqual(LivedInEvidenceTests._boxes(page), ['Easton 1904 to 1910'])
        self.assertEqual(LivedInEvidenceTests._lived(page), 'Easton')
        self.assertNotIn('Riverton 1907', page)

    def test_years_at_a_hospital_in_another_state_are_a_stay_there(self):
        hospital = 'State Hospital, Riverton County, California'
        page = self._page([('census', '1900', 'Easton, Ohio'),
                           ('residence', '1902', hospital), ('residence', '1905', hospital),
                           ('census', '1910', hospital), ('residence', '1913', hospital),
                           ('census', '1920', 'Easton, Ohio')])
        self.assertEqual([b.split()[0] for b in LivedInEvidenceTests._boxes(page)],
                         ['Easton', 'California', 'Easton'])

    def test_a_bracketed_parish_abroad_is_still_its_village(self):
        for written in ('Easton (parish), Somerset, England', 'Easton [Parish], Somerset, England'):
            with self.subTest(written=written):
                page = self._page([('census', '1841', written), ('census', '1851', written),
                                   ('census', '1861', 'Wells, Somerset, England')])
                self.assertEqual(LivedInEvidenceTests._boxes(page),
                                 ['Easton 1841 to 1861', 'Wells 1861'])


class BusyManPageTests(unittest.TestCase):
    """The busy-person archive's man: born in Ashford, Ohio in 1838 (four
    records name the town, eight only Ohio), married there in 1864, lived in
    Millbrook from 1865 (the town, a house, a ward, a hotel, two wards and
    streets by words only, a county record in 1885, a day in Pellham in
    1875), then Stowbridge from 1886 until his death in 1906, buried back in
    Millbrook's cemetery."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.root = Path(cls._tmp.name) / 'archive'
        cls.ids = busy_person.make_busy_archive(cls.root, living_visitors=True)
        busy_person.build_busy_index(cls.root)
        cls.out = Path(cls._tmp.name) / 'site'
        busy_person.build_busy_site(cls.root, cls.out, site, linked=False)
        cls.page = (cls.out / 'persons' / f"{cls.ids['man']}.html").read_text(encoding='utf-8')
        cls.timeline = cls.page[cls.page.index('id="timeline"'):cls.page.index('</section>', cls.page.index('id="timeline"'))]

    def _boxes(self):
        out = []
        for m in re.finditer(r'<p class="tl-place(?![^"]*tl-place-none)[^"]*">(.*?)</p>', self.timeline, re.S):
            text = ' '.join(re.sub(r'<[^>]+>', ' ', m.group(1)).split())
            out.append(text.replace('In ', '', 1))
        return out

    def test_his_boxes_are_the_three_towns_he_lived_in(self):
        self.assertEqual(self._boxes(), ['Ashford 1838 to 1865', 'Millbrook 1865 to 1886',
                                         'Stowbridge 1886 to 1906'])

    def test_each_town_is_labelled_once(self):
        for name in ('Ashford', 'Millbrook', 'Stowbridge'):
            self.assertEqual(sum(1 for b in self._boxes() if b.startswith(name + ' ')), 1, name)

    def test_no_box_for_the_house_the_ward_the_county_the_visit_or_the_grave(self):
        text = ' '.join(self._boxes())
        for name in ('Elm Street', 'Ward', 'Grand Hotel', 'Breton', 'Pellham', 'Quillan',
                     'Riverside', 'Ohio'):
            self.assertNotIn(name, text)

    def test_the_visit_sits_inside_its_box_and_the_burial_after_the_last(self):
        # The Pellham day opens no box of its own. Its record is a town
        # program, not a newspaper item, so it is a row of his own events
        # (TOOLING §12, "Life at a glance: one row per fact"), inside the
        # Millbrook box with his work there. The burial in Millbrook's cemetery opens no Millbrook
        # box: it comes after the death that closes the Stowbridge box, so
        # it sits outside every box.
        boxes = re.findall(r'<p class="tl-place([^"]*)"[^>]*>(.*?)</p>\s*<ul class="tl">(.*?)</ul>',
                           self.timeline, re.S)
        lines = {('' if 'tl-place-none' in c else
                  ' '.join(re.sub(r'<[^>]+>', ' ', b).split()).split()[1]): l
                 for c, b, l in boxes}
        self.assertNotIn('Pellham', lines)
        self.assertRegex(lines['Millbrook'], r'Visited <a [^>]*>Pellham</a>')
        self.assertIn('Worked as a miller', lines['Millbrook'])
        self.assertNotIn('Buried', lines['Stowbridge'])
        self.assertIn('Buried', lines[''])

    def test_a_living_relative_still_has_no_page_and_no_box_names_her_visit(self):
        alice = self.ids['visitors'][0]
        self.assertFalse((self.out / 'persons' / f'{alice}.html').exists())
        self.assertNotIn('Quillan', ' '.join(self._boxes()))


if __name__ == '__main__':
    unittest.main()
