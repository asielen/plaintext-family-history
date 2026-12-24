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
  * unless the archive already says they are parent and child, or brother and
    sister: then he is asked, with the likely command;
  * `--role` on an existing claim: added, replaced, comments kept, CRLF kept,
    nobody's part dropped unseen;
  * when somebody would be left with no part, the correction is printed, and no
    printed command marries three people or gives one birth two children;
  * every command a refusal prints runs, and does to the parts exactly what the
    line above it says, over every small claim and every small `--role`;
  * the summary names people, so two swapped parts are seen;
  * the words: SPEC's list, kin synonyms, a near miss refused, a descriptive
    word kept with a note;
  * a refusal prints the whole command, and that command works when run.

Run: py -3.14 -m pytest tests/test_claim_roles.py -q
"""

import io
import itertools
import os
import re
import shlex
import sqlite3
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import _lib  # noqa: E402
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
                self.assertIn('Margaret Cole (p-bbbbbbbbbb) and Thomas Hartley (p-cccccccccc) are '
                              'both recorded as spouses', said)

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

    def test_the_word_he_wrote_for_one_of_them_stays(self) -> None:
        self.holding(_claim(f'  roles:\n    husband: {THOMAS}\n', ctype='marriage',
                            people=(MARGARET, THOMAS)))
        code, said = self.run_cli(CID, '--status', 'accepted')
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertEqual(self.roles(), {'husband': [THOMAS], 'spouse': [MARGARET]})
        self.assertIn((MARGARET, 'spouse', THOMAS), self.ties(self.root))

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


class AlreadyKinTests(_Archive):
    """A marriage record naming the bride and her father, the groom not in the
    archive yet: the two are never made a couple without being asked."""

    PARENT_CID = 'c-2222222222'

    def _known(self, roles: str, people: tuple[str, ...], *, ctype: str = 'birth',
               subtype: str = '', then: str = '') -> None:
        """An archive that has accepted what `roles` says on another record,
        with a current index."""
        self.holding(then)
        first = _claim(subtype + roles, ctype=ctype, people=people, status='accepted')
        self._other_record(first)
        index.build_index(self.root, {})

    def _other_record(self, claims: str) -> None:
        other = self.source.with_name('family-bible_s-hhhhhhhhhh.md')
        other.write_text(self.source.read_text(encoding='utf-8').split('```yaml')[0].replace(
            SOURCE, 's-hhhhhhhhhh') + '```yaml\n' + claims.replace(CID, self.PARENT_CID) + '```\n',
            encoding='utf-8', newline='\n')

    def _marry(self, a: str, b: str, *more: str) -> tuple[int, str]:
        return self.mint('marriage', '--persons', f'{a},{b}', *more)

    def _paste(self, said: str) -> tuple[int, str]:
        line = next(ln for ln in said.splitlines() if re.match(r'^\s+\S*fha claim ', ln))
        return self.run_cli(*shlex.split(re.sub(r'^\s*\S*fha claim ', '', line)))

    def _marriage(self) -> dict | None:
        found = [c for c in read_record(self.source)['claims'] if c['type'] == 'marriage']
        return found[0] if found else None

    PARENTAGE = f'  roles:\n    child: {ADA}\n    parent: {THOMAS}\n'

    def test_a_bride_and_her_father_are_asked_about(self) -> None:
        for subtype in ('', '  subtype: adoptive\n', '  subtype: step\n'):
            for pair in ((ADA, THOMAS), (THOMAS, ADA)):
                with self.subTest(subtype=subtype, pair=pair):
                    self._known(self.PARENTAGE, (ADA, THOMAS), ctype='relationship', subtype=subtype)
                    code, said = self._marry(*pair)
                    self.assertEqual(code, EXIT_FAILURE, said)
                    self.assertIsNone(self._marriage())
                    self.assertIn('Thomas Hartley (p-cccccccccc) is recorded as a parent of '
                                  'Ada Hartley (p-aaaaaaaaaa)', said)
                    self.assertIn(self.PARENT_CID, said)
                    code, said = self._paste(said)
                    self.assertEqual(code, EXIT_CLEAN, said)
                    self.assertEqual(self._marriage()['roles'],
                                     {'spouse': [ADA], 'parent': [THOMAS]})
                    self.assertNotIn((ADA, 'spouse', THOMAS), self.ties(self.root))

    def test_a_brother_and_sister_are_asked_about(self) -> None:
        self._known(f'  roles:\n    child: [{ADA}, {JOHN}]\n    parent: {THOMAS}\n',
                    (ADA, JOHN, THOMAS), ctype='relationship')
        code, said = self._marry(ADA, JOHN)
        self.assertEqual(code, EXIT_FAILURE, said)
        self.assertIn('are both recorded as children of Thomas Hartley (p-cccccccccc)', said)
        code, said = self._paste(said)
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertEqual(self._marriage()['roles'], {'spouse': [ADA], 'witness': [JOHN]})

    def test_a_claim_that_calls_them_sisters_counts(self) -> None:
        self._known(f'  roles:\n    sibling: [{ADA}, {MARGARET}]\n', (ADA, MARGARET),
                    ctype='relationship')
        code, said = self._marry(ADA, MARGARET)
        self.assertEqual(code, EXIT_FAILURE, said)
        self.assertIn(f'{self.PARENT_CID} records', said)

    def test_accepting_one_already_written_asks_too(self) -> None:
        self._known(self.PARENTAGE, (ADA, THOMAS), ctype='relationship',
                    then=_claim(ctype='marriage', people=(ADA, THOMAS)))
        before = self.source.read_bytes()
        for argv in ((CID, '--status', 'accepted'), (CID, self.PARENT_CID, '--status', 'accepted',
                                                     '--reviewed', '2026-01-01')):
            with self.subTest(argv=argv):
                code, said = self.run_cli(*argv)
                self.assertEqual(code, EXIT_FAILURE, said)
                self.assertIn('is recorded as a parent of', said)
                self.assertEqual(self.source.read_bytes(), before)
        code, said = self._paste(said)
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertEqual(self._marriage()['status'], 'accepted')

    def test_the_same_record_calling_him_her_father_is_enough(self) -> None:
        # Neither claim is accepted yet, and there is no index to ask.
        parentage = _claim(self.PARENTAGE, ctype='relationship', people=(ADA, THOMAS)).replace(
            CID, self.PARENT_CID)
        marriage = _claim(ctype='marriage', people=(ADA, THOMAS))
        for claims, argv in ((parentage + marriage, (CID,)), (marriage + parentage, (CID,)),
                             (marriage + parentage, (CID, self.PARENT_CID))):
            with self.subTest(argv=argv):
                self.holding(claims)
                before = self.source.read_bytes()
                code, said = self.run_cli(*argv, '--status', 'accepted')
                self.assertEqual(code, EXIT_FAILURE, said)
                self.assertIn('is recorded as a parent of', said)
                self.assertEqual(self.source.read_bytes(), before)
        # A claim he has since rejected says nothing.
        self.holding(marriage + parentage.replace('status: suggested', 'status: rejected'))
        code, said = self.run_cli(CID, '--status', 'accepted')
        self.assertEqual(code, EXIT_CLEAN, said)

    def test_two_records_accepted_in_one_command(self) -> None:
        self.holding(_claim(ctype='marriage', people=(ADA, THOMAS)))
        self._other_record(_claim(self.PARENTAGE, ctype='relationship', people=(ADA, THOMAS)))
        code, said = self.run_cli(CID, self.PARENT_CID, '--status', 'accepted')
        self.assertEqual(code, EXIT_FAILURE, said)
        self.assertIn('is recorded as a parent of', said)

    def test_the_one_already_called_a_spouse_is_the_one_who_married(self) -> None:
        # Thomas marries again and his daughter signs as a witness.
        half = _claim(f'  roles:\n    husband: {THOMAS}\n', ctype='marriage', people=(ADA, THOMAS))
        self._known(self.PARENTAGE, (ADA, THOMAS), ctype='relationship', then=half)
        code, said = self.run_cli(CID, '--status', 'accepted')
        self.assertEqual(code, EXIT_FAILURE, said)
        code, said = self._paste(said)
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertEqual(self._marriage()['roles'], {'husband': [THOMAS], 'witness': [ADA]})

    def test_saying_they_married_is_enough(self) -> None:
        self._known(self.PARENTAGE, (ADA, THOMAS), ctype='relationship')
        code, said = self.mint('marriage', '--role', f'spouse:{ADA},{THOMAS}')
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertEqual(self._marriage()['roles'], {'spouse': [ADA, THOMAS]})

    def test_a_marriage_that_never_happened_asks_nothing(self) -> None:
        self._known(self.PARENTAGE, (ADA, THOMAS), ctype='relationship')
        code, said = self._marry(ADA, THOMAS, '--negated')
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertNotIn('recorded as spouses', said)
        self.assertIn('there was NO MARRIAGE', said)

    def test_step_brother_and_sister_are_a_couple_like_any_other(self) -> None:
        self._known(f'  roles:\n    child: [{ADA}, {JOHN}]\n    parent: {THOMAS}\n',
                    (ADA, JOHN, THOMAS), ctype='relationship', subtype='  subtype: step\n')
        code, said = self._marry(ADA, JOHN)
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertNotIn('could not be checked', said)

    def test_with_no_index_or_an_old_one_he_is_told_it_was_not_checked(self) -> None:
        for how in ('none', 'old'):
            with self.subTest(how=how):
                self._known(self.PARENTAGE, (ADA, THOMAS), ctype='relationship')
                db = self.root / '.cache' / 'index.sqlite'
                if how == 'none':
                    db.unlink()
                else:
                    os.utime(db, (1, 1))
                pair = (ADA, THOMAS) if how == 'none' else (MARGARET, THOMAS)
                code, said = self._marry(*pair)
                self.assertEqual(code, EXIT_CLEAN, said)
                self.assertIn(f'{_NAMES[pair[0]]} ({pair[0]}) and Thomas Hartley ({THOMAS}) are '
                              'both recorded as spouses', said)
                self.assertIn('could not be checked', said)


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
        self.assertIn(f'--role child:{ADA} --role parent:{MARGARET},{THOMAS} '
                      f'--role informant:{THOMAS}', said)
        # Saying they are not on the record at all is his to decide.
        code, said = self.run_cli(CID, '--persons', f'{THOMAS}', '--role', f'child:{THOMAS}')
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertEqual(self.roles(), {'child': [THOMAS]})

    def _parts_offered(self, *roles: str) -> dict[str, list[str]]:
        """Type `--role` for each of `roles`, be refused, and run the command
        the refusal prints; the parts then on the claim."""
        code, said = self.run_cli(CID, *(w for r in roles for w in ('--role', r)))
        self.assertEqual(code, EXIT_FAILURE, said)
        line = next(ln for ln in said.splitlines() if re.match(r'^\s+\S*fha claim ', ln))
        code, said = self.run_cli(*shlex.split(re.sub(r'^\s*\S*fha claim ', '', line)))
        self.assertEqual(code, EXIT_CLEAN, said)
        return self.roles()

    def test_the_command_that_keeps_them_keeps_every_part(self) -> None:
        birth = _claim(f'  roles:\n    child: {ADA}\n    parent: [{MARGARET}, {THOMAS}]\n')
        self.holding(birth)
        self.assertEqual(self._parts_offered(f'informant:{MARGARET}'), {
            'child': [ADA], 'parent': [MARGARET, THOMAS], 'informant': [MARGARET]})
        # A new part the old one cannot stand beside takes its place.
        self.holding(birth)
        self.assertEqual(self._parts_offered(f'child:{MARGARET}'),
                         {'child': [MARGARET], 'parent': [THOMAS]})
        # The same part under another word is one part.
        self.holding(_claim(f'  roles:\n    child: {ADA}\n    mother: {MARGARET}\n',
                            people=(ADA, MARGARET)))
        self.assertEqual(self._parts_offered(f'parent:{MARGARET}'),
                         {'child': [ADA], 'parent': [MARGARET]})

    def test_a_father_first_read_as_the_groom_stops_being_one(self) -> None:
        couple = _claim(f'  roles:\n    spouse: [{ADA}, {THOMAS}]\n', ctype='marriage',
                        people=(ADA, THOMAS))
        for part in ('parent', 'witness'):
            with self.subTest(part=part):
                self.holding(couple)
                self.assertEqual(self._parts_offered(f'{part}:{THOMAS}'),
                                 {'spouse': [ADA], part: [THOMAS]})
        self.holding(couple)    # the groom may well have given the information
        self.assertEqual(self._parts_offered(f'informant:{THOMAS}'),
                         {'spouse': [ADA, THOMAS], 'informant': [THOMAS]})

    def test_a_part_taken_away_from_someone_who_stays_is_said(self) -> None:
        self.holding(_claim(f'  roles:\n    child: {ADA}\n    parent: [{MARGARET}, {THOMAS}]\n'))
        for dry in (('--dry-run',), ()):
            code, said = self.run_cli(CID, '--role', f'child:{ADA}', '--role', f'parent:{THOMAS}',
                                      '--role', f'informant:{MARGARET}', *dry)
            self.assertEqual(code, EXIT_CLEAN, said)
            self.assertIn(f'Margaret Cole ({MARGARET}) was parent, now informant', said)
            self.assertNotIn(f'Thomas Hartley ({THOMAS}) was', said)

    def test_a_name_with_a_part_is_never_dropped(self) -> None:
        roles = f'  roles:\n    child: {ADA}\n    parent: ["[[Grandpa Smith]]"]\n'
        self.holding(_claim(roles, people=(ADA,)))
        before = self.source.read_bytes()
        code, said = self.run_cli(CID, '--role', f'child:{ADA}', '--role', f'parent:{MARGARET}')
        self.assertEqual(code, EXIT_FAILURE, said)
        self.assertIn('Grandpa Smith', said)
        self.assertIn('--persons', said)
        self.assertEqual(self.source.read_bytes(), before)
        code, said = self.run_cli(CID, '--persons', f'{ADA},{MARGARET}', '--role', f'child:{ADA}',
                                  '--role', f'parent:{MARGARET}')
        self.assertEqual(code, EXIT_CLEAN, said)

    def test_comments_between_the_people_stay(self) -> None:
        text = _claim().replace(f'    - "[[{MARGARET}|', f'    # the next two signed\n    - "[[{MARGARET}|')
        self.holding(text)
        code, said = self.run_cli(CID, '--role', f'child:{ADA}', '--role',
                                  f'parent:{MARGARET},{THOMAS}', '--role', f'informant:{JOHN}')
        self.assertEqual(code, EXIT_CLEAN, said)
        after = self.source.read_text(encoding='utf-8')
        self.assertIn(f'    # the next two signed\n    - "[[{MARGARET}|Margaret Cole]]"\n', after)
        self.assertIn(f'- "[[{JOHN}|John Hartley]]"', after)

    def test_the_comment_on_the_persons_line_stays(self) -> None:
        listed = f'  persons:   # as they stand in the register\n    - "[[{ADA}|Ada Hartley]]"\n'
        flow = f'  persons: ["[[{ADA}]]", "[[{MARGARET}]]"]   # as they stand in the register\n'
        for text in (_claim(people=(ADA, MARGARET)).replace(
                         f'  persons:\n    - "[[{ADA}|Ada Hartley]]"\n', listed),
                     re.sub(r'  persons:\n(    - .*\n)+', lambda _m: flow, _claim())):
            for argv in (('--persons', f'{ADA},{THOMAS}'),
                         ('--role', f'child:{ADA}', '--role', f'parent:{MARGARET},{THOMAS}')):
                with self.subTest(text=text.splitlines()[3], argv=argv):
                    self.holding(text)
                    self.assertIn('# as they stand', self.source.read_text(encoding='utf-8'))
                    code, said = self.run_cli(CID, *argv)
                    self.assertEqual(code, EXIT_CLEAN, said)
                    self.assertIn('  persons:  # as they stand in the register\n    - ',
                                  self.source.read_text(encoding='utf-8'))

    def test_the_comment_beside_someone_listed_by_name_stays_with_them(self) -> None:
        text = _claim().replace(f'    - "[[{ADA}|Ada Hartley]]"\n',
                                '    # line 4\n    - "[[Ada Hartley]]"  # the baby\n')
        self.holding(text)
        code, said = self.run_cli(CID, '--persons', f'{ADA},{MARGARET}')
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertIn(f'  persons:\n    # line 4\n    - "[[{ADA}|Ada Hartley]]"  # the baby\n'
                      f'    - "[[{MARGARET}|Margaret Cole]]"\n',
                      self.source.read_text(encoding='utf-8'))
        self.assertNotIn('went too', said)
        self.assertNotIn('Ada Hartley', said.split('taken off:')[1])
        # Taken off, she is named and so is what went with her.
        self.holding(text)
        code, said = self.run_cli(CID, '--persons', f'{JOHN},{MARGARET}')
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertIn(f'taken off: Ada Hartley ({ADA}), Thomas Hartley ({THOMAS})', said)
        self.assertIn('the comment by Ada Hartley went too: # the baby', said)

    def test_lists_whose_dashes_stand_level_with_their_key(self) -> None:
        text = (f'- value: "a birth"\n  id: {CID}\n  type: birth\n  persons:\n'
                f'  - "[[{ADA}|Ada Hartley]]"  # the baby\n  # her mother\n'
                f'  - "[[{MARGARET}|Margaret Cole]]"\n  # what each was\n  roles:\n'
                f'    child:\n    - {ADA}\n    parent:\n    - {MARGARET}\n  # not checked yet\n'
                '  status: suggested\n  confidence: high\n')
        self.holding(text)
        code, said = self.run_cli(CID, '--role', f'child:{ADA}', '--role',
                                  f'parent:{MARGARET},{THOMAS}')
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertIn(
            f'  persons:\n    - "[[{ADA}|Ada Hartley]]"  # the baby\n    # her mother\n'
            f'    - "[[{MARGARET}|Margaret Cole]]"\n    - "[[{THOMAS}|Thomas Hartley]]"\n'
            f'  # what each was\n  roles:\n    child: [{ADA}]\n    parent: [{MARGARET}, {THOMAS}]\n'
            '  # not checked yet\n  status: suggested\n', self.source.read_text(encoding='utf-8'))

    def test_a_comment_beside_someone_taken_off_is_shown(self) -> None:
        text = _claim().replace('|Margaret Cole]]"\n', '|Margaret Cole]]"  # her X mark\n')
        self.holding(text)
        code, said = self.run_cli(CID, '--persons', f'{ADA},{THOMAS}')
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertIn('# her X mark', said)
        self.assertIn(f'taken off: Margaret Cole ({MARGARET})', said)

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


class WhoIsLeftOutTests(_Archive):
    """`--role` replaces the whole map, so typing part of it is refused. What
    is printed then is the correction he most likely meant, whole, or one for
    each person who could be the wrong one."""

    # What the claim says now, by the event: (who is listed, its parts).
    WEDDING = ('marriage', (MARGARET, THOMAS), {'spouse': [MARGARET, THOMAS]})
    BIRTH = ('birth', (ADA, MARGARET, THOMAS), {'child': [ADA], 'parent': [MARGARET, THOMAS]})
    HALF_BIRTH = ('birth', (ADA, MARGARET), {'child': [ADA], 'parent': [MARGARET]})

    def _written(self, ctype: str, people: tuple[str, ...], roles: dict, **more: str) -> str:
        """Put this claim in the source; the text of the source file."""
        self.holding(_claim('  roles:\n' + ''.join(
            f'    {word}: [{", ".join(ids)}]\n' for word, ids in roles.items()),
            ctype=ctype, people=people, **more))
        return self.source.read_text(encoding='utf-8')

    def _printed(self, said: str) -> list[list[str]]:
        """Every command a refusal prints, as it would be typed."""
        return [shlex.split(re.sub(r'^\s*\S*fha claim ', '', line)) for line in said.splitlines()
                if re.match(r'^\s+\S*fha claim ', line)]

    def _reading(self, argv: list[str]) -> tuple[list[str] | None, dict[str, list[str]]]:
        """(the people a command lists, or None; the parts it gives)."""
        people, parts = None, {}
        for flag, value in zip(argv, argv[1:]):
            if flag == '--persons':
                people = value.split(',')
            elif flag == '--role':
                word, _colon, ids = value.partition(':')
                parts[word] = ids.split(',')
        return people, parts

    def _refused(self, *roles: str, more: tuple[str, ...] = ()) -> tuple[str, list]:
        """Type these parts, be refused with nothing written: (what was said,
        what each printed command says)."""
        before = self.source.read_bytes()
        code, said = self.run_cli(CID, *(w for r in roles for w in ('--role', r)), *more)
        self.assertEqual(code, EXIT_FAILURE, said)
        self.assertEqual(self.source.read_bytes(), before)
        return said, [self._reading(argv) for argv in self._printed(said)]

    def test_the_husband_was_really_john(self) -> None:
        self._written(*self.WEDDING, status='accepted')
        said, printed = self._refused(f'spouse:{MARGARET},{JOHN}')
        self.assertEqual(printed, [([MARGARET, JOHN], {'spouse': [MARGARET, JOHN]})])
        self.assertIn('Puts John Hartley in as spouse in place of Thomas Hartley, who comes off the '
                      'record:\n', said)
        self.assertEqual(self.run_cli(*self._printed(said)[0])[0], EXIT_CLEAN)
        self.assertEqual(self.roles(), {'spouse': [MARGARET, JOHN]})
        ties = self.ties(self.root)
        self.assertIn((MARGARET, 'spouse', JOHN), ties)
        self.assertFalse([t for t in ties if THOMAS in t], ties)

    def test_the_child_was_really_john(self) -> None:
        self._written(*self.BIRTH)
        _said, printed = self._refused(f'child:{JOHN}')
        self.assertEqual(printed, [
            ([MARGARET, THOMAS, JOHN], {'child': [JOHN], 'parent': [MARGARET, THOMAS]})])

    def test_a_word_for_one_sex_corrects_that_parent_first(self) -> None:
        for pair in ([MARGARET, THOMAS], [THOMAS, MARGARET]):
            for word, first, second in (('father', THOMAS, MARGARET), ('mother', MARGARET, THOMAS)):
                with self.subTest(word=word, pair=pair):
                    self._written('birth', (ADA, *pair), {'child': [ADA], 'parent': pair})
                    for pid, sex in ((MARGARET, 'F'), (THOMAS, 'M')):
                        path = next(self.root.glob(f'people/stubs/*_{pid}.md'))
                        path.write_text(path.read_text(encoding='utf-8').replace(
                            'tier:', f'sex: {sex}\ntier:'), encoding='utf-8')
                    _said, printed = self._refused(f'{word}:{JOHN}')
                    self.assertEqual(printed, [
                        ([ADA, stays, JOHN], {'child': [ADA], 'parent': [stays], word: [JOHN]})
                        for stays in (second, first)])

    def test_what_is_printed_for_each_kind_of_slip(self) -> None:
        for name, claimed, typed, expected in (
            ('which of the two did John marry', self.WEDDING, [f'spouse:{JOHN}'], [
                ([MARGARET, JOHN], {'spouse': [MARGARET, JOHN]}),
                ([THOMAS, JOHN], {'spouse': [THOMAS, JOHN]})]),
            ('one of the couple', self.WEDDING, [f'spouse:{MARGARET}'], [
                ([MARGARET], {'spouse': [MARGARET]})]),
            ('a divorce reads like a marriage', ('divorce', *self.WEDDING[1:]),
             [f'spouse:{THOMAS},{JOHN}'], [
                ([THOMAS, JOHN], {'spouse': [THOMAS, JOHN]})]),
            ('mother and child the wrong way round', self.BIRTH, [f'child:{MARGARET}'], [
                ([MARGARET, THOMAS], {'child': [MARGARET], 'parent': [THOMAS]})]),
            ('the father was John', self.BIRTH, [f'parent:{MARGARET},{JOHN}'], [
                ([ADA, MARGARET, JOHN], {'child': [ADA], 'parent': [MARGARET, JOHN]})]),
            ('the father was John, by that word',
             ('birth', (ADA, MARGARET, THOMAS), {'child': [ADA], 'mother': [MARGARET], 'father': [THOMAS]}),
             [f'father:{JOHN}'], [
                ([ADA, MARGARET, JOHN], {'child': [ADA], 'mother': [MARGARET], 'father': [JOHN]})]),
            ('there is one father, with room for a mother',
             ('birth', (ADA, THOMAS), {'child': [ADA], 'father': [THOMAS]}), [f'father:{JOHN}'], [
                ([ADA, JOHN], {'child': [ADA], 'father': [JOHN]})]),
            ('one parent was John', self.BIRTH, [f'parent:{JOHN}'], [
                ([ADA, MARGARET, JOHN], {'child': [ADA], 'parent': [MARGARET, JOHN]}),
                ([ADA, THOMAS, JOHN], {'child': [ADA], 'parent': [THOMAS, JOHN]})]),
            ('a household written with two heads keeps two', ('census', (ADA, THOMAS), {'head': [ADA, THOMAS]}),
             [f'head:{JOHN}'], [
                ([ADA, JOHN], {'head': [ADA, JOHN]}),
                ([THOMAS, JOHN], {'head': [THOMAS, JOHN]})]),
            # Where the record has room for both, whoever had the part keeps it in the second.
            ('the father is added', self.HALF_BIRTH, [f'parent:{THOMAS}'], [
                ([ADA, THOMAS], {'child': [ADA], 'parent': [THOMAS]}),
                (None, {'child': [ADA], 'parent': [MARGARET, THOMAS]})]),
            ('one more witness', ('marriage', (MARGARET, THOMAS, ADA),
                                  {'spouse': [MARGARET, THOMAS], 'witness': [ADA]}),
             [f'witness:{JOHN}'], [
                ([MARGARET, THOMAS, JOHN], {'spouse': [MARGARET, THOMAS], 'witness': [JOHN]}),
                (None, {'spouse': [MARGARET, THOMAS], 'witness': [ADA, JOHN]})]),
            # Nobody had this part, so nobody is corrected.
            ('a census gains the informant', ('census', (THOMAS, ADA),
                                              {'head': [THOMAS], 'household_member': [ADA]}),
             [f'informant:{JOHN}'], [
                (None, {'head': [THOMAS], 'household_member': [ADA], 'informant': [JOHN]})]),
            # The parts as they are, in another order, are no answer.
            ('one of the two witnesses', ('marriage', (ADA, MARGARET), {'witness': [ADA, MARGARET]}),
             [f'witness:{MARGARET}'], [([MARGARET], {'witness': [MARGARET]})]),
            ('the mother also gave the information', self.BIRTH, [f'informant:{MARGARET}'], [
                (None, {'child': [ADA], 'parent': [MARGARET, THOMAS], 'informant': [MARGARET]})]),
            ('the parents are not on it', self.BIRTH, [f'child:{ADA}'], [([ADA], {'child': [ADA]})]),
            ('the widow was taken for the one who died',
             ('death', (THOMAS, MARGARET), {'deceased': [MARGARET], 'informant': [THOMAS]}),
             [f'deceased:{THOMAS}'], [([THOMAS], {'deceased': [THOMAS]})]),
            # One side of a tie records nothing, so only the swap is printed.
            ('parent and child the wrong way round',
             ('relationship', (ADA, THOMAS), {'child': [ADA], 'parent': [THOMAS]}),
             [f'child:{THOMAS}'], [(None, {'child': [THOMAS], 'parent': [ADA]})]),
        ):
            with self.subTest(name):
                text = self._written(*claimed)
                said, printed = self._refused(*typed)
                self.assertEqual(printed, expected, said)
                for argv in self._printed(said):
                    self.source.write_text(text, encoding='utf-8', newline='\n')
                    code, then = self.run_cli(*argv)
                    self.assertEqual(code, EXIT_CLEAN, then)
                    self.assertEqual(self.roles(), {k: v for k, v in self._reading(argv)[1].items()})

    def test_no_printed_command_marries_three_or_has_two_children(self) -> None:
        # Every way of typing one or two parts over a few claims.
        most = {'marriage': ('spouse', 2), 'birth': ('child', 1)}
        kin = {'husband': 'spouse', 'wife': 'spouse', 'mother': 'parent', 'father': 'parent',
               'son': 'child', 'daughter': 'child'}
        for ctype, people, roles in (
            self.WEDDING, self.BIRTH, self.HALF_BIRTH,
            ('marriage', (MARGARET, THOMAS, ADA), {'husband': [THOMAS], 'wife': [MARGARET], 'witness': [ADA]}),
            ('marriage', (MARGARET, THOMAS, JOHN), {'spouse': [MARGARET, THOMAS, JOHN]}),
            ('birth', (ADA, JOHN, MARGARET), {'child': [ADA, JOHN], 'mother': [MARGARET]}),
        ):
            text = self._written(ctype, people, roles)
            part, room = most[ctype]
            words = [part, 'witness', *(w for w, m in kin.items() if m in (part, 'parent'))]
            for word in words:
                for ids in ((JOHN,), (ADA,), (MARGARET, JOHN)):
                    if kin.get(word, word) in ('child', 'parent') and len(ids) > room and word != 'parent':
                        continue
                    with self.subTest(roles=roles, word=word, ids=ids):
                        self.source.write_text(text, encoding='utf-8', newline='\n')
                        code, said = self.run_cli(CID, '--role', f'{word}:{",".join(ids)}')
                        printed = [self._reading(argv) for argv in self._printed(said)]
                        for listed, parts in printed:
                            given = {p for w, who in parts.items() if kin.get(w, w) == part for p in who}
                            self.assertLessEqual(len(given), room, said)
                            on = {p for who in parts.values() for p in who}
                            # Everyone on the claim is in the command, or named as not on the record.
                            gone = set(people) - on
                            self.assertEqual(gone, set(people) - set(listed) if listed else set(), said)
                            for pid in gone:
                                self.assertIn(f'{_NAMES[pid]} ({pid})', said)
                        for argv in self._printed(said)[:1]:
                            code, then = self.run_cli(*argv)
                            self.assertEqual(code, EXIT_CLEAN, then)

    def test_someone_listed_by_name_or_missing_from_the_list_keeps_their_part(self) -> None:
        # Ada is listed by name and her part by p-id; or she has a part and is not listed at all.
        by_name = _claim(f'  roles:\n    child: {ADA}\n    parent: {MARGARET}\n',
                         people=(ADA, MARGARET)).replace(f'[[{ADA}|Ada Hartley]]', '[[Ada Hartley]]')
        unlisted = _claim(f'  roles:\n    child: {ADA}\n    parent: {MARGARET}\n', people=(MARGARET,))
        for text in (by_name, unlisted):
            with self.subTest(text.splitlines()[4]):
                self.holding(text)
                _said, printed = self._refused(f'parent:{MARGARET}')
                self.assertFalse(printed)       # nothing to add, and a birth without its child is none
                said, printed = self._refused(f'parent:{MARGARET},{THOMAS}')
                self.assertEqual([parts for _on, parts in printed],
                                 [{'child': [ADA], 'parent': [MARGARET, THOMAS]}])
                code, then = self.run_cli(*self._printed(said)[0])
                self.assertEqual(code, EXIT_CLEAN, then)
                self.assertIn(f'- "[[{ADA}|Ada Hartley]]"', self.source.read_text(encoding='utf-8'))
                self.assertEqual(self.roles(), {'child': [ADA], 'parent': [MARGARET, THOMAS]})

    def test_a_part_written_by_name_is_that_persons(self) -> None:
        by_name = '"[[Thomas Hartley]]"'
        for name, ctype, roles, typed, more, expected in (
            ('one of the household was really Ada', 'census', {'head': by_name, 'household_member': JOHN},
             (), ('--persons', f'{THOMAS},{ADA}'), {'head': [THOMAS], 'household_member': [ADA]}),
            ('Ada gave the information', 'census', {'head': by_name, 'household_member': JOHN},
             (f'informant:{ADA}',), (), {'head': [THOMAS], 'household_member': [JOHN], 'informant': [ADA]}),
            ('it was really a tie', 'census', {'father': by_name}, (), ('--type', 'relationship'),
             {'child': [JOHN], 'father': [THOMAS], 'parent': [ADA]}),
            ('whose death it is', 'death', {'informant': by_name}, (), ('--status', 'accepted'),
             {'deceased': [JOHN], 'informant': [THOMAS, ADA]}),
        ):
            with self.subTest(name):
                self.holding(_claim('  roles:\n' + ''.join(f'    {w}: {p}\n' for w, p in roles.items()),
                                    ctype=ctype, people=(THOMAS, JOHN, ADA)))
                said, printed = self._refused(*typed, more=more)
                self.assertEqual([parts for _on, parts in printed], [expected], said)
                code, then = self.run_cli(*self._printed(said)[0])
                self.assertEqual(code, EXIT_CLEAN, then)
                self.assertEqual(self.roles(), expected)

    def test_a_name_nobody_answers_to_is_never_dropped_by_a_printed_command(self) -> None:
        text = _claim(f'  roles:\n    spouse: [{MARGARET}, {THOMAS}]\n', ctype='marriage',
                      people=(MARGARET, THOMAS)).replace(
            '  roles:', '    - "[[The Reverend Bell]]"\n  roles:')
        self.holding(text)
        said, printed = self._refused(f'spouse:{MARGARET}')
        self.assertFalse(printed)
        self.assertIn('Give every part there is in one command', said)

    def test_the_line_above_a_command_names_whoever_loses_a_part(self) -> None:
        # Thomas is the father and gave the information; or Ada is a daughter and a wife.
        for claimed, typed, expected in (
            (('birth', (ADA, THOMAS, MARGARET),
              {'child': [ADA], 'parent': [THOMAS, MARGARET], 'informant': [THOMAS]}), f'parent:{JOHN}', [
                'Puts John Hartley in as parent in place of Margaret Cole, who comes off the record:',
                'Puts John Hartley in as parent in place of Thomas Hartley, who stays the informant:']),
            (('relationship', (ADA, MARGARET, THOMAS),
              {'child': [ADA], 'parent': [MARGARET], 'spouse': [ADA, THOMAS]}), f'spouse:{JOHN}', [
                'Puts John Hartley in as spouse in place of Thomas Hartley, who comes off the record:',
                'Puts John Hartley in as spouse in place of Ada Hartley, who stays the child:']),
            *((self.HALF_BIRTH, f'{word}:{THOMAS}', [
                f'Puts Thomas Hartley in as {word} in place of Margaret Cole, who comes off the record:',
                f'To add Thomas Hartley as {word}, and keep every other part:']) for word in ('parent', 'father')),
        ):
            with self.subTest(typed, claimed=claimed[0]):
                self._written(*claimed)
                said, _printed = self._refused(typed)
                self.assertEqual([a for a, b in zip(said.splitlines(), said.splitlines()[1:])
                                  if re.match(r'^\s+\S*fha claim ', b)], expected)

    def test_people_are_looked_through_once_for_one_command(self) -> None:
        # Every command it prints is tried first, and in a large archive each look takes a while.
        looked, walk, rglob, scan = [], _lib.walk_files, Path.rglob, _lib._scan_md_entries
        self._written(*self.BIRTH)
        new = 'p-eeeeeeeeee'
        with mock.patch.object(_lib, 'walk_files', lambda at, *a, **k: (
                looked.append(Path(at).name), walk(at, *a, **k))[1]), \
                mock.patch.object(_lib, '_scan_md_entries', lambda at, *a, **k: (
                    looked.append(Path(at).name), scan(at, *a, **k))[1]), \
                mock.patch.object(Path, 'rglob', lambda at, *a, **k: (
                    looked.append(at.name), rglob(at, *a, **k))[1]):
            self.assertEqual(len(self._refused(f'parent:{JOHN}')[1]), 2)
            self.assertEqual(looked.count('people'), 1)
            # The next command looks again, so somebody added in between is found.
            self.assertIn(f'No person record for: {new}', self.run_cli(CID, '--role', f'parent:{new}')[1])
            (self.root / f'people/stubs/cole__ruth_{new}.md').write_text(
                f'---\nid: {new}\nname: Ruth Cole\nliving: false\ntier: stub\n---\n', encoding='utf-8')
            self.assertEqual(len(self._refused(f'parent:{new}')[1]), 2)

    def test_two_people_of_one_name_are_told_apart(self) -> None:
        self._written(*self.HALF_BIRTH)
        john = self.root / f'people/stubs/hartley__john_{JOHN}.md'
        john.write_text(john.read_text(encoding='utf-8').replace('John Hartley', 'Thomas Hartley'),
                        encoding='utf-8')
        said, _printed = self._refused(f'parent:{THOMAS},{JOHN}')
        self.assertIn(f'Puts Thomas Hartley ({THOMAS}) and Thomas Hartley ({JOHN}) in as parent in '
                      'place of Margaret Cole, who comes off the record:', said)

    def test_a_part_held_by_a_name_is_not_lost_unsaid(self) -> None:
        self.holding(_claim(f'  roles:\n    child: {ADA}\n    Parent: ["[[Grandpa Smith]]"]\n',
                            people=(ADA,)))
        said, printed = self._refused(f'parent:{MARGARET}', more=('--persons', f'{ADA},{MARGARET}'))
        self.assertIn('Puts Margaret Cole in as parent in place of Grandpa Smith, who comes off the '
                      'record:', said)
        self.assertEqual(printed, [([ADA, MARGARET], {'child': [ADA], 'parent': [MARGARET]})])

    def test_a_command_that_would_be_refused_is_not_printed(self) -> None:
        # Margaret is marked as living, so a death would ask about her first.
        self._written('death', (THOMAS, ADA), {'deceased': [THOMAS], 'informant': [ADA]},
                      status='accepted')
        margaret = self.root / f'people/stubs/cole__margaret_{MARGARET}.md'
        margaret.write_text(margaret.read_text(encoding='utf-8').replace('false', 'true'),
                            encoding='utf-8')
        said, printed = self._refused(f'deceased:{MARGARET}')
        self.assertFalse(printed, said)
        self.assertIn('Give every part there is in one command', said)
        code, said = self.mint('death', '--persons', f'{MARGARET},{THOMAS}')
        self.assertEqual(code, EXIT_FAILURE, said)
        self.assertFalse(self._printed(said), said)

    def test_three_people_never_marry_in_one_claim(self) -> None:
        for ctype in ('marriage', 'divorce'):
            for argv in ((f'spouse:{MARGARET},{THOMAS},{JOHN}',),
                         (f'wife:{MARGARET}', f'spouse:{THOMAS},{JOHN}')):
                roles = [w for r in argv for w in ('--role', r)]
                with self.subTest(ctype=ctype, argv=argv):
                    self.holding('')
                    code, said = self.mint(ctype, *roles)
                    self.assertEqual(code, EXIT_FAILURE, said)
                    self.assertIn(f'Each {ctype} is its own claim', said)
                    self.assertFalse(read_record(self.source)['claims'])
                    self._written(ctype, *self.WEDDING[1:])
                    said, printed = self._refused(*argv)
                    self.assertIn(f'Each {ctype} is its own claim', said)
                    self.assertFalse(printed)
        # Nor does a relationship of three become one marriage.
        text = self._written('relationship', (MARGARET, THOMAS, JOHN),
                             {'spouse': [MARGARET, THOMAS, JOHN]})
        code, said = self.run_cli(CID, '--type', 'marriage')
        self.assertEqual(code, EXIT_FAILURE, said)
        self.assertIn('Each marriage is its own claim', said)
        self.assertEqual(self.source.read_text(encoding='utf-8'), text)

    def test_one_he_wrote_by_hand_is_still_accepted_and_edited(self) -> None:
        self._written('marriage', (MARGARET, THOMAS, JOHN), {'spouse': [MARGARET, THOMAS, JOHN]})
        for argv in (('--status', 'accepted'), ('--notes', 'Twice widowed.'), ('--type', 'marriage')):
            code, said = self.run_cli(CID, *argv)
            self.assertEqual(code, EXIT_CLEAN, said)
        self.assertEqual(self.roles(), {'spouse': [MARGARET, THOMAS, JOHN]})

    def test_two_children_on_one_birth_are_allowed_and_said(self) -> None:
        roles = ('--role', f'child:{ADA}', '--role', f'son:{JOHN}', '--role', f'parent:{MARGARET}')
        for dry in (('--dry-run',), ()):
            for ctype in ('birth', 'baptism'):
                with self.subTest(ctype=ctype, dry=dry):
                    self.holding('')
                    code, said = self.mint(ctype, *roles, *dry)
                    self.assertEqual(code, EXIT_CLEAN, said)
                    self.assertIn(f'has two children: Ada Hartley ({ADA}) and John Hartley ({JOHN})', said)
                    self.holding(_claim(ctype=ctype, people=(ADA, JOHN, MARGARET)))
                    code, said = self.run_cli(CID, *roles, *dry)
                    self.assertEqual(code, EXIT_CLEAN, said)
                    self.assertIn(f'has two children: Ada Hartley ({ADA}) and John Hartley ({JOHN})', said)
        # Said when he types it, not at every later edit; and one child is no news.
        code, said = self.run_cli(CID, '--status', 'accepted')
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertNotIn('two children', said)
        self.holding('')
        self.assertNotIn('two children', self.mint('birth', *roles[:2], *roles[4:])[1])

    def test_leaving_someone_off_the_list_alone_prints_the_whole_command(self) -> None:
        for name, claimed, persons, expected in (
            ('the husband was really John', self.WEDDING, [MARGARET, JOHN],
             {'spouse': [MARGARET, JOHN]}),
            ('the father was really John', self.BIRTH, [ADA, MARGARET, JOHN],
             {'child': [ADA], 'parent': [MARGARET, JOHN]}),
            ('Thomas is not on it', self.BIRTH, [ADA, MARGARET],
             {'child': [ADA], 'parent': [MARGARET]}),
            ('an occupation', ('occupation', (THOMAS, JOHN), {'subject': [THOMAS], 'employer': [JOHN]}),
             [THOMAS], {'subject': [THOMAS]}),
            ('an occupation that was somebody else', ('occupation', (THOMAS,), {'subject': [THOMAS]}),
             [JOHN], {'subject': [JOHN]}),
        ):
            with self.subTest(name):
                self._written(*claimed)
                said, printed = self._refused(more=('--persons', ','.join(persons)))
                self.assertEqual(printed, [(persons, expected)], said)
                code, then = self.run_cli(*self._printed(said)[0])
                self.assertEqual(code, EXIT_CLEAN, then)
                self.assertEqual(self.roles(), expected)


class EveryPrintedCommandTests(_Archive):
    """Every small claim against every small `--role`: each command a refusal
    prints runs, and does to the parts exactly what the line above it says. All
    of them take most of an hour, so the suite runs one in SWEEP_EVERY;
    `FHA_SWEEP_EVERY=1` runs them all."""

    SWEEP_EVERY = int(os.environ.get('FHA_SWEEP_EVERY', 199))
    RUTH, CALEB = 'p-eeeeeeeeee', 'p-ffffffffff'     # Caleb is whoever a `p-…` stands for

    # The line, with `@a` for Ada: what it may say, and nothing else.
    _WORD = ('(?:child|parent|spouse|informant|witness|deceased|head|household member|mother|father|'
             'husband|wife)')
    _WHO = r'@\w(?:(?:, | and )@\w)*'
    _PARTS = rf'{_WORD}(?:(?:, | and ){_WORD})*'
    _FATE = rf'{_WHO}, who (?:stays? (?:the|an?) {_WORD}(?:(?:, | and )(?:the|an?) {_WORD})*|comes? off the record)'
    _FATES = rf'{_FATE}(?:, and {_FATE})*'
    _PUT = rf'({_WHO}) in as ({_PARTS})(?: instead of ({_PARTS}),?)?(?: in place of ({_FATES}))?'
    _TAKE = rf'[Tt]akes ({_PARTS}) from ({_FATES})'
    _ADD = rf'({_WHO}) as ({_PARTS})'

    def setUp(self) -> None:
        super().setUp()
        self.names = {**_NAMES, self.RUTH: 'Ruth Cole', self.CALEB: 'Caleb Hartley'}
        for pid in (self.RUTH, self.CALEB):
            (self.root / f'people/stubs/someone__new_{pid}.md').write_text(
                f'---\nid: {pid}\nname: {self.names[pid]}\nliving: false\ntier: stub\n---\n',
                encoding='utf-8')

    def _as_the_line_says(self, line: str, was: dict[str, set[str]]) -> dict[str, set[str]]:
        """The parts everyone would have if the line above a command is true."""
        for pid, name in self.names.items():
            line = line.replace(name, f'@{pid[2]}')
        people = {f'@{pid[2]}': pid for pid in self.names}
        now = {pid: set(parts) for pid, parts in was.items()}

        def listed(text: str) -> list[str]:
            return [re.sub(r'^(?:the|an?) ', '', t) for t in re.split(', | and ', text) if t]

        def fates(text: str, lost: list[str]) -> None:
            for one in re.findall(self._FATE, text):
                who, stays = re.fullmatch(rf'({self._WHO}), who (?:stays? (.*)|comes? off the record)',
                                          one).groups()
                for pid in map(people.get, listed(who)):
                    left = set(listed(stays or ''))
                    gone = {w for w in was[pid] - left
                            if any(claim.role_meaning(w) == claim.role_meaning(p) for p in lost)}
                    self.assertTrue(gone, f'{line}: {pid} had none of {lost}')
                    now[pid] = now[pid] - gone if stays else set()
                    self.assertEqual(now[pid], left, line)

        added = re.fullmatch(rf'To add ({self._ADD}(?:(?:, | and ){self._ADD})*), and keep every other '
                             'part:', line)
        self.assertTrue(added or re.fullmatch(
            rf'(?:Puts {self._PUT}(?:, and {self._PUT})*)?(?:(?:^|, and ){self._TAKE}(?:, and {self._TAKE})*)?:',
            line), line)
        for who, parts in re.findall(self._ADD, added[1] if added else ''):
            for pid in map(people.get, listed(who)):
                self.assertFalse(now.setdefault(pid, set()) & {*listed(parts)}, line)
                now[pid] |= {*listed(parts)}
        for who, parts, instead, out in re.findall(self._PUT, '' if added else line):
            for pid in map(people.get, listed(who)):
                self.assertLessEqual({*listed(instead)}, was.get(pid, set()), line)
                now[pid] = now.get(pid, set()) - {*listed(instead)} | {*listed(parts)}
            fates(out, listed(parts))
        for parts, whose in re.findall(self._TAKE, '' if added else line):
            fates(whose, listed(parts))
        return now

    def _parts_now(self) -> tuple[dict[str, set[str]], set[str]]:
        """({person: their parts}, everyone listed), off the claim in the file."""
        written = self.only_claim()
        parts: dict[str, set[str]] = {}
        for word, ids in (written.get('roles') or {}).items():
            for pid in ids if isinstance(ids, list) else [ids]:
                parts.setdefault(pid, set()).add(word.replace('_', ' '))
        return parts, set(claim._claim_people(written)[0])

    def _claims_and_roles(self, *words: str):
        """Every claim of up to three people with up to two of these parts each, and every
        `--role` of one or two people, or two of one person each."""
        some = [ps for n in range(3) for ps in itertools.combinations(words, n)]
        for count in (1, 2, 3):
            on = (ADA, MARGARET, THOMAS)[:count]
            people = [*on, JOHN]
            ids = [*itertools.combinations(people, 1), *itertools.combinations(people, 2), (JOHN, self.RUTH)]
            typed = [((word, who),) for word in words for who in ids]
            typed += [((one, (a,)), (two, (b,))) for one, two in itertools.combinations(words, 2)
                      for a, b in [*itertools.product(people, people), (JOHN, self.RUTH)]]
            for parts in itertools.combinations_with_replacement(some, count):
                roles = {w: [p for p, ws in zip(on, parts) if w in ws] for w in words}
                yield from ((on, {w: ps for w, ps in roles.items() if ps}, t) for t in typed)

    def _sweep(self, ctype: str, *words: str) -> None:
        most = {'marriage': ('spouse', 2), 'birth': ('child', 1)}.get(ctype)
        printed = 0
        for people, roles, typed in itertools.islice(
                self._claims_and_roles(*words), 0, None, self.SWEEP_EVERY):
            text = f'---\nid: {SOURCE}\n---\n\n## Claims\n\n```yaml\n' + _claim(
                '  roles:\n' * bool(roles) + ''.join(
                    f'    {w}: [{", ".join(ids)}]\n' for w, ids in roles.items()),
                ctype=ctype, people=people) + '```\n'
            self.source.write_bytes(text.encode('utf-8'))
            was = {p: ws for p in people if (ws := {w.replace('_', ' ') for w, ids in roles.items()
                                                    if p in ids})}
            code, said = self.run_cli(CID, *(w for word, who in typed
                                             for w in ('--role', f'{word}:{",".join(who)}')))
            lines = said.splitlines()
            for line, command in zip(lines, lines[1:]):
                if not re.match(r'^\s+\S*fha claim ', command):
                    continue
                command = command.replace('p-…', self.CALEB)
                with self.subTest(roles=roles, typed=typed, command=command):
                    self.assertEqual(code, EXIT_FAILURE, said)
                    self.source.write_bytes(text.encode('utf-8'))
                    ran, then = self.run_cli(*shlex.split(re.sub(r'^\s*\S*fha claim ', '', command)))
                    self.assertEqual(ran, EXIT_CLEAN, then)
                    now, listed = self._parts_now()
                    if 'If the ' in line:       # a claim that does not say: every part is in the line
                        for word, ids in self.only_claim()['roles'].items():
                            self.assertIn(f'the {word} is {claim._and(self.names[p] for p in ids)}',
                                          line.replace('someone not listed yet', 'Caleb Hartley'))
                    else:
                        expected = {p: ws for p, ws in self._as_the_line_says(line, was).items() if ws}
                        self.assertEqual(expected, now, said)
                    self.assertEqual({*was, *people} - listed, {*was} - {*now}, said)
                    if most:
                        self.assertLessEqual(sum(most[0] in map(claim.role_meaning, ws)
                                                 for ws in now.values()), most[1], said)
                    printed += 1
        self.assertTrue(printed)

    def test_births(self) -> None:
        self._sweep('birth', 'child', 'parent', 'informant')

    def test_births_with_a_mother_and_a_father(self) -> None:
        self._sweep('birth', 'child', 'mother', 'father')

    def test_marriages(self) -> None:
        self._sweep('marriage', 'spouse', 'parent', 'witness')

    def test_marriages_of_a_husband_and_a_wife(self) -> None:
        self._sweep('marriage', 'husband', 'wife', 'witness')

    def test_relationships(self) -> None:
        self._sweep('relationship', 'child', 'parent', 'spouse')

    def test_deaths(self) -> None:
        self._sweep('death', 'deceased', 'spouse', 'informant')

    def test_a_census(self) -> None:
        self._sweep('census', 'head', 'household_member', 'informant')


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

    def test_a_brother_is_asked_about_on_a_relationship_and_kept_elsewhere(self) -> None:
        for word in ('brother', 'sister', 'sibbling'):
            with self.subTest(word=word):
                code, said = self.mint('relationship', '--role', f'{word}:{ADA},{JOHN}')
                self.assertEqual(code, EXIT_FAILURE, said)
                self.assertIn('--role sibling:', said)
                self.assertNotIn('family tie', said)
                self.assertFalse(read_record(self.source)['claims'])
        for ctype, whose in (('death', 'deceased'), ('census', 'head'), ('event', 'sitter')):
            with self.subTest(ctype=ctype):
                self.holding('')
                code, said = self.mint(ctype, '--role', f'{whose}:{ADA}', '--role', f'brother:{JOHN}')
                self.assertEqual(code, EXIT_CLEAN, said)
                self.assertEqual(self.roles(), {whose: [ADA], 'brother': [JOHN]})

    def test_a_fact_that_names_a_brother_is_still_corrected(self) -> None:
        """A marriage with his brother on it, typed by hand years ago."""
        self.holding(_claim(f'  roles:\n    brother: [{JOHN}]\n', ctype='marriage', people=(MARGARET, THOMAS, JOHN)))
        code, said = self.run_cli(CID, '--role', f'spouse:{MARGARET},{THOMAS}')
        self.assertIn(f'--role brother:{JOHN}', said)       # what John would lose, in a command to paste
        code, said = self.run_cli(CID, '--role', f'spouse:{MARGARET},{THOMAS}', '--role', f'brother:{JOHN}')
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertEqual(self.roles(), {'spouse': [MARGARET, THOMAS], 'brother': [JOHN]})

    def test_another_word_is_kept_and_said_to_make_no_tie(self) -> None:
        code, said = self.mint('birth', '--role', f'child:{ADA}', '--role', f'godparent:{JOHN}')
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertEqual(self.roles(), {'child': [ADA], 'godparent': [JOHN]})
        note = next(ln for ln in said.splitlines()
                    if 'not one of the parts that make a family tie' in ln)
        for word in ('child', 'parent', 'spouse'):
            self.assertIn(word, note)
        for word in ('informant', 'witness', 'friend', 'deceased', 'employer'):
            self.assertNotIn(word, note)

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


class NamesInTheSummaryTests(_Archive):
    """Two swapped parts read alike as ids, so the summary names people."""

    def test_a_new_claim_says_who_is_who_and_whose_birth_it_is(self) -> None:
        for dry, says in ((('--dry-run',), 'would record'), ((), 'records')):
            with self.subTest(dry=dry):
                code, said = self.mint('birth', '--role', f'child:{ADA}', '--role',
                                       f'parent:{MARGARET},{THOMAS}', *dry)
                self.assertEqual(code, EXIT_CLEAN, said)
                self.assertIn(f'roles -> child: Ada Hartley ({ADA}), parent: Margaret Cole '
                              f'({MARGARET}) and Thomas Hartley ({THOMAS})', said)
                self.assertIn(f'{says} the BIRTH of Ada Hartley ({ADA})', said)

    def test_a_suggested_claim_that_does_not_say_whose_it_is_says_so(self) -> None:
        code, said = self.mint('birth', '--persons', f'{ADA},{MARGARET},{THOMAS}',
                               '--status', 'suggested')
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertIn('does not say whose birth it is', said)
        self.assertIn(f'persons -> [Ada Hartley ({ADA}), Margaret Cole ({MARGARET}), '
                      f'Thomas Hartley ({THOMAS})]', said)

    def test_a_suggested_death_says_whose_it_is(self) -> None:
        code, said = self.mint('death', '--role', f'deceased:{THOMAS}', '--role',
                               f'informant:{JOHN}', '--status', 'suggested')
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertIn(f'records the DEATH of Thomas Hartley ({THOMAS})', said)

    def test_a_correction_names_who_is_on_it_and_who_came_off(self) -> None:
        self.holding(_claim())
        for path in (self.root / 'people').rglob('*.md'):       # whether or not they keep a list
            path.write_text(path.read_text(encoding='utf-8').replace('relationships: []\n', ''),
                            encoding='utf-8')
        code, said = self.run_cli(CID, '--persons', f'{JOHN},{MARGARET}', '--role',
                                  f'child:{JOHN}', '--role', f'mother:{MARGARET}')
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertIn(f'persons -> [John Hartley ({JOHN}), Margaret Cole ({MARGARET})]', said)
        self.assertIn(f'roles -> child: John Hartley ({JOHN}), mother: Margaret Cole ({MARGARET})',
                      said)
        self.assertIn(f'taken off: Ada Hartley ({ADA}), Thomas Hartley ({THOMAS})', said)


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
        self.assertNotIn('--confidence', said.splitlines()[-1])     # he did not type one
        code, said = self._paste(said)
        self.assertEqual(code, EXIT_CLEAN, said)
        written = self.only_claim()
        self.assertEqual(written['value'], 'Ada, born to Thomas and Margaret')
        self.assertEqual(str(written['date']), '1888-03-02')
        self.assertEqual(self.roles(), {'child': [ADA], 'parent': [MARGARET, THOMAS]})

    def test_a_value_that_starts_with_a_dash_can_be_pasted(self) -> None:
        code, said = self.run_cli('new', '--source', SOURCE, '--type', 'birth', '--value', 'a birth',
                                  '--notes=-faded-', '--persons', f'{ADA},{MARGARET}')
        self.assertEqual(code, EXIT_FAILURE)
        code, said = self._paste(said)
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertEqual(self.only_claim()['notes'], '-faded-')

    def test_everything_he_typed_comes_back(self) -> None:
        self.holding(_claim(tail='  anchor: line 4\n'))
        code, said = self.run_cli(CID, '--status', 'accepted', '--reviewed', '2001-02-03',
                                  '--reviewed-by', 'Ada Hartley', '--clear', 'anchor')
        self.assertEqual(code, EXIT_FAILURE)
        code, said = self._paste(said)
        self.assertEqual(code, EXIT_CLEAN, said)
        written = self.only_claim()
        self.assertEqual(str(written['reviewed']), '2001-02-03')
        self.assertEqual(written['reviewed_by'], 'Ada Hartley')
        self.assertNotIn('anchor', written)

    def test_a_preview_offers_a_preview(self) -> None:
        self.holding(_claim())
        before = self.source.read_bytes()
        code, said = self.run_cli(CID, '--status', 'accepted', '--dry-run')
        self.assertEqual(code, EXIT_FAILURE)
        code, said = self._paste(said)
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertEqual(self.source.read_bytes(), before)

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
