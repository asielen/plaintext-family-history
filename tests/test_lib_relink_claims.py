"""
test_lib_relink_claims.py - moving only some of a person's facts to another person.

`_lib.relink_claims_in_source` repoints claims from one person to another. A
merge moves every claim. Taking apart a record that holds two people moves only
the claims the owner named, and a claim he did not name must keep every byte:
one changed by accident is a death on the wrong man's page.
"""

import ast
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import _lib
import confirm

OLD = 'p-bbbbbbbbbb'
NEW = 'p-aaaaaaaaaa'
OTHER = 'p-cccccccccc'
C1, C2, C3, C4 = 'c-1111111111', 'c-2222222222', 'c-3333333333', 'c-4444444444'

FLOW = f'''- id: {C1}
  type: death
  persons: [{OLD}, "[[{OTHER}|Webb, Nancy]]"]  # as the clerk wrote it
  roles: {{deceased: {OLD}}}
  value: Thomas Hartley died
  status: accepted
'''
BLOCK = f'''- id: {C2}
  type: burial
  persons:
    - "[[{OLD}|Hartley, Thomas]]"
    - {OTHER}
  roles:
    deceased:
      - {OLD}
    informant: [{OTHER}]
  value: buried at Fairview
  notes: |
    persons: [{OLD}]
  status: suggested
'''
BY_NAME = f'''- id: {C3}
  type: census
  persons: ["Thomas Hartley", '{OTHER}']
  roles:
    head: 'Thomas Hartley'
  value: farmer
  status: rejected
'''
NOT_HIS = f'''- id: {C4}
  type: residence
  persons: [{OTHER}]
  value: Topeka
  status: accepted
'''
HEAD = f'---\nid: s-eeeeeeeeee\ntitle: Ledger\npeople: [{OLD}]\n---\n\n## Claims\n```yaml\n'
TAIL = f'```\n\n## Notes\n\nAbout [[{OLD}]].\n'


def record(*claims: str) -> str:
    return HEAD + ''.join(claims) + TAIL


class OnlyTheseClaimsTests(unittest.TestCase):

    def relink(self, text: str, **option):
        names = {'thomas hartley': OLD}
        return _lib.relink_claims_in_source(
            text, OLD, NEW, names, _lib._person_token_re(OLD), **option)

    def test_a_flow_list_moves_alone(self) -> None:
        text, edited, both = self.relink(record(FLOW, BLOCK, BY_NAME, NOT_HIS), only={C1})
        self.assertEqual(text, record(FLOW.replace(OLD, NEW), BLOCK, BY_NAME, NOT_HIS))
        self.assertEqual((edited, both), ([C1], []))

    def test_a_block_list_moves_alone(self) -> None:
        # The line quoted in notes: is the record's words and stays.
        moved = BLOCK.replace(OLD, NEW).replace(f'    persons: [{NEW}]', f'    persons: [{OLD}]')
        text, edited, _both = self.relink(record(FLOW, BLOCK, BY_NAME, NOT_HIS), only=[C2.upper()])
        self.assertEqual(text, record(FLOW, moved, BY_NAME, NOT_HIS))
        self.assertEqual(edited, [C2])

    def test_a_quoted_name_moves_alone_and_keeps_its_words(self) -> None:
        pinned = f'"[[{NEW}|Thomas Hartley]]"'
        moved = BY_NAME.replace('"Thomas Hartley"', pinned).replace("'Thomas Hartley'", pinned)
        text, edited, _both = self.relink(record(FLOW, BLOCK, BY_NAME, NOT_HIS), only={C3})
        self.assertEqual(text, record(FLOW, BLOCK, moved, NOT_HIS))
        self.assertEqual(edited, [C3])

    def test_naming_every_claim_is_the_same_as_naming_none(self) -> None:
        text = record(FLOW, BLOCK, BY_NAME, NOT_HIS)
        everything = self.relink(text)
        self.assertEqual(everything[1], [C1, C2, C3])
        self.assertEqual(self.relink(text, only={C1, C2, C3}), everything)

    def test_an_empty_choice_moves_nothing(self) -> None:
        text = record(FLOW, BLOCK)
        self.assertEqual(self.relink(text, only=()), (text, [], []))

    def test_a_named_claim_about_someone_else_is_left_out_of_the_list(self) -> None:
        text = record(FLOW, NOT_HIS)
        self.assertEqual(self.relink(text, only={C4}), (text, [], []))

    def test_a_tie_between_the_two_is_listed_only_when_named(self) -> None:
        tie = (f'- id: {C4}\n  type: relationship\n  persons: [{OLD}, {NEW}]\n'
               '  value: brothers\n  status: accepted\n')
        self.assertEqual(self.relink(record(FLOW, tie), only={C1})[2], [])
        self.assertEqual(self.relink(record(FLOW, tie), only={C4})[2], [C4])

    def test_an_unknown_claim_is_refused_by_name(self) -> None:
        for text in (record(FLOW), record(), '---\nid: s-eeeeeeeeee\n---\n\nNo claims.\n'):
            with self.subTest(text=text), \
                    self.assertRaisesRegex(_lib.ClaimEditRefused, 'c-9999999999'):
                self.relink(text, only={'c-9999999999'})
        with self.assertRaises(_lib.ClaimEditRefused) as caught:
            self.relink(record(FLOW), only={C1, 'c-9999999999'})
        self.assertNotIn(C1, str(caught.exception))

    def test_a_blank_id_is_refused(self) -> None:
        # It would match a claim that has no id, which nobody named.
        text = record(FLOW, BLOCK.replace(f'- id: {C2}\n  type', '- type'))
        for only in ({''}, {'  '}, {C1, ''}):
            with self.subTest(only=only), \
                    self.assertRaisesRegex(_lib.ClaimEditRefused, 'blank'):
                self.relink(text, only=only)

    def test_an_id_two_claims_share_is_refused_by_name(self) -> None:
        text = record(FLOW, BLOCK.replace(C2, C1), BY_NAME)
        with self.assertRaisesRegex(_lib.ClaimEditRefused, f'{C1}.*more than one'):
            self.relink(text, only={C1})
        self.assertEqual(self.relink(text, only={C3})[1], [C3])

    def test_one_id_given_as_plain_text_is_an_error(self) -> None:
        for only in (C1, ''):
            with self.subTest(only=only), self.assertRaisesRegex(TypeError, 'list or set'):
                self.relink(record(FLOW), only=only)

    def test_a_claim_that_borrows_from_a_named_one_is_refused(self) -> None:
        # YAML lets one claim borrow another's lines, so moving the first would
        # move the second, which he did not name.
        text = record(FLOW.replace('- id:', '- &first\n  id:'),
                      f'- <<: *first\n  id: {C4}\n  value: Topeka\n')
        with self.assertRaisesRegex(_lib.ClaimEditRefused, f'would also change {C4}'):
            self.relink(text, only={C1})


class OneSharedCopyTests(unittest.TestCase):

    def test_confirm_uses_the_shared_copy_and_imports_no_tool(self) -> None:
        # A second copy could drift, and the two commands would then move facts differently.
        self.assertIs(confirm.relink_claims_in_source, _lib.relink_claims_in_source)
        tools = {p.stem for p in (ROOT / 'tools').glob('*.py')} - {'_lib'}
        nodes = list(ast.walk(ast.parse((ROOT / 'tools/confirm.py').read_text(encoding='utf-8'))))
        named = {a.name for n in nodes if isinstance(n, ast.Import) for a in n.names}
        named |= {n.module for n in nodes if isinstance(n, ast.ImportFrom)}
        self.assertEqual(named & tools, set())


if __name__ == '__main__':
    unittest.main()
