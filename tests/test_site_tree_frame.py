"""
test_site_tree_frame.py: the one frame every family tree on the site sits in
(vendor/fha-frame.js), on the Charts page, a person page and the
relationship page.

What a relative gets:
- A chart is held and moved like a map: drag it, zoom with Ctrl and the
  wheel or two fingers at the pointer, three buttons in the corner, never
  over a person. On a phone they are a strip across the foot of the screen
  while the chart is in view, which comes after the chart's last row.
- The page always scrolls past a chart: a plain wheel and one finger never
  catch on it. A sideways swipe on a chart never leaves the page, and one
  on the words goes back, as on any page.
- A drag never counts as a click. On the Charts page a click opens a small
  card beside the box ("Her page", "Start here"); elsewhere a box is a link.
- Names open at 14px and years at 12, and the Charts page's controls are
  short enough that the chart is on the first screen: one row on a desktop,
  boxes that line up on a phone.
- On Descendants a family folds away beside its couple, and "+ 14 below"
  says how many people a fold or the generations setting hides.
- On a phone the chart comes before the words about it. Descendants shows a
  couple together, and Pedigree and Fan a person and both parents on the first
  screen: the boxes are as wide, and the rings as thick, as the names need,
  and a long name goes on to a second line, never cut.
- Descendants prints on as many sheets as its names need to stay readable,
  each with the start person's name. A Pedigree's names print at 8 points on
  however many sheets the reader chose, and the orientation that looks
  pressed is the one that prints.
- The print preview shows every sheet of every chart, as it prints.
- By keyboard a chart is one Tab stop, and the arrow keys go box to box.
- After printing, or the print preview, the chart is as the reader left it.
"""

import importlib.util
import io
import json
import re
import shutil
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

_spec = importlib.util.spec_from_file_location('fha_site_tree_frame', ROOT / 'tools' / 'site.py')
site = importlib.util.module_from_spec(_spec)
sys.modules['fha_site_tree_frame'] = site
_spec.loader.exec_module(site)

from _cdp import Cdp  # noqa: E402
from example_site import example_site  # noqa: E402
from test_site_event_story_family_fixes import CHROME  # noqa: E402
from test_site_polish_charts import node  # noqa: E402

VENDOR = ROOT / 'tools' / 'templates' / 'vendor'
FRAME_JS = VENDOR / 'fha-frame.js'
CHARTS_JS = VENDOR / 'fha-charts.js'
HAS_NODE = shutil.which('node') is not None

THOMAS = 'p-de957bcda1'
BRADFORD = 'p-2b3c4d5e6f'
EDITH = 'p-5e6f7g8h9j'
CALVIN = 'p-fa7541e871'    # four generations down, a living wife is on his chart
IDA = 'p-agg57k0gwy'       # her page has the "Step-family" switch

SVG = "document.querySelector('.tree-frame svg.family-chart')"
BOX = "document.querySelector('.tree-frame-box')"


@unittest.skipUnless(HAS_NODE, 'node is not installed')
class FrameRulesTests(unittest.TestCase):

    def test_an_arrow_key_goes_to_the_nearest_box_that_way(self):
        # Two columns: the child on the left, the parents above and below on
        # the right, and one more under the child.
        got = node(FRAME_JS, """
            const b = [[0, 100, 100, 130], [150, 40, 250, 70], [150, 160, 250, 190], [0, 200, 100, 230]];
            out(['ArrowRight', 'ArrowDown', 'ArrowUp', 'ArrowLeft'].map(k => M.nearest(b, 0, k))
              .concat([M.nearest(b, 2, 'ArrowUp'), M.nearest(b, 1, 'ArrowLeft')]));""")
        self.assertEqual(got[0] in (1, 2), True)
        self.assertEqual(got[1:], [3, 1, -1, 1, 0])

    def test_left_and_right_go_to_the_one_beside_first(self):
        # Descendants: a husband, his wife and their mark; a row down and a
        # step in, their son, his wife and theirs.
        got = node(FRAME_JS, """
            const b = [[10, 10, 243, 52], [309, 10, 542, 52], [550, 16, 580, 46], [57, 66, 290, 108], [356, 66, 589, 108], [597, 72, 627, 102]];
            out([[0, 'ArrowRight'], [1, 'ArrowRight'], [2, 'ArrowLeft'], [1, 'ArrowLeft'], [3, 'ArrowRight'], [4, 'ArrowLeft'],
                 [0, 'ArrowDown'], [4, 'ArrowUp'], [3, 'ArrowLeft']].map(p => M.nearest(b, p[0], p[1])));""")
        self.assertEqual(got, [1, 2, 1, 0, 4, 3, 3, 1, 0])
        # A pedigree: the parents, before a distant ancestor in the same row.
        got = node(FRAME_JS, """
            const b = [[0, 100, 210, 142], [250, 40, 460, 82], [250, 160, 460, 202], [750, 100, 960, 142]];
            out([M.nearest(b, 0, 'ArrowRight'), M.nearest(b, 3, 'ArrowLeft')]);""")
        self.assertIn(got[0], (1, 2))
        self.assertIn(got[1], (1, 2))

    def test_zooming_out_never_zooms_in(self):
        # Fit takes a very wide chart below the least the buttons go to.
        got = node(FRAME_JS, 'out([M.step(0.1, 0.8), M.step(0.3, 0.5), M.step(3.9, 2), M.step(1, 1.25)]);')
        self.assertEqual(got, [0.1, 0.25, 4, 1.25])

    def test_a_chart_opens_with_names_at_least_14px(self):
        got = node(CHARTS_JS, 'out([M.MIN_NAME_PX, M.openScale(2000, 1000, 12), M.openScale(500, 1000, 12)]);')
        self.assertEqual(got[0], 14)
        self.assertAlmostEqual(got[1], 14 / 12)
        self.assertEqual(got[2], 1.4)

    PEOPLE = {
        'r': {'n': 'Ira Hartley', 's': 'm', 'y': '1876–1944', 'u': 'persons/r.html',
              'p': [['f', '', ''], ['m', '', '']], 'sp': [['w', '1900']]},
        'f': {'n': 'Hiram Hartley', 's': 'm', 'p': [['g', '', '']]},
        'm': {'n': 'Flora Webb', 's': 'f', 'p': [['gm', '', 'w']], 'u': 'persons/m.html'},
        'g': {'n': 'Gideon Hartley', 's': 'm', 'p': [['gg', '', '']]},
        'gg': {'n': 'Felix Hartley', 's': 'm', 'p': [['g3', '', '']]},
        'g3': {'n': 'Old Hartley', 's': '', 'p': [['g4', '', '']]},
        'g4': {'n': 'Older Hartley', 's': 'f'},
        'gm': {'n': 'Harriet Ford', 's': 'f'},
        'w': {'n': 'Grace Cole', 's': 'f'},
        'k': {'n': 'Jasper Hartley', 's': 'm', 'p': [['r', '', ''], ['w', '', '']]},
        'a': {'n': 'Arno Hartley', 's': 'm', 'p': [['r', 'adoptive', ''], ['w', 'adoptive', '']]},
        'x1': {'pv': 1, 'p': [['k', '', '']]},
    }

    def _card(self, key, kind='pedigree', root='r'):
        return node(CHARTS_JS, 'out(M.cardHtml({people: %s}, %s, {root: %s, type: %s, gen: 6, dates: true}));' % (
            json.dumps(self.PEOPLE), json.dumps(key), json.dumps(root), json.dumps(kind)))

    def test_the_card_says_who_it_is_and_offers_two_things(self):
        html = self._card('m')
        self.assertIn('Flora Webb', html)
        self.assertIn('Ira Hartley’s mother.', html)
        self.assertIn('href="persons/m.html">Her page</a>', html)
        self.assertIn('data-chart-reroot="m">Start here</button>', html)
        # A person with no page says so; the start person has nothing to start.
        self.assertIn('No page yet.', self._card('f'))
        root = self._card('r')
        self.assertIn('>His page</a>', root)
        self.assertIn('1876 to 1944.', root)
        self.assertNotIn('Start here</button>', root)
        self.assertIn('>Their page</a>', node(CHARTS_JS, "out(M.cardHtml({people: {q: {n: 'Q', u: 'q.html'}}}, 'q', "
                                                         "{root: 'q', type: 'fan', gen: 3}));"))

    def test_the_card_says_nothing_of_a_living_relative(self):
        html = self._card('x1', 'descendants')
        self.assertIn('Private', html)
        for word in ('Hartley', 'grand', 'href', 'Start here', 'x1'):
            self.assertNotIn(word, html)

    def test_a_relationship_is_said_only_on_sure_birth_ties(self):
        self.assertIn('Ira Hartley’s great-grandfather.', self._card('gg'))
        self.assertIn('Ira Hartley’s great-great-grandparent.', self._card('g3'))
        self.assertIn('Ira Hartley’s 3rd great-grandmother.', self._card('g4'))
        self.assertNotIn('Ira Hartley', self._card('gm'))    # rests on weak proof
        self.assertIn('Ira Hartley’s son.', self._card('k', 'descendants'))
        self.assertIn('Ira Hartley’s wife.', self._card('w', 'descendants'))
        self.assertNotIn('Ira Hartley', self._card('a', 'descendants'))    # adopted


@unittest.skipUnless(HAS_NODE, 'node is not installed')
class FoldRulesTests(unittest.TestCase):
    """What a folded family says it hides, on a family with the awkward
    parts: two cousins who married, a stepchild, an adopted child, a child
    with one parent known, a second marriage and living relatives."""

    PEOPLE = {
        'r': {'n': 'Ira Hartley', 's': 'm', 'sp': [['w', '1900'], ['w2', '1910']]},
        'w': {'n': 'Grace Cole', 's': 'f', 'sp': [['r', '1900']]},
        'w2': {'n': 'Rosa Marr', 's': 'f', 'sp': [['r', '1910']]},
        'nora': {'n': 'Nora Hartley', 'o': '1901', 'p': [['r', '', ''], ['w', '', '']]},
        'jas': {'n': 'Jasper Hartley', 'o': '1903', 'p': [['r', '', ''], ['w', '', '']], 'sp': [['hat', '1927']]},
        'hat': {'n': 'Hattie Webb', 's': 'f', 'sp': [['jas', '1927']]},
        'arno': {'n': 'Arno Hartley', 'o': '1912', 'p': [['r', 'adoptive', ''], ['w2', 'adoptive', '']]},
        'lena': {'n': 'Lena Ford', 'o': '1905', 'p': [['w2', '', ''], ['r', 'step', '']]},
        # Nora's son and Jasper's daughter married: one child between them.
        'paul': {'n': 'Paul Reed', 'o': '1930', 'p': [['nora', '', '']], 'sp': [['sara', '1958']]},
        'sara': {'n': 'Sara Hartley', 'o': '1932', 'p': [['jas', '', ''], ['hat', '', '']], 'sp': [['paul', '1958']]},
        'eth': {'n': 'Ethel Reed', 'o': '1960', 'p': [['paul', '', ''], ['sara', '', '']]},
        # Two living relatives; the second's child is in the data but the
        # chart draws nothing under a Private card.
        'x1': {'pv': 1, 'p': [['jas', '', ''], ['hat', '', '']]},
        'x2': {'pv': 1, 'p': [['x1', '', '']]},
    }

    def rows(self, gen=3, folds=None, root='r', people=None):
        return node(CHARTS_JS, """
            const s = {type: 'descendants', root: %s, gen: %d, dates: true, hide: false, folds: %s};
            const mark = f => f ? [f.id, f.open, f.count] : null;
            out(M.descendantRows({people: %s}, s).map(r => [r.kind, r.key, r.depth, r.again, mark(r.fold), r.beside ? r.beside.key : null,
              r.beside ? mark(r.beside.fold) : null]));""" % (
            json.dumps(root), gen, json.dumps(folds or {}), json.dumps(people or self.PEOPLE)))

    def folds_of(self, rows):
        return {m[0]: m[1:] for r in rows for m in (r[4], r[6]) if m}

    def test_a_folded_family_counts_each_person_once(self):
        # Fold Ira and Grace's family: Nora, Jasper, his wife Hattie, Paul and
        # Sara (each reached twice), Ethel, and one Private card. The card's
        # own child is never on the chart, so it is not in the count.
        got = self.folds_of(self.rows(folds={'r|w': False}))
        self.assertEqual(got['r|w'], [False, 7])
        # Arno (adopted) is Ira and Rosa's; the stepdaughter is not his line.
        self.assertEqual(self.folds_of(self.rows(folds={'r|w2': False}))['r|w2'], [False, 1])

    def test_a_husband_or_wife_without_children_is_in_the_count(self):
        # Nora's husband Otto has no child on record. He is beside her when
        # the family is open, so a fold that hides her hides him too.
        people = dict(self.PEOPLE, otto={'n': 'Otto Webb', 's': 'm', 'sp': [['nora', '1925']]})
        people['nora'] = dict(people['nora'], sp=[['otto', '1925']])
        drawn = {k for r in self.rows(gen=6, people=people) for k in (r[1], r[5]) if k}
        self.assertEqual(len(drawn - {'r', 'w', 'w2', 'arno'}), 8)
        self.assertEqual(self.folds_of(self.rows(folds={'r|w': False}, people=people))['r|w'], [False, 8])

    def test_the_count_is_who_the_open_chart_draws(self):
        # Open everything and count: the same people, by another road.
        rows = self.rows(gen=6)
        drawn = {k for r in rows for k in (r[1], r[5]) if k}
        self.assertEqual(len(drawn - {'r', 'w', 'w2', 'arno'}), 7)
        self.assertNotIn('x2', drawn)
        self.assertNotIn('lena', drawn)

    def test_where_the_generations_setting_cuts_a_line_it_says_so(self):
        got = self.folds_of(self.rows(gen=3))
        self.assertEqual(got['paul|sara'], [False, 1])
        self.assertEqual(got['hat|jas'][0], True)
        self.assertEqual(got['nora'][0], True)
        # A line that ends there says nothing.
        self.assertNotIn('arno', got)

    def test_opening_a_fold_shows_one_more_generation(self):
        rows = self.rows(gen=3, folds={'paul|sara': True})
        self.assertIn(['person', 'eth', 3, False, None, None, None], rows)
        rows = self.rows(gen=2, folds={'nora': True})
        self.assertEqual(self.folds_of(rows)['paul|sara'], [False, 1])

    def test_a_couple_shown_twice_has_one_mark(self):
        # Paul and Sara stand under Nora and again under Jasper.
        for gen in (3, 5):
            marks = [m[0] for r in self.rows(gen=gen) for m in (r[4], r[6]) if m]
            self.assertEqual(marks.count('paul|sara'), 1)

    def test_a_person_page_has_no_folds(self):
        rows = node(CHARTS_JS, """
            const s = {type: 'descendants', root: 'r', gen: 2, dates: true, hide: false};
            out(M.descendantRows({people: %s}, s).map(r => !!(r.fold || (r.beside && r.beside.fold))));""" % json.dumps(self.PEOPLE))
        self.assertNotIn(True, rows)

    def test_a_hidden_living_person_is_named_in_no_mark(self):
        svg = node(CHARTS_JS, """
            const s = M.initialState({people: %s, start: 'jas'}, '#start=jas&type=descendants&gen=3');
            s.root = 'jas'; s.hide = true; s.folds = {'hat|jas': false};
            out(M.draw({people: Object.assign(%s, {hat: {n: 'Hattie Webb', l: 1, sp: [['jas', '1927']]}})}, s).svg);""" % (
            json.dumps(self.PEOPLE), json.dumps(self.PEOPLE)))
        self.assertIn('Show the family of Jasper Hartley and a living relative, 4 people below', svg)
        self.assertNotIn('Hattie', svg)

    def test_descendants_opens_three_generations(self):
        got = node(CHARTS_JS, """
            const d = {people: {r: {n: 'Ira'}}, start: 'r', generations: 5};
            out(['#type=descendants', '#type=descendants&gen=5', '#type=pedigree'].map(h => M.initialState(d, h).gen));""")
        self.assertEqual(got, [3, 5, 5])

    def test_the_title_counts_the_generations_on_the_chart(self):
        got = node(CHARTS_JS, """
            const d = {people: %s}, s = {type: 'descendants', root: 'r', gen: 3, folds: {}};
            const first = M.chartTitle(d, s);
            s.folds = {'paul|sara': true}; const more = M.chartTitle(d, s);
            s.folds = {'r|w': false, 'r|w2': false}; out([first, more, M.chartTitle(d, s)]);""" % json.dumps(self.PEOPLE))
        self.assertEqual(got, ['Descendants of Ira Hartley, 3 generations', 'Descendants of Ira Hartley, 4 generations',
                               'Descendants of Ira Hartley, 1 generation'])


LONG_NAMES = ('Bartholomew Maximilian Hartley-Wickstead', 'Wilhelmina Alexandrina Featherstonehaugh',
              'Zoë Ångström-Łukasiewicz', 'Søren Þorvaldur Gębicki', 'Constance Willoughby (Mrs Marmaduke Webb)')


def _long_names() -> dict:
    """A family of long names, three generations of couples: accents, a
    marriage year in several words, an adopted child, a living one."""
    a, b, c, d, e = LONG_NAMES
    return {'r': {'n': a, 'y': 'b. abt. 1840, d. 1903', 's': 'm', 'sp': [['w', 'about 1898']]},
            'w': {'n': b, 'y': '1851–1919', 's': 'f'},
            'k': {'n': c, 'y': '1899–1980', 'o': '1899', 's': 'f', 'p': [['r', 'adoptive', ''], ['w', 'adoptive', '']], 'sp': [['h', 'before 1925']]},
            'h': {'n': d, 's': 'm'},
            'x1': {'pv': 1, 'p': [['r', '', ''], ['w', '', '']]},
            'g': {'n': 'Ida Webb', 'y': '1926–1990', 's': 'f', 'p': [['k', '', ''], ['h', '', '']], 'sp': [['m', '1950']]},
            'm': {'n': e, 's': 'f'}}


def _said(svg: str) -> dict:
    """What each box says, its lines read as one: {key: (name, years)}."""
    out = {}
    for key, body in re.findall(r'<(?:g|a)[^>]*? data-id="([^"]+)"[^>]*>(<rect.*?)</(?:g|a)>', svg):
        texts = [re.sub(r'<[^>]+>', '', t) for t in re.findall(r'<text.*?</text>', body)]
        out[key] = (texts[0], texts[1] if len(texts) > 1 else '')
    return out


def _boxes(svg: str) -> dict:
    """Where each box is: {key: (left, top, width, height)}."""
    return {m[0]: tuple(map(float, m[1:])) for m in re.findall(
        r'data-id="([^"]+)"[^>]*><rect x="([-\d.]+)" y="([-\d.]+)" width="([\d.]+)" height="([\d.]+)"', svg)}


@unittest.skipUnless(HAS_NODE, 'node is not installed')
class DescendantsNamesTests(unittest.TestCase):

    def draw(self, room=None, people=None, **state):
        s = {'type': 'descendants', 'root': 'r', 'gen': 3, 'dates': True, 'hide': False, 'shade': True, 'folds': {}, 'room': room}
        s.update(state)
        return node(CHARTS_JS, 'out(M.draw({people: %s}, %s).svg);' % (json.dumps(people or _long_names()), json.dumps(s)))

    boxes = staticmethod(_boxes)

    def test_no_name_is_cut_on_a_phone_or_a_desktop(self):
        want = {k: p.get('n', 'Private') for k, p in _long_names().items()}
        want['k'] += ' (adopted)'
        for room in (240, 274, 300, 540, 902, None):
            with self.subTest(room=room):
                svg = self.draw(room)
                self.assertNotIn('…', svg)
                said = _said(svg)
                self.assertEqual({k: v[0] for k, v in said.items()}, want)
                self.assertEqual(said['r'][1], 'born about 1840, died 1903')

    def test_on_a_phone_every_couple_fits_the_screen(self):
        # 300: the chart's frame on a phone 390 pixels wide, names at 14px.
        people = _long_names()
        people['w']['n'] = 'Wilhelmina Alexandrina Hartley'
        people['r']['n'] = 'Bartholomew Maximilian Wickstead'
        people['k']['n'] = 'Margaret Eleanor Josephine Hartley'
        for room in (300, 274):
            at = self.boxes(self.draw(room, people))
            for a, b in (('r', 'w'), ('k', 'h'), ('g', 'm')):
                self.assertEqual(at[a][1], at[b][1])
                if room == 300 or a == 'r':
                    self.assertLessEqual(at[b][0] + at[b][2], room)
            self.assertLessEqual(max(b[2] for b in at.values()), 137)       # 160px
        # One very long word widens the boxes, and the couple is still on the screen.
        at = self.boxes(self.draw(300))
        self.assertLessEqual(at['w'][0] + at['w'][2], 300)
        self.assertLessEqual(at['r'][2], 137)

    def test_short_names_take_narrow_boxes_on_a_phone(self):
        people = {'r': {'n': 'Ira Cole', 'sp': [['w', '1900']]}, 'w': {'n': 'Ida Marr'}, 'k': {'n': 'Una Cole', 'p': [['r', '', ''], ['w', '', '']]}}
        self.assertEqual({b[2] for b in self.boxes(self.draw(300, people)).values()}, {96})

    def test_a_row_is_as_tall_as_its_longest_name_needs(self):
        for room in (300, None):
            at = self.boxes(self.draw(room))
            rows = sorted({(y, tall) for _x, y, _wide, tall in at.values()})
            self.assertEqual(at['x1'][3], 36)
            for (y, tall), (below, _) in zip(rows, rows[1:]):
                self.assertGreaterEqual(below, y + tall + 12)
        self.assertGreater(self.boxes(self.draw(300))['r'][3], 60)

    def test_short_names_leave_a_desktop_chart_as_it_was(self):
        people = {'r': {'n': 'Ira Hartley', 'sp': [['w', '1900']]}, 'w': {'n': 'Grace Cole'},
                  'k': {'n': 'Jasper Hartley', 'p': [['r', '', ''], ['w', '', '']]}}
        self.assertEqual(self.boxes(self.draw(902, people)), {'r': (10, 10, 200, 36), 'w': (266, 10, 200, 36), 'k': (50, 58, 200, 36)})


def _ancestors(names=LONG_NAMES, gens=4) -> dict:
    """A person and `gens - 1` full generations above, each the parent of the
    one with half their number, taking `names` in turn."""
    return {f'a{n}': {'n': names[n % len(names)], 'y': '1876–1944', 's': 'f' if n % 2 else 'm',
                      'p': [[f'a{2 * n}', '', ''], [f'a{2 * n + 1}', '', '']] if 2 * n < 2 ** gens else []}
            for n in range(1, 2 ** gens)}


@unittest.skipUnless(HAS_NODE, 'node is not installed')
class PhonePedigreeTests(unittest.TestCase):

    def draw(self, people, room=300, paper=None, **state):
        s = {'type': 'pedigree', 'root': 'a1', 'gen': 3, 'dates': True, 'hide': False, 'walls': True, 'room': room}
        s.update(state)
        return node(CHARTS_JS, 'out(M.pedigreeSvg({people: %s}, %s, {}, %s));' % (json.dumps(people), json.dumps(s), json.dumps(paper)))

    def test_a_person_and_both_parents_fit_the_screen_with_their_whole_names(self):
        # 300 and 277: the frame on phones 390 and 360 pixels wide, names at 14px.
        people = _ancestors()
        for room in (300, 277):
            for gen in (3, 4):
                with self.subTest(room=room, gen=gen):
                    svg = self.draw(people, room, gen=gen)
                    self.assertEqual({k: v[0] for k, v in _said(svg).items()}, {f'a{n}': people[f'a{n}']['n'] for n in range(1, 2 ** gen)})
                    self.assertNotIn('…', svg)
                    at = _boxes(svg)
                    for key in ('a1', 'a2', 'a3'):
                        self.assertGreaterEqual(at[key][0], 0)
                        self.assertLessEqual(at[key][0] + at[key][2], room)

    def test_short_names_leave_room_for_the_grandparents(self):
        at = _boxes(self.draw(_ancestors(['Ida Marr', 'Ira Cole'])))
        self.assertEqual({b[2] for b in at.values()}, {96})
        self.assertLess(at['a4'][0], 230)

    def test_boxes_stand_clear_and_each_person_between_the_parents(self):
        # The second family's boxes are of every height, some taller than
        # the parents they stand between.
        uneven = {'a1': {'n': 'Ida Marr', 'p': [['a2', '', ''], ['a3', '', '']]},
                  'a2': {'n': f'{LONG_NAMES[1]} Margaretha Josephine {LONG_NAMES[0]}', 'y': '1876–1944', 's': 'm', 'p': [['a4', '', ''], ['a5', '', '']]},
                  'a3': {'n': LONG_NAMES[1], 's': 'f', 'p': [['a6', '', '']]}, 'a4': {'n': 'Li', 's': 'm'},
                  'a5': {'n': f'Margaretha {LONG_NAMES[1]}', 'y': '1851–1919', 's': 'f'}, 'a6': {'n': 'Jo', 's': 'm'}}
        for people, walls in ((_ancestors(gens=5), True), (uneven, False)):
            svg = self.draw(people, gen=5, walls=walls)
            at = _boxes(svg)
            self.assertEqual(set(at), set(people))
            mid = {k: b[1] + b[3] / 2 for k, b in at.items()}
            for key, p in people.items():
                if p.get('p'):
                    self.assertAlmostEqual(mid[key], sum(mid[t[0]] for t in p['p']) / len(p['p']), delta=0.2)
            columns = {}
            for left, top, _wide, tall in at.values():
                columns.setdefault(left, []).append((top, top + tall))
            _, _, wide, high = map(float, re.search(r'viewBox="([^"]+)"', svg).group(1).split())
            self.assertGreater(wide, max(b[0] + b[2] for b in at.values()))
            for column in columns.values():
                column.sort()
                self.assertGreaterEqual(column[0][0], 0)
                self.assertLessEqual(column[-1][1], high)
                for (_, end), (top, _) in zip(column, column[1:]):
                    self.assertGreaterEqual(top - end, 7.9)

    def test_paper_and_a_wide_screen_keep_the_usual_boxes(self):
        people = _ancestors()
        self.assertEqual(self.draw(people, room=902), self.draw(people, room=None))
        self.assertEqual(self.draw(people, room=300, paper={'paper': True}), self.draw(people, room=None, paper={'paper': True}))


@unittest.skipUnless(HAS_NODE, 'node is not installed')
class PhoneFanTests(unittest.TestCase):

    def draw(self, people, room=300, wide=False, **state):
        """The fan's height, its type sizes and what each person's cell says."""
        s = {'type': 'fan', 'root': 'a1', 'gen': 3, 'dates': True, 'hide': False, 'shade': True, 'walls': True, 'room': room}
        s.update(state)
        svg = node(CHARTS_JS, 'out(M.draw({people: %s}, %s, %s).svg);' % (json.dumps(people), json.dumps(s), json.dumps(wide)))
        said = {}
        for key, body in re.findall(r'data-id="(a\d+)"[^>]*>(.*?)</g>', svg):
            lines = re.findall(r'<(?:tspan|text class="chart-years"|text x)[^>]*>([^<]+)<', body)
            said[key] = ' '.join(lines)
        return float(re.search(r'viewBox="0 0 \S+ (\S+)"', svg).group(1)), sorted(re.findall(r'font-size="([\d.]+)"', svg)), said, svg

    def test_its_rings_are_only_as_thick_as_the_names_need(self):
        # The start person, at the foot, was under a phone's first screen.
        for names in (['Ida Marr', 'Ira Cole'], ['Hiram Hartley', 'Harriet Josephine Webb', 'Calvin George Hartley', 'Edith Webb']):
            people = _ancestors(names, gens=3)
            usual, phone = self.draw(people, room=None), self.draw(people)
            with self.subTest(names=names):
                self.assertLess(phone[0], usual[0] - 28)
                self.assertEqual(phone[1], usual[1], 'the same sizes of type')
                self.assertEqual(phone[2], {k: f"{p['n']} 1876 to 1944" for k, p in people.items()})

    def test_a_name_never_loses_a_letter_to_a_thinner_ring(self):
        # A name too long for even the usual ring keeps that ring; the other
        # ring is still only as thick as its own names need.
        people = _ancestors(['Ida Marr', 'Ira Cole'], gens=3)
        for key in ('a2', 'a3'):
            people[key]['n'] = 'Bartholomew Maximilian Hartley-Wickstead'
        usual, phone = self.draw(people, room=None), self.draw(people)
        self.assertIn('…', usual[2]['a2'])
        self.assertEqual(phone[2], usual[2])
        self.assertLess(phone[0], usual[0] - 28)
        people = _ancestors(['Bartholomew Maximilian Hartley-Wickstead'], gens=3)
        self.assertEqual(self.draw(people)[2], self.draw(people, room=None)[2])

    def test_paper_a_wide_screen_and_more_generations_have_the_usual_rings(self):
        people = _ancestors(['Ida Marr', 'Ira Cole'], gens=4)
        usual = self.draw(people, room=None)
        self.assertEqual(self.draw(people, room=902)[3], usual[3])
        self.assertEqual(self.draw(people, room=300, wide=True)[3], usual[3])
        self.assertEqual(self.draw(people, gen=4)[3], self.draw(people, room=None, gen=4)[3])


def _narrowing(rows=14) -> dict:
    """Six generations of which the last has only `rows` people."""
    people = _ancestors(gens=6)
    gone = [f'a{n}' for n in range(32 + rows, 64)]
    for key in gone:
        del people[key]
    for p in people.values():
        p['p'] = [t for t in p['p'] if t[0] in people]
    return people


@unittest.skipUnless(HAS_NODE, 'node is not installed')
class PrintedPedigreeTests(unittest.TestCase):

    def test_names_print_at_8_points_on_however_many_sheets_the_reader_chose(self):
        # Two pages side by side drew six generations at 3 to 7 points, when
        # the one page the reader had turned down would have had 8.
        for people, gens in ((_ancestors(), 4), (_ancestors(gens=5), 5), (_ancestors(gens=6), 6), (_narrowing(), 6)):
            asked = [{'type': 'pedigree', 'root': 'a1', 'gen': gens, 'dates': True, 'hide': False, 'shade': True, 'walls': False,
                      'paper': paper, 'orient': way, 'tiles': tiles}
                     for paper in ('letter', 'a4', 'tabloid', 'a3') for way in ('landscape', 'portrait') for tiles in (1, 2, 4)]
            got = node(CHARTS_JS, """out(%s.map(function (s) { var p = M.paperPlan({people: %s}, s);
                return [p.pages.length, Math.min(...p.pages.map(g => M.paperScale(g.svg, s.paper, p.orient))) * 12 * 0.75]; }));"""
                       % (json.dumps(asked), json.dumps(people)))
            for s, (sheets, points) in zip(asked, got):
                with self.subTest(people=len(people), paper=s['paper'], way=s['orient'], tiles=s['tiles']):
                    self.assertGreaterEqual(points, 7.99)
                    self.assertEqual(sheets, 2 if s['tiles'] == 1 and s['paper'] in ('letter', 'a4') and gens == 6 else s['tiles'])


def _big_family() -> dict:
    """Ira Hartley with two wives; by the second, twenty children, each with
    a wife and two children of their own; one of the wives is living."""
    people = {'r': {'n': 'Ira Hartley', 'y': '1876–1944', 's': 'm', 'sp': [['w', '1900'], ['w2', '1910']]},
              'w': {'n': 'Grace Cole', 's': 'f'}, 'w2': {'n': 'Rosa Marr', 's': 'f'},
              'g': {'n': 'Jasper Hartley', 'p': [['r', '', ''], ['w', '', '']]},
              'x1': {'pv': 1}}
    for i in range(20):
        wife = 'x1' if i == 0 else f's{i}'
        people[f'k{i:02}'] = {'n': f'Bartholomew Hartley {i}', 'y': '1911–1980', 'o': f'19{11 + i}', 's': 'm',
                              'p': [['r', '', ''], ['w2', '', '']], 'sp': [[wife, '']]}
        if i:
            people[wife] = {'n': f'Harriet Webb {i}', 's': 'f'}
        for j in range(2):
            people[f'k{i:02}c{j}'] = {'n': f'Child {i} {j}', 'p': [[f'k{i:02}', '', ''], [wife, '', '']]}
    return people


@unittest.skipUnless(HAS_NODE, 'node is not installed')
class PrintedDescendantsTests(unittest.TestCase):

    def plan(self, people=None, **state):
        s = {'type': 'descendants', 'root': 'r', 'gen': 3, 'dates': True, 'hide': False, 'shade': True, 'folds': {},
             'paper': 'letter', 'orient': 'landscape', 'turned': False}
        s.update(state)
        return node(CHARTS_JS, 'out(M.descendantsPages({people: %s}, %s));' % (
            json.dumps(people or _big_family()), json.dumps(s)))

    def rows_on(self, page):
        return [(m[0], float(m[1]), float(m[2])) for m in re.findall(
            r'data-id="([^"]+)"[^>]*><rect x="[-\d.]+" y="([-\d.]+)" width="[\d.]+" height="([\d.]+)"', page['svg'])]

    def test_names_never_print_under_8_points(self):
        for paper in ('letter', 'a4', 'tabloid', 'a3'):
            for turned, orient in ((False, 'landscape'), (True, 'landscape'), (True, 'portrait')):
                with self.subTest(paper=paper, orient=orient, turned=turned):
                    plan = self.plan(paper=paper, orient=orient, turned=turned)
                    self.assertGreaterEqual(plan['scale'] * 12 * 0.75, 8)
                    if turned:
                        self.assertEqual(plan['orient'], orient)
                    for page in plan['pages']:
                        self.assertLessEqual(page['share'], 1.0001)

    def test_a_long_chart_is_cut_between_rows_and_loses_nobody(self):
        plan = self.plan()
        self.assertGreater(len(plan['pages']), 2)
        self.assertEqual(plan['orient'], 'portrait')
        seen = []
        for page in plan['pages']:
            _, top, _, height = map(float, re.search(r'viewBox="([^"]+)"', page['svg']).group(1).split())
            boxes = self.rows_on(page)
            for _key, y, tall in boxes:
                self.assertGreaterEqual(y, top)
                self.assertLessEqual(y + tall, top + height)
            seen += boxes
        whole = self.rows_on({'svg': node(CHARTS_JS, """out(M.draw({people: %s}, {type: 'descendants', root: 'r', gen: 3, dates: true}).svg);"""
                                          % json.dumps(_big_family()))})
        self.assertEqual(sorted(seen), sorted(whole))

    def test_each_page_says_whose_chart_and_whose_family_it_is(self):
        pages = self.plan()['pages']
        self.assertEqual(pages[0]['title'], 'Descendants of Ira Hartley, 3 generations')
        self.assertEqual(pages[0]['note'], '')
        for page in pages[1:]:
            self.assertEqual(page['title'], 'Descendants of Ira Hartley, continued')
            self.assertRegex(page['note'], r'^Children of (Ira Hartley and Rosa Marr, continued|'
                                           r'Bartholomew Hartley \d+ and (Harriet Webb \d+|a living relative)(, continued)?)$')

    def test_a_page_that_starts_on_a_later_marriage_says_so(self):
        # Seventeen children by the first wife fill the page to her row.
        people = {'r': {'n': 'Ira Hartley', 'y': '1876–1944', 's': 'm', 'sp': [['w', '1900'], ['w2', '1910']]},
                  'w': {'n': 'Grace Cole'}, 'w2': {'n': 'Rosa Marr'},
                  'z': {'n': 'Last Hartley', 'p': [['r', '', ''], ['w2', '', '']]}}
        notes = []
        for n in range(12, 24):
            more = dict(people, **{f'k{i:02}': {'n': f'Child {i}', 'p': [['r', '', ''], ['w', '', '']]} for i in range(n)})
            notes += [p['note'] for p in self.plan(more, turned=True, orient='landscape')['pages']]
        self.assertIn('Ira Hartley, 1876 to 1944, his marriages continued', notes)

    def test_no_printed_name_is_cut_however_long_or_deep(self):
        # Seven generations of long names: the steps and the boxes narrow to
        # keep the type at 8 points, and the names take more lines instead.
        people = {'r': {'n': LONG_NAMES[0], 'sp': [['s0', '']]}, 's0': {'n': LONG_NAMES[1]}}
        for i in range(1, 7):
            up = 'r' if i == 1 else f'k{i - 1}'
            people[f'k{i}'] = {'n': f'{LONG_NAMES[0]} {i}', 'p': [[up, '', ''], [f's{i - 1}', '', '']], 'sp': [[f's{i}', '']]}
            people[f's{i}'] = {'n': f'{LONG_NAMES[1]} {i}'}
        for turned, orient in ((False, 'landscape'), (True, 'portrait')):
            plan = self.plan(people, gen=7, turned=turned, orient=orient)
            self.assertGreaterEqual(plan['scale'] * 12 * 0.75, 8)
            said = {}
            for page in plan['pages']:
                self.assertNotIn('…', page['svg'])
                self.assertLessEqual(page['share'], 1.0001)
                said.update(_said(page['svg']))
            self.assertEqual({k: v[0] for k, v in said.items()}, {k: p['n'] for k, p in people.items()})

    def test_a_small_family_prints_on_one_sheet(self):
        self.assertEqual(len(self.plan(gen=1)['pages']), 1)

    def test_paper_has_the_counts_and_no_buttons(self):
        page = self.plan(gen=2)['pages'][0]['svg']
        self.assertIn('+ 2 below', page)
        for word in ('role="button"', 'tabindex', 'chart-fold-open', 'href'):
            self.assertNotIn(word, page)


@unittest.skipUnless(CHROME, 'Chrome is not installed')
class TreeFrameTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.out, _ = example_site(site)

    PHONES = ((390, 844), (360, 800))
    # The same two with the browser's own bars on the screen.
    BARS = ((390, 664), (360, 640))

    def tab(self, page, phone=False, width=1440, height=900):
        """`page`, its tree drawn, in a window or on a phone (True, or its size)."""
        cdp = Cdp(CHROME, width, height, shared=True)
        self.addCleanup(cdp.close)
        if phone:
            cdp.phone(*(self.PHONES[0] if phone is True else phone))
        path, _, frag = page.partition('#')
        cdp.open((self.out / path).as_uri() + ('#' + frag if frag else ''))
        cdp.wait_for(f'!!{SVG}', 30, 'the tree to be drawn')
        cdp.frames(12)     # past the settling of a resize
        return cdp

    def where(self, cdp, sel):
        """The middle of the first `sel` on the screen."""
        return cdp.value(f"(function () {{ var r = document.querySelector({json.dumps(sel)}).getBoundingClientRect();"
                         " return [r.left + r.width / 2, r.top + r.height / 2]; })()")

    def mouse(self, cdp, kind, x, y, **more):
        cdp.send('Input.dispatchMouseEvent', type=kind, x=x, y=y, **more)

    def click(self, cdp, x, y):
        self.mouse(cdp, 'mousePressed', x, y, button='left', buttons=1, clickCount=1)
        self.mouse(cdp, 'mouseReleased', x, y, button='left', buttons=0, clickCount=1)

    def drag(self, cdp, x, y, dx, dy):
        self.mouse(cdp, 'mousePressed', x, y, button='left', buttons=1, clickCount=1)
        for i in range(1, 6):
            self.mouse(cdp, 'mouseMoved', x + dx * i / 5, y + dy * i / 5, button='left', buttons=1)
        self.mouse(cdp, 'mouseReleased', x + dx, y + dy, button='left', buttons=0, clickCount=1)
        cdp.frames(2)

    def key(self, cdp, name):
        code = {'Tab': 9, 'Enter': 13, 'Escape': 27, 'ArrowRight': 39, 'ArrowLeft': 37, 'ArrowDown': 40, 'ArrowUp': 38}[name]
        more = {'text': '\r'} if name == 'Enter' else {}
        cdp.send('Input.dispatchKeyEvent', type='keyDown', key=name, code=name, windowsVirtualKeyCode=code, **more)
        cdp.send('Input.dispatchKeyEvent', type='keyUp', key=name, code=name, windowsVirtualKeyCode=code)
        cdp.frames(2)

    PAGES = (f'charts.html#start={BRADFORD}&type=pedigree&gen=5', f'charts.html#start={BRADFORD}&type=fan&gen=5',
             'charts.html#start=p-075114a0f8&type=descendants', f'persons/{THOMAS}.html',
             f'related.html#a={EDITH}&b=p-075114a0f8')

    def test_names_open_at_14px_and_years_at_12(self):
        for page in self.PAGES:
            for phone in (False, True):
                with self.subTest(page=page, phone=phone):
                    cdp = self.tab(page, phone)
                    got = cdp.value(f"""(function () {{
                        var svg = {SVG}, scale = svg.getBoundingClientRect().width / svg.getAttribute('viewBox').split(' ')[2];
                        var names = [], years = [];
                        svg.querySelectorAll('.chart-node text').forEach(function (t) {{
                          var spans = t.querySelectorAll('tspan');
                          (spans.length ? spans : [t]).forEach(function (s) {{
                            var size = parseFloat(getComputedStyle(s).fontSize) * scale;
                            (s.classList.contains('chart-years') ? years : names).push(size);
                          }});
                        }});
                        return [Math.min.apply(null, names), Math.min.apply(null, years)]; }})()""")
                    self.assertGreaterEqual(got[0], 13.95)
                    self.assertGreaterEqual(got[1], 11.95)

    def test_a_plain_wheel_scrolls_the_page_and_ctrl_wheel_zooms_at_the_pointer(self):
        for page in self.PAGES:
            with self.subTest(page=page):
                cdp = self.tab(page)
                cdp.value(f"{BOX}.scrollIntoView()")
                cdp.value('window.scrollBy(0, -200)')
                cdp.frames(3)
                x, y = self.where(cdp, '.tree-frame svg .chart-root, .tree-frame svg .chart-hub')
                before = cdp.value(f'[scrollY, {SVG}.getBoundingClientRect().width]')
                self.mouse(cdp, 'mouseWheel', x, y, deltaX=0, deltaY=100)
                cdp.wait_for(f'scrollY !== {before[0]}', 5, 'the page to scroll')
                self.assertEqual(cdp.value(f'{SVG}.getBoundingClientRect().width'), before[1])
                cdp.frames(30)
                x, y = self.where(cdp, '.tree-frame svg .chart-root, .tree-frame svg .chart-hub')
                self.mouse(cdp, 'mouseWheel', x, y, deltaX=0, deltaY=-100, modifiers=2)
                cdp.wait_for(f'{SVG}.getBoundingClientRect().width > {before[1]} * 1.2', 5, 'the chart to zoom')
                # (A chart that still fits its frame stays in the middle of it.)
                if cdp.value(f'{BOX}.scrollWidth <= {BOX}.clientWidth'):
                    continue
                x2, y2 = self.where(cdp, '.tree-frame svg .chart-root, .tree-frame svg .chart-hub')
                self.assertLess(abs(x2 - x) + abs(y2 - y), 6, 'the box under the pointer moved')

    # The middle of a box well inside the frame and the window.
    HOLD = f"""(function () {{ var b = {BOX}.getBoundingClientRect(), hit = null;
        {SVG}.querySelectorAll('a.chart-node').forEach(function (a) {{
          var r = a.getBoundingClientRect(), x = r.left + r.width / 2, y = r.top + r.height / 2;
          if (!hit && x > b.left + 150 && x < b.right - 150 && y > Math.max(b.top, 0) && y < Math.min(b.bottom, innerHeight)
              && a.contains(document.elementFromPoint(x, y))) hit = [x, y];
        }});
        return hit; }})()"""

    def test_a_drag_moves_the_chart_and_is_never_a_click(self):
        for page in (self.PAGES[0], self.PAGES[3]):
            with self.subTest(page=page):
                cdp = self.tab(page)
                cdp.value(f"{BOX}.scrollIntoView({{block: 'center'}})")
                for _ in range(3):
                    cdp.value("document.querySelector('[data-chart-zoom=\"in\"]').click()")
                link = cdp.wait_for(self.HOLD, 5, 'a box to take hold of')
                at = cdp.value(f'[{SVG}.getBoundingClientRect().left, location.href]')
                room = cdp.value(f'[{BOX}.scrollLeft, {BOX}.scrollWidth - {BOX}.clientWidth - {BOX}.scrollLeft]')
                dx = -100 if room[1] > room[0] else 100
                self.assertGreater(max(room), 100)
                self.drag(cdp, link[0], link[1], dx, 0)
                got = cdp.value(f"[{SVG}.getBoundingClientRect().left, location.href, !document.querySelector('.chart-card:not([hidden])')]")
                self.assertAlmostEqual(got[0] - at[0], dx, delta=2)
                self.assertEqual(got[1], at[1], 'the drag opened a page')
                self.assertTrue(got[2], 'the drag opened a card')
                # A click there is still a click: a card on the Charts page,
                # the person's page elsewhere.
                self.click(cdp, link[0] + dx, link[1])
                if page.startswith('charts'):
                    cdp.wait_for("!!document.querySelector('.chart-card:not([hidden])')", 5, 'the card')
                else:
                    cdp.wait_for(f'location.href !== {json.dumps(at[1])}', 10, "the person's page")

    CARD = "!!document.querySelector('.chart-card:not([hidden])')"

    def zoom_in(self, cdp, times=2):
        for _ in range(times):
            cdp.value("document.querySelector('[data-chart-zoom=\"in\"]').click()")
        cdp.frames(2)

    def test_a_press_that_shakes_a_little_is_still_a_press(self):
        # An unsteady hand moves the mouse a few pixels while it presses:
        # that opens the card. A pull of 8 pixels moves the chart.
        cdp = self.tab(self.PAGES[0])
        cdp.value(f"{BOX}.scrollIntoView({{block: 'center'}})")
        self.zoom_in(cdp)
        x, y = cdp.wait_for(self.HOLD, 5, 'a box to take hold of')
        left = f'{SVG}.getBoundingClientRect().left'
        at = cdp.value(left)
        self.drag(cdp, x, y, 3, 2)
        self.assertEqual(cdp.value(f'[{self.CARD}, {left}]'), [True, at])
        self.key(cdp, 'Escape')
        way = 8 if cdp.value(f'{BOX}.scrollLeft') > 8 else -8
        self.drag(cdp, x, y, way, 0)
        shut, now = cdp.value(f'[!{self.CARD}, {left}]')
        self.assertTrue(shut, 'the drag opened a card')
        self.assertAlmostEqual(now - at, way, delta=1)

    def test_ctrl_and_a_click_is_left_to_the_browser(self):
        # It opens the person's page in a new tab, as on any link: no card.
        cdp = self.tab(self.PAGES[0])
        for key in ('ctrlKey', 'metaKey', 'shiftKey', None):
            with self.subTest(key=key):
                got = cdp.value("""(function (key) {
                    var left = false, how = {bubbles: true, cancelable: true, detail: 1};
                    function end(e) { left = !e.defaultPrevented; e.preventDefault(); }
                    window.addEventListener('click', end);
                    if (key) how[key] = true;
                    document.querySelector('.chart-root').dispatchEvent(new MouseEvent('click', how));
                    window.removeEventListener('click', end);
                    return [left, document.querySelector('.chart-card').hidden]; })(%s)""" % json.dumps(key))
                self.assertEqual(got, [bool(key)] * 2)

    def test_an_option_keeps_the_zoom_and_the_place(self):
        root = "document.querySelector('.tree-frame .chart-root, .tree-frame .chart-hub')"
        look = (f"(function () {{ var s = {SVG}, r = {root}.getBoundingClientRect(); return ["
                "s.getBoundingClientRect().width / s.getAttribute('viewBox').split(' ')[2], r.left, r.top]; })()")
        cases = [(f'charts.html#start={BRADFORD}&type={kind}', False, f'[data-chart-opt="{opt}"]')
                 for kind in ('fan', 'pedigree', 'descendants') for opt in ('shade', 'dates')]
        for page, phone, option in cases + [(f'persons/{IDA}.html', True, '[data-ptree-step]')]:
            with self.subTest(page=page, option=option):
                cdp = self.tab(page, phone)
                cdp.value(f"{BOX}.scrollIntoView({{block: 'center'}})")
                opened = cdp.value(look)[0]
                self.zoom_in(cdp)
                cdp.value(f'{BOX}.scrollLeft += 25; {BOX}.scrollTop += 15')
                before = cdp.value(look)
                self.assertGreater(before[0], opened * 1.3)
                drawing = cdp.value(f'{SVG}.outerHTML')
                cdp.value(f"document.querySelector('{option}').click()")
                cdp.frames(3)
                self.assertNotEqual(cdp.value(f'{SVG}.outerHTML'), drawing, 'the option changed nothing')
                after = cdp.value(look)
                self.assertAlmostEqual(after[0], before[0], delta=0.01)
                self.assertAlmostEqual(after[1], before[1], delta=2)
                self.assertAlmostEqual(after[2], before[2], delta=2)

    def test_the_card_sits_beside_its_box_and_starts_the_chart_there(self):
        for phone in (False, True):
            with self.subTest(phone=phone):
                cdp = self.tab(self.PAGES[0], phone)
                cdp.value(f"{BOX}.scrollIntoView()")
                cdp.frames(3)
                x, y = self.where(cdp, '.chart-root')
                self.click(cdp, x, y)
                got = cdp.value("""(function () {
                    var c = document.querySelector('.chart-card'), r = c.getBoundingClientRect(),
                        b = document.querySelector('.chart-selected').getBoundingClientRect();
                    return {gap: Math.min(Math.abs(r.top - b.bottom), Math.abs(b.top - r.bottom)), left: r.left, right: r.right,
                            top: r.top, bottom: r.bottom, wide: innerWidth, high: innerHeight, words: c.textContent}; })()""")
                self.assertLess(got['gap'], 12)
                self.assertGreaterEqual(got['left'], 0)
                self.assertLessEqual(got['right'], got['wide'])
                self.assertGreaterEqual(got['top'], 0)
                self.assertLessEqual(got['bottom'], got['high'])
                self.assertIn('His page', got['words'])
                # A click elsewhere shuts it.
                self.click(cdp, 5, 5)
                self.assertTrue(cdp.value("document.querySelector('.chart-card').hidden"))
                cdp.value("(function () { var a = document.querySelectorAll('.tree-frame a.chart-node:not(.chart-root)')[0];"
                          " a.dispatchEvent(new MouseEvent('click', {bubbles: true, cancelable: true, detail: 1})); })()")
                want = cdp.value("document.querySelector('[data-chart-reroot]').getAttribute('data-chart-reroot')")
                cdp.value("document.querySelector('[data-chart-reroot]').click()")
                cdp.wait_for(f"document.querySelector('.chart-root').getAttribute('data-id') === '{want}'", 5,
                             'the chart to start from the chosen person')

    def test_on_a_phone_a_low_box_has_its_card_over_it_clear_of_the_buttons(self):
        cdp = self.tab(f'charts.html#start={self.FELIX}&type=descendants', phone=True)
        box, card = 'window.low', "document.querySelector('.chart-card')"
        choose = f"{box}.dispatchEvent(new MouseEvent('click', {{bubbles: true, cancelable: true, detail: 1}}))"
        cdp.value(f"{box} = [...{SVG}.querySelectorAll('.chart-node')].find(n => n.getBoundingClientRect().top > innerHeight - 200); 1")
        cdp.value(choose)
        # So low that the card fits under its box only by lying over the buttons.
        cdp.value(f'window.scrollBy(0, {box}.getBoundingClientRect().bottom + {card}.offsetHeight + 28 - innerHeight)')
        cdp.frames(2)
        cdp.value(choose)
        cdp.value(choose)
        self.assertFalse(cdp.value(f'{card}.hidden'))
        self.assertGreater(cdp.value(f'{box}.getBoundingClientRect().top - {card}.getBoundingClientRect().bottom'), 0)

    def test_the_card_is_all_on_a_phone_with_the_text_twice_as_large(self):
        # It was wider than the screen, and the "x" that shuts it was off the
        # side. (195: a phone's browser that zooms the whole page to 200%.)
        for size, text in ((self.PHONES[0], '200%'), (self.PHONES[1], '200%'), ((195, 422), '100%')):
            for page in (self.PAGES[0], self.PAGES[2]):
                with self.subTest(size=size, page=page):
                    cdp = self.tab(page, size)
                    cdp.value(f"document.documentElement.style.fontSize = '{text}'")
                    cdp.value(f"Object.values(FHA_CHART.people).forEach((p, i) => {{ if (p.n && i % 2) p.n = {json.dumps(LONG_NAMES[1])}; }})")
                    cdp.frames(12)
                    for n in range(cdp.value(f"{SVG}.querySelectorAll('.chart-node').length")):
                        got = cdp.value(f"""(function () {{
                            var box = {SVG}.querySelectorAll('.chart-node')[{n}], card = document.querySelector('.chart-card');
                            {BOX}.scrollLeft += box.getBoundingClientRect().left - 60;
                            box.dispatchEvent(new MouseEvent('click', {{bubbles: true, cancelable: true, detail: 1}}));
                            var c = card.getBoundingClientRect();
                            return {{open: !card.hidden, left: c.left, right: c.right, name: card.textContent, spare: card.clientWidth - card.scrollWidth,
                                    out: [...card.querySelectorAll('p, a, button, .note')].filter(function (e) {{ var r = e.getBoundingClientRect();
                                      return r.left < c.left || r.right > c.right || e.scrollWidth > e.clientWidth + 1; }}).map(e => e.textContent)}}; }})()""")
                        if not got['open']:    # a box in the chart that is no link
                            continue
                        self.assertGreaterEqual(got['left'], 0, got)
                        self.assertLessEqual(got['right'], size[0], got)
                        self.assertEqual([got['spare'], got['out']], [0, []], got)

    def test_one_tab_gets_past_the_chart_and_arrows_walk_it(self):
        for page in self.PAGES:
            with self.subTest(page=page):
                cdp = self.tab(page)
                self.assertEqual(cdp.value(f"{SVG}.querySelectorAll('[tabindex=\"0\"]').length"), 1)
                self.assertEqual(cdp.value(f"""Array.prototype.filter.call({SVG}.querySelectorAll('a, [role="button"]'),
                    function (a) {{ return !a.hasAttribute('tabindex'); }}).length"""), 0)
                cdp.value(f"{SVG}.querySelector('[tabindex=\"0\"]').focus()")
                first = cdp.value("document.activeElement.getAttribute('aria-label') || document.activeElement.textContent")
                moved = False
                for name in ('ArrowRight', 'ArrowUp', 'ArrowDown', 'ArrowLeft'):
                    self.key(cdp, name)
                    now = cdp.value("document.activeElement.getAttribute('aria-label') || document.activeElement.textContent")
                    moved = moved or now != first
                    self.assertTrue(cdp.value(f'{SVG}.contains(document.activeElement)'))
                self.assertTrue(moved, 'no arrow key moved')
                self.assertTrue(cdp.value(f"""(function () {{ var r = document.activeElement.getBoundingClientRect(), b = {BOX}.getBoundingClientRect();
                    return r.right > b.left && r.left < b.right && r.bottom > 0 && r.top < innerHeight; }})()"""))
                self.key(cdp, 'Tab')
                self.assertFalse(cdp.value(f'{SVG}.contains(document.activeElement)'))

    def test_the_arrows_go_from_husband_to_wife_and_back(self):
        # The right arrow passed over the wife beside him for a child below.
        now = "document.activeElement.getAttribute('data-id')"
        for page, view in ((f'charts.html#start={self.FELIX}&type=descendants', ''), (f'persons/{THOMAS}.html', 'descendants')):
            for phone in (False, True):
                with self.subTest(page=page, phone=phone):
                    cdp = self.tab(page, phone)
                    if view:
                        cdp.value(f"document.querySelector('[data-ptree-view={view}]').click()")
                        cdp.frames(3)
                    # (On someone's own page their box is not a link, so it is no stop.)
                    couples = cdp.value(f"""(function () {{ var n = [...{SVG}.querySelectorAll('.chart-node')], out = [];
                        n.forEach(function (a, i) {{ var b = n[i + 1];
                          if (b && a.matches('a, [role=button]') && b.matches('a, [role=button]') &&
                              Math.abs(a.getBoundingClientRect().top - b.getBoundingClientRect().top) < 2) out.push([a.dataset.id, b.dataset.id]); }});
                        return out; }})()""")
                    self.assertGreaterEqual(len(couples), 1 if view else 3)
                    for one, other in couples:
                        cdp.value(f"{SVG}.querySelector('[data-id=\"{one}\"]').focus()")
                        for key, want in (('ArrowRight', other), ('ArrowLeft', one)):
                            self.key(cdp, key)
                            if not cdp.value(now):    # their mark or their family sheet, on the line between them
                                self.key(cdp, key)
                            self.assertEqual(cdp.value(now), want, (one, other, key))

    def test_a_screen_reader_says_that_the_arrow_keys_move(self):
        for page in self.PAGES:
            with self.subTest(page=page):
                cdp = self.tab(page)
                chart = cdp.send('Runtime.evaluate', expression=SVG)['result']['objectId']
                said = cdp.send('Accessibility.getPartialAXTree', objectId=chart, fetchRelatives=False)['nodes'][0]
                self.assertEqual(said['role']['value'], 'group')
                self.assertRegex(said['name']['value'], r'[Cc]hart|Descendants|Family tree|related')
                self.assertEqual(said.get('description', {}).get('value'), 'The arrow keys move from person to person.')

    def test_start_here_hands_the_keyboard_to_the_new_start_person(self):
        # It fell to the top of the page, and the next arrow key did nothing.
        for kind in ('fan', 'pedigree', 'descendants'):
            with self.subTest(kind=kind):
                cdp = self.tab(f"charts.html#start={self.FELIX if kind == 'descendants' else BRADFORD}&type={kind}")
                want = cdp.value(f"""(function () {{ var n = [...{SVG}.querySelectorAll('.chart-node:not(.chart-root):not(.chart-hub)')]
                    .find(n => !n.closest('.chart-private')); n.focus(); return n.dataset.id; }})()""")
                self.key(cdp, 'Enter')
                for _ in range(3):    # their page, then "Start here"
                    if cdp.value("document.activeElement.hasAttribute('data-chart-reroot')"):
                        break
                    self.key(cdp, 'Tab')
                self.key(cdp, 'Enter')
                cdp.wait_for(f"{SVG}.querySelector('.chart-root, .chart-hub').dataset.id === '{want}'", 5, 'the chart to start from them')
                self.assertTrue(cdp.value(f"document.activeElement === {SVG}.querySelector('.chart-root, .chart-hub')"))
                self.assertTrue(cdp.value("(function () { var r = document.activeElement.getBoundingClientRect(); return r.top >= 0 && r.bottom <= innerHeight; })()"))

    def test_enter_opens_the_card_and_escape_goes_back_to_the_box(self):
        cdp = self.tab(self.PAGES[0])
        cdp.value("document.querySelector('.chart-root').focus()")
        self.key(cdp, 'Enter')
        self.assertTrue(cdp.value("document.querySelector('.chart-card').contains(document.activeElement)"))
        self.key(cdp, 'Escape')
        self.assertTrue(cdp.value("document.querySelector('.chart-card').hidden && document.activeElement.classList.contains('chart-root')"))

    def test_one_finger_scrolls_the_page_and_two_zoom_the_chart(self):
        for page in (self.PAGES[0], self.PAGES[3]):
            with self.subTest(page=page):
                cdp = self.tab(page, phone=True)
                cdp.value(f"{BOX}.scrollIntoView()")
                cdp.value('window.scrollBy(0, -100)')
                cdp.frames(3)
                y0, w0 = cdp.value(f'[scrollY, {SVG}.getBoundingClientRect().width]')
                for y, kind in [(300, 'touchStart')] + [(300 + 20 * i, 'touchMove') for i in range(1, 11)]:
                    cdp.send('Input.dispatchTouchEvent', type=kind, touchPoints=[{'x': 150, 'y': y, 'id': 0}])
                cdp.send('Input.dispatchTouchEvent', type='touchEnd', touchPoints=[])
                cdp.wait_for(f'scrollY < {y0} - 100', 5, 'the page to scroll under one finger')
                # A flick of the finger runs on for a moment.
                cdp.wait_for('(function () { var was = window.wasAt; window.wasAt = scrollY; return was === scrollY; })()', 5, 'the page to stand still')
                cdp.value(f'window.scrollTo(0, {y0})')
                cdp.frames(3)
                for spread, kind in ((40, 'touchStart'), (60, 'touchMove'), (80, 'touchMove')):
                    cdp.send('Input.dispatchTouchEvent', type=kind, touchPoints=[
                        {'x': 180 - spread, 'y': 300, 'id': 0}, {'x': 180 + spread, 'y': 300, 'id': 1}])
                cdp.send('Input.dispatchTouchEvent', type='touchEnd', touchPoints=[])
                self.assertAlmostEqual(cdp.value(f'{SVG}.getBoundingClientRect().width') / w0, 2, delta=0.05)
                self.assertEqual(cdp.value('visualViewport.scale'), 1, 'the page zoomed with the chart')
                # Zoomed in, one finger moves the chart.
                left = cdp.value(f'{SVG}.getBoundingClientRect().left')
                for x, kind in ((200, 'touchStart'), (170, 'touchMove'), (140, 'touchMove')):
                    cdp.send('Input.dispatchTouchEvent', type=kind, touchPoints=[{'x': x, 'y': 300, 'id': 0}])
                cdp.send('Input.dispatchTouchEvent', type='touchEnd', touchPoints=[])
                self.assertAlmostEqual(cdp.value(f'{SVG}.getBoundingClientRect().left') - left, -60, delta=3)

    def finger(self, cdp, x, y, dx, dy, steps=11):
        """One finger drawn from (x, y) by (dx, dy) and let go, as fast as a
        hand does it: each touch says its own time, so a busy machine does not
        slow the finger down."""
        start = time.time()
        for i in range(steps + 2):
            kind = 'touchStart' if not i else 'touchMove' if i <= steps else 'touchEnd'
            cdp.send('Input.dispatchTouchEvent', type=kind, timestamp=start + 0.016 * i, touchPoints=[] if i > steps else [
                {'x': x + dx * i / steps, 'y': y + dy * i / steps, 'id': 0}])
            time.sleep(0.016)

    def test_a_zoomed_chart_never_holds_a_finger(self):
        # Zoomed in, one finger moves the chart. Where the chart ends the page
        # moves instead, so a finger always gets past it, down and up.
        for page in (self.PAGES[0], self.PAGES[3], self.PAGES[4]):
            with self.subTest(page=page):
                cdp = self.tab(page, phone=True)
                self.zoom_in(cdp)
                cdp.value(f"{BOX}.scrollIntoView({{block: 'center'}})")
                cdp.frames(12)
                at = (f'(function () {{ var r = {BOX}.getBoundingClientRect(); return [r.top, r.bottom,'
                      ' scrollY < 1, scrollY + innerHeight > document.documentElement.scrollHeight - 1]; })()')
                for _ in range(40):
                    top, bottom, _first, last = cdp.value(at)
                    if bottom < 300 or last:
                        break
                    self.finger(cdp, 195, min(bottom - 15, 640), 0, -250)
                    cdp.frames(3)
                self.assertTrue(bottom < 300 or last, 'the finger is held above the end of the chart')
                cdp.value(f"{BOX}.scrollIntoView({{block: 'center'}})")
                cdp.frames(3)
                for _ in range(40):
                    top, bottom, first, _last = cdp.value(at)
                    if top > 500 or first:
                        break
                    self.finger(cdp, 195, max(top + 15, 120), 0, 250)
                    cdp.frames(3)
                self.assertTrue(top > 500 or first, 'the finger is held below the top of the chart')

    def test_a_flick_over_a_chart_glides_on(self):
        # The page scrolls under a finger as it does anywhere else: drawn
        # quickly and let go, it runs on for a moment.
        for page in self.PAGES:
            with self.subTest(page=page):
                cdp = self.tab(page, phone=True)
                cdp.value(f"window.scrollTo(0, scrollY + {BOX}.getBoundingClientRect().top - 420)")
                cdp.frames(12)
                was = cdp.value('scrollY')
                self.finger(cdp, 195, 600, 0, -150, steps=8)
                cdp.wait_for(f'scrollY > {was} + 250', 5, 'the page to run on')

    def test_a_swipe_on_a_chart_stays_on_the_page_and_one_on_the_words_goes_back(self):
        # A finger, or two on a trackpad, with no more chart to move that way
        # was the browser's own "Back", and the folds and the zoom were lost
        # with the page. Then no swipe went back, wherever on the page it was.
        home = (self.out / 'index.html').as_uri()
        for page in (self.PAGES[0], self.PAGES[3], self.PAGES[4]):
            for phone in (True, False):
                with self.subTest(page=page, phone=phone):
                    cdp = self.tab(page, phone)
                    here = cdp.value('location.href')
                    cdp.open(home)
                    cdp.open(here)
                    cdp.wait_for(f'!!{SVG}', 30, 'the tree to be drawn')

                    def swiped(where):
                        """The page the reader is on after a swipe there, and
                        what the page's own rule for one was."""
                        cdp.value(f"document.querySelector('{where}').scrollIntoView({{block: 'center'}})")
                        cdp.frames(12)
                        x, y = self.where(cdp, where)
                        if phone:
                            self.finger(cdp, 85, min(y, 700), 220, 0)
                        else:
                            self.mouse(cdp, 'mouseMoved', x, min(y, 700))
                            self.mouse(cdp, 'mouseWheel', x, min(y, 700), deltaX=-900, deltaY=0)
                        time.sleep(0.75)     # past the time the browser takes to go back
                        return cdp.value('[location.href, getComputedStyle(document.documentElement).overscrollBehaviorX]')
                    for _ in range(4):
                        self.assertEqual(swiped('.tree-frame-box'), [here, 'contain'])
                    went, rule = swiped('h1')
                    self.assertEqual(rule, 'auto')
                    if sys.platform == 'win32':     # Chrome on Linux goes nowhere on a swipe
                        self.assertTrue(went == home or any(swiped('h1')[0] == home for _ in range(3)))

    def test_fit_shows_the_whole_chart(self):
        for page in self.PAGES:
            for phone in (False, True):
                with self.subTest(page=page, phone=phone):
                    cdp = self.tab(page, phone)
                    cdp.value("document.querySelector('[data-chart-zoom=\"fit\"]').click()")
                    cdp.frames(3)
                    got = cdp.value(f"""(function () {{ var s = {SVG}.getBoundingClientRect(), b = {BOX}.getBoundingClientRect(),
                        t = document.querySelector('.tree-frame-buttons').getBoundingClientRect();
                        return {{inside: s.left >= b.left - 1 && s.right <= b.right + 1 && s.top >= b.top - 1 && s.bottom <= b.bottom + 1,
                                 clear: s.right <= t.left + 1 || s.bottom <= t.top + 1, top: s.top, below: innerHeight - s.bottom}}; }})()""")
                    self.assertTrue(got['inside'], got)
                    self.assertTrue(got['clear'], got)
                    # To the pixel: a browser scrolls a page by whole ones.
                    self.assertGreater(got['top'], -1)
                    self.assertGreater(got['below'], -1)

    # The people whose shapes lie under any of the three buttons, looked for
    # at 81 points of each.
    UNDER = """(function () { var found = {};
        document.querySelectorAll('.tree-frame-buttons button').forEach(function (b) {
          var r = b.getBoundingClientRect();
          for (var i = 0; i < 9; i++) for (var j = 0; j < 9; j++) {
            document.elementsFromPoint(r.left + 1 + (r.width - 2) * i / 8, r.top + 1 + (r.height - 2) * j / 8).forEach(function (e) {
              var n = e.closest('.chart-node, .chart-fold');
              if (n) found[n.textContent] = 1;
            });
          }
        });
        return Object.keys(found); })()"""

    # Six generations with every place filled, by long names: a Pedigree or a
    # Fan wider than any screen, with a box wherever a button could be.
    FULL = """(function (name, start, type) { var p = FHA_CHART.people;
        for (var n = 1; n < 64; n++) p['f' + n] = {n: name, y: '1876–1944', s: n % 2 ? 'f' : 'm', p: n < 32 ? [['f' + 2 * n, '', ''], ['f' + (2 * n + 1), '', '']] : []};
        location.hash = '#start=' + start + '&type=' + type + '&gen=6'; })"""

    def test_no_button_lies_over_a_person(self):
        pages = [(page, '') for page in self.PAGES]
        pages += [(f'charts.html#start={EDITH}&type=pedigree', way) for way in (('f1', 'fan'), ('f1', 'pedigree'), ('f63', 'descendants'))]
        for page, full in pages:
            for phone in (False, True):
                with self.subTest(page=page, full=full, phone=phone):
                    cdp = self.tab(page, phone)
                    if full:
                        cdp.value(self.FULL + json.dumps([LONG_NAMES[0], *full]).join(('.apply(null, ', ')')))
                        cdp.frames(12)
                        if phone or full[1] != 'descendants':
                            self.assertGreater(cdp.value(f'{BOX}.scrollWidth - {BOX}.clientWidth'), 0, 'wider than the screen')
                    if not page.startswith('charts'):
                        cdp.value("document.querySelector('.tree-frame').scrollIntoView()")
                        cdp.frames(3)
                    # On a phone the rows pass behind the strip until the end of the chart.
                    if not phone:
                        for along in [None, *range(0, 400, 50)]:
                            if along is not None:
                                cdp.value(f'{BOX}.scrollLeft = {along}')
                            self.assertEqual(cdp.value(self.UNDER), [], f'the first view, moved {along} pixels along')
                    cdp.value("document.querySelector('.tree-frame').scrollIntoView({block: 'end'})")
                    cdp.frames(3)
                    for along in range(0, 400, 50):
                        cdp.value(f'{BOX}.scrollLeft = {along}')
                        self.assertEqual(cdp.value(self.UNDER), [], f'the end of the chart, moved {along} pixels along')
                    if phone:
                        got = cdp.value(f"""(function () {{ var f = document.querySelector('.tree-frame').getBoundingClientRect(), b = {BOX}.getBoundingClientRect(),
                            t = [...document.querySelectorAll('.tree-frame-buttons button')].map(x => x.getBoundingClientRect());
                            return [t.map(r => Math.round(r.top)), t[0].top - b.bottom, f.bottom - t[0].bottom, f.right - t[2].right, t[1].left - t[0].right]; }})()""")
                        self.assertEqual(len(set(got[0])), 1, 'side by side')
                        for space in got[1:]:
                            self.assertGreater(space, 0)
                            self.assertLess(space, 12)

    # Where the strip and its frame are, and what is on top along the strip.
    STRIP = """(function () { var s = document.querySelector('.tree-frame-buttons'), r = s.getBoundingClientRect(),
        f = document.querySelector('.tree-frame').getBoundingClientRect(), over = [];
        for (var i = 1; i < 16; i++) for (var j = 1; j < 4; j++) {
          var e = document.elementFromPoint(r.left + r.width * i / 16, r.top + r.height * j / 4);
          if (!s.contains(e)) over.push(e ? e.textContent.slice(0, 40) : 'nothing');
        }
        return {left: r.left - f.left, right: f.right - r.right, top: r.top, bottom: r.bottom, end: f.bottom, over: over,
                paint: getComputedStyle(s).backgroundColor}; })()"""

    def test_on_a_phone_the_buttons_stay_on_the_screen_with_the_chart(self):
        for page in self.PAGES:
            for size in self.PHONES:
                with self.subTest(page=page, size=size):
                    cdp = self.tab(page, phone=size)
                    top, end = cdp.value("(function () { var f = document.querySelector('.tree-frame').getBoundingClientRect();"
                                         " return [f.top + scrollY, f.bottom + scrollY]; })()")
                    if page.startswith('charts'):
                        self.assertLess(top, size[1] - 200, 'the chart starts on the first screen')
                    # Down the page, from 60 pixels of the frame in view to the last 60.
                    for y in range(max(0, int(top) - size[1] + 60), int(end) - 60, 90):
                        cdp.value(f'window.scrollTo(0, {y})')
                        cdp.frames(2)
                        got = cdp.value(self.STRIP)
                        self.assertGreaterEqual(got['top'], 0, y)
                        self.assertAlmostEqual(got['bottom'], min(size[1], got['end'] - 1), delta=1.1, msg=y)
                        self.assertEqual(got['over'], [], 'nothing lies over the strip')
                        self.assertRegex(got['paint'], r'^rgb\(', 'nothing shows through it')
                        for side in ('left', 'right'):
                            self.assertAlmostEqual(got[side], 1, delta=0.6)

    def test_the_keyboard_never_leaves_a_box_behind_the_strip(self):
        cdp = self.tab(f'charts.html#start={self.FELIX}&type=descendants', width=390, height=600)
        seen = ("(function () { var r = document.activeElement.getBoundingClientRect(); return [document.activeElement.textContent, r.top,"
                " document.querySelector('.tree-frame-buttons').getBoundingClientRect().top - r.bottom]; })()")
        cdp.value(f"{SVG}.querySelector('[tabindex=\"0\"]').focus()")
        names = set()
        for _ in range(8):
            self.key(cdp, 'ArrowDown')
            name, top, clear = cdp.value(seen)
            names.add(name)
            self.assertGreaterEqual(top, 0, name)
            self.assertGreaterEqual(clear, 0, name)
        self.assertGreater(len(names), 3)

    def test_a_mouse_drags_a_long_chart_up_to_its_last_row(self):
        cdp = self.tab(f'charts.html#start={self.FELIX}&type=descendants', width=390, height=600)
        clear = (f"(function () {{ var r = [...{SVG}.querySelectorAll('.chart-node')].map(n => n.getBoundingClientRect().bottom);"
                 " return document.querySelector('.tree-frame-buttons').getBoundingClientRect().top - Math.max(...r); })()")
        cdp.value(f'window.scrollBy(0, {BOX}.getBoundingClientRect().bottom - innerHeight - 100)')
        cdp.frames(3)
        self.assertLess(cdp.value(clear), 0)
        for _ in range(3):
            self.drag(cdp, 200, 400, 0, -100)
        self.assertGreater(cdp.value(clear), 0)

    def test_nothing_of_the_chart_shows_outside_the_round_corners(self):
        # A chart is shaded at an edge it runs past, and the shade filled the
        # corner of the page outside the frame's round border.
        corners = """(function () { var f = document.querySelector('.tree-frame'), out = [];
            ['start', 'end'].forEach(function (block) {
              f.scrollIntoView({block: block, behavior: 'instant'});
              var r = f.getBoundingClientRect(), top = block === 'start';
              [1, -1].forEach(function (in_) {
                // Half a pixel in from the corner, and five.
                out.push([0.5, 5].map(function (d) {
                  var e = document.elementFromPoint((in_ > 0 ? r.left : r.right) + in_ * d, top ? r.top + d : r.bottom - d);
                  return !!e && !!e.closest('.tree-frame-box, .tree-frame-buttons');
                }));
              });
            });
            return out; })()"""
        for page in self.PAGES:
            for phone in (False, True):
                with self.subTest(page=page, phone=phone):
                    got = self.tab(page, phone).value(corners)
                    self.assertEqual([c[0] for c in got], [False] * 4)
                    # On a wide screen the chart stops short of the buttons at the right.
                    self.assertEqual([got[0][1], got[2][1]], [True, True])
                    if phone:
                        self.assertEqual([got[1][1], got[3][1]], [True, True])

    def test_a_drawing_with_room_for_the_buttons_stands_in_the_middle(self):
        got = node(FRAME_JS, 'out([M.beside(896, 1000), M.beside(897, 1000), M.fitScale(2000, 100, 1000, 500, 1.4), M.fitScale(100, 100, 1000, 500, 1.4)]);')
        self.assertEqual(got, [False, True, 0.5, 1.4])

    # Every person on the chart takes one of the long names in turn, and the
    # chart is drawn again.
    LONG = """(function () { var p = FHA_CHART.people, names = %s;
        Object.keys(p).filter(k => !p[k].pv).forEach(function (k, i) { p[k].n = names[i %% names.length]; });
        location.hash = location.hash.replace(/&gen=.|$/, '&gen=4'); })()""" % json.dumps(LONG_NAMES)

    # What each box says and how large, and every line that leaves its box.
    WORDS = f"""(function () {{ var svg = {SVG}, scale = svg.getBoundingClientRect().width / svg.viewBox.baseVal.width;
        var out = {{over: [], names: [], years: [], said: {{}}, tight: 0}};
        svg.querySelectorAll('.chart-node').forEach(function (n) {{
          var box = n.querySelector('rect').getBoundingClientRect();
          n.querySelectorAll('text').forEach(function (t, i) {{
            if (!i) out.said[n.dataset.id] = t.textContent;
            (i ? out.years : out.names).push(parseFloat(getComputedStyle(t).fontSize) * scale);
            (t.children.length ? [...t.children] : [t]).forEach(function (line) {{
              var g = document.createRange(); g.selectNodeContents(line);
              var r = g.getBoundingClientRect();
              if (r.left < box.left + 4 || r.right > box.right - 4 || r.top < box.top || r.bottom > box.bottom) out.over.push(line.textContent);
              out.tight = Math.max(out.tight, (r.width + 14 * scale) / box.width);
            }});
          }});
        }});
        out.want = Object.fromEntries(Object.keys(out.said).map(k => [k, FHA_CHART.people[k].n || 'Private']));
        return out; }})()"""

    def words(self, cdp):
        """Every name whole, inside its box and at 14px, its years at 12."""
        got = cdp.value(self.WORDS)
        self.assertEqual(got['over'], [])
        self.assertEqual(got['said'], got['want'])
        self.assertGreater(min(got['names']), 13.95)
        self.assertGreater(min(got['years'], default=12), 11.95)
        return got

    def test_every_name_stays_inside_its_box(self):
        for phone in (False, True):
            with self.subTest(phone=phone):
                cdp = self.tab(f'charts.html#start={CALVIN}&type=descendants&gen=3', phone)
                cdp.value(self.LONG)
                cdp.frames(12)
                got = self.words(cdp)
                self.assertIn('Private', got['want'].values())
                # The husband and wife the chart starts from are side by side on the screen.
                couple = cdp.value(f"""(function () {{ var f = {BOX}.getBoundingClientRect(),
                    two = [...{SVG}.querySelectorAll('.chart-node rect')].slice(0, 2).map(r => r.getBoundingClientRect());
                    return [two[0].left - f.left, f.right - two[1].right, two[0].top - two[1].top]; }})()""")
                self.assertGreaterEqual(couple[0], 0)
                self.assertGreaterEqual(couple[1], 0)
                self.assertEqual(couple[2], 0)
                if phone:    # and the boxes are no wider than the names need
                    self.assertGreater(got['tight'], 0.9)

    # The person a chart starts from and both parents: how far each one's box
    # or cell, words and all, is from the frame's sides, from the top of the
    # screen and from the strip of buttons.
    THREE = f"""(function () {{ var f = document.querySelector('.tree-frame').getBoundingClientRect(),
        foot = document.querySelector('.tree-frame-buttons').getBoundingClientRect(), root = {SVG}.querySelector('.chart-root, .chart-hub').dataset.id;
        return [root].concat(FHA_CHART.people[root].p.filter(t => !t[1]).map(t => t[0])).map(function (k) {{
          var r = [...{SVG}.querySelector('[data-id="' + k + '"]').querySelectorAll('rect, path, text')].map(e => e.getBoundingClientRect());
          return [Math.min(...r.map(q => q.left)) - f.left, f.right - Math.max(...r.map(q => q.right)), Math.min(...r.map(q => q.top)),
                  foot.top - Math.max(...r.map(q => q.bottom)), innerHeight - foot.bottom];
        }}); }})()"""

    def test_on_a_phone_the_words_about_the_chart_come_after_it(self):
        # On the screen and in the page, so a screen reader and the Tab key
        # meet them where the eye does.
        for phone in (False, True):
            with self.subTest(phone=phone):
                cdp = self.tab(self.PAGES[0], phone)
                got = cdp.value("""(function () { var words = document.querySelector('.chart-lede');
                    function before(a, b) { return !!(a.compareDocumentPosition(b) & 4) && a.getBoundingClientRect().bottom <= b.getBoundingClientRect().top; }
                    return [before(words, document.querySelector('.chart-bar')), before(document.querySelector('.tree-frame'), words),
                            before(document.querySelector('[data-chart-key]'), words), !!words.querySelector('a[href="related.html"]')]; })()""")
                self.assertEqual(got, [not phone, phone, phone, True])

    def test_a_phones_fan_opens_on_a_person_and_both_parents_whole(self):
        # At four generations the start person's name was half behind the
        # strip, and under a browser's bars it was not on the screen at all.
        for size in self.PHONES + self.BARS:
            for who in (EDITH, CALVIN, THOMAS, BRADFORD):
                with self.subTest(size=size, who=who):
                    cdp = self.tab(f'charts.html#start={who}&type=fan', phone=size)
                    self.assertEqual(cdp.value("document.querySelector('[data-chart-gen]').value"), '3')
                    self.assertEqual(cdp.value('scrollY'), 0)
                    got = cdp.value(self.THREE)
                    self.assertEqual(len(got), 3)
                    self.assertGreaterEqual(min(map(min, got)), 0, got)

    def test_a_phones_first_screen_shows_a_person_and_both_parents_whole(self):
        for size in self.PHONES + self.BARS:
            for who in (EDITH, CALVIN, THOMAS, 'long names'):
                with self.subTest(size=size, who=who):
                    cdp = self.tab(f"charts.html#start={EDITH if who == 'long names' else who}&type=pedigree", phone=size)
                    if who == 'long names':    # all seven people, on three lines each
                        cdp.value(self.FULL.replace('&gen=6', '&gen=3') + json.dumps([LONG_NAMES[0], 'f1', 'pedigree']).join(('.apply(null, ', ')')))
                        cdp.frames(12)
                        self.assertEqual(len(cdp.value(self.WORDS)['said']), 7)
                    self.words(cdp)
                    got = cdp.value(self.THREE)
                    self.assertEqual(len(got), 3)
                    self.assertEqual(cdp.value('scrollY'), 0)
                    for left, right, top, above, seen in got:
                        self.assertGreaterEqual(min(left, right), 0)
                        self.assertGreaterEqual(min(top, seen), 0)
                        # Three lines for everyone take a taller phone.
                        if who != 'long names' or size[1] > 800:
                            self.assertGreaterEqual(above, 0)

    def test_paper_has_the_wide_pedigree_whatever_the_screen(self):
        cdp = self.tab(f'charts.html#start={EDITH}&type=pedigree', phone=True)
        def width(where):
            return cdp.value(f"+document.querySelector('{where} .chart-root rect').getAttribute('width')")
        preview = "document.querySelector('[data-chart-opt=preview]').click()"
        narrow = width('.tree-frame')
        self.assertLess(narrow, 138)
        for tiles in (1, 2):
            with self.subTest(tiles=tiles):
                cdp.value(self.PAPER % ('letter', tiles, 'landscape'))
                self.assertEqual(width('.tree-frame'), narrow)
                cdp.value(preview)
                self.assertGreaterEqual(width('.chart-tile'), 168)
                cdp.value(preview)
                self.assertEqual(width('.tree-frame'), narrow, 'back on the screen')

    def test_a_chart_over_several_sheets_has_nothing_on_two_of_them(self):
        # Put together, two sheets of a Fan had its middle twice.
        cdp = self.tab(f'charts.html#start={THOMAS}&type=fan')
        cdp.value("document.querySelector('[data-chart-opt=preview]').click()")
        for paper in (False, True):
            if paper:
                cdp.paper()
            for tiles in (2, 4):
                with self.subTest(paper=paper, tiles=tiles):
                    cdp.value(self.PAPER % ('letter', tiles, 'landscape'))
                    cdp.frames(2)
                    # How far each part of the drawing is from its sheet's edges.
                    got = cdp.value("""[...document.querySelectorAll('.chart-tile svg')].map(function (s) {
                        var r = s.getBoundingClientRect(), v = s.viewBox.baseVal, m = s.getScreenCTM();
                        return [m.a * v.x + m.e - r.left, r.right - m.a * (v.x + v.width) - m.e, m.d * v.y + m.f - r.top, r.bottom - m.d * (v.y + v.height) - m.f]; })""")
                    self.assertEqual(len(got), tiles)
                    for i, (left, right, top, bottom) in enumerate(got):
                        cut = [left if i % 2 else right] + ([bottom if i < 2 else top] if tiles == 4 else [])
                        self.assertLess(max(map(abs, cut)), 0.5, (i, got[i]))

    def test_a_chart_over_two_sheets_fills_them(self):
        # Its size on the screen, and the reader's zoom, stay on the screen.
        cdp = self.tab(f'charts.html#start={EDITH}&type=pedigree&gen=3')
        cdp.value(self.PAPER % ('letter', 2, 'landscape'))
        cdp.paper()
        cdp.value("window.dispatchEvent(new Event('beforeprint'))")
        cdp.frames(2)
        wide, high, most, shape = cdp.value("""(function () { var s = document.querySelector('.chart-tile svg'), r = s.getBoundingClientRect(),
            v = s.viewBox.baseVal; return [r.width, r.height, parseFloat(getComputedStyle(s).maxHeight), v.width / v.height]; })()""")
        self.assertAlmostEqual(high, min(most, wide / shape), delta=1)

    def test_a_turned_phone_has_wide_boxes_again(self):
        for page, wide in ((f'charts.html#start={self.FELIX}&type=descendants', 200), (f'charts.html#start={EDITH}&type=pedigree', 180),
                           (f'persons/{THOMAS}.html', 200)):
            with self.subTest(page=page):
                cdp = self.tab(page, phone=True)
                if not page.startswith('charts'):
                    cdp.value("document.querySelector('[data-ptree-view=descendants]').click()")
                width = f"+{SVG}.querySelector('.chart-node rect').getAttribute('width')"
                self.assertLess(cdp.value(width), 138)
                cdp.phone(844, 390)
                cdp.wait_for(f'{width} >= {wide}', 5, 'the wide boxes')
                cdp.phone()
                cdp.wait_for(f'{width} < 138', 5, 'the narrow boxes')

    def test_a_turned_phone_and_paper_have_the_usual_fan(self):
        cdp = self.tab(f'charts.html#start={THOMAS}&type=fan', phone=True)
        high = f"+{SVG}.getAttribute('viewBox').split(' ')[3]"
        sheet = high.replace('.tree-frame', '.chart-tile')
        preview = "document.querySelector('[data-chart-opt=preview]').click()"
        phone = cdp.value(high)
        cdp.value(preview)
        usual = cdp.value(sheet)
        self.assertGreater(usual, phone + 20)
        cdp.value(preview)
        self.assertEqual(cdp.value(high), phone)
        cdp.value("window.dispatchEvent(new Event('beforeprint'))")
        self.assertEqual(cdp.value(sheet), usual, 'it prints as the preview shows it')
        cdp.value("window.dispatchEvent(new Event('afterprint'))")
        self.assertEqual(cdp.value(high), phone)
        cdp.phone(844, 390)
        cdp.wait_for(f'{high} === {usual}', 5, 'the usual rings')
        cdp.phone()
        cdp.wait_for(f'{high} === {phone}', 5, 'the thin rings')

    def test_the_controls_are_one_row_and_the_chart_is_on_the_first_screen(self):
        rows = """(function () { var bar = [...document.querySelector('.chart-bar').children].map(function (c) {
            var r = c.getBoundingClientRect(); return [Math.round(r.top + r.height / 2), Math.round(r.left), Math.round(r.right)]; });
            return {bar: bar, chart: document.querySelector('.tree-frame').getBoundingClientRect().top}; })()"""
        for width in (1440, 1280, 1024):
            cdp = self.tab(self.PAGES[0], width=width)
            cdp.value(self.LONG)
            for kind in ('fan', 'pedigree', 'descendants'):
                for gen in (3, 5, 6):
                    with self.subTest(width=width, kind=kind, gen=gen):
                        cdp.value(f"""(function () {{ document.querySelector('[data-chart-type={kind}]').click();
                            var g = document.querySelector('[data-chart-gen]'); g.value = '{gen}'; g.dispatchEvent(new Event('change')); }})()""")
                        cdp.frames(3)
                        got = cdp.value(rows)
                        self.assertEqual(len(got['bar']), 5)
                        mids = [b[0] for b in got['bar']]
                        self.assertLessEqual(max(mids) - min(mids), 2, got)
                        for a, b in zip(got['bar'], got['bar'][1:]):
                            self.assertLess(a[2], b[1])
                        self.assertLess(got['chart'], 480)
        for page in self.PAGES[:3]:
            phone = self.tab(page.replace('&gen=5', ''), phone=True)
            top = phone.value("document.querySelector('.chart-root, .chart-hub').getBoundingClientRect().top")
            self.assertLess(top, 780, 'the person the chart starts from is below the first screen')

    def test_on_a_phone_the_controls_line_up(self):
        for page in self.PAGES[:3]:
            cdp = self.tab(page, phone=True)
            seg, person, gens, options, save = cdp.value("""[...document.querySelector('.chart-bar').children].map(function (c) {
                var r = (c.querySelector('summary') || c).getBoundingClientRect(); return [r.left, r.right, r.top, r.bottom].map(Math.round); })""")
            self.assertEqual(person[:2], options[:2])
            self.assertEqual(gens[:2], save[:2])
            self.assertEqual((person[2], options[2]), (gens[2], save[2]))
            self.assertEqual((seg[0], seg[1]), (person[0], gens[1]))
            self.assertAlmostEqual(person[1] - person[0], gens[1] - gens[0], delta=1)

    def test_with_large_text_every_control_is_on_a_phones_screen(self):
        # "Descendants" was cut off whole, on the Charts page and on a person
        # page, and the two menus ran off the side. Three ways a reader
        # doubles the text: the page's own size, the browser's, and a browser
        # that zooms the page (half the width).
        cut = """[...document.querySelectorAll('.chart-bar button, .chart-bar select, .chart-bar input, .chart-bar summary, .chart-bar label, .ptree-tools button')]
            .filter(e => e.getClientRects().length && !e.closest('details:not([open]) > :not(summary)')).filter(function (e) {
              var r = e.getBoundingClientRect();
              if (r.right > %d + 0.5 || r.left < 0) return true;
              for (var p = e.parentElement; p; p = p.parentElement) {
                var q = p.getBoundingClientRect();
                if (getComputedStyle(p).overflowX === 'hidden' && (r.right > q.right + 0.5 || r.bottom > q.bottom + 0.5)) return true;
              } }).map(e => e.textContent.trim().replace(/\\s+/g, ' ') || e.id)"""
        for way, size in (('page', (390, 844)), ('browser', (390, 844)), ('zoom', (195, 422))):
            for page, menus in ((self.PAGES[0], (None, 0, 1)), (self.PAGES[3], (None,))):
                cdp = self.tab(page, size)
                if way == 'page':
                    cdp.value("document.documentElement.style.fontSize = '200%'")
                elif way == 'browser':
                    cdp.send('Page.setFontSizes', fontSizes={'standard': 32, 'fixed': 26})
                cdp.frames(12)
                for menu in menus:
                    with self.subTest(page=page, way=way, menu=menu):
                        if menu is not None:
                            cdp.value(f"document.querySelectorAll('.chart-menu summary')[{menu}].click()")
                        self.assertEqual(cdp.value(cut % size[0]), [])
                        if page.startswith('charts'):
                            self.assertEqual(cdp.value('innerWidth'), size[0], 'the page is wider than the screen')

    def choose(self, cdp, kind=None, gen=None):
        """Press a kind of chart, or pick a number of generations."""
        if kind:
            cdp.value(f"document.querySelector('[data-chart-type={kind}]').click()")
        if gen:
            cdp.value("(function (g) { g.value = '%s'; g.dispatchEvent(new Event('change', {bubbles: true})); })(document.querySelector('[data-chart-gen]'))" % gen)
        cdp.frames(3)

    def test_the_address_says_what_the_reader_chose(self):
        # Going back to a chart from someone's page, the next kind of chart
        # opened at 3 generations: the page had written its own number into
        # the address, and read it back as the reader's.
        now = "[document.querySelector('[data-chart-gen]').value, location.hash]"
        cdp = self.tab(f'charts.html#start={BRADFORD}&type=pedigree')
        def there_and_back():
            cdp.open((self.out / f'persons/{THOMAS}.html').as_uri())
            cdp.value('setTimeout(function () { history.back(); }, 0)')
            cdp.wait_for(f"location.pathname.indexOf('charts.html') > 0 && document.readyState === 'complete' && !!{SVG}", 30, 'the chart again')
            cdp.frames(3)
        self.assertEqual(cdp.value(now)[0], '5')
        self.choose(cdp, 'descendants')
        self.assertEqual(cdp.value(now), ['3', f'#start={BRADFORD}&type=descendants'])
        there_and_back()
        self.assertEqual(cdp.value(now), ['3', f'#start={BRADFORD}&type=descendants'])
        self.choose(cdp, 'pedigree')
        self.assertEqual(cdp.value(now), ['5', f'#start={BRADFORD}&type=pedigree'])
        # The reader's own number stays, there and back and on every kind.
        self.choose(cdp, gen=4)
        self.assertEqual(cdp.value(now), ['4', f'#start={BRADFORD}&type=pedigree&gen=4'])
        there_and_back()
        self.choose(cdp, 'fan')
        self.assertEqual(cdp.value(now), ['4', f'#start={BRADFORD}&type=fan&gen=4'])
        # And a link with no number is the page's own again.
        cdp.value(f"location.hash = '#start={BRADFORD}&type=descendants'")
        cdp.frames(3)
        self.choose(cdp, 'pedigree')
        self.assertEqual(cdp.value(now)[0], '5')

    def test_the_menus_open_inside_the_window_and_shut_on_escape(self):
        for phone in (False, True):
            cdp = self.tab(self.PAGES[0], phone)
            for n in (0, 1):
                cdp.value(f"document.querySelectorAll('.chart-menu summary')[{n}].click()")
                got = cdp.value(f"""(function () {{ var r = document.querySelectorAll('.chart-panel')[{n}].getBoundingClientRect();
                    return [r.left, r.right, innerWidth, document.documentElement.scrollWidth]; }})()""")
                self.assertGreaterEqual(got[0], 0)
                self.assertLessEqual(got[1], got[2])
                self.assertLessEqual(got[3], got[2])
                self.key(cdp, 'Escape')
                self.assertEqual(cdp.value("document.querySelectorAll('.chart-menu[open]').length"), 0)

    FELIX = 'p-075114a0f8'

    def marks(self, cdp):
        return cdp.value("[...document.querySelectorAll('.tree-frame [data-fold]')].map(m => "
                         "[m.getAttribute('data-fold'), m.getAttribute('aria-expanded'), m.textContent])")

    def test_a_click_folds_a_family_and_the_mark_stays_put(self):
        for phone in (False, True):
            with self.subTest(phone=phone):
                cdp = self.tab(f'charts.html#start={self.FELIX}&type=descendants', phone)
                opened = [m for m in self.marks(cdp) if m[1] == 'true']
                self.assertTrue(opened)
                sel = f'[data-fold="{opened[0][0]}"]'
                people = cdp.value("new Set([...document.querySelectorAll('.tree-frame .chart-node')].map(n => n.dataset.id)).size")
                x, y = self.where(cdp, sel)
                # The mark is on the screen, not off the side of the frame.
                self.assertTrue(0 < x < cdp.value('innerWidth'), x)
                self.click(cdp, x, y)
                cdp.wait_for(f"document.querySelector('{sel}').getAttribute('aria-expanded') === 'false'", 5, 'the fold')
                self.assertRegex(dict((m[0], m[2]) for m in self.marks(cdp))[opened[0][0]], r'^\+ \d+' + ('$' if phone else ' below$'))
                x2, y2 = self.where(cdp, sel)
                self.assertLess(abs(y2 - y), 3)
                self.assertTrue(cdp.value("document.querySelector('.chart-card').hidden"))
                self.click(cdp, x2, y2)
                cdp.wait_for(f"document.querySelector('{sel}').getAttribute('aria-expanded') === 'true'", 5, 'the fold to open')
                self.assertEqual(cdp.value(
                    "new Set([...document.querySelectorAll('.tree-frame .chart-node')].map(n => n.dataset.id)).size"), people)

    def test_a_family_folds_from_the_keyboard(self):
        cdp = self.tab(f'charts.html#start={self.FELIX}&type=descendants')
        cdp.value("document.querySelector('.tree-frame .chart-root').focus()")
        for _ in range(4):
            if cdp.value("document.activeElement.hasAttribute('data-fold')"):
                break
            self.key(cdp, 'ArrowRight')
        name = cdp.value("document.activeElement.getAttribute('data-fold')")
        self.assertTrue(name)
        self.key(cdp, 'Enter')
        self.assertEqual(cdp.value("[document.activeElement.getAttribute('data-fold'), document.activeElement.getAttribute('aria-expanded')]"),
                         [name, 'false'])
        self.assertEqual(cdp.value("document.querySelectorAll('.tree-frame svg [tabindex=\"0\"]').length"), 1)

    def test_a_phones_key_says_what_the_count_of_a_folded_family_is(self):
        # There the mark is "+ 15" alone, on a marriage line.
        key = "document.querySelector('[data-chart-key]').textContent"
        for phone in (False, True):
            with self.subTest(phone=phone):
                cdp = self.tab(f'charts.html#start={self.FELIX}&type=descendants', phone)
                self.big(cdp)
                self.assertNotIn('more people', cdp.value(key))
                # Fold away the last couple's two children.
                cdp.value(f"[...{SVG}.querySelectorAll('[data-fold]')].pop().dispatchEvent(new MouseEvent('click', {{bubbles: true, detail: 1}}))")
                first = cdp.value(f"{SVG}.querySelector('.chart-fold text').textContent")
                says = '+ 2: 2 more people below. Press it to see them.'
                self.assertEqual([first, says in cdp.value(key)], ['+ 2', True] if phone else ['+ 2 below', False])
                # Not on paper, where the mark says "below" itself.
                paper = [t for s in self._pdf(cdp) for _, t in s[2]]
                self.assertIn('+ 2 below', paper)
                self.assertNotIn('more people', ' '.join(paper))
                cdp.value("document.querySelector('[data-chart-opt=preview]').click()")
                self.assertNotIn('more people', cdp.value("document.querySelector('.chart-leaf-foot').textContent"))
                cdp.value("document.querySelector('[data-chart-opt=preview]').click()")
                self.assertEqual(says in cdp.value(key), phone)
                cdp.value(self.OPEN_ALL)
                self.assertNotIn('more people', cdp.value(key))

    def test_a_saved_chart_has_the_counts_and_not_the_minus(self):
        cdp = self.tab(f'charts.html#start={self.FELIX}&type=descendants')
        if not cdp.value('!!window.FhaSaveChart'):
            self.skipTest('the page does not save charts')
        first = [m for m in self.marks(cdp) if m[1] == 'true'][-1]
        self.click(cdp, *self.where(cdp, f'[data-fold="{first[0]}"]'))
        cdp.frames(2)
        got = cdp.value(f"""(function () {{ var s = FhaSaveChart.svgFor({SVG}.getAttribute('data-fha-chart'));
            return [s.indexOf('chart-fold-open'), (s.match(/below</g) || []).length, s.indexOf('data-fold')]; }})()""")
        self.assertEqual(got[0], -1)
        self.assertGreaterEqual(got[1], 1)
        self.assertEqual(got[2], -1)

    def _pdf(self, cdp, setup=''):
        """The page on paper as a reader's own print window makes it: the
        sheets as [(width, height, [(points, text)])]."""
        if not importlib.util.find_spec('pypdf'):
            self.skipTest('pypdf is not installed')
        import base64
        import pypdf
        if setup:
            cdp.value(setup)
        raw = base64.b64decode(cdp.send('Page.printToPDF', displayHeaderFooter=False, preferCSSPageSize=True)['data'])
        sheets = []
        for page in pypdf.PdfReader(io.BytesIO(raw)).pages:
            texts = []

            def seen(text, cm, tm, _font, size, texts=texts):
                if text.strip():
                    texts.append((abs(size * (tm[2] * cm[1] + tm[3] * cm[3])), text.strip()))
            page.extract_text(visitor_text=seen)
            sheets.append((float(page.mediabox.width) / 72, float(page.mediabox.height) / 72, texts))
        return sheets

    OPEN_ALL = """(function () { var f, n = 0; while ((f = document.querySelector('.tree-frame [data-fold][aria-expanded="false"]')) && n++ < 99)
        f.dispatchEvent(new MouseEvent('click', {bubbles: true, detail: 1})); })()"""

    def big(self, cdp, kind='descendants', gen=3):
        """The page's chart, started from the invented family of 80 people."""
        cdp.value(f"Object.assign(FHA_CHART.people, {json.dumps(_big_family())}); location.hash = '#start=r&type={kind}&gen={gen}'")
        cdp.wait_for(f"{SVG}.querySelector('.chart-root, .chart-hub').dataset.id === 'r'", 5, 'the big family')
        cdp.frames(3)

    def test_a_printed_descendants_chart_reads_at_arms_length(self):
        for phone in (False, True):
            for big in (False, True):
                with self.subTest(phone=phone, big=big):
                    cdp = self.tab(f'charts.html#start={self.FELIX}&type=descendants&gen=6', phone)
                    if big:
                        self.big(cdp)
                    cdp.value(self.OPEN_ALL)
                    want = set(cdp.value("[...document.querySelectorAll('.tree-frame .chart-node')].map(n => FHA_CHART.people[n.dataset.id].n || 'Private')"))
                    view = cdp.value(f'[{SVG}.getAttribute("viewBox"), {BOX}.scrollLeft]')
                    sheets = self._pdf(cdp, "document.querySelector('[data-chart-orient=landscape]').click()")
                    self.assertGreater(len(sheets), 3 if big else 0)
                    root = 'Ira Hartley' if big else cdp.value(f"FHA_CHART.people['{self.FELIX}'].n")
                    every = ' '.join(t for s in sheets for _, t in s[2])
                    for name in want:
                        self.assertIn(name, every)
                    for n, (width, height, texts) in enumerate(sheets, 1):
                        self.assertAlmostEqual(width, 11, places=1)
                        self.assertIn(f'Descendants of {root}', texts[0][1])
                        self.assertIn(f'Page {n} of {len(sheets)}.' if big else 'The Hartley Family Archive. Printed', ' '.join(t for _, t in texts))
                        for size, text in texts:
                            self.assertGreaterEqual(size, 7.95 if text in want else 6.95, text)
                    # The chart on the screen is as the reader left it.
                    self.assertEqual(cdp.value(f'[{SVG}.getAttribute("viewBox"), {BOX}.scrollLeft]'), view)
                    self.assertFalse(cdp.value("document.body.classList.contains('chart-leaves')"))

    PLACE = f"""(function () {{
        var s = {SVG}.getBoundingClientRect(), b = {BOX}, f = document.activeElement, c = document.querySelector('.chart-card:not([hidden])'),
            k = document.querySelector('[data-chart-key], [data-ptree-key]');
        return {{chart: [s.left, s.top, s.width, s.height].map(Math.round), frame: [b.scrollLeft, b.scrollTop, b.offsetHeight].map(Math.round),
                page: Math.round(scrollY), keyboard: f === document.body ? '' : f.getAttribute('data-id') || f.textContent, card: c ? c.textContent : '',
                cardAt: c ? [c.getBoundingClientRect().left, c.getBoundingClientRect().top].map(Math.round) : [],
                people: document.querySelectorAll('.tree-frame svg .chart-node').length,
                words: k ? k.textContent : '', paper: [document.body.dataset.orient || '', document.body.className]}}; }})()"""

    def zoom_and_move(self, cdp, steps=3):
        """A reader's own place on the page's chart: closer, and to one side."""
        cdp.value("document.querySelector('.tree-frame').scrollIntoView({block: 'center'})")
        for _ in range(steps):
            cdp.value("document.querySelector('[data-chart-zoom=in]').click()")
        cdp.value(f"{BOX}.scrollLeft += 70; {BOX}.scrollTop += 40; scrollBy(0, 35)")
        cdp.frames(4)

    def test_printing_leaves_the_chart_as_the_reader_left_it(self):
        # Printing a Pedigree, or the tree on a person page, opened the chart
        # again: the zoom, the place and the card were gone.
        views = [(p, '') for p in self.PAGES if 'persons/' not in p] + [(f'charts.html#start={BRADFORD}&type=pedigree&gen=6', '')]
        views += [(f'persons/{THOMAS}.html', v) for v in ('hourglass', 'ancestors', 'descendants')]
        window = ("window.dispatchEvent(new Event('beforeprint'))", "window.dispatchEvent(new Event('afterprint'))")
        for phone in (False, True):
            for page, view in views:
                with self.subTest(page=page, view=view, phone=phone):
                    cdp = self.tab(page, phone)
                    if view:
                        cdp.value(f"document.querySelector('[data-ptree-view={view}]').click()")
                    self.zoom_and_move(cdp)
                    # The box nearest the middle of the frame.
                    cdp.value(f"""(function () {{ var b = {BOX}.getBoundingClientRect(), x = (b.left + b.right) / 2, y = (b.top + b.bottom) / 2;
                        function off(n) {{ var r = n.getBoundingClientRect(); return Math.hypot((r.left + r.right) / 2 - x, (r.top + r.bottom) / 2 - y); }}
                        [...{SVG}.querySelectorAll('a[href]')].sort((a, b) => off(a) - off(b))[0].focus({{preventScroll: true}}); }})()""")
                    if page.startswith('charts'):
                        self.key(cdp, 'Enter')    # the card, with the keyboard in it
                    cdp.frames(3)
                    was = cdp.value(self.PLACE)
                    self.assertEqual(bool(was['card']), page.startswith('charts'))
                    cdp.pdf()
                    cdp.frames(4)
                    self.assertEqual(cdp.value(self.PLACE), was)
                    # A print window that stays open for a while, or opens twice.
                    cdp.value(window[0])
                    cdp.frames(4)
                    cdp.value(window[0])
                    cdp.frames(4)
                    cdp.value(window[1])
                    cdp.frames(4)
                    self.assertEqual(cdp.value(self.PLACE), was)

    def test_the_preview_leaves_the_chart_as_the_reader_left_it(self):
        # A phone's Fan came back at its left edge, the start person cut.
        show = "document.querySelector('[data-chart-opt=preview]').click()"
        for phone in (False, True):
            for page in self.PAGES[:3]:
                for steps in (0, 3):
                    with self.subTest(page=page, phone=phone, steps=steps):
                        cdp = self.tab(page, phone)
                        if steps:
                            self.zoom_and_move(cdp, steps)
                        was = cdp.value(self.PLACE)
                        cdp.value(show)
                        cdp.frames(4)
                        cdp.pdf()
                        cdp.frames(4)
                        self.assertEqual(cdp.value("document.querySelector('[data-chart-paper-note]').hidden"), False)
                        cdp.value(show)
                        cdp.value(f"scrollTo(0, {was['page']})")
                        cdp.frames(4)
                        now = cdp.value(self.PLACE)
                        self.assertEqual({k: v for k, v in now.items() if k != 'keyboard'}, {k: v for k, v in was.items() if k != 'keyboard'})

    PAPER = """(function () { var p = document.querySelector('[data-chart-paper]'), t = document.querySelector('[data-chart-tiles]');
        p.value = '%s'; p.dispatchEvent(new Event('change')); t.value = '%d'; t.dispatchEvent(new Event('change'));
        document.querySelector('[data-chart-orient=%s]').click(); })()"""

    def test_a_chart_prints_from_its_preview_as_it_prints_without(self):
        # From the preview a sheet of A4, A3 or Tabloid on its side was
        # followed by an empty one, and one that stands had smaller type.
        def sheets(cdp):
            return [(round(w, 1), round(h, 1), [(round(size, 1), text) for size, text in texts]) for w, h, texts in self._pdf(cdp)]
        for kind in ('fan', 'pedigree', 'descendants'):
            for paper in ('letter', 'a4', 'tabloid', 'a3'):
                for way in ('landscape', 'portrait'):
                    with self.subTest(kind=kind, paper=paper, way=way):
                        cdp = self.tab(f'charts.html#start={EDITH}&type={kind}')
                        cdp.value(self.PAPER % (paper, 1, way))
                        want = sheets(cdp)
                        self.assertTrue(all(texts for _, _, texts in want))
                        cdp.value("document.querySelector('[data-chart-opt=preview]').click()")
                        self.assertEqual(sheets(cdp), want)

    def test_a_pedigree_side_by_side_prints_at_arms_length(self):
        for people in (_ancestors(gens=6), _narrowing()):
            for way in ('landscape', 'portrait'):
                with self.subTest(people=len(people), way=way):
                    cdp = self.tab(self.PAGES[0])
                    cdp.value(f"Object.assign(FHA_CHART.people, {json.dumps(people)}); location.hash = '#start=a1&type=pedigree&gen=6'")
                    cdp.wait_for(f"{SVG}.querySelector('.chart-root').dataset.id === 'a1'", 5, 'the invented family')
                    cdp.value(self.PAPER % ('letter', 2, way))
                    sheets = self._pdf(cdp)
                    self.assertEqual(len(sheets), 2)
                    for _, _, texts in sheets:
                        self.assertGreater(len(texts), 8)
                        for size, text in texts:
                            self.assertGreaterEqual(size, 6.95 if re.match(r'\d', text) else 7.95, text)

    def test_the_orientation_that_looks_pressed_is_the_one_that_prints(self):
        # "Landscape" looked pressed while Descendants printed upright, and
        # "Portrait" while a Pedigree of five generations was turned.
        pressed = "document.querySelector('[data-chart-orient][aria-pressed=true]').dataset.chartOrient"
        why = "(function () { var w = document.querySelector('[data-chart-why]'); return w.hidden ? '' : w.textContent; })()"
        turned = set()
        for page in ('the invented family', f'charts.html#start={self.FELIX}&type=descendants&gen=6',
                     f'charts.html#start={BRADFORD}&type=pedigree&gen=5', f'charts.html#start={BRADFORD}&type=pedigree&gen=3',
                     f'charts.html#start={BRADFORD}&type=fan'):
            for way in ('', 'landscape', 'portrait'):
                with self.subTest(page=page, way=way):
                    cdp = self.tab(page if page.startswith('charts') else self.PAGES[0])
                    if not page.startswith('charts'):
                        self.big(cdp)
                    cdp.value("document.querySelector('.chart-panel-print').parentNode.open = true")
                    if way:
                        cdp.value(f"document.querySelector('[data-chart-orient={way}]').click()")
                    cdp.frames(4)
                    looks = cdp.value(pressed)
                    sheets = self._pdf(cdp)
                    self.assertEqual(looks, 'landscape' if sheets[0][0] > sheets[0][1] else 'portrait')
                    # Turned against the reader's choice, it says why.
                    self.assertEqual(cdp.value(why), '' if way in ('', looks) else
                                     f'In {way} the names would print too small to read, so the chart prints in {looks}.')
                    turned.add((way, looks))
                    cdp.value("document.querySelector('[data-chart-opt=preview]').click()")
                    cdp.frames(2)
                    self.assertEqual(cdp.value(pressed), looks)
                    sheet = cdp.value("(function () { var r = document.querySelector('.chart-tile, .chart-leaf').getBoundingClientRect(); return r.width > r.height; })()")
                    self.assertEqual(sheet, looks == 'landscape')
                    self.assertIn(f' paper, {looks}, on {"one page" if len(sheets) == 1 else f"{len(sheets)} pages"}.',
                                  cdp.value("document.querySelector('[data-chart-paper-note]').textContent"))
        self.assertIn(('', 'portrait'), turned)
        self.assertIn(('portrait', 'landscape'), turned)

    def test_the_words_say_when_each_side_of_the_family_has_its_own_sheet(self):
        cdp = self.tab(self.PAGES[0])
        cdp.value(f"Object.assign(FHA_CHART.people, {json.dumps(_ancestors(gens=6))}); location.hash = '#start=a1&type=pedigree&gen=6'")
        cdp.wait_for(f"{SVG}.querySelector('.chart-root').dataset.id === 'a1'", 5, 'the invented family')
        note = "document.querySelector('[data-chart-paper-note]').textContent"
        for tiles, why in ((1, ''), (2, 'Side by side the names would print too small to read, so each side of the family has a page of its own.')):
            with self.subTest(tiles=tiles):
                cdp.value(self.PAPER % ('letter', tiles, 'landscape'))
                cdp.value("document.querySelector('.chart-panel-print').parentNode.open = true")
                cdp.value("document.querySelector('[data-chart-opt=preview]').click()")
                cdp.frames(3)
                self.assertIn('on 2 pages, one for each side of the family.', cdp.value(note))
                self.assertEqual(cdp.value("document.querySelector('[data-chart-why]').textContent"), why)
                self.assertEqual(len(self._pdf(cdp)), 2)
                cdp.value("document.querySelector('[data-chart-opt=preview]').click()")

    def test_the_preview_shows_every_sheet_that_prints(self):
        # A Pedigree of six generations prints on two sheets, and its preview
        # squeezed both sides of the family on to one; so it did a Pedigree or
        # a Fan spread over two or four.
        up = """[...document.querySelectorAll('.chart-page svg.family-chart')].filter(s => s.getBoundingClientRect().height)
            .map(s => [s.getAttribute('viewBox'), [...s.querySelectorAll('text')].map(t => t.textContent).join('')])"""
        for phone in (False, True):
            for kind, gen, tiles, many in (('pedigree', 6, 1, 2), ('pedigree', 4, 1, 1), ('pedigree', 4, 2, 2), ('fan', 4, 1, 1), ('fan', 4, 4, 4)):
                for paper in ('letter', 'a4'):
                    with self.subTest(phone=phone, kind=kind, gen=gen, tiles=tiles, paper=paper):
                        cdp = self.tab(self.PAGES[0], phone)
                        cdp.value(f"Object.assign(FHA_CHART.people, {json.dumps(_ancestors(gens=6))}); location.hash = '#start=a1&type={kind}&gen={gen}'")
                        cdp.wait_for(f"{SVG}.querySelector('.chart-root, .chart-hub').dataset.id === 'a1'", 5, 'the invented family')
                        cdp.value(self.PAPER % (paper, tiles, 'landscape'))
                        # What the printer gets from a reader who never looks at the preview.
                        cdp.paper()
                        cdp.value("window.dispatchEvent(new Event('beforeprint'))")
                        prints = cdp.value(up)
                        cdp.value("window.dispatchEvent(new Event('afterprint'))")
                        cdp.send('Emulation.setEmulatedMedia', media='')
                        cdp.value("document.querySelector('[data-chart-opt=preview]').click()")
                        self.assertEqual(cdp.value(up), prints)
                        sheets = [''.join(t for _, t in s[2]).replace(' ', '') for s in self._pdf(cdp)]
                        self.assertEqual([len(prints), len(sheets)], [many, many])
                        if tiles == 1:
                            for (_, words), sheet in zip(prints, sheets):
                                self.assertIn(words.replace(' ', ''), sheet)

    def test_the_preview_shows_the_sheets_that_print(self):
        for phone in (False, True):
            with self.subTest(phone=phone):
                cdp = self.tab(f'charts.html#start={self.FELIX}&type=descendants&gen=6', phone)
                got = cdp.value("""(function () { document.querySelector('[data-chart-opt=preview]').click();
                    var l = [...document.querySelectorAll('.chart-leaf')], r = l[0].getBoundingClientRect();
                    return [l.length, r.right <= innerWidth && r.width > 200, document.querySelector('[data-chart-sheet]').offsetHeight,
                            document.querySelector('[data-chart-across]').hidden, document.querySelector('[data-chart-paper-note]').textContent]; })()""")
                sheets = self._pdf(cdp)
                self.assertEqual(got[0], len(sheets))
                self.assertEqual(got[1:4], [True, 0, True])
                self.assertIn('on one page' if len(sheets) == 1 else f'on {len(sheets)} pages', got[4])
                cdp.value("document.querySelector('[data-chart-opt=preview]').click()")
                self.assertTrue(cdp.value(f'{SVG}.getBoundingClientRect().height > 50'))


if __name__ == '__main__':
    unittest.main()
