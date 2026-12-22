"""
test_normalize_places.py - the normalize-places skill's machine-checkable parts.

Two records name one cemetery in different words, and a page tells the family
the records disagree about where he was buried. The skill settles that with
commands that already exist. A command or flag it names that does not exist
would leave him stuck halfway, so each one shown is checked here, and the
records the skill's eval cases use go through its steps.
"""

import contextlib
import io
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import fha
from test_same_name_check import _fha_commands

SKILLS = ROOT / '.claude' / 'skills'
SKILL = SKILLS / 'normalize-places' / 'SKILL.md'
OVERLAYS = ROOT / 'tests' / 'skill_evals' / 'overlays'


def _run(*argv: str) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        try:
            code = fha.main(list(argv))
        except SystemExit as exc:
            code = exc.code
    return code, out.getvalue()


class SkillShapeTests(unittest.TestCase):
    def test_the_skill_has_the_standard_shape(self) -> None:
        text = SKILL.read_text(encoding='utf-8')
        head = yaml.safe_load(text.split('---', 2)[1])
        self.assertEqual(head.get('name'), 'normalize-places')
        self.assertEqual(sorted(head), ['description', 'name'])
        for section in ('## When this runs', '## The contract for this skill',
                        '## Flow', '## Guardrails', '## Done when'):
            self.assertIn(section, text)

    def test_every_flag_shown_exists(self) -> None:
        commands = _fha_commands(SKILL.read_text(encoding='utf-8'))
        self.assertGreater(len(commands), 8)
        for words in commands:
            verb = []
            for w in words:
                if not re.fullmatch(r'[a-z-]+', w) or w.startswith('-'):
                    break
                verb.append(w)
            with self.subTest(command=' '.join(words)):
                code, usage = _run(*verb, '--help')
                self.assertEqual(code, 0, usage)
                for flag in (w for w in words if w.startswith('--')):
                    self.assertIn(flag, usage)

    def test_place_research_hands_name_questions_over(self) -> None:
        self.assertIn('normalize-places',
                      (SKILLS / 'place-research' / 'SKILL.md').read_text(encoding='utf-8'))


class StepsOnTheExampleArchiveTests(unittest.TestCase):
    """The skill's steps on the example archive plus its eval records."""

    def _archive(self, overlay: str) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / 'archive'
        shutil.copytree(ROOT / 'example-archive', self.root,
                        ignore=shutil.ignore_patterns('.cache', 'generated'))
        shutil.copytree(OVERLAYS / overlay, self.root, dirs_exist_ok=True)
        self._fha('index')

    def _fha(self, *argv: str) -> str:
        code, out = _run(*argv, '--root', str(self.root))
        self.assertIn(code, (0, 1), out)
        return out

    def _place_words(self) -> list[bytes]:
        return [line for f in sorted((self.root / 'sources').rglob('*.md'))
                for line in f.read_bytes().splitlines(keepends=True) if b'place_text:' in line]

    def test_one_cemetery_under_two_names_agrees_after_his_yes(self) -> None:
        self._archive('two-names-one-cemetery')
        words = self._place_words()
        listed = self._fha('places', 'candidates', '--unsettled')
        self.assertIn('Names the records disagree over (2)', listed)
        self.assertLess(listed.index('Elm Hill'), listed.index('Topeka'))
        self.assertIn('fits more than one registered place', self._fha('places', 'link'))

        self._fha('confirm', 'place', 'c-4t8w2n6r0a', 'c-5v9x3p7s1a', '--name',
                  'Elm Hill Cemetery', '--hierarchy',
                  'Elm Hill Cemetery, Fairview, Breton County, Kansas, USA')
        self._fha('places', 'link', '--apply')

        self.assertNotIn('Elm Hill', self._fha('places', 'candidates', '--unsettled'))
        self.assertIn('No fact of Charley Layng',
                      self._fha('compare', 'p-ajnng40q36', '--accepted-only'))
        # "Easton" fits a town in New York and one in Kansas: it stays unlinked.
        self.assertIn('"Easton"', self._fha('places', 'candidates', '--unsettled'))
        self.assertEqual(self._place_words(), words)

    def test_a_declined_name_stays_unlinked_when_the_others_are_linked(self) -> None:
        # `fha places link` cannot know he said no: the name is still on its
        # list, which is why the skill links the others one by one.
        self._archive('declined-place-name')
        listed = self._fha('places', 'link')
        self.assertIn('"Fairview City"', listed)
        self.assertIn('"Fairview, Kansas"', listed)
        self._fha('confirm', 'place', 'c-7x1z5r9v3a', '--into', 'l-7c1a9f4e22')
        listed = self._fha('places', 'link')
        self.assertIn('"Fairview City"', listed)
        self.assertNotIn('"Fairview, Kansas"', listed)


if __name__ == '__main__':
    unittest.main()
