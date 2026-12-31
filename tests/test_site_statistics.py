"""
test_site_statistics.py: the optional "Family statistics" page (TOOLING 12,
"Optional panels").

What a relative sees when the owner turns `site: statistics: true` on: one page
that says how long the family lived, how old they were when they married and
how many children they had, generation by generation, plus the commonest
names. Off unless asked for. The page counts only people the site already
shows, and never a living, unknown, restricted or by-request person, so a
visitor cannot work out who was left out from a count.

Builds a synthetic .cache/index.sqlite from index.py's DDL, the way
tests/test_site_search.py does. Temp fixtures only.
"""

import importlib.util
import os
import re
import sqlite3
import sys
import tempfile
import time
import unittest
import unittest.mock
import xml.etree.ElementTree as ElementTree
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

from index import _DDL as INDEX_DDL
from _lib import edtf_bounds, index_manifest_path, record_path_manifest, write_path_manifest

_spec = importlib.util.spec_from_file_location('fha_site_statistics', ROOT / 'tools' / 'site.py')
site = importlib.util.module_from_spec(_spec)
sys.modules['fha_site_statistics'] = site
_spec.loader.exec_module(site)


def _letters(n: int) -> str:
    """Ten lowercase letters that differ for each n (ids are `p-` plus ten,
    from an alphabet with no i, l, o or u)."""
    letters = 'abcdefghjkmnpqrstvwxyz'
    out = ''
    for _ in range(10):
        out = letters[n % len(letters)] + out
        n //= len(letters)
    return out


def _text(page: Path) -> str:
    """The page with tags dropped and whitespace squeezed, to read numbers from."""
    raw = page.read_text(encoding='utf-8')
    raw = re.sub(r'<(script|style)\b.*?</\1>', ' ', raw, flags=re.S)
    return re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', raw))


class _Base(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        cache = self.root / '.cache'
        cache.mkdir(parents=True)
        self.conn = sqlite3.connect(str(cache / 'index.sqlite'))
        self.conn.executescript(INDEX_DDL)
        self.conn.row_factory = sqlite3.Row
        self.out = self.root / '.cache' / 'site'
        self.config('site:\n  statistics: true\n')
        self.n = 0
        self.source_id = 's-' + 'z' * 10
        self._source_made = False

    def tearDown(self) -> None:
        self.conn.close()
        self._tmp.cleanup()

    def config(self, text: str) -> None:
        (self.root / 'fha.yaml').write_text('roots: {}\n' + text, encoding='utf-8')

    def _next(self) -> int:
        self.n += 1
        return self.n

    def ensure_source(self, sid=None) -> str:
        if sid:
            # A source of its own, so a record that names a withheld person
            # cannot hold back the claims of everyone else.
            rel = f'sources/vital-record/src_{sid}.md'
            path = self.root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                '\n'.join(['---', f'id: {sid}', f'title: "Register {sid}"',
                           'source_type: vital-record', 'citation: "A citation."', '---', '',
                           '## Claims', '```yaml', '```', '']), encoding='utf-8')
            self.conn.execute(
                'INSERT INTO sources(id, title, source_type, restricted, status, path) '
                'VALUES (?,?,?,?,?,?)', (sid, f'Register {sid}', 'vital-record', 0, 'active', rel))
            return sid
        if not self._source_made:
            rel = 'sources/vital-record/src_one.md'
            path = self.root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                f'---\nid: {self.source_id}\ntitle: "County register"\nsource_type: vital-record\n'
                'citation: "A citation."\n---\n\n## Claims\n```yaml\n```\n', encoding='utf-8')
            self.conn.execute(
                'INSERT INTO sources(id, title, source_type, restricted, status, path) '
                'VALUES (?,?,?,?,?,?)',
                (self.source_id, 'County register', 'vital-record', 0, 'active', rel))
            self._source_made = True
        return self.source_id

    def person(self, name, sex='F', *, living='false', born=None, died=None,
               married=None, extra='') -> str:
        pid = 'p-' + _letters(self._next())
        surname = name.split()[-1]
        rel = f'people/{surname.lower()}_{pid}.md'
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f'---\nid: {pid}\nname: {name}\nliving: {living}\n{extra}---\n# {name}\n',
                        encoding='utf-8')
        self.conn.execute(
            'INSERT INTO persons(id, name, surname, sex, living, tier, status, path) '
            'VALUES (?,?,?,?,?,?,?,?)',
            (pid, name, surname, sex, living, 'curated', 'active', rel))
        sid = None
        if living != 'false' or extra:
            sid = self.ensure_source('s-' + _letters(self._next()))
        if born:
            self.claim('birth', born, [pid], sid=sid)
        if died:
            self.claim('death', died, [pid], sid=sid)
        if married:
            self.claim('marriage', married, [pid], roles={pid: 'spouse'}, sid=sid)
        return pid

    def claim(self, ctype, date, persons, *, roles=None, sid=None) -> str:
        cid = 'c-' + _letters(self._next())
        sid = sid or self.ensure_source()
        lo, hi = edtf_bounds(date) if date else ('', '')     # as the index stores them
        self.conn.execute(
            'INSERT INTO claims(id, source_id, type, value, status, date_edtf, date_min, '
            'date_max) VALUES (?,?,?,?,?,?,?,?)',
            (cid, sid, ctype, f'{ctype} record', 'accepted', date, lo, hi))
        for pos, pid in enumerate(persons):
            self.conn.execute(
                'INSERT INTO claim_persons(claim_id, person_id, position, role) VALUES (?,?,?,?)',
                (cid, pid, pos, (roles or {}).get(pid)))
        return cid

    def parent_of(self, child, *parents):
        cid = self.claim('birth', '1900', [child, *parents],
                         roles={child: 'child', **{p: 'parent' for p in parents}})
        # A second birth claim for the child would out-rank nothing: the
        # child's own vital comes from `roles`. Keep the date vague so it is
        # never mistaken for the child's picked birth year.
        self.conn.execute('UPDATE claims SET date_edtf = ?, date_min = ?, date_max = ? WHERE id = ?',
                          ('19XX', '1900-01-01', '1999-12-31', cid))
        for p in parents:
            for x, rel, y in ((child, 'parent', p), (p, 'child', child)):
                self.conn.execute(
                    'INSERT INTO relationships(person_id, rel, other_id, claim_id) VALUES (?,?,?,?)',
                    (x, rel, y, cid))

    def lives(self, century, ages, sex='F', prefix='Mary'):
        """One deceased person per age, born in the given century, died at that age."""
        out = []
        for i, age in enumerate(ages):
            born = century + 10 + i
            out.append(self.person(f'{prefix} Hale', sex,
                                   born=str(born), died=str(born + age)))
        return out

    def build(self, *, linked=False, dry_run=False, today='2026-06-15'):
        self.conn.commit()
        future = time.time() + 5
        os.utime(self.root / '.cache' / 'index.sqlite', (future, future))
        write_path_manifest(index_manifest_path(self.root), record_path_manifest(self.root))
        with unittest.mock.patch.object(site, '_today', return_value=today):
            return site.run_site(self.root, self.out, linked=linked, dry_run=dry_run)

    def page(self) -> str:
        return _text(self.out / 'statistics.html')


class SwitchTests(_Base):
    def test_off_by_default_and_not_linked_from_the_home_page(self):
        self.lives(1800, [60, 64, 70])
        self.config('')
        self.build()
        self.assertFalse((self.out / 'statistics.html').exists())
        self.assertNotIn('statistics.html', (self.out / 'index.html').read_text(encoding='utf-8'))

    def test_on_writes_the_page_and_links_it_under_people(self):
        self.lives(1800, [60, 64, 70])
        self.build()
        self.assertTrue((self.out / 'statistics.html').is_file())
        home = (self.out / 'index.html').read_text(encoding='utf-8')
        self.assertIn('href="statistics.html"', home)
        self.assertIn('Family statistics', home)
        self.assertIn('Worked out from the dates on this site.', self.page())

    def test_switching_off_removes_the_old_page(self):
        self.lives(1800, [60, 64, 70])
        self.build()
        self.config('site:\n  statistics: false\n')
        self.build()
        self.assertFalse((self.out / 'statistics.html').exists())

    def test_page_counts_match_the_pages_written(self):
        self.lives(1800, [60, 64, 70])
        for cfg in ('', 'site:\n  statistics: true\n'):
            with self.subTest(cfg or 'default'):
                self.config(cfg)
                preview = self.build(dry_run=True)['pages']
                real = self.build()['pages']
                self.assertEqual(preview, real)
                self.assertEqual(real, len(list(self.out.rglob('*.html'))))

    def test_two_builds_write_the_same_bytes(self):
        self.lives(1800, [60, 64, 70])
        self.build()
        first = (self.out / 'statistics.html').read_bytes()
        self.build()
        self.assertEqual(first, (self.out / 'statistics.html').read_bytes())


class AgeTests(_Base):
    def test_median_age_at_death_by_century_of_birth(self):
        self.lives(1800, [50, 64, 90])        # median 64
        self.lives(1700, [30, 40, 80, 90])    # median 60
        self.build()
        text = self.page()
        self.assertIn('Born in the 1800s 64 years 3 people', text)
        self.assertIn('Born in the 1700s 60 years 4 people', text)

    def test_a_birth_known_only_to_the_decade_is_not_counted(self):
        self.lives(1800, [50, 64, 90])
        self.person('Vague Hale', 'M', born='184X', died='1900')
        self.build()
        self.assertIn('Born in the 1800s 64 years 3 people', self.page())

    def test_an_about_date_is_counted(self):
        self.lives(1800, [50, 64])
        self.person('About Hale', 'M', born='1850~', died='1914')    # 64 years
        self.build()
        self.assertIn('Born in the 1800s 64 years 3 people', self.page())

    def test_fewer_than_three_people_is_too_few_to_say(self):
        self.lives(1800, [50, 64, 90])
        self.lives(1700, [30, 40])
        self.build()
        self.assertIn('Born in the 1700s Too few to say. 2 people', self.page())

    def test_one_long_life_does_not_move_the_median(self):
        self.lives(1800, [60, 62, 64, 66, 118])
        self.build()
        self.assertIn('Born in the 1800s 64 years 5 people', self.page())

    def test_age_at_first_marriage_by_sex(self):
        for i, age in enumerate([20, 22, 24]):
            born = 1810 + i
            self.person(f'Wife{chr(97 + i)} Hale', 'F', born=str(born), died=str(born + 70),
                        married=str(born + age))
        for i, age in enumerate([26, 28, 30]):
            born = 1810 + i
            self.person(f'Husband{chr(97 + i)} Hale', 'M', born=str(born), died=str(born + 70),
                        married=str(born + age))
        self.person('Nosex Hale', 'U', born='1811', died='1880', married='1830')
        self.build()
        text = self.page()
        self.assertRegex(text, r'Women .*Born in the 1800s 22 years 3 people')
        self.assertRegex(text, r'Men .*Born in the 1800s 28 years 3 people')
        self.assertIn('1 person with no recorded sex is not counted here.', text)


class PrivacyTests(_Base):
    def test_living_unknown_and_restricted_people_are_never_counted(self):
        self.lives(1800, [50, 64, 90])
        self.person('Alive Hale', 'M', living='true', born='1801', died='1921')
        self.person('Maybe Hale', 'M', living='unknown', born='1802', died='1922')
        self.person('Secret Hale', 'M', born='1803', died='1923', extra='restricted: true\n')
        self.person('Quiet Hale', 'M', born='1804', died='1924', extra='restricted: by-request\n')
        for linked in (False, True):
            with self.subTest(linked=linked):
                self.build(linked=linked)
                text = self.page()
                self.assertIn('Born in the 1800s 64 years 3 people', text)
                for gone in ('Alive', 'Maybe', 'Secret', 'Quiet'):
                    self.assertNotIn(gone, text)

    def test_children_per_family_ignores_children_who_are_not_shown(self):
        def couple(kids, *, mum_living=False, living_kids=0):
            dad = self.person('Paul Hale', 'M', born='1800', died='1870')
            mum = self.person('Anna Hale', 'F', living='true' if mum_living else 'false',
                              born='1802', died=None if mum_living else '1880')
            for _ in range(kids):
                self.parent_of(self.person('Kid Hale', 'F', born='1830', died='1890'), dad, mum)
            for _ in range(living_kids):
                self.parent_of(self.person('Livingkid Hale', 'F', living='true', born='1990'),
                               dad, mum)
        couple(2, living_kids=1)      # the living child is not counted
        couple(2)
        couple(1)
        couple(3, mum_living=True)    # one parent is living: not a family here
        self.build()
        text = self.page()
        self.assertIn('2 children 2 families', text)
        self.assertIn('1 child 1 family', text)
        self.assertNotIn('3 children', text)
        self.assertIn('Counts only the children shown on this site.', text)

    def test_fewer_than_three_families_is_too_few_to_say(self):
        dad = self.person('Paul Hale', 'M', born='1800', died='1870')
        mum = self.person('Anna Hale', 'F', born='1802', died='1880')
        self.parent_of(self.person('Kid Hale', 'F', born='1830', died='1890'), dad, mum)
        self.build()
        self.assertRegex(self.page(), r'Children per family Too few to say\.')

    def test_statistics_never_name_a_withheld_person(self):
        self.lives(1800, [50, 64, 90])
        self.person('Walter Livesey', 'M', living='true', born='1951')
        self.build()
        self.assertNotIn('Livesey', self.page())
        self.assertNotIn('Walter', self.page())


class NameAndGenerationTests(_Base):
    def test_common_first_names_and_surnames_count_shown_people_only(self):
        for i in range(3):
            self.person(f'Mary Hale{i if i else ""}', 'F', born=str(1800 + i), died=str(1860 + i))
        self.person('Mary Brown', 'F', born='1810', died='1870')
        self.person('John Hale', 'M', born='1801', died='1870')
        self.person('Mary Livesey', 'F', living='true', born='1990')
        self.build()
        text = self.page()
        self.assertIn('Mary 4', text)
        self.assertNotIn('Livesey', text)

    def test_generation_table_counts_the_known_ancestors(self):
        me = self.person('Root Hale', 'F', born='1900', died='1970')
        dad = self.person('Dad Hale', 'M', born='1870', died='1940')
        mum = self.person('Mum Hale', 'F', born='1872', died='1950')
        gdad = self.person('Grandad Hale', 'M', born='1840', died='1910')
        self.parent_of(me, dad, mum)
        self.parent_of(dad, gdad)
        self.config(f'root_person: {me}\nsite:\n  statistics: true\n')
        self.build()
        text = self.page()
        self.assertIn('Parents known 2 of 2', text)
        self.assertIn('Grandparents known 1 of 4', text)


class ReviewFixTests(_Base):
    """Review of PR #496: the figures a relative reads must be the ones the
    records support, and a merged duplicate must not count twice."""

    def tombstone(self, name, survivor, *, living='false', extra=''):
        pid = 'p-' + _letters(self._next())
        rel = f'people/merged_{pid}.md'
        (self.root / rel).write_text(
            f'---\nid: {pid}\nname: {name}\nliving: {living}\nstatus: merged\n'
            f'merged_into: {survivor}\n{extra}---\n', encoding='utf-8')
        self.conn.execute(
            'INSERT INTO persons(id, name, surname, sex, living, tier, status, merged_into, path) '
            'VALUES (?,?,?,?,?,?,?,?,?)',
            (pid, name, name.split()[-1], 'F', living, 'curated', 'merged', survivor, rel))
        return pid

    def test_a_loosely_dated_first_marriage_is_not_replaced_by_a_remarriage(self):
        # Wed in the 1840s (decade only), remarried 1860: no age, not age 40.
        for i in range(3):
            w = self.person(f'Ann{chr(97 + i)} Hale', 'F', born='1820', died='1890')
            self.claim('marriage', '184X', [w], roles={w: 'spouse'})
            self.claim('marriage', '1860', [w], roles={w: 'spouse'})
        self.build()
        self.assertNotIn('40 years', self.page())

    def test_the_first_of_two_well_dated_marriages_counts(self):
        for i in range(3):
            w = self.person(f'Ann{chr(97 + i)} Hale', 'F', born='1820', died='1890')
            self.claim('marriage', '1860', [w], roles={w: 'spouse'})
            self.claim('marriage', '1841', [w], roles={w: 'spouse'})
        self.build()
        self.assertRegex(self.page(), r'Women .*Born in the 1800s 21 years 3 people')

    def _same_wedding_twice(self, vague, dated='1840'):
        # The register says 1840; another record dates the same wedding more
        # loosely. It could be the same wedding, so she still counts.
        for i in range(3):
            w = self.person(f'Ann{chr(97 + i)} Hale', 'F', born='1820', died='1890')
            self.claim('marriage', dated, [w], roles={w: 'spouse'})
            self.claim('marriage', vague, [w], roles={w: 'spouse'})
        self.build()
        self.assertRegex(self.page(),
                         rf'Women .*Born in the 1800s {int(dated) - 1820} years 3 people')

    def test_a_census_married_before_date_does_not_drop_her(self):
        self._same_wedding_twice('[..1850]')

    def test_a_decade_record_of_the_same_wedding_does_not_drop_her(self):
        self._same_wedding_twice('184X', dated='1845')

    def test_a_cousin_marriage_keeps_every_generation(self):
        # Xavier is the mother's father and also the father's mother's father.
        x = self.person('Xavier Hale', 'M', born='1800', died='1870')
        me = self.person('Root Hale', 'F', born='1880', died='1950')
        f = self.person('Fred Hale', 'M', born='1855', died='1920')
        m = self.person('Mona Hale', 'F', born='1835', died='1910')
        fm = self.person('Fiona Hale', 'F', born='1830', died='1900')
        self.parent_of(me, f, m)
        self.parent_of(m, x)
        self.parent_of(f, fm)
        self.parent_of(fm, x)
        self.config(f'root_person: {me}\nsite:\n  statistics: true\n')
        self.build()
        text = self.page()
        self.assertIn('Grandparents known 2 of 4', text)
        self.assertIn('Great-grandparents known 1 of 8', text)

    def test_a_living_starting_person_still_gets_the_generation_table(self):
        # The owner is usually the root person, and living. His row is left
        # off; his parents' line is counted, as the home page's tree shows it.
        me = self.person('Owner Hale', 'M', living='true', born='1951')
        dad = self.person('Dad Hale', 'M', born='1920', died='1990')
        mum = self.person('Mum Hale', 'F', born='1922', died='1999')
        gdad = self.person('Gramps Hale', 'M', born='1890', died='1960')
        self.parent_of(me, dad, mum)
        self.parent_of(dad, gdad)
        # The fixture's parent link carries a placeholder date; his own birth
        # record is what shows he is an adult (a "Private" card on the tree).
        self.conn.execute(
            "UPDATE claims SET date_edtf = '1951' WHERE id IN (SELECT claim_id FROM "
            "claim_persons WHERE person_id = ? AND role = 'child')", (me,))
        self.config(f'root_person: {me}\nsite:\n  statistics: true\n')
        for linked in (False, True):
            with self.subTest(linked=linked):
                self.build(linked=linked)
                text = self.page()
                self.assertIn('Parents known 2 of 2', text)
                self.assertIn('Grandparents known 1 of 4', text)
                self.assertNotIn('Starting person', text)
                self.assertNotIn('Owner', text)

    def test_a_by_request_starting_person_gets_no_generation_table(self):
        me = self.person('Quiet Hale', 'M', living='true', born='1951',
                         extra='restricted: by-request\n')
        dad = self.person('Dad Hale', 'M', born='1920', died='1990')
        mum = self.person('Mum Hale', 'F', born='1922', died='1999')
        self.parent_of(me, dad, mum)
        self.config(f'root_person: {me}\nsite:\n  statistics: true\n')
        for linked in (False, True):
            with self.subTest(linked=linked):
                self.build(linked=linked)
                self.assertNotIn('Generation by generation', self.page())

    def test_a_merged_duplicate_is_counted_once_in_the_workbench(self):
        a = self.person('Zelda Hale', 'F', born='1800', died='1860')
        self.tombstone('Zelda Hale', a)
        self.tombstone('Zelda Hale', a)
        self.conn.commit()
        future = time.time() + 5
        os.utime(self.root / '.cache' / 'index.sqlite', (future, future))
        write_path_manifest(index_manifest_path(self.root), record_path_manifest(self.root))
        with unittest.mock.patch.object(site, '_today', return_value='2026-06-15'):
            site.run_site(self.root, self.out, linked=True, workbench=True)
        self.assertIn('Zelda 1', self.page())

    def test_the_preview_leaves_out_someone_a_merged_duplicate_withholds(self):
        self.lives(1800, [50, 64, 90])
        # Their own sources, so withholding them holds back nobody else's dates.
        a = self.person('Quinn Hale', 'M', born='1801', died='1901', extra='sex: M\n')
        self.tombstone('Quinn Hale', a, extra='restricted: by-request\n')
        b = self.person('Rufus Hale', 'M', born='1802', died='1902', extra='sex: M\n')
        self.tombstone('Rufus Hale', b, living='true')
        for linked in (False, True):
            with self.subTest(linked=linked):
                self.build(linked=linked)
                text = self.page()
                self.assertIn('Born in the 1800s 64 years 3 people', text)
                self.assertNotIn('Quinn', text)
                self.assertNotIn('Rufus', text)


class _Records(_Base):
    """Helpers for the record cards, the birthday chart and the wedding charts."""

    def html(self) -> str:
        return (self.out / 'statistics.html').read_text(encoding='utf-8')

    def section(self, name: str) -> str:
        found = re.search(rf'<section id="{name}".*?</section>', self.html(), re.S)
        return found.group(0) if found else ''

    def words(self, name: str) -> str:
        return re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', self.section(name))).strip()

    def card(self, label: str) -> str:
        for card in re.findall(r'<li class="stat-card">.*?</li>', self.html(), re.S):
            if f'>{label}<' in card:
                return re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', card)).strip()
        return ''

    def titles(self) -> list[str]:
        return re.findall(r'<rect class="heat-day[^>]*><title>([^<]*)</title>', self.html())

    def square(self, day: str) -> str:
        return re.search(rf'<rect class="heat-day (heat-\d)"[^>]*><title>{day}: ', self.html()).group(1)

    def wed(self, a: str, b: str, date: str, **kw) -> str:
        return self.claim('marriage', date, [a, b], roles={a: 'spouse', b: 'spouse'}, **kw)

    def couple(self, n: str, date: str | None = None) -> tuple[str, str]:
        a = self.person(f'Paul{n} Hale', 'M', born='1800', died='1860')
        b = self.person(f'Anna{n} Hale', 'F', born='1801', died='1860')
        if date:
            self.wed(a, b, date)
        return a, b

    def family(self, n: str, kids: int) -> tuple[str, str]:
        a, b = self.couple(n)
        for _ in range(kids):
            self.parent_of(self.person('Kid Hale', 'F', born='1830', died='1890'), a, b)
        return a, b


    def seal(self, own: str, kind: str) -> None:
        """Mark source `own` private: `true` or `by-request`, or `claim` for
        an open source whose facts are each marked restricted."""
        path = self.root / f'sources/vital-record/src_{own}.md'
        text = path.read_text(encoding='utf-8')
        if kind == 'claim':
            ids = [r['id'] for r in self.conn.execute(
                'SELECT id FROM claims WHERE source_id = ? ORDER BY id', (own,))]
            text = text.replace('```yaml\n', '```yaml\n' + ''.join(
                f'- id: {c}\n  type: note\n  value: x\n  status: accepted\n  restricted: true\n'
                for c in ids))
        else:
            # The index stores 1 for any `restricted:` marker on a source.
            text = text.replace('source_type:', f'restricted: {kind}\nsource_type:')
            self.conn.execute('UPDATE sources SET restricted = 1 WHERE id = ?', (own,))
        path.write_text(text, encoding='utf-8')


class RecordCardTests(_Records):
    def test_the_longest_life_is_named_and_linked(self):
        self.person('Ada Hale', born='1800-01-10', died='1870-02-01')
        self.person('Bea Hale', born='1800-01-10', died='1880-02-01')
        cleo = self.person('Cleo Hale', born='1800-05-10', died='1891-02-01')   # 90, not 91
        self.build()
        self.assertEqual(self.card('Longest life'), 'Longest life 90 years Cleo Hale')
        self.assertRegex(self.section('record-holders'), rf'<a [^>]*href="persons/{cleo}\.html"')

    def test_an_age_from_years_alone_reads_as_on_the_persons_page(self):
        self.lives(1800, [50, 60, 90])
        self.build()
        self.assertIn('89 or 90 years', self.card('Longest life'))

    def test_a_tie_names_up_to_three_and_counts_the_rest(self):
        for n in ('Dora', 'Ada', 'Cleo'):
            self.person(f'{n} Hale', born='1800-01-10', died='1880-02-01')
        self.build()
        self.assertEqual(self.card('Longest life'), 'Longest life 80 years Ada Hale Cleo Hale Dora Hale')
        self.person('Bea Hale', born='1800-01-10', died='1880-02-01')
        self.build()
        self.assertEqual(self.card('Longest life'),
                         'Longest life 80 years Ada Hale Bea Hale Cleo Hale and 1 other')
        self.person('Edna Hale', born='1800-01-10', died='1880-02-01')
        self.build()
        self.assertTrue(self.card('Longest life').endswith('Cleo Hale and 2 others'))

    def three_lives(self) -> None:
        for n, died in (('Ada', '1850-02-01'), ('Bea', '1860-02-01'), ('Cleo', '1870-02-01')):
            self.person(f'{n} Hale', born='1800-01-10', died=died)

    def test_a_loosely_dated_life_is_ranked_by_the_age_surely_reached(self):
        for born, died, reads in (
                ('1800~', '1905', 'at least 103 years'),       # born by the end of 1801
                ('[..1800]', '1905', 'at least 104 years'),    # born by the end of 1800
                ('1800', '[1890..]', 'at least 89 years'),     # died in 1890 or later
                ('1800/1803', '1890-06-01', 'at least 86 years')):
            with self.subTest(born=born, died=died):
                self.tearDown()
                self.setUp()
                self.three_lives()
                self.person('Dora Hale', born=born, died=died)
                self.build()
                self.assertEqual(self.card('Longest life'), f'Longest life {reads} Dora Hale')

    def test_a_loose_life_that_surely_reached_less_does_not_win(self):
        # Dora may have been 100, but only 60 is sure.
        self.three_lives()
        self.person('Dora Hale', born='1800/1840', died='1901-01-01')
        self.build()
        self.assertEqual(self.card('Longest life'), 'Longest life 70 years Cleo Hale')

    def test_dates_that_give_no_sure_age_or_an_absurd_one_are_ignored(self):
        self.three_lives()
        self.person('Dora Hale', born='[1800..]', died='1905')      # born who knows when
        self.person('Edna Hale', born='1800', died='[..1905]')      # died who knows when
        self.person('Flora Hale', born='[..1700]', died='1905')     # over 200
        self.person('Greta Hale', born='1850', died='1840')         # died before she was born
        self.build()
        self.assertEqual(self.card('Longest life'), 'Longest life 70 years Cleo Hale')

    def test_an_exact_age_and_a_loose_one_tie_on_what_is_sure(self):
        self.three_lives()
        self.person('Dora Hale', born='1799/1800-01-10', died='1870-02-01')     # 70 or 71
        self.person('Edna Hale', born='1790/1800-01-10', died='1870-02-01')     # 70 to 80
        self.build()
        self.assertEqual(self.card('Longest life'),
                         'Longest life at least 70 years Cleo Hale Dora Hale Edna Hale')

    def test_someone_with_no_death_date_does_not_take_the_card_away(self):
        for n, died in (('Ada', '1850-02-01'), ('Bea', '1860-02-01'), ('Cleo', '1870-02-01')):
            self.person(f'{n} Hale', born='1800-01-10', died=died)
        self.person('Dora Hale', born='1790')
        self.build()
        self.assertEqual(self.card('Longest life'), 'Longest life 70 years Cleo Hale')

    def test_a_life_of_112_years_counts_and_one_of_121_does_not(self):
        for n, died in (('Ada', '1850-02-01'), ('Bea', '1860-02-01'), ('Cleo', '1912-02-01'),
                        ('Dora', '1921-02-01')):
            self.person(f'{n} Hale', born='1800-01-01', died=died)
        self.build()
        self.assertEqual(self.card('Longest life'), 'Longest life 112 years Cleo Hale')

    def test_an_age_surely_reached_by_both_is_a_tie(self):
        # Ada was 90; Bea was 90 or 91.
        self.person('Ada Hale', born='1800-01-10', died='1890-02-01')
        self.person('Bea Hale', born='1800-01-10', died='1890')
        self.conn.execute("UPDATE claims SET date_edtf = '1891', date_min = '1891-01-01', date_max = '1891-12-31' "
                          "WHERE type = 'death' AND date_edtf = '1890'")
        self.person('Cleo Hale', born='1800-01-10', died='1850-02-01')
        self.build()
        self.assertEqual(self.card('Longest life'), 'Longest life 90 or 91 years Ada Hale Bea Hale')

    def test_the_largest_family_names_the_couple(self):
        self.family('One', 1)
        self.family('Two', 4)
        self.family('Three', 2)
        self.build()
        self.assertEqual(self.card('Largest family'),
                         'Largest family 4 children PaulTwo Hale and AnnaTwo Hale')

    def test_a_living_child_is_not_in_the_largest_family(self):
        a, b = self.family('One', 2)
        self.parent_of(self.person('Alive Hale', living='true', born='1990'), a, b)
        self.family('Two', 1)
        self.family('Three', 1)
        self.build()
        self.assertIn('2 children', self.card('Largest family'))

    def test_cards_with_nothing_sound_to_say_are_left_off(self):
        self.lives(1800, [50, 60])
        self.family('One', 3)       # one family is no contest
        self.build()
        for label in ('Largest family', 'Most common birthday', 'Most common wedding day',
                      'Most common wedding month'):
            self.assertEqual(self.card(label), '')
        self.assertNotIn('Largest family', self.html())

    def test_no_cards_no_section(self):
        self.lives(1800, [50, 60])
        self.build()
        self.assertEqual(self.section('record-holders'), '')

    def test_the_most_common_birthday(self):
        for d in ('1801-06-14', '1802-06-14', '1803-06-14', '1804-03-02'):
            self.person('Mary Hale', born=d, died='1870')
        self.build()
        self.assertEqual(self.card('Most common birthday'), 'Most common birthday 14 June 3 people')

    def test_tied_birthdays_are_both_given_and_a_wide_tie_is_no_record(self):
        for d in ('06-14', '03-02'):
            for y in (1801, 1802):
                self.person('Mary Hale', born=f'{y}-{d}', died='1870')
        self.build()
        self.assertEqual(self.card('Most common birthday'),
                         'Most common birthday 2 March and 14 June 2 people each')
        for d in ('07-01', '08-01'):
            for y in (1801, 1802):
                self.person('Mary Hale', born=f'{y}-{d}', died='1870')
        self.build()
        self.assertEqual(self.card('Most common birthday'), '')

    def test_the_most_common_wedding_day_and_month(self):
        # 14 April 1865 was a Friday (Lincoln was shot), so was the 21st;
        # 1 January 1900 was a Monday.
        for n, d in (('One', '1865-04-14'), ('Two', '1865-04-21'), ('Three', '1900-01-01')):
            self.couple(n, d)
        self.build()
        self.assertEqual(self.card('Most common wedding day'),
                         'Most common wedding day Friday 2 of 3 weddings')
        self.assertEqual(self.card('Most common wedding month'),
                         'Most common wedding month April 2 of 3 weddings')


class BirthdayChartTests(_Records):
    def test_a_square_for_every_day_with_its_count(self):
        for d in ('1801-06-14', '1802-06-14', '1804-02-29', '1805', '1806-06'):
            self.person('Mary Hale', born=d, died='1870')
        self.build()
        titles = self.titles()
        self.assertEqual(len(titles), 366)
        self.assertIn('14 June: 2 birthdays', titles)
        self.assertIn('29 February: 1 birthday', titles)
        self.assertEqual(sum('no birthdays' in t for t in titles), 364)
        words = self.words('birthdays')
        self.assertIn('June 2 14 (2)', words)
        self.assertIn('February 1 29 (1)', words)

    def test_an_empty_day_one_birthday_and_two_are_three_looks(self):
        for d in ('1801-06-14', '1802-06-14', '1804-02-29'):
            self.person('Mary Hale', born=d, died='1870')
        self.build()
        looks = {self.square(d) for d in ('14 June', '29 February', '1 January')}
        self.assertEqual(len(looks), 3)
        self.assertEqual(self.square('1 January'), 'heat-0')

    def test_the_shades_cover_every_count_once(self):
        for top in range(1, 40):
            scale = site._heat_scale(top)
            covered = [n for lo, hi, _s in scale for n in range(lo, hi + 1)]
            self.assertEqual(covered, list(range(1, top + 1)))
            shades = [s for _lo, _hi, s in scale]
            self.assertEqual(shades, sorted(set(shades)))
            self.assertEqual(shades[-1], 5)

    def test_a_person_with_two_birth_records_counts_once(self):
        a = self.person('Mary Hale', born='1801-06-14', died='1870')
        self.claim('birth', '1801-06-14', [a])      # the same day from another record
        self.claim('birth', '1801-06-14', [a])
        self.claim('birth', '1801-07-15', [a])      # and one that disagrees
        for d in ('1802-03-02', '1803-03-03'):
            self.person('Ann Hale', born=d, died='1870')
        self.build()
        counted = [t for t in self.titles() if 'no birthdays' not in t]
        self.assertEqual(sorted(counted),
                         ['14 June: 1 birthday', '2 March: 1 birthday', '3 March: 1 birthday'])

    def test_the_chart_can_be_scrolled_from_the_keyboard(self):
        for d in ('1801-06-14', '1802-06-14', '1804-02-29'):
            self.person('Mary Hale', born=d, died='1870')
        self.build()
        self.assertEqual(self.html().count(
            '<div class="heat-box" tabindex="0" role="region" '
            'aria-label="Birthdays on each day of the year">'), 1)

    def test_too_few_birthdays(self):
        for d in ('1801-06-14', '1802-06-14'):
            self.person('Mary Hale', born=d, died='1870')
        self.build()
        self.assertEqual(self.words('birthdays'), 'Birthdays Too few to say.')

    def test_the_drawings_are_well_formed_and_carry_no_colour_of_their_own(self):
        for d in ('1865-04-14', '1865-04-21', '1900-01-01'):
            self.couple(d[2:4] + d[8:], d)
            self.person('Mary Hale', born=d, died='1901')
        self.build()
        drawings = re.findall(r'<svg class="stats-chart.*?</svg>', self.html(), re.S)
        self.assertGreaterEqual(len(drawings), 3)
        for svg in drawings:
            ElementTree.fromstring(svg)
            self.assertNotRegex(svg, r'#[0-9a-fA-F]{3,6}\b|rgb')


class WeddingChartTests(_Records):
    def _row(self, label: str) -> str:
        found = re.search(rf'<th scope="row">{label}</th><td>(\d+)</td>', self.section('when-they-married'))
        return found.group(1) if found else ''

    def test_a_marriage_with_two_records_counts_once(self):
        a, b = self.couple('One', '1865-04-14')
        self.wed(a, b, '1865-04-14')
        self.wed(b, a, '1865-04')                   # a paper that gives only the month
        self.claim('marriage', '1865-04-14', [a], roles={a: 'spouse'})   # one that names only him
        self.couple('Two', '1865-04-21')
        self.couple('Three', '1900-01-01')
        self.build()
        self.assertEqual((self._row('Friday'), self._row('Monday'), self._row('Sunday')), ('2', '1', '0'))
        self.assertEqual((self._row('April'), self._row('January'), self._row('June')), ('2', '1', '0'))

    def test_records_that_disagree_are_still_one_wedding(self):
        a, b = self.couple('One', '1865-04-14')
        self.wed(a, b, '1865-04-14')
        self.wed(a, b, '1866-05-15')
        self.couple('Two', '1865-04-21')
        self.couple('Three', '1900-01-01')
        self.build()
        self.assertEqual((self._row('April'), self._row('May')), ('2', '0'))

    def test_a_second_marriage_is_a_second_wedding(self):
        a, _b = self.couple('One', '1865-04-14')
        c = self.person('Clara Hale', born='1810', died='1910')
        self.wed(a, c, '1900-01-01')
        self.couple('Two', '1865-04-21')
        self.build()
        self.assertEqual((self._row('April'), self._row('January')), ('2', '1'))

    def test_weddings_before_1752_are_in_the_month_chart_only(self):
        for n, d in (('One', '1865-04-14'), ('Two', '1865-04-21'), ('Three', '1900-01-01')):
            self.couple(n, d)
        self.build()
        self.assertNotIn('1752', self.words('when-they-married'))
        self.couple('Four', '1751-04-10')
        self.build()
        self.assertEqual(self._row('April'), '3')
        days = [int(self._row(d)) for d in ('Sunday', 'Monday', 'Tuesday', 'Wednesday',
                                            'Thursday', 'Friday', 'Saturday')]
        self.assertEqual(sum(days), 3)
        self.assertIn('Counts weddings from 1752 on, when the calendar changed.',
                      self.words('when-they-married'))

    def test_weddings_in_1752_itself_are_in_both_charts(self):
        # 1 December 1752 was a Friday.
        for n in ('One', 'Two', 'Three'):
            self.couple(n, '1752-12-01')
        self.build()
        self.assertEqual((self._row('Friday'), self._row('December')), ('3', '3'))
        self.assertNotIn('1752', self.words('when-they-married'))

    def one_record_each(self, n: str, his: str, hers: str) -> tuple[str, str]:
        """A couple with one record that names only him and one only her."""
        a, b = self.couple(n)
        self.claim('marriage', his, [a], roles={a: 'spouse'})
        self.claim('marriage', hers, [b], roles={b: 'spouse'})
        return a, b

    def tie(self, a: str, b: str) -> None:
        for x, y in ((a, b), (b, a)):
            self.conn.execute('INSERT INTO relationships(person_id, rel, other_id, claim_id) '
                              "VALUES (?, 'spouse', ?, NULL)", (x, y))

    def test_one_record_for_each_spouse_is_one_wedding_when_they_are_a_couple(self):
        for how in ('a joint record with no date', 'a tie on their records'):
            with self.subTest(how):
                self.tearDown()
                self.setUp()
                for n in ('One', 'Two', 'Three'):
                    a, b = self.one_record_each(n, '1865-04-14', '1865-04-14')
                    if how.startswith('a tie'):
                        self.tie(a, b)
                    else:
                        self.wed(a, b, '')
                self.build()
                self.assertIn('3 of 3 weddings', self.card('Most common wedding day'))
                self.assertEqual(self._row('April'), '3')

    def test_his_day_and_her_month_are_one_wedding(self):
        for n in ('One', 'Two', 'Three'):
            self.tie(*self.one_record_each(n, '1865-04-14', '1865-04'))
        self.build()
        self.assertEqual((self._row('April'), self._row('Friday')), ('3', '3'))

    def test_records_of_two_people_nothing_ties_together_stay_apart(self):
        for n in ('One', 'Two', 'Three'):
            self.one_record_each(n, '1865-04-14', '1865-04-14')
        self.build()
        self.assertEqual(self._row('April'), '6')

    def test_a_couples_records_that_rule_each_other_out_stay_apart(self):
        for n in ('One', 'Two', 'Three'):
            self.tie(*self.one_record_each(n, '1841-02-03', '1865-04-14'))
        self.build()
        self.assertEqual((self._row('February'), self._row('April')), ('3', '3'))

    def test_two_marriages_that_name_no_spouse_are_two_weddings(self):
        for n in ('Ann', 'Bea', 'Cleo'):
            w = self.person(f'{n} Hale', 'F', born='1820', died='1890')
            self.claim('marriage', '1841-02-03', [w], roles={w: 'spouse'})
            self.claim('marriage', '1841-02', [w], roles={w: 'spouse'})     # the first again
            self.claim('marriage', '1860-06-07', [w], roles={w: 'spouse'})
        self.build()
        self.assertEqual((self._row('February'), self._row('June')), ('3', '3'))
        # The age at first marriage on the same page reads the first of them.
        self.assertRegex(self.page(), r'Women .*Born in the 1800s 21 years 3 people')

    def test_two_marriages_each_recorded_for_him_and_for_her(self):
        for n in ('One', 'Two', 'Three'):
            a, b = self.one_record_each(n, '1841-02-03', '1841-02-03')
            c = self.person('Clara Hale', born='1802', died='1870')
            self.claim('marriage', '1860-06-07', [a], roles={a: 'spouse'})
            self.claim('marriage', '1860-06-07', [c], roles={c: 'spouse'})
            self.tie(a, b)
            self.tie(a, c)
        self.build()
        self.assertEqual((self._row('February'), self._row('June')), ('3', '3'))

    def single(self, pid: str, date: str) -> None:
        self.claim('marriage', date, [pid], roles={pid: 'spouse'})

    def test_her_day_counts_beside_his_better_supported_year(self):
        for remarried in (False, True):
            with self.subTest(remarried=remarried):
                self.tearDown()
                self.setUp()
                for n in ('One', 'Two', 'Three'):
                    a, b = self.couple(n)
                    self.tie(a, b)
                    self.single(a, '1867~')
                    self.claim('marriage', '1867~', [a], roles={a: 'spouse'},
                               sid=self.ensure_source('s-' + _letters(self._next())))
                    self.single(b, '1865-04-14')
                    if remarried:
                        self.wed(a, self.person('Clara Hale'), '1900-01-01')
                self.build()
                self.assertEqual((self._row('April'), self._row('Friday')), ('3', '3'))
                self.assertEqual(self._row('January'), '3' if remarried else '0')

    def test_her_day_counts_beside_joint_records_of_the_year(self):
        for n in ('One', 'Two', 'Three'):
            a, b = self.couple(n, '1865')
            self.wed(a, b, '1865', sid=self.ensure_source('s-' + _letters(self._next())))
            self.single(b, '1865-04-14')
        self.build()
        self.assertEqual((self._row('April'), self._row('Friday')), ('3', '3'))

    def test_a_weak_day_that_contradicts_the_best_year_is_not_used(self):
        for n in ('One', 'Two', 'Three', 'Four'):
            a, b = self.couple(n)
            for _ in range(3):
                self.wed(a, b, '1865', sid=self.ensure_source('s-' + _letters(self._next())))
            # Couple Four's odd record agrees with the year, so it counts.
            self.wed(a, b, '1865-06-14' if n == 'Four' else '1870-04-14',
                     sid=self.ensure_source('s-' + _letters(self._next())))
        for n in ('Five', 'Six'):
            self.couple(n, '1866-06-14')
        self.build()
        self.assertEqual((self._row('June'), self._row('April')), ('3', '0'))

    def test_an_undated_record_does_not_hide_a_wedding(self):
        for n in ('One', 'Two', 'Three'):
            a, b = self.couple(n, '1865-04-14')
            for _ in range(3):
                self.wed(a, b, '', sid=self.ensure_source('s-' + _letters(self._next())))
        self.build()
        self.assertEqual(self._row('April'), '3')

    def test_a_private_fact_of_an_open_source_counts_on_the_preview_alone(self):
        for linked in (False, True):
            with self.subTest(linked=linked):
                self.tearDown()
                self.setUp()
                for n in ('One', 'Two', 'Three'):
                    a, b = self.couple(n, '1865')
                    own = self.ensure_source('s-' + _letters(self._next()))
                    self.wed(a, b, '1865-04-14', sid=own)
                    self.seal(own, 'claim')
                    self.couple(n + 'Open', '1866-06-14')
                self.build(linked=linked)
                self.assertEqual((self._row('April'), self._row('June')),
                                 ('3' if linked else '0', '3'))

    def _open_month_and_private_day(self, month: str) -> None:
        for n in ('One', 'Two', 'Three'):
            a, b = self.couple(n, month)
            own = self.ensure_source('s-' + _letters(self._next()))
            self.wed(a, b, '1865-04-15', sid=own)
            self.seal(own, 'true')

    def test_an_open_month_counts_beside_a_private_day(self):
        for month, name in (('1865-04', 'April'), ('1865-05', 'May')):
            for linked in (False, True):
                with self.subTest(month=month, linked=linked):
                    self.tearDown()
                    self.setUp()
                    self._open_month_and_private_day(month)
                    self.build(linked=linked)
                    self.assertEqual(self._row(name), '3')
                    self.assertEqual(self.card('Most common wedding month'),
                                     f'Most common wedding month {name} 3 of 3 weddings')
                    # The private day is in neither chart.
                    self.assertIn('By day of the week Too few to say.', self.words('when-they-married'))

    def test_a_private_tie_joins_nobody_on_the_shared_site(self):
        for n in ('One', 'Two', 'Three'):
            a, b = self.one_record_each(n, '1865-04-14', '1865-04-14')
            own = self.ensure_source('s-' + _letters(self._next()))
            cid = self.claim('relationship', '', [a, b], sid=own)
            for x, y in ((a, b), (b, a)):
                self.conn.execute('INSERT INTO relationships(person_id, rel, other_id, claim_id) '
                                  "VALUES (?, 'spouse', ?, ?)", (x, y, cid))
            self.seal(own, 'claim')
        self.build(linked=False)
        self.assertEqual(self._row('April'), '6')
        self.build(linked=True)
        self.assertEqual(self._row('April'), '3')

    def test_a_man_with_two_wives_is_matched_to_the_one_with_his_day(self):
        # Hers is the first wife's record, but only the second gives his day.
        for n in ('One', 'Two', 'Three'):
            a, first = self.one_record_each(n, '1865-04-14', '1865-04')
            second = self.person('Clara Hale')
            self.single(second, '1865-04-14')
            self.tie(a, first)
            self.tie(a, second)
        self.build()
        self.assertEqual((self._row('April'), self._row('Friday')), ('6', '3'))

    def test_one_record_of_his_is_never_two_weddings(self):
        for n in ('One', 'Two', 'Three'):
            a, first = self.one_record_each(n, '1865-04-14', '1865-04')
            second = self.person('Clara Hale')
            self.single(second, '1865-04')
            self.tie(a, first)
            self.tie(a, second)
        self.build()
        self.assertEqual((self._row('April'), self._row('Friday')), ('6', '3'))

    def test_her_day_must_agree_with_every_record_of_his(self):
        # "About 1866" would allow March 1867; his own 14 April 1865 does not.
        for n in ('One', 'Two', 'Three'):
            a, b = self.one_record_each(n, '1865-04-14', '1867-03-01')
            self.single(a, '1866~')
            self.tie(a, b)
        self.build()
        self.assertEqual((self._row('April'), self._row('March')), ('3', '3'))

    def test_a_wedding_known_to_the_month_is_in_the_month_chart_only(self):
        for n in ('One', 'Two', 'Three'):
            self.couple(n, '1865-04')
        self.build()
        self.assertEqual(self._row('April'), '3')
        self.assertIn('By day of the week Too few to say.', self.words('when-they-married'))

    def test_too_few_weddings(self):
        self.couple('One', '1865-04-14')
        self.couple('Two', '1865-04-21')
        self.build()
        self.assertEqual(self.words('when-they-married'), 'When they married Too few to say.')


class RecordPrivacyTests(_Records):
    """No card or chart counts or names anyone the older figures leave out,
    on the shared site or in the owner's preview."""

    def test_nobody_withheld_is_counted_or_named(self):
        for n, d in (('One', '1865-04-14'), ('Two', '1865-04-21'), ('Three', '1900-01-01')):
            self.couple(n, d)
        for d in ('1801-06-14', '1802-06-14', '1803-03-02'):
            self.person('Mary Hale', born=d, died='1870')
        for name, living, extra in (('Alive', 'true', ''), ('Maybe', 'unknown', ''),
                                    ('Secret', 'false', 'restricted: true\n'),
                                    ('Quiet', 'false', 'restricted: by-request\n')):
            # Everything about them is in a source of its own, so that
            # withholding it holds back nobody else's dates.
            own = self.ensure_source('s-' + _letters(self._next()))
            with unittest.mock.patch.object(self, 'ensure_source', return_value=own):
                gone = self.person(f'{name} Hale', living=living, extra=extra,
                                   born='1804-03-02', died='1910-01-01')     # the longest life
                wife = self.person('Ruth Hale')
                self.wed(gone, wife, '1890-05-05')
                for _ in range(5):
                    self.parent_of(self.person('Kid Hale'), gone, wife)
        for linked in (False, True):
            with self.subTest(linked=linked):
                self.build(linked=linked)
                text = self.page()
                for name in ('Alive', 'Maybe', 'Secret', 'Quiet'):
                    self.assertNotIn(name, text)
                self.assertIn('68 or 69 years Mary Hale', self.card('Longest life'))   # 1801 to 1870
                self.assertEqual(self.card('Largest family'), '')
                self.assertIn('14 June 2 people', self.card('Most common birthday'))
                self.assertIn('2 March: 1 birthday', self.titles())
                self.assertIn('2 of 3 weddings', self.card('Most common wedding day'))
                self.assertIn('<th scope="row">May</th><td>0</td>', self.section('when-they-married'))

    def sealed_records(self, kind: str) -> None:
        """An open family of three couples, and beside it private records: a
        restricted source, a by-request source, or facts marked restricted in
        an open one. Zelda and her husband are dead and open, and everything
        about them is private. Yolanda's and one couple's dates are private
        too, though an open record gives the same dates."""
        couples = []
        for n, d in (('One', '1865-04-14'), ('Two', '1865-04-21'), ('Three', '1900-01-01')):
            couples.append(self.couple(n, d))
        for i, (a, b) in enumerate(couples):
            for _ in range(2 if i == 0 else 1):
                self.parent_of(self.person('Kid Hale'), a, b)
        for d in ('1801-06-14', '1802-06-14', '1803-07-04'):
            self.person('Mary Hale', born=d, died='1870')
        yolanda = self.person('Yolanda Hale', born='1804-03-02')
        four = self.couple('Four', '1890-05-05')
        own = self.ensure_source('s-' + _letters(self._next()))
        with unittest.mock.patch.object(self, 'ensure_source', return_value=own):
            self.claim('birth', '1804-03-02', [yolanda])
            self.wed(*four, '1890-05-05')
            zelda = self.person('Zelda Hale', born='1790-03-02', died='1900-01-01')
            zack = self.person('Zack Hale', 'M', born='1791-03-02', died='1899-01-01')
            self.wed(zelda, zack, '1891-05-05')
            for _ in range(5):
                self.parent_of(self.person('Kid Hale'), zelda, zack)
        self.seal(own, kind)

    def _assert_charts_leave_the_private_records_out(self):
        self.assertIn('2 March: no birthdays', self.titles())
        self.assertEqual(sum('no birthdays' not in t for t in self.titles()), 2)
        section = self.section('when-they-married')
        self.assertIn('<th scope="row">May</th><td>0</td>', section)
        self.assertIn('<th scope="row">April</th><td>2</td>', section)
        self.assertEqual(self.card('Most common birthday'), 'Most common birthday 14 June 2 people')
        self.assertEqual(self.card('Most common wedding day'),
                         'Most common wedding day Friday 2 of 3 weddings')
        self.assertEqual(self.card('Most common wedding month'),
                         'Most common wedding month April 2 of 3 weddings')

    def _shared_site_leaves_out(self, kind: str):
        self.sealed_records(kind)
        self.build(linked=False)
        self._assert_charts_leave_the_private_records_out()
        self.assertEqual(self.card('Longest life'), 'Longest life 68 or 69 years Mary Hale')
        self.assertIn('2 children PaulOne Hale', self.card('Largest family'))
        self.assertNotIn('Zelda', self.section('record-holders'))

    def test_a_restricted_source_is_in_no_chart_or_card(self):
        self._shared_site_leaves_out('true')

    def test_a_by_request_source_is_in_no_chart_or_card(self):
        self._shared_site_leaves_out('by-request')

    def test_a_restricted_fact_is_in_no_chart_or_card(self):
        self._shared_site_leaves_out('claim')

    def test_the_preview_keeps_restricted_sources_out_of_the_charts_only(self):
        # TOOLING 12: the owner's preview takes a life and a family from every
        # record, as its other pages do, and the days from the calendar page's.
        self.sealed_records('true')
        self.build(linked=True)
        self._assert_charts_leave_the_private_records_out()
        self.assertEqual(self.card('Longest life'), 'Longest life 109 years Zelda Hale')
        self.assertIn('5 children Zelda Hale', self.card('Largest family'))

    def test_two_builds_with_every_part_write_the_same_bytes(self):
        for n, d in (('One', '1865-04-14'), ('Two', '1865-04-21'), ('Three', '1900-01-01')):
            self.couple(n, d)
            self.person('Mary Hale', born=d, died='1901')
        self.build()
        first = (self.out / 'statistics.html').read_bytes()
        self.build()
        self.assertEqual(first, (self.out / 'statistics.html').read_bytes())
        names = re.findall(r'<section id="([\w-]+)"', self.html())
        self.assertEqual(names[:4], ['record-holders', 'birthdays', 'when-they-married',
                                     'how-long-they-lived'])


if __name__ == '__main__':
    unittest.main()
