"""
test_helper.py - fha helper, the one optional background task (TOOLING §13g).

What each group holds the helper to:

  EntryTests      - the exact entry for Task Scheduler, launchd and cron, with
                    awkward folder names; on twice, off, off when never on;
  RoundTests      - when a round does nothing, the short part, the long part
                    once a day, how long it waits after an interruption, a
                    folder that is away, a damaged state file (the clock and
                    the idle time are passed in, and no chore runs);
  StepAsideTests  - a real second process holds the archive as the helper, and
                    whoever wants it gets it in time;
  PhotoTests      - the photo commands beside a scan of the helper's;
  RealRoundTests  - real chores on example-archive: no record is changed, and
                    find, report and doctor answer the same without it.
"""
from __future__ import annotations

import contextlib
import datetime
import functools
import hashlib
import io
import json
import os
import plistlib
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
TOOLS = REPO / 'tools'
sys.path.insert(0, str(TOOLS))

import _lib  # noqa: E402
import fha  # noqa: E402
import helper  # noqa: E402
import index  # noqa: E402
import last_check  # noqa: E402
import photoindex  # noqa: E402

AWKWARD = "Ann's Hartley & Côté 100% " + ('old' if os.name == 'nt' else '<old>') + ' archive'
MIDDAY = datetime.datetime(2026, 12, 24, 12, 0).timestamp()
HOUR = 3600


def fha_says(*argv: str) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        code = fha.main(list(argv))
    return code, out.getvalue()


class ArchiveCase(unittest.TestCase):
    folder = 'archive'

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.root = self.make_archive(self.folder)

    def make_archive(self, name: str) -> Path:
        root = self.home / name
        root.mkdir(parents=True)
        (root / 'fha.yaml').write_text('roots: {}\n', encoding='utf-8')
        return root


class FakeComputer:
    """Stands in for schtasks, launchctl and crontab."""

    def __init__(self, crontab: str | None = None) -> None:
        self.calls: list[list[str]] = []
        self.tasks: dict[str, str] = {}
        self.loaded: set[str] = set()
        self.crontab = crontab

    def __call__(self, argv: list[str], text: str | None = None) -> tuple[int, str, str]:
        self.calls.append(argv)
        program, verb = argv[0], argv[1]
        if program == 'schtasks':
            name = argv[argv.index('/TN') + 1]
            if verb == '/Create':
                self.tasks[name] = Path(argv[argv.index('/XML') + 1]).read_text(encoding='utf-16')
            elif name not in self.tasks:
                return 1, '', 'ERROR: The system cannot find the file specified.'
            elif verb == '/Delete':
                del self.tasks[name]
            return 0, '', ''
        if program == 'launchctl':
            if verb == 'list':
                return (0 if argv[2] in self.loaded else 113), '', ''
            label = plistlib.loads(Path(argv[-1]).read_bytes())['Label']
            (self.loaded.add if verb == 'load' else self.loaded.discard)(label)
            return 0, '', ''
        if verb == '-l':
            return (0, self.crontab, '') if self.crontab is not None else (1, '', 'no crontab for ann')
        self.crontab = text
        return 0, '', ''


class EntryTests(ArchiveCase):
    folder = AWKWARD

    def on_system(self, system: str, computer: FakeComputer) -> None:
        for patch in (mock.patch.object(helper, 'this_system', lambda: system),
                      mock.patch.object(helper, 'run_system', computer),
                      mock.patch.object(helper, 'windowless_python', lambda: r'C:\Ann & Co\pythonw.exe'),
                      mock.patch.dict(os.environ, {'USERDOMAIN': 'HARTLEY-PC', 'USERNAME': 'Ann & Côté'}),
                      mock.patch.object(Path, 'home', lambda: self.home)):
            patch.start()
            self.addCleanup(patch.stop)

    def cli(self, action: str, root: Path | None = None) -> tuple[int, str]:
        return fha_says('helper', action, '--root', str(root or self.root))

    def test_windows_definition(self) -> None:
        computer = FakeComputer()
        self.on_system('windows', computer)
        code, said = self.cli('on')
        self.assertEqual(code, 0, said)
        (name, text), = computer.tasks.items()
        self.assertRegex(name, r"^Family archive helper \(Ann's Hartley & Côté 100 old archive [0-9a-f]{6}\)$")
        space = '{http://schemas.microsoft.com/windows/2004/02/mit/task}'
        task = ET.fromstring(text.replace('encoding="UTF-16"', ''))
        found = {node.tag.removeprefix(space): node.text for node in task.iter() if not len(node)}
        start = found.pop('StartBoundary')
        self.assertLess(datetime.datetime.fromisoformat(start), datetime.datetime.now())
        self.assertIn(AWKWARD, found.pop('Description'))
        self.assertEqual(found, {
            'Interval': 'PT15M', 'StopAtDurationEnd': 'false', 'Enabled': 'true',
            'UserId': r'HARTLEY-PC\Ann & Côté', 'LogonType': 'InteractiveToken', 'RunLevel': 'LeastPrivilege',
            'MultipleInstancesPolicy': 'IgnoreNew', 'DisallowStartIfOnBatteries': 'true',
            'StopIfGoingOnBatteries': 'true', 'AllowHardTerminate': 'true', 'StartWhenAvailable': 'true',
            'RunOnlyIfNetworkAvailable': 'false', 'AllowStartOnDemand': 'true', 'Hidden': 'false',
            'RunOnlyIfIdle': 'false', 'WakeToRun': 'false', 'ExecutionTimeLimit': 'PT8H', 'Priority': '7',
            'Command': r'C:\Ann & Co\pythonw.exe',
            'Arguments': subprocess.list2cmdline(
                [str(TOOLS / 'helper.py'), 'round', '--root', str(self.root)])})

    def test_mac_agent(self) -> None:
        computer = FakeComputer()
        self.on_system('mac', computer)
        self.assertEqual(self.cli('on')[0], 0)
        file, = (self.home / 'Library' / 'LaunchAgents').iterdir()
        agent = plistlib.loads(file.read_bytes())
        self.assertRegex(agent.pop('Label'), r'^Family-archive-helper-Ann-s-Hartley-C-t-100-old-archive-[0-9a-f]{6}$')
        self.assertEqual(agent, {
            'ProgramArguments': [sys.executable, str(TOOLS / 'helper.py'), 'round', '--root', str(self.root)],
            'StartInterval': 900, 'RunAtLoad': False, 'ProcessType': 'Background',
            'LowPriorityIO': True, 'Nice': 10})
        self.assertEqual(computer.loaded, {file.stem})
        self.assertEqual(self.cli('off')[0], 0)
        self.assertFalse(file.exists())
        self.assertEqual(computer.loaded, set())

    def test_cron_line_leaves_every_other_line_alone(self) -> None:
        # The second line is not UTF-8, and the last has no line end.
        others = '# mine\nMAILTO=ann\n' + b'5 4 * * * echo caf\xe9\n'.decode('utf-8', 'surrogateescape') + '0 1 * * * true'
        computer = FakeComputer(others)
        self.on_system('linux', computer)
        with mock.patch.object(shutil, 'which', lambda name: '/usr/bin/ionice'):
            self.assertEqual(self.cli('on')[0], 0)
        self.assertTrue(computer.crontab.startswith(others + '\n'))
        line = computer.crontab.splitlines()[-1]
        self.assertTrue(line.startswith('*/15 * * * * nice -n 19 ionice -c3 '), line)
        self.assertTrue(line.endswith(f' >/dev/null 2>&1 # fha helper: {helper.entry_name(self.root)}'), line)
        self.assertEqual(line.count('%'), line.count(r'\%'))
        self.assertEqual(self.cli('off')[0], 0)
        self.assertEqual(computer.crontab, others + '\n')

    @unittest.skipIf(os.name == 'nt', 'cron is for Linux')
    def test_a_shell_reads_the_cron_line_as_meant(self) -> None:
        show = self.home / "a py'thon"
        show.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$(dirname "$0")/seen"\n', encoding='utf-8')
        show.chmod(0o755)
        with mock.patch.object(sys, 'executable', str(show)):
            line = helper.cron_line(self.root, helper.entry_name(self.root))
        # cron takes the time off and turns \% into %.
        subprocess.run(['/bin/sh', '-c', line.split(' ', 5)[5].replace(r'\%', '%')], check=True)
        self.assertEqual((self.home / 'seen').read_text(encoding='utf-8').splitlines(),
                         [str(TOOLS / 'helper.py'), 'round', '--root', str(self.root)])

    def test_an_unreadable_crontab_is_not_written_over(self) -> None:
        def refuses(argv: list[str], text: str | None = None) -> tuple[int, str, str]:
            self.assertEqual(argv, ['crontab', '-l'])
            return 1, '', 'You (ann) are not allowed to use this program'
        self.on_system('linux', refuses)
        code, said = self.cli('on')
        self.assertEqual(code, 3)
        self.assertIn('not allowed', said)

    def test_on_twice_puts_the_entry_right(self) -> None:
        for system in ('windows', 'mac', 'linux'):
            with self.subTest(system):
                computer = FakeComputer()
                self.on_system(system, computer)
                for python in ('/old/python', '/new/python'):
                    with (mock.patch.object(sys, 'executable', python),
                          mock.patch.object(helper, 'windowless_python', lambda: python)):
                        self.assertEqual(self.cli('on')[0], 0)
                entries = (list(computer.tasks.values()) or (computer.crontab or '').splitlines()
                           or [p.read_text() for p in (self.home / 'Library' / 'LaunchAgents').iterdir()])
                self.assertEqual(len(entries), 1)
                self.assertIn('/new/python', entries[0])
                self.assertTrue(helper.is_on(self.root))

    def test_a_moved_archive_leaves_no_old_entry_and_a_copy_keeps_both(self) -> None:
        computer = FakeComputer()
        self.on_system('linux', computer)
        self.cli('on')
        copy = self.home / 'copy' / 'archive'
        shutil.copytree(self.root, copy)
        self.cli('on', copy)
        self.assertEqual(len(computer.crontab.splitlines()), 2)
        moved = self.home / 'moved'
        self.root.rename(moved)
        self.cli('on', moved)
        self.assertEqual(len(computer.crontab.splitlines()), 2)
        self.assertNotIn(helper.entry_name(self.root), computer.crontab)

    def test_off_when_it_was_never_on(self) -> None:
        for system in ('windows', 'mac', 'linux'):
            with self.subTest(system):
                computer = FakeComputer()
                self.on_system(system, computer)
                code, said = self.cli('off')
                self.assertEqual(code, 0)
                self.assertIn('was not on', said)
                self.assertFalse((self.root / '.cache').exists())
                self.assertIsNone(computer.crontab)

    def test_off_after_the_archive_has_moved(self) -> None:
        for system in ('windows', 'mac', 'linux'):
            with self.subTest(system):
                computer = FakeComputer()
                self.on_system(system, computer)
                root = self.make_archive(f'{system} before')
                self.cli('on', root)
                moved = root.rename(self.home / f'{system} after')
                code, said = self.cli('off', moved)
                self.assertEqual((code, said.splitlines()[0][:18]), (0, 'The helper is off.'))
                self.assertEqual((computer.tasks, computer.loaded, computer.crontab or ''), ({}, set(), ''))
                self.assertIn('was not on', self.cli('off', moved)[1])

    def test_windows_does_not_take_the_task(self) -> None:
        def refuses(argv: list[str], text: str | None = None) -> tuple[int, str, str]:
            return (1, '', 'ERROR: Access is denied.') if '/Create' in argv or '/Delete' in argv else (0, '', '')
        self.on_system('windows', refuses)
        self.assertEqual(self.cli('on'), (
            3, 'ERROR: The helper was not turned on: Windows did not take the task: Access is denied. '
               'Everything works without it.\n'))
        self.assertNotIn('since', helper.read_state(self.root))
        self.assertEqual(self.cli('off'), (
            3, 'ERROR: The helper was not turned off: Windows did not delete the task: Access is denied.\n'))

    def test_turned_off_nobody_speaks_of_its_last_look(self) -> None:
        self.on_system('linux', FakeComputer())
        self.cli('on')
        long_ago = time.time() - 40 * 86400
        for note in ('documents', 'documents_before'):
            _lib.note_index_rounds(self.root, part=4, **{note: long_ago})
        self.assertEqual(index.last_finished_look(self.root), long_ago)
        self.cli('off')
        self.assertIsNone(index.last_finished_look(self.root))
        self.assertEqual(_lib.index_rounds(self.root), {'part': 4})
        # Another job than the helper may have made the note.
        _lib.note_index_rounds(self.root, documents=long_ago)
        self.cli('off')
        self.assertEqual(index.last_finished_look(self.root), long_ago)

    def test_status_says_on_and_off(self) -> None:
        self.on_system('linux', FakeComputer())
        self.assertIn('is off', self.cli('status')[1])
        self.assertEqual(helper.doctor_line(self.root), 'off; nothing needs it')
        self.cli('on')
        said = self.cli('status')[1]
        self.assertIn('is on', said)
        self.assertIn('has not run yet', said)
        self.assertLessEqual(len(said.splitlines()), 3)

    def test_report_speaks_up_only_when_it_is_on_and_stuck(self) -> None:
        self.on_system('linux', FakeComputer())
        week = 8 * 86400
        self.assertEqual(helper.trouble(self.root), '')
        self.cli('on')
        self.assertEqual(helper.trouble(self.root), '')
        self.assertIn('for 8 days', helper.trouble(self.root, time.time() + week))
        helper.note_state(self.root, round=time.time(), failed={'check': [2, 'the disk is full']})
        self.assertEqual(helper.trouble(self.root), '')
        helper.note_state(self.root, failed={'check': [3, 'the disk is full']})
        self.assertIn('could not check the whole archive (3 times in a row): the disk is full',
                      helper.trouble(self.root))
        self.cli('off')
        self.assertEqual(helper.trouble(self.root, time.time() + week), '')


class RoundTests(ArchiveCase):
    """What a round decides. `run` stands in for the chores and notes them."""

    def setUp(self) -> None:
        super().setUp()
        (self.root / '.cache').mkdir()
        self.answers: dict[str, tuple[int | None, str]] = {}
        self.ran: list[str] = []

    def round(self, at: float = MIDDAY, idle: float | None = None, wrote: float | None = None,
              **more) -> _lib.Result:
        """A round at that time, when a command last wrote in .cache/ at
        `wrote` (an hour earlier, unless a test says)."""
        self.settle(at - HOUR if wrote is None else wrote)
        self.ran = []

        def start(_root: Path, name: str) -> tuple[int | None, str]:
            self.ran.append(name)
            return self.answers.get(name, (0, helper.NOTHING))
        return helper.run_round(self.root, clock=lambda: at, idle=lambda: idle, start=start, **more)

    def settle(self, at: float) -> None:
        """As if everything in .cache/ was written at that time."""
        for path in [*(self.root / '.cache').glob('*'), *self.root.glob('.cache')]:
            os.utime(path, (at, at))

    def test_away(self) -> None:
        shutil.rmtree(self.root)
        self.assertEqual(self.round().data['ended'], 'away')
        self.assertFalse(self.root.exists())
        run = subprocess.run([sys.executable, str(TOOLS / 'helper.py'), 'round', '--root', str(self.root)],
                             capture_output=True, text=True, timeout=60)
        self.assertEqual((run.returncode, run.stdout, run.stderr), (0, '', ''))

    def test_busy(self) -> None:
        for who, is_helper in (('fha lint', False), ('fha helper', True)):
            with self.subTest(who), holder(self.root, who, is_helper):
                result = self.round()
                self.assertEqual((result.data['ended'], self.ran), ('busy', []))
                self.assertFalse(_lib.helper_note_path(self.root).exists(), 'a round asks nobody to stop')

    def test_resting(self) -> None:
        self.round(MIDDAY, idle=0)
        later = MIDDAY + 900
        self.assertEqual(self.round(later, idle=1, wrote=MIDDAY - 1).data['ended'], 'done')
        helper.note_state(self.root, round=MIDDAY, done=dict.fromkeys(('index', 'check'), helper.helper_day(MIDDAY)))
        self.assertEqual(self.round(later, idle=901, wrote=MIDDAY - 1).data['ended'], 'resting')
        self.assertEqual(self.round(later, idle=None).data['ended'], 'done')      # Mac, Linux: not known
        helper.note_state(self.root, round=MIDDAY)
        self.assertEqual(self.round(later, idle=901, wrote=MIDDAY + 60).data['ended'], 'done')

    def test_a_clock_set_back_does_not_put_it_to_sleep(self) -> None:
        late = MIDDAY + 400 * 86400
        self.answers = {'index': (None, '')}
        self.round(late)
        self.answers = {}
        self.round(MIDDAY, idle=HOUR, wrote=late)
        self.assertEqual(self.ran, ['ahead', 'index', 'check'])

    def test_long_part_waits_for_a_quiet_ten_minutes_and_runs_once_a_day(self) -> None:
        self.round(MIDDAY, idle=30)
        self.assertEqual(self.ran, ['ahead'])
        self.round(MIDDAY + 700, idle=600)
        self.assertEqual(self.ran, ['ahead', 'index', 'check'])
        self.round(MIDDAY + 11 * HOUR, idle=None)
        self.assertEqual(self.ran, ['ahead'])
        self.round(MIDDAY + 12.9 * HOUR)            # 00:54: still the same day
        self.assertEqual(self.ran, ['ahead'])
        self.round(MIDDAY + 13.1 * HOUR)            # 01:06
        self.assertEqual(self.ran, ['ahead', 'index', 'check'])
        self.round(MIDDAY + 13.2 * HOUR, idle=0, long=True)
        self.assertEqual(self.ran, ['ahead', 'index', 'check'])

    def test_long_part_waits_until_no_command_has_run_for_ten_minutes(self) -> None:
        self.round(MIDDAY, wrote=MIDDAY - 590)
        self.assertEqual(self.ran, ['ahead'])
        self.assertNotIn('tries', helper.read_state(self.root))
        # A round started by hand right after it does not hide that command.
        self.round(MIDDAY + 5, wrote=MIDDAY)
        self.assertEqual(self.ran, ['ahead'])
        self.round(MIDDAY + 900, wrote=MIDDAY + 5)
        self.assertEqual(self.ran, ['ahead', 'index', 'check'])
        self.round(MIDDAY + 1000, wrote=MIDDAY + 990, long=True)
        self.assertEqual(self.ran, ['ahead', 'index', 'check'])

    def test_it_waits_longer_after_each_interruption_or_failure(self) -> None:
        """A computer in use all day: 15 minutes, 1 hour, 4 hours, tomorrow."""
        for answer in ((None, ''), (3, 'ERROR: the disk is full')):
            with self.subTest(answer):
                helper.note_state(self.root, tries=None, done=None, failed=None, round=None)
                self.answers = {'index': answer, 'check': answer}
                tried = []
                for n in range(4 * 24):             # from noon, every 15 minutes
                    self.round(MIDDAY + n * 900)
                    if 'index' in self.ran:
                        tried.append(n / 4)
                self.assertEqual(tried, [0, .25, 1.25, 5.25, 13, 13.25, 14.25, 18.25])

    def test_a_computer_switched_off_meanwhile_counts_as_an_interruption(self) -> None:
        def switched_off(_root: Path, name: str) -> tuple[int, str]:
            if name == 'index':
                raise KeyboardInterrupt
            return 0, helper.NOTHING
        self.settle(MIDDAY - HOUR)
        with self.assertRaises(KeyboardInterrupt):
            helper.run_round(self.root, clock=lambda: MIDDAY, idle=lambda: None, start=switched_off)
        self.round(MIDDAY + 600)
        self.assertEqual(self.ran, ['ahead'])
        self.round(MIDDAY + 900)
        self.assertEqual(self.ran, ['ahead', 'index', 'check'])
        self.assertNotIn('tries', helper.read_state(self.root))

    def drive(self) -> Path:
        """A documents drive with one file that a record lists."""
        drive = self.home / 'drive'
        drive.mkdir()
        (drive / 'letter.txt').write_text('Dear Ann', encoding='utf-8')
        (self.root / 'fha.yaml').write_text(
            f'roots:\n  documents: {drive.as_posix()}\n  photos: photos\n', encoding='utf-8')
        with contextlib.closing(sqlite3.connect(self.root / '.cache' / 'index.sqlite')) as conn, conn:
            conn.execute('CREATE TABLE source_files(path, exists_on_disk)')
            conn.execute("INSERT INTO source_files VALUES ('documents/letter.txt', 1)")
            conn.execute('CREATE TABLE citations(path)')
        return drive

    def test_the_long_part_waits_for_a_folder_that_is_away(self) -> None:
        drive, elsewhere = self.drive(), self.home / 'elsewhere'

        def left_behind(*names: str) -> None:
            drive.mkdir()
            for name in names:
                (drive / name).touch()
        for case, leave in (('no folder', lambda: None), ('an empty one', left_behind),
                            ("the system's own files", lambda: left_behind('desktop.ini', 'Thumbs.db', '.DS_Store'))):
            for long in (False, True):
                with self.subTest(case, long=long):
                    helper.note_state(self.root, done=None, tries=None)
                    drive.rename(elsewhere)
                    leave()
                    result = self.round(long=long)
                    self.assertEqual((self.ran, result.exit_code), (['ahead'], 1))
                    said = 'The daily part waits, because this could not be reached: documents ('
                    self.assertIn(said, result.messages[-1].text)
                    self.assertIn(said, '\n'.join(helper.status_lines(self.root, on=True)))
                    self.assertEqual(helper.read_state(self.root).get('done'), {})
                    with mock.patch.object(helper, 'is_on', lambda root: True):
                        self.assertIn('the daily part waits', helper.doctor_line(self.root))
                    shutil.rmtree(drive, ignore_errors=True)
                    elsewhere.rename(drive)
                    self.round(MIDDAY + 900)
                    self.assertEqual(self.ran, ['ahead', 'index', 'check'], 'no wait once it is back')
                    self.assertNotIn(said, '\n'.join(helper.status_lines(self.root, on=True)))

    def test_a_chore_during_which_a_drive_went_away_is_not_done(self) -> None:
        drive = self.drive()
        self.settle(MIDDAY - HOUR)

        def start(_root: Path, name: str) -> tuple[int, str]:
            self.ran.append(name)
            if name == 'check':
                drive.rename(self.home / 'elsewhere')
            return 0, ''
        helper.run_round(self.root, clock=lambda: MIDDAY, idle=lambda: None, start=start)
        self.assertEqual(self.ran, ['ahead', 'index', 'check'])
        self.assertEqual(list(helper.read_state(self.root)['done']), ['index'])

    def test_a_folder_that_nothing_is_known_of_is_not_waited_for(self) -> None:
        self.drive()                                # and there is no photos folder
        self.round()
        self.assertEqual(self.ran, ['ahead', 'index', 'check'])

    def test_a_broken_settings_file_is_said_in_one_whole_sentence(self) -> None:
        good = (self.root / 'fha.yaml').read_text(encoding='utf-8')
        (self.root / 'fha.yaml').write_text('roots: [\n', encoding='utf-8')
        with mock.patch.object(helper, 'is_on', lambda root: True):
            result = self.round()
        self.assertEqual((self.ran, result.exit_code), ([], 3))
        self.assertEqual([m.text for m in result.messages], [
            'The helper could not read your settings: fha.yaml has a problem on line 2, column 1. '
            'Run `fha doctor` to see what it should look like. It tries again by itself.'])
        self.assertIn(result.messages[0].text, helper.status_lines(self.root, on=True))
        (self.root / 'fha.yaml').write_text(good, encoding='utf-8')
        self.round()
        self.assertEqual(helper.read_state(self.root)['failed'], {})

    def test_nothing_tries_again_by_itself_while_the_helper_is_off(self) -> None:
        (self.root / 'fha.yaml').write_text('roots: [\n', encoding='utf-8')
        with mock.patch.object(helper, 'is_on', lambda root: False):
            said = self.round().messages[0].text
        self.assertTrue(said.endswith(' `fha helper round --long` tries again.'), said)
        self.assertIn(said, helper.status_lines(self.root, on=False))
        self.assertNotIn('by itself', '\n'.join(helper.status_lines(self.root, on=False)))

    def test_a_mistake_that_stays_is_in_the_log_once(self) -> None:
        (self.root / 'fha.yaml').write_text('roots: [\n', encoding='utf-8')
        with (mock.patch.object(helper, 'is_on', lambda root: True),
              mock.patch.object(helper, 'print', lambda *a, **k: None, create=True)):
            for _round in range(4):
                helper._cmd_round(self.root, long=False)
        log = (self.root / '.cache' / 'helper' / 'log.txt').read_text(encoding='utf-8')
        self.assertEqual(log.count('could not read your settings'), 1, log)
        self.assertEqual(helper.read_state(self.root)['failed']['settings'][0], 4)

    def test_photos_and_preview_only_where_there_are_some(self) -> None:
        (self.root / '.cache' / 'photos.sqlite').touch()
        self.round()
        self.assertEqual(self.ran, ['ahead', 'index', 'check', 'photos'])
        # A build cut off as it was put in place leaves the old folder under this name.
        (self.root / 'generated' / 'site-linked.fha-old').mkdir(parents=True)
        self.round()
        self.assertEqual(self.ran, ['ahead', 'preview'])

    def test_goes_on_after_an_interruption(self) -> None:
        self.answers = {'check': (None, '')}
        result = self.round()
        self.assertEqual((result.data['ended'], result.exit_code), ('aside', 1))
        self.assertNotIn('long', helper.read_state(self.root))
        self.answers = {}
        self.round(MIDDAY + 900)
        self.assertEqual(self.ran, ['ahead', 'check'])
        self.assertEqual(helper.read_state(self.root)['long'], MIDDAY + 900)

    def test_no_note_is_left_and_an_old_one_stops_nothing(self) -> None:
        """A command can leave its note just as the round has ended."""
        note, seen = _lib.helper_note_path(self.root), []

        def start(_root: Path, name: str) -> tuple[int, str]:
            seen.append(note.exists())
            note.touch()
            return 0, ''
        for _round in range(2):
            note.touch()
            helper.run_round(self.root, clock=lambda: MIDDAY, idle=lambda: 0, start=start)
            self.assertFalse(note.exists())
        self.assertEqual(seen, [False, False])

    def test_the_rest_waits_when_somebody_is_back(self) -> None:
        self.settle(MIDDAY - HOUR)
        idle = iter([700, 700, 700, 5])
        helper.run_round(self.root, clock=lambda: MIDDAY, idle=lambda: next(idle),
                         start=lambda _root, name: self.ran.append(name) or (0, ''))
        self.assertEqual(self.ran, ['ahead', 'index'])

    def test_a_failure_is_counted_said_and_tried_again(self) -> None:
        self.answers = {'check': (3, 'ERROR: the disk is full.')}
        self.round()
        result = self.round(MIDDAY + 900)
        self.assertEqual(self.ran, ['ahead', 'check'])
        self.assertEqual(result.exit_code, 3)
        said = '\n'.join(helper.status_lines(self.root, on=True))
        self.assertIn('could not check the whole archive (2 times in a row): the disk is full. It tries', said)
        self.answers = {'check': (2, 'errors in the records are what a check is for')}
        self.round(MIDDAY + 900 + HOUR)
        self.assertEqual(helper.read_state(self.root)['failed'], {})

    def test_a_damaged_state_file_means_never_ran(self) -> None:
        self.round()
        good = helper.read_state(self.root)
        path = self.root / '.cache' / 'helper' / 'state.json'
        for damaged in ('', '{"round": 17', '[]', '{"round": "x", "done": 3, "failed": {"check": 1}}', None):
            with self.subTest(damaged):
                path.unlink() if damaged is None else path.write_text(damaged, encoding='utf-8')
                self.assertIn('not run yet', '\n'.join(helper.status_lines(self.root, on=True)))
                self.assertEqual(helper.trouble(self.root), '')
                self.round()
                self.assertEqual(self.ran, ['ahead', 'index', 'check'])
                self.assertEqual(helper.read_state(self.root), good)

    def test_the_log_stays_short(self) -> None:
        for n in range(3):
            helper.write_log(self.root, '\n'.join(f'{n} {i}' for i in range(300)))
        lines = (self.root / '.cache' / 'helper' / 'log.txt').read_text(encoding='utf-8').splitlines()
        self.assertEqual(len(lines), helper.LOG_LINES)
        self.assertTrue(lines[-1].endswith('2 299'))
        helper.write_log(self.root, '2 299')
        path = self.root / '.cache' / 'helper' / 'log.txt'
        self.assertEqual(path.read_text(encoding='utf-8').splitlines(), lines, 'the same line is not said twice')


# ── Stepping aside ────────────────────────────────────────────────────────────

# A round, with one chore that a test writes, in a process of its own.
_ROUND = """
import sys
sys.path.insert(0, sys.argv[1])
import helper
from pathlib import Path
chore = [sys.executable, '-c', sys.argv[3]]
result = helper.run_round(Path(sys.argv[2]), start=lambda root, name: helper.run_chore(root, name, chore))
print(result.data['ended'], flush=True)
"""

# Writes in the index without end, and does not listen when it is asked to stop.
_STUBBORN = """
import os, signal, sqlite3, time
from pathlib import Path
signal.signal(signal.SIGINT, signal.SIG_IGN)
conn = sqlite3.connect('INDEX')
conn.execute('BEGIN IMMEDIATE')
conn.execute('DELETE FROM TABLE')
Path('READY').write_text(str(os.getpid()))
time.sleep(60)
"""

_HOLDER = """
import sys
sys.path.insert(0, sys.argv[1])
import _lib
with _lib.heavy_run_lock(sys.argv[2], sys.argv[3], helper=sys.argv[4] == 'True'):
    print('held', flush=True)
    sys.stdin.read()
"""


@contextlib.contextmanager
def holder(root: Path, command: str, is_helper: bool):
    """Another process with the lock, which does not let go when asked."""
    proc = subprocess.Popen([sys.executable, '-c', _HOLDER, str(TOOLS), str(root), command, str(is_helper)],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        assert proc.stdout.readline().strip() == 'held'
        yield proc
    finally:
        proc.communicate(timeout=30)


def still_runs(pid: int) -> bool:
    """As `_lib.pid_is_running`, but a process that has ended and that nobody
    has asked after (Linux keeps its number) does not run."""
    with contextlib.suppress(OSError):
        if Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()[0] == 'Z':
            return False
    return _lib.pid_is_running(pid)


def wait_for(path: Path, seconds: float = 30) -> str:
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        with contextlib.suppress(OSError):
            if text := path.read_text(encoding='utf-8'):
                return text
        time.sleep(0.02)
    raise AssertionError(f'{path.name} never came')


class ExampleCase(unittest.TestCase):
    """Each test gets its own indexed copy of example-archive."""

    @classmethod
    def setUpClass(cls) -> None:
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.template = Path(tmp.name).resolve() / 'archive'
        shutil.copytree(REPO / 'example-archive', cls.template,
                        ignore=shutil.ignore_patterns('generated', '.cache'))
        fha_says('index', '--root', str(cls.template))

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / 'archive'
        shutil.copytree(self.template, self.root)
        self.config = _lib.load_fha_yaml(self.root)

    def sources(self) -> int:
        with contextlib.closing(sqlite3.connect(self.root / '.cache' / 'index.sqlite')) as conn:
            return conn.execute('SELECT count(*) FROM sources').fetchone()[0]


class StubbornCase(ExampleCase):

    @contextlib.contextmanager
    def stubborn_round(self, database: str = 'index.sqlite', table: str = 'sources'):
        ready = self.root / 'ready.txt'
        chore = (_STUBBORN.replace('INDEX', (self.root / '.cache' / database).as_posix())
                 .replace('READY', ready.as_posix()).replace('TABLE', table))
        proc = subprocess.Popen([sys.executable, '-c', _ROUND, str(TOOLS), str(self.root), chore],
                                stdout=subprocess.PIPE, text=True)
        try:
            pid = int(wait_for(ready))
            began = time.monotonic()
            yield
            self.assertLess(time.monotonic() - began, _lib.HELPER_STOPS_WITHIN_SECONDS)
            self.assertEqual(proc.communicate(timeout=30)[0].strip(), 'aside')
            self.assertFalse(_lib.pid_is_running(pid), 'the chore has ended')
        finally:
            proc.kill()
            proc.communicate()


class StepAsideTests(StubbornCase):

    def test_the_lock_is_had_in_time(self) -> None:
        for wait in (False, True):
            with self.subTest(wait=wait):
                (self.root / 'ready.txt').unlink(missing_ok=True)
                before, out = self.sources(), io.StringIO()
                with self.stubborn_round(), _lib.heavy_run_lock(self.root, 'fha claim', wait=wait, out=out):
                    pass
                self.assertEqual(out.getvalue(), '', 'nobody is told of it')
                self.assertEqual(self.sources(), before, 'what was cut short is undone')

    def test_a_write_keeps_its_index_update(self) -> None:
        source = next((self.root / 'sources').rglob('*.md'))
        source.write_text(source.read_text(encoding='utf-8') + '\nA word more.\n', encoding='utf-8')
        with self.stubborn_round():
            status, _line, _warnings = _lib.write_through_index(self.root, 'fha source', [source])
        self.assertEqual(status, 'updated')

    def test_a_write_in_the_index_beside_the_lock_comes_through(self) -> None:
        with self.stubborn_round(), contextlib.redirect_stdout(io.StringIO()) as out:
            with _lib.ResearchLogSweep(self.root):
                pass
            page = next((self.root / 'people').rglob('*.md'))
            self.assertEqual(_lib.sync_generated_view_rows(self.root, written=[page]), 'indexed')
        self.assertEqual(out.getvalue(), '')

    def test_a_round_that_cannot_stop_is_reported_busy(self) -> None:
        with holder(self.root, 'fha helper', True), mock.patch.object(_lib, 'HELPER_STOPS_WITHIN_SECONDS', 0.3):
            self.assertFalse(_lib.ask_helper_to_step_aside(self.root))
            with self.assertRaises(_lib.HeavyRunBusy), _lib.heavy_run_lock(self.root, 'fha claim', wait=False):
                pass

    def chore(self, name: str, does: str, parent: str = 'os.getppid()') -> subprocess.Popen:
        """The process of a chore whose fha command is `does`."""
        code = (f'import os, sys, time; sys.path.insert(0, {str(TOOLS)!r}); import fha, helper\n'
                f'from pathlib import Path\nroot = Path({str(self.root)!r})\n'
                f'def main(argv):\n    (root / "ready.txt").write_text("x")\n    {does}\n'
                f'fha.main = main\nsys.exit(helper.chore_main("index", root, {parent}))')
        return subprocess.Popen([sys.executable, '-c', code], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, start_new_session=True)

    def test_a_chore_stops_when_asked_and_when_its_round_is_gone(self) -> None:
        for parent in ('os.getppid()', self.nobody()):
            with self.subTest(parent=parent):
                ready = self.root / 'ready.txt'
                ready.unlink(missing_ok=True)
                proc = self.chore('index', 'while True: time.sleep(0.05)', parent)
                wait_for(ready)
                if parent == 'os.getppid()':
                    _lib.helper_note_path(self.root).touch()
                self.assertEqual(proc.wait(timeout=20), helper.STOPPED, proc.stdout.read())
                proc.stdout.close()
                _lib.helper_note_path(self.root).unlink(missing_ok=True)

    def nobody(self) -> str:
        """The number of a process that has ended."""
        gone = subprocess.Popen([sys.executable, '-c', ''])
        gone.wait()
        return str(gone.pid)

    def test_a_chore_that_nobody_is_left_to_end_ends_itself(self) -> None:
        """Its round is gone, and it does not listen: it takes along what it started."""
        child = self.root / 'child.txt'
        proc = self.chore('index', (
            'import signal, subprocess; signal.signal(signal.SIGINT, signal.SIG_IGN); '
            'p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], stdout=subprocess.DEVNULL, '
            f'stderr=subprocess.DEVNULL); Path({str(child)!r}).write_text(str(p.pid)); time.sleep(60)'), self.nobody())
        try:
            pid = int(wait_for(child))
            self.assertNotIn(proc.wait(timeout=8), (0, helper.STOPPED, helper.FINISHED))
            until = time.monotonic() + 5
            while still_runs(pid) and time.monotonic() < until:
                time.sleep(0.05)
            self.assertFalse(still_runs(pid))
        finally:
            helper._end(proc)
            proc.stdout.close()

    def test_a_chore_that_breaks_is_a_failure(self) -> None:
        code, said = helper.run_chore(self.root, 'index', [sys.executable, '-c', 'raise SystemExit(1)'])
        self.assertEqual((code, said), (3, 'it ended without saying why'))
        proc = self.chore('index', 'raise OSError("the disk is full")')
        out = proc.communicate(timeout=30)[0]
        self.assertEqual(proc.returncode, helper.FINISHED + 3)
        self.assertEqual(out.splitlines()[-1], 'ERROR: the disk is full')

    def test_off_stops_a_round_that_is_running(self) -> None:
        with (mock.patch.object(helper, 'run_system', FakeComputer()),
              mock.patch.object(helper, 'this_system', lambda: 'linux'), self.stubborn_round()):
            self.assertTrue(helper.run_off(self.root).ok)


class PhotoTests(StubbornCase):
    """The photo catalog, while the helper is at work on it. No exiftool: a
    function answers in its place."""

    PHOTO = 'photos/thomas-hartley-portrait.jpg'

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        with mock.patch.object(photoindex, '_run_exiftool', cls.captions('An old barn')):
            photoindex.run_scan(cls.template, _lib.load_fha_yaml(cls.template))

    @staticmethod
    def captions(words: str):
        return lambda paths, fields=None: [
            {'SourceFile': str(path), 'Caption-Abstract': words, 'Keywords': []} for path in paths]

    def find(self, words: str) -> tuple[str, int]:
        found = photoindex.run_find(self.root, self.config, text=words)
        return found['status'], len(found['rows'])

    def test_photos_are_found_while_they_are_scanned(self) -> None:
        for n in range(60):
            (self.root / 'photos' / f'scan {n:02}.jpg').write_bytes(b'made up')
        seen = []

        def slowly(paths, fields=None):
            seen.append(self.find('barn'))
            return self.captions('A new wagon ' * 9000)(paths)      # 100 KB each
        with (mock.patch.object(photoindex, '_run_exiftool', slowly),
              mock.patch.object(photoindex, '_EXIFTOOL_BATCH_SIZE', 30)):
            photoindex.run_scan(self.root, self.config, full=True)
        self.assertEqual(seen, [('stale', 10)] * 3)
        self.assertEqual(self.find('barn')[1], 0)
        self.assertEqual(self.find('wagon')[1], 70)

    def test_a_library_that_only_the_catalog_knows_can_be_away_too(self) -> None:
        with contextlib.closing(sqlite3.connect(self.root / '.cache' / 'index.sqlite')) as conn, conn:
            conn.execute("DELETE FROM source_files WHERE path LIKE 'photos/%'")
        self.assertEqual(index.folders_away(self.root, self.config), [])
        (self.root / 'photos').rename(self.root.parent / 'elsewhere')
        self.assertEqual(index.folders_away(self.root, self.config), ['photos'])

    def test_a_scan_that_is_ended_leaves_the_catalog_readable(self) -> None:
        code = (f'import os, sys; sys.path.insert(0, {str(TOOLS)!r}); import _lib, photoindex\n'
                f'from pathlib import Path\nroot = Path({str(self.root)!r})\n'
                'asked = []\n'
                'def answer(paths, fields=None):\n'
                '    asked.append(paths)\n'
                '    if len(asked) == 10: os._exit(9)\n'
                '    return [{"SourceFile": str(p), "Caption-Abstract": "wagon " * 900000} for p in paths]\n'
                'photoindex._run_exiftool, photoindex._EXIFTOOL_BATCH_SIZE = answer, 1\n'
                'photoindex.run_scan(root, _lib.load_fha_yaml(root), full=True)')
        self.assertEqual(subprocess.run([sys.executable, '-c', code], timeout=60).returncode, 9)
        # Lint and others open it read-only, and so cannot undo what was not finished.
        with contextlib.closing(sqlite3.connect(
                _lib.sqlite_readonly_uri(self.root / '.cache' / 'photos.sqlite'), uri=True)) as conn:
            self.assertEqual(conn.execute('SELECT DISTINCT caption FROM photos').fetchall(), [('An old barn',)])

    def test_the_photo_commands_ask_the_helper_to_step_aside(self) -> None:
        person, path = 'p-de957bcda1', self.root / self.PHOTO
        item = {'path': self.PHOTO, 'add': ['SITE: yes'], 'remove': []}
        done = {path: None}
        for what, seam, answer, run in (
                ('tagged', '_run_exiftool_write', done,
                 lambda: photoindex.apply_tag_person(self.root, self.config, person, [self.PHOTO])),
                ('untagged', '_run_exiftool_remove', done,
                 lambda: photoindex.apply_untag_person(self.root, self.config, person, [self.PHOTO], {})),
                ('written', '_run_exiftool_write_comment', done,
                 lambda: photoindex.run_set_summary(self.root, self.config, 'A barn', [self.PHOTO])),
                ('written', 'write_embedded_keywords', None,
                 lambda: photoindex.apply_publish(self.root, self.config, [item]))):
            with (self.subTest(seam), mock.patch.object(photoindex, seam, lambda *a, _said=answer, **k: _said),
                  mock.patch.object(photoindex, '_run_exiftool_read_comments', lambda paths: {path: ('', None)}),
                  contextlib.redirect_stderr(io.StringIO())):
                (self.root / 'ready.txt').unlink(missing_ok=True)
                with self.stubborn_round('photos.sqlite', 'photos'):
                    self.assertEqual(run()[what], [self.PHOTO])


class RealRoundTests(ExampleCase):

    def files(self) -> dict[str, str]:
        return {path.relative_to(self.root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
                for path in sorted(self.root.rglob('*')) if path.is_file()
                and path.relative_to(self.root).parts[0] not in ('.cache', 'generated')}

    def edit(self) -> None:
        source = next((self.root / 'sources' / 'census').glob('*.md'))
        source.write_text(source.read_text(encoding='utf-8') + '\nThe word quicksilver.\n', encoding='utf-8')
        page = next((self.root / 'documents').rglob('*.txt'))
        page.write_text(page.read_text(encoding='utf-8') + '\nAnother line.\n', encoding='utf-8')

    def test_no_record_is_changed_and_a_hand_edit_is_taken_up(self) -> None:
        self.edit()
        (self.root / 'generated' / 'site-linked').mkdir(parents=True)
        before = self.files()
        code, said = fha_says('helper', 'round', '--long', '--root', str(self.root))
        self.assertEqual(code, 0, said)
        self.assertEqual(self.files(), before)
        for words in ('took up 1 changed record', 'brought the index', 'checked the whole archive',
                      'your private preview up to date'):
            self.assertIn(words, said)
        self.assertTrue((self.root / 'generated' / 'site-linked' / 'index.html').is_file())
        self.assertFalse(_lib.record_manifest_is_stale(self.root))
        with contextlib.closing(sqlite3.connect(self.root / '.cache' / 'index.sqlite')) as conn:
            self.assertEqual(conn.execute(
                "SELECT count(*) FROM notes_fts WHERE notes_fts MATCH 'quicksilver'").fetchone()[0], 1)
        ended, _errors, warnings = last_check.when_and_counts(self.root)
        self.assertLess(time.time() - ended, 120)
        self.assertIn(f'It found {warnings} warnings', '\n'.join(helper.status_lines(self.root, on=True)))

    def test_new_pages_are_read_ahead_once(self) -> None:
        page = next((self.root / 'documents').rglob('*.txt'))
        copy = page.with_suffix('.html')
        copy.write_text('<html><body><p>A saved page.</p></body></html>', encoding='utf-8')
        source, = (path for path in (self.root / 'sources').rglob('*.md')
                   if page.name in path.read_text(encoding='utf-8'))
        text = source.read_text(encoding='utf-8')
        entry = f'  - file: {copy.relative_to(self.root).as_posix()}\n    role: page-copy\n'
        source.write_text(text.replace('files:\n', 'files:\n' + entry, 1), encoding='utf-8')
        fha_says('index', source.stem.rsplit('_', 1)[1], '--root', str(self.root))
        (self.root / '.cache' / 'page-text.sqlite').unlink(missing_ok=True)
        self.assertEqual(helper._pages_to_read(self.root, self.config), [copy])
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(helper.read_ahead(self.root), 0)
        self.assertIn('read 1 saved page', out.getvalue())
        self.assertEqual(helper._pages_to_read(self.root, self.config), [])

    def test_the_short_part_reads_no_longer_than_its_two_minutes(self) -> None:
        """And keeps each page as it is read: it can be ended at any moment."""
        self.assertEqual(helper.READ_AHEAD_SECONDS, 120)
        pages = [self.root / 'documents' / f'page {n}.html' for n in range(4)]
        for page in pages:
            page.write_text('<html><body><p>A saved page.</p></body></html>', encoding='utf-8')
        clock, kept, given = [0.0], [], []

        def fifty_seconds(path: Path) -> str:
            with contextlib.closing(sqlite3.connect(self.root / '.cache' / 'page-text.sqlite')) as conn:
                kept.append(conn.execute('SELECT count(*) FROM page_text').fetchone()[0])
            clock[0] += 50
            return 'A saved page.'
        (self.root / '.cache' / 'page-text.sqlite').unlink(missing_ok=True)
        with (mock.patch.object(time, 'monotonic', lambda: clock[0]),
              mock.patch.object(_lib, 'read_searchable_text', fifty_seconds),
              mock.patch.object(helper, '_pages_to_read', lambda root, config: pages),
              mock.patch.object(index, 'fill_fingerprints', lambda *a, seconds: given.append(seconds) or 0),
              contextlib.redirect_stdout(io.StringIO()) as out):
            helper.read_ahead(self.root)
        self.assertEqual(kept, [0, 1, 2])
        self.assertIn('read 3 saved pages', out.getvalue())
        self.assertEqual(given, [0.0], 'nothing is left for the pictures')

    def test_pictures_are_read_no_longer_than_allowed(self) -> None:
        with contextlib.closing(sqlite3.connect(self.root / '.cache' / 'index.sqlite')) as conn, conn:
            conn.execute('UPDATE source_files SET fingerprint = NULL')
        clock = [0.0]

        def fifty_seconds(path: Path) -> str:
            clock[0] += 50
            return 'f'
        with (mock.patch.object(index, 'kept_fingerprint', fifty_seconds),
              mock.patch.object(time, 'monotonic', lambda: clock[0])):
            self.assertEqual(index.fill_fingerprints(self.root, self.config, seconds=20), 1)

    def test_the_short_part_leaves_a_full_rebuild_for_later(self) -> None:
        (self.root / '.cache' / 'index.sqlite').unlink()
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(helper.read_ahead(self.root), 0)
        self.assertIn('left the index for the long part', out.getvalue())
        self.assertFalse((self.root / '.cache' / 'index.sqlite').exists())

    def test_every_answer_is_the_same_without_it(self) -> None:
        self.edit()
        twin = self.root.with_name('twin') / 'archive'
        shutil.copytree(self.root, twin)
        self.assertEqual(fha_says('helper', 'round', '--long', '--root', str(self.root))[0], 0)
        for command in (['report'], ['find', '--text', 'quicksilver'], ['find', 'Hartley'], ['doctor']):
            with self.subTest(command):
                answers = []
                for root in (self.root, twin):
                    code, said = fha_says(*command, '--root', str(root))
                    # Its line in doctor, and when the documents were last looked
                    # through, are all it may add. Answers that rank alike come
                    # in any order, and by how many seconds a file is older than
                    # another depends on the computer.
                    said = re.sub(r'\bby \d+s\b', 'by some seconds', said)
                    answers.append((code, sorted(
                        line for line in said.replace(str(root), 'ROOT').replace(root.as_posix(), 'ROOT').splitlines()
                        if line and not line.startswith(('helper: ', 'Transcripts and attached files were last')))))
                self.assertEqual(*answers)

    def test_no_screen_to_print_on(self) -> None:
        """pythonw.exe gives a program no stdout and no stderr."""
        code = (f'import sys; sys.path.insert(0, {str(TOOLS)!r}); sys.stdout = sys.stderr = None\n'
                'import helper\n'
                f'raise SystemExit(helper._standalone_main(["round", "--root", {str(self.root)!r}]))')
        self.edit()
        run = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, timeout=100)
        self.assertEqual((run.returncode, run.stdout, run.stderr), (0, '', ''))
        log = (self.root / '.cache' / 'helper' / 'log.txt').read_text(encoding='utf-8')
        self.assertIn('The helper took up 1 changed record', log)
        self.assertNotIn('Traceback', log)
        with (contextlib.redirect_stdout(io.StringIO()) as out,
              mock.patch.object(helper, 'run_round', functools.partial(helper.run_round, idle=lambda: 0.0))):
            helper._cmd_round(self.root, False)
        self.assertEqual(out.getvalue(), 'The helper found nothing new.\n')
        self.assertEqual((self.root / '.cache' / 'helper' / 'log.txt').read_text(encoding='utf-8'), log,
                         'the log says nothing of a round with nothing to do')


if __name__ == '__main__':
    unittest.main()
