"""
test_site_resume.py - a stopped `fha site` carries on where it stopped
(TOOLING §12, "Journal, staging folder and resume"; tools/site_journal.py).

A full build writes into a staging folder beside the output and keeps a
journal of every page it finishes; it swaps the staging folder in only when
it is done. The gate: a build stopped at each stage, then run again, ends
byte for byte the same as a build that was never stopped. Also checked: a
privacy change while stopped starts the build over; any other change is
carried on with the pages it reaches built again; `--fresh` starts over; a
page that fails is skipped and a shared build with skipped pages waits in
staging until it is retried or `--swap` puts it in place; the owner's own
files in the output folder survive the swap; a swap that cannot happen is
done by the next run alone; the finished journal is `--changed`'s record.
"""

from __future__ import annotations

import atexit
import contextlib
import io
import os
import re
import shutil
import sys
import tempfile
import time
import unittest
import unittest.mock
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import index as index_mod  # noqa: E402
import test_site_changed as changed  # noqa: E402  (its interview)
from site_equivalence import full_build_files, site_differences, site_files  # noqa: E402

from fha import _load_site_module  # noqa: E402
import site_changes  # noqa: E402
import site_journal  # noqa: E402
import site_status  # noqa: E402

site = _load_site_module()

THOMAS = ('people/040 Thomas Edward Hartley [Calvin + Ethel + Frances]/'
          'hartley__thomas_edward_p-de957bcda1.md')
THOMAS_ID = 'p-de957bcda1'


def _quiet(fn, *args, **kwargs):
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return fn(*args, **kwargs)


class StopAt(site_status._Quiet):
    """A watcher that asks the build to stop at the `after`-th stop point of
    stage `stage` (0: as the stage begins), as `fha site --stop` or Ctrl+C
    would between two pages."""

    def __init__(self, stage: str, after: int = 0) -> None:
        self.target, self.after = stage, after
        self.stage, self.seen, self.fired = None, 0, False

    def attach(self, builder) -> None:
        builder.timings.listener = self
        builder.status = self

    def stage_started(self, key: str) -> None:
        self.stage, self.seen = key, 0

    def check_stop(self) -> None:
        if self.fired or self.stage != self.target:
            return
        if self.seen >= self.after:
            self.fired = True
            raise site_status.BuildStopRequested('stopped on request')
        self.seen += 1


# One indexed copy of example-archive and one unbroken build of it per test
# process; each case copies the archive (a second) and builds from that.
_BASE: dict = {}


def _base() -> dict:
    if not _BASE:
        tmp = tempfile.TemporaryDirectory()
        atexit.register(tmp.cleanup)
        root = Path(tmp.name) / 'archive'
        shutil.copytree(ROOT / 'example-archive', root,
                        ignore=shutil.ignore_patterns('generated', '.cache'))
        _quiet(index_mod.build_index, root, {})
        _BASE['root'] = root
        _BASE['ref'] = full_build_files(site, root, Path(tmp.name) / 'ref')
    return _BASE


class _Case(unittest.TestCase):
    def setUp(self) -> None:
        base = _base()
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / 'archive'
        shutil.copytree(base['root'], self.root)
        self.out = Path(self._tmp.name) / 'site'
        self.staging = site_journal.staging_dir(self.out)

    def build(self, **kw) -> dict:
        result = _quiet(site.run_site, self.root, self.out, **kw)
        self.assertEqual(result['status'], 'ok', result['messages'])
        return result

    def stop(self, stage: str, after: int = 0, **kw) -> None:
        watcher = StopAt(stage, after)
        with self.assertRaises(KeyboardInterrupt):
            _quiet(site.run_site, self.root, self.out, status=watcher, **kw)
        self.assertTrue(watcher.fired)
        self.assertTrue(self.staging.is_dir(), 'a stopped build stays in its staging folder')

    def assert_same(self, want: dict[str, bytes] | None = None, msg: str = '') -> None:
        want = _base()['ref'] if want is None else want
        lines = site_differences(site_files(self.out), want)
        if lines:
            self.fail((msg + ': ' if msg else '') + '; '.join(lines))
        self.assertFalse(self.staging.exists(), 'the staging folder is gone after the swap')

    def notes(self, result: dict) -> str:
        return ' '.join(result.get('notes') or [])

    def edit(self, rel: str, old: str, new: str) -> None:
        path = self.root / rel
        text = path.read_text(encoding='utf-8')
        self.assertIn(old, text)
        path.write_text(text.replace(old, new, 1), encoding='utf-8', newline='\n')
        now = time.time_ns()
        os.utime(path, ns=(now, now))
        _quiet(index_mod.update_index, self.root, {}, changed=True)


class StoppedAtEachStageTests(_Case):
    """The gate: stopped at each stage and carried on, a build is byte for
    byte the build that was never stopped."""

    def check(self, stage: str, after: int = 0) -> None:
        self.stop(stage, after)
        self.assertFalse(self.out.exists(), 'nothing is written to the output folder')
        result = self.build()
        self.assertIn('Carrying on from there', self.notes(result))
        self.assert_same(msg=f'stopped in {stage}')

    def test_stopped_while_making_pictures(self):
        self.check('pictures')

    def test_stopped_among_source_pages(self):
        self.check('sources', 3)

    def test_stopped_among_person_pages(self):
        self.stop('persons', 6)       # the stage's start, then five pages
        journal = site_journal.read_journal(site_journal.journal_path(self.root, self.out))
        self.assertEqual(sum(1 for k in journal.units if k.startswith('p:')), 5)
        result = self.build()
        self.assertIn('stopped during Person pages, with 5 of', self.notes(result))
        self.assert_same()

    def test_stopped_among_place_pages(self):
        self.check('places', 2)

    def test_stopped_among_event_pages(self):
        self.check('events', 1)

    def test_stopped_before_family_and_story_pages(self):
        self.check('families')

    def test_stopped_before_photo_pages(self):
        self.check('photos')

    def test_stopped_before_galleries(self):
        self.check('galleries')

    def test_stopped_among_the_lists(self):
        self.check('shared', 6)

    def test_stopped_while_finishing(self):
        self.check('finish')

    def test_stopped_twice(self):
        self.stop('persons', 3)
        self.stop('shared', 2)
        self.build()
        self.assert_same()

    def test_killed_inside_a_person_page(self):
        """A kill half way through a page: that page's line is never
        written, so the next build makes it again."""
        real = site._SiteBuilder.build_person_page
        calls = {'n': 0}

        def dies(builder, pid):
            calls['n'] += 1
            if calls['n'] == 4:
                (builder.persons_dir / f'{pid}.html').write_text('<html>half', encoding='utf-8')
                raise KeyboardInterrupt('killed')
            return real(builder, pid)
        with unittest.mock.patch.object(site._SiteBuilder, 'build_person_page', dies):
            with self.assertRaises(KeyboardInterrupt):
                _quiet(site.run_site, self.root, self.out)
        self.build()
        self.assert_same()

    def test_fresh_starts_over(self):
        self.stop('persons', 5)
        result = self.build(fresh=True)
        self.assertNotIn('Carrying on', self.notes(result))
        self.assert_same()

    def test_the_finished_journal_is_the_record_for_changed(self):
        self.stop('places', 1)
        self.build()
        self.assertIsNotNone(site_changes.load_manifest(self.root, self.out))
        result = self.build(changed=True)
        self.assertIsNotNone(result['rebuilt'], self.notes(result))
        self.assertFalse(any(k.startswith(('p:', 's:')) for k in result['rebuilt']))
        self.assert_same()


class ChangesWhileStoppedTests(_Case):

    def test_a_privacy_change_starts_over(self):
        """Thomas is marked living while the build is stopped after his
        page was written: the build starts over, so no page carried over
        still shows him."""
        self.stop('places', 1)
        journal = site_journal.read_journal(site_journal.journal_path(self.root, self.out))
        self.assertIn(f'p:{THOMAS_ID}', journal.units)
        self.edit(THOMAS, 'living: false', 'living: true')
        result = self.build()
        self.assertIn('Started the build again from the beginning', self.notes(result))
        self.assertIn('privacy', self.notes(result))
        self.assertFalse((self.out / 'persons' / f'{THOMAS_ID}.html').exists())
        self.assert_same(full_build_files(site, self.root, self.out))

    def test_another_change_carries_on_and_rebuilds_what_it_reaches(self):
        self.stop('places', 1)
        self.edit(THOMAS, '# Thomas Edward Hartley\n', '# Thomas Edward Hartley\n\nHe kept bees.\n')
        result = self.build()
        self.assertIn('Carrying on from there', self.notes(result))
        self.assert_same(full_build_files(site, self.root, self.out))

    def test_changed_settings_start_over(self):
        self.stop('persons', 2)
        path = self.root / 'fha.yaml'
        path.write_text(path.read_text(encoding='utf-8') + '\n# a comment\n', encoding='utf-8')
        _quiet(index_mod.update_index, self.root, {}, changed=True)
        result = self.build()
        self.assertIn('fha.yaml has changed', self.notes(result))
        self.assert_same()


class SwapTests(_Case):

    def test_the_owners_own_files_survive_the_swap(self):
        self.build()
        (self.out / 'my-notes.txt').write_text('mine', encoding='utf-8')
        (self.out / 'extras').mkdir()
        (self.out / 'extras' / 'letter.pdf').write_bytes(b'%PDF')
        (self.out / 'persons' / 'stray.txt').write_text('in a folder the build owns',
                                                       encoding='utf-8')
        self.build()
        self.assertEqual((self.out / 'my-notes.txt').read_text(encoding='utf-8'), 'mine')
        self.assertEqual((self.out / 'extras' / 'letter.pdf').read_bytes(), b'%PDF')
        self.assertFalse((self.out / 'persons' / 'stray.txt').exists())

    def test_a_swap_that_cannot_happen_is_done_by_the_next_run(self):
        with unittest.mock.patch.object(site_journal, 'swap', return_value='a file is open'):
            result = self.build()
        self.assertFalse(result['swapped'])
        self.assertTrue(any('could not be put in place' in m for m in result['messages']))
        self.assertFalse(self.out.exists())
        with unittest.mock.patch.object(site._SiteBuilder, 'run',
                                        side_effect=AssertionError('built again')):
            result = self.build()
        self.assertIn('Putting it in place now', self.notes(result))
        self.assertTrue(result['swapped'])
        self.assert_same()

    def test_a_waiting_build_missing_a_vendor_file_is_built_again(self):
        with unittest.mock.patch.object(site_journal, 'swap', return_value='a file is open'):
            self.build()
        vendor = sorted((self.staging / 'vendor').glob('*.js'))
        self.assertTrue(vendor, 'the example site copies vendor scripts')
        vendor[0].unlink()
        result = self.build()
        self.assertNotIn('Putting it in place now', self.notes(result))
        self.assertTrue(result['swapped'])
        self.assert_same()

    def test_not_ready_file_stays_until_the_full_build_is_in_place(self):
        self.build()
        marker = self.out / site_changes.NOT_READY_FILE
        marker.write_text('not ready', encoding='utf-8')
        self.stop('persons', 2)
        self.assertTrue(marker.exists(), 'the shared folder keeps its warning while stopped')
        self.build()
        self.assertFalse(marker.exists())


class SkippedPageTests(_Case):

    def failing(self):
        real = site._SiteBuilder.build_person_page

        def fails(builder, pid):
            if pid == THOMAS_ID:
                raise RuntimeError('cannot read his record')
            return real(builder, pid)
        return unittest.mock.patch.object(site._SiteBuilder, 'build_person_page', fails)

    def test_a_shared_build_with_a_skipped_page_waits_in_staging(self):
        self.build()
        before = site_files(self.out)
        with self.failing():
            result = self.build()
        self.assertEqual([s['key'] for s in result['skipped']], [f'p:{THOMAS_ID}'])
        self.assertFalse(result['swapped'])
        said = ' '.join(result['messages'])
        self.assertIn('Thomas Edward Hartley', said)
        self.assertIn('fha site --swap', said)
        self.assertEqual(site_files(self.out), before, 'the shared folder is as it was')
        self.assertTrue(self.staging.is_dir())
        result = self.build()          # tries the skipped page again
        self.assertIn('could not build. Trying those again', self.notes(result))
        self.assertTrue(result['swapped'])
        self.assert_same()

    def test_swap_puts_a_waiting_build_in_place_as_it_is(self):
        with self.failing():
            self.build()
        result = self.build(swap=True)
        self.assertTrue(result['swapped'])
        self.assertFalse((self.out / 'persons' / f'{THOMAS_ID}.html').exists())
        self.assertIn('Thomas Edward Hartley', self.notes(result))

    def test_swap_with_nothing_waiting_says_so(self):
        result = _quiet(site.run_site, self.root, self.out, swap=True)
        self.assertEqual(result['status'], 'no-swap')

    def test_swap_refuses_a_build_made_by_older_tools(self):
        with self.failing():
            self.build()
        with unittest.mock.patch.object(site_changes, 'site_tools_fingerprint',
                                        return_value='newer tools'):
            result = _quiet(site.run_site, self.root, self.out, swap=True)
        self.assertEqual(result['status'], 'no-swap')
        self.assertIn('tools have been updated', ' '.join(result['messages']))
        self.assertTrue(self.staging.is_dir(), 'the waiting build is left for `fha site`')

    def test_swap_refuses_a_waiting_build_that_has_lost_pages(self):
        # Saying yes to the page it could not build is not saying yes to
        # another that has gone since.
        with self.failing():
            self.build()
        lost = next(p for p in (self.staging / 'persons').glob('p-*.html')
                    if p.stem != THOMAS_ID)
        lost.unlink()
        result = _quiet(site.run_site, self.root, self.out, swap=True)
        self.assertEqual(result['status'], 'no-swap')
        self.assertIn('gone missing', ' '.join(result['messages']))
        self.assertFalse(self.out.exists())

    def test_the_preview_is_swapped_with_a_plain_page_in_place(self):
        with self.failing():
            result = self.build(linked=True)
        self.assertTrue(result['swapped'])
        page = (self.out / 'persons' / f'{THOMAS_ID}.html').read_text(encoding='utf-8')
        self.assertIn('could not be built this time', page)


def make_junction(link: Path, target: Path) -> None:
    """A Windows junction (a symlink elsewhere): the kind of link an owner
    makes to put the site in a synced or shared folder."""
    if os.name == 'nt':
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
    else:
        os.symlink(target, link, target_is_directory=True)


def is_link(path: Path) -> bool:
    return path.is_symlink() or (hasattr(os.path, 'isjunction') and os.path.isjunction(path))


class TrustedOnlyWhatIsThereTests(_Case):
    """A resumed build believes its journal only for pages still in the
    staging folder."""

    def test_a_page_gone_from_staging_is_built_again(self):
        self.stop('places', 1)
        page = self.staging / 'persons' / f'{THOMAS_ID}.html'
        self.assertTrue(page.exists())
        page.unlink()                 # antivirus, or a hand in the folder
        result = self.build()
        self.assertIn('Carrying on from there', self.notes(result))
        self.assert_same()

    def test_a_page_gone_from_a_finished_build_waiting_is_built_again(self):
        with unittest.mock.patch.object(site_journal, 'swap', return_value='a file is open'):
            self.build()
        (self.staging / 'persons' / f'{THOMAS_ID}.html').unlink()
        self.build()
        self.assert_same()

    def test_fresh_that_cannot_clear_the_staging_folder_says_so(self):
        """A locked file stops `--fresh` half way through clearing the old
        staging folder: it says so in plain words, and the next build makes
        the whole site rather than trust what is left."""
        self.stop('places', 1)
        real = site_journal.remove_tree

        def locked(folder):
            if Path(folder) == self.staging:
                real(Path(folder) / 'persons')
                raise PermissionError(13, 'The process cannot access the file')
            return real(folder)
        with unittest.mock.patch.object(site_journal, 'remove_tree', locked):
            result = _quiet(site.run_site, self.root, self.out, fresh=True)
        self.assertEqual(result['status'], 'reset-failed')
        said = ' '.join(result['messages'])
        self.assertIn('could not clear', said)
        self.assertIn('cannot access the file', said)
        result = self.build()
        self.assertNotIn('Carrying on', self.notes(result))
        self.assert_same()


class SwapSafetyTests(_Case):
    """The swap touches only folders the tools made."""

    def backup(self) -> Path:
        backup = self.out.with_name(self.out.name + '.old')
        backup.mkdir()
        (backup / 'index.html').write_text('my backup', encoding='utf-8')
        (backup / 'backup-note.txt').write_text('kept by hand', encoding='utf-8')
        return backup

    def test_an_owners_backup_beside_the_site_is_left_alone(self):
        self.build()
        backup = self.backup()
        self.build()
        self.assertEqual((backup / 'backup-note.txt').read_text(encoding='utf-8'), 'kept by hand')
        self.assertEqual((backup / 'index.html').read_text(encoding='utf-8'), 'my backup')
        self.assert_same()

    def test_a_first_build_takes_nothing_from_a_backup(self):
        backup = self.backup()
        self.build()
        self.assertFalse((self.out / 'backup-note.txt').exists())
        self.assertTrue((backup / 'backup-note.txt').exists())
        self.assert_same()

    def test_old_copies_the_tools_left_are_cleared_next_time(self):
        self.build()
        left = self.out.with_name(self.out.name + site_journal.ASIDE_SUFFIX + '-2')
        left.mkdir()
        (left / 'index.html').write_text('an old site', encoding='utf-8')
        self.build()
        self.assertFalse(left.exists())

    def test_an_old_copy_that_cannot_be_deleted_is_named(self):
        self.build()
        real = site_journal.remove_tree

        def locked(folder):
            if site_journal.ASIDE_SUFFIX in Path(folder).name:
                raise PermissionError(13, 'The process cannot access the file')
            return real(folder)
        with unittest.mock.patch.object(site_journal, 'remove_tree', locked):
            result = self.build()
        self.assertTrue(result['swapped'])
        left = self.out.with_name(self.out.name + site_journal.ASIDE_SUFFIX)
        self.assertTrue(left.is_dir())
        self.assertIn(left.name, self.notes(result))
        self.build()
        self.assertFalse(left.exists(), 'the next build deletes it')

    def test_an_owner_file_changed_since_its_copy_is_copied_again(self):
        old, staging = Path(self._tmp.name) / 'old', Path(self._tmp.name) / 'new'
        old.mkdir()
        staging.mkdir()
        (staging / 'notes.txt').write_text('cut sh', encoding='utf-8')
        os.utime(staging / 'notes.txt', ns=(10**18, 10**18))
        (old / 'notes.txt').write_text('cut short by Ctrl+C', encoding='utf-8')
        site_journal.copy_owner_files(old, staging, [])
        self.assertEqual((staging / 'notes.txt').read_text(encoding='utf-8'), 'cut short by Ctrl+C')

    def test_a_link_inside_the_site_stays_a_link(self):
        """A junction the owner put in the site folder (to a photos folder,
        say) is kept as a link: what it points to is never copied in."""
        self.build()
        photos = Path(self._tmp.name) / 'family-photos'
        photos.mkdir()
        (photos / 'big.jpg').write_bytes(b'x' * 1000)
        make_junction(self.out / 'photos-link', photos)
        self.build()
        self.assertTrue(is_link(self.out / 'photos-link'))
        self.assertEqual((photos / 'big.jpg').read_bytes(), b'x' * 1000)
        self.assert_same({**_base()['ref'], **{
            rel: data for rel, data in site_files(self.out).items()
            if rel.startswith('photos-link/')}})

    def test_an_output_folder_that_is_a_link(self):
        """The site folder is a junction into a synced folder: the new site
        lands in the folder it points to, so the shared copy is the new one
        (here without the person just marked living)."""
        real = Path(self._tmp.name) / 'synced' / 'site'
        real.mkdir(parents=True)
        make_junction(self.out, real)
        self.build()
        self.assertTrue((real / 'persons' / f'{THOMAS_ID}.html').exists())
        self.edit(THOMAS, 'living: false', 'living: true')
        self.build()
        self.assertTrue(is_link(self.out), 'the link is still a link')
        self.assertFalse((real / 'persons' / f'{THOMAS_ID}.html').exists())
        self.assertEqual(site_differences(site_files(real),
                                          full_build_files(site, self.root,
                                                           Path(self._tmp.name) / 'check')), [])
        self.assertEqual(sorted(p.name for p in real.parent.iterdir()), ['site'])

    def test_a_preview_through_a_link_opens_its_originals(self):
        """The preview folder is a junction to a folder at another depth: its
        pages are opened through the link, so a link to an original scan must
        work from there, not from the folder the build wrote in."""
        real = Path(self._tmp.name) / 'synced' / 'deep' / 'er' / 'site'
        real.mkdir(parents=True)
        make_junction(self.out, real)
        self.build(linked=True)
        leaving = []
        for page in self.out.rglob('*.html'):
            text = page.read_text(encoding='utf-8')
            for href in re.findall(r'(?:href|src)="(\.\./[^"#?]+)"', text):
                target = os.path.normpath(os.path.join(page.parent, urllib.parse.unquote(href)))
                if not target.startswith(os.path.normpath(str(self.out)) + os.sep):
                    leaving.append((page, href, target))
        self.assertTrue(leaving, 'the preview links some originals in the archive')
        self.assertTrue(any('site-derivatives' in h for _, h, _ in leaving),
                        'and some small copies saved by the shared build (`_preview_copy`)')
        broken = [f'{p.name}: {h}' for p, h, t in leaving if not os.path.exists(t)]
        self.assertEqual(broken, [])


class WordsAndTimingsTests(_Case):

    def test_the_carry_on_sentence_is_said_once(self):
        import argparse
        self.stop('persons', 3)
        args = argparse.Namespace(
            root=str(self.root), out=str(self.out), linked=False, dry_run=False, changed=False,
            quiet=False, status=False, watch=False, stop=False, background=False,
            no_wait=False, fresh=False, swap=False, step=None)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            site._cmd_site(args)
        self.assertEqual((out.getvalue() + err.getvalue()).count('Carrying on from there'), 1)

    def test_a_carried_on_build_saves_the_full_build_timings(self):
        timings = self.root / site_status.TIMINGS_FILE.with_name(
            'last-full-timings-standalone.json')
        _quiet(site.run_site, self.root, Path(self._tmp.name) / 'whole')
        import json
        whole = json.loads(timings.read_text(encoding='utf-8'))
        timings.unlink()
        self.stop('persons', 6)
        self.build()
        carried = json.loads(timings.read_text(encoding='utf-8'))
        self.assertTrue(carried['full'])
        self.assertEqual(carried['phases']['persons']['pages'],
                         whole['phases']['persons']['pages'])


class RecordingTests(_Case):
    """A speaker's page plays the recordings he is heard on, whose players
    are made with their own page. Stopped between the two, the build that
    carries on must still have them."""

    def test_a_speakers_page_built_after_the_stop_has_its_recording(self):
        which = shutil.which
        for patch in (
                unittest.mock.patch.object(site.shutil, 'which', lambda name, *a, **k: (
                    '/fake/bin/ffmpeg' if name == 'ffmpeg' else which(name, *a, **k))),
                unittest.mock.patch.object(site._SiteBuilder, '_remux_audio', changed._fake_remux)):
            patch.start()
            self.addCleanup(patch.stop)
        for rel, text in ((changed.INTERVIEW_AUDIO, 'not really audio'),
                          (changed.INTERVIEW, changed._interview(['p-2b3c4d5e6f'], recording_ok=True))):
            (self.root / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.root / rel).write_text(text, encoding='utf-8', newline='\n')
        _quiet(index_mod.update_index, self.root, {}, changed=True)
        self.stop('persons')
        self.build()
        page = (self.out / 'persons' / 'p-2b3c4d5e6f.html').read_text(encoding='utf-8')
        self.assertTrue('<audio id="rec-s-zz33333333-1"' in page, 'no player on the page')
        self.assert_same(full_build_files(site, self.root, self.out))


class LinkedResumeTests(_Case):

    def test_a_stopped_preview_carries_on_the_same(self):
        self.stop('persons', 4, linked=True)
        self.build(linked=True)
        self.assert_same(full_build_files(site, self.root, self.out, linked=True))


if __name__ == '__main__':
    unittest.main()
