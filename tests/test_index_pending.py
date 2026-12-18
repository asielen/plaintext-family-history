"""
What a quick index update leaves for a full rebuild (#699).

On a large archive a full `fha index` takes minutes, so nothing runs one on
its own any more unless the index cannot be trusted at all. A targeted update
does what it can and notes the rest, by path, in
`.cache/pending-rebuild-index.txt`; `fha lint` (W205) says how much waits,
every command reading the index says in one line that answers may be out of
date, and any full rebuild clears the list. These tests cover the list, the
lint levels, the reader's note, a damaged list (it fails closed), and the
cases that are noted rather than rebuilt: a folder that will not open and
the old capture log. Two files with one id and the place and settings files
are covered in test_index_targeted.py.
"""

from __future__ import annotations

import contextlib
import io
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import _lib  # noqa: E402
import index  # noqa: E402
import lint  # noqa: E402
from _lib import (  # noqa: E402
    IndexedPrivacyFacts, load_fha_yaml, pending_rebuild_add, pending_rebuild_path,
    pending_rebuild_read,
)
from index_equivalence import assert_matches_full_rebuild, index_table_rows  # noqa: E402

CODY = 'p-2bwevp9s1c'
CODY_FILE = 'people/stubs/avery__cody_p-2bwevp9s1c.md'
MARGARET_FILE = 'people/stubs/cole__margaret_a_p-cd795c61e0.md'


def _edit(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding='utf-8')
    assert old in text, f'{old!r} not in {path}'
    path.write_bytes(text.replace(old, new).encode('utf-8'))


class PendingIndexLintTests(unittest.TestCase):
    """W205 reads only the log, at W204's levels, and fails closed."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def _lint(self, entries):
        _lib.pending_rebuild_clear(self.root, 'index')
        if entries:
            pending_rebuild_add(self.root, 'index', entries)
        return lint.pending_index_rebuilds(self.root)

    def test_levels(self) -> None:
        def dup(n):
            return [(f'people/x{i}.md', 'duplicate') for i in range(n)]
        self.assertEqual(self._lint([]), ([], []))
        findings, notes = self._lint(dup(1))
        self.assertEqual(findings, [])
        self.assertEqual(notes, ['1 record or file waits for a full index rebuild after '
                                 'quick updates; run `fha index` when convenient.'
                                 + lint._CATCH_UP_HINT])
        # An owner whose nightly task predates --catch-up learns of it.
        self.assertIn('`fha index --catch-up`', notes[0])
        for n in (25, 200):
            self.assertIn('`fha index --catch-up`', self._lint(dup(n))[0][0].message)
        findings, notes = self._lint(dup(24))
        self.assertEqual(findings, [])
        findings, notes = self._lint(dup(25))
        self.assertEqual([f.code for f in findings], ['W205'])
        self.assertIn('Run `fha index` soon', findings[0].message)
        findings, notes = self._lint(dup(200))
        self.assertIn('run `fha index` now', findings[0].message)
        findings, notes = self._lint([('*', 'unknown')])
        self.assertIn('run `fha index` now', findings[0].message)

    def test_a_damaged_list_is_a_warning_never_silence(self) -> None:
        log = pending_rebuild_path(self.root, 'index')
        log.parent.mkdir(parents=True, exist_ok=True)
        for label, data in (('no header', b'people/a.md\tduplicate\n'),
                            ('cut off', b'# fha pending rebuild: index\npeople/a.md\tdup'),
                            ('not UTF-8', '# fha pending rebuild: index\nCaf\xe9\n'.encode('cp1252'))):
            with self.subTest(label):
                log.write_bytes(data)
                findings, notes = lint.pending_index_rebuilds(self.root)
                self.assertEqual([f.code for f in findings], ['W205'])
                self.assertIn('damaged', findings[0].message)
                count, damaged = _lib.index_pending_count(self.root)
                self.assertTrue(damaged)
                self.assertIn('damaged', _lib.index_pending_note(self.root))

    def test_a_log_locked_for_a_moment_is_not_read_as_damaged(self) -> None:
        # On Windows a read that lands while another command swaps the log
        # in is refused for a moment. Read as damaged, a second note would
        # write "every page" back into the log for good.
        pending_rebuild_add(self.root, 'index', [('people/a.md', 'duplicate')])
        log = pending_rebuild_path(self.root, 'index')
        real = Path.read_text
        refusals = [PermissionError(13, 'swapping'), PermissionError(13, 'swapping')]

        def read_text(path, *a, **k):
            if path == log and refusals:
                raise refusals.pop(0)
            return real(path, *a, **k)

        with mock.patch.object(Path, 'read_text', read_text), \
                mock.patch.object(_lib, '_replace_retries_permission_errors', return_value=True):
            pending_rebuild_add(self.root, 'index', [('people/b.md', 'duplicate')])
        self.assertEqual(pending_rebuild_read(log)[1],
                         [('people/a.md', 'duplicate'), ('people/b.md', 'duplicate')])

    def test_w205_is_in_the_lint_catalogue_and_kept_by_changed(self) -> None:
        self.assertIn('W205', lint._ALWAYS_KEPT_WITH_CHANGED)
        table = (REPO / 'TOOLING.md').read_text(encoding='utf-8')
        self.assertIn('| W205 | W |', table)


class _ArchiveCase(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp_class = tempfile.TemporaryDirectory()
        cls.template = Path(cls._tmp_class.name) / 'archive'
        shutil.copytree(REPO / 'example-archive', cls.template,
                        ignore=shutil.ignore_patterns('generated', '.cache'))
        with contextlib.redirect_stdout(io.StringIO()):
            index.build_index(cls.template, load_fha_yaml(cls.template))

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp_class.cleanup()

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / 'archive'
        shutil.copytree(self.template, self.root)
        self.config = load_fha_yaml(self.root)
        self.db = self.root / '.cache' / 'index.sqlite'
        _lib._INDEX_PENDING_NOTED = False
        self.addCleanup(setattr, _lib, '_INDEX_PENDING_NOTED', False)

    def entries(self) -> list[tuple[str, str]]:
        return pending_rebuild_read(pending_rebuild_path(self.root, 'index'))[1]


class ReadersSayWhatWaits(_ArchiveCase):
    """A command reading the index still answers while entries wait, with
    one line saying the answer may be out of date."""

    def test_open_index_db_notes_what_waits_once(self) -> None:
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            conn = _lib.open_index_db(self.root, ('persons',))
        conn.close()
        self.assertNotIn('NOTE', err.getvalue())
        pending_rebuild_add(self.root, 'index', [(CODY_FILE, 'duplicate')])
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            for _ in range(2):
                conn = _lib.open_index_db(self.root, ('persons',))
                self.assertIsNotNone(conn)
                conn.close()
        self.assertEqual(err.getvalue().count('NOTE: 1 record or file still waits for a '
                                              'full index rebuild'), 1)

    def test_find_still_answers(self) -> None:
        import fha
        pending_rebuild_add(self.root, 'index', [(CODY_FILE, 'duplicate')])
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = fha.main(['find', CODY, '--root', str(self.root)])
        self.assertEqual(rc, 0, err.getvalue())
        self.assertIn('Cody', out.getvalue())
        self.assertIn('wait', err.getvalue())


class NotedNotRebuilt(_ArchiveCase):
    """The cases a targeted update notes rather than rebuilds for."""

    def test_a_folder_that_will_not_open_keeps_its_records(self) -> None:
        stubs = self.root / 'people' / 'stubs'
        _edit(self.root / MARGARET_FILE, 'sex: F', 'sex: F\n# edited')
        before = index_table_rows(self.db)
        real_scandir = os.scandir

        def scandir(path='.'):
            if os.path.normcase(os.fspath(path)) == os.path.normcase(str(stubs)):
                raise PermissionError(13, 'Access is denied', os.fspath(path))
            return real_scandir(path)

        with mock.patch('os.scandir', scandir), \
                contextlib.redirect_stdout(io.StringIO()):
            result = index.update_index(self.root, self.config, changed=True)
        self.assertIsNone(result.data['fallback'])
        self.assertEqual(result.data['deferred'], {'people/stubs/': index.PENDING_UNREADABLE})
        self.assertTrue(any('could not be opened' in m.text for m in result.messages))
        # Cody (in the folder) keeps his rows rather than read as deleted.
        after = index_table_rows(self.db)
        self.assertEqual([r for r in after['persons'] if r[0] == CODY],
                         [r for r in before['persons'] if r[0] == CODY])
        self.assertEqual(self.entries(), [('people/stubs/', 'unreadable')])
        # Open again: the edit inside it is read, and a rebuild clears the list.
        result = index.update_index(self.root, self.config, changed=True)
        self.assertIn(MARGARET_FILE, result.data['reread'])
        assert_matches_full_rebuild(self, self.root, self.config)
        self.assertEqual(self.entries(), [])

    def test_the_old_capture_log_is_noted(self) -> None:
        log = _lib.capture_log_path(self.root)
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_bytes(b'{"date": "2026-01-02", "repository": "FamilySearch", '
                        b'"terms": "Hartley 1880", "result": "nothing"}\n')
        result = index.update_index(self.root, self.config, changed=True)
        self.assertIsNone(result.data['fallback'])
        self.assertEqual(result.data['deferred'],
                         {'notes/capture-log.jsonl': index.PENDING_CAPTURE})
        self.assertEqual(self.entries(), [('notes/capture-log.jsonl', 'capture')])
        with contextlib.redirect_stdout(io.StringIO()):
            index.build_index(self.root, self.config)
        self.assertEqual(self.entries(), [])

    def test_privacy_facts_stay_right_while_a_copy_waits(self) -> None:
        # A copy of Cody marked living waits for a full rebuild. The index
        # holds no privacy row for the copy, so a reader asking about it
        # reads the file itself (and withholds him); the original's row is
        # still answered from the index because its file did not change.
        copy = 'people/stubs/avery__cody2_p-2bwevp9s1c.md'
        text = (self.root / CODY_FILE).read_text(encoding='utf-8')
        (self.root / copy).write_bytes(text.replace('living: false', 'living: true')
                                       .encode('utf-8'))
        result = index.update_index(self.root, self.config, changed=True)
        self.assertEqual(result.data['deferred'], {copy: index.PENDING_DUPLICATE})
        conn = sqlite3.connect(str(self.db))
        try:
            facts = IndexedPrivacyFacts(conn, self.root)
            self.assertIsNone(facts.get(copy))
            self.assertIsNotNone(facts.get(CODY_FILE))
            # The kept row is made private too while the living copy waits
            # (only ever tightened): the site and exports withhold him.
            living = conn.execute('SELECT living FROM persons WHERE id=?', (CODY,)).fetchone()
            self.assertEqual(living[0], 'true')
        finally:
            conn.close()
        # The copy says nothing more private: the row is left alone.
        (self.root / copy).write_bytes(text.encode('utf-8'))
        with contextlib.redirect_stdout(io.StringIO()):
            index.build_index(self.root, self.config)
        index.update_index(self.root, self.config, changed=True)
        conn = sqlite3.connect(str(self.db))
        try:
            living = conn.execute('SELECT living FROM persons WHERE id=?', (CODY,)).fetchone()
        finally:
            conn.close()
        self.assertEqual(living[0], 'false')


if __name__ == '__main__':
    unittest.main()
