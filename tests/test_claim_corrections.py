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
    he typed keeps every line of his own;
  * a list whose dashes stand at the margin is read and edited like any other,
    and an entry that cannot be edited is named;
  * a record that could not be written is named, and the same command given again
    finishes the job;
  * a new `--type` takes the old type's `subtype:` off the claim, and says so.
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
import event  # noqa: E402
import index  # noqa: E402
import lint  # noqa: E402
import person  # noqa: E402
import serve  # noqa: E402
import _lib  # noqa: E402
from _lib import EXIT_CLEAN, EXIT_WARNINGS, read_record  # noqa: E402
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


class OnlyWhatAToolWroteGoesTests(_Corrections):
    """An entry he typed gains a `claims:` line when the claim is accepted. It is
    still his: a correction takes the claim out of it and nothing else."""

    HIS = {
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

    def test_a_tie_no_record_of_that_kind_makes(self) -> None:
        # He gave the census as his evidence that she is the mother.
        his = f'  - to: "[[Margaret Cole]]"\n    type: parent\n    claims: ["[[{CID}]]"]\n'
        for argv in (('--persons', f'{ADA},{THOMAS}'), ('--type', 'residence')):
            with self.subTest(argv=argv):
                self.accepted(_claim(ctype='census', people=(ADA, MARGARET)))
                self.give(ADA, his)
                code, said = self.run_cli(CID, *argv)
                self.assertEqual(code, EXIT_CLEAN, said)
                self.assertTrue(self.record(ADA).read_text(encoding='utf-8').endswith(
                    'relationships:\n  - to: "[[Margaret Cole]]"\n    type: parent\n---\n'))
                self.assertIn(f'person relate {ADA} --remove {MARGARET}', said)

    def test_an_entry_a_second_claim_joined_later_is_kept_for_it(self) -> None:
        self.accepted(_claim(BIRTH))
        self.give(ADA, _entry(MARGARET, 'parent', CID, OTHER_CID) + _entry(THOMAS, 'parent', CID))
        code, said = self.run_cli(CID, *TheTieMovesTests.TO_JOHN)
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertEqual(self.listed(ADA), [(MARGARET, 'parent', [OTHER_CID])])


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
            ('marriage', 'civil', 'divorce', False), ('marriage', 'civil', 'marriage', True),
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


class LockedRecordTests(_Corrections):
    """One person's record is open in another program. Everything else is
    written, he is told, and the same command given again finishes the job."""

    FATHERLESS = f'  roles:\n    child: {ADA}\n    parent: {MARGARET}\n'

    def _locked(self, pid: str):
        real = claim.write_text_exact_atomic

        def write(path, text):
            if pid in str(path):
                raise PermissionError('open in another program')
            return real(path, text)
        return mock.patch.object(claim, 'write_text_exact_atomic', side_effect=write)

    def _finishes(self, claims: str, *argv: str, accepted: bool = True) -> None:
        """Whichever one record is locked, `argv` twice leaves what `argv` once
        leaves with nothing locked, and a third time changes nothing."""
        start = self.accepted if accepted else self.holding
        start(claims)
        before = self.people_text()
        code, said = self.run_cli(*argv)
        self.assertEqual(code, EXIT_CLEAN, said)
        whole = self.people_text()
        changed = [pid for pid in _NAMES if any(
            pid in name and before[name] != text for name, text in whole.items())]
        self.assertGreater(len(changed), 1)
        for pid in changed:
            with self.subTest(argv=argv, locked=_NAMES[pid]):
                start(claims)
                with self._locked(pid):
                    code, said = self.run_cli(*argv)
                self.assertEqual(code, EXIT_WARNINGS, said)
                name = self.record(pid).name
                self.assertEqual(self.people_text()[name], before[name])
                warned = next(ln for ln in said.splitlines() if 'could not be written' in ln)
                self.assertIn(name, warned)
                self.assertIn('run the same command again to finish', warned)
                self.assertNotIn(f"{_NAMES[pid]}'s record now lists", said)
                code, said = self.run_cli(*argv, '--dry-run')
                self.assertEqual(code, EXIT_CLEAN, said)
                self.assertIn(f"{_NAMES[pid]}'s record would", said)
                code, said = self.run_cli(*argv)
                self.assertEqual(code, EXIT_CLEAN, said)
                self.assertEqual(self.people_text(), whole, said)
                self.assertIn(f"{_NAMES[pid]}'s record", said)
                code, said = self.run_cli(*argv)
                self.assertEqual((code, self.people_text()), (EXIT_CLEAN, whole), said)
                self.assertNotIn("'s record", said)

    def test_a_correction(self) -> None:
        self._finishes(_claim(BIRTH), CID, *TheTieMovesTests.TO_JOHN)

    def test_a_correction_that_accepts_as_well(self) -> None:
        self._finishes(_claim(BIRTH), CID, *TheTieMovesTests.TO_JOHN, '--status', 'accepted')
        self._finishes(_claim(), CID, *TheTieMovesTests.TO_JOHN, '--status', 'accepted',
                       accepted=False)

    def test_another_kind_of_record(self) -> None:
        couple = _claim(COUPLE, ctype='marriage', people=(MARGARET, THOMAS))
        self._finishes(couple, CID, '--type', 'census')
        self._finishes(couple, CID, '--type', 'residence')
        # The word for the bond has left the claim by the time it is run again.
        step = _claim('  subtype: step\n' + AnotherKindOfRecordTests.TIE,
                      ctype='relationship', people=(ADA, THOMAS))
        self._finishes(step, CID, '--type', 'baptism')

    def test_what_reads_as_the_tools_goes_either_way(self) -> None:
        # Copied from another entry, for a tie no census can make.
        copied = _entry(MARGARET, 'spouse', CID)
        for lock in (False, True):
            with self.subTest(lock=lock):
                self.accepted(_claim(ctype='census', people=(JOHN, THOMAS)))
                self.give(ADA, copied)
                argv = (CID, '--type', 'birth', *TheTieMovesTests.TO_JOHN)
                if lock:
                    with self._locked(ADA):
                        self.assertEqual(self.run_cli(*argv)[0], EXIT_WARNINGS)
                    self.assertEqual(len(self.listed(ADA)), 1)
                code, said = self.run_cli(*argv)
                self.assertEqual((code, self.listed(ADA)), (EXIT_CLEAN, []), said)

    def test_accepting(self) -> None:
        self._finishes(_claim(BIRTH), CID, '--status', 'accepted', accepted=False)

    def test_leaving_accepted(self) -> None:
        for status in ('disputed', 'rejected', 'suggested'):
            self._finishes(_claim(BIRTH), CID, '--status', status)

    def test_several_claims_in_one_command(self) -> None:
        both = _claim(self.FATHERLESS, people=(ADA, MARGARET)) + _claim(
            COUPLE, ctype='marriage', people=(MARGARET, THOMAS)).replace(CID, OTHER_CID)
        self._finishes(both, CID, OTHER_CID, '--status', 'accepted', accepted=False)
        for status in ('disputed', 'suggested'):
            self._finishes(both, CID, OTHER_CID, '--status', status)

    def test_a_new_claim_is_finished_by_accepting_it_not_by_minting_another(self) -> None:
        self.holding('')
        argv = ('birth', '--role', f'child:{ADA}', '--role', f'parent:{MARGARET}')
        with self._locked(MARGARET):
            code, said = self.mint(*argv)
        self.assertEqual(code, EXIT_WARNINGS, said)
        cid = str(self.only_claim()['id'])
        self.assertEqual((self.listed(ADA), self.listed(MARGARET)), ([(MARGARET, 'parent', [cid])], []))
        self.assertNotIn('same command', said)
        line = next(ln for ln in said.splitlines() if 'could not be written' in ln)
        words = shlex.split(re.search(r'`\S*fha claim (.*?)`', line).group(1))
        code, said = self.run_cli(*words)
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertEqual(self.listed(MARGARET), [(ADA, 'child', [cid])])
        self.only_claim()

    def test_a_record_that_does_not_read_is_named(self) -> None:
        self.holding(_claim(BIRTH))
        path = self.record(MARGARET)
        path.write_text(path.read_text(encoding='utf-8').replace('name: Margaret', 'name: "Margaret'),
                        encoding='utf-8')
        code, said = self.run_cli(CID, '--status', 'accepted')
        self.assertEqual(code, EXIT_WARNINGS, said)
        self.assertIn(f'{path.name} could not be read', said)
        self.assertIn('fha lint', said)
        path.write_text(path.read_text(encoding='utf-8').replace('name: "Margaret', 'name: Margaret'),
                        encoding='utf-8')
        code, said = self.run_cli(CID, '--status', 'accepted')
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertEqual(self.listed(MARGARET), [(ADA, 'child', [CID])])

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
