"""A long command lets others write while it is at work (`_lib.between_two_parts`).

What the owner gets: he files 300 scans, which takes ten minutes, and the note
he or an assistant adds meanwhile is there after a few seconds. And whatever he
takes back afterwards, nothing the other command wrote is ever lost with it.
"""

import contextlib
import json
import os
import random
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
TOOLS = HERE.parent / 'tools'
for folder in (HERE.parent, TOOLS, HERE):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

import _lib  # noqa: E402
import claim  # noqa: E402
import claim_file  # noqa: E402
import process  # noqa: E402
import turns  # noqa: E402
import undo  # noqa: E402
import undo_log  # noqa: E402
import views  # noqa: E402
from test_turns import WithRecords  # noqa: E402
from test_undo_commands import (  # noqa: E402
    CALEB, CENSUS, CENSUS_1880, MARGARET, POEM, THOMAS, THOMAS_RECORD, Keyboard, change, run)
from test_undo_parts import LETTERS, Letters, file_one  # noqa: E402
from test_undo_random import MadeUpCommand, photograph  # noqa: E402

NOTE = 'Rose Hartley has the originals.\n'


@contextlib.contextmanager
def another_command(root: Path):
    """One in a window of its own, that has its turn while the one here lets
    others in. It knows nothing of this one, nor this one of it."""
    assert _lib.let_others_in()
    with (mock.patch.object(undo_log, '_recorder', None),
          undo_log.recording(['person', 'note'], archive_root=root) as recorder):
        yield recorder
    assert _lib.have_turn_back() is None


def note(thing: str) -> str:
    return f'person note {THOMAS} --section stories --text "The {thing} was red."'


class TestTheLongCommands(WithRecords):
    """The real ones, on a copy of example-archive."""

    SCANS = ('ash', 'birch', 'cedar')
    FILE_THEM = 'process inbox/ash.txt inbox/birch.txt inbox/cedar.txt --type letter'

    @contextlib.contextmanager
    def waiting(self, *others):
        """Commands that wait. Each time the long one lets others in, the next
        of them has its turn, in a process of its own. (Or something is done.)"""
        left, wrong, had_its_turn = list(others), [], turns._Turn.wait

        def wait(turn, stopping=None):
            if turn.since is not None and left:
                try:
                    if callable(it := left.pop(0)):
                        it()
                    else:
                        self.assertEqual(self.elsewhere(it)[0], 0)
                except AssertionError as e:   # (the long command would take it for an error of its own)
                    wrong.append(e)
            return had_its_turn(turn, stopping)
        with (mock.patch.object(turns._Turn, 'wait', wait),
              mock.patch.multiple(turns, _A_FEW_SECONDS=0, _LOOK_AGAIN_SECONDS=.01)):
            yield
        for e in wrong:
            raise e
        self.assertEqual(left, [])

    def elsewhere(self, words: str) -> tuple[int, str]:
        """Run a command in a process of its own: (exit code, what it said)."""
        done = subprocess.run(
            [sys.executable, str(TOOLS / 'fha.py'), *shlex.split(words), '--root', str(self.archive)],
            capture_output=True, text=True, encoding='utf-8', timeout=60)
        self.assertNotIn('is still working in this archive', done.stderr)
        print(said := done.stdout + done.stderr)
        return done.returncode, said

    def a_question_nobody_answers(self):
        """The other command has its turn and asks something."""
        other = turns._Turn(self.archive, 'fha claim')
        self.addCleanup(other.let_go)

        def ask():
            self.assertTrue(other.take())
            other.note(asks='Apply? [y/N]', asked=turns.time.time() - 61)
        return ask

    def assert_kept(self, *things: str) -> None:
        """Each note is in his record once, and `fha find` knows it."""
        self.assertLess(run(self.archive, 'index --changed')[0], 2)
        for thing in things:
            self.assertEqual(self.record().count(f'The {thing} was red.'), 1)
            self.assertIn('Found 1 result', run(self.archive, f'find --text {thing}')[1])

    def scans(self) -> None:
        for name in self.SCANS:
            (self.archive / f'inbox/{name}.txt').write_text(f'Dear {name}', encoding='utf-8')

    def filed(self) -> list[str]:
        return sorted(p.name.split('_')[0] for name in self.SCANS
                      for p in (self.archive / 'sources').rglob(f'{name}_*.md'))

    def test_a_filing_of_several_scans(self):
        """Notes come in while he reads the preview, before the first scan and
        between two. He takes the filing back, and the notes stay."""
        self.scans()
        heard, index = [], process.print_index_after_write

        def readline(keyboard, *args):
            heard.append(self.would_wait())
            return super(Keyboard, keyboard).readline(*args)

        def update(*args, **more):
            heard.append(self.would_wait())
            return index(*args, **more)
        with self.waiting(note('gatepost'), note('weathervane'), note('wheelbarrow')):
            code, said = run(self.archive, self.FILE_THEM, 'y\n', lambda _archive: contextlib_all(
                mock.patch.object(Keyboard, 'readline', readline, create=True),
                mock.patch.object(process, 'print_index_after_write', update)))
        self.assertEqual((code, self.filed()), (0, list(self.SCANS)), said)
        self.assertEqual(heard, [None, None])
        self.assert_kept('gatepost', 'weathervane', 'wheelbarrow')
        [filing] = re.findall(r'^ +(\d+) .* fha process ', run(self.archive, 'undo --list')[1], re.M)
        code, said = run(self.archive, f'undo {filing}', 'y\n')
        self.assertEqual((code, self.filed()), (0, []), said)
        for name in self.SCANS:
            self.assertTrue((self.archive / f'inbox/{name}.txt').is_file())
        self.assert_kept('gatepost', 'weathervane', 'wheelbarrow')

    def test_somebody_files_one_of_the_scans_meanwhile(self):
        self.scans()
        with self.waiting(note('gatepost'), 'process inbox/birch.txt --type letter'):
            code, said = run(self.archive, f'{self.FILE_THEM} --yes')
        self.assertEqual((code, self.filed()), (1, list(self.SCANS)), said)
        self.assertIn('Filed 2 of 3.', said)

    def test_somebody_in_them_gets_another_name_meanwhile(self):
        """In an Obsidian vault, where a link has the name of his file in it."""
        with open(self.archive / 'fha.yaml', 'a', encoding='utf-8') as fh:
            fh.write('\nlinks: obsidian\n')
        self.scans()
        with self.waiting(lambda: None, lambda: None, f'person rename {CALEB} "Caleb Corey Hartley"'):
            code, said = run(self.archive, f'{self.FILE_THEM} --people {CALEB} --yes')
        self.assertEqual((code, self.filed()), (0, list(self.SCANS)), said)
        [his] = (self.archive / 'people').rglob(f'*_{CALEB}.md')
        for name in self.SCANS:
            [scan] = (self.archive / 'sources').rglob(f'{name}_*.md')
            self.assertIn(f'[[{his.stem}|Caleb', scan.read_text(encoding='utf-8'))

    def test_an_undo_meanwhile(self):
        """It does not touch a filing that is still at work, and takes back
        what came in between."""
        def of_the_filing():
            code, said = self.elsewhere('undo --yes')
            self.assertEqual((code, self.filed()), (2, ['ash']))
            self.assertIn('is still running. Wait until it has finished.', said)

        def of_a_note():
            self.elsewhere(note('gatepost'))
            self.assertIn('gatepost', self.record())
            self.assertEqual(self.elsewhere('undo --yes')[0], 0)
            self.assertNotIn('gatepost', self.record())
        self.scans()
        with self.waiting(lambda: None, lambda: None, of_the_filing, of_a_note):
            code, said = run(self.archive, f'{self.FILE_THEM} --yes')
        self.assertEqual((code, self.filed()), (0, list(self.SCANS)), said)
        code, said = run(self.archive, 'undo --yes')
        self.assertEqual((code, self.filed()), (0, []), said)

    def saved(self) -> str:
        """A folder with three pages that he saved in the browser."""
        saved = self.archive.with_name('saved')
        for name in self.SCANS:
            (saved / name).mkdir(parents=True)
            (saved / name / 'page.html').write_text(f'<title>{name}</title>', encoding='utf-8')
            (saved / name / 'capture.json').write_text(json.dumps(
                {'url': f'https://example.org/{name}', 'title': name, 'source_type': 'website'}), encoding='utf-8')
        self.addCleanup(shutil.rmtree, saved)
        return saved.as_posix()

    def test_what_he_saved_from_the_web(self):
        with self.waiting(note('gatepost'), note('weathervane')):
            code, said = run(self.archive, f'capture --ingest "{self.saved()}"')
        self.assertEqual((code, 'Ingested 3 bundle(s).' in said), (0, True), said)
        self.assert_kept('gatepost', 'weathervane')

    def test_two_bring_in_what_he_saved(self):
        """Loose files as well. The one looks for a copy of them, and meanwhile
        the other brings in everything there is. The first one has nothing to
        do then, and nothing to complain about."""
        saved = Path(self.saved())
        for name in self.SCANS:
            (saved / f'{name}.pdf').write_bytes(b'%PDF-1.4 ' + name.encode())
        heard, find = [], _lib.HeldFiles.find

        def look(held, *args):
            heard.append(self.would_wait())
            return find(held, *args)
        with (self.waiting(note('gatepost'), note('weathervane'), note('wheelbarrow'), f'capture --ingest "{saved}"'),
              mock.patch.object(_lib.HeldFiles, 'find', look)):
            code, said = run(self.archive, f'capture --ingest "{saved}"')
        self.assertEqual((code, heard), (0, [None]), said)
        self.assertIn('Ingested 3 bundle(s).', said)
        self.assertNotIn('WARNING', said)
        self.assertEqual(len(list((self.archive / 'inbox').glob('*.pdf'))), 3)

    KEPT = {CENSUS: 'geese', CENSUS_1880: 'hens', POEM: 'bees'}
    FROM_A_FILE = 'claim new --from-file ../drafts.yaml'

    def drafts(self) -> Path:
        """A file with the facts of three records."""
        path = self.archive.with_name('drafts.yaml')
        path.write_text(''.join(
            f'- source: {sid}\n  facts:\n    - type: occupation\n      value: Thomas kept {what}\n'
            f'      persons: [{THOMAS}]\n' for sid, what in self.KEPT.items()), encoding='utf-8')
        self.addCleanup(path.unlink, missing_ok=True)
        return path

    def facts_in(self) -> list[str]:
        return [what for sid, what in self.KEPT.items() if f'Thomas kept {what}' in
                _lib.find_source_record_path(self.archive, sid).read_text(encoding='utf-8')]

    def test_facts_from_a_file(self):
        """Notes come in while it works them out and between two records, and
        nobody would have to wait while the index catches up either."""
        self.drafts()
        heard, work_out, index = [], claim_file._Drafts.work_out, claim.index_after_write

        def look(*args):
            heard.append(self.would_wait())
            return work_out(*args)

        def update(*args, **more):
            heard.append(self.would_wait())
            return index(*args, **more)
        with (self.waiting(note('gatepost'), note('weathervane'), note('wheelbarrow')),
              mock.patch.object(claim_file._Drafts, 'work_out', look),
              mock.patch.object(claim, 'index_after_write', update)):
            code, said = run(self.archive, self.FROM_A_FILE)
        self.assertEqual((code, self.facts_in(), heard), (0, [*self.KEPT.values()], [None] * 4), said)
        self.assert_kept('gatepost', 'weathervane', 'wheelbarrow')
        [facts] = re.findall(r'^ +(\d+) .* fha claim new ', run(self.archive, 'undo --list')[1], re.M)
        code, said = run(self.archive, f'undo {facts}', 'y\n')
        self.assertEqual((code, self.facts_in()), (0, []), said)
        self.assert_kept('gatepost', 'weathervane', 'wheelbarrow')
        code, said = run(self.archive, self.FROM_A_FILE)
        self.assertEqual((code, self.facts_in()), (0, [*self.KEPT.values()]), said)

    def test_somebody_changes_one_of_its_records_meanwhile(self):
        """That change stays, and the same command adds what is left out."""
        self.drafts()
        notes = f'source note {CENSUS_1880} --text "The gatepost was red."'
        with self.waiting(lambda: None, notes):
            code, said = run(self.archive, self.FROM_A_FILE)
        self.assertEqual((code, self.facts_in()), (1, ['geese', 'bees']), said)
        self.assertIn('was changed while this ran. That change is kept', said)
        code, said = run(self.archive, self.FROM_A_FILE)
        self.assertEqual((code, self.facts_in()), (0, [*self.KEPT.values()]), said)
        self.assertIn('The gatepost was red.',
                      _lib.find_source_record_path(self.archive, CENSUS_1880).read_text(encoding='utf-8'))

    def test_somebody_in_the_facts_is_taken_back_meanwhile(self):
        """That record waits and says why, and no fact names nobody. Somebody
        who only gets another name is found all the same."""
        walter, emma = (re.search(r'p-\w{10}', run(self.archive, f'person new "{name}"')[1])[0]
                        for name in ('Walter Finch', 'Emma Finch'))
        drafts = self.drafts()
        drafts.write_text(drafts.read_text(encoding='utf-8').replace(THOMAS, walter, 1).replace(
            f'bees\n      persons: [{THOMAS}]', f'bees\n      persons: [{THOMAS}, {emma}]'), encoding='utf-8')
        [made, _emma] = re.findall(r'^ +(\d+) .* fha person new ', run(self.archive, 'undo --list')[1], re.M)[::-1]
        with self.waiting(f'undo {made} --yes', f'person rename {emma} "Emma Lee Finch"'):
            code, said = run(self.archive, self.FROM_A_FILE)
        self.assertEqual((code, self.facts_in()), (1, ['hens', 'bees']), said)
        self.assertIn('\n1 record waits, and no fact of it was written:\n', said)
        self.assertIn(f'  line 3: {walter} was taken out of the archive while this ran. Bring them back, or name '
                      'somebody else.\n', said)

    def test_a_refresh_of_everybodys_page(self):
        with self.waiting(note('gatepost'), note('weathervane')):
            code, said = run(self.archive, 'views refresh')
        self.assertLess(code, 2, said)
        self.assert_kept('gatepost', 'weathervane')

    def test_a_page_that_a_refresh_and_another_command_changed(self):
        """The index need not read what a refresh has written. But it has to
        when another command changed that page too, before the refresh came to
        it or right after."""
        roster = 'Fairview Masonic Lodge roster, 1882 [['
        tom, nobody = f'person aka {THOMAS} --add Tom', lambda: None
        for others, read in (([nobody], 'No record file has changed'), ([tom, nobody], 're-read 1 file'),
                             ([nobody, tom.replace('Tom', 'Ned')], 're-read 1 file')):
            with self.subTest(others):
                change(THOMAS_RECORD, roster, 'Lodge roster [[')(self.archive)     # in a list that the refresh writes
                run(self.archive, 'index --changed')
                with self.waiting(*others):
                    code, said = run(self.archive, f'views refresh --around {THOMAS} {MARGARET} --degrees 0')
                self.assertEqual((code, roster in self.record()), (0, True), said)
                self.assertIn(read, run(self.archive, 'index --changed')[1])
        self.assertIn('also_known_as: [Tom, Ned]', self.record())

    def test_a_page_that_got_another_place(self):
        """The refresh comes to somebody whose record another command has just moved."""
        with self.waiting(f'person promote {CALEB}'):
            code, said = run(self.archive, f'views refresh --around {CALEB} --degrees 0')
        self.assertEqual(code, 0, said)
        self.assertIn('Generated 2 view file(s).', said)

    # When the other one asks something and nobody answers, the long one stops
    # between two things, and says what it has not come to.
    NOBODY = (r'Another fha command is waiting for an answer to "Apply\? \[y/N\]": `fha claim` \(process \d+\), '
              r'started today at \d\d:\d\d\. Nobody has answered for over a minute\. Answer it in its window, '
              r'or close that window\. Then ')

    def test_a_filing_stops(self):
        self.scans()
        with self.waiting(self.a_question_nobody_answers()):
            code, said = run(self.archive, f'{self.FILE_THEM} --yes')
        self.assertEqual((code, self.filed()), (3, []), said)
        self.assertRegex(said, rf'Nothing was changed\. {self.NOBODY}try again\.')
        self.doCleanups()
        with self.waiting(note('gatepost'), note('weathervane'), self.a_question_nobody_answers()):
            code, said = run(self.archive, f'{self.FILE_THEM} --yes')
        self.assertEqual((code, self.filed()), (1, ['ash']), said)
        self.assertRegex(said, rf'The filing stopped before inbox/birch\.txt\. {self.NOBODY}file the rest')
        self.assertIn('Filed 1 of 3.\n\nNot reached, and left where they were:\n'
                      '  inbox/birch.txt\n  inbox/cedar.txt\n', said)

    def test_an_ingest_stops(self):
        with self.waiting(note('gatepost'), self.a_question_nobody_answers()):
            code, said = run(self.archive, f'capture --ingest "{self.saved()}"')
        self.assertEqual(code, 1, said)
        self.assertRegex(said, f'WARNING: it stopped there, .* is still in .*saved\\. {self.NOBODY}run')
        self.assertIn('Ingested 1 bundle(s).', said)

    def test_facts_from_a_file_stop(self):
        nobody, drafts = self.NOBODY.removesuffix(' Then '), self.drafts()
        before = drafts.read_text(encoding='utf-8')
        with self.waiting(self.a_question_nobody_answers()):
            code, said = run(self.archive, self.FROM_A_FILE)
        self.assertEqual((code, self.facts_in(), drafts.read_text(encoding='utf-8')), (3, [], before), said)
        self.assertRegex(said, rf'Nothing was changed\. {self.NOBODY}try again\.')
        self.doCleanups()
        self.drafts()
        with self.waiting(note('gatepost'), note('weathervane'), self.a_question_nobody_answers()):
            code, said = run(self.archive, self.FROM_A_FILE)
        self.assertEqual((code, self.facts_in()), (1, ['geese']), said)
        self.assertRegex(said, rf'Stopped\. 2 records were not reached\. {nobody}\n'
                               'Run the same command again: what is in is left alone')

    def test_a_refresh_stops(self):
        """While it is at the places, and while it is at the people."""
        with self.waiting(self.a_question_nobody_answers()):
            code, said = run(self.archive, 'views refresh')
        self.assertEqual(code, 1, said)
        self.assertRegex(said, rf'WARNING: It stopped half way\. {self.NOBODY}run the same command again')
        self.doCleanups()
        with (self.waiting(self.a_question_nobody_answers()),
              mock.patch.object(views, '_others_first', lambda: None)):
            code, said = run(self.archive, 'views refresh')
        self.assertEqual(code, 1, said)
        self.assertRegex(said, rf'WARNING: the refresh stopped there, with \d+ people to go\. {self.NOBODY}run')


def contextlib_all(*managers):
    """Several of them as one."""
    @contextlib.contextmanager
    def all_of_them():
        with contextlib.ExitStack() as stack:
            for manager in managers:
                stack.enter_context(manager)
            yield
    return all_of_them()


class TestTakingBackWhatTwoChanged(Letters):
    """A long command, and another that adds a note to one of its files."""

    LIST, RECORD, LETTER = 'sources/list.md', 'sources/1912.txt.md', 'letters/1912.txt'

    @contextlib.contextmanager
    def long_command(self):
        with turns.my_turn(['process'], archive_root=self.root), self.command('process', 'inbox'):
            yield

    def write(self, name: str, text: str) -> None:
        with open(self.root / name, 'a', encoding='utf-8') as fh:
            fh.write(text)

    def add_a_note(self, name: str) -> None:
        with another_command(self.root):
            self.write(name, NOTE)

    def assert_refused(self, n: int, *words: str) -> str:
        now = self.look()
        said = self.take_back(n)
        for word in words:
            self.assertIn(word, said)
        self.assertEqual(self.look(), now)
        return said

    def assert_as_before(self) -> None:
        """All of it, but for the dates of what he has put back himself."""
        self.assertEqual({name: what[:2] for name, what in self.look()['archive'].items()},
                         {name: what[:2] for name, what in self.before['archive'].items()})

    def test_the_other_one_first_and_then_the_filing(self):
        """The record of a letter that is filed, that letter, and the list."""
        for name in (self.RECORD, self.LETTER, self.LIST):
            with self.subTest(name), self.long_command():
                for letter in LETTERS:
                    with _lib.one_part(letter, len(LETTERS)):
                        file_one(self.root, letter)
                    if letter == (LETTERS[-1] if name == self.LIST else LETTERS[0]):
                        self.add_a_note(name)
            filing, other = self.numbers()
            self.assert_refused(filing, name, f'undo {other} ')
            self.assertEqual(self.take_back(other), '')
            self.assertNotIn(NOTE, (self.root / name).read_text(encoding='utf-8'))
            self.assertEqual(self.take_back(filing), '')
            self.assertEqual(self.look(), self.before)
            self.doCleanups()
            self.setUp()

    def test_a_file_that_the_two_changed_by_turns(self):
        """The list: the filing writes in it, then the other one, and then the
        filing again. Nobody can take the two apart, so both are refused, and
        he can put the earlier list there by hand."""
        with self.long_command():
            for letter in LETTERS:
                with _lib.one_part(letter, len(LETTERS)):
                    file_one(self.root, letter)
                if letter == LETTERS[0]:
                    self.add_a_note(self.LIST)
        filing, other = self.numbers()
        self.assertIn(NOTE, (self.root / self.LIST).read_text(encoding='utf-8'))
        self.assert_refused(other, f'{self.LIST}  (change {filing} changed it too')
        with self.command('person', 'note'):  # a newer one is no reason to do it by hand
            self.write(self.LIST, 'one more\n')
        newer = self.numbers()[-1]
        for n in (filing, other):
            self.assert_refused(n, f'undo {newer} ')
        self.assertEqual(self.take_back(newer), '')
        said = self.assert_refused(filing, f'{self.LIST}  (change {other} changed it too')
        earlier = self.root / said.partition('the earlier one, from before the command: ')[2].splitlines()[0]
        (self.root / self.LIST).write_bytes(earlier.read_bytes())
        self.assertEqual(self.take_back(filing), '')
        self.assert_as_before()

    def test_or_the_long_one_moves_it_on(self):
        """With the note in it, and so does the folder it is in. To another
        drive it goes as a copy, and it may be a file that the long one made."""
        def to_another_drive(old, new):
            shutil.copy2(old, new)
            old.unlink()
        for name, old, new, move in ((self.LIST, self.LIST, 'sources/all.md', Path.rename),
                                     (self.LIST, 'sources', 'old sources', Path.rename),
                                     (self.LIST, self.LIST, 'sources/all.md', to_another_drive),
                                     ('sources/new.md', 'sources/new.md', 'sources/all.md', to_another_drive)):
            with self.subTest(name=name, old=old, move=move.__name__), self.long_command():
                self.write(name, 'Thomas Hartley\n')
                self.add_a_note(name)
                move(self.root / old, self.root / new)
            long, other = self.numbers()
            moved = name.replace(old, new)
            self.assert_refused(long, moved, *['the earlier one, from before the command: '] * (name == self.LIST))
            self.assert_refused(other, name)
            self.assertIn(NOTE, (self.root / moved).read_text(encoding='utf-8'))
            self.doCleanups()
            self.setUp()

    def test_the_long_one_goes_first_and_takes_a_file_of_the_other_along(self):
        """In the folder that goes home. He did not move it himself, so he is
        not told to put it back."""
        made = self.root / 'old sources/note.md'
        with self.long_command():
            (self.root / 'sources').rename(made.parent)
            with another_command(self.root):
                made.write_text(NOTE, encoding='utf-8')
        long, other = self.numbers()
        self.assertEqual(self.take_back(long), '')
        self.assertTrue((self.root / 'sources/note.md').is_file())
        self.assert_refused(other, 'old sources/note.md, which is sources/note.md now', f'undo --redo {long} ')
        self.assertTrue(undo.run_undo(self.root, long, redo=True).ok)
        for n in (other, long):
            self.assertEqual(self.take_back(n), '')
        self.assertEqual(self.look(), self.before)

    def test_or_the_other_one_moves_it_and_then_the_long_one(self):
        """Each of the two waits for the other then. The long one can go first,
        and leaves out what it made and the other one has moved."""
        new, moved, again = (self.root / f'sources/{name}.md' for name in ('new', 'moved', 'again'))
        with self.long_command():
            new.write_text('Thomas Hartley\n', encoding='utf-8')
            with another_command(self.root):
                new.rename(moved)
            moved.rename(again)
        long, other = self.numbers()
        self.assert_refused(other, 'sources/moved.md, which is sources/again.md now', f'undo {long} ')
        said = undo.run_undo(self.root, long).messages[0].text
        self.assertIn('fha does not find sources/new.md any more', said)
        self.assertIn('Every other file is as it was', said)
        self.assertEqual((moved.exists(), again.exists()), (True, False))


class FromAHat(MadeUpCommand):
    """A command that does things to files, taken from a hat. What it writes
    can be told from what any other one does."""

    def __init__(self, root: Path, rng: random.Random, name: str, *kinds: str) -> None:
        super().__init__(root, rng)
        self.name, self.kinds, self.wrote = name, list(kinds) or self.kinds, []

    def some_bytes(self) -> bytes:
        self.wrote.append(f'<{self.name}, {len(self.wrote)}>'.encode())
        return self.wrote[-1] * self.rng.choice((1, 1, 3))


class TestAnyTwo(unittest.TestCase):
    """A long command and those that it lets in do things to the same files,
    and all of that is taken back in any order. No text of a change that still
    stands may go with another one."""

    ROUNDS = 40

    def test_nothing_that_the_other_one_wrote_is_lost(self):
        with tempfile.TemporaryDirectory(prefix='fha-undo-test-') as folder:
            ends = [play(seed, Path(folder)) for seed in range(self.ROUNDS)]
        self.assertGreater(ends.count('all of it'), self.ROUNDS / 4)
        self.assertGreater(ends.count('by hand'), 0)


def play(seed: int, folder: Path) -> str:
    """One round. Returns how far he got with `fha undo`."""
    rng, root = random.Random(seed), folder / f'archive {seed}'
    for n, name in enumerate(('fha.yaml', 'people/a.md', 'people/b.md', 'sources/c.jpg', 'sources/n1.md')):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(rng.randbytes(20_000) if name.endswith('.jpg') else f'file: {n}\n'.encode())
    before, story, stands = photograph(root), [f'round {seed}'], {}

    def done(recorder, command) -> None:
        story.extend(f'  {command.name}: {what}' for what in command.did)
        if recorder.log is not None:          # else it changed nothing
            stands[recorder.log.number] = command

    def on_the_disk(state: dict) -> set[bytes]:
        texts = [what[0] for what in state.values() if what != 'folder']
        return {mark for command in stands.values() for mark in command.wrote
                if any(mark in text for text in texts)}
    long, parts = FromAHat(root, rng, 'long'), rng.random() < .5
    with mock.patch.object(os, 'fsync', lambda _fd: None):       # which takes most of the time
        with (turns.my_turn(['long'], archive_root=root),
              undo_log.recording(['long'], archive_root=root, quiet=True) as first):
            for turn in range(rng.choice((2, 3, 4))):
                with _lib.one_part('a part', 9) if parts else contextlib.nullcontext():
                    for _ in range(rng.choice((1, 2, 4))):
                        long.one_thing()
                with another_command(root) as second:
                    other = FromAHat(root, rng, f'other {turn}', 'do_append', 'do_append', 'do_write', 'do_make',
                                     'do_write_and_replace', 'do_rename', 'do_delete')
                    other.one_thing()
                done(second, other)
                long.did.append(f'(then other {turn})')
        done(first, long)
        while stands:
            said = []
            for n in rng.sample(sorted(stands), len(stands)):
                was = photograph(root)
                result = undo.run_undo(root, n)
                now = photograph(root)
                said.append(f'undo {n} ({stands[n].name}): {result.messages[0].text}')
                if result.ok:
                    del stands[n]
                    lost = on_the_disk(was) - on_the_disk(now)
                    assert not lost, '\n'.join([*story, *said, f'lost: {lost}'])
                    break
                assert now == was, '\n'.join([*story, *said, 'refused, but something is changed'])
            else:
                # Not one of them, each because of another? There is a way by hand then, or by a --redo.
                assert any('is left alone' in it or '--redo' in it for it in said), '\n'.join([*story, *said])
                return 'by hand'
            story += said
    # (Not always where it was: he has not taken them back in the order in which they came.)
    lost = {name for name, what in before.items() if what[0] not in [w[0] for w in photograph(root).values()]}
    assert not lost, '\n'.join([*story, f'lost: {lost}'])
    return 'all of it'


if __name__ == '__main__':
    unittest.main()
