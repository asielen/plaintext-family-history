"""test_site_person_audit.py - a person page never says what its records do
not (the audit of the person-words-facts build, 2026-12-09).

Read on the example archive's shared site, as a relative reads it:

- A family line's age is the page's person's, said so: "Terry was 53 or
  54" beside "Father Harold Lindqvist died", never "aged 53 or 54", which
  reads as Harold's age. A baby's age reads "under 2", not "not yet 2".
- "Born to" only on a birth: a census naming Ethel's parents is her home
  row, "Living in Fairview".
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
from example_site import children_lists, example_site  # noqa: E402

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
        # A parent's second marriage is no row of the child's life (TOOLING
        # §12, "Life at a glance: one row per fact"); her death is.
        mother = self.line(MARYANN, 'Mother Ida Mae Castle died')
        self.assertEqual(mother['age'], 'Mary was 56 or 57')
        # A child of no known sex is named alone, never "Child".
        child = self.line(HAROLD, 'Terry Lindqvist born')
        self.assertEqual(child['age'], 'Harold was 23 or 24')

    def test_no_family_line_anywhere_reads_aged(self):
        for f in sorted((self.out / 'persons').glob('p-*.html')):
            for e in _lines(f.read_text(encoding='utf-8')):
                if 'tl-family' in e['cls']:
                    self.assertFalse(e['age'].startswith('aged'), (f.stem, e))

    def test_a_baby_is_under_2_not_not_yet_2(self):
        # Joan's sister's wedding, when Joan was a baby, is no row of
        # Joan's life now (TOOLING §12, "Life at a glance: one row per
        # fact"); `age_phrase` keeps "under 2" (TiePhraseTests).
        for f in sorted((self.out / 'persons').glob('p-*.html')):
            self.assertNotIn('not yet', _timeline(f.read_text(encoding='utf-8')), f.stem)

    # 2. "Born to" only on a birth

    def test_a_census_naming_the_parents_reads_daughter_of(self):
        for pid in (ETHEL, FRANCES):
            lines = [e['what'] for e in _lines(self.page(pid))]
            self.assertFalse(any(w.startswith('Born to') for w in lines), (pid, lines))
            # The census is her home row now, not a line of its own
            # (TOOLING §12, "Life at a glance: one row per fact").
            self.assertEqual(lines, ['Living in Fairview'], pid)

    # 4 and 5. The place strip and Lived in

    def test_a_line_sits_beside_the_place_it_happened_in(self):
        boxes = _boxes(self.page(JAMES))
        places = [p for p, _lines_ in boxes if p]
        self.assertFalse(any(p.startswith('Fairview Cemetery') for p in places), boxes)
        # The death alone in Topeka opens no box: its line sits in the last.
        self.assertFalse([p for p, _l in boxes if p.startswith('Topeka')], boxes)
        self.assertTrue(any('Died in Topeka' in x for x in boxes[0][1]), boxes)

    def test_lived_in_is_homes(self):
        thomas = dict(_facts(self.page(THOMAS)))['Lived in']
        self.assertNotIn('Marsh Creek', thomas)
        # His birth in "New York" sits beside Easton, a town in it: Easton says it.
        self.assertEqual(thomas, 'Easton → Fairview')
        james = dict(_facts(self.page(JAMES)))['Lived in']
        self.assertNotIn('Manhattan', james)
        self.assertNotIn('Cemetery', james)
        self.assertEqual(james, 'Fairview')
        strip = [p for p, _l in _boxes(self.page(THOMAS)) if p]
        self.assertFalse(any('Marsh Creek' in p for p in strip), strip)

    # The place boxes are towns (TOOLING §12, "Place boxes"): each from the
    # first record there until the next town begins.
    def test_thomas_wedding_opens_his_fairview_stay(self):
        # Born "in New York" (the state) sits in Easton, the New York town
        # of the 1850 census; the wedding and the 1880 census make Fairview
        # a town he lived in, from the wedding.
        boxes = _boxes(self.page(THOMAS))
        self.assertEqual([p for p, _l in boxes], ['Easton 1840 to 1871', 'Fairview 1871 to 1885'],
                         boxes)
        self.assertTrue(any('Married' in x for x in boxes[1][1]), boxes)
        self.assertTrue(any('Born in New York' in x for x in boxes[0][1]), boxes)

    def test_james_teaching_years_are_a_stay(self):
        # The degree in Manhattan is a visit; the death alone in Topeka
        # opens no town, so Fairview runs to the death; the funeral after
        # the death sits outside.
        boxes = _boxes(self.page(JAMES))
        self.assertEqual([p for p, _l in boxes], ['Fairview 1955 to 2015', ''], boxes)
        self.assertTrue(any('Manhattan' in x for x in boxes[0][1]), boxes)
        self.assertTrue(any('Funeral' in x for x in boxes[1][1]), boxes)

    def test_louisa_weddings_sit_in_her_fairview_stay(self):
        # Her 1895 wedding notice and her death notice are her own records,
        # newspaper or not: with the 1903 wedding they make Fairview her
        # town from 1895 to her death.
        boxes = _boxes(self.page(LOUISA))
        self.assertEqual([p for p, _l in boxes if p], ['Fairview 1895 to 1948'], boxes)
        fairview = [lines for p, lines in boxes if p.startswith('Fairview')][0]
        self.assertTrue(any('Married Edwin Pryor' in x for x in fairview), boxes)
        self.assertTrue(any('Married Calvin' in x for x in fairview), boxes)

    # 6 and 7. A kept sentence drops the name and the date, and names its
    # place the short way

    def test_a_kept_sentence_drops_the_name_and_the_date(self):
        # A row says its fact the timeline's way (TOOLING §12, "Life at a
        # glance: one row per fact"): verb first, no name, no date.
        died = self.line(LOUISA, 'Died in Fairview')
        self.assertNotIn('1948', died['what'])
        self.assertNotIn('Louisa', died['what'])
        degree = self.line(JAMES, 'Graduated from Kansas State University')
        self.assertNotIn('1977', degree['what'])
        self.line(JAMES, 'Funeral in Fairview')
        # A hunting trip is none of the life's facts: no row.
        self.assertFalse([e for e in _lines(self.page(THOMAS)) if 'Marsh Creek' in e['what']])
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
        # The job word from "bookkeeper, Plains Junction Railroad", in its
        # town the short way (TOOLING §12, "Life at a glance: one row per
        # fact").
        clerk = self.line(THOMAS, 'Worked as a bookkeeper')
        self.assertEqual(clerk['what'], 'Worked as a bookkeeper in Fairview')
        degree = self.line(JAMES, 'Graduated from Kansas State University')
        self.assertEqual(degree['what'],
                         'Graduated from Kansas State University in Manhattan, BA History')
        # James's teaching is one newspaper item, but his obituary sums up a
        # career of many years: a row (TOOLING §12, "Life at a glance").
        self.assertEqual([e['what'] for e in _lines(self.page(JAMES)) if 'teacher' in e['what']],
                         ['Worked as a history teacher in Fairview'])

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
        self.assertEqual(children, '4: 3 with Arthur Penrose and 1 with Harold Lindqvist')
        ((_lead, groups), *_step) = children_lists(self.page(IDA))
        self.assertEqual([(who.split(',')[0], [re.sub(r' \d.*', '', k) for k in kids]) for who, kids in groups],
                         [('with Arthur Penrose', ['Paul Penrose', 'Mary Ann Penrose', 'James Penrose']),
                          ('with Harold Lindqvist', ['Joan Lindqvist'])])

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

    def _stays(self):
        """The places the life map and stays rule read as homes
        (`_person_places_lived`), oldest first, as plain words."""
        import unittest.mock
        seen = []
        real = site._SiteBuilder._person_places_lived

        def spy(builder, pid, page_dir):
            out = real(builder, pid, page_dir)
            if pid == self.P:
                seen[:] = [str(x['short']) for x in out]
            return out
        with unittest.mock.patch.object(site._SiteBuilder, '_person_places_lived', spy):
            self._run(linked=False)
        return [re.sub(r'<[^>]+>', '', x) for x in seen]

    P = 'p-aaaaaaaaaa'

    def _place(self, lid, name, kind, within=None):
        self.conn.execute('INSERT INTO places(id, name, hierarchy, within, kind) VALUES (?,?,?,?,?)',
                          (lid, name, name, within, kind))

    def test_a_wedding_far_from_home_opens_no_box(self):
        self._seed_person(self.P, 'Thomas Hartley', surname='Hartley')
        self._seed_source('s-1111111111', 'Records', source_type='other', people=(self.P,))
        self._seed_claim('c-0000000001', 's-1111111111', 'residence', 'Living in Easton',
                         date_edtf='1850', place_text='Easton, Kansas', persons=(self.P,))
        self._seed_claim('c-0000000002', 's-1111111111', 'marriage', 'Married', date_edtf='1871',
                         place_text='Fairview, Kansas', persons=(self.P,))
        self._run(linked=False)
        boxes = _boxes(self._read(f'persons/{self.P}.html'))
        easton = [lines for p, lines in boxes if p.startswith('Easton')]
        self.assertTrue(easton, boxes)
        # One wedding away is a visit: its line sits in the box of its date.
        self.assertTrue(any('Married' in x for x in easton[0]), boxes)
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
        # The stay rule the life map reads: the death town is a home.
        self.assertEqual(self._stays(), ['Easton', 'Fairview'])

    def test_key_facts_lived_in_names_the_towns_of_the_boxes_not_the_death_town(self):
        self._seed_person(self.P, 'Thomas Hartley', surname='Hartley')
        self._seed_source('s-1111111111', 'Records', source_type='other', people=(self.P,))
        self._seed_claim('c-0000000001', 's-1111111111', 'birth', 'Born', date_edtf='1840',
                         place_text='Easton', persons=(self.P,), roles={self.P: 'child'})
        self._seed_claim('c-0000000002', 's-1111111111', 'death', 'Died', date_edtf='1910',
                         place_text='Fairview', persons=(self.P,), roles={self.P: 'deceased'})
        self._run(linked=False)
        # Born in Easton and nothing more there: a birthplace, not a home
        # (#834), so there is no Lived in at all.
        self.assertNotIn('Lived in', dict(_facts(self._read(f'persons/{self.P}.html'))))

    def test_a_job_in_another_town_is_not_a_home(self):
        # Delta audit S1, the homes probe: censuses at Fairview in 1870 and
        # 1880 with a Topeka job between. One Fairview stay, the job inside
        # it saying "Topeka" itself, and Topeka not under Lived in.
        self._seed_person(self.P, 'Thomas Hartley', surname='Hartley')
        self._seed_source('s-1111111111', 'Records', source_type='other', people=(self.P,))
        self._seed_claim('c-0000000001', 's-1111111111', 'census', 'Living in Fairview',
                         date_edtf='1870', place_text='Fairview, Kansas', persons=(self.P,))
        self._seed_claim('c-0000000002', 's-1111111111', 'occupation',
                         'Clerk at the Topeka land office', date_edtf='1875',
                         place_text='Topeka, Kansas', persons=(self.P,))
        self._seed_claim('c-0000000003', 's-1111111111', 'occupation', 'Clerk',
                         date_edtf='1876', persons=(self.P,))
        self._seed_claim('c-0000000004', 's-1111111111', 'census', 'Living in Fairview',
                         date_edtf='1880', place_text='Fairview, Kansas', persons=(self.P,))
        self._run(linked=False)
        page = self._read(f'persons/{self.P}.html')
        self.assertEqual(dict(_facts(page))['Lived in'], 'Fairview')
        boxes = [(p, lines) for p, lines in _boxes(page) if p]
        self.assertEqual(len(boxes), 1, boxes)
        place, lines = boxes[0]
        self.assertTrue(place.startswith('Fairview') and '1870 to 1880' in place, place)
        # The home row, then the one clerk job inside the stay, in its own
        # town (TOOLING §12, "Life at a glance: one row per fact").
        self.assertEqual(lines, ['in 1870 Living in Fairview', '1875 Worked as a clerk in Topeka'],
                         boxes)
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
        self.assertEqual(dict(_facts(page))['Lived in'], 'Easton')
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
        self.assertEqual(self._stays(), ['Easton', 'Fairview'])
        page = self._read(f'persons/{self.P}.html')
        self.assertFalse([p for p, _l in _boxes(page) if 'Hospital' in p], _boxes(page))

    def test_key_facts_lived_in_leaves_a_hospital_death_town_to_the_boxes(self):
        self._seed_person(self.P, 'Thomas Hartley', surname='Hartley')
        self._seed_source('s-1111111111', 'Records', source_type='other', people=(self.P,))
        self._seed_claim('c-0000000001', 's-1111111111', 'census', 'Living in Easton',
                         date_edtf='1880', place_text='Easton', persons=(self.P,))
        self._seed_claim('c-0000000002', 's-1111111111', 'death', 'Died', date_edtf='1900',
                         place_text='Fairview Hospital, Fairview, Kansas',
                         persons=(self.P,), roles={self.P: 'deceased'})
        self._run(linked=False)
        page = self._read(f'persons/{self.P}.html')
        self.assertEqual(dict(_facts(page))['Lived in'], 'Easton')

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
        rows = [('census', 'Living in Easton', '1850', 'Easton, Kansas'),
                ('census', 'Living in Fairview', '1870', 'Fairview, Kansas'),
                ('occupation', 'Clerk at the Topeka land office', '1875', 'Topeka, Kansas'),
                ('occupation', 'Clerk', '1876', None),
                ('census', 'Living in Fairview', '1880', 'Fairview, Kansas'),
                ('residence', 'Living in Topeka', '1890', 'Topeka, Kansas'),
                ('residence', 'Living in Topeka', '1895', 'Topeka, Kansas'),
                ('residence', 'Living in Fairview', '1900', 'Fairview, Kansas')]
        for n, (kind, value, year, place) in enumerate(rows, 1):
            self._seed_claim(f'c-00000000{n:02d}', 's-1111111111', kind, value,
                             date_edtf=year, place_text=place, persons=(self.P,))
        self._seed_claim('c-0000000099', 's-1111111111', 'death', 'Died', date_edtf='1910',
                         place_text='Fairview, Kansas', persons=(self.P,), roles={self.P: 'deceased'})
        self._run(linked=False)
        page = self._read(f'persons/{self.P}.html')
        self.assertEqual(dict(_facts(page))['Lived in'],
                         'Easton → Fairview → Topeka → Fairview')
        boxes = _boxes(page)
        self.assertFalse([p for p, _l in boxes if p.startswith('Topeka 1875')], boxes)
        # Each box runs until the next town begins.
        first = next((lines for p, lines in boxes if p.startswith('Fairview 1870 to 1890')), None)
        self.assertIsNotNone(first, boxes)
        # One clerk job, one row (TOOLING §12, "Life at a glance: one row
        # per fact").
        self.assertIn('1875 Worked as a clerk in Topeka', first, boxes)
        self.assertFalse([x for x in first if x.startswith('1876')], boxes)
        self.assertEqual([p for p, _l in boxes if p],
                         ['Easton 1850 to 1870', 'Fairview 1870 to 1890', 'Topeka 1890 to 1900',
                          'Fairview 1900 to 1910'], boxes)

    def test_farms_with_no_town_do_not_split_the_town_box(self):
        # Delta 2, round 3, the place probe: two Fairview records and the
        # hospital death make Fairview a home. The farms name no town, so
        # they neither open nor close a box: Fairview runs from the 1872
        # church service to the death, and the farm years before it sit
        # outside every box.
        self._seed_person(self.P, 'Thomas Hartley', surname='Hartley')
        self._place('l-1111111111', 'Fairview', 'town')
        self._seed_source('s-1111111111', 'Records', source_type='other', people=(self.P,))
        rows = [('c-0000000001', 'residence', 'Living at Hartley Farm', '1868', 'Hartley Farm'),
                ('c-0000000002', 'residence', 'Living at Hartley Farm', '1870', 'Hartley Farm'),
                # Two records in Fairview on different dates make it a home;
                # an event would not (#846).
                ('c-0000000003', 'occupation', "Sexton at St. Mark's", '1872',
                 "St. Mark's Church, Fairview"),
                ('c-0000000004', 'residence', 'Living at Hall Farm', '1873', 'Hall Farm'),
                ('c-0000000005', 'residence', 'Living at Hall Farm', '1880', 'Hall Farm'),
                ('c-0000000007', 'occupation', 'Secretary of the Fairview lodge', '1885',
                 'Masonic Hall, Fairview')]
        for cid, kind, value, year, place in rows:
            self._seed_claim(cid, 's-1111111111', kind, value, date_edtf=year,
                             place_text=place, persons=(self.P,))
        self._seed_claim('c-0000000006', 's-1111111111', 'death', 'Died', date_edtf='1900',
                         place_text='Fairview Hospital, Fairview', persons=(self.P,),
                         roles={self.P: 'deceased'})
        self.conn.execute("UPDATE claims SET place_id = 'l-1111111111' "
                          "WHERE id IN ('c-0000000003', 'c-0000000006', 'c-0000000007')")
        self._run(linked=False)
        page = self._read(f'persons/{self.P}.html')
        self.assertEqual(dict(_facts(page))['Lived in'], 'Fairview')
        # The farm years open no box and, a home with no town, make no row
        # (TOOLING §12, "Life at a glance: one row per fact"), so nothing
        # sits outside the box.
        self.assertEqual([p for p, _l in _boxes(page)], ['Fairview 1872 to 1900'],
                         _boxes(page))
        self.assertFalse([p for p, _l in _boxes(page) if 'Farm' in p], _boxes(page))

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
                             date_edtf=year, place_text='Fairview, Kansas', persons=(self.P,))
        self._seed_claim('c-0000000002', 's-1111111111', 'occupation', 'Clerk',
                         date_edtf='1875', place_text='Topeka, Kansas', persons=(self.P,))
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
        # (How lines fall into the town boxes: test_site_place_boxes.py.)
        spans = [{'key': 'a', 'start': '1850', 'lo': 1850, 'hi': 1860},
                 {'key': 'b', 'start': '1860', 'lo': 1860, 'hi': 1860}]
        out = site.timeline_periods(
            [], spans, lambda h: {'year': h['lo'], 'when': h['start'], 'n': h['key']})
        self.assertEqual([([e['n'] for e in p['entries']], (p['span'] or {}).get('key')) for p in out],
                         [(['a'], 'a'), (['b'], 'b')])
        self.assertEqual(site.timeline_periods([], spans), [])


if __name__ == '__main__':
    unittest.main()
