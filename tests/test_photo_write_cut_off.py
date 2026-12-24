"""A change to a photo that was cut off half way never costs the picture.

exiftool changes a photo in place: it writes the whole new photo as
`IMG_1.jpg_exiftool_tmp`, copies that back INTO `IMG_1.jpg`, and deletes it last.
When the computer goes off while it copies, the photo is half new and half old,
and the other file is the only whole picture there is. So what lies beside a
photo is never deleted and the photo is not written into, until its owner has
looked at both. Every command that writes into a photo or a document goes
through the same code, so the rule is tested once on that and once in real life:
exiftool itself, stopped while it copies.

Run: py -3.14 -m pytest tests/test_photo_write_cut_off.py
"""

from __future__ import annotations

import contextlib
import itertools
import os
import signal
import struct
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT))

import _lib  # noqa: E402
import process  # noqa: E402
import source  # noqa: E402
from _lib import EXIT_CLEAN, EXIT_ERRORS, EXIT_WARNINGS, OriginalBackup  # noqa: E402
from tests.keyword_fixture_files import EXIFTOOL, read_fields  # noqa: E402
from tests.test_process_batch import BatchBase  # noqa: E402
from tests.test_process_more_and_people import SID  # noqa: E402

SOURCE = 'SOURCE: s-2b3c4d5e6f'


def tmp_of(photo: Path) -> Path:
    """The file exiftool writes the whole new photo to first."""
    return photo.with_name(photo.name + '_exiftool_tmp')


class PlaceBase(unittest.TestCase):
    """A folder of its own, and what a run of exiftool did, played."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name).resolve()
        self.safe = self.tmp / 'safe'           # where the copies of his originals are kept

    def photo(self, name: str = 'farm.jpg', data: bytes = b'the photo') -> Path:
        path = self.tmp / 'photos' / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def writers(self):
        """Every way a keyword or a summary gets into a file."""
        backup = OriginalBackup(self.tmp / 'photos', {'originals_backup': str(self.safe)})
        return (
            ('add a keyword', lambda p: _lib.write_embedded_keywords(p, add=[SOURCE], backup=backup, command='t')),
            ('take one out', lambda p: _lib.write_embedded_keywords(p, remove=[SOURCE], backup=backup, command='t')),
            ('a summary', lambda p: _lib.write_photo_comment(p, 'AI: the farm', backup=backup, command='t')),
        )

    def run_exiftool(self, *, rc: int = 0, says: str = '    1 image files updated\n', does=lambda: None):
        """In place of exiftool: do that, say that. `self.started` counts the runs."""
        self.started = 0

        def run(*_args, **_kwargs):
            self.started += 1
            does()
            return SimpleNamespace(returncode=rc, stdout='' if rc else says, stderr=says if rc else '')
        return unittest.mock.patch.object(_lib.subprocess, 'run', run)


class FoundBesideThePhotoTests(PlaceBase):
    """What an earlier change left is not touched, whatever wants to write."""

    def test_the_only_whole_picture_is_not_deleted_and_nothing_is_written(self) -> None:
        for what, write in self.writers():
            with self.subTest(what), self.run_exiftool():
                photo = self.photo(data=b'half new, half old')
                tmp_of(photo).write_bytes(b'the whole new photo')
                why = write(photo)
                self.assertEqual(self.started, 0)
                self.assertEqual((photo.read_bytes(), tmp_of(photo).read_bytes()),
                                 (b'half new, half old', b'the whole new photo'))
                self.assertFalse(self.safe.exists())        # half a picture is not kept as the good one
                for needed in (str(photo), str(tmp_of(photo)), 'only whole copy', 'do not delete it',
                               'Copy it out of the archive', 'rename that copy to farm.jpg', 'side by side',
                               'Both may open', 'the lower part of the picture: grey, smeared or missing'):
                    self.assertIn(needed, why)

    def test_a_change_that_had_finished_is_only_tidied_up(self) -> None:
        for what, write in self.writers():
            with self.subTest(what), self.run_exiftool():
                photo = self.photo(data=b'the whole new photo')
                tmp_of(photo).write_bytes(b'the whole new photo')
                self.assertIsNone(write(photo))
                self.assertEqual(self.started, 1)
                self.assertFalse(tmp_of(photo).exists())

    def test_a_photo_too_damaged_to_be_read_is_named_with_the_whole_one(self) -> None:
        photo = self.photo()
        with self.run_exiftool(rc=1, says='Error: Unknown file type'):
            with self.assertRaisesRegex(RuntimeError, 'Unknown file type'):
                _lib.read_embedded_keywords(photo, command='t')
            tmp_of(photo).write_bytes(b'the whole new photo')
            with self.assertRaisesRegex(RuntimeError, 'farm.jpg_exiftool_tmp may be the only whole copy'):
                _lib.read_embedded_keywords(photo, command='t')

    def test_the_photo_itself_can_be_gone(self) -> None:
        photo = self.photo()
        photo.rename(tmp_of(photo))
        self.assertIn('damaged or gone', _lib.half_written(photo))


class OurOwnFailedWriteTests(PlaceBase):
    """What this very write left is deleted only when it had not begun on the photo."""

    def test_it_goes_when_the_photo_was_not_touched(self) -> None:
        for what, write in self.writers():
            photo = self.photo()
            with self.subTest(what), self.run_exiftool(
                    rc=1, says='Error: could not open farm.jpg', does=lambda p=photo: tmp_of(p).write_bytes(b'new')):
                self.assertIn('could not open', write(photo))
                self.assertFalse(tmp_of(photo).exists())
                self.assertEqual(photo.read_bytes(), b'the photo')

    def test_it_stays_when_the_photo_was_begun_on(self) -> None:
        for what, write in self.writers():
            photo = self.photo()

            def stops_half_way(p=photo):
                tmp_of(p).write_bytes(b'the whole new photo')
                p.write_bytes(b'the whooto')

            with self.subTest(what), self.run_exiftool(rc=1, says='Error writing farm.jpg', does=stops_half_way):
                why = write(photo)
                self.assertEqual(tmp_of(photo).read_bytes(), b'the whole new photo')
                for needed in ('Error writing', str(photo), str(tmp_of(photo)), 'do not delete it'):
                    self.assertIn(needed, why)
                tmp_of(photo).unlink()

    def test_one_that_was_ended_when_it_was_done_did_not_fail(self) -> None:
        # What it wrote first is the same as the photo then, or gone. (It says `Error` when it fails itself.)
        new, minor = b'the whole new photo', 'Warning: [minor] Entries in IFD0 were out of sequence. Fixed. - farm.jpg'
        for (what, write), (now, left, says, done) in itertools.product(self.writers(), (
                (new, new, '', True), (new, None, '', True), (new, None, minor, True), (None, None, '', False),
                (b'he cropped it', None, 'Error opening farm.jpg for writing', False))):
            photo = self.photo()

            def ended(photo=photo, now=now, left=left):
                for path, data in ((photo, now), (tmp_of(photo), left)):
                    if data:
                        path.write_bytes(data)
            with self.subTest(what, now=now, left=left, says=says), self.run_exiftool(rc=9, says=says, does=ended):
                self.assertEqual(write(photo) is None, done)
                self.assertFalse(tmp_of(photo).exists())

    def test_a_document_goes_back_from_the_copy_made_for_that(self) -> None:
        # So he has nothing to settle, whatever program did not finish.
        for what, write in self.writers():
            letter = self.photo('letter.pdf', b'a letter')
            copy = self.undo_copy(letter)

            def stops_half_way(p=letter):
                tmp_of(p).write_bytes(b'the whole new letter')
                p.write_bytes(b'the wter')

            with self.subTest(what), self.run_exiftool(rc=1, says='Error writing letter.pdf', does=stops_half_way):
                why = write(letter)
                self.assertIn('Error writing', why)
                self.assertNotIn('damaged', why)
                self.assertEqual((letter.read_bytes(), _lib.size_and_time(letter)),
                                 (b'a letter', _lib.size_and_time(copy)))
                self.assertFalse(tmp_of(letter).exists())

    def test_an_older_copy_of_a_document_is_not_put_back(self) -> None:
        letter = self.photo('letter.pdf', b'a letter')
        self.undo_copy(letter)
        letter.write_bytes(b'his copy')         # as long as that one
        os.utime(letter, (10 ** 9, 10 ** 9))
        with self.run_exiftool(rc=1, does=lambda: [tmp_of(letter).write_bytes(b'the whole new letter'),
                                                   letter.write_bytes(b'the copy')]):
            why = self.writers()[0][1](letter)
        self.assertIn('do not delete it', why)
        self.assertEqual((letter.read_bytes(), tmp_of(letter).read_bytes()), (b'the copy', b'the whole new letter'))

    def undo_copy(self, path: Path) -> Path:
        copy = _lib.take_undo_copy(path)
        self.addCleanup(copy.unlink, missing_ok=True)
        return copy

    def test_what_another_program_is_writing_now_stays(self) -> None:
        # It was not there a moment ago, so another exiftool has this photo in hand.
        for what, write in self.writers():
            photo = self.photo()
            with self.subTest(what), self.run_exiftool(
                    rc=1, says=f'Error: Temporary file already exists: {tmp_of(photo)}',
                    does=lambda p=photo: tmp_of(p).write_bytes(b'being written')):
                why = write(photo)
                self.assertEqual(tmp_of(photo).read_bytes(), b'being written')
                self.assertIn(str(tmp_of(photo)), why)
                self.assertIn('Do not delete', why)
                self.assertIn('Wait a minute', why)
                tmp_of(photo).unlink()


class NothingOfItIsFiled(BatchBase):
    """`fha process` leaves such a photo or document where it lies, and says why:
    a move would part it from the file that may be the only whole picture."""

    def half(self, name: str) -> str:
        self.file(name, b'half new, half old')
        self.file(name + '_exiftool_tmp', b'the whole new photo')
        return name

    def left_alone(self, half: str, *argv, rc: int = EXIT_ERRORS) -> str:
        before = {p: p.read_bytes() for p in self.archive.rglob('*') if p.is_file() and '.cache' not in p.parts}
        for more in (('--dry-run',), ()):
            code, out, err = self.run_cli(*argv, *more)
            self.assertEqual(code, rc, out + err)
            for needed in (half + '_exiftool_tmp', 'only whole copy', 'do not delete it'):
                self.assertIn(needed, (out + err).replace('\\', '/'))
            after = {p: p.read_bytes() for p in self.archive.rglob('*') if p.is_file() and '.cache' not in p.parts}
            self.assertEqual(after, before, argv + more)
        return out + err

    def test_a_photo_or_a_letter_by_itself(self) -> None:
        for name in ('photos/Trip/farm.jpg', 'inbox/farm.jpg', 'documents/letter/deed.pdf', 'inbox/deed.pdf'):
            with self.subTest(name):
                self.left_alone(self.half(name), name)

    def test_its_back_or_another_page(self) -> None:
        self.file('documents/letter/deed.jpg')
        self.left_alone(self.half('documents/letter/deed-back.jpg'), 'documents/letter/deed.jpg')
        self.filed_letter()
        for name in ('documents/letter/page.txt', 'inbox/page.jpg'):
            with self.subTest(name):
                self.left_alone(self.half(name), SID, '--more', name, 'page-2')

    def test_one_of_several_photos_of_a_set(self) -> None:
        self.file('photos/Trip/farm.jpg')
        self.left_alone(self.half('photos/Trip/farm-back.jpg'), 'photos/Trip/farm.jpg', '--variants', 'one')

    def test_a_file_in_a_captured_folder(self) -> None:
        self.file('inbox/deed/notes.md', b'---\ntitle: Farm deed\nsource_type: land-record\n---\nMine.\n')
        self.file('inbox/deed/one.jpg')
        name = self.half('inbox/deed/two.jpg')
        self.left_alone(name, 'inbox/deed')
        (self.archive / name).unlink()
        self.left_alone(name, 'inbox/deed')

    def test_the_photo_it_was_filed_as_is_gone(self) -> None:
        self.file('inbox/farm.jpg')
        self.file('photos/_from-archive/farm.jpg_exiftool_tmp', b'the whole new photo')
        self.left_alone('photos/_from-archive/farm.jpg', 'inbox/farm.jpg')

    def test_the_whole_copy_named_by_itself(self) -> None:
        name = self.half('photos/Trip/farm.jpg')
        self.left_alone(name, name + '_exiftool_tmp')
        (self.archive / name).unlink()
        self.left_alone(name, name + '_exiftool_tmp')

    def test_what_a_finished_change_left_is_no_page_of_anything(self) -> None:
        # The two are the same, so one is to go. Neither message may send him to the other file.
        self.filed_letter()
        self.file('inbox/deed/notes.md', b'---\ntitle: Farm deed\nsource_type: land-record\n---\nMine.\n')
        for name in ('documents/letter/deed.jpg', 'inbox/deed/one.jpg'):
            self.file(name, b'whole'), self.file(name + '_exiftool_tmp', b'whole')
        before = self.tree()
        for argv, then in ((['documents/letter/deed.jpg_exiftool_tmp'], 'file deed.jpg'),
                           (['documents/letter/*deed*'], 'file deed.jpg'),
                           ([SID, '--more', 'documents/letter/deed.jpg_exiftool_tmp', 'page-2'], 'run this again'),
                           (['inbox/deed'], 'run this again')):
            with self.subTest(argv):
                rc, out, err = self.run_cli(*argv)
                self.assertNotEqual(rc, EXIT_CLEAN, out)
                self.assertRegex(out + err, rf'the two are the same\. Delete \w+\.jpg_exiftool_tmp and {then}\.')
                self.assertNotIn('fha process "', out + err)
                self.assertEqual(self.tree(), before)

    def test_a_pattern_files_the_others(self) -> None:
        name = self.half('photos/Trip/farm.jpg')
        self.file('photos/Trip/barn.jpg', b'barn')
        rc, out, _err = self.run_cli('photos/Trip/*')
        self.assertEqual(rc, EXIT_WARNINGS)
        self.assertIn('Filed 1 of 1.', out)
        self.assertIn('Left where it is (1):', out)
        self.assertIn('do not delete it', out)
        self.assertEqual((self.archive / name).read_bytes(), b'half new, half old')
        self.assertEqual(tmp_of(self.archive / name).read_bytes(), b'the whole new photo')

    def test_it_is_filed_once_he_has_settled_it(self) -> None:
        name = self.half('photos/Trip/farm.jpg')
        tmp_of(self.archive / name).replace(self.archive / name)    # he puts the good one in its place
        self.assertEqual(self.run_cli(name)[0], EXIT_CLEAN)

    def test_a_filed_one_is_not_moved_to_the_documents(self) -> None:
        self.half('photos/farm.jpg')
        self.source('files:\n  - file: photos/farm.jpg\n    is_primary: true\n')
        with self.assertRaisesRegex(process.ProcessError, 'do not delete it'):
            process.process_refile(self.archive, {}, SID, to='documents', new_type='letter',
                                   dry_run=False, assume_yes=True)
        self.assertTrue((self.archive / 'photos/farm.jpg').is_file())


class ClearKeywordTests(BatchBase):
    """`fha source clear-keyword` writes into a filed document."""

    def setUp(self) -> None:
        super().setUp()
        self.deed = self.file(f'documents/letter/deed_{SID}.pdf', b'half new, half old')
        self.source(f'files:\n  - file: documents/letter/deed_{SID}.pdf\n    is_primary: true\n')
        self.stored = {'keywords': [], 'subject': [], 'hierarchical': []}

    def clear(self, *, does=lambda: None, failure: str | None = None):
        def edit(*_args, **_kwargs):
            does()
            return failure
        with unittest.mock.patch.object(source, '_run_exiftool_read_keyword_fields', lambda p: self.stored), \
                unittest.mock.patch.object(source, '_run_exiftool_edit_keyword_fields', edit):
            return source.run_source_clear_keyword(self.archive, {}, SID, keyword='Wrong Person')

    def test_a_document_left_half_written_is_not_even_read(self) -> None:
        tmp_of(self.deed).write_bytes(b'the whole new document')
        said = self.clear(does=lambda: self.fail('it was written into')).messages[-1].text
        for needed in (str(self.deed), str(tmp_of(self.deed)), 'do not delete it', 'the last pages'):
            self.assertIn(needed, said)

    def test_nothing_was_changed_is_said_only_when_it_is_true(self) -> None:
        self.stored['subject'] = ['Wrong Person']
        self.assertIn('Nothing was changed.', self.clear(failure='Error opening file').messages[-1].text)
        said = self.clear(failure='The change to it was cut off half way.',
                          does=lambda: tmp_of(self.deed).write_bytes(b'whole')).messages[-1].text
        self.assertTrue(said.endswith('The change to it was cut off half way.'), said)


class PowerCut:
    """A program that is ended at one moment with everything it started, as the
    computer going off would end it. (Ended by itself, exiftool finishes.)"""

    def __init__(self, cmd: list[str], env: dict[str, str]) -> None:
        quiet = {'stdout': subprocess.DEVNULL, 'stderr': subprocess.DEVNULL, 'stdin': subprocess.DEVNULL, 'env': env}
        if os.name != 'nt':
            self.program = subprocess.Popen(cmd, start_new_session=True, **quiet)
            return
        import ctypes
        from ctypes import wintypes
        self.windows = ctypes.WinDLL('kernel32', use_last_error=True)
        self.windows.CreateJobObjectW.restype = wintypes.HANDLE
        self.windows.CreateJobObjectW.argtypes = (wintypes.LPVOID, wintypes.LPCWSTR)
        self.windows.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
        self.windows.TerminateJobObject.argtypes = (wintypes.HANDLE, wintypes.UINT)
        self.windows.CloseHandle.argtypes = (wintypes.HANDLE,)
        self.job = self.windows.CreateJobObjectW(None, None)
        self.program = subprocess.Popen(cmd, **quiet)
        if not self.windows.AssignProcessToJobObject(self.job, int(self.program._handle)):
            raise ctypes.WinError(ctypes.get_last_error())

    def when(self, moment, *files: Path) -> bool:
        """End it as soon as `moment()` is true; False when it ended before that."""
        in_time = False
        while self.program.poll() is None and not in_time:
            in_time = moment()
        if os.name == 'nt':
            self.windows.TerminateJobObject(self.job, 9)
            self.windows.CloseHandle(self.job)
        else:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(self.program.pid, signal.SIGKILL)
        self.program.wait()
        for path in files:              # Windows lets go of them a moment later
            until = time.monotonic() + 10
            while time.monotonic() < until:
                with contextlib.suppress(PermissionError):
                    path.open('r+b').close()
                    break
                time.sleep(0.01)
        return in_time


def big_scan(path: Path, megabytes: int = 24) -> bytes:
    """A real TIFF, big enough that copying it takes a while; returns its bytes."""
    wide, high = 8192, megabytes * 128
    tags = [(256, 4, wide), (257, 4, high), (258, 3, 8), (259, 3, 1), (262, 3, 1),
            (273, 4, 8 + 2 + 9 * 12 + 4), (277, 3, 1), (278, 4, high), (279, 4, wide * high)]
    data = (b'II*\0' + struct.pack('<IH', 8, len(tags))
            + b''.join(struct.pack('<HHII', tag, kind, 1, value) for tag, kind, value in tags)
            + bytes(4) + os.urandom(2 ** 20) * megabytes)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return data


@unittest.skipUnless(EXIFTOOL, 'exiftool is not installed - these run on a machine that has it')
class RealExiftoolCutOffTests(unittest.TestCase):
    """The computer goes off while `fha process` puts the keyword into a big scan."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.archive = Path(tmp.name).resolve() / 'archive'
        for folder in ('sources', 'people', 'documents', 'photos', '../temp'):
            (self.archive / folder).mkdir(parents=True)
        own = str(self.archive.parent / 'temp')         # a run that is stopped leaves a file or two there
        self.env = {**os.environ, 'TMP': own, 'TEMP': own, 'TMPDIR': own}
        (self.archive / 'fha.yaml').write_text('roots:\n  photos: photos\n  documents: documents\n', encoding='utf-8')
        self.photo = self.archive / 'photos/Trip/farm.tif'
        self.old = big_scan(self.photo)

    def fha(self, *argv: str) -> list[str]:
        return [sys.executable, str(ROOT / 'tools/fha.py'), *argv, '--root', str(self.archive)]

    def said(self, *argv: str) -> tuple[int, str]:
        proc = subprocess.run(self.fha(*argv), capture_output=True, text=True, encoding='utf-8',
                              errors='replace', stdin=subprocess.DEVNULL, check=False, env=self.env)
        return proc.returncode, proc.stdout + proc.stderr

    def cut_off(self, moment, wanted) -> tuple[bytes, bytes]:
        """File it and cut that off at this moment. On a busy computer that comes too
        late now and then, so it is done again until the photo and the file beside it
        are as `wanted`; returns the two."""
        for _ in range(20):
            tmp, was = tmp_of(self.photo), self.photo.stat().st_mtime_ns
            PowerCut(self.fha('process', str(self.photo)), self.env).when(
                lambda: moment(tmp, was), self.photo, tmp)
            if tmp.exists() and wanted(photo := self.photo.read_bytes(), beside := tmp.read_bytes()):
                return photo, beside
            self.setUp()
        self.fail('that moment never came: a larger scan is needed')

    def assert_nothing_touches_them(self, *commands, says='was cut short, and has to be put back first') -> None:
        both = (self.photo, tmp_of(self.photo))
        before = [p.read_bytes() for p in both]
        for argv in commands:
            with self.subTest(argv):
                rc, said = self.said('process', *map(str, argv))
                self.assertNotEqual(rc, EXIT_CLEAN, said)
                self.assertIn(says, said)
                self.assertTrue([p.read_bytes() for p in both] == before)       # (big, so not assertEqual)
        backup = OriginalBackup(self.archive, {})
        for why in (_lib.write_embedded_keywords(self.photo, add=[SOURCE], backup=backup, command='t'),
                    _lib.write_photo_comment(self.photo, 'AI: the farm', backup=backup, command='t')):
            self.assertIn('do not delete it', why)
            self.assertIn('undo --list` still has the change that was cut off, `fha undo` with its number', why)
        self.assertTrue([p.read_bytes() for p in both] == before)

    def put_back(self) -> None:
        """`fha undo` does that, and then it can be filed."""
        rc, said = self.said('undo', '--yes')
        self.assertEqual(rc, EXIT_CLEAN, said)
        self.assert_as_it_was()

    def assert_as_it_was(self) -> None:
        self.assertEqual([p.name for p in self.photo.parent.iterdir()], ['farm.tif'])
        self.assertTrue(self.photo.read_bytes() == self.old)
        rc, said = self.said('process', str(self.photo))
        self.assertEqual(rc, EXIT_CLEAN, said)
        self.assertIn('SOURCE', str(read_fields(self.photo)))

    def half_copied(self) -> None:
        _photo, whole = self.cut_off(lambda _tmp, was: self.photo.stat().st_mtime_ns != was,
                                     lambda photo, whole: photo not in (self.old, whole))
        self.assertTrue(self.old[-2 ** 20:] in whole)           # the picture itself is all there

    def test_while_it_copies_the_new_photo_over_the_old_one(self) -> None:
        self.half_copied()
        self.assert_nothing_touches_them([self.photo], [self.photo, '--dry-run'], ['photos/Trip/*', '--yes'])
        self.assert_nothing_touches_them([tmp_of(self.photo)], says='may be the only whole copy, so do not delete it')
        self.put_back()

        # Or he has looked at both, and puts the whole one in its place. In the first two
        # minutes that could be exiftool too, which goes on by itself in a closed window.
        self.setUp()
        self.half_copied()
        tmp_of(self.photo).replace(self.photo)
        self.assertIsNone(_lib.write_embedded_keywords(
            self.photo, add=['farm'], backup=OriginalBackup(self.archive, {}), command='t'))
        self.assertIn('was cut short, and has to be put back first', self.said('process', str(self.photo))[1])
        os.utime(self.photo, (time.time() + 200,) * 2)
        # It carries the id of a record that was never written, and is filed under it.
        rc, said = self.said('process', str(self.photo))
        self.assertEqual(rc, EXIT_CLEAN, said)
        self.assertIn('no source had that id', said)

    def test_while_it_writes_the_new_photo(self) -> None:
        def begun(tmp: Path, _was: int) -> bool:
            with contextlib.suppress(OSError):
                return tmp.stat().st_size > 2 ** 20
            return False

        for what in ('fha undo', 'by hand'):
            with self.subTest(what):
                self.setUp()
                self.cut_off(begun, lambda photo, part: photo == self.old and len(part) < len(photo))
                self.assert_nothing_touches_them([self.photo])
                # The photo is the good one, and the log of that command says so.
                if what == 'fha undo':
                    self.put_back()
                else:
                    tmp_of(self.photo).rename(self.archive.parent / 'half.tif')
                    self.assert_as_it_was()


if __name__ == '__main__':
    unittest.main()
