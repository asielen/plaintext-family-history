"""
The list of which words are in which file (tools/word_list.py).

`fha find --text` opens only the files that can hold what was typed, and those
that are new or changed. The tests count the files opened and the bytes read,
on a small archive and on one five times as large, and damage the list in many
ways to see that no hit is ever lost. They never time anything.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import random
import sqlite3
import sys
import tempfile
import tracemalloc
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / 'tools'))

import _lib  # noqa: E402
import find  # noqa: E402
import index  # noqa: E402
import word_list  # noqa: E402

PLACE = 'places/fairview_l-2b3c4d5e6f.md'


class WordListCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.write('fha.yaml', 'roots: {}\n')

    @property
    def list_file(self) -> Path:
        return self.root / '.cache' / 'word-list.sqlite'

    def write(self, rel: str, text: str) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
        return path

    def archive(self, sources: int) -> None:
        """A record, a transcript and a saved page for each source, and a page
        for the place. Source 3 alone names Lindqvist, in its record."""
        for n in range(sources):
            rare = 'Nils Lindqvist' if n == 3 else 'a neighbour'
            self.write(f'sources/census/census-{n}_s-{n:010d}.md',
                       f'---\nid: s-{n:010d}\ntitle: Census {n}\nsource_type: census\n---\n\n'
                       f'## Notes\n\nThomas Hartley and {rare}, household {n}.\n')
            self.write(f'documents/census/census-{n}-transcript_s-{n:010d}.txt',
                       f'Thomas Hartley, farmer, aged {n}\n')
            self.write(f'documents/census/census-{n}-webpage_s-{n:010d}.html',
                       f'<html><body><p>Margaret Cole, line {n}</p></body></html>')
        self.write('places/places.yaml', '- id: l-2b3c4d5e6f\n  name: Fairview\n')
        self.write(PLACE, '---\naliases: [l-2b3c4d5e6f, Fairview]\n---\n# Fairview\n\n'
                          '## History\n\nThe mill burned in 1874.\n')

    def search(self, words: str) -> str:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            find._standalone_main([f'--text={words}', '--root', str(self.root)])
        return out.getvalue()

    def search_without_list(self, words: str) -> str:
        with mock.patch.object(word_list.WordList, '_open', lambda self: None):
            return self.search(words)

    def run_index(self, *args: str) -> str:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            index._standalone_main(['--root', str(self.root), *args])
        return out.getvalue()

    @contextlib.contextmanager
    def counted(self):
        """The records, documents and place pages opened, and their bytes."""
        seen = {'opened': [], 'bytes': 0}
        read_bytes, read_text = Path.read_bytes, Path.read_text

        def count(path: Path) -> None:
            # Not places.yaml and fha.yaml, nor what the index keeps, one file
            # each. (The check that the index is fresh opens the place pages.)
            if path.suffix != '.yaml' and '.cache' not in path.parts:
                seen['opened'].append(path.name)
                seen['bytes'] += path.stat().st_size

        def bytes_of(path):
            count(path)
            return read_bytes(path)

        def text_of(path, *args, **kwargs):
            count(path)
            return read_text(path, *args, **kwargs)

        with mock.patch.object(Path, 'read_bytes', bytes_of), \
                mock.patch.object(Path, 'read_text', text_of):
            yield seen

    def opened(self, words: str) -> list[str]:
        with self.counted() as seen:
            self.search(words)
        return seen['opened']


class OpensFewFilesTests(WordListCase):
    def test_a_rare_name_costs_the_same_in_a_larger_archive(self) -> None:
        costs = []
        for sources in (10, 50):
            self.archive(sources)
            self.search('Quenby')                 # makes the list, or adds to it
            with self.counted() as seen:
                self.assertIn('census-3_s-0000000003.md', self.search('qvist'))
            self.assertEqual(seen['opened'], ['census-3_s-0000000003.md'])
            costs.append((len(seen['opened']), seen['bytes']))
        self.assertEqual(costs[0], costs[1])

    def test_a_name_that_is_nowhere_opens_nothing(self) -> None:
        self.archive(10)
        self.search('Quenby')
        for words in ('Quenby', 'Lindqvist Hartley', '[[quenby|Thomas'):
            self.assertEqual(self.opened(words), [], words)

    def test_the_first_search_after_a_full_index_is_as_fast(self) -> None:
        self.archive(10)
        self.run_index()
        self.assertEqual(self.opened('qvist'), [Path(PLACE).name, 'census-3_s-0000000003.md'])

    def test_a_full_index_opens_no_listed_file_for_the_list(self) -> None:
        self.archive(10)
        self.run_index()
        with self.counted() as seen:
            word_list.fill_word_list(self.root, {})
        self.assertEqual(seen['opened'], [])

    def test_a_place_page_is_opened_only_for_its_words(self) -> None:
        self.archive(2)
        self.search('Quenby')
        self.assertIn('(the page for Fairview)', self.search('mill burned'))
        self.assertEqual(self.opened('mill burned'), [Path(PLACE).name])

    def test_a_long_first_read_says_so(self) -> None:
        self.archive(25)
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            find._standalone_main(['--text', 'Quenby', '--root', str(self.root)])
        self.assertIn('Reading 25 new or changed files; later searches are fast.', err.getvalue())

    def test_a_long_list_of_files_takes_little_memory(self) -> None:
        # `fha index` holds the list of all files: 400,000 at 100,000 sources.
        # Enough of them here that what Python itself keeps meanwhile does not count.
        (self.root / 'sources').mkdir()

        def listed(folder, *_args, **_kwargs):
            for n in range(20_000):
                yield folder / 'census' / f'census-{n}_s-{n:010d}.md', _lib.FileState(n, n)

        with mock.patch.object(word_list, 'list_files', listed):
            tracemalloc.start()
            self.addCleanup(tracemalloc.stop)
            (_folder, _in_documents, files), = word_list.searched_folders(self.root, {})
            taken, _most = tracemalloc.get_traced_memory()
        self.assertEqual(len(files), 20_000)
        self.assertLess(taken / len(files), 800)   # bytes

    def test_the_files_come_folder_by_folder(self) -> None:
        """In the order of `Path`, which is that of the results: a folder's files stand
        together, before those of a folder whose name goes on. Text by itself sorts
        "a b" and "a-b" before "a", because of the slash that follows it."""
        (self.root / 'sources').mkdir()

        def listed(folder, *_args, **_kwargs):
            for name in ('a-b', 'a', 'a b'):
                yield folder / name / 'x.md', _lib.FileState(1, 1)

        with mock.patch.object(word_list, 'list_files', listed):
            (_folder, _in_documents, files), = word_list.searched_folders(self.root, {})
        self.assertEqual([Path(path).parent.name for path, _state in files], ['a', 'a b', 'a-b'])


class ChangedFilesTests(WordListCase):
    def setUp(self) -> None:
        super().setUp()
        self.archive(5)
        self.search('Quenby')
        self.record = self.root / 'sources/census/census-1_s-0000000001.md'

    def test_only_the_new_and_changed_files_are_opened(self) -> None:
        self.record.write_text('Tobias Quenby\n', encoding='utf-8')
        self.write('notes/new.md', 'Ellen Quenby\n')
        self.assertEqual(self.opened('Marsh'), [self.record.name, 'new.md'])
        self.assertEqual(self.opened('Marsh'), [])          # and they are listed now
        self.assertIn('Found 2 result(s)', self.search('Quenby'))

    def test_the_same_size_or_the_same_time_is_still_a_change(self) -> None:
        st = self.record.stat()
        text = self.record.read_text(encoding='utf-8')
        self.record.write_text(text.replace('Hartley', 'Quenbys'), encoding='utf-8')
        os.utime(self.record, ns=(st.st_atime_ns, st.st_mtime_ns - 10**9))
        self.assertEqual(self.record.stat().st_size, st.st_size)
        self.assertIn(self.record.name, self.search('Quenbys'))
        st = self.record.stat()
        self.record.write_text(text + 'Ellen Marsh', encoding='utf-8')
        os.utime(self.record, ns=(st.st_atime_ns, st.st_mtime_ns))
        self.assertIn(self.record.name, self.search('Marsh'))

    def test_a_file_saved_while_it_is_being_read(self) -> None:
        """Its size and time are from before the reading, so that the next
        search sees it has changed."""
        page = self.root / 'documents/census/census-2-webpage_s-0000000002.html'
        for path, module, reader in ((self.record, word_list, 'read_searchable_text'),
                                     (page, _lib, 'read_searchable_text'),
                                     (self.root / PLACE, word_list, 'place_page_search_text')):
            with self.subTest(path.name):
                text = path.read_text(encoding='utf-8')
                path.write_text(text + 'Ellen Marsh\n', encoding='utf-8')
                read = getattr(module, reader)
                name = path.name

                def saved_after(what):
                    words = read(what)
                    if 'Ellen Marsh' in words and path.name == name:
                        path.write_text(text + 'Tobias Lindgren\n', encoding='utf-8')
                    return words

                with mock.patch.object(module, reader, saved_after):
                    self.search('Quenby')
                self.assertIn('Lindgren', path.read_text(encoding='utf-8'))
                self.assertIn(path.name, self.search('Lindgren'))
                path.write_text(text, encoding='utf-8')

    def test_the_files_of_a_drive_that_is_away_stay_on_the_list(self) -> None:
        documents, away = self.root / 'documents', self.root / 'unplugged'
        self.run_index()
        documents.rename(away)
        self.run_index()
        with contextlib.closing(sqlite3.connect(self.list_file)) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM files WHERE name LIKE 'documents%'"
                                          ).fetchone()[0], 5 * 2)
        away.rename(documents)
        self.assertEqual([n for n in self.opened('Quenby') if 'transcript' in n], [])

    def test_the_files_of_a_folder_that_will_not_open_stay_on_the_list(self) -> None:
        scandir = os.scandir

        def shut(path='.'):
            if Path(path).parts[-2:] == ('documents', 'census'):
                raise PermissionError(13, 'no', str(path))
            return scandir(path)

        with mock.patch.object(os, 'scandir', shut):
            word_list.fill_word_list(self.root, {})
        self.assertEqual(self.opened('Quenby'), [])

    def test_a_renamed_or_deleted_file(self) -> None:
        self.record.rename(self.record.with_name('moved_s-0000000001.md'))
        (self.root / 'sources/census/census-3_s-0000000003.md').unlink()
        self.assertIn('moved_s-0000000001.md', self.search('household 1'))
        self.assertIn('No results', self.search('qvist'))
        self.run_index()
        with contextlib.closing(sqlite3.connect(self.list_file)) as conn:
            names = {name for name, in conn.execute('SELECT name FROM files')}
        self.assertEqual(len(names), 5 * 3)      # 4 records, 5 + 5 documents, 1 place page
        self.assertFalse([n for n in names if 'census-3_s' in n or 'census-1_s' in n])

    def test_a_full_index_puts_many_small_batches_together(self) -> None:
        for n in range(6):
            self.write(f'notes/n{n}.md', f'Ellen Marsh {n}')
            self.search('Quenby')
        with mock.patch.object(word_list, '_SMALL_BATCHES', 3):
            self.run_index()
        with contextlib.closing(sqlite3.connect(self.list_file)) as conn:
            self.assertLessEqual(conn.execute('SELECT COUNT(*) FROM batches').fetchone()[0], 5)
            self.assertEqual(conn.execute(
                'SELECT COUNT(DISTINCT batch) FROM pieces').fetchone(),
                conn.execute('SELECT COUNT(*) FROM batches').fetchone())
        self.assertIn('Found 6 result(s)', self.search('Marsh'))


class NoListTests(WordListCase):
    """What the list cannot answer is answered as it would be with no list."""

    def test_short_words_and_marks_open_every_file(self) -> None:
        self.archive(3)
        self.search('Quenby')
        for words in ('Ng', 'ü', "'", '’’’', '"', 'r'):
            self.assertEqual(self.search(words), self.search_without_list(words), words)

    def test_marks_alone_find_the_files_that_have_them(self) -> None:
        # The list holds words with their marks taken out, so it cannot answer.
        self.write('notes/marks.md', 'The label says \'\'\'Gramps\'\'\' and “““Nana”””\n')
        self.search('Quenby')
        for marks in ("'''", '“““', '”””'):
            self.assertIn('marks.md', self.search(marks), marks)

    def test_a_locked_or_unwritable_list(self) -> None:
        self.archive(3)
        whole = self.search('Hartley')
        self.list_file.unlink()
        with contextlib.closing(sqlite3.connect(self.list_file, isolation_level=None)) as conn:
            conn.execute('BEGIN EXCLUSIVE')
            connect = sqlite3.connect
            with mock.patch.object(sqlite3, 'connect',
                                   lambda *a, **k: connect(*a, **{**k, 'timeout': 0})):
                self.assertEqual(self.search('Hartley'), whole)
        self.list_file.unlink()
        self.list_file.mkdir()          # nothing can be opened or deleted there
        self.assertEqual(self.search('Hartley'), whole)

    def test_a_list_of_another_version_is_made_again(self) -> None:
        self.archive(3)
        self.search('Quenby')
        with mock.patch.object(word_list, '_LIST_VERSION', 7):
            self.assertEqual(len(self.opened('Quenby')), 3 * 2 + 1)   # pages: the page cache
            self.assertEqual(self.opened('Quenby'), [])

    def test_odd_letters(self) -> None:
        self.write('documents/half.json', json.dumps({'a': 'half \ud83d Lindqvist'}))
        self.write('documents/nul.txt', 'one\0two Lindqvist')
        for words in ('Lindqvist', 'two Lind', 'half'):
            self.assertEqual(self.search(words), self.search_without_list(words))
            self.assertEqual(self.search(words), self.search_without_list(words))


class DamagedListTests(WordListCase):
    """A damaged list costs time and never a hit."""

    def setUp(self) -> None:
        super().setUp()
        self.archive(12)
        self.letters = random.Random(5)
        for n in range(12):     # enough different words for batches of many rows
            words = (''.join(self.letters.choices('abcdefghijklmnopqrstuvwxyz', k=9))
                     for _ in range(300))
            self.write(f'notes/n{n}.md', ' '.join(words) + f' Ellen Marsh {n}')
        with mock.patch.object(word_list, '_ROW_PIECES', 400):
            self.search('Quenby')
        self.questions = ('qvist', 'Marsh', 'Margaret Cole', 'mill burned')
        self.whole = {words: self.search_without_list(words) for words in self.questions}
        self.good = self.list_file.read_bytes()

    def check(self, damaged: bytes, how: str) -> None:
        for words in self.questions:
            self.list_file.write_bytes(damaged)
            self.list_file.with_name('word-list.sqlite-journal').unlink(missing_ok=True)
            self.assertEqual(self.search(words), self.whole[words], (how, words))
            self.assertEqual(self.search(words), self.whole[words], (how, words, 'again'))

    def test_a_list_cut_short(self) -> None:
        for length in (0, 1, 100, 4096, len(self.good) // 2, len(self.good) - 4096,
                       len(self.good) - 1):
            self.check(self.good[:length], f'cut to {length}')

    def test_a_part_lost_anywhere_in_the_list(self) -> None:
        for at in range(0, len(self.good), 4096 * 3):
            for size in (4096, 512):
                start = at + self.letters.randrange(0, 4096, 512)
                for name, lost in (('zeros', bytes(size)), ('noise', self.letters.randbytes(size))):
                    data = bytearray(self.good)
                    data[start:start + size] = lost
                    self.check(bytes(data[:len(self.good)]), f'{name} {start} {size}')

    def test_a_list_half_written(self) -> None:
        """Some parts of the file from before a change, some from after it."""
        for n in range(4):
            self.write(f'notes/n{n}.md', f'Tobias Quenby {n}')
        self.search('Quenby')
        self.whole = {words: self.search_without_list(words) for words in self.questions}
        new = self.list_file.read_bytes()
        old = self.good.ljust(len(new), b'\0')
        for part in range(4):
            data = bytearray(new)
            for at in range(4096 * part, len(new), 4096 * 4):
                data[at:at + 4096] = old[at:at + 4096]
            self.check(bytes(data), f'every fourth page from {part} is old')

    def test_a_row_lost_whole_or_put_in_another_place(self) -> None:
        for sql in ('DELETE FROM pieces', 'DELETE FROM batches', 'DELETE FROM files',
                    'DROP TABLE pieces', 'UPDATE batches SET piece_rows = piece_rows + 1',
                    'UPDATE batches SET piece_rows = 0', 'UPDATE files SET number = 0',
                    'UPDATE pieces SET holders = (SELECT holders FROM pieces WHERE piece_row = 1)'):
            self.list_file.write_bytes(self.good)
            with contextlib.closing(sqlite3.connect(self.list_file)) as conn:
                conn.execute(sql)
                conn.commit()
            self.check(self.list_file.read_bytes(), sql)

    def test_a_damaged_list_is_made_again(self) -> None:
        self.list_file.write_bytes(self.good[:4096] + bytes(len(self.good) - 4096))
        self.search('Marsh')
        self.assertEqual(self.opened('Quenby'), [])


class SameLettersTests(unittest.TestCase):
    def test_the_list_is_made_again_when_words_are_read_another_way(self) -> None:
        """When this fails, a file's words are read or folded in a new way: bump
        `word_list._VERSION`, so that no list made the old way is used."""
        self.assertEqual(word_list._VERSION, 1)
        self.assertEqual(
            _lib.fold_typed('Zoë O’Brien-MÜLLER’s “Straße” Łódź Æbel ﬁn 1874 ½ İ'),
            'zoe obrien-mullers strasse lodz aebel fin 1874 1⁄2 i')
        self.assertEqual(
            _lib.place_page_search_text('---\nid: x\n---\n# Fairview\n\n## History\n\nMill.\n'),
            '# Fairview\n\n## History\n\nMill.')


if __name__ == '__main__':
    unittest.main()
