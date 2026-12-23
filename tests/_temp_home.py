"""One folder in Temp for all that a test run makes, removed when the run ends.

Most tests make a small archive with `tempfile.mkdtemp` and leave it there. On
the owner's computer they had piled up by the hundred thousand, until any
program that lists the Temp folder was slow. So each test process has a folder
of its own, `fha-tests/<process number>`, and Python, the tools a test starts
and the browser all take it for the temp folder. It goes when the process
ends. What a run that was stopped left behind goes at the start of the next.

pytest's own folders (`tmp_path`) stay beside it, where they always were: it
keeps those of the last three runs, to look into after a failure.
"""

import atexit
import contextlib
import os
import shutil
import stat
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'tools'))
from _lib import pid_is_running  # noqa: E402


def move_in() -> Path:
    """Give this process its own temp folder, and return it."""
    # Where pytest puts its own folders. The workers of a parallel run inherit
    # it, so theirs are here too and not inside the folder of the first process.
    real = Path(os.path.abspath(os.environ.get('PYTEST_DEBUG_TEMPROOT') or tempfile.gettempdir()))
    os.environ['PYTEST_DEBUG_TEMPROOT'] = str(real)
    homes = real / 'fha-tests'
    homes.mkdir(exist_ok=True)
    clear(homes)
    home = homes / str(os.getpid())
    home.mkdir(exist_ok=True)
    os.environ.update(dict.fromkeys(('TMPDIR', 'TEMP', 'TMP'), str(home)))
    tempfile.tempdir = str(home)
    atexit.register(move_out, home)
    return home


def move_out(home: Path) -> None:
    """Remove this process's folder, and what a worker of it left: pytest-xdist
    stops one that is still tidying up ten seconds after the last test."""
    remove(home)
    clear(home.parent)


def clear(homes: Path) -> None:
    """Remove the folders of the runs that are over. Only a folder named after a
    process is one of ours."""
    with contextlib.suppress(OSError):
        for left in homes.iterdir():
            if left.name.isdecimal() and not pid_is_running(left.name):
                remove(left)


def remove(folder: Path) -> None:
    """Remove a folder and all in it, read-only files and long paths too. Of a
    link to another folder only the link goes. A file that a program still
    holds open stays, and goes with the next run."""
    def once_more(again, path, _error) -> None:
        with contextlib.suppress(OSError):
            os.chmod(path, stat.S_IRWXU)
            again(path)

    long = '\\\\?\\' if os.name == 'nt' else ''
    with contextlib.suppress(OSError):
        shutil.rmtree(long + str(folder), onexc=once_more)
