"""What `fha undo` keeps of a command, and how: the recorder in tools/undo_log.py.

What the owner gets: the undo is complete, whatever a command does to his
files, and keeping it costs him next to nothing. A photo that only got a
keyword is not copied whole, a scan that only moved is not copied at all, and
nothing that goes wrong here ever stops his command.

These run on a small made-up archive. tests/test_undo_commands.py runs the
real commands, tests/test_undo_random.py made-up ones by the thousand, and
tests/test_undo.py is the undo as he uses it.
"""

import ast
import contextlib
import errno
import hashlib
import io
import itertools
import mmap
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
TOOLS = HERE.parent / 'tools'
for folder in (TOOLS, HERE):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

import _lib  # noqa: E402
import undo  # noqa: E402
import undo_log  # noqa: E402
from test_undo_random import Trouble, photograph  # noqa: E402


class SmallArchive(unittest.TestCase):
    """A few files, a photo folder that lies somewhere else, and a folder that
    is not part of the archive at all."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory(prefix='fha-undo-test-', ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.top = Path(folder.name).resolve()
        self.root, self.photos, self.elsewhere = (
            self.top / name for name in ('archive', 'photos', 'elsewhere'))
        for path in (self.root / 'people', self.root / 'sources', self.photos / '1962',
                     self.elsewhere):
            path.mkdir(parents=True)
        (self.root / 'fha.yaml').write_text(
            f'archive_name: Hartley\nroots:\n  photos: {self.photos.as_posix()}\n', encoding='utf-8')
        (self.root / 'people' / 'a.md').write_text('Thomas\n', encoding='utf-8')
        (self.root / 'sources' / 'census.md').write_text('census\n', encoding='utf-8')
        self.photo = self.photos / '1962' / 'wedding.jpg'
        self.photo.write_bytes(os.urandom(300_000))
        self.before = self.look()

    def look(self) -> dict:
        """Every file as it is now. Of a big one only the fingerprint, so that
        a test which fails says at once what is different."""
        def short(what):
            return what if len(what[0]) < 1000 else (hashlib.sha256(what[0]).hexdigest(), *what[1:])
        return {name: {path: short(what) for path, what in photograph(folder).items()}
                for name, folder in (('archive', self.root), ('photos', self.photos),
                                     ('elsewhere', self.elsewhere))}

    @contextlib.contextmanager
    def command(self, *words: str):
        with undo_log.recording(words or ('test',), archive_root=self.root, quiet=True) as recorder:
            yield recorder

    def numbers(self) -> list[int]:
        history = undo._History(self.root)
        return [n for n in history.numbers if history.glance(n)]

    def kept_bytes(self) -> int:
        """How much the history takes on the disk."""
        return sum(p.stat().st_size for p in (self.root / '.cache' / 'undo').iterdir())

    def take_back(self, n: int = 1, *, redo: bool = False) -> str:
        """Take a change back; returns what was said when that is refused."""
        plan = undo.plan_undo(self.root, n, redo=redo)
        if plan.ok:
            plan = undo.run_undo(self.root, n, redo=redo)
        return '' if plan.ok else plan.messages[0].text

    def rename(self, *renames: str) -> None:
        """One command that renames 'one/file another/file', and so on."""
        with self.command():
            for old, new in (words.split() for words in renames):
                (self.root / old).rename(self.root / new)

    @contextlib.contextmanager
    def the_computer_goes_off(self, how: str = 'off', *, early: bool = False):
        """Yields what has it go off (or another trouble come) at the next
        file operation, or the one after that (2): when that has been noted
        and before it is done, or `early`, before it is noted."""
        with Trouble(how, random.Random(1), 10 ** 9) as trouble:
            trouble.early, trouble.in_the_log, trouble.cuts = early, False, False
            trouble.half_written = lambda *_args: None       # nothing of it is written yet
            yield lambda n=1: setattr(trouble, 'at', trouble.moments + n)
        self.assertTrue(trouble.came)

    def assert_undone_and_redone(self, n: int = 1) -> None:
        after = self.look()
        self.assertNotEqual(after, self.before)
        self.assertEqual(self.take_back(n), '')
        self.assertEqual(self.look(), self.before)
        self.assertEqual(self.take_back(n, redo=True), '')
        self.assertEqual(self.look(), after)
        self.assertEqual(self.take_back(n), '')
        self.assertEqual(self.look(), self.before)


class TestWhatIsKept(SmallArchive):
    def test_nothing_of_files_that_are_made_again_or_lie_elsewhere(self):
        (self.root / '.fha').mkdir()
        with self.command():
            for path in (self.root / 'generated/site/index.html', self.root / 'out/tree.ged',
                         self.root / '.cache/index.sqlite', self.root / '.git/index',
                         self.root / '.fha/tools/undo.py', self.elsewhere / 'backup.zip'):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text('made', encoding='utf-8')
        self.assertEqual(self.numbers(), [])

    def test_his_style_files_in_the_tools_folder(self):
        """`.fha/` holds the tools, which are not his work, and his design, which is."""
        with self.command():
            for name in ('design/custom.css', 'design/css/home.css', 'obsidian-bases.txt'):
                path = self.root / '.fha' / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text('mine', encoding='utf-8')
        self.assert_undone_and_redone()

    def test_nothing_when_the_command_changed_nothing(self):
        record = self.root / 'people' / 'a.md'
        with self.command():
            record.write_bytes(record.read_bytes())
            with open(record, 'ab'):
                pass
            record.with_suffix('.tmp').write_text('x', encoding='utf-8')
            record.with_suffix('.tmp').unlink()
            (self.root / 'people').mkdir(exist_ok=True)
        self.assertEqual(self.numbers(), [])
        self.assertFalse((self.root / '.cache').exists())

    def test_a_file_that_is_open_all_the_while(self):
        """A list that a command begins first and closes last."""
        with self.command(), open(self.root / 'sources' / 'list.csv', 'w', encoding='utf-8') as fh:
            for n in range(6):
                (self.root / 'people' / f'{n}.md').write_text(f'{n}\n', encoding='utf-8')
                fh.write(f'{n}\n')
        self.assert_undone_and_redone()

    def test_a_file_that_got_another_date_meanwhile(self):
        """From a program that keeps his folders the same on two computers, say,
        while the command was still at work. What is in it is the same."""
        record = self.root / 'people' / 'a.md'
        with self.command() as recorder:
            record.with_suffix('.tmp').write_text('new', encoding='utf-8')
            record.with_suffix('.tmp').replace(record)
            (self.root / 'sources' / 'census.md').unlink()
            with recorder._ours():
                os.utime(record, (1e9, 1e9))
        self.assert_undone_and_redone()

    def test_a_folder_that_lies_somewhere_else(self):
        with self.command():
            (self.photos / '1962' / 'new.jpg').write_bytes(b'new')
            self.photo.rename(self.photos / 'wedding.jpg')
            (self.root / 'people' / 'a.md').unlink()
        self.assert_undone_and_redone()

    def test_a_scan_moved_in_from_elsewhere_goes_back_there(self):
        scan = self.elsewhere / 'scan.pdf'
        scan.write_bytes(b'%PDF')
        self.before = self.look()
        with self.command():
            shutil.move(scan, self.root / 'sources' / 'census.pdf')
        self.assert_undone_and_redone()

    def test_a_command_inside_another_is_part_of_it(self):
        with self.command('outer'):
            (self.root / 'people' / 'a.md').write_text('one\n', encoding='utf-8')
            with self.command('inner'):
                (self.root / 'sources' / 'census.md').unlink()
        self.assertEqual(self.numbers(), [1])
        self.assert_undone_and_redone()

    def test_commands_that_fetch_files_from_elsewhere_are_passed_over(self):
        with self.command('claim', 'new'):
            (self.root / 'people' / 'a.md').write_text('one\n', encoding='utf-8')
        for words in (('install',), ('update-tools', '--yes'), ('capture', '--ingest'),
                      ('capture', '--host'), ('capture', '--ing', '--all')):
            with self.subTest(words=words), self.command(*words):
                (self.root / 'people' / 'new.md').write_text('new', encoding='utf-8')
        self.assertEqual(self.numbers(), [1])
        self.assertEqual({e['line'] for e in undo._History(self.root).passed_over(0)},
                         {'fha install', 'fha update-tools --yes', 'fha capture --ing --all'})

    def test_what_the_helper_does_by_itself_is_not_named(self):
        """Its nightly preview, say: he typed no such command."""
        def site() -> None:
            with self.command('--root', str(self.root), 'site', '--linked'):
                (self.root / 'generated').mkdir(exist_ok=True)
                (self.root / 'generated' / 'index.html').write_text('<p>', encoding='utf-8')
        with self.command('note'):
            (self.root / 'people' / 'a.md').write_text('one\n', encoding='utf-8')
        with mock.patch.dict(os.environ, {_lib.HELPER_CHORE_ENV: 'preview'}):
            site()
        self.assertEqual(undo._History(self.root).passed_over(0), [])
        site()
        self.assertEqual(len(undo._History(self.root).passed_over(0)), 1)

    def test_the_line_a_command_ends_with(self):
        """`To undo: fha undo 1` has the number of this change, so it is right
        whatever comes after it, or came in between."""
        def says(*words: str, do=lambda: None) -> str:
            said = io.StringIO()
            with contextlib.redirect_stdout(said), undo_log.recording(words, archive_root=self.root):
                (self.root / 'people' / 'a.md').write_text(' '.join(words) + str(self.numbers()), encoding='utf-8')
                do()
            return said.getvalue()

        def another() -> None:                # as while a long one lets it in
            with (mock.patch.object(undo_log, '_recorder', None), mock.patch.object(_lib, 'way_back_named', True),
                  self.command('note')):
                (self.root / 'people' / 'b.md').write_text('two', encoding='utf-8')
        line = f'To undo: {_lib.fha_launcher()} undo '
        self.assertEqual(says('person', 'note', do=another), f'{line}1\n')
        self.assertEqual(says('person', 'note'), f'{line}3\n')
        self.assertEqual(says('views', 'brackets'), f'{line}4\n')
        for words in (('views', 'refresh'), ('lint', '--fix-ids', '--json'), ('normalize-links', '--quiet')):
            self.assertEqual(says(*words), '', words)       # lists fha makes, or a program reads it
        self.assertEqual(says('person', 'tag', do=lambda: _lib.to_undo('fha person tag')), '')
        self.assertEqual(says('person', 'note'), f'{line}9\n')      # that was only for that one
        with mock.patch.object(undo_log, '_free_at', return_value=0), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(says('person', 'note'), '')    # it cannot be taken back

    def test_a_temporary_file_comes_first(self):
        """Python then tries out the folder for them, and whoever asks for that
        folder meanwhile waits: the command must not wait for itself. Only a
        new process has not tried it out yet."""
        script = ('import sys, tempfile; sys.path.insert(0, sys.argv[1]); import undo_log\n'
                  'with undo_log.recording(["test"], archive_root=sys.argv[2]):\n'
                  '    with tempfile.TemporaryFile(): pass\n'
                  '    open(sys.argv[2] + "/people/a.md", "w").close()\n')
        subprocess.run([sys.executable, '-c', script, str(TOOLS), str(self.root)], check=True, timeout=30)
        self.assert_undone_and_redone()


class TestAnotherProgram(SmallArchive):
    """exiftool writes into a photo without Python hearing of it, so the two
    places that start it say so (`_lib.outside_write`)."""

    def write_from_outside(self, path: Path, how: str) -> None:
        script = f'import sys; p = sys.argv[1]; d = open(p, "rb").read(); {how}'
        with _lib.outside_write(path):
            subprocess.run([sys.executable, '-c', script, str(path)], check=True, timeout=60)

    def test_only_the_bytes_that_differ_are_kept(self):
        with self.command():
            self.write_from_outside(
                self.photo, 'open(p, "wb").write(d[:500] + b"a keyword" + d[520:])')
        self.assertLess(self.kept_bytes(), 5000)
        self.assert_undone_and_redone()
        self.assertLess(self.kept_bytes(), 10_000)       # with those of its undo

    def test_a_photo_written_twice_and_then_moved(self):
        with self.command():
            self.write_from_outside(self.photo, 'open(p, "wb").write(d[:500] + b"one" + d[500:])')
            self.write_from_outside(self.photo, 'open(p, "wb").write(b"two" + d[7:])')
            self.photo.rename(self.photos / 'moved.jpg')
        self.assertLess(self.kept_bytes(), 5000)
        self.assert_undone_and_redone()

    def test_a_photo_that_came_out_all_different(self):
        with self.command():
            self.write_from_outside(
                self.photo, 'import os; open(p, "wb").write(os.urandom(len(d)))')
        self.assert_undone_and_redone()

    def test_the_picture_is_found_in_a_few_looks(self):
        """Each look goes through the whole file. One at every few thousand
        bytes would keep him waiting for minutes over a big scan."""
        looks = []

        class Counted(mmap.mmap):
            def find(self, *args):
                looks.append(args)
                return super().find(*args)
        self.photo.write_bytes(os.urandom(1_200_000))
        self.before = self.look()
        with mock.patch.object(mmap, 'mmap', Counted), self.command():
            self.write_from_outside(self.photo, 'from os import urandom as new; open(p, "wb").write('
                                                'new(150000) + d[200000:1100000] + new(80000))')
        self.assertLess(self.kept_bytes(), 310_000)      # of the 900,000 in the middle nothing
        self.assertLess(len(looks), 20)
        self.assert_undone_and_redone()

    def test_a_photo_opened_first_to_see_whether_it_can_be_written(self):
        with self.command() as kept:
            with open(self.photo, 'r+b'):
                pass
            self.write_from_outside(self.photo, 'open(p, "wb").write(d[:9] + b"one" + d[9:])')
        self.assertIsNone(kept.notice)
        self.assert_undone_and_redone()

    def test_nothing_when_it_wrote_nothing(self):
        with self.command():
            self.write_from_outside(self.photo, 'pass')
        self.assertEqual(self.numbers(), [])

    # Every place in the tools that starts another program, and why it cannot
    # change his files behind the recorder's back.
    READS = 'it only reads'
    PROGRAMS = {
        ('_lib.py', '_write_in_place'): 'outside_write',
        ('_lib.py', '_run_exiftool'): 'the functions that call this one are here as well',
        ('_lib.py', '_bx_git_tracked'): READS,
        ('_lib.py', '_exiftool_row'): READS,
        ('_lib.py', 'copy_recording_without_tags'): 'it writes a copy for the site, in generated/',
        ('_lib.py', 'iptc_charset_plan'): READS,
        ('_lib.py', 'read_keyword_rows'): READS,
        ('doctor.py', '_check_sources_gitignore'): READS,
        ('doctor.py', 'run_doctor'): READS,
        ('helper.py', 'run_chore'): 'it works ahead, in .cache/ and generated/',
        ('helper.py', 'run_system'): 'it puts the helper in the schedule of the computer, or takes it out',
        ('lint.py', '_texts_at_ref'): READS,
        ('lint.py', 'git'): READS,
        ('media.py', '_probe_with_ffprobe'): READS,
        ('photoindex.py', '_run_exiftool'): READS,
        ('process.py', '_read_folder_metas'): READS,
        ('process.py', '_run_exiftool_read_meta'): READS,
        ('scaffold.py', '_report_new_pages'): READS,
        ('scaffold.py', '_say_next_site_build'): READS,
        ('scaffold.py', '_warn_unmatched_style_rules'): READS,
        ('serve.py', '_os_open'): 'it opens a file or folder for him to look at',
        ('serve.py', 'run_api_pickfile'): 'it shows a window to choose a file in',
        ('site_background.py', 'launch'): 'it builds the site, in generated/',
        ('site_pdf.py', '_helper'): 'it draws the first page of a PDF and hands the picture back',
        ('site_snapshot.py', '__init__'): 'it draws a page of the site',
        ('source.py', '_run'): READS,
    }

    @staticmethod
    def programs_started() -> dict[tuple[str, str], bool]:
        """{(file, function): whether every start in it is inside `outside_write`}."""
        found: dict[tuple[str, str], bool] = {}

        def starts_one(call: ast.Call, name: str) -> bool:
            f = call.func
            if name == '_lib.py' and isinstance(f, ast.Name):
                return f.id == '_run_exiftool'
            return isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and (
                (f.value.id == 'subprocess' and f.attr in ('run', 'Popen', 'call', 'check_call',
                                                          'check_output', 'getoutput'))
                or (f.value.id == 'os' and (f.attr in ('system', 'popen', 'startfile')
                                            or f.attr.startswith(('exec', 'spawn', 'posix_spawn')))))

        def walk(node: ast.AST, name: str, function: str, said: bool) -> None:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                function = node.name
            if isinstance(node, ast.With):
                said = said or any(isinstance(i.context_expr, ast.Call)
                                   and getattr(i.context_expr.func, 'id', '') == 'outside_write'
                                   for i in node.items)
            if isinstance(node, ast.Call) and starts_one(node, name):
                found[name, function] = found.get((name, function), True) and said
            for child in ast.iter_child_nodes(node):
                walk(child, name, function, said)
        for path in sorted(TOOLS.glob('*.py')):
            # Only the functions with one of these words in them: reading all
            # of the tools this way takes a while.
            for part in re.split(r'(?m)^(?=(?:async )?def |class )', path.read_text(encoding='utf-8')):
                if re.search(r'\bsubprocess\b|_run_exiftool\(|\bos\.(system|popen|startfile|exec|spawn|posix)', part):
                    walk(ast.parse(part), path.name, '(the file itself)', False)
        return found

    def test_every_place_that_starts_a_program_is_known(self):
        """A new one fails this. If it writes into the archive, put
        `with outside_write(path):` around it; then add it to `PROGRAMS`."""
        found = self.programs_started()
        self.assertEqual(sorted(found), sorted(self.PROGRAMS))
        for place, why in self.PROGRAMS.items():
            self.assertEqual(found[place], why == 'outside_write', place)

    def test_no_command_that_writes_records_hands_the_work_to_other_processes(self):
        """Another process is not listened to. Only the site build has them."""
        users = [p.name for p in sorted(TOOLS.glob('*.py'))
                 if 'ProcessPoolExecutor' in p.read_text(encoding='utf-8')
                 or 'multiprocessing' in p.read_text(encoding='utf-8')]
        self.assertEqual(users, ['site.py'])


@contextlib.contextmanager
def two_drives(*tops: Path):
    """These folders are on drives of their own: a rename from one to the
    other fails."""
    def apart(do):
        def rename(src, dst, **more):
            ends = [next(n for n, top in enumerate(tops) if undo_log._below(
                os.path.abspath(undo_log._short(os.fspath(p))), str(top))) for p in (src, dst)]
            if ends[0] == ends[1]:
                return do(src, dst, **more)
            sys.audit('os.rename', src, dst, -1, -1)
            raise OSError(errno.EXDEV, 'The system cannot move the file to a different disk drive')
        return rename
    with (mock.patch.object(os, 'rename', apart(os.rename)),
          mock.patch.object(os, 'replace', apart(os.replace))):
        yield


class TestMoves(SmallArchive):
    def test_a_moved_file_is_not_copied(self):
        with self.command():
            os.replace(self.photo, self.photos / 'wedding.jpg')
        self.assertLess(self.kept_bytes(), 5000)
        self.assert_undone_and_redone()

    def test_nor_are_the_files_in_a_folder_that_is_renamed(self):
        with self.command():
            (self.photos / '1962').rename(self.photos / '1963')
        self.assertLess(self.kept_bytes(), 5000)
        self.assert_undone_and_redone()

    def test_a_move_to_another_drive_is_a_move(self):
        """The system copies the file and deletes it where it was."""
        with two_drives(self.root, self.photos, self.elsewhere):
            with self.command():
                shutil.move(self.photo, self.root / 'sources' / 'wedding.jpg')
            self.assertLess(self.kept_bytes(), 5000)
            self.assert_undone_and_redone()

    def test_the_copy_is_on_the_disk_before_the_file_goes(self):
        """From then on it is the only one, and the power can go at any moment."""
        moved, seen = self.root / 'sources' / 'moved.jpg', []

        def note(path: str) -> None:
            seen.append((Path(path).name, self.photo.exists() and moved.exists()))
        with (two_drives(self.root, self.photos, self.elsewhere),
              mock.patch.object(undo_log, '_to_the_disk', note)):
            with self.command():
                shutil.move(self.photo, moved)
            self.assert_undone_and_redone()
            self.assertEqual(seen, [('moved.jpg', True), ('wedding.jpg', True)] * 2)

    def test_all_the_newer_ones_in_the_way_are_named_at_once(self):
        """Also one that did nothing to the files of this change, and is only
        in the way of another that did."""
        for number, names in enumerate(('a', 'b', 'a c', 'a', 'c', 'b'), 1):
            with self.command(f'command {number}'):
                for name in names.split():
                    (self.root / 'people' / f'{name}.md').write_text(f'{number}\n', encoding='utf-8')
        said = self.take_back(1)
        self.assertIn(f"""Newer fha commands changed them. Take these back first, from the top down:
  {_lib.fha_launcher()} undo 5    (fha 'command 5': people/c.md)
  {_lib.fha_launcher()} undo 4    (fha 'command 4': people/a.md)
  {_lib.fha_launcher()} undo 3    (fha 'command 3': people/a.md)
What they wrote goes too, and once change 1 is taken back it cannot be made again. So first copy out what \
you want to keep, from people/a.md, people/c.md.
Nothing was changed.""", said.replace('"', "'"))
        for number in (5, 4, 3, 1, 6, 2):
            self.assertEqual(self.take_back(number), '')
        self.assertEqual(self.look(), self.before)

    def test_a_newer_command_wrote_the_same_in_it_again(self):
        """A big file that has only moved is known by its size and date, and
        that one gave it another date."""
        moved = self.photos / 'moved.jpg'
        with self.command():
            self.photo.rename(moved)
        states = [self.before, self.look()]
        with self.command():
            (self.root / 'people' / 'a.md').write_text('Margaret\n', encoding='utf-8')
            moved.write_bytes(data := moved.read_bytes())
            os.utime(moved, (10 ** 9, 10 ** 9))
        states.append(self.look())
        self.assertRegex(self.take_back(1), r'Take that back first:\n  \S*fha undo 2 ')
        moved.write_bytes(b'cropped')
        self.assertIn('that is left alone:\n  photos/moved.jpg\n    no earlier copy of it is kept, '
                      'because that command only moved it from photos/1962/wedding.jpg\n', self.take_back(1))
        moved.write_bytes(data)
        os.utime(moved, (10 ** 9, 10 ** 9))
        for n, redo in ((2, False), (2, True), (2, False), (1, False)):
            self.assertEqual(self.take_back(n, redo=redo), '')
            self.assertEqual(self.look(), states[n if redo else n - 1])

    def test_the_other_drive_is_full(self):
        """Nothing has been taken back then, also when a file too big to keep a
        second time had to make way. Half a copy does not stay there and take
        up the room he makes."""
        def half(src, dst, copy=shutil.copy2):
            copy(src, dst)
            os.truncate(dst, 1000)
            raise OSError(errno.ENOSPC, 'No space left on device')
        with (two_drives(self.root, self.photos, self.elsewhere),
              mock.patch.object(undo, '_UNDO_KEEPS_BYTES', 10)):
            with self.command():
                shutil.move(self.photo, self.root / 'sources' / 'moved.jpg')
                self.photo.write_bytes(b'another picture')
            after = self.look()
            with mock.patch.object(shutil, 'copy2', half):
                self.assertIn('Nothing has been taken back: every file is as it was', self.take_back())
            self.assertEqual(self.look(), after)
            self.assertEqual(self.take_back(), '')
        self.assertEqual(self.look(), self.before)

    def test_a_folder_moved_to_another_drive(self):
        (self.photos / '1962' / 'more').mkdir()
        (self.photos / '1962' / 'more' / 'b.jpg').write_bytes(os.urandom(100_000))
        self.before = self.look()
        with two_drives(self.root, self.photos, self.elsewhere):
            with self.command():
                shutil.move(self.photos / '1962', self.root / 'sources' / '1962')
            self.assert_undone_and_redone()

    def test_a_folder_that_was_deleted_with_all_that_is_in_it(self):
        """He reads the names in order, in whatever order the disk has them."""
        (self.photos / '1962' / 'more').mkdir()
        for name in ('b.jpg', 'a.jpg', 'more/d.jpg', 'more/c.jpg'):
            (self.photos / '1962' / name).write_bytes(name.encode())
        self.before, walk = self.look(), os.walk

        def another_disk(top, **more):
            for here, dirs, files in walk(top, **more):
                files.sort(reverse=True)
                yield here, dirs, files
        with mock.patch.object(os, 'walk', another_disk), self.command():
            shutil.rmtree(self.photos / '1962')
        self.assertEqual(undo.plan_undo(self.root, 1).data['what'], [
            ('Bring back, because this command deleted them', [f'photos/1962/{name}' for name in (
                'a.jpg', 'b.jpg', 'wedding.jpg', 'more/c.jpg', 'more/d.jpg')])])
        self.assert_undone_and_redone()

    def test_a_file_that_came_back_and_was_then_deleted(self):
        record = self.root / 'people' / 'a.md'
        spare = self.root / 'people' / 'spare.md'
        with self.command():
            shutil.copy2(record, spare)
            record.unlink()
            spare.rename(record)
            record.unlink()
        self.assert_undone_and_redone()

    def test_a_copy_that_was_changed_is_not_a_move(self):
        with self.command():
            copy = self.photos / 'copy.jpg'
            shutil.copy2(self.photo, copy)
            copy.write_bytes(b'another')
            self.photo.unlink()
        self.assert_undone_and_redone()

    def test_an_empty_folder_that_changed_places(self):
        (self.root / 'sources' / 'x').mkdir()
        self.before = self.look()
        self.rename('sources y', 'people spare', 'y/x people', 'spare y/x')
        self.assert_undone_and_redone()

    def test_a_new_file_of_his_that_is_in_the_way(self):
        """A folder goes home with what he has put in it since. That may be a
        file with the name of one that has to go there too."""
        self.rename('people folk', 'folk/a.md sources/a.md')
        his = self.root / 'folk' / 'a.md'
        his.write_text('his', encoding='utf-8')
        now = self.look()
        self.assertIn('folk/a.md  (there is a new file with that name)', self.take_back())
        self.assertEqual(self.look(), now)
        his.rename(his.with_name('his.md'))
        self.assertEqual(self.take_back(), '')
        his = self.root / 'people' / 'his.md'
        self.assertEqual(his.read_text(encoding='utf-8'), 'his')
        his.unlink()
        self.assertEqual(self.look(), self.before)

    def test_it_waits_for_a_drive_that_is_not_plugged_in(self):
        with self.command():
            self.photo.rename(self.photos / 'wedding.jpg')
        self.photos.rename(self.top / 'unplugged')
        self.assertIn('Is its drive plugged in?', self.take_back())
        (self.top / 'unplugged').rename(self.photos)
        self.assert_undone_and_redone()

    def test_an_archive_that_has_moved_since(self):
        with self.command():
            (self.root / 'people' / 'a.md').rename(self.root / 'people' / 'b.md')
        moved = self.top / 'moved'
        self.root.rename(moved)
        self.root = moved
        self.assert_undone_and_redone()

    def test_newer_commands_gave_a_file_it_made_another_name(self):
        """It is still there, so not everything would be as it was before."""
        with self.command():
            (self.root / 'people' / 'new.md').write_text('Rose\n', encoding='utf-8')
        self.rename('people/new.md people/rose.md')
        self.rename('people people2')
        for n, name in ((1, 'people2/rose.md'), (2, 'people2/rose.md')):
            said, now = self.take_back(n), self.look()
            self.assertIn(f'undo {n + 1} ', said)
            self.assertIn(name, said)
            self.assertEqual(self.look(), now)
        for n in (3, 2, 1):
            self.assertEqual(self.take_back(n), '')
        self.assertEqual(self.look(), self.before)

    def test_newer_commands_have_deleted_it(self):
        """All would be as it was before, until those are taken back too: they
        bring it back."""
        with self.command():
            (self.root / 'people' / 'new.md').write_text('Rose\n', encoding='utf-8')
        self.rename('people/new.md people/rose.md')
        with self.command():
            (self.root / 'people' / 'rose.md').unlink()
        self.assertRegex(self.take_back(1), r'from the top down:\n  \S*fha undo 3 .+\n  \S*fha undo 2 ')
        for n in (3, 2, 1):
            self.assertEqual(self.take_back(n), '')
        self.assertEqual(self.look(), self.before)


class TestNames(SmallArchive):
    def test_a_name_that_comes_back_in_another_case(self):
        old, new = self.root / 'people' / 'a.md', self.root / 'people' / 'A.md'
        with self.command():
            os.replace(old, new)
        self.assert_undone_and_redone()
        with self.command():
            spare = old.with_name('spare')
            os.replace(old, spare)
            shutil.copyfile(self.root / 'sources' / 'census.md', new)
            os.replace(spare, new)
        self.assertEqual(self.take_back(2), '')
        self.assertEqual(self.look(), self.before)

    def test_another_case_and_another_folder(self):
        for renames in (('people folk', 'folk/a.md folk/A.MD'),
                        ('people/a.md people/A.MD', 'people folk'),
                        ('people x', 'sources people', 'x sources', 'people PEOPLE',
                         'sources/a.md sources/A.md'),
                        ('sources x', 'people SOURCES'),
                        # A file that came back to its folder, or so it looks:
                        # another folder has that name now, and goes home itself.
                        ('people x', 'sources people', 'x/a.md people/a.md'),
                        ('people x', 'sources people', 'people PEOPLE', 'x/a.md PEOPLE/a.md')):
            with self.subTest(renames):
                self.rename(*renames)
                self.assert_undone_and_redone(self.numbers()[-1])

    def test_the_preview_names_a_folder_that_is_only_spelled_another_way(self):
        """(On Linux that is another folder, and it has moved.)"""
        same = undo_log._fold('A') == undo_log._fold('a')
        for renames, here, there in (
                (['people PEOPLE'],
                 {'Put back the earlier name of': ['people/']},
                 {'Move back': ['PEOPLE/  to  people/  (1 file)']}),
                (['people x', 'sources people', 'people PEOPLE'],
                 {'Move back': ['x/  to  people/  (1 file)', 'people/census.md  to  sources/census.md'],
                  'Put back the earlier name of': ['people/']},
                 {'Move back': ['x/  to  people/  (1 file)', 'PEOPLE/  to  sources/  (1 file)']})):
            with self.subTest(renames):
                self.rename(*renames)
                what = undo.plan_undo(self.root).data['what']
                self.assertEqual({head: sorted(lines) for head, lines in what},
                                 {head: sorted(lines) for head, lines in (here if same else there).items()})
                self.assertEqual(self.take_back(self.numbers()[-1]), '')
                self.assertEqual(self.look(), self.before)

    def test_long_paths_and_accents(self):
        deep = self.root / 'sources'
        for part in ('Census of Cornwall and the parishes around it', 'Zażółć gęślą jaźń') * 4:
            deep = deep / part
        os.makedirs(undo_log._long(str(deep)))
        old = undo_log._long(str(deep / 'kept é.md'))
        with open(old, 'w', encoding='utf-8') as fh:
            fh.write('kept')
        self.assertGreater(len(old), 260)

        def there() -> dict:
            top = undo_log._long(str(self.root / 'sources'))
            return {os.path.join(here, name): b''.join(undo_log._read(os.path.join(here, name)))
                    for here, _dirs, names in os.walk(top) for name in names}
        before = there()
        with self.command():
            os.replace(old, undo_log._long(str(deep / 'Łódź.md')))
            with open(undo_log._long(str(deep / 'new ö.md')), 'w', encoding='utf-8') as fh:
                fh.write('new')
        self.assertNotEqual(there(), before)
        self.assertEqual(self.take_back(), '')
        self.assertEqual(there(), before)

    def test_a_path_typed_another_way_is_the_same_file(self):
        record = self.root / 'people' / 'a.md'
        with self.command(), contextlib.chdir(self.root / 'people'):
            Path('a.md').write_text('one\n', encoding='utf-8')
            Path('../sources/../people/a.md').write_text('two\n', encoding='utf-8')
            os.replace('a.md', self.root / 'sources' / '..' / 'b.md')
        self.assertFalse(record.exists())
        self.assert_undone_and_redone()

    def test_the_archive_reached_through_a_link(self):
        link = self.top / 'link'
        try:
            os.symlink(self.root, link, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest('links are not allowed here')
        with undo_log.recording(['test'], archive_root=link, quiet=True):
            (link / 'people' / 'a.md').write_text('one\n', encoding='utf-8')
            (self.root / 'people' / 'a.md').rename(link / 'people' / 'b.md')
        self.assert_undone_and_redone()

    def test_a_link_a_command_made_is_named_and_left(self):
        link = self.root / 'sources' / 'link.md'
        with self.command():
            try:
                os.symlink(self.root / 'people' / 'a.md', link)
            except (OSError, NotImplementedError):
                self.skipTest('links are not allowed here')
        self.assertIn('sources/link.md  (a link, which cannot be put back)', self.take_back())
        self.assertTrue(link.is_symlink())


class TestNothingHereStopsHisCommand(SmallArchive):
    def test_a_change_too_big_to_keep_is_made_and_says_so_once(self):
        with mock.patch.object(undo_log, 'KEEP_BYTES', 100_000):
            with self.command() as kept:
                (self.root / 'people' / 'a.md').write_text('one\n', encoding='utf-8')
                self.photo.unlink()
                (self.root / 'sources' / 'census.md').unlink()
        self.assertFalse(self.photo.exists())
        self.assertRegex(kept.notice, 'cannot be taken back with `fha undo`, because it is too big')
        self.assertIn('The change itself was made.', kept.notice)
        self.assertLess(self.kept_bytes(), 1000)
        self.assertIn('cannot be taken back, because it is too big', self.take_back())

    def test_the_change_before_one_that_is_too_big_is_named(self):
        with self.command():
            (self.root / 'people' / 'a.md').write_text('one\n', encoding='utf-8')
        with mock.patch.object(undo_log, 'KEEP_BYTES', 100_000), self.command():
            self.photo.unlink()
        self.assertRegex(self.take_back(2), r'The change before it can: \S*fha undo 1')
        self.assertEqual(self.take_back(1), '')

    def test_a_drive_with_no_room_for_the_history(self):
        def full(_log, _data):
            raise OSError(errno.ENOSPC, 'No space left on device')
        with mock.patch.object(undo_log._Log, '_write', full), self.command() as kept:
            (self.root / 'people' / 'a.md').write_text('one\n', encoding='utf-8')
        self.assertEqual((self.root / 'people' / 'a.md').read_text(encoding='utf-8'), 'one\n')
        self.assertIn('No space left on device', kept.notice)

    def test_a_drive_so_full_that_the_command_does_nothing(self):
        """Then nothing is said of a change, for there is none. An empty folder,
        made for a scan that there was no room for, does not count."""
        full = OSError(errno.ENOSPC, 'No space left on device')
        write, record = undo_log._Log._write, self.root / 'people' / 'a.md'
        for room, folder in itertools.product(range(80), (None, self.root / 'documents')):
            left = [room]                     # the log runs out of it after so many lines

            def fills_up(log, data):
                if not left[0]:
                    raise full
                left[0] -= 1
                write(log, data)

            def no_room(fd, *_args, **_more):
                os.close(fd)
                raise full

            with self.subTest(room=room, folder=folder):
                with (mock.patch.object(undo_log._Log, '_write', fills_up),
                      mock.patch.object(os, 'fdopen', no_room), self.command() as kept):
                    for name in ('one', 'two'):
                        with undo_log._recorder.one_part(name, 2) as not_put_back:
                            if folder:
                                folder.mkdir(exist_ok=True)
                            with self.assertRaises(OSError):
                                _lib.write_text_exact_atomic(record, 'one\n')
                            asked = not_put_back()
                        _lib.let_others_in()
                if folder:
                    folder.rmdir()
                self.assertEqual((asked, kept.notice, kept.way_back), (False, None, ''))
                self.assertEqual((self.numbers(), self.look()), ([], self.before))
        self.assertGreater(left[0], 0)        # room enough at last

    def test_a_drive_that_is_nearly_full(self):
        """What room there is goes to his command: exiftool makes a whole new
        photo before that takes the place of the old one."""
        def caption() -> None:
            with _lib.outside_write(self.photo), undo_log._recorder._ours():
                self.photo.write_bytes(b'a caption' + picture)
        picture = self.photo.read_bytes()
        for change, needs in ((caption, 600_000), (self.photo.unlink, 300_000)):
            for room in (needs, needs - 1):
                self.photo.write_bytes(picture)
                self.before = self.look()
                with (mock.patch.object(undo_log, '_free_at', return_value=undo_log._SPARE_BYTES + room),
                      self.command() as kept):
                    change()
                with self.subTest(change=change.__name__, room=room):
                    if room == needs:
                        self.assertIsNone(kept.notice)
                        self.assert_undone_and_redone(self.numbers()[-1])
                    else:
                        self.assertRegex(kept.notice, 'too little room on the drive .* itself was made')
                        self.assertIn('too little room', self.take_back(self.numbers()[-1]))

    def test_it_fills_up_while_a_photo_is_put_aside(self):
        """The room is given back at once, and not when the command is done."""
        full = OSError(errno.ENOSPC, 'No space left on device')
        with self.command() as kept:
            with (mock.patch.object(os, 'fsync', side_effect=full),
                  _lib.outside_write(self.photo), kept._ours()):
                self.assertEqual(sorted(os.listdir(kept.path.parent)), ['000001.change', '000001.open'])
                self.photo.write_bytes(b'a caption')
        self.assertIn('No space left on device', kept.notice)

    def test_a_mistake_in_the_recorder_itself(self):
        def broken(*_args):
            raise RuntimeError('a mistake')
        with mock.patch.object(undo_log._Recorder, '_item', broken), self.command() as kept:
            (self.root / 'people' / 'a.md').write_text('one\n', encoding='utf-8')
        self.assertEqual((self.root / 'people' / 'a.md').read_text(encoding='utf-8'), 'one\n')
        self.assertIn('a mistake', kept.notice)

    def test_files_another_program_has_open(self):
        """A virus scanner looks at every new file, say. Their size and date
        have to do then."""
        with mock.patch.object(undo_log, '_sha_of', side_effect=PermissionError(errno.EACCES, 'in use')):
            with self.command() as kept:
                (self.root / 'people' / 'a.md').write_text('one\n', encoding='utf-8')
                shutil.copy2(self.photo, self.photos / 'copy.jpg')
                self.photo.unlink()
        self.assertIsNone(kept.notice)
        self.assert_undone_and_redone()

    def test_a_file_that_vanished_unheard_is_not_passed_over(self):
        """Nothing in the tools does this. If something ever does, he hears
        that this change cannot be taken back, not that it was."""
        record = self.root / 'people' / 'a.md'
        with self.command() as kept:
            os.utime(record)
            with kept._ours():                # as another program would
                record.unlink()
        self.assertIn('because people/a.md is gone, and what was in it was not kept', kept.notice)

    def test_one_that_was_opened_first_is_still_put_back(self):
        record = self.root / 'people' / 'a.md'
        with self.command() as kept:
            with open(record, 'ab'):
                pass
            with kept._ours():
                record.unlink()
        self.assertIsNone(kept.notice)
        self.assert_undone_and_redone()

    def test_the_command_fails_as_it_would_without_it(self):
        with self.assertRaises(FileNotFoundError), self.command():
            (self.root / 'people' / 'a.md').write_text('one\n', encoding='utf-8')
            (self.root / 'people' / 'nobody.md').unlink()
        self.assert_undone_and_redone()

    def test_it_listens_only_while_a_command_runs(self):
        with self.command():
            (self.root / 'people' / 'a.md').write_text('one\n', encoding='utf-8')
        (self.root / 'people' / 'later.md').write_text('mine', encoding='utf-8')
        self.assertEqual(self.take_back(), '')
        self.assertTrue((self.root / 'people' / 'later.md').exists())


class TestManyAtOnce(SmallArchive):
    def test_threads(self):
        def work(k: int) -> None:
            for n in range(25):
                path = self.root / 'people' / f'{k}-{n % 5}.md'
                path.write_text(f'{k} {n}\n', encoding='utf-8')
                if n % 7 == 6:
                    path.unlink()
        with self.command():
            threads = [threading.Thread(target=work, args=(k,)) for k in range(4)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        self.assert_undone_and_redone()


class TestACommandThatWasKilled(SmallArchive):
    SCRIPT = """
import os, sys
sys.path[:0] = sys.argv[1:3]
import _lib, undo_log
root, photo = sys.argv[3:5]
with undo_log.recording(['process', 'inbox/scan.pdf'], archive_root=root):
    os.rename(root + '/people', root + '/folk')
    with open(root + '/folk/b.md', 'w') as fh:
        fh.write('new')
    with _lib.outside_write(photo), undo_log._recorder._ours():
        with open(photo + '_exiftool_tmp', 'wb') as fh:
            fh.write(b'half of the new one')
        os._exit(9)
"""

    def run_it(self) -> None:
        """A process of its own, that ends in the middle of the command."""
        done = subprocess.run([sys.executable, '-c', self.SCRIPT, str(TOOLS), str(HERE),
                               str(self.root), str(self.photo)], timeout=60)
        self.assertEqual(done.returncode, 9)

    def test_what_it_did_can_be_taken_back(self):
        self.run_it()
        change = undo.run_list(self.root).data['changes'][0]
        self.assertEqual((change['line'], change['state']), ('fha process inbox/scan.pdf', 'cut short'))
        self.assert_undone_and_redone()

    def test_a_file_he_writes_afterwards_is_his(self):
        """The command had written it before it was killed at the photo. With
        a program that puts the old date back, even."""
        self.run_it()
        path = self.root / 'folk' / 'b.md'
        date = path.stat().st_mtime_ns
        path.write_text('his', encoding='utf-8')
        os.utime(path, ns=(date, date))
        self.assertIn('folk/b.md', self.take_back())
        self.assertEqual(path.read_text(encoding='utf-8'), 'his')

    def test_wherever_its_log_breaks_off(self):
        """In the middle of a line too: the power can go at any moment."""
        with self.command():
            os.rename(self.root / 'people', self.root / 'folk')
            (self.root / 'folk' / 'b.md').write_text('new', encoding='utf-8')
            shutil.copy2(self.root / 'sources' / 'census.md', self.root / 'folk' / 'c.md')
            (self.root / 'sources' / 'census.md').unlink()
        self.assert_exact_wherever_it_breaks_off()

    def test_just_after_a_file_went_in_the_place_of_a_new_one(self):
        with self.command():
            new = self.root / 'sources' / 'new.md'
            new.write_text('new\n' * 99, encoding='utf-8')
            os.replace(self.root / 'sources' / 'census.md', new)
        self.assert_exact_wherever_it_breaks_off()

    def assert_exact_wherever_it_breaks_off(self) -> None:
        after = self.look()
        log = self.root / '.cache' / 'undo' / '000001.change'
        whole = log.read_bytes()
        lines = [m.end() for m in re.finditer(rb'\n', whole)]
        # Everything up to its last write was on the disk before that was made.
        start = whole.index(b'\n', whole.rindex(b'{"do":')) + 1
        for size in sorted({n + d for n in lines for d in (-1, 0, 1)} | set(range(start, len(whole), 97))):
            if not start <= size <= len(whole):
                continue
            with self.subTest(size=size), mock.patch.object(undo, 'pid_is_running', return_value=False):
                log.write_bytes(whole[:size])
                self.assertEqual(self.take_back(), '')
                self.assertEqual(self.look(), self.before)
                self.assertEqual(self.take_back(redo=True), '')
                self.assertEqual(self.look(), after)
        log.write_bytes(whole[:lines[0] - 1])     # nothing had been changed then
        self.assertEqual(self.numbers(), [])
        self.assertIn('There is nothing to take back', self.take_back(None))


class TestThePowerGoes(SmallArchive):
    """What the disk has not been told to hold may be gone then. Telling it so
    takes as long as writing a record, so that is done where there would be no
    other way back, and once more at the end."""

    def setUp(self) -> None:
        super().setUp()
        self.held = self.waits = 0            # how much of the log the disk holds; how often it was told so
        sync = undo_log._Log.sync

        def note(log) -> None:
            sync(log)
            self.held, self.waits = os.fstat(log.fd).st_size, self.waits + 1
        for patch in (mock.patch.object(undo_log._Log, 'sync', note),
                      mock.patch.object(undo_log, '_HOLD_SECONDS', 10 ** 6)):
            patch.start()
            self.addCleanup(patch.stop)

    def write(self, rel: str, text: str) -> None:
        _lib.write_text_exact_atomic(self.root / rel, text)

    def test_the_log_is_on_the_disk_before_anything_goes_that_only_it_can_bring_back(self):
        root = self.root
        for name in 'bcde':
            (root / 'people' / f'{name}.md').write_text(name, encoding='utf-8')
            os.utime(root / 'people' / f'{name}.md', (10 ** 9, 10 ** 9))

        def exiftool() -> None:
            with _lib.outside_write(self.photo):
                self.assertEqual(self.held, recorder.log.size)
        with self.command() as recorder:
            self.write('people/new.md', 'new')
            self.assertEqual(self.held, 0)
            for what, do, there in (
                    ('a date', (root / 'people/a.md').touch, False),
                    ('one that it asks about first', lambda: os.close(os.open(root / 'people/a.md', os.O_WRONLY)),
                     False),
                    ('the first that is written again: or there might be no log at all',
                     lambda: self.write('people/a.md', 'two'), True),
                    ('another record', lambda: self.write('people/b.md', 'two'), False),
                    ('a copy', lambda: shutil.copy2(root / 'people/c.md', root / 'sources/c.md'), False),
                    ('one that moves', lambda: (root / 'people/c.md').rename(root / 'sources/d.md'), True),
                    ('that one, written again', lambda: self.write('sources/d.md', 'two'), True),
                    ('one written over where it lies', lambda: (root / 'people/d.md').write_text('two'), True),
                    ('one changed where it lies', lambda: open(root / 'people/d.md', 'r+b').close(), True),
                    ('the new one, deleted', (root / 'people/new.md').unlink, False),
                    ('one from before, deleted', (root / 'people/e.md').unlink, True),
                    ('a photo exiftool writes into', exiftool, True)):
                do()
                with self.subTest(what):
                    self.assertEqual(self.held == recorder.log.size, there)
        self.assertEqual(self.held, recorder.log.size)

    def test_a_record_costs_no_more_than_the_first(self):
        for names in ('a', 'ab', 'abcdef'):
            with self.subTest(records=len(names)):
                for name in names:
                    self.write(f'people/{name}.md', 'one')
                self.waits = 0
                with self.command():
                    for name in names:
                        self.write(f'people/{name}.md', 'two')
                self.assertEqual(self.waits, 2)

    def test_not_for_long(self):
        """A command may be at it for an hour, and little of that may be lost."""
        with mock.patch.object(undo_log, '_HOLD_SECONDS', 0), self.command() as recorder:
            for name in 'abc':
                self.write(f'people/{name}.md', 'two')
                self.assertEqual(self.held, recorder.log.size)

    @mock.patch.object(undo_log, '_HOLD_SECONDS', 10 ** 6)     # however busy this computer is
    def test_what_was_not_noted_any_more_is_named(self):
        """The disk holds all that he had written, but not the end of the log."""
        for name in 'bcd':
            self.write(f'people/{name}.md', 'one')
        (self.root / 'people' / 'd.md').rename(self.root / 'people' / 'his.md')
        os.utime(self.root / 'people' / 'his.md', (10 ** 9, 10 ** 9))
        before = self.look()['archive']
        with self.command('normalize-links') as recorder:
            time.sleep(0.05)                  # the clock that files are dated by is a little behind, and
                                              # a command takes longer than that to load
            for name in 'abcd':
                self.write(f'people/{name}.md', 'two')
            shutil.copy2(self.photo, self.photos / 'copy.jpg')
            log, left = recorder.log.path, recorder.log.path.read_bytes()[:self.held]
        log.write_bytes(left)
        log.with_suffix('.open').touch()
        with mock.patch.object(undo, 'pid_is_running', return_value=False):
            result = undo.run_undo(self.root, 1)
        self.assertEqual((result.ok, result.exit_code), (True, 1), result.messages)
        said = '\n'.join(m.text for m in result.messages)
        self.assertNotIn('very file is as it was', said)
        for name in ('people/b.md', 'people/c.md', 'people/d.md', 'photos/copy.jpg'):
            self.assertIn(f'\n  {name}', said)
        for name in ('people/a.md', 'people/his.md', 'wedding.jpg'):
            self.assertNotIn(name, said)
        self.assertEqual(self.look()['archive']['people/a.md'], before['people/a.md'])


class TestAnUndoThatWasCutOff(SmallArchive):
    """Just before it was finished, and then he changed a file himself. That
    is not lost, everything else is put right, and he is never stuck."""

    def setUp(self) -> None:
        super().setUp()
        with self.command():
            (self.root / 'people').rename(self.root / 'folk')
            (self.root / 'sources' / 'census.md').write_text('the census\n', encoding='utf-8')
            with _lib.outside_write(self.photo), undo_log._recorder._ours():
                self.photo.write_bytes(self.photo.read_bytes()[:-9] + b'a new keyword')
        self.after = self.look()
        moments = self.cut_off_at(10 ** 6)    # so not at all, only to count them
        self.assertEqual(self.take_back(redo=True), '')
        self.cut_off_at(moments)
        self.assertEqual(self.state(), 'partly taken back')
        self.assertEqual(self.look()['photos'], self.before['photos'])

    def cut_off_at(self, moment: int, n: int = 1) -> int:
        with Trouble('off', random.Random(1), moment) as trouble:
            trouble.early = trouble.in_the_log = False
            undo.run_undo(self.root, n)
        return trouble.moments

    def state(self) -> str:
        return undo.run_list(self.root).data['changes'][0]['state']

    def assert_named_and_left(self, name: str, *places: str, n: int = 1) -> None:
        """It is refused and names the file, and all but that is as it was
        before the undo."""
        self.assertIn(name, self.take_back(n))
        self.assertEqual(self.state(), '')
        now = self.look()
        for where, path in (place.split(':') for place in places):
            now[where].pop(path, None)
            self.after[where].pop(path, None)
        self.assertEqual(now, self.after)

    def test_nothing_changed_since(self):
        self.assertEqual(self.take_back(), '')
        self.assertEqual(self.look(), self.before)

    def test_a_file_in_a_folder_that_had_moved_back(self):
        (self.root / 'people' / 'a.md').write_text('his\n', encoding='utf-8')
        self.assert_named_and_left('folk/a.md', 'archive:folk/a.md')
        his = self.root / 'folk' / 'a.md'
        self.assertEqual(his.read_text(encoding='utf-8'), 'his\n')
        his.write_text('Thomas\n', encoding='utf-8')
        self.assertEqual(self.take_back(), '')
        self.assertEqual(self.look(), self.before)

    def test_one_that_he_deleted_there(self):
        (self.root / 'people' / 'a.md').unlink()
        self.assert_named_and_left('folk/a.md  (deleted, or moved out of the archive)', 'archive:folk/a.md')
        (self.root / 'folk' / 'a.md').write_text('Thomas\n', encoding='utf-8')
        self.assertEqual(self.take_back(), '')
        self.assertEqual(self.look(), self.before)

    def test_a_new_file_where_one_was_on_its_way(self):
        """Two files that change places go by way of a spare name. The power
        went when one of them was there, and he made a file with its name."""
        self.assertEqual(self.take_back(), '')
        self.rename('people/a.md people/x.md', 'sources/census.md people/a.md',
                    'people/x.md sources/census.md')
        after, came = self.look(), 0
        for moment in range(1, self.cut_off_at(10 ** 6, n=2)):
            if self.state() == 'taken back':
                self.assertEqual(self.take_back(2, redo=True), '')
            self.cut_off_at(moment, n=2)
            for name in ('people/a.md', 'sources/census.md'):
                if not (self.root / name).exists():
                    came += 1
                    (self.root / name).write_text('his\n', encoding='utf-8')
                    self.assertIn(f'{name}  (there is a new file with that name)', self.take_back(2))
                    self.assertEqual((self.root / name).read_text(encoding='utf-8'), 'his\n')
                    (self.root / name).unlink()
                    break
            self.assertEqual(self.take_back(2), '')
            self.assertEqual(self.look(), self.before)
        self.assertGreater(came, 1)
        self.assertEqual(self.take_back(2, redo=True), '')
        self.assertEqual(self.look(), after)

    def test_it_was_cut_off_twice(self):
        """In the middle of one file, and again just when that was to be put
        right. What he does to another one the next moment is his, also when it
        is as long as before and his program puts the date back."""
        self.assertEqual(self.take_back(), '')
        self.assertEqual(self.take_back(redo=True), '')
        filed, came = self.photo.read_bytes(), 0
        for moment in range(1, self.cut_off_at(10 ** 6)):
            if self.state() == 'taken back':
                self.assertEqual(self.take_back(redo=True), '')
            self.cut_off_at(moment)
            if self.look()['photos'] == self.before['photos']:       # it has gone home
                self.cut_off_at(1)
                date, came = self.photo.stat().st_mtime_ns, came + 1
                his = self.photo.read_bytes()[:-4] + b'crop'
                self.photo.write_bytes(his)
                if came % 2:
                    os.utime(self.photo, ns=(date, date))
                with self.subTest(moment=moment):
                    self.assertIn('  photos/1962/wedding.jpg', self.take_back())
                    self.assertEqual(self.photo.read_bytes()[-9:], his[-9:])
                self.photo.write_bytes(filed)
            self.assertEqual(self.take_back(), '')
            self.assertEqual(self.look(), self.before)
        self.assertGreater(came, 2)

    def test_a_file_too_big_to_keep_twice(self):
        """It is moved aside in its own folder and deleted when every file is
        in its place. From there an undo that was cut off is finished."""
        self.assertEqual(self.take_back(), '')
        came = {False: 0, True: 0}

        def one_more() -> int:
            with self.command():
                self.photo.rename(self.photos / 'moved.jpg')
                self.photo.write_bytes(b'another picture')
            return self.numbers()[-1]
        with mock.patch.object(undo, '_UNDO_KEEPS_BYTES', 10):
            for moment in itertools.count(1):
                n = one_more()
                if self.cut_off_at(moment, n) < moment:
                    break
                log = self.root / '.cache' / 'undo' / f'{n:06d}.undo'
                in_place = log.exists() and b'{"finishing"' in log.read_bytes()
                came[in_place] += 1
                there = [path.read_bytes() for path in self.photo.parent.iterdir()]
                with self.subTest(moment=moment, in_place=in_place):
                    self.assertTrue(in_place or b'another picture' in there)
                    self.assertEqual(self.take_back(n), '')
                    self.assertEqual(self.look(), self.before)
            self.assertTrue(all(came.values()), came)
            n = one_more()
            with mock.patch.object(os, 'remove', side_effect=OSError(errno.EIO, 'the drive did not answer')):
                self.assertIn('The files have been taken back, but what was moved aside for that is still '
                              'there. Run this again to finish: ', self.take_back(n))
            self.assertEqual(self.take_back(n), '')
        self.assertEqual(self.look(), self.before)

    def test_he_writes_in_a_file_that_was_to_go(self):
        """The command had made it, and the undo was cut off before it had
        deleted it. What he writes in it stays, also when he saves it while fha
        waits for his answer. Once he has moved it away, as he is told, the
        rest is as it was before the command."""
        self.assertEqual(self.take_back(), '')
        for moment, folder in ((1, 'folk'), (2, 'folk'), (3, 'people')) * 2:
            with self.command():
                (self.root / 'people' / 'new.md').write_text('Margaret\n', encoding='utf-8')
                (self.root / 'people').rename(self.root / 'folk')
            n = self.numbers()[-1]
            self.cut_off_at(moment, n)
            (self.root / folder / 'new.md').write_text('his\n', encoding='utf-8')
            with self.subTest(moment=moment, n=n):
                if n > 4:
                    self.assertFalse(undo.run_undo(self.root, n).ok)
                said = self.take_back(n)
                his, = self.root.glob('*/new.md')
                self.assertEqual(his.read_text(encoding='utf-8'), 'his\n')
                self.assertIn(f'  1. Move {his.parent.name}/new.md out of the archive', said)
                his.unlink()
                self.assertEqual(self.take_back(n), '')
                self.assertEqual(self.look(), self.before)

    def test_a_photo_that_had_gone_home(self):
        """The command had filed it and written a caption, and he has put
        another picture where it was. The one that is home is not deleted:
        nothing else holds it as it was before the command."""
        self.assertEqual(self.take_back(), '')
        home, filed = self.photos / 'letter.jpg', self.photos / 'letters' / 'letter.jpg'
        for n, size, caption in ((2, 9_000, 50), (3, 100_000, 200_000), (4, 200_000, 50)):
            home.write_bytes(os.urandom(size))
            self.before = self.look()
            with self.command():
                filed.parent.mkdir()
                home.rename(filed)
                with _lib.outside_write(filed), undo_log._recorder._ours():
                    filed.write_bytes(filed.read_bytes() + os.urandom(caption))
            moments = self.cut_off_at(10 ** 6, n)
            self.assertEqual(self.take_back(n, redo=True), '')
            self.cut_off_at(moments, n)       # when only the empty folder was left to remove
            self.assertTrue(home.exists())
            filed.write_bytes(b'another picture')
            with self.subTest(size=size, caption=caption):
                said = self.take_back(n)
                self.assertIn('photos/letters/letter.jpg  (there is a new file with that name)', said)
                self.assertIn('  1. Move photos/letters/letter.jpg out of the archive', said)
                self.assertEqual(filed.read_bytes(), b'another picture')
                filed.unlink()
                self.assertEqual(self.take_back(n), '')
                self.assertEqual(self.look(), self.before)

    def test_a_photo_that_had_its_earlier_keywords_again(self):
        self.photo.write_bytes(b'cropped')
        self.assert_named_and_left('photos/1962/wedding.jpg', 'photos:1962/wedding.jpg')
        self.assertEqual(self.photo.read_bytes(), b'cropped')

    def test_one_that_was_in_its_earlier_folder_again_as_well(self):
        """It goes back to the folder the command had filed it in, with his
        change in it. Were it left where it is, nothing would say why it is
        missing from the other."""
        self.assertEqual(self.take_back(), '')
        filed = self.photos / 'letters' / 'wedding.jpg'
        with self.command():
            filed.parent.mkdir()
            self.photo.rename(filed)
            with _lib.outside_write(filed), undo_log._recorder._ours():
                filed.write_bytes(filed.read_bytes()[:-9] + b'a new keyword')
        self.after = self.look()
        moments = self.cut_off_at(10 ** 6, n=2)
        self.assertEqual(self.take_back(2, redo=True), '')
        self.cut_off_at(moments, n=2)
        self.photo.write_bytes(b'cropped')
        self.assert_named_and_left('photos/letters/wedding.jpg', 'photos:letters/wedding.jpg', n=2)
        self.assertEqual(filed.read_bytes(), b'cropped')

    def test_a_record_that_had_its_earlier_text_again(self):
        census = self.root / 'sources' / 'census.md'
        census.write_text('his\n', encoding='utf-8')
        self.assert_named_and_left('sources/census.md', 'archive:sources/census.md')
        self.assertEqual(census.read_text(encoding='utf-8'), 'his\n')
        census.write_text('census\n', encoding='utf-8')
        self.assertEqual(self.take_back(), '')
        self.assertEqual(self.look(), self.before)


class TestTheHistory(SmallArchive):
    def make(self, count: int, size: int = 0) -> None:
        for n in range(count):
            with self.command('test', str(n)):
                (self.root / 'sources' / 'scan.jpg').write_bytes(os.urandom(size + 10))

    def age(self, days: float) -> None:
        for path in (self.root / '.cache' / 'undo').iterdir():
            then = path.stat().st_mtime - days * 86400
            os.utime(path, (then, then))

    def test_fifty_changes_stay_however_old(self):
        with mock.patch.object(undo_log, 'KEEP_CHANGES', 5):
            self.make(8)
            self.assertEqual(self.numbers(), list(range(1, 9)))     # all from today
            self.age(40)
            self.make(1)
        self.assertEqual(self.numbers(), [5, 6, 7, 8, 9])

    def test_the_oldest_go_when_it_takes_too_much_room(self):
        with mock.patch.object(undo_log, 'KEEP_BYTES', 70_000):
            self.make(6, 20_000)
        self.assertEqual(self.numbers(), [4, 5, 6])
        self.assertLessEqual(self.kept_bytes(), 70_000)

    def test_an_older_one_does_not_outlive_a_newer_one(self):
        """Else a file the newer one changed would be blamed on him."""
        self.make(1)
        self.make(2, 50_000)
        with mock.patch.object(undo_log, 'KEEP_BYTES', 60_000):
            self.make(1, 1_000)
        self.assertEqual(self.numbers(), [4])

    def test_the_newest_stays_whatever_its_size(self):
        self.make(1, 30_000)
        self.make(1)                          # keeps the 30,000 bytes the first one made
        undo_log._tidy(self.root / '.cache' / 'undo', 2)
        with mock.patch.object(undo_log, 'KEEP_BYTES', 10):
            undo_log._tidy(self.root / '.cache' / 'undo', 2)
        self.assertEqual(self.numbers(), [2])

    def big_scans(self, *names: str) -> None:
        for folder in ('inbox', 'inbox/processed', 'documents'):
            (self.root / folder).mkdir()
        for name in names:
            (self.root / 'inbox' / name).write_bytes(os.urandom(300_000))

    def file_and_take_back(self, *names: str) -> int:
        """All of them in one go; returns the number of that filing."""
        with self.command('process', 'inbox'):
            for name in names:
                shutil.copyfile(scan := self.root / 'inbox' / name, self.root / 'documents' / name)
                scan.rename(self.root / 'inbox' / 'processed' / name)
        n = self.numbers()[-1]
        self.assertEqual(self.take_back(n), '')
        return n

    def test_piles_of_scans_that_were_taken_back(self):
        """They cannot be filed again with --redo, because there was no room
        for all of them. So nothing is kept of any, and no older change is lost."""
        self.big_scans(*(scans := ['ash.tif', 'birch.tif', 'cedar.tif', 'elm.tif']))
        self.make(3)
        with (mock.patch.object(undo_log, 'KEEP_BYTES', 1_000_000), mock.patch.object(undo, 'KEEP_BYTES', 1_000_000)):
            for n in (4, 5):
                self.assertEqual(self.file_and_take_back(*scans), n)
                self.assertLess(self.kept_bytes(), 100_000)
                self.assertRegex(self.take_back(n, redo=True),
                                 r' cannot be made again: documents/\w+\.tif was too big to keep\.$')
            self.make(1)
        self.assertEqual(self.numbers(), [1, 2, 3, 4, 5, 6])
        self.assertEqual([self.take_back(n) for n in (6, 3, 2, 1)], [''] * 4)

    def test_what_an_undo_keeps_goes_before_any_change(self):
        """The oldest undo first, and no more of them than it takes."""
        self.big_scans(*(scans := ['ash.tif', 'birch.tif', 'cedar.tif']))
        self.make(3)
        older, newer, newest = map(self.file_and_take_back, scans)
        folder = self.root / '.cache' / 'undo'
        dates = {path.name: path.stat().st_mtime_ns for path in folder.iterdir()}
        with mock.patch.object(undo_log, 'KEEP_BYTES', 700_000):
            self.make(1)
        self.assertEqual(self.numbers(), [1, 2, 3, 4, 5, 6, 7])
        self.assertEqual({name: (folder / name).stat().st_mtime_ns for name in dates}, dates)
        self.assertRegex(self.take_back(older, redo=True), r'^Change 4 \(`fha process inbox`, .*\) cannot be made '
                         r'again: there was no room to keep what it had made\.$')
        for n in (newer, newest):
            self.assertEqual(self.take_back(n, redo=True), '')

    def test_one_that_is_partly_taken_back_stays_until_that_is_finished(self):
        self.make(3)
        begun = self.root / '.cache' / 'undo' / '000001.undo'
        begun.write_text('{"fha":1,"words":["undo","1"],"line":"fha undo 1","at":1.0}\n',
                         encoding='utf-8')
        with mock.patch.object(undo_log, 'KEEP_BYTES', 10):
            undo_log._tidy(self.root / '.cache' / 'undo', 3)
        self.assertEqual(self.numbers(), [1, 3])

    def test_one_that_is_still_at_work_stays(self):
        """While scans are being filed he changes a record. That command drops
        old changes when it ends, however big the log of the other one is."""
        self.make(1)
        folder = self.root / '.cache' / 'undo'
        with self.command('process', 'inbox') as recorder:
            for name in ('one', 'two'):
                with _lib.one_part(name, 2):
                    (self.root / 'sources' / f'{name}.md').write_text(name, encoding='utf-8')
            with _lib.one_part('three', 3):
                (self.root / 'sources' / 'census.md').write_text('three', encoding='utf-8')
                with recorder._ours(), mock.patch.object(undo_log, 'KEEP_BYTES', 10):
                    undo_log._tidy(folder, 99)
                left = sorted(p.name for p in folder.iterdir())
        self.assertEqual(left, ['000002.change', '000002.open', '000003.change', '000003.open', '000003.part'])

    def test_a_long_one_is_not_read_through(self):
        """With assistants at work every day thousands of changes are kept, and
        a virus scanner looks at each one that is opened."""
        opened, ends = set(), undo_log._ends

        def note(path: Path) -> tuple:
            opened.add(path.name)
            return ends(path)
        self.make(9)
        self.age(1)
        with self.command('person', 'new'):
            (self.root / 'people' / 'new.md').write_text('id: p-2b3c4d5e6f\n', encoding='utf-8')
        with mock.patch.object(undo_log, '_ends', note), mock.patch.object(undo, '_ends', note):
            self.assertEqual(undo.cut_off_now(self.root), [])
            for redo in (False, True):
                self.assertEqual(self.take_back(10, redo=redo), '')
            self.assertEqual(undo.plan_undo(self.root).data['number'], 10)
        self.assertEqual({name for name in opened if name.endswith('.change')}, {'000010.change'})

    def test_nothing_breaks_when_the_whole_cache_was_deleted(self):
        self.make(2)
        shutil.rmtree(self.root / '.cache')
        self.assertIn('There is nothing to take back',
                      undo.plan_undo(self.root).messages[0].text)
        self.make(1)
        self.assertEqual(self.numbers(), [1])


if __name__ == '__main__':
    unittest.main()
