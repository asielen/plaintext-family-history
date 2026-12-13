"""
test_site_place_visitors.py: a place's page says who lived, worked, was born,
married, died or was buried there, names a visitor only on one "Also here"
line, and never places a person a record merely mentions.

What the owner gets from this: a town's page no longer lists two descendants
who once searched its courthouse among the people who lived there, and no
longer says that the ancestors they were looking for came along. The same
holds for a person's own timeline: "Living in Millbrook, with ..." names only
the people the record places there. TOOLING §12, "Place", states the rule.

Built on the busy-person archive (tests/busy_person.py), with one more record
written here: Frank Hartley living in Millbrook in 1920, a record that
mentions his grandfather Amos, and a talk Frank gave there in 1925 that
mentions Ezra Hartley (Ezra's is the only role written on it).
"""

import importlib.util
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

_spec = importlib.util.spec_from_file_location('fha_site_place_visitors', ROOT / 'tools' / 'site.py')
site = importlib.util.module_from_spec(_spec)
sys.modules['fha_site_place_visitors'] = site
_spec.loader.exec_module(site)


def _add_frank_records(root: Path, ids: dict) -> dict:
    """Write one source with Frank's 1920 residence in Millbrook (mentioning
    Amos) and his 1925 talk there (mentioning Ezra). Returns the claim ids."""
    frank, man, father = ids['grandson'], ids['man'], ids['father']
    millbrook = ids['places']['Millbrook']
    names = ids['people']
    sid, lived, talk = _id('s', 900), _id('c', 900), _id('c', 901)

    def person(pid):
        return f'    - "[[{pid}|{names[pid]}]]"'

    text = '\n'.join([
        '---', f'id: {sid}', 'title: "Millbrook Courier, Frank Hartley notes"', 'source_type: other',
        "source_date: '1925'", 'source_class: original', 'citation: "Invented record."',
        'people:', f'  - "[[{frank}|{names[frank]}]]"', f'  - "[[{man}|{names[man]}]]"',
        f'  - "[[{father}|{names[father]}]]"', 'places:', f'  - "[[{millbrook}]]"',
        'created: 2026-12-01', '---', '', '## Claims', '```yaml',
        f'- id: {lived}', '  type: residence', '  value: Frank Hartley lived in Millbrook',
        '  persons:', person(frank), person(man), '  date: 1920', f'  place: {millbrook}',
        '  status: accepted', '  reviewed: 2026-12-01', '  reviewed_by: human', '  confidence: medium',
        '  roles:', f'    subject: [{frank}]', f'    mentioned: [{man}]', '',
        f'- id: {talk}', '  type: event', '  subtype: visit',
        '  value: Frank Hartley gave a talk about the old mill',
        '  persons:', person(frank), person(father), '  date: 1925', f'  place: {millbrook}',
        '  status: accepted', '  reviewed: 2026-12-01', '  reviewed_by: human', '  confidence: medium',
        # Only Ezra carries a role: a record about Frank with his name
        # left unroled, as a quick entry often is.
        '  roles:', f'    mentioned: [{father}]',
        '```', '', '## Notes', 'Invented for tests.', ''])
    (root / 'sources' / 'other').mkdir(parents=True, exist_ok=True)
    (root / 'sources' / 'other' / f'frank-hartley-notes_{sid}.md').write_text(text, encoding='utf-8')
    return {'lived': lived, 'talk': talk}


# Thirteen guests at Stowbridge, the man's second town, written in no
# order, so the "Also here" line has to sort them and fold the thirteenth.
_GUESTS = [('Mary', 'Webb'), ('John', 'Avery'), ('Ann', 'Kemp'), ('Paul', 'Odell'),
           ('Rose', 'Barlow'), ('Carl', 'Penrose'), ('Ida', 'Dorsey'), ('Hugh', 'Frost'),
           ('Ella', 'Tillman'), ('Otto', 'Castle'), ('Lena', 'Reed'), ('Amos', 'Hensley'),
           ('Jane', 'Briggs')]


def _add_stowbridge_guests(root: Path, ids: dict) -> dict:
    """Write thirteen people who came to Stowbridge and one record of them:
    a visit each (the first with no subtype, only the word "visited"), and,
    for three of them, a funeral at the church, an arrival at the station
    and an undated prize at the fair. Returns their ids."""
    town = ids['places']['Stowbridge']
    sid = _id('s', 901)
    guests = []
    for n, (given, surname) in enumerate(_GUESTS):
        pid = _id('p', 900 + n)
        guests.append(pid)
        ids['people'][pid] = f'{given} {surname}'
        (root / 'people' / 'connections' / f'{surname.lower()}__{given.lower()}_{pid}.md').write_text(
            '\n'.join(['---', f'id: {pid}', f'name: {given} {surname}', 'sex: F', 'living: false',
                       'tier: curated', '---', f'# {given} {surname}', '']), encoding='utf-8')

    def claim(n, cid, ctype, value, pid, date=None, subtype=None):
        out = [f'- id: {cid}', f'  type: {ctype}']
        if subtype:
            out.append(f'  subtype: {subtype}')
        out += [f'  value: {value}', '  persons:', f'    - "[[{pid}|{ids["people"][pid]}]]"']
        if date:
            out.append(f'  date: {date}')
        out += [f'  place: {town}', '  status: accepted', '  reviewed: 2026-12-01',
                '  reviewed_by: human', '  confidence: medium', '']
        return out

    lines, cids = [], {}
    for n, pid in enumerate(guests):
        name = ids['people'][pid]
        if n == 0:
            lines += claim(n, _id('c', 910 + n), 'event', f'{name} visited Stowbridge', pid, '1900-07-04')
        else:
            lines += claim(n, _id('c', 910 + n), 'event', f'{name} came to the Stowbridge fair', pid,
                           '1900-07-04', 'visit')
    cids['funeral'], cids['arrival'], cids['prize'] = _id('c', 930), _id('c', 931), _id('c', 932)
    lines += claim(0, cids['funeral'], 'event', f'Funeral of {ids["people"][guests[1]]} at the Methodist church',
                   guests[1], '1901-03-02', 'funeral')
    lines += claim(0, cids['arrival'], 'immigration', f'{ids["people"][guests[2]]} arrived by train from the east',
                   guests[2], '1899-05-10')
    lines += claim(0, cids['prize'], 'event', f'{ids["people"][guests[3]]} won a prize for her quilt',
                   guests[3], None, 'award')
    text = '\n'.join(['---', f'id: {sid}', 'title: "Stowbridge guest book"', 'source_type: other',
                      "source_date: '1901'", 'source_class: original', 'citation: "Invented record."',
                      'people:'] + [f'  - "[[{p}|{ids["people"][p]}]]"' for p in guests]
                     + ['places:', f'  - "[[{town}]]"', 'created: 2026-12-01', '---', '',
                        '## Claims', '```yaml'] + lines + ['```', '', '## Notes', 'Invented for tests.', ''])
    (root / 'sources' / 'other' / f'stowbridge-guest-book_{sid}.md').write_text(text, encoding='utf-8')
    return {'guests': guests, **cids}


def _add_parked_visit(root: Path, ids: dict) -> dict:
    """Write Nell Ashby, who came to Pellham in 1880, on a record the owner
    has looked at and not yet accepted (`status: suggested` with a
    `reviewed:` day): the preview shows it, marked; the shared site does
    not. Returns {'pid', 'claim'}."""
    pid, sid, cid = _id('p', 950), _id('s', 950), _id('c', 950)
    town = ids['places']['Pellham']
    ids['people'][pid] = 'Nell Ashby'
    (root / 'people' / 'connections' / f'ashby__nell_{pid}.md').write_text(
        '\n'.join(['---', f'id: {pid}', 'name: Nell Ashby', 'sex: F', 'living: false',
                   'tier: curated', '---', '# Nell Ashby', '']), encoding='utf-8')
    text = '\n'.join([
        '---', f'id: {sid}', 'title: "Pellham visitors list, 1880"', 'source_type: other',
        "source_date: '1880'", 'source_class: original', 'citation: "Invented record."',
        'people:', f'  - "[[{pid}|Nell Ashby]]"', 'places:', f'  - "[[{town}]]"',
        'created: 2026-12-01', '---', '', '## Claims', '```yaml',
        f'- id: {cid}', '  type: event', '  subtype: visit',
        '  value: Nell Ashby came to Pellham for the harvest dance',
        '  persons:', f'    - "[[{pid}|Nell Ashby]]"', '  date: 1880-09-18', f'  place: {town}',
        '  status: suggested', '  reviewed: 2026-12-01', '  reviewed_by: human', '  confidence: medium',
        '```', '', '## Notes', 'Invented for tests.', ''])
    (root / 'sources' / 'other' / f'pellham-visitors-list_{sid}.md').write_text(text, encoding='utf-8')
    # Frank took his granddaughter Alice to Pellham in 1950. When Alice is
    # living the shared site shows this record without its words and names
    # no one from it on "Also here", so its line must stay.
    frank, alice = ids['grandson'], ids['visitors'][0]
    sid2, cid2 = _id('s', 951), _id('c', 951)
    text = '\n'.join([
        '---', f'id: {sid2}', 'title: "Pellham Herald, 1950"', 'source_type: other',
        "source_date: '1950'", 'source_class: original', 'citation: "Invented record."',
        'people:', f'  - "[[{frank}|Frank Hartley]]"', f'  - "[[{alice}|Alice Hartley]]"',
        'places:', f'  - "[[{town}]]"', 'created: 2026-12-01', '---', '', '## Claims', '```yaml',
        f'- id: {cid2}', '  type: event', '  subtype: visit',
        '  value: Frank Hartley brought his granddaughter Alice to see the old fairground',
        '  persons:', f'    - "[[{frank}|Frank Hartley]]"', f'    - "[[{alice}|Alice Hartley]]"',
        '  date: 1950-08-12', f'  place: {town}', '  status: accepted', '  reviewed: 2026-12-01',
        '  reviewed_by: human', '  confidence: medium', '  roles:', f'    subject: [{frank}]',
        f'    companion: [{alice}]', '```', '', '## Notes', 'Invented for tests.', ''])
    (root / 'sources' / 'other' / f'pellham-herald-1950_{sid2}.md').write_text(text, encoding='utf-8')
    return {'pid': pid, 'claim': cid, 'unworded': cid2}


def _build(tmp: Path, name: str, *, living_visitors: bool, linked: bool) -> tuple[dict, Path]:
    root = tmp / name
    ids = busy_person.make_busy_archive(root, living_visitors=living_visitors)
    ids['claims'] = _add_frank_records(root, ids)
    ids['stowbridge'] = _add_stowbridge_guests(root, ids)
    ids['parked'] = _add_parked_visit(root, ids)
    busy_person.build_busy_index(root)
    out = tmp / f'{name}-site'
    result = busy_person.build_busy_site(root, out, site, linked=linked)
    assert result['status'] == 'ok', result.get('messages')
    return ids, out


def _section(page: str, name: str) -> str:
    """The HTML of one named section of a page ('' when the page has none)."""
    m = re.search(rf'<section id="{name}"[^>]*>(.*?)</section>', page, re.S)
    return m.group(1) if m else ''


def _also_here(section: str) -> str:
    m = re.search(r'<div class="who-also">(.*?)</div>', section, re.S)
    return m.group(1) if m else ''


def _rows(section: str) -> str:
    """The chart's rows, without the "Also here" line."""
    return re.sub(r'<div class="who-also">.*?</div>', '', section, flags=re.S)


def _lines(section: str) -> list[str]:
    return re.findall(r'<li.*?</li>', section, re.S)


class _Shared(unittest.TestCase):
    """One shared build of the busy archive, visitors not living."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.ids, cls.out = _build(Path(cls._tmp.name), 'shared', living_visitors=False, linked=False)

    def place(self, name: str) -> str:
        lid = self.ids['places'][name]
        return (self.out / 'places' / f'{lid}.html').read_text(encoding='utf-8')

    def person(self, pid: str) -> str:
        return (self.out / 'persons' / f'{pid}.html').read_text(encoding='utf-8')

    def href(self, pid: str) -> str:
        return f'{pid}.html'


class WhoWasHereTests(_Shared):

    def test_a_resident_is_listed_in_the_chart(self):
        who = _rows(_section(self.place('Millbrook'), 'who-was-here'))
        self.assertIn(self.href(self.ids['man']), who)
        self.assertIn(self.href(self.ids['grandson']), who)

    def test_a_visitor_is_on_the_also_here_line_and_not_in_the_chart(self):
        who = _section(self.place('Pellham'), 'who-was-here')
        self.assertIn(self.href(self.ids['man']), _also_here(who))
        self.assertNotIn(self.href(self.ids['man']), _rows(who))
        self.assertIn('Also here', _also_here(who))

    def test_a_visit_is_not_a_line_on_the_place_timeline(self):
        page = self.place('Pellham')
        self.assertNotIn('Fourth of July', _section(page, 'timeline'))
        self.assertNotIn('Fourth of July', page)

    def test_a_resident_with_a_visit_is_listed_once_and_not_as_a_visitor(self):
        who = _section(self.place('Millbrook'), 'who-was-here')
        frank = self.href(self.ids['grandson'])
        self.assertEqual(_rows(who).count(f'{frank}"'), 1, 'Frank is one row')
        self.assertNotIn(frank, _also_here(who))
        # His own talk in his own town stays on the town's timeline.
        self.assertIn('gave a talk about the old mill', _section(self.place('Millbrook'), 'timeline'))

    def test_a_place_with_only_visitors_shows_the_heading_and_the_also_here_line(self):
        who = _section(self.place('Quillan'), 'who-was-here')
        line = _also_here(who)
        for pid in self.ids['visitors']:
            self.assertIn(self.href(pid), line)
        for part in ('who-chart', 'who-row', 'who-note', 'No one in the records'):
            self.assertNotIn(part, who)
        rest = re.sub(r'<div class="who-also">.*?</div>|<h2.*?</h2>', '', who, flags=re.S)
        self.assertEqual(rest.strip(), '', 'nothing but the heading and the line')
        # The research visit is not a line on Quillan's timeline.
        self.assertNotIn('searched the Quillan courthouse', _section(self.place('Quillan'), 'timeline'))


class TownWithResidentsAndVisitorsTests(_Shared):
    """Stowbridge: the man lived there; thirteen guests came to it."""

    def setUp(self):
        self.page = self.place('Stowbridge')
        self.who = _section(self.page, 'who-was-here')
        self.timeline = _section(self.page, 'timeline')
        self.guests = self.ids['stowbridge']['guests']

    def test_the_also_here_line_follows_the_charts_note(self):
        self.assertIn(self.href(self.ids['man']), _rows(self.who))
        self.assertLess(self.who.index('who-note'), self.who.index('who-also'))
        for pid in self.guests:
            self.assertNotIn(self.href(pid), _rows(self.who))

    def test_twelve_names_by_surname_then_and_one_more(self):
        line = _also_here(self.who)
        shown, _sep, more = line.partition('<details')
        order = sorted(range(len(self.guests)), key=lambda n: _GUESTS[n][1])
        hrefs = [self.href(self.guests[n]) for n in order]
        self.assertEqual([h for h in re.findall(r'(p-[0-9a-z]+\.html)', shown)], hrefs[:12])
        self.assertIn('and 1 more', more)
        self.assertIn(hrefs[12], more)
        self.assertIn('<summary', more)

    def test_what_happened_there_keeps_its_line_whoever_it_is_about(self):
        self.assertIn('Funeral of', self.timeline)
        self.assertIn('arrived by train from the east', self.timeline)
        # Its people are still visitors, on the line and not in the chart.
        for n in (1, 2):
            self.assertIn(self.href(self.guests[n]), _also_here(self.who))

    def test_a_visit_leaves_the_timeline_by_its_subtype_or_its_words(self):
        self.assertNotIn('came to the Stowbridge fair', self.timeline)
        self.assertNotIn('visited Stowbridge', self.timeline)

    def test_an_undated_record_of_a_visitor_has_no_line(self):
        self.assertNotIn('won a prize for her quilt', self.timeline)

    def test_a_residents_own_visit_in_his_town_keeps_its_line(self):
        self.assertIn('gave a talk about the old mill', _section(self.place('Millbrook'), 'timeline'))


class MentionedTests(_Shared):

    def test_a_mentioned_person_is_not_listed_on_the_place_they_were_looked_for(self):
        who = _section(self.place('Quillan'), 'who-was-here')
        for pid in (self.ids['man'], self.ids['father']):
            self.assertNotIn(self.href(pid), who)

    def test_a_mentioned_person_is_not_listed_at_a_town_by_that_record(self):
        who = _section(self.place('Millbrook'), 'who-was-here')
        self.assertNotIn(self.href(self.ids['father']), who)

    def test_a_mentioned_person_is_never_with_anyone_on_a_place_timeline(self):
        timeline = _section(self.place('Millbrook'), 'timeline')
        talk = next(li for li in re.findall(r'<li.*?</li>', timeline, re.S)
                    if 'gave a talk about the old mill' in li)
        self.assertNotIn(self.href(self.ids['father']), talk)
        self.assertNotIn('with', re.sub(r'<[^>]+>', '', talk).split('old mill', 1)[1])
        lived = next(li for li in re.findall(r'<li.*?</li>', timeline, re.S)
                     if self.href(self.ids['grandson']) in li and 'living' in li)
        self.assertNotIn(self.href(self.ids['man']), lived)

    def test_a_mentioned_person_is_never_with_anyone_on_a_person_timeline(self):
        frank = _section(self.person(self.ids['grandson']), 'timeline')
        self.assertIn('Living in', frank)
        self.assertNotIn(self.href(self.ids['man']), frank)

    def test_a_record_that_only_mentions_him_is_not_a_line_of_his_life(self):
        # Amos died in 1906; Frank's 1920 record names him only as the
        # grandfather. It is not a line on his timeline, and it is still
        # one of his records.
        page = self.person(self.ids['man'])
        amos = _section(page, 'timeline')
        self.assertFalse([li for li in _lines(amos) if 'Frank Hartley lived' in li or '1920' in li])
        self.assertIn(_id('s', 900), page.split('id="timeline"', 1)[1].split('</section>', 1)[1])


class LivingVisitorTests(unittest.TestCase):
    """A visitor marked living is named on the preview and nowhere on the
    shared site, exactly as a living resident would be."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        tmp = Path(cls._tmp.name)
        cls.ids, cls.shared = _build(tmp, 'living', living_visitors=True, linked=False)
        _ids, cls.preview = _build(tmp, 'living-preview', living_visitors=True, linked=True)

    def test_a_living_visitor_is_withheld_on_the_shared_site(self):
        for name in ('Quillan', 'Millbrook'):
            page = self.shared / 'places' / f'{self.ids["places"][name]}.html'
            text = page.read_text(encoding='utf-8') if page.is_file() else ''
            for pid in self.ids['visitors']:
                self.assertNotIn(pid, text, name)
                self.assertNotIn(self.ids['people'][pid], text, name)

    def test_a_mentioned_person_has_no_line_from_it_on_either_site(self):
        for out in (self.shared, self.preview):
            page = (out / 'persons' / f'{self.ids["man"]}.html').read_text(encoding='utf-8')
            amos = _section(page, 'timeline')
            self.assertFalse([li for li in _lines(amos) if 'Frank Hartley lived' in li], out.name)
            # Nor any line with no words, only a place ("in Quillan").
            for li in _lines(amos):
                what = re.sub(r'<[^>]+>', '', li.split('class="tl-what">', 1)[-1]).strip()
                self.assertNotRegex(what, r'^(?:in|at) ', out.name)

    def test_a_visit_the_preview_shows_unaccepted_keeps_its_line(self):
        # "Also here" names only people of accepted records, so a visit the
        # owner has looked at and not yet accepted stays a timeline line in
        # the preview rather than vanishing from the page.
        lid = self.ids['places']['Pellham']
        preview = (self.preview / 'places' / f'{lid}.html').read_text(encoding='utf-8')
        nell = self.ids['parked']['pid']
        self.assertNotIn(nell, _also_here(_section(preview, 'who-was-here')))
        self.assertIn('harvest dance', _section(preview, 'timeline'))
        shared = (self.shared / 'places' / f'{lid}.html').read_text(encoding='utf-8')
        self.assertNotIn('harvest dance', shared)
        self.assertNotIn(nell, shared)

    def test_a_visit_the_shared_site_shows_unworded_keeps_its_line(self):
        lid = self.ids['places']['Pellham']
        shared = (self.shared / 'places' / f'{lid}.html').read_text(encoding='utf-8')
        frank = self.ids['grandson']
        self.assertNotIn(frank, _also_here(_section(shared, 'who-was-here')))
        self.assertIn(f'{frank}.html', _section(shared, 'timeline'))
        self.assertNotIn('granddaughter', shared)

    def test_the_preview_names_the_living_visitors_on_the_also_here_line(self):
        page = (self.preview / 'places' / f'{self.ids["places"]["Quillan"]}.html').read_text(encoding='utf-8')
        line = _also_here(_section(page, 'who-was-here'))
        for pid in self.ids['visitors']:
            self.assertIn(pid, line)


if __name__ == '__main__':
    unittest.main()
