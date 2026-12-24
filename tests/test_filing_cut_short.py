"""`fha process` with many files, ended part way by a closed window or a power
cut (TOOLING §6). The item it was at stays as it is. The next `fha process` and
`fha doctor` say where its files are now and how to file it, and nothing is
moved, changed or deleted because of what the earlier run left.

Each run here is stopped before every single thing it does to the disk, and
again when that thing is half done. exiftool is played by `InTheFile`, which
writes as exiftool does: the whole new file beside the photo first, and then
over the photo.
"""
import contextlib
import itertools
import json
import os
import re
import shlex
import shutil
import signal
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT))

import _lib
import doctor
import process
from _lib import EXIT_CLEAN, EXIT_ERRORS, EXIT_WARNINGS
from tests.test_atomic_record_writes import write_dies_partway
from tests.test_loose_files import _png
from tests.test_process_batch import BatchBase
from tests.test_process_more_and_people import SID, THOMAS

MARK = b'\nKEYWORDS '
EVERY = '"inbox/scans/*"' if os.name == 'nt' else "'inbox/scans/*'"         # as a command is printed here


class Cut(BaseException):
    """The power goes: no code of the run comes after it."""


class InTheFile:
    """Keywords in the file's own bytes."""

    def read(self, path):
        words = Path(path).read_bytes().partition(MARK)[2]
        return json.loads(words) if words else []

    def write(self, path, words):
        body = Path(path).read_bytes().partition(MARK)[0]
        Path(path).write_bytes(body + (MARK + json.dumps(words).encode() if words else b''))

    def embed(self, path, sid, extra_keywords=None, **_k):
        self.write(path, [*self.read(path), *([f'SOURCE: {sid}'] if sid else []), *(extra_keywords or [])])

    def remove(self, path, sid, extra_keywords=None, **_k):
        gone = {f'SOURCE: {sid}', *(extra_keywords or [])}
        self.write(path, [w for w in self.read(path) if w not in gone])

    def half_embed(self, path, *args, **kwargs):
        """The whole new file is beside the photo, and half of it is in the photo."""
        old = path.read_bytes()
        tmp = path.with_name(path.name + '_exiftool_tmp')
        tmp.write_bytes(old)
        self.embed(tmp, *args, **kwargs)
        new = tmp.read_bytes()
        path.write_bytes(new[:len(old) // 2] + b'?' * (len(old) - len(old) // 2))

    def embed_untidied(self, path, *args, **kwargs):
        """The photo is written, and the new file is still beside it."""
        self.embed(path, *args, **kwargs)
        path.with_name(path.name + '_exiftool_tmp').write_bytes(path.read_bytes())


def half_copy(source, dest, **_k):
    Path(dest).write_bytes(Path(source).read_bytes()[:20])


class CutShortBase(BatchBase):
    def setUp(self):
        super().setUp()
        own = Path(self._tmp.name, 'temp')      # a run that is stopped may leave a safety copy there
        own.mkdir()
        self.store = InTheFile()
        for where, name, fake in (
                (tempfile, 'tempdir', str(own)),
                (process, '_run_exiftool_read_keywords', self.store.read),
                (process, '_run_exiftool_embed_source', self.store.embed),
                (process, '_run_exiftool_remove_source', self.store.remove),
                (_lib, 'read_many_keywords', lambda paths, **_k: {p: self.store.read(p) for p in paths})):
            patch = mock.patch.object(where, name, fake)
            patch.start()
            self.addCleanup(patch.stop)

    def bytes_of_all(self):
        """Every file he has, with its bytes."""
        return {p.relative_to(self.archive).as_posix(): p.read_bytes()
                for p in self.archive.rglob('*') if p.is_file() and '.cache' not in p.parts
                and p.suffix != '.tmp'}                 # hidden, and no program reads it

    def notes(self):
        return list((self.archive / '.cache').glob('filing-*'))

    def notice(self, *argv):
        """What a run says of an earlier one, without the rest of its warnings."""
        said = re.search(r'WARNING: A filing that started .*? is not said again\.\n', self.run_cli(*argv)[2], re.S)
        return said.group() if said else ''

    def cut_at(self, number, half, *argv, only=None):
        """File until the disk is written to for the `number`th time (or that
        step of process.py, `only`, comes for the `number`th time), and stop
        there: before that, with it `half` done, or before it is `tidied` up
        after. Returns what it was doing, or None when the run ended first."""
        count, cut = itertools.count(1), []
        halves = {('half', 'copy2'): half_copy, ('half', '_run_exiftool_embed_source'): self.store.half_embed,
                  ('untidied', '_run_exiftool_embed_source'): self.store.embed_untidied}

        def cutting(name, real):
            def step(*args, **kwargs):
                if cut:
                    raise Cut
                if only in (None, name) and next(count) == number:
                    cut.append(name)
                    if half:
                        halves[half, name](*args, **kwargs)
                    raise Cut
                return real(*args, **kwargs)
            return step
        with contextlib.ExitStack() as stack:
            for where, name in {(os, 'rename'), (os, 'replace'), (os, 'unlink'), (os, 'mkdir'), (os, 'rmdir'),
                                (shutil, 'copy2'), (process, only or '_run_exiftool_embed_source')}:
                stack.enter_context(mock.patch.object(where, name, cutting(name, getattr(where, name))))
            try:
                self.run_cli(*argv, '--yes')
            except Cut:
                pass
        process._RUN = None
        for note in self.notes():               # every later run has another number
            note.rename(note.with_name('filing-1.json'))
        return cut[0] if cut else None

    def lines(self, said):
        return re.findall(r'^  (\S.*?): (.*)$', said, re.M)

    def as_told(self, said):
        """Move things as the lines say, and nothing else."""
        aside = self.archive.parent / 'aside'
        aside.mkdir(exist_ok=True)
        for name, what in self.lines(said):
            path = self.archive / name
            if what.startswith('it may be the only whole one'):     # he looks, and it is the good one
                shutil.copy2(path, path.with_name(path.name.removesuffix('_exiftool_tmp')))
                path.rename(aside / path.name)
            elif what.endswith('so delete it'):
                path.unlink()
            elif what.startswith(('a copy of', 'where the copy of')) or what.endswith('so move the two together'):
                path.rename(aside / path.name)
        for name, what in self.lines(said):
            if own := re.match(r'(?:the original of|this is) (.*)', what):
                (self.archive / own[1]).parent.mkdir(parents=True, exist_ok=True)
                (self.archive / name).rename(self.archive / own[1])

    def next_image(self):
        """A source with one image of a film, and a captured folder with the next."""
        name = f'documents/letter/lodge-letter_{SID}.json'
        self.file(name, b'{"image": {"dgs": "8000011", "imageNumber": 11}}')
        self.source(f'files:\n  - file: {name}\n    is_primary: true\n')
        self.file('inbox/next/notes.md', f'---\ntitle: Page two\nattach_to: {SID}\n---\nMine.\n'.encode())
        self.file('inbox/next/data.json', b'{"image": {"dgs": "8000011", "imageNumber": 12}}')


class EveryStep(CutShortBase):
    def every_step(self, make, *argv, says=True):
        """Stop at each step in turn. He runs the same command again and says yes,
        and it leaves alone what is half done. What it says is checked against the
        archive, then done, and the item has to be filed by it."""
        seen, said_something = set(), 0
        for number in itertools.count(1):
            for half in (False, 'half', 'untidied'):
                self.setUp()
                make()
                before = self.bytes_of_all()
                doing = self.cut_at(number, half, *argv)
                if doing is None:
                    self.assertEqual(said_something > 0, says)
                    return seen
                with self.subTest(number=number, doing=doing, half=half):
                    said_something += bool(self.say_and_do(before, *argv))
                seen.add((doing, half))
                if doing != '_run_exiftool_embed_source' and (half or doing != 'copy2'):
                    break

    def say_and_do(self, before, *argv):
        after = self.bytes_of_all()
        said = self.notice(*argv, '--yes')
        if said:
            self.assertEqual(self.bytes_of_all(), after)
            self.named(said, before, after)
            self.as_told(said)
            rc, out, err = self.run_cli(*self.commands(said)[0], '--yes')
            self.assertEqual((rc, self.notice(*argv)), (EXIT_CLEAN, ''), out + err)
            self.assertEqual([name for name in self.bytes_of_all() if re.match('inbox/(?!processed/)', name)], [])
        self.assertTrue(self.on_record(), said)
        self.assertEqual(self.notes(), [])
        self.nothing_lost(before)
        return said

    def on_record(self):
        """A source lists every file there is in the library, and each one it lists is
        there. (The words of a notes file are in the record.)"""
        listed = {entry['file'] for record in self.records()
                  for entry in _lib.read_record(record)['meta'].get('files') or []}
        there = {name for name in self.bytes_of_all()
                 if name.startswith(('documents/', 'photos/')) and not name.endswith('.notes.md')}
        return bool(self.records()) and listed == there

    def named(self, said, before, after):
        """Every file that is not as it was is named, and every name is right."""
        for name in {*before, *after}:
            if before.get(name) != after.get(name):
                self.assertIn(name, said)
        for name, what in self.lines(said):
            if not name.startswith('The other '):
                self.assertEqual(name in after, 'not there' not in what, name)
        # Only a photo with no untouched original has to be looked at first.
        self.assertEqual('First find out whether' in said, 'it may be the only whole one' in said)

    def commands(self, said):
        return [shlex.split(line.strip())[2:] for line in said.splitlines() if ' process ' in line and line[:2] == '  ']

    def nothing_lost(self, before):
        """Each picture and letter he had is still there whole, with or without keywords."""
        now = {held.partition(MARK)[0] for held in self.bytes_of_all().values()}
        words = '\n'.join(record.read_text(encoding='utf-8') for record in self.records())
        for name, held in before.items():
            if not name.startswith('sources/'):
                kept = held.partition(MARK)[0] in now
                self.assertTrue(kept or name.endswith('notes.md') and 'Mine.' in words, name)

    def test_the_command_for_it_keeps_what_holds_for_it(self):
        """The pile passes `--variants` over for a letter, which by itself is refused with it."""
        for names, typed, only in ((['will.pdf', 'elm.pdf'], ['--physical-location', 'Aunt Ruth'], 'Aunt Ruth'),
                                   (['farm.png', 'elm.png'], ['--dest', 'Farm'], None)):
            with self.subTest(names[0]):
                self.setUp()
                for number, name in enumerate(names):
                    self.file(f'inbox/{name}', b'%PDF-1 ' + name.encode() if name.endswith('pdf') else _png(number))
                before = self.bytes_of_all()
                self.cut_at(1, False, *(f'inbox/{name}' for name in names), '--date', '1901', '--variants', 'one',
                            *typed, only='_write_new_record')
                self.answer = 'n'
                said = self.notice('inbox/*')
                self.as_told(said)
                self.assertEqual(self.bytes_of_all(), before)
                rc, _out, err = self.run_cli(*self.commands(said)[0])
                self.assertEqual(rc, EXIT_CLEAN, err)
                meta = self.record()['meta']
                self.assertEqual((str(meta['source_date']), (meta.get('physical_location') or {}).get('holder')),
                                 ('1901', only))
                self.assertEqual(meta['files'][0]['file'].startswith('photos/Farm/'), only is None)

    def test_a_photo_with_notes(self):
        def make():
            self.person()
            self.file('inbox/scans/farm.png', _png(1))
            self.file('inbox/scans/farm.notes.md', b'---\ntitle: The farm\n---\nMine.\n')
        self.every_step(make, 'inbox/scans/*', '--people', THOMAS)

    def test_a_photo_where_it_lies(self):
        def make():
            self.person()
            self.store.write(self.file('photos/Trip/farm.png', _png(1)), ['Hartley farm'])
        self.assertIn(('_run_exiftool_embed_source', 'untidied'), self.every_step(make, 'photos/Trip/*', '--people', THOMAS))

    def test_the_variations_of_one_photo(self):
        def make():
            self.file('inbox/IMG_5.png', _png(1))
            self.file('inbox/IMG_5-back.png', _png(2))
        self.every_step(make, 'inbox/*', '--variants', 'one')

    def test_the_variations_of_one_photo_where_they_lie(self):
        def make():
            self.file('photos/Trip/IMG_5.png', _png(1))
            self.file('photos/Trip/IMG_5-back.png', _png(2))
        self.every_step(make, 'photos/Trip/*', '--variants', 'one')

    def test_a_letter_with_its_back_and_notes(self):
        def make():
            self.file('inbox/letter.pdf', b'%PDF-1 the front of it')
            self.file('inbox/letter-back.pdf', b'%PDF-1 the back of it')
            self.file('inbox/letter.notes.md', '\ufeff---\r\ntitle: A letter\r\n---\r\nMine.\n'.encode())
        self.every_step(make, 'inbox/*', '--type', 'letter')

    def test_a_letter_in_his_documents_folder(self):
        def make():
            self.file('documents/Ada/letter.pdf', b'%PDF-1 the front of it')
            self.file('documents/Ada/letter-back.pdf', b'%PDF-1 the back of it')
        self.every_step(make, 'documents/Ada/*')

    def test_a_captured_folder(self):
        def make():
            self.file('inbox/deed/notes.md', b'---\ntitle: Farm deed\nsource_type: land-record\n---\nMine.\n')
            self.file('inbox/deed/one.pdf', b'%PDF-1 page one of it')
            self.file('inbox/deed/two.txt', b'two')
            self.file('inbox/deed/farm.png', _png(1))
        self.every_step(make, 'inbox/*')

    def test_a_captured_folder_of_photos(self):
        def make():
            self.file('inbox/reunion/notes.md', b'---\ntitle: The reunion\n---\nMine.\n')
            self.file('inbox/reunion/table.png', _png(1))
            self.file('inbox/reunion/porch.png', _png(2))
        self.every_step(make, 'inbox/*')

    def test_a_capture_that_joins_a_source_whose_file_moves_with_it(self):
        def make():
            self.next_image()
            self.file('inbox/next/page.pdf', b'%PDF-1 the next page of it')
        self.every_step(make, 'inbox/*')

    def test_notes_whose_file_is_kept_elsewhere(self):
        def make():
            self.file('inbox/will.notes.md',
                      b'---\ntitle: A will\nasset_elsewhere: true\nasset_path: the courthouse\n---\nMine.\n')
        self.every_step(make, 'inbox/*', says=False)


class WhatHeIsTold(CutShortBase):
    """One letter of three is filed. The next was cut short with only its
    record still to be written."""

    def setUp(self):
        super().setUp()
        self.three_letters()
        self.file('inbox/scans/birch.notes.md', b'---\ntitle: The birch\n---\nMine.\n')
        self.cut_at(2, False, 'inbox/scans/*', '--type', 'letter', only='_write_new_record')
        [self.note] = self.notes()
        self.sid = json.loads(self.note.read_text(encoding='utf-8'))['source_id']
        self.copy = self.archive / f'documents/letter/the-birch_{self.sid}.txt'
        self.kept = self.archive / 'inbox/processed/scans/birch.txt'
        self.answer = 'n'

    def doctor(self):
        """What doctor says of it, and its whole report."""
        config = _lib.load_fha_yaml(self.archive) | {'capture_staging': str(self.archive.parent / 'captures')}
        result = doctor.run_doctor(self.archive, config)
        return [c for c in result.data['checks'] if c['id'] == 'filing'], '\n'.join(result.data['lines'])

    def test_the_words(self):
        fha, root = f'{_lib.fha_launcher()} process', f'--root {_lib.shell_quote(str(self.archive))}'
        said = self.notice('inbox/scans/cedar.txt', '--dry-run')
        self.assertEqual(re.sub(r'(today|on \S+) at \d\d:\d\d', 'THEN', said), f'''\
WARNING: A filing that started THEN was cut short at inbox/scans/birch.txt, with 1 of 3 filed. \
That one was not put back, and it has no record yet. This is where its files are now:
  inbox/processed/scans/birch.txt: the original of inbox/scans/birch.txt
  documents/letter/the-birch_{self.sid}.txt: a copy of inbox/scans/birch.txt
  inbox/processed/scans/birch.notes.md: the original of inbox/scans/birch.notes.md
  documents/birch.notes.md: a copy of inbox/scans/birch.notes.md
Move each file back to where it was, under the name it had, and the copies to a folder outside your archive. \
Then file it with:
  {fha} inbox/scans/birch.txt --type letter {root}
For the others that still wait, run the whole command again:
  {fha} {EVERY} --type letter {root}
If you have dealt with it another way, delete .cache/{self.note.name}, and this is not said again.
''')
        [check], report = self.doctor()
        self.assertEqual((check['status'], check['detail'] in said, check['next_step'] in said), ('warn', True, True))
        for line in said.removeprefix('WARNING: ').splitlines():
            self.assertIn(line, report)

    def test_a_run_does_what_it_would_without_it(self):
        def run(argv):
            rc, out, _err = self.run_cli(*argv)
            return rc, re.sub(r's-\w{10}', 'ID', out)
        with_it = {}
        runs = [('inbox/scans/cedar.txt', '--dry-run'), ('inbox/scans/*', '--dry-run'),
                ('inbox/scans/*', 'inbox/none.txt', '--dry-run'), ('inbox/none.txt',), ('inbox/scans/*',)]
        for argv in runs:
            self.assertIn('was cut short', self.notice(*argv))
            with_it[argv] = run(argv)
        self.note.unlink()
        self.assertEqual(with_it, {argv: run(argv) for argv in runs})

    def test_whatever_he_did_since_it_touches_nothing(self):
        """And the words are about what is there now."""
        inbox = 'inbox/scans/birch.txt'

        def another_letter():
            self.copy.write_bytes(b'an older letter of his')

        def read_only():
            self.copy.chmod(0o444)
            self.addCleanup(self.copy.chmod, 0o644)

        def the_original_back():
            shutil.copy2(self.kept, self.archive / inbox)

        def both_gone():
            self.copy.unlink()
            self.kept.unlink()
        for did, words in ((another_letter, f'inbox/processed/scans/birch.txt: the original of {inbox}\n'),
                           (read_only, f'.txt: a copy of {inbox}\n'),
                           (the_original_back, f'{inbox}: where it was\n'),
                           (both_gone, f'{inbox}: not there, and not where it was going\n')):
            with self.subTest(did.__name__):
                self.setUp()
                did()
                before = self.bytes_of_all()
                for argv in ((inbox, '--dry-run'), (inbox,), ('inbox/scans/*',)):
                    self.assertIn(words, self.notice(*argv))
                self.assertIn(words, self.doctor()[1])
                self.assertEqual(self.bytes_of_all(), before)

    def test_nothing_is_said_once_it_is_settled(self):
        def he_wrote_the_record_himself():
            self.file(f'sources/letter/birch_{self.sid}.md', f'---\nid: {self.sid}\ntitle: A letter\n---\n'.encode())

        def he_put_it_back():
            for kept in (self.kept, self.kept.with_name('birch.notes.md')):
                kept.rename(self.archive / 'inbox/scans' / kept.name)
            self.copy.unlink()
            (self.archive / 'documents/birch.notes.md').unlink()

        def he_filed_the_copy_under_another_id():
            self.filed_letter()
            self.copy.rename(self.archive / 'documents/letter/birch.txt')
            self.assertEqual(self.run_process(SID, '--more', 'documents/letter/birch.txt', 'x')[0], EXIT_CLEAN)
        for did in (he_wrote_the_record_himself, he_put_it_back, he_filed_the_copy_under_another_id):
            with self.subTest(did.__name__):
                self.setUp()
                did()
                self.assertEqual((self.notice('inbox/scans/*', '--dry-run'), self.notes()), ('', [self.note]))
                self.assertEqual((self.doctor()[0], self.notes()), ([], [self.note]))
                self.assertEqual((self.notice('inbox/scans/*'), self.notes()), ('', []))

    def test_what_is_passed_over(self):
        held = json.loads(self.note.read_text(encoding='utf-8'))
        for name, text in (
                ('its run is still going', json.dumps(held | {'pid': os.getppid(), 'started_at': time.time()})),
                ('cut off half way', json.dumps(held)[:80]), ('not a note', '{"pid": 1}'), ('empty', '')):
            with self.subTest(name):
                self.note.write_text(text, encoding='utf-8')
                self.assertEqual((self.notice('inbox/scans/*'), self.doctor()[0]), ('', []))
                self.assertEqual(self.note.read_text(encoding='utf-8'), text)
        with self.subTest('a copy of the archive without its files'):
            self.note.write_text(json.dumps(held), encoding='utf-8')
            self.file('WORKING_COPY')
            self.assertEqual((self.notice('inbox/scans/*'), self.doctor()[0]), ('', []))

    def test_a_copy_of_the_archive_looks_at_its_own_files(self):
        first, before = self.archive, self.bytes_of_all()
        self.archive = first.parent / 'a copy'
        shutil.copytree(first, self.archive)
        (self.archive / 'documents/letter' / self.copy.name).unlink()
        said = self.notice('inbox/scans/*')
        self.assertIn('inbox/processed/scans/birch.txt: ', said)
        self.assertNotIn(self.copy.name, said)
        self.archive = first
        self.assertEqual(self.bytes_of_all(), before)


class TheNote(CutShortBase):
    def test_it_goes_when_the_run_ends_unless_an_item_could_not_be_put_back(self):
        seen, real = [], process._run_batch_item

        def look(args, item, *, dry_run, **kwargs):
            if dry_run:
                self.assertEqual(self.notes(), [])
                return real(args, item, dry_run=dry_run, **kwargs)
            [note] = self.notes()
            note = json.loads(note.read_text(encoding='utf-8'))
            seen.append((note['item'], note['done'], note['total'], note['command']))
            if item.path.name == 'birch.txt':
                return how(item)
            return real(args, item, dry_run=dry_run, **kwargs)

        def not_filed(item):
            item.why = 'the disk is full'
            return EXIT_ERRORS

        def not_put_back(item):
            item.path.unlink()
            return not_filed(item)

        def stopped(item):
            signal.raise_signal(signal.SIGINT)
            return not_filed(item)
        for how, count in ((not_filed, 3), (not_put_back, 2), (stopped, 2)):
            with self.subTest(how.__name__):
                self.setUp()
                self.three_letters()
                seen.clear()
                with mock.patch.object(process, '_run_batch_item', look):
                    # The place of his archive on this computer is not written down.
                    self.run_cli(str(self.archive / 'inbox' / 'scans' / '*'), '--type', 'letter')
                command = f'{_lib.fha_launcher()} process {EVERY} --type letter'
                self.assertEqual(seen, [('inbox/scans/ash.txt', 0, 3, command), ('inbox/scans/birch.txt', 1, 3, command),
                                        ('inbox/scans/cedar.txt', 1, 3, command)][:count])
                self.assertEqual(len(self.notes()), how is not_put_back)

    def test_when_the_last_one_was_cut_short_there_are_no_others(self):
        self.cut_at(3, False, *self.three_letters(), only='_write_new_record')
        self.answer = 'n'
        said = self.notice('inbox/none.txt')
        self.assertIn('cut short at inbox/scans/cedar.txt, with 2 of 3 filed', said)
        self.assertNotIn('For the others', said)

    def test_it_has_no_path_of_this_computer(self):
        self.person()
        self.file('inbox/scans/farm.png', _png(1))
        self.file('inbox/scans/farm.notes.md', b'---\ntitle: The farm\n---\nMine.\n')
        self.cut_at(1, False, str(self.archive / 'inbox' / 'scans' / '*'), '--people', THOMAS, only='_write_new_record')
        [note] = self.notes()
        self.assertNotIn(Path(self._tmp.name).name, note.read_text(encoding='utf-8'))

    def test_another_picture_under_the_name_of_the_copy(self):
        self.file('inbox/farm.png', _png(1))
        self.file('inbox/barn.png', _png(2))
        self.cut_at(1, False, 'inbox/farm.png', 'inbox/barn.png', only='_run_exiftool_embed_source')
        self.file('photos/_from-archive/farm.png', _png(3))
        before = self.bytes_of_all()
        self.answer = 'n'
        self.assertIn('photos/_from-archive/farm.png: where the copy of inbox/farm.png was going, but not the same '
                      'file, so look at it before you move it\n', self.notice('inbox/*'))
        self.assertEqual(self.bytes_of_all(), before)

    def test_a_copy_he_moved_to_another_folder(self):
        self.file('inbox/farm.png', _png(1))
        self.file('inbox/barn.png', _png(2))
        self.cut_at(1, False, 'inbox/farm.png', 'inbox/barn.png', only='_write_new_record')
        (self.archive / 'photos/Farm').mkdir()
        (self.archive / 'photos/_from-archive/farm.png').rename(self.archive / 'photos/Farm/farm.png')
        self.catalog('photos/Farm/farm.png')
        self.answer = 'n'
        self.assertIn('photos/Farm/farm.png: a copy of inbox/farm.png\n', self.notice('inbox/*'))

    def test_a_page_waits_until_the_others_are_with_it(self):
        """Filed now, the back would be a letter of its own."""
        for name in ('ash', 'ash-back', 'birch'):
            self.file(f'inbox/{name}.pdf', b'%PDF-1 ' + name.encode())
        self.cut_at(5, False, 'inbox/*', only='_relocate_from_inbox')       # two in the preview, and birch, and the front
        [note] = self.notes()
        before = self.bytes_of_all()
        why = (f'the filing of inbox/ash.pdf was cut short, and this is only some of its files. Filed now, this would '
               f'be a source without the others. Put them back as said above first, or, if you have dealt with it '
               f'another way, delete .cache/{note.name}.')
        for name in ('inbox/ash-back.pdf', 'documents/ash.pdf'):
            rc, _out, err = self.run_cli(name)
            self.assertEqual((rc, self.bytes_of_all()), (EXIT_ERRORS, before))
            self.assertIn(f'ERROR: {why} Nothing was changed.', err)
        self.assertIn('as `fha doctor` says first', self.run_process('inbox/ash-back.pdf')[2])      # the workbench
        rc, out, _err = self.run_cli('inbox/*', '--yes')
        self.assertEqual(rc, EXIT_WARNINGS)
        self.assertIn(f'  inbox/ash-back.pdf\n       {why}\n', out)
        self.assertIn('Filed 1 of 1.', out)
        note.unlink()
        self.assertEqual(self.run_cli('inbox/ash-back.pdf')[0], EXIT_CLEAN)

    def test_a_scan_with_nearly_the_same_name_does_not_wait(self):
        """The names Windows and scanners give. Each is a thing of its own."""
        for cut, other in (('Image (2)', 'Image'), ('Image', 'Image (2)'), ('scan10', 'scan1'), ('scan1', 'scan10')):
            for what in ('photo', 'letter'):
                with self.subTest(cut=cut, what=what):
                    self.setUp()
                    names = [f'inbox/{name}.jpg' for name in (cut, f'{cut}-back', other, f'{other}-back')]
                    for shade, name in enumerate(names):
                        self.file(name, _png(shade))
                    self.file(f'inbox/{cut}.notes.md', b'---\ntitle: The farm\n---\nMine.\n')
                    # The four of the preview, and then the front, which takes the notes with it.
                    self.cut_at(6, False, *names, '--type', what, '--variants', 'one', only='_relocate_from_inbox')
                    self.assertEqual([(self.archive / name).exists() for name in names], [False, True, True, True])
                    for name, rc in zip(names[1:], (EXIT_ERRORS, EXIT_CLEAN, EXIT_CLEAN), strict=True):
                        got, _out, err = self.run_cli(name, '--type', what, '--dry-run')
                        self.assertEqual((name, got, 'this is only some of its files' in err),
                                         (name, rc, rc != EXIT_CLEAN))

    def test_what_lies_together_does_not_wait(self):
        """Any photo of a set stands for the set, and the front of a letter for the letter."""
        for name in ('farm', 'farm-back'):
            self.file(f'inbox/{name}.png', _png(len(name)))
        self.file('inbox/farm.notes.md', b'---\ntitle: The farm\n---\nMine.\n')
        self.cut_at(1, False, 'inbox/farm.png', 'inbox/farm-back.png', '--variants', 'one', only='_write_new_record')
        for name in ('farm', 'farm-back'):
            rc, out, err = self.run_cli(f'photos/_from-archive/{name}.png', '--variants', 'one', '--dry-run')
            self.assertEqual((name, rc), (name, EXIT_CLEAN), err)
            self.assertIn('/the-farm_s-', out)
        self.setUp()
        for name in ('will', 'will-back'):
            self.file(f'inbox/{name}.pdf', b'%PDF-1 ' + name.encode())
        self.cut_at(2, False, 'inbox/will.pdf', 'inbox/will-back.pdf', only='_derive_slug')     # after the preview's
        for name, rc in (('will', EXIT_CLEAN), ('will-back', EXIT_ERRORS)):
            got, _out, err = self.run_cli(f'documents/{name}.pdf', '--dry-run')
            self.assertEqual((name, got), (name, rc), err)

    def test_a_page_that_is_left_when_he_filed_the_other(self):
        self.file('inbox/will.pdf', b'%PDF-1 the front')
        self.file('inbox/will-back.pdf', b'%PDF-1 the back')
        self.file('inbox/zoo.pdf', b'%PDF-1 another')
        self.cut_at(1, False, 'inbox/*', only='_write_new_record')
        [folder] = (self.archive / 'documents/other').iterdir()
        [front] = (path for path in folder.iterdir() if 'back' not in path.name)
        self.store.write(front, [])
        front.rename(self.archive / 'documents/will.pdf')
        self.filed_letter()
        self.assertEqual(self.run_process(SID, '--more', 'documents/will.pdf', 'x')[0], EXIT_CLEAN)
        self.answer = 'n'
        self.assertIn('inbox/processed/will-back.pdf: the original of inbox/will-back.pdf', self.notice('inbox/*'))

    def test_a_record_is_whole_or_not_there(self):
        """Half a record would pass for the record of its files."""
        names = self.three_letters()
        before = self.bytes_of_all()
        (self.archive / 'sources/other').mkdir(parents=True)
        with write_dies_partway(self.archive / 'sources/other'):
            self.run_cli(*names, '--yes')
        self.assertEqual(self.bytes_of_all(), before)


class AFolderThatJoinsASource(CutShortBase):
    def test_a_page_he_put_back_or_added_himself_is_settled(self):
        """With the id of that source in it or not: it is where it was, or on record."""
        self.next_image()
        self.file('inbox/next/page.pdf', b'%PDF-1 the next page of it')
        self.cut_at(2, False, 'inbox/*', only='write_text_exact_atomic')        # the first is the note
        self.answer = 'n'
        page = next(name for name, what in self.lines(self.notice('inbox/*')) if what == 'this is inbox/next/page.pdf')
        [record] = self.records()
        text = record.read_text(encoding='utf-8')
        record.write_text(text.replace('files:\n', f'files:\n  - file: {page}\n'), encoding='utf-8')
        self.assertNotIn('page.pdf', self.notice('inbox/*'))
        (self.archive / page).rename(self.archive / 'documents/elsewhere.pdf')
        said = self.notice('inbox/*')
        self.assertNotIn('page.pdf', said)
        self.assertIn('this is inbox/next/data.json', said)
        (self.archive / 'documents/elsewhere.pdf').rename(self.archive / page)
        record.write_text(text, encoding='utf-8')
        self.as_told(self.notice('inbox/*'))
        self.assertEqual(self.store.read(self.archive / 'inbox/next/page.pdf'), [f'SOURCE: {SID}'])
        self.assertEqual(self.notice('inbox/*'), '')

    def test_a_page_that_source_has_already_is_refused(self):
        self.next_image()
        name = f'documents/letter/lodge-letter_{SID}.pdf'
        self.source(f'files:\n  - file: {name}\n    is_primary: true\n'
                    f'  - file: documents/letter/lodge-letter_{SID}.json\n')
        for path in (name, 'inbox/next/page.pdf'):
            self.store.write(self.file(path, b'%PDF-1 page one of it'), [f'SOURCE: {SID}'])
        before = self.bytes_of_all()
        rc, _out, err = self.run_cli('inbox/next')
        self.assertEqual((rc, self.bytes_of_all()), (EXIT_ERRORS, before))
        self.assertIn(f'page.pdf already carries SOURCE: {SID}', err)


if __name__ == '__main__':
    unittest.main()
