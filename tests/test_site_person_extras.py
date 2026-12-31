"""
test_site_person_extras.py: the person page's optional map and roles panel,
its Stories split and its "Elsewhere" links (#606; SPEC §9 `page_sections:`,
SPEC A.7 `external_ids:`).

What a relative sees: on the page of a person the owner turned them on for
(`page_sections: map, roles`), a panel beside Key facts saying what the
person did (Occupation, 1880. Bookkeeper, ...) and, under the timeline, a
short map of the places in the life with the pins numbered in order. Each
shows only when it has something in it. The Stories section labels "Written
stories" and "Newspaper stories" only when the person has both. Under Key
facts, links to the person's own page on WikiTree, FamilySearch, Find a
Grave and Ancestry, when the record holds the ids.

What must never reach the shared copy: a role from a restricted claim, a
private record or a suggested claim; a map pin or name for a private place
(it reads as the public town above it); a broken Ancestry link.

Built from a synthetic .cache/index.sqlite, as tests/test_site.py does.
Run: py -3.14 -m pytest tests/test_site_person_extras.py -q
"""

from __future__ import annotations

import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import _lib  # noqa: E402
import lint  # noqa: E402
import test_site as base  # noqa: E402  (its fixture helpers)

THOMAS = 'p-aaaaaaaaaa'
SON = 'p-bbbbbbbbbb'
FAIRVIEW = 'l-aaaaaaaaaa'
EASTON = 'l-bbbbbbbbbb'
HOUSE = 'l-cccccccccc'          # a private address inside Fairview
REG = 's-1111111111'
LODGE = 's-2222222222'
SEALED = 's-3333333333'          # restricted source


def _map_json(page: str) -> dict | None:
    m = re.search(r'<script type="application/json" id="fha-person-map-data">(.*?)</script>',
                  page, re.S)
    return json.loads(m.group(1)) if m else None


def _roles_panel(page: str) -> str:
    m = re.search(r'<section id="roles".*?</section>', page, re.S)
    return m.group(0) if m else ''


class PageSectionsReaderTests(unittest.TestCase):
    def test_a_line_and_a_list_read_alike(self):
        self.assertEqual(_lib.read_page_sections('map, roles'), (['map', 'roles'], [], False))
        self.assertEqual(_lib.read_page_sections(['Roles', ' map ']), (['map', 'roles'], [], False))
        self.assertEqual(_lib.read_page_sections('roles'), (['roles'], [], False))

    def test_nothing_is_on_without_the_line(self):
        self.assertEqual(_lib.read_page_sections(None), ([], [], False))
        self.assertEqual(_lib.read_page_sections(''), ([], [], False))

    def test_unknown_words_are_kept_apart(self):
        self.assertEqual(_lib.read_page_sections('maps, roles, timeline'),
                         (['roles'], ['maps', 'timeline'], False))

    def test_a_mapping_or_number_is_malformed(self):
        self.assertEqual(_lib.read_page_sections({'map': True}), ([], [], True))
        self.assertEqual(_lib.read_page_sections(3), ([], [], True))


class ElsewhereLinkTests(unittest.TestCase):
    def test_each_site(self):
        links = _lib.external_profile_links({
            'wikitree': 'Hartley-6084', 'familysearch': 'kwcd-4pq',
            'findagrave': 900000001, 'ancestry': '382013742308/192837465'})
        self.assertEqual([(l['label'], l['url']) for l in links], [
            ('WikiTree', 'https://www.wikitree.com/wiki/Hartley-6084'),
            ('FamilySearch', 'https://www.familysearch.org/tree/person/details/KWCD-4PQ'),
            ('Find a Grave', 'https://www.findagrave.com/memorial/900000001'),
            ('Ancestry', 'https://www.ancestry.com/family-tree/person/tree/382013742308'
                         '/person/192837465/facts'),
        ])

    def test_a_bare_number_takes_its_tree_from_a_captured_page_first(self):
        # Capture used to keep only the person number, often from a cousin's
        # tree. The address it was captured from still names that tree, so
        # it wins over the owner's own `site: ancestry_tree`.
        links = _lib.external_profile_links({'ancestry': '43210'}, '55555',
                                            known_trees={'43210': '98765'})
        self.assertIn('/tree/98765/person/43210/', links[0]['url'])
        self.assertEqual(_lib.ancestry_trees_in_text(
            'url: https://www.ancestry.com/family-tree/person/tree/98765/person/43210/facts\n'),
            {'43210': '98765'})

    def test_a_bare_ancestry_number_needs_the_tree_setting(self):
        self.assertEqual(_lib.external_profile_links({'ancestry': '192837465'}), [])
        links = _lib.external_profile_links({'ancestry': '192837465'}, '55555')
        self.assertEqual(links[0]['url'], 'https://www.ancestry.com/family-tree/person/tree/55555'
                                          '/person/192837465/facts')
        # The tree written on the id wins over the setting.
        links = _lib.external_profile_links({'ancestry': '111/192837465'}, '55555')
        self.assertIn('/tree/111/person/192837465/', links[0]['url'])

    def test_an_id_of_the_wrong_shape_makes_no_link(self):
        self.assertEqual(_lib.external_profile_links({
            'wikitree': 'https://www.wikitree.com/wiki/Hartley-6084',
            'ancestry': 'Hartley', 'findagrave': 'abc', 'geni': '6000'}, '55555'), [])

    def test_one_page_whatever_the_capitals_and_spaces(self):
        # The same page typed two ways must not look like two pages to him.
        self.assertTrue(_lib.same_external_id('custom', 'AbC123', 'abc123'))
        self.assertTrue(_lib.same_external_id('wikitree', 'Hartley-1', 'hartley-1'))
        self.assertTrue(_lib.same_external_id('familysearch', 'kwcd-4pq', 'KWCD-4PQ'))
        self.assertTrue(_lib.same_external_id('custom', ' AbC123 ', 'AbC123'))

    def test_one_ancestry_person_written_two_ways_is_one_profile(self):
        self.assertTrue(_lib.same_external_id('ancestry', '192837465', '111/192837465'))
        self.assertFalse(_lib.same_external_id('ancestry', '111/192837465', '222/192837465'))
        self.assertFalse(_lib.same_external_id('wikitree', 'Hartley-1', 'Hartley-2'))


class PageSectionsLintTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / 'archive'
        (self.root / 'people' / 'connections').mkdir(parents=True)
        (self.root / 'fha.yaml').write_text('archive_name: Test\n', encoding='utf-8')

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _codes(self, line: str) -> list:
        (self.root / 'people' / 'connections' / f'hartley__thomas_{THOMAS}.md').write_text(
            f'---\nid: {THOMAS}\naliases: [{THOMAS}, Thomas Hartley]\nname: Thomas Hartley\n'
            f'living: false\n{line}tier: curated\n---\n\n# Thomas Hartley\n', encoding='utf-8')
        findings, _registry = lint._run_lint_core(self.root, _lib.load_fha_yaml(self.root))
        return [f for f in findings if f.code == 'W203']

    def test_known_sections_are_quiet(self):
        self.assertEqual(self._codes('page_sections: map, roles\n'), [])
        self.assertEqual(self._codes('page_sections: [roles]\n'), [])
        self.assertEqual(self._codes(''), [])

    def test_a_misspelt_section_is_named(self):
        found = self._codes('page_sections: maps, roles\n')
        self.assertEqual(len(found), 1)
        self.assertIn("'maps'", found[0].message)
        self.assertIn('map, roles', found[0].message)

    def test_a_mapping_is_named(self):
        found = self._codes('page_sections:\n  map: true\n')
        self.assertEqual(len(found), 1)
        self.assertIn('page_sections: map, roles', found[0].message)


class _Person(base._Base):
    """Thomas, who died, with his records; his son on one of them."""

    def setUp(self) -> None:
        super().setUp()
        (self.archive_root / 'fha.yaml').write_text('roots: {}\nsite: {}\n', encoding='utf-8')
        self.conn.execute('INSERT INTO places(id, name, hierarchy, lat, lon) VALUES (?,?,?,?,?)',
                          (FAIRVIEW, 'Fairview', 'Fairview, Kansas, USA', 39.8, -95.6))
        self.conn.execute('INSERT INTO places(id, name, hierarchy, lat, lon) VALUES (?,?,?,?,?)',
                          (EASTON, 'Easton', 'Easton, New York, USA', 43.0, -73.5))
        self.conn.execute(
            'INSERT INTO places(id, name, within, lat, lon, restricted) VALUES (?,?,?,?,?,?)',
            (HOUSE, '9 Hidden Lane', FAIRVIEW, 39.81, -95.61, 'true'))
        self._seed_source(REG, 'Town register', people=(THOMAS,))
        self._seed_source(LODGE, 'Lodge roster', source_type='other', people=(THOMAS,))
        self._seed_source(SEALED, 'Sealed papers', source_type='other', restricted=1,
                          people=(THOMAS,))

    def thomas(self, sections: str | None = None, extra: str = '') -> None:
        line = f'page_sections: {sections}\n' if sections is not None else ''
        self._seed_person(THOMAS, 'Thomas Hartley', surname='Hartley',
                          frontmatter_extra=f'living: false\n{line}{extra}'.rstrip('\n'))

    def at(self, cid, sid, ctype, value, date, place, **kw):
        self._seed_claim(cid, sid, ctype, value, persons=(THOMAS,), date_edtf=date, **kw)
        self.conn.execute('UPDATE claims SET place_id = ?, date_max = ? WHERE id = ?',
                          (place, f'{date[-4:]}-12-31', cid))

    def page(self) -> str:
        return self._read(f'persons/{THOMAS}.html')


class RolesPanelTests(_Person):
    def seed_roles(self) -> None:
        self._seed_claim('c-1000000001', REG, 'occupation', 'bookkeeper, Plains Junction Railroad',
                         persons=(THOMAS,), date_edtf='1874')
        self._seed_claim('c-1000000002', REG, 'occupation', 'Bookkeeper, Plains Junction Railroad',
                         persons=(THOMAS,), date_edtf='1880')
        self._seed_claim('c-1000000003', LODGE, 'relationship', 'Member, Fairview Lodge No. 12',
                         persons=(THOMAS,), date_edtf='1882', subtype='member-of',
                         roles={THOMAS: 'member'})
        self.conn.execute("UPDATE claims SET value_org = 'Fairview Lodge No. 12' "
                          "WHERE id = 'c-1000000003'")
        self._seed_claim('c-1000000004', REG, 'military', 'Private, Co. K, 2nd Kansas Infantry',
                         persons=(THOMAS,), date_edtf='1861/1864')
        self._seed_claim('c-1000000005', REG, 'education', 'Fairview Academy',
                         persons=(THOMAS,), date_edtf='1855')

    def test_the_panel_lists_each_kind_in_life_order(self):
        self.thomas('map, roles')
        self.seed_roles()
        self._run()
        panel = _roles_panel(self.page())
        kinds = re.findall(r"<span class=\"role-kind\">(?:<svg.*?</svg>|<img[^>]*>)?([^<]+)</span>",
                           panel, re.S)
        self.assertEqual(kinds, ['Education', 'Military', 'Occupation', 'Membership'])
        # Two records of one job are one row, from the first year to the last.
        self.assertIn('1874 to 1880', panel)
        self.assertEqual(panel.count('Plains Junction Railroad'), 1)
        # The lodge reads as the organization, its value_org.
        self.assertIn('<span class="role-detail">Fairview Lodge No. 12</span>', panel)
        self.assertIn('1861 to 1864', panel)
        # Schooling shows its drawn mark, the one its timeline line shows.
        self.assertIn('mark-studied.svg', panel)
        self.assertIn('class="fn-ref"', panel)

    def test_off_without_page_sections(self):
        self.thomas()
        self.seed_roles()
        self._run()
        self.assertNotIn('roles-panel', self.page())

    def test_turned_on_with_no_role_shows_no_panel(self):
        self.thomas('roles')
        self._run()
        self.assertNotIn('roles-panel', self.page())

    def test_a_restricted_claim_or_record_never_makes_a_role(self):
        self.thomas('roles')
        self._seed_claim('c-1000000006', REG, 'occupation', 'smuggler', persons=(THOMAS,),
                         date_edtf='1870')
        self._seed_claim('c-1000000007', SEALED, 'military', 'deserter', persons=(THOMAS,),
                         date_edtf='1863')
        self._seed_claim('c-1000000008', REG, 'occupation', 'clerk', persons=(THOMAS,),
                         date_edtf='1872', status='suggested')
        # The claim marked restricted on its record (SPEC §19).
        rec = self.archive_root / 'sources' / 'census' / f'src_{REG}.md'
        rec.write_text(rec.read_text(encoding='utf-8')
                       + '```yaml\n- id: c-1000000006\n  type: occupation\n  value: smuggler\n'
                         '  status: accepted\n  restricted: true\n```\n', encoding='utf-8')
        self._run()
        page = self.page()
        for hidden in ('smuggler', 'deserter', 'clerk', 'roles-panel'):
            self.assertNotIn(hidden, page)

    def test_a_sons_job_on_his_fathers_record_is_not_the_fathers(self):
        self.thomas('roles')
        self._seed_person(SON, 'Calvin Hartley', surname='Hartley')
        self._seed_claim('c-1000000009', REG, 'occupation', 'telegraph operator',
                         persons=(THOMAS, SON), date_edtf='1890',
                         roles={SON: 'subject', THOMAS: 'parent'})
        self._run()
        self.assertNotIn('telegraph operator', _roles_panel(self.page()))
        self.assertNotIn('roles-panel', self.page())

    def test_a_loose_date_keeps_its_words(self):
        # A role is never given a sharper year than its record: "before
        # 1920" is not 1920, and the 1880s are not 1880.
        self.thomas('roles')
        cases = (('[..1920]', 'farmer', 'before 1920'), ('188X', 'miner', '1880s'),
                 ('1880~', 'teamster', 'about 1880'), ('[1870,1880]', 'cooper', '1870 or 1880'),
                 ('1861/1864', 'clerk', '1861 to 1864'), ('1920/..', 'grocer', 'after 1920'))
        for n, (date, job, _words) in enumerate(cases):
            lo, hi = _lib.edtf_bounds(date)
            self._seed_claim(f'c-30000000{n:02d}', REG, 'occupation', job, persons=(THOMAS,),
                             date_edtf=date, date_min=lo)
            self.conn.execute('UPDATE claims SET date_max = ? WHERE id = ?', (hi, f'c-30000000{n:02d}'))
        self._run()
        panel = _roles_panel(self.page())
        for date, job, words in cases:
            with self.subTest(date):
                self.assertRegex(panel, r'<span class="role-years">' + re.escape(words)
                                 + r'</span>\. <span class="role-detail">' + job + '</span>')

    def _span(self, *dates: str) -> str:
        self.thomas('roles')
        for n, date in enumerate(dates):
            lo, hi = _lib.edtf_bounds(date)
            cid = f'c-32000000{n:02d}'
            self._seed_claim(cid, REG, 'occupation', 'farmer', persons=(THOMAS,),
                             date_edtf=date, date_min=lo)
            self.conn.execute('UPDATE claims SET date_max = ? WHERE id = ?', (hi, cid))
        self._run()
        m = re.search(r'<span class="role-years">([^<]*)</span>', _roles_panel(self.page()))
        return m.group(1) if m else ''

    def test_a_list_date_does_not_hide_the_other_years(self):
        # "1870 or 1880" has no first or last day the index can give, so a
        # dated record beside it sets the row's ends.
        self.assertEqual(self._span('[1870,1880]', '1890'), '1890')

    def test_list_dates_alone_keep_their_words(self):
        self.assertEqual(self._span('[1870,1880]'), '1870 or 1880')

    def test_a_sure_date_wins_over_the_same_date_unconfirmed(self):
        self.assertEqual(self._span('1880', '1880?'), '1880')

    def test_an_open_end_before_keeps_its_words(self):
        self.assertEqual(self._span('1880', '[..1920]'), '1880 to before 1920')

    def test_an_open_end_after_keeps_its_words(self):
        self.assertEqual(self._span('1880', '1920/..'), '1880 to after 1920')

    def test_a_month_inside_its_year_is_that_year(self):
        self.assertEqual(self._span('1880-06', '1880'), '1880')

    def test_two_records_of_one_role_span_their_own_words(self):
        self.thomas('roles')
        for cid, date in (('c-3100000001', '1874'), ('c-3100000002', '1880~')):
            lo, hi = _lib.edtf_bounds(date)
            self._seed_claim(cid, REG, 'occupation', 'bookkeeper', persons=(THOMAS,),
                             date_edtf=date, date_min=lo)
            self.conn.execute('UPDATE claims SET date_max = ? WHERE id = ?', (hi, cid))
        self._run()
        self.assertIn('<span class="role-years">1874 to about 1880</span>',
                      _roles_panel(self.page()))

    def test_an_employee_tie_is_an_occupation(self):
        self.thomas('roles')
        self._seed_claim('c-1000000010', REG, 'relationship', 'Worked for the railroad',
                         persons=(THOMAS,), date_edtf='1870', subtype='employee',
                         roles={THOMAS: 'employee'})
        self.conn.execute("UPDATE claims SET value_org = 'Plains Junction Railroad' "
                          "WHERE id = 'c-1000000010'")
        self._run()
        panel = _roles_panel(self.page())
        # The occupation's mark, the one its timeline line shows.
        self.assertRegex(panel, r'<span class="role-kind"><img class="icon icon-mark" '
                                r'src="[^"]*mark-worked\.svg"[^>]*>Occupation</span>')
        self.assertIn('Plains Junction Railroad', panel)


class RoleDetailTests(unittest.TestCase):
    """A role row says its kind and years itself, so its detail drops a
    leading "Thomas Hartley - occupation:" and keeps a sentence as written."""

    def words(self, value, ctype='occupation'):
        return base.site._role_detail_words(value, ctype, ['Thomas Edward Hartley', 'Thomas Hartley'])

    def test_the_name_and_type_label_come_off(self):
        self.assertEqual(self.words('Thomas Hartley - occupation: bookkeeper, Plains Junction Railroad'),
                         'Bookkeeper, Plains Junction Railroad')
        self.assertEqual(self.words('Thomas Edward Hartley: farmer'), 'Farmer')
        self.assertEqual(self.words('education: BA History', 'education'), 'BA History')

    def test_a_sentence_stays_as_written(self):
        for value in ('Enlisted in Co. K, 2nd Kansas Infantry', 'Thomas Hartley worked for the railroad',
                      'bookkeeper, Plains Junction Railroad'):
            self.assertEqual(self.words(value, 'military'), value)

    def test_the_example_persons_rows(self):
        page = (ROOT / 'example-archive' / 'generated' / 'site' / 'persons'
                / 'p-de957bcda1.html').read_text(encoding='utf-8')
        rows = [re.sub(r'<svg.*?</svg>|<sup.*?</sup>|<[^>]+>', '', li, flags=re.S)
                .replace('&nbsp;', ' ').strip()
                for li in re.findall(r'<li>(.*?)</li>', _roles_panel(page), re.S)]
        self.assertEqual(rows, ['Occupation, June 1880. Bookkeeper, Plains Junction Railroad',
                                'Membership, 1882. Fairview Masonic Lodge No. 12'])


class LifeMapTests(_Person):
    def seed_places(self) -> None:
        self.at('c-2000000001', REG, 'residence', 'Lived in Easton', '1850', EASTON)
        self.at('c-2000000002', REG, 'residence', 'Lived in Fairview', '1880', FAIRVIEW)
        self.at('c-2000000003', REG, 'residence', 'Lived at the house', '1890', HOUSE)

    def test_two_places_make_a_numbered_map(self):
        self.thomas('map')
        self.seed_places()
        self._run()
        page = self.page()
        data = _map_json(page)
        self.assertIsNotNone(data)
        self.assertEqual([p['id'] for p in data['places']], [EASTON, FAIRVIEW])
        self.assertEqual([s['place'] for s in data['stops']], [EASTON, FAIRVIEW])
        self.assertEqual(data['stops'][1]['year_to'], 1890)
        self.assertIn('vendor/fha-map.js', page)
        self.assertIn('<ol class="person-map-stops">', page)
        # Directly under the timeline, before the life story and stories.
        self.assertLess(page.index('id="timeline"'), page.index('id="fha-person-map"'))

    def test_the_map_never_shows_a_private_place(self):
        self.thomas('map')
        self.seed_places()
        self._run()
        page = self.page()
        self.assertNotIn('Hidden Lane', page)
        self.assertNotIn(HOUSE, json.dumps(_map_json(page)))
        # The owner's own preview shows the house as its own pin.
        self._run(linked=True)
        data = _map_json(self.page())
        self.assertIn(HOUSE, [p['id'] for p in data['places']])

    def test_the_map_leaves_a_private_address_out_of_a_places_label(self):
        self.thomas('map')
        self.seed_places()
        self.conn.execute('INSERT INTO places(id, name, hierarchy, lat, lon, restricted) VALUES (?,?,?,?,?,?)',
                          ('l-eeeeeeeeee', 'Family Farm', 'Family Farm, 9 Hidden Lane, Fairview, Kansas, USA',
                           39.7, -95.5, 'false'))
        self.at('c-2000000004', REG, 'residence', 'Lived on the farm', '1895', 'l-eeeeeeeeee')
        self._run()
        page = self.page()
        self.assertEqual([p['label'] for p in _map_json(page)['places']][-1],
                         'Family Farm, Fairview, Kansas, USA')
        self.assertNotIn('Hidden Lane', page)
        self._run(linked=True)
        self.assertIn('Family Farm, 9 Hidden Lane, Fairview, Kansas, USA',
                      [p['label'] for p in _map_json(self.page())['places']])

    def test_off_without_page_sections(self):
        self.thomas('roles')
        self.seed_places()
        self._run()
        self.assertIsNone(_map_json(self.page()))
        self.assertNotIn('fha-map.js', self.page())

    def test_one_place_is_not_a_map(self):
        self.thomas('map')
        self.at('c-2000000002', REG, 'residence', 'Lived in Fairview', '1880', FAIRVIEW)
        # The private house is Fairview on the shared copy: still one place.
        self.at('c-2000000003', REG, 'residence', 'Lived at the house', '1890', HOUSE)
        self._run()
        self.assertIsNone(_map_json(self.page()))

    def test_a_suggested_record_places_no_pin(self):
        self.thomas('map')
        self.at('c-2000000002', REG, 'residence', 'Lived in Fairview', '1880', FAIRVIEW)
        self.at('c-2000000001', REG, 'residence', 'Lived in Easton', '1850', EASTON,
                status='suggested')
        self._run()
        self.assertIsNone(_map_json(self.page()))


PELLHAM = 'l-dddddddddd'         # a town Thomas visited and never lived in


def _family_map_stops(page: str) -> list:
    m = re.search(r'id="fha-map-data"[^>]*>(.*?)</script>', page, re.S)
    return json.loads(m.group(1))['journeys'][0]['stops']


class LifeMapRangeTests(_Person):
    """A range is printed as a range, and a trip is not a record of residence
    (#816). A relative reading Thomas's page and the family map must never
    meet "1991 Recorded in Pellham" for an event the record dates
    "1989/1993": nobody recorded 1991, and he never lived there.

    Where the records are accepted claims at linked places, the family map
    names each move in the timeline's words with its years. A claim from
    the lodge roster (source type 'other') is an event, not a home."""

    def setUp(self) -> None:
        super().setUp()
        self.thomas('map')
        self.conn.execute('INSERT INTO places(id, name, hierarchy, lat, lon) VALUES (?,?,?,?,?)',
                          (PELLHAM, 'Pellham', 'Pellham, Italy', 41.9, 12.5))
        self.at('c-2000000001', REG, 'residence', 'Lived in Easton', '1850', EASTON)
        self.at('c-2000000002', REG, 'residence', 'Lived in Fairview', '1880', FAIRVIEW)

    def away(self, edtf, ctype='event', value='A trip to Pellham', place=PELLHAM, **kw):
        lo, hi = _lib.edtf_bounds(edtf)
        self._seed_claim('c-2000000009', LODGE, ctype, value, persons=(THOMAS,),
                         date_edtf=edtf, date_min=lo, **kw)
        self.conn.execute('UPDATE claims SET place_id = ?, date_max = ? WHERE id = ?',
                          (place, hi, 'c-2000000009'))

    def stops(self, **run):
        self._run(**run)
        return _family_map_stops(self._read('map.html'))

    def test_a_range_is_printed_as_the_years_it_states(self):
        self.away('1989/1993')
        for linked in (False, True):
            with self.subTest(linked=linked):
                stops = self.stops(linked=linked)
                trip = stops[-1]
                self.assertEqual((trip['year_from'], trip['year_to']), (1989, 1993))
                self.assertNotIn('years', trip)   # the two ends already read "1989 to 1993"
                moves = self._read('map.html')
                self.assertIn('1989 to 1993 Visited Pellham', moves)
                self.assertNotIn('1991', moves)
                self.assertNotIn('1991', self.page())
                self.assertNotIn('Recorded', moves)

    def test_a_trip_reads_as_a_visit_and_a_home_keeps_its_words(self):
        self.away('1989/1993')
        stops = self.stops()
        self.assertEqual([s['words'] for s in stops],
                         ['Living in Easton', 'Living in Fairview', 'Visited Pellham'])

    def test_an_event_with_its_own_kind_uses_the_timelines_words(self):
        self.away('1989/1993', subtype='hunting-trip')
        self.assertEqual(self.stops()[-1]['words'], 'Hunting trip in Pellham')

    def test_a_note_at_a_town_he_lived_in_is_still_recorded_there(self):
        self.away('1885', ctype='note', value='Noted at the mill', place=FAIRVIEW)
        stops = self.stops()
        self.assertEqual(stops[1]['words'], 'Living in Fairview')   # one stop with the census year, still a stay
        self.assertNotIn('Visited', json.dumps(stops))

    def test_a_note_at_a_town_he_never_lived_in_is_not_called_a_visit(self):
        # Only an event is a trip. A note there says where, nothing more.
        self.away('1885', ctype='note', value='Noted in a letter')
        self.assertEqual(self.stops()[-1]['words'], 'In Pellham')

    def test_an_event_that_only_mentions_him_is_not_his_trip(self):
        self.away('1885', roles={THOMAS: 'mentioned'})
        self.assertEqual(self.stops()[-1]['words'], 'In Pellham')

    def test_one_record_dated_as_a_span_keeps_its_own_verb(self):
        for ctype, words in (('birth', 'Born in Pellham'), ('marriage', 'Married in Pellham'),
                             ('death', 'Died in Pellham'), ('burial', 'Buried in Pellham')):
            with self.subTest(ctype=ctype):
                self.conn.execute("DELETE FROM claim_persons WHERE claim_id = 'c-2000000009'")
                self.conn.execute("DELETE FROM claims WHERE id = 'c-2000000009'")
                self.away('1938/1940', ctype=ctype, value='At Pellham')
                stops = self.stops()
                trip = next(st for st in stops if st['place'] == PELLHAM)
                self.assertEqual(trip['words'], words)
                self.assertEqual((trip['year_from'], trip['year_to']), (1938, 1940))

    def test_several_records_at_one_town_print_years_at_each_end(self):
        self.away('1871-02/1871-03', ctype='marriage', value='Married at Fairview', place=FAIRVIEW)
        lo, hi = _lib.edtf_bounds('1885~')
        self._seed_claim('c-2000000005', REG, 'residence', 'Lived in Fairview', persons=(THOMAS,),
                         date_edtf='1885~', date_min=lo)
        self.conn.execute('UPDATE claims SET place_id = ?, date_max = ? WHERE id = ?',
                          (FAIRVIEW, hi, 'c-2000000005'))
        stop = next(st for st in self.stops() if st['place'] == FAIRVIEW)
        self.assertEqual(stop['years'], '1871 to about 1885')
        self.assertEqual(stop['words'], 'Living in Fairview')

    def test_the_longest_move_is_by_the_year_the_stop_ends(self):
        js = (ROOT / 'tools' / 'templates' / 'vendor' / 'fha-map.js').read_text(encoding='utf-8')
        self.assertIn('year: j.stops[i].year_to}', js)
        self.assertNotIn('year: j.stops[i].year_from}', js)

    def test_about_and_unsure_dates_keep_their_words(self):
        for edtf, words, year in (('1990~', 'about 1990', 1990), ('1990?', '1990 (unconfirmed)', 1990),
                                  ('[..1906]', 'before 1906', 1906)):
            with self.subTest(edtf=edtf):
                self.conn.execute("DELETE FROM claim_persons WHERE claim_id = 'c-2000000009'")
                self.conn.execute("DELETE FROM claims WHERE id = 'c-2000000009'")
                self.away(edtf)
                trip = self.stops()[-1]
                self.assertEqual(trip['years'], words)
                self.assertEqual((trip['year_from'], trip['year_to']), (year, year))

    def test_an_open_range_keeps_its_words(self):
        self.away('1989/..')
        trip = self.stops()[-1]
        self.assertEqual(trip['year_from'], 1989)
        self.assertEqual(trip['years'], _lib_words('1989/..'))
        self.assertNotIn('1991', self._read('map.html'))

    def test_a_range_never_moves_a_stop_ahead_of_a_record_that_came_first(self):
        # The line follows the middle of each date, so a residence "1881/1895"
        # that began before a February 1881 wedding still comes after it.
        self.away('1881-02-14', ctype='marriage', value='Married at Pellham')
        self.at('c-2000000003', REG, 'residence', 'Lived in Easton', '1881/1895', EASTON)
        self.assertEqual([s['place'] for s in self.stops()], [EASTON, FAIRVIEW, PELLHAM, EASTON])

    def test_a_birth_is_not_followed_back_by_the_span_that_began_with_it(self):
        self.away('1840-06-01', ctype='birth', value='Born at Pellham')
        self.at('c-2000000003', REG, 'residence', 'Lived in Easton', '1840/1849', EASTON)
        self.assertEqual([s['words'] for s in self.stops()],
                         ['Born in Pellham', 'Living in Easton', 'Living in Fairview'])

    def test_a_residence_span_on_the_page_map_is_its_years(self):
        self.away('1913/1919', ctype='residence', value='Lived in Pellham')
        self._run()
        data = _map_json(self.page())
        self.assertEqual((data['stops'][-1]['year_from'], data['stops'][-1]['year_to']), (1913, 1919))
        self.assertIn('Pellham</a>, 1913 to 1919', self.page())
        self.assertNotIn('1916', self.page())
        self.assertNotIn('1916', self._read('map.html'))


def _lib_words(edtf: str) -> str:
    return base.site._humanize_edtf(edtf)


class StoriesSplitTests(_Person):
    def story(self) -> None:
        folder = self.archive_root / 'notes' / 'narratives'
        folder.mkdir(parents=True, exist_ok=True)
        (folder / 'west.md').write_text(
            f'---\ntitle: Going west\nsummary: The move to Kansas.\ndate: 1870/1875\n'
            f'share: true\npeople:\n  - "[[{THOMAS}]]"\n---\n\n# Going west\n\nWords.\n',
            encoding='utf-8')

    def clipping(self, words: int = 120, text: str | None = None) -> None:
        """A clipping with a transcript of `words` words (a story is 60 or more)."""
        self._seed_source('s-4444444444', 'Hunters return', source_type='newspaper',
                          people=(THOMAS,))
        rel = 'documents/newspaper/hunters.txt'
        path = self.archive_root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text if text is not None else 'The hunters came home with a good catch. ' * (words // 8 + 1), encoding='utf-8')
        self.conn.execute('INSERT INTO source_files(source_id, path, role) VALUES (?,?,?)',
                          ('s-4444444444', rel, 'transcript'))

    def stories_section(self) -> str:
        page = self.page()
        start = page.find('<section id="stories"')
        if start == -1:
            return ''
        return page[start:page.find('</section>', start)]

    def test_both_kinds_are_labelled(self):
        self.thomas()
        self.story()
        self.clipping()
        self._run()
        section = self.stories_section()
        self.assertIn('Written stories', section)
        self.assertIn('Newspaper stories', section)
        self.assertIn('class="pcard', section)
        self.assertIn('Hunters return', section)
        self.assertLess(section.index('Going west'), section.index('Hunters return'))

    def test_written_stories_alone_have_no_sub_heading(self):
        self.thomas()
        self.story()
        self._run()
        section = self.stories_section()
        self.assertIn('Going west', section)
        self.assertNotIn('Written stories', section)
        self.assertNotIn('Newspaper stories', section)

    def test_newspaper_stories_alone_have_no_sub_heading(self):
        self.thomas()
        self.clipping()
        self._run()
        section = self.stories_section()
        self.assertIn('Hunters return', section)
        self.assertNotIn('Written stories', section)
        self.assertNotIn('Newspaper stories', section)

    def test_no_stories_no_section(self):
        self.thomas()
        self._run()
        self.assertEqual(self.stories_section(), '')

    def test_a_short_notice_stays_in_records_and_a_long_article_shows_under_stories(self):
        self.thomas()
        self.clipping(words=20)
        self._run()
        self.assertEqual(self.stories_section(), '')
        self.assertIn('Hunters return', self.page())     # in Records

    HEADER = ('[Transcription of a newspaper clipping - an invented sample document]\n'
              '[Fairview Champion, Fairview, Kansas, March 1871; page 3]\n\n')

    def test_bracketed_editorial_lines_do_not_make_a_notice_a_story(self):
        # 45 words of notice under a bracketed header and a closing note: Records only.
        body = ' '.join(f'word{i}' for i in range(45))
        self.thomas()
        self.clipping(text=self.HEADER + body + '\n\n[end of transcription]')
        self._run()
        self.assertEqual(self.stories_section(), '')
        self.assertIn('Hunters return', self.page())

    def test_illegible_marks_are_not_words_toward_a_story(self):
        body = ' '.join(f'word{i}' for i in range(55)) + ' [illegible]' * 5
        self.thomas()
        self.clipping(text=self.HEADER + body + '\n\n[end of transcription]')
        self._run()
        self.assertEqual(self.stories_section(), '')

    def test_seventy_words_under_a_bracketed_header_are_a_story(self):
        body = ' '.join(f'word{i}' for i in range(70))
        self.thomas()
        self.clipping(text=self.HEADER + body + '\n\n[end of transcription]')
        self._run()
        self.assertIn('Hunters return', self.stories_section())

    def test_a_clipping_of_sixty_words_or_more_shows_under_stories(self):
        self.thomas()
        self.clipping(words=120)
        self._run()
        self.assertIn('Hunters return', self.stories_section())

    def test_a_clipping_about_someone_else_is_not_listed(self):
        self.thomas()
        self._seed_person(SON, 'Calvin Hartley', surname='Hartley')
        self._seed_source('s-5555555555', 'Calvin wins a prize', source_type='newspaper',
                          people=(SON,))
        self._run()
        self.assertNotIn('Calvin wins a prize', self.page())


class ElsewhereTests(_Person):
    def ids(self, **ids) -> None:
        for system, value in ids.items():
            self.conn.execute('INSERT INTO person_external(person_id, system, ext_id) '
                              'VALUES (?,?,?)', (THOMAS, system, value))

    def elsewhere(self) -> str:
        m = re.search(r'<p class="elsewhere">.*?</p>', self.page(), re.S)
        return m.group(0) if m else ''

    def test_links_for_each_site(self):
        self.thomas()
        self.ids(wikitree='Hartley-6084', familysearch='KWCD-4PQ', findagrave='900000001',
                 ancestry='382013742308/192837465')
        # Five dated lines (the promotion threshold), so the page has a
        # timeline to sit above.
        for i in range(5):
            self._seed_claim(f'c-200000000{i}', REG, 'occupation', f'Farmer {i}',
                             date_edtf=str(1880 + i), persons=(THOMAS,))
        self._run()
        line = self.elsewhere()
        for url in ('https://www.wikitree.com/wiki/Hartley-6084',
                    'https://www.familysearch.org/tree/person/details/KWCD-4PQ',
                    'https://www.findagrave.com/memorial/900000001',
                    'https://www.ancestry.com/family-tree/person/tree/382013742308/person/'
                    '192837465/facts'):
            self.assertIn(url, line)
        # Under Key facts, before the timeline.
        self.assertLess(self.page().index('class="elsewhere"'), self.page().index('id="timeline"'))

    def test_a_bare_ancestry_number_uses_the_tree_setting(self):
        self.thomas()
        self.ids(ancestry='192837465')
        (self.archive_root / 'fha.yaml').write_text(
            'roots: {}\nsite:\n  ancestry_tree: "55555"\n', encoding='utf-8')
        self._run()
        self.assertIn('https://www.ancestry.com/family-tree/person/tree/55555/person/192837465/facts',
                      self.elsewhere())

    def test_a_bare_number_from_a_cousins_tree_links_that_tree(self):
        self.thomas()
        self.ids(ancestry='43210')
        self._seed_source('s-6666666666', 'Thomas in a cousin\'s tree', source_type='other',
                          frontmatter=('---\nid: s-6666666666\ntitle: Thomas in a cousin\'s tree\n'
                                       'source_type: other\nexternal_links:\n  - url: https://www.'
                                       'ancestry.com/family-tree/person/tree/98765/person/43210/facts\n'
                                       '---\n\n## Claims\n'))
        (self.archive_root / 'fha.yaml').write_text(
            'roots: {}\nsite:\n  ancestry_tree: "55555"\n', encoding='utf-8')
        self._run()
        self.assertIn('https://www.ancestry.com/family-tree/person/tree/98765/person/43210/facts',
                      self.elsewhere())
        self.assertNotIn('/tree/55555/', self.page())

    def _cousin_page(self, frontmatter_extra: str = '', body: str = '') -> None:
        self._seed_source('s-6666666666', 'Thomas in a cousin\'s tree', source_type='other',
                          frontmatter=('---\nid: s-6666666666\ntitle: Thomas in a cousin\'s tree\n'
                                       f'source_type: other\n{frontmatter_extra}---\n\n## Claims\n\n'
                                       f'## Notes\n{body}\n'))

    _URL = 'https://www.ancestry.com/family-tree/person/tree/98765/person/43210/facts'

    def _private_tree_case(self, extra: str, body: str, restricted: bool) -> None:
        # The tree of a page captured into a restricted record, or written
        # inside a private fence, stays home: the shared site falls back to
        # the owner's own tree setting. The owner's preview still uses it.
        (self.archive_root / 'fha.yaml').write_text(
            'roots: {}\nsite:\n  ancestry_tree: "55555"\n', encoding='utf-8')
        self.thomas()
        self.ids(ancestry='43210')
        self._cousin_page(extra, body)
        if restricted:
            self.conn.execute("UPDATE sources SET restricted = 1 WHERE id = 's-6666666666'")
        self._run()
        self.assertNotIn('98765', self.page())
        self.assertIn('/tree/55555/person/43210/', self.elsewhere())
        self._run(linked=True)
        self.assertIn('/tree/98765/person/43210/', self.elsewhere())

    def test_a_restricted_record_never_lends_its_tree_to_the_shared_site(self):
        self._private_tree_case(
            f'restricted: true\nexternal_links:\n  - url: {self._URL}\n', '', True)

    def test_a_restricted_claims_notes_never_lend_their_tree(self):
        # The address is only in the notes of a claim marked restricted, on
        # a record the shared site publishes.
        (self.archive_root / 'fha.yaml').write_text(
            'roots: {}\nsite:\n  ancestry_tree: "55555"\n', encoding='utf-8')
        self.thomas()
        self.ids(ancestry='43210')
        self._seed_source('s-6666666666', 'Captured tree page', source_type='other',
                          frontmatter=('---\nid: s-6666666666\ntitle: Captured tree page\n'
                                       'source_type: other\n---\n\n## Claims\n\n```yaml\n'
                                       '- id: c-7000000001\n  type: event\n  value: x\n'
                                       '  status: accepted\n  restricted: true\n'
                                       f'  notes: found on {self._URL}\n```\n'))
        self._run()
        self.assertNotIn('98765', self.page())
        self.assertIn('/tree/55555/person/43210/', self.elsewhere())

    def test_a_private_fence_never_lends_its_tree_to_the_shared_site(self):
        self._private_tree_case(
            '', f'<!-- private -->\nFound him at {self._URL}\n<!-- /private -->', False)

    def test_a_bare_ancestry_number_with_no_tree_makes_no_link(self):
        self.thomas()
        self.ids(ancestry='192837465')
        self._run()
        self.assertEqual(self.elsewhere(), '')
        self.assertNotIn('ancestry.com', self.page())

    def test_a_tree_setting_that_is_not_a_number_warns(self):
        self.thomas()
        self.ids(ancestry='192837465')
        (self.archive_root / 'fha.yaml').write_text(
            'roots: {}\nsite:\n  ancestry_tree: my tree\n', encoding='utf-8')
        result = self._run()
        self.assertNotIn('ancestry.com', self.page())
        self.assertTrue(any('ancestry_tree' in m for m in result['messages']),
                        result['messages'])

    def test_a_living_person_has_no_page_and_no_links(self):
        self._seed_person(THOMAS, 'Thomas Hartley', surname='Hartley', living='true')
        self.ids(wikitree='Hartley-6084')
        self._run()
        self.assertFalse((self.out_dir / 'persons' / f'{THOMAS}.html').exists())
        for html_file in self.out_dir.rglob('*.html'):
            self.assertNotIn('Hartley-6084', html_file.read_text(encoding='utf-8'), html_file)


if __name__ == '__main__':
    unittest.main()


class StoriesHeadingTests(_Person):
    """With a life story on the page, the Stories section is "Other stories"."""

    def clipping(self, words: int = 120, text: str | None = None) -> None:
        """A clipping with a transcript of `words` words (a story is 60 or more)."""
        self._seed_source('s-4444444444', 'Hunters return', source_type='newspaper',
                          people=(THOMAS,))
        rel = 'documents/newspaper/hunters.txt'
        path = self.archive_root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text if text is not None else 'The hunters came home with a good catch. ' * (words // 8 + 1), encoding='utf-8')
        self.conn.execute('INSERT INTO source_files(source_id, path, role) VALUES (?,?,?)',
                          ('s-4444444444', rel, 'transcript'))

    def life_story(self) -> None:
        path = next((self.archive_root / 'people').glob(f'*{THOMAS}.md'))
        path.write_text(path.read_text(encoding='utf-8') + '\n## Biography\n\nHe farmed near Fairview.\n',
                        encoding='utf-8')

    def heading(self) -> str:
        return re.search(r'<section id="stories".*?<h2 class="section-heading"[^>]*>([^<]*)',
                         self.page(), re.S).group(1).strip()

    def test_stories_is_called_other_stories_beside_a_life_story(self):
        self.thomas()
        self.life_story()
        self.clipping()
        self._run()
        self.assertEqual(self.heading(), 'Other stories')

    def test_stories_keeps_its_name_with_no_life_story(self):
        self.thomas()
        self.clipping()
        self._run()
        self.assertEqual(self.heading(), 'Stories')


class PersonScalesTests(_Person):
    """The person page by how much is known (#838): the order of sections, the
    short layout under the promotion threshold, the shared-records chart
    wherever a source is shared, and notes that are only what the file says."""

    NOTES = ('\n## Research Notes\n\n- Not the Thomas Hartley of Easton.\n'
             '\n## Open Questions\n\n- Who was his mother?\n')

    def seed_rich(self, n=6, ctype='residence'):
        self.thomas()
        path = next((self.archive_root / 'people').glob(f'*{THOMAS}.md'))
        path.write_text(path.read_text(encoding='utf-8') + self.NOTES, encoding='utf-8')
        self._seed_person(SON, 'Calvin Hartley', surname='Hartley')
        self.conn.execute('INSERT INTO source_people(source_id, person_id) VALUES (?,?)', (REG, SON))
        for i in range(n):
            self.at(f'c-90000000{i:02d}', REG, ctype, f'farmer {i}', str(1870 + i), FAIRVIEW)

    def ids(self) -> list[str]:
        return re.findall(r'<section id="([\w-]+)"', self.page())

    def test_notes_and_questions_sit_between_the_shared_chart_and_records(self):
        self.seed_rich()
        self._run()
        ids = self.ids()
        order = [ids.index(i) for i in ('shared-records', 'notes-research', 'notes-questions', 'records')]
        self.assertEqual(order, sorted(order))
        self.assertEqual(ids.index('records'), len(ids) - 1)

    def test_the_shared_chart_is_its_own_section_not_inside_family(self):
        self.seed_rich()
        self._run()
        page = self.page()
        if '<section id="family"' in page:
            family = page[page.index('<section id="family"'):]
            family = family[:family.index('</section>')]
            self.assertNotIn('Who shares records', family)
        self.assertRegex(page, r'<h2 class="section-heading"[^>]*>Who shares records with Thomas Hartley</h2>')

    def test_a_person_with_few_facts_keeps_the_menu_when_the_page_has_sections_enough(self):
        # The menu follows how many sections the page shows, not the fact count.
        self.seed_rich(n=1, ctype='birth')
        self._run()
        page = self.page()
        self.assertIn('class="page-menu"', page)
        self.assertNotIn('href="#timeline"', page)

    def test_a_person_with_few_facts_and_few_sections_has_no_menu(self):
        self.seed_rich(n=1, ctype='birth')
        path = next((self.archive_root / 'people').glob(f'*{THOMAS}.md'))
        path.write_text(path.read_text(encoding='utf-8').replace(self.NOTES, ''), encoding='utf-8')
        self._run()
        page = self.page()
        self.assertNotIn('class="page-menu"', page)
        self.assertNotIn('<section id="timeline"', page)
        # The chart stays: Thomas shares a record with someone.
        self.assertIn('<section id="shared-records"', page)

    def test_a_relatives_birth_line_is_not_dropped_as_if_it_were_key_facts(self):
        # Thomas is known only from his son's birth record: the one line on
        # his page is the son's birth, which Key facts does not give.
        self.thomas()
        self._seed_person(SON, 'Calvin Hartley', surname='Hartley')
        self._seed_claim('c-9100000001', REG, 'birth', 'Calvin birth entry', persons=(SON, THOMAS),
                         date_edtf='1870', place_text='Fairview', roles={SON: 'child', THOMAS: 'parent'})
        self._seed_rel(SON, 'parent', THOMAS, claim_id='c-9100000001')
        self._seed_rel(THOMAS, 'child', SON, claim_id='c-9100000001')
        self._run()
        page = self.page()
        self.assertIn('<section id="timeline"', page)
        self.assertIn('tl-family', page)

    def test_a_single_home_line_keeps_its_glance(self):
        # A home says more than Key facts does, so the section stays.
        self.seed_rich(n=1)
        self._run()
        self.assertIn('<section id="timeline"', self.page())

    def test_a_person_with_enough_facts_keeps_the_glance(self):
        self.seed_rich(n=6)
        self._run()
        self.assertIn('<section id="timeline"', self.page())

    def test_the_threshold_is_the_promotion_one(self):
        self.seed_rich(n=3)
        (self.archive_root / 'fha.yaml').write_text(
            'roots: {}\nsite: {}\npromotion:\n  claims_threshold: 2\n', encoding='utf-8')
        self._run()
        self.assertIn('<section id="timeline"', self.page())

    def test_nothing_is_written_for_a_file_with_no_notes(self):
        self.seed_rich(n=1)
        path = next((self.archive_root / 'people').glob(f'*{THOMAS}.md'))
        path.write_text(path.read_text(encoding='utf-8').replace(self.NOTES, ''), encoding='utf-8')
        self._run()
        page = self.page()
        self.assertNotIn('Research notes', page)
        self.assertNotIn('Open questions', page)
