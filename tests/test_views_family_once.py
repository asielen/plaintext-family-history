"""
Refreshing everybody's views reads the family once.

`fha views refresh` used to load every person and every tie again for each
person it wrote. These tests count the statements that read a whole table and
the files opened, on a small archive and on one four times as large, and check
that a second run in the same program (the workbench, `fha serve`, runs for
days) sees a family tie that changed in between.
"""

from __future__ import annotations

import contextlib
import io
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import index  # noqa: E402
import views  # noqa: E402
from _lib import load_fha_yaml  # noqa: E402
from made_up_archive import (  # noqa: E402
    files_opened, make_archive, person_id, person_path, source_id, source_path,
)

EVERYONE = 'SELECT id, name, sex FROM persons'      # how the family graph starts


class _Case(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def quiet(self, call, *args, **kwargs):
        with contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            return call(*args, **kwargs)

    def index(self, root: Path) -> None:
        self.quiet(index.build_index, root, load_fha_yaml(root))

    def times_everyone_was_read(self, call, *args, **kwargs) -> int:
        asked: list[str] = []
        connect = sqlite3.connect

        def connecting(*a, **k):
            conn = connect(*a, **k)
            conn.set_trace_callback(asked.append)
            return conn

        with mock.patch.object(sqlite3, 'connect', connecting):
            result = self.quiet(call, *args, **kwargs)
        self.assertEqual(result.exit_code, 0)
        self.assertTrue(result.changed)
        return asked.count(EVERYONE)


class FamilyOnceTests(_Case):
    def test_every_batch_reads_the_family_once(self) -> None:
        for families in (3, 12):
            root = make_archive(self.tmp / str(families), families, families * 2)
            self.index(root)
            for call, args in (
                    (views.run_timeline, {'all_curated': True}),
                    (views.run_draft_queue, {'all_curated': True}),
                    (views.run_timeline,
                     {'person_ids': [person_id(f, 0) for f in range(families)]}),
                    (views.run_refresh, {'around': [person_id(0, 0)], 'degrees': 2}),
                    (views.run_refresh, {'fmt': 'both'})):
                with self.subTest(families=families, call=call.__name__, args=args):
                    self.assertEqual(self.times_everyone_was_read(call, root, **args), 1)

    def test_a_second_run_sees_a_tie_that_changed(self) -> None:
        root = make_archive(self.tmp / 'a', 1, 1)
        self.index(root)
        self.quiet(views.run_refresh, root)
        [timeline] = person_path(root, 0, 0).parent.glob(f'*timeline_{person_id(0, 0)}.md')
        self.assertIn(person_id(0, 2), timeline.read_text(encoding='utf-8'))
        # The birth turns out to be another child's.
        record = source_path(root, 0)
        record.write_text(record.read_text(encoding='utf-8').replace(
            person_id(0, 2), person_id(0, 3)), encoding='utf-8')
        self.index(root)
        self.quiet(views.run_refresh, root)
        text = timeline.read_text(encoding='utf-8')
        self.assertIn(person_id(0, 3), text)
        self.assertNotIn(person_id(0, 2), text)

    def test_it_is_read_again_when_another_command_has_changed_the_index(self) -> None:
        # A long refresh gives other commands a turn between two people.
        root = make_archive(self.tmp / 'a', 3, 6)
        self.index(root)

        def another_command() -> None:
            if read.call_count == 1:
                with contextlib.closing(sqlite3.connect(root / '.cache' / 'index.sqlite')) as conn, conn:
                    conn.execute("UPDATE persons SET name = 'Ida Hartley' WHERE id = ?", (person_id(0, 0),))

        with mock.patch.object(views, 'kin_graph', wraps=views.kin_graph) as read, \
                mock.patch.object(views, 'between_two_parts', another_command):
            self.quiet(views.run_refresh, root)
        self.assertEqual(read.call_count, 2)


class OpenedOnceTests(_Case):
    def test_a_derivatives_original_is_looked_up_once(self) -> None:
        # Which record an index entry was made from is read from its own file,
        # and the pages of everyone in the family ask.
        root = make_archive(self.tmp / 'a', 2, 2)
        record = source_path(root, 0)
        record.write_text(record.read_text(encoding='utf-8').replace(
            'source_type: census\n', 'source_type: census\nsource_class: derivative\n'
            f'original:\n  obtained: "[[{source_id(1)}]]"\n'), encoding='utf-8')
        self.index(root)
        self.quiet(views.run_refresh, root)      # what `.cache/` keeps is there now
        with files_opened(root) as opened:
            self.quiet(views.run_refresh, root, around=[person_id(0, 0)])
        self.assertEqual(opened[record.relative_to(root).as_posix()], 1)

    def test_the_place_notes_open_no_record_twice(self) -> None:
        root = make_archive(self.tmp / 'a', 2, 4)
        with (root / 'fha.yaml').open('a', encoding='utf-8') as fh:
            fh.write('\nlinks: obsidian\n')
        for page in (root / 'places').glob('*.md'):
            page.unlink()                        # no page, so only the notes pass runs
        self.index(root)
        self.quiet(views.run_places, root)
        with files_opened(root) as opened:
            self.quiet(views.run_places, root)
        for path in (source_path(root, 0), person_path(root, 1, 1)):
            self.assertLessEqual(opened[path.relative_to(root).as_posix()], 1)


if __name__ == '__main__':
    unittest.main()
