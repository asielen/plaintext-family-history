"""`fha site --background` and `fha site --stop` (TOOLING §12, "Background run").

What this gives the owner: start a long site build, close the window, and the
build carries on at low priority without slowing the computer down. Later,
from any window, `fha site --watch` shows how far it is and `fha site --stop`
ends it cleanly. Nothing here changes a page.

The child is the ordinary `fha site` command, started detached from this
window with the same flags. It takes the long-run lock like any build and
writes `.cache/site-builds/status.json` and `last-build.log` itself. Whatever
it prints (including why it could not start) goes to `background-output.txt`
beside them.

A stop is a request, not a kill: `--stop` writes `stop-request.json` naming
the build's process, and the build looks for it between records
(`StatusReporter.check_stop`), writes "stopped" in its status, lets go of the
lock and exits. A kill could leave the lock and a half-written file behind.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import site_status as ss
from _lib import (EXIT_CLEAN, EXIT_FAILURE, heavy_run_lock_or_busy, pid_is_running,
                  resolve_root_arg)

STOP_FILE = ss.STOP_FILE
OUTPUT_FILE = Path('.cache') / 'site-builds' / 'background-output.txt'
WAIT_FOR_START = 8.0       # seconds to see the child take hold (or fail at once)
STOP_WAIT = 60.0           # seconds `--stop` waits for the build to end
EXIT_WAIT = 15.0           # then for its process to let go of the lock

# Windows process-creation flags (subprocess has them only on Windows).
CREATE_NEW_PROCESS_GROUP = 0x00000200
DETACHED_PROCESS = 0x00000008
BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
CREATE_BREAKAWAY_FROM_JOB = 0x01000000

WATCH, STATUS, STOP = 'fha site --watch', 'fha site --status', 'fha site --stop'

# Set in the background build's environment. A background build always
# builds, so its progress and end are in the status `--watch` shows: it
# never takes the quick build's "nothing has changed" stop (`site_noop`),
# which would end it before it reported anything.
CHILD_ENV = 'FHA_SITE_BACKGROUND_CHILD'


def is_child() -> bool:
    """Is this process a build `--background` started?"""
    return os.environ.get(CHILD_ENV) == '1'


# -- refusing flags that make no sense with --background --------------------

def refusal(args) -> str | None:
    """The plain sentence for a flag that cannot go with `--background`."""
    if getattr(args, 'quiet', False):
        return ('`--background` and `--quiet` do not go together: a background build '
                'prints nothing in this window anyway, and always keeps its progress '
                f'where `{WATCH}` can show it. Leave out `--quiet`.')
    if getattr(args, 'status', False) or getattr(args, 'watch', False):
        which = '--status' if getattr(args, 'status', False) else '--watch'
        return (f'`--background` starts a build, and `{which}` only looks at one. '
                f'Run `fha site --background` first, then `fha site {which}`.')
    if getattr(args, 'stop', False):
        return ('`--background` starts a build, and `--stop` ends one. '
                'Run them as two separate commands.')
    if getattr(args, 'dry_run', False):
        return ('`--dry-run` builds nothing, so there is nothing to run in the background. '
                'Leave out `--dry-run` to build, or `--background` to look.')
    return None


# -- starting ----------------------------------------------------------------

def child_flags(root: Path, args) -> list[str]:
    """The arguments the background build gets: this command's own, less
    `--background`. `--no-wait`, because the lock was just seen free."""
    flags = ['--root', str(root), '--no-wait']
    if getattr(args, 'out', None):
        flags += ['--out', str(args.out)]
    if getattr(args, 'both', False):
        flags.append('--both')        # both sites, one after the other
    else:
        flags.append('--linked' if getattr(args, 'linked', False) else '--standalone')
    # The quick build is the default, so the child needs no flag for it
    # (`--changed`, its older name, is passed on as given); `--full` must
    # reach the child, or it would build only what changed.
    if getattr(args, 'full', False):
        flags.append('--full')
    elif getattr(args, 'changed', False):
        flags.append('--changed')
    if getattr(args, 'fresh', False):
        flags.append('--fresh')
    return flags


def child_command(root: Path, args) -> list[str]:
    """The whole command line of the background build."""
    return [sys.executable, str(Path(__file__).with_name('site.py'))] + child_flags(root, args)


def _lower_priority() -> None:
    """Runs in the new child before it starts (not on Windows)."""
    try:
        os.nice(10)
    except (OSError, AttributeError):
        pass


def launch(root: Path, argv: list[str], *, windows: bool | None = None):
    """Start `argv` detached from this window at below-normal priority, its
    output in `background-output.txt`. Returns (process, problem): problem is
    the child's own words when it stopped before it got going, else None."""
    windows = (os.name == 'nt') if windows is None else windows
    output = Path(root) / OUTPUT_FILE
    output.parent.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, PYTHONUTF8='1', PYTHONIOENCODING='utf-8', **{CHILD_ENV: '1'})
    kwargs: dict = {'stdin': subprocess.DEVNULL, 'cwd': str(root), 'env': env,
                    'close_fds': True}
    with open(output, 'wb') as sink:
        kwargs.update(stdout=sink, stderr=subprocess.STDOUT)
        if windows:
            flags = CREATE_NEW_PROCESS_GROUP | DETACHED_PROCESS | BELOW_NORMAL_PRIORITY_CLASS
            try:
                # Out of the window's job object too, where Windows allows it,
                # so closing the window cannot end the build.
                proc = subprocess.Popen(argv, creationflags=flags | CREATE_BREAKAWAY_FROM_JOB,
                                        **kwargs)
            except OSError:
                proc = subprocess.Popen(argv, creationflags=flags, **kwargs)
        else:
            proc = subprocess.Popen(argv, start_new_session=True,
                                    preexec_fn=_lower_priority, **kwargs)
    deadline = time.time() + WAIT_FOR_START
    while time.time() < deadline:
        status = ss.read_status(root)
        if status and status.get('pid') == proc.pid:
            if status.get('state') == 'failed':
                try:
                    proc.wait(timeout=WAIT_FOR_START)   # let it finish saying why
                except subprocess.TimeoutExpired:
                    pass
                return proc, _read_output(output) or 'It stopped without saying why.'
            break                      # it has taken hold and is reporting
        code = proc.poll()
        if code == 0:
            break                      # it already finished: that is a start
        if code is not None:
            return proc, _read_output(output) or 'It ended without saying why.'
        time.sleep(0.2)
    return proc, None


def _read_output(path: Path) -> str:
    try:
        return path.read_text(encoding='utf-8', errors='replace').strip()
    except OSError:
        return ''


def busy_text(holder: str) -> str:
    if holder.startswith('`fha site'):
        return (f'A site build is already running: {holder}. Nothing was started. '
                f'Watch it with `{WATCH}`, or stop it with `{STOP}`.')
    return (f'Another fha command is working on this archive: {holder}. Nothing was '
            'started. Run this again when it has finished.')


def cmd_background(args) -> int:
    problem = refusal(args)
    if problem:
        print(problem, file=sys.stderr)
        return EXIT_FAILURE
    root = resolve_root_arg(args)
    if root is None:
        return EXIT_FAILURE
    # Look at the lock without keeping it: the build takes it once it starts.
    with heavy_run_lock_or_busy(root, 'fha site') as holder:
        if holder:
            print(busy_text(holder), file=sys.stderr)
            return EXIT_FAILURE
    proc, trouble = launch(root, child_command(root, args))
    if trouble:
        print('The site build could not start. It said:\n' + trouble, file=sys.stderr)
        return EXIT_FAILURE
    where = f' --root "{args.root}"' if getattr(args, 'root', None) else ''
    print(f'The site build started in the background (process {proc.pid}). '
          'You can close this window.')
    print(f'  See how far it is:  {STATUS}{where}')
    print(f'  Watch it:           {WATCH}{where}')
    print(f'  Stop it:            {STOP}{where}')
    return EXIT_CLEAN


# -- stopping ------------------------------------------------------------------

def cmd_stop(args, out=None) -> int:
    out = out or sys.stdout
    root = resolve_root_arg(args)
    if root is None:
        return EXIT_FAILURE
    status = ss.read_status(root)
    if status is None or status.get('state') != 'running':
        ss.clear_stop_request(root)
        print('No site build is running.', file=out)
        return EXIT_CLEAN
    if ss.effective_status(status).get('state') != 'running':
        ss.clear_stop_request(root)
        print('That build had already stopped (its window or computer was closed). '
              + ss.next_step(status.get('command') or 'fha site', status.get('kind') or ''),
              file=out)
        return EXIT_CLEAN
    pid = status.get('pid')
    request = Path(root) / STOP_FILE
    request.parent.mkdir(parents=True, exist_ok=True)
    request.write_text(json.dumps({'pid': pid, 'asked': time.time()}), encoding='utf-8')
    print('Asking the build to stop. It finishes the record it is on first.', file=out, flush=True)
    stopped = _wait_until(lambda: (ss.read_status(root) or {}).get('state') != 'running'
                          or not pid_is_running(pid), STOP_WAIT)
    if not stopped:
        print('It has not stopped yet; the record it is on is taking a while. It will stop '
              f'by itself when that one is done. Check with `{STATUS}`.', file=out)
        return EXIT_FAILURE
    _wait_until(lambda: not pid_is_running(pid), EXIT_WAIT)
    ss.clear_stop_request(root)
    final = (ss.read_status(root) or {}).get('state')
    if final == 'finished':
        print('The build had already finished.', file=out)
    elif final == 'stopped':
        print('The site build stopped. The pages already built are kept. '
              + ss.next_step(status.get('command') or 'fha site', status.get('kind') or ''),
              file=out)
    else:
        print(f'The build ended before it could stop. Check with `{STATUS}`.', file=out)
    return EXIT_CLEAN


def _wait_until(test, seconds: float) -> bool:
    deadline = time.time() + seconds
    while True:
        if test():
            return True
        if time.time() >= deadline:
            return False
        time.sleep(0.3)
