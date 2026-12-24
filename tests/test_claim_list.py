"""`fha claim list`: every fact still waiting for a yes or a no, from the index alone."""

from __future__ import annotations

import contextlib
import io
import json
import re
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import claim  # noqa: E402
import fha  # noqa: E402
import index  # noqa: E402
from _lib import load_fha_yaml  # noqa: E402
from test_xref import _insert_claim, _make_index  # noqa: E402

THOMAS = 'p-de957bcda1'


def plan_of(conn: sqlite3.Connection, run) -> str:
    """How SQLite answers the questions `run` puts to `conn` about claims."""
    asked: list[str] = []
    conn.set_trace_callback(asked.append)
    try:
        run()
    finally:
        conn.set_trace_callback(None)
    return ' | '.join(row[3] for sql in asked if 'FROM claims' in sql
                      for row in conn.execute('EXPLAIN QUERY PLAN ' + sql))


class ClaimListTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / 'arc'
        shutil.copytree(ROOT / 'example-archive', self.root, ignore=shutil.ignore_patterns('generated'))
        new = dict(status='suggested', persons=[THOMAS])
        self.births = claim.run_claim_new(
            self.root, source_id='s-7k2m9q4w1e', claim_type='birth', value='Thomas born in Ohio',
            date='1838', place_text='Riverton, Ohio', notes='Read from\n  a faded line.', **new).data['claim_id']
        self.work = claim.run_claim_new(
            self.root, source_id='s-7k2m9q4w1e', claim_type='occupation', value='Clerk', **new).data['claim_id']
        claim.run_claim(self.root, claim_id=self.work, status='suggested', reviewed='2026-05-04')
        index.build_index(self.root, load_fha_yaml(self.root))

    def cli(self, *args: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = fha.main(['claim', 'list', *args, '--root', str(self.root)])
        return code, out.getvalue(), err.getvalue()

    def test_every_open_fact_under_its_record(self) -> None:
        code, out, err = self.cli()
        self.assertEqual((code, err), (0, ''))
        self.assertTrue(out.startswith(
            '3 open facts from 2 records, 1 of them looked at and left open.\n'), out)
        birth = out[out.index(self.births.lower()):].splitlines()
        self.assertEqual(birth[0], f'{self.births.lower()}  birth: Thomas born in Ohio')
        self.assertEqual(birth[1].split('  |  '), [
            '      date: 1838', 'place: Riverton, Ohio', 'people: Thomas Edward Hartley', birth[1].split('  |  ')[3]])
        self.assertIn('confidence: ', birth[1])
        self.assertEqual(birth[2], '      note: Read from a faded line.')
        self.assertEqual(out.count('looked at on 2026-05-04, left open'), 1)
        # One heading for the record that holds two of them.
        self.assertEqual(out.count('[s-7k2m9q4w1e]'), 1)

    def test_a_limit_says_how_many_more(self) -> None:
        _code, out, _err = self.cli('--limit', '1')
        self.assertTrue(out.startswith('3 open facts'))
        self.assertEqual(len(re.findall(r'^  c-', out, re.M)), 1)
        self.assertIn('2 more not shown. Add --limit 3 to see them all.', out)
        code, _out, err = self.cli('--limit', '0')
        self.assertEqual(code, 3)
        self.assertIn('--limit must be 1 or more', err)

    def test_json_has_the_same_facts_and_says_when_it_was_cut(self) -> None:
        code, out, err = self.cli('--json')
        self.assertEqual((code, err), (0, ''))
        whole = json.loads(out)
        self.assertEqual([whole[k] for k in ('total', 'records', 'looked_at', 'shown', 'more')], [3, 2, 1, 3, 0])
        fact = next(f for f in whole['facts'] if f['id'] == self.births.lower())
        self.assertEqual(fact['people'], [{'id': THOMAS, 'name': 'Thomas Edward Hartley'}])
        self.assertEqual((fact['type'], fact['date_edtf'], fact['place_text'], fact['reviewed']),
                         ('birth', '1838', 'Riverton, Ohio', None))
        _code, out, err = self.cli('--json', '--limit', '2')
        cut = json.loads(out)
        self.assertEqual((cut['total'], cut['shown'], cut['more']), (3, 2, 1))
        self.assertEqual(cut['facts'], whole['facts'][:2])
        self.assertIn('1 more left off', err)

    def test_around_a_person_or_a_record(self) -> None:
        self.assertEqual(json.loads(self.cli('--json', '--around', THOMAS)[1])['total'], 3)
        self.assertEqual(json.loads(self.cli('--json', '--around', 'S-7K2M9Q4W1E')[1])['total'], 2)
        _code, out, _err = self.cli('--around', 's-4f5f215e60')
        self.assertIn('nothing is waiting', out)
        code, out, err = self.cli('--around', 'p-zzzzzzzzzz')
        self.assertEqual((code, out), (3, ''))
        self.assertIn('p-zzzzzzzzzz is not a person or a source', err)

    def test_a_merged_person_is_followed(self) -> None:
        with contextlib.closing(sqlite3.connect(self.root / '.cache' / 'index.sqlite')) as conn, conn:
            conn.execute("INSERT INTO persons(id, name, status, merged_into, path) VALUES "
                         "('p-2222222222', 'Tom Hartley', 'merged', ?, 'x.md')", (THOMAS,))
        _code, out, _err = self.cli('--around', 'p-2222222222')
        self.assertIn(f'p-2222222222 was merged into {THOMAS}', out)
        self.assertIn('3 open facts', out)

    def test_a_merged_source_is_followed(self) -> None:
        with contextlib.closing(sqlite3.connect(self.root / '.cache' / 'index.sqlite')) as conn, conn:
            conn.execute("INSERT INTO aliases VALUES ('s-2222222222', 's-7k2m9q4w1e', 'stem')")
        code, out, err = self.cli('--around', 'S-2222222222')
        self.assertEqual((code, err), (0, ''))
        self.assertIn('s-2222222222 was merged into s-7k2m9q4w1e', out)
        self.assertIn('2 open facts from 1 record around ', out)
        self.assertEqual(json.loads(self.cli('--json', '--around', 's-2222222222')[1])['around'][0]['id'],
                         's-7k2m9q4w1e')

    def test_a_registered_place_and_a_search_that_found_nothing(self) -> None:
        new = dict(source_id='s-7k2m9q4w1e', status='suggested', persons=[THOMAS])
        lived = claim.run_claim_new(self.root, claim_type='residence', value='Lived in town',
                                    date='1861', place='l-7c1a9f4e22', **new).data['claim_id'].lower()
        never = claim.run_claim_new(self.root, claim_type='military', value='On no roster',
                                    negated=True, **new).data['claim_id'].lower()
        index.build_index(self.root, load_fha_yaml(self.root))
        out = self.cli()[1]
        self.assertIn('date: 1861  |  place: Fairview  |  people: Thomas Edward Hartley',
                      out[out.index(lived):].splitlines()[1])
        self.assertEqual(out[out.index(never):].splitlines()[0],
                         f'{never}  military: On no roster  [searched for, and it did not happen]')
        self.assertEqual(out.count('it did not happen'), 1)
        facts = {f['id']: f for f in json.loads(self.cli('--json')[1])['facts']}
        self.assertEqual((facts[lived]['place_name'], facts[lived]['place_text'], facts[lived]['negated']),
                         ('Fairview', None, False))
        self.assertIs(facts[never]['negated'], True)

    def test_it_opens_no_record_and_writes_nothing(self) -> None:
        def files():
            # Without `.cache/`: the check whether the index is current keeps there
            # what it found a file to be.
            return {p: p.stat().st_mtime_ns for p in self.root.rglob('*')
                    if p.is_file() and '.cache' not in p.parts}
        before = files()
        read = Path.read_text
        opened: list[str] = []

        def noted(path, *a, **kw):
            opened.append(path.name)
            return read(path, *a, **kw)
        with mock.patch.object(Path, 'read_text', noted), \
                mock.patch.object(claim, 'read_record', side_effect=AssertionError), \
                mock.patch.object(claim, 'read_text_exact', side_effect=AssertionError):
            self.assertEqual(self.cli()[0], 0)
        # The check every reading command makes, whether the index is current, looks
        # at a place page and at the first line of a generated `_view_` file. No
        # source and no person is opened.
        self.assertEqual([n for n in opened if re.search(r'_[sp]-\w{10}\.md$', n) and '_view_' not in n], [])
        self.assertEqual(files(), before)

    def test_without_an_index_it_says_what_to_do(self) -> None:
        shutil.rmtree(self.root / '.cache')
        code, out, err = self.cli('--json')
        self.assertEqual((code, out), (3, ''))
        self.assertIn('run `fha index` first', err)

    def test_the_other_claim_commands_are_unchanged(self) -> None:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = fha.main(['--root', str(self.root), 'claim', self.work, '--status', 'accepted', '--dry-run'])
        self.assertEqual(code, 0, out.getvalue())
        self.assertIn('dry-run', out.getvalue())
        with contextlib.redirect_stdout(out):
            self.assertEqual(claim._standalone_main(['list', '--root', str(self.root)]), 0)


class OpenFactsLookupTests(unittest.TestCase):
    """Asking for the open facts reads the open facts, however many others there are."""

    def archive(self, accepted: int) -> sqlite3.Connection:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        conn = _make_index(Path(tmp.name))
        self.addCleanup(conn.close)
        conn.execute("INSERT INTO persons(id, name, path) VALUES ('p-1', 'Thomas Hartley', 'x.md')")
        for n in range(accepted + 40):
            conn.execute("INSERT INTO sources(id, title, path) VALUES (?, 'Letter', 'a.md')", (f's-{n:06d}',))
            _insert_claim(conn, f'c-{n:06d}', f's-{n:06d}', 'event', 'told', persons=['p-1'],
                          status='suggested' if n < 40 else 'accepted',
                          reviewed='2026-01-01' if n % 4 == 0 else None)
        conn.commit()
        return conn

    def test_sqlite_uses_the_lookup(self) -> None:
        conn = self.archive(60)
        for what, run in {
            'count': lambda: claim.count_open_facts(conn),
            'count around': lambda: claim.count_open_facts(conn, people=['p-1'], sources=[]),
            'all': lambda: claim.read_open_facts(conn),
            'not looked at': lambda: claim.read_open_facts(conn, looked_at=False),
            'looked at': lambda: claim.read_open_facts(conn, looked_at=True, limit=5),
        }.items():
            with self.subTest(what):
                plan = plan_of(conn, run)
                self.assertRegex(plan, r'c USING (COVERING )?INDEX idx_claims_open')
                self.assertNotRegex(plan, r'SCAN c(\s\||$)')
                self.assertNotIn('FOR ORDER BY', plan)
        # Counting them, on every page of the workbench, never opens the claims table.
        self.assertIn('USING COVERING INDEX idx_claims_open',
                      plan_of(conn, lambda: claim.count_open_facts(conn)))

    def test_the_work_does_not_grow_with_the_archive(self) -> None:
        def steps(conn) -> int:
            taken = [0]
            conn.set_progress_handler(lambda: taken.__setitem__(0, taken[0] + 1), 1)
            self.assertEqual(claim.count_open_facts(conn), (40, 40, 10))
            self.assertEqual(len(claim.read_open_facts(conn, looked_at=False)), 30)
            conn.set_progress_handler(None, 0)
            return taken[0]
        self.assertLess(steps(self.archive(4000)), 1.1 * steps(self.archive(200)))


if __name__ == '__main__':
    unittest.main()
