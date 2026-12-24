"""`fha undo` after `fha claim new --from-file` (tools/claim_file.py).

What the owner gets: an assistant puts the facts of a whole day into the
archive with one command, and that is one thing to take back. When it was cut
off half way, both ways are open: the same command finishes it, or `fha undo`
takes back what it did. The file of drafts may have been mended, moved or
deleted by then. It is no part of his archive.
"""

import contextlib
import io
import itertools
import os
import random
import re
import shlex
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
TOOLS = HERE.parent / 'tools'
for folder in (TOOLS, HERE):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

import claim  # noqa: E402
import fha  # noqa: E402
import undo  # noqa: E402
from test_undo_random import Trouble, photograph  # noqa: E402

THOMAS, CENSUS, NOTICE = 'p-de957bcda1', 's-4f5f215e60', 's-ea61339378'


def a_source(sid: str, title: str) -> str:
    return (f'---\nid: {sid}\ntitle: {title}\nsource_type: other\npeople: ["{THOMAS}"]\ncreated: 2026-12-04\n'
            '---\n\n## Claims\n```yaml\n```\n\n## Notes\nNothing more.\n')


ARCHIVE = {
    'fha.yaml': 'archive_name: Hartley\n',
    'places/places.yaml': '[]\n',
    'notes/research.md': 'Asked about the farm.\n',
    f'people/hartley__thomas_{THOMAS}.md': f'---\nid: {THOMAS}\nname: Thomas Hartley\nliving: false\n---\n\n'
                                           '# Thomas Hartley\n',
    f'sources/census_{CENSUS}.md': a_source(CENSUS, 'Census of 1850'),
    f'sources/notice_{NOTICE}.md': a_source(NOTICE, 'Notice of 1871'),
}
DRAFTS = f"""\
- source: {CENSUS}
  new_people:
    boarder: {{name: Rose Tillman, sex: F, birth: about 1830}}
  facts:
    - {{type: residence, value: Rose Tillman lived in Easton, date: 1850, persons: [boarder]}}
- source: {NOTICE}
  facts:
    - {{type: occupation, value: Thomas Hartley kept bees, persons: [{THOMAS}]}}
"""
MORE = f'    - {{type: residence, value: Thomas Hartley lived in Easton, persons: [{THOMAS}]}}\n'


class TestDrafts(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory(prefix='fha-undo-test-', ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve() / 'archive'
        self.start_again()
        self.before = self.look()
        for where, name, fake in (
                (claim, 'index_after_write', lambda result, *_args, **_more: result),
                (undo, 'pid_is_running', lambda _pid: False),      # (what was cut off is this very program)
                (os, 'fsync', lambda _fd: None)):
            patch = mock.patch.object(where, name, fake)
            patch.start()
            self.addCleanup(patch.stop)

    def start_again(self, drafts: str = '../drafts.yaml') -> None:
        shutil.rmtree(self.root, ignore_errors=True)
        for name, text in {**ARCHIVE, drafts: DRAFTS}.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding='utf-8', newline='\n')
            os.utime(path, (1.7e9, 1.7e9))

    def look(self) -> dict:
        return {name: what for name, what in photograph(self.root).items() if not name.endswith('drafts.yaml')}

    def says(self) -> dict[str, str]:
        """What is in every file, whatever new ids are in it. (A power cut may
        leave one behind that was only begun.)"""
        return {re.sub(r'(?<=_p-)\w+', '', name): re.sub(r'\b[pc]-\w{10}\b', '', what[0].decode())
                for name, what in self.look().items() if what != 'folder' and not name.endswith('.tmp')}

    def fha(self, words: str, gives: int | None = 0) -> str:
        said = io.StringIO()
        with contextlib.redirect_stdout(said), contextlib.redirect_stderr(said), contextlib.chdir(self.root):
            code = fha.main([*shlex.split(words), '--root', str(self.root)])
        if gives is not None:
            self.assertEqual(code, gives, said.getvalue())
        return said.getvalue()

    def test_the_file_may_be_mended_or_moved_or_gone(self) -> None:
        """It keeps the new ids when the run is taken back, so the same command
        gives everybody the same one again."""
        def mended(path: Path) -> None:
            path.write_text(noted + MORE, encoding='utf-8')

        def filed_away(path: Path) -> None:
            mended(path)
            path.rename(path.with_name('done_drafts.yaml'))

        def copied(path: Path) -> None:
            shutil.copy(path, self.root / 'sources' / 'my_drafts.yaml')
        for where, becomes in itertools.product(('../drafts.yaml', 'notes/drafts.yaml', 'drafts.yaml'),
                                                (Path.exists, mended, Path.unlink, filed_away, copied)):
            with self.subTest(where=where, becomes=becomes.__name__):
                self.start_again(where)
                drafts, again = self.root / where, f'claim new --from-file {where}'
                self.fha(again)
                noted, after = drafts.read_text(encoding='utf-8'), self.look()
                self.assertEqual(noted.count('id: '), 3)
                becomes(drafts)
                self.fha('undo --yes')
                self.assertEqual(self.look(), self.before)
                self.fha('undo --redo --yes')
                self.assertEqual(self.look(), after)
                self.fha('undo --yes')
                for other in self.root.rglob('*_drafts.yaml'):
                    other.unlink()
                drafts.write_text(noted, encoding='utf-8')
                self.fha(again)
                self.assertEqual({name: what[0] for name, what in self.look().items()},
                                 {name: what[0] for name, what in after.items()})

    def undo_in_any_order(self, gives: int) -> str:
        """Take it back on a disk that has the files of a folder in any order."""
        listed = undo._files_in
        with mock.patch.object(undo, '_files_in', lambda *folder: sorted(listed(*folder), reverse=True)):
            return self.fha('undo --yes', gives=gives)

    def test_a_note_that_names_the_new_ids(self) -> None:
        """An assistant writes down what it has done, or a tool problem that it
        met with this person. That is no reason to keep them, and he hears
        where it says so. A story about somebody is one."""
        self.fha('claim new --from-file ../drafts.yaml')
        [rose] = (path.stem.rpartition('_')[2] for path in (self.root / 'people').rglob('tillman*'))
        claims = [m for sid in (CENSUS, NOTICE) for m in re.findall(
            r'c-\w{10}', next((self.root / 'sources').glob(f'*{sid}.md')).read_text(encoding='utf-8'))]
        (stories := self.root / 'notes' / 'narratives').mkdir()
        for name in ('easton', 'rose'):
            (stories / f'{name}.md').write_text(
                f'---\ntitle: Rose\npeople:\n  - "[[{rose}|Rose]]"\n---\n\n{claims}\n', encoding='utf-8')
        names = f'names Rose Tillman ({rose}), {", ".join(sorted(claims))}\n'
        self.assertIn(' cannot be taken back, because other records name what it made:\n'
                      f'  notes/narratives/easton.md {names}  notes/narratives/rose.md {names}', self.undo_in_any_order(2))
        shutil.rmtree(stories)
        issue = f'# Tool issues\n\n## The age of a boarder\n\n- id: {rose}\n- `fha find {rose}` says 20.\n'
        for notes, still in (
                *(({name: issue}, f'{name} still names Rose Tillman ({rose}), and stays as it is.\n')
                  for name in ('notes/handover.md', 'TOOL_ISSUES.md', 'people/to do.md')),
                ({'inbox/handover.md': f'---\ndone: 2026-12-04\n---\n\nMade {rose} and {claims}.\n',
                  'notes/questions.md': f'## Q: Who was she?\n- refs: [{rose}]\n'},
                 f'inbox/handover.md, notes/questions.md still name Rose Tillman ({rose}), '
                 f'{", ".join(sorted(claims))}, and stay as they are.\n')):
            (self.root / 'inbox').mkdir()
            for name, text in notes.items():
                (self.root / name).write_text(text, encoding='utf-8')
            self.assertIn(f'\n  {still}', self.fha('undo --dry-run'))
            self.assertIn(f'\n{still}', self.undo_in_any_order(0))
            for name in notes:
                (self.root / name).unlink()
            (self.root / 'inbox').rmdir()
            self.assertEqual(self.look(), self.before)
            self.fha('undo --redo --yes')

    def test_a_record_or_a_list_that_names_them(self) -> None:
        """Those would point at nobody afterwards: the text of a record too, one
        that he is in the middle of typing, what waits beside a scan, and a setting."""
        self.fha('claim new --from-file ../drafts.yaml')
        [rose] = (path.stem.rpartition('_')[2] for path in (self.root / 'people').rglob('tillman*'))
        (self.root / 'inbox').mkdir()
        for name, text in (('sources/letter.md', f'---\nid: s-7k2m9q4w1e\ntitle: A letter\n---\n\nTo [[{rose}|Rose]].\n'),
                           ('sources/letter.md', f'---\nid: s-7k2m9q4w1e\ntitle: A letter\n\nTo [[{rose}|Rose]].\n'),
                           ('inbox/farm.notes.md', f'---\ntitle: The farm\npeople: [{rose}]\n---\n'),
                           ('fha.yaml', f'archive_name: Hartley\nroot_person: {rose}\n')):
            with self.subTest(name, text=text):
                path = self.root / name
                earlier = shutil.copy2(path, self.root.parent / 'earlier') if path.exists() else None
                path.write_text(text, encoding='utf-8')
                self.assertIn(' cannot be taken back, because other records name what it made:\n'
                              f'  {name} names Rose Tillman ({rose})\n', self.fha('undo --yes', gives=2))
                path.unlink()
                if earlier:
                    shutil.move(earlier, path)
        (self.root / 'inbox').rmdir()
        self.fha('undo --yes')
        self.assertEqual(self.look(), self.before)

    def cut_off(self, how: str, at: int, early: bool, drafts: str = '../drafts.yaml') -> Trouble:
        """Have it stopped at the `at`th thing that it does to the disk."""
        self.start_again(drafts)
        with Trouble(how, random.Random(at), at) as trouble:
            trouble.early, trouble.in_the_log, trouble.cuts = early, False, False
            with contextlib.suppress(KeyboardInterrupt):
                self.fha(f'claim new --from-file {drafts}', gives=None)
        return trouble

    def test_cut_off_with_the_file_in_the_archive(self) -> None:
        """That was written a moment ago as well. It is no part of the change,
        so he is not told to look at it."""
        cut = 0
        for at in itertools.count(1):
            if not self.cut_off('off', at, True, 'notes/drafts.yaml').came:
                break
            for n in undo._History(self.root).numbers:
                done = undo.run_undo(self.root, n)
                self.assertNotIn('drafts.yaml', ' '.join(m.text for m in done.messages))
                cut += 1
        self.assertGreater(cut, 5)

    def take_it_back(self, most: int) -> None:
        """`fha undo`, for each time that the command did something."""
        history = undo._History(self.root)
        numbers = [n for n in history.numbers if history.glance(n)]
        self.assertLessEqual(len(numbers), most)
        for n in reversed(numbers):
            done = undo.run_undo(self.root, n)
            self.assertTrue(done.ok, done.messages)
        if len(numbers) < most:               # stopped when it had only made a folder: that is no change
            with contextlib.suppress(FileNotFoundError):
                (self.root / 'people' / 'stubs').rmdir()
        self.assertEqual(self.look(), self.before)

    def test_cut_off_anywhere_both_ways_are_open(self) -> None:
        again = 'claim new --from-file ../drafts.yaml'
        self.fha(again)
        whole = self.says()
        for how in ('ctrl-c', 'off'):
            cut = 0
            for at in itertools.count(1):
                for early in (True, False):
                    trouble = self.cut_off(how, at, early)
                    if not trouble.came or self.look() == self.before and (
                            (self.root / '../drafts.yaml').read_text(encoding='utf-8') == DRAFTS):
                        break                   # so far it only looks
                    cut += 1
                    with self.subTest(how=how, at=at, early=early, doing=trouble.last):
                        self.take_it_back(1)
                        self.cut_off(how, at, early)
                        self.fha(again)
                        self.assertEqual(self.says(), whole)
                        self.take_it_back(2)
                    if trouble.last[0] != 'open':
                        break                   # there is no middle of a move
                if not trouble.came:
                    break
            self.assertGreater(cut, 12)


if __name__ == '__main__':
    unittest.main()
