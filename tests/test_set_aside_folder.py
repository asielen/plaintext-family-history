"""The `set-aside/` folder is a record folder the tools keep clear of.

What the owner gets: the records he sets aside (SPEC §9, the `set-aside/`
folder of SPEC §12) are never mixed with a site build or a browser add-on.
A site built into that folder would clear its `sources/` subfolder on every
rebuild, which there holds set-aside source records; an add-on copied there
would be read as records. The same holds for `events/`, a record folder the
add-on guard did not yet name.

Run: py -3.14 -m pytest tests/test_set_aside_folder.py -q -n 1
"""

from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import _lib  # noqa: E402

_spec = importlib.util.spec_from_file_location('fha_site_set_aside_tests', ROOT / 'tools' / 'site.py')
site = importlib.util.module_from_spec(_spec)
sys.modules['fha_site_set_aside_tests'] = site
_spec.loader.exec_module(site)


class SetAsideFolderIsProtected(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.archive = Path(self._tmp.name) / 'archive'
        for name in ('sources', 'people', 'events', 'set-aside'):
            (self.archive / name).mkdir(parents=True)
        (self.archive / 'fha.yaml').write_text('root_person: null\n', encoding='utf-8')

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_a_site_is_never_built_into_the_set_aside_folder(self):
        for out in (self.archive / 'set-aside', self.archive / 'set-aside' / 'site'):
            with self.subTest(out=out):
                reason = site._unsafe_output_reason(out, self.archive, {})
                self.assertIsNotNone(reason)
                self.assertIn('set-aside', reason)

    def test_the_default_site_folder_is_still_allowed(self):
        self.assertIsNone(site._unsafe_output_reason(
            self.archive / 'generated' / 'site', self.archive, {}))

    def test_an_add_on_folder_inside_a_record_folder_is_refused(self):
        for name in ('set-aside', 'events'):
            with self.subTest(folder=name):
                problem = _lib._bx_folder_problem(self.archive / name / 'addons', {}, self.archive)
                self.assertIn(f'{name}/', problem)
                self.assertIn('read the add-on as records', problem)


if __name__ == '__main__':
    unittest.main()
