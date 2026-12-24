"""`fha undo` as he uses it: what it shows, asks, refuses and says afterwards.

What the owner gets: "I just did the wrong thing. Put it back." One word does
that, he sees what will happen before he says yes, it never touches a file he
has changed since, and if it is cut off part way, running it once more settles
it.

These run on copies of example-archive with the real commands.
tests/test_undo_commands.py shows that every command can be undone,
tests/test_undo_recorder.py how a change is kept, and tests/test_undo_random.py
plays random ones with trouble on the way.
"""

import contextlib
import io
import itertools
import json
import os
import random
import re
import shlex
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from fnmatch import fnmatch
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
for folder in (HERE.parent, HERE.parent / 'tools', HERE):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

import fha  # noqa: E402
import photoindex  # noqa: E402
import serve  # noqa: E402
import site_changes  # noqa: E402
import undo  # noqa: E402
import undo_log  # noqa: E402
from _lib import (  # noqa: E402
    PUBLISH_KEYWORD, Result, load_fha_yaml, photoindex_status, result_fail, shell_quote,
)
from index_equivalence import assert_matches_full_rebuild  # noqa: E402
from keyword_fixture_files import EXIFTOOL, fixture_bytes  # noqa: E402
from test_undo_commands import (  # noqa: E402
    ALEX, CAESAR, CAESAR_RECORD, CALVIN, CENSUS, CENSUS_RECORD, EDWIN, JAMES_RECORD, LETTER, SET_ASIDE,
    SUGGESTED, THOMAS, THOMAS_RECORD, Keyboard, act, make_archive, run, somebody_new, tree,
)
from test_undo_random import Trouble  # noqa: E402

SEX = f'person set-sex {THOMAS} unknown'      # changes one record
TITLE = f'source set-title {CENSUS} "The census of 1850"'     # another one
ROSE = 'person new "Rose Tillman" --sex F --birth 1871'       # makes one
MERGE = f'confirm merge {CAESAR} --into {THOMAS} --reason "The same man"'    # several, and deletes one
FILING = 'process inbox/mill-letter.txt --type letter --title "About the mill"'


def as_shown(words: str) -> str:
    """A command as fha shows it, for a regular expression: with the quotes
    that this computer's own command line takes."""
    return re.escape(' '.join(map(shell_quote, ['fha', *shlex.split(words)])))


class Undo(unittest.TestCase):
    """A copy of the example archive for each test, with its index made."""

    @classmethod
    def setUpClass(cls) -> None:
        folder = tempfile.TemporaryDirectory(prefix='fha-undo-test-', ignore_cleanup_errors=True)
        cls.addClassCleanup(folder.cleanup)
        cls.top = Path(folder.name)
        cls.ready = make_archive(cls.top)

    def setUp(self) -> None:
        self.archive = self.top / self.id().rsplit('.', 1)[-1][:60]
        shutil.copytree(self.ready, self.archive)
        self.before = tree(self.archive)

    def fha(self, words: str, answers: str = '', *, gives: int | None = None, during=None) -> str:
        """Run a command; returns what it said. `gives` is the exit code it
        must have; without one, anything but an error."""
        code, said = run(self.archive, words, answers, during)
        if gives is None:
            self.assertLess(code, 2, said)
        else:
            self.assertEqual(code, gives, said)
        return said

    def path(self, rel: str) -> Path:
        return self.archive / rel

    def text(self, rel: str) -> str:
        return self.path(rel).read_bytes().decode('utf-8')

    def write(self, rel: str, text: str) -> None:
        self.path(rel).write_bytes(text.encode('utf-8'))

    def assert_as_it_was(self) -> None:
        self.assertEqual(tree(self.archive), self.before)

    def listed(self, words: str = 'undo --list') -> list[str]:
        """What `--list` says, one string for each change, the oldest first. It
        fits in a window of 80 columns."""
        said = self.fha(words)
        self.assertLessEqual(max(map(len, said.splitlines())), 80, said)
        return [' '.join(one.split()) for one in reversed(re.findall(r'(?m)^ *\d+  .+(?:\n {20}.+)*', said))]

    def states(self) -> list[str]:
        return [(re.findall(r'\[([^\]]+)\]$', one) or [''])[0] for one in self.listed()]


class TestHeTakesItBack(Undo):
    def test_it_shows_the_last_change_and_asks(self):
        self.fha(SEX)
        after = tree(self.archive)
        said = self.fha('undo', 'n\n', gives=0)
        for words in ('Change 1, today at ', "Set or correct a person's sex", f'  fha {SEX}',
                      'To take it back, this will:', 'Put back the earlier text of:',
                      THOMAS_RECORD, 'Take this change back? [y/N]', 'Nothing was changed.'):
            self.assertIn(words, said)
        self.assertEqual(tree(self.archive), after)
        said = self.fha('undo', 'y\n', gives=0)
        self.assertIn('Taken back. Every file is as it was before that command.', said)
        self.assertRegex(said, r'To make the change again: \S*fha undo --redo 1\n')
        self.assert_as_it_was()
        self.assertIn('Make this change again? [y/N]', self.fha('undo --redo', 'n\n', gives=0))
        said = self.fha('undo --redo', 'y\n', gives=0)
        self.assertIn('Made again. Every file is as it was before you took it back.', said)
        self.assertEqual(tree(self.archive), after)

    def test_what_happens_to_each_file_is_in_plain_words(self):
        self.fha(ROSE)
        said = self.fha('undo --dry-run', gives=0)
        self.assertRegex(said, 'Delete, because this command made them:\n    '
                               r'people/stubs/tillman__rose_p-\w{10}\.md')
        self.fha(MERGE)
        said = self.fha('undo --dry-run', gives=0)
        self.assertIn('Bring back, because this command deleted them:\n    ' + CAESAR_RECORD, said)

    def test_with_nobody_to_ask_it_only_shows(self):
        self.fha(SEX)
        after = tree(self.archive)
        said = self.fha('undo', gives=0, during=lambda _archive: mock.patch.object(
            Keyboard, 'isatty', lambda _self: False))
        self.assertIn(THOMAS_RECORD, said)
        self.assertRegex(said, r'Nothing was changed\. To do it: \S*fha undo 1 --yes')
        self.assertEqual(tree(self.archive), after)

    def test_a_dry_run_only_shows(self):
        self.fha(SEX)
        after = tree(self.archive)
        self.assertIn('Nothing was changed (--dry-run).', self.fha('undo --dry-run --yes', gives=0))
        self.assertEqual(tree(self.archive), after)
        self.assertEqual(self.states(), [''])

    def test_ctrl_c_at_the_question(self):
        self.fha(SEX)
        after = tree(self.archive)
        said = self.fha('undo', gives=3, during=lambda _archive: mock.patch.object(
            undo, '_prompt', side_effect=KeyboardInterrupt))
        self.assertIn('Stopped (Ctrl+C). Nothing was changed.', said)
        self.assertEqual(tree(self.archive), after)

    def test_twice_goes_back_two_steps_and_redo_comes_forward_again(self):
        self.fha(SEX)
        one = tree(self.archive)
        self.fha(TITLE)
        two = tree(self.archive)
        self.fha('undo --yes', gives=0)
        self.assertEqual(tree(self.archive), one)
        self.fha('undo --yes', gives=0)
        self.assert_as_it_was()
        self.assertEqual(self.states(), ['taken back', 'taken back'])
        self.assertRegex(self.fha('undo --yes', gives=0),
                         r'There is nothing more to take back\. To make the change again that you took '
                         r'back last: \S*fha undo --redo 1\n')
        self.assertIn('To make it again, this will:', self.fha('undo --redo --yes', gives=0))
        self.assertEqual(tree(self.archive), one)
        self.fha('undo --redo --yes', gives=0)
        self.assertEqual(tree(self.archive), two)
        self.assertEqual(self.states(), ['', ''])
        self.assertIn('Nothing has been taken back, so there is nothing to make again.',
                      self.fha('undo --redo --yes', gives=0))

    def test_an_older_one(self):
        self.fha(SEX)
        self.fha(TITLE)
        self.fha(ROSE)
        for n, (one, words) in enumerate(zip(self.listed(), (SEX, TITLE, ROSE), strict=True), 1):
            self.assertRegex(one, rf'^{n} today at \d\d:\d\d 1 file {as_shown(words)}')
        self.fha('undo 1 --yes', gives=0)
        now = tree(self.archive)
        thomas = os.path.split(THOMAS_RECORD)
        self.assertEqual(now['/'.join(thomas)], self.before['/'.join(thomas)])
        self.assertIn('The census of 1850', self.text(CENSUS_RECORD))
        self.assertEqual(self.states(), ['taken back', '', ''])
        for n in (3, 2):                      # the last one that stands is next
            self.assertIn(f'Change {n}, ', self.fha('undo --yes', gives=0))
        self.assert_as_it_was()

    def test_things_he_may_type_wrong(self):
        self.assertIn('fha has kept no changes for this archive yet.', self.fha('undo --list', gives=0))
        self.fha(SEX)
        self.assertIn('There is no change 7.', self.fha('undo 7 --yes', gives=1))
        self.assertIn('has not been taken back', self.fha('undo --redo 1 --yes', gives=2))
        self.assertIn('--list stands alone', self.fha('undo 1 --list', gives=2))
        self.assertIn('--list must be 1 or more', self.fha('undo --list 0', gives=2))
        self.fha('undo --yes', gives=0)
        self.assertRegex(self.fha('undo 1 --yes', gives=2),
                         r'has already been taken back\. To make it again: \S*fha undo --redo 1')

    def test_more_of_them_than_the_list_shows(self):
        """An assistant makes that many in a few minutes. He can see them all."""
        for n in range(23):
            with undo_log.recording(['test', str(n)], archive_root=self.archive, quiet=True):
                self.write('notes/today.md', str(n))
        self.assertRegex(self.fha('undo --list', gives=0),
                         r'(?m)^       and 3 older changes\. To see them: \S*fha undo --list 23$')
        self.assertEqual([len(self.listed(f'undo --list {n}'.rstrip())) for n in ('', 21, 23, 60)], [20, 21, 23, 23])
        self.assertNotIn('older change', self.fha('undo --list 23', gives=0))

    def test_a_command_that_makes_no_records_is_passed_over(self):
        self.fha(SEX)
        self.path('generated').mkdir(exist_ok=True)
        self.fha('gedcom --all --out generated/tree.ged')
        said = self.fha('undo --yes', gives=0)
        self.assertRegex(said, r'Passed over: `fha gedcom --all --out generated/tree.ged .*`, today at')
        self.assertIn('changed none of your records', said)
        self.assert_as_it_was()

    def test_an_action_in_the_workbench_is_one_too(self):
        code, _said = act(self.archive, 'claim.review', {'claim_id': SUGGESTED, 'status': 'accepted'})
        self.assertEqual(code, 0)
        self.assertNotEqual(tree(self.archive), self.before)
        said = self.fha('undo --yes', gives=0)
        self.assertIn(f'fha claim {SUGGESTED} --status accepted', said)
        self.assert_as_it_was()

    def test_the_workbench_says_when_a_change_was_too_big_to_keep(self):
        with mock.patch.object(undo_log, 'KEEP_BYTES', 10):
            _code, said = act(self.archive, 'claim.review',
                              {'claim_id': SUGGESTED, 'status': 'accepted'})
        self.assertIn('This change cannot be taken back with `fha undo`', said)
        self.assertNotIn('To undo: ', said)


class TestAfterwards(Undo):
    def test_the_index_is_what_a_full_rebuild_would_make(self):
        self.fha(MERGE)
        self.fha(ROSE)
        for words in ('undo --yes', 'undo --yes', 'undo --redo --yes'):
            said = self.fha(words, gives=0)
            self.assertIn('The search index is up to date with this change.', said)
            assert_matches_full_rebuild(self, self.archive)

    def test_a_summary_fha_wrote_is_not_taken_for_his_own_words(self):
        """fha remembers what it last wrote in the summary of a person record,
        so that it can tell when he typed there. After an undo that is no
        longer what is there, and it was not him."""
        died = '**Died:** 3 November 2015'
        self.fha('views refresh')
        self.fha('claim c-fe0000001a --date 2015-11-04')
        self.fha('views refresh')
        self.assertNotIn(died, self.text(JAMES_RECORD))
        self.fha('undo --yes', gives=0)
        self.assertIn(died, self.text(JAMES_RECORD))
        for words in ('lint', 'views refresh'):
            self.assertNotIn('changed by hand', self.fha(words))
        self.assertNotIn(died, self.text(JAMES_RECORD))

    def test_a_line_of_his_own_in_a_list_is_still_known_as_his(self):
        """He typed it in a list that fha makes. A refresh wrote over it, and
        said so, and he took that back. The next one must say so again."""
        self.fha('views refresh')
        self.write(THOMAS_RECORD, self.text(THOMAS_RECORD).replace(
            '<!-- GENERATED-END', '- HIS OWN LINE\n<!-- GENERATED-END', 1))
        self.fha('index')
        self.fha(SEX)                         # which leaves the list alone
        self.fha('undo --yes', gives=0)
        self.assertIn('changed by hand', self.fha('views refresh'))
        for words, his in (('undo --yes', True), ('undo --redo --yes', False), ('undo --yes', True)):
            with self.subTest(words):
                self.fha(words, gives=0)
                self.assertEqual(('HIS OWN LINE' in self.text(THOMAS_RECORD),
                                  'changed by hand' in self.fha('lint')), (his, his))

    def test_the_pairs_he_had_dismissed_long_ago(self):
        """An older archive has them in .cache/, and the next `fha confirm
        dismiss` moves them to notes/. There is no other list of them."""
        old, new = (self.path(f'{folder}/cooccur_dismissed.json') for folder in ('.cache', 'notes'))
        new.unlink(missing_ok=True)
        old.write_text(json.dumps({'pairs': [[THOMAS, CALVIN]]}), encoding='utf-8')

        def lists() -> list:
            return [path.read_bytes() if path.exists() else None for path in (old, new)]
        before = lists()
        self.fha(f'confirm dismiss {THOMAS} {CAESAR}', gives=0)
        after = lists()
        self.assertIsNone(after[0])
        for words, wanted in (('undo --yes', before), ('undo --redo --yes', after)):
            self.fha(words, gives=0)
            self.assertEqual(lists(), wanted)

    def test_a_photo_he_took_back_from_the_family_site(self):
        """It gets the date back that the photo catalog has for it. The catalog
        reads it again all the same, and is not used until then."""
        photo = self.path('photos/lake.jpg')
        photo.write_bytes(b'a picture')

        def write(path, *, add, **_more) -> None:            # in place of exiftool
            with open(path, 'ab') as fh:
                fh.write(''.join(add).encode())

        def read(paths, _fields=None) -> list[dict]:
            return [{'SourceFile': str(p), 'Keywords':
                     [PUBLISH_KEYWORD] * p.read_bytes().endswith(PUBLISH_KEYWORD.encode())}
                    for p in paths]

        def assert_marked(marked: bool) -> None:
            self.assertEqual(photoindex_status(self.archive, load_fha_yaml(self.archive))[0], 'stale')
            self.fha('photoindex')
            with contextlib.closing(sqlite3.connect(self.path('.cache/photos.sqlite'))) as catalog:
                self.assertEqual(catalog.execute('SELECT keyword FROM photo_keywords WHERE path=?',
                                                 ('photos/lake.jpg',)).fetchall(),
                                 [(PUBLISH_KEYWORD,)] * marked)
        with (mock.patch.object(photoindex, '_run_exiftool', read),
              mock.patch.object(photoindex, 'write_embedded_keywords', write)):
            self.fha('photoindex')
            self.fha('photoindex publish photos/lake.jpg', 'y\n', gives=0)
            for words, marked in (('undo --yes', False), ('undo --redo --yes', True),
                                  ('undo --yes', False)):
                with self.subTest(words):
                    self.assertIn('photoindex` to refresh the photo catalog', self.fha(words, gives=0))
                    assert_marked(marked)
            # and with nothing between the two
            for words in ('undo --redo --yes', 'undo --yes', 'undo --redo --yes'):
                self.fha(words, gives=0)
            assert_marked(True)

    def test_somebody_who_is_back_from_a_set_aside(self):
        """When he has read the photos again meanwhile, the photo catalog does
        not know that they are in one. So he hears that it is time to do that
        once more, as he does from `fha set-aside --undo`."""
        self.path('photos/lake.jpg').write_bytes(b'a picture')

        def read(paths, _fields=None) -> list[dict]:         # in place of exiftool
            return [{'SourceFile': str(p), 'Keywords': [EDWIN] * (p.name == 'lake.jpg')} for p in paths]

        def on_it() -> list[tuple]:
            with contextlib.closing(sqlite3.connect(self.path('.cache/photos.sqlite'))) as catalog:
                return catalog.execute('SELECT DISTINCT person_ref FROM photo_people WHERE path=?',
                                       ('photos/lake.jpg',)).fetchall()
        with mock.patch.object(photoindex, '_run_exiftool', read):
            self.fha('photoindex')
            self.assertEqual(on_it(), [(EDWIN,)])
            self.fha(SET_ASIDE, 'y\n')
            self.fha('photoindex')
            self.assertEqual(on_it(), [])
            for words, back in (('undo --yes', True), ('undo --redo --yes', False), ('undo --yes', True)):
                with self.subTest(words):
                    said = self.fha(words, gives=0)
                    self.assertEqual('photoindex` to refresh the photo catalog' in said, back, said)
            self.fha('photoindex')
            self.assertEqual(on_it(), [(EDWIN,)])

    def test_somebody_who_is_private_again(self):
        """The site he built meanwhile still shows them, and he hears that, as
        he does from the command that keeps somebody private."""
        def built(mode: str) -> None:
            folder = self.path('.cache/site-builds')
            folder.mkdir(exist_ok=True)
            (folder / f'journal-{mode}.jsonl').write_text(json.dumps({'mode': mode}) + '\n', encoding='utf-8')
        commands = (f'person restrict {CAESAR}', f'person set-living {ALEX} true', f'source restrict {CENSUS}')
        sentence = 'still shows things as they were. Run `fha site --full` before you share it again.'
        for words in commands:
            self.fha(words)
        for mode, hears in (('', False), ('linked', False), ('standalone', True)):
            if mode:
                built(mode)
            for n, words in enumerate(commands, 1):
                for again in ('', '--redo '):
                    with self.subTest(words, mode=mode, again=again):
                        self.assertEqual(sentence in self.fha(f'undo {again}{n} --yes', gives=0), hears)
        self.fha(SET_ASIDE, 'y\n')
        for words in ('undo --yes', 'undo --redo --yes'):
            self.assertIn(sentence, self.fha(words, gives=0))
        self.fha(f'person set-sex {ALEX} F')
        self.assertNotIn(sentence, self.fha('undo --yes', gives=0))

    def test_a_site_from_before_the_change_is_right_again(self):
        """He keeps somebody private and takes that back at once. The site he
        built that morning shows them as it should, and to build it again takes
        most of an hour. So he hears of it only when it does show otherwise."""
        def built(finished: bool = True) -> None:
            folder = self.path('.cache/site-builds')
            folder.mkdir(exist_ok=True)
            head = {'t': 'head', 'mode': 'standalone', 'inputs': site_changes.scan_inputs(self.archive)}
            (folder / 'journal-0123456789abcdef.jsonl').write_text(
                ''.join(json.dumps(line, separators=(',', ':')) + '\n' for line in (
                    head, {'t': 'unit'}, *[{'t': 'end', 'outputs': {}}] * finished)), encoding='utf-8')

        def hears(words: str) -> bool:
            return 'Run `fha site --full` before you share it again.' in self.fha(f'{words} --yes', gives=0)
        for words in (f'person restrict {CAESAR}', f'person set-living {ALEX} true', f'source restrict {CENSUS}',
                      SET_ASIDE):
            with self.subTest(words):
                built()
                self.fha(words, 'y\n')
                self.assertFalse(hears('undo'))
                self.assertTrue(hears('undo --redo'))
                built()                       # one that knows of it
                self.assertTrue(hears('undo'))
                self.assertFalse(hears('undo --redo'))
                self.assertTrue(hears('undo'))
        # He lifts it, and takes only that back: the site from before shows them.
        built()
        self.fha(f'person restrict {CAESAR}')
        self.fha(f'person restrict {CAESAR} --off')
        self.assertTrue(hears('undo'))
        self.assertFalse(hears('undo'))
        built(finished=False)                 # nobody can tell what is in the folder
        self.fha(f'person restrict {CAESAR}')
        self.assertTrue(hears('undo'))

    def test_a_command_that_only_wrote_lists_points_at_the_change_before_it(self):
        self.fha(SEX)
        self.fha(TITLE)
        self.fha('views refresh')
        said = self.fha('undo --dry-run', gives=0)
        self.assertRegex(said, 'It only wrote lists that fha makes from your records. The change '
                               'before it is 2, `fha source set-title')

    def test_the_files_have_their_old_dates(self):
        """So whatever compares dates (a backup, the quick site build) sees the
        files it knew."""
        def dates() -> dict:
            return {p: p.stat().st_mtime_ns for folder in ('people', 'sources')
                    for p in self.path(folder).rglob('*.md')}
        then = dates()
        self.fha(MERGE)
        after = dates()
        self.fha('undo --yes', gives=0)
        self.assertEqual(dates(), then)
        self.fha('undo --redo --yes', gives=0)
        self.assertEqual(dates(), after)


class TestALaterEditIsNeverLost(Undo):
    def test_a_file_he_changed_by_hand_is_named_and_left(self):
        earlier = self.text(THOMAS_RECORD)
        self.fha(SEX)
        self.write(THOMAS_RECORD, self.text(THOMAS_RECORD) + '\nHe kept bees.\n')
        after = tree(self.archive)
        said = self.fha('undo --yes', gives=2)
        self.assertRegex(said, r'Change 1 \(`fha person set-sex .+`, today at [0-9:]+\) cannot be taken '
                               'back, because files it touched have been changed since')
        self.assertIn('Somebody changed these by hand or with another program, and that is left '
                      f'alone:\n  {THOMAS_RECORD}', said)
        self.assertEqual(tree(self.archive), after)
        self.assertIn('Your own words are only in that file. To undo it by hand, open both files and copy '
                      'what you want from the earlier one.\n', said)
        copy = re.search(r'the earlier one, from before the command: (.+)', said).group(1)
        self.assertEqual(self.text(copy), earlier)
        # He does that, and then there is nothing left to do.
        shutil.copyfile(self.path(copy), self.path(THOMAS_RECORD))
        self.assertIn('That has been done already', self.fha('undo --yes', gives=0))
        self.assert_as_it_was()

    def test_all_or_nothing(self):
        """One file of several was changed since: none of them goes back until
        he has done what it says, and that does not cost him his own words."""
        self.fha(MERGE)
        self.write(THOMAS_RECORD, self.text(THOMAS_RECORD) + '\nHe kept bees.\n')
        after = tree(self.archive)
        said = self.fha('undo --yes', gives=2)
        self.assertEqual(tree(self.archive), after)
        self.assertFalse(self.path(CAESAR_RECORD).exists())
        self.assertIn(f"""
To have the rest taken back all the same:
  1. Copy your own words out of {THOMAS_RECORD}.
  2. Put the earlier file in its place.
  3. Run this again.
  4. Type your words back in.
""", said)
        copy = re.search(r'the earlier one, from before the command: (.+)', said).group(1)
        shutil.copyfile(self.path(copy), self.path(THOMAS_RECORD))
        self.fha('undo --yes', gives=0)
        self.assert_as_it_was()

    def test_a_file_he_deleted_or_made_since(self):
        self.fha(SEX)
        self.path(THOMAS_RECORD).unlink()
        self.assertIn(f'{THOMAS_RECORD}  (deleted, or moved out of the archive)', self.fha('undo --yes', gives=2))
        then = self.text(CAESAR_RECORD)
        self.fha(f'confirm merge {CAESAR} --into p-cd795c61e0 --reason "The same man"', gives=None)
        self.write(CAESAR_RECORD, 'my own notes\n')
        said = self.fha('undo --yes', gives=2)
        self.assertIn(f'{CAESAR_RECORD}  (there is a new file with that name)', said)
        self.assertIn(f'  1. Move {CAESAR_RECORD} out of the archive, to your desktop for instance.\n'
                      '  2. Run this again.\n', said)
        self.path(CAESAR_RECORD).rename(self.path('notes/mine.md'))
        self.fha('undo --yes', gives=0)
        self.assertEqual(self.text(CAESAR_RECORD), then)
        self.assertEqual(self.text('notes/mine.md'), 'my own notes\n')

    def test_a_dry_run_refuses_too_and_leaves_no_copies(self):
        self.fha(SEX)
        self.write(THOMAS_RECORD, 'mine\n')
        self.assertNotIn('the earlier one, from before the command', self.fha('undo --dry-run', gives=2))
        self.assertFalse(self.path('.cache/undo/earlier').exists())

    def test_a_file_that_was_only_touched_is_the_same_file(self):
        self.fha(SEX)
        os.utime(self.path(THOMAS_RECORD), (time.time() + 90, time.time() + 90))
        self.fha('undo --yes', gives=0)
        self.assert_as_it_was()

    def test_a_program_that_keeps_the_date_does_not_hide_an_edit(self):
        self.fha(SEX)
        record = self.path(THOMAS_RECORD)
        st = record.stat()
        record.write_bytes(record.read_bytes().replace(b'Hartley', b'HARTLEY'))
        os.utime(record, ns=(st.st_atime_ns, st.st_mtime_ns))
        self.assertIn(THOMAS_RECORD, self.fha('undo --yes', gives=2))
        self.assertIn(b'HARTLEY', record.read_bytes())

    def test_a_newer_command_is_named_and_goes_first(self):
        self.fha(SEX)
        self.fha(TITLE)
        self.fha(f'person set-sex {THOMAS} F')
        after = tree(self.archive)
        said = self.fha('undo 1 --yes', gives=2)
        self.assertRegex(said, r'A newer fha command changed them\. Take that back first:\n'
                               r'  \S*fha undo 3    \(fha person set-sex \S+ F')
        self.assertNotIn('by hand', said)
        self.assertEqual(tree(self.archive), after)
        self.fha('undo 3 --yes', gives=0)
        self.fha('undo 1 --yes', gives=0)
        self.fha('undo --yes', gives=0)
        self.assert_as_it_was()

    def test_a_set_aside_points_at_its_own_undo(self):
        """That one can work around what he has changed since."""
        self.fha(SET_ASIDE, 'y\n')
        folder = next(p.name for p in self.path('set-aside').iterdir() if p.is_dir())
        self.write(f'set-aside/{folder}/MANIFEST.md',
                   self.text(f'set-aside/{folder}/MANIFEST.md') + '\nMy own note.\n')
        self.assertRegex(self.fha('undo --yes', gives=2), rf'fha set-aside --undo {folder}\n')
        self.fha(f'set-aside --undo {folder}')


class TestHeHasGoneOnSince(Undo):
    """He wrote more in a record after a change, and wants only that change
    undone. What he wrote has to go as well then, for nobody could tell the two
    apart. He hears that before, and gets his words back afterwards."""
    NOTE = f'person note {THOMAS} --section stories --text "He kept bees."'
    AGAIN = r'fha undo changed them\. Make '

    def test_he_hears_what_it_costs(self):
        self.fha(MERGE)
        self.fha(self.NOTE)
        said = self.fha('undo 1 --yes', gives=2)
        self.assertRegex(said, r'Take that back first:\n  \S*fha undo 2    \(fha person note')
        self.assertIn('\nWhat that one wrote goes too, and once change 1 is taken back it cannot be made again. So '
                      f'first copy out what you want to keep, from {THOMAS_RECORD}.\n', said)
        self.fha(self.NOTE.replace('bees', 'horses'))
        said = self.fha('undo 1 --yes', gives=2)
        self.assertIn('\nWhat they wrote goes too, and once change 1 is taken back it cannot ', said)

    def test_that_is_not_said_of_the_lists_that_fha_writes(self):
        roster = 'Fairview Masonic Lodge roster, 1882 [['
        self.assertIn(roster, record := self.text(THOMAS_RECORD))
        self.write(THOMAS_RECORD, record.replace(roster, 'Lodge roster [['))
        self.fha(SEX)
        self.fha(f'views refresh --around {THOMAS} --degrees 0')
        self.assertIn(roster, self.text(THOMAS_RECORD))
        said = self.fha('undo 1 --yes', gives=2)
        self.assertRegex(said, r'Take that back first:\n  \S*fha undo 2    \(fha views refresh .+\nNothing was ')

    def test_the_undo_that_stands_in_the_way_is_named(self):
        """And not somebody who changed the record by hand, for nobody did."""
        self.fha(MERGE)
        self.fha(self.NOTE)
        both = tree(self.archive)
        for n in (2, 1):
            self.fha(f'undo {n} --yes', gives=0)
        self.assert_as_it_was()
        said = self.fha('undo --redo 2 --yes', gives=2)
        self.assertRegex(said, rf'{self.AGAIN}that change again first:\n  \S*fha undo --redo 1    '
                               r'\(you took back fha confirm merge .+: people/')
        self.assertNotIn('Somebody', said)
        self.assertNotIn('goes too', said)
        copy = re.search(r'What change 2 had written is kept, for you to copy from: (.+)', said).group(1)
        self.assertIn('He kept bees.', self.text(copy))
        for n in (1, 2):
            self.fha(f'undo --redo {n} --yes', gives=0)
        self.assertEqual(tree(self.archive), both)

    def test_several_of_them_in_the_right_order(self):
        for thing in ('bees', 'horses', 'sheep'):
            self.fha(self.NOTE.replace('bees', thing))
        for n in (3, 2, 1):
            self.fha(f'undo {n} --yes', gives=0)
        said = self.fha('undo --redo 3 --yes', gives=2)
        self.assertRegex(said, rf'{self.AGAIN}these changes again first, from the top down:\n'
                               r'  \S*fha undo --redo 1 .+\n  \S*fha undo --redo 2 .+\nWhat change 3 ')
        self.fha(TITLE)
        self.fha(self.NOTE.replace('bees', 'geese'))
        self.assertRegex(self.fha('undo --redo 3 --yes', gives=2),
                         r'Newer fha commands changed them\. Do this first, from the top down:\n'
                         r'  \S*fha undo 5 .+\n  \S*fha undo --redo 1 .+\n  \S*fha undo --redo 2 .+\n'
                         'What that one wrote goes too, and once change 3 is made again it cannot be made again')
        self.fha('undo 5 --yes', gives=0)
        for n in (1, 2, 3):
            self.fha(f'undo --redo {n} --yes', gives=0)

    def test_two_that_he_tries_in_turn(self):
        """One title and then another, and he goes back to the first one."""
        other = TITLE.replace('The census', 'A census')
        for title in (TITLE, other):
            self.fha(title)
            self.fha('undo --yes', gives=0)
        self.fha('undo --redo 1 --yes', gives=0)
        said = self.fha('undo --redo 2 --yes', gives=2)
        self.assertRegex(said, r'Take that back first:\n  \S*fha undo 1 ')
        self.assertNotIn('Somebody', said)
        self.fha('undo 1 --yes', gives=0)
        self.fha('undo --redo 2 --yes', gives=0)
        self.assertIn('A census of 1850', self.text(CENSUS_RECORD))
        self.fha('undo --yes', gives=0)
        self.assert_as_it_was()

    def test_a_hand_edit_after_that_undo_is_one(self):
        self.fha(MERGE)
        self.fha(self.NOTE)
        for n in (2, 1):
            self.fha(f'undo {n} --yes', gives=0)
        self.write(THOMAS_RECORD, self.text(THOMAS_RECORD) + '\nMine.\n')
        said = self.fha('undo --redo 2 --yes', gives=2)
        self.assertIn(f'Somebody changed these by hand or with another program, and that is left alone:\n  '
                      f'{THOMAS_RECORD}\nTo do it again, run that command again.\n'
                      'What change 2 had written is kept, for you to copy from: ', said)


class TestARecordTheCommandMade(Undo):
    def rose(self) -> str:
        return re.search(r'p-[0-9a-z]{10}', next(
            p.name for p in self.path('people').rglob('tillman__rose_*'))).group()

    def test_one_that_another_record_names_now_stays(self):
        self.fha(ROSE)
        census = self.text(CENSUS_RECORD)
        self.write(CENSUS_RECORD, census + f'\nWith [[{self.rose()}|Rose Tillman]].\n')
        after = tree(self.archive)
        said = self.fha('undo --yes', gives=2)
        self.assertIn('because other records name what it made', said)
        self.assertIn(f'{CENSUS_RECORD} names Rose Tillman ({self.rose()})', said)
        self.assertIn('Take those mentions out first', said)
        self.assertEqual(tree(self.archive), after)
        self.write(CENSUS_RECORD, census)
        self.fha('undo --yes', gives=0)
        self.assert_as_it_was()

    def test_the_command_that_named_it_goes_first(self):
        self.fha(ROSE)
        self.fha(f'claim new --source {CENSUS} --type residence --persons {self.rose()} '
                 '--value "Lived in Easton" --date 1851')
        self.assertRegex(self.fha('undo 1 --yes', gives=2),
                         r'A newer fha command did that\. Take that back first:\n  \S*fha undo 2    \(')
        self.fha('undo --yes', gives=0)
        self.fha('undo --yes', gives=0)
        self.assert_as_it_was()

    def test_one_that_was_waited_for_can_go(self):
        """`fha stubs` makes a record for a name that is in a claim already.
        Editing that claim afterwards is no reason to keep the record."""
        somebody_new('p-bee5000001')(self.archive)
        self.fha('index')
        self.before = tree(self.archive)
        self.fha('stubs', 'y\n')
        made = tree(self.archive)
        self.assertNotEqual(made, self.before)
        self.fha(TITLE)
        self.fha('undo 1 --yes', gives=0)
        self.fha('undo 2 --yes', gives=0)
        self.assert_as_it_was()


class TestTheClockWasSetBack(Undo):
    """The computer went by another time for a while. The numbers of two changes
    say which is the newer one, whatever the clock said then."""
    NOTE = f'person note {THOMAS} --section stories --text "He kept %s."'

    def fha_earlier(self, words: str) -> None:
        now, before = time.time, tree(self.archive)
        with mock.patch.object(time, 'time', lambda: now() - 300):
            self.fha(words)
        for name, what in tree(self.archive).items():
            if what not in ('folder', before.get(name)):
                os.utime(self.path(name), (now() - 300, now() - 300))

    def test_a_record_that_names_what_goes(self):
        self.fha(ROSE)
        rose = re.search(r'p-[0-9a-z]{10}', next(p.name for p in self.path('people').rglob('tillman__rose_*'))).group()
        self.fha_earlier(f'claim new --source {CENSUS} --type residence --persons {rose} --value "Lived in Easton"')
        self.assertRegex(self.fha('undo 1 --yes', gives=2),
                         r'A newer fha command did that\. Take that back first:\n  \S*fha undo 2    \(')
        self.fha('undo --yes', gives=0)
        self.fha('undo --yes', gives=0)
        self.assert_as_it_was()

    def test_several_in_the_right_order(self):
        self.fha(self.NOTE % 'bees')
        self.fha(self.NOTE % 'horses')
        self.fha_earlier(self.NOTE % 'sheep')
        self.fha_earlier(self.NOTE % 'geese')
        self.assertRegex(self.fha('undo 1 --yes', gives=2),
                         r'Take these back first, from the top down:\n  \S*fha undo 4 .+\n  \S*fha undo 3 .+\n'
                         r'  \S*fha undo 2 ')
        for _n in range(4):
            self.fha('undo --yes', gives=0)
        self.assert_as_it_was()

    def test_a_hand_edit_after_that(self):
        """The change before it is no newer one."""
        self.fha(self.NOTE % 'bees')
        self.fha_earlier(self.NOTE % 'horses')
        self.write(THOMAS_RECORD, self.text(THOMAS_RECORD) + '\nMine.\n')
        said = self.fha('undo --yes', gives=2)
        self.assertIn('Somebody changed these by hand or with another program', said)
        self.assertNotIn('newer fha command', said)


class TestHeMovedAFileSince(Undo):
    """He sorts what fha has filed, as the help tells him to, or gives it a
    better name, and wants the filing undone after that. An undo that does not
    see this says that all is as it was, and leaves the file where he put it."""

    def setUp(self) -> None:
        super().setUp()
        self.write('inbox/mill-letter.txt', LETTER)
        self.before = tree(self.archive)

    def made(self, pattern: str) -> str:
        """The one new file with such a name."""
        [name] = (n for n in tree(self.archive) if n not in self.before and fnmatch(n, pattern))
        return name

    def refused(self, was: str, now: str, words: str = 'undo --yes', his: str = '') -> str:
        """He moves a file, and may write something of `his` in it; returns
        what the undo says then."""
        self.path(was).rename(self.path(now))
        self.write(now, self.text(now) + his)
        there = tree(self.archive)
        said = self.fha(words, gives=2)
        self.assertEqual(tree(self.archive), there)
        self.assertIn(f'  {was}  (it is {now} now)\n', said)
        self.assertNotIn('Take those mentions out', said)
        return said

    def assert_he_moves_it_back(self, was: str, now: str, words: str = 'undo --yes') -> None:
        self.assertIn(f'  1. Move {now} back to where it was.\n  2. Run this again.\nNothing was changed.',
                      self.refused(was, now, words))
        self.path(now).rename(self.path(was))
        self.assertIn(' Every file is as it was before ', self.fha(words, gives=0))

    def test_a_new_record(self):
        self.fha(FILING)
        record = self.made('sources/*.md')
        for now in (f'sources/census/{Path(record).name}', 'sources/letter/the mill.md'):
            self.assert_he_moves_it_back(record, now)
            self.assert_as_it_was()
            self.fha('undo --redo --yes', gives=0)

    def test_a_scan(self):
        self.fha(FILING)
        scan = self.made('documents/*.txt')
        self.assert_he_moves_it_back(scan, f'documents/census/{Path(scan).name}')
        self.assert_as_it_was()

    def test_a_scan_with_a_name_of_his_own(self):
        """It may as well be a copy that he has, and the scan itself goes back
        in any case. So it stays, and he hears where it is."""
        self.fha(FILING)
        scan, his = self.made('documents/*.txt'), 'documents/letter/the mill.txt'
        self.path(scan).rename(self.path(his))
        self.assertIn('  Leave these out, because fha does not find them any more (one that you moved stays where it is '
                      f'now):\n    {scan} ({his} is the same)\n', self.fha('undo --dry-run', gives=0))
        self.assertIn(f'Taken back. fha does not find {scan} ({his} is the same) any more: if you moved it, it stays '
                      'where it is now. Every other file is as it was before that command.', self.fha('undo --yes', gives=0))
        self.assertEqual(self.text(his), LETTER)
        self.path(his).unlink()
        self.path(his).parent.rmdir()
        self.assert_as_it_was()

    def test_a_new_person(self):
        self.fha(ROSE)
        record = self.made('people/*.md')
        self.assert_he_moves_it_back(record, f'people/{Path(record).name}')
        self.assert_as_it_was()

    def test_one_that_he_has_written_in_as_well(self):
        """It names itself, so it is not some other record that names it. He
        need not put it back only to be told to take it away again."""
        for n, now in enumerate(('sources/census/{}', 'sources/letter/the mill.md'), 1):
            self.fha(FILING)
            record = self.made('sources/*.md')
            now = now.format(Path(record).name)
            said = self.refused(record, now, his='\nMy own words.\n')
            self.assertIn(f'  1. Move {now} out of the archive, to your desktop for instance.\n'
                          '  2. Run this again.\n', said)
            self.path(now).rename(self.top / f'{n}.md')
            self.fha('undo --yes', gives=0)
            self.assert_as_it_was()

    def test_a_record_that_it_only_wrote_in(self):
        """With the earlier one in its place there would be two of him. (His
        research file has the same ID, and is not taken for the record.)"""
        for folder in ('people', 'notes'):
            self.fha(SEX)
            now = f'{folder}/{Path(THOMAS_RECORD).name}'
            said = self.refused(THOMAS_RECORD, now, his='\nHe kept bees.\n')
            self.assertIn(f'  1. Move {now} back to where it was.\n', said)
            self.assertNotIn('earlier file', said)
            self.path(now).rename(self.path(THOMAS_RECORD))
            self.write(THOMAS_RECORD, self.text(THOMAS_RECORD).removesuffix('\nHe kept bees.\n'))
            self.assert_he_moves_it_back(THOMAS_RECORD, now)
            self.assert_as_it_was()

    def test_one_that_an_undo_brought_back(self):
        self.fha(MERGE)
        after = tree(self.archive)
        self.fha('undo --yes', gives=0)
        self.assert_he_moves_it_back(CAESAR_RECORD, 'people/caesar.md', 'undo --redo --yes')
        self.assertEqual(tree(self.archive), after)

    def test_one_that_a_newer_command_took_away(self):
        self.fha('views clean')
        self.before = tree(self.archive)
        self.fha(f'views timeline {THOMAS}')
        self.fha('views clean')
        self.assert_as_it_was()
        self.assertRegex(self.fha('undo 2 --yes', gives=2),
                         r'Take that back first:\n  \S*fha undo 3    \(fha views clean')
        for n in (3, 2):
            self.fha(f'undo {n} --yes', gives=0)
        self.assert_as_it_was()

    def test_one_that_is_nowhere_any_more(self):
        """He deleted it himself, or it is in a folder of his that fha does not
        know. The undo goes on, and does not say that it saw to everything.
        (His record is not taken for the timeline, which has his ID as well.)"""
        self.fha('views clean')
        self.before = tree(self.archive)
        for words, typed in ((ROSE, 'undo'), (f'views timeline {THOMAS}', 'undo'), (MERGE, 'undo --redo')):
            self.fha(words)
            if 'redo' in typed:
                self.fha('undo --yes', gives=0)
            made = CAESAR_RECORD if words == MERGE else self.made('people/*.md')
            self.path(made).unlink()
            said = self.fha(typed, 'y\n', gives=0)
            self.assertIn('  Leave these out, because fha does not find them any more (one that you moved stays '
                          f'where it is now):\n    {made}\n', said)
            self.assertEqual(said.count(f'    {made}\n'), 1, said)
            self.assertIn(f' fha does not find {made} any more: if you moved it, it stays where it is now. '
                          'Every other file is as it was before ', said)
            self.assertNotIn('Every file', said)
            self.assertNotIn('That has been done already', said)
            self.assertEqual('  There is nothing else to put back, so this only notes it.\n' in said, words != MERGE)
            if words != MERGE:
                self.assert_as_it_was()

    def test_he_put_the_scan_back_himself(self):
        """And then has the rest undone."""
        self.fha(FILING)
        self.path('inbox/processed/mill-letter.txt').rename(self.path('inbox/mill-letter.txt'))
        self.assertIn('Taken back. Every file is as it was before that command.', self.fha('undo --yes', gives=0))
        self.assertEqual(self.text('inbox/mill-letter.txt'), LETTER)
        self.assertEqual(tree(self.archive), self.before)


class TestTheFileAsItCameIsGone(Undo):
    """A filing moves it to inbox/processed, where he may delete it when he
    likes, and keeps no other copy. Undone after that, it could not come back,
    so the undo is refused, and he hears what he can do."""

    def setUp(self) -> None:
        super().setUp()
        self.write('inbox/mill-letter.txt', LETTER)
        self.path('inbox/porch.jpg').write_bytes(fixture_bytes('.jpg'))
        self.before = tree(self.archive)

    def original(self, words: str) -> tuple[Path, str]:
        """File something: where the original is after that, and the copy."""
        self.fha(words)
        name = re.search(r'inbox/(\S+)', words).group(1)
        return self.path(f'inbox/processed/{name}'), next(
            n for n in tree(self.archive) if n not in self.before
            and n.startswith(('documents/', 'photos/')) and not n.endswith('/'))

    def refused(self, name: str) -> str:
        there = tree(self.archive)
        said = self.fha('undo --yes', gives=2)
        self.assertEqual(tree(self.archive), there)
        self.assertIn(f'  inbox/processed/{name}', said)
        self.assertIn('\n    no earlier copy of it is kept, because that command only moved it from '
                      f'inbox/{name}\nTo have the rest taken back all the same:\n  1. ', said)
        return said

    def test_the_scan_that_was_filed_is_as_good(self):
        for his in (None, 'His own words.\n'):    # what is in the original by then
            original, scan = self.original(FILING)
            original.unlink()
            if his:
                original.write_text(his, encoding='utf-8')
            said = self.refused(original.name)
            if his:
                self.assertIn(f'  1. Keep a copy of inbox/processed/{original.name} outside the archive, ', said)
            self.assertIn(f'. Copy {scan} to inbox/processed/{original.name}.\n', said)
            self.assertRegex(said, r'  \d\. Run this again\.\nNothing was changed')
            shutil.copy2(self.path(scan), original)
            self.assertIn('Every file is as it was before that command.', self.fha('undo --yes', gives=0))
            self.assert_as_it_was()

    def test_another_record_has_that_scan_as_well(self):
        """He filed a scan that he had already. The older one is not the one he
        has moved: it stays where its record says that it is."""
        his = self.text(CENSUS_RECORD)
        for name in ('his-own.txt', 'mill-letter.txt'):
            with self.subTest(name=name):
                older = f'documents/letter/{name}'
                self.path('documents/letter').mkdir(exist_ok=True)
                self.write(older, LETTER)
                self.write(CENSUS_RECORD, his.replace('\nfiles:\n', f'\nfiles:\n  - file: {older}\n    role: other\n'))
                self.assertIn(older, self.text(CENSUS_RECORD))
                before = tree(self.archive)
                self.fha(FILING)
                original = self.path('inbox/processed/mill-letter.txt')
                original.unlink()
                said = self.refused(original.name)
                self.assertIn('  inbox/processed/mill-letter.txt  (deleted or moved)\n'
                              f'    the same file is at {older}\n', said)
                self.assertIn(f'  1. Copy {older} to inbox/processed/mill-letter.txt.\n  2. Run this again.\n', said)
                self.assertNotIn('Move', said)
                shutil.copy2(self.path(older), original)
                self.assertIn('Every file is as it was before that command.', self.fha('undo --yes', gives=0))
                self.assertEqual(tree(self.archive), before)
                self.path(older).unlink()

    def test_he_has_written_in_that_one_too(self):
        """It is in the recycle bin, or the record has to go some other way.
        That is the record of this one, not of all he filed with it."""
        original, scan = self.original(FILING)
        original.rename(self.top / 'recycle bin.txt')
        self.write(scan, LETTER + 'He typed the rest.\n')
        said = self.refused(original.name)
        self.assertIn(f"""
  1. Put inbox/processed/{original.name} back as it was. The recycle bin or a backup may have it.
  2. Move {scan} out of the archive, to your desktop for instance.
  3. Run this again.
If you cannot get it back, take the record out of the archive instead:
""", said)
        (self.top / 'recycle bin.txt').rename(original)
        self.path(scan).rename(self.top / 'mine.txt')
        self.fha('undo --yes', gives=0)
        self.assert_as_it_was()

    def test_the_record_can_be_taken_out(self):
        self.path('inbox/scans').mkdir()
        for name in ('mill', 'farm'):
            self.write(f'inbox/scans/{name}.txt', f'{name}: {LETTER}')
        self.fha('process inbox/scans/* --type letter --yes')
        self.path('inbox/processed/scans/farm.txt').unlink()
        filed = next(p for p in self.path('documents').rglob('farm_s-*'))
        filed.write_text('He typed the rest.\n', encoding='utf-8')
        said = self.refused('scans/farm.txt')
        words = re.search(r'If you cannot get it back, take the record out of the archive instead:\n  \S*fha (.+)\n',
                          said).group(1)
        self.assertRegex(words, r'^set-aside s-\w{10} --alone --reason "Filed by mistake"$')
        self.fha(words)                       # it shows what it will do
        self.fha(f'{words} --apply', 'y\n')
        self.assertEqual([len(list(self.path('sources').rglob(f'{name}_s-*.md'))) for name in ('mill', 'farm')], [1, 0])

    @unittest.skipUnless(EXIFTOOL, 'needs exiftool')
    def test_a_photo(self):
        """The copy has a keyword in it, so that one will not do. When it was
        that copy that another program wrote in, nothing is lost."""
        words = 'process inbox/porch.jpg --type photo --title "The porch"'
        original, photo = self.original(words)
        original.rename(self.top / 'recycle bin.jpg')
        said = self.refused(original.name)
        self.assertIn('  1. Put inbox/processed/porch.jpg back as it was. ', said)
        self.assertIn('take the record out of the archive instead:\n', said)
        (self.top / 'recycle bin.jpg').rename(original)
        self.path(photo).write_bytes(self.path(photo).read_bytes() + b'another program')
        said = self.fha('undo --yes', gives=2)
        self.assertIn(f'left alone:\n  {photo}\nTo have the rest taken back all the same:\n  1. Move {photo} out of '
                      'the archive, to your desktop for instance.\n  2. Run this again.\nNothing was changed.', said)
        self.path(photo).rename(self.top / 'mine.jpg')
        self.fha('undo --yes', gives=0)
        self.assert_as_it_was()


class TestItStopsPartWay(Undo):
    """At one file operation after another of an undo, and then of a redo."""

    def each_moment(self, kind: str, every: int = 1):
        """Take a merge back, stopped at one moment after another; yields what
        the undo that was stopped said (None: the power went)."""
        self.fha(MERGE)
        after = tree(self.archive)
        for redo, start, end in ((False, after, self.before), (True, self.before, after)):
            for at in itertools.count(1, every):
                trouble = Trouble(kind, random.Random(at), at)
                trouble.early, trouble.in_the_log, trouble.left = at % 2 == 1, False, 1
                result = None
                with trouble:
                    result = undo.run_undo(self.archive, 1, redo=redo)
                if not trouble.came:
                    self.assertTrue(result.ok)
                    self.assertGreater(at, 10)
                    break
                if result is not None and result.ok:       # making a folder that is there already
                    self.assertTrue(undo.run_undo(self.archive, 1, redo=not redo).ok)
                    continue
                with self.subTest(redo=redo, at=at):
                    yield result, redo, start, end
            self.assertEqual(tree(self.archive), end)

    def test_an_error_puts_everything_back(self):
        for result, redo, start, _end in self.each_moment('error'):
            said = result.messages[0].text
            self.assertFalse(result.ok)
            self.assertIn('the drive did not answer', said)
            self.assertIn('Nothing has been ' + ('made again' if redo else 'taken back')
                          + ': every file is as it was when you started.', said)
            self.assertEqual(tree(self.archive), start)

    def test_so_does_ctrl_c(self):
        for result, _redo, start, _end in self.each_moment('ctrl-c'):
            self.assertIn('Stopped (Ctrl+C). Nothing ', result.messages[0].text)
            self.assertEqual(tree(self.archive), start)

    def test_after_a_power_cut_running_it_again_finishes_it(self):
        for result, redo, start, end in self.each_moment('off', every=3):
            self.assertIsNone(result)
            if undo._History(self.archive).undone(1) == redo:       # else it was at the very end
                self.assertTrue(undo.run_undo(self.archive, 1, redo=redo).ok)
            self.assertEqual(tree(self.archive), end)
            self.assertTrue(undo.run_undo(self.archive, 1, redo=not redo).ok)
            self.assertEqual(tree(self.archive), start)


class TestItWasCutOffAndHeWentOn(Undo):
    """The power went during an undo, and he did other things before he came
    back to it."""

    def setUp(self) -> None:
        super().setUp()
        self.fha(MERGE)
        self.after = tree(self.archive)
        # Cut off when the record of Thomas has its earlier text again.
        for at in itertools.count(3):
            self.undo_and_cut_off(1, at)
            if tree(self.archive)[THOMAS_RECORD] == self.before[THOMAS_RECORD]:
                break
            self.fha('undo --redo --yes', gives=0)
            self.assertEqual(tree(self.archive), self.after)
        self.assertEqual(self.states(), ['partly taken back'])

    def test_the_doctor_says_so_first(self):
        said = self.fha('doctor', gives=2)
        self.assertRegex(said, r'^undo: \S An undo of change 1 was cut off part way, so some of its '
                               r'files are back and some are not\.  next: run `\S*fha undo 1 --root ')
        self.fha('undo --yes', gives=0)
        self.assertNotIn('undo:', self.fha('doctor'))

    def undo_and_cut_off(self, n: int, at: int) -> None:
        with Trouble('off', random.Random(1), at) as trouble:
            trouble.early, trouble.in_the_log = True, False
            undo.run_undo(self.archive, n)

    def test_what_a_newer_command_did_is_not_lost(self):
        self.fha(SEX)
        newer = tree(self.archive)[THOMAS_RECORD]
        said = self.fha('undo --yes', gives=2)
        self.assertIn('An earlier `fha undo` was cut off part way through this.', said)
        self.assertIn('The undo that was cut off has been put right first.', said)
        self.assertRegex(said, r'Take that back first:\n  \S*fha undo 2 ')
        self.assertEqual(tree(self.archive)[THOMAS_RECORD], newer)
        self.assertEqual(self.states(), ['', ''])
        for _ in range(2):
            self.fha('undo --yes', gives=0)
        self.assert_as_it_was()

    def test_a_hand_edit_is_left_alone(self):
        there = self.text(THOMAS_RECORD)
        self.write(THOMAS_RECORD, there + '\nHe kept bees.\n')
        said = self.fha('undo --yes', gives=2)
        self.assertIn(f'that is left alone:\n  {THOMAS_RECORD}\n', said)
        self.assertEqual(self.text(THOMAS_RECORD), there + '\nHe kept bees.\n')
        self.assertEqual({**tree(self.archive), THOMAS_RECORD: None},
                         {**self.after, THOMAS_RECORD: None})       # the others are as they were
        copy = re.search(r'the earlier one, from before the command: (.+)', said).group(1)
        self.assertEqual(self.text(copy), there)
        shutil.copy2(self.path(copy), self.path(THOMAS_RECORD))
        self.fha('undo --yes', gives=0)
        self.assert_as_it_was()

    def test_an_older_change_waits_for_it(self):
        """Its files may be half way."""
        self.fha('undo --yes', gives=0)
        self.fha(TITLE)
        self.assertEqual(self.states(), ['taken back', ''])
        self.undo_and_cut_off(2, 3)
        self.assertEqual(self.states(), ['taken back', 'partly taken back'])
        self.assertRegex(self.fha('undo --redo 1 --yes', gives=2),
                         r'An undo of change 2 was cut off part way\. Finish that first: \S*fha undo 2')
        self.fha('undo --yes', gives=0)
        self.assert_as_it_was()


# Runs an fha command that dies, without any goodbye, at its Nth rename or delete.
KILLED = """
import os, sys
sys.dont_write_bytecode = True     # else those files count too
sys.path.insert(0, sys.argv[1])
left = int(sys.argv[2])
def listen(event, args):
    global left
    if event in ('os.rename', 'os.remove') and '.cache' not in str(args[0]):
        left -= 1
        if left < 0:
            os._exit(9)
import fha
sys.addaudithook(listen)
sys.exit(fha.main(sys.argv[3:]))
"""


class TestTheCommandItselfWasKilled(Undo):
    def killed(self, at: int, *words: str) -> None:
        done = subprocess.run(
            [sys.executable, '-c', KILLED, str(HERE.parent / 'tools'), str(at), *words,
             '--root', str(self.archive)],
            cwd=self.archive, input='y\n', capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 9, done.stdout + done.stderr)
        self.assertNotEqual(tree(self.archive), self.before)
        self.assertEqual(self.states(), ['cut short'])

    def test_the_doctor_says_so(self):
        """Until he takes it back, or goes on with something else."""
        merge = ('confirm', 'merge', CAESAR, '--into', THOMAS, '--reason', 'The same man')
        self.killed(1, *merge)
        said = self.fha('doctor')
        self.assertRegex(said, r'undo: \S The last command was cut off before it finished: `fha confirm '
                               r'merge [^`]+`, today at \d\d:\d\d\.  next: run `\S*fha undo 1 --root ')
        self.fha(ROSE)
        self.assertNotIn('undo:', self.fha('doctor'))

    def test_what_it_did_can_be_taken_back(self):
        """A set-aside that is killed after a few of its files."""
        self.killed(4, 'set-aside', 'p-pk4bz9swq7', '--reason', 'Not family.', '--despite-tie',
                    '--apply')
        said = self.fha('doctor', gives=2)        # that one has words of its own there
        self.assertNotIn('undo:', said.replace('--resume-undo', ''))
        said = self.fha('undo --yes', gives=0)
        self.assertIn('That command was cut off before it finished. This takes back what it did do.',
                      said)
        self.assert_as_it_was()


class TestTheCommandItselfFailed(Undo):
    """Half of its work is on the disk, and it could not put that back."""

    SAID = 'Not all of this was done. To put back what was changed: '

    def change_one(self) -> None:
        self.write(THOMAS_RECORD, self.text(THOMAS_RECORD) + 'Half done.\n')

    def ended(self, how, half: bool = True) -> str:
        """What he reads when a command changes a file and then ends so."""
        def command(_words) -> int:
            if half:
                self.change_one()
            if how == 'ctrl-c':
                raise KeyboardInterrupt
            return how
        said = io.StringIO()
        with (mock.patch.object(fha, '_dispatch', command), contextlib.redirect_stderr(said),
              contextlib.suppress(KeyboardInterrupt)):
            fha.main(['person', '--root', str(self.archive)])
        return said.getvalue()

    def test_he_is_told_how_to_put_it_back(self):
        for how in (3, 'ctrl-c'):
            with self.subTest(how=how):
                said = self.ended(how)
                self.assertIn(self.SAID, said)
                number = re.search(r'fha undo (\d+) --root ', said)[1]
                self.fha(f'undo {number} --yes', gives=0)
                self.assert_as_it_was()

    def test_only_when_there_is_something(self):
        for how, half in ((0, True), (1, True), (2, True), (3, False), ('ctrl-c', False)):
            with self.subTest(how=how, half=half):
                self.assertEqual(self.ended(how, half), '')

    def test_so_does_the_workbench(self):
        def fail(*_args) -> Result:
            self.change_one()
            return result_fail(Result(), 'failed', 'The drive did not answer.', exit_code=3)

        def break_down(*_args) -> Result:
            self.change_one()
            raise RuntimeError('The drive did not answer.')
        for run in (fail, break_down):
            with self.subTest(run.__name__), mock.patch.dict(serve.VERBS['claim.review'], run=run):
                code, said = act(self.archive, 'claim.review', {'claim_id': SUGGESTED, 'status': 'accepted'})
                self.assertEqual(code, 3)
                self.assertIn('The drive did not answer.', said)
                self.assertIn(self.SAID, said)
                self.assertNotIn('To undo: ', said)
                self.fha('undo --yes', gives=0)
                self.assert_as_it_was()


class TestMoreThanOneAtOnce(Undo):
    def test_a_command_that_is_still_running(self):
        with undo_log.recording(['test'], archive_root=self.archive):
            self.write(CENSUS_RECORD, 'new\n')
            plan = undo.plan_undo(self.archive)
        self.assertRegex(plan.messages[0].text, 'is still running. Wait until it has finished.')

    def test_another_command_holds_the_archive(self):
        self.fha(SEX)
        holder = subprocess.Popen(
            [sys.executable, '-c',
             'import sys; sys.path.insert(0, sys.argv[1]); import _lib\n'
             'with _lib.heavy_run_lock(sys.argv[2], "fha index"):\n'
             '    print("ready", flush=True); sys.stdin.read()',
             str(HERE.parent / 'tools'), str(self.archive)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(holder.stdout.readline().strip(), 'ready')
            said = self.fha('undo --yes --no-wait', gives=3)
            self.assertIn('fha index', said)
        finally:
            holder.communicate('', timeout=60)
        self.fha('undo --yes', gives=0)
        self.assert_as_it_was()

    @unittest.skipUnless(os.name == 'nt', 'only Windows keeps an open file from being replaced')
    def test_a_file_that_is_open_in_another_program(self):
        self.fha(MERGE)
        after = tree(self.archive)
        with open(self.path(THOMAS_RECORD), 'rb'):
            said = self.fha('undo --yes', gives=2)
            self.assertIn('Another program has a file open that this has to put back', said)
        self.assertEqual(tree(self.archive), after)
        self.fha('undo --yes', gives=0)
        self.assert_as_it_was()


class TestTheHistoryItself(Undo):
    def log(self, name: str = '000001.change') -> Path:
        return self.path('.cache/undo') / name

    def test_a_damaged_one_is_not_used(self):
        self.fha(MERGE)
        after = tree(self.archive)
        whole = self.log().read_bytes()
        lines = whole.split(b'\n')
        self.log().write_bytes(whole.replace(lines[4], b'x' * len(lines[4])))
        self.assertIn('is damaged, so it cannot be used. Nothing was changed.',
                      self.fha('undo --yes', gives=2))
        # A byte in the earlier text of a file: the fingerprint tells.
        at = max(range(len(lines)), key=lambda n: len(lines[n]) if b'{' != lines[n][:1] else 0)
        self.log().write_bytes(whole.replace(lines[at], b'y' + lines[at][1:]))
        code, said = run(self.archive, 'undo --yes')
        self.assertGreaterEqual(code, 2, said)
        self.assertIn('Nothing', said)
        self.assertEqual(tree(self.archive), after)

    def test_one_from_another_version_is_not_used(self):
        self.fha(SEX)
        self.log().write_bytes(self.log().read_bytes().replace(b'{"fha":1,', b'{"fha":9,', 1))
        self.assertIn('was kept by another version of fha', self.fha('undo --yes', gives=2))

    def test_other_files_in_the_folder_are_no_changes(self):
        self.fha(SEX)
        for name in ('notes.txt', 'x.change', '000009.change'):
            self.log(name).write_text('', encoding='utf-8')
        self.assertEqual(self.states(), [''])
        self.fha('undo --yes', gives=0)
        self.assert_as_it_was()

    def test_a_drive_that_is_too_full(self):
        self.fha(SEX)
        after = tree(self.archive)
        with mock.patch.object(undo, '_free_at', return_value=1000):
            self.assertRegex(self.fha('undo --yes', gives=2),
                             'The drive is too full for this: it needs 8 MB free, and there are 0 MB')
        self.assertEqual(tree(self.archive), after)

    def test_nothing_is_kept_of_a_dry_run_or_a_refusal(self):
        self.fha('source set-title s-0000000000 "Nothing"', gives=None)
        for words in (f'{TITLE} --dry-run', f'{MERGE} --dry-run', 'person set-sex p-0000000000 F',
                      f'person set-sex {THOMAS} neither'):
            run(self.archive, words)
        self.assertEqual(self.states(), [])
        self.assert_as_it_was()

    def test_it_is_private_and_goes_with_the_cache(self):
        self.fha(SEX)
        if os.name != 'nt':
            self.assertEqual(stat.S_IMODE(self.log().stat().st_mode), 0o600)
        shutil.rmtree(self.path('.cache'))
        self.assertIn('There is nothing to take back', self.fha('undo', gives=0))


class TestAFileTooBigToKeep(Undo):
    """An undo keeps no second copy of a very big file (`_UNDO_KEEPS_BYTES`), so
    it deletes one only when the scan it was made from goes back as well."""
    SCAN = b'a scan of the porch' * 2000

    def setUp(self) -> None:
        super().setUp()
        patch = mock.patch.object(undo, '_UNDO_KEEPS_BYTES', len(self.SCAN) - 1)
        patch.start()
        self.addCleanup(patch.stop)

    def assert_it_stays(self, name: str) -> None:
        """All goes back but that file, and he hears why. With --redo all is as
        the command left it."""
        after = tree(self.archive)
        why = f'{name} stays, because it is the only copy fha knows of'
        said = self.fha('undo --dry-run', gives=0)
        self.assertIn(f'  {why}', said)
        self.assertNotIn(f'    {name}\n', said)
        said = self.fha('undo --yes', gives=0)
        self.assertIn(f'Taken back, all but {name}. Every other file is as it was', said)
        self.assertIn(why, said)
        self.assertEqual(self.path(name).read_bytes(), self.SCAN)
        self.assertEqual(tree(self.archive), {**self.before, name: after[name]})
        self.assertIn('undo --redo', said)
        self.assertNotIn(f'    {name}\n', self.fha('undo --redo --yes', gives=0))
        self.assertEqual(tree(self.archive), after)

    def test_the_only_copy_of_one_from_his_downloads_stays(self):
        """He has emptied that folder since."""
        scan = self.top / 'porch.tif'
        scan.write_bytes(self.SCAN)
        self.fha(f'capture --asset "{scan.as_posix()}" --title "The porch"')
        scan.unlink()
        self.assert_it_stays('inbox/the-porch.tif')

    def test_and_of_one_he_dropped_on_the_workbench(self):
        act(self.archive, 'upload', {'filename': 'porch.tif', 'data': self.SCAN, 'what': 'The porch'})
        self.assert_it_stays('inbox/porch.tif')

    def test_the_copy_of_one_that_goes_back_to_the_inbox_goes(self):
        """That filing cannot be made again with --redo, so that is not offered."""
        self.path('inbox/porch.txt').write_bytes(self.SCAN)
        self.before = tree(self.archive)
        self.fha('process inbox/porch.txt --type letter')
        said = self.fha('undo --yes', gives=0)
        self.assert_as_it_was()
        self.assertIn('Every file is as it was before that command.', said)
        self.assertNotIn('--redo', said)
        self.assertIn('To file it again, run the filing again.', said)
        self.assertRegex(self.fha('undo --redo --yes', gives=2),
                         r'Change 1 \(.+\) cannot be made again: .* was too big to keep')
        for words, gives in (('undo --yes', 0), ('undo 1 --yes', 2)):
            self.assertNotIn('--redo', self.fha(words, gives=gives))


if __name__ == '__main__':
    unittest.main()
