"""
A full `fha index` makes a new index file beside the old one (TOOLING §2).

Emptying the old tables read every page of the old index first, hours of
waiting on a hard disk once the index is several GB. These tests count the
bytes read, and check that what a rebuild promised before still holds: other
commands read the old rows until the end, a stopped run costs nothing, nobody's
update is lost, and an index another program has open is still rebuilt.
"""

from __future__ import annotations

import contextlib
import errno
import io
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from collections import namedtuple
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import _lib  # noqa: E402
import index  # noqa: E402
from index_equivalence import (  # noqa: E402
    assert_matches_full_rebuild, index_differences, index_is_fresh, index_table_rows,
)

THOMAS_FILE = ('people/040 Thomas Edward Hartley [Calvin + Ethel + Frances]/'
               'hartley__thomas_edward_p-de957bcda1.md')
_OWN_IO = Path('/proc/self/io')
_Usage = namedtuple('_Usage', 'total used free')


def _bytes_read() -> int:
    """Bytes this process has read from files, as Linux counts them."""
    return int(_OWN_IO.read_text().split()[1])


class NewIndexFileTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / 'archive'
        shutil.copytree(REPO / 'example-archive', self.root,
                        ignore=shutil.ignore_patterns('.cache', 'photos', '*.jpg', '*.png'))
        self.cache = self.root / '.cache'
        self.db = self.cache / 'index.sqlite'
        self.err = io.StringIO()
        quiet = contextlib.redirect_stderr(self.err)
        quiet.__enter__()
        self.addCleanup(quiet.__exit__, None, None, None)
        self.rebuild()
        self.rows = index_table_rows(self.db)

    def rebuild(self):
        return index.build_index(self.root, {})

    def number(self) -> int:
        return self.db.stat().st_ino

    def assert_whole(self, rows=None):
        """The index holds `rows` (the archive's own unless given) and nothing
        is left lying beside it."""
        self.assertEqual(index_differences(index_table_rows(self.db), rows or self.rows), [])
        self.assertEqual([p.name for pattern in ('index.sqlite*', 'index-new*')
                          for p in self.cache.glob(pattern)], ['index.sqlite'])
        conn = sqlite3.connect(self.db)
        try:
            self.assertEqual(conn.execute('PRAGMA journal_mode').fetchone(), ('wal',))
            self.assertEqual(conn.execute('PRAGMA integrity_check').fetchone(), ('ok',))
        finally:
            conn.close()

    def edit_thomas(self) -> str:
        path = self.root / THOMAS_FILE
        path.write_text(path.read_text(encoding='utf-8')
                        + '\nHe kept bees behind the Fairview house.\n', encoding='utf-8')
        return THOMAS_FILE

    def finds_bees(self) -> int:
        conn = sqlite3.connect(self.db)
        try:
            return conn.execute("SELECT count(*) FROM notes_fts WHERE notes_fts MATCH "
                                "'\"kept bees behind\"'").fetchone()[0]
        finally:
            conn.close()

    # What it saves

    @unittest.skipUnless(_OWN_IO.exists(), 'only Linux counts what a program reads')
    def test_a_rebuild_does_not_read_the_old_index(self):
        start = _bytes_read()
        self.rebuild()
        small = _bytes_read() - start
        conn = sqlite3.connect(self.db)
        with conn:
            conn.executemany('INSERT INTO citations VALUES (?,?,?,?)',
                             (('x' * 900, 's', f'notes/{i}.md', i) for i in range(30_000)))
        conn.close()
        size = self.db.stat().st_size
        self.assertGreater(size, 25_000_000)
        start = _bytes_read()
        self.rebuild()
        self.assertLess(_bytes_read() - start - small, size / 20)
        self.assert_whole()

    # Other programs that have the index open

    def test_a_reader_sees_the_old_rows_until_the_new_ones_are_there(self):
        people = len(self.rows['persons'])
        seen = []
        real = index._derive_relationships

        def look(*args, **kwargs):
            conn = sqlite3.connect(self.db)
            seen.append(conn.execute('SELECT count(*) FROM persons').fetchone()[0])
            conn.close()
            return real(*args, **kwargs)
        with mock.patch.object(index, '_derive_relationships', look):
            self.rebuild()
        self.assertEqual(seen, [people])
        self.assert_whole()

    def test_an_index_closed_in_time_is_replaced(self):
        reader = sqlite3.connect(self.db, check_same_thread=False)
        reader.execute('SELECT count(*) FROM persons').fetchone()
        number = self.number()
        timer = threading.Timer(0, reader.close)
        real = index._put_in_place

        def put(*args):
            timer.interval = 0.5
            timer.start()
            return real(*args)
        with mock.patch.object(index, '_put_in_place', put):
            self.rebuild()
        self.assertNotEqual(self.number(), number)
        self.assert_whole()

    def _held_open(self, wait: float = 1.3) -> sqlite3.Connection:
        """Rebuild while another program is reading the index and does not
        stop; the program's connection."""
        reader = sqlite3.connect(self.db)
        self.addCleanup(reader.close)
        reader.execute('BEGIN')
        before = reader.execute('SELECT count(*) FROM citations').fetchone()
        with mock.patch.object(index, '_SWAP_WAIT_SECONDS', wait):
            self.rebuild()
        self.assertEqual(reader.execute('SELECT count(*) FROM citations').fetchone(), before)
        return reader

    def test_an_index_that_stays_open_gets_the_new_rows_without_a_second_build(self):
        number = self.number()
        self.edit_thomas()
        with mock.patch.object(index, '_derive_relationships',
                               side_effect=index._derive_relationships) as built:
            reader = self._held_open()
        self.assertEqual(built.call_count, 1)
        self.assertEqual(self.number(), number)
        self.assertEqual(self.finds_bees(), 1)
        said = self.err.getvalue()
        self.assertIn('Another program has the index open', said)
        self.assertIn('the new rows are being copied into the old file', said)
        self.assertNotIn('This takes longer', said)
        reader.close()
        self.assertTrue(index_is_fresh(self.root))
        rows = index_table_rows(self.db)
        self.assert_whole(rows)
        assert_matches_full_rebuild(self, self.root, {})

    def test_an_open_index_with_small_pages_is_filled_again_and_says_so(self):
        # SQLite cannot copy large pages into a file with small ones.
        self._with_small_pages('index.sqlite')
        self.edit_thomas()
        self._held_open(0.3).close()
        self.assertEqual(self.finds_bees(), 1)
        self.assertEqual(self.page_bytes(), 4096)
        self.assertIn('The index is still in use, so it is being rebuilt in the old file. '
                      'This takes longer.', self.err.getvalue())
        assert_matches_full_rebuild(self, self.root, {})

    def test_an_update_made_before_the_copy_is_not_lost(self):
        real = index._copy_into_old

        def copy(*args):
            self.write_directly()
            return real(*args)
        with mock.patch.object(index, '_copy_into_old', copy):
            self._held_open(0.3).close()
        self.assert_direct_write_kept()

    def test_a_copy_that_is_cut_short_leaves_the_old_rows(self):
        self.edit_thomas()
        with mock.patch.object(index, '_copy_into_old', self._stopped_copy()), \
                self.assertRaises(KeyboardInterrupt):
            self._held_open(0.3)
        self.assertEqual(index_table_rows(self.db), self.rows)

    def _stopped_copy(self):
        """`_copy_into_old`, stopped with Ctrl+C after a step."""
        real = index._copy_into_old

        def copy(*args):
            with mock.patch.object(index, '_data_version', side_effect=KeyboardInterrupt):
                return real(*args)
        return copy

    def test_nobody_updates_the_index_while_a_rebuild_waits_for_a_reader(self):
        reader = sqlite3.connect(self.db)
        self.addCleanup(reader.close)
        reader.execute('SELECT count(*) FROM persons').fetchone()
        real_put, tried = index._put_in_place, []

        def nap(_seconds):
            other = sqlite3.connect(self.db, timeout=0)
            try:
                other.execute('BEGIN IMMEDIATE')
                tried.append('let in')
            except sqlite3.OperationalError:
                tried.append('refused')
            other.close()
            reader.close()

        def put(*args):
            with mock.patch.object(index.time, 'sleep', nap):
                return real_put(*args)
        with mock.patch.object(index, '_put_in_place', put):
            self.rebuild()
        self.assertEqual(tried, ['refused'])
        self.assert_whole()

    def test_a_scanner_has_two_minutes_to_finish(self):
        # 1.6 GB from a hard disk; giving up sooner costs more than waiting.
        self.assertGreaterEqual(index._SWAP_WAIT_SECONDS, 120)

    # Direct writers: they do not remove the new file, as an update does

    def write_directly(self) -> None:
        """`fha views` putting one page's text right in the index: a commit so
        small that SQLite does not count it in the file itself."""
        page = next(self.root.glob('people/**/*_timeline_p-*.md'), None)
        if page is None:
            page = (self.root / THOMAS_FILE).with_name(
                'hartley__thomas_edward_timeline_p-de957bcda1.md')
        page.write_text('<!-- GENERATED by fha views. Do not edit. -->\n\n'
                        'He kept bees behind the Fairview house.\n', encoding='utf-8')
        self.assertEqual(_lib.sync_generated_view_rows(self.root, [page]), 'indexed')

    def assert_direct_write_kept(self) -> None:
        self.assertEqual(self.finds_bees(), 1)
        assert_matches_full_rebuild(self, self.root, {})

    def _as_the_lock_goes(self, statement: str, act):
        """Patch `_start_new_index` so that `act` runs once, just before the
        old index's connection runs `statement` for the first time after its
        lock was let go."""
        real = index._start_new_index

        class Old:
            def __init__(self, conn):
                self._conn, self._free, self._done = conn, False, False

            def rollback(self):
                self._conn.rollback()
                self._free = True

            def execute(self, sql, *args):
                if self._free and not self._done and sql.startswith(statement):
                    self._done = True
                    act()
                return self._conn.execute(sql, *args)

            def __getattr__(self, name):
                return getattr(self._conn, name)

        def start(db_path):
            old, new = real(db_path)
            return Old(old), new
        return mock.patch.object(index, '_start_new_index', start)

    def test_a_page_written_as_the_lock_is_let_go_is_not_lost(self):
        # At each statement that follows, up to the one that closes the door.
        for statement in ('PRAGMA locking_mode=EXCLUSIVE', 'BEGIN EXCLUSIVE'):
            with self.subTest(before=statement):
                with self._as_the_lock_goes(statement, self.write_directly):
                    self.rebuild()
                self.assert_direct_write_kept()
                self.assertIn('Another command has just updated the index, so it is being '
                              'rebuilt in the old file.', self.err.getvalue())

    def test_nobody_gets_in_between_the_last_look_and_the_new_file(self):
        tried = []

        def writer():
            other = sqlite3.connect(self.db, timeout=0)
            with contextlib.closing(other), \
                    self.assertRaisesRegex(sqlite3.OperationalError, 'locked'):
                other.execute("INSERT INTO meta(key, value) VALUES ('late', '1')")
            tried.append(1)
        for statement in ('PRAGMA data_version', 'PRAGMA journal_mode=DELETE'):
            with self.subTest(before=statement), self._as_the_lock_goes(statement, writer):
                self.rebuild()
        self.assertEqual(len(tried), 2)
        self.assert_whole()

    @unittest.skipIf(os.name == 'nt', 'Windows does not replace a file that is open')
    def test_a_command_that_opened_the_old_file_just_before_the_swap_opens_the_new_one(self):
        newer = self.cache / 'newer.sqlite'
        shutil.copy(self.db, newer)
        with contextlib.closing(sqlite3.connect(newer)) as conn, conn:
            conn.execute("INSERT INTO meta(key, value) VALUES ('newer', '1')")
        real, swapped = sqlite3.connect, []

        def connect(path, *args, **kwargs):
            conn = real(path, *args, **kwargs)
            if not swapped:
                swapped.append(path)
                os.replace(newer, self.db)
            return conn
        with mock.patch.object(index.sqlite3, 'connect', connect):
            conn = index._open_index(self.db, 'BEGIN IMMEDIATE;', 5)
        with contextlib.closing(conn):
            self.assertEqual(conn.execute("SELECT value FROM meta WHERE key='newer'").fetchall(),
                             [('1',)])

    def test_rows_of_a_half_made_file_that_cannot_be_removed_are_not_kept(self):
        # Windows removes no file that a scanner is reading.
        shutil.copy(self.db, self.cache / 'index-new.sqlite')
        with mock.patch.object(index, '_drop_half_made', lambda path: None):
            self.rebuild()
        self.assert_whole()

    def _windows(self, refusals: int):
        """Renames as Windows does them: refused `refusals` times."""
        real, calls = os.replace, []

        def replace(src, dst):
            if Path(dst) == self.db:
                calls.append(src)
                if len(calls) <= refusals:
                    raise PermissionError(errno.EACCES, 'in use', str(dst))
            return real(src, dst)
        return (mock.patch.object(index, '_replace_retries_permission_errors', lambda: True),
                mock.patch.object(index.os, 'replace', replace))

    def test_windows_waits_for_a_file_opened_at_the_last_moment(self):
        number = self.number()
        on, refuse = self._windows(2)
        with on, refuse:
            self.rebuild()
        self.assertNotEqual(self.number(), number)
        self.assert_whole()

    def test_windows_copies_the_rows_when_the_rename_is_never_allowed(self):
        number = self.number()
        self.edit_thomas()
        on, refuse = self._windows(10_000)
        with on, refuse, mock.patch.object(index, '_SWAP_WAIT_SECONDS', 0.3), \
                mock.patch.object(index, '_derive_relationships',
                                  side_effect=index._derive_relationships) as built:
            self.rebuild()
        self.assertEqual((built.call_count, self.number()), (1, number))
        self.assertEqual(self.finds_bees(), 1)
        self.assert_whole(index_table_rows(self.db))
        assert_matches_full_rebuild(self, self.root, {})

    def _windows_refuses_once(self, meanwhile):
        """The first rename is refused, and `meanwhile` happens then."""
        real, tries = os.replace, []

        def replace(src, dst):
            if Path(dst) == self.db:
                tries.append(src)
                if len(tries) == 1:
                    meanwhile()
                    raise PermissionError(errno.EACCES, 'in use', str(dst))
            return real(src, dst)
        return mock.patch.object(index.os, 'replace', replace)

    def test_windows_keeps_a_page_written_between_two_tries(self):
        def plain():        # with the journal off, as the swap left it
            with contextlib.closing(sqlite3.connect(self.db)) as conn, conn:
                conn.execute("INSERT INTO meta(key, value) VALUES ('late', '1')")
        for write in (self.write_directly, plain):
            with self.subTest(write=write.__name__), self._windows(0)[0], \
                    self._windows_refuses_once(write), \
                    mock.patch.object(index, '_get_db', side_effect=index._get_db) as again:
                self.rebuild()
                self.assertTrue(again.called)
        self.assert_direct_write_kept()

    def test_windows_never_puts_a_half_made_index_in_place(self):
        # Another rebuild begins while this one waits for the rename, and is
        # killed: the new file is now its half-made one.
        def other():
            self._killed_at('index._derive_relationships = lambda *a, **k: os._exit(9)')
        with self._windows(0)[0], self._windows_refuses_once(other):
            self.rebuild()
        self.assert_whole()

    def test_windows_keeps_an_update_made_between_two_tries(self):
        on, _refuse = self._windows(0)
        real, tries = os.replace, []

        def replace(src, dst):
            if Path(dst) == self.db:
                tries.append(src)
                if len(tries) == 1:
                    self.edit_thomas()
                    index.update_index(self.root, {}, changed=True)
                    raise PermissionError(errno.EACCES, 'in use', str(dst))
            return real(src, dst)
        with on, mock.patch.object(index.os, 'replace', replace):
            self.rebuild()
        self.assertEqual(self.finds_bees(), 1)
        assert_matches_full_rebuild(self, self.root, {})

    # Stopped runs

    def test_a_stopped_rebuild_leaves_the_old_index_working(self):
        self.edit_thomas()      # so that the new rows are not the old ones
        for where, step in ((index, '_index_places'), (index, '_index_events'),
                            (index, '_index_citations'), (index, '_derive_relationships'),
                            (index.os, 'replace')):
            with self.subTest(step=step):
                with mock.patch.object(where, step, side_effect=KeyboardInterrupt), \
                        self.assertRaises(KeyboardInterrupt):
                    self.rebuild()
                self.assertEqual(index_table_rows(self.db), self.rows)
        self.rebuild()
        self.assertEqual(self.finds_bees(), 1)
        assert_matches_full_rebuild(self, self.root, {})

    def _killed_at(self, code: str) -> None:
        """A rebuild whose process ends at once, as in a power cut."""
        done = subprocess.run(
            [sys.executable, '-c', 'import os, sys, sqlite3; sys.path.insert(0, sys.argv[1]); '
             'import index\n' + code + '\nindex.build_index(__import__("pathlib").Path('
             'sys.argv[2]), {})', str(REPO / 'tools'), str(self.root)],
            capture_output=True, text=True)
        self.assertEqual(done.returncode, 9, done.stderr)

    def test_a_killed_rebuild_is_cleared_up_by_the_next_run(self):
        half_made = self.cache / 'index-new.sqlite'
        for name in ('_derive_relationships', '_put_in_place'):
            for then in ('rebuild', 'update'):
                with self.subTest(killed_at=name, then=then):
                    rows = index_table_rows(self.db)
                    self._killed_at(f'index.{name} = lambda *a, **k: os._exit(9)')
                    self.assertTrue(half_made.exists())
                    self.assertEqual(index_table_rows(self.db), rows)
                    if then == 'rebuild':
                        self.rebuild()
                    else:
                        self.edit_thomas()
                        index.update_index(self.root, {}, changed=True)
                    self.assertFalse(half_made.exists())
                    self.assertEqual([], list(self.cache.glob('index-new*')))
                    self.assertTrue(index_is_fresh(self.root))
        assert_matches_full_rebuild(self, self.root, {})

    def test_killed_just_before_the_new_file_takes_the_name(self):
        self._killed_at('os.replace = lambda src, dst: os._exit(9)')
        self.assertEqual(index_table_rows(self.db), self.rows)
        self.edit_thomas()
        index.update_index(self.root, {}, changed=True)
        self.assertEqual(self.finds_bees(), 1)
        assert_matches_full_rebuild(self, self.root, {})
        self.assert_whole(index_table_rows(self.db))

    def _leave_a_journal(self) -> None:
        """An update that was committed, but whose process ended before SQLite
        moved it out of the `-wal` file."""
        done = subprocess.run([sys.executable, '-c', (
            'import os, sqlite3, sys; c = sqlite3.connect(sys.argv[1]); '
            'c.execute("PRAGMA wal_autocheckpoint=0"); '
            'c.execute("DELETE FROM claims"); '
            'c.executemany("INSERT INTO aliases VALUES (?,?,?)", '
            '[("left over " + "x" * 500, str(i), "id") for i in range(2000)]); '
            'c.commit(); os._exit(9)'), str(self.db)])
        self.assertEqual(done.returncode, 9)
        self.assertGreater((self.cache / 'index.sqlite-wal').stat().st_size, 0)

    def test_an_old_journal_never_reaches_the_new_index(self):
        self._leave_a_journal()
        self.rebuild()
        self.assert_whole()

    def test_an_old_journal_beside_a_damaged_index(self):
        self._leave_a_journal()
        self.db.write_bytes(b'not an index at all ' * 1000)
        self.rebuild()
        self.assert_whole()

    # Two at once

    def test_two_rebuilds_at_once(self):
        failed = []

        def run():
            try:
                self.rebuild()
            except BaseException as e:  # noqa: BLE001
                failed.append(e)
        runs = [threading.Thread(target=run) for _ in range(3)]
        for t in runs:
            t.start()
        for t in runs:
            t.join()
        self.assertEqual(failed, [])
        self.assert_whole()

    def test_an_update_waits_for_a_rebuild_and_lands_in_the_new_index(self):
        started = threading.Event()
        real = index._index_citations

        def slow(*args, **kwargs):
            started.set()
            waiting.wait(20)
            return real(*args, **kwargs)
        waiting = threading.Event()
        errors = []

        def rebuild():
            try:
                self.rebuild()
            except BaseException as e:  # noqa: BLE001
                errors.append(e)
        with mock.patch.object(index, '_index_citations', slow):
            thread = threading.Thread(target=rebuild)
            thread.start()
            self.assertTrue(started.wait(20))
            self.edit_thomas()
            with mock.patch.object(index, '_UPDATE_WAIT_SECONDS', 0.2), \
                    self.assertRaisesRegex(sqlite3.OperationalError, 'locked'):
                index.update_index(self.root, {}, changed=True)
            threading.Timer(0.3, waiting.set).start()
            number = self.number()
            with mock.patch.object(index, '_UPDATE_WAIT_SECONDS', 60):
                index.update_index(self.root, {}, changed=True)
            thread.join()
        self.assertEqual(errors, [])
        if os.name != 'nt':     # there the update may open the old file just as it should go: then that one is filled again
            self.assertNotEqual(self.number(), number)
        self.assertEqual(self.finds_bees(), 1)

    def test_an_update_that_slips_in_at_the_end_is_not_lost(self):
        test, real = self, index._start_new_index

        class LetsOneIn:
            """The old index's connection; an update runs as its lock is let go."""
            def __init__(self, conn):
                self._conn, self._done = conn, False

            def rollback(self):
                self._conn.rollback()
                if not self._done:
                    self._done = True
                    test.edit_thomas()
                    index.update_index(test.root, {}, changed=True)

            def __getattr__(self, name):
                return getattr(self._conn, name)

        def start(db_path):
            old, new = real(db_path)
            return LetsOneIn(old), new
        with mock.patch.object(index, '_start_new_index', start):
            self.rebuild()
        self.assertEqual(self.finds_bees(), 1)
        assert_matches_full_rebuild(self, self.root, {})

    # Memory

    def test_a_rebuild_keeps_to_the_memory_it_is_given(self):
        # What no longer fits in memory is written to the new file before the
        # rebuild is done. SQLite has no other way to say how much it holds.
        with mock.patch.object(index, '_INDEX_CACHE_KB', 1024):
            old, new = index._start_new_index(self.db)
        self.addCleanup(old.close)
        self.addCleanup(new.close)
        new.executemany('INSERT INTO citations VALUES (?,?,?,?)',
                        (('x' * 900, 's', f'notes/{i}.md', i) for i in range(5_000)))
        self.assertGreater((self.cache / 'index-new.sqlite').stat().st_size, 3_000_000)

    # Large pages

    def page_bytes(self, name: str = 'index.sqlite') -> int:
        conn = sqlite3.connect(self.cache / name)
        try:
            return conn.execute('PRAGMA page_size').fetchone()[0]
        finally:
            conn.close()

    def _with_small_pages(self, name: str) -> None:
        conn = sqlite3.connect(self.cache / name)
        conn.execute('PRAGMA journal_mode=DELETE')
        conn.execute('PRAGMA page_size=4096')
        conn.execute('VACUUM')
        if name == 'index.sqlite':
            conn.execute('PRAGMA journal_mode=WAL')
        conn.close()
        self.assertEqual(self.page_bytes(name), 4096)

    def test_an_index_with_small_pages_works_until_the_next_rebuild(self):
        self._with_small_pages('index.sqlite')
        self.edit_thomas()
        index.update_index(self.root, {}, changed=True)
        self.assertEqual(self.finds_bees(), 1)
        self.assertEqual(self.page_bytes(), 4096)
        updated = index_table_rows(self.db)
        index.build_index(self.root, {}, in_place=True)
        self.assertEqual(self.page_bytes(), 4096)
        self.assert_whole(updated)
        self.rebuild()
        self.assertEqual(self.page_bytes(), 65536)
        self.assert_whole(updated)

    @unittest.skipUnless(_OWN_IO.exists(), 'only Linux counts what a program reads')
    def test_a_long_command_reads_a_page_of_the_index_once(self):
        conn = sqlite3.connect(self.db)
        with conn:
            conn.executemany('INSERT INTO citations VALUES (?,?,?,?)',
                             (('x' * 900, 's', f'notes/{i}.md', i) for i in range(10_000)))
        conn.close()
        conn = _lib.open_index_db(self.root, ('persons',))
        self.addCleanup(conn.close)
        ask = 'SELECT sum(length(token)) FROM citations'
        total = conn.execute(ask).fetchone()[0]
        start = _bytes_read()
        self.assertEqual(conn.execute(ask).fetchone()[0], total)
        self.assertLess(_bytes_read() - start, 1_000_000)

    # The kept texts of saved pages

    def _save_pages(self) -> list[Path]:
        """Sixty saved pages with some 35 KB of text each, and that text kept."""
        docs = self.root / 'documents' / 'other'
        for n in range(60):
            (docs / f'saved-{n}_s-00000000{n:02d}.html').write_text(
                f'<p>Letter {n} from the Hartley box.</p>' + '<p>Fairview, Kansas</p>' * 2000,
                encoding='utf-8')
        _lib.warm_page_text_cache(self.root, {})
        return sorted(docs.glob('saved-*.html'))

    def _read_pages(self, pages: list[Path]) -> list[str]:
        cache = _lib.PageTextCache(self.root)
        texts = [cache.text(p) for p in pages]
        cache.close()
        return texts

    def test_the_texts_of_saved_pages_fill_the_file_that_keeps_them(self):
        pages = self._save_pages()
        held = sum(len(text.encode()) for text in self._read_pages(pages))
        self.assertLess((self.cache / 'page-text.sqlite').stat().st_size, held * 1.1)

    def test_a_file_of_page_texts_made_by_older_tools_is_left_as_it_is(self):
        pages = self._save_pages()
        texts = self._read_pages(pages)
        self._with_small_pages('page-text.sqlite')
        size = (self.cache / 'page-text.sqlite').stat().st_size
        _lib.warm_page_text_cache(self.root, {})        # as every full `fha index` does
        self.assertEqual(self.page_bytes('page-text.sqlite'), 4096)
        self.assertEqual((self.cache / 'page-text.sqlite').stat().st_size, size)
        self.assertEqual(self._read_pages(pages), texts)

    @unittest.skipUnless(_OWN_IO.exists(), 'only Linux counts what a program reads')
    def test_a_search_of_saved_pages_takes_fewer_reads_than_small_pages_would(self):
        def reads(pages: list[Path]) -> int:
            before = int(_OWN_IO.read_text().split()[5])      # syscr: reads made
            self._read_pages(pages)
            return int(_OWN_IO.read_text().split()[5]) - before
        pages = self._save_pages()
        few = reads(pages)
        self._with_small_pages('page-text.sqlite')
        self.assertLess(few * 3, reads(pages) * 2)

    # Where a new file is not made

    def test_the_first_index_is_made_the_same_way(self):
        shutil.rmtree(self.cache)
        with mock.patch.object(index, '_get_db', side_effect=AssertionError):
            self.rebuild()
        self.assert_whole()

    def _run(self, *words: str) -> tuple[int, str, str]:
        """`fha index` as he types it: (exit code, what it says, its errors)."""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = index._standalone_main([*words, '--root', str(self.root)])
        return code, out.getvalue(), err.getvalue()

    def assert_says_no_room(self, said: tuple[int, str, str]) -> None:
        code, out, err = said
        self.assertEqual(code, _lib.EXIT_FAILURE, err)
        self.assertRegex(err, r'^ERROR: The disk that holds the search index is too full to '
                              r'rebuild it: that takes about [\d.]+ [KMG]B of free space')
        self.assertIn('The index as it was is still in use', err)
        self.assertIn('Make room on that disk', err)
        self.assertNotIn('ebuilt', out)
        self.assertNotIn('Traceback', err)
        self.assertEqual(err.count('\n'), 1)

    def test_a_disk_without_room_is_said_before_the_work_starts(self):
        self.edit_thomas()
        number = self.number()
        with mock.patch.object(index.shutil, 'disk_usage', lambda p: _Usage(10, 10, 0)), \
                mock.patch.object(index, '_index_places', side_effect=AssertionError):
            self.assert_says_no_room(self._run())
        self.assertEqual(self.number(), number)
        self.assert_whole()

    def test_what_a_stopped_rebuild_left_counts_as_room(self):
        self.edit_thomas()
        left = self.cache / 'index-new.sqlite'
        left.write_bytes(bytes(2 * self.db.stat().st_size))
        with mock.patch.object(index.shutil, 'disk_usage', lambda p: _Usage(10, 10, 0)):
            self.assertEqual(self._run()[0], _lib.EXIT_CLEAN)
            self.assertFalse(left.exists())
            self.assert_says_no_room(self._run())
        self.assertEqual(self.finds_bees(), 1)

    def test_a_disk_that_fills_up_meanwhile_is_said_too(self):
        self.edit_thomas()
        real = index._index_events

        def full(conn, *args, **kwargs):
            conn.execute('PRAGMA max_page_count=1')     # SQLite: "database or disk is full"
            conn.execute('CREATE TABLE filler AS SELECT zeroblob(10000000)')
            return real(conn, *args, **kwargs)
        with mock.patch.object(index, '_index_events', full):
            self.assert_says_no_room(self._run())
            self.assert_whole()
            with self.assertRaises(sqlite3.OperationalError), \
                    mock.patch.object(index, '_index_events',
                                      side_effect=sqlite3.OperationalError('another fault')):
                self.rebuild()
            # Every way to ask for a full rebuild says it.
            for words in (['--changed'], ['--source', 's-3m7k9n2p4q'], ['--catch-up']):
                with self.subTest(words=words):
                    with contextlib.closing(sqlite3.connect(self.db)) as conn, conn:
                        conn.execute("DELETE FROM meta WHERE key='tools_fingerprint'")
                    if words == ['--catch-up']:
                        _lib.pending_rebuild_add(self.root, _lib.INDEX_PENDING_TARGET,
                                                 [('notes', index.PENDING_UNREADABLE)])
                    self.assert_says_no_room(self._run(*words))
        self.assertEqual(self._run()[0], _lib.EXIT_CLEAN)
        self.assertEqual(self.finds_bees(), 1)

    def test_a_linked_index_stays_a_link(self):
        real = self.root.parent / 'other disk.sqlite'
        os.replace(self.db, real)
        try:
            self.db.symlink_to(real)
        except OSError:
            self.skipTest('this system makes no links')
        self.rebuild()
        self.assertTrue(self.db.is_symlink())
        self.assertEqual(index_table_rows(real), self.rows)


if __name__ == '__main__':
    unittest.main()
