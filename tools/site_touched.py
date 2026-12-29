"""
site_touched.py - the files a build changed in a site folder without
finishing (TOOLING §12, "Updating one page, and a stopped quick build").

What the owner gains: he can put one corrected page on the site and leave the
lists for later (`fha site page`), and stop a quick build at any moment,
without the next `fha site` having to build every page of a large archive.

How. A full build writes beside the site and is swapped in, but a quick build
and `fha site page` write into the folder itself. The record of the folder's
last finished build (its journal, `site_journal`) stays as it was until such a
build has finished, and every file is named here just before it is changed,
made or deleted. The next build then plans from that record: a file named here
is no hand edit, and the page it belongs to is built again
(`site_changes.plan_changed_build`). A file that differs from the record and
is not named here was changed by someone else, and every page is built, as
always.

THE LIST. `.cache/site-builds/touched-<hash>.txt`, one per site folder, the
hash as in its journal's name. The first line is JSON: the size and time of
the journal it belongs to, so a list left from before a finished build says
nothing about the folder now. Then one site-relative path a line, as JSON. A
last line cut short by a kill is ignored: its file had not been changed yet. A
list that cannot be written stops the build before the file is changed, and
one that cannot be read reads as "every page".
"""
from __future__ import annotations

import contextvars
import json
import os
from pathlib import Path

import site_journal

# The list the running build writes, or None for a build that writes beside
# the site or for the workbench.
TOUCHED: contextvars.ContextVar['Touched | None'] = contextvars.ContextVar('site_touched', default=None)


def before(path: Path | str) -> None:
    """`path` is about to be written, made or deleted by the running build."""
    touched = TOUCHED.get()
    if touched is not None:
        touched.add(path)


class Touched:
    """The list, open for adding (`start`)."""

    def __init__(self, archive_root: Path, out_dir: Path) -> None:
        self.path = site_journal.touched_path(archive_root, out_dir)
        self.out_dir = os.path.abspath(out_dir)
        self.names: set[str] = set()
        self._fh = None
        self._token = None
        known = read(archive_root, out_dir)
        self._sig = site_journal.file_sig(site_journal.journal_path(archive_root, out_dir))
        self._known = sorted(known or ())

    def start(self) -> None:
        """Begin the list, or go on with the one a stopped build left."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix('.tmp')
        with open(tmp, 'w', encoding='utf-8', newline='\n') as fh:
            fh.write(json.dumps({'journal': self._sig}) + '\n')
            fh.writelines(json.dumps(name) + '\n' for name in self._known)
        os.replace(tmp, self.path)
        self.names.update(self._known)
        self._fh = open(self.path, 'a', encoding='utf-8', newline='\n')
        self._token = TOUCHED.set(self)

    def add(self, path: Path | str) -> None:
        full = os.path.abspath(path)
        if os.path.commonprefix([full, self.out_dir + os.sep]) != self.out_dir + os.sep:
            return      # not in the site: the saved pictures, a scratch folder
        name = full[len(self.out_dir) + 1:].replace(os.sep, '/')
        if name in self.names or self._fh is None:
            return
        self._fh.write(json.dumps(name) + '\n')
        self._fh.flush()
        self.names.add(name)

    def stop(self) -> None:
        """No more files are changed. The list stays for the next build."""
        if self._token is not None:
            TOUCHED.reset(self._token)
            self._token = None
        if self._fh is not None:
            self._fh.close()
            self._fh = None

    def done(self) -> None:
        """The folder is complete and its new record is in place."""
        self.stop()
        try:
            self.path.unlink()
        except OSError:
            pass        # it names the old record's size and time: read as nothing


def forget(archive_root: Path, out_dir: Path) -> None:
    """A full build has taken the folder's place: nothing is listed, and no
    stopped quick build is waiting."""
    for path in (site_journal.touched_path(archive_root, out_dir),
                 site_journal.unfinished_path(archive_root, out_dir)):
        try:
            path.unlink()
        except OSError:
            pass


def read(archive_root: Path, out_dir: Path) -> set[str] | None:
    """The files changed in the folder since its last finished build, empty
    when there are none; None when the list cannot say."""
    try:
        lines = site_journal.touched_path(archive_root, out_dir).read_text(encoding='utf-8').split('\n')
    except FileNotFoundError:
        return set()
    except (OSError, UnicodeDecodeError):
        return None
    try:
        head = json.loads(lines[0])
        if head['journal'] != site_journal.file_sig(site_journal.journal_path(archive_root, out_dir)):
            return set()        # a build has finished since
        names = [json.loads(line) for line in lines[1:-1]]
    except (ValueError, KeyError, TypeError):
        return None
    return set(names) if all(isinstance(name, str) for name in names) else None
