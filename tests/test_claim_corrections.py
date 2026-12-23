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
    that same command.
"""

import re
import shlex
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import claim  # noqa: E402
import event  # noqa: E402
import lint  # noqa: E402
import person  # noqa: E402
import _lib  # noqa: E402
from _lib import EXIT_CLEAN, read_record  # noqa: E402
from test_claim_roles import (  # noqa: E402
    ADA, CID, JOHN, MARGARET, SOURCE, THOMAS, _Archive, _claim, _NAMES)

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
            [(before, {**before, 'subtype': 'adoptive'}, [])], people, _lib.person_alias_map(people))
        text = plan['edits'][self.record(ADA)]['after']
        self.assertEqual(text.count('type: parent'), 1)
        self.assertIn('subtype: adoptive', text)

    def test_the_workbench_is_told_whose_records_changed(self) -> None:
        self.accepted(_claim(BIRTH))
        result = claim.run_claim(
            self.root, claim_id=CID, persons=[JOHN, MARGARET, THOMAS],
            roles={'child': [JOHN], 'parent': [MARGARET, THOMAS]})
        self.assertEqual(sorted(result.data['relationships_updated']),
                         sorted([ADA, JOHN, MARGARET, THOMAS]))
        self.assertIn(str(self.record(ADA)), result.changed)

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
        self.holding('')
        (self.root / 'fha.yaml').write_text('roots:\n  documents: documents\nlinks: obsidian\n',
                                            encoding='utf-8')
        self.source.write_text(self.source.read_text(encoding='utf-8').replace(
            '```yaml\n', '```yaml\n' + _claim(BIRTH)), encoding='utf-8', newline='\n')
        claim.run_claim(self.root, claim_id=CID, status='accepted')
        self.assertIn(f'[[hartley__thomas_{THOMAS}|Thomas Hartley]]',
                      self.record(ADA).read_text(encoding='utf-8'))
        code, said = self.run_cli(CID, *self.TO_JOHN)
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertEqual(self.listed(ADA), [])
        self.assertIn(f'[[hartley__thomas_{THOMAS}|Thomas Hartley]]',
                      self.record(JOHN).read_text(encoding='utf-8'))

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
        second = _claim(f'  roles:\n    child: {ADA}\n    parent: {THOMAS}\n', ctype='relationship',
                        people=(ADA, THOMAS)).replace(CID, OTHER_CID)
        self.accepted(_claim(BIRTH) + second)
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

    def test_an_entry_resting_on_the_source_is_named(self) -> None:
        self.accepted(_claim(BIRTH))
        sourced = _entry(THOMAS, 'parent', more=f'    source: "[[{SOURCE}]]"\n')
        self.give(ADA, _entry(MARGARET, 'parent', CID) + sourced)
        said = self._correct()
        self.assertIn(sourced, self.record(ADA).read_text(encoding='utf-8'))
        self.assertIn("Ada Hartley's record still lists Thomas Hartley as a parent", said)
        self.assertIn(SOURCE, said)
        self._paste_removal(said)
        self.assertEqual(self.listed(ADA), [(MARGARET, 'parent', [CID])])

    def test_leaving_accepted_still_only_names_the_entry_with_the_command(self) -> None:
        self.accepted(_claim(f'  roles:\n    child: {ADA}\n    parent: {THOMAS}\n',
                             ctype='relationship', people=(ADA, THOMAS)))
        for dry in (('--dry-run',), ()):
            code, said = self.run_cli(CID, '--status', 'rejected', *dry)
            self.assertEqual(code, EXIT_CLEAN, said)
            self.assertIn(' as a parent, with no evidence now', said)
            self.assertEqual(said.count(' --remove '), 1, said)
        self.assertEqual(self.listed(ADA), [(THOMAS, 'parent', [])])
        self._paste_removal(said)
        self.assertEqual((self.listed(ADA), self.listed(THOMAS)), ([], []))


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
