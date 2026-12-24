"""`fha process` ended part way, by a closed window or a power cut (TOOLING §6).

What it was filing is half filed then. The next `fha process` and `fha doctor`
say so, `fha undo` puts its files back as they were, and the same command files
it after all. Until he has done that, nothing is filed that is only some of its
files.

`AtEveryMoment` files things of every kind, by themselves and as one of many,
and has the power go at every single thing that does to the disk, and in the
middle of it. exiftool is played by `made_up_exiftool`, which writes as
exiftool does: the whole new file beside the photo, and then over the photo, a
piece at a time.
"""
import argparse
import contextlib
import io
import itertools
import json
import os
import random
import re
import shutil
import signal
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT))

import _lib
import doctor
import process
import undo
import undo_log
from _lib import EXIT_CLEAN, EXIT_ERRORS, EXIT_FAILURE, EXIT_WARNINGS
from tests import test_undo_random
from tests.test_atomic_record_writes import write_dies_partway
from tests.test_loose_files import _png
from tests.test_process_batch import BatchBase
from tests.test_process_more_and_people import SID, THOMAS
from tests.test_undo_random import SwitchedOff, Trouble, made_up_exiftool, photograph, settle_the_photo

MARK = b'\nKEYWORDS '
WRITERS = {name: getattr(process, name) for name in ('_run_exiftool_embed_source', '_run_exiftool_remove_source')}


class InTheFile:
    """Keywords in the file's own bytes, written there the way exiftool does it."""

    def read(self, path):
        words = Path(path).read_bytes().partition(MARK)[2]
        try:
            return json.loads(words) if words else []
        except ValueError:
            raise RuntimeError(_lib.half_written(Path(path)) or 'exiftool failed reading it') from None

    def told(self, path, words):
        """What `made_up_exiftool` is told to put these words there."""
        held = Path(path).read_bytes()
        at, new = len(held.partition(MARK)[0]), MARK + json.dumps(words).encode() if words else b''
        return [f'-at={at}', f'-drop={len(held) - at}', f'-words={new.hex()}']

    def write(self, path, words):
        if why := _lib.half_written(Path(path), tidy=True):
            return why
        args = self.told(path, words)
        with _lib.outside_write(path), unheard():
            made_up_exiftool([*args, str(path)])

    def embed(self, path, sid, extra_keywords=None, **_k):
        return self.write(path, [*self.read(path), *([f'SOURCE: {sid}'] if sid else []), *(extra_keywords or [])])

    def remove(self, path, sid, extra_keywords=None, **_k):
        gone = {f'SOURCE: {sid}', *(extra_keywords or [])}
        return self.write(path, [word for word in self.read(path) if word not in gone])


def unheard():
    """Nobody hears of what another program writes."""
    return undo_log._recorder._ours() if undo_log._recorder else contextlib.nullcontext()


class CutShortBase(BatchBase):
    def setUp(self):
        super().setUp()
        own = Path(self._tmp.name, 'temp')      # one that is cut short may leave a safety copy there
        own.mkdir()
        self.store, made_up_exiftool.last = InTheFile(), None
        for where, name, fake in (
                (tempfile, 'tempdir', str(own)),
                (process, '_run_exiftool_read_keywords', self.store.read),
                (process, '_run_exiftool_embed_source', self.store.embed),
                (process, '_run_exiftool_remove_source', self.store.remove),
                (_lib, 'read_many_keywords', self.read_many),
                (undo, 'pid_is_running', lambda _pid: False),       # (it is this very program)
                (test_undo_random, 'PIECE', 60),
                (os, 'fsync', lambda _fd: None)):
            patch = mock.patch.object(where, name, fake)
            patch.start()
            self.addCleanup(patch.stop)

    def read_many(self, paths, **_k):
        """As the real one, without those exiftool cannot read."""
        found = {}
        for path in paths:
            with contextlib.suppress(RuntimeError):
                found[path] = self.store.read(path)
        return found

    def start_again(self):
        self.doCleanups()
        self.setUp()

    def run_cli(self, *argv):
        """`fha process`, which remembers what it changes, and what comes
        after it when it failed."""
        with undo_log.recording(['process', *argv], archive_root=self.archive, quiet=True) as kept:
            code, out, err = super().run_cli(*argv)
            kept.failed = code == EXIT_FAILURE
        return code, out, err + (f'{kept.notice}\n' if kept.notice else '')

    def cut_short(self, *argv, at=10 ** 9, early=True, before=None, nth=1):
        """File, and have it killed at the `at`th thing that does to the disk,
        `early` or in the middle of it, or when process.py comes to this
        function of its own for the `nth` time. (After a power cut the end of
        the log may be gone as well: test_undo_parts.)"""
        times, real = itertools.count(1), getattr(process, before or '_cmd_process')

        def there(*args, **kwargs):
            if before and next(times) == nth:
                trouble.came = trouble.off = True
                raise SwitchedOff
            return real(*args, **kwargs)
        with (Trouble('off', random.Random(at), at) as trouble,
              mock.patch.object(process, before or '_cmd_process', there)):
            trouble.early, trouble.in_the_log, trouble.cuts = early, False, False
            self.run_cli(*argv)
        process._RUN = None
        self.assertEqual(trouble.came, bool(before) or trouble.came)
        return trouble

    def undo(self, *argv):
        """`fha undo --yes`"""
        parser, said = argparse.ArgumentParser(), io.StringIO()
        undo._add_arguments(parser)
        with contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
            code = undo._cmd_undo(parser.parse_args([*argv, '--yes', '--root', str(self.archive)]))
        return int(code), said.getvalue()

    def notices(self, *argv):
        """What a preview says of filings that were cut short."""
        return re.findall(r'^WARNING: (.* was cut (?:short|off) .*)$', self.run_cli(*argv, '--dry-run')[2], re.M)

    def doctor(self):
        """What `fha doctor` says of them, and its whole report."""
        config = _lib.load_fha_yaml(self.archive) | {'capture_staging': str(self.archive.parent / 'captures')}
        data = doctor.run_doctor(self.archive, config).data
        return [c for c in data['checks'] if c['id'].endswith('_cut_off')], '\n'.join(data['lines'])

    def held(self):
        """Every file he has, with its bytes."""
        return {name: it[0] for name, it in photograph(self.archive).items() if it != 'folder'}

    def assert_on_record(self, before):
        """A source lists every file there is in the library, and each one it
        lists is there; nothing waits in the inbox, and each picture and letter
        he had is there whole, with or without keywords. (The words of a notes
        file are in the record, if it says anything. What exiftool left beside a
        photo that is the same goes at the next change to that, and lint names it.)"""
        held, records = self.held(), self.records()
        held = {name: data for name, data in held.items() if held.get(name.removesuffix('_exiftool_tmp')) != data
                or not name.endswith('_exiftool_tmp')}
        listed = {entry['file'] for record in records
                  for entry in _lib.read_record(record)['meta'].get('files') or []}
        self.assertTrue(records)
        self.assertEqual(listed, {name for name in held if name.startswith(('documents/', 'photos/'))
                                  and not name.endswith('.notes.md')})
        self.assertEqual([name for name in held if re.match('inbox/(?!processed/)', name)], [])
        whole = {data.partition(MARK)[0] for data in held.values()}
        words = '\n'.join(record.read_text(encoding='utf-8') for record in records)
        for name, it in before.items():
            if it != 'folder' and not name.startswith('sources/') and _lib.BARE_FILE_BODY.encode() not in it[0]:
                self.assertTrue(it[0].partition(MARK)[0] in whole or name.endswith('notes.md') and 'Mine.' in words,
                                name)

    def bare_notes(self, name):
        """What `fha capture` writes beside a file that came with nothing else."""
        self.file(f'inbox/{name}.notes.md', (
            f'---\ntitle: {name}\nneeds_info: true\nneeds_info_reason: {_lib.NEEDS_INFO_BARE}\n---\n'
            f'{_lib.BARE_FILE_BODY}\n').encode())

    def next_image(self):
        """A source with one image of a film, and a captured folder with the next."""
        name = f'documents/letter/lodge-letter_{SID}.json'
        self.file(name, b'{"image": {"dgs": "8000011", "imageNumber": 11}}')
        self.source(f'files:\n  - file: {name}\n    is_primary: true\n')
        self.file('inbox/next/notes.md', f'---\ntitle: Page two\nattach_to: {SID}\n---\nMine.\n'.encode())
        self.file('inbox/next/data.json', b'{"image": {"dgs": "8000011", "imageNumber": 12}}')


class AtEveryMoment(CutShortBase):
    def every_moment(self, make, many, one, *options):
        """File what `make` makes, as one of `many` and by its own name."""
        for name in filter(None, (many, one)):
            argv = [name, *options]
            self.start_again()
            make()
            began = self.cut_short(*argv, '--dry-run').moments      # so far it only reads
            for at in itertools.count(max(1, began)):
                for early in (True, False):
                    self.start_again()
                    make()
                    before = photograph(self.archive)
                    trouble = self.cut_short(*argv, '--yes', at=at, early=early)
                    if not trouble.came:
                        break
                    with self.subTest(name=name, at=at, early=early, doing=trouble.last):
                        self.put_right(before, *argv, '--yes')
                    if trouble.last[0] not in ('open', 'shutil.copyfile'):
                        break                   # there is no middle of a move
                if not trouble.came:
                    break
            self.assertGreater(at, began)
            self.assert_on_record(before)

    def put_right(self, before, *argv):
        """He runs the same command again. It files all of it or leaves it
        alone, and then `fha undo` puts it back as it was."""
        now = photograph(self.archive)
        _code, _out, said = self.run_cli(*argv)
        if photograph(self.archive) == now:
            self.assertIn('WARNING: A filing was cut short today', said)
            settle_the_photo(self.archive)
            code, told = self.undo()
            self.assertEqual((code, photograph(self.archive)), (EXIT_CLEAN, before), told)
            code, out, err = self.run_cli(*argv)
            self.assertEqual((code, 'cut short' in err), (EXIT_CLEAN, False), out + err)
        self.assert_on_record(before)
        self.assertEqual(undo.cut_off_now(self.archive), [])

    def test_a_photo_with_notes(self):
        def make():
            self.person()
            self.file('inbox/scans/farm.png', _png(1))
            self.file('inbox/scans/farm.notes.md', b'---\ntitle: The farm\n---\nMine.\n')
        self.every_moment(make, 'inbox/scans/*', 'inbox/scans/farm.png', '--people', THOMAS)

    def test_a_photo_where_it_lies(self):
        def make():
            self.person()
            self.store.write(self.file('photos/Trip/farm.png', _png(1)), ['Hartley farm'])
        self.every_moment(make, 'photos/Trip/*', 'photos/Trip/farm.png', '--people', THOMAS)

    def test_the_variations_of_one_photo(self):
        def make():
            self.file('inbox/IMG_5.png', _png(1))
            self.file('inbox/IMG_5-back.png', _png(2))
            self.bare_notes('IMG_5-back')
        self.every_moment(make, 'inbox/*', 'inbox/IMG_5*', '--variants', 'one')

    def test_the_variations_of_one_photo_where_they_lie(self):
        def make():
            self.file('photos/Trip/IMG_5.png', _png(1))
            self.file('photos/Trip/IMG_5-back.png', _png(2))
        self.every_moment(make, 'photos/Trip/*', 'photos/Trip/IMG_5.png', '--variants', 'one')

    def test_the_front_and_the_back_of_a_letter_with_notes(self):
        def make():
            self.file('inbox/letter-front.pdf', b'%PDF-1 the front of it')
            self.file('inbox/letter-front.notes.md', '\ufeff---\r\ntitle: A letter\r\n---\r\nMine.\n'.encode())
            self.file('inbox/letter-back.pdf', b'%PDF-1 the back of it')
            self.bare_notes('letter-back')
        self.every_moment(make, 'inbox/*', 'inbox/letter-front.pdf', '--type', 'letter')

    def test_a_letter_in_his_documents_folder(self):
        def make():
            self.file('documents/Ada/letter.pdf', b'%PDF-1 the front of it')
            self.file('documents/Ada/letter-back.pdf', b'%PDF-1 the back of it')
        self.every_moment(make, 'documents/Ada/*', 'documents/Ada/letter.pdf')

    def test_a_captured_folder(self):
        def make():
            self.file('inbox/deed/notes.md', b'---\ntitle: Farm deed\nsource_type: land-record\n---\nMine.\n')
            self.file('inbox/deed/one.pdf', b'%PDF-1 page one of it')
            self.file('inbox/deed/two.txt', b'two')
            self.file('inbox/deed/farm.png', _png(1))
        self.every_moment(make, 'inbox/*', 'inbox/deed')

    def test_a_captured_folder_of_photos(self):
        def make():
            self.file('inbox/reunion/notes.md', b'---\ntitle: The reunion\n---\nMine.\n')
            self.file('inbox/reunion/table.png', _png(1))
            self.file('inbox/reunion/porch.png', _png(2))
        self.every_moment(make, 'inbox/*', 'inbox/reunion')

    def test_a_capture_that_joins_a_source_whose_file_moves_with_it(self):
        def make():
            self.next_image()
            self.file('inbox/next/page.pdf', b'%PDF-1 the next page of it')
        self.every_moment(make, 'inbox/*', 'inbox/next')

    def test_a_file_that_joins_a_source_by_name(self):
        def make():
            self.filed_letter()
            self.file('inbox/envelope.pdf', b'%PDF-1 the envelope')
        self.every_moment(make, None, SID, '--more', 'inbox/envelope.pdf', 'envelope')

    def test_notes_whose_file_is_kept_elsewhere(self):
        def make():
            self.file('inbox/will.notes.md',
                      b'---\ntitle: A will\nasset_elsewhere: true\nasset_path: the courthouse\n---\nMine.\n')
        self.every_moment(make, 'inbox/*', 'inbox/will.notes.md')


class OnlyExiftoolDied(CutShortBase):
    """Something ends exiftool while it writes, and fha goes on: it puts back
    what it was filing. The file that exiftool left goes as well when the log
    of the command shows that the scan is whole, so there is nothing for him to
    look at, and nothing to undo."""

    def setUp(self):
        super().setUp()
        self.doomed, self.meanwhile, self.torn = ['farm.', 'letter_'], lambda: None, []
        self.when = lambda now, old, new, _left: now not in (old, new, new[:len(old)])
        for where, name, fake in ((_lib, '_run_exiftool', self.exiftool),
                                  *((process, name, real) for name, real in WRITERS.items())):
            patch = mock.patch.object(where, name, fake)
            patch.start()
            self.addCleanup(patch.stop)
        self.letter = b'%PDF-1 ' + b'a letter ' * 30

    def exiftool(self, args, path, **_k):
        """exiftool, as `_lib` starts it to write keywords. In a file with a
        name that is `doomed` it is ended, once: `when` that is half the old one
        and half the new one, and the new one is whole beside it."""
        doomed = next(filter(path.name.startswith, self.doomed), None)
        words = self.store.read(path)
        for sign, word in re.findall('^-XMP-dc:Subject([-+])=(.*)$', Path(args[1]).read_text(encoding='utf-8'), re.M):
            words = [w for w in words if w != word] + [word] * (sign == '+')

        def moment(do):
            do()
            old, new = made_up_exiftool.last[1:]
            if doomed and self.when(path.read_bytes(), old, new, _lib.exiftool_tmp_of(path).exists()):
                raise ChildProcessError
        with unheard():
            try:
                made_up_exiftool([*self.store.told(path, words), str(path)], moment=moment)
            except ChildProcessError:
                self.doomed.remove(doomed)
                self.torn.append(path.relative_to(self.archive).as_posix())
                self.meanwhile()
                return SimpleNamespace(returncode=9, stdout='', stderr='')
        return SimpleNamespace(returncode=0, stdout='    1 image files updated\n', stderr='')

    def assert_he_hears_no_more_of_it(self, said):
        self.assertEqual(len(self.torn), 1)
        self.assertIn('exiftool stopped with exit code 9', said)
        for word in ('damaged', '_exiftool_tmp', 'back as it was'):
            self.assertNotIn(word, said)
        self.assertEqual([name for name in self.held() if name.endswith('_exiftool_tmp')], [])
        self.assertEqual((self.notices('inbox/none.txt', 'x'), self.doctor()[0]), ([], []))

    def test_a_photo_from_the_inbox_is_back_there(self):
        for argv in (['inbox/scans/farm.png'], ['inbox/scans/farm*', '--yes'],
                     ['inbox/scans/farm*', '--variants', 'one', '--yes']):
            with self.subTest(argv=argv):
                self.start_again()
                self.file('inbox/scans/farm.png', _png(1))
                self.file('inbox/scans/farm.notes.md', b'---\ntitle: The farm\n---\nMine.\n')
                if '--variants' in argv:
                    self.file('inbox/scans/farm-back.png', _png(2))
                before = photograph(self.archive)
                code, out, err = self.run_cli(*argv)
                self.assertEqual((code, self.torn), (EXIT_FAILURE, ['photos/_from-archive/farm.png']), out + err)
                self.assert_he_hears_no_more_of_it(out + err)
                now = photograph(self.archive)       # (a set may leave the folders it made)
                self.assertEqual({k: v for k, v in now.items() if v != 'folder' or k in before}, before)
                code, out, err = self.run_cli(*argv)
                self.assertEqual(code, EXIT_CLEAN, out + err)
                self.assert_on_record(before)

    def test_a_photo_that_was_done_is_filed(self):
        """It was ended when it had only its own file to delete, or not even that."""
        for name, still in itertools.product(
                ('photos/Trip/farm.png', 'photos/Trip/*', 'inbox/farm.png', 'documents/Ada/letter.pdf'), (True, False)):
            with self.subTest(name=name, still=still):
                self.start_again()
                self.when = lambda now, _old, new, left, still=still: (now, left) == (new, still)
                self.file(name.replace('*', 'farm.png'), self.letter if name.endswith('pdf') else _png(1))
                before = photograph(self.archive)
                code, out, err = self.run_cli(name, '--yes')
                self.assertEqual((code, len(self.torn)), (EXIT_CLEAN, 1), out + err)
                self.assertNotIn('without its SOURCE', out + err)
                self.assert_on_record(before)
                self.assertFalse(_lib.exiftool_tmp_of(made_up_exiftool.last[0]).exists())
                self.assertEqual((self.undo()[0], photograph(self.archive)), (EXIT_CLEAN, before))

    def test_a_photo_that_joins_a_source_goes_back_too(self):
        self.file('inbox/house.png', _png(2))
        self.assertEqual(self.run_cli('inbox/house.png')[0], EXIT_CLEAN)
        self.file('inbox/farm.png', _png(1))
        before, argv = photograph(self.archive), ['photos/_from-archive/house.png', '--more', 'inbox/farm.png', 'back']
        code, out, err = self.run_cli(*argv)
        self.assertEqual((code, self.torn), (EXIT_FAILURE, ['photos/_from-archive/farm.png']), out + err)
        self.assert_he_hears_no_more_of_it(out + err)
        self.assertEqual(photograph(self.archive), before)
        self.assertEqual(self.run_cli(*argv)[0], EXIT_CLEAN)
        self.assert_on_record(before)

    def test_the_others_of_many_are_filed(self):
        self.file('inbox/farm.png', _png(1))
        self.file('inbox/table.png', _png(2))
        code, out, err = self.run_cli('inbox/*', '--yes')
        self.assertEqual((code, len(self.records())), (EXIT_FAILURE, 1))
        self.assertIn('Failed, and left where they were:', out)
        self.assert_he_hears_no_more_of_it(out + err)
        self.assertEqual(self.run_cli('inbox/*', '--yes')[0], EXIT_CLEAN)
        self.assert_on_record({})

    def test_a_letter_is_filed_without_the_keyword(self):
        for name, more in (('inbox/letter.pdf', ()), ('inbox/lett*', ('--yes',)), ('documents/Ada/letter.pdf', ())):
            with self.subTest(name=name, more=more):
                self.start_again()
                self.file(name.replace('lett*', 'letter.pdf'), self.letter)
                before = photograph(self.archive)
                code, out, err = self.run_cli(name, '--type', 'letter', *more)
                self.assertEqual(code, EXIT_CLEAN, out + err)
                self.assertIn('was filed without its SOURCE: ', out + err)
                self.assert_he_hears_no_more_of_it(out + err)
                self.assertEqual({data for name, data in self.held().items() if name.endswith('.pdf')}, {self.letter})
                self.assert_on_record(before)
                self.assertEqual((self.undo()[0], photograph(self.archive)), (EXIT_CLEAN, before))

    def test_the_scan_is_not_the_same_any_more(self):
        """Then what exiftool left may be all there is, so it stays, and he hears of it."""
        self.file('inbox/farm.png', _png(1))
        self.meanwhile = lambda: self.file('inbox/processed/farm.png', b'cropped')
        code, _out, err = self.run_cli('inbox/farm.png')
        self.assertEqual(code, EXIT_FAILURE)
        self.assertIn('may be the only whole copy, so do not delete it', err)
        [left] = [data for name, data in self.held().items() if name.endswith('_exiftool_tmp')]
        self.assertEqual(left, made_up_exiftool.last[2])

    def test_he_has_no_other_copy_of_it(self):
        """A photo in a folder is moved, and one in his library is written into
        where it lies. So many stop there, and `fha undo` puts the whole one
        back that was kept."""
        for (name, dest, item), many in itertools.product(
                (('inbox/album/farm.png', 'photos/_from-archive/farm.png', 'inbox/album'),
                 ('photos/Trip/farm.png',) * 3), (False, True)):
            with self.subTest(name=name, many=many):
                self.start_again()
                self.file(name, _png(1))
                if item != name:
                    self.file(f'{item}/notes.md', b'---\ntitle: The album\nsource_type: photo\n---\nMine.\n')
                if many:
                    self.file('inbox/z.png', _png(3))
                before = photograph(self.archive)
                if many:
                    self.file('photos/Trip/a.png', _png(2))
                argv = ['photos/Trip/a.png', item, 'inbox/z.png', '--yes'] if many else [item]
                code, out, err = self.run_cli(*argv)
                self.assertEqual((code, self.torn), (EXIT_FAILURE, [dest]), out + err)
                self.assertRegex(out + err, r'farm\.png was cut off half way and it may be damaged\. fha kept it '
                                            r'as it was before, and `\S*fha undo` puts that one back\.')
                self.assertNotIn('_exiftool_tmp', out + err)
                self.assertIn('Put it back as it was first, with the command below, then run this one again.', out + err)
                self.assertRegex(out + err, r'\nTo put that one back as it was: \S*fha undo \d+\n$')
                if many:
                    self.assertIn('could not be put back as it was, so the filing stopped there:', out)
                    self.assertIn('Not reached, and left where they were:\n  inbox/z.png', out)

                code, said = self.undo()
                self.assertEqual(code, EXIT_CLEAN, said)
                damaged = f'{name} was damaged when the writing into it was cut off.'
                self.assertIn(f'  {damaged} fha kept it as it was before, and puts that one back.\n', said)
                now = photograph(self.archive)
                self.assertEqual({k: v for k, v in now.items() if k in before or not many}, before)
                code, said = self.undo('--redo')
                self.assertEqual((code, photograph(self.archive)), (EXIT_ERRORS, now))
                self.assertIn(damaged, said)
                self.assertEqual(self.run_cli(*(argv[1:] if many else argv))[0], EXIT_CLEAN)
                self.assert_on_record(before)


class BothDied(CutShortBase):
    """The power goes when a photo in the library is half the old one and half
    the new one. `fha undo` looks at the scan it is a copy of."""

    def setUp(self):
        super().setUp()
        self.file('inbox/farm.png', _png(1))

    def half_way(self, *argv):
        """Cut a filing short just then. Returns everything as it was before,
        the photo, and the file beside it."""
        for at in range(1, 100):
            before = photograph(self.archive)
            self.cut_short(*argv, at=at)
            if made_up_exiftool.last:
                photo, old, new = made_up_exiftool.last
                beside = _lib.exiftool_tmp_of(photo)
                if photo.read_bytes() not in (old, new) and beside.exists():
                    return before, photo, beside
            self.start_again()
        self.fail('it never was half way')

    def test_the_scan_is_whole(self):
        for argv in (['inbox/farm.png'], ['inbox/*', '--yes']):
            with self.subTest(argv=argv):
                self.start_again()
                before, photo, beside = self.half_way(*argv)
                code, said = self.undo()
                self.assertEqual((code, photograph(self.archive)), (EXIT_CLEAN, before), said)
                for path in (photo, beside):
                    self.assertIn(path.relative_to(self.archive).as_posix(), said)
                self.assertEqual((self.undo('--redo')[0], photograph(self.archive)), (EXIT_ERRORS, before))
                self.assertEqual(self.run_cli(*argv)[0], EXIT_CLEAN)
                self.assert_on_record(before)

    def test_the_scan_is_not_the_same_any_more(self):
        _before, photo, beside = self.half_way('inbox/farm.png')
        self.file('inbox/processed/farm.png', b'cropped')
        now = photograph(self.archive)
        code, said = self.undo()
        self.assertEqual((code, photograph(self.archive)), (EXIT_ERRORS, now))
        for word in (f'being written into {photo.relative_to(self.archive).as_posix()}, which may be damaged.',
                     f'{beside} may be the only whole copy', 'Nothing was changed.'):
            self.assertIn(word, said)

    def test_the_copy_is_neither_of_the_two(self):
        """The power cut spoiled it, or he has changed it since. It may be his,
        so it stays, and he hears what to do with it."""
        before, photo, _beside = self.half_way('inbox/farm.png')
        photo.write_bytes(photo.read_bytes()[:-60] + bytes(60))
        now = self.held()
        [said] = self.notices('inbox/none.txt', 'x')
        self.assertRegex(said, r' at inbox/farm\.png\. Run `.*undo 1 .*` to see what you have to do first\.')
        code, said = self.undo()
        self.assertEqual((code, self.held()), (EXIT_ERRORS, now))
        self.assertIn(f'  1. Move {photo.relative_to(self.archive).as_posix()} out of the archive', said)
        photo.rename(self.archive.parent / 'farm.png')
        code, said = self.undo()
        self.assertEqual((code, photograph(self.archive)), (EXIT_CLEAN, before), said)
        self.assertEqual(self.notices('inbox/none.txt', 'x'), [])

    def test_he_has_moved_the_copy_since(self):
        """From the folder that fha files in to one of his own, which is what
        that is for. With the scan back in his inbox that copy would stay, and
        filing it again would make a second one."""
        before, photo, beside = self.half_way('inbox/farm.png')
        photo.write_bytes(made_up_exiftool.last[2])
        beside.unlink()
        now = photo.with_name('1962') / photo.name
        now.parent.mkdir()
        photo.rename(now)
        held, name = self.held(), now.relative_to(self.archive).as_posix()
        code, said = self.undo()
        self.assertEqual((code, self.held()), (EXIT_ERRORS, held), said)
        self.assertIn(f' (it is {name} now)', said)
        self.assertIn(f'  1. Move {name} out of the archive, to your desktop for instance.\n', said)
        now.rename(self.archive.parent / photo.name)
        now.parent.rmdir()
        code, said = self.undo()
        self.assertEqual((code, photograph(self.archive)), (EXIT_CLEAN, before), said)

    def test_exiftool_finished_the_copy_by_itself(self):
        """He closed the window, and that one went on. The scan is whole, so the
        filing can go back at once. He may have written something in the copy
        since, so there is one of that for him."""
        for at in ('its last bytes', 'its words'):
            with self.subTest(at=at):
                self.start_again()
                before, photo, beside = self.half_way('inbox/farm.png')
                beside.unlink()
                new = made_up_exiftool.last[2]
                photo.write_bytes(new[:-3] + b'xyz' if at == 'its last bytes' else new.replace(b'SOURCE', b'Source'))
                now = photo.read_bytes()
                [said] = self.notices('inbox/none.txt', 'x')
                self.assertRegex(said, r' Run `.*undo 1 .*` to put that one back, then the same command again\.')
                code, said = self.undo()
                self.assertEqual((code, photograph(self.archive)), (EXIT_CLEAN, before), said)
                name = photo.relative_to(self.archive).as_posix()
                copy = f'.cache/undo/earlier/000001/{name}'
                self.assertIn(f'  fha cannot tell whether somebody has changed {name} since. So a copy of it as it is '
                              f'now goes to {copy} first.\n', said)
                self.assertEqual((self.archive / copy).read_bytes(), now)
                self.assertEqual(self.notices('inbox/none.txt', 'x'), [])


class WhatHeIsTold(CutShortBase):
    def setUp(self):
        super().setUp()
        self.letters = [*self.three_letters(), '--type', 'letter']

    def test_the_words(self):
        then = 'to put that one back, then the same command again'
        for argv, name, filed, n in ((self.letters, 'birch', ' (1 of 3 was filed)', 2),
                                     (['inbox/scans/birch.txt'], 'birch', '', 1)):
            with self.subTest(argv=argv):
                self.start_again()
                self.cut_short(*argv, '--yes', before='_write_new_record', nth=n)
                root = f'--root {_lib.shell_quote(str(self.archive))}'
                command = f'{_lib.fha_launcher()} undo {n} {root}'
                [said] = self.notices('inbox/scans/cedar.txt')
                when = re.search(r'today at \d\d:\d\d', said).group()
                cut = f'A filing was cut short {when}, at inbox/scans/{name}.txt{filed}.'
                self.assertEqual(said, f'{cut} Run `{command}` {then}.')
                [check], report = self.doctor()
                self.assertEqual((check['status'], check['detail'], check['next_step']), ('warn', cut, command))
                self.assertIn(f'{cut}  next: run `{command}` {then}\n', report)

    def test_what_to_do_when_it_is_back(self):
        """A --redo would only bring the half filing back, so that is not
        offered: the scan is in his inbox and can be filed."""
        porch = self.file('photos/Trip/porch.png', _png(1))
        porch.with_name('table.png').write_bytes(_png(2))
        for argv, n, said in (
                (self.letters, 2, 'inbox/scans/birch.txt is in your inbox again. To file it and the rest, run'),
                (self.letters, 3, 'inbox/scans/cedar.txt is in your inbox again. To file it, run'),
                (['photos/Trip/*'], 1, 'To file it and the rest, run')):
            with self.subTest(argv=argv, n=n):
                self.cut_short(*argv, '--yes', before='_write_new_record', nth=n if n < 3 else 2)
                _code, told = self.undo()
                self.assertIn(f'\n{said} the filing again.\n', told)
                self.assertNotIn('--redo', told)

    def test_the_others_are_filed_all_the_same(self):
        """What is cut short stands in nobody's way, and what was filed before
        and after it stays when it is put back."""
        self.cut_short(*self.letters, '--yes', before='_write_new_record', nth=2)
        code, out, err = self.run_cli('inbox/scans/*', '--type', 'letter')
        self.assertEqual(code, EXIT_CLEAN, err)
        self.assertIn('Filed 1 of 1.', out)
        self.assertEqual(self.undo('2')[0], EXIT_CLEAN)
        self.assertEqual([path.name for path in (self.archive / 'inbox/scans').iterdir()], ['birch.txt'])
        self.assertEqual(self.notices('inbox/scans/*'), [])
        self.assertEqual(self.run_cli('inbox/scans/*', '--type', 'letter')[0], EXIT_CLEAN)
        self.assertEqual(len(self.records()), 3)
        self.assert_on_record({})

    def test_nothing_is_said_when_nothing_was_done(self):
        """It was cut short before the first file was touched, or in the search index."""
        self.cut_short('inbox/scans/ash.txt', before='_relocate_from_inbox')
        self.assertEqual((self.notices('inbox/scans/ash.txt'), self.doctor()[0]), ([], []))
        self.cut_short('inbox/scans/ash.txt', before='print_index_after_write')
        self.assertEqual((self.notices('inbox/scans/birch.txt'), self.doctor()[0]), ([], []))
        self.assertEqual(len(self.records()), 1)

    def test_a_file_that_joins_a_source(self):
        self.filed_letter()
        self.file('inbox/envelope.txt')
        before = photograph(self.archive)
        self.cut_short(SID, '--more', 'inbox/envelope.txt', 'envelope', before='_append_file_entry')
        self.assertIn(' at inbox/envelope.txt. ', self.notices('inbox/scans/ash.txt')[0])
        self.assertEqual((self.undo()[0], photograph(self.archive)), (EXIT_CLEAN, before))
        self.assertEqual(self.run_cli(SID, '--more', 'inbox/envelope.txt', 'envelope')[0], EXIT_CLEAN)

    def test_the_photos_he_picks_in_a_folder(self):
        for name in ('farm', 'porch', 'table'):
            self.file(f'photos/Trip/{name}.png', _png(len(name)))
        with mock.patch.object(process, '_prompt', lambda _question: 'all'):
            self.cut_short('photos/Trip', before='_write_new_record', nth=2)
        [said] = self.notices('inbox/scans/ash.txt')
        self.assertRegex(said, r' at photos/Trip/porch\.png \(1 of 3 was filed\)\. Run `.* undo 2 ')
        self.assertEqual(self.undo()[0], EXIT_CLEAN)
        self.assertEqual([self.store.read(path) for path in sorted((self.archive / 'photos/Trip').iterdir())],
                         [[f'SOURCE: {self.record()["meta"]["id"]}'], [], []])

    def test_the_workbench_leaves_it_alone_too(self):
        self.cut_short('inbox/scans/ash.txt', before='_write_new_record')
        [copy] = (self.archive / 'documents').glob('**/*.txt')
        before = photograph(self.archive)
        code, _out, err = self.run_process(str(copy))
        self.assertEqual((code, photograph(self.archive)), (EXIT_ERRORS, before))
        self.assertIn('was cut short, and has to be put back first. Run `', err)


class WhatSettlesIt(CutShortBase):
    """One letter of three was cut short with only its record still to be written."""

    def setUp(self):
        super().setUp()
        self.three_letters()
        self.cut_short('inbox/scans/*', '--type', 'letter', '--yes', before='_write_new_record', nth=2)
        [self.copy] = (self.archive / 'documents/letter').glob('birch_*')
        self.sid = self.copy.stem.partition('_')[2]
        self.kept = self.archive / 'inbox/processed/scans/birch.txt'

    def he_wrote_the_record_himself(self):
        record = self.file(f'sources/letter/birch_{self.sid}.md',
                           f'---\nid: {self.sid}\ntitle: A letter\n---\n'.encode())
        os.utime(record, (later := record.stat().st_mtime + 60, later))

    def he_put_it_back_himself(self):
        self.kept.rename(self.archive / 'inbox/scans/birch.txt')
        self.copy.unlink()

    def he_put_it_back_and_filed_it(self):
        self.he_put_it_back_himself()
        self.assertEqual(self.run_cli('inbox/scans/birch.txt')[0], EXIT_CLEAN)

    def he_filed_the_copy_with_another_source(self):
        self.filed_letter()
        self.copy.rename(self.archive / 'documents/letter/birch.txt')
        self.assertEqual(self.run_cli(SID, '--more', 'documents/letter/birch.txt', 'x')[0], EXIT_CLEAN)

    def he_deleted_the_copy(self):
        self.copy.unlink()
        self.kept.unlink()

    def the_log_is_gone(self):
        shutil.rmtree(self.archive / '.cache')

    def it_cannot_be_read(self):
        [log] = (self.archive / '.cache/undo').glob('000002.change')
        log.write_bytes(log.read_bytes()[:300])

    def this_is_a_copy_without_the_scans(self):
        self.file('WORKING_COPY')

    def it_is_still_at_work(self):
        patch = mock.patch.object(undo, 'pid_is_running', lambda _pid: True)
        patch.start()
        self.addCleanup(patch.stop)

    def test_nothing_is_said_any_more(self):
        self.assertEqual(len(self.notices('inbox/scans/cedar.txt')), 1)
        for did in (self.he_wrote_the_record_himself, self.he_put_it_back_himself, self.he_put_it_back_and_filed_it,
                    self.he_filed_the_copy_with_another_source, self.he_deleted_the_copy, self.the_log_is_gone,
                    self.it_cannot_be_read, self.this_is_a_copy_without_the_scans, self.it_is_still_at_work):
            with self.subTest(did.__name__):
                self.start_again()
                did()
                self.assertEqual(self.notices('inbox/scans/cedar.txt'), [])
                self.assertEqual([c['id'] for c in self.doctor()[0] if 'filing' in c['detail']], [])

    def test_until_then_it_is(self):
        """Whatever else he does, also with another picture of that name. Then
        `fha undo` first says what he has to do, and he is not told more."""
        def he_filed_another():
            self.assertEqual(self.run_cli('inbox/scans/cedar.txt')[0], EXIT_CLEAN)

        def he_scanned_another_with_that_name():
            self.file('inbox/scans/birch.txt', b'another letter')
            self.assertIn('new file with that name', self.undo()[1])
        for did, how in ((he_filed_another, 'to put that one back, then the same command again'),
                         (he_scanned_another_with_that_name, 'to see what you have to do first')):
            with self.subTest(did.__name__):
                self.start_again()
                did()
                [said] = self.notices('inbox/none.txt', 'x')
                self.assertTrue(said.endswith(f'` {how}.'), said)
                [_check], report = self.doctor()
                self.assertIn(f'` {how}\n', report)

    def test_a_copy_of_the_archive_looks_at_its_own_files(self):
        first, before = self.archive, photograph(self.archive)
        self.archive = first.parent / 'a copy'
        shutil.copytree(first, self.archive)
        with mock.patch.object(undo, '_JUST_AFTER', -1):        # (he was not that quick)
            self.assertEqual(self.undo()[0], EXIT_CLEAN)
        self.assertTrue((self.archive / 'inbox/scans/birch.txt').is_file())
        self.assertEqual(self.notices('inbox/scans/*'), [])
        self.archive = first
        self.assertEqual(photograph(first), before)
        self.assertEqual(len(self.notices('inbox/scans/*')), 1)


class WhatWaits(CutShortBase):
    def assert_waits(self, name, *options, among=None):
        """It is not filed by its own name, nor as one of many, where it is
        shown as `among` when it is a page of something."""
        before = photograph(self.archive)
        code, _out, err = self.run_cli(name, *options)
        self.assertEqual((name, code, photograph(self.archive)), (name, EXIT_ERRORS, before))
        [why] = re.findall(r'^ERROR: (the filing of .* was cut short, and has to be put back first\. '
                           r'Run `.*undo \d+ .*`\.) Nothing was changed\.$', err, re.M)
        code, out, _err = self.run_cli(name, 'inbox/none.txt', *options)
        self.assertEqual((name, code, photograph(self.archive)), (name, EXIT_ERRORS, before))
        self.assertIn(f'  {among or name}\n       {why}\n', out)

    def test_a_page_until_the_others_are_with_it(self):
        """Filed now, the back would be a letter of its own."""
        for name in ('ash', 'ash-back', 'birch'):
            self.file(f'inbox/{name}.pdf', b'%PDF-1 ' + name.encode())
        self.cut_short('inbox/*', '--yes', before='_relocate_from_inbox', nth=5)    # two in the preview, birch, the front
        for name in ('inbox/ash-back.pdf', 'documents/ash.pdf'):
            self.assert_waits(name)
        code, out, _err = self.run_cli('inbox/*', '--yes')
        self.assertEqual(code, EXIT_WARNINGS)
        self.assertIn('Filed 1 of 1.', out)
        self.assertEqual(self.undo('1')[0], EXIT_CLEAN)
        self.assertEqual(self.run_cli('inbox/*', '--yes')[0], EXIT_CLEAN)
        self.assertEqual([len(_lib.read_record(record)['meta']['files']) for record in self.records()], [2, 1])

    def test_the_pages_that_are_left_in_a_folder(self):
        self.file('inbox/deed/notes.md', b'---\ntitle: Farm deed\n---\nMine.\n')
        for n in (1, 2, 3):
            self.file(f'inbox/deed/{n}.pdf', f'%PDF-1 page {n}'.encode())
        before = photograph(self.archive)
        self.cut_short('inbox/deed', before='_embed_document_keyword', nth=2)
        self.assertEqual(len(list((self.archive / 'inbox/deed').iterdir())), 2)
        self.assert_waits('inbox/deed')
        self.assert_waits('inbox/deed/3.pdf', among='inbox/deed')
        self.assertEqual((self.undo()[0], photograph(self.archive)), (EXIT_CLEAN, before))
        self.assertEqual(self.run_cli('inbox/deed')[0], EXIT_CLEAN)
        self.assertEqual(len(self.record()['meta']['files']), 3)

    def test_a_scan_with_nearly_the_same_name_does_not(self):
        """The names Windows and scanners give. Each is a thing of its own."""
        for cut, other in (('Image (2)', 'Image'), ('Image', 'Image (2)'), ('scan10', 'scan1'), ('scan1', 'scan10')):
            for what in ('photo', 'letter'):
                with self.subTest(cut=cut, what=what):
                    self.start_again()
                    names = [f'inbox/{name}.jpg' for name in (cut, f'{cut}-back', other, f'{other}-back')]
                    for shade, name in enumerate(names):
                        self.file(name, _png(shade))
                    self.file(f'inbox/{cut}.notes.md', b'---\ntitle: The farm\n---\nMine.\n')
                    # The four of the preview, and then the front, which takes the notes with it.
                    self.cut_short(*names, '--type', what, '--variants', 'one', '--yes',
                                   before='_relocate_from_inbox', nth=6)
                    self.assertEqual([(self.archive / name).exists() for name in names], [False, True, True, True])
                    self.assert_waits(names[1], '--type', what)
                    for name in names[2:]:
                        code, _out, err = self.run_cli(name, '--type', what, '--dry-run')
                        self.assertEqual((name, code), (name, EXIT_CLEAN), err)

    def test_what_he_has_gone_on_with_is_filed_whole(self):
        """He renamed the copy of the front, so there is nothing to put back
        by itself, and the back is in the documents folder with it."""
        for name in ('will', 'will-back'):
            self.file(f'inbox/{name}.pdf', b'%PDF-1 ' + name.encode())
        self.cut_short('inbox/will.pdf', before='_derive_slug')
        self.store.write(self.archive / 'documents/will.pdf', ['His own'])
        self.assertEqual(self.notices('inbox/none.txt', 'x'), [])
        for name, code in (('will-back', EXIT_ERRORS), ('will', EXIT_CLEAN)):
            got, _out, err = self.run_cli(f'documents/{name}.pdf', '--dry-run')
            self.assertEqual((name, got), (name, code), err)


class OneThatCannotBePutBack(CutShortBase):
    """Filing something fails, and so does putting it back as it was."""

    def setUp(self):
        super().setUp()
        self.letters = self.three_letters()
        self.before = photograph(self.archive)
        real = process.process_document

        def fail(root, config, path, **kwargs):
            if path.name == 'birch.txt' and not kwargs['dry_run']:
                self.fail_here()
            return real(root, config, path, **kwargs)
        patch = mock.patch.object(process, 'process_document', fail)
        patch.start()
        self.addCleanup(patch.stop)

    def lose_the_original(self):
        (self.archive / 'inbox/processed/scans/birch.txt').unlink()     # it has nothing to put back
        raise RuntimeError('the disk went away')

    def test_one_of_many(self):
        self.fail_here = self.lose_the_original
        code, out, err = self.run_cli(*self.letters)
        self.assertEqual((code, len(self.records())), (EXIT_FAILURE, 1))
        self.assertIn('could not be put back', out)
        self.assertIn(f'\n{process._UNDO_FIRST}\n', out)
        self.assertEqual(err, f'To put that one back as it was: {_lib.fha_launcher()} undo 2\n')
        self.assertIn(' at inbox/scans/birch.txt (1 of 3 was filed). ', self.notices('inbox/scans/*')[0])
        self.assertEqual(self.undo()[0], EXIT_CLEAN)
        self.assertEqual(self.held()['inbox/scans/birch.txt'], b'letter' * 2)
        self.fail_here = lambda: None
        self.assertEqual(self.run_cli('inbox/scans/*')[0], EXIT_CLEAN)
        self.assert_on_record(self.before)

    def test_one_by_itself(self):
        self.fail_here = self.lose_the_original
        _code, _out, err = self.run_cli('inbox/scans/birch.txt')
        self.assertIn(f'\n{process._UNDO_FIRST}\nTo put that one back as it was: {_lib.fha_launcher()} undo 1\n', err)
        self.assertEqual(len(self.notices('inbox/scans/*')), 1)
        self.assertEqual((self.undo()[0], photograph(self.archive)), (EXIT_CLEAN, self.before))

    def test_nothing_is_said_of_one_that_was(self):
        def go_wrong():
            raise RuntimeError('the disk went away')

        for names, how in ((self.letters, go_wrong), (self.letters[1:2], go_wrong), (self.letters, self.stop)):
            with self.subTest(names=names, how=how.__name__):
                self.start_again()
                self.fail_here = how
                _code, out, err = self.run_cli(*names)
                self.assertNotIn('back as it was', out + err)
                self.assertEqual((self.notices('inbox/scans/*'), self.doctor()[0]), ([], []))

    def stop(self):
        signal.raise_signal(signal.SIGINT)      # Ctrl+C

    def test_one_that_he_stopped_himself(self):
        """Many stop when the one at hand is done. One by itself stops there and then."""
        self.fail_here = self.stop
        with self.assertRaises(KeyboardInterrupt):
            self.run_cli('inbox/scans/birch.txt')
        self.assertEqual(len(self.notices('inbox/scans/*')), 1)
        self.assertEqual((self.undo()[0], photograph(self.archive)), (EXIT_CLEAN, self.before))


class WhatIsNeverHalfDone(CutShortBase):
    def test_a_record_is_whole_or_not_there(self):
        """Half a record would pass for the record of its files."""
        names = self.three_letters()
        before = self.held()
        (self.archive / 'sources/other').mkdir(parents=True)
        with write_dies_partway(self.archive / 'sources/other'):
            self.run_cli(*names, '--yes')
        self.assertEqual(self.held(), before)

    def test_a_page_that_a_source_has_already_is_refused(self):
        self.next_image()
        name = f'documents/letter/lodge-letter_{SID}.pdf'
        self.source(f'files:\n  - file: {name}\n    is_primary: true\n'
                    f'  - file: documents/letter/lodge-letter_{SID}.json\n')
        for path in (name, 'inbox/next/page.pdf'):
            self.store.write(self.file(path, b'%PDF-1 page one of it'), [f'SOURCE: {SID}'])
        before = self.held()
        code, _out, err = self.run_cli('inbox/next')
        self.assertEqual((code, self.held()), (EXIT_ERRORS, before))
        self.assertIn(f'page.pdf already carries SOURCE: {SID}', err)


if __name__ == '__main__':
    unittest.main()
