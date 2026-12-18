"""Two copies of one record count as one witness (SPEC §8.5, Appendix A.6).

What the owner gets: Ethel Hartley's birth was typed on two cards, the
county clerk's and the state's copy. They are filed as two sources joined by
`copy_of:`, and they carry one informant's words from one day, so every tool
that counts independent records counts them once: how firmly the birth is
known (`fact_certainty`), which birth date leads her page (`vital_pick_order`),
`fha compare`'s same-origin column, `fha xref`'s corroboration candidates, the
"(N records)" on a `fha views timeline` line and
`fha metrics`' records per person. Without the link they count as two, as
before. Expected answers come from SPEC §8.5 and TOOLING §7a, §7d. Temp
fixtures only; example-archive names.

Run: py -3.14 -m pytest tests/test_copy_of_counting.py
"""

from __future__ import annotations

import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import _lib  # noqa: E402
import compare  # noqa: E402
import cooccur  # noqa: E402
import find  # noqa: E402
import index  # noqa: E402
import metrics  # noqa: E402
import views  # noqa: E402
import xref  # noqa: E402
from _lib import load_fha_yaml  # noqa: E402

ETHEL = 'p-bbbbbbbbbb'
COUNTY = 's-1111111111'
STATE = 's-2222222222'
CARD = 's-3333333333'
CENSUS = 's-4444444444'
OLD = 's-5555555555'     # an id merged away into COUNTY


def _birth(cid: str, date: str, confidence: str = 'medium') -> str:
    return (f'- id: {cid}\n  type: birth\n  persons: ["[[{ETHEL}|Ethel Hartley]]"]\n'
            f'  roles:\n    child: [{ETHEL}]\n'
            f'  value: Ethel Hartley was born\n  date: "{date}"\n  status: accepted\n'
            f'  reviewed: 2026-01-01\n  confidence: {confidence}\n')


class _Archive(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        (self.root / 'people').mkdir()
        (self.root / 'sources' / 'vital-record').mkdir(parents=True)
        (self.root / 'fha.yaml').write_text('roots:\n  documents: documents\n', encoding='utf-8')
        (self.root / 'people' / f'hartley__ethel_{ETHEL}.md').write_text(
            f'---\nid: {ETHEL}\nname: Ethel Hartley\nsex: F\nliving: false\ntier: curated\n'
            '---\n\n# Ethel Hartley\n', encoding='utf-8')

    def source(self, sid: str, extra: str = '', *, claims: str = '',
               source_class: str = 'original') -> None:
        body = f'\n## Claims\n```yaml\n{claims}```\n' if claims else '\n'
        (self.root / 'sources' / 'vital-record' / f'card_{sid}.md').write_text(
            f'---\nid: {sid}\ntitle: Birth card {sid[-2:]}\nsource_type: vital-record\n'
            f'source_class: {source_class}\n'
            f'people:\n  - "[[{ETHEL}|Ethel Hartley]]"\n{extra}created: 2026-01-01\n---\n{body}',
            encoding='utf-8')

    def two_cards(self, link: bool = True) -> None:
        self.source(COUNTY, claims=_birth('c-1111111111', '1921-03-04'))
        self.source(STATE, f'copy_of: {COUNTY}\n' if link else '',
                    claims=_birth('c-2222222222', '1921-03-04'))

    def build(self) -> sqlite3.Connection:
        index.build_index(self.root, {})
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        conn.row_factory = sqlite3.Row
        self.addCleanup(conn.close)
        return conn

    def records(self, conn) -> list[dict]:
        return [dict(r) for r in conn.execute(
            "SELECT c.id, c.type, c.date_min, c.date_max, c.place_id, c.place_text, "
            "c.source_id, c.confidence, s.source_class, s.source_type, c.date_edtf "
            "FROM claims c JOIN sources s ON s.id = c.source_id ORDER BY c.id")]


class CopyGroupTests(_Archive):
    def test_a_chain_is_one_group_keyed_by_its_lowest_id(self) -> None:
        self.source(COUNTY)
        self.source(STATE, f'copy_of: {COUNTY}\n')
        self.source(CARD, f'copy_of: {STATE}\n')
        self.source(CENSUS)
        groups = _lib.source_copy_groups(self.build())
        self.assertEqual(groups, {COUNTY: COUNTY, STATE: COUNTY, CARD: COUNTY})

    def test_a_merged_away_id_reads_as_its_keeper(self) -> None:
        self.source(COUNTY, f'aliases:\n  - {OLD}\n')
        self.source(STATE, f'copy_of: {OLD}\n')
        self.assertEqual(_lib.source_copy_groups(self.build()), {COUNTY: COUNTY, STATE: COUNTY})

    def test_an_id_no_source_holds_joins_nothing(self) -> None:
        self.source(STATE, f'copy_of: {COUNTY}\n')
        self.assertEqual(_lib.source_copy_groups(self.build()), {})


class CopyGroupReadOnceTests(_Archive):
    """A full site build weighs every relative's vitals on every page. With
    linked copies in the archive it took three times as long as without,
    because the copy groups were read from the index for each fact weighed.
    They are read once per connection, and read again after a write."""

    def count_reads(self, conn: sqlite3.Connection) -> list[str]:
        reads: list[str] = []
        conn.set_trace_callback(
            lambda sql: reads.append(sql) if 'FROM source_copies' in sql else None)
        self.addCleanup(conn.set_trace_callback, None)
        return reads

    def test_many_family_pages_read_the_groups_once(self) -> None:
        self.two_cards()
        conn = self.build()
        reads = self.count_reads(conn)
        for _ in range(25):
            _lib.family_life_events(conn, ETHEL)
        groups = _lib.source_copy_groups(conn)
        self.assertEqual(groups, {COUNTY: COUNTY, STATE: COUNTY})
        self.assertEqual(len(reads), 1, reads)

    def test_each_caller_gets_its_own_map(self) -> None:
        self.two_cards()
        conn = self.build()
        _lib.source_copy_groups(conn).clear()
        self.assertEqual(_lib.source_copy_groups(conn), {COUNTY: COUNTY, STATE: COUNTY})

    def test_a_link_added_or_removed_on_the_same_connection_is_seen(self) -> None:
        self.source(COUNTY)
        self.source(STATE)
        self.source(CARD, f'copy_of: {COUNTY}\n')
        conn = self.build()
        self.assertEqual(_lib.source_copy_groups(conn), {COUNTY: COUNTY, CARD: COUNTY})
        conn.execute('INSERT INTO source_copies(source_id, copy_of) VALUES (?, ?)',
                     (STATE, COUNTY))
        self.assertEqual(_lib.source_copy_groups(conn),
                         {COUNTY: COUNTY, STATE: COUNTY, CARD: COUNTY})
        conn.commit()
        conn.execute('DELETE FROM source_copies WHERE source_id = ?', (CARD,))
        self.assertEqual(_lib.source_copy_groups(conn), {COUNTY: COUNTY, STATE: COUNTY})

    def test_a_link_rolled_back_is_not_remembered(self) -> None:
        self.source(COUNTY)
        self.source(STATE)
        conn = self.build()
        self.assertEqual(_lib.source_copy_groups(conn), {})
        conn.execute('INSERT INTO source_copies(source_id, copy_of) VALUES (?, ?)',
                     (STATE, COUNTY))
        self.assertEqual(_lib.source_copy_groups(conn), {COUNTY: COUNTY, STATE: COUNTY})
        conn.rollback()
        self.assertEqual(_lib.source_copy_groups(conn), {})

    def test_a_write_by_another_connection_is_seen(self) -> None:
        self.source(COUNTY)
        self.source(STATE)
        conn = self.build()
        self.assertEqual(_lib.source_copy_groups(conn), {})
        other = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        self.addCleanup(other.close)
        other.execute('INSERT INTO source_copies(source_id, copy_of) VALUES (?, ?)',
                      (STATE, COUNTY))
        other.commit()
        self.assertEqual(_lib.source_copy_groups(conn), {COUNTY: COUNTY, STATE: COUNTY})

    def test_a_new_connection_to_another_archive_reads_its_own(self) -> None:
        self.two_cards()
        conn = self.build()
        self.assertEqual(_lib.source_copy_groups(conn), {COUNTY: COUNTY, STATE: COUNTY})
        conn.close()
        (self.root / 'sources' / 'vital-record' / f'card_{STATE}.md').unlink()
        self.source(STATE, claims=_birth('c-2222222222', '1921-03-04'))
        self.assertEqual(_lib.source_copy_groups(self.build()), {})


class CertaintyTests(_Archive):
    def certainty(self) -> dict:
        conn = self.build()
        recs = self.records(conn)
        return _lib.fact_certainty(conn, recs[0], recs)

    def test_two_copies_are_one_record(self) -> None:
        self.two_cards()
        found = self.certainty()
        self.assertEqual(found['pieces'], 1)
        self.assertEqual(found['level'], _lib.CERTAINTY_ONE_RECORD)

    def test_without_the_link_they_count_as_two(self) -> None:
        self.two_cards(link=False)
        found = self.certainty()
        self.assertEqual(found['pieces'], 2)
        self.assertEqual(found['level'], _lib.CERTAINTY_WELL_SUPPORTED)

    def test_a_third_independent_record_still_counts(self) -> None:
        self.two_cards()
        self.source(CENSUS, claims=_birth('c-4444444444', '1921'))
        found = self.certainty()
        self.assertEqual(found['pieces'], 2)
        self.assertEqual(found['level'], _lib.CERTAINTY_WELL_SUPPORTED)

    def test_the_headline_follows_the_independent_records(self) -> None:
        # Two copies say 4 March 1921; two independent records say 1922.
        # Counted once, the copies weigh 1 against 2, so 1922 leads.
        self.two_cards()
        self.source(CARD, claims=_birth('c-3333333333', '1922'))
        self.source(CENSUS, claims=_birth('c-4444444444', '1922'))
        conn = self.build()
        rows = [dict(r, person_id=ETHEL) for r in self.records(conn)]
        best = min(rows, key=_lib.vital_pick_order(conn, rows))
        self.assertEqual(best['date_edtf'], '1922')


class CompareTests(_Archive):
    def test_the_copies_are_one_origin(self) -> None:
        self.two_cards()
        self.build()
        result = compare.run_compare(self.root, load_fha_yaml(self.root), person=ETHEL,
                                     fact='birth')
        rows = result.data['rows']
        self.assertEqual([r['same_origin_as'] for r in rows], [[2], [1]])
        self.assertIn('copies of one record', rows[0]['origin_notes'])


class XrefTests(_Archive):
    def pairs(self) -> list:
        self.build()
        return [p for g in xref.run_xref(self.root)['groups'] for p in g['pairs']]

    def test_copies_are_not_offered_as_corroborating(self) -> None:
        self.two_cards()
        self.assertEqual(self.pairs(), [])

    def test_two_unlinked_cards_still_are(self) -> None:
        self.two_cards(link=False)
        self.assertEqual([p['kind'] for p in self.pairs()], ['corroborates'])

    def test_copies_that_disagree_are_still_a_contradiction(self) -> None:
        # The clerk's card says 1921 and the state's copy 1922: marking them
        # copies of one record must not hide that they disagree.
        self.source(COUNTY, claims=_birth('c-1111111111', '1921-03-04'))
        self.source(STATE, f'copy_of: {COUNTY}\n', claims=_birth('c-2222222222', '1922-03-04'))
        self.assertEqual([p['kind'] for p in self.pairs()], ['contradicts'])


class TimelineTests(_Archive):
    def birth_line(self) -> str:
        self.build()
        result = views.run_timeline(self.root, person_id=ETHEL)
        text = Path(result.changed[0]).read_text(encoding='utf-8')
        return next(ln for ln in text.splitlines() if 'birth:' in ln)

    def test_the_copies_are_not_two_records(self) -> None:
        self.two_cards()
        line = self.birth_line()
        self.assertIn(COUNTY, line)
        self.assertIn(STATE, line)
        self.assertNotIn('records)', line)

    def test_unlinked_cards_are_two_records(self) -> None:
        self.two_cards(link=False)
        self.assertIn('(2 records)', self.birth_line())


class MetricsTests(_Archive):
    def median(self) -> float:
        self.build()
        result = metrics.run_metrics(self.root, load_fha_yaml(self.root), everyone=True)
        return result.data['archive']['per_curated_person']['median_sources']

    def test_copies_count_once_per_person(self) -> None:
        self.two_cards()
        self.assertEqual(self.median(), 1)

    def test_unlinked_cards_count_twice(self) -> None:
        self.two_cards(link=False)
        self.assertEqual(self.median(), 2)



THOMAS = 'p-cccccccccc'
MARGARET = 'p-dddddddddd'


class _Family(_Archive):
    """Ethel's baptism card, in a county and a state copy, names her
    parents Thomas and Margaret on one day: one record, not two."""

    def setUp(self) -> None:
        super().setUp()
        for pid, name, sex in ((THOMAS, 'Thomas Hartley', 'M'), (MARGARET, 'Margaret Hartley', 'F')):
            (self.root / 'people' / f'hartley__{name.split()[0].lower()}_{pid}.md').write_text(
                f'---\nid: {pid}\nname: {name}\nsex: {sex}\nliving: false\ntier: curated\n'
                f'---\n\n# {name}\n', encoding='utf-8')

    def card(self, sid: str, cid: str, extra: str = '') -> None:
        everyone = [ETHEL, THOMAS, MARGARET]
        links = ', '.join(f'"[[{p}]]"' for p in everyone)
        claim = (f'- id: {cid}\n  type: baptism\n  persons: [{links}]\n'
                 f'  roles:\n    child: [{ETHEL}]\n    parent: [{THOMAS}, {MARGARET}]\n'
                 '  value: Ethel Hartley was baptized\n  date: "1921-04-10"\n'
                 '  status: accepted\n  reviewed: 2026-01-01\n')
        people = ''.join(f'  - "[[{p}]]"\n' for p in everyone)
        (self.root / 'sources' / 'vital-record' / f'card_{sid}.md').write_text(
            f'---\nid: {sid}\ntitle: Baptism card {sid[-2:]}\nsource_type: vital-record\n'
            f'source_class: original\npeople:\n{people}{extra}created: 2026-01-01\n---\n'
            f'\n## Claims\n```yaml\n{claim}```\n', encoding='utf-8')

    def two_cards(self, link: bool = True) -> None:
        self.card(COUNTY, 'c-1111111111')
        self.card(STATE, 'c-2222222222', f'copy_of: {COUNTY}\n' if link else '')


class CooccurTests(_Family):
    """`fha report`'s "Possible connections" (cooccur): a pair named on one
    record is not offered because the record was filed twice."""

    def pairs(self) -> list:
        self.build()
        return cooccur.run_cooccur(self.root)['person_pairs']

    def test_copies_are_one_source(self) -> None:
        self.two_cards()
        self.assertEqual(self.pairs(), [])

    def test_unlinked_cards_are_two(self) -> None:
        self.two_cards(link=False)
        self.assertTrue(self.pairs())


class EventCandidateTests(_Family):
    """"2 sources name these people on one day: make it one record": never
    for one record filed twice."""

    def candidates(self) -> list:
        return _lib.event_candidates(self.build())

    def test_copies_are_not_two_sources(self) -> None:
        self.two_cards()
        self.assertEqual(self.candidates(), [])

    def test_unlinked_cards_are(self) -> None:
        self.two_cards(link=False)
        self.assertEqual([c['basis'] for c in self.candidates()], ['day'])



class FindRelatedTests(_Family):
    """`fha find --related` on Ethel: Thomas shares one record with her."""

    def shared(self) -> dict:
        conn = self.build()
        return {c['other_id']: c['source_count']
                for c in find._person_cooccur_neighbors(conn, ETHEL, set(), None)}

    def test_copies_are_one_shared_source(self) -> None:
        self.two_cards()
        self.assertEqual(self.shared()[THOMAS], 1)

    def test_unlinked_cards_are_two(self) -> None:
        self.two_cards(link=False)
        self.assertEqual(self.shared()[THOMAS], 2)


if __name__ == '__main__':
    unittest.main()
