"""
test_relate_remove.py - taking a guessed family tie away again
(`fha person relate P --remove P2`), and what `fha relate` says of two people
only a guess joins (TOOLING §3c and §7).

He jotted that Frank Odell may be Ethel Hartley's father, then found Frank
was in another state. One command takes the guess off both records and prints
the command that puts it back. A tie a record proves is never taken away
here: he is shown the claim it rests on. Until he decides, `fha relate` says
the two are joined by a guess, where it used to say nothing joins them.

Names are from the example archive; the ties are invented for the tests.

Run: py -3.14 -m pytest tests/test_relate_remove.py -q
"""

import contextlib
import io
import json
import re
import shlex
import shutil
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import fha
import index as index_mod
import person
from _lib import EXIT_CLEAN, EXIT_FAILURE, load_fha_yaml, read_record

ETHEL = 'p-ethe0aaaaa'
FRANK = 'p-frank0aaaa'
THOMAS = 'p-th0masaaaa'
CLAIM = 'c-par3nt0aaa'
SOURCE = 's-b1rthaaaaa'
ANSWER = 'h-4f20aa91c3'
NAMES = {ETHEL: 'Ethel Hartley', FRANK: 'Frank Odell', THOMAS: 'Thomas Edward Hartley'}


def _guess(other: str, role: str, more: str = '') -> str:
    return (f'  - to: "[[{other}|{NAMES[other]}]]"\n    type: {role}\n'
            f'    status: hypothesis\n{more}')


PROVEN = f'  - to: "[[{THOMAS}]]"\n    type: parent\n    claims: ["[[{CLAIM}]]"]\n'


class _Archive(unittest.TestCase):

    def build(self, ethel: str = '', frank: str = '') -> None:
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        (self.root / 'fha.yaml').write_text('roots: {}\n', encoding='utf-8')
        for sub in ('people', 'sources', 'notes'):
            (self.root / sub).mkdir()
        (self.root / 'notes' / 'questions.md').write_text(
            f'# Questions\n\n## Q: Was Frank her father?\n- id: {ANSWER}\n'
            '- guess: yes\n- basis: the 1900 census\n- verify: a will\n', encoding='utf-8')
        self.files = {}
        for pid, block in ((ETHEL, ethel), (FRANK, frank), (THOMAS, '')):
            stem = NAMES[pid].lower().replace(' ', '-')
            path = self.root / 'people' / f'{stem}_{pid}.md'
            rel = f'relationships:\n{block}' if block else ''
            path.write_text(f'---\nid: {pid}\nname: {NAMES[pid]}\nliving: false\n{rel}'
                            f'created: 2026-01-01\n---\n\n## Biography\n', encoding='utf-8',
                            newline='\n')
            self.files[pid] = path
        (self.root / 'sources' / f'ethel-birth_{SOURCE}.md').write_text(
            f'---\nid: {SOURCE}\ntitle: Birth of Ethel Hartley\nsource_type: vital-record\n---\n\n'
            f'## Claims\n\n```yaml\n- value: "Ethel child of Thomas"\n  id: {CLAIM}\n'
            f'  type: relationship\n  subtype: biological\n  persons: [{ETHEL}, {THOMAS}]\n'
            f'  roles:\n    child: {ETHEL}\n    parent: {THOMAS}\n  status: accepted\n'
            '  reviewed: 2026-01-01\n  confidence: high\n```\n', encoding='utf-8')
        self.index()

    def index(self) -> None:
        with contextlib.redirect_stdout(io.StringIO()):
            index_mod.build_index(self.root, load_fha_yaml(self.root))

    def text(self, pid: str) -> str:
        return self.files[pid].read_text(encoding='utf-8')

    def ties(self, pid: str) -> list:
        return read_record(self.files[pid])['meta'].get('relationships') or []

    def fha(self, *args: str) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = fha.main([*args, '--root', str(self.root)])
        return code, out.getvalue()

    def undo_from(self, out: str) -> list[list[str]]:
        (line,) = [x for x in out.splitlines() if 'To put it back:' in x]
        return [shlex.split(c, posix=False)[1:] for c in re.findall(r'`([^`]+)`', line)]


class RemoveTests(_Archive):

    def test_the_guess_goes_from_both_records_and_the_printed_command_restores_it(self):
        self.build()
        code, _ = self.fha('person', 'relate', ETHEL, '--parent', FRANK, '--subtype', 'step',
                           '--working-answer', ANSWER, '--reciprocal')
        self.assertEqual(code, EXIT_CLEAN)
        before = {p: self.text(p) for p in (ETHEL, FRANK)}

        code, out = self.fha('person', 'relate', ETHEL, '--remove', FRANK)
        self.assertEqual(code, EXIT_CLEAN, out)
        self.assertEqual((self.ties(ETHEL), self.ties(FRANK)), ([], []))
        self.assertIn(ANSWER, out)

        (undo,) = self.undo_from(out)
        code, out = self.fha(*undo)
        self.assertEqual(code, EXIT_CLEAN, out)
        self.assertEqual({p: self.text(p) for p in (ETHEL, FRANK)}, before)

    def test_a_guess_only_on_the_other_record_is_found(self):
        self.build(frank=_guess(ETHEL, 'child'))
        code, out = self.fha('person', 'relate', ETHEL, '--remove', FRANK)
        self.assertEqual(code, EXIT_CLEAN, out)
        self.assertEqual(self.ties(FRANK), [])
        self.assertEqual(self.undo_from(out), [['person', 'relate', FRANK, '--child', ETHEL]])

    def test_a_dry_run_writes_nothing(self):
        self.build(ethel=_guess(FRANK, 'parent'))
        before = self.text(ETHEL)
        code, out = self.fha('person', 'relate', ETHEL, '--remove', FRANK, '--dry-run')
        self.assertEqual(code, EXIT_CLEAN, out)
        self.assertIn('Would remove', out)
        self.assertEqual(self.text(ETHEL), before)

    def test_a_proven_tie_is_refused_and_names_its_claim(self):
        for block in (PROVEN, ''):      # cited on the record, or known from the claim alone
            with self.subTest(block=block):
                self.build(ethel=block)
                before = self.text(ETHEL)
                code, out = self.fha('person', 'relate', ETHEL, '--remove', THOMAS)
                self.assertEqual(code, EXIT_FAILURE, out)
                self.assertIn(f'claim {CLAIM} --status disputed', out)
                self.assertEqual(self.text(ETHEL), before)

    def test_a_guess_beside_the_proven_tie_goes_and_the_proof_stays(self):
        self.build(ethel=PROVEN + _guess(THOMAS, 'parent'))
        code, out = self.fha('person', 'relate', ETHEL, '--remove', THOMAS)
        self.assertEqual(code, EXIT_CLEAN, out)
        (entry,) = self.ties(ETHEL)
        self.assertIn('claims', entry)
        self.assertIn(CLAIM, out)
        # `relate` would say the parent is already there, so no command is offered.
        self.assertNotIn('To put it back', out)

    def test_an_entry_no_accepted_claim_makes_goes_though_it_is_no_guess(self):
        plain = f'  - to: "[[{FRANK}]]"\n    type: parent\n'
        for block in (plain,                                            # nothing behind it
                      plain + f'    claims: ["[[{CLAIM}]]"]\n',         # it names Thomas now
                      plain + '    claims: ["[[c-n0where0aa]]"]\n',     # it is gone
                      plain + f'    source: "[[{SOURCE}]]"\n'):
            for indexed in (True, False):
                with self.subTest(block=block, indexed=indexed):
                    self.build(ethel=block, frank=_guess(ETHEL, 'child'))
                    if not indexed:
                        shutil.rmtree(self.root / '.cache')
                    code, out = self.fha('person', 'relate', ETHEL, '--remove', FRANK)
                    self.assertEqual(code, EXIT_CLEAN, out)
                    self.assertEqual((self.ties(ETHEL), self.ties(FRANK)), ([], []))
                    self.assertIn('which no accepted claim says', out)
                    self.assertIn('    type: parent', out)      # what was written, to copy

    def test_an_accepted_claim_keeps_the_tie_whether_or_not_the_entry_cites_it(self):
        plain = f'  - to: "[[{THOMAS}]]"\n    type: parent\n'
        for block in (plain, PROVEN, plain + f'    source: "[[{SOURCE}]]"\n',
                      plain + f'    subtype: step\n    claims: ["[[{CLAIM}]]"]\n'):
            for how in ('indexed', 'no index', 'by name'):
                with self.subTest(block=block, how=how):
                    self.build(ethel=block)
                    if how == 'by name':
                        (path,) = (self.root / 'sources').glob('*.md')
                        text = path.read_text(encoding='utf-8')
                        path.write_text(text.replace(ETHEL, '"[[Ethel Hartley]]"'), encoding='utf-8')
                    if how != 'indexed':
                        shutil.rmtree(self.root / '.cache')
                    before = self.text(ETHEL)
                    code, out = self.fha('person', 'relate', ETHEL, '--remove', THOMAS)
                    self.assertEqual(code, EXIT_FAILURE, out)
                    self.assertIn(f'rests on {CLAIM}', out)
                    self.assertEqual(self.text(ETHEL), before)

    def test_a_tie_of_another_nature_with_nothing_behind_it_goes(self):
        self.build(ethel=PROVEN + f'  - to: "[[{THOMAS}]]"\n    type: parent\n    subtype: step\n')
        code, out = self.fha('person', 'relate', ETHEL, '--remove', THOMAS)
        self.assertEqual(code, EXIT_CLEAN, out)
        self.assertEqual(len(self.ties(ETHEL)), 1)
        self.assertIn(CLAIM, out)

    def test_the_index_is_not_believed_over_the_claim(self):
        self.build(ethel=PROVEN)
        (path,) = (self.root / 'sources').glob('*.md')
        text = path.read_text(encoding='utf-8')
        path.write_text(text.replace('status: accepted', 'status: rejected'), encoding='utf-8')
        code, out = self.fha('person', 'relate', ETHEL, '--remove', THOMAS)
        self.assertEqual(code, EXIT_CLEAN, out)
        self.assertEqual(self.ties(ETHEL), [])

    def test_only_that_guess_goes_and_his_own_words_are_shown(self):
        note = '    note: He lodged with them  # ask Ida\n'
        self.build(ethel=_guess(FRANK, 'parent', note)
                   + '  # settled by the birth record\n' + PROVEN)
        _code, out = self.fha('person', 'relate', ETHEL, '--remove', FRANK)
        self.assertIn('note: He lodged with them  # ask Ida', out)
        self.assertIn('does not bring back everything', out)
        self.assertIn(f'relationships:\n  # settled by the birth record\n{PROVEN}created:',
                      self.text(ETHEL))

    def test_a_guess_written_by_name_is_found(self):
        self.build(ethel='  - to: "[[Frank Odell]]"\n    type: parent\n    status: hypothesis\n')
        code, out = self.fha('person', 'relate', ETHEL, '--remove', FRANK)
        self.assertEqual(code, EXIT_CLEAN, out)
        self.assertEqual(self.ties(ETHEL), [])

    def test_nothing_between_them_says_so(self):
        self.build()
        code, out = self.fha('person', 'relate', ETHEL, '--remove', FRANK)
        self.assertEqual(code, EXIT_CLEAN)
        self.assertIn('No tie is written between', out)

    def test_an_inline_list_is_refused(self):
        self.build(ethel=_guess(FRANK, 'parent'))
        text = self.text(ETHEL).replace(
            f'relationships:\n{_guess(FRANK, "parent")}',
            f'relationships: [{{to: "[[{FRANK}]]", type: parent, status: hypothesis}}]\n')
        self.files[ETHEL].write_text(text, encoding='utf-8', newline='\n')
        code, out = self.fha('person', 'relate', ETHEL, '--remove', FRANK)
        self.assertEqual(code, EXIT_FAILURE)
        self.assertIn('plain list', out)
        self.assertEqual(self.text(ETHEL), text)

    def test_windows_line_endings_are_kept(self):
        self.build(ethel=PROVEN + _guess(FRANK, 'parent'))
        self.files[ETHEL].write_bytes(self.files[ETHEL].read_bytes().replace(b'\n', b'\r\n'))
        self.fha('person', 'relate', ETHEL, '--remove', FRANK)
        raw = self.files[ETHEL].read_bytes()
        self.assertEqual(raw.count(b'\n'), raw.count(b'\r\n'))
        self.assertEqual(len(self.ties(ETHEL)), 1)

    def test_a_failed_second_write_puts_the_first_back(self):
        self.build(ethel=_guess(FRANK, 'parent'), frank=_guess(ETHEL, 'child'))
        before = self.text(ETHEL)
        real = person.write_text_exact_atomic

        def write(path, text):
            if Path(path) == self.files[FRANK]:
                raise OSError('locked')
            return real(path, text)
        with unittest.mock.patch.object(person, 'write_text_exact_atomic', write):
            result = person.run_unrelate(self.root, ETHEL, FRANK)
        self.assertEqual(result.data['status'], 'refused')
        self.assertEqual(self.text(ETHEL), before)

    def test_the_words_for_a_new_guess_do_not_go_with_remove(self):
        self.build(ethel=_guess(FRANK, 'parent'))
        code, out = self.fha('person', 'relate', ETHEL, '--remove', FRANK, '--subtype', 'step')
        self.assertEqual(code, EXIT_FAILURE)
        self.assertIn('--subtype cannot be used with --remove', out)
        self.assertEqual(len(self.ties(ETHEL)), 1)


class RelateSaysItIsAGuessTests(_Archive):

    def test_two_people_joined_only_by_a_guess(self):
        for kw in ({'ethel': _guess(FRANK, 'parent')}, {'frank': _guess(ETHEL, 'child')}):
            with self.subTest(**kw):
                self.build(**kw)
                code, out = self.fha('relate', ETHEL, FRANK)
                self.assertEqual(code, EXIT_CLEAN)
                self.assertNotIn('no recorded connection', out)
                self.assertIn("Path:         a guess, not proven: Frank Odell as "
                              "Ethel Hartley's parent", out)
                _code, out = self.fha('relate', FRANK, ETHEL)
                self.assertIn("Ethel Hartley as Frank Odell's child", out)

    def test_a_guess_naming_a_record_since_merged_into_the_other(self):
        self.build(ethel=_guess(FRANK, 'parent').replace(FRANK, 'p-frank1bbbb'))
        (self.root / 'people' / 'odell__frank_p-frank1bbbb.md').write_text(
            '---\nid: p-frank1bbbb\nname: Frank Odell\nstatus: merged\n'
            f'merged_into: {FRANK}\n---\n', encoding='utf-8')
        self.index()
        _code, out = self.fha('relate', ETHEL, FRANK)
        self.assertIn("a guess, not proven: Frank Odell as Ethel Hartley's parent", out)

    def test_json_keeps_the_path_empty_and_lists_the_guess_once(self):
        self.build(ethel=_guess(FRANK, 'parent', f'    hypothesis: {ANSWER}\n'),
                   frank=_guess(ETHEL, 'child'))
        _code, out = self.fha('relate', ETHEL, FRANK, '--json')
        data = json.loads(out)['data']
        self.assertIsNone(data['any'])
        self.assertEqual(data['guesses'], [{'role': 'parent', 'subtype': None,
                                            'working_answer': ANSWER, 'on': [ETHEL, FRANK]}])

    def test_with_no_guess_the_answer_is_as_it_was(self):
        self.build()
        _code, out = self.fha('relate', ETHEL, FRANK)
        self.assertIn('no recorded connection between them', out)
        _code, out = self.fha('relate', ETHEL, FRANK, '--json')
        self.assertNotIn('guesses', json.loads(out)['data'])


if __name__ == '__main__':
    unittest.main()
