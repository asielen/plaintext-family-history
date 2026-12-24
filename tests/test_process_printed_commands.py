"""Every `fha process` command that a filing prints for one item can be run as
it stands, files the whole item, and keeps what he typed (TOOLING §6, "The
commands it prints").

Each case lays something in the way of an item, files the pile with one more
option each time, and runs the commands it prints. What they file has to be
what the pile makes of the same item when nothing is in its way. An option the
pile itself refuses for that item is one the command has to leave out, so there
is no list of options here. No exiftool is run.
"""
import argparse
import contextlib
import io
import os
import re
import shlex
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT))

import _lib
import fha
import process
import undo
from _lib import EXIT_CLEAN, EXIT_ERRORS, fha_launcher, read_record, shell_quote
from tests.test_loose_files import _png
from tests.test_process_batch import BatchBase
from tests.test_process_more_and_people import THOMAS

TYPED = ['--date', '1901', '--people', THOMAS]
EACH = ([], ['--type', 'photo'], ['--type', 'letter'], ['--physical-location', 'Aunt Ruth'],
        ['--dest', 'Farm visit'], ['--variants', 'one'], ['--variants', 'separate'])
LOST = 's-9x8w7v6t5s'
FRONT, BACK, OTHER, PDF = _png(1), _png(2), _png(9), b'%PDF-1.4 the back'
PAIR = {'farm.png': FRONT, 'farm-back.png': BACK}
LETTER = {'will.txt': b'the will'}
FOLDER = {'notes.md': b'---\ntitle: Farm deed\n---\nMine.\n', 'one.png': FRONT, 'two.txt': b'two'}


def _words(command):
    """A printed command as the shell takes it apart. On Windows a backslash
    is part of a path."""
    return [word.strip('"') for word in shlex.split(command, posix=os.name != 'nt')]


class PrintedBase(BatchBase):
    def ask(self, question):
        return '' if 'Who keeps' in question else super().ask(question)

    def lay(self, folder, files):
        for name, data in files.items():
            self.file(f'{folder}/{name}', data)

    def printed(self, said):
        """The words of each command in the reasons, as his shell hands them
        over, but for the `--root` that each has to end with, as he typed one."""
        start = f'{fha_launcher()} process '
        commands = [_words(c.removeprefix(start)) for c in re.findall(r'`([^`]+)`', said)
                    if c.startswith(start) and '<' not in c]
        for words in commands:
            self.assertEqual(words[-2:], ['--root', str(self.archive)])
        return [words[:-2] for words in commands]

    def new_records(self, before):
        """What each new record says, without its id, and where its files are."""
        out = []
        for path in sorted(set(self.records()) - before):
            meta = read_record(path)['meta']
            files = [{**f, 'file': re.sub(r'(\d+-)?s-[0-9a-z]{10}', '', f['file'])} for f in meta['files']]
            for listed in meta['files']:
                self.assertTrue((self.archive / listed['file']).is_file(), listed)
            out.append((meta['title'], meta['source_type'], str(meta.get('source_date')), str(meta.get('people')),
                        (meta.get('physical_location') or {}).get('holder'), files))
        return sorted(out, key=str)

    def fresh(self, *layers):
        self.archive = self.archive.parent / 'archive'
        shutil.rmtree(self.archive)
        for folder in ('documents', 'photos/1880', 'sources', 'people', 'notes'):
            (self.archive / folder).mkdir(parents=True)
        self.file('fha.yaml', b'roots:\n  photos: photos\n  documents: documents\n')
        self.store.keywords.clear()
        self.person()
        for lay in layers:
            lay()

    def pile_makes(self, names, typed, layers):
        """What the pile makes of the item with nothing in its way. An option it
        does not take is left out, as he is told to do."""
        for options in (typed, typed[:-2]):
            self.fresh(*layers)
            before = set(self.records())
            rc, out, err = self.run_cli(*names, *TYPED, *options)
            if made := self.new_records(before):
                return made
        self.fail(f'the pile files nothing: {names} {typed}\n{out}{err}')

    def check(self, item, in_the_way, *, pile, each=EACH, typed=(), clear=None, names=None,
              ending=(), of_two=False, same_place=True, add=lambda command: []):
        """`item` and `in_the_way` lay their files, and `pile` is what he names.
        Of the commands only those with this `ending` are run: one, or `of_two`,
        one after the other. Where the command files another file than the pile
        was to, `names` has it. `clear` lays what the pile then finds."""
        for option in each:
            with self.subTest(typed=option):
                self.fresh(in_the_way, item)
                said = self.run_cli(*pile, *TYPED, *typed, *option, '--dry-run')
                commands = [c for c in self.printed('\n'.join(said[1:])) if c[len(c) - len(ending):] == [*ending]]
                self.assertEqual(len(commands), 2 if of_two else 1, said)
                before = set(self.records())
                for command in commands:
                    rc, out, err = self.run_cli(*command)
                    self.assertEqual(rc, EXIT_CLEAN, f'{command}\n{out}{err}')
                made, left = self.new_records(before), self.waiting()
                want = self.pile_makes(names or pile, [*typed, *ending, *add(command), *option], clear or [item])
                if not same_place:
                    for listed in (f for record in (*made, *want) for f in record[-1]):
                        listed['file'] = Path(listed['file']).name
                self.assertEqual((made, left), (want, self.waiting()), commands)

    def waiting(self):
        return [p for p in self.tree() if p.startswith('inbox/') and not p.startswith('inbox/processed/')]

    @staticmethod
    def its_dest(command):
        return ['--dest', command[command.index('--dest') + 1]]

    def filed(self, files, folder='inbox/before', stype='photo'):
        """The same files under other names, filed by the tool."""
        def lay():
            self.lay(folder, {name.replace('farm', 'house').replace('will', 'testament'): data
                              for name, data in files.items()})
            rc, out, err = self.run_cli(f'{folder}/*', '--type', stype, '--variants', 'one')
            self.assertEqual(rc, EXIT_CLEAN, out + err)
        return lay


class PrintedCommands(PrintedBase):
    # ── A photo of that name is in the library ───────────────────────────────

    def test_a_name_that_is_taken_in_the_library(self):
        def taken():
            for folder in ('_from-archive', 'Farm visit', 'visit'):     # the last is what it would offer
                self.lay(f'photos/{folder}', {'farm.png': OTHER, 'farm-back.png': _png(8)})
        photos = [e for e in EACH if e not in (['--type', 'letter'], ['--physical-location', 'Aunt Ruth'],
                                               ['--dest', 'Farm visit'])]
        for files, typed, each, of_two in (
                ({'farm.png': FRONT}, [], photos, False),
                (PAIR, ['--variants', 'one'], photos[:2], False),
                (PAIR, ['--variants', 'separate'], photos[:2], True)):
            with self.subTest(files=list(files), typed=typed):
                self.check(lambda: self.lay('inbox/visit', files), taken, pile=['inbox/visit/*'], typed=typed,
                           each=each, of_two=of_two, same_place=False)

    def test_the_folder_he_gave_has_that_name_already(self):
        self.file('photos/Farm visit/farm.png', OTHER)
        self.file('inbox/his farm/farm.png', FRONT)
        self.person()
        _rc, out, _err = self.run_cli('inbox/his farm/*', *TYPED, '--dest', 'Farm visit')
        self.assertEqual(self.printed(out), [
            ['inbox/his farm/farm.png', '--type', 'photo', *TYPED, '--dest', 'his farm']])
        self.assertIn(f'--dest {shell_quote("his farm")} --root ', out)

    def test_one_photo_by_itself_keeps_its_title_too(self):
        self.file('photos/_from-archive/farm.png', OTHER)
        self.file('inbox/visit/farm.png', FRONT)
        self.person()
        _rc, _out, err = self.run_cli('inbox/visit/farm.png', *TYPED, '--title', "Ada's farm")
        [command] = self.printed(err)
        self.assertEqual(self.run_cli(*command)[0], EXIT_CLEAN)
        meta = self.record()['meta']
        self.assertEqual((meta['title'], str(meta['source_date']), meta['files'][0]['file']),
                         ("Ada's farm", '1901', 'photos/visit/farm.png'))

    # ── Two of one name in the pile ──────────────────────────────────────────

    def test_two_of_one_name_in_the_pile(self):
        first = {'farm.png': OTHER, 'farm-back.png': _png(8)}
        for files, typed in (({'farm.png': FRONT}, []), (PAIR, ['--variants', 'one'])):
            with self.subTest(files=list(files)):
                self.check(lambda: self.lay('inbox/b visit', files),
                           lambda: self.lay('inbox/a', {name: first[name] for name in files}),
                           pile=['inbox/a/*', 'inbox/b visit/*'], names=['inbox/b visit/*'], typed=typed,
                           each=([], ['--type', 'photo']), clear=[lambda: self.lay('inbox/b visit', files),
                                                                 lambda: self.lay('inbox/a', {
                                                                     name: first[name] for name in files})],
                           add=self.its_dest)

    def test_the_folder_offered_is_free_after_the_pile_is_filed(self):
        self.file('inbox/a/farm.png', OTHER)
        self.file('inbox/b/farm.png', FRONT)
        _rc, out, _err = self.run_cli('inbox/a/*', 'inbox/b/*', '--dest', 'b', '--yes')
        [command] = self.printed(out)
        self.assertEqual(self.its_dest(command), ['--dest', 'b-2'])
        self.assertEqual((self.run_cli(*command)[0], self.waiting()), (EXIT_CLEAN, []))

    # ── A set, and a back that is a document ─────────────────────────────────

    def test_a_photo_and_its_back(self):
        each = [e for e in EACH if e != ['--type', 'letter'] and '--variants' not in e]
        for folder in ('inbox/visit', 'photos/1880'):
            for answer in ('one', 'separate'):
                with self.subTest(folder=folder, answer=answer):
                    self.check(lambda: self.lay(folder, PAIR), lambda: None, pile=[f'{folder}/*'], each=each,
                               ending=['--variants', answer])

    def test_a_set_whose_back_has_notes_of_its_own(self):
        notes = {'farm-back.notes.md': b'---\ntitle: Farm\n---\nIn the hand of Margaret Hartley.\n'}
        self.lay('inbox/visit', PAIR | notes)
        self.person()
        _rc, out, _err = self.run_cli('inbox/visit/*', *TYPED, '--variants', 'one', '--dest', 'Farm visit')
        [command] = self.printed(out)
        self.assertEqual(self.run_cli(*command)[0], EXIT_CLEAN)
        self.assertEqual([(str(r[2]), [f['file'] for f in r[-1]]) for r in self.new_records(set())],
                         [('1901', ['photos/Farm visit/farm-back.png']), ('1901', ['photos/Farm visit/farm.png'])])

    def test_one_source_is_offered_only_when_the_notes_allow_it(self):
        notes = b'---\ntitle: Farm\n---\nIn the hand of Margaret Hartley.\n'
        for back, command in (('png', ['inbox/farm.png', 'inbox/farm-back.png', '--variants', 'separate']),
                              ('pdf', None)):
            for names in (['inbox/farm*'], ['inbox']):
                if names == ['inbox'] and back == 'pdf':
                    continue
                with self.subTest(back=back, names=names):
                    self.fresh(lambda: self.lay('inbox', {'farm.png': FRONT, f'farm-back.{back}': BACK,
                                                          'farm-back.notes.md': notes}))
                    _rc, out, err = self.run_cli(*names)
                    found = [c for c in self.printed(out + err) if '*' not in c[0]]
                    self.assertEqual([c[:2] + c[-2:] for c in found], [command] if command else [])
                    if names != ['inbox']:
                        self.assertIn('Copy what they say into farm.notes.md', out)
                    for words in found:
                        self.assertEqual(self.run_cli(*words)[0], EXIT_CLEAN)
                        self.assertEqual((len(self.records()), self.waiting()), (2, []))

    def test_a_photo_filed_alone_names_the_back_that_was_left(self):
        for answer in ('one', 'separate'):
            for more in (['--dry-run'], []):
                with self.subTest(answer=answer, more=more):
                    self.fresh(lambda: self.lay('inbox', PAIR))
                    _rc, out, _err = self.run_cli('inbox/farm.png', '--variants', answer, *more)
                    self.assertIn('Note: this is farm.png alone. farm-back.png beside it in the inbox was not filed',
                                  out)
                    self.assertNotIn('no variations were found', out)

    def test_a_back_that_is_a_document(self):
        for option in EACH[:-1]:
            if option == ['--type', 'letter']:
                continue
            with self.subTest(typed=option):
                files = {'farm.png': FRONT, 'farm-back.pdf': PDF}
                self.fresh(lambda: self.lay('inbox/visit', files))
                _rc, out, _err = self.run_cli('inbox/visit/*', *TYPED, *option, '--dry-run')
                [command] = self.printed(out)
                rc, out, err = self.run_cli(*command)
                self.assertEqual(rc, EXIT_CLEAN, f'{command}\n{out}{err}')
                made = self.new_records(set())
                kept = option if option[:1] == ['--physical-location'] else []
                self.assertEqual(made, self.pile_makes(['inbox/visit/*'], ['--type', 'letter', *kept], [
                    lambda: self.lay('inbox/visit', files)]))

    # ── One he has already ───────────────────────────────────────────────────

    def test_one_that_is_filed_already(self):
        letters = [['--type', 'letter'], ['--physical-location', 'Aunt Ruth'], ['--dest', 'Farm visit'],
                   ['--variants', 'one']]
        for files, typed, each, stype in (
                ({'farm.png': FRONT}, [], EACH, 'photo'),
                (PAIR, ['--variants', 'one'], EACH[:2], 'photo'),
                (PAIR, ['--variants', 'one', '--type', 'photo'],
                 [['--physical-location', 'Aunt Ruth'], ['--dest', 'Farm visit']], 'photo'),
                (LETTER, [], letters, 'letter'),
                (PAIR, ['--type', 'letter'], letters[1:], 'photo')):
            with self.subTest(files=list(files), typed=typed):
                self.check(lambda: self.lay('inbox/visit', files), self.filed(files, stype=stype),
                           pile=['inbox/visit/*'], typed=typed, each=each)

    def test_a_folder_that_is_filed_already(self):
        def before():
            self.lay('inbox/before', {f'his-{name}': data for name, data in FOLDER.items() if name != 'notes.md'})
            self.assertEqual(self.run_cli('inbox/before/*')[0], EXIT_CLEAN)
        self.check(lambda: self.lay('inbox/deed', FOLDER), before, pile=['inbox/deed', 'inbox/deed/one.png'],
                   each=[e for e in EACH if e != ['--type', 'letter']])

    def test_one_that_came_in_before_under_the_same_name(self):
        """Its original is kept under that name, so no command can file it as it is."""
        for name, data in (('farm.png', FRONT), ('will.txt', b'the will')):
            with self.subTest(name):
                self.fresh(lambda: self.lay('inbox', {name: data}))
                self.assertEqual(self.run_cli('inbox/*')[0], EXIT_CLEAN)
                self.lay('inbox', {name: data})
                _rc, out, _err = self.run_cli('inbox/*')
                for command in self.printed(out):
                    self.fail(command)
                self.assertIn('rename this one in the inbox', out)

    def test_a_set_of_which_only_the_front_is_filed(self):
        """The back in his library joins the source of its front."""
        self.lay('photos/1880', {'house.png': FRONT})
        self.person()
        self.assertEqual(self.run_cli('photos/1880/house.png')[0], EXIT_CLEAN)
        self.lay('photos/1880', {'house-back.png': BACK})
        self.catalog('photos/1880/house.png', 'photos/1880/house-back.png')
        self.lay('inbox/visit', PAIR)
        for typed in ([], ['--variants', 'one']):
            _rc, out, _err = self.run_cli('inbox/visit/*', *TYPED, *typed)
            [command] = self.printed(out)
        rc, out, err = self.run_cli(*command)
        self.assertEqual(rc, EXIT_CLEAN, f'{command}\n{out}{err}')
        [record] = self.records()
        self.assertEqual([(f['file'], f.get('role')) for f in read_record(record)['meta']['files']],
                         [('photos/1880/house.png', None), ('photos/1880/house-back.png', 'back')])

    # ── A copy in his library with no source yet ─────────────────────────────

    def test_a_copy_that_has_no_source_yet(self):
        for files, folder, typed, each in (
                ({'farm.png': FRONT}, 'photos/1880', [], EACH),
                (PAIR, 'photos/1880', ['--variants', 'one'], EACH[:5]),
                (PAIR, 'photos/1880', ['--type', 'letter'], EACH[3:5]),
                ({'farm.png': FRONT}, 'documents/letter', [], EACH),
                (PAIR, 'documents/letter', ['--variants', 'one'], EACH[:5]),
                (LETTER, 'documents/letter', [], EACH)):
            with self.subTest(files=list(files), folder=folder, typed=typed):
                def copy():
                    self.lay(folder, files)
                    if folder.startswith('photos'):
                        (self.archive / '.cache/photos.sqlite').unlink(missing_ok=True)
                        self.catalog(*(f'{folder}/{name}' for name in files))
                one = ['--variants', 'one'] if typed == ['--type', 'letter'] else []
                self.check(lambda: self.lay('inbox/visit', files), copy, pile=['inbox/visit/*'], typed=typed,
                           each=each, names=[f'{folder}/*'], clear=[lambda: self.lay('inbox/visit', files), copy],
                           add=lambda command: one)

    def test_a_pair_he_has_is_said_before_he_is_asked_what_it_is(self):
        """The command to file the copies in the inbox as one source would make a second of each."""
        for folder, names in (('photos/1880', PAIR), ('photos/1880', {'farm.png': FRONT, 'farm-back.pdf': PDF})):
            with self.subTest(names=list(names)):
                self.fresh(lambda: self.lay('inbox', names))
                for name, data in names.items():
                    self.lay('documents/letter' if name.endswith('.pdf') else folder, {name: data})
                (self.archive / '.cache/photos.sqlite').unlink(missing_ok=True)
                self.catalog(*(f'{folder}/{name}' for name in names if name.endswith('.png')))
                _rc, out, _err = self.run_cli('inbox/farm*', *TYPED, '--dry-run')
                self.assertIn('which you already have', out)
                self.assertNotIn('may be one photo', out)
                for command in self.printed(out):
                    self.assertFalse(command[0].startswith('inbox/'), command)
                    self.assertEqual(self.run_cli(*command, '--yes')[0], EXIT_CLEAN)
                self.assertEqual(self.waiting(), sorted(f'inbox/{name}' for name in names))
                if names is PAIR:           # now that they have a source, a note is enough
                    rc, out, _err = self.run_cli(
                        'inbox/farm.png', 'inbox/farm-back.png', '--variants', 'one', '--yes')
                    self.assertEqual((rc, out.count('which you already have')), (EXIT_CLEAN, 2), out)

    def test_a_pair_that_is_filed_already_and_has_notes_on_its_back(self):
        """One source for it would be refused, and of a source each both would be
        left out as copies, so he is given the reason and no command."""
        self.filed(PAIR)()
        self.lay('inbox', PAIR | {'farm-back.notes.md': b'---\ntitle: Farm\n---\nIn the hand of Ada.\n'})
        for typed in ([], ['--variants', 'one']):
            _rc, out, _err = self.run_cli('inbox/farm*', *typed)
            self.assertIn('which you already have', out)
            self.assertEqual(self.printed(out), [])

    def test_naming_both_does_not_file_a_pair_whose_copies_have_no_source(self):
        self.lay('photos/1880', PAIR)
        self.catalog(*(f'photos/1880/{name}' for name in PAIR))
        self.lay('inbox', PAIR)
        rc, out, _err = self.run_cli('inbox/farm.png', 'inbox/farm-back.png', '--variants', 'one', '--yes')
        self.assertEqual((rc, self.records()), (EXIT_ERRORS, []), out)
        self.assertEqual(self.printed(out), [['photos/1880/farm.png', '--variants', 'one']])

    def test_what_he_has_of_a_pair_is_said_with_the_question(self):
        self.lay('photos/1880', {'house.png': FRONT})
        self.catalog('photos/1880/house.png')
        self.lay('inbox', PAIR)
        _rc, out, _err = self.run_cli('inbox/farm*')
        self.assertIn('farm.png is the same file as photos/1880/house.png, which you already have; the names say', out)

    # ── A folder of separate files ───────────────────────────────────────────

    def test_a_folder_of_separate_files(self):
        for files, others in (({'farm.png': FRONT}, {}), (LETTER, {}), (LETTER | {'farm.png': FRONT}, {})):
            for pile in (['inbox/visit', 'inbox/elm.txt'], ['inbox/visit']):
                with self.subTest(files=list(files), pile=pile):
                    if pile == ['inbox/visit'] and 'farm.png' not in files:
                        continue            # by itself it is a folder with no photo in it
                    self.check_a_folder(files, pile)

    def check_a_folder(self, files, pile):
        for option in EACH:
            typed = ['--date', '1901', *option]
            if len(pile) == 1 and option[:1] == ['--physical-location']:
                continue                    # refused for a folder, with no command
            with self.subTest(typed=option):
                self.fresh(lambda: self.lay('inbox/visit', files))
                _rc, out, err = self.run_cli(*pile, *typed, '--dry-run')
                [command] = [c for c in self.printed(out + err) if c[0] == 'inbox/visit/*']
                self.run_cli(*command)
                made = self.new_records(set())
                self.assertEqual(made, self.folder_pile(files, typed))

    def folder_pile(self, files, typed):
        for options in (typed, typed[:2]):
            self.fresh(lambda: self.lay('inbox/visit', files))
            self.run_cli('inbox/visit/*', *options)
            if made := self.new_records(set()):
                return made
        self.fail(f'nothing filed: {typed}')

    def test_one_photo_out_of_a_folder_is_named_with_its_back(self):
        for option, filed in (([], ['photos/visit/farm.png', 'photos/visit/farm-back.png']),
                              (['--dest', 'Farm visit'],
                               ['photos/Farm visit/farm.png', 'photos/Farm visit/farm-back.png']),
                              (['--type', 'letter'], None)):
            with self.subTest(option):
                self.fresh(lambda: self.lay('inbox/visit', PAIR | {'house.png': OTHER}))
                _rc, _out, err = self.run_cli('inbox/visit', '--date', '1901', *option)
                command = self.printed(err)[0]
                rc, out, err = self.run_cli(*command)
                self.assertEqual(rc, EXIT_CLEAN, f'{command}\n{out}{err}')
                [(_title, stype, date, _people, _holder, files)] = self.new_records(set())
                self.assertEqual((date, len(files)), ('1901', 2))
                if filed:
                    self.assertEqual([f['file'] for f in files], filed)
                else:
                    self.assertEqual(stype, 'letter')
                self.assertTrue((self.archive / 'inbox/visit/house.png').is_file())

    def test_a_title_is_kept_for_one_file_and_not_for_several(self):
        for files, title in ((PAIR, 'farm'), ({'farm.png': FRONT}, 'The farm')):
            with self.subTest(files=list(files)):
                self.fresh(lambda: self.lay('inbox/visit', files))
                _rc, _out, err = self.run_cli('inbox/visit', '--title', 'The farm')
                for command, said in zip(self.printed(err), (title, 'farm'), strict=True):
                    self.fresh(lambda: self.lay('inbox/visit', files))
                    self.run_cli(*command, '--variants', 'one')
                    self.assertEqual(self.record()['meta']['title'], said)

    # ── A file that carries the id of a source that is not there ─────────────

    def test_one_that_carries_a_lost_id(self):
        def carries():
            self.store.keywords[str(self.archive / 'photos/1880/farm.png')] = [f'SOURCE: {LOST}']

        def nothing():
            self.store.keywords.clear()

        for files, folder, typed, each in (
                ({'farm.png': FRONT}, 'photos/1880', [], EACH),
                (PAIR, 'photos/1880', ['--variants', 'one'], EACH[:5]),
                ({f'will_{LOST}.txt': b'the will'}, 'documents/letter', [], EACH)):
            with self.subTest(files=list(files), typed=typed):
                for option in each:
                    fits = not (option[:1] == ['--dest'] or (
                        option[:1] == ['--physical-location'] and folder.startswith('photos')))
                    if not fits:
                        continue            # the pile says so first, and names no command
                    with self.subTest(typed=option):
                        self.fresh(lambda: self.lay(folder, files), carries)
                        _rc, out, _err = self.run_cli(f'{folder}/*', *TYPED, *typed, *option, '--dry-run')
                        self.assertEqual(len(self.printed(out)), 1, out)
                        [command] = self.printed(out)
                        rc, out, err = self.run_cli(*command)
                        self.assertEqual(rc, EXIT_CLEAN, f'{command}\n{out}{err}')
                        [(_t, stype, date, people, holder, listed)] = self.new_records(set())
                        self.assertIn(LOST, self.records()[0].name)
                        self.assertEqual((date, len(listed)), ('1901', len(files)))
                        self.assertIn(THOMAS, people)
                        self.assertEqual(stype, option[1] if option[:1] == ['--type'] else
                                         'photo' if folder.startswith('photos') else 'letter')
                        self.assertEqual(holder, option[1] if option[:1] == ['--physical-location'] else None)


class FromAnotherFolder(PrintedBase):
    """He works in another folder and names the archive with `--root`."""

    def as_it_stands(self, words):
        """A printed command, typed again just as it was printed."""
        said = [io.StringIO(), io.StringIO()]
        parser = argparse.ArgumentParser()
        process._add_arguments(parser)
        with (tempfile.TemporaryDirectory() as elsewhere, contextlib.chdir(elsewhere),
              contextlib.redirect_stdout(said[0]), contextlib.redirect_stderr(said[1])):
            if words[0] == 'refile':
                code = process._standalone_main(words)
            else:
                code = process._cmd_process(parser.parse_args(words))
        return int(code), said[0].getvalue(), said[1].getvalue()

    def test_a_command_for_one_file_reaches_the_archive(self):
        self.file('photos/_from-archive/farm.png', OTHER)
        self.file('inbox/visit/farm.png', FRONT)
        code, _out, err = self.as_it_stands(['inbox/visit/farm.png', '--root', str(self.archive)])
        self.assertEqual(code, EXIT_ERRORS)
        [command] = self.printed(err)
        self.assertEqual(self.as_it_stands([*command, '--root', str(self.archive)])[0], EXIT_CLEAN)

    def test_the_command_that_moves_a_photo_to_the_records(self):
        self.file('photos/1880/page.png', FRONT)
        code, out, err = self.as_it_stands(['photos/1880/page.png', '--type', 'census', '--root', str(self.archive)])
        self.assertEqual(code, EXIT_CLEAN, err)
        [command] = self.printed(out)
        code, out, err = self.as_it_stands([*command, '--yes', '--root', str(self.archive)])
        self.assertEqual(code, EXIT_CLEAN, out + err)

    def test_the_other_commands_it_names(self):
        root = f'--root {shell_quote(str(self.archive))}`'
        for words in ([LOST, '--more', 'inbox/x.png', 'back'], ['refile', LOST, '--to', 'photos']):
            _code, _out, err = self.as_it_stands([*words, '--root', str(self.archive)])
            self.assertIn(f'`{fha_launcher()} find {LOST} {root}', err)

    def test_a_root_typed_from_where_he_is(self):
        """It is printed as a whole path, for whichever folder he pastes it in, also
        in what _lib words and in the line that ends the command."""
        self.lay('inbox', LETTER | {'farm.png': FRONT})
        out, err = io.StringIO(), io.StringIO()
        with (contextlib.chdir(self.archive.parent), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err)):
            fha.main(['process', 'inbox/*', '--dry-run', '--root', self.archive.name])
            fha.main(['process', 'inbox/will.txt', '--type', 'letter', '--root', self.archive.name])
        whole = f'--root {shell_quote(str(self.archive))}'
        said = out.getvalue()
        self.assertIn(f'`{fha_launcher()} photoindex {whole}`', said)
        self.assertIn(f'{whole} --yes --expect', said)
        self.assertRegex(said, rf'\nTo undo: {re.escape(fha_launcher())} undo 1 {re.escape(whole)}\n$')

    def test_the_undo_of_a_filing_that_was_cut_short(self):
        said = io.StringIO()
        asked = []

        def cut_off_now(_root, *, filings, typed_root):
            asked.append(typed_root)
            return []
        with (contextlib.chdir(self.archive.parent), contextlib.redirect_stdout(said), contextlib.redirect_stderr(said),
              mock.patch.object(undo, 'cut_off_now', cut_off_now)):
            fha.main(['process', 'inbox/will.txt', '--dry-run', '--root', self.archive.name])
        self.assertEqual([Path(root) for root in asked], [self.archive])

    def test_without_it_nothing_is_added(self):
        with contextlib.chdir(self.archive):
            _code, _out, err = self.as_it_stands_here(['refile', LOST, '--to', 'photos'])
        self.assertIn(f'`fha find {LOST}`', err)

    def test_without_it_a_command_with_a_path_starts_as_his_shell_needs(self):
        """He pastes that one, and PowerShell, a Mac and Linux refuse a bare `fha`."""
        self.lay('documents/letter', {'alpha.txt': b'the deed', 'omega.pdf': PDF})
        self.lay('inbox', {'deed.txt': b'the deed', 'deed-back.pdf': PDF})
        self.lay('inbox/processed', LETTER)
        with contextlib.chdir(self.archive):
            _code, out, _err = self.as_it_stands_here(['inbox/deed.txt', '--dry-run'])
            _code, _out, err = self.as_it_stands_here(['inbox/processed/will.txt', '--dry-run'])
        self.assertEqual([len(re.findall(rf'`{re.escape(start)} process [^`]*{name}', out)) for start in
                          (fha_launcher(), 'fha') for name in ('alpha.txt', 'omega.pdf')], [1, 1, 0, 0], out)
        self.assertIn(f'`{fha_launcher()} find {shell_quote("will")}`', err)

    def as_it_stands_here(self, words):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = process._standalone_main(words)
        return code, out.getvalue(), err.getvalue()


class OneHeHasAlready(PrintedBase):
    def test_a_filed_pair_whose_back_has_notes(self):
        """For a source each every file would be left out as a copy, so that is not offered."""
        self.filed(PAIR)()
        self.lay('inbox/visit', PAIR | {'farm-back.notes.md': b'---\ntitle: Farm\n---\nBy Margaret Hartley.\n'})
        both = ['inbox/visit/farm.png', 'inbox/visit/farm-back.png']
        for names in (['inbox/visit/*'], ['inbox/visit/*', '--variants', 'one'], both, [*both, '--variants', 'one']):
            with self.subTest(names=names):
                code, out, _err = self.run_cli(*names)
                self.assertEqual((code, self.printed(out)), (EXIT_ERRORS, []), out)
                self.assertIn('Copy what they say into farm.notes.md', out)
        # He does what it says, and then there is a command, and it works.
        (self.archive / 'inbox/visit/farm-back.notes.md').rename(self.archive / 'inbox/visit/farm.notes.md')
        _code, out, _err = self.run_cli('inbox/visit/*')
        [command] = self.printed(out)
        self.assertEqual(self.run_cli(*command)[0], EXIT_CLEAN)

    def test_unfiled_copies_with_unrelated_names(self):
        """Both are named, and the commands make one source of them."""
        for folder in ('photos/1880', 'documents/letter'):
            with self.subTest(folder=folder):
                self.fresh()
                self.lay(folder, {'IMG_7.png': FRONT, 'scan3.png': BACK})
                (self.archive / '.cache/photos.sqlite').unlink(missing_ok=True)
                if folder.startswith('photos'):
                    self.catalog(f'{folder}/IMG_7.png', f'{folder}/scan3.png')
                self.lay('inbox/visit', PAIR)
                _code, out, _err = self.run_cli('inbox/visit/*', '--variants', 'one')
                self.assertIn(f'{folder}/IMG_7.png and {folder}/scan3.png, have no source yet', out)
                first, second = re.findall(rf'`{re.escape(fha_launcher())} process ([^`]+)`', out)
                self.assertEqual(self.run_cli(*_words(first))[0], EXIT_CLEAN)
                [record] = self.records()
                sid = read_record(record)['meta']['id']
                code, out, err = self.run_cli(*_words(second.replace("<its s-id>", sid)))
                self.assertEqual(code, EXIT_CLEAN, out + err)
                self.assertEqual([f.get('role') for f in read_record(record)['meta']['files']], [None, 'back'])

    def test_one_file_named_by_itself(self):
        """He is told where the copy is and which record lists it, first; then it is filed as he asked."""
        for files, stype in (({'farm.png': FRONT}, 'photo'), (LETTER, 'letter'), (PAIR, 'letter')):
            with self.subTest(files=list(files), stype=stype):
                self.fresh(self.filed(files, stype=stype))
                [record] = self.records()
                self.lay('inbox/visit', files)
                name = f'inbox/visit/{next(iter(files))}'
                for more in (['--dry-run'], []):
                    code, out, err = self.run_cli(name, '--type', stype, *more)
                    self.assertEqual(code, EXIT_CLEAN, err)
                    self.assertTrue(out.startswith(f'Note: {name} is the same '), out)
                    said = f'It is listed in {record.relative_to(self.archive).as_posix()}.'
                    self.assertEqual(out.count(said), len(files), out)
                    self.assertEqual(len(self.records()), 1 if more else 2)

    def test_one_file_whose_copy_no_record_lists(self):
        self.lay('documents/letter', LETTER)
        self.lay('inbox/visit', LETTER)
        _code, out, _err = self.run_cli('inbox/visit/will.txt', '--dry-run')
        self.assertIn('The copy you have has no source yet, so file that one instead', out)
        [command] = self.printed(out)
        self.assertEqual(self.run_cli(*command)[0], EXIT_CLEAN)
        [record] = self.records()
        self.assertEqual(self.waiting(), ['inbox/visit/will.txt'])

    def test_one_that_came_in_before_is_not_said_to_be_filed(self):
        for _time in range(2):
            self.lay('inbox', LETTER)
            code, out, err = self.run_cli('inbox/will.txt', '--type', 'letter')
        self.assertEqual((code, len(self.records())), (EXIT_ERRORS, 1), err)
        self.assertIn('If you file this one as well, you have the same file twice.', out)

    def test_one_that_has_a_source_and_a_loose_copy(self):
        self.lay('inbox', LETTER)
        self.run_cli('inbox/will.txt', '--type', 'letter')
        [record] = self.records()
        self.lay('documents/loose', {'copy.txt': LETTER['will.txt']})
        _code, out, err = self.run_cli(read_record(record)['meta']['files'][0]['file'])
        self.assertIn('This one has a source already, so there is nothing to file.', out)
        self.assertEqual(self.printed(out + err), [])

    def test_one_whose_name_has_the_id_of_a_source_that_does_not_list_it(self):
        self.lay('inbox', LETTER)
        self.run_cli('inbox/will.txt', '--type', 'letter')
        [record] = self.records()
        listed = self.archive / read_record(record)['meta']['files'][0]['file']
        other = listed.with_name(f'page-two_{read_record(record)["meta"]["id"]}.txt')
        other.write_bytes(b'page two')
        self.lay('documents/loose', {'copy.txt': b'page two'})
        code, out, err = self.run_cli(str(other))
        self.assertIn('This one has a source already, so there is nothing to file.', out)
        self.assertEqual((code, len(self.records()), self.printed(out + err)), (EXIT_ERRORS, 1, []))

    def test_two_copies_in_his_library_do_not_point_at_each_other(self):
        self.lay('documents/letter', {'alpha.txt': b'the deed', 'omega.txt': b'the deed'})
        for name, other in (('alpha', 'omega'), ('omega', 'alpha')):
            _code, out, err = self.run_cli(f'documents/letter/{name}.txt', '--dry-run')
            self.assertIn(f'is the same file as documents/letter/{other}.txt', out)
            self.assertEqual(self.printed(out + err), [])
            # In a pile he gets the one that files the file he named.
            _code, out, _err = self.run_cli(f'documents/letter/{name}.t?t', '--dry-run')
            self.assertEqual(self.printed(out), [[f'documents/letter/{name}.txt']])

    def test_a_pair_of_which_not_every_copy_waits_for_a_source(self):
        """To file the one that does would part it from the other, so no command is given."""
        for front_held in (True, False):
            with self.subTest(front_held=front_held):
                self.fresh()
                self.lay('inbox/before', {'old.txt': b'the deed'} if front_held else {})
                if front_held:
                    self.assertEqual(self.run_cli('inbox/before/old.txt', '--type', 'letter')[0], EXIT_CLEAN)
                self.lay('documents/letter', {'omega.pdf': PDF})
                self.lay('inbox', {'deed.txt': b'the deed', 'deed-back.pdf': PDF})
                _code, out, err = self.run_cli('inbox/deed.txt', '--dry-run')
                self.assertIn('is the same file as documents/letter/omega.pdf', out)
                self.assertEqual(self.printed(out + err), [])
                self.assertNotIn('<its s-id>', out)

    def test_the_front_of_a_pair_whose_copies_have_unrelated_names(self):
        self.lay('documents/letter', {'alpha.txt': b'the deed', 'omega.pdf': PDF})
        self.lay('inbox', {'deed.txt': b'the deed', 'deed-back.pdf': PDF})
        _code, out, _err = self.run_cli('inbox/deed.txt', '--dry-run')
        first, second = re.findall(rf'`{re.escape(fha_launcher())} process ([^`]+)`', out)
        self.assertEqual(self.run_cli(*_words(first))[0], EXIT_CLEAN)
        [record] = self.records()
        code, out, err = self.run_cli(*_words(second.replace('<its s-id>', read_record(record)['meta']['id'])))
        self.assertEqual((code, len(self.records())), (EXIT_CLEAN, 1), out + err)
        self.assertEqual([f.get('role') for f in read_record(record)['meta']['files']], [None, 'back'])

    def test_the_look_does_not_read_every_file(self):
        self.lay('documents/letter', {f'{n}.txt': b'x' * (100 + n) for n in range(20)} | LETTER)
        self.lay('inbox/visit', LETTER)
        real, read = _lib.same_file_bytes, []
        with mock.patch.object(_lib, 'same_file_bytes', lambda a, b: read.append(b) or real(a, b)):
            self.run_cli('inbox/visit/will.txt', '--dry-run')
        self.assertEqual({path.name for path in read}, {'will.txt'})


if __name__ == '__main__':
    unittest.main()
