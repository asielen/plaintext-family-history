"""
test_site_towns.py: which town a place is in (`site_towns`, TOOLING §12
"Towns: the roll-up rule").

What the family gains: a person's page will name Millbrook once for the
twenty years he lived there, not once for the house, once for the ward and
once for the hotel. These tests pin the rule every page that groups places
by town will share: a registered place follows `within:` to its town, a
place with only `hierarchy:` text or a claim with only written words is
read as "Town, County, State, Country", a county is never a town, and a
place with no town falls back to its state, then its country. Nothing here
changes a page yet.
"""

import importlib.util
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
from _lib import load_fha_yaml   # noqa: E402

_spec = importlib.util.spec_from_file_location('fha_site_towns_test', ROOT / 'tools' / 'site.py')
site = importlib.util.module_from_spec(_spec)
sys.modules['fha_site_towns_test'] = site
_spec.loader.exec_module(site)


def _place(lid, name, hierarchy=None, within=None, kind=None):
    return lid, {'id': lid, 'name': name, 'hierarchy': hierarchy, 'within': within, 'kind': kind}


# A small registry in the example archive's style. Fairview is a town with
# houses and a cemetery in it; Easton has only its hierarchy, like every
# place in a registry nobody has given kinds to.
REGISTRY = dict([
    _place('l-0000000001', 'Fairview', 'Fairview, Breton County, Kansas, USA', kind='town'),
    _place('l-0000000002', '214 N 5th St', within='l-0000000001', kind='address'),
    _place('l-0000000003', 'Fourth Ward', within='l-0000000001', kind='district'),
    _place('l-0000000004', 'Oak Hill Cemetery', within='l-0000000001', kind='cemetery'),
    _place('l-0000000005', 'Easton', 'Easton, Washington County, New York, USA'),
    _place('l-0000000006', 'Mount Hope Cemetery',
           'Mount Hope Cemetery, Easton, Washington County, New York, USA'),
    _place('l-0000000007', 'Breton County', 'Breton County, Kansas, USA'),
    _place('l-0000000008', 'Kansas', 'Kansas, USA'),
    _place('l-0000000009', 'England', 'England'),
    _place('l-000000000a', 'Springfield', 'Springfield, Sangamon County, Illinois, USA'),
    _place('l-000000000b', 'Springfield', 'Springfield, Greene County, Missouri, USA'),
    _place('l-000000000c', 'Riverton', 'Riverton, Cole County, Ohio, USA'),
    _place('l-000000000d', '9 Mill Lane', within='l-000000000c'),
])
ALT_NAMES = {'l-000000000c': ['Riverton City', 'Old Riverton']}


class RegisteredPlaces(unittest.TestCase):

    def setUp(self):
        self.towns = site_towns.TownReader(REGISTRY, ALT_NAMES)

    def test_kind_and_within_roll_up_to_the_town(self):
        for lid in ('l-0000000001', 'l-0000000002', 'l-0000000003', 'l-0000000004'):
            with self.subTest(lid=lid):
                town = self.towns.town_of(lid)
                self.assertEqual(town.level, 'town')
                self.assertEqual(town.name, 'Fairview')
                self.assertEqual(town.key, ('fairview', 'kansas'))
                self.assertEqual(town.state, 'Kansas')
                self.assertEqual(town.place_id, 'l-0000000001')

    def test_a_place_others_sit_within_is_a_town_without_a_kind(self):
        town = self.towns.town_of('l-000000000d')
        self.assertEqual((town.level, town.name, town.place_id), ('town', 'Riverton', 'l-000000000c'))
        self.assertEqual(town.state, 'Ohio')

    def test_hierarchy_text_only(self):
        town = self.towns.town_of('l-0000000005')
        self.assertEqual((town.level, town.name, town.key), ('town', 'Easton', ('easton', 'new york')))
        self.assertEqual(town.county, 'Washington County')
        self.assertEqual(town.country, 'USA')
        self.assertEqual(town.place_id, 'l-0000000005')

    def test_a_cemetery_registered_by_hierarchy_rolls_up_to_its_town(self):
        town = self.towns.town_of('l-0000000006')
        self.assertEqual((town.level, town.name, town.place_id), ('town', 'Easton', 'l-0000000005'))

    def test_county_is_never_a_town(self):
        town = self.towns.town_of('l-0000000007')
        self.assertEqual(town.level, 'state')
        self.assertEqual(town.name, 'Kansas')
        self.assertEqual(town.key, ('', 'kansas'))
        self.assertEqual(town.county, 'Breton County')

    def test_county_kind_is_never_a_town_whatever_its_words(self):
        towns = site_towns.TownReader(dict([_place('l-00000000f1', 'Breton', 'Breton, Kansas, USA',
                                                   kind='county')]))
        town = towns.town_of('l-00000000f1')
        self.assertEqual((town.level, town.name, town.county), ('state', 'Kansas', 'Breton'))

    def test_state_only(self):
        town = self.towns.town_of('l-0000000008')
        self.assertEqual((town.level, town.name, town.key), ('state', 'Kansas', ('', 'kansas')))

    def test_state_and_country_kinds_give_their_level_whatever_their_words(self):
        towns = site_towns.TownReader(dict([
            _place('l-00000000f2', 'Bavaria', 'Bavaria, Germany', kind='state'),
            _place('l-00000000f3', 'Wales', 'Wales', kind='country')]))
        town = towns.town_of('l-00000000f2')
        self.assertEqual((town.level, town.name, town.country), ('state', 'Bavaria', 'Germany'))
        town = towns.town_of('l-00000000f3')
        self.assertEqual((town.level, town.name), ('country', 'Wales'))

    def test_country_only(self):
        town = self.towns.town_of('l-0000000009')
        self.assertEqual((town.level, town.name, town.country), ('country', 'England', 'England'))

    def test_same_town_name_in_two_states_stays_apart(self):
        a = self.towns.town_of('l-000000000a')
        b = self.towns.town_of('l-000000000b')
        self.assertEqual(a.name, b.name)
        self.assertNotEqual(a.key, b.key)
        self.assertEqual((a.key, b.key), (('springfield', 'illinois'), ('springfield', 'missouri')))

    def test_a_coarse_registered_place_takes_the_finer_town_its_claim_names(self):
        town = self.towns.town_of('l-0000000007', 'Fairview, Breton County, Kansas')
        self.assertEqual((town.level, town.place_id), ('town', 'l-0000000001'))
        # A town in another state is not finer, it is a contradiction: the
        # registry stands.
        town = self.towns.town_of('l-0000000008', 'Easton, New York')
        self.assertEqual((town.level, town.name), ('state', 'Kansas'))

    def test_unknown_place_id_reads_the_words(self):
        town = self.towns.town_of('l-zzzzzzzzzz', 'Fairview, Kansas')
        self.assertEqual(town.place_id, 'l-0000000001')


class PlaceText(unittest.TestCase):

    def setUp(self):
        self.towns = site_towns.TownReader(REGISTRY, ALT_NAMES)

    def test_town_county_state(self):
        town = self.towns.town_of(None, 'Lockwood, Ellis County, Kansas')
        self.assertEqual((town.level, town.name, town.key), ('town', 'Lockwood', ('lockwood', 'kansas')))
        self.assertEqual((town.county, town.state), ('Ellis County', 'Kansas'))
        self.assertIsNone(town.place_id)

    def test_address_ward_and_building_inside_a_town_roll_up_to_it(self):
        for text in ('214 North 5th Street, Fairview, Breton County, Kansas',
                     'Second Ward, Fairview, Kansas',
                     'Fairview Ward 3, Breton County, Kansas',
                     'St. Mark\'s Church, Fairview, Kansas',
                     'Oak Hill Cemetery, Fairview, Breton County, Kansas, USA',
                     'Grand Hotel, Fairview, Kan.',
                     '12 Elm St., Fairview, KS 66044'):
            with self.subTest(text=text):
                town = self.towns.town_of(None, text)
                self.assertEqual((town.level, town.name, town.place_id),
                                 ('town', 'Fairview', 'l-0000000001'))

    def test_bare_text_naming_a_registered_town(self):
        town = self.towns.town_of(None, 'Water Street, Fairview')
        self.assertEqual((town.level, town.place_id), ('town', 'l-0000000001'))

    def test_bare_text_naming_no_registered_town_is_no_town(self):
        for text in ('the lake', 'Grange Hall', 'Lockwood'):
            with self.subTest(text=text):
                self.assertEqual(self.towns.town_of(None, text).level, 'none')

    def test_bare_name_shared_by_two_registered_towns_is_no_town(self):
        self.assertEqual(self.towns.town_of(None, 'Springfield').level, 'none')

    def test_county_only(self):
        town = self.towns.town_of(None, 'Ellis County, Kansas')
        self.assertEqual((town.level, town.name, town.county), ('state', 'Kansas', 'Ellis County'))
        town = self.towns.town_of(None, 'City and County of Denver, Colorado')
        self.assertEqual(town.level, 'state')

    def test_state_only(self):
        for text in ('Kansas', 'Kansas, USA', 'State of Kansas', 'Kansas Territory'):
            with self.subTest(text=text):
                town = self.towns.town_of(None, text)
                self.assertEqual((town.level, town.name, town.key), ('state', 'Kansas', ('', 'kansas')))

    def test_country_only(self):
        town = self.towns.town_of(None, 'Ireland')
        self.assertEqual((town.level, town.name, town.key), ('country', 'Ireland', ('', 'ireland')))

    def test_town_abroad_is_keyed_by_country(self):
        a = self.towns.town_of(None, 'Paris, France')
        b = self.towns.town_of(None, 'Paris, Ile-de-France, France')
        self.assertEqual(a.key, b.key)
        self.assertEqual(b.state, 'Ile-de-France')

    def test_at_sea_is_a_phrase_with_no_town(self):
        for text in ('at sea', 'At sea'):
            with self.subTest(text=text):
                town = self.towns.town_of(None, text)
                self.assertEqual((town.level, town.name, town.key), ('none', text, None))

    def test_same_town_name_in_two_states_stays_apart(self):
        a = self.towns.town_of(None, 'Springfield, Illinois')
        b = self.towns.town_of(None, 'Springfield, Mo.')
        self.assertEqual((a.place_id, b.place_id), ('l-000000000a', 'l-000000000b'))
        self.assertNotEqual(a.key, b.key)
        c = self.towns.town_of(None, 'Lockwood, Kansas')
        d = self.towns.town_of(None, 'Lockwood, Ohio')
        self.assertNotEqual(c.key, d.key)

    def test_old_and_new_names_fold_when_the_registry_says_so(self):
        for text in ('Riverton City, Ohio', 'Old Riverton, Cole County, Ohio', 'Riverton, Ohio'):
            with self.subTest(text=text):
                town = self.towns.town_of(None, text)
                self.assertEqual((town.name, town.place_id), ('Riverton', 'l-000000000c'))
        # Without the registry's word, a spelling is not guessed at.
        self.assertEqual(self.towns.town_of(None, 'Rivertown, Ohio').key, ('rivertown', 'ohio'))

    def test_township_is_a_town_only_when_nothing_finer_is_named(self):
        town = self.towns.town_of(None, 'Franklin Township, Newton County, Missouri')
        self.assertEqual((town.level, town.name, town.key),
                         ('town', 'Franklin Township', ('franklin township', 'missouri')))
        town = self.towns.town_of(None, 'Lockwood, Franklin Township, Missouri')
        self.assertEqual(town.name, 'Lockwood')

    def test_a_town_named_like_a_site_is_kept_when_nothing_finer_follows(self):
        town = self.towns.town_of(None, 'Highland Park, Lake County, Illinois')
        self.assertEqual((town.level, town.name), ('town', 'Highland Park'))
        town = self.towns.town_of(None, 'Fort Wayne, Allen County, Indiana')
        self.assertEqual(town.name, 'Fort Wayne')
        town = self.towns.town_of(None, 'Riverside Park, Fairview, Kansas')
        self.assertEqual(town.name, 'Fairview')

    def test_text_naming_two_places_names_no_town(self):
        for text in ('Fairview, Kansas, to Easton, New York', 'Fairview; Easton',
                     'Fairview or Lockwood, Kansas'):
            with self.subTest(text=text):
                town = self.towns.town_of(None, text)
                self.assertEqual((town.level, town.key), ('none', None))

    def test_unreadable_text(self):
        for text in ('', '   ', ',,,', '???', None, 12, '[illegible]'):
            with self.subTest(text=text):
                town = self.towns.town_of(None, text)
                self.assertEqual(town.level, 'none')
                self.assertIsNone(town.key)
        self.assertEqual(self.towns.town_of(None, None), site_towns.NO_PLACE)
        self.assertEqual(self.towns.town_of(None, '???').name, '???')

    def test_empty_registry(self):
        towns = site_towns.TownReader({})
        self.assertEqual(towns.town_of('l-0000000001', 'Fairview, Kansas').name, 'Fairview')
        self.assertEqual(towns.town_of('l-0000000001').level, 'none')


class AuditFindings(unittest.TestCase):
    """Shapes that put a person in the wrong town in the first version."""

    def setUp(self):
        self.towns = site_towns.TownReader(REGISTRY, ALT_NAMES)

    def name(self, text, place_id=None, towns=None):
        return (towns or self.towns).town_of(place_id, text).name

    def test_a_weak_first_part_keeps_the_town_over_an_unmarked_county(self):
        for text, town in (('Fort Wayne, Allen, Indiana, USA', 'Fort Wayne'),
                           ('Oak Park, Cook, Illinois, USA', 'Oak Park'),
                           ('Long Beach, Los Angeles, California, USA', 'Long Beach'),
                           ('Huntington Beach, Orange, California', 'Huntington Beach'),
                           ('The Dalles, Wasco, Oregon, USA', 'The Dalles'),
                           ('Camp Dodge, Polk, Iowa', 'Camp Dodge'),
                           ('Lincoln Park, Chicago, Cook, Illinois', 'Chicago'),
                           ('Lincoln Park, Chicago, Cook County, Illinois', 'Chicago')):
            with self.subTest(text=text):
                self.assertEqual(self.name(text), town)
        # Through a registered state, the words win with the same rule.
        self.assertEqual(self.name('Oak Park, Cook, Kansas', 'l-0000000008'), 'Oak Park')

    def test_a_rural_route_is_never_the_town(self):
        for text in ('Route 2, Lockwood, Kansas', 'Rural Route 2, Lockwood, Kansas',
                     'R.R. 1, Lockwood, Kansas', 'RR 1, Lockwood, Kansas',
                     'R.F.D. No. 3, Lockwood, Kansas'):
            with self.subTest(text=text):
                self.assertEqual(self.name(text), 'Lockwood')

    def test_a_registered_building_never_becomes_a_town_of_its_own_name(self):
        for kind in ('church', 'neighborhood', 'military'):
            with self.subTest(kind=kind):
                towns = site_towns.TownReader(dict([_place(
                    'l-00000000e1', 'Zion Lutheran', 'Zion Lutheran, Breton County, Kansas, USA',
                    kind=kind)]))
                self.assertEqual(towns.town_of('l-00000000e1').level, 'state')
                town = towns.town_of('l-00000000e1', 'Zion Lutheran, Breton County, Kansas')
                self.assertEqual((town.level, town.name), ('state', 'Kansas'))
                # Words naming a town it stands in are still finer. After a
                # camp or a neighborhood a lone part is its county
                # (`SecondAuditFindings`), so that town is followed here.
                self.assertEqual(self.name('Zion Lutheran, Lockwood, Breton County, Kansas',
                                           'l-00000000e1', towns), 'Lockwood')
                if kind == 'church':
                    self.assertEqual(self.name('Zion Lutheran, Lockwood, Kansas', 'l-00000000e1',
                                               towns), 'Lockwood')

    def test_a_place_that_holds_others_is_a_town_only_when_its_name_could_be(self):
        towns = site_towns.TownReader(dict([
            *REGISTRY.items(),
            _place('l-00000000e2', 'Smith Farm', 'Smith Farm, Fairview, Breton County, Kansas, USA'),
            _place('l-00000000e3', 'Smith family cemetery', within='l-00000000e2'),
            _place('l-00000000e4', 'Cook County', 'Cook County, Illinois, USA'),
            _place('l-00000000e5', 'Old mill', within='l-00000000e4'),
            _place('l-00000000e6', 'Kansas', 'Kansas, USA'),
            _place('l-00000000e7', 'A homestead', within='l-00000000e6'),
            _place('l-00000000e8', 'Ireland', 'Ireland'),
            _place('l-00000000e9', 'A parish', within='l-00000000e8')]))
        town = towns.town_of('l-00000000e3')
        self.assertEqual((town.level, town.name, town.place_id), ('town', 'Fairview', 'l-0000000001'))
        self.assertEqual((towns.town_of('l-00000000e5').level, towns.town_of('l-00000000e5').name),
                         ('state', 'Illinois'))
        self.assertEqual(towns.town_of('l-00000000e7').level, 'state')
        self.assertEqual(towns.town_of('l-00000000e9').level, 'country')

    def test_hedged_words_name_the_town_they_hedge(self):
        for text in ('near Lockwood, Kansas', 'nr. Lockwood, Kansas', 'abt. Lockwood, Kansas',
                     'about Lockwood, Kansas', 'probably Lockwood, Kansas',
                     'prob. Lockwood, Kansas', 'possibly Lockwood, Kansas',
                     'outside Lockwood, Kansas', 'rural Lockwood, Kansas',
                     'Lockwood vicinity, Kansas'):
            with self.subTest(text=text):
                self.assertEqual(self.name(text), 'Lockwood')

    def test_one_town_written_two_ways_has_one_key(self):
        pairs = (('St. Louis, Missouri', 'Saint Louis, Missouri'),
                 ('Mt. Vernon, Ohio', 'Mount Vernon, Ohio'),
                 ('Ft. Scott, Kansas', 'Fort Scott, Kansas'),
                 ('Edinburgh, Scotland, United Kingdom', 'Edinburgh, Scotland'),
                 ('Edinburgh, Midlothian, Scotland, UK', 'Edinburgh, Scotland'))
        for a, b in pairs:
            with self.subTest(a=a):
                self.assertEqual(self.towns.town_of(None, a).key, self.towns.town_of(None, b).key)

    def test_a_registered_town_with_no_state_is_matched_by_town_and_state(self):
        towns = site_towns.TownReader(dict([_place('l-00000000d1', 'Quillan', kind='town')]))
        self.assertEqual(towns.town_of(None, 'Quillan, Kansas').place_id, 'l-00000000d1')

    def test_a_towns_own_name_beats_another_towns_alt_name(self):
        towns = site_towns.TownReader(dict([
            _place('l-00000000c1', 'Riverton', 'Riverton, Cole County, Ohio, USA', kind='town'),
            _place('l-00000000c2', 'Lockport', 'Lockport, Cole County, Ohio, USA', kind='town'),
            _place('l-00000000c3', 'Ashby', 'Ashby, Cole County, Ohio, USA', kind='town')]),
            {'l-00000000c1': ['Lockport', 'Oldtown'], 'l-00000000c3': ['Oldtown']})
        self.assertEqual(towns.town_of(None, 'Lockport, Ohio').place_id, 'l-00000000c2')
        # Two towns once called the same: the words name neither.
        self.assertIsNone(towns.town_of(None, 'Oldtown, Ohio').place_id)

    def test_common_state_province_and_country_abbreviations(self):
        for text, state in (('Lockwood, Ont.', 'Ontario'), ('Lockwood, N.S.', 'Nova Scotia'),
                            ('Lockwood, NS', 'Nova Scotia'), ('Lockwood, Que.', 'Quebec'),
                            ('Lockwood, PQ', 'Quebec'), ('Lockwood, P.Q.', 'Quebec'),
                            ('Lockwood, N.B.', 'New Brunswick'), ('Lockwood, Man.', 'Manitoba'),
                            ('Lockwood, Sask.', 'Saskatchewan'), ('Lockwood, Alta.', 'Alberta'),
                            ('Lockwood, B.C.', 'British Columbia'),
                            ('Lockwood, Upper Canada', 'Ontario'),
                            ('Lockwood, Canada West', 'Ontario'),
                            ('Lockwood, Lower Canada', 'Quebec'),
                            ('Lockwood, Canada East', 'Quebec'),
                            ('Lockwood, S. Dak.', 'South Dakota'),
                            ('Lockwood, N. Dak.', 'North Dakota'),
                            ('Lockwood, Dak.', 'Dakota Territory'),
                            ('Lockwood, Dakota Territory', 'Dakota Territory'),
                            ('Lockwood, Wash. Terr.', 'Washington'),
                            ('Lockwood, Kans. Terr.', 'Kansas'),
                            ('Lockwood, Washington Territory', 'Washington')):
            with self.subTest(text=text):
                town = self.towns.town_of(None, text)
                self.assertEqual((town.level, town.name, town.state), ('town', 'Lockwood', state))
        for text, country in (('Lockwood, Eng.', 'Eng.'), ('Lockwood, Deutschland', 'Deutschland'),
                              ('Lockwood, Italia', 'Italia'), ('Lockwood, Sverige', 'Sverige'),
                              ('Lockwood, Norge', 'Norge')):
            with self.subTest(text=text):
                town = self.towns.town_of(None, text)
                self.assertEqual((town.level, town.country), ('town', country))
        # Without its dot, "Pa" is not read as Pennsylvania.
        self.assertIsNone(self.towns.town_of(None, 'Lockwood, Pa').state)

    def test_small_words(self):
        self.assertEqual(self.name('residence, Lockwood, Kansas'), 'Lockwood')
        self.assertEqual(self.name('Main & Elm Sts., Lockwood, Kansas'), 'Lockwood')
        town = self.towns.town_of(None, 'County Hospital, Lockwood, Kansas')
        self.assertEqual((town.name, town.county), ('Lockwood', None))

    def test_a_fact_linked_to_a_county_is_in_no_town_of_its_name(self):
        """Also when the list of places gives the county no kind. A town that
        shares the county's name and says so stays a town."""
        towns = site_towns.TownReader(dict([
            _place('l-00000000b1', 'Breton County', 'Breton County, Kansas, USA')]))
        for words in ('Breton, Kansas', 'Breton, Kansas, USA', 'Breton Co., Kansas'):
            with self.subTest(words=words):
                town = towns.town_of('l-00000000b1', words)
                self.assertEqual((town.level, town.name), ('state', 'Kansas'))
        for words in ('Breton, Breton County, Kansas', 'Lockwood, Breton, Kansas'):
            with self.subTest(words=words):
                self.assertEqual(towns.town_of('l-00000000b1', words).name, words.split(',')[0])
        self.assertEqual(towns.town_of(None, 'Breton, Kansas').name, 'Breton')
        # A registered town of the county's name still wins.
        towns = site_towns.TownReader(dict([
            _place('l-00000000b1', 'Breton County', 'Breton County, Kansas, USA'),
            _place('l-00000000b2', 'Breton', 'Breton, Breton County, Kansas, USA', kind='town',
                   within='l-00000000b1')]))
        for words in ('Breton, Kansas', 'Breton'):
            with self.subTest(words=words):
                self.assertEqual(towns.town_of('l-00000000b1', words).place_id, 'l-00000000b2')

    def test_a_county_is_known_however_its_name_is_written(self):
        for name, words, where in (
                ('County Cork', 'Cork, Ireland', 'Ireland'),
                ('Co. Cork', 'Cork, Ireland', 'Ireland'),
                ('Breton (County)', 'Breton, Kansas', 'Kansas'),
                ('County of Breton', 'Breton, Kansas', 'Kansas'),
                ('City and County of Breton', 'Breton, Kansas', 'Kansas'),
                ('Breton County, Kansas', 'Breton, Kansas', 'Kansas'),
                ('Hartley Lumber Co.', 'Hartley Lumber Co., Lockwood, Kansas', 'Lockwood')):
            with self.subTest(name=name):
                towns = site_towns.TownReader(dict([
                    _place('l-00000000b4', name, name if ',' in name else f'{name}, {words.split(", ")[-1]}')]))
                self.assertEqual(towns.town_of('l-00000000b4', words).name, where)

    def test_a_county_hospital_is_no_county(self):
        for kind in ('hospital', None):
            with self.subTest(kind=kind):
                towns = site_towns.TownReader(dict([
                    _place('l-00000000b3', 'County Hospital', 'County Hospital, Kansas, USA', kind=kind)]))
                self.assertEqual(
                    towns.town_of('l-00000000b3', 'County Hospital, Lockwood, Kansas').name, 'Lockwood')

    def test_a_registered_county_written_without_county_is_no_town(self):
        towns = site_towns.TownReader(dict([
            _place('l-00000000b1', 'Breton County', 'Breton County, Kansas, USA', kind='county')]))
        town = towns.town_of(None, 'Breton, Kansas')
        self.assertEqual((town.level, town.name, town.county), ('state', 'Kansas', 'Breton'))


class SecondAuditFindings(unittest.TestCase):
    """A county written without the word, a township, a route and a
    registered camp or park still gave a wrong town in the second version."""

    REGISTRY = dict([
        _place('l-00000000f1', 'Lancaster', 'Lancaster, Lancaster County, Pennsylvania, USA',
               kind='town'),
        _place('l-00000000f2', 'Marion', 'Marion, Oregon', kind='town'),
        _place('l-00000000f3', 'Washington', 'Washington, Washington County, Pennsylvania, USA',
               kind='town'),
        _place('l-00000000f4', 'Lancaster County', 'Lancaster County, Pennsylvania, USA',
               kind='county'),
        _place('l-00000000f8', 'Brooklyn', 'Brooklyn, Kings County, New York, USA', kind='town'),
    ])

    def setUp(self):
        self.towns = site_towns.TownReader(self.REGISTRY)

    def town(self, text, place_id=None, towns=None):
        town = (towns or self.towns).town_of(place_id, text)
        return town.level, town.name, town.place_id

    def test_a_county_named_like_a_registered_town_does_not_take_the_town_before_it(self):
        lancaster, marion, washington = 'l-00000000f1', 'l-00000000f2', 'l-00000000f3'
        for text, want in (
                ('Strasburg, Lancaster, Pennsylvania, USA', ('town', 'Strasburg', None)),
                ('Strasburg, Lancaster, Pa.', ('town', 'Strasburg', None)),
                ('Salem, Marion, Oregon', ('town', 'Salem', None)),
                ('Canonsburg, Washington, Pennsylvania', ('town', 'Canonsburg', None)),
                ('Canonsburg, Washington, Pennsylvania, USA', ('town', 'Canonsburg', None)),
                ('12 Main St, Strasburg, Lancaster, Pennsylvania', ('town', 'Strasburg', None)),
                ('Zion Church, Strasburg, Lancaster, Pennsylvania', ('town', 'Strasburg', None)),
                # The registered town itself, written first, is still that town.
                ('Lancaster, Pennsylvania', ('town', 'Lancaster', lancaster)),
                ('Lancaster, Lancaster, Pennsylvania', ('town', 'Lancaster', lancaster)),
                ('12 Queen St, Lancaster, Pennsylvania', ('town', 'Lancaster', lancaster)),
                ('Salem, Marion, Oregon', ('town', 'Salem', None)),
                ('Marion, Oregon', ('town', 'Marion', marion)),
                # A weak first part, or a later part followed by another, may.
                ('Lincoln Park, Lancaster, Pennsylvania', ('town', 'Lancaster', lancaster)),
                ('Second Ward, Washington, Washington, Pennsylvania',
                 ('town', 'Washington', washington)),
                ('Eastside, Washington, Washington County, Pennsylvania',
                 ('town', 'Washington', washington)),
                # A registered town in a county of another name cannot be
                # that county, so a lone later part naming it is the town.
                ('Williamsburg, Brooklyn, New York', ('town', 'Brooklyn', 'l-00000000f8')),
                ('Flatbush, Brooklyn, New York, USA', ('town', 'Brooklyn', 'l-00000000f8'))):
            with self.subTest(text=text):
                self.assertEqual(self.town(text), want)

    def test_a_township_followed_by_an_unmarked_county_is_the_town(self):
        for text, want in (('Franklin Township, Johnson, Indiana', 'Franklin Township'),
                           ('Franklin Twp., Johnson, Indiana, USA', 'Franklin Twp'),
                           ('Strasburg Township, Lancaster, Pennsylvania', 'Strasburg Township'),
                           ('Franklin Township, Johnson County, Indiana', 'Franklin Township'),
                           # A town before the township is still finer.
                           ('Edinburgh, Blue River Township, Johnson, Indiana', 'Edinburgh')):
            with self.subTest(text=text):
                level, name, lid = self.town(text)
                self.assertEqual((level, name, lid), ('town', want, None))
        town = self.towns.town_of(None, 'Franklin Township, Johnson, Indiana')
        self.assertEqual(town.county, 'Johnson')
        registered = site_towns.TownReader(dict([_place(
            'l-00000000f5', 'Franklin Township', 'Franklin Township, Johnson, Indiana, USA',
            kind='township')]))
        self.assertEqual(self.town(None, 'l-00000000f5', registered),
                         ('town', 'Franklin Township', 'l-00000000f5'))

    def test_every_way_of_writing_a_rural_route_is_no_town(self):
        for route in ('R.R. #2', 'RR #1', 'RR#1', 'RFD #3', 'R.F.D. #3', 'Route #2',
                      'Rural Route #1', 'rural route 1', 'Rt. 2', 'Rt 2', 'R.D. 3', 'RD 3',
                      'R. R. 4', 'Rural Route No. 2'):
            with self.subTest(route=route):
                self.assertEqual(self.town(route + ', Lockwood, Kansas'),
                                 ('town', 'Lockwood', None))

    def test_a_registered_camp_or_park_with_only_its_county_gives_the_state(self):
        for name, kind, text, state in (('Camp Dodge', 'military', 'Camp Dodge, Polk, Iowa', 'Iowa'),
                                        ('Fort Riley', 'military', 'Fort Riley, Geary, Kansas',
                                         'Kansas'),
                                        ('Oak Park', 'neighborhood', 'Oak Park, Cook, Illinois, USA',
                                         'Illinois'),
                                        ('Union Station', 'station', 'Union Station, Cook, Illinois',
                                         'Illinois'),
                                        ('Lincoln Park', 'park', 'Lincoln Park, Cook, Illinois',
                                         'Illinois')):
            with self.subTest(text=text):
                towns = site_towns.TownReader(dict([_place('l-00000000f6', name, text, kind=kind)]))
                self.assertEqual(self.town(None, 'l-00000000f6', towns), ('state', state, None))
                self.assertEqual(self.town(text, 'l-00000000f6', towns), ('state', state, None))
                # A town between it and the county is still its town.
                parts = text.split(', ')
                finer = ', '.join([parts[0], 'Lockwood', *parts[1:]])
                self.assertEqual(self.town(finer, 'l-00000000f6', towns), ('town', 'Lockwood', None))
        # A cemetery is left as it was: the part after it is its town.
        towns = site_towns.TownReader(dict([_place(
            'l-00000000f7', 'Greenwood Cemetery', 'Greenwood Cemetery, Brooklyn, New York',
            kind='cemetery')]))
        self.assertEqual(self.town(None, 'l-00000000f7', towns), ('town', 'Brooklyn', None))
        self.assertEqual(self.town('Greenwood Cemetery, Brooklyn, New York', 'l-00000000f7', towns),
                         ('town', 'Brooklyn', None))

    def test_site_city_state_reads_as_the_site_until_the_city_is_registered(self):
        for text in ('Central Park, New York, New York', 'Ellis Island, New York, New York'):
            with self.subTest(text=text):
                self.assertEqual(self.town(text)[1], text.split(',')[0])
                city = site_towns.TownReader(dict([_place(
                    'l-00000000f9', 'New York', 'New York, New York County, New York, USA',
                    kind='town')]))
                self.assertEqual(self.town(text, towns=city), ('town', 'New York', 'l-00000000f9'))

    def test_rural_as_a_name_is_kept(self):
        for text, want in (('Rural Retreat, Virginia', 'Rural Retreat'),
                           ('Rural Valley, Armstrong, Pennsylvania', 'Rural Valley'),
                           ('rural Lockwood, Kansas', 'Lockwood')):
            with self.subTest(text=text):
                self.assertEqual(self.town(text)[:2], ('town', want))


class ReviewFindings(unittest.TestCase):
    """Shapes the PR review found that still gave a wrong place."""

    def test_a_township_and_a_town_of_one_name_stay_two_places(self):
        towns = site_towns.TownReader(dict([
            _place('l-0000000a01', 'Quillan Township', 'Quillan Township, Breton County, Kansas, USA',
                   kind='township'),
            _place('l-0000000a02', 'Quillan', 'Quillan, Breton County, Kansas, USA', kind='town')]))
        town = towns.town_of(None, 'Quillan, Kansas')
        township = towns.town_of(None, 'Quillan Twp., Kansas')
        self.assertEqual((town.name, town.place_id), ('Quillan', 'l-0000000a02'))
        self.assertEqual(township.place_id, 'l-0000000a01')
        self.assertNotEqual(town.key, township.key)
        # One township written two ways is still one place.
        self.assertEqual(township.key, towns.town_of(None, 'Quillan Township, Kansas').key)
        self.assertEqual(towns.town_of('l-0000000a01').key, township.key)

    def test_a_claim_linked_to_its_country_or_state_takes_the_town_its_words_name(self):
        towns = site_towns.TownReader(dict([
            *REGISTRY.items(),
            _place('l-0000000a03', 'USA', 'USA', kind='country'),
            _place('l-0000000a04', 'United Kingdom', 'United Kingdom', kind='country')]))
        for lid, text, want in (
                ('l-0000000a03', 'Fairview, Kansas, USA', ('town', 'Fairview', 'l-0000000001')),
                ('l-0000000a03', 'Lockwood, Kansas', ('town', 'Lockwood', None)),
                ('l-0000000a04', 'Ashford, England', ('town', 'Ashford', None)),
                ('l-0000000008', 'Lockwood, Kansas, USA', ('town', 'Lockwood', None)),
                # Words naming a town in another country or state do not.
                ('l-0000000a03', 'Ashford, England', ('country', 'USA', None)),
                ('l-0000000008', 'Lockwood, Ohio', ('state', 'Kansas', None))):
            with self.subTest(lid=lid, text=text):
                town = towns.town_of(lid, text)
                self.assertEqual((town.level, town.name, town.place_id), want)

    def test_two_places_abroad_name_no_town(self):
        for text in ('Paris, France / London, England', 'Paris, France to London, England',
                     'Paris, France and London, England', 'Paris, France or London, England'):
            with self.subTest(text=text):
                town = site_towns.TownReader({}).town_of(None, text)
                self.assertEqual((town.level, town.name, town.key), ('none', text, None))

    def test_a_ward_registered_as_a_district_is_no_town(self):
        towns = site_towns.TownReader(dict([_place(
            'l-0000000a05', 'Fourth Ward', 'Fourth Ward, Breton County, Kansas, USA',
            kind='district')]))
        town = towns.town_of('l-0000000a05')
        self.assertEqual((town.level, town.name, town.place_id), ('state', 'Kansas', None))
        self.assertEqual(towns.town_of(None, 'Fourth Ward, Breton County, Kansas, USA').level,
                         'state')
        # A district with a plain name is still the town when nothing finer is named.
        towns = site_towns.TownReader(dict([_place(
            'l-0000000a06', 'Dry Fork', 'Dry Fork, Breton County, Kansas, USA', kind='district')]))
        self.assertEqual(towns.town_of('l-0000000a06').place_id, 'l-0000000a06')


class SecondReviewFindings(unittest.TestCase):
    """The second PR review: a registered town named like a building, and a
    region abroad compared by its country."""

    def test_a_registered_town_named_like_a_building_is_found_in_words(self):
        towns = site_towns.TownReader(dict([
            *REGISTRY.items(),
            _place('l-0000000b01', 'Pellham Church', 'Pellham Church, Kansas, USA', kind='town'),
            _place('l-0000000b02', 'Rural Hall', 'Rural Hall, Forsyth County, North Carolina, USA',
                   kind='town'),
            _place('l-0000000b03', 'Stowbridge Mill', 'Stowbridge Mill, Breton County, Kansas, USA',
                   kind='town'),
            _place('l-0000000b04', 'Zion Chapel', 'Zion Chapel, Breton County, Kansas, USA',
                   kind='church')]))
        for text, want in (
                ('Pellham Church, Kansas, USA', ('town', 'Pellham Church', 'l-0000000b01')),
                ('Pellham Church, Kansas', ('town', 'Pellham Church', 'l-0000000b01')),
                ('214 Elm St, Pellham Church, Kansas', ('town', 'Pellham Church', 'l-0000000b01')),
                ('Rural Hall, Forsyth, North Carolina', ('town', 'Rural Hall', 'l-0000000b02')),
                ('Oak Hill Cemetery, Stowbridge Mill, Breton County, Kansas',
                 ('town', 'Stowbridge Mill', 'l-0000000b03')),
                # Not reopened: a building that is no registered town, a
                # registered church, and a town in another state.
                ('Grange Hall, Lockwood, Kansas', ('town', 'Lockwood', None)),
                ('Zion Chapel, Breton County, Kansas', ('state', 'Kansas', None)),
                ('Pellham Church, Ohio', ('state', 'Ohio', None))):
            with self.subTest(text=text):
                town = towns.town_of(None, text)
                self.assertEqual((town.level, town.name, town.place_id), want)
        # Through its registered place the church is still no town.
        self.assertEqual(towns.town_of('l-0000000b04', 'Zion Chapel, Breton County, Kansas').level,
                         'state')

    def test_a_claim_filed_under_a_region_abroad_takes_only_a_town_in_that_region(self):
        towns = site_towns.TownReader(dict([
            _place('l-0000000b05', 'Northmark', 'Northmark, Germany', kind='state')]))
        for text, want in (('Quillan, Northmark, Germany', ('town', 'Quillan')),
                           # No region written: the words do not contradict it.
                           ('Quillan, Germany', ('town', 'Quillan')),
                           ('Ashford, Southmark, Germany', ('state', 'Northmark')),
                           ('Ashford, England', ('state', 'Northmark'))):
            with self.subTest(text=text):
                town = towns.town_of('l-0000000b05', text)
                self.assertEqual((town.level, town.name), want)

    def test_two_regions_of_one_country_keep_their_own_towns(self):
        # Abroad a town's key is (town, country), so a registered town is
        # matched only when the region the words give is its own.
        towns = site_towns.TownReader(dict([
            _place('l-0000000b06', 'Quillan', 'Quillan, Northmark, Germany', kind='town'),
            _place('l-0000000b07', 'Ashford', 'Ashford, Kent, England', kind='town')]))
        for text, lid in (('Quillan, Northmark, Germany', 'l-0000000b06'),
                          ('Quillan, Germany', 'l-0000000b06'),
                          ('Quillan, Southmark, Germany', None),
                          ('Ashford, Kent, England', 'l-0000000b07'),
                          ('Ashford, England', 'l-0000000b07'),
                          ('Ashford, Kent, England, UK', 'l-0000000b07'),
                          ('Ashford, England, United Kingdom', 'l-0000000b07')):
            with self.subTest(text=text):
                town = towns.town_of(None, text)
                self.assertEqual((town.level, town.name, town.place_id),
                                 ('town', text.split(',')[0], lid))


class ThirdReviewFindings(unittest.TestCase):
    """The third PR review: a province under the wrong country, a site
    abroad before its town, and a registered "At sea"."""

    def test_a_state_or_province_is_inside_its_own_country_only(self):
        towns = site_towns.TownReader(dict([
            _place('l-0000000c01', 'USA', 'USA', kind='country'),
            _place('l-0000000c02', 'Canada', 'Canada', kind='country')]))
        for lid, text, want in (('l-0000000c01', 'Lockwood, Kansas', ('town', 'Lockwood')),
                                ('l-0000000c01', 'Lockwood, Ontario', ('country', 'USA')),
                                ('l-0000000c01', 'Lockwood, Upper Canada', ('country', 'USA')),
                                ('l-0000000c02', 'Lockwood, Ontario', ('town', 'Lockwood')),
                                ('l-0000000c02', 'Lockwood, N.S.', ('town', 'Lockwood')),
                                ('l-0000000c02', 'Lockwood, Kansas', ('country', 'Canada')),
                                ('l-0000000c02', 'Lockwood, Dakota Territory',
                                 ('country', 'Canada'))):
            with self.subTest(lid=lid, text=text):
                town = towns.town_of(lid, text)
                self.assertEqual((town.level, town.name), want)

    def test_a_site_abroad_before_its_town_keeps_the_town(self):
        registered = site_towns.TownReader(dict([
            _place('l-0000000c03', 'Quillan', 'Quillan, France', kind='town')]))
        for towns, lid in ((site_towns.TownReader({}), None), (registered, 'l-0000000c03')):
            for text in ('Oak Hill Cemetery, Quillan, France', '12 Main Street, Quillan, France',
                         'Fourth Ward, Quillan, France', 'Quillan, France'):
                with self.subTest(text=text, registered=bool(lid)):
                    town = towns.town_of(None, text)
                    self.assertEqual((town.level, town.name, town.place_id, town.key),
                                     ('town', 'Quillan', lid, ('quillan', 'france')))
        # A town, its region and its country still read the region as region.
        town = site_towns.TownReader({}).town_of(None, 'Quillan, Northmark, France')
        self.assertEqual((town.level, town.name, town.state), ('town', 'Quillan', 'Northmark'))
        town = site_towns.TownReader({}).town_of(
            None, 'Oak Hill Cemetery, Quillan, Northmark, France')
        self.assertEqual((town.name, town.state), ('Quillan', 'Northmark'))

    def test_a_registered_at_sea_is_no_town(self):
        towns = site_towns.TownReader(dict([
            _place('l-0000000c04', 'At sea'),
            _place('l-0000000c05', 'Lost at sea', 'Lost at sea'),
            _place('l-0000000c06', 'Unknown'),
            _place('l-0000000c07', 'A ship', within='l-0000000c04'),
            _place('l-0000000c08', 'A grave', within='l-0000000c06')]))
        for lid, words in (('l-0000000c04', 'At sea'), ('l-0000000c05', 'Lost at sea'),
                           ('l-0000000c07', 'At sea')):
            with self.subTest(lid=lid):
                town = towns.town_of(lid)
                self.assertEqual((town.level, town.name, town.place_id), ('none', words, None))
        self.assertEqual(towns.town_of('l-0000000c08').level, 'none')
        self.assertEqual(towns.town_of(None, 'At sea').level, 'none')


class FourthReviewFindings(unittest.TestCase):

    def test_a_park_abroad_before_its_registered_town_is_in_that_town(self):
        # Abroad, the part before the country is a region only when it is
        # not a registered town: "Riverside Park, Stowbridge, England" is in
        # the registered Stowbridge, as it is with its county written.
        towns = site_towns.TownReader(dict([
            _place('l-0000000d01', 'Stowbridge', 'Stowbridge, Westshire, England', kind='town')]))
        for text in ('Riverside Park, Stowbridge, England',
                     'Riverside Park, Stowbridge, Westshire, England',
                     'Stowbridge, England'):
            with self.subTest(text=text):
                town = towns.town_of(None, text)
                self.assertEqual((town.level, town.name, town.place_id),
                                 ('town', 'Stowbridge', 'l-0000000d01'))
        # A town before a region that is no registered town is unchanged.
        town = towns.town_of(None, 'Quillan, Northmark, England')
        self.assertEqual((town.name, town.state, town.place_id), ('Quillan', 'Northmark', None))


class FifthReviewFindings(unittest.TestCase):

    def test_a_registered_township_never_beats_the_town_before_it(self):
        towns = site_towns.TownReader(dict([
            _place('l-0000000e01', 'Pellham Township', 'Pellham Township, Breton County, Kansas, USA',
                   kind='township'),
            _place('l-0000000e02', 'Dry Fork', 'Dry Fork, Breton County, Kansas, USA',
                   kind='district')]))
        for text in ('Lockwood, Pellham Township, Breton County, Kansas, USA',
                     'Lockwood, Pellham Twp., Breton County, Kansas',
                     'Lockwood, Dry Fork, Breton County, Kansas, USA'):
            with self.subTest(text=text):
                town = towns.town_of(None, text)
                self.assertEqual((town.level, town.name, town.place_id), ('town', 'Lockwood', None))
        # With nothing finer, the registered township is the town.
        town = towns.town_of(None, 'Pellham Township, Breton County, Kansas')
        self.assertEqual(town.place_id, 'l-0000000e01')
        town = towns.town_of(None, 'Riverside Park, Pellham Township, Breton County, Kansas')
        self.assertEqual(town.place_id, 'l-0000000e01')

    def test_any_country_ends_a_place(self):
        towns = site_towns.TownReader({})
        for text, country in (('Quillan, India', 'India'), ('Quillan, Japan', 'Japan'),
                              ('Quillan, Brazil', 'Brazil'), ('Quillan, South Africa', 'South Africa'),
                              ('Quillan, Czech Republic', 'Czech Republic'),
                              ('Quillan, Austria-Hungary', 'Austria-Hungary'),
                              ('Quillan, Russian Empire', 'Russian Empire'),
                              ('Quillan, Ottoman Empire', 'Ottoman Empire'),
                              ('Quillan, Northmark, Prussia', 'Prussia'),
                              ('Quillan, Bohemia', 'Bohemia'), ('Quillan, USSR', 'USSR')):
            with self.subTest(text=text):
                town = towns.town_of(None, text)
                self.assertEqual((town.level, town.name, town.country), ('town', 'Quillan', country))
        # Georgia at the end is the U.S. state, as people in the U.S. write it.
        self.assertEqual(towns.town_of(None, 'Quillan, Georgia').state, 'Georgia')

    def test_a_registered_country_ends_a_place_and_takes_its_town(self):
        towns = site_towns.TownReader(dict([
            _place('l-0000000e03', 'Westmarch', 'Westmarch', kind='country'),
            _place('l-0000000e04', 'India', 'India', kind='country')]),
            {'l-0000000e03': ['Kingdom of Westmarch']})
        for text in ('Quillan, Westmarch', 'Quillan, Kingdom of Westmarch'):
            with self.subTest(text=text):
                town = towns.town_of(None, text)
                self.assertEqual((town.level, town.name, town.country),
                                 ('town', 'Quillan', text.split(', ')[1]))
                linked = towns.town_of('l-0000000e03', text)
                self.assertEqual((linked.level, linked.name), ('town', 'Quillan'))
        linked = towns.town_of('l-0000000e04', 'Quillan, India')
        self.assertEqual((linked.level, linked.name), ('town', 'Quillan'))
        self.assertEqual(towns.town_of('l-0000000e04', 'Quillan, Westmarch').level, 'country')


class PlaceBoxReviewFindings(unittest.TestCase):

    def test_a_church_holding_its_cemetery_inside_a_town_is_not_the_town(self):
        # None of these has a kind: the church holds its cemetery, the town
        # holds the church, the county holds the town. The town is Ashford,
        # never the church.
        towns = site_towns.TownReader(dict([
            _place('l-0000000f01', 'Wayne County', 'Wayne County, Ohio, USA', kind='county'),
            _place('l-0000000f02', 'Ashford', 'Ashford, Wayne County, Ohio, USA',
                   within='l-0000000f01'),
            _place('l-0000000f03', 'St. Mark', within='l-0000000f02'),
            _place('l-0000000f04', 'St. Mark churchyard', within='l-0000000f03',
                   kind='cemetery')]))
        for lid in ('l-0000000f04', 'l-0000000f03', 'l-0000000f02'):
            with self.subTest(lid=lid):
                town = towns.town_of(lid)
                self.assertEqual((town.level, town.name, town.place_id),
                                 ('town', 'Ashford', 'l-0000000f02'))
        # And the church's name is no registered town's.
        self.assertIsNone(towns.town_of(None, 'St. Mark, Ohio').place_id)

    def test_a_lone_name_the_registry_knows_reads_as_the_registry_says(self):
        towns = site_towns.TownReader(dict([
            *REGISTRY.items(),
            _place('l-0000000f05', 'Breton County', 'Breton County, Kansas, USA', kind='county'),
            _place('l-0000000f06', 'Greenacre', within='l-0000000001', kind='farm')]))
        breton = towns.bare_town('Breton')
        self.assertNotEqual(breton and breton.level, 'town')
        farm = towns.bare_town('Greenacre')
        self.assertEqual((farm.level, farm.name, farm.place_id), ('town', 'Fairview', 'l-0000000001'))
        # A name the registry does not hold is still read as a town.
        self.assertEqual(towns.bare_town('Madison').name, 'Madison')


class CountyWrittenInBrackets(unittest.TestCase):
    """A county is never read as the town of that name, however it is
    written (#836): "Soldiers' Home, Riverton [County], California" names a
    home in Riverton County, not the city of Riverton, so it gives no town
    and the man's stay at the home is not split by a move to Riverton."""

    def setUp(self):
        self.towns = site_towns.TownReader(REGISTRY, ALT_NAMES)

    def test_a_bracketed_county_word_makes_the_part_a_county(self):
        for text in ("Soldiers' Home, Riverton [County], California",
                     'Riverton [County], California',
                     'Riverton (Co.), California'):
            with self.subTest(text=text):
                town = self.towns.town_of(None, text)
                self.assertNotEqual(town.level, 'town')
                self.assertEqual(town.county.split()[0], 'Riverton')

    def test_an_institution_with_only_a_county_and_state_gives_no_town(self):
        for text in ("Soldiers' Home, Riverton County, California",
                     'County Hospital, Breton County, Kansas',
                     'State Prison, Riverton Co., Ohio'):
            with self.subTest(text=text):
                town = self.towns.town_of(None, text)
                self.assertEqual(town.level, 'state')

    def test_a_lone_county_is_never_the_registered_town_of_that_name(self):
        # Riverton, Ohio is a registered town: "Riverton County" is not it.
        for text in ('Riverton County', 'Riverton [County]'):
            with self.subTest(text=text):
                town = self.towns.bare_town(text)
                self.assertNotEqual(town and town.level, 'town')

    def test_a_bracketed_parish_is_an_aside_not_a_county(self):
        # A parish in England or Ireland is the village: "(parish)" only
        # says what kind of place it is.
        for text, name in (('Easton (parish), Somerset, England', 'Easton'),
                           ('Easton [Parish], Somerset, England', 'Easton'),
                           ('Kilmore (Parish), County Cavan, Ireland', 'Kilmore')):
            with self.subTest(text=text):
                town = self.towns.town_of(None, text)
                self.assertEqual((town.level, town.name), ('town', name))

    def test_other_bracketed_asides_are_still_dropped(self):
        town = self.towns.town_of(None, 'Lockwood [Lockwoode], Ellis County, Kansas')
        self.assertEqual((town.level, town.name), ('town', 'Lockwood'))


class BothSitesShareTheReader(unittest.TestCase):

    def test_the_reader_made_on_first_use_is_not_watched(self):
        import site_both
        import site_slots

        class Builder:
            pass
        builder, twin = Builder(), Builder()
        builder.slots = site_slots.SlotTable(site_slots.SHARED, (site_slots.LINKED,))
        builder._town_reader = twin._town_reader = None
        found = site_both.watch_builder(builder, twin)
        self.assertNotIn('_town_reader', found.differing)
        self.assertNotIsInstance(type(builder).__dict__.get('_town_reader'),
                                 (site_both.GuardAttr, site_both.CountedAttr))


class BusyPersonTowns(unittest.TestCase):
    """End to end: the busy-person archive's addresses, ward, hotel and
    cemetery inside Millbrook, and its written "Second Ward, Millbrook",
    all roll up to Millbrook, through the site builder's once-a-build
    reader."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.root = Path(cls._tmp.name) / 'archive'
        cls.ids = busy_person.make_busy_archive(cls.root)
        busy_person.build_busy_index(cls.root)
        cls.conn = sqlite3.connect(str(cls.root / '.cache' / 'index.sqlite'))
        cls.conn.row_factory = sqlite3.Row
        cls.builder = site._SiteBuilder(cls.conn, cls.root, load_fha_yaml(cls.root),
                                        Path(cls._tmp.name) / 'site', linked=False,
                                        picture_pool=False)
        cls.builder._load_meta()

    @classmethod
    def tearDownClass(cls):
        cls.builder.close()
        cls.conn.close()

    def test_everything_inside_millbrook_rolls_up_to_it(self):
        places = self.ids['places']
        for name in ('Millbrook', '214 Elm Street', 'Fourth Ward', 'Grand Hotel', 'Riverside Cemetery'):
            with self.subTest(place=name):
                town = self.builder._town_of(places[name], None)
                self.assertEqual((town.level, town.name, town.place_id),
                                 ('town', 'Millbrook', places['Millbrook']))
                self.assertEqual(town.key, ('millbrook', 'kansas'))

    def test_every_placed_claim_of_the_man_in_millbrook_reads_as_millbrook(self):
        places = self.ids['places']
        inside = {places[n] for n in ('Millbrook', '214 Elm Street', 'Fourth Ward', 'Grand Hotel',
                                      'Riverside Cemetery')}
        rows = self.conn.execute(
            'SELECT c.place_id, c.place_text FROM claims c JOIN claim_persons cp ON cp.claim_id = c.id '
            "WHERE cp.person_id = ? AND (c.place_id IN ({}) OR c.place_text LIKE '%Millbrook%')"
            .format(','.join('?' * len(inside))), (self.ids['man'], *sorted(inside))).fetchall()
        texts = {r['place_text'] for r in rows if r['place_text'] and not r['place_id']}
        self.assertEqual(texts, {'Second Ward, Millbrook', 'Water Street, Millbrook'})
        for r in rows:
            with self.subTest(place=r['place_id'], text=r['place_text']):
                self.assertEqual(self.builder._town_of(r['place_id'], r['place_text']).place_id,
                                 places['Millbrook'])

    def test_other_towns_county_and_state(self):
        places = self.ids['places']
        for name in ('Stowbridge', 'Pellham', 'Quillan', 'Ashford'):
            with self.subTest(place=name):
                town = self.builder._town_of(places[name], None)
                self.assertEqual((town.level, town.name, town.place_id), ('town', name, places[name]))
        county = self.builder._town_of(places['Breton County'], None)
        self.assertEqual((county.level, county.name, county.county), ('state', 'Kansas', 'Breton County'))
        ohio = self.builder._town_of(places['Ohio'], None)
        self.assertEqual((ohio.level, ohio.name), ('state', 'Ohio'))
        self.assertEqual(self.builder._town_of(places['Ashford'], None).state, 'Ohio')

    def _builder(self, linked):
        builder = site._SiteBuilder(self.conn, self.root, load_fha_yaml(self.root),
                                    Path(self._tmp.name) / ('preview' if linked else 'shared'),
                                    linked=linked, picture_pool=False)
        self.addCleanup(builder.close)
        builder._load_meta()
        return builder

    def test_words_never_lead_a_shared_build_to_a_town_it_holds_back(self):
        millbrook = self.ids['places']['Millbrook']
        shared, preview = self._builder(False), self._builder(True)
        for builder in (shared, preview):
            builder.place_restrictions = {millbrook: 'held back for the test'}
        text = 'Water Street, Millbrook, Kansas'
        town = shared._town_of(None, text)
        self.assertIsNone(town.place_id)
        self.assertEqual(town.name, 'Millbrook')     # the words as written, nothing more
        self.assertEqual(preview._town_of(None, text).place_id, millbrook)
        # With no words, the shared build names only the state.
        town = shared._town_of(self.ids['places']['Fourth Ward'], None)
        self.assertEqual((town.level, town.name, town.place_id), ('state', 'Kansas', None))
        self.assertEqual(preview._town_of(self.ids['places']['Fourth Ward'], None).place_id,
                         millbrook)

    def test_a_town_held_back_only_for_want_of_records_keeps_its_box_by_its_words(self):
        # A town restricted only because nothing published is tied to it
        # (derived) is still printed in a claim's words on the shared site,
        # so its box stays, by those words and with no l-id. A town the
        # owner held back gives way to the public place above it.
        places = self.ids['places']
        millbrook, county = places['Millbrook'], places['Breton County']
        text = 'Water Street, Millbrook, Kansas'
        for reason, want in ((site.PLACE_DERIVED, ('town', 'Millbrook', None)),
                             ('restricted', ('state', 'Kansas', None))):
            with self.subTest(reason=reason):
                shared = self._builder(False)
                meta = dict(shared.place_meta)
                meta[millbrook] = {**dict(meta[millbrook]), 'within': county}
                shared.place_meta = meta
                shared.place_restrictions = {millbrook: site.PlaceRestriction(reason, millbrook)}
                town = shared._town_of(None, text)
                self.assertEqual((town.level, town.name, town.place_id), want)

    def test_the_reader_is_made_once_a_build(self):
        self.builder._town_of(self.ids['places']['Millbrook'], None)
        reader = self.builder._town_reader
        self.builder._town_of(self.ids['places']['Stowbridge'], None)
        self.assertIs(self.builder._town_reader, reader)


if __name__ == '__main__':
    unittest.main()
