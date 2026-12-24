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
        conn = sqlite3.connect(self.root / '.cache' / 'index.sqlite')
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
        self.assertEqual(text, 'Nothing has changed since the last update, in the records or in '
                               'the document folders.\n')

    def test_a_dry_run_names_what_changed_and_notes_nothing(self) -> None:
        self.correct_transcript()
        self.edit('START_HERE.md', '\n', f'\n[[{THOMAS}]]\n')
        kept = {p.name: p.read_bytes() for p in (self.root / '.cache').iterdir()}
        _code, text = self.catch_up('--dry-run')
        self.assertIn(f'{CENSUS}: it, or a file attached to it, changed since the last look', text)
        self.assertIn('START_HERE.md: added, edited or deleted since the last look', text)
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


class RebuildReminderTests(ArchiveCase):
    """One line when the last full rebuild of the index is long ago."""

    WORDS = 'The index was last rebuilt in full'

    def rebuilt(self, days_ago: float) -> None:
        _lib.note_index_rounds(self.root, rebuilt=time.time() - days_ago * DAY)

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
