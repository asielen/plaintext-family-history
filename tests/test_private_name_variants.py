"""
test_private_name_variants.py - a name marked private in one field stays
private when another field repeats it unmarked (SPEC §9, §18, §19).

The owner marks a prior name private in one field of a relative's record
(`name_at_birth: {value: Ruth Petrowska, restricted: true}`) and the same text
also sits, unmarked, in `name_variants:`. The private marker wins: the index's
`person_variants` table (which the WikiTree export, the photo index's name
matching, the site's face names and the folder-bracket check all read as
"public names only") must not hold it, exactly as `aliases:` never does
(`_lib.person_alias_mirror`).

A record whose `name:` is itself the text it marks private elsewhere
contradicts itself: every page shows `name:`, so the marker does nothing.
Lint W185 tells the owner, naming both fields.

Fixtures only: real record files, a real `fha index` build.
"""

import contextlib
import io
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import index as index_mod
import lint
import wikitree
import _lib
from _lib import load_fha_yaml

RUTH = 'p-aaaaaaaaa1'
WALTER = 'p-aaaaaaaaa2'


def _person(pid: str, name: str, extra: str = '', body: str = '') -> str:
    return (f'---\nid: {pid}\nname: {name}\nsex: F\nliving: false\ntier: curated\n'
            f'{extra}---\n\n# {name}\n\n## Biography\n\n{body or "x"}\n')


def _archive(tc: unittest.TestCase, ruth_names: str, ruth_name: str = 'Ruth Cole',
             walter_bio: str = 'He married Ruth Petrowska [[p-aaaaaaaaa1]] in 1920.') -> Path:
    tmp = tempfile.TemporaryDirectory()
    tc.addCleanup(tmp.cleanup)
    root = Path(tmp.name)

    def w(rel: str, text: str) -> None:
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding='utf-8')
    w('fha.yaml', 'roots:\n  documents: documents\n')
    w(f'people/cole__ruth_{RUTH}.md',
      _person(RUTH, ruth_name, ruth_names + 'external_ids:\n  wikitree: Cole-12\n'))
    w(f'people/cole__walter_{WALTER}.md',
      _person(WALTER, 'Walter Cole', body=walter_bio).replace('sex: F', 'sex: M'))
    return root


def _index(root: Path) -> None:
    with contextlib.redirect_stdout(io.StringIO()):
        index_mod.build_index(root, load_fha_yaml(root))


def _variants(root: Path, pid: str) -> list[str]:
    conn = sqlite3.connect(str(root / '.cache' / 'index.sqlite'))
    try:
        return [r[0] for r in conn.execute(
            'SELECT variant FROM person_variants WHERE person_id = ?', (pid,))]
    finally:
        conn.close()


DUAL = ('name_at_birth: {value: Ruth Petrowska, restricted: true}\n'
        'name_variants:\n  - Ruth Petrowska\n  - Ruthie Cole\n')


class PublicVariantsHelperTests(unittest.TestCase):
    """`_lib.person_public_variants`: the one rule the index and lint share."""

    def test_a_private_mark_in_any_name_field_wins(self) -> None:
        for field in ('name_at_birth', 'married_name', 'also_known_as', 'name_variants'):
            meta = {field: [{'value': 'Ruth Petrowska', 'restricted': 'true'}],
                    'name_variants': ['Ruth Petrowska', 'Ruthie Cole']}
            if field == 'name_variants':
                meta['name_variants'] = meta['name_variants'] + [
                    {'value': 'Ruth Petrowska', 'restricted': 'true'}]
            self.assertEqual(_lib.person_public_variants(meta), ['Ruthie Cole'], field)

    def test_the_match_ignores_case_and_outer_spaces(self) -> None:
        meta = {'name_at_birth': {'value': 'Ruth Petrowska', 'restricted': 'by-request'},
                'name_variants': ['ruth petrowska ', 'Ruthie Cole']}
        self.assertEqual(_lib.person_public_variants(meta), ['Ruthie Cole'])

    def test_a_pasted_accent_or_a_doubled_space_is_the_same_name(self) -> None:
        # Text pasted from a Mac or a PDF can store the accent as a separate
        # mark; a hand-typed copy can carry two spaces. Same name either way.
        for copy in ('Zoe\u0308 Petrowska', 'Zo\u00eb  Petrowska'):
            meta = {'name_at_birth': {'value': 'Zo\u00eb Petrowska', 'restricted': 'true'},
                    'name_variants': [copy, 'Zoe Cole']}
            self.assertEqual(_lib.person_public_variants(meta), ['Zoe Cole'], repr(copy))

    def test_with_nothing_private_every_public_variant_stays(self) -> None:
        meta = {'name_at_birth': 'Ruth Petrowska',
                'name_variants': ['Ruth Petrowska', {'value': 'R. Cole', 'restricted': 'false'}]}
        self.assertEqual(_lib.person_public_variants(meta), ['Ruth Petrowska', 'R. Cole'])


class IndexLeavesThePrivateNameOutTests(unittest.TestCase):

    def test_person_variants_holds_no_private_name(self) -> None:
        root = _archive(self, DUAL)
        _index(root)
        self.assertEqual(_variants(root, RUTH), ['Ruthie Cole'])

    def test_the_private_name_still_resolves_inside_the_archive(self) -> None:
        # SPEC §18: a restricted name keeps resolving internally.
        root = _archive(self, DUAL)
        _index(root)
        conn = sqlite3.connect(str(root / '.cache' / 'index.sqlite'))
        try:
            hits = {r[0] for r in conn.execute(
                "SELECT canonical_id FROM aliases WHERE alias = 'ruth petrowska'")}
        finally:
            conn.close()
        self.assertEqual(hits, {RUTH})


class WikitreeTests(unittest.TestCase):

    def test_her_wikitree_link_never_carries_the_private_name(self) -> None:
        # "Ruth Petrowska [[p-…]]" in her husband's biography: the export folds
        # a name it takes for hers into her WikiTree link. A private name must
        # not become the text of her own profile link.
        root = _archive(self, DUAL)
        _index(root)
        res = wikitree.run_wikitree(root, WALTER)
        self.assertEqual(res['status'], 'ok', res['messages'])
        self.assertNotIn('[[Cole-12|Ruth Petrowska]]', res['text'])
        self.assertIn('[[Cole-12|Ruth Cole]]', res['text'])

    def test_a_pasted_copy_of_the_private_name_is_not_her_link_text(self) -> None:
        names = ('name_at_birth: {value: "Zo\u00eb Petrowska", restricted: true}\n'
                 'name_variants:\n  - "Zoe\u0308 Petrowska"\n')
        root = _archive(self, names,
                        walter_bio='He married Zoe\u0308 Petrowska [[p-aaaaaaaaa1]] in 1920.')
        _index(root)
        self.assertEqual(_variants(root, RUTH), [])
        res = wikitree.run_wikitree(root, WALTER)
        self.assertNotIn('|Zoe\u0308 Petrowska]]', res['text'])

    def test_a_public_variant_still_folds_into_her_link(self) -> None:
        root = _archive(self, DUAL, walter_bio='He married Ruthie Cole [[p-aaaaaaaaa1]] in 1920.')
        _index(root)
        res = wikitree.run_wikitree(root, WALTER)
        self.assertIn('[[Cole-12|Ruthie Cole]]', res['text'])
        self.assertNotIn('Ruthie Cole [[', res['text'])


class LintW185Tests(unittest.TestCase):
    """`name:` is the same text the record marks private in another field."""

    def _w185(self, root: Path) -> list:
        findings, _ = lint._run_lint_core(root, load_fha_yaml(root))
        return [f for f in findings if f.code == 'W185']

    def test_name_equal_to_a_private_name_is_reported_naming_both_fields(self) -> None:
        root = _archive(self, 'name_at_birth: {value: Ruth Petrowska, restricted: true}\n',
                        ruth_name='Ruth Petrowska')
        found = self._w185(root)
        self.assertEqual(len(found), 1)
        self.assertIn(f'cole__ruth_{RUTH}.md', str(found[0].path))
        self.assertIn('name:', found[0].message)
        self.assertIn('name_at_birth:', found[0].message)
        self.assertIn(f'fha person rename {RUTH}', found[0].message)

    def test_case_differences_still_count(self) -> None:
        root = _archive(self, 'name_variants:\n  - {value: RUTH PETROWSKA, restricted: true}\n',
                        ruth_name='Ruth Petrowska')
        found = self._w185(root)
        self.assertEqual(len(found), 1)
        self.assertIn('name_variants:', found[0].message)

    def test_a_doubled_space_or_pasted_accent_still_counts(self) -> None:
        for name, stored in (('Ruth  Petrowska', 'Ruth Petrowska'),
                             ('Zoe\u0308 Petrowska', 'Zo\u00eb Petrowska')):
            root = _archive(self, f'name_at_birth: {{value: "{stored}", restricted: true}}\n',
                            ruth_name=f'"{name}"')
            self.assertEqual(len(self._w185(root)), 1, repr(name))

    def test_a_different_private_name_is_not_reported(self) -> None:
        root = _archive(self, DUAL)
        self.assertEqual(self._w185(root), [])

    def test_a_merged_record_is_not_reported(self) -> None:
        # A tombstone shows its survivor everywhere, never its own name:.
        root = _archive(self, 'name_at_birth: {value: Ruth Petrowska, restricted: true}\n'
                        f'status: merged\nmerged_into: {WALTER}\n',
                        ruth_name='Ruth Petrowska')
        self.assertEqual(self._w185(root), [])


if __name__ == '__main__':
    unittest.main()
