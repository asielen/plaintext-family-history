"""
test_skills_quick_commands.py - no skill makes a routine step of a command
that reads or prints the whole archive.

In a large archive `fha find "Margaret Cole"` reads every text (minutes) and
plain `fha xref` prints every pair there is. The skills look a person up with
`fha find --sounds-like`, a source or place with `fha find --json … --kind …`,
and compare what was just reviewed with `fha xref --around`. Naming the slow
form to warn against it ("plain `fha xref`", "Never run `fha find "<name>"`")
is allowed.
"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FILES = sorted((ROOT / '.claude' / 'skills').rglob('*.md')) + [ROOT / 'AGENTS.md']

# A quoted name or a <name>/<text> placeholder right after `fha find`; an ID
# placeholder (<p-id>, <the current root_person p-id>) or a flag is fine.
_FIND = re.compile(r'fha find (?:"|<(?:name|text)\b)')
_XREF = re.compile(r'fha xref(?! --around)')
# Words before the opening backtick that warn against the command.
_WARNING = re.compile(r"\b(?:plain|(?:never|do not|don't) (?:run|use|type)) `$", re.IGNORECASE)
# Words after the closing backtick that name the tool and ask for no run.
_NAMED_ONLY = re.compile(r"`(?:'s| uses| belongs)")


def slow_steps(text: str) -> list[str]:
    """Each place in `text` that asks for one of the two slow commands."""
    found = []
    for pattern in (_FIND, _XREF):
        for m in pattern.finditer(text):
            before, after = text[:m.start()], text[m.end():]
            if _WARNING.search(before):
                continue
            if pattern is _XREF and _NAMED_ONLY.match(after):
                continue
            line = text[before.rfind('\n') + 1:].split('\n', 1)[0]
            found.append(line.strip()[:160])
    return found


class QuickCommandTests(unittest.TestCase):
    def test_no_skill_asks_for_a_whole_archive_lookup_or_pair_list(self) -> None:
        for path in FILES:
            with self.subTest(file=str(path.relative_to(ROOT))):
                self.assertEqual(slow_steps(path.read_text(encoding='utf-8')), [])

    def test_the_slow_forms_are_caught(self) -> None:
        for text in ('```\nfha find "Margaret Cole"   # who is it\n```',
                     'Resolve it (`fha find "<name>"`).', 'with `fha find <text>` first',
                     '```\nfha xref      # new pairs\n```', 'Then `fha xref`, and lint.',
                     'Never skip `fha xref`.', 'Never guess. Run `fha find "<name>"`.'):
            with self.subTest(text=text):
                self.assertEqual(len(slow_steps(text)), 1)

    def test_the_quick_forms_and_a_warning_pass(self) -> None:
        for text in ('`fha find --sounds-like "Margaret Cole"`',
                     '`fha find --json "San Diego" --kind place`', '`fha find <p-id>`',
                     '`fha find --text "Plains Junction"`', '`fha xref --around <s-id>`',
                     'Never run plain `fha xref` here.', '`fha confirm xref <c-a> <c-b>`',
                     'Never run `fha find "<name>"`.', 'Do not use `fha xref` for one source.'):
            with self.subTest(text=text):
                self.assertEqual(slow_steps(text), [])


if __name__ == '__main__':
    unittest.main()
