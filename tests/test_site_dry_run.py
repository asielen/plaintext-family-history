"""
test_site_dry_run.py - `fha site --dry-run` says what the real command would
do (issue #1015; TOOLING §12, "Dry run").

What the owner gains: after mending one word they can ask what a build would
cost before starting it. A dry run used to answer "Would build 50,731 pages"
and list the whole site as about to be removed, however small the change, so
people put off a build that would have rewritten a handful of pages.

What these protect: the dry run and the build that follows it agree on the
kind of build, on the record pages written, on the pages that go and on why
every page has to be built; and a dry run changes no file in the site, in
its staging folder or in `.cache`.

Run:
    py -3.14 -m pytest tests/test_site_dry_run.py -q
"""

from __future__ import annotations

import argparse
import contextlib
import io
import os
import shutil
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import index as index_mod  # noqa: E402
import site_changes  # noqa: E402
from test_site_changed import (  # noqa: E402
    MARRIAGE_1898, THOMAS, _ArchiveCase, _quiet, site, write_photo_catalog)
import test_site_resume as resume  # noqa: E402

THOMAS_ID = 'p-de957bcda1'
CALVIN = 'people/stubs/hartley__calvin_george_p-fa7541e871.md'
NEWCOMER = 'p-zz11111111'


def held(*folders: Path) -> dict[str, tuple[int, int]]:
    """Every file under `folders`, with its size and time. SQLite's own
    side files, which any reader makes, are left out."""
    return {str(p): (p.stat().st_size, p.stat().st_mtime_ns)
            for folder in folders if folder.exists() for p in folder.rglob('*')
            if p.is_file() and not p.name.endswith(('-shm', '-wal'))}


class _DryRunCase(_ArchiveCase):

    def index(self) -> None:
        _quiet(index_mod.update_index, self.root, {}, changed=True)
        if self.photos:
            write_photo_catalog(self.root)      # as `fha photoindex` would

    def dry_run(self, **kw) -> dict:
        """A dry run, having checked that it left everything as it was."""
        places = (self.out, self.out.with_name(self.out.name + '.building'), self.root)
        before = held(*places)
        kw.setdefault('changed', True)
        found = _quiet(site.run_site, self.root, self.out, linked=self.linked, dry_run=True, **kw)
        self.assertEqual(found['status'], 'dry-run', found['messages'])
        self.assertEqual(held(*places), before, 'a dry run writes nothing')
        return found

    def said(self, found: dict) -> str:
        return '\n'.join(site._dry_run_lines(found, 'linked preview', 'generated/site-linked'))

    def then_build(self, found: dict) -> dict:
        """The real build after `found`: the two must agree."""
        pages = {p.relative_to(self.out).as_posix() for folder in
                 ('persons', 'sources', 'places', 'events') for p in (self.out / folder).glob('*.html')}
        built = _quiet(site.run_site, self.root, self.out, linked=self.linked, changed=True)
        self.assertEqual(built['status'], 'ok', built['messages'])
        after = {p.relative_to(self.out).as_posix() for folder in
                 ('persons', 'sources', 'places', 'events') for p in (self.out / folder).glob('*.html')}
        self.assertEqual(found['kind'], 'full' if built['rebuilt'] is None else 'quick',
                         (found['why'], built['notes']))
        self.assertEqual(found['pages'], built['pages'])
        self.assertEqual(found['removed'], sorted(pages - after))
        if built['rebuilt'] is not None:
            self.assertEqual(found['waiting'], len({rid for rid, _why in built['deferred']}))
            if not self.linked:
                self.assertEqual(found['full_after'], (self.out / site_changes.NOT_READY_FILE).is_file())
            extra = set(built['rebuilt']) - set(found['rebuild'])
            self.assertEqual(set(found['rebuild']) - set(built['rebuilt']), set())
            self.assertLessEqual(len(extra), found['maybe'], extra)
        return built


class SharedDryRunTests(_DryRunCase):

    def test_one_edited_biography(self):
        self.edit(THOMAS, '# Thomas Edward Hartley\n', '# Thomas Edward Hartley\n\nHe kept bees.\n')
        self.index()
        found = self.dry_run()
        self.assertEqual(found['kind'], 'quick')
        self.assertIn(f'p:{THOMAS_ID}', found['rebuild'])
        self.assertLess(len(found['rebuild']), found['record_pages'])
        said = self.said(found)
        self.assertIn(f'Would rebuild {len(found["rebuild"])} of {found["record_pages"]} record pages', said)
        self.assertNotIn('remove', said)
        self.then_build(found)

    def test_a_changed_fact(self):
        self.edit(MARRIAGE_1898, 'date: 1898-04-22', 'date: 1898-04-23')
        self.index()
        self.then_build(self.dry_run())

    def test_a_new_person(self):
        self.write(f'people/stubs/newcomer__nora_{NEWCOMER}.md',
                   f'---\nid: {NEWCOMER}\nname: Nora Newcomer\nliving: false\ntier: stub\n---\n\n'
                   '# Nora Newcomer\n')
        self.index()
        found = self.dry_run()
        self.assertIn(f'p:{NEWCOMER}', found['rebuild'])
        self.assertIn('Nora Newcomer', self.said(found))
        self.then_build(found)

    def test_a_person_who_leaves_the_site(self):
        self.edit(CALVIN, 'living: false', 'living: true')
        self.index()
        found = self.dry_run()
        self.assertEqual(found['removed'] == [], self.linked)
        if not self.linked:
            self.assertIn('Record pages that would go: persons/', self.said(found))
            self.assertNotIn('Calvin', self.said(found).split('would go:')[1])
            self.assertIn('run `fha site --full` before sharing the site', self.said(found))
        built = self.then_build(found)
        if self.linked or built['rebuilt'] is None:
            return
        # Still said after another edit that leaves nothing itself.
        self.edit(THOMAS, '# Thomas Edward Hartley\n', '# Thomas Edward Hartley\n\nHe kept bees.\n')
        self.index()
        found = self.dry_run()
        self.assertIn('run `fha site --full` before sharing the site', self.said(found))
        self.then_build(found)

    def test_a_new_name_on_a_page_others_link(self):
        self.edit(MARRIAGE_1898, 'date: 1898-04-22', 'date: 1899-04-22')
        self.edit(THOMAS, 'name: Thomas Edward Hartley\n', 'name: Thomas Edwin Hartley\n')
        self.index()
        self.then_build(self.dry_run())

    def test_a_folder_edited_by_hand_needs_every_page(self):
        page = self.out / 'index.html'
        page.write_text(page.read_text(encoding='utf-8') + '<!-- mine -->', encoding='utf-8')
        found = self.dry_run()
        self.assertEqual(found['kind'], 'full')
        said = self.said(found)
        self.assertIn('Why every page: the site folder is not as the last build left it.', said)
        self.assertIn('stays as it is until the new one is finished', said)
        self.assertNotIn('first remove', said)
        self.then_build(found)

    def test_a_first_build(self):
        shutil.rmtree(self.out)
        found = self.dry_run()
        self.assertEqual((found['kind'], found['first']), ('full', True))
        self.assertIn('There is no finished site there yet.', self.said(found))
        self.then_build(found)

    def test_asked_for_in_full(self):
        found = self.dry_run(changed=False)
        self.assertEqual((found['kind'], found['why']), ('full', None))
        self.assertIn('Would build every page', self.said(found))
        self.assertIn('The last full build took', self.said(found))

    def test_the_photo_catalog_and_pictures_are_left_alone(self):
        # No saved picture to reuse, so a careless dry run would make some.
        shutil.rmtree(self.root / '.cache' / 'site-derivatives', ignore_errors=True)
        self.edit(THOMAS, '# Thomas Edward Hartley\n', '# Thomas Edward Hartley\n\nHe kept bees.\n')
        self.index()
        self.dry_run()
        self.assertFalse((self.root / '.cache' / 'site-derivatives').exists())


class PreviewDryRunTests(SharedDryRunTests):
    linked = True


class PhotosDryRunTests(_DryRunCase):
    photos = True

    def test_nothing_changed(self):
        # Only a build with a current photo catalog can vouch for the folder.
        self.changed_build()
        found = self.dry_run()
        self.assertEqual(found['kind'], 'nothing')
        self.assertIn('Nothing has changed since the last build', self.said(found))
        self.assertNotIn('--full', self.said(found))

    def test_nothing_changed_but_not_ready_to_share(self):
        self.edit(CALVIN, 'living: false', 'living: true')
        self.index()
        self.changed_build()
        found = self.dry_run()
        self.assertEqual(found['kind'], 'nothing')
        self.assertIn('run `fha site --full` before sharing the site', self.said(found))

    def test_an_old_photo_catalog_keeps_the_photo_pages(self):
        self.edit(THOMAS, '# Thomas Edward Hartley\n', '# Thomas Edward Hartley\n\nHe kept bees.\n')
        _quiet(index_mod.update_index, self.root, {}, changed=True)
        found = self.dry_run()
        self.assertEqual(found['kind'], 'quick')
        self.assertIn('fha photoindex', ' '.join(found['messages']))
        self.then_build(found)

    def test_photo_pages_are_counted_apart(self):
        self.edit(THOMAS, '# Thomas Edward Hartley\n', '# Thomas Edward Hartley\n\nHe kept bees.\n')
        self.index()
        found = self.dry_run()
        self.assertGreater(found['photo_pages'], 0)
        self.assertIn('would be checked, and written only if they changed', self.said(found))
        self.then_build(found)


class StoppedDryRunTests(resume._Case):

    def look(self, **kw) -> dict:
        before = held(self.staging, self.root)
        found = _quiet(site.run_site, self.root, self.out, dry_run=True, **kw)
        self.assertEqual(found['status'], 'dry-run', found['messages'])
        self.assertEqual(held(self.staging, self.root), before)
        return found

    def test_a_stopped_build_would_be_carried_on(self):
        self.stop('persons', after=3)
        found = self.look(changed=True)
        self.assertEqual(found['kind'], 'resume')
        self.assertIn('The last build stopped during Person pages', found['where'])
        self.assertLess(len(found['rebuild']), found['record_pages'])
        self.build(changed=True)
        self.assert_same()

    def test_a_surname_corrected_after_the_stop_starts_the_build_over(self):
        # Pages already written link the old surname's page.
        self.stop('shared', after=2)
        person = next(p for p in (self.root / 'people').rglob('*.md')
                      if '\nname: Clara Mabel Frost\n' in p.read_text(encoding='utf-8'))
        self.edit(person.relative_to(self.root).as_posix(),
                  'name: Clara Mabel Frost\n', 'name: Clara Mabel Frostwood\n')
        found = self.look(changed=True)
        built = self.build(changed=True)
        self.assertIn('Started the build again from the beginning', self.notes(built))
        self.assertEqual((found['kind'], found['started_over'], found['rebuild']), ('full', True, []))
        self.assertIn(found['why'], self.notes(built))

    def test_a_stopped_build_that_cannot_be_carried_on(self):
        self.stop('persons', after=3)
        config = self.root / 'fha.yaml'
        config.write_text(config.read_text(encoding='utf-8') + '\n# mine\n', encoding='utf-8')
        _quiet(index_mod.update_index, self.root, {}, changed=True)
        found = self.look(changed=True)
        self.assertEqual((found['kind'], found['first']), ('full', True))
        said = '\n'.join(site._dry_run_lines(found, 'standalone snapshot', 'generated/site'))
        self.assertIn('The build that stopped would start again from the beginning: ', said)

    def test_fresh_starts_over(self):
        self.stop('persons', after=3)
        self.assertEqual(self.look(fresh=True)['kind'], 'full')

    def test_a_waiting_build_is_left_waiting(self):
        self.stop('persons', after=3)
        found = _quiet(site.run_site, self.root, self.out, dry_run=True, swap=True)
        self.assertEqual(found['status'], 'dry-run')
        self.assertTrue(self.staging.is_dir())
        self.assertFalse(self.out.exists())


class CommandTests(_ArchiveCase):

    def run_cli(self, **kw) -> tuple[int, str, str]:
        args = argparse.Namespace(**{**dict(root=str(self.root), out=None, linked=False, both=False,
                                            dry_run=True, step=None, full=False, changed=False,
                                            fresh=False, swap=False), **kw})
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = site._cmd_site(args)
        return code, out.getvalue(), err.getvalue()

    def test_both_sites_are_each_reported(self):
        _code, out, _err = self.run_cli(both=True)
        self.assertIn('Standalone snapshot in', out)
        self.assertIn('Linked preview in', out)
        self.assertFalse((self.root / 'generated').exists())

    def test_both_stops_where_the_build_would(self):
        # The family site is never built from an old index, and the preview
        # is not built after it: the dry run must not promise it.
        person = self.root / THOMAS
        os.utime(person, (time.time() + 60, time.time() + 60))
        code, out, err = self.run_cli(both=True)
        self.assertEqual(code, site.EXIT_FAILURE)
        self.assertNotIn('Linked preview in', out)
        self.assertIn('Your private preview would not be built either', err)

    def test_swap_has_no_dry_run(self):
        code, _out, err = self.run_cli(swap=True)
        self.assertNotEqual(code, 0)
        self.assertIn('no dry run', err)


if __name__ == '__main__':
    unittest.main()
