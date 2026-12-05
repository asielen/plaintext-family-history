"""A place says what it is: `kind:` in places.yaml (SPEC §15).

What the owner gets: each place in his registry can say whether it is a
town, a cemetery, a house or a church, in one word from a fixed list, so
his family site can say "Cemetery, Breton County, Kansas" under the name
and gather his cemeteries together on the Places page. `fha lint` tells
him when a word is not on the list and how to fix it (pick a listed word,
or add his own to fha.yaml). `fha places suggest-kinds` fills in most of
the kinds for him from the names, shows the list first, asks once, and
never changes a kind he already wrote, or a comment in the file.

Expected answers come from the rules (SPEC §15, TOOLING §3 W202, §10, §12),
not from the code's output. The committed example archive is never written.

Run: py -3.14 -m unittest tests.test_place_kinds -v
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import lint  # noqa: E402
import places  # noqa: E402
from _lib import PLACE_KINDS, load_fha_yaml, place_kind_words  # noqa: E402

_spec = importlib.util.spec_from_file_location('fha_site_place_kinds', ROOT / 'tools' / 'site.py')
site = importlib.util.module_from_spec(_spec)
sys.modules['fha_site_place_kinds'] = site
_spec.loader.exec_module(site)

OWNER_LIST = [
    'country', 'state', 'county', 'township', 'district', 'town', 'neighborhood',
    'address', 'farm', 'cemetery', 'church', 'school', 'hospital', 'institution',
    'military', 'station', 'park', 'business',
]


class TheListTests(unittest.TestCase):
    def test_the_built_in_list_is_the_owners_eighteen_words(self) -> None:
        self.assertEqual(list(PLACE_KINDS), OWNER_LIST)

    def test_fha_yaml_words_add_to_the_list_lowercase_and_once(self) -> None:
        words, warning = place_kind_words({'place_kinds': ['Mill', 'ferry', 'mill', 'Cemetery']})
        self.assertIsNone(warning)
        self.assertEqual(words, OWNER_LIST + ['mill', 'ferry'])

    def test_words_written_without_brackets_are_a_list(self) -> None:
        words, warning = place_kind_words({'place_kinds': 'mill, Ferry'})
        self.assertIsNone(warning)
        self.assertEqual(words, OWNER_LIST + ['mill', 'ferry'])

    def test_a_place_kinds_that_is_not_a_list_is_named_and_the_list_still_counts(self) -> None:
        words, warning = place_kind_words({'place_kinds': {'mill': True}})
        self.assertEqual(words, OWNER_LIST)
        self.assertIn('place_kinds', warning)


class IndexKindTests(unittest.TestCase):
    def test_the_index_keeps_the_kind_lowercase_and_none_when_absent(self) -> None:
        import sqlite3
        import index as index_mod
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'archive'
            (root / 'places').mkdir(parents=True)
            (root / 'fha.yaml').write_text('', encoding='utf-8')
            (root / 'places' / 'places.yaml').write_text(
                '- id: l-a1b2c3d4e5\n  name: Fairview Cemetery\n  kind: " Cemetery "\n'
                '- id: l-b2c3d4e5f6\n  name: Fairview\n'
                '- id: l-c3d4e5f6g7\n  name: Odd\n  kind: [a, b]\n', encoding='utf-8')
            with contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                index_mod.build_index(root, {})
            conn = sqlite3.connect(root / '.cache' / 'index.sqlite')
            try:
                got = dict(conn.execute('SELECT id, kind FROM places'))
            finally:
                conn.close()
        # Kept as written (trimmed) so the site shows the owner's word; the
        # tools fold it only to compare.
        self.assertEqual(got, {'l-a1b2c3d4e5': 'Cemetery', 'l-b2c3d4e5f6': None,
                               'l-c3d4e5f6g7': None})


class LintW202Tests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / 'archive'
        (self.root / 'places').mkdir(parents=True)
        (self.root / 'people').mkdir()
        (self.root / 'sources').mkdir()
        self._config('')

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _config(self, text: str) -> None:
        (self.root / 'fha.yaml').write_text(text, encoding='utf-8')

    def _places(self, *entries: str) -> None:
        (self.root / 'places' / 'places.yaml').write_text(''.join(entries), encoding='utf-8')

    def _w202(self) -> list[str]:
        findings, _registry = lint._run_lint_core(self.root, load_fha_yaml(self.root))
        return [f.message for f in findings if f.code == 'W202']

    def test_an_off_list_word_names_the_place_the_word_and_both_fixes(self) -> None:
        self._places('- id: l-a1b2c3d4e5\n  name: Fairview Cemetery\n  kind: graveyard\n')
        found = self._w202()
        self.assertEqual(len(found), 1, found)
        msg = found[0]
        self.assertIn('l-a1b2c3d4e5', msg)
        self.assertIn('Fairview Cemetery', msg)
        self.assertIn('graveyard', msg)
        self.assertIn('cemetery', msg)            # the listed words are offered
        self.assertIn('place_kinds: [graveyard]', msg)
        self.assertIn('fha.yaml', msg)

    def test_listed_words_in_any_case_and_no_kind_are_fine(self) -> None:
        self._places('- id: l-a1b2c3d4e5\n  name: Fairview Cemetery\n  kind: Cemetery\n',
                     '- id: l-b2c3d4e5f6\n  name: Fairview\n  kind: " town "\n',
                     '- id: l-c3d4e5f6g7\n  name: Somewhere\n',
                     '- id: l-d4e5f6g7h8\n  name: Blank\n  kind:\n')
        self.assertEqual(self._w202(), [])

    def test_a_word_added_in_fha_yaml_is_accepted(self) -> None:
        self._places('- id: l-a1b2c3d4e5\n  name: Hartley Mill\n  kind: mill\n')
        self.assertEqual(len(self._w202()), 1)
        self._config('place_kinds: [Mill, ferry]\n')
        self.assertEqual(self._w202(), [])

    def test_words_written_without_brackets_in_fha_yaml_are_accepted(self) -> None:
        self._places('- id: l-a1b2c3d4e5\n  name: Hartley Mill\n  kind: mill\n'
                     '- id: l-b2c3d4e5f6\n  name: Breton Ferry\n  kind: Ferry\n')
        self._config('place_kinds: mill, ferry\n')
        self.assertEqual(self._w202(), [])

    def test_a_kind_that_is_not_one_word_of_text_is_named(self) -> None:
        self._places('- id: l-a1b2c3d4e5\n  name: Fairview\n  kind: [town, county]\n')
        found = self._w202()
        self.assertEqual(len(found), 1)
        self.assertIn('Fairview', found[0])

    def test_a_place_kinds_that_is_not_a_list_of_words_is_one_finding(self) -> None:
        self._config('place_kinds: 7\n')
        self._places('- id: l-a1b2c3d4e5\n  name: Fairview\n  kind: town\n')
        found = self._w202()
        self.assertEqual(len(found), 1, found)
        self.assertIn('place_kinds', found[0])


class SuggestRuleTests(unittest.TestCase):
    """One example per rule in TOOLING §10."""

    def _kind(self, name, hierarchy=None, within=None):
        hit = places.suggest_place_kind(name, hierarchy, within)
        return hit[0] if hit else None

    def test_name_rules(self) -> None:
        # (name, hierarchy above the name or None, within Fairview?, kind)
        in_town = ', Fairview, Breton County, Kansas, USA'
        town_level = ', Breton County, Kansas, USA'
        cases = [
            ('Fairview Cemetery', None, True, 'cemetery'),
            ('Mount Hope Memorial Park', None, True, 'cemetery'),
            ('Hartley Mausoleum', None, True, 'cemetery'),
            ('Mount Calvary Cemetery', in_town, False, 'cemetery'),
            ('Oak Grove Cemetery', town_level, False, 'cemetery'),   # last word: strong
            ('First Baptist Church', None, True, 'church'),
            ("St. Mary's Chapel", None, True, 'church'),
            ('Fairview High School', None, True, 'school'),
            ('Breton University', town_level, False, 'school'),
            ('Plains College', None, True, 'school'),
            ('Breton Army Camp', None, True, 'military'),
            ('Fort Breton', None, True, None),          # never at the start
            ('Camp Funston', None, True, None),
            # Inside a town too, a word counts only at the end of the name.
            ('College Hill', ', Cincinnati, Hamilton County, Ohio, USA', False, None),
            ('Fort Greene', ', Brooklyn, Kings County, New York, USA', False, None),
            ('Park Slope', ', Brooklyn, Kings County, New York, USA', False, None),
            ('Church Hill', ', Richmond, Henrico County, Virginia, USA', False, None),
            ('Chapel Hill', None, True, None),
            ('Fairview Cemetery Association', None, True, None),
            # Parish: a county only with no county above it.
            ('Orleans Parish', ', Louisiana, USA', False, 'county'),
            ("St. Mary's Parish", ', Breton County, Kansas, USA', False, None),
            ('Holy Trinity Parish', ', Cook County, Illinois, USA', False, None),
            ('Breton County Hospital', town_level, False, 'hospital'),
            ('Elm Grove Sanitarium', None, True, 'hospital'),
            ('Plains Junction Depot', town_level, False, 'station'),
            ('Union Station', ', Kansas City, Jackson County, Missouri, USA', False, 'station'),
            ('Riverside Park', None, True, 'park'),
            ('Hartley Homestead', None, True, 'farm'),
            ('214 N 5th St', None, True, 'address'),
            ('Elm Street', None, True, 'address'),
            ('Church Street', None, True, 'address'),   # a street word at the end wins
            ('School House Road', None, True, 'address'),
            ('Park Avenue', None, True, 'address'),
            ('Sunset Drive', None, True, 'address'),
            ('Washington Township', town_level, False, 'township'),
            ('Fairview Township', town_level, False, 'township'),
            ('Breton County', ', Kansas, USA', False, 'county'),
            ('Breton Co.', ', Kansas, USA', False, 'county'),
            ('St. John the Baptist Parish', ', Louisiana, USA', False, 'county'),
            # A keyword that starts a town's name is part of the name: no guess.
            ('Fort Scott', ', Bourbon County, Kansas, USA', False, None),
            ('Fort Wayne', ', Allen County, Indiana, USA', False, None),
            ('Park City', ', Summit County, Utah, USA', False, None),
            ('Oak Park', ', Cook County, Illinois, USA', False, None),
            ('Chapel Hill', ', Orange County, North Carolina, USA', False, None),
            ('College Station', ', Brazos County, Texas, USA', False, None),
            ('Homestead', ', Miami-Dade County, Florida, USA', False, None),
            ('Camp Hill', ', Cumberland County, Pennsylvania, USA', False, None),
            # "County" or "Co." that does not name a county.
            ('County Road 12', None, True, None),
            ('Smith & Co.', None, True, None),
        ]
        for name, above, within, want in cases:
            with self.subTest(name=name):
                hierarchy = name + above if above else None
                self.assertEqual(
                    self._kind(name, hierarchy, 'l-7c1a9f4e22' if within else None), want)

    def test_hierarchy_depth(self) -> None:
        self.assertEqual(self._kind('USA', 'USA'), 'country')
        self.assertEqual(self._kind('Poland', 'Poland'), 'country')
        # A hierarchy that is only the place's own name says nothing unless
        # that name is a country.
        self.assertIsNone(self._kind('Fairview', 'Fairview'))
        self.assertIsNone(self._kind('Bremen', 'Bremen'))
        self.assertEqual(self._kind('Kansas', 'Kansas, U.S.A.'), 'state')
        self.assertEqual(self._kind('Kansas', 'Kansas, USA'), 'state')
        self.assertEqual(self._kind('Ontario', 'Ontario, Canada'), 'state')
        self.assertEqual(self._kind('Fairview', 'Fairview, Breton County, Kansas, USA'), 'town')
        self.assertEqual(self._kind('Kansas City', 'Kansas City, Jackson County, Missouri, USA'),
                         'town')
        self.assertEqual(self._kind('Wola Mala', 'Wola Mala, Suwalki County, Podlaskie, Poland'),
                         'town')
        # Two parts under a country with no states: a town or a region; no guess.
        self.assertIsNone(self._kind('Bergen', 'Bergen, Norway'))
        self.assertIsNone(self._kind('Dublin', 'Dublin, Ireland'))
        # Under a town (house, part of town, farm): no guess, and never "town".
        self.assertIsNone(self._kind('Oak Hill', 'Oak Hill, Fairview, Breton County, Kansas, USA'))

    def test_the_town_reason_names_what_it_sits_under(self) -> None:
        _kind, reason = places.suggest_place_kind(
            'Fairview', 'Fairview, Breton County, Kansas, USA', None)
        self.assertIn('Breton County', reason)

    def test_town_only_when_nothing_else_says_and_it_sits_under_a_county_or_state(self) -> None:
        # A place inside another with no word in its name could be a house,
        # a school or a farm: no guess.
        self.assertIsNone(self._kind('The Hartley place', None, 'l-7c1a9f4e22'))
        self.assertIsNone(self._kind('Fairview', None))
        self.assertEqual(self._kind('Fairview Cemetery', None, 'l-7c1a9f4e22'), 'cemetery')


REGISTRY = """\
# My places - hand comments stay where they are.
- id: l-7c1a9f4e22
  name: Fairview   # the county seat
  hierarchy: Fairview, Breton County, Kansas, USA
  coords: [39.8, -95.6]

# The cemetery
- id: l-a1b2c3d4e5
  name: Fairview Cemetery
  within: l-7c1a9f4e22
- id: l-b2c3d4e5f6
  name: Breton County Poor Farm
  kind: Institution   # I decided this one
- id: l-c3d4e5f6g7
  name: The Hartley place
  within: l-7c1a9f4e22
- id: l-d4e5f6g7h8
  name: 88 Elm St
  kind:
  within: l-7c1a9f4e22
"""


class SuggestKindsCommandTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / 'archive'
        (self.root / 'places').mkdir(parents=True)
        self.path = self.root / 'places' / 'places.yaml'
        self.path.write_bytes(REGISTRY.encode('utf-8'))

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _run(self, write: bool, answer: bool):
        asked: list[str] = []

        def confirm(prompt: str) -> bool:
            asked.append(prompt)
            return answer
        return places.run_suggest_kinds(self.root, {}, write=write, confirm=confirm), asked

    def test_the_preview_lists_the_suggestions_and_writes_nothing(self) -> None:
        result, asked = self._run(write=False, answer=True)
        self.assertEqual(asked, [])
        self.assertEqual(self.path.read_bytes(), REGISTRY.encode('utf-8'))
        got = {p['place_id']: p['kind'] for p in result['proposals']}
        self.assertEqual(got, {'l-7c1a9f4e22': 'town', 'l-a1b2c3d4e5': 'cemetery',
                               'l-d4e5f6g7h8': 'address'})
        self.assertEqual([u['place_id'] for u in result['unsure']], ['l-c3d4e5f6g7'])
        self.assertEqual(result['has_kind'], 1)
        text = '\n'.join(result['messages'])
        self.assertIn('Fairview Cemetery', text)
        self.assertIn('--write', text)

    def test_no_writes_without_a_yes(self) -> None:
        result, asked = self._run(write=True, answer=False)
        self.assertEqual(len(asked), 1)
        self.assertIn('Fairview Cemetery', asked[0])
        self.assertEqual(self.path.read_bytes(), REGISTRY.encode('utf-8'))
        self.assertEqual(result['written'], 0)

    def test_a_yes_adds_each_kind_keeps_comments_and_never_overwrites(self) -> None:
        result, _asked = self._run(write=True, answer=True)
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(result['written'], 3)
        want = REGISTRY.replace(
            '  name: Fairview   # the county seat\n',
            '  name: Fairview   # the county seat\n  kind: town\n').replace(
            '  name: Fairview Cemetery\n',
            '  name: Fairview Cemetery\n  kind: cemetery\n').replace(
            '  name: 88 Elm St\n  kind:\n',
            '  name: 88 Elm St\n  kind: address\n')
        self.assertEqual(self.path.read_text(encoding='utf-8'), want)
        # The kind he wrote, with its comment, is exactly as it was.
        self.assertIn('  kind: Institution   # I decided this one\n', want)
        # A second run has nothing left to add.
        again, asked = self._run(write=True, answer=True)
        self.assertEqual(again['proposals'], [])
        self.assertEqual(asked, [])
        self.assertEqual(self.path.read_text(encoding='utf-8'), want)

    def test_crlf_line_endings_survive_the_write(self) -> None:
        self.path.write_bytes(REGISTRY.replace('\n', '\r\n').encode('utf-8'))
        self._run(write=True, answer=True)
        data = self.path.read_bytes()
        self.assertNotIn(b'\n', data.replace(b'\r\n', b''))
        self.assertIn(b'  kind: cemetery\r\n', data)

    def test_a_kind_written_while_the_question_was_open_is_kept(self) -> None:
        def confirm(prompt: str) -> bool:
            text = self.path.read_text(encoding='utf-8')
            self.path.write_text(text.replace('  name: Fairview Cemetery\n',
                                              '  name: Fairview Cemetery\n  kind: park\n'),
                                 encoding='utf-8', newline='')
            return True
        result = places.run_suggest_kinds(self.root, {}, write=True, confirm=confirm)
        text = self.path.read_text(encoding='utf-8')
        self.assertIn('  name: Fairview Cemetery\n  kind: park\n', text)
        self.assertNotIn('kind: cemetery', text)
        self.assertEqual(result['written'], 2)
        self.assertIn('Fairview Cemetery', '\n'.join(result['messages']))

    def _write_registry(self, text: str) -> None:
        self.path.write_bytes(text.encode('utf-8'))

    def test_a_comment_on_an_empty_kind_line_is_kept(self) -> None:
        self._write_registry('- id: l-a1b2c3d4e5\n  name: Oak Grove Cemetery\n'
                             '  kind:        # not sure yet - ask Aunt Rose\n'
                             '  within: l-7c1a9f4e22\n')
        self._run(write=True, answer=True)
        self.assertEqual(self.path.read_text(encoding='utf-8'),
                         '- id: l-a1b2c3d4e5\n  name: Oak Grove Cemetery\n'
                         '  kind: cemetery        # not sure yet - ask Aunt Rose\n'
                         '  within: l-7c1a9f4e22\n')

    def test_an_id_on_two_entries_is_never_written(self) -> None:
        reg = ('- id: l-7c1a9f4e22\n  name: Fairview\n'
               '  hierarchy: Fairview, Breton County, Kansas, USA\n'
               '- id: l-b2c3d4e5f6\n  name: Oak Hill\n  within: l-7c1a9f4e22\n'
               '- id: l-b2c3d4e5f6\n  name: Riverside Cemetery\n  within: l-7c1a9f4e22\n')
        self._write_registry(reg)
        result, _asked = self._run(write=True, answer=True)
        text = self.path.read_text(encoding='utf-8')
        self.assertEqual(text, reg.replace('  name: Fairview\n', '  name: Fairview\n  kind: town\n'))
        self.assertEqual([p['place_id'] for p in result['proposals']], ['l-7c1a9f4e22'])
        said = '\n'.join(result['messages'])
        self.assertIn('l-b2c3d4e5f6', said)
        self.assertIn('more than one entry', said)

    def test_an_entry_written_on_one_line_says_why_it_is_left(self) -> None:
        reg = ('- {id: l-a1b2c3d4e5, name: Fairview Cemetery, within: l-7c1a9f4e22}\n'
               '- id: l-7c1a9f4e22\n  name: Fairview\n'
               '  hierarchy: Fairview, Breton County, Kansas, USA\n')
        self._write_registry(reg)
        result, asked = self._run(write=True, answer=True)
        self.assertIn('- {id: l-a1b2c3d4e5, name: Fairview Cemetery, within: l-7c1a9f4e22}\n',
                      self.path.read_text(encoding='utf-8'))
        said = '\n'.join(result['messages'] + asked)
        self.assertNotIn('changed in places.yaml while', said)
        self.assertIn('one line', said)
        self.assertEqual(result['written'], 1)

    def test_the_first_entry_after_a_byte_order_mark_is_written(self) -> None:
        self.path.write_bytes(b'\xef\xbb\xbf- id: l-a1b2c3d4e5\n  name: Fairview Cemetery\n'
                              b'  within: l-7c1a9f4e22\n')
        result, _asked = self._run(write=True, answer=True)
        self.assertEqual(result['written'], 1)
        self.assertEqual(self.path.read_bytes(),
                         b'\xef\xbb\xbf- id: l-a1b2c3d4e5\n  name: Fairview Cemetery\n'
                         b'  kind: cemetery\n  within: l-7c1a9f4e22\n')

    def test_geocode_filling_an_empty_alt_names_keeps_its_comment(self) -> None:
        text = ('- id: l-7c1a9f4e22\n  name: Fairview\n'
                '  alt_names: []   # none found yet\n')
        new, changed = places._apply_geocode_to_yaml(text, 'l-7c1a9f4e22', 39.8, -95.6,
                                                     ['Fair View'])
        self.assertTrue(changed)
        self.assertIn("alt_names: [Fair View]   # none found yet\n", new)


FAIRVIEW = 'l-7c1a9f4e22'
CEMETERY = 'l-cem0000000'
CHURCH = 'l-chr0000000'
CAMP = 'l-ccc0000000'
OBITUARY_1948 = 'sources/newspaper/fairview-gazette-hartley-obituary-1948_s-vme3hhkdm1.md'
LOUISA = 'p-nf819w33dy'


def _add_claims(root: Path, source_rel: str, claim_yaml: str) -> None:
    path = root / source_rel
    text = path.read_text(encoding='utf-8')
    head, sep, tail = text.rpartition('```\n\n## Notes')
    assert sep, f'{source_rel} has no claims block to add to'
    path.write_text(head + '\n' + claim_yaml + sep + tail, encoding='utf-8', newline='')


class SiteKindTests(unittest.TestCase):
    """A shared build of the example archive with a cemetery and a church
    added inside Fairview, Louisa buried at the cemetery and married at the
    church."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        tmp = Path(cls._tmp.name)
        root = tmp / 'archive'
        shutil.copytree(ROOT / 'example-archive', root,
                        ignore=shutil.ignore_patterns('generated', '.cache'))
        reg = root / 'places' / 'places.yaml'
        text = reg.read_text(encoding='utf-8')
        # Fairview with no kind, so the "Other places" group is tested.
        text = text.replace('  name: Fairview\n  kind: town\n', '  name: Fairview\n')
        assert '  kind: town\n' not in text.split('#     - Fair View')[1]
        text = (text.rstrip('\n')
                + f'\n- id: {CEMETERY}\n  name: Fairview Cemetery\n  kind: Cemetery\n'
                  f'  within: {FAIRVIEW}\n'
                + f'- id: {CHURCH}\n  name: Grace Church\n  kind: church\n  within: {FAIRVIEW}\n'
                + f'- id: {CAMP}\n  name: Breton River Camp\n  kind: CCC Camp\n'
                  f'  within: {FAIRVIEW}\n')
        reg.write_text(text, encoding='utf-8', newline='')
        _add_claims(root, OBITUARY_1948, (
            f'- value: Louisa May Hartley buried in Fairview Cemetery\n  id: c-cem0000001\n'
            f'  type: burial\n  persons:\n    - "[[{LOUISA}|Louisa May Denton]]"\n'
            f'  roles:\n    deceased: {LOUISA}\n  date: 1948-03\n  place: {CEMETERY}\n'
            '  status: accepted\n  reviewed: 2026-12-03\n'
            f'- value: Louisa May Hartley remembered at Grace Church\n  id: c-cem0000002\n'
            f'  type: residence\n  persons:\n    - "[[{LOUISA}|Louisa May Denton]]"\n'
            f'  roles:\n    subject: {LOUISA}\n  date: 1948-03\n  place: {CHURCH}\n'
            '  status: accepted\n  reviewed: 2026-12-03\n'
            f'- value: Louisa May Hartley visited the Breton River Camp\n  id: c-cem0000003\n'
            f'  type: residence\n  persons:\n    - "[[{LOUISA}|Louisa May Denton]]"\n'
            f'  roles:\n    subject: {LOUISA}\n  date: 1937\n  place: {CAMP}\n'
            '  status: accepted\n  reviewed: 2026-12-03\n'))
        import index as index_mod
        out = tmp / 'site'
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            index_mod.build_index(root, {})
            res = site.run_site(root, out)
        assert res['status'] == 'ok', res['messages']
        cls.cemetery_page = (out / 'places' / f'{CEMETERY}.html').read_text(encoding='utf-8')
        cls.fairview_page = (out / 'places' / f'{FAIRVIEW}.html').read_text(encoding='utf-8')
        cls.index_page = (out / 'places.html').read_text(encoding='utf-8')
        cls.camp_page = (out / 'places' / f'{CAMP}.html').read_text(encoding='utf-8')

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    @staticmethod
    def _text(fragment: str) -> str:
        return ' '.join(re.sub(r'<[^>]+>', ' ', fragment).split())

    def test_the_kind_is_a_plain_line_under_the_name_with_the_places_above(self) -> None:
        m = re.search(r'<h1>Fairview Cemetery</h1>\s*<p class="place-kind">(.*?)</p>',
                      self.cemetery_page, re.S)
        self.assertIsNotNone(m)
        self.assertEqual(self._text(m.group(1)), 'Cemetery, Fairview, Breton County')

    def test_a_place_with_no_kind_has_no_kind_line(self) -> None:
        self.assertNotIn('class="place-kind"', self.fairview_page)

    def test_the_index_groups_places_by_kind_with_no_kind_last(self) -> None:
        m = re.search(r'<section class="place-kinds".*?</section>', self.index_page, re.S)
        self.assertIsNotNone(m)
        section = m.group(0)
        headings = [self._text(h) for h in re.findall(r'<h3>(.*?)</h3>', section, re.S)]
        # An owner's own word heads its group as written, after the list's words.
        self.assertEqual(headings, ['Cemeteries 1', 'Churches 1', 'CCC Camp 1',
                                    'Other places 1'])
        groups = re.findall(r'<h3>.*?</h3>\s*<ul class="place-kind-list">(.*?)</ul>',
                            section, re.S)
        self.assertIn('Fairview Cemetery', groups[0])
        self.assertIn('Fairview, Breton County', self._text(groups[0]))
        self.assertIn('Grace Church', groups[1])
        self.assertIn('Breton River Camp', groups[2])
        self.assertIn('>Fairview<', groups[3])

    def test_an_owners_own_word_shows_as_written(self) -> None:
        m = re.search(r'<p class="place-kind">(.*?)</p>', self.camp_page, re.S)
        self.assertIsNotNone(m)
        self.assertEqual(self._text(m.group(1)), 'CCC Camp, Fairview, Breton County')

    def test_no_kind_anywhere_means_no_kind_groups(self) -> None:
        builder = site._SiteBuilder.__new__(site._SiteBuilder)
        builder.place_pages = set()
        builder.place_meta = {}
        builder._place_tally = {}
        builder._search_entries = lambda: {'people': [], 'sources': []}
        self.assertEqual(builder._place_kind_groups(), [])


if __name__ == '__main__':
    unittest.main()
