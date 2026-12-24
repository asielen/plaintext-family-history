"""`fha process` with several files at once: one preview, one yes, each item
filed in turn, and a failure that touches only its own item (TOOLING §6).

No exiftool is run: the keyword seams are the in-memory `FakePhotoStore`, and
the one read of the whole batch is counted here.
"""
import argparse
import contextlib
import io
import os
import re
import shlex
import signal
import sqlite3
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT))

import _lib
import process
from _lib import EXIT_CLEAN, EXIT_ERRORS, EXIT_FAILURE, EXIT_WARNINGS, link_field_refs, picture_fingerprint
from tests.test_loose_files import _png
from tests.test_process_more_and_people import THOMAS, Base


FHA = _lib.fha_launcher()       # a bare `fha` is refused by PowerShell
QUOTE = '"' if os.name == 'nt' else "'"


class BatchBase(Base):
    def setUp(self):
        super().setUp()
        self.reads, self.indexed, self.asked = [], [], []
        self.answer = 'y'
        self.at_keyboard = True
        for name, fake in (
                ('_read_many_keywords', self.read_many),
                ('print_index_after_write', lambda *a, **k: self.indexed.append(a)),
                ('_stdin_is_interactive', lambda: self.at_keyboard),
                ('_prompt', self.ask)):
            patch = mock.patch.object(process, name, fake)
            patch.start()
            self.addCleanup(patch.stop)

    def read_many(self, paths):
        self.reads.append(list(paths))
        return {p: self.store.read(p) for p in paths}

    def ask(self, question):
        self.asked.append(question)
        if self.answer is None:
            raise EOFError
        return self.answer

    def run_cli(self, *argv):
        parser = argparse.ArgumentParser()
        process._add_arguments(parser)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = process._cmd_process(parser.parse_args([*argv, '--root', str(self.archive)]))
        self.assertIsNone(process._RUN)
        return int(rc), out.getvalue(), err.getvalue()

    @property
    def root(self):
        """How each command that is printed ends, as he types a `--root` here."""
        return f' --root {_lib.shell_quote(str(self.archive))}`'

    def tree(self):
        return sorted(p.relative_to(self.archive).as_posix() for p in self.archive.rglob('*')
                      if p.is_file() and '.cache' not in p.parts)

    def records(self):
        return sorted((self.archive / 'sources').rglob('*.md'))

    def catalog(self, *names):
        """A photo catalog that knows these photos."""
        db = self.archive / '.cache' / 'photos.sqlite'
        db.parent.mkdir(exist_ok=True)
        with contextlib.closing(sqlite3.connect(db)) as conn, conn:
            conn.execute('CREATE TABLE photos(path TEXT PRIMARY KEY, size INTEGER, fingerprint TEXT)')
            conn.executemany('INSERT INTO photos VALUES (?, ?, ?)', [
                (name, (self.archive / name).stat().st_size, picture_fingerprint(self.archive / name))
                for name in names])

    def link(self, name):
        """Make this folder of the archive a link to a folder outside it, as
        with a library on a mapped drive."""
        real, link = self.archive.parent / f'his {name}', self.archive / name
        link.rename(real)
        try:
            os.symlink(real, link, target_is_directory=True)
        except OSError:
            if sys.platform != 'win32':
                raise
            import _winapi
            _winapi.CreateJunction(str(real), str(link))
        self.addCleanup(lambda: os.unlink(link) if link.is_symlink() else os.rmdir(link))
        return real

    def three_letters(self):
        for n, name in enumerate(('ash', 'birch', 'cedar')):
            self.file(f'inbox/scans/{name}.txt', b'letter' * (n + 1))
        return [f'inbox/scans/{name}.txt' for name in ('ash', 'birch', 'cedar')]


class OnePreviewOneYes(BatchBase):
    def test_files_photos_and_a_capture_folder_go_in_on_one_yes(self):
        self.file('inbox/scans/ash.txt')
        self.file('inbox/scans/farm.png', _png(1))
        self.file('inbox/deed/notes.md', b'---\ntitle: Farm deed\nsource_type: land-record\n---\nMine.\n')
        self.file('inbox/deed/one.txt', b'one')
        self.file('inbox/deed/two.txt', b'two')
        rc, out, err = self.run_cli('inbox/scans/*', 'inbox/deed')
        self.assertEqual(rc, EXIT_CLEAN, err)
        self.assertEqual(len(self.asked), 1)
        self.assertIn('these 3 items', self.asked[0])
        for said in ('ash (other)', 'farm (photo)', 'Farm deed (land-record)', 'inbox/deed (2 files)',
                     'goes to photos/_from-archive/farm.png', 'Filed 3 of 3.'):
            self.assertIn(said, out)
        self.assertEqual(len(self.records()), 3)
        self.assertFalse((self.archive / 'inbox/deed').exists())
        self.assertTrue((self.archive / 'inbox/processed/scans/ash.txt').is_file())

    def test_a_name_with_accents_keeps_them_in_the_title(self):
        self.file("inbox/Zoë's letter, Łódź.txt")
        _rc, out, _err = self.run_cli('inbox/*')
        self.assertIn("a new source: zoë's letter łódź (other)", out)
        [record] = self.records()
        self.assertRegex(record.name, r'^zoe-s-letter-lodz_s-\w{10}\.md$')
        self.assertIn("title: zoë's letter łódź\n", record.read_text(encoding='utf-8'))

    def test_the_preview_names_the_very_ids_that_are_filed(self):
        _rc, out, _err = self.run_cli(*self.three_letters())
        for record in self.records():
            sid = record.stem.rsplit('_', 1)[1]
            self.assertIn(f'_{sid}.txt', out.split('Filed 3')[0].split('1 of 3')[0])

    def test_it_says_when_what_is_given_for_all_replaces_what_the_notes_say(self):
        self.file('inbox/deed.pdf', b'%PDF-1 a deed')
        self.file('inbox/deed.notes.md', b'---\nsource_date: 1888-04-02\nsource_type: land-record\n'
                                         b'physical_location:\n  holder: Aunt Ada\n---\nMine.\n')
        self.file('inbox/will.pdf', b'%PDF-1 a will')
        self.file('inbox/will.notes.md', b'---\nsource_date: about 1910\nsource_type: letter\n---\nMine.\n')
        given = ['--date', '1910~', '--type', 'letter', '--physical-location', 'Aunt Ruth']
        _rc, out, _err = self.run_cli('inbox/*', *given, '--dry-run')
        deed, will = out.split('2. inbox/will.pdf')
        for said in ('its notes say 1888-04-02, and --date makes that 1910~',
                     'its notes say land-record, and --type makes that letter',
                     'its notes say Aunt Ada, and --physical-location makes that Aunt Ruth'):
            self.assertIn(said, deed)
        self.assertNotIn('its notes say', will)
        self.assertEqual(self.run_cli('inbox/*', *given, '--yes')[0], EXIT_CLEAN)
        deed, will = (r.read_text(encoding='utf-8').rsplit('Mine.\n', 1)[1] for r in self.records())
        self.assertEqual((deed, will), ('\nsource_date: 1888-04-02\n\nsource_type: land-record\n\n'
                                        'physical_location:\n  holder: Aunt Ada\n', ''))

    def test_a_folder_is_moved_and_no_copy_of_it_is_promised(self):
        self.file('inbox/ash.txt', b'ash')
        self.file('inbox/deed/notes.md', b'---\ntitle: Farm deed\n---\nMine.\n')
        self.file('inbox/deed/one.txt', b'one')
        self.answer = 'n'
        kept, moved = 'The files as they came are kept in inbox/processed/.', 'Those of a folder are moved instead.'
        for names, said in ((['inbox/ash.txt', 'inbox/deed'], (True, True)), (['inbox/*.txt'], (True, False))):
            _rc, out, _err = self.run_cli(*names)
            self.assertEqual((kept in out, moved in out), said)

    def test_it_says_what_is_written_into_his_files_and_which_notes_go(self):
        for name in ('photos/Trip/farm.png', 'photos/Trip/z.png'):
            self.file(name, _png(len(name)))
        for name in ('photos/Trip/farm.notes.md', 'inbox/ash.notes.md', 'inbox/deed/notes.md'):
            self.file(name, b'Mine.\n')
        self.file('inbox/ash.txt', b'ash')
        self.file('inbox/deed/one.txt', b'one')
        rc, out, err = self.run_cli('photos/Trip/*', 'inbox/ash.txt', 'inbox/deed')
        self.assertEqual(rc, EXIT_CLEAN, err)
        self.assertIn('\n\nThe source id is written into 2 files: farm.png, z.png.\n'
                      '2 notes files are read into their records and then deleted: '
                      'photos/Trip/farm.notes.md, inbox/deed/notes.md.\n'
                      '1 notes file is read into its record: inbox/ash.notes.md.\n'
                      'The files as they came are kept in inbox/processed/. Those of a folder are moved instead.\n', out)
        self.assertEqual([Path(name).name for name in self.store.keywords], ['farm.png', 'z.png'])
        self.assertEqual([name for name in self.tree() if name.endswith('notes.md')], ['inbox/processed/ash.notes.md'])

    def test_what_his_photo_program_keeps_beside_a_photo_is_no_scan(self):
        self.file('photos/Trip/farm.png', _png(1))
        beside = {self.file(f'photos/Trip/{name}', name.encode()): name.encode()
                  for name in ('farm.xmp', 'FARM.AAE', 'Picasa.ini', 'farm.txt')}
        _rc, out, _err = self.run_cli('photos/Trip/*', '--dry-run')
        self.assertIn('1 item to file:', out)
        self.assertNotIn('--variants', out)
        for name in ('farm.xmp', 'FARM.AAE', 'Picasa.ini'):
            self.assertNotIn(name, out)
        self.assertIn('farm.txt is in your photo library, but it is not a photo', out)
        rc, _out, err = self.run_cli('photos/Trip/farm.png', 'photos/Trip/farm.xmp', '--variants', 'one')
        self.assertEqual((rc, len(self.records())), (EXIT_WARNINGS, 1), err)
        self.assertEqual([entry['file'] for entry in self.record()['meta']['files']], ['photos/Trip/farm.png'])
        self.assertEqual({path: path.read_bytes() for path in beside}, beside)

    def test_every_command_it_names_runs_in_powershell(self):
        """A bare `fha` does not."""
        self.file('photos/_from-archive/farm.png', _png(9))
        self.file('inbox/farm.png', _png(1))                # its name is taken there
        self.file('inbox/loose/ash.txt')                    # a folder of separate files
        self.file('inbox/ash.txt', b'ash')
        self.file('inbox/elm.txt', b'ash')                  # the same file twice
        _rc, out, _err = self.run_cli('inbox/*')
        for command in ('process inbox/farm.png --type photo --dest', f'process {QUOTE}inbox/loose/*{QUOTE}',
                        'process inbox/elm.txt', 'photoindex' + self.root):
            self.assertIn(f'`{FHA} {command}', out)
        self.assertNotIn('`fha ', out)

    def test_no_or_enter_files_nothing(self):
        names = self.three_letters()
        before = self.tree()
        for self.answer in ('n', ''):
            rc, out, _err = self.run_cli(*names)
            self.assertEqual(rc, EXIT_CLEAN)
            self.assertIn('Nothing was filed.', out)
        self.assertEqual((self.tree(), self.indexed), (before, []))

    def test_with_no_one_to_answer_it_shows_the_preview_and_names_yes(self):
        names = self.three_letters()
        before = self.tree()
        for self.at_keyboard, self.answer in ((False, 'y'), (True, None)):
            rc, out, err = self.run_cli(*names)
            self.assertEqual(rc, EXIT_ERRORS)
            self.assertIn('3 items to file', out)
            self.assertIn('--yes --expect 3', err)
        self.assertEqual(self.tree(), before)

    def test_it_says_what_it_is_doing_before_the_long_look(self):
        said = []
        begin = process._BatchRun
        with mock.patch.object(process, '_BatchRun', side_effect=lambda *a: said.append(
                sys.stdout.getvalue()) or begin(*a)):
            self.run_cli(*self.three_letters())
        self.assertEqual(said, ['Looking at 3 files and comparing them with your archive...\n'])

    def test_yes_files_without_asking(self):
        rc, _out, _err = self.run_cli(*self.three_letters(), '--yes')
        self.assertEqual((rc, self.asked, len(self.records())), (EXIT_CLEAN, [], 3))

    def test_a_dry_run_writes_nothing_even_with_yes(self):
        names = self.three_letters()
        before = self.tree()
        rc, out, _err = self.run_cli(*names, '--dry-run', '--yes')
        self.assertEqual((rc, self.tree(), self.asked), (EXIT_CLEAN, before, []))
        self.assertIn('nothing was written', out)

    def test_one_file_is_filed_as_it_always_was(self):
        self.file('inbox/ash.txt')
        rc, out, _err = self.run_cli('inbox/ash.txt')
        self.assertEqual((rc, self.asked, self.reads), (EXIT_CLEAN, [], []))
        self.assertIn('Minted s-', out)
        self.assertNotIn('to file:', out)

    def test_what_is_for_one_source_is_refused(self):
        names = self.three_letters()
        before = self.tree()
        for flag in (['--title', 'Lodge letters'], ['--slug', 'lodge'], ['--more', 'x.txt', 'back']):
            rc, _out, err = self.run_cli(*names, *flag)
            self.assertEqual(rc, EXIT_ERRORS)
            self.assertIn(f'{flag[0]} is for one source', err)
        self.assertEqual(self.tree(), before)

    def test_type_date_and_people_go_to_every_item(self):
        self.person()
        self.run_cli(*self.three_letters(), '--type', 'letter', '--date', '1880', '--people', THOMAS)
        for path in self.records():
            meta = process.read_record(path)['meta']
            self.assertEqual((meta['source_type'], str(meta['source_date'])), ('letter', '1880'))
            self.assertEqual([r.lower() for r in link_field_refs(meta['people'])], [THOMAS])

    def test_a_person_named_twice_is_listed_once(self):
        self.person()
        for names in (['inbox/scans/ash.txt'], ['inbox/scans/birch.txt', 'inbox/scans/cedar.txt']):
            self.three_letters()
            self.run_cli(*names, '--people', f'{THOMAS}, {THOMAS.upper()},{THOMAS}')
            self.assertEqual({len(link_field_refs(process.read_record(path)['meta']['people']))
                              for path in self.records()}, {1})

    def test_a_wrong_type_or_person_is_said_once(self):
        names = self.three_letters()
        for flag in (['--type', 'lettr'], ['--people', 'p-aaaaaaaaaa'], ['--date', 'someday']):
            rc, out, err = self.run_cli(*names, *flag)
            self.assertEqual((rc, out, err.count('ERROR')), (EXIT_ERRORS, '', 1))


class WhatHeSawIsWhatIsFiled(BatchBase):
    """His inbox gets new files on a schedule, so the yes to a preview is for
    what it showed: so many files, each as it was then."""

    def command(self, said):
        """What the command the output ends with gives to `fha process`."""
        line = said.strip().splitlines()[-1].strip()
        self.assertTrue(line.startswith(process.fha_launcher() + ' process '), line)
        return [word.strip('"') for word in shlex.split(line, posix=os.name != 'nt')[2:]]

    def test_the_preview_ends_with_the_command_that_files_it(self):
        self.person()
        self.three_letters()
        self.file("inbox/scans/Ada's lodge.txt", b'Ada')
        self.file('inbox/farm.png', _png(1))
        self.file('inbox/farm-back.png', _png(2))
        for names, flags, count in (
                (['inbox/scans/*.txt', "inbox/scans/Ada's lodge.txt"],
                 ['--type', 'letter', '--date', 'about 1880', '--people', THOMAS, '--physical-location', 'Aunt Ruth'], 4),
                (['inbox/farm*'], ['--dest', 'Farm visit', '--variants', 'separate'], 2)):
            _rc, out, _err = self.run_cli(*names, *flags, '--dry-run')
            self.assertRegex(out, r'process ["\']inbox/\S*\*\S*["\'] ')
            typed = self.command(out)
            self.assertEqual(typed[:-1], [*names, *flags, '--root', str(self.archive), '--yes', '--expect'])
            self.assertRegex(typed[-1], rf'^{count}-[0-9a-f]{{8}}$')
            before = len(self.records())
            rc, _out, err = self.run_cli(*typed)
            self.assertEqual((rc, self.asked, len(self.records()) - before), (EXIT_CLEAN, [], count), err)

    def test_a_scan_that_came_in_since_is_not_filed_unseen(self):
        self.three_letters()
        self.file('inbox/scans/deed/notes.md', b'---\ntitle: Farm deed\n---\nMine.\n')
        self.file('inbox/scans/deed/one.txt', b'one')
        _rc, out, _err = self.run_cli('inbox/scans/*', '--dry-run')
        for what, change, now in (
                ('one more', lambda: self.file('inbox/scans/dogwood.txt', b'dogwood'), 5),
                ('a page in a folder', lambda: self.file('inbox/scans/deed/two.txt', b'two'), 6),
                ('some gone', lambda: [(self.archive / f'inbox/scans/{name}.txt').unlink()
                                       for name in ('ash', 'birch', 'cedar')], 3)):
            with self.subTest(what):
                change()
                rc, listed, err = self.run_cli(*self.command(out))
                self.assertEqual((rc, self.records()), (EXIT_ERRORS, []))
                self.assertIn(f'nothing was filed. The yes was for 4 files, and now {now} would be filed', err)
                self.assertIn('to file', listed)
        rc, _out, _err = self.run_cli(*self.command(err))
        self.assertEqual((rc, len(self.records())), (EXIT_CLEAN, 2))

    def test_the_number_of_files_is_shown_when_it_is_not_the_number_of_items(self):
        self.file('inbox/will.pdf', b'%PDF-1 front')
        self.file('inbox/will-back.pdf', b'%PDF-1 the back')
        self.file('inbox/ash.txt')
        _rc, out, _err = self.run_cli('inbox/*', '--dry-run')
        self.assertIn('2 items to file (3 files):', out)
        self.assertRegex(self.command(out)[-1], '^3-')

    def test_what_is_not_as_he_saw_it_is_not_filed(self):
        """As many files as before, and yet not the ones he said yes to."""
        def look():
            self.file('inbox/scans/one.png', _png(1))
            self.file('inbox/scans/will.pdf', b'%PDF-1 the front')
            self.file('inbox/scans/will-back.pdf', b'%PDF-1 the back')
            self.file('inbox/scans/will.notes.md', b'---\ntitle: The will\n---\nMine.\n')
            self.file('inbox/scans/deed/notes.md', b'---\ntitle: Farm deed\n---\nMine.\n')
            self.file('inbox/scans/deed/page.txt', b'one')
            typed = self.command(self.run_cli('inbox/scans/*', '--dry-run')[1])
            self.assertEqual(self.command(self.run_cli('inbox/scans/*', '--dry-run')[1]), typed)
            return typed

        def another_name():
            (self.archive / 'inbox/scans/one.png').rename(self.archive / 'inbox/scans/two.png')

        def another_folder_for_his_photos():
            self.file('fha.yaml', b'roots:\n  photos: photos\n  documents: documents\nphotos_filing_folder: New\n')
        for change in (
                lambda: self.file('inbox/scans/one.png', _png(2)),
                lambda: self.file('inbox/scans/will-back.pdf', b'%PDF-1 another back'),
                lambda: self.file('inbox/scans/will.notes.md', b'---\ntitle: The deed\n---\nMine.\n'),
                lambda: self.file('inbox/scans/one.notes.md', b'---\nsource_type: letter\n---\nNew.\n'),
                lambda: self.file('inbox/scans/deed/notes.md', b'---\ntitle: Farm lease\n---\nMine.\n'),
                another_name, another_folder_for_his_photos):
            with self.subTest(change.__name__):
                self.setUp()
                typed = look()
                change()
                rc, listed, err = self.run_cli(*typed)
                self.assertEqual((rc, self.records()), (EXIT_ERRORS, []))
                self.assertIn('nothing was filed. Something in it is not as it was in the preview the yes was for', err)
                self.assertIn('3 items to file (4 files)', listed)
                rc, _out, err = self.run_cli(*self.command(err))
                self.assertEqual((rc, len(self.records())), (EXIT_CLEAN, 3), err)

    def test_what_is_said_for_all_of_them_is_held_to_as_well(self):
        self.person()
        self.three_letters()
        typed = self.command(self.run_cli('inbox/scans/*', '--dry-run')[1])
        for more in (['--date', '1910'], ['--people', THOMAS], ['--physical-location', 'Aunt Ruth'], ['--type', 'letter']):
            rc, _out, err = self.run_cli(*typed, *more)
            self.assertEqual((rc, self.records()), (EXIT_ERRORS, []), more)
            self.assertIn('nothing was filed', err)

    def test_a_number_alone_does_not_say_which_files(self):
        self.three_letters()
        for typed in ('3', '3-', 'all'):
            rc, _out, err = self.run_cli('inbox/scans/*', '--yes', '--expect', typed)
            self.assertEqual((rc, self.records()), (EXIT_ERRORS, []))
        self.assertNotIn('The yes was for all', err)        # it names no number that he did not give
        self.assertEqual(self.run_cli(*self.command(err))[0], EXIT_CLEAN)

    def test_what_comes_in_while_he_reads_the_preview_waits(self):
        """Notes, a back and another print were never shown to him."""
        for name, more, variants, others in (
                ('letter.pdf', 'letter-back.pdf', 'separate', 1), ('IMG_1.png', 'IMG_1.notes.md', 'separate', 1),
                ('IMG_1.png', 'IMG_1b.png', 'one', 1), ('IMG_1.png', 'IMG_1b.png', 'separate', 2)):
            for folder in ('inbox', 'photos/Trip' if name.endswith('png') else 'documents/Ada'):
                with self.subTest(more, folder=folder, variants=variants):
                    self.setUp()
                    self.file(f'{folder}/{name}', _png(1) if name.endswith('png') else b'%PDF-1 one')
                    self.file(f'{folder}/other.png' if name.endswith('png') else f'{folder}/other.pdf', _png(2))
                    new = _png(3) if more.endswith('png') else b'---\nsource_type: letter\n---\nNew.\n'
                    with mock.patch.object(process, '_prompt', lambda _q: self.file(f'{folder}/{more}', new) and 'y'):
                        rc, out, err = self.run_cli(f'{folder}/*', '--variants', variants)
                    self.assertEqual((rc, len(self.records())), (EXIT_WARNINGS if others == 1 else EXIT_CLEAN, others), err)
                    if others == 1:
                        self.assertIn(f'{more} was added', out)

    def test_a_double_that_came_in_since_does_not_hold_it_up(self):
        names = self.three_letters()
        _rc, out, _err = self.run_cli('inbox/scans/*', '--dry-run')
        self.file('inbox/scans/dogwood.txt', (self.archive / names[0]).read_bytes())
        rc, _out, _err = self.run_cli(*self.command(out))
        self.assertEqual((rc, len(self.records())), (EXIT_WARNINGS, 3))

    def test_one_file_named_by_itself_has_no_preview_to_be_held_to(self):
        self.file('inbox/ash.txt')
        rc, _out, err = self.run_cli('inbox/ash.txt', '--expect', '1-3f9a2c1b')
        self.assertEqual((rc, self.records()), (EXIT_ERRORS, []))
        self.assertIn('you named one', err)


class WhatIsOneItem(BatchBase):
    @unittest.skipUnless(os.name == 'nt', 'only Windows reads a command line this way')
    def test_a_folder_typed_with_a_closing_backslash_is_explained(self):
        """`"inbox\\my scans\\" --dry-run`, as Tab in PowerShell leaves it."""
        self.file('inbox/my scans/ash.txt')
        self.file('inbox/elm.txt')
        [_fha, *typed] = subprocess.run(
            f'"{sys.executable}" -c "import sys; print(*sys.argv, sep=chr(10))" "inbox\\my scans\\" --dry-run',
            capture_output=True, text=True, check=True).stdout.splitlines()
        self.assertEqual(len(typed), 1)                     # the option went into the name
        for argv in (typed, ['inbox/elm.txt', *typed]):
            _rc, out, err = self.run_cli(*argv)
            self.assertIn('Leave off the \\ before the closing quotation mark', out + err)

    def test_a_back_its_notes_and_a_name_said_twice_are_one_item(self):
        self.file('inbox/will.pdf', b'%PDF-1 front')
        self.file('inbox/will-back.pdf', b'%PDF-1 the back')
        self.file('inbox/will.notes.md', b'---\ntitle: The will\n---\nMine.\n')
        rc, out, err = self.run_cli('inbox/*', 'inbox/will.pdf')
        self.assertEqual(rc, EXIT_CLEAN, err)
        self.assertIn('Filed 1 of 1', out)
        self.assertEqual([f.get('role') for f in self.record()['meta']['files']], [None, 'back'])

    def test_a_file_of_a_capture_folder_brings_the_whole_folder(self):
        self.file('inbox/deed/notes.md', b'---\ntitle: Farm deed\n---\nMine.\n')
        self.file('inbox/deed/one.txt', b'one')
        self.file('inbox/deed/two.txt', b'two')
        rc, _out, _err = self.run_cli('inbox/deed/*')
        self.assertEqual((rc, len(self.records())), (EXIT_CLEAN, 1))
        self.assertEqual(len(self.record()['meta']['files']), 2)

    def test_the_front_and_back_of_a_photo_wait_for_his_word(self):
        def photos():
            self.file('inbox/farm.png', _png(1))
            self.file('inbox/farm-back.png', _png(2))
        photos()
        rc, out, _err = self.run_cli('inbox/farm*')
        self.assertEqual((rc, self.records()), (EXIT_ERRORS, []))
        self.assertIn('--variants one', out)
        rc, out, _err = self.run_cli('inbox/farm*', '--variants', 'one')
        self.assertEqual((rc, len(self.records())), (EXIT_CLEAN, 1))
        self.assertIn('farm.png with farm-back.png', out)
        self.assertEqual([f['file'] for f in self.record()['meta']['files']],
                         ['photos/_from-archive/farm.png', 'photos/_from-archive/farm-back.png'])
        self.assertEqual([n for n in self.tree() if n.startswith('inbox')],
                         ['inbox/processed/farm-back.png', 'inbox/processed/farm.png'])

    def test_separate_gives_each_photo_of_a_set_its_own_source(self):
        self.file('inbox/farm.png', _png(1))
        self.file('inbox/farm-back.png', _png(2))
        rc, _out, err = self.run_cli('inbox/farm*', '--variants', 'separate')
        self.assertEqual((rc, len(self.records())), (EXIT_CLEAN, 2), err)

    def test_an_inbox_folder_named_alone_says_how_to_file_it_all(self):
        self.file('inbox/farm/IMG_1.png', _png(1))
        for extra in ([], ['--type', 'letter']):
            rc, _out, err = self.run_cli('inbox/farm', *extra)
            self.assertEqual(rc, EXIT_ERRORS)
            self.assertIn(f'process {QUOTE}inbox/farm/*{QUOTE}', err)

    def test_what_cannot_be_filed_is_named_and_the_rest_goes_in(self):
        self.three_letters()
        rc, out, _err = self.run_cli('inbox/scans/ash.txt', 'inbox/scans', 'inbox/nosuch.txt', 'inbox/*.wav')
        self.assertEqual((rc, len(self.records())), (EXIT_WARNINGS, 1))
        self.assertIn(f'fha process {QUOTE}inbox/scans/*{QUOTE}', out)
        self.assertIn('file not found: inbox/nosuch.txt', out)
        self.assertIn('nothing there matches', out)


    def test_a_name_with_a_broken_character_waits_and_the_rest_go_in(self):
        self.three_letters()
        try:
            self.file('inbox/scans/farm\ud83c.txt')
        except (OSError, UnicodeError) as e:
            self.skipTest(f'such a name cannot be made here ({e})')
        rc, out, _err = self.run_cli('inbox/scans/*')
        self.assertEqual((rc, len(self.records())), (EXIT_WARNINGS, 3))
        self.assertIn('farm?.txt\n       its name has a broken character in it', out)
        out.encode('utf-8')


class Doubles(BatchBase):
    def test_the_same_bytes_twice_are_filed_once(self):
        self.file('inbox/ash.txt', b'one letter')
        self.file('inbox/copy.txt', b'one letter')
        rc, out, _err = self.run_cli('inbox/*')
        self.assertEqual((rc, len(self.records())), (EXIT_WARNINGS, 1))
        self.assertIn('it is the same file as inbox/ash.txt, which is in this batch too', out)
        self.assertTrue((self.archive / 'inbox/copy.txt').is_file())

    def test_a_picture_he_has_with_another_caption_is_left_out(self):
        self.file('photos/1880/farm.png', _png(1, b'a caption'))
        self.file('inbox/photo.png', _png(1))
        self.file('inbox/other.png', _png(2))
        self.file('fha.yaml', b'roots:\n  photos: photos\n  documents: documents\nphotos_filing_folder: "1880"\n')
        rc, out, _err = self.run_cli('inbox/*')
        self.assertEqual((rc, len(self.records())), (EXIT_WARNINGS, 1))
        self.assertIn('the same picture as photos/1880/farm.png, which you already have', out)
        self.assertTrue((self.archive / 'inbox/photo.png').is_file())

    def test_a_filed_letter_is_known_again(self):
        self.file('documents/letter/lodge.txt', b'the lodge letter')
        self.file('inbox/again.txt', b'the lodge letter')
        self.file('inbox/new.txt', b'another one')
        _rc, out, _err = self.run_cli('inbox/*')
        self.assertIn('the same file as documents/letter/lodge.txt', out)
        self.assertEqual(len(self.records()), 1)

    def advice(self, name):
        """What the preview says of one item it leaves out, in one line."""
        _rc, out, _err = self.run_cli('inbox/*', '--dry-run')
        return ' '.join(out.split(f'  {name}\n')[1].split('\n  inbox/')[0].split('\n\n')[0].split())

    def test_a_copy_he_has_with_no_source_is_the_one_to_file(self):
        self.file('photos/1880/farm.png', _png(1, b'a caption'))
        self.file('documents/letter/lodge.txt', b'the lodge letter')
        self.catalog('photos/1880/farm.png')
        self.file('inbox/farm.png', _png(1))
        self.file('inbox/again.txt', b'the lodge letter')
        said = self.advice('inbox/farm.png')
        self.assertIn('which you already have. The copy you have has no source yet', said)
        self.assertIn(f'`{FHA} process photos/1880/farm.png' + self.root, said)
        self.assertNotIn('process inbox', said)
        self.assertIn(f'`{FHA} process documents/letter/lodge.txt' + self.root, self.advice('inbox/again.txt'))
        rc, _out, err = self.run_cli('photos/1880/farm.png')
        self.assertEqual((rc, self.record()['meta']['files'][0]['file']), (EXIT_CLEAN, 'photos/1880/farm.png'), err)
        # Now that it has one, the only other way is a second source.
        self.assertIn(f'`{FHA} process inbox/farm.png' + self.root, self.advice('inbox/farm.png'))

    def test_the_copies_he_has_are_read_together(self):
        for n in range(1, 4):
            self.file(f'photos/1880/farm{n}.png', _png(n))
            self.file(f'inbox/farm{n}.png', _png(n))
        self.catalog(*(f'photos/1880/farm{n}.png' for n in range(1, 4)))
        self.run_cli('inbox/*')
        self.assertEqual([len(read) for read in self.reads], [3, 3])
        with mock.patch.object(process, '_read_many_keywords', side_effect=process.ExiftoolUnavailableError('gone')), \
                mock.patch.object(process, '_run_exiftool_read_keywords', REAL_READER):
            self.assertIn(f'`{FHA} process inbox/farm1.png' + self.root, self.advice('inbox/farm1.png'))

    def test_a_double_with_notes_of_its_own_says_so(self):
        self.file('documents/letter/lodge.txt', b'the lodge letter')
        self.file('inbox/again.txt', b'the lodge letter')
        self.assertNotIn('notes', self.advice('inbox/again.txt'))
        self.file('inbox/again.notes.md', b'---\ntitle: Lodge\n---\nAda wrote this.\n')
        self.assertIn('It has notes of its own, in again.notes.md, so read those before you delete it.',
                      self.advice('inbox/again.txt'))

    def filed_scans(self, stype, *names):
        """TIFF scans, filed. Filing changes a TIFF, and its picture cannot be compared."""
        scans = {name: b'II*\0' + bytes([n]) * 60 for n, name in enumerate(names)}
        for name, data in scans.items():
            self.file(f'inbox/{name}', data)
        self.assertEqual(self.run_cli('inbox/*', '--type', stype)[0], EXIT_CLEAN)
        for root in ('documents', 'photos'):
            for filed in (self.archive / root).rglob('*.tif'):
                filed.write_bytes(filed.read_bytes() + b'keyword')
        return scans

    def test_filed_scans_brought_in_again_under_other_names_are_known(self):
        for stype in ('letter', 'photo'):
            with self.subTest(stype=stype):
                self.setUp()
                self.file('inbox/processed/scan-001.txt', b'its words')     # another kind of that name
                scans = self.filed_scans(stype, *(f'scan-00{n}.tif' for n in range(1, 6)))
                for n, data in enumerate(scans.values(), 1):
                    self.file(f'inbox/farm {n}.tif', data)
                before = self.tree()
                rc, out, _err = self.run_cli('inbox/*', '--type', stype)
                self.assertEqual((rc, len(self.records()), self.tree()), (EXIT_ERRORS, 5, before), out)
                for record in self.records():
                    filed = _lib.read_record(record)['meta']['files'][0]
                    n = re.search(r'\d+', filed.get('original_filename') or filed['file']).group().lstrip('0')
                    self.assertIn(f'inbox/farm {n}.tif\n       it is the original of {filed["file"]}, '
                                  'which you already have.', out)

    def test_a_scan_whose_filed_file_is_not_certain_only_gets_a_note(self):
        def gone():
            next((self.archive / 'documents').rglob('*.tif')).unlink()

        def two_of_that_name():
            self.source('files:\n  - file: documents/letter/other.tif\n    original_filename: scan-001.tif\n')
            self.file('documents/letter/other.tif', b'II*\0another scan')

        def another_original_of_that_name():
            self.file('inbox/processed/visit/scan-001.tif', b'II*\0of another visit')

        def its_record_gone():
            self.records()[0].unlink()

        for change in (gone, two_of_that_name, another_original_of_that_name, its_record_gone):
            with self.subTest(change=change.__name__):
                self.setUp()
                scan, = self.filed_scans('letter', 'scan-001.tif').values()
                change()
                before = len(self.records())
                self.file('inbox/farm.tif', scan)
                rc, out, _err = self.run_cli('inbox/*', '--type', 'letter')
                self.assertEqual((rc, len(self.records())), (EXIT_CLEAN, before + 1), out)
                self.assertIn('inbox/farm.tif: It came in once before (the original is kept at '
                              'inbox/processed/scan-001.tif)', out)

    def test_a_capture_folder_with_one_page_he_has_is_filed_and_said(self):
        self.file('documents/letter/lodge.txt', b'the lodge letter')
        self.file('inbox/deed/notes.md', b'---\ntitle: Farm deed\n---\nMine.\n')
        self.file('inbox/deed/one.txt', b'the lodge letter')
        self.file('inbox/deed/two.txt', b'two')
        rc, out, _err = self.run_cli('inbox/deed', 'inbox/deed/one.txt')
        self.assertEqual((rc, len(self.records())), (EXIT_CLEAN, 1))
        self.assertIn('inbox/deed: one.txt is the same file as documents/letter/lodge.txt', out)

    def test_two_photos_of_one_name_do_not_meet(self):
        self.file('inbox/a/IMG_1.png', _png(1))
        self.file('inbox/b/IMG_1.png', _png(2))
        rc, out, _err = self.run_cli('inbox/a/IMG_1.png', 'inbox/b/IMG_1.png')
        self.assertEqual((rc, len(self.records())), (EXIT_WARNINGS, 1))
        self.assertEqual((self.archive / 'photos/_from-archive/IMG_1.png').read_bytes(), _png(1))
        self.assertEqual((self.archive / 'inbox/b/IMG_1.png').read_bytes(), _png(2))
        self.assertIn('fha process inbox/b/IMG_1.png --type photo --dest b', out)

    def test_a_command_for_one_item_keeps_what_he_typed(self):
        """`--dest` does not fit a copy that lies in the library, nor `--dest` and `--variants` a document."""
        self.file('photos/1880/barn.png', _png(3, b'a caption'))
        self.catalog('photos/1880/barn.png')
        self.file('inbox/barn.png', _png(3))
        self.file('inbox/loose/ash.txt', b'ash')
        self.file('inbox/mixed/elm.txt', b'elm')
        self.file('inbox/mixed/elm.png', _png(7))
        for number, name in enumerate(('a/farm.png', 'a/farm-back.png', 'b/farm.png', 'b/farm-back.png')):
            self.file(f'inbox/{name}', _png(100 + number))
        _rc, out, _err = self.run_cli('inbox/*', 'inbox/a/*', 'inbox/b/*', '--dest', 'Trip', '--date', '1901',
                                      '--variants', 'one', '--dry-run')
        for command in ('photos/1880/barn.png --date 1901 --variants one',
                        f'{QUOTE}inbox/loose/*{QUOTE} --date 1901',
                        f'{QUOTE}inbox/mixed/*{QUOTE} --date 1901 --dest Trip --variants one',
                        'inbox/b/farm.png inbox/b/farm-back.png --type photo --date 1901 --dest b --variants one'):
            self.assertIn(f'`{FHA} process {command}' + self.root, out)
        for name in ('a/will.txt', 'b/will.txt'):
            self.file(f'inbox/{name}', b'the will')
        _rc, out, _err = self.run_cli('inbox/a/will.txt', 'inbox/b/will.txt', '--type', 'other', '--date', '1901',
                                      '--variants', 'one', '--dry-run')
        self.assertIn(f'`{FHA} process inbox/b/will.txt --type other --date 1901' + self.root, out)

    def test_two_letters_of_one_name_are_both_filed(self):
        self.file('inbox/a/page.txt', b'one')
        self.file('inbox/b/page.txt', b'two')
        rc, _out, _err = self.run_cli('inbox/a/page.txt', 'inbox/b/page.txt')
        self.assertEqual((rc, len(self.records())), (EXIT_CLEAN, 2))
        self.assertEqual({p.read_bytes() for p in (self.archive / 'documents').rglob('*.txt')}, {b'one', b'two'})


class FiledWhereTheyAre(BatchBase):
    """Files named in his library or documents folder are not copies of
    themselves, however the folder is reached, nor of one another's place in line."""

    def test_photos_in_a_linked_library(self):
        for n in (1, 2):
            self.file(f'photos/Trip/farm{n}.png', _png(n))
            self.file(f'photos/_from-archive/lake{n}.png', _png(n + 4))
        real = self.link('photos')
        self.catalog('photos/Trip/farm1.png', 'photos/Trip/farm2.png')
        rc, out, err = self.run_cli('photos/Trip/*', 'photos/_from-archive/*')
        self.assertEqual((rc, len(self.records())), (EXIT_CLEAN, 4), out + err)
        self.assertEqual((out.count('stays where it is'), out.count('goes to')), (4, 0))
        self.assertRegex(out, r'1 of 4  photos/Trip/farm1.png -> s-\w{10}\n')
        self.assertEqual({f['file'] for path in self.records()
                          for f in process.read_record(path)['meta']['files']},
                         {f'photos/{name}{n}.png' for name in ('Trip/farm', '_from-archive/lake') for n in (1, 2)})
        self.assertEqual(sum(p.is_file() for p in real.rglob('*')), 4)

    def test_letters_in_a_linked_documents_folder(self):
        for n in (1, 2):
            self.file(f'documents/letter/lodge{n}.txt', b'letter' * n)
        self.link('documents')
        rc, out, err = self.run_cli('documents/letter/*', '--type', 'letter')
        self.assertEqual((rc, len(self.records())), (EXIT_CLEAN, 2), out + err)

    def test_a_mixed_batch_files_the_same_when_every_folder_is_a_link(self):
        results = []
        for linked in (False, True):
            self.file('photos/Trip/lake.png', _png(3))
            self.file('photos/Trip/farm.png', _png(1))
            self.file('documents/letter/lodge.txt', b'lodge')
            self.file('inbox/farm.png', _png(1, b'a caption'))
            self.file('inbox/barn.png', _png(2))
            self.file('inbox/will.pdf', b'%PDF-1 front')
            self.file('inbox/will-back.pdf', b'%PDF-1 the back')
            self.file('inbox/deed/notes.md', b'---\ntitle: Farm deed\n---\nMine.\n')
            self.file('inbox/deed/one.txt', b'one')
            self.file('inbox/deed/two.png', _png(4))
            self.file('inbox/book.notes.md', b'---\ntitle: County book\nasset_elsewhere: true\n'
                      b'external_links:\n  - url: https://example.org/book\n---\nMine.\n')
            if linked:
                for name in ('photos', 'documents', 'inbox'):
                    self.link(name)
            self.catalog('photos/Trip/lake.png', 'photos/Trip/farm.png')
            rc, out, err = self.run_cli('inbox/*', 'photos/Trip/*', 'documents/letter/lodge.txt')
            self.assertEqual((rc, len(self.records())), (EXIT_WARNINGS, 7), out + err)
            left = out.split('Left where it is')[1].split('Worth knowing')[0].replace(self.root, '`')
            tree = [re.sub(r's-[0-9a-z]{10}', 's-', p.relative_to(self.archive).as_posix())
                    for name in ('photos', 'documents', 'inbox', 'sources')
                    for p in (self.archive / name).rglob('*') if p.is_file()]
            results.append((sorted(tree), left, re.findall(r'(?m)^  \d of 7  (.*) ->', out)))
            self.setUp()
        self.assertEqual(results[0], results[1])
        self.assertIn('inbox/deed', results[0][2])

    def test_a_copy_in_a_linked_library_is_still_known(self):
        self.file('photos/Trip/farm.png', _png(1, b'a caption'))
        self.link('photos')
        self.catalog('photos/Trip/farm.png')
        self.file('inbox/farm.png', _png(1))
        self.file('inbox/lake.png', _png(2))
        rc, out, _err = self.run_cli('inbox/*')
        self.assertEqual((rc, len(self.records())), (EXIT_WARNINGS, 1))
        self.assertIn('inbox/farm.png', out.split('Left where it is')[1])

    def test_of_two_copies_in_his_library_one_is_filed(self):
        for name, caption in (('a', b''), ('b', b''), ('c', b'a caption')):
            self.file(f'photos/Trip/{name}.png', _png(1, caption))
        self.catalog('photos/Trip/a.png', 'photos/Trip/b.png', 'photos/Trip/c.png')
        rc, out, _err = self.run_cli('photos/Trip/*')
        self.assertEqual((rc, len(self.records())), (EXIT_WARNINGS, 1))
        self.assertEqual(self.record()['meta']['files'][0]['file'], 'photos/Trip/a.png')
        self.assertEqual(out.count('photos/Trip/a.png, which is in this batch too'), 2)

    def test_the_photo_in_the_library_is_filed_and_not_its_copy_in_the_inbox(self):
        self.file('photos/Trip/farm.png', _png(1))
        self.file('inbox/farm.png', _png(1))
        self.catalog('photos/Trip/farm.png')
        rc, _out, _err = self.run_cli('inbox/farm.png', 'photos/Trip/farm.png')
        self.assertEqual((rc, len(self.records())), (EXIT_WARNINGS, 1))
        self.assertEqual(self.record()['meta']['files'][0]['file'], 'photos/Trip/farm.png')
        self.assertTrue((self.archive / 'inbox/farm.png').is_file())


class FoldersThatJoinOneSource(BatchBase):
    """He captured the next two film images of a deed he has, and said of both
    that they belong with it (`attach_to:`)."""

    def film(self, number, joins='', title='Deeds, 1785-1851'):
        folder = f'inbox/image-{number}'
        self.file(f'{folder}/notes.md', (
            f'---\ntitle: {title}\n{f"attach_to: {joins}" if joins else ""}\nsource_type: land-record\n---\n'
            f'What image {number} says.\n').encode())
        self.file(f'{folder}/record.jpg', b'image %d' % number)
        self.file(f'{folder}/record-data.json', b'{"image": {"dgs": "8000011", "imageNumber": %d}}' % number)

    def filed(self):
        self.film(11, title='Farm deed')
        self.assertEqual(self.run_cli('inbox/image-11')[0], EXIT_CLEAN)
        return self.record()['meta']['id']

    def listed(self):
        """The bytes of each file the one source lists."""
        self.assertEqual(len(self.records()), 1)
        names = [f['file'] for f in self.record()['meta']['files']]
        self.assertEqual(len(set(names)), len(names))
        return sorted((self.archive / name).read_bytes() for name in names if name.endswith('.jpg'))

    def test_two_captures_with_one_title_both_go_in(self):
        sid = self.filed()
        for number in (12, 13):
            self.film(number, sid)
        rc, out, err = self.run_cli('inbox/*')
        self.assertEqual((rc, self.listed()), (EXIT_CLEAN, [b'image 11', b'image 12', b'image 13']), out + err)
        text = self.records()[0].read_text(encoding='utf-8')
        for number in (11, 12, 13):
            self.assertIn(f'What image {number} says.', text)
        preview, filing = out.split('1 of 2')
        for f in self.record()['meta']['files']:
            if '1785' in f['file']:
                self.assertEqual((preview.count(f'goes to {f["file"]}\n'), filing.count(f['file'])), (1, 1), f)

    def test_the_file_it_has_already_moves_in_beside_them_and_is_said_once(self):
        sid = self.filed()
        record = self.records()[0]
        [data] = [f['file'] for f in self.record()['meta']['files'] if f['file'].endswith('.json')]
        flat = f'documents/land-record/{Path(data).name}'
        (self.archive / data).rename(self.archive / flat)
        head, rest = record.read_text(encoding='utf-8').split('files:\n')
        record.write_text(f'{head}files:\n  - file: {flat}\n    is_primary: true\n---\n'
                          + rest.split('---\n', 1)[1], encoding='utf-8')
        for number in (12, 13):
            self.film(number, sid)
        rc, out, err = self.run_cli('inbox/*')
        self.assertEqual((rc, self.listed()), (EXIT_CLEAN, [b'image 12', b'image 13']), out + err)
        self.assertEqual([f['file'] for f in self.record()['meta']['files']][0], data)
        self.assertEqual(out.count(f'{flat} moves'), 1, out)

    def test_two_capture_folders_with_one_photo_name(self):
        for number in (1, 2):
            self.file(f'inbox/reunion {number}/notes.md', b'---\ntitle: The reunion\n---\nMine.\n')
            self.file(f'inbox/reunion {number}/table.png', _png(number))
        rc, out, _err = self.run_cli('inbox/*')
        self.assertEqual((rc, len(self.records())), (EXIT_WARNINGS, 1))
        self.assertIn('File its photos into another folder of your photo library: '
                      f'`{FHA} process {_lib.shell_quote("inbox/reunion 2")} --dest 1880s' + self.root, out)
        self.assertEqual(self.run_cli('inbox/reunion 2', '--dest', '1880s')[0], EXIT_CLEAN)
        self.assertEqual((self.archive / 'photos/1880s/table.png').read_bytes(), _png(2))


class PartWay(BatchBase):
    def test_one_failure_in_the_middle_stays_where_it_was_and_the_rest_go_in(self):
        for n in (1, 2, 3):
            self.file(f'inbox/IMG_{n}.png', _png(n))
        self.store.fail_paths.add(str(self.archive / 'photos/_from-archive/IMG_2.png'))
        rc, out, _err = self.run_cli('inbox/*')
        self.assertEqual((rc, len(self.records()), len(self.indexed)), (EXIT_FAILURE, 2, 1))
        self.assertIn('Filed 2 of 3.', out)
        failed = out.split('Failed, and left where they were:')[1]
        self.assertIn('inbox/IMG_2.png', failed)
        self.assertIn('simulated exiftool failure', failed)
        self.assertNotIn('IMG_1', failed)
        self.assertTrue((self.archive / 'inbox/IMG_2.png').is_file())
        self.assertFalse((self.archive / 'photos/_from-archive/IMG_2.png').exists())
        self.assertFalse((self.archive / 'inbox/processed/IMG_2.png').exists())

    def test_what_changed_after_the_preview_is_left_and_the_rest_go_in(self):
        names = self.three_letters()
        self.file('inbox/scans/elm.txt', b'elm')
        self.file('inbox/scans/deed/notes.md', b'---\ntitle: Farm deed\n---\nMine.\n')
        self.file('inbox/scans/deed/one.txt', b'one')

        def answer(_question):
            (self.archive / names[0]).unlink()
            self.file(names[1], b'scanned again')
            self.file('inbox/scans/deed/two.txt', b'two')
            return 'y'
        with mock.patch.object(process, '_prompt', answer):
            rc, out, _err = self.run_cli('inbox/scans/*')
        self.assertEqual((rc, len(self.records()), len(self.indexed)), (EXIT_WARNINGS, 2, 1), out)
        self.assertIn('Filed 2 of 5.', out)
        self.assertNotIn('put back', out)
        left = out.split('Left alone, because they changed after the preview')[1]
        for said in ('ash.txt is gone', 'birch.txt has changed', 'two.txt was added'):
            self.assertIn(said, left)
        self.assertEqual((self.archive / names[1]).read_bytes(), b'scanned again')
        self.assertTrue((self.archive / 'inbox/scans/deed/one.txt').is_file())

    def test_a_file_that_goes_while_the_ones_before_it_are_filed(self):
        names = self.three_letters()
        real = process.process_document

        def meanwhile(root, config, path, **kwargs):
            if path.name == 'ash.txt' and not kwargs['dry_run']:
                (self.archive / names[1]).unlink()
            return real(root, config, path, **kwargs)
        with mock.patch.object(process, 'process_document', meanwhile):
            rc, out, _err = self.run_cli(*names, '--yes')
        self.assertEqual((rc, len(self.records())), (EXIT_WARNINGS, 2))
        self.assertIn('birch.txt is gone', out)

    def test_an_error_nobody_planned_for_undoes_its_item_too(self):
        names = self.three_letters()
        real = process.process_document

        def broken(root, config, path, **kwargs):
            if path.name == 'birch.txt' and not kwargs['dry_run']:
                raise OSError('the disk went away')
            return real(root, config, path, **kwargs)
        with mock.patch.object(process, 'process_document', broken):
            rc, out, _err = self.run_cli(*names)
        self.assertEqual((rc, len(self.records())), (EXIT_FAILURE, 2))
        self.assertIn('the disk went away', out)
        self.assertTrue((self.archive / names[1]).is_file())
        self.assertFalse((self.archive / 'documents/birch.txt').exists())

    def test_it_stops_when_an_item_could_not_be_put_back(self):
        names = self.three_letters()
        real = process.process_document

        def broken(root, config, path, **kwargs):
            if path.name == 'birch.txt' and not kwargs['dry_run']:
                (self.archive / 'inbox/processed/scans/birch.txt').unlink()     # nothing to put back
                raise OSError('the disk went away')
            return real(root, config, path, **kwargs)
        with mock.patch.object(process, 'process_document', broken):
            _rc, out, _err = self.run_cli(*names)
        self.assertEqual((len(self.records()), len(self.indexed)), (1, 1))
        self.assertIn('could not be put back', out)
        self.assertIn('cedar.txt', out.split('Not reached')[1])

    def test_ctrl_c_finishes_the_item_in_hand_and_leaves_the_rest(self):
        names = self.three_letters()
        real = process.process_document

        def interrupted(root, config, path, **kwargs):
            if path.name == 'birch.txt' and not kwargs['dry_run']:
                signal.raise_signal(signal.SIGINT)
            return real(root, config, path, **kwargs)
        before = signal.getsignal(signal.SIGINT)
        with mock.patch.object(process, 'process_document', interrupted):
            rc, out, err = self.run_cli(*names)
        self.assertEqual((rc, len(self.records()), len(self.indexed)), (EXIT_WARNINGS, 2, 1))
        self.assertIn('Filed 2 of 3.', out)
        self.assertIn('cedar.txt', out.split('Not reached')[1])
        self.assertIn('Stopping as soon as', err)
        self.assertTrue((self.archive / names[2]).is_file())
        self.assertIs(signal.getsignal(signal.SIGINT), before)

    def test_ctrl_c_does_not_reach_the_exiftool_that_is_writing(self):
        """A terminal sends Ctrl+C to every program running in it, and exiftool
        stopped in the middle of the photo in hand."""
        starts = []

        def run(_cmd, **kwargs):
            starts.append({k: v for k, v in kwargs.items() if k in ('creationflags', 'process_group')})
            return SimpleNamespace(returncode=0, stdout='    1 image files updated', stderr='')
        for n in (1, 2, 3):
            self.file(f'inbox/{n}/farm{n}.png', _png(n))
        with mock.patch.object(process, '_run_exiftool_embed_source', REAL_EMBED), \
                mock.patch.object(_lib.subprocess, 'run', run):
            self.run_cli('inbox/1/farm1.png', 'inbox/2/farm2.png')
            self.run_cli('inbox/3/farm3.png')           # one file is stopped at once, as always
        apart = {'creationflags': 0x08000000} if os.name == 'nt' else {'process_group': 0}
        self.assertEqual(starts, [apart, apart, {}])

    def test_ctrl_c_at_the_preview_or_the_question_files_nothing(self):
        names = self.three_letters()
        before = self.tree()
        for where in ('process_document', '_prompt'):
            with mock.patch.object(process, where, side_effect=KeyboardInterrupt):
                rc, out, _err = self.run_cli(*names)
            self.assertEqual((rc, self.tree()), (EXIT_WARNINGS, before))
            self.assertIn('Nothing was filed', out)


class OneLook(BatchBase):
    def test_one_keyword_read_one_id_scan_and_one_index_update(self):
        for n in range(6):
            self.file(f'inbox/IMG_{n}.png', _png(n))
        self.file('inbox/will.pdf', b'%PDF-1 will')
        alone = []
        process._run_exiftool_read_keywords = self.kept_reader(alone)
        with mock.patch.object(_lib, 'scan_ids_in_tree', wraps=_lib.scan_ids_in_tree) as scans, \
                mock.patch.object(process, 'mint_ids', wraps=process.mint_ids) as mints:
            rc, _out, err = self.run_cli('inbox/*')
        self.assertEqual((rc, len(self.records())), (EXIT_CLEAN, 7), err)
        self.assertEqual((len(self.reads), len(self.reads[0]), len(self.indexed)), (1, 7, 1))
        self.assertEqual(alone, [])
        self.assertEqual((scans.call_count, mints.call_count), (1, 7))
        self.assertTrue(all(call.kwargs.get('used') for call in mints.call_args_list))

    def kept_reader(self, alone):
        """The real reader, with the one-file exiftool start under it counted."""
        patch = mock.patch.object(process, 'read_embedded_keywords',
                                  lambda path, **_k: alone.append(path) or [])
        patch.start()
        self.addCleanup(patch.stop)
        return REAL_READER

    def test_a_file_changed_after_the_read_is_read_again(self):
        path = self.file('inbox/IMG_1.png', _png(1))
        run = process._BatchRun(self.archive, process.load_fha_yaml(self.archive), [])
        run.remember(path, ['DATE: YMD'])
        self.assertEqual(run.recall(path), ['DATE: YMD'])
        path.write_bytes(_png(2) + b'more')
        self.assertIsNone(run.recall(path))

    def test_photos_wait_when_exiftool_is_missing_and_letters_go_in(self):
        self.file('inbox/farm.png', _png(1))
        self.file('inbox/ash.txt')
        with mock.patch.object(process, '_read_many_keywords',
                               side_effect=process.ExiftoolUnavailableError('exiftool is not here')):
            rc, out, _err = self.run_cli('inbox/*')
        self.assertEqual((rc, len(self.records())), (EXIT_WARNINGS, 1))
        self.assertIn('exiftool is not here', out)
        self.assertTrue((self.archive / 'inbox/farm.png').is_file())


REAL_READER = process._run_exiftool_read_keywords
REAL_EMBED = process._run_exiftool_embed_source


if __name__ == '__main__':
    unittest.main()
