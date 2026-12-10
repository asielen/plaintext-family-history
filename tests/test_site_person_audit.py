"""test_site_person_audit.py - a person page never says what its records do
not (the audit of the person-words-facts build, 2026-12-09).

Read on the example archive's shared site, as a relative reads it:

- A family line's age is the page's person's, said so: "Terry was 53 or
  54" beside "Father Harold Lindqvist died", never "aged 53 or 54", which
  reads as Harold's age. A baby's age reads "under 2", not "not yet 2".
- "Born to" only on a birth: a census naming Ethel's parents reads
  "Daughter of Thomas Edward Hartley and Margaret A. Cole".
- A line sits beside a place only when it happened there, and the places
  beside the timeline and under Lived in are homes, not a hunting trip, a
  degree or a cemetery.
- A line that keeps its record's words drops the person's own name and the
  line's own date, and names its place the short way, "in Fairview".
- Key facts give one Married row per marriage, in date order, and the
  children by marriage when there were several.
"""
from __future__ import annotations

import html
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_site import _Base, site  # noqa: E402
from example_site import example_site  # noqa: E402

THOMAS, JAMES, ETHEL, FRANCES = 'p-de957bcda1', 'p-2b3c4d5e6f', 'p-c4b26bb4bc', 'p-83e768cacb'
TERRY, HAROLD, JOAN, MARYANN = 'p-3676j3k7rk', 'p-rmmj9y23wm', 'p-0gzzc64207', 'p-8p7fdc9h7j'
IDA, SUSAN, CALVIN, LOUISA = 'p-agg57k0gwy', 'p-f6atty1zaf', 'p-fa7541e871', 'p-nf819w33dy'
CHARLEY = 'p-ajnng40q36'


def _text(fragment: str) -> str:
    """The words of a piece of a page, as a reader sees them."""
    s = re.sub(r'<sup class="fn-(?:ref|sep)">.*?</sup>', '', fragment, flags=re.S)
    s = re.sub(r'<span class="visually-hidden">.*?</span>', '', s, flags=re.S)
    s = re.sub(r'<[^>]+>', ' ', s)
    s = ' '.join(html.unescape(s).split())
    return re.sub(r' ([,.;:)])', r'\1', s)


def _timeline(page: str) -> str:
    start = page.find('<div class="timeline">')
    if start < 0:
        return ''
    end = page.find('<h2', start)
    return page[start:end if end > 0 else len(page)]


def _lines(page: str) -> list[dict]:
    """Every timeline line: {'cls', 'date', 'what', 'age'}."""
    out = []
    for cls, body in re.findall(r'<li(?: class="([^"]*)")?>(.*?)</li>', _timeline(page), re.S):
        date = re.search(r'<span class="tl-date">(.*?)</span><span class="tl-what">', body, re.S)
        if not date:
            continue
        age = re.search(r'<span class="tl-age">(.*?)</span>', body, re.S)
        what = body[date.end():]
        what = re.sub(r'<span class="tl-age">.*?</span>', '', what, flags=re.S)
        out.append({'cls': cls or '', 'date': _text(date.group(1)),
                    'what': _text(what), 'age': _text(age.group(1)) if age else ''})
    return out


def _boxes(page: str) -> list[tuple[str, list[str]]]:
    """The timeline cut by the place strip: (place words or '', [line words])."""
    out = []
    tl = _timeline(page)
    for m in re.finditer(r'<p class="tl-place([^"]*)"[^>]*>(.*?)</p>\s*<ul class="tl">(.*?)</ul>', tl, re.S):
        place = '' if 'tl-place-none' in m.group(1) else _text(m.group(2))
        out.append((place, [_text(x) for x in re.findall(r'<li[^>]*>(.*?)</li>', m.group(3), re.S)]))
    return out


def _facts(page: str) -> list[tuple[str, str]]:
    m = re.search(r'<dl class="summary">(.*?)</dl>', page, re.S)
    return [(_text(dt), _text(dd)) for dt, dd in
            re.findall(r'<dt[^>]*>(.*?)</dt>\s*<dd[^>]*>(.*?)</dd>', m.group(1), re.S)] if m else []


class ExamplePagesTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.out, _ = example_site(site)

    def page(self, pid):
        return (self.out / 'persons' / f'{pid}.html').read_text(encoding='utf-8')

    def line(self, pid, start):
        found = [e for e in _lines(self.page(pid)) if e['what'].startswith(start)]
        self.assertTrue(found, f'{pid}: no line starting {start!r} in '
                               f'{[e["what"] for e in _lines(self.page(pid))]}')
        return found[0]

    # 1. Whose age a family line gives

    def test_a_family_line_says_whose_age_it_is(self):
        father = self.line(TERRY, 'Father Harold Lindqvist died')
        self.assertEqual(father['age'], 'Terry was 53 or 54')
        self.assertNotIn('aged', father['what'])
        mother = self.line(MARYANN, 'Mother Ida Mae Castle married Harold Lindqvist')
        self.assertEqual(mother['age'], 'Mary was 11 or 12')
        child = self.line(HAROLD, 'Child Terry Lindqvist born')
        self.assertEqual(child['age'], 'Harold was 23 or 24')

    def test_no_family_line_anywhere_reads_aged(self):
        for f in sorted((self.out / 'persons').glob('p-*.html')):
            for e in _lines(f.read_text(encoding='utf-8')):
                if 'tl-family' in e['cls']:
                    self.assertFalse(e['age'].startswith('aged'), (f.stem, e))

    def test_a_baby_is_under_2_not_not_yet_2(self):
        page = self.page(JOAN)
        self.assertNotIn('not yet', page)
        self.assertEqual(self.line(JOAN, 'Sister Susan Lindqvist married Glenn Avery')['age'],
                         'Joan was under 2')

    # 2. "Born to" only on a birth

    def test_a_census_naming_the_parents_reads_daughter_of(self):
        for pid in (ETHEL, FRANCES):
            lines = [e['what'] for e in _lines(self.page(pid))]
            self.assertFalse(any(w.startswith('Born to') for w in lines), (pid, lines))
            self.line(pid, 'Daughter of Thomas Edward Hartley and Margaret A. Cole')

    # 4 and 5. The place strip and Lived in

    def test_a_line_sits_beside_the_place_it_happened_in(self):
        boxes = _boxes(self.page(JAMES))
        places = [p for p, _lines_ in boxes if p]
        self.assertFalse(any(p.startswith('Fairview Cemetery') for p in places), boxes)
        topeka = [lines for p, lines in boxes if p.startswith('Topeka')]
        self.assertTrue(topeka and any('Died in Topeka' in x for x in topeka[0]), boxes)
        for p, lines in boxes:
            if p.startswith('Fairview'):
                self.assertFalse(any('Topeka' in x for x in lines), boxes)

    def test_lived_in_is_homes(self):
        thomas = dict(_facts(self.page(THOMAS)))['Lived in']
        self.assertNotIn('Marsh Creek', thomas)
        self.assertTrue(thomas.startswith('New York') and thomas.endswith('Fairview'), thomas)
        james = dict(_facts(self.page(JAMES)))['Lived in']
        self.assertNotIn('Manhattan', james)
        self.assertNotIn('Cemetery', james)
        self.assertEqual(james, 'Fairview → Topeka')
        strip = [p for p, _l in _boxes(self.page(THOMAS)) if p]
        self.assertFalse(any('Marsh Creek' in p for p in strip), strip)

    # Round 5: a stay is opened by a home record or by records over two or
    # more years at one place; a line at that place next to it in time
    # joins it.
    def test_thomas_wedding_opens_his_fairview_stay(self):
        boxes = _boxes(self.page(THOMAS))
        self.assertEqual([p for p, _l in boxes], ['New York 1840', 'Easton 1850', 'Fairview 1871 to 1885'], boxes)
        self.assertTrue(any('Married' in x for x in boxes[2][1]), boxes)
        self.assertTrue(any('Living in Easton' in x for x in boxes[1][1]), boxes)

    def test_james_teaching_years_are_a_stay(self):
        boxes = _boxes(self.page(JAMES))
        self.assertEqual([p for p, _l in boxes],
                         ['Fairview 1955', '', 'Fairview 1978 to 2012', 'Topeka 2015', ''], boxes)
        self.assertTrue(any('Manhattan' in x for x in boxes[1][1]), boxes)
        self.assertTrue(any('Funeral' in x for x in boxes[4][1]), boxes)

    def test_louisa_weddings_sit_in_her_fairview_stay(self):
        boxes = _boxes(self.page(LOUISA))
        fairview = [lines for p, lines in boxes if p.startswith('Fairview')]
        self.assertTrue(fairview, boxes)
        self.assertTrue(any('Married Edwin Pryor' in x for x in fairview[0]), boxes)
        self.assertTrue(any('Married Calvin' in x for x in fairview[0]), boxes)

    # 6 and 7. A kept sentence drops the name and the date, and names its
    # place the short way

    def test_a_kept_sentence_drops_the_name_and_the_date(self):
        died = self.line(LOUISA, 'Died at her home in Fairview')
        self.assertNotIn('1948', died['what'])
        self.assertNotIn('Louisa', died['what'])
        degree = self.line(JAMES, 'BA History, Kansas State University')
        self.assertNotIn('1977', degree['what'])
        self.line(JAMES, 'Funeral in Fairview')
        hunt = self.line(THOMAS, 'Spent a week hunting on the Marsh Creek')
        self.assertNotIn('Thomas', hunt['what'])
        lodge = [e['what'] for e in _lines(self.page(CHARLEY))]
        self.assertFalse(any(w.startswith('Charley Layng') for w in lodge), lodge)

    def test_no_line_repeats_the_persons_name(self):
        for f in sorted((self.out / 'persons').glob('p-*.html')):
            page = f.read_text(encoding='utf-8')
            name = re.search(r'<title>(.*?) - ', page).group(1)
            for e in _lines(page):
                if 'tl-family' not in e['cls'] and 'tl-event' not in e['cls']:
                    self.assertFalse(e['what'].startswith(name), (f.stem, e))
                if re.search(r'\d{1,2} [A-Z][a-z]+ \d{4}', e['date']):
                    self.assertNotIn(e['date'], e['what'], (f.stem, e))

    def test_a_kept_sentence_names_its_town_the_short_way(self):
        clerk = self.line(THOMAS, 'Bookkeeper, Plains Junction Railroad')
        self.assertEqual(clerk['what'], 'Bookkeeper, Plains Junction Railroad in Fairview')
        # The school's name already says Fairview: no place is added.
        teacher = self.line(JAMES, 'History teacher, then principal')
        self.assertEqual(teacher['what'],
                         'History teacher, then principal, Fairview Consolidated High School')

    # 8. Married and Children

    def test_one_married_row_per_marriage_in_date_order(self):
        cases = {IDA: ['Arthur Penrose', 'Harold Lindqvist'],
                 SUSAN: ['Glenn Avery', 'Neil Barlow', 'Victor Kemp'],
                 MARYANN: ['Walter Briggs', 'Frank Odell'],
                 CALVIN: ['Harriet Frances Webb', 'Louisa May Denton'],
                 LOUISA: ['Edwin Pryor', 'Calvin George Hartley']}
        for pid, spouses in cases.items():
            married = [dd for dt, dd in _facts(self.page(pid)) if dt == 'Married']
            self.assertEqual(len(married), len(spouses), (pid, married))
            for dd, spouse in zip(married, spouses):
                self.assertTrue(dd.startswith(spouse), (pid, married))
                self.assertRegex(dd, r'\d{4}')

    def test_children_by_marriage(self):
        children = dict(_facts(self.page(IDA)))['Children']
        self.assertRegex(children, r'with Arthur Penrose: Paul Penrose, Mary Ann Penrose '
                                   r'and James Penrose')
        self.assertRegex(children, r'with Harold Lindqvist: Joan Lindqvist')
        self.assertLess(children.index('Arthur'), children.index('Harold'))

    def test_children_follow_the_married_rows(self):
        # Neither child has a birth date; the 1898 marriage comes first.
        children = dict(_facts(self.page(CALVIN)))['Children']
        self.assertLess(children.index('Harriet Frances Webb'), children.index('Louisa May Denton'))


class TiePhraseTests(unittest.TestCase):
    """3. How two people knew each other is said for one of them without
    turning it round."""

    def test_a_bare_noun_phrase_takes_of(self):
        self.assertEqual(site.tie_words('Thomas Hartley and Charley Layng were fellow lodge '
                                        'members (associates)', 'associate'),
                         ('fellow lodge member', ' of '))

    def test_a_phrase_with_more_after_it_is_not_turned_round(self):
        self.assertEqual(site.tie_words('A and B were both witnesses at the wedding', 'associate'),
                         ('witness at the wedding', ', with '))
        self.assertEqual(site.tie_words('A and B were business partners in the Fairview mill',
                                        'associate'),
                         ('business partner in the Fairview mill', ', with '))
        # The line's own year is the date beside it, not part of the words.
        self.assertEqual(site.tie_words('A and B were neighbors in 1880', 'neighbor', years=(1880,)),
                         ('neighbor', ' of '))

    def test_age_phrase_says_under_2(self):
        self.assertEqual(site.age_phrase((0, 1)), 'under 2')


class BuiltProbeTests(_Base):
    """The auditor's own small archives."""

    P = 'p-aaaaaaaaaa'

    def _place(self, lid, name, kind, within=None):
        self.conn.execute('INSERT INTO places(id, name, hierarchy, within, kind) VALUES (?,?,?,?,?)',
                          (lid, name, name, within, kind))

    def test_a_wedding_far_from_home_sits_outside_the_home_box(self):
        self._seed_person(self.P, 'Thomas Hartley', surname='Hartley')
        self._seed_source('s-1111111111', 'Records', source_type='other', people=(self.P,))
        self._seed_claim('c-0000000001', 's-1111111111', 'residence', 'Living in Easton',
                         date_edtf='1850', place_text='Easton', persons=(self.P,))
        self._seed_claim('c-0000000002', 's-1111111111', 'marriage', 'Married', date_edtf='1871',
                         place_text='Fairview', persons=(self.P,))
        self._run(linked=False)
        boxes = _boxes(self._read(f'persons/{self.P}.html'))
        easton = [lines for p, lines in boxes if p.startswith('Easton')]
        self.assertTrue(easton, boxes)
        self.assertFalse(any('Married' in x for x in easton[0]), boxes)
        self.assertFalse(any(p.startswith('Fairview') for p, _l in boxes), boxes)

    def test_the_death_town_is_a_home(self):
        self._seed_person(self.P, 'Thomas Hartley', surname='Hartley')
        self._seed_source('s-1111111111', 'Records', source_type='other', people=(self.P,))
        self._seed_claim('c-0000000001', 's-1111111111', 'birth', 'Born', date_edtf='1840',
                         place_text='Easton', persons=(self.P,), roles={self.P: 'child'})
        self._seed_claim('c-0000000002', 's-1111111111', 'death', 'Died', date_edtf='1910',
                         place_text='Fairview', persons=(self.P,), roles={self.P: 'deceased'})
        self._seed_claim('c-0000000003', 's-1111111111', 'burial', 'Buried', date_edtf='1910',
                         place_text='Hilltop Cemetery', persons=(self.P,),
                         roles={self.P: 'deceased'})
        self._run(linked=False)
        self.assertEqual(dict(_facts(self._read(f'persons/{self.P}.html')))['Lived in'],
                         'Easton → Fairview')

    def test_a_job_in_another_town_is_not_a_home(self):
        # Delta audit S1, the homes probe: censuses at Fairview in 1870 and
        # 1880 with a Topeka job between. One Fairview stay, the job inside
        # it saying "Topeka" itself, and Topeka not under Lived in.
        self._seed_person(self.P, 'Thomas Hartley', surname='Hartley')
        self._seed_source('s-1111111111', 'Records', source_type='other', people=(self.P,))
        self._seed_claim('c-0000000001', 's-1111111111', 'census', 'Living in Fairview',
                         date_edtf='1870', place_text='Fairview', persons=(self.P,))
        self._seed_claim('c-0000000002', 's-1111111111', 'occupation',
                         'Clerk at the Topeka land office', date_edtf='1875',
                         place_text='Topeka', persons=(self.P,))
        self._seed_claim('c-0000000003', 's-1111111111', 'occupation', 'Clerk',
                         date_edtf='1876', persons=(self.P,))
        self._seed_claim('c-0000000004', 's-1111111111', 'census', 'Living in Fairview',
                         date_edtf='1880', place_text='Fairview', persons=(self.P,))
        self._run(linked=False)
        page = self._read(f'persons/{self.P}.html')
        self.assertEqual(dict(_facts(page))['Lived in'], 'Fairview')
        boxes = [(p, lines) for p, lines in _boxes(page) if p]
        self.assertEqual(len(boxes), 1, boxes)
        place, lines = boxes[0]
        self.assertTrue(place.startswith('Fairview') and '1870 to 1880' in place, place)
        # The jobs inside the stay; the census lines are the box itself.
        self.assertEqual(lines, ['1875 Clerk at the Topeka land office', '1876 Clerk'], boxes)
        self.assertFalse([p for p, _l in _boxes(page) if not p], _boxes(page))

    def test_a_hospital_named_inside_a_registered_town_is_the_town(self):
        # The delta 2 probe: the death record names Fairview Hospital, filed
        # under registered Fairview. The stay is Fairview, never the hospital.
        self._seed_person(self.P, 'Thomas Hartley', surname='Hartley')
        self._place('l-1111111111', 'Fairview', 'town')
        self._seed_source('s-1111111111', 'Records', source_type='other', people=(self.P,))
        self._seed_claim('c-0000000001', 's-1111111111', 'census', 'Living in Easton',
                         date_edtf='1880', place_text='Easton', persons=(self.P,))
        self._seed_claim('c-0000000002', 's-1111111111', 'death', 'Died', date_edtf='1900',
                         place_text='Fairview Hospital, Fairview, Kansas', persons=(self.P,),
                         roles={self.P: 'deceased'})
        self.conn.execute("UPDATE claims SET place_id = 'l-1111111111' WHERE id = 'c-0000000002'")
        self._run(linked=False)
        page = self._read(f'persons/{self.P}.html')
        self.assertEqual(dict(_facts(page))['Lived in'], 'Easton → Fairview')
        self.assertFalse([p for p, _l in _boxes(page) if 'Hospital' in p], _boxes(page))

    def test_a_registered_hospital_with_no_town_is_no_stay(self):
        self._seed_person(self.P, 'Thomas Hartley', surname='Hartley')
        self._place('l-2222222222', 'Mercy Hospital', 'hospital')
        self._seed_source('s-1111111111', 'Records', source_type='other', people=(self.P,))
        self._seed_claim('c-0000000001', 's-1111111111', 'census', 'Living in Easton',
                         date_edtf='1880', place_text='Easton', persons=(self.P,))
        self._seed_claim('c-0000000002', 's-1111111111', 'death', 'Died', date_edtf='1900',
                         persons=(self.P,), roles={self.P: 'deceased'})
        self.conn.execute("UPDATE claims SET place_id = 'l-2222222222' WHERE id = 'c-0000000002'")
        self._run(linked=False)
        self.assertEqual(dict(_facts(self._read(f'persons/{self.P}.html')))['Lived in'],
                         'Easton')

    def test_a_death_at_a_hospital_is_a_stay_in_its_town(self):
        # Delta 2: a building never opens a stay of its own; the death
        # counts for the town the hospital is in.
        self._seed_person(self.P, 'Thomas Hartley', surname='Hartley')
        self._seed_source('s-1111111111', 'Records', source_type='other', people=(self.P,))
        self._seed_claim('c-0000000001', 's-1111111111', 'census', 'Living in Easton',
                         date_edtf='1880', place_text='Easton', persons=(self.P,))
        self._seed_claim('c-0000000002', 's-1111111111', 'death', 'Died', date_edtf='1900',
                         place_text='Fairview Hospital, Fairview, Kansas',
                         persons=(self.P,), roles={self.P: 'deceased'})
        self._run(linked=False)
        page = self._read(f'persons/{self.P}.html')
        self.assertEqual(dict(_facts(page))['Lived in'], 'Easton → Fairview')
        self.assertFalse([p for p, _l in _boxes(page) if 'Hospital' in p], _boxes(page))

    def test_a_hospital_with_no_town_is_no_stay(self):
        self._seed_person(self.P, 'Thomas Hartley', surname='Hartley')
        self._seed_source('s-1111111111', 'Records', source_type='other', people=(self.P,))
        self._seed_claim('c-0000000001', 's-1111111111', 'census', 'Living in Easton',
                         date_edtf='1880', place_text='Easton', persons=(self.P,))
        self._seed_claim('c-0000000002', 's-1111111111', 'death', 'Died', date_edtf='1900',
                         place_text='Mercy Hospital', persons=(self.P,),
                         roles={self.P: 'deceased'})
        self._run(linked=False)
        page = self._read(f'persons/{self.P}.html')
        self.assertEqual(dict(_facts(page))['Lived in'], 'Easton')

    def test_a_one_year_job_in_a_later_home_town_opens_nothing(self):
        # Delta 2, round 3: the auditor's homes probe. Topeka is a home in
        # 1890 to 1895, but the 1875 clerk job there is one year between two
        # Fairview censuses, so it opens nothing and sits in the Fairview box.
        self._seed_person(self.P, 'Thomas Hartley', surname='Hartley')
        self._seed_source('s-1111111111', 'Records', source_type='other', people=(self.P,))
        rows = [('census', 'Living in Easton', '1850', 'Easton'),
                ('census', 'Living in Fairview', '1870', 'Fairview'),
                ('occupation', 'Clerk at the Topeka land office', '1875', 'Topeka'),
                ('occupation', 'Clerk', '1876', None),
                ('census', 'Living in Fairview', '1880', 'Fairview'),
                ('residence', 'Living in Topeka', '1890', 'Topeka'),
                ('residence', 'Living in Topeka', '1895', 'Topeka'),
                ('residence', 'Living in Fairview', '1900', 'Fairview')]
        for n, (kind, value, year, place) in enumerate(rows, 1):
            self._seed_claim(f'c-00000000{n:02d}', 's-1111111111', kind, value,
                             date_edtf=year, place_text=place, persons=(self.P,))
        self._seed_claim('c-0000000099', 's-1111111111', 'death', 'Died', date_edtf='1910',
                         place_text='Fairview', persons=(self.P,), roles={self.P: 'deceased'})
        self._run(linked=False)
        page = self._read(f'persons/{self.P}.html')
        self.assertEqual(dict(_facts(page))['Lived in'],
                         'Easton → Fairview → Topeka → Fairview')
        boxes = _boxes(page)
        self.assertFalse([p for p, _l in boxes if p.startswith('Topeka 1875')], boxes)
        first = next((lines for p, lines in boxes if p.startswith('Fairview 1870 to 1880')), None)
        self.assertIsNotNone(first, boxes)
        self.assertIn('1875 Clerk at the Topeka land office', first, boxes)
        self.assertIn('1876 Clerk', first, boxes)
        places = [p for p, _l in boxes if p]
        self.assertIn('Topeka 1890 to 1895', places, boxes)
        self.assertIn('Fairview 1900 to 1910', places, boxes)

    def test_a_church_service_in_a_home_town_opens_no_box_between_farms(self):
        # Delta 2, round 3, the place probe: a hospital death makes
        # Fairview a home, but one 1872 church service there sits between
        # two farm stays and opens nothing.
        self._seed_person(self.P, 'Thomas Hartley', surname='Hartley')
        self._place('l-1111111111', 'Fairview', 'town')
        self._seed_source('s-1111111111', 'Records', source_type='other', people=(self.P,))
        rows = [('c-0000000001', 'residence', 'Living at Hartley Farm', '1868', 'Hartley Farm'),
                ('c-0000000002', 'residence', 'Living at Hartley Farm', '1870', 'Hartley Farm'),
                ('c-0000000003', 'event', 'Attended a church service', '1872',
                 "St. Mark's Church, Fairview"),
                ('c-0000000004', 'residence', 'Living at Hall Farm', '1873', 'Hall Farm'),
                ('c-0000000005', 'residence', 'Living at Hall Farm', '1880', 'Hall Farm')]
        for cid, kind, value, year, place in rows:
            self._seed_claim(cid, 's-1111111111', kind, value, date_edtf=year,
                             place_text=place, persons=(self.P,))
        self._seed_claim('c-0000000006', 's-1111111111', 'death', 'Died', date_edtf='1900',
                         place_text='Fairview Hospital, Fairview', persons=(self.P,),
                         roles={self.P: 'deceased'})
        self.conn.execute("UPDATE claims SET place_id = 'l-1111111111' "
                          "WHERE id IN ('c-0000000003', 'c-0000000006')")
        self._run(linked=False)
        page = self._read(f'persons/{self.P}.html')
        self.assertEqual(dict(_facts(page))['Lived in'], 'Hartley Farm → Hall Farm → Fairview')
        self.assertFalse([p for p, _l in _boxes(page) if p.startswith('Fairview 1872')],
                         _boxes(page))

    def test_records_over_two_years_at_a_place_open_a_stay(self):
        # Round 5 (a): two jobs at Topeka in different years are a stay there.
        self._seed_person(self.P, 'Thomas Hartley', surname='Hartley')
        self._seed_source('s-1111111111', 'Records', source_type='other', people=(self.P,))
        self._seed_claim('c-0000000001', 's-1111111111', 'census', 'Living in Fairview',
                         date_edtf='1870', place_text='Fairview', persons=(self.P,))
        for n, year in ((2, '1885'), (3, '1887')):
            self._seed_claim(f'c-000000000{n}', 's-1111111111', 'occupation', 'Clerk',
                             date_edtf=year, place_text='Topeka', persons=(self.P,))
        self._run(linked=False)
        page = self._read(f'persons/{self.P}.html')
        self.assertEqual(dict(_facts(page))['Lived in'], 'Fairview → Topeka')

    def test_a_job_line_away_says_its_own_town(self):
        self._seed_person(self.P, 'Thomas Hartley', surname='Hartley')
        self._seed_source('s-1111111111', 'Records', source_type='other', people=(self.P,))
        for n, year in ((1, '1870'), (3, '1880')):
            self._seed_claim(f'c-000000000{n}', 's-1111111111', 'census', 'Living in Fairview',
                             date_edtf=year, place_text='Fairview', persons=(self.P,))
        self._seed_claim('c-0000000002', 's-1111111111', 'occupation', 'Clerk',
                         date_edtf='1875', place_text='Topeka', persons=(self.P,))
        self._run(linked=False)
        boxes = [(p, lines) for p, lines in _boxes(self._read(f'persons/{self.P}.html')) if p]
        self.assertEqual(len(boxes), 1, boxes)
        self.assertTrue(any('Topeka' in x for x in boxes[0][1]), boxes)



class PrintRuleTests(unittest.TestCase):
    """Delta audit S2: on paper, lines outside every stay keep a mark of
    their own, so they never read as lines of the box printed above."""

    def test_lines_outside_a_stay_keep_a_rule_on_paper(self):
        css = (Path(__file__).resolve().parents[1] / 'design' / 'styles.css').read_text(
            encoding='utf-8')
        # The print block that lays the timeline out flat.
        block = css[css.index('.life-tl { display: block; }'):]
        block = block[:block.index('\n}')]
        self.assertNotRegex(block, r'\.tl-place-none\s*\{[^}]*display:\s*none')
        rule = re.search(r'\.tl-place\.tl-place-none\s*\{([^}]*)\}', block)
        self.assertIsNotNone(rule, block)
        self.assertIn('border-top', rule.group(1))


class OwnWordsTests(unittest.TestCase):
    """A kept sentence loses only what the line already shows."""

    def strip(self, text, date):
        return site.strip_own_words(text, ['Thomas Hartley', 'Louisa May Hartley'], date)

    def test_a_fuller_date_than_the_line_shows_stays(self):
        # The line says 1891; the record's day and month are more.
        self.assertEqual(self.strip('Died at Fairview, on 5 July 1891', '1891'),
                         'Died at Fairview, on 5 July 1891')
        self.assertEqual(self.strip('Louisa May Hartley died 2 March 1948 at her home', '1948-03-02'),
                         'Died at her home')

    def test_a_qualified_date_stays(self):
        self.assertEqual(self.strip('Moved to Millbrook before 1900 to farm', '1900'),
                         'Moved to Millbrook before 1900 to farm')

    def test_about_goes_with_an_about_date(self):
        self.assertEqual(self.strip('Thomas Hartley born about 1840 in New York', '1840~'),
                         'Born in New York')

    def test_verb_first_after_the_name(self):
        self.assertEqual(self.strip('Thomas Hartley was enslaved by a planter', None),
                         'Enslaved by a planter')

    def test_an_escaped_character_at_the_end_keeps_its_semicolon(self):
        self.assertEqual(self.strip('Lived in Fairview &amp; &lt;i&gt;', '1880'),
                         'Lived in Fairview &amp; &lt;i&gt;')

    # Delta audit M1: the date goes only as a whole phrase at the start,
    # straight after the verb, or at the end; never out of the middle of
    # the sentence or out of a word such as a plot number.
    def test_a_leading_date_phrase_goes_whole(self):
        self.assertEqual(self.strip('In 1871 Thomas Hartley moved to Kansas', '1871'),
                         'Moved to Kansas')

    def test_a_plot_number_keeps_its_year(self):
        self.assertEqual(self.strip('Thomas Hartley was buried 1941 in plot 1941-B', '1941'),
                         'Buried in plot 1941-B')

    def test_an_ordinal_date_stays_whole(self):
        self.assertEqual(self.strip('Thomas Hartley died on the 4th of July, 1941', '1941-07-04'),
                         'Died on the 4th of July, 1941')

    def test_a_year_in_the_middle_stays(self):
        text = 'Worked at the 1860 job with a long description of the work'
        self.assertEqual(self.strip(text, '1860'), text)

    def test_a_date_phrase_before_a_place_phrase_goes(self):
        # Delta 2: marriage records are often worded this way.
        self.assertEqual(self.strip('Thomas Hartley married Margaret Cole in 1871 at Fairview',
                                    '1871'), 'Married Margaret Cole at Fairview')
        self.assertEqual(self.strip('Thomas Hartley married Margaret Cole on 4 March 1871, at home',
                                    '1871-03-04'), 'Married Margaret Cole, at home')
        # No "in" or "on" before it: not a date phrase.
        self.assertEqual(self.strip('Thomas Hartley was buried 1941 in plot 1941-B', '1941'),
                         'Buried in plot 1941-B')

    def test_a_trailing_date_goes(self):
        self.assertEqual(self.strip('Thomas Hartley moved to Kansas in 1871', '1871'),
                         'Moved to Kansas')
        self.assertEqual(self.strip('BA History, Kansas State University, 1977', '1977'),
                         'BA History, Kansas State University')


class PlaceWordTests(unittest.TestCase):
    """Delta audit M2: "in" or "at" before a place."""

    @staticmethod
    def builder(meta=None):
        b = site._SiteBuilder.__new__(site._SiteBuilder)
        b.place_meta = dict(meta or {})
        b.place_names = {k: v['name'] for k, v in b.place_meta.items()}
        b._shared_place = lambda t, i: (t, i)
        b._place_label = lambda t, i: t or b.place_names.get(i, '')
        return b

    def test_the_written_kind_decides_first(self):
        b = self.builder({'l-1111111111': {'kind': 'city', 'name': 'St. Louis'},
                          'l-2222222222': {'kind': 'county', 'name': 'Hall County'},
                          'l-3333333333': {'kind': 'cemetery', 'name': 'Oak Hill'}})
        self.assertEqual(b._place_prep('l-1111111111', 'St. Louis, Missouri'), 'in')
        self.assertEqual(b._place_prep('l-2222222222', 'Hall County, Nebraska'), 'in')
        self.assertEqual(b._place_prep('l-3333333333', 'Oak Hill'), 'at')

    def test_names_that_are_towns_take_in(self):
        b = self.builder()
        for name in ('St. Louis', 'Saint Paul', 'Hall County', 'Orleans Parish',
                     'Union Township', 'Mill Valley', 'Church Point'):
            self.assertEqual(b._place_prep(None, name), 'in', name)
        for name in ('Fairview Cemetery', "St. Mark's Church", 'Mercy Hospital',
                     'Hartley Farm', '214 North 5th Street'):
            self.assertEqual(b._place_prep(None, name), 'at', name)


class PlaceWordsTests(unittest.TestCase):

    def test_the_town_by_its_registered_name_but_a_place_in_it_by_its_own(self):
        for written in ('Fairview', 'Fairview City', 'City of Fairview', 'Fairview Township'):
            self.assertTrue(site._same_town_words(written, 'Fairview'), written)
        for written in ('Fairview Cemetery', "St. Mark's Churchyard", 'North Fairview'):
            self.assertFalse(site._same_town_words(written, 'Fairview'), written)

    def test_a_home_with_no_lines_gets_its_line_in_a_box_of_its_own(self):
        # (d) Thomas's 1850 Easton census makes no line of its own. The
        # final audit: the strip left Easton out while the place list under
        # it named it. Its line now sits in its own box, never an empty one.
        spans = [{'key': 'a', 'lo': 1850, 'hi': 1850}, {'key': 'b', 'lo': 1860, 'hi': 1860}]
        out = site.timeline_periods([], spans, lambda h: {'year': h['lo'], 'n': h['key']})
        self.assertEqual([([e['n'] for e in p['entries']], (p['span'] or {}).get('key')) for p in out],
                         [(['a'], 'a'), (['b'], 'b')])
        self.assertEqual(site.timeline_periods([], spans), [])

    def _boxes(self, entries, spans):
        return [([e['n'] for e in p['entries']], p['lo'], p['hi'])
                for p in site.timeline_periods(entries, spans)]

    def test_a_line_with_no_place_sits_in_the_home_it_falls_in(self):
        # (b) and (e): Ethel's one line, from the census naming her parents.
        spans = [{'key': 'f', 'lo': 1880, 'hi': 1880}]
        self.assertEqual(self._boxes([{'year': 1880, 'n': 1, 'place_key': None}], spans),
                         [([1], 1880, 1880)])

    def test_a_trip_during_a_stay_does_not_split_its_box(self):
        # (c) Thomas: Fairview 1871 to 1885, with the 1880 census family
        # lines, the 1882 lodge and the 1883 hunt inside.
        spans = [{'key': 'f', 'lo': 1871, 'hi': 1885}]
        entries = [{'year': 1871, 'n': 1, 'place_key': 'f'}, {'year': 1880, 'n': 2, 'place_key': None},
                   {'year': 1883, 'n': 3, 'place_key': 'marsh creek'},
                   {'year': 1885, 'n': 4, 'place_key': 'f'}]
        self.assertEqual(self._boxes(entries, spans), [([1, 2, 3, 4], 1871, 1885)])

    def test_two_stays_with_nothing_else_between_stay_two_boxes(self):
        # Louisa: married in Fairview 1895 and 1903, died there in 1948,
        # nothing recorded between: two stays, as the span rule draws them.
        spans = [{'key': 'f', 'lo': 1895, 'hi': 1903}, {'key': 'f', 'lo': 1948, 'hi': 1948}]
        entries = [{'year': 1895, 'n': 1, 'place_key': 'f'}, {'year': 1948, 'n': 2, 'place_key': 'f'}]
        self.assertEqual(self._boxes(entries, spans), [([1], 1895, 1903), ([2], 1948, 1948)])

    def test_a_line_between_two_stays_joins_them(self):
        # (b), (c): a line with no place between two stays at one home.
        spans = [{'key': 'f', 'lo': 1871, 'hi': 1875}, {'key': 'f', 'lo': 1900, 'hi': 1905}]
        entries = [{'year': 1871, 'n': 1, 'place_key': 'f'}, {'year': 1890, 'n': 2, 'place_key': None},
                   {'year': 1905, 'n': 3, 'place_key': 'f'}]
        self.assertEqual(self._boxes(entries, spans), [([1, 2, 3], 1871, 1905)])

    def test_a_line_at_another_place_keeps_two_stays_apart(self):
        # (a) James: the 1977 Manhattan degree between Fairview in 1955 and
        # 1978 to 2012 sits outside, and the Fairview funeral after the
        # Topeka death sits outside the Topeka box. A line elsewhere INSIDE
        # one stay's years stays inside it (the Topeka clerk probe).
        spans = [{'key': 'f', 'lo': 1955, 'hi': 1955}, {'key': 'f', 'lo': 1978, 'hi': 2012},
                 {'key': 't', 'lo': 2015, 'hi': 2015}]
        entries = [{'year': 1955, 'n': 1, 'place_key': 'f'},
                   {'year': 1977, 'n': 2, 'place_key': 'manhattan'},
                   {'year': 1978, 'n': 3, 'place_key': None},
                   {'year': 2015, 'n': 4, 'place_key': 't'},
                   {'year': 2015, 'n': 5, 'place_key': 'f'}]
        self.assertEqual(self._boxes(entries, spans),
                         [([1], 1955, 1955), ([2], None, None), ([3], 1978, 2012),
                          ([4], 2015, 2015), ([5], None, None)])

    def test_another_home_between_keeps_two_stays_apart(self):
        spans = [{'key': 'f', 'lo': 1955, 'hi': 1955}, {'key': 't', 'lo': 1965, 'hi': 1965},
                 {'key': 'f', 'lo': 1978, 'hi': 2012}]
        entries = [{'year': 1955, 'n': 1, 'place_key': 'f'},
                   {'year': 1965, 'n': 2, 'place_key': 't'},
                   {'year': 1990, 'n': 3, 'place_key': 'f'}]
        self.assertEqual(self._boxes(entries, spans),
                         [([1], 1955, 1955), ([2], 1965, 1965), ([3], 1978, 2012)])

if __name__ == '__main__':
    unittest.main()
