"""A photo's own page on the family site (TOOLING §12, "Photo pages").

A relative clicks a photo on her great-grandfather's page and reaches the
photo's own page: the picture large, its back and its other versions in a
row under it, a box over each marked face with the person's name, who is in
it and how they are related, what is written on the back, and where else the
photo appears. A photo showing a living person never gets a page on the
shared site, and a face that might be a living relative's is never boxed as
"Not identified".
"""
from __future__ import annotations

import html as html_mod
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
import unittest.mock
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
VIEWER_JS = ROOT / 'tools' / 'templates' / 'vendor' / 'fha-viewer.js'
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
    tep._source(root, PORCH, 'Porch photo', 'letter', [THOMAS],
                tep._claim(PORCH_CLAIM, 'residence', [THOMAS], f'{{subject: [{THOMAS}]}}', '1901')
                # A second fact, whose sentence the shared copy holds back
                # because it also names a living person.
                + tep._claim('c-6666666667', 'occupation', [THOMAS, tep.LEO],
                             f'{{subject: [{THOMAS}], witness: [{tep.LEO}]}}', '1902'),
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
        versions = re.findall(r'class="ws-film-label">([^<]+)<', html)
        self.assertEqual(versions, ['Front', 'Cropped', 'Back'])
        self.assertIn('<ol class="ws-film" aria-label="Versions of this photo">', html)
        self.assertIn('Front · 1 of 3', html)
        for name in ('family.jpg', 'family-crop.jpg', 'family-back.jpg'):
            self.assertIn(MF(f'photos/{name}'), html)

    def test_the_strip_shows_the_photo_once_and_links_to_its_page(self):
        strip = self.page(f'persons/{THOMAS}.html')
        strip = strip[strip.index('class="pcards pcards-strip"'):]
        strip = strip[:strip.index('</ul>')]
        # The pop-up's data carries every version; the tiles show the front once.
        strip = re.sub(r'data-popup="[^"]*"', '', strip)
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

    def test_a_face_that_names_nobody_reads_not_identified_and_asks_nothing(self):
        # A photo page presents the photo; asking a reader for help is the
        # Questions page's job, even with a contact address set. The box and
        # the list say it in the same words.
        html = self.photo_page('g-family')
        self.assertIn('face-box face-unknown', html)
        self.assertIn('<span class="face-name">Not identified</span>', html)
        self.assertNotIn('Unidentified', html)
        self.assertIn('<span class="prow-name">Not identified</span><small>On the front</small>', html)
        self.assertNotIn('I know who this is', html)
        self.assertNotIn('mailto:', html)
        self.assertNotIn('Mystery Guest', html)

    def test_a_region_that_is_not_a_face_is_not_boxed(self):
        html = self.photo_page('g-family')
        self.assertEqual(html.count('class="face-box'), 2)
        self.assertIn('People <span class="count">2</span>', html)

    def test_people_in_the_photo_are_listed_with_a_link(self):
        html = self.photo_page('g-family')
        people = html[html.index('photo-people"'):]
        self.assertIn(f'data-face="{THOMAS}"', people)
        self.assertIn(f'../persons/{THOMAS}.html', people)

    def test_the_back_inscription_shows_once_in_the_inspector_with_a_way_to_view_the_back(self):
        # One "Written on it", beside the picture whichever side is in view,
        # set as a quotation; its name shows the back in the picture.
        html = self.photo_page('g-family')
        self.assertNotIn('<h2>Written on it</h2>', html)
        self.assertEqual(html.count('<dt>Written on it</dt>'), 1)
        self.assertEqual(html.count('Grandpa and a friend, 1901'), 1)
        inspector = html[html.index('<aside class="insp"'):html.index('</aside>')]
        self.assertIn('<div class="insp-row insp-written">\n            <dt>Written on it</dt>', inspector)
        self.assertIn('<blockquote class="photo-inscription">Grandpa and a friend, 1901</blockquote>', inspector)
        self.assertIn('data-viewer-show="3" title="Show the back in the picture"', inspector)
        self.assertNotIn('<figcaption>', html)   # the front says nothing of its own

    def test_the_date_is_the_photos_own(self):
        html = self.photo_page('g-family')
        self.assertIn('<dt>Date taken</dt>\n  <dd><span class="date-words" title="1901~">about 1901</span>', html)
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
        self.assertIn('<h1>On the porch</h1>', html)   # its caption, before the record's title
        self.assertIn(f'<dt>Used as a record</dt>\n  <dd><a href="../sources/{PORCH}.html">Porch photo</a>', html)
        self.assertIn('What it shows as evidence', html)
        self.assertIn('residence', html)
        # A source's record page lists its files already.
        self.assertIn('porch.jpg', html)

    def test_a_held_back_sentence_shows_its_kind_not_a_blank_or_a_stray_comma(self):
        html = self.photo_page('g-porch')
        evidence = html[html.index('photo-claims'):]
        evidence = evidence[:evidence.index('</ul>')]
        self.assertIn('>Occupation</span>, 1902', evidence)
        self.assertNotIn('occupation</span>', evidence)
        self.assertNotIn('</span> ,', evidence)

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


@unittest.skipUnless(_PIL, 'Pillow not installed')
class SidewaysHugeScanTests(SidewaysPhotoTests):
    """The same, for a sideways scan over Pillow's pixel limit (a low limit
    stands in for a 300-megapixel scan): its web copy is made upright, so
    the face box must be turned with it, or a name sits on the wrong face
    (#746)."""

    @classmethod
    def setUpClass(cls) -> None:
        with unittest.mock.patch.object(Image, 'MAX_IMAGE_PIXELS', 20_000):
            super().setUpClass()


# One physical photo as photokin writes it: two prints of the same picture
# (copies a and b) and the back of the second, each file carrying the same
# labelled block; the AI's reading kept apart in the comment.
FARM_BLOCK = '[Photo A] Grandma at the farm\n[Photo B] Grandma at the farm, a reprint\n[Back B] Easter 1931'
FARM = {
    'farm-a.jpg': ('g-farm', 1, None, FARM_BLOCK, None, [MARK, 'Places|Old farm', THOMAS, 'Easter'],
                   [THOMAS], [], 'a',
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
        # Once, in the inspector's "Written on it".
        self.assertEqual(html.count('Easter 1931'), 1)
        self.assertEqual(html.count('<blockquote class="photo-inscription">Easter 1931</blockquote>'), 1)
        self.assertEqual(html.count('Grandma at the farm, a reprint'), 1)
        self.assertNotIn('[Photo A]', html)
        self.assertNotIn('[Back B]', html)

    def test_the_writing_on_the_back_names_the_back_it_was_read_from(self):
        html = self.photo_page('g-farm')
        block = html[html.index('<dt>Written on it</dt>'):]
        self.assertIn('data-written-for="3"', block)
        self.assertIn('Back (copy b)</a>', block)

    def test_each_print_has_its_own_caption_line_named(self):
        html = self.photo_page('g-farm')
        self.assertIn('<span class="insp-v" data-viewer-for="1"><span class="photo-caption">', html)
        # the back of b shows b's line
        self.assertIn('<span class="insp-v" data-viewer-for="2 3"><span class="photo-caption">', html)
        self.assertIn('<span class="caption-of">Front (copy a): </span>Grandma at the farm<', html)

    def test_the_family_notes_show_and_the_ai_reading_stays_off_the_shared_site(self):
        # The words a person wrote before the AI block are the family's own
        # notes and show as Notes. photokin's AI block runs to the end of the
        # comment, so a note the owner typed under it (a cousin's phone
        # number) cannot be told apart: the shared site shows none of it.
        html = self.photo_page('g-farm')
        self.assertIn('<dt>Notes</dt>', html)
        self.assertIn('<p class="insp-note">Kept by Aunt Rose.</p>', html)
        self.assertNotIn('Written by a person', html)
        self.assertNotIn('AI summary', html)
        self.assertNotIn('stands by a barn', html)
        self.assertNotIn('555-0100', html)

    def test_the_owners_preview_shows_the_ai_reading_apart_in_paragraphs(self):
        out = self.root / '.cache' / 'site-linked'
        _build(self.root, out, linked=True)
        html = (out / 'photos' / site_mod.photo_page_name('g-farm')).read_text(encoding='utf-8')
        # The owner's list (9 December 2026): the file's notes, the AI's
        # reading and a person's note each marked as what it is.
        self.assertIn('<p class="insp-mark">AI summary</p><p>A woman stands by a barn.</p>', html)
        self.assertIn('<p class="insp-mark">Written by a person</p><p class="insp-note">Kept by Aunt Rose.</p>',
                      html)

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


@unittest.skipUnless(_PIL, 'Pillow not installed')
class PhotoWorkshopTests(_PhotoPages):
    """The photo page as a workshop (the owner's list, 9 December 2026): the
    inspector beside the picture names the same fields in the same order on
    every photo, says "-" or "Unknown" where the file is blank, and leaves
    out what would only be empty."""

    setUpClass = classmethod(PhotoTextTests.setUpClass.__func__)

    def inspector(self, key: str) -> str:
        html = self.photo_page(key)
        return html[html.index('<aside class="insp"'):html.index('</aside>')]

    def labels(self, key: str) -> list[str]:
        return re.findall(r'<dt>([^<]+)</dt>', self.inspector(key))

    def test_the_fields_come_in_the_owners_order(self):
        self.assertEqual(self.labels('g-family'),
                         ['Title', 'Caption', 'Location', 'Date taken',
                          'Written on it', 'Date created', 'Source', 'Dimensions'])

    def test_a_blank_title_or_caption_is_a_dash_and_a_blank_place_or_source_unknown(self):
        insp = self.inspector('g-family')
        self.assertIn('<dt>Title</dt>\n  <dd><span class="insp-blank">-</span>', insp)
        self.assertIn('<dt>Caption</dt>\n  <dd><span class="insp-blank">-</span>', insp)
        self.assertIn('<dt>Location</dt>\n  <dd><span class="insp-blank">Unknown</span>', insp)
        self.assertIn('<dt>Source</dt>\n  <dd><span class="insp-blank">Unknown</span>', insp)

    def test_no_copyright_or_creator_row_when_the_file_names_none(self):
        self.assertNotIn('<dt>Copyright</dt>', self.inspector('g-family'))
        self.assertNotIn('<dt>Creator</dt>', self.inspector('g-family'))

    def test_the_size_shares_the_dimensions_line(self):
        self.assertRegex(self.inspector('g-family'),
                         r'<dt>Dimensions</dt>\n  <dd>400 by 300 pixels · \d+(\.\d)? (B|KB)</dd>')

    def test_the_shared_site_shows_keywords_without_the_tools_codes(self):
        insp = self.inspector('g-farm')
        chips = re.findall(r'<li>([^<]+)</li>', insp[insp.index('<dt>Keywords</dt>'):])
        self.assertEqual(chips, ['Old farm', 'Easter'])

    def test_a_photo_with_only_the_tools_keywords_has_no_keywords_row(self):
        self.assertNotIn('<dt>Keywords</dt>', self.inspector('g-family'))

    def test_the_owners_preview_shows_every_keyword_as_written(self):
        out = self.root / '.cache' / 'site-linked-kw'
        _build(self.root, out, linked=True)
        html = (out / 'photos' / site_mod.photo_page_name('g-farm')).read_text(encoding='utf-8')
        for kw in (MARK, 'Places|Old farm', THOMAS, 'Easter'):
            self.assertIn(f'<li>{kw}</li>', html)

    def test_a_value_shows_with_the_version_it_belongs_to(self):
        # Two prints with captions of their own: each caption is named for
        # its print, and the script shows the one of the print in view.
        insp = self.inspector('g-farm')
        self.assertIn('<span class="insp-v" data-viewer-for="1">', insp)
        self.assertIn('<span class="insp-v" data-viewer-for="2 3">', insp)

    def test_every_tool_is_an_icon_button_with_its_name(self):
        html = self.photo_page('g-family')
        tools = html[html.index('class="ws-tools"'):html.index('</div>', html.index('class="ws-tools"'))]
        for name in ('Face tags', 'Rotate a quarter turn (R)', 'Zoom out', 'Zoom in', 'Fit to the frame',
                     'Full width', 'Download this picture'):
            self.assertIn(f'aria-label="{name}"', tools)
        self.assertEqual(tools.count('<svg class="icon'), 7)
        self.assertIn('aria-label="Previous version"', html)
        self.assertIn('aria-label="Next version"', html)

    def test_a_photo_with_no_marked_face_has_no_face_tags_button(self):
        self.assertNotIn('aria-label="Face tags"', self.photo_page('g-farm'))

    def test_every_version_is_on_the_page_without_script(self):
        html = self.photo_page('g-family')
        for n in (1, 2, 3):
            self.assertIn(f'data-viewer-item="{n}"', html)
            self.assertIn(f'data-viewer-show="{n}"', html)

    def test_previous_and_next_step_through_the_persons_photos(self):
        html = self.photo_page('g-family')
        nav = html[html.index('data-photo-trail>'):html.index('</nav>', html.index('data-photo-trail>'))]
        self.assertIn(f'href="../galleries/{THOMAS}.html" data-trail-gallery>Thomas Hartley</a>', nav)
        self.assertRegex(nav, r'rel="next" href="photo-[0-9a-f]{16}\.html#in=' + THOMAS + '"')

    def test_where_it_appears_is_grouped(self):
        html = self.photo_page('g-family')
        appears = html[html.index('>Where this photo appears</h2>'):]
        self.assertIn('<h3 class="appears-h">People</h3>', appears)
        self.assertIn(f'<a href="../galleries/{THOMAS}.html">Thomas&#8217;s photos</a>', appears)

    def test_a_person_page_thumbnail_opens_the_popup_with_its_versions(self):
        page = self.page(f'persons/{THOMAS}.html')
        self.assertIn('data-popup-group', page)
        self.assertIn('/vendor/fha-popup.js', page)
        # The strip's cards write the attribute in double quotes, escaped.
        items = [json.loads(html_mod.unescape(a or b))
                 for a, b in re.findall(r"data-popup=(?:'([^']*)'|\"([^\"]*)\")", page)]
        family = next(i for i in items if site_mod.photo_page_name('g-family') in i['h'])
        self.assertEqual(family['h'], f"../photos/{site_mod.photo_page_name('g-family')}#in={THOMAS}")
        self.assertEqual([v[0] for v in family['v']], ['Front', 'Cropped', 'Back'])
        self.assertEqual(family['p'], [['Thomas Hartley', f'{THOMAS}.html']])


class PhotoInspectorHelperTests(unittest.TestCase):

    def test_a_private_persons_name_is_never_a_chip_on_the_shared_site(self):
        chips = site_mod._photo_keyword_chips(['Livia Hartley', 'People|Livia Hartley', 'Farm'],
                                              linked=False, private={'livia hartley'})
        self.assertEqual(chips, ['Farm'])

    def test_no_tool_code_or_record_code_is_a_chip_on_the_shared_site(self):
        # A tool's word before a colon can carry a name or a record's code
        # ("PERSON: p-...", "FACE: Bob"); none of them reaches a reader.
        chips = site_mod._photo_keyword_chips(
            ['PERSON: p-aaaaaaaaaa', 'EVENT: e-6666666666', 'FACE: Bob', 'ALBUM: Old farm',
             'Dinner at p-aaaaaaaaaa', 'People|see S-6666666666 too', 'Picnic', 'Re: picnic'],
            linked=False)
        self.assertEqual(chips, ['Picnic', 'Re: picnic'])

    def test_a_faces_unsettled_name_is_never_a_chip_on_the_shared_site(self):
        # The page calls the face "Not identified"; a keyword with its name,
        # or a Lightroom path ending in it, would say who it is.
        chips = site_mod._photo_keyword_chips(
            ['Mystery Guest', 'People|Bud', 'Thomas Hartley', 'Picnic'],
            linked=False, faces={'mystery guest', 'bud'})
        self.assertEqual(chips, ['Thomas Hartley', 'Picnic'])
        self.assertEqual(site_mod._photo_keyword_chips(['Bud'], linked=True, faces={'bud'}), ['Bud'])

    def test_a_folder_on_a_disk_is_told_from_words(self):
        path = site_mod._is_disk_path
        for text in ('C:\\Users\\ann\\Scans', 'D:/Family Photos/box 3', '/Users/ann/Pictures',
                     '~/Pictures/box 3', 'Scans\\box 3', '\\\\nas\\photos', '//nas/photos/box 3'):
            self.assertTrue(path(text), text)
        # A slash date, "and/or", a studio's name and a web address are words.
        for text in ('Ancestry.com', 'https://www.ancestry.com/a/b/c', 'Aunt Rose and/or Uncle Jo',
                     'From collection of Philippe Halot', '', 'Gift of Ann Cole, 12/03/1950', 'Scanned 3/4/2021',
                     'www.loc.gov/pictures/item/123', 'loc.gov/item/1', 'A/B/C Photo Co.',
                     'Hartley/Cole/Reed family papers', 'Smith/Jones Studio', 'c/o Mrs Hartley',
                     'Smith & Sons, 1/2 plate', '/Hartley', '~/Pictures'):
            self.assertFalse(path(text), text)

    def test_a_photo_with_only_a_place_is_called_a_photo_taken_there(self):
        title = site_mod._photo_title_from_place
        self.assertEqual(title('Fairview', '1925'), 'Photo taken in Fairview, 1925')
        self.assertEqual(title('Fairview', ''), 'Photo taken in Fairview')
        self.assertEqual(title('', '1925'), 'Photo taken in 1925')
        self.assertEqual(title('', ''), '')

    def test_a_keyword_shows_once(self):
        self.assertEqual(site_mod._photo_keyword_chips(['Farm', 'Places|Farm', 'farm'], linked=False),
                         ['Farm'])

    def test_the_notes_and_the_ai_reading_come_apart(self):
        own, ai = site_mod._photo_comment_parts(
            'Kept by Aunt Rose.\n\n[AI Analysis]: A woman stands by a barn.\n\nIts roof is new.')
        self.assertEqual(own, 'Kept by Aunt Rose.')
        self.assertEqual(ai, ['A woman stands by a barn.', 'Its roof is new.'])

    def test_a_tile_line_never_says_the_year_twice(self):
        self.assertEqual(site_mod._caption_with_year('Studio portrait, circa 1895', '1895'),
                         'Studio portrait, circa 1895')
        self.assertEqual(site_mod._caption_with_year('At the farm', '1931'), 'At the farm, 1931')
        self.assertEqual(site_mod._caption_with_year('', '1931'), '1931')

    @unittest.skipUnless(_PIL, 'Pillow not installed')
    def test_the_files_own_header_gives_its_date_creator_and_copyright(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'scan.jpg'
            exif = Image.Exif()
            exif[0x013B] = 'Ada Hartley'
            exif[0x8298] = 'Hartley family'
            exif.get_ifd(0x8769)[0x9004] = '2021:09:07 10:22:01'
            Image.new('RGB', (10, 10)).save(path, exif=exif)
            meta = site_mod._photo_file_meta(path)
        self.assertEqual(meta['creator'], 'Ada Hartley')
        self.assertEqual(meta['copyright'], 'Hartley family')
        self.assertEqual(site_mod._file_date_words(meta['created']), '7 September 2021')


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
                      '                  <p class="written-on">{{ w.label }} <span class="written-label">'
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
    """The viewer (vendor/fha-viewer.js) and the photo page's own script."""

    def node(self, path: Path, script: str):
        r = subprocess.run(['node', '-e', 'const p = require(process.argv[1]);' + script, str(path)],
                           capture_output=True, text=True, check=True)
        return json.loads(r.stdout)

    def test_zoom_steps_stay_between_the_smallest_and_largest(self):
        self.assertEqual(self.node(VIEWER_JS, 'console.log(JSON.stringify([p.nextZoom(1, -1), '
                                   'p.nextZoom(1, 1), p.nextZoom(6, 1), p.nextZoom(3, -1), '
                                   'p.clampZoom(9), p.clampZoom(0.5)]));'),
                         [1, 1.5, 6, 2, 6, 1])

    def test_the_arrow_keys_move_a_zoomed_picture_then_turn_the_page(self):
        # Zoomed, an arrow moves the picture by most of the window until its
        # edge, then turns to the next picture; unzoomed it turns at once.
        script = ('console.log(JSON.stringify([p.arrowMove(true, 0, 500, 200, 1), p.arrowMove(true, 450, 500, 200, 1),'
                  ' p.arrowMove(true, 500, 500, 200, 1), p.arrowMove(true, 0, 500, 200, -1),'
                  ' p.arrowMove(false, 100, 500, 200, 1)]));')
        self.assertEqual(self.node(VIEWER_JS, script),
                         [{'pan': 160}, {'pan': 500}, {'turn': 1}, {'turn': -1}, {'turn': 1}])

    def test_a_quarter_turn_swaps_the_room_the_picture_takes(self):
        script = ('console.log(JSON.stringify([p.turned(400, 300, 1), p.turned(400, 300, 2).w,'
                  ' p.turned(400, 300, 4).transform, p.turnedRatio("400 / 300", 1), p.turnedRatio("400 / 300", 2),'
                  ' p.turnedRatio("", 1)]));')
        self.assertEqual(self.node(VIEWER_JS, script),
                         [{'w': 300, 'h': 400, 'transform': 'translate(300px,0) rotate(90deg)'}, 400, '',
                          '300 / 400', '400 / 300', '4 / 3'])

    def test_a_turn_stays_with_its_picture_or_with_every_page(self):
        # With data-viewer-keep-turn a sideways ledger stays turned as the
        # pages turn, as on a record's page.
        script = ('console.log(JSON.stringify([p.turnAll([0, 0, 1], 1, false), p.turnAll([0, 0, 1], 3, false),'
                  ' p.turnAll([1, 1, 1], 2, true), p.turnAll([3, 3], 1, true)]));')
        self.assertEqual(self.node(VIEWER_JS, script), [[1, 0, 1], [0, 0, 2], [2, 2, 2], [0, 0]])

    def test_a_part_shows_with_the_versions_it_names(self):
        self.assertEqual(self.node(VIEWER_JS, 'console.log(JSON.stringify([p.owns("1 3", 3), '
                                   'p.owns("1 3", 1), p.owns("1 13", 3), p.owns("2", 2)]));'),
                         [True, True, False, True])

    def test_two_names_side_by_side_never_cover_each_other_or_a_face(self):
        # Two faces close together: the first name goes under its face, the
        # second, which would land on the first, goes over its own.
        script = ('const f = [{x: 100, y: 100, w: 40, h: 40, lw: 120, lh: 16},'
                  '           {x: 150, y: 100, w: 40, h: 40, lw: 120, lh: 16}];'
                  'const out = p.placeLabels(f, 400, 300);'
                  'const r = out.map((o, i) => ({x: o.x, y: o.y, w: f[i].lw, h: f[i].lh}));'
                  'const hit = (a, b) => Math.min(a.x + a.w, b.x + b.w) > Math.max(a.x, b.x) &&'
                  '                      Math.min(a.y + a.h, b.y + b.h) > Math.max(a.y, b.y);'
                  'const clash = hit(r[0], r[1]) || r.some(a => f.some(b => hit(a, b)));'
                  'console.log(JSON.stringify([out.map(o => o.side), clash]));')
        self.assertEqual(self.node(VIEWER_JS, script), [['below', 'above'], False])

    def test_a_name_under_a_face_at_the_bottom_goes_over_it(self):
        script = ('console.log(JSON.stringify(p.placeLabels('
                  '[{x: 100, y: 270, w: 30, h: 28, lw: 80, lh: 16}], 400, 300).map(o => o.side)));')
        self.assertEqual(self.node(VIEWER_JS, script), ['above'])

    def test_previous_and_next_follow_the_gallery_the_reader_came_from(self):
        script = ('const t = [{id: "p-aaaaaaaaaa"}, {id: "album-1"}];'
                  'console.log(JSON.stringify([p.pickTrail(t, "#in=album-1").id, p.pickTrail(t, "").id,'
                  ' p.pickTrail(t, "#in=elsewhere").id, p.pickTrail([], "#in=x")]));')
        self.assertEqual(self.node(PHOTO_JS, script), ['album-1', 'p-aaaaaaaaaa', 'p-aaaaaaaaaa', None])


# A photo with a named face and two faces the page cannot name, keywords
# that would name them or carry the tools' codes, notes before the AI block,
# and a header whose Creator is a folder on the owner's disk.
PICNIC = {
    'picnic.jpg': ('g-picnic', 1, None, 'At the picnic', None,
                   [MARK, 'Mystery Guest', 'People|Bud', 'Thomas Hartley', 'PERSON: p-kkkkkkkkkk',
                    'EVENT: e-6666666666', 'FACE: Bob', 'Dinner at p-kkkkkkkkkk', 'Picnic'],
                   [THOMAS],
                   [('Thomas Hartley', 'Face', {'X': 0.3, 'Y': 0.4, 'W': 0.2, 'H': 0.3}),
                    ('Mystery Guest', 'Face', {'X': 0.6, 'Y': 0.4, 'W': 0.2, 'H': 0.3}),
                    ('Bud', 'Face', {'X': 0.85, 'Y': 0.4, 'W': 0.1, 'H': 0.3})],
                   None, 'Kept by Aunt Rose.\n\nFrom the 1931 reunion.\n\n[AI Analysis]: A picnic.'),
}


def _picnic_meta(path):
    """The picnic scan's header as a scanner wrote it: its folder as the
    Creator, its box as the Source."""
    name = Path(str(path)).name
    if name == 'picnic.jpg':
        _picnic_meta.calls += 1
        return {'created': '2021:09:07 10:22:01', 'source': 'Box 3, Hartley albums',
                'copyright': '', 'creator': 'C:\\Users\\ann\\Scans\\box 3'}
    if name.startswith('family'):
        return {'created': '', 'source': '/Users/ann/Scans/family', 'copyright': '', 'creator': ''}
    return {'created': '', 'source': '', 'copyright': '', 'creator': ''}


_picnic_meta.calls = 0


@unittest.skipUnless(_PIL, 'Pillow not installed')
class PhotoPageAuditTests(_PhotoPages):
    """The independent audit of the photo page (9 December 2026)."""

    @classmethod
    def setUpClass(cls) -> None:
        from unittest import mock
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.root = Path(cls._tmp.name)
        _make_archive(cls.root, cls.site_yaml, {**FILES, **PICNIC})
        cls.out = cls.root / '.cache' / 'site'
        with mock.patch.object(site_mod, '_photo_file_meta', _picnic_meta):
            _picnic_meta.calls = 0
            cls.pages, builder = _build(cls.root, cls.out)
            cls.first_reads = _picnic_meta.calls
            _picnic_meta.calls = 0
            _build(cls.root, cls.root / '.cache' / 'site-again')
            cls.second_reads = _picnic_meta.calls
            cls.linked_out = cls.root / '.cache' / 'site-linked'
            _build(cls.root, cls.linked_out, linked=True)
        cls.messages = list(builder.messages)

    def inspector(self, key: str = 'g-picnic') -> str:
        html = self.photo_page(key)
        return html[html.index('<aside class="insp"'):html.index('</aside>')]

    def test_keywords_never_name_a_face_the_page_does_not_or_carry_a_code(self):
        insp = self.inspector()
        chips = re.findall(r'<li>([^<]+)</li>', insp[insp.index('<dt>Keywords</dt>'):])
        self.assertEqual(chips, ['Thomas Hartley', 'Picnic'])
        html = self.photo_page('g-picnic')
        for word in ('Mystery Guest', 'Bud', 'PERSON:', 'EVENT:', 'FACE:', 'Bob', 'p-kkkkkkkkkk'):
            self.assertNotIn(word, html)
        self.assertEqual(html.count('<span class="face-name">Not identified</span>'), 2)

    def test_the_owners_preview_keeps_every_keyword(self):
        html = (self.linked_out / 'photos' / site_mod.photo_page_name('g-picnic')).read_text(encoding='utf-8')
        for kw in ('Mystery Guest', 'People|Bud', 'PERSON: p-kkkkkkkkkk', 'FACE: Bob'):
            self.assertIn(f'<li>{kw}</li>', html)

    def test_the_family_notes_show_as_notes_in_paragraphs(self):
        insp = self.inspector()
        self.assertIn('<dt>Notes</dt>', insp)
        self.assertIn('<p class="insp-note">Kept by Aunt Rose.</p><p class="insp-note">From the 1931 reunion.</p>',
                      insp)
        self.assertNotIn('A picnic.', insp)

    def test_a_creator_that_is_a_folder_on_a_disk_is_left_off(self):
        insp = self.inspector()
        self.assertNotIn('Scans', insp)
        self.assertNotIn('<dt>Creator</dt>', insp)
        self.assertIn('Box 3, Hartley albums', insp)
        linked = (self.linked_out / 'photos' / site_mod.photo_page_name('g-picnic')).read_text(encoding='utf-8')
        self.assertIn('box 3', linked)

    def test_a_source_left_off_as_a_folder_is_not_called_unknown(self):
        # The file does say where it came from; the page leaves the row out
        # rather than say "Unknown".
        insp = self.inspector('g-family')
        self.assertNotIn('<dt>Source</dt>', insp)
        self.assertNotIn('Scans', insp)

    def rebuild_with_saved(self, files, version=None):
        from unittest import mock
        saved = self.root / '.cache' / 'site-file-meta.json'
        data = json.loads(saved.read_text(encoding='utf-8'))
        if version is not None:
            data['version'] = version
        data['files'].update(files)
        saved.write_text(json.dumps(data), encoding='utf-8')
        with mock.patch.object(site_mod, '_photo_file_meta', _picnic_meta):
            _picnic_meta.calls = 0
            _build(self.root, self.root / '.cache' / 'site-damaged')
            reads = _picnic_meta.calls
        html = (self.root / '.cache' / 'site-damaged' / 'photos'
                / site_mod.photo_page_name('g-picnic')).read_text(encoding='utf-8')
        self.assertIn('Box 3, Hartley albums', html)
        return reads, json.loads(saved.read_text(encoding='utf-8'))

    def test_a_damaged_saved_read_is_read_again_and_never_stops_the_build(self):
        # The file's own size and time, so only the entry's shape is wrong:
        # a field a later release adds is missing, the entry is not a dict.
        st = (self.root / 'photos' / 'picnic.jpg').stat()
        stamp = [st.st_size, st.st_mtime_ns]
        for bad in ({'stamp': stamp, 'meta': {}}, 'oops', {'stamp': stamp, 'meta': None},
                    {'stamp': stamp, 'meta': {'created': '', 'source': '', 'copyright': '', 'creator': 3}},
                    {'stamp': stamp[:1], 'meta': {'created': '', 'source': '', 'copyright': '', 'creator': ''}}):
            with self.subTest(bad=bad):
                reads, data = self.rebuild_with_saved({'photos/picnic.jpg': bad})
                self.assertEqual(reads, 1)
                self.assertTrue(site_mod._file_meta_entry_ok(data['files']['photos/picnic.jpg']))

    def test_saved_reads_of_another_format_are_read_again(self):
        reads, data = self.rebuild_with_saved({}, version=0)
        self.assertEqual(reads, 1)
        self.assertEqual(data['version'], site_mod._FILE_META_VERSION)

    def test_the_reads_of_a_file_no_longer_on_disk_are_forgotten(self):
        good = {'stamp': [1, 2], 'meta': {'created': '', 'source': '', 'copyright': '', 'creator': ''}}
        _, data = self.rebuild_with_saved({'photos/gone.jpg': good})
        self.assertNotIn('photos/gone.jpg', data['files'])
        self.assertIn('photos/picnic.jpg', data['files'])

    def test_a_second_build_reads_no_header_again(self):
        # Thousands of scans: the second build takes what the first read.
        self.assertGreaterEqual(self.first_reads, 1)
        self.assertEqual(self.second_reads, 0)
        saved = json.loads((self.root / '.cache' / 'site-file-meta.json').read_text(encoding='utf-8'))
        self.assertIn('photos/picnic.jpg', saved['files'])

    def test_the_heading_is_said_once_and_no_kind_line_repeats_the_trail(self):
        html = self.photo_page('g-picnic')
        self.assertNotIn('class="photo-kind"', html)
        self.assertIn('<h1>At the picnic</h1>', html)

    def test_the_table_takes_the_pictures_shape_before_it_loads(self):
        html = self.photo_page('g-picnic')
        self.assertIn('<div class="ws-stage" data-viewer-stage style="--ar: 400 / 300">', html)
        self.assertIn('data-ar="400 / 300"', html)

    def test_the_people_line_names_the_persons_page_and_photos(self):
        appears = self.photo_page('g-family')
        appears = appears[appears.index('>Where this photo appears</h2>'):]
        self.assertIn(f'<a href="../persons/{THOMAS}.html">Thomas&#8217;s page</a>', appears)
        self.assertIn(f'<a href="../galleries/{THOMAS}.html">Thomas&#8217;s photos</a>', appears)


class ViewerPartTests(unittest.TestCase):
    """The viewer as a part other pages build on (docs/DESIGN.md, "Viewer")."""

    def render(self, source: str, **ctx) -> str:
        import jinja2
        env = jinja2.Environment(loader=jinja2.FileSystemLoader(str(ROOT / 'tools' / 'templates')))
        return env.from_string('{% import "_viewer.html" as viewer %}' + source).render(**ctx)

    def test_the_strip_never_loads_the_full_picture_for_a_missing_thumbnail(self):
        items = [{'index': 1, 'src': 'big-scan.jpg', 'label': 'Page 1', 'thumb': None},
                 {'index': 2, 'src': 'big-2.jpg', 'label': 'Page 2', 'thumb': 'small-2.jpg'}]
        html = self.render('{{ viewer.film(items) }}', items=items)
        self.assertNotIn('<img src="big-scan.jpg"', html)
        self.assertIn('<span class="ws-film-blank" aria-hidden="true"></span><span class="ws-film-label">Page 1',
                      html)
        self.assertIn('<img src="small-2.jpg"', html)

    def test_a_caption_shows_under_the_table_with_its_item(self):
        items = [{'index': 1, 'src': 'a.jpg', 'label': 'Page 1', 'caption': 'The first sheet'},
                 {'index': 2, 'src': 'b.jpg', 'label': 'Page 2'}]
        html = self.render('{{ viewer.stage(items, noun="page") }}', items=items)
        cap = html[html.index('class="ws-caption"'):]
        self.assertIn('<p data-viewer-for="1">The first sheet</p>', cap)

    def test_rotate_is_drawn_only_when_asked(self):
        items = [{'index': 1, 'src': 'a.jpg', 'label': 'Front'}]
        self.assertNotIn('data-viewer-rotate', self.render('{{ viewer.stage(items) }}', items=items))
        self.assertIn('data-viewer-rotate', self.render('{{ viewer.stage(items, rotate=true) }}', items=items))

    def test_the_viewer_doc_names_each_option(self):
        doc = (ROOT / 'docs' / 'DESIGN.md').read_text(encoding='utf-8')
        viewer = doc[doc.index('**Viewer**'):doc.index('**Photo pop-up**')]
        for word in ('data-viewer-keep-zoom', 'data-viewer-keep-turn', 'Rotate', '`R`', 'thumb', 'caption',
                     'scrolls the page'):
            self.assertIn(word, viewer)


class PhotoStyleTests(unittest.TestCase):
    """What the stylesheet promises the photo page and the pop-up."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.css = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')

    def rule(self, selector: str) -> str:
        m = re.search(r'(?m)^\s*' + re.escape(selector) + r' \{([^}]*)\}', self.css)
        self.assertIsNotNone(m, selector)
        return m.group(1)

    def test_a_face_name_without_script_sits_under_its_own_box(self):
        # Before the script places it, a name is centred under its own box,
        # wraps only between words and may be wider than a narrow box, so
        # "Chastina Augusta Reed" never breaks inside a word.
        body = self.rule('.face-box .face-name')
        self.assertIn('left: 50%', body)
        self.assertIn('transform: translateX(-50%)', body)
        self.assertIn('max-width: max(200%, 7rem)', body)
        self.assertIn('word-break: normal', body)
        self.assertNotIn('anywhere', body)
        self.assertNotIn('nowrap', body)
        self.assertIn('transform: none', self.rule('[data-viewer-on] .face-box .face-name'))

    def test_the_inspector_shows_its_fields_and_says_when_it_scrolls(self):
        # Beside a wide photo the row grows to the inspector's height (up to
        # a cap); past it the inspector scrolls, takes focus, and a shadow
        # shows at the edge that has more.
        body = self.rule('.insp')
        self.assertNotIn('contain: size', body)
        self.assertIn('max-height: min(70vh, 40rem)', body)
        self.assertIn('overflow-y: auto', body)
        self.assertIn('no-repeat local', body)
        self.assertIn('no-repeat scroll', body)
        self.assertIn('flex: 1 0 auto', self.rule('.ws-table .ws-stage'))
        self.assertIn('flex-direction: column', self.rule('.ws-table'))
        template = (ROOT / 'tools' / 'templates' / 'photo.html').read_text(encoding='utf-8')
        self.assertIn('<aside class="insp" aria-label="About this photo" tabindex="0">', template)

    def test_the_picture_never_swallows_the_page_scroll(self):
        # A plain wheel or swipe over the picture scrolls the page: the table
        # never scrolls by itself, a finger pans the page until the picture is
        # zoomed, and the wheel zooms only with Ctrl or Cmd held.
        body = self.rule('.ws-viewport')
        self.assertIn('overflow: hidden', body)
        self.assertIn('touch-action: pan-x pan-y', body)
        self.assertIn('touch-action: none', self.rule('.ws-viewport.is-zoomed'))
        js = VIEWER_JS.read_text(encoding='utf-8')
        wheel = js[js.index("addEventListener('wheel'"):]
        wheel = wheel[:wheel.index('});')]
        self.assertLess(wheel.index('ctrlKey'), wheel.index('preventDefault'))

    def test_the_table_follows_the_pictures_shape(self):
        body = self.rule('.ws-table .ws-stage')
        self.assertIn('aspect-ratio: var(--ar', body)
        self.assertIn('max-height: 70vh', body)

    def test_the_popup_is_dark_in_both_themes(self):
        body = self.rule('.popup-sheet')
        self.assertIn('background: var(--table)', body)
        self.assertIn('color: var(--table-ink)', body)
        self.assertIn('.popup .ib {', self.css)

    def test_the_popup_bar_stays_put_on_a_phone(self):
        self.assertRegex(self.css, r'@media \(max-width: [0-9.]+(px|rem|em)\) \{[^@]*?\.popup-bar \{[^}]*'
                                   r'position: sticky')

    def test_the_album_charm_shows_in_the_dark(self):
        # The charm's dark lines get a light outline on the dark page, in a
        # person row as in the page's own charm.
        self.assertRegex(self.css, r':root:not\(\[data-fha-light\]\) \.prow-face\.is-charm img \{\s*filter: drop-shadow')


if __name__ == '__main__':
    unittest.main()
