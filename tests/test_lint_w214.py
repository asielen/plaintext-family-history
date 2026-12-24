"""W214: an accepted death or burial that may be a namesake's.

What the owner would notice: three men named Thomas Hartley lived in one
county, and he keeps them apart on purpose. A tree page gives a death date,
it gets accepted on the wrong Thomas in a bulk review, and the site prints
it under his name. `fha lint` now says when an accepted death or burial on
one person carries the very date already recorded as the death of another
person with the same name (an accepted death claim, or the `death:` field),
so he can look at both before the date spreads.

Expected answers come from TOOLING §3's W214 row. Temp fixtures only.

Run: py -3.14 -m pytest tests/test_lint_w214.py
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import lint  # noqa: E402
from _lib import load_fha_yaml  # noqa: E402

A = 'P-aaaaaaaaaa'
C = 'P-cccccccccc'
D = 'P-dddddddddd'


class W214Tests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / 'people').mkdir()
        (self.root / 'sources' / 'notes').mkdir(parents=True)
        (self.root / 'fha.yaml').write_text('roots:\n  documents: documents\n', encoding='utf-8')
        self.n = 0

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def person(self, pid: str, name: str, extra: str = '') -> None:
        first, last = name.lower().split()[0], name.lower().split()[-1]
        (self.root / 'people' / f'{last}__{first}_{pid}.md').write_text(
            f'---\nid: {pid}\nname: {name}\nsex: M\nliving: false\ntier: stub\n{extra}---\n\n'
            f'# {name}\n', encoding='utf-8')

    def claim(self, pid: str, date: str, *, ctype: str = 'death',
              status: str = 'accepted') -> str:
        self.n += 1
        sid = f'S-{self.n:010d}'
        cid = f'C-{self.n:010d}'
        reviewed = '  reviewed: 2026-01-01\n' if status == 'accepted' else ''
        (self.root / 'sources' / 'notes' / f'rec_{sid.lower()}.md').write_text(
            f'---\nid: {sid}\ntitle: Rec\nsource_type: note\n---\n\n## Claims\n```yaml\n'
            f'- id: {cid}\n  type: {ctype}\n  persons: [{pid}]\n  value: "died"\n'
            f'  status: {status}\n{reviewed}  confidence: low\n  date: {date}\n```\n',
            encoding='utf-8')
        return cid

    def w214(self) -> list:
        findings, _reg = lint._run_lint_core(self.root, load_fha_yaml(self.root))
        return [f for f in findings if f.code == 'W214']

    def test_same_date_as_a_namesakes_accepted_death_warns(self) -> None:
        self.person(A, 'Thomas Hartley')
        self.person(C, 'Thomas Hartley')
        on_a = self.claim(A, '1761-03-02')
        self.claim(C, '1761-03-02')
        found = self.w214()
        self.assertTrue(any(on_a.lower() in f.message.lower() for f in found), found)
        msg = next(f.message for f in found if on_a.lower() in f.message.lower())
        self.assertIn('Thomas Hartley', msg)
        self.assertIn(C.lower(), msg.lower())

    def test_burial_with_the_namesakes_death_field_date_warns(self) -> None:
        self.person(A, 'Thomas Hartley')
        self.person(C, 'Thomas Hartley', extra='death: 1761-03-02\n')
        on_a = self.claim(A, '1761-03-02', ctype='burial')
        found = self.w214()
        self.assertEqual(len(found), 1)
        self.assertIn(on_a.lower(), found[0].message.lower())

    def test_different_date_is_quiet(self) -> None:
        self.person(A, 'Thomas Hartley')
        self.person(C, 'Thomas Hartley')
        self.claim(A, '1761-03-02')
        self.claim(C, '1770-05-01')
        self.assertEqual(self.w214(), [])

    def test_different_name_is_quiet(self) -> None:
        self.person(A, 'Thomas Hartley')
        self.person(D, 'Caleb Hartley')
        self.claim(A, '1761-03-02')
        self.claim(D, '1761-03-02')
        self.assertEqual(self.w214(), [])

    def test_suggested_claim_is_quiet(self) -> None:
        self.person(A, 'Thomas Hartley')
        self.person(C, 'Thomas Hartley')
        self.claim(A, '1761-03-02', status='suggested')
        self.claim(C, '1761-03-02')
        found = self.w214()
        # The namesake's own accepted death has nothing accepted to match.
        self.assertEqual(found, [])

    def test_name_compared_loosely(self) -> None:
        self.person(A, 'Thomas Hartley')
        self.person(C, 'thomas  hartley')
        on_a = self.claim(A, '1761-03-02')
        self.claim(C, '1761-03-02')
        self.assertTrue(any(on_a.lower() in f.message.lower() for f in self.w214()))


    def question(self, *refs: str, status: str = 'open') -> None:
        (self.root / 'notes').mkdir(exist_ok=True)
        (self.root / 'notes' / 'questions.md').write_text(
            '# Open Questions\n\n## Q: Was the Thomas Hartley who died in 1761 ours?\n'
            f'- origin: human\n- status: {status}\n- refs: [{", ".join(refs)}]\n',
            encoding='utf-8')

    def test_quiet_once_an_open_question_names_the_person_and_the_record(self) -> None:
        # Following the warning's own advice puts it to rest (#837 audit).
        self.person(A, 'Thomas Hartley')
        self.person(C, 'Thomas Hartley')
        self.claim(A, '1761-03-02')
        self.claim(C, '1761-03-02')
        self.question(A, 'S-0000000001')
        self.assertEqual(self.w214(), [])

    def test_quiet_when_the_question_names_the_claim_itself(self) -> None:
        self.person(A, 'Thomas Hartley')
        self.person(C, 'Thomas Hartley')
        on_a = self.claim(A, '1761-03-02')
        self.claim(C, '1761-03-02')
        self.question(A, on_a)
        self.assertEqual(self.w214(), [])

    def test_quiet_when_the_record_or_the_person_was_merged_since_he_asked(self) -> None:
        self.person(A, 'Thomas Hartley')
        self.person(C, 'Thomas Hartley')
        self.person(D, 'Thomas Hartley', extra=f'status: merged\nmerged_into: {A}\n')
        self.claim(A, '1761-03-02')
        self.claim(C, '1761-03-02')
        kept = self.root / 'sources' / 'notes' / 'rec_s-0000000001.md'
        kept.write_text(kept.read_text(encoding='utf-8').replace(
            'title: Rec\n', 'title: Rec\naliases: [s-0000000088]\n'), encoding='utf-8')
        for refs in ((A, 'S-0000000088'), (D, 'S-0000000001')):
            with self.subTest(refs=refs):
                self.question(*refs)
                self.assertEqual(self.w214(), [])

    def test_an_answered_question_keeps_it_quiet(self) -> None:
        # He looked at the pair and settled it: a correct same-day death
        # must not warn again forever after.
        self.person(A, 'Thomas Hartley')
        self.person(C, 'Thomas Hartley')
        self.claim(A, '1761-03-02')
        self.claim(C, '1761-03-02')
        for status in ('answered', 'closed (not pursuing)', 'resolved'):
            with self.subTest(status=status):
                self.question(A, 'S-0000000001', status=status)
                self.assertEqual(self.w214(), [])

    def test_a_question_about_another_record_does_not_quiet_it(self) -> None:
        self.person(A, 'Thomas Hartley')
        self.person(C, 'Thomas Hartley')
        on_a = self.claim(A, '1761-03-02')
        self.claim(C, '1761-03-02')
        self.question(A, 'S-0000000099', status='answered')
        self.assertTrue(any(on_a.lower() in f.message.lower() for f in self.w214()))

    def test_message_says_an_open_question_quiets_it(self) -> None:
        self.person(A, 'Thomas Hartley')
        self.person(C, 'Thomas Hartley')
        self.claim(A, '1761-03-02')
        self.claim(C, '1761-03-02')
        self.assertTrue(all('this warning stops' in f.message for f in self.w214()))


if __name__ == '__main__':
    unittest.main()
