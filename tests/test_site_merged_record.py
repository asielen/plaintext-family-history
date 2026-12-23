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
from _lib import EXIT_CLEAN, load_fha_yaml, pictures_of_code  # noqa: E402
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


class KeptRecordOfSeveralPhotosTests(MergedRecordTests):
    """The kept record is of an album page: it lists the Bradfords' house
    before the portrait both records have. The story's picture and Thomas's
    portrait stay his."""

    HOUSE = 'photos/bradford-home-1954.jpg'

    def prepare_archive(self) -> None:
        super().prepare_archive()
        self.edit(f'sources/photos/thomas-hartley-cabinet-card_{self.KEPT}.md',
                  'files:\n', f'files:\n  - file: {self.HOUSE}\n')

    def scan(self) -> None:
        super().scan()
        with contextlib.closing(sqlite3.connect(self.root / '.cache' / 'photos.sqlite')) as conn, conn:
            one_group(conn, self.KEPT, self.HOUSE, self.PICTURE)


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


class AnotherPhotoComesOverTests(MergedRecordTests):
    """The other way round: the studio's record is kept, and a photo of the
    Bradfords' house, which sorts first, comes over from the album card's."""

    KEPT, GONE = 's-a4pr5tpsmt', 's-7b3k9m2q4t'
    HOUSE = 'photos/bradford-home-1954.jpg'

    def prepare_archive(self) -> None:
        self.write(f'sources/photos/thomas-hartley-cabinet-card_{self.GONE}.md', (
            f'---\nid: {self.GONE}\naliases: [{self.GONE}]\ntitle: Album page\nsource_type: photo\n'
            f'people:\n  - "[[{THOMAS}|Thomas Edward Hartley]]"\nfiles:\n  - file: {self.HOUSE}\n---\n'))
        self.edit(THOMAS_FILE, 'profile_photo: thomas-hartley-portrait.jpg', f'profile_photo: {self.KEPT}')

    def shown(self) -> list[str]:
        """What is in his portrait and in the story's picture."""
        his, story = self.page(f'persons/{THOMAS}.html'), self.page(STORY)
        return [self.copy_of(re.search(pattern, page, re.S).group(1)).split()[1] for pattern, page in (
            (r'src="\.\./(media/profiles/[^"]+)"', his),
            (r'<figure class="embed">.*?src="\.\./([^"]+)"', story))]

    def test_every_page_reads_as_it_did_and_opens_the_record_that_was_kept(self) -> None:
        before = self.shown()
        self.merge()
        self.quick()
        self.assertEqual(self.shown(), before)
        self.scan()
        with contextlib.closing(sqlite3.connect(self.root / '.cache' / 'photos.sqlite')) as conn, conn:
            one_group(conn, self.KEPT, self.HOUSE, self.PICTURE)
        self.quick()
        self.assertEqual(self.shown(), before)


class PicturesOfACodeTests(unittest.TestCase):
    """`_lib.pictures_of_code`: which of the kept record's pictures each code
    means. The card's record `s-gone` was joined to the album page's
    `s-kept`; `after` is what the page lists now."""

    KEPT, GONE, FIRST = 's-7b3k9m2q4t', 's-a4pr5tpsmt', 's-4f5f215e60'

    def meant(self, listed: list[str], *merges: dict) -> dict[str, list[str]]:
        meta = {'id': self.KEPT, 'files': [{'file': f} for f in listed], 'merged_from': list(merges)}
        return {code: pictures_of_code(meta, code, listed)
                for code in (self.KEPT, *(m['source'] for m in merges if 'source' in m))}

    @staticmethod
    def joined(source: str, *files: str | tuple[str, str], both: tuple[str, ...] = ()) -> dict:
        pairs = [f if isinstance(f, tuple) else (f, f) for f in files]
        return {'source': source, 'files': [
            {'from': was, 'to': to, **({'both': True} if to in both else {})} for was, to in pairs]}

    def test_each_code_means_the_pictures_its_record_listed(self) -> None:
        house, card, back = 'photos/house.jpg', 'photos/card.jpg', 'photos/back.jpg'
        for case, listed, merge, kept, gone in (
                ('the card came over', [house, card], self.joined(self.GONE, card), [house], [card]),
                ('both listed the card, last on the page', [house, card],
                 self.joined(self.GONE, card, both=(card,)), [house, card], [card]),
                ('both listed it, and one more came', [card, back],
                 self.joined(self.GONE, card, back, both=(card,)), [card], [card, back]),
                ('one was added to the page since', [card, back, house],
                 self.joined(self.GONE, card, back, both=(card,)), [card, house], [card, back]),
                ('joined before the note said which both listed', [card, back],
                 self.joined(self.GONE, card, back), [card], [card, back]),
                ('the card is no longer listed', [house], self.joined(self.GONE, card), [house], [house]),
        ):
            with self.subTest(case=case):
                self.assertEqual(self.meant(listed, merge), {self.KEPT: kept, self.GONE: gone})

    def test_two_photos_of_one_name_are_told_apart_by_their_folder(self) -> None:
        mine, theirs = 'photos/1950/scan0001.jpg', 'photos/1880/scan0001.jpg'
        self.assertEqual(self.meant([mine, theirs], self.joined(self.GONE, theirs)),
                         {self.KEPT: [mine], self.GONE: [theirs]})

    def test_a_photo_moved_since_is_known_by_its_name(self) -> None:
        self.assertEqual(self.meant(['photos/house.jpg', 'photos/hartley/Card.JPG'],
                                    self.joined(self.GONE, 'photos/card.jpg')),
                         {self.KEPT: ['photos/house.jpg'], self.GONE: ['photos/hartley/Card.JPG']})

    def test_through_a_second_merge_and_a_note_that_is_not_one(self) -> None:
        # The clipping's record was joined to the letter's, and that to the register's,
        # whose own scan went into the new folder with the other two.
        was, now = 'documents/letter', 'documents/other/register'
        letter, clipping = f'{was}/z-letter_{self.GONE}.jpg', f'{was}/a-clipping_{self.GONE}.jpg'
        first = self.joined(self.FIRST, (f'{was}/a-clipping_{self.FIRST}.jpg', clipping))
        register = f'{now}/register_{self.KEPT}.jpg'
        then = [f'{now}/z-letter_{self.KEPT}.jpg', f'{now}/a-clipping_{self.KEPT}.jpg']
        second = self.joined(self.GONE, (f'documents/other/register_{self.KEPT}.jpg', register),
                             (letter, then[0]), (clipping, then[1]))
        pass_note = {'date': '2026-11-20', 'by': 'an assistant', 'task': 'claims'}
        self.assertEqual(self.meant([register, *then], first, pass_note, second),
                         {self.KEPT: [register], self.FIRST: [then[1]], self.GONE: [then[0]]})


class PlacedPictureTests(unittest.TestCase):
    """Which file `![[s-…]]` shows, for scans kept under `documents/`, which
    a merge moves into one folder and names for the kept record."""

    REGISTER, LETTER, CLIPPING = 's-7b3k9m2q4t', 's-a4pr5tpsmt', 's-4f5f215e60'

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / 'fha.yaml').write_text(
            'roots:\n  photos: photos\n  documents: documents\n', encoding='utf-8')
        for sid, slug in ((self.REGISTER, 'a-register'), (self.LETTER, 'b-letter'),
                          (self.CLIPPING, 'c-clipping')):
            scan = self.root / f'documents/other/{slug}_{sid}.jpg'
            scan.parent.mkdir(parents=True, exist_ok=True)
            scan.write_bytes(f'the scan of {sid}'.encode())
            record = self.root / f'sources/other/{slug}_{sid}.md'
            record.parent.mkdir(parents=True, exist_ok=True)
            record.write_text(
                f'---\nid: {sid}\naliases: [{sid}]\ntitle: {slug}\nsource_type: other\nfiles:\n'
                f'  - file: documents/other/{slug}_{sid}.jpg\n    is_primary: true\n---\n\n'
                '## Claims\n```yaml\n```\n', encoding='utf-8', newline='\n')

    def merge(self, kept: str, gone: str) -> None:
        with mock.patch.object(source, '_merge_read_keywords', lambda path: []), \
                mock.patch.object(source, '_merge_write_keywords', lambda path, **change: None):
            code = _quiet(source._standalone_main, ['merge', kept, gone, '--root', str(self.root)])
        self.assertEqual(code, EXIT_CLEAN)

    def shown(self) -> dict[str, str]:
        """{code: what is in the picture it shows}"""
        config = load_fha_yaml(self.root)
        _quiet(index_mod.build_index, self.root, config)
        with contextlib.closing(sqlite3.connect(self.root / '.cache' / 'index.sqlite')) as conn:
            conn.row_factory = sqlite3.Row
            builder = site._SiteBuilder(conn, self.root, config, self.root / 'site', linked=True)
            with contextlib.closing(builder):
                _quiet(builder.prepare)
                return {sid: builder._resolve_sid_image(sid).read_text()
                        for sid in (self.REGISTER, self.LETTER, self.CLIPPING)}

    def test_each_code_shows_its_own_scan_through_two_merges(self) -> None:
        own = {sid: f'the scan of {sid}' for sid in (self.REGISTER, self.LETTER, self.CLIPPING)}
        self.assertEqual(self.shown(), own)
        self.merge(self.REGISTER, self.LETTER)
        self.assertEqual(self.shown(), own)
        self.merge(self.CLIPPING, self.REGISTER)
        self.assertEqual(self.shown(), own)


if __name__ == '__main__':
    unittest.main()
