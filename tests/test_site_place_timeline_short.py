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


def _claim2(cid: str, ctype: str, value: str, who: list, date: str, town: str, roles: dict,
            subtype: str = '') -> list[str]:
    """A claim naming several people ([(pid, name)]); `roles` is {role: [pids]}."""
    out = [f'- id: {cid}', f'  type: {ctype}']
    if subtype:
        out.append(f'  subtype: {subtype}')
    out += [f'  value: {value}', '  persons:'] + [f'    - "[[{p}|{n}]]"' for p, n in who]
    out += [f'  date: {date}', f'  place: {town}', '  status: accepted', '  reviewed: 2026-12-01',
            '  reviewed_by: human', '  confidence: medium', '  roles:']
    out += [f'    {role}: [{", ".join(pids)}]' for role, pids in roles.items()]
    return out + ['']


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
        cls._more_people(town)
        busy_person.build_busy_index(cls.root)
        cls.shared = Path(cls._tmp.name) / 'shared'
        cls.linked = Path(cls._tmp.name) / 'linked'
        for out, linked in ((cls.shared, False), (cls.linked, True)):
            result = busy_person.build_busy_site(cls.root, out, site, linked=linked)
            assert result['status'] == 'ok', result.get('messages')

    @classmethod
    def _more_people(cls, town: str) -> None:
        """Zed Marsh, who left Millbrook and came back; the Ames deaths whose
        dates sit either side of a New Year; Wilbur and Ida's marriage (two
        agreeing records and one that disagrees) and Wilbur's lodge; and a
        1940s decade of twelve rows plus a living person's, which only the
        owner's preview shows."""
        root, millbrook = cls.root, cls.ids['places']['Millbrook']
        cls.zed = _id('p', 2100)
        _person(root, cls.zed, 'Zed Marsh')
        for n, (year, where) in enumerate((('1850', millbrook), ('1860', millbrook), ('1870', town),
                                           ('1880', town), ('1890', millbrook), ('1891', town))):
            _source(root, _id('s', 2100 + n), f'Marsh residence {year}',
                    _claim(_id('c', 2100 + n), 'residence', 'Zed Marsh lived here', cls.zed, 'Zed Marsh',
                           year, where, 'subject'), [(cls.zed, 'Zed Marsh')], where, year)
        for n, year in enumerate(('1850', '1890')):
            _source(root, _id('s', 2150 + n), f'Marsh occupation {year}',
                    _claim(_id('c', 2150 + n), 'occupation', 'farmer', cls.zed, 'Zed Marsh', year,
                           millbrook, 'subject'), [(cls.zed, 'Zed Marsh')], millbrook, year)
        cls.gil, cls.hal = _id('p', 2110), _id('p', 2111)
        _person(root, cls.gil, 'Gil Ames')
        _person(root, cls.hal, 'Hal Ames')
        for n, (pid, name, date) in enumerate(((cls.gil, 'Gil Ames', '1909/1910'),
                                               (cls.gil, 'Gil Ames', '1910-01-05'),
                                               (cls.hal, 'Hal Ames', '1909-11-01'))):
            _source(root, _id('s', 2110 + n), f'Ames death {n}',
                    _claim(_id('c', 2110 + n), 'death', f'{name} died', pid, name, date, town, 'deceased'),
                    [(pid, name)], town, '1910')
        couple = [(cls.wilbur, 'Wilbur Tate'), (cls.ida, 'Ida Tate')]
        for n, date in enumerate(('1890-05-01', '1890-05-01', '1893-06-01')):
            _source(root, _id('s', 2120 + n), f'Tate marriage {n}',
                    _claim2(_id('c', 2120 + n), 'marriage', 'Wilbur Tate and Ida Tate married', couple, date,
                            town, {'spouse': [cls.wilbur, cls.ida]}), couple, town, '1890')
        for n, year in enumerate(('1895', '1905')):
            _source(root, _id('s', 2130 + n), f'Grange roll {year}',
                    _claim2(_id('c', 2130 + n), 'relationship',
                            'Wilbur Tate, member, Stowbridge Grange No. 4', couple[:1], year, town,
                            {'member': [cls.wilbur]}, 'member-of'), couple[:1], town, year)
        claims, people = [], []
        for n in range(13):
            pid, name = _id('p', 2200 + n), f'Baby{chr(97 + n)} Hale'
            _person(root, pid, name, living=(n == 12))
            people.append((pid, name))
            claims += _claim(_id('c', 2200 + n), 'birth', f'{name} born', pid, name,
                             f'194{n % 10}-0{1 + n % 9}-10', town, 'child')
        _source(root, _id('s', 2200), 'Hale births 1940s', claims, people, town, '1940')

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
        # The 1940s hold twelve rows and a thirteenth for a living person.
        # The family site withholds that record: twelve rows, no control, and
        # no name. The owner's preview has the thirteenth and folds it.
        shared = self.decade(self.timeline(self.page(self.shared)), '1940s')
        linked = self.decade(self.timeline(self.page(self.linked)), '1940s')
        self.assertEqual(len(self.rows(shared)), 12)
        self.assertNotIn('Show all', shared)
        self.assertNotIn('Babem Hale', self.page(self.shared))
        self.assertEqual(len(self.rows(linked)), 13)
        self.assertIn('Show all 13', linked)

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


class StaysMarriagesAndMemberships(_Town):

    def test_a_return_after_years_away_is_a_second_stay(self):
        # Zed lived in Millbrook 1850 and 1860, in Stowbridge 1870 and 1880,
        # back in Millbrook 1890, then Stowbridge again: two Millbrook rows,
        # as the Who was here chart says ("1850 to 1860, 1890").
        mill = self.ids['places']['Millbrook']
        page = self.page(self.linked, mill)
        rows = [r for r in self.rows(self.timeline(page)) if 'Zed Marsh' in r and 'farmer' not in r]
        self.assertEqual(len(rows), 2, rows)
        self.assertIn('1850 to 1860', rows[0])
        self.assertIn('(2 records)', rows[0])
        self.assertNotIn('1850 to 1890', ''.join(rows))
        self.assertIn('1850 to 1860, 1890', page)

    def test_a_job_is_split_by_stay_but_a_membership_is_not(self):
        # Zed farmed in Millbrook in 1850 and 1890 and lived in Stowbridge
        # between: two job rows, never "1850 to 1890".
        mill = self.ids['places']['Millbrook']
        rows = [r for r in self.rows(self.timeline(self.page(self.linked, mill)))
                if 'Zed Marsh' in r and 'worked as a farmer' in r]
        self.assertEqual(len(rows), 2, rows)
        self.assertNotIn('1850 to 1890', ''.join(rows))
        self.assertIn('1850', rows[0])
        self.assertIn('1890', rows[1])

    def test_a_merged_row_sorts_under_the_decade_it_is_headed_by(self):
        # Gil's two deaths (1909/1910 and 5 January 1910) agree and make one
        # row; Hal died in November 1909. The decade headings never go back.
        timeline = self.timeline(self.page(self.linked))
        heads = re.findall(r'<h3>(\d{4})s</h3>', timeline)
        self.assertEqual(heads, sorted(set(heads)), heads)
        gil = self.about(timeline, 'Gil Ames', 'died')
        self.assertEqual(len(gil), 1)
        self.assertIn('(2 records)', gil[0])

    def test_a_couples_marriage_is_one_row_and_a_different_date_is_another(self):
        timeline = self.timeline(self.page(self.linked))
        rows = [r for r in self.rows(timeline) if 'Wilbur Tate' in r and 'married' in r]
        self.assertEqual(len(rows), 2, rows)
        merged = [r for r in rows if '1890-05-01' in r]
        self.assertEqual(len(merged), 1)
        self.assertIn('(2 records)', merged[0])
        self.assertNotIn('records)', [r for r in rows if '1893-06-01' in r][0])

    def test_a_membership_is_one_row_with_its_years(self):
        timeline = self.timeline(self.page(self.linked))
        rows = [r for r in self.rows(timeline) if 'was a member of Stowbridge Grange No. 4' in r]
        self.assertEqual(len(rows), 1, rows)
        self.assertIn('(2 records)', rows[0])
        self.assertIn('1895 to 1905', rows[0])
        self.assertIn('was a member of Stowbridge Grange', self.decade(timeline, '1890s'))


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
