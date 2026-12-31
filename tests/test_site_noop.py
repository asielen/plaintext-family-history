"""
test_site_noop.py - `fha site` with nothing changed stops at once (#746, 3e;
tools/site_noop.py; TOOLING §12, "Quick builds").

What the owner gains: a plain `fha site` run when nothing has changed since
the last build answers in seconds with one line, "Nothing has changed since
the last build on ...; the site is up to date.", and leaves the folder, its
journal, its pending-rebuild log and its "not ready to share" file exactly as
they were.

What these protect: the stop is taken only when every part of the key is as
the last finished build left it. A change to any one part (the last build's
record, the tools and libraries, fha.yaml, a record file, the index, the
photo catalog, the owner's style sheets, a file outside the records, the
site folder itself, the day, ffmpeg, the pending-rebuild log) makes the
build carry on as today's quick build, never a full one by itself, and the
folder then equals a full build. A build that stopped or skipped a page
leaves no key. With `--both`, each site checks itself.
"""

from __future__ import annotations

import contextlib
import datetime
import io
import json
import os
import shutil
import sys
import tempfile
import time
import types
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import _lib  # noqa: E402
import index as index_mod  # noqa: E402
import site_changes  # noqa: E402
import site_css  # noqa: E402
import site_journal  # noqa: E402
import site_noop  # noqa: E402
import site_status  # noqa: E402
from fha import _load_site_module  # noqa: E402
from site_equivalence import site_differences, site_files, full_build_files  # noqa: E402
from test_site_both import _BothCase  # noqa: E402
from test_site_changed import (THOMAS, _ArchiveCase, _quiet, _touch_later,  # noqa: E402
                               write_photo_catalog)

site = _load_site_module()

UP_TO_DATE = 'Nothing has changed since the last build on '


def _tomorrow() -> str:
    return (datetime.date.today() + datetime.timedelta(days=1)).isoformat()


class _NoopCase(_ArchiveCase):
    """A copy of example-archive, with its photo catalog up to date, and one
    full build and its key."""

    photos = True

    def quick(self, **kw) -> dict:
        result = _quiet(site.run_site, self.root, self.out, linked=self.linked, changed=True, **kw)
        self.assertEqual(result['status'], 'ok', result['messages'])
        return result

    def folder_state(self) -> dict:
        """Every file in the folder with its bytes and time, the journal, the
        pending-rebuild log and the key."""
        state = {rel: (data, os.stat(self.out / rel).st_mtime_ns)
                 for rel, data in site_files(self.out).items()}
        state['.fha-site'] = (self.out / '.fha-site').read_bytes()
        for path in (site_journal.journal_path(self.root, self.out),
                     _lib.pending_rebuild_path(self.root, site_changes.log_target(self.out)),
                     site_journal.key_path(self.root, self.out)):
            state[str(path)] = site_journal.file_sig(path)
        return state

    def assert_stops(self, result: dict | None = None) -> dict:
        """A quick build now stops at once and writes nothing."""
        before = self.folder_state()
        result = result or self.quick()
        self.assertTrue(result.get('up_to_date'), result.get('notes'))
        self.assertTrue(result['up_to_date'].startswith(UP_TO_DATE), result['up_to_date'])
        self.assertEqual(result['rebuilt'], [])
        self.assertEqual(self.folder_state(), before, 'a quick build with nothing to do wrote')
        return result

    def assert_carries_on(self, **kw) -> dict:
        """A quick build now builds (as a quick build when it can), and the
        folder then equals a full build; the build after it stops again."""
        result = self.quick(**kw)
        self.assertFalse(result.get('up_to_date'), 'said up to date after a change')
        self.assert_matches_full()
        return result

    def reindex(self, *changed: str) -> None:
        """Catch the index up after an edit, as every write command does.
        Then the key is given the index as it is now, and every part of the
        archive's state but `changed`, so only those parts differ."""
        _quiet(index_mod.update_index, self.root, {}, changed=True)
        now = json.loads(json.dumps(site_noop.start_state(
            self.root, self.out, mode='linked' if self.linked else 'standalone',
            today=site._today(), inputs=site_changes.scan_inputs(self.root))))
        key = self.key()
        for part in ('config', 'inputs', 'index', 'index_wal'):
            if part not in changed:
                key[part] = now[part]
        site_journal.key_path(self.root, self.out).write_text(json.dumps(key), encoding='utf-8')

    def key(self) -> dict:
        return json.loads(site_journal.key_path(self.root, self.out).read_text(encoding='utf-8'))


class StopsWhenNothingChangedTests(_NoopCase):

    def test_nothing_changed_stops_and_leaves_every_byte_and_time(self):
        self.assertTrue(site_journal.key_path(self.root, self.out).is_file(),
                        'a finished full build keeps its key')
        result = self.assert_stops()
        self.assertEqual(result['notes'], [result['up_to_date']])
        self.assertGreater(result['pages'], 0)
        self.assert_stops()

    def test_the_line_names_the_day_of_the_last_build(self):
        result = self.assert_stops()
        today = datetime.date.today()
        self.assertIn(f'{today.day} {today:%B %Y}', result['up_to_date'])
        self.assertTrue(result['up_to_date'].endswith('; the site is up to date.'))

    def test_a_quick_build_after_an_edit_keeps_a_key_and_the_next_stops(self):
        self.edit(THOMAS, '# Thomas Edward Hartley\n', '# Thomas Edward Hartley\n\nHe kept bees.\n')
        result = self.changed_build()
        self.assertTrue(result['rebuilt'])
        self.assert_stops()

    def test_full_fresh_and_dry_run_never_stop_at_once(self):
        result = _quiet(site.run_site, self.root, self.out, linked=self.linked)
        self.assertIsNone(result['rebuilt'])
        self.assertFalse(result.get('up_to_date'))
        result = _quiet(site.run_site, self.root, self.out, changed=True, fresh=True)
        self.assertFalse(result.get('up_to_date'))
        result = _quiet(site.run_site, self.root, self.out, changed=True, dry_run=True)
        self.assertEqual(result['status'], 'dry-run')
        self.assertTrue(site_journal.key_path(self.root, self.out).is_file(),
                        'a dry run changes nothing, the key included')
        self.assert_stops()

    def test_a_background_build_always_builds(self):
        result = self.quick(early_exit=False)
        self.assertFalse(result.get('up_to_date'))
        self.assertEqual([k for k in result['rebuilt'] if not k.startswith('e:')], [])


class EachPartOfTheKeyTests(_NoopCase):
    """A change to any one part of the key: the quick build carries on."""

    def test_1_a_stopped_build_leaves_no_key(self):
        self.edit(THOMAS, '# Thomas Edward Hartley\n', '# Thomas Edward Hartley\n\nHe kept bees.\n')
        _quiet(index_mod.update_index, self.root, {}, changed=True)
        write_photo_catalog(self.root)      # a person edit makes the catalog out of date

        class Stop(site_status._Quiet):
            def attach(self, builder):
                builder.timings.listener = self
                builder.status = self

            def check_stop(self):
                raise site_status.BuildStopRequested('stopped on request')
        with self.assertRaises(KeyboardInterrupt):
            _quiet(site.run_site, self.root, self.out, changed=True, status=Stop())
        self.assertFalse(site_journal.key_path(self.root, self.out).exists())
        self.assert_carries_on()
        self.assert_stops()

    def test_1_a_build_with_a_page_it_could_not_build_leaves_no_key(self):
        self.edit(THOMAS, '# Thomas Edward Hartley\n', '# Thomas Edward Hartley\n\nHe kept bees.\n')
        _quiet(index_mod.update_index, self.root, {}, changed=True)
        real = site._SiteBuilder.build_person_page

        def fails(builder, pid):
            if pid == 'p-de957bcda1':
                raise RuntimeError('cannot read his record')
            return real(builder, pid)
        with unittest.mock.patch.object(site._SiteBuilder, 'build_person_page', fails):
            result = self.quick()
        self.assertTrue(result['skipped'])
        self.assertFalse(site_journal.key_path(self.root, self.out).exists())
        result = self.quick()
        self.assertFalse(result.get('up_to_date'))
        self.assertIn('p:p-de957bcda1', result['rebuilt'])

    def test_1_another_mode_into_the_same_folder(self):
        result = _quiet(site.run_site, self.root, self.out, linked=True, changed=True)
        self.assertFalse(result.get('up_to_date'))
        self.assertEqual(site_differences(site_files(self.out),
                                          full_build_files(site, self.root, self.out, linked=True)),
                         [])

    def test_1_a_key_of_another_folder(self):
        key = self.key()
        key['out'] = key['out'] + '-elsewhere'
        site_journal.key_path(self.root, self.out).write_text(json.dumps(key), encoding='utf-8')
        self.assert_carries_on()

    def test_1_a_waiting_staging_folder(self):
        staging = site_journal.staging_dir(self.out)
        staging.mkdir()
        result = self.quick()
        self.assertFalse(result.get('up_to_date'))
        self.assertFalse(staging.exists())

    def test_2_other_tools(self):
        with unittest.mock.patch.object(site_changes, 'site_tools_fingerprint', lambda: 'other'):
            result = self.quick()
            self.assertFalse(result.get('up_to_date'))
            self.assertIsNone(result['rebuilt'], 'other tools: every page')
            self.assert_matches_full()
            self.assert_stops()

    def test_2_another_library_version(self):
        real = site_noop.library_versions

        def newer():
            return {**real(), 'Jinja2': '99.0'}
        with unittest.mock.patch.object(site_noop, 'library_versions', newer):
            self.assert_carries_on()
            self.assert_stops()

    def test_3_fha_yaml_touched(self):
        _touch_later(self.root / 'fha.yaml')
        self.reindex('config')
        self.assert_carries_on()

    def test_4_a_record_file_touched(self):
        _touch_later(self.root / THOMAS)
        self.reindex('inputs')
        # A touched person record makes the catalog out of date; a quick
        # build would then keep the last build's photo pages, which a full
        # build on that catalog leaves out. The rescan changes nothing but
        # the catalog's time.
        write_photo_catalog(self.root)
        self.assert_carries_on()

    def test_4_a_note_added(self):
        self.write('notes/research/a-new-note.md', '# A note\n\nNothing yet.\n')
        self.reindex('inputs')
        self.assert_carries_on()

    def test_5_the_index_written_again(self):
        _touch_later(self.root / '.cache' / 'index.sqlite')
        self.assert_carries_on()
        self.assert_stops()

    def test_7_a_style_sheet_that_could_not_be_copied_is_copied_by_the_next_build(self):
        """A colour change whose copy failed (a window held the file open)
        is never "up to date": the next plain `fha site` copies it."""
        design = Path(self._tmp.name) / 'design'
        shutil.copytree(site_css.DESIGN_DIR, design)
        with unittest.mock.patch.object(site_css, 'DESIGN_DIR', design):
            (design / 'custom.css').write_text('body { color: #123456; }\n', encoding='utf-8')

            def held_open(*_a, **_k):
                raise PermissionError(13, 'The file is in use', 'custom.css')
            with unittest.mock.patch.object(site_css, 'copy_css', held_open):
                built = self.quick()
            self.assertTrue(any('style sheet' in m for m in built['messages']), built['messages'])
            self.assertFalse(site_journal.key_path(self.root, self.out).exists())
            result = self.quick()
            self.assertFalse(result.get('up_to_date'))
            self.assertEqual((self.out / 'assets' / 'custom.css').read_bytes(),
                             (design / 'custom.css').read_bytes())
            self.assert_matches_full()
            self.assert_stops()

    def test_7_custom_css_and_extra_sheets(self):
        design = Path(self._tmp.name) / 'design'
        shutil.copytree(site_css.DESIGN_DIR, design)
        with unittest.mock.patch.object(site_css, 'DESIGN_DIR', design):
            self.assert_stops()
            (design / 'custom.css').write_text('body { color: #123456; }\n', encoding='utf-8')
            self.assert_carries_on()
            self.assert_stops()
            (design / 'css').mkdir(exist_ok=True)
            (design / 'css' / 'extra.css').write_text('h1 { color: red; }\n', encoding='utf-8')
            self.assert_carries_on()
            self.assert_stops()
            (design / 'css' / 'extra.css').write_text('h1 { color: blue; }\n', encoding='utf-8')
            self.assert_carries_on()

    def test_8_a_file_outside_the_records_touched(self):
        outside = [Path(p) for p, sig in self.key()['external'].items()
                   if sig is not None and Path(p).is_file()]
        self.assertTrue(outside, 'the example site reads files outside the records')
        _touch_later(outside[0])
        self.assert_carries_on()
        self.assert_stops()

    def test_8_a_photo_name_walk_finds_something_new(self):
        key = self.key()
        key['photo_names'] = {'nobody-has-this-name.jpg': [['somewhere/nobody.jpg'], []]}
        site_journal.key_path(self.root, self.out).write_text(json.dumps(key), encoding='utf-8')
        self.assertFalse(self.quick().get('up_to_date'))

    def test_9_a_page_edited_by_hand(self):
        page = self.out / 'persons' / 'p-de957bcda1.html'
        page.write_bytes(page.read_bytes().replace(b'Hartley', b'Hartly', 1))
        self.assert_carries_on()
        self.assert_stops()

    def test_9_a_page_deleted_or_added_by_hand(self):
        (self.out / 'persons' / 'p-de957bcda1.html').unlink()
        self.assert_carries_on()
        (self.out / 'stray.html').write_text('<p>mine</p>', encoding='utf-8')
        result = self.quick()
        self.assertFalse(result.get('up_to_date'))

    def test_10_another_day(self):
        with unittest.mock.patch.object(site, '_today', _tomorrow):
            self.assert_carries_on()
            self.assert_stops()

    def test_10_a_new_year_reaches_the_statistics_page(self):
        """"How long they lived" shows a half-century once everyone born in it
        would be 90, so the page changes on a 1 January with no record edited."""
        yaml = self.root / 'fha.yaml'
        yaml.write_text(yaml.read_text(encoding='utf-8').replace(
            'site:\n', 'site:\n  statistics: true\n', 1), encoding='utf-8')

        def lived() -> str:
            page = (self.out / 'statistics.html').read_text(encoding='utf-8')
            return page.split('id="how-long-they-lived"')[1].split('</section>')[0]
        with unittest.mock.patch.object(site, '_today', lambda: '2038-12-31'):
            _quiet(index_mod.update_index, self.root, {}, changed=True)
            _quiet(site.run_site, self.root, self.out, linked=self.linked)
            self.assertNotIn('Born 1900 to 1949', lived())
            self.assert_stops()
        with unittest.mock.patch.object(site, '_today', lambda: '2039-01-01'):
            result = self.quick()
            self.assertFalse(result.get('up_to_date'))
            self.assertIsNotNone(result['rebuilt'], 'a quick build, not a full one')
            self.assertIn('Born 1900 to 1949', lived())

    def test_11_ffmpeg_found_or_lost(self):
        found = types.SimpleNamespace(which=lambda name: f'C:/tools/{name}.exe')
        with unittest.mock.patch.object(site_noop, 'shutil', found):
            self.assertFalse(self.quick().get('up_to_date'))

    def test_12_the_pending_rebuild_log_changed(self):
        _lib.pending_rebuild_add(self.root, site_changes.log_target(self.out),
                                 [('p-de957bcda1', 'related')],
                                 header={'out': str(self.out), 'mode': 'standalone'})
        self.assertFalse(self.quick().get('up_to_date'))

    def test_an_unreadable_key_is_not_up_to_date(self):
        site_journal.key_path(self.root, self.out).write_text('{not json', encoding='utf-8')
        self.assert_carries_on()


class PhotoCatalogTests(_NoopCase):

    def test_6_a_rescan_that_found_nothing_new_still_stops(self):
        write_photo_catalog(self.root, later=20_000)
        self.assert_stops()

    def test_6_a_changed_caption_carries_on(self):
        write_photo_catalog(self.root, captions={'calvin-hartley-garden.jpg': 'In the garden'},
                            later=20_000)
        result = self.quick()
        self.assertFalse(result.get('up_to_date'))

    def test_6_a_build_with_an_out_of_date_catalog_keeps_no_key(self):
        """A new photo makes the catalog out of date: the site is built
        without its photo section and says so. That is never "up to date":
        the next build builds again and warns again, until `fha photoindex`."""
        shutil.copy2(self.root / 'photos' / 'calvin-hartley-garden.jpg',
                     self.root / 'photos' / 'zz-new.jpg')
        _touch_later(self.root / 'photos' / 'zz-new.jpg')
        result = self.quick(early_exit=False)
        self.assertTrue(any('photo catalog' in m for m in result['messages']), result['messages'])
        self.assertFalse(site_journal.key_path(self.root, self.out).exists())
        result = self.quick()
        self.assertFalse(result.get('up_to_date'))
        self.assertTrue(any('photo catalog' in m for m in result['messages']), result['messages'])

    def test_6_a_photo_catalog_out_of_date_at_the_build_is_not_trusted_after_a_rescan(self):
        shutil.copy2(self.root / 'photos' / 'calvin-hartley-garden.jpg',
                     self.root / 'photos' / 'zz-new.jpg')
        _touch_later(self.root / 'photos' / 'zz-new.jpg')
        self.quick(early_exit=False)
        (self.root / 'photos' / 'zz-new.jpg').unlink()
        write_photo_catalog(self.root, later=20_000)    # nothing new found
        self.assertFalse(self.quick().get('up_to_date'))


class WarningsTests(_NoopCase):

    def test_the_last_builds_warnings_are_said_again_word_for_word(self):
        warning = ('WARNING: a photograph of someone still living may be in it; look through '
                   'the pictures yourself before you share this site.')
        real = site._SiteBuilder.prepare

        def prepare(builder):
            real(builder)
            builder.messages.append(warning)
        with unittest.mock.patch.object(site._SiteBuilder, 'prepare', prepare):
            built = self.quick(early_exit=False)
        self.assertIn(warning, built['messages'])
        result = self.assert_stops()
        self.assertEqual(result['messages'], [warning])
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = site._standalone_main(['--root', str(self.root), '--out', str(self.out),
                                          '--no-wait', '--quiet'])
        self.assertEqual(code, _lib.EXIT_WARNINGS)
        self.assertIn(UP_TO_DATE, out.getvalue())
        self.assertIn(warning, err.getvalue())


class BrokenPictureTests(_NoopCase):
    """A photo file that is damaged for good used to make every build try it
    again, fail, and keep no key, so `fha site` with nothing changed never
    stopped at once (#746). Once the same file has failed the same way twice,
    the build keeps its key and the next one stops at once and names the
    file again; a repaired file is noticed."""

    PHOTO = 'photos/calvin-hartley-garden.jpg'

    def _set_photo(self, data: bytes) -> None:
        path = self.root / self.PHOTO
        path.write_bytes(data)
        then = time.time() - 3600     # settled, as an original nobody is editing
        os.utime(path, (then, then))
        write_photo_catalog(self.root, later=20_000)

    def _named(self, result: dict) -> list[str]:
        return [m for m in result['messages']
                if 'could not make the web copy of' in m and 'calvin-hartley-garden.jpg' in m]

    def test_a_picture_that_keeps_failing_the_same_way_lets_the_next_build_stop(self):
        good = (self.root / self.PHOTO).read_bytes()
        self._set_photo(b'\xff\xd8 this is not a whole jpeg')
        first = _quiet(site.run_site, self.root, self.out, linked=self.linked)
        self.assertEqual(first['status'], 'ok', first['messages'])
        self.assertEqual(len(self._named(first)), 1, first['messages'])
        self.assertFalse(site_journal.key_path(self.root, self.out).exists(),
                         'a new failure keeps no key: the next build tries it again')
        second = _quiet(site.run_site, self.root, self.out, linked=self.linked)
        self.assertEqual(self._named(second), self._named(first))
        self.assertTrue(site_journal.key_path(self.root, self.out).is_file(),
                        'the same failure again keeps the key')
        stopped = self.assert_stops()
        self.assertEqual(self._named(stopped), self._named(first))

        self._set_photo(good)
        repaired = self.quick()
        self.assertFalse(repaired.get('up_to_date'), 'a repaired photo was not noticed')
        self.assertEqual(self._named(repaired), [])
        self.assert_stops()

    def test_quick_builds_that_keep_its_pages_still_name_the_damaged_photo(self):
        # A quick build makes no pictures and keeps the pages that show the
        # damaged photo as they were. It must still say which file is
        # damaged, and so must the no-change build after it. The census
        # scan, without its small copy on the Sources list, shows only on
        # its record page, which a quick build keeps.
        no_thumbs = unittest.mock.patch.object(site._SiteBuilder, '_record_thumb',
                                               lambda builder, sid, page_dir: None)
        no_thumbs.start()
        self.addCleanup(no_thumbs.stop)
        scan =self.root / ('documents/census/1850-census-easton-hartley-household_s-7k2m9q4w1e/'
                            '1850-census-easton-hartley-household_s-7k2m9q4w1e.jpg')
        scan.write_bytes(b'\xff\xd8 this is not a whole jpeg')
        then = time.time() - 3600
        os.utime(scan, (then, then))
        first = _quiet(site.run_site, self.root, self.out, linked=self.linked)
        named = [m for m in first['messages']
                 if 'could not make the web copy of' in m and scan.name in m]
        self.assertEqual(len(named), 1, first['messages'])
        for _ in range(2):
            again = self.quick(early_exit=False)
            self.assertIsNotNone(again['rebuilt'], 'not a quick build')
            self.assertFalse([k for k in again['rebuilt'] if k.startswith('s:')], 'its page was rebuilt')
            self.assertEqual([m for m in again['messages'] if m in named], named, again['messages'])
        _quiet(site.run_site, self.root, self.out, linked=self.linked)   # known now: keeps the key
        stopped = self.assert_stops()
        self.assertEqual([m for m in stopped['messages'] if m in named], named)

    def test_running_out_of_memory_twice_is_not_taken_for_a_damaged_photo(self):
        # Too little free memory, or a file held open by another program,
        # passes. Two builds in a row that meet it must not leave every
        # later build saying "up to date" and asking him to repair a good
        # photo.
        self._set_photo((self.root / self.PHOTO).read_bytes())
        real = site._picture_made

        def out_of_memory(src, *a, **kw):
            if Path(src).name == 'calvin-hartley-garden.jpg':
                raise MemoryError
            return real(src, *a, **kw)
        with unittest.mock.patch.object(site, '_picture_made', out_of_memory), \
                unittest.mock.patch.object(site, '_auto_picture_workers', lambda: 1):
            for _ in range(2):
                built = _quiet(site.run_site, self.root, self.out, linked=self.linked)
                self.assertEqual(built['status'], 'ok', built['messages'])
                named = self._named(built)
                self.assertEqual(len(named), 1, built['messages'])
                self.assertIn('Close other programs and build again', named[0])
        self.assertFalse(site_journal.key_path(self.root, self.out).exists(),
                         'a passing trouble kept the key')

    def test_a_photo_pillow_reads_as_a_bad_value_twice_keeps_the_key(self):
        # A damaged file can make Pillow raise ValueError (a tile outside
        # the picture) on every build. The second time is known, so the next
        # `fha site` with nothing changed stops at once.
        self._set_photo((self.root / self.PHOTO).read_bytes())
        real = site._picture_made

        def bad_tile(src, *a, **kw):
            if Path(src).name == 'calvin-hartley-garden.jpg':
                raise ValueError('tile cannot extend outside image')
            return real(src, *a, **kw)
        with unittest.mock.patch.object(site, '_picture_made', bad_tile), \
                unittest.mock.patch.object(site, '_auto_picture_workers', lambda: 1):
            first = _quiet(site.run_site, self.root, self.out, linked=self.linked)
            self.assertEqual(len(self._named(first)), 1, first['messages'])
            self.assertFalse(site_journal.key_path(self.root, self.out).exists())
            second = _quiet(site.run_site, self.root, self.out, linked=self.linked)
            self.assertIn('until the file is repaired or replaced', self._named(second)[0])
        self.assertTrue(site_journal.key_path(self.root, self.out).is_file(),
                        'the same fault of the file again keeps the key')


class NotReadyTests(_NoopCase):

    def test_the_not_ready_file_stays_and_its_line_is_said_again(self):
        _touch_later(self.root / 'fha.yaml')
        self.reindex('config', 'inputs', 'index', 'index_wal')
        result = self.quick()
        self.assertFalse(result.get('up_to_date'))
        marker = self.out / site_changes.NOT_READY_FILE
        self.assertTrue(marker.is_file())
        result = self.assert_stops()
        self.assertTrue(marker.is_file())
        self.assertIn(site_changes.PRIVACY_WAITING, result['notes'])
        self.assertTrue(any(reason == 'privacy' for _e, reason in self.pending()))

    def test_the_command_line_prints_the_one_line_and_what_to_run(self):
        _touch_later(self.root / 'fha.yaml')
        self.reindex('config', 'inputs', 'index', 'index_wal')
        self.quick()
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = site._standalone_main(['--root', str(self.root), '--out', str(self.out),
                                          '--no-wait', '--quiet'])
        self.assertIn(code, (_lib.EXIT_CLEAN, _lib.EXIT_WARNINGS))
        self.assertIn(UP_TO_DATE, out.getvalue())
        self.assertNotIn('Site built', out.getvalue())
        self.assertIn('run `fha site --full` before sharing', err.getvalue())

    def test_a_background_build_on_the_command_line_builds(self):
        out = io.StringIO()
        with unittest.mock.patch.dict(os.environ, {'FHA_SITE_BACKGROUND_CHILD': '1'}), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            site._standalone_main(['--root', str(self.root), '--out', str(self.out),
                                   '--no-wait', '--quiet'])
        self.assertIn('Site built', out.getvalue())
        self.assertNotIn(UP_TO_DATE, out.getvalue())


class BothSitesTests(_BothCase):
    photos = True

    def test_each_site_checks_itself(self):
        self.both()
        out = self.both(changed=True)
        for part in (out['shared'], out['linked']):
            self.assertTrue(part.get('up_to_date'), part['notes'])
        self.assertIn('the shareable site', out['shared']['up_to_date'])
        self.assertIn('your private preview', out['linked']['up_to_date'])
        # A page of the preview edited by hand: the family site still stops,
        # the preview builds, and each equals its site built alone.
        page = self.linked_out / 'persons' / 'p-de957bcda1.html'
        page.write_bytes(page.read_bytes() + b'\n')
        out = self.both(changed=True)
        self.assertTrue(out['shared'].get('up_to_date'))
        self.assertFalse(out['linked'].get('up_to_date'))
        self.assertIn('up to date', out['both']['refused'])
        self.assert_each_site_as_alone()


if __name__ == '__main__':
    unittest.main()
