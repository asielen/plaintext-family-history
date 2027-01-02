"""
test_site_statistics.py: the optional "Family statistics" page (TOOLING 12,
"Optional panels").

What a relative sees when the owner turns `site: statistics: true` on: one page
that says how long the family lived, how old they were when they married and
how many children they had, by half-century, plus the commonest names. Off
unless asked for. The page counts only people the site already shows, and never a living, unknown, restricted or by-request person, so a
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
    def test_median_age_at_death_by_half_century_of_birth(self):
        self.lives(1800, [50, 64, 90])        # median 64
        self.lives(1700, [30, 40, 80, 90])    # median 60
        self.build()
        text = self.page()
        self.assertIn('Born 1800 to 1849 64 years 3 people', text)
        self.assertIn('Born 1700 to 1749 60 years 4 people', text)

    def test_a_birth_known_only_to_the_decade_is_not_counted(self):
        self.lives(1800, [50, 64, 90])
        self.person('Vague Hale', 'M', born='184X', died='1900')
        self.build()
        self.assertIn('Born 1800 to 1849 64 years 3 people', self.page())

    def test_an_about_date_is_counted(self):
        self.lives(1800, [50, 64])
        self.person('About Hale', 'M', born='1849~', died='1913')    # 64 years
        self.build()
        self.assertIn('Born 1800 to 1849 64 years 3 people', self.page())

    def test_fewer_than_three_people_is_too_few_to_say(self):
        self.lives(1800, [50, 64, 90])
        self.lives(1700, [30, 40])
        self.build()
        self.assertIn('Born 1700 to 1749 Too few to say. 2 people', self.page())

    def test_one_long_life_does_not_move_the_median(self):
        self.lives(1800, [60, 62, 64, 66, 118])
        self.build()
        self.assertIn('Born 1800 to 1849 64 years 5 people', self.page())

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
        self.assertRegex(text, r'Women .*Born 1800 to 1849 22 years 3 people')
        self.assertRegex(text, r'Men .*Born 1800 to 1849 28 years 3 people')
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
                self.assertIn('Born 1800 to 1849 64 years 3 people', text)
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
        couple(2, living_kids=5)      # the living children are not counted
        couple(2)
        couple(3)
        couple(1, living_kids=1)      # one counted child: not a family size
        couple(9, mum_living=True)    # one parent is living: not a family here
        self.build()
        self.assertIn('First child born 1800 to 1849 2 children 3 families', self.page())
        self.assertIn('Counts families with two or more children shown on this site.', self.page())

    def test_fewer_than_three_families_is_too_few_to_say(self):
        dad = self.person('Paul Hale', 'M', born='1800', died='1870')
        mum = self.person('Anna Hale', 'F', born='1802', died='1880')
        self.parent_of(self.person('Kid Hale', 'F', born='1830', died='1890'), dad, mum)
        self.build()
        self.assertNotIn('Children per family', self.page())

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

    def test_the_page_is_the_same_whoever_the_site_starts_from(self):
        # Owner's rule: nothing on the site counts from the home or root person.
        me = self.person('Root Hale', 'F', born='1900', died='1970')
        dad = self.person('Dad Hale', 'M', born='1870', died='1940')
        mum = self.person('Mum Hale', 'F', born='1872', died='1950')
        self.parent_of(me, dad, mum)

        def article() -> str:
            self.build()
            raw = (self.out / 'statistics.html').read_text(encoding='utf-8')
            return re.search(r'<article class="statistics">.*?</article>', raw, re.S).group(0)

        plain = article()
        for setting in (f'root_person: {me}\nsite:\n  statistics: true\n',
                        f'site:\n  statistics: true\n  home_person: {me}\n'):
            self.config(setting)
            self.assertEqual(article(), plain)
        for word in ('eneration', 'tarting person', 'randparent', 'irect line'):
            self.assertNotIn(word, plain)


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
        self.assertRegex(self.page(), r'Women .*Born 1800 to 1849 21 years 3 people')

    def _same_wedding_twice(self, vague, dated='1840'):
        # The register says 1840; another record dates the same wedding more
        # loosely. It could be the same wedding, so she still counts.
        for i in range(3):
            w = self.person(f'Ann{chr(97 + i)} Hale', 'F', born='1820', died='1890')
            self.claim('marriage', dated, [w], roles={w: 'spouse'})
            self.claim('marriage', vague, [w], roles={w: 'spouse'})
        self.build()
        self.assertRegex(self.page(),
                         rf'Women .*Born 1800 to 1849 {int(dated) - 1820} years 3 people')

    def test_a_census_married_before_date_does_not_drop_her(self):
        self._same_wedding_twice('[..1850]')

    def test_a_decade_record_of_the_same_wedding_does_not_drop_her(self):
        self._same_wedding_twice('184X', dated='1845')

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
                self.assertIn('Born 1800 to 1849 64 years 3 people', text)
                self.assertNotIn('Quinn', text)
                self.assertNotIn('Rufus', text)


class _Records(_Base):
    """Helpers for the record cards, the birthday chart and the wedding charts."""

    def html(self) -> str:
        # The page prints curly apostrophes; the tests type straight ones.
        return (self.out / 'statistics.html').read_text(encoding='utf-8').replace('\u2019', "'")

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
        self.assertEqual(self.section('birthdays'), '')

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
        self.assertRegex(self.page(), r'Women .*Born 1800 to 1849 21 years 3 people')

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
                    self.assertNotIn('By day of the week', self.words('when-they-married'))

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
        self.assertNotIn('By day of the week', self.words('when-they-married'))

    def test_too_few_weddings(self):
        self.couple('One', '1865-04-14')
        self.couple('Two', '1865-04-21')
        self.build()
        self.assertEqual(self.section('when-they-married'), '')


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
        self.assertEqual(names, ['record-holders', 'birthdays', 'when-they-married', 'through-time',
                                 'how-long-they-lived', 'age-at-marriage', 'common-names'])


class _HalfCentury(_Records):
    def row(self, section: str, label: str) -> str:
        found = re.search(rf'<tr><th scope="row">{label}</th>(.*?)</tr>', self.section(section), re.S)
        return re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', found.group(1))).strip() if found else ''

    def parent(self, name: str, sex: str, born: str, died: str = '1899') -> str:
        return self.person(f'{name} Hale', sex, born=born, died=died)

    def child(self, born: str, *parents: str) -> str:
        kid = self.person('Kid Hale', born=born, died='1899')
        self.parent_of(kid, *parents)
        return kid


class HalfCenturyTests(_HalfCentury):
    def test_half_centuries_turn_at_00_and_50(self):
        for born, ages in ((1699, (60, 61, 62)), (1700, (40, 41, 42)),
                           (1749, (43, 44, 45)), (1750, (70, 71, 72))):
            for age in ages:
                self.person('Mary Hale', born=str(born), died=str(born + age))
        self.build()
        self.assertEqual(self.row('how-long-they-lived', 'Born 1650 to 1699'), '61 years 3 people')
        self.assertEqual(self.row('how-long-they-lived', 'Born 1700 to 1749'), '43 years 6 people')  # 42.5
        self.assertEqual(self.row('how-long-they-lived', 'Born 1750 to 1799'), '71 years 3 people')

    def ends(self, label: str) -> str:
        rows = re.findall(rf'<tr><th scope="row">{label}</th>(.*?)</tr>',
                          self.section('how-long-they-lived'), re.S)
        return re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', rows[1])).strip()

    def test_who_died_before_5_and_who_reached_80(self):
        for died in ('1810', '1812-03-01', '1814-12-31', '1815-01-10',    # 0, 1 or 2, 4, 5
                     '1890-01-09', '1890-01-10', '1850', '1900'):         # 79, 80, 40, 90
            self.person('Mary Hale', born='1810-01-10', died=died)
        self.person('Mary Hale', born='1860', died='1861')
        self.build()
        self.assertEqual(self.ends('Born 1800 to 1849'), '38% (3 of 8) 25% (2 of 8)')
        self.assertEqual(self.ends('Born 1850 to 1899'), 'Too few to say.')
        svgs = re.findall(r'<svg class="stats-chart".*?</svg>', self.section('how-long-they-lived'), re.S)
        self.assertEqual(len(svgs), 3)
        self.assertIn('>38%<', svgs[1])
        self.assertIn('>25%<', svgs[2])
        self.assertNotIn('1850', svgs[1])

    def test_years_alone_go_by_their_difference(self):
        for died in ('1804', '1805', '1879', '1880'):
            self.person('Mary Hale', born='1800', died=died)
        self.build()
        self.assertEqual(self.ends('Born 1800 to 1849'), '25% (1 of 4) 25% (1 of 4)')

    def test_a_half_century_waits_until_everyone_born_in_it_would_be_90(self):
        # Only the dead are counted, so a recent half-century holds only
        # those who died young. Marriages and parents are not so skewed.
        dad = self.person('Paul Hale', 'M', born='1920', died='1990')
        for born, age in ((1955, 2), (1960, 3), (1965, 25), (1970, 40), (1980, 30)):
            kid = self.person('Mary Hale', born=str(born), died=str(born + age),
                              married=str(born + 20) if age > 20 else None)
            self.parent_of(kid, dad)
        self.lives(1800, [50, 60, 85])
        for today, shown in (('2026-06-15', False), ('2088-12-31', False), ('2089-01-01', True)):
            with self.subTest(today):
                self.build(today=today)
                words = self.words('how-long-they-lived')
                self.assertIn('Born 1800 to 1849 60 years 3 people', words)
                self.assertEqual('1950 to 1999' in words, shown)
                self.assertEqual('40% (2 of 5)' in words, shown)
                self.assertEqual(self.row('age-at-marriage', 'Born 1950 to 1999'), '20 years 3 people')
                self.assertIn('(5 children)', self.row('parents-ages', 'Born 1950 to 1999'))
                self.assertTrue(self.alive(1960))       # still in the family through time

    def test_a_family_all_born_lately_is_still_in_the_family_through_time(self):
        for born in ('1955', '1960', '1965'):
            self.person('Mary Hale', born=born, died='1990')
        self.build()
        self.assertEqual(self.section('how-long-they-lived'), '')
        self.assertEqual(self.alive(1965), '3')
        self.assertIn('Counts people who have died and whose birth and death years are both known.',
                      self.words('through-time'))

    # - the family through time -

    def alive(self, year: int) -> str:
        return self.row('through-time', str(year))

    def test_how_many_were_alive_in_each_year(self):
        self.person('Ada Hale', born='1800', died='1840')
        self.person('Bea Hale', born='1810', died='1850')
        self.person('Cleo Hale', born='1830', died='1860')
        self.person('Dora Hale', born='1700')               # no death: not counted
        self.person('Edna Hale', born='183X', died='1860')  # born in some year of ten
        self.person('Flora Hale', born='1835', died='[1850..]')
        self.build()
        self.assertEqual([self.alive(y) for y in (1800, 1810, 1830, 1840, 1845, 1850, 1855, 1860)],
                         ['1', '2', '3', '3', '2', '2', '1', '1'])
        self.assertEqual((self.alive(1700), self.alive(1861)), ('', ''))
        self.assertEqual(self.card('Most alive in one year'),
                         'Most alive in one year 1830 to 1840 3 people each year')
        self.assertIn('>1830 to 1840: 3 people</text>', self.section('through-time'))

    def test_a_single_best_year_and_two_apart(self):
        for born, died in (('1800', '1820'), ('1810', '1820'), ('1820', '1850')):
            self.person('Mary Hale', born=born, died=died)
        self.build()
        self.assertEqual(self.card('Most alive in one year'), 'Most alive in one year 1820 3 people')
        self.person('Mary Hale', born='1840', died='1850')
        self.person('Mary Hale', born='1850', died='1860')
        self.build()
        self.assertEqual(self.card('Most alive in one year'),
                         'Most alive in one year 1820 and 1850 3 people each year')

    def test_the_table_gives_the_start_of_every_run_the_card_names(self):
        for start in (1803, 1863, 1913):
            for _ in range(3):
                self.person('Mary Hale', born=str(start), died=str(start + 4))
        self.build()
        self.assertEqual(self.card('Most alive in one year'), 'Most alive in one year '
                         '1803 to 1807, 1863 to 1867 and 1913 to 1917 3 people each year')
        self.assertEqual([self.alive(y) for y in (1803, 1863, 1913)], ['3', '3', '3'])

    def test_too_few_lives_to_draw(self):
        self.lives(1800, [50, 60])
        self.build()
        self.assertEqual(self.section('through-time'), '')
        self.assertEqual(self.card('Most alive in one year'), '')

    def test_never_three_alive_together_is_no_record(self):
        for y in (1700, 1750, 1800):
            self.person('Mary Hale', born=str(y), died=str(y + 20))
        self.build()
        self.assertEqual(self.card('Most alive in one year'), '')
        self.assertIn('>1700 to 1720: 1 person</text>', self.section('through-time'))

    # - parents' ages -

    def test_parents_ages_by_half_century_of_the_childs_birth(self):
        dad, mum = self.parent('Paul', 'M', '1800'), self.parent('Anna', 'F', '1805')
        for y in ('1826', '1830', '1840'):
            self.child(y, dad, mum)
        self.child('1850', dad, mum)
        self.build()
        self.assertEqual(self.row('parents-ages', 'Born 1800 to 1849'),
                         '25 years (3 children) 30 years (3 children)')
        self.assertEqual(self.row('parents-ages', 'Born 1850 to 1899'), 'Too few to say. Too few to say.')

    def test_two_wives_twins_and_a_child_with_one_known_parent(self):
        dad = self.parent('Paul', 'M', '1800')
        first, second = self.parent('Anna', 'F', '1802'), self.parent('Clara', 'F', '1812')
        self.child('1822-05-01', dad, first)
        self.child('1822-05-01', dad, first)        # twins: two children
        self.child('1840', dad, second)
        self.child('1842', second)                  # no father known
        self.build()
        # Mothers 20, 20, 28, 30; fathers 22, 22, 40.
        self.assertEqual(self.row('parents-ages', 'Born 1800 to 1849'),
                         '24 years (4 children) 22 years (3 children)')

    def test_what_gives_no_parents_age(self):
        dad, mum = self.parent('Paul', 'M', '1800'), self.parent('Anna', 'F', '1805')
        for y in ('1826', '1830', '1840'):
            self.child(y, dad, mum)
        self.child('182X', dad, mum)                                    # loose birth
        self.child('1840', self.parent('Loose', 'M', '178X'))           # loose parent
        self.child('1840', self.parent('Young', 'M', '1829'))           # 11
        self.child('1840', self.parent('Old', 'M', '1759'))             # 81
        self.child('1840', self.parent('Gone', 'M', '1780', '1838'))    # dead two years
        self.child('1840', self.parent('Nosex', 'U', '1780'))
        self.child('1840', self.parent('One', 'M', '1770'), self.parent('Two', 'M', '1775'))
        self.build()
        self.assertEqual(self.row('parents-ages', 'Born 1800 to 1849'),
                         '25 years (3 children) 30 years (3 children)')
        self.assertEqual(self.card("Oldest parent at a child's birth"),
                         "Oldest parent at a child's birth 39 or 40 years Paul Hale")
        self.child('1840', self.parent('Late', 'M', '1780', '1839'))    # born after he died
        self.build()
        self.assertIn('(4 children)', self.row('parents-ages', 'Born 1800 to 1849'))
        self.assertEqual(self.card("Oldest parent at a child's birth"),
                         "Oldest parent at a child's birth 59 or 60 years Late Hale")

    def test_a_mother_past_55_or_already_dead_is_a_wrong_link(self):
        young = self.parent('Paul', 'M', '1800')
        for y in ('1826', '1830', '1840'):
            self.child(y, young)
        self.child('1840', self.parent('Anna', 'F', '1762'))                            # 77 or 78
        self.child('1840-12-31', self.parent('Bea', 'F', '1786', '1839-01-01'))         # long dead
        self.child('1840-12-31', self.parent('Cleo', 'F', '1786', '1840-12-30'))        # dead a day
        self.child('1840', self.parent('Dora', 'F', '1784'))                            # 55 or 56
        self.build()
        self.assertEqual(self.card("Oldest parent at a child's birth"),
                         "Oldest parent at a child's birth 39 or 40 years Paul Hale")
        self.assertIn('Too few to say. 30 years (3 children)',
                      self.row('parents-ages', 'Born 1800 to 1849'))
        # She may have died giving birth, and 55 itself is allowed.
        self.child('1840-12-31', self.parent('Edna', 'F', '1785-01-01', '1840-12-31'))
        self.build()
        self.assertEqual(self.card("Oldest parent at a child's birth"),
                         "Oldest parent at a child's birth 55 years Edna Hale")
        for name in ('Flora', 'Greta'):
            self.child('1840', self.parent(name, 'F', '1785'))                          # 55 by years
        self.build()
        self.assertIn('55 years (3 children)', self.row('parents-ages', 'Born 1800 to 1849'))

    def test_a_father_may_have_died_in_the_year_before_the_birth(self):
        young = self.parent('Paul', 'M', '1800')
        for y in ('1826', '1830', '1840'):
            self.child(y, young)
        self.child('1840-12-31', self.parent('Gone', 'M', '1770', '1839-01-01'))
        self.child('1840-12-31', self.parent('Year', 'M', '1771', '1839-12-31'))        # a full year
        self.build()
        self.assertIn('39 or 40 years Paul Hale', self.card("Oldest parent at a child's birth"))
        self.child('1840-09-01', self.parent('Late', 'M', '1772-01-01', '1840-01-01'))
        self.build()
        self.assertIn('68 years Late Hale', self.card("Oldest parent at a child's birth"))

    def test_the_oldest_parent_goes_by_dates_known_to_the_year(self):
        dad = self.parent('Paul', 'M', '1800-06-01')
        self.child('1830-01-01', dad)
        self.child('1850-05-31', dad)                                   # 49
        self.child('1850', self.parent('About', 'M', '1780~'))          # may be a year out
        self.child('1850~', self.parent('Guess', 'M', '1781'))
        self.build()
        self.assertEqual(self.card("Oldest parent at a child's birth"), '')     # two are no contest
        self.child('1825-01-01', dad)
        self.build()
        self.assertEqual(self.card("Oldest parent at a child's birth"),
                         "Oldest parent at a child's birth 49 years Paul Hale")

    def test_an_adoptive_parent_is_not_counted(self):
        dad = self.parent('Paul', 'M', '1800')
        for y in ('1826', '1830', '1840'):
            self.child(y, dad)
        self.conn.execute("UPDATE claims SET type = 'relationship', subtype = 'adoptive' WHERE id IN "
                          '(SELECT claim_id FROM relationships)')
        self.build()
        self.assertEqual(self.section('parents-ages'), '')

    # - family size -

    def couple_with(self, *births: str) -> None:
        a, b = self.couple('X')
        for d in births:
            self.child(d, a, b)

    def test_family_size_goes_by_the_first_childs_birth(self):
        self.couple_with('1849', '1851', '1853')
        self.couple_with('1860', '1849')
        self.couple_with('1840', '1841')
        self.couple_with('1840', '1841', '184X')     # the undated child is still a child
        self.couple_with('1845')                     # one child: not counted
        for _ in range(2):
            self.couple_with('1850', '1852')
        self.couple_with('185X', '185X')             # no first year to go by
        self.build()
        self.assertEqual(self.row('children-per-family', 'First child born 1800 to 1849'),
                         '2.5 children 4 families')
        self.assertEqual(self.row('children-per-family', 'First child born 1850 to 1899'),
                         'Too few to say. 2 families')
        svg = re.search(r'<svg.*?</svg>', self.section('children-per-family'), re.S).group(0)
        self.assertIn('>2.5<', svg)
        self.assertNotIn('1850', svg)


class LineChartTests(unittest.TestCase):
    """The two drawings a reader compares years on."""

    def draw(self, mothers, fathers) -> ElementTree.Element:
        svg = site._stats_lines_svg([f'{1700 + 50 * i} to {1749 + 50 * i}' for i in range(len(mothers))],
                                    [('Mothers', mothers), ('Fathers', fathers)], 'Ages', 'years')
        return ElementTree.fromstring(svg)

    NS = '{http://www.w3.org/2000/svg}'

    def test_the_lines_differ_without_colour(self):
        root = self.draw([25, 26], [30, 31])
        lines = {el.get('class'): el for el in root.iter(self.NS + 'line')}
        self.assertIsNone(lines['stats-line'].get('stroke-dasharray'))
        self.assertTrue(lines['stats-line-2'].get('stroke-dasharray'))
        self.assertEqual(len(list(root.iter(self.NS + 'circle'))), 2)
        self.assertEqual(len(list(root.iter(self.NS + 'rect'))), 2)
        words = [t.text for t in root.iter(self.NS + 'text')]
        self.assertIn('Mothers', words)
        self.assertIn('Fathers', words)

    def test_a_missing_half_century_breaks_the_line(self):
        root = self.draw([25, None, 26, 27], [30, 31, 32, 33])
        classes = [el.get('class') for el in root.iter(self.NS + 'line')]
        self.assertEqual((classes.count('stats-line'), classes.count('stats-line-2')), (1, 3))

    def test_names_of_lines_that_end_together_do_not_overlap(self):
        for ages in ((26, 26), (26, 27), (27, 26)):
            root = self.draw([25, ages[0]], [40, ages[1]])
            ys = [float(t.get('y')) for t in root.iter(self.NS + 'text')
                  if t.text in ('Mothers', 'Fathers')]
            self.assertGreaterEqual(abs(ys[0] - ys[1]), 15.9)

    def test_names_of_lines_that_end_apart_do_not_overlap_either(self):
        for columns in range(2, 15):
            for gap in range(1, columns):
                for low, high in ((26, 26), (26, 27), (12, 12), (80, 80)):
                    mothers = [40] * (columns - 1) + [low]
                    fathers = [40] * (columns - 1 - gap) + [high] + [None] * gap
                    at = {t.text: (float(t.get('x')), float(t.get('y')))
                          for t in self.draw(mothers, fathers).iter(self.NS + 'text')
                          if t.text in ('Mothers', 'Fathers')}
                    (mx, my), (fx, fy) = at['Mothers'], at['Fathers']
                    # Seven letters at 13px are under 52px wide.
                    self.assertTrue(abs(mx - fx) >= 52 or abs(my - fy) >= 15.9, (columns, gap, at))
                    self.assertLessEqual(max(my, fy), 229)      # clear of the axis words

    def test_everything_is_inside_the_drawing(self):
        drawings = [self.draw(m, f) for m, f in (
            ([25], [None]), ([25, 25], [25, 25]), ([12] * 14, [80] * 14))]
        for first, last, n in ((1800, 1800, 3), (1801, 1809, 1), (1500, 2020, 997), (1700, 1702, 10000)):
            counts = {y: n for y in range(first, last + 1)}
            drawings.append(ElementTree.fromstring(site._stats_area_svg(counts, 'Alive', (first, last))))
        for root in drawings:
            width, height = float(root.get('width')), float(root.get('height'))
            for el in root.iter():
                for key, most in (('x', width), ('x1', width), ('x2', width), ('cx', width),
                                  ('y', height), ('y1', height), ('y2', height), ('cy', height)):
                    if el.get(key) is not None:
                        self.assertTrue(0 <= float(el.get(key)) <= most, (el.tag, key, el.get(key)))

    def test_a_step_never_marks_more_places_than_asked(self):
        for span in range(0, 1200):
            for most in (5, 6, 8, 20):
                step = site._stats_step(span, most)
                self.assertLess(span // step, most)
                self.assertRegex(str(step), r'^[125]0*$')


class HalfCenturyPrivacyTests(_HalfCentury):
    """Nobody and nothing withheld changes a figure through the years."""

    def open_family(self) -> None:
        for n in ('One', 'Two', 'Three'):
            a = self.person(f'Paul{n} Hale', 'M', born='1800', died='1860')
            b = self.person(f'Anna{n} Hale', born='1805', died='1870')
            self.child('1830', a, b)
            self.child('1835', a, b)

    def figures(self) -> dict[str, str]:
        out = {name: self.section(name) for name in (
            'through-time', 'how-long-they-lived', 'parents-ages', 'children-per-family')}
        for label in ("Oldest parent at a child's birth", 'Most alive in one year', 'Largest family'):
            out[label] = self.card(label)
        return out

    def private_family(self, living='false', extra='') -> None:
        """A couple and four children, all their facts in one source of their
        own: an old father, a child who died at 2 and one who reached 95."""
        own = self.ensure_source('s-' + _letters(self._next()))
        with unittest.mock.patch.object(self, 'ensure_source', return_value=own):
            a = self.person('Zack Hale', 'M', born='1770', died='1850', living=living, extra=extra)
            b = self.person('Zelda Hale', born='1790', died='1880', living=living, extra=extra)
            for born, died in (('1832', '1834'), ('1833', '1928'), ('1834', '1890'), ('1835', '1891')):
                self.parent_of(self.person('Kid Hale', born=born, died=died,
                                           living=living, extra=extra), a, b)
        self.own = own

    def test_the_private_family_would_change_every_figure(self):
        self.open_family()
        self.build()
        before = self.figures()
        self.private_family()
        self.build()
        for name, was in before.items():
            self.assertTrue(was, name)
            self.assertNotEqual(self.figures()[name], was, name)

    def test_withheld_people_change_nothing(self):
        for living, extra in (('true', ''), ('unknown', ''), ('false', 'restricted: true\n'),
                              ('false', 'restricted: by-request\n')):
            for linked in (False, True):
                with self.subTest(living=living, extra=extra, linked=linked):
                    self.tearDown()
                    self.setUp()
                    self.open_family()
                    self.build(linked=linked)
                    before = self.figures()
                    self.private_family(living, extra)
                    self.build(linked=linked)
                    self.assertEqual(self.figures(), before)

    def test_private_records_change_nothing_on_the_shared_site(self):
        for kind in ('true', 'by-request', 'claim'):
            with self.subTest(kind):
                self.tearDown()
                self.setUp()
                self.open_family()
                self.build()
                before = self.figures()
                self.private_family()
                self.seal(self.own, kind)
                self.build()
                self.assertEqual(self.figures(), before)

    def test_a_private_tie_between_open_people_makes_no_parent(self):
        for kind in ('true', 'by-request', 'claim'):
            with self.subTest(kind):
                self.tearDown()
                self.setUp()
                self.open_family()
                a = self.person('Zack Hale', 'M', born='1770', died='1850')
                b = self.person('Zelda Hale', born='1790', died='1880')
                kids = [self.person('Kid Hale', born=y, died='1890') for y in ('1832', '1833', '1834')]
                self.build()
                before = self.figures()
                own = self.ensure_source('s-' + _letters(self._next()))
                with unittest.mock.patch.object(self, 'ensure_source', return_value=own):
                    for kid in kids:
                        self.parent_of(kid, a, b)
                self.build()
                open_tie = self.figures()
                self.seal(own, kind)
                self.build()
                self.assertEqual(self.figures(), before)
                for name in ('parents-ages', 'children-per-family', 'Largest family',
                             "Oldest parent at a child's birth"):
                    self.assertNotEqual(open_tie[name], before[name], name)

    def test_two_builds_write_the_same_bytes(self):
        self.open_family()
        self.private_family()
        self.build()
        first = (self.out / 'statistics.html').read_bytes()
        self.build()
        self.assertEqual(first, (self.out / 'statistics.html').read_bytes())


class CouplesTests(_HalfCentury):
    """The "Couples" section: a couple counts once, on dates that can be right."""

    def pair(self, n: str, wed: str | None, his: tuple = ('1800', '1860'),
             hers: tuple = ('1804', '1870'), **kw) -> tuple[str, str]:
        a = self.person(f'Paul{n} Hale', 'M', born=his[0], died=his[1])
        b = self.person(f'Anna{n} Hale', 'F', born=hers[0], died=hers[1])
        if wed:
            self.wed(a, b, wed, **kw)
        return a, b

    def rows(self, label: str) -> list[str]:
        found = re.findall(rf'<tr><th scope="row">{label}</th>(.*?)</tr>', self.section('couples'), re.S)
        return [re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', f)).strip() for f in found]

    def test_the_median_gap_and_length_by_half_century_of_marriage(self):
        for n, gap, first_death in (('One', 2, 1850), ('Two', 5, 1860), ('Three', 9, 1880)):
            self.pair(n, '1830', ('1800', str(first_death)), (str(1800 + gap), '1885'))
        self.pair('Four', '1851')                    # alone in its half-century: no row
        self.build()
        self.assertEqual(self.rows('Married 1800 to 1849'), ['5 years 3 couples', '30 years 3 marriages'])
        self.assertEqual(self.rows('Married 1850 to 1899'), [])
        self.assertNotIn('Too few to say', self.words('couples'))
        self.assertIn('Of 4 couples, half were born no more than 5 years apart.', self.words('couples'))
        for chart in re.findall(r'<svg.*?</svg>', self.section('couples'), re.S):
            self.assertNotIn('1850', chart)

    def test_the_two_cards_name_the_couple(self):
        self.pair('One', '1830-05-01', ('1800-01-01', '1860-05-02'), ('1804-01-01', '1870'))
        self.pair('Two', '1830-05-01', ('1790-01-01', '1835-01-01'), ('1812-06-01', '1870'))
        a, b = self.pair('Three', '1830-05-01', ('1800-01-01', '1890-05-02'), ('1801-01-01', '1891-01-01'))
        self.build()
        self.assertEqual(self.card('Longest marriage'),
                         'Longest marriage 60 years AnnaThree Hale and PaulThree Hale'
                         if b < a else 'Longest marriage 60 years PaulThree Hale and AnnaThree Hale')
        self.assertEqual(self.card('Widest age gap between spouses'),
                         'Widest age gap between spouses 22 years PaulTwo Hale and AnnaTwo Hale')
        for pid in (a, b):
            self.assertIn(f'href="persons/{pid}.html"', self.section('record-holders'))

    def test_a_couple_with_many_records_counts_once(self):
        for n in ('One', 'Two', 'Three'):
            a, b = self.pair(n, '1830-05-01')
            self.wed(b, a, '1830-05-01', sid=self.ensure_source('s-' + _letters(self._next())))
            self.wed(a, b, '1830')
            for who in (a, b):
                self.claim('marriage', '1830-05-01', [who], roles={who: 'spouse'})
        self.build()
        self.assertEqual(self.rows('Married 1800 to 1849'), ['4 years 3 couples', '30 years 3 marriages'])
        self.assertNotIn('Married more than once', self.words('couples'))

    def test_a_record_for_each_and_a_tie_is_one_couple(self):
        for n in ('One', 'Two', 'Three'):
            a, b = self.pair(n, None)
            for who, date in ((a, '1830-05-01'), (b, '1830-05')):
                self.claim('marriage', date, [who], roles={who: 'spouse'})
            for x, y in ((a, b), (b, a)):
                self.conn.execute('INSERT INTO relationships(person_id, rel, other_id, claim_id) '
                                  "VALUES (?, 'spouse', ?, NULL)", (x, y))
        self.build()
        self.assertEqual(self.rows('Married 1800 to 1849'), ['4 years 3 couples', '30 years 3 marriages'])

    def test_what_gives_no_length_or_no_couple(self):
        for n in ('One', 'Two', 'Three'):
            self.pair(n, '1830')
        self.pair('Loose', '183X')                                      # no wedding year
        self.pair('Late', '1865')                                       # wed after he died
        self.pair('Child', '1812')                                      # she was 8
        self.pair('About', '1830~')                                     # a gap, no length
        self.pair('Open', '1830', ('1800', None))                       # his death not known
        a, b = self.pair('Parted', '1830')
        self.claim('divorce', '1840', [a, b], roles={a: 'spouse', b: 'spouse'})
        self.build()
        self.assertEqual(self.rows('Married 1800 to 1849'), ['4 years 6 couples', '30 years 3 marriages'])

    def test_a_half_century_of_marriages_waits_75_years(self):
        for n in ('One', 'Two', 'Three'):
            self.pair(n, '1955', ('1930', '1960'), ('1932', '1990'))
        for today, shown in (('2026-06-15', 0), ('2073-12-31', 0), ('2074-01-01', 1)):
            with self.subTest(today):
                self.build(today=today)
                self.assertEqual(self.words('couples').count('marriages'), 2 * shown)
                self.assertEqual(self.rows('Married 1950 to 1999')[0], '2 years 3 couples')

    def test_married_more_than_once_by_sex(self):
        for n in ('One', 'Two', 'Three', 'Four', 'Five'):
            a, _b = self.pair(n, '1830')
            if n in ('One', 'Two'):
                self.wed(a, self.person('Clara Hale', born='1810', died='1890'), '1850')
        self.build()
        self.assertEqual(self.rows('Men'), ['40% (2 of 5)'])
        self.assertEqual(self.rows('Women'), ['0% (0 of 7)'])

    def test_four_men_are_too_few_for_a_share(self):
        for n in ('One', 'Two', 'Three', 'Four'):
            a, _b = self.pair(n, '1830')
            self.wed(a, self.person('Clara Hale', born='1810', died='1890'), '1850')
        self.build()
        self.assertEqual(self.rows('Men'), [])

    def test_a_spouse_who_is_withheld_leaves_the_couple_out(self):
        for living, extra in (('true', ''), ('unknown', ''), ('false', 'restricted: true\n'),
                              ('false', 'restricted: by-request\n')):
            for linked in (False, True):
                with self.subTest(living=living, extra=extra, linked=linked):
                    self.tearDown()
                    self.setUp()
                    men = [self.pair(n, '1830')[0] for n in ('One', 'Two', 'Three', 'Four', 'Five')]
                    self.build(linked=linked)
                    before = self.section('couples'), self.section('record-holders')
                    self.assertIn('5 couples', before[0])
                    for man in men:         # a second, much younger wife
                        own = self.ensure_source('s-' + _letters(self._next()))
                        with unittest.mock.patch.object(self, 'ensure_source', return_value=own):
                            wife = self.person('Ruth Livesey', living=living, extra=extra, born='1838',
                                               died=None if living == 'true' else '1920')
                            self.wed(man, wife, '1855')
                    self.build(linked=linked)
                    self.assertEqual((self.section('couples'), self.section('record-holders')), before)
                    self.assertNotIn('Livesey', self.html())

    def test_a_private_marriage_record_is_not_counted_on_the_shared_site(self):
        for kind in ('true', 'by-request', 'claim'):
            with self.subTest(kind):
                self.tearDown()
                self.setUp()
                for n in ('One', 'Two', 'Three'):
                    self.pair(n, '1830')
                a, b = self.pair('Four', None, ('1770', '1860'), ('1812', '1899'))
                self.build()
                before = self.section('couples'), self.card('Widest age gap between spouses')
                own = self.ensure_source('s-' + _letters(self._next()))
                self.wed(a, b, '1831', sid=own)
                self.build()
                self.assertNotEqual((self.section('couples'), self.card('Widest age gap between spouses')), before)
                self.seal(own, kind)
                self.build()
                self.assertEqual((self.section('couples'), self.card('Widest age gap between spouses')), before)

    def part(self, *who: str, sid=None) -> str:
        return self.claim('divorce', '1840', list(who), roles={p: 'spouse' for p in who}, sid=sid)

    def figures(self) -> tuple[str, str]:
        return self.section('couples'), self.section('record-holders')

    def test_a_private_divorce_changes_nothing_on_the_shared_site(self):
        # A figure that moves would tell a visitor there is a sealed divorce.
        for names_both in (True, False):
            for kind in ('true', 'by-request', 'claim'):
                with self.subTest(kind=kind, names_both=names_both):
                    self.tearDown()
                    self.setUp()
                    for n in ('One', 'Two', 'Three'):
                        a, b = self.pair(n, '1830')
                    self.build()
                    page = (self.out / 'statistics.html').read_bytes()
                    self.assertIn('30 years 3 marriages', self.rows('Married 1800 to 1849'))
                    self.assertTrue(self.card('Longest marriage'))
                    own = self.ensure_source('s-' + _letters(self._next()))
                    self.part(*((a, b) if names_both else (a,)), sid=own)
                    self.build()
                    self.assertEqual(len(self.rows('Married 1800 to 1849')), 1)     # an open one counts
                    self.assertEqual(self.card('Longest marriage'), '')
                    self.seal(own, kind)
                    self.build()
                    self.assertEqual((self.out / 'statistics.html').read_bytes(), page)

    def test_a_divorce_that_names_one_of_them_ends_all_that_persons_lengths(self):
        men = [self.pair(n, '1830')[0] for n in ('One', 'Two', 'Three', 'Four')]
        self.wed(men[3], self.person('Clara Hale', born='1804', died='1890'), '1840')
        self.part(men[3])
        self.build()
        self.assertEqual(self.rows('Married 1800 to 1849'), ['4 years 5 couples', '30 years 3 marriages'])

    def test_a_couples_divorce_is_looked_up_by_person(self):
        # Every couple against every divorce took 12 seconds in a large archive.
        class ByPerson(dict):
            def _all(self, *_a):
                raise AssertionError('read every divorce for one couple')
            __iter__ = keys = values = items = _all

        for n in ('One', 'Two', 'Three'):
            self.pair(n, '1830')
        self.part(*self.pair('Parted', '1830'))
        real = site._SiteBuilder._stats_divorces
        with unittest.mock.patch.object(site._SiteBuilder, '_stats_divorces', lambda b: ByPerson(real(b))):
            self.build()
        self.assertEqual(self.rows('Married 1800 to 1849')[1], '30 years 3 marriages')

    def test_the_preview_does_not_open_a_private_marriage_by_an_open_record_of_one(self):
        for open_tie in (False, True):
            with self.subTest(open_tie=open_tie):
                self.tearDown()
                self.setUp()
                for n in ('One', 'Two', 'Three'):
                    self.pair(n, '1830')
                a, b = self.pair('Four', None, ('1770', '1860'), ('1812', '1899'))
                self.build(linked=True)
                before = self.figures()
                own = self.ensure_source('s-' + _letters(self._next()))
                cid = self.wed(a, b, '1831', sid=own)
                self.seal(own, 'true')
                if open_tie:
                    cid = self.claim('relationship', None, [a, b], roles={a: 'spouse', b: 'spouse'})
                for x, y in ((a, b), (b, a)):
                    self.conn.execute('INSERT INTO relationships(person_id, rel, other_id, claim_id) '
                                      "VALUES (?, 'spouse', ?, ?)", (x, y, cid))
                self.build(linked=True)         # the private record alone
                if not open_tie:
                    self.assertEqual(self.figures(), before)
                self.claim('marriage', '1831', [a], roles={a: 'spouse'})
                self.build(linked=True)
                if open_tie:
                    self.assertIn('PaulFour', self.card('Widest age gap between spouses'))
                    self.assertIn('4 couples', self.words('couples'))
                else:
                    self.assertEqual(self.figures(), before)

    def test_a_couple_0_years_apart_counts_toward_three(self):
        for n, hers in (('One', '1800'), ('Two', '1820'), ('Three', '1805')):
            self.pair(n, '1840', ('1800', '1860'), (hers, '1890'))
        self.build()
        self.assertIn('PaulTwo Hale', self.card('Widest age gap between spouses'))
        self.assertIn('19 or 20 years', self.card('Widest age gap between spouses'))

    def test_a_death_in_the_wedding_year_counts_toward_three(self):
        for n, death in (('One', '1830'), ('Two', '1850'), ('Three', '1840')):
            self.pair(n, '1830', ('1800', death))
        self.build()
        self.assertIn('PaulTwo Hale', self.card('Longest marriage'))
        self.assertEqual(self.rows('Married 1800 to 1849')[1], '10 years 3 marriages')

    def test_the_longest_marriage_ends_at_the_first_death(self):
        for n, his, hers in (('One', '1860', '1861'), ('Two', '1835', '1899'), ('Three', '1899', '1836')):
            self.pair(n, '1830', ('1800', his), ('1804', hers))
        self.build()
        self.assertIn('29 or 30 years', self.card('Longest marriage'))
        self.assertIn('PaulOne Hale', self.card('Longest marriage'))

    def test_a_wedding_past_100_or_after_either_death_gives_nothing(self):
        for n in ('One', 'Two', 'Three'):
            self.pair(n, '1830')
        self.pair('Hundred', '1900', ('1800', '1902'), ('1870', '1910'))        # 100: allowed
        self.build()
        self.assertIn('Of 4 couples', self.words('couples'))
        self.pair('Old', '1901', ('1800', '1902'), ('1870', '1910'))            # he was 101
        self.pair('HeDied', '1831', ('1800', '1829'), ('1804', '1870'))
        self.pair('SheDied', '1831', ('1800', '1870'), ('1804', '1829'))
        self.build()
        self.assertIn('Of 4 couples', self.words('couples'))

    def test_a_marriage_of_more_than_90_years_is_a_wrong_date(self):
        for n, death in (('One', '1902'), ('Two', '1902'), ('Three', '1902'), ('Four', '1903')):
            self.pair(n, '1812', ('1800', death), ('1800', death))
        self.build()
        self.assertEqual(self.rows('Married 1800 to 1849')[1], '90 years 3 marriages')

    def test_the_gap_card_wants_births_and_the_length_wants_deaths_to_the_year(self):
        for n in ('One', 'Two', 'Three'):
            self.pair(n, '1830')
        self.pair('AboutBorn', '1830', ('1770~', '1860'), ('1804', '1870'))
        self.pair('AboutDied', '1830', ('1800', '1890~'), ('1804', '1891'))
        self.build()
        self.assertEqual(self.rows('Married 1800 to 1849'), ['4 years 5 couples', '30 years 4 marriages'])
        self.assertNotIn('AboutBorn', self.card('Widest age gap between spouses'))
        self.assertNotIn('AboutDied', self.card('Longest marriage'))

    def test_two_dates_with_one_wife_are_not_two_wives(self):
        for n in ('One', 'Two', 'Three', 'Four', 'Five'):
            a, b = self.pair(n, '1830')
            self.wed(a, b, '1850')
        a, _b = self.pair('Six', '1830')
        self.wed(a, self.person('Clara Hale', born='1810', died='1890'), '1850')
        self.build()
        self.assertEqual(self.rows('Men'), ['17% (1 of 6)'])

    def test_nobody_married_twice_is_not_said(self):
        for n in ('One', 'Two', 'Three', 'Four', 'Five'):
            self.pair(n, '1830')
        self.build()
        self.assertIn('5 couples', self.words('couples'))
        self.assertNotIn('Married more than once', self.words('couples'))


class NamesOverTimeTests(_HalfCentury):
    def born(self, year: int, *names: str, sex: str = 'F') -> None:
        for name in names:
            self.person(f'{name} Hale', sex, born=str(year), died=str(year + 60))

    def test_the_commonest_names_of_each_half_century(self):
        self.born(1810, 'Mary', 'Mary', 'Mary', 'Anna', 'Anna', 'Ruth')
        self.born(1860, 'Ruth', 'Ruth', 'Ruth', 'Mary', 'Clara')
        self.born(1910, 'Ruth', 'Ruth', 'Mary', 'Mary')                 # four people: too few
        self.born(1810, 'Paul', 'Paul', 'John', 'Karl', 'Otto', sex='M')
        self.build()
        section = self.words('names-over-time')
        self.assertIn('Born 1800 to 1849 Mary (3), Anna (2), Ruth (1) 6 people', section)
        self.assertIn('Born 1850 to 1899 Ruth (3), Mary (1) 5 people', section)
        self.assertNotIn('1900', section)
        self.assertNotIn('Clara', section)
        self.assertIn('Born 1800 to 1849 Paul (2) 5 people', section)
        svgs = re.findall(r'<svg.*?</svg>', self.section('names-over-time'), re.S)
        self.assertEqual(len(svgs), 1)      # one half-century of men shows no rise or fall
        self.assertIn('<title>Mary, 1800 to 1849: 50% (3 of 6)</title>', svgs[0])
        self.assertIn('<title>Mary, 1850 to 1899: 20% (1 of 5)</title>', svgs[0])

    def test_spellings_that_differ_in_accents_are_one_name(self):
        self.born(1810, 'Zoë', 'Zoë', 'Zoe', 'Anna', 'Ruth')
        self.build()
        self.assertIn('Zoë (3) 5 people', self.words('names-over-time'))

    def test_no_name_twice_no_section(self):
        self.born(1810, 'Mary', 'Anna', 'Ruth', 'Clara', 'Bea')
        self.build()
        self.assertEqual(self.section('names-over-time'), '')

    def test_a_stand_in_for_a_name_nobody_knows_is_no_name(self):
        self.born(1810, 'Unknown', 'Unknown', 'Unknown', 'Infant', 'Infant', 'Mary', 'Mary', 'Anna', 'Ruth', 'Bea')
        self.person('Clara Unknown', born='1810', died='1880')
        self.build()
        self.assertIn('Born 1800 to 1849 Mary (2) 6 people', self.words('names-over-time'))
        for word in ('Unknown', 'Infant'):
            self.assertNotIn(word, self.words('common-names'))

    def test_a_family_named_null_is_in_the_common_names(self):
        for first in ('Mary', 'Ada', 'Ruth', 'Clara'):
            self.person(f'{first} Null', born='1810', died='1880')
        self.build()
        self.assertIn('Null', self.words('common-names'))

    def test_the_chart_draws_ten_names_at_most(self):
        for i, names in enumerate((('Ada', 'Bea', 'Cora'), ('Dora', 'Edna', 'Fay'),
                                   ('Gail', 'Hope', 'Ida'), ('June', 'Kate', 'Lena'))):
            self.born(1710 + 50 * i, *names, *names)
        self.build()
        svg = re.search(r'<svg.*?</svg>', self.section('names-over-time'), re.S).group(0)
        self.assertEqual(len(set(re.findall(r'<title>(\w+), ', svg))), 10)

    def test_a_living_persons_name_changes_nothing(self):
        self.born(1910, 'Mary', 'Mary', 'Anna', 'Ruth', 'Clara')
        self.build()
        before = self.section('names-over-time')
        self.assertTrue(before)
        for living in ('true', 'unknown'):
            for _ in range(3):
                self.person('Anna Hale', living=living, born='1911')
        self.build()
        self.assertEqual(self.section('names-over-time'), before)


class NamedForAParentTests(_HalfCentury):
    def kids(self, sex: str, year: int, names: list[str], father='Paul', mother='Anna', **kw) -> list[str]:
        dad = self.person(f'{father} Hale', 'M', born=str(year - 30), died=str(year + 30))
        mum = self.person(f'{mother} Hale', 'F', born=str(year - 28), died=str(year + 30))
        out = []
        for name in names:
            kid = self.person(f'{name} Hale', sex, born=str(year), died=str(year + 50), **kw)
            self.parent_of(kid, dad, mum)
            out.append(kid)
        return out

    def test_sons_by_father_and_daughters_by_mother(self):
        self.kids('M', 1810, ['Paul James', 'John', 'Karl', 'Otto', 'Adam', 'James Paul'])
        self.kids('F', 1860, ['Ánna', 'Paula', 'Ruth', 'Mary', 'Clara', 'Bea', 'Edna'])
        self.kids('F', 1910, ['Anna', 'Anna', 'Anna', 'Anna'])          # too few for a share
        self.build()
        self.assertEqual(self.row('named-for-a-parent', 'Born 1800 to 1849'), '17% (1 of 6)')
        self.assertEqual(self.row('named-for-a-parent', 'Born 1850 to 1899'), '14% (1 of 7)')
        self.assertEqual(self.row('named-for-a-parent', 'Born 1900 to 1949'), '')
        # In words, the largest group.
        self.assertIn('1 in 7 daughters born 1850 to 1899 was named for her mother.',
                      self.words('named-for-a-parent'))
        self.assertIn('Sons, 1800 to 1849: 17%<', self.section('named-for-a-parent'))

    def test_the_figure_in_words(self):
        say = site._stats_named_for_words
        self.assertEqual(say('M', 1800, 3, 17), 'About 1 in 6 sons born 1800 to 1849 was named for his father.')
        self.assertEqual(say('F', 1850, 5, 10), '1 in 2 daughters born 1850 to 1899 was named for her mother.')
        self.assertEqual(say('F', 1850, 4, 6), '4 of the 6 daughters born 1850 to 1899 were named for their mothers.')

    def test_an_initial_is_no_name_and_nobody_named_is_no_section(self):
        self.kids('M', 1810, ['P.', 'P.', 'P.', 'P.', 'P.'], father='P.')
        self.kids('M', 1810, ['John', 'Karl', 'Otto', 'Adam', 'James'])
        self.build()
        self.assertEqual(self.section('named-for-a-parent'), '')

    def test_initials_and_stand_ins_are_no_name(self):
        for name in ('J.B.', 'J. B.', 'JB', 'J', 'J.B', 'Unknown', 'Infant'):
            with self.subTest(name):
                self.tearDown()
                self.setUp()
                self.kids('M', 1810, ['Karl', 'John', 'Otto', 'Adam', 'James'], father='Karl')
                self.build()
                before = self.section('named-for-a-parent')
                self.assertIn('20% (1 of 5)', before)
                self.kids('M', 1810, [name] * 3, father=name)
                self.build()
                self.assertEqual(self.section('named-for-a-parent'), before)

    def test_a_short_name_is_a_name(self):
        self.kids('M', 1810, ['Jo', 'John', 'Wm.', 'Adam', 'James'], father='Jo')
        self.build()
        self.assertEqual(self.row('named-for-a-parent', 'Born 1800 to 1849'), '20% (1 of 5)')

    def test_two_fathers_or_two_mothers_on_record_say_nothing(self):
        self.kids('M', 1810, ['Paul', 'John', 'Karl', 'Otto', 'Adam'])
        self.kids('F', 1810, ['Anna', 'Mary', 'Ruth', 'Clara', 'Bea'])
        self.build()
        before = self.section('named-for-a-parent')
        self.assertEqual(before.count('20% (1 of 5)'), 2)
        for sex, name in (('M', 'Paul'), ('F', 'Anna')):
            pair = [self.person(f'{name} Hale', sex, born='1780', died='1840') for _ in range(2)]
            self.parent_of(self.person(f'{name} Hale', sex, born='1810', died='1860'), *pair)
        self.build()
        self.assertEqual(self.section('named-for-a-parent'), before)

    def test_a_private_child_or_parent_changes_nothing(self):
        self.kids('M', 1910, ['Paul', 'John', 'Karl', 'Otto', 'Adam'])
        self.build()
        before = self.section('named-for-a-parent')
        self.assertIn('20% (1 of 5)', before)
        for living, extra in (('true', ''), ('unknown', ''), ('false', 'restricted: true\n')):
            own = self.ensure_source('s-' + _letters(self._next()))
            with unittest.mock.patch.object(self, 'ensure_source', return_value=own):
                self.kids('M', 1910, ['Paul', 'Paul'], living=living, extra=extra)
                dad = self.person('Karl Hale', 'M', born='1880', living=living, extra=extra)
                self.parent_of(self.person('Karl Hale', 'M', born='1911', died='1950'), dad)
        for linked in (False, True):
            self.build(linked=linked)
            self.assertEqual(self.section('named-for-a-parent'), before)


class RecordDecadeTests(_HalfCentury):
    def record(self, date: str, *, copy_of: str = '', restricted: bool = False) -> str:
        sid = self.ensure_source('s-' + _letters(self._next()))
        self.conn.execute('UPDATE sources SET date_edtf = ? WHERE id = ?', (date, sid))
        if copy_of:
            self.conn.execute('INSERT INTO source_copies(source_id, copy_of) VALUES (?,?)', (sid, copy_of))
        if restricted:
            self.seal(sid, 'true')
        return sid

    def test_records_by_decade_copies_once_private_ones_never(self):
        first = self.record('1851-03')
        self.record('1862', copy_of=first)          # a later copy of the same record
        for date in ('1855', '1859~', '1881', ''):
            self.record(date)
        self.record('1871', restricted=True)
        self.build()
        self.assertEqual(self.row('records-by-decade', '1850s'), '3')
        self.assertEqual(self.row('records-by-decade', '1880s'), '1')
        self.assertEqual(self.row('records-by-decade', 'Undated'), '1')
        self.assertEqual(self.row('records-by-decade', '1860s') + self.row('records-by-decade', '1870s'), '')
        self.assertIn('<title>1850s: 3 records</title>', self.section('records-by-decade'))

    def test_one_decade_is_no_comparison(self):
        for date in ('1851', '1852', '1853'):
            self.record(date)
        self.build()
        self.assertEqual(self.section('records-by-decade'), '')

    def test_two_dated_records_are_too_few(self):
        for date in ('1851', '1862', ''):
            self.record(date)
        self.build()
        self.assertEqual(self.section('records-by-decade'), '')
        self.record('1862')
        self.build()
        self.assertEqual(self.row('records-by-decade', '1860s'), '2')


class BirthdayLinkTests(_Records):
    def days(self) -> None:
        for d in ('1801-06-14', '1802-06-14', '1804-02-29'):
            self.person('Mary Hale', born=d, died='1870')

    def links(self) -> dict[str, str]:
        return {title: href for href, title in re.findall(
            r'<a href="([^"]+)" aria-label="([^"]+)"><rect class="heat-day', self.html())}

    def test_a_square_links_to_its_day_when_the_calendar_is_on(self):
        self.config('site:\n  statistics: true\n  calendar: true\n')
        self.days()
        for year in ('2026', '2028'):       # without and with a 29 February
            with self.subTest(year):
                self.build(today=f'{year}-06-15')
                links = self.links()
                self.assertEqual(links['14 June: 2 birthdays'], 'calendar/06.html#d-14')
                self.assertEqual(links['29 February: 1 birthday'], 'calendar/02.html#d-29')
                self.assertNotIn('1 January: no birthdays', links)
                for href in links.values():
                    page, anchor = href.split('#')
                    self.assertIn(f'id="{anchor}"', (self.out / page).read_text(encoding='utf-8'))
                self.assertIn('heat-chart" xmlns="http://www.w3.org/2000/svg" role="group"', self.html())
                self.assertEqual(len(self.titles()), 366)

    def test_the_keyboard_can_skip_the_linked_squares(self):
        # Each linked square is a stop for the Tab key: up to 366 of them.
        self.days()
        self.build()
        self.assertNotIn('skip-link', self.section('birthdays'))
        self.config('site:\n  statistics: true\n  calendar: true\n')
        self.build()
        section = self.section('birthdays')
        skip = re.search(r'<a class="skip-link" href="#([\w-]+)">Skip the birthday chart</a>', section)
        self.assertIsNotNone(skip)
        self.assertLess(skip.start(), section.index('class="heat-box"'))
        self.assertGreater(section.index(f'id="{skip.group(1)}" tabindex="-1"'), section.index('</svg>'))

    def test_nobody_withheld_gives_a_link(self):
        self.config('site:\n  statistics: true\n  calendar: true\n')
        self.days()
        self.person('Ruth Livesey', living='true', born='1990-03-02')
        self.build()
        self.assertIn('2 March: no birthdays', self.titles())
        self.assertFalse([t for t in self.links() if t.startswith('2 March')])

    def test_no_link_with_the_calendar_off(self):
        self.days()
        self.build()
        self.assertEqual(self.links(), {})
        self.assertNotIn('calendar/', self.section('birthdays'))


class NewSectionsTogetherTests(_HalfCentury):
    def test_every_new_section_in_order_and_the_same_bytes_twice(self):
        for i in range(6):
            a = self.person('Paul Hale', 'M', born='1800', died='1860')
            b = self.person('Anna Hale', born='1804', died='1870')
            self.wed(a, b, '1825')
            self.parent_of(self.person('Paul Hale' if i else 'John Hale', 'M', born='1830', died='1890'), a, b)
            sid = self.ensure_source('s-' + _letters(self._next()))
            self.conn.execute('UPDATE sources SET date_edtf = ? WHERE id = ?', (str(1850 + 10 * i), sid))
        self.build()
        first = (self.out / 'statistics.html').read_bytes()
        self.build()
        self.assertEqual(first, (self.out / 'statistics.html').read_bytes())
        names = re.findall(r'<section id="([\w-]+)"', self.html())
        self.assertEqual(names[-6:], ['couples', 'parents-ages', 'common-names', 'names-over-time',
                                      'named-for-a-parent', 'records-by-decade'])
        self.assertIn('5 of the 6 sons born 1800 to 1849 were named for their fathers.',
                      self.words('named-for-a-parent'))
        self.assertNotIn('Too few to say', self.html().split('id="couples"')[1].split('</section>')[0])


class NewDrawingTests(unittest.TestCase):
    """Words on the new drawings never touch or leave the drawing."""

    def texts(self, svg: str) -> list[tuple[float, float, float, str]]:
        """(left, right, y, words) of each text, 7 to a letter at most."""
        root = ElementTree.fromstring(svg)
        width, height = float(root.get('width')), float(root.get('height'))
        out = []
        for t in root.iter('{http://www.w3.org/2000/svg}text'):
            x, wide = float(t.get('x')), 7 * len(t.text)
            lo = {'end': x - wide, 'middle': x - wide / 2}.get(t.get('text-anchor'), x)
            self.assertTrue(-1 <= lo and lo + wide <= width + 1 and 0 < float(t.get('y')) <= height,
                            (t.text, lo, lo + wide, width))
            out.append((lo, lo + wide, float(t.get('y')), t.text))
        for r in root.iter('{http://www.w3.org/2000/svg}rect'):
            self.assertGreaterEqual(float(r.get('y')), 0)
            self.assertLessEqual(float(r.get('y')) + float(r.get('height')), height)
        return out

    def assert_apart(self, svg: str) -> None:
        texts = self.texts(svg)
        for i, a in enumerate(texts):
            for b in texts[i + 1:]:
                if abs(a[2] - b[2]) < 12:
                    self.assertTrue(a[1] <= b[0] or b[1] <= a[0], (a, b))

    def test_the_decades(self):
        for first, last, n in ((1850, 1860, 1), (1800, 1990, 12), (1500, 2020, 340), (1060, 2020, 9999)):
            with self.subTest(first=first, last=last):
                self.assert_apart(site._stats_decades_svg({first: n, last: 1}, 'Records'))

    def test_the_names(self):
        for columns in range(1, 13):
            starts = [1500 + 50 * i for i in range(columns)]
            cells = [(3, 10), None, (0, 10), (10, 10)] * 3
            self.assert_apart(site._stats_names_svg(
                starts, [('Jo', cells[:columns]), ('Wilhelmina-Elizabeth', cells[:columns])], 'Names'))


if __name__ == '__main__':
    unittest.main()
