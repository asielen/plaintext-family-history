"""The linked preview draws small pictures from the saved web copies.

A preview page full of photographs used to load every full-size scan just to
draw it a few centimetres wide. Now `fha site --linked` points each small
picture (a gallery tile, a photo strip, a record's row, a story card, the
Files list) at the copy `fha site pictures` saved in the private picture
cache, `.cache/site-derivatives/`. A click still opens the original. When no
copy is saved, or the original changed after it was saved, the preview links
the original exactly as before. The preview copies, makes and writes nothing
into the cache, and a shared build never reads these links.
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import test_site_galleries as tg  # noqa: E402

site_mod = tg.site_mod
THOMAS = tg.THOMAS
CACHE = '.cache/site-derivatives'


def _settled():
    """Treat the fixture photos, made a moment ago, as settled originals."""
    return mock.patch.object(site_mod, '_DERIVATIVE_SETTLE_SECONDS', -100)


def _tiles(out: Path) -> list[dict]:
    return tg._data(out, THOMAS)


def _resolves(out: Path, sub: str, href: str) -> Path:
    return (out / sub / href).resolve()


@unittest.skipUnless(tg._PIL, 'Pillow not installed')
class PreviewThumbTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.root = Path(cls._tmp.name)
        tg._make_archive(cls.root, big=0)
        cls.shared = cls.root / '.cache' / 'shared-out'
        cls.linked = cls.root / '.cache' / 'linked-out'
        cls.bare = cls.root / '.cache' / 'bare-out'
        # A preview before any picture is saved: the old behaviour.
        tg._build(cls.root, cls.bare, linked=True)
        with _settled():
            tg._build(cls.root, cls.shared, linked=False)
        cls.saved = sorted((cls.root / CACHE).glob('*.jpg'))
        cls.before = {p.name: p.read_bytes() for p in (cls.root / CACHE).iterdir()}
        tg._build(cls.root, cls.linked, linked=True)

    def test_a_tile_draws_the_saved_small_copy(self):
        for item in _tiles(self.linked):
            path = _resolves(self.linked, 'data', item['t'])
            self.assertEqual(path.parent, (self.root / CACHE).resolve(), item['t'])
            self.assertTrue(path.is_file())

    def test_a_click_still_opens_the_original(self):
        for item in _tiles(self.linked):
            original = _resolves(self.linked, 'data', item['w'])
            self.assertEqual(original.parent.name, 'photos')
            self.assertTrue(original.is_file())

    def test_without_saved_copies_the_preview_links_the_original_as_before(self):
        for item in _tiles(self.bare):
            self.assertEqual(item['t'], item['w'])
            self.assertNotIn('site-derivatives', item['t'])

    def test_only_the_small_pictures_differ_between_the_two_previews(self):
        bare = (self.bare / 'persons' / f'{THOMAS}.html').read_text(encoding='utf-8')
        now = (self.linked / 'persons' / f'{THOMAS}.html').read_text(encoding='utf-8')
        scrub = lambda text: text.replace(f'{CACHE}/', 'X/')   # noqa: E731
        self.assertEqual(len(bare.splitlines()), len(now.splitlines()))
        for a, b in zip(bare.splitlines(), now.splitlines()):
            if a != b:
                self.assertIn(CACHE, b)
                self.assertIn('photos/', a)
                self.assertNotEqual(scrub(a), a)

    def test_the_preview_writes_nothing_into_the_picture_cache(self):
        after = {p.name: p.read_bytes() for p in (self.root / CACHE).iterdir()}
        self.assertEqual(after, self.before)

    def test_the_preview_makes_no_media_folder(self):
        self.assertFalse((self.linked / 'media').exists())

    def test_the_shared_site_never_links_the_private_cache(self):
        for page in self.shared.rglob('*'):
            if page.suffix in {'.html', '.js', '.json'}:
                self.assertNotIn('site-derivatives', page.read_text(encoding='utf-8'), page)
        self.assertTrue(self.saved)


@unittest.skipUnless(tg._PIL, 'Pillow not installed')
class ChangedOriginalTests(unittest.TestCase):
    def test_an_original_changed_since_the_copy_was_saved_is_linked_as_the_original(self):
        with tempfile.TemporaryDirectory() as tmp, _settled():
            root = Path(tmp)
            tg._make_archive(root, big=0)
            tg._build(root, root / '.cache' / 'shared-out', linked=False)
            wedding = root / 'photos' / 'wedding.jpg'
            cfg = tg.load_fha_yaml(root)
            conn = tg.sqlite3.connect(str(root / '.cache' / 'index.sqlite'))
            conn.row_factory = tg.sqlite3.Row
            try:
                def copy_of(path):
                    builder = site_mod._SiteBuilder(conn, root, cfg, root / '.cache' / 'x',
                                                    linked=True)
                    try:
                        return builder._preview_copy(path, site_mod._THUMB_MAX_PX)
                    finally:
                        builder.close()
                self.assertIsNotNone(copy_of(wedding))
                stat = wedding.stat()
                os.utime(wedding, ns=(stat.st_atime_ns, stat.st_mtime_ns + 10**9))
                self.assertIsNone(copy_of(wedding))
                self.assertIsNotNone(copy_of(root / 'photos' / 'garden.jpg'))
            finally:
                conn.close()


@unittest.skipUnless(tg._PIL, 'Pillow not installed')
class WorkbenchTests(unittest.TestCase):
    def test_the_workbench_snapshot_keeps_the_originals(self):
        """The workbench serves its pages from a snapshot that cannot reach
        `.cache/`, so it never points a picture there."""
        with tempfile.TemporaryDirectory() as tmp, _settled():
            root = Path(tmp)
            tg._make_archive(root, big=0)
            tg._build(root, root / '.cache' / 'shared-out', linked=False)
            cfg = tg.load_fha_yaml(root)
            conn = tg.sqlite3.connect(str(root / '.cache' / 'index.sqlite'))
            conn.row_factory = tg.sqlite3.Row
            try:
                builder = site_mod._SiteBuilder(conn, root, cfg, root / '.cache' / 'wb',
                                                linked=True, workbench=True)
                self.assertIsNone(builder.preview_cache)
                builder.close()
            finally:
                conn.close()


@unittest.skipUnless(tg._PIL, 'Pillow not installed')
class OriginalIsOnePhotographTests(unittest.TestCase):
    def test_a_small_copy_and_its_original_are_one_photograph(self):
        """The home page uses `_picture_origin` to avoid showing one
        photograph twice; a saved copy must still name its original."""
        with tempfile.TemporaryDirectory() as tmp, _settled():
            root = Path(tmp)
            tg._make_archive(root, big=0)
            tg._build(root, root / '.cache' / 'shared-out', linked=False)
            cfg = tg.load_fha_yaml(root)
            conn = tg.sqlite3.connect(str(root / '.cache' / 'index.sqlite'))
            conn.row_factory = tg.sqlite3.Row
            try:
                out = root / '.cache' / 'linked-out'
                builder = site_mod._SiteBuilder(conn, root, cfg, out, linked=True)
                builder.prepare()
                page_dir = out / 'persons'
                original = root / 'photos' / 'wedding.jpg'
                href = builder._photo_thumb('photos/wedding.jpg', page_dir)
                self.assertIn('site-derivatives', href)
                self.assertEqual(builder._picture_origin(href, page_dir),
                                 os.path.normcase(os.path.abspath(original)))
                builder.close()
            finally:
                conn.close()


if __name__ == '__main__':
    unittest.main()
