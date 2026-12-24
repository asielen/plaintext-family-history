"""
A mistyped path in one source's `files:` never stops a command.

A Windows path typed in double quotes (`"documents\\0412-census.json"`) holds
an invisible character: YAML reads `\\0` as one. No computer can look for such
a file, and Python says so with another error than for a file that is missing.
Lint names the record; every other command carries on.
"""

from __future__ import annotations

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import compare  # noqa: E402
import find  # noqa: E402
import index  # noqa: E402
import lint  # noqa: E402
import report  # noqa: E402
from made_up_archive import make_archive, person_id, source_id, source_path  # noqa: E402


class MistypedPathTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = make_archive(Path(tmp.name) / 'a', 1, 3)
        self.run_tool(index)
        # One mistyped data file and one mistyped page, in two sources.
        for n, typed, role in ((0, r'documents\0412-census.json', 'site-data'),
                               (1, r'documents/census\0412.html', 'webpage')):
            path = source_path(self.root, n)
            path.write_text(path.read_text(encoding='utf-8').replace(
                'files:\n', f'files:\n  - file: "{typed}"\n    role: {role}\n'), encoding='utf-8')

    def run_tool(self, tool, *args: str) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try:
                code = tool._standalone_main([*args, '--root', str(self.root)])
            except SystemExit as stop:
                code = stop.code
        self.assertNotIn('null byte', out.getvalue())
        self.assertNotIn('null character', out.getvalue())
        return code, out.getvalue()

    def test_lint_names_the_record(self) -> None:
        code, out = self.run_tool(lint)
        self.assertEqual(code, 2, out)
        for n in (0, 1):
            self.assertTrue([line for line in out.splitlines()
                             if 'E011' in line and '0412' in line], out)
            self.assertIn(source_path(self.root, n).name, out)

    def test_the_quick_updates_finish(self) -> None:
        for args in (['--changed'], [source_id(1)], ['--source', source_id(1)]):
            with self.subTest(args=args):
                code, out = self.run_tool(index, *args)
                self.assertIn(code, (0, 1), out)

    def test_report_compare_and_find_finish(self) -> None:
        self.run_tool(index)
        for tool, args in ((report, []), (compare, [person_id(0, 0)]),
                           (find, ['--text', 'Quenby0'])):
            with self.subTest(tool=tool.__name__):
                code, out = self.run_tool(tool, *args)
                self.assertIn(code, (0, 1, 2), out)
                self.assertIn('Quenby0', out)


if __name__ == '__main__':
    unittest.main()
