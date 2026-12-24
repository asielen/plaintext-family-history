"""`fha claim` batch accept holds back a vital claim an open question touches.

What the owner would notice: he has written down an open question asking
whether a tree page's death date belongs to his Thomas Hartley or to a
namesake (SPEC §17b, `refs:` naming Thomas and that record). Accepting a
batch of the record's claims used to accept that death with the rest, and
the site then printed it under Thomas's name. Now the batch accepts the
others and lists that one separately, with the one-claim command to accept
it on its own when he decides; accepting it alone works as before
(TOOLING §3b). Temp fixtures only.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import claim  # noqa: E402
from _lib import read_record  # noqa: E402

THOMAS = 'P-aaaaaaaaaa'
SID = 'S-1111111111'
DEATH = 'C-1111111111'
JOB = 'C-2222222222'
BIRTH = 'C-3333333333'


def _item(cid: str, ctype: str) -> str:
    return (f'- value: "a {ctype} record"\n  id: {cid}\n  type: {ctype}\n'
            f'  persons: [{THOMAS}]\n  status: suggested\n  confidence: low\n  date: 1761\n\n')


class BatchHoldsBackTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        person = self.root / 'people' / f'hartley__thomas_{THOMAS}.md'
        person.parent.mkdir(parents=True)
        person.write_text(f'---\nid: {THOMAS}\nname: Thomas Hartley\nsex: M\nliving: false\n'
                          'tier: stub\n---\n', encoding='utf-8')
        self.source = self.root / 'sources' / 'other' / f'tree_{SID}.md'
        self.source.parent.mkdir(parents=True)
        self.source.write_text(
            f'---\nid: {SID}\ntitle: A family tree page\nsource_type: other\n'
            'citation: A fictional citation.\n---\n\n## Claims\n```yaml\n'
            + _item(DEATH, 'death') + _item(JOB, 'occupation') + _item(BIRTH, 'birth')
            + '```\n', encoding='utf-8')

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def questions(self, refs: str, status: str = 'open') -> None:
        path = self.root / 'notes' / 'questions.md'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('# Open Questions\n\n## Q: Was the Thomas who died in 1761 ours?\n'
                        f'- origin: human\n- status: {status}\n- refs: [{refs}]\n',
                        encoding='utf-8')

    def statuses(self) -> dict:
        claims = read_record(self.source)['claims']
        return {str(c['id']).upper(): c['status'] for c in claims}

    def text(self, result) -> str:
        return '\n'.join(m.text for m in result.messages)

    def test_vital_claim_under_an_open_question_is_held_back(self) -> None:
        self.questions(f'{THOMAS}, {SID}')
        result = claim.run_claim_batch(self.root, claim_ids=[DEATH, JOB, BIRTH],
                                       status='accepted', reviewed='2026-12-17')
        got = self.statuses()
        self.assertEqual(got[JOB], 'accepted')
        self.assertEqual(got[DEATH], 'suggested')
        self.assertEqual(got[BIRTH], 'suggested')
        text = self.text(result)
        self.assertIn('Was the Thomas who died in 1761 ours?', text)
        self.assertIn(f'fha claim {DEATH.lower()} --status accepted', text.lower())

    def test_question_naming_the_claim_holds_only_that_claim(self) -> None:
        self.questions(f'{THOMAS}, {DEATH}')
        claim.run_claim_batch(self.root, claim_ids=[DEATH, JOB, BIRTH],
                              status='accepted', reviewed='2026-12-17')
        got = self.statuses()
        self.assertEqual(got[DEATH], 'suggested')
        self.assertEqual(got[BIRTH], 'accepted')

    def test_closed_question_holds_nothing(self) -> None:
        self.questions(f'{THOMAS}, {SID}', status='closed (not pursuing)')
        claim.run_claim_batch(self.root, claim_ids=[DEATH, JOB, BIRTH],
                              status='accepted', reviewed='2026-12-17')
        self.assertEqual(set(self.statuses().values()), {'accepted'})

    def test_someone_merged_into_him_since_is_him(self) -> None:
        # A merge leaves the old code where it was written, so the question or
        # the claim may still give it.
        merged = 'P-bbbbbbbbbb'
        (self.root / 'people' / f'hartley__tom_{merged}.md').write_text(
            f'---\nid: {merged}\nname: Tom Hartley\nstatus: merged\n'
            f'merged_into: {THOMAS}\n---\n', encoding='utf-8')
        record = self.source.read_text(encoding='utf-8')
        for asked, named in ((merged, THOMAS), (THOMAS, merged), (merged, merged)):
            with self.subTest(asked=asked, named=named):
                self.source.write_text(record.replace(THOMAS, named), encoding='utf-8')
                self.questions(f'{asked}, {SID}')
                claim.run_claim_batch(self.root, claim_ids=[DEATH, JOB, BIRTH],
                                      status='accepted', reviewed='2026-12-17')
                self.assertEqual(self.statuses(), {
                    DEATH: 'suggested', JOB: 'accepted', BIRTH: 'suggested'})

    def test_dry_run_lists_it_too(self) -> None:
        self.questions(f'{THOMAS}, {SID}')
        result = claim.run_claim_batch(self.root, claim_ids=[DEATH, JOB],
                                       status='accepted', reviewed='2026-12-17', dry_run=True)
        self.assertIn('Was the Thomas who died in 1761 ours?', self.text(result))
        self.assertEqual(self.statuses()[DEATH], 'suggested')

    def test_other_statuses_are_not_held(self) -> None:
        self.questions(f'{THOMAS}, {SID}')
        claim.run_claim_batch(self.root, claim_ids=[DEATH, JOB],
                              status='rejected', reviewed='2026-12-17')
        self.assertEqual(self.statuses()[DEATH], 'rejected')

    def test_single_claim_accept_is_unchanged(self) -> None:
        self.questions(f'{THOMAS}, {SID}')
        claim.run_claim_batch(self.root, claim_ids=[DEATH],
                              status='accepted', reviewed='2026-12-17')
        self.assertEqual(self.statuses()[DEATH], 'accepted')


if __name__ == '__main__':
    unittest.main()
