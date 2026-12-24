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

So does a photo that a living person keeps home, when they are set aside and
its record stays, whoever else keeps it home too. The plan says how many
there are, MANIFEST.md lists them, and once the folder is put back with
`--undo` their own record decides again. One he moves to another folder is
known by its file name.

The archive is test_set_aside_plan.py's Pryor example (example-archive
names): the photo of Edwin and Nora carries the code of the Pryor family
notes, and the record of their marriage lists it too. The quick builds run on
a copy of example-archive, with a second record of Thomas Hartley's portrait.

Run: py -3.14 -m pytest tests/test_site_set_aside_photo.py -q
"""

from __future__ import annotations

import contextlib
import datetime
import importlib.util
import io
import re
import shutil
import sqlite3
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import _lib  # noqa: E402
import serve  # noqa: E402
import set_aside  # noqa: E402
import site_changes  # noqa: E402
from _lib import EXIT_CLEAN, EXIT_FAILURE, load_fha_yaml, same_photo_key  # noqa: E402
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
NORA_FILE, EDWIN_FILE = alone_fixture.undo_fixture.NORA_FILE, f'people/stubs/pryor__edwin_{EDWIN}.md'
WALTER_FILE = f'people/stubs/pryor__walter_{WALTER}.md'
OLD_NORA, OLD_EDWIN, OTHER_NORA, RUTH = 'p-n0ra000001', 'p-3dw1n00001', 'p-n0ra000002', 'p-r7th000001'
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
        self.faces: dict[str, list[str]] = {}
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
        """`fha photoindex`, with these keywords and names on faces."""
        alone_fixture.scan_photos(self.a.root, self.words, self.faces)

    # - the shared site -

    def build(self, **how) -> None:
        result = _quiet(site.run_site, self.a.root, self.out, **how)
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

    def test_somebody_living_named_beside_the_dead(self) -> None:
        # As in a census or an obituary: in `people:`, and with him in a claim.
        scan = 'documents/census/fairview.jpg'
        self.picture(scan)
        self.a.write(NOTES, alone_fixture.plan_fixture._source(
            NOTES_SRC, 'Pryor family notes', [EDWIN, CALVIN], [alone_fixture.plan_fixture._claim(
                'c-h0m3000001', 'residence', 'Edwin and Calvin in Fairview', [EDWIN, CALVIN],
                {'household_member': [EDWIN, CALVIN]})], files=[(PHOTO, 'original'), (scan, 'original')]))
        self.lists(MARRIAGE, scan)
        self.words[Path(PHOTO).name] = [f'SOURCE: {MARRIAGE_SRC}', EDWIN]
        self.edit(CALVIN_FILE, 'living: false', 'living: true')
        self.stays()
        self.assertIn(MARRIAGE_SRC, self.where(scan))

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
            self.is_nowhere(step)

    def is_nowhere(self, step: str) -> None:
        self.a.reindex()
        self.scan()
        self.build()
        self.assertEqual((step, self.where(PHOTO), self.where(PICNIC), self.photo_pages()),
                         (step, set(), set(), 0))

    def she_goes(self) -> None:
        code, _out, err = self.a.cli(NORA, '--despite-tie', '--reason', REASON, '--apply')
        self.assertEqual(code, EXIT_CLEAN, err)

    def test_a_typed_page_that_named_somebody_living(self) -> None:
        self.edit(NORA_FILE, 'living: false', 'living: true')
        self.nowhere()

    def of_her(self, what: str, persons: list, roles: dict) -> None:
        """She is living, and the notes are a record with this one claim."""
        self.a.write(NOTES, alone_fixture.plan_fixture._source(
            NOTES_SRC, 'Pryor family notes', [EDWIN, NORA], [alone_fixture.plan_fixture._claim(
                'c-h0m3000001', what, 'As the record says', persons, roles)], files=[(PHOTO, 'original')]))
        self.edit(NORA_FILE, 'living: false', 'living: true')

    def test_a_photo_with_the_code_of_a_record_that_names_her(self) -> None:
        # The notes have a page, for what they say of Edwin. But the photo
        # catalog takes everyone in a record's `people:` to be in its photos.
        self.of_her('occupation', [EDWIN], {'subject': [EDWIN]})
        self.nowhere()

    # So she was named in the record of the marriage too, which lists the
    # photo. With nothing accepted in it, it had no page for its own photo,
    # the picnic.

    def the_marriage_has_the_picnic(self) -> None:
        self.of_her('occupation', [EDWIN], {'subject': [EDWIN]})
        self.edit(MARRIAGE, 'status: accepted', 'status: suggested')
        self.lists(MARRIAGE, PICNIC)
        self.picture(PICNIC, EDWIN, 'PUBLISH: Family Site')

    def test_another_photo_of_a_record_that_lists_it(self) -> None:
        self.the_marriage_has_the_picnic()
        self.nowhere()
        self.she_goes()
        self.is_nowhere('she goes too')

    def test_and_that_record_goes_as_well(self) -> None:
        self.the_marriage_has_the_picnic()
        self.lists(alone_fixture.CENSUS, PICNIC)
        self.nowhere()
        code, _out, err = self.a.cli(MARRIAGE_SRC, '--alone', '--reason', REASON, '--apply')
        self.assertEqual(code, EXIT_CLEAN, err)
        self.is_nowhere('the marriage goes too')

    def test_the_record_of_her_own_birth(self) -> None:
        self.of_her('birth', [NORA, EDWIN], {'child': [NORA], 'father': [EDWIN]})
        self.words[Path(PHOTO).name] = [EDWIN]
        self.nowhere()

    def test_the_record_of_her_own_birth_where_only_roles_name_her(self) -> None:
        self.of_her('birth', [EDWIN], {'child': [NORA], 'father': [EDWIN]})
        self.words[Path(PHOTO).name] = [EDWIN]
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

    def on_the_picnic(self) -> None:
        """Only the photo catalog names her in the notes: she is tagged on
        another photo of theirs."""
        self.a.write(NOTES, self.a.read(NOTES).replace(NORA, EDWIN))
        self.lists(NOTES, PICNIC)
        self.picture(PICNIC, NORA)
        self.words[Path(PHOTO).name] = [EDWIN]

    def test_somebody_private_on_another_photo_of_the_notes(self) -> None:
        self.on_the_picnic()
        self.edit(NORA_FILE, '\n---\n', '\nrestricted: by-request\n---\n')
        self.nowhere()

    def test_and_she_is_set_aside_after_the_notes(self) -> None:
        # The catalog ties no photo to her now. The list has the picnic.
        self.on_the_picnic()
        self.edit(NORA_FILE, '\n---\n', '\nrestricted: by-request\n---\n')
        self.set_aside()
        self.a.reindex()
        self.scan()
        self.she_goes()
        self.is_nowhere('she goes too')

    # She is living, and the claim that would give the notes a page is not in
    # the index as an accepted one.

    def test_a_claim_whose_status_has_a_capital(self) -> None:
        self.on_the_picnic()
        self.edit(NORA_FILE, 'living: false', 'living: true')
        self.edit(NOTES, 'status: accepted', 'status: Accepted')
        self.nowhere()

    def test_a_claim_with_no_id(self) -> None:
        self.on_the_picnic()
        self.edit(NORA_FILE, 'living: false', 'living: true')
        self.edit(NOTES, '\n  id: c-', '\n  was: c-')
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


class HeldForHerTests(_Case):
    """Nora is living, so the photo of her and Edwin is nowhere on the shared
    site. She turns out to be no family and is set aside by herself. Its
    records stay, since they name Edwin, and the photo stays home."""

    def setUp(self) -> None:
        super().setUp()
        self.edit(NORA_FILE, 'living: false', 'living: true')

    def read_again(self) -> None:
        self.a.reindex()
        self.scan()

    def she_goes(self, *argv: str) -> str:
        """The plan, or with `--apply` what was done, as the command says it."""
        code, out, err = self.a.cli(NORA, '--despite-tie', '--reason', REASON, *argv)
        self.assertEqual(code, EXIT_CLEAN, err)
        return out

    def held(self) -> list[str]:
        return self.a.plan([NORA], despite_tie=True).data['photos_held']

    def shown(self, **how) -> set[str]:
        """Where the photo is on the shared site, built now."""
        self.build(**how)
        return self.where(PHOTO) | ({'photos'} if self.photo_pages() else set())

    def test_the_photo_stays_home_until_she_is_back(self) -> None:
        self.read_again()
        self.assertEqual(self.shown(), set())
        self.she_goes('--apply')
        self.a.name = self.a.folder().name
        self.assertEqual(self.shown(), set())       # the photo catalog is out of date now
        self.scan()
        self.assertEqual(self.shown(), set())
        code, out, err = self.a.undo('--apply')
        self.assertEqual(code, EXIT_CLEAN, err)
        self.assertIn('\nRun `fha photoindex` before the next `fha site`: until then ', out)
        self.scan()
        self.assertEqual(self.shown(), set())
        # Her own record decides again.
        self.edit(NORA_FILE, 'living: true', 'living: false')
        self.read_again()
        self.assertEqual(self.shown(), {
            NOTES_SRC, MARRIAGE_SRC, 'people', 'photos', 'profiles', 'thumbs'})

    HELD = ('Photos and scans that stay off the shared site because of them, until `fha '
            'set-aside --undo` puts them back ')

    def test_the_plan_and_the_manifest_list_it(self) -> None:
        self.read_again()
        scan = alone_fixture.apply_fixture.MARRIAGE_JPG
        # Without the folder nothing keeps them home, so both say to keep it.
        plan, done, folder = self.she_goes(), self.she_goes('--apply'), self.a.folder()
        keep = f'Keep the folder set-aside/{folder.name}/: without it these photos can show.\n'
        for said in (plan, done):
            self.assertIn(f'\n  {self.HELD}(2): {scan}, {PHOTO}\n  {keep}', said)
        self.assertEqual(self.a.manifest_data()['photos_held'], [scan, PHOTO])
        self.assertIn(f'\n- {keep}', (folder / 'MANIFEST.md').read_text(encoding='utf-8'))
        # She is dead, so she keeps no photo home and there is nothing to say.
        self.a.name = folder.name
        self.assertEqual(self.a.undo('--apply')[0], EXIT_CLEAN)
        self.edit(NORA_FILE, 'living: true', 'living: false')
        self.read_again()
        for said in (self.she_goes(), self.she_goes('--apply'),
                     (self.a.folder() / 'MANIFEST.md').read_text(encoding='utf-8')):
            self.assertNotIn('Keep the folder', said)

    def test_a_photo_he_marks_for_the_site_later(self) -> None:
        self.picture(PICNIC, EDWIN, NORA)
        self.read_again()
        self.she_goes('--apply')
        self.picture(PICNIC, EDWIN, NORA, 'PUBLISH: Family Site')
        self.read_again()
        self.build()
        self.assertEqual(self.where(PICNIC), set())

    # A photo that comes later is on no list, and so is one whose line he took
    # out. Her code in it still says that she is there.

    def with_code(self, *words: str) -> bool:
        """Is a photo of Edwin, marked for the site, on it with these words
        in the file too?"""
        self.picture(PICNIC, EDWIN, 'PUBLISH: Family Site', *words)
        self.read_again()
        self.build()
        return self.where(PICNIC) == {'people', 'thumbs'}

    def test_her_code_in_a_photo_on_no_list(self) -> None:
        self.a.write(f'people/stubs/pryor__old_{OLD_NORA}.md', (
            f'---\nid: {OLD_NORA}\nname: Honora Pryor\nliving: unknown\nstatus: merged\n'
            f'merged_into: {NORA}\ntier: stub\n---\n'))
        self.read_again()
        self.she_goes('--apply')
        self.assertTrue(self.with_code())
        for word in (NORA, OLD_NORA, f'RELATED: {NORA}'):
            with self.subTest(word):
                self.assertFalse(self.with_code(word))
        # Her record in the folder decides, as her own did in the archive.
        gone = f'set-aside/{self.a.folder().name}/{NORA_FILE}'
        self.edit(gone, 'living: true', 'living: false')
        self.assertTrue(self.with_code(NORA))
        self.assertTrue(self.with_code(f'RELATED: {NORA}'))
        self.edit(gone, 'living: false', 'living: false\nrestricted: by-request')
        for word in (NORA, OLD_NORA, f'RELATED: {NORA}'):
            with self.subTest(word, by_request=True):
                self.assertFalse(self.with_code(word))
        self.edit(gone, 'living: false\nrestricted: by-request\n', '')
        self.assertFalse(self.with_code(NORA))

    def test_a_quick_build_once_her_record_there_says_that_she_is_living(self) -> None:
        # The photo has no page of its own, only a place on the record's.
        self.edit(NORA_FILE, 'living: true', 'living: false')
        for scan in (alone_fixture.apply_fixture.CENSUS_JPG, alone_fixture.apply_fixture.MARRIAGE_JPG):
            self.picture(scan)
        self.picture(PICNIC, NORA)
        self.lists(alone_fixture.CENSUS, PICNIC)
        self.read_again()
        self.she_goes('--apply')
        self.read_again()
        self.build()
        self.assertEqual(self.where(PICNIC), {alone_fixture.CENSUS_SRC, 'thumbs'})
        self.edit(f'set-aside/{self.a.folder().name}/{NORA_FILE}', 'living: false', 'living: true')
        self.build(changed=True)
        self.assertEqual(self.where(PICNIC), set())

    def test_she_is_dead_and_the_photos_are_not_read_again(self) -> None:
        # The photo catalog still ties her to it. Her record in the folder says
        # that she is dead, so the record that lists the photo goes on showing it.
        self.edit(NORA_FILE, 'living: true', 'living: false')
        self.picture(PICNIC, NORA)
        self.lists(alone_fixture.CENSUS, PICNIC)
        self.read_again()
        self.she_goes('--apply')
        self.a.reindex()
        self.build()
        self.assertIn(alone_fixture.CENSUS_SRC, self.where(PICNIC))
        self.assertNotIn(NORA, self.messages)
        gone = f'set-aside/{self.a.folder().name}/{NORA_FILE}'
        for old, new in (('living: false', 'living: unknown'),
                         ('living: unknown', 'living: false\nrestricted: by-request')):
            self.edit(gone, old, new)
            with self.subTest(new):
                self.build()
                self.assertEqual(self.where(PICNIC), set())
                self.assertNotIn(NORA, self.messages)

    def test_the_record_of_a_photo_she_is_in_has_a_page_at_once(self) -> None:
        # It names only Edwin now. Her number is still in a generated line of
        # Calvin's file, and in the photo catalog until the photos are read again.
        sid = 's-p1cn1c0001'
        self.picture(PICNIC, f'SOURCE: {sid}', EDWIN, NORA)
        self.a.write(f'sources/other/picnic_{sid}.md', alone_fixture.plan_fixture._source(
            sid, 'At the picnic', [EDWIN, NORA], ['[]\n'], files=[(PICNIC, 'original')]))
        self.read_again()
        self.build()
        self.assertNotIn(f'sources/{sid}.html', self.files)
        self.she_goes('--apply')
        self.assertIn(NORA, self.a.read(CALVIN_FILE))
        for when, again in (('at once', self.a.reindex), ('photos read again', self.read_again)):
            with self.subTest(when):
                again()
                self.build()
                self.assertIn(f'sources/{sid}.html', self.files)
                self.assertEqual(self.where(PICNIC), set())
                self.assertNotIn(NORA, self.messages)

    def test_a_photo_he_places_by_hand_says_why_it_was_home(self) -> None:
        self.read_again()
        self.she_goes('--apply')
        self.a.write(EDWIN_FILE, self.a.person_text(EDWIN, f'profile_photo: {Path(PICNIC).name}\n'))
        self.assertFalse(self.with_code(NORA))
        self.assertEqual(self.where(PICNIC), {'profiles'})
        self.assertIn('it shows someone living', self.messages)
        self.assertNotIn(KEPT_OFF, self.messages)

    def test_she_is_back_and_the_photos_are_not_read_again(self) -> None:
        # The record of the photo names only Edwin.
        self.picture(PICNIC, EDWIN, NORA)
        self.lists(alone_fixture.CENSUS, PICNIC)
        self.read_again()
        self.she_goes('--apply')
        self.a.name = self.a.folder().name
        self.scan()
        code, _out, err = self.a.undo('--apply')
        self.assertEqual(code, EXIT_CLEAN, err)
        self.build()
        self.assertEqual(self.where(PICNIC), set())
        self.assertIn('the photo catalog is out of date', self.messages)

    def front_and_back(self, name: str, *names: str) -> list[str]:
        """A photo of Edwin and its back, with a record each, so in the photo
        catalog each is a photo of its own. The back names these people."""
        files = []
        for side, people in (('', [EDWIN]), ('_back', names)):
            photo, sid = f'photos/pryor/{name}{side}.jpg', f's-{len(name):05}{len(files):05}'
            self.picture(photo, f'SOURCE: {sid}')
            self.a.write(f'sources/other/photo{side}_{sid}.md', alone_fixture.plan_fixture._source(
                sid, name, people, ['[]\n'], files=[(photo, 'original')]))
            files.append(photo)
        return files

    def test_a_back_with_a_record_of_its_own_leaves_the_front_alone(self) -> None:
        # One such record stays when she goes, and the other goes with her.
        fronts, backs = zip(self.front_and_back('porch', EDWIN, NORA), self.front_and_back('garden', NORA))
        self.read_again()
        self.build()
        before = [self.where(photo) for photo in (*fronts, *backs)]
        self.assertEqual([bool(there) for there in before], [True, True, False, False])
        self.she_goes('--apply')
        self.read_again()
        self.build()
        self.assertEqual([self.where(photo) for photo in (*fronts, *backs)], before)

    def test_a_back_with_no_record_that_he_scans_later(self) -> None:
        # The photo catalog has it as one photo with the front, which is listed.
        back = PHOTO.replace('.jpg', '_back.jpg')
        self.read_again()
        self.she_goes('--apply')
        self.picture(back, EDWIN, 'PUBLISH: Family Site')
        self.read_again()
        self.assertEqual(self.shown() | self.where(back), set())

    def test_somebody_who_is_in_many_photos(self) -> None:
        # MANIFEST.md has one on each line, the plan names the first ten, and
        # the photo catalog is asked no more often than for one.
        def asked() -> int:
            questions: list[str] = []

            def opened(root: Path):
                conn = _lib.open_photo_catalog(root)
                conn.set_trace_callback(questions.append)
                return conn
            with mock.patch.object(set_aside, 'open_photo_catalog', opened):
                self.held()
            return len(questions)
        self.read_again()
        for_one = asked()
        for n in range(30):
            self.picture(f'photos/pryor/garden-{n:02d}.jpg', NORA)
        self.scan()
        self.assertEqual(asked(), for_one)
        self.assertIn('photos/pryor/garden-07.jpg and 22 more. MANIFEST.md lists them all\n',
                      self.she_goes('--apply').split(f'{self.HELD}(32): ')[1])
        listed = (self.a.folder() / 'MANIFEST.md').read_text(encoding='utf-8').split('\n')
        for n in range(30):
            self.assertEqual([line for line in listed if f'garden-{n:02d}' in line],
                             [f'- photos/pryor/garden-{n:02d}.jpg'])

    def test_nothing_is_said_when_nothing_is_held(self) -> None:
        self.edit(NORA_FILE, 'living: true', 'living: false')
        self.read_again()
        self.assertNotIn('the shared site', self.she_goes('--apply'))
        self.a.name = self.a.folder().name
        self.assertNotIn('photoindex', self.a.undo('--apply')[1])

    def test_the_plan_says_when_the_photos_were_last_read(self) -> None:
        # A photo tagged since then is not listed, and would come out later.
        again = ('run `fha photoindex`, then the same command again, so that every photo of them '
                 'stays off the shared site.\n')
        self.a.reindex()
        self.assertIn(f'\n  When your photos were last read is not known: {again}', self.she_goes())
        self.scan()
        catalog = self.a.root / '.cache' / 'photos.sqlite'
        with contextlib.closing(sqlite3.connect(catalog)) as conn:
            self.assertEqual(conn.execute("SELECT value FROM meta WHERE key = 'scanned'").fetchone()[0],
                             datetime.date.today().isoformat())
            conn.execute("UPDATE meta SET value = '2026-12-14' WHERE key = 'scanned'")
            conn.commit()
        self.assertIn('\n  Your photos were last read on 14 December 2026. If you have tagged or added '
                      f'any since, {again}', self.she_goes())
        self.assertNotIn('last read', self.she_goes('--apply'))

    def test_somebody_else_who_kept_it_home_dies(self) -> None:
        self.words[Path(PHOTO).name].append(WALTER)
        self.edit(WALTER_FILE, 'living: false', 'living: unknown')
        self.read_again()
        self.she_goes('--apply')
        self.edit(WALTER_FILE, 'living: unknown', 'living: false')
        self.read_again()
        self.assertEqual(self.shown(), set())

    def test_her_file_dragged_back_by_hand(self) -> None:
        # The records that named her still do not, so without the list
        # nothing says that she is in the photo.
        self.read_again()
        self.she_goes('--apply')
        first = self.a.name = self.a.folder().name
        gone = self.a.root / 'set-aside' / first / NORA_FILE
        gone.rename(self.a.root / NORA_FILE)
        self.read_again()
        self.assertEqual(self.shown(), set())
        # The build says why, and how to end it.
        for part in (f'set-aside/{first}/MANIFEST.md', f'`fha set-aside --undo {first}`', f'`- {PHOTO}`'):
            self.assertIn(part, self.said())
        # Set aside again she has a second list, with nothing on it.
        self.she_goes('--apply')
        second = next(f for f in (self.a.root / 'set-aside').iterdir() if f.name != first)
        self.assertIn('\nphotos_held: []\n', (second / 'MANIFEST.md').read_text(encoding='utf-8'))
        self.read_again()
        self.assertEqual(self.shown(), set())
        self.assertEqual(self.said(), '')
        (second / NORA_FILE).rename(self.a.root / NORA_FILE)
        code, _out, err = self.a.undo('--apply')
        self.assertEqual(code, EXIT_CLEAN, err)
        self.edit(NORA_FILE, 'living: true', 'living: false')
        self.read_again()
        self.assertIn(MARRIAGE_SRC, self.shown())

    def test_an_undo_that_leaves_him_a_line_to_put_back(self) -> None:
        # He changed the line above her name, so she is back and the record
        # still does not name her. The folder is kept, and its list with it.
        record = 'sources/other/picnic_s-p1cn1c0001.md'
        self.picture(PICNIC, EDWIN)
        self.a.write(record, alone_fixture.plan_fixture._source(
            's-p1cn1c0001', 'A picnic', [EDWIN, NORA], ['[]\n'], files=[(PICNIC, 'original')]))
        self.read_again()
        self.she_goes('--apply')
        self.a.name = self.a.folder().name
        self.edit(record, '|Edwin Pryor]]', '|Edwin, with the basket]]')
        code, out, err = self.a.undo('--apply')
        self.assertEqual(code, EXIT_CLEAN, err)
        self.assertIn('is kept, with PUT-BACK-BY-HAND.md', out)
        self.read_again()
        self.build()
        self.assertEqual(self.where(PICNIC), set())
        note = (self.a.folder() / 'PUT-BACK-BY-HAND.md').read_text(encoding='utf-8')
        self.assertTrue(note.endswith(f'delete this folder (set-aside/{self.a.name}/). Until then the photos '
                                      'and scans listed in its MANIFEST.md stay off the shared site.\n'))
        shutil.rmtree(self.a.folder())
        self.build()
        self.assertEqual(self.where(PICNIC), {'s-p1cn1c0001', 'people', 'thumbs'})

    def test_a_folder_put_back_from_a_backup(self) -> None:
        # No record changes with it, so the quick build has to look there. It
        # stops at once when nothing has changed, once every scan is a picture.
        for scan in (alone_fixture.apply_fixture.CENSUS_JPG, alone_fixture.apply_fixture.MARRIAGE_JPG):
            self.picture(scan)
        self.read_again()
        self.she_goes('--apply')
        self.scan()
        folder, backup = self.a.folder(), Path(self.a.tmp.name) / 'backup'
        folder.rename(backup)
        self.assertNotEqual(self.shown(), set())
        backup.rename(folder)
        self.assertEqual(self.shown(changed=True), set())

    def test_a_list_that_cannot_be_read_stops_the_build(self) -> None:
        self.read_again()
        self.she_goes('--apply')
        self.scan()
        self.build()
        before, name = self.files, f'set-aside/{self.a.folder().name}/MANIFEST.md'
        manifest = self.a.root / name
        text = manifest.read_text(encoding='utf-8')
        listed = re.search(r'^photos_held:\n(?:- .*\n)+', text, flags=re.M).group(0)
        for why, written, by_hand in (
                ('the block will not read', text.replace(listed, 'photos_held: [\n'), 'correct'),
                ('one path, not a list', text.replace(listed, f'photos_held: {PHOTO}\n'), 'correct'),
                ('no block in it', 'She was no family of ours.\n', 'correct'),
                ('the file is gone', '', 'write')):
            manifest.unlink()
            if written:
                manifest.write_text(written, encoding='utf-8', newline='\n')
            for how in ({}, {'changed': True}, {'dry_run': True}):
                with self.subTest(why, **how):
                    result = _quiet(site.run_site, self.a.root, self.out, **how)
                    self.assertEqual((result['status'], result.exit_code), ('held-list-unreadable', EXIT_FAILURE))
                    for part in (f'ERROR: The family site was not built. The list of photos that stay home '
                                 f'(`photos_held:`) in {name} cannot be read', f'or {by_hand} it by hand: ',
                                 ' Then run `fha site` again.'):
                        self.assertIn(part, result['messages'][0])
                    self.assertEqual(site_files(self.out), before)
        button = _quiet(serve._verb_publish, mock.Mock(archive_root=self.a.root, site_mod=site), {}, True)
        self.assertIn(f'(`photos_held:`) in {name} cannot be read', button.messages[0].text)
        # His own preview shows everybody, so no list counts there.
        self.assertEqual(_quiet(site.run_site, self.a.root, self.out.with_name('preview'), linked=True)['status'], 'ok')
        for why, written, shows in (
                ('written by hand, as the build says', f'```yaml\nphotos_held:\n- {PHOTO}\n```\n', False),
                ('he took every photo off it', text.replace(listed, 'photos_held:\n'), True)):
            with self.subTest(why):
                manifest.write_text(written, encoding='utf-8', newline='\n')
                self.assertEqual((bool(self.shown()), self.said()), (shows, ''))

    def test_a_folder_with_no_list(self) -> None:
        # She was set aside before there was a list, or he has misspelt the
        # word. Nothing says that she is in the photo, so it shows.
        self.read_again()
        self.she_goes('--apply')
        self.scan()
        self.a.name = self.a.folder().name
        manifest = f'set-aside/{self.a.name}/MANIFEST.md'
        text = self.a.read(manifest)
        listed = re.search(r'^photos_held:\n(?:- .*\n)+', text, flags=re.M).group(0)
        for written in ('', f'P{listed[1:]}', listed.replace('photos', 'photo', 1)):
            with self.subTest(written):
                self.a.write(manifest, text.replace(listed, written))
                self.assertNotEqual(self.shown(), set())
                said = self.said()
                self.assertTrue(said.startswith(f'WARNING: {manifest} has no `photos_held:`'), said)
                self.assertEqual(said.count(manifest), 1, said)
                self.assertIn(f'`fha set-aside --undo {self.a.name} --apply`, then `fha photoindex`', said)
        # Of somebody dead there is nothing to say.
        gone = f'set-aside/{self.a.name}/{NORA_FILE}'
        self.edit(gone, 'living: true', 'living: false')
        self.build()
        self.assertEqual(self.said(), '')
        self.edit(gone, 'living: false', 'living: true')
        # What it says to do keeps the photo home again.
        self.assertEqual(self.a.undo('--apply')[0], EXIT_CLEAN)
        self.read_again()
        self.she_goes('--apply')
        self.scan()
        self.assertEqual((self.shown(), self.said()), (set(), ''))

    def said(self) -> str:
        """What the build said of a list in `set-aside/`."""
        return '\n'.join(m for m in self.messages.split('\n') if '/MANIFEST.md' in m)

    # Two photos of her with one file name, and where he moves them. A third
    # photo of that name shows Edwin at school.
    PICNICS = {'photos/garden/picnic.jpg': 'photos/Album #3/picnic.jpg',
               'photos/pryor/picnic.jpg': 'photos/Album #4/picnic.jpg'}
    SCHOOL = 'photos/school/picnic.jpg'

    def moved(self, quote: str) -> None:
        """She is set aside, he moves the two, and the build has said what it
        has to say. Then the list has their new places, in these quotes."""
        for n, photos, people in (0, self.PICNICS, [EDWIN, NORA]), (1, [self.SCHOOL], [EDWIN]):
            for photo in photos:
                self.picture(photo)
            self.a.write(f'sources/other/picnic-{n}_s-p1cn1c000{n}.md', alone_fixture.plan_fixture._source(
                f's-p1cn1c000{n}', 'A picnic', people, ['[]\n'], files=[(photo, 'original') for photo in photos]))
        self.read_again()
        self.she_goes('--apply')
        for was, now in self.PICNICS.items():
            (self.a.root / now).parent.mkdir()
            (self.a.root / was).rename(self.a.root / now)
            self.edit('sources/other/picnic-0_s-p1cn1c0000.md', f'file: {was}\n', f"file: '{now}'\n")
        self.read_again()
        asked = []

        def is_file(path: Path, real=Path.is_file, **kw) -> bool:
            asked.append(path)
            return real(path, **kw)
        with mock.patch.object(Path, 'is_file', is_file):
            self.build()
        self.assertEqual([asked.count(self.a.root / was) for was in self.PICNICS], [1, 1])
        for photo in (self.SCHOOL, *self.PICNICS.values()):
            self.assertEqual(self.where(photo), set())
        manifest = self.a.folder() / 'MANIFEST.md'
        text = manifest.read_text(encoding='utf-8')
        self.before = self.said()
        for was, now in self.PICNICS.items():
            self.assertIn(f'\n- {was}\n', text)
            text = text.replace(f'\n- {was}\n', f'\n- {quote}{now}{quote}\n')
        manifest.write_text(text, encoding='utf-8', newline='\n')
        self.build()

    def test_photos_on_the_list_that_he_moves(self) -> None:
        # Every photo of that name stays home, and the build gives the lines
        # to write, in quotes where the path has a # in it.
        self.moved("'")
        self.assertTrue(self.before.startswith('WARNING: '), self.before)
        for part in ('In place of `- photos/garden/picnic.jpg` and `- photos/pryor/picnic.jpg`: '
                     "`- 'photos/Album #3/picnic.jpg'`, `- 'photos/Album #4/picnic.jpg'` or "
                     f'`- {self.SCHOOL}`.', f'`fha set-aside --undo {self.a.folder().name}`'):
            self.assertEqual(self.before.count(part), 1, self.before)
        self.assertEqual(self.said(), '')
        self.assertEqual(self.where(self.SCHOOL), {'s-p1cn1c0001', 'thumbs'})
        for now in self.PICNICS.values():
            self.assertEqual(self.where(now), set())

    def test_one_that_no_page_would_show(self) -> None:
        # The catalog knows where he put it, also once it is out of date.
        self.picture(PICNIC, NORA)
        self.read_again()
        self.she_goes('--apply')
        (self.a.root / 'photos/old').mkdir()
        (self.a.root / PICNIC).rename(self.a.root / 'photos/old/picnic.jpg')
        self.scan()
        self.build()
        self.assertEqual(self.said(), '')
        self.edit(NOTES, 'title: Pryor family notes', 'title: Notes of the Pryor family')
        self.a.reindex()
        self.build()
        self.assertEqual(self.said(), '')

    def test_a_scan_that_goes_later_with_its_record(self) -> None:
        self.read_again()
        self.she_goes('--apply')
        code, _out, err = self.a.cli(MARRIAGE_SRC, '--alone', '--reason', REASON, '--apply')
        self.assertEqual(code, EXIT_CLEAN, err)
        self.assertFalse((self.a.root / alone_fixture.apply_fixture.MARRIAGE_JPG).exists())
        self.read_again()
        self.assertEqual(self.shown(), set())
        self.assertEqual(self.said(), '')

    def test_lines_on_the_list_that_fit_no_photo(self) -> None:
        # Without the quotes YAML reads each path as far as the ` #`.
        self.moved('')
        self.assertNotEqual(self.where('photos/Album #3/picnic.jpg'), set())
        said = self.said()
        self.assertTrue(said.startswith('WARNING: '), said)
        self.assertEqual(said.count('`- photos/Album`'), 1, said)
        # With the photos drive off nobody can tell, and no photo shows.
        (self.a.root / 'photos').rename(self.a.root / 'off')
        self.build()
        self.assertEqual(self.said(), '')

    def test_a_photo_on_the_list_that_he_renames(self) -> None:
        # Its record names only her, so it went with her. The photo did not,
        # and nothing says that she is in it now.
        new = 'photos/pryor/summer.jpg'
        self.picture(PICNIC, EDWIN, 'PUBLISH: Family Site')
        self.a.write('sources/other/picnic_s-p1cn1c0001.md', alone_fixture.plan_fixture._source(
            's-p1cn1c0001', 'A picnic', [NORA], ['[]\n'], files=[(PICNIC, 'original')]))
        self.read_again()
        self.she_goes('--apply')
        (self.a.root / PICNIC).unlink()
        self.picture(new, EDWIN, 'PUBLISH: Family Site')
        self.read_again()
        self.build()
        self.assertEqual(self.where(new), {'people', 'thumbs'})
        self.assertIn(f' if you deleted it: `- {PICNIC}`. Then build the site again', self.said())

    def test_a_portrait_he_chose_shows_with_the_reason_it_had(self) -> None:
        # Edwin's own code is on it, so nothing else would keep it home.
        self.a.write(EDWIN_FILE, self.a.person_text(EDWIN, f'profile_photo: {Path(PHOTO).name}\n'))
        self.read_again()
        self.she_goes('--apply')
        self.scan()
        self.assertEqual(self.shown(), {'profiles'})
        self.assertIn('it shows someone living', self.messages)
        self.assertNotIn(KEPT_OFF, self.messages)

    def test_a_photo_on_a_drive_that_is_not_connected(self) -> None:
        self.picture(PICNIC, EDWIN, NORA, 'PUBLISH: Family Site')
        self.read_again()
        self.assertIn(PICNIC, self.held())
        with contextlib.closing(sqlite3.connect(self.a.root / '.cache' / 'photos.sqlite')) as conn:
            for table in ('photos', 'photo_keywords', 'photo_people'):
                conn.execute(f"UPDATE {table} SET path = 'MISSING:' || path WHERE path = ?", (PICNIC,))
            conn.commit()
        self.assertIn(PICNIC, self.held())

    def test_a_photo_with_the_code_of_a_record_since_joined(self) -> None:
        # The kept record names her and does not list the photo, which has
        # the code of the record that was joined to it.
        joined = 's-j01ned0001'
        self.picture(PICNIC, EDWIN, f'SOURCE: {joined}')
        self.edit(MARRIAGE, f'id: {MARRIAGE_SRC}\n',
                  f'id: {MARRIAGE_SRC}\naliases: [{MARRIAGE_SRC}, {joined}]\n')
        self.read_again()
        self.build()
        self.assertEqual(self.where(PICNIC), set())
        self.she_goes('--apply')
        self.read_again()
        self.build()
        self.assertEqual(self.where(PICNIC), set())

    def test_a_record_that_names_nobody_goes_with_her(self) -> None:
        # It kept no photo home itself, so its picture of her would come out.
        picnic = 's-p1cn1c0001'
        self.picture(PICNIC, EDWIN, NORA, 'PUBLISH: Family Site')
        self.a.write(f'sources/other/picnic_{picnic}.md', alone_fixture.plan_fixture._source(
            picnic, 'A picnic', [], ['[]\n'], files=[(PICNIC, 'original')]))
        self.read_again()
        self.assertIn(PICNIC, self.a.plan([NORA, picnic], despite_tie=True).data['photos_held'])

    def test_a_file_name_in_other_capitals(self) -> None:
        # Only the photo itself says it is of her, and only the record puts
        # it on the site.
        self.picture(PICNIC, NORA)
        self.a.write(NOTES, alone_fixture.plan_fixture._source(
            NOTES_SRC, 'Pryor family notes', [EDWIN], ['[]\n'],
            files=[('photos/Pryor/Picnic.JPG', 'original')]))
        self.read_again()
        self.assertIn(PICNIC, self.held())


class WhatIsHeldTests(_Case):
    """The list for Nora is each photo that she keeps off the shared site,
    whoever or whatever else keeps it off too, and one that nobody has marked
    for the site as well. Edwin is dead, and Walter is living. The site is the
    measure: built before she goes, and built once she is gone, Walter has
    died, no record is private, no photo has the code of a lost record and
    every photo is marked for the site and in an album, with the list and
    without it."""

    def setUp(self) -> None:
        super().setUp()
        self.edit(WALTER_FILE, 'living: false', 'living: true')
        # Each has an old record, merged into theirs, that never said they died.
        for old, name, pid in ((OLD_NORA, 'Honora Pryor', NORA), (OLD_EDWIN, 'Ned Pryor', EDWIN)):
            self.a.write(f'people/stubs/pryor__old_{old}.md', (
                f'---\nid: {old}\nname: {name}\nliving: unknown\nstatus: merged\n'
                f'merged_into: {pid}\ntier: stub\n---\n'))
        # Two who stay: another Nora Pryor, who is dead, and Ruth, who is
        # living and has a blank among the names on faces.
        for pid, name, living in ((OTHER_NORA, 'Nora Pryor', 'false'), (RUTH, 'Ruth Pryor', 'true')):
            self.a.write(f'people/stubs/pryor__nora_{pid}.md', (
                f'---\nid: {pid}\nname: {name}\nliving: {living}\nface_tags: [""]\ntier: stub\n---\n'))
        self.edit(NORA_FILE, '\n---\n', '\nface_tags: [Aunt Nora]\n---\n')
        self.edit('fha.yaml', 'site:\n', 'site:\n  albums: [Reunions]\n')
        self.photos, self.codes, self.private = {PHOTO}, [], []
        # What is written in each photo that is no record's.
        marked = 'PUBLISH: Family Site'
        for name, *words in (
                ('marked', EDWIN, NORA, marked), ('unmarked', EDWIN, NORA),
                ('edwin', EDWIN, marked), ('porch', EDWIN, NORA), ('porch_back', marked),
                ('with-walter', EDWIN, NORA, WALTER, marked), ('walter', EDWIN, WALTER, marked),
                ('related', EDWIN, f'RELATED: {NORA}', marked),
                ('related-walter', EDWIN, NORA, f'RELATED: {WALTER}', marked),
                ('old-code', EDWIN, OLD_NORA, marked),
                ('named', EDWIN, marked), ('named-told', EDWIN, OTHER_NORA, marked),
                ('named-related', EDWIN, f'RELATED: {OTHER_NORA}', marked),
                # With her gone, the first two have no page to be on.
                ('hers', NORA, marked), ('hers-tagged', marked), ('hers-named', marked),
                ('hers-album', NORA, marked, 'ALBUM: Reunions'),
                ('hers-picnic', NORA, marked, f'RELATED: {alone_fixture.plan_fixture.PICNIC_EVENT}'),
                ('hers-and-his', NORA, marked, f'RELATED: {EDWIN}'),
                ('lost-record', EDWIN, NORA, marked, 'SOURCE: s-0000000001')):
            self.add(name, *words)
        # Each record lists a photo, and a second one like it a scan.
        both, home = [EDWIN, NORA], {'household_member': [EDWIN, NORA]}
        work = 'occupation', [EDWIN], {'subject': [EDWIN]}
        for name, kind, people, *claims in (
                ('of-her', 'photo', [NORA]), ('of-both', 'photo', both, work),
                ('drawing', 'creative-work', both, work), ('no-kind', 'photograph', both, work),
                ('poem', 'creative-work\nsubtype: poem', both, work),
                ('letter', 'letter', both), ('letter-of-him', 'letter', both, work),
                ('old-name', 'letter', both), ('his-old-name', 'letter', both, work),
                ('private', 'letter', both), ('private-his', 'letter', [EDWIN]),
                ('of-nobody', 'letter', both, ('occupation', [], {})),
                ('denied', 'letter', both, (*work, 'negated: true')),
                ('two-living', 'letter', [*both, WALTER]),
                ('two-living-home', 'letter', [*both, WALTER], (
                    'residence', [NORA, WALTER], {'household_member': [NORA, WALTER]})),
                ('birth', 'vital-record', both, (
                    'birth', [NORA, EDWIN], {'child': [NORA], 'father': [EDWIN]})),
                ('birth-by-role', 'vital-record', both, (
                    'birth', [EDWIN], {'child': [NORA], 'father': [EDWIN]})),
                ('witness', 'letter', both, (
                    'marriage', [*both, WALTER], {'spouse': both, 'witness': [WALTER]})),
                ('census', 'census', both, ('residence', both, home)),
                ('census-denied', 'census', both, ('residence', both, home, 'negated: true')),
                ('census-private', 'census', both, ('residence', both, home, 'restricted: true')),
                ('census-unread', 'census', both, ('residence', both, home, 'suggested'))):
            for scan in ('', '-scan'):
                self.record(name + scan, kind, people, claims, self.add(name + scan))
        for name in ('pages', 'by-hand'):
            self.record(name, 'letter', both, [work], self.add(name, EDWIN, NORA),
                        self.add(f'{name}-plain'), self.add(f'{name}-scan'))
        self.record('no-picture', 'letter', both, [], 'documents/letter/by-hand.pdf')
        # Her face or her code in a photo of a record that does not name her.
        self.record('face', 'photo', [EDWIN], [], self.add('face', NORA))
        self.record('private-face', 'photo', [EDWIN], [], self.add('private-face', NORA))
        self.record('old-face', 'letter', [EDWIN], [work],
                    self.add('old-face', OLD_NORA), self.add('old-face-scan'))
        self.record('tied', 'photo', [EDWIN], [], self.add('tied', f'RELATED: {NORA}'))
        self.record('album', 'photo', [EDWIN], [], self.add('album', NORA), self.add('album-scan'))
        self.record('album-walter', 'photo', both, [],
                    self.add('album-walter', WALTER), self.add('album-walter-scan'))
        self.record('named-album', 'photo', [EDWIN], [],
                    self.add('named-album'), self.add('named-album-scan'))
        # A face with the name both have is either's, unless a code says whose.
        self.faces = {f'{name}.jpg': ['Nora Pryor'] for name in (
            'named', 'named-told', 'named-related', 'named-album', 'hers-named')}
        self.faces['hers.jpg'] = self.faces['hers-tagged.jpg'] = ['Aunt Nora']
        # One photo of two records.
        for name, other, people in (('shared', 'photo', [EDWIN]), ('shared-hers', 'photo', [NORA]),
                                    ('shared-private', 'photo', [EDWIN])):
            photo = self.add(name)
            self.record(name, other, people, [], photo)
            self.record(f'{name}-letter', 'letter', both, [], photo)
        for photo in (alone_fixture.apply_fixture.MARRIAGE_JPG, alone_fixture.apply_fixture.CENSUS_JPG):
            self.picture(photo)
            self.photos.add(photo)

    # A private record that names only Edwin keeps these home.
    HIS = {'photos/pryor/private-his.jpg', 'documents/letter/private-his-scan.jpg'}
    # And one that went with her keeps each of these home by itself too.
    HERS = {'photos/pryor/of-her.jpg', 'photos/pryor/shared-hers.jpg'}

    def add(self, name: str, *words: str) -> str:
        photo = f'documents/letter/{name}.jpg' if name.endswith('-scan') else f'photos/pryor/{name}.jpg'
        self.picture(photo, *words)
        self.photos.add(photo)
        return photo

    def record(self, name: str, kind: str, people: list, claims, *photos: str) -> None:
        plan, written, n = alone_fixture.plan_fixture, [], len(self.codes)
        self.codes += [(Path(photo).name, f'SOURCE: s-h{n:09d}') for photo in photos]
        for cid, (what, who, roles, *more) in enumerate(claims):
            claim = plan._claim(f'c-h{n:08d}{cid}', what, 'As the record says', who, roles,
                                status='suggested' if more == ['suggested'] else 'accepted')
            written.append(claim.replace('  status:', f'  {more[0]}\n  status:')
                           if more and ':' in more[0] else claim)
        text = plan._source(f's-h{n:09d}', name, people, written or ['[]\n'],
                            files=[(photo, 'original') for photo in photos])
        text = text.replace('source_type: other', f'source_type: {kind}')
        for start, pid, old in (('old-name', NORA, OLD_NORA), ('his-old-name', EDWIN, OLD_EDWIN)):
            if name.startswith(start):
                text = text.replace(pid, old)
        rel = f'sources/letter/{name}_s-h{n:09d}.md'
        if 'private' in name and not claims and not name.endswith('-letter'):
            text = text.replace('\n---\n', '\nrestricted: true\n---\n', 1)
            self.private.append(rel)
        self.a.write(rel, text)

    def on_site(self) -> list[str]:
        self.scan()
        self.build()
        return sorted(photo for photo in self.photos if self.where(photo))

    def held(self) -> list[str]:
        """What MANIFEST.md lists for her, once it is seen to be just what
        would come out without it (and `HERS`), with her codes out of the
        photos too. `others` is what comes out all the same, when nobody and
        nothing else keeps a photo home any more."""
        self.a.reindex()
        before = set(self.on_site())
        code, _out, err = self.a.cli(NORA, '--despite-tie', '--reason', REASON, '--apply')
        self.assertEqual(code, EXIT_CLEAN, err)
        held = self.a.manifest_data()['photos_held']
        self.edit(WALTER_FILE, 'living: true', 'living: false')
        self.edit(f'people/stubs/pryor__old_{OLD_EDWIN}.md', 'living: unknown', 'living: false')
        for rel in self.private:
            self.edit(rel, '\nrestricted: true\n', '\n')
        self.words['lost-record.jpg'].remove('SOURCE: s-0000000001')
        for photo in self.photos:
            if photo.startswith('photos/'):
                self.picture(photo, *{
                    *self.words[Path(photo).name], 'PUBLISH: Family Site', 'ALBUM: Reunions'})
        self.a.reindex()
        self.others = set(self.on_site()) - before
        manifest = self.a.folder() / 'MANIFEST.md'
        text = manifest.read_text(encoding='utf-8')
        manifest.write_text(re.sub(r'^photos_held:\n(?:- .*\n)+', '', text, flags=re.M),
                            encoding='utf-8', newline='\n')
        for photo in self.photos:
            if photo.startswith('photos/'):
                self.picture(photo, *[word for word in self.words[Path(photo).name]
                                      if NORA not in word and word != OLD_NORA])
        self.assertEqual(sorted(set(self.on_site()) - before - self.others | self.HERS & set(held)), held)
        return held

    def test_somebody_living(self) -> None:
        # `fha process` writes the code of its record in each photo, and the
        # site takes the photos with one code together. One record was filed
        # by hand.
        for photo, code in self.codes:
            if not photo.startswith('by-hand'):
                self.words[photo].append(code)
        self.edit(NORA_FILE, 'living: false', 'living: true')
        held = self.held()
        for name in ('marked', 'unmarked', 'named', 'hers', 'hers-album', 'pages', 'pages-plain',
                     'by-hand', 'with-walter', 'private', 'private-face', 'lost-record',
                     'of-her', 'shared-hers'):
            self.assertIn(f'photos/pryor/{name}.jpg', held)
        for name in ('named-told', 'by-hand-plain'):
            self.assertNotIn(f'photos/pryor/{name}.jpg', held)
        # The scan of a record that names only her has moved away with it.
        self.assertNotIn('documents/letter/of-her-scan.jpg', held)
        self.assertEqual(self.others, {'photos/pryor/walter.jpg', *self.HIS})
        for name in ('census', 'denied', 'poem'):       # its page showed it
            self.assertNotIn(f'documents/letter/{name}-scan.jpg', held)
        # Her code in a photo does as much as the list. (The photo catalog
        # does not hold a scan under `documents/`.)
        photos = {photo for photo in held if photo.startswith('photos/')}
        for photo in photos:
            self.picture(photo, *self.words[Path(photo).name], NORA)
        self.assertEqual(photos & set(self.on_site()), set())

    def test_somebody_who_asked_to_be_left_out_where_every_photo_shows(self) -> None:
        self.edit(NORA_FILE, '\n---\n', '\nrestricted: by-request\n---\n')
        self.edit('fha.yaml', 'site:\n', 'site:\n  photos: all\n')
        held = self.held()
        self.assertIn('photos/pryor/unmarked.jpg', held)
        self.assertIn('documents/letter/census-scan.jpg', held)
        self.assertEqual(self.others, {'photos/pryor/walter.jpg', *self.HIS})

    def test_somebody_who_may_be_living_with_no_photo_catalog(self) -> None:
        self.edit(NORA_FILE, 'living: false', 'living: unknown')
        self.scan = lambda: None
        held = self.held()
        self.assertIn('photos/pryor/letter.jpg', held)
        # Only the catalog says that she is in these two.
        self.assertNotIn('photos/pryor/marked.jpg', held)
        self.assertEqual(self.others, {'photos/pryor/private-face.jpg', *self.HIS})

    def test_somebody_dead(self) -> None:
        # Two dead women have the name on this face. With one gone it means
        # the other, so the photo goes on her page: no privacy kept it home.
        self.photos.remove('photos/pryor/hers-named.jpg')
        # Her old record may be of somebody living, so what has its code is held.
        self.assertEqual(self.held(), ['photos/pryor/old-code.jpg', 'photos/pryor/old-face.jpg'])


class AlbumTests(_Case):
    """The four pages of an album, each with a record of its own. Nora is on
    page 2 and is living. The other three pages stay where they were."""

    PAGES = [f'photos/pryor/fairview-album-page-{n}.jpg' for n in range(1, 5)]
    RECORDS = [f's-pag300000{n}' for n in range(1, 5)]

    def setUp(self) -> None:
        super().setUp()
        self.edit(NORA_FILE, 'living: false', 'living: true')
        for n, (page, sid) in enumerate(zip(self.PAGES, self.RECORDS), 1):
            self.picture(page, f'SOURCE: {sid}')
            self.a.write(f'sources/other/fairview-album-page-{n}_{sid}.md', alone_fixture.plan_fixture._source(
                sid, f'Fairview album, page {n}', [EDWIN, NORA] if n == 2 else [EDWIN], ['[]\n'],
                files=[(page, 'original')]))

    def pages(self) -> list[set[str]]:
        """Where each page is on the shared site, built now."""
        self.a.reindex()
        self.scan()
        self.build()
        return [self.where(page) for page in self.PAGES]

    def leaves(self, *argv: str) -> None:
        before = self.pages()
        for n in (0, 2, 3):
            self.assertIn(self.RECORDS[n], before[n])
        code, _out, err = self.a.cli(*argv, '--reason', REASON, '--apply')
        self.assertEqual(code, EXIT_CLEAN, err)
        self.assertEqual(self.pages(), [before[0], set(), *before[2:]])

    def test_she_goes(self) -> None:
        self.leaves(NORA, '--despite-tie')

    def test_the_record_of_her_page_goes(self) -> None:
        self.leaves(self.RECORDS[1], '--alone')

    def test_the_record_of_a_page_with_nobody_living_on_it_goes(self) -> None:
        self.edit(NORA_FILE, 'living: true', 'living: false')
        self.a.reindex()
        self.assertEqual(self.a.plan([self.RECORDS[1]], alone=True).data['listed_too'], [])
        self.leaves(self.RECORDS[1], '--alone')

    def test_the_other_versions_of_a_page_are_that_page(self) -> None:
        def key(name: str) -> str:
            return same_photo_key(f'photos/pryor/{name}.jpg')
        for page in ('fairview-album-page-2', 'fairview-album-page-02', 'fairview-album'):
            for version in ('-crop', '-back', '-back-crop', '-restored', 'b', '-b'):
                if page[-1].isdigit() or version != 'b':
                    self.assertEqual(key(page + version), key(page))
        self.assertEqual(len({key(f'fairview-album{page}') for page in (
            '', '-page-1', '-page-2', '-page-12', '-page-2-crop')}), 4)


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
        # She is only heard on its recording, and no claim gives it a page.
        self.a.write(self.gone, without_her.replace('status: accepted', 'status: suggested').replace(
            '\n---\n', f'\nspeakers: [{NORA}]\n---\n', 1))
        self.assertTrue(self.kept_off())

    def test_one_naming_somebody_with_no_record_here_opens_nothing(self) -> None:
        # Set aside since, or never written: nothing says whether he is living.
        for name in ('p-0000000001', 'Frank Pryor'):
            with self.subTest(name):
                self.a.write(self.gone, self.kept.replace(WALTER, name))
                self.assertTrue(self.kept_off())

    def test_nor_when_a_story_names_them_too(self) -> None:
        # Only a claim names him, and the record tells of Edwin, who is dead, as well.
        self.a.write(self.gone, self.kept.replace(f'\n  - "[[{WALTER}|Walter Pryor]]"\n', '\n', 1).replace(
            WALTER, 'p-0000000001').replace(
            '```yaml\n', '```yaml\n- value: Edwin kept books\n  id: c-pn00000002\n  type: occupation\n'
            f'  persons: [{EDWIN}]\n  status: accepted\n', 1))
        self.a.write('notes/narratives/the-bees.md', 'Nora sold honey to [[p-0000000001|Frank Pryor]].\n')
        self.a.reindex()
        self.scan()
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

    def frank_goes(self) -> str:
        """Frank, who is living, stands beside Thomas in the portrait, so it
        is nowhere on the site, before he is set aside or after. Returns the
        folder he went into."""
        frank = 'p-fr4nk00001'
        self.write(f'people/stubs/pryor__frank_{frank}.md',
                   f'---\nid: {frank}\nname: Frank Pryor\nliving: true\ntier: stub\n---\n')
        _quiet(index_mod.build_index, self.root, {})
        write_photo_catalog(self.root, extra_people={Path(self.PICTURE).name: [(frank, 'pid-keyword')]})
        self.assertEqual(_quiet(site.run_site, self.root, self.out)['status'], 'ok')
        self.assertEqual(self.shown(), set())
        folder = re.search(r'--undo (\S+)', self.cli(frank, '--reason', 'No family of ours')).group(1)
        write_photo_catalog(self.root)
        self.quick()
        self.assertEqual(self.shown(), set())
        return folder

    def test_somebody_living_in_it_goes(self) -> None:
        # It comes out when he throws away the folder Frank went into.
        folder = self.frank_goes()
        shutil.rmtree(self.root / 'set-aside' / folder)
        self.quick()
        self.assertEqual(self.shown(), {self.CARD_SRC, self.PORTRAIT_SRC, 'people'})

    def test_somebody_living_in_it_goes_and_then_he_moves_it(self) -> None:
        folder = self.frank_goes()
        # Another photo has the same file name. It shows for as long as the
        # portrait is where MANIFEST.md lists it.
        name = Path(self.PICTURE).name
        other, moved = f'photos/school/{name}', f'photos/studio/{name}'
        for photo in (other, moved):
            (self.root / photo).parent.mkdir()
        shutil.copyfile(self.root / 'photos/calvin-hartley-garden.jpg', self.root / other)
        marked = {other: ['PUBLISH: Family Site', 'RELATED: p-7g8h9jkamb']}
        write_photo_catalog(self.root, extra_files=marked)
        self.assertEqual(_quiet(site.run_site, self.root, self.out)['status'], 'ok')
        self.assertIn('people', web_copies(site_files(self.out), other))
        (self.root / self.PICTURE).rename(self.root / moved)
        for record in (PORTRAIT, self.CARD):
            self.edit(record, self.PICTURE, moved)
        _quiet(index_mod.build_index, self.root, {})
        write_photo_catalog(self.root, extra_files=marked, folders={name: 'studio'})
        was, self.PICTURE = self.PICTURE, moved
        said = '\n'.join(self.quick()['messages'])
        self.assertEqual(self.shown(), set())
        self.assertNotIn('people', web_copies(site_files(self.out), other))
        # The build says why, and he writes the new place in the list.
        manifest = f'set-aside/{folder}/MANIFEST.md'
        for part in (manifest, f'In place of `- {was}`: `- {other}` or `- {moved}`.', '`photos_held:`'):
            self.assertIn(part, said)
        # With the photos drive off, the build cannot tell that he moved it.
        (self.root / 'photos').rename(self.root / 'off')
        self.assertNotIn(manifest, '\n'.join(self.quick()['messages']))
        (self.root / 'off').rename(self.root / 'photos')
        self.edit(manifest, f'photos_held:\n- {was}\n', f'photos_held:\n- {moved}\n')
        self.assertNotIn(manifest, '\n'.join(self.quick()['messages']))
        self.assertEqual(self.shown(), set())
        self.assertIn('people', web_copies(site_files(self.out), other))

    def test_a_line_he_puts_in_the_list_and_takes_out_again(self) -> None:
        # The list was empty, so no page of the site had read it.
        self.set_aside()
        write_photo_catalog(self.root)
        self.assertEqual(_quiet(site.run_site, self.root, self.out)['status'], 'ok')
        self.assertEqual(self.shown(), {self.CARD_SRC, 'people'})
        empty, one = 'photos_held: []\n', f'photos_held:\n- {self.PICTURE}\n'
        for old, new, shown in (empty, one, set()), (one, empty, {self.CARD_SRC, 'people'}):
            self.edit(f'set-aside/{self.folder}/MANIFEST.md', old, new)
            said = self.quick()
            self.assertEqual(self.shown(), shown)
            self.assert_targeted(said)
            self.assertIn(site_changes.PRIVACY_WAITING, said['notes'])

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
