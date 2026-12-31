"""
test_place_trails.py: a place says which country it is in, and each county is
written one way (TOOLING §10: PL007, PL008, `fha places geocode` from
coordinates, and the spelling check of `fha confirm place`).

Run: py -3.14 -m pytest tests/test_place_trails.py -q   (from the repo root)
"""

import contextlib
import io
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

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

    def _geonames(self) -> None:
        """The data and the cache `fha places geocode` leaves behind."""
        gdir = self.root / '.cache' / 'geonames'
        extra = [LAKE, LAKESIDE]
        base._US_FEATURES.extend(extra)
        try:
            base._write_geonames(gdir)
        finally:
            del base._US_FEATURES[-len(extra):]
        gaz, _notes = places._prepare_gazetteer(
            self.root, [base._row('Fairview', 'Fairview, Kansas, USA'),
                        base._row('Tykwin', 'Tykwin, Poland')],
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
            return answer
        with contextlib.redirect_stderr(io.StringIO()):
            result = places.run_geocode(self.root, {}, offline=True, confirm=yes, **kw)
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
        self.assertIn('fha places geocode --place l-0000000000', message)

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
        self._write([{'hierarchy': 'Moundou, Chad'}, {'hierarchy': 'Atlanta, Georgia'}])
        self.assertEqual(len(self._lint('PL007')), 2)
        gdir = self.root / '.cache' / 'geonames'
        gdir.mkdir(parents=True)
        (gdir / 'countryInfo.txt').write_text(
            'TD\tTCD\t148\tCD\tChad\tNdjamena\nGE\tGEO\t268\tGG\tGeorgia\tTbilisi\n',
            encoding='utf-8')
        # Georgia at the end of a place is the state.
        (message,) = self._lint('PL007')
        self.assertTrue(message.startswith('Atlanta '))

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

    def test_words_that_do_not_fit_the_coordinates_are_left_and_said(self) -> None:
        self._write([{'hierarchy': 'Fairview, Marsh County, Kansas', 'coords': [39.56, -95.12]}])
        result, prompts, out = self._geocode()
        self.assertEqual((result['written'], prompts), (0, []))
        self.assertIn('"Marsh County" in its hierarchy is no name GeoNames has there', out)

    def test_far_from_every_saved_town_nothing_is_guessed(self) -> None:
        self._write([{'name': 'Old Mill', 'coords': [48.85, 2.35]}])
        result, prompts, out = self._geocode()
        self.assertEqual((result['written'], prompts), (0, []))
        self.assertIn('no town within 25 km', out)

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
