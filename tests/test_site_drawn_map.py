"""
test_site_drawn_map.py: the drawn map and the period bar (TOOLING §12,
docs/DESIGN.md "Drawn map" and "Period bar"), the two small figures list
pages place, shown first on the home page's "By place" and "By time".

What a relative sees: a small map of where the family's places are, with a
pin per place sized by how many people were there, every pin a link, and
words that stay readable. It draws from what the build already shows, so a
private place is never on it, and it needs no connection and no script.
"""

from __future__ import annotations

import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import jinja2  # noqa: E402

import test_site_private_place as pp  # noqa: E402  (its restricted-place archive)

site = pp.site_mod


def _pin(name, lat, lon, count):
    return {'name': name, 'href': f'places/{name}.html', 'count': count, 'lat': lat, 'lon': lon}


def _figures():
    env = jinja2.Environment(loader=jinja2.FileSystemLoader(str(ROOT / 'tools' / 'templates')),
                             autoescape=jinja2.select_autoescape(['html']))
    return env.get_template('_figures.html').module


class DrawnMapTests(unittest.TestCase):

    def test_two_towns_in_one_state_are_not_drawn_on_a_world_map(self):
        m = site._drawn_map([_pin('Fairview', 39.56, -95.12, 9), _pin('Easton', 39.34, -95.11, 3)])
        self.assertLess(m['span'], 10)
        for v in m['variants']:
            self.assertEqual(v['land'], '')          # the outline is too coarse for a state

    def test_two_continents_get_the_land_outline_and_every_place(self):
        m = site._drawn_map([_pin('Fairview', 39.56, -95.12, 9), _pin('Cork', 51.9, -8.47, 6),
                             _pin('Suwalki', 54.1, 22.93, 4)])
        self.assertGreater(m['span'], 60)
        for v in m['variants']:
            self.assertTrue(v['land'].startswith('M'))
            self.assertEqual(len(v['pins']), 3)
            self.assertLess(len(v['land']), 12000)   # small enough to sit in a page

    def test_places_without_coordinates_are_counted_not_drawn(self):
        m = site._drawn_map([_pin('Fairview', 39.56, -95.12, 9), _pin('Nowhere', None, None, 4),
                             _pin('Bad', 123.0, 5.0, 2)])
        self.assertEqual((m['drawn'], m['left_out']), (1, 2))
        self.assertEqual(site._drawn_map([_pin('Nowhere', None, None, 4)])['variants'], [])

    def test_a_pin_is_sized_by_its_count_and_stays_inside_the_picture(self):
        m = site._drawn_map([_pin('Big', 40.7, -74.0, 20), _pin('Small', 40.3, -74.6, 1),
                             _pin('Mid', 41.8, -72.7, 5)])
        for v in m['variants']:
            by = {p['name']: p for p in v['pins']}
            self.assertGreater(by['Big']['r'], by['Mid']['r'])
            self.assertGreater(by['Mid']['r'], by['Small']['r'])
            for p in v['pins']:
                self.assertTrue(0 <= p['x'] <= v['w'] and 0 <= p['y'] <= v['h'])

    def test_labels_do_not_overlap_in_a_common_cluster(self):
        pins = [_pin('New York', 40.71, -74.0, 14), _pin('Philadelphia', 39.95, -75.16, 7),
                _pin('Boston', 42.36, -71.06, 5), _pin('Hartford', 41.76, -72.67, 3),
                _pin('Albany', 42.65, -73.75, 2), _pin('Baltimore', 39.29, -76.61, 2)]
        for v in site._drawn_map(pins)['variants']:
            boxes = []
            for p in v['pins']:
                lab = p['label']
                self.assertIsNotNone(lab, f'{p["name"]} lost its label in the {v["key"]} layout')
                width = (len(lab['text']) + 2) * 6.5
                x0 = {'start': lab['x'], 'end': lab['x'] - width, 'middle': lab['x'] - width / 2}[lab['anchor']]
                boxes.append((x0, lab['y'] - 9, x0 + width, lab['y'] + 3))
            for i, a in enumerate(boxes):
                for b in boxes[i + 1:]:
                    self.assertFalse(a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3])

    def test_the_markup_is_links_with_names_and_needs_nothing_from_the_network(self):
        m = site._drawn_map([_pin('Fairview', 39.56, -95.12, 9), _pin('Easton', 39.34, -95.11, 1),
                             _pin('Nowhere', None, None, 2)])
        html = str(_figures().drawn_map(m, 'Places where the family lived'))
        self.assertIn('<svg', html)
        self.assertIn('aria-label="Fairview, 9 people"', html)
        self.assertIn('aria-label="Easton, 1 person"', html)
        self.assertIn('1 place is not on the map.', html)
        self.assertNotIn('<script', html)
        self.assertNotIn('http', html)
        self.assertEqual(str(_figures().drawn_map(site._drawn_map([]), 'x')).strip(), '')

    def test_the_same_places_give_the_same_picture(self):
        pins = [_pin('Fairview', 39.56, -95.12, 9), _pin('Cork', 51.9, -8.47, 6)]
        self.assertEqual(site._drawn_map(pins), site._drawn_map(list(reversed(pins))))


class PeriodBarTests(unittest.TestCase):

    def _periods(self, *counts):
        return [{'label': f'{1700 + 50 * i} to {1749 + 50 * i}', 'href': f'born/{1700 + 50 * i}.html',
                 'count': n} for i, n in enumerate(counts)]

    def test_segments_are_as_wide_as_their_share_in_order(self):
        segs = site._period_bar(self._periods(20, 30, 50))
        self.assertEqual([s['share'] for s in segs], [20.0, 30.0, 50.0])
        self.assertEqual([s['count'] for s in segs], [20, 30, 50])

    def test_a_small_period_is_widened_and_the_total_stays_whole(self):
        segs = site._period_bar(self._periods(1, 120, 210, 2), min_share=0.11)
        self.assertGreaterEqual(min(s['share'] for s in segs), 10.9)
        self.assertAlmostEqual(sum(s['share'] for s in segs), 100, delta=0.5)
        self.assertGreater(segs[2]['share'], segs[1]['share'])   # still sized by people

    def test_an_empty_period_is_left_out(self):
        self.assertEqual(len(site._period_bar(self._periods(0, 5))), 1)
        self.assertEqual(site._period_bar([]), [])

    def test_the_markup_is_a_link_per_period_with_its_count(self):
        html = str(_figures().period_bar(site._period_bar(self._periods(1, 6)), 'People by time'))
        self.assertIn('<nav class="period-bar" aria-label="People by time">', html)
        self.assertIn('aria-label="1700 to 1749, 1 person"', html)
        self.assertIn('href="born/1750.html"', html)


class _Built(unittest.TestCase):
    """The restricted-place archive built into a shared site and a linked preview."""

    @classmethod
    def setUpClass(cls) -> None:
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        root = Path(tmp.name)
        # Edith also lived in public Fairview, so the town has people to count.
        pp.build_archive(root, extra_claims=pp._claim(
            'c-qqqqqqqqqq', 'residence', [pp.EDITH], f'{{subject: [{pp.EDITH}]}}', '1880',
            f'  place: "[[{pp.FAIRVIEW}]]"\n'))
        cls.shared = pp.build_site(root, root / '.cache' / 'site')
        cls.linked = pp.build_site(root, root / '.cache' / 'linked', linked=True)


def _map_of(home: str) -> str:
    m = re.search(r'<figure class="drawn-map">.*?</figure>', home, re.S)
    return m.group(0) if m else ''


class HomeMapRulesTests(_Built):
    """The home page's map shows only what its text list always showed."""

    def test_a_shared_site_draws_the_public_town(self):
        fig = _map_of(self.shared['index.html'])
        self.assertIn('aria-label="Fairview, 1 person"', fig)
        self.assertIn('href="places/l-aaaaaaaaaa.html"', fig)

    def test_a_shared_site_never_draws_a_restricted_place(self):
        home = self.shared['index.html']
        fig = _map_of(home)
        for private in (pp.PRIVATE, pp.FARM_NAME, 'l-bbbbbbbbbb', 'l-cccccccccc'):
            self.assertNotIn(private, fig)
        # Nor the place's own position: the house and farm are drawn nowhere.
        self.assertNotIn('Hidden Lane', home)
        self.assertEqual(len(re.findall(r'<a class="dm-pin"', fig)), 3)   # Fairview, in 3 layouts

    def test_the_owners_preview_keeps_every_place_as_its_other_lists_do(self):
        fig = _map_of(self.linked['index.html'])
        self.assertIn('Hidden Lane', fig)
        self.assertIn('Sealed Farm', fig)

    def test_the_text_list_is_gone_and_the_link_to_all_places_stays(self):
        home = self.shared['index.html']
        self.assertNotIn('class="leaders"', home)
        self.assertRegex(home, r'All \d+ places? &rarr;')


if __name__ == '__main__':
    unittest.main()
