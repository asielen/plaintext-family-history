"""
test_claim_roles.py - `fha claim --role`: saying who is who on a record without
opening the file (SPEC §8.3).

A birth certificate naming a child and her parents only reaches the family tree
once the claim says which is which. These tests hold the command to one
standard above all: what it writes must read exactly as the map a person would
have typed by hand, in the index, in `fha relate` and in the `relationships:`
entries.

Covers:
  * births and relationships minted and accepted with `--role`, against the
    hand-written map;
  * the two people on a marriage are spouses without being asked;
  * `--role` on an existing claim: added, replaced, comments kept, CRLF kept,
    nobody's part dropped unseen;
  * the words: SPEC's list, kin synonyms, a near miss refused, a descriptive
    word kept with a note;
  * a refusal prints the whole command, and that command works when run.
"""

import io
import re
import shlex
import sqlite3
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import claim  # noqa: E402
import index  # noqa: E402
import lint  # noqa: E402
import relate  # noqa: E402
from _lib import EXIT_CLEAN, EXIT_FAILURE, read_record  # noqa: E402

ADA = 'p-aaaaaaaaaa'        # the child
MARGARET = 'p-bbbbbbbbbb'   # her mother
THOMAS = 'p-cccccccccc'     # her father
JOHN = 'p-dddddddddd'       # the informant
SOURCE = 's-gggggggggg'
CID = 'c-1111111111'

_NAMES = {ADA: 'Ada Hartley', MARGARET: 'Margaret Cole', THOMAS: 'Thomas Hartley',
          JOHN: 'John Hartley'}


def _claim(roles: str = '', *, ctype: str = 'birth', people: tuple[str, ...] = (ADA, MARGARET, THOMAS),
           status: str = 'suggested', tail: str = '') -> str:
    return (f'- value: "a {ctype} record"\n  id: {CID}\n  type: {ctype}\n  persons:\n'
            + ''.join(f'    - "[[{p}|{_NAMES[p]}]]"\n' for p in people)
            + roles + f'  status: {status}\n  confidence: high\n{tail}')


class _Archive(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = self.build(Path(tmp.name) / 'one')
        self.source = self.root / f'sources/vital-record/register_{SOURCE}.md'

    def build(self, root: Path, claims: str = '') -> Path:
        for rel, text in {
            'fha.yaml': 'roots:\n  documents: documents\n',
            f'sources/vital-record/register_{SOURCE}.md':
                f'---\nid: {SOURCE}\ntitle: Birth register\nsource_type: vital-record\n---\n\n'
                f'## Claims\n\n```yaml\n{claims}```\n',
            **{f'people/stubs/{n.split()[1].lower()}__{n.split()[0].lower()}_{p}.md':
               f'---\nid: {p}\nname: {n}\nliving: false\ntier: stub\nrelationships: []\n---\n'
               for p, n in _NAMES.items()},
        }.items():
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(text.encode('utf-8'))
        return root

    def holding(self, claims: str) -> None:
        self.build(self.root, claims)

    def run_cli(self, *argv: str) -> tuple[int, str]:
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            code = claim._standalone_main([*argv, '--root', str(self.root)])
        return code, out.getvalue()

    def mint(self, ctype: str, *argv: str) -> tuple[int, str]:
        return self.run_cli('new', '--source', SOURCE, '--type', ctype,
                            '--value', f'a {ctype} record', *argv)

    def only_claim(self, root: Path | None = None) -> dict:
        claims = read_record((root or self.root) / self.source.relative_to(self.root))['claims']
        self.assertEqual(len(claims), 1)
        return claims[0]

    def roles(self) -> dict | None:
        roles = self.only_claim().get('roles')
        return {k: v if isinstance(v, list) else [v] for k, v in roles.items()} if roles else roles

    def ties(self, root: Path) -> list[tuple]:
        index.build_index(root, {})
        conn = sqlite3.connect(root / '.cache' / 'index.sqlite')
        try:
            return sorted(tuple(r) for r in conn.execute(
                'SELECT person_id, rel, other_id FROM relationships'))
        finally:
            conn.close()


class ReadsLikeAHandWrittenMapTests(_Archive):
    """The family tie, `fha relate` and the person records come out the same
    whether the map was typed by hand or by the command."""

    def _assert_same_as(self, by_hand: str) -> None:
        hand = self.build(self.root.parent / 'hand', by_hand)
        # Accepting is what writes the relationships: entries; the hand-made
        # claim is accepted the way it always was.
        accepted = claim.run_claim(hand, claim_id=CID, status='accepted')
        self.assertEqual(accepted.exit_code, EXIT_CLEAN, accepted.messages)
        ours, theirs = self.ties(self.root), self.ties(hand)
        self.assertTrue(ours)
        self.assertEqual(ours, theirs)
        said = [relate.run_relate(root, {}, ADA, THOMAS).data for root in (self.root, hand)]
        self.assertTrue(said[0]['blood'])
        self.assertEqual(said[0], said[1])
        cid = str(self.only_claim()['id'])
        for path in sorted((self.root / 'people').rglob('*.md')):
            twin = hand / path.relative_to(self.root)
            self.assertEqual(path.read_text(encoding='utf-8').replace(cid, CID),
                             twin.read_text(encoding='utf-8'))
            self.assertEqual('relationships: []' in path.read_text(encoding='utf-8'),
                             JOHN in path.name)

    def test_a_birth_recorded_by_command(self) -> None:
        code, said = self.mint('birth', '--role', f'child:{ADA}',
                               '--role', f'parent:{MARGARET},{THOMAS}')
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertEqual(self.roles(), {'child': [ADA], 'parent': [MARGARET, THOMAS]})
        self._assert_same_as(_claim(f'  roles:\n    child: {ADA}\n    parent: [{MARGARET}, {THOMAS}]\n'))

    def test_a_relationship_recorded_by_command(self) -> None:
        code, said = self.mint('relationship', '--role', f'child:{ADA}',
                               '--role', f'parent:{MARGARET},{THOMAS}')
        self.assertEqual(code, EXIT_CLEAN, said)
        self._assert_same_as(_claim(f'  roles:\n    child: {ADA}\n    parent: [{MARGARET}, {THOMAS}]\n',
                                    ctype='relationship'))
        codes = {f.code for f in lint._run_lint_core(self.root, {})[0]}
        self.assertFalse(codes & {'E015', 'E021', 'W126', 'W133', 'W147', 'W159'}, codes)

    def test_an_existing_claim_told_who_is_who(self) -> None:
        self.holding(_claim())
        code, said = self.run_cli(CID, '--role', f'child:{ADA}', '--role',
                                  f'parent:{MARGARET},{THOMAS}', '--status', 'accepted')
        self.assertEqual(code, EXIT_CLEAN, said)
        self._assert_same_as(_claim(f'  roles:\n    child: {ADA}\n    parent: [{MARGARET}, {THOMAS}]\n'))


class CoupleTests(_Archive):
    def test_two_people_on_a_new_marriage_are_spouses_unasked(self) -> None:
        for ctype in ('marriage', 'divorce'):
            with self.subTest(ctype=ctype):
                self.holding('')
                code, said = self.mint(ctype, '--persons', f'{MARGARET},{THOMAS}')
                self.assertEqual(code, EXIT_CLEAN, said)
                self.assertEqual(self.roles(), {'spouse': [MARGARET, THOMAS]})
                self.assertIn('both are recorded as spouses', said)

    def test_accepting_a_marriage_of_two_asks_nothing(self) -> None:
        self.holding(_claim(ctype='marriage', people=(MARGARET, THOMAS)))
        result = claim.run_claim_batch(self.root, claim_ids=[CID], status='accepted')
        self.assertEqual(result.exit_code, EXIT_CLEAN, result.messages)
        self.assertEqual(self.roles(), {'spouse': [MARGARET, THOMAS]})

    def test_half_said_couple_is_completed(self) -> None:
        self.holding(_claim(f'  roles:\n    spouse: {MARGARET}\n', ctype='marriage',
                            people=(MARGARET, THOMAS)))
        code, said = self.run_cli(CID, '--status', 'accepted')
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertEqual(self.roles(), {'spouse': [MARGARET, THOMAS]})

    def test_a_marriage_that_says_otherwise_is_left_as_said(self) -> None:
        roles = f'  roles:\n    spouse: {MARGARET}\n    parent: {THOMAS}\n'
        self.holding(_claim(roles, ctype='marriage', people=(MARGARET, THOMAS)))
        code, said = self.run_cli(CID, '--status', 'accepted')
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertEqual(self.roles(), {'spouse': [MARGARET], 'parent': [THOMAS]})

    def test_three_people_on_a_marriage_are_asked_about(self) -> None:
        code, said = self.mint('marriage', '--persons', f'{MARGARET},{THOMAS},{JOHN}')
        self.assertEqual(code, EXIT_FAILURE)
        self.assertIn(f'--role spouse:{MARGARET},{THOMAS} --role witness:{JOHN}', said)

    def test_an_edit_of_another_field_adds_no_roles(self) -> None:
        self.holding(_claim(ctype='marriage', people=(MARGARET, THOMAS)))
        code, _said = self.run_cli(CID, '--notes', 'Seen on microfilm.')
        self.assertEqual(code, EXIT_CLEAN)
        self.assertIsNone(self.roles())


class EditingTests(_Archive):
    ROLES = (f'  roles:   # read off the scan\n    child: {ADA}  # the baby\n'
             f'    # line 4 of the page\n    parent: [{MARGARET}]\n')

    def test_the_map_is_replaced_and_what_he_wrote_beside_it_stays(self) -> None:
        self.holding(_claim(self.ROLES, tail='  notes: Read twice.\n'))
        before = self.source.read_text(encoding='utf-8')
        code, said = self.run_cli(CID, '--role', f'child:{ADA}', '--role',
                                  f'parent:{MARGARET},{THOMAS}')
        self.assertEqual(code, EXIT_CLEAN, said)
        after = self.source.read_text(encoding='utf-8')
        self.assertEqual(self.roles(), {'child': [ADA], 'parent': [MARGARET, THOMAS]})
        self.assertIn('  roles:  # read off the scan', after)
        self.assertIn('    # line 4 of the page', after)
        self.assertIn(f'child: [{ADA}]  # the baby', after)
        self.assertEqual(before.split('  roles:')[0], after.split('  roles:')[0])
        self.assertTrue(after.endswith(before[before.index('  status:'):]))

    def test_windows_line_endings_and_the_next_claim_survive(self) -> None:
        second = _claim(ctype='occupation', people=(THOMAS,)).replace(CID, 'c-2222222222')
        self.holding(_claim() + '\n' + second)
        self.source.write_bytes(self.source.read_bytes().replace(b'\n', b'\r\n'))
        code, said = self.run_cli(CID, '--role', f'child:{ADA}', '--role',
                                  f'parent:{MARGARET},{THOMAS}', '--confidence', 'medium',
                                  '--anchor', 'line 4')
        self.assertEqual(code, EXIT_CLEAN, said)
        raw = self.source.read_bytes()
        self.assertNotIn(b'\n', raw.replace(b'\r\n', b''))
        self.assertTrue(raw.decode().endswith((second + '```\n').replace('\n', '\r\n')))

    def test_roles_written_last_keeps_the_gap_before_the_next_claim(self) -> None:
        first = _claim().rstrip('\n') + f'\n  roles: {{child: {ADA}}}\n'
        second = _claim(ctype='occupation', people=(THOMAS,)).replace(CID, 'c-2222222222')
        self.holding(first + '\n' + second)
        code, said = self.run_cli(CID, '--role', f'child:{ADA}', '--role', f'parent:{MARGARET}')
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertIn(f'parent: [{MARGARET}]\n\n- value: "a occupation record"',
                      self.source.read_text(encoding='utf-8'))

    def test_someone_given_a_part_joins_the_claim(self) -> None:
        self.holding(_claim(people=(ADA,)))
        code, said = self.run_cli(CID, '--role', f'child:{ADA}', '--role', f'parent:{THOMAS}')
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertIn(f'- "[[{THOMAS}|Thomas Hartley]]"', self.source.read_text(encoding='utf-8'))

    def test_a_part_is_never_dropped_unseen(self) -> None:
        self.holding(_claim(f'  roles:\n    child: {ADA}\n    parent: [{MARGARET}, {THOMAS}]\n'))
        before = self.source.read_bytes()
        code, said = self.run_cli(CID, '--role', f'informant:{THOMAS}')
        self.assertEqual(code, EXIT_FAILURE)
        self.assertEqual(self.source.read_bytes(), before)
        self.assertIn(f'--role informant:{THOMAS} --role child:{ADA} --role parent:{MARGARET}', said)
        # Saying they are not on the record at all is his to decide.
        code, said = self.run_cli(CID, '--persons', f'{THOMAS}', '--role', f'child:{THOMAS}')
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertEqual(self.roles(), {'child': [THOMAS]})

    def test_a_dry_run_writes_nothing(self) -> None:
        self.holding(_claim())
        before = self.source.read_bytes()
        code, said = self.run_cli(CID, '--role', f'child:{ADA}', '--role',
                                  f'parent:{MARGARET},{THOMAS}', '--dry-run')
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertIn(f'+    parent: [{MARGARET}, {THOMAS}]', said)
        self.assertEqual(self.source.read_bytes(), before)

    def test_an_existing_claim_becomes_a_relationship_once_it_says_who(self) -> None:
        self.holding(_claim(ctype='other', people=(ADA, THOMAS)))
        code, _said = self.run_cli(CID, '--type', 'relationship')
        self.assertEqual(code, EXIT_FAILURE)
        code, said = self.run_cli(CID, '--type', 'relationship', '--role', f'child:{ADA}',
                                  '--role', f'parent:{THOMAS}', '--status', 'accepted')
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertIn((ADA, 'parent', THOMAS), self.ties(self.root))

    def test_several_claims_take_no_role(self) -> None:
        self.holding(_claim())
        code, said = self.run_cli(CID, 'c-2222222222', '--role', f'child:{ADA}')
        self.assertEqual(code, EXIT_FAILURE)
        self.assertIn('--role cannot be combined', said)


class WordsTests(_Archive):
    def test_kin_words_are_kept_as_written_and_make_the_tie(self) -> None:
        code, said = self.mint('birth', '--role', f'Daughter:{ADA}', '--role', f'mother:{MARGARET}')
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertEqual(self.roles(), {'daughter': [ADA], 'mother': [MARGARET]})
        self.assertIn((ADA, 'parent', MARGARET), self.ties(self.root))

    def test_a_slip_of_the_key_is_refused_with_the_right_word(self) -> None:
        for slip, right in (('parents', 'parent'), ('parnet', 'parent'), ('children', 'child')):
            with self.subTest(slip=slip):
                code, said = self.mint('birth', '--role', f'{slip}:{ADA}')
                self.assertEqual(code, EXIT_FAILURE)
                self.assertIn(f'--role {right}:', said)
                self.assertFalse(read_record(self.source)['claims'])

    def test_another_word_is_kept_and_said_to_make_no_tie(self) -> None:
        code, said = self.mint('birth', '--role', f'child:{ADA}', '--role', f'godparent:{JOHN}')
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertEqual(self.roles(), {'child': [ADA], 'godparent': [JOHN]})
        self.assertIn('not one of the parts that make a family tie', said)

    def test_what_cannot_be_read_is_refused(self) -> None:
        for bad in (ADA, 'child', 'child:', f':{ADA}', 'child:Ada', f'yes:{ADA}', 'child:p-zzzzzzzzzz'):
            with self.subTest(bad=bad):
                code, _said = self.mint('birth', '--role', bad)
                self.assertNotEqual(code, EXIT_CLEAN)
                self.assertFalse(read_record(self.source)['claims'])

    def test_nobody_is_their_own_parent(self) -> None:
        code, said = self.mint('birth', '--role', f'child:{ADA}', '--role', f'mother:{ADA}')
        self.assertEqual(code, EXIT_FAILURE)
        self.assertIn('their own parent', said)


class RefusalPrintsTheCommandTests(_Archive):
    """The command in a refusal is meant to be pasted, so it is run here."""

    def _paste(self, said: str) -> tuple[int, str]:
        line = said.strip().splitlines()[-1]
        self.assertRegex(line, r'^\s+\S*fha claim ')
        words = shlex.split(re.sub(r'^\s*\S*fha ', '', line))
        self.assertEqual(words.pop(0), 'claim')
        return self.run_cli(*words)

    def test_a_new_birth(self) -> None:
        code, said = self.run_cli('new', '--source', SOURCE, '--type', 'birth', '--value',
                                  'Ada, born to Thomas and Margaret', '--date', '1888-03-02',
                                  '--persons', f'{ADA},{MARGARET},{THOMAS}')
        self.assertEqual(code, EXIT_FAILURE)
        self.assertIn('If the child is Ada Hartley, the parent is Margaret Cole and Thomas Hartley',
                      said)
        code, said = self._paste(said)
        self.assertEqual(code, EXIT_CLEAN, said)
        written = self.only_claim()
        self.assertEqual(written['value'], 'Ada, born to Thomas and Margaret')
        self.assertEqual(str(written['date']), '1888-03-02')
        self.assertEqual(self.roles(), {'child': [ADA], 'parent': [MARGARET, THOMAS]})

    def test_accepting_an_existing_birth(self) -> None:
        self.holding(_claim(f'  roles:\n    informant: {MARGARET}\n'))
        code, said = self.run_cli(CID, '--status', 'accepted')
        self.assertEqual(code, EXIT_FAILURE)
        code, said = self._paste(said)
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertEqual(self.only_claim()['status'], 'accepted')

    def test_a_relationship_naming_one_side(self) -> None:
        code, said = self.mint('relationship', '--role', f'parent:{THOMAS}')
        self.assertEqual(code, EXIT_FAILURE)
        self.assertIn('names a parent and no child', said)
        self.assertIn('--role child:p-…', said)
        self.assertFalse(read_record(self.source)['claims'])

    def test_two_sisters_are_a_whole_tie_and_one_is_not(self) -> None:
        code, said = self.mint('relationship', '--role', f'sibling:{ADA}')
        self.assertEqual(code, EXIT_FAILURE)
        self.assertIn(f'--role sibling:{ADA},p-…', said)
        code, said = self.mint('relationship', '--role', f'sibling:{ADA},{MARGARET}')
        self.assertEqual(code, EXIT_CLEAN, said)


if __name__ == '__main__':
    unittest.main()
