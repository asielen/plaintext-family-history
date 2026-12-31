"""
test_site_drawn_map.py: the drawn map and the period bar (TOOLING §12,
docs/DESIGN.md "Drawn map" and "Period bar"), the two small figures list
pages place, on the home page's "Explore the places" and People by time.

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
        self.assertIn('1 place has no map position yet.', html)
        self.assertNotIn('<script', html)
        self.assertNotIn('http', html)
        self.assertEqual(str(_figures().drawn_map(site._drawn_map([]), 'x')).strip(), '')

    def test_the_same_places_give_the_same_picture(self):
        pins = [_pin('Fairview', 39.56, -95.12, 9), _pin('Cork', 51.9, -8.47, 6)]
        self.assertEqual(site._drawn_map(pins), site._drawn_map(list(reversed(pins))))


    def test_a_name_that_does_not_fit_gets_no_label_never_a_wrong_one(self):
        pins = [_pin('New York', 40.71, -74.00, 14), _pin('Newark', 40.73, -74.17, 4),
                _pin('Brooklyn', 40.65, -73.95, 6), _pin('Jersey City', 40.72, -74.05, 3),
                _pin('Hoboken', 40.74, -74.03, 2), _pin('Town 24', 40.70, -74.01, 27),
                _pin('Yonkers', 40.93, -73.90, 1), _pin('Queens', 40.73, -73.79, 5)]
        names = {p['name'] for p in pins}
        for v in site._drawn_map(pins)['variants']:
            for p in v['pins']:
                if p['label']:
                    self.assertEqual(p['label']['text'], p['name'])
                    self.assertIn(p['label']['text'], names)

    def test_a_family_in_one_county_is_spread_and_separable(self):
        import random
        rnd = random.Random(7)
        pins = [_pin(f'Town {i}', 39.0 + rnd.uniform(-0.18, 0.18), -95.0 + rnd.uniform(-0.2, 0.2), 1 + i)
                for i in range(20)]
        for v in site._drawn_map(pins)['variants']:
            xs = [p['x'] for p in v['pins']]
            ys = [p['y'] for p in v['pins']]
            self.assertGreater(max(xs) - min(xs), v['w'] * 0.45)
            self.assertGreater(max(ys) - min(ys), v['h'] * 0.35)

    def test_two_places_five_kilometres_apart_are_two_pins_with_names(self):
        m = site._drawn_map([_pin('Fairview', 39.560, -95.120, 9), _pin('Easton', 39.515, -95.120, 4)])
        for v in m['variants']:
            a, b = v['pins']
            self.assertGreater(((a['x'] - b['x']) ** 2 + (a['y'] - b['y']) ** 2) ** 0.5, a['r'] + b['r'] + 4)
            self.assertTrue(a['label'] and b['label'])

    def check_names_read_whole(self, v: dict) -> None:
        """Every name on layout `v` reads whole: no other name over it, and
        no pin under it but a smaller place's, and that only for one of the
        three busiest places (its pin then lies under the name's halo)."""
        cw = 12 * 0.6                               # bold 12px sans, generously
        top3 = [p['name'] for p in sorted(v['pins'], key=lambda p: (-p['count'], p['name'].lower()))[:3]]
        boxes = []
        for p in v['pins']:
            lab = p['label']
            if not lab:
                continue
            width = (len(lab['text']) + 1 + len(p['count_text'])) * cw
            x0 = {'start': lab['x'], 'end': lab['x'] - width, 'middle': lab['x'] - width / 2}[lab['anchor']]
            box = (x0, lab['y'] - 10, x0 + width, lab['y'] + 3)
            for o in v['pins']:
                if o is p:
                    continue
                nx = min(max(o['x'], box[0]), box[2])
                ny = min(max(o['y'], box[1]), box[3])
                if (o['x'] - nx) ** 2 + (o['y'] - ny) ** 2 < o['r'] ** 2 - 4:
                    self.assertIn(p['name'], top3, f'{o["name"]} lies under "{lab["text"]}" in {v["key"]}')
                    self.assertLess(o['count'], p['count'],
                                    f'{o["name"]} is as big as {p["name"]} and lies under its name in {v["key"]}')
            boxes.append((p['name'], box))
        for i, (na, a) in enumerate(boxes):
            for nb, b in boxes[i + 1:]:
                # Names are reckoned narrower in the build than here, so
                # only a real overlap counts.
                overlap_x = min(a[2], b[2]) - max(a[0], b[0])
                overlap_y = min(a[3], b[3]) - max(a[1], b[1])
                self.assertFalse(overlap_x > 6 and overlap_y > 2, f'{na} and {nb} overlap in {v["key"]}')

    def test_no_pin_covers_any_part_of_a_name_on_a_crowded_map(self):
        # Several towns a few miles apart, as a real family cluster reads at
        # a country's scale: every name shown is whole, with no pin over a
        # letter of it (a pin over "Fairview" read "irview").
        import random
        rnd = random.Random(11)
        pins = [_pin('Fairview', 39.0, -95.0, 40)]
        pins += [_pin(f'Glen {i}', 39.0 + rnd.uniform(-0.6, 0.6), -95.0 + rnd.uniform(-0.8, 0.8), 1 + i % 9)
                 for i in range(28)]
        pins.append(_pin('Far Town', 45.0, -75.0, 3))
        for wide in (False, True):
            for v in site._drawn_map(pins, wide=wide)['variants']:
                self.assertTrue([p for p in v['pins'] if p['label']], v['key'])
                self.check_names_read_whole(v)

    def test_the_three_busiest_places_of_a_crowded_county_are_named_at_every_width(self):
        # The auditor's case: the busiest towns sit in the middle of their
        # county, ringed by smaller places, with a few far off. A map whose
        # biggest pins carry no name tells a reader nothing.
        import random
        rnd = random.Random(5)
        pins = [_pin('Fairview', 39.56, -95.12, 9), _pin('Underwood', 39.62, -95.02, 7),
                _pin('Glenrock', 39.49, -95.21, 7)]
        pins += [_pin(f'Hamlet {i}', 39.56 + rnd.uniform(-0.35, 0.35), -95.12 + rnd.uniform(-0.45, 0.45),
                      1 + i % 4) for i in range(20)]
        pins += [_pin('Cork', 51.9, -8.47, 2), _pin('Suwalki', 54.1, 22.93, 3), _pin('Easton', 40.69, -75.22, 2),
                 _pin('Topeka', 39.05, -95.69, 4), _pin('Denver', 39.74, -104.99, 1), _pin('Chicago', 41.88, -87.63, 2)]
        for wide in (False, True):
            m = site._drawn_map(pins, wide=wide)
            for v in m['variants']:
                named = {p['name'] for p in v['pins'] if p['label']}
                for top in ('Fairview', 'Underwood', 'Glenrock'):
                    self.assertIn(top, named, f'{top} has no name in the {v["key"]} layout')
                self.check_names_read_whole(v)

    def test_a_name_set_off_from_its_pin_is_joined_by_a_line(self):
        pins = [_pin('Fairview', 39.0, -95.0, 50)]
        d = 0.3
        for i, (dy, dx) in enumerate(((0, d), (0, -d), (d * 0.7, 0), (-d * 0.7, 0), (d * 0.5, d * 0.7),
                                      (-d * 0.5, -d * 0.7), (d * 0.5, -d * 0.7), (-d * 0.5, d * 0.7))):
            pins.append(_pin(f'Hamlet {i}', 39.0 + dy, -95.0 + dx, 1))
        pins.append(_pin('Far Town', 45.0, -75.0, 3))
        m = site._drawn_map(pins, wide=True)
        html = str(_figures().drawn_map(m, 'Places'))
        for v in m['variants']:
            for p in v['pins']:
                if p['label'] and p['label']['leader']:
                    self.assertIn(f'<path class="dm-leader" d="{p["label"]["leader"]}"/>', html)
        self.assertTrue(any(p['label'] and p['label']['leader'] for v in m['variants'] for p in v['pins']))

    def test_every_name_is_drawn_after_every_pin(self):
        # So even a name a little longer than reckoned is never under a pin.
        m = site._drawn_map([_pin('Fairview', 39.56, -95.12, 9), _pin('Easton', 39.34, -95.11, 3),
                             _pin('Glen', 39.45, -95.30, 1)], wide=True)
        html = str(_figures().drawn_map(m, 'Places'))
        for svg in re.findall(r'<svg.*?</svg>', html, re.S):
            self.assertIn('<text', svg)
            self.assertLess(svg.rindex('dm-dot'), svg.index('<text'))
            # A name is still a link to its place, without being read twice.
            self.assertRegex(svg, r'<a href="places/Fairview.html" tabindex="-1" aria-hidden="true"[^>]*>\s*<text')

    def test_max_pins_keeps_the_biggest_counts_the_rest_and_stays_small(self):
        import random
        rnd = random.Random(3)
        pins = [dict(_pin(f'Place {i}', 39 + rnd.uniform(-2, 2), -95 + rnd.uniform(-2, 2), 1 + (i * 7) % 40),
                     href=f'places/l-{i:010d}.html') for i in range(60)]
        m = site._drawn_map(pins, max_pins=12)
        self.assertEqual((m['drawn'], m['more'], m['left_out']), (12, 48, 0))
        kept = sorted(p['count'] for p in m['variants'][0]['pins'])
        self.assertEqual(kept, sorted(sorted((p['count'] for p in pins), reverse=True)[:12]))
        html = str(_figures().drawn_map(m, 'Places'))
        # Every name is its own link, and a name set off has a leader line,
        # so more names cost a little: still well under 10 KB.
        self.assertLess(len(html.encode('utf-8')), 9000)
        self.assertIn('48 more places are left off to keep the map readable.', html)
        self.assertEqual(site._drawn_map(pins)['more'], 0)

    def test_nothing_to_draw_falls_back_to_the_named_list_and_still_counts(self):
        m = site._drawn_map([_pin('Nowhere', None, None, 4), _pin('Ghost', None, None, 1)])
        fallback = [{'name': 'Nowhere', 'href': 'places/n.html', 'count': 4}]
        html = str(_figures().drawn_map(m, 'Places', fallback=fallback))
        self.assertIn('href="places/n.html"', html)
        self.assertIn('Nowhere', html)
        self.assertIn('2 places have no map position yet.', html)
        self.assertNotIn('<svg', html)

    def test_both_counts_read_as_one_plain_sentence(self):
        pins = [dict(_pin(f'Place {i}', 39 + i * 0.01, -95 - i * 0.01, 1 + i), href=f'places/l-{i:010d}.html')
                for i in range(20)] + [_pin('Nowhere', None, None, 1)]
        html = str(_figures().drawn_map(site._drawn_map(pins, max_pins=12), 'Places'))
        self.assertIn('1 place has no map position yet, and 8 more are left off to keep the map readable.', html)
        self.assertNotIn('not shown', html)
        self.assertNotIn('not on the map', html)

    def test_counts_carry_the_thousands_separator(self):
        m = site._drawn_map([_pin('Fairview', 39.56, -95.12, 1234)])
        self.assertIn('aria-label="Fairview, 1,234 people"', str(_figures().drawn_map(m, 'x')))
        self.assertIn('1,234', m['variants'][0]['pins'][0]['count_text'])


class PeriodBarTests(unittest.TestCase):

    def _periods(self, *counts):
        return [{'label': f'{1700 + 50 * i} to {1749 + 50 * i}', 'href': f'born/{1700 + 50 * i}.html',
                 'count': n} for i, n in enumerate(counts)]

    def test_segments_are_as_wide_as_their_share_in_order(self):
        segs = site._period_bar(self._periods(20, 30, 50))
        self.assertEqual([s['share'] for s in segs], [20.0, 30.0, 50.0])
        self.assertEqual([s['count'] for s in segs], [20, 30, 50])

    def test_width_follows_the_count_however_many_periods(self):
        # No floor in the numbers: a small period's readable minimum is the
        # style sheet's min-width, so every width still means something.
        for counts in ((3, 20), (1, 120, 210, 2), tuple([5] * 9 + [50]), tuple(range(1, 13))):
            segs = site._period_bar(self._periods(*counts))
            self.assertAlmostEqual(sum(s['share'] for s in segs), 100, delta=0.6)
            for seg, n in zip(segs, counts):
                self.assertAlmostEqual(seg['share'], 100 * n / sum(counts), delta=0.06)
        segs = site._period_bar(self._periods(3, 20))
        self.assertGreater(segs[1]['share'], 5 * segs[0]['share'])

    def test_every_segment_can_grow_by_at_least_one_so_a_line_of_small_ones_fills_the_width(self):
        # A flex line whose growth factors sum to under 1 hands out only that
        # fraction of its free space: twelve periods of one person beside
        # one of 4,000 must not leave a hole on a wrapped line.
        counts = [1] * 12 + [4000]
        html = str(_figures().period_switch(site._period_bar(self._periods(*counts)), 'x', "people.html", 7))
        grows = [float(g) for g in re.findall(r'flex-grow: ([\d.]+)', html)]
        self.assertEqual(len(grows), 13)
        self.assertTrue(all(g >= 1 for g in grows), grows)
        self.assertGreater(grows[-1], 100 * grows[0])      # still sized by people

    def test_counts_carry_the_thousands_separator(self):
        segs = site._period_bar(self._periods(1234, 5))
        self.assertEqual(segs[0]['count_text'], '1,234')
        html = str(_figures().period_switch(segs, 'x', "people.html", 7))
        self.assertIn('aria-label="1700 to 1749, 1,234 people"', html)

    def test_the_bar_is_joined_not_gapped(self):
        css = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')
        rule = re.search(r'\.period-bar ul \{([^}]*)\}', css).group(1)
        self.assertNotIn('gap', rule)

    def test_an_empty_period_is_left_out(self):
        self.assertEqual(len(site._period_bar(self._periods(0, 5))), 1)
        self.assertEqual(site._period_bar([]), [])

    def test_the_markup_is_a_link_per_period_with_its_count(self):
        html = str(_figures().period_switch(site._period_bar(self._periods(1, 6)), 'People by time', "people.html", 7))
        self.assertIn('<div class="period-bar is-switch" role="group" aria-label="People by time"', html)
        self.assertIn('aria-label="1700 to 1749, 1 person"', html)
        self.assertIn("href=\"born/1750.html\"", html)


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
    m = re.search(r'<figure class="drawn-map[^"]*">.*?</figure>', home, re.S)
    return m.group(0) if m else ''


class HomeMapRulesTests(_Built):
    """The home page's map shows only what its text list always showed."""

    def test_a_shared_site_never_shows_a_restricted_place(self):
        # One public town is left, too few for a map, so it is listed by name.
        home = self.shared['index.html']
        self.assertEqual(_map_of(home), '')
        band = re.search(r'<section id="places".*?</section>', home, re.S).group(0)
        self.assertRegex(band, r'<ul class="leaders">\s*<li><a class="nm" href="places/l-aaaaaaaaaa\.html">Fairview</a>')
        for private in (pp.PRIVATE, pp.FARM_NAME, 'l-bbbbbbbbbb', 'l-cccccccccc'):
            self.assertNotIn(private, band)
        self.assertNotIn('Hidden Lane', home)

    def test_the_owners_preview_keeps_every_place_as_its_other_lists_do(self):
        fig = _map_of(self.linked['index.html'])
        self.assertIn('Hidden Lane', fig)
        self.assertIn('Sealed Farm', fig)

    def test_the_link_to_all_places_stays_and_the_note_does_not(self):
        for home in (self.shared['index.html'], self.linked['index.html']):
            self.assertRegex(home, r'All \d+ places?</a>')
            self.assertNotIn('dm-note', home)
            self.assertNotIn('no map position', home)


class NoteTests(unittest.TestCase):
    def test_a_page_can_leave_the_note_off(self):
        m = site._drawn_map([{'name': 'Fairview', 'href': 'a.html', 'count': 3, 'lat': 39.6, 'lon': -95.1},
                             {'name': 'Easton', 'href': 'b.html', 'count': 1, 'lat': None, 'lon': None}])
        self.assertIn('no map position', str(_figures().drawn_map(m, 'x')))
        self.assertNotIn('no map position', str(_figures().drawn_map(m, 'x', note=False)))


if __name__ == '__main__':
    unittest.main()
