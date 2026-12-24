"""
Saving one record costs the same in a small archive and in a large one.

A quick update (`index.update_index`) after one small change should touch only
the rows that change concerns. These tests count what it does, never how long
it takes: the steps SQLite carries out (`set_progress_handler`), and the record
files opened. Each count is taken on a made-up archive and on one several times
as large, whose extra records have nothing to do with the change, and must not
grow with the archive.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import _lib  # noqa: E402
import index  # noqa: E402
from index_equivalence import (  # noqa: E402
    assert_matches_full_rebuild, index_differences, index_table_rows,
)

SMALL, LARGE = 40, 320
STEP = 20   # count SQLite's steps in twenties: enough detail, little overhead


def _rid(kind: str, n: int) -> str:
    """The nth made-up id of a kind: `s-000000007x` and so on."""
    return f'{kind}-{n:08d}zz'


def _person_rel(n: int) -> str:
    return f'people/stubs/hartley__test{n}_{_rid("p", n)}.md'


def _source_rel(n: int) -> str:
    return f'sources/other/record-{n}_{_rid("s", n)}.md'


def _posix_rel(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def _write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode('utf-8'))
    os.utime(path, (1_700_000_000, 1_700_000_000))


def _source_text(n: int) -> str:
    """Record n: its own four people, a birth, a marriage, a death and a plain
    fact about them, named by name and by id, and links in its notes."""
    a, b, c, d = (n * 4 + k for k in range(4))
    return f"""---
id: {_rid('s', n)}
aliases: [{_rid('s', n)}, record-{n}]
title: Record {n}
source_type: other
people: ["[[Test{a} Hartley]]", {_rid('p', b)}, Test{c} Hartley]
created: 2026-12-04
---

## Claims
```yaml
- value: Test{a} was born to Test{b} and Test{c}
  id: {_rid('c', n * 4)}
  type: birth
  persons: ["[[Test{a} Hartley]]", {_rid('p', b)}, Test{c} Hartley]
  roles: {{child: {_rid('p', a)}, parent: [{_rid('p', b)}, Test{c} Hartley]}}
  date: 1900
  status: accepted
- value: Test{b} married Test{c}
  id: {_rid('c', n * 4 + 1)}
  type: marriage
  persons: [{_rid('p', b)}, {_rid('p', c)}]
  roles: {{spouse: [{_rid('p', b)}, {_rid('p', c)}]}}
  date: 1899
  status: accepted
- value: Test{b} died
  id: {_rid('c', n * 4 + 2)}
  type: death
  persons: [{_rid('p', b)}]
  date: 1950
  status: accepted
- value: Test{d} lived in Fairview
  id: {_rid('c', n * 4 + 3)}
  type: residence
  persons: ["[[Test{d} Hartley]]"]
  date: 1910
  status: suggested
```

## Notes
About [[Test{d} Hartley]]; see [[{_rid('c', n * 4)}]] and [[record-{n}]].
"""


def make_archive(root: Path, sources: int) -> None:
    """An archive of `sources` records and four people for each."""
    _write(root, 'fha.yaml', 'name: Cost test\n')
    _write(root, 'places/places.yaml', '[]\n')
    for n in range(sources * 4):
        _write(root, _person_rel(n), f"""---
id: {_rid('p', n)}
name: Test{n} Hartley
living: false
tier: stub
---

# Test{n} Hartley

A made-up person.
""")
    for n in range(sources):
        _write(root, _source_rel(n), _source_text(n))


class _CountingConnection(sqlite3.Connection):
    steps = 0

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        if 'index.sqlite' in str(args[0]):
            self.set_progress_handler(self._count, STEP)

    @staticmethod
    def _count() -> int:
        _CountingConnection.steps += 1
        return 0


@contextlib.contextmanager
def counted():
    """Count, inside the block, SQLite's steps on the index and the `.md`
    files opened: `{'steps': n, 'files': n}`, filled in at the end."""
    out: dict[str, int] = {'steps': 0, 'files': 0}
    real_connect, real_open = sqlite3.connect, Path.open
    real_builtin = open

    def connect(*args, **kwargs):
        kwargs.setdefault('factory', _CountingConnection)
        return real_connect(*args, **kwargs)

    def path_open(path, *args, **kwargs):
        out['files'] += path.suffix == '.md'
        return real_open(path, *args, **kwargs)

    def plain_open(file, *args, **kwargs):
        out['files'] += str(file).endswith('.md')
        return real_builtin(file, *args, **kwargs)

    _CountingConnection.steps = 0
    with mock.patch.object(sqlite3, 'connect', connect), \
            mock.patch.object(Path, 'open', path_open), \
            mock.patch('builtins.open', plain_open):
        yield out
    out['steps'] = _CountingConnection.steps * STEP


class UpdateCostTests(unittest.TestCase):
    """Each test makes the same change in both archives and compares."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.template: dict[int, Path] = {}
        for size in (SMALL, LARGE):
            root = Path(cls._tmp.name) / f'template-{size}'
            make_archive(root, size)
            index.build_index(root, {})
            # The noted `id:` lines, so that the update reads no other file for
            # them (`index._IdLineCache`).
            for top in ('people', 'sources'):
                index._files_declaring(root, top, ['s-0000000000'])
            cls.template[size] = root

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def setUp(self) -> None:
        self._own = tempfile.TemporaryDirectory()
        self.addCleanup(self._own.cleanup)

    def cost(self, change) -> dict[int, dict[str, int]]:
        """{archive size: what the update after `change(root)` cost}. `change`
        returns the paths it wrote. The larger archive's index is compared
        with a full rebuild."""
        out: dict[int, dict[str, int]] = {}
        for size, template in self.template.items():
            root = Path(self._own.name) / str(size)
            shutil.copytree(template, root)
            paths = change(root)
            with counted() as cost:
                result = index.update_index(root, {}, paths=paths)
            self.assertIsNone(result.data['fallback'])
            out[size] = dict(cost)
        assert_matches_full_rebuild(self, root, {})
        return out

    def assert_flat(self, cost: dict[int, dict[str, int]], what: str,
                    allow: float = 1.3) -> None:
        """Eight times the archive: no more than `allow` times the work (a
        lookup in a bigger table takes a step or two more)."""
        small, large = cost[SMALL][what], cost[LARGE][what]
        self.assertLessEqual(large, small * allow + 200, f'{what}: {cost}')

    @staticmethod
    def edit(root: Path, rel: str, old: str, new: str) -> list[Path]:
        path = root / rel
        text = path.read_text(encoding='utf-8')
        assert old in text, old
        path.write_bytes(text.replace(old, new).encode('utf-8'))
        return [path]

    # ── Finding one file's rows ──────────────────────────────────────────────

    def rows_cost(self, forget) -> dict[int, dict[str, int]]:
        """{archive size: the steps `forget(conn)` took}, rolled back after."""
        out = {}
        for size, template in self.template.items():
            with counted() as cost:
                conn = sqlite3.connect(str(template / '.cache' / 'index.sqlite'))
                conn.execute('BEGIN IMMEDIATE')
                before = conn.total_changes
                forget(conn)
                self.assertGreater(conn.total_changes, before)
                conn.rollback()
                conn.close()
            out[size] = dict(cost)
        return out

    def test_forgetting_a_file_reads_only_its_own_rows(self) -> None:
        person, source = (index._native(r) for r in (_person_rel(3), _source_rel(3)))
        self.assert_flat(self.rows_cost(
            lambda conn: index._forget_person_file(conn, person)), 'steps')
        self.assert_flat(self.rows_cost(
            lambda conn: index._forget_source_file(conn, source)), 'steps')

    def test_the_lookup_and_the_full_text_table_agree(self) -> None:
        conn = sqlite3.connect(str(self.template[SMALL] / '.cache' / 'index.sqlite'))
        self.addCleanup(conn.close)
        rows = conn.execute('SELECT rowid, path FROM notes_fts').fetchall()
        self.assertGreater(len(rows), SMALL)
        for rowid, path in rows:
            self.assertEqual(_lib.fts_rowids(conn, 'notes_fts', path), [rowid])

    def test_moving_a_person_reads_only_their_rows(self) -> None:
        cost = {}
        for size, template in self.template.items():
            root = Path(self._own.name) / str(size)
            shutil.copytree(template, root)
            old = root / _person_rel(3)
            new = root / 'people' / old.name
            os.replace(old, new)
            with counted() as cost[size]:
                self.assertEqual(_lib.relocate_person_in_index(
                    root, _rid('p', 3), [(old, new)]), 'indexed')
        self.assert_flat(cost, 'steps')
        assert_matches_full_rebuild(self, root, {})

    def test_a_person_moves_to_where_a_deleted_file_was(self) -> None:
        root = Path(self._own.name) / 'moved'
        shutil.copytree(self.template[SMALL], root)
        old, new = root / _person_rel(3), root / _person_rel(4)
        for path in (old, new):
            self.edit(root, _posix_rel(path, root), 'A made-up', 'See [[Sam Hartley]]. A made-up')
        index.update_index(root, {}, changed=True)
        os.replace(old, new)   # Windows and Linux alike: the old file is gone
        self.assertEqual(_lib.relocate_person_in_index(root, _rid('p', 3), [(old, new)]),
                         'indexed')
        conn = sqlite3.connect(str(root / '.cache' / 'index.sqlite'))
        self.addCleanup(conn.close)
        self.assertEqual(conn.execute("SELECT path FROM names_in_links WHERE name = 'sam hartley'")
                         .fetchall(), [(index._native(_person_rel(4)),)])

    def test_reading_one_profile_again_reads_only_its_rows(self) -> None:
        cost = {}
        for size, template in self.template.items():
            root = Path(self._own.name) / str(size)
            shutil.copytree(template, root)
            paths = self.edit(root, _person_rel(3), 'A made-up', 'An invented')
            with counted() as cost[size]:
                self.assertEqual(_lib.resync_person_profile_rows(root, paths), 'indexed')
        self.assert_flat(cost, 'steps')
        # This function keeps the search text only, so only that is compared.
        db = root / '.cache' / 'index.sqlite'
        quick = index_table_rows(db)['notes_fts']
        index.build_index(root, {})
        self.assertEqual(quick, index_table_rows(db)['notes_fts'])

    def test_people_who_share_a_name_are_listed_in_the_order_they_were_read(self) -> None:
        # `fha person aka` names them; a lookup must not put them in id order.
        import person
        root = Path(self._own.name) / 'names'
        for n, folder in ((5, 'a'), (2, 'b'), (9, 'c')):
            _write(root, f'people/{folder}/hartley__sam_{_rid("p", n)}.md',
                   f'---\nid: {_rid("p", n)}\nname: Sam Hartley\nliving: false\n---\n')
        _write(root, 'fha.yaml', 'name: Names\n')
        index.build_index(root, {})
        conn = sqlite3.connect(str(root / '.cache' / 'index.sqlite'))
        order = [r[0] for r in conn.execute('SELECT id FROM persons ORDER BY rowid')]
        conn.close()
        self.assertEqual([c.split(' ')[0].lower() for c in
                          person._aka_clash(root, _rid('p', 1), 'Sam Hartley')], order)

    # ── Family ties and claim links ──────────────────────────────────────────

    def test_ties_are_worked_out_for_the_people_concerned(self) -> None:
        people = {_rid('p', n) for n in range(12, 16)}   # record 3's
        cost = self.rows_cost(lambda conn: index._derive_relationships(conn, people))
        self.assert_flat(cost, 'steps')

    def test_claim_links_are_registered_for_the_files_read_again(self) -> None:
        for template in self.template.values():
            root = Path(self._own.name) / template.name
            shutil.copytree(template, root)
            paths = self.edit(root, _source_rel(3), 'lived in Fairview', 'lived in Fairview, Iowa')
            with mock.patch.object(index, '_register_cited_claim_aliases',
                                   wraps=index._register_cited_claim_aliases) as register:
                index.update_index(root, {}, paths=paths)
            self.assertEqual([call.args[1] for call in register.call_args_list],
                             [{_rid('c', 12)}])

    # ── A whole update ───────────────────────────────────────────────────────

    def test_accepting_an_ordinary_fact(self) -> None:
        cost = self.cost(lambda root: self.edit(
            root, _source_rel(3), 'status: suggested', 'status: accepted'))
        self.assert_flat(cost, 'steps')
        self.assert_flat(cost, 'files')

    def test_taking_back_a_birth(self) -> None:
        cost = self.cost(lambda root: self.edit(
            root, _source_rel(3), 'type: birth', 'type: birth\n  negated: true'))
        self.assert_flat(cost, 'steps')
        self.assert_flat(cost, 'files')

    def test_editing_a_profile(self) -> None:
        cost = self.cost(lambda root: self.edit(
            root, _person_rel(3), 'A made-up person', 'An invented person'))
        self.assert_flat(cost, 'steps')
        self.assert_flat(cost, 'files')

    def test_renaming_a_person_opens_only_the_files_that_name_them(self) -> None:
        def rename(root: Path) -> list[Path]:
            # Named in record 3 without brackets, by record 5 and a note with them.
            self.edit(root, _source_rel(5), 'About', 'With [[test14 hartley|Tom]]. About')
            _write(root, 'notes/tom.md', 'Ask about [[Test14 Hartley]].\n')
            index.update_index(root, {}, changed=True)
            return self.edit(root, _person_rel(14), 'name: Test14 Hartley', 'name: Tom Hartley')
        opened = []
        real = index._files_using

        def noting(conn, root, names, table, unreadable):
            found = real(conn, root, names, table, unreadable)
            opened.append((table, sorted(found)))
            return found

        with mock.patch.object(index, '_files_using', noting):
            cost = self.cost(rename)
        self.assert_flat(cost, 'steps')
        self.assertEqual(cost[SMALL]['files'], cost[LARGE]['files'])
        self.assertLess(cost[LARGE]['files'], 20)
        self.assertEqual(opened[-2:], [
            ('names_in_sources', [_source_rel(3)]),
            ('names_in_links', ['notes/tom.md', _source_rel(5)])])

    def test_a_second_record_with_the_same_id_is_noticed(self) -> None:
        # Both files are read in one update, so neither is there beforehand.
        def change(root: Path) -> list[Path]:
            _write(root, _source_rel(900), _source_text(900))
            _write(root, 'sources/other/copy.md', _source_text(900))
            _write(root, _person_rel(4000), f'---\nid: {_rid("p", 4000)}\nname: Ann\n---\n')
            _write(root, 'people/copy.md', f'---\nid: {_rid("p", 4000)}\nname: Ann\n---\n')
            return [root / _source_rel(900), root / 'sources/other/copy.md',
                    root / _person_rel(4000), root / 'people/copy.md']
        root = Path(self._own.name) / 'twice'
        shutil.copytree(self.template[SMALL], root)
        result = index.update_index(root, {}, paths=change(root))
        # Each pair takes two passes: one copy is left waiting, then the other.
        self.assertEqual(sorted(result.data['duplicates']),
                         [f'two person records share the id {_rid("p", 4000)}'] * 2
                         + [f'two source records share the id {_rid("s", 900)}'] * 2)


class NamesUsedTests(unittest.TestCase):
    """The list of the names each file uses, when a file or the list is away."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / 'archive'
        make_archive(self.root, 4)
        index.build_index(self.root, {})
        self.db = self.root / '.cache' / 'index.sqlite'

    def rename(self) -> list[Path]:
        return UpdateCostTests.edit(self.root, _person_rel(4), 'name: Test4 H', 'name: Ann H')

    def claims_of_record_1(self) -> list[tuple]:
        return [r for r in index_table_rows(self.db)['claims'] if r[1] == _rid('s', 1)]

    def test_a_file_that_will_not_open_keeps_its_rows(self) -> None:
        # Held by a virus scanner or a sync tool, as Windows reports it.
        before = self.claims_of_record_1()
        self.assertEqual(len(before), 4)
        real = open

        def held(file, *args, **kwargs):
            if str(file).endswith(Path(_source_rel(1)).name):
                raise PermissionError(13, 'in use', str(file))
            return real(file, *args, **kwargs)

        paths = self.rename()
        with mock.patch('builtins.open', held):
            result = index.update_index(self.root, {}, paths=paths)
        self.assertNotIn(_source_rel(1), result.data['reread'])
        self.assertEqual(self.claims_of_record_1(), before)

    def test_a_folder_that_will_not_open_is_noted_for_a_full_rebuild(self) -> None:
        folder = str(self.root / 'sources')
        real_open, real_scandir = open, os.scandir

        def held(file, *args, **kwargs):
            if str(file).startswith(folder):
                raise PermissionError(13, 'no access', str(file))
            return real_open(file, *args, **kwargs)

        def scandir(path='.'):
            if str(path).startswith(folder):
                raise PermissionError(13, 'no access', str(path))
            return real_scandir(path)

        before = self.claims_of_record_1()
        paths = self.rename()
        with mock.patch('builtins.open', held), mock.patch.object(os, 'scandir', scandir):
            result = index.update_index(self.root, {}, paths=paths)
        self.assertEqual(result.data['deferred'], {'sources/': index.PENDING_UNREADABLE})
        self.assertEqual(self.claims_of_record_1(), before)

    def test_an_index_without_the_list_is_rebuilt_from_the_files(self) -> None:
        conn = sqlite3.connect(str(self.db))
        with conn:
            conn.execute('DROP TABLE names_in_sources')
            conn.execute('DROP TABLE names_in_links')
            conn.execute("UPDATE meta SET value = '26' WHERE key = 'schema_version'")
            conn.execute('PRAGMA user_version = 26')
        conn.close()
        result = index.update_index(self.root, {}, paths=self.rename())
        self.assertIn('another version of the tools', result.data['fallback'])
        assert_matches_full_rebuild(self, self.root, {})

    def test_every_way_of_naming_someone_is_noted(self) -> None:
        conn = sqlite3.connect(str(self.db))
        self.addCleanup(conn.close)
        named = {r[0] for r in conn.execute(
            'SELECT name FROM names_in_sources WHERE source_id = ?', (_rid('s', 1),))}
        self.assertEqual(named, {
            'test4 hartley', _rid('p', 4), _rid('p', 5),   # with brackets, by id
            'test6 hartley', _rid('p', 6),                 # without brackets
            'test7 hartley', _rid('p', 7)})
        self.assertEqual(
            conn.execute('SELECT name FROM names_in_links WHERE path = ? ORDER BY name',
                         (index._native(_source_rel(1)),)).fetchall(),
            # The claims are part of the file's text, so their links count too.
            [('record-1',), ('test4 hartley',), ('test7 hartley',)])


class ChangedNamesTests(unittest.TestCase):
    """`_changed_meanings` and `AliasLookup` against the map of every name."""

    def test_the_answers_are_the_whole_maps(self) -> None:
        import random
        rng = random.Random(7)
        names = ['ann', 'bob', 'cara', 'dan', 'fairview', 'eve']
        records = [_rid(kind, n) for kind in 'pls' for n in range(4)]
        for _round in range(300):
            conn = sqlite3.connect(':memory:')
            conn.executescript(index._DDL)

            def give_names(ids) -> None:
                conn.executemany(
                    'INSERT INTO aliases VALUES (?,?,?)',
                    [(name, rid, 'name') for rid in ids
                     for name in rng.sample(names, rng.randint(0, 3))])

            give_names(records)
            conn.execute("INSERT INTO aliases VALUES ('ann', ?, 'claim')", (records[0],))
            touched = rng.sample(records, rng.randint(1, 6))
            kinds = rng.choice([None, ('P', 'L')])
            before = index._names_of(conn, touched[1:])   # the first one is new
            conn.execute('DELETE FROM aliases WHERE canonical_id = ?', (touched[0],))
            maps = []
            for step in range(2):
                conn.execute("DELETE FROM aliases WHERE kind = 'claim'")
                maps.append(_lib.resolve_map_from_aliases(conn, kinds))
                if step == 0:
                    conn.executemany('DELETE FROM aliases WHERE canonical_id = ?',
                                     [(rid,) for rid in touched])
                    give_names(touched)
            want = {name for name in names if maps[0].get(name) != maps[1].get(name)}
            self.assertEqual(index._changed_meanings(
                conn, before, index._names_of(conn, touched), kinds), want)
            lookup = _lib.AliasLookup(conn, kinds)
            self.assertEqual({n: lookup.get(n) for n in names},
                             {n: maps[1].get(n) for n in names})
            conn.close()


class MixedChangesTests(unittest.TestCase):
    """One change after another on the same index, each one read by the quick
    update alone. After each, every table is what a full rebuild (into a
    folder of its own, so the quick index is never repaired by it) writes."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / 'archive'
        make_archive(self.root, 8)
        index.build_index(self.root, {})
        self._clock = 1_700_000_100

    def write(self, rel: str, text: str) -> None:
        self._clock += 10   # a time of its own, so `--changed` sees each edit
        _write(self.root, rel, text)
        os.utime(self.root / rel, (self._clock, self._clock))

    def edit(self, rel: str, *pairs: tuple[str, str]) -> None:
        text = (self.root / rel).read_text(encoding='utf-8')
        for old, new in pairs:
            self.assertIn(old, text)
            text = text.replace(old, new)
        self.write(rel, text)

    def check(self, what: str) -> None:
        with self.subTest(what):
            result = index.update_index(self.root, {}, changed=True)
            self.assertIsNone(result.data.get('fallback'))
            self.assertFalse(result.data.get('nothing'), 'the change was not seen')
            self.assert_same_as_rebuild()

    def assert_same_as_rebuild(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            index.build_index(self.root, {}, cache_dir=Path(tmp))
            want = index_table_rows(Path(tmp) / 'index.sqlite')
        got = index_table_rows(self.root / '.cache' / 'index.sqlite')
        for rows in (got, want):   # `roots` and the warnings list are compared elsewhere
            rows.pop('meta')
        self.assertFalse(index_differences(got, want))

    def ties(self, person: int) -> set[tuple]:
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        try:
            return set(conn.execute('SELECT rel, other_id, date_end FROM relationships '
                                    'WHERE person_id = ?', (_rid('p', person),)))
        finally:
            conn.close()

    def test_family_facts_come_and_go(self) -> None:
        source, other = _source_rel(2), _source_rel(3)
        self.assertEqual(self.ties(9), {('child', _rid('p', 8), '1900-12-31'),
                                        ('spouse', _rid('p', 10), '1950-01-01')})
        # A birth taken back, then accepted again.
        birth = ('type: birth', 'type: birth\n  negated: true')
        self.edit(source, birth)
        self.check('a birth taken back')
        self.assertEqual(self.ties(8), set())
        self.edit(source, birth[::-1])
        self.check('the birth accepted again')
        # A death in another record ends the marriage; removed, it opens again.
        self.edit(other, (f"persons: [{_rid('p', 13)}]\n  date: 1950",
                          f"persons: [{_rid('p', 10)}]\n  date: 1920"))
        self.check('the husband died earlier, says another record')
        self.assertIn(('spouse', _rid('p', 10), '1920-01-01'), self.ties(9))
        self.edit(source, ('type: death', 'type: residence'))
        self.check('her own death is a mistake')
        self.assertIn(('spouse', _rid('p', 10), '1920-01-01'), self.ties(9))
        (self.root / other).unlink()
        self.check('the other record is deleted')
        self.assertIn(('spouse', _rid('p', 10), None), self.ties(9))
        # A second marriage, whose death certificate is in the first record.
        self.write(_source_rel(20), _source_text(20).replace(_rid('p', 81), _rid('p', 9))
                   .replace(_rid('p', 82), _rid('p', 11)))
        self.edit(source, ('type: residence\n  persons: [' + _rid('p', 9),
                           'type: death\n  persons: [' + _rid('p', 9)))
        self.check('a second marriage')
        self.write(_source_rel(21), _source_text(21).replace('type: marriage', 'type: divorce')
                   .replace(_rid('p', 85), _rid('p', 9)).replace(_rid('p', 86), _rid('p', 10))
                   .replace('date: 1899', 'date: 1905'))
        self.check('a divorce ends the first only')
        self.assertIn(('spouse', _rid('p', 10), '1905-01-01'), self.ties(9))
        self.assertIn(('spouse', _rid('p', 11), '1950-01-01'), self.ties(9))

    def test_links_to_claims_come_and_go(self) -> None:
        note, claim = 'notes/reading.md', _rid('c', 9)
        self.write(note, f'A marriage: [[{claim}]].\n')
        self.check('a note cites a claim')
        self.edit(_source_rel(2), (f'id: {claim}', f"id: {_rid('c', 900)}"))
        self.check('the claim is gone')
        self.edit(_source_rel(3), (f"id: {_rid('c', 13)}", f'id: {claim}'))
        self.check('another record holds the claim now')
        (self.root / note).unlink()
        self.check('the note is gone')

    def test_records_come_change_and_go(self) -> None:
        self.write(_source_rel(20), _source_text(20))
        self.check('a new record')
        self.edit(_source_rel(20), ('Record 20', 'The twentieth record'),
                  ('persons: [' + _rid('p', 81) + ']', 'persons: [' + _rid('p', 4) + ']'))
        self.check('an edited record')
        os.replace(self.root / _source_rel(20),
                   self.root / f'sources/renamed_{_rid("s", 20)}.md')
        self.check('a record filed under another name')
        aside = self.root / 'set-aside' / 'record-3.md'
        aside.parent.mkdir()
        os.replace(self.root / _source_rel(3), aside)
        self.check('a record set aside')
        os.replace(aside, self.root / _source_rel(3))
        self.check('the record put back')
        (self.root / _source_rel(4)).unlink()
        self.check('a deleted record')

    def test_names_change_hands(self) -> None:
        anna = _person_rel(8)   # named in record 2, by name and by id
        self.edit(anna, ('name: Test8 Hartley', 'name: Anna Hartley'))
        self.check('a person renamed: record 2 still has the old name')
        self.edit(anna, ('tier: stub', 'tier: stub\nalso_known_as: [Test8 Hartley, Nan]'))
        self.check('the old name added as another name')
        self.edit(_person_rel(10), ('name: Test10 Hartley', 'name: Thomas Hartley'))
        self.check('a name written without brackets no longer leads anywhere')
        self.edit(_source_rel(2), ('Test10 Hartley', 'Thomas Hartley'))
        self.check('the record follows, still without brackets')
        self.write(_person_rel(70), f'---\nid: {_rid("p", 70)}\nname: Thomas Hartley\n'
                                    'living: false\n---\n')
        self.check('two people with one name')
        self.edit(_person_rel(70), ('living: false', 'living: false\nstatus: merged\n'
                                    f'merged_into: {_rid("p", 10)}'))
        self.check('one merged into the other')
        self.edit(_person_rel(9), ('living: false', 'living: false\nstatus: merged\n'
                                   f'merged_into: {_rid("p", 10)}'))
        self.check('a person named by id alone merged into another')
        (self.root / _person_rel(10)).unlink()
        self.check('the person they were merged into deleted')

    def test_a_name_in_a_note_a_place_and_another_record(self) -> None:
        self.write('places/places.yaml', f'- {{id: {_rid("l", 1)}, name: Fairview}}\n')
        self.edit(_source_rel(2), ('type: residence', 'type: residence\n  place: Fairview'),
                  ('created:', 'places: ["[[Fairview]]"]\ncreated:'))
        self.write('notes/walk.md', 'From [[Fairview]] with [[test8 hartley|Anna]] and '
                                    '[[record-3]] to [[Test\u00e9 Hartley]].\n')
        self.check('a place, and a note')
        self.write('places/places.yaml',
                   f'- {{id: {_rid("l", 1)}, name: Fair View, alt_names: [Old Fairview]}}\n')
        self.check('the place renamed')
        self.write('places/places.yaml',
                   f'- {{id: {_rid("l", 1)}, name: Fair View, alt_names: [Fairview]}}\n')
        self.check('its old name kept as another name')
        self.edit(_source_rel(3), ('record-3]\n', 'letter-3]\n'))
        self.check("a record's own name changed")
        self.edit(_person_rel(8), ('name: Test8 Hartley', 'name: Test\u00e9 Hartley'))
        self.check('a person takes the name the note already used')
        os.replace(self.root / _person_rel(8), self.root / _person_rel(8).replace('test8', 'teste'))
        self.check('and their file is renamed')

    def test_an_event_and_a_transcript(self) -> None:
        event = f'events/wedding_{_rid("e", 1)}.md'
        self.write(event, f"""---
id: {_rid('e', 1)}
title: The Hartley wedding
kind: wedding
date: 1899
subjects: ["[[Test9 Hartley]]", {_rid('p', 10)}]
people: ["[[Test8 Hartley]]"]
claims: ["[[{_rid('c', 9)}]]"]
created: 2026-12-04
---

## Story
[[Test11 Hartley]] played the fiddle.
""")
        self.check('a new event')
        self.edit(_source_rel(2), ('type: marriage\n  persons: [' + _rid('p', 9),
                                   'type: marriage\n  persons: [' + _rid('p', 12)))
        self.check('a claim of the event names someone else')
        self.edit(event, ('played the fiddle', 'sang'))
        self.check('the story changed')
        self.write('documents/letter.txt', 'Dear sister, the harvest is in.')
        self.edit(_source_rel(5), ('created: 2026-12-04', 'created: 2026-12-04\n'
                                   'files:\n  - {file: documents/letter.txt, role: transcript}'))
        self.check('a transcript attached')
        self.write('documents/letter.txt', 'Dear sister, the harvest failed.')
        self.edit(_source_rel(5), ('title: Record 5', 'title: Letter 5'))
        self.check('the transcript corrected')
        (self.root / event).unlink()
        self.check('the event deleted')


class FileNameTests(unittest.TestCase):
    """Reading and sorting the names of a folder without a Path for each."""

    NAMES = ('hartley__thomas_p-de957bcda1.md', 'Hartley__Ann_timeline_P-DE957BCDA1.MD',
             'cole__margaret_a_research_p-cd795c61e0.md', 'letter-b_s-9w8v7t6s5r.pdf',
             'letter_s-9w8v7t6s5r', '_TEMPLATE.person.md', '.hidden', 'notes.v2_s-9w8v7t6s5r.md',
             'plain.md', 'wedding_e-9w8v7t6s5r.md')

    def test_a_file_name_is_read_without_making_a_path(self) -> None:
        want = [_lib.parse_filename(Path('people') / 'a.b' / name) for name in self.NAMES]
        self.assertEqual(sum(w is None for w in want), 3)
        with mock.patch.object(_lib, 'Path', side_effect=AssertionError('a Path was made')):
            for front in ('', 'people/a.b/', os.path.join('people', 'a.b', '')):
                self.assertEqual([_lib.parse_filename(front + n) for n in self.NAMES], want)

    def test_the_names_sort_as_paths_do(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for rel in ('b.md', 'a/z.md', 'a-b/c.md', 'a b/c.md', 'a.md', 'B/x.md', 'a/b/c.md',
                        'a/B.md', 'a/b c.md', '\u00e9/a.md', 'a/_x.md', 'Z.md'):
                _write(root, rel, '')
            walked = sorted(_lib.walk_files(root, suffix='.md'))
            self.assertEqual(len(walked), 12)
            for scan in (_lib._scan_md_entries(root),
                         _lib._scan_entries(str(root), lambda name: name.endswith('.md'))):
                self.assertEqual([Path(item[1].path) for item in
                                  sorted(scan, key=_lib._entry_order)], walked)


if __name__ == '__main__':
    unittest.main()
