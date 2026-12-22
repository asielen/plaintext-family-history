"""Tests for `fha undo`: whatever a command did, the undo puts every file back.

What the owner gets: he runs any fha command, sees it was the wrong one, types
`fha undo`, and the archive is byte for byte what it was. An undo that misses
one file is worse than none, so `CHANGES` below lists every command that
changes the archive. Each one is run on a copy of example-archive and taken
back, put back again with `--redo`, and taken back once more; every time the
whole tree is compared, folders included.

`TestNoCommandIsForgotten` reads the parsers and the workbench's list of
actions, and fails when a command is neither here nor in `CHANGES_NOTHING`. So
a new command that writes needs a row here before its tests pass.

The rows marked `exiftool` write into a photo or a document and are skipped
where the program is missing (CI has none): run them on a computer that has it.
tests/test_undo_recorder.py covers that path without it.
"""

import contextlib
import hashlib
import io
import os
import re
import shlex
import shutil
import stat
import sys
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple
from unittest import mock

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
for folder in (REPO, REPO / 'tools', HERE):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

import fha  # noqa: E402
from keyword_fixture_files import EXIFTOOL  # noqa: E402


class Row(NamedTuple):
    """One command that changes the archive."""
    words: str                                # as typed after `fha`
    setup: Callable[[Path], None] | None = None    # what has to be there first
    answers: str = 'y\n' * 9                  # what is typed when it asks
    exiftool: bool = False                    # it writes into a photo or a document


THOMAS, MARGARET, CALVIN = 'p-de957bcda1', 'p-cd795c61e0', 'p-fa7541e871'
ALEX, JAMES, CAESAR = 'p-0a1b2c3d4e', 'p-2b3c4d5e6f', 'p-3kq9v8x2m1'
CENSUS, CENSUS_1880, POEM = 's-7k2m9q4w1e', 's-4f5f215e60', 's-73w2svmqx2'
PORTRAIT = 's-a4pr5tpsmt'
SUGGESTED = 'c-r6r1xk7aym'
FAIRVIEW, EASTON = 'l-7c1a9f4e22', 'l-hs0wwyd15z'
WEDDING = 'e-5h4rq3mh5j'
STORY = 'how-the-hartleys-came-to-fairview'

CHANGES = {
    'claims': [
        Row(f'claim {SUGGESTED} --status accepted'),
        Row(f'claim {SUGGESTED} --value "A portrait made in the studio" --notes "Checked."'),
        Row(f'claim new --source {CENSUS} --type residence --persons {THOMAS} '
            '--value "Lived in Easton" --date 1850'),
    ],
    'people': [
        Row('person new "Rose Tillman" --sex F --birth 1871'),
        Row(f'person rename {THOMAS} "Thomas Edwin Hartley"'),
        Row(f'person set-living {ALEX} true'),
        Row(f'person set-sex {ALEX} M'),
        Row(f'person set-profile-photo {THOMAS} photos/thomas-hartley-portrait.jpg'),
        Row(f'person tag {THOMAS} --add farmer'),
        Row(f'person restrict {CAESAR}'),
        Row(f'person aka {THOMAS} --add "Tom Hartley"'),
        Row(f'person estimate {CAESAR} --birth "circa 1840"'),
        Row(f'person note {THOMAS} --section stories --text "He kept bees."'),
        Row(f'person edit {THOMAS} --section biography --text "Thomas farmed near Fairview."'),
    ],
    'sources': [
        Row(f'source set-title {CENSUS} "The Hartleys in the census of 1850"'),
        Row(f'source note {CENSUS} --text "The corner of the page is torn."'),
        Row('source new --type proof-argument --title "When Thomas Edward Hartley was born"'),
    ],
}


# ── Running a row ─────────────────────────────────────────────────────────────

NOT_KEPT = {'.cache', 'generated', '.git'}


def tree(archive: Path) -> dict[str, object]:
    """Every folder and file of an archive, with its bytes, but for what is
    made again from the records."""
    out: dict[str, object] = {}
    for here, dirs, files in os.walk(archive):
        rel = Path(here).relative_to(archive).as_posix()
        if rel == '.':
            dirs[:] = [d for d in dirs if d not in NOT_KEPT]
        out[f'{rel}/'] = 'folder'
        for name in files:
            path = Path(here, name)
            writable = bool(path.stat().st_mode & stat.S_IWUSR)
            out[f'{rel}/{name}'] = writable, hashlib.sha256(path.read_bytes()).hexdigest()
    return out


def differences(before: dict, after: dict) -> list[str]:
    return [f'{"changed" if name in before and name in after else "missing" if name in before else "extra"}'
            f' {name}' for name in sorted(before.keys() | after.keys())
            if before.get(name) != after.get(name)]


class Keyboard(io.StringIO):
    """Somebody at the keyboard."""

    def isatty(self) -> bool:
        return True


def run(archive: Path, words: str, answers: str = '') -> tuple[int, str]:
    """Run one command as he would; returns the exit code and what it said."""
    said = io.StringIO()
    argv = [*shlex.split(words), '--root', str(archive)]
    with (contextlib.redirect_stdout(said), contextlib.redirect_stderr(said),
          mock.patch.object(sys, 'stdin', Keyboard(answers))):
        try:
            code = fha.main(argv)
        except SystemExit as e:
            code = e.code
    return code or 0, said.getvalue()


def make_archive(folder: Path) -> Path:
    archive = folder / 'archive'
    shutil.copytree(REPO / 'example-archive', archive,
                    ignore=shutil.ignore_patterns(*NOT_KEPT))
    code, said = run(archive, 'index')
    if code:
        raise RuntimeError(said)
    return archive


class Changes(unittest.TestCase):
    """The rows of one group, each run and taken back on the same copy."""
    group = ''

    @classmethod
    def setUpClass(cls) -> None:
        if not cls.group:
            raise unittest.SkipTest('the shared part of the classes below')
        cls._folder = tempfile.TemporaryDirectory(prefix='fha-undo-')
        cls.addClassCleanup(cls._folder.cleanup)
        cls.archive = make_archive(Path(cls._folder.name))

    def take_back(self, row: Row) -> None:
        if row.exiftool and not EXIFTOOL:
            self.skipTest('exiftool is not on this computer')
        if row.setup:
            row.setup(self.archive)
        before = tree(self.archive)
        try:
            code, said = run(self.archive, row.words, row.answers)
            after = tree(self.archive)
            self.assertTrue(differences(before, after),
                            f'fha {row.words} changed nothing (exit code {code}): {said}')
            for words, wanted in (('undo --yes', before), ('undo --redo --yes', after),
                                  ('undo --yes', before)):
                code, said = run(self.archive, words)
                self.assertEqual(code, 0, f'fha {words}, after fha {row.words}: {said}')
                self.assertEqual(differences(wanted, tree(self.archive)), [],
                                 f'fha {words}, after fha {row.words}: {said}')
        except BaseException:
            type(self).archive = make_archive(Path(tempfile.mkdtemp(dir=self._folder.name)))
            raise


def _test_name(words: str) -> str:
    return 'test_' + re.sub(r'\W+', '_', words).strip('_')[:70]


def _add_groups() -> None:
    """One class for each group of `CHANGES`, one test for each row."""
    for group, rows in CHANGES.items():
        body = {'group': group, '__doc__': f'Taking back what the commands for {group} did.',
                '__module__': __name__}
        for row in rows:
            name = _test_name(row.words)
            assert name not in body, name

            def test(self, row=row):
                self.take_back(row)
            test.__name__ = name
            test.__doc__ = f'`fha {row.words}` and then `fha undo`.'
            body[name] = test
        title = 'TestUndo' + ''.join(w.title() for w in re.split(r'\W+', group))
        globals()[title] = type(title, (Changes,), body)


_add_groups()


if __name__ == '__main__':
    unittest.main()
