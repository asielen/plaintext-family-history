"""
test_site_own_pages.py - the owner's own HTML pages on the site (SPEC §12.5;
tools/site_own_pages.py).

What these keep true: a page he marks for the full site only leaves no trace
in the folder he sends to family, whatever kind of build made it; a page is
linked where he asked and nowhere else; a quick build ends as a full build
would; a file of his own is never deleted or written over; and one entry he
mistyped is named in plain words without holding up the rest.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import types
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from site_equivalence import site_files  # noqa: E402
from test_site_both import _BothCase  # noqa: E402
from test_site_changed import _ArchiveCase, _quiet, site  # noqa: E402
import test_site_resume as resume  # noqa: E402
import _lib  # noqa: E402
import lint  # noqa: E402
import serve  # noqa: E402
import site_changes  # noqa: E402
import site_own_pages  # noqa: E402
import site_trace  # noqa: E402

REGISTRY = 'notes/site-pages/pages.yaml'
HTML = '<!DOCTYPE html>\r\n<html><body><h1>Lines to America</h1><p>{}</p></body></html>\r\n'
SLUG, TITLE, SUMMARY = 'lines-to-america', 'Every line reaches America', 'Where each family line landed'
AMY = 'p-c3erm9dtf3'            # living, so the shared site keeps her private
STORY = 'notes/narratives/how-the-hartleys-came-to-fairview.md'


def entry(slug=SLUG, title=TITLE, file='lines.html', **more) -> str:
    lines = [f'  - slug: {slug}', f'    title: {title}', f'    file: {file}']
    return '\n'.join(lines + [f'    {k}: {v}' for k, v in more.items()]) + '\n'


class _Pages:
    """Writing the registry and pages of `self.root`."""

    def put(self, rel: str, data: str | bytes) -> Path:
        path = Path(rel) if os.path.isabs(rel) else self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data if isinstance(data, bytes) else data.encode('utf-8'))
        now = max(path.stat().st_mtime_ns, getattr(self, '_clock', 0) + 1_000_000)
        self._clock = now
        os.utime(path, ns=(now, now))
        return path

    def register(self, *entries: str) -> None:
        self.put(REGISTRY, 'pages:\n' + ''.join(entries))

    def one(self, words: str = 'By ship', **more) -> None:
        self.put('notes/site-pages/lines.html', HTML.format(words))
        self.register(entry(**{'summary': SUMMARY, **more}))

    def text(self, rel: str, out: Path | None = None) -> str:
        return ((out or self.out) / rel).read_text(encoding='utf-8')

    def assert_no_trace(self, out: Path) -> None:
        files = {**site_files(out), '.fha-site': (out / '.fha-site').read_bytes()}
        for words in (SLUG, TITLE, SUMMARY, 'By ship', 'pages/', 'own-pages', 'own_', 'More pages'):
            needle = words.encode()
            self.assertEqual([rel for rel, data in files.items()
                              if needle in data and not rel.startswith(('vendor/', 'assets/styles.css'))], [], words)
        self.assertFalse((out / 'pages').exists())

    def warnings(self, result: dict) -> list[str]:
        return [m for m in result['messages'] if m.startswith('WARNING')]


class RegistryTests(_Pages, unittest.TestCase):
    """Reading `pages.yaml`, with no site."""

    def setUp(self) -> None:
        import tempfile
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / 'archive'
        self.put('notes/site-pages/lines.html', HTML)

    def read(self, *entries: str):
        self.register(*entries)
        return site_own_pages.read_registry(self.root)

    def refused(self, bad: str, *words: str) -> None:
        """`bad` is named and left out; the good entry after it is not."""
        got = self.read(bad, entry('good'))
        self.assertEqual([p.slug for p in got.pages], ['good'])
        self.assertEqual(len(got.problems), 1, got.problems)
        for word in (REGISTRY, 'entry 1', *words):
            self.assertIn(word, got.problems[0])

    def test_no_registry_is_no_pages(self) -> None:
        got = site_own_pages.read_registry(self.root)
        self.assertEqual((got.pages, got.problems), ([], []))

    def test_sites_is_full_unless_it_says_both(self) -> None:
        got = self.read(entry('a'), entry('b', sites='both'), entry('c', sites='full'),
                        entry('d', sites='shared'), entry('e', sites='[both]'), entry('f', sites='true'),
                        entry('g', sites='Both'), entry('h', sites=''))
        self.assertEqual({p.slug: p.sites for p in got.pages},
                         {**dict.fromkeys('acdefgh', 'full'), 'b': 'both'})
        for slug, words in zip('defg', got.problems):
            self.assertIn(f'("{slug}")', words)
            self.assertIn('full site only', words)

    def test_a_bad_slug_is_refused(self) -> None:
        for slug in ('Lines', 'lines to america', '../index', '-x', 'a_b', '"a/b"', 'é'):
            self.refused(entry(slug), 'small letters')
        self.refused(entry('index'), 'Choose another')
        for slug in ('con', 'nul', 'com1', 'lpt9'):
            self.refused(entry(slug), 'Windows', slug)

    def test_a_missing_field_is_refused(self) -> None:
        self.refused('  - title: A page\n    file: lines.html\n', '`slug:`', 'A page')
        self.refused('  - slug: a\n    file: lines.html\n', '`title:`', '"a"')
        self.refused('  - slug: a\n    title: A\n', '`file:`', '"a"')
        self.refused('  - just words\n', 'not a page')

    def test_a_slug_used_twice_is_refused_the_second_time(self) -> None:
        got = self.read(entry('a', 'First'), entry('a', 'Second'))
        self.assertEqual([p.title for p in got.pages], ['First'])
        self.assertIn('entry 2 ("a")', got.problems[0])
        self.assertIn('same slug', got.problems[0])

    def test_two_entries_that_disagree_on_sharing_are_not_shared(self) -> None:
        for one, two in (('both', 'full'), ('full', 'both')):
            got = self.read(entry('a', sites=one), entry('a', sites=two))
            self.assertEqual([p.sites for p in got.pages], ['full'])
            self.assertEqual(got.held, {'a'})

    def test_an_entry_with_a_line_twice_is_not_used(self) -> None:
        for one, two in (('both', 'full'), ('full', 'both'), ('both', 'both')):
            got = self.read(entry('a', sites=one) + f'    sites: {two}\n', entry('b', sites='both'))
            self.assertEqual([p.slug for p in got.pages], ['b'])
            self.assertEqual(got.held, {'a'})
            self.assertEqual(len(got.problems), 1)
            self.assertIn('entry 1 ("a"): it has more than one `sites:` line', got.problems[0])
        got = self.read(entry('a', sites='full'), 'pages:\n', entry('a', sites='both'))
        self.assertEqual(got.pages, [])
        self.assertIn('more than one `pages:` line', got.problems[0])

    def test_a_page_from_outside_the_archive_is_refused(self) -> None:
        self.put(str(self.root.parent / 'away.html'), HTML)
        self.refused(entry('a', file='../../../away.html'), 'outside the archive')
        self.refused(entry('a', file=(self.root.parent / 'away.html').as_posix()), 'full path')
        self.refused(entry('a', file='away.html'), 'is not in notes/site-pages/')
        self.put('notes/site-pages/lines.txt', 'x')
        self.refused(entry('a', file='lines.txt'), 'not an .html file')
        (self.root / 'notes/site-pages/folder.html').mkdir()
        self.refused(entry('a', file='folder.html'), 'not an .html file')

    def test_a_link_is_followed_to_where_it_leads(self) -> None:
        self.put(str(self.root.parent / 'away.html'), HTML)
        link = self.root / 'notes/site-pages/linked.html'
        try:
            link.symlink_to(self.root.parent / 'away.html')
        except OSError:
            self.skipTest('no symlinks here')
        self.refused(entry('a', file='linked.html'), 'outside the archive')

    def test_a_file_can_be_named_from_the_top_of_the_archive(self) -> None:
        self.put('charts/mine.html', HTML)
        got = self.read(entry('a', file='charts/mine.html'), entry('b', file='charts\\mine.html'))
        self.assertEqual(got.problems, [])
        self.assertEqual([p.data for p in got.pages], [HTML.encode()] * 2)

    def test_a_place_or_a_field_that_is_not_known_is_named_and_passed_over(self) -> None:
        got = self.read(entry('a', show_in='[menu, sidebar]', colour='red'), entry('b', show_in='home'))
        self.assertEqual([p.show_in for p in got.pages], [('menu',), ('home',)])
        self.assertIn('"sidebar"', got.problems[0])
        self.assertIn('"colour"', got.problems[1])

    def test_the_workbench_sees_a_page_kept_outside_notes(self) -> None:
        page = self.put('charts/mine.html', HTML)
        self.register(entry('a'), entry('b', file='charts/mine.html'))
        state = types.SimpleNamespace(archive_root=self.root)
        before = serve._input_times(state)[1]
        self.put('charts/mine.html', HTML)
        after = serve._input_times(state)[1]
        self.assertEqual([k for k in after if after[k] != before[k]], [str(page)])

    def test_a_file_he_puts_there_while_the_site_builds_is_kept(self) -> None:
        """The new site takes the old folder's place at the end: a file he
        saved in `pages/` meanwhile is his, and the marker does not claim it."""
        out, staging = self.root / 'site', self.root / 'site.building'
        rels = ['pages/a.html', 'pages/b.html', 'pages/c.html']
        for rel in rels:
            self.put(str(staging / rel), 'built')
        self.put(str(staging / '.fha-site'), site_own_pages.marker_words(rels))
        self.put(str(out / 'pages/a.html'), 'his')
        self.put(str(out / 'pages/b.html'), 'the last build')
        self.put(str(out / '.fha-site'), site_own_pages.marker_words(['pages/b.html']))
        self.assertEqual(site_own_pages.keep_his_at_swap(out, staging, ['index.html', *rels]),
                         ['index.html', 'pages/b.html', 'pages/c.html'])
        self.assertEqual(site_own_pages.read_listed(staging), {'pages/b.html', 'pages/c.html'})

    def test_a_registry_that_cannot_be_read_gives_no_pages(self) -> None:
        for data in ('pages: [', 'pages: words\n', 'other: 1\n', b'\xff\xfe\x00', 'words\n'):
            self.put(REGISTRY, data)
            got = site_own_pages.read_registry(self.root)
            self.assertEqual(got.pages, [], data)
            self.assertEqual(len(got.problems), 1, data)
            self.assertIn('none of your own pages', got.problems[0])
        self.put(REGISTRY, 'pages:\n')
        self.assertEqual(site_own_pages.read_registry(self.root).problems, [])


class SharedSiteTests(_Pages, _ArchiveCase):
    """The folder he sends to family."""

    def quick(self) -> dict:
        result = self.changed_build()
        self.assert_targeted(result)
        self.assert_matches_full()
        return result

    def test_a_full_site_page_leaves_no_trace(self) -> None:
        # No `sites:` line means the same as `sites: full`.
        for more in ({}, {'sites': 'full'}, {'sites': 'shared'}):
            self.one(show_in='[menu, charts, stories, home, footer]', **more)
            self.full_build()
            self.assert_no_trace(self.out)
            self.one('By rail', show_in='[menu, charts, stories, home, footer]', **more)
            self.changed_build()
            self.assert_no_trace(self.out)

    def test_a_shared_page_goes_on_and_comes_off_in_quick_builds(self) -> None:
        before = site_files(self.out)
        self.one(sites='both', show_in='[menu, charts, stories, home, footer]')
        self.quick()
        self.assertEqual((self.out / f'pages/{SLUG}.html').read_bytes(), HTML.format('By ship').encode())
        self.one('By rail', sites='both', show_in='[menu, charts, stories, home, footer]')
        self.quick()
        self.assertIn('By rail', self.text(f'pages/{SLUG}.html'))
        self.one('By rail', sites='full', show_in='[menu, charts, stories, home, footer]')
        self.quick()
        self.assert_no_trace(self.out)
        self.assertFalse((self.out / site_changes.NOT_READY_FILE).exists())
        self.assertEqual(sorted(site_files(self.out)), sorted(before))

    def test_taking_the_entry_the_file_or_the_registry_away_takes_the_page_off(self) -> None:
        def no_entry():
            self.register()

        def no_file():
            (self.root / 'notes/site-pages/lines.html').unlink()

        def no_registry():
            (self.root / REGISTRY).unlink()
        for take_away in (no_entry, no_file, no_registry):
            self.one(sites='both', show_in='[menu, home]')
            self.quick()
            self.assertTrue((self.out / f'pages/{SLUG}.html').is_file())
            take_away()
            self.quick()
            self.assert_no_trace(self.out)

    def test_each_place_gets_its_link_and_no_other_does(self) -> None:
        href = f'pages/{SLUG}.html'
        where = {'menu': ('<!-- fha:menu', '<!-- /fha:menu', 'people.html'),
                 'footer': ('<!-- fha:footer', '<!-- /fha:footer', 'people.html'),
                 'home': ('section-own-pages', '</section>', 'index.html'),
                 'charts': ('section-own-pages', '</section>', 'charts.html'),
                 'stories': ('section-own-pages', '</section>', 'stories.html')}
        for place, (start, end, page) in where.items():
            with self.subTest(place):
                self.one(sites='both', show_in=f'[{place}]')
                self.quick()
                part = self.text(page).split(start, 1)[1].split(end, 1)[0]
                self.assertIn(href, part)
                self.assertIn(TITLE, part)
                if place in ('home', 'charts', 'stories'):
                    self.assertIn(SUMMARY, part)
                    linking = [rel for rel, data in site_files(self.out).items()
                               if rel.endswith('.html') and href.encode() in data]
                    self.assertEqual(linking, [page])
                else:
                    self.assertIn('../' + href, self.text('persons/p-de957bcda1.html'))

    def test_with_no_place_asked_it_is_found_only_by_the_search(self) -> None:
        self.one(sites='both')
        self.quick()
        having = [rel for rel, data in site_files(self.out).items() if TITLE.encode() in data]
        self.assertEqual(having, ['data/search-data.js'])
        self.assertIn(SUMMARY, self.text('data/search-data.js'))

    def test_two_pages_share_one_menu_item(self) -> None:
        self.put('notes/site-pages/lines.html', HTML)
        two = [entry(sites='both', show_in='[menu]'),
               entry('ships', 'The ships', sites='both', show_in='[menu]', summary='Each crossing')]
        self.register(*two)
        self.quick()
        menu = self.text('people.html').split('<!-- fha:menu', 1)[1].split('<!-- /fha:menu', 1)[0]
        self.assertIn('pages/index.html', menu)
        self.assertIn('More pages', menu)
        self.assertNotIn('ships', menu)
        listed = self.text('pages/index.html')
        for words in (f'href="{SLUG}.html"', TITLE, 'href="ships.html"', 'The ships', 'Each crossing'):
            self.assertIn(words, listed)
        self.register(two[0])
        self.quick()
        self.assertFalse((self.out / 'pages/index.html').exists())

    def test_a_page_built_and_a_page_patched_have_the_same_words(self) -> None:
        self.one(sites='both', show_in='[menu, footer, home]', title='\'"Our" Hartleys\'\' & <Fairview>--home\'')
        self.quick()
        self.assertIn('&lt;Fairview&gt;', self.text('people.html'))

    def test_his_own_files_in_the_folder_are_kept(self) -> None:
        self.put(str(self.out / 'pages/index.html'), 'his list')
        self.put(str(self.out / f'pages/{SLUG}.html'), 'his page')
        self.put(str(self.out / 'pages/picture.png'), b'his picture')
        self.put('notes/site-pages/lines.html', HTML)
        self.register(entry(sites='both', show_in='[menu]'), entry('a', sites='both', show_in='[menu]'),
                      entry('b', sites='both', show_in='[menu]'))
        for build in (self.changed_build, self.full_build, self.changed_build):
            result = build()
            self.assertEqual(self.text('pages/index.html'), 'his list')
            self.assertEqual(self.text(f'pages/{SLUG}.html'), 'his page')
            self.assertEqual(self.text('pages/picture.png'), 'his picture')
            self.assertEqual((self.out / 'pages/a.html').read_bytes(), HTML.encode())
            said = self.warnings(result)
            self.assertTrue(any(f'your page "{SLUG}" is not on the site' in m for m in said), said)
            foot = self.text('people.html').split('<!-- fha:footer', 1)[1]
            self.assertIn('pages/a.html', foot)
            self.assertNotIn('pages/index.html', self.text('people.html'))
        # He moves his files away: the next build puts the pages there.
        (self.out / 'pages/index.html').unlink()
        (self.out / f'pages/{SLUG}.html').unlink()
        self.changed_build()
        self.assertEqual((self.out / f'pages/{SLUG}.html').read_bytes(), HTML.encode())
        self.assertIn('pages/index.html', self.text('people.html'))
        # And when the registry empties, only his picture is left.
        self.register()
        for build in (self.changed_build, self.full_build):
            build()
            self.assertEqual(sorted(p.name for p in (self.out / 'pages').iterdir()), ['picture.png'])

    @unittest.skipUnless(os.name == 'nt', 'junctions are Windows only')
    def test_a_folder_link_named_pages_is_kept(self) -> None:
        import _winapi
        his = self.root.parent / 'his-pages'
        self.put(str(his / 'kept.txt'), 'his')
        link = self.out / 'pages'
        _winapi.CreateJunction(str(his), str(link))
        self.addCleanup(lambda: os.path.lexists(link) and os.rmdir(link))
        for build in (self.changed_build, self.full_build):
            build()
            self.assertEqual((link / 'kept.txt').read_text(encoding='utf-8'), 'his')

    def test_a_copy_he_put_there_himself_is_taken_over(self) -> None:
        self.one(sites='both')
        self.put(str(self.out / f'pages/{SLUG}.html'), HTML.format('By ship'))
        self.assertEqual([m for m in self.warnings(self.changed_build()) if 'pages/' in m], [])
        self.one('By rail', sites='both')
        self.changed_build()
        self.assertIn('By rail', self.text(f'pages/{SLUG}.html'))

    def test_a_copy_of_a_full_site_page_marks_the_folder_not_ready(self) -> None:
        """He copied it into the shared folder once; the tools do not delete
        his file, and do not let the folder look ready either."""
        self.one(sites='full')
        copy = self.put(str(self.out / f'pages/{SLUG}.html'), HTML.format('By ship'))
        for changed in (True, False, True):
            result = _quiet(site.run_site, self.root, self.out, changed=changed)
            self.assertTrue(copy.is_file())
            self.assertTrue((self.out / site_changes.NOT_READY_FILE).is_file())
            self.assertNotIn(SLUG, self.text(site_changes.NOT_READY_FILE))
            self.assertIn(site_own_pages.LEFT_BEHIND_WAITING, result['notes'])
            self.assertTrue(any(f'pages/{SLUG}.html' in m for m in self.warnings(result)))
        copy.unlink()
        self.full_build()

    def test_a_page_that_names_someone_private_is_counted_never_named(self) -> None:
        living = _amy(self.root)
        self.one(f'<b>{living.split()[0]}</b> {" ".join(living.split()[1:]).upper()}, {AMY}', sites='both')
        said = [m for m in self.warnings(self.changed_build()) if SLUG in m]
        self.assertEqual(len(said), 1, said)
        self.assertIn('1 person or record', said[0])
        for word in (*living.split(), AMY):
            self.assertNotIn(word, said[0])

    def test_links_to_record_pages_that_are_not_there_are_counted(self) -> None:
        self.one(f'<a href="../persons/p-0000000000.html">x</a><a href="../persons/p-de957bcda1.html">y</a>',
                 sites='both')
        said = [m for m in self.warnings(self.changed_build()) if SLUG in m]
        self.assertEqual(len(said), 1, said)
        self.assertIn('links 1 record page', said[0])
        self.assertNotIn('p-0000000000', said[0])

    def test_a_shared_story_that_links_a_full_site_page_is_warned_of(self) -> None:
        self.one(sites='full')
        for rel in (STORY, 'notes/home.md'):
            path = self.root / rel
            self.put(rel, path.read_text(encoding='utf-8') + f'\nSee [it](../pages/{SLUG}.html).\n')
        said = [m for m in self.warnings(self.changed_build()) if SLUG in m]
        self.assertEqual(len(said), 2, said)
        self.assertIn(STORY, ''.join(said))
        self.assertIn('notes/home.md', ''.join(said))

    def test_trace_names_his_file(self) -> None:
        self.one(sites='both')
        self.changed_build()
        got = site_trace.trace(self.root, f'pages/{SLUG}.html', out_dir=self.out)
        self.assertIn('notes/site-pages/lines.html', got['message'])

    def test_a_page_taken_off_while_the_site_builds_is_not_put_on(self) -> None:
        self.one(sites='both')
        real = site._SiteBuilder.build_index_page

        def meanwhile(builder, *args, **kw):
            self.one(sites='full')
            return real(builder, *args, **kw)
        for changed in (False, True):
            self.one(sites='both')
            with unittest.mock.patch.object(site._SiteBuilder, 'build_index_page', meanwhile):
                _quiet(site.run_site, self.root, self.out, changed=changed)
            if (self.out / f'pages/{SLUG}.html').exists():
                self.assertTrue((self.out / site_changes.NOT_READY_FILE).is_file())
            self.changed_build()
            self.assert_no_trace(self.out)


class LinkedSiteTests(_Pages, _ArchiveCase):
    linked = True

    def test_a_full_site_page_is_on_the_full_site(self) -> None:
        self.one(show_in='[menu, charts, stories, home, footer]')
        self.assert_targeted(self.changed_build())
        self.assert_matches_full()
        self.assertTrue((self.out / f'pages/{SLUG}.html').is_file())
        for page in ('index.html', 'charts.html', 'stories.html', 'people.html'):
            self.assertIn(TITLE, self.text(page))


class WithPhotosTests(_Pages, _ArchiveCase):
    """With an up-to-date photo catalog the menu is full, and a quick build
    with nothing to do can stop at once."""

    photos = True

    def quick(self, **kw) -> dict:
        result = _quiet(site.run_site, self.root, self.out, changed=True, **kw)
        self.assertEqual(result['status'], 'ok', result['messages'])
        self.assertTrue(result.get('up_to_date') or result['rebuilt'] is not None)
        self.assert_matches_full()
        return result

    def test_a_change_to_a_page_kept_elsewhere_in_the_archive_is_seen(self) -> None:
        self.put('charts/mine.html', HTML.format('one'))
        self.register(entry(file='charts/mine.html', sites='both'))
        self.quick()
        again = self.quick()
        self.assertTrue(again.get('up_to_date'), again['notes'])
        self.put('charts/mine.html', HTML.format('two'))
        self.quick()
        self.assertIn('two', self.text(f'pages/{SLUG}.html'))
        self.assertIn(self.root / 'charts/mine.html', site_own_pages.files_elsewhere(self.root))

    def test_nothing_changed_still_stops_and_repeats_the_warning(self) -> None:
        self.one(sites='both')
        self.register(entry(sites='both'), entry('Bad Slug'))
        self.assertTrue(any('Bad Slug' in m for m in self.warnings(self.quick())))
        again = self.quick()
        self.assertTrue(again.get('up_to_date'), again['notes'])
        self.assertTrue(any('Bad Slug' in m for m in self.warnings(again)))

    def test_an_eighth_menu_item_goes_to_the_foot(self) -> None:
        self.one(sites='both', show_in='[menu]')
        result = self.changed_build()
        self.assert_targeted(result)
        self.assert_matches_full()
        page = self.text('people.html')
        menu = page.split('<!-- fha:menu', 1)[1].split('<!-- /fha:menu', 1)[0]
        self.assertEqual(menu.count('<a '), 7)
        self.assertNotIn(SLUG, menu)
        self.assertIn(SLUG, page.split('<!-- fha:footer', 1)[1])
        self.assertTrue(any('seven items' in n for n in result['notes'] + result['messages']))


class BothTests(_Pages, _BothCase):
    def test_a_full_site_page_is_never_handed_to_the_shared_site(self) -> None:
        self.one(show_in='[menu, charts, stories, home, footer]')
        self.both()
        self.assert_no_trace(self.shared_out)
        self.assertIn(TITLE, self.text('people.html', self.linked_out))
        self.assert_each_site_as_alone()
        self.one(sites='both', show_in='[menu, footer]')
        self.both(changed=True)
        self.assertTrue((self.shared_out / f'pages/{SLUG}.html').is_file())
        self.assert_each_site_as_alone()
        self.one(sites='full', show_in='[menu, home]')
        self.both(changed=True)
        self.assert_no_trace(self.shared_out)
        self.assert_each_site_as_alone()


class ResumeTests(_Pages, resume._Case):
    def test_a_page_taken_off_while_a_build_is_stopped_stays_off(self) -> None:
        for stage in ('persons', 'shared'):
            with self.subTest(stage):
                self.one(sites='both', show_in='[menu, home]')
                self.stop(stage)
                self.one(sites='full', show_in='[menu, home]')
                self.build()
                self.assert_no_trace(self.out)


class LintTests(_Pages, _ArchiveCase):
    def found(self) -> dict[str, list]:
        _quiet(__import__('index').update_index, self.root, {}, changed=True)
        config = _lib.load_fha_yaml(self.root)
        out: dict[str, list] = {}
        for f in _quiet(lint._run_lint_core, self.root, config)[0]:
            if f.code in ('W220', 'W221', 'W222'):
                out.setdefault(f.code, []).append(f.message)
        return out

    def test_lint_says_what_the_build_says(self) -> None:
        self.assertEqual(self.found(), {})
        self.one(sites='both')
        self.assertEqual(self.found(), {})
        self.one(f'{_amy(self.root)} <a href="../persons/{AMY}.html">x</a>', sites='both')
        self.register(entry(sites='both'), entry('Bad Slug'), entry('private', sites='full'))
        story = (self.root / STORY).read_text(encoding='utf-8')
        self.put(STORY, story + '\nSee [it](../pages/private.html).\n')
        found = self.found()
        self.assertEqual({code: len(m) for code, m in found.items()}, {'W220': 1, 'W221': 1, 'W222': 2})
        said = str(found)
        for word in (AMY, *_amy(self.root).split()):
            self.assertNotIn(word, said)

    @unittest.skipUnless(shutil.which('git'), 'git is not installed')
    def test_the_quick_check_after_an_edit_to_the_page_alone_says_so_too(self) -> None:
        def git(*args: str) -> None:
            subprocess.run(['git', '-c', 'user.name=Test', '-c', 'user.email=t@example.com',
                            '-c', 'commit.gpgsign=false', '-c', 'core.longpaths=true', *args],
                           cwd=self.root, check=True, capture_output=True)

        self.one(sites='both')
        git('init', '-q')
        git('add', 'notes', 'people', 'places', 'sources', 'events', 'fha.yaml')
        git('commit', '-q', '-m', 'start')
        _quiet(__import__('index').update_index, self.root, {}, changed=True)
        self.put('notes/site-pages/lines.html', f'<p>{_amy(self.root)}</p>')
        config = _lib.load_fha_yaml(self.root)
        result = _quiet(lint.run_lint, self.root, config, changed_ref='HEAD')
        self.assertIn('Reporting on the', result.data['changed_note'])
        self.assertIn('W221', {m.code for m in result.messages})


def _amy(root: Path) -> str:
    text = next((root / 'people').rglob(f'*{AMY}.md')).read_text(encoding='utf-8')
    return next(line for line in text.splitlines() if line.startswith('name:')).split(':', 1)[1].strip(' "\'')


if __name__ == '__main__':
    unittest.main()
