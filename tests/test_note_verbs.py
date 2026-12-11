"""
test_note_verbs.py - the small verbs that write a note or a section, so no skill
hand-edits these files (issue #746, 5e-3b).

  fha site home            the words at the top of the home page (`notes/home.md`)
  fha person aka           other names, with the `aliases:` mirror kept in step
  fha story ...            narratives under notes/narratives/
  fha person edit --section questions    the Open Questions section
  fha confirm discovery --edit / --remove

Each verb changes only what it names: every other byte of the file stays.
Fixtures only: temp trees, never a real archive.
Run: py -3.14 -m pytest tests/test_note_verbs.py -q -n 1
"""

import argparse
import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import site_home
from _lib import shell_quote, EXIT_CLEAN, EXIT_ERRORS, EXIT_FAILURE, EXIT_WARNINGS

THOMAS = 'p-aaaaaaaaaa'


def _run(func, *a, **kw):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = func(*a, **kw)
    return code, out.getvalue(), err.getvalue()


class _Base(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / 'arc'
        (self.root / 'notes').mkdir(parents=True)
        (self.root / 'people').mkdir()
        (self.root / 'fha.yaml').write_text('root_person: p-aaaaaaaaaa\n', encoding='utf-8')

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def read(self, path: Path) -> bytes:
        return path.read_bytes()


# ── site home ────────────────────────────────────────────────────────────────

class SiteHomeTests(_Base):
    def home_args(self, **kw):
        base = dict(step='home', words=[], home_text=None, home_file=None, home_show=False,
                    dry_run=False, root=str(self.root))
        base.update(kw)
        return argparse.Namespace(**base)

    @property
    def home(self) -> Path:
        return self.root / 'notes' / 'home.md'

    def test_text_writes_the_file_and_prints_undo(self) -> None:
        self.home.write_bytes(b'Old welcome.\n')
        code, out, _ = _run(site_home.cmd_home, self.home_args(home_text='New welcome.'))
        self.assertEqual(code, EXIT_CLEAN)
        self.assertEqual(self.read(self.home), b'New welcome.\n')
        self.assertIn('-Old welcome.', out)
        self.assertIn('+New welcome.', out)
        self.assertIn('To undo: fha site home --text ' + shell_quote('Old welcome.'), out)

    def test_dry_run_writes_nothing(self) -> None:
        self.home.write_bytes(b'Old welcome.\n')
        code, out, _ = _run(site_home.cmd_home,
                            self.home_args(home_text='New welcome.', dry_run=True))
        self.assertEqual(code, EXIT_CLEAN)
        self.assertEqual(self.read(self.home), b'Old welcome.\n')
        self.assertIn('[dry-run]', out)

    def test_crlf_file_keeps_its_line_endings(self) -> None:
        self.home.write_bytes(b'Line one.\r\nLine two.\r\n')
        _run(site_home.cmd_home, self.home_args(home_text='Line one.\nLine three.'))
        self.assertEqual(self.read(self.home), b'Line one.\r\nLine three.\r\n')

    def test_file_option_reads_the_words_from_a_file(self) -> None:
        src = self.root / 'words.txt'
        src.write_bytes('Welcome to the Hartleys.\nCome in.\n'.encode('utf-8'))
        code, _, _ = _run(site_home.cmd_home, self.home_args(home_file=str(src)))
        self.assertEqual(code, EXIT_CLEAN)
        self.assertEqual(self.read(self.home), b'Welcome to the Hartleys.\nCome in.\n')

    def test_empty_text_is_refused_and_the_file_is_untouched(self) -> None:
        self.home.write_bytes(b'Keep me.\n')
        code, _, err = _run(site_home.cmd_home, self.home_args(home_text='   '))
        self.assertEqual(code, EXIT_FAILURE)
        self.assertIn('empty', err)
        self.assertEqual(self.read(self.home), b'Keep me.\n')

    def test_same_words_say_no_change(self) -> None:
        self.home.write_bytes(b'Same.\n')
        code, out, _ = _run(site_home.cmd_home, self.home_args(home_text='Same.'))
        self.assertEqual(code, EXIT_CLEAN)
        self.assertIn('no change', out)

    def test_show_prints_the_file_and_handles_a_missing_one(self) -> None:
        code, out, _ = _run(site_home.cmd_home, self.home_args(home_show=True))
        self.assertEqual(code, EXIT_CLEAN)
        self.assertIn('does not exist yet', out)
        self.home.write_bytes(b'Hello.\n')
        code, out, _ = _run(site_home.cmd_home, self.home_args(home_show=True))
        self.assertEqual(out, 'Hello.\n')

    def test_exactly_one_of_text_file_show(self) -> None:
        code, _, err = _run(site_home.cmd_home, self.home_args())
        self.assertEqual(code, EXIT_ERRORS)
        code, _, err = _run(site_home.cmd_home,
                            self.home_args(home_text='x', home_show=True))
        self.assertEqual(code, EXIT_ERRORS)
        self.assertFalse(self.home.exists())

    def test_a_link_to_a_moved_section_is_warned_about(self) -> None:
        code, out, _ = _run(site_home.cmd_home,
                            self.home_args(home_text='See the [family tree](#tree).'))
        self.assertEqual(code, EXIT_CLEAN)
        self.assertIn('Warning:', out)
        self.assertIn('#tree', out)
        self.assertTrue(self.home.exists())

    def test_serve_uses_the_same_writer(self) -> None:
        import serve
        import inspect
        src = inspect.getsource(serve._verb_home_edit)
        self.assertIn('site_home.edit_home', src)

    def test_the_command_line_reads_through_fha(self) -> None:
        import fha
        self.home.write_bytes(b'Old.\n')
        argv = ['site', 'home', '--text', 'Via fha.', '--root', str(self.root)]
        code, _, _ = _run(fha.main, argv)
        self.assertEqual(code, EXIT_CLEAN)
        self.assertEqual(self.read(self.home), b'Via fha.\n')


# ── the skills use the verbs ─────────────────────────────────────────────────

SKILLS = ROOT / '.claude' / 'skills'


def _skill(name):
    return (SKILLS / name / 'SKILL.md').read_text(encoding='utf-8')


class SkillsUseTheVerbsTests(unittest.TestCase):
    def test_reconcile_site_edits_writes_home_with_the_verb(self) -> None:
        text = _skill('reconcile-site-edits')
        self.assertIn('fha site home --file', text)
        self.assertIn('fha site home --show', text)

    def test_no_skill_tells_the_agent_to_edit_home_md_by_hand(self) -> None:
        import re
        for path in SKILLS.glob('*/SKILL.md'):
            text = path.read_text(encoding='utf-8')
            self.assertNotRegex(text, r'(?i)(edit|rewrite|overwrite) `?notes/home\.md`? by hand',
                                path.name)


if __name__ == '__main__':
    unittest.main()
