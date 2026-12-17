"""A town and its own county or state are not two different places (#832).

Registered places need no `within:` link. With none, a birth at Fairview and
a census that says only "Kansas" used to print "The records disagree" and
could change the headline date. The written `hierarchy:` settles it the way
two written-out places are settled.
"""
import sqlite3
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'tools'))

from _lib import claim_places_rule_out, fact_certainty, place_is_coarser, vital_pick_order  # noqa: E402

TOWN = 'Fairview, Breton County, Kansas, USA'
COUNTY = 'Breton County, Kansas, USA'
STATE = 'Kansas, USA'
OTHER_TOWN = 'Marlow, Breton County, Kansas, USA'
OTHER_STATE = 'Easton, Washington County, New York, USA'


def _conn(rows):
    c = sqlite3.connect(':memory:')
    c.execute('create table places(id text, name text, hierarchy text, within text)')
    c.executemany('insert into places values(?,?,?,?)', rows)
    return c


def _p(pid):
    return {'place_id': pid, 'place_text': ''}


class NoWithinTests(unittest.TestCase):
    def setUp(self):
        self.c = _conn([('town', 'Fairview', TOWN, None), ('county', 'Breton County', COUNTY, None),
                        ('state', 'Kansas', STATE, None), ('marlow', 'Marlow', OTHER_TOWN, None),
                        ('easton', 'Easton', OTHER_STATE, None), ('bare', 'Nowhere', None, None)])

    def test_town_and_its_county_agree(self):
        self.assertFalse(claim_places_rule_out(self.c, _p('town'), _p('county')))
        self.assertFalse(claim_places_rule_out(self.c, _p('county'), _p('town')))

    def test_town_and_its_state_agree(self):
        self.assertFalse(claim_places_rule_out(self.c, _p('town'), _p('state')))

    def test_two_towns_in_one_state_still_rule_each_other_out(self):
        self.assertTrue(claim_places_rule_out(self.c, _p('town'), _p('marlow')))

    def test_town_and_a_town_in_another_state_rule_out(self):
        self.assertTrue(claim_places_rule_out(self.c, _p('town'), _p('easton')))

    def test_a_county_does_not_agree_with_another_states_town(self):
        self.assertTrue(claim_places_rule_out(self.c, _p('county'), _p('easton')))

    def test_a_place_with_no_written_name_stays_different(self):
        c = _conn([('a', None, None, None), ('b', 'Kansas', STATE, None)])
        self.assertTrue(claim_places_rule_out(c, _p('a'), _p('b')))

    def test_within_still_connects_places(self):
        c = _conn([('t', 'X', 'X', 'k'), ('k', 'Y', 'Y', None)])
        self.assertFalse(claim_places_rule_out(c, _p('t'), _p('k')))


class CoarserTests(unittest.TestCase):
    def test_coarser_without_within(self):
        c = _conn([('town', 'Fairview', TOWN, None), ('state', 'Kansas', STATE, None),
                   ('easton', 'Easton', OTHER_STATE, None)])
        self.assertTrue(place_is_coarser(c, 'state', 'town'))
        self.assertFalse(place_is_coarser(c, 'town', 'state'))
        self.assertFalse(place_is_coarser(c, 'easton', 'town'))
        self.assertFalse(place_is_coarser(c, 'town', 'town'))


class HeadlineTests(unittest.TestCase):
    """The headline date does not move because a record is placed at a
    coarser registered place."""

    def setUp(self):
        self.c = _conn([('town', 'Fairview', TOWN, None), ('county', 'Breton County', COUNTY, None)])

    def _row(self, cid, sid, place, lo, hi, **kw):
        return {'id': cid, 'type': 'marriage', 'date_min': lo, 'date_max': hi, 'place_id': place,
                'place_text': None, 'source_id': sid, 'confidence': 'medium',
                'source_class': 'original', 'source_type': 'register', 'couple': None, **kw}

    def test_a_county_placed_open_date_does_not_outweigh_the_town_date(self):
        thirteenth = self._row('c-a', 's-1', 'town', '1840-02-13', '1840-02-13')
        before_15th = [self._row(f'c-{i}', f's-{i}', 'county', '1840-01-01', '1840-02-15')
                       for i in (2, 3, 4)]
        rows = [thirteenth, *before_15th]
        best = min(rows, key=vital_pick_order(self.c, rows))
        self.assertEqual(best['id'], 'c-a')

    def test_no_disagreement_is_reported(self):
        thirteenth = self._row('c-a', 's-1', 'town', '1840-02-13', '1840-02-13')
        before_15th = self._row('c-b', 's-2', 'county', '1840-01-01', '1840-02-15')
        cert = fact_certainty(self.c, thirteenth, [before_15th])
        self.assertNotEqual(cert['level'], 'disagree')


if __name__ == '__main__':
    unittest.main()
