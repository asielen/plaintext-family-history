"""
Saved web pages and the quick index update.

After a few records are filed, `fha index --changed` reads the new sources'
saved pages and leaves the pages of every other source alone, and a search does
not first read the whole page cache through to see whether it is sound. The
tests count the pages looked at and the statements run, on a small archive and
on one five times as large; they never time anything.
"""

from __future__ import annotations

import contextlib
import io
import random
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
import find  # noqa: E402
import index  # noqa: E402
from index_equivalence import assert_matches_full_rebuild  # noqa: E402


class SavedPageCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / 'fha.yaml').write_text('roots: {}\n', encoding='utf-8')

    def page(self, n: int) -> Path:
        return self.root / 'documents' / 'census' / f'census-{n}-webpage_S-{n:010d}.html'

    def write_page(self, n: int, words: str) -> None:
        self.page(n).parent.mkdir(parents=True, exist_ok=True)
        self.page(n).write_text(f'<html><body><p>{words}</p></body></html>', encoding='utf-8')

    def write_source(self, n: int, title: str = 'Census') -> None:
        record = self.root / 'sources' / 'census' / f'census-{n}_s-{n:010d}.md'
        record.parent.mkdir(parents=True, exist_ok=True)
        record.write_text(
            f'---\nid: s-{n:010d}\ntitle: {title} {n}\nsource_type: census\nfiles:\n'
            f'  - file: documents/census/{self.page(n).name}\n    role: webpage\n---\n',
            encoding='utf-8')

    def archive(self, sources: int) -> None:
        for n in range(sources):
            self.write_page(n, f'Tobias Quenby, household {n}')
            self.write_source(n)
        self.run_index()

    def run_index(self, *args: str) -> str:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            index._standalone_main(['--root', str(self.root), *args])
        return out.getvalue()

    def search(self, words: str) -> str:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            find._standalone_main(['--text', words, '--root', str(self.root)])
        return out.getvalue()

    @contextlib.contextmanager
    def counted(self):
        """Pages looked at in the cache, pages parsed, and statements run on it."""
        seen = {'looked': [], 'parsed': [], 'sql': [], 'walks': 0}
        walk = _lib.list_files
        fresh, read, connect = _lib.PageTextCache.is_fresh, _lib.read_searchable_text, sqlite3.connect

        def is_fresh(cache, path, *state):
            seen['looked'].append(Path(path).name)
            return fresh(cache, path, *state)

        def walking(*args, **kwargs):
            seen['walks'] += 1
            return walk(*args, **kwargs)

        def read_text(path):
            seen['parsed'].append(Path(path).name)
            return read(path)

        def connecting(name, *args, **kwargs):
            conn = connect(name, *args, **kwargs)
            if str(name).endswith('page-text.sqlite'):
                conn.set_trace_callback(seen['sql'].append)
            return conn

        with mock.patch.object(_lib.PageTextCache, 'is_fresh', is_fresh), \
                mock.patch.object(_lib, 'read_searchable_text', read_text), \
                mock.patch.object(_lib, 'list_files', walking), \
                mock.patch.object(sqlite3, 'connect', connecting):
            yield seen

    def cached_names(self) -> set[str]:
        with contextlib.closing(sqlite3.connect(
                self.root / '.cache' / 'page-text.sqlite')) as conn:
            return {Path(p).name for (p,) in conn.execute('SELECT path FROM page_text')}


class QuickUpdateTests(SavedPageCase):
    def test_a_quick_update_looks_only_at_the_changed_sources_pages(self) -> None:
        for sources in (10, 50):
            with self.subTest(sources=sources):
                self.archive(sources)
                for how in ('--changed', f's-{0:010d}', '--source'):
                    self.write_page(0, f'Ellen Marsh, widow, {how}, {sources}')
                    self.write_source(0, title=f'Census {how} {sources}')
                    args = [how, f's-{0:010d}'] if how == '--source' else [how]
                    with self.counted() as seen:
                        self.run_index(*args)
                    self.assertEqual(seen['walks'], 0, 'the documents folder was listed')
                    self.assertEqual(seen['looked'], [self.page(0).name], how)
                    self.assertEqual(seen['parsed'], [self.page(0).name], how)
                self.assertIn(self.page(0).name, self.search('Marsh'))
                assert_matches_full_rebuild(self, self.root)

    def test_a_new_sources_page_is_read_before_the_first_search(self) -> None:
        self.archive(3)
        self.write_page(7, 'Ellen Marsh, widow')
        self.write_source(7)
        self.run_index('--changed')
        with self.counted() as seen:
            self.assertIn(self.page(7).name, self.search('Marsh'))
        self.assertEqual(seen['parsed'], [])

    def test_a_page_replaced_by_hand_is_read_again_when_searched(self) -> None:
        self.archive(3)
        self.write_page(1, 'Ellen Marsh, widow')     # its record is not touched
        self.write_source(0, title='Another')
        self.run_index('--changed')
        self.assertIn(self.page(1).name, self.search('Marsh'))
        self.assertNotIn(self.page(1).name, self.search('Quenby'))

    def test_a_deleted_or_renamed_pages_words_are_not_found_there(self) -> None:
        self.archive(3)
        self.page(1).unlink()
        self.page(0).parent.rename(self.root / 'documents' / 'households')
        self.write_source(2, title='Another')
        self.run_index('--changed')
        out = self.search('Quenby')
        self.assertNotIn(self.page(1).name, out)
        self.assertNotIn('documents/census', out)
        self.assertIn(f'documents/households/{self.page(0).name}', out)
        # The cache itself forgets pages that are gone at the next full run.
        self.run_index()
        self.assertEqual(self.cached_names(), {self.page(0).name, self.page(2).name})


class DamagedCacheTests(SavedPageCase):
    def test_a_search_reads_neither_the_whole_cache_nor_a_text_twice(self) -> None:
        self.archive(5)
        with self.counted() as seen:
            self.search('Quenby')
        self.assertFalse([s for s in seen['sql'] if 'quick_check' in s])
        self.assertEqual(len([s for s in seen['sql'] if 'size, text' in s]), 5)

    def test_damage_is_noticed_where_it_is_read(self) -> None:
        for n in range(30):
            self.write_page(n, f'Tobias Quenby, household {n} ' + 'field and barn ' * 700)
            self.write_source(n)
        self.run_index()
        cache = self.root / '.cache' / 'page-text.sqlite'
        good = cache.read_bytes()
        whole = self.search('Quenby')
        noise = random.Random(7)
        # Every fourth page of the file lost, as after a power cut: some of
        # them hold the list of pages, some the middle of a page's text.
        for lost in range(2, 6):
            data = bytearray(good)
            for at in range(4096 * lost, len(data), 4096 * 4):
                data[at:at + 4096] = noise.randbytes(4096)
            cache.write_bytes(data)
            self.assertEqual(self.search('Quenby'), whole)
            self.search('Quenby')
            with self.counted() as seen:
                self.assertEqual(self.search('Quenby'), whole)
            self.assertEqual(seen['parsed'], [])        # made again, and fast again

    def test_a_full_index_checks_the_whole_cache(self) -> None:
        self.archive(3)
        with self.counted() as seen:
            self.run_index()
        self.assertEqual(len([s for s in seen['sql'] if 'quick_check' in s]), 1)


if __name__ == '__main__':
    unittest.main()
