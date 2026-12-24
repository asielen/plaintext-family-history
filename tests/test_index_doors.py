"""
Every way a command changes the index leaves the rows a full rebuild writes.

The quick update (`index.update_index`) reads again only the files concerned,
so it does not put right by the way what another writer left wrong. Each writer
that puts rows in beside it is a door of its own: `fha index --source`, the
generated views, a profile whose lists were refreshed, a place page, a logged
search, a person moved to another folder. Each test goes through one door and
compares every table with a full rebuild made in a folder of its own.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import _lib  # noqa: E402
import index  # noqa: E402
import views  # noqa: E402
from index_equivalence import index_differences, index_table_rows  # noqa: E402

THOMAS = 'p-de957bcda1'
ROSTER = 'sources/other/hartley-lodge-roster_s-3m7k9n2p4q.md'
WANDA = 'people/stubs/cole__wanda_{}.md'


def person_text(pid: str, name: str, extra: str = '') -> str:
    return f'---\nid: {pid}\nname: {name}\nliving: false\ntier: stub\n{extra}---\n\n# {name}\n'


class _Archive(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp_class = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp_class.cleanup)
        cls.template = Path(cls._tmp_class.name) / 'archive'
        shutil.copytree(REPO / 'example-archive', cls.template,
                        ignore=shutil.ignore_patterns('generated', '.cache'))
        cls.quiet(index.build_index, cls.template, _lib.load_fha_yaml(cls.template))
        cls.quiet(views.run_refresh, cls.template)
        cls.quiet(index.build_index, cls.template, _lib.load_fha_yaml(cls.template))

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / 'archive'
        shutil.copytree(self.template, self.root)
        self.config = _lib.load_fha_yaml(self.root)
        self.db = self.root / '.cache' / 'index.sqlite'

    @staticmethod
    def quiet(fn, *args, **kwargs):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return fn(*args, **kwargs)

    def write(self, rel: str, text: str) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode('utf-8'))
        return path

    def edit(self, rel: str, old: str, new: str) -> Path:
        text = (self.root / rel).read_text(encoding='utf-8')
        self.assertIn(old, text)
        return self.write(rel, text.replace(old, new, 1))

    def changed(self):
        return self.quiet(index.update_index, self.root, self.config, changed=True)

    def rows(self, sql: str, *args) -> list[tuple]:
        conn = sqlite3.connect(str(self.db))
        try:
            return conn.execute(sql, args).fetchall()
        finally:
            conn.close()

    def assert_same_as_rebuild(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            self.quiet(index.build_index, self.root, self.config, cache_dir=Path(tmp))
            want = index_table_rows(Path(tmp) / 'index.sqlite')
        self.assertFalse(index_differences(index_table_rows(self.db), want))


class DoorTests(_Archive):
    def test_index_source(self) -> None:
        # A record starts to cite a fact that another record holds, and a name.
        other = self.rows("SELECT id FROM claims WHERE source_id != 's-3m7k9n2p4q' AND id NOT IN "
                          "(SELECT token FROM citations) ORDER BY id")[0][0]
        self.edit(ROSTER, '## Notes', f'## Notes\nSee [[{other}]] and [[Wanda Cole]].\n')
        self.assertEqual(self.quiet(index.upsert_source, self.root, self.config,
                                    's-3m7k9n2p4q'), 'indexed')
        self.assertTrue(self.rows("SELECT 1 FROM aliases WHERE alias=? AND kind='claim'", other))
        self.assert_same_as_rebuild()

    def test_index_source_that_changes_its_own_name(self) -> None:
        self.write('notes/roster.md', 'See [[the-roster]].\n')
        self.changed()
        self.edit(ROSTER, 'aliases: [', 'aliases: [the-roster, ')
        self.assertEqual(self.quiet(index.upsert_source, self.root, self.config,
                                    's-3m7k9n2p4q'), 'indexed')
        self.assert_same_as_rebuild()

    def test_views_refresh_then_a_name_comes_and_goes(self) -> None:
        self.write(WANDA.format('p-9w8v7t6s5c'), person_text('p-9w8v7t6s5c', 'Wanda Cole'))
        self.add_claim()
        self.changed()
        self.quiet(views.run_refresh, self.root)
        self.assert_same_as_rebuild()
        second = self.write(WANDA.format('p-9w8v7t6s5d'), person_text('p-9w8v7t6s5d', 'Wanda Cole'))
        self.changed()
        self.assert_same_as_rebuild()
        second.unlink()
        self.changed()
        self.assertTrue(self.rows("SELECT 1 FROM citations WHERE token='p-9w8v7t6s5c' "
                                  "AND path LIKE '%timeline%'"))
        self.assert_same_as_rebuild()

    def add_claim(self) -> None:
        """An accepted fact about Thomas whose words name Wanda by a link."""
        text = (self.root / ROSTER).read_text(encoding='utf-8')
        head, fence, rest = text.partition('```yaml\n')
        self.assertTrue(fence)
        self.write(ROSTER, head + fence + '''- value: Thomas sat beside [[Wanda Cole]]
  id: c-9w8v7t6s5z
  type: occupation
  persons: [p-de957bcda1]
  date: 1899
  status: accepted
  reviewed: 2026-12-04
  confidence: high
''' + rest)

    def test_a_profile_read_again(self) -> None:
        rel = 'people/stubs/avery__cody_p-2bwevp9s1c.md'
        path = self.edit(rel, '# ', 'See [[Margaret A. Cole]] and [[c-1b9d4e7a30]].\n\n# ')
        self.assertEqual(_lib.resync_person_profile_rows(self.root, [path]), 'indexed')
        self.assert_same_as_rebuild()
        path = self.edit(rel, ' and [[c-1b9d4e7a30]]', '')
        self.assertEqual(_lib.resync_person_profile_rows(self.root, [path]), 'indexed')
        self.assert_same_as_rebuild()

    def test_views_clean(self) -> None:
        self.quiet(views.run_clean, self.root)
        self.assert_same_as_rebuild()

    def test_a_logged_search(self) -> None:
        self.write('notes/research-log.md', _lib.RESEARCH_LOG_HEADER)
        self.changed()
        done = self.quiet(_lib.append_research_log_entry, self.root, date='2026-12-04',
                          question='Where was [[Margaret A. Cole]] born? See [[c-1b9d4e7a30]]',
                          repository='FamilySearch', collection='Iowa births',
                          terms='Cole', result='nothing found', years='1840-1850')
        self.assertEqual(done, 'index')
        self.assert_same_as_rebuild()

    def test_a_person_moved_to_another_folder(self) -> None:
        rel = 'people/stubs/avery__cody_p-2bwevp9s1c.md'
        self.edit(rel, '# ', 'See [[Margaret A. Cole]].\n\n# ')
        self.changed()
        new = self.root / 'people' / Path(rel).name
        research = self.write('people/avery__cody_research_p-2bwevp9s1c.md',
                              '---\nid: p-2bwevp9s1c\n---\n\nAsk [[Margaret A. Cole]].\n')
        os.replace(self.root / rel, new)
        self.assertEqual(_lib.relocate_person_in_index(
            self.root, 'p-2bwevp9s1c', [(self.root / rel, new)], new_research=research), 'indexed')
        self.assert_same_as_rebuild()


class EventNameTests(_Archive):
    def event(self, eid: str, name: str, **fields) -> None:
        lines = ''.join(f'{k}: {v}\n' for k, v in fields.items())
        self.write(f'events/{name}_{eid}.md', f'---\nid: {eid}\ntitle: {name}\nkind: party\n'
                   f'date: 1900\n{lines}created: 2026-12-04\n---\n\n## Story\n[[Wanda Cole]] sang.\n')

    def test_an_events_other_name_does_not_hide_a_person_or_a_place(self) -> None:
        self.write(WANDA.format('p-9w8v7t6s5c'), person_text('p-9w8v7t6s5c', 'Wanda Cole'))
        place = self.rows('SELECT id, name FROM places WHERE name IN (SELECT name FROM places '
                          'GROUP BY name HAVING COUNT(*) = 1) ORDER BY id')
        lid, town = next((i, n) for i, n in place if len(self.rows(
            'SELECT DISTINCT canonical_id FROM aliases WHERE alias=?', n.lower())) == 1)
        # The first event, read first, is itself called by both names.
        self.event('e-9w8v7t6s5a', 'a-first', subjects='none',
                   aliases=f'["Wanda Cole", "{town}"]')
        self.event('e-9w8v7t6s5b', 'b-second', subjects='["[[Wanda Cole]]"]',
                   people=f'["[[Wanda Cole]]", {THOMAS}]', place=f'"[[{town}]]"')
        for run in ('quick', 'full'):
            with self.subTest(run):
                if run == 'quick':
                    self.changed()
                else:
                    self.quiet(index.build_index, self.root, self.config)
                self.assertEqual(self.rows('SELECT unresolved_subjects, place_id FROM events '
                                           "WHERE id='e-9w8v7t6s5b'"), [(None, lid)])
                self.assertEqual(self.rows("SELECT person_id, role FROM event_people WHERE "
                                           "event_id='e-9w8v7t6s5b' ORDER BY role DESC"),
                                 [('p-9w8v7t6s5c', 'subject'), (THOMAS, 'attendee')])


class SharedIdTests(_Archive):
    """Two files held one id when the index was built whole; one of them goes."""

    def rebuild(self) -> None:
        self.quiet(index.build_index, self.root, self.config)

    def test_either_copy_of_a_person_deleted(self) -> None:
        rel, copy = (WANDA.format(x) for x in ('p-9w8v7t6s5c', 'p-9w8v7t6s5c (conflict)'))
        extra = 'also_known_as: [Wan]\nface_tags: [Wan C]\nexternal_ids: {wikitree: Cole-1}\n'
        for gone in (rel, copy):
            with self.subTest(gone):
                self.write(rel, person_text('p-9w8v7t6s5c', 'Wanda Cole', extra))
                self.write(copy, person_text('p-9w8v7t6s5c', 'Wandy Cole', extra))
                self.rebuild()
                (self.root / gone).unlink()
                self.changed()
                self.assert_same_as_rebuild()

    def test_a_claim_taken_out_of_either_record(self) -> None:
        text = (self.root / ROSTER).read_text(encoding='utf-8')
        cid = self.rows("SELECT id FROM claims WHERE source_id='s-3m7k9n2p4q' ORDER BY id")[0][0]
        for kept in ('first', 'second'):
            with self.subTest(kept):
                twin = text.replace('s-3m7k9n2p4q', 's-9w8v7t6s5m')
                for other in self.rows("SELECT id FROM claims WHERE source_id='s-3m7k9n2p4q'"):
                    if other[0] != cid:
                        twin = twin.replace(other[0], other[0][:-1] + ('0' if other[0][-1] != '0' else '1'))
                self.write(ROSTER, text)
                copy = self.write('sources/other/twin_s-9w8v7t6s5m.md', twin)
                self.rebuild()
                doubled = self.rows('SELECT COUNT(*) FROM claim_persons WHERE claim_id=? '
                                    'GROUP BY person_id', cid)
                self.assertEqual(doubled[0][0], 2)
                path = copy if kept == 'first' else self.root / ROSTER
                path.write_bytes(path.read_bytes().replace(cid.encode(), b'c-9w8v7t6s5y'))
                self.changed()
                self.assert_same_as_rebuild()

    def test_a_third_copy_keeps_them_waiting(self) -> None:
        rels = [WANDA.format('p-9w8v7t6s5c' + x) for x in ('', ' (2)', ' (3)')]
        for rel in rels:
            self.write(rel, person_text('p-9w8v7t6s5c', 'Wanda Cole'))
        self.rebuild()
        (self.root / rels[1]).unlink()
        self.changed()
        self.assertTrue(self.rows("SELECT 1 FROM persons WHERE id='p-9w8v7t6s5c'"))
        (self.root / rels[2]).unlink()
        self.changed()
        self.assert_same_as_rebuild()

    def test_an_unfinished_id_in_two_records_stops_nothing(self) -> None:
        # `id: c-todo` pasted into two records, or a new record copied before
        # its id was filled in: every later update still works, and the index
        # is right again once both are finished.
        text = (self.root / ROSTER).read_text(encoding='utf-8')
        cid = self.rows("SELECT id FROM claims WHERE source_id='s-3m7k9n2p4q' ORDER BY id")[0][0]
        twin = text.replace('s-3m7k9n2p4q', 's-9w8v7t6s5m')
        for (other,) in self.rows("SELECT id FROM claims WHERE source_id='s-3m7k9n2p4q'"):
            twin = twin.replace(other, other[:-1] + ('0' if other[-1] != '0' else '1'))
        new = cid[:-1] + ('0' if cid[-1] != '0' else '1')
        rel = 'sources/other/twin_s-9w8v7t6s5m.md'
        short = ['sources/other/one.md', 'sources/other/two.md']
        self.write(ROSTER, text.replace(cid, 'c-todo'))
        self.write(rel, twin.replace(new, 'c-todo'))
        for path in short:
            self.write(path, '---\nid: s-short\ntitle: Not finished\nsource_type: other\n---\n')
        self.rebuild()
        self.assertEqual(sorted(json.loads(self.rows(
            "SELECT value FROM meta WHERE key='shared_ids'")[0][0])), ['c-todo', 's-short'])
        self.write('notes/an-idea.md', '# An idea\n\nAsk about [[%s]].\n' % THOMAS)
        self.changed()
        self.write(ROSTER, text)
        self.write(rel, twin)
        for path in short:
            (self.root / path).unlink()
        self.changed()
        self.assert_same_as_rebuild()

    def test_updating_one_record_says_what_a_whole_rebuild_met(self) -> None:
        # After a tools update, `fha index --source` reads everything again. A
        # record whose facts could not be read is named then too, or they
        # would be gone from the index without a word.
        self.edit(ROSTER, 'id: c-', 'id: [c-')
        args = argparse.Namespace(root=str(self.root), source='s-3m7k9n2p4q')

        def run() -> tuple[int, str]:
            err = io.StringIO()
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                return index._run_index(args), err.getvalue()

        code, said = run()
        self.assertEqual((code, 'hartley-lodge-roster' in said), (_lib.EXIT_WARNINGS, True), said)
        conn = sqlite3.connect(str(self.db))
        with contextlib.closing(conn), conn:
            conn.execute("DELETE FROM meta WHERE key='tools_fingerprint'")
        code, said = run()
        self.assertEqual((code, 'hartley-lodge-roster' in said), (_lib.EXIT_WARNINGS, True), said)


if __name__ == '__main__':
    unittest.main()
