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

import contextlib
import io
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import test_site_galleries as tg  # noqa: E402
from site_equivalence import assert_site_matches_full_build  # noqa: E402

site_mod = tg.site_mod
index_mod = tg.index_mod
THOMAS = tg.THOMAS
CACHE = '.cache/site-derivatives'
SAVED = 'site-derivatives/'   # how a link into the cache reads from any page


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
        """Every page and data file of the two previews matches line for
        line, except that a small picture's link now goes into the cache
        where it went to the original; and some line does."""
        changed = 0
        for page in sorted(self.bare.rglob('*')):
            if page.suffix not in {'.html', '.js'}:
                continue
            rel = page.relative_to(self.bare)
            bare = page.read_text(encoding='utf-8').splitlines()
            now = (self.linked / rel).read_text(encoding='utf-8').splitlines()
            self.assertEqual(len(bare), len(now), rel)
            for a, b in zip(bare, now):
                if a == b:
                    continue
                changed += 1
                quoted = re.compile(r'"[^"]*"')
                self.assertEqual(quoted.split(a), quoted.split(b), rel)
                for x, y in zip(quoted.findall(a), quoted.findall(b)):
                    if x != y:
                        self.assertIn(SAVED, y, rel)
                        self.assertNotIn(SAVED, x, rel)
                        self.assertIn('photos/', x, rel)
        self.assertGreater(changed, 0)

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


@unittest.skipUnless(tg._PIL, 'Pillow not installed')
class StripTests(unittest.TestCase):
    def test_a_strip_draws_the_saved_copy_and_opens_the_original(self):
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
                entry = builder._photo_entry(
                    {'path': 'photos/wedding.jpg', 'caption': None, 'group_id': None}, page_dir)
                builder.close()
            finally:
                conn.close()
            self.assertIn(SAVED, entry['href'])
            self.assertTrue((page_dir / entry['href']).resolve().is_file())
            self.assertEqual((page_dir / entry['full_href']).resolve(),
                             (root / 'photos' / 'wedding.jpg').resolve())


def _quiet(fn, *args, **kwargs):
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        result = fn(*args, **kwargs)
    assert result['status'] == 'ok', result
    return result


def _example_copy(root: Path) -> None:
    """example-archive, indexed, as a test's own copy (times kept, so its
    pictures count as settled and get saved)."""
    shutil.copytree(ROOT / 'example-archive', root,
                    ignore=shutil.ignore_patterns('generated', '.cache'))
    with contextlib.redirect_stdout(io.StringIO()):
        index_mod.build_index(root, tg.load_fha_yaml(root))


def _cache_links(text: str) -> list[str]:
    return re.findall(r'"([^"]*' + re.escape(SAVED) + r'[0-9a-f]+\.jpg)"', text)


@unittest.skipUnless(tg._PIL, 'Pillow not installed')
class ExampleArchivePreviewTests(unittest.TestCase):
    """The record row, the story card and the Files list, on example-archive
    built once shared (which saves the pictures) and then as a preview."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.root = Path(cls._tmp.name) / 'archive'
        _example_copy(cls.root)
        with _settled():
            _quiet(site_mod.run_site, cls.root, Path(cls._tmp.name) / 'shared')
        cls.out = Path(cls._tmp.name) / 'linked'
        _quiet(site_mod.run_site, cls.root, cls.out, linked=True)

    def _page(self, rel: str) -> tuple[Path, str]:
        page = self.out / rel
        return page.parent, page.read_text(encoding='utf-8')

    def _assert_saved(self, page_dir: Path, links: list[str]) -> None:
        self.assertTrue(links)
        for href in links:
            self.assertTrue((page_dir / href).resolve().is_file(), href)

    def test_a_record_row_draws_the_saved_copy(self):
        page_dir, text = self._page('sources.html')
        self._assert_saved(page_dir, _cache_links(text))

    def test_a_story_card_draws_the_saved_copy(self):
        page_dir, text = self._page('stories.html')
        self._assert_saved(page_dir, _cache_links(text))

    def test_the_files_list_draws_the_saved_copy_and_opens_the_original(self):
        tiles = 0
        for page in sorted((self.out / 'sources').glob('*.html')):
            text = page.read_text(encoding='utf-8')
            for link, src in re.findall(
                    r'<a href="([^"]*)" target="_blank" rel="noopener"><img class="thumb" src="([^"]*)"',
                    text):
                if SAVED not in src:
                    continue
                tiles += 1
                self._assert_saved(page.parent, [src])
                self.assertNotIn(SAVED, link)
                self.assertTrue((page.parent / link).resolve().is_file(), link)
        self.assertGreater(tiles, 0)


@unittest.skipUnless(tg._PIL, 'Pillow not installed')
class QuickPreviewFollowsTheCacheTests(unittest.TestCase):
    """A quick build (`--changed`) of the preview ends up as a full one
    would, when the saved pictures came or went since the last build."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / 'archive'
        self.out = Path(self._tmp.name) / 'linked'
        _example_copy(self.root)

    def _fill_cache(self) -> None:
        with _settled():
            _quiet(site_mod.run_site, self.root, Path(self._tmp.name) / 'shared')

    def test_pictures_saved_after_the_preview_reach_a_quick_build(self):
        _quiet(site_mod.run_site, self.root, self.out, linked=True)
        self._fill_cache()
        _quiet(site_mod.run_site, self.root, self.out, linked=True, changed=True)
        assert_site_matches_full_build(self, site_mod, self.root, self.out, linked=True)

    def test_a_cleared_cache_leaves_no_broken_picture_after_a_quick_build(self):
        self._fill_cache()
        _quiet(site_mod.run_site, self.root, self.out, linked=True)
        shutil.rmtree(self.root / CACHE)
        _quiet(site_mod.run_site, self.root, self.out, linked=True, changed=True)
        for page in self.out.rglob('*'):
            if page.suffix in {'.html', '.js'}:
                self.assertEqual(_cache_links(page.read_text(encoding='utf-8')), [], page)
        assert_site_matches_full_build(self, site_mod, self.root, self.out, linked=True)


@unittest.skipUnless(tg._PIL, 'Pillow not installed')
class OldPreviewAfterASharedBuildTests(unittest.TestCase):
    """After an update he builds the preview, then the shared site, and opens
    the preview he already had: the copies it draws are still there. They go
    once no preview draws them."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / 'archive'
        self.linked = Path(self._tmp.name) / 'linked'
        _example_copy(self.root)
        self._shared()
        self.old: dict[Path, str] = {}       # each older copy and its original
        for note in list((self.root / CACHE).glob('*.json')):
            meta = json.loads(note.read_text(encoding='utf-8'))
            meta['fields']['recipe'] = 2
            old = note.with_name(site_mod._DerivativeCache.entry_key(meta['fields']) + '.json')
            old.write_text(json.dumps(meta), encoding='utf-8')
            note.with_suffix('.jpg').replace(old.with_suffix('.jpg'))
            note.unlink()
            self.old[old.with_suffix('.jpg').resolve()] = meta['fields']['path']
        _quiet(site_mod.run_site, self.root, self.linked, linked=True)

    def _shared(self) -> None:
        with _settled():
            _quiet(site_mod.run_site, self.root, Path(self._tmp.name) / 'shared')

    def _drawn(self) -> set[Path]:
        """The saved copies the preview on disk draws. A link in a page or
        its data is from the page's folder, or the pages folder beside it."""
        names = {href.rsplit('/', 1)[1] for page in self.linked.rglob('*')
                 if page.suffix in {'.html', '.js'}
                 for href in _cache_links(page.read_text(encoding='utf-8'))}
        return {(self.root / CACHE / name).resolve() for name in names}

    def _left(self) -> list[Path]:
        return [p for p in self.old if p.is_file()]

    def test_the_preview_on_disk_keeps_its_pictures_until_it_is_built_again(self):
        drawn = self._drawn()
        self.assertTrue(drawn)
        self.assertLessEqual(drawn, set(self.old))
        self.assertTrue(any(self.old[p].endswith('.jpg') for p in drawn))
        self._shared()
        self.assertEqual([p.name for p in drawn if not p.is_file()], [], 'broken in the preview')
        self.assertEqual(set(self._left()), drawn, 'copies no page draws are cleared away')

        _quiet(site_mod.run_site, self.root, self.linked, linked=True)
        self.assertFalse(self._drawn() & set(self.old), 'the new preview draws the new copies')
        self._shared()
        self.assertEqual(self._left(), [])

    def test_a_preview_build_that_stopped_keeps_them_all(self):
        # The folder still holds the earlier preview, and nothing says any
        # more which copies it draws.
        drawn = self._drawn()
        journal = site_mod.site_journal.journal_path(self.root, self.linked)
        journal.write_text(journal.read_text(encoding='utf-8').split('\n', 1)[0] + '\n', encoding='utf-8')
        self._shared()
        self.assertEqual([p.name for p in drawn if not p.is_file()], [])

    def test_a_deleted_preview_keeps_nothing(self):
        shutil.rmtree(self.linked)
        self._shared()
        self.assertEqual(self._left(), [])

    def test_a_changed_original_lets_its_old_copies_go(self):
        # Picked by the original's own path: the copies' names hold its file
        # time, so their order differs from one machine to the next. One in a
        # folder, and one straight under photos/ whose path has no folder.
        rels = sorted({self.old[p] for p in self._drawn()})
        changed = {next(r for r in rels if '/' in r), next(r for r in rels if '/' not in r)}
        for rel in changed:
            [original] = [p for p in self.root.rglob(rel.rsplit('/', 1)[-1])
                          if p.as_posix().endswith('/' + rel) and '.cache' not in p.parts]
            tg.Image.new('RGB', (900, 700), (3, 90, 40)).save(original)
        self._shared()
        left = {self.old[p] for p in self._left()}
        self.assertEqual(left & changed, set())
        self.assertTrue(left, 'a picture nobody changed keeps its copy')


if __name__ == '__main__':
    unittest.main()
