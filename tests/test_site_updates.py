"""
test_site_updates.py - after an update of the tools, `fha site` writes the
pages the update changed and leaves the rest (tools/site_updates.py;
TOOLING §12, "After an update of the tools").

Each case builds example-archive's site, pretends to be newer tools whose list
of updates names some pages, runs a quick build and compares the folder byte
for byte with a full build by the same newer tools.
"""

from __future__ import annotations

import contextlib
import io
import json
import shutil
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import scaffold  # noqa: E402
import site_css  # noqa: E402
import site_journal  # noqa: E402
import site_page  # noqa: E402
import site_updates  # noqa: E402
from site_equivalence import site_files  # noqa: E402
from test_site_changed import MARRIAGE_1898, _ArchiveCase, _quiet, site  # noqa: E402

NEW = 'f' * 16
OLD = site_updates.fingerprint().partition('-')[0]


class _UpdateCase(_ArchiveCase):
    def update(self, *pages, changes=lambda rel: False) -> None:
        """From here on the running tools are newer ones: their list names
        `pages`, and every page `changes` picks (by its path in the site)
        reads differently."""
        entries = [{'what': 'Before', 'pages': ['all'], 'code': OLD},
                   {'what': 'An update', 'pages': list(pages), 'code': NEW}]
        self.patch(site_updates, '_RUNNING', NEW)
        self.patch(site_updates, 'read_list', lambda _tools: entries)
        before = site._SiteBuilder._page_text

        def page_text(builder, text, path, *args):
            rel = Path(path).relative_to(builder.out_dir).as_posix()
            return before(builder, text, path, *args) + ('<!-- new -->' if changes(rel) else '')
        self.patch(site._SiteBuilder, '_page_text', page_text)

    def patch(self, where, name: str, value) -> None:
        patcher = unittest.mock.patch.object(where, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def sources_of(self, source_type: str) -> set[str]:
        out = set()
        for path in (self.root / 'sources').rglob('*_s-*.md'):
            if f'\nsource_type: {source_type}\n' in path.read_text(encoding='utf-8'):
                out.add('s-' + path.stem.rpartition('_s-')[2])
        return out

    def records(self, result: dict) -> set[str]:
        """The pages rebuilt, without the events' (every quick build's)."""
        return {key for key in result['rebuilt'] if not key.startswith('e:')}


class TestAfterAnUpdate(_UpdateCase):
    photos = True

    def test_an_update_naming_one_kind_of_source_writes_those_pages(self) -> None:
        census = self.sources_of('census')
        self.assertEqual(len(census), 2)
        self.update('sources:census', changes=lambda rel: rel[len('sources/'):-5] in census)
        result = self.changed_build()
        self.assert_targeted(result)
        self.assertEqual(self.records(result), {f's:{sid}' for sid in census})
        self.assertTrue(any('which changed the pages of census sources' in n for n in result['notes']))
        self.assert_matches_full()
        # The record is the new tools' now: the next build has nothing to do.
        self.assertEqual(_quiet(site.run_site, self.root, self.out, changed=True)['rebuilt'], [])

    def test_every_other_kind_of_page(self) -> None:
        for kind, folder in (('people', 'persons/'), ('places', 'places/'), ('sources', 'sources/'),
                             ('events', 'events/'), ('photos', ('photos/', 'galleries/'))):
            self.assertTrue(any(rel.startswith(folder) for rel in site_files(self.out)), kind)
        self.update('people', 'photos', changes=lambda rel: rel.startswith(('persons/', 'photos/', 'galleries/')))
        result = self.changed_build()
        self.assert_targeted(result)
        self.assertEqual({key[:2] for key in self.records(result)}, {'p:'})
        self.assert_matches_full()

    def test_places_and_sources_together_with_an_edit(self) -> None:
        self.update('places', 'sources', 'calendar',
                    changes=lambda rel: rel.startswith(('places/', 'sources/', 'calendar')))
        self.edit(MARRIAGE_1898, 'status: accepted', 'status: rejected')
        self.assert_targeted(self.changed_build())
        self.assert_matches_full()

    def test_an_update_that_changes_no_page_writes_none(self) -> None:
        self.update()
        result = self.changed_build()
        self.assert_targeted(result)
        self.assertEqual(self.records(result), set())
        self.assert_matches_full()

    def test_an_update_of_every_page_is_a_full_build(self) -> None:
        self.update('all', changes=lambda rel: rel.endswith('.html'))
        self.assert_full(self.changed_build())
        self.assert_matches_full()

    def test_a_record_from_before_the_list_is_a_full_build(self) -> None:
        self.update('calendar', changes=lambda rel: rel.startswith('sources/'))
        journal = site_journal.journal_path(self.root, self.out)
        text = journal.read_text(encoding='utf-8')
        self.assertIn(f'"{OLD}-', text)
        journal.write_text(text.replace(OLD, '0' * 16), encoding='utf-8')
        self.assert_full(self.changed_build())
        self.assert_matches_full()

    def test_a_dry_run_says_which_pages_and_why(self) -> None:
        self.update('sources:census')
        found = _quiet(site.run_site, self.root, self.out, changed=True, dry_run=True)
        self.assertEqual(found['kind'], 'quick')
        self.assertEqual({key for key in found['rebuild'] if key[:2] != 'e:'},
                         {f's:{sid}' for sid in self.sources_of('census')})
        self.assertIn('The tools were updated, which changed the pages of census sources.',
                      site._dry_run_lines(found, 'the family site', 'generated/site'))

    def test_one_page_waits_for_the_site(self) -> None:
        self.update('calendar')
        found = _quiet(site.run_site, self.root, self.out, changed=True,
                       only=site_page.Asked(ids=['p-de957bcda1']))
        self.assertEqual(found['status'], 'no-page')
        self.assertIn('the tools have changed since the last build', found['messages'][0])


class TestTheTwoSitesAndTheirCopies(_UpdateCase):
    linked = True

    def test_an_update_on_the_preview(self) -> None:
        self.update('people', changes=lambda rel: rel.startswith('persons/'))
        self.assert_targeted(self.changed_build())
        self.assert_matches_full()

    def test_a_script_a_style_and_a_drawing_reach_the_site_with_no_page_built(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        design = Path(tmp.name) / 'design'
        shutil.copytree(site_css.DESIGN_DIR, design)
        self.patch(site_css, 'DESIGN_DIR', design)
        self.patch(site, '_SYMBOLS_DIR', design / 'symbols')
        used = next((self.out / 'assets' / 'symbols').glob('*.svg')).name
        with open(design / 'styles.css', 'a', encoding='utf-8') as fh:
            fh.write('\n.new { color: red }\n')
        with open(design / 'symbols' / used, 'a', encoding='utf-8') as fh:
            fh.write('<!-- new -->')
        font = next((design / 'fonts').glob('*.woff2'))
        font.rename(font.with_name('renamed.woff2'))
        before = self.file_times()
        result = self.changed_build()
        self.assert_targeted(result)
        self.assertEqual(self.records(result), set())
        self.assertIn('.new', (self.out / 'assets' / 'styles.css').read_text(encoding='utf-8'))
        self.assertIn('<!-- new -->', (self.out / 'assets' / 'symbols' / used).read_text(encoding='utf-8'))
        self.assertFalse((self.out / 'assets' / 'fonts' / font.name).exists())
        self.assertEqual([rel for rel, t in self.file_times().items()
                          if rel.startswith('vendor/') and t != before[rel]], [])
        self.assert_matches_full()


    def test_a_copy_that_fails_takes_nothing_off_the_site(self) -> None:
        before = {rel for rel in site_files(self.out) if rel.startswith(('assets/', 'vendor/'))}

        def no_copy(*_args) -> None:
            raise PermissionError(13, 'in use')
        self.patch(site._SiteBuilder, '_copy_tool_file', no_copy)
        self.update('calendar')
        result = self.changed_build()
        self.assertTrue(any('could not copy' in m for m in result['messages']))
        self.assertEqual(before - set(site_files(self.out)), set())


class TestWhatUpdateToolsSays(_UpdateCase):
    """The lines `fha update-tools` ends with."""

    def setUp(self) -> None:
        super().setUp()
        self.now = f'{NEW}-copies'
        # A copied start still names the folder it was first built in.
        journal = site_journal.journal_path(self.root, self.out)
        head, rest = journal.read_text(encoding='utf-8').split('\n', 1)
        journal.write_text(json.dumps({**json.loads(head), 'out': str(self.out)}) + '\n' + rest,
                           encoding='utf-8')

    def lines(self, **how) -> list[str]:
        return site_updates.next_build_lines(self.root, self.now, **how)

    def test_the_pages_named_or_a_full_build(self) -> None:
        self.update('sources:book')
        self.assertEqual(self.lines(), ['The next site build will rewrite the pages of book sources.'])
        self.assertEqual(self.lines(dry_run=True), [
            'After the update, the next site build would rewrite the pages of book sources.'])
        self.update('all')
        self.assertEqual(self.lines(), [
            'The next site build will be a full one, which writes every page.'])
        self.update()
        self.assertIn('only the scripts', self.lines()[0])

    def test_the_same_tools_change_nothing(self) -> None:
        self.now = site_updates.fingerprint()
        self.assertEqual(self.lines(), [
            'The next site build will be a quick one: nothing in the new tools changes a page.'])

    def test_a_build_that_stopped(self) -> None:
        """It is carried on by the same tools, and starts over with others."""
        journal = site_journal.journal_path(self.root, self.out)
        kept = journal.read_bytes().splitlines(keepends=True)
        journal.write_bytes(b''.join(line for line in kept if not line.startswith(b'{"t":"end"')))
        self.assertIn('a full one', self.lines()[0])
        self.now = site_updates.fingerprint()
        self.assertEqual(self.lines(), [
            'The next site build will carry on with the build that was stopped.'])

    def test_two_folders_of_one_site_are_told_apart(self) -> None:
        self.update('calendar')
        other = self.root / 'generated' / 'for-the-reunion'
        other.mkdir(parents=True)
        head = {'t': 'head', 'mode': 'standalone', 'tools': 'older', 'out': str(other)}
        (self.root / site_journal.JOURNAL_DIR / 'journal-0.jsonl').write_text(
            json.dumps(head) + '\n{"t":"end"}\n', encoding='utf-8')
        self.assertEqual(sorted(self.lines()), sorted([
            f'The next build of the family site in {self.out} will rewrite the calendar.',
            f'The next build of the family site in {other} will be a full one, which writes every page.']))

    def test_two_sites_that_differ_are_named(self) -> None:
        self.update('calendar')
        head = {'t': 'head', 'mode': 'linked', 'tools': 'older', 'out': str(self.out)}
        (self.root / site_journal.JOURNAL_DIR / 'journal-0.jsonl').write_text(
            json.dumps(head) + '\n{"t":"end"}\n', encoding='utf-8')
        self.assertEqual(self.lines(), [
            'The next build of the family site (`fha site`) will rewrite the calendar.',
            'The next build of your private preview (`fha site --linked`) will be a full one, '
            'which writes every page.'])

    def test_no_site_no_line(self) -> None:
        shutil.rmtree(self.root / site_journal.JOURNAL_DIR)
        self.assertEqual(self.lines(), [])

    def test_the_updater_runs_the_new_tools_own_words(self) -> None:
        said = io.StringIO()
        with contextlib.redirect_stdout(said):
            scaffold._say_next_site_build(self.root, ROOT / 'tools' / 'site_updates.py', dry_run=False)
            scaffold._say_next_site_build(self.root, ROOT / 'tools' / 'no-such.py', dry_run=False)
        self.assertEqual(said.getvalue().strip(),
                         'The next site build will be a quick one: nothing in the new tools changes a page.')


if __name__ == '__main__':
    unittest.main()
