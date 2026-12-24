"""
test_record_verbs.py - the small verbs that write one line of a record, so no
skill hand-edits record files (issue #746, 5e-3a; issue #743).

  fha person tag         the labels under a name (`tags:`)
  fha person restrict    keep a person out of what is shared (`restricted:`)
  fha source restrict    the same for a source
  fha source set-title   a source's `title:`
  fha places set --kind  a place's `kind:`
  fha photoindex untag-person   take a wrong p-id keyword off a photo

Every verb changes only its own line: the rest of the header and the whole
body must come out byte for byte. Fixtures only: temp trees, never a real
archive. Run: py -3.14 -m pytest tests/test_record_verbs.py -q -n 1
"""

import builtins
import contextlib
import io
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import fha
import person
import photoindex
import places
import source
import xref
from keyword_fixture_files import EXIFTOOL, read_fields, write_fixture
from _lib import OriginalBackup, EXIT_CLEAN, EXIT_FAILURE, EXIT_WARNINGS, parse_frontmatter_strict

THOMAS = 'p-aaaaaaaaaa'
ROSE = 'p-bbbbbbbbbb'
SID = 's-2b3c4d5e6f'
DNA_SID = 's-3c4d5e6f7g'
LID = 'l-7c1a9f4e22'

BODY = (
    '\n'
    '# Thomas Hartley\n'
    '\n'
    '## Biography\n'
    'Uncited context prose, with a tags: line of its own that is not a field.\n'
)


def _person(pid, name, extra='', *, nl='\n'):
    head = (
        '---\n'
        f'id: {pid}\n'
        f'aliases: [{pid}, {name}]\n'
        f'name: {name}\n'
        'sex: M\n'
        'living: false\n'
        f'{extra}'
        'created: 2026-01-01\n'
        'tier: curated\n'
        '---\n')
    return (head + BODY).replace('\n', nl)


SOURCE = (
    '---\n'
    f'id: {SID}\n'
    f'aliases: [{SID}]\n'
    'title: 1880 census, Fairview   # the clerk wrote it\n'
    'source_type: census\n'
    'source_date: 1880\n'
    'people: [p-aaaaaaaaaa]\n'
    'created: 2026-01-01\n'
    '---\n'
    '\n'
    '## Notes\n'
    'Found at the library.\n')

DNA_SOURCE = (
    '---\n'
    f'id: {DNA_SID}\n'
    f'aliases: [{DNA_SID}]\n'
    'title: Cousin match\n'
    'source_type: dna\n'
    'restricted: true\n'
    'created: 2026-01-01\n'
    '---\n'
    '\n'
    '## Notes\n')

PLACES = (
    '# registry\n'
    '- id: l-7c1a9f4e22\n'
    '  name: Fairview\n'
    '  hierarchy: Fairview, Breton County, Kansas, USA   # modern\n'
    '  coords: [39.8, -95.6]\n'
    '- id: l-8d2b0a5f33\n'
    '  name: Fairview Cemetery\n'
    '  kind: town\n'
    '  hierarchy: Fairview Cemetery, Fairview, Kansas, USA\n')


def _mk(tmp: Path, *, thomas_extra='', nl='\n') -> Path:
    root = tmp / 'arc'
    (root / 'people' / 'stubs').mkdir(parents=True)
    (root / 'sources' / 'census').mkdir(parents=True)
    (root / 'places').mkdir()
    (root / 'fha.yaml').write_text('root_person: p-aaaaaaaaaa\n', encoding='utf-8')
    (root / 'people' / f'hartley__thomas_{THOMAS}.md').write_bytes(
        _person(THOMAS, 'Thomas Hartley', thomas_extra, nl=nl).encode('utf-8'))
    (root / 'people' / f'hartley__rose_{ROSE}.md').write_bytes(
        _person(ROSE, 'Rose Hartley', 'tags: [Railroad worker, Freemason]\n').encode('utf-8'))
    (root / 'sources' / 'census' / f'1880-census_{SID}.md').write_bytes(SOURCE.encode('utf-8'))
    (root / 'sources' / 'census' / f'cousin-match_{DNA_SID}.md').write_bytes(DNA_SOURCE.encode('utf-8'))
    (root / 'places' / 'places.yaml').write_bytes(PLACES.encode('utf-8'))
    return root


def _changed_lines(before: str, after: str):
    b, a = before.split('\n'), after.split('\n')
    return [(x, y) for x, y in zip(b, a) if x != y], len(b) - len(a)


class _Base(unittest.TestCase):
    extra = ''

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = _mk(Path(self._tmp.name), thomas_extra=self.extra)
        self.thomas = self.root / 'people' / f'hartley__thomas_{THOMAS}.md'
        self.rose = self.root / 'people' / f'hartley__rose_{ROSE}.md'
        self.src = self.root / 'sources' / 'census' / f'1880-census_{SID}.md'
        self.dna = self.root / 'sources' / 'census' / f'cousin-match_{DNA_SID}.md'

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def text(self, path: Path) -> str:
        return path.read_bytes().decode('utf-8')

    def said(self, result) -> str:
        return '\n'.join(m.text for m in result.messages)


# ── person tag ───────────────────────────────────────────────────────────────

class PersonTagTests(_Base):
    extra = 'tags: [Railroad worker]   # the owner\'s labels\n'

    def test_add_appends_one_tag_and_changes_only_that_line(self) -> None:
        before = self.text(self.thomas)
        result = person.run_person_tags(self.root, THOMAS, add=['Freemason'])
        self.assertEqual(result.exit_code, EXIT_CLEAN, self.said(result))
        self.assertEqual(result.data['status'], 'ok')
        self.assertEqual(result.data['added'], ['Freemason'])
        after = self.text(self.thomas)
        self.assertEqual(_changed_lines(before, after),
                         ([("tags: [Railroad worker]   # the owner's labels",
                            "tags: [Railroad worker, Freemason]   # the owner's labels")], 0))
        self.assertEqual(result.changed, [str(self.thomas)])

    def test_undo_command_is_printed_and_reverses_it(self) -> None:
        before = self.text(self.thomas)
        result = person.run_person_tags(self.root, THOMAS, add=['Freemason', 'Mayor'])
        undo = [m.text for m in result.messages if m.text.startswith('To undo:')]
        self.assertEqual(len(undo), 1)
        self.assertIn(f'person tag {THOMAS} --remove Freemason --remove Mayor', undo[0])
        person.run_person_tags(self.root, THOMAS, remove=['Freemason', 'Mayor'])
        self.assertEqual(self.text(self.thomas), before)

    def test_text_that_needs_quoting_is_quoted_so_the_line_still_parses(self) -> None:
        result = person.run_person_tags(self.root, THOMAS,
                                        add=['Mayor, Fairview', 'Postmaster: Fairview', 'Lot #4'])
        self.assertEqual(result.exit_code, EXIT_CLEAN, self.said(result))
        meta = parse_frontmatter_strict(self.text(self.thomas))
        self.assertEqual(meta['tags'], ['Railroad worker', 'Mayor, Fairview',
                                        'Postmaster: Fairview', 'Lot #4'])

    def test_a_spelling_the_archive_already_uses_wins(self) -> None:
        # Rose carries "Freemason"; typed any other way it joins that page.
        result = person.run_person_tags(self.root, THOMAS, add=['freemason'])
        self.assertEqual(result.data['added'], ['Freemason'])
        self.assertIn('"Freemason"', self.said(result))
        hyphen = person.run_person_tags(self.root, THOMAS, add=['railroad-worker'])
        self.assertEqual(hyphen.data['status'], 'already')
        self.assertIn('already carries "Railroad worker"', self.said(hyphen))

    def test_a_new_tag_close_to_one_in_use_is_written_and_flagged(self) -> None:
        result = person.run_person_tags(self.root, THOMAS, add=['Freemasons'])
        self.assertEqual(result.exit_code, EXIT_CLEAN)
        self.assertEqual(result.data['added'], ['Freemasons'])
        warnings = [m.text for m in result.messages if m.level == 'warning']
        self.assertEqual(len(warnings), 1)
        self.assertIn('close to "Freemason"', warnings[0])
        self.assertIn('--remove Freemasons --add Freemason', warnings[0])
        self.assertIn('Freemasons', self.text(self.thomas))

    def test_an_unrelated_new_tag_draws_no_warning(self) -> None:
        result = person.run_person_tags(self.root, THOMAS, add=['Civil War veteran'])
        self.assertEqual([m for m in result.messages if m.level == 'warning'], [])

    def test_a_research_status_word_is_refused_and_nothing_is_written(self) -> None:
        before = self.thomas.read_bytes()
        for word in ('brick-wall', 'To Do', 'needs_review'):
            result = person.run_person_tags(self.root, THOMAS, add=['Freemason', word])
            self.assertEqual(result.exit_code, EXIT_FAILURE, word)
            self.assertIn('Research Notes', self.said(result))
        self.assertEqual(self.thomas.read_bytes(), before)

    def test_a_refusal_after_a_good_tag_says_nothing_about_the_good_one(self) -> None:
        result = person.run_person_tags(self.root, THOMAS, add=['freemason', 'todo'])
        self.assertNotIn('Using', self.said(result))

    def test_remove_matches_case_and_hyphens_and_drops_the_line_when_empty(self) -> None:
        result = person.run_person_tags(self.root, THOMAS, remove=['railroad-WORKER'])
        self.assertEqual(result.exit_code, EXIT_CLEAN, self.said(result))
        after = self.text(self.thomas)
        self.assertNotIn('tags:', after.split('---')[1])
        self.assertIn('with a tags: line of its own', after)   # the body is untouched
        again = person.run_person_tags(self.root, THOMAS, remove=['Railroad worker'])
        self.assertEqual(again.data['status'], 'already')
        self.assertTrue([m for m in again.messages if m.level == 'warning'])

    def test_adding_a_tag_the_person_already_has_changes_nothing(self) -> None:
        before = self.thomas.read_bytes()
        result = person.run_person_tags(self.root, THOMAS, add=['Railroad worker'])
        self.assertEqual(result.data['status'], 'already')
        self.assertEqual(result.changed, [])
        self.assertEqual(self.thomas.read_bytes(), before)

    def test_dry_run_shows_the_change_and_writes_nothing(self) -> None:
        before = self.thomas.read_bytes()
        result = person.run_person_tags(self.root, THOMAS, add=['Mayor'], dry_run=True)
        self.assertEqual(result.data['status'], 'dry-run')
        self.assertEqual(result.changed, [])
        text = self.said(result)
        self.assertIn('+tags: [Railroad worker, Mayor]', text)
        self.assertEqual(self.thomas.read_bytes(), before)

    def test_list_shows_the_persons_tags_and_the_ones_in_use(self) -> None:
        before = self.thomas.read_bytes()
        result = person.run_person_tags(self.root, THOMAS, list_only=True)
        self.assertEqual(result.data['status'], 'listed')
        text = self.said(result)
        self.assertIn('tags: Railroad worker', text)
        self.assertIn('Railroad worker (2)', text)
        self.assertIn('Freemason (1)', text)
        self.assertEqual(self.thomas.read_bytes(), before)

    def test_nothing_asked_and_list_with_changes_are_refused(self) -> None:
        self.assertEqual(person.run_person_tags(self.root, THOMAS).exit_code, EXIT_FAILURE)
        both = person.run_person_tags(self.root, THOMAS, list_only=True, add=['x'])
        self.assertEqual(both.exit_code, EXIT_FAILURE)

    def test_unknown_person_and_bad_id(self) -> None:
        missing = person.run_person_tags(self.root, 'p-9zzzzzzzzz', add=['x'])
        self.assertEqual((missing.exit_code, missing.data['status']), (EXIT_WARNINGS, 'not-found'))
        bad = person.run_person_tags(self.root, 'nonsense', add=['x'])
        self.assertEqual(bad.exit_code, EXIT_FAILURE)

    def test_a_merged_tombstone_is_refused(self) -> None:
        tomb = self.root / 'people' / 'MERGED-INTO-p-aaaaaaaaaa__hartley__tom_p-dddddddddd.md'
        tomb.write_text('---\nid: p-dddddddddd\nname: Tom\nliving: false\n'
                        'status: merged\nmerged_into: p-aaaaaaaaaa\n---\n', encoding='utf-8')
        before = tomb.read_bytes()
        result = person.run_person_tags(self.root, 'p-dddddddddd', add=['x'])
        self.assertEqual(result.data['status'], 'merged')
        self.assertEqual(tomb.read_bytes(), before)

    def test_an_item_that_is_not_text_is_refused_not_rewritten_around(self) -> None:
        bad = self.root / 'people' / f'hartley__rose_{ROSE}.md'
        bad.write_text(_person(ROSE, 'Rose Hartley', 'tags: [Postmaster: Fairview]\n'),
                       encoding='utf-8')
        before = bad.read_bytes()
        result = person.run_person_tags(self.root, ROSE, add=['Mayor'])
        self.assertEqual(result.exit_code, EXIT_FAILURE)
        self.assertIn('not text', self.said(result))
        self.assertEqual(bad.read_bytes(), before)

    def test_cli_round_trip(self) -> None:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            rc = fha.main(['person', 'tag', THOMAS, '--add', 'Mayor', '--add', 'Postmaster',
                           '--root', str(self.root)])
        self.assertEqual(rc, EXIT_CLEAN, out.getvalue())
        self.assertEqual(parse_frontmatter_strict(self.text(self.thomas))['tags'],
                         ['Railroad worker', 'Mayor', 'Postmaster'])
        self.assertIn('To undo:', out.getvalue())


class PersonTagPlacementTests(_Base):

    def test_a_new_tags_line_lands_after_death_place_and_before_the_rest(self) -> None:
        self.thomas.write_bytes(_person(
            THOMAS, 'Thomas Hartley',
            'birth: 1840\nbirth_place: Easton\ndeath: 1900\ndeath_place: Fairview\n'
            'summary: One line.\nrestricted: false\n').encode('utf-8'))
        result = person.run_person_tags(self.root, THOMAS, add=['Mayor'])
        self.assertEqual(result.exit_code, EXIT_CLEAN, self.said(result))
        head = self.text(self.thomas).split('---')[1]
        self.assertIn('death_place: Fairview\ntags: [Mayor]\nsummary: One line.\n', head)

    def test_with_no_vitals_it_lands_after_living(self) -> None:
        person.run_person_tags(self.root, THOMAS, add=['Mayor'])
        self.assertIn('living: false\ntags: [Mayor]\ncreated: 2026-01-01\n',
                      self.text(self.thomas))

    def test_crlf_files_stay_crlf(self) -> None:
        self.thomas.write_bytes(_person(THOMAS, 'Thomas Hartley', 'tags: [Mayor]\n',
                                        nl='\r\n').encode('utf-8'))
        person.run_person_tags(self.root, THOMAS, add=['Postmaster'])
        raw = self.thomas.read_bytes()
        self.assertIn(b'tags: [Mayor, Postmaster]\r\n', raw)
        self.assertEqual(raw.count(b'\n'), raw.count(b'\r\n'))


class PersonTagBlockStyleTests(_Base):
    extra = 'tags:\n  - Railroad worker   # first job\n  - "Freemason"\n'

    def test_block_lists_get_dash_lines_and_keep_his_own_lines(self) -> None:
        before = self.text(self.thomas)
        result = person.run_person_tags(self.root, THOMAS, add=['Mayor, Fairview', 'Lot #4'])
        self.assertEqual(result.exit_code, EXIT_CLEAN, self.said(result))
        after = self.text(self.thomas)
        self.assertIn('tags:\n  - Railroad worker   # first job\n  - "Freemason"\n'
                      "  - Mayor, Fairview\n  - 'Lot #4'\n", after)
        self.assertEqual(parse_frontmatter_strict(after)['tags'],
                         ['Railroad worker', 'Freemason', 'Mayor, Fairview', 'Lot #4'])
        self.assertEqual(after.split('\n')[-8:], before.split('\n')[-8:])

    def test_removing_from_a_block_list_drops_just_that_line(self) -> None:
        person.run_person_tags(self.root, THOMAS, remove=['freemason'])
        self.assertIn('tags:\n  - Railroad worker   # first job\ncreated:', self.text(self.thomas))


class PersonTagCommentLineTests(_Base):
    extra = 'tags:\n  - Railroad worker\n  # kept for the Freemason page\n\n  - Freemason\n'

    def test_comment_and_blank_lines_between_items_stay_when_adding(self) -> None:
        result = person.run_person_tags(self.root, THOMAS, add=['Mayor'])
        self.assertEqual(result.exit_code, EXIT_CLEAN, self.said(result))
        after = self.text(self.thomas)
        self.assertIn('  - Railroad worker\n  # kept for the Freemason page\n\n  - Freemason\n'
                      '  - Mayor\n', after)

    def test_comment_lines_stay_when_removing(self) -> None:
        person.run_person_tags(self.root, THOMAS, remove=['freemason'])
        after = self.text(self.thomas)
        self.assertIn('  # kept for the Freemason page', after)
        self.assertEqual(parse_frontmatter_strict(after)['tags'], ['Railroad worker'])

    def test_a_line_that_is_not_a_plain_tag_is_refused_by_name(self) -> None:
        self.thomas.write_bytes(_person(
            THOMAS, 'Thomas Hartley', 'tags:\n  - Railroad\n    worker\n').encode('utf-8'))
        before = self.thomas.read_bytes()
        result = person.run_person_tags(self.root, THOMAS, add=['Mayor'])
        self.assertEqual(result.exit_code, EXIT_FAILURE)
        self.assertIn('worker', self.said(result))
        self.assertIn('by hand', self.said(result))
        self.assertEqual(self.thomas.read_bytes(), before)


class PersonTagColumnZeroCommentTests(_Base):
    extra = 'tags:\n  - Railroad worker\n# note at column 0\n  - Mayor\n'

    def test_removing_an_item_after_a_column_zero_comment_removes_it(self) -> None:
        result = person.run_person_tags(self.root, THOMAS, remove=['Mayor'])
        self.assertEqual(result.exit_code, EXIT_CLEAN, self.said(result))
        after = self.text(self.thomas)
        self.assertEqual(parse_frontmatter_strict(after)['tags'], ['Railroad worker'])
        self.assertIn('# note at column 0', after)

    def test_adding_after_a_column_zero_comment_keeps_the_order(self) -> None:
        result = person.run_person_tags(self.root, THOMAS, add=['Freemason'])
        self.assertEqual(result.exit_code, EXIT_CLEAN, self.said(result))
        after = self.text(self.thomas)
        self.assertEqual(parse_frontmatter_strict(after)['tags'],
                         ['Railroad worker', 'Mayor', 'Freemason'])
        self.assertIn('# note at column 0', after)

    def test_a_write_that_would_not_read_back_as_planned_is_refused(self) -> None:
        before = self.thomas.read_bytes()
        real = person._tags_lines
        person._tags_lines = lambda *a, **k: ['tags:', '  - Railroad worker']   # wrong on purpose
        try:
            result = person.run_person_tags(self.root, THOMAS, add=['Freemason'])
        finally:
            person._tags_lines = real
        self.assertEqual(result.exit_code, EXIT_FAILURE)
        self.assertIn('Nothing was written', self.said(result))
        self.assertEqual(self.thomas.read_bytes(), before)


class PersonTagHandTypedItemTests(_Base):

    def _try(self, extra, line):
        self.thomas.write_bytes(_person(THOMAS, 'Thomas Hartley', extra).encode('utf-8'))
        result = person.run_person_tags(self.root, THOMAS, add=['Mayor'])
        self.assertEqual(result.exit_code, EXIT_CLEAN, self.said(result))
        after = self.text(self.thomas)
        self.assertIn(line, after)
        self.assertIn('Mayor', parse_frontmatter_strict(after)['tags'])

    def test_a_number_item_accepts_an_add_and_stays_as_typed(self) -> None:
        self._try('tags:\n  - 1918\n  - Freemason\n', '  - 1918\n')

    def test_a_doubled_space_item_accepts_an_add_and_stays_as_typed(self) -> None:
        self._try('tags:\n  - "Civil  War"\n', '  - "Civil  War"\n')


class PersonTagPlainTextTests(_Base):
    extra = 'tags: Teacher, Farmer\n'

    def test_a_one_line_string_becomes_a_list_with_its_one_tag(self) -> None:
        result = person.run_person_tags(self.root, THOMAS, add=['Mayor'])
        self.assertEqual(result.exit_code, EXIT_CLEAN, self.said(result))
        self.assertIn('one line of text', self.said(result))
        self.assertEqual(parse_frontmatter_strict(self.text(self.thomas))['tags'],
                         ['Teacher, Farmer', 'Mayor'])


# ── restrict ─────────────────────────────────────────────────────────────────

class PersonRestrictTests(_Base):

    def test_restrict_writes_one_line_and_says_what_to_run(self) -> None:
        before = self.text(self.thomas)
        result = person.run_person_restrict(self.root, THOMAS)
        self.assertEqual(result.exit_code, EXIT_CLEAN, self.said(result))
        after = self.text(self.thomas)
        self.assertEqual(_changed_lines(before, after)[1], -1)          # one line added
        self.assertIn('living: false\nrestricted: true\ncreated: 2026-01-01\n', after)
        text = self.said(result)
        self.assertIn('privacy change', text)
        self.assertIn('fha site --full', text)
        self.assertIn('NOT READY TO SHARE', text)
        self.assertIn(f'person restrict {THOMAS} --off', text)

    def test_off_restores_the_bytes_when_the_key_was_absent_only_by_value(self) -> None:
        person.run_person_restrict(self.root, THOMAS)
        result = person.run_person_restrict(self.root, THOMAS, off=True)
        self.assertEqual(result.exit_code, EXIT_CLEAN, self.said(result))
        self.assertIn('restricted: false\n', self.text(self.thomas))
        self.assertIn('fha site --full', self.said(result))
        self.assertIn('no longer kept out', self.said(result))

    def test_already_restricted_and_already_open_are_no_ops(self) -> None:
        self.assertEqual(person.run_person_restrict(self.root, THOMAS, off=True).data['status'],
                         'already')
        person.run_person_restrict(self.root, THOMAS)
        before = self.thomas.read_bytes()
        again = person.run_person_restrict(self.root, THOMAS)
        self.assertEqual(again.data['status'], 'already')
        self.assertEqual(self.thomas.read_bytes(), before)

    def test_a_typed_marker_is_kept_and_never_lifted(self) -> None:
        self.thomas.write_bytes(_person(THOMAS, 'Thomas Hartley',
                                        'restricted: by-request\n').encode('utf-8'))
        before = self.thomas.read_bytes()
        keep = person.run_person_restrict(self.root, THOMAS)
        self.assertEqual(keep.data['status'], 'already')
        lift = person.run_person_restrict(self.root, THOMAS, off=True)
        self.assertEqual(lift.exit_code, EXIT_FAILURE)
        self.assertIn('by-request', self.said(lift))
        self.assertEqual(self.thomas.read_bytes(), before)

    def test_dry_run_writes_nothing_and_still_warns(self) -> None:
        before = self.thomas.read_bytes()
        result = person.run_person_restrict(self.root, THOMAS, dry_run=True)
        self.assertEqual(result.data['status'], 'dry-run')
        self.assertIn('+restricted: true', self.said(result))
        self.assertIn('fha site --full', self.said(result))
        self.assertEqual(self.thomas.read_bytes(), before)

    def test_cli(self) -> None:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            rc = fha.main(['person', 'restrict', THOMAS, '--root', str(self.root)])
        self.assertEqual(rc, EXIT_CLEAN, out.getvalue())
        self.assertIn('restricted: true', self.text(self.thomas))
        self.assertIn('fha site --full', out.getvalue())


class SourceRestrictTests(_Base):

    def test_lifting_does_not_say_the_old_site_shows_the_record(self) -> None:
        source.run_source_restrict(self.root, SID)
        text = self.said(source.run_source_restrict(self.root, SID, off=True))
        self.assertNotIn('still shows', text)
        self.assertIn('still leaves them out', text)

    def test_restrict_lands_after_people_and_changes_one_line(self) -> None:
        before = self.text(self.src)
        result = source.run_source_restrict(self.root, SID)
        self.assertEqual(result.exit_code, EXIT_CLEAN, self.said(result))
        after = self.text(self.src)
        self.assertEqual(_changed_lines(before, after)[1], -1)
        self.assertIn('people: [p-aaaaaaaaaa]\nrestricted: true\ncreated: 2026-01-01\n', after)
        self.assertIn('fha site --full', self.said(result))
        self.assertIn('NOT READY TO SHARE', self.said(result))
        self.assertTrue(after.endswith(before.split('---\n', 2)[2]))      # body byte for byte

    def test_off_and_undo_round_trip(self) -> None:
        source.run_source_restrict(self.root, SID)
        result = source.run_source_restrict(self.root, SID, off=True)
        self.assertEqual(result.exit_code, EXIT_CLEAN)
        self.assertIn('restricted: false', self.text(self.src))

    def test_a_dna_source_is_always_restricted(self) -> None:
        before = self.dna.read_bytes()
        self.assertEqual(source.run_source_restrict(self.root, DNA_SID).data['status'], 'already')
        lift = source.run_source_restrict(self.root, DNA_SID, off=True)
        self.assertEqual(lift.exit_code, EXIT_FAILURE)
        self.assertIn('DNA', self.said(lift))
        self.assertEqual(self.dna.read_bytes(), before)

    def test_unknown_source_and_bad_id(self) -> None:
        self.assertEqual(source.run_source_restrict(self.root, 's-9zzzzzzzzz').exit_code,
                         EXIT_WARNINGS)
        self.assertEqual(source.run_source_restrict(self.root, 'p-aaaaaaaaaa').exit_code,
                         EXIT_FAILURE)

    def test_cli(self) -> None:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            rc = fha.main(['source', 'restrict', SID, '--dry-run', '--root', str(self.root)])
        self.assertEqual(rc, EXIT_CLEAN, out.getvalue())
        self.assertNotIn('restricted', self.text(self.src))


# ── source set-title ─────────────────────────────────────────────────────────

class SourceSetTitleTests(_Base):

    def test_the_title_changes_and_the_comment_and_everything_else_stay(self) -> None:
        before = self.text(self.src)
        result = source.run_source_set_title(self.root, SID, title='1880 census, Fairview, Kansas')
        self.assertEqual(result.exit_code, EXIT_CLEAN, self.said(result))
        after = self.text(self.src)
        self.assertEqual(_changed_lines(before, after), (
            [('title: 1880 census, Fairview   # the clerk wrote it',
              'title: 1880 census, Fairview, Kansas   # the clerk wrote it')], 0))
        self.assertIn('To undo:', self.said(result))
        self.assertIn("set-title s-2b3c4d5e6f '1880 census, Fairview'", self.said(result).replace('"', "'"))

    def test_a_title_with_a_colon_and_a_hash_is_quoted_and_reads_back(self) -> None:
        source.run_source_set_title(self.root, SID, title='Hartley: letters #2')
        self.assertEqual(parse_frontmatter_strict(self.text(self.src))['title'],
                         'Hartley: letters #2')

    def test_empty_titles_are_refused(self) -> None:
        before = self.src.read_bytes()
        for empty in ('', '   ', None):
            result = source.run_source_set_title(self.root, SID, title=empty)
            self.assertEqual(result.exit_code, EXIT_FAILURE)
            self.assertIn('empty', self.said(result))
        self.assertEqual(self.src.read_bytes(), before)

    def test_the_same_title_is_a_no_op(self) -> None:
        before = self.src.read_bytes()
        result = source.run_source_set_title(self.root, SID, title='1880 census,   Fairview')
        self.assertEqual(result.data['status'], 'already')
        self.assertEqual(self.src.read_bytes(), before)

    def test_dry_run(self) -> None:
        before = self.src.read_bytes()
        result = source.run_source_set_title(self.root, SID, title='New', dry_run=True)
        self.assertEqual(result.data['status'], 'dry-run')
        self.assertIn('+title: New', self.said(result))
        self.assertEqual(self.src.read_bytes(), before)

    def test_unknown_source(self) -> None:
        self.assertEqual(source.run_source_set_title(self.root, 's-9zzzzzzzzz', title='x').exit_code,
                         EXIT_WARNINGS)

    def test_cli(self) -> None:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            rc = fha.main(['source', 'set-title', SID, 'A new title', '--root', str(self.root)])
        self.assertEqual(rc, EXIT_CLEAN, out.getvalue())
        self.assertEqual(parse_frontmatter_strict(self.text(self.src))['title'], 'A new title')


# ── source set-display-title / set-display-note ─────────────────────────────

class SourceReaderFieldsTests(_Base):
    """`display_title:` and `display_note:` (SPEC §14): the title and the
    sentence a relative reads, written without a hand edit."""

    def meta(self) -> dict:
        return parse_frontmatter_strict(self.text(self.src))

    def test_the_reader_title_lands_after_title_and_nothing_else_moves(self) -> None:
        before = self.text(self.src)
        result = source.run_source_set_display(
            self.root, SID, field='display_title', text='Recites at the church social, March 1879')
        self.assertEqual(result.exit_code, EXIT_CLEAN, self.said(result))
        after = self.text(self.src)
        self.assertEqual(self.meta()['display_title'], 'Recites at the church social, March 1879')
        self.assertEqual(self.meta()['title'], '1880 census, Fairview')
        b, a = before.split('\n'), after.split('\n')
        self.assertEqual([x for x in a if x not in b],
                         ['display_title: Recites at the church social, March 1879'])
        self.assertEqual([x for x in b if x not in a], [])
        lines = after.split('\n')
        at = next(i for i, ln in enumerate(lines) if ln.startswith('display_title:'))
        self.assertTrue(lines[at - 1].startswith('title:'))
        self.assertIn('To undo:', self.said(result))

    def test_a_note_with_a_colon_and_a_hash_reads_back_as_written(self) -> None:
        source.run_source_set_display(
            self.root, SID, field='display_note', text='Kept: the head shares a name #2.')
        self.assertEqual(self.meta()['display_note'], 'Kept: the head shares a name #2.')

    def test_clear_takes_the_line_off_and_clearing_twice_is_a_no_op(self) -> None:
        source.run_source_set_display(self.root, SID, field='display_note', text='A note.')
        result = source.run_source_set_display(self.root, SID, field='display_note', clear=True)
        self.assertEqual(result.data['status'], 'ok', self.said(result))
        self.assertNotIn('display_note', self.meta())
        again = source.run_source_set_display(self.root, SID, field='display_note', clear=True)
        self.assertEqual(again.data['status'], 'already')

    def test_empty_text_is_refused_and_points_at_clear(self) -> None:
        before = self.src.read_bytes()
        for empty in ('', '   ', None):
            result = source.run_source_set_display(self.root, SID, field='display_title', text=empty)
            self.assertEqual(result.exit_code, EXIT_FAILURE)
            self.assertIn('--clear', self.said(result))
        self.assertEqual(self.src.read_bytes(), before)

    def test_the_same_words_are_a_no_op_and_dry_run_writes_nothing(self) -> None:
        source.run_source_set_display(self.root, SID, field='display_note', text='A note.')
        before = self.src.read_bytes()
        same = source.run_source_set_display(self.root, SID, field='display_note', text='A  note.')
        self.assertEqual(same.data['status'], 'already')
        dry = source.run_source_set_display(self.root, SID, field='display_note', text='Other.',
                                            dry_run=True)
        self.assertEqual(dry.data['status'], 'dry-run')
        self.assertEqual(self.src.read_bytes(), before)

    def test_unknown_source(self) -> None:
        result = source.run_source_set_display(self.root, 's-9zzzzzzzzz', field='display_note',
                                               text='x')
        self.assertEqual(result.exit_code, EXIT_WARNINGS)

    def test_cli(self) -> None:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            rc = fha.main(['source', 'set-display-title', SID, 'A reader title',
                           '--root', str(self.root)])
            rc2 = fha.main(['source', 'set-display-note', SID, 'A reader note.',
                            '--root', str(self.root)])
            rc3 = fha.main(['source', 'set-display-note', SID, '--clear', '--root', str(self.root)])
        self.assertEqual((rc, rc2, rc3), (EXIT_CLEAN,) * 3, out.getvalue())
        self.assertEqual(self.meta()['display_title'], 'A reader title')
        self.assertNotIn('display_note', self.meta())


# ── places set --kind ────────────────────────────────────────────────────────

class PlaceKindTests(_Base):

    def setUp(self) -> None:
        super().setUp()
        self.reg = self.root / 'places' / 'places.yaml'

    def test_kind_lands_right_after_name_and_nothing_else_moves(self) -> None:
        before = self.text(self.reg)
        result = places.run_place_set(self.root, LID, kind='Cemetery')
        self.assertEqual(result.exit_code, EXIT_CLEAN, self.said(result))
        after = self.text(self.reg)
        self.assertEqual(after, before.replace('  name: Fairview\n',
                                               '  name: Fairview\n  kind: cemetery\n', 1))
        self.assertIn('To undo the kind:', self.said(result))
        self.assertIn('--kind -', self.said(result))

    def test_changing_a_kind_prints_the_old_one_to_go_back_to(self) -> None:
        result = places.run_place_set(self.root, 'l-8d2b0a5f33', kind='cemetery')
        self.assertEqual(result.exit_code, EXIT_CLEAN, self.said(result))
        self.assertIn('kind: cemetery', self.text(self.reg))
        self.assertNotIn('kind: town', self.text(self.reg))
        self.assertIn('--kind town', self.said(result))

    def test_a_word_not_on_the_list_is_refused_with_the_list_and_the_way_to_add_one(self) -> None:
        before = self.reg.read_bytes()
        result = places.run_place_set(self.root, LID, kind='graveyard')
        self.assertEqual(result.exit_code, EXIT_FAILURE)
        text = self.said(result)
        self.assertIn('cemetery', text)
        self.assertIn('place_kinds: [graveyard]', text)
        self.assertEqual(self.reg.read_bytes(), before)

    def test_an_owner_word_from_fha_yaml_is_accepted(self) -> None:
        (self.root / 'fha.yaml').write_text('place_kinds: [mill, ferry]\n', encoding='utf-8')
        result = places.run_place_set(self.root, LID, kind='Mill')
        self.assertEqual(result.exit_code, EXIT_CLEAN, self.said(result))
        self.assertIn('kind: mill\n', self.text(self.reg))

    def test_more_than_one_word_is_refused(self) -> None:
        self.assertEqual(places.run_place_set(self.root, LID, kind='old cemetery').exit_code,
                         EXIT_FAILURE)

    def test_dash_takes_the_kind_off(self) -> None:
        result = places.run_place_set(self.root, 'l-8d2b0a5f33', kind='-')
        self.assertEqual(result.exit_code, EXIT_CLEAN, self.said(result))
        self.assertNotIn('kind:', self.text(self.reg))
        self.assertIn('--kind town', self.said(result))

    def test_the_same_kind_is_no_change(self) -> None:
        before = self.reg.read_bytes()
        result = places.run_place_set(self.root, 'l-8d2b0a5f33', kind='town')
        self.assertIn('no change', self.said(result))
        self.assertEqual(self.reg.read_bytes(), before)

    def test_dry_run_and_other_flags_still_work_together(self) -> None:
        before = self.reg.read_bytes()
        result = places.run_place_set(self.root, LID, kind='town', aka=['Fair View'], dry_run=True)
        self.assertEqual(result.data['status'], 'dry-run')
        self.assertIn('+  kind: town', self.said(result))
        self.assertEqual(self.reg.read_bytes(), before)

    def test_nothing_to_change_names_the_new_flag(self) -> None:
        self.assertIn('--kind', self.said(places.run_place_set(self.root, LID)))

    def test_cli(self) -> None:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            rc = fha.main(['places', 'set', LID, '--kind', 'farm', '--root', str(self.root)])
        self.assertEqual(rc, EXIT_CLEAN, out.getvalue())
        self.assertIn('kind: farm', self.text(self.reg))


# ── photoindex untag-person ──────────────────────────────────────────────────

class UntagPersonTests(unittest.TestCase):
    PID = 'p-de957bcda1'
    CFG = {'roots': {'photos': 'photos'}}

    def setUp(self) -> None:
        self._orig_exif = photoindex._run_exiftool
        self._orig_remove = photoindex._run_exiftool_remove
        self._orig_input = builtins.input
        self._tmp = tempfile.TemporaryDirectory()
        self.archive = Path(self._tmp.name) / 'photo-fixture'
        shutil.copytree(ROOT / 'tests' / 'fixtures' / 'photo-fixture', self.archive,
                        ignore=shutil.ignore_patterns('.cache'))
        (self.archive / 'people').mkdir()
        (self.archive / 'people' / f'grandma_{self.PID}.md').write_text(
            f'---\nid: {self.PID}\n---\n', encoding='utf-8')
        photoindex._run_exiftool = lambda paths: [{'SourceFile': str(p)} for p in paths]
        photoindex.run_scan(self.archive, self.CFG)
        self.db = self.archive / '.cache' / 'photos.sqlite'
        conn = sqlite3.connect(self.db)
        conn.execute("INSERT INTO photo_keywords(path, keyword) VALUES (?, ?)",
                     ('photos/family_reunion.jpg', self.PID))
        conn.commit()
        conn.close()
        self.calls = []

        def fake_remove(items, *, backup):
            self.calls.extend(items)
            return {path: None for path, _ in items}
        photoindex._run_exiftool_remove = fake_remove

    def tearDown(self) -> None:
        photoindex._run_exiftool = self._orig_exif
        photoindex._run_exiftool_remove = self._orig_remove
        builtins.input = self._orig_input
        self._tmp.cleanup()

    def _args(self, **kw):
        base = {'root': str(self.archive), 'person_id': self.PID.upper(),
                'photo': 'photos/family_reunion.jpg', 'dry_run': False}
        base.update(kw)
        return type('Args', (), base)()

    def _keywords(self):
        conn = sqlite3.connect(self.db)
        try:
            return [r[0] for r in conn.execute(
                "SELECT keyword FROM photo_keywords WHERE path='photos/family_reunion.jpg'")]
        finally:
            conn.close()

    def test_plan_lists_the_photo_that_carries_the_keyword(self) -> None:
        plan = photoindex.run_untag_person_plan(
            self.archive, self.CFG, self.PID, ['photos/family_reunion.jpg', 'photos/wedding_1902.jpg'])
        self.assertEqual(plan['candidates'], ['photos/family_reunion.jpg'])
        self.assertEqual(plan['not_tagged'], ['photos/wedding_1902.jpg'])
        self.assertEqual(plan['keywords'], {'photos/family_reunion.jpg': [self.PID]})

    def test_plan_refuses_a_bad_id_an_unknown_person_and_an_unknown_photo(self) -> None:
        for person_id, photo in (('nonsense', 'photos/family_reunion.jpg'),
                                 ('p-9zzzzzzzzz', 'photos/family_reunion.jpg'),
                                 (self.PID, 'photos/nope.jpg')):
            with self.assertRaises(ValueError):
                photoindex.run_untag_person_plan(self.archive, self.CFG, person_id, [photo])

    def test_apply_removes_the_keyword_from_the_file_and_the_cache(self) -> None:
        result = photoindex.apply_untag_person(
            self.archive, self.CFG, self.PID, ['photos/family_reunion.jpg'],
            {'photos/family_reunion.jpg': [self.PID]})
        self.assertEqual(result['untagged'], ['photos/family_reunion.jpg'])
        self.assertEqual(result['failed'], [])
        self.assertEqual(self.calls[0][1], [self.PID])
        self.assertEqual(self._keywords(), [])
        conn = sqlite3.connect(self.db)
        try:
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) FROM photo_people WHERE person_ref=?", (self.PID,)).fetchone()[0], 0)
        finally:
            conn.close()

    def test_a_failed_write_is_reported_and_leaves_the_cache_alone(self) -> None:
        photoindex._run_exiftool_remove = lambda items, *, backup: {p: 'locked' for p, _ in items}
        result = photoindex.apply_untag_person(
            self.archive, self.CFG, self.PID, ['photos/family_reunion.jpg'],
            {'photos/family_reunion.jpg': [self.PID]})
        self.assertEqual(result.exit_code, EXIT_FAILURE)
        self.assertEqual(result['failed'][0][1], 'locked')
        self.assertEqual(self._keywords(), [self.PID])

    def test_cli_asks_first_and_declining_writes_nothing(self) -> None:
        builtins.input = lambda prompt='': 'n'
        with contextlib.redirect_stdout(io.StringIO()):
            code = photoindex._cmd_untag_person(self._args())
        self.assertEqual(code, EXIT_CLEAN)
        self.assertEqual(self.calls, [])
        self.assertEqual(self._keywords(), [self.PID])

    def test_cli_no_answer_at_all_counts_as_no(self) -> None:
        def eof(prompt=''):
            raise EOFError
        builtins.input = eof
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(photoindex._cmd_untag_person(self._args()), EXIT_CLEAN)
        self.assertEqual(self.calls, [])

    def test_cli_dry_run_never_prompts_or_writes(self) -> None:
        def no_prompt(prompt=''):
            raise AssertionError('--dry-run must not prompt')
        builtins.input = no_prompt
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = photoindex._cmd_untag_person(self._args(dry_run=True))
        self.assertEqual(code, EXIT_CLEAN)
        self.assertIn('dry-run', out.getvalue())
        self.assertEqual(self.calls, [])
        self.assertEqual(self._keywords(), [self.PID])

    def test_cli_yes_writes_and_prints_the_way_back(self) -> None:
        builtins.input = lambda prompt='': 'y'
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = photoindex._cmd_untag_person(self._args())
        self.assertEqual(code, EXIT_CLEAN)
        self.assertEqual(self._keywords(), [])
        text = out.getvalue()
        self.assertIn('Untagged 1 photo', text)
        self.assertIn('photoindex tag-person', text)
        self.assertIn('NOT READY TO SHARE', text)
        self.assertIn('still shows the tag', text)
        self.assertNotIn('marked NOT READY', text)

    def test_a_copy_showing_the_person_through_its_group_names_the_copy_with_the_keyword(self) -> None:
        conn = sqlite3.connect(self.db)
        conn.execute("UPDATE photos SET group_id='g-1' WHERE path IN (?, ?)",
                     ('photos/family_reunion.jpg', 'photos/wedding_1902.jpg'))
        conn.commit()
        conn.close()
        plan = photoindex.run_untag_person_plan(self.archive, self.CFG, self.PID,
                                                ['photos/wedding_1902.jpg'])
        self.assertEqual(plan['not_tagged'], ['photos/wedding_1902.jpg'])
        self.assertEqual(plan['carriers'], {'photos/wedding_1902.jpg': ['photos/family_reunion.jpg']})
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = photoindex._cmd_untag_person(self._args(photo='photos/wedding_1902.jpg'))
        self.assertEqual(code, EXIT_CLEAN)
        self.assertIn('untag that one', out.getvalue())
        self.assertIn('photos/family_reunion.jpg', out.getvalue())

    def test_cli_a_photo_without_the_tag_says_so_and_does_not_ask(self) -> None:
        def no_prompt(prompt=''):
            raise AssertionError('nothing to untag, so nothing to ask')
        builtins.input = no_prompt
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = photoindex._cmd_untag_person(self._args(photo='photos/wedding_1902.jpg'))
        self.assertEqual(code, EXIT_CLEAN)
        self.assertIn('No tagged photos to untag', out.getvalue())


@unittest.skipUnless(EXIFTOOL, 'exiftool is not installed')
class UntagPersonRealExiftoolTests(unittest.TestCase):
    PID = 'p-de957bcda1'

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.photo = write_fixture(self.tmp / 'a.jpg')

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _stamp(self, *args) -> None:
        subprocess.run(['exiftool', '-overwrite_original', *args, str(self.photo)],
                       check=True, capture_output=True)

    def _remove(self):
        return photoindex._run_exiftool_remove([(self.photo, [self.PID])],
                                               backup=OriginalBackup(self.tmp, {}))

    def test_flat_iptc_and_lightroom_hierarchical_values_all_go(self) -> None:
        self._stamp(f'-IPTC:Keywords={self.PID}', '-IPTC:Keywords=Picnic',
                    f'-XMP-dc:Subject={self.PID}', '-XMP-dc:Subject=Picnic',
                    f'-XMP-lr:HierarchicalSubject=People|{self.PID}',
                    '-XMP-lr:HierarchicalSubject=Events|Picnic')
        self.assertEqual(self._remove(), {self.photo: None})
        fields = read_fields(self.photo)
        every = [v for values in fields.values() for v in values]
        self.assertFalse([v for v in every if self.PID in v.lower()], fields)
        self.assertIn('Picnic', every)
        self.assertIn('Events|Picnic', every)

    def test_a_hierarchical_only_keyword_is_found_and_removed(self) -> None:
        self._stamp(f'-XMP-lr:HierarchicalSubject=People|{self.PID}')
        self.assertEqual(self._remove(), {self.photo: None})
        self.assertEqual(read_fields(self.photo).get('XMP-lr:HierarchicalSubject', []), [])

    def test_a_value_left_after_the_write_is_a_plain_failure(self) -> None:
        self._stamp(f'-XMP-dc:Subject={self.PID}')
        real = photoindex.write_embedded_keywords
        photoindex.write_embedded_keywords = lambda *a, **k: None   # pretend the write worked
        try:
            out = self._remove()
        finally:
            photoindex.write_embedded_keywords = real
        self.assertIn('still carries', out[self.photo])
        self.assertIn('photo program', out[self.photo])


# ── the skills no longer tell the agent to hand-edit these lines ──────────────

class SkillsUseTheVerbsTests(unittest.TestCase):
    SKILLS = ROOT / '.claude' / 'skills'

    def _skill(self, name):
        return (self.SKILLS / name / 'SKILL.md').read_text(encoding='utf-8')

    def test_suggesting_tags_calls_the_verb(self) -> None:
        text = (self.SKILLS / 'write-biography' / 'tags.md').read_text(encoding='utf-8')
        self.assertIn('fha person tag', text)
        for stale in ('hand edit', 'No `fha` verb writes', 'GAP.md', 'Edit the `tags:` line'):
            self.assertNotIn(stale, text)

    def test_place_research_writes_the_kind_with_the_verb(self) -> None:
        text = self._skill('place-research')
        self.assertIn('fha places set <l-id> --kind', text)
        self.assertNotIn('add one `kind: cemetery` line to the entry by hand', text)

    def test_the_short_workflows_in_agents_use_the_verbs_too(self) -> None:
        # Read by every agent, and by one that has no skills all it reads.
        text = (ROOT / 'AGENTS.md').read_text(encoding='utf-8')
        self.assertIn('fha places set <l-id> --kind WORD', text)
        self.assertNotIn('`kind:` line added by hand', text)
        self.assertIn('`fha process` → `fha source set`', text)
        self.assertNotIn('fill frontmatter', text)

    def test_no_skill_tells_the_agent_to_edit_these_fields_by_hand(self) -> None:
        for path in self.SKILLS.glob('*/*.md'):
            text = path.read_text(encoding='utf-8')
            self.assertNotRegex(text, r'(?i)by hand[^.\n]{0,60}`(tags|restricted):`', path.name)
            self.assertNotRegex(text, r'(?i)edit the `(tags|restricted|title|kind):` line', path.name)

    def test_a_drafted_claim_is_written_by_the_command(self) -> None:
        # It mints the id and says who is who, a parent and child included.
        for path in self.SKILLS.glob('*/*.md'):
            text = path.read_text(encoding='utf-8')
            self.assertNotIn('fha id mint c', text, f'{path.parent.name}/{path.name}')
        for name in ('process-source', 'mine-transcript', 'weigh-evidence', 'setup-interview'):
            self.assertRegex(self._skill(name), 'fha claim new --(source <s-id>|from-file)', name)
        weigh = self._skill('weigh-evidence')
        self.assertIn('--type relationship --subtype biological --role child:p-…', weigh)
        self.assertNotIn('refuses `--type relationship`', weigh)

    def test_a_claim_a_playbook_drafts_is_never_accepted_by_the_command(self) -> None:
        # `fha claim new` accepts unless it is told otherwise, and only he accepts.
        shown = 0
        for path in self.SKILLS.glob('*/*.md'):
            text = re.sub(r'\\\n\s*', ' ', path.read_text(encoding='utf-8'))
            for command in re.findall(r'fha claim new [^\n`]+', text):
                shown += 1
                if command.startswith('fha claim new --from-file'):
                    # A file of drafts is always suggested, and one that asks
                    # for another status is refused (tests/test_claim_file.py).
                    self.assertNotIn('--status', command, f'{path.parent.name}/{path.name}')
                    continue
                self.assertIn('--status suggested', command, f'{path.parent.name}/{path.name}')
        self.assertGreater(shown, 5)

    def test_a_records_own_details_are_changed_by_the_command(self) -> None:
        # Its kind, title, citation, people and restricted marker.
        special = (self.SKILLS / 'process-source' / 'special-items.md').read_text(encoding='utf-8')
        self.assertIn('fha source set <s-id> --type', special)
        self.assertIn('fha source set-title <s-id>', special)
        self.assertIn('fha source set <s-id> --add-person', special)
        self.assertNotIn("fill the record's `people:`", special)
        recordings = self._skill('import-recordings')
        self.assertIn('fha source set <s-id> --citation', recordings)
        self.assertIn('fha source restrict <s-id>', recordings)
        self.assertIn('fha source restrict <s-id> --dry-run', self._skill('setup-interview'))

    def test_a_split_and_a_wrong_tie_are_put_right_by_the_command(self) -> None:
        text = self._skill('merge-identities')
        self.assertIn('fha claim <c-id> --persons p-… --dry-run', text)
        self.assertIn('fha source set <s-id> --remove-person <p-wrong> --add-person <p-right> --dry-run', text)
        self.assertIn('fha person relate <p-wrong> --remove <p-id> --dry-run', text)
        self.assertNotIn("move each claim's `persons:`/`roles:` entries", text)
        self.assertIn('fha person relate p-… --remove p-… --dry-run', self._skill('edit-site-page'))
        self.assertIn('fha person relate <p-id> --remove <p-id2> --dry-run', self._skill('research-next'))

    def test_a_pair_whose_places_need_checking_is_his_to_settle(self) -> None:
        # Called by the word `fha xref` prints, so a review meets it by name.
        text = self._skill('review-claims')
        self.assertIn(f'`{xref.MAY_DISAGREE}`', text)
        self.assertIn('ask whether both can be right', text)
        self.assertIn("when he isn't sure, leave it", text)


if __name__ == '__main__':
    unittest.main()
