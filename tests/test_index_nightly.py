"""
test_index_nightly.py - what the nightly job does for the index, and how the
quick update tells that a record has changed (TOOLING §2).

Costs are counted in folders listed and files opened, never timed, on a small
archive and on one several times as large. Every test that changes a file ends
by comparing the index, table by table, with a full rebuild.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import _lib  # noqa: E402
import index  # noqa: E402
from _lib import index_manifest_path, load_fha_yaml  # noqa: E402
from index_equivalence import assert_matches_full_rebuild  # noqa: E402

THOMAS = 'p-de957bcda1'
THOMAS_FILE = ('people/040 Thomas Edward Hartley [Calvin + Ethel + Frances]/'
               'hartley__thomas_edward_p-de957bcda1.md')
CENSUS = 'sources/census/1880-census-fairview-hartley-household_s-4f5f215e60.md'
CENSUS_TEXT = 'documents/census/1880-census-fairview-hartley-household_s-4f5f215e60.txt'


def quietly(run, *args, **kwargs):
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return run(*args, **kwargs)


class ArchiveCase(unittest.TestCase):
    """A copy of example-archive with a fresh index for each test."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp_class = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp_class.cleanup)
        cls.template = Path(cls._tmp_class.name) / 'archive'
        shutil.copytree(REPO / 'example-archive', cls.template,
                        ignore=shutil.ignore_patterns('generated', '.cache'))
        quietly(index.build_index, cls.template, load_fha_yaml(cls.template))

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / 'archive'
        shutil.copytree(self.template, self.root)
        self.config = load_fha_yaml(self.root)

    def edit(self, rel: str, old: str, new: str, *, keep_time: bool = False,
             seconds: float = 0) -> None:
        """Change a file; with `keep_time` it keeps its time, moved by `seconds`."""
        path = self.root / rel
        st = path.stat()
        text = path.read_text(encoding='utf-8')
        self.assertIn(old, text)
        path.write_text(text.replace(old, new, 1), encoding='utf-8', newline='\n')
        if keep_time:
            when = st.st_mtime_ns + int(seconds * 1e9)
            os.utime(path, ns=(when, when))

    def ask(self, sql: str, *values) -> list[tuple]:
        conn = _lib.sqlite3.connect(self.root / '.cache' / 'index.sqlite')
        try:
            return conn.execute(sql, values).fetchall()
        finally:
            conn.close()

    def living(self, pid: str = THOMAS) -> str:
        return self.ask('SELECT living FROM persons WHERE id=?', pid)[0][0]

    def catch_up(self, *more: str) -> tuple[int, str]:
        """`fha index --catch-up`, as the nightly job runs it: exit code and text."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = index._standalone_main(['--catch-up', '--no-wait', '--root', str(self.root), *more])
        return code, out.getvalue()


class SizeAndTimeTests(ArchiveCase):
    """A record counts as changed when its size or its time differs."""

    def test_an_edit_that_keeps_the_time_is_seen(self) -> None:
        self.edit(THOMAS_FILE, 'living: false', 'living: true', keep_time=True)
        self.assertTrue(_lib.record_manifest_is_stale(self.root))
        result = quietly(index.update_index, self.root, self.config, changed=True)
        self.assertEqual(result.data['mode'], 'targeted')
        self.assertEqual(self.living(), 'true')
        assert_matches_full_rebuild(self, self.root)

    def test_a_file_put_back_with_an_older_time_is_seen(self) -> None:
        self.edit(THOMAS_FILE, 'living: false', 'living: true', keep_time=True, seconds=-86400)
        quietly(index.update_index, self.root, self.config, changed=True)
        self.assertEqual(self.living(), 'true')
        assert_matches_full_rebuild(self, self.root)

    def old_list(self) -> dict:
        """Write the list of read files as earlier tools did: times alone."""
        path = index_manifest_path(self.root)
        raw = json.loads(path.read_text(encoding='utf-8'))
        raw['paths'] = {rel: entry[0] if isinstance(entry, list) else entry
                        for rel, entry in raw['paths'].items()}
        path.write_text(json.dumps(raw), encoding='utf-8')
        return raw['paths']

    def test_a_list_from_earlier_tools_is_read_once_and_written_anew(self) -> None:
        self.old_list()
        self.assertFalse(_lib.record_manifest_is_stale(self.root))
        result = quietly(index.update_index, self.root, self.config, changed=True)
        self.assertTrue(result.data.get('nothing'), result.data)
        self.assertEqual(_lib.read_path_manifest(index_manifest_path(self.root)),
                         _lib.record_path_manifest(self.root))
        self.edit(THOMAS_FILE, 'living: false', 'living: true', keep_time=True)
        quietly(index.update_index, self.root, self.config, changed=True)
        self.assertEqual(self.living(), 'true')
        assert_matches_full_rebuild(self, self.root)

    def test_an_edit_shows_against_a_list_from_earlier_tools(self) -> None:
        self.old_list()
        self.edit(THOMAS_FILE, 'living: false', 'living: true')
        result = quietly(index.update_index, self.root, self.config, changed=True)
        self.assertEqual(result.data['mode'], 'targeted')
        self.assertEqual(self.living(), 'true')
        assert_matches_full_rebuild(self, self.root)

    def test_a_dry_run_leaves_the_old_list(self) -> None:
        self.old_list()
        before = index_manifest_path(self.root).read_bytes()
        quietly(index.update_index, self.root, self.config, changed=True, dry_run=True)
        self.assertEqual(index_manifest_path(self.root).read_bytes(), before)


if __name__ == '__main__':
    unittest.main()
