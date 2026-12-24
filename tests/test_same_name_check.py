"""
test_same_name_check.py - the machine-checkable parts of the same-name check
(merge-identities' same-name.md).

A man known from one birth entry can collect the death and marriages of a
same-name contemporary because every online tree merged them, and a family
reading his page then repeats a death that was never his. The check audits
what ties each record to a person, and `process-source` and `review-claims`
run its neighbour check before a death, burial or marriage is attached.

A skill file is prose (_STANDARD.md §9), but two parts of it a machine can
check: every `fha` command it shows exists with the flags it names, and the
two skills that attach records point at the check.
"""

import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / '.claude' / 'skills'
SKILL = SKILLS / 'merge-identities' / 'same-name.md'
FHA = ROOT / 'tools' / 'fha.py'


def _fha_commands(text: str) -> list[list[str]]:
    """Every `fha …` line inside the skill's fenced blocks, as words, with
    `<placeholder>` arguments and trailing comments dropped."""
    commands = []
    for block in re.findall(r'```[a-z]*\n(.*?)```', text, flags=re.S):
        block = re.sub(r'\\\n\s*', ' ', block)
        for line in block.splitlines():
            line = line.split('  #', 1)[0].strip()
            if not line.startswith('fha '):
                continue
            line = re.sub(r'<[^>]*>', 'X', line)
            commands.append(re.findall(r'"[^"]*"|\S+', line)[1:])
    return commands


class SkillShapeTests(unittest.TestCase):
    def test_the_check_is_a_side_file_its_skill_points_at(self) -> None:
        text = SKILL.read_text(encoding='utf-8')
        self.assertFalse(text.startswith('---'), 'a side file has no frontmatter')
        for section in ('## When this runs', '## The rules for this check',
                        '## Flow', '## Guardrails'):
            self.assertIn(section, text)
        main = (SKILLS / 'merge-identities' / 'SKILL.md').read_text(encoding='utf-8')
        self.assertIn('(same-name.md)', main)

    def test_the_skill_writes_nothing_without_his_yes(self) -> None:
        text = SKILL.read_text(encoding='utf-8')
        self.assertIn('Nothing moves without his yes', text)
        # Confirmed moves go to the step or skill that owns them.
        self.assertIn('(SKILL.md) (steps 4a, 4b and 3b)', text)
        self.assertIn('weigh-evidence', text)


class AttachingSkillsRunTheCheckTests(unittest.TestCase):
    PLACES = (SKILLS / 'process-source' / 'SKILL.md',
              SKILLS / 'review-claims' / 'SKILL.md', SKILL)

    def test_process_source_and_review_claims_check_before_a_death_burial_or_marriage(self) -> None:
        for name in ('process-source', 'review-claims'):
            with self.subTest(skill=name):
                text = re.sub(r'\s+', ' ', (SKILLS / name / 'SKILL.md').read_text(encoding='utf-8'))
                self.assertIn('same-name.md', text)
                self.assertIn('a death, burial or marriage', text)

    def test_the_check_searches_first_given_name_and_surname_and_the_surname_alone(self) -> None:
        # `fha find --sounds-like "Thomas Edward Hartley"` finds only Thomas
        # Edward; "Thomas Hartley" also finds the Easton Thomas with no middle
        # name. A middle name in the query hides the neighbour the check is for.
        for path in self.PLACES:
            with self.subTest(skill=path.parent.name):
                text = re.sub(r'\s+', ' ', path.read_text(encoding='utf-8'))
                self.assertIn('first given name and surname only', text)
                self.assertIn('a middle name shuts out the record that has none', text)
        # The check itself names both searches; the two skills that run it for
        # every record ask `fha brief`, which runs them, the surname as a name of its own.
        check, filing, review = (re.sub(r'\s+', ' ', path.read_text(encoding='utf-8'))
                                 for path in (SKILL, *self.PLACES[:2]))
        self.assertIn('fha find --sounds-like "<first given name> <surname>"', check)
        self.assertIn('fha find --sounds-like "<surname>"', check)
        self.assertIn('fha brief --from-file waiting.yaml', filing)
        self.assertIn('- who: [Hartley] # each surname alone, as an entry of its own', filing)
        self.assertIn('fha brief --who "<first given name> <surname>" "<surname>" --kind death', review)

    def test_the_check_speaks_of_two_people_not_two_men(self) -> None:
        # The rule covers a woman's marriage and burial too.
        for path in self.PLACES:
            with self.subTest(skill=path.parent.name):
                text = path.read_text(encoding='utf-8')
                self.assertNotIn('two men', text)


class SkillCommandsExistTests(unittest.TestCase):
    def test_every_command_and_flag_in_the_skill_exists(self) -> None:
        commands = _fha_commands(SKILL.read_text(encoding='utf-8'))
        self.assertGreater(len(commands), 5)
        seen = set()
        for words in commands:
            verbs = []
            for word in words:
                if word.startswith('-') or word.startswith('"') or word == 'X':
                    break
                if re.match(r'^[a-z][a-z-]*$', word) and len(verbs) < 2:
                    verbs.append(word)
                else:
                    break
            flags = sorted({w for w in words if w.startswith('--')})
            key = (tuple(verbs), tuple(flags))
            if key in seen:
                continue
            seen.add(key)
            with self.subTest(command=' '.join(['fha', *words])):
                run = subprocess.run(
                    [sys.executable, str(FHA), *verbs, '--help'],
                    capture_output=True, text=True, encoding='utf-8', cwd=ROOT)
                self.assertEqual(run.returncode, 0, run.stderr)
                for flag in flags:
                    self.assertRegex(run.stdout, rf'(?<![\w-]){re.escape(flag)}(?![\w-])',
                                     f'fha {" ".join(verbs)} has no {flag}')


if __name__ == '__main__':
    unittest.main()
