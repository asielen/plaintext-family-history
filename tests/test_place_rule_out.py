"""A town and its own county or state are not two different places (#832).

Registered places need no `within:` link. With none, a birth at Fairview and
a census that says only "Kansas" used to print "The records disagree" and
could change the headline date. The written `hierarchy:` settles it.

A place written out in words is held against another, or against a registered
place's path, level by level: "Kans." is Kansas, a town in another state is a
different place, and a pair the words cannot settle is neither.
"""
import sqlite3
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'tools'))

import _lib  # noqa: E402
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


LARKSPUR = 'Larkspur, Breton County, Kansas, USA'


def _words(text):
    return {'place_id': None, 'place_text': text}


class _WrittenPlaces(unittest.TestCase):
    alternates = [('lark', 'Hartley Landing')]

    def setUp(self):
        self.c = _conn([('town', 'Fairview', TOWN, None), ('lark', 'Larkspur', LARKSPUR, None),
                        ('easton', 'Easton', OTHER_STATE, None), ('bare', None, None, None)])
        self.c.execute('create table place_names(place_id text, alt_name text)')
        self.c.executemany('insert into place_names values(?,?)', self.alternates)

    def verdict(self, a, b):
        a, b = (x if isinstance(x, dict) else _words(x) for x in (a, b))
        found = _lib.compare_claim_places(self.c, a, b)
        self.assertEqual(found, _lib.compare_claim_places(self.c, b, a), 'the order changed the answer')
        return found

    def assertAgree(self, a, b):
        self.assertEqual(self.verdict(a, b), 'agree', (a, b))

    def assertDisagree(self, a, b):
        self.assertEqual(self.verdict(a, b), 'disagree', (a, b))

    def assertNotCompared(self, a, b):
        self.assertEqual(self.verdict(a, b), 'not-compared', (a, b))
        self.assertFalse(claim_places_rule_out(self.c, *(x if isinstance(x, dict) else _words(x)
                                                         for x in (a, b))))


class WrittenOutTests(_WrittenPlaces):
    def test_a_state_reads_the_same_however_it_is_shortened(self):
        self.assertAgree('Fairview, Kans.', 'Fairview, Kansas')
        self.assertAgree('Kansas', 'Fairview, Kans.')
        for a, b in (('Easton, N. Y.', 'Easton, New York'), ('Easton, NY', 'Easton, New York, USA'),
                     ('Topeka, KS', 'Topeka, Kan.'), ('Lakeside, W. Va.', 'Lakeside, West Virginia'),
                     ('Lakeside, Ont.', 'Lakeside, Ontario, Canada'), ('Lakeside, Ga.', 'Georgia, USA'),
                     ('Lakeside, Que.', 'Québec')):
            self.assertAgree(a, b)

    def test_one_country_two_spellings(self):
        self.assertAgree('USA', 'United States')
        self.assertAgree('Elm Hill Cemetery, Fairview, Kansas, USA',
                         'Elm Hill Cemetery, Fairview, Kansas, United States')
        self.assertAgree('U.S.A.', 'Fairview, Kansas')

    def test_a_county_named_without_the_word(self):
        self.assertAgree('Lakeside, Marsh', 'Lakeside, Marsh County')
        self.assertAgree('Lakeside, Marsh, Kansas', 'Lakeside, Marsh County, Kansas')
        self.assertAgree('Lakeside, Marsh Co., Kans.', 'Lakeside, Marsh County, Kansas, USA')

    def test_a_town_or_a_state_is_not_the_county_of_its_name(self):
        self.assertNotCompared('Fairview', 'Fairview County')
        self.assertNotCompared('Fairview, Kansas', 'Fairview County, Kansas')
        self.assertNotCompared('Washington', 'Washington County')
        self.assertNotCompared('Easton, Washington', 'Easton, Washington County')
        self.assertDisagree('Easton, Washington', 'Easton, Washington County, New York')

    def test_two_towns_counties_states_or_countries_disagree(self):
        self.assertDisagree('Fairview, Kansas', 'Fairview, Missouri')
        self.assertDisagree('Fairview, Kansas', 'Millbrook, Kansas')
        self.assertDisagree('Breton County, Kansas', 'Marsh County, Kansas')
        self.assertDisagree('Lakeside, Marsh County, Kansas', 'Lakeside, Breton County, Kansas')
        self.assertDisagree('Kansas', 'New York')
        self.assertDisagree('Germany', 'Kansas')
        self.assertDisagree('London, Ontario', 'London, England')

    def test_a_county_beside_a_town_with_no_county_is_not_compared(self):
        self.assertNotCompared('Breton County, Kansas', 'Fairview, Kans.')

    def test_a_record_that_names_no_place_contradicts_nothing(self):
        self.assertAgree('', 'Fairview, Kansas')
        self.assertAgree(None, _p('bare'))


class AlternateNameTests(_WrittenPlaces):
    def test_an_alternate_name_is_its_place(self):
        self.assertAgree('Hartley Landing, Kansas', 'Larkspur, Kansas')
        self.assertAgree('Hartley Landing, Kans.', _p('lark'))
        self.assertAgree('Elm Hill Cemetery, Hartley Landing, Kansas', 'Larkspur, Kansas')

    def test_the_same_words_in_another_state_are_another_place(self):
        self.assertDisagree('Hartley Landing, Ohio', 'Larkspur, Ohio')

    def test_without_the_alternate_name_they_are_two_towns(self):
        self.c.execute('delete from place_names')
        self.assertDisagree('Hartley Landing, Kansas', 'Larkspur, Kansas')

    def test_a_name_two_places_answer_to_is_not_resolved(self):
        self.c.execute("insert into place_names values('town', 'Hartley Landing')")
        self.assertDisagree('Hartley Landing, Kansas', 'Larkspur, Kansas')

    def test_a_name_another_place_has_as_its_own_is_not_resolved(self):
        self.c.execute("insert into places values('own', 'Hartley Landing', null, null)")
        self.assertDisagree('Hartley Landing, Kansas', 'Larkspur, Kansas')

    def test_an_index_without_alternate_names_still_compares(self):
        self.c.execute('drop table place_names')
        self.assertAgree('Fairview, Kans.', _p('town'))
        self.assertDisagree('Hartley Landing, Kansas', 'Larkspur, Kansas')


class RegisteredAgainstWordsTests(_WrittenPlaces):
    def test_by_the_registered_places_whole_path(self):
        self.assertAgree(_p('town'), 'Breton County, Kansas')
        self.assertAgree(_p('town'), 'Fairview, Breton, Kans.')
        self.assertDisagree(_p('town'), 'Easton, Washington County, New York')
        self.assertDisagree(_p('town'), 'Millbrook, Marsh County, Kansas')

    def test_a_registered_place_with_no_name_is_not_compared(self):
        self.assertNotCompared(_p('bare'), 'Fairview, Kansas')

    def test_the_registry_is_read_once_for_many_records(self):
        reader = _lib.PlaceReader(self.c)
        asked = []
        self.c.set_trace_callback(asked.append)
        texts = [f'Lakeside {n}, Kansas' for n in range(40)]
        for text in texts:
            _lib.compare_claim_places(self.c, _p('town'), _words(text), reader)
            _lib.compare_claim_places(self.c, _words(texts[0]), _words(text), reader)
        self.c.set_trace_callback(None)
        self.assertLessEqual(len(asked), 4, asked)


class NotComparedFactTests(_WrittenPlaces):
    """A record whose place could not be compared counts neither for nor
    against the version a page shows."""

    def _birth(self, n, place, **kw):
        return {'id': f'c-{n}', 'type': 'birth', 'date_min': '1861-03-04', 'date_max': '1861-03-04',
                'place_id': None, 'place_text': place, 'source_id': f's-{n}', 'confidence': 'medium',
                'source_class': 'original', 'source_type': 'register', 'original_source': '', **kw}

    def _ids(self, recs):
        return sorted(r['id'] for r in recs)

    def test_it_is_neither_support_nor_a_disagreement(self):
        found = fact_certainty(self.c, self._birth(1, 'Fairview, Kans.'),
                               [self._birth(2, 'Breton County, Kansas')])
        self.assertEqual(found['level'], 'one-record')
        self.assertEqual(found['pieces'], 1)
        self.assertEqual(found['disagreeing'], [])
        self.assertEqual(self._ids(found['uncompared']), ['c-2'])

    def test_records_that_agree_are_counted_beside_it(self):
        found = fact_certainty(self.c, self._birth(1, 'Fairview, Kans.'),
                               [self._birth(2, 'Breton County, Kansas'), self._birth(3, 'Kansas'),
                                self._birth(4, 'Fairview, Kansas, USA')])
        self.assertEqual(self._ids(found['agreeing']), ['c-1', 'c-3', 'c-4'])
        self.assertEqual(self._ids(found['uncompared']), ['c-2'])
        self.assertNotEqual(found['level'], 'disagree')

    def test_a_town_and_its_county_both_support_the_registered_town(self):
        found = fact_certainty(self.c, self._birth(1, '', place_id='town'),
                               [self._birth(2, 'Fairview, Kansas'), self._birth(3, 'Breton County, Kansas')])
        self.assertEqual(self._ids(found['agreeing']), ['c-1', 'c-2', 'c-3'])

    def test_two_that_rule_each_other_out_still_disagree(self):
        found = fact_certainty(self.c, self._birth(1, 'Fairview, Kans.'),
                               [self._birth(2, 'Breton County, Kansas'),
                                self._birth(3, 'Marsh County, Kansas')])
        self.assertEqual(found['level'], 'disagree')
        self.assertEqual(self._ids(found['disagreeing']), ['c-2', 'c-3'])

    def test_one_set_aside_settles_nothing(self):
        found = fact_certainty(self.c, self._birth(1, 'Fairview, Kans.'), (),
                               [self._birth(2, 'Breton County, Kansas')])
        self.assertEqual(found['set_aside'], [])

    def test_it_adds_no_weight_to_the_headline(self):
        # Two records agree on 4 March in Fairview; one county record that
        # could not be compared with it does not make a third.
        rows = [self._birth(1, 'Breton County, Kansas'), self._birth(2, 'Fairview, Kans.'),
                self._birth(3, 'Fairview, Kansas')]
        self.assertEqual(min(rows, key=vital_pick_order(self.c, rows))['id'], 'c-2')

    def test_dates_that_do_not_overlap_decide_on_their_own(self):
        a = self._birth(1, 'Fairview, Kans.')
        for place in ('Fairview, Kansas', 'Breton County, Kansas'):
            b = self._birth(2, place, date_min='1862-01-01', date_max='1862-12-31')
            self.assertTrue(_lib.same_fact_records_disagree(self.c, a, b), place)

    def test_a_registered_place_leads_among_otherwise_equal_records(self):
        written = self._birth(1, 'Fairview, Kansas')
        registered = self._birth(2, '', place_id='town')
        self.assertEqual(min([written, registered], key=_lib.vital_pick_key)['id'], 'c-2')
        rows = [written, registered]
        self.assertEqual(min(rows, key=vital_pick_order(self.c, rows))['id'], 'c-2')
        sure = dict(written, confidence='high')
        self.assertEqual(min([sure, registered], key=_lib.vital_pick_key)['id'], 'c-1')
        vague = dict(registered, date_max='1861-03-31')
        self.assertEqual(min([written, vague], key=_lib.vital_pick_key)['id'], 'c-1')


class LintReadsAlternateNamesTests(unittest.TestCase):
    def test_an_event_at_a_place_agrees_with_a_claim_by_its_other_name(self):
        import lint
        reg = lint.Registry(Path("."), {})
        reg.place_ids.add('l-1111111111')
        reg.place_rows['l-1111111111'] = {'id': 'l-1111111111', 'name': 'Larkspur',
                                          'hierarchy': LARKSPUR, 'alt_names': ['Hartley Landing']}
        conn = lint._registry_places_conn(reg)
        stored = _p('l-1111111111')
        self.assertFalse(claim_places_rule_out(conn, stored, _words('Hartley Landing, Kansas')))
        self.assertTrue(claim_places_rule_out(conn, stored, _words('Easton, New York')))


if __name__ == '__main__':
    unittest.main()
