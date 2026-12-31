"""
test_confirm_unmerge.py - a wrong merge of two people, taken apart.

He merged two men who were not one. `fha confirm unmerge` gives each of them
back his facts, his family ties and his own record, as they were. Covered here:

- merge then unmerge leaves every file byte for byte as it was, in both link
  modes and both kinds of line ending, on the fixture and on example-archive;
- what he wrote elsewhere since the merge stays;
- a line the merge did not change stays with the man it names, and one it did
  change is found by its words, wherever it stands now;
- a line he changed since the merge stays as he left it, and is shown as it
  was, as the merge wrote it and as it is, while the rest comes apart;
- what was written about the kept person since is listed, and goes to the
  other only where `--give` says so;
- where the note cannot say for certain whose a line is, nothing is written
  and the message names the file, the line or the merge to take apart first;
- a merge from before the note had `lines:` comes apart by the older checks;
- the preview writes nothing, and a failure part way puts every file back.

The fixture archive is the one of test_merge_note.py. Synthetic archives and
temp copies of example-archive only.

Run: py -3.14 -m pytest tests/test_confirm_unmerge.py -q
"""

from __future__ import annotations

import ast
import contextlib
import io
import itertools
import re
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
for folder in (ROOT / 'tools', HERE):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

import confirm  # noqa: E402
import fha  # noqa: E402
import index  # noqa: E402
import normalize_links  # noqa: E402
import test_merge_note as noted  # noqa: E402
from _lib import (  # noqa: E402
    EXIT_CLEAN, EXIT_FAILURE, EXIT_WARNINGS, load_fha_yaml, resolve_map_from_aliases)
from test_merge_note import (  # noqa: E402
    JOHN, NANCY, STEMS, THOMAS, THOS, build, merge, old_record, tree)

CENSUS = 'sources/census/1880-census-lakeside_s-eeeeeeeeee.md'
FAMILY_NOTES = 'sources/other/family-notes_s-gggggggggg.md'
NANCY_RECORD = f'people/connections/{STEMS[NANCY]}.md'
JOHN_RECORD = f'people/connections/{STEMS[JOHN]}.md'
THOMAS_RECORD = f'people/040 Thomas/{STEMS[THOMAS]}.md'
THIRD = 'p-kkkkkkkkkk'


def unmerge(root: Path, old: str = THOS, **kwargs):
    return confirm.run_confirm_unmerge(root, person_merged=old, **kwargs)


def said(result) -> str:
    return '\n'.join(m.text for m in result.messages)


def edit(root: Path, rel: str, was: str, now: str) -> None:
    path = root / rel
    text = path.read_text(encoding='utf-8')
    assert text.count(was) == 1, f'{was!r} is there {text.count(was)} times in {rel}'
    path.write_text(text.replace(was, now), encoding='utf-8', newline='\n')


def third_man(root: Path, name: str = 'Tom Hartley') -> None:
    """One more record of the same name, with a fact of his own in the census."""
    (root / f'people/stubs/hartley__tom_{THIRD}.md').write_text(
        f'---\nid: {THIRD}\naliases: [{THIRD}, {name}]\nname: {name}\nliving: false\n'
        f'created: 2026-01-01\ntier: stub\n---\n\n# {name}\n', encoding='utf-8', newline='\n')
    edit(root, CENSUS, '- value: Thos. Hartley was a farmer\n',
         f'- value: {name} was a miller\n  id: c-ff00000009\n  type: occupation\n'
         f'  persons: [{THIRD}]\n  status: suggested\n\n- value: Thos. Hartley was a farmer\n')


class _TempArchive(unittest.TestCase):

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix='fha-unmerge-'))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def merged(self, name: str = 'arc', **form) -> tuple[Path, dict[str, bytes]]:
        root = build(self.tmp / name, **form)
        before = tree(root)
        self.assertEqual(merge(root).data['status'], 'ok')
        return root, before

    def assert_apart(self, result) -> None:
        # Exit 1 when there is something for him to check, as after a merge.
        self.assertEqual((result.data['status'], result.exit_code),
                         ('ok', EXIT_WARNINGS if result.data['check'] else EXIT_CLEAN),
                         said(result))

    def assert_refused(self, root: Path, status: str, *words: str, old: str = THOS) -> str:
        """Refused, live and in the preview alike, with nothing written."""
        before = tree(root)
        for dry_run in (True, False):
            result = unmerge(root, old, dry_run=dry_run)
            text = said(result)
            self.assertEqual((result.data['status'], result.exit_code), (status, EXIT_FAILURE),
                             text)
            for word in words:
                self.assertIn(word, text)
            self.assertIn('Nothing was written', text)
            self.assertEqual(result.changed, [])
            self.assertEqual(tree(root), before)
        return text


class EverythingComesBack(_TempArchive):

    def test_every_form_in_both_link_modes_and_line_endings(self) -> None:
        for obsidian, crlf, margin in itertools.product((False, True), repeat=3):
            with self.subTest(obsidian=obsidian, crlf=crlf, margin=margin):
                root, before = self.merged(f'{obsidian}-{crlf}-{margin}', obsidian=obsidian,
                                           crlf=crlf, margin=margin)
                self.assert_apart(unmerge(root))
                self.assertEqual(tree(root), before)

    def test_example_archive_people_in_both_link_modes(self) -> None:
        pairs = (('p-cd795c61e0', 'p-de957bcda1'), ('p-83e768cacb', 'p-c4b26bb4bc'))
        for obsidian in (False, True):
            root = self.tmp / f'example-{obsidian}'
            shutil.copytree(noted.EXAMPLE, root, ignore=shutil.ignore_patterns(
                '.cache', 'generated', 'documents', 'photos'))
            if obsidian:
                config = root / 'fha.yaml'
                config.write_text(config.read_text(encoding='utf-8') + '\nlinks: obsidian\n',
                                  encoding='utf-8')
                normalize_links.run_normalize_links(root, load_fha_yaml(root), write=True)
            for old, into in pairs:
                with self.subTest(obsidian=obsidian, old=old):
                    before = tree(root)
                    self.assertEqual(merge(root, old, into).data['status'], 'ok')
                    self.assertNotEqual(tree(root), before)
                    self.assert_apart(unmerge(root, old))
                    self.assertEqual(tree(root), before)

    def test_it_can_be_merged_again_afterwards(self) -> None:
        root, _before = self.merged()
        once = tree(root)
        self.assert_apart(unmerge(root))
        self.assertEqual(merge(root).data['status'], 'ok')
        self.assertEqual(tree(root), once)

    def test_what_he_wrote_elsewhere_since_stays(self) -> None:
        root, before = self.merged()
        added = (f'- value: Thomas kept bees\n  id: c-ff0000000a\n  type: note\n'
                 f'  persons: [{THOMAS}]\n  status: suggested\n```\n\n## Notes\n')
        edit(root, CENSUS, '```\n\n## Notes\n', added)
        edit(root, JOHN_RECORD, 'John lent a wagon', 'John lent a cart')
        result = unmerge(root)
        self.assert_apart(result)
        want = dict(before)
        want[CENSUS] = want[CENSUS].replace(b'```\n\n## Notes\n', added.encode())
        want[JOHN_RECORD] = want[JOHN_RECORD].replace(b'lent a wagon', b'lent a cart')
        self.assertEqual(tree(root), want)
        self.assertIn(f'written about {THOMAS} since the merge stays', said(result))

    def test_it_says_what_to_run_next(self) -> None:
        root, _before = self.merged()
        result = unmerge(root)
        self.assertIn(f'fha views refresh --around {THOMAS} {THOS}', said(result))
        self.assertIn(f'fha confirm dismiss {THOMAS} {THOS} --not-same-person', said(result))
        self.assertIn('fha lint', said(result))
        self.assertIn(root / f'people/stubs/{STEMS[THOS]}.md', [Path(p) for p in result.changed])


class OneMergeOnTopOfAnother(_TempArchive):

    def test_the_kept_person_was_merged_on(self) -> None:
        root = build(self.tmp / 'chain')
        first = tree(root)
        merge(root)
        second = tree(root)
        merge(root, THOMAS, JOHN)
        self.assert_refused(root, 'later-merge', f'fha confirm unmerge {THOMAS}')
        self.assert_apart(unmerge(root, THOMAS))
        self.assertEqual(tree(root), second)
        self.assert_apart(unmerge(root))
        self.assertEqual(tree(root), first)

    def test_an_earlier_merge_into_the_old_person_does_not_stand_in_the_way(self) -> None:
        root = build(self.tmp / 'arc')
        merge(root, THOS, JOHN)
        between = tree(root)
        merge(root, JOHN, THOMAS)
        self.assert_apart(unmerge(root, JOHN))
        self.assertEqual(tree(root), between)

    def test_a_second_record_merged_in_the_same_day(self) -> None:
        # With a name of his own, and with one the kept record has already, so
        # that nothing on the kept record tells which merge came second.
        for name in ('Tom Hartley', 'Thomas Edward Hartley'):
            with self.subTest(name=name):
                root = build(self.tmp / name.replace(' ', '-'))
                third_man(root, name)
                merge(root)
                between = tree(root)
                merge(root, THIRD, THOMAS)
                if name == 'Tom Hartley':
                    self.assert_refused(root, 'later-merge', f'fha confirm unmerge {THIRD}')
                self.assert_apart(unmerge(root, THIRD))
                self.assertEqual(tree(root), between)

    def test_a_second_record_merged_in_on_a_later_day(self) -> None:
        root = build(self.tmp / 'arc')
        third_man(root, 'Thomas Edward Hartley')
        merge(root)
        with mock.patch.object(confirm, '_today', return_value='2099-01-01'):
            merge(root, THIRD, THOMAS)
        self.assert_refused(root, 'later-merge', f'fha confirm unmerge {THIRD}')

    def test_a_later_merge_of_somebody_on_the_same_facts(self) -> None:
        # Nancy, his wife, was merged into John afterwards: her note quotes
        # lines that name Thomas, so hers comes apart first.
        root = build(self.tmp / 'arc')
        first = tree(root)
        merge(root)
        second = tree(root)
        merge(root, NANCY, JOHN)
        self.assert_refused(root, 'later-merge', f'fha confirm unmerge {NANCY}')
        self.assert_apart(unmerge(root, NANCY))
        self.assertEqual(tree(root), second)
        self.assert_apart(unmerge(root))
        self.assertEqual(tree(root), first)


class AnOlderNote(_TempArchive):
    """A merge from before the note had `lines:`. What the note does not say is
    read from the names, the parts and the ties, and refused when they do not
    show it."""

    def setUp(self) -> None:
        super().setUp()
        older = noted.older_note()
        older.start()
        self.addCleanup(older.stop)

    def test_everything_comes_back(self) -> None:
        for obsidian in (False, True):
            root, before = self.merged(f'arc-{obsidian}', obsidian=obsidian)
            self.assertNotIn('lines:', old_record(root).read_text(encoding='utf-8'))
            self.assert_apart(unmerge(root))
            self.assertEqual(tree(root), before)

    def test_a_person_who_is_not_merged(self) -> None:
        root = build(self.tmp / 'arc')
        before = tree(root)
        result = unmerge(root)
        self.assertEqual((result.data['status'], result.exit_code), ('already', EXIT_CLEAN))
        self.assertIn('not merged into anyone', said(result))
        self.assertEqual(tree(root), before)

    def test_the_kept_person_named_instead_of_the_old_one(self) -> None:
        root, _before = self.merged()
        self.assert_refused(root, 'not-merged', f'fha confirm unmerge {THOS}', old=THOMAS)

    def test_an_id_that_is_no_person_and_one_nobody_has(self) -> None:
        root, _before = self.merged()
        self.assert_refused(root, 'invalid-id', 'p-', old='s-eeeeeeeeee')
        self.assert_refused(root, 'not-found', 'fha find', old='p-zzzzzzzzzz')

    def test_a_merge_with_no_note(self) -> None:
        root, _before = self.merged()
        record = old_record(root)
        head, tail = record.read_text(encoding='utf-8').split('merge_moved:', 1)
        record.write_text(head + '---' + tail.split('\n---', 1)[1], encoding='utf-8')
        self.assert_refused(root, 'no-note', 'fha person split', 'step 4b')

    def test_a_damaged_note(self) -> None:
        for was, now, says in (
                (f'  - file: {CENSUS}\n    claims:', '  - claims:', 'which file'),
                (f'  - file: {CENSUS}\n', '  - file: ../elsewhere.md\n', 'outside')):
            with self.subTest(now=now):
                root, _before = self.merged(says.replace(' ', '-'))
                edit(root, old_record(root).relative_to(root).as_posix(), was, now)
                self.assert_refused(root, 'damaged-note', says, 'fha undo')

    def test_a_line_that_has_changed_since(self) -> None:
        for number, (rel, was, now) in enumerate((
                (THOMAS_RECORD, 'name_variants: [', 'name_variants: [Tommy H., '),
                (CENSUS, '    head: p-aaaaaaaaaa', '    lodger: p-aaaaaaaaaa'),
                # A line put in above moves every noted line down.
                (NANCY_RECORD, 'name: Nancy Webb\n', 'name: Nancy Webb\nsex: F\n'))):
            with self.subTest(rel=rel):
                root, _before = self.merged(f'arc-{number}')
                edit(root, rel, was, now)
                self.assert_refused(root, 'changed-since', rel)

    def test_a_fact_the_merge_moved_that_names_somebody_else_now(self) -> None:
        root, _before = self.merged()
        edit(root, CENSUS, '  type: occupation\n  persons:\n    - "[[p-aaaaaaaaaa|',
             '  type: occupation\n  persons:\n    - "[[p-cccccccccc|')
        self.assert_refused(root, 'changed-since', CENSUS)

    def test_a_link_line_that_moved(self) -> None:
        root, _before = self.merged(obsidian=True)
        edit(root, 'notes/narratives/the-lakeside-farm.md', '# The Lakeside farm\n',
             '# The Lakeside farm\n\nA new line.\n')
        self.assert_refused(root, 'changed-since', 'notes/narratives/the-lakeside-farm.md')

    def test_a_file_that_is_gone_or_a_name_that_is_taken(self) -> None:
        root, _before = self.merged()
        (root / JOHN_RECORD).rename(root / f'people/stubs/{STEMS[JOHN]}.md')
        self.assert_refused(root, 'changed-since', JOHN_RECORD)
        (root / f'people/stubs/{STEMS[JOHN]}.md').rename(root / JOHN_RECORD)
        (root / f'people/stubs/{STEMS[THOS]}.md').write_text('mine\n', encoding='utf-8')
        self.assert_refused(root, 'rename-collision', f'{STEMS[THOS]}.md')

    def test_a_tie_added_since_is_nobodys_to_guess(self) -> None:
        # A brother found after the merge: is he Thomas's or Thos.'s?
        root, _before = self.merged('new-claim')
        edit(root, JOHN_RECORD, 'created: 2026-01-01\n',
             f'  - to: "[[{THOMAS}|Thomas Edward Hartley]]"\n    type: sibling\n'
             '    claims: ["[[c-ff0000000b]]"]\ncreated: 2026-01-01\n')
        self.assert_refused(root, 'cannot-tell', JOHN_RECORD, 'c-ff0000000b')
        # And a tie of Thomas's that rests on a fact that goes back to Thos.
        root, _before = self.merged('moved-claim')
        edit(root, THOMAS_RECORD, 'created: 2026-01-01\n',
             f'  - to: "[[{JOHN}|John Reed]]"\n    type: neighbor\n'
             '    claims: ["[[c-ff00000003]]"]\ncreated: 2026-01-01\n')
        text = self.assert_refused(root, 'cannot-tell', THOMAS_RECORD, 'c-ff00000003')
        # It may have been so before the merge, so the message does not say it changed.
        self.assertNotIn('has changed since', text)

    def test_a_tie_that_carries_the_kept_mans_name(self) -> None:
        for number, extra in enumerate(([], ['--reciprocal'])):
            root, _before = self.merged(f'arc-{number}')
            with contextlib.redirect_stdout(io.StringIO()) as out:
                fha.main(['person', 'relate', JOHN, '--sibling', THOMAS, *extra,
                          '--root', str(root)])
            self.assertIn(f'[[{THOMAS}|Thomas Edward Hartley]]', (root / JOHN_RECORD).read_text(
                encoding='utf-8'), out.getvalue())
            self.assert_refused(root, 'cannot-tell', JOHN_RECORD)

    def test_an_adoptive_tie_is_no_proof_of_a_birth_tie(self) -> None:
        tie = '  - to: {}\n    type: {}\n    subtype: {}\n'
        root = build(self.tmp / 'arc')
        edit(root, f'people/stubs/{STEMS[THOS]}.md', 'created: 2026-01-02\n',
             tie.format(JOHN, 'parent', 'adoptive') + 'created: 2026-01-02\n')
        self.assertEqual(merge(root).data['status'], 'ok')
        for rel, to, kind in ((JOHN_RECORD, THOMAS, 'child'), (THOMAS_RECORD, JOHN, 'parent')):
            edit(root, rel, 'created: 2026-01-01\n',
                 tie.format(to, kind, 'biological') + 'created: 2026-01-01\n')
        self.assert_refused(root, 'cannot-tell', JOHN_RECORD, 'child')

    def test_a_guess_proves_only_a_guess(self) -> None:
        tie = '  - to: {}\n    type: {}\n{}'
        guess, firm = '    status: hypothesis\n', '    source: s-gggggggggg\n'
        for name, before, since in (('guess', guess, firm), ('firm', firm, guess)):
            with self.subTest(before=name):
                root = build(self.tmp / name)
                edit(root, f'people/stubs/{STEMS[THOS]}.md', 'created: 2026-01-02\n',
                     tie.format(JOHN, 'parent', before) + 'created: 2026-01-02\n')
                self.assertEqual(merge(root).data['status'], 'ok')
                for rel, to, kind in ((JOHN_RECORD, THOMAS, 'child'),
                                      (THOMAS_RECORD, JOHN, 'parent')):
                    edit(root, rel, 'created: 2026-01-01\n',
                         tie.format(to, kind, since) + 'created: 2026-01-01\n')
                self.assert_refused(root, 'cannot-tell', JOHN_RECORD, 'child')

    def tie(self, name: str, words: str, *, to_john: str = '') -> Path:
        root, _before = self.merged(name)
        edit(root, JOHN_RECORD, 'created: 2026-01-01\n',
             f'  - to: {THOMAS}\n    type: sibling\n{words}created: 2026-01-01\n')
        if to_john:
            edit(root, THOMAS_RECORD, 'created: 2026-01-01\n', to_john + 'created: 2026-01-01\n')
        return root

    def test_a_tie_the_kept_record_has_too(self) -> None:
        root = self.tie('arc', '    status: hypothesis\n',
                        to_john=f'  - to: {JOHN}\n    type: sibling\n    status: hypothesis\n')
        self.assert_refused(root, 'cannot-tell', JOHN_RECORD, 'sibling')

    def test_a_tie_with_no_sign_of_its_age_is_named(self) -> None:
        for number, words in enumerate((
                '    status: hypothesis\n', '    source: "[[s-eeeeeeeeee]]"\n',
                '    claims: ["[[c-ff00000005]]"]\n')):      # that claim named both men
            with self.subTest(words=words):
                root = self.tie(f'arc-{number}', words)
                for dry_run in (True, False):
                    result = unmerge(root, dry_run=dry_run)
                    self.assert_apart(result)
                    self.assertTrue([m for m in result.messages if m.level == 'warning'
                                     and JOHN_RECORD in m.text and 'sibling' in m.text],
                                    said(result))

    def test_a_link_to_the_kept_man_never_moves(self) -> None:
        story = 'notes/narratives/the-lakeside-farm.md'
        new = f'[[{STEMS[THOMAS]}|Thomas Edward Hartley]]'
        noted_link = f'[[{STEMS[THOMAS]}|Thos. Hartley]] bought it in 1875.'
        for number, (was, now) in enumerate((
                (noted_link, f'{new} sold it.\n\n{noted_link}'),         # a paragraph above
                (noted_link, f'{noted_link} So says {new}.'),             # on the same line
                (noted_link, f'{noted_link} So says {new[:-23]}he]].'),   # with words that say nothing
                (noted_link, f'{new[:-23]}He]] sold it.\n\n{noted_link}'))):
            with self.subTest(now=now):
                root, _before = self.merged(f'arc-{number}', obsidian=True)
                edit(root, story, was, now)
                self.assert_refused(root, 'cannot-tell', story, 'line 1')

    def test_a_link_whose_words_name_neither_man_is_named(self) -> None:
        # The note has no words for a link, so one put in its place shows nothing.
        story = 'notes/narratives/the-lakeside-farm.md'
        root, _before = self.merged(obsidian=True)
        edit(root, story, '|Thos. Hartley]] bought', '|He]] bought')
        for dry_run in (True, False):
            result = unmerge(root, dry_run=dry_run)
            self.assertEqual(result.data['status'], 'ok', said(result))
            self.assertEqual(result.exit_code, 1)
            self.assertRegex(said(result), f'Please check: .*line 10 of {story}')
        self.assertIn(f'{STEMS[THOS]}|He]]', (root / story).read_text(encoding='utf-8'))

    def test_a_list_of_people_that_loses_the_kept_man_is_named(self) -> None:
        # The note cannot say whether he was missing from the list before.
        root, before = self.merged()
        for dry_run in (True, False):
            result = unmerge(root, dry_run=dry_run)
            self.assert_apart(result)
            self.assertIn('c-ff00000001', said(result))
            self.assertIn(f'fha source set s-gggggggggg --add-person {THOMAS}', said(result))
        self.assertEqual(tree(root), before)

    def test_a_name_written_since_that_would_go_back_with_him(self) -> None:
        root, _before = self.merged()
        rel = 'sources/other/ledger_s-jjjjjjjjjj.md'
        (root / rel).write_text(
            '---\nid: s-jjjjjjjjjj\ntitle: Ledger\nsource_type: other\npeople: ["[[Tommy]]"]\n'
            'created: 2026-01-02\n---\n\n## Claims\n```yaml\n- value: Tommy owed a dollar\n'
            '  id: c-ff0000000d\n  type: note\n  persons: ["[[Tommy]]"]\n  status: suggested\n'
            '```\n', encoding='utf-8')
        self.assert_refused(root, 'changed-since', rel, 'c-ff0000000d')

    def ledger(self, root: Path, ref: str, story: str = '') -> str:
        """A source with one fact, which names one person by `ref`."""
        rel = 'sources/other/ledger_s-jjjjjjjjjj.md'
        (root / rel).write_text(
            '---\nid: s-jjjjjjjjjj\ntitle: Ledger\nsource_type: other\ncreated: 2026-01-02\n---\n\n'
            f'## Claims\n```yaml\n- value: A dollar owed\n  id: c-ff0000000d\n  type: note\n'
            f'  persons: ["{ref}"]\n  status: suggested\n```\n{story}', encoding='utf-8')
        return rel

    def test_a_part_given_to_the_kept_man_since_is_not_moved_unseen(self) -> None:
        # The note lists the claim and not its parts, so a new one shows only in its words.
        for number, (ref, refused) in enumerate((
                (THOMAS, False), (f'"[[{THOMAS}|Thomas Edward Hartley]]"', True))):
            with self.subTest(ref=ref):
                root = build(self.tmp / f'arc-{number}')
                rel = self.ledger(root, f'[[{THOS}]]')
                self.assertEqual(merge(root).data['status'], 'ok')
                edit(root, rel, '  status: suggested\n',
                     f'  status: suggested\n  roles:\n    subject: {ref}\n')
                if refused:
                    self.assert_refused(root, 'cannot-tell', rel, 'c-ff0000000d', 'subject')
                    continue
                for dry_run in (True, False):
                    # Most merges have such parts, so they are counted, not a warning each.
                    result = unmerge(root, dry_run=dry_run, list_parts=dry_run)
                    self.assert_apart(result)
                    self.assertIn(('c-ff0000000d', 'subject', rel), result.data['parts'])
                    self.assertNotIn('c-ff0000000d', '\n'.join(result.data['check']))
                    self.assertRegex(said(result), r'3 roles \(such as spouse or witness\)')
                    self.assertIn(f'subject of c-ff0000000d in {rel}', said(result))

    def test_a_part_that_shows_his_own_name_is_not_named(self) -> None:
        root = build(self.tmp / 'arc')
        edit(root, CENSUS, '  notes: the page also',
             f'  roles:\n    subject: "[[{THOS}|Thos. Hartley]]"\n  notes: the page also')
        before = tree(root)
        self.assertEqual(merge(root).data['status'], 'ok')
        result = unmerge(root)
        self.assert_apart(result)
        self.assertEqual(tree(root), before)
        self.assertNotIn('c-ff00000003', [cid for cid, _part, _rel in result.data['parts']])

    def shared_name(self, name: str) -> Path:
        """Both men are Thomas Edward Hartley in their own records."""
        root = build(self.tmp / name)
        edit(root, f'people/stubs/{STEMS[THOS]}.md', '  - Tommy\n',
             '  - Tommy\n  - Thomas Edward Hartley\n')
        edit(root, 'sources/other/family-notes_s-gggggggggg.md',
             'persons: [Thomas Edward Hartley, ', f'persons: [{THOMAS}, ')
        self.assertEqual(merge(root).data['status'], 'ok')
        return root

    def test_a_shared_name_that_would_mean_nobody(self) -> None:
        root = self.shared_name('arc')
        rel = self.ledger(root, '[[Thomas Edward Hartley]]')
        self.assert_refused(root, 'changed-since', rel, 'c-ff0000000d',
                            '[[Thomas Edward Hartley]]', f'[[{THOMAS}]]', f'[[{THOS}]]')
        # Doing what it says is enough, whichever of the two he means.
        for number, who in enumerate((THOMAS, THOS)):
            root = self.shared_name(f'pinned-{number}')
            self.ledger(root, f'[[{who}]]')
            self.assert_apart(unmerge(root))
        # Also in a record the merge changed.
        root = self.shared_name('noted')
        edit(root, JOHN_RECORD, 'created: 2026-01-01\n', 'people: ["[[Tommy]]"]\n'
             'created: 2026-01-01\n')
        self.assert_refused(root, 'changed-since', JOHN_RECORD, 'people')
        edit(root, JOHN_RECORD, '[[Tommy]]', f'[[{THOS}]]')
        self.assert_apart(unmerge(root))

    def test_a_private_name_of_any_kind(self) -> None:
        # The index follows a private birth name, though `aliases:` never lists it.
        for field in ('name_at_birth', 'married_name', 'also_known_as'):
            with self.subTest(field=field):
                root = build(self.tmp / field)
                edit(root, f'people/stubs/{STEMS[THOS]}.md', "name_at_birth: Thomas O'Hartley\n",
                     f"{field}: {{value: Thomas O'Hartley, restricted: true}}\n")
                self.assertEqual(merge(root).data['status'], 'ok')
                rel = self.ledger(root, "[[Thomas O'Hartley]]")
                self.assert_refused(root, 'changed-since', rel, 'c-ff0000000d')
                edit(root, rel, "[[Thomas O'Hartley]]", f'[[{THOMAS}]]')
                self.assert_apart(unmerge(root))

    def test_every_field_of_a_source_that_names_a_person(self) -> None:
        for number, field in enumerate((
                'named_as: [{person: "[[Tommy]]", as_written: T. Hartley}]',
                'speakers: [Tommy]', 'tested_person: "[[Tommy]]"',
                'quotes: [{speaker: Tommy, text: Good corn}]')):
            with self.subTest(field=field):
                root, _before = self.merged(f'arc-{number}')
                rel = self.ledger(root, f'[[{THOMAS}]]')
                edit(root, rel, 'source_type: other\n', f'source_type: other\n{field}\n')
                self.assert_refused(root, 'changed-since', rel, field.partition(':')[0], 'Tommy')
                edit(root, rel, 'Tommy', THOMAS)
                self.assert_apart(unmerge(root))

    def test_a_name_beside_the_kept_mans_id(self) -> None:
        # Both mean Thomas now, so only entry by entry does the second one show.
        for number, (field, name) in enumerate((
                (f'named_as: [{{person: {THOMAS}, as_written: T. Hartley}}, '
                 '{person: Tommy, as_written: Tommy}]', 'named_as'),
                (f'quotes: [{{speaker: {THOMAS}, text: Good corn}}, '
                 '{speaker: "[[Tommy]]", text: Bad corn}]', 'quotes'),
                (f'people: [{THOMAS}, Tommy]', 'people'))):
            with self.subTest(field=name):
                root, _before = self.merged(f'arc-{number}')
                rel = self.ledger(root, f'[[{THOMAS}]]')
                edit(root, rel, 'source_type: other\n', f'source_type: other\n{field}\n')
                self.assert_refused(root, 'changed-since', rel, name, 'Tommy')
        root, _before = self.merged('claim')
        rel = self.ledger(root, f'[[{THOMAS}]]", "Tommy')
        self.assert_refused(root, 'changed-since', rel, 'c-ff0000000d')
        # A second mention that comes to mean nobody takes nothing from the fact,
        # but a printed name with nobody behind it is lost.
        root = self.shared_name('nobody')
        rel = self.ledger(root, f'[[{THOMAS}]]", "Thomas Edward Hartley')
        self.assert_apart(unmerge(root, dry_run=True))
        edit(root, rel, 'source_type: other\n', 'source_type: other\nnamed_as: [{person: '
             f'{THOMAS}, as_written: T. H.}}, {{person: Thomas Edward Hartley, as_written: T.}}]\n')
        self.assert_refused(root, 'changed-since', rel, 'named_as')
        root, _before = self.merged('event')
        rel = 'events/a-fair_e-jjjjjjjjjj.md'
        (root / rel).write_text(
            f'---\nid: e-jjjjjjjjjj\ntitle: A fair\nkind: reunion\n'
            f'subjects: ["[[{THOMAS}]]", "[[Tommy]]"]\ncreated: 2026-01-02\n---\n',
            encoding='utf-8')
        self.assert_refused(root, 'changed-since', rel, 'subjects')

    def test_a_shared_name_beside_an_id_that_goes_back(self) -> None:
        # Thomas's ID on these lines becomes Thos.'s, so the name was his only mention.
        notes = 'sources/other/family-notes_s-gggggggggg.md'
        for number, (was, now, where) in enumerate((
                ('people: ["[[p-aaaaaaaaaa|Thos. Hartley]]"',
                 'people: ["[[p-aaaaaaaaaa|Thos. Hartley]]", {}', 'people'),
                ('- persons: [p-aaaaaaaaaa', '- persons: [p-aaaaaaaaaa, {}', 'c-ff00000008'))):
            with self.subTest(where=where):
                root = self.shared_name(f'arc-{number}')
                clean = (root / notes).read_text(encoding='utf-8')
                edit(root, notes, was, now.format('Thomas Edward Hartley'))
                text = self.assert_refused(root, 'changed-since', notes, where, 'take the name out')
                # An ID written there would go back with the rest, so it does not say to.
                self.assertNotIn('in place of the name', text)
                (root / notes).write_text(clean, encoding='utf-8', newline='\n')
                edit(root, notes, was, now.format(THOMAS))
                self.assert_refused(root, 'cannot-tell', notes)
                (root / notes).write_text(clean, encoding='utf-8', newline='\n')
                self.assert_apart(unmerge(root))

    def test_an_untouched_merge_does_not_look_like_trouble(self) -> None:
        root = build(self.tmp / 'arc')
        edit(root, 'sources/other/family-notes_s-gggggggggg.md',
             'people: ["[[p-bbbbbbbbbb|Thos. Hartley]]"]',
             f'people: ["[[{THOS}|Thos. Hartley]]", "[[{THOMAS}|Thomas Edward Hartley]]"]')
        self.assertEqual(merge(root).data['status'], 'ok')
        for dry_run in (True, False):
            result = unmerge(root, dry_run=dry_run)
            self.assertEqual((result.data['status'], result.exit_code), ('ok', EXIT_CLEAN),
                             said(result))
            self.assertNotIn('Please check', said(result))
            # One line, which agrees with the one after it about what stays.
            self.assertRegex(said(result), r'2 roles \(such as spouse or witness\) '
                             r"(would go|went) back with Thos\. Hartley's facts\. If you added one "
                             r'for Thomas Edward Hartley since the merge, it (would go|went) back '
                             r'too\.')
            self.assertIn('Everything else written about', said(result))
            # The preview says how to see them; afterwards there is no preview, so it shows them.
            self.assertEqual('--list-parts' in said(result), dry_run)
            self.assertEqual('witness of c-ff00000008' in said(result), not dry_run)

    def test_many_roles_can_still_be_seen_afterwards(self) -> None:
        root, _before = self.merged()
        with mock.patch.object(confirm, '_ROLES_SHOWN', 1):
            text = said(unmerge(root))
        self.assertNotIn('witness of c-ff00000008', text)
        self.assertIn('fha undo', text)
        self.assertIn(f'fha confirm unmerge {THOS} --dry-run --list-parts', text)

    def test_a_record_with_a_generated_summary_near_its_top(self) -> None:
        # Only the summary is the tools'. The ties and the words around it are his.
        root, _before = self.merged()
        rel = f'people/stubs/hartley__ann_{THIRD}.md'
        record = (f'---\nid: {THIRD}\nname: Ann Hartley\nliving: false\n{{}}---\n\n'
                  '<!-- GENERATED-BEGIN summary -->\nBorn 1850.\n<!-- GENERATED-END summary -->\n\n'
                  'She kept house for {}.\n')
        (root / rel).write_text(record.format(
            'relationships:\n  - to: "[[Tommy]]"\n    type: sibling\n', 'him'), encoding='utf-8')
        self.assertLess(record.index('GENERATED'), 300)
        self.assert_refused(root, 'changed-since', rel, 'relationships')
        (root / rel).write_text(record.format('', '[[Tommy]]'), encoding='utf-8')
        result = unmerge(root)
        self.assert_apart(result)
        self.assertRegex('\n'.join(result.data['check']), rf'{rel}, line 11: .*Tommy')

    def test_the_merge_counts_the_mentions_in_such_a_record(self) -> None:
        counts = []
        for name, summary in (('plain', ''), ('summary', '<!-- GENERATED-BEGIN summary -->\n'
                                              'Born 1850.\n<!-- GENERATED-END summary -->\n')):
            root = build(self.tmp / name)
            (root / f'people/stubs/hartley__ann_{THIRD}.md').write_text(
                f'---\nid: {THIRD}\nname: Ann Hartley\nliving: false\n---\n\n{summary}\n'
                f'She kept house for [[{THOS}]].\n', encoding='utf-8')
            counts.append(merge(root).data['prose_refs_remaining'])
        self.assertEqual(counts[0], counts[1])

    def test_confirm_imports_no_other_tool(self) -> None:
        # Shared code lives in _lib.py only (AGENTS_TOOLING.md).
        tools = {p.stem for p in (ROOT / 'tools').glob('*.py')} - {'_lib'}
        nodes = list(ast.walk(ast.parse((ROOT / 'tools/confirm.py').read_text(encoding='utf-8'))))
        named = {a.name for n in nodes if isinstance(n, ast.Import) for a in n.names}
        named |= {n.module for n in nodes if isinstance(n, ast.ImportFrom)}
        self.assertEqual(named & tools, set())

    def test_a_link_by_name_anywhere_the_index_reads(self) -> None:
        root, _before = self.merged()
        rel = self.ledger(root, f'[[{THOMAS}]]', '\n## Household\n```yaml\ncolumns: [Age]\n'
                          'rows:\n  - person: Tommy\n    answers: ["40"]\n```\n')
        edit(root, rel, '  status: suggested\n', '  status: suggested\n  notes: ask [[Tommy]]\n')
        (root / 'to-do.md').write_text('Write to [[Tommy]].\n', encoding='utf-8')
        result = unmerge(root)
        self.assert_apart(result)
        checks = '\n'.join(result.data['check'])
        self.assertRegex(checks, rf'{rel}, line 15: .*Tommy')
        self.assertRegex(checks, rf'{rel}, Household: .*Tommy')
        self.assertRegex(checks, r'to-do\.md, line 1: .*Tommy')

    def test_names_mean_here_what_they_mean_in_the_index(self) -> None:
        root = self.shared_name('arc')
        edit(root, JOHN_RECORD, 'created: 2026-01-01\n',
             'also_known_as: [Jack Reed, {value: Jock, restricted: true}]\n'
             'married_name: {value: John Webb, restricted: true}\ncreated: 2026-01-01\n')
        edit(root, NANCY_RECORD, 'created: 2026-01-01\n', 'name_variants: [Nan Webb]\n'
             'name_at_birth: John Webb\ncreated: 2026-01-01\n')
        for apart in (False, True):
            if apart:
                self.assert_apart(unmerge(root))
            index.build_index(root, load_fha_yaml(root))
            with contextlib.closing(sqlite3.connect(root / '.cache' / 'index.sqlite')) as conn:
                want = resolve_map_from_aliases(conn, ('P',))
            metas = {pid: meta for pid, (_p, meta) in confirm._scan_person_profiles(
                root, None).items()}
            self.assertEqual(confirm._index_name_map(metas), want)

    def test_a_story_link_by_name_that_changes_person_is_named(self) -> None:
        # The merge leaves names in a story alone, so this may be older than it.
        root = self.shared_name('arc')
        rel = self.ledger(root, f'[[{THOMAS}]]', '\n[[Tommy]] paid.\n\n[[Thomas Edward Hartley]] '
                          'did not.\n')
        story = 'notes/narratives/a-debt.md'
        (root / story).write_text('---\ntitle: A debt\npeople: [Tommy]\n---\n\nA dollar.\n',
                                  encoding='utf-8')
        for dry_run in (True, False):
            result = unmerge(root, dry_run=dry_run)
            self.assert_apart(result)
            checks = '\n'.join(result.data['check'])
            self.assertRegex(checks, rf'{rel}, line 17: .*Tommy.*{THOS}')
            self.assertRegex(checks, rf'{rel}, line 19: .*Thomas Edward Hartley.*both')
            self.assertRegex(checks, rf'{story}, people: .*Tommy.*{THOS}')

    def test_a_person_is_never_put_back_into_another_part(self) -> None:
        # The merge took Thos.'s line out from under `household_member:`. Two
        # lines added above would put him back one part higher, as a head.
        root = build(self.tmp / 'arc')
        edit(root, CENSUS, '    household_member: [p-cccccccccc, p-aaaaaaaaaa]\n',
             '      - p-cccccccccc\n    household_member:\n      - p-aaaaaaaaaa\n'
             '      - p-bbbbbbbbbb\n')
        edit(root, CENSUS, '    head: p-bbbbbbbbbb\n', '    head:\n')
        edit(root, CENSUS, '    - "[[p-bbbbbbbbbb|Thos. Hartley]]"      # the head\n', '')
        edit(root, CENSUS, '\n  - "[[p-bbbbbbbbbb|Thos. Hartley]]"\n', '\n')
        before = tree(root)
        self.assertEqual(merge(root).data['status'], 'ok')
        clean = tree(root)
        edit(root, CENSUS, 'source_type: census\n',
             'source_type: census\nrepository: Lakeside library\ncitation: Page 4\n')
        self.assert_refused(root, 'changed-since', CENSUS)
        (root / CENSUS).write_bytes(clean[CENSUS])
        self.assert_apart(unmerge(root))
        self.assertEqual(tree(root), before)

    def two_roles(self, name: str, member: str) -> tuple[Path, dict[str, bytes]]:
        """A census where Thomas is a head and a member, and Thos. a member."""
        root = build(self.tmp / name)
        edit(root, CENSUS, '    head: p-bbbbbbbbbb\n    household_member: [p-cccccccccc, '
             'p-aaaaaaaaaa]\n', '    head:\n      - p-aaaaaaaaaa\n    household_member:\n' + member)
        before = tree(root)
        self.assertEqual(merge(root).data['status'], 'ok')
        return root, before

    def test_a_line_that_could_go_back_into_either_of_two_parts(self) -> None:
        # He is on both lists, so a line put back into the wrong one names nobody new.
        a, b = '      - p-aaaaaaaaaa\n', '      - p-bbbbbbbbbb\n'
        for name, member in (('kept-first', a + b), ('old-first', b + a), ('old-only', b)):
            with self.subTest(name=name):
                root, _before = self.two_roles(name, member)
                for note in (None, '    # the clerk\n    # wrote fast\n'):
                    if note:
                        edit(root, CENSUS, '    head:\n', note + '    head:\n')
                    text = self.assert_refused(root, 'cannot-tell' if not note else mock.ANY,
                                               CENSUS)
                    if not note:
                        self.assertIn('c-ff00000005', text)
                        self.assertIn('head, household_member', text)

    def test_one_list_he_can_go_back_into_is_enough(self) -> None:
        root = build(self.tmp / 'arc')
        edit(root, CENSUS, '    household_member: [p-cccccccccc, p-aaaaaaaaaa]\n',
             '    household_member:\n      - p-cccccccccc\n      - p-aaaaaaaaaa\n'
             '      - p-bbbbbbbbbb\n')
        before = tree(root)
        self.assertEqual(merge(root).data['status'], 'ok')
        self.assert_apart(unmerge(root))
        self.assertEqual(tree(root), before)

    def test_a_tie_put_back_inside_another_one(self) -> None:
        # Thos.'s whole entry was folded away. Lines added above it would put it
        # back in the middle of the next tie, and take that tie's source.
        root = build(self.tmp / 'arc')
        edit(root, JOHN_RECORD, 'created: 2026-01-01\n',
             f'  - to: {THOMAS}\n    type: friend\n    note: a neighbour\n    source: s-gggggggggg\n'
             'created: 2026-01-01\n')
        self.assertEqual(merge(root).data['status'], 'ok')
        clean = (root / JOHN_RECORD).read_text(encoding='utf-8')
        for extra in range(1, 5):
            (root / JOHN_RECORD).write_text(clean.replace(
                'relationships:\n', 'relationships:\n' + '  # a note\n' * extra), encoding='utf-8',
                newline='\n')
            with self.subTest(extra=extra):
                self.assertEqual(unmerge(root, dry_run=True).exit_code, EXIT_FAILURE)

    def test_a_name_however_yaml_writes_it(self) -> None:
        for number, ref in enumerate((
                "'[[Thomas O''Hartley]]'", '"[[Thomas O\\x27Hartley]]"',
                '"[[Thomas\n    O\'Hartley]]"', "Thomas\n      O'Hartley")):
            with self.subTest(ref=ref):
                root, _before = self.merged(f'arc-{number}')
                rel = self.ledger(root, 'X')
                edit(root, rel, 'persons: ["X"]', f'persons:\n    - {ref}')
                self.assert_refused(root, 'changed-since', rel, 'c-ff0000000d', "O'Hartley")


STORY = 'notes/narratives/the-lakeside-farm.md'
LEDGER = 'sources/other/family-notes_s-gggggggggg.md'


class TheNoteHasEveryLine(_TempArchive):
    """What the merge changed goes back, and nothing else does."""

    def one_named(self, name: str = 'arc', **form) -> tuple[Path, dict[str, bytes]]:
        root = one_at_a_time(build(self.tmp / name, **form))
        before = tree(root)
        self.assertEqual(merge(root).data['status'], 'ok')
        return root, before

    def assert_back_except(self, root: Path, before: dict[str, bytes], rel: str,
                           *swaps: tuple[str, str]) -> None:
        """Apart with nothing to check, and every file as it was before the
        merge but `rel`, which keeps what he wrote in it since."""
        for dry_run in (True, False):
            result = unmerge(root, dry_run=dry_run)
            self.assertEqual((result.data['status'], result.exit_code), ('ok', EXIT_CLEAN),
                             said(result))
            self.assertNotIn('Please check', said(result))
        want = before[rel].decode()
        for was, now in swaps:
            self.assertEqual(want.count(was), 1, was)
            want = want.replace(was, now)
        self.assertEqual(tree(root), {**before, rel: want.encode()})

    def test_an_untouched_merge_leaves_nothing_to_check(self) -> None:
        for obsidian in (False, True):
            root, before = self.merged(f'arc-{obsidian}', obsidian=obsidian)
            result = unmerge(root)
            self.assertEqual((result.exit_code, result.data['check'], result.data['parts']),
                             (EXIT_CLEAN, [], []), said(result))
            self.assertNotIn('roles (such as', said(result))
            self.assertEqual(tree(root), before)

    def test_a_link_with_words_that_name_neither(self) -> None:
        root = build(self.tmp / 'arc', obsidian=True)
        edit(root, STORY, '|Thos. Hartley]] bought', '|He]] bought')
        before = tree(root)
        merge(root)
        self.assert_back_except(root, before, STORY)

    def test_a_part_added_since_stays_with_the_kept_man(self) -> None:
        added = f'  roles:\n    informant: {THOMAS}\n    neighbor:\n      - {THOMAS}\n'
        root, before = self.one_named()
        edit(root, CENSUS, '  notes: the page also', f'{added}  notes: the page also')
        self.assert_back_except(root, before, CENSUS,
                                ('  notes: the page also', f'{added}  notes: the page also'))

    def test_a_tie_added_since_stays_with_the_kept_man(self) -> None:
        for number, words in enumerate((
                '    status: hypothesis\n', '    source: "[[s-eeeeeeeeee]]"\n',
                '    claims: ["[[c-ff0000000b]]"]\n')):
            with self.subTest(words=words):
                root, before = self.merged(f'arc-{number}')
                tie = f'  - to: {THOMAS}\n    type: sibling\n{words}created: 2026-01-01\n'
                edit(root, JOHN_RECORD, 'created: 2026-01-01\n', tie)
                self.assert_back_except(root, before, JOHN_RECORD, ('created: 2026-01-01\n', tie))

    def test_a_guessed_tie_from_before_the_merge_goes_back(self) -> None:
        root = build(self.tmp / 'arc')
        edit(root, JOHN_RECORD, 'created: 2026-01-01\n', f'  - to: {THOS}\n    type: sibling\n'
             '    status: hypothesis\ncreated: 2026-01-01\n')
        before = tree(root)
        merge(root)
        self.assert_back_except(root, before, JOHN_RECORD)

    def test_a_link_added_since_stays_with_the_kept_man(self) -> None:
        for number, shown in enumerate(('Thomas Edward Hartley', 'He', 'Thos.')):
            with self.subTest(shown=shown):
                root, before = self.merged(f'arc-{number}', obsidian=True)
                new = f'[[{STEMS[THOMAS]}|{shown}]] sold it.'
                edit(root, STORY, '# The Lakeside farm\n', f'# The Lakeside farm\n\n{new}\n')
                edit(root, STORY, 'it in 1875.', f'it in 1875. {new}')
                self.assert_back_except(
                    root, before, STORY, ('# The Lakeside farm\n', f'# The Lakeside farm\n\n{new}\n'),
                    ('it in 1875.', f'it in 1875. {new}'))

    def test_a_link_that_reads_the_same_as_the_noted_one(self) -> None:
        root, _before = self.merged(obsidian=True)
        same = f'[[{STEMS[THOMAS]}|Thos. Hartley]]'
        edit(root, STORY, '# The Lakeside farm\n', f'# The Lakeside farm\n\n{same} sold it.\n')
        self.assert_refused(root, 'cannot-tell', STORY, 'there 2 times', 'wrote 1 of them', same)

    def assert_left(self, root: Path, rel: str, *shows: str) -> str:
        """Apart, with his line kept and shown, in the preview as in the run."""
        before = tree(root)
        for dry_run in (True, False):
            result = unmerge(root, dry_run=dry_run)
            self.assertEqual((result.data['status'], result.exit_code), ('ok', EXIT_WARNINGS), said(result))
            line = next(t for t in said(result).split('\n') if f'Please check: {rel}: ' in t)
            for words in shows:
                self.assertIn(words, line)
            if dry_run:
                self.assertEqual(tree(root), before)
        self.assertFalse(list((root / 'people').rglob('MERGED-INTO-*')))
        return line

    def test_a_noted_line_that_reads_differently_stays_and_is_shown(self) -> None:
        for name, rel, was, now, shows in (
                ('claim', CENSUS, f'    spouse: [{THOMAS}, {NANCY}]', f'    spouse: [{THOMAS}]',
                 ('c-ff00000002', f'Before the merge: spouse: [{THOS}, {NANCY}]',
                  f'As the merge left it: spouse: [{THOMAS}, {NANCY}]', f'Now: spouse: [{THOMAS}]')),
                ('tie', JOHN_RECORD, f'[[{THOMAS}|Thos. Hartley]]', f'[[{THOMAS}|Tom]]',
                 ('relationships', f'- to: "[[{THOS}|Thos. Hartley]]"',
                  f'Now: - to: "[[{THOMAS}|Tom]]"')),
                ('kept', THOMAS_RECORD, 'name_variants: [', 'name_variants: [Tommy H., ',
                 ('name_variants', 'Now: name_variants: [Tommy H., ')),
                ('gone', CENSUS, f'  persons: ["[[{THOMAS}|Thos. Hartley]]", "[[{NANCY}|Nancy Webb]]"]\n',
                 '', ('c-ff00000002', 'Now: it is not there')),
                ('last-line', THOMAS_RECORD, "John Reed]]'\n    type: friend\n",
                 "John Reed]]'\n    type: neighbor\n", ('relationships', "Now: - to: '[[p-dddddddddd|John Reed]]' / type: neighbor")),
                ('split', THOMAS_RECORD, "John Reed]]'\n", "John Reed]]'\n    # mine\n",
                 ('relationships', "Now: - to: '[[p-dddddddddd|John Reed]]' / # mine / type: friend"))):
            with self.subTest(name=name):
                root, before = self.merged(name)
                edit(root, rel, was, now)
                mine = (root / rel).read_text(encoding='utf-8')
                self.assert_left(root, rel, *shows)
                # Every other file is as it was before the merge, and his words are in this one.
                self.assertEqual({k: v for k, v in tree(root).items() if k != rel},
                                 {k: v for k, v in before.items() if k != rel})
                if now:
                    self.assertIn(now, (root / rel).read_text(encoding='utf-8'))
                if rel == CENSUS:        # the whole fact stays, and not half of it
                    fact = mine[mine.index('- value: Thos. Hartley and Nancy'):]
                    self.assertIn(fact[:fact.index('```')], (root / rel).read_text(encoding='utf-8'))

    def test_a_changed_line_of_a_fact_that_named_both_is_refused(self) -> None:
        root, _before = self.merged()
        edit(root, CENSUS, f'    head: {THOMAS}', f'    head: {THOMAS}  # so he said')
        self.assert_refused(root, 'changed-since', CENSUS, 'c-ff00000005', f'Before the merge: head: {THOS}',
                            f'Now: head: {THOMAS}  # so he said')

    def test_a_noted_link_that_reads_differently_stays_and_is_shown(self) -> None:
        root, before = self.merged(obsidian=True)
        edit(root, STORY, '|Thos. Hartley]] bought', '|Thos.]] bought')
        self.assert_left(root, STORY, f'Before the merge: [[{STEMS[THOS]}|Thos. Hartley]]',
                         f'Now: [[{STEMS[THOMAS]}|Thos.]]', f'write {THOS} there in place of {THOMAS}')
        story = before[STORY].decode().replace(f'[[{STEMS[THOS]}|Thos. Hartley]] bought',
                                               f'[[{STEMS[THOMAS]}|Thos.]] bought')
        self.assertEqual(tree(root), {**before, STORY: story.encode()})

    def test_a_tie_that_rests_on_a_fact_that_stays_is_said(self) -> None:
        root, _before = self.merged()
        edit(root, CENSUS, f'    spouse: [{THOMAS}, {NANCY}]', f'    spouse: [{THOMAS}]')
        self.assert_left(root, CENSUS, f'A family tie that rests on it does go back to Thos. Hartley ({THOS})')

    def test_a_corrected_field_does_not_hold_the_next_one_back(self) -> None:
        # The merge wrote both names in one run of lines.
        root, _before = self.merged()
        edit(root, THOMAS_RECORD, "name_at_birth: Thomas O'Hartley", 'name_at_birth: Thomas OHartley')
        line = self.assert_left(root, THOMAS_RECORD, 'a line of name_at_birth:',
                                'Now: name_at_birth: Thomas OHartley.')
        self.assertNotIn('name_variants', line)
        self.assertIn('name_variants: [T. E. Hartley]\n', (root / THOMAS_RECORD).read_text(encoding='utf-8'))

    def test_a_deleted_page_id_does_not_leave_the_other_pages_behind(self) -> None:
        root, before = self.merged()
        edit(root, THOMAS_RECORD, "  ancestry: '1234'\n", '')
        self.assert_left(root, THOMAS_RECORD, "As the merge left it: ancestry: '1234'. Now: it is not there.")
        self.assertEqual(tree(root), before)

    def test_a_page_he_marked_as_seen_is_shown_and_not_called_gone(self) -> None:
        root, _before = self.merged()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            fha.main(['person', 'set-external-reviewed', THOMAS, 'wikitree', '--id', 'Hartley-2',
                      '--date', '2026-12-31', '--root', str(root)])
        self.assertIn('reviewed: 2026-12-31', (root / THOMAS_RECORD).read_text(encoding='utf-8'))
        self.assert_left(root, THOMAS_RECORD, 'Now: - {id: Hartley-2, reviewed: 2026-12-31}.',
                         'take it out by hand')

    def test_what_still_stands_of_a_changed_entry_is_shown_whole(self) -> None:
        root, _before = self.merged()
        edit(root, THOMAS_RECORD, "John Reed]]'\n    type: friend\n    claims", "John Reed]]'\n    claims")
        self.assert_left(root, THOMAS_RECORD, "Now: - to: '[[p-dddddddddd|John Reed]]' / claims: [\"[[c-ff00000004]]\"]")

    def test_the_heading_of_a_list_stays_while_an_entry_of_his_does(self) -> None:
        root = build(self.tmp / 'arc')
        edit(root, THOMAS_RECORD, f'relationships:\n  - to: "[[{NANCY}|Nancy Webb]]"\n    type: spouse\n'
             '    claims: ["[[c-ff00000001]]"]\n', '')
        merge(root)
        edit(root, THOMAS_RECORD, 'type: friend\n', 'type: neighbor\n')
        self.assert_left(root, THOMAS_RECORD, 'type: neighbor')
        self.assertEqual([t['type'] for t in noted.header(root / THOMAS_RECORD)['relationships']], ['neighbor'])

    def test_a_deleted_line_is_not_taken_for_somebody_elses(self) -> None:
        event = 'events/hartley-webb-wedding_e-hhhhhhhhhh.md'
        tie = ("  - to: '[[p-dddddddddd|John Reed]]'\n    type: friend\n    claims: [\"[[c-ff00000004]]\"]\n")
        for name, rel, gone in (('event', event, f'  - "[[{THOMAS}|Thos. Hartley]]"\n'),
                                ('tie', THOMAS_RECORD, tie)):
            with self.subTest(name=name):
                root, before = self.merged(name)
                edit(root, rel, gone, '')
                line = self.assert_left(root, rel, 'Now: it is not there.')
                self.assertTrue(line.endswith('Now: it is not there.'), line)      # and nothing to do
                if name == 'tie':
                    self.assertEqual(tree(root), before)

    def test_a_changed_alias_is_named_when_facts_go_by_it(self) -> None:
        root, _before = self.merged()
        edit(root, THOMAS_RECORD, "Tommy, Thomas O'Hartley]", "Tommy, Thomas O'Hartley, Tom]")
        self.assert_refused(root, 'changed-since', f'{THOMAS_RECORD}: in aliases', "O'Hartley, Tom]")

    def test_one_changed_tie_does_not_hold_the_others_back(self) -> None:
        # The merge added two ties to the kept record in one run of lines.
        root, _before = self.merged()
        edit(root, THOMAS_RECORD, "John Reed]]'\n    type: friend\n", "John Reed]]'\n    type: neighbor\n")
        self.assert_left(root, THOMAS_RECORD, 'type: neighbor', 'the old record has its own again')
        ties = noted.header(root / THOMAS_RECORD)['relationships']
        self.assertEqual([(t['type'], [str(c) for c in t['claims']]) for t in ties],
                         [('spouse', ['[[c-ff00000001]]']), ('neighbor', ['[[c-ff00000004]]'])])

    def test_lines_added_above_change_nothing(self) -> None:
        for number, (rel, was, now) in enumerate((
                (JOHN_RECORD, 'name: John Reed\n', 'name: John Reed\nsex: M\n'),
                (CENSUS, 'source_type: census\n', 'source_type: census\ncitation: Page 4\n# mine\n'),
                (CENSUS, '  type: occupation\n', '  type: occupation\n  # the clerk\n  # wrote fast\n'),
                (STORY, '# The Lakeside farm\n', '# The Lakeside farm\n\nA new line.\n'))):
            for obsidian in (False, True):
                with self.subTest(now=now, obsidian=obsidian):
                    root, before = self.one_named(f'arc-{number}-{obsidian}', obsidian=obsidian)
                    edit(root, rel, was, now)
                    self.assert_back_except(root, before, rel, (was, now))

    def test_spaces_at_the_end_of_a_noted_line_are_no_change(self) -> None:
        root, before = self.merged()
        for rel, line in ((CENSUS, f'    head: {THOMAS}\n'), (CENSUS, f'    spouse: [{THOMAS}, {NANCY}]\n'),
                          (JOHN_RECORD, f'  - to: "[[{THOMAS}|Thos. Hartley]]"\n')):
            edit(root, rel, line, line[:-1] + '  \n')
        result = unmerge(root)
        self.assertEqual(result.exit_code, EXIT_CLEAN, said(result))
        self.assertEqual({rel: re.sub(rb' +\n', b'\n', data) for rel, data in tree(root).items()},
                         {rel: re.sub(rb' +\n', b'\n', data) for rel, data in before.items()})

    def test_a_line_that_differs_only_in_the_spaces_before_it_says_so(self) -> None:
        root, _before = self.merged()
        edit(root, JOHN_RECORD, f'  - to: "[[{THOMAS}|Thos. Hartley]]"\n    type: friend\n    claims: [',
             f'   - to: "[[{THOMAS}|Thos. Hartley]]"\n     type: friend\n     claims: [')
        self.assert_left(root, JOHN_RECORD, 'the same words, with other spaces')

    def test_the_kept_man_was_renamed_since(self) -> None:
        # The line before the merge named the old man's file, whatever the kept man's is called now.
        root, _before = self.merged(obsidian=True)
        new = f'hartley__tom_e_{THOMAS}'
        (root / THOMAS_RECORD).rename(root / THOMAS_RECORD.replace(STEMS[THOMAS], new))
        for path in root.rglob('*.md'):
            if not path.name.startswith('MERGED-INTO-'):
                path.write_bytes(path.read_bytes().replace(STEMS[THOMAS].encode(), new.encode()))
        text = self.assert_refused(root, 'changed-since', STEMS[THOS])
        self.assertIn(f'Before the merge: - "[[{STEMS[THOS]}|Thos. Hartley]]"', text)

    def test_a_new_fact_about_a_man_off_the_people_list_is_named(self) -> None:
        # The list had only Thos., so it goes back to him alone.
        root, _before = self.one_named()
        edit(root, FAMILY_NOTES, '- value: Tommy and John were friends\n',
             f'- value: Thomas was a miller\n  id: c-ff0000000c\n  type: occupation\n'
             f'  persons: [{THOMAS}]\n  status: suggested\n\n- value: Tommy and John were friends\n')
        result = unmerge(root)
        # The list is as it was, so this is an offer and no "Please check".
        self.assertEqual(result.exit_code, EXIT_CLEAN, said(result))
        self.assertIn('c-ff0000000c', said(result))
        self.assertIn(f'fha source set s-gggggggggg --add-person {THOMAS}', said(result))

    def test_two_noted_lines_that_read_the_same(self) -> None:
        # Thos. was the head and the informant, each on a line of his own.
        root = one_at_a_time(build(self.tmp / 'arc'))
        edit(root, CENSUS, '  notes: the page also', f'  roles:\n    head:\n      - {THOS}\n'
             f'    informant:\n      - {THOS}\n  notes: the page also')
        before = tree(root)
        merge(root)
        clean = (root / CENSUS).read_bytes()
        edit(root, CENSUS, '    informant:\n', '    # by the door\n    informant:\n')
        self.assert_back_except(root, before, CENSUS,
                                ('    informant:\n', '    # by the door\n    informant:\n'))
        # A third one written since: nothing says which two the merge wrote.
        merge(root)
        (root / CENSUS).write_bytes(clean)
        edit(root, CENSUS, '    informant:\n', f'    neighbor:\n      - {THOMAS}\n    informant:\n')
        self.assert_refused(root, 'cannot-tell', CENSUS, 'c-ff00000003', 'there 3 times',
                            'wrote 2 of them')

    def test_a_line_the_merge_took_out_that_could_go_into_two_parts(self) -> None:
        # Thomas is a head and a member, and so was Thos. a member: no words are left of him.
        for number, member in enumerate((f'      - {THOMAS}\n      - {THOS}\n',
                                         f'      - {THOS}\n      - {THOMAS}\n')):
            root = build(self.tmp / f'arc-{number}')
            edit(root, CENSUS, f'    head: {THOS}\n    household_member: [{NANCY}, {THOMAS}]\n',
                 f'    head:\n      - {THOMAS}\n    household_member:\n{member}')
            merge(root)
            self.assert_refused(root, 'cannot-tell', CENSUS, 'c-ff00000005', 'head, household_member')

    def test_two_links_of_the_same_words(self) -> None:
        # Both men are "Thomas" in Nancy's story, on one line or on two.
        twin = f'[[{STEMS[THOMAS]}|Thomas]]'
        for name, was, now, reads in (('one', '', '', 'Nancy married him, or was it'),
                                      ('two', ', or was it ', '.\n\nOr was it ', 'it is not there.')):
            with self.subTest(name=name):
                root = build(self.tmp / name, obsidian=True)
                edit(root, NANCY_RECORD, '|Thos. Hartley]], or', '|Thomas]], or')
                if was:
                    edit(root, NANCY_RECORD, was, now)
                before = tree(root)
                merge(root)
                merged = (root / NANCY_RECORD).read_bytes()
                result = unmerge(root)
                self.assertEqual(result.exit_code, EXIT_CLEAN, said(result))
                self.assertEqual(tree(root), before)
                merge(root)
                # The merge's own link is gone: the other one is not taken for it.
                (root / NANCY_RECORD).write_bytes(merged.replace(
                    f'Nancy married {twin}'.encode(), b'Nancy married him'))
                self.assert_left(root, NANCY_RECORD, 'Before the merge', f'Now: {reads}')
                self.assertIn(twin, (root / NANCY_RECORD).read_text(encoding='utf-8'))

    def test_a_tie_that_was_folded_away_never_lands_inside_another(self) -> None:
        root = build(self.tmp / 'arc')
        edit(root, JOHN_RECORD, 'created: 2026-01-01\n',
             f'  - to: {THOMAS}\n    type: friend\n    note: a neighbour\n    source: s-gggggggggg\n'
             'created: 2026-01-01\n')
        before = tree(root)
        merge(root)
        clean = (root / JOHN_RECORD).read_bytes()
        for extra in range(5):
            with self.subTest(extra=extra):
                above = 'relationships:\n' + '  # a note\n' * extra
                (root / JOHN_RECORD).write_bytes(clean)
                edit(root, JOHN_RECORD, 'relationships:\n', above)
                result = unmerge(root, dry_run=True)
                if result.exit_code != EXIT_FAILURE:
                    self.assert_back_except(root, before, JOHN_RECORD, ('relationships:\n', above))
                    merge(root)

    def test_a_name_written_since_beside_the_kept_mans_id(self) -> None:
        # What he wrote since stays, so the advice is to write whom he means.
        root, _before = self.one_named()
        edit(root, CENSUS, '  notes: the page also', '  roles:\n    informant: Tommy\n'
             '  notes: the page also')
        self.assert_refused(root, 'changed-since', CENSUS, 'c-ff00000003', 'Tommy', f'[[{THOMAS}]]',
                            'in place of the name')
        edit(root, CENSUS, 'informant: Tommy', f'informant: {THOMAS}')
        self.assertEqual(unmerge(root).exit_code, EXIT_CLEAN)

    def test_somebody_no_record_named(self) -> None:
        # Nothing took the kept man's ID, so the note has no lines to list.
        root = build(self.tmp / 'arc')
        third_man(root)
        edit(root, CENSUS, f'  persons: [{THIRD}]', f'  persons: [{NANCY}]')
        path = root / f'people/stubs/hartley__tom_{THIRD}.md'
        path.write_text(path.read_text(encoding='utf-8').replace(
            'living: false\n', 'living: false\nrelationships:\n  - to: '
            f'"[[{NANCY}|Nancy Webb]]"\n    type: child\n'), encoding='utf-8', newline='\n')
        before = tree(root)
        merge(root, THIRD)
        self.assertNotIn('lines:', old_record(root, THIRD).read_text(encoding='utf-8'))
        result = unmerge(root, THIRD)
        self.assertEqual(result.exit_code, EXIT_CLEAN, said(result))
        self.assertEqual(tree(root), before)

    def test_a_note_that_lost_a_line_is_not_followed(self) -> None:
        root, _before = self.merged()
        rel = old_record(root).relative_to(root).as_posix()
        text = (root / rel).read_text(encoding='utf-8')
        at = text.index(f'  - file: {JOHN_RECORD}')
        lost = re.sub(r'    lines:\n      - in: relationships\n.*\n.*\n', '', text[at:], count=1)
        (root / rel).write_text(text[:at] + lost, encoding='utf-8', newline='\n')
        self.assert_refused(root, 'changed-since', JOHN_RECORD)


def one_at_a_time(root: Path) -> Path:
    """Take out the facts and lists that name both men, so that a line added
    above them is no reason to stop (`APlaceThatNamedBoth`)."""
    for rel, start, end in ((CENSUS, '- value: A household of four', '- value: Thos. Hartley and Nancy'),
                            (FAMILY_NOTES, '- value: One man or two', '- value: An ID in the old')):
        text = (root / rel).read_text(encoding='utf-8')
        at = text.index(start)
        (root / rel).write_text(text[:at] + text[text.index(end, at):], encoding='utf-8', newline='\n')
    text = (root / CENSUS).read_text(encoding='utf-8')
    (root / CENSUS).write_text(re.sub(r'  - "\[\[[^|]*p-aaaaaaaaaa\|.*\n', '', text, count=1),
                               encoding='utf-8', newline='\n')
    edit(root, FAMILY_NOTES, '   # not p-aaaaaaaaaa', '')
    return root


def father_and_son(root: Path) -> None:
    """Nancy's husband and her son have one name, and each tie cites its fact."""
    edit(root, NANCY_RECORD, '|Thos. Hartley]]"   # from the 1880 census\n    type: spouse',
         '|Thomas Edward Hartley]]"\n    type: child')


def two_parts(root: Path) -> None:
    """Thomas is the head and Thos. a member, each a bare ID on a line of its own."""
    edit(root, CENSUS, f'    head: {THOS}\n    household_member: [{NANCY}, {THOMAS}]\n',
         f'    head:\n      - {THOMAS}\n    household_member:\n      - {THOS}\n')


TIE = f'  - to: "[[{THOMAS}|Thomas Edward Hartley]]"\n    type: %s\n    claims: ["[[%s]]"]\n'


class APlaceThatNamedBoth(_TempArchive):
    """Where both men were named, the lines of the two read alike once they are
    one, and the note cannot say that a second one was there. So each line has
    to stand where the merge left it, by its number."""

    def made(self, name: str, change) -> tuple[Path, dict[str, bytes]]:
        root = build(self.tmp / name)
        change(root)
        before = tree(root)
        merge(root)
        return root, before

    def test_a_father_and_a_son_untouched(self) -> None:
        root, before = self.made('arc', father_and_son)
        result = unmerge(root)
        self.assertEqual(result.exit_code, EXIT_CLEAN, said(result))
        self.assertEqual(tree(root), before)

    def test_one_of_the_two_ties_deleted(self) -> None:
        for number, tie in enumerate((TIE % ('child', 'c-ff00000002'), TIE % ('spouse', 'c-ff00000001'))):
            with self.subTest(tie=tie):
                root, _before = self.made(f'arc-{number}', father_and_son)
                edit(root, NANCY_RECORD, tie, '')
                text = self.assert_refused(root, 'changed-since', NANCY_RECORD, 'relationships',
                                           'named both')
                self.assertNotIn('take it out', text)

    def test_the_first_tie_deleted_and_the_next_one_in_its_place(self) -> None:
        # The son's tie came first. With it gone the father's stands at its number.
        def son_first(root: Path) -> None:
            father_and_son(root)
            son = TIE.replace(THOMAS, THOS) % ('child', 'c-ff00000002')
            edit(root, NANCY_RECORD, son, '')
            edit(root, NANCY_RECORD, 'relationships:\n', 'relationships:\n' + son)

        def and_a_third(root: Path) -> None:
            son_first(root)
            edit(root, NANCY_RECORD, 'created: 2026-01-01\n',
                 f'  - to: "[[{THOMAS}|Thomas Edward Hartley]]"\n    type: friend\ncreated: 2026-01-01\n')

        for change in (son_first, and_a_third):
            with self.subTest(change=change.__name__):
                root, before = self.made(f'{change.__name__}-untouched', change)
                self.assertEqual(unmerge(root).exit_code, EXIT_CLEAN)
                self.assertEqual(tree(root), before)
                root, _before = self.made(change.__name__, change)
                edit(root, NANCY_RECORD, TIE % ('child', 'c-ff00000002'), '')
                self.assert_refused(root, 'changed-since', NANCY_RECORD, 'relationships')

    def test_one_of_the_two_ties_edited(self) -> None:
        for number, (was, now) in enumerate((
                (TIE % ('child', 'c-ff00000002'), (TIE % ('child', 'c-ff00000002')).replace('Thomas E', 'T. E')),
                (TIE % ('spouse', 'c-ff00000001'), '  # her husband\n' + TIE % ('spouse', 'c-ff00000001')))):
            with self.subTest(now=now):
                root, _before = self.made(f'arc-{number}', father_and_son)
                edit(root, NANCY_RECORD, was, now)
                self.assert_refused(root, 'changed-since', NANCY_RECORD, 'relationships')

    def test_a_line_added_above_is_refused(self) -> None:
        # The number no longer fits, and it is all there is to go by. A fact
        # accepted above, which gains a `reviewed:` line, is the same.
        for number, (rel, was, now, place) in enumerate((
                (NANCY_RECORD, 'name: Nancy Webb\n', 'name: Nancy Webb\nsex: F\n', 'relationships'),
                (CENSUS, '  type: occupation\n', '  type: occupation\n  # the clerk\n', 'c-ff00000005'))):
            with self.subTest(rel=rel):
                root, _before = self.merged(f'arc-{number}')
                edit(root, rel, was, now)
                self.assert_refused(root, 'changed-since', rel, place, 'not where the merge left them')

    def test_a_part_with_its_own_key_is_found_where_it_moved(self) -> None:
        # `head: p-...` can stand only once in a fact, and a name once on a list of people.
        root, before = self.made('arc', lambda root: edit(
            root, CENSUS, '    - "[[p-bbbbbbbbbb|Thos. Hartley]]"      # the head\n    - "[[p-cccccccccc|Nancy '
            'Webb]]"\n    - "[[p-aaaaaaaaaa|Thomas Edward Hartley]]"\n', f'    - {NANCY}\n    - {THOMAS}\n'))
        # Without a line of its own for him in persons:, only `head:` was changed.
        above = ('source_type: census\n', 'source_type: census\ncitation: Page 4\n')
        edit(root, CENSUS, *above)
        result = unmerge(root)
        self.assertEqual(result.exit_code, EXIT_CLEAN, said(result))
        self.assertEqual(tree(root), {**before, CENSUS: before[CENSUS].replace(
            above[0].encode(), above[1].encode())})

    def test_two_parts_with_a_bare_id(self) -> None:
        # No words are there to say which was whose, so this is refused in every state.
        item = f'      - {THOMAS}\n'
        for name, was, now in (
                ('untouched', '', ''), ('member-gone', f'    household_member:\n{item}', ''),
                ('head-gone', f'    head:\n{item}', ''),
                ('edited', f'    household_member:\n{item}', f'    household_member:\n{item[:-1]}  # his son\n')):
            with self.subTest(name=name):
                root, _before = self.made(name, two_parts)
                if was:
                    edit(root, CENSUS, was, now)
                self.assert_refused(root, 'cannot-tell' if name == 'untouched' else 'changed-since',
                                    CENSUS, 'c-ff00000005')

    def test_two_parts_on_lines_of_their_own(self) -> None:
        def change(root: Path) -> None:
            edit(root, CENSUS, f'    head: {THOS}\n    household_member: [{NANCY}, {THOMAS}]\n',
                 f'    head: {THOMAS}\n    household_member: {THOS}\n')
        root, before = self.made('untouched', change)
        self.assertEqual(unmerge(root).exit_code, EXIT_CLEAN)
        self.assertEqual(tree(root), before)
        member = f'    household_member: {THOMAS}\n'
        for name, now in (('gone', ''), ('edited', f'    household_member: [{THOMAS}]\n')):
            root, _before = self.made(name, change)
            edit(root, CENSUS, member, now)
            self.assert_refused(root, 'changed-since', CENSUS, 'c-ff00000005')


class AFactAcceptedSinceTheMerge(_TempArchive):
    """He merged the two, then accepted "Thos. is John's father". The tie the
    tool wrote for it says Thomas. It may not stay his with nothing said."""

    CLAIM = 'c-ff0000000a'

    def father(self, name: str = 'arc', *, obsidian: bool = False) -> tuple[Path, dict[str, bytes]]:
        root = one_at_a_time(build(self.tmp / name, obsidian=obsidian))
        edit(root, FAMILY_NOTES, '- value: Tommy and John were friends\n',
             f'- value: Thos. was the father of John\n  id: {self.CLAIM}\n  type: relationship\n'
             f'  subtype: biological\n  persons: [{THOS}, {JOHN}]\n  roles:\n    parent: {THOS}\n'
             f'    child: {JOHN}\n  status: suggested\n\n- value: Tommy and John were friends\n')
        before = tree(root)
        self.assertEqual(merge(root).data['status'], 'ok')
        return root, before

    def run_fha(self, root: Path, *words: str) -> str:
        with contextlib.redirect_stdout(io.StringIO()) as out, \
                contextlib.redirect_stderr(out):
            fha.main([*words, '--root', str(root)])
        return out.getvalue()

    def ties(self, root: Path, rel: str) -> list[tuple[str, str, tuple[str, ...]]]:
        return [(re.search('p-[0-9a-z]{10}', t['to']).group(), t['type'],
                 tuple(re.search('c-[0-9a-z]{10}', c).group() for c in t.get('claims', ())))
                for t in noted.header(root / rel)['relationships']]

    def test_the_ties_the_tool_wrote_go_with_the_fact(self) -> None:
        for obsidian in (False, True):
            with self.subTest(obsidian=obsidian):
                root, _before = self.father(f'arc-{obsidian}', obsidian=obsidian)
                self.run_fha(root, 'claim', self.CLAIM, '--status', 'accepted')
                self.assertIn((JOHN, 'child', (self.CLAIM,)), self.ties(root, THOMAS_RECORD))
                self.assertIn((THOMAS, 'parent', (self.CLAIM,)), self.ties(root, JOHN_RECORD))
                accepted = tree(root)
                preview = unmerge(root, dry_run=True)
                self.assertEqual(tree(root), accepted)
                result = unmerge(root)
                for each in (preview, result):
                    self.assertEqual((each.exit_code, each.data['check']), (EXIT_CLEAN, []), said(each))
                    self.assertIn(f'The tie between Thomas Edward Hartley and John Reed came from '
                                  f'{self.CLAIM}, which goes back to Thos. Hartley, so it goes with it',
                                  said(each))
                self.assertNotIn(JOHN, [t[0] for t in self.ties(root, THOMAS_RECORD)])
                self.assertEqual([t for t in self.ties(root, JOHN_RECORD) if t[1] == 'parent'],
                                 [(THOS, 'parent', (self.CLAIM,))])
                self.assertIn((JOHN, 'child', (self.CLAIM,)),
                              self.ties(root, f'people/stubs/{STEMS[THOS]}.md'))

    def test_it_ends_as_if_the_fact_was_accepted_without_the_merge(self) -> None:
        for obsidian in (False, True):
            with self.subTest(obsidian=obsidian):
                root, before = self.father(f'arc-{obsidian}', obsidian=obsidian)
                self.run_fha(root, 'claim', self.CLAIM, '--status', 'accepted')
                self.assertEqual(unmerge(root).exit_code, EXIT_CLEAN)
                other = self.tmp / f'never-merged-{obsidian}'
                for rel, data in before.items():
                    (other / rel).parent.mkdir(parents=True, exist_ok=True)
                    (other / rel).write_bytes(data)
                self.run_fha(other, 'claim', self.CLAIM, '--status', 'accepted')
                self.assertEqual({k: v for k, v in tree(root).items() if k in before},
                                 {k: v for k, v in tree(other).items() if k in before})

    def test_a_record_the_merge_never_touched(self) -> None:
        # Nothing on Nancy's sister names either man before the fact is accepted.
        root, _before = self.father()
        rel = f'people/stubs/hartley__tom_{THIRD}.md'
        third = root / rel
        self.assertEqual(unmerge(root).exit_code, EXIT_CLEAN)
        third_man(root, 'Ida Hartley')
        third.write_text(third.read_text(encoding='utf-8').replace(
            'living: false\n', 'living: false\nrelationships: []\n'), encoding='utf-8', newline='\n')
        text = (root / FAMILY_NOTES).read_text(encoding='utf-8')
        at = text.index('- value: Thos. was the father')
        end = text.index('- value: Tommy and John')
        (root / FAMILY_NOTES).write_text(text[:at] + text[at:end].replace(JOHN, THIRD) + text[end:],
                                         encoding='utf-8', newline='\n')
        merge(root)
        self.assertNotIn(rel, [e['file'] for e in noted.header(old_record(root))['merge_moved']])
        self.run_fha(root, 'claim', self.CLAIM, '--status', 'accepted')
        result = unmerge(root)
        self.assertEqual(result.exit_code, EXIT_CLEAN, said(result))
        self.assertEqual(self.ties(root, rel), [(THOS, 'parent', (self.CLAIM,))])
        self.assertIn(str(third), result.changed)

    def test_a_tie_with_his_own_hand_in_it_stays_and_is_named(self) -> None:
        for number, (rel, was, now) in enumerate((
                (JOHN_RECORD, 'type: parent\n', 'type: parent\n    note: so Ida said\n'),
                (THOMAS_RECORD, 'type: child\n', 'type: child   # his eldest\n'))):
            with self.subTest(rel=rel):
                root, _before = self.father(f'arc-{number}')
                self.run_fha(root, 'claim', self.CLAIM, '--status', 'accepted')
                edit(root, rel, was, now)
                result = unmerge(root)
                self.assertEqual(result.exit_code, EXIT_WARNINGS, said(result))
                self.assertIn('Please check: the tie between Thomas Edward Hartley and John Reed',
                              said(result))
                self.assertIn(f'person relate {THOMAS} --remove {JOHN}', said(result))
                self.assertIn(now, (root / rel).read_text(encoding='utf-8'))
                # The command it names does what it says.
                self.run_fha(root, 'person', 'relate', THOMAS, '--remove', JOHN)
                self.run_fha(root, 'lint', '--fix-applied')
                self.assertNotIn(JOHN, [t[0] for t in self.ties(root, THOMAS_RECORD)])
                self.assertEqual([t for t in self.ties(root, JOHN_RECORD) if t[1] == 'parent'],
                                 [(THOS, 'parent', (self.CLAIM,))])

    def test_a_tie_he_typed_on_a_fact_that_goes_back_is_named(self) -> None:
        root, _before = self.father()
        edit(root, JOHN_RECORD, 'created: 2026-01-01\n', f'  - to: {THOMAS}\n    type: sibling\n'
             f'    claims: [{self.CLAIM}]\ncreated: 2026-01-01\n')
        result = unmerge(root)
        self.assertEqual(result.exit_code, EXIT_WARNINGS, said(result))
        self.assertIn(f'(sibling in {JOHN_RECORD}) rests on {self.CLAIM}', said(result))
        self.assertIn((THOMAS, 'sibling', (self.CLAIM,)), self.ties(root, JOHN_RECORD))

    def test_a_tie_of_the_kept_man_that_gained_the_fact_is_named(self) -> None:
        # Thomas was married to Nancy already. A new fact about Thos. and her joined that tie.
        root = build(self.tmp / 'arc')
        edit(root, NANCY_RECORD, f'  - to: "[[{THOS}|Thos. Hartley]]"   # from the 1880 census\n'
             '    type: spouse\n    claims: ["[[c-ff00000002]]"]\n', '')
        path = root / f'people/stubs/{STEMS[THOS]}.md'
        text = path.read_text(encoding='utf-8')
        path.write_text(re.sub(r'  - to: "\[\[p-c.*\n.*\n.*\n\n', '', text), encoding='utf-8', newline='\n')
        edit(root, CENSUS, '    spouse: [p-bbbbbbbbbb, p-cccccccccc]\n  status: accepted',
             '    spouse: [p-bbbbbbbbbb, p-cccccccccc]\n  status: suggested')
        merge(root)
        self.run_fha(root, 'claim', 'c-ff00000002', '--status', 'accepted')
        self.assertIn((THOMAS, 'spouse', ('c-ff00000001', 'c-ff00000002')), self.ties(root, NANCY_RECORD))
        result = unmerge(root)
        self.assertEqual(result.exit_code, EXIT_WARNINGS, said(result))
        self.assertIn('cites c-ff00000002, which goes back to Thos. Hartley, beside other facts',
                      said(result))


class WhatWasWrittenSince(_TempArchive):
    """Weeks of work on the kept man, and only he knows whose each fact is."""

    FACT, OTHER, LETTER = 'c-ff0000000a', 'c-ff0000000b', 's-kkkkkkkkkk'
    LETTER_FILE = 'sources/letters/a-letter_s-kkkkkkkkkk.md'

    def worked(self, name: str = 'arc', *, crlf: bool = False, obsidian: bool = False,
               ) -> tuple[Path, dict[str, bytes]]:
        """Merged, then a new fact in the census and a new letter with two."""
        root = build(self.tmp / name, obsidian=obsidian)
        before = tree(root)
        self.assertEqual(merge(root).data['status'], 'ok')
        today = noted.header(old_record(root))['merged_date']
        self.him = f'"[[{STEMS[THOMAS] if obsidian else THOMAS}|Thomas Edward Hartley]]"'
        edit(root, CENSUS, '```\n\n## Notes\n',
             f'\n- value: Thomas kept bees\n  id: {self.FACT}\n  type: note\n  persons: [{self.him}]\n'
             f'  status: accepted\n  reviewed: {today}\n```\n\n## Notes\n')
        letter = root / self.LETTER_FILE
        letter.parent.mkdir(parents=True)
        letter.write_text(
            f'---\nid: {self.LETTER}\naliases: [{self.LETTER}]\ntitle: A letter\nsource_type: letter\n'
            f'people: [{self.him}]\ncreated: {today}\n---\n\n## Claims\n```yaml\n'
            f'- value: Thomas sold a cow\n  id: {self.OTHER}\n  type: event\n  persons:\n    - {THOMAS}\n'
            f'  roles:\n    seller: {THOMAS}\n  status: suggested\n'
            f'- value: Nancy was ill\n  id: c-ff0000000d\n  type: note\n  persons: [{NANCY}]\n'
            '  status: suggested\n```\n', encoding='utf-8', newline='\n')
        if crlf:
            for path in root.rglob('*.md'):
                path.write_bytes(path.read_bytes().replace(b'\n', b'\r\n'))
        return root, before

    def test_it_is_listed_and_stays_with_the_kept_man(self) -> None:
        root, _before = self.worked()
        letter = (root / self.LETTER_FILE).read_bytes()
        for dry_run in (True, False):
            result = unmerge(root, dry_run=dry_run)
            self.assertEqual(result.exit_code, EXIT_CLEAN, said(result))
            self.assertEqual({x['id']: x['to'] for x in result.data['since']},
                             {self.FACT: THOMAS, self.LETTER: THOMAS, self.OTHER: THOMAS})
            self.assertRegex(said(result), f'{self.FACT} "Thomas kept bees", in {CENSUS}, reviewed .*: stays with '
                                           'Thomas Edward Hartley')
            self.assertIn(f'{self.OTHER} "Thomas sold a cow": stays with Thomas', said(result))
            self.assertEqual('--give' in said(result), dry_run)
            self.assertNotIn('c-ff0000000d', said(result))
        self.assertEqual((root / self.LETTER_FILE).read_bytes(), letter)

    def test_an_untouched_merge_lists_nothing(self) -> None:
        root, _before = self.merged()
        result = unmerge(root)
        self.assertEqual(result.data['since'], [])
        self.assertNotIn('Only you know', said(result))

    def test_a_fact_with_no_date_is_listed_as_maybe_older(self) -> None:
        root = build(self.tmp / 'arc')
        edit(root, FAMILY_NOTES, '  status: accepted\n  reviewed: 2026-01-03\n\n- value: Tommy',
             '  status: suggested\n\n- value: Tommy')
        merge(root)
        result = unmerge(root)
        self.assertEqual(result.exit_code, EXIT_CLEAN, said(result))
        self.assertIn('c-ff00000001 "Thomas and Nancy were married", in ' + FAMILY_NOTES
                      + ', with no date, so it may be older than the merge', said(result))

    def test_a_fact_he_gives_goes_and_nothing_else_does(self) -> None:
        for crlf, obsidian in itertools.product((False, True), repeat=2):
            with self.subTest(crlf=crlf, obsidian=obsidian):
                form = {'crlf': crlf, 'obsidian': obsidian}
                plain, _before = self.worked(f'plain-{crlf}-{obsidian}', **form)
                unmerge(plain)
                root, _before = self.worked(f'arc-{crlf}-{obsidian}', **form)
                merged = tree(root)
                gives = [f'{self.FACT}:{THOS}']
                self.assertEqual(unmerge(root, gives=gives, dry_run=True).data['status'], 'ok')
                self.assertEqual(tree(root), merged)
                result = unmerge(root, gives=gives)
                self.assertEqual(result.exit_code, EXIT_CLEAN, said(result))
                self.assertIn('goes to Thos. Hartley', said(result))
                want = tree(plain)
                his = f'"[[{STEMS[THOS] if obsidian else THOS}|Thos. Hartley]]"'
                at = want[CENSUS].index(b'- value: Thomas kept bees')
                want[CENSUS] = want[CENSUS][:at] + want[CENSUS][at:].replace(
                    f'persons: [{self.him}]'.encode(), f'persons: [{his}]'.encode())
                self.assertEqual(tree(root), want)

    def test_a_record_he_gives_goes_whole(self) -> None:
        for shape in ('{}:{}', '{}={}'):
            with self.subTest(shape=shape):
                root, _before = self.worked(f'arc{len(shape)}{shape[2] == "="}')
                result = unmerge(root, gives=[shape.format(self.LETTER, THOS)])
                self.assertEqual(result.exit_code, EXIT_CLEAN, said(result))
                letter = (root / self.LETTER_FILE).read_text(encoding='utf-8')
                self.assertNotIn(THOMAS, letter)
                self.assertIn(f'people: ["[[{THOS}|Thos. Hartley]]"]', letter)
                self.assertIn(f'    seller: {THOS}\n', letter)
                self.assertIn(f'persons: ["[[{THOMAS}|', (root / CENSUS).read_text(encoding='utf-8'))

    def test_a_record_given_but_for_one_fact_keeps_both_people(self) -> None:
        root, _before = self.worked()
        edit(root, self.LETTER_FILE, '- value: Nancy was ill',
             f'- value: Thomas wrote it\n  id: c-ff0000000e\n  type: note\n  persons: [{THOMAS}]\n'
             '  status: suggested\n- value: Nancy was ill')
        result = unmerge(root, gives=[f'{self.LETTER}:{THOS}', f'c-ff0000000e:{THOMAS}'])
        self.assertEqual(result.exit_code, EXIT_CLEAN, said(result))
        letter = (root / self.LETTER_FILE).read_text(encoding='utf-8')
        self.assertIn(f'  id: c-ff0000000e\n  type: note\n  persons: [{THOMAS}]', letter)
        self.assertIn(f'    seller: {THOS}\n', letter)
        self.assertIn(f'people: ["[[{THOMAS}|', letter)
        self.assertIn(f'fha source set {self.LETTER} --add-person {THOS}', said(result))

    def test_a_fact_he_changed_goes_whole_with_give(self) -> None:
        root, before = self.merged()
        edit(root, CENSUS, f'    spouse: [{THOMAS}, {NANCY}]', f'    spouse: [{THOMAS}]')
        preview = unmerge(root, dry_run=True)
        self.assertIn(f'add --give c-ff00000002:{THOS} to this command', said(preview))
        result = unmerge(root, gives=[f'c-ff00000002:{THOS}'])
        self.assertEqual((result.data['status'], result.exit_code), ('ok', EXIT_WARNINGS), said(result))
        self.assertIn('It goes to Thos. Hartley', said(result))
        want = before[CENSUS].decode().replace(f'    spouse: [{THOS}, {NANCY}]', f'    spouse: [{THOS}]')
        self.assertEqual(tree(root), {**before, CENSUS: want.encode()})

    def test_the_ties_of_a_given_fact_go_along(self) -> None:
        root, _before = self.merged()
        edit(root, FAMILY_NOTES, '- value: Tommy and John were friends\n',
             f'- value: Thomas was the father of John\n  id: {self.FACT}\n  type: relationship\n'
             f'  subtype: biological\n  persons: [{THOMAS}, {JOHN}]\n  roles:\n    parent: {THOMAS}\n'
             f'    child: {JOHN}\n  status: suggested\n\n- value: Tommy and John were friends\n')
        # Under the facts that named both people, so their lines are where the merge left them.
        text = (root / FAMILY_NOTES).read_text(encoding='utf-8')
        at, end = text.index('- value: Thomas was the father'), text.index('- value: Tommy and John')
        text = text[:at] + text[end:].replace('```\n', '\n' + text[at:end].rstrip('\n') + '\n```\n')
        (root / FAMILY_NOTES).write_text(text, encoding='utf-8', newline='\n')
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            fha.main(['claim', self.FACT, '--status', 'accepted', '--root', str(root)])
        result = unmerge(root, gives=[f'{self.FACT}:{THOS}'])
        self.assertEqual(result.data['status'], 'ok', said(result))
        self.assertIn(f'came from {self.FACT}, which goes to Thos. Hartley, so it goes with it', said(result))
        ties = {rel: [(re.search('p-[0-9a-z]{10}', t['to']).group(), t['type'])
                      for t in noted.header(root / rel)['relationships']]
                for rel in (THOMAS_RECORD, JOHN_RECORD, f'people/stubs/{STEMS[THOS]}.md')}
        self.assertNotIn(JOHN, [p for p, _t in ties[THOMAS_RECORD]])
        self.assertIn((THOS, 'parent'), ties[JOHN_RECORD])
        self.assertIn((JOHN, 'child'), ties[f'people/stubs/{STEMS[THOS]}.md'])

    def test_a_give_that_cannot_be_followed_writes_nothing(self) -> None:
        root, _before = self.worked()
        merged = tree(root)
        for status, gives, words in (
                ('invalid-give', [self.FACT], 'a colon'),
                ('invalid-give', [f'{JOHN}:{THOS}'], 'a colon'),
                ('invalid-give', [f'{self.FACT}:{JOHN}'], 'neither of the two'),
                ('invalid-give', [f'{self.FACT}:{THOS}', f'{self.FACT}:{THOMAS}'], 'both people'),
                ('not-found', [f'c-ff00000099:{THOS}'], 'fha find c-ff00000099'),
                ('not-found', [f'c-ff0000000d:{THOS}'], 'no fact with that ID names'),
                ('names-both', [f'c-ff00000005:{THOS}'], '--persons'),
                ('not-theirs', [f'c-ff00000003:{THOMAS}'], 'goes back')):
            for dry_run in (True, False):
                with self.subTest(gives=gives, dry_run=dry_run):
                    result = unmerge(root, gives=gives, dry_run=dry_run)
                    self.assertEqual((result.data['status'], result.exit_code), (status, EXIT_FAILURE),
                                     said(result))
                    self.assertIn(words, said(result))
                    self.assertIn('Nothing was written', said(result))
                    self.assertEqual(tree(root), merged)

    def test_a_failure_part_way_puts_the_given_record_back_too(self) -> None:
        root, _before = self.worked()
        merged = tree(root)
        real = confirm.write_text_exact_atomic
        given = [f'{self.LETTER}:{THOS}']
        files = len(unmerge(root, gives=given, dry_run=True).data['restored'])
        for n in range(files):
            calls = itertools.count()

            def flaky(path, text):
                if next(calls) == n:
                    raise OSError('the disk is full')
                real(path, text)

            with self.subTest(n=n), mock.patch.object(confirm, 'write_text_exact_atomic', flaky):
                self.assertEqual(unmerge(root, gives=given).exit_code, EXIT_FAILURE)
            self.assertEqual(tree(root), merged)

    def test_a_merge_from_before_the_note_had_lines(self) -> None:
        root = build(self.tmp / 'arc')
        with noted.older_note():
            merge(root)
        edit(root, FAMILY_NOTES, '  status: superseded\n```', f'  status: superseded\n- value: Thomas kept bees\n'
             f'  id: {self.FACT}\n  type: note\n  persons: [{THOMAS}]\n  status: suggested\n```')
        self.assertIn(self.FACT, [x['id'] for x in unmerge(root, dry_run=True).data['since']])
        result = unmerge(root, gives=[f'{self.FACT}:{THOS}'])
        self.assertEqual(result.data['status'], 'ok', said(result))
        self.assertIn(f'id: {self.FACT}\n  type: note\n  persons: [{THOS}]',
                      (root / FAMILY_NOTES).read_text(encoding='utf-8'))

    def test_a_later_merge_still_comes_first(self) -> None:
        root = build(self.tmp / 'arc')
        third_man(root)
        merge(root)
        edit(root, CENSUS, f'    spouse: [{THOMAS}, {NANCY}]', f'    spouse: [{THOMAS}]')
        record = old_record(root)
        record.write_text(re.sub(r'(?m)^merged_date: .*$', 'merged_date: 2026-02-01',
                                 record.read_text(encoding='utf-8')), encoding='utf-8', newline='\n')
        merge(root, THIRD)
        self.assert_refused(root, 'later-merge', f'fha confirm unmerge {THIRD}')

    def two_the_same_day(self, name: str) -> Path:
        root = build(self.tmp / name)
        third_man(root)
        merge(root)
        merge(root, THIRD)
        return root

    def test_a_second_merge_of_the_same_day_is_not_taken_for_his_edit(self) -> None:
        # Whose line he changed decides which of the two is refused.
        for name, rel, was, now, stopped, other in (
                ('first', CENSUS, f'    spouse: [{THOMAS}, {NANCY}]', f'    spouse: [{THOMAS}]', THOS, THIRD),
                ('second', CENSUS, f'  persons: [{THOMAS}]\n  status: suggested',
                 f'  persons: [{THOMAS}]   # so he said\n  status: suggested', THIRD, THOS),
                ('kept', THOMAS_RECORD, 'type: friend\n', 'type: neighbor\n', THOS, THIRD)):
            with self.subTest(name=name):
                root = self.two_the_same_day(name)
                edit(root, rel, was, now)
                text = self.assert_refused(
                    root, 'changed-since', rel, 'Before the merge: ', 'As the merge left it: ', 'Now: ',
                    'Another merge was made the same day', other, 'do not say which merge came last', old=stopped)
                self.assertNotIn('after this merge', text)
                edit(root, rel, now, was)                      # his change taken back
                for old in (THIRD, THOS):
                    self.assertEqual(unmerge(root, old).data['status'], 'ok')

    def test_three_merges_of_one_day_and_a_nickname(self) -> None:
        # The auditor's case: Thos., then Tom, then Ed, each with names of his own.
        ed = 'p-mmmmmmmmmm'

        def three(name: str) -> Path:
            root = build(self.tmp / name)
            third_man(root)
            (root / f'people/stubs/hartley__ed_{ed}.md').write_text(
                f'---\nid: {ed}\naliases: [{ed}, Ed Hartley]\nname: Ed Hartley\nliving: false\n'
                'created: 2026-01-01\ntier: stub\n---\n\n# Ed Hartley\n', encoding='utf-8', newline='\n')
            for old in (THOS, THIRD, ed):
                self.assertEqual(merge(root, old).data['status'], 'ok')
            return root

        root = three('nickname')
        edit(root, THOMAS_RECORD, 'name_variants: [', 'name_variants: [Tucker, ')
        for old in (THOS, THIRD, ed):
            with self.subTest(old=old):
                text = self.assert_refused(root, 'changed-since', f'{THOMAS_RECORD}: in name_variants',
                                           'Now: name_variants: [Tucker, ', 'Other merges were made the same day',
                                           *({THOS, THIRD, ed} - {old}), old=old)
                self.assertNotIn('after this merge', text)
        root = three('clean')
        for old in (ed, THIRD, THOS):
            result = unmerge(root, old)
            self.assertEqual((result.data['status'], result.exit_code), ('ok', EXIT_CLEAN), said(result))

    def older_fact(self) -> Path:
        """Thomas has a fact of his own in the census, from before the merge. The
        list of people names both men, and no fact there does."""
        root = build(self.tmp / 'arc')
        text = (root / CENSUS).read_text(encoding='utf-8')
        at, end = text.index('- value: A household of four'), text.index('- value: Thos. Hartley and Nancy')
        (root / CENSUS).write_text(text[:at] + text[end:], encoding='utf-8', newline='\n')
        edit(root, CENSUS, '```\n\n## Notes\n', f'\n- value: Thomas was a cooper\n  id: c-ff000000dd\n'
             f'  type: occupation\n  persons: [{THOMAS}]\n  status: accepted\n  reviewed: 2026-01-03\n'
             '```\n\n## Notes\n')
        merge(root)
        edit(root, CENSUS, '  reviewed: 2026-01-03\n```\n\n## Notes\n', '  reviewed: 2026-01-03\n\n'
             f'- value: Thomas kept bees\n  id: {self.FACT}\n  type: note\n  persons: [{THOMAS}]\n'
             '  status: suggested\n```\n\n## Notes\n')
        return root

    def test_a_given_record_leaves_the_kept_mans_older_facts(self) -> None:
        root = self.older_fact()
        for dry_run in (True, False):
            result = unmerge(root, gives=[f's-eeeeeeeeee:{THOS}'], dry_run=dry_run)
            self.assertEqual(result.data['status'], 'ok', said(result))
            self.assertRegex(said(result), f'{self.FACT} .*: goes to Thos. Hartley')
            self.assertIn(f'goes to {THOS} without c-ff000000dd, reviewed before the merge', said(result))
            self.assertNotIn('c-ff000000dd', [x['id'] for x in result.data['since']])
        text = (root / CENSUS).read_text(encoding='utf-8')
        self.assertIn(f'id: c-ff000000dd\n  type: occupation\n  persons: [{THOMAS}]', text)
        self.assertIn(f'id: {self.FACT}\n  type: note\n  persons: [{THOS}]', text)
        self.assertIn(f'  - "[[{THOMAS}|Thomas Edward Hartley]]"\n', text.split('## Claims')[0])

    def test_an_older_fact_moves_with_a_give_of_its_own_and_is_named(self) -> None:
        root = self.older_fact()
        result = unmerge(root, gives=[f's-eeeeeeeeee:{THOS}', f'c-ff000000dd:{THOS}'])
        self.assertEqual(result.data['status'], 'ok', said(result))
        self.assertRegex(said(result), 'c-ff000000dd .*before the merge: goes to Thos. Hartley')
        self.assertEqual({x['id']: x['to'] for x in result.data['since']},
                         {'s-eeeeeeeeee': THOS, self.FACT: THOS, 'c-ff000000dd': THOS})
        # The list named both men before the merge, so Thomas stays on it.
        self.assertIn(f'  - "[[{THOMAS}|Thomas Edward Hartley]]"\n',
                      (root / CENSUS).read_text(encoding='utf-8').split('## Claims')[0])

    def test_many_facts_with_no_date_are_counted(self) -> None:
        root = build(self.tmp / 'arc')
        facts = ''.join(f'\n- value: Fact {n}\n  id: c-ee000000{n:02}\n  type: note\n  persons: [{THOMAS}]\n'
                        '  status: suggested\n' for n in range(60))
        edit(root, CENSUS, '```\n\n## Notes\n', facts + '```\n\n## Notes\n')
        merge(root)
        preview = unmerge(root, dry_run=True)
        self.assertEqual(said(preview).count('with no date, so'), 20)
        self.assertIn('and 40 more with no date', said(preview))
        self.assertEqual(len(preview.data['since']), 60)
        self.assertEqual(said(unmerge(root, dry_run=True, list_parts=True)).count('with no date, so'), 60)
        result = unmerge(root, gives=[f'c-ee00000059:{THOS}'])       # one that moves is always named
        self.assertIn('c-ee00000059 "Fact 59"', said(result))

    def test_from_the_command_line(self) -> None:
        root, _before = self.worked()
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = confirm._standalone_main(['unmerge', THOS, '--root', str(root), '--give',
                                             f'{self.FACT}:{THOS}', '--give', f'{self.LETTER}:{THOS}'])
        self.assertEqual(code, EXIT_CLEAN, out.getvalue())
        self.assertNotIn(THOMAS, (root / self.LETTER_FILE).read_text(encoding='utf-8'))


class NothingIsLeftHalfDone(_TempArchive):

    def test_the_preview_writes_nothing(self) -> None:
        root, _before = self.merged()
        after = tree(root)
        result = unmerge(root, dry_run=True)
        self.assert_apart(result)
        self.assertEqual(tree(root), after)
        self.assertEqual(result.changed, [])
        self.assertIn(f'[dry-run] Would take the merge of {THOS} into {THOMAS} apart', said(result))
        self.assertIn('-    head: p-aaaaaaaaaa\n+    head: p-bbbbbbbbbb', said(result))
        self.assertIn(f'-> {STEMS[THOS]}.md', said(result))

    def test_a_failure_part_way_puts_every_file_back(self) -> None:
        root, _before = self.merged(crlf=True)
        after = tree(root)
        real = confirm.write_text_exact_atomic
        files = len(noted.header(old_record(root))['merge_moved'])
        for error in (OSError('the disk is full'), KeyboardInterrupt()):
            for n in range(files):
                calls = itertools.count()

                def flaky(path, text):
                    if next(calls) == n:
                        raise error
                    real(path, text)

                with self.subTest(n=n, error=error), \
                        mock.patch.object(confirm, 'write_text_exact_atomic', flaky), \
                        contextlib.redirect_stderr(io.StringIO()) as err:
                    if isinstance(error, OSError):
                        result = unmerge(root)
                        self.assertEqual(result.exit_code, EXIT_FAILURE)
                        self.assertEqual(result.changed, [])
                        self.assertIn('put back', said(result))
                    else:
                        with self.assertRaises(KeyboardInterrupt):
                            unmerge(root)
                        self.assertIn('nothing changed', err.getvalue())
                self.assertEqual(tree(root), after)

    def test_a_rename_that_fails_puts_every_file_back(self) -> None:
        root, _before = self.merged()
        after = tree(root)
        with mock.patch.object(Path, 'rename', side_effect=OSError('locked')):
            result = unmerge(root)
        self.assertEqual(result.exit_code, EXIT_FAILURE)
        self.assertEqual(tree(root), after)

    def test_a_file_that_cannot_be_put_back_is_named(self) -> None:
        root, _before = self.merged()
        real, calls = confirm.write_text_exact_atomic, itertools.count()

        def flaky(path, text):
            if next(calls) >= 1:
                raise OSError('held open')
            real(path, text)

        with mock.patch.object(confirm, 'write_text_exact_atomic', flaky):
            result = unmerge(root)
        self.assertEqual(result.exit_code, EXIT_FAILURE)
        self.assertRegex(said(result), re.compile(r'could not finish.*\.md.*fha undo', re.S))


class TheCommand(_TempArchive):

    def test_from_the_command_line(self) -> None:
        root, before = self.merged()
        for extra, want in ((['--dry-run'], tree(root)), ([], before)):
            with contextlib.redirect_stdout(io.StringIO()) as out:
                code = confirm._standalone_main(['unmerge', THOS, '--root', str(root), *extra])
            self.assertEqual(code, EXIT_CLEAN, out.getvalue())
            self.assertEqual(tree(root), want)

    def test_after_the_refresh_that_follows_a_merge(self) -> None:
        # The refresh rewrites the summary and sources on the kept record and
        # his family's. Those are not his words, so they stand in no way.
        old, into = 'p-cd795c61e0', 'p-de957bcda1'
        root = self.tmp / 'example'
        shutil.copytree(noted.EXAMPLE, root, ignore=shutil.ignore_patterns(
            '.cache', 'generated', 'documents', 'photos'))

        def run(*words: str) -> int:
            with contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                return fha.main([*words, '--root', str(root)])

        def written() -> dict[str, bytes]:      # without the day a list was made
            return {rel: re.sub(rb' on \d{4}-\d\d-\d\d -->', b' -->', data)
                    for rel, data in tree(root).items()}

        run('index')
        run('views', 'refresh')
        before = written()
        run('confirm', 'merge', old, '--into', into, '--reason', 'one woman')
        run('views', 'refresh', '--around', into)
        self.assertNotEqual(written(), before)
        self.assertIn(run('confirm', 'unmerge', old), (EXIT_CLEAN, EXIT_WARNINGS))
        run('views', 'refresh', '--around', into, old)
        self.assertEqual(written(), before)

    def test_merging_him_elsewhere_names_the_command(self) -> None:
        root, _before = self.merged()
        self.assertIn(f'fha confirm unmerge {THOS}', said(merge(root, THOS, JOHN)))


if __name__ == '__main__':
    unittest.main()
