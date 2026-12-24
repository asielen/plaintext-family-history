"""
test_photo_captions_stay.py - the photo catalog stays in use while facts are
accepted.

Nearly every command writes a record and the index. Each of them used to make
the photo catalog count as out of date, so `fha find --text` left the photo
captions out, and tagging a photo was refused, until somebody ran
`fha photoindex`. The catalog takes only three things from the records: whom a
name on a face stands for, the people a photographed source lists, and which of
the people named there have a record. These tests hold it to exactly those: a
change that leaves them alone leaves the catalog in use, and one that touches
them still makes it out of date.

Synthetic tmp archives only.
"""

import contextlib
import io
import os
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import _lib
import fha
import photoindex
from _lib import EXIT_FAILURE, load_fha_yaml, photoindex_status

THOMAS, MARGARET, RUTH, EDITH = ('p-aaaaaaaaaa', 'p-bbbbbbbbbb', 'p-cccccccccc', 'p-dddddddddd')
PORTRAIT, CENSUS = 's-1111111111', 's-2222222222'


def _person(pid: str, name: str, **more: str) -> str:
    extra = ''.join(f'{key}: {value}\n' for key, value in more.items())
    return f'---\nid: {pid}\nname: {name}\nliving: false\ntier: stub\n{extra}---\n\n# {name}\n'


def _source(sid: str, title: str, kind: str, people: str, claim: str, about: str) -> str:
    return (f'---\nid: {sid}\ntitle: {title}\nsource_type: {kind}\npeople: [{people}]\n---\n\n'
            f'## Claims\n```yaml\n- id: {claim}\n  type: residence\n  value: Lived at Fairview\n'
            f'  persons: [{about}]\n  roles: {{resident: [{about}]}}\n  date: 1902\n'
            '  status: suggested\n  confidence: medium\n```\n\n## Notes\nNothing more.\n')


class CaptionsStayTests(unittest.TestCase):

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / 'archive'
        self.put('fha.yaml', 'name: Captions\n')
        self.put('places/places.yaml', '[]\n')
        self.put(f'people/stubs/hartley__thomas_{THOMAS}.md',
                 _person(THOMAS, 'Thomas Hartley', face_tags='["Tom H."]'))
        self.put(f'people/stubs/hartley__margaret_{MARGARET}.md', _person(MARGARET, 'Margaret Hartley'))
        self.put(f'people/stubs/cole__ruth_{RUTH}.md', _person(RUTH, 'Ruth Cole'))
        self.put(f'sources/photos/portrait_{PORTRAIT}.md', _source(
            PORTRAIT, 'Portrait', 'photograph', f'"{MARGARET}"', 'c-1111111111', MARGARET))
        self.put(f'sources/census/census_{CENSUS}.md', _source(
            CENSUS, 'Census 1900', 'census', f'"{THOMAS}"', 'c-2222222222', THOMAS))
        for name in ('harbor.jpg', 'portrait.jpg', 'picnic.jpg'):
            self.put(f'photos/{name}', 'x')
        long_ago = time.time() - 3600           # so that any edit below is later
        for path in self.root.rglob('*'):
            os.utime(path, (long_ago, long_ago))
        self.enterContext(mock.patch.object(photoindex, '_run_exiftool', self.exiftool))
        self.fha('index')
        self.fha('photoindex')
        self.assertEqual(self.status(), 'fresh')
        self.assertEqual(self.people(), {
            ('photos/harbor.jpg', THOMAS), ('photos/harbor.jpg', MARGARET),
            ('photos/portrait.jpg', MARGARET), ('photos/picnic.jpg', RUTH)})

    def put(self, rel: str, text: str) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
        return path

    @staticmethod
    def exiftool(paths) -> list[dict]:
        faces = [{'Name': 'Tom H.', 'Type': 'Face'}, {'Name': 'Margaret Hartley', 'Type': 'Face'}]
        what = {'harbor.jpg': {'Caption-Abstract': 'At the harbor', 'RegionInfo': {'RegionList': faces}},
                'portrait.jpg': {'Caption-Abstract': 'In her good coat', 'Keywords': [f'SOURCE: {PORTRAIT}']},
                'picnic.jpg': {'Caption-Abstract': 'A picnic', 'Keywords': [RUTH]}}
        return [{'SourceFile': str(p)} | what[Path(p).name] for p in paths]

    def fha(self, *argv: str) -> str:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = fha.main([*argv, '--root', str(self.root)])
        self.assertNotEqual(code, EXIT_FAILURE, out.getvalue())
        return out.getvalue()

    def status(self) -> str:
        return photoindex_status(self.root, load_fha_yaml(self.root))[0]

    def people(self) -> set[tuple[str, str]]:
        with contextlib.closing(sqlite3.connect(self.root / '.cache' / 'photos.sqlite')) as conn:
            return set(conn.execute('SELECT path, person_ref FROM photo_people'))

    def edit(self, rel: str, old: str, new: str) -> None:
        """A change typed by hand."""
        path = self.root / rel
        text = path.read_text(encoding='utf-8')
        self.assertIn(old, text)
        path.write_text(text.replace(old, new), encoding='utf-8')

    def assert_captions_searched(self) -> None:
        said = self.fha('find', '--text', 'harbor')
        self.assertIn('photos/harbor.jpg', said)
        self.assertNotIn('captions not searched', said)
        self.assertEqual(self.status(), 'fresh')

    # ── What leaves the people of the photos alone ───────────────────────────

    def test_an_accepted_fact(self) -> None:
        self.fha('claim', 'c-2222222222', '--status', 'accepted')
        self.assert_captions_searched()

    def test_an_accepted_fact_of_a_photograph(self) -> None:
        self.fha('claim', 'c-1111111111', '--status', 'accepted')
        self.assert_captions_searched()

    def test_a_new_person_who_is_on_no_photo(self) -> None:
        self.fha('person', 'new', 'Edith Cole')
        self.assert_captions_searched()

    def test_a_full_index(self) -> None:
        self.fha('index')
        self.assert_captions_searched()

    def test_a_record_edited_by_hand_once_the_index_has_read_it(self) -> None:
        self.edit(f'people/stubs/hartley__thomas_{THOMAS}.md', '# Thomas Hartley', '# Thomas Hartley\n\nA cooper.')
        self.assertEqual(self.status(), 'stale')
        self.fha('index', '--changed')
        self.assert_captions_searched()

    def test_many_changes_one_after_another(self) -> None:
        self.fha('claim', 'c-2222222222', '--status', 'accepted')
        self.fha('person', 'new', 'Edith Cole')
        self.fha('claim', 'c-1111111111', '--status', 'disputed')
        self.assert_captions_searched()

    def test_a_photo_changed_as_well_is_still_seen(self) -> None:
        self.fha('claim', 'c-2222222222', '--status', 'accepted')
        self.edit('photos/harbor.jpg', 'x', 'xy')
        self.assertEqual(self.status(), 'stale')

    def test_a_photo_taken_away_as_well_is_still_seen(self) -> None:
        self.fha('claim', 'c-2222222222', '--status', 'accepted')
        (self.root / 'photos' / 'picnic.jpg').unlink()
        os.utime(self.root / 'photos', (1, 1))
        self.assertEqual(self.status(), 'stale')

    def test_a_drive_whose_listing_gives_another_time_than_the_photo(self) -> None:
        # Some network and cloud drives do. A scan notes the photo's own time.
        class Listed:
            def __init__(self, entry):
                self.name, self.path, self._entry = entry.name, entry.path, entry

            def stat(self):
                return mock.Mock(st_mtime=self._entry.stat().st_mtime - 0.4)

        walk = _lib._walk_file_entries
        with mock.patch.object(_lib, '_walk_file_entries', lambda *a: (
                (top, dirs, [Listed(entry) for entry in files]) for top, dirs, files in walk(*a))):
            self.assert_captions_searched()
            self.edit('photos/harbor.jpg', 'x', 'xy')
            self.assertEqual(self.status(), 'stale')

    # ── What does change them ────────────────────────────────────────────────

    def assert_out_of_date_until_scanned(self, before: set, *, same_people: bool = False) -> None:
        self.assertEqual(self.status(), 'stale')
        self.assertIn('captions not searched', self.fha('find', '--text', 'harbor'))
        self.fha('photoindex')
        self.assertEqual(self.status(), 'fresh')
        (self.assertEqual if same_people else self.assertNotEqual)(self.people(), before)

    def test_a_face_tag_moved_to_somebody_else(self) -> None:
        before = self.people()
        self.edit(f'people/stubs/hartley__thomas_{THOMAS}.md', 'face_tags: ["Tom H."]\n', '')
        self.edit(f'people/stubs/cole__ruth_{RUTH}.md', 'tier: stub\n', 'tier: stub\nface_tags: ["Tom H."]\n')
        self.fha('index', '--changed')
        self.assert_out_of_date_until_scanned(before)
        self.assertIn(('photos/harbor.jpg', RUTH), self.people())

    def test_a_person_named_like_a_face(self) -> None:
        before = self.people()
        self.put(f'people/stubs/hartley__margaret_{EDITH}.md', _person(EDITH, 'Margaret Hartley'))
        self.fha('index', '--changed')
        self.assert_out_of_date_until_scanned(before)       # two of that name: nobody is guessed

    def test_another_name_that_is_on_a_face(self) -> None:
        before = self.people()
        self.edit(f'people/stubs/cole__ruth_{RUTH}.md', 'tier: stub\n',
                  'tier: stub\nname_variants: ["Margaret Hartley"]\n')
        self.fha('index', '--changed')
        self.assert_out_of_date_until_scanned(before)

    def test_the_people_a_photograph_lists(self) -> None:
        before = self.people()
        self.edit(f'sources/photos/portrait_{PORTRAIT}.md', f'people: ["{MARGARET}"]', f'people: ["{RUTH}"]')
        self.fha('index', '--changed')
        self.assert_out_of_date_until_scanned(before)
        self.assertIn(('photos/portrait.jpg', RUTH), self.people())

    def test_somebody_added_to_a_photograph_who_is_on_another(self) -> None:
        before = self.people()
        self.fha('source', 'set', PORTRAIT, '--add-person', RUTH)
        self.assert_out_of_date_until_scanned(before)

    def filed_as_a_letter(self) -> str:
        """A photo can belong to a source outside sources/photos/."""
        self.fha('claim', 'c-1111111111', '--status', 'accepted')
        record = self.root / f'sources/photos/portrait_{PORTRAIT}.md'
        (self.root / 'sources/letters').mkdir()
        record.rename(self.root / 'sources/letters' / record.name)
        self.fha('index')
        self.assertEqual(self.status(), 'fresh')
        return f'sources/letters/{record.name}'

    def test_the_people_of_a_photograph_filed_elsewhere(self) -> None:
        # Its record is not watched there, so it counts from when the index
        # has read it.
        letter, before = self.filed_as_a_letter(), self.people()
        self.edit(letter, f'people: ["{MARGARET}"]', f'people: ["{RUTH}"]')
        self.fha('index', '--changed')
        self.assert_out_of_date_until_scanned(before)

    def test_a_photograph_filed_elsewhere_that_the_index_has_not_read(self) -> None:
        self.edit(self.filed_as_a_letter(), f'people: ["{MARGARET}"]', f'people: ["{RUTH}"]')
        self.fha('claim', 'c-2222222222', '--status', 'accepted')
        self.assertEqual(self.status(), 'stale')

    def test_a_record_put_back_with_its_old_time(self) -> None:
        # A backup or sync program can do that. The length still tells.
        for rel, old, ruling in (
                (f'people/stubs/hartley__thomas_{THOMAS}.md', 'face_tags: ["Tom H."]\n', 'accepted'),
                (self.filed_as_a_letter(), f'people: ["{MARGARET}"]\n', 'disputed')):
            with self.subTest(rel):
                self.fha('index', '--changed')
                self.fha('photoindex')
                self.fha('claim', 'c-2222222222', '--status', ruling)
                self.assertEqual(self.status(), 'fresh')
                was = (self.root / rel).stat()
                self.edit(rel, old, '')
                os.utime(self.root / rel, ns=(was.st_atime_ns, was.st_mtime_ns))
                self.assertEqual(self.status(), 'stale')

    def test_a_letter_typed_by_hand_that_the_index_has_not_read(self) -> None:
        # The scan opens the letter itself then, so its people are on the photo.
        record = self.root / f'sources/photos/portrait_{PORTRAIT}.md'
        text = record.read_text(encoding='utf-8')
        record.unlink()
        self.fha('index')
        self.fha('photoindex')
        self.assertNotIn(('photos/portrait.jpg', MARGARET), self.people())
        # A photo whose source has no record at all keeps nothing from working.
        self.fha('claim', 'c-2222222222', '--status', 'accepted')
        self.assert_captions_searched()
        self.put(f'sources/letters/{record.name}', text)
        self.fha('photoindex')
        self.assertIn(('photos/portrait.jpg', MARGARET), self.people())
        self.fha('index', '--changed')
        self.fha('photoindex')
        self.fha('claim', 'c-2222222222', '--status', 'disputed')
        self.assert_captions_searched()
        self.assertIn(('photos/portrait.jpg', MARGARET), self.people())

    def test_a_photograph_filed_elsewhere_whose_claims_were_damaged_for_a_while(self) -> None:
        letter, before = self.filed_as_a_letter(), self.people()
        self.edit(letter, '  type: residence\n', '  type: [residence\n')
        self.fha('index', '--changed')
        self.fha('photoindex')
        self.edit(letter, '  type: [residence\n', '  type: residence\n')
        self.fha('index', '--changed')
        self.assertEqual(self.status(), 'stale')
        self.fha('photoindex')
        self.assertEqual((self.status(), self.people()), ('fresh', before))

    # ── The scan and the index read a record the same way ────────────────────

    def test_a_photograph_that_lists_somebody_by_a_merged_record(self) -> None:
        self.put(f'people/stubs/hartley__maggie_{EDITH}.md',
                 _person(EDITH, 'Maggie Hartley', status='merged', merged_into=MARGARET))
        self.edit(f'sources/photos/portrait_{PORTRAIT}.md', f'people: ["{MARGARET}"]', f'people: ["{EDITH}"]')
        self.fha('index', '--changed')
        self.fha('photoindex')
        self.assertIn(('photos/portrait.jpg', MARGARET), self.people())
        self.fha('source', 'set', PORTRAIT, '--add-person', MARGARET, '--remove-person', EDITH)
        self.assert_captions_searched()
        self.assertIn(('photos/portrait.jpg', MARGARET), self.people())

    def test_a_link_typed_without_quotes(self) -> None:
        self.edit(f'sources/photos/portrait_{PORTRAIT}.md', f'people: ["{MARGARET}"]', 'people: [[Ruth Cole]]')
        self.fha('index', '--changed')
        self.fha('photoindex')
        self.assertIn(('photos/portrait.jpg', RUTH), self.people())
        self.edit(f'sources/photos/portrait_{PORTRAIT}.md', 'people: [[Ruth Cole]]', 'people: ["[[Ruth Cole]]"]')
        self.fha('index', '--changed')
        self.assert_captions_searched()
        self.assertIn(('photos/portrait.jpg', RUTH), self.people())

    def test_a_person_who_is_no_longer_there(self) -> None:
        before = self.people()
        (self.root / f'people/stubs/cole__ruth_{RUTH}.md').unlink()
        self.assertEqual(self.status(), 'stale')            # the index still has them
        self.fha('index', '--changed')
        # Named by a keyword inside the photo, which stays: the same rows.
        self.assert_out_of_date_until_scanned(before, same_people=True)

    def test_a_change_the_index_has_not_read(self) -> None:
        self.fha('claim', 'c-2222222222', '--status', 'accepted')
        self.edit(f'sources/photos/portrait_{PORTRAIT}.md', f'people: ["{MARGARET}"]', f'people: ["{RUTH}"]')
        self.assertEqual(self.status(), 'stale')

    # ── When it cannot be known ──────────────────────────────────────────────

    def test_a_catalog_made_by_older_tools(self) -> None:
        with contextlib.closing(sqlite3.connect(self.root / '.cache' / 'photos.sqlite')) as conn, conn:
            conn.execute("DELETE FROM meta WHERE key = 'people_from_records'")
        self.assertEqual(self.status(), 'fresh')
        self.fha('claim', 'c-2222222222', '--status', 'accepted')
        self.assertEqual(self.status(), 'stale')
        self.fha('photoindex')
        self.fha('claim', 'c-2222222222', '--status', 'disputed')
        self.assertEqual(self.status(), 'fresh')

    def test_a_scan_made_while_the_index_was_behind(self) -> None:
        # The scan reads the record itself and the names from the index, so
        # what it worked out is not what the index says later.
        self.edit(f'sources/photos/portrait_{PORTRAIT}.md', f'people: ["{MARGARET}"]', f'people: ["{RUTH}"]')
        self.fha('photoindex')
        self.edit(f'sources/photos/portrait_{PORTRAIT}.md', f'people: ["{RUTH}"]', f'people: ["{MARGARET}"]')
        self.fha('index', '--changed')
        self.assertEqual(self.status(), 'stale')

    def test_an_index_other_tools_made(self) -> None:
        self.fha('claim', 'c-2222222222', '--status', 'accepted')
        with contextlib.closing(sqlite3.connect(self.root / '.cache' / 'index.sqlite')) as conn, conn:
            conn.execute("UPDATE meta SET value = 'others' WHERE key = 'tools_fingerprint'")
        self.assertEqual(self.status(), 'stale')

    def test_an_index_that_no_longer_says_what_it_read(self) -> None:
        self.fha('claim', 'c-2222222222', '--status', 'accepted')
        _lib.index_manifest_path(self.root).unlink()
        self.assertEqual(self.status(), 'stale')

    def test_an_index_that_is_gone(self) -> None:
        self.fha('claim', 'c-2222222222', '--status', 'accepted')
        self.edit(f'people/stubs/hartley__thomas_{THOMAS}.md', '# Thomas Hartley', '# Thomas')
        (self.root / '.cache' / 'index.sqlite').unlink()
        self.assertEqual(self.status(), 'stale')


if __name__ == '__main__':
    unittest.main()
