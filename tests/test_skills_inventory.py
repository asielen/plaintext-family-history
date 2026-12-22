"""
test_skills_inventory.py - the docs name every workflow skill that ships.

The skills directory is the inventory: each `.claude/skills/{name}/SKILL.md`
is one skill. Several docs list or count them (AGENTS.md's Playbooks
paragraph, CLAUDE.md, the skills README, TOOLING.md §16, TOOLING_INTERFACE.md
§2 and §3, _STANDARD.md). A new skill that one of those docs forgets leaves an
agent that never learns the skill exists, so the lists are checked against
the directory rather than against each other (AGENTS_TOOLING, "Inventory
changes are grep-driven").
"""

import re
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / '.claude' / 'skills'

_COUNT_WORDS = {
    10: 'ten', 11: 'eleven', 12: 'twelve', 13: 'thirteen', 14: 'fourteen',
    15: 'fifteen', 16: 'sixteen', 17: 'seventeen', 18: 'eighteen', 19: 'nineteen',
    20: 'twenty', 21: 'twenty-one', 22: 'twenty-two', 23: 'twenty-three',
    24: 'twenty-four', 25: 'twenty-five', 26: 'twenty-six',
}


def _skill_names() -> list[str]:
    return sorted(p.parent.name for p in SKILLS.glob('*/SKILL.md'))


def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding='utf-8')


class SkillsInventoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.names = _skill_names()
        self.word = _COUNT_WORDS[len(self.names)]

    def test_every_skill_is_named_in_each_list(self) -> None:
        tooling_16 = _read('TOOLING.md').split('## 16.', 1)[1].split('\n## ', 1)[0]
        lists = {
            'CLAUDE.md': _read('CLAUDE.md'),
            '.claude/skills/README.md': _read('.claude/skills/README.md'),
            'TOOLING.md §16': tooling_16,
            'TOOLING_INTERFACE.md': _read('TOOLING_INTERFACE.md'),
        }
        for doc, text in lists.items():
            for name in self.names:
                self.assertRegex(text, rf'(?<![\w-]){re.escape(name)}(?![\w-])',
                                 f'{doc} does not name the {name} skill')

    def test_counts_match_the_directory(self) -> None:
        for rel, pattern in (
            ('AGENTS.md', rf'\b{self.word.capitalize()} workflow playbooks\b'),
            ('.claude/skills/_STANDARD.md', rf'\bso {self.word} skills\b'),
            ('TOOLING.md', rf'\ball {self.word} authored and shipped\b'),
            ('TOOLING_INTERFACE.md', rf'\ball {self.word} SKILL\.md files\b'),
        ):
            self.assertRegex(_read(rel), pattern,
                             f'{rel} should count {self.word} skills')

    def test_every_side_file_is_named_by_its_skill(self) -> None:
        # A side file nothing points at is never read, so its rules are lost.
        for path in sorted(SKILLS.glob('*/*.md')):
            if path.name in ('SKILL.md', 'GAP.md'):
                continue
            with self.subTest(file=f'{path.parent.name}/{path.name}'):
                main = (path.parent / 'SKILL.md').read_text(encoding='utf-8')
                self.assertIn(f']({path.name})', main)
                text = path.read_text(encoding='utf-8')
                self.assertFalse(text.startswith('---'), 'a side file has no frontmatter')
                self.assertRegex(text, r'\A# .+\n\nRead this (when|before|if) ')

    def test_the_tester_checks_stay_out_of_what_he_installs(self) -> None:
        """`Done when` is for whoever tests a skill. Every skill has its list in
        tests/skill_evals/done_when, and no file that ships carries one."""
        done = ROOT / 'tests' / 'skill_evals' / 'done_when'
        self.assertEqual(sorted(p.stem for p in done.glob('*.md')), sorted(self.names))
        for path in sorted(SKILLS.glob('*/*.md')):
            with self.subTest(file=f'{path.parent.name}/{path.name}'):
                self.assertNotIn('\n## Done when', path.read_text(encoding='utf-8'))

    def test_every_link_between_skill_files_resolves(self) -> None:
        for path in sorted(SKILLS.glob('*/*.md')):
            text = path.read_text(encoding='utf-8')
            for target in re.findall(r'\]\((?!https?:)([^)#\s]+\.md)\)', text):
                if '_s-' in target or '{' in target:
                    continue
                with self.subTest(file=f'{path.parent.name}/{path.name}', link=target):
                    self.assertTrue((path.parent / target).resolve().is_file())

    def test_frontmatter_name_matches_folder(self) -> None:
        for name in self.names:
            text = (SKILLS / name / 'SKILL.md').read_text(encoding='utf-8')
            head = yaml.safe_load(text.split('---', 2)[1])
            self.assertEqual(head.get('name'), name)
            self.assertEqual(sorted(head), ['description', 'name'], name)


class SkillDescriptionTests(unittest.TestCase):
    """What he says opens the right skill.

    A description is all an agent sees before it picks a skill, and a harness
    with many skills installed cuts each one short from the end. So the words
    he would say come first, and the whole of it stays short.
    """

    MAX_CHARS = 300

    # What he says -> the one skill whose description carries those words.
    OWNED_PHRASES = {
        'file this': 'process-source',
        "file what's in the inbox": 'process-source',
        "birth date is wrong": 'review-claims',
        'correct a fact': 'review-claims',
        "aren't our family": 'merge-identities',
        'update the website': 'share-and-export',
        'make a page about their wedding': 'write-biography',
        'who is this in the photo?': 'find-photos',
        'write to the county': 'records-to-get',
        'save this page': 'capture-source',
        'sent me her tree file': 'import-tree',
        'is all of this really': 'merge-identities',
        "edited the site's pages by hand": 'edit-site-page',
        'suggest tags': 'write-biography',
        'transcribe this recording': 'import-recordings',
        'write a summary': 'mine-transcript',
    }

    def setUp(self) -> None:
        self.descriptions = {}
        for name in _skill_names():
            text = (SKILLS / name / 'SKILL.md').read_text(encoding='utf-8')
            head = yaml.safe_load(text.split('---', 2)[1])
            self.descriptions[name] = head['description'].strip()

    def test_each_is_short_and_opens_with_his_words(self) -> None:
        for name, words in self.descriptions.items():
            with self.subTest(skill=name):
                self.assertLessEqual(len(words), self.MAX_CHARS)
                self.assertTrue(words.startswith('"'),
                                'the first thing in it is a phrase he would say')
                self.assertNotIn('`fha', words, 'commands belong in the body')

    def test_each_owned_phrase_is_in_one_description(self) -> None:
        for phrase, owner in self.OWNED_PHRASES.items():
            with self.subTest(phrase=phrase):
                holders = [name for name, words in self.descriptions.items()
                           if phrase in words.lower()]
                self.assertEqual(holders, [owner])


if __name__ == '__main__':
    unittest.main()
