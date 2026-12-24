"""
A search asks the folders, not each file.

To see which files have changed, `fha find --text` compares the size and time
of every file it searches with those it kept. The listing of a folder carries
both, and on Windows reading them there is no further question to the disk.
These tests count the files asked about by name, on a small archive and on a
larger one: the numbers must be the same. They never time anything.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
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
import word_list  # noqa: E402
from made_up_archive import files_asked_about, make_archive  # noqa: E402

SEARCHES = {
    'a name that is nowhere': ('--text', 'Zebulonquist'),
    'a name in the example archive': ('--text', 'Lakeside'),
    'a name in more files of the larger archive': ('--text', 'Quenby1'),
    'plain words': ('Tobias Quenby1',),
    'json': ('--json', 'Quenby1'),
}


def quietly(call, *args) -> str:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        call(*args)
    return out.getvalue()


class SameNumberOfQuestionsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.roots = [make_archive(Path(tmp.name) / f'of-{sources}', families=5, sources=sources)
                     for sources in (10, 40)]
        for root in cls.roots:
            quietly(index._standalone_main, ['--root', str(root)])

    def asked(self, call, *args) -> list[int]:
        """How many files are asked about in each archive, once all is read."""
        counts = []
        for root in self.roots:
            for _once_to_read_all_that_is_new in range(2):
                with files_asked_about() as seen:
                    quietly(call, root, *args)
            counts.append(len(seen))
        return counts

    def test_a_search_asks_the_same_in_a_larger_archive(self) -> None:
        for name, args in SEARCHES.items():
            with self.subTest(name):
                small, large = self.asked(lambda root: find._standalone_main(
                    [*args, '--root', str(root)]))
                self.assertGreater(small, 0)
                self.assertEqual(small, large)

    def test_so_does_a_full_index_when_it_makes_the_searches_ready(self) -> None:
        small, large = self.asked(lambda root: index._ready_searches(root, _lib.load_fha_yaml(root)))
        self.assertGreater(small, 0)
        self.assertEqual(small, large)


class ListedStateTests(unittest.TestCase):
    """The listing gives what asking for each file gives."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.docs = self.root / 'documents'
        for rel in ('a.txt', 'B.TXT', 'census/c.txt', 'census/1880/d.txt', 'census/e.jpg',
                    '_set-aside/2026/f.txt', 'census/_set-aside/g.txt'):
            path = self.docs / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(f'Thomas Hartley, {rel}', encoding='utf-8')
        (self.docs / 'folder.txt').mkdir()

    def link(self, name: str, to: Path) -> None:
        try:
            (self.docs / name).symlink_to(to)
        except (OSError, NotImplementedError):
            self.skipTest('this system does not let the test make a link')

    def test_the_same_files_as_the_walk_with_their_size_and_time(self) -> None:
        for documents, walk in ((True, _lib.walk_documents), (False, _lib.walk_files)):
            listed = dict(_lib.list_files(self.docs, ('.txt',), documents=documents))
            self.assertEqual(sorted(listed), sorted(walk(self.docs, suffix='.txt')))
            for path, state in listed.items():
                self.assertEqual(state, (path.stat().st_size, path.stat().st_mtime_ns))
        self.assertEqual(list(_lib.list_files(self.root / 'nowhere', ('.txt',))), [])

    def test_a_link_has_the_size_and_time_of_its_file(self) -> None:
        self.link('link.txt', self.docs / 'census' / 'c.txt')
        self.link('to-nothing.txt', self.docs / 'gone.txt')
        listed = dict(_lib.list_files(self.docs, ('.txt',), documents=True))
        self.assertEqual(listed[self.docs / 'link.txt'], listed[self.docs / 'census' / 'c.txt'])
        self.assertIsNone(listed[self.docs / 'to-nothing.txt'])
        self.assertEqual(sorted(listed), sorted(_lib.walk_documents(self.docs, suffix='.txt')))

    def test_a_file_named_by_a_record(self) -> None:
        self.link('link.txt', self.docs / 'a.txt')
        listings = _lib.FolderListings()
        for rel in ('a.txt', 'B.TXT', 'b.txt', 'census/c.txt', 'link.txt', 'folder.txt', 'gone.txt',
                    'gone/h.txt', 'a.txt/i.txt', 'census/../a.txt', 'census/..', 'bad\0name.txt',
                    'bad\0folder/j.txt'):
            path = self.docs / rel
            self.assertEqual(listings.state(path), _lib.file_state(path), rel)

    def test_a_folder_that_will_not_open_is_reported(self) -> None:
        scandir = os.scandir

        def shut(path='.'):
            if Path(path).name == '1880':
                raise PermissionError(13, 'no', str(path))
            return scandir(path)

        met: list[Path] = []
        with mock.patch.object(os, 'scandir', shut):
            listed = dict(_lib.list_files(self.docs, ('.txt',), _lib.unreadable_dir_recorder(met)))
        self.assertIn(self.docs / 'census' / 'c.txt', listed)
        self.assertEqual(met, [self.docs / 'census' / '1880'])


class LateListingTests(unittest.TestCase):
    """On Windows a listing can still give the old size and time of a file
    that another program holds open for writing."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / 'fha.yaml').write_text('roots: {}\n', encoding='utf-8')

    def search(self, words: str) -> str:
        return quietly(find._standalone_main, ['--text', words, '--root', str(self.root)])

    def test_the_new_words_are_found_once_the_program_closes_the_file(self) -> None:
        for name, old, new in (
                ('letter.txt', 'Thomas Hartley', 'Ellen Marsh, widow'),
                ('page.html', '<p>Thomas Hartley</p>', '<p>Ellen Marsh, widow</p>'),
                ('data.json', json.dumps(['Thomas Hartley']), json.dumps(['Ellen Marsh, widow']))):
            with self.subTest(name):
                path = self.root / 'documents' / name
                path.parent.mkdir(exist_ok=True)
                path.write_text(old, encoding='utf-8')
                before = path.stat()
                stat_of = _lib._entry_stat
                with mock.patch.object(_lib, '_entry_stat', lambda entry: (
                        before if entry.name == name else stat_of(entry))):
                    # First listed while the program has it open, half written.
                    path.write_text(new, encoding='utf-8')
                    self.assertIn(name, self.search('Marsh'))
                    path.write_text(new.replace('Marsh', 'Lindqvist'), encoding='utf-8')
                    self.search('Marsh')
                self.assertIn(name, self.search('Lindqvist'))
                self.assertNotIn(name, self.search('Marsh'))
                path.unlink()


class LongWaitTests(unittest.TestCase):
    """He is told why a search takes long: many saved pages to read again."""

    PAGES = word_list._MANY_FILES + 5

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / 'archive'
        folder = self.root / 'documents' / 'census'
        folder.mkdir(parents=True)
        (self.root / 'fha.yaml').write_text('roots: {}\n', encoding='utf-8')
        for n in range(self.PAGES):
            (folder / f'census-{n}.html').write_text(f'<p>Margaret Cole, line {n}</p>', encoding='utf-8')
        (folder / 'letter.html').write_text('<p>Thomas Hartley</p>', encoding='utf-8')
        self.search('Margaret')

    def search(self, words: str) -> str:
        return quietly(find._standalone_main, ['--text', words, '--root', str(self.root)])

    def check(self) -> None:
        line = f'Reading {self.PAGES} saved web pages for the first time; later searches are fast.'
        self.assertNotIn('Reading', self.search('Hartley'))   # one page to read
        said = self.search('Margaret')
        self.assertIn(line, said)
        self.assertNotIn('new or changed files', said)
        self.assertNotIn('Reading', self.search('Margaret'))

    def test_after_the_archive_folder_has_moved(self) -> None:
        self.root = self.root.rename(self.root.with_name('moved'))
        self.check()

    def test_after_the_page_texts_are_deleted(self) -> None:
        (self.root / '.cache' / 'page-text.sqlite').unlink()
        self.check()


if __name__ == '__main__':
    unittest.main()
