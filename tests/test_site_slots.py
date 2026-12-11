"""
test_site_slots.py - one page render, filled in for either site (#746, 4b).

What the owner gains: the family site and his own preview differ on most
pages only in a few marked places (the footer's note, a date in words or as
he typed it, the link behind a picture, the owner's extra columns). A page
rendered once with slots there can be filled in for either site, which is
the groundwork for building both sites in one run. Nothing about either
site changes: each built alone is the same, byte for byte.

The privacy rules these tests hold (tools/site_slots.py):
- the shared fill reads only the shared site's words;
- a slot never made for a site cannot be filled in for it;
- a marker left in a page stops the page from being written, so none
  reaches either site.
"""

from __future__ import annotations

import contextlib
import html
import importlib.util
import io
import json
import shutil
import sys
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import site_slots  # noqa: E402
import example_site as example  # noqa: E402

if 'fha_site' in sys.modules:
    site = sys.modules['fha_site']
else:
    _spec = importlib.util.spec_from_file_location('fha_site', ROOT / 'tools' / 'site.py')
    site = importlib.util.module_from_spec(_spec)
    sys.modules['fha_site'] = site
    _spec.loader.exec_module(site)

Markup = site.jinja2.utils.markupsafe.Markup
SHARED, LINKED = site_slots.SHARED, site_slots.LINKED


class SlotTableTests(unittest.TestCase):
    """The table on its own: markers, filling, and what it refuses."""

    def test_a_marker_survives_every_escaping_a_page_does(self):
        table = site_slots.SlotTable(SHARED)
        marker = table.slot({SHARED: lambda: 'about 1840', LINKED: lambda: '1840~'})
        self.assertRegex(marker, r'^[a-z0-9]+$')
        for seen in (html.escape(marker, quote=True), json.dumps(marker)[1:-1],
                     str(Markup.escape(marker))):
            self.assertEqual(seen, marker)
        self.assertEqual(table.fill(f'<p>{marker}</p>'), '<p>about 1840</p>')

    def test_a_build_for_one_site_keeps_only_its_own_words(self):
        asked = []
        table = site_slots.SlotTable(SHARED)
        marker = table.slot({SHARED: lambda: asked.append(SHARED) or 'shared words',
                             LINKED: lambda: asked.append(LINKED) or 'preview words'})
        self.assertEqual(asked, [SHARED])
        with self.assertRaises(site_slots.MissingSlotText):
            table.fill(marker, LINKED)

    def test_a_table_keeping_both_fills_each_with_its_own(self):
        table = site_slots.SlotTable(SHARED, (LINKED,))
        marker = table.slot({SHARED: lambda: Markup('<time>3 May 1867</time>'),
                             LINKED: lambda: '1867-05-03'})
        self.assertIsInstance(marker, Markup)
        page = f'<dd>{marker}</dd>'
        self.assertEqual(table.fill(page, SHARED), '<dd><time>3 May 1867</time></dd>')
        self.assertEqual(table.fill(page, LINKED), '<dd>1867-05-03</dd>')

    def test_a_marker_left_over_stops_the_page(self):
        other = site_slots.SlotTable(SHARED).slot({SHARED: lambda: 'a', LINKED: lambda: 'b'})
        table = site_slots.SlotTable(SHARED)
        with self.assertRaises(site_slots.LeftoverSlot):
            table.fill(f'<p>{other}</p>')
        own = table.slot({SHARED: lambda: 'a', LINKED: lambda: 'b'})
        with self.assertRaises(site_slots.LeftoverSlot):   # a filter changed its case
            table.fill(own.upper())
        with self.assertRaises(site_slots.LeftoverSlot):
            site_slots.check_filled(f'x{own}x', 'page.html')

    def test_no_marker_where_a_page_would_test_the_words(self):
        table = site_slots.SlotTable(SHARED, (LINKED,))
        self.assertIsNone(table.slot({SHARED: lambda: None, LINKED: lambda: None}))
        self.assertEqual(table.slot({SHARED: lambda: '', LINKED: lambda: ''}), '')
        self.assertEqual(table.slot({SHARED: lambda: 'same', LINKED: lambda: 'same'}), 'same')
        self.assertEqual(table.take_misses(), 0)
        # Words on one site and none on the other: a page tests them, so
        # no slot; the page keeps its own words and cannot be filled in
        # for the other site.
        self.assertEqual(table.slot({SHARED: lambda: '', LINKED: lambda: 'x'}), '')
        self.assertEqual(table.take_misses(), 1)

    def test_words_escaping_would_change_are_kept_and_block_the_other_fill(self):
        alone = site_slots.SlotTable(LINKED)
        self.assertEqual(alone.slot({SHARED: lambda: 'x', LINKED: lambda: 'Jan & Feb'}),
                         'Jan & Feb')
        both = site_slots.SlotTable(SHARED, (LINKED,))
        got = both.slot({SHARED: lambda: Markup('about 1840'), LINKED: lambda: 'Jan & Feb'})
        self.assertEqual(both.take_misses(), 1)
        self.assertEqual(both.fill(got, SHARED), 'about 1840')
        with self.assertRaises(site_slots.MissingSlotText):
            both.fill(got, LINKED)
        # Words worked out from it cannot be filled in either, empty or not.
        self.assertEqual(both.derive('blank', lambda t: Markup(''), got), '')
        self.assertEqual(both.take_misses(), 1)
        with self.assertRaises(site_slots.MissingSlotText):
            both.fill(both.derive('same', lambda t: t, got), LINKED)

    def test_a_block_may_be_empty_on_one_site(self):
        table = site_slots.SlotTable(SHARED, (LINKED,))
        marker = table.block({SHARED: lambda: '', LINKED: lambda: Markup('<th>Status</th>')})
        self.assertEqual(table.fill(f'<tr>{marker}</tr>', SHARED), '<tr></tr>')
        self.assertEqual(table.fill(f'<tr>{marker}</tr>', LINKED), '<tr><th>Status</th></tr>')
        with self.assertRaises(ValueError):
            table.block({SHARED: lambda: '', LINKED: lambda: '<th>'})

    def test_words_worked_out_from_slots_are_worked_out_for_each_site(self):
        table = site_slots.SlotTable(SHARED, (LINKED,))
        date = table.slot({SHARED: lambda: Markup('about 1840'), LINKED: lambda: '1840~'})

        def under(sentence, when):
            return Markup('') if when in sentence else Markup(when)
        got = table.derive('under', under, 'born in Ohio', date)
        self.assertEqual(table.fill(str(got), SHARED), 'about 1840')
        self.assertEqual(table.fill(str(got), LINKED), '1840~')
        self.assertEqual(table.take_misses(), 0)
        # The sentence says the date in the shared site's words only: one
        # site shows the line and the other not, which no slot can carry.
        self.assertEqual(table.derive('under', under, 'born about 1840', date), '')
        self.assertEqual(table.take_misses(), 1)

    def test_a_choice_the_sites_make_differently_is_a_miss(self):
        table = site_slots.SlotTable(SHARED, (LINKED,))
        self.assertTrue(table.choose({SHARED: lambda: True, LINKED: lambda: True}))
        self.assertEqual(table.take_misses(), 0)
        self.assertFalse(table.choose({SHARED: lambda: False, LINKED: lambda: True}))
        self.assertEqual(table.take_misses(), 1)
        date = table.slot({SHARED: lambda: 'about 1840', LINKED: lambda: '1840~'})
        self.assertEqual(table.settle(date), 'about 1840')
        self.assertEqual(table.take_misses(), 1)
        flag = table.flag(False)
        self.assertFalse(flag)
        self.assertEqual(table.take_misses(), 1)
        alone = site_slots.SlotTable(SHARED)
        self.assertFalse(alone.flag(False))
        self.assertEqual(alone.take_misses(), 0)


def _build(root: Path, out: Path, *, linked: bool, both: bool = False) -> dict:
    """Build `root` into `out`. With `both`, a shared build whose pages keep
    the preview's words too: {page: (shared fill, preview fill)}."""
    shutil.rmtree(out, ignore_errors=True)
    pages: dict[str, tuple[str, str]] = {}
    real_text = site._SiteBuilder._page_text
    real_run = site._SiteBuilder.run

    def run(builder, plan=None):
        builder._keep_both_sites()
        return real_run(builder, plan)

    def page_text(builder, text, path, which=None):
        mine = real_text(builder, text, path, which)
        rel = Path(path).relative_to(builder.out_dir).as_posix()
        try:
            pages[rel] = (mine, real_text(builder, text, path, LINKED))
        except site_slots.MissingSlotText:
            pages[rel] = (mine, None)
        return mine

    with contextlib.ExitStack() as stack:
        if both:
            stack.enter_context(unittest.mock.patch.object(site._SiteBuilder, 'run', run))
            stack.enter_context(unittest.mock.patch.object(site._SiteBuilder, '_page_text',
                                                           page_text))
        stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
        result = site.run_site(root, out, linked=linked)
    if result['status'] != 'ok':
        raise AssertionError(f'build failed: {result["status"]} {result["messages"]}')
    return pages


def _page(path: Path) -> str:
    """A written page as its render was, before the file's line endings."""
    return path.read_bytes().decode('utf-8').replace('\r\n', '\n')


class OneRenderBothSitesTests(unittest.TestCase):
    """The example archive's pages, rendered once for the shared site with
    both sites' words kept, filled in each way, against each site built
    alone. Every folder sits beside the others: the preview links the
    archive's files by paths relative to its folder."""

    # A family group sheet (the footer and its dates differ), a person
    # whose page has a portrait and record pictures, and a record whose
    # page has the preview's Named and Status columns.
    PAGES = ('families/p-2aq2cn4t5n_p-8p7fdc9h7j.html', 'persons/p-075114a0f8.html',
             'sources/s-3p8v6n0d5t.html')

    @classmethod
    def setUpClass(cls):
        cls.root = example._archive()
        base = cls.root.parent
        cls.shared_alone, _ = example.example_site(site)
        cls.linked_alone = base / 'slots-linked'
        _build(cls.root, cls.linked_alone, linked=True)
        cls.both = _build(cls.root, base / 'slots-both', linked=False, both=True)
        shutil.rmtree(base / 'slots-both', ignore_errors=True)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.linked_alone, ignore_errors=True)

    def test_one_render_fills_in_as_each_site_built_alone(self):
        for rel in self.PAGES:
            with self.subTest(page=rel):
                shared_text, linked_text = self.both[rel]
                shared_alone = _page(self.shared_alone / rel)
                linked_alone = _page(self.linked_alone / rel)
                self.assertNotEqual(shared_alone, linked_alone)
                self.assertEqual(shared_text, shared_alone)
                self.assertIsNotNone(linked_text)
                self.assertEqual(linked_text, linked_alone)

    def test_the_shared_fill_never_carries_the_previews_words(self):
        shared_text, linked_text = self.both['sources/s-3p8v6n0d5t.html']
        self.assertIn('Do not share it', linked_text)
        self.assertIn('status-accepted', linked_text)
        for owners in ('Do not share it', 'status-accepted', '<th>Named</th>', 'Reliability'):
            self.assertNotIn(owners, shared_text)

    def test_every_shared_page_of_one_render_is_the_shared_site(self):
        """Keeping the preview's words changes nothing on the shared site."""
        for rel, (shared_text, _linked) in self.both.items():
            if '<!--fha-related-->' in shared_text:
                continue   # its Related sources go in once every page is built
            with self.subTest(page=rel):
                self.assertEqual(shared_text, _page(self.shared_alone / rel))

    def test_no_marker_reaches_either_site(self):
        for folder in (self.shared_alone, self.linked_alone):
            for path in folder.rglob('*'):
                if path.is_file() and path.suffix in ('.html', '.js', '.json'):
                    with self.subTest(file=str(path.relative_to(folder))):
                        self.assertIsNone(site_slots.find_marker(
                            path.read_text(encoding='utf-8', errors='replace')))


class LeftoverMarkerTests(unittest.TestCase):
    """A marker left after filling fails the build where it is found: a
    page is not written (the build names it as a page it could not make),
    and a record's leftovers stop the build. Either way none reaches the
    site."""

    def test_a_stray_marker_never_reaches_the_site(self):
        root = example._archive()
        out = root.parent / 'slots-stray'
        shutil.rmtree(out, ignore_errors=True)
        stray = site_slots.SlotTable(SHARED).slot({SHARED: lambda: 'a', LINKED: lambda: 'b'})
        real = site._SiteBuilder._date_words_html
        stopped = None
        result = {'messages': []}
        with unittest.mock.patch.object(site._SiteBuilder, '_date_words_html',
                                        lambda builder, raw: Markup(stray) if raw == '1919'
                                        else real(builder, raw)),                 contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            try:
                result = site.run_site(root, out, linked=False)
            except site_slots.LeftoverSlot as e:
                stopped = e
        try:
            failed = [m for m in result['messages'] if 'unfilled slot' in m]
            self.assertTrue(stopped is not None or failed, result['messages'])
            for path in out.rglob('*') if out.exists() else ():
                if path.is_file() and path.suffix in ('.html', '.js', '.json'):
                    self.assertIsNone(site_slots.find_marker(
                        path.read_text(encoding='utf-8', errors='replace')), path)
        finally:
            shutil.rmtree(out, ignore_errors=True)
            shutil.rmtree(root.parent / 'slots-stray.staging', ignore_errors=True)


class PhotoCatalogTests(unittest.TestCase):
    """With photos catalogued, as the owner's archive has: each site built
    with slots is the same, byte for byte, as that site built with every
    choice made on the spot (no slot table, the way a site was built before
    slots). A page that works on a link or a date a slot holds must do so
    for each site's own words, or the Places list shows a broken picture."""

    @classmethod
    def setUpClass(cls):
        from test_site_changed import write_photo_catalog
        cls.base = example._archive().parent / 'slots-photos'
        shutil.rmtree(cls.base, ignore_errors=True)
        cls.root = cls.base / 'archive'
        shutil.copytree(example._archive(), cls.root,
                        ignore=shutil.ignore_patterns('generated'))
        write_photo_catalog(cls.root)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.base, ignore_errors=True)

    def build(self, name: str, linked: bool, slots: bool) -> dict[str, bytes]:
        out = self.base / name
        quiet = (contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()))
        with quiet[0], quiet[1], contextlib.ExitStack() as stack:
            if not slots:
                stack.enter_context(unittest.mock.patch.object(
                    site.site_slots, 'SlotTable', lambda *a, **k: None))
            result = site.run_site(self.root, out, linked=linked)
        self.assertEqual(result['status'], 'ok', result['messages'])
        return {p.relative_to(out).as_posix(): p.read_bytes()
                for p in out.rglob('*') if p.is_file()}

    def test_each_site_with_photos_is_the_same_as_without_slots(self):
        for linked in (False, True):
            with self.subTest(linked=linked):
                kind = 'linked' if linked else 'shared'
                want = self.build(f'{kind}-plain', linked, slots=False)
                got = self.build(f'{kind}-slots', linked, slots=True)
                self.assertTrue(any(rel.startswith('photos/') for rel in want))
                self.assertEqual(sorted(got), sorted(want))
                differ = [rel for rel in want if got[rel] != want[rel]]
                self.assertEqual(differ, [])


if __name__ == '__main__':
    unittest.main()
