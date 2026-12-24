"""The five optional source fields relatives will read (SPEC §14, Appendix A.6).

What the owner gets: a source can carry a title written for relatives
(`display_title:`), a sentence or two for them (`display_note:`), the name as
the record prints it and what tied it to the person (`named_as:`), a link to
another copy of the same record (`copy_of:`), and a poem or drawing can be
filed as what it is (`source_type: creative-work`, its maker an `authorship`
event claim). These tests pin the foundation: the archive reads each field,
the index keeps it, and `fha lint` says plainly when one is written in a way
the tools cannot use. Expected answers come from SPEC §14, Appendix A.6 and
TOOLING §2 and §3 (W193, W215, W216). Temp fixtures only.

Run: py -3.14 -m pytest tests/test_source_reader_fields.py
"""

from __future__ import annotations

import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import _lib  # noqa: E402
import index  # noqa: E402
import lint  # noqa: E402
from _lib import load_fha_yaml  # noqa: E402

THOMAS = 'p-aaaaaaaaaa'
ETHEL = 'p-bbbbbbbbbb'
COUNTY = 's-1111111111'
STATE = 's-2222222222'
CARD = 's-3333333333'


class _Archive(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        # A cleanup, not tearDown: an index connection a test opens is closed
        # first (cleanups run last-added first), so Windows can delete the file.
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        (self.root / 'people').mkdir()
        (self.root / 'sources' / 'vital-record').mkdir(parents=True)
        (self.root / 'fha.yaml').write_text('roots:\n  documents: documents\n', encoding='utf-8')
        self.person(THOMAS, 'Thomas Hartley')
        self.person(ETHEL, 'Ethel Hartley')

    def person(self, pid: str, name: str) -> None:
        first, last = name.lower().split()[0], name.lower().split()[-1]
        (self.root / 'people' / f'{last}__{first}_{pid}.md').write_text(
            f'---\nid: {pid}\nname: {name}\nsex: M\nliving: false\ntier: stub\n---\n\n'
            f'# {name}\n', encoding='utf-8')

    def source(self, sid: str, extra: str = '', *, title: str = 'Birth card',
               people: str = f'  - "[[{ETHEL}|Ethel Hartley]]"\n',
               source_type: str = 'vital-record', claims: str = '') -> Path:
        path = self.root / 'sources' / 'vital-record' / f'card_{sid}.md'
        body = f'\n## Claims\n```yaml\n{claims}```\n' if claims else '\n'
        path.write_text(
            f'---\nid: {sid}\ntitle: {title}\nsource_type: {source_type}\n'
            f'people:\n{people}{extra}created: 2026-01-01\n---\n{body}',
            encoding='utf-8')
        return path

    def findings(self, code: str) -> list:
        found, _reg = lint._run_lint_core(self.root, load_fha_yaml(self.root))
        return [f for f in found if f.code == code]


# ── Reading the fields (_lib) ────────────────────────────────────────────────

class ReadingTests(unittest.TestCase):
    def test_display_title_is_one_line_of_text(self) -> None:
        self.assertEqual(_lib.source_display_title(
            {'display_title': ' Recites at the church social, March 1879 '}),
            'Recites at the church social, March 1879')
        self.assertIsNone(_lib.source_display_title({}))
        self.assertIsNone(_lib.source_display_title({'display_title': None}))
        self.assertIsNone(_lib.source_display_title({'display_title': ['a', 'b']}))
        self.assertIsNone(_lib.source_display_title({'display_title': 'one\ntwo'}))

    def test_display_note_reads_as_one_paragraph(self) -> None:
        self.assertEqual(_lib.source_display_note(
            {'display_note': 'A household in Easton.\nIt is probably a different man.\n'}),
            'A household in Easton. It is probably a different man.')
        self.assertIsNone(_lib.source_display_note({'display_note': {'a': 1}}))
        self.assertIsNone(_lib.source_display_note({'display_note': '  '}))

    def test_copy_of_takes_one_id_a_list_or_a_link(self) -> None:
        self.assertEqual(_lib.source_copy_of({'copy_of': 'S-1111111111'}),
                         ([COUNTY], []))
        self.assertEqual(_lib.source_copy_of(
            {'copy_of': [COUNTY, f'[[{STATE}|State copy]]', COUNTY]}),
            ([COUNTY, STATE], []))
        self.assertEqual(_lib.source_copy_of({'copy_of': ['the state copy', THOMAS]}),
                         ([], ['the state copy', THOMAS]))
        self.assertEqual(_lib.source_copy_of({}), ([], []))

    def test_named_as_entries(self) -> None:
        entries, problems = _lib.source_named_as({'named_as': [
            {'person': f'[[{THOMAS}|Thomas Hartley]]', 'as_written': ' T. E.  Hartley, Clerk ',
             'identified_by': ['Initials', 'place']},
            {'person': ETHEL, 'as_written': 'Ethel', 'identified_by': 'family'},
        ]})
        self.assertEqual(problems, [])
        self.assertEqual([e['person'] for e in entries], [THOMAS, ETHEL])
        self.assertEqual(entries[0]['as_written'], 'T. E. Hartley, Clerk')
        self.assertEqual(entries[0]['identified_by'], ['initials', 'place'])
        self.assertEqual(entries[1]['identified_by'], ['family'])

    def test_named_as_problems_are_plain(self) -> None:
        _entries, problems = _lib.source_named_as({'named_as': 'T. E. Hartley'})
        self.assertEqual(len(problems), 1)
        _entries, problems = _lib.source_named_as({'named_as': [
            {'person': THOMAS, 'as_written': ''},
            {'as_written': 'T. E. Hartley'},
            {'person': ETHEL, 'as_written': 'E. H.', 'as-written': 'x'},
            {'person': ETHEL, 'as_written': 'E. H.', 'identified_by': {'a': 1}},
        ]})
        self.assertEqual(len(problems), 4, problems)

    def test_identified_by_spellings(self) -> None:
        self.assertEqual(_lib.identified_by_word('Full Name'), 'full-name')
        self.assertEqual(_lib.identified_by_word('surname_only'), 'surname-only')
        self.assertEqual(_lib.identified_by_near_miss('initial'), 'initials')
        self.assertEqual(_lib.identified_by_near_miss('surname'), 'surname-only')
        self.assertEqual(_lib.identified_by_near_miss('places'), 'place')
        self.assertIsNone(_lib.identified_by_near_miss('initials'))
        self.assertIsNone(_lib.identified_by_near_miss('signature'))
        # A bare 'name' may be a surname-only match; never steer it to full-name.
        self.assertIsNone(_lib.identified_by_near_miss('name'))

    def test_creative_work_is_a_source_type(self) -> None:
        self.assertIn('creative-work', _lib.SOURCE_TYPES)
        self.assertIn('creative-work', _lib.source_type_list())

    def test_authorship_is_an_event_subtype_spelled_one_way(self) -> None:
        self.assertIn('authorship', _lib.CLAIM_SUBTYPE_WORDS)

    def test_key_order_places_the_new_fields(self) -> None:
        order = _lib.SOURCE_FRONTMATTER_KEY_ORDER
        self.assertEqual(order[order.index('title') + 1:order.index('title') + 3],
                         ('display_title', 'display_note'))
        self.assertEqual(order[order.index('places') + 1], 'named_as')
        self.assertEqual(order[order.index('original') + 1], 'copy_of')

    def test_free_text_fields_cover_the_reader_text(self) -> None:
        fields = _lib.SOURCE_FREE_TEXT_FIELDS
        self.assertEqual(fields['display_title'], _lib.TEXT)
        self.assertEqual(fields['display_note'], _lib.TEXT)
        self.assertEqual(fields['named_as'], {'as_written': _lib.TEXT})


# ── The index keeps them ─────────────────────────────────────────────────────

class IndexTests(_Archive):
    def build(self) -> sqlite3.Connection:
        index.build_index(self.root, {})
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        self.addCleanup(conn.close)
        return conn

    def test_schema_version(self) -> None:
        self.assertGreaterEqual(_lib.INDEX_SCHEMA_VERSION, 25)

    def test_reader_title_and_note_stored(self) -> None:
        self.source(COUNTY, 'display_title: Ethel\'s birth, county copy\n'
                            'display_note: Typed by the county clerk.\n')
        self.source(STATE)
        conn = self.build()
        rows = dict((r[0], r[1:]) for r in conn.execute(
            'SELECT id, display_title, display_note FROM sources'))
        self.assertEqual(rows[COUNTY], ("Ethel's birth, county copy", 'Typed by the county clerk.'))
        self.assertEqual(rows[STATE], (None, None))

    def test_copy_of_rows_as_written(self) -> None:
        self.source(COUNTY)
        self.source(STATE, f'copy_of: {COUNTY.upper()}\n')
        conn = self.build()
        self.assertEqual(conn.execute('SELECT source_id, copy_of FROM source_copies').fetchall(),
                         [(STATE, COUNTY)])

    def test_named_as_rows_resolve_the_person(self) -> None:
        self.source(CARD, 'named_as:\n'
                          '  - person: "[[Thomas Hartley]]"\n'
                          '    as_written: T. E. Hartley, Clerk\n'
                          '    identified_by: [initials, place]\n',
                    people=f'  - "[[{THOMAS}|Thomas Hartley]]"\n')
        conn = self.build()
        self.assertEqual(
            conn.execute('SELECT source_id, person_id, position, as_written, identified_by '
                         'FROM source_named_as').fetchall(),
            [(CARD, THOMAS, 0, 'T. E. Hartley, Clerk', 'initials\nplace')])

    def test_named_as_words_are_kept_as_written(self) -> None:
        self.source(CARD, 'named_as:\n'
                          '  - person: "[[Thomas Hartley]]"\n'
                          '    as_written: T. Hartley\n'
                          '    identified_by: [Initials, DNA]\n',
                    people=f'  - "[[{THOMAS}|Thomas Hartley]]"\n')
        conn = self.build()
        self.assertEqual(conn.execute('SELECT identified_by FROM source_named_as').fetchall(),
                         [('Initials\nDNA',)])

    def test_targeted_update_matches_a_full_rebuild(self) -> None:
        from index_equivalence import assert_matches_full_rebuild
        self.source(COUNTY)
        path = self.source(STATE)
        self.build()
        path.write_text(path.read_text(encoding='utf-8').replace(
            'created:', f'copy_of: {COUNTY}\ndisplay_title: State copy\nnamed_as:\n'
                        f'  - person: {ETHEL}\n    as_written: Ethel M. Hartley\n'
                        'created:'), encoding='utf-8')
        index.update_index(self.root, load_fha_yaml(self.root), ids=[STATE])
        assert_matches_full_rebuild(self, self.root, load_fha_yaml(self.root))


# ── fha lint ─────────────────────────────────────────────────────────────────

class ReaderTextLintTests(_Archive):
    def test_display_title_as_a_list_warns(self) -> None:
        self.source(CARD, 'display_title:\n  - Recites\n  - at the social\n')
        found = self.findings('W193')
        self.assertEqual(len(found), 1, found)
        self.assertIn('display_title:', found[0].message)

    def test_display_note_as_a_mapping_warns(self) -> None:
        self.source(CARD, 'display_note:\n  why: kept as a lead\n')
        found = self.findings('W193')
        self.assertEqual(len(found), 1, found)
        self.assertIn('display_note:', found[0].message)

    def test_good_reader_text_is_quiet(self) -> None:
        self.source(CARD, 'display_title: Recites at the church social, March 1879\n'
                          'display_note: >\n  Thomas reading at the church social,\n'
                          '  as reported the next week.\n')
        self.assertEqual(self.findings('W193'), [])

    def test_creative_work_is_not_an_unknown_type(self) -> None:
        self.source(CARD, source_type='creative-work', claims=(
            f'- id: c-1111111111\n  type: event\n  subtype: authorship\n'
            f'  persons: ["[[{THOMAS}|Thomas Hartley]]"]\n  value: wrote the poem\n'
            '  status: suggested\n  confidence: medium\n'))
        self.assertEqual(self.findings('W109'), [])


class CopyOfLintTests(_Archive):
    def test_a_good_link_is_quiet(self) -> None:
        self.source(COUNTY)
        self.source(STATE, f'copy_of: {COUNTY}\n')
        self.assertEqual(self.findings('W215'), [])

    def test_a_missing_source_warns(self) -> None:
        self.source(STATE, f'copy_of: {COUNTY}\n')
        found = self.findings('W215')
        self.assertEqual(len(found), 1, found)
        self.assertIn(COUNTY, found[0].message)

    def test_itself_warns(self) -> None:
        self.source(STATE, f'copy_of: {STATE}\n')
        found = self.findings('W215')
        self.assertEqual(len(found), 1, found)
        self.assertIn('itself', found[0].message)

    def test_not_a_source_id_warns(self) -> None:
        self.source(STATE, 'copy_of: the county copy\n')
        found = self.findings('W215')
        self.assertEqual(len(found), 1, found)
        self.assertIn('the county copy', found[0].message)

    def test_both_ways_is_a_cycle(self) -> None:
        self.source(COUNTY, f'copy_of: {STATE}\n')
        self.source(STATE, f'copy_of: {COUNTY}\n')
        found = self.findings('W215')
        self.assertEqual(len(found), 1, found)
        self.assertIn('one side', found[0].message)

    def test_a_longer_cycle_warns_once(self) -> None:
        self.source(COUNTY, f'copy_of: {STATE}\n')
        self.source(STATE, f'copy_of: {CARD}\n')
        self.source(CARD, f'copy_of: {COUNTY}\n')
        self.assertEqual(len(self.findings('W215')), 1)

    def test_a_chain_is_quiet(self) -> None:
        self.source(COUNTY)
        self.source(STATE, f'copy_of: {COUNTY}\n')
        self.source(CARD, f'copy_of: {STATE}\n')
        self.assertEqual(self.findings('W215'), [])

    def test_a_merged_away_id_reads_as_its_keeper(self) -> None:
        # The county card was merged into CARD; its old id lives in CARD's aliases.
        self.source(CARD, f'aliases:\n  - {CARD}\n  - {COUNTY}\n')
        self.source(STATE, f'copy_of: {COUNTY}\n')
        self.assertEqual(self.findings('W215'), [])


class NamedAsLintTests(_Archive):
    CARD_PEOPLE = f'  - "[[{THOMAS}|Thomas Hartley]]"\n'

    def card(self, entries: str, **kw) -> None:
        self.source(CARD, 'named_as:\n' + entries, people=self.CARD_PEOPLE, **kw)

    def test_a_good_entry_is_quiet(self) -> None:
        self.card(f'  - person: "[[{THOMAS}|Thomas Hartley]]"\n'
                  '    as_written: T. E. Hartley, Clerk\n'
                  '    identified_by: [initials, place, signature]\n')
        self.assertEqual(self.findings('W216'), [])

    def test_a_person_named_only_by_a_claim_is_on_the_source(self) -> None:
        self.source(CARD, f'named_as:\n  - person: {ETHEL}\n    as_written: Ethel M.\n',
                    people='', claims=(
                        f'- id: c-2222222222\n  type: birth\n  persons: ["[[{ETHEL}|Ethel]]"]\n'
                        '  value: born\n  status: suggested\n  confidence: high\n'))
        self.assertEqual(self.findings('W216'), [])

    def test_a_person_not_in_the_archive_warns(self) -> None:
        self.card('  - person: p-cccccccccc\n    as_written: C. Hartley\n')
        found = self.findings('W216')
        self.assertEqual(len(found), 1, found)
        self.assertIn('no record', found[0].message)

    def test_a_person_not_on_the_source_warns(self) -> None:
        self.card(f'  - person: "[[{ETHEL}|Ethel Hartley]]"\n    as_written: E. Hartley\n')
        found = self.findings('W216')
        self.assertEqual(len(found), 1, found)
        self.assertIn('people:', found[0].message)

    def test_an_empty_as_written_warns(self) -> None:
        self.card(f'  - person: {THOMAS}\n    as_written:\n')
        found = self.findings('W216')
        self.assertEqual(len(found), 1, found)
        self.assertIn('as_written:', found[0].message)

    def test_a_misspelt_identified_by_word_warns(self) -> None:
        self.card(f'  - person: {THOMAS}\n    as_written: T. E. Hartley\n'
                  '    identified_by: [initial, surname]\n')
        found = self.findings('W216')
        self.assertEqual(len(found), 2, found)
        self.assertTrue(any('`initials`' in f.message for f in found), found)
        self.assertTrue(any('`surname-only`' in f.message for f in found), found)

    def test_not_a_list_warns(self) -> None:
        self.card('  T. E. Hartley\n')
        self.assertEqual(len(self.findings('W216')), 1)

    def test_one_person_twice_warns(self) -> None:
        self.card(f'  - person: {THOMAS}\n    as_written: T. E. Hartley\n'
                  f'  - person: "[[Thomas Hartley]]"\n    as_written: Hartley\n')
        found = self.findings('W216')
        self.assertEqual(len(found), 1, found)
        self.assertIn('twice', found[0].message)


if __name__ == '__main__':
    unittest.main()
