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
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
TOOLS = HERE.parent / 'tools'
for folder in (HERE.parent, TOOLS, HERE):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

import _lib  # noqa: E402
import serve  # noqa: E402
import site_snapshot  # noqa: E402
import turns  # noqa: E402
from _cdp import Cdp  # noqa: E402  (one Chrome for the whole run)
from _lib import load_fha_yaml  # noqa: E402
from test_undo_commands import (  # noqa: E402
    JAMES_RECORD, SUGGESTED, THOMAS, THOMAS_RECORD, Keyboard, act, make_archive, run, tree,
)

TAG = f'person tag {THOMAS} --add farmer'     # three that change the same record
AKA = f'person aka {THOMAS} --add "Tom Hartley"'
SEX = f'person set-sex {THOMAS} unknown'
STOP = 'taskkill /F /T /PID' if os.name == 'nt' else 'kill'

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

# Runs an fha command for which a minute is soon over.
SHORT_MINUTES = """
import sys
sys.path.insert(0, sys.argv[1])
import fha, turns
turns.A_MINUTE = 0.2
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


class Clock:
    """Time that passes only while a command waits for its turn, so that no test
    has to sit through it. `at` is what happens after so many seconds."""

    def __init__(self, at: dict) -> None:
        self.began = self.now = time.time()
        self.at = {self.began + seconds: do for seconds, do in at.items()}

    def time(self) -> float:
        return self.now

    monotonic = time

    def waited(self) -> int:
        return round(self.now - self.began)

    def sleep(self, seconds: float) -> None:
        self.now += seconds
        for when in sorted(self.at):
            if when <= self.now:
                self.at.pop(when)()
        if self.now > self.began + 3600:
            raise AssertionError('it waits for ever')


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

    @contextlib.contextmanager
    def clock(self, at: dict | None = None):
        """The time for whoever waits (see `Clock`)."""
        clock = Clock(at or {})
        with mock.patch.multiple(turns, time=clock, _LOOK_AGAIN_SECONDS=1):
            yield clock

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

    @staticmethod
    def about(other: turns._Turn, asks: str | None = None) -> str:
        """What he reads about the command that is at work."""
        return (f'Another fha command is {f"waiting for an answer to {asks}" if asks else "still working in this archive"}: '
                f'`{other.info["command"]}` (process {os.getpid()}), started today at {other.info["started"][11:16]}.')

    def would_wait(self) -> str | None:
        """What another command is told that will not wait, if it has to."""
        other = turns._Turn(self.archive, 'fha claim', at_most=0)
        try:
            return other.wait()
        finally:
            other.let_go()

    def until_nobody_is_at_work(self) -> None:
        """Another process has let go of the archive, or is just doing it."""
        until = time.monotonic() + 30
        while why := self.would_wait():
            self.assertLess(time.monotonic(), until, why)
            time.sleep(0.05)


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

    def end(self, *processes: subprocess.Popen, send: str = '') -> None:
        """Let commands go on to their end, which must be a good one. All are
        listened to at once: one that nobody reads stops when it has said a few
        thousand letters, and with the archive to itself it holds up the rest."""
        with ThreadPoolExecutor(len(processes)) as pool:
            for process, said in [(p, pool.submit(p.communicate, send, timeout=120)) for p in processes]:
                said = ''.join(said.result())
                self.assertLess(process.returncode, 2, said)

    def record(self) -> str:
        return (self.archive / THOMAS_RECORD).read_text(encoding='utf-8')


class TestNobodysEditIsLost(WithRecords):
    def test_three_commands_change_the_same_person(self):
        """The first has read his record and not written it yet: the worst
        moment for another to go ahead. It takes its time, and both others
        get their turn after it."""
        first = self.start_and_stop_at_a_record(TAG)
        others = [self.start(AKA, SHORT_MINUTES), self.start(SEX, SHORT_MINUTES)]
        busy = (rf'Another fha command is still working in this archive: `fha {TAG} --root .*` '
                r'\(process \d+\), started today at \d\d:\d\d\.')
        for other in others:
            self.assertRegex(other.stderr.readline(), f'^{busy} This one starts by itself when that is done')
            minutes = 0
            while minutes < 5:
                line = other.stderr.readline()
                self.assertRegex(line, rf'^Still waiting after \d+ minutes?\. {busy} If it hangs, press '
                                       rf'Ctrl\+C in its window, or run `{STOP} \d+`\.')
                minutes = int(line.split()[3])
        self.end(first, *others, send='\n')
        text = self.record()
        for edit in ('Freemason, farmer]', 'Tom Hartley', '\nsex: unknown\n'):
            self.assertIn(edit, text)
        self.assertFalse(self.lock.exists())

    def test_one_that_is_killed_leaves_nothing_locked(self):
        first = self.start_and_stop_at_a_record(TAG)
        self.assertIsNotNone(self.would_wait())
        first.kill()
        first.wait(timeout=60)
        self.until_nobody_is_at_work()
        code, said = run(self.archive, SEX)
        self.assertEqual((code, 'nother fha command' in said), (0, False), said)
        self.assertIn('\nsex: unknown\n', self.record())
        self.assertFalse(self.lock.exists())


class TestWaiting(WithRecords):
    ITSELF = 'This one starts by itself when that is done. Press Ctrl+C to stop waiting.'
    HANGS = f'If it hangs, press Ctrl+C in its window, or run `{STOP} {os.getpid()}`.'

    def asks(self, other, question='Apply? [y/N]'):
        """The command that is at work asks something, or has its answer."""
        return lambda: other.note(asks=question, asked=question and turns.time.time())

    def test_it_waits_as_long_as_the_other_one_works(self):
        """In a big archive an index of everything took 13 minutes."""
        with self.somebody_at_work() as other, self.clock({13 * 60 + 5: other.let_go}) as clock:
            code, said = run(self.archive, SEX)
        self.assertEqual((code, clock.waited()), (0, 785), said)
        self.assertIn('\nsex: unknown\n', self.record())
        works = self.about(other)
        self.assertEqual(said.splitlines()[:14], [
            f'{works} {self.ITSELF}', f'Still waiting after 1 minute. {works} {self.HANGS}',
            *(f'Still waiting after {n} minutes. {works} {self.HANGS}' for n in range(2, 14))])

    def test_but_not_for_an_answer_that_nobody_gives(self):
        before = tree(self.archive)
        with self.somebody_at_work() as other, self.clock({200: self.asks(other)}) as clock:
            code, said = run(self.archive, SEX)
            self.assertEqual((code, clock.waited()), (3, 260), said)
            asks = self.about(other, '"Apply? [y/N]"')
            nobody = (f'Nothing was changed. {asks} Nobody has answered for over a minute. '
                      'Answer it in its window, or close that window. Then try again.')
            self.assertEqual(said.splitlines()[-3:], [
                f'{asks} {self.ITSELF}', f'Still waiting after 4 minutes. {asks} {self.HANGS}', nobody])
            # One that comes later does not wait another minute for that.
            clock.began = clock.now
            code, said = run(self.archive, SEX)
            self.assertEqual((code, clock.waited(), said), (3, 0, nobody + '\n'))
        self.assertEqual(tree(self.archive), before)

    def test_each_question_has_a_minute_of_its_own(self):
        with self.somebody_at_work() as other, self.clock({
                10: self.asks(other), 60: self.asks(other, None), 65: self.asks(other), 120: self.asks(other, None),
                400: other.let_go}) as clock:
            code, said = run(self.archive, SEX)
        self.assertEqual((code, clock.waited()), (0, 400), said)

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
        with self.somebody_at_work(), self.clock():
            for words in (f'find {THOMAS}', 'index', 'site --dry-run', 'lint', 'undo --list',
                          f'{SEX} --dry-run', f'set-aside {THOMAS} --reason "Not family."'):
                with self.subTest(words):
                    _code, said = run(self.archive, words)
                    self.assertNotIn('nother fha command', said)

    def test_a_command_inside_another_is_part_of_its_turn(self):
        with turns.my_turn(['process'], archive_root=self.archive) as refused:
            self.assertIsNone(refused)
            with self.clock():
                self.assertEqual(run(self.archive, SEX)[0], 0)
            self.assertIsNotNone(self.would_wait())
        self.assertIsNone(self.would_wait())

    def test_the_question_it_is_kept_waiting_by_is_named(self):
        heard = []

        def readline(keyboard, *args):
            with self.clock() as clock:
                heard.extend([self.would_wait(), turns._Turn(self.archive, 'fha claim').wait(), clock.waited()])
            return super(Keyboard, keyboard).readline(*args)
        code, said = run(self.archive, 'views brackets --fix-promote', 'n\n', lambda _archive:
                         mock.patch.object(Keyboard, 'readline', readline, create=True))
        self.assertLess(code, 2, said)
        self.assertEqual(len(heard), 3, said)
        asks = r'^Nothing was changed\. Another fha command is waiting for an answer to "Apply\? \[y/N\]": `fha views'
        self.assertRegex(heard[0], f'{asks}.* Try again when that is done')
        self.assertRegex(heard[1], f'{asks}.* Nobody has answered for over a minute')
        self.assertAlmostEqual(heard[2], 60, delta=1)

    def test_an_undo_asks_first(self):
        """His question is about a change that is there in any case, and the
        undo looks at every file again when he has answered."""
        self.assertEqual(run(self.archive, SEX)[0], 0)
        heard = []

        def readline(keyboard, *args):
            heard.append(self.would_wait())
            return super(Keyboard, keyboard).readline(*args)
        with self.somebody_at_work() as other:
            after = tree(self.archive)
            code, said = run(self.archive, 'undo --yes --no-wait')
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
        self.until_nobody_is_at_work()
        code, said = run(self.archive, SEX)
        self.assertLess(code, 2, said)
        self.assertNotIn('is still working in this archive', said)
        # And while it waits to have its turn back, nobody waits for the long run's lock.
        with self.somebody_at_work():
            self.end(long_run)
            self.assertIn('Another fha command is still working in this archive', writer.stderr.readline())
            with _lib.heavy_run_lock_or_busy(self.archive, 'fha index') as busy:
                self.assertFalse(busy)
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

    def state(self) -> serve.ServeState:
        return serve.ServeState(self.archive, load_fha_yaml(self.archive), 0)

    def test_an_action_waits_too(self):
        """But a button that he has pressed does not hang: it answers after a minute."""
        before = tree(self.archive)
        with self.somebody_at_work() as other:
            works = self.about(other).replace('Another', 'another')
            for action, args in (('claim.review', self.REVIEW), ('upload', {'filename': 'a.txt', 'data': b'a'})):
                with self.subTest(action), self.clock() as clock:
                    code, said = act(self.archive, action, args)
                    self.assertEqual((code, clock.waited()), (3, 60), said)
                    self.assertIn(f'Nothing was changed. After a minute {works} Try again when that is done.', said)
                    self.assertNotIn('Ctrl+C', said)
            self.assertEqual(tree(self.archive), before)
            _status, answer = serve.run_api_run(self.state(), 'claim.review', self.REVIEW, dry_run=True)
            self.assertTrue(answer['ok'], answer)
        self.assertEqual(act(self.archive, 'claim.review', self.REVIEW)[0], 0)
        self.assertNotEqual(tree(self.archive), before)

    def test_a_command_waits_for_an_action(self):
        heard = []

        def recording(*args, **more):
            heard.append(self.would_wait())
            return contextlib.nullcontext(mock.Mock(notice=None))
        with mock.patch.object(serve.undo_log, 'recording', recording):
            self.assertEqual(act(self.archive, 'claim.review', self.REVIEW)[0], 0)
        self.assertRegex(heard[0], f'nother fha command is still working in this archive: '
                                   f'`fha claim {SUGGESTED} --status accepted')

    def test_a_click_never_has_one_lock_while_it_waits_for_the_other(self):
        """The workbench has a lock of its own, for minutes while it brings the
        index of a big archive up to date. A click that waited for that with
        the archive to itself held up every command there is."""
        state = self.state()

        def waits_for(text: str) -> None:
            until = time.monotonic() + 30
            while text not in ''.join(state.waiting.values()):
                self.assertLess(time.monotonic(), until, state.waiting)
                time.sleep(0.02)
        with ThreadPoolExecutor(1) as pool:
            with state.lock:
                click = pool.submit(serve.run_api_run, state, 'claim.review', self.REVIEW, False)
                waits_for('The workbench is still bringing the search index up to date.')
                time.sleep(0.5)
                self.assertIsNone(self.would_wait())
            self.assertTrue(click.result(timeout=120)[1]['ok'])
            with self.somebody_at_work() as other:
                click = pool.submit(serve.run_api_run, state, 'claim.review', {**self.REVIEW, 'status': 'disputed'}, False)
                waits_for(f'{self.about(other)} What you asked for is done right after that.')
                self.assertTrue(state.lock.acquire(timeout=30))
                state.lock.release()
            self.assertTrue(click.result(timeout=120)[1]['ok'])
        self.assertEqual(state.waiting, {})


CHROME = site_snapshot.find_browser()


class InABrowser(WithRecords):
    """The workbench, in a real browser."""

    STORY = 'She told us how the barn burned the winter Calvin was born.'

    def setUp(self) -> None:
        super().setUp()
        state = serve.ServeState(self.archive, load_fha_yaml(self.archive), 0)
        serve.ensure_snapshot(state, wait=120)    # (a slow computer would show that they are being built)
        server = ThreadingHTTPServer(('127.0.0.1', 0), serve._Handler)
        server.state, state.port = state, server.server_address[1]
        server.handle_error = lambda *_: None     # the browser drops its connections at the end
        self.page = Cdp(CHROME, shared=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(self.until, lambda: not state._build_running)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.addCleanup(self.page.close)
        self.page.open(f'http://127.0.0.1:{state.port}/persons/{THOMAS}.html', timeout=120)

    def until(self, done) -> None:
        until = time.monotonic() + 120
        while not done():
            self.assertLess(time.monotonic(), until)
            time.sleep(0.05)

    def dialog(self, what: str = 'innerText') -> str:
        return self.page.value(f"document.querySelector('.wb-modal').{what}")

    BUTTONS = ("Array.from(document.querySelectorAll('.wb-modal-foot button'))"
               ".filter(function (b) { return b.offsetParent && !b.disabled; })")

    def buttons(self) -> list[str]:
        """Those he sees and can press."""
        return self.page.value(f'{self.BUTTONS}.map(function (b) {{ return b.textContent; }})')

    def press(self, button: str, then: str = '') -> None:
        """Press a button, and wait until the dialog says something."""
        self.page.value(f'{self.BUTTONS}[{self.buttons().index(button)}].click()')
        if then:
            self.until(lambda: then in self.dialog())

    def write_a_note(self) -> None:
        self.page.value("document.querySelector('[data-wb-open=\"tpl-note\"]').click()")
        self.page.value(f"document.querySelector('.wb-modal textarea').value = '{self.STORY}'")
        self.press('Preview dry run', 'Click Apply to write it')


@unittest.skipUnless(CHROME and serve.jinja2, 'there is no browser here, or no Jinja')
class TestWhatHeTyped(InABrowser):
    """While another command works for longer than a click waits. What he typed
    was gone with the only button there was."""

    def test_it_is_still_there_when_it_could_not_be_saved(self):
        page = self.page
        self.write_a_note()
        with self.somebody_at_work() as other, mock.patch.object(turns, 'A_MINUTE', 4):
            self.press('Apply', f'{self.about(other)} What you asked for is done right after that.')
            self.assertEqual(self.buttons(), [])
            page.value("document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape'}))")
            page.value("document.querySelector('.wb-overlay').click()")
            self.until(lambda: 'Nothing was written' in self.dialog())
            self.assertIn('Try again when that is done.', self.dialog())
            self.assertNotIn('What you asked for', self.dialog())
            self.assertEqual(self.buttons(), ['\u2190 Back', 'Close', 'Try again'])
            self.press('\u2190 Back', 'Preview dry run')
            self.assertEqual(self.dialog("querySelector('textarea').value"), self.STORY)
            page.value("document.querySelector('.wb-modal textarea').value += ' He told it twice.'")
            self.press('Preview dry run', 'Click Apply to write it')
            self.press('Apply', 'Nothing was written')
        self.assertNotIn('the barn burned', self.record())
        self.press('Try again', 'Done')
        self.assertEqual(self.record().count(f'{self.STORY} He told it twice.'), 1)


@unittest.skipUnless(CHROME and serve.jinja2, 'there is no browser here, or no Jinja')
class TestHowToUndoIt(InABrowser):
    """The page loads again as soon as a change is made, and the dialog is gone
    before he has read how to undo it. So the new page says it once more."""

    LINE = "(document.querySelector('.wb-undo') || {innerText: ''}).innerText.split(/\\s+/).join(' ')"
    DROP = """(function () {
        var files = new DataTransfer();
        files.items.add(new File(['Dear Margaret'], 'mill-letter.txt'));
        document.getElementById('wb-drop').dispatchEvent(new DragEvent('drop', {dataTransfer: files}));
    })()"""

    def test_after_a_note_and_after_a_new_file(self):
        page, before, undo = self.page, tree(self.archive), f'{_lib.fha_launcher()} undo'
        self.write_a_note()
        self.assertNotIn('To undo', self.dialog())
        page.value('window.setTimeout = function () {}')         # so that this one stays, as with a warning
        self.press('Apply', 'Done')
        self.assertIn(f'To undo: {undo} 1 copy', ' '.join(self.dialog().split()))
        page.value('location.reload()')
        self.assertEqual(page.wait_for(self.LINE, 60), f'To undo what you just did: {undo} 1 copy Close')
        for end, clear in (('0', 'true'), ('document.body.scrollHeight',
                                           "document.querySelector('footer').getBoundingClientRect().bottom < at.top + 1")):
            page.wait_for(f"(function () {{ scrollTo(0, {end}); var at = document.querySelector('.wb-undo')"
                          f'.getBoundingClientRect(); return {clear} && Math.abs(at.bottom - innerHeight) < 1; }})()',
                          what='the line to stand at the foot of the window, below all else')
        page.value("document.querySelector('.wb-undo > button').click()")
        self.assertEqual(page.value(self.LINE), '')
        page.open(page.value('location.origin') + '/inbox', timeout=60)
        self.assertEqual(page.value(self.LINE), '')
        page.value(self.DROP)
        self.press('Add to inbox')
        self.assertIn(f'{undo} 2 ', page.wait_for(self.LINE, 60))
        for n in (2, 1):
            self.assertEqual(run(self.archive, f'undo {n} --yes')[0], 0)
        self.assertEqual(tree(self.archive), before)


class TestTheLockItself(Turns):
    def test_it_leaves_nothing_behind(self):
        with turns.my_turn(['claim'], archive_root=self.archive) as refused:
            self.assertIsNone(refused)
            self.assertTrue(self.lock.exists())
        self.assertFalse(self.lock.parent.exists())
        self.assertEqual(run(self.archive, 'person set-sex p-0000000000 F')[0], 1)
        self.assertFalse(self.lock.parent.exists())

    def test_ctrl_c_just_then_leaves_nothing_locked(self):
        """While it has its turn or lets go of it, in a program that goes on
        after that, as the workbench does."""
        lock = turns._Turn._lock

        def locks_and_stops(*args, **more):
            lock(*args, **more)
            raise KeyboardInterrupt
        for where, name, stops in ((os, 'unlink', KeyboardInterrupt), (turns._Turn, '_lock', KeyboardInterrupt),
                                   (turns._Turn, '_lock', locks_and_stops)):
            ctrl_c, along = mock.patch.object(where, name, side_effect=stops), threading.Lock()
            with self.subTest(name=name, stops=stops.__name__):
                turn = turns._Turn(self.archive, f'fha {TAG}')
                with contextlib.suppress(KeyboardInterrupt), ctrl_c:
                    turn.take()
                turn.let_go()
                with contextlib.suppress(KeyboardInterrupt), contextlib.ExitStack() as afterwards, turns.my_turn(
                        ['claim'], archive_root=self.archive, at_most=0, along_with=along) as refused:
                    self.assertIsNone(refused)
                    afterwards.enter_context(ctrl_c)
                self.assertFalse(along.locked())
                with self.somebody_at_work():
                    pass

    def test_where_there_can_be_no_lock_nobody_waits(self):
        with (self.somebody_at_work(), self.clock() as clock,
              mock.patch.object(turns._Turn, '_lock', side_effect=OSError(errno.ENOLCK, 'no locks')),
              turns.my_turn(['claim'], archive_root=self.archive) as refused):
            self.assertEqual((refused, clock.waited()), (None, 0))

    def test_nor_where_the_file_cannot_be_made(self):
        """A .cache that is a link to a drive that is not there, or a folder
        nobody may write in. While another command makes or removes the file
        it looks the same, so that is only sure after a few seconds."""
        with (mock.patch.object(turns.os, 'open', side_effect=FileNotFoundError), self.clock() as clock,
              turns.my_turn(['claim'], archive_root=self.archive) as refused):
            self.assertEqual((refused, clock.waited()), (None, 4))

    def test_a_question_is_over_once_it_is_answered(self):
        ask = builtins.input
        with turns.my_turn(['process'], archive_root=self.archive):
            with (mock.patch.object(sys, 'stdin', Keyboard('y\n')),
                  contextlib.redirect_stdout(io.StringIO())):
                self.assertEqual(input('Move it? '), 'y')
            self.assertIn('is still working in this archive', self.would_wait())
        self.assertIs(builtins.input, ask)

    def test_it_waits_to_have_its_turn_back(self):
        """After it has let others write for a while."""
        other = turns._Turn(self.archive, 'fha claim')
        said = io.StringIO()
        with turns.my_turn(['reorganize', '--apply'], archive_root=self.archive), contextlib.redirect_stderr(said):
            self.assertTrue(_lib.let_others_in())
            self.assertTrue(other.take())
            with self.clock({500: other.let_go}) as clock:
                self.assertIsNone(_lib.have_turn_back())
                self.assertEqual(clock.waited(), 500)
            self.assertIn(f'{self.about(other)} This one goes on by itself when that is done.', said.getvalue())
            self.assertIn(f'Still waiting after 8 minutes. {self.about(other)}', said.getvalue())
            self.assertIn('fha reorganize --apply', self.would_wait())
            self.assertTrue(_lib.let_others_in())
            self.assertTrue(other.take())
            with self.clock():
                other.note(asks='Go on?', asked=turns.time.time())
                self.assertIn('Nobody has answered for over a minute', _lib.have_turn_back())
            other.let_go()
        self.assertIsNone(self.would_wait())

    def test_a_long_command_has_others_go_first_between_two_parts(self):
        """Every few seconds, and only those that wait: it asks nobody."""
        other = turns._Turn(self.archive, 'fha claim')
        stop = mock.Mock(return_value=False)
        with (self.clock({4: lambda: self.assertFalse(other.take()), 6: other.take, 40: other.let_go}) as clock,
              turns.my_turn(['process', '.'], archive_root=self.archive)):
            clock.sleep(4)
            self.assertIsNone(_lib.between_two_parts(stop))
            self.assertEqual(clock.waited(), 4)
            clock.sleep(1)
            self.assertIsNone(_lib.between_two_parts(stop))
            self.assertEqual(clock.waited(), 40)
            self.assertIsNotNone(self.would_wait())
            clock.sleep(5)
            _lib.between_two_parts(stop)
            self.assertEqual(clock.waited(), 47)
            clock.sleep(5)
            # He wants it to end while the other one is at work.
            clock.at[clock.now + 1] = other.take
            clock.at[clock.now + 20] = lambda: setattr(stop, 'return_value', True)
            self.assertEqual(_lib.between_two_parts(stop), 'It was stopped.')
            self.assertEqual(clock.waited(), 72)
            other.let_go()
        self.assertIsNone(self.would_wait())

    def test_a_moment_is_too_short_for_them(self):
        """One that lets them in while it looks at each thing, which takes no
        time, still waits for them every few seconds. They would miss it."""
        with self.clock() as clock, turns.my_turn(['capture', '--ingest'], archive_root=self.archive):
            for _ in range(10):
                _lib.let_others_in()
                self.assertIsNone(_lib.between_two_parts())
                self.assertIsNotNone(self.would_wait())
                clock.sleep(1)
            self.assertEqual(clock.waited(), 10 + 2)

    def test_another_thread_does_not_let_go_of_it(self):
        with turns.my_turn(['process'], archive_root=self.archive), ThreadPoolExecutor(1) as pool:
            self.assertFalse(pool.submit(_lib.let_others_in).result())
            self.assertIsNotNone(self.would_wait())
        self.assertIsNone(self.would_wait())


if __name__ == '__main__':
    unittest.main()
