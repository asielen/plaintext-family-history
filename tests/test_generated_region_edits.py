"""
test_generated_region_edits.py - a hand edit inside a generated list is named,
not lost in silence (#623, SPEC §2 principle 6).

The owner corrects a line in a profile's `## Sources` list, or in a town's
"Who was here", and the next refresh rewrites the list from the records. The
list stays the tools' (owner decision 2026-12-03), but the refresh now says
which file and which list he changed and where the change belongs, and
`fha lint` W201 says the same before any refresh. An untouched list gives
neither. Temp copies throughout; the example archive is never written.
"""

import contextlib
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
import views  # noqa: E402
from _lib import (  # noqa: E402
    GENERATED_REGION_STAMPS_NAME,
    GeneratedRegionStamps,
    generated_region_bodies,
    load_fha_yaml,
)

PID = 'P-9aaaaaaaaa'
SID = 'S-9aaaaaaaaa'
FOLDER = '040 Cur Hartley'
PAGE = 'places/fairview_l-7c1a9f4e22.md'
MY_LINE = '- Aunt Rose says the 1880 census misspells the name'


def _loud(fn, *args, **kwargs):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        result = fn(*args, **kwargs)
    return result, out.getvalue(), err.getvalue()


def _index(root: Path) -> None:
    _loud(index_mod.build_index, root, load_fha_yaml(root))


def _w201(root: Path) -> list:
    findings, _registry = _loud(lint._run_lint_core, root, {})[0]
    return [f for f in findings if f.code == 'W201']


def _type_into_region(path: Path, region: str, line: str) -> None:
    """Add `line` just above the region's END marker, as a person would."""
    text = path.read_bytes().decode('utf-8')
    end = f'<!-- GENERATED-END {region} -->'
    assert end in text, end
    path.write_bytes(text.replace(end, f'{line}\n\n{end}', 1).encode('utf-8'))


class ProfileSourcesListTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        folder = self.root / 'people' / FOLDER
        folder.mkdir(parents=True)
        (self.root / 'sources' / 'notes').mkdir(parents=True)
        (self.root / 'fha.yaml').write_text('roots:\n  documents: documents\n',
                                            encoding='utf-8')
        self.profile = folder / f'hartley__cur_{PID}.md'
        self.profile.write_bytes(
            (f'---\nid: {PID}\nname: Cur Hartley\nliving: false\ntier: curated\n'
             '---\n\n# Cur Hartley\n\n## Biography\n\nx\n').encode('utf-8'))
        (self.root / 'sources' / 'notes' / f'first_{SID.lower()}.md').write_bytes((
            f'---\nid: {SID}\ntitle: Kingfisher Directory\nsource_type: other\n'
            'date: 1899\n---\n\n## Claims\n```yaml\n'
            '- value: "lived at Kingfisher Lane"\n  id: C-9aaaaaaaaa\n  type: residence\n'
            f'  persons: [{PID}]\n  date: 1899\n  status: accepted\n'
            '  reviewed: 2026-01-01\n  confidence: high\n'
            '  information: primary\n  evidence: direct\n  notes: x.\n```\n'
        ).encode('utf-8'))
        _index(self.root)
        _loud(views.run_sources_index, self.root, PID)
        self.rel = self.profile.relative_to(self.root).as_posix()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_the_refresh_stamps_what_it_wrote_in_the_cache(self) -> None:
        self.assertTrue((self.root / '.cache' / GENERATED_REGION_STAMPS_NAME).is_file())
        stamps = GeneratedRegionStamps(self.root)
        self.assertEqual(stamps.paths(), [self.root / self.rel])

    def test_an_untouched_list_gives_no_warning_on_refresh_or_in_lint(self) -> None:
        self.assertEqual(_w201(self.root), [])
        _res, _out, err = _loud(views.run_sources_index, self.root, PID)
        self.assertNotIn('changed by hand', err)
        self.assertEqual(_w201(self.root), [])

    def test_a_hand_edit_is_named_by_lint_and_by_the_refresh(self) -> None:
        _type_into_region(self.profile, 'sources-index', MY_LINE)

        found = _w201(self.root)
        self.assertEqual(len(found), 1)
        self.assertEqual(Path(found[0].path).resolve(), self.profile.resolve())
        # Lint prints the finding's path itself, so the message does not repeat it.
        self.assertNotIn(self.rel, found[0].message)
        self.assertNotIn('hartley__cur_', found[0].message)
        self.assertIn('"## Sources" list', found[0].message)
        self.assertIn('claim on that source record', found[0].message)
        self.assertIn('next `fha views refresh` will write over it', found[0].message)

        _index(self.root)   # his edit to the profile stales the index, as any edit does
        _res, _out, err = _loud(views.run_sources_index, self.root, PID)
        self.assertIn('WARNING:', err)
        self.assertIn(self.rel, err)
        self.assertIn('"## Sources" list', err)
        self.assertIn('This refresh wrote over that change', err)
        self.assertIn(MY_LINE, err)   # his words, so he can put them where they belong

        # The refresh still rewrites the region; the warning is the only change.
        self.assertNotIn(MY_LINE, self.profile.read_bytes().decode('utf-8'))
        # Once rewritten, the list is the tools' again: nothing left to warn about.
        self.assertEqual(_w201(self.root), [])
        _index(self.root)
        _res, _out, err = _loud(views.run_sources_index, self.root, PID)
        self.assertNotIn('changed by hand', err)

    def test_edits_outside_the_markers_and_resaves_are_not_hand_edits(self) -> None:
        text = self.profile.read_bytes().decode('utf-8')
        # Another editor re-saves with CRLF and trailing spaces; he writes prose.
        text = text.replace('\n', '  \r\n') + 'More of his own words.\r\n'
        self.profile.write_bytes(text.encode('utf-8'))
        self.assertEqual(_w201(self.root), [])

    def test_a_working_copy_kept_in_step_by_git_gives_no_w201(self) -> None:
        # Another machine refreshed the list and this copy pulled it; the
        # stamps in this machine's .cache/ are not the other machine's.
        _type_into_region(self.profile, 'sources-index', MY_LINE)
        (self.root / 'WORKING_COPY').write_bytes(b'')
        self.assertEqual(_w201(self.root), [])

    def test_no_cache_means_no_warning_never_an_error(self) -> None:
        (self.root / '.cache' / GENERATED_REGION_STAMPS_NAME).unlink()
        _type_into_region(self.profile, 'sources-index', MY_LINE)
        self.assertEqual(_w201(self.root), [])
        _index(self.root)
        _res, _out, err = _loud(views.run_sources_index, self.root, PID)
        self.assertNotIn('changed by hand', err)
        self.assertNotIn(MY_LINE, self.profile.read_bytes().decode('utf-8'))


class MessageWordingTests(unittest.TestCase):
    def test_the_summary_lines_were_changed(self) -> None:
        from _lib import generated_region_edit_message
        msg = generated_region_edit_message('x.md', 'summary', written=False)
        self.assertIn('lines under the title were changed by hand', msg)
        msg = generated_region_edit_message('x.md', 'sources-index', written=False)
        self.assertIn('list was changed by hand', msg)

    def test_lint_wording_leaves_out_the_path(self) -> None:
        from _lib import generated_region_edit_message
        msg = generated_region_edit_message(None, 'sources-index', written=False)
        self.assertTrue(msg.startswith('The "## Sources" list was changed'), msg)


class PlacePageListTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / 'archive'
        shutil.copytree(ROOT / 'example-archive', self.root,
                        ignore=shutil.ignore_patterns('generated', '.cache'))
        _index(self.root)
        _loud(views.run_places, self.root)
        self.page = self.root / PAGE

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_an_untouched_page_gives_no_warning(self) -> None:
        self.assertEqual(_w201(self.root), [])
        _res, _out, err = _loud(views.run_places, self.root)
        self.assertNotIn('changed by hand', err)

    def test_a_hand_edit_in_who_was_here_is_named(self) -> None:
        _type_into_region(self.page, 'people', '- My great-uncle Walt lived here too')
        found = _w201(self.root)
        self.assertEqual([Path(f.path).resolve() for f in found], [self.page.resolve()])
        self.assertNotIn('fairview_', found[0].message)
        self.assertIn('"Who was here" list', found[0].message)

        _res, _out, err = _loud(views.run_places, self.root, dry_run=True)
        self.assertIn('"Who was here" list', err)
        self.assertIn('will write over it', err)

        _res, _out, err = _loud(views.run_places, self.root)
        self.assertIn(PAGE, err)
        self.assertIn('"Who was here" list', err)
        self.assertIn('My great-uncle Walt lived here too', err)
        body = generated_region_bodies(self.page.read_bytes().decode('utf-8'))['people']
        self.assertNotIn('- My great-uncle Walt lived here too', body)
        self.assertEqual(_w201(self.root), [])


if __name__ == '__main__':
    unittest.main()
