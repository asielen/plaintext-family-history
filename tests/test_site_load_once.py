"""
test_site_load_once.py - lookups a site build reads once, not once per page.

A big archive made the build slow because the same question went to the
index (or through the whole photo catalog) for every page. Each answer is now
read once per build and kept on the builder. These tests hold every kept
answer to the query it replaced: the same rows in the same order, for every
key the example archive has and for the awkward ones (upper-case spellings,
accented letters, empty paths, listed twice).
"""

from __future__ import annotations

import datetime
import shutil
import sqlite3
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import index as index_mod  # noqa: E402
import _lib  # noqa: E402
from _lib import load_fha_yaml  # noqa: E402

from fha import _load_site_module  # noqa: E402

site = _load_site_module()

_PHOTO_DDL = '''
CREATE TABLE photos(path TEXT PRIMARY KEY, mtime REAL, size INTEGER, title TEXT, caption TEXT,
  user_comment TEXT, exif_date TEXT, date_pattern TEXT, edtf TEXT, sublocation TEXT, city TEXT,
  state TEXT, country TEXT, gps_lat REAL, gps_lon REAL, source_id TEXT, group_id TEXT,
  is_primary INTEGER DEFAULT 0, variant_copy TEXT, variant_role TEXT, fingerprint TEXT);
CREATE TABLE photo_keywords(path TEXT, keyword TEXT);
CREATE TABLE photo_people(path TEXT, person_ref TEXT);
CREATE TABLE photo_face_regions(path TEXT, name TEXT, region_type TEXT, area_json TEXT);
'''


class _Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.root = Path(cls._tmp.name) / 'archive'
        shutil.copytree(ROOT / 'example-archive', cls.root,
                        ignore=shutil.ignore_patterns('generated', '.cache'))
        cls.cfg = load_fha_yaml(cls.root)
        import contextlib
        import io
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            index_mod.build_index(cls.root, cls.cfg)
        cls.conn = sqlite3.connect(str(cls.root / '.cache' / 'index.sqlite'))
        cls.conn.row_factory = sqlite3.Row
        cls.addClassCleanup(cls.conn.close)

    def builder(self):
        b = site._SiteBuilder(self.conn, self.root, self.cfg, self.root / '.cache' / 'site',
                              linked=False, picture_pool=False)
        self.addCleanup(b.close)
        return b


class SourceFileLookups(_Base):
    """`_sources_listing` and the shared reads of `prepare`."""

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        sid = cls.conn.execute('SELECT id FROM sources LIMIT 1').fetchone()[0]
        sid2 = cls.conn.execute('SELECT id FROM sources LIMIT 1 OFFSET 1').fetchone()[0]
        extra = [(sid, 'Photos/Mixed/Case.JPG'), (sid2, 'photos/mixed/case.jpg'),
                 (sid, 'photos/Été/Café.JPG'), (sid2, ''), (sid2, None),
                 (sid, 'photos/mixed/case.jpg')]
        cls.conn.executemany('INSERT INTO source_files(source_id, path) VALUES (?, ?)', extra)
        cls.conn.commit()

    def sql_listing(self, path):
        return [r[0] for r in self.conn.execute(
            'SELECT source_id FROM source_files WHERE lower(path) = lower(?)', (path,))]

    def test_every_path_and_spelling_answers_as_the_query_did(self):
        b = self.builder()
        paths = [r[0] for r in self.conn.execute('SELECT path FROM source_files')]
        asked = set()
        for p in paths:
            if p is None:
                continue
            asked.update({p, p.upper(), p.lower(), p.title(), p + 'x', p.swapcase()})
        asked.update({'', 'photos/ÉTÉ/CAFÉ.jpg', 'photos/été/café.jpg',
                      'nothing/here.jpg'})
        self.assertGreater(len(asked), 10)
        for p in sorted(asked):
            self.assertEqual(b._sources_listing(p), self.sql_listing(p), p)

    def test_accented_capitals_are_not_folded_the_way_python_would(self):
        b = self.builder()
        # SQLite's lower() leaves an accented capital alone, so this finds nothing.
        self.assertEqual(self.sql_listing('photos/Été/CAFÉ.JPG'), [])
        self.assertEqual(b._sources_listing('photos/Été/CAFÉ.JPG'), [])
        self.assertTrue(b._sources_listing('photos/Été/CAFé.jpg'))

    def test_a_path_listed_twice_keeps_both_in_the_index_order(self):
        b = self.builder()
        got = b._sources_listing('PHOTOS/MIXED/CASE.JPG')
        self.assertEqual(len(got), 3)
        self.assertEqual(got, self.sql_listing('PHOTOS/MIXED/CASE.JPG'))

    def test_rows_are_read_once(self):
        b = self.builder()
        seen = []
        real = b.conn

        class Spy:
            def execute(self_, sql, *a):
                seen.append(sql)
                return real.execute(sql, *a)

            def __getattr__(self_, name):
                return getattr(real, name)
        b.conn = Spy()
        for _ in range(3):
            b._source_file_rows()
            b._claim_sources()
            b._index_survivors()
            b._sources_listing('photos/x.jpg')
        reads = [s for s in seen if 'source_files' in s or 'FROM claims' in s or 'persons' in s]
        self.assertEqual(len([s for s in reads if 'source_files' in s]), 1)
        self.assertEqual(len([s for s in reads if 'FROM claims' in s]), 1)

    def test_shared_reads_match_their_queries(self):
        b = self.builder()
        self.assertEqual(
            b._claim_sources(),
            dict(self.conn.execute('SELECT id, source_id FROM claims WHERE source_id IS NOT NULL')))
        self.assertEqual(
            [tuple(r) for r in b._source_file_rows()],
            [tuple(r) for r in self.conn.execute(
                'SELECT source_id, path FROM source_files WHERE path IS NOT NULL')])
        self.assertEqual(b._index_survivors(), _lib.index_merge_survivors(self.conn))

    def test_a_new_builder_reads_the_index_again(self):
        first = self.builder()
        n = len(first._source_file_rows())
        self.conn.execute("INSERT INTO source_files(source_id, path) VALUES ('s-zzzzzzzzzz', 'later.jpg')")
        self.conn.commit()
        self.addCleanup(lambda: (self.conn.execute(
            "DELETE FROM source_files WHERE path = 'later.jpg'"), self.conn.commit()))
        self.assertEqual(len(first._source_file_rows()), n)
        self.assertEqual(len(self.builder()._source_file_rows()), n + 1)


class KnownAdultWithSurvivors(_Base):
    def test_a_given_survivor_map_answers_as_the_index_read_does(self):
        today = datetime.date(2026, 12, 1)
        survivors = _lib.index_merge_survivors(self.conn)
        for (pid,) in self.conn.execute('SELECT id FROM persons').fetchall():
            for children in (True, False):
                self.assertEqual(
                    _lib.is_known_adult(self.conn, pid, today, count_children=children,
                                        survivors=survivors),
                    _lib.is_known_adult(self.conn, pid, today, count_children=children), pid)

    def test_a_merged_record_birth_still_counts_through_the_map(self):
        c = sqlite3.connect(':memory:')
        c.row_factory = sqlite3.Row
        c.executescript('''
            CREATE TABLE persons(id TEXT PRIMARY KEY, status TEXT, merged_into TEXT, birth TEXT, living TEXT);
            CREATE TABLE claims(id TEXT, type TEXT, date_edtf TEXT, negated INTEGER);
            CREATE TABLE claim_persons(claim_id TEXT, person_id TEXT, role TEXT, position INTEGER);
            CREATE TABLE relationships(person_id TEXT, rel TEXT, other_id TEXT, claim_id TEXT);
            INSERT INTO persons VALUES ('p-aaaaaaaaaa', NULL, NULL, NULL, 'true');
            INSERT INTO persons VALUES ('p-bbbbbbbbbb', 'merged', 'p-aaaaaaaaaa', '1900', 'true');
        ''')
        today = datetime.date(2026, 12, 1)
        survivors = {'p-bbbbbbbbbb': 'p-aaaaaaaaaa'}
        self.assertTrue(_lib.is_known_adult(c, 'p-aaaaaaaaaa', today, survivors=survivors))
        self.assertFalse(_lib.is_known_adult(c, 'p-aaaaaaaaaa', today, survivors={}))

    def test_a_page_build_reads_the_merge_map_once(self):
        b = self.builder()
        with unittest.mock.patch.object(site, 'index_merge_survivors',
                                        wraps=_lib.index_merge_survivors) as spy:
            for _ in range(5):
                b._index_survivors()
        self.assertEqual(spy.call_count, 1)


class PhotoCatalogLookups(_Base):
    """`_related_photo_rows` and `_place_gallery_rows`' source pictures."""

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.photos_file = str(Path(cls._tmp.name) / 'photos.sqlite')
        cls.photos = sqlite3.connect(cls.photos_file)
        cls.photos.row_factory = sqlite3.Row
        cls.photos.executescript(_PHOTO_DDL)
        rows = []
        keywords = []
        people = [r[0] for r in cls.conn.execute('SELECT id FROM persons ORDER BY id LIMIT 3')]
        place = cls.conn.execute('SELECT id FROM places ORDER BY id LIMIT 1').fetchone()[0]
        for i in range(60):
            group = f'g{i % 20:02d}' if i % 7 else None
            source = [None, 'S-AAAAAAAAAA', 's-aaaaaaaaaa', 's-bÉbbbbbbb', 's-bbbbbbbbbb'][i % 5]
            path = f'photos/{(i * 37) % 60:02d}/pic{i}.jpg'
            if i % 11 == 0:
                path = 'MISSING:' + path
            rows.append((path, group, source, f'cap{i}', i % 2))
            if i % 3 == 0:
                keywords.append((path, f'RELATED: {people[(i // 3) % 3]}'))
            if i % 4 == 0:
                keywords.append((path, f'RELATED: {place}'))
            if i % 9 == 0:
                keywords.append((path, 'RELATED: nonsense'))
        cls.photos.executemany(
            'INSERT INTO photos(path, group_id, source_id, caption, is_primary) VALUES (?,?,?,?,?)', rows)
        cls.photos.executemany('INSERT INTO photo_keywords VALUES (?,?)', keywords)
        cls.photos.commit()
        cls.photos.close()
        cls.people = people
        cls.place = place

    def builder(self):
        b = super().builder()
        # The builder closes its catalog with itself: give it its own handle.
        b.photos_conn = sqlite3.connect(self.photos_file)
        b.photos_conn.row_factory = sqlite3.Row
        self.photos = b.photos_conn
        return b

    def old_related(self, b, targets):
        """What `_related_photo_rows` did before: sort every group, test each."""
        wanted = {_lib.normalize_id(str(t)) for t in targets if t}
        if not wanted:
            return []
        by_key = b._catalog_rows_by_key()
        return [r for key, m in sorted(b._photo_marks().items()) if m['related'] & wanted
                for r in by_key.get(key, [])]

    def test_related_rows_match_the_scan_for_every_target(self):
        b = self.builder()
        targets = [*self.people, self.place, 'p-zzzzzzzzzz', 'P-AAAAAAAAAA', '']
        for t in targets:
            self.assertEqual([tuple(r) for r in b._related_photo_rows([t])],
                             [tuple(r) for r in self.old_related(b, [t])], t)
        for combo in ([self.people[0], self.place], self.people, [self.people[0], self.people[0]]):
            self.assertEqual([tuple(r) for r in b._related_photo_rows(combo)],
                             [tuple(r) for r in self.old_related(b, combo)], combo)
        self.assertTrue(b._related_photo_rows([self.place]))

    def test_a_group_tied_to_two_targets_is_listed_once(self):
        b = self.builder()
        both = [self.people[0], self.place]
        rows = b._related_photo_rows(both)
        self.assertEqual([tuple(r) for r in rows], [tuple(r) for r in self.old_related(b, both)])
        paths = [r['path'] for r in rows]
        self.assertEqual(len(paths), len(set(paths)))

    def test_the_index_is_built_once(self):
        b = self.builder()
        with unittest.mock.patch.object(b, '_photo_marks', wraps=b._photo_marks) as spy:
            for t in self.people:
                b._related_photo_rows([t])
        self.assertEqual(spy.call_count, 1)

    def test_place_photo_rows_match_the_lowercase_source_query(self):
        b = self.builder()
        asked = [['s-aaaaaaaaaa'], ['s-bbbbbbbbbb'], ['s-aaaaaaaaaa', 's-bbbbbbbbbb'],
                 ['s-bébbbbbbb'], ['s-bÉbbbbbbb'], ['s-nothing'], ['S-AAAAAAAAAA']]
        for sources in asked:
            wanted = sorted({str(s).lower() for s in sources if s})
            marks = ','.join('?' * len(wanted))
            expect = self.photos.execute(
                'SELECT DISTINCT group_id, path, caption, is_primary, source_id FROM photos '
                f'WHERE lower(source_id) IN ({marks}) AND path NOT LIKE ? ORDER BY path',
                (*wanted, 'MISSING:%')).fetchall()
            with unittest.mock.patch.object(b, '_place_photo_sources', return_value=sources), \
                    unittest.mock.patch.object(b, '_related_photo_rows', return_value=[]):
                got = b._place_gallery_rows('l-aaaaaaaaaa', scope=['l-aaaaaaaaaa'], claim_rows=[])
            self.assertEqual([tuple(r) for r in got], [tuple(r) for r in expect], sources)
            self.assertEqual([r.keys() for r in got], [r.keys() for r in expect])


class FiledFileChecks(_Base):
    """`_source_file_keys`: only the listed files that could match are looked up."""

    def test_a_photo_a_source_lists_is_found_without_resolving_the_others(self):
        b = self.builder()
        listed = ['photos/a/one.jpg', 'photos/b/Two.JPG', 'photos/c/three.jpg']
        for rel in listed:
            f = self.root / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(b'x')
        self.addCleanup(lambda: [(self.root / r).unlink(missing_ok=True) for r in listed])
        b._source_files_spelled = {r.lower() for r in listed}
        b._source_files_rows = list(listed)
        for r in listed:
            b._source_files_by_name.setdefault(Path(r).name.lower(), []).append(r)
        _spelled, is_listed = b._source_file_keys()
        calls = []
        real = site.resolve_path

        def spy(p, *a, **k):
            calls.append(p)
            return real(p, *a, **k)
        with unittest.mock.patch.object(site, 'resolve_path', spy):
            # Named as written: on a case-sensitive disk (Linux CI) a
            # differently-cased name is another file.
            canon = b._canonical_file(self.root / 'photos/b/Two.JPG')
            self.assertTrue(is_listed(canon))
            self.assertEqual(calls, ['photos/b/Two.JPG'])
            other = b._canonical_file(self.root / 'photos/c/three.jpg')
            self.assertTrue(is_listed(other))
            self.assertFalse(is_listed(canon + '.nothere'))
            self.assertEqual(len(calls), 2)
            self.assertTrue(is_listed(canon))
            self.assertEqual(len(calls), 2)       # remembered

    def test_the_answer_matches_resolving_every_listed_file(self):
        b = self.builder()
        spelled, is_listed = b._source_file_keys()
        everything = set()
        for r in b._source_files_rows:
            c = b._canonical_file(site.resolve_path(r, b.fha_config, b.archive_root))
            if c is not None:
                everything.add(c)
        files = [p for p in (self.root).rglob('*') if p.is_file()]
        self.assertTrue(files)
        for p in files:
            c = b._canonical_file(p)
            self.assertEqual(is_listed(c), c in everything, str(p))
        for c in everything:
            self.assertTrue(is_listed(c))


if __name__ == '__main__':
    unittest.main()
