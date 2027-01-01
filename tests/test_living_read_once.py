"""
test_living_read_once.py - who counts as living, asked about many people.

A calendar pass works out the merged records' part of the answer once
(`_lib.living_carried_to_survivors`) and uses it for every person in that
pass. Two things have to hold. Each person's answer is the one SPEC §9 and
§19 give, through chains of merges and merges that loop. And nothing is kept
for the next pass: `fha serve` holds one connection open for hours, and
someone marked living in between must be living the next time it is asked.

The people here are rows in an empty index, so a merge graph of any shape
can be made without writing records.
"""

import datetime
import random
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import index as index_mod
import packet
from _lib import (
    calendar_rows,
    family_calendar_events,
    family_calendar_week,
    family_calendar_year,
    living_birthdays,
    living_carried_to_survivors,
    person_is_living,
)

DAY = datetime.date(2026, 6, 14)


def _pid(n: int) -> str:
    return f'p-{n:010d}'


class _IndexCase(unittest.TestCase):
    """An empty index, with one reader kept open as `fha serve` keeps one,
    and a second connection that writes as another command would."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        db = Path(tmp.name) / 'index.sqlite'
        self.writer = sqlite3.connect(db)
        self.addCleanup(self.writer.close)
        self.writer.executescript(index_mod._DDL)
        self.conn = sqlite3.connect(db)
        self.addCleanup(self.conn.close)
        self.conn.row_factory = sqlite3.Row

    def person(self, n: int, living: str, into: int | None = None) -> None:
        self.writer.execute(
            'INSERT INTO persons (id, name, living, tier, status, merged_into, path) '
            'VALUES (?,?,?,?,?,?,?)',
            (_pid(n), f'Hartley {n}', living, 'stub', 'active' if into is None else 'merged',
             None if into is None else _pid(into), f'people/stubs/{n}.md'))

    def born(self, n: int, date: str = '1950-06-14') -> None:
        self.writer.execute(
            'INSERT INTO claims (id, source_id, type, value, status, date_edtf, date_min, date_max, '
            "negated) VALUES (?,'s-0000000001','birth','born','accepted',?,?,?,0)",
            (f'c-{n:010d}', date, date, date))
        self.writer.execute('INSERT INTO claim_persons (claim_id, person_id, position) VALUES (?,?,0)',
                            (f'c-{n:010d}', _pid(n)))

    def change(self, sql: str, *values) -> None:
        self.writer.execute(sql, values)
        self.writer.commit()


def _living(events: list[dict]) -> dict[str, bool]:
    return {p['id']: p['living'] for ev in events for p in ev['people']}


def _year(conn) -> list[dict]:
    return [ev for month in family_calendar_year(conn, 2026)
            for evs in month['days'].values() for ev in evs]


PASSES = {
    'a month': lambda conn: _living(family_calendar_events(conn, month=6)),
    'a week': lambda conn: _living(family_calendar_week(conn, DAY)),
    'a year': lambda conn: _living(_year(conn)),
}


class SeenBetweenReadsTests(_IndexCase):
    """One connection, two reads, and a change in between."""

    def _all(self, pid: str) -> set[bool]:
        """What every calendar pass says of one person now."""
        listed = pid in {e['id'] for e in living_birthdays(self.conn, DAY, 366)['upcoming']}
        return {listed, *(read(self.conn)[pid] for read in PASSES.values())}

    def test_a_merge_with_a_living_record_is_seen(self) -> None:
        self.person(1, 'false')
        self.person(2, 'true')
        self.born(1)
        self.writer.commit()
        self.assertEqual(self._all(_pid(1)), {False})
        self.change("UPDATE persons SET status='merged', merged_into=? WHERE id=?", _pid(1), _pid(2))
        self.assertEqual(self._all(_pid(1)), {True})
        self.change("UPDATE persons SET status='active', merged_into=NULL WHERE id=?", _pid(2))
        self.assertEqual(self._all(_pid(1)), {False})

    def test_a_merged_record_newly_marked_living_is_seen(self) -> None:
        self.person(1, 'false')
        self.person(2, 'false', into=1)
        self.born(1)
        self.writer.commit()
        self.assertEqual(self._all(_pid(1)), {False})
        self.change("UPDATE persons SET living='true' WHERE id=?", _pid(2))
        self.assertEqual(self._all(_pid(1)), {True})

    def test_a_person_newly_marked_living_is_seen(self) -> None:
        self.person(1, 'false')
        self.born(1)
        self.writer.commit()
        self.assertEqual(self._all(_pid(1)), {False})
        self.change("UPDATE persons SET living='true' WHERE id=?", _pid(1))
        self.assertEqual(self._all(_pid(1)), {True})

    def test_the_names_a_packet_drops_are_read_again_for_the_next_packet(self) -> None:
        self.person(1, 'false')
        self.person(2, 'false', into=1)
        self.person(3, 'false')
        self.writer.commit()
        with tempfile.TemporaryDirectory() as folder:
            for n in (1, 3):
                (Path(folder) / 'people' / 'stubs').mkdir(parents=True, exist_ok=True)
                (Path(folder) / 'people' / 'stubs' / f'{n}.md').write_text(
                    f'---\nid: {_pid(n)}\nname: Hartley {n}\nliving: false\n---\n', encoding='utf-8')
            first = packet._WithheldLinkNames(self.conn, Path(folder))
            self.assertEqual((first.get(_pid(1)), first.get(_pid(3))), (None, None))
            self.change("UPDATE persons SET living='true' WHERE id=?", _pid(2))
            again = packet._WithheldLinkNames(self.conn, Path(folder))
            self.assertIsNone(again.get(_pid(3)))
            self.assertEqual(again.get(_pid(1)), frozenset({'Hartley 1'}))


class SameAnswerTests(_IndexCase):
    PEOPLE = 120

    def _expected(self, people: dict[int, tuple[str, int | None]], n: int) -> bool:
        """The rule in words: living when anyone from this record to its
        survivor is living or unknown, when that road loops or ends at
        nobody, or when a record that leads to the same survivor says
        `living: true`."""
        def road(start: int) -> tuple[list[int], bool]:
            seen = [start]
            while (nxt := people[seen[-1]][1]) is not None:
                if nxt in seen or nxt not in people:
                    return seen, False
                seen.append(nxt)
            return seen, True

        mine, whole = road(n)
        if not whole or any(people[p][0] in ('true', 'unknown') for p in mine):
            return True
        for other in people:
            theirs, reaches = road(other)
            if reaches and theirs[-1] == mine[-1] and other != mine[-1] and people[other][0] == 'true':
                return True
        return False

    def test_every_calendar_pass_agrees_with_the_rule(self) -> None:
        rnd = random.Random(1880)
        people: dict[int, tuple[str, int | None]] = {}
        for n in range(self.PEOPLE):
            # A third are merged, anywhere: chains, loops, and numbers nobody has.
            into = rnd.randrange(self.PEOPLE + 4) if rnd.random() < 0.35 else None
            people[n] = (rnd.choices(['false', 'true', 'unknown'], [8, 1, 1])[0], into)
        people[200], people[201], people[202] = ('false', None), ('false', 200), ('true', 201)
        people[210], people[211] = ('false', 211), ('false', 210)
        people[220] = ('false', 220)
        for n, (living, into) in people.items():
            self.person(n, living, into)
            self.born(n, f'1950-06-{14 + n % 7:02d}')
        self.writer.commit()

        expected = {_pid(n): self._expected(people, n) for n in people}
        self.assertTrue(expected[_pid(200)], 'a chain of two merges carries')
        self.assertTrue(expected[_pid(210)] and expected[_pid(220)], 'a loop counts as living')
        self.assertEqual(set(expected.values()), {True, False})
        for name, read in PASSES.items():
            with self.subTest(name):
                self.assertEqual(read(self.conn), expected)
        carried = living_carried_to_survivors(self.conn)
        self.assertEqual({p: person_is_living(self.conn, p) for p in expected}, expected)
        self.assertEqual({p: person_is_living(self.conn, p, carried=carried) for p in expected}, expected)


class ReadOnceTests(_IndexCase):
    """The merged records are read once a pass, however many people it names:
    once per person was two minutes of every site build in a large archive."""

    def _reads(self, call) -> int:
        said: list[str] = []
        self.conn.set_trace_callback(said.append)
        try:
            call()
        finally:
            self.conn.set_trace_callback(None)
        return sum("merged_into != ''" in s for s in said)

    def test_once_a_pass(self) -> None:
        self.person(0, 'true', into=1)
        for n in range(1, 40):
            # Half are dead: only for them are the merged records looked at.
            self.person(n, 'false' if n % 2 else 'true')
            self.born(n)
        self.writer.commit()
        for name, read in PASSES.items():
            with self.subTest(name):
                self.assertEqual(self._reads(lambda: read(self.conn)), 1)
        self.assertEqual(self._reads(lambda: living_birthdays(self.conn, DAY, 366)), 1)
        read = calendar_rows(self.conn)
        self.assertEqual(self._reads(
            lambda: [family_calendar_events(self.conn, month=m, read=read) for m in range(1, 13)]), 0)
        rows = [{'id': _pid(n), 'name': 'Hartley'} for n in range(1, 40)]
        self.assertEqual(self._reads(
            lambda: packet._living_caution_people(self.conn, rows, _pid(1))), 1)


if __name__ == '__main__':
    unittest.main()
