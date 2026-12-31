"""
test_place_trails.py: a place says which country it is in, and each county is
written one way (TOOLING §10: PL007, PL008, `fha places geocode` from
coordinates, and the spelling check of `fha confirm place`).

Run: py -3.14 -m pytest tests/test_place_trails.py -q   (from the repo root)
"""

import contextlib
import functools
import io
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import confirm
import places
import test_places as base
from _lib import index_manifest_path, record_path_manifest, write_path_manifest
from index import build_index

LAKE = (400, 'City and County of Lakeside', 'City and County of Lakeside', 'Lakeside County',
        38.7, -99.3, 'A', 'ADM2', 'KS', '165', '', 3000)
# A state line: Westbank is in Kansas, Riverton in Missouri.
BORDER_ADMIN1 = 'US.MO\tMissouri\tMissouri\t6\n'
BORDER_ADMIN2 = 'US.KS.021\tCedar County\tCedar County\t7\nUS.MO.009\tBarry County\tBarry County\t8\n'
BORDER = [
    (410, 'Westbank', 'Westbank', '', 37.05, -94.70, 'P', 'PPL', 'KS', '021', '', 900),
    (411, 'Riverton', 'Riverton', '', 37.05, -94.55, 'P', 'PPL', 'MO', '009', '', 900)]
# Two countries whose names are two words, each with a state written two ways.
FAR_INFO = 'CZ\tCZE\t203\tEZ\tCzechia\tPrague\nNZ\tNZL\t554\tNZ\tNew Zealand\tWellington\n'
FAR_ADMIN1 = 'CZ.78\tSouth Moravian\tSouth Moravian\t500\nNZ.F7\tOtago\tOtago\t600\n'\
    'NZ.F1\tNelson\tNelson\t602\n'
FAR = {
    'CZ': [(501, 'Czechia', 'Czechia', 'Czech Republic', 49.7, 15.5, 'A', 'PCLI', '00', '', '', 9),
           (500, 'South Moravian', 'South Moravian', 'Jihomoravský kraj,South Moravia',
            49.0, 16.6, 'A', 'ADM1', '78', '', '', 9),
           (502, 'Millbrook', 'Millbrook', '', 49.1, 16.6, 'P', 'PPL', '78', '', '', 9)],
    'NZ': [(601, 'New Zealand', 'New Zealand', '', -42.0, 174.0, 'A', 'PCLI', '00', '', '', 9),
           (602, 'Nelson', 'Nelson', 'Nelson Region', -41.3, 173.3, 'A', 'ADM1', 'F1', '', '', 9),
           (603, 'Nelson', 'Nelson', '', -41.3, 173.3, 'P', 'PPL', 'F1', '', '', 9),
           (600, 'Otago', 'Otago', 'Otago Region', -45.0, 170.0, 'A', 'ADM1', 'F7', '', '', 9)]}
LAKESIDE = (401, 'Lakeside', 'Lakeside', '', 38.7, -99.3, 'P', 'PPL', 'KS', '165', '', 3000)


class _Registry(unittest.TestCase):
    """A made-up registry, indexed, with the synthetic GeoNames data when asked."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / 'fha.yaml').write_text('roots: {}\n', encoding='utf-8')
        (self.root / 'places').mkdir()
        self.conn = base._make_index(self.root)
        self.addCleanup(self.conn.close)
        self.yaml_path = self.root / 'places' / 'places.yaml'

    def _write(self, entries: list[dict]) -> None:
        entries = [{'id': f'l-{n:010d}', 'name': str(e.get('hierarchy')).split(',')[0], **e}
                   for n, e in enumerate(entries)]
        self._write_text(yaml.safe_dump(entries, allow_unicode=True, sort_keys=False))

    def _write_text(self, text: str) -> None:
        self.yaml_path.write_text(text, encoding='utf-8', newline='\n')
        self.conn.execute('DELETE FROM places')
        self.conn.execute('DELETE FROM place_names')
        for e in yaml.safe_load(text):
            lat, lon = e.get('coords') or (None, None)
            base._add_place(self.conn, e['id'], e['name'], within=e.get('within'), lat=lat,
                            lon=lon, hierarchy=e.get('hierarchy'), kind=e.get('kind'))
            for alt in e.get('alt_names') or []:
                base._add_alt_name(self.conn, e['id'], alt)
            for h in e.get('history') or []:
                self.conn.execute(
                    'INSERT INTO place_history(place_id, period_edtf, hierarchy) VALUES (?,?,?)',
                    (e['id'], h['period'], h['hierarchy']))
        self.conn.commit()
        os.utime(self.root / '.cache' / 'index.sqlite')
        write_path_manifest(index_manifest_path(self.root), record_path_manifest(self.root))

    def _dumps(self, gdir: Path, us=(), pl=(), admin1='', admin2='', far=False) -> None:
        """The files GeoNames offers for download, with these rows added."""
        with mock.patch.multiple(
                base, _US_FEATURES=[*base._US_FEATURES, LAKE, LAKESIDE, *us],
                _PL_FEATURES=[*base._PL_FEATURES, *pl],
                _COUNTRY_INFO=base._COUNTRY_INFO + (FAR_INFO if far else ''),
                _ADMIN1=base._ADMIN1 + admin1 + (FAR_ADMIN1 if far else ''),
                _ADMIN2=base._ADMIN2 + admin2):
            base._write_geonames(gdir)
        for cc, rows in FAR.items() if far else ():
            with zipfile.ZipFile(gdir / f'{cc}.zip', 'w') as zf:
                zf.writestr(f'{cc}.txt', base._dump_lines(rows, cc))

    def _geonames(self, **more) -> None:
        """The data and the cache `fha places geocode` leaves behind."""
        shutil.rmtree(self.root / '.cache' / 'geonames', ignore_errors=True)
        self._dumps(self.root / '.cache' / 'geonames', **more)
        gaz, _notes = places._prepare_gazetteer(
            self.root, [base._row('Fairview', 'Fairview, Kansas, USA'),
                        base._row('Tykwin', 'Tykwin, Poland')]
            + [base._row('Easton', f'Easton, {c}')
               for c in ('Czech Republic', 'New Zealand') if more.get('far')],
            offline=True, progress=lambda _l: None)
        gaz.conn.close()

    def _lint(self, code: str, **kw) -> list[str]:
        with contextlib.redirect_stderr(io.StringIO()):
            result = places.run_lint(self.root, **kw)
        self.assertEqual(result['status'], 'ok')
        self.assertFalse([f for f in result['findings'] if f.severity == 'E'])
        return [f.message for f in result['findings'] if f.code == code]

    def _geocode(self, answer=True, **kw):
        prompts = []

        def yes(prompt):
            prompts.append(prompt)
            return answer if isinstance(answer, bool) else answer[len(prompts) - 1]
        with contextlib.redirect_stderr(io.StringIO()):
            result = places.run_geocode(self.root, {}, offline=kw.pop('offline', True),
                                        confirm=yes, **kw)
        return result, prompts, '\n'.join(result['messages'])

    def _entry(self, n: int = 0) -> dict:
        return yaml.safe_load(self.yaml_path.read_text(encoding='utf-8'))[n]


class NoCountryTests(_Registry):
    """PL007."""

    def test_a_trail_that_stops_at_a_state_is_named_with_both_ways_out(self) -> None:
        self._write([{'hierarchy': 'Lakeside, Marsh County, Kansas'}])
        (message,) = self._lint('PL007')
        self.assertIn('Lakeside (l-0000000000)', message)
        self.assertIn('"Lakeside, Marsh County, Kansas" stops before a country', message)
        self.assertIn('fha places set l-0000000000 --coords', message)
        self.assertIn('fha places geocode --place l-0000000000 --country COUNTRY', message)

    def test_a_place_with_a_country_or_coordinates_is_not_named(self) -> None:
        self._write([{'hierarchy': h} for h in (
            'Fairview, Breton County, Kansas, USA', 'Fairview, Kansas, United States',
            'Leeds, Yorkshire, England', 'Tykwin, Polska', 'Poland')]
            + [{'name': 'Poland'}, {'name': 'Galicia'}, {'name': 'Georgia', 'kind': 'country'},
               {'name': 'Old Mill', 'coords': [39.5, -95.1]}])
        self.assertEqual(self._lint('PL007'), [])

    def test_a_place_inside_another_is_where_that_one_is(self) -> None:
        self._write([{'hierarchy': 'Fairview, Kansas, USA'}, {'hierarchy': 'Lakeside, Kansas'},
                     {'name': '214 N 5th St', 'within': 'l-0000000000'},
                     {'name': '88 Elm St', 'within': 'l-0000000001'}])
        (message,) = self._lint('PL007')
        self.assertTrue(message.startswith('Lakeside '))

    def test_a_country_only_the_saved_geonames_list_knows(self) -> None:
        self._write([{'hierarchy': 'Moundou, Ruritania'}, {'hierarchy': 'Atlanta, Georgia'}])
        self.assertEqual(len(self._lint('PL007')), 2)
        gdir = self.root / '.cache' / 'geonames'
        gdir.mkdir(parents=True)
        (gdir / 'countryInfo.txt').write_text(
            'RU\tRUR\t148\tCD\tRuritania\tStrelsau\nGE\tGEO\t268\tGG\tGeorgia\tTbilisi\n',
            encoding='utf-8')
        # Georgia at the end of a place is the state.
        (message,) = self._lint('PL007')
        self.assertTrue(message.startswith('Atlanta '))

    def test_a_country_said_in_the_name_or_in_another_way(self) -> None:
        self._write([{'name': n} for n in ('Paris, France', 'Topeka, Kansas, USA')]
                    + [{'hierarchy': f'Easton, {c}'} for c in (
                        'the United States', 'The Philippines', 'Republic of Ireland', 'Česko',
                        'Россия', 'Україна', 'Ελλάδα', 'Austro-Hungary', 'Chad', 'Gibraltar',
                        'Guam')])
        self.assertEqual(self._lint('PL007'), [])
        # A name that stops at a state, and a country nobody knows, still say so.
        self._write([{'name': 'Topeka, Kansas'}, {'hierarchy': 'Easton, 中国'}])
        self.assertEqual(len(self._lint('PL007')), 2)

    def test_more_names_a_country_goes_by(self) -> None:
        self._write([{'hierarchy': f'Easton, {c}'} for c in (
            'N. Ireland', 'Belgique', 'Bundesrepublik Deutschland', 'Kingdom of Hungary',
            'Kingdom of Bohemia', 'Irish Free State')])
        self.assertEqual(self._lint('PL007'), [])

    def test_a_saved_country_is_known_by_its_other_names(self) -> None:
        self._write([{'hierarchy': 'Tykwin, Lechistan'}])
        self.assertEqual(len(self._lint('PL007')), 1)
        self._geonames(pl=[(290, 'Poland', 'Poland', 'Lechistan', 52.0, 20.0, 'A', 'PCLH',
                            '00', '', '', 0)])
        self.assertEqual(self._lint('PL007'), [])

    def test_a_place_at_sea_is_in_no_country(self) -> None:
        self._write([{'name': 'At sea'}, {'hierarchy': 'Off the Azores, Atlantic Ocean'},
                     {'name': 'On board the Bremen'}, {'hierarchy': 'Southend on Sea'}])
        (message,) = self._lint('PL007')
        self.assertTrue(message.startswith('Southend on Sea '))
        self._geonames()
        _result, _prompts, out = self._geocode()
        self.assertIn('3 places at sea: no country and no coordinates to look up.', out)

    def test_a_long_list_is_cut_with_its_count(self) -> None:
        self._write([{'hierarchy': f'Farm {n}, Kansas'} for n in range(14)])
        messages = self._lint('PL007')
        self.assertEqual(len(messages), 11)
        self.assertIn('14 warnings', messages[-1])
        self.assertIn('fha places lint --all', messages[-1])
        self.assertEqual(len(self._lint('PL007', show_all=True)), 14)
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = places._standalone_main(['lint', '--root', str(self.root), '--all'])
        self.assertEqual((code, out.getvalue().count('PL007')), (1, 14))


class TwoSpellingsTests(_Registry):
    """PL008."""

    def test_a_country_and_a_county_written_two_ways(self) -> None:
        self._write([{'hierarchy': 'Fairview, Breton County, Kansas, USA'},
                     {'hierarchy': 'Millbrook, Breton County, Kansas, USA'},
                     {'hierarchy': 'Easton, Breton Co., Kansas, United States'}])
        country, county = self._lint('PL008')
        self.assertIn('"USA" (2 places), "United States" (1 place: l-0000000002)', country)
        self.assertIn('in Kansas, USA is written 2 ways', county)
        self.assertIn('"Breton County" (2 places), "Breton Co." (1 place: l-0000000002)', county)
        self.assertIn('normalize-places', county)
        self.assertNotIn('GeoNames', country + county)

    def test_names_only_geonames_knows_for_one_county(self) -> None:
        self._write([{'hierarchy': 'Lakeside, Lakeside County, Kansas, USA'},
                     {'hierarchy': 'Millbrook, City and County of Lakeside, Kansas, USA'}])
        self.assertEqual(self._lint('PL008'), [])
        self._geonames()
        (message,) = self._lint('PL008')
        self.assertIn('City and County of Lakeside', message)
        self.assertIn('GeoNames lists these names as one place', message)

    def test_names_of_different_places_are_never_joined(self) -> None:
        self._geonames()
        self._write([{'hierarchy': h} for h in (
            # The town and its county, one county name in two states, a town
            # and the county of its name as the level above.
            'Lakeside, Kansas, USA', 'Lakeside County, Kansas, USA',
            'Elm Hill Cemetery, Lakeside, Kansas, USA', 'Millbrook, Lakeside County, Kansas, USA',
            'Easton, Breton County, Kansas, USA', 'Easton, Breton Co., New York, USA')])
        self.assertEqual(self._lint('PL008'), [])

    def test_past_and_other_names_are_not_second_spellings(self) -> None:
        self._geonames()
        self._write([
            {'hierarchy': 'Fairview, Lakeside County, Kansas, USA',
             'history': [{'period': '1858/1861', 'hierarchy':
                          'Fairview, City and County of Lakeside, Kansas Territory, United States'}]},
            {'hierarchy': 'Lakeside County, Kansas, USA', 'alt_names': ['City and County of Lakeside']},
            {'hierarchy': 'Millbrook, Lakeside County, Kansas, USA'}])
        self.assertEqual(self._lint('PL008'), [])

    def test_different_units_of_one_name_are_different_places(self) -> None:
        trails = [f'Wola Mała, {unit} Tykwin, Podlasie, Poland'
                  for unit in ('gmina', 'parafia', 'powiat')]
        trails += ['Fairview, Marsh Parish, Louisiana, USA', 'Easton, Marsh County, Louisiana, USA']
        for with_geonames in (False, True):
            if with_geonames:
                self._geonames()
            self._write([{'hierarchy': h} for h in trails])
            self.assertEqual(self._lint('PL008'), [])

    def test_spacing_apostrophes_and_short_words_are_one_name(self) -> None:
        for one, other in (("O'Brien County", 'OBrien County'),
                           ("Prince George's County", 'Prince Georges County'),
                           ('LaPorte County', 'La Porte County'), ('DuPage Co.', 'Du Page County'),
                           ('Franklin Twp.', 'Franklin Township')):
            self._write([{'hierarchy': f'Fairview, {one}, Kansas, USA'},
                         {'hierarchy': f'Easton, {other}, Kansas, USA'}])
            self.assertEqual(len(self._lint('PL008')), 1, one)
        self._write([{'hierarchy': 'Easton, Czech Republic'}, {'hierarchy': 'Fairview, Czechia'}])
        self.assertEqual(len(self._lint('PL008')), 1)

    def test_a_state_under_a_country_of_two_words(self) -> None:
        self._geonames(far=True)
        for one, other, country in (('Jihomoravský kraj', 'South Moravia', 'Czech Republic'),
                                    ('Otago', 'Otago Region', 'New Zealand')):
            self._write([{'hierarchy': f'Easton, {one}, {country}'},
                         {'hierarchy': f'Fairview, {other}, {country}'}])
            (message,) = self._lint('PL008')
            self.assertIn(f'"{other}"', message)
            self.assertIn('GeoNames lists these names as one place', message)

    def test_a_town_and_the_region_named_after_it_are_two(self) -> None:
        self._geonames(far=True, pl=[(431, 'Krosna', 'Krosna', '', 50.0, 21.0, 'A', 'ADM1', 'KS', '',
                                      '', 9)], admin1='PL.KS\tKrosna\tKrosna\t9\n')
        for town, region in (('Otago, New Zealand', 'Otago Region, New Zealand'),
                             ('Krosna, Poland', 'Krosna Oblast, Poland'),
                             ('Krosna, Poland', 'Krosna Voivodeship, Poland')):
            self._write([{'hierarchy': town}, {'hierarchy': f'Easton, {region}'},
                         {'hierarchy': f'Fairview, {region}'}])
            self.assertEqual(self._lint('PL008'), [])
        self._write([{'hierarchy': 'New York, USA'}, {'hierarchy': 'Easton, New York State, USA'}])
        self.assertEqual(len(self._lint('PL008')), 1)

    def test_a_town_by_two_of_its_names_is_still_one(self) -> None:
        self._geonames()
        self._write([{'hierarchy': f'{house}, {city}, New York County, New York, USA'}
                     for house, city in (('House', 'New York City'), ('Mill', 'NYC'))])
        self.assertEqual(len(self._lint('PL008')), 1)

    def test_a_town_with_a_house_in_it_is_not_its_region(self) -> None:
        for with_geonames in (False, True):
            if with_geonames:
                self._geonames(far=True)
            self._write([{'hierarchy': 'House, Nelson, New Zealand'},
                         {'hierarchy': 'Farm, Nelson Region, New Zealand'}])
            self.assertEqual(self._lint('PL008'), [])

    def test_a_spelling_geonames_lacks_joins_the_one_it_has(self) -> None:
        self._geonames(admin2="US.KS.141\tO'Brien County\tO'Brien County\t9\n")
        for order in (1, -1):
            self._write([{'hierarchy': f'{t}, {c}, Kansas, USA'} for t, c in (
                ('Fairview', "O'Brien County"), ('Easton', 'OBrien County'))][::order])
            self.assertEqual(len(self._lint('PL008')), 1)

    def test_the_hierarchy_of_a_place_inside_another_is_not_read(self) -> None:
        self._write([{'hierarchy': 'Fairview, Breton County, Kansas, USA'},
                     {'name': 'Mill', 'hierarchy': 'Mill, Breton Co., Kansas, USA',
                      'within': 'l-0000000000'}])
        self.assertEqual(self._lint('PL008'), [])

    def test_a_damaged_cache_is_read_as_none(self) -> None:
        gdir = self.root / '.cache' / 'geonames'
        gdir.mkdir(parents=True)
        (gdir / 'gazetteer.sqlite').write_bytes(b'not a database, only some words' * 40)
        self._write([{'hierarchy': 'Fairview, Kansas, USA'}, {'hierarchy': 'Easton, Kansas, U.S.A.'}])
        self.assertEqual(len(self._lint('PL008')), 1)

    def test_example_archive_has_neither_warning(self) -> None:
        work = self.root / 'example'
        shutil.copytree(ROOT / 'example-archive', work, ignore=shutil.ignore_patterns('.cache'))
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            build_index(work, places.load_fha_yaml(work))
            findings = places.run_lint(work)['findings']
        self.assertEqual([str(f) for f in findings], [])


class TrailFromCoordinatesTests(_Registry):
    """`fha places geocode` for a place that has coordinates and no country."""

    def setUp(self) -> None:
        super().setUp()
        self._geonames()

    def test_the_missing_levels_are_filled_and_the_coordinates_stay(self) -> None:
        self._write_text(
            '- id: l-0000000000\n  name: Fairview\n'
            '  coords: [39.56, -95.12]   # from the survey map\n  hierarchy: Fairview, Kansas\n'
            '- id: l-0000000001\n  name: Oak Hill Cemetery\n  coords: [39.57, -95.12]\n'
            '- id: l-0000000002\n  name: Breton County\n  kind: county\n  coords: [39.55, -95.1]\n'
            '- id: l-0000000003\n  name: Easton\n  hierarchy: Easton, New York, USA\n'
            '  coords: [42.98, -76.1]\n')
        before = self.yaml_path.read_text(encoding='utf-8')
        result, prompts, _out = self._geocode(answer=False)
        self.assertIn('Write the hierarchy for these 3 places?', prompts[0])
        self.assertIn('nearest town Fairview, Breton County, Kansas, USA, 0.4 km away', prompts[0])
        self.assertEqual(self.yaml_path.read_text(encoding='utf-8'), before)
        result, _prompts, out = self._geocode()
        self.assertEqual(result['written'], 3)
        self.assertIn('Wrote the hierarchy for 3 places', out)
        self.assertIn('coords: [39.56, -95.12]   # from the survey map',
                      self.yaml_path.read_text(encoding='utf-8'))
        self.assertEqual(self._entry(0)['hierarchy'], 'Fairview, Breton County, Kansas, USA')
        self.assertEqual(self._entry(1)['hierarchy'],
                         'Oak Hill Cemetery, Fairview, Breton County, Kansas, USA')
        self.assertEqual(self._entry(2)['hierarchy'], 'Breton County, Kansas, USA')
        self.assertNotIn('alt_names', self._entry(0))

    def test_dry_run_writes_nothing(self) -> None:
        self._write([{'name': 'Fairview', 'coords': [39.56, -95.12]}])
        before = self.yaml_path.read_text(encoding='utf-8')
        _result, prompts, out = self._geocode(dry_run=True)
        self.assertEqual(prompts, [])
        self.assertIn('Would write the hierarchy for this place', out)
        self.assertEqual(self.yaml_path.read_text(encoding='utf-8'), before)

    def test_a_farm_well_out_of_town_is_put_in_its_county_only(self) -> None:
        self._write([{'name': 'Hartley farm', 'coords': [39.65, -95.05]}])
        self._geocode()
        self.assertEqual(self._entry()['hierarchy'], 'Hartley farm, Breton County, Kansas, United States')

    def _trails(self, *entries, **kw) -> list:
        """Each entry's hierarchy after a yes, and what was said."""
        self._write(list(entries))
        _result, _prompts, self.out = self._geocode(**kw)
        return [self._entry(n).get('hierarchy') for n in range(len(entries))]

    def test_a_shortened_state_agrees_with_its_coordinates(self) -> None:
        self._border()
        self.assertEqual(self._trails(
            {'hierarchy': 'Hill farm, Riverton, Mo.', 'coords': [37.05, -94.55]},
            {'hierarchy': 'House3, Fairview, Kans.', 'coords': [39.5631, -95.1216]}),
            ['Hill farm, Riverton, Barry County, Mo., United States',
             'House3, Fairview, Breton County, Kans., United States'])

    def test_a_country_with_coordinates_is_offered_nothing(self) -> None:
        entries = [{'name': 'Poland', 'coords': [53.2, 22.77]},
                   {'name': 'Hartley lands', 'kind': 'country', 'coords': [53.2, 22.77]},
                   {'name': 'United States', 'coords': [39.56, -95.12]},
                   {'name': 'Prussia', 'coords': [53.2, 22.77]}]
        self.assertEqual(self._trails(*entries), [None] * 4)
        self.assertNotIn('do not agree', self.out)
        for n in range(4):
            self._write(entries)
            _result, prompts, _out = self._geocode(place_id=f'l-{n:010d}')
            self.assertEqual(prompts, [])

    def test_a_town_of_the_same_name_close_by_is_the_place(self) -> None:
        # Fairview is nearer, but Ashgrove, 1 km off, is a town of its own.
        self._geonames(us=[(440, 'Ashgrove', 'Ashgrove', '', 39.572, -95.1216, 'P', 'PPL', 'KS',
                            '091', '', 90)])
        self.assertEqual(self._trails({'name': 'Ashgrove', 'coords': [39.5631, -95.1216]}),
                         ['Ashgrove, Breton County, Kansas, United States'])

    def test_two_countries_about_equally_near_and_country_chooses(self) -> None:
        # Both states have the code KS, so only the country differs.
        self._geonames(us=BORDER[:1], admin1='PL.KS\tKrosna\tKrosna\t9\n', admin2=BORDER_ADMIN2,
                       pl=[(430, 'Eastend', 'Eastend', '', 37.05, -94.55, 'P', 'PPL', 'KS', '', '', 9)])
        self._write([{'name': 'Hill Cemetery', 'coords': [37.05, -94.62]}])
        result, _prompts, out = self._geocode()
        self.assertEqual(result['written'], 0)
        self.assertIn('Cedar County, Kansas, United States', out)
        self.assertIn('nearest Eastend, Krosna, Poland', out)
        for country, trail in (('USA', 'Hill Cemetery, Cedar County, Kansas, United States'),
                               ('Poland', 'Hill Cemetery, Krosna, Poland')):
            self.assertEqual(self._trails({'name': 'Hill Cemetery', 'coords': [37.05, -94.62]},
                                          place_id='l-0000000000', country=country), [trail])

    def test_his_kind_decides_whether_a_town_is_added(self) -> None:
        at = {'coords': [39.5631, -95.1216]}
        self.assertEqual(self._trails({'name': 'Old Mill', 'kind': 'town', **at},
                                      {'name': 'Old Mill', 'kind': 'cemetery', **at},
                                      {'name': 'Fairview', 'kind': 'cemetery', **at}),
                         ['Old Mill, Breton County, Kansas, United States',
                          'Old Mill, Fairview, Breton County, Kansas, United States',
                          'Fairview, Fairview, Breton County, Kansas, United States'])

    def test_a_filled_state_under_a_country_of_two_words(self) -> None:
        self._geonames(far=True)
        self._write([{'hierarchy': 'Easton, Jihomoravský kraj, Czech Republic'},
                     {'hierarchy': 'Fairview, Jihomoravský kraj, Czech Republic'},
                     {'hierarchy': 'Millbrook, Czech Republic', 'coords': [49.1, 16.6]}])
        self._geocode(place_id='l-0000000002')
        self.assertEqual(self._entry(2)['hierarchy'], 'Millbrook, Jihomoravský kraj, Czech Republic')

    def test_an_old_cache_gains_the_index_a_large_country_needs(self) -> None:
        path = self.root / '.cache' / 'geonames' / 'gazetteer.sqlite'
        with contextlib.closing(places._open_gazetteer_db(path)) as conn:
            for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index' "
                                        "AND tbl_name = 'features' AND sql IS NOT NULL").fetchall():
                conn.execute(f'DROP INDEX {name}')
            conn.execute(
                'WITH RECURSIVE n(i) AS (SELECT 1000 UNION ALL SELECT i + 1 FROM n WHERE i < 101000) '
                "INSERT INTO features SELECT i, 'US', 'Town', 'Town', 25 + (i * 7919 % 24000) / 1000.0, "
                "-125 + (i * 104729 % 58000) / 1000.0, CASE i % 3 WHEN 0 THEN 'S' ELSE 'P' END, "
                "'PPL', 'KS', '091', '', 0 FROM n")
            conn.commit()
        with contextlib.closing(places._open_gazetteer_db(path)) as conn:
            asked, looks = [], [0]
            gaz = places._Gazetteer(conn, {}, {})
            conn.set_trace_callback(asked.append)
            conn.set_progress_handler(lambda: looks.__setitem__(0, looks[0] + 1), 1000)
            self.assertTrue(gaz.towns_near(39.56, -95.12, 25.0))
            conn.set_trace_callback(None)
            conn.set_progress_handler(None, 0)
            plan = ' '.join(r[3] for r in conn.execute('EXPLAIN QUERY PLAN ' + asked[0]))
        self.assertRegex(plan, r'\(fclass=\? AND lat>\? AND lat<\?\)')
        self.assertLess(looks[0], 40)      # reading every row takes over 500

    def _each(self, cases: dict, at: list) -> None:
        """{his words: the hierarchy offered, or (words of the line,) when
        nothing is}. Words with no comma are a place's name alone."""
        for words, wanted in cases.items():
            with self.subTest(words):
                entry = {'name': words} if ',' not in words else {'hierarchy': words}
                self._write([{**entry, 'coords': at}])
                _result, prompts, out = self._geocode(place_id='l-0000000000')
                if isinstance(wanted, str):
                    self.assertEqual(self._entry().get('hierarchy'), wanted)
                    continue
                self.assertEqual((prompts, self._entry().get('hierarchy')), ([], entry.get('hierarchy')))
                for part in (*wanted, 'its coordinates are nearest', 'Nothing was changed',
                             'correct or finish its hierarchy in places/places.yaml',
                             'places set L-id --coords'):
                    self.assertIn(part, out)
                self.assertEqual('do not agree' in out, 'do not agree' in ''.join(wanted))

    FAIRVIEW = [39.5631, -95.1216]
    BRETON = 'Breton County, Kansas, United States'

    def test_every_word_he_wrote_must_be_there(self) -> None:
        self._geonames(us=[(450, 'Elmwood', 'Elmwood', '', 38.7, -99.2, 'P', 'PPL', 'KS', '165', '', 9)])
        self._each({
            'Fairview, Marsh County, Kansas': ('GeoNames has no "Marsh County" there',),
            'Hill farm, Elmwood, USA': ('no "Elmwood" there',),
            'House, Gotham, Kansas': ('no "Gotham" there',),
            'House, Atlanta, Kansas': ('no "Atlanta" there',),
            'House, Fairview County, Kansas': ('no "Fairview County" there',),
            'Hill farm, Kansas, Breton County': ('does not run in order',),
            'Farm, Kansas, Shawnee Township': ('no "Shawnee Township" there',),
            'Farm, Kansas, Shawnee Township, USA': ('does not run in order',),
            'Breton County, Fairview, Kansas': ('does not run in order',),
            'Hartley house, Fairview Heights, Kansas': f'Hartley house, Fairview Heights, {self.BRETON}',
            'Farm, Ashby, Kansas': f'Farm, Ashby, {self.BRETON}',
            'Farm, Fairview City, Kansas': f'Farm, Fairview City, {self.BRETON}',
        }, self.FAIRVIEW)

    def test_only_a_unit_smaller_than_a_county_may_be_missing_from_geonames(self) -> None:
        self._each({
            'Hartley farm, Shawnee Township, Kansas': f'Hartley farm, Shawnee Township, {self.BRETON}',
            'Hartley farm, Shawnee Twp., Breton County':
                f'Hartley farm, Shawnee Twp., {self.BRETON}',
            'Farm, Fairview, Shawnee Township, Kansas':
                f'Farm, Fairview, Shawnee Township, {self.BRETON}',
            'House, Breton Parish, Kansas': f'House, Breton Parish, {self.BRETON}',
            'Shawnee Township, Kansas': f'Shawnee Township, {self.BRETON}',
            'Hartley farm, Shawnee Township': ('no "Shawnee Township" there',),
            'Shawnee Township': ('no "Shawnee Township" there',),
            'Township of Shawnee': ('no "Township of Shawnee" there',),
            'Marsh Co.': ('no "Marsh Co." there',),
            'Marsh Parish': ('no "Marsh Parish" there',),
            'House, Pest megye': ('no "Pest megye" there',),
            'House, Landkreis Marsh': ('no "Landkreis Marsh" there',),
            'House, Landkreis Marsh, Kansas': ('no "Landkreis Marsh" there',),
            'House, judet Marsh, Kansas': ('no "judet Marsh" there',),
            'Wola, gmina Tykwin': ('no "gmina Tykwin" there',),
        }, self.FAIRVIEW)

    def test_the_unit_he_wrote_must_be_the_one_there(self) -> None:
        self._geonames(admin1='PL.KS\tKrosna\tKrosna\t9\n', pl=[
            (430, 'Eastend', 'Eastend', '', 50.0, 21.0, 'P', 'PPL', 'KS', '', '', 9)])
        podlasie = 'Powiat białostocki, Podlasie, Poland'
        self._each({
            'gmina Tykwin': f'gmina Tykwin, {podlasie}',
            'powiat Tykwin': ('no "powiat Tykwin" there',),
            'Wola, powiat Tykwin, Podlasie': ('no "powiat Tykwin" there',),
            'Wola, województwo Podlasie': f'Wola, Powiat białostocki, województwo Podlasie, Poland',
            'Wola, Rzeczpospolita Polska': 'Wola, Powiat białostocki, Podlasie, Rzeczpospolita Polska',
        }, [53.2, 22.77])
        self._each({'House, Krosna Parish': 'House, Krosna Parish, Poland'}, [50.0, 21.0])

    def test_a_parish_that_is_the_county_is_not_added_twice(self) -> None:
        self._geonames(us=BORDER[:1], admin2='US.KS.021\tCedar Parish\tCedar Parish\t7\n')
        self._each({'House, Cedar Parish, Kansas': 'House, Cedar Parish, Kansas, United States'},
                   [37.05, -94.70])

    def test_a_unit_word_keeps_the_town_out_only_where_it_names_a_unit(self) -> None:
        self._each({name: f'{name}, Fairview, {self.BRETON}' for name in (
            'County Line Church', 'Department Store', 'Parish Hall', 'Township School',
            'State Hospital', 'District School No. 5', 'Canton Cemetery', 'Hartley & Co.',
            'Hartley and Co.')}, self.FAIRVIEW)

    def test_only_another_state_or_country_is_called_a_conflict(self) -> None:
        self._border()
        self._each({
            'Hill farm, Riverton, Missouri': ('They do not agree', 'is in Missouri'),
            'Hill farm, Missouri, USA': ('They do not agree', 'is in Missouri'),
            'Hill farm, Poland': ('They do not agree', 'is in Poland'),
            'Hill farm, Prussia': ('no "Prussia" there',),
            'Hill farm, Missouri, Breton County': ('no "Missouri" there',),
        }, self.FAIRVIEW)
        # Riverton in Missouri is nearest, but Westbank in Kansas is near too.
        self._each({'Hill Cemetery, Westbank': ('no "Westbank" there',),
                    'Mill Cemetery, Kansas': ('no "Kansas" there',)}, [37.05, -94.59])

    def test_near_a_state_line_both_towns_are_named_and_nothing_offered(self) -> None:
        self._border()
        both = ('nearest Riverton, Barry County, Missouri', 'with Westbank, Cedar County, Kansas',
                'near a state or country line')
        self._each({'Hill Cemetery': both, 'Hill Cemetery, USA': both,
                    'Hill Cemetery, Missouri': 'Hill Cemetery, Barry County, Missouri, United States',
                    'Riverton, USA': 'Riverton, Barry County, Missouri, USA'}, [37.05, -94.62])
        # At 1.6 times as far, the nearest says it.
        self._each({'Hartley farm': 'Hartley farm, Barry County, Missouri, United States'},
                   [37.05, -94.608])

    def test_a_town_of_its_own_name_must_be_close_or_in_the_same_county(self) -> None:
        self._geonames(admin1=BORDER_ADMIN1, admin2=BORDER_ADMIN2, us=[
            *BORDER, (441, 'Ashgrove', 'Ashgrove', '', 37.05, -94.60, 'P', 'PPL', 'KS', '021', '', 9)])
        self._each({'Riverton': ('The town of its name is 13.3 km from them',),
                    'Ashgrove': 'Ashgrove, Cedar County, Kansas, United States'}, [37.05, -94.70])
        # 2.0 km from Riverton, 2.4 km from Ashgrove across the line.
        self._each({'Ashgrove': 'Ashgrove, Cedar County, Kansas, United States',
                    'Riverton': 'Riverton, Barry County, Missouri, United States'}, [37.05, -94.573])

    def test_a_county_is_itself_though_a_town_of_the_next_is_nearer(self) -> None:
        self._geonames(us=[
            (442, 'Ashgrove', 'Ashgrove', '', 39.70, -95.1216, 'P', 'PPL', 'KS', '165', '', 9)])
        at = [39.6503, -95.1216]
        self._each({'Breton Co.': 'Breton Co., Kansas, United States',
                    'Breton': 'Breton, Ashgrove, City and County of Lakeside, Kansas, United States',
                    'Kansas': 'Kansas, United States'}, [at[0] + 0.01, at[1]])

    def test_his_kind_says_whether_a_name_is_the_county(self) -> None:
        # Westbank is in Kansas County, Kansas.
        self._geonames(us=BORDER[:1], admin2='US.KS.021\tKansas County\tKansas County\t7\n')
        at = {'coords': [37.05, -94.70]}
        self.assertEqual(self._trails({'name': 'Kansas', **at}, {'name': 'Kansas', 'kind': 'county', **at},
                                      {'name': 'Kansas', 'kind': 'cemetery', **at},
                                      {'name': 'Marsh', 'kind': 'county', **at}),
                         ['Kansas, United States', 'Kansas, Kansas, United States',
                          'Kansas, Westbank, Kansas County, Kansas, United States', None])
        self.assertIn('GeoNames has no "Marsh" there', self.out)

    def test_a_parish_or_borough_that_is_the_county_level_is_not_a_small_unit(self) -> None:
        self._geonames(us=[(460, 'Millbrook', 'Millbrook', '', 30.2, -92.4, 'P', 'PPL', 'LA', '001', '', 9),
                           (461, 'Coldbay', 'Coldbay', '', 60.0, -150.0, 'P', 'PPL', 'AK', '001', '', 9)],
                       admin1='US.LA\tLouisiana\tLouisiana\t7\nUS.AK\tAlaska\tAlaska\t8\n',
                       admin2='US.LA.001\tAcadia Parish\tAcadia Parish\t9\n'
                              'US.AK.001\tEast Census Area\tEast Census Area\t10\n'
                              'US.AK.002\tWest Borough\tWest Borough\t11\n')
        self._each({'Farm, Marsh Parish, Louisiana': ('no "Marsh Parish" there',),
                    'St. Landry Parish, Louisiana': ('no "St. Landry Parish" there',),
                    'Farm, Acadia Parish, Louisiana':
                        'Farm, Acadia Parish, Louisiana, United States'}, [30.2, -92.4])
        self._each({'Farm, Marsh Borough, Alaska': ('no "Marsh Borough" there',)}, [60.0, -150.0])
        self._each({'Farm, Marsh Borough, Kansas': f'Farm, Marsh Borough, {self.BRETON}'}, self.FAIRVIEW)

    def test_a_kommune_geonames_names_only_among_its_other_spellings(self) -> None:
        self._geonames(admin1='PL.KS\tKrosna\tKrosna\t9\n', admin2='PL.KS.1\tBerg\tBerg\t20\n', pl=[
            (472, 'Berg', 'Berg', 'Berg kommune', 50.0, 21.0, 'A', 'ADM2', 'KS', '1', '', 9),
            (473, 'Eastend', 'Eastend', '', 50.0, 21.0, 'P', 'PPL', 'KS', '1', '', 9)])
        self._each({'Farm, Marsh kommune, Krosna': ('no "Marsh kommune" there',)}, [50.0, 21.0])

    def test_county_before_a_name_is_the_county_where_there_is_one(self) -> None:
        self._geonames(
            admin1='PL.KS\tMunster\tMunster\t9\n',
            admin2='PL.KS.C\tCounty Cork\tCounty Cork\t20\nPL.KS.G\tGalway City\tGalway City\t21\n'
                   'PL.KS.H\tCounty Galway\tCounty Galway\t22\n',
            pl=[(470, 'Cork', 'Cork', '', 50.0, 21.0, 'P', 'PPL', 'KS', 'C', '', 9),
                (471, 'Galway', 'Galway', '', 51.0, 21.0, 'P', 'PPL', 'KS', 'G', '', 9)])
        self._each({'County Cork': 'County Cork, Munster, Poland',
                    'Co. Cork': 'Co. Cork, Munster, Poland',
                    'House, Co. Cork': 'House, Co. Cork, Munster, Poland',
                    'Cork': 'Cork, County Cork, Munster, Poland',
                    'County Line Church': 'County Line Church, Cork, County Cork, Munster, Poland',
                    }, [50.0, 21.0])
        self._each({'House, County Galway': ('no "County Galway" there',)}, [51.0, 21.0])

    def test_a_small_unit_geonames_has_elsewhere_is_not_one_it_lacks(self) -> None:
        self._geonames(
            pl=[(485, 'Berga', 'Berga', '', 53.0, 23.1, 'A', 'ADM3', '81', '2003', '200398', 9),
                (480, 'Gmina Inna', 'Gmina Inna', '', 53.0, 23.0, 'A', 'ADM3', '81', '2003', '200399', 9)],
            us=[(481, 'Marsh Township', 'Marsh Township', '', 41.0, -74.0, 'A', 'ADM3', 'NY', '061', '1', 9),
                (482, 'Township of Coles', 'Township of Coles', '', 42.9, -76.1, 'A', 'ADM3', 'NY', '017',
                 '2', 9)])
        self._each({'Wola, gmina Inna, Podlasie': ('no "gmina Inna" there',),
                    'Wola, Gemeinde Berga, Podlasie': ('no "Gemeinde Berga" there',)}, [53.2, 22.77])
        # A township of another state, and a county of that name, are neither.
        self._each({f'Farm, {unit}, Kansas': f'Farm, {unit}, {self.BRETON}'
                    for unit in ('Marsh Township', 'Lakeside Parish')}, self.FAIRVIEW)
        carrow = 'Carrow County, New York, United States'
        self._each({'Farm, Marsh Township, New York': ('no "Marsh Township" there',),
                    'Farm, Marsh Twp., New York': ('no "Marsh Twp." there',),
                    'Farm, Township of Marsh, New York': ('no "Township of Marsh" there',),
                    'Farm, Coles Twp., New York': f'Farm, Coles Twp., {carrow}',
                    'Farm, Other Township, New York': f'Farm, Other Township, {carrow}'}, [42.98, -76.1])

    def test_a_township_of_the_same_county_is_found(self) -> None:
        carrow = 'Carrow County, New York, United States'
        self._geonames(us=[
            (486, 'Manheim Township', 'Manheim Township', '', 41.5, -76.1, 'A', 'ADM3', 'NY', '017', '3', 9),
            (487, 'Warwick Township', 'Warwick Township', '', 41.6, -76.1, 'A', 'ADM3', 'NY', '017', '4', 9),
            (488, 'Next Township', 'Next Township', '', 41.6, -76.2, 'A', 'ADM3', 'NY', '061', '5', 9),
            (493, 'Both Township', 'Both Township', '', 41.5, -76.1, 'A', 'ADM3', 'NY', '017', '6', 9),
            (494, 'Both Township', 'Both Township', '', 41.6, -76.2, 'A', 'ADM3', 'NY', '061', '7', 9),
            (489, 'Lititz', 'Lititz', '', 41.5, -76.1, 'P', 'PPL', 'NY', '017', '2', 9),
            (492, 'Eastend', 'Eastend', '', 41.6, -76.2, 'P', 'PPL', 'NY', '061', '5', 9)])
        for words in ('Manheim Township, Carrow County, New York', 'Manheim Township',
                      'Farm, Warwick Township, Carrow County, New York',
                      'Lititz, Warwick Township, Carrow County, New York'):
            with self.subTest(words):
                (trail,) = self._trails({'hierarchy': words, 'coords': [41.5, -76.1]})
                self.assertEqual(trail, f'{words.split(", Carrow")[0]}, {carrow}')
                self.assertNotIn('does not list', self.out)
        self._each({'Next Township': ('no "Next Township" there',),
                    'Next Township, New York': ('no "Next Township" there',)}, [41.5, -76.1])
        self._each({'Both Township, New York': ('near a county line',)}, [41.548, -76.148])

    def test_a_township_the_nearest_town_is_in_is_found_however_written(self) -> None:
        self._geonames(us=[
            (483, 'Township of Coles', 'Township of Coles', '', 41.5, -76.1, 'A', 'ADM3', 'NY', '017', '2', 9),
            (484, 'Millbrook', 'Millbrook', '', 41.5, -76.1, 'P', 'PPL', 'NY', '017', '2', 9)])
        self._each({'Farm, Coles Township': 'Farm, Coles Township, Carrow County, New York, United States'},
                   [41.5, -76.1])

    def test_near_a_county_line_only_his_words_say_which(self) -> None:
        self._geonames(us=[
            (442, 'Ashgrove', 'Ashgrove', '', 39.602, -95.1216, 'P', 'PPL', 'KS', '165', '', 9)])
        line = ('nearest Ashgrove, City and County of Lakeside', 'near a county line',
                'with Fairview, Breton County, Kansas')
        self._each({'Hartley farm': line, 'Hartley farm, Kansas': line,
                    'Hartley farm, Shawnee Township, Kansas': line,
                    'Hartley farm, Lakeside County':
                        'Hartley farm, Lakeside County, Kansas, United States',
                    'Ashgrove': 'Ashgrove, City and County of Lakeside, Kansas, United States',
                    'Breton Co.': 'Breton Co., Kansas, United States',
                    'Kansas': 'Kansas, United States'}, [39.583, -95.1216])

    def test_a_town_on_both_sides_of_a_line_needs_his_word(self) -> None:
        self._geonames(admin1=BORDER_ADMIN1, admin2=BORDER_ADMIN2 + (
            'US.KS.022\tMarsh County\tMarsh County\t30\nUS.MO.022\tMarsh County\tMarsh County\t31\n'), us=[
            (490, 'Texarkana', 'Texarkana', '', 37.05, -94.62, 'P', 'PPL', 'KS', '022', '', 9),
            (491, 'Texarkana', 'Texarkana', '', 37.05, -94.60, 'P', 'PPL', 'MO', '022', '', 9)])
        both = ('nearest Texarkana, Marsh County, Kansas', 'with Texarkana, Marsh County, Missouri',
                'near a state or country line')
        self._each({'Texarkana': both, 'House, Texarkana': both, 'Marsh Co.': both,
                    'House, Texarkana, Kansas':
                        'House, Texarkana, Marsh County, Kansas, United States'}, [37.05, -94.6105])

    def test_the_district_of_columbia_is_written_once(self) -> None:
        self._geonames(us=[(495, 'Washington', 'Washington', '', 38.9, -77.0, 'P', 'PPLC', 'DC', '001', '', 9)],
                       admin1='US.DC\tDistrict of Columbia\tDistrict of Columbia\t7\n',
                       admin2='US.DC.001\tDistrict of Columbia\tDistrict of Columbia\t8\n')
        self._each({'Washington, D.C.': 'Washington, D.C., United States',
                    'Washington': 'Washington, District of Columbia, United States'}, [38.9, -77.0])

    def test_other_coordinates_are_offered_only_for_a_whole_hierarchy(self) -> None:
        self._border()
        new_jersey = [40.3687, -74.0471]
        self._each({'Fairview, Kansas, USA': ('They do not agree', 'is in Kansas'),
                    'Fairview, Breton County, Kansas, USA': ('They do not agree', 'is in Kansas'),
                    'Riverton, Kansas, USA': ('They do not agree', 'is in Kansas')}, new_jersey)
        self._each({'Riverton, USA': ('The town of its name is 13.3 km from them',)}, [37.05, -94.70])
        # Whole, and in the right state: a wrong pin may be put right.
        self._write_text('- id: l-0000000000\n  name: Fairview\n  coords: [37.05, -94.75]\n'
                         '  hierarchy: Fairview, Breton County, Kansas, USA\n')
        _result, prompts, _out = self._geocode(place_id='l-0000000000', answer=False)
        self.assertIn('replaces 37.05, -94.75', prompts[0])

    def test_a_former_village_is_the_place_itself(self) -> None:
        # 4.4 km from Fairview, 4.8 km from the former village.
        self._each({'Ashby': f'Ashby, {self.BRETON}'}, [39.5855, -95.1645])
        # The living Fairview, not the neighbourhood of that name nearer by.
        self._write([{'name': 'Fairview', 'coords': [39.56, -95.12]}])
        _result, prompts, _out = self._geocode(answer=False)
        self.assertIn('0.4 km away', prompts[0])

    def test_a_town_never_lends_its_name_to_the_state(self) -> None:
        self._geonames(admin1='PL.KS\tKrosna Voivodeship\tKrosna Voivodeship\t9\n', pl=[
            (431, 'Krosna Voivodeship', 'Krosna Voivodeship', 'Krosna', 50.0, 21.0, 'A', 'ADM1', 'KS', '',
             '', 9),
            (432, 'Krosna', 'Krosna', '', 50.2, 21.0, 'P', 'PPL', 'KS', '', '', 9),
            (433, 'Eastend', 'Eastend', '', 50.0, 21.0, 'P', 'PPL', 'KS', '', '', 9)])
        self._write([{'hierarchy': 'Eastend, Poland', 'coords': [50.0, 21.0]},
                     {'hierarchy': 'House, Krosna, Poland'}])
        self._geocode(place_id='l-0000000000')
        self.assertEqual(self._entry()['hierarchy'], 'Eastend, Krosna Voivodeship, Poland')

    def test_a_country_that_cannot_be_added_now_is_not_called_damaged(self) -> None:
        self._geonames(far=True)
        path = self.root / '.cache' / 'geonames' / 'gazetteer.sqlite'
        with contextlib.closing(sqlite3.connect(path)) as conn:
            conn.execute("DELETE FROM loaded WHERE cc = 'CZ'")
            conn.commit()
        self._write([{'hierarchy': 'Millbrook, Czech Republic'}])
        os.chmod(path, 0o444)
        self.addCleanup(os.chmod, path, 0o666)
        _result, _prompts, out = self._geocode()
        self.assertIn('in use by another program or cannot be written to', out)
        self.assertIn('Try again later', out)
        self.assertNotIn('Delete', out)

    def test_a_town_named_like_a_region_is_a_town(self) -> None:
        self._each({'Moravia, New York': 'Moravia, Carrow County, New York, United States'},
                   [42.98, -76.1])
        self._each({'Prussia, Kansas': f'Prussia, {self.BRETON}'}, self.FAIRVIEW)
        self._write([{'hierarchy': h, 'coords': [53.2, 22.77]} for h in ('Prussia, Poland', 'Poland')])
        for n in range(2):
            _result, prompts, out = self._geocode(place_id=f'l-{n:010d}')
            self.assertEqual(prompts, [])
            self.assertIn('1 general place', out)

    def test_a_cache_that_cannot_gain_the_index_is_used_and_kept(self) -> None:
        path = self.root / '.cache' / 'geonames' / 'gazetteer.sqlite'
        with contextlib.closing(sqlite3.connect(path)) as conn:
            conn.execute('DROP INDEX features_where')
        self._write([{'name': 'Old Mill', 'coords': self.FAIRVIEW}])
        before = path.read_bytes()
        os.chmod(path, 0o444)
        self.addCleanup(os.chmod, path, 0o666)
        _result, prompts, _out = self._geocode(dry_run=True)
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(len(_result['proposals']), 1)
        os.chmod(path, 0o666)
        with contextlib.closing(sqlite3.connect(path)) as other, mock.patch.object(
                places.sqlite3, 'connect', functools.partial(sqlite3.connect, timeout=0)):
            other.execute('BEGIN IMMEDIATE')
            result, _prompts, _out = self._geocode(dry_run=True)
            self.assertEqual(len(result['proposals']), 1)
            other.rollback()
            other.execute('BEGIN EXCLUSIVE')
            result, _prompts, out = self._geocode(dry_run=True)
            self.assertEqual(result['status'], 'no-gazetteer')
            self.assertIn('is in use by another program', out)
            self.assertNotIn('Delete', out)
            other.rollback()
        self.assertEqual(path.read_bytes(), before)

    def test_far_from_every_saved_town_nothing_is_guessed(self) -> None:
        self._write([{'name': 'Old Mill', 'coords': [48.85, 2.35]}])
        result, prompts, out = self._geocode()
        self.assertEqual((result['written'], prompts), (0, []))
        self.assertIn('no town within 25 km', out)

    def _border(self, *more) -> None:
        self._geonames(us=[*BORDER, *more], admin1=BORDER_ADMIN1, admin2=BORDER_ADMIN2)

    def test_a_batch_says_how_to_take_them_one_at_a_time(self) -> None:
        self._write([{'name': n, 'coords': [39.56, -95.12]} for n in ('Hartley farm', 'Old Mill')])
        _result, prompts, _out = self._geocode(answer=False)
        self.assertIn('fha places geocode --place L-id', prompts[0])

    def test_a_fresh_archive_from_the_warning_to_the_hierarchy(self) -> None:
        shutil.rmtree(self.root / '.cache' / 'geonames')
        source = self.root / 'source'
        self._dumps(source)
        fetched = []

        def fetch(url, dest):
            fetched.append(url.rsplit('/', 1)[1])
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes((source / dest.name).read_bytes())

        self._write([{'name': 'Old Mill', 'coords': [39.56, -95.12]}])
        with mock.patch.object(places, '_fetch_url', side_effect=fetch):
            _result, prompts, out = self._geocode(offline=False)
            self.assertEqual(prompts, [])
            self.assertIn('fha places geocode --all --country COUNTRY', out)
            _result, prompts, out = self._geocode(offline=False, place_id='l-0000000000')
            self.assertIn('fha places geocode --place l-0000000000 --country COUNTRY', out)
            self.assertNotIn('US.zip', fetched)
            _result, _prompts, out = self._geocode(
                offline=False, place_id='l-0000000000', country='Ruritania')
            self.assertIn('no country called "Ruritania"', out)
            self._geocode(offline=False, place_id='l-0000000000', country='the USA')
        self.assertIn('US.zip', fetched)
        self.assertEqual(self._entry()['hierarchy'],
                         'Old Mill, Fairview, Breton County, Kansas, United States')
        self.assertEqual(self._entry()['coords'], [39.56, -95.12])

    def test_coordinates_he_gave_are_never_offered_others(self) -> None:
        # The country is there, the state and county are not.
        self._write([{'hierarchy': 'Old Mill, USA', 'coords': [39.56, -95.12]},
                     {'hierarchy': 'Fairview, USA', 'coords': [10.0, 10.0]}])
        _result, _prompts, out = self._geocode(place_id='l-0000000001')
        self.assertNotIn('places set', out)
        self.assertIn('no town within 25 km', out)
        self._geocode(place_id='l-0000000000')
        self.assertEqual(self._entry(0)['hierarchy'], 'Old Mill, Breton County, Kansas, USA')
        self.assertEqual(self._entry(0)['coords'], [39.56, -95.12])

    def test_every_place_left_alone_gets_one_true_line(self) -> None:
        self._write_text(
            '- id: l-0000000000\n  name: Odd\n  hierarchy: Odd, Kansas, Breton County\n'
            '  coords: [39.56, -95.12]\n'
            '- {id: l-0000000001, name: Old Mill, coords: [39.56, -95.12]}\n'
            '- name: Hartley farm\n  id: l-0000000002\n  coords: [39.56, -95.12]\n'
            '- id: l-0000000003\n  name: Fairview\n  coords: [39.56, -95.12]\n')
        result, _prompts, out = self._geocode()
        self.assertEqual(result['written'], 1)
        (odd,) = [line for line in out.splitlines() if 'l-0000000000' in line]
        self.assertIn('does not run in order', odd)
        for pid in ('l-0000000001', 'l-0000000002'):
            (line,) = [line for line in out.splitlines() if pid in line]
            self.assertIn('does not begin with a `- id:` line', line)
        self.assertIn('hierarchy: Old Mill, Fairview, Breton County, Kansas', out)
        self.assertNotIn('comment', out)

    def test_a_place_inside_another_is_left_alone(self) -> None:
        self._write([{'hierarchy': 'Fairview, Breton County, Kansas, USA'},
                     {'name': 'Old Mill', 'coords': [39.56, -95.12], 'within': 'l-0000000000'}])
        for kw in ({}, {'place_id': 'l-0000000001'}):
            self._geocode(**kw)
            self.assertNotIn('hierarchy', self._entry(1))

    def test_the_town_is_added_only_close_by_and_never_over_his_words(self) -> None:
        # 0.045 of a degree north of Fairview is 5.0 km, 0.054 is 6.0 km.
        self._write([{'name': 'Hill farm', 'coords': [39.5631 + 0.054, -95.1216]},
                     {'name': 'Mill farm', 'coords': [39.5631 + 0.043, -95.1216]},
                     {'hierarchy': 'Elm farm, Kansas', 'coords': [39.5631, -95.1216]}])
        self._geocode()
        self.assertEqual([self._entry(n)['hierarchy'].split(', ')[1] for n in range(3)],
                         ['Breton County', 'Fairview', 'Breton County'])

    def test_nearest_is_measured_on_the_globe(self) -> None:
        # At 60 north a degree east is half a degree north: Eastend is
        # nearer though its degrees are further apart.
        self._geonames(us=[
            (420, 'Northend', 'Northend', '', 60.15, -95.0, 'P', 'PPL', 'KS', '091', '', 9),
            (421, 'Eastend', 'Eastend', '', 60.0, -94.8, 'P', 'PPL', 'NY', '017', '', 9)])
        self._write([{'name': 'Hartley farm', 'coords': [60.0, -95.0]}])
        _result, prompts, _out = self._geocode(place_id='l-0000000000', answer=False)
        self.assertIn('nearest town Eastend', prompts[0])

    def test_a_long_registry_costs_no_more_per_place(self) -> None:
        n = 40
        counties = ''.join(f'US.KS.5{i:02d}\tCounty{i} County\tCounty{i} County\t9\n' for i in range(n))
        self._geonames(admin2=counties)
        self._write([{'hierarchy': f'Town{i}, County{i} Co., Kansas, USA', 'coords': [39.5, -95.1]}
                     for i in range(n)]
                    + [{'name': f'Farm {i}', 'coords': [39.56, -95.12]} for i in range(n)])
        asked = []
        prepare = places._prepare_gazetteer

        def traced(*a, **kw):
            gaz, notes = prepare(*a, **kw)
            gaz.conn.set_trace_callback(
                lambda sql: asked.append(sql) if 'FROM admin_labels' in sql else None)
            return gaz, notes
        with mock.patch.object(places, '_prepare_gazetteer', traced):
            result, _prompts, _out = self._geocode()
        self.assertEqual(result['written'], n)
        self.assertLess(len(asked), 2 * n)

    def test_a_trail_with_a_comment_is_not_rewritten(self) -> None:
        self._write_text('- id: l-0000000000\n  name: Fairview\n  coords: [39.56, -95.12]\n'
                         '  hierarchy: Fairview, Kansas  # ask Rose\n')
        result, _prompts, out = self._geocode()
        self.assertEqual(result['written'], 0)
        self.assertIn('Fairview, Breton County, Kansas, United States', out)
        self.assertIn('by hand', out)

    def test_a_filled_level_takes_the_archives_spelling_and_says_so(self) -> None:
        # GeoNames writes "Breton County".
        self._write([{'hierarchy': 'Millbrook, Breton Co., Kansas, USA', 'coords': [39.5, -95.1]},
                     {'name': 'Fairview', 'coords': [39.56, -95.12]},
                     {'hierarchy': 'Tykwin, Kansas, USA'}])
        _result, prompts, _out = self._geocode()
        self.assertEqual(self._entry(1)['hierarchy'], 'Fairview, Breton Co., Kansas, USA')
        self.assertEqual(self._entry(2)['hierarchy'], 'Tykwin, Breton Co., Kansas, USA')
        self.assertEqual(prompts[0].count(
            '"Breton Co." as your other places write it (GeoNames: "Breton County")'), 2)
        self.assertIn('Write coordinates for this place and the hierarchy for this place?',
                      prompts[0])


class NewPlaceSpellingTests(unittest.TestCase):
    """`fha confirm place`: a county the archive already writes another way."""

    CLAIM = 'c-fa0000001a'

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / 'archive'
        shutil.copytree(ROOT / 'example-archive', self.root,
                        ignore=shutil.ignore_patterns('.cache', 'photos', 'generated'))
        self.registry = self.root / 'places' / 'places.yaml'

    _geonames = _Registry._geonames
    _dumps = _Registry._dumps

    def _place(self, hierarchy: str, **kw):
        return confirm.run_confirm_place(self.root, claim_ids=[self.CLAIM], name='Millbrook',
                                         hierarchy=hierarchy, **kw)

    def test_both_spellings_are_offered_and_nothing_is_written(self) -> None:
        self._geonames()
        before = self.registry.read_bytes()
        for dry_run in (True, False):
            result = self._place('Millbrook, Breton Co., Kansas, United States', dry_run=dry_run)
            self.assertEqual(result['status'], 'other-spelling')
            text = result.messages[-1].text
            self.assertIn('You wrote "Breton Co.". The archive already writes that place '
                          '"Breton County" (1 place).', text)
            self.assertLess(text.index('Millbrook, Breton County, Kansas, USA'),
                            text.index('Millbrook, Breton Co., Kansas, United States'))
            self.assertIn('--keep-spelling', text)
            self.assertEqual(self.registry.read_bytes(), before)

    def _offered(self, name: str, hierarchy: str, *others: str) -> str:
        self.registry.write_text(yaml.safe_dump(
            [{'id': f'l-{n:010d}', 'name': h.split(',')[0], 'hierarchy': h}
             for n, h in enumerate(others)], allow_unicode=True), encoding='utf-8')
        result = confirm.run_confirm_place(self.root, claim_ids=[self.CLAIM], name=name,
                                           hierarchy=hierarchy, dry_run=True)
        self.assertEqual(result['status'], 'other-spelling')
        return result.messages[-1].text

    def test_the_places_own_name_is_never_swapped(self) -> None:
        self._geonames()
        self.assertIn('"New York, New York State, USA"', self._offered(
            'New York', 'New York, New York, USA', 'Easton, New York State, USA',
            'Coleville, New York State, USA').replace("'", '"'))
        self.assertIn('"Breton, Breton County, Kansas, USA"', self._offered(
            'Breton', 'Breton, Breton, Kansas, USA', 'Easton, Breton County, Kansas, USA',
            'Fairview, Breton County, Kansas, USA').replace("'", '"'))

    def test_a_state_under_a_country_of_two_words(self) -> None:
        self._geonames(far=True)
        text = self._offered('Millbrook', 'Millbrook, South Moravia, Czech Republic',
                             'Easton, Jihomoravský kraj, Czech Republic')
        self.assertIn('Millbrook, Jihomoravský kraj, Czech Republic', text)

    def test_a_town_is_not_offered_the_region_of_its_name(self) -> None:
        self._geonames(far=True)
        self.registry.write_text('- id: l-0000000000\n  name: Otago\n'
                                 '  hierarchy: Otago, New Zealand\n', encoding='utf-8')
        self.assertTrue(self._place('Millbrook, Otago Region, New Zealand', dry_run=True).ok)

    def test_a_region_is_not_offered_the_town_with_a_house_in_it(self) -> None:
        self._geonames(far=True)
        self.registry.write_text('- id: l-0000000000\n  name: House\n'
                                 '  hierarchy: House, Nelson, New Zealand\n', encoding='utf-8')
        self.assertTrue(self._place('Farm, Nelson Region, New Zealand', dry_run=True).ok)

    def test_another_unit_of_the_same_name_is_not_offered(self) -> None:
        self._geonames()
        self.registry.write_text('- id: l-0000000000\n  name: Wola\n'
                                 '  hierarchy: Wola, gmina Tykwin, Podlasie, Poland\n', encoding='utf-8')
        self.assertTrue(self._place('Millbrook, parafia Tykwin, Podlasie, Poland', dry_run=True).ok)

    def test_his_own_spelling_stands_when_he_says_so(self) -> None:
        self._geonames()
        result = self._place('Millbrook, Breton Co., Kansas, USA', keep_spelling=True)
        self.assertTrue(result.ok)
        self.assertIn('Millbrook, Breton Co., Kansas, USA', self.registry.read_text(encoding='utf-8'))

    def test_the_archives_spelling_or_no_geonames_data_asks_nothing(self) -> None:
        self.assertTrue(self._place('Millbrook, Breton Co., Kansas, USA', dry_run=True).ok)
        self._geonames()
        self.assertTrue(self._place('Millbrook, Breton County, Kansas, USA').ok)


if __name__ == '__main__':
    unittest.main()
