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
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import _lib  # noqa: E402
import index  # noqa: E402
import doctor  # noqa: E402
import last_check  # noqa: E402
import lint  # noqa: E402
import made_up_archive  # noqa: E402
import report  # noqa: E402
from _lib import index_manifest_path, load_fha_yaml  # noqa: E402
from index_equivalence import (  # noqa: E402
    assert_matches_full_rebuild, index_differences, index_table_rows,
)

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
        conn = sqlite3.connect(self.root / '.cache' / 'index.sqlite')
        try:
            return conn.execute(sql, values).fetchall()
        finally:
            conn.close()

    def rebuilt(self, days_ago: float) -> None:
        """Say in the index that its last full rebuild was so long ago."""
        conn = sqlite3.connect(self.root / '.cache' / 'index.sqlite')
        with conn:
            conn.execute('INSERT OR REPLACE INTO meta(key, value) VALUES (?,?)',
                         (_lib.INDEX_REBUILT_KEY, repr(time.time() - days_ago * DAY)))
        conn.close()

    def living(self, pid: str = THOMAS) -> str:
        return self.ask('SELECT living FROM persons WHERE id=?', pid)[0][0]

    def catch_up(self, *more: str) -> tuple[int, str]:
        """`fha index --catch-up`, as the nightly job runs it: exit code and text."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = index._standalone_main(['--catch-up', '--no-wait', '--root', str(self.root), *more])
        return code, out.getvalue()


@contextlib.contextmanager
def shut_folder(folder: Path):
    """Nobody may look into this folder, nor ask for a file in it (the tests
    can run as an administrator, whom no right on the disk would stop)."""
    real = {'os.scandir': os.scandir, 'os.stat': os.stat, 'os.lstat': os.lstat,
            'builtins.open': open, 'io.open': io.open}

    def refusing(name, itself):
        def call(path='.', *args, **kwargs):
            if isinstance(path, (str, os.PathLike)):
                asked = Path(path)
                if folder in asked.parents or (itself and asked == folder):
                    raise PermissionError(13, 'Permission denied', os.fspath(path))
            return real[name](path, *args, **kwargs)
        return call
    with contextlib.ExitStack() as patches:
        for name in real:
            patches.enter_context(mock.patch(name, refusing(name, name == 'os.scandir')))
        # What the interpreter asks of the disk by itself (3.12 and later).
        exists = os.path.exists
        patches.enter_context(mock.patch(
            'os.path.exists', lambda path: folder not in Path(path).parents and exists(path)))
        yield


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


DAY = 86400
LOOKED = 'Transcripts and attached files were last looked through'


class DocumentLookTests(ArchiveCase):
    """The nightly job looks through the document folders, and `fha report`
    leaves them alone for two days."""

    def refresh(self, **how):
        return quietly(index.refresh_index, self.root, self.config, **how)

    def correct_transcript(self, words: str = 'Larkspur Road') -> None:
        path = self.root / CENSUS_TEXT
        path.write_bytes(path.read_bytes() + f'\nMarginal note: {words}.\n'.encode('utf-8'))

    def found(self, word: str) -> int:
        return self.ask('SELECT COUNT(*) FROM transcripts_fts WHERE transcripts_fts MATCH ?',
                        word)[0][0]

    def set_look(self, days_ago: float) -> None:
        _lib.note_index_rounds(self.root, documents=time.time() - days_ago * DAY)

    def looked(self) -> float | None:
        return _lib.index_rounds(self.root).get('documents')

    def test_the_nightly_job_reads_what_changed_in_the_document_folders(self) -> None:
        self.correct_transcript()
        (self.root / 'documents' / 'a-note-on-the-farm.md').write_text(
            f'Thomas [[{THOMAS}]] bought it.\n', encoding='utf-8')
        before = time.time()
        code, text = self.catch_up()
        self.assertEqual(code, 0, text)
        self.assertIn('Index updated: re-read 2 file(s).', text)
        self.assertEqual(self.found('Larkspur'), 1)
        self.assertGreaterEqual(self.looked(), before)
        assert_matches_full_rebuild(self, self.root)

    def test_a_document_that_went_and_came_back(self) -> None:
        path = self.root / CENSUS_TEXT
        text = path.read_bytes()
        path.unlink()
        self.catch_up()
        assert_matches_full_rebuild(self, self.root)
        path.write_bytes(text)
        self.catch_up()
        assert_matches_full_rebuild(self, self.root)

    def test_nothing_changed(self) -> None:
        _code, text = self.catch_up()
        self.assertEqual(text.splitlines()[0], 'Nothing has changed since the last update, in the '
                                               'records or in the document folders.')

    def test_a_dry_run_names_what_changed_and_notes_nothing(self) -> None:
        self.correct_transcript()
        self.edit('START_HERE.md', '\n', f'\n[[{THOMAS}]]\n')
        kept = {p.name: p.read_bytes() for p in (self.root / '.cache').iterdir()}
        _code, text = self.catch_up('--dry-run')
        self.assertIn(f'{CENSUS}: it, or a file attached to it, changed since the last look', text)
        self.assertIn('START_HERE.md: added, edited or deleted since the last look', text)
        self.assertRegex(text, r'Would also read \d+ record file\(s\) that have not changed again')
        self.assertEqual({p.name: p.read_bytes() for p in (self.root / '.cache').iterdir()}, kept)

    def test_the_report_leaves_the_documents_until_the_look_is_two_days_old(self) -> None:
        self.catch_up()
        self.correct_transcript()
        for days, read in ((0, 0), (1.9, 0), (2.1, 1)):
            with self.subTest(days=days):
                self.set_look(days)
                result = self.refresh()
                self.assertEqual(self.found('Larkspur'), read)
                self.assertEqual(result.data['documents_seen'] is None, bool(read))
        assert_matches_full_rebuild(self, self.root)

    def test_a_look_in_the_future_does_not_count(self) -> None:
        # The clock was wrong that night and has been set right since.
        self.set_look(-3)
        self.correct_transcript()
        self.refresh()
        self.assertEqual(self.found('Larkspur'), 1)

    def test_without_a_nightly_job_the_report_looks_each_time(self) -> None:
        for word in ('Larkspur', 'Quillfeather'):
            self.correct_transcript(word)
            self.assertIsNone(self.refresh().data.get('documents_seen'))
            self.assertEqual(self.found(word), 1)
        self.assertIsNone(self.looked())

    def test_what_the_report_left_alone_is_found_the_next_night(self) -> None:
        self.catch_up()
        note = self.root / 'documents' / 'a-note-on-the-farm.md'
        note.write_text(f'Thomas [[{THOMAS}]] bought it.\n', encoding='utf-8')
        self.correct_transcript()
        self.edit(THOMAS_FILE, 'living: false', 'living: true')
        self.refresh()
        self.assertEqual((self.living(), self.found('Larkspur')), ('true', 0))
        self.catch_up()
        self.assertEqual(self.found('Larkspur'), 1)
        assert_matches_full_rebuild(self, self.root)

    def test_a_record_that_changed_is_read_with_its_files(self) -> None:
        # A file attached by a command, and one by hand with its record edited.
        self.catch_up()
        self.correct_transcript()
        self.edit(CENSUS, '\n## Claims', '\nOne more line.\n\n## Claims')
        self.refresh()
        self.assertEqual(self.found('Larkspur'), 1)
        assert_matches_full_rebuild(self, self.root)

    def test_a_round_stopped_half_way_leaves_no_note(self) -> None:
        self.set_look(1)          # nor that of the night before
        self.correct_transcript()
        for where in ('_index_events', '_write_refresh_inputs'):
            with self.subTest(where), mock.patch.object(index, where, side_effect=KeyboardInterrupt):
                with self.assertRaises(KeyboardInterrupt):
                    self.catch_up()
                self.assertIsNone(self.looked())
        self.refresh()
        self.assertEqual(self.found('Larkspur'), 1)
        assert_matches_full_rebuild(self, self.root)

    def test_a_drive_that_is_away_at_night_is_not_a_look(self) -> None:
        documents = self.root / 'documents'
        documents.rename(self.root / 'away')
        self.catch_up()
        self.assertIsNone(self.looked())
        (self.root / 'away').rename(documents)
        self.refresh()
        assert_matches_full_rebuild(self, self.root)

    def test_the_time_noted_is_from_before_the_look(self) -> None:
        # A file saved while the look runs may have been passed already.
        real, seen = index._refresh_plan, []

        def plan(*args, **kwargs):
            seen.append(time.time())
            return real(*args, **kwargs)
        with mock.patch.object(index, '_refresh_plan', plan):
            self.catch_up()
        self.assertLessEqual(self.looked(), seen[0])

    def test_changes_made_during_the_round_are_read_afterwards(self) -> None:
        # A claim accepted, and a transcript corrected, just after they were read.
        real = index._index_events

        def meanwhile(*args, **kwargs):
            if not done:
                done.append(True)
                self.edit(CENSUS, 'status: accepted', 'status: disputed')
                self.correct_transcript('Quillfeather')
            return real(*args, **kwargs)
        done: list = []
        self.correct_transcript()
        with mock.patch.object(index, '_index_events', meanwhile):
            self.catch_up()
        self.assertTrue(done)
        self.assertTrue(_lib.record_manifest_is_stale(self.root))
        self.refresh()
        assert_matches_full_rebuild(self, self.root)

    def test_a_round_that_rebuilds_everything_is_a_look_too(self) -> None:
        conn = sqlite3.connect(self.root / '.cache' / 'index.sqlite')
        with conn:
            conn.execute("UPDATE meta SET value='older tools' WHERE key='tools_fingerprint'")
        conn.close()
        self.catch_up()
        self.assertIsNotNone(self.looked())
        _lib.pending_rebuild_add(self.root, 'index', [('people/x.md', 'duplicate')])
        self.set_look(5)
        _code, text = self.catch_up()
        self.assertIn('Rebuilt the whole index', text)
        self.assertLess(time.time() - self.looked(), DAY)

    def test_the_report_says_when_the_documents_were_looked_through(self) -> None:
        self.assertNotIn(LOOKED, quietly(report.run_report, self.root, self.config)['markdown'])
        self.catch_up()
        lines = quietly(report.run_report, self.root, self.config)['markdown'].splitlines()
        when = last_check.when_text(self.looked())
        self.assertEqual([line for line in lines if LOOKED in line],
                         [f'{LOOKED} {when}. To look again now: `fha report --live`.'])
        self.correct_transcript()
        live = quietly(report.run_report, self.root, self.config, live=True)
        self.assertNotIn(LOOKED, live['markdown'])
        self.assertEqual(self.found('Larkspur'), 1)


class OutOfReachTests(ArchiveCase):
    """The documents are on another drive, and it is not there at night."""

    PLACE = '{} could not be reached'
    WORD = 'Fairview'

    def setUp(self) -> None:
        super().setUp()
        self.drive = self.root.parent / 'drive'
        (self.root / 'documents').rename(self.drive)
        self.point('documents', self.drive)
        quietly(index.build_index, self.root, self.config)
        self.catch_up()
        self.before = self.rows()
        self.assertGreater(self.found(self.WORD), 0)

    def point(self, alias: str, folder: Path) -> None:
        self.edit('fha.yaml', f'\n  {alias}: {alias}\n', f'\n  {alias}: {folder.as_posix()}\n')
        self.config = load_fha_yaml(self.root)

    def unplug(self) -> None:
        self.drive.rename(self.drive.with_name('unplugged'))

    def plug_in(self) -> None:
        self.drive.with_name('unplugged').rename(self.drive)

    def rows(self) -> dict:
        return index_table_rows(self.root / '.cache' / 'index.sqlite')

    def found(self, word: str) -> int:
        return self.ask('SELECT COUNT(*) FROM transcripts_fts WHERE transcripts_fts MATCH ?',
                        word)[0][0]

    def looked(self) -> float | None:
        return _lib.index_rounds(self.root).get('documents')

    def report(self, **how) -> str:
        return quietly(report.run_report, self.root, self.config, **how)['markdown']

    def assert_away(self, code: int, text: str, name: str) -> None:
        lines = [line for line in text.splitlines() if 'Could not be reached' in line]
        self.assertEqual(len(lines), 1, text)
        self.assertIn(name, lines[0])
        self.assertIn('The index keeps what it had from there.', lines[0])
        self.assertEqual(code, 1)
        self.assertNotIn('document folders.', text)
        self.assertIsNone(self.looked())

    def test_the_index_keeps_what_it_had(self) -> None:
        self.unplug()
        self.edit(THOMAS_FILE, 'living: false', 'living: true')
        for _night in range(2):
            code, text = self.catch_up()
            self.assert_away(code, text, self.drive.as_posix())
        self.assertIn('Nothing has changed since the last update in what could be reached.', text)
        self.assertEqual(self.living(), 'true')
        after = self.rows()
        for table in ('source_files', 'transcripts_fts'):
            self.assertEqual(after[table], self.before[table])
        self.plug_in()
        self.report()
        assert_matches_full_rebuild(self, self.root)

    def test_a_drive_that_is_away_is_asked_for_once(self) -> None:
        # Each file on a network drive that is away can take seconds to fail.
        self.unplug()
        asked = []

        def noting(real):
            def call(path='.', *args, **kwargs):
                if isinstance(path, (str, os.PathLike)) and self.drive in Path(path).parents:
                    asked.append(path)
                return real(path, *args, **kwargs)
            return call
        with mock.patch('os.stat', noting(os.stat)), mock.patch('os.scandir', noting(os.scandir)):
            quietly(index._catch_up, self.root, self.config)
        self.assertEqual(asked, [])

    def test_a_drive_that_leaves_an_empty_folder(self) -> None:
        self.unplug()
        self.drive.mkdir()
        self.assert_away(*self.catch_up(), self.drive.as_posix())
        self.assertEqual(self.rows()['transcripts_fts'], self.before['transcripts_fts'])

    def test_a_drive_that_leaves_a_folder_with_system_files(self) -> None:
        self.unplug()
        self.drive.mkdir()
        for name in ('desktop.ini', 'Thumbs.db', '.DS_Store'):
            (self.drive / name).write_bytes(b'written by the computer itself')
        self.assert_away(*self.catch_up(), self.drive.as_posix())
        after = self.rows()
        for table in ('source_files', 'transcripts_fts'):
            self.assertEqual(after[table], self.before[table])

    def test_a_drive_pulled_out_during_the_look(self) -> None:
        real = index._refresh_plan

        def plan(*args, **kwargs):
            self.unplug()
            return real(*args, **kwargs)
        with mock.patch.object(index, '_refresh_plan', plan):
            self.assert_away(*self.catch_up(), self.drive.as_posix())
        self.assertEqual(self.rows()['transcripts_fts'], self.before['transcripts_fts'])

    def test_a_folder_that_will_not_open(self) -> None:
        # Its files cannot be asked for either, whether it is the whole folder
        # of documents or one inside it.
        for shut, name in ((self.drive, self.drive.as_posix()),
                           (self.drive / 'census', 'census')):
            with self.subTest(name), shut_folder(shut):
                self.edit(CENSUS, '\n## Claims', '\nOne more line.\n\n## Claims')
                # No other record is read again only because its files are hidden.
                code, text = self.catch_up()
                self.assert_away(code, text, name)
                self.assertIn('Index updated: re-read 1 file(s).', text)
                self.assertIn('Nothing has changed since the last update', self.catch_up()[1])
                after = self.rows()
                for table in ('source_files', 'transcripts_fts'):
                    self.assertEqual(after[table], self.before[table])
        self.report()
        assert_matches_full_rebuild(self, self.root)

    def test_a_note_in_a_documents_folder_that_will_not_open(self) -> None:
        # The archive's own documents folder, where notes with links are read too.
        self.edit('fha.yaml', self.drive.as_posix(), 'documents')
        self.config = load_fha_yaml(self.root)
        self.drive.rename(self.root / 'documents')
        own = self.root / 'documents' / 'farm'
        own.mkdir()
        (own / 'a-note.md').write_text(f'Thomas [[{THOMAS}]] bought it.\n', encoding='utf-8')
        self.catch_up()
        before = self.rows()['citations']
        self.assertTrue(any('a-note.md' in str(row) for row in before))
        with shut_folder(own):
            self.assert_away(*self.catch_up(), 'documents/farm')
            self.assertEqual(self.rows()['citations'], before)
        self.report()
        assert_matches_full_rebuild(self, self.root)

    def test_a_transcript_that_is_listed_and_does_not_open(self) -> None:
        # A cloud folder shows a file it has not fetched yet.
        path = self.drive / Path(CENSUS_TEXT).relative_to('documents')
        real = open

        def opening(file, *args, **kwargs):
            if isinstance(file, (str, os.PathLike)) and Path(file) == path:
                raise OSError(5, 'The cloud file provider is not running', str(file))
            return real(file, *args, **kwargs)
        path.write_bytes(path.read_bytes() + b'\nLarkspur\n')     # corrected elsewhere
        with mock.patch('builtins.open', opening), mock.patch('io.open', opening):
            self.assert_away(*self.catch_up(), CENSUS_TEXT)
        self.assertEqual(self.rows()['transcripts_fts'], self.before['transcripts_fts'])
        self.report()
        self.assertEqual(self.found('Larkspur'), 1)
        assert_matches_full_rebuild(self, self.root)

    def test_a_record_edited_by_a_command_meanwhile(self) -> None:
        self.unplug()
        self.edit(CENSUS, '\n## Claims', '\nOne more line.\n\n## Claims')
        quietly(index.update_index, self.root, self.config, changed=True)
        after = self.rows()
        for table in ('source_files', 'transcripts_fts'):
            self.assertEqual(after[table], self.before[table])
        self.assertIsNotNone(self.looked())       # nothing was lost, so last night still counts
        self.plug_in()
        assert_matches_full_rebuild(self, self.root)

    def test_a_file_added_to_a_record_meanwhile_comes_in_by_itself(self) -> None:
        self.unplug()
        entry = CENSUS_TEXT.replace('1880-census', '1880-second-page')
        self.edit(CENSUS, 'files:\n', f'files:\n  - file: {entry}\n    role: transcript\n')
        quietly(index.update_index, self.root, self.config, changed=True)
        self.assertIsNone(self.looked())
        self.plug_in()
        (self.drive / Path(entry).relative_to('documents')).write_text('Larkspur\n', encoding='utf-8')
        self.report()
        self.assertEqual(self.found('Larkspur'), 1)
        assert_matches_full_rebuild(self, self.root)

    def test_a_deleted_file_is_still_taken_out(self) -> None:
        (self.drive / Path(CENSUS_TEXT).relative_to('documents')).unlink()
        code, text = self.catch_up()
        self.assertEqual(code, 0, text)
        self.assertIsNotNone(self.looked())
        assert_matches_full_rebuild(self, self.root)

    def test_a_full_rebuild_without_the_drive_is_put_right_by_the_report(self) -> None:
        self.unplug()
        quietly(index.build_index, self.root, self.config)
        self.assertIsNone(self.looked())
        self.assertEqual(self.found(self.WORD), 0)
        self.plug_in()
        self.report()
        self.assertGreater(self.found(self.WORD), 0)
        assert_matches_full_rebuild(self, self.root)

    def test_a_folder_he_emptied_himself(self) -> None:
        said = f'Or, if you emptied documents ({self.drive.as_posix()}) yourself, put a file in there'
        self.unplug()
        self.assertNotIn('emptied', self.catch_up()[1])      # it is not there at all
        self.drive.mkdir()
        self.assertIn(said, self.catch_up()[1])
        self.assertIn(said, self.fha_index()[1])
        (self.drive / 'emptied.txt').write_text('Moved to the attic.\n', encoding='utf-8')
        self.assertNotIn('Could not be reached', self.report())
        code, text = self.catch_up()
        self.assertEqual(code, 0, text)
        self.assertEqual(self.found(self.WORD), 0)
        assert_matches_full_rebuild(self, self.root)

    def test_after_one_night_without_the_drive_catch_up_finishes_the_look(self) -> None:
        # What docs/TROUBLESHOOTING.md says of a report that is slow again.
        self.unplug()
        self.catch_up()
        self.plug_in()
        said = 'The daily look through the document folders last finished'
        text = self.report()
        self.assertIn(said, text)
        self.assertIn('`fha index --catch-up` finishes the look now', text)
        code, text = self.catch_up()
        self.assertEqual(code, 0, text)
        self.assertNotIn(said, self.report())

    LOST = 'The index has nothing from there now, so search does not find it.'

    def fha_index(self, *more: str) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = index._standalone_main(['--root', str(self.root), *more])
        return code, out.getvalue()

    def test_a_full_index_without_the_drive_says_so(self) -> None:
        self.assertNotIn('Could not be reached', self.fha_index()[1])
        self.unplug()
        code, text = self.fha_index()
        self.assertEqual(code, 1)
        self.assertIn('Index rebuilt', text)
        self.assertIn(f'documents ({self.drive.as_posix()}). {self.LOST}', text)

    def test_a_folder_that_no_record_uses_is_never_asked_for(self) -> None:
        never = self.root.parent / 'never'
        self.edit('fha.yaml', '\n  photos: photos\n', f'\n  photos: photos\n  films: {never.as_posix()}\n')
        self.config = load_fha_yaml(self.root)
        for look in (self.fha_index, self.catch_up):
            code, text = look()
            self.assertEqual(code, 0, text)
            self.assertNotIn('Could not be reached', text)
        self.assertIsNotNone(self.looked())       # the look counts without it
        for live in (False, True):
            self.assertNotIn('Could not be reached', self.report(live=live))
        self.assertIsNotNone(self.looked())
        # Until a record lists a file in it.
        self.edit(CENSUS, '\nfiles:\n', '\nfiles:\n  - file: films/wedding.mp4\n    role: original\n')
        for text in (self.report(live=True), self.catch_up()[1]):
            self.assertIn(f'films ({never.as_posix()})', text)
        self.assertIsNone(self.looked())

    def test_an_unused_folder_with_a_note_that_links_is_still_asked_for(self) -> None:
        note = self.root / 'films/plan.md'
        note.parent.mkdir()
        note.write_text(f'Film the house of [[{THOMAS}]].\n', encoding='utf-8')
        self.edit('fha.yaml', '\n  photos: photos\n', '\n  photos: photos\n  films: films\n')
        self.config = load_fha_yaml(self.root)
        self.fha_index()
        note.parent.rename(self.root.parent / 'films')
        self.assertIn('films', self.catch_up()[1])
        self.assertEqual(self.ask("SELECT COUNT(*) FROM citations WHERE path LIKE 'films%'")[0][0], 1)

    def test_nothing_is_kept_after_a_full_index_without_the_drive(self) -> None:
        self.unplug()
        self.fha_index()
        self.assertEqual(self.found(self.WORD), 0)
        for text in (self.catch_up('--dry-run')[1], self.catch_up()[1], self.report()):
            self.assertIn(self.LOST, text)
            self.assertNotIn('The index keeps', text)

    def test_nothing_is_kept_under_a_wrong_path_in_fha_yaml(self) -> None:
        self.edit('fha.yaml', self.drive.as_posix(), self.drive.with_name('drvie').as_posix())
        self.config = load_fha_yaml(self.root)
        for text in (self.catch_up()[1], self.report()):
            self.assertIn(self.LOST, text)
            self.assertNotIn('The index keeps', text)
        self.assertEqual(self.found(self.WORD), 0)

    def test_one_drive_is_kept_and_another_is_not(self) -> None:
        never = self.root.parent / 'never'
        self.point('photos', never)
        self.fha_index()
        self.unplug()
        _code, text = self.catch_up()
        self.assertIn(f'The index keeps what it had from documents ({self.drive.as_posix()}). It has '
                      f'nothing from photos ({never.as_posix()}) now, so search does not find that.', text)

    def test_a_transcript_that_never_opened_is_not_called_kept(self) -> None:
        path = self.drive / Path(CENSUS_TEXT).relative_to('documents')
        real = open

        def opening(file, *args, **kwargs):
            if isinstance(file, (str, os.PathLike)) and Path(file) == path:
                raise OSError(5, 'The cloud file provider is not running', str(file))
            return real(file, *args, **kwargs)
        with mock.patch('builtins.open', opening), mock.patch('io.open', opening):
            code, text = self.fha_index()
        self.assertEqual(code, 1)
        self.assertIn(f'{CENSUS_TEXT}. {self.LOST}', text)

    def test_a_rebuild_over_an_empty_mount_folder(self) -> None:
        self.unplug()
        self.drive.mkdir()
        quietly(index.build_index, self.root, self.config)
        self.assertIsNone(self.looked())
        self.assertIn(self.drive.as_posix(), self.catch_up()[1])
        self.assertIsNone(self.looked())        # nor does the next night take it for a look
        self.drive.rmdir()
        self.plug_in()
        self.report()
        assert_matches_full_rebuild(self, self.root)

    def test_the_nightly_rebuild_waits_for_the_drive(self) -> None:
        _lib.pending_rebuild_add(self.root, 'index', [('people/x.md', 'duplicate')])
        self.unplug()
        code, text = self.catch_up()
        self.assertIn('A full rebuild of the index is waiting', text)
        self.assertNotIn('Rebuilt the whole index', text)
        self.assertEqual(code, 1)
        self.assertEqual(self.rows()['transcripts_fts'], self.before['transcripts_fts'])
        self.plug_in()
        self.assertIn('Rebuilt the whole index', self.catch_up()[1])
        self.assertIsNotNone(self.looked())

    def test_a_drive_that_was_never_there_holds_no_rebuild_up(self) -> None:
        self.point('photos', self.root.parent / 'never')
        quietly(index.build_index, self.root, self.config)
        _lib.pending_rebuild_add(self.root, 'index', [('people/x.md', 'duplicate')])
        code, text = self.catch_up()
        self.assertIn('Rebuilt the whole index', text)
        self.assertIn((self.root.parent / 'never').as_posix(), text)
        self.assertEqual(code, 1)

    def test_an_unopened_record_folder_holds_the_rebuild_up(self) -> None:
        folder = (self.root / THOMAS_FILE).parent
        with shut_folder(folder):
            for _night in range(3):
                _code, text = self.catch_up()
                self.assertEqual(self.living(), 'false')
        self.assertIn('A full rebuild of the index is waiting', text)

    def test_the_report_names_what_it_could_not_reach(self) -> None:
        self.assertNotIn('Could not be reached', self.report())
        self.unplug()
        text = self.report(live=True)
        self.assertIn(f'Could not be reached, and so not looked through: documents '
                      f'({self.drive.as_posix()}).', text)
        self.assertIsNone(self.looked())
        self.assertEqual(self.rows()['transcripts_fts'], self.before['transcripts_fts'])

    def test_a_dry_run_names_it_and_changes_nothing(self) -> None:
        self.unplug()
        kept = {p.name: p.read_bytes() for p in (self.root / '.cache').iterdir()}
        _code, text = self.catch_up('--dry-run')
        self.assertIn('Could not be reached', text)
        self.assertEqual({p.name: p.read_bytes() for p in (self.root / '.cache').iterdir()}, kept)


class StoppedJobTests(ArchiveCase):
    """The nightly job has stopped, or never gets to the end of a look."""

    SAID = 'The daily look through the document folders last finished'

    def report(self, **how) -> str:
        return quietly(report.run_report, self.root, self.config, **how)['markdown']

    def test_the_report_says_when_the_job_last_finished(self) -> None:
        self.assertNotIn(self.SAID, self.report())      # it was never set up
        self.catch_up()
        self.assertNotIn(self.SAID, self.report())
        then = time.time() - 40 * DAY
        _lib.note_index_rounds(self.root, documents=then)
        lines = [line for line in self.report().splitlines() if self.SAID in line]
        self.assertEqual(len(lines), 1)
        self.assertIn(f'{self.SAID} {last_check.when_text(then)}, ', lines[0])
        self.assertNotIn(self.SAID, self.report(live=True))
        self.catch_up()
        self.assertNotIn(self.SAID, self.report())

    def test_a_job_that_a_missing_drive_stops_each_night(self) -> None:
        self.catch_up()
        then = time.time() - 40 * DAY
        _lib.note_index_rounds(self.root, documents=then)
        away = self.root.parent / 'never'
        self.edit('fha.yaml', '\n  photos: photos\n', f'\n  photos: {away.as_posix()}\n')
        self.config = load_fha_yaml(self.root)
        for _night in range(2):
            _code, text = self.catch_up()
        self.assertIn(f'photos ({away.as_posix()})', text)
        self.assertNotIn('document folders.', text)
        self.assertIn(f'{self.SAID} {last_check.when_text(then)}, ', self.report())


class RebuildReminderTests(ArchiveCase):
    """One line when the last full rebuild of the index is long ago."""

    WORDS = 'The index was last rebuilt in full'

    def lines(self) -> list[tuple[str, int]]:
        """(the line, its place from the end) in the report, and in doctor."""
        out = []
        for text in (quietly(report.run_report, self.root, self.config)['markdown'].splitlines(),
                     quietly(doctor.run_doctor, self.root, self.config)['lines']):
            out += [(line.strip(), n - len(text)) for n, line in enumerate(text) if self.WORDS in line]
        return out

    def test_a_full_rebuild_is_noted_and_a_quick_update_is_not(self) -> None:
        self.rebuilt(70)
        self.edit(THOMAS_FILE, 'living: false', 'living: true')
        quietly(index.update_index, self.root, self.config, changed=True)
        self.assertGreater(time.time() - _lib.index_rounds(self.root)['rebuilt'], 69 * DAY)
        quietly(index.build_index, self.root, self.config)
        self.assertLess(time.time() - _lib.index_rounds(self.root)['rebuilt'], DAY)

    def test_the_line_comes_after_sixty_days(self) -> None:
        self.rebuilt(59.9)
        self.assertEqual(self.lines(), [])
        code = quietly(doctor.run_doctor, self.root, self.config).exit_code
        self.rebuilt(75.5)
        (in_report, place), (in_doctor, _place) = self.lines()
        self.assertIn(f'{self.WORDS} 75 days ago, on ', in_report)
        self.assertIn('Run `fha index` when convenient.', in_report)
        self.assertEqual(place, -1)
        self.assertIn(f'{self.WORDS} 75 days ago, on ', in_doctor)
        self.assertEqual(quietly(doctor.run_doctor, self.root, self.config).exit_code, code)
        # Said, and nothing rebuilt.
        self.assertGreater(time.time() - _lib.index_rounds(self.root)['rebuilt'], 75 * DAY)

    def test_a_dry_run_of_a_rebuild_is_none(self) -> None:
        self.rebuilt(70)
        conn = sqlite3.connect(self.root / '.cache' / 'index.sqlite')
        with conn:
            conn.execute("UPDATE meta SET value='older tools' WHERE key='tools_fingerprint'")
        conn.close()
        quietly(index.update_index, self.root, self.config, changed=True, dry_run=True)
        self.assertGreater(time.time() - _lib.index_rounds(self.root)['rebuilt'], 69 * DAY)


    def test_asking_for_the_date_leaves_no_files_behind(self) -> None:
        before = {p.name for p in (self.root / '.cache').iterdir()}
        self.assertIn('rebuilt', _lib.index_rounds(self.root))
        self.assertEqual({p.name for p in (self.root / '.cache').iterdir()}, before)

    def test_the_date_outlives_the_notes_of_the_rounds(self) -> None:
        self.rebuilt(75.5)
        notes = self.root / '.cache' / 'index_rounds.json'
        for damage in (lambda: notes.unlink(missing_ok=True),
                       lambda: notes.write_text('{"part": ', encoding='utf-8')):
            damage()
            self.assertIn(f'{self.WORDS} 75 days ago, on ', _lib.index_rebuild_reminder(self.root))


class PartEachNightTests(ArchiveCase):
    """Each night a thirtieth of the records is read again and compared with
    the index; a difference is put right, and the next report says so once."""

    SAID = 'The daily look read part of your records again'

    def rounds(self, count: int = 30) -> int:
        return sum(quietly(index._prove_part, self.root, self.config) for _ in range(count))

    def spoil(self, sql: str, *values) -> None:
        """Make the index wrong behind the tools' back."""
        conn = sqlite3.connect(self.root / '.cache' / 'index.sqlite')
        with conn:
            self.assertGreater(conn.execute(sql, values).rowcount, 0, sql)
        conn.close()

    def turn_of(self, rel: str) -> None:
        """Make it this file's turn tonight."""
        _lib.note_index_rounds(self.root, part=index._part_of(rel))

    def test_a_right_index_is_left_as_it_is(self) -> None:
        before = index_table_rows(self.root / '.cache' / 'index.sqlite')
        self.assertEqual(self.rounds(), 0)
        self.assertEqual(index_differences(index_table_rows(
            self.root / '.cache' / 'index.sqlite'), before), [])
        self.assertNotIn('put_right', {k for k, v in _lib.index_rounds(self.root).items() if v})

    def test_a_right_index_after_a_mix_of_changes(self) -> None:
        self.edit(THOMAS_FILE, 'name: Thomas Edward Hartley', 'name: Thomas Edwin Hartley')
        self.edit(CENSUS, 'status: accepted', 'status: disputed')
        self.edit('places/places.yaml', 'name: ', 'name: Old ')
        (self.root / 'notes' / 'a-note.md').write_text(f'[[{THOMAS}]]\n', encoding='utf-8')
        next((self.root / 'events').glob('*_e-*.md')).unlink()
        self.catch_up()
        self.assertEqual(self.rounds(), 0)
        assert_matches_full_rebuild(self, self.root)

    def test_every_file_has_its_turn_whatever_is_added(self) -> None:
        there = set(_lib.record_path_manifest(self.root)) - {'fha.yaml'}
        read: set[str] = set()
        real = index.update_index

        def update(*args, **kwargs):
            read.update(kwargs.get('paths', ()))
            return real(*args, **kwargs)
        with mock.patch.object(index, 'update_index', update):
            for night in range(index._PARTS):
                (self.root / 'notes' / f'added-{night}.md').write_text('New.\n', encoding='utf-8')
                self.catch_up()
        self.assertEqual(there - read, set())

    def test_every_table_is_compared(self) -> None:
        db = self.root / '.cache' / 'index.sqlite'
        files = [rel for rel in _lib.record_path_manifest(self.root) if rel != 'fha.yaml']
        right, seen = index._rows_of_files(db, files), 0
        kept = db.read_bytes()
        for table in index._TABLES:
            if table == 'meta':
                continue          # about the index, and in no file
            if not self.ask(f'SELECT COUNT(*) FROM {table}')[0][0]:
                continue
            with self.subTest(table):
                key = {'notes_fts': 'rowid', 'transcripts_fts': 'rowid'}.get(table)
                if key:
                    self.spoil(f"UPDATE {table} SET content='spoilt' WHERE rowid="
                               f'(SELECT MIN(rowid) FROM {table})')
                else:
                    columns = [row[1] for row in self.ask(f'PRAGMA table_info({table})')]
                    where = ' AND '.join(f'{c} IS ?' for c in columns)
                    # Any one row that a watched file put there will do.
                    self.spoil(f'DELETE FROM {table} WHERE {where}', *next(
                        row for row in self.ask(f'SELECT * FROM {table}')
                        if 'START_HERE.md' not in row and 'inbox' not in str(row)
                        and '_view_' not in str(row) and '.html' not in str(row)))
                wrong = index._rows_of_files(db, files)
                self.assertNotEqual(wrong, right)
                seen += 1
                for name in ('index.sqlite-wal', 'index.sqlite-shm'):
                    (db.parent / name).unlink(missing_ok=True)
                db.write_bytes(kept)
        self.assertGreater(seen, 25)

    def test_a_missing_row_comes_back_and_nothing_stands_twice(self) -> None:
        # Without its own row, a record's other rows are not found by its id.
        rows = {'persons': THOMAS_FILE, 'sources': CENSUS, 'claims': CENSUS,
                'places': 'places/places.yaml'}
        for table, rel in rows.items():
            with self.subTest(table):
                where = {'claims': 'source_id=(SELECT id FROM sources WHERE path=?)',
                         'places': "? != ''"}.get(table, 'path=?')
                self.spoil(f'DELETE FROM {table} WHERE id=(SELECT MIN(id) FROM {table} '
                           f'WHERE {where})', str(Path(rel)))
                self.turn_of(rel)
                self.assertEqual(self.rounds(1), 1)
                assert_matches_full_rebuild(self, self.root)

    def test_an_event_is_counted_whichever_part_is_read(self) -> None:
        # Every update reads all events, so the first round puts them right.
        self.spoil('DELETE FROM event_people WHERE rowid=(SELECT MIN(rowid) FROM event_people)')
        self.assertEqual(self.rounds(1), 1)
        assert_matches_full_rebuild(self, self.root)

    def test_what_a_quick_update_missed_is_put_right_and_said_once(self) -> None:
        # The file says living; its size, its time and so the list say nothing.
        path = self.root / THOMAS_FILE
        st = path.stat()
        path.write_bytes(path.read_bytes().replace(b'living: false', b'living: true ', 1))
        self.assertEqual(path.stat().st_size, st.st_size)
        os.utime(path, ns=(st.st_mtime_ns, st.st_mtime_ns))
        self.spoil("DELETE FROM claims WHERE id=(SELECT MIN(id) FROM claims WHERE source_id="
                   '(SELECT id FROM sources WHERE path=?))', str(Path(CENSUS)))
        quietly(index.update_index, self.root, self.config, changed=True)
        self.assertEqual(self.living(), 'false')
        for rel in (THOMAS_FILE, CENSUS):
            self.turn_of(rel)
            _code, text = self.catch_up()
            self.assertIn(f'{self.SAID}, and put the index right for 1 file it did not match.', text)
        self.assertEqual(self.living(), 'true')
        first = quietly(report.run_report, self.root, self.config, section='review-queue')['markdown']
        self.assertEqual([line for line in first.splitlines() if self.SAID in line],
                         [f'{self.SAID}, and put the index right for 2 files it did not match.'])
        self.assertNotIn(self.SAID, quietly(report.run_report, self.root, self.config)['markdown'])
        assert_matches_full_rebuild(self, self.root)

    def test_a_round_stopped_half_way_is_done_again(self) -> None:
        self.spoil("UPDATE persons SET living='unknown' WHERE id=?", THOMAS)
        self.turn_of(THOMAS_FILE)
        with mock.patch.object(index, '_index_events', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.rounds(1)
        self.assertEqual(self.living(), 'unknown')
        self.assertEqual(self.rounds(1), 1)
        self.assertEqual(self.living(), 'false')
        assert_matches_full_rebuild(self, self.root)

    def test_a_missed_night_leaves_no_part_out(self) -> None:
        # The part goes by the rounds done, never by the date.
        self.rounds(3)
        with mock.patch.object(time, 'time', return_value=time.time() + 9 * DAY):
            self.rounds(1)
        self.assertEqual(_lib.index_rounds(self.root)['part'], 4)

    def test_a_claim_saved_during_the_round_is_no_fault_of_the_index(self) -> None:
        real, done = index._index_events, []

        def meanwhile(*args, **kwargs):
            if not done:
                done.append(True)
                self.edit(CENSUS, 'status: accepted', 'status: disputed')
            return real(*args, **kwargs)
        self.turn_of(CENSUS)
        with mock.patch.object(index, '_index_events', meanwhile):
            self.assertEqual(self.rounds(1), 0)
        self.assertTrue(done)
        self.assertTrue(_lib.record_manifest_is_stale(self.root))
        quietly(index.refresh_index, self.root, self.config)
        assert_matches_full_rebuild(self, self.root)

    def test_a_claim_saved_just_before_the_round_reads_it(self) -> None:
        real = index.update_index

        def update(*args, **kwargs):
            self.edit(CENSUS, 'status: accepted', 'status: disputed')
            return real(*args, **kwargs)
        self.turn_of(CENSUS)
        with mock.patch.object(index, 'update_index', update):
            self.assertEqual(self.rounds(1), 0)
        assert_matches_full_rebuild(self, self.root)

    def test_a_file_another_program_holds_keeps_its_rows(self) -> None:
        self.turn_of(THOMAS_FILE)
        real = index._opens
        with mock.patch.object(index, '_opens', lambda path, *more:
                               path.name != Path(THOMAS_FILE).name and real(path, *more)):
            self.assertEqual(self.rounds(1), 0)
        self.assertEqual(self.living(), 'false')
        self.turn_of(THOMAS_FILE)
        with mock.patch.object(index, 'read_record', side_effect=PermissionError):
            self.assertEqual(self.rounds(1), 0)
        self.assertEqual(_lib.index_rounds(self.root)['part'], index._part_of(THOMAS_FILE))
        assert_matches_full_rebuild(self, self.root)

    def test_two_files_with_one_id_cost_no_rebuild_each_month(self) -> None:
        copy = Path(CENSUS).with_name('a-copy_s-4f5f215e60.md')
        shutil.copy(self.root / CENSUS, self.root / copy)
        quietly(index.build_index, self.root, self.config)
        before = index_table_rows(self.root / '.cache' / 'index.sqlite')
        self.assertEqual(self.rounds(), 0)
        self.assertEqual(index_differences(index_table_rows(
            self.root / '.cache' / 'index.sqlite'), before), [])
        self.assertEqual(_lib.index_pending_count(self.root), (0, False))

    def test_the_rounds_take_the_place_of_a_full_rebuild(self) -> None:
        self.rebuilt(90)
        self.rounds(index._PARTS - 1)
        self.assertTrue(_lib.index_rebuild_reminder(self.root))
        self.rounds(1)
        self.assertEqual(_lib.index_rebuild_reminder(self.root), '')
        _lib.note_index_rounds(self.root, proven=time.time() - 61 * DAY)   # the job has stopped
        self.assertIn('90 days ago', _lib.index_rebuild_reminder(self.root))


    def rounds_every(self, days: float, count: int) -> list[float]:
        """Do a round every so many days; on which days a reminder came."""
        now, said = time.time(), []
        for n in range(count):
            with mock.patch.object(time, 'time', return_value=now + n * days * DAY):
                self.rounds(1)
                if _lib.index_rebuild_reminder(self.root):
                    said.append(n * days)
        return said

    def test_rounds_too_far_apart_do_not_silence_the_reminder(self) -> None:
        # Once a week, all thirty parts take 210 days and the reminder says sixty.
        said = self.rounds_every(7, 40)
        self.assertEqual(said, [day for day in range(0, 280, 7) if day > 60])

    def test_a_night_missed_now_and_then_brings_no_reminder(self) -> None:
        self.assertEqual(self.rounds_every(1.4, 95), [])

    def test_a_file_that_changed_waits_for_the_next_quick_update(self) -> None:
        # Edited after tonight's quick update: the round leaves it out.
        part = index._part_of(CENSUS)
        self.turn_of(CENSUS)
        self.assertIn(CENSUS, index._tonights_part(self.root, part)[0])
        self.edit(CENSUS, 'status: accepted', 'status: disputed')
        self.assertNotIn(CENSUS, index._tonights_part(self.root, part)[0])
        self.assertEqual(self.rounds(1), 0)
        result = quietly(index.update_index, self.root, self.config, changed=True)
        self.assertEqual(result.data['reread'], {CENSUS: 'edited since the last update'})
        assert_matches_full_rebuild(self, self.root)


_asked: list[Path] = []
_watching = False


def _note_folder(event: str, args: tuple) -> None:
    if _watching and event in ('open', 'os.scandir', 'os.listdir') and args \
            and isinstance(args[0], (str, os.PathLike)):
        _asked.append(Path(args[0]))


sys.addaudithook(_note_folder)


class ReportCostTests(unittest.TestCase):
    """What `fha report` asks of the disk does not grow with the document folders."""

    def asked(self, sources: int) -> tuple[int, int]:
        """(folders listed and files opened in all, looks into the documents
        folder) by `fha report` the morning after a nightly round."""
        global _watching
        with tempfile.TemporaryDirectory() as tmp:
            root = made_up_archive.make_archive(Path(tmp) / 'archive', 5, sources)
            documents = root / 'documents'
            for n in range(sources):     # a folder for each source, as `fha process` files them
                sid, record = made_up_archive.source_id(n), made_up_archive.source_path(root, n)
                text = record.read_text(encoding='utf-8')
                own = documents / 'census' / f'census-{n}_{sid}'
                own.mkdir()
                for path in (documents / 'census').glob(f'*_{sid}.*'):
                    path.rename(own / path.name)
                    text = text.replace(f'census/{path.name}', f'census/{own.name}/{path.name}')
                record.write_text(text, encoding='utf-8')
            config = load_fha_yaml(root)
            quietly(index.build_index, root, config)
            quietly(report.run_report, root, config)
            quietly(lint.run_lint, root, config)
            conn = sqlite3.connect(root / last_check.CHECK_FILE)
            with conn:       # a check that took long is kept, so none runs now
                conn.execute('UPDATE run SET seconds = 600')
            conn.close()
            quietly(index._standalone_main, ['--catch-up', '--root', str(root)])
            stats, real_stat = [], os.stat

            def stat(path, *args, **kwargs):
                if not isinstance(path, int):
                    stats.append(Path(path))
                return real_stat(path, *args, **kwargs)
            _asked.clear()
            _watching = True
            try:
                with mock.patch.object(os, 'stat', stat):
                    quietly(report.run_report, root, config)
            finally:
                _watching = False
            into = [p for p in _asked + stats if p.is_relative_to(documents) and p != documents]
            return sum(p.is_relative_to(root) for p in _asked), len(into)

    def test_the_document_folders_are_left_alone(self) -> None:
        few, many = self.asked(10), self.asked(50)
        self.assertEqual(few, many)
        self.assertEqual(many[1], 0)


if __name__ == '__main__':
    unittest.main()
