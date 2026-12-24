"""
test_packet_set_aside.py - the photos in a packet after somebody who is in
them was set aside (SPEC §21, TOOLING §8).

What the owner gets: Nora's record is marked private, so a photo of her and
Edwin is not in the packet he makes about Edwin. Once she is set aside nobody
is tagged on the photo any more, and it still stays out. The list in the
folder's MANIFEST.md has the photo, and her record in the folder says why. The
packet says how many photos it left out for that, the preview too, and names
nobody. When only her being alive kept the photo off the family site, it goes
in the packet as it did before.

The archive is test_set_aside_plan.py's Pryor example (example-archive names).
Two records list the photo of Edwin and Nora, and one of them says that she is
in it. No record lists the picnic, which has both their codes.

Run: py -3.14 -m pytest tests/test_packet_set_aside.py -q
"""

from __future__ import annotations

import contextlib
import io
import shutil
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import packet  # noqa: E402
import photoindex  # noqa: E402
import test_site_set_aside_photo as fixture  # noqa: E402
from _lib import EXIT_CLEAN, EXIT_FAILURE, EXIT_WARNINGS, load_fha_yaml  # noqa: E402

EDWIN, EDWIN_FILE, NORA, NORA_FILE = fixture.EDWIN, fixture.EDWIN_FILE, fixture.NORA, fixture.NORA_FILE
WALTER, WALTER_FILE = fixture.WALTER, fixture.WALTER_FILE
PHOTO, PICNIC, LAKE = fixture.PHOTO, fixture.PICNIC, 'photos/pryor/picnic-by-the-lake.jpg'
MARRIAGE_JPG = fixture.alone_fixture.apply_fixture.MARRIAGE_JPG
SCAN = Path(MARRIAGE_JPG).name
# files/ has a copy for each record that lists the photo.
IN_FILES = ['files/edwin-and-nora (2).jpg', 'files/edwin-and-nora.jpg']
ALL = [*IN_FILES, 'photos/edwin-and-nora.jpg', 'photos/picnic.jpg']
SAID = ('photo(s) kept in the archive, not put in the packet (they stay home for somebody you set aside, '
        'whose record is marked restricted or cannot be read; MANIFEST.md in that folder in set-aside/ lists them)')


class PacketOfEdwinTests(fixture._Case):

    def setUp(self) -> None:
        super().setUp()
        self.edit(EDWIN_FILE, 'tier: stub', 'tier: curated')
        self.edit(NORA_FILE, f'profile_photo: {Path(PHOTO).name}\n', '')
        self.picture(PICNIC, EDWIN, NORA)
        self.packets = Path(self.a.tmp.name) / 'packets'

    def she_is(self, line: str) -> None:
        """Her record has this line, and the photos are read again."""
        self.edit(NORA_FILE, '\nliving: false\n', f'\nliving: false\n{line}\n'
                  if line.startswith('restricted') else f'\n{line}\n')
        self.read_again()

    def read_again(self) -> None:
        self.a.reindex()
        self.scan()

    def she_goes(self, *with_her: str) -> None:
        code, _out, err = self.a.cli(NORA, *with_her, '--despite-tie', '--reason', fixture.REASON, '--apply')
        self.assertEqual(code, EXIT_CLEAN, err)
        self.a.name = self.a.folder().name
        self.read_again()

    def command(self, *flags: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = packet._standalone_main([EDWIN, '--root', str(self.a.root), '-o', str(self.packets),
                                            '--overwrite', *flags])
        return code, out.getvalue(), err.getvalue()

    def photos(self, *flags: str) -> list[str]:
        """The photos of the two in Edwin's packet, made now. `said` has the
        lines, of the command and the README, about photos left out."""
        code, words, self.err = self.command(*flags)
        self.assertIn(code, (EXIT_CLEAN, EXIT_WARNINGS), self.err)
        files = [p for p in self.packets.glob('*/*/*') if p.is_file()]
        if files:
            words += (files[0].parents[1] / 'README.txt').read_text(encoding='utf-8')
            self.assertIn(SCAN, [p.name for p in files if p.parent.name == 'files'])
        self.said = [line for line in words.splitlines() if 'photo(s) kept' in line or 'private photo' in line]
        shutil.rmtree(self.packets, ignore_errors=True)
        return sorted(f'{p.parent.name}/{p.name}' for p in files if p.name.startswith(('edwin-and-nora', 'picnic')))

    def left_out(self, count: int, *flags: str) -> None:
        """None of the photos is in the packet, and it says so for this many,
        in the preview too. For 0 it says nothing."""
        self.assertEqual(self.photos(*flags), [])
        note = 'photo was left out of the packet; it stays' if count == 1 else \
            'photos were left out of the packet; they stay'
        self.assertEqual(self.said, [f'{count} {SAID}', f'  - {count} private {note} in your archive.'] if count else [])
        self.photos('--dry-run', *flags)
        self.assertEqual(self.said, [f'{count} {SAID}'] if count else [])

    def all_go(self, *flags: str) -> None:
        self.assertEqual((self.photos(*flags), self.said), (ALL, []))

    def test_she_asked_to_be_left_out(self) -> None:
        self.she_is('restricted: by-request')
        for flags in ((), ('--include-restricted',)):
            self.left_out(0, *flags)
        self.she_goes()
        for flags in ((), ('--include-restricted',)):
            self.left_out(2, *flags)

    def test_she_is_restricted(self) -> None:
        self.she_is('restricted: true')
        self.left_out(0)
        self.all_go('--include-restricted')
        self.she_goes()
        self.left_out(2)
        self.all_go('--include-restricted')

    def test_she_is_restricted_for_dna(self) -> None:
        # DNA opens only with both flags.
        self.she_is('restricted: dna')
        self.she_goes()
        self.left_out(2, '--include-restricted')
        self.all_go('--include-restricted', '--include-dna')

    def test_she_is_only_living(self) -> None:
        self.she_is('living: true')
        self.all_go()
        self.she_goes()
        self.assertIn(PICNIC, self.a.manifest_data()['photos_held'])
        self.all_go()

    def test_somebody_set_aside_with_her_is_restricted(self) -> None:
        # One list for the folder: it does not say whom each photo is kept for.
        self.edit(WALTER_FILE, '\nliving: false\n', '\nliving: false\nrestricted: true\n')
        self.she_is('living: true')
        self.she_goes(WALTER)
        self.left_out(2)
        self.all_go('--include-restricted')

    def test_a_photo_he_moves_and_then_scans_the_back_of(self) -> None:
        self.she_is('restricted: by-request')
        self.she_goes()
        (self.a.root / PICNIC).unlink()
        self.picture('photos/albums/summer/picnic.jpg', EDWIN, NORA)
        self.picture('photos/albums/summer/picnic_back.jpg', EDWIN)
        # The scan of the marriage goes with its record, as before, and the
        # list has it too. He moves it as well.
        new = f'documents/weddings/{SCAN}'
        (self.a.root / new).parent.mkdir()
        (self.a.root / MARRIAGE_JPG).rename(self.a.root / new)
        self.edit(fixture.MARRIAGE, MARRIAGE_JPG, new)
        self.read_again()
        self.left_out(2)
        self.assertNotIn('MANIFEST.md', self.err)

    def test_another_photo_with_the_file_name_of_the_listed_one(self) -> None:
        # The listed one is in its place, so the other is a photo of its own.
        self.she_is('restricted: by-request')
        self.she_goes()
        self.picture('photos/school/picnic.jpg', EDWIN)
        self.read_again()
        self.assertEqual((self.photos(), self.said[0]), (['photos/picnic.jpg'], f'2 {SAID}'))

    def test_a_photo_that_he_deleted_is_not_counted(self) -> None:
        self.she_is('restricted: by-request')
        self.she_goes()
        (self.a.root / PICNIC).unlink()
        photoindex.run_reconcile(self.a.root, load_fha_yaml(self.a.root))
        self.left_out(1)

    def test_a_photo_on_the_list_that_he_renames(self) -> None:
        # Nothing says that she is in it now, so it goes in. Only he is told.
        self.she_is('restricted: true')
        self.she_goes()
        manifest, new = f'set-aside/{self.a.name}/MANIFEST.md', 'photos/pryor/porch.jpg'
        (self.a.root / PHOTO).rename(self.a.root / new)
        self.words['porch.jpg'] = self.words.pop(Path(PHOTO).name)
        for record in (fixture.NOTES, fixture.MARRIAGE):
            self.edit(record, PHOTO, new)
        self.read_again()
        for flags in ((), ('--dry-run',), ('--no-photos',)):
            with self.subTest(flags=flags):
                code, _out, err = self.command(*flags)
                self.assertEqual((code, err.count(manifest)), (EXIT_WARNINGS, 1), err)
                self.assertIn(f'WARNING: {manifest} lists photos to stay home that are not where it says', err)
                self.assertIn(f' if you deleted it: `- {PHOTO}`. Then build the packet again', err)
                self.assertEqual(len(list(self.packets.glob('*/files/porch*.jpg'))), 2)
        [readme] = self.packets.glob('*/README.txt')
        self.assertNotIn('set-aside', readme.read_text(encoding='utf-8'))
        # The flag opens her photos, and with the drive off none of them goes.
        self.assertNotIn(manifest, self.command('--include-restricted')[2])
        (self.a.root / 'photos').rename(self.a.root / 'off')
        self.assertNotIn(manifest, self.command('--no-photos')[2])
        (self.a.root / 'off').rename(self.a.root / 'photos')
        # He writes its new place in the list.
        self.edit(manifest, f'- {PHOTO}\n', f'- {new}\n')
        self.assertNotIn(manifest, self.command()[2])
        self.assertEqual(list(self.packets.glob('*/*/porch*.jpg')), [])

    # A photo that he renames is no longer the one on the list, and one that
    # comes later never was. The codes in it still say that she is in it.

    def test_her_code_in_a_photo_on_no_list(self) -> None:
        self.a.write(f'people/stubs/pryor__old_{fixture.OLD_NORA}.md', (
            f'---\nid: {fixture.OLD_NORA}\nname: Honora Pryor\nliving: false\nstatus: merged\n'
            f'merged_into: {NORA}\ntier: stub\n---\n'))
        self.she_is('restricted: by-request')
        for listed in (0, 2):           # she is in the archive, and then set aside
            for word in (NORA, fixture.OLD_NORA, f'RELATED: {NORA}'):
                with self.subTest(word=word, listed=listed):
                    self.picture(LAKE, EDWIN, word)
                    self.read_again()
                    self.left_out(listed)
            self.picture(LAKE, EDWIN)
            self.read_again()
            self.assertEqual(self.photos(), [f'photos/{Path(LAKE).name}'])
            if not listed:
                (self.a.root / LAKE).unlink()
                self.she_goes()
        self.edit(f'set-aside/{self.a.name}/{NORA_FILE}', 'restricted: by-request\n', '')
        self.picture(LAKE, EDWIN, NORA)
        self.read_again()
        self.assertEqual(self.photos(), sorted([*ALL, f'photos/{Path(LAKE).name}']))

    def test_only_the_code_of_a_record_set_aside_by_itself(self) -> None:
        # The notes name her. The other record of the photo does not.
        self.she_is('restricted: by-request')
        self.left_out(0)
        self.set_aside()
        self.read_again()
        self.left_out(0)

    def test_a_back_with_a_record_of_its_own_leaves_the_front_alone(self) -> None:
        # Only the back names her, and the front is a photo of its own.
        fixture.HeldForHerTests.front_and_back(self, 'picnic-porch', EDWIN, NORA)
        self.she_is('restricted: true')
        front = ['files/picnic-porch.jpg', 'photos/picnic-porch.jpg']
        self.assertEqual((self.photos(), self.said), (front, []))
        self.she_goes()
        self.assertEqual(self.photos(), front)
        self.assertEqual(self.said[0], f'3 {SAID}')

    def test_the_camera_raw_file_that_a_record_lists(self) -> None:
        # The photo catalog holds it, so it is on the list too, and every kind
        # of file that a record lists goes in files/.
        raw = 'photos/pryor/picnic.dng'
        shutil.copy(self.a.root / PICNIC, self.a.root / raw)
        self.words['picnic.dng'] = [EDWIN, NORA]
        self.lists(fixture.MARRIAGE, raw)
        self.she_is('restricted: true')
        self.left_out(0)
        self.assertIn('files/picnic.dng', self.photos('--include-restricted'))
        self.she_goes()
        self.left_out(2)
        self.assertIn('files/picnic.dng', self.photos('--include-restricted'))

    def test_with_no_photos_folder(self) -> None:
        # Two records in the packet list the photo, so it could go in files/.
        # A second one has the code of one of them, which does not list it.
        self.picture(LAKE, f'SOURCE: {fixture.NOTES_SRC}', EDWIN, NORA)
        self.read_again()
        self.assertEqual(self.photos('--no-photos'), IN_FILES)
        self.she_is('restricted: by-request')
        self.left_out(0, '--no-photos')
        self.picture('photos/pryor/barn.jpg', EDWIN)
        self.assertIn('Photo index is stale', self.command()[2])
        self.left_out(0, '--no-photos')
        self.she_goes()
        for catalog in ('that is up to date', 'that is not there'):
            with self.subTest(catalog):
                self.left_out(1, '--no-photos')
            (self.a.root / '.cache' / 'photos.sqlite').unlink(missing_ok=True)

    def test_the_undo(self) -> None:
        self.she_is('restricted: true')
        self.she_goes()
        code, _out, err = self.a.undo('--apply')
        self.assertEqual(code, EXIT_CLEAN, err)
        self.read_again()
        self.left_out(0)
        self.edit(NORA_FILE, 'restricted: true\n', '')
        self.read_again()
        self.all_go()

    def test_her_file_dragged_back_by_hand(self) -> None:
        # The records that named her still do not, so only the list has the
        # photo they keep, and her own record says whether it may go.
        self.she_is('restricted: true')
        self.she_goes()
        (self.a.folder() / NORA_FILE).rename(self.a.root / NORA_FILE)
        self.read_again()
        self.left_out(2)
        self.edit(NORA_FILE, 'restricted: true\n', '')
        self.read_again()
        self.all_go()

    def test_her_record_cannot_be_read(self) -> None:
        self.she_is('living: true')
        self.she_goes()
        (self.a.folder() / NORA_FILE).write_text('Nora Pryor\n', encoding='utf-8')
        self.left_out(2, '--include-restricted')

    def test_the_list_cannot_be_read(self) -> None:
        # Nobody can tell which photos were on it, so no packet is made.
        self.she_is('restricted: by-request')
        self.she_goes()
        name = f'set-aside/{self.a.name}/MANIFEST.md'
        manifest = self.a.root / name
        not_read = f'The list of photos that stay home (`photos_held:`) in {name} cannot be read'
        damaged = manifest.read_text(encoding='utf-8').replace('\nphotos_held:\n', '\nphotos_held: |\n')
        for change, words in (
                (lambda: manifest.write_text(damaged, encoding='utf-8'), f'{not_read}, so'),
                (manifest.unlink, f'{not_read} (the file is gone), so'),
                # A set-aside that was cut off has written no list yet.
                (lambda: (manifest.parent / 'UNFINISHED.json').write_text('{}', encoding='utf-8'),
                 'Run `fha set-aside --resume-undo` to put everything back')):
            change()
            for flags in ((), ('--dry-run',), ('--no-photos',)):
                with self.subTest(words, flags=flags):
                    code, _out, err = self.command(*flags)
                    self.assertEqual((code, self.packets.exists()), (EXIT_FAILURE, False))
                    self.assertIn('ERROR: The packet was not made. ', err)
                    self.assertIn(words, err)
                    self.assertTrue(err.endswith(' Then run `fha packet` again.\n'), err)
        # He writes it by hand, as the message says to. It names nobody, and
        # her record in the folder says whose list it is.
        (manifest.parent / 'UNFINISHED.json').unlink()
        manifest.write_text(f'```yaml\nphotos_held:\n- {PHOTO}\n- {PICNIC}\n```\n', encoding='utf-8')
        self.left_out(2)

    def test_a_folder_with_no_list(self) -> None:
        # She was set aside before there was a list, or he has misspelt the
        # word. Her code is in the picnic, and nothing says that she is in the
        # other photo, so that one goes in. Only he is told.
        self.she_is('restricted: true')
        self.she_goes()
        manifest = f'set-aside/{self.a.name}/MANIFEST.md'
        self.edit(manifest, '\nphotos_held:\n', '\nPhotos_held:\n')
        self.assertEqual((self.photos(), self.said), ([*IN_FILES, 'photos/edwin-and-nora.jpg'], []))
        for flags in ((), ('--dry-run',), ('--no-photos',)):
            with self.subTest(flags=flags):
                code, _out, err = self.command(*flags)
                self.assertEqual((code, err.count(manifest)), (EXIT_WARNINGS, 1), err)
                self.assertIn(f'WARNING: {manifest} has no `photos_held:`', err)
                self.assertIn(f'`fha set-aside --undo {self.a.name} --apply`, then `fha photoindex`', err)
        [readme] = self.packets.glob('*/README.txt')
        self.assertNotIn('set-aside', readme.read_text(encoding='utf-8'))
        # The flag opens her photos, and a packet shows somebody living.
        self.assertNotIn(manifest, self.command('--include-restricted')[2])
        self.edit(f'set-aside/{self.a.name}/{NORA_FILE}', 'living: false\nrestricted: true', 'living: true')
        self.assertNotIn(manifest, self.command()[2])


if __name__ == '__main__':
    unittest.main()
