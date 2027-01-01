"""
test_site_rings_calendar.py - the optional `fha site` calendar panel (TOOLING
§12), "This week in the family" on the home page (`site: calendar: true`),
and the old `site: completeness_rings` switch, which no longer puts a ring on
the shared site (the workbench's ring is in test_workbench_rings_calendar.py). The calendar lists `_lib.family_calendar_events`
(TOOLING §7b) after the site's own privacy rules (SPEC §19, §21) have dropped
every event that names a withheld person or rests on a withheld claim or
source. Expected answers come from those rules, not from the code's output.

Builds a synthetic .cache/index.sqlite from index.py's DDL, the way
tests/test_site.py does, so no full archive is needed. Temp fixtures only.
"""

import importlib.util
import json
import os
import re
import sqlite3
import sys
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

from index import _DDL as INDEX_DDL
from _lib import (
    COMPLETENESS_CHECKS, completeness_ring_svg, index_manifest_path,
    record_path_manifest, write_path_manifest,
)

# site.py's stem collides with the stdlib `site` module, so it is loaded by
# path under a private name (as tests/test_site.py and fha.py do).
_spec = importlib.util.spec_from_file_location('fha_site_rings', ROOT / 'tools' / 'site.py')
site = importlib.util.module_from_spec(_spec)
sys.modules['fha_site_rings'] = site
_spec.loader.exec_module(site)

ME = 'p-aaaaaaaaaa'       # deceased, curated: the person whose ring is tested
DAD = 'p-bbbbbbbbbb'      # deceased, curated
LIVE = 'p-cccccccccc'     # living
UNK = 'p-dddddddddd'      # living: unknown
QUIET = 'p-eeeeeeeeee'    # deceased, restricted: by-request
OTHER = 'p-ffffffffff'    # deceased, curated
CONTROL = 'p-9999999999'  # deceased: dies on 3 March in the tests that leave an event off

POLAND = 'l-aaaaaaaaaa'

BOTH_ON = 'site:\n  completeness_rings: true\n  calendar: true\n'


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

    def tearDown(self) -> None:
        self.conn.close()
        self._tmp.cleanup()

    # - seeding -

    def config(self, text: str) -> None:
        (self.root / 'fha.yaml').write_text('roots: {}\n' + text, encoding='utf-8')

    def person(self, pid, name, *, living='false', tier='curated', extra=''):
        rel = f'people/{name.split()[-1].lower()}_{pid}.md'
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f'---\nid: {pid}\nname: {name}\n{extra}---\n# {name}\n',
                        encoding='utf-8')
        self.conn.execute(
            'INSERT INTO persons(id, name, surname, sex, living, tier, status, path) '
            'VALUES (?,?,?,?,?,?,?,?)',
            (pid, name, name.split()[-1], 'F', living, tier, 'active', rel))

    def source(self, sid, title, *, source_type='vital-record', restricted=0,
               restricted_claims=()):
        """A source record. `restricted_claims` lists claim ids the file's own
        `## Claims` block marks `restricted: true` - the claim-level marker
        the index does not carry, which the site reads from the file."""
        rel = f'sources/{source_type}/src_{sid}.md'
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = ['---', f'id: {sid}', f'title: {title}', f'source_type: {source_type}',
                 'citation: "A citation."', '---', '', '## Claims', '```yaml']
        for cid in restricted_claims:
            lines += [f'- id: {cid}', '  type: birth', '  value: "private"',
                      '  status: accepted', '  restricted: true']
        lines.append('```')
        path.write_text('\n'.join(lines) + '\n', encoding='utf-8')
        self.conn.execute(
            'INSERT INTO sources(id, title, source_type, restricted, status, path) '
            'VALUES (?,?,?,?,?,?)', (sid, title, source_type, restricted, 'active', rel))

    def claim(self, cid, sid, ctype, date, persons, *, status='accepted', roles=None,
              place_id=None, place_text=None, negated=0):
        lo = hi = None
        if date:
            lo = (date + '-01-01')[:10] if len(date) == 4 else (date + '-01')[:10]
            hi = lo
        self.conn.execute(
            'INSERT INTO claims(id, source_id, type, value, status, date_edtf, date_min, '
            'date_max, place_id, place_text, negated) VALUES (?,?,?,?,?,?,?,?,?,?,?)',
            (cid, sid, ctype, f'{ctype} record', status, date, lo, hi, place_id, place_text,
             negated))
        for pos, pid in enumerate(persons):
            self.conn.execute(
                'INSERT INTO claim_persons(claim_id, person_id, position, role) '
                'VALUES (?,?,?,?)', (cid, pid, pos, (roles or {}).get(pid)))

    def place(self, lid, name, hierarchy):
        self.conn.execute('INSERT INTO places(id, name, hierarchy) VALUES (?,?,?)',
                          (lid, name, hierarchy))

    def build(self, *, linked=False, today='2026-06-15'):
        self.conn.commit()
        future = time.time() + 5
        os.utime(self.root / '.cache' / 'index.sqlite', (future, future))
        write_path_manifest(index_manifest_path(self.root), record_path_manifest(self.root))
        with unittest.mock.patch.object(site, '_today', return_value=today):
            return site.run_site(self.root, self.out, linked=linked)

    def page(self, rel):
        return (self.out / rel).read_text(encoding='utf-8')


class RingTests(_Base):
    def seed_me(self):
        """A deceased curated person whose five checks come out in four
        different states, by TOOLING §7a's rules:
          birth       met     - an own birth claim on a vital-record source
          census      na      - her records place her only in Poland, a
                                country with no census table
          parents     partial - one birth parent named by a sourced claim
          marriage    missing - died at 50, no partner on file
          end-of-life met     - an own death claim"""
        self.place(POLAND, 'Suwalki', 'Suwalki, Poland')
        self.person(ME, 'Ada Example')
        self.person(DAD, 'Bert Example')
        self.source('s-1111111111', 'Birth register')
        self.claim('c-1111111111', 's-1111111111', 'birth', '1850-03-14', [ME],
                   place_id=POLAND)
        self.source('s-2222222222', 'Death register')
        self.claim('c-2222222222', 's-2222222222', 'death', '1900-06-02', [ME],
                   place_id=POLAND)
        self.source('s-3333333333', 'Parish letter', source_type='letter')
        self.claim('c-3333333333', 's-3333333333', 'relationship', None, [DAD, ME],
                   roles={DAD: 'parent', ME: 'child'})

    def test_off_by_default(self):
        self.seed_me()
        self.build()
        self.assertNotIn('completeness-ring', self.page(f'persons/{ME}.html'))


    def test_no_ring_for_a_living_person_in_any_build(self):
        self.person(LIVE, 'Cleo Example', living='true')
        self.source('s-1111111111', 'Birth register')
        self.claim('c-1111111111', 's-1111111111', 'birth', '1990-03-14', [LIVE])
        self.config(BOTH_ON)
        self.build(linked=True)      # the linked preview gives her a page
        html = self.page(f'persons/{LIVE}.html')
        self.assertNotIn('completeness-ring', html)
        self.assertNotIn('How well documented', html)

    def test_no_ring_for_a_person_of_unknown_living_status(self):
        self.person(UNK, 'Dora Example', living='unknown')
        self.config(BOTH_ON)
        self.build(linked=True)
        self.assertNotIn('completeness-ring', self.page(f'persons/{UNK}.html'))


    def ring_section(self):
        html = self.page(f'persons/{ME}.html')
        return html.split('<details class="chart completeness"', 1)[1].split('</details>', 1)[0]


    def ring_state(self, check):
        m = re.search(r'<g class="ring-(\w+)" data-check="' + check + '"',
                      self.page(f'persons/{ME}.html'))
        return m.group(1) if m else None


    def test_an_unreadable_setting_leaves_the_ring_off_with_a_warning(self):
        self.seed_me()
        self.config('site:\n  completeness_rings: maybe\n')
        res = self.build()
        self.assertNotIn('completeness-ring', self.page(f'persons/{ME}.html'))
        self.assertTrue(any('site.completeness_rings' in m for m in res['messages']),
                        res['messages'])


class RingSvgTests(unittest.TestCase):
    """`_lib.completeness_ring_svg`, the pure renderer the workbench reuses."""

    def result(self, *states):
        checks = [{'check': k, 'state': s, 'detail': f'{k} detail <x>'}
                  for k, s in zip(COMPLETENESS_CHECKS, states)]
        applicable = [c for c in checks if c['state'] != 'na']
        return {'checks': checks, 'applicable': len(applicable),
                'met': sum(1 for c in applicable if c['state'] == 'met')}

    def test_public_titles_use_the_plain_phrase_not_the_detail(self):
        r = self.result('met', 'missing', 'na', 'na', 'na')
        r['checks'][1]['countries'] = []
        svg = completeness_ring_svg(r, public=True)
        self.assertIn('<title>Censuses: not found yet - census country not known</title>', svg)
        self.assertIn('<title>Birth record: found</title>', svg)
        self.assertNotIn('detail', svg)

    def test_one_segment_per_check_with_escaped_titles_and_no_ids(self):
        svg = completeness_ring_svg(self.result('met', 'partial', 'missing', 'na', 'met'))
        self.assertEqual(svg.count('<g class="ring-'), 5)
        self.assertIn('Birth record: found - birth detail &lt;x&gt;', svg)
        self.assertIn('aria-label="How well documented: 2 of 4 checks found"', svg)
        self.assertNotIn(' id=', svg)          # safe to repeat on one page
        self.assertNotIn('<script', svg)

    def test_the_same_result_draws_the_same_markup(self):
        r = self.result('met', 'met', 'missing', 'partial', 'na')
        self.assertEqual(completeness_ring_svg(r, size=30), completeness_ring_svg(r, size=30))
        self.assertIn('width="30"', completeness_ring_svg(r, size=30))


class CalendarTests(_Base):
    def calendar_panel(self):
        """The home page's calendar section only: the linked preview lists
        living people elsewhere on the page, by design."""
        html = self.page('index.html')
        return html.split('id="this-month"', 1)[1].split('</section>', 1)[0]

    def test_off_by_default(self):
        self.person(ME, 'Ada Example')
        self.source('s-1111111111', 'Birth register')
        self.claim('c-1111111111', 's-1111111111', 'birth', '1850-06-14', [ME])
        self.build()
        self.assertNotIn('This week in the family', self.page('index.html'))

    def data_file(self) -> Path:
        return self.out / 'data' / 'calendar-data.js'

    def calendar_data(self) -> dict:
        """The year's dated events, from the data file the home page loads."""
        self.assertTrue(self.data_file().exists(), 'no calendar data file was written')
        text = self.data_file().read_text(encoding='utf-8')
        self.assertTrue(text.startswith('window.FHA_CALENDAR = '), text[:40])
        return json.loads(text[len('window.FHA_CALENDAR = '):].rstrip().rstrip(';'))

    def assertNoDate(self, md: str) -> None:
        """No event on `md` is in the data file (`control()` makes sure there is one)."""
        days = [e[0] for e in self.calendar_data()['events']]
        self.assertIn('03-03', days, 'the control event is missing, so this proves nothing')
        self.assertNotIn(md, days)

    def control(self) -> None:
        """One open, dated event, so a test that expects another one left
        off sees the data and not just a build with none."""
        self.person(CONTROL, 'Cora Hartley')
        self.source('s-9999999999', 'Death register')
        self.claim('c-9999999999', 's-9999999999', 'death', '1900-03-03', [CONTROL])

    def seed_year(self):
        """Three dated events and one known only to its month."""
        self.person(ME, 'Ada Example')
        self.person(DAD, 'Bert Example')
        self.person(OTHER, 'Fern Example')
        self.source('s-1111111111', 'Birth register')
        self.claim('c-1111111111', 's-1111111111', 'birth', '1850-06-14', [ME])
        self.claim('c-2222222222', 's-1111111111', 'death', '1900-06-17', [DAD])
        self.claim('c-3333333333', 's-1111111111', 'death', '1910-12-31', [OTHER])
        self.claim('c-4444444444', 's-1111111111', 'birth', '1860-07', [OTHER])

    def test_the_home_page_does_not_carry_twelve_months_or_any_event_data(self):
        self.seed_year()
        self.config(BOTH_ON)
        self.build()
        html = self.page('index.html')
        for gone in ('cal-month-', 'cal-current', 'All months', 'Nothing on file for',
                     'new Date().getMonth()', 'class="cal-all"', 'fha-calendar-data',
                     'application/json" id="fha-calendar', '14 June', '<noscript'):
            self.assertNotIn(gone, html)
        self.assertIn('This week in the family', html)
        self.assertIn('id="this-month"', html)
        self.assertIn('section-this-month family-calendar', html)

    def test_the_page_loads_the_data_before_the_script_that_reads_it(self):
        self.seed_year()
        self.config(BOTH_ON)
        self.build()
        html = self.page('index.html')
        data = html.index('<script type="fha/lazy" data-src="data/calendar-data.js">')
        home = html.index('<script type="fha/lazy" data-src="vendor/fha-home.js"')
        self.assertLess(data, home)

    def test_the_data_is_one_short_record_per_dated_event_and_no_more(self):
        self.seed_year()
        self.config(BOTH_ON)
        self.build()
        data = self.calendar_data()
        by_day = {e[0]: e for e in data['events']}
        # The month-only birth cannot sit in a week, so it is not carried.
        self.assertEqual(sorted(by_day), ['06-14', '06-17', '12-31'])
        md, kind, year, who = by_day['06-14']
        self.assertEqual((kind, year), ('birth', 1850))
        self.assertEqual(data['people'][who[0]], ['Ada Example', f'persons/{ME}.html'])
        # No repeated markup in the data: names and addresses, nothing else.
        text = self.data_file().read_text(encoding='utf-8')
        self.assertNotIn('<a', text)
        self.assertNotIn('u003c', text)
        self.assertNotIn('14 June', text)
        # Bounded: about 45 bytes an event and 70 a person.
        self.assertLess(len(text), 900 + 60 * len(data['events']) + 70 * len(data['people']))

    def test_the_data_is_bounded_by_the_events_not_the_months(self):
        self.person(ME, 'Ada Example')
        self.source('s-1111111111', 'Birth register')
        for n in range(1, 61):
            self.claim(f'c-{n:010d}', 's-1111111111', 'birth', f'18{n:02d}-03-{n % 28 + 1:02d}', [ME])
        self.config(BOTH_ON)
        self.build()
        self.assertEqual(len(self.calendar_data()['events']), 60)
        # One person, sixty events: the name and address are written once.
        self.assertEqual(len(self.calendar_data()['people']), 1)
        self.assertLess(len(self.data_file().read_text(encoding='utf-8')), 900 + 45 * 60)
        self.assertLess(len(self.calendar_panel()), 900)

    def test_the_linked_preview_writes_its_own_file_and_a_living_date_is_in_neither(self):
        self.person(ME, 'Ada Example')
        self.person(LIVE, 'Cleo Example', living='true')
        self.source('s-1111111111', 'Birth register')
        self.claim('c-1111111111', 's-1111111111', 'death', '1900-06-02', [ME])
        self.claim('c-2222222222', 's-1111111111', 'birth', '1990-06-14', [LIVE])
        self.config(BOTH_ON)
        for linked in (False, True):
            self.build(linked=linked)
            self.assertEqual([e[0] for e in self.calendar_data()['events']], ['06-02'])
            self.assertNotIn('Cleo', self.data_file().read_text(encoding='utf-8'))

    def test_turned_off_or_with_no_dated_event_no_file_and_no_script_tags_are_written(self):
        self.person(ME, 'Ada Example')
        self.source('s-1111111111', 'Birth register')
        self.claim('c-1111111111', 's-1111111111', 'birth', '1850-06', [ME])   # month only
        self.config(BOTH_ON)
        self.build()
        self.assertFalse(self.data_file().exists())
        html = self.page('index.html')
        self.assertNotIn('calendar-data.js', html)
        self.assertNotIn('.family-calendar', html)
        self.assertNotIn('cal-week', html)
        self.claim('c-2222222222', 's-1111111111', 'birth', '1850-06-14', [ME])
        self.build()
        self.assertTrue(self.data_file().exists())
        self.config('')
        self.build()
        self.assertFalse(self.data_file().exists(), 'a file from the calendar being on was left behind')
        self.assertNotIn('calendar-data.js', self.page('index.html'))

    def test_no_one_is_marked_or_ranked_by_kinship_to_the_root_person(self):
        self.seed_year()
        self.claim('c-5555555555', 's-1111111111', 'relationship', None, [DAD, ME],
                   roles={DAD: 'parent', ME: 'child'})
        for pid, rel, other in ((ME, 'parent', DAD), (DAD, 'child', ME)):
            self.conn.execute('INSERT INTO relationships(person_id, rel, other_id, claim_id) '
                              'VALUES (?,?,?,?)', (pid, rel, other, 'c-5555555555'))
        self.config(f'root_person: {ME}\n' + BOTH_ON)
        self.build()
        data = self.calendar_data()
        self.assertTrue(all(len(p) == 2 for p in data['people']), data['people'])
        first = self.data_file().read_text(encoding='utf-8')
        self.config(f'root_person: {DAD}\n' + BOTH_ON)
        self.build()
        self.assertEqual(self.data_file().read_text(encoding='utf-8'), first)

    def test_the_panel_links_the_whole_calendar_and_names_no_date_without_script(self):
        self.seed_year()
        self.config(BOTH_ON)
        self.build()
        panel = self.calendar_panel()
        self.assertIn('<a href="calendar.html" data-cal-link>Explore the family calendar</a>', panel)
        self.assertTrue((self.out / 'calendar.html').exists())
        # A static page cannot know today: nothing in it reads as a date,
        # and nothing in it says what a missing script would have shown.
        self.assertNotRegex(panel, '[0-9]{4}')
        self.assertNotIn('noscript', panel)
        self.assertNotIn('data-cal-noscript', self.page('index.html'))
        self.assertIn('fha-home.js', self.page('index.html'))

    def test_an_old_bookmark_into_the_year_still_finds_its_month(self):
        self.seed_year()
        self.config(BOTH_ON)
        self.build()
        page = self.page('calendar.html')
        for month in range(1, 13):
            self.assertIn(f'<li id="m-{month}"><a href="calendar/{month:02d}.html">', page)

    def test_with_no_dated_event_the_panel_is_the_link_alone(self):
        self.person(ME, 'Ada Example')
        self.source('s-1111111111', 'Birth register')
        self.claim('c-1111111111', 's-1111111111', 'birth', '1850-06', [ME])
        self.config(BOTH_ON)
        self.build()
        panel = self.calendar_panel()
        self.assertFalse(self.data_file().exists())
        self.assertIn('Explore the family calendar', panel)
        self.assertNotIn('cal-week', panel)

    def test_a_life_mark_is_named_for_each_kind_in_the_data(self):
        self.seed_year()
        self.config(BOTH_ON)
        self.build()
        marks = self.calendar_data()['marks']
        self.assertEqual(sorted(marks), ['baptism', 'birth', 'burial', 'death',
                                         'immigration', 'marriage'])

    def test_an_unreviewed_event_is_left_off(self):
        self.person(ME, 'Ada Example')
        self.source('s-1111111111', 'Birth register')
        self.claim('c-1111111111', 's-1111111111', 'birth', '1850-06-14', [ME],
                   status='suggested')
        self.control()
        self.config(BOTH_ON)
        self.build()
        self.assertNoDate('06-14')

    def test_a_living_persons_event_is_left_off_in_every_build(self):
        self.person(ME, 'Ada Example')
        self.person(LIVE, 'Cleo Example', living='true')
        self.person(UNK, 'Dora Example', living='unknown')
        self.source('s-1111111111', 'Birth register')
        self.claim('c-0000000000', 's-1111111111', 'death', '1900-06-02', [ME])
        self.claim('c-1111111111', 's-1111111111', 'birth', '1990-06-14', [LIVE])
        self.claim('c-2222222222', 's-1111111111', 'birth', '1991-06-20', [UNK])
        self.config(BOTH_ON)
        for linked in (False, True):
            self.build(linked=linked)
            text = self.data_file().read_text(encoding='utf-8')
            self.assertEqual([e[0] for e in self.calendar_data()['events']], ['06-02'])
            for gone in ('1990', '1991', 'Cleo Example', 'Dora Example'):
                self.assertNotIn(gone, text)
                self.assertNotIn(gone, self.calendar_panel())

    def test_an_event_whose_record_also_names_a_living_person_is_kept(self):
        # Her son's birth record names her as the mother; the son is dead,
        # and the record is about him (SPEC §21), so his birthday shows and
        # she is not named, as on his timeline.
        self.person(ME, 'Ada Example')
        self.person(LIVE, 'Cleo Example', living='true')
        self.source('s-1111111111', 'Birth register')
        self.claim('c-1111111111', 's-1111111111', 'birth', '1950-06-14', [ME, LIVE],
                   roles={ME: 'child', LIVE: 'parent'})
        self.config(BOTH_ON)
        self.build()
        self.assertEqual([e[:3] for e in self.calendar_data()['events']],
                         [['06-14', 'birth', 1950]])
        self.assertNotIn('Cleo Example', self.page('index.html'))

    def test_an_event_whose_record_names_a_by_request_person_is_left_off(self):
        # A by-request person is honored by every export path (SPEC §19):
        # named only as the informant, she still keeps the record home.
        self.person(ME, 'Ada Example')
        self.person(QUIET, 'Edna Example', extra='restricted: by-request\n')
        self.source('s-1111111111', 'Death register')
        self.claim('c-1111111111', 's-1111111111', 'death', '1930-06-14', [ME, QUIET],
                   roles={ME: 'deceased', QUIET: 'informant'})
        self.control()
        self.config(BOTH_ON)
        self.build()
        self.assertNoDate('06-14')

    def test_a_restricted_claims_event_is_left_off(self):
        self.person(ME, 'Ada Example')
        self.source('s-1111111111', 'Birth register', restricted_claims=('c-1111111111',))
        self.claim('c-1111111111', 's-1111111111', 'birth', '1850-06-14', [ME])
        self.control()
        self.config(BOTH_ON)
        self.build()
        self.assertNoDate('06-14')

    def test_a_restricted_sources_event_is_left_off(self):
        self.person(ME, 'Ada Example')
        self.source('s-1111111111', 'Adoption file', restricted=1)
        self.claim('c-1111111111', 's-1111111111', 'birth', '1850-06-14', [ME])
        self.control()
        self.config(BOTH_ON)
        self.build()
        self.assertNoDate('06-14')

    def test_one_private_copy_of_an_event_keeps_the_whole_event_off(self):
        # The same birth from an open register and a restricted file: a
        # second, open copy does not make the private one public.
        self.person(ME, 'Ada Example')
        self.source('s-1111111111', 'Birth register')
        self.claim('c-1111111111', 's-1111111111', 'birth', '1850-06-14', [ME])
        self.source('s-2222222222', 'Adoption file', restricted=1)
        self.claim('c-2222222222', 's-2222222222', 'birth', '1850-06-14', [ME])
        self.control()
        self.config(BOTH_ON)
        self.build()
        self.assertNoDate('06-14')

    def test_a_by_request_persons_event_is_left_off(self):
        self.person(QUIET, 'Edna Example', extra='restricted: by-request\n')
        self.source('s-1111111111', 'Death register')
        self.claim('c-1111111111', 's-1111111111', 'death', '1930-06-14', [QUIET])
        self.control()
        self.config(BOTH_ON)
        self.build()
        self.assertNoDate('06-14')
        self.assertNotIn('Edna Example', self.page('index.html'))

    def test_a_stub_is_linked_like_anyone(self):
        self.person(ME, 'Ada Example')
        self.person(OTHER, 'Fern Example', tier='stub')
        self.source('s-1111111111', 'Marriage register')
        self.claim('c-1111111111', 's-1111111111', 'marriage', '1875-06-01', [ME, OTHER])
        self.config(BOTH_ON)
        self.build()
        data = self.calendar_data()
        self.assertEqual(sorted(p[:2] for p in data['people']),
                         [['Ada Example', f'persons/{ME}.html'],
                          ['Fern Example', f'persons/{OTHER}.html']])
        self.assertEqual(len(data['events'][0][3]), 2)


if __name__ == '__main__':
    unittest.main()
