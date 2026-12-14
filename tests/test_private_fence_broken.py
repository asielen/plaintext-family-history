"""A private fence whose opening line lost its `-->` keeps its words home (#827).

He fences a line with `<!-- private` but the `-->` never made it onto the
line. Before this, every shared copy read that line as an ordinary comment:
the family site printed the fenced line and the broken `<!-- private` with it.
SPEC section 16c says a fence that is not closed hides everything after it,
and that is what a broken opening line now does, on every surface that cuts
a fence: a person page, a place page, a story, a source record's own words,
a transcript, `fha packet` and `fha wikitree`. The owner's preview still
shows the words, as it does for any fence. `fha lint` (W210) names the line
and the fix, so he hears about it when the file is written.

Built on a copy of the fictional example archive, as
tests/test_private_fence_surfaces.py does.
"""

import contextlib
import importlib.util
import io
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import index as index_mod  # noqa: E402
import lint  # noqa: E402
import packet  # noqa: E402
import wikitree  # noqa: E402

_spec = importlib.util.spec_from_file_location('fha_site', ROOT / 'tools' / 'site.py')
site_mod = importlib.util.module_from_spec(_spec)
sys.modules['fha_site'] = site_mod
_spec.loader.exec_module(site_mod)

PID = 'p-de957bcda1'          # Thomas Edward Hartley
PLACE = 'l-7c1a9f4e22'        # Fairview
PROOF = 's-3p8v6n0d5t'        # the proof argument on Thomas's parents
NOTICE = 's-ea61339378'       # the 1871 marriage notice, with a transcript
STORY = 'how-the-hartleys-came-to-fairview'


def _broken(tag: str) -> str:
    """The issue's input, with words that say where each line came from."""
    return (f'{tag}-BEFORE words.\n'
            '<!-- private\n'
            f'{tag}-FENCED a line meant to stay home\n'
            '<!-- /private -->\n'
            f'{tag}-AFTER\n')


def _plant(path: Path, anchor: str, tag: str) -> int:
    """Put the broken fence right after `anchor` in `path`; return the line
    number of the broken `<!-- private` line."""
    text = path.read_text(encoding='utf-8')
    at = text.index(anchor) + len(anchor)
    text = text[:at] + _broken(tag) + text[at:]
    path.write_bytes(text.encode('utf-8'))
    return text[:at].count('\n') + 2


class BrokenOpeningLineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        tmp = Path(cls._tmp.name)
        cls.root = tmp / 'archive'
        shutil.copytree(ROOT / 'example-archive', cls.root,
                        ignore=shutil.ignore_patterns('generated', '.cache', 'out'))
        r = cls.root
        cls.files = {
            'BIO': (next(r.glob(f'people/**/hartley__thomas_edward_{PID}.md')), '## Biography\n'),
            'PLACE': (r / 'places' / f'fairview_{PLACE}.md', '## Description\n'),
            'STORY': (r / 'notes' / 'narratives' / f'{STORY}.md', 'the town\'s newspaper.\n\n'),
            'PROOF': (next(r.glob(f'sources/proofs/*_{PROOF}.md')), '## The reasoning\n\n'),
            'NOTE': (r / 'documents' / 'newspaper' / f'1871-marriage-notice-fairview_{NOTICE}.txt',
                     'MARRIED.\n'),
        }
        cls.lines = {tag: _plant(path, anchor, tag) for tag, (path, anchor) in cls.files.items()}
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            index_mod.build_index(cls.root, {})
            shared = site_mod.run_site(cls.root, tmp / 'site', linked=False)
            linked = site_mod.run_site(cls.root, tmp / 'linked', linked=True)
            wt_res = wikitree.run_wikitree(cls.root, PID)
            pk_res = packet.run_packet(cls.root, PID, tmp / 'out', no_photos=True)
            cls.findings, _ = lint._run_lint_core(cls.root, {})
        assert shared['status'] == 'ok', shared['messages']
        assert linked['status'] == 'ok', linked['messages']
        assert wt_res['status'] == 'ok', wt_res['messages']
        assert pk_res['status'] == 'ok', pk_res['messages']

        def pages(out: Path) -> dict[str, str]:
            return {tag: (out / rel).read_text(encoding='utf-8') for tag, rel in (
                ('BIO', f'persons/{PID}.html'), ('PLACE', f'places/{PLACE}.html'),
                ('STORY', f'stories/{STORY}.html'), ('PROOF', f'sources/{PROOF}.html'),
                ('NOTE', f'sources/{NOTICE}.html'))}
        cls.shared = pages(tmp / 'site')
        cls.linked = pages(tmp / 'linked')
        cls.wikitree = wt_res['text']
        cls.packet = next((pk_res['packet_dir'] / 'profile').glob('*.md')).read_text(
            encoding='utf-8')

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_the_shared_site_prints_neither_the_fenced_line_nor_the_broken_one(self):
        for tag, page in self.shared.items():
            with self.subTest(page=tag):
                self.assertIn(f'{tag}-BEFORE words.', page)
                self.assertNotIn(f'{tag}-FENCED', page)
                self.assertNotIn('&lt;!-- private', page)
                self.assertNotIn('<!-- private', page)

    def test_everything_after_a_broken_opening_line_stays_home(self):
        # Which words it meant to fence cannot be told, so all of them stay
        # home, as with an opening line never closed (SPEC section 16c).
        for tag, page in self.shared.items():
            with self.subTest(page=tag):
                self.assertNotIn(f'{tag}-AFTER', page)

    def test_the_preview_shows_the_words_as_for_any_fence(self):
        for tag, page in self.linked.items():
            with self.subTest(page=tag):
                self.assertIn(f'{tag}-FENCED a line meant to stay home', page)
                self.assertNotIn('&lt;!-- private', page)

    def test_packet_and_wikitree_leave_the_fenced_line_out(self):
        for surface, text in (('packet', self.packet), ('wikitree', self.wikitree)):
            with self.subTest(surface=surface):
                self.assertIn('BIO-BEFORE words.', text)
                self.assertNotIn('BIO-FENCED', text)
                self.assertNotIn('BIO-AFTER', text)
                self.assertNotIn('<!-- private', text)

    def test_lint_names_each_broken_line_and_the_fix(self):
        found = {Path(f.path).resolve(): f for f in self.findings if f.code == 'W210'}
        for tag, (path, _anchor) in self.files.items():
            with self.subTest(file=tag):
                f = found.get(path.resolve())
                self.assertIsNotNone(f, sorted(str(p) for p in found))
                self.assertEqual(f.severity, 'W')
                self.assertIn(f'line {self.lines[tag]}:', f.message)
                self.assertIn('missing its closing "-->"', f.message)
                self.assertIn('Add " -->" at the end of that line', f.message)
        self.assertEqual(len(found), len(self.files))


if __name__ == '__main__':
    unittest.main()
