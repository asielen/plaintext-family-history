"""
test_claim_corrections.py - correcting an accepted claim moves the family tie
with it (SPEC §9, TOOLING §3b).

He accepted Ada's birth, then found that the certificate is John's. He corrects
who is on the claim, and it stays accepted. The parents must leave Ada's record
and reach John's, by the same rule that wrote them there, and he is told whose
records changed.

Covers:
  * the tie moves whichever flag made the correction: `--role`, `--persons`,
    `--type`, and the claim's nature;
  * an entry another claim still backs, or that he wrote something into, stays,
    and one left with no evidence is named with the command that takes it away;
  * a dry run says the same and writes nothing; a claim given the same answer
    again changes nobody;
  * an event record that lists the claim is never changed, and he is told what
    it still says;
  * a claim that leaves accepted keeps its entries, as ever, and names them with
    that same command;
  * only an entry that says line for line what a tool writes is ever removed: one
    he typed keeps every line of his own, and a claim that joins it goes under it
    as a list, so it never comes to read like the tool's;
  * an entry citing the claim for a tie it never made is his: no change to the
    claim touches it, and it is named once with the command that takes it off;
  * a list whose dashes stand at the margin is read and edited like any other,
    and an entry that cannot be edited is named;
  * a record that could not be written is named, and so is what is left to do;
  * a new `--type` takes the old type's `subtype:` off the claim, and says so.

Run: py -3.14 -m pytest tests/test_claim_corrections.py -q
"""

import re
import shlex
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import claim  # noqa: E402
import confirm  # noqa: E402
import event  # noqa: E402
import index  # noqa: E402
import lint  # noqa: E402
import person  # noqa: E402
import serve  # noqa: E402
import _lib  # noqa: E402
from _lib import EXIT_CLEAN, EXIT_WARNINGS, read_record  # noqa: E402
from test_claim_roles import (  # noqa: E402
    ADA, CID, JOHN, MARGARET, THOMAS, _Archive, _claim, _NAMES)

OTHER_CID = 'c-2222222222'
EVENT = 'e-3333333333'
BIRTH = f'  roles:\n    child: {ADA}\n    parent: [{MARGARET}, {THOMAS}]\n'
COUPLE = f'  roles:\n    spouse: [{MARGARET}, {THOMAS}]\n'


def _entry(to: str, role: str, *claims: str, more: str = '') -> str:
    cited = ', '.join(f'"[[{c}]]"' for c in claims)
    return (f'  - to: "[[{to}|{_NAMES[to]}]]"\n    type: {role}\n'
            + (f'    claims: [{cited}]\n' if claims else '') + more)


class _Corrections(_Archive):
    def accepted(self, claims: str) -> None:
        """An archive holding `claims`, each accepted by the tool, so the
        person records hold exactly the entries it writes."""
        self.holding(claims)
        for cid in re.findall(r'^  id: (\S+)', claims, re.M):
            result = claim.run_claim(self.root, claim_id=cid, status='accepted')
            self.assertEqual(result.exit_code, EXIT_CLEAN, result.messages)

    def in_obsidian(self, claims: str) -> None:
        """An archive holding `claims` that keeps its links in the Obsidian form."""
        self.holding('')
        (self.root / 'fha.yaml').write_text('roots:\n  documents: documents\nlinks: obsidian\n',
                                            encoding='utf-8')
        self.source.write_text(self.source.read_text(encoding='utf-8').replace(
            '```yaml\n', '```yaml\n' + claims), encoding='utf-8', newline='\n')

    def record(self, pid: str) -> Path:
        return next((self.root / 'people').rglob(f'*{pid}.md'))

    def give(self, pid: str, entries: str) -> None:
        """Set one person's list to `entries`, as typed by hand."""
        path = self.record(pid)
        text = path.read_text(encoding='utf-8')
        head = text[:text.index('relationships:')]
        path.write_text(f'{head}relationships:\n{entries}---\n', encoding='utf-8', newline='\n')

    def listed(self, pid: str) -> list[tuple]:
        """(who, as what, claims) for each tie on one person's record."""
        return [(re.search(r'p-\w+', str(e['to'])).group(), e['type'],
                 re.findall(r'c-\w+', str(e.get('claims') or '')))
                for e in read_record(self.record(pid))['meta']['relationships'] or []]

    def people_text(self) -> dict[str, str]:
        return {p.name: p.read_text(encoding='utf-8')
                for p in sorted((self.root / 'people').rglob('*.md'))}

    def tie_findings(self) -> list:
        return [f for f in lint._run_lint_core(self.root, {})[0]
                if f.code in ('W115', 'W116', 'W160')]


class TheTieMovesTests(_Corrections):
    TO_JOHN = ('--persons', f'{JOHN},{MARGARET},{THOMAS}', '--role', f'child:{JOHN}',
               '--role', f'parent:{MARGARET},{THOMAS}')
    OWN = 'If you had typed one of these ties yourself before the claim was accepted, type it in again'

    def test_the_parents_leave_ada_and_reach_john(self) -> None:
        self.accepted(_claim(BIRTH))
        self.assertEqual(len(self.listed(ADA)), 2)
        code, said = self.run_cli(CID, *self.TO_JOHN)
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertEqual(self.listed(ADA), [])
        self.assertEqual(self.listed(JOHN), [(MARGARET, 'parent', [CID]), (THOMAS, 'parent', [CID])])
        for parent in (MARGARET, THOMAS):
            self.assertEqual(self.listed(parent), [(JOHN, 'child', [CID])])
        self.assertIn(f'{CID} is still accepted', said)
        for name in ('Ada Hartley', 'John Hartley', 'Margaret Cole', 'Thomas Hartley'):
            self.assertIn(name, said.split('is still accepted', 1)[1])
        self.assertIn("Ada Hartley's record no longer lists Margaret Cole as a parent", said)
        self.assertIn("John Hartley's record now lists Margaret Cole as a parent", said)
        self.assertIn(f'{CID} records the BIRTH of John Hartley', said)
        self.assertEqual(self.tie_findings(), [])
        self.assertIn((JOHN, 'parent', MARGARET), self.ties(self.root))
        # What an older version joined to a tie of his cannot be told from a tool's.
        self.assertEqual(said.count(self.OWN), 1, said)

    def test_a_dry_run_says_the_same_and_writes_nothing(self) -> None:
        self.accepted(_claim(BIRTH))
        before = (self.people_text(), self.source.read_bytes())
        code, said = self.run_cli(CID, *self.TO_JOHN, '--dry-run')
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertEqual((self.people_text(), self.source.read_bytes()), before)
        self.assertIn(f'{CID} would still be accepted', said)
        self.assertIn("Ada Hartley's record would no longer list Margaret Cole as a parent", said)
        self.assertIn("John Hartley's record would list Margaret Cole as a parent", said)
        self.assertIn(f'{CID} would record the BIRTH of John Hartley', said)
        self.assertIn(f'{self.OWN} afterwards.', said)

    def test_swapping_who_is_the_child(self) -> None:
        self.accepted(_claim(f'  roles:\n    child: {ADA}\n    parent: {MARGARET}\n',
                             ctype='relationship', people=(ADA, MARGARET)))
        code, said = self.run_cli(CID, '--role', f'child:{MARGARET}', '--role', f'parent:{ADA}')
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertEqual(self.listed(ADA), [(MARGARET, 'child', [CID])])
        self.assertEqual(self.listed(MARGARET), [(ADA, 'parent', [CID])])
        self.assertEqual(self.tie_findings(), [])

    def test_the_people_on_an_old_marriage_with_no_parts(self) -> None:
        self.holding(_claim(ctype='marriage', people=(MARGARET, THOMAS), status='accepted'))
        for a, b in ((MARGARET, THOMAS), (THOMAS, MARGARET)):
            self.give(a, _entry(b, 'spouse', CID))
        code, said = self.run_cli(CID, '--persons', f'{MARGARET},{JOHN}')
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertEqual(self.listed(MARGARET), [(JOHN, 'spouse', [CID])])
        self.assertEqual((self.listed(THOMAS), self.listed(JOHN)),
                         ([], [(MARGARET, 'spouse', [CID])]))

    def test_what_kind_of_record_it_is(self) -> None:
        self.accepted(_claim(COUPLE, ctype='marriage', people=(MARGARET, THOMAS)))
        self.assertEqual(self.listed(MARGARET), [(THOMAS, 'spouse', [CID])])
        code, said = self.run_cli(CID, '--type', 'census')
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertEqual((self.listed(MARGARET), self.listed(THOMAS)), ([], []))
        code, said = self.run_cli(CID, '--type', 'marriage')
        self.assertEqual(self.listed(MARGARET), [(THOMAS, 'spouse', [CID])])

    def test_the_nature_of_the_bond(self) -> None:
        self.accepted(_claim(f'  roles:\n    child: {ADA}\n    parent: {MARGARET}\n',
                             ctype='relationship', people=(ADA, MARGARET)))
        before = self.only_claim()
        people = _lib.read_person_records(self.root)
        plan = _lib.plan_relationship_corrections(
            before, {**before, 'subtype': 'adoptive'}, people, _lib.person_alias_map(people))
        text = plan['edits'][self.record(ADA)]['after']
        self.assertEqual(text.count('type: parent'), 1)
        self.assertIn('subtype: adoptive', text)

    def test_the_workbench_is_told_whose_records_changed(self) -> None:
        # What an accepted claim records is his to change on the page: a
        # baptism makes nobody a parent (SPEC §8.3).
        self.accepted(_claim(BIRTH))
        index.build_index(self.root, {})
        state = serve.ServeState(self.root, _lib.load_fha_yaml(self.root), 0)
        before = self.people_text()
        for dry_run in (True, False):
            _status, payload = serve.run_api_run(
                state, 'claim.review', {'claim_id': CID, 'claim_type': 'baptism'}, dry_run)
            said = '\n'.join(m['text'] for m in payload['messages'])
            self.assertTrue(payload['ok'], said)
            self.assertIn(f'{CID} {"would still be" if dry_run else "is still"} accepted. These '
                          'person records', said)
            self.assertIn('Ada Hartley', said)
            self.assertEqual(sorted(payload['data']['relationships_updated']),
                             sorted([ADA, MARGARET, THOMAS]))
            if dry_run:
                self.assertEqual(self.people_text(), before)
        self.assertIn(str(self.record(ADA)), payload['changed'])
        self.assertEqual([self.listed(p) for p in (ADA, MARGARET, THOMAS)], [[], [], []])

    def test_the_same_answer_again_changes_nobody(self) -> None:
        self.accepted(_claim(BIRTH) + _claim(COUPLE, ctype='marriage', people=(MARGARET, THOMAS))
                      .replace(CID, OTHER_CID))
        before = self.people_text()
        code, said = self.run_cli(CID, OTHER_CID, '--status', 'accepted', '--reviewed', '2026-01-02')
        self.assertEqual(code, EXIT_CLEAN, said)
        code, more = self.run_cli(CID, '--notes', 'Read twice.')
        self.assertEqual(code, EXIT_CLEAN, more)
        self.assertEqual(self.people_text(), before)
        self.assertNotIn('still accepted', said + more)

    def test_a_record_that_keeps_no_list_gains_none(self) -> None:
        self.accepted(_claim(BIRTH))
        for pid in _NAMES:
            path = self.record(pid)
            text = path.read_text(encoding='utf-8')
            path.write_text(text[:text.index('relationships:')] + '---\n', encoding='utf-8',
                            newline='\n')
        before = self.people_text()
        code, said = self.run_cli(CID, *self.TO_JOHN)
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertEqual(self.people_text(), before)
        self.assertIn(f'{CID} is still accepted. No person record was changed.', said)

    def test_links_kept_in_the_obsidian_form_are_read_and_written(self) -> None:
        self.in_obsidian(_claim(BIRTH))
        claim.run_claim(self.root, claim_id=CID, status='accepted')
        self.assertIn(f'[[hartley__thomas_{THOMAS}|Thomas Hartley]]',
                      self.record(ADA).read_text(encoding='utf-8'))
        code, said = self.run_cli(CID, *self.TO_JOHN)
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertEqual(self.listed(ADA), [])
        self.assertIn(f'[[hartley__thomas_{THOMAS}|Thomas Hartley]]',
                      self.record(JOHN).read_text(encoding='utf-8'))

    def test_a_new_entry_has_the_archives_links_whatever_he_typed(self) -> None:
        # He cites the birth by its bare id, on a line this takes out, or in an
        # entry that is folded into another. An entry written the same way holds
        # a link to nothing, and the next correction does not know it for a tool's.
        for his, left in ((_entry(THOMAS, 'parent', CID, more='    note: Ask Rose.\n'), [(THOMAS, 'parent', [])]),
                          (_entry(MARGARET, 'parent', CID), [])):
            with self.subTest(his=his):
                self.in_obsidian(_claim(BIRTH))
                claim.run_claim(self.root, claim_id=CID, status='accepted')
                path = self.record(ADA)
                path.write_text(path.read_text(encoding='utf-8').removesuffix('---\n')
                                + f'{his}---\n\n# Ada Hartley\n\nBorn on the farm.\n', encoding='utf-8',
                                newline='\n')
                code, said = self.run_cli(CID, '--persons', f'{ADA},{MARGARET},{JOHN}',
                                          '--role', f'child:{ADA}', '--role', f'parent:{MARGARET},{JOHN}')
                self.assertEqual(code, EXIT_CLEAN, said)
                self.assertRegex(path.read_text(encoding='utf-8'),
                                 rf'"\[\[hartley__john_{JOHN}\|John Hartley\]\]"\n    type: parent\n'
                                 rf'    claims: \["\[\[[^\]|]+#Claims\|{CID}\]\]"\]\n')
                code, said = self.run_cli(CID, *self.TO_JOHN)
                self.assertEqual(code, EXIT_CLEAN, said)
                self.assertEqual(self.listed(ADA), left)

    def test_windows_line_endings_are_kept(self) -> None:
        self.accepted(_claim(BIRTH))
        for pid in _NAMES:
            path = self.record(pid)
            path.write_bytes(path.read_bytes().replace(b'\n', b'\r\n'))
        code, said = self.run_cli(CID, *self.TO_JOHN)
        self.assertEqual(code, EXIT_CLEAN, said)
        for pid in _NAMES:
            raw = self.record(pid).read_bytes()
            self.assertEqual(raw.count(b'\n'), raw.count(b'\r\n'), pid)
        self.assertEqual(self.listed(ADA), [])


class WhatHeWroteStaysTests(_Corrections):
    """Ada's father was not Thomas: the claim is corrected to her mother alone."""

    SECOND = _claim(f'  roles:\n    child: {ADA}\n    parent: {THOMAS}\n', ctype='relationship',
                    people=(ADA, THOMAS)).replace(CID, OTHER_CID)

    def _correct(self) -> str:
        code, said = self.run_cli(CID, '--persons', f'{ADA},{MARGARET}', '--role', f'child:{ADA}',
                                  '--role', f'parent:{MARGARET}')
        self.assertEqual(code, EXIT_CLEAN, said)
        return said

    def _paste_removal(self, said: str) -> None:
        line = next(ln for ln in said.splitlines() if ' --remove ' in ln)
        words = shlex.split(re.search(r'person relate p-\S+ --remove p-[\w]+', line).group())
        self.assertEqual({words[2], words[4]}, {ADA, THOMAS})
        self.assertEqual(person.run_unrelate(self.root, words[2], words[4]).exit_code, EXIT_CLEAN)

    def test_an_entry_another_claim_backs_only_loses_this_one(self) -> None:
        self.accepted(_claim(BIRTH) + self.SECOND)
        said = self._correct()
        self.assertIn((THOMAS, 'parent', [OTHER_CID]), self.listed(ADA))
        self.assertEqual(self.listed(THOMAS), [(ADA, 'child', [OTHER_CID])])
        self.assertNotIn('--remove', said)
        self.assertEqual(self.tie_findings(), [])

    def test_an_entry_he_wrote_into_stays_and_is_named_with_the_command(self) -> None:
        for more in ('    note: Father per the family Bible\n', '    # Aunt Ruth says so\n',
                     '    hypothesis: h-abcdefghjk\n'):
            with self.subTest(more=more):
                self.accepted(_claim(BIRTH))
                self.give(ADA, _entry(MARGARET, 'parent', CID)
                          + _entry(THOMAS, 'parent', CID, more=more))
                said = self._correct()
                self.assertIn(_entry(THOMAS, 'parent', more=more),
                              self.record(ADA).read_text(encoding='utf-8'))
                self.assertIn("Ada Hartley's record still lists Thomas Hartley as a parent, "
                              'with no evidence now', said)
                self.assertEqual(self.listed(THOMAS), [])
                self._paste_removal(said)
                self.assertEqual(self.listed(ADA), [(MARGARET, 'parent', [CID])])

    def test_a_tie_he_listed_twice_is_named_once(self) -> None:
        self.accepted(_claim(BIRTH))
        twice = [_entry(THOMAS, 'parent', CID, more=f'    note: {n}\n') for n in ('Ask Rose.', 'She knows.')]
        self.give(ADA, ''.join(twice))
        said = self._correct()
        self.assertEqual(self.listed(ADA)[:2], [(THOMAS, 'parent', [])] * 2)
        self.assertEqual(said.count("Ada Hartley's record still lists Thomas Hartley as a parent, "
                                    'with no evidence now.'), 1, said)

    def test_a_comment_about_the_entry_below_does_not_keep_the_one_above(self) -> None:
        self.accepted(_claim(BIRTH))
        self.give(ADA, _entry(THOMAS, 'parent', CID) + '  # the mother is certain\n'
                  + _entry(MARGARET, 'parent', CID))
        self._correct()
        self.assertIn('relationships:\n  # the mother is certain\n' + _entry(MARGARET, 'parent', CID),
                      self.record(ADA).read_text(encoding='utf-8'))

    def test_a_guess_that_cites_the_claim_stays_a_guess(self) -> None:
        self.accepted(_claim(BIRTH))
        guess = _entry(THOMAS, 'parent', CID, more='    status: hypothesis\n')
        self.give(ADA, _entry(MARGARET, 'parent', CID) + guess)
        self._correct()
        self.assertIn(_entry(THOMAS, 'parent', more='    status: hypothesis\n'),
                      self.record(ADA).read_text(encoding='utf-8'))
        # One he drew from a census that does not say so is left, and not questioned.
        self.accepted(_claim(ctype='census', people=(ADA, THOMAS)))
        self.give(ADA, guess)
        code, said = self.run_cli(CID, '--persons', f'{ADA},{JOHN}')
        self.assertEqual((code, self.listed(ADA)), (EXIT_CLEAN, [(THOMAS, 'parent', [CID])]), said)
        self.assertNotIn('still lists', said)

    def test_the_command_names_every_tie_it_takes(self) -> None:
        # They were cousins too, he has noted. The marriage was John's.
        cousins = f'  subtype: cousin\n  roles:\n    cousin: [{MARGARET}, {THOMAS}]\n'
        proof = _claim(cousins, ctype='relationship', people=(MARGARET, THOMAS)).replace(CID, OTHER_CID)
        guess = '    status: hypothesis\n'
        for more, claims, hers, his, ties in (
                ('', '', 'cousin', '', 'the spouse and cousin ties'),
                (guess, '', 'cousin', '', 'the spouse and cousin ties'),
                ('', '', '', 'child', 'the spouse and parent ties'),
                ('', '', '', 'spouse', 'the tie'),
                ('', proof, 'cousin', 'cousin', 'the tie')):
            with self.subTest(ties=ties, more=more, his=his):
                self.accepted(_claim(COUPLE, ctype='marriage', people=(MARGARET, THOMAS)) + claims)
                self.give(MARGARET, _entry(THOMAS, 'spouse', CID, more='    note: Ask Rose.\n')
                          + (_entry(THOMAS, hers, more=more) if hers else ''))
                self.give(THOMAS, _entry(MARGARET, his, more=more) if his else '')
                argv = (CID, '--persons', f'{MARGARET},{JOHN}', '--role', f'spouse:{MARGARET},{JOHN}')
                for dry in (('--dry-run',), ()):
                    code, said = self.run_cli(*argv, *dry)
                    self.assertEqual(code, EXIT_CLEAN, said)
                    self.assertIn(f'{ties} between Margaret Cole and Thomas Hartley off both records: ', said)
                person.run_unrelate(self.root, MARGARET, THOMAS)
                self.assertEqual([t[1] for t in self.listed(MARGARET) if t[0] == THOMAS],
                                 ['cousin'] if claims else [])
                self.assertEqual([t[1] for t in self.listed(THOMAS)], ['cousin'] if claims else [])

    def test_a_tie_the_corrected_claim_makes_now_is_not_among_them(self) -> None:
        # The two on the register were not married: he is her father.
        self.accepted(_claim(COUPLE, ctype='marriage', people=(MARGARET, THOMAS)))
        self.give(MARGARET, _entry(THOMAS, 'spouse', CID, more='    note: Ask Rose.\n'))
        code, said = self.run_cli(CID, '--type', 'relationship', '--role', f'child:{MARGARET}',
                                  '--role', f'parent:{THOMAS}')
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertIn('this takes the tie between Margaret Cole and Thomas Hartley off both records', said)
        person.run_unrelate(self.root, MARGARET, THOMAS)
        self.assertEqual(self.listed(MARGARET), [(THOMAS, 'parent', [CID])])

    def test_two_records_since_merged_have_nobody_to_take_off(self) -> None:
        self.accepted(_claim(f'  roles:\n    sibling: [{ADA}, {JOHN}]\n', ctype='relationship',
                             people=(ADA, JOHN)))
        self.give(ADA, _entry(JOHN, 'sibling', CID))
        merged = confirm.run_confirm_merge(self.root, person_merged=JOHN, into=ADA, reason='One girl.')
        self.assertTrue(merged.ok, merged.messages)
        code, said = self.run_cli(CID, '--status', 'disputed')
        self.assertEqual((code, self.listed(ADA)), (EXIT_CLEAN, [(ADA, 'sibling', [])]), said)
        self.assertNotIn('--remove', said)
        self.assertNotIn('still lists', said)

    def test_leaving_accepted_still_only_names_the_entry_with_the_command(self) -> None:
        self.accepted(_claim(f'  roles:\n    child: {ADA}\n    parent: {THOMAS}\n',
                             ctype='relationship', people=(ADA, THOMAS)))
        for dry in (('--dry-run',), ()):
            code, said = self.run_cli(CID, '--status', 'rejected', *dry)
            self.assertEqual(code, EXIT_CLEAN, said)
            self.assertIn(' as a parent, with no evidence now', said)
            self.assertEqual(said.count(' --remove '), 1, said)
            self.assertNotIn(TheTieMovesTests.OWN, said)        # no entry goes
        self.assertEqual(self.listed(ADA), [(THOMAS, 'parent', [])])
        self._paste_removal(said)
        self.assertEqual((self.listed(ADA), self.listed(THOMAS)), ([], []))


class AnotherClaimMakesItTooTests(_Corrections):
    """A second accepted claim says Thomas is Ada's father, and no record lists it.
    When the birth lets go of that tie, the second is cited in its place, as
    `fha lint --fix-applied` would: nobody is told the tie has no evidence, nor
    given a command that would be refused for that very claim."""

    def _start(self, indexed: bool, more: str = '') -> None:
        self.accepted(_claim(BIRTH) + WhatHeWroteStaysTests.SECOND.replace('suggested', 'accepted') + more)
        self.assertEqual(self.listed(ADA), [(MARGARET, 'parent', [CID]), (THOMAS, 'parent', [CID])])
        if indexed:
            index.build_index(self.root, {})

    def _whole(self, said: str) -> None:
        """Every command that takes a tie away runs, and lint has nothing to add."""
        for a, b in re.findall(r'person relate (p-\w+) --remove (p-\w+)', said):
            self.assertEqual(person.run_unrelate(self.root, a, b, dry_run=True).exit_code, EXIT_CLEAN)
        self.assertEqual([f for f in self.tie_findings() if f.code == 'W115'], [])

    def test_the_tools_entry_stays_and_cites_the_other(self) -> None:
        for indexed in (False, True):
            with self.subTest(indexed=indexed):
                self._start(indexed)
                for dry in (('--dry-run',), ()):
                    code, said = self.run_cli(CID, *TheTieMovesTests.TO_JOHN, *dry)
                    self.assertEqual(code, EXIT_CLEAN, said)
                    self.assertIn("Ada Hartley's record " + ('would list' if dry else 'now lists')
                                  + f' Thomas Hartley as a parent (claim {OTHER_CID}).', said)
                    self.assertNotIn('--remove', said)
                self.assertTrue(self.record(ADA).read_text(encoding='utf-8').endswith(
                    'relationships:\n' + _entry(THOMAS, 'parent', OTHER_CID) + '---\n'))
                self.assertEqual(self.listed(THOMAS), [(ADA, 'child', [OTHER_CID]), (JOHN, 'child', [CID])])
                self._whole(said)

    def test_his_entry_is_not_said_to_have_no_evidence(self) -> None:
        note = '    note: Ask Rose.\n'
        for argv in (TheTieMovesTests.TO_JOHN, ('--status', 'disputed'), ('--status', 'suggested')):
            with self.subTest(argv=argv):
                self._start(True)
                self.give(ADA, _entry(THOMAS, 'parent', CID, more=note))
                code, said = self.run_cli(CID, *argv)
                self.assertEqual(code, EXIT_CLEAN, said)
                self.assertTrue(self.record(ADA).read_text(encoding='utf-8').endswith(
                    _entry(THOMAS, 'parent', OTHER_CID, more=note) + '---\n'))
                self.assertNotIn('Thomas Hartley as a parent, with no evidence now', said)
                self._whole(said)

    def test_two_claims_set_aside_at_once(self) -> None:
        # The third still says so, until it goes with them.
        third = _claim(BIRTH).replace(CID, 'c-4444444444').replace('suggested', 'accepted')
        for ids, left in (((CID, OTHER_CID), ['c-4444444444']), ((CID, OTHER_CID, 'c-4444444444'), [])):
            with self.subTest(ids=ids):
                self._start(True, third)
                code, said = self.run_cli(*ids, '--status', 'disputed')
                self.assertEqual(code, EXIT_CLEAN, said)
                self.assertEqual(self.listed(ADA), [(MARGARET, 'parent', left), (THOMAS, 'parent', left)])
                self.assertEqual('with no evidence now' in said, not left)
                self._whole(said)

    def test_one_that_says_another_kind_of_tie_is_not_cited_for_it(self) -> None:
        self.accepted(_claim(BIRTH) + WhatHeWroteStaysTests.SECOND.replace(
            'suggested', 'accepted\n  subtype: step'))
        code, said = self.run_cli(CID, *TheTieMovesTests.TO_JOHN)
        self.assertEqual((code, self.listed(ADA)), (EXIT_CLEAN, []), said)

    def test_a_record_he_changed_since_the_index_was_made_counts(self) -> None:
        # He set the second claim to say it was not so, and typed in a third that is.
        self._start(True)
        third = _claim(BIRTH, status='accepted').replace(CID, 'c-4444444444')
        text = self.source.read_text(encoding='utf-8')
        self.source.write_text(text.replace('```yaml\n', f'```yaml\n{third}').replace(
            f'  id: {OTHER_CID}\n', f'  id: {OTHER_CID}\n  negated: true\n'), encoding='utf-8', newline='\n')
        code, said = self.run_cli(CID, *TheTieMovesTests.TO_JOHN)
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertEqual(self.listed(ADA), [(MARGARET, 'parent', ['c-4444444444']),
                                            (THOMAS, 'parent', ['c-4444444444'])])

    def test_every_source_is_read_only_when_the_index_is_out_of_date(self) -> None:
        # Seconds on a large archive, and the file this very command wrote does not count.
        real, read = _lib.walk_files, []
        with mock.patch.object(_lib, 'walk_files', side_effect=lambda root, *a, **k: (
                read.append(Path(root).name), real(root, *a, **k))[1]):
            for indexed in (True, False):
                self._start(indexed)
                read.clear()
                code, said = self.run_cli(CID, *TheTieMovesTests.TO_JOHN)
                self.assertEqual((code, self.listed(ADA)),
                                 (EXIT_CLEAN, [(THOMAS, 'parent', [OTHER_CID])]), said)
                self.assertEqual(read.count('sources'), 0 if indexed else 1)
                (self.root / '.cache/index.sqlite').unlink(missing_ok=True)


class OnlyWhatAToolWroteGoesTests(_Corrections):
    """An entry he typed gains a `claims:` line when the claim is accepted. It is
    still his: a correction takes the claim out of it and nothing else."""

    HIS = {
        'the very words a tool writes': _entry(MARGARET, 'parent'),
        'by name': '  - to: "[[Margaret Cole]]"\n    type: parent\n',
        'by id alone': f'  - to: "[[{MARGARET}]]"\n    type: parent\n',
        'his word for her': f'  - to: "[[{MARGARET}|Mother]]"\n    type: parent\n',
        'his quotes': f"  - to: '[[{MARGARET}|Margaret Cole]]'\n    type: parent\n",
        'his order': f'  - type: parent\n    to: "[[{MARGARET}|Margaret Cole]]"\n',
        'a subtype': f'  - to: "[[{MARGARET}|Margaret Cole]]"\n    type: parent\n'
                     '    subtype: biological\n',
        'his indent': f'  -   to: "[[{MARGARET}|Margaret Cole]]"\n      type: parent\n',
    }

    def test_an_entry_he_typed_keeps_every_line_but_the_claim(self) -> None:
        for how, typed in self.HIS.items():
            with self.subTest(how=how):
                self.holding(_claim(BIRTH))
                self.give(ADA, typed)
                done = claim.run_claim(self.root, claim_id=CID, status='accepted')
                self.assertEqual(done.exit_code, EXIT_CLEAN, done.messages)
                self.assertIn(CID, str(read_record(self.record(ADA))['meta']['relationships'][0]))
                for dry in (('--dry-run',), ()):
                    code, said = self.run_cli(CID, *TheTieMovesTests.TO_JOHN, *dry)
                    self.assertEqual(code, EXIT_CLEAN, said)
                    self.assertRegex(said, r"Ada Hartley's record (would )?still lists? Margaret "
                                           'Cole as a parent, with no evidence now')
                    self.assertRegex(said, f'person relate {ADA} --remove {MARGARET}')
                self.assertTrue(self.record(ADA).read_text(encoding='utf-8').endswith(
                    f'relationships:\n{typed}---\n'))
                self.assertEqual(self.listed(MARGARET), [(JOHN, 'child', [CID])])

    def test_the_word_for_the_bond_a_tool_wrote_goes_with_its_entry(self) -> None:
        self.accepted(_claim(f'  subtype: adoptive\n  roles:\n    child: {ADA}\n    parent: {THOMAS}\n',
                             ctype='relationship', people=(ADA, THOMAS)))
        self.assertIn('    subtype: adoptive\n', self.record(ADA).read_text(encoding='utf-8'))
        code, said = self.run_cli(CID, '--persons', f'{JOHN},{THOMAS}', '--role', f'child:{JOHN}',
                                  '--role', f'parent:{THOMAS}')
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertEqual((self.listed(ADA), self.listed(JOHN)), ([], [(THOMAS, 'parent', [CID])]))

    def test_an_entry_that_leaves_out_the_claims_word_for_the_bond_stays(self) -> None:
        # The claim says adoptive. He listed Thomas as a parent and cited it.
        self.accepted(_claim(f'  subtype: adoptive\n  roles:\n    child: {ADA}\n    parent: {THOMAS}\n',
                             ctype='relationship', people=(ADA, THOMAS)))
        self.give(ADA, _entry(THOMAS, 'parent', CID))
        code, said = self.run_cli(CID, '--persons', f'{JOHN},{THOMAS}', '--role', f'child:{JOHN}',
                                  '--role', f'parent:{THOMAS}')
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertEqual((self.listed(ADA), self.listed(THOMAS)),
                         ([(THOMAS, 'parent', [])], [(JOHN, 'child', [CID])]))
        self.assertIn(f'person relate {ADA} --remove {THOMAS}', said)

    def test_no_longer_lists_is_said_only_when_it_is_so(self) -> None:
        # He has Margaret there a second time: by name, as a guess, or citing the claim as well.
        mine = '  - to: "[[Margaret Cole]]"\n    type: parent\n    note: Ask Rose.\n'
        for his in (mine, _entry(MARGARET, 'parent', more='    status: hypothesis\n'),
                    f'{mine}    claims:\n      - "[[{CID}]]"\n'):
            with self.subTest(his=his):
                self.accepted(_claim(BIRTH))
                self.give(ADA, _entry(MARGARET, 'parent', CID) + _entry(THOMAS, 'parent', CID) + his)
                code, said = self.run_cli(CID, *TheTieMovesTests.TO_JOHN)
                self.assertEqual(code, EXIT_CLEAN, said)
                self.assertEqual(self.record(ADA).read_text(encoding='utf-8').count('type: parent'), 1)
                self.assertNotIn('no longer lists Margaret Cole', said)
                self.assertEqual(said.count(f"Ada Hartley's record no longer cites claim {CID} for "
                                            'Margaret Cole (a parent).'), 1, said)
                self.assertIn("Ada Hartley's record no longer lists Thomas Hartley as a parent", said)

    def test_a_word_he_wrote_for_the_bond_keeps_the_entry(self) -> None:
        # The register does not say adopted, and he does.
        for named in ((), ('--type', 'birth')):
            with self.subTest(named=named):
                self.accepted(_claim(BIRTH))
                self.give(ADA, _entry(MARGARET, 'parent', CID).replace(
                    '    claims:', '    subtype: adoptive\n    claims:') + _entry(THOMAS, 'parent', CID))
                code, said = self.run_cli(CID, *named, *TheTieMovesTests.TO_JOHN)
                self.assertEqual(code, EXIT_CLEAN, said)
                self.assertTrue(self.record(ADA).read_text(encoding='utf-8').endswith(
                    f'relationships:\n  - to: "[[{MARGARET}|Margaret Cole]]"\n    type: parent\n'
                    '    subtype: adoptive\n---\n'), self.record(ADA).read_text(encoding='utf-8'))
                self.assertIn(f'person relate {ADA} --remove {MARGARET}', said)

    def test_an_entry_a_second_claim_joined_later_is_kept_for_it(self) -> None:
        self.accepted(_claim(BIRTH))
        self.give(ADA, _entry(MARGARET, 'parent', CID, OTHER_CID) + _entry(THOMAS, 'parent', CID))
        code, said = self.run_cli(CID, *TheTieMovesTests.TO_JOHN)
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertEqual(self.listed(ADA), [(MARGARET, 'parent', [OTHER_CID])])


class HisTieStaysHisTests(_Corrections):
    """He listed Margaret as Ada's mother long before the birth was found. The
    accept writes the claim under his entry as a list, which no tool does in an
    entry of its own, so no correction takes his tie for one."""

    HERS = _entry(MARGARET, 'parent')
    ONE = f'      - "[[{CID}]]"\n'
    REGISTER = f'      - "[[{OTHER_CID}]]"  # the register\n'

    def _block(self, pid: str = ADA) -> str:
        text = self.record(pid).read_text(encoding='utf-8')
        return text.split('relationships:\n', 1)[1].removesuffix('---\n')

    def _accept_onto(self, entry: str) -> str:
        self.holding(_claim(BIRTH))
        self.give(ADA, entry)
        code, said = self.run_cli(CID, '--status', 'accepted')
        self.assertEqual(code, EXIT_CLEAN, said)
        return self._block()

    def test_the_claim_goes_under_his_entry_as_a_list(self) -> None:
        hers, one = self.HERS, self.ONE
        level = self.REGISTER.replace('      -', '    -')
        ways = {
            'no claims': (hers, f'{hers}    claims:\n{one}'),
            'an empty list': (f'{hers}    claims: []  # none yet\n',
                              f'{hers}    claims:  # none yet\n{one}'),
            'nothing under the key': (f'{hers}    claims:\n    note: Ask Rose.\n',
                                      f'{hers}    claims:\n{one}    note: Ask Rose.\n'),
            'a list of his own': (f'{hers}    claims:\n{self.REGISTER}',
                                  f'{hers}    claims:\n{self.REGISTER}{one}'),
            'its dashes level with the key': (f'{hers}    claims:\n{level}',
                                              f'{hers}    claims:\n{level}{one[2:]}'),
            'one link and no list': (f'{hers}    claims: "[[{OTHER_CID}]]"\n',
                                     f'{hers}    claims:\n      - "[[{OTHER_CID}]]"\n{one}'),
        }
        for how, (typed, then) in ways.items():
            with self.subTest(how=how):
                # The tie to Thomas is the tool's own entry, on one line.
                self.assertEqual(self._accept_onto(typed), then + _entry(THOMAS, 'parent', CID))
                code, said = self.run_cli(CID, *TheTieMovesTests.TO_JOHN)
                self.assertEqual(code, EXIT_CLEAN, said)
                self.assertEqual([t[:2] for t in self.listed(ADA)], [(MARGARET, 'parent')])
                self.assertIn(f"Ada Hartley's record no longer cites claim {CID} for Margaret Cole", said)
                self.assertIn("Ada Hartley's record no longer lists Thomas Hartley as a parent", said)

    def test_one_line_comes_out_and_what_he_noted_stays(self) -> None:
        mine = (f'{self.HERS}    claims:\n      # what says so\n'
                f'      - "[[{CID}]]"  # seen in Reading\n{self.REGISTER}')
        self.accepted(_claim(BIRTH))
        self.give(ADA, mine)
        code, said = self.run_cli(CID, '--status', 'disputed')
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertEqual(self._block(), mine.replace(f'- "[[{CID}]]"  ', ''))

    def test_the_check_that_adds_missing_claims_does_the_same(self) -> None:
        self.holding(_claim(BIRTH, status='accepted'))
        self.give(ADA, self.HERS)
        lint.run_lint(self.root, {}, fix_applied=True)
        self.assertEqual(self._block(),
                         f'{self.HERS}    claims:\n{self.ONE}' + _entry(THOMAS, 'parent', CID))

    def test_his_entry_and_a_tools_folded_into_one_are_his(self) -> None:
        for first in (self.HERS, _entry(MARGARET, 'parent', OTHER_CID)):
            with self.subTest(first=first):
                self.accepted(_claim(BIRTH))
                self.give(ADA, first + (self.HERS if OTHER_CID in first
                                        else _entry(MARGARET, 'parent', OTHER_CID)))
                text, folded = _lib.collapse_relationship_entries(
                    self.record(ADA).read_text(encoding='utf-8'))
                self.assertEqual(folded, 1)
                self.assertIn(f'relationships:\n{self.HERS}    claims:\n      - "[[{OTHER_CID}]]"\n---\n',
                              text)

    def test_a_merge_of_two_records_keeps_it_his(self) -> None:
        # He typed it on the record that turned out to be Ada's too.
        self.holding(_claim(BIRTH.replace(ADA, JOHN), people=(JOHN, MARGARET, THOMAS)))
        self.give(JOHN, self.HERS)
        code, said = self.run_cli(CID, '--status', 'accepted')
        self.assertEqual(code, EXIT_CLEAN, said)
        merged = confirm.run_confirm_merge(self.root, person_merged=JOHN, into=ADA, reason='One girl.')
        self.assertTrue(merged.ok, merged.messages)
        self.assertEqual(self.listed(ADA), [(MARGARET, 'parent', [CID]), (THOMAS, 'parent', [CID])])
        code, said = self.run_cli(CID, '--persons', f'{ADA},{THOMAS}',
                                  '--role', f'child:{ADA}', '--role', f'parent:{THOMAS}')
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertEqual(self.listed(ADA), [(MARGARET, 'parent', []), (THOMAS, 'parent', [CID])])

    def test_an_editor_that_rewrites_the_header_only_makes_it_his(self) -> None:
        self.accepted(_claim(BIRTH))
        self.give(ADA, self._block().replace(f' ["[[{CID}]]"]\n', f'\n{self.ONE}', 1))
        code, said = self.run_cli(CID, *TheTieMovesTests.TO_JOHN)
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertEqual(self._block(), self.HERS)

    def test_with_windows_line_endings_and_obsidian_links(self) -> None:
        self.in_obsidian(_claim(BIRTH))
        hers = self.HERS.replace(MARGARET, f'cole__margaret_{MARGARET}')
        self.give(ADA, hers)
        path = self.record(ADA)
        path.write_bytes(path.read_bytes().replace(b'\n', b'\r\n'))
        code, said = self.run_cli(CID, '--status', 'accepted')
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertRegex(self._block(), f'{re.escape(hers)}    claims:\n      - "\\[\\[.*{CID}.*\\]\\]"\n')
        self.assertIn((MARGARET, 'parent', [CID]), self.listed(ADA))
        code, said = self.run_cli(CID, *TheTieMovesTests.TO_JOHN)
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertEqual(self._block(), hers)
        self.assertEqual(path.read_bytes().count(b'\n'), path.read_bytes().count(b'\r\n'))


class WhatTheClaimNeverMadeTests(_Corrections):
    """He cites a certificate on ties he typed himself. The archive makes no
    tie from such a record, so no change to it touches what he wrote."""

    FAMILY = (ADA, MARGARET, THOMAS)
    # What kind of record: its parts, who is on it, and the (child, parent)
    # ties he cites it for.
    KINDS = {
        'death': (f'  roles:\n    deceased: {ADA}\n    parent: [{THOMAS}, {MARGARET}]\n', FAMILY,
                  ((ADA, MARGARET), (ADA, THOMAS))),
        'census': (f'  roles:\n    household_member: [{ADA}, {MARGARET}, {THOMAS}]\n', FAMILY,
                   ((ADA, MARGARET), (ADA, THOMAS))),
        'occupation': (f'  roles:\n    subject: {THOMAS}\n    witness: [{ADA}, {MARGARET}]\n', FAMILY,
                       ((ADA, THOMAS),)),
        'event': (f'  roles:\n    subject: [{ADA}, {MARGARET}, {THOMAS}]\n', FAMILY,
                  ((ADA, MARGARET), (ADA, THOMAS))),
        'marriage': (f'  roles:\n    spouse: [{JOHN}, {MARGARET}]\n    parent: {THOMAS}\n',
                     (JOHN, MARGARET, THOMAS), ((JOHN, THOMAS),)),
    }

    def _cited(self, ctype: str, *also: str) -> dict[str, str]:
        """An accepted claim, cited by hand on both records of each of its
        ties, in the very words a tool writes, beside the claims `also`."""
        roles, people, ties = self.KINDS[ctype]
        proof = _claim(BIRTH).replace(CID, OTHER_CID) if also else ''
        self.accepted(_claim(roles, ctype=ctype, people=people) + proof)
        for pid in people:
            his = ''.join(_entry(b if a == pid else a, 'parent' if a == pid else 'child', *also, CID)
                          for a, b in ties if pid in (a, b))
            couple = [p for p in (JOHN, MARGARET) if p != pid]
            self.give(pid, (_entry(couple[0], 'spouse', CID)
                            if ctype == 'marriage' and pid != THOMAS else '') + his)
        return self.people_text()

    def test_no_change_to_it_touches_what_he_wrote(self) -> None:
        for ctype, (roles, people, _ties) in self.KINDS.items():
            same = ('--persons', ','.join(people))
            parts = [word for part, who in re.findall(r'(\w+): \[?(p-[^\n\]]+)', roles)
                     for word in ('--role', f'{part}:{who.replace(", ", ",")}')]
            for argv in ((*same, '--date', '1901'), (*same, '--type', ctype), tuple(parts),
                         ('--notes', 'Read again.'), ('--status', 'accepted')):
                for also in ((), (OTHER_CID,)) if ctype == 'death' else ((),):
                    with self.subTest(ctype=ctype, argv=argv, also=also):
                        before = self._cited(ctype, *also)
                        code, said = self.run_cli(CID, *argv)
                        self.assertEqual(code, EXIT_CLEAN, said)
                        self.assertEqual(self.people_text(), before)

    def test_a_new_date_from_the_page_touches_nothing(self) -> None:
        # Its form sends every field it shows, changed or not.
        for ctype, (_roles, people, _ties) in self.KINDS.items():
            with self.subTest(ctype=ctype):
                before = self._cited(ctype)
                index.build_index(self.root, {})
                state = serve.ServeState(self.root, _lib.load_fha_yaml(self.root), 0)
                _status, payload = serve.run_api_run(state, 'claim.review', {
                    'claim_id': CID, 'claim_type': ctype, 'value': f'a {ctype} record',
                    'date': '1901', 'persons': ','.join(people)}, False)
                self.assertTrue(payload['ok'], payload['messages'])
                self.assertEqual(self.only_claim()['date'], 1901)
                self.assertEqual(self.people_text(), before)

    def test_what_still_cites_it_is_named_once_with_the_command(self) -> None:
        his = _entry(MARGARET, 'parent', CID)
        for argv in (('--persons', f'{ADA},{THOMAS}'), ('--type', 'residence'), ('--type', 'census')):
            for dry in (('--dry-run',), ()):
                with self.subTest(argv=argv, dry=dry):
                    self.accepted(_claim(ctype='census', people=(ADA, MARGARET)))
                    self.give(ADA, his)
                    code, said = self.run_cli(CID, *argv, *dry)
                    self.assertEqual(code, EXIT_CLEAN, said)
                    self.assertTrue(self.record(ADA).read_text(encoding='utf-8').endswith(his + '---\n'))
                    self.assertEqual(said.count(
                        f"Ada Hartley's record {'would still list' if dry else 'still lists'} Margaret "
                        f'Cole as a parent, citing {CID}, which does not say so.'), 1, said)
                    self.assertEqual(said.count(f'person relate {ADA} --remove {MARGARET}'), 1, said)
        # Beside the birth that does prove it: named, with nothing to take away.
        self.accepted(_claim(ctype='census', people=(ADA, MARGARET))
                      + _claim(BIRTH).replace(CID, OTHER_CID))
        self.give(ADA, _entry(MARGARET, 'parent', OTHER_CID, CID))
        code, said = self.run_cli(CID, '--persons', f'{ADA},{THOMAS}')
        self.assertIn(f'Margaret Cole as a parent, citing {CID}, which does not say so.', said)
        self.assertNotIn('--remove', said)
        # Nor when that birth is on no record: the command would be refused for it.
        self.accepted(_claim(ctype='census', people=(ADA, MARGARET))
                      + _claim(BIRTH, status='accepted').replace(CID, OTHER_CID))
        self.give(ADA, his)
        code, said = self.run_cli(CID, '--persons', f'{ADA},{THOMAS}')
        self.assertIn(f'Margaret Cole as a parent, citing {CID}, which does not say so.', said)
        self.assertNotIn('--remove', said)
        self.accepted(_claim(ctype='census', people=(ADA, MARGARET)))
        self.give(ADA, his)
        done = person.run_unrelate(self.root, ADA, MARGARET)
        self.assertEqual((done.exit_code, self.listed(ADA)), (EXIT_CLEAN, []), done.messages)

    def test_a_record_that_does_say_so_is_not_called_silent(self) -> None:
        # The death certificate names her parents. It makes no tie, and says one.
        for ctype in ('death', 'marriage'):
            with self.subTest(ctype=ctype):
                before = self._cited(ctype)
                code, said = self.run_cli(CID, '--type', ctype)
                self.assertEqual((code, self.people_text()), (EXIT_CLEAN, before), said)
                self.assertNotIn('does not say so', said)
        # An obituary with two brothers in it, and a census with their two nieces.
        for ctype, parts in (('death', f'deceased: {ADA}\n    sibling: [{JOHN}, {THOMAS}]'),
                             ('census', f'head: {JOHN}\n    child: [{ADA}, {THOMAS}]')):
            self.accepted(_claim(f'  roles:\n    {parts}\n', ctype=ctype, people=(ADA, JOHN, THOMAS)))
            self.give(ADA, _entry(THOMAS, 'sibling', CID)
                      + _entry(JOHN, 'sibling' if ctype == 'death' else 'parent', CID))
            code, said = self.run_cli(CID, '--type', ctype)
            self.assertEqual(code, EXIT_CLEAN, said)
            self.assertNotIn('does not say so', said)
        # One that names Ada as a parent, of John, does not give her Margaret for one.
        self.accepted(_claim(f'  roles:\n    deceased: {JOHN}\n    parent: {ADA}\n    informant: {MARGARET}\n',
                             ctype='death', people=(JOHN, ADA, MARGARET)))
        self.give(ADA, _entry(MARGARET, 'parent', CID))
        code, said = self.run_cli(CID, '--type', 'death')
        self.assertIn(f'Margaret Cole as a parent, citing {CID}, which does not say so.', said)
        before = self._cited('marriage')
        code, said = self.run_cli(CID, '--persons', f'{JOHN},{MARGARET}', '--role',
                                  f'spouse:{JOHN},{MARGARET}')
        self.assertEqual((code, self.people_text()), (EXIT_CLEAN, before), said)
        self.assertIn(f"John Hartley's record still lists Thomas Hartley as a parent, citing {CID}, "
                      'which does not say so.', said)

    def test_a_friend_or_a_brother_is_his_too(self) -> None:
        # No tool writes such an entry, and a census that names the two does
        # not say it. The claim leaves one only when it said that very word.
        for role, subtype in (('friend', '  subtype: friend\n'), ('sibling', '')):
            parts = f'{subtype}  roles:\n    {role}: [{ADA}, {JOHN}]\n'
            for ctype, roles in (('census', ''), ('relationship', parts)):
                with self.subTest(role=role, ctype=ctype):
                    self.accepted(_claim(roles, ctype=ctype, people=(ADA, JOHN)))
                    self.give(ADA, _entry(JOHN, role, CID))
                    refused = person.run_unrelate(self.root, ADA, JOHN, dry_run=True)
                    self.assertEqual(refused.data['status'], 'refused' if roles else 'dry-run')
                    code, said = self.run_cli(CID, '--type', ctype, '--persons', f'{ADA},{JOHN}')
                    self.assertEqual(code, EXIT_CLEAN, said)
                    self.assertEqual('does not say so' in said, (role, ctype) == ('sibling', 'census'))
                    code, said = self.run_cli(
                        CID, '--persons', f'{ADA},{THOMAS}',
                        *(('--role', f'{role}:{ADA},{THOMAS}') if roles else ()))
                    self.assertEqual(code, EXIT_CLEAN, said)
                    self.assertEqual(self.listed(ADA), [(JOHN, role, [] if roles else [CID])])
                    self.assertEqual(said.count(f'citing {CID}, which does not say so.'), 0 if roles else 1)
                    self.assertEqual(said.count(f'person relate {ADA} --remove {JOHN}'), 1, said)
                    person.run_unrelate(self.root, ADA, JOHN)
                    self.assertEqual(self.listed(ADA), [])

    def test_a_date_fix_and_a_second_accept_read_nobodys_record(self) -> None:
        # Seconds each in an archive of thousands of people, for nothing.
        self.accepted(_claim(BIRTH))
        with mock.patch.object(claim, 'read_person_records', side_effect=AssertionError):
            for argv in (('--type', 'birth', '--persons', ','.join(self.FAMILY), '--date', '1888'),
                         ('--status', 'accepted')):
                code, said = self.run_cli(CID, *argv)
                self.assertEqual(code, EXIT_CLEAN, said)


class ListsAtTheMarginTests(_Corrections):
    """`- to: …` with its dash at the margin is the same list to YAML, so it is
    the same list to the tools."""

    def _flush(self, *pids: str) -> None:
        for pid in pids or tuple(_NAMES):
            path = self.record(pid)
            head, block = path.read_text(encoding='utf-8').split('relationships:\n', 1)
            path.write_text(f'{head}relationships:\n' + re.sub('^  ', '', block, flags=re.M),
                            encoding='utf-8', newline='\n')

    def test_the_tie_moves(self) -> None:
        self.accepted(_claim(BIRTH))
        self._flush(ADA, MARGARET, THOMAS)
        code, said = self.run_cli(CID, *TheTieMovesTests.TO_JOHN)
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertIn('relationships: []\n', self.record(ADA).read_text(encoding='utf-8'))
        self.assertEqual(self.listed(JOHN), [(MARGARET, 'parent', [CID]), (THOMAS, 'parent', [CID])])
        for parent in (MARGARET, THOMAS):
            self.assertEqual(self.listed(parent), [(JOHN, 'child', [CID])])
        self.assertEqual(self.tie_findings(), [])

    def test_accepting_adds_to_it_and_disputing_takes_out(self) -> None:
        self.holding(_claim(BIRTH))
        his = f'- to: "[[{JOHN}|John Hartley]]"\n  type: sibling\n\n# her parents\n'
        self.give(ADA, his)
        code, said = self.run_cli(CID, '--status', 'accepted')
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertTrue(self.record(ADA).read_text(encoding='utf-8').endswith(
            f'- to: "[[{JOHN}|John Hartley]]"\n  type: sibling\n'
            f'- to: "[[{MARGARET}|Margaret Cole]]"\n  type: parent\n  claims: ["[[{CID}]]"]\n'
            f'- to: "[[{THOMAS}|Thomas Hartley]]"\n  type: parent\n  claims: ["[[{CID}]]"]\n'
            '\n# her parents\n---\n'), self.record(ADA).read_text(encoding='utf-8'))
        code, said = self.run_cli(CID, '--status', 'disputed')
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertEqual([t[2] for t in self.listed(ADA)], [[], [], []])

    def test_every_other_way_of_writing_the_claims_is_edited(self) -> None:
        ways = {
            'dashes at the margin': f'  claims:\n  - "[[{CID}]]"  # the register\n',
            'dashes one step in': f'  claims:\n    - "[[{CID}]]"\n',
            'brackets over two lines': f'  claims: ["[[{CID}]]",\n    "[[{OTHER_CID}]]"]\n',
            'the key in quotes': f'  "claims": ["[[{CID}]]"]\n',
        }
        for how, cited in ways.items():
            for step in ('', '  '):
                with self.subTest(how=how, step=step):
                    self.accepted(_claim(BIRTH))
                    entry = f'- to: "[[{MARGARET}|Margaret Cole]]"\n  type: parent\n{cited}'
                    self.give(ADA, re.sub('^', step, entry, flags=re.M).removesuffix(step))
                    code, said = self.run_cli(CID, *TheTieMovesTests.TO_JOHN)
                    self.assertEqual(code, EXIT_CLEAN, said)
                    left = [t for t in self.listed(ADA) if CID in t[2]]
                    self.assertEqual(left, [], self.record(ADA).read_text(encoding='utf-8'))
                    self.assertIn("Ada Hartley's record no longer cites", said)
                    if '#' in cited:
                        self.assertIn('# the register',
                                      self.record(ADA).read_text(encoding='utf-8'))

    def test_an_entry_no_tool_can_edit_is_named(self) -> None:
        one = f'  - {{to: "[[{MARGARET}|Margaret Cole]]", type: parent, claims: ["[[{CID}]]"]}}\n'
        two = one.replace(MARGARET, THOMAS).replace('Margaret Cole', 'Thomas Hartley')
        flow = f'[{{to: "[[{MARGARET}]]", type: parent, claims: "[[{CID}]]"}}]'
        for how in ('one entry', 'both', 'the whole list'):
            with self.subTest(how=how):
                self.accepted(_claim(BIRTH))
                self.give(ADA, one + (two if how == 'both' else _entry(THOMAS, 'parent', CID)))
                if how == 'the whole list':
                    path = self.record(ADA)
                    text = path.read_text(encoding='utf-8')
                    path.write_text(text[:text.index('relationships:')]
                                    + f'relationships: {flow}\n---\n', encoding='utf-8')
                code, said = self.run_cli(CID, *TheTieMovesTests.TO_JOHN)
                self.assertEqual(code, EXIT_WARNINGS, said)
                left = [ln for ln in said.splitlines() if 'still cites' in ln]
                self.assertEqual(len(left), 1, said)
                self.assertIn("Ada Hartley's record", left[0])
                self.assertIn('Margaret Cole (a parent)', left[0])
                self.assertEqual('Thomas Hartley (a parent)' in left[0], how == 'both')
                self.assertIn('by hand', left[0])
                if how == 'one entry':
                    self.assertEqual(self.listed(ADA), [(MARGARET, 'parent', [CID])])

    def test_a_guess_goes_in_and_comes_off_again(self) -> None:
        self.holding('')
        self.give(ADA, f'- to: "[[{JOHN}|John Hartley]]"\n  type: sibling\n')
        before = self.people_text()
        done = person.run_relate(self.root, ADA, 'parent', THOMAS)
        self.assertEqual(done.exit_code, EXIT_CLEAN, done.messages)
        self.assertEqual([t[:2] for t in self.listed(ADA)], [(JOHN, 'sibling'), (THOMAS, 'parent')])
        done = person.run_unrelate(self.root, ADA, THOMAS)
        self.assertEqual(done.exit_code, EXIT_CLEAN, done.messages)
        self.assertEqual(self.people_text(), before)


class AnotherKindOfRecordTests(_Corrections):
    """`subtype:` says what kind of marriage, tie or event it was, so it goes
    with a new `--type` only where it still means something (SPEC §8.2)."""

    TIE = f'  roles:\n    child: {ADA}\n    parent: {THOMAS}\n'

    def _retype(self, was: str, word: str, now: str, *argv: str) -> tuple[str, str | None]:
        """(what is said, the subtype then on the claim) after `--type now`."""
        people, roles = ((MARGARET, THOMAS), COUPLE) if was == 'marriage' else ((ADA, THOMAS), self.TIE)
        self.accepted(_claim(f'  subtype: {word}   # on the back\n{roles}', ctype=was, people=people))
        before = (self.source.read_bytes(), self.people_text())
        told = {}
        for dry in (('--dry-run',), ()):
            code, said = self.run_cli(CID, '--type', now, *argv, *dry)
            self.assertEqual(code, EXIT_CLEAN, said)
            told[dry] = [ln.removeprefix('[dry-run]').strip() for ln in said.splitlines()
                         if ' now none' in ln or ' went too' in ln]
            if dry:
                self.assertEqual((self.source.read_bytes(), self.people_text()), before)
        self.assertEqual(*told.values())
        return said, self.only_claim().get('subtype')

    def test_a_word_for_the_marriage_does_not_become_the_parents_tie(self) -> None:
        said, left = self._retype('marriage', 'civil', 'birth', '--persons', f'{ADA},{THOMAS}',
                                  '--role', f'child:{ADA}', '--role', f'parent:{THOMAS}')
        self.assertIsNone(left)
        self.assertIn('subtype was civil, now none: the word does not fit type birth', said)
        self.assertIn('subtype: went too: # on the back', said)
        self.assertEqual(self.record(ADA).read_text(encoding='utf-8').split('relationships:\n')[1],
                         _entry(THOMAS, 'parent', CID) + '---\n')

    def test_where_the_word_still_fits_it_stays(self) -> None:
        cases = (
            ('relationship', 'adoptive', 'birth', True), ('birth', 'adoptive', 'relationship', True),
            ('relationship', 'friend', 'birth', False), ('relationship', 'half', 'birth', False),
            ('relationship', 'adoptive', 'baptism', False), ('birth', 'home', 'relationship', False),
            ('event', 'visit', 'note', True), ('event', 'visit', 'residence', False),
            ('relationship', 'friend', 'event', False), ('marriage', 'civil', 'event', True),
            ('marriage', 'civil', 'relationship', False), ('marriage', 'civil', 'marriage', True),
            # A word of his own stays wherever it is not read as something else.
            ('event', 'deacon', 'occupation', True), ('marriage', 'civil', 'divorce', True),
            ('relationship', 'friend', 'occupation', False),
        )
        for was, word, now, stays in cases:
            with self.subTest(was=was, word=word, now=now):
                said, left = self._retype(was, word, now)
                self.assertEqual(left, word if stays else None)
                self.assertEqual(f'subtype was {word}' in said, not stays, said)
                self.assertEqual('# on the back' in self.source.read_text(encoding='utf-8'), stays)
                self.assertEqual(self.tie_findings(), [])
                if (now, stays) == ('birth', True):
                    self.assertIn('subtype: adoptive', self.record(ADA).read_text(encoding='utf-8'))

    def test_a_word_that_stays_on_the_claim_stays_on_the_records(self) -> None:
        self.accepted(_claim(f'  subtype: divorced\n{COUPLE}', ctype='relationship',
                             people=(MARGARET, THOMAS)))
        before = self.people_text()
        code, said = self.run_cli(CID, '--type', 'marriage')
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertEqual((self.only_claim()['subtype'], self.people_text()), ('divorced', before))
        self.assertNotIn('divorced', said)


class LockedRecordTests(_Corrections):
    """One person's record is open in another program. Everything else is
    written, and he is told which record was not and what to do about it."""

    def _locked(self, pid: str):
        real = claim.write_text_exact_atomic

        def write(path, text):
            if pid in str(path):
                raise PermissionError('open in another program')
            return real(path, text)
        return mock.patch.object(claim, 'write_text_exact_atomic', side_effect=write)

    def _with_one_locked(self, start, check, *argv: str) -> None:
        """Run `argv` with one record locked, for each record it changes, then
        `check(who, what was said, every record as it should be)`."""
        start()
        before = self.people_text()
        code, said = self.run_cli(*argv)
        self.assertEqual(code, EXIT_CLEAN, said)
        whole = self.people_text()
        changed = [p for p in _NAMES if any(p in name and before[name] != text
                                            for name, text in whole.items())]
        self.assertGreater(len(changed), 1)
        for pid in changed:
            with self.subTest(argv=argv, locked=_NAMES[pid]):
                start()
                with self._locked(pid):
                    code, said = self.run_cli(*argv)
                self.assertEqual(code, EXIT_WARNINGS, said)
                name = self.record(pid).name
                self.assertEqual(self.people_text(), {**whole, name: before[name]})
                self.assertIn(f'{name} could not be written', said)
                self.assertNotIn(f"{_NAMES[pid]}'s record now lists", said)
                check(pid, said, whole)

    def test_a_correction_points_to_the_check_that_lists_the_rest(self) -> None:
        # Given again, it can find nothing to change: a new type is on the claim already.
        birth, couple = _claim(BIRTH), _claim(COUPLE, ctype='marriage', people=(MARGARET, THOMAS))
        for was, now in ((birth, TheTieMovesTests.TO_JOHN), (birth, ('--type', 'census')),
                         (couple, ('--type', 'residence'))):
            self._with_one_locked(lambda was=was: self.accepted(was), self._listed_by_lint, CID, *now)

    def test_a_correction_given_again_names_what_is_left(self) -> None:
        def again(pid: str, said: str, whole: dict) -> None:
            code, said = self.run_cli(*argv)
            self.assertEqual(code, EXIT_CLEAN, said)
            self.assertEqual(said.count(f', citing {CID}, which does not say so.'), left.get(pid, 1), said)
            for a, b in re.findall(r'person relate (p-\w+) --remove (p-\w+)', said):
                self.assertEqual(person.run_unrelate(self.root, a, b).exit_code, EXIT_CLEAN)
            self.assertEqual(self.people_text(), whole)

        birth, couple = _claim(BIRTH), _claim(COUPLE, ctype='marriage', people=(MARGARET, THOMAS))
        for was, now, left in (
                (birth, TheTieMovesTests.TO_JOHN, {ADA: 2, JOHN: 0}),
                (birth, (*TheTieMovesTests.TO_JOHN, '--status', 'accepted'), {ADA: 2, JOHN: 0}),
                # They stay on the record, in another part.
                (birth, ('--role', f'child:{ADA}', '--role', f'informant:{MARGARET},{THOMAS}'), {ADA: 2}),
                (couple, ('--role', f'spouse:{MARGARET},{JOHN}', '--role', f'witness:{THOMAS}'), {JOHN: 0})):
            argv = (CID, *now)
            self._with_one_locked(lambda was=was: self.accepted(was), again, *argv)

    def test_accepting_points_to_the_check_that_adds_the_rest(self) -> None:
        both = _claim(f'  roles:\n    child: {ADA}\n    parent: {MARGARET}\n', people=(ADA, MARGARET))
        both += _claim(COUPLE, ctype='marriage', people=(MARGARET, THOMAS)).replace(CID, OTHER_CID)

        def fixed(_pid: str, said: str, whole: dict) -> None:
            self.assertIn('fha lint --fix-applied', said)
            lint.run_lint(self.root, {}, fix_applied=True)
            self.assertEqual(self.people_text(), whole)

        for ids in ((CID,), (CID, OTHER_CID)):
            self._with_one_locked(lambda: self.holding(both), fixed, *ids, '--status', 'accepted')

    def _listed_by_lint(self, pid: str, said: str, _whole: dict) -> None:
        self.assertIn('then run `fha lint`, which lists what is left to put right there', said)
        self.assertIn(self.record(pid).name, str([f.path for f in self.tie_findings()]))

    def test_leaving_accepted_points_to_the_check_that_lists_the_rest(self) -> None:
        for status in ('disputed', 'suggested'):
            self._with_one_locked(lambda: self.accepted(_claim(BIRTH)), self._listed_by_lint, CID,
                                  '--status', status)

    def test_a_new_claim(self) -> None:
        self.holding('')
        with self._locked(MARGARET):
            code, said = self.mint('birth', '--role', f'child:{ADA}', '--role', f'parent:{MARGARET}')
        self.assertEqual(code, EXIT_WARNINGS, said)
        cid = str(self.only_claim()['id'])
        self.assertEqual((self.listed(ADA), self.listed(MARGARET)), ([(MARGARET, 'parent', [cid])], []))
        self.assertNotIn('same command', said)      # that would record a second birth
        self.assertIn('fha lint --fix-applied', said)

    def test_a_record_that_does_not_read_is_named(self) -> None:
        self.holding(_claim(BIRTH))
        path = self.record(MARGARET)
        path.write_text(path.read_text(encoding='utf-8').replace('name: Margaret', 'name: "Margaret'),
                        encoding='utf-8')
        code, said = self.run_cli(CID, '--status', 'accepted')
        self.assertEqual(code, EXIT_WARNINGS, said)
        self.assertIn(f'{path.name} could not be read', said)
        self.assertIn('fha lint', said)

    def test_his_own_citations_stay_when_he_only_accepts_again(self) -> None:
        # Nothing was said about who is on it, so what he wrote is not touched.
        self.accepted(_claim(BIRTH))
        his = _entry(JOHN, 'child', CID)
        self.give(ADA, _entry(MARGARET, 'parent', CID) + _entry(THOMAS, 'parent', CID) + his)
        before = self.people_text()
        code, said = self.run_cli(CID, '--status', 'accepted')
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertEqual(self.people_text(), before)


class EventsTests(_Corrections):
    def _event(self, subjects: str, people: tuple[str, ...], claims: tuple[str, ...] = (CID,)) -> Path:
        path = self.root / f'events/1888/birth_{EVENT}.md'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            f'---\nid: {EVENT}\ntitle: A birth on the farm\ntype: birth\n{subjects}people:\n'
            + ''.join(f'  - "[[{p}|{_NAMES[p]}]]"\n' for p in people)
            + 'claims:\n' + ''.join(f'  - "[[{c}]]"\n' for c in claims)
            + 'created: 2026-01-01\n---\n\n## Story\n', encoding='utf-8', newline='\n')
        return path

    def _to_john(self) -> str:
        code, said = self.run_cli(CID, *TheTieMovesTests.TO_JOHN)
        self.assertEqual(code, EXIT_CLEAN, said)
        return said

    def test_an_event_still_naming_the_old_person_is_said_with_the_command(self) -> None:
        self.accepted(_claim(BIRTH))
        path = self._event('subjects:\n' + f'  - "[[{MARGARET}]]"\n', (MARGARET, ADA))
        before = path.read_bytes()
        said = self._to_john()
        self.assertEqual(path.read_bytes(), before)
        self.assertIn('A birth on the farm', said)
        self.assertIn(f'event remove {EVENT} --person {ADA}', said)
        result = event.run_event_remove(self.root, EVENT, people=[ADA])
        self.assertEqual(result.exit_code, EXIT_CLEAN, result.messages)

    def test_whose_event_it_is_is_changed_by_hand_first(self) -> None:
        self.accepted(_claim(BIRTH))
        path = self._event('subjects:\n' + f'  - "[[{ADA}]]"\n', (ADA, MARGARET, THOMAS))
        said = self._to_john()
        self.assertIn('subjects:', said)
        self.assertIn(path.name, said)
        self.assertIn(f'event remove {EVENT} --person {ADA}', said)

    def test_somebody_another_claim_of_the_event_names_is_left_out(self) -> None:
        other = _claim(ctype='residence', people=(ADA,)).replace(CID, OTHER_CID)
        self.accepted(_claim(BIRTH) + other)
        self._event('subjects:\n' + f'  - "[[{MARGARET}]]"\n', (MARGARET, ADA), (CID, OTHER_CID))
        self.assertNotIn('event remove', self._to_john())


if __name__ == '__main__':
    unittest.main()
