"""
test_site_merged_record.py - the family site after two records become one
(SPEC §9 "Merged sources", TOOLING §12).

What the owner gets: he joins two records of Thomas Hartley's portrait with
`fha source merge`, and every page still reads as it did. A citation of the
record that went is a number that opens the kept record, a link with words
keeps them, the picture in the written story keeps its place and its caption,
and Thomas's portrait stays. Before, each of these was gone from the site
until he had changed the code by hand everywhere: "there is  in the album".

The archive is a copy of example-archive with a second record of the portrait.

Run: py -3.14 -m pytest tests/test_site_merged_record.py -q
"""

from __future__ import annotations

import contextlib
import hashlib
import re
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import source  # noqa: E402
from _lib import EXIT_CLEAN, load_fha_yaml, scan_order  # noqa: E402
from photoindex import _DDL, _select_group_primary  # noqa: E402
from test_site_changed import (  # noqa: E402
    _ArchiveCase, _quiet, index_mod, site, write_photo_catalog,
)

THOMAS = 'p-de957bcda1'
THOMAS_FILE = ('people/040 Thomas Edward Hartley [Calvin + Ethel + Frances]/'
               f'hartley__thomas_edward_{THOMAS}.md')
STORY = 'stories/how-the-hartleys-came-to-fairview.html'
STORY_FILE = 'notes/narratives/how-the-hartleys-came-to-fairview.md'


def one_group(conn: sqlite3.Connection, sid: str, main: str, other: str) -> None:
    """The photo catalog keeps the photos of one record as one group, with
    the first plain name as its main picture."""
    conn.execute('UPDATE photos SET source_id = ?, group_id = ? WHERE path IN (?, ?)',
                 (sid, f'SOURCE:{sid}', main, other))
    conn.execute('UPDATE photos SET is_primary = 0 WHERE path = ?', (other,))
    conn.execute('DELETE FROM photo_groups WHERE primary_path IN (?, ?)', (main, other))
    conn.execute('INSERT INTO photo_groups(group_id, primary_path, file_count) VALUES (?, ?, 2)',
                 (f'SOURCE:{sid}', main))


class MergedRecordTests(_ArchiveCase):
    """The studio's record of the portrait is folded into the album card's."""

    photos = True
    KEPT, GONE = 's-7b3k9m2q4t', 's-a4pr5tpsmt'
    PICTURE = 'photos/thomas-hartley-portrait.jpg'

    def prepare_archive(self) -> None:
        self.write(f'sources/photos/thomas-hartley-cabinet-card_{self.KEPT}.md', (
            f'---\nid: {self.KEPT}\naliases: [{self.KEPT}]\ntitle: Cabinet card of Thomas Edward Hartley\n'
            f'source_type: photo\npeople:\n  - "[[{THOMAS}|Thomas Edward Hartley]]"\n'
            f'files:\n  - file: {self.PICTURE}\n---\n\n## Notes\nFrom the album Frances kept.\n'))
        self.edit(THOMAS_FILE, 'profile_photo: thomas-hartley-portrait.jpg', f'profile_photo: {self.GONE}')
        self.edit(THOMAS_FILE, 'He married [[p-cd795c61e0|Margaret A. Cole]]', (
            f'He sat for a portrait about 1895 [[{self.GONE}]], and there is [[{self.GONE}|a card of it]] '
            'in the album. He married [[p-cd795c61e0|Margaret A. Cole]]'))
        self.edit(STORY_FILE, 'sources:\n', f'sources:\n  - "[[{self.GONE}]]"\n')

    def merge(self) -> None:
        with mock.patch.object(source, '_merge_read_keywords', lambda path: [f'SOURCE: {self.GONE}']), \
                mock.patch.object(source, '_merge_write_keywords', lambda path, **change: None):
            code = _quiet(source._standalone_main, ['merge', self.KEPT, self.GONE, '--root', str(self.root)])
        self.assertEqual(code, EXIT_CLEAN)
        self.assertEqual(list((self.root / 'sources').rglob(f'*_{self.GONE}.md')), [])

    def scan(self) -> None:
        """`fha photoindex`, which reads the code the merge put into the photo."""
        write_photo_catalog(self.root)
        conn = sqlite3.connect(self.root / '.cache' / 'photos.sqlite')
        with conn:
            conn.execute('UPDATE photos SET source_id = ?, group_id = ? WHERE source_id = ?',
                         (self.KEPT, f'SOURCE:{self.KEPT}', self.GONE))
            conn.execute('UPDATE photo_groups SET group_id = ? WHERE group_id = ?',
                         (f'SOURCE:{self.KEPT}', f'SOURCE:{self.GONE}'))
        conn.close()

    def quick(self) -> None:
        result = _quiet(site.run_site, self.root, self.out, changed=True)
        self.assertEqual(result['status'], 'ok', result['messages'])
        self.assertNotIn('matched no publishable photo', '\n'.join(result['messages']))
        self.assert_matches_full()

    def page(self, rel: str) -> str:
        return (self.out / rel).read_text(encoding='utf-8')

    def reads(self) -> dict[str, str]:
        """What his page and the story show where they name the record: the
        sentence with its links, the picture with its caption, his portrait,
        and the record in the story's own list."""
        his, story = self.page(f'persons/{THOMAS}.html'), self.page(STORY)
        portrait = re.search(r'<img[^>]*src="\.\./(media/profiles/[^"]+)"', his)
        figure = re.search(r'<figure class="embed">.*?src="\.\./([^"]+)".*?(<figcaption>.*?)</figure>', story, re.S)
        return {
            'sentence': re.search(r'He sat for a portrait.*?in the album\.', his, re.S).group(),
            'portrait': self.copy_of(portrait.group(1)) if portrait else '',
            'picture': f'{self.copy_of(figure.group(1))} {figure.group(2)}' if figure else '',
            'listed': ' '.join(sorted(set(re.findall(rf'sources/({self.KEPT}|{self.GONE})\.html', story)))),
        }

    def copy_of(self, rel: str) -> str:
        """A web copy's place and what is in it, which says which photo it is
        of: the place comes from the words that name the photo."""
        return f'{rel} {hashlib.sha256((self.out / rel).read_bytes()).hexdigest()}'

    def test_every_page_reads_as_it_did_and_opens_the_record_that_was_kept(self) -> None:
        before = self.reads()
        self.assertIn(f'sources/{self.GONE}.html">a card of it</a>', before['sentence'])
        self.assertIn('Thomas Edward Hartley, about 1895</figcaption>', before['picture'])
        self.assertEqual(before['listed'], self.GONE)
        self.assertTrue(before['portrait'])
        self.merge()
        after = {k: v.replace(self.GONE, self.KEPT).replace(
            'Studio portrait of Thomas Edward Hartley, circa 1895', 'Cabinet card of Thomas Edward Hartley')
            for k, v in before.items()}
        self.quick()                    # right after it, the photo catalog out of date
        self.assertEqual(self.reads(), after)
        self.scan()
        self.quick()
        self.assertEqual(self.reads(), after)


class AlbumPagesOwnPictureTests(MergedRecordTests):
    """The album page lists Thomas's portrait before the Bradfords' house, and
    his page shows the house by the album page's own code. Joined with the
    studio's record of the portrait, that caption keeps the house."""

    HOUSE = 'photos/bradford-home-1954.jpg'

    def prepare_archive(self) -> None:
        super().prepare_archive()
        self.edit(f'sources/photos/thomas-hartley-cabinet-card_{self.KEPT}.md',
                  f'  - file: {self.PICTURE}\n', f'  - file: {self.PICTURE}\n  - file: {self.HOUSE}\n')
        self.edit(THOMAS_FILE, '\n## Stories\n', f'\n![[{self.KEPT}|The Bradford home]]\n\n## Stories\n')

    def scan(self) -> None:
        super().scan()
        with contextlib.closing(sqlite3.connect(self.root / '.cache' / 'photos.sqlite')) as conn, conn:
            one_group(conn, self.KEPT, self.HOUSE, self.PICTURE)

    def reads(self) -> dict[str, str]:
        [house] = [m for m in re.finditer(r'<figure class="embed">.*?src="\.\./([^"]+)".*?</figure>',
                                          self.page(f'persons/{THOMAS}.html'), re.S)
                   if 'The Bradford home' in m.group()]
        return super().reads() | {'house': self.copy_of(house.group(1))}


class PlacedPictureTests(unittest.TestCase):
    """He puts a photo in a story by the code of its record,
    `![[s-…|caption]]`, and later joins that record to another. Whichever of
    the two he keeps, each code still shows the picture it showed on that day,
    so no caption ends up under another photo."""

    A, B, C = 's-7b3k9m2q4t', 's-a4pr5tpsmt', 's-4f5f215e60'
    HOUSE, PORCH = 'photos/house.jpg', 'photos/porch.jpg'
    NAMESAKE = 'photos/page-1.jpg'

    def archive(self, records: dict[str, list[str]], carried: dict[str, str], *, scanned: bool = True,
                said: dict[str, str] | None = None) -> None:
        """A new archive with these records, {code: the files it lists}.
        `carried` is the code that is in each photo, `said` what a record says
        of a file. A file holds its own first path, so a renamed one can still
        be told."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root, self.codes, self.carried = Path(tmp.name), list(records), dict(carried)
        (self.root / 'fha.yaml').write_text(
            'roots:\n  photos: photos\n  documents: documents\n', encoding='utf-8')
        for sid, files in records.items():
            for rel in files:
                (self.root / rel).parent.mkdir(parents=True, exist_ok=True)
                (self.root / rel).write_text(rel, encoding='utf-8')
            self.record(sid).parent.mkdir(parents=True, exist_ok=True)
            self.record(sid).write_text(
                f'---\nid: {sid}\naliases: [{sid}]\ntitle: A letter\nsource_type: other\nfiles:\n'
                + ''.join(f'  - file: {rel}\n' + (f'    {said[rel]}\n' if rel in (said or {}) else '')
                          for rel in files)
                # A line that an assistant once put under the wrong heading.
                + 'merged_from:\n  - {date: 2026-11-20, by: an assistant, task: claims}\n'
                '---\n\n## Claims\n```yaml\n```\n', encoding='utf-8', newline='\n')
        if scanned:
            self.scan()

    def record(self, sid: str) -> Path:
        return self.root / f'sources/other/letter_{sid}.md'

    def scan(self) -> None:
        """`fha photoindex`: the photos of one code are one group."""
        path = self.root / '.cache/photos.sqlite'
        path.parent.mkdir(exist_ok=True)
        path.unlink(missing_ok=True)
        with contextlib.closing(sqlite3.connect(path)) as conn, conn:
            conn.executescript(_DDL)
            for sid in set(self.carried.values()):
                group = sorted(p for p, code in self.carried.items() if code == sid)
                conn.executemany(
                    'INSERT INTO photos(path, mtime, size, source_id, group_id, is_primary) VALUES (?,1,1,?,?,?)',
                    [(p, sid, f'SOURCE:{sid}', int(p == _select_group_primary(group))) for p in group])

    def merge(self, kept: str, gone: str) -> None:
        def keywords(path) -> list[str]:
            return [f'SOURCE: {code}' for p, code in self.carried.items() if self.root / p == Path(path)]
        with mock.patch.object(source, '_merge_read_keywords', keywords), \
                mock.patch.object(source, '_merge_write_keywords', lambda path, **change: None):
            code = _quiet(source._standalone_main, ['merge', kept, gone, '--root', str(self.root)])
        self.assertEqual(code, EXIT_CLEAN)
        self.carried = {p: kept if code == gone else code for p, code in self.carried.items()}

    @contextlib.contextmanager
    def builder(self, *, catalog: bool, withheld: str | None = None):
        """The builder of the owner's own copy, or of the shared one, which
        leaves out the photo `withheld`."""
        config = load_fha_yaml(self.root)
        _quiet(index_mod.build_index, self.root, config)
        with contextlib.closing(sqlite3.connect(self.root / '.cache/index.sqlite')) as conn:
            conn.row_factory = sqlite3.Row
            builder = site._SiteBuilder(conn, self.root, config, self.root / 'site', linked=not withheld)
            with contextlib.closing(builder), mock.patch.object(builder, '_open_photos'):
                _quiet(builder.prepare)
                if catalog:
                    builder.photos_conn = sqlite3.connect(self.root / '.cache/photos.sqlite')
                    builder.photos_conn.row_factory = sqlite3.Row
                public = builder._photo_is_public
                builder._photo_is_public = lambda path: path != withheld and public(path)
                builder._is_living_tagged_photo = lambda path: path == withheld
                yield builder

    def shown(self, **how) -> dict[str, str]:
        """{code: what is in the picture it shows}."""
        with self.builder(**how) as builder:
            found = {sid: builder._find_image_source(sid) for sid in self.codes}
        return {sid: path.read_text(encoding='utf-8') if path else '' for sid, path in found.items()}

    def check(self, records: dict[str, list[str]], carried: dict[str, str], *merges: tuple[str, str]) -> None:
        for scanned in (True, False):
            self.archive(records, carried, scanned=scanned)
            before = self.shown(catalog=scanned)
            for kept, gone in merges:
                self.merge(kept, gone)
                self.assertEqual(self.shown(catalog=False), before, f'photos not scanned since, {scanned=}')
                if scanned:
                    self.scan()
                    self.assertEqual(self.shown(catalog=True), before, 'photos scanned since')

    def letter(self, sid: str) -> list[str]:
        return [f'documents/other/letter_{sid}/letter-page-{n}.jpg' for n in (1, 2)]

    def test_each_code_shows_what_it_did(self) -> None:
        a, b, house, porch = self.A, self.B, self.HOUSE, self.PORCH
        for case, records, carried in (
                ('a letter filed twice', {a: self.letter(a), b: self.letter(b)}, {}),
                ('an album page, and a record of one photo on it', {a: [porch, house], b: [house]},
                 {porch: a, house: b}),
                ('each photo carries the code of the other record', {a: [house, porch], b: [porch, house]},
                 {house: b, porch: a}),
                ('two photos of one name', {a: ['photos/1950/scan1.jpg'], b: ['photos/1880/scan1.jpg']},
                 {'photos/1950/scan1.jpg': a, 'photos/1880/scan1.jpg': b}),
                ('a scan and a photo of one name',
                 {a: [f'documents/other/letter_{a}/page-1.jpg'], b: [house], self.C: [self.NAMESAKE]},
                 {house: b, self.NAMESAKE: self.C}),
        ):
            for kept, gone in ((a, b), (b, a)):
                with self.subTest(case=case, kept=kept):
                    self.check(records, carried, (kept, gone))

    def test_through_two_joins(self) -> None:
        a, b, c = self.A, self.B, self.C
        for case, records, carried, second in (
                ('an album page, and two records of one photo on it',
                 {a: [self.PORCH], b: [self.HOUSE], c: [self.HOUSE]}, {self.PORCH: a, self.HOUSE: b}, (a, c)),
                ('three scans, the second time into the third',
                 {s: [f'documents/other/{n}-letter_{s}.jpg'] for n, s in zip('zxy', (a, b, c))}, {}, (c, a)),
        ):
            with self.subTest(case=case):
                self.check(records, carried, (a, b), second)

    def joined(self, porch: str = PORCH, house: str = HOUSE) -> None:
        """The record of the porch, with the house's joined to it."""
        self.archive({self.A: [porch], self.B: [house]}, {porch: self.A, house: self.B})
        self.merge(self.A, self.B)

    def edit(self, old: str, new: str) -> None:
        text = self.record(self.A).read_text(encoding='utf-8')
        self.assertEqual(text.count(old), 1)
        self.record(self.A).write_text(text.replace(old, new), encoding='utf-8')

    def test_a_photo_moved_since(self) -> None:
        for porch, house in ((self.PORCH, self.HOUSE), ('photos/1950/scan1.jpg', 'photos/1880/scan1.jpg')):
            with self.subTest(house=house):
                self.joined(porch, house)
                moved = house.replace('photos/', 'photos/fairview/')
                (self.root / moved).parent.mkdir(parents=True)
                (self.root / house).rename(self.root / moved)
                self.edit(f'  - file: {house}\n', f'  - file: {moved}\n')
                self.carried[moved] = self.carried.pop(house)
                self.scan()
                for catalog in (False, True):
                    self.assertEqual(self.shown(catalog=catalog), {self.A: porch, self.B: house})

    def test_a_photo_moved_and_its_record_not_told_yet(self) -> None:
        """`fha photoindex` has read it in its new folder."""
        self.joined()
        moved = 'photos/fairview/House.jpg'
        (self.root / moved).parent.mkdir()
        (self.root / self.HOUSE).rename(self.root / moved)
        self.carried[moved] = self.carried.pop(self.HOUSE)
        self.scan()
        self.assertEqual(self.shown(catalog=True), {self.A: self.PORCH, self.B: self.HOUSE})

    def test_a_photo_renamed_in_a_photo_program(self) -> None:
        """The record still has the old name. `fha photoindex` has read the
        code in the file, so that is the photo, not its back."""
        rose, back, renamed = 'photos/rose.jpg', 'photos/rose-back.jpg', 'photos/mary.jpg'
        self.archive({self.A: [rose, back]}, {rose: self.A, back: self.A},
                     said={rose: 'is_primary: true', back: 'role: back'})
        (self.root / rose).rename(self.root / renamed)
        self.carried[renamed] = self.carried.pop(rose)
        self.scan()
        self.assertEqual(self.shown(catalog=True), {self.A: rose})

    def test_the_shared_site_leaves_it_out(self) -> None:
        """Nothing is shown then, never another picture under its caption."""
        self.joined()
        for catalog in (False, True):
            self.assertEqual(self.shown(catalog=catalog, withheld=self.HOUSE), {self.A: self.PORCH, self.B: ''})

    def test_he_deletes_the_poorer_scan(self) -> None:
        """Both codes show the one that is left, not a photo of the same name
        from another year."""
        self.joined()
        other = 'photos/2001/house.jpg'
        (self.root / other).parent.mkdir()
        (self.root / other).write_text(other, encoding='utf-8')
        self.carried[other] = ''
        (self.root / self.HOUSE).unlink()
        del self.carried[self.HOUSE]
        self.scan()
        for listed in (True, False):
            if not listed:
                self.edit(f'  - file: {self.HOUSE}\n', '')
            for catalog in (False, True):
                with self.subTest(listed=listed, catalog=catalog):
                    self.assertEqual(self.shown(catalog=catalog), {self.A: self.PORCH, self.B: self.PORCH})

    def test_the_picture_its_page_opens_with(self) -> None:
        """That is the main photo of the record, not its back, a second print
        or a crop, though their names sort first. Nor is it another photo that
        was added later, which the catalog has first by its name."""
        rose = [f'photos/rose{tail}.jpg' for tail in ('', '-back', '-b', '-crop')]
        added = ['photos/thomas.jpg', 'photos/barn.jpg']
        for main, files, scanned in ((rose[0], rose, False), (rose[0], rose[::-1], False), (added[0], added, True)):
            with self.subTest(files=files):
                self.archive({self.A: files, self.B: [self.HOUSE]},
                             {**dict.fromkeys(files, self.A), self.HOUSE: self.B},
                             scanned=scanned, said={main: 'is_primary: true'})
                then = {self.A: main, self.B: self.HOUSE}
                self.assertEqual(self.shown(catalog=scanned), then)
                self.merge(self.A, self.B)
                self.assertEqual(self.shown(catalog=False), then)
                self.scan()
                self.assertEqual(self.shown(catalog=True), then)

    def test_a_photo_and_its_back_joined_to_typed_notes(self) -> None:
        """The notes had no picture. Their page now opens with the photo, as
        the photo's own page did, and so does either code."""
        notes, rose, back = 'documents/other/notes.md', 'photos/rose.jpg', 'photos/rose-back.jpg'
        self.assertEqual(scan_order([(False, 'back'), (False, ''), (False, 'envelope')]), [1, 0, 2])
        for main, other, role in ((rose, back, 'back'), (self.PORCH, self.HOUSE, 'page-2')):
            with self.subTest(main=main):
                self.archive({self.A: [notes], self.B: [other, main]}, {main: self.B, other: self.B}, scanned=False,
                             said={**dict.fromkeys((notes, main), 'is_primary: true'), other: f'role: {role}'})
                self.assertEqual(self.shown(catalog=False), {self.A: '', self.B: main})
                self.merge(self.A, self.B)
                self.assertEqual(self.shown(catalog=False), {self.A: main, self.B: main})
                self.scan()
                self.assertEqual(self.shown(catalog=True), {self.A: main, self.B: main})

    def test_a_picture_joined_to_typed_notes_first(self) -> None:
        """The record of Thomas's photo is joined to typed notes, which have
        no picture, and later so is the record of a barn. His code never comes
        to show the barn."""
        notes, thomas, barn = 'documents/other/notes.md', 'photos/thomas.jpg', 'photos/barn.jpg'
        self.archive({self.A: [notes], self.B: [thomas], self.C: [barn]}, {thomas: self.B, barn: self.C})
        for gone in (self.B, self.C):
            self.merge(self.A, gone)
            self.scan()
        for catalog in (False, True):
            self.assertEqual(self.shown(catalog=catalog), {self.A: thomas, self.B: thomas, self.C: barn})

    def test_no_false_warning_until_the_photos_are_read_again(self) -> None:
        """The catalog still gives the photo the code of the record that went."""
        self.joined()
        with self.builder(catalog=True, withheld='none') as builder:
            for sid in self.codes:
                self.assertIsNotNone(builder._resolve_image_source(sid, 'a portrait'))
            self.assertEqual([m for m in builder.messages if 'because you placed it there' in m], [])


if __name__ == '__main__':
    unittest.main()
