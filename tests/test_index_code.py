"""
test_index_code.py - after `fha update-tools`, the search index is rebuilt when
the code that decides its rows changed, and kept when other code did
(tools/index_code.py, `_lib.tools_fingerprint`; TOOLING §2).

Three nets hold this: edits to a copy of the real tools (which must be seen and
which must not), a run of the real commands with every function of `_lib.py`
they call written down (each must be counted), and small made-up tools for the
rules no real code needs today.
"""

from __future__ import annotations

import ast
import json
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / 'tools'
sys.path.insert(0, str(TOOLS))

import _lib  # noqa: E402
import index  # noqa: E402
import index_code  # noqa: E402
from index_equivalence import index_table_rows  # noqa: E402

WRITE_IT = ('Run `python tools/scaffold.py write-manifest --repo .` and commit '
            'tools/index_code.json with manifest.json.')


def _tools_copy(where: Path) -> Path:
    where.mkdir(parents=True)
    answer = json.loads((TOOLS / _lib.INDEX_CODE_FILE).read_text(encoding='utf-8'))
    for name in (*answer['files'], _lib.INDEX_CODE_FILE):
        shutil.copy(TOOLS / name, where / name)
    return where


def _edit(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding='utf-8')
    assert old in text, f'{old!r} is not in {path.name} any more; pick another line to edit'
    path.write_text(text.replace(old, new, 1), encoding='utf-8', newline='\n')


def _add_line_to(path: Path, function: str) -> None:
    """Put one harmless statement into a function (`name`) or a method
    (`Class.name`), before its last statement."""
    text = path.read_text(encoding='utf-8')
    node = ast.parse(text)
    for name in function.split('.'):
        node = next(n for n in node.body if getattr(n, 'name', None) == name)
    last = node.body[-1]
    lines = text.split('\n')
    lines.insert(last.lineno - 1, ' ' * last.col_offset + 'added_by_the_test = 1')
    path.write_text('\n'.join(lines), encoding='utf-8', newline='\n')


def _running_from(tools: Path):
    """As if the tools in this folder, as they are now, were the ones that
    had just been started."""
    return mock.patch.object(_lib, '_RUNNING_FINGERPRINT', _lib.fingerprint_of_tools(tools))


class CommittedAnswerTests(unittest.TestCase):
    def test_the_committed_answer_is_right_for_the_committed_tools(self) -> None:
        committed = json.loads((TOOLS / _lib.INDEX_CODE_FILE).read_text(encoding='utf-8'))
        self.assertEqual(committed, index_code.IndexCode(TOOLS).record(),
                         f'tools/{_lib.INDEX_CODE_FILE} is out of date. {WRITE_IT}')
        self.assertEqual(_lib.tools_fingerprint(), committed['fingerprint'])

    def test_it_goes_into_an_archive_with_the_tools(self) -> None:
        manifest = json.loads((ROOT / 'manifest.json').read_text(encoding='utf-8'))
        self.assertIn('.fha/tools/index_code.json', [e['path'] for e in manifest['files']],
                      WRITE_IT)


class RealToolsEditedTests(unittest.TestCase):
    """One edit at a time to a copy of the real tools."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tools = _tools_copy(Path(tmp.name) / 'tools')
        self.lib = self.tools / '_lib.py'

    def _fingerprint(self) -> str:
        """What the edited tools answer once write-manifest has run."""
        index_code.write_index_code(self.tools)
        return _lib.fingerprint_of_tools(self.tools)

    def _assert_each_is_seen(self, functions: list[str]) -> None:
        before = _lib.tools_fingerprint()
        for name in functions:
            with self.subTest(name):
                _add_line_to(self.lib, name)
                after = self._fingerprint()
                self.assertNotEqual(after, before)
                before = after

    def test_a_function_index_py_calls_and_one_three_calls_down(self) -> None:
        # index.py calls edtf_bounds, that edtf_bounds_strict, that
        # normalize_date, and only that _loose_date_parts.
        self.assertNotIn('_loose_date_parts', (TOOLS / 'index.py').read_text(encoding='utf-8'))
        self._assert_each_is_seen(['read_record', '_loose_date_parts'])

    def test_a_method(self) -> None:
        self._assert_each_is_seen(['PageTextParser.handle_starttag'])

    def test_a_constant(self) -> None:
        _edit(self.lib, "_PLACE_STATES['newfoundland'] = 'canada'",
              "_PLACE_STATES['newfoundland'] = 'Canada'")
        self.assertNotEqual(self._fingerprint(), _lib.tools_fingerprint())

    def test_every_rule_behind_the_privacy_rows(self) -> None:
        self._assert_each_is_seen(['person_restricted_names', '_coerce_yaml'])

    def test_the_reader_of_a_privacy_marker(self) -> None:
        self._assert_each_is_seen(['read_restriction_marker', 'read_record_privacy_facts'])

    def test_functions_that_write_rows_for_other_commands(self) -> None:
        self._assert_each_is_seen(['resync_place_page_rows'])

    def test_what_the_index_never_sees_changes_nothing(self) -> None:
        # A function for the site, a new import, a comment, blank lines,
        # docstrings of counted functions, and help texts in both files.
        before = _lib.tools_fingerprint()
        _add_line_to(self.lib, 'load_site_module')
        _add_line_to(self.lib, 'requirements_hint')
        _edit(self.lib, 'import html\n', 'import html\nimport colorsys   # a comment\n\n\n')
        lib = self.lib.read_text(encoding='utf-8')
        doc = re.search(r'\ndef read_record\(.*?"""', lib, re.DOTALL).group(0)
        _edit(self.lib, doc, doc + 'Other words. ')
        _edit(self.lib, "help='", "help='Other words. ")
        _edit(self.tools / 'index.py', "help='", "help='Other words. ")
        _edit(self.tools / 'index.py', '"""', '"""Other words. ')
        self.assertEqual(self._fingerprint(), before)


class DoubtMeansRebuildTests(unittest.TestCase):
    """The stored answer is used only for the very files it was made from."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tools = _tools_copy(Path(tmp.name) / 'tools')
        self.good = self._now()

    def _now(self) -> str:
        return _lib.fingerprint_of_tools(self.tools)

    def test_a_hand_edit_or_half_an_update(self) -> None:
        # Either file from another version than the answer: even a comment.
        for name in _lib.INDEX_CODE_SOURCES:
            with self.subTest(name):
                path = self.tools / name
                was = path.read_bytes()
                path.write_bytes(was + b'# a word\n')
                other = self._now()
                self.assertNotEqual(other, self.good)
                path.write_bytes(was + b'# another word\n')
                self.assertNotEqual(self._now(), other)
                path.write_bytes(was)
                self.assertEqual(self._now(), self.good)

    def test_a_missing_or_damaged_answer(self) -> None:
        answer = self.tools / _lib.INDEX_CODE_FILE
        real = json.loads(answer.read_text(encoding='utf-8'))
        damaged = ['', '{', '[]', '{}', json.dumps({**real, 'fingerprint': None}),
                   json.dumps({**real, 'files': {}}), json.dumps({**real, 'files': [1]}),
                   json.dumps({**real, 'files': {'index.py': real['files']['index.py']}})]
        for text in damaged:
            with self.subTest(text[:40]):
                answer.write_text(text, encoding='utf-8')
                self.assertNotEqual(self._now(), self.good)
        answer.unlink()
        self.assertNotEqual(self._now(), self.good)

    def test_windows_line_ends_are_the_same_code(self) -> None:
        for path in self.tools.iterdir():
            path.write_bytes(path.read_bytes().replace(b'\n', b'\r\n'))
        self.assertEqual(self._now(), self.good)
        self.assertEqual(index_code.IndexCode(self.tools).fingerprint, self.good)
        (self.tools / _lib.INDEX_CODE_FILE).unlink()
        crlf = self._now()
        for name in _lib.INDEX_CODE_SOURCES:
            shutil.copy(TOOLS / name, self.tools / name)
        self.assertEqual(self._now(), crlf)


class SmallToolsTests(unittest.TestCase):
    """The rules, each on tools of a few lines."""

    LIB = ('import os\n'
           'TABLE = {}\n'
           'def used():\n    return TABLE\n'
           'def fills():\n    TABLE["a"] = 1\n'
           'def fills_and_answers():\n    return TABLE.setdefault("a", 1)\n'
           'def saves():\n    return "INSERT OR REPLACE INTO notes VALUES (1)"\n'
           'def asks(row):\n    return getattr(row, "wanted")\n'
           'def wanted():\n    pass\n'
           'def other():\n    os.replace("a", "b")\n')

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tools = Path(tmp.name)

    def _code(self, index_text: str = 'used()\n', lib: str = LIB) -> index_code.IndexCode:
        (self.tools / 'index.py').write_text(index_text, encoding='utf-8')
        (self.tools / '_lib.py').write_text(lib, encoding='utf-8')
        return index_code.IndexCode(self.tools)

    def test_what_changes_a_counted_variable_or_a_row_counts(self) -> None:
        self.assertEqual(self._code().names,
                         {'TABLE', 'used', 'fills', 'fills_and_answers', 'saves'})

    def test_a_name_given_as_text_counts(self) -> None:
        self.assertIn('wanted', self._code('used(); asks(1)\n').names)

    def test_a_computed_name_counts_everything(self) -> None:
        for line in ('globals()[word]\n', 'getattr(row, word)\n', 'sys.modules[word]\n'):
            with self.subTest(line):
                self.assertIn('other', self._code(line).names)

    def test_a_statement_that_runs_on_import_counts(self) -> None:
        code = self._code(lib=self.LIB + 'if wanted():\n    NEW = 1\n')
        self.assertIn('wanted', code.names)

    def test_a_file_the_counted_code_names_counts_whole(self) -> None:
        data = self.tools / 'towns.json'
        data.write_text('{"a": 1}', encoding='utf-8')
        self.assertNotIn('towns.json', self._code().files)
        lib = self.LIB + 'def towns():\n    return "towns.json"\n'
        self.assertNotIn('towns.json', self._code(lib=lib).files)
        first = self._code('towns()\n', lib)
        self.assertIn('towns.json', first.files)
        data.write_text('{"a": 2}', encoding='utf-8')
        self.assertNotEqual(self._code('towns()\n', lib).fingerprint, first.fingerprint)
        # ... and the running tools notice a hand edit of it.
        index_code.write_index_code(self.tools)
        kept = _lib.fingerprint_of_tools(self.tools)
        data.write_text('{"a": 3}', encoding='utf-8')
        self.assertNotEqual(_lib.fingerprint_of_tools(self.tools), kept)

    def test_what_a_tool_the_index_uses_names_counts(self) -> None:
        self.assertNotIn('other', self._code().names)
        (self.tools / 'words.py').write_text('from _lib import other\n\ndef keep():\n    other()\n',
                                             encoding='utf-8')
        self.assertNotIn('other', self._code().names)      # nothing names words.py
        code = self._code('from words import keep\nused()\nkeep()\n')
        self.assertIn('other', code.names)
        self.assertEqual(code.files, ['_lib.py', 'index.py', 'words.py'])


# Runs in a Python of its own, so nothing another test left in memory hides a
# call. Prints the first line of every function of `_lib.py` that ran and every
# file of the repo that was opened.
_WATCHED_RUN = r'''
import json, os, sys
from pathlib import Path
root, tools = Path(sys.argv[1]), Path(sys.argv[2])
sys.path.insert(0, str(tools))
import _lib, index
lines, opened, mon = set(), set(), sys.monitoring
def started(code, _offset):
    if os.path.basename(code.co_filename) == '_lib.py' and code.co_name != '<module>':
        lines.add(code.co_firstlineno)
    return mon.DISABLE
sys.addaudithook(lambda event, args: opened.add(str(args[0])) if event == 'open' else None)
mon.use_tool_id(mon.PROFILER_ID, 'test')
mon.register_callback(mon.PROFILER_ID, mon.events.PY_START, started)
mon.set_events(mon.PROFILER_ID, mon.events.PY_START)

def edit(rel, old, new):
    path = root / rel
    text = path.read_text(encoding='utf-8')
    assert old in text, (rel, old)
    path.write_text(text.replace(old, new, 1), encoding='utf-8')

def first(folder, but='_TEMPLATE'):
    return next(p for p in sorted((root / folder).rglob('*.md')) if but not in p.name)

codes = [index._standalone_main(['--root', str(root)])]
person, source, event = first('people'), first('sources'), first('events')
for path in (person, source, event, root / 'notes' / 'questions.md'):
    if path.exists():
        path.write_text(path.read_text(encoding='utf-8') + '\nOne more line.\n', encoding='utf-8')
edit('fha.yaml', 'photos:', 'photos: ')
(root / 'places' / 'places.yaml').open('a', encoding='utf-8').write('\n# one more line\n')
(root / 'people' / 'broken_p-0000000001.md').write_text('---\nid: [\n---\n', encoding='utf-8')
codes.append(index._standalone_main(['--root', str(root), '--changed']))
sid = _lib.read_record(source)['meta']['id']
codes.append(index._standalone_main(['--root', str(root), '--source', sid]))
codes.append(index._standalone_main(['--root', str(root), sid]))
mon.set_events(mon.PROFILER_ID, 0)
print()
print(json.dumps({'codes': codes, 'lines': sorted(lines), 'opened': sorted(opened)}))
'''


class WhatReallyRunsTests(unittest.TestCase):
    """The net under the search by name: whatever `fha index` calls in
    `_lib.py`, on a full run and on updates, is counted."""

    def test_every_function_that_runs_is_counted(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            archive = Path(td) / 'archive'
            shutil.copytree(ROOT / 'example-archive', archive,
                            ignore=shutil.ignore_patterns('.cache'))
            run = subprocess.run(
                [sys.executable, '-X', 'utf8', '-c', _WATCHED_RUN, str(archive), str(TOOLS)],
                capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(run.returncode, 0, run.stderr[-2000:])
        seen = json.loads(run.stdout.strip().splitlines()[-1])
        self.assertNotIn(_lib.EXIT_FAILURE, seen['codes'], run.stderr[-2000:])

        code = index_code.IndexCode(TOOLS)
        body = ast.parse((TOOLS / '_lib.py').read_bytes()).body
        called = [self._statement_at(body, line) for line in seen['lines']]
        self.assertGreater(len(called), 100)
        missed = sorted({stmt.name for stmt in called
                         if isinstance(stmt, (ast.FunctionDef, ast.ClassDef))
                         and stmt.name not in code.names})
        self.assertEqual(missed, [], 'the index runs these functions of _lib.py and '
                                     'tools/index_code.py does not count them')

        read = {Path(p).resolve() for p in seen['opened'] if Path(p).is_absolute()}
        data = sorted(p.relative_to(ROOT).as_posix() for p in read
                      if p.is_relative_to(ROOT) and p.suffix not in ('.py', '.pyc')
                      and p.is_file())
        counted = {f'tools/{name}' for name in (*code.files, _lib.INDEX_CODE_FILE)}
        self.assertEqual([p for p in data if p not in counted], [],
                         'the index reads these files and the fingerprint leaves them out')

    @staticmethod
    def _statement_at(body: list[ast.stmt], line: int) -> ast.stmt:
        for stmt in body:
            start = min([stmt.lineno, *(d.lineno for d in getattr(stmt, 'decorator_list', []))])
            if start <= line <= stmt.end_lineno:
                return stmt
        raise AssertionError(f'no statement of _lib.py at line {line}')


class IndexKeptOrRebuiltTests(unittest.TestCase):
    """What the owner sees: an index made before an update of the tools."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / 'archive'
        shutil.copytree(ROOT / 'example-archive', self.root,
                        ignore=shutil.ignore_patterns('.cache'))
        self.config = _lib.load_fha_yaml(self.root)
        self.tools = _tools_copy(Path(tmp.name) / 'tools')
        self._start_the_tools()
        index.build_index(self.root, self.config)

    def _start_the_tools(self) -> None:
        running = _running_from(self.tools)
        running.start()
        self.addCleanup(running.stop)

    def _update(self) -> dict:
        return index.update_index(self.root, self.config, changed=True).data

    def _privacy_answers(self) -> int:
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        try:
            facts = _lib.IndexedPrivacyFacts(conn, self.root)
            return sum(facts.get(p) is not None
                       for p, in conn.execute('SELECT path FROM record_privacy').fetchall())
        finally:
            conn.close()

    def test_an_index_from_before_is_rebuilt_once_and_then_kept(self) -> None:
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        with conn:   # the hash of the two whole files, as the older tools stamped it
            conn.execute("UPDATE meta SET value='0123456789abcdef' WHERE key='tools_fingerprint'")
        conn.close()
        self.assertIn('tools have changed', self._update()['fallback'])
        self.assertIsNone(self._update()['fallback'])

    def test_new_tools_for_the_site_keep_the_index(self) -> None:
        _add_line_to(self.tools / '_lib.py', 'load_site_module')
        index_code.write_index_code(self.tools)
        self._start_the_tools()
        self.assertGreater(self._privacy_answers(), 0)
        self.assertIsNone(self._update()['fallback'])
        kept = index_table_rows(self.root / '.cache' / 'index.sqlite')
        index.build_index(self.root, self.config)
        self.assertEqual(index_table_rows(self.root / '.cache' / 'index.sqlite'), kept)

    def test_a_new_privacy_rule_trusts_no_row_and_rebuilds(self) -> None:
        _add_line_to(self.tools / '_lib.py', 'person_restricted_names')
        index_code.write_index_code(self.tools)
        self._start_the_tools()
        self.assertEqual(self._privacy_answers(), 0)
        self.assertIn('tools have changed', self._update()['fallback'])


# A program that goes on after its files were replaced: it loads the tools, an
# update puts new ones in their place, and then it writes the index.
_UPDATED_UNDER_IT = r'''
import os, sys
from pathlib import Path
root, tools, new = map(Path, sys.argv[1:4])
sys.path.insert(0, str(tools))
import _lib, index
for path in new.iterdir():
    os.replace(path, tools / path.name)
index.build_index(root, _lib.load_fha_yaml(root))
'''


class UpdatedWhileRunningTests(unittest.TestCase):
    def test_rows_of_an_older_program_never_pass_for_new_ones(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root, tools, new = (Path(td) / name for name in ('archive', 'tools', 'new'))
            shutil.copytree(ROOT / 'example-archive', root,
                            ignore=shutil.ignore_patterns('.cache'))
            _tools_copy(tools)
            _tools_copy(new)
            _add_line_to(new / '_lib.py', 'read_record')
            index_code.write_index_code(new)

            def run(*args) -> str:
                done = subprocess.run([sys.executable, '-X', 'utf8', *map(str, args)],
                                      capture_output=True, text=True, encoding='utf-8')
                self.assertIn(done.returncode, (0, 1), done.stderr[-2000:])
                return done.stdout
            run('-c', _UPDATED_UNDER_IT, root, tools, new)
            update = (tools / 'index.py', '--root', root, '--changed')
            self.assertIn('tools have changed', run(*update))
            self.assertNotIn('tools have changed', run(*update))


if __name__ == '__main__':
    unittest.main()
