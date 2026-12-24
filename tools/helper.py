#!/usr/bin/env python3
"""
helper.py - fha helper: one optional background task that works ahead (TOOLING §13g).

What the owner gains: search, the report and the checks answer at once,
because what they would have to look for first has been done already, while he
was not waiting for it.

    fha helper on       set it up on this computer, for this archive
    fha helper off      take it away again, and stop a round that is running
    fha helper          is it on, what did it do last, what went wrong
    fha helper round    what the task runs; `--long` does the daily part now

The computer's own scheduler starts a round every 15 minutes, and the round
ends when its work is done: nothing stays in memory. A round has a short part
(take up records changed by hand, read new pages and pictures ahead) and, once
a day, a long part (`CHORES`), when no other fha command has run for ten
minutes and every folder of the archive can be reached. It writes below `.cache/` and `generated/`
alone, so everything it makes can be made again, and no command needs it.

Stepping aside. The round holds the heavy-run lock, marked as the helper's,
and runs each chore as a process of its own. Whoever wants the lock leaves a
note beside it (`_lib.HELPER_NOTE_NAME`). The chore looks for that note and
stops as it does for Ctrl+C (the site build as for `fha site --stop`); the
round looks for it too, and ends a chore that has not stopped after
`GRACE_SECONDS`. That may be at any moment: the databases undo what was not
finished, the small files beside them are put in place whole, and the site
build begins again from its journal, or anew.

CODE MAP
  read_state / note_state   - .cache/helper/state.json; damaged reads as "never ran"
  write_log                 - .cache/helper/log.txt, the last few hundred lines
  run_system                - the one door to schtasks, launchctl and crontab
  entry_name, windows_task, mac_agent, cron_line - the entry for each system
  add_entry, remove_entry, is_on                 - put it in, take it out, look
  idle_seconds, resting, helper_day, _must_wait  - when there is something to do
  CHORES, run_chore, run_round                   - a round, seen from the round
  chore_main, read_ahead                         - a chore, seen from its process
  status_lines, doctor_line, trouble             - what status, doctor and report say
  register, _cmd_helper, _standalone_main        - the command line
"""
from __future__ import annotations

import argparse
import contextlib
import datetime
import getpass
import hashlib
import json
import os
import plistlib
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path
from typing import Callable, NamedTuple
from xml.sax.saxutils import escape

import last_check
from _lib import (
    EXIT_CLEAN,
    EXIT_FAILURE,
    EXIT_WARNINGS,
    HELPER_CHORE_ENV,
    FhaConfigError,
    HeavyRunBusy,
    Result,
    ask_helper_to_step_aside,
    configure_utf8_stdout,
    heavy_run_lock,
    helper_note_path,
    is_markup_text_file,
    load_fha_yaml,
    note_index_rounds,
    pid_is_running,
    resolve_path,
    resolve_root_arg,
    warm_page_text_cache,
    write_text_exact_atomic,
)

configure_utf8_stdout()

EVERY_MINUTES = 15
QUIET_SECONDS = 600        # the long part starts when nobody was at the computer, and no
                           # other fha command ran, for this long
# How long the long part waits after it was cut short or failed once, twice and
# three times in one day; after that, until the next day. A minute less than it
# says in the guide, because a round never starts at the exact second.
RETRY_AFTER = (14 * 60, 59 * 60, 239 * 60)
READ_AHEAD_SECONDS = 120   # the most a short part spends on pages and pictures
DAY_STARTS_AT = 1          # o'clock: the long part of a new day may begin
GRACE_SECONDS = 1.5        # a chore asked to stop is ended after this long
LOOK_SECONDS = 0.25        # how often the note is looked for
LOG_LINES = 400
SILENT_DAYS = 7            # the report speaks up after a week without a round,
FAILED_TIMES = 3           # or when one chore has failed this often in a row
STOPPED = 130              # the exit code of a chore that stopped because it was asked to
FINISHED = 10              # a chore that came to its end adds this to its command's exit
                           # code: 1 is also what Python and Windows give one cut short
CREATE_NO_WINDOW = 0x08000000


# ── What the helper remembers ─────────────────────────────────────────────────

# round   when the last round ended          did     what that round did, in words
# long    when a day's long part was done    done    chore -> the day it was last done
# failed  chore -> [times in a row, why]     since   when it was turned on
# entry   the name of its entry here         root    the archive's folder at that time
# tries   [day, times, when]: the long part was begun and not finished
# away    the folders it could not reach, for which the long part waits
_STATE_KINDS = {'round': (int, float), 'did': str, 'long': (int, float), 'done': dict,
                'failed': dict, 'since': (int, float), 'entry': str, 'root': str,
                'tries': list, 'away': str}


def _folder(root: Path) -> Path:
    return root / '.cache' / 'helper'


def read_state(root: Path) -> dict:
    """What the helper noted of itself. A missing or damaged file, or a note
    in it that is not what it should be, reads as never having happened."""
    try:
        raw = json.loads((_folder(root) / 'state.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    state = {key: raw[key] for key, kind in _STATE_KINDS.items() if isinstance(raw.get(key), kind)}
    state['failed'] = {
        name: entry for name, entry in state.get('failed', {}).items()
        if isinstance(entry, list) and len(entry) == 2
        and isinstance(entry[0], int) and isinstance(entry[1], str)}
    if [type(value) for value in state.get('tries', ())] not in ([str, int, float], [str, int, int]):
        state.pop('tries', None)
    return state


def note_state(root: Path, /, **notes) -> None:
    """Change these notes and keep the others; None takes one away."""
    state = read_state(root) | notes
    _folder(root).mkdir(parents=True, exist_ok=True)
    write_text_exact_atomic(
        _folder(root) / 'state.json',
        json.dumps({k: v for k, v in state.items() if v is not None}, indent=1, sort_keys=True) + '\n')


_TIMES = re.compile(r' \(\d+ times in a row\)')


def write_log(root: Path, text: str) -> None:
    """Add lines to the log, with the time, and drop the oldest. One line that
    says what the last one says is left out, however often it happened by now:
    a drive can be away for weeks, and a mistake in fha.yaml can stay as long."""
    path = _folder(root) / 'log.txt'
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        old = path.read_text(encoding='utf-8', errors='replace').splitlines() if path.is_file() else []
        if old and _TIMES.sub('', text) == _TIMES.sub('', old[-1].partition('  ')[2]):
            return
        new = [f'{datetime.datetime.now():%Y-%m-%d %H:%M}  {line}' for line in text.splitlines()]
        path.write_text('\n'.join([*old, *new][-LOG_LINES:]) + '\n', encoding='utf-8')
    except OSError:
        pass       # a log that cannot be written stops nothing


# ── The entry in the computer's scheduler ─────────────────────────────────────

class HelperError(Exception):
    """Why the entry could not be made or taken away, in plain words."""


def this_system() -> str:
    return 'windows' if os.name == 'nt' else 'mac' if sys.platform == 'darwin' else 'linux'


def run_system(argv: list[str], text: str | None = None) -> tuple[int, str, str]:
    """Run schtasks, launchctl or crontab: (exit code, output, error output).
    127 when the computer has no such program. Every call to them goes
    through here, so a test can stand in for the computer. `surrogateescape`
    hands back a crontab line in another encoding byte for byte."""
    flags = {'creationflags': CREATE_NO_WINDOW} if os.name == 'nt' else {}
    try:
        done = subprocess.run(
            argv, capture_output=True, timeout=60, check=False, **flags,
            **({'stdin': subprocess.DEVNULL} if text is None
               else {'input': text.encode('utf-8', 'surrogateescape')}))
    except (OSError, subprocess.TimeoutExpired) as e:
        return 127, '', str(e)
    return (done.returncode, done.stdout.decode('utf-8', 'surrogateescape'),
            done.stderr.decode('utf-8', 'replace').strip())


def entry_name(root: Path) -> str:
    """The entry's name: the archive folder's own, and six characters that
    stand for where it is, so that two folders called Archive get two."""
    where = hashlib.sha1(os.path.normcase(str(root)).encode('utf-8', 'surrogateescape')).hexdigest()[:6]
    folder = ' '.join(re.sub(r'[\\/:*?"<>|%\x00-\x1f]', ' ', root.name or str(root)).split())
    return f'Family archive helper ({folder} {where})'


def _round_words(root: Path) -> list[str]:
    """What the entry gives Python to run."""
    return [str(Path(__file__).resolve()), 'round', '--root', str(root)]


def windowless_python() -> str | None:
    """The Python that opens no window: pythonw.exe beside this one, or pyw.exe."""
    here = Path(sys.executable)
    for name in ('pythonw.exe', 'pyw.exe'):
        if here.with_name(name).is_file():
            return str(here.with_name(name))
    return shutil.which('pyw.exe')


def windows_task(root: Path, python: str, user: str, start: datetime.datetime) -> str:
    """The Task Scheduler definition. Priority 7 is below normal, for the
    processor and for the disk."""
    arguments = subprocess.list2cmdline(_round_words(root))
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Works ahead for the family archive in {escape(str(root))}. It never changes a record. Turn it off with: fha helper off</Description>
  </RegistrationInfo>
  <Triggers>
    <TimeTrigger>
      <Repetition>
        <Interval>PT{EVERY_MINUTES}M</Interval>
        <StopAtDurationEnd>false</StopAtDurationEnd>
      </Repetition>
      <StartBoundary>{start:%Y-%m-%dT%H:%M:%S}</StartBoundary>
      <Enabled>true</Enabled>
    </TimeTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>{escape(user)}</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>true</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>true</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT8H</ExecutionTimeLimit>
    <Priority>7</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{escape(python)}</Command>
      <Arguments>{escape(arguments)}</Arguments>
    </Exec>
  </Actions>
</Task>
"""


def mac_label(name: str) -> str:
    """launchd's name for the entry: plain letters, digits and hyphens."""
    return re.sub(r'[^A-Za-z0-9]+', '-', name).strip('-')


def mac_agent_path(name: str) -> Path:
    return Path.home() / 'Library' / 'LaunchAgents' / f'{mac_label(name)}.plist'


def mac_agent(root: Path, name: str) -> bytes:
    """The LaunchAgent's file; plistlib writes any path the way launchd reads it."""
    return plistlib.dumps({
        'Label': mac_label(name),
        'ProgramArguments': [sys.executable, *_round_words(root)],
        'StartInterval': EVERY_MINUTES * 60,
        'RunAtLoad': False,
        'ProcessType': 'Background',
        'LowPriorityIO': True,
        'Nice': 10,
    })


def cron_mark(name: str) -> str:
    """The comment that ends our crontab line, by which it is found again."""
    return f'# fha helper: {name}'


def cron_line(root: Path, name: str) -> str:
    """The crontab line. cron reads a bare % as the end of the command."""
    slow = 'nice -n 19' + (' ionice -c3' if shutil.which('ionice') else '')
    command = shlex.join([sys.executable, *_round_words(root)]).replace('%', r'\%')
    return f'*/{EVERY_MINUTES} * * * * {slow} {command} >/dev/null 2>&1 {cron_mark(name)}'


def _crontab() -> list[str]:
    """The lines of the user's crontab. Refuses when it cannot be read: the
    whole of it is written back, so what was not seen would be lost."""
    code, out, err = run_system(['crontab', '-l'])
    if code == 127:
        raise HelperError('this computer has no `crontab`, which starts the helper on Linux. '
                          'Install cron (on Ubuntu or Debian: `sudo apt install cron`), then run this again')
    if code and 'no crontab' not in err.lower():
        raise HelperError(f'your crontab could not be read: {err or "crontab gave no reason"}')
    return out.splitlines(keepends=True) if not code else []


def _write_crontab(lines: list[str]) -> None:
    code, _out, err = run_system(['crontab', '-'], ''.join(lines))
    if code:
        raise HelperError(f'your crontab could not be written: {err or "crontab gave no reason"}')


def _windows_reason(said: str) -> str:
    """What schtasks answered, to stand inside a sentence of ours."""
    return said.strip().removeprefix('ERROR: ').rstrip('.') or 'it gave no reason'


def add_entry(root: Path, name: str) -> None:
    """Put the entry in, in place of one of the same name. Raises HelperError."""
    system = this_system()
    if system == 'windows':
        python = windowless_python()
        if python is None:
            raise HelperError(f'there is no pythonw.exe beside {sys.executable}, and without it a black window '
                              'would open every 15 minutes. Install Python from python.org, then run this again')
        user = os.environ.get('USERNAME') or getpass.getuser()
        if os.environ.get('USERDOMAIN'):
            user = f'{os.environ["USERDOMAIN"]}\\{user}'
        with tempfile.TemporaryDirectory() as tmp:
            xml = Path(tmp) / 'task.xml'
            xml.write_text(windows_task(root, python, user, datetime.datetime.now()), encoding='utf-16')
            code, out, err = run_system(['schtasks', '/Create', '/TN', name, '/XML', str(xml), '/F'])
        if code:
            raise HelperError(f'Windows did not take the task: {_windows_reason(err or out)}')
    elif system == 'mac':
        path = mac_agent_path(name)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.exists():
                run_system(['launchctl', 'unload', str(path)])
            path.write_bytes(mac_agent(root, name))
        except OSError as e:
            raise HelperError(f'{path} could not be written: {e.strerror or e}') from e
        _code, _out, err = run_system(['launchctl', 'load', '-w', str(path)])
        if not has_entry(name):        # `load` says 0 even when it refused
            raise HelperError(f'macOS did not take the helper: {err or "launchctl gave no reason"}')
    else:
        mark = cron_mark(name)
        lines = [line for line in _crontab() if not line.rstrip('\r\n').endswith(mark)]
        if lines and not lines[-1].endswith('\n'):
            lines[-1] += '\n'
        _write_crontab([*lines, cron_line(root, name) + '\n'])


def remove_entry(name: str) -> bool:
    """Take the entry out; False when there was none. Raises HelperError."""
    if not has_entry(name):
        return False
    system = this_system()
    if system == 'windows':
        code, out, err = run_system(['schtasks', '/Delete', '/TN', name, '/F'])
        if code:
            raise HelperError(f'Windows did not delete the task: {_windows_reason(err or out)}')
    elif system == 'mac':
        run_system(['launchctl', 'unload', '-w', str(mac_agent_path(name))])
        try:
            mac_agent_path(name).unlink(missing_ok=True)
        except OSError as e:
            raise HelperError(f'{mac_agent_path(name)} could not be deleted: {e.strerror or e}') from e
    else:
        mark = cron_mark(name)
        _write_crontab([line for line in _crontab() if not line.rstrip('\r\n').endswith(mark)])
    return True


def has_entry(name: str) -> bool:
    """Is there an entry of this name? No when the computer cannot say."""
    system = this_system()
    if system == 'windows':
        return run_system(['schtasks', '/Query', '/TN', name])[0] == 0
    if system == 'mac':
        return (mac_agent_path(name).is_file()
                and run_system(['launchctl', 'list', mac_label(name)])[0] == 0)
    code, out, _err = run_system(['crontab', '-l'])
    return code == 0 and any(line.endswith(cron_mark(name)) for line in out.splitlines())


def is_on(root: Path) -> bool:
    return has_entry(entry_name(root))


def _remove_entry_of_old_place(root: Path) -> bool:
    """The archive was moved or renamed: take out the entry for where it was.
    Not when an archive is still there, since then this one is a copy. False
    when there was none."""
    state = read_state(root)
    old = state.get('root')
    return bool(old and state.get('entry') not in (None, entry_name(root))
                and not (Path(old) / 'fha.yaml').is_file() and remove_entry(state['entry']))


# ── When there is something to do ─────────────────────────────────────────────

def idle_seconds() -> float | None:
    """How long nobody has touched the keyboard or the mouse; None where that
    is not known (Mac, Linux)."""
    if os.name != 'nt':
        return None
    import ctypes
    from ctypes import wintypes

    class LastInput(ctypes.Structure):
        _fields_ = [('cbSize', wintypes.UINT), ('dwTime', wintypes.DWORD)]

    last = LastInput(ctypes.sizeof(LastInput), 0)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(last)):
        return None
    # Both count milliseconds since the start and begin again at 2**32.
    return ((ctypes.windll.kernel32.GetTickCount() - last.dwTime) & 0xFFFFFFFF) / 1000


def _fha_ran_since(root: Path, when: float, until: float = float('inf')) -> bool:
    """Has another command written in `.cache/` since? Nearly every one that
    writes a record does (the index, the lock), and none has to know of the
    helper for it. The helper notes the time once its own writing is done.
    `until` is now, for a caller that must not wait for a time still to come
    (the clock was set back)."""
    try:
        with os.scandir(root / '.cache') as entries:
            times = [entry.stat().st_mtime for entry in entries if entry.is_file()]
        return any(when < time_ <= until for time_ in [os.stat(root / '.cache').st_mtime, *times])
    except OSError:
        return True


def resting(root: Path, state: dict, now: float, idle: float | None) -> bool:
    """Has nobody touched the computer, and no fha command run, since the last
    round? Then there is nothing new to take up, and the disk is left alone."""
    last = state.get('round', 0)
    return idle is not None and 0 < last <= now and idle > now - last and not _fha_ran_since(root, last)


def _must_wait(root: Path, state: dict, now: float) -> bool:
    """Is it too early for the long part? It is while the owner is at work
    here, since each of its chores begins anew after a stop, and for a while
    after it was cut short or failed, longer each time."""
    if _fha_ran_since(root, now - QUIET_SECONDS, now):         # its own last round counts too
        return True
    day, times, when = state.get('tries', ('', 0, 0))
    return day == helper_day(now) and (times > len(RETRY_AFTER) or 0 <= now - when < RETRY_AFTER[times - 1])


def helper_day(now: float) -> str:
    """The day the long part belongs to: a new one begins at 1 a.m."""
    return (datetime.datetime.fromtimestamp(now) - datetime.timedelta(hours=DAY_STARTS_AT)).date().isoformat()


# ── A round ───────────────────────────────────────────────────────────────────

class Chore(NamedTuple):
    name: str
    argv: tuple[str, ...]              # the fha command it is
    did: str                           # "the helper ..."
    failed: str                        # "the helper could not ..."
    here: Callable[[Path], bool] = lambda root: True   # has this archive a use for it?


def _has_preview(root: Path) -> bool:
    """The private preview was built before. A build that was cut off as it put
    the new folder in place leaves the old one under another name."""
    import site_journal
    folder = root / 'generated' / 'site-linked'
    return folder.is_dir() or bool(folder.parent.is_dir() and site_journal.aside_folders(folder))


# The long part, in the order in which each one uses what the one before made.
CHORES = (
    Chore('index', ('index', '--catch-up', '--no-wait'),
          'brought the index up to date', 'bring the index up to date'),
    Chore('check', ('lint', '--no-wait'),
          'checked the whole archive', 'check the whole archive'),
    Chore('photos', ('photoindex', '--no-wait'),
          'brought the photo catalog up to date', 'bring the photo catalog up to date',
          lambda root: (root / '.cache' / 'photos.sqlite').is_file()),
    Chore('preview', ('site', '--linked', '--no-wait', '--quiet'),
          'brought your private preview up to date', 'bring your private preview up to date',
          _has_preview),
)
AHEAD = 'ahead'          # the short part; its last line of output says what it did
NOTHING = 'found nothing new'
_COULD_NOT = {chore.name: chore.failed for chore in CHORES} | {
    AHEAD: 'take up what you changed', 'round': 'finish a round', 'settings': 'read your settings'}


def _console_python() -> str:
    """The Python for a chore. Under pythonw, which has no window to hide, a
    program the chore starts (exiftool) would open one of its own; python.exe
    gets a hidden window, and what it starts shares that."""
    here = Path(sys.executable)
    console = here.with_name('python.exe')
    return str(console) if here.name.lower() == 'pythonw.exe' and console.is_file() else str(here)


def _end(proc: subprocess.Popen) -> None:
    """End a chore and whatever it started, at once."""
    if os.name == 'nt':
        run_system(['taskkill', '/T', '/F', '/PID', str(proc.pid)])
        if proc.poll() is None:
            proc.kill()
    else:
        with contextlib.suppress(OSError):
            os.killpg(proc.pid, signal.SIGKILL)       # it leads a group of its own
    proc.wait()


def run_chore(root: Path, name: str, argv: list[str] | None = None) -> tuple[int | None, str]:
    """Run one chore in its own process: (its exit code, the last line it
    printed), or (None, '') when it stopped because someone wanted the lock.
    `argv` is a test's own chore."""
    argv = argv or [_console_python(), str(Path(__file__).resolve()), 'chore', name, str(root), str(os.getpid())]
    output = _folder(root) / 'chore-output.txt'
    output.parent.mkdir(parents=True, exist_ok=True)
    own = {'creationflags': CREATE_NO_WINDOW} if os.name == 'nt' else {'start_new_session': True}
    env = dict(os.environ, PYTHONUTF8='1', PYTHONIOENCODING='utf-8', **{HELPER_CHORE_ENV: name})
    note, end_at, code = helper_note_path(root), None, None
    with open(output, 'wb') as sink:
        proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=sink, stderr=subprocess.STDOUT,
                                env=env, **own)
        try:
            while code is None:
                try:
                    code = proc.wait(LOOK_SECONDS)
                except subprocess.TimeoutExpired:
                    if end_at is None and note.exists():
                        end_at = time.monotonic() + GRACE_SECONDS     # the chore has seen it too
                    if end_at is not None and time.monotonic() > end_at:
                        _end(proc)
                        code = STOPPED
        except BaseException:
            _end(proc)
            raise
        if note.exists():
            _end(proc)                 # what it had started, if that is still there
    lines = [line for line in output.read_text(encoding='utf-8', errors='replace').splitlines() if line.strip()]
    if lines != [NOTHING]:             # most rounds: the log would hold little else
        write_log(root, '\n'.join(lines[-40:]))
    if code == STOPPED:
        return None, ''
    code = code - FINISHED if FINISHED <= code < FINISHED + EXIT_FAILURE else EXIT_FAILURE
    errors = [line for line in lines if line.startswith('ERROR')]
    return code, (errors or lines or ['it ended without saying why'])[-1].strip()


def _clear_note(root: Path) -> None:
    """Windows can refuse this for the moment in which someone writes the note."""
    with contextlib.suppress(OSError):
        helper_note_path(root).unlink(missing_ok=True)


def _away_text(away: list[str]) -> str:
    return (f'The daily part waits, because this could not be reached: {", ".join(away)}. Connect the drive, or '
            'let the cloud folder sync. If you emptied the folder yourself, put any file in it.')


def run_round(root: Path, *, long: bool = False, clock: Callable[[], float] = time.time,
              idle: Callable[[], float | None] = idle_seconds,
              start: Callable[[Path, str], tuple[int | None, str]] = run_chore) -> Result:
    """One round. `long` does all of the long part now, whatever the hour.

    The long part does not begin while a folder of the archive cannot be
    reached: the check would count each file there as missing, and the preview
    would lose its pages. A chore during which one went away is not done.

    `data['ended']` is why it ended: 'away' (the archive cannot be reached),
    'settings' (fha.yaml cannot be read), 'resting', 'busy', 'aside' (it made
    way for another command) or 'done'. Tests pass the clock, the idle time
    and what a chore answers."""
    import index
    if not (root / 'fha.yaml').is_file():
        return Result(data={'ended': 'away'})
    state, now = read_state(root), clock()
    day, done, failed = helper_day(now), dict(state.get('done', {})), dict(state.get('failed', {}))
    try:
        config = load_fha_yaml(root, strict=True)
    except FhaConfigError as e:
        why = str(e).splitlines()[0].split('. ')[0]
        failed['settings'] = [failed.get('settings', [0])[0] + 1,
                              f'{why}. Run `fha doctor` to see what it should look like']
        note_state(root, round=now, did='did nothing', failed=failed)
        return Result(ok=False, exit_code=EXIT_FAILURE, data={'ended': 'settings'}).add(
            'error', _failures({'settings': failed['settings']}, on=is_on(root))[0])
    due = [chore.name for chore in CHORES if chore.here(root) and (long or done.get(chore.name) != day)]

    def quiet() -> bool:
        still = idle()
        return long or still is None or still >= QUIET_SECONDS

    steps = [AHEAD] if long or not resting(root, state, now, idle()) else []
    if due and quiet() and (long or not _must_wait(root, state, now)):
        steps += due
    if not steps:
        return Result(data={'ended': 'resting'}).add(
            'info', 'Nothing to do: nobody has used the computer since the last round.')
    did, ended, began, away = [], 'done', False, []
    try:
        with heavy_run_lock(root, 'fha helper', wait=False, helper=True):
            _clear_note(root)                  # left by someone who has gone on since
            try:
                for name in steps:
                    if name != AHEAD:
                        if not quiet():
                            break              # somebody is back: the rest waits
                        away = index.folders_away(root, config)
                        if away:
                            break
                        if not began:
                            # Noted first: a computer switched off meanwhile counts too.
                            began, tries = True, state.get('tries', [day, 0, now])
                            note_state(root, tries=[day, tries[1] + 1 if tries[0] == day else 1, now])
                    code, said = start(root, name)
                    if code is None:
                        ended = 'aside'
                        break
                    if code == EXIT_FAILURE:
                        failed[name] = [failed.get(name, [0])[0] + 1, said]
                        continue
                    failed.pop(name, None)
                    if name == AHEAD:
                        did += [said] if said != NOTHING else []
                        continue
                    away = index.folders_away(root, config)
                    if away:
                        break
                    done[name] = day
                    did.append(next(c.did for c in CHORES if c.name == name))
            finally:
                _clear_note(root)
    except HeavyRunBusy as busy:
        return Result(ok=False, exit_code=EXIT_FAILURE, data={'ended': 'busy'}).add(
            'info', f'Another fha command is at work ({busy.holder}), so the helper did nothing.')
    # What this archive has no use for any more (a photo catalog deleted, say)
    # is no failure, and this round came to its end.
    failed = {name: entry for name, entry in failed.items()
              if name == AHEAD or any(c.name == name and c.here(root) for c in CHORES)}
    if began and ended == 'done' and not any(name in failed for name in due):
        note_state(root, tries=None)
    if due and all(done.get(name) == day for name in due) and ended == 'done':
        note_state(root, long=clock())
    if began or away or not due:
        note_state(root, away=', '.join(away) or None)
    # Noted once the lock is gone, so that all of the helper's own writing in
    # .cache/ is older than this time (`_fha_ran_since`).
    note_state(root, round=clock(), done=done, failed=failed,
               did=', '.join(did) or ('made way for another command' if ended == 'aside' else
                                      'could not do its work' if failed else NOTHING))
    result = Result(data={'ended': ended, 'did': did})
    if did or (ended == 'done' and not failed and not away):
        result.add('info', f'The helper {", ".join(did) or NOTHING}.')
    if ended == 'aside':
        result.exit_code = EXIT_WARNINGS
        result.add('info', 'Another fha command wanted the archive, so the helper stopped. '
                           'It goes on with the rest at a later round.')
    if away:
        result.exit_code = EXIT_WARNINGS
        result.add('info', _away_text(away))
    if failed:
        result.ok, result.exit_code = False, EXIT_FAILURE
        for line in _failures(failed, on=is_on(root)):
            result.add('error', line)
    return result


# ── A chore, in its own process ───────────────────────────────────────────────

def _watch(root: Path, name: str, parent: int, asked: threading.Event) -> None:
    """Stop this chore when the note is there, or when the round that started
    it is gone (its task was ended, say). Runs beside the chore's own work."""
    import _thread
    while True:
        time.sleep(LOOK_SECONDS)
        alone = os.getppid() != parent if os.name == 'posix' else not pid_is_running(parent)
        if not (alone or helper_note_path(root).exists()):
            continue
        if not asked.is_set():
            asked.set()
            if name == 'preview':
                import site_status
                request = root / site_status.STOP_FILE
                request.parent.mkdir(parents=True, exist_ok=True)
                request.write_text(json.dumps({'pid': os.getpid(), 'asked': time.time()}), encoding='utf-8')
            else:
                _thread.interrupt_main()
        if alone:
            time.sleep(GRACE_SECONDS)          # nobody is left to end it but itself
            if os.name == 'nt':
                run_system(['taskkill', '/T', '/F', '/PID', str(os.getpid())])
            else:
                os.killpg(os.getpgrp(), signal.SIGKILL)


def _low_disk_priority() -> None:
    """Windows: let every other program's reading and writing go first. A task
    of priority 7 has this already; whether what it starts has it too is not
    written down anywhere. 33 is ProcessIoPriority, and 1 is low."""
    with contextlib.suppress(Exception):
        import ctypes
        low = ctypes.c_int(1)
        ctypes.windll.ntdll.NtSetInformationProcess(ctypes.c_void_p(-1), 33, ctypes.byref(low), 4)


def chore_main(name: str, root: Path, parent: int) -> int:
    """The process of one chore: the ordinary fha command, watched."""
    signal.signal(signal.SIGINT, signal.default_int_handler)
    if os.name == 'nt':
        _low_disk_priority()
    asked = threading.Event()
    threading.Thread(target=_watch, args=(root, name, parent, asked), daemon=True).start()
    try:
        if name == AHEAD:
            code = read_ahead(root)
        else:
            import fha
            argv = next(chore.argv for chore in CHORES if chore.name == name)
            code = fha.main(['--root', str(root), *argv])
    except KeyboardInterrupt:
        code = STOPPED
    except Exception as e:  # noqa: BLE001 - the round notes it and goes on
        traceback.print_exc(file=sys.stdout)
        print(f'ERROR: {e or type(e).__name__}')
        code = EXIT_FAILURE
    if asked.is_set() and name == 'preview':
        import site_status
        site_status.clear_stop_request(root)
    return STOPPED if asked.is_set() or code == STOPPED else FINISHED + (code or 0)


def _pages_to_read(root: Path, fha_config: dict) -> list[Path]:
    """The filed saved pages whose words are not kept yet. Both sides are
    asked of the databases: looking at each file would go through one folder
    per source, every 15 minutes."""
    import sqlite3
    with contextlib.closing(sqlite3.connect(root / '.cache' / 'index.sqlite')) as conn:
        filed = conn.execute('SELECT DISTINCT path, mtime_ns, size FROM source_files '
                             'WHERE size IS NOT NULL').fetchall()
    kept: dict[str, tuple] = {}
    if (root / '.cache' / 'page-text.sqlite').is_file():
        with (contextlib.suppress(sqlite3.Error),
              contextlib.closing(sqlite3.connect(root / '.cache' / 'page-text.sqlite')) as conn):
            kept = {path: (mtime_ns, size) for path, mtime_ns, size
                    in conn.execute('SELECT path, mtime_ns, size FROM page_text')}
    pages = [(resolve_path(alias, fha_config, root), mtime_ns, size) for alias, mtime_ns, size in filed
             if is_markup_text_file(Path(alias))]
    return [path for path, mtime_ns, size in pages if kept.get(os.path.abspath(path)) != (mtime_ns, size)]


def read_ahead(root: Path, seconds: float = READ_AHEAD_SECONDS) -> int:
    """The short part: records changed by hand go into the index, then new
    saved pages and pictures are read, for `seconds` at most. An index that
    needs a full rebuild waits for the long part, since that can take long.
    The last line printed says what was done; it is empty for nothing."""
    import index
    config = load_fha_yaml(root, strict=True)
    result = index.update_index(root, config, changed=True, allow_full_rebuild=False)
    for message in result.messages:
        print(f'{message.level.upper()}: {message.text}')
    if result.data.get('fallback'):
        print(f'The index needs a full rebuild, because {result.data["fallback"]}.')
        print('left the index for the long part, which rebuilds it whole')
        return EXIT_CLEAN
    if result.exit_code == EXIT_FAILURE:
        return EXIT_FAILURE
    until = time.monotonic() + seconds
    pages = warm_page_text_cache(root, config, only=_pages_to_read(root, config), seconds=seconds)
    pictures = index.fill_fingerprints(root, config, seconds=max(0.0, until - time.monotonic()))
    records = len(result.data.get('reread') or ())
    did = [f'{verb} {n} {what}{"s" if n != 1 else ""}' for verb, n, what in (
        ('took up', records, 'changed record'), ('read', pages, 'saved page'),
        ('read', pictures, 'picture')) if n]
    print(', '.join(did) or NOTHING)
    return EXIT_CLEAN


# ── What is said about it ─────────────────────────────────────────────────────

def _failures(failed: dict, *, on: bool = True) -> list[str]:
    """One plain line for each chore that did not work. With the helper off
    nothing tries again by itself."""
    again = 'It tries again by itself.' if on else '`fha helper round --long` tries again.'
    return [f'The helper could not {_COULD_NOT.get(name, name)}'
            + (f' ({times} times in a row)' if times > 1 else '')
            + f': {why.removeprefix("ERROR: ").rstrip(".: ")}. {again}'
            for name, (times, why) in sorted(failed.items())]


def status_lines(root: Path, *, on: bool) -> list[str]:
    """What `fha helper` prints."""
    state = read_state(root)
    lines = ['The helper is on for this archive.' if on else
             'The helper is off for this archive, and nothing needs it. `fha helper on` turns it on.']
    if state.get('round'):
        lines.append(f'Last round: {last_check.when_text(state["round"])}. It '
                     + (state.get('did') or NOTHING) + '.')
        if state.get('long'):
            lines[1] += f' Daily part last done: {last_check.when_text(state["long"])}.'
        if state.get('away'):
            lines.append(_away_text([state['away']]))
    elif on:
        lines.append(f'It has not run yet; the first round comes within {EVERY_MINUTES} minutes.')
    check = last_check.when_and_counts(root)
    if check:
        ended, errors, warnings = check
        found = ' and '.join(f'{n} {word}{"s" if n != 1 else ""}' for n, word in
                             ((errors, 'error'), (warnings, 'warning')) if n)
        lines.append(f'Last whole check: {last_check.when_text(ended)}. It found '
                     + (f'{found}; `fha report` shows them.' if found else 'nothing wrong.'))
    return lines + _failures(state.get('failed', {}), on=on)


def doctor_line(root: Path) -> str:
    """What `fha doctor` says, after "helper: "."""
    if not is_on(root):
        return 'off; nothing needs it'
    state = read_state(root)
    if state.get('failed'):
        return f'on, but something did not work: run `fha helper`; what it did is in {_folder(root) / "log.txt"}'
    if state.get('away'):
        return 'on, but the daily part waits for a folder that cannot be reached: run `fha helper`'
    return 'on, ' + (f'last round {last_check.when_text(state["round"])}' if state.get('round') else 'no round yet')


def trouble(root: Path, now: float | None = None) -> str:
    """What `fha report` says: nothing, unless the helper is on and has had no
    round for a week or a chore has failed three times in a row. The computer
    is asked whether it is on only then."""
    state, now = read_state(root), time.time() if now is None else now
    last = state.get('round') or state.get('since')
    stuck = {name: entry for name, entry in state.get('failed', {}).items() if entry[0] >= FAILED_TIMES}
    silent = last is not None and now - last > SILENT_DAYS * 86400
    if not (stuck or silent) or not is_on(root):
        return ''
    if stuck:
        return ' '.join(_failures(stuck))
    return (f'The helper is on, but it has not finished a round for {int((now - last) // 86400)} days. '
            'Run `fha helper on` again to put it right.')


# ── Command line ──────────────────────────────────────────────────────────────

def run_on(root: Path) -> Result:
    """Set the entry up, or put right the one there is."""
    name = entry_name(root)
    try:
        _remove_entry_of_old_place(root)
        add_entry(root, name)
    except HelperError as e:
        return Result(ok=False, exit_code=EXIT_FAILURE).add('error', (
            f'The helper was not turned on: {e}. Everything works without it.'))
    note_state(root, entry=name, root=str(root), since=time.time())
    when = ('when nobody has used the computer for ten minutes' if this_system() == 'windows'
            else 'after 1 a.m., when you have run no fha command for ten minutes')
    return Result().add('info', (
        'The helper is on for this archive. Every 15 minutes it takes up what you changed by hand,\n'
        f'and reads new pages and pictures ahead. Once a day, {when},\n'
        'it checks the whole archive and brings the photo catalog and your private preview up to date.\n'
        'It never changes a record: it only writes what can be made again. What you start goes first.\n'
        'See how it is going with `fha helper`. Turn it off with `fha helper off`.\n'
        'If you once set up a nightly task for the index yourself, you can delete that one now.'))


def run_off(root: Path) -> Result:
    """Stop a round that is running, and take the entry out. When the helper
    last looked through the document folders is forgotten with it, or every
    report from then on would say how long ago that was."""
    ask_helper_to_step_aside(root)
    try:
        moved = _remove_entry_of_old_place(root)
        was_on = remove_entry(entry_name(root)) or moved
    except HelperError as e:
        return Result(ok=False, exit_code=EXIT_FAILURE).add('error', f'The helper was not turned off: {e}.')
    if _folder(root).is_dir():
        note_state(root, entry=None, root=None, since=None, away=None)
    if was_on and (root / '.cache').is_dir():
        note_index_rounds(root, documents=None, documents_before=None)
    return Result().add('info', 'The helper is off. Everything works as before, only some of it later.' if was_on
                        else 'The helper was not on for this archive, so there was nothing to turn off.')


def _cmd_round(root: Path, long: bool) -> int:
    """Run a round, print what came of it, and keep that in the log. The log
    says nothing of a round that had nothing to do."""
    unseen = sys.stdout is None           # started by pythonw.exe
    if unseen:
        _folder(root).mkdir(parents=True, exist_ok=True)
        sys.stdout = sys.stderr = open(_folder(root) / 'log.txt', 'a', encoding='utf-8', buffering=1)
    if os.name == 'posix':
        # cron and launchd know only the system's own programs; exiftool is
        # often in one of these.
        os.environ['PATH'] = os.pathsep.join([os.environ.get('PATH', os.defpath), '/usr/local/bin',
                                              '/opt/homebrew/bin', str(Path.home() / '.local' / 'bin')])
    try:
        result = run_round(root, long=long)
    except KeyboardInterrupt:
        print('Stopped. The helper goes on with the rest at a later round.', file=sys.stderr)
        return EXIT_FAILURE
    except Exception as e:  # noqa: BLE001 - noted, and tried again at the next round
        write_log(root, traceback.format_exc())
        failed = read_state(root).get('failed', {})
        failed['round'] = [failed.get('round', [0])[0] + 1, str(e) or type(e).__name__]
        with contextlib.suppress(OSError):
            note_state(root, failed=failed)
        result = Result(ok=False, exit_code=EXIT_FAILURE).add(
            'error', _failures({'round': failed['round']}, on=is_on(root))[0])
    for message in result.messages:
        if result.data.get('ended') not in ('resting', 'busy') and message.text != f'The helper {NOTHING}.':
            write_log(root, message.text)
        if not unseen:
            print(message.text)
    return result.exit_code


_CLI_DESCRIPTION = """\
Have the slow work done ahead, by one small task on this computer.

  fha helper on              Set it up for this archive (no administrator needed)
  fha helper off             Take it away again, and stop a round that is running
  fha helper                 Is it on, what did it do last, and what went wrong
  fha helper round           Do a round now, as the task does every 15 minutes
  fha helper round --long    The same, with the whole daily part

Every 15 minutes it takes up the records you changed by hand and reads new
pages and pictures ahead. Once a day it brings the index up to date, checks
the whole archive, and refreshes the photo catalog and your private preview if
you have them. It does that after 1 a.m., when no other fha command has run
for ten minutes and, on Windows, nobody has touched the computer for as long.
It waits while a drive with your documents or photos is not connected.

It never changes a record, and nothing needs it: without the helper every
command gives the same answer, only later. When you start something, the
helper stops and you go first. What it did is in .cache/helper/log.txt."""


def _add_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument('action', nargs='?', choices=['on', 'off', 'status', 'round'], default='status',
                   help='`on` sets it up, `off` takes it away, `round` does a round now, '
                        '`status` says how it is going (the default)')
    p.add_argument('--long', action='store_true',
                   help='With `round`: do the whole daily part now, whatever the time')
    p.add_argument('--root', metavar='PATH', help='Archive root')


def register(subparsers: argparse._SubParsersAction) -> None:
    p = subparsers.add_parser(
        'helper', help='Have the slow work done ahead by one small background task (on, off, status).',
        description=_CLI_DESCRIPTION, formatter_class=argparse.RawDescriptionHelpFormatter)
    _add_arguments(p)
    p.set_defaults(func=_cmd_helper)


def _cmd_helper(args: argparse.Namespace) -> int:
    if args.long and args.action != 'round':
        print('ERROR: `--long` goes with `round`: run `fha helper round --long`.', file=sys.stderr)
        return EXIT_FAILURE
    root = resolve_root_arg(args, command='fha helper')
    if root is None:
        return EXIT_FAILURE
    if args.action == 'round':
        return _cmd_round(root, args.long)
    if args.action == 'status':
        print('\n'.join(status_lines(root, on=is_on(root))))
        return EXIT_CLEAN
    try:
        result = run_on(root) if args.action == 'on' else run_off(root)
    except OSError as e:
        result = Result(ok=False, exit_code=EXIT_FAILURE).add(
            'error', f'The helper could not write in {_folder(root)}: {e.strerror or e}.')
    for message in result.messages:
        print(('ERROR: ' if message.level == 'error' else '') + message.text,
              file=sys.stderr if message.level == 'error' else sys.stdout)
    return result.exit_code


def _standalone_main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ['chore']:                 # one of our own, started by `run_chore`
        return chore_main(argv[1], Path(argv[2]), int(argv[3]))
    parser = argparse.ArgumentParser(
        prog='fha helper', description=_CLI_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    _add_arguments(parser)
    args = parser.parse_args(argv)
    if args.action == 'round' and args.root and not (Path(args.root) / 'fha.yaml').is_file():
        return EXIT_CLEAN                     # the drive is not there just now
    return _cmd_helper(args)


if __name__ == '__main__':
    sys.exit(_standalone_main())
