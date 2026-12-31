"""A place says what it is: `kind:` in places.yaml (SPEC §15).

What the owner gets: each place in his registry can say whether it is a
town, a cemetery, a house or a church, in one word from a fixed list, so
his family site can say "Cemetery, Breton County, Kansas" under the name
and gather his cemeteries together on the Places page. `fha lint` tells
him when a word is not on the list and how to fix it (pick a listed word,
or add his own to fha.yaml). No tool picks a kind: he, or an agent on
his yes, writes it from what the records say about the place.

Expected answers come from the rules (SPEC §15, TOOLING §3 W202, §10, §12),
not from the code's output. The committed example archive is never written.

Run: py -3.14 -m pytest tests/test_place_kinds.py -q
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
import unittest.mock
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


class RegistryWriterTests(unittest.TestCase):
    """Fixes to the places.yaml writers found while reviewing kinds: a note
    on an empty line is kept, and a file saved with a byte-order mark is
    still edited (TOOLING §10)."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / 'archive'
        (self.root / 'places').mkdir(parents=True)
        self.path = self.root / 'places' / 'places.yaml'

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_geocode_filling_an_empty_alt_names_keeps_its_comment(self) -> None:
        # The coordinates line is inserted above alt_names, so the note must
        # be read from the right line before that.
        text = ('- id: l-7c1a9f4e22\n  name: Fairview\n'
                '  alt_names: []   # none found yet\n')
        new, changed = places._apply_geocode_to_yaml(text, 'l-7c1a9f4e22', 39.8, -95.6,
                                                     ['Fair View'])
        self.assertTrue(changed)
        self.assertEqual(new, '- id: l-7c1a9f4e22\n  coords: [39.8, -95.6]\n  name: Fairview\n'
                              '  alt_names: [Fair View]   # none found yet\n')

    def test_places_set_edits_the_first_entry_after_a_byte_order_mark(self) -> None:
        self.path.write_bytes(b'\xef\xbb\xbf- id: l-7c1a9f4e22\n  name: Fairview\n')
        with contextlib.redirect_stdout(io.StringIO()):
            result = places.run_place_set(self.root, 'l-7c1a9f4e22', coords='39.8, -95.6')
        self.assertEqual(result.exit_code, 0, [m.text for m in result.messages])
        self.assertEqual(self.path.read_bytes(),
                         b'\xef\xbb\xbf- id: l-7c1a9f4e22\n  name: Fairview\n'
                         b'  coords: [39.8, -95.6]\n')

    # A byte-order mark before an indented list: editing the first place must
    # not reach into the second place's entry.
    _BOM_INDENTED = (b'\xef\xbb\xbf  - id: l-7c1a9f4e22\n    name: Fairview\n'
                     b'  - id: l-a1b2c3d4e5\n    name: Elmdale\n    coords: [38.0, -94.0]\n')

    def _second_entry_unchanged(self) -> None:
        data = self.path.read_bytes()
        self.assertTrue(data.endswith(b'  - id: l-a1b2c3d4e5\n    name: Elmdale\n'
                                      b'    coords: [38.0, -94.0]\n'), data)

    def test_places_set_on_the_first_indented_entry_leaves_the_second_alone(self) -> None:
        self.path.write_bytes(self._BOM_INDENTED)
        with contextlib.redirect_stdout(io.StringIO()):
            result = places.run_place_set(self.root, 'l-7c1a9f4e22', coords='39.8, -95.6')
        self.assertEqual(result.exit_code, 0, [m.text for m in result.messages])
        self.assertTrue(self.path.read_bytes().startswith(
            b'\xef\xbb\xbf  - id: l-7c1a9f4e22\n    name: Fairview\n    coords: [39.8, -95.6]\n'))
        self._second_entry_unchanged()

    def test_places_note_on_the_first_indented_entry_leaves_the_second_alone(self) -> None:
        self.path.write_bytes(self._BOM_INDENTED)
        with contextlib.redirect_stdout(io.StringIO()):
            places.run_place_note(self.root, 'l-7c1a9f4e22', 'Laid out in 1855.')
        data = self.path.read_bytes()
        self.assertLess(data.index(b'Laid out in 1855.'), data.index(b'l-a1b2c3d4e5'))
        self._second_entry_unchanged()

    def test_geocode_on_the_first_indented_entry_leaves_the_second_alone(self) -> None:
        text = self._BOM_INDENTED.decode('utf-8')
        new, changed = places._apply_geocode_to_yaml(text, 'l-7c1a9f4e22', 39.8, -95.6, [])
        self.assertTrue(changed)
        self.path.write_bytes(new.encode('utf-8'))
        self.assertTrue(new.startswith(chr(0xFEFF) + '  - id: l-7c1a9f4e22\n    coords: [39.8, -95.6]\n'))
        self._second_entry_unchanged()

    def test_confirm_place_into_finds_the_first_entry_after_a_byte_order_mark(self) -> None:
        import confirm
        self.path.write_bytes(self._BOM_INDENTED)
        self.assertTrue(confirm._place_exists(self.root, 'l-7c1a9f4e22'))

    def test_places_note_edits_the_first_entry_after_a_byte_order_mark(self) -> None:
        self.path.write_bytes(b'\xef\xbb\xbf- id: l-7c1a9f4e22\n  name: Fairview\n')
        with contextlib.redirect_stdout(io.StringIO()):
            result = places.run_place_note(self.root, 'l-7c1a9f4e22', 'Laid out in 1855.')
        self.assertEqual(result.exit_code, 0, [m.text for m in result.messages])
        data = self.path.read_bytes()
        self.assertTrue(data.startswith(b'\xef\xbb\xbf- id: l-7c1a9f4e22\n'))
        self.assertIn(b'Laid out in 1855.', data)


FAIRVIEW = 'l-7c1a9f4e22'
CEMETERY = 'l-cem0000000'
CHURCH = 'l-chr0000000'
CAMP = 'l-ccc0000000'
FAMILY_CEMETERY = 'l-fam0000000'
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
                  f'  within: {FAIRVIEW}\n'
                # A public burial ground whose hierarchy names the private
                # house (214 N 5th St, restricted: true) as written text.
                + f'- id: {FAMILY_CEMETERY}\n  name: Family Cemetery\n  kind: cemetery\n'
                  '  hierarchy: Family Cemetery, 214 N 5th St, Fairview, Breton County, '
                  'Kansas, USA\n')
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
            '  status: accepted\n  reviewed: 2026-12-03\n'
            f'- value: Louisa May Hartley tended the Family Cemetery\n  id: c-cem0000004\n'
            f'  type: residence\n  persons:\n    - "[[{LOUISA}|Louisa May Denton]]"\n'
            f'  roles:\n    subject: {LOUISA}\n  date: 1940\n  place: {FAMILY_CEMETERY}\n'
            '  status: accepted\n  reviewed: 2026-12-03\n'))
        import index as index_mod
        out = tmp / 'site'
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            index_mod.build_index(root, {})
            # The kind pills are part of the filter bar, which a short list leaves out.
            with unittest.mock.patch.object(site, '_LIST_BAR_FROM', 0):
                res = site.run_site(root, out)
        assert res['status'] == 'ok', res['messages']
        cls.cemetery_page = (out / 'places' / f'{CEMETERY}.html').read_text(encoding='utf-8')
        cls.fairview_page = (out / 'places' / f'{FAIRVIEW}.html').read_text(encoding='utf-8')
        cls.index_page = (out / 'places.html').read_text(encoding='utf-8')
        cls.camp_page = (out / 'places' / f'{CAMP}.html').read_text(encoding='utf-8')
        cls.family_cemetery_page = (out / 'places' / f'{FAMILY_CEMETERY}.html').read_text(
            encoding='utf-8')
        cls.files_naming_the_house = sorted(
            str(f.relative_to(out)) for f in out.rglob('*')
            if f.suffix in ('.html', '.js', '.json')
            and '214 N 5th St' in f.read_text(encoding='utf-8', errors='replace'))

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    @staticmethod
    def _text(fragment: str) -> str:
        # A link sits inside its sentence, so it adds no space of its own.
        fragment = re.sub(r'</?a\b[^>]*>', '', fragment)
        return ' '.join(re.sub(r'<[^>]+>', ' ', fragment).split())

    def test_the_kind_is_a_plain_line_under_the_name_with_the_places_above(self) -> None:
        m = re.search(r'<h1(?: class="has-symbol")?>(?:<img class="page-symbol[^>]*>)?Fairview Cemetery</h1>\s*<p class="place-kind">(.*?)</p>',
                      self.cemetery_page, re.S)
        self.assertIsNotNone(m)
        self.assertEqual(self._text(m.group(1)), 'Cemetery, Fairview, Breton County')

    def test_a_place_with_no_kind_has_no_kind_line(self) -> None:
        self.assertNotIn('class="place-kind"', self.fairview_page)

    def test_the_index_groups_places_by_kind_with_no_kind_last(self) -> None:
        # The kinds are pills over the Places list (plan W1), most used
        # first; an owner's own word is a pill as written, and the places
        # with no kind come last. Easton (registered for the person page's
        # map) has no kind either.
        m = re.search(r'<div class="fbar-pills"[^>]*data-filter="kind">(.*?)</div>', self.index_page, re.S)
        self.assertIsNotNone(m)
        pills = [self._text(p) for p in re.findall(r'<button[^>]*class="pill"[^>]*>(.*?)</button>',
                                                    m.group(1), re.S)]
        self.assertEqual(pills, ['All 6', 'Cemeteries 2', 'Churches 1', 'CCC Camp 1', 'Other places 2'])
        kinds = {}
        # A place is a row, or a level of the tree when places sit in it.
        for tag, kind, line, rest in re.findall(
                r'<(li|a)\b[^>]*? data-f-kind="([^"]*)"[^>]*? data-line="([^"]*)"[^>]*>(.*?)</\1>',
                self.index_page, re.S):
            kinds.setdefault(kind, []).append(self._text(rest) + ' ' + line)
        self.assertEqual(sorted(kinds), ['_none', 'ccc camp', 'cemetery', 'church'])
        self.assertTrue(any('Fairview Cemetery' in r for r in kinds['cemetery']))
        self.assertTrue(any('Family Cemetery' in r and 'Fairview, Breton County' in r
                            for r in kinds['cemetery']))
        self.assertTrue(any('Grace Church' in r for r in kinds['church']))
        self.assertTrue(any('Breton River Camp' in r for r in kinds['ccc camp']))
        self.assertTrue(any(r.startswith('Fairview') and 'Cemetery' not in r for r in kinds['_none']))
        self.assertTrue(any('Easton' in r for r in kinds['_none']))

    def test_a_private_address_in_a_hierarchy_is_never_named(self) -> None:
        # SPEC §15: a shared build never names a restricted place, even as
        # words in another place's hierarchy.
        self.assertNotIn('214 N 5th St', self.index_page)
        line = re.search(r'<p class="place-kind">(.*?)</p>', self.family_cemetery_page, re.S)
        self.assertIsNotNone(line)
        self.assertEqual(self._text(line.group(1)), 'Cemetery, Fairview, Breton County')
        self.assertNotIn('214 N 5th St', self.family_cemetery_page)
        self.assertEqual(self.files_naming_the_house, [])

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
