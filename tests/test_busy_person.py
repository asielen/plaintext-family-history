"""
test_busy_person.py: the busy-person archive builds, lints clean, indexes
and gets a page for the man.

What the owner gets from this: later changes to a well-documented ancestor's
page, his towns' pages and the family charts are tried against an archive
with the shapes that made a real person's page far too long (a dozen records
of one birth, three wives, forty newspaper mentions, addresses inside a town).
It asserts only what the archive is built to hold, never how a page looks
today, so it stays true while those pages change. See tests/busy_person.py for
what is in the archive.
"""

import importlib.util
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import busy_person   # noqa: E402
import lint          # noqa: E402

_spec = importlib.util.spec_from_file_location('fha_site_busy_person', ROOT / 'tools' / 'site.py')
site = importlib.util.module_from_spec(_spec)
sys.modules['fha_site_busy_person'] = site
_spec.loader.exec_module(site)


class BusyPersonArchive(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.root = Path(cls._tmp.name) / 'archive'
        cls.ids = busy_person.make_busy_archive(cls.root)
        busy_person.build_busy_index(cls.root)
        cls.db = sqlite3.connect(cls.root / '.cache' / 'index.sqlite')
        cls.out = Path(cls._tmp.name) / 'site'
        cls.result = busy_person.build_busy_site(cls.root, cls.out, site, linked=False)

    @classmethod
    def tearDownClass(cls):
        cls.db.close()

    def count(self, ctype: str, pid: str | None = None) -> int:
        pid = pid or self.ids['man']
        return self.db.execute(
            'SELECT COUNT(DISTINCT c.id) FROM claims c JOIN claim_persons cp ON cp.claim_id = c.id '
            'WHERE c.type = ? AND cp.person_id = ? AND c.status = ?', (ctype, pid, 'accepted')).fetchone()[0]

    def test_lint_finds_no_errors(self):
        result = lint.run_lint(self.root, {})
        errors = [m for m in result.messages if m.level == 'error']
        self.assertEqual(errors, [], [f'{m.code} {m.text}' for m in errors[:5]])
        unknown = [m for m in result.messages if 'unknown source_type' in m.text]
        self.assertEqual(unknown, [], [f'{m.code} {m.text}' for m in unknown[:5]])

    def test_the_man_has_the_records_the_archive_is_built_to_give_him(self):
        counts = self.ids['counts']
        # His own births, not the births of children he fathered.
        own = self.db.execute(
            'SELECT COUNT(DISTINCT c.id) FROM claims c JOIN claim_persons cp ON cp.claim_id = c.id '
            "WHERE c.type = 'birth' AND cp.person_id = ? AND (cp.role LIKE '%child%' OR cp.role LIKE '%subject%')",
            (self.ids['man'],)).fetchone()[0]
        self.assertEqual(own, counts['births'])
        self.assertEqual(self.count('death'), counts['deaths'])
        self.assertEqual(self.count('burial'), counts['burials'])
        # Five records of the first marriage, and one each for the later two.
        self.assertEqual(self.count('marriage'), counts['marriage_records'] + 2)

    def test_there_are_forty_clippings_and_ten_undated_claims(self):
        papers = self.db.execute(
            "SELECT COUNT(*) FROM sources WHERE source_type = 'newspaper' AND title LIKE '%: Mr. Hartley%'"
        ).fetchone()[0]
        self.assertEqual(papers, self.ids['counts']['clippings'])
        notes = self.ids['sources']['family-notes']
        undated = self.db.execute(
            "SELECT COUNT(*) FROM claims WHERE source_id = ? AND (date_edtf IS NULL OR date_edtf = '')",
            (notes,)).fetchone()[0]
        self.assertEqual(undated, self.ids['counts']['undated'])

    def test_all_three_wives_are_found_with_a_marriage_each(self):
        for wife in self.ids['wives']:
            n = self.db.execute(
                'SELECT COUNT(DISTINCT c.id) FROM claims c JOIN claim_persons a ON a.claim_id = c.id '
                'JOIN claim_persons b ON b.claim_id = c.id WHERE c.type = ? AND a.person_id = ? '
                'AND b.person_id = ?', ('marriage', self.ids['man'], wife)).fetchone()[0]
            self.assertGreaterEqual(n, 1, self.ids['people'][wife])
        self.assertEqual(len(set(self.ids['wives'])), 3)

    def test_the_places_sit_inside_their_towns(self):
        places = self.ids['places']
        within = dict(self.db.execute('SELECT id, within FROM places').fetchall())
        for inner in ('214 Elm Street', 'Fourth Ward', 'Grand Hotel', 'Riverside Cemetery'):
            self.assertEqual(within[places[inner]], places['Millbrook'], inner)
        kinds = dict(self.db.execute('SELECT id, kind FROM places').fetchall())
        self.assertEqual(kinds[places['Fourth Ward']], 'district')
        self.assertEqual(kinds[places['Breton County']], 'county')

    def test_the_first_wedding_is_an_event_holding_its_five_records(self):
        eid = self.ids['events'][0]
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM events WHERE id = ?', (eid,)).fetchone()[0], 1)
        self.assertEqual(self.db.execute(
            'SELECT COUNT(*) FROM event_claims WHERE event_id = ?', (eid,)).fetchone()[0], 5)

    def test_the_site_builds_and_the_man_has_a_page(self):
        self.assertEqual(self.result['status'], 'ok', self.result.get('messages'))
        page = self.out / 'persons' / f'{self.ids["man"]}.html'
        self.assertTrue(page.is_file(), 'no page for the man')
        text = page.read_text(encoding='utf-8')
        self.assertIn('Amos Walter Hartley', text)

    def test_the_shared_site_names_the_research_visit_place(self):
        quillan = self.ids['places']['Quillan']
        self.assertTrue(list(self.out.rglob(f'*{quillan}*.html')), 'no page for Quillan')

    def test_the_living_switch_marks_the_visitors_living(self):
        other = Path(self._tmp.name) / 'living'
        ids = busy_person.make_busy_archive(other, living_visitors=True)
        for pid in ids['visitors']:
            page = next((other / 'people').rglob(f'*{pid}.md'))
            self.assertIn('living: true', page.read_text(encoding='utf-8'))
        shutil.rmtree(other)


if __name__ == '__main__':
    unittest.main()
