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
            with _lib.heavy_run_lock(self.root, 'fha lint', out=out):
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

    COMMANDS = (
        ['index'],
        ['lint'],
        ['site'],
        ['photoindex'],
        ['photoindex', 'reconcile'],
        ['views', 'refresh'],
        ['normalize-links'],
    )

    def test_every_long_command_refuses_with_no_wait(self) -> None:
        import fha
        parser = fha.build_full_parser()
        holder = _start_holder(self.root, 'fha index')
        try:
            for words in self.COMMANDS:
                with self.subTest(command=' '.join(words)):
                    argv = words[:1] + ['--root', str(self.root), '--no-wait'] + words[1:]
                    if words == ['views', 'refresh']:
                        argv = ['views', 'refresh', '--root', str(self.root), '--no-wait']
                    args = parser.parse_args(argv)
                    err = io.StringIO()
                    with mock.patch('sys.stderr', err):
                        code = args.func(args)
                    self.assertEqual(code, _lib.EXIT_FAILURE)
                    self.assertIn('`fha index`', err.getvalue())
                    self.assertIn(f'process {holder.pid}', err.getvalue())
        finally:
            _finish(holder)


if __name__ == '__main__':
    unittest.main()
