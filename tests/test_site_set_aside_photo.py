"""
test_site_set_aside_photo.py - a photo two records list, on the shared site,
after one of the two is set aside (SPEC §21, TOOLING §12).

What the owner gets: he sets one of two records of a photo aside, and the
photo stays where the site showed it: on the page of the record that stays,
on the pages of the people in it and as a portrait. The photo still carries
the code of the record that went, since `fha set-aside` writes to no photo.
That code no longer hides it, and the build no longer warns that its record
is kept off the site.

What was off stays off: a photo whose only record was set aside, one whose
set-aside record was itself kept off the shared site or names somebody living
or private (or somebody set aside with it), one whose code belongs to no
record at all, one the record that stays keeps private, and one that shows
someone living.

The archive is test_set_aside_plan.py's Pryor example (example-archive
names): the photo of Edwin and Nora carries the code of the Pryor family
notes, and the record of their marriage lists it too. The quick builds run on
a copy of example-archive, with a second record of Thomas Hartley's portrait.

Run: py -3.14 -m pytest tests/test_site_set_aside_photo.py -q
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import re
import sqlite3
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import set_aside  # noqa: E402
from _lib import EXIT_CLEAN, load_fha_yaml  # noqa: E402
from site_equivalence import site_files  # noqa: E402
from test_site_changed import (  # noqa: E402
    PORTRAIT, _ArchiveCase, _quiet, index_mod, site, write_photo_catalog,
)

try:
    from PIL import Image
except ImportError:   # pragma: no cover - Pillow ships with the tools
    Image = None

_spec = importlib.util.spec_from_file_location(
    'set_aside_alone_fixture', ROOT / 'tests' / 'test_set_aside_alone.py')
alone_fixture = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(alone_fixture)

EDWIN, NORA, CALVIN = alone_fixture.EDWIN, alone_fixture.NORA, alone_fixture.CALVIN
WALTER = alone_fixture.WALTER
NOTES_SRC, MARRIAGE_SRC = alone_fixture.NOTES_SRC, alone_fixture.MARRIAGE_SRC
NOTES, MARRIAGE = alone_fixture.NOTES, alone_fixture.MARRIAGE
NORA_FILE = alone_fixture.undo_fixture.NORA_FILE
CALVIN_FILE = alone_fixture.CALVIN_FILE
REASON = alone_fixture.REASON
PHOTO = alone_fixture.apply_fixture.PHOTO       # photos/pryor/edwin-and-nora.jpg
PICNIC = 'photos/pryor/picnic.jpg'
KEPT_OFF = 'its record is kept off the shared site'


def web_copies(files: dict[str, bytes], photo: str) -> set[str]:
    """The folders of web copies a built site has of this photo: `s-…` for
    that record's own page, `people` for the strips and the photo's page,
    `profiles` for a portrait named by its file, `thumbs` for the lists and
    galleries."""
    names = {site.media_file_name(photo), site.media_file_name(Path(photo).name)}
    return {rel.split('/')[1] for rel in files
            if rel.startswith('media/') and rel.rsplit('/', 1)[-1] in names}


@unittest.skipUnless(Image, 'Pillow not installed')
class _Case(unittest.TestCase):

    def setUp(self) -> None:
        self.a = alone_fixture.undo_fixture._Archive()
        self.addCleanup(self.a.close)
        self.out = Path(self.a.tmp.name) / 'site'
        self.words: dict[str, list[str]] = {}
        self.picture(PHOTO, f'SOURCE: {NOTES_SRC}', EDWIN)
        self.lists(MARRIAGE, PHOTO)
        self.a.write(NORA_FILE, self.a.person_text(
            NORA, f'profile_photo: {Path(PHOTO).name}\n', 'She kept bees.\n'))
        self.a.reindex()

    # - the archive -

    def picture(self, rel: str, *words: str) -> None:
        """A photo on disk, with these keywords in the file."""
        path = self.a.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new('RGB', (400, 300), (len(rel) * 7 % 255, 90, 60)).save(path)
        self.words[path.name] = list(words)

    def edit(self, rel: str, old: str, new: str) -> None:
        text = self.a.read(rel)
        self.assertIn(old, text)
        self.a.write(rel, text.replace(old, new, 1))

    def lists(self, record: str, photo: str) -> None:
        """The record lists this photo too."""
        self.edit(record, '\nfiles:\n', f'\nfiles:\n  - file: {photo}\n')

    def set_aside(self, *argv: str) -> str:
        """Set the notes aside by themselves. Returns where the record went."""
        self.a.reindex()
        code, _out, err = self.a.cli(NOTES_SRC, *(argv or ('--alone',)), '--reason', REASON,
                                     '--apply')
        self.assertEqual(code, EXIT_CLEAN, err)
        return f'set-aside/{self.a.folder().name}/{NOTES}'

    def scan(self) -> None:
        """`fha photoindex`, with the keywords above."""
        alone_fixture.scan_photos(self.a.root, self.words)

    # - the shared site -

    def build(self) -> None:
        result = _quiet(site.run_site, self.a.root, self.out)
        self.assertEqual(result['status'], 'ok', result['messages'])
        self.messages = '\n'.join(result['messages'])
        self.files = site_files(self.out)

    def where(self, photo: str) -> set[str]:
        return web_copies(self.files, photo)

    def photo_pages(self) -> int:
        return len([rel for rel in self.files if rel.startswith('photos/')])


class SharedSiteTests(_Case):

    def test_the_photo_stays_with_the_record_that_stays(self) -> None:
        self.scan()
        self.build()
        before = self.where(PHOTO)
        self.assertEqual(before, {NOTES_SRC, MARRIAGE_SRC, 'people', 'profiles', 'thumbs'})
        self.assertEqual(self.photo_pages(), 1)
        self.set_aside()
        self.build()                    # the photo catalog is out of date now
        self.assertEqual(self.where(PHOTO), {MARRIAGE_SRC, 'profiles', 'thumbs'})
        self.assertNotIn(KEPT_OFF, self.messages)
        self.scan()
        self.build()
        self.assertEqual(self.where(PHOTO), before - {NOTES_SRC})
        self.assertEqual(self.photo_pages(), 1)
        self.assertNotIn(KEPT_OFF, self.messages)

    def test_a_photo_whose_only_record_was_set_aside_stays_off(self) -> None:
        self.edit(MARRIAGE, f'  - file: {PHOTO}\n', '')
        self.set_aside()
        self.scan()
        self.build()
        self.assertEqual(self.where(PHOTO), set())

    def test_so_does_one_that_never_carried_the_code(self) -> None:
        # He listed it by hand, and marked it for the family site.
        self.words[Path(PHOTO).name] = [EDWIN, 'PUBLISH: Family Site']
        self.edit(MARRIAGE, f'  - file: {PHOTO}\n', '')
        self.set_aside()
        self.scan()
        self.build()
        self.assertEqual((self.where(PHOTO), self.photo_pages()), (set(), 0))

    # A photo that was on the site stays, when a record that stays has it.

    def stays(self) -> None:
        """Nothing but the page of the notes leaves the site."""
        self.a.reindex()
        self.scan()
        self.build()
        before, pages = self.where(PHOTO), self.photo_pages()
        self.assertEqual((before & {NOTES_SRC, 'people'}, pages), ({NOTES_SRC, 'people'}, 1))
        self.set_aside()
        self.a.reindex()
        self.scan()
        self.build()
        self.assertEqual((self.where(PHOTO), self.photo_pages()), (before - {NOTES_SRC}, 1))

    def test_somebody_living_on_another_photo_of_the_notes(self) -> None:
        # The notes had a page, for what they say of the dead, so only the
        # photo of him was kept home.
        self.lists(NOTES, PICNIC)
        self.picture(PICNIC, f'SOURCE: {NOTES_SRC}', CALVIN)
        self.words[Path(PHOTO).name] = [f'SOURCE: {MARRIAGE_SRC}', EDWIN]
        self.edit(CALVIN_FILE, 'living: false', 'living: true')
        self.stays()
        self.assertEqual(self.where(PICNIC), set())

    def test_one_that_carries_the_code_of_the_record_that_stays(self) -> None:
        # That record does not list it, but its code is in the photo.
        self.words[Path(PHOTO).name] = [f'SOURCE: {MARRIAGE_SRC}', EDWIN]
        self.edit(MARRIAGE, f'  - file: {PHOTO}\n', '')
        self.edit(NORA_FILE, f'profile_photo: {Path(PHOTO).name}\n', '')
        self.stays()

    # Her portrait is a photo he placed by hand, so it shows, with a warning,
    # whatever keeps the photo off everywhere else (SPEC §21).

    def test_a_record_that_was_itself_restricted_still_keeps_it_off(self) -> None:
        self.edit(NOTES, '\n---\n', '\nrestricted: true\n---\n')
        self.set_aside()
        self.scan()
        self.build()
        self.assertEqual(self.where(PHOTO), {'profiles'})
        self.assertIn(KEPT_OFF, self.messages)

    def test_the_code_of_no_record_at_all_still_keeps_it_off(self) -> None:
        self.words[Path(PHOTO).name] = ['SOURCE: s-0000000001', EDWIN]
        self.scan()
        self.build()
        self.assertEqual(self.where(PHOTO), {'profiles'})
        self.assertIn(KEPT_OFF, self.messages)

    def test_the_record_that_stays_decides_as_for_any_photo(self) -> None:
        self.edit(MARRIAGE, '\n---\n', '\nrestricted: true\n---\n')
        self.set_aside()
        self.scan()
        self.build()
        self.assertEqual(self.where(PHOTO), {'profiles'})
        self.assertIn(KEPT_OFF, self.messages)

    def test_so_do_the_people_in_it(self) -> None:
        self.words[Path(PHOTO).name].append(CALVIN)
        self.edit(CALVIN_FILE, 'living: false', 'living: true')
        self.set_aside()
        self.scan()
        self.build()
        self.assertEqual(self.where(PHOTO), {'profiles'})
        self.assertIn('it shows someone living', self.messages)

    def test_beside_another_photo_of_the_record_that_went(self) -> None:
        # The notes hold two photos, which the photo catalog keeps together
        # under their code, and the marriage record lists one. Its page keeps
        # that one. The other has no record left, so it is nowhere, and nor
        # is the page of the two together.
        self.picture(PICNIC, f'SOURCE: {NOTES_SRC}', EDWIN)
        self.lists(NOTES, PICNIC)
        self.set_aside()
        self.scan()
        self.build()
        self.assertEqual(self.where(PHOTO), {MARRIAGE_SRC, 'profiles', 'thumbs'})
        self.assertNotIn(KEPT_OFF, self.messages)
        self.assertEqual(self.where(PICNIC), set())
        self.assertEqual(self.photo_pages(), 0)


class NothingComesOutTests(_Case):
    """A photo that was nowhere on the shared site is nowhere on it once a
    record or a person is set aside. The notes hold the photo and name Nora;
    the record of the marriage lists it too, and names only Edwin."""

    def setUp(self) -> None:
        super().setUp()
        self.edit(NORA_FILE, f'profile_photo: {Path(PHOTO).name}\n', '')
        self.a.write(MARRIAGE, self.a.read(MARRIAGE).replace(NORA, EDWIN))

    def nowhere(self, *argv: str) -> None:
        for step in ('before', 'after'):
            if step == 'after':
                self.set_aside(*argv)
            self.a.reindex()
            self.scan()
            self.build()
            self.assertEqual((step, self.where(PHOTO), self.photo_pages()), (step, set(), 0))

    def test_a_typed_page_that_named_somebody_living(self) -> None:
        self.edit(NORA_FILE, 'living: false', 'living: true')
        self.nowhere()

    # The notes are private, and nothing in the file says it is their photo.

    def test_a_photo_with_the_code_of_the_record_that_stays(self) -> None:
        self.words[Path(PHOTO).name] = [f'SOURCE: {MARRIAGE_SRC}', EDWIN]
        self.edit(NOTES, '\n---\n', '\nrestricted: true\n---\n')
        self.nowhere()

    def test_a_photo_with_no_code(self) -> None:
        self.words[Path(PHOTO).name] = [EDWIN]
        self.edit(NOTES, '\n---\n', '\nrestricted: true\n---\n')
        self.nowhere()

    def test_somebody_private_on_another_photo_of_the_notes(self) -> None:
        # Only the photo catalog names her: she is tagged on the picnic.
        self.a.write(NOTES, self.a.read(NOTES).replace(NORA, EDWIN))
        self.lists(NOTES, PICNIC)
        self.picture(PICNIC, NORA)
        self.words[Path(PHOTO).name] = [EDWIN]
        self.edit(NORA_FILE, '\n---\n', '\nrestricted: by-request\n---\n')
        self.nowhere()

    def test_with_no_photo_catalog(self) -> None:
        self.scan = lambda: None
        self.edit(NOTES, '\n---\n', '\nrestricted: true\n---\n')
        self.nowhere()

    def with_her(self, old: str, new: str) -> None:
        """She goes too, with the notes, which name nobody else."""
        self.a.write(NOTES, alone_fixture.plan_fixture._source(
            NOTES_SRC, 'Pryor family notes', [NORA], ['[]\n'], files=[(PHOTO, 'original')]))
        self.edit(NORA_FILE, old, new)
        self.nowhere(NORA, '--despite-tie')

    def test_somebody_living_set_aside_with_it(self) -> None:
        self.with_her('living: false', 'living: true')

    def test_somebody_who_may_be_living_set_aside_with_it(self) -> None:
        self.with_her('living: false', 'living: unknown')

    def test_somebody_restricted_set_aside_with_it(self) -> None:
        self.with_her('\n---\n', '\nrestricted: true\n---\n')

    def test_somebody_who_asked_to_be_left_out_set_aside_with_it(self) -> None:
        self.with_her('\n---\n', '\nrestricted: by-request\n---\n')


class WhichRecordsTests(_Case):
    """Which records in `set-aside/` leave a photo to its other records."""

    def setUp(self) -> None:
        super().setUp()
        self.gone = self.set_aside()
        self.scan()
        self.kept = self.a.read(self.gone)

    def kept_off(self) -> bool:
        """Does the shared site keep the photo off the page of the record
        that stays?"""
        with contextlib.closing(sqlite3.connect(self.a.root / '.cache' / 'index.sqlite')) as conn:
            conn.row_factory = sqlite3.Row
            builder = site._SiteBuilder(conn, self.a.root, load_fha_yaml(self.a.root), self.out,
                                        linked=False)
            with contextlib.closing(builder):
                _quiet(builder.prepare)
                self.assertIsNotNone(builder.photos_conn)
                return builder._path_group_withheld(PHOTO)

    def stays_without_her(self) -> None:
        """The record that stays does not name Nora."""
        self.a.write(MARRIAGE, self.a.read(MARRIAGE).replace(NORA, EDWIN))
        self.a.reindex()
        self.scan()

    def test_one_that_kept_its_photos_home_opens_nothing(self) -> None:
        self.assertFalse(self.kept_off())
        for why, old, new in (
                ('asked to be left out', '\n---\n', '\nrestricted: by-request\n---\n'),
                ('not for publication', '\n---\n', '\nrights:\n  publication_ok: false\n---\n'),
                ('DNA', 'source_type: other', 'source_type: dna'),
                ('no header', '---\n', ''),
                ('a header that will not read', 'title: ', 'title: "'),
                ('claims that will not read', '- value: ', '- value: [')):
            with self.subTest(why):
                self.assertIn(old, self.kept)
                self.a.write(self.gone, self.kept.replace(old, new, 1))
                self.assertTrue(self.kept_off())
        (self.a.root / self.gone).unlink()
        self.assertTrue(self.kept_off())

    def test_one_naming_someone_living_opens_nothing(self) -> None:
        # The photo catalog gives a photo everyone in its record's `people:`,
        # so a typed page kept the photo home for her sake as a photograph did.
        self.edit(NORA_FILE, 'living: false', 'living: true')
        self.stays_without_her()
        self.assertTrue(self.kept_off())
        self.a.write(self.gone, re.sub(r'^people:\n(?:  - .*\n)+', '', self.kept, flags=re.M))
        self.assertTrue(self.kept_off())        # a claim in it names her
        without_her = self.kept.replace(NORA, EDWIN)
        self.a.write(self.gone, without_her)
        self.assertFalse(self.kept_off())
        # She is only heard on its recording.
        self.a.write(self.gone, without_her.replace('\n---\n', f'\nspeakers: [{NORA}]\n---\n', 1))
        self.assertTrue(self.kept_off())

    def test_one_naming_somebody_with_no_record_here_opens_nothing(self) -> None:
        # Set aside since, or never written: nothing says whether he is living.
        for name in ('p-0000000001', 'Frank Pryor'):
            with self.subTest(name):
                self.a.write(self.gone, self.kept.replace(WALTER, name))
                self.assertTrue(self.kept_off())

    def test_someone_who_asked_to_be_left_out_opens_nothing(self) -> None:
        self.edit(NORA_FILE, '\n---\n', '\nrestricted: by-request\n---\n')
        self.stays_without_her()
        self.assertTrue(self.kept_off())


class QuickBuildTests(_ArchiveCase):
    """A quick `fha site` leaves the pages a full build writes. Thomas's
    portrait carries the code of the studio's record, and a second record of
    it stays when that one goes."""

    photos = True
    PORTRAIT_SRC, CARD_SRC = 's-a4pr5tpsmt', 's-7b3k9m2q4t'
    CARD = f'sources/photos/thomas-hartley-cabinet-card_{CARD_SRC}.md'
    PICTURE = 'photos/thomas-hartley-portrait.jpg'

    def prepare_archive(self) -> None:
        self.write(self.CARD, (
            f'---\nid: {self.CARD_SRC}\ntitle: Cabinet card of Thomas Edward Hartley\n'
            'source_type: photo\npeople:\n  - "[[p-de957bcda1|Thomas Edward Hartley]]"\n'
            f'files:\n  - file: {self.PICTURE}\n---\n\n## Notes\nFrom the album Frances kept.\n'))

    def cli(self, *argv: str) -> str:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = set_aside._standalone_main(['--root', str(self.root), *argv, '--apply'])
        self.assertEqual(code, EXIT_CLEAN, err.getvalue())
        return out.getvalue()

    def set_aside(self, sid: str = PORTRAIT_SRC) -> None:
        out = self.cli(sid, '--alone', '--reason', 'Two records of one picture')
        self.folder = re.search(r'--undo (\S+)', out).group(1)

    def quick(self) -> dict:
        result = _quiet(site.run_site, self.root, self.out, changed=True)
        self.assertEqual(result['status'], 'ok', result['messages'])
        self.assert_matches_full()
        return result

    def shown(self) -> set[str]:
        """The record pages that show the portrait, and `people` for its own
        page and Thomas's strip."""
        return web_copies(site_files(self.out), self.PICTURE) & {
            self.CARD_SRC, self.PORTRAIT_SRC, 'people'}

    def test_right_after_it_goes_and_right_after_it_comes_back(self) -> None:
        self.set_aside()                        # the photo catalog is out of date
        self.quick()
        self.assertEqual(self.shown(), {self.CARD_SRC})
        self.cli('--undo', self.folder)
        self.quick()
        self.assertLessEqual({self.CARD_SRC, self.PORTRAIT_SRC}, self.shown())

    def test_once_the_photos_have_been_read_again(self) -> None:
        self.set_aside()
        write_photo_catalog(self.root)
        self.assert_targeted(self.quick())
        self.assertEqual(self.shown(), {self.CARD_SRC, 'people'})
        # Marked private where it lies, it takes the photo off again.
        gone = self.root / 'set-aside' / self.folder / PORTRAIT
        gone.write_text(gone.read_text(encoding='utf-8').replace(
            '\n---\n', '\nrestricted: true\n---\n', 1), encoding='utf-8', newline='\n')
        self.quick()
        self.assertEqual(self.shown(), set())

    def test_a_private_record_that_lists_it_goes(self) -> None:
        # The portrait carries the code of the record that stays. It stays
        # off the site until the mark is off the record that went.
        self.edit(self.CARD, '\n---\n', '\nrestricted: true\n---\n')
        _quiet(index_mod.build_index, self.root, {})
        write_photo_catalog(self.root)
        self.assertEqual(_quiet(site.run_site, self.root, self.out)['status'], 'ok')
        self.assertEqual(self.shown(), set())
        self.set_aside(self.CARD_SRC)
        write_photo_catalog(self.root)
        self.quick()
        self.assertEqual(self.shown(), set())
        self.edit(f'set-aside/{self.folder}/{self.CARD}', '\nrestricted: true\n', '\n')
        self.quick()
        self.assertEqual(self.shown(), {self.PORTRAIT_SRC, 'people'})
