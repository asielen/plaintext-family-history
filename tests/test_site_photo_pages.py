"""A photo's own page on the family site (TOOLING §12, "Photo pages").

A relative clicks a photo on her great-grandfather's page and reaches the
photo's own page: the picture large, its back and its other versions in a
row under it, a box over each marked face with the person's name, who is in
it and how they are related, what is written on the back, and where else the
photo appears. A photo showing a living person never gets a page on the
shared site, and a face that might be a living relative's is never boxed as
"Unidentified".
"""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import index as index_mod  # noqa: E402
from photoindex import _DDL as PHOTOS_DDL  # noqa: E402
from _lib import (  # noqa: E402
    load_fha_yaml, path_to_alias, photoindex_manifest_path, photoindex_record_manifest,
    write_path_manifest,
)
import test_event_privacy as tep  # noqa: E402

site_mod = tep.site_mod
MF = site_mod.media_file_name
THOMAS, LIVIA = tep.THOMAS, tep.LIVIA
OLD_LEO = 'p-hhhhhhhhhh'      # a second Leo Hartley, who died; tep.LEO is living
PORCH = 's-6666666666'
PORCH_CLAIM = 'c-6666666666'
PORCH_EVENT = 'e-6666666666'
PHOTO_JS = ROOT / 'tools' / 'templates' / 'vendor' / 'fha-photo.js'
HAS_NODE = shutil.which('node') is not None

try:
    from PIL import Image
    _PIL = True
except ImportError:   # pragma: no cover - Pillow ships with the tools
    _PIL = False

MARK = 'PUBLISH: Family Site'

# path -> (group, is_primary, role, caption, source id, keywords, people,
#          face regions [(name, type, area)])
FILES = {
    'family.jpg': ('g-family', 1, None, '', None, [MARK], [THOMAS],
                   [('Thomas Hartley', 'Face', {'X': 0.5, 'Y': 0.4, 'W': 0.2, 'H': 0.3}),
                    ('Mystery Guest', 'Face', {'X': 0.8, 'Y': 0.5, 'W': 0.1, 'H': 0.2}),
                    ('Rex', 'Pet', {'X': 0.2, 'Y': 0.8, 'W': 0.1, 'H': 0.1})]),
    'family-back.jpg': ('g-family', 0, 'back', 'Grandpa and a friend, 1901', None, [], [], []),
    'family-crop.jpg': ('g-family', 0, 'crop', '', None, [], [], []),
    'garden.jpg': ('g-garden', 1, None, 'In the garden', None, [MARK], [THOMAS, LIVIA], []),
    'leo.jpg': ('g-leo', 1, None, '', None, [MARK], [THOMAS],
                [('Leo Hartley', 'Face', {'X': 0.5, 'Y': 0.5, 'W': 0.2, 'H': 0.2})]),
    'unmarked.jpg': ('g-unmarked', 1, None, '', None, [], [THOMAS], []),
    'porch.jpg': ('g-porch', 1, None, 'On the porch', PORCH, [], [THOMAS], []),
}


# A photo taken with the phone held sideways: 400 by 200 stored pixels with
# Exif Orientation 6 (turn a quarter clockwise to view). The photo tool marks
# the face on the stored pixels (MWG regions), and the face is the red patch.
SIDEWAYS_FACE = {'X': 0.2, 'Y': 0.5, 'W': 0.2, 'H': 0.4}
SIDEWAYS = {
    'sideways.jpg': ('g-sideways', 1, None, '', None, [MARK], [THOMAS],
                     [('Thomas Hartley', 'Face', SIDEWAYS_FACE)]),
}


def _save_sideways(path: Path) -> None:
    """Write the sideways photo: blue, with the face region red."""
    im = Image.new('RGB', (400, 200), (0, 0, 255))
    f = SIDEWAYS_FACE
    im.paste((255, 0, 0), (round((f['X'] - f['W'] / 2) * 400), round((f['Y'] - f['H'] / 2) * 200),
                           round((f['X'] + f['W'] / 2) * 400), round((f['Y'] + f['H'] / 2) * 200)))
    exif = Image.Exif()
    exif[0x0112] = 6
    im.save(path, exif=exif)


def _build_catalog(root: Path, files: dict = FILES) -> None:
    """A fresh photo catalog as `fha photoindex` leaves it, written by hand."""
    folder = root / 'photos'
    folder.mkdir(exist_ok=True)
    (root / '.cache').mkdir(exist_ok=True)
    conn = sqlite3.connect(str(root / '.cache' / 'photos.sqlite'))
    conn.executescript(PHOTOS_DDL)
    for i, (name, spec) in enumerate(files.items()):
        group, primary, role, caption, sid, kws, people, faces = spec[:8]
        copy, comment = (tuple(spec[8:]) + (None, None))[:2]
        path = f'photos/{name}'
        if name in SIDEWAYS:
            _save_sideways(folder / name)
        else:
            Image.new('RGB', (400, 300), (30 * i % 255, 90, 60)).save(folder / name)
        conn.execute('INSERT INTO photos(path, group_id, is_primary, variant_role, caption, source_id, '
                     'variant_copy, user_comment, size) VALUES (?,?,?,?,?,?,?,?,?)',
                     (path, group, primary, role, caption, sid, copy, comment,
                      (folder / name).stat().st_size))
        for kw in kws + ([f'SOURCE: {sid}'] if sid else []):
            conn.execute('INSERT INTO photo_keywords(path, keyword) VALUES (?,?)', (path, kw))
        for pid in people:
            conn.execute('INSERT INTO photo_people(path, person_ref, via) VALUES (?,?,?)',
                         (path, pid, 'pid-keyword'))
        for fname, ftype, area in faces:
            conn.execute('INSERT INTO photo_face_regions(path, name, region_type, area_json) '
                         'VALUES (?,?,?,?)', (path, fname, ftype, json.dumps(area)))
    conn.execute("INSERT INTO photo_groups(group_id, primary_path, edtf_resolved, file_count) "
                 "VALUES ('g-family', 'photos/family.jpg', '1901~', 3)")
    conn.commit()
    conn.close()
    future = time.time() + 10_000
    os.utime(root / '.cache' / 'photos.sqlite', (future, future))
    manifest = {path_to_alias(p, 'photos', {}, root): p.stat().st_mtime
                for p in folder.rglob('*') if p.is_file()}
    manifest.update(photoindex_record_manifest(root))
    write_path_manifest(photoindex_manifest_path(root), manifest)


def _make_archive(root: Path, site_yaml: str, files: dict = FILES) -> None:
    tep.build_fixture_archive(root)
    (root / 'fha.yaml').write_text(
        'roots:\n  documents: documents\n  photos: photos\n' + site_yaml, encoding='utf-8')
    tep._person(root, OLD_LEO, 'Leo Hartley')
    tep._source(root, PORCH, 'Porch photo', 'photo', [THOMAS],
                tep._claim(PORCH_CLAIM, 'residence', [THOMAS], f'{{subject: [{THOMAS}]}}', '1901'),
                extra='files:\n  - file: photos/porch.jpg\n    role: front\n    is_primary: true\n')
    # An event whose member record is the porch photo: its page shows the
    # photo through the event reader, by path alone.
    tep._event(root, PORCH_EVENT, kind='gathering', subjects=[THOMAS], people=[THOMAS],
               sources=[PORCH], claims=[PORCH_CLAIM], title='Porch gathering')
    index_mod.build_index(root, load_fha_yaml(root))
    _build_catalog(root, files)


def _build(root: Path, out: Path, *, linked: bool = False, dry_run: bool = False):
    cfg = load_fha_yaml(root)
    conn = sqlite3.connect(str(root / '.cache' / 'index.sqlite'))
    conn.row_factory = sqlite3.Row
    builder = site_mod._SiteBuilder(conn, root, cfg, out, linked=linked)
    try:
        builder.prepare()
        if dry_run:
            return builder._page_count(), builder
        with redirect_stdout(io.StringIO()):
            pages = builder.run()
        return pages, builder
    finally:
        builder.close()
        conn.close()


class _PhotoPages(unittest.TestCase):
    site_yaml = 'site:\n  contact_email: keeper@example.com\n'
    linked = False

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.root = Path(cls._tmp.name)
        _make_archive(cls.root, cls.site_yaml)
        cls.out = cls.root / '.cache' / 'site'
        cls.pages, builder = _build(cls.root, cls.out, linked=cls.linked)
        cls.messages = list(builder.messages)

    def page(self, rel: str) -> str:
        return (self.out / rel).read_text(encoding='utf-8')

    def photo_page(self, key: str) -> str:
        return self.page('photos/' + site_mod.photo_page_name(key))

    def all_photo_pages(self) -> str:
        return ''.join(p.read_text(encoding='utf-8')
                       for p in sorted((self.out / 'photos').glob('*.html')))


@unittest.skipUnless(_PIL, 'Pillow not installed')
class PhotoPageTests(_PhotoPages):

    def test_a_front_back_and_crop_build_one_page_with_three_versions(self):
        html = self.photo_page('g-family')
        versions = re.findall(r'class="version-label">([^<]+)<', html)
        self.assertEqual(versions, ['Front, main', 'Cropped', 'Back'])
        self.assertIn('Versions of this photo <span class="count">3</span>', html)
        for name in ('family.jpg', 'family-crop.jpg', 'family-back.jpg'):
            self.assertIn(MF(f'photos/{name}'), html)

    def test_the_strip_shows_the_photo_once_and_links_to_its_page(self):
        strip = self.page(f'persons/{THOMAS}.html')
        strip = strip[strip.index('class="pcards pcards-strip"'):]
        strip = strip[:strip.index('</ul>')]
        self.assertEqual(strip.count(MF('photos/family.jpg')), 1)
        self.assertNotIn(MF('photos/family-back.jpg'), strip)
        self.assertIn('href="../photos/' + site_mod.photo_page_name('g-family') + '"', strip)

    def test_the_page_address_never_carries_the_file_name(self):
        for p in (self.out / 'photos').glob('*.html'):
            self.assertRegex(p.name, r'^photo-[0-9a-f]{16}\.html$')

    def test_a_named_face_is_boxed_where_the_photo_tool_put_it(self):
        html = self.photo_page('g-family')
        box = re.search(r'<span class="face-box" data-face="' + THOMAS + r'" style="([^"]+)">'
                        r'<span class="face-name">Thomas Hartley</span>', html)
        self.assertIsNotNone(box, html)
        self.assertEqual(box.group(1), 'left:40.0%;top:25.0%;width:20.0%;height:30.0%')

    def test_a_face_that_names_nobody_reads_unidentified_and_asks_nothing(self):
        # A photo page presents the photo; asking a reader for help is the
        # Questions page's job, even with a contact address set.
        html = self.photo_page('g-family')
        self.assertIn('face-box face-unknown', html)
        self.assertIn('<span class="face-name">Unidentified</span>', html)
        self.assertIn('>Unidentified</li>', html)
        self.assertNotIn('I know who this is', html)
        self.assertNotIn('mailto:', html)
        self.assertNotIn('Mystery Guest', html)

    def test_a_region_that_is_not_a_face_is_not_boxed(self):
        html = self.photo_page('g-family')
        self.assertEqual(html.count('class="face-box'), 2)
        self.assertIn('2 faces marked', html)

    def test_people_in_the_photo_are_listed_with_a_link(self):
        html = self.photo_page('g-family')
        people = html[html.index('class="photo-people"'):]
        self.assertIn(f'data-face="{THOMAS}"', people)
        self.assertIn(f'../persons/{THOMAS}.html', people)

    def test_the_back_inscription_shows_with_a_way_to_view_the_back(self):
        html = self.photo_page('g-family')
        self.assertIn('<h2>Written on it</h2>', html)
        self.assertEqual(html.count('Grandpa and a friend, 1901'), 1)
        self.assertIn('data-show-version="3">View this side</a>', html)
        self.assertNotIn('<figcaption>', html)   # the front says nothing of its own

    def test_the_date_is_the_photos_own(self):
        html = self.photo_page('g-family')
        self.assertIn('<dd><span class="date-words" title="1901~">about 1901</span></dd>', html)
        self.assertIn('A best guess, written on the photo', html)

    def test_a_photo_that_is_not_a_source_names_no_files(self):
        html = self.photo_page('g-family')
        self.assertNotIn('family-back.jpg', html)
        self.assertIn('400 by 300 pixels', html)

    def test_where_it_appears_lists_the_pages_that_show_it(self):
        html = self.photo_page('g-family')
        appears = html[html.index('Where this photo appears'):]
        self.assertIn(f'../persons/{THOMAS}.html', appears)

    def test_a_source_photo_says_so_and_shows_its_evidence(self):
        html = self.photo_page('g-porch')
        self.assertIn('<p class="photo-kind">Photo, Source</p>', html)
        self.assertIn('<h1>Porch photo</h1>', html)
        self.assertIn(f'Used as a source: <a href="../sources/{PORCH}.html">', html)
        self.assertIn('What it shows as evidence', html)
        self.assertIn('residence', html)
        # A source's record page lists its files already.
        self.assertIn('porch.jpg', html)

    def test_an_events_record_photo_links_its_photo_page(self):
        html = self.page(f'events/{PORCH_EVENT}.html')
        self.assertIn(MF('photos/porch.jpg'), html)
        self.assertIn('href="../photos/' + site_mod.photo_page_name('g-porch') + '"', html)

    def test_an_unmarked_photo_has_no_page(self):
        self.assertFalse((self.out / 'photos' / site_mod.photo_page_name('g-unmarked')).exists())

    def test_the_dry_run_counts_the_photo_pages_the_build_writes(self):
        out = self.root / '.cache' / 'site-dry'
        preview, _ = _build(self.root, out, dry_run=True)
        self.assertEqual(preview, self.pages)
        self.assertEqual(len(list((self.out / 'photos').glob('*.html'))), 2)


@unittest.skipUnless(_PIL, 'Pillow not installed')
class PhotoPagePrivacyTests(_PhotoPages):
    """Nothing about a living person reaches the shared build's photo pages."""

    def test_a_photo_showing_a_living_person_has_no_page_and_no_picture(self):
        self.assertFalse((self.out / 'photos' / site_mod.photo_page_name('g-garden')).exists())
        self.assertNotIn(MF('photos/garden.jpg'), self.all_photo_pages())
        self.assertFalse(list((self.out / 'media').rglob(MF('photos/garden.jpg'))))

    def test_no_photo_page_names_or_counts_the_living_person(self):
        pages = self.all_photo_pages()
        self.assertNotIn('Livia', pages)
        self.assertNotIn(LIVIA, pages)

    def test_a_face_whose_name_could_be_a_living_relative_keeps_the_photo_off(self):
        # Two Leo Hartleys, one living: the catalog ties the face to no one,
        # and the photo stays off rather than calling him "Unidentified".
        self.assertFalse((self.out / 'photos' / site_mod.photo_page_name('g-leo')).exists())
        self.assertNotIn(MF('photos/leo.jpg'), self.page(f'persons/{THOMAS}.html'))
        self.assertFalse(list((self.out / 'media').rglob(MF('photos/leo.jpg'))))


@unittest.skipUnless(_PIL, 'Pillow not installed')
class LinkedPreviewPhotoPageTests(_PhotoPages):
    """The owner's own preview shows every photo, with its real files."""
    site_yaml = ''
    linked = True

    def test_the_preview_gives_the_living_persons_photo_a_page(self):
        html = self.photo_page('g-garden')
        self.assertIn('Livia Hartley', html)
        self.assertIn('garden.jpg', html)

    def test_the_preview_has_no_email_link(self):
        self.assertNotIn('mailto:', self.photo_page('g-family'))


@unittest.skipUnless(_PIL, 'Pillow not installed')
class SidewaysPhotoTests(unittest.TestCase):
    """A photo taken with the phone held sideways shows upright on its
    shared page, as in the owner's photo program and his preview, and the
    box over the face sits on the face in both."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.root = Path(cls._tmp.name)
        _make_archive(cls.root, _PhotoPages.site_yaml, {**FILES, **SIDEWAYS})
        cls.shared = cls.root / '.cache' / 'site'
        cls.linked = cls.root / '.cache' / 'preview'
        _build(cls.root, cls.shared)
        _build(cls.root, cls.linked, linked=True)

    def box(self, out: Path) -> str:
        html = (out / 'photos' / site_mod.photo_page_name('g-sideways')).read_text(encoding='utf-8')
        box = re.search(r'<span class="face-box" data-face="' + THOMAS + r'" style="([^"]+)">', html)
        self.assertIsNotNone(box, html)
        return box.group(1)

    def copies(self) -> list[Path]:
        found = sorted((self.shared / 'media').rglob(MF('photos/sideways.jpg')))
        self.assertTrue(found, 'the sideways photo has no web copy')
        return found

    def test_every_web_copy_is_upright(self):
        # Upright, the 400 by 200 stored picture is 200 wide and 400 tall.
        for copy in self.copies():
            with Image.open(copy) as im:
                self.assertGreater(im.height, im.width, f'{copy.name} is lying on its side')

    def test_its_size_is_given_upright(self):
        html = (self.shared / 'photos' / site_mod.photo_page_name('g-sideways')).read_text(encoding='utf-8')
        self.assertIn('200 by 400 pixels', html)

    def test_the_face_box_lands_on_the_face(self):
        # Turned a quarter clockwise, the stored region (centre 0.2, 0.5;
        # 0.2 wide, 0.4 tall) is centred at 0.5 across and 0.2 down, 0.4
        # wide and 0.2 tall: left 30%, top 10%.
        expected = 'left:30.0%;top:10.0%;width:40.0%;height:20.0%'
        self.assertEqual(self.box(self.shared), expected)
        self.assertEqual(self.box(self.linked), expected)
        for copy in self.copies():
            with Image.open(copy) as im:
                im = im.convert('RGB')
                r, g, b = im.getpixel((round(0.5 * im.width), round(0.2 * im.height)))
                self.assertGreater(r, 200, f'the box on {copy.name} is not on the face')
                self.assertLess(b, 60, f'the box on {copy.name} is not on the face')


# One physical photo as photokin writes it: two prints of the same picture
# (copies a and b) and the back of the second, each file carrying the same
# labelled block; the AI's reading kept apart in the comment.
FARM_BLOCK = '[Photo A] Grandma at the farm\n[Photo B] Grandma at the farm, a reprint\n[Back B] Easter 1931'
FARM = {
    'farm-a.jpg': ('g-farm', 1, None, FARM_BLOCK, None, [MARK], [THOMAS], [], 'a',
                   'Kept by Aunt Rose.\n\n[AI Analysis]: A woman stands by a barn.\n\n'
                   'Its roof is new.\n\nCousin Jo: 555-0100'),
    'farm-b.jpg': ('g-farm', 0, None, FARM_BLOCK, None, [], [], [], 'b'),
    'farm-b-back.jpg': ('g-farm', 0, 'back', FARM_BLOCK, None, [], [], [], 'b'),
    'torn.jpg': ('g-torn', 1, None, 'Clara [Back] at the shore', None, [MARK], [THOMAS], []),
}


@unittest.skipUnless(_PIL, 'Pillow not installed')
class PhotoTextTests(_PhotoPages):
    """photokin writes one block of text to every file of a photo. A relative
    reads each part once, under the side it belongs to (#704)."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.root = Path(cls._tmp.name)
        _make_archive(cls.root, cls.site_yaml, {**FILES, **FARM})
        cls.out = cls.root / '.cache' / 'site'
        cls.pages, builder = _build(cls.root, cls.out)
        cls.messages = list(builder.messages)

    def test_each_part_of_the_block_shows_once(self):
        html = self.photo_page('g-farm')
        self.assertEqual(html.count('Easter 1931'), 1)
        self.assertEqual(html.count('Grandma at the farm, a reprint'), 1)
        self.assertNotIn('[Photo A]', html)
        self.assertNotIn('[Back B]', html)

    def test_the_writing_on_the_back_names_the_back_it_was_read_from(self):
        html = self.photo_page('g-farm')
        block = html[html.index('<h2>Written on it</h2>'):]
        self.assertIn('data-written-for="3"', block)
        self.assertIn('Back (copy b)</a>', block)

    def test_each_print_has_its_own_caption_line_named(self):
        html = self.photo_page('g-farm')
        self.assertIn('data-caption-for="1"', html)
        self.assertIn('data-caption-for="2 3"', html)   # the back of b shows b's line
        self.assertIn('<span class="caption-of">Front (copy a): </span>Grandma at the farm<', html)

    def test_the_ai_reading_stays_off_the_shared_site(self):
        # photokin's AI block runs to the end of the comment, so a note the
        # owner typed under it (a cousin's phone number) cannot be told apart:
        # the shared site shows none of it.
        html = self.photo_page('g-farm')
        self.assertNotIn('What an AI read in it', html)
        self.assertNotIn('stands by a barn', html)
        self.assertNotIn('555-0100', html)

    def test_the_owners_preview_shows_the_ai_reading_apart_in_paragraphs(self):
        out = self.root / '.cache' / 'site-linked'
        _build(self.root, out, linked=True)
        html = (out / 'photos' / site_mod.photo_page_name('g-farm')).read_text(encoding='utf-8')
        self.assertIn('What an AI read in it', html)
        self.assertIn('<p>A woman stands by a barn.</p>', html)
        self.assertNotIn('Kept by Aunt Rose', html)   # the owner's own note before it stays out

    def test_the_title_is_the_caption_not_its_label(self):
        self.assertIn('<h1>Grandma at the farm</h1>', self.photo_page('g-farm'))

    def test_a_label_in_the_middle_of_a_line_shows_the_text_whole_and_names_the_photo(self):
        html = self.photo_page('g-torn')
        self.assertIn('Clara [Back] at the shore', html)
        self.assertTrue(any('photos/torn.jpg' in m and 'middle of a line' in m
                            for m in self.messages), self.messages)

    def test_a_strip_shows_the_pictures_caption_without_the_back(self):
        strip = self.page(f'persons/{THOMAS}.html')
        self.assertNotIn('Easter 1931', strip)
        self.assertNotIn('[Photo A]', strip)

    def test_the_file_size_is_given(self):
        self.assertRegex(self.photo_page('g-family'), r'\d+(\.\d)? (B|KB)</dd>')


class PhotoTextSplitTests(unittest.TestCase):

    def test_labels_name_the_side_and_copy(self):
        slot = site_mod._photo_label_slot
        self.assertEqual(slot('Photo B'), ('front', 'b'))
        self.assertEqual(slot('Back'), ('back', None))
        self.assertEqual(slot('Back A'), ('back', 'a'))
        self.assertEqual(slot('Envelope Back'), ('envelope-back', None))
        self.assertEqual(slot('Page 3'), ('page-3', None))
        self.assertEqual(slot('Black and White'), ('bw', None))
        self.assertEqual(slot('Note 2'), ('note-2', None))

    def test_one_block_on_front_and_back_reads_once(self):
        texts = site_mod._photo_texts([
            {'index': 1, 'role': 'front', 'copy': None, 'caption': 'At the lake'},
            {'index': 2, 'role': 'back', 'copy': None, 'caption': 'At the lake'}])
        self.assertEqual([c['text'] for c in texts['captions']], ['At the lake'])
        self.assertEqual(texts['written'], [])

    def test_the_same_words_on_two_backs_show_once_naming_both(self):
        block = '[Photo] Picnic\n[Back] June 1950'
        texts = site_mod._photo_texts([
            {'index': 1, 'role': 'front', 'copy': None, 'caption': block},
            {'index': 2, 'role': 'back', 'copy': None, 'caption': block},
            {'index': 3, 'role': 'back-restored', 'copy': None, 'caption': block}])
        self.assertEqual(texts['written'], [{'label': None, 'text': 'June 1950', 'versions': [2, 3]}])

    def test_a_label_naming_no_version_stays_with_the_photo_named_in_plain_words(self):
        texts = site_mod._photo_texts([
            {'index': 1, 'role': 'front', 'copy': None, 'caption': '[Photo] Wedding\n[Envelope Back] To Rose'}])
        self.assertEqual(texts['written'], [{'label': 'Envelope, back', 'text': 'To Rose', 'versions': [1], 'apart': True}])

    def test_an_unlettered_print_beside_a_lettered_one_is_copy_a(self):
        # x.jpg, x-back.jpg, xb.jpg, xb-back.jpg: photokin calls the first
        # print "Photo A" and its back "Back A" (the letters on disk).
        block = '[Photo A] At the fair\n[Photo B] At the fair, reprint\n[Back A] Ma 1931\n[Back B] Pa 1932'
        texts = site_mod._photo_texts([
            {'index': 1, 'role': 'front', 'copy': None, 'caption': block},
            {'index': 2, 'role': 'back', 'copy': None, 'caption': block},
            {'index': 3, 'role': 'front', 'copy': 'b', 'caption': block},
            {'index': 4, 'role': 'back', 'copy': 'b', 'caption': block}])
        self.assertEqual(texts['written'], [{'label': None, 'text': 'Ma 1931', 'versions': [2]},
                                            {'label': None, 'text': 'Pa 1932', 'versions': [4]}])
        self.assertEqual([(c['label'], c['text'], c['versions']) for c in texts['captions']],
                         [(None, 'At the fair', [1]), (None, 'At the fair, reprint', [3])])

    def test_a_bare_label_leaves_a_side_that_has_its_own_lettered_block(self):
        block = '[Photo A] One\n[Photo B] Two\n[Back] Pencil note\n[Back B] Ink note'
        texts = site_mod._photo_texts([
            {'index': 1, 'role': 'front', 'copy': 'a', 'caption': block},
            {'index': 2, 'role': 'front', 'copy': 'b', 'caption': block},
            {'index': 3, 'role': 'back', 'copy': 'a', 'caption': block},
            {'index': 4, 'role': 'back', 'copy': 'b', 'caption': block}])
        self.assertEqual(texts['written'], [{'label': None, 'text': 'Pencil note', 'versions': [3]},
                                            {'label': None, 'text': 'Ink note', 'versions': [4]}])

    def test_a_back_shows_the_caption_of_its_own_print(self):
        block = '[Photo A] One\n[Photo B] Two\n[Back B] Ink note'
        texts = site_mod._photo_texts([
            {'index': 1, 'role': 'front', 'copy': 'a', 'caption': block},
            {'index': 2, 'role': 'front', 'copy': 'b', 'caption': block},
            {'index': 3, 'role': 'back', 'copy': 'b', 'caption': block}])
        self.assertEqual([c['for'] for c in texts['captions']], [[1], [2, 3]])

    def test_only_photokins_own_labels_split_the_text(self):
        sections, damaged = site_mod._photo_text_sections('[Photo courtesy of Aunt Rose] Picnic, 1950')
        self.assertEqual((sections, damaged), ([(None, '[Photo courtesy of Aunt Rose] Picnic, 1950')], False))
        sections, damaged = site_mod._photo_text_sections('[Note 2]\nFrom Rose\n[Black and White Back]\nStamp')
        self.assertEqual(sections, [('Note 2', 'From Rose'), ('Black and White Back', 'Stamp')])

    def test_an_ai_mark_mid_line_keeps_the_text_after_it(self):
        sections, _ = site_mod._photo_text_sections('Porch, see [AI Analysis] notes below')
        self.assertEqual(sections, [(None, 'Porch, see [AI Analysis] notes below')])

    def test_two_photos_on_one_scan_keep_their_numbers(self):
        texts = site_mod._photo_texts([
            {'index': 1, 'role': 'front', 'copy': None, 'caption': '[Photo 1] Ruth\n[Photo 2] Sam'}])
        self.assertEqual([(c['label'], c['text']) for c in texts['captions']],
                         [('Photo 1', 'Ruth'), ('Photo 2', 'Sam')])

    def test_photokins_numbered_photos_go_to_their_pages(self):
        # photokin's group block for doc-page1.jpg, doc-page2.jpg, doc-back.jpg
        # (its test_per_page_captions.py): the first page is the main file.
        block = '[Photo 1] Filed at the courthouse.\n[Photo 2] Second sheet.\n[Back] Postal stamp.'
        texts = site_mod._photo_texts([
            {'index': 1, 'role': None, 'copy': None, 'caption': block},
            {'index': 2, 'role': 'page-2', 'copy': None, 'caption': block},
            {'index': 3, 'role': 'back', 'copy': None, 'caption': block}])
        self.assertEqual([(c['label'], c['text'], c['for']) for c in texts['captions']],
                         [(None, 'Filed at the courthouse.', [1]), (None, 'Second sheet.', [2])])
        self.assertEqual(texts['written'], [{'label': None, 'text': 'Postal stamp.', 'versions': [3]}])

    def test_each_pages_own_caption_is_that_pages(self):
        # photokin 0.5's per-page captions: every page file holds its own words.
        texts = site_mod._photo_texts([
            {'index': 1, 'role': None, 'copy': None, 'caption': 'Dearest Nan,'},
            {'index': 2, 'role': 'page-2', 'copy': None, 'caption': 'The crossing took eleven days.'},
            {'index': 3, 'role': 'page-3', 'copy': None, 'caption': 'Your loving nephew, Will'}])
        self.assertEqual([(c['text'], c['for']) for c in texts['captions']],
                         [('Dearest Nan,', [1]), ('The crossing took eleven days.', [2]),
                          ('Your loving nephew, Will', [3])])
        self.assertEqual(texts['written'], [])

    def test_two_photos_on_one_scan_both_show_under_it(self):
        texts = site_mod._photo_texts([
            {'index': 1, 'role': None, 'copy': None, 'caption': '[Photo 1] Ruth\n[Photo 2] Sam'},
            {'index': 2, 'role': 'back', 'copy': None, 'caption': '[Photo 1] Ruth\n[Photo 2] Sam'}])
        self.assertEqual([(c['label'], c['for']) for c in texts['captions']],
                         [('Photo 1', [1]), ('Photo 2', [1])])

    def test_a_copys_back_with_no_scan_is_its_own_line_lit_with_that_copy(self):
        # "[Back B]" and no xb-back file: the words belong to copy b, shown as
        # a side there is no picture of and lit when copy b is shown, never
        # under copy a's back.
        block = '[Photo A] One\n[Photo B] Two\n[Back A] Pencil\n[Back B] Ink'
        texts = site_mod._photo_texts([
            {'index': 1, 'role': None, 'copy': None, 'caption': block},
            {'index': 2, 'role': None, 'copy': 'b', 'caption': block},
            {'index': 3, 'role': 'back', 'copy': None, 'caption': block}])
        self.assertEqual(texts['written'], [
            {'label': None, 'text': 'Pencil', 'versions': [3]},
            {'label': 'Back of copy b', 'text': 'Ink', 'versions': [2], 'apart': True}])
        texts = site_mod._photo_texts([
            {'index': 1, 'role': None, 'copy': None, 'caption': '[Photo] Wedding\n[Envelope Back] To Rose'}])
        self.assertTrue(texts['written'][0]['apart'])

    def test_a_side_with_no_picture_is_lit_with_its_copy(self):
        html = (ROOT / 'tools' / 'templates' / 'photo.html').read_text(encoding='utf-8')
        self.assertIn('<li data-written-for="{{ w.versions | join(\' \') }}">\n'
                      '        <p class="written-on">{{ w.label }} <span class="written-label">'
                      '(no picture of it here)</span></p>', html)

    def test_an_old_ai_tail_in_the_caption_is_not_a_caption(self):
        sections, damaged = site_mod._photo_text_sections('Porch\n[AI Analysis on 1952-06-01]: A porch.')
        self.assertEqual((sections, damaged), ([(None, 'Porch')], False))

    def test_the_ai_reading_is_only_the_marked_part_in_paragraphs(self):
        ai = site_mod._photo_ai_text
        self.assertEqual(ai('Mine.\n\nAI: A barn.'), ['A barn.'])
        self.assertEqual(ai('Mine only.'), [])
        self.assertEqual(ai('Mine.\n\n[AI Analysis]: Two men.\n\nA bakery.'), ['Two men.', 'A bakery.'])
        self.assertEqual(ai('', 'Porch\n[AI Analysis]: Old reading.'), ['Old reading.'])


class VersionWordsTests(unittest.TestCase):

    def test_each_version_is_named_in_a_readers_words(self):
        words = site_mod._version_words
        self.assertEqual(words(None, None), ('Front', 'The picture itself'))
        self.assertEqual(words('back', None), ('Back', 'Reverse side, with any inscription'))
        self.assertEqual(words('restored', None), ('Restored', 'A cleaned or repaired copy of the front'))
        self.assertEqual(words('crop', None), ('Cropped', 'A part of the front'))
        self.assertEqual(words('back-crop', None), ('Back, cropped', 'A part of the back'))
        self.assertEqual(words('page-2', None)[0], 'Page 2')
        self.assertEqual(words('envelope-back', None)[0], 'Envelope, back')
        self.assertEqual(words('back', 'b')[0], 'Back (copy b)')

    def test_versions_sort_picture_first_then_back_then_what_came_with_it(self):
        roles = ['envelope', 'back', 'crop', None, 'restored', 'negative']
        ordered = sorted(roles, key=site_mod._version_rank)
        self.assertEqual(ordered, [None, 'restored', 'crop', 'back', 'negative', 'envelope'])


class FaceBoxTurnTests(unittest.TestCase):
    """A face box follows the picture when a browser turns it upright."""

    def test_an_upright_picture_keeps_its_box(self):
        self.assertEqual(site_mod._upright_area((0.2, 0.3, 0.1, 0.2), None), (0.2, 0.3, 0.1, 0.2))
        self.assertEqual(site_mod._upright_area((0.2, 0.3, 0.1, 0.2), 1), (0.2, 0.3, 0.1, 0.2))

    def test_a_picture_turned_a_quarter_clockwise_turns_its_box(self):
        x, y, w, h = site_mod._upright_area((0.2, 0.3, 0.1, 0.2), 6)
        self.assertAlmostEqual(x, 0.7)
        self.assertAlmostEqual(y, 0.2)
        self.assertEqual((w, h), (0.2, 0.1))

    def test_a_picture_turned_upside_down_turns_its_box(self):
        x, y, w, h = site_mod._upright_area((0.2, 0.3, 0.1, 0.2), 3)
        self.assertAlmostEqual(x, 0.8)
        self.assertAlmostEqual(y, 0.7)


@unittest.skipUnless(HAS_NODE, 'node is not installed')
class PhotoScriptTests(unittest.TestCase):

    def test_zoom_steps_stay_between_the_smallest_and_largest(self):
        script = ('const p = require(process.argv[1]);'
                  'console.log(JSON.stringify([p.nextZoom(1, -1), p.nextZoom(1, 1), '
                  'p.nextZoom(4, 1), p.nextZoom(3, -1)]));')
        r = subprocess.run(['node', '-e', script, str(PHOTO_JS)], capture_output=True,
                           text=True, check=True)
        self.assertEqual(json.loads(r.stdout), [1, 1.5, 4, 2])

    def test_every_caption_line_of_the_version_shown_is_shown(self):
        # Two photos on one scan (both lines on version 1), a page of its
        # own (version 2), a back with no line (3), and a photo of one line.
        script = ('const p = require(process.argv[1]);'
                  'const f = ["1", "1", "2"];'
                  'console.log(JSON.stringify([p.shownCaptions(f, "1"), p.shownCaptions(f, "2"), '
                  'p.shownCaptions(f, "3"), p.shownCaptions(["1"], "3")]));')
        r = subprocess.run(['node', '-e', script, str(PHOTO_JS)], capture_output=True,
                           text=True, check=True)
        self.assertEqual(json.loads(r.stdout), [[True, True, False], [False, False, True],
                                                [False, False, False], [True]])


if __name__ == '__main__':
    unittest.main()
