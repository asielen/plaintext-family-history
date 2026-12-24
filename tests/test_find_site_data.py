"""
What a search opens to say how much of the archive it could read.

The note "this archive holds no searchable text for N of its M sources" asks
of each source that is only a saved web page whether the capture failed to
save the record's image, and the site data beside the page says so. The answer
is kept (`_lib.sources_with_searchable_text`), so a search opens the data of
new and changed sources only. These tests count the files opened, on a small
archive and on one three times as large, and compare every note with what the
data itself says at that moment.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / 'tools'))

import _lib  # noqa: E402
import find  # noqa: E402
import index  # noqa: E402
import metrics  # noqa: E402

SAVED = {'record': {'imageId': 'x1', 'imageSaved': True}}
FAILED = {'record': {'imageId': 'x1', 'imageSaved': False}}
FAILED_PHOTO = {'photos': [{'title': 'Headstone'}]}

_opened: list[str] | None = None


def _hook(event: str, args: tuple) -> None:
    if _opened is not None and event == 'open' and isinstance(args[0], str):
        _opened.append(args[0])


sys.addaudithook(_hook)


@contextlib.contextmanager
def files_opened():
    """Every file opened inside the block, by any means Python has."""
    global _opened
    _opened = seen = []
    try:
        yield seen
    finally:
        _opened = None


class SiteDataCase(unittest.TestCase):
    def setUp(self) -> None:
        self.root = self.new_root()

    def new_root(self) -> Path:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / 'fha.yaml').write_text('roots: {}\n', encoding='utf-8')
        person = root / 'people' / 'stubs' / 'hartley__thomas_p-0f3a9c2b1d.md'
        person.parent.mkdir(parents=True)
        person.write_text('---\nid: p-0f3a9c2b1d\nname: Thomas Hartley\nliving: false\n---\n',
                          encoding='utf-8')
        (root / 'places').mkdir()
        (root / 'places' / 'places.yaml').write_text(
            '- id: l-2b3c4d5e6f\n  name: Fairview\n', encoding='utf-8')
        return root

    def data_file(self, n: int) -> Path:
        return self.root / 'documents' / 'census' / f'census-{n}-data_s-{n:010d}.json'

    def write_data(self, n: int, data: dict) -> None:
        self.data_file(n).write_text(json.dumps(data), encoding='utf-8')

    def write_source(self, n: int, data: dict | None, more: str = '') -> Path:
        docs = self.root / 'documents' / 'census'
        docs.mkdir(parents=True, exist_ok=True)
        page = docs / f'census-{n}-webpage_s-{n:010d}.html'
        page.write_text(f'<html><body>Household {n}</body></html>', encoding='utf-8')
        files = f'  - file: documents/census/{page.name}\n    role: webpage\n'
        if data is not None:
            self.write_data(n, data)
            files += (f'  - file: documents/census/{self.data_file(n).name}\n'
                      '    role: site-data\n')
        record = self.root / 'sources' / 'census' / f'census-{n}_s-{n:010d}.md'
        record.parent.mkdir(parents=True, exist_ok=True)
        record.write_text(f'---\nid: s-{n:010d}\ntitle: Census {n}\nsource_type: census\n'
                          f'files:\n{files}{more}---\n', encoding='utf-8')
        return record

    def archive(self, sources: int) -> None:
        """A third of the pictures saved, a third failed, a third of the
        memorials without theirs."""
        for n in range(sources):
            self.write_source(n, (SAVED, FAILED, FAILED_PHOTO)[n % 3])
        self.run_index()

    def run_index(self, *args: str, code: int = 0) -> None:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(index._standalone_main(['--root', str(self.root), *args]), code)

    def find(self, *args: str) -> str:
        """All that `fha find` prints: the results, then the notes."""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            find._standalone_main([*args, '--root', str(self.root)])
        return out.getvalue() + err.getvalue()

    def unread(self, *args: str) -> int:
        """The number in the note, 0 when there is no note."""
        found = re.search(r'no searchable text for (\d+) of its', self.find(*args))
        return int(found[1]) if found else 0

    def site_data_opened(self, *args: str) -> list[str]:
        with files_opened() as seen:
            self.find(*args)
        return sorted(Path(p).name for p in seen if p.endswith('.json') and 'census-' in p)


SEARCHES = {
    'json': ('--json', 'Hartley'),
    'json, one kind': ('--json', '--kind', 'person', 'Hartley'),
    'json, sounds like': ('--json', '--sounds-like', 'Hartly'),
    'json, an id': ('--json', 'p-0f3a9c2b1d'),
    'json, a place': ('--json', 'Fairview'),
    'text': ('--text', 'Hartley'),
    'plain words': ('Thomas Hartley',),
}


class OpenedFilesTests(SiteDataCase):
    def opened(self, sources: int) -> dict[str, int]:
        self.root = self.new_root()
        self.archive(sources)
        counts = {}
        for name, args in SEARCHES.items():
            with files_opened() as seen:
                self.find(*args)
            counts[name] = len(seen)
        return counts

    def test_three_times_the_sources_open_no_more_files(self) -> None:
        self.assertEqual(self.opened(12), self.opened(36))

    def test_the_first_search_after_a_quick_update_opens_only_the_new_data(self) -> None:
        self.archive(12)
        self.write_source(50, FAILED)
        self.run_index('--changed')
        self.assertEqual(self.site_data_opened('--json', 'Hartley'), [self.data_file(50).name])
        self.assertEqual(self.site_data_opened('--json', 'Hartley'), [])

    def test_metrics_opens_no_site_data(self) -> None:
        self.archive(12)
        out = io.StringIO()
        with files_opened() as seen, contextlib.redirect_stdout(out):
            metrics._standalone_main(['--root', str(self.root)])
        self.assertIn('Searchable text: 4 of 12', out.getvalue())
        self.assertEqual([p for p in seen if p.endswith('.json') and 'census-' in p], [])

    def test_an_archive_with_no_saved_pages_makes_no_cache_file(self) -> None:
        self.run_index()
        self.find('--json', 'Hartley')
        self.assertFalse((self.root / '.cache' / 'page-text.sqlite').exists())


class SameNoteTests(SiteDataCase):
    def test_the_note_follows_data_that_changes(self) -> None:
        self.write_source(1, SAVED)
        self.run_index()
        self.assertEqual(self.unread('--text', 'Hartley'), 0)
        for data, unread in ((FAILED, 1), (FAILED_PHOTO, 1), (SAVED, 0), (FAILED, 1),
                             ({'record': {'name': 'An obituary'}}, 0)):
            with self.subTest(data):
                self.write_data(1, data)   # the record and the index stay as they are
                self.assertEqual(self.unread('--text', 'Hartley'), unread)
                self.assertEqual(self.unread('Thomas Hartley'), unread)

    def test_the_same_size_or_the_same_time_is_still_a_change(self) -> None:
        self.write_source(1, SAVED)
        self.run_index()
        path = self.data_file(1)
        saved, before = path.read_text(encoding='utf-8'), path.stat()
        failed = saved.replace('true', 'false')
        self.assertEqual(self.unread('--text', 'Hartley'), 0)
        path.write_text(failed, encoding='utf-8')                  # another size, the same time
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
        self.assertEqual(self.unread('--text', 'Hartley'), 1)
        path.write_text(saved + ' ', encoding='utf-8')             # another time, the same size
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns - 10**9))
        self.assertEqual(path.stat().st_size, len(failed))
        self.assertEqual(self.unread('--text', 'Hartley'), 0)

    def test_data_saved_while_it_is_being_read(self) -> None:
        self.write_source(1, FAILED)
        self.run_index()
        read = Path.read_bytes
        self.write_data(1, {'photos': [{'title': 'A longer title for the headstone'}]})

        def saved_after(path):
            raw = read(path)
            if path == self.data_file(1):
                self.write_data(1, SAVED)
            return raw

        with mock.patch.object(Path, 'read_bytes', saved_after):
            self.find('--json', 'Hartley')
        self.assertEqual(self.unread('--text', 'Hartley'), 0)

    def test_json_names_the_pages_another_search_reads(self) -> None:
        # The index holds no page, so --json counts each one as unread, and
        # says how many `--text` would read: those whose picture was saved.
        self.archive(12)
        for args in (('--json', 'Hartley'), ('--json', '--kind', 'person', 'Hartley')):
            said = self.find(*args)
            self.assertIn('no searchable text for 12 of its 12 sources', said)
            self.assertIn(' 4 of them are family tree exports or other plain-text files', said)
        self.write_data(0, FAILED)
        self.assertIn(' 3 of them are family tree exports', self.find('--json', 'Hartley'))

    def test_data_that_is_gone_or_damaged_says_nothing_failed(self) -> None:
        self.write_source(1, FAILED)
        self.run_index()
        self.assertEqual(self.unread('--text', 'Hartley'), 1)
        self.data_file(1).write_text('not json', encoding='utf-8')
        self.assertEqual(self.unread('--text', 'Hartley'), 0)
        self.write_data(1, FAILED)
        self.assertEqual(self.unread('--text', 'Hartley'), 1)
        self.data_file(1).unlink()
        self.assertEqual(self.unread('--text', 'Hartley'), 0)

    def test_data_another_program_holds_is_read_again_later(self) -> None:
        self.write_source(1, SAVED)
        self.run_index()
        self.write_data(1, FAILED)
        read = Path.read_bytes

        def held(path):
            if path.suffix == '.json':
                raise PermissionError('in use')
            return read(path)

        with mock.patch.object(Path, 'read_bytes', held):
            self.assertEqual(self.unread('--json', 'Hartley'), 1)
        self.assertEqual(self.unread('--text', 'Hartley'), 1)

    def test_a_source_without_site_data_and_text_attached_later(self) -> None:
        self.write_source(1, None)
        self.write_source(2, FAILED)
        self.run_index()
        self.assertEqual(self.unread('--text', 'Hartley'), 1)
        text = self.root / 'documents' / 'census' / 'census-2-transcript_s-0000000002.md'
        text.write_text('Household of Caleb Hartley\n', encoding='utf-8')
        self.write_source(2, FAILED, f'  - file: documents/census/{text.name}\n'
                                     '    role: transcript\n')
        self.run_index('--changed')
        self.assertEqual(self.unread('--text', 'Hartley'), 0)

    def test_a_source_set_aside_is_counted_no_more(self) -> None:
        record = self.write_source(1, FAILED)
        self.write_source(2, FAILED)
        self.run_index()
        self.assertEqual(self.unread('--text', 'Hartley'), 2)
        away = self.root / 'set-aside' / '2026-12-14_hartley'
        away.mkdir(parents=True)
        record.rename(away / record.name)
        self.data_file(1).rename(away / self.data_file(1).name)
        self.run_index('--changed')
        self.assertEqual(self.unread('--text', 'Hartley'), 1)
        self.run_index()
        self.assertEqual(self.unread('--text', 'Hartley'), 1)
        with contextlib.closing(sqlite3.connect(self.cache())) as conn:
            kept = [Path(p).name for p, in conn.execute('SELECT path FROM unsaved_images')]
        self.assertEqual(kept, [self.data_file(2).name])   # a full rebuild drops the other

    def test_nothing_kept_is_dropped_while_the_drive_with_the_documents_is_away(self) -> None:
        self.archive(6)
        documents, away = self.root / 'documents', self.root / 'unplugged'
        documents.rename(away)
        self.run_index(code=1)              # it says what it could not reach
        away.rename(documents)
        with contextlib.closing(sqlite3.connect(self.cache())) as conn:
            for table in ('unsaved_images', 'page_text'):
                self.assertEqual(conn.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0], 6)

    def cache(self) -> Path:
        return self.root / '.cache' / 'page-text.sqlite'

    def test_a_cache_that_is_gone_damaged_or_locked_changes_nothing(self) -> None:
        self.archive(6)
        said = self.find('--json', 'Hartley')
        self.cache().unlink()
        self.assertEqual(self.find('--json', 'Hartley'), said)
        self.cache().write_bytes(b'garbage' * 2000)
        self.assertEqual(self.find('--json', 'Hartley'), said)
        self.assertEqual(self.site_data_opened('--json', 'Hartley'), [])
        with contextlib.closing(sqlite3.connect(self.cache(), isolation_level=None)) as other:
            other.execute('BEGIN EXCLUSIVE')
            connect = sqlite3.connect
            with mock.patch.object(_lib.sqlite3, 'connect',
                                   lambda *a, **k: connect(*a, **{**k, 'timeout': 0})):
                self.assertEqual(self.find('--json', 'Hartley'), said)

    def test_an_index_of_an_older_schema_still_asks_for_a_rebuild(self) -> None:
        self.archive(3)
        with contextlib.closing(sqlite3.connect(self.root / '.cache' / 'index.sqlite')) as conn:
            conn.execute(f'PRAGMA user_version = {_lib.INDEX_SCHEMA_VERSION - 1}')
            conn.commit()
        said = self.find('--json', 'Hartley')
        self.assertIn('fha index', said)
        self.assertNotIn('no searchable text', said)


if __name__ == '__main__':
    unittest.main()
