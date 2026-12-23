"""Tests for tools/turns.py: one fha command at a time changes an archive.

What the owner gets: he and his assistants can have fha at work in the same
archive, and nobody's edit is lost. Without this, two commands that change one
person at the same moment keep only the later edit, while both say it is saved.

The commands are real ones, on copies of example-archive, and in processes of
their own where that matters. tests/test_undo_commands.py checks for every
command there is whether it takes a turn.
"""

import builtins
import contextlib
import errno
import io
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
TOOLS = HERE.parent / 'tools'
for folder in (HERE.parent, TOOLS, HERE):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

import _lib  # noqa: E402
import serve  # noqa: E402
import turns  # noqa: E402
from _lib import load_fha_yaml  # noqa: E402
from test_undo_commands import (  # noqa: E402
    JAMES_RECORD, SUGGESTED, THOMAS, THOMAS_RECORD, Keyboard, act, make_archive, run, tree,
)

TAG = f'person tag {THOMAS} --add farmer'     # three that change the same record
AKA = f'person aka {THOMAS} --add "Tom Hartley"'
SEX = f'person set-sex {THOMAS} unknown'

# Runs an fha command that stops just before it puts its first record in place,
# says so, and goes on when it is sent a line.
STOPS_AT_A_RECORD = """
import sys
sys.path.insert(0, sys.argv[1])
import fha
stopped = False
def listen(event, args):
    global stopped
    if event == 'os.rename' and str(args[1]).endswith('.md') and not stopped:
        stopped = True
        print('writing', flush=True)
        sys.stdin.readline()
sys.addaudithook(listen)
sys.exit(fha.main(sys.argv[2:]))
"""

# Has the lock that `fha index` takes, until it is sent something.
A_LONG_RUN = """
import sys
sys.path.insert(0, sys.argv[1])
import _lib
with _lib.heavy_run_lock(sys.argv[2], 'fha index'):
    print('ready', flush=True)
    sys.stdin.read()
"""


class Turns(unittest.TestCase):
    """An archive of its own for each test, with nothing in it."""

    @classmethod
    def setUpClass(cls) -> None:
        folder = tempfile.TemporaryDirectory(prefix='fha-undo-test-', ignore_cleanup_errors=True)
        cls.addClassCleanup(folder.cleanup)
        cls.top = Path(folder.name)

    def setUp(self) -> None:
        self.archive = self.top / self.id().rsplit('.', 1)[-1][:60]
        self.lock = self.archive / '.cache' / 'writing.lock'
        self.make()

    def make(self) -> None:
        self.archive.mkdir()
        (self.archive / 'fha.yaml').write_text('archive_name: Hartley\n', encoding='utf-8')

    def in_a_minute(self, seconds: float):
        """How long a command waits, for a test that will not sit through it."""
        return mock.patch.object(turns, 'WAIT_SECONDS', seconds)

    @contextlib.contextmanager
    def somebody_at_work(self, command: str = f'fha {TAG}'):
        """Another command has its turn. (The lock is one of this process, but
        the computer tells them apart like two processes.)"""
        other = turns._Turn(self.archive, command)
        self.assertTrue(other.take())
        try:
            yield other
        finally:
            other.let_go()

    def would_wait(self) -> str | None:
        """What another command is told that will not wait, if it has to."""
        other = turns._Turn(self.archive, 'fha claim')
        try:
            return other.wait(0)
        finally:
            other.let_go()


class WithRecords(Turns):
    """A copy of the example archive for each test, with its index made."""

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.ready = make_archive(cls.top)

    def make(self) -> None:
        shutil.copytree(self.ready, self.archive)

    def start(self, words: str, script: str = '') -> subprocess.Popen:
        """Start a command in a process of its own."""
        how = ['-c', script, str(TOOLS)] if script else [str(TOOLS / 'fha.py')]
        process = subprocess.Popen(
            [sys.executable, *how, *shlex.split(words), '--root', str(self.archive)],
            cwd=self.archive, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, encoding='utf-8')
        self.addCleanup(self.stop, process)
        return process

    def start_and_stop_at_a_record(self, words: str) -> subprocess.Popen:
        process = self.start(words, STOPS_AT_A_RECORD)
        while (line := process.stdout.readline()) != 'writing\n':
            self.assertTrue(line, process.stderr.read)
        return process

    @staticmethod
    def stop(process: subprocess.Popen) -> None:
        if process.poll() is None:
            process.kill()
        process.wait(timeout=60)
        for pipe in (process.stdin, process.stdout, process.stderr):
            pipe.close()

    def end(self, process: subprocess.Popen, send: str = '') -> None:
        """Let a command go on to its end, which must be a good one."""
        with process.stdin:
            process.stdin.write(send)
        said = process.stdout.read() + process.stderr.read()
        self.assertLess(process.wait(timeout=120), 2, said)

    def record(self) -> str:
        return (self.archive / THOMAS_RECORD).read_text(encoding='utf-8')


class TestNobodysEditIsLost(WithRecords):
    def test_three_commands_change_the_same_person(self):
        """The first has read his record and not written it yet: the worst
        moment for another to go ahead. Both others get their turn."""
        first = self.start_and_stop_at_a_record(TAG)
        others = [self.start(AKA), self.start(SEX)]
        heard = [other.stderr.readline() for other in others]
        self.end(first, '\n')
        for other in others:
            self.end(other)
        text = self.record()
        for edit in ('Freemason, farmer]', 'Tom Hartley', '\nsex: unknown\n'):
            self.assertIn(edit, text)
        for line in heard:
            self.assertRegex(line, rf'^Another fha command \(`fha {TAG} --root .*`\) is still working '
                                   r'in this archive\. This one starts by itself when that is done\.$')
        self.assertFalse(self.lock.exists())

    def test_one_that_is_killed_leaves_nothing_locked(self):
        first = self.start_and_stop_at_a_record(TAG)
        self.assertIsNotNone(self.would_wait())
        first.kill()
        first.wait(timeout=60)
        with self.in_a_minute(10):
            code, said = run(self.archive, SEX)
        self.assertEqual((code, 'nother fha command' in said), (0, False), said)
        self.assertIn('\nsex: unknown\n', self.record())
        self.assertFalse(self.lock.exists())


class TestWaiting(WithRecords):
    def test_after_a_minute_it_stops(self):
        before = tree(self.archive)
        with self.somebody_at_work(), self.in_a_minute(0.3):
            code, said = run(self.archive, SEX)
            self.assertEqual(code, 3, said)
            self.assertEqual(said.splitlines(), [
                f'Another fha command (`fha {TAG}`) is still working in this archive. This one '
                'starts by itself when that is done.',
                f'Nothing was changed. After a minute another fha command (`fha {TAG}`) is still '
                'working in this archive. Try again when that is done.'])
        self.assertEqual(tree(self.archive), before)
        self.assertEqual(run(self.archive, SEX)[0], 0)

    def test_or_at_once_with_no_wait(self):
        with self.somebody_at_work():
            code, said = run(self.archive, 'normalize-links --write --no-wait')
        self.assertEqual(code, 3, said)
        self.assertRegex(said, r'^Nothing was changed\. Another fha command .* Try again when')

    def test_ctrl_c(self):
        before = tree(self.archive)
        with self.somebody_at_work(), mock.patch.object(turns.time, 'sleep',
                                                         side_effect=KeyboardInterrupt):
            code, said = run(self.archive, SEX)
        self.assertEqual(code, 3, said)
        self.assertTrue(said.endswith('Stopped waiting; nothing was done.\n'), said)
        self.assertEqual(tree(self.archive), before)

    def test_what_never_waits(self):
        """Reading, previewing, the index and the site."""
        with self.somebody_at_work(), self.in_a_minute(0):
            for words in (f'find {THOMAS}', 'index', 'site --dry-run', 'lint', 'undo --list',
                          f'{SEX} --dry-run', f'set-aside {THOMAS} --reason "Not family."'):
                with self.subTest(words):
                    _code, said = run(self.archive, words)
                    self.assertNotIn('nother fha command', said)

    def test_a_command_inside_another_is_part_of_its_turn(self):
        with turns.my_turn(['process'], archive_root=self.archive) as refused:
            self.assertIsNone(refused)
            with self.in_a_minute(0):
                self.assertEqual(run(self.archive, SEX)[0], 0)
            self.assertIsNotNone(self.would_wait())
        self.assertIsNone(self.would_wait())

    def test_the_question_it_is_kept_waiting_by_is_named(self):
        heard = []

        def readline(keyboard, *args):
            heard.append(self.would_wait())
            return super(Keyboard, keyboard).readline(*args)
        code, said = run(self.archive, 'views brackets --fix-promote', 'n\n', lambda _archive:
                         mock.patch.object(Keyboard, 'readline', readline, create=True))
        self.assertLess(code, 2, said)
        self.assertEqual(len(heard), 1, said)
        self.assertIn('is waiting for an answer to "Apply? [y/N]". Try again when that is done.',
                      heard[0])

    def test_an_undo_asks_first(self):
        """His question is about a change that is there in any case, and the
        undo looks at every file again when he has answered."""
        self.assertEqual(run(self.archive, SEX)[0], 0)
        heard = []

        def readline(keyboard, *args):
            heard.append(self.would_wait())
            return super(Keyboard, keyboard).readline(*args)
        with self.somebody_at_work() as other, self.in_a_minute(0):
            after = tree(self.archive)
            code, said = run(self.archive, 'undo --yes')
            self.assertEqual(code, 3, said)
            self.assertIn('Nothing was changed. Another fha command', said)
            self.assertEqual(tree(self.archive), after)
            other.let_go()
            code, said = run(self.archive, 'undo', 'y\n', lambda _archive:
                             mock.patch.object(Keyboard, 'readline', readline, create=True))
            self.assertEqual(code, 0, said)
        self.assertEqual(heard, [None])
        self.assertIn('\nsex: M\n', self.record())


class TestALongRun(WithRecords):
    """`fha index` and the like have a lock of their own."""

    def test_a_command_that_waits_for_one_lets_others_write(self):
        path = self.archive / JAMES_RECORD
        path.write_text(path.read_text(encoding='utf-8') + '\nBorn at home [S-fd4567890e].\n',
                        encoding='utf-8')
        long_run = subprocess.Popen(
            [sys.executable, '-c', A_LONG_RUN, str(TOOLS), str(self.archive)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(self.stop, long_run)
        self.assertEqual(long_run.stdout.readline(), 'ready\n')
        writer = self.start('normalize-links --write')
        self.assertIn('Another fha command is already working on this archive: `fha index`',
                      writer.stderr.readline())
        with self.in_a_minute(10):
            code, said = run(self.archive, SEX)
        self.assertLess(code, 2, said)
        self.assertNotIn('nother fha command (', said)
        self.end(long_run)
        self.end(writer)
        self.assertIn('\nsex: unknown\n', self.record())
        self.assertIn('Born at home [[s-fd4567890e]].', path.read_text(encoding='utf-8'))
        self.assertFalse(self.lock.exists())


class TestTheWorkbench(WithRecords):
    def setUp(self) -> None:
        super().setUp()
        if serve.jinja2 is None:
            self.skipTest('the workbench needs Jinja')

    REVIEW = {'claim_id': SUGGESTED, 'status': 'accepted'}

    def test_an_action_waits_too(self):
        before = tree(self.archive)
        with self.somebody_at_work(), self.in_a_minute(0.3):
            code, said = act(self.archive, 'claim.review', self.REVIEW)
            self.assertEqual(code, 3, said)
            self.assertIn(f'Nothing was changed. After a minute another fha command (`fha {TAG}`)', said)
            code, said = act(self.archive, 'upload', {'filename': 'a.txt', 'data': b'a'})
            self.assertEqual(code, 3, said)
            self.assertEqual(tree(self.archive), before)
            state = serve.ServeState(self.archive, load_fha_yaml(self.archive), 0)
            _status, answer = serve.run_api_run(state, 'claim.review', self.REVIEW, dry_run=True)
            self.assertTrue(answer['ok'], answer)
        self.assertEqual(act(self.archive, 'claim.review', self.REVIEW)[0], 0)
        self.assertNotEqual(tree(self.archive), before)

    def test_a_command_waits_for_an_action(self):
        heard = []

        def recording(*args, **more):
            heard.append(self.would_wait())
            return contextlib.nullcontext(mock.Mock(notice=None))
        with mock.patch.object(serve.undo_mod, 'recording', recording):
            self.assertEqual(act(self.archive, 'claim.review', self.REVIEW)[0], 0)
        self.assertRegex(heard[0], rf'nother fha command \(`fha claim {SUGGESTED} --status accepted')


class TestTheLockItself(Turns):
    def test_it_leaves_nothing_behind(self):
        with turns.my_turn(['claim'], archive_root=self.archive) as refused:
            self.assertIsNone(refused)
            self.assertTrue(self.lock.exists())
        self.assertFalse(self.lock.parent.exists())
        self.assertEqual(run(self.archive, 'person set-sex p-0000000000 F')[0], 1)
        self.assertFalse(self.lock.parent.exists())

    def test_where_there_can_be_no_lock_nobody_waits(self):
        with (self.somebody_at_work(), self.in_a_minute(0),
              mock.patch.object(turns._Turn, '_lock', side_effect=OSError(errno.ENOLCK, 'no locks')),
              turns.my_turn(['claim'], archive_root=self.archive) as refused):
            self.assertIsNone(refused)

    def test_nor_where_the_file_cannot_be_made(self):
        """A .cache that is a link to a drive that is not there, or a folder
        nobody may write in. While another command makes or removes the file
        it looks the same, so that is only sure after a few seconds."""
        with (mock.patch.object(turns.os, 'open', side_effect=FileNotFoundError),
              mock.patch.object(turns, '_LOOK_AGAIN_SECONDS', 0),
              mock.patch.object(turns.time, 'monotonic', side_effect=iter(range(1, 99))),
              turns.my_turn(['claim'], archive_root=self.archive) as refused):
            self.assertIsNone(refused)

    def test_a_question_is_over_once_it_is_answered(self):
        ask = builtins.input
        with turns.my_turn(['process'], archive_root=self.archive):
            with (mock.patch.object(sys, 'stdin', Keyboard('y\n')),
                  contextlib.redirect_stdout(io.StringIO())):
                self.assertEqual(input('Move it? '), 'y')
            self.assertIn('is still working in this archive', self.would_wait())
        self.assertIs(builtins.input, ask)

    def test_one_that_does_not_get_its_turn_back_stops(self):
        """After it has let others write while it waited for a long run."""
        with turns.my_turn(['reorganize', '--apply'], archive_root=self.archive), self.in_a_minute(0):
            with self.assertRaisesRegex(_lib.HeavyRunBusy, '^Nothing was changed. Another fha command'):
                with _lib.while_waiting_for_a_long_run():
                    other = turns._Turn(self.archive, 'fha claim')
                    self.assertTrue(other.take())
            other.let_go()

    def test_another_thread_does_not_let_go_of_it(self):
        with turns.my_turn(['process'], archive_root=self.archive):
            with mock.patch.object(turns.threading, 'get_ident', return_value=-1):
                with _lib.while_waiting_for_a_long_run():
                    self.assertIsNotNone(self.would_wait())
        self.assertIsNone(self.would_wait())


if __name__ == '__main__':
    unittest.main()
