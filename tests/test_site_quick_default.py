"""
test_site_quick_default.py - plain `fha site` is the quick build (issue
#746, item 3d; TOOLING §12, "Quick builds").

What these protect: after a small edit the owner types `fha site` and gets
the quick build, or a full one with one plain sentence saying why; `fha site
--full` is the step before sharing and always builds every page; the older
`--changed` still works and changes nothing; a stopped build is carried on
first; the background build is handed the same choice; and a shared folder
a quick build left pages in says it is not ready to share until the owner
runs the full build. The tools never start that full build themselves.
"""

from __future__ import annotations

import argparse
import atexit
import contextlib
import io
import os
import shutil
import sys
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import index as index_mod  # noqa: E402
from fha import _load_site_module  # noqa: E402
import _lib  # noqa: E402
import site_background as bg  # noqa: E402
import site_changes  # noqa: E402
import site_journal  # noqa: E402
import site_status  # noqa: E402

site = _load_site_module()

THOMAS = ('people/040 Thomas Edward Hartley [Calvin + Ethel + Frances]/'
          'hartley__thomas_edward_p-de957bcda1.md')
CALVIN = 'people/stubs/hartley__calvin_george_p-fa7541e871.md'


def _quiet(fn, *args, **kwargs):
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return fn(*args, **kwargs)


class StopAt(site_status._Quiet):
    """Asks the build to stop at the `after`-th stop point of `stage`, as
    `fha site --stop` would between two pages."""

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


# One indexed copy of example-archive per test process; each case copies it.
_BASE: dict = {}


def _base() -> Path:
    if not _BASE:
        tmp = tempfile.TemporaryDirectory()
        atexit.register(tmp.cleanup)
        root = Path(tmp.name) / 'archive'
        shutil.copytree(ROOT / 'example-archive', root,
                        ignore=shutil.ignore_patterns('generated', '.cache'))
        _quiet(index_mod.build_index, root, {})
        _BASE['root'] = root
    return _BASE['root']


class _Case(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / 'archive'
        shutil.copytree(_base(), self.root)
        self.out = Path(self._tmp.name) / 'site'

    def cli(self, *flags: str) -> tuple[int, str, dict | None]:
        """`fha site` as typed, on this archive and folder: the exit code,
        everything it printed, and the build's result (None when none ran)."""
        seen: list = []
        real = site.run_site

        def recording(*args, **kwargs):
            result = real(*args, **kwargs)
            seen.append(result)
            return result
        out, err = io.StringIO(), io.StringIO()
        with unittest.mock.patch.object(site, 'run_site', recording), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = site._standalone_main(['--root', str(self.root), '--out', str(self.out),
                                          '--no-wait', '--quiet', *flags])
        return code, out.getvalue() + err.getvalue(), (seen[-1] if seen else None)

    def build(self, **kw) -> dict:
        result = _quiet(site.run_site, self.root, self.out, **kw)
        self.assertEqual(result['status'], 'ok', result['messages'])
        return result

    def edit(self, rel: str, old: str, new: str) -> None:
        path = self.root / rel
        text = path.read_text(encoding='utf-8')
        self.assertIn(old, text)
        path.write_text(text.replace(old, new, 1), encoding='utf-8', newline='\n')
        now = time.time_ns()
        os.utime(path, ns=(now, now))
        _quiet(index_mod.update_index, self.root, {}, changed=True)

    def edit_thomas(self) -> None:
        self.edit(THOMAS, 'Railroad bookkeeper who raised', 'Railroad clerk who raised')

    def pending(self) -> list:
        return _lib.pending_rebuild_read(_lib.pending_rebuild_path(
            self.root, site_changes.log_target(self.out)))[1]

    @property
    def marker(self) -> Path:
        return self.out / site_changes.NOT_READY_FILE


class DefaultTests(_Case):

    def test_the_default_builds_in_full_with_a_reason_then_quick(self):
        code, said, result = self.cli()
        self.assertIn(code, (_lib.EXIT_CLEAN, _lib.EXIT_WARNINGS), said)
        self.assertIsNone(result['rebuilt'], 'no record yet: every page is built')
        self.assertIn('Built every page: there is no record of the last build of this folder.',
                      said)
        self.edit_thomas()
        code, said, result = self.cli()
        self.assertIn(code, (_lib.EXIT_CLEAN, _lib.EXIT_WARNINGS), said)
        self.assertIsNotNone(result['rebuilt'], said)
        self.assertIn('p:p-de957bcda1', result['rebuilt'])
        self.assertIn('Rebuilt ', said)
        self.assertNotIn('Built every page', said)

    def test_full_builds_every_page_when_a_quick_build_could_run(self):
        self.build()
        self.edit_thomas()
        code, said, result = self.cli('--full')
        self.assertIn(code, (_lib.EXIT_CLEAN, _lib.EXIT_WARNINGS), said)
        self.assertIsNone(result['rebuilt'])
        self.assertNotIn('Built every page:', said, 'asked for: no reason to give')
        self.assertTrue((self.out / 'persons' / 'p-de957bcda1.html').is_file())
        self.assertFalse(site_journal.staging_dir(self.out).exists(), 'swapped in')

    def test_changed_is_the_default_by_its_older_name(self):
        self.build()
        self.edit_thomas()
        code, said, result = self.cli('--changed')
        self.assertIn(code, (_lib.EXIT_CLEAN, _lib.EXIT_WARNINGS), said)
        self.assertIsNotNone(result['rebuilt'], said)
        self.assertIn('p:p-de957bcda1', result['rebuilt'])

    def test_full_and_changed_together_are_refused(self):
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            site._standalone_main(['--root', str(self.root), '--full', '--changed'])

    def test_fresh_is_a_full_build(self):
        self.build()
        self.edit_thomas()
        _code, said, result = self.cli('--fresh')
        self.assertIsNone(result['rebuilt'], said)

    def test_a_stopped_build_is_carried_on_first(self):
        for flags in ((), ('--changed',), ('--full',)):
            with self.subTest(flags=flags):
                staging = site_journal.staging_dir(self.out)
                watcher = StopAt('persons', 3)
                with self.assertRaises(KeyboardInterrupt):
                    _quiet(site.run_site, self.root, self.out, status=watcher, fresh=True)
                self.assertTrue(staging.is_dir())
                code, said, result = self.cli(*flags)
                self.assertIn(code, (_lib.EXIT_CLEAN, _lib.EXIT_WARNINGS), said)
                self.assertIn('Carrying on from there', said)
                self.assertFalse(staging.exists())

    def test_library_callers_still_build_in_full(self):
        # `fha serve` and the other callers of run_site keep their behaviour:
        # only the command line's default changed.
        self.build()
        self.edit_thomas()
        self.assertIsNone(self.build()['rebuilt'])


class StopWordsTests(_Case):
    """The words after a stop follow what the build was, not the flags: a
    plain `fha site` can turn into a full build."""

    def stopped(self, *flags: str) -> str:
        with unittest.mock.patch.object(
                site, 'run_site', side_effect=site_status.BuildStopRequested('stop')):
            _code, said, _result = self.cli(*flags)
        return ' '.join(said.split())

    def test_a_quick_build_that_stopped_says_build_again(self):
        self.assertIn('to build the site again', self.stopped())

    def test_a_full_build_that_stopped_says_carry_on(self):
        site_journal.staging_dir(self.out).mkdir(parents=True)
        self.assertIn('to carry on from where it stopped', self.stopped())


class BackgroundFlagsTests(unittest.TestCase):

    def flags(self, **over) -> list[str]:
        base = dict(root='arch', out=None, linked=False, dry_run=False, changed=False,
                    full=False, fresh=False)
        base.update(over)
        return bg.child_flags(Path('arch'), argparse.Namespace(**base))

    def test_plain_background_build_is_the_quick_build(self):
        flags = self.flags()
        self.assertNotIn('--full', flags)
        self.assertNotIn('--fresh', flags)

    def test_full_reaches_the_background_build(self):
        self.assertIn('--full', self.flags(full=True))

    def test_changed_is_passed_on_as_typed(self):
        flags = self.flags(changed=True)
        self.assertIn('--changed', flags)
        self.assertNotIn('--full', flags)

    def test_the_child_command_parses(self):
        parser = argparse.ArgumentParser()
        site._add_site_args(parser)
        _lib.add_no_wait_argument(parser)
        for over in ({}, {'full': True}, {'changed': True}, {'fresh': True, 'linked': True}):
            with self.subTest(**over):
                args = parser.parse_args(self.flags(**over))
                self.assertEqual(args.full, over.get('full', False))


class NotReadyTests(_Case):
    """A shared folder that a quick build left pages in is not ready to share
    until the owner runs `fha site --full`."""

    def test_a_privacy_change_keeps_the_folder_not_ready_until_the_full_build(self):
        self.build()
        self.edit(CALVIN, 'living: false', 'living: true')
        code, said, result = self.cli()
        self.assertIsNotNone(result['rebuilt'], said)
        self.assertTrue(self.marker.is_file())
        self.assertIn('NOT READY TO SHARE', self.marker.name)
        self.assertIn('`fha site --full`', self.marker.read_text(encoding='utf-8'))
        self.assertIn(site_changes.PRIVACY_WAITING, said)
        self.assertIn('run `fha site --full` before sharing', said)
        # Another plain `fha site` never turns into the full build by itself.
        code, said, result = self.cli()
        self.assertIsNotNone(result['rebuilt'], said)
        self.assertTrue(self.marker.is_file())
        self.assertIn(site_changes.PRIVACY_WAITING, said)
        self.assertTrue(any(reason == 'privacy' for _e, reason in self.pending()))
        code, said, result = self.cli('--full')
        self.assertIsNone(result['rebuilt'])
        self.assertFalse(self.marker.exists())
        self.assertEqual(self.pending(), [])
        self.assertNotIn('before sharing', said)

    def test_a_stopped_quick_build_leaves_the_shared_folder_marked(self):
        self.build()
        self.assertFalse(self.marker.exists())
        self.edit_thomas()
        watcher = StopAt('persons', 0)
        with self.assertRaises(KeyboardInterrupt):
            _quiet(site.run_site, self.root, self.out, changed=True, status=watcher)
        self.assertTrue(watcher.fired)
        self.assertTrue(self.marker.is_file(), 'a half-written shared folder says so')
        code, said, result = self.cli()
        self.assertIsNotNone(result['rebuilt'], 'the next build goes on from the last finished one')
        self.assertEqual(self.marker.exists(), bool(self.pending()))

    def test_a_page_a_quick_build_could_not_build_keeps_the_folder_not_ready(self):
        # Fails closed: never a shared folder with a page missing that looks
        # ready. The last good page stays rather than a hole, and the next
        # `fha site` tries it again.
        self.build()
        page = self.out / 'persons' / 'p-de957bcda1.html'
        self.assertTrue(page.is_file())
        self.edit_thomas()
        real = site._SiteBuilder.build_person_page

        def fails(builder, pid):
            if pid == 'p-de957bcda1':
                raise RuntimeError('cannot read his record')
            return real(builder, pid)
        with unittest.mock.patch.object(site._SiteBuilder, 'build_person_page', fails):
            _code, said, result = self.cli()
        self.assertIsNotNone(result['rebuilt'], said)
        self.assertEqual([s['key'] for s in result['skipped']], ['p:p-de957bcda1'])
        self.assertTrue(page.is_file(), 'the last good page is kept, not deleted')
        self.assertIn(('p-de957bcda1', site_changes.SKIPPED), self.pending())
        self.assertTrue(self.marker.is_file())
        self.assertIn('run `fha site --full` before sharing', said)
        self.assertIn('tries them again', said)
        # Failing again on the next quick build: still tried, still kept.
        old = page.read_bytes()
        with unittest.mock.patch.object(site._SiteBuilder, 'build_person_page', fails):
            _code, said, result = self.cli()
        self.assertIsNotNone(result['rebuilt'], said)
        self.assertIn('p:p-de957bcda1', result['rebuilt'], 'never trusted as up to date')
        self.assertEqual([s['key'] for s in result['skipped']], ['p:p-de957bcda1'])
        self.assertTrue(page.is_file(), 'the last good page is kept on a second failure too')
        self.assertEqual(page.read_bytes(), old)
        self.assertTrue(self.marker.is_file())
        journal = site_journal.read_journal(site_journal.journal_path(self.root, self.out))
        self.assertIn('persons/p-de957bcda1.html', journal.kept['p:p-de957bcda1'])
        self.assertNotIn('p:p-de957bcda1', journal.units, 'kept, never a finished unit')
        # The next plain `fha site` builds the page; the folder waits for the
        # full build all the same.
        _code, said, result = self.cli()
        self.assertIn('p:p-de957bcda1', result['rebuilt'])
        self.assertIn('Railroad clerk', page.read_text(encoding='utf-8'))
        self.assertTrue(self.marker.is_file())
        self.cli('--full')
        self.assertFalse(self.marker.exists())
        self.assertEqual(self.pending(), [])

    def test_a_quick_build_with_nothing_waiting_leaves_no_marker(self):
        self.build()
        self.edit_thomas()
        _code, said, result = self.cli()
        self.assertIsNotNone(result['rebuilt'], said)
        self.assertEqual(self.pending(), [])
        self.assertFalse(self.marker.exists())
        self.assertNotIn('before sharing', said)

    def test_the_preview_never_gets_the_marker(self):
        self.build(linked=True)
        self.edit_thomas()
        watcher = StopAt('persons', 0)
        with self.assertRaises(KeyboardInterrupt):
            _quiet(site.run_site, self.root, self.out, linked=True, changed=True,
                   status=watcher)
        self.assertFalse(self.marker.exists())

    def test_the_old_marker_name_goes_with_the_full_build(self):
        self.build()
        old = self.out / site_changes.OLD_NOT_READY_FILES[0]
        old.write_text('not ready', encoding='utf-8')
        self.cli('--full')
        self.assertFalse(old.exists(), 'never carried into the new folder as the owner\'s file')


class FinishBuildTests(unittest.TestCase):
    """`site_changes.finish_build` on its own: any entry left for the full
    build keeps a shared folder not ready to share."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / 'archive'
        self.out = Path(self._tmp.name) / 'site'
        self.root.mkdir()
        self.out.mkdir()

    def test_a_page_left_for_the_full_build_marks_the_shared_folder(self):
        for reason in ('related', 'links', 'unknown'):
            with self.subTest(reason=reason):
                site_changes.finish_build(self.root, self.out, mode='standalone', deferred=None)
                lines = site_changes.finish_build(self.root, self.out, mode='standalone',
                                                  deferred=[('s-1', reason)])
                marker = self.out / site_changes.NOT_READY_FILE
                self.assertTrue(marker.is_file())
                self.assertNotIn('privacy', marker.read_text(encoding='utf-8'))
                self.assertIn(site_changes.FULL_BUILD_WAITING, lines)
                self.assertNotIn(site_changes.PRIVACY_WAITING, lines)
                self.assertTrue(all('fha site --full' in line for line in lines), lines)

    def test_the_preview_is_told_its_own_full_build_and_gets_no_marker(self):
        lines = site_changes.finish_build(self.root, self.out, mode='linked',
                                          deferred=[('s-1', 'related')])
        self.assertFalse((self.out / site_changes.NOT_READY_FILE).exists())
        self.assertNotIn(site_changes.FULL_BUILD_WAITING, lines)
        self.assertTrue(any('fha site --linked --full' in line for line in lines), lines)

    def test_a_full_build_removes_both_names(self):
        site_changes.finish_build(self.root, self.out, mode='standalone',
                                  deferred=[('p-1', 'privacy')])
        old = self.out / site_changes.OLD_NOT_READY_FILES[0]
        old.write_text('x', encoding='utf-8')
        self.assertEqual(site_changes.finish_build(self.root, self.out, mode='standalone',
                                                   deferred=None), [])
        self.assertEqual(sorted(p.name for p in self.out.iterdir()), [])


if __name__ == '__main__':
    unittest.main()
