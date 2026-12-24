"""
test_heavy_run_lock.py - one long run at a time on an archive (#658 item 7).

Two sessions that start `fha index` and `fha lint` at once used to run side by
side over the same files and the same .cache/index.sqlite, each slowing the
other to a crawl. The long commands now take `.cache/heavy-run.lock` at entry
(`_lib.heavy_run_lock`, `_lib.heavy_command`): a second one says who holds it
(command, process number, start time) and waits its turn, or with --no-wait
stops at once with the same words. Covered here:

  - a second run waits, then proceeds once the holder lets go;
  - the waiting message names the holder;
  - a lock whose process has ended (or that is a day old) is cleared with a note;
  - the lock is re-entrant within one process;
  - an error or Ctrl+C releases it;
  - every guarded command offers --no-wait and refuses at once with it.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

TOOLS = Path(__file__).resolve().parent.parent / 'tools'
sys.path.insert(0, str(TOOLS))

import _lib  # noqa: E402

# A second process that takes the lock, says so, and holds it until its stdin
# closes, so a test decides exactly when the "other session" finishes.
_HOLDER = """
import sys
sys.path.insert(0, sys.argv[1])
import _lib
with _lib.heavy_run_lock(sys.argv[2], sys.argv[3]):
    print('held', flush=True)
    sys.stdin.read()
"""


def _start_holder(root: Path, command: str = 'fha index') -> subprocess.Popen:
    proc = subprocess.Popen(
        [sys.executable, '-c', _HOLDER, str(TOOLS), str(root), command],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    line = proc.stdout.readline().strip()
    if line != 'held':
        proc.kill()
        raise AssertionError(f'holder process did not take the lock: {line!r}')
    return proc


def _finish(proc: subprocess.Popen) -> None:
    try:
        proc.stdin.close()
    except OSError:
        pass
    proc.wait(timeout=30)
    proc.stdout.close()


def _dead_pid() -> int:
    proc = subprocess.Popen([sys.executable, '-c', 'pass'])
    proc.wait(timeout=30)
    return proc.pid


class _ArchiveCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / 'fha.yaml').write_text('schema_version: 1\n', encoding='utf-8')
        self.lock = _lib.heavy_run_lock_path(self.root)
        patcher = mock.patch.object(_lib, 'HEAVY_RUN_POLL_SECONDS', 0.05)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _write_lock(self, **holder) -> None:
        self.lock.parent.mkdir(parents=True, exist_ok=True)
        self.lock.write_text(json.dumps(holder), encoding='utf-8')


class PidCheckTests(unittest.TestCase):
    def test_own_process_is_running(self) -> None:
        self.assertTrue(_lib.pid_is_running(os.getpid()))

    def test_ended_process_is_not_running(self) -> None:
        self.assertFalse(_lib.pid_is_running(_dead_pid()))

    def test_nonsense_is_not_running(self) -> None:
        for value in (None, 0, -5, 'abc'):
            self.assertFalse(_lib.pid_is_running(value))


class WaitTests(_ArchiveCase):
    def test_second_run_waits_names_holder_then_proceeds(self) -> None:
        holder = _start_holder(self.root, 'fha lint')
        self.addCleanup(lambda: holder.poll() is None and holder.kill())
        out = io.StringIO()
        threading.Timer(0.6, holder.stdin.close).start()
        started = time.monotonic()
        with _lib.heavy_run_lock(self.root, 'fha index', out=out):
            waited = time.monotonic() - started
            holder.wait(timeout=30)     # the holder has finished by now
            mine = json.loads(self.lock.read_text(encoding='utf-8'))
            self.assertEqual(mine['pid'], os.getpid())
            self.assertEqual(mine['command'], 'fha index')
        holder.stdout.close()
        self.assertGreater(waited, 0.4)
        said = out.getvalue()
        self.assertEqual(said.count('Waiting for it to finish'), 1, said)
        self.assertIn('`fha lint`', said)
        self.assertIn(f'process {holder.pid}', said)
        self.assertIn('started today at', said)
        self.assertFalse(self.lock.exists())

    def test_a_run_finishing_and_tidying_its_new_cache_folder_leaves_the_next_one_locked(self) -> None:
        """On an archive with no .cache/ yet, the run that made the folder takes
        it away again when it ends. The next run, just about to write its lock
        there, tries again instead of going on without one. Windows may say
        "access denied" of a folder on its way out, not "not found"."""
        real_open = os.open
        for denied in (False, True):
            with self.subTest(denied=denied):
                tidied = []

                def open_after_tidying(path, flags, *args, **kwargs):
                    if str(path) == str(self.lock) and flags & os.O_CREAT and not tidied:
                        tidied.append(path)
                        self.lock.parent.rmdir()
                        if denied:
                            raise PermissionError(13, 'Access is denied', str(path))
                    return real_open(path, flags, *args, **kwargs)

                with mock.patch.object(_lib.os, 'open', open_after_tidying):
                    with _lib.heavy_run_lock(self.root, 'fha index', out=io.StringIO()):
                        self.assertTrue(tidied)
                        self.assertTrue(self.lock.is_file())
                self.assertFalse(self.lock.exists())

    def test_no_wait_stops_at_once_naming_holder(self) -> None:
        holder = _start_holder(self.root, 'fha site')
        try:
            with self.assertRaises(_lib.HeavyRunBusy) as caught:
                with _lib.heavy_run_lock(self.root, 'fha index', wait=False):
                    self.fail('ran while another process held the lock')
            text = str(caught.exception)
            self.assertIn('`fha site`', text)
            self.assertIn(f'process {holder.pid}', text)
            self.assertIn('Nothing was done', text)
        finally:
            _finish(holder)
        self.assertFalse(self.lock.exists())


class StaleLockTests(_ArchiveCase):
    def test_lock_of_ended_process_is_cleared_with_a_note(self) -> None:
        import socket
        pid = _dead_pid()
        self._write_lock(pid=pid, command='fha index', host=socket.gethostname(),
                         started='2026-12-04T09:00:00')
        out = io.StringIO()
        with _lib.heavy_run_lock(self.root, 'fha lint', out=out):
            pass
        said = out.getvalue().strip().splitlines()
        self.assertEqual(len(said), 1, said)
        self.assertIn('Cleared a leftover lock', said[0])
        self.assertIn(f'process {pid}', said[0])
        self.assertFalse(self.lock.exists())

    def test_day_old_lock_is_cleared_even_if_its_number_is_reused(self) -> None:
        import datetime
        import socket
        old = (datetime.datetime.now() - datetime.timedelta(days=2)).isoformat(timespec='seconds')
        # The number now belongs to some live process (a reused number): age
        # alone says the run that wrote the lock has ended.
        live =subprocess.Popen([sys.executable, '-c', 'import sys; sys.stdin.read()'],
                                stdin=subprocess.PIPE)
        try:
            self._write_lock(pid=live.pid, command='fha index',
                             host=socket.gethostname(), started=old)
            out = io.StringIO()
            # Where the system cannot say when a process started, age decides.
            with mock.patch.object(_lib, 'process_start_time', return_value=None), \
                    _lib.heavy_run_lock(self.root, 'fha lint', out=out):
                pass
            self.assertIn('Cleared an old lock', out.getvalue())
        finally:
            live.stdin.close()
            live.wait(timeout=30)

    def test_damaged_old_lock_is_cleared(self) -> None:
        self.lock.parent.mkdir(parents=True, exist_ok=True)
        self.lock.write_bytes(b'')
        past = time.time() - 600
        os.utime(self.lock, (past, past))
        out = io.StringIO()
        with _lib.heavy_run_lock(self.root, 'fha lint', out=out):
            pass
        self.assertIn('damaged lock file', out.getvalue())


class ReentryAndReleaseTests(_ArchiveCase):
    def test_nested_use_in_one_process_does_not_wait(self) -> None:
        out = io.StringIO()
        with _lib.heavy_run_lock(self.root, 'fha site', out=out):
            with _lib.heavy_run_lock(self.root, 'fha index', out=out, wait=False):
                self.assertTrue(self.lock.exists())
            # the inner exit must not let go of the outer hold
            self.assertTrue(self.lock.exists())
            held = json.loads(self.lock.read_text(encoding='utf-8'))
            self.assertEqual(held['command'], 'fha site')
        self.assertFalse(self.lock.exists())
        self.assertEqual(out.getvalue(), '')

    def test_guarded_command_calling_another_does_not_wait(self) -> None:
        calls = []

        @_lib.heavy_command('fha index')
        def inner(args):
            calls.append('index')
            return 0

        @_lib.heavy_command('fha site')
        def outer(args):
            calls.append('site')
            return inner(args)

        args = argparse.Namespace(root=str(self.root), no_wait=True)
        self.assertEqual(outer(args), 0)
        self.assertEqual(calls, ['site', 'index'])
        self.assertFalse(self.lock.exists())

    def test_error_releases_the_lock(self) -> None:
        with self.assertRaises(RuntimeError):
            with _lib.heavy_run_lock(self.root, 'fha index'):
                raise RuntimeError('boom')
        self.assertFalse(self.lock.exists())

    def test_ctrl_c_releases_the_lock(self) -> None:
        @_lib.heavy_command('fha lint')
        def interrupted(args):
            raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            interrupted(argparse.Namespace(root=str(self.root)))
        self.assertFalse(self.lock.exists())
        # and the next run takes it straight away
        with _lib.heavy_run_lock(self.root, 'fha index', wait=False):
            pass

    def test_no_empty_cache_folder_is_left_behind(self) -> None:
        with _lib.heavy_run_lock(self.root, 'fha index'):
            self.assertTrue((self.root / '.cache').is_dir())
        self.assertFalse((self.root / '.cache').exists())

    def test_no_archive_means_no_lock(self) -> None:
        ran = []

        @_lib.heavy_command('fha index')
        def command(args):
            ran.append(True)
            return 0

        with tempfile.TemporaryDirectory() as not_an_archive:
            self.assertEqual(command(argparse.Namespace(root=not_an_archive)), 0)
            self.assertFalse((Path(not_an_archive) / '.cache').exists())
        self.assertEqual(ran, [True])


class GuardedCommandsTests(_ArchiveCase):
    """Each long command waits for the lock, and --no-wait refuses at once."""

    # Written the way a person types them: the flag after the last word.
    COMMANDS = (
        ['index'],
        ['lint'],
        ['site'],
        ['photoindex'],
        ['photoindex', 'reconcile'],
        ['views', 'refresh'],
        ['normalize-links'],
        ['report'],
        ['reconcile'],
        ['places', 'lint'],
    )

    def _refuses(self, parser, argv, holder) -> None:
        args = parser.parse_args(argv)
        err = io.StringIO()
        with mock.patch('sys.stderr', err):
            code = args.func(args)
        self.assertEqual(code, _lib.EXIT_FAILURE)
        self.assertIn('`fha index`', err.getvalue())
        self.assertIn(f'process {holder.pid}', err.getvalue())

    def test_every_long_command_refuses_with_no_wait(self) -> None:
        import fha
        parser = fha.build_full_parser()
        holder = _start_holder(self.root, 'fha index')
        try:
            for words in self.COMMANDS:
                with self.subTest(command=' '.join(words)):
                    self._refuses(parser, words + ['--root', str(self.root), '--no-wait'], holder)
            with self.subTest(command='photoindex --no-wait reconcile'):
                self._refuses(parser, ['photoindex', '--root', str(self.root), '--no-wait',
                                       'reconcile'], holder)
        finally:
            _finish(holder)

    def test_ctrl_c_while_waiting_is_one_plain_line(self) -> None:
        ran = []

        @_lib.heavy_command('fha lint')
        def command(args):
            ran.append(True)
            return 0

        holder = _start_holder(self.root, 'fha index')
        try:
            err = io.StringIO()
            with mock.patch('sys.stderr', err), \
                    mock.patch.object(_lib.time, 'sleep', side_effect=KeyboardInterrupt):
                code = command(argparse.Namespace(root=str(self.root)))
            self.assertEqual(code, _lib.EXIT_FAILURE)
            self.assertEqual(ran, [])
            self.assertIn('Stopped waiting; nothing was done.', err.getvalue())
            self.assertNotIn('Traceback', err.getvalue())
            held = json.loads(self.lock.read_text(encoding='utf-8'))
            self.assertEqual(held['pid'], holder.pid)     # the holder's, untouched
        finally:
            _finish(holder)
        self.assertFalse(self.lock.exists())



class ScheduledRefreshTests(_ArchiveCase):
    """A nightly `fha index --catch-up --no-wait` from Task Scheduler or cron
    has no one at the keyboard: a busy night must end at once with exit 3 and
    no question, and the setup help must print even while a run is busy."""

    def _fha(self, *argv: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(TOOLS / 'fha.py'), *argv, '--root', str(self.root)],
            stdin=subprocess.DEVNULL, capture_output=True, text=True,
            encoding='utf-8', timeout=60)

    def test_unattended_run_skips_a_busy_night_at_once(self) -> None:
        for flag in ('--catch-up', '--changed'):   # a task set up before --catch-up
            with self.subTest(flag):
                holder = _start_holder(self.root, 'fha lint')
                try:
                    run = self._fha('index', flag, '--no-wait')
                finally:
                    _finish(holder)
                self.assertEqual(run.returncode, _lib.EXIT_FAILURE)
                self.assertIn('Nothing was done', run.stderr)
                self.assertNotIn('Traceback', run.stderr)
                self.assertEqual(run.stdout, '')

    def test_schedule_help_prints_while_another_run_is_busy(self) -> None:
        holder = _start_holder(self.root, 'fha lint')
        try:
            run = self._fha('index', '--schedule-help')
        finally:
            _finish(holder)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn('index --catch-up --no-wait', run.stdout)
        self.assertIn(str(self.root), run.stdout)

    def test_task_scheduler_boxes_are_filled_in(self) -> None:
        import index
        root = Path('D:/Genealogy/Family Archive')
        text = index.schedule_help_text(root, windows=True)
        self.assertIn(f'Program/script:  "{root / "fha.cmd"}"', text)
        self.assertIn('Add arguments:   index --catch-up --no-wait', text)
        self.assertIn(f'Start in:        {root}\n', text)
        self.assertIn('Disable', text)
        # The whole check is a second action of the same task, after the index.
        second = text.index('Add arguments:   lint --no-wait')
        self.assertGreater(second, text.index('index --catch-up --no-wait'))
        self.assertEqual(text.count('Create Basic Task'), 1)
        self.assertEqual(text.count(f'Start in:        {root}\n'), 2)
        self.assertIn('If you have this task already', text)

    def test_cron_line_quotes_the_folder_and_finds_python(self) -> None:
        import shlex

        import index
        root = Path('/home/ann/Family Archive')
        text = index.schedule_help_text(root, windows=False, python_dir='/usr/local/bin')
        self.assertIn(f'cd {shlex.quote(str(root))} '
                      '&& { PATH=/usr/local/bin:"$PATH" ./fha index --catch-up --no-wait; '
                      'PATH=/usr/local/bin:"$PATH" ./fha lint --no-wait; } '
                      '>/dev/null 2>&1', text)
        self.assertIn('crontab -e', text)

    @unittest.skipIf(os.name == 'nt', 'cron is for Mac and Linux')
    def test_the_cron_line_runs_the_index_and_then_the_check(self) -> None:
        import index
        root = self.root.parent / "Ann's Family Archive"
        root.mkdir()
        launcher = root / 'fha'
        # Stands in for the launcher: notes how it was called, and fails, as
        # `fha index` does when a record needs a look.
        launcher.write_text('#!/bin/sh\necho "$@" >> ran.txt\nexit 1\n', encoding='utf-8')
        launcher.chmod(0o755)
        text = index.schedule_help_text(root, windows=False, python_dir='/usr/local/bin')
        line = next(line for line in text.splitlines() if '30 2 * * * ' in line)
        subprocess.run(['/bin/sh', '-c', line.split('* * * ', 1)[1]], cwd='/', check=False)
        self.assertEqual((root / 'ran.txt').read_text(encoding='utf-8'),
                         'index --catch-up --no-wait\nlint --no-wait\n')


class ReusedNumberTests(_ArchiveCase):
    """A run killed hard leaves its lock; its number may then belong to
    another program, or to the next fha run itself."""

    def test_lock_naming_this_very_process_is_left_over(self) -> None:
        import socket
        self._write_lock(pid=os.getpid(), command='fha index', host=socket.gethostname(),
                         started='2026-12-04T09:00:00')
        out = io.StringIO()
        with _lib.heavy_run_lock(self.root, 'fha lint', wait=False, out=out):
            held = json.loads(self.lock.read_text(encoding='utf-8'))
            self.assertEqual(held['command'], 'fha lint')
        self.assertIn('Cleared a leftover lock', out.getvalue())

    def test_number_now_used_by_a_newer_program_is_left_over(self) -> None:
        import datetime
        import socket
        live = subprocess.Popen([sys.executable, '-c', 'import sys; sys.stdin.read()'],
                                stdin=subprocess.PIPE)
        try:
            if _lib.process_start_time(live.pid) is None:
                self.skipTest('this system cannot tell when a process started')
            earlier = datetime.datetime.now() - datetime.timedelta(minutes=30)
            self._write_lock(pid=live.pid, command='fha index', host=socket.gethostname(),
                             started=earlier.isoformat(timespec='seconds'))
            out = io.StringIO()
            with _lib.heavy_run_lock(self.root, 'fha lint', wait=False, out=out):
                pass
            self.assertIn('Cleared a leftover lock', out.getvalue())
        finally:
            live.stdin.close()
            live.wait(timeout=30)

    def test_real_holder_is_not_mistaken_for_a_newer_program(self) -> None:
        holder = _start_holder(self.root, 'fha index')
        try:
            with self.assertRaises(_lib.HeavyRunBusy):
                with _lib.heavy_run_lock(self.root, 'fha lint', wait=False):
                    pass
        finally:
            _finish(holder)


class ServeTests(_ArchiveCase):
    """The workbench never makes a web request wait minutes: when a long
    command holds the archive, the page says so plainly instead."""

    def setUp(self) -> None:
        super().setUp()
        import serve
        self.serve = serve
        config = _lib.load_fha_yaml(self.root, strict=True)
        self.state = serve.ServeState(self.root, config, 0)
        self.holder = _start_holder(self.root, 'fha index')
        self.addCleanup(_finish, self.holder)

    def _assert_busy(self, result) -> None:
        self.assertIsNotNone(result)
        self.assertFalse(result.ok)
        text = ' '.join(m.text for m in result.messages)
        self.assertIn('`fha index`', text)
        self.assertIn('try again when it finishes', text)

    def test_page_rebuild_says_who_is_busy(self) -> None:
        with mock.patch.object(self.serve.index_mod, 'build_index') as build:
            result = self.serve.ensure_snapshot(self.state)
        build.assert_not_called()
        self._assert_busy(result)

    def test_index_and_publish_buttons_say_who_is_busy(self) -> None:
        with mock.patch.object(self.serve.index_mod, 'build_index') as build:
            self._assert_busy(self.serve._verb_index(self.state, {}, False))
        build.assert_not_called()
        with mock.patch.object(self.state.site_mod, 'run_site') as run_site:
            self._assert_busy(self.serve._verb_publish(self.state, {}, False))
        run_site.assert_not_called()

    # -- pages over HTTP while another command holds the archive --

    def _http(self):
        from http.server import ThreadingHTTPServer
        httpd = ThreadingHTTPServer(('127.0.0.1', 0), self.serve._Handler)
        httpd.state = self.state
        self.state.port = httpd.server_address[1]
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()

        def stop():
            httpd.shutdown()
            httpd.server_close()
        self.addCleanup(stop)
        return httpd.server_address[1]

    def _get(self, port, path):
        import urllib.error
        import urllib.request
        try:
            with urllib.request.urlopen(f'http://127.0.0.1:{port}{path}', timeout=30) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def _old_snapshot(self) -> bytes:
        site = self.state.snapshot_dir
        (site / 'assets').mkdir(parents=True, exist_ok=True)
        (site / 'index.html').write_text(
            '<!doctype html><html><head></head><body><p>the family</p></body></html>',
            encoding='utf-8')
        css = b'body { color: black; }\n'
        (site / 'assets' / 'styles.css').write_bytes(css)
        # Built by this session, then a record changed: wants a rebuild.
        self.state.marker.write_text(f'{self.state.csrf_token}\n0\n', encoding='utf-8')
        self.state.pages_built_this_session = True       # as a real build sets it
        past = time.time() - 600
        os.utime(self.state.marker, (past, past))
        (self.root / 'notes').mkdir(exist_ok=True)
        (self.root / 'notes' / 'edited.md').write_text('# edited\n', encoding='utf-8')
        return css

    def test_pages_left_by_an_earlier_session_are_not_served(self) -> None:
        # Their buttons carry that session's security token and would fail.
        self._old_snapshot()
        self.state.marker.write_text('an-earlier-session\n0\n', encoding='utf-8')
        self.state.pages_built_this_session = False      # this session built none
        port = self._http()
        status, body = self._get(port, '/')
        self.assertEqual(status, 503)
        self.assertIn('reload this page when it finishes', body.decode('utf-8'))

    def test_a_new_session_still_gets_style_sheets_and_scripts(self) -> None:
        # /review and /inbox are drawn live with this session's token; they
        # need the snapshot's style sheets and scripts, which carry no token.
        css = self._old_snapshot()
        js = b'console.log("workbench");\n'
        (self.state.snapshot_dir / 'assets' / 'workbench.js').write_bytes(js)
        self.state.pages_built_this_session = False      # a session just started
        port = self._http()
        self.assertEqual(self._get(port, '/assets/styles.css'), (200, css))
        self.assertEqual(self._get(port, '/assets/workbench.js'), (200, js))
        self.assertEqual(self._get(port, '/')[0], 503)
        self.assertEqual(self._get(port, '/index.html')[0], 503)

    def test_existing_pages_keep_being_served_with_a_note(self) -> None:
        css = self._old_snapshot()
        port = self._http()
        with mock.patch.object(self.serve.index_mod, 'build_index') as build:
            status, body = self._get(port, '/')
            self.assertEqual(status, 200, body[:300])
            page = body.decode('utf-8')
            self.assertIn('the family', page)
            self.assertIn('may be out of date', page)
            self.assertIn('`fha index`', page)
            status, body = self._get(port, '/assets/styles.css')
            self.assertEqual((status, body), (200, css))
        build.assert_not_called()

    def test_review_page_is_not_blocked(self) -> None:
        # While `fha index` runs in a terminal, /review answers at once that
        # the index is being brought up to date: a decision saved meanwhile
        # is not in it yet, and would still be waiting in the queue.
        self._old_snapshot()
        port = self._http()

        def render(handler, template, data, **kw):
            handler._send(200, b'review page', 'text/html; charset=utf-8')

        with mock.patch.object(self.serve, 'gather_review', return_value={'items': []}) as gather, \
                mock.patch.object(self.serve._Handler, '_render_page', render), \
                mock.patch.object(self.serve, '_INDEX_WAIT_SECONDS', 0.5):
            started = time.monotonic()
            status, body = self._get(port, '/review')
        self.assertLess(time.monotonic() - started, 10)
        self.assertEqual(status, 503)
        self.assertIn(b'being brought up to date', body)
        gather.assert_not_called()

    def test_no_pages_yet_says_to_reload_later(self) -> None:
        port = self._http()
        status, body = self._get(port, '/')
        self.assertEqual(status, 503)
        text = body.decode('utf-8')
        self.assertIn('`fha index`', text)
        self.assertIn('reload this page when it finishes', text)

    def test_start_while_busy_says_pages_come_later(self) -> None:
        out = io.StringIO()
        with mock.patch('sys.stdout', out), \
                mock.patch.object(self.serve.index_mod, 'build_index') as build:
            self.serve._first_snapshot(self.state)
        build.assert_not_called()
        self.assertIn('`fha index`', out.getvalue())
        self.assertIn('ready once it finishes', out.getvalue())


class ServeSaveWhileBusyTests(_ArchiveCase):
    """A change saved in the workbench while a long command works elsewhere."""

    def setUp(self) -> None:
        super().setUp()
        import serve
        self.serve = serve
        config = _lib.load_fha_yaml(self.root, strict=True)
        self.state = serve.ServeState(self.root, config, 0)

    def _build_pages(self) -> None:
        """A real ensure_snapshot rebuild, with the site build itself stubbed."""
        site = self.state.snapshot_dir

        def run_site(*a, **kw):
            site.mkdir(parents=True, exist_ok=True)
            (site / 'index.html').write_text(
                '<html><body><p>the family</p></body></html>', encoding='utf-8')
            return self.serve.Result(ok=True, exit_code=0, data={'status': 'ok'})

        with mock.patch.object(self.serve.index_mod, 'build_index'), \
                mock.patch.object(self.state.site_mod, 'run_site', run_site):
            self.assertIsNotNone(self.serve.ensure_snapshot(self.state))

    def test_pages_this_session_built_still_show_after_a_save(self) -> None:
        self._build_pages()
        self.serve.invalidate_snapshot(self.state)     # what every save does
        holder = _start_holder(self.root, 'fha index')
        self.addCleanup(_finish, holder)
        cases = ServeTests('test_existing_pages_keep_being_served_with_a_note')
        cases.state, cases.serve = self.state, self.serve
        cases.addCleanup = self.addCleanup
        port = cases._http()
        status, body = cases._get(port, '/')
        self.assertEqual(status, 200, body[:300])
        self.assertIn('may be out of date', body.decode('utf-8'))

    def test_a_save_skipped_while_busy_is_indexed_once_free(self) -> None:
        sid = 's-2b3c4d5e6f'
        written = str(self.root / 'sources' / 'other' / f'a-note_{sid}.md')
        holder = _start_holder(self.root, 'fha index')
        try:
            result = self.serve.Result(ok=True, exit_code=0, data={'source_id': sid})
            result.changed = [written]
            with mock.patch.object(self.serve.index_mod, 'update_index') as update, \
                    mock.patch.object(self.serve.index_mod, 'build_index') as build:
                self.serve._reindex_after(self.state, 'source.note', result)
            update.assert_not_called()
            build.assert_not_called()
            self.serve.invalidate_snapshot(self.state)
        finally:
            _finish(holder)

        # The other run has finished, and its index looks fresh: it read the
        # note's file after the save. The save must still be indexed, by one
        # targeted update naming the file it wrote, never a full rebuild (#699).
        class _Conn:
            def close(self):
                pass

        done = self.serve.Result(ok=True, exit_code=0, data={'mode': 'targeted'})
        with mock.patch.object(self.serve, 'open_index_db', return_value=_Conn()), \
                mock.patch.object(self.serve.index_mod, 'update_index',
                                  return_value=done) as update, \
                mock.patch.object(self.serve.index_mod, 'build_index') as build, \
                mock.patch.object(self.state.site_mod, 'run_site', return_value=self.serve.Result(
                    ok=True, exit_code=0, data={'status': 'ok'})), \
                mock.patch.object(self.serve, '_counts', return_value=(0, 0)):
            self.serve.ensure_snapshot(self.state)
        update.assert_called_once()
        self.assertEqual(update.call_args.kwargs['paths'], [written])
        build.assert_not_called()
        self.assertEqual(self.state.pending_reindex, [])


    def test_a_full_rebuild_settles_skipped_saves(self) -> None:
        """A full rebuild covers what a skipped save needed: the next page
        load must not run a second one (minutes on a large archive)."""
        holder = _start_holder(self.root, 'fha index')
        try:
            result = self.serve.Result(ok=True, exit_code=0, data={'source_id': 's-2b3c4d5e6f'})
            self.serve._reindex_after(self.state, 'source.note', result)
        finally:
            _finish(holder)
        self.assertEqual(len(self.state.pending_reindex), 1)
        ok = self.serve.Result(ok=True, exit_code=0)
        for rebuild in (lambda: self.serve._verb_index(self.state, {}, False),
                        lambda: self.serve._reindex_after(
                            self.state, 'person.note', self.serve.Result(ok=True, exit_code=0))):
            self.state.pending_reindex.append(('source', {'source_id': 's-2b3c4d5e6f'}))
            with mock.patch.object(self.serve.index_mod, 'build_index', return_value=ok):
                rebuild()
            self.assertEqual(self.state.pending_reindex, [])


class ServeStartCtrlCTests(_ArchiveCase):
    def test_ctrl_c_while_start_waits_is_one_plain_line(self) -> None:
        import serve
        holder = _start_holder(self.root, 'fha index')     # and no index yet
        try:
            with mock.patch.object(_lib.time, 'sleep', side_effect=KeyboardInterrupt), \
                    mock.patch('sys.stderr', io.StringIO()):
                result = serve.run_serve_preflight(self.root, port=0)
            self.assertFalse(result.ok)
            self.assertEqual(result.exit_code, _lib.EXIT_FAILURE)
            self.assertIn('Stopped waiting; nothing was done.',
                          ' '.join(m.text for m in result.messages))
        finally:
            _finish(holder)
        self.assertFalse(self.lock.exists())


class ReorganizeTests(unittest.TestCase):
    """`fha reorganize --apply` asks before moving files; the question must
    not hold up everyone else's runs while it waits for an answer."""

    def setUp(self) -> None:
        from tests import test_reorganize as tr
        import reorganize
        self.reorganize = reorganize
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.archive = tr._make_archive(Path(self._tmp.name))
        self.loose = tr._write_file(self.archive, f'documents/thing_{tr.SID_A}.pdf')
        tr._write_record(self.archive, tr.SID_A, 'census',
                         [f'documents/thing_{tr.SID_A}.pdf'])
        self.lock = _lib.heavy_run_lock_path(self.archive)
        patcher = mock.patch.object(_lib, 'HEAVY_RUN_POLL_SECONDS', 0.05)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _run(self, *extra: str, answer: str = 'y', seen: list | None = None) -> tuple[int, str]:
        import fha

        def prompt(message):
            if seen is not None:
                seen.append(self.lock.exists())
            return answer

        err = io.StringIO()
        with mock.patch.object(self.reorganize, '_stdin_is_interactive', return_value=True), \
                mock.patch.object(self.reorganize, '_prompt', prompt), \
                mock.patch('sys.stderr', err), mock.patch('sys.stdout', io.StringIO()):
            code = fha.main(['reorganize', '--apply', '--root', str(self.archive), *extra])
        return code, err.getvalue()

    def test_the_question_holds_no_lock(self) -> None:
        seen: list = []
        self._run(answer='n', seen=seen)
        self.assertEqual(seen, [False])

    def test_moves_wait_for_another_run_and_no_wait_refuses(self) -> None:
        holder = _start_holder(self.archive, 'fha index')
        try:
            code, err = self._run('--no-wait')
            self.assertNotEqual(code, 0)
            self.assertIn('`fha index`', err)
            self.assertTrue(self.loose.exists(), 'nothing may move while another run works')
        finally:
            _finish(holder)


class DoctorTests(_ArchiveCase):
    def test_doctor_skips_its_lint_pass_while_another_run_works(self) -> None:
        import doctor
        holder = _start_holder(self.root, 'fha index')
        try:
            out = io.StringIO()
            with mock.patch('sys.stdout', out), mock.patch('sys.stderr', io.StringIO()), \
                    mock.patch('lint.run_lint_silent') as silent:
                doctor._standalone_main(['--root', str(self.root)])
            silent.assert_not_called()
            self.assertIn('`fha index`', out.getvalue())
        finally:
            _finish(holder)


if __name__ == '__main__':
    unittest.main()
