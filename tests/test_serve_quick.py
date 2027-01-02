"""
test_serve_quick.py - the workbench draws only the pages a change touches.

After a saved change `fha serve` copies the pages on show into its other
folder and runs the quick build there (`serve._build_snapshot_pages`,
tools/site_changes.py). Two things are checked, neither with a clock:

  - the folder it ends with holds the same files, byte for byte, as a full
    build of the same archive (`_QuickCase.assert_like_a_full_build`), after
    each kind of change the workbench's own pages show, after a handful of
    random mixes, and after a rebuild stopped half way;
  - how many record pages it drew: a few, and no more of them on an archive
    several times as large.

Run:
    py -3.14 -m pytest tests/test_serve_quick.py -q
"""

from __future__ import annotations

import contextlib
import io
import os
import random
import re
import shutil
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import _lib  # noqa: E402
import confirm as confirm_mod  # noqa: E402
import index as index_mod  # noqa: E402
import person as person_mod  # noqa: E402
import serve  # noqa: E402
import site_changes  # noqa: E402
import site_journal  # noqa: E402
from site_equivalence import site_differences, site_files  # noqa: E402
from test_site_changed import write_photo_catalog  # noqa: E402

THOMAS = 'p-de957bcda1'
FAIRVIEW = 'l-7c1a9f4e22'
# Two people no tie and no record joins to Thomas or to each other.
CAESAR, SUSAN = 'p-3kq9v8x2m1', 'p-s5a8g87at3'
OBITUARY = 'sources/newspaper/fairview-gazette-hartley-obituary-1948_s-vme3hhkdm1.md'


def _quiet(fn, *args, **kwargs):
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return fn(*args, **kwargs)


class _Stopped(BaseException):
    """The machine went off in the middle of a build."""


class _QuickCase(unittest.TestCase):
    """An archive, its workbench, and every page built once."""
    photos = False

    def make_archive(self) -> None:
        shutil.copytree(ROOT / 'example-archive', self.root,
                        ignore=shutil.ignore_patterns('generated', '.cache'))

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / 'archive'
        self.make_archive()
        _quiet(index_mod.build_index, self.root, {})
        if self.photos:
            self.scan_photos()
        self.new_session()
        self.build()

    def new_session(self) -> None:
        self.state = serve.ServeState(self.root, _lib.load_fha_yaml(self.root), 8765)

    def scan_photos(self, **changes) -> None:
        """The photo catalog as `fha photoindex` would leave it now."""
        write_photo_catalog(self.root, later=0, **changes)
        now = time.time()
        os.utime(self.root / '.cache' / 'photos.sqlite', (now, now))

    # - changes -

    def save(self, verb: str, **args) -> None:
        _status, payload = _quiet(serve.run_api_run, self.state, verb, args, False)
        self.assertTrue(payload['ok'], payload['messages'])

    def edit(self, rel: str, change) -> None:
        path = self.root / rel
        old = path.read_text(encoding='utf-8')
        new = change(old)
        self.assertNotEqual(new, old, rel)
        path.write_text(new, encoding='utf-8', newline='\n')
        now = time.time_ns()
        os.utime(path, ns=(now, now))

    def rows(self, sql: str) -> list[tuple]:
        conn = sqlite3.connect(self.root / '.cache' / 'index.sqlite')
        try:
            return conn.execute(sql).fetchall()
        finally:
            conn.close()

    # - builds -

    def build(self) -> dict:
        """Ask for a page, as the browser does. Keeps the build's result in
        `self.result` and the record pages it drew in `self.drawn`."""
        self.state._mtime_memo = None
        self.drawn: list[str] = []
        self.result = None
        builder = self.state.site_mod._SiteBuilder
        real_run = self.state.site_mod.run_site
        patches = []
        for name in ('build_source_page', 'build_person_page', 'build_place_page',
                     'build_event_page'):
            def counted(b, rid, _real=getattr(builder, name)):
                self.drawn.append(rid)
                return _real(b, rid)
            patches.append(mock.patch.object(builder, name, counted))

        def run(*args, **kwargs):
            self.result = real_run(*args, **kwargs)
            return self.result
        patches.append(mock.patch.object(self.state.site_mod, 'run_site', run))
        with contextlib.ExitStack() as stack:
            for p in patches:
                stack.enter_context(p)
            answer = _quiet(serve.ensure_snapshot, self.state, 300)
        self.assertTrue(answer is None or answer.ok, answer and answer.messages)
        self.assertFalse(serve.snapshot_is_stale(self.state))
        return self.result

    def pages(self) -> dict[str, bytes]:
        files = site_files(self.state.snapshot_dir)
        for name in serve._FOLDER_NOTES:
            files.pop(name, None)
        return files

    def assert_quick(self) -> None:
        self.assertIsNotNone(self.result['rebuilt'], self.result['notes'])

    def assert_full(self, why: str) -> None:
        self.assertIsNone(self.result['rebuilt'])
        self.assertTrue(any(why in note for note in self.result['notes']), self.result['notes'])

    def assert_like_a_full_build(self, msg: str = '') -> dict[str, bytes]:
        full = self.root / '.cache' / 'serve' / 'full'
        shutil.rmtree(full, ignore_errors=True)
        result = _quiet(self.state.site_mod.run_site, self.root, full, linked=True, workbench=True)
        self.assertEqual(result['status'], 'ok', result['messages'])
        want = site_files(full)
        shutil.rmtree(full)
        site_changes.forget_build(self.root, full)
        self.assertEqual(site_differences(self.pages(), want), [], msg)
        return want

    def changed(self, msg: str = '') -> dict[str, bytes]:
        """Build, quickly, and compare."""
        self.build()
        self.assert_quick()
        return self.assert_like_a_full_build(msg)


class OneChangeTests(_QuickCase):
    """What the workbench's own pages show, and the family site's do not."""

    def test_an_accepted_claim(self):
        cid = self.rows("SELECT id FROM claims WHERE status = 'suggested' ORDER BY id")[0][0]
        every = len(self.pages())
        before = site_changes.scan_outputs(self.state.snapshot_dir)
        self.save('claim.review', claim_id=cid, status='accepted')
        self.changed()
        self.assertLess(len(self.drawn), every / 3)
        # A page that comes out the same keeps its time.
        after = site_changes.scan_outputs(self.state.snapshot_dir)
        self.assertGreater(sum(after.get(rel) == sig for rel, sig in before.items()), every / 2)

    def test_a_guessed_child_and_the_guess_taken_back(self):
        self.save('person.add_family', person_id=THOMAS, relation_type='child', name='Otis Hartley',
                  sex='M', force=True)
        self.changed('added')
        otis = self.rows("SELECT id FROM persons WHERE name = 'Otis Hartley'")[0][0]
        self.save('person.add_family', person_id=otis, relation_type='child', name='Hilda Hartley',
                  sex='F', force=True)
        self.changed('a grandchild')
        hilda = self.rows("SELECT id FROM persons WHERE name = 'Hilda Hartley'")[0][0]
        # Thomas is tied to Hilda by two guesses and no record.
        _quiet(person_mod.run_rename, self.root, THOMAS, 'Abel Edward Hartley')
        self.changed('the grandfather renamed')
        _quiet(person_mod.run_unrelate, self.root, hilda, otis)
        self.changed('taken back')

    def test_a_family_name_gained_on_other_peoples_pages(self):
        # A page's trail names the family's page: spelling and address both
        # depend on everyone who carries the name.
        self.save('person.new', name='Jan Kowalska', sex='F', force=True)
        self.changed('alone')
        self.save('person.new', name='Adam Kowalski', sex='M', force=True)
        jan = self.rows("SELECT id FROM persons WHERE name = 'Jan Kowalska'")[0][0]
        self.build()
        self.assertIn(jan, self.drawn)
        self.assert_quick()
        self.assert_like_a_full_build('joined')

    def test_nothing_found_draws_the_page_of_the_person_searched_for(self):
        self.save('confirm.search', person_id=THOMAS, repository='FamilySearch', terms='x',
                  result='nil')
        self.changed()
        people = [rid for rid in self.drawn if rid.startswith('p-')]
        self.assertEqual(people, [THOMAS])

    def test_a_question_names_a_person_who_is_renamed(self):
        self.edit('notes/questions.md', lambda t: t.rstrip('\n') + (
            f'\n\n## Q: Where did he farm?\n- origin: human\n- status: open\n- refs: [{THOMAS}]\n'
            f'- context: ask [[{CAESAR}]]\n'))
        self.changed('asked')
        # His question log shows it; no relative's page and no record's does.
        self.assertEqual([i for i in self.drawn if i[:2] != 'e-'], [THOMAS])
        _quiet(person_mod.run_rename, self.root, CAESAR, 'Dwight')
        self.changed('renamed')
        self.assertIn(THOMAS, self.drawn)

    def test_a_record_that_moves_onto_and_off_the_related_lists(self):
        # Two records at one farm in the same years name each other; nothing
        # waits for a full build here, unlike on the family site.
        claim = ('- value: worked the farm\n  id: {}\n  type: residence\n  persons: [{}]\n'
                 '  date: {}\n  place: l-n97978c2y1\n  status: accepted\n  reviewed: 2026-06-12\n'
                 '  confidence: high\n\n')
        paths = [self.rows(f"SELECT path FROM sources WHERE id = '{sid}'")[0][0]
                 for sid in ('s-vme3hhkdm1', 's-nm377ye4ty')]
        for path, pid, cid in zip(paths, (CAESAR, SUSAN), ('c-aaaaaaaaaa', 'c-bbbbbbbbbb')):
            self.edit(path, lambda t, p=pid, c=cid: t.replace(
                '```yaml\n', '```yaml\n' + claim.format(c, p, 1890), 1))
        self.changed('near')
        for year, what in ((1790, 'far'), (1892, 'near again')):
            self.edit(paths[0], lambda t, y=year: re.sub(r'date: \d+', f'date: {y}', t, count=1))
            self.changed(what)
            self.assertIn('s-nm377ye4ty', self.drawn)
        # A claim looked at and left open still looks for others near it.
        self.edit(paths[1], lambda t: t.replace('status: accepted', 'status: suggested', 1))
        self.changed('hers left open')
        self.edit(paths[0], lambda t: re.sub(r'date: \d+', 'date: 1790', t, count=1))
        self.changed('far once more')
        self.edit(paths[0], lambda t: re.sub(r'date: \d+', 'date: 1891', t, count=1))
        self.changed('near an open claim')
        self.assertEqual(_lib.pending_rebuild_read(_lib.pending_rebuild_path(
            self.root, site_changes.log_target(self.state.snapshot_dir)))[1], [])

    def test_people_merged_and_records_deleted(self):
        _quiet(confirm_mod.run_confirm_merge, self.root, person_merged='p-83e768cacb',
               into='p-c4b26bb4bc', reason='one woman')
        self.changed('merged')
        (self.root / OBITUARY).unlink()
        self.changed('a source deleted')
        path = self.rows("SELECT path FROM persons WHERE name = 'Edwin Pryor'")[0][0]
        (self.root / path).unlink()
        self.changed('a person deleted')

    def test_two_people_gone_from_the_line_to_the_home_person(self):
        # The people behind them lose their number in the family tree, however
        # many generations away.
        parents = ('p-4d5e6f7g8h', 'p-5e6f7g8h9j')
        for (path,) in self.rows(f'SELECT path FROM persons WHERE id IN {parents}'):
            (self.root / path).unlink()
        self.changed()

    def test_a_family_tie_set_aside_and_accepted_again(self):
        every = len(self.rows('SELECT id FROM persons'))
        for status in ('disputed', 'accepted'):
            self.save('claim.review', claim_id='c-77a0c5e218', status=status)
            self.changed(status)
            self.assertLess(sum(rid.startswith('p-') for rid in self.drawn), every)

    def test_a_place_and_the_home_page(self):
        self.save('place.note', place_id=FAIRVIEW, text='The mill burned down.')
        self.save('home.edit', text='# Home\n\nWelcome back.\n')
        self.changed()

    def test_a_place_moved_out_of_its_town(self):
        # The town it was in no longer counts its people and records.
        self.edit('places/places.yaml', lambda t: re.sub(
            r'(  name: 88 Elm St\n(?:  .*\n)*?)  within: .*\n', r'\1', t, count=1))
        self.save('claim.new', source_id='s-vme3hhkdm1', claim_type='residence', value='at home',
                  date='1890', persons=[CAESAR], status='accepted', place='l-n97978c2y1')
        self.changed()
        self.edit('places/places.yaml', lambda t: t.replace(
            '  name: 88 Elm St\n', '  name: 88 Elm St\n  within: l-7c1a9f4e22\n', 1))
        self.changed('back in it')
        self.edit('places/places.yaml', lambda t: t.replace(
            '  name: 88 Elm St\n  within: l-7c1a9f4e22\n', '  name: 88 Elm St\n', 1))
        self.changed('and out again')

    def test_a_setting_builds_every_page(self):
        self.edit('fha.yaml', lambda t: t + '\nsite:\n  archive_name: The Hartleys\n')
        self.build()
        self.assert_full('the settings changed, or the photo scan could not be compared with the last one')
        self.assert_like_a_full_build()

    def test_a_new_year_builds_every_page(self):
        # The completeness ring counts who is old enough from the year.
        self.save('home.edit', text='# Home\n\nHappy new year.\n')
        with mock.patch.object(self.state.site_mod, '_today', lambda: '2199-01-01'):
            self.build()
        self.assert_full('a new year has begun')

    def test_a_page_that_fails_does_not_mark_the_pages_after_it(self):
        # Its source numbers used to go on to the event and place pages.
        builder = self.state.site_mod._SiteBuilder
        real = builder._person_family_groups

        def fails(b, pid, page_dir):
            if pid == CAESAR:
                raise KeyError('made to fail')
            return real(b, pid, page_dir)
        with mock.patch.object(builder, '_person_family_groups', fails):
            self.save('person.note', person_id=CAESAR, section='research', text='Look again.')
            self.changed('failing')
            self.assertEqual([s['key'] for s in self.result['skipped']], [f'p:{CAESAR}'])
            self.assertEqual([rid for rid in self.drawn if rid.startswith('p-')], [CAESAR])
        self.save('home.edit', text='# Home\n\nHe is back.\n')
        self.changed('built again')
        self.assertIn(CAESAR, self.drawn)


class PhotoTests(_QuickCase):
    """Any edit of a person's record puts the photo catalog out of date, and
    a full build then shows no photos from it until `fha photoindex`."""
    photos = True

    def test_the_catalog_goes_out_of_date_and_comes_back(self):
        self.assertIn('photos.html', self.pages())
        everyone = len(self.drawn)
        self.save('person.note', person_id=CAESAR, section='research', text='Look.')
        self.assertNotIn('photos.html', self.changed('out of date'))
        self.assertLess(len(self.drawn), everyone)
        self.save('person.note', person_id=CAESAR, section='research', text='Again.')
        self.changed('still out of date')
        self.scan_photos()
        self.assertIn('photos.html', self.changed('scanned again'))
        # A photo of someone who had none, whose page was kept both times.
        self.save('person.note', person_id=CAESAR, section='research', text='And again.')
        self.changed('out of date before the photo')
        shutil.copy(self.root / 'photos' / 'bradford-home-1954.jpg', self.root / 'photos' / 'susan.jpg')
        self.scan_photos(extra_files={'photos/susan.jpg': [f'RELATED: {SUSAN}']})
        self.assertIn(b'section-photos', self.changed('her photo')[f'persons/{SUSAN}.html'])
        # And round again, from pages that were kept both times.
        self.save('person.note', person_id=CAESAR, section='research', text='Once more.')
        self.changed('out of date again')

    def test_a_photo_added(self):
        shutil.copy(self.root / 'photos' / 'bradford-home-1954.jpg', self.root / 'photos' / 'new.jpg')
        self.scan_photos(extra_files={'photos/new.jpg': [f'RELATED: {THOMAS}']})
        self.assertIn(f'persons/{THOMAS}.html', self.changed('a photo of him'))


class StoppedAndOverlappingTests(_QuickCase):

    def stop_half_way(self, after: int) -> None:
        builder = self.state.site_mod._SiteBuilder
        real, left = builder._build_unit, [after]

        def unit(b, *args, **kwargs):
            left[0] -= 1
            if left[0] < 0:
                raise _Stopped
            return real(b, *args, **kwargs)
        with mock.patch.object(builder, '_build_unit', unit), self.assertRaises(_Stopped):
            _quiet(serve._build_once, self.state)

    def test_a_rebuild_stopped_half_way_costs_nothing(self):
        shown, before = self.state.snapshot_dir, self.pages()
        self.save('claim.review', claim_id=self.rows('SELECT id FROM claims ORDER BY id')[0][0],
                  status='disputed')
        self.stop_half_way(60)
        self.assertEqual((self.state.snapshot_dir, self.pages()), (shown, before))
        self.new_session()                    # the machine is on again
        self.assertTrue(serve._pages_on_show(self.state))
        self.changed()

    def test_a_save_while_it_works_out_what_to_draw(self):
        # Half in the plan and half out, it could leave a page behind; so the
        # build begins again, quick, before it writes anything.
        real, calls = site_changes.plan_changed_build, []
        cid = self.rows('SELECT id FROM claims ORDER BY id')[0][0]
        self.save('home.edit', text='# Home\n\nOne.\n')

        def plan(*args, **kwargs):
            found = real(*args, **kwargs)
            calls.append(1)
            if len(calls) == 1:
                self.save('claim.review', claim_id=cid, status='disputed')
            return found
        answers, run = [], self.state.site_mod.run_site

        def noted(*args, **kwargs):
            answers.append(run(*args, **kwargs))
            return answers[-1]
        with mock.patch.object(site_changes, 'plan_changed_build', plan), \
                mock.patch.object(self.state.site_mod, 'run_site', noted):
            self.build()
        self.assertEqual([a['status'] for a in answers], ['records-moving', 'ok'])
        self.assert_quick()
        self.assert_like_a_full_build()

    def test_a_fact_put_right_while_the_pages_are_drawn(self):
        # Saved for the wrong man, then corrected, with his page drawn in
        # between: it must not keep the fact, now or after a later save.
        cid = 'c-m000000009'
        builder, steps = self.state.site_mod._SiteBuilder, []
        real = builder.build_person_page

        def drawn(b, pid):
            if not steps:
                steps.append('saved')
                self.save('claim.new', source_id='s-vme3hhkdm1', claim_type='occupation',
                          value='lighthouse keeper', date='1880', persons=[CAESAR],
                          status='accepted', claim_id=cid)
            real(b, pid)
            if pid == CAESAR and len(steps) == 1:
                steps.append('corrected')
                self.save('claim.review', claim_id=cid, status='accepted', persons=[SUSAN])
        self.save('person.note', person_id=CAESAR, section='research', text='Look.')
        with mock.patch.object(builder, 'build_person_page', drawn):
            self.build()
        self.assertEqual(steps, ['saved', 'corrected'])
        pages = self.assert_like_a_full_build('corrected')
        self.assertNotIn(b'lighthouse keeper', pages[f'persons/{CAESAR}.html'])
        self.assertIn(b'lighthouse keeper', pages[f'persons/{SUSAN}.html'])

    def test_an_index_that_has_not_caught_up_with_a_save(self):
        # The record is on disk and its index update is still running: the
        # build begins again and leaves the folder as it was.
        out = self.state.snapshot_dir
        before = self.pages()
        self.edit(OBITUARY, lambda t: re.sub(r'(?m)^title: .*', 'title: Hartley notice', t))
        run = self.state.site_mod.run_site
        self.assertEqual(_quiet(run, self.root, out, linked=True, workbench=True,
                                changed=True)['status'], 'records-moving')
        self.assertEqual(self.pages(), before)

    def test_a_record_dated_in_the_future(self):
        # A computer whose clock was wrong: the record, and its folder, stay
        # newer than every build of the pages.
        self.edit(OBITUARY, lambda t: re.sub(r'(?m)^title: .*', 'title: Hartley notice', t))
        path = self.root / OBITUARY
        later = time.time() + 7 * 86400
        for p in (path, path.parent):
            os.utime(p, (later, later))
        with self.counting_builds() as statuses:
            self.build()
            self.assertEqual(statuses, ['ok'])
            self.assert_quick()
            self.assertIsNone(_quiet(serve.ensure_snapshot, self.state, 300))   # the next page
            self.edit(OBITUARY, lambda t: t.replace('Hartley notice', 'Hartley obituary'))
            os.utime(path, (later, later + 1))
            self.changed('changed again, and dated in the future again')

    def test_records_that_never_settle_build_every_page_after_three_attempts(self):
        self.save('home.edit', text='# Home\n\nOne.\n')
        with mock.patch.object(site_changes, 'records_moved', lambda *_args: True), \
                self.counting_builds() as statuses:
            self.build()
        self.assertEqual(statuses, ['records-moving'] * 3 + ['ok'])
        self.assertIsNone(self.result['rebuilt'])
        self.assert_like_a_full_build()

    @contextlib.contextmanager
    def counting_builds(self):
        """The status of every build asked for meanwhile, abandoned ones too."""
        statuses, run = [], self.state.site_mod.run_site

        def noted(*args, **kwargs):
            result = run(*args, **kwargs)
            if args[1] != self.root / '.cache' / 'serve' / 'full':
                statuses.append(result['status'])
            return result
        with mock.patch.object(self.state.site_mod, 'run_site', noted):
            yield statuses

    def test_a_stop_just_after_the_switch_leaves_pages_to_start_from(self):
        self.save('home.edit', text='# Home\n\nOne.\n')
        real = serve._switch_to

        def stopped(*args):
            real(*args)
            raise _Stopped
        with mock.patch.object(serve, '_switch_to', stopped), self.assertRaises(_Stopped):
            _quiet(serve._build_once, self.state)
        self.new_session()
        self.assertTrue(serve._pages_on_show(self.state))
        self.changed()

    def test_pages_another_workbench_built_are_not_this_ones(self):
        # Two workbenches open on one archive, both ending in this folder.
        self.assertFalse(serve.snapshot_is_stale(self.state))
        marker = self.state.marker.read_text(encoding='utf-8')
        other = serve.ServeState(self.root, self.state.fha_config, 8766).session_id
        self.state.marker.write_text(marker.replace(self.state.session_id, other), encoding='utf-8')
        built = self.state.marker.stat().st_mtime
        os.utime(self.state.marker, (built + 60, built + 60))
        self.assertTrue(serve.snapshot_is_stale(self.state))

    def test_a_copy_that_fails_builds_every_page(self):
        self.save('home.edit', text='# Home\n\nOne.\n')
        with mock.patch.object(site_journal, 'copy_site', side_effect=PermissionError('in use')):
            self.build()
        self.assertIsNone(self.result['rebuilt'])
        self.assert_like_a_full_build()

    def test_a_page_changed_by_hand_builds_every_page(self):
        (self.state.snapshot_dir / 'people.html').write_text('mine', encoding='utf-8')
        self.save('home.edit', text='# Home\n\nOne.\n')
        self.build()
        self.assert_full('the site folder is not as the last build left it')
        self.assert_like_a_full_build()


class CopySiteTests(unittest.TestCase):

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.src, self.dest = self.root / 'a', self.root / 'b'
        for name, text in (('index.html', 'home'), ('persons/one.html', 'one'), ('.built', 'x')):
            path = self.src / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding='utf-8')
        record = site_journal.journal_path(self.root, self.src)
        record.parent.mkdir(parents=True)
        record.write_text('record', encoding='utf-8')
        self.copied = []
        self.real = shutil.copy2

    def copy(self) -> None:
        self.copied.clear()

        def copy2(src, dest):
            self.copied.append(Path(src).name)
            return self.real(src, dest)
        with mock.patch.object(shutil, 'copy2', copy2):
            site_journal.copy_site(self.root, self.src, self.dest, ('.built',))

    def test_only_the_files_that_differ_are_copied(self):
        self.copy()
        self.assertEqual(site_changes.scan_outputs(self.dest).keys(), {'index.html', 'persons/one.html'})
        (self.dest / 'old.html').write_text('gone from the other', encoding='utf-8')
        (self.src / 'index.html').write_text('home again', encoding='utf-8')
        self.copy()
        record = site_journal.journal_path(self.root, self.src).name
        self.assertEqual(self.copied, ['index.html', record])
        self.assertEqual((self.dest / 'index.html').read_text(encoding='utf-8'), 'home again')
        self.assertFalse((self.dest / 'old.html').exists())

    def test_a_file_in_use_is_tried_again_and_a_failed_copy_leaves_no_record(self):
        # Windows refuses to replace a file while a browser has it open.
        self.copy()
        (self.src / 'index.html').write_text('home again', encoding='utf-8')
        tries = []

        def busy(src, dest):
            tries.append(src)
            if len(tries) < 3:
                raise PermissionError(13, 'in use')
            return self.real(src, dest)
        with mock.patch.object(shutil, 'copy2', busy), mock.patch.object(time, 'sleep'):
            site_journal.copy_site(self.root, self.src, self.dest, ('.built',))
        self.assertEqual((self.dest / 'index.html').read_text(encoding='utf-8'), 'home again')
        (self.src / 'index.html').write_text('and again', encoding='utf-8')
        with mock.patch.object(shutil, 'copy2', side_effect=PermissionError(13, 'in use')), \
                mock.patch.object(time, 'sleep'), self.assertRaises(PermissionError):
            site_journal.copy_site(self.root, self.src, self.dest, ('.built',))
        self.assertFalse(site_journal.journal_path(self.root, self.dest).exists())


class RandomMixTests(_QuickCase):
    """A handful of random mixes, one after another on one archive, each
    compared with a full build. `FHA_RANDOM_MIXES=100` runs more."""
    photos = True

    def one_change(self, pick: random.Random) -> str:
        person = lambda: pick.choice(self.rows(      # noqa: E731
            'SELECT id, path FROM persons WHERE merged_into IS NULL ORDER BY id'))
        claim = pick.choice(self.rows('SELECT id FROM claims ORDER BY id'))[0]
        source, source_path = pick.choice(self.rows('SELECT id, path FROM sources ORDER BY id'))
        place = pick.choice(self.rows('SELECT id FROM places ORDER BY id'))[0]
        kind = pick.choice(['review', 'review', 'review', 'date', 'rename', 'new', 'guess', 'note',
                            'merge', 'delete person', 'delete source', 'source note', 'place',
                            'search', 'scan'])

        def try_save(verb: str, **args) -> None:       # a refusal changes nothing
            _quiet(serve.run_api_run, self.state, verb, args, False)
        if kind == 'review':
            try_save('claim.review', claim_id=claim,
                     status=pick.choice(['accepted', 'disputed', 'rejected', 'suggested']))
        elif kind == 'date':
            try_save('claim.review', claim_id=claim, status='accepted',
                     date=str(pick.randint(1840, 1950)))
        elif kind == 'rename':
            _quiet(person_mod.run_rename, self.root, person()[0],
                   'Abel ' + pick.choice(['Hartley', 'Webb', 'Kowalski']))
        elif kind == 'new':
            try_save('person.new', name='Hilda ' + pick.choice(['Zimmer', 'Kowalska']), sex='F',
                     force=True)
        elif kind == 'guess':
            try_save('person.relate', person_id=person()[0], target_id=person()[0], reciprocal=True,
                     relation_type=pick.choice(['parent', 'child', 'spouse', 'sibling']))
        elif kind == 'note':
            try_save('person.note', person_id=person()[0], section='research',
                     text=f'Ask [[{person()[0]}]] about [[{source}]].')
        elif kind == 'merge':
            _quiet(confirm_mod.run_confirm_merge, self.root, person_merged=person()[0],
                   into=person()[0], reason='the same man')
        elif kind == 'delete person':
            (self.root / person()[1]).unlink(missing_ok=True)
        elif kind == 'delete source':
            (self.root / source_path).unlink(missing_ok=True)
        elif kind == 'source note':
            try_save('source.note', source_id=source, text='Read it again.')
        elif kind == 'place':
            self.edit('places/places.yaml', lambda t: re.sub(
                r'(?m)^  name: .*', lambda m: f'  name: Town {pick.randint(1, 9999)}', t, count=1))
            try_save('place.note', place_id=place, text='Seen from the road.')
        elif kind == 'search':
            try_save('confirm.search', person_id=person()[0], repository='FamilySearch', terms='x',
                     result='nil')
        else:
            _quiet(index_mod.update_index, self.root, {}, changed=True)
            self.scan_photos()
        return kind

    def test_random_mixes_match_a_full_build(self):
        pick = random.Random(20261224)
        for n in range(int(os.environ.get('FHA_RANDOM_MIXES', 8))):
            mix = [self.one_change(pick) for _ in range(pick.choice([1, 1, 2, 3]))]
            self.build()
            self.assert_like_a_full_build(f'mix {n}: {mix}')


class PagesDrawnTests(_QuickCase):
    """Counted, never timed: the record pages drawn after one saved change,
    on a small archive and on one five times as large."""
    families = 4

    def make_archive(self) -> None:
        for folder in ('people/stubs', 'sources/census', 'places', 'notes', 'photos', 'documents'):
            (self.root / folder).mkdir(parents=True)
        (self.root / 'fha.yaml').write_text(f'root_person: {self.pid(0, 0)}\n', encoding='utf-8')
        (self.root / 'places' / 'places.yaml').write_text(''.join(
            f'- id: l-{f:010d}\n  name: Farm {f}\n  kind: farm\n' for f in range(self.families)),
            encoding='utf-8')
        for f in range(self.families):
            for i, name in enumerate(('Thomas', 'Margaret', 'Calvin')):
                (self.root / 'people' / 'stubs' / f'{name.lower()}_{self.pid(f, i)}.md').write_text(
                    f'---\nid: {self.pid(f, i)}\nname: {name} Hartley\nsex: {"MFM"[i]}\n'
                    f'living: false\ntier: stub\n---\n\n# {name} Hartley\n', encoding='utf-8')
            for i in range(6):
                sid = f's-{f * 10 + i:010d}'
                (self.root / 'sources' / 'census' / f'census_{sid}.md').write_text(
                    f'---\nid: {sid}\ntitle: Census {f}-{i}\nsource_type: census\n'
                    f"source_date: '{1850 + i * 10}'\n---\n\n## Claims\n```yaml\n"
                    f'- value: on the farm\n  id: c-{f * 10 + i:010d}\n  type: residence\n'
                    f'  persons: [{self.pid(f, i % 3)}]\n  date: {1850 + i * 10}\n'
                    f'  place: l-{f:010d}\n  status: {"suggested" if i == 5 else "accepted"}\n'
                    '  confidence: high\n```\n', encoding='utf-8')

    @staticmethod
    def pid(family: int, who: int) -> str:
        return f'p-{family * 10 + who:010d}'

    def drawn_after(self, verb: str, **args) -> int:
        self.save(verb, **args)
        self.build()
        self.assert_quick()
        return len(self.drawn)

    def counts(self) -> tuple[int, list[int]]:
        every = len(self.drawn)
        return every, [
            self.drawn_after('claim.review', claim_id='c-0000000005', status='accepted'),
            self.drawn_after('source.note', source_id='s-0000000002', text='Read it again.'),
            self.drawn_after('person.note', person_id=self.pid(0, 0), section='research', text='Ask.'),
            self.drawn_after('confirm.search', person_id=self.pid(0, 0), repository='FamilySearch',
                             terms='x', result='nil')]

    def test_no_more_pages_on_an_archive_five_times_as_large(self):
        every, small = self.counts()
        self.assertEqual(every, 10 * 4)           # 3 people, 6 records and a farm each
        self.assertLessEqual(max(small), 10)
        self.assertEqual(small[-1], 1)
        shutil.rmtree(self.root)
        with mock.patch.object(type(self), 'families', 20):
            _QuickCase.setUp(self)
            every_large, large = self.counts()
        self.assertEqual(every_large, 10 * 20)
        self.assertEqual(large, small)

    def test_a_tie_far_away_changes_what_a_chart_calls_someone(self):
        # A line of twelve, parent to child, each tie from its own record.
        # Another record names the first and the last, and their tie is
        # broken and mended in the middle.
        line = [self.pid(f, i) for f in range(4) for i in range(3)]
        for n, (parent, child) in enumerate(zip(line, line[1:])):
            self.child_of(n, child, parent)
        self.edit('sources/census/census_s-0000000034.md', lambda t: re.sub(
            r'persons: .*', f'persons: [{line[0]}, {line[-1]}]', t))
        self.changed('the line')
        for status in ('disputed', 'accepted'):
            self.save('claim.review', claim_id='c-9000000005', status=status)
            self.changed(status)
            self.assertIn(line[-1], self.drawn)
        # The tie stays and only its kind changes: the wording follows.
        self.edit('sources/census/tie_s-9000000005.md',
                  lambda t: t.replace('subtype: biological', 'subtype: step'))
        self.changed('a stepchild')
        self.assertIn(line[-1], self.drawn)

    def child_of(self, n: int, child: str, parent: str) -> None:
        (self.root / 'sources' / 'census' / f'tie_s-90000000{n:02d}.md').write_text(
            f'---\nid: s-90000000{n:02d}\ntitle: Tie {n}\nsource_type: other\n---\n\n'
            f'## Claims\n```yaml\n- value: child\n  id: c-90000000{n:02d}\n'
            f'  type: relationship\n  subtype: biological\n  persons: [{child}, {parent}]\n'
            f'  roles:\n    child: [{child}]\n    parent: [{parent}]\n  status: accepted\n'
            '  reviewed: 2026-06-12\n  confidence: high\n```\n', encoding='utf-8')

    def test_a_grandfather_merged_into_another_record_and_renamed(self):
        # His ties still name the old code; no record names him and the child.
        child, father, old, kept = [self.pid(f, i) for f, i in ((0, 2), (1, 1), (2, 0), (3, 0))]
        self.child_of(0, child, father)
        self.child_of(1, father, old)
        self.edit(f'people/stubs/thomas_{old}.md',
                  lambda t: t.replace('living:', f'merged_into: {kept}\nliving:'))
        self.changed('merged')
        _quiet(person_mod.run_rename, self.root, kept, 'Abel Webb')
        self.assertIn(b'Abel Webb', self.changed('renamed')[f'persons/{child}.html'])
        # The record merged away keeps a page of its own, with his facts.
        self.edit('places/places.yaml', lambda t: t.replace('name: Farm 2\n', 'name: Harbury\n'))
        self.assertIn(b'Harbury', self.changed('his farm renamed')[f'persons/{old}.html'])
        self.save('claim.review', claim_id='c-9000000001', status='disputed')
        self.changed('his tie set aside')

    def test_a_place_of_another_kind_changes_how_long_people_lived_elsewhere(self):
        # Thomas is on Farm 0 in 1850 and 1880 and on Farm 1 in between.
        self.edit('sources/census/census_s-0000000011.md', lambda t: t.replace(
            f'persons: [{self.pid(1, 1)}]', f'persons: [{self.pid(1, 1)}, {self.pid(0, 0)}]'))
        self.edit('places/places.yaml', lambda t: re.sub(
            r'(name: Farm 0\n)', r'\1  within: l-9000000000\n', t) + (
            '- id: l-9000000000\n  name: Town\n  kind: town\n'
            '  hierarchy: Town, Breton County, Kansas, USA\n'))
        self.changed('he moved')
        for kind in ('address', 'town', 'cemetery', 'farm'):
            self.edit('places/places.yaml', lambda t, k=kind: re.sub(
                r'(name: Farm 1\n  kind: ).*', lambda m: m[1] + k, t))
            self.changed(kind)

    def test_a_name_put_right_while_every_page_is_drawn_again(self):
        # The second pass reads the index anew, and its record of itself with
        # it: a name wrong for that moment is put right by the next build.
        self.edit('places/places.yaml', lambda t: t.replace(
            '  name: Farm 0\n', '  name: Farm 0\n  within: l-0000000001\n', 1))
        self.changed('a farm in a larger place')
        self.save('place.set', place_id='l-0000000000', lat='40.1', lon='-91.2')
        builder, passes = self.state.site_mod._SiteBuilder, []
        real = builder.prepare

        def name_it(old: str, new: str) -> None:
            self.edit('places/places.yaml', lambda t: t.replace(f'name: {old}\n', f'name: {new}\n'))
            _quiet(index_mod.update_index, self.root, {}, changed=True)

        def prepare(b):
            passes.append(1)
            if len(passes) == 2:
                name_it('Farm 1', 'Wrong')
            real(b)
            if len(passes) == 2:
                name_it('Wrong', 'Farm 1')
        with mock.patch.object(builder, 'prepare', prepare):
            self.build()
        self.assertGreater(len(passes), 2)
        self.assert_like_a_full_build()

    def test_the_first_place_on_the_map_builds_every_page(self):
        # The map comes with it, and every page may link one: found out only
        # once the pages are drawn, so they are all drawn in a second pass.
        self.edit('places/places.yaml', lambda t: t.replace(
            '  name: Farm 0\n', '  name: Farm 0\n  within: l-0000000001\n', 1))
        self.changed('a farm in a larger place')
        self.save('place.set', place_id='l-0000000000', lat='40.1', lon='-91.2')
        self.build()
        self.assert_full('Built every page: the menu or the photo pages changed.')
        self.assertIn('map.html', self.pages())
        self.assert_like_a_full_build()


if __name__ == '__main__':
    unittest.main()
