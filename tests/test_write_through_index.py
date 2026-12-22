"""
Write-through indexing (#658 item 4): a command that edits records brings
the index up to date in the same run, so an agent can go straight on to
`fha views` or `fha find` without stopping to run `fha index`.

Every test runs one write command on a copy of example-archive whose index
is fresh, then checks that the index still counts as fresh and that it
holds exactly what a full rebuild writes (`index_equivalence`). The rest
cover what must never happen: a write failing or waiting because another
fha command holds the archive, a small write starting a full rebuild of an
archive that has no index yet, and a preview changing anything.
"""

from __future__ import annotations

import contextlib
import io
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
TOOLS = REPO / 'tools'
sys.path.insert(0, str(TOOLS))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import fha  # noqa: E402
import index  # noqa: E402
import person  # noqa: E402
from _lib import (  # noqa: E402
    EXIT_FAILURE, WRITE_THROUGH_BUSY_TEXT, WRITE_THROUGH_DONE_TEXT,
    heavy_run_lock, load_fha_yaml,
)

# The Ctrl+C line, spelled here so the test also runs against tools that
# predate it (and fails there for the right reason).
WRITE_THROUGH_STOPPED_TEXT = 'Stopped catching up the index; run `fha index --changed`.'
from index_equivalence import (  # noqa: E402
    assert_matches_full_rebuild, index_is_fresh, index_table_rows,
)

THOMAS = 'p-de957bcda1'
JAMES = 'p-2b3c4d5e6f'
CODY = 'p-2bwevp9s1c'
GLENN = 'p-2d08y5p5y1'
IDA = 'p-agg57k0gwy'
PORTRAIT_CLAIM = 'c-r6r1xk7aym'        # suggested, on the studio portrait
CENSUS = 's-4f5f215e60'
CENSUS_RESIDENCE = 'c-a63ebf9152'
CENSUS_OCCUPATION = 'c-d22ce0ac77'
CENSUS_BIRTH = 'c-1b9d4e7a30'
NOTES_SOURCE = 's-fa1234567b'
REUNION = 'e-f5srb3vf0q'

# Another session holding the archive's heavy-run lock until told to stop.
_HOLDER = """
import sys
sys.path.insert(0, sys.argv[1])
import _lib
with _lib.heavy_run_lock(sys.argv[2], 'fha index'):
    print('held', flush=True)
    sys.stdin.read()
"""

def _drop_in_inbox(root: Path) -> None:
    (root / 'inbox' / 'aunt-ruth-letter.txt').write_text(
        'Dear Ruth, the reunion is on the 4th.', encoding='utf-8')


_BUILT: Path | None = None
_BUILT_TMP: tempfile.TemporaryDirectory | None = None


def _built_archive() -> Path:
    """example-archive with a fresh full index, built once for the module."""
    global _BUILT, _BUILT_TMP
    if _BUILT is None:
        _BUILT_TMP = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        _BUILT = Path(_BUILT_TMP.name) / 'archive'
        shutil.copytree(REPO / 'example-archive', _BUILT)
        index.build_index(_BUILT, load_fha_yaml(_BUILT))
    return _BUILT


def tearDownModule() -> None:  # noqa: N802 - unittest hook
    # Forget the copy as well as deleting it: a parallel run can tear this
    # module down and later hand the same worker more of its tests.
    global _BUILT, _BUILT_TMP
    if _BUILT_TMP is not None:
        _BUILT_TMP.cleanup()
    _BUILT = _BUILT_TMP = None


class _ArchiveCase(unittest.TestCase):
    with_index = True

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._tmp.name) / 'archive'
        if self.with_index:
            shutil.copytree(_built_archive(), self.root)
            self.assertTrue(index_is_fresh(self.root))
        else:
            shutil.copytree(REPO / 'example-archive', self.root)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def run_fha(self, *argv: str) -> tuple[int, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = fha.main([*argv, '--root', str(self.root)])
        return rc, out.getvalue() + err.getvalue()


class WriteCommandsKeepTheIndexFresh(_ArchiveCase):
    """One write per test; afterwards the index is fresh and matches a full
    rebuild, and the "run `fha index`" reminder is gone."""

    def written(self, *argv: str) -> str:
        rc, out = self.run_fha(*argv)
        self.assertNotEqual(rc, EXIT_FAILURE, out)
        self.assertIn(WRITE_THROUGH_DONE_TEXT, out, out)
        self.assertNotIn('run `fha index`', out.replace('`fha index --changed`', ''))
        return out

    def assert_fresh(self) -> None:
        assert_matches_full_rebuild(self, self.root)

    # fha claim
    def test_claim_status(self) -> None:
        self.written('claim', PORTRAIT_CLAIM, '--status', 'accepted')
        self.assert_fresh()

    def test_claim_batch_updates_once(self) -> None:
        self.written('claim', CENSUS_RESIDENCE, CENSUS_OCCUPATION, PORTRAIT_CLAIM,
                     '--status', 'disputed')
        self.assert_fresh()

    def test_claim_field_edit(self) -> None:
        self.written('claim', CENSUS_BIRTH, '--date', '1841')
        self.assert_fresh()

    def test_claim_new(self) -> None:
        self.written('claim', 'new', '--source', CENSUS, '--type', 'residence',
                     '--value', 'Thomas Hartley lives in Fairview', '--persons', THOMAS,
                     '--status', 'suggested', '--confidence', 'medium')
        self.assert_fresh()

    # fha person
    def test_person_new(self) -> None:
        self.written('person', 'new', 'Jane Doe', '--sex', 'F')
        self.assert_fresh()

    def test_person_new_from_file(self) -> None:
        people = self.root / 'people.tsv'
        people.write_text('Ann Roe\tF\nBen Roe\tM\n', encoding='utf-8')
        self.written('person', 'new', '--from-file', str(people))
        self.assert_fresh()

    def test_person_set_living(self) -> None:
        self.written('person', 'set-living', CODY, 'unknown')
        self.assert_fresh()

    def test_person_set_sex(self) -> None:
        self.written('person', 'set-sex', CODY, 'unknown')
        self.assert_fresh()

    def test_person_set_external_id(self) -> None:
        self.written('person', 'set-external-id', CODY, 'wikitree', 'Avery-1')
        self.assert_fresh()

    def test_person_set_external_reviewed(self) -> None:
        self.written('person', 'set-external-reviewed', CODY, 'wikitree', '--id', 'Avery-1')
        self.assert_fresh()

    def test_person_rename(self) -> None:
        self.written('person', 'rename', CODY, 'Cody James Avery', '--keep-variant')
        self.assert_fresh()

    def test_person_relate(self) -> None:
        self.written('person', 'relate', CODY, '--sibling', IDA, '--reciprocal')
        self.assert_fresh()

    def test_person_estimate(self) -> None:
        self.written('person', 'estimate', CODY, '--birth', '1950~')
        self.assert_fresh()

    def test_person_edit_note_and_edit_note(self) -> None:
        self.written('person', 'note', THOMAS, '--section', 'research',
                     '--text', 'Check the lodge minutes for 1885.')
        self.assert_fresh()
        self.written('person', 'edit-note', THOMAS, '--section', 'research',
                     '--old-text', 'Check the lodge minutes for 1885.',
                     '--text', 'Check the lodge minutes for 1886.')
        self.assert_fresh()
        self.written('person', 'edit', CODY, '--section', 'biography',
                     '--text', 'Cody grew up in Fairview.')
        self.assert_fresh()

    def test_person_set_profile_photo(self) -> None:
        self.written('person', 'set-profile-photo', THOMAS, 's-a4pr5tpsmt')
        self.assert_fresh()

    def test_person_tag_and_restrict(self) -> None:
        out = self.written('person', 'tag', THOMAS, '--add', 'Civil War veteran')
        self.assertIn('To undo:', out)
        self.assert_fresh()
        out = self.written('person', 'restrict', CODY)
        self.assertIn('fha site --full', out)
        self.assert_fresh()

    def test_source_set_title_and_restrict(self) -> None:
        self.written('source', 'set-title', NOTES_SOURCE, 'Typed notes: the binder, #2')
        self.assert_fresh()
        self.written('source', 'restrict', NOTES_SOURCE)
        self.assert_fresh()

    def test_person_rename_moves_the_couple_folder(self) -> None:
        # Renaming a direct-line ancestor renames his couple folder too, so
        # every file in it moves.
        out = self.written('person', 'rename', THOMAS, 'Thomas Edwin Hartley')
        self.assertIn('Renamed the couple folder', out)
        self.assert_fresh()

    def test_promote_whose_own_index_move_failed(self) -> None:
        # promote moves the index rows itself; when that fails it warns to
        # run `fha index`. The write-through then reads the record, so the
        # warning no longer holds and must not sit beside "up to date".
        original = person.relocate_person_in_index

        def locked(*args, **kwargs):
            raise sqlite3.OperationalError('database is locked')
        person.relocate_person_in_index = locked
        try:
            rc, out = self.run_fha('person', 'promote', CODY, '--into', 'connections/')
        finally:
            person.relocate_person_in_index = original
        self.assertIn(WRITE_THROUGH_DONE_TEXT, out)
        self.assertNotIn('could not be updated in place', out)
        self.assertEqual(rc, 0, out)
        self.assert_fresh()

    def test_person_promote(self) -> None:
        self.written('person', 'promote', CODY, '--into', 'connections/')
        self.assert_fresh()

    # fha confirm
    def test_confirm_xref(self) -> None:
        self.written('confirm', 'xref', CENSUS_RESIDENCE, CENSUS_OCCUPATION,
                     '--as', 'corroborates')
        self.assert_fresh()

    def test_confirm_cooccur(self) -> None:
        self.written('confirm', 'cooccur', CODY, GLENN, '--source', CENSUS,
                     '--subtype', 'neighbor')
        self.assert_fresh()

    def test_confirm_discovery(self) -> None:
        self.written('confirm', 'discovery', 'Found the lodge roster.', '--refs', THOMAS)
        self.assert_fresh()

    def test_confirm_search(self) -> None:
        self.written('confirm', 'search', THOMAS, '--repository', 'FamilySearch',
                     '--result', 'nil', '--terms', 'Thomas Hartley 1840')
        self.assert_fresh()

    def test_confirm_dismiss_and_undismiss(self) -> None:
        # The remembered pairs are not records: nothing to catch up, and the
        # index stays fresh.
        rc, out = self.run_fha('confirm', 'dismiss', CODY, GLENN)
        self.assertEqual(rc, 0, out)
        rc, out = self.run_fha('confirm', 'undismiss', CODY, GLENN)
        self.assertEqual(rc, 0, out)
        self.assert_fresh()

    def test_confirm_draft(self) -> None:
        self.written('person', 'edit', CODY, '--section', 'biography', '--text',
                     '<!-- AI-DRAFT model=test date=2026-12-04 -->\n'
                     'Cody grew up in Fairview.\n<!-- /AI-DRAFT -->')
        self.assert_fresh()
        self.written('confirm', 'draft', CODY)
        self.assert_fresh()

    def test_confirm_merge(self) -> None:
        self.written('confirm', 'merge', CODY, '--into', GLENN,
                     '--reason', 'same man, two spellings')
        self.assert_fresh()

    # fha source
    def test_source_new(self) -> None:
        self.written('source', 'new', '--type', 'proof-argument',
                     '--title', 'When Cody Avery was born', '--people', CODY)
        self.assert_fresh()

    def test_source_note_and_edit_note(self) -> None:
        self.written('source', 'note', NOTES_SOURCE, '--text', 'Typed from the binder.')
        self.assert_fresh()
        self.written('source', 'edit-note', NOTES_SOURCE,
                     '--old-text', 'Typed from the binder.',
                     '--text', 'Typed from the blue binder.')
        self.assert_fresh()

    def test_source_merge(self) -> None:
        ids = []
        for title in ('When Cody Avery was born', 'Cody Avery birth year'):
            out = self.written('source', 'new', '--type', 'proof-argument',
                               '--title', title, '--people', CODY)
            ids.append(next(w.strip('(),.:`') for w in out.split() if w.startswith('s-')))
        self.written('source', 'merge', ids[0], ids[1])
        self.assert_fresh()

    # fha places link: the links go into source records, places.yaml is untouched
    def test_places_link(self) -> None:
        census = next(self.root.glob('sources/census/*_s-4f5f215e60.md'))
        text = census.read_text(encoding='utf-8')
        census.write_text(text.replace('  place_text: New York\n  information: secondary',
                                       '  place_text: Fairview\n  information: secondary', 1),
                          encoding='utf-8', newline='')
        index.build_index(self.root, load_fha_yaml(self.root))
        self.written('places', 'link', '--apply')
        self.assert_fresh()

    def test_hand_edit_still_needs_index_changed(self) -> None:
        # The command re-reads only what it wrote, so a hand edit keeps the
        # index stale until `fha index --changed` reads it.
        cody = next(self.root.glob('people/stubs/*_p-2bwevp9s1c.md'))
        cody.write_text(cody.read_text(encoding='utf-8') + '\nA line typed by hand.\n',
                        encoding='utf-8', newline='')
        self.written('claim', PORTRAIT_CLAIM, '--status', 'accepted')
        self.assertFalse(index_is_fresh(self.root))
        rc, out = self.run_fha('index', '--changed')
        self.assertEqual(rc, 0, out)
        self.assert_fresh()

    # fha event
    def test_event_new_add_remove_and_notes(self) -> None:
        out = self.written('event', 'new', '--title', 'Avery picnic', '--kind', 'party',
                           '--subjects', 'none', '--person', CODY)
        self.assert_fresh()
        eid = next(w.strip('(),.') for w in out.split() if w.startswith('e-'))
        self.written('event', 'add', eid, '--person', GLENN)
        self.assert_fresh()
        self.written('event', 'remove', eid, '--person', GLENN)
        self.assert_fresh()
        self.written('event', 'note', eid, '--section', 'story',
                     '--text', 'Held at the lake.')
        self.assert_fresh()
        self.written('event', 'edit-note', eid, '--section', 'story',
                     '--old-text', 'Held at the lake.', '--text', 'Held at the river.')
        self.assert_fresh()
        self.written('event', 'edit', eid, '--section', 'story',
                     '--text', 'A summer picnic.')
        self.assert_fresh()

    # fha stubs
    def test_stubs_from_names(self) -> None:
        self.written('stubs', '--from-names', 'Ruth Avery; Paul Avery')
        self.assert_fresh()

    # fha process
    def test_process_inbox_item(self) -> None:
        _drop_in_inbox(self.root)
        self.written('process', 'inbox/aunt-ruth-letter.txt')
        self.assert_fresh()


class PlacesAreReadWithoutAFullRebuild(_ArchiveCase):
    """A place write is read by the index in the same run (#699): the place
    list is read again whole, and the records naming a place whose names
    changed with it, with no full rebuild (minutes on a large archive)."""

    def test_confirm_place_brings_the_index_up_to_date(self) -> None:
        rc, out = self.run_fha('confirm', 'place', CENSUS_RESIDENCE,
                               '--name', 'Fairview Township')
        self.assertNotEqual(rc, EXIT_FAILURE, out)
        self.assertIn(WRITE_THROUGH_DONE_TEXT, out)
        self.assertNotIn('run `fha index`', out)
        assert_matches_full_rebuild(self, self.root, load_fha_yaml(self.root))

    def test_places_note_and_set_bring_the_index_up_to_date(self) -> None:
        for args in (('places', 'note', 'l-7c1a9f4e22', '--text', 'The depot burned in 1901.'),
                     ('places', 'set', 'l-7c1a9f4e22', '--aka', 'Fair View'),
                     ('places', 'set', 'l-7c1a9f4e22', '--kind', 'cemetery')):
            with self.subTest(args[1]):
                rc, out = self.run_fha(*args)
                self.assertNotEqual(rc, EXIT_FAILURE, out)
                self.assertIn(WRITE_THROUGH_DONE_TEXT, out)
                self.assertNotIn('run `fha index`', out)
                self.assertTrue(index_is_fresh(self.root))
        assert_matches_full_rebuild(self, self.root, load_fha_yaml(self.root))


class NothingWaitsOrRebuilds(_ArchiveCase):

    def test_dry_run_updates_nothing(self) -> None:
        db = self.root / '.cache' / 'index.sqlite'
        before = (db.stat().st_mtime_ns, index_table_rows(db))
        rc, out = self.run_fha('claim', PORTRAIT_CLAIM, '--status', 'accepted', '--dry-run')
        self.assertNotEqual(rc, EXIT_FAILURE, out)
        self.assertNotIn(WRITE_THROUGH_DONE_TEXT, out)
        self.assertEqual(before, (db.stat().st_mtime_ns, index_table_rows(db)))
        self.assertTrue(index_is_fresh(self.root))

    def test_busy_archive_saves_the_write_and_says_how_the_index_catches_up(self) -> None:
        holder = subprocess.Popen(
            [sys.executable, '-c', _HOLDER, str(TOOLS), str(self.root)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(holder.stdout.readline().strip(), 'held')
            rc, out = self.run_fha('claim', PORTRAIT_CLAIM, '--status', 'accepted')
        finally:
            holder.stdin.close()
            holder.wait(timeout=30)
            holder.stdout.close()
        self.assertEqual(rc, 0, out)
        self.assertIn('status suggested -> accepted', out)
        self.assertIn(WRITE_THROUGH_BUSY_TEXT, out)
        self.assertNotIn('Reminder: run `fha index`', out)
        record = next(self.root.glob('sources/photos/*_s-a4pr5tpsmt.md'))
        self.assertIn('status: accepted', record.read_text(encoding='utf-8'))
        self.assertFalse(index_is_fresh(self.root))
        # `fha index --changed` then brings it level with a full rebuild.
        rc, out = self.run_fha('index', '--changed')
        self.assertEqual(rc, 0, out)
        assert_matches_full_rebuild(self, self.root)

    def test_ctrl_c_while_catching_up_still_reports_the_write(self) -> None:
        original = index.update_index

        def interrupted(*args, **kwargs):
            raise KeyboardInterrupt
        index.update_index = interrupted
        try:
            rc, out = self.run_fha('claim', PORTRAIT_CLAIM, '--status', 'accepted')
        finally:
            index.update_index = original
        self.assertEqual(rc, 0, out)
        self.assertIn('status suggested -> accepted', out)
        self.assertIn(WRITE_THROUGH_STOPPED_TEXT, out)
        self.assertNotIn('Reminder: run `fha index`', out)
        self.assertFalse(index_is_fresh(self.root))
        rc, out = self.run_fha('index', '--changed')
        self.assertEqual(rc, 0, out)
        assert_matches_full_rebuild(self, self.root)

    def test_write_during_another_sessions_full_rebuild_reads_stale(self) -> None:
        # Another session's `fha index` has already read the sources when a
        # claim is accepted here. The rebuild must not stamp the new file
        # time in beside the old content: the index has to read stale, and
        # `fha index --changed` (what the busy line says) has to catch it up.
        original = index._index_events

        def write_meanwhile(*args, **kwargs):
            done = subprocess.run(
                [sys.executable, str(TOOLS / 'fha.py'), 'claim', PORTRAIT_CLAIM,
                 '--status', 'accepted', '--root', str(self.root)],
                capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertIn(WRITE_THROUGH_BUSY_TEXT, done.stdout + done.stderr)
            return original(*args, **kwargs)
        index._index_events = write_meanwhile
        try:
            with heavy_run_lock(self.root, 'fha index'):
                index.build_index(self.root, load_fha_yaml(self.root))
        finally:
            index._index_events = original
        self.assertFalse(index_is_fresh(self.root))
        rc, out = self.run_fha('index', '--changed')
        self.assertEqual(rc, 0, out)
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        try:
            status = conn.execute('SELECT status FROM claims WHERE id=?',
                                  (PORTRAIT_CLAIM,)).fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(status, 'accepted')
        assert_matches_full_rebuild(self, self.root)

    def test_index_from_older_tools_is_left_alone(self) -> None:
        db = self.root / '.cache' / 'index.sqlite'
        conn = sqlite3.connect(str(db))
        with conn:
            conn.execute("UPDATE meta SET value='older' WHERE key=?",
                         (index._TOOLS_FINGERPRINT_KEY,))
        conn.close()
        before = index_table_rows(db)
        rc, out = self.run_fha('claim', PORTRAIT_CLAIM, '--status', 'accepted')
        self.assertEqual(rc, 0, out)
        self.assertIn('Reminder: run `fha index`', out)
        self.assertNotIn(WRITE_THROUGH_DONE_TEXT, out)
        self.assertEqual(before, index_table_rows(db))


class NoIndexYet(_ArchiveCase):
    with_index = False

    def test_write_keeps_the_reminder_and_builds_nothing(self) -> None:
        rc, out = self.run_fha('claim', PORTRAIT_CLAIM, '--status', 'accepted')
        self.assertEqual(rc, 0, out)
        self.assertIn('Reminder: run `fha index`', out)
        self.assertNotIn(WRITE_THROUGH_DONE_TEXT, out)
        self.assertFalse((self.root / '.cache' / 'index.sqlite').exists())

    def test_process_without_an_index_builds_nothing(self) -> None:
        _drop_in_inbox(self.root)
        rc, out = self.run_fha('process', 'inbox/aunt-ruth-letter.txt')
        self.assertEqual(rc, 0, out)
        self.assertNotIn(WRITE_THROUGH_DONE_TEXT, out)
        self.assertFalse((self.root / '.cache' / 'index.sqlite').exists())


if __name__ == '__main__':
    unittest.main()
