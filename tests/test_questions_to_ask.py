"""
test_questions_to_ask.py - the questions to put to a relative before a call
or visit (SPEC §17b `ask:` and `priority:`).

  - `_lib.parse_question_blocks` reads both lines, and `question_priority`
    reads `priority:` (no line means normal).
  - `fha report` §5d lists open questions grouped by who to ask, high
    priority first, then normal, then low (TOOLING §15a).
  - `fha lint` W190 names a `priority:` that is not high, normal or low.

Expected answers come from SPEC §17b and TOOLING §15a. Temp fixtures only.
"""

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import lint  # noqa: E402
import report  # noqa: E402
from _lib import parse_question_blocks, question_priority  # noqa: E402

ROSE = 'p-aaaaaaaaaa'


def q(heading, *, status='open', ask='', priority='', refs=''):
    lines = [f'## Q: {heading}', '- origin: human', f'- status: {status}']
    if refs:
        lines.append(f'- refs: [{refs}]')
    if ask:
        lines.append(f'- ask: {ask}')
    if priority:
        lines.append(f'- priority: {priority}')
    lines.append('- context:\n  - 2026-06-12 (human): asked.')
    return '\n'.join(lines) + '\n\n'


class ParseAskAndPriorityTests(unittest.TestCase):
    def test_both_lines_are_read(self):
        info = parse_question_blocks(q('Where was the farm?', ask='Aunt Rose',
                                       priority='high'))['Where was the farm?']
        self.assertEqual(info['ask'], 'Aunt Rose')
        self.assertEqual(info['priority'], 'high')

    def test_absent_lines_read_as_empty(self):
        info = parse_question_blocks(q('Where was the farm?'))['Where was the farm?']
        self.assertEqual(info['ask'], '')
        self.assertEqual(info['priority'], '')

    def test_priority_words(self):
        self.assertEqual(question_priority(''), 'normal')
        self.assertEqual(question_priority('High'), 'high')
        self.assertEqual(question_priority(' low '), 'low')
        self.assertEqual(question_priority('normal'), 'normal')
        self.assertIsNone(question_priority('urgent'))

    def test_template_comment_after_the_word_is_ignored(self):
        # The questions template ships `- priority: high   # optional: ...`;
        # a copy that keeps the explanation is still a high-priority question.
        self.assertEqual(question_priority(
            'high           # optional: high, normal or low (no line means normal)'), 'high')
        # A word written as a tag is not a note: it still gets W190's warning.
        self.assertIsNone(question_priority('#high'))


class _Archive(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / 'notes').mkdir()
        (self.root / 'people').mkdir()
        (self.root / 'people' / f'hartley__rose_{ROSE}.md').write_text(
            f'---\nid: {ROSE}\nname: Rose Hartley\nliving: true\ntier: curated\n---\n\n'
            '# Rose Hartley\n', encoding='utf-8')

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def questions(self, *blocks):
        (self.root / 'notes' / 'questions.md').write_text(
            '# Open Questions\n\n' + ''.join(blocks), encoding='utf-8')

    def research(self, *blocks):
        (self.root / 'people' / f'hartley__rose_research_{ROSE}.md').write_text(
            f'---\nid: {ROSE}\n---\n# Research\n\n## Open Questions\n\n' + ''.join(blocks)
            + '## Research Log\n\n- priority: nothing here is a question field\n',
            encoding='utf-8')


class QuestionsToAskSectionTests(_Archive):
    def section(self):
        result = report.run_report(self.root, {}, full=True, section='questions-to-ask')
        return result['markdown']

    def test_open_questions_grouped_by_who_to_ask_high_first(self):
        self.questions(
            q('LOW: what colour was the barn?', ask='Aunt Rose', priority='low'),
            q('NORMAL: who ran the store?', ask='Aunt Rose'),
            q('HIGH: who were Margaret\'s parents?', ask='Aunt Rose', priority='high'),
            q('EXPLICIT-NORMAL: where is the Bible?', ask='Aunt Rose', priority='normal'),
            q('COUSIN: when did they move?', ask='Cousin Ed'),
        )
        md = self.section()
        self.assertIn('## 5d. Questions to ask', md)
        order = [md.index(h) for h in ('HIGH:', 'NORMAL:', 'LOW:')]
        self.assertEqual(order, sorted(order))
        self.assertLess(md.index('EXPLICIT-NORMAL:'), md.index('LOW:'))
        self.assertLess(md.index('HIGH:'), md.index('EXPLICIT-NORMAL:'))
        rose, ed = md.index('**Aunt Rose**'), md.index('**Cousin Ed**')
        # Each question sits under its own relative's heading; relatives in
        # alphabetical order.
        self.assertLess(rose, md.index('HIGH:'))
        self.assertLess(md.index('LOW:'), ed)
        self.assertLess(ed, md.index('COUSIN:'))

    def test_only_open_questions_with_someone_to_ask(self):
        self.questions(
            q('ANSWERED: done?', ask='Aunt Rose', status='answered'),
            q('CLOSED: given up?', ask='Aunt Rose', status='closed (not pursuing)'),
            q('NOBODY: no one to ask?'),
            q('OPEN: still open?', ask='Aunt Rose'),
        )
        md = self.section()
        self.assertIn('OPEN: still open?', md)
        for gone in ('ANSWERED', 'CLOSED', 'NOBODY'):
            self.assertNotIn(gone, md)

    def test_same_relative_written_two_ways_is_one_group(self):
        self.questions(q('FIRST?', ask='Aunt Rose'), q('SECOND?', ask='aunt  ROSE'),
                       q('THIRD?', ask='[[Aunt Rose]]'))
        md = self.section()
        self.assertEqual(md.count('Aunt Rose**'), 1)
        self.assertIn('**Aunt Rose** (3)', md)
        self.assertNotIn('aunt  ROSE', md)

    def test_a_person_id_shows_her_name(self):
        self.questions(q('BARE?', ask=ROSE), q('LINKED?', ask=f'[[{ROSE}|Rose]]'))
        md = self.section()
        self.assertEqual(md.count('**Rose Hartley [p-aaaaaaaaaa]**'), 1)
        self.assertIn('BARE?', md)
        self.assertIn('LINKED?', md)

    def test_research_file_questions_are_listed_and_say_where_they_are(self):
        self.research(q('FARM: where was the farm?', ask='Aunt Rose', priority='high'))
        md = self.section()
        self.assertIn('FARM: where was the farm?', md)
        self.assertIn(f'people/hartley__rose_research_{ROSE}.md', md)

    def test_an_unknown_priority_is_listed_as_normal(self):
        self.questions(q('ODD?', ask='Aunt Rose', priority='urgent'),
                       q('LOW?', ask='Aunt Rose', priority='low'))
        md = self.section()
        self.assertLess(md.index('ODD?'), md.index('LOW?'))

    def test_nothing_to_ask_says_how_to_tag_one(self):
        self.questions(q('NOBODY?'))
        md = self.section()
        self.assertIn('No open question names someone to ask', md)
        self.assertIn('- ask:', md)

    def test_a_fresh_archive_lists_no_template_example(self):
        # The shipped notes/questions.md holds a commented-out example with
        # `ask: __________` and `priority: high`; it is not his question.
        template = ROOT / 'archive-template' / 'notes' / 'questions.md'
        (self.root / 'notes' / 'questions.md').write_text(
            template.read_text(encoding='utf-8'), encoding='utf-8')
        md = self.section()
        self.assertNotIn('__________', md)
        self.assertIn('No open question names someone to ask', md)
        # A real question after the example is still read.
        with (self.root / 'notes' / 'questions.md').open('a', encoding='utf-8') as fh:
            fh.write('\n' + q('REAL: who ran the store?', ask='Aunt Rose'))
        self.assertIn('REAL: who ran the store?', self.section())

    def test_his_question_pasted_inside_the_example_comment_is_still_read(self):
        # He copies the example, fills it in, but leaves it above the
        # template's closing `-->`: his question must not vanish.
        template = (ROOT / 'archive-template' / 'notes' / 'questions.md').read_text(
            encoding='utf-8')
        cut = template.rindex('-->')
        (self.root / 'notes' / 'questions.md').write_text(
            template[:cut] + q('PASTED: who ran the store?', ask='Aunt Rose')
            + template[cut:], encoding='utf-8')
        md = self.section()
        self.assertIn('PASTED: who ran the store?', md)
        self.assertNotIn('__________', md)

    def test_the_section_is_in_the_default_report(self):
        self.questions(q('OPEN?', ask='Aunt Rose'))
        result = report.run_report(self.root, {}, full=True)
        self.assertIn('## 5d. Questions to ask', result['markdown'])
        self.assertIn('questions-to-ask', result['sections'])


class LintPriorityTests(_Archive):
    def w190(self):
        findings, _registry = lint._run_lint_core(self.root, {})
        return [f for f in findings if f.code == 'W190']

    def test_a_word_other_than_high_normal_or_low_warns(self):
        self.questions(q('ODD?', priority='urgent'))
        found = self.w190()
        self.assertEqual(len(found), 1)
        self.assertIn('urgent', found[0].message)
        self.assertIn('ODD?', found[0].message)
        self.assertTrue(str(found[0].path).endswith('questions.md'))

    def test_research_file_priority_is_checked_too(self):
        self.research(q('ODD?', priority='hi'))
        found = self.w190()
        self.assertEqual(len(found), 1)
        self.assertIn('research', str(found[0].path))

    def test_the_three_words_in_any_case_and_no_line_are_fine(self):
        self.questions(q('A?', priority='High'), q('B?', priority='normal'),
                       q('C?', priority='low'), q('D?'))
        self.research(q('E?', priority='LOW'))
        self.assertEqual(self.w190(), [])

    def test_a_line_copied_from_the_template_is_fine(self):
        self.questions(q('T?', priority='high           # optional: high, normal or low'))
        self.assertEqual(self.w190(), [])


if __name__ == '__main__':
    unittest.main()
