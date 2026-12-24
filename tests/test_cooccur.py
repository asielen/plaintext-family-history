import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import cooccur
from index import _DDL


def _make_index(archive_root: Path) -> sqlite3.Connection:
    cache = archive_root / '.cache'
    cache.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(cache / 'index.sqlite'))
    conn.executescript(_DDL)
    conn.row_factory = sqlite3.Row
    return conn


def _add_person(conn, pid, name):
    conn.execute("INSERT INTO persons(id, name, living, tier, path) VALUES (?,?,?,?,?)",
                 (pid, name, 'false', 'curated', f'{pid}.md'))


def _add_source(conn, sid, title, source_type):
    conn.execute("INSERT INTO sources(id, title, source_type, path) VALUES (?,?,?,?)",
                 (sid, title, source_type, f'{sid}.md'))


def _link_source_people(conn, sid, *pids):
    for pid in pids:
        conn.execute("INSERT INTO source_people(source_id, person_id) VALUES (?,?)", (sid, pid))


class CooccurPersonTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.archive_root = Path(self._tmp.name)
        self.conn = _make_index(self.archive_root)
        _add_person(self.conn, 'p-aaaaaaaaaa', 'Alice')
        _add_person(self.conn, 'p-bbbbbbbbbb', 'Bob')
        _add_source(self.conn, 's-1111111111', 'Census', 'census')
        _add_source(self.conn, 's-2222222222', 'Newspaper', 'newspaper')

    def tearDown(self) -> None:
        self.conn.close()
        self._tmp.cleanup()

    def test_pair_below_threshold_excluded(self) -> None:
        _link_source_people(self.conn, 's-1111111111', 'p-aaaaaaaaaa', 'p-bbbbbbbbbb')
        self.conn.commit()

        result = cooccur.run_cooccur(self.archive_root, threshold=2)
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(result['person_pairs'], [])

    def test_pair_meeting_threshold_included_with_variety(self) -> None:
        _link_source_people(self.conn, 's-1111111111', 'p-aaaaaaaaaa', 'p-bbbbbbbbbb')
        _link_source_people(self.conn, 's-2222222222', 'p-aaaaaaaaaa', 'p-bbbbbbbbbb')
        self.conn.commit()

        result = cooccur.run_cooccur(self.archive_root, threshold=2)
        self.assertEqual(len(result['person_pairs']), 1)
        pair = result['person_pairs'][0]
        self.assertEqual(pair['source_count'], 2)
        self.assertEqual(pair['variety'], 2)

    def test_people_only_gives_the_same_pairs_and_nothing_else_is_worked_out(self) -> None:
        _link_source_people(self.conn, 's-1111111111', 'p-aaaaaaaaaa', 'p-bbbbbbbbbb')
        _link_source_people(self.conn, 's-2222222222', 'p-aaaaaaaaaa', 'p-bbbbbbbbbb')
        self.conn.commit()
        whole = cooccur.run_cooccur(self.archive_root)

        with mock.patch.object(cooccur, '_place_cooccurrence', side_effect=AssertionError), \
                mock.patch.object(cooccur, '_org_recurrence', side_effect=AssertionError):
            people = cooccur.run_cooccur(self.archive_root, people_only=True)
        self.assertEqual(len(people['person_pairs']), 1)
        self.assertEqual(people['person_pairs'], whole['person_pairs'])
        # Not "none found": what was not looked for is not in the answer.
        self.assertNotIn('place_pairs', people.data)
        self.assertNotIn('org_groups', people.data)

    def test_existing_relationship_excludes_pair(self) -> None:
        _link_source_people(self.conn, 's-1111111111', 'p-aaaaaaaaaa', 'p-bbbbbbbbbb')
        _link_source_people(self.conn, 's-2222222222', 'p-aaaaaaaaaa', 'p-bbbbbbbbbb')
        self.conn.execute(
            "INSERT INTO relationships(person_id, rel, other_id) VALUES ('p-aaaaaaaaaa','spouse','p-bbbbbbbbbb')"
        )
        self.conn.commit()

        result = cooccur.run_cooccur(self.archive_root, threshold=2)
        self.assertEqual(result['person_pairs'], [])

    def test_dismissed_tombstone_excludes_pair(self) -> None:
        # #48: notes/cooccur_dismissed.json is the durable, current location.
        _link_source_people(self.conn, 's-1111111111', 'p-aaaaaaaaaa', 'p-bbbbbbbbbb')
        _link_source_people(self.conn, 's-2222222222', 'p-aaaaaaaaaa', 'p-bbbbbbbbbb')
        self.conn.commit()

        dismissed_path = self.archive_root / 'notes' / 'cooccur_dismissed.json'
        dismissed_path.parent.mkdir(parents=True, exist_ok=True)
        dismissed_path.write_text(json.dumps({
            'pairs': [['p-aaaaaaaaaa', 'p-bbbbbbbbbb']],
            'generated': '2026-06-19',
        }), encoding='utf-8')

        result = cooccur.run_cooccur(self.archive_root, threshold=2)
        self.assertEqual(result['person_pairs'], [])
        # No legacy file sitting around - nothing to migrate, nothing to report.
        self.assertFalse(result['migrated_legacy_dismissed'])

    def test_a_not_the_same_person_note_does_not_hide_a_connection(self) -> None:
        # "Two different people" and "not connected" are separate answers: a
        # pair noted as different people is still proposed as a connection,
        # and a not-connected pair is still excluded.
        _link_source_people(self.conn, 's-1111111111', 'p-aaaaaaaaaa', 'p-bbbbbbbbbb')
        _link_source_people(self.conn, 's-2222222222', 'p-aaaaaaaaaa', 'p-bbbbbbbbbb')
        self.conn.commit()
        path = self.archive_root / 'notes' / 'cooccur_dismissed.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({'pairs': [], 'not_same_person': [
            {'persons': ['p-aaaaaaaaaa', 'p-bbbbbbbbbb'], 'date': '2026-11-22'}]}),
            encoding='utf-8')
        result = cooccur.run_cooccur(self.archive_root, threshold=2)
        self.assertEqual(len(result['person_pairs']), 1)
        path.write_text(json.dumps({'pairs': [['p-aaaaaaaaaa', 'p-bbbbbbbbbb']],
                                    'not_same_person': []}), encoding='utf-8')
        result = cooccur.run_cooccur(self.archive_root, threshold=2)
        self.assertEqual(result['person_pairs'], [])

    def test_legacy_location_tombstone_still_excludes_pair(self) -> None:
        # An archive that has not yet migrated (#48) still has its
        # dismissals only at the pre-fix `.cache/` location; `fha cooccur`
        # must honor them immediately, not just after a migration runs.
        _link_source_people(self.conn, 's-1111111111', 'p-aaaaaaaaaa', 'p-bbbbbbbbbb')
        _link_source_people(self.conn, 's-2222222222', 'p-aaaaaaaaaa', 'p-bbbbbbbbbb')
        self.conn.commit()

        dismissed_path = self.archive_root / '.cache' / 'cooccur_dismissed.json'
        dismissed_path.write_text(json.dumps({
            'pairs': [['p-aaaaaaaaaa', 'p-bbbbbbbbbb']],
            'generated': '2026-06-19',
        }), encoding='utf-8')

        result = cooccur.run_cooccur(self.archive_root, threshold=2)
        self.assertEqual(result['person_pairs'], [])

    def test_legacy_location_tombstone_is_migrated_on_read(self) -> None:
        # The read is also the migration trigger: by the time `fha cooccur`
        # answers, the pair must already live at the durable location and
        # the legacy copy must be gone, so a later `.cache/` wipe (documented
        # as safe) can no longer forget it. The migration must also be
        # REPORTED, not just performed - this is otherwise a "read-only"
        # detector (its own CLI help says so), and `fha report`/the `today`
        # skill promise the human sees every write, confirmed or not (#48).
        _link_source_people(self.conn, 's-1111111111', 'p-aaaaaaaaaa', 'p-bbbbbbbbbb')
        _link_source_people(self.conn, 's-2222222222', 'p-aaaaaaaaaa', 'p-bbbbbbbbbb')
        self.conn.commit()

        legacy_path = self.archive_root / '.cache' / 'cooccur_dismissed.json'
        legacy_path.write_text(json.dumps({'pairs': [['p-aaaaaaaaaa', 'p-bbbbbbbbbb']]}),
                                encoding='utf-8')
        new_path = self.archive_root / 'notes' / 'cooccur_dismissed.json'
        self.assertFalse(new_path.exists())

        result = cooccur.run_cooccur(self.archive_root, threshold=2)

        self.assertTrue(new_path.exists())
        migrated = json.loads(new_path.read_text(encoding='utf-8'))
        self.assertIn(['p-aaaaaaaaaa', 'p-bbbbbbbbbb'], migrated['pairs'])
        self.assertFalse(legacy_path.exists())
        self.assertTrue(result['migrated_legacy_dismissed'])

    def test_corrupt_legacy_tombstone_is_not_an_error(self) -> None:
        # A corrupt tombstone is disposable, same posture as a corrupt cache
        # file anywhere else in the archive - never a reason to refuse.
        _link_source_people(self.conn, 's-1111111111', 'p-aaaaaaaaaa', 'p-bbbbbbbbbb')
        _link_source_people(self.conn, 's-2222222222', 'p-aaaaaaaaaa', 'p-bbbbbbbbbb')
        self.conn.commit()

        legacy_path = self.archive_root / '.cache' / 'cooccur_dismissed.json'
        legacy_path.write_text('{not valid json', encoding='utf-8')

        result = cooccur.run_cooccur(self.archive_root, threshold=2)
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(len(result['person_pairs']), 1)
        # The corrupt file still gets cleared out from under `.cache/` - and
        # that clear-out is still reported, even though it carried nothing.
        self.assertTrue(result['migrated_legacy_dismissed'])
        self.assertFalse(legacy_path.exists())

    def test_missing_tombstone_is_not_an_error(self) -> None:
        _link_source_people(self.conn, 's-1111111111', 'p-aaaaaaaaaa', 'p-bbbbbbbbbb')
        _link_source_people(self.conn, 's-2222222222', 'p-aaaaaaaaaa', 'p-bbbbbbbbbb')
        self.conn.commit()

        self.assertFalse((self.archive_root / 'notes' / 'cooccur_dismissed.json').exists())
        self.assertFalse((self.archive_root / '.cache' / 'cooccur_dismissed.json').exists())
        result = cooccur.run_cooccur(self.archive_root, threshold=2)
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(len(result['person_pairs']), 1)
        self.assertFalse(result['migrated_legacy_dismissed'])

    def test_claim_participants_without_source_people_still_pair(self) -> None:
        # Two people named only via claim_persons (no source_people frontmatter
        # list) on two different sources should still be detected as a
        # co-occurring pair - source_people and claim_persons are unioned.
        for cid, sid in (('c-aaaaaaaaaa', 's-1111111111'), ('c-bbbbbbbbbb', 's-2222222222')):
            self.conn.execute(
                "INSERT INTO claims(id, source_id, type, value, status) VALUES (?,?,?,?,?)",
                (cid, sid, 'residence', 'lived together', 'accepted'),
            )
            for pos, pid in enumerate(('p-aaaaaaaaaa', 'p-bbbbbbbbbb')):
                self.conn.execute(
                    'INSERT INTO claim_persons(claim_id, person_id, position, role) VALUES (?,?,?,?)',
                    (cid, pid, pos, None),
                )
        self.conn.commit()

        result = cooccur.run_cooccur(self.archive_root, threshold=2)
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(len(result['person_pairs']), 1)
        pair = result['person_pairs'][0]
        self.assertEqual(pair['source_count'], 2)

    def test_missing_required_table_returns_failed_status(self) -> None:
        self.conn.execute('DROP TABLE relationships')
        self.conn.commit()

        result = cooccur.run_cooccur(self.archive_root, threshold=2)
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['person_pairs'], [])
        self.assertEqual(result['org_groups'], [])

    def test_missing_required_column_returns_failed_status(self) -> None:
        # All required tables exist (table probe passes) but claims is missing
        # a column _org_recurrence's query selects - must surface the
        # documented incompatible-schema message rather than an uncaught
        # OperationalError.
        self.conn.execute('ALTER TABLE claims RENAME TO claims_old')
        self.conn.execute(
            '''CREATE TABLE claims(
                 id TEXT PRIMARY KEY, source_id TEXT NOT NULL, type TEXT NOT NULL,
                 value TEXT NOT NULL, status TEXT NOT NULL
               )'''
        )
        self.conn.commit()

        result = cooccur.run_cooccur(self.archive_root, threshold=2)
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['person_pairs'], [])
        self.assertEqual(result['org_groups'], [])


class CooccurPlaceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.archive_root = Path(self._tmp.name)
        self.conn = _make_index(self.archive_root)
        _add_person(self.conn, 'p-aaaaaaaaaa', 'Alice')
        _add_person(self.conn, 'p-bbbbbbbbbb', 'Bob')
        _add_source(self.conn, 's-1111111111', 'Census', 'census')
        _add_source(self.conn, 's-2222222222', 'Newspaper', 'newspaper')

    def tearDown(self) -> None:
        self.conn.close()
        self._tmp.cleanup()

    def _insert_claim(self, cid, sid, persons, *, place_text=None, place_id=None,
                       date_edtf=None, negated=0):
        self.conn.execute(
            "INSERT INTO claims(id, source_id, type, value, status, place_text, place_id, "
            "date_edtf, negated) VALUES (?,?,'residence','lived there','accepted',?,?,?,?)",
            (cid, sid, place_text, place_id, date_edtf, negated),
        )
        for pos, pid in enumerate(persons):
            self.conn.execute(
                'INSERT INTO claim_persons(claim_id, person_id, position, role) VALUES (?,?,?,?)',
                (cid, pid, pos, None),
            )

    def test_shared_place_overlapping_dates_is_a_candidate(self) -> None:
        self._insert_claim('c-aaaaaaaaaa', 's-1111111111', ['p-aaaaaaaaaa'],
                            place_text='Topeka, Kansas', date_edtf='1880')
        self._insert_claim('c-bbbbbbbbbb', 's-2222222222', ['p-bbbbbbbbbb'],
                            place_text='Topeka, Kansas', date_edtf='1880')
        self.conn.commit()

        result = cooccur.run_cooccur(self.archive_root, threshold=2)
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(len(result['place_pairs']), 1)
        pair = result['place_pairs'][0]
        self.assertEqual({pair['person_a'], pair['person_b']}, {'p-aaaaaaaaaa', 'p-bbbbbbbbbb'})
        self.assertEqual(pair['place_label'], 'Topeka, Kansas')
        self.assertEqual(pair['source_count'], 2)

    def test_a_town_full_of_claims_reads_each_date_once(self) -> None:
        """A family's home town holds thousands of claims. Reading both dates
        again for every two of them kept the report from ever finishing."""
        people = ('p-aaaaaaaaaa', 'p-bbbbbbbbbb')
        sources = ('s-1111111111', 's-2222222222')
        for n in range(30):
            self._insert_claim(f'c-{n:010d}', sources[n % 2], [people[n % 2]],
                               place_text='Topeka, Kansas', place_id='l-1111111111',
                               date_edtf='1880')
        self.conn.commit()

        with mock.patch.object(cooccur, 'edtf_bounds', wraps=cooccur.edtf_bounds) as reads:
            result = cooccur.run_cooccur(self.archive_root, threshold=2)
        self.assertLessEqual(reads.call_count, 30)
        self.assertEqual(len(result['place_pairs']), 1)
        self.assertEqual(len(result['place_pairs'][0]['claim_ids']), 30)

    def test_shared_place_non_overlapping_dates_not_a_candidate(self) -> None:
        self._insert_claim('c-aaaaaaaaaa', 's-1111111111', ['p-aaaaaaaaaa'],
                            place_text='Topeka, Kansas', date_edtf='1840')
        self._insert_claim('c-bbbbbbbbbb', 's-2222222222', ['p-bbbbbbbbbb'],
                            place_text='Topeka, Kansas', date_edtf='1900')
        self.conn.commit()

        result = cooccur.run_cooccur(self.archive_root, threshold=2)
        self.assertEqual(result['place_pairs'], [])

    def test_different_places_not_a_candidate(self) -> None:
        self._insert_claim('c-aaaaaaaaaa', 's-1111111111', ['p-aaaaaaaaaa'],
                            place_text='Topeka, Kansas', date_edtf='1880')
        self._insert_claim('c-bbbbbbbbbb', 's-2222222222', ['p-bbbbbbbbbb'],
                            place_text='Fairview, Ohio', date_edtf='1880')
        self.conn.commit()

        result = cooccur.run_cooccur(self.archive_root, threshold=2)
        self.assertEqual(result['place_pairs'], [])

    def test_existing_relationship_excludes_place_pair(self) -> None:
        self._insert_claim('c-aaaaaaaaaa', 's-1111111111', ['p-aaaaaaaaaa'],
                            place_text='Topeka, Kansas', date_edtf='1880')
        self._insert_claim('c-bbbbbbbbbb', 's-2222222222', ['p-bbbbbbbbbb'],
                            place_text='Topeka, Kansas', date_edtf='1880')
        self.conn.execute(
            "INSERT INTO relationships(person_id, rel, other_id) VALUES ('p-aaaaaaaaaa','spouse','p-bbbbbbbbbb')"
        )
        self.conn.commit()

        result = cooccur.run_cooccur(self.archive_root, threshold=2)
        self.assertEqual(result['place_pairs'], [])

    def test_dismissed_tombstone_excludes_place_pair(self) -> None:
        # #48: notes/cooccur_dismissed.json is the durable, current location
        # (dismissed pairs are shared between person and place co-occurrence
        # through the one `_load_dismissed` set - the migration itself is
        # covered once, on the person-pair tests above, since it does not
        # vary by which detector consumes the result).
        self._insert_claim('c-aaaaaaaaaa', 's-1111111111', ['p-aaaaaaaaaa'],
                            place_text='Topeka, Kansas', date_edtf='1880')
        self._insert_claim('c-bbbbbbbbbb', 's-2222222222', ['p-bbbbbbbbbb'],
                            place_text='Topeka, Kansas', date_edtf='1880')
        self.conn.commit()

        dismissed_path = self.archive_root / 'notes' / 'cooccur_dismissed.json'
        dismissed_path.parent.mkdir(parents=True, exist_ok=True)
        dismissed_path.write_text(json.dumps({
            'pairs': [['p-aaaaaaaaaa', 'p-bbbbbbbbbb']],
            'generated': '2026-06-19',
        }), encoding='utf-8')

        result = cooccur.run_cooccur(self.archive_root, threshold=2)
        self.assertEqual(result['place_pairs'], [])

    def test_place_id_match_overrides_differing_place_text(self) -> None:
        self._insert_claim('c-aaaaaaaaaa', 's-1111111111', ['p-aaaaaaaaaa'],
                            place_text='Topeka', place_id='l-1111111111', date_edtf='1880')
        self._insert_claim('c-bbbbbbbbbb', 's-2222222222', ['p-bbbbbbbbbb'],
                            place_text='Topeka Township', place_id='l-1111111111', date_edtf='1880')
        self.conn.commit()

        result = cooccur.run_cooccur(self.archive_root, threshold=2)
        self.assertEqual(len(result['place_pairs']), 1)

    def test_same_person_not_paired_with_self(self) -> None:
        self._insert_claim('c-aaaaaaaaaa', 's-1111111111', ['p-aaaaaaaaaa'],
                            place_text='Topeka, Kansas', date_edtf='1880')
        self._insert_claim('c-bbbbbbbbbb', 's-2222222222', ['p-aaaaaaaaaa'],
                            place_text='Topeka, Kansas', date_edtf='1880')
        self.conn.commit()

        result = cooccur.run_cooccur(self.archive_root, threshold=2)
        self.assertEqual(result['place_pairs'], [])

    def test_place_id_on_only_one_side_falls_back_to_place_text(self) -> None:
        # A partially migrated archive - one claim has been normalized to a
        # place_id, the other only has the matching place_text. The two
        # claims should still be recognized as the same place.
        self._insert_claim('c-aaaaaaaaaa', 's-1111111111', ['p-aaaaaaaaaa'],
                            place_text='Topeka, Kansas', place_id='l-1111111111',
                            date_edtf='1880')
        self._insert_claim('c-bbbbbbbbbb', 's-2222222222', ['p-bbbbbbbbbb'],
                            place_text='Topeka, Kansas', date_edtf='1880')
        self.conn.commit()

        result = cooccur.run_cooccur(self.archive_root, threshold=2)
        self.assertEqual(len(result['place_pairs']), 1)

    def test_two_shared_places_produce_separate_candidates(self) -> None:
        # Alice and Bob share two distinct places across two date ranges -
        # each place should be its own candidate, not blended into one.
        self._insert_claim('c-aaaaaaaaaa', 's-1111111111', ['p-aaaaaaaaaa'],
                            place_text='Topeka, Kansas', date_edtf='1880')
        self._insert_claim('c-bbbbbbbbbb', 's-2222222222', ['p-bbbbbbbbbb'],
                            place_text='Topeka, Kansas', date_edtf='1880')
        self._insert_claim('c-cccccccccc', 's-1111111111', ['p-aaaaaaaaaa'],
                            place_text='Wichita, Kansas', date_edtf='1900')
        self._insert_claim('c-dddddddddd', 's-2222222222', ['p-bbbbbbbbbb'],
                            place_text='Wichita, Kansas', date_edtf='1900')
        self.conn.commit()

        result = cooccur.run_cooccur(self.archive_root, threshold=2)
        self.assertEqual(len(result['place_pairs']), 2)
        labels = {p['place_label'] for p in result['place_pairs']}
        self.assertEqual(labels, {'Topeka, Kansas', 'Wichita, Kansas'})
        for pair in result['place_pairs']:
            if pair['place_label'] == 'Topeka, Kansas':
                self.assertEqual(set(pair['claim_ids']), {'c-aaaaaaaaaa', 'c-bbbbbbbbbb'})
            else:
                self.assertEqual(set(pair['claim_ids']), {'c-cccccccccc', 'c-dddddddddd'})

    def test_undated_claim_not_a_candidate(self) -> None:
        # An undated claim gets unbounded EDTF bounds, so without this guard
        # it would appear to overlap a dated claim from any era - undated
        # placed claims should be excluded outright rather than matching
        # everything.
        self._insert_claim('c-aaaaaaaaaa', 's-1111111111', ['p-aaaaaaaaaa'],
                            place_text='Topeka, Kansas')
        self._insert_claim('c-bbbbbbbbbb', 's-2222222222', ['p-bbbbbbbbbb'],
                            place_text='Topeka, Kansas', date_edtf='1880')
        self.conn.commit()

        result = cooccur.run_cooccur(self.archive_root, threshold=2)
        self.assertEqual(result['place_pairs'], [])

    def test_negated_placed_claim_not_a_candidate(self) -> None:
        # A negated residence claim means the person was NOT there - it
        # shouldn't generate a shared-place lead with someone who was.
        self._insert_claim('c-aaaaaaaaaa', 's-1111111111', ['p-aaaaaaaaaa'],
                            place_text='Topeka, Kansas', date_edtf='1880', negated=1)
        self._insert_claim('c-bbbbbbbbbb', 's-2222222222', ['p-bbbbbbbbbb'],
                            place_text='Topeka, Kansas', date_edtf='1880')
        self.conn.commit()

        result = cooccur.run_cooccur(self.archive_root, threshold=2)
        self.assertEqual(result['place_pairs'], [])

    def test_same_source_claims_not_a_candidate(self) -> None:
        # Two residence claims from the same household source (e.g. a single
        # census record) naming different people at the same address aren't
        # independent corroboration - they're one document's own household
        # listing, not a cross-source lead.
        self._insert_claim('c-aaaaaaaaaa', 's-1111111111', ['p-aaaaaaaaaa'],
                            place_text='Topeka, Kansas', date_edtf='1880')
        self._insert_claim('c-bbbbbbbbbb', 's-1111111111', ['p-bbbbbbbbbb'],
                            place_text='Topeka, Kansas', date_edtf='1880')
        self.conn.commit()

        result = cooccur.run_cooccur(self.archive_root, threshold=2)
        self.assertEqual(result['place_pairs'], [])


class CooccurOrgTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.archive_root = Path(self._tmp.name)
        self.conn = _make_index(self.archive_root)
        _add_person(self.conn, 'p-aaaaaaaaaa', 'Alice')
        _add_person(self.conn, 'p-bbbbbbbbbb', 'Bob')
        _add_source(self.conn, 's-1111111111', 'Census', 'census')
        _add_source(self.conn, 's-2222222222', 'Obituary', 'newspaper')

    def tearDown(self) -> None:
        self.conn.close()
        self._tmp.cleanup()

    def _insert_claim(self, cid, sid, ctype, value, persons, *, subtype=None):
        self.conn.execute(
            "INSERT INTO claims(id, source_id, type, subtype, value, status) VALUES (?,?,?,?,?,'accepted')",
            (cid, sid, ctype, subtype, value),
        )
        for pos, pid in enumerate(persons):
            self.conn.execute(
                'INSERT INTO claim_persons(claim_id, person_id, position, role) VALUES (?,?,?,?)',
                (cid, pid, pos, None),
            )

    def test_recurring_employer_across_two_people_is_a_hub(self) -> None:
        self._insert_claim('c-aaaaaaaaaa', 's-1111111111', 'occupation',
                            'Plains Junction Railroad', ['p-aaaaaaaaaa'])
        self._insert_claim('c-bbbbbbbbbb', 's-2222222222', 'occupation',
                            'Plains Junction Railroad', ['p-bbbbbbbbbb'])
        self.conn.commit()

        result = cooccur.run_cooccur(self.archive_root, threshold=2)
        self.assertEqual(len(result['org_groups']), 1)
        group = result['org_groups'][0]
        self.assertEqual(group['label'], 'Plains Junction Railroad')
        self.assertEqual(group['category'], 'occupation')
        self.assertEqual(group['person_count'], 2)

    def test_single_person_single_source_not_a_hub(self) -> None:
        self._insert_claim('c-aaaaaaaaaa', 's-1111111111', 'occupation',
                            'Plains Junction Railroad', ['p-aaaaaaaaaa'])
        self.conn.commit()

        result = cooccur.run_cooccur(self.archive_root, threshold=2)
        self.assertEqual(result['org_groups'], [])

    def test_same_label_in_different_categories_does_not_collapse(self) -> None:
        self._insert_claim('c-aaaaaaaaaa', 's-1111111111', 'occupation',
                            'Grand Army Hall', ['p-aaaaaaaaaa'])
        self._insert_claim('c-bbbbbbbbbb', 's-2222222222', 'military',
                            'Grand Army Hall', ['p-bbbbbbbbbb'])
        self.conn.commit()

        result = cooccur.run_cooccur(self.archive_root, threshold=2)
        self.assertEqual(result['org_groups'], [])

    def test_membership_style_event_is_included_as_hub(self) -> None:
        self._insert_claim('c-aaaaaaaaaa', 's-1111111111', 'event',
                            'Odd Fellows Lodge', ['p-aaaaaaaaaa'], subtype='membership')
        self._insert_claim('c-bbbbbbbbbb', 's-2222222222', 'event',
                            'Odd Fellows Lodge', ['p-bbbbbbbbbb'], subtype='membership')
        self.conn.commit()

        result = cooccur.run_cooccur(self.archive_root, threshold=2)
        self.assertEqual(len(result['org_groups']), 1)
        self.assertEqual(result['org_groups'][0]['category'], 'membership')

    def test_non_membership_event_is_not_an_org_hub(self) -> None:
        self._insert_claim('c-aaaaaaaaaa', 's-1111111111', 'event',
                            'County fair', ['p-aaaaaaaaaa'])
        self._insert_claim('c-bbbbbbbbbb', 's-2222222222', 'event',
                            'County fair', ['p-bbbbbbbbbb'])
        self.conn.commit()

        result = cooccur.run_cooccur(self.archive_root, threshold=2)
        self.assertEqual(result['org_groups'], [])

    def test_occupation_groups_by_entity_not_role(self) -> None:
        # SPEC §8.4's documented occupation value convention is
        # "role, entity" (e.g. "bookkeeper, Plains Junction Railroad") - the
        # role varies between people at the same employer, so grouping
        # should key off the entity (text after the last comma), not the
        # whole value.
        self._insert_claim('c-aaaaaaaaaa', 's-1111111111', 'occupation',
                            'bookkeeper, Plains Junction Railroad', ['p-aaaaaaaaaa'])
        self._insert_claim('c-bbbbbbbbbb', 's-2222222222', 'occupation',
                            'conductor, Plains Junction Railroad', ['p-bbbbbbbbbb'])
        self.conn.commit()

        result = cooccur.run_cooccur(self.archive_root, threshold=2)
        self.assertEqual(len(result['org_groups']), 1)
        group = result['org_groups'][0]
        self.assertEqual(group['label'], 'Plains Junction Railroad')
        self.assertEqual(group['person_count'], 2)

    def test_org_recurrence_respects_threshold(self) -> None:
        self._insert_claim('c-aaaaaaaaaa', 's-1111111111', 'occupation',
                            'bookkeeper, Plains Junction Railroad', ['p-aaaaaaaaaa'])
        self._insert_claim('c-bbbbbbbbbb', 's-2222222222', 'occupation',
                            'conductor, Plains Junction Railroad', ['p-bbbbbbbbbb'])
        self.conn.commit()

        below = cooccur.run_cooccur(self.archive_root, threshold=3)
        self.assertEqual(below['org_groups'], [])

        at_threshold = cooccur.run_cooccur(self.archive_root, threshold=2)
        self.assertEqual(len(at_threshold['org_groups']), 1)

    def test_entity_with_internal_comma_keeps_full_text(self) -> None:
        # The entity itself can contain a comma (e.g. a railroad division),
        # so the role/entity split has to happen on the FIRST comma, not the
        # last - splitting on the last comma would silently drop everything
        # before the entity's own internal comma.
        self._insert_claim('c-aaaaaaaaaa', 's-1111111111', 'occupation',
                            'bookkeeper, Plains Junction Railroad, Topeka Div.', ['p-aaaaaaaaaa'])
        self._insert_claim('c-bbbbbbbbbb', 's-2222222222', 'occupation',
                            'conductor, Plains Junction Railroad, Topeka Div.', ['p-bbbbbbbbbb'])
        self.conn.commit()

        result = cooccur.run_cooccur(self.archive_root, threshold=2)
        self.assertEqual(len(result['org_groups']), 1)
        self.assertEqual(result['org_groups'][0]['label'], 'Plains Junction Railroad, Topeka Div.')

    def test_negated_occupation_excluded_from_org_hub(self) -> None:
        # "not employed by Plains Junction Railroad" is a confirmed absence,
        # not an affiliation - it shouldn't count toward the recurrence hub.
        self._insert_claim('c-aaaaaaaaaa', 's-1111111111', 'occupation',
                            'bookkeeper, Plains Junction Railroad', ['p-aaaaaaaaaa'])
        self.conn.execute(
            "INSERT INTO claims(id, source_id, type, value, status, negated) VALUES "
            "('c-cccccccccc','s-2222222222','occupation','conductor, Plains Junction Railroad','accepted',1)"
        )
        self.conn.execute(
            "INSERT INTO claim_persons(claim_id, person_id, position, role) VALUES "
            "('c-cccccccccc','p-bbbbbbbbbb',0,NULL)"
        )
        self.conn.commit()

        result = cooccur.run_cooccur(self.archive_root, threshold=2)
        self.assertEqual(result['org_groups'], [])


if __name__ == '__main__':
    unittest.main()
