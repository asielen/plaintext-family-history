"""
test_site_place_timeline_short.py: a town's Timeline is one row per fact, and
a busy decade folds (#773, 3e).

What a relative sees: on a town's page a death with twelve records is one row,
"Wilbur Tate died here (12 records)", not twelve rows or twelve footnote
numbers; a man who lived in the town for twenty years is one row, "living
here, 1865 to 1882 (6 records)". Two people's events on one day stay two
rows. A decade with more than twelve rows shows six and a "Show all 13"
control that opens the rest in place (no script; every row prints). Nothing is
left off: rows are merged and folded, never dropped.

What must never happen: a row or its "Show all N" counting a record the
shared site withholds, or a record dropping out of `fha site trace`.

Built on the busy-person archive (tests/busy_person.py), with extra people
and records written here at Stowbridge.
Run: py -3.14 -m pytest tests/test_site_place_timeline_short.py -q
"""

import contextlib
import importlib.util
import io
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import busy_person                        # noqa: E402
from make_large_archive import _id        # noqa: E402

_spec = importlib.util.spec_from_file_location('fha_site_place_timeline_short', ROOT / 'tools' / 'site.py')
site = importlib.util.module_from_spec(_spec)
sys.modules['fha_site_place_timeline_short'] = site
_spec.loader.exec_module(site)


def _person(root: Path, pid: str, name: str, living: bool = False) -> None:
    surname, given = name.split()[-1].lower(), '_'.join(name.split()[:-1]).lower()
    (root / 'people' / 'connections' / f'{surname}__{given}_{pid}.md').write_text(
        '\n'.join(['---', f'id: {pid}', f'name: {name}', 'sex: M', f'living: {"true" if living else "false"}',
                   'tier: curated', '---', f'# {name}', '']), encoding='utf-8')


def _source(root: Path, sid: str, title: str, claims: list[str], people: list[tuple], town: str,
            year: str, stype: str = 'other') -> None:
    """One record at `town` holding `claims` (YAML text); `people` is [(pid, name)]
    the record lists."""
    text = '\n'.join(
        ['---', f'id: {sid}', f'title: "{title}"', f'source_type: {stype}', f"source_date: '{year}'",
         'source_class: original', 'citation: "Invented record."', 'people:']
        + [f'  - "[[{p}|{n}]]"' for p, n in people]
        + ['places:', f'  - "[[{town}]]"', 'created: 2026-12-01', '---', '', '## Claims', '```yaml']
        + claims + ['```', '', '## Notes', 'Invented for tests.', ''])
    (root / 'sources' / 'other' / f'{title.lower().replace(" ", "-")}_{sid}.md').write_text(text, encoding='utf-8')


def _claim(cid: str, ctype: str, value: str, pid: str, name: str, date: str, town: str,
           role: str) -> list[str]:
    return [f'- id: {cid}', f'  type: {ctype}', f'  value: {value}', '  persons:',
            f'    - "[[{pid}|{name}]]"', f'  date: {date}', f'  place: {town}', '  status: accepted',
            '  reviewed: 2026-12-01', '  reviewed_by: human', '  confidence: medium',
            '  roles:', f'    {role}: {pid}', '']


class _Town(unittest.TestCase):
    """The busy archive plus, at Stowbridge: Wilbur Tate's twelve death
    records (one of them on a photograph that lists a living person, so the
    shared site cannot open it), Ida Tate's one death the same day, thirteen
    births in the 1920s and twelve in the 1930s."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.root = Path(cls._tmp.name) / 'archive'
        cls.ids = busy_person.make_busy_archive(cls.root, living_visitors=True)
        town = cls.town = cls.ids['places']['Stowbridge']
        alice = cls.ids['visitors'][0]
        cls.wilbur, cls.ida = _id('p', 960), _id('p', 961)
        _person(cls.root, cls.wilbur, 'Wilbur Tate')
        _person(cls.root, cls.ida, 'Ida Tate')
        cls.death_claims = []
        for n in range(12):
            cid, sid = _id('c', 960 + n), _id('s', 960 + n)
            cls.death_claims.append(cid)
            listed = [(cls.wilbur, 'Wilbur Tate')]
            if n == 0:
                # A photograph that also names a living person: the family
                # site gives it no page, so it cannot count or be opened.
                listed.append((alice, 'Alice Hartley'))
            _source(cls.root, sid, f'Tate death notice {n + 1}',
                    _claim(cid, 'death', 'Wilbur Tate died', cls.wilbur, 'Wilbur Tate', '1910-03-02',
                           town, 'deceased'), listed, town, '1910', 'photo' if n == 0 else 'other')
        cls.ida_claim = _id('c', 980)
        _source(cls.root, _id('s', 980), 'Tate death notice Ida',
                _claim(cls.ida_claim, 'death', 'Ida Tate died', cls.ida, 'Ida Tate', '1910-03-02', town,
                       'deceased'), [(cls.ida, 'Ida Tate')], town, '1910')
        cls.births = {}
        for decade, count in ((1920, 13), (1930, 12)):
            claims, people = [], []
            for n in range(count):
                pid = _id('p', 1000 + decade % 100 * 5 + n)
                name = f'Baby{chr(97 + n)} Voss{decade}'
                _person(cls.root, pid, name)
                people.append((pid, name))
                claims += _claim(_id('c', 1000 + decade % 100 * 5 + n), 'birth', f'{name} born', pid, name,
                                 f'{decade + n % 10}-0{1 + n % 9}-1{n % 10}', town, 'child')
            _source(cls.root, _id('s', 1000 + decade % 100 * 5), f'Voss births {decade}s', claims, people,
                    town, str(decade))
            cls.births[decade] = count
        busy_person.build_busy_index(cls.root)
        cls.shared = Path(cls._tmp.name) / 'shared'
        cls.linked = Path(cls._tmp.name) / 'linked'
        for out, linked in ((cls.shared, False), (cls.linked, True)):
            result = busy_person.build_busy_site(cls.root, out, site, linked=linked)
            assert result['status'] == 'ok', result.get('messages')

    def page(self, out: Path, lid: str | None = None) -> str:
        return (out / 'places' / f'{lid or self.town}.html').read_text(encoding='utf-8')

    @staticmethod
    def timeline(page: str) -> str:
        return re.search(r'<div class="timeline place-tl">(.*?)</section>', page, re.S).group(1)

    @staticmethod
    def rows(html: str) -> list[str]:
        return re.findall(r'<li\b.*?</li>', html, re.S)

    @staticmethod
    def decade(html: str, heading: str) -> str:
        return re.search(rf'<h3>{heading}</h3>(.*?)(?=<div class="tl-group|\Z)', html, re.S).group(1)

    def about(self, html: str, name: str, verb: str) -> list[str]:
        return [r for r in self.rows(html) if name in r and verb in r]


class OneRowPerFact(_Town):

    def test_twelve_death_records_are_one_row(self):
        page = self.timeline(self.page(self.linked))
        rows = self.about(page, 'Wilbur Tate', 'died')
        self.assertEqual(len(rows), 1, rows)
        self.assertIn('(12 records)', rows[0])
        self.assertIn('href="../persons/', rows[0])      # the person is named and linked
        self.assertNotRegex(rows[0], r'fn-\d')            # and no run of footnote numbers

    def test_two_people_dying_the_same_day_stay_two_rows(self):
        page = self.timeline(self.page(self.linked))
        self.assertEqual(len(self.about(page, 'Ida Tate', 'died')), 1)
        self.assertEqual(len(self.about(page, 'Wilbur Tate', 'died')), 1)
        self.assertEqual(len([r for r in self.rows(page) if '1910-03-02' in r]), 2)

    def test_a_stay_in_town_is_one_row_with_its_years(self):
        page = self.timeline(self.page(self.linked))
        stays = [r for r in self.rows(page) if 'Amos Walter Hartley' in r and 'living here' in r]
        self.assertEqual(len(stays), 1, stays)
        self.assertIn('1886 to 1905', stays[0])
        self.assertRegex(stays[0], r'\(\d+ records\)')

    def test_one_job_is_one_row(self):
        # Amos was a postmaster in two records (1892 appointment, 1900 census).
        page = self.timeline(self.page(self.linked))
        jobs = self.about(page, 'Amos Walter Hartley', 'worked as a postmaster')
        self.assertEqual(len(jobs), 1, jobs)
        self.assertIn('(2 records)', jobs[0])

    def test_the_shared_site_counts_only_records_it_shows(self):
        # One of the twelve is on a record that lists a living person: the
        # family site cannot open it, so it is neither counted nor named.
        shared = self.about(self.timeline(self.page(self.shared)), 'Wilbur Tate', 'died')
        linked = self.about(self.timeline(self.page(self.linked)), 'Wilbur Tate', 'died')
        self.assertIn('(11 records)', shared[0])
        self.assertIn('(12 records)', linked[0])
        self.assertNotIn('Alice Hartley', self.page(self.shared))

    def test_a_living_person_is_never_named_or_counted_on_the_shared_site(self):
        # Alice (living) is on the Quillan visit and on one death notice; no row
        # of the shared site's Stowbridge page names her or counts her record.
        shared = self.page(self.shared)
        self.assertNotIn('Alice', shared)
        self.assertNotIn('Robert Hartley', shared)

    def test_a_record_of_a_different_date_is_a_row_of_its_own(self):
        # Amos's deaths of 11 and 14 February 1906 do not agree: two rows.
        page = self.timeline(self.page(self.linked))
        rows = self.about(page, 'Amos Walter Hartley', 'died')
        self.assertEqual(len(rows), 2, rows)


class BusyDecadesFold(_Town):

    def test_thirteen_rows_fold_to_six_with_show_all_13(self):
        group = self.decade(self.timeline(self.page(self.linked)), '1920s')
        rows = self.rows(group)
        self.assertEqual(len(rows), 13)
        self.assertEqual(len([r for r in rows if 'tl-rest' in r]), 7)
        self.assertEqual(len([r for r in rows if 'tl-rest' not in r]), 6)
        self.assertIn('Show all 13', group)
        self.assertIn('<details class="stories-more">', group)
        self.assertNotIn('tl-rest', ''.join(rows[:6]))

    def test_twelve_rows_all_show_with_no_control(self):
        group = self.decade(self.timeline(self.page(self.linked)), '1930s')
        self.assertEqual(len(self.rows(group)), 12)
        self.assertNotIn('tl-rest', group)
        self.assertNotIn('Show all', group)

    def test_the_fold_counts_only_rows_the_shared_site_shows(self):
        # The same decade on the shared site holds the same 13 rows (no
        # withheld record is among them), and says so.
        group = self.decade(self.timeline(self.page(self.shared)), '1920s')
        self.assertIn('Show all 13', group)

    def test_every_row_is_in_the_page_and_prints(self):
        # Nothing is hidden by markup, and the stylesheet hides a folded row
        # on screen only, never on paper.
        group = self.decade(self.timeline(self.page(self.linked)), '1920s')
        self.assertNotRegex(group, r'<li[^>]*\bhidden\b')
        css = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')
        hiding = [m for m in re.finditer(r'[^{}]*\.tl-rest[^{}]*\{[^}]*display:\s*none', css)]
        self.assertEqual(len(hiding), 1)
        before = css[:hiding[0].start()]
        self.assertTrue(before.rstrip().endswith('@media screen {') or '@media screen {' in hiding[0].group(0),
                        hiding[0].group(0))
        self.assertIn('@media print { .stories-more { display: none; } }', css)

    def test_the_old_show_n_more_after_eighty_lines_is_gone(self):
        self.assertNotIn('tl-more', self.page(self.linked))


class EveryRecordIsStillTraced(_Town):

    def test_trace_names_every_record_behind_the_rows(self):
        import site_trace
        conn = site_trace._open_index(self.root)
        try:
            view, _ev = site_trace._site_view(self.root, self.linked, None, conn, 'place', self.town)
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    named = view.trace_claims('place', self.town, 'timeline', self.linked / 'places')
            finally:
                view.close()
        finally:
            conn.close()
        for cid in self.death_claims:
            self.assertIn(cid, named)
        self.assertIn(self.ida_claim, named)


if __name__ == '__main__':
    unittest.main()
