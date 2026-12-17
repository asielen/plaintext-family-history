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


class FullPathTests(unittest.TestCase):
    """Registered places are judged by their whole path (SPEC §15): their
    name, the places they sit `within:`, then the top one's `hierarchy:`."""

    def setUp(self):
        self.c = _conn([
            ('fv', 'Fairview', TOWN, None), ('fvcem', 'City Cemetery', None, 'fv'),
            ('ea', 'Easton', OTHER_STATE, None), ('eacem', 'City Cemetery', None, 'ea'),
            ('ks', 'Kansas', STATE, None),
            ('sp1', 'Springfield', None, None), ('sp2', 'Springfield', None, None),
            ('wtown', 'Washington', 'Washington, Daviess County, Indiana, USA', None),
            ('wdc', 'Washington', 'Washington, D.C., USA', None),
            ('wstate', 'Washington', 'Washington, USA', None),
            ('wcounty', 'Washington County', 'Washington County, New York, USA', None)])

    def test_same_named_places_in_different_towns_rule_out(self):
        self.assertTrue(claim_places_rule_out(self.c, _p('fvcem'), _p('eacem')))

    def test_two_places_with_the_same_bare_name_rule_out(self):
        self.assertTrue(claim_places_rule_out(self.c, _p('sp1'), _p('sp2')))

    def test_a_cemetery_within_a_town_agrees_with_the_state(self):
        self.assertFalse(claim_places_rule_out(self.c, _p('fvcem'), _p('ks')))
        self.assertFalse(claim_places_rule_out(self.c, _p('ks'), _p('fvcem')))

    def test_a_shared_first_word_is_not_a_containing_place(self):
        self.assertTrue(claim_places_rule_out(self.c, _p('wtown'), _p('wstate')))
        self.assertTrue(claim_places_rule_out(self.c, _p('wdc'), _p('wstate')))
        self.assertTrue(claim_places_rule_out(self.c, _p('wcounty'), _p('wstate')))
        self.assertFalse(place_is_coarser(self.c, 'wstate', 'wtown'))

    def test_a_missing_column_fails_loudly(self):
        c = sqlite3.connect(':memory:')
        c.execute('create table places(id text, within text)')
        c.executemany('insert into places values(?,?)', [('a', None), ('b', None)])
        with self.assertRaises(sqlite3.Error):
            claim_places_rule_out(c, _p('a'), _p('b'))


class CountrySpellingTests(unittest.TestCase):
    """A country written another way, or left off, is no difference."""

    def setUp(self):
        self.c = _conn([
            ('town', 'Fairview', TOWN, None),
            ('k1', 'Kansas', 'Kansas', None),
            ('k2', 'Kansas', 'Kansas, United States', None),
            ('k3', 'Kansas', 'Kansas, U.S.A.', None),
            ('k4', 'Kansas', None, None),
            ('town2', 'Fairview', 'Fairview, Breton County, Kansas', None),
            ('town3', 'Fairview', 'Fairview, Breton County, Kansas, United States of America', None),
            ('kca', 'Kansas', 'Kansas, Canada', None),
            ('usa', 'USA', 'USA', None),
            ('wtown', 'Washington', 'Washington, Daviess County, Indiana, USA', None),
            ('wstate', 'Washington', 'Washington, USA', None),
            ('wdc', 'Washington', 'Washington, D.C., USA', None)])

    def test_a_state_written_with_another_country_spelling_agrees(self):
        for k in ('k1', 'k2', 'k3', 'k4'):
            self.assertFalse(claim_places_rule_out(self.c, _p('town'), _p(k)), k)
            self.assertFalse(claim_places_rule_out(self.c, _p(k), _p('town')), k)

    def test_the_same_town_written_with_and_without_the_country_agrees(self):
        self.assertFalse(claim_places_rule_out(self.c, _p('town'), _p('town2')))
        self.assertFalse(claim_places_rule_out(self.c, _p('town2'), _p('town3')))
        self.assertFalse(claim_places_rule_out(self.c, _p('town'), _p('town3')))

    def test_two_different_countries_still_rule_out(self):
        self.assertTrue(claim_places_rule_out(self.c, _p('town'), _p('kca')))

    def test_a_country_alone_agrees_with_a_town_in_it(self):
        self.assertFalse(claim_places_rule_out(self.c, _p('town'), _p('usa')))

    def test_washington_cases_still_rule_out(self):
        self.assertTrue(claim_places_rule_out(self.c, _p('wtown'), _p('wstate')))
        self.assertTrue(claim_places_rule_out(self.c, _p('wdc'), _p('wstate')))


class CountryOnlyPlaceTests(unittest.TestCase):
    """A country by itself is coarser only than places that end in that
    country; a country the tools do not know is never dropped."""

    def setUp(self):
        self.c = _conn([
            ('usa', 'USA', 'USA', None),
            ('paris', 'Paris', 'Paris, France', None),
            ('town', 'Fairview', TOWN, None),
            ('nocountry', 'Fairview', 'Fairview, Breton County, Kansas', None),
            ('gstate', 'Georgia', 'Georgia, USA', None),
            ('tbilisi', 'Tbilisi', 'Tbilisi, Georgia', None)])

    def test_usa_does_not_agree_with_paris_france(self):
        self.assertTrue(claim_places_rule_out(self.c, _p('usa'), _p('paris')))
        self.assertTrue(claim_places_rule_out(self.c, _p('paris'), _p('usa')))
        self.assertFalse(place_is_coarser(self.c, 'usa', 'paris'))

    def test_usa_agrees_with_a_town_ending_in_usa(self):
        self.assertFalse(claim_places_rule_out(self.c, _p('usa'), _p('town')))
        self.assertTrue(place_is_coarser(self.c, 'usa', 'town'))

    def test_usa_against_a_town_with_no_country_stays_different(self):
        # The conservative answer: nothing says the country is the same.
        self.assertTrue(claim_places_rule_out(self.c, _p('usa'), _p('nocountry')))

    def test_georgia_the_state_is_not_georgia_the_country(self):
        self.assertTrue(claim_places_rule_out(self.c, _p('gstate'), _p('tbilisi')))


class LintSharesTheRuleTests(unittest.TestCase):
    def test_lint_conn_judges_a_town_and_its_state_as_compare_does(self):
        import lint
        reg = lint.Registry(Path("."), {})
        for pid, name, hier in (('l-1111111111', 'Fairview', TOWN), ('l-2222222222', 'Kansas', STATE)):
            reg.place_ids.add(pid)
            reg.place_rows[pid] = {'id': pid, 'name': name, 'hierarchy': hier}
        conn = lint._registry_places_conn(reg)
        self.assertFalse(claim_places_rule_out(conn, _p('l-1111111111'), _p('l-2222222222')))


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
