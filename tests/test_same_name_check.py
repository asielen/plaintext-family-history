"""
test_same_name_check.py - the same-name-check skill's machine-checkable parts.

A man known from one birth entry can collect the death and marriages of a
same-name contemporary because every online tree merged them, and a family
reading his page then repeats a death that was never his. The skill audits
what ties each record to a person, and `process-source` and `review-claims`
run its neighbour check before a death, burial or marriage is attached.

A SKILL.md is prose (_STANDARD.md §9), but two parts of it a machine can
check: every `fha` command it shows exists with the flags it names, and the
two skills that attach records point at the check.
"""

import re
import subprocess
import sys
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / '.claude' / 'skills'
SKILL = SKILLS / 'same-name-check' / 'SKILL.md'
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
    def test_the_skill_exists_with_the_standard_frontmatter(self) -> None:
        text = SKILL.read_text(encoding='utf-8')
        head = yaml.safe_load(text.split('---', 2)[1])
        self.assertEqual(head.get('name'), 'same-name-check')
        self.assertEqual(sorted(head), ['description', 'name'])
        for section in ('## When this runs', '## The contract for this skill',
                        '## Flow', '## Guardrails', '## Done when'):
            self.assertIn(section, text)

    def test_the_skill_writes_nothing_without_his_yes(self) -> None:
        text = SKILL.read_text(encoding='utf-8')
        self.assertIn('Nothing moves without his yes', text)
        # Confirmed moves go to the skills that own them.
        self.assertIn('merge-identities', text)
        self.assertIn('weigh-evidence', text)


class AttachingSkillsRunTheCheckTests(unittest.TestCase):
    def test_process_source_and_review_claims_check_before_a_death_burial_or_marriage(self) -> None:
        for name in ('process-source', 'review-claims'):
            with self.subTest(skill=name):
                text = re.sub(r'\s+', ' ', (SKILLS / name / 'SKILL.md').read_text(encoding='utf-8'))
                self.assertIn('same-name-check', text)
                self.assertIn('a death, burial or marriage', text)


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
