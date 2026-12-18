"""
test_connections.py - how two people are connected through records (_lib's
connection engine: `connection_graph`, `connection_path`, `connected_groups`).

When two people have no family tie, the records may still join them: his
grandmother is named in a census beside a woman whose husband is the other
man. These tests pin that engine on a small index built in memory: the chain
through one record, a record naming too many people to count, a family step
preferred to a record step, suggested claims left out unless asked for,
merged ids read as the survivor, and a large archive answered quickly.
"""

import random
import sqlite3
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import _lib
from _lib import connected_groups, connection_graph, connection_path, kin_graph, kinship_path
from index import _DDL


class _Index:
    """A hand-filled index: persons, sources, claims and relationship edges."""

    def __init__(self) -> None:
        self.conn = sqlite3.connect(':memory:')
        self.conn.executescript(_DDL)
        self._claims = 0

    def person(self, pid: str, name: str, sex: str = 'U', *,
               merged_into: str | None = None) -> str:
        self.conn.execute(
            'INSERT INTO persons(id, name, sex, status, merged_into, path) VALUES (?,?,?,?,?,?)',
            (pid, name, sex, 'merged' if merged_into else 'active', merged_into,
             f'people/stubs/{pid}.md'))
        return pid

    def source(self, sid: str, title: str, date: str | None = None) -> str:
        self.conn.execute('INSERT INTO sources(id, title, date_min, path) VALUES (?,?,?,?)',
                          (sid, title, date, f'sources/other/{sid}.md'))
        return sid

    def claim(self, sid: str, pids: list[str], status: str = 'accepted',
              ctype: str = 'residence', negated: bool = False) -> str:
        self._claims += 1
        cid = f'c-{self._claims:010d}'
        self.conn.execute(
            'INSERT INTO claims(id, source_id, type, value, status, negated) VALUES (?,?,?,?,?,?)',
            (cid, sid, ctype, 'named', status, int(negated)))
        for pos, pid in enumerate(pids):
            self.conn.execute(
                'INSERT INTO claim_persons(claim_id, person_id, position, role) VALUES (?,?,?,?)',
                (cid, pid, pos, None))
        return cid

    def listed(self, sid: str, pids: list[str]) -> None:
        for pid in pids:
            self.conn.execute('INSERT INTO source_people(source_id, person_id) VALUES (?,?)',
                              (sid, pid))

    def parent(self, child: str, parent: str) -> None:
        self._edge(child, 'parent', parent)
        self._edge(parent, 'child', child)

    def spouse(self, a: str, b: str) -> None:
        self._edge(a, 'spouse', b)
        self._edge(b, 'spouse', a)

    def tie(self, a: str, b: str, rel: str = 'associate') -> None:
        self._edge(a, rel, b)
        self._edge(b, rel, a)

    def _edge(self, a: str, rel: str, b: str) -> None:
        self.conn.execute(
            'INSERT INTO relationships(person_id, rel, other_id, claim_id) VALUES (?,?,?,?)',
            (a, rel, b, None))


# Example-archive names; the census and the marriage are invented for the test.
ETHEL, THOMAS, ADA, IDA, HAROLD = (
    'p-c4b26bb4bc', 'p-0a00000002', 'p-0a00000003', 'p-0a00000004', 'p-rmmj9y23wm')
CENSUS = 's-0c00000001'


def _four_people() -> _Index:
    """Ethel and Harold have no family tie. Ethel's grandmother Ada is named
    with Ida in one census; Ida is Harold's wife."""
    ix = _Index()
    ix.person(ETHEL, 'Ethel Hartley', 'F')
    ix.person(THOMAS, 'Thomas Edward Hartley', 'M')
    ix.person(ADA, 'Ada Jane Hartley', 'F')
    ix.person(IDA, 'Ida Mae Castle', 'F')
    ix.person(HAROLD, 'Harold Lindqvist', 'M')
    ix.parent(ETHEL, THOMAS)
    ix.parent(THOMAS, ADA)
    ix.spouse(IDA, HAROLD)
    ix.source(CENSUS, '1900 census, Fairview', '1900-06-01')
    ix.claim(CENSUS, [ADA, IDA])
    return ix


def _chain(result: dict) -> list[str]:
    return [result['path'][0]['from']] + [h['to'] for h in result['path']]


class FourPeopleThroughOneRecordTests(unittest.TestCase):

    def test_the_chain_runs_through_the_grandmother_and_the_census(self) -> None:
        ix = _four_people()
        self.assertIsNone(kinship_path(kin_graph(ix.conn), ETHEL, HAROLD))
        got = connection_path(connection_graph(ix.conn), ETHEL, HAROLD)
        self.assertEqual(got['steps'], 4)
        self.assertEqual(got['record_steps'], 1)
        self.assertEqual(_chain(got), [ETHEL, THOMAS, ADA, IDA, HAROLD])
        self.assertEqual([h['kind'] for h in got['path']],
                         ['family', 'family', 'record', 'family'])
        self.assertEqual(got['path'][2]['source'], CENSUS)
        self.assertEqual([h['label'] for h in got['path']],
                         ['father', 'mother', None, 'husband'])
        self.assertIsNone(got['skipped_wide'])

    def test_nothing_joins_two_strangers(self) -> None:
        ix = _four_people()
        ix.person('p-0a00000009', 'Lone Stranger')
        self.assertIsNone(connection_path(connection_graph(ix.conn), ETHEL, 'p-0a00000009'))

    def test_a_people_list_links_as_a_claim_does(self) -> None:
        ix = _Index()
        for pid, name in ((ADA, 'Ada Jane Hartley'), (IDA, 'Ida Mae Castle')):
            ix.person(pid, name)
        ix.source(CENSUS, '1900 census, Fairview')
        ix.listed(CENSUS, [ADA, IDA])
        got = connection_path(connection_graph(ix.conn), ADA, IDA)
        self.assertEqual((got['steps'], got['path'][0]['source']), (1, CENSUS))


class RecordOverTheCapTests(unittest.TestCase):

    def _with_big_register(self, ix: _Index, named: int = 200) -> str:
        big = ix.source('s-0c00000099', 'Castle family Bible register')
        others = [ix.person(f'p-0b{n:08d}', f'Person {n}') for n in range(named - 2)]
        ix.listed(big, [ETHEL, HAROLD, *others])
        return big

    def test_a_200_person_record_gives_no_link_but_is_named(self) -> None:
        ix = _Index()
        ix.person(ETHEL, 'Ethel Hartley', 'F')
        ix.person(HAROLD, 'Harold Lindqvist', 'M')
        big = self._with_big_register(ix)
        got = connection_path(connection_graph(ix.conn), ETHEL, HAROLD)
        self.assertIsNone(got['path'])
        self.assertIsNone(got['steps'])
        self.assertEqual(got['skipped_wide'],
                         {'steps': 1, 'sources': [{'source': big,
                                                   'title': 'Castle family Bible register',
                                                   'named': 200}]})
        lifted = connection_path(connection_graph(ix.conn, max_named=0), ETHEL, HAROLD)
        self.assertEqual((lifted['steps'], lifted['path'][0]['source']), (1, big))
        self.assertIsNone(lifted['skipped_wide'])

    def test_the_longer_chain_is_given_and_the_shorter_capped_one_named(self) -> None:
        ix = _four_people()
        big = self._with_big_register(ix)
        got = connection_path(connection_graph(ix.conn), ETHEL, HAROLD)
        self.assertEqual(got['steps'], 4)
        self.assertNotIn(big, [h['source'] for h in got['path']])
        self.assertEqual(got['skipped_wide']['steps'], 1)
        self.assertEqual(got['skipped_wide']['sources'][0]['source'], big)

    def test_a_record_at_the_cap_still_links(self) -> None:
        ix = _Index()
        ix.person(ETHEL, 'Ethel Hartley', 'F')
        ix.person(HAROLD, 'Harold Lindqvist', 'M')
        self._with_big_register(ix, named=15)
        got = connection_path(connection_graph(ix.conn), ETHEL, HAROLD)
        self.assertEqual(got['steps'], 1)


class FamilyBeforeRecordTests(unittest.TestCase):
    """Among chains of one length the family one is given."""

    def test_family_chain_wins_over_an_equal_record_chain(self) -> None:
        ix = _Index()
        # Ids chosen so the record chain's middle person sorts first: the
        # answer must come from the rule, not from id order.
        a = ix.person('p-0f00000001', 'Ethel Hartley', 'F')
        b = ix.person('p-0f00000009', 'Ada Jane Hartley', 'F')
        via_record = ix.person('p-0100000000', 'Ida Mae Castle', 'F')
        via_family = ix.person('p-0f00000005', 'Thomas Edward Hartley', 'M')
        ix.source(CENSUS, '1900 census, Fairview')
        ix.claim(CENSUS, [a, via_record])
        ix.spouse(via_record, b)
        ix.parent(a, via_family)
        ix.parent(via_family, b)
        got = connection_path(connection_graph(ix.conn), a, b)
        self.assertEqual(_chain(got), [a, via_family, b])
        self.assertEqual(got['record_steps'], 0)

    def test_a_tie_chain_wins_over_an_equal_record_chain(self) -> None:
        ix = _Index()
        a = ix.person('p-0f00000001', 'Ethel Hartley', 'F')
        b = ix.person('p-0f00000009', 'Harold Lindqvist', 'M')
        via_record = ix.person('p-0100000000', 'Ida Mae Castle', 'F')
        via_tie = ix.person('p-0f00000005', 'Charley Layng', 'M')
        ix.source(CENSUS, '1900 census, Fairview')
        ix.claim(CENSUS, [a, via_record])
        ix.spouse(via_record, b)
        ix.tie(a, via_tie, 'associate')
        ix.spouse(via_tie, b)
        got = connection_path(connection_graph(ix.conn), a, b)
        self.assertEqual(_chain(got), [a, via_tie, b])
        self.assertEqual((got['tie_steps'], got['record_steps']), (1, 0))
        self.assertEqual(got['path'][0]['label'], 'associate')

    def test_a_shorter_record_chain_still_beats_a_longer_family_one(self) -> None:
        ix = _four_people()
        ix.source('s-0c00000002', 'Easton church register, 1912')
        ix.claim('s-0c00000002', [ETHEL, HAROLD])
        got = connection_path(connection_graph(ix.conn), ETHEL, HAROLD)
        self.assertEqual((got['steps'], got['record_steps']), (1, 1))

    def test_of_two_shared_records_the_one_naming_fewest_is_given(self) -> None:
        ix = _Index()
        ix.person(ADA, 'Ada Jane Hartley')
        ix.person(IDA, 'Ida Mae Castle')
        extra = ix.person('p-0a00000008', 'Charley Layng')
        ix.source('s-0c00000001', 'Fairview census', '1900')
        ix.source('s-0c00000002', 'Fairview letter', '1910')
        ix.claim('s-0c00000001', [ADA, IDA, extra])
        ix.claim('s-0c00000002', [ADA, IDA])
        got = connection_path(connection_graph(ix.conn), ADA, IDA)
        self.assertEqual(got['path'][0]['source'], 's-0c00000002')


class SuggestedClaimsTests(unittest.TestCase):

    def _suggested(self) -> _Index:
        ix = _four_people()
        ix.conn.execute('DELETE FROM claim_persons')
        ix.conn.execute('DELETE FROM claims')
        ix.claim(CENSUS, [ADA, IDA], status='suggested')
        return ix

    def test_off_by_default(self) -> None:
        ix = self._suggested()
        self.assertIsNone(connection_path(connection_graph(ix.conn), ETHEL, HAROLD))

    def test_asked_for_they_link_and_say_so(self) -> None:
        ix = self._suggested()
        got = connection_path(connection_graph(ix.conn, suggested=True), ETHEL, HAROLD)
        self.assertEqual(got['steps'], 4)
        self.assertEqual([h['unreviewed'] for h in got['path']],
                         [False, False, True, False])

    def test_an_accepted_claim_is_not_called_unreviewed(self) -> None:
        ix = _four_people()
        got = connection_path(connection_graph(ix.conn, suggested=True), ETHEL, HAROLD)
        self.assertFalse(any(h['unreviewed'] for h in got['path']))


class NegatedClaimTests(unittest.TestCase):
    """A record that says something did not happen ("no marriage found")
    names the people it searched for, but does not put them together."""

    def _negated(self, status: str) -> _Index:
        ix = _four_people()
        ix.conn.execute('DELETE FROM claim_persons')
        ix.conn.execute('DELETE FROM claims')
        ix.claim(CENSUS, [ADA, IDA], status=status, ctype='marriage', negated=True)
        return ix

    def test_an_accepted_negated_claim_makes_no_link(self) -> None:
        ix = self._negated('accepted')
        self.assertIsNone(connection_path(connection_graph(ix.conn), ETHEL, HAROLD))

    def test_a_suggested_negated_claim_makes_no_link_either(self) -> None:
        ix = self._negated('suggested')
        self.assertIsNone(connection_path(connection_graph(ix.conn, suggested=True),
                                          ETHEL, HAROLD))


class MergedIdTests(unittest.TestCase):

    def test_a_merged_id_reads_as_the_survivor(self) -> None:
        ix = _four_people()
        old = ix.person('p-0a00000007', 'Ida Castle', 'F', merged_into=IDA)
        ix.conn.execute('DELETE FROM claim_persons')
        ix.conn.execute('DELETE FROM claims')
        ix.claim(CENSUS, [ADA, old])     # filed against the duplicate before the merge
        graph = connection_graph(ix.conn)
        got = connection_path(graph, ETHEL, HAROLD)
        self.assertEqual(_chain(got), [ETHEL, THOMAS, ADA, IDA, HAROLD])
        self.assertNotIn(old, _chain(got))
        by_old = connection_path(graph, ETHEL, old)
        self.assertEqual(_chain(by_old)[-1], IDA)

    def test_asking_for_the_same_person_twice(self) -> None:
        ix = _four_people()
        ix.person('p-0a00000007', 'Ida Castle', 'F', merged_into=IDA)
        got = connection_path(connection_graph(ix.conn), IDA, 'P-0A00000007')
        self.assertEqual((got['steps'], got['path']), (0, []))


class ConnectedGroupsTests(unittest.TestCase):

    def test_ties_only_by_default_records_with_a_graph(self) -> None:
        ix = _four_people()
        people = [ETHEL, THOMAS, ADA, IDA, HAROLD]
        self.assertEqual(connected_groups(ix.conn, people),
                         [{ETHEL, THOMAS, ADA}, {IDA, HAROLD}])
        graph = connection_graph(ix.conn)
        self.assertEqual(connected_groups(ix.conn, people, graph=graph), [set(people)])

    def test_a_record_over_the_cap_joins_no_groups(self) -> None:
        ix = _four_people()
        ix.conn.execute('DELETE FROM claim_persons')
        others = [ix.person(f'p-0b{n:08d}', f'Person {n}') for n in range(30)]
        ix.listed(CENSUS, [ADA, IDA, *others])
        graph = connection_graph(ix.conn)
        groups = connected_groups(ix.conn, [ETHEL, THOMAS, ADA, IDA, HAROLD], graph=graph)
        self.assertEqual(groups, [{ETHEL, THOMAS, ADA}, {IDA, HAROLD}])

    def test_a_record_joins_the_people_asked_about_when_its_first_name_is_not(self) -> None:
        ix = _Index()
        x = ix.person('p-0000000001', 'Charley Layng')       # sorts first, not asked
        ann = ix.person('p-0a00000011', 'Ann Hartley')
        bob = ix.person('p-0a00000012', 'Bob Cole')
        ix.source(CENSUS, '1900 census, Fairview')
        ix.claim(CENSUS, [x, ann, bob])
        graph = connection_graph(ix.conn)
        self.assertEqual(connected_groups(ix.conn, [ann, bob], graph=graph), [{ann, bob}])

    def test_only_the_people_asked_about_are_grouped(self) -> None:
        ix = _four_people()
        # Thomas ties them, but he is not asked about.
        self.assertEqual(connected_groups(ix.conn, [ETHEL, ADA]), [{ADA}, {ETHEL}])


class LargeArchiveTests(unittest.TestCase):
    """2,000 people and 7,400 records, a few of them registers of 200 names:
    the graph is built and answers without pairing everyone in a big record."""

    def test_builds_and_answers_quickly(self) -> None:
        rng = random.Random(1900)
        ix = _Index()
        people = [ix.person(f'p-{n:010d}', f'Person {n}') for n in range(2000)]
        for n in range(1, 2000):
            if n % 4:
                ix.parent(people[n], people[rng.randrange(max(0, n - 50), n)])
        for n in range(7400):
            sid = ix.source(f's-{n:010d}', f'Record {n}', f'{1850 + n % 100}')
            named = rng.sample(people, 200 if n % 500 == 0 else rng.randint(1, 8))
            if n % 2:
                ix.claim(sid, named)
            else:
                ix.listed(sid, named)
        start = time.perf_counter()
        graph = connection_graph(ix.conn)
        for _ in range(40):
            a, b = rng.sample(people, 2)
            got = connection_path(graph, a, b)
            self.assertIsNotNone(got)
        connected_groups(ix.conn, people, graph=graph)
        elapsed = time.perf_counter() - start
        self.assertLess(elapsed, 30.0)
        wide = {sid for sids in graph.person_wide.values() for sid in sids}
        self.assertEqual(len(wide), 15)


if __name__ == '__main__':
    unittest.main()
