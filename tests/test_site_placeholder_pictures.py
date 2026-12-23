"""test_site_placeholder_pictures.py - a person with no photo gets a picture.

What a relative sees: Ida Mae Castle has no photo, so her page shows one of
eight ready-drawn pictures (a wall map, an astrolabe, a silhouette, a toy
theatre, an embroidery hoop, a vector screen, a leaded window, a playing card) where her portrait would be, in the version for a
woman. The same person always gets the same design, worked out from the
person's ID; a person whose sex is not recorded gets the unfinished version;
a real portrait always wins; and only the pictures a build uses are copied
into the site (TOOLING §12, person page head; docs/DESIGN.md, Portraits).
"""
from __future__ import annotations

import hashlib
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_site import ROOT, _Base, site  # noqa: E402

FIRST = ('map', 'astrolabe', 'silhouette', 'theatre', 'hoop')
ADDED = ('screen', 'window', 'card')
DESIGNS = FIRST + ADDED
PLACEHOLDERS = ROOT / 'design' / 'placeholders'


def expected_stem(pid: str, version: str) -> str:
    """The rule the pictures were drawn for, written out independently: the
    SHA-1 of the person's ID, modulo the first five designs in a fixed order,
    then one person in six for the screen, one in seven for the window and one
    in eight for the card, each decided by the design's name and the ID."""
    def sha(text):
        return int(hashlib.sha1(text.encode('utf-8')).hexdigest(), 16)
    design = FIRST[sha(pid) % 5]
    design = 'screen' if sha(f'screen:{pid}') % 6 == 0 else design
    design = 'window' if sha(f'window:{pid}') % 7 == 0 else design
    design = 'card' if sha(f'card:{pid}') % 8 == 0 else design
    return f'{design}-{version}'


class PickerTests(unittest.TestCase):

    def test_the_design_comes_from_the_person_id(self):
        for pid in ('p-de957bcda1', 'p-agg57k0gwy', 'p-s5a8g87at3', 'p-aaaaaaaaaa'):
            self.assertEqual(site.placeholder_picture(pid, 'M'), expected_stem(pid, 'male'))

    def test_the_reference_picks(self):
        # The examples the pictures' own picker prints.
        self.assertEqual(site.placeholder_picture('p-de957bcda1', 'M'),
                         expected_stem('p-de957bcda1', 'male'))
        self.assertEqual(site.placeholder_picture('p-agg57k0gwy', 'F'),
                         expected_stem('p-agg57k0gwy', 'female'))
        self.assertEqual(site.placeholder_picture('p-s5a8g87at3', None),
                         expected_stem('p-s5a8g87at3', 'unknown'))

    def test_a_new_design_never_swaps_one_old_picture_for_another(self):
        # A relative who knows a person by their picture finds it again after
        # the tools are updated, or finds one of the new ones: never a
        # different old one.
        for i in range(500):
            pid = f'p-{i:010d}'
            before = FIRST[int(hashlib.sha1(pid.encode('utf-8')).hexdigest(), 16) % 5]
            now = site.placeholder_picture(pid, 'F').removesuffix('-female')
            self.assertIn(now, (before,) + ADDED, pid)

    def test_every_design_gets_an_even_share(self):
        counts = dict.fromkeys(DESIGNS, 0)
        for i in range(8000):
            counts[site.placeholder_picture(f'p-{i:010d}', 'M').removesuffix('-male')] += 1
        for design, n in counts.items():
            self.assertTrue(850 < n < 1150, f'{design}: {n} of 8000')

    def test_an_id_typed_in_capitals_is_the_same_person(self):
        self.assertEqual(site.placeholder_picture('P-DE957BCDA1', 'M'),
                         site.placeholder_picture('p-de957bcda1', 'M'))

    def test_recorded_sex_picks_the_version(self):
        pid = 'p-de957bcda1'
        for sex, version in (('M', 'male'), ('m', 'male'), (' F ', 'female'), ('f', 'female'),
                             ('intersex', 'unknown'), ('unknown', 'unknown'), ('', 'unknown'),
                             (None, 'unknown'), ('Male', 'unknown')):
            self.assertTrue(site.placeholder_picture(pid, sex).endswith(f'-{version}'), sex)

    def test_every_picture_ships_with_the_tools(self):
        for design in DESIGNS:
            for version in ('male', 'female', 'unknown'):
                f = PLACEHOLDERS / f'{design}-{version}.svg'
                self.assertTrue(f.is_file(), f)
                self.assertNotIn('<script', f.read_text(encoding='utf-8'))


class PersonPagePictureTests(_Base):

    def _picture(self, pid: str) -> str | None:
        """The src of the placeholder on a person's page, or None."""
        m = re.search(r'<img class="person-portrait portrait-placeholder" src="([^"]+)" alt="">',
                      self._read(f'persons/{pid}.html'))
        return m.group(1) if m else None

    def _copied(self) -> set[str]:
        folder = self.out_dir / 'assets' / 'placeholders'
        return {f.name for f in folder.iterdir()} if folder.is_dir() else set()

    def test_a_man_a_woman_and_a_person_of_unrecorded_sex(self):
        self._seed_person('p-de957bcda1', 'Thomas Edward Hartley', surname='Hartley', sex='M')
        self._seed_person('p-agg57k0gwy', 'Ida Mae Castle', surname='Castle', sex='F')
        self._seed_person('p-s5a8g87at3', 'Susan Cole', surname='Cole', sex=None)
        self._run()
        for pid, version in (('p-de957bcda1', 'male'), ('p-agg57k0gwy', 'female'),
                             ('p-s5a8g87at3', 'unknown')):
            stem = expected_stem(pid, version)
            self.assertEqual(self._picture(pid), f'../assets/placeholders/{stem}.svg')
            copied = self.out_dir / 'assets' / 'placeholders' / f'{stem}.svg'
            self.assertEqual(copied.read_bytes(), (PLACEHOLDERS / f'{stem}.svg').read_bytes())
            self.assertNotIn('No photo yet', self._read(f'persons/{pid}.html'))

    def test_only_the_pictures_the_build_uses_are_copied(self):
        # A living relative gets no page on the shared site, so no picture of
        # theirs is copied either.
        self._seed_person('p-de957bcda1', 'Thomas Edward Hartley', surname='Hartley', sex='M')
        self._seed_person('p-agg57k0gwy', 'Ida Mae Castle', surname='Castle', sex='F',
                          living='true')
        self._run()
        # The person pictures only: the home page's Hartley family line,
        # with no photo, also uses one of the story drawings.
        people = {f for f in self._copied() if not f.startswith('story-')}
        self.assertEqual(people, {f'{expected_stem("p-de957bcda1", "male")}.svg'})
        self.assertFalse((self.out_dir / 'persons' / 'p-agg57k0gwy.html').exists())

    def test_two_builds_give_the_same_picture(self):
        self._seed_person('p-agg57k0gwy', 'Ida Mae Castle', surname='Castle', sex='F')
        self._run()
        first = self._picture('p-agg57k0gwy')
        self._run()
        self.assertEqual(self._picture('p-agg57k0gwy'), first)

    def test_the_picture_is_decoration(self):
        # alt="" is how a screen reader is told to skip an image.
        self._seed_person('p-agg57k0gwy', 'Ida Mae Castle', surname='Castle', sex='F')
        self._run()
        self.assertIsNotNone(self._picture('p-agg57k0gwy'))

    def test_a_real_portrait_wins(self):
        (self.archive_root / 'fha.yaml').write_text('roots:\n  photos: photos\n', encoding='utf-8')
        photo = self.archive_root / 'photos' / '1890' / 'ida.jpg'
        photo.parent.mkdir(parents=True, exist_ok=True)
        photo.write_bytes(b'not-a-real-image-but-exists')
        self._seed_person('p-agg57k0gwy', 'Ida Mae Castle', surname='Castle', sex='F',
                          frontmatter_extra='profile_photo: ida.jpg')
        self._run(linked=True)
        html = self._read('persons/p-agg57k0gwy.html')
        self.assertIn('alt="Portrait of Ida Mae Castle"', html)
        self.assertIsNone(self._picture('p-agg57k0gwy'))
        self.assertEqual(self._copied(), set())


class PrintTests(unittest.TestCase):

    def test_the_picture_stays_off_paper(self):
        # A printed page leaves the photo's place empty, as it does with
        # the "No photo yet" box: the picture is decoration, and ink.
        from test_site_print import _hidden_selectors, _print_block
        css = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')
        self.assertIn('.portrait-placeholder', _hidden_selectors(_print_block(css)))


if __name__ == '__main__':
    unittest.main()
