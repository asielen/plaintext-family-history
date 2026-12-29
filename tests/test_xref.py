import argparse
import contextlib
import io
import os
import random
import shutil
import subprocess
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import xref
from index import _DDL, build_index
from _lib import (
    PlaceReader, index_manifest_path, load_fha_yaml, record_path_manifest, write_path_manifest,
)


def _make_index(archive_root: Path) -> sqlite3.Connection:
    """Build a synthetic .cache/index.sqlite with the real schema."""
    cache = archive_root / '.cache'
    cache.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(cache / 'index.sqlite'))
    conn.executescript(_DDL)
    conn.row_factory = sqlite3.Row
    return conn


def _insert_claim(conn, cid, source_id, ctype, value, *, date_edtf=None,
                   place_text=None, place_id=None, subtype=None, negated=0,
                   status='accepted', persons=(), roles=None, reviewed=None):
    conn.execute(
        '''INSERT INTO claims(id, source_id, type, subtype, date_edtf, place_id,
                               place_text, value, status, negated, reviewed)
           VALUES (?,?,?,?,?,?,?,?,?,?,?)''',
        (cid, source_id, ctype, subtype, date_edtf, place_id, place_text, value,
         status, negated, reviewed),
    )
    roles = roles or {}
    for pos, pid in enumerate(persons):
        conn.execute(
            'INSERT INTO claim_persons(claim_id, person_id, position, role) VALUES (?,?,?,?)',
            (cid, pid, pos, roles.get(pid)),
        )


class XrefTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.archive_root = Path(self._tmp.name)
        self.conn = _make_index(self.archive_root)

    def tearDown(self) -> None:
        self.conn.close()
        self._tmp.cleanup()

    def _seed_persons_sources(self):
        self.conn.execute("INSERT INTO persons(id, name, living, tier, path) VALUES "
                           "('p-aaaaaaaaaa','Test Person','false','curated','x.md')")
        self.conn.execute("INSERT INTO sources(id, title, path) VALUES "
                           "('s-1111111111','Source One','a.md')")
        self.conn.execute("INSERT INTO sources(id, title, path) VALUES "
                           "('s-2222222222','Source Two','b.md')")

    def test_overlapping_dates_corroborate(self) -> None:
        self._seed_persons_sources()
        _insert_claim(self.conn, 'c-aaaaaaaaaa', 's-1111111111', 'birth',
                       'born about 1840', date_edtf='1840~', persons=['p-aaaaaaaaaa'])
        _insert_claim(self.conn, 'c-bbbbbbbbbb', 's-2222222222', 'birth',
                       'born 1840-03-02', date_edtf='1840-03-02', persons=['p-aaaaaaaaaa'])
        self.conn.commit()

        result = xref.run_xref(self.archive_root)
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(len(result['groups']), 1)
        pairs = result['groups'][0]['pairs']
        self.assertEqual(len(pairs), 1)
        self.assertEqual(pairs[0]['kind'], 'corroborates')

    def test_non_overlapping_dates_contradict(self) -> None:
        self._seed_persons_sources()
        _insert_claim(self.conn, 'c-aaaaaaaaaa', 's-1111111111', 'birth',
                       'born 1840', date_edtf='1840', persons=['p-aaaaaaaaaa'])
        _insert_claim(self.conn, 'c-bbbbbbbbbb', 's-2222222222', 'birth',
                       'born 1900', date_edtf='1900', persons=['p-aaaaaaaaaa'])
        self.conn.commit()

        result = xref.run_xref(self.archive_root)
        pairs = result['groups'][0]['pairs']
        self.assertEqual(pairs[0]['kind'], 'contradicts')

    def test_overlapping_vital_dates_but_different_place_contradicts(self) -> None:
        self._seed_persons_sources()
        _insert_claim(self.conn, 'c-aaaaaaaaaa', 's-1111111111', 'birth',
                       'born 1840 in New York', date_edtf='1840~',
                       place_text='New York', persons=['p-aaaaaaaaaa'])
        _insert_claim(self.conn, 'c-bbbbbbbbbb', 's-2222222222', 'birth',
                       'born 1840 in Ohio', date_edtf='1840~',
                       place_text='Ohio', persons=['p-aaaaaaaaaa'])
        self.conn.commit()

        result = xref.run_xref(self.archive_root)
        pairs = result['groups'][0]['pairs']
        self.assertEqual(pairs[0]['kind'], 'contradicts')

    def _two_vitals(self, ctype: str, first: dict, second: dict) -> str | None:
        """The verdict on two records of one vital event, each given as its
        `value` and any of `date_edtf`, `place_text`, `place_id`."""
        for table in ('claim_persons', 'claims', 'sources', 'persons'):
            self.conn.execute(f'DELETE FROM {table}')
        self._seed_persons_sources()
        for cid, sid, facts in (('c-aaaaaaaaaa', 's-1111111111', first),
                                ('c-bbbbbbbbbb', 's-2222222222', second)):
            facts = {'date_edtf': '1840', **facts}
            _insert_claim(self.conn, cid, sid, ctype, facts.pop('value'),
                          persons=['p-aaaaaaaaaa'], **facts)
        self.conn.commit()
        groups = xref.run_xref(self.archive_root)['groups']
        return groups[0]['pairs'][0]['kind'] if groups else None

    def _seed_fairview(self) -> None:
        self.conn.executemany(
            'INSERT INTO places(id, name, hierarchy, within) VALUES (?,?,?,?)',
            [('l-1111111111', 'Fairview', 'Fairview, Breton County, Kansas, USA', 'l-2222222222'),
             ('l-2222222222', 'Breton County', 'Breton County, Kansas, USA', None),
             ('l-3333333333', 'Easton', 'Easton, New York, USA', None)])

    def test_one_place_written_two_ways_is_not_a_contradiction(self) -> None:
        # He would have recorded a conflict between two records that agree.
        for here, there in (('Fairview, Kansas', 'Fairview, Kans.'),
                            ('Fairview, Breton County, Kansas', 'Fairview, Kansas'),
                            ('St. Louis, Missouri', 'Saint Louis, Missouri, USA'),
                            ('Kansas', 'Fairview, Kansas')):
            with self.subTest(here=here, there=there):
                self.assertEqual(self._two_vitals(
                    'birth', {'value': 'born', 'place_text': here},
                    {'value': 'born', 'place_text': there}), 'corroborates')

    def test_a_town_and_the_county_it_sits_in_are_not_a_contradiction(self) -> None:
        self._seed_fairview()
        self.assertEqual(self._two_vitals(
            'birth', {'value': 'born', 'place_id': 'l-1111111111'},
            {'value': 'born', 'place_id': 'l-2222222222'}), 'corroborates')

    def test_a_registered_place_is_held_against_a_written_one(self) -> None:
        self._seed_fairview()
        for written, verdict in (('Fairview, Kans.', 'corroborates'), ('Easton, New York', 'contradicts')):
            with self.subTest(written=written):
                self.assertEqual(self._two_vitals(
                    'birth', {'value': 'born', 'place_id': 'l-1111111111', 'place_text': 'Fairview'},
                    {'value': 'born', 'place_text': written}), verdict)

    def test_two_registered_places_still_contradict(self) -> None:
        self._seed_fairview()
        self.assertEqual(self._two_vitals(
            'birth', {'value': 'born', 'place_id': 'l-1111111111'},
            {'value': 'born', 'place_id': 'l-3333333333'}), 'contradicts')

    def test_a_county_mentioned_in_passing_is_not_a_contradiction(self) -> None:
        # Issue #955: the dates agree and the first record gives no place.
        passing = {'value': 'died in Breton County in 1918', 'date_edtf': '1918'}
        town = {'value': 'died 22 Oct 1918', 'date_edtf': '1918-10-22', 'place_text': 'Fairview, Kansas'}
        self.assertEqual(self._two_vitals('death', passing, town), 'may disagree')
        # With the town registered in that county, the two plainly agree.
        self._seed_fairview()
        self.assertEqual(self._two_vitals('death', passing, {**town, 'place_id': 'l-1111111111'}),
                         'corroborates')

    def test_places_the_words_cannot_tell_apart_ask_for_a_look(self) -> None:
        for here, there in (('Breton County, Kansas', 'Fairview, Kansas'),
                            ('Springfield', 'Fairview'), ('Mercy Hospital', 'Fairview, Kansas')):
            with self.subTest(here=here, there=there):
                self.assertEqual(self._two_vitals(
                    'burial', {'value': 'buried', 'place_text': here},
                    {'value': 'buried', 'place_text': there}), 'may disagree')

    def test_a_place_read_from_the_wording_only_asks_for_a_look(self) -> None:
        # Words like these are often about something else, so on their own
        # they never make a contradiction. He is still shown the pair.
        for first, second in (
                ({'value': 'born in New York'}, {'value': 'born in Ohio'}),
                ({'value': 'born in New York'}, {'value': 'born', 'place_text': 'Fairview, Ohio'}),
                ({'value': 'born', 'place_text': 'Fairview, Ohio'}, {'value': 'birthplace: New York'})):
            with self.subTest(first=first, second=second):
                self.assertEqual(self._two_vitals('birth', first, second), 'may disagree')

    def test_a_date_or_an_age_in_the_wording_is_not_a_place(self) -> None:
        self._seed_fairview()
        there = {'value': 'born', 'place_id': 'l-1111111111'}
        for wording in ('was born in 1840', 'was born in May 1840', 'born in the spring of 1840',
                        'born in Spring 1840', 'died in infancy', 'died at age 34', 'died in May'):
            with self.subTest(wording=wording):
                self.assertEqual(self._two_vitals('birth', {'value': wording}, there), 'corroborates')
        for wording, verdict in (
                ('born in Fairview, Kansas, 3 May 1840', 'corroborates'),
                ('born in Fairview in May 1840', 'corroborates'),
                ('born in Easton, New York, about 1840', 'may disagree'),
                ('born 3 May 1840 in Easton, New York', 'may disagree'),
                ('born in Springfield, Ohio', 'may disagree'), ('born in March, Ohio', 'may disagree')):
            with self.subTest(wording=wording):
                self.assertEqual(self._two_vitals('birth', {'value': wording}, there), verdict)

    def test_the_place_in_the_wording_ends_where_the_wording_goes_on(self) -> None:
        for wording, place in (
                ('born in St. Louis, Missouri', 'Saint Louis, Missouri'),
                ('born in Easton, N.Y.', 'Easton, New York'),
                ('born in Easton, New York on 3 May 1840, daughter of Margaret Cole', 'Easton, New York'),
                ('born in Easton, New York between 1839 and 1841', 'Easton, New York'),
                ('born in Easton, New York (birth index)', 'Easton, New York'),
                ('a daughter (born in Easton, New York)', 'Easton, New York'),
                ('born in Easton, New York, per her gravestone', 'Easton, New York')):
            with self.subTest(wording=wording):
                self.assertEqual(self._two_vitals(
                    'birth', {'value': wording}, {'value': 'born', 'place_text': place}), 'corroborates')
        self.assertEqual(self._two_vitals(
            'birth', {'value': 'born in Cape May'}, {'value': 'born', 'place_text': 'Cape May, New Jersey'}), 'corroborates')

    def test_a_place_typed_without_capitals_is_read_by_its_state(self) -> None:
        there = {'value': 'born', 'place_text': 'Fairview, Kansas'}
        for wording, verdict in (('born in ohio', 'may disagree'), ('born in easton, new york, 1840', 'may disagree'),
                                 ('born in fairview, kansas', 'corroborates'), ('born in england', 'may disagree'),
                                 ('born in or before 1840', 'corroborates'), ('born in a county home', 'corroborates')):
            with self.subTest(wording=wording):
                self.assertEqual(self._two_vitals('birth', {'value': wording}, there), verdict)

    def test_the_town_is_found_behind_the_words_before_it(self) -> None:
        for wording in ('died at her home in %s', 'died at the county hospital in %s', 'died in the town of %s',
                        'died at 12 Elm Street, %s', 'died in infancy in %s', 'died at age 34 in %s'):
            for town, verdict in (('Easton', 'may disagree'), ('Fairview, Kansas', 'corroborates')):
                with self.subTest(wording=wording % town):
                    self.assertEqual(self._two_vitals(
                        'death', {'value': wording % town}, {'value': 'died', 'place_text': 'Fairview, Kansas'}), verdict)

    def test_a_place_after_a_label_is_read_for_its_own_event_only(self) -> None:
        there = {'value': 'as recorded', 'place_text': 'Fairview, Kansas'}
        for ctype, noun in (('birth', 'birth'), ('death', 'death'), ('marriage', 'marriage'),
                            ('burial', 'burial'), ('baptism', 'baptism')):
            other = 'death' if noun == 'birth' else 'birth'
            for label, verdict in ((f'{noun.title()} place: Ohio', 'may disagree'), (f'{noun}place: Ohio', 'may disagree'),
                                   (f'Place of {noun}: Ohio', 'may disagree'), ('1840; place: Ohio', 'may disagree'),
                                   (f'{other.title()} place: Ohio', 'corroborates'), (f'Place of {other}: Ohio', 'corroborates')):
                with self.subTest(claim=ctype, label=label):
                    self.assertEqual(self._two_vitals(ctype, {'value': label}, there), verdict)

    def test_only_the_place_of_the_claims_own_event_is_read(self) -> None:
        # A marriage that also says where he was born was held against the
        # town of the wedding.
        there = {'value': 'married', 'place_text': 'Fairview, Kansas'}
        for wording, verdict in (('Thomas Hartley, born 1812 in Ohio, married Margaret Cole', 'corroborates'),
                                 ('married in Ohio; he was born in Fairview, Kansas', 'may disagree')):
            with self.subTest(wording=wording):
                self.assertEqual(self._two_vitals('marriage', {'value': wording}, there), verdict)
        self.assertEqual(self._two_vitals(
            'death', {'value': 'died 3 May 1840, buried in Easton, New York'},
            {'value': 'died', 'place_text': 'Fairview, Kansas'}), 'corroborates')

    def test_the_recorded_place_is_read_before_the_wording(self) -> None:
        self.assertEqual(self._two_vitals(
            'birth', {'value': 'born in New York, the family always said', 'place_text': 'Fairview, Ohio'},
            {'value': 'born', 'place_text': 'Fairview, Ohio'}), 'corroborates')

    def test_dates_that_cannot_both_be_right_contradict_whatever_the_wording(self) -> None:
        self.assertEqual(self._two_vitals(
            'birth', {'value': 'born in New York', 'date_edtf': '1840'},
            {'value': 'born in New York', 'date_edtf': '1852'}), 'contradicts')

    def test_a_pair_to_look_at_says_why(self) -> None:
        self._two_vitals('birth', {'value': 'born in New York'}, {'value': 'born in Ohio'})
        (self.archive_root / 'fha.yaml').write_text('roots: {}\n', encoding='utf-8')
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(xref._standalone_main(['--root', str(self.archive_root)]), 0)
        self.assertIn('  may disagree (the dates agree, so check the places):', out.getvalue())
        self.assertNotIn('contradicts', out.getvalue())

    def test_a_registered_place_is_printed_with_its_whole_path(self) -> None:
        # He is asked to check the places, so each one has to be on the line,
        # and two towns of one name have to look like two.
        self._seed_fairview()
        self._two_vitals('birth', {'value': 'born', 'place_id': 'l-1111111111'},
                         {'value': 'born', 'place_text': 'Mercy Hospital'})
        (self.archive_root / 'fha.yaml').write_text('roots: {}\n', encoding='utf-8')
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            xref._standalone_main(['--root', str(self.archive_root)])
        self.assertIn('1840  @ Fairview, Breton County, Kansas, USA - born', out.getvalue())
        self.assertIn('1840  @ Mercy Hospital - born', out.getvalue())

    def test_overlapping_vital_wording_without_place_still_corroborates(self) -> None:
        self._seed_persons_sources()
        _insert_claim(self.conn, 'c-aaaaaaaaaa', 's-1111111111', 'birth',
                       'born about 1840', date_edtf='1840~', persons=['p-aaaaaaaaaa'])
        _insert_claim(self.conn, 'c-bbbbbbbbbb', 's-2222222222', 'birth',
                       'born 1840-03-02', date_edtf='1840-03-02', persons=['p-aaaaaaaaaa'])
        self.conn.commit()

        result = xref.run_xref(self.archive_root)
        pairs = result['groups'][0]['pairs']
        self.assertEqual(pairs[0]['kind'], 'corroborates')

    def test_birth_claim_naming_a_parent_does_not_enter_the_parents_own_birth_bucket(self) -> None:
        # #126's xref twin: a mother's OWN birth claim and her son's birth
        # claim (which names her as `roles: {parent: [...]}`) used to land in
        # the same ('birth',) bucket for her, purely because persons: named
        # her on both - the same "everyone named" bucketing #63 already fixed
        # for marriage/divorce. Non-overlapping vital dates on two records of
        # two different people's births must never read as a contradiction.
        self._seed_persons_sources()
        self.conn.execute("INSERT INTO persons(id, name, living, tier, path) VALUES "
                           "('p-bbbbbbbbbb','Son','false','curated','y.md')")
        _insert_claim(self.conn, 'c-aaaaaaaaaa', 's-1111111111', 'birth',
                       'born 1888', date_edtf='1888', persons=['p-aaaaaaaaaa'])
        _insert_claim(self.conn, 'c-bbbbbbbbbb', 's-2222222222', 'birth',
                       'born 1918 to Test Person', date_edtf='1918',
                       persons=['p-bbbbbbbbbb', 'p-aaaaaaaaaa'],
                       roles={'p-bbbbbbbbbb': 'child', 'p-aaaaaaaaaa': 'parent'})
        self.conn.commit()

        result = xref.run_xref(self.archive_root)
        self.assertEqual(result['groups'], [])

    def test_death_claim_with_no_roles_at_all_naming_two_people_enters_neither_bucket(
            self) -> None:
        # #126, reopened: a death claim naming two people with NO roles: map
        # at all (not even a partial one, unlike the roled parent/child shape
        # above) has not said which of them died - `vital_subjects` now
        # answers [] for this shape rather than "everyone named". Neither
        # person's own death bucket may be entered by a claim that has not
        # actually said it is about them.
        #
        # #172: unlike before, this claim must not just vanish - it is the
        # vital twin of the roles-less marriage certificate, and gets the
        # same `unscoped` treatment so a human can see it and add a roles:
        # map.
        self._seed_persons_sources()
        self.conn.execute("INSERT INTO persons(id, name, living, tier, path) VALUES "
                           "('p-bbbbbbbbbb','Kin','false','curated','y.md')")
        _insert_claim(self.conn, 'c-aaaaaaaaaa', 's-1111111111', 'death',
                       'died 1940', date_edtf='1940', persons=['p-aaaaaaaaaa'])
        _insert_claim(self.conn, 'c-bbbbbbbbbb', 's-2222222222', 'death',
                       'visited the grave in 1940, no roles noted',
                       date_edtf='1940', persons=['p-aaaaaaaaaa', 'p-bbbbbbbbbb'])
        self.conn.commit()

        result = xref.run_xref(self.archive_root)
        self.assertEqual(result['groups'], [])
        unscoped_ids = [item['claim']['id'] for item in result['unscoped']]
        self.assertEqual(unscoped_ids, ['c-bbbbbbbbbb'])
        self.assertEqual(
            sorted(result['unscoped'][0]['persons']),
            sorted(['Test Person', 'Kin']),
        )

    def test_parked_vital_claim_with_no_roles_also_added_to_unscoped(self) -> None:
        # #172's specific gap over `fha lint`'s W132: W132 fires only on
        # ACCEPTED, non-negated claims (the derivation bargain W125/W126
        # share), but `fha xref` compares BOTH accepted and parked claims
        # (`suggested` with a `reviewed:` date, SPEC §8.1). A parked
        # claim of the identical zero-role-signal shape must still be
        # reported here, even though it never trips W132.
        self._seed_persons_sources()
        self.conn.execute("INSERT INTO persons(id, name, living, tier, path) VALUES "
                           "('p-bbbbbbbbbb','Kin','false','curated','y.md')")
        _insert_claim(self.conn, 'c-aaaaaaaaaa', 's-1111111111', 'death',
                       'died 1940, status still under review', date_edtf='1940',
                       status='suggested', reviewed='2026-03-01',
                       persons=['p-aaaaaaaaaa', 'p-bbbbbbbbbb'])
        self.conn.commit()

        result = xref.run_xref(self.archive_root)
        self.assertEqual(result['groups'], [])
        unscoped_ids = [item['claim']['id'] for item in result['unscoped']]
        self.assertEqual(unscoped_ids, ['c-aaaaaaaaaa'])

    def test_never_reviewed_suggested_claim_is_not_compared(self) -> None:
        # A draft no one has looked at yet stays out of the comparison.
        self._seed_persons_sources()
        self.conn.execute("INSERT INTO persons(id, name, living, tier, path) VALUES "
                           "('p-bbbbbbbbbb','Kin','false','curated','y.md')")
        _insert_claim(self.conn, 'c-aaaaaaaaaa', 's-1111111111', 'death',
                       'died 1940, a fresh draft', date_edtf='1940',
                       status='suggested', persons=['p-aaaaaaaaaa', 'p-bbbbbbbbbb'])
        self.conn.commit()
        result = xref.run_xref(self.archive_root)
        self.assertEqual(result['unscoped'], [])

    def test_birth_claim_with_no_roles_at_all_added_to_unscoped(self) -> None:
        # Finding 2's scope explicitly includes birth, not just
        # death/burial/baptism (W132 covers only the latter three - birth
        # already has its own W126 built on a different rule,
        # `_lib.parentage_parties` - but `_OTHER_VITAL_TYPES` in this file
        # includes birth, and the same zero-role-signal shape must not
        # silently drop out of `fha xref` for it either).
        self._seed_persons_sources()
        self.conn.execute("INSERT INTO persons(id, name, living, tier, path) VALUES "
                           "('p-bbbbbbbbbb','Sibling','false','curated','y.md')")
        _insert_claim(self.conn, 'c-aaaaaaaaaa', 's-1111111111', 'birth',
                       'birth record names two people, no roles', date_edtf='1900',
                       persons=['p-aaaaaaaaaa', 'p-bbbbbbbbbb'])
        self.conn.commit()

        result = xref.run_xref(self.archive_root)
        self.assertEqual(result['groups'], [])
        unscoped_ids = [item['claim']['id'] for item in result['unscoped']]
        self.assertEqual(unscoped_ids, ['c-aaaaaaaaaa'])

    def test_death_claim_with_shared_deceased_role_not_added_to_unscoped(self) -> None:
        # SPEC §8.3's `roles: deceased:` (this branch's #173 follow-up) names
        # both subjects of a shared death directly - `vital_subjects` case 3,
        # resolved fine. This must NOT land in `unscoped`: the claim answered
        # the question, it just answered it for two people at once.
        self._seed_persons_sources()
        self.conn.execute("INSERT INTO persons(id, name, living, tier, path) VALUES "
                           "('p-bbbbbbbbbb','Co-victim','false','curated','y.md')")
        _insert_claim(self.conn, 'c-aaaaaaaaaa', 's-1111111111', 'death',
                       'both died in the same accident, 1940', date_edtf='1940',
                       persons=['p-aaaaaaaaaa', 'p-bbbbbbbbbb'],
                       roles={'p-aaaaaaaaaa': 'deceased', 'p-bbbbbbbbbb': 'deceased'})
        self.conn.commit()

        result = xref.run_xref(self.archive_root)
        self.assertEqual(result['unscoped'], [])

    def test_death_claim_with_old_unroled_convention_not_added_to_unscoped(self) -> None:
        # The older, still-valid convention (`vital_subjects` case 4): name
        # everyone else's part and leave the decedent unroled. The claim
        # answered the question via silence-about-one-person, not
        # silence-about-everyone, so it must not be reported as unscoped.
        self._seed_persons_sources()
        self.conn.execute("INSERT INTO persons(id, name, living, tier, path) VALUES "
                           "('p-bbbbbbbbbb','Widow','false','curated','y.md')")
        _insert_claim(self.conn, 'c-aaaaaaaaaa', 's-1111111111', 'death',
                       'died 1940, survived by his wife', date_edtf='1940',
                       persons=['p-aaaaaaaaaa', 'p-bbbbbbbbbb'],
                       roles={'p-bbbbbbbbbb': 'spouse'})
        self.conn.commit()

        result = xref.run_xref(self.archive_root)
        self.assertEqual(result['unscoped'], [])

    def test_negated_death_claim_naming_two_people_no_roles_stays_unscoped(
            self) -> None:
        # #173 follow-up, SECOND round (post-merge Codex review): the first
        # round's fix treated a `negated: true`, zero-role, 2+-person vital
        # claim as automatically "about everyone named" (modeled on the
        # marriage/divorce negation bullet), reasoning that a confirmed
        # "neither of them died" has answered the question for everyone it
        # names. Codex's follow-up review caught the over-correction: that
        # reasoning only holds for a GENUINE joint negation. The identical
        # zero-role shape is ALSO how a negated claim naming the real subject
        # plus an incidental bystander looks ("it wasn't A who died - B just
        # happened to be there too") - there is no way to tell the two apart
        # from the claim alone, which is exactly `vital_subjects`'s case 2a
        # ambiguity (#126), and negation only flips the assertion's polarity,
        # not which named person the claim is about. So this shape reverts to
        # the SAME `unscoped` treatment its positive counterpart already gets
        # (test_death_claim_with_no_roles_at_all_naming_two_people_enters_
        # neither_bucket above) - safe, consistent "ask a human via roles:"
        # behavior, not a regression to the pre-#173 bug (which was about a
        # POSITIVE ambiguous claim being silently mis-scoped as "everyone",
        # a different problem than "an ambiguous claim isn't auto-compared
        # until a human disambiguates it").
        self._seed_persons_sources()
        self.conn.execute("INSERT INTO persons(id, name, living, tier, path) VALUES "
                           "('p-bbbbbbbbbb','Kin','false','curated','y.md')")
        _insert_claim(self.conn, 'c-aaaaaaaaaa', 's-1111111111', 'death',
                       'neither died, contrary to a rumor', date_edtf='1940',
                       negated=1, persons=['p-aaaaaaaaaa', 'p-bbbbbbbbbb'])
        _insert_claim(self.conn, 'c-bbbbbbbbbb', 's-2222222222', 'death',
                       'died 1940', date_edtf='1940', persons=['p-aaaaaaaaaa'])
        self.conn.commit()

        result = xref.run_xref(self.archive_root)
        # Excluded from every comparison bucket - no fabricated contradiction
        # against Test Person's real death claim - and reported in `unscoped`
        # instead so a human can add `roles: deceased:` to say which of them
        # (if not both) the negation is actually about.
        self.assertEqual(result['groups'], [])
        unscoped_ids = [item['claim']['id'] for item in result['unscoped']]
        self.assertEqual(unscoped_ids, ['c-aaaaaaaaaa'])

    def test_negated_bystander_death_claim_does_not_contradict_bystanders_own_death(
            self) -> None:
        # The concrete failure case Codex's follow-up finding named: a
        # negated claim naming the real subject (A) and an incidental
        # bystander (B, "just happened to be there too") with no roles: map
        # must not read as contradicting B's own, unrelated, accepted death
        # claim. Guessing "about both" here (the over-corrected behavior)
        # would flag B's real death record as contradicting a negation that
        # was never about B in the first place.
        self._seed_persons_sources()
        self.conn.execute("INSERT INTO persons(id, name, living, tier, path) VALUES "
                           "('p-bbbbbbbbbb','Bystander','false','curated','y.md')")
        _insert_claim(self.conn, 'c-aaaaaaaaaa', 's-1111111111', 'death',
                       "it wasn't Test Person who died - Bystander was just there too",
                       date_edtf='1940', negated=1,
                       persons=['p-aaaaaaaaaa', 'p-bbbbbbbbbb'])
        _insert_claim(self.conn, 'c-bbbbbbbbbb', 's-2222222222', 'death',
                       'Bystander died 1962, unrelated record', date_edtf='1962',
                       persons=['p-bbbbbbbbbb'])
        self.conn.commit()

        result = xref.run_xref(self.archive_root)
        # No group at all: the negated claim is unscoped (not in either
        # person's bucket), so Bystander's own real death claim never gets
        # compared against it.
        self.assertEqual(result['groups'], [])
        unscoped_ids = [item['claim']['id'] for item in result['unscoped']]
        self.assertEqual(unscoped_ids, ['c-aaaaaaaaaa'])

    def test_negated_death_claim_with_shared_deceased_role_compares_fine(self) -> None:
        # A roled negation is NOT the ambiguous case 2a shape and must keep
        # comparing normally either way: `roles: deceased:` (SPEC §8.3)
        # explicitly names who a negation is about, the same as it does for a
        # positive claim (test_death_claim_with_shared_deceased_role_not_
        # added_to_unscoped above) - there is nothing left to disambiguate,
        # so this is not affected by the case 2a reversion at all.
        self._seed_persons_sources()
        self.conn.execute("INSERT INTO persons(id, name, living, tier, path) VALUES "
                           "('p-bbbbbbbbbb','Kin','false','curated','y.md')")
        _insert_claim(self.conn, 'c-aaaaaaaaaa', 's-1111111111', 'death',
                       'neither of them died in the wreck, contrary to reports',
                       date_edtf='1940', negated=1,
                       persons=['p-aaaaaaaaaa', 'p-bbbbbbbbbb'],
                       roles={'p-aaaaaaaaaa': 'deceased', 'p-bbbbbbbbbb': 'deceased'})
        _insert_claim(self.conn, 'c-bbbbbbbbbb', 's-2222222222', 'death',
                       'died 1940', date_edtf='1940', persons=['p-aaaaaaaaaa'])
        self.conn.commit()

        result = xref.run_xref(self.archive_root)
        self.assertEqual(result['unscoped'], [])
        self.assertEqual(len(result['groups']), 1)
        group = result['groups'][0]
        self.assertEqual(group['person_name'], 'Test Person')
        self.assertEqual(len(group['pairs']), 1)
        pair = group['pairs'][0]
        self.assertEqual(pair['kind'], 'contradicts')
        self.assertEqual(
            {pair['claim_a']['id'], pair['claim_b']['id']},
            {'c-aaaaaaaaaa', 'c-bbbbbbbbbb'},
        )

    def test_same_source_pair_excluded(self) -> None:
        self._seed_persons_sources()
        _insert_claim(self.conn, 'c-aaaaaaaaaa', 's-1111111111', 'birth',
                       'born 1840', date_edtf='1840', persons=['p-aaaaaaaaaa'])
        _insert_claim(self.conn, 'c-bbbbbbbbbb', 's-1111111111', 'birth',
                       'born 1840 again', date_edtf='1840', persons=['p-aaaaaaaaaa'])
        self.conn.commit()

        result = xref.run_xref(self.archive_root)
        self.assertEqual(result['groups'], [])

    def test_already_linked_pair_excluded(self) -> None:
        self._seed_persons_sources()
        _insert_claim(self.conn, 'c-aaaaaaaaaa', 's-1111111111', 'birth',
                       'born 1840', date_edtf='1840', persons=['p-aaaaaaaaaa'])
        _insert_claim(self.conn, 'c-bbbbbbbbbb', 's-2222222222', 'birth',
                       'born 1840 also', date_edtf='1840', persons=['p-aaaaaaaaaa'])
        self.conn.execute(
            "INSERT INTO claim_links(claim_id, rel, target_id) VALUES ('c-aaaaaaaaaa','corroborates','c-bbbbbbbbbb')"
        )
        self.conn.commit()

        result = xref.run_xref(self.archive_root)
        self.assertEqual(result['groups'], [])

    def test_different_type_not_paired(self) -> None:
        self._seed_persons_sources()
        _insert_claim(self.conn, 'c-aaaaaaaaaa', 's-1111111111', 'birth',
                       'born 1840', date_edtf='1840', persons=['p-aaaaaaaaaa'])
        _insert_claim(self.conn, 'c-bbbbbbbbbb', 's-2222222222', 'occupation',
                       'worked as a clerk', date_edtf='1840', persons=['p-aaaaaaaaaa'])
        self.conn.commit()

        result = xref.run_xref(self.archive_root)
        self.assertEqual(result['groups'], [])

    def test_non_overlapping_substantive_dates_not_paired(self) -> None:
        self._seed_persons_sources()
        _insert_claim(self.conn, 'c-aaaaaaaaaa', 's-1111111111', 'residence',
                       'lived in Topeka', date_edtf='1880', persons=['p-aaaaaaaaaa'])
        _insert_claim(self.conn, 'c-bbbbbbbbbb', 's-2222222222', 'residence',
                       'lived in Wichita', date_edtf='1900', persons=['p-aaaaaaaaaa'])
        self.conn.commit()

        result = xref.run_xref(self.archive_root)
        self.assertEqual(result['groups'], [])

    def test_census_claims_with_head_household_roles_still_compare(self) -> None:
        # Regression guard: `vital_subjects` must be scoped to genuine vital
        # types only (_VITAL_TYPES minus the couple types), never applied to
        # a substantive type like census. A census claim's `roles: {head:
        # [...], household_member: [...]}` legitimately roles EVERY person on
        # the record, so vital_subjects (which looks for whoever the roles:
        # map left UNROLED) would find nobody and wrongly empty this person's
        # census bucket entirely if it were consulted here - silently
        # breaking every census comparison archive-wide, not just this one.
        self._seed_persons_sources()
        _insert_claim(self.conn, 'c-aaaaaaaaaa', 's-1111111111', 'census',
                       '1880 census, head of household', date_edtf='1880',
                       persons=['p-aaaaaaaaaa'], roles={'p-aaaaaaaaaa': 'head'})
        _insert_claim(self.conn, 'c-bbbbbbbbbb', 's-2222222222', 'census',
                       '1880 census, household member', date_edtf='1880',
                       persons=['p-aaaaaaaaaa'], roles={'p-aaaaaaaaaa': 'household_member'})
        self.conn.commit()

        result = xref.run_xref(self.archive_root)
        self.assertEqual(len(result['groups']), 1)
        pairs = result['groups'][0]['pairs']
        self.assertEqual(pairs[0]['kind'], 'corroborates')

    def test_duplicate_person_row_keeps_first_role_for_vital_subject(self) -> None:
        # claim_persons has no UNIQUE constraint (persons: [P-a,
        # "[[Alice Smith]]"] is one person written two ways and lands twice,
        # per the module's own ORDER BY position comment above). The FIRST
        # occurrence's role must win when building claim_role, same as every
        # other first-occurrence-wins contract in this codebase - otherwise a
        # duplicate row with a blank/different role can silently overwrite
        # the real one (e.g. the birth subject's own 'child' role) and
        # vital_subjects reads the wrong - or no - subject for the claim.
        self._seed_persons_sources()
        self.conn.execute("INSERT INTO persons(id, name, living, tier, path) VALUES "
                           "('p-bbbbbbbbbb','Parent','false','curated','y.md')")
        self.conn.execute(
            "INSERT INTO claims(id, source_id, type, date_edtf, value, status, negated) "
            "VALUES ('c-aaaaaaaaaa','s-1111111111','birth','1918','born 1918','accepted',0)"
        )
        # p-aaaaaaaaaa (the baby) appears TWICE: first correctly roled
        # 'child', then a duplicate (e.g. an ID entry after a name-alias
        # entry) mistakenly roled 'parent' - the trap a plain dict assignment
        # falls into, since it's inserted AFTER the correct row. A blank
        # duplicate role would still get caught by vital_subjects' own
        # "unroled" fallback case regardless of which role wins, so this
        # needs a duplicate with a DIFFERENT real role to actually diverge:
        # last-wins reads p-a as only ever 'parent' (never 'child'), which
        # `vital_subjects` cannot satisfy from ANY of its four cases (not the
        # subject role, and not unroled either) - subjects becomes [], and
        # p-a's own birth claim is wrongly excluded from her own bucket.
        self.conn.execute(
            "INSERT INTO claim_persons(claim_id, person_id, position, role) VALUES "
            "('c-aaaaaaaaaa','p-aaaaaaaaaa',0,'child')"
        )
        self.conn.execute(
            "INSERT INTO claim_persons(claim_id, person_id, position, role) VALUES "
            "('c-aaaaaaaaaa','p-bbbbbbbbbb',1,'parent')"
        )
        self.conn.execute(
            "INSERT INTO claim_persons(claim_id, person_id, position, role) VALUES "
            "('c-aaaaaaaaaa','p-aaaaaaaaaa',2,'parent')"
        )
        _insert_claim(self.conn, 'c-bbbbbbbbbb', 's-2222222222', 'birth',
                       'born 1920, contradicting record', date_edtf='1920',
                       persons=['p-aaaaaaaaaa'])
        self.conn.commit()

        result = xref.run_xref(self.archive_root)
        # If the duplicate's blank role had won, p-aaaaaaaaaa would read as
        # NOT a subject of c-aaaaaaaaaa (nobody there carries 'child'), the
        # claim would be excluded from her own bucket, and there would be no
        # group/pair at all. The first ('child') role winning means it stays
        # in her bucket and compares against her other birth claim.
        self.assertEqual(len(result['groups']), 1)
        pairs = result['groups'][0]['pairs']
        self.assertEqual(pairs[0]['kind'], 'contradicts')

    def test_matching_place_id_corroborates_despite_place_text_wording(self) -> None:
        self._seed_persons_sources()
        _insert_claim(self.conn, 'c-aaaaaaaaaa', 's-1111111111', 'birth',
                       'born 1840', date_edtf='1840', place_id='l-aaaaaaaaaa',
                       place_text='Fairview, Breton County, Kansas', persons=['p-aaaaaaaaaa'])
        _insert_claim(self.conn, 'c-bbbbbbbbbb', 's-2222222222', 'birth',
                       'born 1840', date_edtf='1840', place_id='l-aaaaaaaaaa',
                       place_text='Fairview City, Breton, Kansas', persons=['p-aaaaaaaaaa'])
        self.conn.commit()

        result = xref.run_xref(self.archive_root)
        pairs = result['groups'][0]['pairs']
        self.assertEqual(pairs[0]['kind'], 'corroborates')

    def test_differing_place_id_contradicts_even_with_similar_text(self) -> None:
        self._seed_persons_sources()
        _insert_claim(self.conn, 'c-aaaaaaaaaa', 's-1111111111', 'birth',
                       'born 1840', date_edtf='1840', place_id='l-aaaaaaaaaa',
                       place_text='Fairview, Kansas', persons=['p-aaaaaaaaaa'])
        _insert_claim(self.conn, 'c-bbbbbbbbbb', 's-2222222222', 'birth',
                       'born 1840', date_edtf='1840', place_id='l-bbbbbbbbbb',
                       place_text='Fairview, Kansas', persons=['p-aaaaaaaaaa'])
        self.conn.commit()

        result = xref.run_xref(self.archive_root)
        pairs = result['groups'][0]['pairs']
        self.assertEqual(pairs[0]['kind'], 'contradicts')

    def test_negation_polarity_mismatch_contradicts_regardless_of_dates(self) -> None:
        self._seed_persons_sources()
        _insert_claim(self.conn, 'c-aaaaaaaaaa', 's-1111111111', 'marriage',
                       'married 1870', date_edtf='1870', persons=['p-aaaaaaaaaa'])
        _insert_claim(self.conn, 'c-bbbbbbbbbb', 's-2222222222', 'marriage',
                       'never married', date_edtf=None, negated=1, persons=['p-aaaaaaaaaa'])
        self.conn.commit()

        result = xref.run_xref(self.archive_root)
        pairs = result['groups'][0]['pairs']
        self.assertEqual(pairs[0]['kind'], 'contradicts')

    def test_relationship_claims_with_different_roles_not_paired(self) -> None:
        self._seed_persons_sources()
        self.conn.execute("INSERT INTO persons(id, name, living, tier, path) VALUES "
                           "('p-bbbbbbbbbb','Parent','false','curated','y.md')")
        self.conn.execute("INSERT INTO persons(id, name, living, tier, path) VALUES "
                           "('p-cccccccccc','Child','false','curated','z.md')")
        _insert_claim(self.conn, 'c-aaaaaaaaaa', 's-1111111111', 'relationship',
                       'child of parent', subtype='biological',
                       persons=['p-aaaaaaaaaa', 'p-bbbbbbbbbb'],
                       roles={'p-aaaaaaaaaa': 'child', 'p-bbbbbbbbbb': 'parent'})
        _insert_claim(self.conn, 'c-bbbbbbbbbb', 's-2222222222', 'relationship',
                       'parent of child', subtype='biological',
                       persons=['p-aaaaaaaaaa', 'p-cccccccccc'],
                       roles={'p-aaaaaaaaaa': 'parent', 'p-cccccccccc': 'child'})
        self.conn.commit()

        result = xref.run_xref(self.archive_root)
        self.assertEqual(result['groups'], [])

    def _two_ties(self, first: dict, second: dict, subtype: str | None = 'biological',
                  second_subtype: str | None = 'as the first') -> list[tuple[str, str]]:
        """Two records' relationship claims, each `{name: role}`: whose page
        lists the pair, and what it is called."""
        ids = {'Thomas': 'p-aaaaaaaaaa', 'Margaret': 'p-bbbbbbbbbb', 'Calvin': 'p-cccccccccc',
               'Frances': 'p-dddddddddd', 'Rose': 'p-eeeeeeeeee'}
        for table in ('claim_persons', 'claims', 'sources', 'persons'):
            self.conn.execute(f'DELETE FROM {table}')
        self._seed_persons_sources()
        self.conn.execute('DELETE FROM persons')
        self.conn.executemany("INSERT INTO persons(id, name, living, tier, path) VALUES (?,?,'false','curated','x.md')",
                              [(pid, name) for name, pid in ids.items()])
        for cid, sid, people, nature in (
                ('c-aaaaaaaaaa', 's-1111111111', first, subtype),
                ('c-bbbbbbbbbb', 's-2222222222', second, subtype if second_subtype == 'as the first' else second_subtype)):
            _insert_claim(self.conn, cid, sid, 'relationship', 'as the record says', subtype=nature,
                          persons=[ids[name] for name in people], roles={ids[name]: role for name, role in people.items()})
        self.conn.commit()
        return [(group['person_name'], pair['kind']) for group in xref.run_xref(self.archive_root)['groups']
                for pair in group['pairs']]

    def test_two_children_of_one_couple_do_not_back_each_other_up(self) -> None:
        # Frances's record was offered as proof that Calvin is a child of
        # Thomas and Margaret, because each parent stood on both.
        parents = {'Thomas': 'parent', 'Margaret': 'parent'}
        self.assertEqual(self._two_ties({'Calvin': 'child', **parents}, {'Frances': 'child', **parents}), [])
        self.assertEqual(self._two_ties({'Calvin': 'child', **parents}, {'Calvin': 'child', **parents}),
                         [('Calvin', 'corroborates'), ('Margaret', 'corroborates'), ('Thomas', 'corroborates')])
        self.assertEqual(self._two_ties({'Calvin': 'child', **parents}, {'Calvin': 'child', 'Thomas': 'father'}),
                         [('Calvin', 'corroborates'), ('Thomas', 'corroborates')])

    def test_a_tie_with_no_nature_written_is_a_biological_one(self) -> None:
        tie = {'Calvin': 'child', 'Thomas': 'parent'}
        self.assertEqual(self._two_ties(tie, tie, 'biological', None), [('Calvin', 'corroborates'), ('Thomas', 'corroborates')])
        self.assertEqual(self._two_ties(tie, tie, 'biological', 'adoptive'), [])
        # "Rose, stepmother of Calvin" is no proof that she bore him.
        self.assertEqual(self._two_ties({'Calvin': 'child', 'Rose': 'stepmother'}, {'Calvin': 'child', 'Rose': 'parent'},
                                        None, 'biological'), [])

    def test_a_wedding_beside_an_adoption_is_not_an_adoptive_one(self) -> None:
        # "Frances, adopted daughter of Margaret, married Calvin."
        self.assertEqual(self._two_ties({'Frances': 'child\x1fspouse', 'Margaret': 'parent', 'Calvin': 'spouse'},
                                        {'Frances': 'spouse', 'Calvin': 'spouse'}, 'adoptive', None),
                         [('Calvin', 'corroborates'), ('Frances', 'corroborates')])

    def test_a_brother_and_a_grandparent_keep_their_tie_whoever_else_is_named(self) -> None:
        # The family tree draws neither, so their ties are read by themselves.
        pair = {'Calvin': 'sibling', 'Frances': 'sibling'}
        for also in ({'Rose': 'parent'}, {'Rose': None}):
            with self.subTest(also=also):
                self.assertEqual(self._two_ties(pair, {**pair, **also}, None),
                                 [('Calvin', 'corroborates'), ('Frances', 'corroborates')])
        family = {'Thomas': 'parent', 'Rose': 'grandparent'}
        self.assertEqual(self._two_ties({'Calvin': 'child', **family}, {'Calvin': 'child', 'Rose': 'grandparent'}, None),
                         [('Rose', 'corroborates')])
        self.assertEqual(self._two_ties({'Calvin': 'child', **family}, {'Frances': 'child', **family}, None), [])
        # The child a record is about is one of the brothers and sisters it names.
        both = [('Calvin', 'corroborates'), ('Frances', 'corroborates')]
        for more in ({}, {'Rose': 'sibling'}):
            with self.subTest(more=more):
                calvins = {'Calvin': 'child', 'Thomas': 'parent', 'Frances': 'sibling', **more}
                self.assertEqual(self._two_ties(calvins, pair, None), both)
                self.assertEqual(self._two_ties(calvins, {'Frances': 'child', 'Margaret': 'parent', 'Calvin': 'sibling'}, None), both)
        # Whose record it is, and a wife beside the head of a household.
        for others, found in (({'Thomas': 'subject', 'Margaret': 'parent'}, []),
                              ({'Thomas': 'head', 'Margaret': 'wife'}, [('Margaret', 'corroborates')])):
            with self.subTest(others=others):
                self.assertEqual(self._two_ties({'Calvin': 'child', **others}, {'Frances': 'child', **others}, None), found)

    def test_who_told_it_is_no_tie(self) -> None:
        told = {'Rose': 'informant'}
        self.assertEqual(self._two_ties({'Calvin': 'child', 'Thomas': 'parent', **told},
                                        {'Calvin': 'child', 'Margaret': 'parent', **told}), [])
        self.assertEqual(self._two_ties({'Calvin': 'sibling', 'Frances': 'sibling', **told},
                                        {'Calvin': 'sibling', 'Margaret': 'sibling', **told}, None), [])

    def test_every_kind_of_tie_still_pairs_with_its_like(self) -> None:
        for subtype, a, b in (('employer', 'employee', 'employer'), (None, 'sibling', 'sibling'), ('friend', 'friend', 'friend'),
                              (None, 'grandparent', 'grandchild'), (None, 'spouse', 'spouse'), ('adoptive', 'child', 'parent')):
            with self.subTest(subtype=subtype, roles=(a, b)):
                tie = {'Calvin': a, 'Rose': b}
                self.assertEqual(self._two_ties(tie, tie, subtype), [('Calvin', 'corroborates'), ('Rose', 'corroborates')])
                self.assertEqual(self._two_ties(tie, {'Calvin': a, 'Frances': b}, subtype), [])

    def test_absent_index_returns_failed_status(self) -> None:
        self.conn.close()
        empty_root = Path(tempfile.mkdtemp())
        try:
            result = xref.run_xref(empty_root)
            self.assertEqual(result['status'], 'failed')
            self.assertEqual(result['groups'], [])
        finally:
            import shutil
            shutil.rmtree(empty_root, ignore_errors=True)

    def test_non_overlapping_burial_dates_contradict(self) -> None:
        self._seed_persons_sources()
        _insert_claim(self.conn, 'c-aaaaaaaaaa', 's-1111111111', 'burial',
                       'buried 1840', date_edtf='1840', persons=['p-aaaaaaaaaa'])
        _insert_claim(self.conn, 'c-bbbbbbbbbb', 's-2222222222', 'burial',
                       'buried 1900', date_edtf='1900', persons=['p-aaaaaaaaaa'])
        self.conn.commit()

        result = xref.run_xref(self.archive_root)
        pairs = result['groups'][0]['pairs']
        self.assertEqual(pairs[0]['kind'], 'contradicts')

    def test_overlapping_burial_value_places_may_disagree_without_place_text(self) -> None:
        self._seed_persons_sources()
        _insert_claim(self.conn, 'c-aaaaaaaaaa', 's-1111111111', 'burial',
                       'buried in Springfield', date_edtf='1840~', persons=['p-aaaaaaaaaa'])
        _insert_claim(self.conn, 'c-bbbbbbbbbb', 's-2222222222', 'burial',
                       'buried in Fairview', date_edtf='1840~', persons=['p-aaaaaaaaaa'])
        self.conn.commit()

        result = xref.run_xref(self.archive_root)
        pairs = result['groups'][0]['pairs']
        self.assertEqual(pairs[0]['kind'], 'may disagree')

    def test_negated_substantive_claim_not_overlapping_positive_not_paired(self) -> None:
        # A negated 1880 residence and a positive 1900 residence for the same
        # person are not in tension - they describe different periods, so
        # the non-overlap exclusion for recurring types should still apply
        # even when polarity differs.
        self._seed_persons_sources()
        _insert_claim(self.conn, 'c-aaaaaaaaaa', 's-1111111111', 'residence',
                       'did not reside in Topeka', date_edtf='1880', negated=1,
                       persons=['p-aaaaaaaaaa'])
        _insert_claim(self.conn, 'c-bbbbbbbbbb', 's-2222222222', 'residence',
                       'resided in Topeka', date_edtf='1900', persons=['p-aaaaaaaaaa'])
        self.conn.commit()

        result = xref.run_xref(self.archive_root)
        self.assertEqual(result['groups'], [])

    def test_negated_substantive_claim_overlapping_positive_contradicts(self) -> None:
        self._seed_persons_sources()
        _insert_claim(self.conn, 'c-aaaaaaaaaa', 's-1111111111', 'residence',
                       'did not reside in Topeka', date_edtf='1880', negated=1,
                       persons=['p-aaaaaaaaaa'])
        _insert_claim(self.conn, 'c-bbbbbbbbbb', 's-2222222222', 'residence',
                       'resided in Topeka', date_edtf='1880', persons=['p-aaaaaaaaaa'])
        self.conn.commit()

        result = xref.run_xref(self.archive_root)
        pairs = result['groups'][0]['pairs']
        self.assertEqual(pairs[0]['kind'], 'contradicts')

    def test_negated_substantive_claim_different_place_not_paired(self) -> None:
        # A negated residence claim about one place and a positive residence
        # claim about a different place, same year, aren't in conflict -
        # both can be true at once.
        self._seed_persons_sources()
        _insert_claim(self.conn, 'c-aaaaaaaaaa', 's-1111111111', 'residence',
                       'did not reside in Topeka', date_edtf='1880', negated=1,
                       place_text='Topeka', persons=['p-aaaaaaaaaa'])
        _insert_claim(self.conn, 'c-bbbbbbbbbb', 's-2222222222', 'residence',
                       'resided in Boston', date_edtf='1880',
                       place_text='Boston', persons=['p-aaaaaaaaaa'])
        self.conn.commit()

        result = xref.run_xref(self.archive_root)
        self.assertEqual(result['groups'], [])

    def test_negated_substantive_claim_same_place_text_contradicts(self) -> None:
        self._seed_persons_sources()
        _insert_claim(self.conn, 'c-aaaaaaaaaa', 's-1111111111', 'residence',
                       'did not reside there', date_edtf='1880', negated=1,
                       place_text='Topeka', persons=['p-aaaaaaaaaa'])
        _insert_claim(self.conn, 'c-bbbbbbbbbb', 's-2222222222', 'residence',
                       'resided there', date_edtf='1880',
                       place_text='Topeka', persons=['p-aaaaaaaaaa'])
        self.conn.commit()

        result = xref.run_xref(self.archive_root)
        pairs = result['groups'][0]['pairs']
        self.assertEqual(pairs[0]['kind'], 'contradicts')

    def test_marriage_to_different_spouse_not_paired(self) -> None:
        # Marriage claims always share the literal role "spouse" for both
        # parties, so role can't distinguish one marriage from another for
        # the same person - the counterpart must. A first-marriage claim and
        # a second-marriage claim (different spouse) shouldn't be compared.
        self._seed_persons_sources()
        self.conn.execute("INSERT INTO persons(id, name, living, tier, path) VALUES "
                           "('p-bbbbbbbbbb','Spouse One','false','curated','y.md')")
        self.conn.execute("INSERT INTO persons(id, name, living, tier, path) VALUES "
                           "('p-cccccccccc','Spouse Two','false','curated','z.md')")
        _insert_claim(self.conn, 'c-aaaaaaaaaa', 's-1111111111', 'marriage',
                       'married Spouse One', date_edtf='1870',
                       persons=['p-aaaaaaaaaa', 'p-bbbbbbbbbb'],
                       roles={'p-aaaaaaaaaa': 'spouse', 'p-bbbbbbbbbb': 'spouse'})
        _insert_claim(self.conn, 'c-bbbbbbbbbb', 's-2222222222', 'marriage',
                       'married Spouse Two', date_edtf='1870',
                       persons=['p-aaaaaaaaaa', 'p-cccccccccc'],
                       roles={'p-aaaaaaaaaa': 'spouse', 'p-cccccccccc': 'spouse'})
        self.conn.commit()

        result = xref.run_xref(self.archive_root)
        self.assertEqual(result['groups'], [])

    def test_marriage_to_same_spouse_corroborates(self) -> None:
        self._seed_persons_sources()
        self.conn.execute("INSERT INTO persons(id, name, living, tier, path) VALUES "
                           "('p-bbbbbbbbbb','Spouse','false','curated','y.md')")
        _insert_claim(self.conn, 'c-aaaaaaaaaa', 's-1111111111', 'marriage',
                       'married Spouse', date_edtf='1870',
                       persons=['p-aaaaaaaaaa', 'p-bbbbbbbbbb'],
                       roles={'p-aaaaaaaaaa': 'spouse', 'p-bbbbbbbbbb': 'spouse'})
        _insert_claim(self.conn, 'c-bbbbbbbbbb', 's-2222222222', 'marriage',
                       'married Spouse', date_edtf='1870',
                       persons=['p-aaaaaaaaaa', 'p-bbbbbbbbbb'],
                       roles={'p-aaaaaaaaaa': 'spouse', 'p-bbbbbbbbbb': 'spouse'})
        self.conn.commit()

        result = xref.run_xref(self.archive_root)
        pairs = result['groups'][0]['pairs']
        self.assertEqual(pairs[0]['kind'], 'corroborates')

    def test_negated_marriage_with_no_spouse_named_contradicts_positive_marriage(self) -> None:
        # "Never married" proof claims name no spouse, so they can't be
        # bucketed by counterpart the way a normal marriage claim is - they
        # have to be compared against every marriage claim for this person.
        self._seed_persons_sources()
        self.conn.execute("INSERT INTO persons(id, name, living, tier, path) VALUES "
                           "('p-bbbbbbbbbb','Spouse','false','curated','y.md')")
        _insert_claim(self.conn, 'c-aaaaaaaaaa', 's-1111111111', 'marriage',
                       'never married', date_edtf='1870', negated=1,
                       persons=['p-aaaaaaaaaa'])
        _insert_claim(self.conn, 'c-bbbbbbbbbb', 's-2222222222', 'marriage',
                       'married Spouse', date_edtf='1870',
                       persons=['p-aaaaaaaaaa', 'p-bbbbbbbbbb'],
                       roles={'p-aaaaaaaaaa': 'spouse', 'p-bbbbbbbbbb': 'spouse'})
        self.conn.commit()

        result = xref.run_xref(self.archive_root)
        pairs = result['groups'][0]['pairs']
        self.assertEqual(pairs[0]['kind'], 'contradicts')

    def test_divorce_from_different_spouse_not_paired(self) -> None:
        self._seed_persons_sources()
        self.conn.execute("INSERT INTO persons(id, name, living, tier, path) VALUES "
                           "('p-bbbbbbbbbb','Spouse One','false','curated','y.md')")
        self.conn.execute("INSERT INTO persons(id, name, living, tier, path) VALUES "
                           "('p-cccccccccc','Spouse Two','false','curated','z.md')")
        _insert_claim(self.conn, 'c-aaaaaaaaaa', 's-1111111111', 'divorce',
                       'divorced Spouse One', date_edtf='1870',
                       persons=['p-aaaaaaaaaa', 'p-bbbbbbbbbb'],
                       roles={'p-aaaaaaaaaa': 'spouse', 'p-bbbbbbbbbb': 'spouse'})
        _insert_claim(self.conn, 'c-bbbbbbbbbb', 's-2222222222', 'divorce',
                       'divorced Spouse Two', date_edtf='1870',
                       persons=['p-aaaaaaaaaa', 'p-cccccccccc'],
                       roles={'p-aaaaaaaaaa': 'spouse', 'p-cccccccccc': 'spouse'})
        self.conn.commit()

        result = xref.run_xref(self.archive_root)
        self.assertEqual(result['groups'], [])

    def test_vital_place_phrase_excludes_trailing_date_clause(self) -> None:
        # "born in Springfield in 1840" should compare as place "Springfield",
        # not "Springfield in 1840" - the date belongs to date_edtf, not the
        # place phrase, so this isn't a place mismatch with bare "Springfield".
        self._seed_persons_sources()
        _insert_claim(self.conn, 'c-aaaaaaaaaa', 's-1111111111', 'birth',
                       'born in Springfield in 1840', date_edtf='1840', persons=['p-aaaaaaaaaa'])
        _insert_claim(self.conn, 'c-bbbbbbbbbb', 's-2222222222', 'birth',
                       'born in Springfield', date_edtf='1840', persons=['p-aaaaaaaaaa'])
        self.conn.commit()

        result = xref.run_xref(self.archive_root)
        pairs = result['groups'][0]['pairs']
        self.assertEqual(pairs[0]['kind'], 'corroborates')

    def test_relationship_claim_bundling_extra_counterpart_still_pairs(self) -> None:
        # One source bundles two children under one parent claim
        # (roles: parent: [P2, P3]); another source only names one of them.
        # The bundled claim should still be compared against the claim that
        # names just the shared counterpart, since both assert the same
        # parent-of-P2 edge.
        self._seed_persons_sources()
        self.conn.execute("INSERT INTO persons(id, name, living, tier, path) VALUES "
                           "('p-bbbbbbbbbb','Child Two','false','curated','y.md')")
        self.conn.execute("INSERT INTO persons(id, name, living, tier, path) VALUES "
                           "('p-cccccccccc','Child Three','false','curated','z.md')")
        _insert_claim(self.conn, 'c-aaaaaaaaaa', 's-1111111111', 'relationship',
                       'parent of two children', subtype='biological',
                       persons=['p-aaaaaaaaaa', 'p-bbbbbbbbbb', 'p-cccccccccc'],
                       roles={'p-aaaaaaaaaa': 'parent', 'p-bbbbbbbbbb': 'child',
                              'p-cccccccccc': 'child'})
        _insert_claim(self.conn, 'c-bbbbbbbbbb', 's-2222222222', 'relationship',
                       'parent of one child', subtype='biological',
                       persons=['p-aaaaaaaaaa', 'p-bbbbbbbbbb'],
                       roles={'p-aaaaaaaaaa': 'parent', 'p-bbbbbbbbbb': 'child'})
        self.conn.commit()

        result = xref.run_xref(self.archive_root)
        pairs = result['groups'][0]['pairs']
        self.assertEqual(len(pairs), 1)
        self.assertEqual(pairs[0]['kind'], 'corroborates')

    def test_a_parent_who_was_also_the_informant_pairs_with_a_plain_parent_claim(self) -> None:
        # #266 review P3-3: claim_persons.role holds every role a person
        # carries. Keyed whole, 'informant<US>parent' never met 'parent', so
        # two records of one parent-child bond were never compared.
        self._seed_persons_sources()
        self.conn.execute("INSERT INTO persons(id, name, living, tier, path) VALUES "
                           "('p-bbbbbbbbbb','Child Two','false','curated','y.md')")
        _insert_claim(self.conn, 'c-aaaaaaaaaa', 's-1111111111', 'relationship',
                       'mother of the child, and the informant', subtype='biological',
                       persons=['p-aaaaaaaaaa', 'p-bbbbbbbbbb'],
                       roles={'p-aaaaaaaaaa': 'informant\x1fparent',
                              'p-bbbbbbbbbb': 'child'})
        _insert_claim(self.conn, 'c-bbbbbbbbbb', 's-2222222222', 'relationship',
                       'mother of the child', subtype='biological',
                       persons=['p-aaaaaaaaaa', 'p-bbbbbbbbbb'],
                       roles={'p-aaaaaaaaaa': 'parent', 'p-bbbbbbbbbb': 'child'})
        self.conn.commit()

        result = xref.run_xref(self.archive_root)
        # The mother's own bucket is the one the joined role used to split.
        mother = [g for g in result['groups'] if g['person_id'] == 'p-aaaaaaaaaa']
        self.assertEqual(len(mother), 1, result['groups'])
        self.assertEqual(len(mother[0]['pairs']), 1)
        self.assertEqual(mother[0]['pairs'][0]['kind'], 'corroborates')

    def test_missing_required_column_returns_failed_status(self) -> None:
        # A cache built against an older claims schema has all the required
        # tables (so the table probe passes) but is missing a column xref's
        # query selects - this must surface the documented incompatible-
        # schema message rather than an uncaught OperationalError.
        self.conn.execute('ALTER TABLE claims RENAME TO claims_old')
        self.conn.execute(
            '''CREATE TABLE claims(
                 id TEXT PRIMARY KEY, source_id TEXT NOT NULL, type TEXT NOT NULL,
                 subtype TEXT, date_edtf TEXT, place_text TEXT, value TEXT NOT NULL,
                 status TEXT NOT NULL, negated INTEGER DEFAULT 0
               )'''
        )
        self.conn.commit()

        result = xref.run_xref(self.archive_root)
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['groups'], [])

    # ── #63: marriage/divorce bucketing by spouse_parties, not "every other
    # person" ──────────────────────────────────────────────────────────────

    def test_two_records_of_one_marriage_are_compared_via_roles_scoped_certificate(self) -> None:
        # #63's original bug: a six-person certificate correctly scoped by
        # roles: spouse: and a plain two-person claim recording the SAME
        # marriage with a conflicting place must be compared. Bucketing by
        # "every other named person" (the pre-#63 behavior) keys the
        # certificate by all four bystanders and the plain claim by just the
        # other spouse - the two never land in the same bucket, so the
        # contradiction is missed and `fha xref` reports "no
        # contradictions" when it actually means "couldn't tell".
        self._seed_persons_sources()
        for pid, name in (
            ('p-bbbbbbbbbb', 'Bride'),
            ('p-cccccccccc', 'Groom Father'),
            ('p-dddddddddd', 'Groom Mother'),
            ('p-eeeeeeeeee', 'Bride Father'),
            ('p-ffffffffff', 'Bride Mother'),
        ):
            self.conn.execute(
                "INSERT INTO persons(id, name, living, tier, path) VALUES (?,?,'false','curated',?)",
                (pid, name, f'{pid}.md'),
            )
        self.conn.execute(
            "INSERT INTO sources(id, title, path) VALUES ('s-3333333333','Marriage Certificate','c.md')"
        )
        _insert_claim(
            self.conn, 'c-aaaaaaaaaa', 's-3333333333', 'marriage',
            'married in Kansas', date_edtf='1870', place_text='Kansas',
            persons=['p-aaaaaaaaaa', 'p-bbbbbbbbbb', 'p-cccccccccc',
                     'p-dddddddddd', 'p-eeeeeeeeee', 'p-ffffffffff'],
            roles={'p-aaaaaaaaaa': 'spouse', 'p-bbbbbbbbbb': 'spouse'},
        )
        _insert_claim(
            self.conn, 'c-bbbbbbbbbb', 's-2222222222', 'marriage',
            'married in Missouri', date_edtf='1870', place_text='Missouri',
            persons=['p-aaaaaaaaaa', 'p-bbbbbbbbbb'],
        )
        self.conn.commit()

        result = xref.run_xref(self.archive_root)
        self.assertEqual(result['status'], 'ok')
        # Only the couple get a bucket for this claim - never the
        # certificate's parents, who are named on it but are not one of the
        # two people roles: spouse: actually calls married (#63's second
        # open question).
        self.assertEqual(
            sorted(g['person_name'] for g in result['groups']),
            ['Bride', 'Test Person'],
        )
        for group in result['groups']:
            self.assertEqual(len(group['pairs']), 1)
            self.assertEqual(group['pairs'][0]['kind'], 'contradicts')
        self.assertEqual(result['unscoped'], [])

    def test_roles_less_certificate_not_compared_against_unrelated_marriage(self) -> None:
        # #63's second probe (the naive-fix regression): a roles-less
        # certificate (no roles: spouse: map, so spouse_parties cannot tell
        # the couple from the parents also named on it) must NOT be compared
        # against the parents' own, unrelated marriage. See
        # test_naive_spouse_parties_substitution_would_fabricate_contradiction
        # below for a concrete demonstration of why the obvious substitution
        # gets this wrong. The certificate should instead be reported in
        # `unscoped`, paired with nothing.
        self._seed_persons_sources()
        self.conn.execute(
            "INSERT INTO persons(id, name, living, tier, path) VALUES "
            "('p-bbbbbbbbbb','Bride','false','curated','y.md')")
        self.conn.execute(
            "INSERT INTO persons(id, name, living, tier, path) VALUES "
            "('p-cccccccccc','Father','false','curated','z.md')")
        self.conn.execute(
            "INSERT INTO persons(id, name, living, tier, path) VALUES "
            "('p-dddddddddd','Mother','false','curated','w.md')")
        self.conn.execute(
            "INSERT INTO sources(id, title, path) VALUES ('s-3333333333','Certificate','c.md')"
        )
        self.conn.execute(
            "INSERT INTO sources(id, title, path) VALUES ('s-4444444444','Parents Marriage','d.md')"
        )
        # The roles-less certificate: groom, bride, and the groom's parents -
        # no roles: map, so spouse_parties cannot tell the couple from the
        # parents.
        _insert_claim(
            self.conn, 'c-aaaaaaaaaa', 's-3333333333', 'marriage',
            'married, certificate names four people', date_edtf='1880',
            persons=['p-aaaaaaaaaa', 'p-bbbbbbbbbb', 'p-cccccccccc', 'p-dddddddddd'],
        )
        # The parents' own, properly-scoped 1860 marriage - unrelated to
        # their son's certificate above.
        _insert_claim(
            self.conn, 'c-bbbbbbbbbb', 's-4444444444', 'marriage',
            'married 1860', date_edtf='1860',
            persons=['p-cccccccccc', 'p-dddddddddd'],
            roles={'p-cccccccccc': 'spouse', 'p-dddddddddd': 'spouse'},
        )
        self.conn.commit()

        result = xref.run_xref(self.archive_root)
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(result['groups'], [])
        unscoped_ids = [item['claim']['id'] for item in result['unscoped']]
        self.assertEqual(unscoped_ids, ['c-aaaaaaaaaa'])
        self.assertEqual(
            sorted(result['unscoped'][0]['persons']),
            sorted(['Test Person', 'Bride', 'Father', 'Mother']),
        )

    def test_naive_spouse_parties_substitution_would_fabricate_contradiction(self) -> None:
        # #63 measured that the "obvious" fix - swap _lib.spouse_parties in
        # for "every other named person" but keep the ORIGINAL two-bucket
        # split (by_group vs no_counterpart/all_of_type, where no_counterpart
        # entries are compared against every claim of that type) - is not
        # safe: an empty party set still lands a positive, merely-ambiguous
        # certificate in `no_counterpart`, which is the bucket built for
        # genuine negations and gets compared against every marriage claim
        # on file for that person.
        #
        # This reimplements exactly that naive substitution - NOT xref.py's
        # real code, which keeps ambiguous claims out of every bucket (see
        # _run_xref_queries's `unscoped_ids`) - against the same fixture as
        # test_roles_less_certificate_not_compared_against_unrelated_marriage,
        # to prove with real output that the naive approach fabricates a
        # contradiction between a certificate and an unrelated marriage.
        from _lib import spouse_parties as _spouse_parties

        cert = {
            'id': 'c-cert', 'source_id': 's-cert', 'type': 'marriage',
            'date_edtf': '1880', 'place_id': None, 'place_text': None,
            'value': 'married, certificate names four people', 'negated': 0,
        }
        parents_marriage = {
            'id': 'c-parents', 'source_id': 's-parents', 'type': 'marriage',
            'date_edtf': '1860', 'place_id': None, 'place_text': None,
            'value': 'married 1860', 'negated': 0,
        }
        cert_persons = [
            ('p-groom', None), ('p-bride', None),
            ('p-father', None), ('p-mother', None),
        ]
        parents_persons = [('p-father', 'spouse'), ('p-mother', 'spouse')]

        # The father's bucket, built the naive way.
        by_group: dict = {}
        no_counterpart: list = []
        all_of_type: list = []
        for claim, persons_with_roles in (
            (cert, cert_persons), (parents_marriage, parents_persons),
        ):
            others = frozenset(
                p for p in _spouse_parties(persons_with_roles) if p != 'p-father'
            )
            all_of_type.append(claim['id'])
            if others:
                by_group.setdefault(others, []).append(claim['id'])
            else:
                no_counterpart.append(claim['id'])

        # The certificate's spouse_parties is empty (no roles: map says
        # which two of the four are the couple), so the naive substitution
        # lands it in no_counterpart - and no_counterpart is compared
        # against every marriage claim for the father, including his own,
        # unrelated 1860 marriage.
        self.assertEqual(no_counterpart, ['c-cert'])
        self.assertIn('c-parents', all_of_type)

        kind = xref._classify_pair(cert, parents_marriage, PlaceReader(self.conn))
        self.assertEqual(
            kind, 'contradicts',
            'the naive substitution would report the certificate as '
            "contradicting the father's own, unrelated marriage")

    def test_negated_marriage_still_compares_broadly_after_scoping_fix(self) -> None:
        # Two-sided guard for #63: a genuine negation (SPEC §8.6) with no
        # spouse named must still be compared against every other marriage
        # claim for that person - the same behavior no_counterpart/
        # all_of_type gave before this fix (see also
        # test_negated_marriage_with_no_spouse_named_contradicts_positive_marriage
        # above). A negated claim is identified from its OWN `negated`
        # field, never from an empty spouse_parties result, so this must
        # keep working even though the bucketing now runs every
        # marriage/divorce claim through spouse_parties first.
        self._seed_persons_sources()
        self.conn.execute("INSERT INTO persons(id, name, living, tier, path) VALUES "
                           "('p-bbbbbbbbbb','Spouse','false','curated','y.md')")
        _insert_claim(self.conn, 'c-aaaaaaaaaa', 's-1111111111', 'divorce',
                       'no divorce on record', date_edtf=None, negated=1,
                       persons=['p-aaaaaaaaaa'])
        _insert_claim(self.conn, 'c-bbbbbbbbbb', 's-2222222222', 'divorce',
                       'divorced Spouse', date_edtf='1870',
                       persons=['p-aaaaaaaaaa', 'p-bbbbbbbbbb'],
                       roles={'p-aaaaaaaaaa': 'spouse', 'p-bbbbbbbbbb': 'spouse'})
        self.conn.commit()

        result = xref.run_xref(self.archive_root)
        pairs = result['groups'][0]['pairs']
        self.assertEqual(pairs[0]['kind'], 'contradicts')

    def test_serial_marriage_claim_still_compares_against_single_partner_claim(self) -> None:
        # spouse_parties' serial case (SPEC §8.3): one claim's roles: spouse:
        # names 3+ people, recording successive marriages on one record (e.g.
        # an obituary: "survived by his wife Mary, predeceased by his first
        # wife Jane"). Bucketing that claim by the WHOLE remaining party set
        # ({Jane, Mary}) instead of once per individual partner reintroduces
        # #63's exact bug one level up: a plain marriage certificate naming
        # just {Test Person, Mary} keys its own bucket by {Mary} alone, so
        # the two records of the Test Person/Mary marriage would never land
        # in the same bucket and the contradiction/corroboration check would
        # silently miss them - "no candidates" meaning "couldn't tell", not
        # "nothing to find".
        self._seed_persons_sources()
        self.conn.execute("INSERT INTO persons(id, name, living, tier, path) VALUES "
                           "('p-jjjjjjjjjj','Jane','false','curated','j.md')")
        self.conn.execute("INSERT INTO persons(id, name, living, tier, path) VALUES "
                           "('p-mmmmmmmmmm','Mary','false','curated','m.md')")
        self.conn.execute("INSERT INTO sources(id, title, path) VALUES "
                           "('s-3333333333','Obituary','o.md')")
        _insert_claim(
            self.conn, 'c-aaaaaaaaaa', 's-3333333333', 'marriage',
            'survived by wife Mary, predeceased by first wife Jane',
            persons=['p-aaaaaaaaaa', 'p-jjjjjjjjjj', 'p-mmmmmmmmmm'],
            roles={'p-aaaaaaaaaa': 'spouse', 'p-jjjjjjjjjj': 'spouse', 'p-mmmmmmmmmm': 'spouse'},
        )
        _insert_claim(
            self.conn, 'c-bbbbbbbbbb', 's-2222222222', 'marriage',
            'married Mary in Ohio', date_edtf='1849',
            persons=['p-aaaaaaaaaa', 'p-mmmmmmmmmm'],
            roles={'p-aaaaaaaaaa': 'spouse', 'p-mmmmmmmmmm': 'spouse'},
        )
        self.conn.commit()

        result = xref.run_xref(self.archive_root)
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(result['unscoped'], [])
        self.assertEqual(
            sorted(g['person_name'] for g in result['groups']),
            ['Mary', 'Test Person'],
        )
        for group in result['groups']:
            self.assertEqual(
                [(p['claim_a']['id'], p['claim_b']['id']) for p in group['pairs']],
                [('c-aaaaaaaaaa', 'c-bbbbbbbbbb')],
            )

    def test_unscoped_persons_list_dedupes_a_person_named_twice(self) -> None:
        # `_lib.spouse_parties`'s own docstring: a claim can name the same
        # person twice - `persons: [P-a, "[[Alice Smith]]"]` is one man
        # written two ways - and `claim_persons` stores a row per entry with
        # no UNIQUE constraint to stop it. The `unscoped` list's `persons`
        # display must not repeat that person's name just because their row
        # appears twice.
        self._seed_persons_sources()
        self.conn.execute("INSERT INTO persons(id, name, living, tier, path) VALUES "
                           "('p-bbbbbbbbbb','Bride','false','curated','y.md')")
        self.conn.execute("INSERT INTO persons(id, name, living, tier, path) VALUES "
                           "('p-cccccccccc','Father','false','curated','z.md')")
        self.conn.execute("INSERT INTO sources(id, title, path) VALUES "
                           "('s-3333333333','Certificate','c.md')")
        # Roles-less (ambiguous -> unscoped), with the groom named twice -
        # once by id, once via an alias that resolved to the same person.
        _insert_claim(
            self.conn, 'c-aaaaaaaaaa', 's-3333333333', 'marriage',
            'married, certificate names the groom twice', date_edtf='1880',
            persons=['p-aaaaaaaaaa', 'p-aaaaaaaaaa', 'p-bbbbbbbbbb', 'p-cccccccccc'],
        )
        self.conn.commit()

        result = xref.run_xref(self.archive_root)
        self.assertEqual(len(result['unscoped']), 1)
        self.assertEqual(
            result['unscoped'][0]['persons'],
            ['Test Person', 'Bride', 'Father'],
        )

    def test_cmd_xref_prints_separate_sections_for_couple_and_vital_unscoped_claims(
            self) -> None:
        # #172: the CLI's "could not be scoped for comparison" section used
        # to name only marriage/divorce claims. With a roles-less certificate
        # AND a zero-role-signal death claim both unscoped in the same run,
        # the printed output must call out both kinds - each with its own
        # count and its own repair wording, not one sentence stretched to
        # cover both.
        self._seed_persons_sources()
        self.conn.execute("INSERT INTO persons(id, name, living, tier, path) VALUES "
                           "('p-bbbbbbbbbb','Bride','false','curated','y.md')")
        self.conn.execute("INSERT INTO persons(id, name, living, tier, path) VALUES "
                           "('p-cccccccccc','Kin','false','curated','z.md')")
        self.conn.execute("INSERT INTO persons(id, name, living, tier, path) VALUES "
                           "('p-dddddddddd','Bride Father','false','curated','w.md')")
        self.conn.execute("INSERT INTO sources(id, title, path) VALUES "
                           "('s-3333333333','Certificate','c.md')")
        # Three people, no roles: map at all - spouse_parties cannot tell the
        # couple from the third person, so this stays ambiguous (a plain
        # two-person, no-roles claim would resolve fine and never reach
        # `unscoped` at all).
        _insert_claim(
            self.conn, 'c-aaaaaaaaaa', 's-3333333333', 'marriage',
            'married, certificate names three people, no roles', date_edtf='1880',
            persons=['p-aaaaaaaaaa', 'p-bbbbbbbbbb', 'p-dddddddddd'],
        )
        _insert_claim(
            self.conn, 'c-bbbbbbbbbb', 's-1111111111', 'death',
            'died 1940, no roles noted', date_edtf='1940',
            persons=['p-aaaaaaaaaa', 'p-cccccccccc'],
        )
        self.conn.commit()
        (self.archive_root / 'fha.yaml').write_text('roots: {}\n', encoding='utf-8')
        write_path_manifest(index_manifest_path(self.archive_root),
                             record_path_manifest(self.archive_root))

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            exit_code = xref._cmd_xref(argparse.Namespace(root=str(self.archive_root)))
        output = buf.getvalue()

        self.assertEqual(exit_code, xref.EXIT_CLEAN)
        self.assertIn('1 marriage/divorce claim(s) could not be scoped for comparison', output)
        self.assertIn('1 birth/death/baptism/burial claim(s) could not be scoped for comparison',
                       output)
        self.assertIn('which two of them were the couple', output)
        self.assertIn('which of them died', output)


class RecurringTypeCorroborationTests(unittest.TestCase):
    """#245: for a type a person has many of (residence, occupation, event,
    ...), "same person, same type, dates overlap" is not evidence two claims
    record the same fact - and an undated claim overlaps everything. One
    undated interview anecdote about Thomas Hartley was offered as
    corroborating every other event on file for him. A corroboration
    candidate for these types now needs a shared place or a close date;
    `event`/`note` never get one."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.archive_root = Path(self._tmp.name)
        self.conn = _make_index(self.archive_root)
        self.conn.execute("INSERT INTO persons(id, name, living, tier, path) VALUES "
                          "('p-aaaaaaaaaa','Thomas Hartley','false','curated','x.md')")
        self.conn.execute("INSERT INTO sources(id, title, path) VALUES "
                          "('s-1111111111','Interview with Ruth Hartley','a.md')")
        self.conn.execute("INSERT INTO sources(id, title, path) VALUES "
                          "('s-2222222222','Riverton city directory','b.md')")

    def tearDown(self) -> None:
        self.conn.close()
        self._tmp.cleanup()

    def _pairs(self, a: dict, b: dict) -> list[dict]:
        _insert_claim(self.conn, 'c-aaaaaaaaaa', 's-1111111111', persons=['p-aaaaaaaaaa'], **a)
        _insert_claim(self.conn, 'c-bbbbbbbbbb', 's-2222222222', persons=['p-aaaaaaaaaa'], **b)
        self.conn.commit()
        result = xref.run_xref(self.archive_root)
        self.assertEqual(result['status'], 'ok')
        return [pair for group in result['groups'] for pair in group['pairs']]

    def test_two_undated_events_are_not_paired(self) -> None:
        pairs = self._pairs(
            dict(ctype='event', value='courted his wife by taking the weekend train'),
            dict(ctype='event', value='took out a mortgage on the farm'),
        )
        self.assertEqual(pairs, [])

    def test_undated_event_and_dated_event_are_not_paired(self) -> None:
        pairs = self._pairs(
            dict(ctype='event', value='courted his wife by taking the weekend train'),
            dict(ctype='event', value='bought a steamer ticket', date_edtf='1939'),
        )
        self.assertEqual(pairs, [])

    def test_events_with_matching_dates_are_still_not_paired(self) -> None:
        # The type says nothing about what an event is: a 1915 mortgage and
        # a 1915 lodge election share a date, not a fact.
        pairs = self._pairs(
            dict(ctype='event', value='took out a mortgage', date_edtf='1915-04-02'),
            dict(ctype='event', value='elected lodge treasurer', date_edtf='1915-04-02'),
        )
        self.assertEqual(pairs, [])

    def test_two_undated_notes_are_not_paired(self) -> None:
        pairs = self._pairs(
            dict(ctype='note', value='was said to be a fine fiddler'),
            dict(ctype='note', value='never learned to drive'),
        )
        self.assertEqual(pairs, [])

    def test_undated_residence_and_dated_residence_elsewhere_not_paired(self) -> None:
        pairs = self._pairs(
            dict(ctype='residence', value='lived in Oakdale', place_text='Oakdale'),
            dict(ctype='residence', value='lived in Riverton', date_edtf='1910',
                 place_text='Riverton'),
        )
        self.assertEqual(pairs, [])

    def test_undated_residence_without_place_not_paired(self) -> None:
        pairs = self._pairs(
            dict(ctype='residence', value='lived on a farm'),
            dict(ctype='residence', value='lived in Riverton', date_edtf='1910',
                 place_text='Riverton'),
        )
        self.assertEqual(pairs, [])

    def test_residences_in_same_town_and_year_corroborate(self) -> None:
        pairs = self._pairs(
            dict(ctype='residence', value='lived in Riverton', date_edtf='1910',
                 place_text='Riverton, Kansas'),
            dict(ctype='residence', value='listed at 14 Elm St', date_edtf='1910',
                 place_text='riverton,  Kansas'),
        )
        self.assertEqual([p['kind'] for p in pairs], ['corroborates'])

    def test_residences_in_different_registered_towns_same_year_not_paired(self) -> None:
        # Two registered places are a decision someone made: different ids
        # veto, even when the year matches.
        pairs = self._pairs(
            dict(ctype='residence', value='lived in Riverton', date_edtf='1910',
                 place_id='l-aaaaaaaaaa', place_text='Riverton'),
            dict(ctype='residence', value='lived in Oakdale', date_edtf='1910',
                 place_id='l-bbbbbbbbbb', place_text='Oakdale'),
        )
        self.assertEqual(pairs, [])

    def test_town_and_its_county_registered_separately_not_paired(self) -> None:
        # Owner-reversible decision (#247 review): a town id and its county
        # id are two different places to this test.
        pairs = self._pairs(
            dict(ctype='residence', value='lived in Riverton', date_edtf='1880',
                 place_id='l-aaaaaaaaaa'),
            dict(ctype='residence', value='lived in Hamilton County', date_edtf='1880',
                 place_id='l-cccccccccc'),
        )
        self.assertEqual(pairs, [])

    def test_census_same_year_with_place_worded_differently_corroborates(self) -> None:
        # place_text is as each source wrote it: one town, two wordings.
        # Two copies of one 1880 census entry must still be offered.
        pairs = self._pairs(
            dict(ctype='census', value='Thomas, farmer, in household', date_edtf='1880',
                 place_text='Riverton, Ohio'),
            dict(ctype='census', value='Thomas, head', date_edtf='1880-06-01',
                 place_text='Riverton, Hamilton Co., Ohio'),
        )
        self.assertEqual([p['kind'] for p in pairs], ['corroborates'])

    def test_registered_place_vs_text_only_wording_falls_through_to_dates(self) -> None:
        pairs = self._pairs(
            dict(ctype='residence', value='lived in Fairview', date_edtf='1880-06~',
                 place_id='l-aaaaaaaaaa', place_text='Fairview City, Breton, Kansas'),
            dict(ctype='residence', value='lived in Fairview', date_edtf='1880',
                 place_text='Fairview, Breton County, Kansas'),
        )
        self.assertEqual([p['kind'] for p in pairs], ['corroborates'])

    def test_place_worded_differently_does_not_admit_an_undated_claim(self) -> None:
        pairs = self._pairs(
            dict(ctype='census', value='Thomas, farmer', place_text='Riverton, Ohio'),
            dict(ctype='census', value='Thomas, head', date_edtf='1880',
                 place_text='Riverton, Hamilton Co., Ohio'),
        )
        self.assertEqual(pairs, [])

    def test_open_ended_residence_not_paired_with_residence_elsewhere(self) -> None:
        # "lived in Riverton from 1906 on" used to link to every later
        # residence claim for the person.
        pairs = self._pairs(
            dict(ctype='residence', value='lived in Riverton from 1906 on',
                 date_edtf='[1906..]', place_text='Riverton'),
            dict(ctype='residence', value='lived in Oakdale', date_edtf='1931',
                 place_text='Oakdale'),
        )
        self.assertEqual(pairs, [])

    def test_open_ended_residence_without_place_not_paired_on_dates_alone(self) -> None:
        pairs = self._pairs(
            dict(ctype='residence', value='lived in the county from 1906 on',
                 date_edtf='[1906..]'),
            dict(ctype='residence', value='lived on a farm', date_edtf='1931'),
        )
        self.assertEqual(pairs, [])

    def test_open_ended_residence_in_the_same_town_corroborates(self) -> None:
        pairs = self._pairs(
            dict(ctype='residence', value='lived in Riverton from 1906 on',
                 date_edtf='[1906..]', place_id='l-aaaaaaaaaa', place_text='Riverton'),
            dict(ctype='residence', value='Riverton directory listing', date_edtf='1931',
                 place_id='l-aaaaaaaaaa', place_text='Riverton, Breton County'),
        )
        self.assertEqual([p['kind'] for p in pairs], ['corroborates'])

    def test_occupations_with_close_dates_and_no_place_corroborate(self) -> None:
        pairs = self._pairs(
            dict(ctype='occupation', value='blacksmith', date_edtf='1880~'),
            dict(ctype='occupation', value='smith', date_edtf='1880-06-01'),
        )
        self.assertEqual([p['kind'] for p in pairs], ['corroborates'])

    def test_occupation_dated_only_to_a_decade_not_paired_on_dates(self) -> None:
        pairs = self._pairs(
            dict(ctype='occupation', value='blacksmith', date_edtf='188X'),
            dict(ctype='occupation', value='farmer', date_edtf='1884'),
        )
        self.assertEqual(pairs, [])

    def test_undated_negated_residence_still_contradicts_same_place(self) -> None:
        # Contradiction detection is untouched by #245.
        pairs = self._pairs(
            dict(ctype='residence', value='never lived in Riverton', negated=1,
                 place_text='Riverton'),
            dict(ctype='residence', value='lived in Riverton', date_edtf='1910',
                 place_text='Riverton'),
        )
        self.assertEqual([p['kind'] for p in pairs], ['contradicts'])

    def test_undated_vital_claims_still_corroborate(self) -> None:
        # Vital types are one fact per person: overlap is still enough.
        pairs = self._pairs(
            dict(ctype='death', value='died at home'),
            dict(ctype='death', value='died 1944', date_edtf='1944'),
        )
        self.assertEqual([p['kind'] for p in pairs], ['corroborates'])

    def test_undated_divorce_from_the_same_spouse_still_corroborates(self) -> None:
        # Divorce is bucketed by couple, so like a vital type it names one
        # fact: overlap is still enough.
        self.conn.execute("INSERT INTO persons(id, name, living, tier, path) VALUES "
                          "('p-bbbbbbbbbb','Ruth Hartley','false','curated','y.md')")
        both = ['p-aaaaaaaaaa', 'p-bbbbbbbbbb']
        roles = {'p-aaaaaaaaaa': 'spouse', 'p-bbbbbbbbbb': 'spouse'}
        _insert_claim(self.conn, 'c-aaaaaaaaaa', 's-1111111111', 'divorce',
                      'they divorced', persons=both, roles=roles)
        _insert_claim(self.conn, 'c-bbbbbbbbbb', 's-2222222222', 'divorce',
                      'divorce decree', date_edtf='1922', persons=both, roles=roles)
        self.conn.commit()
        result = xref.run_xref(self.archive_root)
        kinds = {p['kind'] for g in result['groups'] for p in g['pairs']}
        self.assertEqual(kinds, {'corroborates'})

    def test_two_notes_with_the_same_date_are_not_paired(self) -> None:
        pairs = self._pairs(
            dict(ctype='note', value='family moved the piano', date_edtf='1912-05-01'),
            dict(ctype='note', value='first telephone in the house', date_edtf='1912-05-01'),
        )
        self.assertEqual(pairs, [])

    def test_identical_wide_service_range_corroborates(self) -> None:
        # A pension file and a regimental roster both give 1861/1865: the
        # same span, however wide, is agreement.
        pairs = self._pairs(
            dict(ctype='military', value='private, Co. B, 12th Ohio Infantry',
                 date_edtf='1861/1865'),
            dict(ctype='military', value='served in Co. B, 12th Ohio',
                 date_edtf='1861/1865'),
        )
        self.assertEqual([p['kind'] for p in pairs], ['corroborates'])

    def test_overlapping_but_different_wide_ranges_not_paired(self) -> None:
        pairs = self._pairs(
            dict(ctype='occupation', value='teacher', date_edtf='1978/2012'),
            dict(ctype='occupation', value='school board clerk', date_edtf='1990/1999'),
        )
        self.assertEqual(pairs, [])

    def test_identical_open_ended_ranges_not_paired_on_dates(self) -> None:
        pairs = self._pairs(
            dict(ctype='occupation', value='farmer', date_edtf='[1906..]'),
            dict(ctype='occupation', value='kept bees', date_edtf='[1906..]'),
        )
        self.assertEqual(pairs, [])

    def test_undated_negated_event_does_not_contradict_unrelated_event(self) -> None:
        # "He never went to sea" is not in conflict with a mortgage.
        pairs = self._pairs(
            dict(ctype='event', value='never went to sea', negated=1),
            dict(ctype='event', value='took out a mortgage', date_edtf='1915'),
        )
        self.assertEqual(pairs, [])

    def test_negated_note_on_the_same_date_does_not_contradict(self) -> None:
        pairs = self._pairs(
            dict(ctype='note', value='did not attend the reunion', negated=1,
                 date_edtf='1931-07-04'),
            dict(ctype='note', value='brought the photographs', date_edtf='1931-07-04'),
        )
        self.assertEqual(pairs, [])

    def test_undated_negated_occupation_is_weighed_against_every_occupation(self) -> None:
        # Decided in the #247 review: a researched absence of a recurring
        # type is offered against every positive claim of that type (only
        # event/note are exempt) - the human reads the values.
        pairs = self._pairs(
            dict(ctype='occupation', value='was never a farmer', negated=1),
            dict(ctype='occupation', value='blacksmith', date_edtf='1900'),
        )
        self.assertEqual([p['kind'] for p in pairs], ['contradicts'])

    def test_negated_occupation_same_year_still_contradicts(self) -> None:
        pairs = self._pairs(
            dict(ctype='occupation', value='was not a farmer that year', negated=1,
                 date_edtf='1900'),
            dict(ctype='occupation', value='farmer', date_edtf='1900'),
        )
        self.assertEqual([p['kind'] for p in pairs], ['contradicts'])

    # -- #247 delta review: researched absences (C1) ------------------------

    def test_undated_negated_farmer_contradicts_dated_farmer(self) -> None:
        pairs = self._pairs(
            dict(ctype='occupation', value='was never a farmer', negated=1),
            dict(ctype='occupation', value='farmer', date_edtf='1900'),
        )
        self.assertEqual([p['kind'] for p in pairs], ['contradicts'])

    def test_no_service_found_contradicts_a_service_record(self) -> None:
        pairs = self._pairs(
            dict(ctype='military', negated=1,
                 value='did not serve; no record in roster or pension index'),
            dict(ctype='military', value='private, Co. B', date_edtf='1861/1865'),
        )
        self.assertEqual([p['kind'] for p in pairs], ['contradicts'])

    def test_never_lived_in_registered_place_contradicts_text_residence(self) -> None:
        pairs = self._pairs(
            dict(ctype='residence', value='never lived in Riverton', negated=1,
                 place_id='l-aaaaaaaaaa'),
            dict(ctype='residence', value='lived in Riverton', date_edtf='1910',
                 place_text='Riverton'),
        )
        self.assertEqual([p['kind'] for p in pairs], ['contradicts'])

    def test_never_lived_in_town_contradicts_fuller_wording_of_that_town(self) -> None:
        pairs = self._pairs(
            dict(ctype='residence', value='never lived in Riverton', negated=1,
                 place_text='Riverton'),
            dict(ctype='residence', value='lived in Riverton', date_edtf='1910',
                 place_text='Riverton, Hamilton Co., Ohio'),
        )
        self.assertEqual([p['kind'] for p in pairs], ['contradicts'])

    def test_never_emigrated_contradicts_an_arrival(self) -> None:
        pairs = self._pairs(
            dict(ctype='immigration', value='never left the old country', negated=1),
            dict(ctype='immigration', value='arrived New York', date_edtf='1880'),
        )
        self.assertEqual([p['kind'] for p in pairs], ['contradicts'])

    def test_not_found_in_census_contradicts_census_entry_same_year(self) -> None:
        pairs = self._pairs(
            dict(ctype='census', value='not found in 1880 census', negated=1,
                 date_edtf='1880'),
            dict(ctype='census', value='Thomas, head', date_edtf='1880',
                 place_text='Riverton'),
        )
        self.assertEqual([p['kind'] for p in pairs], ['contradicts'])

    def test_negated_residence_in_a_different_unregistered_town_not_paired(self) -> None:
        pairs = self._pairs(
            dict(ctype='residence', value='never lived in Riverton', negated=1,
                 place_text='Riverton, Ohio'),
            dict(ctype='residence', value='lived in Oakdale', date_edtf='1910',
                 place_text='Oakdale, Ohio'),
        )
        self.assertEqual(pairs, [])

    # -- #247 delta review: different unregistered towns (A1) ---------------

    def test_unregistered_riverton_and_oakdale_same_year_not_paired(self) -> None:
        pairs = self._pairs(
            dict(ctype='residence', value='lived in Riverton', date_edtf='1880',
                 place_text='Riverton'),
            dict(ctype='residence', value='lived in Oakdale', date_edtf='1880-06',
                 place_text='Oakdale'),
        )
        self.assertEqual(pairs, [])

    def test_about_1880_riverton_and_1881_oakdale_same_state_not_paired(self) -> None:
        pairs = self._pairs(
            dict(ctype='residence', value='family lived in Riverton', date_edtf='1880~',
                 place_text='Riverton, Ohio'),
            dict(ctype='residence', value='listed at Main St', date_edtf='1881',
                 place_text='Oakdale, Ohio'),
        )
        self.assertEqual(pairs, [])

    def test_census_enumerated_twice_in_two_towns_not_paired(self) -> None:
        pairs = self._pairs(
            dict(ctype='census', value='boarder at the works', date_edtf='1900-06-02',
                 place_text='Oakdale, Hamilton, Ohio'),
            dict(ctype='census', value='son, at home', date_edtf='1900-06-15',
                 place_text='Riverton, Hamilton, Ohio'),
        )
        self.assertEqual(pairs, [])

    def test_farmer_in_riverton_and_blacksmith_in_oakdale_not_paired(self) -> None:
        pairs = self._pairs(
            dict(ctype='occupation', value='farmer', date_edtf='1880',
                 place_text='Riverton'),
            dict(ctype='occupation', value='blacksmith', date_edtf='1880',
                 place_text='Oakdale'),
        )
        self.assertEqual(pairs, [])

    # -- #247 round-3 review: one town spelled two ways, end to end --------

    def test_census_with_state_abbreviated_corroborates(self) -> None:
        pairs = self._pairs(
            dict(ctype='census', value='Thomas, farmer', date_edtf='1880',
                 place_text='Riverton, Ohio'),
            dict(ctype='census', value='Thomas, head', date_edtf='1880-06-01',
                 place_text='Riverton, Hamilton, OH'),
        )
        self.assertEqual([p['kind'] for p in pairs], ['corroborates'])

    def test_residence_with_and_without_accents_corroborates(self) -> None:
        pairs = self._pairs(
            dict(ctype='residence', value='born and raised there', date_edtf='1880',
                 place_text='Suwałki'),
            dict(ctype='residence', value='last residence', date_edtf='1880~',
                 place_text='Suwalki, Russia'),
        )
        self.assertEqual([p['kind'] for p in pairs], ['corroborates'])

    def test_census_indexed_with_a_misspelled_town_corroborates(self) -> None:
        pairs = self._pairs(
            dict(ctype='census', value='Thomas, head', date_edtf='1900',
                 place_text='Riverton, Ohio'),
            dict(ctype='census', value='Thos., head', date_edtf='1900',
                 place_text='Rivertown, Ohio'),
        )
        self.assertEqual([p['kind'] for p in pairs], ['corroborates'])

    def test_multi_word_town_inside_a_longer_phrase_corroborates(self) -> None:
        # Codex on #247: "farm outside New York" vs "New York" was vetoed -
        # the whole-word test only looked at single words.
        self.assertNotEqual(xref._compare_place_texts('farm outside New York', 'New York'), 'differ')
        self.assertNotEqual(xref._compare_place_texts('New York', 'farm outside New York'), 'differ')
        pairs = self._pairs(
            dict(ctype='residence', value='lived on a farm', date_edtf='1900',
                 place_text='farm outside New York'),
            dict(ctype='residence', value='lived in New York', date_edtf='1900',
                 place_text='New York'),
        )
        self.assertEqual([p['kind'] for p in pairs], ['corroborates'])

    def test_st_and_saint_spellings_corroborate(self) -> None:
        pairs = self._pairs(
            dict(ctype='residence', value='lived in St. Louis', date_edtf='1910',
                 place_text='St. Louis, Missouri'),
            dict(ctype='residence', value='lived in Saint Louis', date_edtf='1910',
                 place_text='Saint Louis, Missouri'),
        )
        self.assertEqual([p['kind'] for p in pairs], ['corroborates'])

    def test_never_lived_in_abbreviated_town_still_contradicts(self) -> None:
        pairs = self._pairs(
            dict(ctype='residence', value='never lived in Riverton', negated=1,
                 place_text='Riverton, OH'),
            dict(ctype='residence', value='lived in Riverton', date_edtf='1910',
                 place_text='Riverton, Ohio'),
        )
        self.assertEqual([p['kind'] for p in pairs], ['contradicts'])

    def test_riverton_and_riverside_same_year_not_paired(self) -> None:
        pairs = self._pairs(
            dict(ctype='residence', value='lived in Riverton', date_edtf='1910',
                 place_text='Riverton, Ohio'),
            dict(ctype='residence', value='lived in Riverside', date_edtf='1910',
                 place_text='Riverside, Ohio'),
        )
        self.assertEqual(pairs, [])

    def test_state_only_place_gives_no_signal_and_dates_decide(self) -> None:
        pairs = self._pairs(
            dict(ctype='residence', value='lived in Riverton', date_edtf='1880',
                 place_text='Riverton, Ohio'),
            dict(ctype='residence', value='lived in Ohio', date_edtf='1880',
                 place_text='Ohio'),
        )
        self.assertEqual([p['kind'] for p in pairs], ['corroborates'])


class ComparePlaceTextsTests(unittest.TestCase):
    """#247 delta review: as-written place texts of one town must not read
    as two places, and two towns must not read as one. 'same' and
    'no-signal' never admit a pair by themselves; only 'differ' acts (a
    veto)."""

    CASES = [
        ('Riverton, Ohio', 'Riverton, Hamilton Co., Ohio', 'same'),
        ('Riverton City, Hamilton, Ohio', 'Riverton, Ohio', 'same'),
        ('Riverton, Ohio', 'Riverton Ohio', 'same'),
        ('Riverton, Ohio', 'Ohio', 'no-signal'),
        ('Riverton, Hamilton, Ohio, USA', 'Riverton, Hamilton County, Ohio, United States', 'same'),
        ('Fairview City, Breton, Kansas', 'Fairview, Breton County, Kansas', 'same'),
        ('Fairview, Breton County, Kansas', 'Fairview, Kansas', 'same'),
        ('Fairview', 'Fairview, Breton County, Kansas', 'same'),
        ('Riverton', 'Oakdale', 'differ'),
        ('Riverton, Ohio', 'Oakdale, Ohio', 'differ'),
        ('Riverton, Hamilton, Ohio', 'Oakdale, Hamilton, Ohio', 'differ'),
        # Declined in the #247 round-3 review: same-name towns in two
        # states, and York / New York, fall through to the date test as on
        # master rather than being vetoed.
        ('Springfield, Ohio', 'Springfield, Illinois', 'no-signal'),
        ('Ohio', 'Oakdale, Ohio', 'no-signal'),
        ('York', 'New York', 'no-signal'),
        ('Hamilton, Ohio', 'Riverton, Hamilton Co., Ohio', 'no-signal'),
    ]

    def test_verdict_table(self) -> None:
        for a, b, want in self.CASES:
            with self.subTest(a=a, b=b):
                self.assertEqual(xref._compare_place_texts(a, b), want)
                self.assertEqual(xref._compare_place_texts(b, a), want)

    # #247 round-3 review: one town written another way must never be
    # vetoed as "two places" - accents, state abbreviations, St./Mt./Ft.,
    # index misspellings, a farm described as near the town, a county in
    # brackets. All must come back as anything but 'differ'.
    SAME_TOWN_WRITTEN_ANOTHER_WAY = [
        ('Suwałki', 'Suwalki'),
        ('Suwałki', 'Suwalki, Russia'),
        ('Łódź, Poland', 'Lodz, Poland'),
        ('München, Bayern', 'Munchen, Bayern'),
        ('Muenchen', 'München'),
        ('Riverton, Ohio', 'Riverton, OH'),
        ('Riverton, Hamilton, Ohio, USA', 'Riverton, Hamilton Co., OH'),
        ('Riverton, Ohio', 'Riverton, Hamilton, OH'),
        ('Topeka, Kansas', 'Topeka, Kan.'),
        ('Topeka, Kansas', 'Topeka, KS'),
        ('St. Louis, Missouri', 'Saint Louis, Missouri'),
        ('Mt. Vernon, Ohio', 'Mount Vernon, Ohio'),
        ('Ft. Wayne, Indiana', 'Fort Wayne, Indiana'),
        ('Riverton', 'Riverton Township'),
        ('Riverton Twp., Hamilton Co., Ohio', 'Riverton, Ohio'),
        ('Riverton, Ohio', 'Rivertown, Ohio'),
        ('Riverton, Hamilton, Ohio', 'Riverten, Hamilton, Ohio'),
        ('farm outside Riverton', 'Riverton, Hamilton, Ohio'),
        ('the Hartley farm near Riverton, Ohio', 'Riverton, Ohio'),
        ('14 Elm St, Riverton, Ohio', 'Riverton, Ohio'),
        ('14 Elm St., Riverton', '14 Elm Street, Riverton'),
        ('Warsaw, Poland', 'Warszawa, Poland'),
        ('Riverton, Ohio', 'Riverton (Hamilton County), Ohio'),
        ('Riverton; Ohio', 'Riverton, Ohio'),
    ]

    # Different towns whose names merely look alike stay apart.
    DIFFERENT_TOWNS = [
        ('Riverton', 'Oakdale'),
        ('Riverton, Ohio', 'Oakdale, Ohio'),
        ('Riverton, Hamilton, Ohio', 'Oakdale, Hamilton, Ohio'),
        ('Riverton', 'Riverside'),
        ('Riverton, Ohio', 'Riverside, Ohio'),
        ('Fairview', 'Fairfield'),
        ('Newton', 'Newport'),
    ]

    def test_same_town_written_another_way_is_never_differ(self) -> None:
        for a, b in self.SAME_TOWN_WRITTEN_ANOTHER_WAY:
            with self.subTest(a=a, b=b):
                self.assertNotEqual(xref._compare_place_texts(a, b), 'differ')
                self.assertNotEqual(xref._compare_place_texts(b, a), 'differ')

    def test_different_towns_that_look_alike_still_differ(self) -> None:
        for a, b in self.DIFFERENT_TOWNS:
            with self.subTest(a=a, b=b):
                self.assertEqual(xref._compare_place_texts(a, b), 'differ')
                self.assertEqual(xref._compare_place_texts(b, a), 'differ')

    def test_empty_side_gives_no_signal(self) -> None:
        self.assertEqual(xref._compare_place_texts('', 'Riverton'), 'no-signal')
        self.assertEqual(xref._compare_place_texts(None, 'Riverton'), 'no-signal')
        self.assertEqual(xref._compare_place_texts('County', 'Riverton'), 'no-signal')


_HARTLEYS = ('Thomas Hartley', 'Margaret Cole', 'Calvin Hartley', 'Frances Hartley', 'Rose Hartley')


def _made_up_families(conn, families: int) -> None:
    """Families of five, each with eight records of their own and no two alike:
    every type of claim, parts written and left out, negations, undated claims,
    places worded and registered, links already made and one record in two
    copies. Family number n is the same however many there are."""
    conn.executemany('INSERT INTO places(id, name, hierarchy, within) VALUES (?,?,?,?)', [
        ('l-1111111111', 'Fairview', 'Fairview, Breton County, Kansas, USA', 'l-2222222222'),
        ('l-2222222222', 'Breton County', 'Breton County, Kansas, USA', None),
        ('l-3333333333', 'Easton', 'Easton, New York, USA', None)])
    for n in range(families):
        rng = random.Random(f'family {n}')
        people = [f'p-{n:06d}000{i}' for i in range(5)]
        father, mother, *children = people
        for pid, name in zip(people, _HARTLEYS):
            conn.execute("INSERT INTO persons(id, name, path) VALUES (?,?,'x.md')", (pid, name))
        for s in range(8):
            sid = f's-{n:06d}000{s}'
            conn.execute("INSERT INTO sources(id, title, path) VALUES (?,?,'a.md')", (sid, f'Record {s}'))
            for c in range(6):
                child = rng.choice(children)
                ctype, named, roles = rng.choice([
                    ('birth', [child, father, mother], {child: 'child', father: 'parent', mother: 'parent'}),
                    ('birth', [child], {}),
                    ('death', [father, mother], {father: 'deceased', mother: 'informant'}),
                    ('death', [mother, child], {}),                      # does not say who died
                    ('marriage', [father, mother], {father: 'spouse', mother: 'spouse'}),
                    ('marriage', [father, mother, child], {}),           # does not say who married
                    ('marriage', [rng.choice([father, mother])], {}),    # one person: held against all
                    ('divorce', [mother, father], {}),
                    ('relationship', [child, father, mother], {child: 'child', father: 'parent', mother: 'parent'}),
                    ('relationship', children, dict.fromkeys(children, 'sibling')),
                    ('census', people, {father: 'head'}),
                    ('residence', [father, mother], {}),
                    ('occupation', [father], {}),
                    ('event', [father, child], {}),
                ])
                place_id, place_text = rng.choice([
                    (None, None), ('l-1111111111', None), ('l-2222222222', None), ('l-3333333333', 'Easton'),
                    (None, 'Fairview, Kans.'), (None, 'Easton, New York'), (None, 'Kansas')])
                rng.shuffle(named)
                _insert_claim(conn, f'c-{n:06d}{s}00{c}', sid, ctype,
                              rng.choice(['as written', 'born in Ohio', 'married in Kansas']),
                              date_edtf=rng.choice([None, '1880', '1880~', '1881', '1890', '188X']),
                              place_id=place_id, place_text=place_text, persons=named, roles=roles,
                              negated=int(rng.random() < .15),
                              status=rng.choice(['accepted'] * 5 + ['suggested', 'rejected']),
                              reviewed=rng.choice([None, '2024-01-01']))
        conn.execute('INSERT INTO claim_links(claim_id, rel, target_id) VALUES (?,?,?)',
                     (f'c-{n:06d}0000', 'corroborates', f'c-{n:06d}1000'))
    conn.execute("INSERT INTO source_copies(source_id, copy_of) VALUES ('s-0000000002', 's-0000000003')")
    conn.commit()


class AroundTests(unittest.TestCase):
    """`fha xref --around ID`: the whole list's own pairs, only those around one record."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / 'fha.yaml').write_text('roots: {}\n', encoding='utf-8')

    def _families(self, count: int, root: Path | None = None) -> sqlite3.Connection:
        conn = _make_index(root or self.root)
        self.addCleanup(conn.close)
        _made_up_families(conn, count)
        write_path_manifest(index_manifest_path(self.root), record_path_manifest(self.root))
        return conn

    def _cli(self, *args: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = xref._standalone_main([*args, '--root', str(self.root)])
        return code, out.getvalue(), err.getvalue()

    def _check_every_record(self, conn) -> dict[str, int]:
        """`--around` each source, claim and person is the whole list cut down.
        Returns how many pairs of each kind the whole list has."""
        whole = xref.run_xref(self.root)
        pairs = [(g['person_id'], g['person_name'], p) for g in whole['groups'] for p in g['pairs']]
        named: dict[str, set[str]] = {}
        for cid, pid in conn.execute('SELECT claim_id, person_id FROM claim_persons'):
            named.setdefault(cid, set()).add(pid)
        rank = {'contradicts': 0, 'may disagree': 1, 'corroborates': 2}
        asked = [(kind, row[0]) for kind, table in
                 (('source', 'sources'), ('claim', 'claims'), ('person', 'persons'))
                 for row in conn.execute(f'SELECT id FROM {table}')]
        for kind, rid in asked:
            def about(claim, pid=None):
                return {'source': claim['source_id'], 'claim': claim['id'], 'person': pid}[kind] == rid
            expected = [row for row in pairs if about(row[2]['claim_a'], row[0]) or about(row[2]['claim_b'], row[0])]
            expected.sort(key=lambda row: rank[row[2]['kind']])     # keeps the whole list's order within a kind
            unscoped = [item for item in whole['unscoped']
                        if (rid in named[item['claim']['id']] if kind == 'person' else about(item['claim']))]
            got = xref.run_xref(self.root, [rid])
            found = [(g['person_id'], g['person_name'], p) for g in got['groups'] for p in g['pairs']]
            if (found, got['unscoped']) != (expected, unscoped):
                self.fail(f'--around {rid}: {len(found)} pairs, the whole list has {len(expected)}')
        counts = dict.fromkeys(rank, 0)
        for _pid, _name, pair in pairs:
            counts[pair['kind']] += 1
        return counts

    def test_around_is_the_whole_list_cut_down_on_a_made_up_archive(self) -> None:
        conn = self._families(12)
        counts = self._check_every_record(conn)
        self.assertGreater(min(counts.values()), 10, counts)
        self.assertGreater(len(xref.run_xref(self.root)['unscoped']), 10)

    def test_around_is_the_whole_list_cut_down_on_the_example_archive(self) -> None:
        self.root = self.root / 'archive'
        shutil.copytree(ROOT / 'example-archive', self.root)
        with contextlib.redirect_stdout(io.StringIO()):
            build_index(self.root, load_fha_yaml(self.root))
        conn = sqlite3.connect(self.root / '.cache' / 'index.sqlite')
        self.addCleanup(conn.close)
        self._check_every_record(conn)
        # The example's records agree and are linked, so its own list is empty.
        # Each record told a second time, every other date ten years on, gives
        # the real records' people and parts something to be held against.
        conn.create_function('later', 1, lambda date: (
            f'{int(date[:4]) + 10}' if (date or '')[:4].isdigit() and int(date[:4]) % 2 else date))
        conn.executescript("""
            INSERT INTO sources(id, title, path) SELECT 'x' || id, title, path FROM sources;
            INSERT INTO claims(id, source_id, type, subtype, date_edtf, place_id, place_text, value,
                               status, reviewed, negated)
              SELECT 'x' || id, 'x' || source_id, type, subtype, later(date_edtf), place_id, place_text,
                     value, status, reviewed, negated FROM claims;
            INSERT INTO claim_persons SELECT 'x' || claim_id, person_id, position, role FROM claim_persons;
        """)
        counts = self._check_every_record(conn)
        self.assertGreater(counts['contradicts'], 5, counts)
        self.assertGreater(counts['corroborates'], 30, counts)

    def test_a_drafted_fact_is_held_against_the_accepted_ones_when_asked(self) -> None:
        # The Review page asks what other records say about a fact nobody has
        # looked at. The list itself never has such a fact on either side.
        conn = _make_index(self.root)
        self.addCleanup(conn.close)
        conn.execute("INSERT INTO persons(id, name, path) VALUES ('p-1','Thomas Hartley','x.md')")
        for n, (date, status) in enumerate([('1840', 'accepted'), ('1851', 'suggested'),
                                            ('1862', 'suggested'), ('1873', 'suggested')]):
            conn.execute("INSERT INTO sources(id, title, path) VALUES (?,?,'a.md')", (f's-{n}', f'Record {n}'))
            _insert_claim(conn, f'c-{n}', f's-{n}', 'birth', 'born', date_edtf=date, persons=['p-1'],
                          status=status)
        conn.commit()

        def pairs(around, **kw):
            found = xref.run_xref(self.root, around, **kw)
            return [(p['kind'], p['claim_a']['id'], p['claim_b']['id'])
                    for g in found['groups'] for p in g['pairs']]
        self.assertEqual(pairs(['c-1', 'c-2']), [])
        # Two drafts are not a pair, and the draft nobody asked about (c-3) is not read.
        self.assertEqual(pairs(['c-1', 'c-2'], with_drafts=True),
                         [('contradicts', 'c-0', 'c-1'), ('contradicts', 'c-0', 'c-2')])
        self.assertEqual(pairs(['c-0'], with_drafts=True), [])

    def test_the_work_does_not_grow_with_the_archive(self) -> None:
        # Counted in the database's own steps, never in seconds. `claim_links`
        # has no lookup by claim, so it is read whole; with one it is not.
        def steps(root: Path, asked: str) -> int:
            taken = 0

            def step() -> int:
                nonlocal taken
                taken += 1
                return 0

            def opened(*args):
                conn = opener(*args)
                conn.set_progress_handler(step, 1)
                return conn

            with mock.patch.object(xref, 'open_index_db', opened):
                self.assertTrue(xref.run_xref(root, [asked])['groups'])
            return taken

        opener = xref.open_index_db
        roots = {count: self.root / str(count) for count in (10, 80)}
        conns = {count: self._families(count, root) for count, root in roots.items()}
        for asked in ('s-0000000000', 'c-0000000004', 'p-0000000000'):
            with self.subTest(asked=asked):
                small, large = (steps(roots[count], asked) for count in roots)
                self.assertLess(large - small, 10 * 70, 'more than a glance at each of the 70 further links')
        for conn in conns.values():
            conn.execute('CREATE INDEX links_by_claim ON claim_links(claim_id)')
            conn.commit()
        for asked in ('s-0000000000', 'c-0000000004', 'p-0000000000'):
            with self.subTest(asked=asked, links='looked up'):
                self.assertEqual(*(steps(roots[count], asked) for count in roots))

    def test_what_needs_a_decision_is_printed_first(self) -> None:
        self._families(6)
        fathers = [f'p-{n:06d}0000' for n in range(6)]
        code, out, _err = self._cli('--around', *fathers)
        self.assertEqual(code, 0)
        self.assertRegex(out, r'^Found \d+ candidate pair\(s\) across \d+ person\(s\) '
                              r'around the 6 records named:\n\n(\w+ \w+)  \[p-\d+\]\n  contradicts:\n    A: c-')
        kinds = [line.split(' (')[0].strip(' :') for line in out.splitlines()
                 if line.startswith(('  contradicts', '  may disagree', '  corroborates'))]
        self.assertEqual(list(dict.fromkeys(kinds)), ['contradicts', 'may disagree', 'corroborates'])
        self.assertEqual(kinds, sorted(kinds, key=['contradicts', 'may disagree', 'corroborates'].index))

    def test_a_merged_person_or_source_is_followed_to_the_record_that_stays(self) -> None:
        conn = self._families(2)
        conn.executemany("INSERT INTO persons(id, name, status, merged_into, path) VALUES (?,?,'merged',?,'x.md')",
                         [('p-aaaaaaaaaa', 'Tom Hartley', 'p-bbbbbbbbbb'),
                          ('p-bbbbbbbbbb', 'T. Hartley', 'p-0000000000')])
        conn.execute("INSERT INTO aliases VALUES ('s-aaaaaaaaaa', 's-0000000000', 'stem')")
        conn.commit()
        for old, kept in (('P-AAAAAAAAAA', 'p-0000000000'), ('s-aaaaaaaaaa', 's-0000000000')):
            with self.subTest(old=old):
                code, out, _err = self._cli('--around', old)
                said, rest = out.split('\n', 1)
                self.assertEqual(said, f'{old.lower()} was merged into {kept}; showing the pairs around {kept}.')
                self.assertEqual((code, rest), self._cli('--around', kept)[:2])

    def test_nothing_around_a_record_is_one_plain_sentence(self) -> None:
        conn = self._families(1)
        conn.execute("INSERT INTO sources(id, title, path) VALUES ('s-aaaaaaaaaa','A new letter','a.md')")
        conn.commit()
        code, out, _err = self._cli('--around', 's-aaaaaaaaaa')
        self.assertEqual((code, out), (
            0, 'No candidate pairs found among the accepted or reviewed facts around s-aaaaaaaaaa.\n'))

    def test_an_unknown_id_is_an_error_that_says_what_to_do(self) -> None:
        self._families(1)
        for wrong in ('s-zzzzzzzzzz', 'l-1111111111', 'Thomas'):
            with self.subTest(wrong=wrong):
                code, out, err = self._cli('--around', 'p-0000000000', wrong)
                self.assertEqual((code, out), (3, ''))
                self.assertIn(f'ERROR: {wrong} is not a source, claim or person in the index. '
                              'Check the ID with `fha find`', err)

    def test_an_index_older_than_the_records_says_so(self) -> None:
        self._families(1)
        os.utime(self.root / '.cache' / 'index.sqlite', (1, 1))
        for args in ((), ('--around', 'p-0000000000')):
            with self.subTest(args=args):
                code, _out, err = self._cli(*args)
                self.assertEqual(code, 0)
                self.assertIn('WARNING: index may be stale', err)

    def test_a_long_whole_list_ends_by_naming_around(self) -> None:
        conn = self._families(6)
        hint = '`fha xref --around ID` shows only the pairs around one source, claim or person.'
        self.assertIn(hint, self._cli()[1].splitlines()[-1])
        self.assertNotIn(hint, self._cli('--around', 'p-0000000000')[1])
        conn.execute("DELETE FROM claims WHERE source_id NOT IN ('s-0000000000', 's-0000000001')")
        conn.commit()
        self.assertNotIn(hint, self._cli()[1])


class IncludeSuggestedTests(unittest.TestCase):
    """`fha xref --include-suggested`: does another record already back a fact
    nobody has reviewed? Such a pair always says that it is not settled."""

    MARK = '[suggested, not yet reviewed]'

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / 'fha.yaml').write_text('roots: {}\n', encoding='utf-8')
        self.conn = _make_index(self.root)
        self.addCleanup(self.conn.close)
        self.conn.execute("INSERT INTO persons(id, name, path) VALUES ('p-1','Thomas Hartley','x.md')")

    def _births(self, *facts: tuple) -> None:
        """Birth claims c-0, c-1, ..., each on its own record: (date, status, more)."""
        for n, (date, status, more) in enumerate(facts):
            self.conn.execute("INSERT INTO sources(id, title, path) VALUES (?,?,'a.md')", (f's-{n}', f'Record {n}'))
            _insert_claim(self.conn, f'c-{n}', f's-{n}', more.pop('ctype', 'birth'), more.pop('value', 'born'),
                          date_edtf=date, status=status, persons=more.pop('persons', ['p-1']), **more)
        self.conn.commit()
        write_path_manifest(index_manifest_path(self.root), record_path_manifest(self.root))

    def _pairs(self, around=None, **kw) -> list[tuple]:
        found = xref.run_xref(self.root, around, **kw)
        return [(p['kind'], p['claim_a']['id'], p['claim_b']['id'], p['unreviewed'])
                for g in found['groups'] for p in g['pairs']]

    def _cli(self, *args: str) -> str:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(xref._standalone_main([*args, '--root', str(self.root)]), 0)
        return out.getvalue()

    def test_unreviewed_facts_are_compared_only_when_asked(self) -> None:
        self._births(('1840', 'accepted', {}), ('1840', 'suggested', {}), ('1851', 'suggested', {}),
                     ('1840', 'suggested', {'reviewed': '2024-01-01'}),
                     ('1840', 'rejected', {}), ('1840', 'superseded', {}), ('1840', 'disputed', {}))
        self.assertEqual(self._pairs(), [('corroborates', 'c-0', 'c-3', False)])
        everything = [('corroborates', 'c-0', 'c-1', True), ('contradicts', 'c-0', 'c-2', True),
                      ('corroborates', 'c-0', 'c-3', False), ('contradicts', 'c-1', 'c-2', True),
                      ('corroborates', 'c-1', 'c-3', True), ('contradicts', 'c-2', 'c-3', True)]
        self.assertEqual(self._pairs(include_suggested=True), everything)
        self.assertEqual(sorted(self._pairs(['p-1'], include_suggested=True)), sorted(everything))
        self.assertEqual(sorted(self._pairs(['s-1'], include_suggested=True)),
                         sorted(row for row in everything if 'c-1' in row))

    def test_every_pair_with_an_unreviewed_fact_says_so(self) -> None:
        self._births(('1840', 'accepted', {}), ('1851', 'suggested', {}),
                     ('1840', 'accepted', {}), ('1851', 'suggested', {}))
        for args in ((), ('--around', 'p-1')):
            with self.subTest(args=args):
                out = self._cli(*args, '--include-suggested')
                self.assertIn('Found 6 candidate pair(s)', out)
                lines = out.splitlines()
                facts = [line for line in lines if line.startswith(('    A: ', '    B: '))]
                self.assertEqual(len(facts), 12)
                for line in facts:
                    self.assertEqual(self.MARK in line, 'c-1 ' in line or 'c-3 ' in line, line)
                heads = [n for n, line in enumerate(lines) if line.startswith('    A: ')]
                for n in heads:
                    self.assertEqual('(not settled: ' in lines[n - 1],
                                     self.MARK in lines[n] + lines[n + 1], lines[n - 1])
                self.assertIn('  corroborates (not settled: A and B have not been reviewed yet):', lines)
                self.assertIn('  contradicts (not settled: B has not been reviewed yet):', lines)
                self.assertIn('5 of these pairs rest on a suggested claim that nobody has reviewed yet', out)
                self.assertNotIn('left out', out)

    def test_an_unreviewed_fact_that_does_not_say_whose_it_is_is_marked_too(self) -> None:
        self.conn.execute("INSERT INTO persons(id, name, path) VALUES ('p-2','Margaret Hartley','y.md')")
        self._births(('1890', 'suggested', {'ctype': 'death', 'value': 'died', 'persons': ['p-1', 'p-2']}))
        self.assertNotIn('could not be scoped', self._cli())
        out = self._cli('--include-suggested')
        self.assertIn('1 birth/death/baptism/burial claim(s) could not be scoped', out)
        self.assertIn(f'  {self.MARK} c-0', out)

    def test_a_plain_run_says_how_many_it_left_out(self) -> None:
        self._births(('1840', 'accepted', {}), ('1840', 'suggested', {}))
        one = ('1 suggested claim that nobody has reviewed yet was left out. '
               'Add `--include-suggested` to compare it too.')
        self.assertEqual(self._cli().splitlines(), ['No candidate pairs found.', one])
        self.assertEqual(self._cli('--around', 's-1').splitlines()[1:], [one.replace('claim that', 'claim about the same people that')])
        self.conn.execute("INSERT INTO sources(id, title, path) VALUES ('s-9','Record 9','a.md')")
        _insert_claim(self.conn, 'c-9', 's-9', 'birth', 'born', date_edtf='1840', status='suggested', persons=['p-1'])
        _insert_claim(self.conn, 'c-8', 's-9', 'birth', 'born', date_edtf='1840', persons=['p-1'])
        self.conn.commit()
        out = self._cli()
        self.assertIn('Found 1 candidate pair(s)', out)
        self.assertNotIn(self.MARK, out)
        self.assertEqual(out.splitlines()[-1], '2 suggested claims that nobody has reviewed yet were left out. '
                                               'Add `--include-suggested` to compare them too.')

    def test_nothing_left_out_is_not_mentioned(self) -> None:
        self._births(('1840', 'accepted', {}), ('1840', 'suggested', {'reviewed': '2024-01-01'}))
        self.assertNotIn('left out', self._cli())

    def test_a_county_mentioned_in_an_unreviewed_fact_is_only_something_to_check(self) -> None:
        # The false contradiction of #955 must not come back through the new pairs.
        self._births(('1918', 'suggested', {'ctype': 'death', 'value': 'died in Breton County in 1918'}),
                     ('1918-10-22', 'accepted', {'ctype': 'death', 'value': 'died 22 Oct 1918',
                                                 'place_text': 'Fairview, Kansas'}))
        self.assertEqual(self._pairs(include_suggested=True), [('may disagree', 'c-0', 'c-1', True)])
        self.assertIn('  may disagree (the dates agree, so check the places) '
                      '(not settled: A has not been reviewed yet):', self._cli('--include-suggested'))


class XrefStdoutIsValidUtf8Tests(unittest.TestCase):
    """Issue #64's sibling scope: `xref.py` was one of the 11 confirmed
    missing-`configure_utf8_stdout()` modules alongside lint.py. Unlike
    lint.py's fixed-string ellipsis, xref's non-ASCII text is entirely
    data-carried (`_fmt_claim` prints a claim's own `place_text`/`value`
    verbatim) - this covers that other shape of the bug, and doubles as the
    "one CLI-heavy tool besides lint.py" end-to-end case called for
    alongside the source-inspection sweep in test_tools_utf8_stdout.py.

    Same technique as LintStdoutIsValidUtf8Tests in test_lint.py: a real
    subprocess, with `PYTHONIOENCODING=cp1252` pinning the interpreter's
    startup stdout encoding to the Windows console/redirect default this bug
    needs, portably (this need not run on Windows to prove the issue)."""

    def _build_archive_with_corroborating_place(self) -> Path:
        """Two accepted birth claims for the same person, overlapping dates,
        sharing an accented place name with no `place_id` - xref's
        place-fallback path (`_place_from_vital_value`/`place_text`)
        classifies this pair as corroborating and `_fmt_claim` prints the
        place text verbatim, guaranteeing the accented text reaches
        stdout."""
        root = Path(tempfile.mkdtemp())
        conn = _make_index(root)
        conn.execute("INSERT INTO persons(id, name, living, tier, path) VALUES "
                     "('p-aaaaaaaaaa','Test Person','false','curated','x.md')")
        conn.execute("INSERT INTO sources(id, title, path) VALUES "
                     "('s-1111111111','Source One','a.md')")
        conn.execute("INSERT INTO sources(id, title, path) VALUES "
                     "('s-2222222222','Source Two','b.md')")
        _insert_claim(conn, 'c-aaaaaaaaaa', 's-1111111111', 'birth',
                      'born in Kraków', date_edtf='1840', place_text='Kraków',
                      persons=['p-aaaaaaaaaa'])
        _insert_claim(conn, 'c-bbbbbbbbbb', 's-2222222222', 'birth',
                      'born 1840 Kraków', date_edtf='1840', place_text='Kraków',
                      persons=['p-aaaaaaaaaa'])
        conn.commit()
        conn.close()
        (root / 'fha.yaml').write_text('roots: {}\n', encoding='utf-8')
        # #48: this synthetic index.sqlite is hand-built via raw DDL,
        # bypassing build_index/upsert_source - the only two places that
        # write the #48 path manifest - so without this, open_index_db's
        # additive manifest check finds no manifest at all and (correctly,
        # per the bootstrapping rule) reads fha.yaml, just written above, as
        # newly "added", i.e. stale - a spurious "index may be stale"
        # warning on a subprocess run this test does not otherwise expect
        # one from.
        write_path_manifest(index_manifest_path(root), record_path_manifest(root))
        return root

    def test_accented_place_survives_redirected_stdout_as_valid_utf8(self) -> None:
        root = self._build_archive_with_corroborating_place()
        env = dict(os.environ)
        env['PYTHONIOENCODING'] = 'cp1252'  # the Windows-default this bug needs
        proc = subprocess.run(
            [sys.executable, str(ROOT / 'tools' / 'xref.py'), '--root', str(root)],
            capture_output=True, check=False, env=env,
        )

        # A pure-ASCII substring check: once fixed, stdout is genuinely
        # UTF-8, and decoding genuine UTF-8 bytes as cp1252 mojibakes the
        # accented character (e.g. 'Kraków' -> 'KrakÃ³w') even though the
        # bytes are now correct - so this sanity check must not assume a
        # cp1252 decode reproduces the original text, only that the run
        # actually reached xref's corroboration-printing code path at all.
        stdout_lossy = proc.stdout.decode('cp1252')
        self.assertIn('corroborates', stdout_lossy, 'fixture did not print '
                       f'the corroborating pair - nothing to reproduce the issue with.\n{stdout_lossy}')
        self.assertIn('Krak', stdout_lossy)

        try:
            decoded = proc.stdout.decode('utf-8')
        except UnicodeDecodeError as e:
            self.fail(
                'xref stdout was not valid UTF-8 under a cp1252 default '
                f'stdout encoding (issue #64): {e}. Raw bytes near the '
                f'failure: {proc.stdout[max(0, e.start - 8):e.start + 8]!r}'
            )
        else:
            self.assertIn('Kraków', decoded)


if __name__ == '__main__':
    unittest.main()
