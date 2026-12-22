"""The owner's preview draws a TIFF, or any picture a browser cannot draw,
in every big view, not only in the small ones.

`fha site --linked` points its pages at the original picture files. A browser
cannot draw a TIFF, a HEIC or a camera raw file, so a scan that way showed as
a blank box on the photo page, in the pop-up, in the scan viewer, as a
portrait and on the home page's family lines. Now the preview draws the saved
large copy from `.cache/site-derivatives/` (`fha site pictures` saves it) and
keeps a plain link to the original. A picture a browser draws (JPEG, PNG, GIF,
WebP, BMP) is linked as it always was. With no saved copy the page shows a
drawn stand-in and the build says once, with a count, how many pictures need
`fha site pictures`.
"""
from __future__ import annotations

import contextlib
import io
import json
import re
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import test_site_galleries as tg  # noqa: E402
from site_equivalence import assert_site_matches_full_build  # noqa: E402

site_mod = tg.site_mod
Image = tg.Image if tg._PIL else None
SAVED = 'site-derivatives/'
WAITING = 'symbols/page-photo.svg'   # the photograph charm a photo strip draws for a photo it cannot read
WEDDING = 'g-wedding'
BARN = 'g-barn'
TRIP = 'g-trip'


def _settled():
    return mock.patch.object(site_mod, '_DERIVATIVE_SETTLE_SECONDS', -100)


def _quiet(fn, *args, **kwargs):
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        result = fn(*args, **kwargs)
    assert result['status'] == 'ok', result
    return result


def _archive(root: Path) -> None:
    """The gallery fixture with its wedding photo a real TIFF, its barn
    photo a camera raw file Pillow cannot read, and its trip photo a JPEG."""
    rows = [(p.replace('wedding.jpg', 'wedding.tif').replace('barn.jpg', 'barn.dng'), *rest)
            for p, *rest in tg._photos(0)]
    with mock.patch.object(tg, '_photos', lambda big: rows):
        tg._make_archive(root, big=0)
    Image.new('RGB', (60, 40), (120, 90, 60)).save(root / 'photos' / 'wedding.tif', format='TIFF')
    (root / 'photos' / 'barn.dng').write_bytes(b'II*\x00 a raw file no reader here can open')
    manifest = {tg.path_to_alias(p, 'photos', {}, root): p.stat().st_mtime
                for p in (root / 'photos').rglob('*') if p.is_file()}
    manifest.update(tg.photoindex_record_manifest(root))
    tg.write_path_manifest(tg.photoindex_manifest_path(root), manifest)
    future = time.time() + 10_000
    import os
    os.utime(root / '.cache' / 'photos.sqlite', (future, future))


def _frames(out: Path, group: str) -> tuple[list[str], str]:
    """The pictures the photo page of `group` draws, and its text."""
    page = out / 'photos' / site_mod.photo_page_name(group)
    text = page.read_text(encoding='utf-8')
    return re.findall(r'<div class="ws-frame"><img src="([^"]*)"', text), text


def _img_tags(text: str) -> list[str]:
    return re.findall(r'<div class="ws-frame">(<img [^>]*>)', text)


def _data(text: str, name: str) -> str | None:
    m = re.search(rf'\b{name}="([^"]*)"', text)
    return m.group(1) if m else None


_FIX: dict = {}


def setUpModule() -> None:
    if not tg._PIL:
        return
    tmp = tempfile.TemporaryDirectory()
    _FIX['tmp'] = tmp
    root = Path(tmp.name)
    _archive(root)
    _FIX['root'] = root
    _FIX['bare'] = root / '.cache' / 'bare-out'
    _FIX['shared'] = root / '.cache' / 'shared-out'
    _FIX['linked'] = root / '.cache' / 'linked-out'
    _p, _FIX['bare_builder'] = tg._build(root, _FIX['bare'], linked=True)
    with _settled():
        _p, _FIX['shared_builder'] = tg._build(root, _FIX['shared'], linked=False)
    _p, _FIX['linked_builder'] = tg._build(root, _FIX['linked'], linked=True)


def tearDownModule() -> None:
    if 'tmp' in _FIX:
        _FIX.pop('tmp').cleanup()


@unittest.skipUnless(tg._PIL, 'Pillow not installed')
class _Previews(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        for name, value in _FIX.items():
            setattr(cls, name, value)

    def _builder(self, out: Path):
        cfg = tg.load_fha_yaml(self.root)
        conn = tg.sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        conn.row_factory = tg.sqlite3.Row
        self.addCleanup(conn.close)
        builder = site_mod._SiteBuilder(conn, self.root, cfg, out, linked=True)
        self.addCleanup(builder.close)
        builder.prepare()
        return builder

    def _page_of(self, out: Path, group: str) -> str:
        return _frames(out, group)[1]


@unittest.skipUnless(tg._PIL, 'Pillow not installed')
class PhotoPageTests(_Previews):
    def test_a_tiff_with_a_saved_copy_is_drawn_from_the_copy_and_links_the_original(self):
        text = self._page_of(self.linked, WEDDING)
        tag = _img_tags(text)[0]
        src = _data(tag, 'src')
        self.assertIn(SAVED, src)
        self.assertTrue((self.linked / 'photos' / src).resolve().is_file())
        full = _data(tag, 'data-full')
        self.assertEqual((self.linked / 'photos' / full).resolve(),
                         (self.root / 'photos' / 'wedding.tif').resolve())
        # The download button before any script runs saves the original.
        self.assertRegex(text, r'data-viewer-download[^>]*href="[^"]*wedding\.tif"|'
                               r'href="[^"]*wedding\.tif"[^>]*data-viewer-download')

    def test_a_tiff_without_a_saved_copy_shows_the_stand_in_and_links_the_original(self):
        tag = _img_tags(self._page_of(self.bare, WEDDING))[0]
        self.assertTrue(_data(tag, 'src').endswith(WAITING), tag)
        self.assertTrue((self.bare / 'photos' / _data(tag, 'src')).resolve().is_file())
        self.assertTrue(_data(tag, 'data-full').endswith('wedding.tif'), tag)

    def test_a_jpeg_is_linked_as_it_always_was(self):
        for out in (self.bare, self.linked):
            tag = _img_tags(self._page_of(out, TRIP))[0]
            self.assertTrue(_data(tag, 'src').endswith('photos/trip.jpg'), tag)
            self.assertIsNone(_data(tag, 'data-full'), tag)

    def test_a_raw_file_nothing_can_open_shows_the_stand_in_in_both_previews(self):
        for out in (self.bare, self.linked):
            tag = _img_tags(self._page_of(out, BARN))[0]
            self.assertTrue(_data(tag, 'src').endswith(WAITING), tag)
            self.assertTrue(_data(tag, 'data-full').endswith('barn.dng'), tag)


@unittest.skipUnless(tg._PIL, 'Pillow not installed')
class OverlayTests(_Previews):
    def _item(self, out: Path, gid: str, group: str) -> dict:
        items = tg._data(out, gid)
        return next(i for i in items if group in i['h'] or group in str(i))

    def test_the_overlays_large_view_is_the_saved_copy_for_a_tiff(self):
        for item in tg._data(self.linked, tg.THOMAS):
            if 'wedding' in item['c'].lower() or item['w'].endswith('.tif') or SAVED in item['w']:
                self.assertIn(SAVED, item['w'])
                return
        self.fail('the TIFF photo is in no gallery item')

    def test_the_overlays_large_view_is_the_stand_in_without_a_copy(self):
        items = tg._data(self.bare, tg.THOMAS)
        self.assertFalse([i for i in items if i['w'].endswith('.tif')])
        self.assertTrue([i for i in items if i['w'].endswith(WAITING)])

    def test_a_jpeg_in_the_overlay_stays_the_original(self):
        items = tg._data(self.linked, tg.THOMAS)
        self.assertTrue([i for i in items if i['w'].endswith('photos/trip.jpg')])


@unittest.skipUnless(tg._PIL, 'Pillow not installed')
class ScanViewerTests(_Previews):
    def _entry(self, builder, name):
        return builder._file_entry(f'photos/{name}', 'main', None, None, builder.out_dir / 'sources')

    def test_a_tiff_scan_is_drawn_from_the_copy_and_links_the_original(self):
        builder = self._builder(self.root / '.cache' / 'v-out')
        entry = self._entry(builder, 'wedding.tif')
        self.assertIn(SAVED, entry['thumb_href'])
        self.assertTrue(entry['link_href'].endswith('wedding.tif'))
        item = builder._source_pictures('A record', [{**entry, 'path': 'photos/wedding.tif', 'kind': ''}],
                                        builder.out_dir / 'sources')[0]
        self.assertIn(SAVED, item['src'])
        self.assertTrue(item['full'].endswith('wedding.tif'))

    def test_a_raw_file_in_a_records_list_stays_a_plain_link_to_the_file(self):
        """A source's file list has never counted camera raw as a picture."""
        builder = self._builder(self.root / '.cache' / 'v-out')
        entry = self._entry(builder, 'barn.dng')
        self.assertIsNone(entry['thumb_href'])
        self.assertTrue(entry['link_href'].endswith('barn.dng'))

    def test_a_jpeg_scan_is_unchanged(self):
        builder = self._builder(self.root / '.cache' / 'v-out')
        entry = self._entry(builder, 'trip.jpg')
        self.assertEqual(entry['thumb_href'], entry['link_href'])
        item = builder._source_pictures('A record', [{**entry, 'path': 'photos/trip.jpg', 'kind': ''}],
                                        builder.out_dir / 'sources')[0]
        self.assertIsNone(item.get('full'))


@unittest.skipUnless(tg._PIL, 'Pillow not installed')
class PortraitTests(_Previews):
    def _chosen(self, builder, name):
        return mock.patch.object(builder, '_resolve_profile_photo',
                                 return_value=self.root / 'photos' / name)

    def test_a_tiff_portrait_is_drawn_from_the_copy(self):
        builder = self._builder(self.root / '.cache' / 'p-out')
        with self._chosen(builder, 'wedding.tif'):
            href = builder._profile_photo_href(tg.THOMAS, builder.out_dir / 'persons')
        self.assertIn(SAVED, href)

    def test_a_portrait_with_no_copy_gives_way_to_the_persons_own_drawn_picture(self):
        builder = self._builder(self.root / '.cache' / 'p-out')
        with self._chosen(builder, 'barn.dng'):
            self.assertIsNone(builder._profile_photo_href(tg.THOMAS, builder.out_dir / 'persons'))
            face, drawn = builder._row_face(tg.THOMAS, builder.out_dir / 'persons')
        self.assertTrue(drawn)
        self.assertIn('placeholders/', face)

    def test_a_jpeg_portrait_is_unchanged(self):
        builder = self._builder(self.root / '.cache' / 'p-out')
        with self._chosen(builder, 'trip.jpg'):
            href = builder._profile_photo_href(tg.THOMAS, builder.out_dir / 'persons')
        self.assertTrue(href.endswith('photos/trip.jpg'), href)

    def test_the_home_page_family_line_draws_the_copy(self):
        builder = self._builder(self.root / '.cache' / 'p-out')
        with self._chosen(builder, 'wedding.tif'):
            card = builder._family_line_picture({'pids': [tg.THOMAS], 'display': 'Hartley'},
                                                builder.out_dir, set())
        self.assertIn(SAVED, card['picture'])
        self.assertFalse(card['drawn'])

    def test_a_small_face_in_a_list_draws_a_copy_too(self):
        builder = self._builder(self.root / '.cache' / 'p-out')
        with self._chosen(builder, 'wedding.tif'):
            face, drawn = builder._row_face(tg.THOMAS, builder.out_dir / 'persons')
        self.assertIn(SAVED, face)
        self.assertFalse(drawn)


@unittest.skipUnless(tg._PIL, 'Pillow not installed')
class BannerTests(_Previews):
    def test_the_banner_and_a_story_picture_draw_the_copy(self):
        builder = self._builder(self.root / '.cache' / 'b-out')
        with mock.patch.object(builder, '_resolve_image_source',
                               return_value=self.root / 'photos' / 'wedding.tif'):
            picture = builder._web_picture('wedding.tif', builder.out_dir, 'embeds')
        self.assertIn(SAVED, picture['src'])

    def test_without_a_copy_a_banner_shows_the_stand_in(self):
        builder = self._builder(self.root / '.cache' / 'b-out')
        with mock.patch.object(builder, '_resolve_image_source',
                               return_value=self.root / 'photos' / 'barn.dng'):
            picture = builder._web_picture('barn.dng', builder.out_dir, 'embeds')
        self.assertTrue(picture['src'].endswith(WAITING), picture)


@unittest.skipUnless(tg._PIL, 'Pillow not installed')
class WarningTests(_Previews):
    def _say(self, builder):
        return [m for m in builder.messages if 'fha site pictures' in m]

    def _unreadable(self, builder):
        return [m for m in builder.messages if 'cannot be read by this tool' in m]

    def test_the_build_says_once_with_a_count_what_needs_fha_site_pictures(self):
        said = self._say(self.bare_builder)
        self.assertEqual(len(said), 1, said)
        self.assertRegex(said[0], r'2 pictures')
        self.assertIn('The first is photos/barn.dng', said[0])
        self.assertNotIn(str(self.root), said[0])

    def test_once_the_copy_is_saved_a_file_the_tool_cannot_read_is_said_on_its_own_line(self):
        """`fha site pictures` could not make the raw file's copy (its failed
        note): asking the owner to run it again would never end."""
        self.assertEqual(self._say(self.linked_builder), [])
        said = self._unreadable(self.linked_builder)
        self.assertEqual(len(said), 1, self.linked_builder.messages)
        self.assertTrue(said[0].startswith('NOTE:'), said[0])
        self.assertRegex(said[0], r'1 picture cannot be read')
        self.assertIn('The first is photos/barn.dng', said[0])

    def test_a_jpeg_only_archive_says_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tg._make_archive(root, big=0)
            _p, builder = tg._build(root, root / '.cache' / 'out', linked=True)
            self.assertEqual([m for m in builder.messages if 'fha site pictures' in m], [])


@unittest.skipUnless(tg._PIL, 'Pillow not installed')
class SharedSiteTests(_Previews):
    def test_the_shared_site_shows_the_tiff_as_a_jpeg_copy(self):
        tag = _img_tags(self._page_of(self.shared, WEDDING))[0]
        src = _data(tag, 'src')
        self.assertTrue(src.endswith('.jpg'), tag)
        self.assertTrue((self.shared / 'photos' / src).resolve().is_file())
        self.assertIsNone(_data(tag, 'data-full'))
        self.assertNotIn('wedding.tif', self._page_of(self.shared, WEDDING))

    def test_the_shared_site_never_links_the_cache_or_the_stand_in(self):
        for page in self.shared.rglob('*'):
            if page.suffix in {'.html', '.js', '.json'}:
                text = page.read_text(encoding='utf-8')
                self.assertNotIn('site-derivatives', text, page)
                self.assertNotIn('picture-waiting', text, page)

    def test_a_raw_file_that_cannot_be_read_is_named_and_left_off(self):
        named = [m for m in self.shared_builder.messages if 'barn.dng' in m]
        self.assertTrue(named, self.shared_builder.messages)
        self.assertFalse((self.shared / 'media').exists() and
                         any('barn' in p.name for p in (self.shared / 'media').rglob('*')))


@unittest.skipUnless(tg._PIL, 'Pillow not installed')
class CachePrefersNothingNewTests(_Previews):
    def test_the_preview_still_writes_nothing_into_the_cache_and_makes_no_media(self):
        cache = self.root / '.cache' / 'site-derivatives'
        before = {p.name: p.read_bytes() for p in cache.iterdir()}
        tg._build(self.root, self.root / '.cache' / 'again-out', linked=True)
        self.assertEqual({p.name: p.read_bytes() for p in cache.iterdir()}, before)
        self.assertFalse((self.linked / 'media').exists())


@unittest.skipUnless(tg._PIL, 'Pillow not installed')
class CopiesFromBeforeAnUpdateTests(unittest.TestCase):
    """A copy the tools saved before they left out comments still draws in
    the owner's preview, until a build or `fha site pictures` replaces it."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / 'archive'
        shutil.copytree(_FIX['root'], self.root)
        self.cache = self.root / site_mod._DERIVATIVE_CACHE_DIR
        self.old = set()
        for note in list(self.cache.glob('*.json')):
            meta = json.loads(note.read_text(encoding='utf-8'))
            meta['fields']['recipe'] = 2
            old = note.with_name(site_mod._DerivativeCache.entry_key(meta['fields']) + '.json')
            old.write_text(json.dumps(meta), encoding='utf-8')
            note.with_suffix('.jpg').replace(old.with_suffix('.jpg'))
            note.unlink()
            self.old.add(old.with_suffix('.jpg').name)
        self.assertTrue(self.old)

    def _site(self, name: str, linked: bool) -> Path:
        out = self.root / '.cache' / name
        with _settled():
            tg._build(self.root, out, linked=linked)
        return out

    def test_the_preview_draws_a_tiff_from_the_older_copy(self):
        frames, _text = _frames(self._site('after', True), WEDDING)
        self.assertEqual(len(frames), 1)
        self.assertIn(SAVED, frames[0])
        self.assertIn(frames[0].rsplit('/', 1)[1], self.old)

    def test_the_preview_draws_the_new_copy_once_there_is_one(self):
        self._site('shared-after', False)
        frames, _text = _frames(self._site('after', True), WEDDING)
        self.assertIn(SAVED, frames[0])
        self.assertNotIn(frames[0].rsplit('/', 1)[1], self.old)


@unittest.skipUnless(tg._PIL, 'Pillow not installed')
class SmallViewTests(_Previews):
    """A record's pages, tiles and strips: a small copy missing is no reason
    to link a TIFF a browser cannot draw."""

    def _lacking_small(self, builder):
        real = builder._preview_copy
        return mock.patch.object(builder, '_preview_copy', lambda src, px: (
            None if px == site_mod._THUMB_MAX_PX else real(src, px)))

    def test_a_page_of_a_record_with_only_the_large_copy_saved_draws_that(self):
        """`fha site pictures` saves a small copy for a record's lead scan
        only; the viewer's strip asks for every page's."""
        builder = self._builder(self.root / '.cache' / 's-out')
        with self._lacking_small(builder):
            href = builder._photo_thumb('photos/wedding.tif', builder.out_dir / 'persons')
            self.assertIn(SAVED, href)
            self.assertFalse(any('fha site pictures' in m for m in builder.messages), builder.messages)

    def test_with_no_copy_at_all_a_tile_draws_the_stand_in(self):
        builder = self._builder(self.root / '.cache' / 's-out')
        href = builder._photo_thumb('photos/barn.dng', builder.out_dir / 'persons')
        self.assertTrue(href.endswith(WAITING), href)

    def test_a_jpeg_tile_still_links_the_original_without_a_copy(self):
        builder = self._builder(self.root / '.cache' / 's-out')
        with mock.patch.object(builder, '_preview_copy', return_value=None):
            href = builder._photo_thumb('photos/trip.jpg', builder.out_dir / 'persons')
        self.assertTrue(href.endswith('photos/trip.jpg'), href)

    def test_a_panoramas_strip_tile_draws_the_large_copy_not_the_tiff(self):
        builder = self._builder(self.root / '.cache' / 's-out')
        entry = builder._photo_entry({'path': 'photos/wedding.tif', 'caption': None, 'group_id': None},
                                     builder.out_dir / 'persons')
        self.assertIn(SAVED, entry['large_href'])
        self.assertTrue(entry['full_href'].endswith('wedding.tif'))
        with mock.patch.object(site_mod, '_small_copy_too_short', return_value=True):
            tile = builder._strip_tile_shape(entry)
        self.assertIn(SAVED, tile['href'])

    def test_the_stand_in_is_nobodys_photograph_on_a_family_line(self):
        builder = self._builder(self.root / '.cache' / 's-out')
        stand = builder._stand_in_href(builder.out_dir)
        with mock.patch.object(builder, '_photo_thumb', return_value=stand):
            card = builder._family_line_picture({'pids': [tg.THOMAS], 'display': 'Hartley'},
                                                builder.out_dir, set())
        self.assertTrue(card['drawn'])


@unittest.skipUnless(tg._PIL, 'Pillow not installed')
class SeveralStandInsTests(_Previews):
    """Two different photographs that both show the stand-in are still two
    photographs: each keeps its tile, its link and its caption."""

    def _entries(self, builder):
        page_dir = builder.out_dir / 'persons'
        rows = [{'path': 'photos/wedding.tif', 'caption': 'The wedding', 'group_id': WEDDING},
                {'path': 'photos/barn.dng', 'caption': 'The barn', 'group_id': BARN}]
        # No saved copy of either: both draw the stand-in.
        with mock.patch.object(builder, '_preview_copy', return_value=None):
            entries = [builder._photo_entry(r, page_dir) for r in rows]
        self.assertEqual([e['href'] for e in entries][0], entries[1]['href'])
        self.assertTrue(entries[0]['href'].endswith(WAITING), entries[0])
        return entries, page_dir

    def test_a_strip_keeps_every_photo_that_shows_the_stand_in(self):
        builder = self._builder(self.root / '.cache' / 'd-out')
        entries, page_dir = self._entries(builder)
        strip = builder._strip_from([dict(e, label=e['caption']) for e in entries],
                                    'p-nogallery', page_dir)
        self.assertEqual([t['caption'] for t in strip['tiles']], ['The wedding', 'The barn'])
        self.assertEqual([t['full_href'].rsplit('/', 1)[-1] for t in strip['tiles']],
                         ['wedding.tif', 'barn.dng'])

    def test_the_same_photo_twice_is_still_shown_once(self):
        builder = self._builder(self.root / '.cache' / 'd-out')
        entries, page_dir = self._entries(builder)
        strip = builder._strip_from([dict(e, label='x') for e in entries + entries[:1]],
                                    'p-nogallery', page_dir)
        self.assertEqual(len(strip['tiles']), 2)

    def test_connected_photos_are_not_taken_for_the_ones_already_shown(self):
        builder = self._builder(self.root / '.cache' / 'd-out')
        entries, page_dir = self._entries(builder)
        with mock.patch.object(builder, '_related_photo_rows', return_value=['a row']), \
                mock.patch.object(builder, '_photo_strip', return_value=[entries[1]]):
            related = builder._person_related_photos(tg.THOMAS, page_dir, [entries[0]])
        self.assertEqual([p['caption'] for p in related], ['The barn'])


@unittest.skipUnless(tg._PIL, 'Pillow not installed')
class ChosenPictureTests(unittest.TestCase):
    """A picture the owner chose by its file, not through the photo
    catalog or a source: `fha site pictures` saves its copy too, so the
    preview draws it once the command has run."""

    def _build(self, tmp: Path, add) -> Path:
        root = tmp / 'archive'
        root.mkdir()
        real = tg.tep.build_fixture_archive

        def with_choice(r: Path) -> None:
            real(r)
            (r / 'portraits').mkdir()
            Image.new('RGB', (60, 40), (90, 60, 30)).save(r / 'portraits' / 'chosen.tif', format='TIFF')
            add(r)
        with mock.patch.object(tg.tep, 'build_fixture_archive', with_choice):
            _archive(root)
        with _settled():
            _quiet(site_mod.run_pictures, root)
        out = tmp / 'linked'
        _quiet(site_mod.run_site, root, out, linked=True)
        return out

    def test_a_tiff_portrait_chosen_by_its_path_shows_after_fha_site_pictures(self):
        def portrait(r: Path) -> None:
            person = r / 'people' / f'hartley__thomas_{tg.THOMAS}.md'
            text = person.read_text(encoding='utf-8')
            person.write_text(text.replace('tier: curated\n',
                                           'tier: curated\nprofile_photo: portraits/chosen.tif\n', 1),
                              encoding='utf-8')
        with tempfile.TemporaryDirectory() as tmp:
            out = self._build(Path(tmp), portrait)
            page = (out / 'persons' / site_mod._page_filename(tg.THOMAS)).read_text(encoding='utf-8')
            src = re.search(r'<img class="person-portrait" src="([^"]*)"', page)
            self.assertIsNotNone(src, 'no portrait on the page')
            self.assertIn(SAVED, src.group(1))

    def test_a_tiff_placed_in_a_story_by_its_path_shows_after_fha_site_pictures(self):
        def story(r: Path) -> None:
            event = r / 'events' / f'event_{tg.tep.E1}.md'
            text = event.read_text(encoding='utf-8')
            event.write_text(text.replace('## Story\n', '## Story\n![[portraits/chosen.tif|The day]]\n\n', 1),
                             encoding='utf-8')
        with tempfile.TemporaryDirectory() as tmp:
            out = self._build(Path(tmp), story)
            page = (out / 'events' / site_mod._page_filename(tg.tep.E1)).read_text(encoding='utf-8')
            srcs = re.findall(r'<img [^>]*src="([^"]*)"', page)
            drawn = [s for s in srcs if SAVED in s or s.endswith(WAITING) or 'chosen' in s]
            self.assertTrue(drawn, srcs)
            self.assertTrue(all(SAVED in s for s in drawn), drawn)


def _set_portrait(root: Path, pid: str, ref: str) -> None:
    person = next((root / 'people').glob(f'*_{pid}.md'))
    text = person.read_text(encoding='utf-8')
    person.write_text(text.replace('tier: curated\n', f'tier: curated\nprofile_photo: {ref}\n', 1),
                      encoding='utf-8')


def _tiff(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new('RGB', (60, 40), (90, 60, 30)).save(path, format='TIFF')


@unittest.skipUnless(tg._PIL, 'Pillow not installed')
class ChosenByNameTests(unittest.TestCase):
    """A picture chosen by its bare file name is looked for as the page
    build looks for it: one walk of the photos folder for all of them, and
    never inside a folder `photos_ignore:` leaves out."""

    def _archive(self, tmp: Path, add) -> Path:
        root = tmp / 'archive'
        root.mkdir()
        real = tg.tep.build_fixture_archive

        def with_files(r: Path) -> None:
            real(r)
            add(r)
        with mock.patch.object(tg.tep, 'build_fixture_archive', with_files):
            _archive(root)
        return root

    def _wanted(self, root: Path, refs: list[str], cfg: dict | None = None) -> tuple[list, int]:
        cfg = cfg or tg.load_fha_yaml(root)
        photos = (root / 'photos').resolve()
        walks = []
        real_walk = site_mod.os.walk

        def counted(top, *a, **kw):
            if Path(top).resolve() == photos:
                walks.append(top)
            return real_walk(top, *a, **kw)
        conn = tg.sqlite3.connect(str(root / '.cache' / 'index.sqlite'))
        conn.row_factory = tg.sqlite3.Row
        try:
            kwargs = site_mod._wanted_kwargs(root, cfg, conn)
            kwargs['chosen_refs'] = lambda: refs
            with mock.patch.object(site_mod.os, 'walk', counted):
                requests = site_mod.site_pictures.wanted(conn, root, cfg, **kwargs)
        finally:
            conn.close()
        return requests, len(walks)

    def test_two_bare_names_walk_the_photos_folder_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._archive(Path(tmp), lambda r: (_tiff(r / 'photos' / 'kept' / 'one.tif'),
                                                       _tiff(r / 'photos' / 'kept' / 'two.tif')))
            requests, walks = self._wanted(root, ['one.tif', 'two.tif'])
            self.assertEqual(walks, 1)
            names = {q.src.name for q in requests}
            self.assertIn('one.tif', names)
            self.assertIn('two.tif', names)

    def test_a_bare_name_found_only_in_an_ignored_folder_is_not_asked_for(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._archive(Path(tmp), lambda r: _tiff(r / 'photos' / 'Flickr Export' / 'gone.tif'))
            cfg = dict(tg.load_fha_yaml(root), photos_ignore=['Flickr Export'])
            requests, _walks = self._wanted(root, ['gone.tif'], cfg)
            self.assertNotIn('gone.tif', {q.src.name for q in requests})

    def test_a_tiff_portrait_chosen_by_its_bare_name_shows_after_fha_site_pictures(self):
        def add(r: Path) -> None:
            _tiff(r / 'photos' / 'portraits' / 'bare.tif')
            _set_portrait(r, tg.THOMAS, 'bare.tif')
        with tempfile.TemporaryDirectory() as tmp:
            root = self._archive(Path(tmp), add)
            with _settled():
                _quiet(site_mod.run_pictures, root)
            out = Path(tmp) / 'linked'
            _quiet(site_mod.run_site, root, out, linked=True)
            page = (out / 'persons' / site_mod._page_filename(tg.THOMAS)).read_text(encoding='utf-8')
            src = re.search(r'<img class="person-portrait" src="([^"]*)"', page)
            self.assertIsNotNone(src, 'no portrait on the page')
            self.assertIn(SAVED, src.group(1))

    def test_a_private_persons_tiff_portrait_leaves_the_family_site_as_it_was(self):
        """`fha site pictures` saves a copy of a living person's chosen
        portrait in the private cache; the family site still shows none."""
        def add(r: Path) -> None:
            _tiff(r / 'portraits' / 'livia.tif')
            _set_portrait(r, tg.LIVIA, 'portraits/livia.tif')
        with tempfile.TemporaryDirectory() as tmp:
            root = self._archive(Path(tmp), add)
            before = Path(tmp) / 'before'
            after = Path(tmp) / 'after'
            with _settled():
                _quiet(site_mod.run_site, root, before)
                _quiet(site_mod.run_pictures, root)
                _quiet(site_mod.run_site, root, after)
            requests, _walks = self._wanted(root, ['portraits/livia.tif'])
            self.assertIn('livia.tif', {q.src.name for q in requests})

            def media(out: Path) -> dict:
                folder = out / 'media'
                return ({p.relative_to(folder).as_posix(): p.read_bytes()
                         for p in folder.rglob('*') if p.is_file()} if folder.is_dir() else {})
            self.assertEqual(media(after), media(before))
            for page in after.rglob('*.html'):
                self.assertNotIn('livia.tif', page.read_text(encoding='utf-8'), page)


@unittest.skipUnless(tg._PIL, 'Pillow not installed')
class UnreadablePictureTests(_Previews):
    def _unreadable(self, name, make=None):
        builder = self._builder(self.root / '.cache' / 'u-out')
        path = self.root / 'photos' / name
        if make:
            make(path)
        else:
            path.write_bytes(b'not a picture a reader here can open')
        href = builder._preview_picture_href(path, builder.out_dir / 'photos')
        builder._say_pictures_waiting()
        return href, builder.messages

    def test_a_kind_this_tool_never_reads_is_a_stand_in_and_asks_for_nothing(self):
        href, messages = self._unreadable('x.cr3')
        self.addCleanup((self.root / 'photos' / 'x.cr3').unlink)
        self.assertTrue(href.endswith(WAITING), href)
        self.assertEqual([m for m in messages if 'fha site pictures' in m], [])
        said = [m for m in messages if 'cannot be read by this tool' in m]
        self.assertEqual(len(said), 1, messages)
        self.assertTrue(said[0].startswith('NOTE:'))
        self.assertIn('The first is photos/x.cr3', said[0])

    def test_a_raw_file_that_is_only_a_postage_stamp_is_not_shown_as_the_photo(self):
        def tiny(path):
            Image.new('RGB', (160, 120), (10, 20, 30)).save(path, format='TIFF')
        href, messages = self._unreadable('stamp.dng', tiny)
        self.addCleanup((self.root / 'photos' / 'stamp.dng').unlink)
        self.assertTrue(href.endswith(WAITING), href)
        self.assertTrue([m for m in messages if 'cannot be read by this tool' in m], messages)


@unittest.skipUnless(tg._PIL, 'Pillow not installed')
class QuickBuildTests(unittest.TestCase):
    def test_a_copy_saved_after_the_preview_reaches_a_quick_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'archive'
            out = Path(tmp) / 'linked'
            root.mkdir()
            _archive(root)
            _quiet(site_mod.run_site, root, out, linked=True)
            before = _img_tags(_frames(out, WEDDING)[1])[0]
            self.assertTrue(_data(before, 'src').endswith(WAITING), before)
            with _settled():
                _quiet(site_mod.run_site, root, Path(tmp) / 'shared')
            _quiet(site_mod.run_site, root, out, linked=True, changed=True)
            after = _img_tags(_frames(out, WEDDING)[1])[0]
            self.assertIn(SAVED, _data(after, 'src'))
            assert_site_matches_full_build(self, site_mod, root, out, linked=True)


if __name__ == '__main__':
    unittest.main()
