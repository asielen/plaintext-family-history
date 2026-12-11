"""`fha site --background` and `fha site --stop` (issue #746, phase 2c).

What these protect: the owner starts a long build, closes the window, and the
build carries on at low priority; a second build never starts on top of it;
`--stop` ends it cleanly, says so in the status, and frees the long-run lock.

The builds here are real detached processes on a scratch copy of the example
archive. The slow ones run a small script that pauses a moment at each record,
so there is time to stop them; every child is killed in tearDown.
"""
from __future__ import annotations

import argparse
import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import _lib  # noqa: E402
import index as index_mod  # noqa: E402
import site_background as bg  # noqa: E402
import site_status as ss  # noqa: E402

_spec = importlib.util.spec_from_file_location('fha_site_background_tests', ROOT / 'tools' / 'site.py')
site = importlib.util.module_from_spec(_spec)
sys.modules['fha_site_background_tests'] = site
_spec.loader.exec_module(site)

# What a slow child runs: the real site command, with a pause at each record.
SLOW_CHILD = f"""
import importlib.util, sys, time
spec = importlib.util.spec_from_file_location('fha_slow_site', {str(ROOT / 'tools' / 'site.py')!r})
sys.path.insert(0, {str(ROOT / 'tools')!r})
mod = importlib.util.module_from_spec(spec)
sys.modules['fha_slow_site'] = mod
spec.loader.exec_module(mod)
real = mod._SiteBuilder._build_unit
def slow(self, *a, **k):
    time.sleep(0.4)
    return real(self, *a, **k)
mod._SiteBuilder._build_unit = slow
sys.exit(mod._standalone_main(sys.argv[1:]))
"""

TIMEOUT = 180


def args_for(root, **over):
    base = dict(root=str(root), out=None, linked=False, dry_run=False, changed=False,
                quiet=False, status=False, watch=False, stop=False, background=False,
                no_wait=False)
    base.update(over)
    return argparse.Namespace(**base)


def run(args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = site._cmd_site(args)
    return code, out.getvalue(), err.getvalue()


class Refusals(unittest.TestCase):
    """Flags that make no sense with --background are refused in plain words,
    before anything starts."""

    def check(self, **over):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(subprocess, 'Popen') as popen:
                code, out, err = run(args_for(tmp, background=True, **over))
            popen.assert_not_called()
        self.assertEqual(code, _lib.EXIT_FAILURE)
        return out + err

    def test_quiet(self):
        self.assertIn('--quiet', self.check(quiet=True))

    def test_status(self):
        self.assertIn('--status', self.check(status=True))

    def test_watch(self):
        self.assertIn('--watch', self.check(watch=True))

    def test_dry_run(self):
        self.assertIn('--dry-run', self.check(dry_run=True))

    def test_stop(self):
        self.assertIn('--stop', self.check(stop=True))

    def test_swap(self):
        # Putting a waiting build in place builds nothing; in the background
        # it would have run a whole build instead.
        self.assertIn('--swap', self.check(swap=True))

    def test_fresh_is_passed_on_to_the_background_build(self):
        # Dropped, `--background --fresh` would carry on a stopped build.
        flags = bg.child_flags(Path('arch'), args_for('arch', fresh=True, linked=True,
                                                      changed=True))
        self.assertIn('--fresh', flags)
        self.assertIn('--linked', flags)
        self.assertIn('--changed', flags)
        self.assertNotIn('--fresh', bg.child_flags(Path('arch'), args_for('arch')))

    def test_making_the_pictures_is_never_sent_to_the_background_or_stopped(self):
        for flag in ('background', 'stop'):
            with self.subTest(flag), tempfile.TemporaryDirectory() as tmp, \
                    mock.patch.object(bg, 'cmd_background') as start, \
                    mock.patch.object(bg, 'cmd_stop') as stop:
                code, out, err = run(args_for(tmp, step='pictures', **{flag: True}))
            start.assert_not_called()
            stop.assert_not_called()
            self.assertEqual(code, _lib.EXIT_FAILURE)
            self.assertIn('Ctrl+C', err)

    def test_stop_with_dry_run_touches_no_running_build(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(bg, 'cmd_stop') as stop:
            code, out, err = run(args_for(tmp, stop=True, dry_run=True))
            self.assertFalse((Path(tmp) / bg.STOP_FILE).exists())
        stop.assert_not_called()
        self.assertEqual(code, _lib.EXIT_FAILURE)
        self.assertIn('--dry-run', err)


class Launch(unittest.TestCase):
    """How the child is started, without starting one."""

    def launch(self, **fake_os):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, 'fha.yaml').write_text('root_person: p-x\n', encoding='utf-8')
            proc = mock.Mock(pid=4321)
            proc.poll.return_value = None
            with mock.patch.object(subprocess, 'Popen', return_value=proc) as popen, \
                    mock.patch.object(bg, 'WAIT_FOR_START', 0.3), \
                    mock.patch.object(ss, 'read_status', return_value=None):
                bg.launch(Path(tmp), ['x'], **fake_os)
            return popen.call_args.kwargs

    def test_windows_child_is_detached_and_below_normal(self):
        kw = self.launch(windows=True)
        flags = kw['creationflags']
        self.assertTrue(flags & 0x00000200, 'new process group')
        self.assertTrue(flags & 0x00000008, 'detached from the window')
        self.assertTrue(flags & 0x00004000, 'below normal priority')
        self.assertNotIn('start_new_session', kw)

    def test_a_child_that_ends_cleanly_at_once_counts_as_started(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc = mock.Mock(pid=4321)
            proc.poll.return_value = 0
            with mock.patch.object(subprocess, 'Popen', return_value=proc),                     mock.patch.object(bg, 'WAIT_FOR_START', 0.3),                     mock.patch.object(ss, 'read_status', return_value=None):
                _proc, problem = bg.launch(Path(tmp), ['x'], windows=False)
        self.assertIsNone(problem)

    def test_a_child_that_already_failed_is_not_reported_as_started(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / bg.OUTPUT_FILE
            proc = mock.Mock(pid=4321)
            proc.poll.return_value = 3

            def popen(*a, **k):
                out.parent.mkdir(parents=True, exist_ok=True)
                return proc
            with mock.patch.object(subprocess, 'Popen', side_effect=popen), \
                    mock.patch.object(bg, 'WAIT_FOR_START', 0.3), \
                    mock.patch.object(ss, 'read_status',
                                      return_value={'pid': 4321, 'state': 'failed'}), \
                    mock.patch.object(bg, '_read_output',
                                      return_value='Close the programs using those files.'):
                _proc, problem = bg.launch(Path(tmp), ['x'], windows=False)
        self.assertEqual(problem, 'Close the programs using those files.')

    def test_other_systems_get_a_new_session_and_nice(self):
        kw = self.launch(windows=False)
        self.assertTrue(kw['start_new_session'])
        self.assertTrue(callable(kw['preexec_fn']))
        self.assertNotIn('creationflags', kw)


class ScratchArchive(unittest.TestCase):
    """A scratch copy of the example archive, and ways to run builds on it."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.root = Path(cls.tmp.name) / 'archive'
        shutil.copytree(ROOT / 'example-archive', cls.root,
                        ignore=shutil.ignore_patterns('generated', '.cache'))
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            index_mod.build_index(cls.root, {})

    @classmethod
    def tearDownClass(cls):
        for _ in range(10):      # a just-killed child may still hold a file for a moment
            shutil.rmtree(cls.tmp.name, ignore_errors=True)
            if not Path(cls.tmp.name).exists():
                break
            time.sleep(0.5)
        cls.tmp.cleanup()

    def setUp(self):
        self.addCleanup(self.kill_children)
        self.pids: list[int] = []
        shutil.rmtree(self.root / '.cache' / 'site-builds', ignore_errors=True)
        lock = _lib.heavy_run_lock_path(self.root)
        if lock.exists():
            lock.unlink()

    def kill_children(self):
        """Whatever a test left running ends here."""
        status = ss.read_status(self.root)
        pids = set(self.pids)
        if status and status.get('pid'):
            pids.add(status['pid'])
        for pid in pids:
            if _lib.pid_is_running(pid) and pid != os.getpid():
                if os.name == 'nt':
                    subprocess.run(['taskkill', '/F', '/T', '/PID', str(pid)],
                                   capture_output=True, check=False)
                else:
                    os.kill(pid, 9)
        for p in pids:
            if p != os.getpid():
                self.ended(p, timeout=10)

    def ended(self, pid, timeout=15):
        """Has the child ended? This test process started it, so on Linux an
        ended child stays a zombie (and counts as running) until reaped here.
        For the owner the starting command has long exited, so the system
        reaps it."""
        deadline = time.time() + timeout
        while True:
            if os.name != 'nt':
                try:
                    os.waitpid(pid, os.WNOHANG)
                except ChildProcessError:
                    pass
            if not _lib.pid_is_running(pid):
                return True
            if time.time() > deadline:
                return False
            time.sleep(0.2)

    def slow(self):
        """Start background builds with the slow child."""
        def command(root, args):
            return [sys.executable, '-c', SLOW_CHILD] + bg.child_flags(root, args)
        return mock.patch.object(bg, 'child_command', command)

    def start(self, name, **over):
        out = str(Path(self.tmp.name) / name)
        code, std, err = run(args_for(self.root, out=out, background=True, **over))
        status = ss.read_status(self.root)
        if status:
            self.pids.append(status['pid'])
        return code, std, err

    def wait_for(self, test, what, timeout=TIMEOUT):
        deadline = time.time() + timeout
        while time.time() < deadline:
            status = ss.read_status(self.root)
            if status and test(status):
                return status
            time.sleep(0.3)
        self.fail(f'timed out waiting for {what}: {ss.read_status(self.root)}')

class RealChild(ScratchArchive):
    """Real detached builds on a scratch copy of the example archive."""

    def test_start_runs_a_build_to_the_end_without_this_process(self):
        code, std, err = self.start('bg-start')
        self.assertEqual(code, 0, err)
        self.assertIn('started', std.lower())
        self.assertIn('fha site --watch', std)
        self.assertIn('fha site --stop', std)
        self.assertIn('fha site --status', std)
        status = self.wait_for(lambda s: s['state'] == 'finished', 'the build to finish')
        self.assertNotEqual(status['pid'], os.getpid())
        self.assertTrue((self.root / ss.LOG_FILE).is_file())
        self.assertTrue((Path(self.tmp.name) / 'bg-start' / 'index.html').is_file())
        for _ in range(50):          # the child lets the lock go as it exits
            if not _lib.heavy_run_lock_path(self.root).exists():
                break
            time.sleep(0.2)
        self.assertFalse(_lib.heavy_run_lock_path(self.root).exists())

    def test_a_second_build_does_not_start_while_one_runs(self):
        with self.slow():
            code, _std, err = self.start('bg-one')
            self.assertEqual(code, 0, err)
            self.wait_for(lambda s: s['state'] == 'running', 'the build to be running')
            first_pid = ss.read_status(self.root)['pid']
            code, std, err = self.start('bg-two')
        text = std + err
        self.assertNotEqual(code, 0)
        self.assertIn('already running', text)
        self.assertIn('fha site --stop', text)
        self.assertEqual(ss.read_status(self.root)['pid'], first_pid)
        self.assertFalse((Path(self.tmp.name) / 'bg-two').exists())

    def test_stop_ends_the_build_cleanly(self):
        with self.slow():
            code, _std, err = self.start('bg-stop')
            self.assertEqual(code, 0, err)
            running = self.wait_for(
                lambda s: s['state'] == 'running'
                and any(g['done'] for g in s['groups']), 'pages to be written')
            pid = running['pid']
            code, std, err = run(args_for(self.root, stop=True))
        self.assertEqual(code, 0, std + err)
        self.assertIn('stopped', (std + err).lower())
        self.assertIn('to carry on from where it stopped', ' '.join((std + err).split()))
        status = ss.read_status(self.root)
        self.assertEqual(status['state'], 'stopped')
        self.assertIn('fha site', status['attention']['text'])
        self.assertEqual(status['attention']['kind'], 'stopped')
        self.assertTrue(self.ended(pid))
        self.assertFalse(_lib.heavy_run_lock_path(self.root).exists(), 'the lock is released')
        self.assertFalse((self.root / bg.STOP_FILE).exists())
        self.assertIn('Stopped', (self.root / ss.LOG_FILE).read_text(encoding='utf-8'))

    def test_status_after_a_stop_says_stopped_and_how_to_carry_on(self):
        with self.slow():
            self.start('bg-after')
            self.wait_for(lambda s: s['state'] == 'running' and any(g['done'] for g in s['groups']),
                          'pages to be written')
            run(args_for(self.root, stop=True))
        code, std, err = run(args_for(self.root, status=True))
        self.assertEqual(code, 0)
        self.assertIn('stopped', std.lower())
        flat = ' '.join(std.split())
        self.assertIn('Run `fha site', flat)
        self.assertIn('to carry on from where it stopped', flat)

    def test_a_new_build_can_start_after_a_stop(self):
        with self.slow():
            self.start('bg-again')
            self.wait_for(lambda s: s['state'] == 'running' and any(g['done'] for g in s['groups']),
                          'pages to be written')
            run(args_for(self.root, stop=True))
            code, std, err = self.start('bg-again2')
        self.assertEqual(code, 0, std + err)
        self.wait_for(lambda s: s['state'] == 'running', 'the second build to run')


class StopWithNothingRunning(unittest.TestCase):
    def test_says_so_plainly(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, 'fha.yaml').write_text('root_person: p-x\n', encoding='utf-8')
            code, std, err = run(args_for(tmp, stop=True))
        self.assertEqual(code, 0)
        self.assertIn('No site build is running', std + err)

    def test_a_build_that_died_is_not_waited_for(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'fha.yaml').write_text('root_person: p-x\n', encoding='utf-8')
            ss.write_json_atomically(root / ss.STATUS_FILE, {
                'version': ss.STATUS_VERSION, 'state': 'running', 'pid': 999999,
                'command': 'fha site', 'updated': time.time(), 'groups': []})
            with mock.patch.object(ss, 'pid_alive', lambda pid: False):
                code, std, err = run(args_for(root, stop=True))
            self.assertEqual(code, 0)
            self.assertIn('already stopped', std + err)
            self.assertFalse((root / bg.STOP_FILE).exists())


class RequestFile(unittest.TestCase):
    def test_a_request_for_another_process_is_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / bg.STOP_FILE).parent.mkdir(parents=True)
            (root / bg.STOP_FILE).write_text(json.dumps({'pid': os.getpid() + 1, 'asked': time.time()}), encoding='utf-8')
            rep = ss.StatusReporter(root, view='none', ticker=False)
            rep.check_stop()      # not for this process: no stop

    def test_a_request_for_this_process_stops_the_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / bg.STOP_FILE).parent.mkdir(parents=True)
            (root / bg.STOP_FILE).write_text(json.dumps({'pid': os.getpid(), 'asked': time.time() + 5}), encoding='utf-8')
            rep = ss.StatusReporter(root, view='none', ticker=False)
            with self.assertRaises(ss.BuildStopRequested):
                rep.check_stop()

    def test_an_old_request_naming_this_pid_does_not_stop_a_new_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / bg.STOP_FILE).parent.mkdir(parents=True)
            (root / bg.STOP_FILE).write_text(
                json.dumps({'pid': os.getpid(), 'asked': time.time() - 3600}), encoding='utf-8')
            rep = ss.StatusReporter(root, view='none', ticker=False)
            rep.check_stop()      # asked before this build began: not for it

    def test_a_request_with_no_time_is_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / bg.STOP_FILE).parent.mkdir(parents=True)
            (root / bg.STOP_FILE).write_text(json.dumps({'pid': os.getpid()}), encoding='utf-8')
            ss.StatusReporter(root, view='none', ticker=False).check_stop()


class StopAfterTheRecordPages(ScratchArchive):
    """Most of a big build comes after the record pages; a stop must reach it."""

    def stop_during(self, method):
        out = Path(self.tmp.name) / ('late-' + method)
        rep = ss.StatusReporter(self.root, mode='standalone', view='none', out_dir=out, ticker=False)
        real = getattr(site._SiteBuilder, method)

        def asks_then_runs(builder, *a, **k):
            (self.root / bg.STOP_FILE).parent.mkdir(parents=True, exist_ok=True)
            (self.root / bg.STOP_FILE).write_text(
                json.dumps({'pid': os.getpid(), 'asked': time.time()}), encoding='utf-8')
            rep._stop_checked = float('-inf')
            return real(builder, *a, **k)
        with mock.patch.object(site._SiteBuilder, method, asks_then_runs),                 contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(ss.BuildStopRequested):
                site.run_site(self.root, out, linked=False, status=rep)
        rep.finish('stopped')
        self.assertEqual(ss.read_status(self.root)['state'], 'stopped')
        self.assertFalse((self.root / bg.STOP_FILE).exists())

    def test_during_the_photo_pages(self):
        self.stop_during('build_photo_pages')

    def test_during_the_family_pages(self):
        self.stop_during('build_family_pages')

    def test_during_the_shared_pages(self):
        self.stop_during('build_charts_page')

    def test_between_the_pictures(self):
        import site_pictures
        rep = ss.StatusReporter(self.root, view='none', ticker=False)
        (self.root / bg.STOP_FILE).parent.mkdir(parents=True, exist_ok=True)
        (self.root / bg.STOP_FILE).write_text(
            json.dumps({'pid': os.getpid(), 'asked': time.time()}), encoding='utf-8')
        cache = mock.Mock()
        make = mock.Mock()
        with self.assertRaises(ss.BuildStopRequested):
            site_pictures.fill(cache, [site_pictures.Request(Path('a.jpg'), 1200)],
                               make_bytes=make, settled=lambda *a: True,
                               check_stop=rep.check_stop)
        make.assert_not_called()
        rep.finish('stopped')


class StopWording(ScratchArchive):
    def test_a_stopped_linked_build_names_the_command_that_carries_on(self):
        with self.slow():
            self.start('bg-linked', linked=True)
            self.wait_for(lambda s: s['state'] == 'running' and any(g['done'] for g in s['groups']),
                          'pages to be written')
            code, std, err = run(args_for(self.root, stop=True))
        flat = ' '.join(std.split())
        self.assertIn('Run `fha site --linked', flat)
        self.assertNotIn('Run `fha site` ', flat)

    def test_a_build_that_finished_on_its_own_says_so(self):
        running = {'version': ss.STATUS_VERSION, 'state': 'running', 'pid': os.getpid(),
                   'command': 'fha site', 'updated': time.time(), 'groups': []}
        done = dict(running, state='finished')
        with mock.patch.object(ss, 'read_status', side_effect=[running, done]),                 mock.patch.object(bg, '_wait_until', return_value=True),                 mock.patch.object(ss, 'pid_alive', return_value=True):
            code, std, err = run(args_for(self.root, stop=True))
        self.assertEqual(code, 0)
        self.assertIn('already finished', std)
        self.assertNotIn('build stopped', std)


if __name__ == '__main__':
    unittest.main()
