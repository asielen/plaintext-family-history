"""
test_index.py - fha index: hypotheses/search_log parsing and indexing.

Covers the parser that extracts working answers (question entries, SPEC
§17b) and `## Research Log` entries from a person research file's markdown
body (SPEC §16) and from
notes/research-log.md (SPEC §16, multi-person/locality searches), and the
hooks that insert those rows into the hypotheses/search_log tables consumed
by report.py sections 5 and 7.

Also covers two hand-edit hardening contracts:
  - place `coords:` validation (a hand-edited empty/string/dict coords must
    degrade to NULL lat/lon with a warning, never crash the build or silently
    corrupt into lat='3'), and
  - claim persons:/roles:/place resolution through the alias map (TOOLING §3
    E004: `persons: ["[[Sam Rivera]]"]` joins to its person record; an
    unresolved name is an inert note-link, not a garbage row), identical in
    full build and incremental upsert.
"""

import argparse
import contextlib
import io
import json
import os
import sqlite3
import sys
import tempfile
import threading
import unittest
import unittest.mock
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import index
from _lib import (
    EXIT_CLEAN, EXIT_FAILURE, EXIT_WARNINGS, claim_is_own_vital,
    claim_role_pairs, join_claim_roles, open_index_db, parentage_parties,
    social_parties, spouse_parties, sqlite_cache_schema_status,
    vital_subjects,
)


_RESEARCH_MD_WELL_FORMED = '''---
id: P-aaaaaaaaaa
created: 2026-06-12
---

## Research Notes
Some notes.

## Open Questions

## Q: When did the family arrive?
- origin: agent
- status: open
- id: H-1111111111
- guess: Family arrived by 1869
- basis: railroad boom drew settlers
- verify: 1870 census

## Q: Who were Jane's parents?
- origin: human
- status: answered [[C-3333333333]]
- id: H-2222222222
- guess: Second guess
- basis: weak basis
- verify: county land records

## Research Log

- date: 2026-06-12
  question: "[H-1111111111] Family arrival in town"
  repository: example collection
  collection: "1870 census"
  terms: "Smith, town, 1870"
  result: nil

- date: 2026-06-14
  question: "parentage of Jane Doe"
  repository: example collection
  collection: "vitals"
  terms: "Jane Doe"
  result: "found [S-4444444444]"
'''

_RESEARCH_MD_NO_SECTIONS = '''---
id: P-bbbbbbbbbb
created: 2026-06-12
---

## Research Notes
Nothing else here.
'''

_NOTES_RESEARCH_LOG_MD = '''# Research Log (general)

- date: 2026-06-10
  question: "Hartley surname origin in county records"
  repository: example collection
  collection: "county land records"
  terms: "Hartley, county"
  result: nil

- date: 2026-06-11
  question: "[P-aaaaaaaaaa] specific person mention"
  repository: example collection
  collection: "newspapers"
  terms: "Smith"
  result: nil
'''


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')


class ParseMdListBlocksTests(unittest.TestCase):
    def test_blank_line_terminates_entry(self) -> None:
        section = index._extract_section_body(_RESEARCH_MD_WELL_FORMED, 'Research Log')
        entries = index._parse_md_list_blocks(section)
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0]['date'], '2026-06-12')
        self.assertEqual(entries[1]['date'], '2026-06-14')

    def test_missing_section_returns_empty(self) -> None:
        section = index._extract_section_body(_RESEARCH_MD_NO_SECTIONS, 'Research Log')
        self.assertEqual(section.strip(), '')
        self.assertEqual(index._parse_md_list_blocks(section), [])


class IndexPersonResearchTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.archive_root = Path(self._tmp.name)
        self.conn = sqlite3.connect(':memory:')
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(index._DDL)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_hypotheses_and_search_log_rows_inserted(self) -> None:
        path = self.archive_root / 'people' / 'smith__test_research_P-aaaaaaaaaa.md'
        _write(path, _RESEARCH_MD_WELL_FORMED)

        index._index_person(self.conn, path, self.archive_root)

        hyps = self.conn.execute(
            'SELECT * FROM hypotheses ORDER BY id'
        ).fetchall()
        self.assertEqual(len(hyps), 2)
        self.assertEqual(hyps[0]['id'], 'h-1111111111')
        self.assertEqual(hyps[0]['person_id'], 'p-aaaaaaaaaa')
        self.assertEqual(hyps[0]['status'], 'open')
        self.assertIsNone(hyps[0]['verified_claim'])

        # The second question is answered by C-3333333333; the C-id must be
        # extracted into verified_claim.
        self.assertEqual(hyps[1]['id'], 'h-2222222222')
        self.assertEqual(hyps[1]['verified_claim'], 'c-3333333333')

        logs = self.conn.execute(
            'SELECT * FROM search_log ORDER BY date'
        ).fetchall()
        self.assertEqual(len(logs), 2)
        self.assertEqual(logs[0]['person_id'], 'p-aaaaaaaaaa')
        self.assertEqual(logs[0]['result'], 'nil')
        self.assertIsNone(logs[0]['source_id'])

        # "found [S-4444444444]" must yield an extracted source_id.
        self.assertEqual(logs[1]['source_id'], 's-4444444444')
        self.assertIn(
            str(path.relative_to(self.archive_root)),
            (logs[1]['path'], logs[0]['path']),
        )

    def test_research_file_without_sections_inserts_nothing(self) -> None:
        path = self.archive_root / 'people' / 'jones__test_research_P-bbbbbbbbbb.md'
        _write(path, _RESEARCH_MD_NO_SECTIONS)

        index._index_person(self.conn, path, self.archive_root)

        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM hypotheses').fetchone()[0], 0)
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM search_log').fetchone()[0], 0)

    def test_profile_kind_file_indexes_neither_working_answers_nor_search_log(self) -> None:
        # SPEC §16 homes `## Open Questions` and `## Research Log` in the
        # research companion only: a profile carrying those headings (as
        # this shared fixture does) feeds neither table.
        path = self.archive_root / 'people' / 'jones__test_P-cccccccccc.md'
        _write(path, _RESEARCH_MD_WELL_FORMED.replace('P-aaaaaaaaaa', 'P-cccccccccc'))

        index._index_person(self.conn, path, self.archive_root)

        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM hypotheses').fetchone()[0], 0)
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM search_log').fetchone()[0], 0)

    def test_an_old_hypotheses_section_is_not_read(self) -> None:
        # The retired form: no tool reads it (`fha lint` W150 names it).
        path = self.archive_root / 'people' / 'stubs' / 'unknown__unknown_P-ffffffffff.md'
        _write(path, (
            '---\nid: P-ffffffffff\nname: unknown\nliving: unknown\n'
            'tier: stub\n---\n\n## Hypotheses\n\n'
            '- id: H-1010101010\n'
            '  hypothesis: "possible duplicate of P-dddddddddd"\n'
            '  origin: agent\n  status: open\n'
        ))

        index._index_person(self.conn, path, self.archive_root)

        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM hypotheses').fetchone()[0], 0)

_GENERATED_TIMELINE = (
    '<!-- GENERATED by fha views timeline on 2026-06-30'
    ' - do not edit; regenerate instead -->\n\n'
    '# Timeline: Marie Hartley\n\n- 1880 - birth: born in Fairview\n'
)

# The SPEC §16 research companion, exactly as `fha person promote` scaffolds it
# (_lib.RESEARCH_TEMPLATE_FALLBACK): an `id:` and a `created:` date, and no
# other person-record field. This is why `id:` cannot be the profile test.
_SCAFFOLDED_RESEARCH = (
    '---\nid: {pid}\ncreated: 2026-06-12\n---\n\n'
    '## Research Notes\n\nWorking notes.\n'
)


def _person_md(pid: str, name: str) -> str:
    """A person record carrying the SPEC §9 required set: id, name, living."""
    return (f'---\nid: {pid}\nname: {name}\nliving: false\nsex: F\n'
            f'tier: curated\n---\n\n# {name}\n\n## Biography\n\nHer life.\n')


class IndexPersonSurnameSuffixTests(unittest.TestCase):
    """Surname derivation is the third site issue #53 named. Index reads
    surname from the §13 filename slug when the file has already been
    renamed (its normal, documented path - `_index_person`'s docstring), so
    fixing the filename at the two writing sites (`_lib.stub_slug_name` /
    `lint._person_filename_parts`) already fixes what the index shows for
    every MINTED record - these tests confirm that.

    They also cover the fallback this fix adds: a hand-authored, not-yet-
    minted file (SPEC §10's legal pre-machine state) has no `__` filename
    slug yet, so `surname` now falls back to splitting `name:` with the same
    suffix-aware rule, rather than staying permanently None until the next
    `fha lint --fix-ids` rename.
    """

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.archive_root = Path(self._tmp.name)
        self.conn = sqlite3.connect(':memory:')
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(index._DDL)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _index_text(self, filename: str, text: str) -> None:
        path = self.archive_root / 'people' / filename
        _write(path, text)
        index._index_person(self.conn, path, self.archive_root)

    def _surname(self, pid: str) -> str | None:
        row = self.conn.execute(
            'SELECT surname FROM persons WHERE id=?', (pid,)).fetchone()
        return row['surname'] if row else None

    def test_minted_filename_with_suffix_reads_the_correct_surname(self) -> None:
        # The already-fixed filename (dodson__roy_eugene_jr_P-…) is what
        # `fha person new`/`fha stubs`/`--fix-ids` now write for issue #53 -
        # the index must read Dodson from it, not Jr.
        self._index_text(
            'dodson__roy_eugene_jr_P-1111111111.md',
            _person_md('P-1111111111', 'Roy Eugene Dodson Jr'))
        self.assertEqual(self._surname('p-1111111111'), 'Dodson')

    def test_hand_authored_suffixed_name_falls_back_to_the_name_field(self) -> None:
        # No `__` in the stem yet (SPEC §10 pre-machine state) - the fallback
        # must apply the same suffix rule, not read "Jr" as the surname.
        self._index_text(
            'Roy Eugene Dodson Jr.md',
            '---\nid: P-2222222222\nname: Roy Eugene Dodson Jr\nliving: false\n---\n\n'
            '# Roy Eugene Dodson Jr\n')
        self.assertEqual(self._surname('p-2222222222'), 'Dodson')

    def test_hand_authored_plain_name_still_falls_back_correctly(self) -> None:
        self._index_text(
            'Roy Eugene Dodson.md',
            '---\nid: P-3333333333\nname: Roy Eugene Dodson\nliving: false\n---\n\n'
            '# Roy Eugene Dodson\n')
        self.assertEqual(self._surname('p-3333333333'), 'Dodson')

    def test_hand_authored_mononym_stays_surname_less(self) -> None:
        # A single-token name (or a suffix with nothing real to attach to)
        # must NOT get a fabricated surname out of the fallback. Since PR
        # #285 the index stores '' - "no surname", the same value a
        # `__cher_P-….md` file and a `surname: ""` line give - rather than
        # None, which is kept for a record with no usable name.
        self._index_text(
            'Cher.md',
            '---\nid: P-4444444444\nname: Cher\nliving: false\n---\n\n# Cher\n')
        self.assertEqual(self._surname('p-4444444444'), '')


class IndexPersonKindTests(unittest.TestCase):
    """A person file's kind comes from its CONTENT, with the filename as a hint.

    SPEC §13's person grammar is
    `{primary_sort_name}__{given_names}[_{kind}]_{P-id}.md` and underscores
    inside given names are legal - so the optional kind slot and the last
    given-name segment are one and the same slot, and the grammar cannot
    separate them. `hartley__marie_timeline_P-…` is either a generated timeline
    or the profile of Marie Timeline Hartley. Reading it as a companion writes
    no `persons` row at all, which is silent data loss: the person is gone from
    `fha find`, every view, every count, the tree, the site, GEDCOM, WikiTree
    and every packet, while her file sits untouched on disk. Frontmatter that
    carries the SPEC §9 person fields settles it; a kind-suffixed name with no
    such frontmatter is the generated companion it looks like.
    """

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.archive_root = Path(self._tmp.name)
        self.conn = sqlite3.connect(':memory:')
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(index._DDL)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _index_text(self, filename: str, text: str) -> Path:
        path = self.archive_root / 'people' / filename
        _write(path, text)
        index._index_person(self.conn, path, self.archive_root)
        return path

    def _index(self, filename: str, pid: str) -> None:
        self._index_text(filename, _person_md(pid, 'Test Person'))

    def _kind_of(self, pid: str) -> str | None:
        row = self.conn.execute(
            'SELECT kind FROM person_files WHERE person_id=?', (pid,)).fetchone()
        return row['kind'] if row else None

    def test_given_name_containing_a_kind_word_is_still_a_profile(self) -> None:
        # A real person whose given names contain a companion kind word was
        # filed as a companion, so no persons row was written at all: absent
        # from `fha find`, from every view, and from every count, with nothing
        # to say why.
        self._index('mcindoe__timeline_marie_P-dddddddddd.md', 'P-dddddddddd')
        row = self.conn.execute(
            'SELECT id FROM persons WHERE id=?', ('p-dddddddddd',)).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(self._kind_of('p-dddddddddd'), 'profile')

    def test_generated_companion_is_still_a_companion(self) -> None:
        # The control that stops the content rule over-correcting: a real
        # generated view carries the GENERATED header and no frontmatter at
        # all, so it must stay a companion and must NOT mint a persons row of
        # its own beside the profile it was built from.
        self._index_text('mcindoe__marie_timeline_P-eeeeeeeeee.md', _GENERATED_TIMELINE)
        self.assertEqual(
            self.conn.execute('SELECT COUNT(*) FROM persons').fetchone()[0], 0)
        self.assertEqual(self._kind_of('p-eeeeeeeeee'), 'timeline')

    def test_scaffolded_research_companion_is_still_a_companion(self) -> None:
        # The research companion is the reason `id:` cannot be the test: it
        # carries one. Only the other two SPEC §9 required fields (name,
        # living) mark a file as a person record.
        self._index_text('mcindoe__marie_research_P-eeeeeeeeee.md',
                         _SCAFFOLDED_RESEARCH.format(pid='P-eeeeeeeeee'))
        self.assertEqual(
            self.conn.execute('SELECT COUNT(*) FROM persons').fetchone()[0], 0)
        self.assertEqual(self._kind_of('p-eeeeeeeeee'), 'research')

    def test_hand_edited_companion_carrying_person_frontmatter_is_a_profile(self) -> None:
        # The inverse error the same rule catches: a human who typed a real
        # person record into a file that happens to carry a companion name is
        # describing a person, and the archive must not swallow it.
        self._index('mcindoe__marie_timeline_P-ffffffffff.md', 'P-ffffffffff')
        self.assertIsNotNone(self.conn.execute(
            'SELECT id FROM persons WHERE id=?', ('p-ffffffffff',)).fetchone())
        self.assertEqual(self._kind_of('p-ffffffffff'), 'profile')

    def test_living_false_alone_still_marks_a_person_record(self) -> None:
        # `living: false` is the commonest value the field takes and is falsy
        # in Python: a truthiness test on the frontmatter would read a
        # long-dead ancestor's record as carrying nothing and lose her.
        self._index_text(
            'mcindoe__marie_timeline_P-gggggggggg.md',
            '---\nid: P-gggggggggg\nliving: false\n---\n\n# Marie\n')
        self.assertIsNotNone(self.conn.execute(
            'SELECT id FROM persons WHERE id=?', ('p-gggggggggg',)).fetchone())
        self.assertEqual(self._kind_of('p-gggggggggg'), 'profile')

    def test_sparse_profile_is_not_demoted(self) -> None:
        # Content only ever promotes a file TO a profile. A stub named as a
        # profile but carrying nothing but its id stays a profile - which is
        # what a stub is (SPEC §9, "frontmatter only, a permanent legitimate
        # state").
        self._index_text('mcindoe__marie_P-hhhhhhhhhh.md',
                         '---\nid: P-hhhhhhhhhh\n---\n\n# Marie\n')
        self.assertIsNotNone(self.conn.execute(
            'SELECT id FROM persons WHERE id=?', ('p-hhhhhhhhhh',)).fetchone())
        self.assertEqual(self._kind_of('p-hhhhhhhhhh'), 'profile')

    def test_person_record_is_never_marked_generated(self) -> None:
        # person_files.generated says "this file is machine output, regenerate
        # it". A hand-authored record whose id has not been minted yet (a legal
        # pre-machine state, SPEC §10) is not machine output.
        self._index_text('mcindoe__marie_timeline_P-jjjjjjjjjj.md',
                         '---\nname: Marie Timeline Mcindoe\nliving: false\n---\n\n# Marie\n')
        row = self.conn.execute(
            'SELECT kind, generated FROM person_files WHERE person_id=?',
            ('p-jjjjjjjjjj',)).fetchone()
        self.assertEqual(row['kind'], 'profile')
        self.assertEqual(row['generated'], 0)


class IndexPersonIdValidationTests(unittest.TestCase):
    """A `persons.id` that is not a valid Crockford ID joins to nothing.

    `claim_persons`, `relationships`, `citations` and every view key off the
    real ID, so a hand-typed `id: P-notanid` waved through by a `p-` prefix
    test produced a row that read as present in `persons` and was absent from
    every query built on it - the same invisibility as no row at all, minus the
    clue. `fha lint` E002 is what tells the human about the typo; the index
    falls back to the filename's ID, which is what the archive's existing
    `[[P-…]]` links already point at.
    """

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.archive_root = Path(self._tmp.name)
        self.conn = sqlite3.connect(':memory:')
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(index._DDL)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _index_text(self, filename: str, text: str) -> None:
        path = self.archive_root / 'people' / filename
        _write(path, text)
        index._index_person(self.conn, path, self.archive_root)

    def test_malformed_frontmatter_id_is_not_inserted(self) -> None:
        self._index_text(
            'smith__bad_id.md',
            '---\nid: P-notanid\nname: Bad Id Smith\nliving: false\n---\n\n# Bad\n')
        self.assertEqual(
            self.conn.execute(
                "SELECT COUNT(*) FROM persons WHERE id='p-notanid'").fetchone()[0], 0)
        self.assertEqual(
            self.conn.execute('SELECT COUNT(*) FROM persons').fetchone()[0], 0)
        self.assertEqual(
            self.conn.execute('SELECT COUNT(*) FROM person_files').fetchone()[0], 0)

    def test_template_placeholder_id_is_not_inserted(self) -> None:
        # `P-__________` is the shipped fill-me-in value in
        # archive-template/people/_TEMPLATE.person.md. Copied by hand and left
        # unminted it used to become a literal persons.id - and because the
        # upsert is INSERT OR REPLACE, every OTHER unminted copy in the archive
        # overwrote it in turn, so N hand-started people collapsed into one
        # unjoinable row.
        self._index_text(
            'smith__unminted.md',
            '---\nid: P-__________\nname: Unminted Smith\nliving: false\n---\n\n# U\n')
        self.assertEqual(
            self.conn.execute('SELECT COUNT(*) FROM persons').fetchone()[0], 0)

    def test_malformed_frontmatter_id_falls_back_to_the_filename_id(self) -> None:
        # The person is not lost over a typo: the filename's ID is the one the
        # rest of the archive already links to.
        self._index_text(
            'smith__bad_P-1234567890.md',
            '---\nid: P-notanid\nname: Bad Id Smith\nliving: false\n---\n\n# Bad\n')
        ids = [r['id'] for r in self.conn.execute('SELECT id FROM persons')]
        self.assertEqual(ids, ['p-1234567890'])

    def test_a_non_md_file_under_people_is_not_a_person_record(self) -> None:
        # SPEC §13 spells every person record `.md`. `parse_filename` reads the
        # companion-kind slot for `.md` only, so any other extension came back
        # with kind=None, which the fallback turned into 'profile': a stray
        # export dropped beside the record minted a nameless persons row - and
        # since the upsert is INSERT OR REPLACE, it overwrote the real person.
        real = self.archive_root / 'people' / 'hartley__thomas_P-de957bcda1.md'
        _write(real, _person_md('P-de957bcda1', 'Thomas Edward Hartley'))
        index._index_person(self.conn, real, self.archive_root)

        stray = self.archive_root / 'people' / 'hartley__thomas_timeline_P-de957bcda1.txt'
        _write(stray, 'a plain-text dump someone left here\n')
        index._index_person(self.conn, stray, self.archive_root)

        rows = self.conn.execute('SELECT name, path FROM persons').fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['name'], 'Thomas Edward Hartley')
        self.assertTrue(rows[0]['path'].endswith('.md'))
        paths = [r['path'] for r in self.conn.execute('SELECT path FROM person_files')]
        self.assertEqual(paths, [str(real.relative_to(self.archive_root))])


class PersonNamedLikeACompanionIsFindableTests(unittest.TestCase):
    """End to end: a person whose given names end in a companion kind word is
    in the index and `fha find` locates her.

    The unit tests above pin the row; this pins what the human actually does
    with it. Without the content rule these two women had no `persons` row, so
    `fha find` answered "not found" for a record sitting in the archive.
    """

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        folder = self.root / 'people' / '040 Test Couple'
        folder.mkdir(parents=True)
        (self.root / 'fha.yaml').write_text(
            'roots:\n  documents: documents\n', encoding='utf-8')
        _write(folder / 'hartley__marie_timeline_P-3kq9v8x2m1.md',
               _person_md('P-3kq9v8x2m1', 'Marie Timeline Hartley'))
        _write(folder / 'smith__anne_research_P-9x8m4k2q1v.md',
               _person_md('P-9x8m4k2q1v', 'Anne Research Smith'))
        # A curated person with her real generated companions beside her, so
        # the control travels through the full build too.
        _write(folder / 'hartley__thomas_P-de957bcda1.md',
               _person_md('P-de957bcda1', 'Thomas Edward Hartley'))
        _write(folder / 'hartley__thomas_timeline_P-de957bcda1.md', _GENERATED_TIMELINE)
        _write(folder / 'hartley__thomas_research_P-de957bcda1.md',
               _SCAFFOLDED_RESEARCH.format(pid='P-de957bcda1'))
        index.build_index(self.root, {})

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _persons(self) -> dict:
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        conn.row_factory = sqlite3.Row
        try:
            return {r['id']: r['name']
                    for r in conn.execute('SELECT id, name FROM persons')}
        finally:
            conn.close()

    def _find(self, query: str) -> str:
        import find as find_mod
        buf = io.StringIO()
        with redirect_stdout(buf), redirect_stderr(io.StringIO()):
            find_mod.run_find(query, self.root, {})
        return buf.getvalue()

    def test_timeline_named_profile_has_a_persons_row(self) -> None:
        self.assertEqual(self._persons().get('p-3kq9v8x2m1'), 'Marie Timeline Hartley')

    def test_research_named_profile_has_a_persons_row(self) -> None:
        self.assertEqual(self._persons().get('p-9x8m4k2q1v'), 'Anne Research Smith')

    def test_fha_find_locates_the_timeline_named_person(self) -> None:
        self.assertIn('Marie Timeline Hartley', self._find('P-3kq9v8x2m1'))

    def test_fha_find_locates_the_research_named_person(self) -> None:
        self.assertIn('Anne Research Smith', self._find('P-9x8m4k2q1v'))

    def test_generated_companions_still_mint_no_person(self) -> None:
        # Three person files for Thomas, one person. The count is the thing the
        # over-correction would break.
        self.assertEqual(sorted(self._persons()),
                         ['p-3kq9v8x2m1', 'p-9x8m4k2q1v', 'p-de957bcda1'])


class IndexNotesResearchLogTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.archive_root = Path(self._tmp.name)
        self.conn = sqlite3.connect(':memory:')
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(index._DDL)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_notes_research_log_indexed_without_person_scoping(self) -> None:
        _write(self.archive_root / 'notes' / 'research-log.md', _NOTES_RESEARCH_LOG_MD)

        index._index_notes(self.conn, self.archive_root)

        logs = self.conn.execute('SELECT * FROM search_log ORDER BY date').fetchall()
        self.assertEqual(len(logs), 2)
        # No explicit person reference -> person_id stays null.
        self.assertIsNone(logs[0]['person_id'])
        # Second entry's question explicitly references a P-id -> picked up.
        self.assertEqual(logs[1]['person_id'], 'p-aaaaaaaaaa')

    def test_research_log_keeps_the_years_a_search_covered(self) -> None:
        # A nil that says "1880/1890" stops the next session re-running that
        # search; one that says nothing covered whatever the collection held.
        _write(self.archive_root / 'notes' / 'research-log.md', """- date: 2026-07-01
  question: "Thomas Hartley death record"
  collection: "Kansas death index"
  years: 1880/1890
  result: nil

- date: 2026-07-02
  question: "Thomas Hartley death record"
  collection: "Breton County death register"
  years: "1911/1925"
  result: unavailable (the clerk's office was closed)

- date: 2026-07-03
  question: "Thomas Hartley death record"
  collection: "Kansas death index"
  result: requested (letter to the state archive)
""")

        index._index_notes(self.conn, self.archive_root)

        rows = self.conn.execute(
            'SELECT years, result FROM search_log ORDER BY date').fetchall()
        self.assertEqual(rows[0]['years'], '1880/1890')
        self.assertEqual(rows[1]['years'], '1911/1925')
        self.assertEqual(rows[1]['result'], "unavailable (the clerk's office was closed)")
        self.assertFalse(rows[2]['years'])
        self.assertEqual(rows[2]['result'], 'requested (letter to the state archive)')

    def test_absent_research_log_file_does_not_crash(self) -> None:
        (self.archive_root / 'notes').mkdir(parents=True)
        # No research-log.md present.
        index._index_notes(self.conn, self.archive_root)
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM search_log').fetchone()[0], 0)


class IndexCaptureLogTests(unittest.TestCase):
    """Capture-log rows (`notes/capture-log.jsonl`, SPEC §16b) must re-populate search_log on rebuild
    (a full rebuild drops and recreates the table, so a row `fha capture`
    wrote directly into index.sqlite would otherwise be lost)."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.archive_root = Path(self._tmp.name)
        self.conn = sqlite3.connect(':memory:')
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(index._DDL)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_capture_log_jsonl_rows_ingested(self) -> None:
        notes = self.archive_root / 'notes'
        notes.mkdir(parents=True)
        (notes / 'capture-log.jsonl').write_text(
            json.dumps({
                'date': '2024-01-01', 'question': 'Captured page',
                'repository': 'site.test', 'collection': '', 'terms': '',
                'result': 'staged inbox/page.notes.md', 'path': 'inbox/page.notes.md',
            }) + '\n',
            encoding='utf-8',
        )

        index._index_capture_log(self.conn, self.archive_root)

        rows = self.conn.execute('SELECT * FROM search_log').fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['question'], 'Captured page')
        self.assertEqual(rows[0]['path'], 'inbox/page.notes.md')
        self.assertIsNone(rows[0]['person_id'])
        self.assertIsNone(rows[0]['source_id'])

    def test_absent_capture_log_does_not_crash(self) -> None:
        index._index_capture_log(self.conn, self.archive_root)
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM search_log').fetchone()[0], 0)

    def test_malformed_capture_log_line_skipped(self) -> None:
        notes = self.archive_root / 'notes'
        notes.mkdir(parents=True)
        (notes / 'capture-log.jsonl').write_text('not json\n', encoding='utf-8')
        index._index_capture_log(self.conn, self.archive_root)
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM search_log').fetchone()[0], 0)


class IndexCitationsPacketOutputTests(unittest.TestCase):
    """fha packet's default out/ dir must not become a citation site, but a
    record tree's own legitimately-named 'out' subdirectory still must."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.archive_root = Path(self._tmp.name)
        self.conn = sqlite3.connect(':memory:')
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(index._DDL)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_root_level_out_dir_skipped(self) -> None:
        _write(self.archive_root / 'out' / 'packet_x' / 'profile.md', '[P-aaaaaaaaaa]\n')

        index._index_citations(self.conn, self.archive_root)

        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM citations').fetchone()[0], 0)

    def test_nested_out_directory_elsewhere_still_scanned(self) -> None:
        _write(self.archive_root / 'sources' / 'out' / 'note.md', '[P-aaaaaaaaaa]\n')

        index._index_citations(self.conn, self.archive_root)

        rows = self.conn.execute('SELECT token FROM citations').fetchall()
        self.assertEqual([r['token'] for r in rows], ['p-aaaaaaaaaa'])


class IndexPublicationOkTests(unittest.TestCase):
    """rights.publication_ok must be stored three-state: 1 (true), 0 (explicit
    false), NULL (absent). The shared exporter predicate COALESCE(publication_ok,
    1) = 0 - used by gedcom, wikitree, and site - only redacts on a stored 0, so
    folding an explicit false to NULL (the old behavior) would silently leak a
    source the human marked unpublishable."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.archive_root = Path(self._tmp.name)
        self.conn = sqlite3.connect(':memory:')
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(index._DDL)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _index(self, sid: str, rights_block: str) -> object:
        path = self.archive_root / 'sources' / 'other' / f'src_{sid}.md'
        _write(path, f'---\nid: {sid}\ntitle: Test\nsource_type: other\n{rights_block}---\n\n## Claims\n')
        index._index_source(self.conn, path, self.archive_root, {})
        return self.conn.execute(
            'SELECT publication_ok FROM sources WHERE id = ?', (sid.lower(),)
        ).fetchone()['publication_ok']

    def test_explicit_true_stored_as_one(self) -> None:
        self.assertEqual(self._index('S-aaaaaaaaaa', 'rights:\n  publication_ok: true\n'), 1)

    def test_explicit_false_stored_as_zero(self) -> None:
        self.assertEqual(self._index('S-bbbbbbbbbb', 'rights:\n  publication_ok: false\n'), 0)

    def test_absent_rights_stored_as_null(self) -> None:
        self.assertIsNone(self._index('S-cccccccccc', ''))

    def test_rights_without_publication_ok_stored_as_null(self) -> None:
        self.assertIsNone(self._index('S-dddddddddd', 'rights:\n  holder: family collection\n'))

    def test_incremental_upsert_matches_full_rebuild(self) -> None:
        # The three-state mapping must hold on the incremental path too - both
        # build_index and upsert_source go through _index_source, but verify
        # end-to-end that a publication_ok:false source stays 0 after an upsert.
        sid = 'S-eeeeeeeeee'
        path = self.archive_root / 'sources' / 'other' / f'src_{sid}.md'
        _write(path, f'---\nid: {sid}\ntitle: Test\nsource_type: other\nrights:\n  publication_ok: false\n---\n\n## Claims\n')
        index.build_index(self.archive_root, {})
        cache = self.archive_root / '.cache' / 'index.sqlite'
        conn = sqlite3.connect(str(cache))
        try:
            self.assertEqual(
                conn.execute('SELECT publication_ok FROM sources WHERE id=?', (sid.lower(),)).fetchone()[0], 0)
        finally:
            conn.close()
        index.upsert_source(self.archive_root, {}, sid.lower())
        conn = sqlite3.connect(str(cache))
        try:
            self.assertEqual(
                conn.execute('SELECT publication_ok FROM sources WHERE id=?', (sid.lower(),)).fetchone()[0], 0)
        finally:
            conn.close()


class WorkingAnswersFromQuestionsTests(unittest.TestCase):
    """SPEC §17a/b: a working answer is the question entry with a guess
    written in - `- id: h-…`, `- guess:`, `- basis:`, `- verify:` - in
    notes/questions.md or a research file's `## Open Questions`. The index
    builds `hypotheses` from those entries, with the people from `refs:`, so
    `fha find h-…` and the report's open-guesses count see them."""

    _QUESTIONS_MD = (
        '# Open Questions\n\n'
        "## Q: Who were Margaret Cole's parents?\n"
        '- origin: human\n'
        '- status: open\n'
        '- refs: [p-cd795c61e0, p-aaaaaaaaaa]\n'
        '- id: h-4f20aa91c3\n'
        '- guess: Daniel Cole and Ruth Ames of Easton, New York\n'
        '- basis: the only Cole household in Easton in 1850 with a Margaret\n'
        "- verify: Margaret's death certificate\n"
        '- context:\n'
        '  - 2026-06-12 (human): 1850 census checked\n\n'
        '## Q: When did the family reach Fairview?\n'
        '- origin: human\n'
        '- status: open\n'
        '- refs: [p-cd795c61e0]\n'
    )

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.archive_root = Path(self._tmp.name)
        for d in ('people', 'sources', 'notes'):
            (self.archive_root / d).mkdir(parents=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _rows(self):
        index.build_index(self.archive_root, {})
        conn = sqlite3.connect(str(self.archive_root / '.cache' / 'index.sqlite'))
        conn.row_factory = sqlite3.Row
        try:
            hyps = [dict(r) for r in conn.execute('SELECT * FROM hypotheses ORDER BY id')]
            people = sorted(tuple(r) for r in conn.execute(
                'SELECT hypothesis_id, person_id FROM hypothesis_persons'))
        finally:
            conn.close()
        return hyps, people

    def test_questions_md_entry_with_a_guess_is_a_working_answer(self) -> None:
        _write(self.archive_root / 'notes' / 'questions.md', self._QUESTIONS_MD)
        hyps, people = self._rows()
        # Only the entry with a guess; the plain question is not a working answer.
        self.assertEqual(len(hyps), 1)
        h = hyps[0]
        self.assertEqual(h['id'], 'h-4f20aa91c3')
        self.assertEqual(h['question'], "Who were Margaret Cole's parents?")
        self.assertEqual(h['guess'], 'Daniel Cole and Ruth Ames of Easton, New York')
        self.assertIn('1850', h['basis'])
        self.assertIn('death certificate', h['verify'])
        self.assertEqual(h['origin'], 'human')
        self.assertEqual(h['status'], 'open')
        self.assertEqual(h['path'], 'notes/questions.md')
        self.assertEqual(h['person_id'], 'p-cd795c61e0')
        self.assertEqual(people, [('h-4f20aa91c3', 'p-aaaaaaaaaa'),
                                  ('h-4f20aa91c3', 'p-cd795c61e0')])

    def test_research_file_open_question_with_a_guess_is_indexed(self) -> None:
        # A research file's question about its own person need not repeat
        # that person in refs: - the file says whose it is.
        _write(self.archive_root / 'people' / 'cole__margaret_research_p-cd795c61e0.md', (
            '---\nid: p-cd795c61e0\ncreated: 2026-06-01\n---\n\n'
            '## Open Questions\n\n'
            '## Q: Was she born in Easton?\n'
            '- origin: agent\n'
            '- status: resolved\n'
            '- id: h-5555555555\n'
            '- guess: yes, about 1841\n\n'
            '## Research Notes\n\nNothing yet.\n'
        ))
        hyps, people = self._rows()
        self.assertEqual(len(hyps), 1)
        self.assertEqual(hyps[0]['id'], 'h-5555555555')
        self.assertEqual(hyps[0]['person_id'], 'p-cd795c61e0')
        self.assertEqual(hyps[0]['status'], 'resolved')
        self.assertEqual(people, [('h-5555555555', 'p-cd795c61e0')])

    def test_reused_h_id_does_not_mix_two_entries_people(self) -> None:
        # SPEC §7 says an h-id is never reused (lint W146 names it). If one
        # is, one entry wins whole - never one guess shown with both people.
        _write(self.archive_root / 'people' / 'cole__margaret_research_p-cd795c61e0.md', (
            '---\nid: p-cd795c61e0\ncreated: 2026-06-01\n---\n\n'
            '## Open Questions\n\n'
            '## Q: Was she born in Easton?\n'
            '- status: open\n- id: h-4f20aa91c3\n- guess: yes\n'
        ))
        _write(self.archive_root / 'notes' / 'questions.md', self._QUESTIONS_MD)
        hyps, people = self._rows()
        self.assertEqual(len(hyps), 1)
        winner = hyps[0]
        if winner['path'] == 'notes/questions.md':
            expected = ['p-aaaaaaaaaa', 'p-cd795c61e0']
        else:
            expected = ['p-cd795c61e0']
            self.assertEqual(winner['guess'], 'yes')
        self.assertEqual([p for _h, p in people], expected)

    def test_old_hypotheses_list_is_still_read(self) -> None:
        path = self.archive_root / 'people' / 'smith__test_research_P-aaaaaaaaaa.md'
        _write(path, _RESEARCH_MD_WELL_FORMED)
        hyps, people = self._rows()
        self.assertEqual([h['id'] for h in hyps], ['h-1111111111', 'h-2222222222'])
        self.assertTrue(hyps[0]['guess'])
        self.assertEqual(people, [('h-1111111111', 'p-aaaaaaaaaa'),
                                  ('h-2222222222', 'p-aaaaaaaaaa')])


class FullRebuildIsOneStepTests(unittest.TestCase):
    """While a full rebuild runs (minutes on a big archive), and after one that
    was cut short, search still answers from the index as it was. The tables
    used to be emptied first, so `fha find Thomas` found nobody and `fha xref`
    had no pairs to offer, as if the archive held nothing."""

    ASKED = ('persons', 'sources', 'claims')

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = self.root / '.cache' / 'index.sqlite'
        for folder in ('people', 'sources/other', 'notes'):
            (self.root / folder).mkdir(parents=True)
        self.thomas = self.root / 'people' / 'hartley__thomas_p-aaaaaaaaaa.md'
        _write(self.thomas, '---\nid: p-aaaaaaaaaa\nname: Thomas Hartley\nliving: false\n---\n')
        _write(self.root / 'sources' / 'other' / 'letter_s-1111111111.md',
               '---\nid: s-1111111111\ntitle: A letter\nsource_type: other\n---\n\n## Claims\n')

    def seen(self) -> tuple[str, list[str]]:
        """What another command gets: whether it may use the index, and the names in it."""
        status, _detail = sqlite_cache_schema_status(self.db, index.INDEX_SCHEMA_VERSION, self.ASKED)
        if status != 'fresh':
            return status, []
        with contextlib.closing(sqlite3.connect(str(self.db))) as conn:
            return status, [name for (name,) in conn.execute('SELECT name FROM persons')]

    def rebuild(self, then) -> None:
        """A full rebuild that calls `then` once the people are in it."""
        real = index._index_source

        def look(*args, **kwargs):
            then()
            return real(*args, **kwargs)
        with unittest.mock.patch.object(index, '_index_source', look):
            index.build_index(self.root, {})

    def test_others_read_it_as_it_was_until_it_is_done(self) -> None:
        index.build_index(self.root, {})
        _write(self.thomas, self.thomas.read_text(encoding='utf-8').replace('Thomas', 'Tom'))
        during = []
        self.rebuild(lambda: during.append(self.seen()))
        self.assertEqual(during, [('fresh', ['Thomas Hartley'])])
        self.assertEqual(self.seen(), ('fresh', ['Tom Hartley']))

    def test_one_that_is_cut_short_leaves_it(self) -> None:
        index.build_index(self.root, {})

        def stop():
            raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.rebuild(stop)
        self.assertEqual(self.seen(), ('fresh', ['Thomas Hartley']))

    def test_it_waits_for_another_command_and_says_so(self) -> None:
        index.build_index(self.root, {})
        _write(self.thomas, self.thomas.read_text(encoding='utf-8').replace('Thomas', 'Tom'))
        other = sqlite3.connect(str(self.db), check_same_thread=False)
        self.addCleanup(other.close)
        other.execute('BEGIN IMMEDIATE')
        done = threading.Timer(1.5, other.rollback)
        done.start()
        with contextlib.redirect_stderr(io.StringIO()) as said:
            index.build_index(self.root, {})
        done.join()
        self.assertEqual(said.getvalue().count('Waiting for it to finish'), 1)
        self.assertEqual(self.seen(), ('fresh', ['Tom Hartley']))

    def test_no_index_yet_or_an_older_one_is_never_taken_for_an_empty_archive(self) -> None:
        self.db.parent.mkdir()
        for sql in ('', _OLD_SCHEMA_STAMP_SQL):
            with self.subTest(older=bool(sql)):
                self.db.unlink(missing_ok=True)
                with contextlib.closing(sqlite3.connect(str(self.db))) as conn:
                    conn.executescript(sql)
                during = []
                self.rebuild(lambda: during.append(self.seen()))
                self.assertEqual(during, [('old-schema', [])])
                self.assertEqual(self.seen(), ('fresh', ['Thomas Hartley']))


class FullRebuildClearsStaleRowsTests(unittest.TestCase):
    """A full rebuild must not leave stale hypotheses/search_log rows behind
    once an entry is removed from disk - index._TABLES already lists both
    tables, so build_index's drop+rebuild sequence should already cover this;
    this test exercises it end-to-end rather than just trusting the DDL list."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.archive_root = Path(self._tmp.name)
        (self.archive_root / 'people').mkdir(parents=True)
        (self.archive_root / 'sources').mkdir(parents=True)
        (self.archive_root / 'notes').mkdir(parents=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_removed_hypothesis_disappears_after_rebuild(self) -> None:
        path = self.archive_root / 'people' / 'smith__test_research_P-aaaaaaaaaa.md'
        _write(path, _RESEARCH_MD_WELL_FORMED)

        index.build_index(self.archive_root, {})

        cache = self.archive_root / '.cache' / 'index.sqlite'
        conn = sqlite3.connect(str(cache))
        try:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM hypotheses').fetchone()[0], 2)
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM search_log').fetchone()[0], 2)
        finally:
            conn.close()

        _write(path, _RESEARCH_MD_NO_SECTIONS.replace('P-bbbbbbbbbb', 'P-aaaaaaaaaa'))
        index.build_index(self.archive_root, {})

        conn = sqlite3.connect(str(cache))
        try:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM hypotheses').fetchone()[0], 0)
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM search_log').fetchone()[0], 0)
        finally:
            conn.close()

    def _research_log_questions(self, text: str) -> list:
        (self.archive_root / 'notes').mkdir(parents=True, exist_ok=True)
        (self.archive_root / 'notes' / 'research-log.md').write_text(text, encoding='utf-8')
        index.build_index(self.archive_root, {})
        conn = sqlite3.connect(str(self.archive_root / '.cache' / 'index.sqlite'))
        try:
            return sorted(r[0] for r in conn.execute('SELECT question FROM search_log'))
        finally:
            conn.close()

    def test_research_log_entries_under_every_heading_are_read(self) -> None:
        # A hand-kept log grouped under headings: every entry is a search she
        # ran, whichever heading it sits under - none may be dropped.
        got = self._research_log_questions(
            '# My searches\n\n## Hartley line\n\n'
            '- date: 2020-01-01\n  question: hartley one\n  result: nil\n\n'
            '## Cole line\n\n'
            '- date: 2021-01-01\n  question: cole one\n  result: nil\n')
        self.assertEqual(got, ['cole one', 'hartley one'])

    def test_a_capture_appended_after_another_section_is_read(self) -> None:
        # fha capture appends at the END of the file; a `## Research Log`
        # section followed by `## Ideas` must not hide the appended entry.
        got = self._research_log_questions(
            '## Research Log\n\n'
            '- date: 2020-01-01\n  question: by hand\n  result: nil\n\n'
            '## Ideas\n\nTry the county court.\n\n'
            '- date: 2026-11-16\n  question: "Captured page"\n'
            '  repository: site.test\n  result: staged inbox/p.notes.md\n')
        self.assertEqual(got, ['Captured page', 'by hand'])

    def test_capture_log_row_survives_full_rebuild(self) -> None:
        # A `fha capture` run writes the row straight into index.sqlite *and*
        # to notes/capture-log.jsonl. Simulate just the jsonl half here (the
        # part that must outlive a rebuild) and confirm build_index's
        # drop+rebuild of search_log re-ingests it rather than losing it.
        cache_dir = self.archive_root / '.cache'
        (self.archive_root / 'notes').mkdir(parents=True, exist_ok=True)
        (self.archive_root / 'notes' / 'capture-log.jsonl').write_text(
            json.dumps({
                'date': '2024-01-01', 'question': 'Captured page',
                'repository': 'site.test', 'collection': '', 'terms': '',
                'result': 'staged inbox/page.notes.md', 'path': 'inbox/page.notes.md',
            }) + '\n',
            encoding='utf-8',
        )

        index.build_index(self.archive_root, {})
        index.build_index(self.archive_root, {})  # a second rebuild must not duplicate-lose it

        conn = sqlite3.connect(str(cache_dir / 'index.sqlite'))
        try:
            rows = conn.execute('SELECT question, path FROM search_log').fetchall()
        finally:
            conn.close()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0], 'Captured page')


class PlaceCoordsTests(unittest.TestCase):
    """Hand-edited `coords:` must never kill or corrupt the index (bug: an
    empty `coords:` key crashed every `fha index`/`fha report` with a
    len(None) TypeError; a string value '39.8, -95.6' silently indexed as
    lat='3', lon='9'; a dict raised KeyError). Every bad shape stores NULLs
    plus one warning that names the place and the expected shape, and the
    build completes on the warnings exit path."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / 'places').mkdir(parents=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _build(self, places_yaml: str):
        (self.root / 'places' / 'places.yaml').write_text(places_yaml, encoding='utf-8')
        result = index.build_index(self.root, {})
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        conn.row_factory = sqlite3.Row
        try:
            rows = conn.execute('SELECT id, lat, lon FROM places ORDER BY id').fetchall()
        finally:
            conn.close()
        return result, rows

    def test_valid_coords_index_as_floats(self) -> None:
        result, rows = self._build(
            '- id: L-1111111111\n  name: Millbrook\n  coords: [41.786, -73.694]\n')
        self.assertEqual(len(rows), 1)
        self.assertAlmostEqual(rows[0]['lat'], 41.786)
        self.assertAlmostEqual(rows[0]['lon'], -73.694)
        self.assertEqual(result.exit_code, EXIT_CLEAN)
        self.assertEqual(result.messages, [])

    def test_numeric_string_coords_still_index(self) -> None:
        _, rows = self._build(
            '- id: L-1111111111\n  name: Millbrook\n  coords: ["41.786", "-73.694"]\n')
        self.assertAlmostEqual(rows[0]['lat'], 41.786)
        self.assertAlmostEqual(rows[0]['lon'], -73.694)

    def test_absent_coords_is_silent_null(self) -> None:
        result, rows = self._build('- id: L-1111111111\n  name: Millbrook\n')
        self.assertIsNone(rows[0]['lat'])
        self.assertIsNone(rows[0]['lon'])
        self.assertEqual(result.exit_code, EXIT_CLEAN)
        self.assertEqual(result.messages, [])

    def test_place_notes_land_in_text_search(self) -> None:
        # P2 codex finding (round 4, PR #31): text hits come only from
        # notes_fts, so an `fha places note` entry was undiscoverable by
        # search the moment it was written. Each place's notes get an fts
        # row under the registry's own path.
        self._build(
            '- id: L-1111111111\n  name: Millbrook\n'
            '  notes: |\n    Platted by the millwright cooperative in 1858.\n')
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        conn.row_factory = sqlite3.Row
        try:
            rows = conn.execute(
                "SELECT path FROM notes_fts WHERE notes_fts MATCH 'millwright'").fetchall()
        finally:
            conn.close()
        self.assertEqual([r['path'] for r in rows], ['places/places.yaml'])

    def test_place_note_text_hits_dedupe_to_one_registry_result(self) -> None:
        # Final-review finding (PR #31): every place's notes row shares the
        # path places/places.yaml, and the CLI text search appended each FTS
        # row as its own hit - a word appearing in two places' notes printed
        # the registry twice and then suppressed the honest file-scan hit.
        # One physical file, one hit.
        self._build(
            '- id: L-1111111111\n  name: Millbrook\n'
            '  notes: |\n    Platted by the millwright cooperative in 1858.\n'
            '- id: L-2222222222\n  name: Sawville\n'
            '  notes: |\n    The millwright families moved here in 1870.\n')
        from contextlib import redirect_stdout
        from tools import find as find_mod
        buf = io.StringIO()
        with redirect_stdout(buf):
            find_mod.run_find('millwright', self.root, {}, text_mode=True)
        self.assertEqual(buf.getvalue().count('places/places.yaml'), 1)

    def _assert_bad_shape(self, coords_line: str) -> None:
        result, rows = self._build(
            f'- id: L-1111111111\n  name: Millbrook\n{coords_line}')
        self.assertEqual(len(rows), 1, coords_line)
        self.assertIsNone(rows[0]['lat'], coords_line)
        self.assertIsNone(rows[0]['lon'], coords_line)
        # One warning naming the place and the expected shape reaches the
        # Result, and the build lands on the documented warnings exit (1).
        self.assertEqual(result.exit_code, EXIT_WARNINGS, coords_line)
        warning_texts = [m.text for m in result.messages]
        self.assertEqual(len(warning_texts), 1, coords_line)
        self.assertIn('Millbrook', warning_texts[0])
        self.assertIn('coords: [39.8, -95.6]', warning_texts[0])
        self.assertIn('fha index', warning_texts[0])

    def test_empty_coords_key_warns_and_stores_null(self) -> None:
        self._assert_bad_shape('  coords:\n')

    def test_string_coords_warn_never_corrupt(self) -> None:
        self._assert_bad_shape('  coords: "39.8, -95.6"\n')

    def test_dict_coords_warn(self) -> None:
        self._assert_bad_shape('  coords: {lat: 39.8, lon: -95.6}\n')

    def test_single_entry_coords_warn(self) -> None:
        self._assert_bad_shape('  coords: [39.8]\n')

    def test_non_numeric_pair_warns(self) -> None:
        self._assert_bad_shape('  coords: [north, south]\n')

    def _assert_out_of_range(self, coords_line: str) -> None:
        # Numeric but off the globe (a missing decimal, a swapped pair, or a
        # non-finite value): degrade to NULL coords + one range warning, never a
        # silently-stored bad pin.
        result, rows = self._build(
            f'- id: L-1111111111\n  name: Millbrook\n{coords_line}')
        self.assertEqual(len(rows), 1, coords_line)
        self.assertIsNone(rows[0]['lat'], coords_line)
        self.assertIsNone(rows[0]['lon'], coords_line)
        self.assertEqual(result.exit_code, EXIT_WARNINGS, coords_line)
        warning_texts = [m.text for m in result.messages]
        self.assertEqual(len(warning_texts), 1, coords_line)
        self.assertIn('Millbrook', warning_texts[0])
        self.assertIn('out of range', warning_texts[0])

    def test_missing_decimal_latitude_warns(self) -> None:
        self._assert_out_of_range('  coords: [398, -95.6]\n')   # 39.8 minus its dot

    def test_swapped_out_of_range_longitude_warns(self) -> None:
        self._assert_out_of_range('  coords: [0, 200]\n')

    def test_non_finite_coords_warn(self) -> None:
        self._assert_out_of_range('  coords: ["nan", "1000"]\n')


_RESOLUTION_PERSON = '''---
id: P-aaaaaaaaaa
name: Samuel Rivera
living: false
aliases: [P-aaaaaaaaaa, Sam Rivera]
---

# Samuel Rivera
'''

_RESOLUTION_SOURCE = '''---
id: S-1111111111
title: Birth certificate
source_type: vital-record
---

## Claims
```yaml
- id: C-1111111111
  value: "Sam born 1985"
  type: birth
  persons: ["[[P-aaaaaaaaaa|Sam]]"]
  status: accepted
  reviewed: 2026-01-01
  confidence: high
  place: "[[L-1111111111]]"
  corroborates: ["[[C-2222222222]]"]

- id: C-3333333333
  value: "Sam is the son of ..."
  type: relationship
  persons: ["[[Sam Rivera]]"]
  roles: {child: "[[Sam Rivera]]"}
  status: accepted
  reviewed: 2026-01-01
  confidence: high

- id: C-4444444444
  value: "an ambiguous witness"
  type: note
  persons: ["[[Pat Smith]]"]
  status: suggested
  confidence: low

- id: C-5555555555
  value: "a place by name"
  type: residence
  persons: [P-aaaaaaaaaa]
  status: suggested
  confidence: low
  place: Millbrook
```
'''

_AMBIGUOUS_PERSON = '''---
id: {pid}
name: Pat Smith
living: false
---

# Pat Smith
'''


class ClaimPersonResolutionTests(unittest.TestCase):
    """Claim persons:/roles:/place references resolve through the alias map
    the same way source frontmatter people: does (TOOLING §3 E004): wrapped
    IDs unwrap, unambiguous names land on their P-id, ambiguous or unknown
    names are inert (no row, no garbage). And CRITICALLY: the incremental
    upsert produces the exact rows the full rebuild does."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        _write(self.root / 'people' / 'rivera__samuel_P-aaaaaaaaaa.md', _RESOLUTION_PERSON)
        _write(self.root / 'people' / 'smith__pat_P-bbbbbbbbbb.md',
               _AMBIGUOUS_PERSON.format(pid='P-bbbbbbbbbb'))
        _write(self.root / 'people' / 'smith__pat_P-cccccccccc.md',
               _AMBIGUOUS_PERSON.format(pid='P-cccccccccc'))
        _write(self.root / 'sources' / 'birth_S-1111111111.md', _RESOLUTION_SOURCE)
        _write(self.root / 'places' / 'places.yaml',
               '- id: L-1111111111\n  name: Millbrook\n  coords: [41.786, -73.694]\n')

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _snapshot(self) -> dict:
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        conn.row_factory = sqlite3.Row
        try:
            return {
                'claim_persons': sorted(
                    tuple(r) for r in conn.execute(
                        'SELECT claim_id, person_id, position, role FROM claim_persons')),
                'claim_links': sorted(
                    tuple(r) for r in conn.execute(
                        'SELECT claim_id, rel, target_id FROM claim_links')),
                'places': {
                    r['id']: (r['place_id'], r['place_text']) for r in conn.execute(
                        'SELECT id, place_id, place_text FROM claims')},
            }
        finally:
            conn.close()

    def test_full_build_resolves_wrapped_ids_names_roles_places(self) -> None:
        index.build_index(self.root, {})
        snap = self._snapshot()

        # Wrapped bare ID `[[P-…|Sam]]` → the bare id.
        self.assertIn(('c-1111111111', 'p-aaaaaaaaaa', 0, None), snap['claim_persons'])
        # Name link `[[Sam Rivera]]` (an unambiguous person alias) → its P-id,
        # with the role resolved through the same map.
        self.assertIn(('c-3333333333', 'p-aaaaaaaaaa', 0, 'child'), snap['claim_persons'])
        # Ambiguous `[[Pat Smith]]` (two records) → inert: NO row, no garbage.
        c4 = [t for t in snap['claim_persons'] if t[0] == 'c-4444444444']
        self.assertEqual(c4, [])
        # No literal bracket garbage anywhere.
        self.assertFalse([t for t in snap['claim_persons'] if '[[' in t[1]])
        # Wrapped `[[C-…]]` corroborates target → bare c-id.
        self.assertIn(('c-1111111111', 'corroborates', 'c-2222222222'), snap['claim_links'])
        # place: wrapped L-id and registered place NAME both land on the L-id.
        self.assertEqual(snap['places']['c-1111111111'][0], 'l-1111111111')
        self.assertEqual(snap['places']['c-5555555555'][0], 'l-1111111111')

    def test_a_person_named_only_under_roles_is_kept_apart(self) -> None:
        # A living informant named under `roles:` but left out of `persons:`
        # (lint's W133) derives nothing, but a shared site must know the
        # record names her, or its words would publish (SPEC §21).
        role_only = ('- id: C-6666666666\n  value: "told by Pat"\n  type: occupation\n'
                     '  persons: [P-aaaaaaaaaa]\n'
                     '  roles: {subject: [P-aaaaaaaaaa], informant: [P-bbbbbbbbbb]}\n'
                     '  status: accepted\n')
        path = self.root / 'sources' / 'birth_S-1111111111.md'
        cut = _RESOLUTION_SOURCE.rindex('```')
        _write(path, _RESOLUTION_SOURCE[:cut] + '\n' + role_only + '```\n')

        def rows():
            conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
            try:
                return (sorted(conn.execute('SELECT claim_id, person_id, role FROM claim_role_people')),
                        list(conn.execute('SELECT person_id FROM claim_persons '
                                          "WHERE claim_id = 'c-6666666666'")))
            finally:
                conn.close()

        index.build_index(self.root, {})
        full = rows()
        self.assertEqual(full, ([('c-6666666666', 'p-bbbbbbbbbb', 'informant')],
                                [('p-aaaaaaaaaa',)]))
        self.assertEqual(index.upsert_source(self.root, {}, 's-1111111111'), 'indexed')
        self.assertEqual(rows(), full)
        _write(path, _RESOLUTION_SOURCE)
        self.assertEqual(index.upsert_source(self.root, {}, 's-1111111111'), 'indexed')
        self.assertEqual(rows()[0], [])

    def test_upsert_source_matches_full_build(self) -> None:
        # The symmetry contract (TOOLING §2): any discrepancy between the
        # incremental and full states is a bug in incremental, by definition.
        index.build_index(self.root, {})
        full = self._snapshot()
        status = index.upsert_source(self.root, {}, 's-1111111111')
        self.assertEqual(status, 'indexed')
        self.assertEqual(self._snapshot(), full)

    def test_upsert_source_does_not_reread_the_file_for_its_own_decode_check(self) -> None:
        # Audit finding: upsert_source used to read and UTF-8-decode the
        # upserted file THREE times - once via read_text_or_report, purely
        # to check decodability before its deletes (the text discarded),
        # once inside _index_source's own read_record call moments later
        # (the actual frontmatter/claims parse), and once more in
        # _index_citations_for_file's raw-line citation scan. The first two
        # are the SAME parse done twice for no reason and are now shared via
        # `rec=`; the third is a legitimate separate pass (a raw errors=
        # 'ignore' line scan for `[[...]]` tokens, run only after the fresh
        # alias map below has this source's own reinserted stems - genuinely
        # sequential, not the same call repeated) and is not touched here.
        # So the fixed count is 2, down from 3 - not 1. Spies on
        # Path.read_text itself (not read_record/read_text_or_report by
        # name) so the count is honest regardless of which function does
        # the actual disk read.
        index.build_index(self.root, {})
        target = self.root / 'sources' / 'birth_S-1111111111.md'
        calls: list[Path] = []
        real_read_text = Path.read_text

        def spy(self_path, *a, **kw):
            if self_path == target:
                calls.append(self_path)
            return real_read_text(self_path, *a, **kw)

        with unittest.mock.patch.object(Path, 'read_text', spy):
            status = index.upsert_source(self.root, {}, 's-1111111111')
        self.assertEqual(status, 'indexed')
        self.assertEqual(len(calls), 2, calls)


_ALIAS_CLASH_PERSON = '''---
id: P-aaaaaaaaaa
name: Ken Smith
living: false
---

# Ken Smith
'''

_ALIAS_CLASH_SOURCE_A = '''---
id: S-1111111111
title: Census page
source_type: census
people: ["[[Ken Smith]]"]
---

## Claims
```yaml
- id: C-1111111111
  value: "Ken Smith, farmer"
  type: occupation
  persons: ["[[Ken Smith]]"]
  status: accepted
  reviewed: 2026-01-01
```
'''

# The clashing record: a DIFFERENT source hand-aliased with the person's name.
_ALIAS_CLASH_SOURCE_B = '''---
id: S-2222222222
title: Folder of Ken Smith papers
source_type: other
aliases: [Ken Smith]
---

## Claims
'''


class UpsertAliasUniverseParityTests(unittest.TestCase):
    """Round-2 finding 8 (the r3a repro): full build and upsert must resolve
    claim/frontmatter names through the SAME alias universe (persons+places).

    The full build snapshots its map before any source is indexed; the upsert
    used to read the whole aliases table, where another source's hand alias
    'Ken Smith' clashed the person 'Ken Smith' out of the clash-aware map -
    so `fha index --source S-A` silently dropped the claim_persons and
    source_people rows the full build keeps, breaking the row-for-row
    equivalence contract. The ('P','L') filter in _resolve_map_from_aliases
    makes both maps identical by construction."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        _write(self.root / 'people' / 'smith__ken_P-aaaaaaaaaa.md', _ALIAS_CLASH_PERSON)
        _write(self.root / 'sources' / 'census_S-1111111111.md', _ALIAS_CLASH_SOURCE_A)
        _write(self.root / 'sources' / 'papers_S-2222222222.md', _ALIAS_CLASH_SOURCE_B)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _rows(self) -> dict:
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        try:
            return {
                'claim_persons': sorted(tuple(r) for r in conn.execute(
                    'SELECT claim_id, person_id, position, role FROM claim_persons')),
                'source_people': sorted(tuple(r) for r in conn.execute(
                    'SELECT source_id, person_id FROM source_people')),
            }
        finally:
            conn.close()

    def test_other_sources_alias_cannot_drop_rows_on_upsert(self) -> None:
        index.build_index(self.root, {})
        full = self._rows()
        # The full build resolves the name; prove the fixture actually
        # exercises the clash (a person row exists to lose).
        self.assertIn(('c-1111111111', 'p-aaaaaaaaaa', 0, None), full['claim_persons'])
        self.assertIn(('s-1111111111', 'p-aaaaaaaaaa'), full['source_people'])

        status = index.upsert_source(self.root, {}, 's-1111111111')
        self.assertEqual(status, 'indexed')
        self.assertEqual(self._rows(), full)

    def test_same_source_own_alias_boundary_still_works(self) -> None:
        # Boundary case: the upserted source ITSELF is aliased with the
        # person's name. Its own alias rows are deleted before the map is
        # built (full build never saw them either), so the name still
        # resolves to the person in both paths.
        _write(self.root / 'sources' / 'census_S-1111111111.md',
               _ALIAS_CLASH_SOURCE_A.replace(
                   'source_type: census\n',
                   'source_type: census\naliases: [Ken Smith]\n'))
        index.build_index(self.root, {})
        full = self._rows()
        self.assertIn(('c-1111111111', 'p-aaaaaaaaaa', 0, None), full['claim_persons'])
        status = index.upsert_source(self.root, {}, 's-1111111111')
        self.assertEqual(status, 'indexed')
        self.assertEqual(self._rows(), full)

    def test_citation_map_still_resolves_source_stems(self) -> None:
        # The scope guard's counterpart: the CITATION scan keeps the full
        # alias universe on purpose - a prose `[[Ken Smith]]` note-link to
        # the aliased source... is a clash here (person + source share the
        # string), but an unambiguous source stem must keep resolving.
        _write(self.root / 'sources' / 'papers_S-2222222222.md',
               _ALIAS_CLASH_SOURCE_B.replace('aliases: [Ken Smith]',
                                             'aliases: [ken-papers]')
               + '\nSee also [[ken-papers]].\n')
        index.build_index(self.root, {})
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        try:
            cites = list(conn.execute(
                "SELECT token FROM citations WHERE token='s-2222222222'"))
        finally:
            conn.close()
        self.assertTrue(cites, 'source stem citation should resolve via the full map')


class SourceRestrictedTests(unittest.TestCase):
    """The sources.restricted column must store 1 for ANY truthy `restricted:`
    value. The marker is open (SPEC §19): the typed values (`dna`,
    `by-request`) are the STRONGEST privacy markers - `by-request` never opens
    under any export flag - and the old narrow `in (True, 'true')` idiom
    flattened exactly those to 0 (unrestricted) in every SQL prefilter built
    on the column. Absent and explicit-false stay 0. The incremental upsert
    must agree with the full rebuild (TOOLING §2: any discrepancy is a bug in
    incremental, by definition)."""

    # restricted-line → expected column value. Keys are also used to build
    # distinct S-ids/paths, one source per case.
    CASES = [
        ('restricted: dna\n', 1),
        ('restricted: by-request\n', 1),
        ('restricted: true\n', 1),
        ('', 0),                       # absent → unrestricted
        ('restricted: false\n', 0),    # explicit false → unrestricted
    ]

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.sids = []
        for i, (line, _expected) in enumerate(self.CASES):
            sid = f's-{str(i) * 10}'
            self.sids.append(sid)
            _write(
                self.root / 'sources' / 'other' / f'src_{sid}.md',
                f'---\nid: {sid.upper()}\ntitle: Test {i}\n'
                f'source_type: other\n{line}---\n\n## Claims\n',
            )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _restricted_column(self) -> dict:
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        try:
            return dict(conn.execute('SELECT id, restricted FROM sources'))
        finally:
            conn.close()

    def test_full_build_stores_typed_values_as_restricted(self) -> None:
        index.build_index(self.root, {})
        got = self._restricted_column()
        for sid, (line, expected) in zip(self.sids, self.CASES):
            self.assertEqual(got[sid], expected, f'{line!r} on {sid}')

    def test_upsert_matches_full_build(self) -> None:
        # Upsert every source after the full build; the column must be
        # byte-identical to the full-rebuild state (both flow through
        # _index_source, but prove it end-to-end).
        index.build_index(self.root, {})
        full = self._restricted_column()
        for sid in self.sids:
            self.assertEqual(index.upsert_source(self.root, {}, sid), 'indexed')
        self.assertEqual(self._restricted_column(), full)


_COPY_SID = 'S-8c8c8c8c8c'
_COPY_SOURCE = '''---
id: {sid}
title: Household ledger, several entries
source_type: other
subtype: ledger
files:
  - file: documents/ledger/entry-a_{sid}.pdf
    role: entry
  - file: documents/ledger/entry-b_{sid}.pdf
    role: entry
    copy: b
  - file: documents/newspaper/clipping-c_{sid}.pdf
    role: clipping
    copy:
---

## Notes
One ledger, entries written months apart (#123).
'''


class SourceFilesCopyColumnTests(unittest.TestCase):
    """A `files:` entry may already set `copy: b`/`c`/`d` to distinguish
    same-day (or, per #123, same-item) file variants - the claim `asset:
    b-back` form (SPEC §8.4) pins a claim to exactly this role/copy pair, and
    the `source_files.copy` column (TOOLING §2) exists to carry it into the
    index. The file-inventory INSERT hard-coded that column to NULL instead
    of reading `f.get('copy')` off the frontmatter entry, so a record that
    correctly wrote `copy: b` still indexed as though it hadn't - the value
    never round-tripped, and nothing downstream (the site's file list, a
    workbench query) could tell the variants apart. Checked in both the full
    rebuild and the incremental upsert, since both flow through
    `_index_source` and must agree (TOOLING §2)."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        _write(
            self.root / 'sources' / 'ledger' / f'ledger_{_COPY_SID.lower()}.md',
            _COPY_SOURCE.format(sid=_COPY_SID),
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _copy_column(self) -> dict:
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        try:
            return dict(conn.execute(
                'SELECT path, copy FROM source_files WHERE source_id = ?',
                (_COPY_SID.lower(),)))
        finally:
            conn.close()

    def test_full_build_reads_copy_from_frontmatter(self) -> None:
        index.build_index(self.root, {})
        got = self._copy_column()
        self.assertEqual(
            got[f'documents/ledger/entry-b_{_COPY_SID}.pdf'], 'b')
        # A file with no `copy:` line must stay NULL, not inherit its sibling's.
        self.assertIsNone(
            got[f'documents/ledger/entry-a_{_COPY_SID}.pdf'])

    def test_blank_copy_is_null_not_the_string_none(self) -> None:
        # Codex review on PR #149: `copy:` shares the identical blank-vs-
        # absent shape date_edtf was fixed for - a bare `copy:` line with
        # nothing after the colon parses as YAML null, and `str(None)`
        # produces the literal text 'None' unless the null is caught before
        # the str() conversion. clipping-c writes the explicit-null form;
        # clipping-a (no `copy:` key at all) already covers the omitted form
        # in the assertion above - both must land as SQL NULL.
        index.build_index(self.root, {})
        got = self._copy_column()
        value = got[f'documents/newspaper/clipping-c_{_COPY_SID}.pdf']
        self.assertIsNone(value)
        self.assertNotEqual(value, 'None')

    def test_upsert_matches_full_build(self) -> None:
        index.build_index(self.root, {})
        full = self._copy_column()
        self.assertEqual(
            index.upsert_source(self.root, {}, _COPY_SID.lower()), 'indexed')
        self.assertEqual(self._copy_column(), full)


_DATE_SID = 'S-9d9d9d9d9d'
_DATE_SOURCE = '''---
id: {sid}
title: Household ledger, several entries
source_type: other
subtype: ledger
source_date: 1916-02/1916-06
files:
  - file: documents/ledger/entry-a_{sid}.pdf
    role: entry
    date: 1916-02-26
  - file: documents/ledger/entry-b_{sid}.pdf
    role: entry
    copy: b
    date: 1916-06-03
  - file: documents/ledger/entry-c_{sid}.pdf
    role: entry
  - file: documents/ledger/entry-d_{sid}.pdf
    role: entry
    date:
---

## Notes
One ledger, entries spanning months (#123).
'''


class SourceFilesDateColumnTests(unittest.TestCase):
    """SPEC §14 (#123): a `files:` entry may carry an optional per-file
    `date:` (EDTF) distinct from the source's own `source_date:` - for a
    source whose files are still facets of one piece of evidence (SPEC §7)
    but were not all created on the same day (a household ledger whose
    entries span months; a multi-page letter written across several
    sittings). TOOLING §2 added a matching `source_files.date_edtf` column,
    but until this fix `_index_source`'s file-inventory INSERT never read
    `f.get('date')` off the frontmatter entry at all, so the column stayed
    permanently NULL no matter what a record wrote - the same shape of bug
    PR #143 fixed for `copy:`, one field over. Checked in both the full
    rebuild and the incremental upsert (both flow through `_index_source`
    and must agree, TOOLING §2), and stored RAW/unvalidated, the same
    discipline `claims.date_edtf` already uses (index.py's claim INSERT:
    `str(claim.get('date', ''))`, no EDTF parsing at index time)."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        _write(
            self.root / 'sources' / 'ledger' / f'ledger_{_DATE_SID.lower()}.md',
            _DATE_SOURCE.format(sid=_DATE_SID),
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _date_column(self) -> dict:
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        try:
            return dict(conn.execute(
                'SELECT path, date_edtf FROM source_files WHERE source_id = ?',
                (_DATE_SID.lower(),)))
        finally:
            conn.close()

    def test_full_build_reads_date_from_frontmatter(self) -> None:
        index.build_index(self.root, {})
        got = self._date_column()
        self.assertEqual(
            got[f'documents/ledger/entry-a_{_DATE_SID}.pdf'], '1916-02-26')
        self.assertEqual(
            got[f'documents/ledger/entry-b_{_DATE_SID}.pdf'], '1916-06-03')
        # A file with no `date:` line must stay NULL, not inherit a sibling's
        # or fall back to the source's own `source_date:`.
        self.assertIsNone(
            got[f'documents/ledger/entry-c_{_DATE_SID}.pdf'])

    def test_blank_date_is_null_not_the_string_none(self) -> None:
        # Codex review on PR #149: a bare `date:` line with nothing after the
        # colon parses as YAML null, not an omitted key - `f.get('date', '')`
        # never sees its `''` default fire, and the pre-fix `str(f.get(
        # 'date', ''))` produced the literal four-character text 'None',
        # stored in date_edtf and rendered on the source page as though it
        # were a real date ('None · role: clipping'). clipping-d writes the
        # explicit-null form; entry-c (no `date:` key at all) already
        # covers the omitted form in the assertion above - both round-trip
        # forms must land as SQL NULL.
        index.build_index(self.root, {})
        got = self._date_column()
        value = got[f'documents/ledger/entry-d_{_DATE_SID}.pdf']
        self.assertIsNone(value)
        self.assertNotEqual(value, 'None')

    def test_upsert_matches_full_build(self) -> None:
        index.build_index(self.root, {})
        full = self._date_column()
        self.assertEqual(
            index.upsert_source(self.root, {}, _DATE_SID.lower()), 'indexed')
        self.assertEqual(self._date_column(), full)


_OLD_SCHEMA_STAMP_SQL = (
    "PRAGMA user_version=6;"
    "CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);"
    "INSERT INTO meta(key, value) VALUES ('schema_version', '6');"
    "CREATE TABLE persons(id TEXT, name TEXT, path TEXT);"
    "CREATE TABLE sources(id TEXT, title TEXT, path TEXT);"
    "CREATE TABLE claims(id TEXT, source_id TEXT);"
)


class IndexSchemaVersionBumpTests(unittest.TestCase):
    """#123: `source_files` gained a `date_edtf` column (TOOLING §2) with no
    matching `INDEX_SCHEMA_VERSION` bump at first - so a v6 `.cache/index.
    sqlite` built by yesterday's tools would read every row's `date_edtf` as
    NULL forever, indistinguishable from a file that genuinely carries no
    per-file `date:`, until a human happened to run a full `fha index` for
    some unrelated reason. Bumping the constant (6 -> 7) is what makes
    `sqlite_cache_schema_status` - the gate every incremental-write path
    checks before trusting a cache - call a v6-stamped cache 'old-schema' and
    refuse it, same rationale `_lib.py`'s own comment block already
    documents for the v2/v3/v4/v5 bumps. A hand-stamped v6 cache (schema_
    version='6' in `meta`, matching `PRAGMA user_version`) stands in for
    'whatever a pre-#123 `fha index` run actually wrote' - it does not need
    to reproduce every column of that shape, only the version marker every
    caller actually reads."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / '.cache').mkdir(parents=True)
        self.db_path = self.root / '.cache' / 'index.sqlite'
        conn = sqlite3.connect(str(self.db_path))
        conn.executescript(_OLD_SCHEMA_STAMP_SQL)
        conn.commit()
        conn.close()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_schema_version_is_current(self) -> None:
        # Pins the bump itself - a silent regression back to 6 or 7 would
        # defeat every check below without failing any of them on its own.
        # (#126 reopened bumped 7 -> 8, #266 8 -> 9 and PR #285 9 -> 10 - when
        # persons.surname stopped being read from file names - after this
        # class was written for the 6 -> 7 bump; see IndexSchemaVersionV8BumpTests
        # and IndexSchemaVersionV9BumpTests below. Plan 19 S3 bumped 14 -> 15 for
        # source_files.is_primary; the research log's `years:` bumped 15 -> 16;
        # event records (plan 20) bumped 16 -> 17; person_variants leaving out
        # a name marked private in another name field bumped 17 -> 18;
        # places.restricted bumped 18 -> 19; claims.value_org bumped 19 -> 20;
        # places.kind bumped 20 -> 21; record_privacy bumped 21 -> 22;
        # claim_role_people bumped 22 -> 23; claims.reviewed_by bumped 23 -> 24; the
        # reader fields, copies and names as written (SPEC §14, A.6) bumped 24 -> 25;
        # an index left empty by a rebuild that was cut short bumped 25 -> 26; the names each
        # file uses bumped 26 -> 27.)
        self.assertEqual(index.INDEX_SCHEMA_VERSION, 27)

    def test_v6_stamped_cache_reads_as_old_schema(self) -> None:
        status, _detail = sqlite_cache_schema_status(
            self.db_path, index.INDEX_SCHEMA_VERSION, ('persons', 'sources', 'claims'))
        self.assertEqual(status, 'old-schema')

    def test_upsert_refuses_the_stale_cache_instead_of_silently_missing_the_column(self) -> None:
        # A v6 cache lacks source_files.date_edtf outright. upsert_source must
        # refuse it up front (same as a genuinely-missing .sqlite file) rather
        # than either crashing on the missing column or - worse - silently
        # writing rows that skip it. The source file has to actually exist on
        # disk, or upsert_source answers 'not_found' before it ever reaches
        # the schema check this test targets.
        _write(
            self.root / 'sources' / 'other' / 'clip_s-1111111111.md',
            '---\nid: S-1111111111\ntitle: Clip\nsource_type: other\n---\n\n## Claims\n')
        status = index.upsert_source(self.root, {}, 's-1111111111')
        self.assertEqual(status, 'index_absent')

    def test_full_rebuild_replaces_the_old_shape_cleanly(self) -> None:
        # `fha index` (the fix a human is pointed at) must not merely refuse -
        # it has to actually produce the new column, populated, on top of a
        # cache that started out old-shaped.
        _write(
            self.root / 'sources' / 'other' / 'clip_s-1111111111.md',
            '---\nid: S-1111111111\ntitle: Clip\nsource_type: other\n'
            'files:\n  - file: documents/other/clip_S-1111111111.pdf\n'
            '    role: clipping\n    date: 1916-02-26\n---\n\n## Claims\n')
        index.build_index(self.root, {})
        conn = sqlite3.connect(str(self.db_path))
        try:
            row = conn.execute(
                'SELECT date_edtf FROM source_files WHERE source_id = ?',
                ('s-1111111111',)).fetchone()
        finally:
            conn.close()
        self.assertEqual(row[0], '1916-02-26')


_V7_SCHEMA_STAMP_SQL = (
    "PRAGMA user_version=7;"
    "CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);"
    "INSERT INTO meta(key, value) VALUES ('schema_version', '7');"
    "CREATE TABLE persons(id TEXT, name TEXT, path TEXT);"
    "CREATE TABLE sources(id TEXT, title TEXT, path TEXT);"
    "CREATE TABLE claims(id TEXT, source_id TEXT);"
    "CREATE TABLE relationships(person_id TEXT, rel TEXT, other_id TEXT, "
    "claim_id TEXT, date_start TEXT, date_end TEXT);"
)


class IndexSchemaVersionV8BumpTests(unittest.TestCase):
    """#126, reopened: `_derive_relationships`'s death branch now reads a
    zero-role, multi-person death claim as [] rather than None
    (`_lib.vital_subjects`), so it no longer closes every named relative's
    marriage - only nobody's. But a `relationships` row a v7-era `fha index`
    already wrote under the OLD rule (a living relative's marriage wrongly
    closed by a multi-person unroled death claim) sits in `.cache/index.
    sqlite` untouched by that fix: nothing about updating the TOOLS touches a
    record file's mtime or the path manifest, so the existing freshness check
    would read a v7 cache as current forever. Bumping `INDEX_SCHEMA_VERSION`
    (7 -> 8) is what makes `sqlite_cache_schema_status` - and `open_index_db`,
    which every index-reading tool calls before trusting a row - call a
    v7-stamped cache 'old-schema' and refuse it, same rationale `_lib.py`'s
    own comment block documents for the v2/v3/v4/v5/v7 bumps. A hand-stamped
    v7 cache (schema_version='7' in `meta`, matching `PRAGMA user_version`,
    with a `relationships` row shaped like the stale bug) stands in for
    'whatever a pre-#126-reopened `fha index` run actually wrote'."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / '.cache').mkdir(parents=True)
        self.db_path = self.root / '.cache' / 'index.sqlite'
        conn = sqlite3.connect(str(self.db_path))
        conn.executescript(_V7_SCHEMA_STAMP_SQL)
        # A `relationships` row shaped exactly like the bug this bump exists
        # to invalidate: a spouse edge closed by a death claim that (under
        # the OLD, pre-#126-reopened rule) treated a multi-person unroled
        # death as everyone's own death.
        conn.execute(
            "INSERT INTO relationships VALUES "
            "('P-1111111111', 'spouse', 'P-2222222222', 'C-3333333333', "
            "'1950', '1990')")
        conn.commit()
        conn.close()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_v7_stamped_cache_reads_as_old_schema(self) -> None:
        status, _detail = sqlite_cache_schema_status(
            self.db_path, index.INDEX_SCHEMA_VERSION,
            ('persons', 'sources', 'claims'))
        self.assertEqual(status, 'old-schema')

    def test_open_index_db_refuses_the_stale_v7_cache(self) -> None:
        # The real caller path (`fha serve`, `fha site`, `fha gedcom`, ...):
        # every index-reading tool opens the cache through `open_index_db`,
        # never `sqlite_cache_schema_status` directly. Confirms the schema
        # gate actually reaches them, not just the lower-level helper.
        conn = open_index_db(self.root, ('persons', 'sources', 'claims'),
                              strict=True)
        self.assertIsNone(conn)

    def test_full_rebuild_replaces_the_stale_relationships_row(self) -> None:
        # `fha index` (the fix a human is pointed at, and what `fha serve`
        # triggers automatically on a stale/missing cache - see serve.py)
        # must not merely refuse the v7 cache - it has to actually rebuild,
        # dropping the stale row rather than leaving it beside fresh ones.
        # A minimal archive (no claims at all) is enough: the OLD row must
        # not survive into the rebuilt table.
        index.build_index(self.root, {})
        conn = sqlite3.connect(str(self.db_path))
        try:
            rows = conn.execute('SELECT * FROM relationships').fetchall()
            version = conn.execute(
                "SELECT value FROM meta WHERE key='schema_version'").fetchone()
        finally:
            conn.close()
        self.assertEqual(rows, [])
        self.assertEqual(version[0], str(index.INDEX_SCHEMA_VERSION))


class IndexSchemaVersionOldStampTests(unittest.TestCase):
    """Each of these schema bumps changed which rows `fha index` writes, and
    updating the tools touches no record file, so only the bump makes every
    index-reading tool refuse an older cache until `fha index` runs:

    - 8 -> 9 (#266): `claim_persons.role` holds every role a person carries,
      so the mother listed as `informant:` before `parent:` gets her parent
      edge. A v8 cache's `relationships` came from the first role only.
    - 10 -> 11: a claim written `mother:` or `wife:` derives a family-tree
      edge. A v10 cache's `relationships` were built before that.
    - 11 -> 12 (SPEC §9, #304): a claim naming a merged person is written
      under the survivor. A v11 cache keeps those rows under the tombstone,
      off the survivor's timeline and tree.

    A cache stamped with each of those versions must read as old."""

    def test_each_old_stamp_is_refused(self) -> None:
        for version in (8, 10, 11):
            with self.subTest(version=version), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / '.cache').mkdir(parents=True)
                db_path = root / '.cache' / 'index.sqlite'
                conn = sqlite3.connect(str(db_path))
                conn.executescript(_V7_SCHEMA_STAMP_SQL.replace("'7'", f"'{version}'")
                                   .replace('user_version=7', f'user_version={version}'))
                conn.commit()
                conn.close()
                status, _detail = sqlite_cache_schema_status(
                    db_path, index.INDEX_SCHEMA_VERSION, ('persons', 'sources', 'claims'))
                self.assertEqual(status, 'old-schema')
                self.assertIsNone(open_index_db(
                    root, ('persons', 'sources', 'claims'), strict=True))


# ── Lookup indexes ────────────────────────────────────────────────────────────
#
# `fha site` asks "the claims on this source", "the people on this claim" and
# "the files of this source" once per page and once per claim. With no index
# on those columns every one of those questions read its whole table, and on
# an archive of ~3,000 sources that was most of a minute of the build. The
# indexes below are the fix; these tests pin that they exist, that an index
# built before them keeps working and gains them on its next write, and that
# SQLite actually uses them for the questions the site asks.

_LOOKUP_INDEXES = {
    'idx_claims_source_id': ('claims', 'source_id'),
    'idx_claims_place_id': ('claims', 'place_id'),
    'idx_claim_persons_claim_id': ('claim_persons', 'claim_id'),
    'idx_claim_persons_person_id': ('claim_persons', 'person_id'),
    'idx_source_files_source_id': ('source_files', 'source_id'),
    'idx_source_people_source_id': ('source_people', 'source_id'),
    'idx_source_people_person_id': ('source_people', 'person_id'),
    'idx_search_log_person_id': ('search_log', 'person_id'),
    'idx_persons_path': ('persons', 'path'),
    'idx_persons_merged_into': ('persons', 'merged_into'),
    'idx_person_files_path': ('person_files', 'path'),
    'idx_person_variants_person_id': ('person_variants', 'person_id'),
    'idx_person_face_tags_person_id': ('person_face_tags', 'person_id'),
    'idx_person_external_person_id': ('person_external', 'person_id'),
    'idx_sources_path': ('sources', 'path'),
    'idx_source_places_source_id': ('source_places', 'source_id'),
    'idx_source_places_place_id': ('source_places', 'place_id'),
    'idx_source_copies_source_id': ('source_copies', 'source_id'),
    'idx_source_named_as_source_id': ('source_named_as', 'source_id'),
    'idx_claim_role_people_claim_id': ('claim_role_people', 'claim_id'),
    'idx_claim_links_claim_id': ('claim_links', 'claim_id'),
    'idx_aliases_alias': ('aliases', 'alias'),
    'idx_aliases_canonical_id': ('aliases', 'canonical_id'),
    'idx_citations_path': ('citations', 'path'),
    'idx_citations_token': ('citations', 'token'),
    'idx_names_in_sources_source_id': ('names_in_sources', 'source_id'),
    'idx_names_in_links_path': ('names_in_links', 'path'),
    'idx_search_log_path': ('search_log', 'path'),
    'idx_hypotheses_path': ('hypotheses', 'path'),
    'idx_notes_fts_path': ('notes_fts_content', 'c0'),
    'idx_transcripts_fts_source_id': ('transcripts_fts_content', 'c0'),
    'idx_transcripts_fts_path': ('transcripts_fts_content', 'c1'),
}

_LOOKUP_PID = 'P-1a1a1a1a1a'
_LOOKUP_SID = 'S-1b1b1b1b1b'
_LOOKUP_PERSON = f'''---
id: {_LOOKUP_PID}
name: Ada Lookup
living: false
tier: curated
---

# Ada Lookup
'''
_LOOKUP_SOURCE = f'''---
id: {_LOOKUP_SID}
title: Parish register entry
source_type: church
people: ["[[{_LOOKUP_PID}]]"]
files:
  - file: documents/church/register-front_{_LOOKUP_SID}.jpg
    is_primary: true
  - file: documents/church/register-back_{_LOOKUP_SID}.jpg
    role: back
---

## Claims
```yaml
- id: C-1c1c1c1c1c
  value: "Ada baptized 1850"
  type: baptism
  persons: ["[[{_LOOKUP_PID}]]"]
  date: 1850
  status: accepted
  reviewed: 2026-01-01
  confidence: high
```
'''


def _write_lookup_archive(root: Path) -> None:
    _write(root / 'people' / f'lookup__ada_{_LOOKUP_PID}.md', _LOOKUP_PERSON)
    _write(root / 'sources' / 'church' / f'register_{_LOOKUP_SID}.md', _LOOKUP_SOURCE)


def _lookup_index_names(db_path: Path) -> set[str]:
    conn = sqlite3.connect(str(db_path))
    try:
        return {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index' AND name LIKE 'idx_%'")}
    finally:
        conn.close()


def _strip_lookup_indexes(db_path: Path) -> None:
    """Turn a freshly built index into one built before the lookup indexes
    existed: same schema version, same rows, no `idx_*` indexes."""
    conn = sqlite3.connect(str(db_path))
    try:
        for name in _LOOKUP_INDEXES:
            conn.execute(f'DROP INDEX IF EXISTS {name}')
        conn.commit()
    finally:
        conn.close()


class MainFileFlagTests(unittest.TestCase):
    """SPEC §14: `is_primary: true` marks a source's main file, and the
    index flags it."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _rows(self, files_block: str) -> dict:
        _write(self.root / 'sources' / 'church' / f'register_{_LOOKUP_SID}.md',
               f'---\nid: {_LOOKUP_SID}\ntitle: Register\nsource_type: church\n'
               f'{files_block}---\n\n## Claims\n```yaml\n```\n')
        with redirect_stdout(io.StringIO()):
            index.build_index(self.root, {})
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        try:
            return {r[0].rsplit('/', 1)[-1]: (r[1], r[2]) for r in conn.execute(
                'SELECT path, role, is_primary FROM source_files')}
        finally:
            conn.close()

    def test_is_primary_flags_the_main_file(self) -> None:
        rows = self._rows(
            'files:\n'
            f'  - file: documents/church/register-back_{_LOOKUP_SID}.jpg\n'
            '    role: back\n'
            f'  - file: documents/church/register_{_LOOKUP_SID}.jpg\n'
            '    is_primary: true\n')
        self.assertEqual(rows[f'register-back_{_LOOKUP_SID}.jpg'], ('back', 0))
        self.assertEqual(rows[f'register_{_LOOKUP_SID}.jpg'], ('', 1))

    def test_an_old_role_primary_is_not_read_as_the_mark(self) -> None:
        # `fha lint` W145 names it; the index does not guess.
        rows = self._rows(
            'files:\n'
            f'  - file: documents/church/register_{_LOOKUP_SID}.jpg\n'
            '    role: primary\n'
            f'  - file: documents/church/register-back_{_LOOKUP_SID}.jpg\n'
            '    role: back\n')
        self.assertEqual(rows[f'register_{_LOOKUP_SID}.jpg'][1], 0)


class LookupIndexUpgradeTests(unittest.TestCase):
    """The lookup indexes arrive without a schema-version bump. A bump would
    make every reading tool refuse an existing cache until `fha index` ran,
    and a cache without the indexes returns exactly the same rows, only more
    slowly - so it must keep reading as fresh, keep serving the site, and
    pick the indexes up the next time `fha index` (full or `--source`)
    writes to it. A reader never adds them itself: that write would move the
    cache's modified time past a record edited since, and hide that the
    cache is stale."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        _write_lookup_archive(self.root)
        self.db_path = self.root / '.cache' / 'index.sqlite'

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _build_old_cache(self) -> None:
        index.build_index(self.root, {})
        _strip_lookup_indexes(self.db_path)
        self.assertEqual(_lookup_index_names(self.db_path), set())

    def test_full_build_creates_every_lookup_index(self) -> None:
        index.build_index(self.root, {})
        self.assertEqual(_lookup_index_names(self.db_path), set(_LOOKUP_INDEXES))
        conn = sqlite3.connect(str(self.db_path))
        try:
            for name, (table, column) in _LOOKUP_INDEXES.items():
                cols = [r[2] for r in conn.execute(f'PRAGMA index_info({name})')]
                self.assertEqual(cols, [column], name)
                owner = conn.execute(
                    "SELECT tbl_name FROM sqlite_master WHERE name=?", (name,)).fetchone()
                self.assertEqual(owner[0], table, name)
        finally:
            conn.close()

    def test_cache_built_before_them_still_reads_as_fresh(self) -> None:
        self._build_old_cache()
        status, detail = sqlite_cache_schema_status(
            self.db_path, index.INDEX_SCHEMA_VERSION, ('persons', 'sources', 'claims'))
        self.assertEqual(status, 'fresh', detail)
        conn = open_index_db(self.root, ('persons', 'sources', 'claims'), strict=True)
        self.assertIsNotNone(conn)
        conn.close()

    def test_full_rebuild_of_an_old_cache_adds_them(self) -> None:
        self._build_old_cache()
        index.build_index(self.root, {})
        self.assertEqual(_lookup_index_names(self.db_path), set(_LOOKUP_INDEXES))

    def test_source_upsert_on_an_old_cache_adds_them(self) -> None:
        # `fha index --source` is the everyday write after `fha process` and
        # `fha claim`; it must upgrade the cache too, not only a full rebuild.
        self._build_old_cache()
        self.assertEqual(
            index.upsert_source(self.root, {}, _LOOKUP_SID.lower()), 'indexed')
        self.assertEqual(_lookup_index_names(self.db_path), set(_LOOKUP_INDEXES))

    def test_site_builds_from_an_old_cache_and_leaves_it_untouched(self) -> None:
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            'fha_site_lookup', ROOT / 'tools' / 'site.py')
        site = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(site)

        self._build_old_cache()
        before = self.db_path.stat().st_mtime_ns
        out = self.root / 'generated' / 'site'
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            res = site.run_site(self.root, out, linked=False)
        self.assertEqual(res['status'], 'ok', res['messages'])
        source_page = out / 'sources' / f'{_LOOKUP_SID.lower()}.html'
        self.assertTrue(source_page.exists(), sorted(p.name for p in out.rglob('*.html')))
        self.assertIn('Ada baptized 1850', source_page.read_text(encoding='utf-8'))
        # The reader neither added the indexes nor touched the file.
        self.assertEqual(_lookup_index_names(self.db_path), set())
        self.assertEqual(self.db_path.stat().st_mtime_ns, before)


class LookupIndexQueryPlanTests(unittest.TestCase):
    """SQLite uses the lookup indexes for the questions `fha site` asks per
    page and per claim. Without them each of these plans reads `SCAN <table>`
    - the whole table, once per source page, per claim and per person."""

    # (what the site asks, the SQL shape it asks it in, the index it must use)
    _HOT_QUERIES = (
        ('the claims on one source page',
         "SELECT id, type, value FROM claims c WHERE source_id = ? "
         "AND status = 'accepted' ORDER BY "
         "CASE WHEN date_min IS NULL OR date_min = '' THEN 1 ELSE 0 END, date_min ASC",
         'idx_claims_source_id'),
        ('the claims at one place (a place page and its gallery)',
         "SELECT c.id FROM claims c WHERE c.place_id IN (?) AND c.status = 'accepted'",
         'idx_claims_place_id'),
        ('the people one claim names',
         'SELECT person_id FROM claim_persons WHERE claim_id = ? ORDER BY position',
         'idx_claim_persons_claim_id'),
        ('the "does this claim name a living person" check',
         "SELECT 1 FROM claim_persons cp2 JOIN persons p ON cp2.person_id = p.id "
         "WHERE cp2.claim_id = ? AND p.living IN ('true','unknown')",
         'idx_claim_persons_claim_id'),
        ('the claims on one person page',
         "SELECT c.id, c.type FROM claim_persons cp JOIN claims c ON cp.claim_id = c.id "
         "WHERE cp.person_id = ? AND c.status = 'accepted'",
         'idx_claim_persons_person_id'),
        ('the files of one source',
         'SELECT path, role, copy, date_edtf FROM source_files WHERE source_id = ? '
         'ORDER BY rowid',
         'idx_source_files_source_id'),
        ('the sources that list one person',
         'SELECT source_id FROM source_people WHERE person_id = ?',
         'idx_source_people_person_id'),
        ('the people one source lists',
         'SELECT person_id FROM source_people WHERE source_id = ?',
         'idx_source_people_source_id'),
        ('the past searches for one lead (`fha report`)',
         'SELECT date, collection, repository, years, result FROM search_log '
         'WHERE person_id=? ORDER BY date DESC',
         'idx_search_log_person_id'),
    )

    def test_hot_lookups_use_an_index(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_lookup_archive(root)
            index.build_index(root, {})
            conn = sqlite3.connect(str(root / '.cache' / 'index.sqlite'))
            try:
                for what, sql, idx in self._HOT_QUERIES:
                    with self.subTest(what):
                        plan = ' | '.join(
                            r[-1] for r in conn.execute(
                                'EXPLAIN QUERY PLAN ' + sql, ('x',)))
                        self.assertRegex(plan, rf'USING (COVERING )?INDEX {idx}\b', plan)
            finally:
                conn.close()


_EXTRACT_SID = 'S-7a7a7a7a7a'
_EXTRACT_SOURCE = '''---
id: {sid}
title: County History
source_type: book
files:
  - file: documents/book/county-history_{low}.pdf
    is_primary: true
  - file: documents/book/county-history-extracted-text_{sid}.md
    role: extracted-text
    derived: true
---

## Notes
A fat county history.
'''
_EXTRACT_DUMP = '''# Extracted text - County History [{sid}]

[Page 1]
Ferdinand Hartley arrived in Marsh Creek in 1854.

[Page 2]
(no text layer on this page - read it with vision)
'''


class ExtractedTextIndexingTests(unittest.TestCase):
    """`fha source extract` promises `fha index` makes the dumped PDF text
    searchable. That promise is kept only if BOTH index paths feed a
    `role: extracted-text` companion's body into transcripts_fts - the full
    rebuild AND the incremental upsert, since JSON/workbench search reads text
    hits from that table. This is the symmetry contract (TOOLING §2): if the
    two paths disagree, incremental is wrong by definition."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        low = _EXTRACT_SID.lower()
        _write(self.root / 'sources' / 'book' / f'county-history_{low}.md',
               _EXTRACT_SOURCE.format(sid=_EXTRACT_SID, low=low))
        # The dump companion lives beside the PDF under documents/; only its
        # text body is indexed (the PDF itself is never read by the indexer).
        _write(self.root / 'documents' / 'book'
               / f'county-history-extracted-text_{_EXTRACT_SID}.md',
               _EXTRACT_DUMP.format(sid=_EXTRACT_SID))

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _transcript_rows(self) -> list:
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        try:
            return sorted(tuple(r) for r in conn.execute(
                'SELECT source_id, path FROM transcripts_fts'))
        finally:
            conn.close()

    def _matches(self, term: str) -> list:
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        try:
            return [r[0] for r in conn.execute(
                'SELECT source_id FROM transcripts_fts WHERE content MATCH ?', (term,))]
        finally:
            conn.close()

    def test_full_build_populates_transcripts_fts(self) -> None:
        index.build_index(self.root, {})
        rows = self._transcript_rows()
        self.assertEqual(rows, [(
            's-7a7a7a7a7a',
            f'documents/book/county-history-extracted-text_{_EXTRACT_SID}.md')])
        # The dumped text is searchable by a word from inside a page.
        self.assertEqual(self._matches('Marsh'), ['s-7a7a7a7a7a'])

    def test_malformed_utf8_companion_does_not_empty_the_index(self) -> None:
        # A non-UTF-8 extracted-text companion (hand-edited or corrupted) must NOT
        # abort the build. UnicodeDecodeError is a ValueError, not an OSError, so
        # without the guard it escapes and no full rebuild can finish. The
        # malformed dump is skipped; the source and the rest of the index survive.
        dump = (self.root / 'documents' / 'book'
                / f'county-history-extracted-text_{_EXTRACT_SID}.md')
        dump.write_bytes(b'\xff\xfe not valid utf-8 \x80\x81')
        index.build_index(self.root, {})            # must not raise
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        try:
            n_sources = conn.execute('SELECT COUNT(*) FROM sources').fetchone()[0]
            n_transcripts = conn.execute(
                'SELECT COUNT(*) FROM transcripts_fts').fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(n_sources, 1, 'the source is still indexed (index not emptied)')
        self.assertEqual(n_transcripts, 0, 'the malformed dump was skipped')

    def test_extracted_text_is_found_through_the_json_ranked_search(self) -> None:
        # The finding: transcripts_fts is populated, but the JSON/workbench
        # backend (find._ranked_search, behind search_json + serve.py) queried
        # only notes_fts - so `fha find --json` could not find extracted PDF
        # text even after `fha index`. It must query transcripts_fts too.
        import find
        index.build_index(self.root, {})
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        conn.row_factory = sqlite3.Row
        try:
            hits = find._ranked_search(conn, 'Marsh', ['text'], 20)
        finally:
            conn.close()
        text_hits = [h for h in hits if h['type'] == 'text']
        self.assertTrue(text_hits, hits)
        self.assertTrue(any('extracted-text' in h['detail'] for h in text_hits),
                        text_hits)

    def test_upsert_matches_full_build_and_never_duplicates(self) -> None:
        index.build_index(self.root, {})
        full = self._transcript_rows()
        status = index.upsert_source(self.root, {}, _EXTRACT_SID.lower())
        self.assertEqual(status, 'indexed')
        # Symmetric with the full build - and the upsert's DELETE-first step
        # means re-running it never leaves a duplicate transcript row.
        self.assertEqual(self._transcript_rows(), full)
        self.assertEqual(self._matches('Marsh'), ['s-7a7a7a7a7a'])


class RunIndexRootGuardTests(unittest.TestCase):
    """`fha index --root <non-archive>` must refuse (exit 3) and create
    NOTHING. Without the guard it globbed missing dirs, minted an empty
    .cache/index.sqlite inside ANY folder, and printed "Index rebuilt" with
    exit 0 - a typo'd --root produced a permanently-"successful" empty
    archive. A --root that does carry fha.yaml builds exactly as before."""

    def test_non_archive_root_refused_and_creates_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            err = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(err):
                rc = index._standalone_main(['--root', tmp])
            self.assertEqual(rc, EXIT_FAILURE)
            self.assertFalse((Path(tmp) / '.cache').exists())
            # Nothing else materialized either - the folder is untouched.
            self.assertEqual(list(Path(tmp).iterdir()), [])
            # The message names the cause (no fha.yaml) and the fix (--root
            # at the folder that contains it) - the next-step rule.
            self.assertIn('fha.yaml', err.getvalue())
            self.assertIn('--root', err.getvalue())

    def test_incremental_source_against_non_archive_also_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            err = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(err):
                rc = index._standalone_main(
                    ['--root', tmp, '--source', 'S-1111111111'])
            self.assertEqual(rc, EXIT_FAILURE)
            self.assertFalse((Path(tmp) / '.cache').exists())
            self.assertIn('fha.yaml', err.getvalue())

    def test_root_with_fha_yaml_builds_as_before(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'fha.yaml').write_text('roots: {}\n', encoding='utf-8')
            _write(root / 'sources' / 'other' / 'src_S-1111111111.md',
                   '---\nid: S-1111111111\ntitle: Test\nsource_type: other\n---\n\n## Claims\n')
            with redirect_stdout(io.StringIO()):
                rc = index._standalone_main(['--root', tmp])
            self.assertEqual(rc, EXIT_CLEAN)
            db = root / '.cache' / 'index.sqlite'
            self.assertTrue(db.is_file())
            conn = sqlite3.connect(str(db))
            try:
                self.assertEqual(
                    conn.execute('SELECT COUNT(*) FROM sources').fetchone()[0], 1)
            finally:
                conn.close()


_NEGATED_HUSBAND = '''---
id: P-hhhhhhhhhh
name: Henry Fowler
living: false
aliases: [P-hhhhhhhhhh, Henry Fowler]
---

# Henry Fowler
'''

_NEGATED_WIFE = '''---
id: P-wwwwwwwwww
name: Wilma Grant
living: false
aliases: [P-wwwwwwwwww, Wilma Grant]
---

# Wilma Grant
'''

# One source, two marriage claims: a real (positive) marriage between Henry and
# a third person, and an accepted but negated "they did NOT marry" claim between
# Henry and Wilma (SPEC §8.6: a researched negative). Only the positive one may
# mint spouse edges.
_NEGATED_MARRIAGE_SOURCE = '''---
id: S-9999999999
title: Marriage research
source_type: other
---

## Claims
```yaml
- id: C-1010101010
  value: "Henry married Rose, 1901"
  type: marriage
  persons: ["[[Henry Fowler]]", "[[Rose Kemp]]"]
  status: accepted
  reviewed: 2026-01-01
  date: 1901

- id: C-2020202020
  value: "Researched: Henry and Wilma did NOT marry"
  type: marriage
  persons: ["[[Henry Fowler]]", "[[Wilma Grant]]"]
  status: accepted
  reviewed: 2026-01-01
  negated: true
  evidence: negative
```
'''

_NEGATED_THIRD = '''---
id: P-rrrrrrrrrr
name: Rose Kemp
living: false
aliases: [P-rrrrrrrrrr, Rose Kemp]
---

# Rose Kemp
'''


class NegatedRelationshipDerivationTests(unittest.TestCase):
    """A negated relationship-bearing claim asserts the ABSENCE of a bond
    (SPEC §8.6: "we researched and it did NOT happen"). Even when accepted it
    must never become a graph edge, or a confirmed "these two did not marry"
    would mint phantom spouse edges that drive family views, relation answers,
    and Ahnentafel placement. The positive marriage in the same source must
    still derive normally, so the exclusion is scoped to `negated` alone."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        _write(self.root / 'people' / 'fowler__henry_P-hhhhhhhhhh.md', _NEGATED_HUSBAND)
        _write(self.root / 'people' / 'grant__wilma_P-wwwwwwwwww.md', _NEGATED_WIFE)
        _write(self.root / 'people' / 'kemp__rose_P-rrrrrrrrrr.md', _NEGATED_THIRD)
        _write(self.root / 'sources' / 'marriage_S-9999999999.md',
               _NEGATED_MARRIAGE_SOURCE)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _spouse_pairs(self) -> set:
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        try:
            return {
                tuple(sorted((p, o)))
                for p, o in conn.execute(
                    "SELECT person_id, other_id FROM relationships WHERE rel = 'spouse'")
            }
        finally:
            conn.close()

    def test_full_build_excludes_negated_marriage(self) -> None:
        index.build_index(self.root, {})
        pairs = self._spouse_pairs()
        # The positive marriage derives reciprocal spouse edges.
        self.assertIn(('p-hhhhhhhhhh', 'p-rrrrrrrrrr'), pairs)
        # The negated marriage produces NO spouse edge in either direction.
        self.assertNotIn(('p-hhhhhhhhhh', 'p-wwwwwwwwww'), pairs)
        self.assertFalse(
            any('p-wwwwwwwwww' in pair for pair in pairs),
            'negated marriage must not touch the relationships table')

    def test_upsert_source_matches_full_build(self) -> None:
        # Negation must be honored on the incremental path too, or `fha index
        # --source` would silently reintroduce the phantom edge (TOOLING §2).
        index.build_index(self.root, {})
        full = self._spouse_pairs()
        status = index.upsert_source(self.root, {}, 's-9999999999')
        self.assertEqual(status, 'indexed')
        self.assertEqual(self._spouse_pairs(), full)


def _scandir_denying(unreadable: Path):
    """An os.scandir stand-in that refuses to list `unreadable`.

    The fault goes in at `os.scandir` because `os.walk` resolves it at call
    time on every supported Python - that is what makes the `onerror` seam
    observable here. chmod cannot produce this: CI runs as root, which ignores
    mode bits, and Windows has no equivalent.

    What this deliberately does NOT rely on: that pathlib's `rglob` reaches the
    disk the same way. It does on 3.11/3.12/3.14, but NOT on 3.10
    (pathlib routes through an accessor object that bound `os.scandir` at
    import time, so a later patch is invisible) and not on 3.13. So the
    injection does not reproduce the pre-fix `rglob` behaviour on every version
    we support - a regression back to `rglob` is still caught everywhere, but
    on 3.10 it is caught by the warning going missing rather than by the
    folder reading as empty.
    """
    real_scandir = os.scandir
    target = unreadable.resolve()

    def scandir(path='.'):
        try:
            denied = Path(path).resolve() == target
        except (TypeError, ValueError, OSError):
            denied = False
        if denied:
            err = PermissionError(13, 'Permission denied')
            err.filename = str(path)
            raise err
        return real_scandir(path)

    return scandir


class UnreadableFolderBuildTests(unittest.TestCase):
    """A rebuild that could not read a folder must not report a clean build.

    `build_index` DROPS every table and refills them, so a folder that will
    not list does not merely go unindexed - the persons, claims and citations
    filed there disappear from search, timelines and exports. The rows are
    rebuildable (the index is a cache), but a build that says nothing has
    told the human nothing, and `fha report` prints these messages at session
    start where he actually looks."""

    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())
        self.folder = self.root / 'people' / '040 Hartley'
        self.folder.mkdir(parents=True)
        (self.root / 'fha.yaml').write_text(
            'roots:\n  documents: documents\n', encoding='utf-8')
        (self.folder / 'hartley__cur_P-aaaaaaaaaa.md').write_text(
            '---\nid: P-aaaaaaaaaa\nname: Cur Hartley\nliving: false\n'
            'tier: curated\n---\n\n## Biography\n\nx\n',
            encoding='utf-8')

    def test_build_warns_and_exits_1_naming_the_folder(self) -> None:
        clean = index.build_index(self.root, {})
        self.assertEqual(clean.exit_code, EXIT_CLEAN)
        self.assertEqual(clean['persons'], 1)

        with unittest.mock.patch('os.scandir', new=_scandir_denying(self.folder)):
            result = index.build_index(self.root, {})

        self.assertEqual(result.exit_code, EXIT_WARNINGS)
        self.assertEqual(result['persons'], 0)      # the folder went unread
        self.assertEqual(result['unreadable_dirs'], ['people/040 Hartley'])
        texts = [m.text for m in result.messages]
        self.assertTrue(any('could not be opened' in t for t in texts), texts)
        self.assertTrue(any('fha index' in t for t in texts), texts)
        # Report output can be committed, so it carries no local absolute path.
        self.assertFalse(any(str(self.root) in t for t in texts), texts)


_TRANSCRIPT_SID = 'S-6b6b6b6b6b'
_TRANSCRIPT_SOURCE = '''---
id: {sid}
title: Hand-drawn Harkness family chart
source_type: other
files:
  - file: documents/charts/harkness-chart_{low}.jpg
    role: front
  - file: documents/charts/harkness-chart-transcript_{sid}.md
    role: transcript
---

## Notes
Twenty-two pages of scan, and one page of somebody's patience.
'''
_TRANSCRIPT_TEXT = '''# Transcript - hand-drawn family chart [{sid}]

Rose Harkness, married 1871, mother of the bride.
'''


class TranscriptCompanionIndexingTests(unittest.TestCase):
    """A `role: transcript` companion is text about the evidence exactly as an
    `extracted-text` dump is, and must reach transcripts_fts the same way (#46).

    Until it did, an archive could hold a full, careful transcript of a scan and
    still answer `fha find --text` as though the scan were mute - the index
    loaded only `fha source extract`'s own dumps, so every transcript written by
    hand, by the import-recordings skill, or by the transcribe-source skill
    reading a picture and typing it out stayed outside the searchable surface.
    Both index paths are checked, because a contract honoured by the full
    rebuild and not by the incremental upsert is a contract that fails in
    ordinary use."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        low = _TRANSCRIPT_SID.lower()
        _write(self.root / 'sources' / 'other' / f'harkness-chart_{low}.md',
               _TRANSCRIPT_SOURCE.format(sid=_TRANSCRIPT_SID, low=low))
        _write(self.root / 'documents' / 'charts'
               / f'harkness-chart-transcript_{_TRANSCRIPT_SID}.md',
               _TRANSCRIPT_TEXT.format(sid=_TRANSCRIPT_SID))
        # The scan itself: never read by the indexer, present so the source
        # looks like the real thing (an image plus one page of typing).
        _write(self.root / 'documents' / 'charts' / f'harkness-chart_{low}.jpg',
               'not really a jpeg')

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _rows(self) -> list:
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        try:
            return sorted(tuple(r) for r in conn.execute(
                'SELECT source_id, path FROM transcripts_fts'))
        finally:
            conn.close()

    def test_full_build_loads_the_transcript_companion(self) -> None:
        index.build_index(self.root, {})
        self.assertEqual(self._rows(), [(
            's-6b6b6b6b6b',
            f'documents/charts/harkness-chart-transcript_{_TRANSCRIPT_SID}.md')])

    def test_upsert_matches_the_full_build(self) -> None:
        index.build_index(self.root, {})
        full = self._rows()
        self.assertEqual(
            index.upsert_source(self.root, {}, _TRANSCRIPT_SID.lower()), 'indexed')
        self.assertEqual(self._rows(), full)

    def test_the_name_on_the_chart_comes_back_from_a_text_search(self) -> None:
        # The round trip the issue asks for: a name written only on a scan,
        # typed out into a transcript companion, is returned by `fha find
        # --text` - and by the JSON/workbench backend, which reads text hits
        # from transcripts_fts alone and so had no other way to see it.
        import find
        index.build_index(self.root, {})
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        conn.row_factory = sqlite3.Row
        try:
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = find._find_text('Harkness', self.root, {}, conn)
            out = buf.getvalue()
            hits = find._ranked_search(conn, 'Harkness', ['text'], 20)
        finally:
            conn.close()
        self.assertEqual(code, EXIT_CLEAN)
        self.assertIn('harkness-chart-transcript', out)
        self.assertTrue(any('transcript' in h['detail'] for h in hits), hits)


# ── Marriage / divorce role scoping ──────────────────────────────────────────
#
# A marriage certificate names the couple AND both sets of parents - six people
# is the ordinary shape of a Vermont-style certificate, and listing all six in
# `persons:` is correct (`persons:` is "who the claim is about", SPEC §8.3).
# Only the two people in `roles: spouse:` married each other. Expanding
# `persons:` into a complete graph turns a father-in-law into a spouse.
#
# The rule these tests pin (TOOLING §197 - `type: marriage` yields reciprocal
# spouse edges, `date_end` backfilled from a divorce claim BETWEEN THE PAIR):
#   - `roles: spouse:` names the couple whenever it is present;
#   - exactly two persons and no roles map falls back to those two;
#   - more than two persons and no usable roles map emits NOTHING. Silence is
#     recoverable, a false marriage is not.

_MDR_HUS = 'P-h1h1h1h1h1'
_MDR_WIF = 'P-w2w2w2w2w2'
_MDR_HFA = 'P-f3f3f3f3f3'
_MDR_HMO = 'P-m4m4m4m4m4'
_MDR_WFA = 'P-f5f5f5f5f5'
_MDR_WMO = 'P-m6m6m6m6m6'

_MDR_ALL = [_MDR_HUS, _MDR_WIF, _MDR_HFA, _MDR_HMO, _MDR_WFA, _MDR_WMO]

_MDR_NAMES = {
    _MDR_HUS: 'Amos Prentice',
    _MDR_WIF: 'Clara Denby',
    _MDR_HFA: 'Reuben Prentice',
    _MDR_HMO: 'Hannah Prentice',
    _MDR_WFA: 'Silas Denby',
    _MDR_WMO: 'Martha Denby',
}


def _mdr_person(pid: str) -> str:
    name = _MDR_NAMES[pid]
    return (f'---\nid: {pid}\nname: {name}\nliving: false\n'
            f'aliases: [{pid}, {name}]\n---\n\n# {name}\n')


def _mdr_claim(cid: str, ctype: str, persons: list, date: str,
               spouse_roles: list = None, other_roles: dict = None) -> str:
    """One accepted marriage/divorce claim, with or without a `roles:` map.

    `other_roles` adds non-spouse role keys ({'parent': [P-…]}) so a claim can
    say outright that somebody it names was NOT a party to the marriage."""
    text = (f'- id: {cid}\n'
            f'  value: "{ctype} record"\n'
            f'  type: {ctype}\n'
            f'  persons: [{", ".join(persons)}]\n'
            f'  status: accepted\n'
            f'  reviewed: 2026-01-01\n'
            f'  date: {date}\n')
    if spouse_roles is not None or other_roles:
        text += '  roles:\n'
        if spouse_roles is not None:
            text += f'    spouse: [{", ".join(spouse_roles)}]\n'
        for role_name, who in (other_roles or {}).items():
            text += f'    {role_name}: [{", ".join(who)}]\n'
    return text


class MarriageRoleScopingTests(unittest.TestCase):
    """A marriage claim naming the couple plus both sets of parents must derive
    exactly one spouse pair - the couple - not a complete graph of all six."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        for pid in _MDR_ALL:
            _write(self.root / 'people' / f'p_{pid}.md', _mdr_person(pid))

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _write_source(self, claims: str) -> None:
        _write(self.root / 'sources' / 'marriage_S-7777777777.md',
               '---\nid: S-7777777777\ntitle: Marriage record\n'
               'source_type: vital-record\n---\n\n'
               f'## Claims\n```yaml\n{claims}```\n')

    def _spouse_edges(self) -> set:
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        try:
            return {
                (p, o) for p, o in conn.execute(
                    "SELECT person_id, other_id FROM relationships WHERE rel = 'spouse'")
            }
        finally:
            conn.close()

    def test_six_person_marriage_with_roles_derives_only_the_couple(self) -> None:
        # The reporter's actual claim shape: a certificate naming the couple and
        # both sets of parents. Six people, one marriage.
        self._write_source(_mdr_claim(
            'C-1111111111', 'marriage', _MDR_ALL, '1890',
            spouse_roles=[_MDR_HUS, _MDR_WIF]))
        index.build_index(self.root, {})
        edges = self._spouse_edges()
        self.assertEqual(
            edges,
            {(_MDR_HUS.lower(), _MDR_WIF.lower()),
             (_MDR_WIF.lower(), _MDR_HUS.lower())},
            'a six-person marriage certificate must derive exactly two directed '
            'spouse edges, between the couple named in roles: spouse:')

    def test_six_person_marriage_without_roles_emits_nothing(self) -> None:
        # No roles map and more than two people: the tool cannot know who
        # married whom, so it must not guess. Silence is recoverable; a false
        # marriage edge read out of `fha relate` is not. W125 tells the human.
        self._write_source(_mdr_claim(
            'C-1111111111', 'marriage', _MDR_ALL, '1890'))
        index.build_index(self.root, {})
        self.assertEqual(self._spouse_edges(), set(),
                         'more than two persons with no roles: map must emit no '
                         'spouse edges at all, never a guessed pairing')

    def test_two_person_marriage_without_roles_still_derives(self) -> None:
        # The overwhelmingly common case - it must not regress.
        self._write_source(_mdr_claim(
            'C-1111111111', 'marriage', [_MDR_HUS, _MDR_WIF], '1890'))
        index.build_index(self.root, {})
        self.assertEqual(
            self._spouse_edges(),
            {(_MDR_HUS.lower(), _MDR_WIF.lower()),
             (_MDR_WIF.lower(), _MDR_HUS.lower())})

    def test_partial_roles_map_falls_back_to_the_two_named_people(self) -> None:
        # A roles: map answers "who married whom" only when it names a couple.
        # One typo'd id, one spouse left out of persons:, one alias that stopped
        # resolving - each leaves a SINGLE resolvable spouse, which is not an
        # answer. Two people are named, so the ordinary two-person rule applies
        # exactly as it would with no roles: map at all. Treating a thin roles
        # map as authoritative would silently drop the edge from an ordinary
        # two-person marriage, and W125 could never catch it (it only speaks
        # above two people).
        self._write_source(_mdr_claim(
            'C-1111111111', 'marriage', [_MDR_HUS, _MDR_WIF], '1890',
            spouse_roles=[_MDR_HUS, 'P-zzzzzzzzzz']))
        index.build_index(self.root, {})
        self.assertEqual(
            self._spouse_edges(),
            {(_MDR_HUS.lower(), _MDR_WIF.lower()),
             (_MDR_WIF.lower(), _MDR_HUS.lower())},
            'a roles: map naming one resolvable spouse has not said who the '
            'couple were, so a two-person claim must still derive its pair')

    def test_roles_map_resolving_to_nobody_falls_back_to_the_two_named(self) -> None:
        # The same state one step further along: every id in the roles: map is
        # broken, so it resolves to nobody at all. Still two people named, still
        # the ordinary claim.
        self._write_source(_mdr_claim(
            'C-1111111111', 'marriage', [_MDR_HUS, _MDR_WIF], '1890',
            spouse_roles=['P-zzzzzzzzzz', 'P-yyyyyyyyyy']))
        index.build_index(self.root, {})
        self.assertEqual(
            self._spouse_edges(),
            {(_MDR_HUS.lower(), _MDR_WIF.lower()),
             (_MDR_WIF.lower(), _MDR_HUS.lower())})

    def test_six_person_marriage_with_one_id_roles_map_emits_nothing(self) -> None:
        # The fallback must not reach past two people. A thin roles: map on a
        # six-person certificate leaves the tool exactly where a missing one
        # does - unable to tell the couple from their parents - so it stays
        # silent and W125 does the talking.
        self._write_source(_mdr_claim(
            'C-1111111111', 'marriage', _MDR_ALL, '1890',
            spouse_roles=[_MDR_HUS]))
        index.build_index(self.root, {})
        self.assertEqual(self._spouse_edges(), set())

    def test_serial_roles_map_of_three_still_pairs_all_three(self) -> None:
        # A roles: map naming three or more spouses has answered the question -
        # serial marriages recorded on one claim - and keeps its full pairing.
        self._write_source(_mdr_claim(
            'C-1111111111', 'marriage', _MDR_ALL, '1890',
            spouse_roles=[_MDR_HUS, _MDR_WIF, _MDR_HMO]))
        index.build_index(self.root, {})
        trio = [_MDR_HUS.lower(), _MDR_WIF.lower(), _MDR_HMO.lower()]
        expected = {(a, b) for a in trio for b in trio if a != b}
        self.assertEqual(self._spouse_edges(), expected)

    def test_duplicate_persons_entry_never_marries_someone_to_himself(self) -> None:
        # `persons:` accepts a bare P-id and a name-link, and nothing stops both
        # from landing on the same person - `claim_persons` has no UNIQUE
        # constraint and stores one row per entry. Two rows for Amos meant two
        # "spouses", and the pairing loop married him to himself: a spouse edge
        # from a person to themselves, silent in lint (W125 cannot speak, there
        # is only one distinct person) and read back as fact by `fha relate`,
        # the family charts and the GEDCOM export.
        self._write_source(_mdr_claim(
            'C-1111111111', 'marriage',
            [_MDR_HUS, f'"[[{_MDR_NAMES[_MDR_HUS]}]]"'], '1890'))
        index.build_index(self.root, {})
        edges = self._spouse_edges()
        self.assertEqual(
            [e for e in edges if e[0] == e[1]], [],
            'nobody is married to themselves - a duplicate persons: entry must '
            'never become a spouse edge')
        # One distinct person is not a couple, so the claim derives nothing.
        self.assertEqual(edges, set())

    def test_duplicate_persons_entry_beside_a_real_spouse_derives_the_pair(self) -> None:
        # The same duplicate on an otherwise ordinary claim. Counted as three
        # entries the claim overshot the two-person fallback and derived
        # nothing; counted as the two PEOPLE it actually names, it is the
        # commonest shape there is and must derive its pair.
        self._write_source(_mdr_claim(
            'C-1111111111', 'marriage',
            [_MDR_HUS, f'"[[{_MDR_NAMES[_MDR_HUS]}]]"', _MDR_WIF], '1890'))
        index.build_index(self.root, {})
        self.assertEqual(
            self._spouse_edges(),
            {(_MDR_HUS.lower(), _MDR_WIF.lower()),
             (_MDR_WIF.lower(), _MDR_HUS.lower())})

    def test_explicit_non_spouse_role_is_never_married(self) -> None:
        # The two-person fallback exists for a claim that says nothing about
        # who married whom. This claim SAYS: one spouse, one parent. Pairing
        # them anyway contradicts the claim in its own words and marries a man
        # to his own father - the exact corruption the roles: scoping was added
        # to prevent, reached through the fallback instead.
        self._write_source(_mdr_claim(
            'C-1111111111', 'marriage', [_MDR_HUS, _MDR_HFA], '1890',
            spouse_roles=[_MDR_HUS], other_roles={'parent': [_MDR_HFA]}))
        index.build_index(self.root, {})
        self.assertEqual(
            self._spouse_edges(), set(),
            'a claim that calls someone a parent must never have them married '
            'to the person it calls a spouse')

    def test_insert_site_refuses_a_self_edge_even_when_handed_duplicates(self) -> None:
        # Belt and braces. `spouse_parties` dedupes, so this state is already
        # unreachable through it - but the insert sites are what actually write
        # the tree, and a self-marriage must be impossible there too, whatever
        # a future caller hands them.
        self._write_source(_mdr_claim(
            'C-1111111111', 'marriage', [_MDR_HUS, _MDR_WIF], '1890'))
        with unittest.mock.patch.object(
                index, 'spouse_parties',
                lambda _rows: [_MDR_HUS.lower(), _MDR_HUS.lower()]):
            index.build_index(self.root, {})
        self.assertEqual(self._spouse_edges(), set())

    def test_upsert_source_matches_full_build(self) -> None:
        # The incremental path re-derives relationships too; a fix applied to
        # build_index only would let `fha index --source` restore the false
        # edges (the full-rebuild / upsert symmetry pair).
        self._write_source(_mdr_claim(
            'C-1111111111', 'marriage', _MDR_ALL, '1890',
            spouse_roles=[_MDR_HUS, _MDR_WIF]))
        index.build_index(self.root, {})
        full = self._spouse_edges()
        status = index.upsert_source(self.root, {}, 's-7777777777')
        self.assertEqual(status, 'indexed')
        self.assertEqual(self._spouse_edges(), full)


class DivorceRoleScopingTests(unittest.TestCase):
    """A divorce claim ends a spouse edge rather than minting one, so the same
    unscoped pair loop corrupts differently: it closes OTHER people's real
    marriages. A divorce record naming the couple plus both sets of parents
    pairs each parent couple with itself - and those two are genuinely married,
    so the UPDATE lands and their marriage is recorded as ending on the
    couple's divorce date."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        for pid in _MDR_ALL:
            _write(self.root / 'people' / f'p_{pid}.md', _mdr_person(pid))

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _write_source(self, divorce_claim: str) -> None:
        # Two plain two-person marriages (the couple, and the husband's
        # parents), then the divorce under test. Both marriages derive
        # correctly through the two-person fallback, so anything wrong in the
        # result is the divorce branch alone.
        claims = (
            _mdr_claim('C-1111111111', 'marriage', [_MDR_HUS, _MDR_WIF], '1890')
            + _mdr_claim('C-2222222222', 'marriage', [_MDR_HFA, _MDR_HMO], '1860')
            + divorce_claim
        )
        _write(self.root / 'sources' / 'divorce_S-8888888888.md',
               '---\nid: S-8888888888\ntitle: Divorce record\n'
               'source_type: vital-record\n---\n\n'
               f'## Claims\n```yaml\n{claims}```\n')

    def _date_end(self, a: str, b: str):
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        try:
            row = conn.execute(
                "SELECT date_end FROM relationships WHERE rel = 'spouse' "
                'AND person_id = ? AND other_id = ?',
                (a.lower(), b.lower())).fetchone()
            self.assertIsNotNone(row, f'no spouse edge {a} -> {b}')
            return row[0]
        finally:
            conn.close()

    def test_six_person_divorce_with_roles_ends_only_the_couple(self) -> None:
        self._write_source(_mdr_claim(
            'C-3333333333', 'divorce', _MDR_ALL, '1900',
            spouse_roles=[_MDR_HUS, _MDR_WIF]))
        index.build_index(self.root, {})
        self.assertIsNotNone(self._date_end(_MDR_HUS, _MDR_WIF),
                             "the couple's own marriage must be closed by their divorce")
        self.assertIsNone(
            self._date_end(_MDR_HFA, _MDR_HMO),
            "the husband's parents were merely named on the certificate - their "
            'marriage must not be recorded as ending on their child\'s divorce date')
        self.assertIsNone(self._date_end(_MDR_HMO, _MDR_HFA))

    def test_six_person_divorce_without_roles_ends_nothing(self) -> None:
        self._write_source(_mdr_claim(
            'C-3333333333', 'divorce', _MDR_ALL, '1900'))
        index.build_index(self.root, {})
        self.assertIsNone(self._date_end(_MDR_HUS, _MDR_WIF),
                          'with no roles: map and six people the tool cannot know '
                          'whose marriage ended, so it must close none')
        self.assertIsNone(self._date_end(_MDR_HFA, _MDR_HMO))

    def test_two_person_divorce_with_partial_roles_still_ends_the_marriage(self) -> None:
        # The divorce branch reads the same rule, so it inherits the same
        # regression: a decree whose roles: map resolves to one person must not
        # leave a two-person divorce unable to close its own marriage.
        self._write_source(_mdr_claim(
            'C-3333333333', 'divorce', [_MDR_HUS, _MDR_WIF], '1900',
            spouse_roles=[_MDR_HUS, 'P-zzzzzzzzzz']))
        index.build_index(self.root, {})
        self.assertIsNotNone(
            self._date_end(_MDR_HUS, _MDR_WIF),
            'a roles: map naming one resolvable spouse has not said whose '
            'marriage ended, so the two named people still apply')
        self.assertIsNone(self._date_end(_MDR_HFA, _MDR_HMO))

    def test_two_person_divorce_without_roles_still_ends_the_marriage(self) -> None:
        self._write_source(_mdr_claim(
            'C-3333333333', 'divorce', [_MDR_HUS, _MDR_WIF], '1900'))
        index.build_index(self.root, {})
        self.assertIsNotNone(self._date_end(_MDR_HUS, _MDR_WIF))
        self.assertIsNone(self._date_end(_MDR_HFA, _MDR_HMO))

    def test_two_person_divorce_with_an_explicit_parent_role_ends_nothing(self) -> None:
        # The two-person fallback on the ending side. A decree naming the
        # husband and his father, calling one a spouse and the other a parent,
        # says plainly that these two were not the marriage - so closing an
        # edge between them (his parents' marriage, in the general case) is a
        # real marriage recorded as ending on the wrong date and by the wrong
        # decree.
        self._write_source(_mdr_claim(
            'C-3333333333', 'divorce', [_MDR_HFA, _MDR_HMO], '1900',
            spouse_roles=[_MDR_HFA], other_roles={'parent': [_MDR_HMO]}))
        index.build_index(self.root, {})
        self.assertIsNone(
            self._date_end(_MDR_HFA, _MDR_HMO),
            'a decree that calls one of its two people a parent has not said '
            "whose marriage ended, so it must not close anybody's")
        self.assertIsNone(self._date_end(_MDR_HMO, _MDR_HFA))


# ── Unreadable records (#62) ──────────────────────────────────────────────────

_U62_PERSON_A = 'P-aaaaaaaaaa'
_U62_PERSON_B = 'P-bbbbbbbbbb'
_U62_SID = 'S-1111111111'

_U62_SOURCE_HEAD = """---
id: {sid}
title: Marriage notice
source_type: newspaper
---

## Claims

```yaml
"""

_U62_GOOD_CLAIMS = """- id: C-1111111111
  type: marriage
  persons: [P-aaaaaaaaaa, P-bbbbbbbbbb]
  roles:
    spouse: [P-aaaaaaaaaa, P-bbbbbbbbbb]
  value: married 1871
  date: "1871"
  status: accepted
  reviewed: 2026-01-01
- id: C-2222222222
  type: residence
  persons: [P-aaaaaaaaaa]
  value: lived in Kansas
  status: accepted
  reviewed: 2026-01-01
```
"""

# The same two claims, with one line indented a space too far.  This is the
# ordinary way a hand-edit breaks a claims block: YAML refuses the whole list,
# so BOTH claims are lost, not only the mistyped one.
_U62_BROKEN_CLAIMS = _U62_GOOD_CLAIMS.replace(
    '  persons: [P-aaaaaaaaaa]\n', '   persons: [P-aaaaaaaaaa]\n')


class UnreadableRecordBuildTests(unittest.TestCase):
    """A claims block the build cannot parse must not vanish in silence (#62).

    `read_record` reports malformed YAML through `parse_errors` and hands back
    `claims: []`, so before this the block was simply dropped: `fha index`
    printed nothing and exited 0 while the claims - and every relationship edge
    derived from them - were gone from the index.  A field report of this cost
    16% of an archive's spouse edges (166 -> 140) with the tools reporting
    success throughout.

    The drop is correct and stays: YAML that will not parse cannot be indexed,
    and guessing at it would be worse than losing it.  What these tests pin is
    that the build SAYS so - naming the file, what the loss costs, and the way
    back - and ends on the documented warnings exit (TOOLING §1: 1 = warnings
    only) rather than a clean 0.  Warning and not error because `fha index`
    already exits 1 for the strictly worse case of a folder it could not open
    at all, and because the index it built is usable: the repair is in the
    human's own file, and `fha lint` (E010) is the command that names the spot.
    """

    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())
        (self.root / 'fha.yaml').write_text(
            'roots:\n  documents: documents\n', encoding='utf-8')
        (self.root / 'sources').mkdir()
        (self.root / 'people').mkdir()
        for pid, name in ((_U62_PERSON_A, 'Alice Hartley'),
                          (_U62_PERSON_B, 'Ben Hartley')):
            (self.root / 'people' / f'hartley__x_{pid}.md').write_text(
                f'---\nid: {pid}\nname: {name}\nliving: false\n'
                f'tier: curated\n---\n\n## Biography\n\nx\n',
                encoding='utf-8')
        self.source_path = self.root / 'sources' / f'notice_{_U62_SID}.md'

    def _write_source(self, claims_yaml: str) -> None:
        self.source_path.write_text(
            _U62_SOURCE_HEAD.format(sid=_U62_SID) + claims_yaml,
            encoding='utf-8')

    def _counts(self) -> tuple[int, int]:
        """(claims, spouse edges) as the index holds them - the two numbers
        issue #62 measured going 1 -> 0 and 2 -> 0."""
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        try:
            claims = conn.execute('SELECT count(*) FROM claims').fetchone()[0]
            spouse = conn.execute(
                "SELECT count(*) FROM relationships WHERE rel='spouse'"
            ).fetchone()[0]
        finally:
            conn.close()
        return claims, spouse

    def test_well_formed_claims_build_clean_and_silent(self) -> None:
        # The control, and the guard against new noise: an archive with nothing
        # wrong still exits 0 with an empty message list.
        self._write_source(_U62_GOOD_CLAIMS)
        result = index.build_index(self.root, {})
        self.assertEqual(result.exit_code, EXIT_CLEAN)
        self.assertEqual([m.text for m in result.messages], [])
        self.assertEqual(result['unreadable_records'], [])
        self.assertEqual(self._counts(), (2, 2))

    def test_malformed_claims_block_is_reported_and_exits_1(self) -> None:
        self._write_source(_U62_GOOD_CLAIMS)
        index.build_index(self.root, {})
        self.assertEqual(self._counts(), (2, 2))

        self._write_source(_U62_BROKEN_CLAIMS)
        result = index.build_index(self.root, {})

        # The claims are still dropped - that half was never the bug.
        self.assertEqual(self._counts(), (0, 0))
        self.assertEqual(result.exit_code, EXIT_WARNINGS)
        self.assertEqual(result['unreadable_records'],
                         [f'sources/notice_{_U62_SID}.md'])
        self.assertEqual(len(result.messages), 1)
        msg = result.messages[0]
        self.assertEqual(msg.level, 'warning')
        # read_record's own finding code, passed through rather than reinvented,
        # so index and lint never name one broken file two different ways.
        self.assertEqual(msg.code, 'E010')
        self.assertEqual(msg.path, f'sources/notice_{_U62_SID}.md')
        self.assertIn(f'notice_{_U62_SID}.md', msg.text)
        self.assertIn('claims could not be read', msg.text)
        self.assertIn('fha index', msg.text)      # the way back
        self.assertIn('E010', msg.text)           # where to see the same spot
        # Index output can end up in a committed `fha report`, so it carries no
        # local absolute path.
        self.assertNotIn(str(self.root), msg.text)
        # `fha report` writes these messages into a markdown bullet list, and
        # the worked example inside the parser's explanation is itself a YAML
        # list. It stays inside its own bullet only while every continuation
        # line is indented; unindented it reads as four more findings.
        for line in msg.text.splitlines()[1:]:
            self.assertTrue(line.startswith('  '), repr(line))

    def test_malformed_frontmatter_loses_the_whole_source_and_says_which(self) -> None:
        # The frontmatter half of the same silence: with no readable `id:` the
        # source never reaches the index at all, so the warning must not say
        # that only its claims were lost.
        self.source_path.write_text(
            f'---\nid: {_U62_SID}\n  title: Marriage notice\n---\n',
            encoding='utf-8')
        result = index.build_index(self.root, {})
        self.assertEqual(result.exit_code, EXIT_WARNINGS)
        self.assertEqual(result['sources'], 1)   # walked, but not indexed
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        try:
            self.assertEqual(
                conn.execute('SELECT count(*) FROM sources').fetchone()[0], 0)
        finally:
            conn.close()
        self.assertIn('not in the index at all', result.messages[0].text)

    def test_malformed_person_frontmatter_is_reported(self) -> None:
        # Symmetry: `_index_person` reads through the same `read_record`, and a
        # person whose frontmatter will not parse keeps its filename P-id and
        # indexes with name 'unknown' - present in the table, blank in every
        # query built on it.  That is worse than absent, and was equally silent.
        self._write_source(_U62_GOOD_CLAIMS)
        (self.root / 'people' / f'hartley__x_{_U62_PERSON_A}.md').write_text(
            f'---\nid: {_U62_PERSON_A}\nname: Alice Hartley\n living: false\n---\n',
            encoding='utf-8')
        result = index.build_index(self.root, {})
        self.assertEqual(result.exit_code, EXIT_WARNINGS)
        self.assertEqual(result['unreadable_records'],
                         [f'people/hartley__x_{_U62_PERSON_A}.md'])
        self.assertIn('frontmatter could not be read', result.messages[0].text)

    def test_upsert_reports_the_same_block_as_the_full_rebuild(self) -> None:
        # Full rebuild and incremental upsert must answer identically: the
        # upsert DELETEs the source's claim rows first, so it can lose a claims
        # block exactly as silently.
        self._write_source(_U62_GOOD_CLAIMS)
        index.build_index(self.root, {})
        self.assertEqual(self._counts(), (2, 2))

        self._write_source(_U62_BROKEN_CLAIMS)
        collected: list[tuple[str, str, str]] = []
        status = index.upsert_source(
            self.root, {}, _U62_SID.lower(),
            index._parse_error_recorder(collected, self.root),
        )
        self.assertEqual(status, 'indexed')
        self.assertEqual(self._counts(), (0, 0))
        self.assertEqual(len(collected), 1)
        rel, code, text = collected[0]
        self.assertEqual(rel, f'sources/notice_{_U62_SID}.md')
        self.assertEqual(code, 'E010')
        self.assertIn('claims could not be read', text)

    def test_cli_prints_the_warning_and_returns_1(self) -> None:
        self._write_source(_U62_BROKEN_CLAIMS)
        args = argparse.Namespace(root=str(self.root), source=None, verbose=False)
        err = io.StringIO()
        with redirect_stdout(io.StringIO()), redirect_stderr(err):
            code = index._run_index(args)
        self.assertEqual(code, EXIT_WARNINGS)
        self.assertIn('WARNING:', err.getvalue())
        self.assertIn(f'notice_{_U62_SID}.md', err.getvalue())

    def test_cli_source_mode_prints_the_warning_and_returns_1(self) -> None:
        self._write_source(_U62_GOOD_CLAIMS)
        index.build_index(self.root, {})
        self._write_source(_U62_BROKEN_CLAIMS)
        args = argparse.Namespace(
            root=str(self.root), source=_U62_SID, verbose=False)
        err = io.StringIO()
        with redirect_stdout(io.StringIO()), redirect_stderr(err):
            code = index._run_index(args)
        self.assertEqual(code, EXIT_WARNINGS)
        self.assertIn(f'notice_{_U62_SID}.md', err.getvalue())

    def test_cli_stays_clean_and_quiet_on_a_good_archive(self) -> None:
        self._write_source(_U62_GOOD_CLAIMS)
        args = argparse.Namespace(root=str(self.root), source=None, verbose=False)
        err = io.StringIO()
        with redirect_stdout(io.StringIO()), redirect_stderr(err):
            code = index._run_index(args)
        self.assertEqual(code, EXIT_CLEAN)
        self.assertEqual(err.getvalue(), '')

if __name__ == '__main__':
    unittest.main()


class UndecodableFileBuildTests(unittest.TestCase):
    """A file that is not UTF-8 must not take the whole index down (#62 class).

    Sibling of `UnreadableRecordBuildTests`, found by sweeping for the same
    shape.  Three reads in this module - each note, `notes/research-log.md`,
    and the old capture log - guarded only `except OSError`.
    `UnicodeDecodeError` is a **ValueError**, not an OSError, so a file saved in
    the machine's own codepage sailed straight past the guard and out of
    `build_index`: an unhandled traceback, and NOTHING indexed at all.  Strictly
    worse than the silent drop #62 was filed for, and reachable by writing one
    note in a Windows editor - cp1252 is its default, and the names this archive
    is full of (Krakow, Muller, nee) are exactly the bytes that differ.

    That the codebase already knew is what makes it a miss rather than an
    oversight: the `dump_text` read in this same file catches
    `UnicodeDecodeError` by name.  Three siblings never got the same treatment.

    Pinned here: the build survives, the rest of the archive still indexes, the
    file is named with what its loss costs, and the run ends on the documented
    warnings exit rather than 0 or a crash.  The file is never rewritten - it is
    the human's, and it is not damaged, only encoded differently.
    """

    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())
        (self.root / 'fha.yaml').write_text(
            'roots:\n  documents: documents\n', encoding='utf-8')
        (self.root / 'notes').mkdir()
        (self.root / 'sources').mkdir()
        (self.root / 'people').mkdir()

    def _cp1252(self, rel: str) -> Path:
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes('# Note\n\nGrandma in Krak\u00f3w, n\u00e9e M\u00fcller.\n'.encode('cp1252'))
        return p

    def test_a_cp1252_note_does_not_crash_the_build(self) -> None:
        self._cp1252('notes/research.md')
        result = index.build_index(self.root, {'roots': {'documents': 'documents'}})
        self.assertEqual(1, result.exit_code,
                         'a file that will not decode is a warning, not a clean run')

    def test_the_rest_of_the_archive_still_indexes(self) -> None:
        self._cp1252('notes/research.md')
        (self.root / 'notes' / 'good.md').write_text(
            '# Good\n\nfindable words here\n', encoding='utf-8')
        index.build_index(self.root, {'roots': {'documents': 'documents'}})
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        try:
            rows = conn.execute(
                "SELECT count(*) FROM notes_fts WHERE content LIKE '%findable%'"
            ).fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(1, rows,
                         'one undecodable note must not cost the notes that DO decode')

    def test_the_message_names_the_file_and_the_loss(self) -> None:
        self._cp1252('notes/research.md')
        result = index.build_index(self.root, {'roots': {'documents': 'documents'}})
        text = '\n'.join(m.text for m in result.messages)
        self.assertIn('notes/research.md', text)
        self.assertIn('UTF-8', text)
        self.assertNotIn(str(self.root), text,
                         'a local absolute path has no business in a committed report')

    def test_an_undecodable_research_log_is_reported(self) -> None:
        self._cp1252('notes/research-log.md')
        result = index.build_index(self.root, {'roots': {'documents': 'documents'}})
        self.assertEqual(1, result.exit_code)
        self.assertIn('research-log.md',
                      '\n'.join(m.text for m in result.messages))

    def test_an_undecodable_capture_log_is_reported(self) -> None:
        self._cp1252('notes/capture-log.jsonl')
        result = index.build_index(self.root, {'roots': {'documents': 'documents'}})
        self.assertEqual(1, result.exit_code)
        self.assertIn('capture-log.jsonl',
                      '\n'.join(m.text for m in result.messages))

    def test_the_file_is_never_rewritten(self) -> None:
        p = self._cp1252('notes/research.md')
        before = p.read_bytes()
        index.build_index(self.root, {'roots': {'documents': 'documents'}})
        self.assertEqual(before, p.read_bytes(),
                         'the note is the human\'s and is not damaged - never touch it')

    def test_a_clean_archive_still_exits_zero(self) -> None:
        (self.root / 'notes' / 'fine.md').write_text('# Fine\n\nwords\n', encoding='utf-8')
        result = index.build_index(self.root, {'roots': {'documents': 'documents'}})
        self.assertEqual(0, result.exit_code, 'no new noise on a clean archive')


# ── Birth-claim parentage (issue #71) ────────────────────────────────────────
#
# A birth record is the most natural place an archive ever states parentage:
# "born to X and Y". `_derive_relationships` did not read `type: birth` at all,
# so that parentage never reached the pedigree - the child had no parents in
# the tree, the Ahnentafel walk saw nothing, and no warning was raised.
#
# The rule these tests pin (TOOLING §197, `_lib.parentage_parties`):
#   - `roles:` naming a child and a parent derives the edge pair, exactly as an
#     equivalent `relationship` claim does - reciprocal, one row per claim;
#   - NO usable `roles:` map derives NOTHING, at any person count. Unlike
#     marriage there is no safe two-person fallback: parentage is directed, so
#     `[P-a, P-b]` never says which of them was born, and the second person on
#     a birth record is as often an informant as a parent;
#   - only `accepted`, non-negated claims derive, like every other type.
# Nothing here is silent in the archive: `fha lint` W126 reports every birth
# claim this rule leaves without an edge (tests/test_lint.py).

_BIRTH_CHILD = 'P-c1c1c1c1c1'
_BIRTH_FATHER = 'P-f2f2f2f2f2'
_BIRTH_MOTHER = 'P-m3m3m3m3m3'
_BIRTH_OTHER = 'P-p4p4p4p4p4'

_BIRTH_NAMES = {
    _BIRTH_CHILD: 'Sam Rivera',
    _BIRTH_FATHER: 'Luis Rivera',
    _BIRTH_MOTHER: 'Ana Rivera',
    _BIRTH_OTHER: 'Doctor Pike',
}


class BirthClaimParentageTests(unittest.TestCase):
    """Parentage stated on a `birth` claim's `roles:` map becomes a pedigree
    edge; parentage merely implied by the `persons:` list never does."""

    SID = 'S-8888888888'

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        for pid, name in _BIRTH_NAMES.items():
            _write(self.root / 'people' / f'p_{pid}.md',
                   f'---\nid: {pid}\nname: {name}\nliving: false\n'
                   f'aliases: [{pid}, {name}]\n---\n\n# {name}\n')

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _source_path(self) -> Path:
        return self.root / 'sources' / f'birth_{self.SID.lower()}.md'

    def _write_claims(self, claims: str) -> None:
        _write(self._source_path(),
               f'---\nid: {self.SID}\ntitle: Certificate of live birth\n'
               'source_type: vital-record\n---\n\n'
               f'## Claims\n```yaml\n{claims}```\n')

    @staticmethod
    def _claim(cid: str, ctype: str, persons: list, roles: str = '',
               status: str = 'accepted', negated: bool = False) -> str:
        return (f'- value: "born 17 April 1902"\n'
                f'  id: {cid}\n'
                f'  type: {ctype}\n'
                f'  persons: [{", ".join(persons)}]\n'
                f'  status: {status}\n'
                f'  reviewed: 2026-01-01\n'
                f'  confidence: high\n'
                f'  date: 1902-04-17\n'
                + ('  negated: true\n' if negated else '')
                + roles)

    def _edges(self) -> set:
        """Every parent/child edge in the built index, as (person, rel, other)."""
        return {(p, r, o) for p, r, o, _cid in self._edge_rows()}

    def _edge_rows(self) -> list:
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        try:
            return [
                tuple(r) for r in conn.execute(
                    "SELECT person_id, rel, other_id, claim_id FROM relationships "
                    "WHERE rel IN ('parent', 'child') ORDER BY 1, 2, 3, 4")
            ]
        finally:
            conn.close()

    # ── the case the issue is about ──────────────────────────────────────

    def test_roles_map_derives_both_directed_edges(self) -> None:
        # The whole point: "born to X and Y", written the way SPEC §8.3 says to
        # write it, must reach the pedigree - and reach it in BOTH directions,
        # because the child's parent list and the parents' child list are read
        # by different consumers (the bracket lists read `child`, the
        # Ahnentafel walk reads `parent`).
        roles = (f'  roles:\n    child: [{_BIRTH_CHILD}]\n'
                 f'    parent: [{_BIRTH_FATHER}, {_BIRTH_MOTHER}]\n')
        self._write_claims(self._claim(
            'C-1111111111', 'birth',
            [_BIRTH_CHILD, _BIRTH_FATHER, _BIRTH_MOTHER], roles))
        index.build_index(self.root, {})
        c, f, m = (_BIRTH_CHILD.lower(), _BIRTH_FATHER.lower(),
                   _BIRTH_MOTHER.lower())
        self.assertEqual(
            self._edges(),
            {(c, 'parent', f), (f, 'child', c),
             (c, 'parent', m), (m, 'child', c)},
            'a birth claim naming a child and two parents must derive four '
            'directed edges - two parents, each with its reciprocal')

    def test_a_scalar_roles_value_derives_the_same_edges(self) -> None:
        # SPEC §8.4 writes `child: P-…` unwrapped in its own example, so the
        # single-value shape is not an exotic hand-edit - it is the documented
        # one, and it must derive identically to the list form.
        roles = (f'  roles:\n    child: {_BIRTH_CHILD}\n'
                 f'    parent: {_BIRTH_FATHER}\n')
        self._write_claims(self._claim(
            'C-1111111111', 'birth', [_BIRTH_CHILD, _BIRTH_FATHER], roles))
        index.build_index(self.root, {})
        c, f = _BIRTH_CHILD.lower(), _BIRTH_FATHER.lower()
        self.assertEqual(self._edges(), {(c, 'parent', f), (f, 'child', c)})

    def test_a_name_linked_roles_entry_derives_the_edge(self) -> None:
        # The quickstart's hand-authored form: people written by name, resolved
        # through the alias map. If roles: only worked for bare P-ids, the
        # archives most likely to state parentage on a birth record - the
        # hand-written ones - would be exactly the ones it never reached.
        roles = ('  roles:\n    child: "[[Sam Rivera]]"\n'
                 '    parent: "[[Ana Rivera]]"\n')
        self._write_claims(self._claim(
            'C-1111111111', 'birth', ['"[[Sam Rivera]]"', '"[[Ana Rivera]]"'],
            roles))
        index.build_index(self.root, {})
        c, m = _BIRTH_CHILD.lower(), _BIRTH_MOTHER.lower()
        self.assertEqual(self._edges(), {(c, 'parent', m), (m, 'child', c)})

    # ── what must stay inert ─────────────────────────────────────────────

    def test_three_people_without_roles_derive_nothing(self) -> None:
        # The reporter's own claim shape. `persons: [child, father, mother]` is
        # a convention, not a contract - order is not data, and nothing in the
        # claim says which entry is the child. Guessing here mints a false
        # parent, which `fha relate`, the tree views, `fha report` and the
        # GEDCOM export all read back as fact. W126 makes the silence visible.
        self._write_claims(self._claim(
            'C-1111111111', 'birth',
            [_BIRTH_CHILD, _BIRTH_FATHER, _BIRTH_MOTHER]))
        index.build_index(self.root, {})
        self.assertEqual(self._edges(), set(),
                         'a birth claim with no roles: map must derive no '
                         'parent edge, whatever its persons: order suggests')

    def test_two_people_without_roles_derive_nothing(self) -> None:
        # The one place this rule is STRICTER than the marriage rule, and the
        # reason it has to be: marriage is symmetric, so two people admit
        # exactly one answer. Parentage is directed - `[P-a, P-b]` does not say
        # which of them was born - and the second person on a birth record is
        # as often an informant, a midwife or the attending physician as a
        # parent. There is no safe fallback to fall back to.
        self._write_claims(self._claim(
            'C-1111111111', 'birth', [_BIRTH_CHILD, _BIRTH_OTHER]))
        index.build_index(self.root, {})
        self.assertEqual(self._edges(), set(),
                         'two people on a birth claim is not a parent/child '
                         'pair - there is no two-person fallback here')

    def test_one_person_derives_nothing(self) -> None:
        # The ordinary birth claim, by far the commonest shape. Nothing to
        # derive and nothing wrong with it.
        self._write_claims(self._claim('C-1111111111', 'birth', [_BIRTH_CHILD]))
        index.build_index(self.root, {})
        self.assertEqual(self._edges(), set())

    def test_a_child_role_alone_derives_nothing(self) -> None:
        # A half-written map has not answered the question: it says who was
        # born and leaves the others unplaced. Treating "everyone else" as a
        # parent is the guess this rule exists to refuse.
        roles = f'  roles:\n    child: [{_BIRTH_CHILD}]\n'
        self._write_claims(self._claim(
            'C-1111111111', 'birth',
            [_BIRTH_CHILD, _BIRTH_FATHER, _BIRTH_MOTHER], roles))
        index.build_index(self.root, {})
        self.assertEqual(self._edges(), set())

    def test_a_parent_role_alone_derives_nothing(self) -> None:
        # The mirror: the parents are named and nobody is marked as born. The
        # subject of a birth claim is not positional either.
        roles = f'  roles:\n    parent: [{_BIRTH_FATHER}, {_BIRTH_MOTHER}]\n'
        self._write_claims(self._claim(
            'C-1111111111', 'birth',
            [_BIRTH_CHILD, _BIRTH_FATHER, _BIRTH_MOTHER], roles))
        index.build_index(self.root, {})
        self.assertEqual(self._edges(), set())

    def test_nobody_is_their_own_parent(self) -> None:
        # A typo'd map that puts one person in both roles must not mint a
        # self-edge: an edge from a person to themselves is invisible to lint
        # (W126 needs two distinct people to speak) and every consumer reads it
        # back as fact - the same belt-and-braces guard the spouse loops carry.
        roles = (f'  roles:\n    child: [{_BIRTH_CHILD}]\n'
                 f'    parent: [{_BIRTH_CHILD}]\n')
        self._write_claims(self._claim(
            'C-1111111111', 'birth', [_BIRTH_CHILD], roles))
        index.build_index(self.root, {})
        self.assertEqual(self._edges(), set())

    def test_a_suggested_birth_claim_derives_nothing(self) -> None:
        # Only the human's acceptance puts an edge in the tree (SPEC §8.1).
        roles = (f'  roles:\n    child: [{_BIRTH_CHILD}]\n'
                 f'    parent: [{_BIRTH_FATHER}]\n')
        self._write_claims(self._claim(
            'C-1111111111', 'birth', [_BIRTH_CHILD, _BIRTH_FATHER], roles,
            status='suggested'))
        index.build_index(self.root, {})
        self.assertEqual(self._edges(), set())

    def test_a_negated_birth_claim_derives_nothing(self) -> None:
        # A negated claim is a researched absence (SPEC §8.6) - "we looked, and
        # this child was not born to them". Deriving the very edge it denies
        # would be backwards.
        roles = (f'  roles:\n    child: [{_BIRTH_CHILD}]\n'
                 f'    parent: [{_BIRTH_FATHER}]\n')
        self._write_claims(self._claim(
            'C-1111111111', 'birth', [_BIRTH_CHILD, _BIRTH_FATHER], roles,
            negated=True))
        index.build_index(self.root, {})
        self.assertEqual(self._edges(), set())

    # ── agreement with the relationship branch, and double derivation ────

    def test_a_birth_claim_derives_what_the_relationship_branch_does(self) -> None:
        # Two ways of writing the same fact must reach the tree as the same
        # edges. A rule implemented twice drifts, and the two disagreeing is
        # worse than either being wrong alone (_lib.parentage_parties).
        roles = (f'  roles:\n    child: [{_BIRTH_CHILD}]\n'
                 f'    parent: [{_BIRTH_FATHER}, {_BIRTH_MOTHER}]\n')
        people = [_BIRTH_CHILD, _BIRTH_FATHER, _BIRTH_MOTHER]

        self._write_claims(self._claim('C-1111111111', 'birth', people, roles))
        index.build_index(self.root, {})
        from_birth = self._edges()

        self._write_claims(self._claim(
            'C-1111111111', 'relationship', people, roles))
        index.build_index(self.root, {})
        from_relationship = self._edges()

        self.assertEqual(from_birth, from_relationship)
        self.assertTrue(from_birth, 'both branches must derive something')

    def test_two_claims_for_one_parentage_keep_their_own_claim_ids(self) -> None:
        # Both a birth certificate and a separate relationship claim can record
        # the same bond, and both are real evidence. The edge is keyed on the
        # claim (relationships UNIQUE includes claim_id), so each supporting
        # claim keeps its own row and no row loses its provenance to the other.
        # `fha find` groups by (rel, other_id) and counts distinct sources, so
        # the human sees one relationship backed by the evidence there is.
        roles = (f'  roles:\n    child: [{_BIRTH_CHILD}]\n'
                 f'    parent: [{_BIRTH_FATHER}]\n')
        people = [_BIRTH_CHILD, _BIRTH_FATHER]
        self._write_claims(
            self._claim('C-1111111111', 'birth', people, roles)
            + self._claim('C-2222222222', 'relationship', people, roles))
        index.build_index(self.root, {})
        c, f = _BIRTH_CHILD.lower(), _BIRTH_FATHER.lower()
        self.assertEqual(
            self._edge_rows(),
            [(c, 'parent', f, 'c-1111111111'),
             (c, 'parent', f, 'c-2222222222'),
             (f, 'child', c, 'c-1111111111'),
             (f, 'child', c, 'c-2222222222')],
            'each claim keeps its own edge row and its own claim_id')

    def test_one_claim_naming_a_person_twice_derives_one_edge(self) -> None:
        # `persons: [P-a, "[[Sam Rivera]]"]` is one child written two ways, and
        # claim_persons stores a row per entry with no UNIQUE constraint. The
        # people are folded together before deriving, so the duplicate cannot
        # double the edge.
        roles = (f'  roles:\n    child: [{_BIRTH_CHILD}]\n'
                 f'    parent: [{_BIRTH_FATHER}]\n')
        self._write_claims(self._claim(
            'C-1111111111', 'birth',
            [_BIRTH_CHILD, '"[[Sam Rivera]]"', _BIRTH_FATHER], roles))
        index.build_index(self.root, {})
        c, f = _BIRTH_CHILD.lower(), _BIRTH_FATHER.lower()
        self.assertEqual(
            self._edge_rows(),
            [(c, 'parent', f, 'c-1111111111'), (f, 'child', c, 'c-1111111111')])

    def test_the_incremental_upsert_derives_the_same_edges(self) -> None:
        # Full rebuild and incremental upsert must agree, or an archive that
        # only ever runs the fast path never gets the parentage.
        roles = (f'  roles:\n    child: [{_BIRTH_CHILD}]\n'
                 f'    parent: [{_BIRTH_FATHER}]\n')
        self._write_claims(self._claim('C-1111111111', 'birth', [_BIRTH_CHILD]))
        index.build_index(self.root, {})
        self.assertEqual(self._edges(), set())

        self._write_claims(self._claim(
            'C-1111111111', 'birth', [_BIRTH_CHILD, _BIRTH_FATHER], roles))
        self.assertEqual(
            index.upsert_source(self.root, {}, self.SID), 'indexed')
        c, f = _BIRTH_CHILD.lower(), _BIRTH_FATHER.lower()
        self.assertEqual(self._edges(), {(c, 'parent', f), (f, 'child', c)})

    # ── #266: a person carries every role they are listed under ──────────

    _INFORMANT_MOTHER_ROLES = (f'  roles:\n    child: [{_BIRTH_CHILD}]\n'
                               f'    informant: [{_BIRTH_MOTHER}]\n'
                               f'    parent: [{_BIRTH_MOTHER}, {_BIRTH_FATHER}]\n')

    def _both_parent_edges(self) -> set:
        c, f, m = (_BIRTH_CHILD.lower(), _BIRTH_FATHER.lower(),
                   _BIRTH_MOTHER.lower())
        return {(c, 'parent', f), (f, 'child', c),
                (c, 'parent', m), (m, 'child', c)}

    def test_a_mother_who_was_also_the_informant_is_still_a_parent(self) -> None:
        # The issue's shape: she is listed under `informant:` first and then
        # under `parent:`. Reading her first role only built the father's link
        # and silently dropped hers.
        self._write_claims(self._claim(
            'C-1111111111', 'birth',
            [_BIRTH_CHILD, _BIRTH_MOTHER, _BIRTH_FATHER],
            self._INFORMANT_MOTHER_ROLES))
        index.build_index(self.root, {})
        self.assertEqual(self._edges(), self._both_parent_edges())

    def test_claim_persons_keeps_every_role_in_written_order(self) -> None:
        self._write_claims(self._claim(
            'C-1111111111', 'birth',
            [_BIRTH_CHILD, _BIRTH_MOTHER, _BIRTH_FATHER],
            self._INFORMANT_MOTHER_ROLES))
        index.build_index(self.root, {})
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        try:
            rows = conn.execute(
                'SELECT person_id, role FROM claim_persons ORDER BY position').fetchall()
        finally:
            conn.close()
        # Still one row per persons: entry - a row per role would list her
        # birth certificate twice everywhere her claims are listed.
        self.assertEqual(rows, [(_BIRTH_CHILD.lower(), 'child'),
                                (_BIRTH_MOTHER.lower(), 'informant\x1fparent'),
                                (_BIRTH_FATHER.lower(), 'parent')])

    def test_a_role_key_with_a_comma_reads_the_same_in_index_and_lint(self) -> None:
        # #266 review P2-1: SPEC §8.3 lets a role be any word, and a quoted
        # YAML key can hold a comma. The index must keep it whole, as lint
        # does, so neither invents a `parent` the other does not see.
        import lint
        from _lib import resolve_claim_persons_with_roles
        roles = (f'  roles:\n    child: [{_BIRTH_CHILD}]\n'
                 f'    "parent, informant": [{_BIRTH_MOTHER}]\n')
        self._write_claims(self._claim(
            'C-1111111111', 'birth', [_BIRTH_CHILD, _BIRTH_MOTHER], roles))
        index.build_index(self.root, {})
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        try:
            stored = conn.execute(
                'SELECT person_id, role FROM claim_persons ORDER BY position').fetchall()
        finally:
            conn.close()
        indexed = claim_role_pairs(stored)
        self.assertIn((_BIRTH_MOTHER.lower(), 'parent, informant'), indexed)
        self.assertEqual(self._edges(), set())

        from _lib import read_record
        claim = read_record(self._source_path())['claims'][0]
        self.assertEqual(lint._claim_parentage_pids(claim), (set(), set()))
        self.assertEqual(
            [(p.lower(), r) for p, r in resolve_claim_persons_with_roles(claim)],
            [(p.lower(), r) for p, r in indexed])

    def test_the_incremental_upsert_keeps_every_role_too(self) -> None:
        # The other half of the pair: an archive that only ever runs the fast
        # path must get her link as well.
        self._write_claims(self._claim('C-1111111111', 'birth', [_BIRTH_CHILD]))
        index.build_index(self.root, {})
        self.assertEqual(self._edges(), set())
        self._write_claims(self._claim(
            'C-1111111111', 'birth',
            [_BIRTH_CHILD, _BIRTH_MOTHER, _BIRTH_FATHER],
            self._INFORMANT_MOTHER_ROLES))
        self.assertEqual(
            index.upsert_source(self.root, {}, self.SID), 'indexed')
        self.assertEqual(self._edges(), self._both_parent_edges())

    def test_a_relationship_claim_reads_every_role_too(self) -> None:
        roles = (f'  roles:\n    witness: [{_BIRTH_MOTHER}]\n'
                 f'    child: [{_BIRTH_CHILD}]\n'
                 f'    parent: [{_BIRTH_MOTHER}, {_BIRTH_FATHER}]\n')
        self._write_claims(self._claim(
            'C-1111111111', 'relationship',
            [_BIRTH_CHILD, _BIRTH_MOTHER, _BIRTH_FATHER], roles))
        index.build_index(self.root, {})
        self.assertEqual(self._edges(), self._both_parent_edges())

    def test_a_person_listed_as_child_and_parent_is_only_the_child(self) -> None:
        # A contradictory map: the person born cannot also be a parent of the
        # same record. Reading every role must not turn that into a self-edge
        # or a parent edge from her; the real parent's link still stands.
        roles = (f'  roles:\n    parent: [{_BIRTH_CHILD}, {_BIRTH_FATHER}]\n'
                 f'    child: [{_BIRTH_CHILD}]\n')
        self._write_claims(self._claim(
            'C-1111111111', 'birth', [_BIRTH_CHILD, _BIRTH_FATHER], roles))
        index.build_index(self.root, {})
        c, f = _BIRTH_CHILD.lower(), _BIRTH_FATHER.lower()
        self.assertEqual(self._edges(), {(c, 'parent', f), (f, 'child', c)})

    def test_a_spouse_who_was_also_the_informant_still_married(self) -> None:
        # The same shadowing on a marriage record: the bride listed as
        # informant first, then as a spouse.
        roles = (f'  roles:\n    informant: [{_BIRTH_MOTHER}]\n'
                 f'    spouse: [{_BIRTH_MOTHER}, {_BIRTH_FATHER}]\n')
        self._write_claims(self._claim(
            'C-1111111111', 'marriage', [_BIRTH_MOTHER, _BIRTH_FATHER], roles))
        index.build_index(self.root, {})
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        try:
            rows = set(conn.execute(
                "SELECT person_id, other_id FROM relationships WHERE rel = 'spouse'"))
        finally:
            conn.close()
        f, m = _BIRTH_FATHER.lower(), _BIRTH_MOTHER.lower()
        self.assertEqual(rows, {(f, m), (m, f)})


class UndecodableRecordTests(unittest.TestCase):
    """A person or source record whose BYTES are not UTF-8 (#68).

    #66 taught `build_index` to survive a note saved in another codepage, but
    every RECORD still went through `_lib.read_record`'s `except OSError`-only
    guard - so one cp1252 person file took the whole build down with a
    traceback and nothing at all was indexed. The record is reported through
    the same channel #66 built, and (#267 review) keeps the row its FILENAME
    can give - name `unknown`, `living: unknown` - exactly as a record whose
    YAML will not parse does, so every exporter can see and withhold it.
    """

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.archive_root = Path(self._tmp.name)
        (self.archive_root / 'people').mkdir(parents=True)
        (self.archive_root / 'sources').mkdir(parents=True)
        (self.archive_root / 'notes').mkdir(parents=True)
        self.bad = self.archive_root / 'people' / 'muller__anne_P-3333333333.md'
        self.bad.write_bytes(
            ('---\nid: P-3333333333\nname: Anne Müller\nliving: false\n---\n\n'
             '## Biography\n\nBorn in Kraków.\n').encode('cp1252'))

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _persons(self) -> list:
        conn = sqlite3.connect(str(self.archive_root / '.cache' / 'index.sqlite'))
        try:
            return conn.execute('SELECT id FROM persons').fetchall()
        finally:
            conn.close()

    def test_the_build_completes_instead_of_crashing(self) -> None:
        result = index.build_index(self.archive_root, {})
        self.assertEqual(result.exit_code, EXIT_WARNINGS)

    def test_the_build_says_which_file_it_could_not_read(self) -> None:
        result = index.build_index(self.archive_root, {})
        texts = [m.text for m in result.messages]
        self.assertTrue(any('muller__anne_P-3333333333.md' in t and 'UTF-8' in t
                            for t in texts), texts)

    def test_it_keeps_the_row_its_filename_gives(self) -> None:
        index.build_index(self.archive_root, {})
        conn = sqlite3.connect(str(self.archive_root / '.cache' / 'index.sqlite'))
        try:
            rows = conn.execute('SELECT id, name, surname, living, path FROM persons').fetchall()
        finally:
            conn.close()
        # The index stores every record's path with this platform's separator
        # (`index._native`), so the expected path is built the same way.
        self.assertEqual(rows, [('p-3333333333', 'unknown', 'Muller', 'unknown',
                                 str(Path('people', 'muller__anne_P-3333333333.md')))])

    def test_one_undecodable_record_does_not_cost_the_others(self) -> None:
        good = self.archive_root / 'people' / 'doe__jane_P-1111111111.md'
        _write(good, _person_md('P-1111111111', 'Jane Doe'))
        index.build_index(self.archive_root, {})
        self.assertEqual(sorted(r[0] for r in self._persons()),
                         ['p-1111111111', 'p-3333333333'])

    def test_the_record_is_never_rewritten(self) -> None:
        before = self.bad.read_bytes()
        index.build_index(self.archive_root, {})
        self.assertEqual(before, self.bad.read_bytes())


class UpsertUndecodableSourceTests(unittest.TestCase):
    """`fha index --source S-…` on a source file whose bytes will not decode.

    The upsert DELETES the source's rows before re-inserting them, so this had
    to be answered before any mutation: a read that came back empty would have
    dropped the source, its claims, its citations and its FTS rows and put
    none of them back - the same silent loss #62's recorder exists to prevent,
    one step earlier and with no record left to report against.
    """

    SID = 'S-5555555555'

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.archive_root = Path(self._tmp.name)
        (self.archive_root / 'people').mkdir(parents=True)
        (self.archive_root / 'sources').mkdir(parents=True)
        self.src = self.archive_root / 'sources' / f'letter_{self.SID}.md'
        _write(self.src, (
            f'---\nid: {self.SID}\ntitle: A letter\nsource_type: other\n---\n\n'
            '## Claims\n\n```yaml\n[]\n```\n'
        ))
        index.build_index(self.archive_root, {})

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _source_rows(self) -> list:
        conn = sqlite3.connect(str(self.archive_root / '.cache' / 'index.sqlite'))
        try:
            return conn.execute('SELECT id FROM sources').fetchall()
        finally:
            conn.close()

    def test_the_upsert_reports_undecodable_instead_of_crashing(self) -> None:
        self.src.write_bytes(
            (f'---\nid: {self.SID}\ntitle: Lettre de Kraków\n---\n').encode('cp1252'))
        self.assertEqual(
            index.upsert_source(self.archive_root, {}, self.SID), 'undecodable')

    def test_the_indexed_source_survives_the_refused_upsert(self) -> None:
        self.src.write_bytes(
            (f'---\nid: {self.SID}\ntitle: Lettre de Kraków\n---\n').encode('cp1252'))
        index.upsert_source(self.archive_root, {}, self.SID)
        self.assertEqual([r[0] for r in self._source_rows()], [self.SID.lower()])

    def test_a_decodable_source_still_upserts(self) -> None:
        self.assertEqual(
            index.upsert_source(self.archive_root, {}, self.SID), 'indexed')


class VitalSubjectsRuleTests(unittest.TestCase):
    """`_lib.vital_subjects` directly - the edge cases that are awkward to
    reach through a whole index build. Expected values come from SPEC §8.3
    (`persons:` is who a claim involves; `roles:` is who plays what), not from
    what the implementation happens to return."""

    def test_no_roles_at_all_with_one_person_returns_none_meaning_the_claim_never_said(
            self) -> None:
        # Nobody to disambiguate FROM - the one person named is safely who
        # this is about, exactly the legacy pre-roles: claim this fallback
        # exists for.
        self.assertIsNone(vital_subjects('birth', [('p-a', None)]))

    def test_no_roles_at_all_with_several_people_yields_nobody(self) -> None:
        # #126 (reopened): a claim naming two or more people with NO roles:
        # map at all has not said which of them it is a record of. Guessing
        # "everyone" here is the mother's `Born: 1888` bug restated for a
        # claim with zero role signal to work with - the case the first pass
        # of this fix missed, since it only reached claims with SOME role
        # present. This is deliberately different from the single-person case
        # above on headcount alone, not on anything about `birth` specifically.
        self.assertEqual(
            vital_subjects('birth', [('p-a', None), ('p-b', '')]), [])

    def test_no_roles_at_all_with_several_people_yields_nobody_for_death_too(
            self) -> None:
        # The shape that actually reproduced #126's reopened Died/Buried bug:
        # a burial claim naming the deceased alongside a relative who visited
        # the grave, with no roles: map at all. SPEC has no subject-role word
        # for death/burial, so before this fix the claim fell straight into
        # the old "nobody said anything, assume everyone" fallback and showed
        # the grandfather's burial as his grandchild's own.
        self.assertEqual(
            vital_subjects('burial', [('p-grandfather', None), ('p-grandchild', '')]),
            [])

    def test_the_subject_role_wins_when_the_claim_names_it(self) -> None:
        self.assertEqual(
            vital_subjects('birth', [('p-a', 'child'), ('p-b', 'parent')]), ['p-a'])

    def test_the_unroled_person_is_the_subject_when_no_subject_role_is_named(self) -> None:
        # The ordinary death record: SPEC §8.3 has no word for the deceased, so
        # the claim can only say who the others were.
        self.assertEqual(
            vital_subjects('death', [('p-a', None), ('p-b', 'child')]), ['p-a'])

    def test_a_namesake_on_a_birth_claim_is_not_the_subject(self) -> None:
        # The grandfather named for the baby has no `Born` of his own, and the
        # baby keeps his. A namesake is placed, never a subject.
        self.assertEqual(
            vital_subjects('birth', [('p-baby', 'child'), ('p-gf', 'named_for')]),
            ['p-baby'])

    def test_everyone_named_as_somebody_else_yields_nobody(self) -> None:
        # A birth certificate whose roles: map calls both people parents is
        # nobody's own birth record. This is the mother's `Born: 1888` bug.
        self.assertEqual(
            vital_subjects('birth', [('p-a', 'parent'), ('p-b', 'parent')]), [])

    def test_a_person_named_twice_is_counted_once(self) -> None:
        # `persons: [P-a, "[[Alice Smith]]"]` is one person written two ways and
        # claim_persons stores a row per entry, with no UNIQUE constraint.
        self.assertEqual(
            vital_subjects('birth', [('p-a', 'child'), ('p-a', 'child')]), ['p-a'])

    def test_role_matching_ignores_case_and_surrounding_space(self) -> None:
        # Hand-edited YAML: ` Child ` must mean the same as `child`.
        self.assertEqual(
            vital_subjects('birth', [('p-a', ' Child '), ('p-b', 'parent')]), ['p-a'])

    def test_a_burial_claim_falls_back_to_the_unroled_people_when_nobody_is_marked_deceased(
            self) -> None:
        # `deceased:` is defined for `burial` (#126/#173 follow-up), but this
        # claim doesn't use it - nobody is marked `deceased:`, so case 3 finds
        # no match and the rule falls through to the pre-existing convention:
        # the unroled person is the subject.
        self.assertEqual(
            vital_subjects('burial', [('p-a', None), ('p-b', 'spouse')]), ['p-a'])

    def test_a_burial_claim_with_deceased_role_names_the_subject_directly(self) -> None:
        self.assertEqual(
            vital_subjects('burial', [('p-a', 'deceased'), ('p-b', 'spouse')]), ['p-a'])

    def test_a_joint_death_claim_names_both_deceased_as_subjects(self) -> None:
        # #173 follow-up: two people who died in the same event (a shipwreck,
        # a house fire), with no other party named on the record at all -
        # genuinely not ambiguous to a human, but shaped exactly like the
        # zero-role case 2a rule exists to refuse. `roles: deceased:` says so
        # outright instead of relying on silence.
        self.assertEqual(
            vital_subjects('death', [('p-a', 'deceased'), ('p-b', 'deceased')]),
            ['p-a', 'p-b'])

    def test_a_couple_claim_answers_with_the_same_couple_spouse_parties_does(self) -> None:
        # `spouse_parties` is the archive's one rule for who married whom - the
        # index mints the spouse edge from it, gedcom picks the FAM from it,
        # lint W115/W125 read it. Its documented typo case is `roles: {spouse:
        # [P-a]}` with the partner left unroled (a mistyped id, a name that
        # stopped resolving), which it still reads as a couple. Answering the
        # question a second way here left the index recording the marriage
        # while the partner's own summary box quietly dropped it.
        pairs = [('p-a', 'spouse'), ('p-b', None)]
        self.assertEqual(spouse_parties(pairs), ['p-a', 'p-b'])
        self.assertEqual(vital_subjects('marriage', pairs), ['p-a', 'p-b'])

    def test_a_couple_claim_that_names_the_partner_as_something_else_scopes_down(self) -> None:
        # `roles: {spouse: [P-a], parent: [P-b]}` names P-a's own marriage
        # while refusing to marry him to P-b, so `spouse_parties` finds no
        # couple and the subject-role pass answers instead.
        pairs = [('p-a', 'spouse'), ('p-b', 'parent')]
        self.assertEqual(spouse_parties(pairs), [])
        self.assertEqual(vital_subjects('marriage', pairs), ['p-a'])

    def test_a_couple_claim_with_only_the_parents_roled_reads_the_unroled_pair(self) -> None:
        # The marriage certificate written `roles: {parent: [both sets]}` with
        # the bride and groom unmarked: they are the two the claim left with no
        # other part to play.
        self.assertEqual(
            vital_subjects('marriage', [('p-a', None), ('p-b', None),
                                        ('p-c', 'parent'), ('p-d', 'parent')]),
            ['p-a', 'p-b'])

    def test_a_couple_claim_with_no_roles_at_all_still_reads_as_a_couple(self) -> None:
        # `spouse_parties` runs BEFORE the no-role-at-all headcount check, so
        # a plain "married" claim naming exactly the couple, with no roles:
        # map needed at all, keeps working - marriage is symmetric for
        # exactly two people, so there is nothing to disambiguate.
        pairs = [('p-a', None), ('p-b', None)]
        self.assertEqual(spouse_parties(pairs), ['p-a', 'p-b'])
        self.assertEqual(vital_subjects('marriage', pairs), ['p-a', 'p-b'])

    def test_a_couple_claim_with_no_roles_and_extra_people_yields_nobody(self) -> None:
        # Four people (a couple plus both sets of parents), none of them
        # roled: `spouse_parties` cannot pick the couple out of four
        # unmarked names (its own len==2 rule doesn't apply), and headcount
        # alone rules out the single-person legacy fallback. This is the
        # #58-shaped version of #126's reopened bug: without this, all four
        # people would have shown this claim's marriage date as their own.
        pairs = [('p-a', None), ('p-b', None), ('p-c', None), ('p-d', None)]
        self.assertEqual(spouse_parties(pairs), [])
        self.assertEqual(vital_subjects('marriage', pairs), [])


class MultiRoleRuleTests(unittest.TestCase):
    """#266: every role rule reads every role a person carries, not the first.

    Input is the shape `claim_role_pairs` and
    `resolve_claim_persons_with_roles` hand them: one `(pid, role)` pair per
    role, in `roles:` order."""

    def test_claim_role_pairs_splits_the_joined_column(self) -> None:
        self.assertEqual(
            claim_role_pairs([('p-c', 'child'), ('p-m', 'informant\x1fparent'),
                              ('p-f', 'parent'), ('p-x', None)]),
            [('p-c', 'child'), ('p-m', 'informant'), ('p-m', 'parent'),
             ('p-f', 'parent'), ('p-x', None)])

    def test_claim_role_pairs_keeps_one_person_written_twice_once(self) -> None:
        self.assertEqual(
            claim_role_pairs([('p-m', 'informant\x1fparent'), ('p-m', 'informant\x1fparent')]),
            [('p-m', 'informant'), ('p-m', 'parent')])

    def test_join_claim_roles_round_trips(self) -> None:
        self.assertEqual(join_claim_roles(['informant', 'parent', 'informant']),
                         'informant\x1fparent')
        self.assertIsNone(join_claim_roles([]))

    def test_parentage_reads_a_parent_listed_after_another_role(self) -> None:
        pairs = [('p-c', 'child'), ('p-m', 'informant'), ('p-m', 'parent'),
                 ('p-f', 'parent')]
        self.assertEqual(parentage_parties(pairs), (['p-c'], ['p-m', 'p-f']))

    def test_parentage_never_makes_the_child_her_own_parent(self) -> None:
        pairs = [('p-c', 'parent'), ('p-c', 'child'), ('p-f', 'parent')]
        self.assertEqual(parentage_parties(pairs), (['p-c'], ['p-f']))

    def test_spouse_reads_a_spouse_listed_after_another_role(self) -> None:
        pairs = [('p-a', 'informant'), ('p-a', 'spouse'), ('p-b', 'spouse')]
        self.assertEqual(spouse_parties(pairs), ['p-a', 'p-b'])

    def test_two_person_fallback_survives_a_spouse_who_is_also_informant(self) -> None:
        # One named spouse who also informed, partner unroled: the claim
        # never placed either of them outside the couple.
        pairs = [('p-a', 'spouse'), ('p-a', 'informant'), ('p-b', None)]
        self.assertEqual(spouse_parties(pairs), ['p-a', 'p-b'])

    def test_two_person_fallback_still_refuses_a_non_spouse(self) -> None:
        pairs = [('p-a', 'spouse'), ('p-b', 'parent')]
        self.assertEqual(spouse_parties(pairs), [])

    def test_vital_subject_reads_a_deceased_listed_after_another_role(self) -> None:
        pairs = [('p-d', 'informant'), ('p-d', 'deceased'), ('p-w', 'spouse')]
        self.assertEqual(vital_subjects('death', pairs), ['p-d'])

    def test_claim_is_own_vital_splits_the_indexed_roles(self) -> None:
        # The index-backed reader (site, gedcom, wikitree, views): her own
        # death, though she is listed as informant first.
        conn = sqlite3.connect(':memory:')
        conn.execute('CREATE TABLE claim_persons(claim_id TEXT, person_id TEXT, '
                     'position INTEGER, role TEXT)')
        conn.executemany('INSERT INTO claim_persons VALUES (?,?,?,?)', [
            ('c-1', 'p-d', 0, 'informant\x1fdeceased'), ('c-1', 'p-w', 1, 'spouse')])
        self.assertTrue(claim_is_own_vital(conn, 'p-d', 'c-1', 'death'))
        self.assertFalse(claim_is_own_vital(conn, 'p-w', 'c-1', 'death'))

    def test_social_reads_a_friend_listed_after_another_role(self) -> None:
        pairs = [('p-a', 'witness'), ('p-a', 'friend'), ('p-b', 'friend'),
                 ('p-c', 'child')]
        self.assertEqual(social_parties(pairs, 'friend'), ['p-a', 'p-b'])


class KinRoleSynonymTests(unittest.TestCase):
    """SPEC §8.3 "Synonyms": a birth certificate transcribed as `mother:` and
    `father:` (or a relationship claim written `son:`/`husband:`/`wife:`) is
    the same fact as `parent:`/`child:`/`spouse:`, and must reach the family
    tree the same way. Before this, the words were silently ignored and the
    parents never appeared on the child's page.

    Rule level first (the one fold every role rule reads), then the index."""

    def test_mother_and_father_read_as_parent(self) -> None:
        pairs = [('p-c', 'child'), ('p-m', 'mother'), ('p-f', 'Father')]
        self.assertEqual(parentage_parties(pairs), (['p-c'], ['p-m', 'p-f']))

    def test_son_and_daughter_read_as_child(self) -> None:
        self.assertEqual(parentage_parties([('p-s', 'son'), ('p-f', 'parent')]),
                         (['p-s'], ['p-f']))
        self.assertEqual(parentage_parties([('p-d', 'daughter'), ('p-m', 'mother')]),
                         (['p-d'], ['p-m']))

    def test_husband_and_wife_read_as_spouse(self) -> None:
        pairs = [('p-h', 'husband'), ('p-w', 'wife'), ('p-x', 'parent')]
        self.assertEqual(spouse_parties(pairs), ['p-h', 'p-w'])

    def test_a_birth_subject_written_daughter_is_her_own_birth(self) -> None:
        pairs = [('p-d', 'daughter'), ('p-m', 'mother'), ('p-i', 'informant')]
        self.assertEqual(vital_subjects('birth', pairs), ['p-d'])

    def test_a_descriptive_role_derives_nothing(self) -> None:
        # `grandparent:` places the person and builds no edge.
        self.assertEqual(parentage_parties([('p-c', 'child'), ('p-g', 'grandparent')]),
                         ([], []))

    def _build(self, ctype: str, roles: str, persons: list) -> Path:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        for pid, name in _BIRTH_NAMES.items():
            _write(root / 'people' / f'p_{pid}.md',
                   f'---\nid: {pid}\nname: {name}\nliving: false\n---\n\n# {name}\n')
        _write(root / 'sources' / 's_s-8888888888.md',
               '---\nid: S-8888888888\ntitle: Certificate\n'
               'source_type: vital-record\n---\n\n'
               '## Claims\n```yaml\n'
               f'- value: "a {ctype}"\n  id: C-1111111111\n  type: {ctype}\n'
               f'  persons: [{", ".join(persons)}]\n  status: accepted\n'
               '  reviewed: 2026-01-01\n  confidence: high\n  date: 1902-04-17\n'
               + roles + '```\n')
        index.build_index(root, {})
        return root

    @staticmethod
    def _edges(root: Path) -> set:
        conn = sqlite3.connect(str(root / '.cache' / 'index.sqlite'))
        try:
            return {tuple(r) for r in conn.execute(
                'SELECT person_id, rel, other_id FROM relationships')}
        finally:
            conn.close()

    def test_birth_claim_with_mother_and_father_reaches_the_tree(self) -> None:
        root = self._build('birth', (
            f'  roles:\n    child: [{_BIRTH_CHILD}]\n'
            f'    mother: [{_BIRTH_MOTHER}]\n    father: [{_BIRTH_FATHER}]\n'),
            [_BIRTH_CHILD, _BIRTH_FATHER, _BIRTH_MOTHER])
        c, f, m = (_BIRTH_CHILD.lower(), _BIRTH_FATHER.lower(), _BIRTH_MOTHER.lower())
        self.assertEqual(self._edges(root), {
            (c, 'parent', f), (f, 'child', c), (c, 'parent', m), (m, 'child', c)})

    def test_relationship_claim_with_son_and_father_reaches_the_tree(self) -> None:
        root = self._build('relationship', (
            '  subtype: biological\n'
            f'  roles:\n    son: [{_BIRTH_CHILD}]\n    father: [{_BIRTH_FATHER}]\n'),
            [_BIRTH_CHILD, _BIRTH_FATHER])
        c, f = _BIRTH_CHILD.lower(), _BIRTH_FATHER.lower()
        self.assertEqual(self._edges(root), {(c, 'parent', f), (f, 'child', c)})

    def test_relationship_claim_with_husband_and_wife_is_a_marriage(self) -> None:
        root = self._build('relationship', (
            f'  roles:\n    husband: [{_BIRTH_FATHER}]\n    wife: [{_BIRTH_MOTHER}]\n'),
            [_BIRTH_FATHER, _BIRTH_MOTHER])
        f, m = _BIRTH_FATHER.lower(), _BIRTH_MOTHER.lower()
        self.assertEqual(self._edges(root), {(f, 'spouse', m), (m, 'spouse', f)})

    def test_relationship_claim_with_a_capitalised_spouse_key_is_a_marriage(self) -> None:
        # The same fold reads `Spouse:` as `spouse:`; the relationship branch
        # used to compare the raw word and drop it.
        root = self._build('relationship', (
            f'  roles:\n    Spouse: [{_BIRTH_FATHER}, {_BIRTH_MOTHER}]\n'),
            [_BIRTH_FATHER, _BIRTH_MOTHER])
        f, m = _BIRTH_FATHER.lower(), _BIRTH_MOTHER.lower()
        self.assertEqual(self._edges(root), {(f, 'spouse', m), (m, 'spouse', f)})

    def test_birth_claim_with_a_grandparent_builds_no_edge_to_her(self) -> None:
        root = self._build('birth', (
            f'  roles:\n    child: [{_BIRTH_CHILD}]\n'
            f'    parent: [{_BIRTH_FATHER}]\n    grandparent: [{_BIRTH_MOTHER}]\n'),
            [_BIRTH_CHILD, _BIRTH_FATHER, _BIRTH_MOTHER])
        c, f = _BIRTH_CHILD.lower(), _BIRTH_FATHER.lower()
        self.assertEqual(self._edges(root), {(c, 'parent', f), (f, 'child', c)})

    def test_birth_claim_naming_who_the_child_was_named_for_builds_no_edge(self) -> None:
        # "Sam was named for his grandfather": the namesake is placed on the
        # claim (`named_for:`) and is neither a parent nor a child of Sam.
        root = self._build('birth', (
            f'  roles:\n    child: [{_BIRTH_CHILD}]\n'
            f'    parent: [{_BIRTH_FATHER}]\n    named_for: [{_BIRTH_MOTHER}]\n'),
            [_BIRTH_CHILD, _BIRTH_FATHER, _BIRTH_MOTHER])
        c, f = _BIRTH_CHILD.lower(), _BIRTH_FATHER.lower()
        self.assertEqual(self._edges(root), {(c, 'parent', f), (f, 'child', c)})


class SocialPartiesRuleTests(unittest.TestCase):
    """`_lib.social_parties` directly (#118)."""

    def test_two_or_more_named_under_the_subtype_win(self) -> None:
        self.assertEqual(
            social_parties([('p-a', 'friend'), ('p-b', 'friend'), ('p-c', None)],
                           'friend'),
            ['p-a', 'p-b'])

    def test_no_roles_at_all_pairs_everyone_named(self) -> None:
        self.assertEqual(
            social_parties([('p-a', None), ('p-b', None), ('p-c', '')], 'neighbor'),
            ['p-a', 'p-b', 'p-c'])

    def test_one_named_friend_and_no_contradicting_role_pairs_everyone(self) -> None:
        # A typo'd id or an alias that stopped resolving leaves one name, and
        # one name is no answer to "who knew whom" - so nothing has been said
        # about the others, and the legacy reading stands.
        self.assertEqual(
            social_parties([('p-a', 'friend'), ('p-b', None)], 'friend'),
            ['p-a', 'p-b'])

    def test_the_generic_associate_key_scopes_a_friend_claim(self) -> None:
        # `associate` is the generic party key an author reaches for. A claim
        # that plainly named its two parties must not lose its edges over which
        # of three near-synonyms it used for the key.
        self.assertEqual(
            social_parties([('p-a', 'associate'), ('p-b', 'associate'), ('p-c', None)],
                           'friend'),
            ['p-a', 'p-b'])

    def test_the_exact_subtype_key_is_preferred_over_the_generic_one(self) -> None:
        # A claim that DID draw the distinction is read as it was written.
        self.assertEqual(
            social_parties([('p-a', 'friend'), ('p-b', 'friend'),
                            ('p-c', 'neighbor'), ('p-d', 'neighbor')], 'friend'),
            ['p-a', 'p-b'])

    def test_a_contradicting_role_yields_nobody(self) -> None:
        # The claim answered and said no: P-b is a parent on this record.
        self.assertEqual(
            social_parties([('p-a', 'friend'), ('p-b', 'parent')], 'friend'), [])

    def test_a_person_named_twice_is_counted_once(self) -> None:
        self.assertEqual(
            social_parties([('p-a', 'friend'), ('p-a', 'friend'), ('p-b', 'friend')],
                           'friend'),
            ['p-a', 'p-b'])


class ClaimIsOwnVitalCacheTests(unittest.TestCase):
    """`_lib.claim_is_own_vital`'s optional cache holds the CLAIM's subject
    list, never one person's yes/no answer.

    Every consumer shares one cache across a whole build - the site builder
    keeps a single dict for every person page it writes - so a cache that
    stored the boolean would answer the second person with the first person's
    result and hand a bystander somebody else's birthday. This asserts the
    scoping directly, because a cache bug of that shape is invisible in any
    test that asks about one person."""

    def setUp(self) -> None:
        self.conn = sqlite3.connect(':memory:')
        self.conn.execute(
            'CREATE TABLE claim_persons(claim_id TEXT, person_id TEXT, '
            'position INTEGER, role TEXT)')
        for pos, (pid, role) in enumerate(
                (('p-son', 'child'), ('p-mom', 'parent'))):
            self.conn.execute(
                'INSERT INTO claim_persons VALUES (?,?,?,?)',
                ('c-birth', pid, pos, role))

    def tearDown(self) -> None:
        self.conn.close()

    def test_one_shared_cache_answers_each_person_separately(self) -> None:
        cache: dict = {}
        self.assertTrue(
            claim_is_own_vital(self.conn, 'p-son', 'c-birth', 'birth', cache))
        self.assertFalse(
            claim_is_own_vital(self.conn, 'p-mom', 'c-birth', 'birth', cache),
            'a cache shared across people must not carry the first person\'s '
            'answer over to the second')
        # And back again, now that the entry is warm.
        self.assertTrue(
            claim_is_own_vital(self.conn, 'p-son', 'c-birth', 'birth', cache))
        self.assertEqual(list(cache), ['c-birth'])

    def test_the_cached_and_uncached_paths_agree(self) -> None:
        for pid in ('p-son', 'p-mom'):
            self.assertEqual(
                claim_is_own_vital(self.conn, pid, 'c-birth', 'birth'),
                claim_is_own_vital(self.conn, pid, 'c-birth', 'birth', {}))


# ── Social relationship scoping (#118) ────────────────────────────────────────
#
# The same defect #58 found in marriage pairing, one branch further down the
# same function. A `subtype: friend` claim can legitimately name more people in
# `persons:` than it has friends - the anecdote runs through somebody's child -
# and `roles: {friend: […]}` is what says who the friends actually were.
# Pairing every name mutually made that third person a friend of both adults,
# and since they are separately (and correctly) somebody's parent, the person
# page then showed the same pair as parent AND friend, both as fact.

_SOC_A = 'P-aa11aa11aa'
_SOC_B = 'P-bb22bb22bb'
_SOC_C = 'P-cc33cc33cc'

_SOC_NAMES = {_SOC_A: 'Ada Finch', _SOC_B: 'Bram Toller', _SOC_C: 'Cora Toller'}


def _soc_person(pid: str) -> str:
    name = _SOC_NAMES[pid]
    return (f'---\nid: {pid}\nname: {name}\nliving: false\n'
            f'aliases: [{pid}, {name}]\n---\n\n# {name}\n')


class SocialRelationshipRoleScopingTests(unittest.TestCase):
    """A friend/associate/neighbor claim derives edges between the people its
    `roles:` map names as such - not between everyone it happens to mention."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        for pid in (_SOC_A, _SOC_B, _SOC_C):
            _write(self.root / 'people' / f'p_{pid}.md', _soc_person(pid))

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _write_source(self, claims: str) -> None:
        _write(self.root / 'sources' / 'letter_S-8888888888.md',
               '---\nid: S-8888888888\ntitle: A letter\n'
               'source_type: correspondence\n---\n\n'
               f'## Claims\n```yaml\n{claims}```\n')

    def _soc_claim(self, subtype: str, persons: list,
                   roles: dict | None = None) -> str:
        text = ('- id: C-9999999999\n'
                f'  value: "{subtype}s from the old street"\n'
                '  type: relationship\n'
                f'  subtype: {subtype}\n'
                f'  persons: [{", ".join(persons)}]\n'
                '  status: accepted\n'
                '  reviewed: 2026-01-01\n'
                '  date: 1912\n')
        if roles:
            text += '  roles:\n'
            for role_name, who in roles.items():
                text += f'    {role_name}: [{", ".join(who)}]\n'
        return text

    def _edges(self, rel: str) -> set:
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        try:
            return {
                (p, o) for p, o in conn.execute(
                    'SELECT person_id, other_id FROM relationships WHERE rel = ?',
                    (rel,))
            }
        finally:
            conn.close()

    def test_bystander_named_only_in_persons_gets_no_friend_edge(self) -> None:
        # The reporter's shape: two real friends, plus one person the anecdote
        # merely runs through. roles: names the two; the third must stay out.
        self._write_source(self._soc_claim(
            'friend', [_SOC_A, _SOC_B, _SOC_C],
            roles={'friend': [_SOC_A, _SOC_B]}))
        index.build_index(self.root, {})
        self.assertEqual(
            self._edges('friend'),
            {(_SOC_A.lower(), _SOC_B.lower()), (_SOC_B.lower(), _SOC_A.lower())},
            'a friend claim must pair the people named under roles: friend:, '
            'never every person it happens to name')

    def test_the_two_people_roles_names_do_get_their_edge(self) -> None:
        # The other half of the two-sided rule: scoping must not cost the edge
        # the claim actually asserts.
        self._write_source(self._soc_claim(
            'neighbor', [_SOC_A, _SOC_B, _SOC_C],
            roles={'neighbor': [_SOC_A, _SOC_C]}))
        index.build_index(self.root, {})
        self.assertEqual(
            self._edges('neighbor'),
            {(_SOC_A.lower(), _SOC_C.lower()), (_SOC_C.lower(), _SOC_A.lower())})

    def test_three_named_neighbours_all_pair_when_roles_names_all_three(self) -> None:
        # Unlike a marriage, three IS an ordinary shape here: one claim can
        # record that three neighbours all knew one another.
        self._write_source(self._soc_claim(
            'neighbor', [_SOC_A, _SOC_B, _SOC_C],
            roles={'neighbor': [_SOC_A, _SOC_B, _SOC_C]}))
        index.build_index(self.root, {})
        self.assertEqual(len(self._edges('neighbor')), 6)

    def test_legacy_claim_with_no_roles_map_still_pairs_everyone(self) -> None:
        # Back-compatibility bargain: these claims were written before roles:
        # was expected on them, and must keep deriving exactly as they did.
        self._write_source(self._soc_claim(
            'associate', [_SOC_A, _SOC_B, _SOC_C]))
        index.build_index(self.root, {})
        self.assertEqual(len(self._edges('associate')), 6)

    def test_a_person_named_as_something_else_is_never_made_a_friend(self) -> None:
        # The claim answered the question and said no: it calls this person a
        # parent, so pairing them as friends contradicts the claim in its own
        # words.
        self._write_source(self._soc_claim(
            'friend', [_SOC_A, _SOC_B, _SOC_C],
            roles={'friend': [_SOC_A], 'parent': [_SOC_C]}))
        index.build_index(self.root, {})
        self.assertEqual(self._edges('friend'), set())


# ── A death claim ends only the deceased's marriage (#126, same root cause) ───
#
# `death` closes the spouse edges of everyone the claim names, and a death
# certificate names more than the deceased - the surviving spouse, and the
# married son who reported the death. That son's OWN marriage was then recorded
# as ending on his father's death date.

_DTH_DEAD = 'P-dd11dd11dd'
_DTH_SON = 'P-ss22ss22ss'
_DTH_WIFE = 'P-ww33ww33ww'

_DTH_NAMES = {_DTH_DEAD: 'Elias Marr', _DTH_SON: 'Peter Marr',
              _DTH_WIFE: 'Iris Marr'}


class DeathClaimRoleScopingTests(unittest.TestCase):
    """A death claim ends the marriage of the person who died, not of the
    relatives who signed the certificate."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        for pid, name in _DTH_NAMES.items():
            _write(self.root / 'people' / f'p_{pid}.md',
                   f'---\nid: {pid}\nname: {name}\nliving: false\n'
                   f'aliases: [{pid}, {name}]\n---\n\n# {name}\n')
        # The son's own marriage, twenty years before his father's death.
        _write(self.root / 'sources' / 'wedding_S-6666666666.md',
               '---\nid: S-6666666666\ntitle: Marriage record\n'
               'source_type: vital-record\n---\n\n## Claims\n```yaml\n'
               '- id: C-5555555555\n'
               '  value: "married"\n'
               '  type: marriage\n'
               f'  persons: [{_DTH_SON}, {_DTH_WIFE}]\n'
               '  status: accepted\n'
               '  reviewed: 2026-01-01\n'
               '  date: 1900\n'
               '```\n')

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _write_death(self, roles: dict | None) -> None:
        text = ('- id: C-4444444444\n'
                '  value: "died"\n'
                '  type: death\n'
                f'  persons: [{_DTH_DEAD}, {_DTH_SON}]\n'
                '  status: accepted\n'
                '  reviewed: 2026-01-01\n'
                '  date: 1920\n')
        if roles:
            text += '  roles:\n'
            for role_name, who in roles.items():
                text += f'    {role_name}: [{", ".join(who)}]\n'
        _write(self.root / 'sources' / 'death_S-7777777777.md',
               '---\nid: S-7777777777\ntitle: Death record\n'
               'source_type: vital-record\n---\n\n'
               f'## Claims\n```yaml\n{text}```\n')

    def _son_marriage_end(self):
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        try:
            row = conn.execute(
                "SELECT date_end FROM relationships WHERE rel = 'spouse' "
                'AND person_id = ? AND other_id = ?',
                (_DTH_SON.lower(), _DTH_WIFE.lower())).fetchone()
            return row[0] if row else 'NO EDGE'
        finally:
            conn.close()

    def test_the_informant_sons_own_marriage_is_not_ended(self) -> None:
        # roles: calls the son a child of the deceased. He is on the record
        # because he reported the death, not because he died.
        self._write_death(roles={'child': [_DTH_SON]})
        index.build_index(self.root, {})
        self.assertIsNone(
            self._son_marriage_end(),
            'a death claim must not close the marriage of a relative it names; '
            "only the deceased's spouse edges end")

    def test_a_legacy_death_claim_naming_two_people_with_no_roles_ends_nobodys_marriage(
            self) -> None:
        # No roles: map, and TWO people named (the deceased and his son, who
        # reported the death) - the claim has genuinely not said which of
        # them died. Ending either marriage would be a guess: the old
        # behaviour ("no roles: means everyone") ended the SON's marriage too,
        # which is the exact bug this class's own docstring names ("a death
        # claim ends the marriage of the person who died, not of the
        # relatives who signed the certificate") - #126, reopened, found this
        # same shape still live via the summary/chart fields, and the fix
        # applies equally here: a missing date_end is recoverable by adding
        # roles:, a false one closing a living relative's marriage is not.
        self._write_death(roles=None)
        index.build_index(self.root, {})
        self.assertIsNone(
            self._son_marriage_end(),
            'an unroled, multi-person death claim must not guess whose '
            'marriage to end')

    def test_a_legacy_death_claim_naming_only_the_deceased_still_ends_their_marriage(
            self) -> None:
        # A death claim naming JUST the deceased, no roles: map, no second
        # person to be ambiguous about - the pre-#126 "no roles: means
        # everyone" fallback is still exactly right and safe for this shape,
        # since "everyone" here is one person.
        text = ('- id: C-4444444444\n'
                '  value: "died"\n'
                '  type: death\n'
                f'  persons: [{_DTH_DEAD}]\n'
                '  status: accepted\n'
                '  reviewed: 2026-01-01\n'
                '  date: 1920\n')
        _write(self.root / 'sources' / 'death_S-7777777777.md',
               '---\nid: S-7777777777\ntitle: Death record\n'
               'source_type: vital-record\n---\n\n'
               f'## Claims\n```yaml\n{text}```\n')
        # The deceased's OWN marriage (not the son's - the son isn't even
        # named on this claim) should still close.
        _write(self.root / 'sources' / 'wedding_S-8888888888.md',
               '---\nid: S-8888888888\ntitle: Marriage record\n'
               'source_type: vital-record\n---\n\n## Claims\n```yaml\n'
               '- id: C-3333333333\n'
               '  value: "married"\n'
               '  type: marriage\n'
               f'  persons: [{_DTH_DEAD}, {_DTH_WIFE}]\n'
               '  status: accepted\n'
               '  reviewed: 2026-01-01\n'
               '  date: 1890\n```\n')
        index.build_index(self.root, {})
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        try:
            row = conn.execute(
                "SELECT date_end FROM relationships WHERE rel = 'spouse' "
                'AND person_id = ? AND other_id = ?',
                (_DTH_DEAD.lower(), _DTH_WIFE.lower())).fetchone()
        finally:
            conn.close()
        self.assertEqual(row[0] if row else 'NO EDGE', '1920-01-01')


# ── Blank-vs-omitted None bug sweep (proactive audit past #157/PR #157) ─────
#
# PR #157 fixed `source_files.copy`/`date_edtf` for the exact hazard covered
# above: `str(x.get(key, ''))` (or `str(x.get(key, '')) or None`) only
# guards the OMITTED-key case - a bare `key:` line with nothing after the
# colon parses as an explicit YAML null, the key IS present, so the `.get()`
# default never fires and `str(None)` produces the literal four-character
# text 'None', stored/rendered as though it were a real value. This sweep
# checks every OTHER optional column `_index_person`/`_index_source`/
# `_index_places` populate for the identical shape. Each class below writes
# a fixture with the field BLANK (bare `key:`) and a sibling with the key
# OMITTED entirely, and asserts both land on the exact same value - never
# the string 'None' - plus one fixture with the field genuinely populated,
# to confirm the fix does not disturb the real round trip.

_PERSON_OPTIONAL_BLANK = '''---
id: P-bbbbbbbbb1
name: Blank Fields Person
living: false
sex:
tier:
status:
merged_into:
birth:
death:
---

# Blank Fields Person
'''

_PERSON_OPTIONAL_OMITTED = '''---
id: P-bbbbbbbbb2
name: Omitted Fields Person
living: false
---

# Omitted Fields Person
'''

_PERSON_OPTIONAL_POPULATED = '''---
id: P-bbbbbbbbb3
name: Populated Fields Person
living: false
sex: F
tier: curated
status: active
merged_into: P-ccccccccc1
birth: 1900
death: 1980
---

# Populated Fields Person
'''


class PersonOptionalFieldsBlankVsOmittedTests(unittest.TestCase):
    """`_index_person`'s persons INSERT read `sex`/`tier`/`status`/
    `merged_into`/`birth`/`death` with the same broken shape PR #157 fixed
    for `source_files.copy`/`date_edtf`: `tier`/`status` used
    `str(meta.get(key, default))` (the `default` only fires when the key is
    missing, never when it is present-but-blank), and `merged_into`/`birth`/
    `death` used `str(meta.get(key, '')) or None` (which looks like it
    guards blank too, but `str()` runs BEFORE the `or`, so a blank value
    becomes the string 'None' first and the `or None` - checking a truthy
    non-empty string - never fires). `sex` had no guard at all. A bare
    `sex:`/`tier:`/`status:`/`merged_into:`/`birth:`/`death:` line (YAML
    null) must land exactly like an omitted key, never as the text 'None'."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        _write(self.root / 'people' / 'blank__fields_P-bbbbbbbbb1.md',
               _PERSON_OPTIONAL_BLANK)
        _write(self.root / 'people' / 'omitted__fields_P-bbbbbbbbb2.md',
               _PERSON_OPTIONAL_OMITTED)
        _write(self.root / 'people' / 'populated__fields_P-bbbbbbbbb3.md',
               _PERSON_OPTIONAL_POPULATED)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _row(self, pid: str) -> dict:
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        conn.row_factory = sqlite3.Row
        try:
            row = conn.execute(
                'SELECT sex, tier, status, merged_into, birth, death '
                'FROM persons WHERE id = ?', (pid.lower(),)).fetchone()
            return dict(row)
        finally:
            conn.close()

    def test_blank_and_omitted_fields_land_identically_never_the_string_none(self) -> None:
        index.build_index(self.root, {})
        blank = self._row('P-bbbbbbbbb1')
        omitted = self._row('P-bbbbbbbbb2')
        self.assertEqual(blank, omitted)
        self.assertEqual(blank['sex'], '')
        self.assertEqual(blank['tier'], 'stub')
        self.assertEqual(blank['status'], 'active')
        self.assertIsNone(blank['merged_into'])
        self.assertIsNone(blank['birth'])
        self.assertIsNone(blank['death'])
        for value in blank.values():
            self.assertNotEqual(value, 'None')

    def test_populated_fields_still_round_trip(self) -> None:
        index.build_index(self.root, {})
        row = self._row('P-bbbbbbbbb3')
        self.assertEqual(row['sex'], 'F')
        self.assertEqual(row['tier'], 'curated')
        self.assertEqual(row['status'], 'active')
        self.assertEqual(row['merged_into'], 'p-ccccccccc1')
        self.assertEqual(row['birth'], '1900')
        self.assertEqual(row['death'], '1980')

    def test_a_second_full_build_is_idempotent(self) -> None:
        # There is no separate upsert_person entrypoint (persons only index
        # through the full-build path, unlike sources' upsert_source) - the
        # symmetric check available here is that rebuilding twice lands on
        # the exact same values, not a drifting or re-corrupted one.
        index.build_index(self.root, {})
        before = {pid: self._row(pid) for pid in
                  ('P-bbbbbbbbb1', 'P-bbbbbbbbb2', 'P-bbbbbbbbb3')}
        index.build_index(self.root, {})
        for pid, expected in before.items():
            self.assertEqual(self._row(pid), expected)


class PersonNameBlankVsOmittedTests(unittest.TestCase):
    """`_index_person` read `name` as `str(meta.get('name', '')) or 'unknown'`
    - the same str()-before-or ordering bug: a blank `name:` line landed as
    the literal text 'None' (a truthy string, so the `or 'unknown'` fallback
    never fired) instead of falling back to 'unknown' the way an actually
    missing `name:` key already did."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        _write(self.root / 'people' / 'blank__name_P-bbbbbbbbb4.md',
               '---\nid: P-bbbbbbbbb4\nname:\nliving: false\n---\n\n# Blank Name\n')
        _write(self.root / 'people' / 'omitted__name_P-bbbbbbbbb5.md',
               '---\nid: P-bbbbbbbbb5\nliving: false\n---\n\n# Omitted Name\n')

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _name(self, pid: str) -> str:
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        try:
            row = conn.execute('SELECT name FROM persons WHERE id = ?',
                                (pid.lower(),)).fetchone()
            return row[0]
        finally:
            conn.close()

    def test_blank_name_falls_back_to_unknown_like_an_omitted_name_does(self) -> None:
        index.build_index(self.root, {})
        self.assertEqual(self._name('P-bbbbbbbbb4'), 'unknown')
        self.assertEqual(self._name('P-bbbbbbbbb5'), 'unknown')


_SOURCE_OPTIONAL_BLANK = '''---
id: S-bbbbbbbbb1
title: Blank Fields Source
source_type: photo
source_date:
repository:
source_class:
status:
superseded_by:
---

## Notes
Blank optional fields.
'''

_SOURCE_OPTIONAL_OMITTED = '''---
id: S-bbbbbbbbb2
title: Omitted Fields Source
source_type: photo
---

## Notes
Omitted optional fields.
'''

_SOURCE_OPTIONAL_POPULATED = '''---
id: S-bbbbbbbbb3
title: Populated Fields Source
source_type: photo
source_date: 1900
repository: family collection
source_class: original
status: active
superseded_by: S-ccccccccc1
---

## Notes
Populated optional fields.
'''


class SourceOptionalFieldsBlankVsOmittedTests(unittest.TestCase):
    """`_index_source`'s sources INSERT read `source_date`/`repository`/
    `source_class`/`status`/`superseded_by` with the same broken shape as
    the persons table above (`status` had a default that only fired on a
    missing key; `superseded_by` used the str()-before-or ordering bug;
    `repository`/`source_class`/`source_date` had no guard at all, so a
    blank line indexed as the literal text 'None' - rendered on the source
    page as a fake date/repository/class instead of the blank the record
    actually wrote)."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        _write(self.root / 'sources' / 'photo' / 'blank_S-bbbbbbbbb1.md',
               _SOURCE_OPTIONAL_BLANK)
        _write(self.root / 'sources' / 'photo' / 'omitted_S-bbbbbbbbb2.md',
               _SOURCE_OPTIONAL_OMITTED)
        _write(self.root / 'sources' / 'photo' / 'populated_S-bbbbbbbbb3.md',
               _SOURCE_OPTIONAL_POPULATED)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _row(self, sid: str) -> dict:
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        conn.row_factory = sqlite3.Row
        try:
            row = conn.execute(
                'SELECT date_edtf, repository, source_class, status, superseded_by '
                'FROM sources WHERE id = ?', (sid.lower(),)).fetchone()
            return dict(row)
        finally:
            conn.close()

    def test_blank_and_omitted_fields_land_identically_never_the_string_none(self) -> None:
        index.build_index(self.root, {})
        blank = self._row('S-bbbbbbbbb1')
        omitted = self._row('S-bbbbbbbbb2')
        self.assertEqual(blank, omitted)
        self.assertIsNone(blank['date_edtf'])
        self.assertEqual(blank['repository'], '')
        self.assertEqual(blank['source_class'], '')
        self.assertEqual(blank['status'], 'active')
        self.assertIsNone(blank['superseded_by'])
        for value in blank.values():
            self.assertNotEqual(value, 'None')

    def test_populated_fields_still_round_trip(self) -> None:
        index.build_index(self.root, {})
        row = self._row('S-bbbbbbbbb3')
        self.assertEqual(row['date_edtf'], '1900')
        self.assertEqual(row['repository'], 'family collection')
        self.assertEqual(row['source_class'], 'original')
        self.assertEqual(row['status'], 'active')
        self.assertEqual(row['superseded_by'], 's-ccccccccc1')

    def test_upsert_matches_full_build(self) -> None:
        index.build_index(self.root, {})
        before = {sid: self._row(sid) for sid in
                  ('S-bbbbbbbbb1', 'S-bbbbbbbbb2', 'S-bbbbbbbbb3')}
        for sid in before:
            self.assertEqual(index.upsert_source(self.root, {}, sid.lower()), 'indexed')
        for sid, expected in before.items():
            self.assertEqual(self._row(sid), expected)


_ROLE_SID = 'S-bbbbbbbbb6'
_ROLE_SOURCE = '''---
id: {sid}
title: Role column source
source_type: photo
files:
  - file: photos/1900/blank-role.jpg
    role:
  - file: photos/1900/omitted-role.jpg
  - file: photos/1900/real-role.jpg
    role: front
---
'''


class SourceFilesRoleColumnTests(unittest.TestCase):
    """`_index_source`'s file-inventory loop read `role` as
    `str(f.get('role', ''))` with no guard at all - a blank `role:` line
    indexed as the literal text 'None', which `site._role_note` renders
    straight onto the source page (`if role: parts.append(f'role: {role}')`)
    as though 'None' were a real inventory role."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        _write(
            self.root / 'sources' / 'photo' / f'roles_{_ROLE_SID.lower()}.md',
            _ROLE_SOURCE.format(sid=_ROLE_SID),
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _roles(self) -> dict:
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        try:
            return dict(conn.execute(
                'SELECT path, role FROM source_files WHERE source_id = ?',
                (_ROLE_SID.lower(),)))
        finally:
            conn.close()

    def test_blank_role_matches_omitted_role_never_the_string_none(self) -> None:
        index.build_index(self.root, {})
        roles = self._roles()
        self.assertEqual(roles['photos/1900/blank-role.jpg'], '')
        self.assertEqual(roles['photos/1900/omitted-role.jpg'], '')
        self.assertEqual(roles['photos/1900/real-role.jpg'], 'front')
        for value in roles.values():
            self.assertNotEqual(value, 'None')


_CLAIM_OPT_SID = 'S-bbbbbbbbb7'
_CLAIM_OPT_SOURCE = '''---
id: {sid}
title: Claim optional fields source
source_type: interview
---

## Claims
```yaml
- id: C-bbbbbbbbb1
  value: "blank fields claim"
  type: occupation
  persons: [P-aaaaaaaaaa]
  status: suggested
  date:
  subtype:
  place_text:
  reviewed:
  confidence:
  information:
  evidence:
  asset:
  anchor:
  hypothesis:
  significance:
  significance_reason:
  notes:

- id: C-bbbbbbbbb2
  value: "omitted fields claim"
  type: occupation
  persons: [P-aaaaaaaaaa]
  status: suggested

- id: C-bbbbbbbbb3
  value: "populated fields claim"
  type: relationship
  persons: [P-aaaaaaaaaa]
  roles: {{child: [P-aaaaaaaaaa]}}
  status: accepted
  date: 1900
  subtype: adoptive
  place_text: "Fairview, Kansas"
  reviewed: 2026-01-01
  confidence: high
  information: primary
  evidence: direct
  asset: b-back
  anchor: "00:01:00"
  hypothesis: H-ccccccccc1
  significance: vital
  significance_reason: "linchpin of the identification"
  notes: "a note"
```
'''

_CLAIM_OPT_COLUMNS = (
    'date_edtf', 'subtype', 'place_text', 'reviewed', 'confidence',
    'information', 'evidence', 'anchor', 'hypothesis', 'notes',
)


class ClaimOptionalFieldsBlankVsOmittedTests(unittest.TestCase):
    """SPEC §8.4's "other optional fields, present only when used" block -
    `subtype`/`place_text`/`reviewed`/`confidence`/`information`/`evidence`/
    `asset`/`anchor`/`hypothesis`/`significance`/`significance_reason`/
    `notes`/`date` - all read `str(claim.get(key, '')) or None`. That looks
    like it guards the blank-line case, but `str()` runs on the raw `.get()`
    result BEFORE the `or`: a bare `key:` line parses as YAML null, so
    `str(None)` produces the STRING 'None' first, and `'None' or None`
    stays 'None' - a non-empty string is truthy, so the fallback never
    fires. Every field in `_CLAIM_OPT_COLUMNS` must land as SQL NULL for
    both the blank and the omitted form, and round-trip correctly when
    genuinely populated."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        _write(
            self.root / 'sources' / 'interview' / f'opt_{_CLAIM_OPT_SID.lower()}.md',
            _CLAIM_OPT_SOURCE.format(sid=_CLAIM_OPT_SID),
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _row(self, cid: str) -> dict:
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        conn.row_factory = sqlite3.Row
        try:
            row = conn.execute(
                f'SELECT {", ".join(_CLAIM_OPT_COLUMNS)} FROM claims WHERE id = ?',
                (cid.lower(),)).fetchone()
            return dict(row)
        finally:
            conn.close()

    def test_blank_and_omitted_fields_land_identically_never_the_string_none(self) -> None:
        index.build_index(self.root, {})
        blank = self._row('C-bbbbbbbbb1')
        omitted = self._row('C-bbbbbbbbb2')
        self.assertEqual(blank, omitted)
        for column, value in blank.items():
            self.assertIsNone(value, column)
            self.assertNotEqual(value, 'None', column)

    def test_populated_fields_still_round_trip(self) -> None:
        index.build_index(self.root, {})
        row = self._row('C-bbbbbbbbb3')
        self.assertEqual(row['date_edtf'], '1900')
        self.assertEqual(row['subtype'], 'adoptive')
        self.assertEqual(row['place_text'], 'Fairview, Kansas')
        self.assertEqual(row['reviewed'], '2026-01-01')
        self.assertEqual(row['confidence'], 'high')
        self.assertEqual(row['information'], 'primary')
        self.assertEqual(row['evidence'], 'direct')
        self.assertEqual(row['anchor'], '00:01:00')
        self.assertEqual(row['hypothesis'], 'h-ccccccccc1')
        self.assertEqual(row['notes'], 'a note')

    def test_retired_claim_fields_are_not_indexed(self) -> None:
        # SPEC 2.1 dropped a claim's `asset:` and the `significance:` override
        # (with its `significance_reason:`): an old record still carrying them
        # indexes cleanly, and the index keeps no column for them.
        index.build_index(self.root, {})
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        try:
            cols = {r[1] for r in conn.execute('PRAGMA table_info(claims)')}
        finally:
            conn.close()
        for gone in ('asset', 'significance_override', 'significance_reason'):
            self.assertNotIn(gone, cols)

    def test_upsert_matches_full_build(self) -> None:
        index.build_index(self.root, {})
        before = {cid: self._row(cid) for cid in
                  ('C-bbbbbbbbb1', 'C-bbbbbbbbb2', 'C-bbbbbbbbb3')}
        self.assertEqual(
            index.upsert_source(self.root, {}, _CLAIM_OPT_SID.lower()), 'indexed')
        for cid, expected in before.items():
            self.assertEqual(self._row(cid), expected)


class PlaceHistoryPeriodColumnTests(unittest.TestCase):
    """`_index_places`'s history loop read `period` as
    `str(h.get('period', ''))` with no guard - a blank `period:` line inside
    a `history:` entry indexed as the literal text 'None' in
    `place_history.period_edtf` instead of NULL, and fed that same text into
    `edtf_bounds` as an unparseable "date"."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / 'places').mkdir(parents=True)
        _write(
            self.root / 'places' / 'places.yaml',
            '- id: L-bbbbbbbbb1\n'
            '  name: Blank History Place\n'
            '  history:\n'
            '    - period:\n'
            '      hierarchy: Somewhere Territory\n'
            '- id: L-bbbbbbbbb2\n'
            '  name: Omitted History Place\n'
            '  history:\n'
            '    - hierarchy: Somewhere Else Territory\n'
            '- id: L-bbbbbbbbb3\n'
            '  name: Populated History Place\n'
            '  history:\n'
            '    - period: "1900/1910"\n'
            '      hierarchy: Somewhere Real Territory\n',
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _period(self, pid: str) -> str | None:
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        try:
            row = conn.execute(
                'SELECT period_edtf FROM place_history WHERE place_id = ?',
                (pid.lower(),)).fetchone()
            return row[0] if row else 'NO ROW'
        finally:
            conn.close()

    def test_blank_period_matches_omitted_period_never_the_string_none(self) -> None:
        index.build_index(self.root, {})
        blank = self._period('L-bbbbbbbbb1')
        omitted = self._period('L-bbbbbbbbb2')
        self.assertEqual(blank, omitted)
        self.assertIsNone(blank)
        self.assertNotEqual(blank, 'None')

    def test_populated_period_still_round_trips(self) -> None:
        index.build_index(self.root, {})
        self.assertEqual(self._period('L-bbbbbbbbb3'), '1900/1910')
