"""
word_list.py - which files can hold what was typed, so that a search opens
only those (TOOLING §4a, `--text`).

What the owner gains: `fha find "Margaret Cole"` answers in seconds in an
archive of many thousand records. Opening every record, note, transcript and
page takes many minutes on a PC where a virus scanner looks at each file as
it is opened, and nearly none of them holds the name.

How. `.cache/word-list.sqlite` keeps, for each file a search reads, its size
and time and which pieces of three letters its words are made of: "Cole" is
`col` and `ole`. A file that holds "Cole" has both pieces, so a file without
one of them need not be opened. A file with both may still lack the name
("collar, whole"), so `fha find` opens it and looks, as it would with no list.
The list never answers a question itself. It only says which files cannot.

A new file, or one whose size or time has changed, is opened whatever is
typed, and the list is put right. The folders are listed at every search, so
a file saved a second ago is found. The size and time come from that listing
(`_lib.list_files`): asking the disk for each file by name would take longer
than the search itself.

The files are kept in batches of a thousand or so. A batch is a set of rows
in the table `pieces`, each holding some of its pieces with the numbers of the
files that have them, so a question reads two or three small rows of each
batch and never the whole list. Every row is closed with a checksum and says
which row it is. A row that is damaged, or not there, makes its whole batch
unknown: those files are opened, and listed again. So damage costs time and
never an answer.

The list is disposable like everything in `.cache/`. When it is missing,
locked or cannot be written, a search opens every file and answers the same.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import sqlite3
import sys
import unicodedata
import zlib
from collections import defaultdict
from collections.abc import Iterable, Iterator
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from _lib import (
    _PAGE_TEXT_CACHE_VERSION,
    EVENTS_DIR,
    TEXT_SEARCH_SUFFIXES,
    FileState,
    PageTextCache,
    _path_order,
    fold_typed,
    is_markup_text_file,
    is_place_page,
    list_files,
    place_page_search_text,
    read_searchable_text,
)

# ── CODE MAP ──────────────────────────────────────────────────────────────────
#    searched_folders   - the folders a text search reads, each with its files
#    searched_name      - the name a file has in the results and in the list
#    place_files, place_list_name, read_place_words
#                       - the same for the files in places/, and their words
#    WordList           - the kept list: look_through, may_hold, add, forget_gone, close
#    fill_word_list     - `fha index` lists the new and changed files
# ─────────────────────────────────────────────────────────────────────────────

# Bump when `fold_typed`, `place_page_search_text` or what is kept here
# changes, so that every file is listed afresh (tests/test_word_list.py fails
# until it is). A change to `read_searchable_text` bumps the version of the
# page cache, which counts here too, and so does another Python's idea of
# which letter has which accent.
_VERSION = 1
_LIST_VERSION = zlib.crc32(
    f'{_VERSION} {_PAGE_TEXT_CACHE_VERSION} {unicodedata.unidata_version}'.encode()) >> 1

_BATCH_PIECES = 2_000_000   # a batch is written when it holds this many: about 40 MB
_ROW_PIECES = 4096          # about how many of them one row holds
# `fha index` lists the files of small batches again, together, when many
# single edits have left more than this many of them.
_SMALL_BATCHES = 50
_SMALL_BATCH_ROWS = 16
# More files than this to open for the list, and the command says so first.
_MANY_FILES = 20


# ── The files a search reads ──────────────────────────────────────────────────

def _documents_folder(archive_root: Path, fha_config: dict) -> Path:
    # Through fha.yaml 'roots:', so documents on another drive are read.
    raw = ((fha_config or {}).get('roots') or {}).get('documents')
    return archive_root / str(raw) if raw else archive_root / 'documents'


def searched_folders(archive_root: Path, fha_config: dict, on_error=None):
    """Each folder a text search reads, as (folder, is it the documents
    folder, its files in order, each as its path and its size and time as
    listed). The paths are text. As Path objects they would take seven times
    the memory, and an archive of 100,000 sources has 400,000 files.

    The documents folder is read for every plain-text kind a source can hold
    (TEXT_SEARCH_SUFFIXES): transcripts, a family tree exported as a GEDCOM, a
    captured page's saved copy and a site's data. Without that, a name that is
    only in the tree export comes back "not found" with no hint that the tree
    was never read."""
    documents = _documents_folder(archive_root, fha_config)
    for folder, suffixes in (
        (archive_root / 'sources', ('.md',)),
        (archive_root / 'people', ('.md',)),
        (archive_root / EVENTS_DIR, ('.md',)),   # "Hartley-Cole wedding": FTS rejects the hyphen
        (archive_root / 'notes', ('.md',)),
        (documents, tuple(sorted(TEXT_SEARCH_SUFFIXES))),
    ):
        if folder.is_dir():
            # The documents folder without its `_set-aside/` folder (SPEC §12.1).
            listed = list_files(folder, suffixes, on_error, documents=folder == documents)
            yield folder, folder == documents, sorted(
                ((str(path), state) for path, state in listed),
                key=lambda file: _path_order(file[0]))


def _path_of(file: tuple[Path, FileState | None]) -> Path:
    return file[0]


def searched_name(path: str, archive_root: Path, in_documents: bool) -> str:
    """The name the results print, and the list keeps.

    For a record or note it is also the name notes_fts keys it by (this
    platform's slashes). A file of the documents folder has forward slashes,
    like a transcript hit, or its whole path when that folder is on another
    drive."""
    if not in_documents:
        return str(Path(path).relative_to(archive_root))
    try:
        return Path(path).relative_to(archive_root).as_posix()
    except ValueError:
        return path


def place_files(archive_root: Path) -> list[tuple[Path, FileState | None]]:
    """The files in places/ that may be a place's page, in order, each with
    its size and time as listed. A page sits directly in places/, never in a
    folder there."""
    places = archive_root / 'places'
    return sorted((file for file in list_files(places, ('.md',))
                   if file[0].parent == places and file[0].suffix), key=_path_of)


def place_list_name(path: Path) -> str:
    """The list's own name for a place's page: a documents folder that takes
    in places/ reads the same file another way."""
    return f'place page: {path.name}'


def read_place_words(path: Path, _state: FileState | None) -> str | None:
    """The owner's own words on a place's page, or None when the file is not
    one (a generated note, a file of his own). Raises OSError."""
    text = path.read_text(encoding='utf-8', errors='ignore')
    return place_page_search_text(text) if is_place_page(path, text) else None


# ── The list ──────────────────────────────────────────────────────────────────

# SQLite's own message about a damaged file can be one Python cannot read, and
# then the error is a UnicodeDecodeError.
_LIST_ERRORS = (sqlite3.Error, UnicodeDecodeError)
_HALF_LETTER = re.compile('[\ud800-\udfff]')


def _pieces(folded: str) -> set[str]:
    """Every three letters that stand together in a text `fold_typed` read."""
    if not folded.isascii():
        # Half of a letter, which a site's data can hold, cannot be saved.
        folded = _HALF_LETTER.sub('?', folded)
    return set(map(''.join, set(zip(folded, folded[1:], folded[2:]))))


def _row_of(piece: str, rows: int) -> int:
    return zlib.crc32(piece.encode()) % rows


def _seal(*values) -> int:
    return zlib.crc32(repr(values).encode())


class WordList:
    """The kept list. `typed` is what was typed as `fold_typed` reads it. With
    '' a search must open every file; None is for a command that only brings
    the list up to date, and opens no file already on it."""

    def __init__(self, archive_root: Path, typed: str | None) -> None:
        self.conn: sqlite3.Connection | None = None
        self._only_new = typed is None
        self._wanted = sorted(_pieces(typed or ''))
        # Batch → the numbers of its files that have every piece of what was
        # typed. Read at the first question; a damaged batch is not in it.
        self._holding: dict[int, set[int]] | None = None
        self._begun_again = False
        self._root = Path(archive_root)
        self._pages: PageTextCache | None = None   # opened on the first saved page
        self._forget_new()
        self._path = self._root / '.cache' / 'word-list.sqlite'
        try:
            self._path.parent.mkdir(exist_ok=True)
        except OSError:
            return
        self._open()

    def _forget_new(self) -> None:
        """No files wait to be written to the list."""
        self._new_files: list[tuple[str, int, int]] = []
        self._new_pieces: defaultdict[str, list[int]] = defaultdict(list)
        self._new_count = 0

    def _open(self) -> None:
        """Open the file, or make it. One that is damaged, or was made by
        another version of the tools, is deleted and begun again, once."""
        for _attempt in range(2):
            conn = None
            try:
                conn = sqlite3.connect(self._path, isolation_level=None)
                conn.text_factory = lambda raw: raw.decode('utf-8', errors='replace')
                version = conn.execute('PRAGMA user_version').fetchone()[0]
                if version not in (0, _LIST_VERSION):
                    raise sqlite3.DatabaseError('made by another version')
                if conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE type = 'table' "
                                "AND name IN ('files', 'batches', 'pieces')").fetchone()[0] < 3:
                    conn.executescript(f'''
                        BEGIN IMMEDIATE;
                        CREATE TABLE IF NOT EXISTS files (
                            name TEXT PRIMARY KEY, size INTEGER, mtime_ns INTEGER,
                            batch INTEGER, number INTEGER, seal INTEGER) WITHOUT ROWID;
                        CREATE INDEX IF NOT EXISTS files_batch ON files (batch);
                        CREATE TABLE IF NOT EXISTS batches (
                            batch INTEGER PRIMARY KEY, piece_rows INTEGER, file_count INTEGER);
                        CREATE TABLE IF NOT EXISTS pieces (
                            batch INTEGER, piece_row INTEGER, holders BLOB,
                            PRIMARY KEY (batch, piece_row));
                        PRAGMA user_version = {_LIST_VERSION};
                        COMMIT;''')
                self.conn = conn
                return
            except _LIST_ERRORS as e:
                if conn is not None:
                    conn.close()
                # Locked, read-only or not openable: leave it alone.
                if isinstance(e, sqlite3.OperationalError) or not self._delete():
                    return

    def _delete(self) -> bool:
        try:
            for name in (self._path.name, self._path.name + '-journal'):
                self._path.with_name(name).unlink(missing_ok=True)
        except OSError:
            return False   # another program has it open (Windows)
        return True

    def _failed(self, error: Exception) -> None:
        """Go on without the list when it is locked, read-only or the disk is
        full. A damaged one is deleted and begun again, once, since this search
        now opens every file anyway."""
        self._forget_new()
        self._holding = None
        self.conn.close()
        self.conn = None
        if not isinstance(error, sqlite3.OperationalError) and not self._begun_again:
            self._begun_again = True
            if self._delete():
                self._open()

    def look_through(self, files: Iterable[tuple[str | Path, str, FileState | None]], read
                     ) -> Iterator[tuple[Path, str, str]]:
        """Open those of `files`, each (path, its name in the list, its size
        and time), that can hold what was typed: yields (path, name, words).
        `read(path, state)` gives a file's words, or None when they are not for
        a search. New and changed files are listed on the way, and a long wait
        is announced on stderr, so that it does not look like a hang."""
        to_open = []
        for path, name, state in files:
            known = self.may_hold(name, state)
            if known is None or (known and not self._only_new):
                to_open.append((path, name, state, known))
        # A page the list knows can still be one whose text is not kept: the
        # list goes by its name in the archive and the page cache by its whole
        # path, so an archive that has moved has every page to read again.
        unread = sum(1 for path, _name, state, _known in to_open
                     if is_markup_text_file(path) and not self._page_cache().is_fresh(path, state))
        if unread > _MANY_FILES:
            print(f'Reading {unread} saved web pages for the first time; '
                  'later searches are fast.', file=sys.stderr, flush=True)
        new = sum(1 for path, _name, _state, known in to_open
                  if known is None and not is_markup_text_file(path))
        if self.conn is not None and new > _MANY_FILES:
            print(f'Reading {new} new or changed files; '
                  'later searches are fast.', file=sys.stderr, flush=True)
        for path, name, state, known in to_open:
            try:
                words = read(Path(path), state)
            except OSError:
                continue
            if known is None:
                self.add(name, state, words or '')   # `state` is from before the reading
            if words is not None:
                yield Path(path), name, words

    def may_hold(self, name: str, state: FileState | None) -> bool | None:
        """Can the file hold what was typed? None when the list does not know
        the file as it is now (`state`: its size and time), so it must be
        opened, and then listed (`add`)."""
        if self.conn is None or state is None:
            return None
        try:
            if self._holding is None:
                self._holding = self._read_holding()
            row = self.conn.execute(
                'SELECT size, mtime_ns, batch, number, seal FROM files WHERE name = ?',
                (name,)).fetchone()
        except _LIST_ERRORS as e:
            self._failed(e)
            return None
        except UnicodeEncodeError:
            return None   # a file name that is not text cannot be kept
        if (row is None or row[:2] != state or row[4] != _seal(name, *row[:4])
                or row[2] not in self._holding):
            return None
        return not self._wanted or row[3] in self._holding[row[2]]

    def _read_holding(self) -> dict[int, set[int]]:
        holding = {}
        for batch, rows in self.conn.execute('SELECT batch, piece_rows FROM batches').fetchall():
            try:
                holding[batch] = self._holders(batch, rows)
            except _LIST_ERRORS:
                raise
            except Exception:
                pass   # a damaged row, in whatever way: these files are opened
        return holding

    def _holders(self, batch: int, rows: int) -> set[int]:
        """The numbers of the files of one batch that have every piece typed."""
        found: set[int] | None = None
        for piece in self._wanted:
            row = _row_of(piece, rows)
            packed, = self.conn.execute(
                'SELECT holders FROM pieces WHERE batch = ? AND piece_row = ?', (batch, row)).fetchone()
            *which, holders = json.loads(zlib.decompress(packed))   # zlib checks its checksum
            if which != [batch, rows, row]:
                raise ValueError('another row')
            numbers, last = set(), 0
            for step in holders.get(piece, ()):
                last += step
                numbers.add(last)
            found = numbers if found is None else found & numbers
            if not found:
                break
        return found or set()

    def read_words(self, path: Path, state: FileState | None) -> str:
        """A file's words. Raises OSError.

        A saved page is read by what it shows and a site's data by its values
        (_lib.read_searchable_text), so a search never matches a tag, a script
        or a field name. A page's text comes from the page cache, so it is
        parsed once, not every search."""
        if not is_markup_text_file(path):
            return read_searchable_text(path)
        return self._page_cache().text(path, state)

    def _page_cache(self) -> PageTextCache:
        if self._pages is None:
            self._pages = PageTextCache(self._root)
        return self._pages

    def add(self, name: str, state: FileState | None, text: str) -> None:
        """List a file by its words. `state` is from before it was read, so that
        a file saved in between counts as changed."""
        if self.conn is None or state is None:
            return
        try:
            name.encode()
        except UnicodeEncodeError:
            return
        number = len(self._new_files)
        self._new_files.append((name, *state))
        pieces = _pieces(fold_typed(text))
        for piece in pieces:
            self._new_pieces[piece].append(number)
        self._new_count += len(pieces)
        if self._new_count >= _BATCH_PIECES:
            self._write()

    def _write(self) -> None:
        """Write the files added so far, as one batch."""
        if self.conn is None or not self._new_files:
            return
        # Never a number used before: a row left from an older batch must not
        # pass for one of this batch.
        batch = secrets.randbits(62)
        rows = max(1, self._new_count // _ROW_PIECES)
        holders: list[dict[str, list[int]]] = [{} for _ in range(rows)]
        for piece, numbers in self._new_pieces.items():
            # Each number as the step from the one before: far smaller, packed.
            holders[_row_of(piece, rows)][piece] = [
                n - before for before, n in zip([0, *numbers], numbers)]
        packed = ((batch, row, zlib.compress(json.dumps(
            [batch, rows, row, some], separators=(',', ':')).encode(), 6))
            for row, some in enumerate(holders))
        files = ((*file, batch, number, _seal(*file, batch, number))
                 for number, file in enumerate(self._new_files))
        try:
            self.conn.execute('BEGIN IMMEDIATE')
            self.conn.executemany('INSERT INTO pieces VALUES (?, ?, ?)', packed)
            self.conn.executemany('INSERT OR REPLACE INTO files VALUES (?, ?, ?, ?, ?, ?)', files)
            self.conn.execute('INSERT INTO batches VALUES (?, ?, ?)',
                              (batch, rows, len(self._new_files)))
            self._drop_empty_batches()
            self.conn.execute('COMMIT')
        except _LIST_ERRORS as e:
            self._failed(e)   # closing takes back what was half written
        self._forget_new()

    def _drop_empty_batches(self) -> None:
        for table in ('pieces', 'batches'):
            self.conn.execute(f'''DELETE FROM {table} WHERE batch IN (
                SELECT batch FROM batches b WHERE NOT EXISTS (
                    SELECT 1 FROM files f WHERE f.batch = b.batch))''')

    def forget_gone(self, there: set[str]) -> None:
        """Drop the files that are no longer on the disk, and those of batches
        that make every search slower: a great many small ones, or a batch
        most of whose files have changed since. The caller lists the files that
        are still there again, together. `there` holds the names the folders
        gave. The disk is asked about the others only: a file in a folder that
        would not open is not gone."""
        if self.conn is None:
            return
        try:
            gone = [(name,) for name, in self.conn.execute('SELECT name FROM files')
                    if name not in there and not os.path.lexists(
                        self._root / str(name).replace('place page: ', 'places/'))]
            self.conn.execute('BEGIN IMMEDIATE')
            self.conn.executemany('DELETE FROM files WHERE name = ?', gone)
            self.conn.execute('''DELETE FROM files WHERE batch IN (
                SELECT batch FROM batches b WHERE 2 * (
                    SELECT COUNT(*) FROM files f WHERE f.batch = b.batch) < file_count)''')
            small = f'SELECT batch FROM batches WHERE piece_rows < {_SMALL_BATCH_ROWS}'
            if len(self.conn.execute(small).fetchall()) > _SMALL_BATCHES:
                self.conn.execute(f'DELETE FROM files WHERE batch IN ({small})')
            self._drop_empty_batches()
            self.conn.execute('COMMIT')
        except _LIST_ERRORS as e:
            self._failed(e)

    def close(self) -> None:
        self._write()
        if self._pages is not None:
            self._pages.close()
            self._pages = None
        if self.conn is not None:
            self.conn.close()
            self.conn = None


def fill_word_list(archive_root: Path, fha_config: dict) -> None:
    """List every new or changed file, for `fha index`, so that the first
    search afterwards is as fast as the next.

    Never a failure: a file that cannot be read is left to the search, and so
    is everything when `.cache/` cannot be written. Files that are gone are
    dropped, unless the documents folder is not there: when its drive is not
    connected, its files are not gone."""
    archive_root = Path(archive_root)
    words = WordList(archive_root, None)
    if words.conn is None:
        return

    def leaving_errors(read):
        def read_or_leave(path: Path, state: FileState | None) -> str | None:
            try:
                return read(path, state)
            except Exception as e:   # the search meets the same file, and answers for it
                raise OSError(str(e)) from e
        return read_or_leave

    try:
        # The folders are listed once, for what is gone and for what is new.
        groups = [([(p, searched_name(p, archive_root, in_documents), state) for p, state in files],
                   words.read_words)
                  for _folder, in_documents, files in searched_folders(archive_root, fha_config)]
        groups.append(([(p, place_list_name(p), state) for p, state in place_files(archive_root)],
                       read_place_words))
        if _documents_folder(archive_root, fha_config).is_dir():
            words.forget_gone({name for files, _read in groups for _p, name, _state in files})
        for files, read in groups:
            for _file in words.look_through(files, leaving_errors(read)):
                pass
    finally:
        words.close()
