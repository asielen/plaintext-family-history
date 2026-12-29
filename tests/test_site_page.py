"""
test_site_page.py - `fha site page`, and a quick build that is stopped
(tools/site_page.py, tools/site_touched.py; TOOLING §12, "Updating one page,
and a stopped quick build").

What these keep true: a page updated on its own shows what a full build would
show, and touches nothing else; the next `fha site` does the rest without
building every page, and the folder then equals a full build; the same after a
quick build stopped at any moment; a file somebody else changed still brings
every page; and a shared folder half way says it is not ready to share.
"""
from __future__ import annotations

import contextlib
import io
import os
import sys
import types
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from site_equivalence import full_build_files, site_files  # noqa: E402
from test_site_changed import (  # noqa: E402
    CENSUS_1880, LODGE_ROSTER, THOMAS as THOMAS_FILE, _ArchiveCase, _person_text, _quiet,
    _source_text, index_mod, site, write_photo_catalog)
import fha  # noqa: E402
import site_changes  # noqa: E402
import site_journal  # noqa: E402
import site_status  # noqa: E402
import site_trace  # noqa: E402
import site_page  # noqa: E402
import site_touched  # noqa: E402
import undo  # noqa: E402

THOMAS = 'p-de957bcda1'
WEDDING = 'e-5h4rq3mh5j'        # his; event pages are always made again
ARTHUR = 'p-scy53nxt2z'
AMY = 'p-c3erm9dtf3'            # living, so the shared site keeps her private
AMOS = 'p-zz11111111'
LETTER = 'sources/other/letter-about-amos_s-zz11111111.md'


class _PageCase(_ArchiveCase):

    def index(self) -> None:
        _quiet(index_mod.update_index, self.root, {}, changed=True)
        if self.photos:
            write_photo_catalog(self.root)

    def page(self, *ids: str, page_only: bool = False, dry_run: bool = False) -> dict:
        self.index()
        return _quiet(site.run_site, self.root, self.out, linked=self.linked, dry_run=dry_run,
                      changed=True, only=site_page.Asked(list(ids), page_only))

    def paged(self, *ids: str, **how) -> dict:
        result = self.page(*ids, **how)
        self.assertEqual(result['status'], 'ok', result['messages'])
        return result

    def refused(self, *ids: str, says: str) -> None:
        before = self.file_times()
        result = self.page(*ids)
        self.assertEqual(result['status'], 'no-page')
        self.assertIn(says, result['messages'][0])
        self.assertEqual(self.file_times(), before)

    def trace_state(self, page: str) -> dict:
        return site_trace.trace(self.root, page, out_dir=self.out)['build']

    @staticmethod
    def rel(key: str) -> str:
        folder = {'p': 'persons', 's': 'sources', 'l': 'places', 'e': 'events'}[key[0]]
        return f'{folder}/{key[2:]}.html'

    def touched(self) -> set[str] | None:
        return site_touched.read(self.root, self.out)

    def catches_up(self) -> dict:
        """The next `fha site` builds only what is out of date, leaves no
        list, and the folder equals a full build."""
        result = self.changed_build()
        self.assert_targeted(result)
        self.assertEqual(self.touched(), set())
        self.assertFalse(list((self.root / site_changes.MANIFEST_DIR).glob('touched-*')))
        self.assertFalse(list((self.root / site_changes.MANIFEST_DIR).glob('*.unfinished')))
        self.assert_matches_full()
        return result

    def add_amos(self) -> None:
        """A parent for Arthur Penrose, with a family name nobody has."""
        self.write(f'people/stubs/quimby__amos_{AMOS}.md', _person_text(AMOS, 'Amos Quimby'))
        self.write(LETTER, _source_text('s-zz11111111', 'A letter about Amos', (
            '- value: Amos was the parent in this letter\n  id: c-zz11111111\n'
            f'  type: relationship\n  subtype: biological\n  persons: [{AMOS}, {ARTHUR}]\n'
            f'  roles:\n    parent: [{AMOS}]\n    child: [{ARTHUR}]\n'
            '  status: accepted\n  confidence: high\n')))


class OnePageTests(_PageCase):

    def test_a_new_person_and_the_pages_that_show_them(self) -> None:
        self.add_amos()
        before = self.file_times()
        result = self.paged(AMOS)
        self.assertLessEqual({f'p:{AMOS}', f'p:{ARTHUR}', 's:s-zz11111111'}, set(result['rebuilt']))
        after = self.file_times()
        moved = {rel for rel in before if after.get(rel) != before[rel]}
        self.assertLess(len(result['rebuilt']), 25)
        self.assertLessEqual({rel for rel in moved if rel.endswith('.html')},
                             {self.rel(key) for key in result['rebuilt']})
        want = full_build_files(site, self.root, self.out, linked=self.linked)
        got = site_files(self.out)
        for key in result['rebuilt']:
            self.assertEqual(got[self.rel(key)], want[self.rel(key)], key)
        self.assertEqual((self.out / site_changes.NOT_READY_FILE).exists(), not self.linked)
        if not self.linked:
            said = (self.out / site_changes.NOT_READY_FILE).read_text(encoding='utf-8')
            self.assertRegex(said, r'Run `fha site --out .*` before')
        self.catches_up()

    def test_the_named_page_only_and_any_new_page_it_links(self) -> None:
        self.add_amos()
        result = self.paged(ARTHUR, page_only=True)
        # The letter names both, and Amos is on Arthur's page. A new fact of
        # Arthur's can make his other record differ.
        self.assertEqual(result['rebuilt'],
                         [f'p:{ARTHUR}', f'p:{AMOS}', 's:s-7xzcj5506r', 's:s-zz11111111'])
        want = full_build_files(site, self.root, self.out, linked=self.linked)
        self.assertEqual((self.out / f'persons/{ARTHUR}.html').read_bytes(),
                         want[f'persons/{ARTHUR}.html'])
        self.catches_up()

    def test_a_retitled_record_reaches_a_life_story_that_links_it(self) -> None:
        """Thomas's life story links a letter that says nothing about him."""
        self.write(LETTER, _source_text('s-zz11111111', 'A letter from the mill', '[]\n'))
        self.edit(THOMAS_FILE, '## Stories', 'See [[s-zz11111111]].\n\n## Stories')
        self.index()
        self.full_build()
        self.assertIn('A letter from the mill', self.shown(f'p:{THOMAS}'))
        self.edit(LETTER, 'A letter from the mill', 'A letter from the sawmill')
        result = self.paged('s-zz11111111')
        self.assertIn(f'p:{THOMAS}', result['rebuilt'])
        self.assertIn('A letter from the sawmill', self.shown(f'p:{THOMAS}'))
        self.catches_up()

    def test_a_record_taken_off_an_event_leaves_its_page(self) -> None:
        self.edit('events/hartley-cole-wedding_e-5h4rq3mh5j.md', '  - "[[s-fa1234567b|Hartley family notes]]"\n', '')
        self.assertIn(f'e:{WEDDING}', self.paged('s-fa1234567b')['rebuilt'])
        want = full_build_files(site, self.root, self.out, linked=self.linked)
        self.assertEqual((self.out / self.rel(f'e:{WEDDING}')).read_bytes(), want[self.rel(f'e:{WEDDING}')])
        self.catches_up()

    def test_a_corrected_record_among_the_related_ones(self) -> None:
        """The notice and the notes of one wedding list each other: the
        notice's page updated alone calls the notes what they are now."""
        notice = 's-ea61339378'
        self.assertIn('s-fa1234567b.html', self.shown(f's:{notice}'))
        self.edit('sources/other/hartley-family-notes_s-fa1234567b.md', 'source_type: other\n', 'source_type: letter\n')
        result = self.paged(notice, page_only=True)
        # And another record of the same people, listed there too.
        self.assertEqual(result['rebuilt'], ['s:s-4f5f215e60', f's:{notice}', 's:s-fa1234567b'])
        want = full_build_files(site, self.root, self.out, linked=self.linked)
        self.assertEqual((self.out / self.rel(f's:{notice}')).read_bytes(), want[self.rel(f's:{notice}')])
        self.catches_up()

    def test_a_renamed_place_beside_a_fact(self) -> None:
        """Margaret's page updated alone has the town's new name beside every
        fact there, though none of her records was edited."""
        margaret = 'p-cd795c61e0'
        self.edit('places/places.yaml', '  name: Fairview\n', '  name: Fairview City\n')
        self.paged(margaret, page_only=True)
        want = full_build_files(site, self.root, self.out, linked=self.linked)
        self.assertEqual((self.out / self.rel(f'p:{margaret}')).read_bytes(), want[self.rel(f'p:{margaret}')])
        self.catches_up()

    def test_a_new_name_in_the_words_of_a_fact(self) -> None:
        """A letter says Arthur worked for Thomas, with a link. Thomas has a
        new name: Arthur's page updated alone says it."""
        self.write(LETTER, _source_text('s-zz11111111', 'A letter from the mill', (
            f'- value: "teamster for [[{THOMAS}]]"\n  id: c-zz11111111\n  type: occupation\n'
            f'  persons: [{ARTHUR}]\n  date: 1901\n  status: accepted\n  confidence: high\n')))
        self.index()
        self.full_build()
        self.edit(THOMAS_FILE, 'name: Thomas Edward Hartley', 'name: Thomas Renamed Hartley')
        self.paged(ARTHUR, page_only=True)
        self.assertIn('Thomas Renamed Hartley', self.shown(f'p:{ARTHUR}'))
        want = full_build_files(site, self.root, self.out, linked=self.linked)
        self.assertEqual((self.out / self.rel(f'p:{ARTHUR}')).read_bytes(), want[self.rel(f'p:{ARTHUR}')])
        self.catches_up()

    def test_a_corrected_fact_on_the_page_alone(self) -> None:
        """Arthur's page is updated alone, after his record was corrected and
        after the record's own page was updated: it shows the new words."""
        def letter(job: str) -> str:
            return _source_text('s-zz11111111', 'A letter from the mill', (
                f'- value: {job}\n  id: c-zz11111111\n  type: occupation\n  persons: [{ARTHUR}]\n'
                '  date: 1901\n  status: accepted\n  confidence: high\n'))
        self.write(LETTER, letter('teamster'))
        self.index()
        self.full_build()
        for job, first in (('blacksmith', False), ('wheelwright', True)):
            self.write(LETTER, letter(job))
            if first:
                self.paged('s-zz11111111', page_only=True)
            result = self.paged(ARTHUR, page_only=True)
            # And his other record, whose fact the correction can make differ.
            self.assertEqual(result['rebuilt'], [f'p:{ARTHUR}', 's:s-7xzcj5506r', 's:s-zz11111111'])
            want = full_build_files(site, self.root, self.out, linked=self.linked)
            self.assertEqual((self.out / f'persons/{ARTHUR}.html').read_bytes(),
                             want[f'persons/{ARTHUR}.html'])
        self.catches_up()

    def shown(self, key: str) -> str:
        return (self.out / self.rel(key)).read_text(encoding='utf-8')

    def test_a_quick_build_that_turns_full_leaves_no_sign_of_a_stop(self) -> None:
        """Its first journal is closed before it is deleted, or Windows would
        keep the file and `fha site trace` would say the build stopped."""
        self.edit(CENSUS_1880, '  date: 1840~\n', '  date: 1830\n')
        with unittest.mock.patch.object(site.site_menu, 'patch_site', return_value=(0, ['x'])):
            self.assert_full(self.changed_build())
        self.assertFalse(site_journal.unfinished_path(self.root, self.out).exists())
        self.assertEqual(self.trace_state(THOMAS)['state'], 'ok')

    def test_an_edit_taken_back_after_the_page_was_updated(self) -> None:
        self.edit(LODGE_ROSTER, 'status: accepted', 'status: rejected')
        self.paged('s-3m7k9n2p4q')
        self.edit(LODGE_ROSTER, 'status: rejected', 'status: accepted')
        self.catches_up()

    def test_two_updates_then_the_rest(self) -> None:
        self.add_amos()
        self.paged('s-zz11111111')
        self.edit(LODGE_ROSTER, 'status: accepted', 'status: rejected')
        self.paged('s-3m7k9n2p4q', page_only=True)
        self.catches_up()

    def test_a_new_page_whose_record_goes_again(self) -> None:
        self.add_amos()
        self.paged(AMOS)
        (self.root / f'people/stubs/quimby__amos_{AMOS}.md').unlink()
        (self.root / LETTER).unlink()
        self.catches_up()
        self.assertFalse((self.out / f'persons/{AMOS}.html').exists())

    def test_with_nothing_changed_the_page_is_made_again_the_same(self) -> None:
        before = site_files(self.out)
        self.assertEqual(self.paged(THOMAS)['rebuilt'], [f'e:{WEDDING}', f'p:{THOMAS}'])
        got = site_files(self.out)
        got.pop(site_changes.NOT_READY_FILE, None)
        self.assertEqual(got, before)
        self.catches_up()

    def test_a_dry_run_names_the_pages_and_writes_nothing(self) -> None:
        self.add_amos()
        before = self.file_times()
        result = self.page(AMOS, dry_run=True)
        self.assertEqual(result['status'], 'dry-run')
        self.assertIn('Amos Quimby', result['lines'][0])
        self.assertEqual(self.file_times(), before)
        self.assertEqual(self.touched(), set())

    def test_a_file_someone_else_changed_brings_every_page(self) -> None:
        self.paged(THOMAS)
        page = self.out / f'persons/{ARTHUR}.html'
        page.write_text(page.read_text(encoding='utf-8') + '<!-- mine -->', encoding='utf-8')
        self.refused(THOMAS, says='not as the last build left it')
        self.assert_full(self.changed_build())
        self.assertFalse(site_journal.touched_path(self.root, self.out).exists())
        self.assert_matches_full()

    def test_a_list_that_cannot_be_read_brings_every_page(self) -> None:
        self.paged(THOMAS)
        site_journal.touched_path(self.root, self.out).write_bytes(b'{not json\n"a"\n')
        self.assertIsNone(self.touched())
        self.assert_full(self.changed_build())
        self.assert_matches_full()

    def test_what_cannot_be_updated_is_refused_and_changes_nothing(self) -> None:
        self.refused('p-zz99999999', says='not in the index')
        site_journal.forget(self.root, self.out)
        self.refused(THOMAS, says='Run `fha site')
        self.full_build()
        staging = site_journal.staging_dir(self.out)
        staging.mkdir()
        (staging / site._SITE_MARKER_NAME).write_text('x', encoding='utf-8')
        self.refused(THOMAS, says='stopped part way')


class OnePageLinkedTests(OnePageTests):
    linked = True

    def test_a_stale_index_asks_for_the_index_and_no_build(self) -> None:
        self.edit(LODGE_ROSTER, 'status: accepted', 'status: rejected')
        result = _quiet(site.run_site, self.root, self.out, linked=True, changed=True,
                        only=site_page.Asked([THOMAS]))
        self.assertEqual(result['status'], 'no-page')
        self.assertIn('Run `fha index`, then the same command again.', result['messages'][0])
        self.assertNotIn('fha site', result['messages'][0])


class PrivateTests(_PageCase):

    def test_a_living_person_has_no_page_to_update(self) -> None:
        self.refused(AMY, says='kept private')

    def test_someone_made_private_meanwhile_waits_as_always(self) -> None:
        self.edit(THOMAS_FILE, 'living: false', 'living: true')
        self.refused(THOMAS, says='kept private')
        self.paged('s-3m7k9n2p4q', page_only=True)
        self.assertTrue((self.out / site_changes.NOT_READY_FILE).is_file())
        result = self.changed_build()
        self.assertFalse((self.out / f'persons/{THOMAS}.html').exists())
        self.assert_privacy_waiting(result, THOMAS)

    def test_the_file_in_the_folder_asks_for_the_full_build_when_one_waits(self) -> None:
        self.edit(THOMAS_FILE, 'living: false', 'living: true')
        result = self.paged(ARTHUR, page_only=True)
        said = (self.out / site_changes.NOT_READY_FILE).read_text(encoding='utf-8')
        self.assertRegex(said, r'Run `fha site --full --out .*` before')
        self.assertRegex(' '.join(result['lines']), r'until `fha site --full --out .*` has run')

    def test_undo_says_the_site_still_shows_what_was_taken_back(self) -> None:
        path = next((self.root / 'people').rglob(f'*_{AMY}.md'))
        rel, old, st = path.relative_to(self.root).as_posix(), path.read_bytes(), path.stat()
        item = types.SimpleNamespace(base=None, rel=rel, path=path)

        def published(build) -> bool:
            self.edit(rel, 'living: true', 'living: false')
            build()
            shown = (self.out / f'persons/{AMY}.html').is_file()
            path.write_bytes(old)
            os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
            return shown
        self.assertFalse(undo._shown_otherwise(self.root, [item]))
        self.assertTrue(published(lambda: self.paged(AMY)))
        self.assertTrue(undo._shown_otherwise(self.root, [item]))
        self.changed_build()
        self.assertFalse((self.out / f'persons/{AMY}.html').exists())
        self.assertFalse(undo._shown_otherwise(self.root, [item]))

        def stopped() -> None:
            self.index()
            with unittest.mock.patch.object(site._SiteBuilder, 'build_index_page',
                                            side_effect=KeyboardInterrupt), \
                    self.assertRaises(KeyboardInterrupt):
                _quiet(site.run_site, self.root, self.out, changed=True)
        self.assertTrue(published(stopped))
        self.assertTrue(undo._shown_otherwise(self.root, [item]))


class StoppedQuickBuildTests(_PageCase):
    """A quick build stopped at each kind of moment."""
    photos = True

    def stop_at(self, name: str, *, after: bool) -> None:
        real = getattr(site._SiteBuilder, name)

        def stop(builder, *args, **kwargs):
            if after:
                real(builder, *args, **kwargs)
            raise KeyboardInterrupt
        self.index()
        with unittest.mock.patch.object(site._SiteBuilder, name, stop), \
                self.assertRaises(KeyboardInterrupt):
            _quiet(site.run_site, self.root, self.out, linked=self.linked, changed=True)

    def test_the_next_build_goes_on_from_there(self) -> None:
        for n, (name, after) in enumerate((
                ('build_source_page', True), ('build_person_page', True), ('build_gallery_pages', True),
                ('build_index_page', False), ('build_search_page', True),
                ('_remove_stale_files', True))):
            with self.subTest(name):
                self.edit(LODGE_ROSTER, *(('status: accepted', 'status: rejected') if n % 2 == 0 else
                                          ('status: rejected', 'status: accepted')))
                if n == 2:
                    self.add_amos()
                if n == 5:
                    (self.root / f'people/stubs/quimby__amos_{AMOS}.md').unlink()
                    (self.root / LETTER).unlink()
                self.stop_at(name, after=after)
                self.assertEqual((self.out / site_changes.NOT_READY_FILE).exists(), not self.linked)
                if n == 3:      # taken back before the next build
                    self.edit(LODGE_ROSTER, 'status: accepted', 'status: rejected')
                    self.catches_up()
                    self.edit(LODGE_ROSTER, 'status: rejected', 'status: accepted')
                self.catches_up()
                self.assertFalse((self.out / site_changes.NOT_READY_FILE).exists() and not self.pending())

    def test_a_page_then_a_stopped_build_then_the_rest(self) -> None:
        self.add_amos()
        self.paged(AMOS)
        self.stop_at('build_index_page', after=True)
        self.paged(ARTHUR)
        self.catches_up()

    def test_trace_knows_a_page_updated_on_its_own_from_a_stopped_build(self) -> None:
        roster = 'sources/s-3m7k9n2p4q.html'
        self.assertEqual(self.trace_state(roster)['state'], 'ok')
        self.edit(LODGE_ROSTER, 'status: accepted', 'status: rejected')
        self.assertEqual(self.trace_state(roster)['state'], 'stale')
        self.paged('s-3m7k9n2p4q')
        got = self.trace_state(roster)
        self.assertEqual(got['state'], 'updated')
        self.assertIn('updated on its own after the last whole build', got['words'])
        self.assertIn('wait for `fha site' + (' --linked' if self.linked else ''), got['words'])
        self.edit(LODGE_ROSTER, 'status: rejected', 'status: accepted')
        self.assertEqual(self.trace_state(roster)['state'], 'stale')
        self.stop_at('build_index_page', after=False)
        self.assertEqual(self.trace_state(roster)['state'], 'unfinished')
        self.full_build()
        self.assertEqual(self.trace_state(roster)['state'], 'ok')

    def test_every_file_a_quick_build_changes_is_on_its_list(self) -> None:
        listed: set[str] = set()
        real = site_touched.Touched.done

        def done(touched) -> None:
            listed.update(touched.names)
            real(touched)
        self.add_amos()
        for edit in (lambda: self.edit(LODGE_ROSTER, 'status: accepted', 'status: rejected'),
                     lambda: self.edit('notes/home.md', '\n', '\n\nMore words.\n'),
                     lambda: (self.root / LETTER).unlink()):
            edit()
            before = site_changes.scan_outputs(self.out)
            listed.clear()
            with unittest.mock.patch.object(site_touched.Touched, 'done', done):
                self.assert_targeted(self.changed_build())
            now = site_changes.scan_outputs(self.out)
            changed = {rel for rel in before.keys() | now.keys() if before.get(rel) != now.get(rel)}
            self.assertTrue(changed)
            self.assertLessEqual(changed, listed)


class StoppedQuickBuildLinkedTests(StoppedQuickBuildTests):
    linked = True


class CommandTests(_PageCase):

    def run_it(self, *args: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = fha.main(['site', 'page', *args, '--root', str(self.root)])
        return code, out.getvalue(), err.getvalue()

    def test_the_command(self) -> None:
        self.index()
        code, out, _err = self.run_it(THOMAS.upper(), '--out', str(self.out))
        self.assertIn(code, (0, 1))
        self.assertIn('Rebuilt 2 pages: Thomas Edward Hartley; Hartley-Cole wedding', out)
        self.assertRegex(out, r'Run `fha site --out .*` when you are done')

    def status(self) -> str:
        return ' '.join(' '.join(site_status.status_lines(
            site_status.read_status(self.root), now=0)).split())

    def test_the_status_and_the_words_after_an_update(self) -> None:
        self.index()
        code, _out, _err = self.run_site_command('--quiet')
        self.assertIn(code, (0, 1))
        code, out, err = self.run_it(ARTHUR, '--page-only')
        self.assertIn('The shared folder is marked NOT READY TO SHARE until then.', out)
        # Progress names only what it does.
        self.assertIn('Person pages: 0 of 1', err)
        for other in ('Source pages', 'Place and family pages', 'Lists, charts', '%', 'estimating'):
            self.assertNotIn(other, err)
        said = self.status()
        self.assertIn('Done. Family site: 1 page updated', said)
        self.assertIn('Run `fha site` when you are done', said)
        self.assertIn('NOT READY TO SHARE', said)
        self.assertNotIn('Nothing needs you', said)

    def run_site_command(self, *args: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = fha.main(['site', *args, '--root', str(self.root)])
        return code, out.getvalue(), err.getvalue()

    def test_a_refusal_is_no_crash_and_names_the_right_command(self) -> None:
        self.index()
        self.run_site_command('--quiet')
        status = self.root / site_status.STATUS_FILE
        before = status.read_bytes()
        for args, says in (((AMY,), 'kept private'),
                           ((THOMAS, '--linked'), 'Run `fha site --linked` to build'),
                           ((THOMAS, '--out', 'generated/other'),
                            'Run `fha site --out generated/other` to build'),
                           ((THOMAS, '--linked', '--out', 'generated/site'), 'Leave out `--linked`')):
            code, out, err = self.run_it(*args)
            self.assertEqual((code, out), (3, ''))
            self.assertIn(says, err)
            self.assertNotIn('because of an error', err)
            self.assertNotIn('to build again', err)
            self.assertEqual(status.read_bytes(), before)
        _code, out, err = self.run_it(THOMAS, '--both')
        self.assertIn('Run `fha site --both` when you are done', out)
        self.assertIn('Run `fha site --both` to build', err)
        self.assertIn('pages updated', self.status())

    def test_an_unreadable_css_folder_is_no_crash(self) -> None:
        import site_css
        self.index()
        self.run_site_command('--quiet')
        status = self.root / site_status.STATUS_FILE
        before = status.read_bytes()
        with unittest.mock.patch.object(site_css, 'css_names', side_effect=site_css.CssFolderError(
                13, 'denied', 'css')):
            code, _out, err = self.run_site_command('--full')
        self.assertEqual(code, 3)
        self.assertNotIn('because of an error', err)
        self.assertEqual(status.read_bytes(), before)

    def test_stopped_part_way_it_names_the_whole_command(self) -> None:
        self.index()
        self.run_site_command('--quiet')
        # The class the command itself uses: another test may have loaded the module again.
        with unittest.mock.patch.object(fha._load_site_module()._SiteBuilder, 'build_person_page',
                                        side_effect=KeyboardInterrupt):
            with contextlib.suppress(KeyboardInterrupt, SystemExit):
                self.run_it(ARTHUR, '--page-only')
        self.assertIn(f'Run `fha site page {ARTHUR} --page-only` to build again', self.status())

    def test_what_makes_no_sense_is_said(self) -> None:
        for args, says in (((), 'Say which page'), (('thomas',), 'is not the ID'),
                           ((THOMAS, '--full'), '--full means nothing'),
                           ((THOMAS, '--both', '--linked'), '--linked')):
            code, out, err = self.run_it(*args)
            self.assertNotEqual(code, 0)
            self.assertEqual(out, '')
            self.assertIn(says, err)


if __name__ == '__main__':
    unittest.main()
