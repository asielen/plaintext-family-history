"""Whether the workbench's built pages are out of date: one folder listing gives
the answer that two walks and a question for every file gave."""

from __future__ import annotations

import datetime
import os
import shutil
import sys
import time
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import serve  # noqa: E402
from test_serve import _ServeCase  # noqa: E402


def _as_before(root: Path) -> tuple[float, dict[str, float]]:
    """What `_input_times` replaced: `os.walk` and a question for every file
    and folder, once for the newest time and once for the list."""
    newest, manifest = 0.0, {}
    for base in [root / n for n in (*serve._SNAPSHOT_INPUTS, 'design', '.fha/design')]:
        for folder, _dirs, files in os.walk(base) if base.exists() else ():
            newest = max(newest, os.stat(folder).st_mtime)
            for name in files:
                path = Path(folder) / name
                try:
                    manifest[path.relative_to(root).as_posix()] = path.stat().st_mtime
                except OSError:
                    continue
    for name in ('fha.yaml', '.cache/index.sqlite', '.cache/photos.sqlite'):
        if (root / name).exists():
            manifest[name] = (root / name).stat().st_mtime
    return max(newest, *manifest.values()), manifest


class SameAnswerAsBeforeTests(_ServeCase):
    """"Out of date or not" is what it was, for every kind of change."""
    needs_snapshot = True

    def setUp(self) -> None:
        super().setUp()
        # A minute ago, so that a change made now is newer than the pages.
        built = time.time() - 60
        for folder, _dirs, files in os.walk(self.root):
            for name in (*files, '.'):
                os.utime(os.path.join(folder, name), (built - 60, built - 60))
        self.state.marker.touch()
        os.utime(self.state.marker, (built, built))
        self.state._snapshot_manifest = _as_before(self.root)[1]
        # Pages built on an earlier day are out of date whatever changed
        # (test_workbench_rings_calendar has that rule). Here it is always the
        # day they were built, or a run just after midnight would test only that.
        state = self.state

        class _DayOfThePages(datetime.date):
            @classmethod
            def today(cls):
                return cls.fromtimestamp(state.marker.stat().st_mtime)

        clock = mock.patch.object(serve, 'datetime', types.SimpleNamespace(date=_DayOfThePages))
        clock.start()
        self.addCleanup(clock.stop)

    def stale(self) -> bool:
        self.state._mtime_memo = None
        self.assertEqual(serve._input_times(self.state), _as_before(self.root))
        return serve.snapshot_is_stale(self.state)

    def test_every_kind_of_change(self) -> None:
        source = next((self.root / 'sources').rglob('*.md'))
        note = self.root / 'notes' / 'questions.md'
        kept, times = source.read_bytes(), source.stat()
        old = (times.st_atime, times.st_mtime)
        folder = (source.parent.stat().st_atime, source.parent.stat().st_mtime)

        def swap_in_a_file_of_the_same_date():
            other = source.with_suffix('.new')
            other.write_bytes(kept + b'\nmore')
            os.utime(other, old)
            os.replace(other, source)

        def older_date():
            os.utime(source, (old[0] - 999, old[1] - 999))

        def undo_source():
            source.write_bytes(kept)
            os.utime(source, old)
            os.utime(source.parent, folder)

        def quiet(path: Path):
            """The folder's time as it was: only the list can notice."""
            os.utime(path.parent, (old[0], old[1]))

        def make(rel: str):
            path = self.root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('x', encoding='utf-8')

        def rename_quietly():
            note.rename(note.with_name('asked.md'))
            quiet(note)

        def delete_quietly():
            (note.with_name('asked.md')).unlink()
            quiet(note)

        changes = [
            ('nothing', lambda: None, False, None),
            ('edited in place', lambda: source.write_bytes(kept + b'\nmore'), True, undo_source),
            ('an older date', older_date, True, undo_source),
            ('swapped, same date', swap_in_a_file_of_the_same_date, True, undo_source),
            ('renamed', rename_quietly, True, None),
            ('deleted', delete_quietly, True, None),
            ('a file that is no record', lambda: make('notes/list.txt'), True, None),
            ('an empty folder', lambda: (self.root / 'people' / 'new').mkdir(), True, None),
            ('a style sheet', lambda: make('.fha/design/custom.css'), True, None),
            ('a style sheet of an older archive', lambda: make('design/custom.css'), True, None),
            ('the settings', lambda: (self.root / 'fha.yaml').touch(), True, None),
            ('the photo catalog', lambda: make('.cache/photos.sqlite'), True, None),
            ('a whole folder gone', lambda: shutil.rmtree(self.root / 'events'), True, None),
            ('a file nobody reads', lambda: make('documents/scan.txt'), False, None),
        ]
        for what, change, expected, undo in changes:
            with self.subTest(what):
                change()
                self.assertEqual(self.stale(), expected)
                if undo:
                    undo()
                # The next change starts from pages that include this one.
                self.state._snapshot_manifest = _as_before(self.root)[1]
                now = _as_before(self.root)[0]
                os.utime(self.state.marker, (now, now))
                time.sleep(0.02)
                self.assertFalse(self.stale())

    @unittest.skipUnless(hasattr(os, 'symlink') and os.name != 'nt', 'needs links')
    def test_links_and_files_that_are_gone(self) -> None:
        outside = Path(self._tmp.name) / 'outside'
        outside.mkdir()
        (outside / 'letter.md').write_text('x', encoding='utf-8')
        (self.root / 'notes' / 'linked-folder').symlink_to(outside)
        (self.root / 'notes' / 'linked.md').symlink_to(outside / 'letter.md')
        (self.root / 'notes' / 'to-nothing.md').symlink_to(outside / 'gone.md')
        self.assertTrue(self.stale())
        files = serve._input_times(self.state)[1]
        self.assertIn('notes/linked.md', files)
        self.assertNotIn('notes/to-nothing.md', files)
        self.assertNotIn('notes/linked-folder/letter.md', files)


if __name__ == '__main__':
    unittest.main()
