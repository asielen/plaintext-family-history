"""
A new record or an accepted fact costs the same in a small archive and in a
large one.

`fha person new`, `fha claim new`, `fha claim c-... --status accepted` and `fha
process` need to know that an id is free, or in which file a fact stands. The
search index answers both (TOOLING §4 and §3b). These tests count the folders
listed and the files opened, never the time, on an archive and on one three
times as large. The rest of the file holds the answers to what a walk of the
whole tree gives: when the index is missing, damaged, locked or of another
schema, when it is behind, and when two files hold one id.
"""

from __future__ import annotations

import contextlib
import io
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import _lib  # noqa: E402
import claim  # noqa: E402
import confirm  # noqa: E402
import fha  # noqa: E402
import index  # noqa: E402
import process  # noqa: E402
from _lib import ids_in_use, locate_claim_records, mint_ids, record_claims_by_id  # noqa: E402

SMALL, LARGE = 8, 24
_HOUR_AGO = 1_700_000_000


def _rid(kind: str, n: int) -> str:
    return f'{kind}-{n:08d}zz'


def _write(root: Path, rel: str, text: str, *, old: bool = True) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode('utf-8'))
    if old:
        os.utime(path, (_HOUR_AGO, _HOUR_AGO))
    return path


def _source_rel(n: int, folder: str | None = None) -> str:
    return f'sources/other/{folder or f"box-{n}"}/record-{n}_{_rid("s", n)}.md'


def _claim_item(n: int) -> str:
    return (f'- id: {_rid("c", n)}\n  type: residence\n  persons: ["{_rid("p", n)}"]\n'
            f'  value: Lived in Fairview, house {n}\n  date: 1910\n  status: suggested\n'
            '  confidence: medium\n')


def _source_text(n: int, *claims: int) -> str:
    items = ''.join(_claim_item(c) for c in claims)
    return (f'---\nid: {_rid("s", n)}\ntitle: Record {n}\nsource_type: other\n'
            f'people: ["{_rid("p", n)}"]\ncreated: 2026-12-04\n---\n\n'
            f'## Claims\n```yaml\n{items}```\n\n## Notes\nNothing more.\n')


def make_archive(root: Path, records: int) -> None:
    """`records` sources of one fact each, every one in a folder of its own,
    with the person it is about, and an inbox of five letters."""
    _write(root, 'fha.yaml', 'name: Test\n')
    _write(root, 'places/places.yaml', '[]\n')
    for n in range(records):
        _write(root, f'people/couple-{n}/hartley__test{n}_{_rid("p", n)}.md',
               f'---\nid: {_rid("p", n)}\nname: Test{n} Hartley\nliving: false\n---\n\n'
               f'# Test{n} Hartley\n')
        _write(root, _source_rel(n), _source_text(n, n))
    _write(root, 'notes/research-log.md', 'Asked about [[p-00000000yy]].\n')
    for n in range(5):
        _write(root, f'inbox/letter-{n}.txt', f'Letter {n}, to Sam Hartley\n')


def _run(root: Path, *argv: str) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        rc = fha.main([*argv, '--root', str(root)])
    return rc, out.getvalue()


# ── Counting ─────────────────────────────────────────────────────────────────

# What still looks through all record folders, by the function that lists
# them. The update of the index makes the first two: `record_freshness_snapshot`
# finds files changed by hand, `files_declaring` a second file with the same id.
# When an update needs both for sources/, one listing serves both. The third
# is the look for copies of what is being filed. The other two look through
# people/ alone.
STAYS = {'record_freshness_snapshot', 'files_declaring', 'source_record_path_manifest',
         'find_people_by_name',     # is there a person of this name already?
         'find_person_record_path'}     # does the person a fact names exist?


class _Watch:
    """The folders listed and files opened under one archive, by Python's own
    audit events, whichever function asked."""
    active: '_Watch | None' = None
    hooked = False

    def __init__(self, root: Path):
        self.root = os.path.abspath(root) + os.sep
        self.listed: list[tuple[str, set[str]]] = []
        self.opened: list[str] = []

    @classmethod
    def hook(cls, event: str, args: tuple) -> None:
        watch = cls.active
        if watch is None or event not in ('os.scandir', 'os.listdir', 'open'):
            return
        if not isinstance(args[0], (str, os.PathLike)):
            return
        path = os.path.abspath(os.fspath(args[0])) + os.sep
        if not path.startswith(watch.root):
            return
        rel = path[len(watch.root):].strip(os.sep).replace(os.sep, '/')
        if event == 'open':
            watch.opened.append(rel)
            return
        callers, frame = set(), sys._getframe(1)
        while frame is not None:
            callers.add(frame.f_code.co_name)
            frame = frame.f_back
        watch.listed.append((rel, callers))

    def __enter__(self) -> '_Watch':
        if not _Watch.hooked:       # an audit hook cannot be taken out again
            sys.addaudithook(_Watch.hook)
            _Watch.hooked = True
        _Watch.active = self
        return self

    def __exit__(self, *_exc) -> None:
        _Watch.active = None

    def walks(self, folder: str) -> list[set[str]]:
        # (On Windows and on a Mac the log for `fha undo` lists the one folder of a file that changes,
        # to learn how its name is spelled. That is no walk.)
        return [callers for rel, callers in self.listed if rel == folder and '_as_spelled' not in callers]

    def counts(self) -> dict[str, int]:
        return {'listed': sum(not callers & STAYS for _rel, callers in self.listed),
                'opened': sum(rel.endswith(('.md', '.yaml', '.txt')) for rel in self.opened),
                'id_scan': sum(rel.endswith('id_scan.json') for rel in self.opened)}


class CostTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.template: dict[int, Path] = {}
        for size in (SMALL, LARGE):
            root = Path(cls._tmp.name).resolve() / f'template-{size}'
            make_archive(root, size)
            index.build_index(root, {})
            # What earlier commands leave noted about each file.
            for top in ('people', 'sources'):
                index._files_declaring(root, top, ['s-0000000000'])
            cls.template[size] = root

    def cost(self, *argv: str, sources: int, people: int) -> None:
        """Run the command on both archives: the counts are equal, and the
        walks of sources/ and people/ that stay are as many as said."""
        counts = {}
        with tempfile.TemporaryDirectory() as tmp:
            for size, template in self.template.items():
                root = Path(tmp).resolve() / str(size)
                shutil.copytree(template, root)
                # The kept names of the people go by when each file was made here.
                _lib.find_people_by_name(root, ['Nobody Hartley'])
                with contextlib.chdir(root), _Watch(root) as watch:
                    rc, out = _run(root, *argv)
                self.assertIn(rc, (0, 1), out)
                counts[size] = watch.counts()
                self.assertEqual(counts[size]['id_scan'], 0)
                self.assertEqual((len(watch.walks('sources/other/box-3')),
                                  len(watch.walks('people/couple-3'))), (sources, people))
        self.assertEqual(counts[SMALL], counts[LARGE])

    def test_a_new_person(self) -> None:
        self.cost('person', 'new', 'Sam Hartley', sources=0, people=2)

    def test_a_new_fact(self) -> None:
        self.cost('claim', 'new', '--source', _rid('s', 3), '--type', 'residence',
                  '--value', 'Lived in Millbrook', '--persons', _rid('p', 3),
                  sources=1, people=1)

    def test_an_accepted_fact(self) -> None:
        self.cost('claim', _rid('c', 3), '--status', 'accepted', sources=1, people=0)

    def test_one_filed_document(self) -> None:
        # The second walk is the look for a copy that he has already, as in a pile.
        self.cost('process', 'inbox/letter-0.txt', '--type', 'letter', sources=2, people=1)

    def test_a_pile_of_five(self) -> None:
        self.cost('process', *(f'inbox/letter-{n}.txt' for n in range(5)), '--type', 'letter',
                  '--yes', sources=2, people=1)

    def test_a_long_list_of_facts_lists_no_folder(self) -> None:
        root = self.template[LARGE]
        wanted = [_rid('c', n) for n in range(LARGE)]
        with mock.patch.object(_lib, '_CLAIM_SCAN_MANY', 5), _Watch(root) as watch:
            found = locate_claim_records(root, wanted)
        self.assertEqual((len(found), watch.listed), (LARGE, []))
        self.assertEqual(sum(rel.endswith('.md') for rel in watch.opened), 2 * LARGE)

    def test_every_lookup_uses_an_index_of_the_table(self) -> None:
        conn = sqlite3.connect(self.template[SMALL] / '.cache' / 'index.sqlite')
        self.addCleanup(conn.close)
        columns = {*_lib._ID_COLUMNS_ANY_KIND, *(c for cs in _lib._ID_COLUMNS.values() for c in cs)}
        asked = [f'SELECT 1 FROM {t} WHERE {c} = ? LIMIT 1' for t, c in sorted(columns)]
        asked += [q for qs in _lib._ID_FILE_QUERIES.values() for q in qs]
        asked += _lib._ID_FILE_QUERIES_ANY_KIND
        for sql in asked:
            for row in conn.execute(f'EXPLAIN QUERY PLAN {sql}', ('p-0',)):
                self.assertTrue(row[3].startswith('SEARCH'), f'{sql}: {row[3]}')


# ── The same answers as a walk ───────────────────────────────────────────────

class ArchiveCase(unittest.TestCase):

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / 'archive'
        make_archive(self.root, 4)
        self.db = self.root / '.cache' / 'index.sqlite'

    def build(self) -> None:
        index.build_index(self.root, {})

    def draw(self, kind: str, *ids: str) -> str:
        """What `mint_ids` gives when these are the next ids drawn."""
        draws = iter(ids)
        with mock.patch.object(_lib, '_mint_candidate', lambda _prefix: next(draws)):
            return mint_ids(kind, 1, self.root)[0]

    def no_walk(self):
        return mock.patch.object(_lib, 'scan_ids_in_tree',
                                 side_effect=AssertionError('walked the tree'))


class NewIdTests(ArchiveCase):

    def test_an_id_the_index_knows_is_not_given_out(self) -> None:
        _write(self.root, 'notes/questions.md',
               'See [[s-00000000yy]], [[c-00000000yy]], [[l-00000000yy]], [[h-00000000yy]] '
               'and [[e-00000000yy]].\n')
        # Set aside, and still named in a note.
        gone = _write(self.root, 'set-aside/2026-12-14_pryor/people/pryor__edwin_p-00000000xx.md',
                      '---\nid: p-00000000xx\nname: Edwin Pryor\n---\n')
        _write(self.root, 'notes/pryor.md', 'Once linked to [[p-00000000xx]].\n')
        self.build()
        with self.no_walk():
            for kind in 'SCLHEP':
                k = kind.lower()
                self.assertEqual(self.draw(kind, f'{k}-00000000yy', f'{k}-00000000vv'),
                                 f'{k}-00000000vv')
            for kind in 'PSC':
                k = kind.lower()
                self.assertEqual(self.draw(kind, _rid(k, 2), f'{k}-00000000vv'),
                                 f'{k}-00000000vv')
            self.assertEqual(self.draw('P', gone.stem[-12:], 'p-00000000vv'), 'p-00000000vv')

    def test_one_id_drawn_twice_is_given_once(self) -> None:
        self.build()
        draws = iter(['s-00000000vv', 's-00000000vv', 's-00000000ww'])
        with mock.patch.object(_lib, '_mint_candidate', lambda _prefix: next(draws)):
            self.assertEqual(mint_ids('S', 2, self.root), ['s-00000000vv', 's-00000000ww'])

    def test_a_run_remembers_what_it_gave(self) -> None:
        self.build()
        used = _lib.IdsInUse(self.root)
        draws = iter(['s-00000000vv', 's-00000000vv', 's-00000000ww'])
        with mock.patch.object(_lib, '_mint_candidate', lambda _prefix: next(draws)):
            self.assertEqual([mint_ids('S', 1, self.root, used)[0] for _ in range(2)],
                             ['s-00000000vv', 's-00000000ww'])


class HandedOverIdTests(ArchiveCase):

    def new_claim(self, cid: str):
        return claim.run_claim_new(self.root, source_id=_rid('s', 1), claim_type='residence',
                                   value='Lived in Millbrook', persons=[_rid('p', 1)],
                                   claim_id=cid, dry_run=True)

    def test_in_use_anywhere_is_refused(self) -> None:
        """The last five stand where a current index never looks."""
        _write(self.root, 'notes/questions.md', 'See [[c-00000000yy]].\n')
        _write(self.root, 'inbox/note.md', 'c-0000000a11\n')
        _write(self.root, 'set-aside/2026-12-14_pryor/sources/x.md', '- id: c-0000000a22\n')
        _write(self.root, 'documents/tape.txt', 'c-0000000a33\n')
        _write(self.root, 'fha.yaml', 'name: Test\n# c-0000000a44\n')
        _write(self.root, 'START_HERE.md', 'c-0000000a55\n')
        self.build()
        for cid in (_rid('c', 2), 'c-00000000yy', *(f'c-0000000a{n}{n}' for n in range(1, 6))):
            with self.subTest(cid):
                self.assertEqual(self.new_claim(cid).data['status'], 'refused')
        self.assertEqual(self.new_claim('c-00000000vv').data['status'], 'ok')

    def test_one_the_index_knows_is_refused_without_a_walk(self) -> None:
        self.build()
        with self.no_walk():
            self.assertEqual(self.new_claim(_rid('c', 2)).data['status'], 'refused')
            with self.assertRaises(process.ProcessError):
                process._mint_one_source_id(self.root, _rid('s', 2))

    def test_written_a_second_ago_by_another_program_is_refused(self) -> None:
        self.build()
        path = self.root / _source_rel(2)
        path.write_text(_source_text(2, 2) + '\nSee c-00000000vv and s-00000000vv.\n',
                        encoding='utf-8')
        self.assertEqual(self.new_claim('c-00000000vv').data['status'], 'refused')
        with self.assertRaises(process.ProcessError):
            process._mint_one_source_id(self.root, 's-00000000vv')

    def test_an_id_no_longer_in_any_file_is_free_whatever_the_index_says(self) -> None:
        self.build()
        (self.root / _source_rel(2)).unlink()
        self.assertEqual(ids_in_use(self.root, [_rid('c', 2)]), set())

    def test_an_id_edited_out_of_a_file_that_remains_is_free(self) -> None:
        self.build()
        _write(self.root, _source_rel(2), _source_text(2), old=False)
        self.assertEqual(ids_in_use(self.root, [_rid('c', 2)]), set())
        self.assertEqual(self.new_claim(_rid('c', 2)).data['status'], 'ok')

    def test_a_discovery_refers_only_to_what_exists(self) -> None:
        self.build()

        def refer(ref: str) -> bool:
            return confirm.run_add_discovery(self.root, text='Found', refs=[ref],
                                             dry_run=True).ok
        with self.no_walk():
            self.assertTrue(refer(_rid('s', 2)))
            self.assertTrue(refer(_rid('p', 2)))
        self.assertFalse(refer('s-00000000vv'))
        (self.root / _source_rel(2)).unlink()
        self.assertFalse(refer(_rid('s', 2)))
        _write(self.root, 'sources/new_s-00000000vv.md', '---\nid: s-00000000vv\n---\n')
        self.assertTrue(refer('s-00000000vv'))


class NoUsableIndexTests(ArchiveCase):
    """Every answer comes from the files, as if there were no index."""

    def answers(self) -> None:
        self.assertIsNone(_lib._ids_the_index_knows(self.root, ['p-00000000yy']))
        # A mention nobody has indexed, which only the walk can find.
        _write(self.root, 'notes/late.md', 'c-0000000zzz\n', old=False)
        self.assertEqual(self.draw('C', 'c-0000000zzz', _rid('c', 1), 'c-00000000vv'),
                         'c-00000000vv')
        self.assertEqual(ids_in_use(self.root, ['c-0000000zzz', 'c-00000000vv']),
                         {'c-0000000zzz'})
        found = locate_claim_records(self.root, [_rid('c', 1), 'c-00000000vv'])
        self.assertEqual({cid: path for cid, (path, _c) in found.items()},
                         {_rid('c', 1): self.root / _source_rel(1)})
        self.assertEqual(_lib.locate_source_record(self.root, _rid('s', 1)),
                         self.root / _source_rel(1))

    def test_missing(self) -> None:
        self.answers()
        self.assertFalse(self.db.exists())

    def test_damaged(self) -> None:
        self.build()
        self.db.write_bytes(b'not a database' * 100)
        self.answers()

    def test_damaged_past_the_first_pages(self) -> None:
        self.build()
        with contextlib.closing(sqlite3.connect(self.db)) as conn:
            size = conn.execute('PRAGMA page_size').fetchone()[0]
            page = conn.execute("SELECT rootpage FROM sqlite_master "
                                "WHERE name = 'idx_citations_token'").fetchone()[0]
        data = bytearray(self.db.read_bytes())
        data[(page - 1) * size:page * size] = b'\xff' * size
        self.db.write_bytes(data)
        self.answers()

    def test_another_schema(self) -> None:
        self.build()
        with contextlib.closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("UPDATE meta SET value = '1' WHERE key = ?", (_lib.CACHE_SCHEMA_KEY,))
        self.answers()

    def test_locked(self) -> None:
        self.build()
        conn = sqlite3.connect(self.db, isolation_level=None)
        self.addCleanup(conn.close)
        conn.execute('PRAGMA journal_mode=DELETE')
        conn.execute('BEGIN EXCLUSIVE')
        with mock.patch.object(_lib, '_INDEX_LOOKUP_WAIT_SECONDS', 0.05):
            self.answers()

    def test_a_pile_without_an_index_walks_the_tree_once(self) -> None:
        with mock.patch.object(_lib, 'scan_ids_in_tree', wraps=_lib.scan_ids_in_tree) as walks, \
                contextlib.chdir(self.root):
            rc, out = _run(self.root, 'process', *(f'inbox/letter-{n}.txt' for n in range(5)),
                           '--type', 'letter', '--yes')
        self.assertEqual((rc, walks.call_count), (0, 1), out)


class WhereAFactStandsTests(ArchiveCase):

    def accept(self, cid: str) -> None:
        rc, out = _run(self.root, 'claim', cid, '--status', 'accepted')
        self.assertIn(rc, (0, 1), out)

    def status(self, rel: str, cid: str) -> str:
        return str(record_claims_by_id(self.root / rel)[cid]['status'])

    def test_moved_by_hand_to_another_source_since_the_last_index(self) -> None:
        self.build()
        cid = _rid('c', 1)
        _write(self.root, _source_rel(1), _source_text(1), old=False)
        _write(self.root, _source_rel(2), _source_text(2, 2, 1), old=False)
        before = (self.root / _source_rel(1)).read_bytes()
        self.accept(cid)
        self.assertEqual(self.status(_source_rel(2), cid), 'accepted')
        self.assertEqual((self.root / _source_rel(1)).read_bytes(), before)

    def test_the_file_moved_since_the_last_index(self) -> None:
        self.build()
        new = self.root / _source_rel(1, 'elsewhere')
        new.parent.mkdir()
        (self.root / _source_rel(1)).rename(new)
        self.assertEqual(_lib.locate_source_record(self.root, _rid('s', 1)), new)
        self.accept(_rid('c', 1))
        self.assertEqual(self.status(_source_rel(1, 'elsewhere'), _rid('c', 1)), 'accepted')

    def test_only_a_note_still_names_it(self) -> None:
        self.build()
        _write(self.root, _source_rel(1), _source_text(1) + f'\nSee [[{_rid("c", 1)}]].\n',
               old=False)
        self.assertEqual(locate_claim_records(self.root, [_rid('c', 1)]), {})

    def named(self, cid: str) -> Path:
        """The source file the index names for a fact."""
        with contextlib.closing(sqlite3.connect(self.db)) as conn:
            return self.root / conn.execute(
                'SELECT s.path FROM claims c JOIN sources s ON s.id = c.source_id '
                'WHERE c.id = ?', (cid,)).fetchone()[0]

    def test_a_fact_in_two_files_gives_the_one_the_index_names(self) -> None:
        """Pasted into another source, which stands first by path."""
        cid, pasted = _rid('c', 3), self.root / _source_rel(0)
        self.build()
        _write(self.root, _source_rel(0), _source_text(0, 0, 3), old=False)
        index.update_index(self.root, {}, paths=[pasted], allow_full_rebuild=False)
        self.assertEqual(self.named(cid), self.root / _source_rel(3))
        self.assertEqual(locate_claim_records(self.root, [cid])[cid][0], self.named(cid))
        self.build()
        self.assertEqual(locate_claim_records(self.root, [cid])[cid][0], self.named(cid))

    def test_all_decisions_about_a_copied_source_go_into_one_file(self) -> None:
        """Whichever file name comes first, and after a full rebuild too."""
        for n, name in ((1, 'record-1_{} - Copy.md'), (2, 'a copy of record-2_{}.md')):
            with self.subTest(name):
                a, b = _rid('c', n), _rid('c', n + 10)
                original = _write(self.root, _source_rel(n), _source_text(n, n, n + 10))
                self.build()
                copy = original.with_name(name.format(_rid('s', n)))
                shutil.copy2(original, copy)
                as_copied = copy.read_bytes()
                for cid, status, was in ((a, 'rejected', 'suggested'),
                                         (b, 'rejected', 'suggested'),
                                         (a, 'disputed', 'rejected')):
                    rc, out = _run(self.root, 'claim', cid, '--status', status)
                    self.assertIn(rc, (0, 1), out)
                    self.assertIn(f'{was} -> {status}', out)
                self.build()
                self.accept(b)
                self.assertEqual(copy.read_bytes(), as_copied)
                self.assertEqual((self.status(_source_rel(n), a), self.status(_source_rel(n), b)),
                                 ('disputed', 'accepted'))
                self.assertEqual(_lib.locate_source_record(self.root, _rid('s', n)), original)

    def test_a_full_rebuild_reads_a_new_copy_before_the_original(self) -> None:
        """In whichever order the disk lists the two."""
        self.build()
        original = self.root / _source_rel(3)
        copy = original.with_name('copy.md')
        shutil.copy2(original, copy)
        real = index.walk_files
        for last in (original, copy):
            def walk(*args, last=last, **kwargs):
                return iter(sorted(real(*args, **kwargs), key=lambda p: p == last))
            with self.subTest(last.name), mock.patch.object(index, 'walk_files', walk):
                self.build()
                self.assertEqual(self.named(_rid('c', 3)), original)

    def test_a_waiting_copy_costs_other_facts_nothing(self) -> None:
        self.build()
        original = self.root / _source_rel(3)
        shutil.copy2(original, original.with_name('copy.md'))
        self.accept(_rid('c', 3))
        with _Watch(self.root) as watch:
            found = locate_claim_records(self.root, [_rid('c', n) for n in range(4)])
            source = _lib.locate_source_record(self.root, _rid('s', 1))
        self.assertEqual((len(found), source, watch.listed),
                         (4, self.root / _source_rel(1), []))

    def test_found_in_the_order_of_the_files(self) -> None:
        self.build()
        _write(self.root, _source_rel(0), _source_text(0), old=False)
        _write(self.root, _source_rel(3), _source_text(3, 3, 0), old=False)
        found = locate_claim_records(self.root, [_rid('c', n) for n in (3, 0, 2, 1)])
        paths = [path for path, _claim in found.values()]
        self.assertEqual((len(paths), paths), (4, sorted(paths)))


class TwoProgramsTests(ArchiveCase):

    def test_at_the_same_moment(self) -> None:
        self.build()
        commands = [['person', 'new', 'Sam Hartley'], ['person', 'new', 'Ann Hartley'],
                    ['claim', 'new', '--source', _rid('s', 1), '--type', 'residence',
                     '--value', 'Lived in Millbrook', '--persons', _rid('p', 1)],
                    ['claim', _rid('c', 2), '--status', 'accepted']]
        running = [subprocess.Popen(
            [sys.executable, str(REPO / 'tools' / 'fha.py'), *argv, '--root', str(self.root)],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT) for argv in commands]
        for run in running:
            out, _ = run.communicate(timeout=120)
            self.assertIn(run.returncode, (0, 1), out.decode('utf-8', 'replace'))
        self.assertEqual(len(list((self.root / 'people' / 'stubs').glob('*.md'))), 2)
        self.assertEqual(len(record_claims_by_id(self.root / _source_rel(1))), 2)
        self.assertEqual(str(record_claims_by_id(self.root / _source_rel(2))
                             [_rid('c', 2)]['status']), 'accepted')


if __name__ == '__main__':
    unittest.main()
