"""
test_site_tree_frame.py: the one frame every family tree on the site sits in
(vendor/fha-frame.js), on the Charts page, a person page and the
relationship page.

What a relative gets:
- A chart is held and moved like a map: drag it, zoom with Ctrl and the
  wheel or two fingers at the pointer, three buttons in the corner, or under
  the chart on a phone, never over a person.
- The page always scrolls past a chart: a plain wheel and one finger never
  catch on it.
- A drag never counts as a click. On the Charts page a click opens a small
  card beside the box ("Her page", "Start here"); elsewhere a box is a link.
- Names open at 14px and years at 12, and the Charts page's controls are
  short enough that the chart is on the first screen: one row on a desktop,
  boxes that line up on a phone.
- On Descendants a family folds away beside its couple, and "+ 14 below"
  says how many people a fold or the generations setting hides.
- Descendants prints on as many sheets as its names need to stay readable,
  each with the start person's name.
- By keyboard a chart is one Tab stop, and the arrow keys go box to box.
"""

import importlib.util
import io
import json
import re
import shutil
import sys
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
        return [(m[0], float(m[1])) for m in re.findall(r'data-id="([^"]+)"[^>]*><rect x="[-\d.]+" y="([-\d.]+)"', page['svg'])]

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
            for _key, y in boxes:
                self.assertGreaterEqual(y, top)
                self.assertLessEqual(y + 36, top + height)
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

    def tab(self, page, phone=False, width=1440, height=900):
        cdp = Cdp(CHROME, width, height, shared=True)
        self.addCleanup(cdp.close)
        if phone:
            cdp.phone()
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

    def test_a_drag_moves_the_chart_and_is_never_a_click(self):
        for page in (self.PAGES[0], self.PAGES[3]):
            with self.subTest(page=page):
                cdp = self.tab(page)
                cdp.value(f"{BOX}.scrollIntoView({{block: 'center'}})")
                for _ in range(3):
                    cdp.value("document.querySelector('[data-chart-zoom=\"in\"]').click()")
                link = cdp.wait_for(f"""(function () {{
                    var b = {BOX}.getBoundingClientRect(), hit = null;
                    {SVG}.querySelectorAll('a.chart-node').forEach(function (a) {{
                      var r = a.getBoundingClientRect(), x = r.left + r.width / 2, y = r.top + r.height / 2;
                      if (!hit && x > b.left + 150 && x < b.right - 150 && y > Math.max(b.top, 0) && y < Math.min(b.bottom, innerHeight)
                          && a.contains(document.elementFromPoint(x, y))) hit = [x, y];
                    }});
                    return hit; }})()""", 5, 'a box to take hold of')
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
                                 clear: s.right <= t.left + 1 || s.bottom <= t.top + 1, high: s.height, window: innerHeight}}; }})()""")
                    self.assertTrue(got['inside'], got)
                    self.assertTrue(got['clear'], got)
                    self.assertLess(got['high'], got['window'])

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
                    self.assertEqual(cdp.value(self.UNDER), [], 'on the first view')
                    for view in ('the first view', 'the end of the chart'):
                        for along in range(0, 400, 50):
                            cdp.value(f'{BOX}.scrollLeft = {along}')
                            self.assertEqual(cdp.value(self.UNDER), [], f'{view}, moved {along} pixels along')
                        cdp.value("document.querySelector('.tree-frame-buttons').scrollIntoView({block: 'end'})")
                        cdp.frames(3)
                    # On a phone the buttons are under the chart, in the frame.
                    if phone:
                        got = cdp.value(f"""(function () {{ var f = document.querySelector('.tree-frame').getBoundingClientRect(), b = {BOX}.getBoundingClientRect(),
                            t = [...document.querySelectorAll('.tree-frame-buttons button')].map(x => x.getBoundingClientRect());
                            return [t.map(r => Math.round(r.top)), t[0].top - b.bottom, f.bottom - t[0].bottom, f.right - t[2].right, t[1].left - t[0].right]; }})()""")
                        self.assertEqual(len(set(got[0])), 1, 'side by side')
                        for space in got[1:]:
                            self.assertGreater(space, 0)
                            self.assertLess(space, 12)

    def test_a_drawing_with_room_for_the_buttons_stands_in_the_middle(self):
        got = node(FRAME_JS, 'out([M.beside(896, 1000), M.beside(897, 1000), M.fitScale(2000, 100, 1000, 500, 1.4), M.fitScale(100, 100, 1000, 500, 1.4)]);')
        self.assertEqual(got, [False, True, 0.5, 1.4])

    # Every person on the chart takes one of the long names in turn, and the
    # chart is drawn again.
    LONG = """(function () { var p = FHA_CHART.people, names = %s;
        Object.keys(p).filter(k => !p[k].pv).forEach(function (k, i) { p[k].n = names[i %% names.length]; });
        location.hash = location.hash.replace(/&gen=.|$/, '&gen=4'); })()""" % json.dumps(LONG_NAMES)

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



if __name__ == '__main__':
    unittest.main()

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

    def test_a_printed_descendants_chart_reads_at_arms_length(self):
        for phone in (False, True):
            with self.subTest(phone=phone):
                cdp = self.tab(f'charts.html#start={self.FELIX}&type=descendants&gen=6', phone)
                cdp.value(self.OPEN_ALL)
                want = set(cdp.value("[...document.querySelectorAll('.tree-frame .chart-node')].map(n => FHA_CHART.people[n.dataset.id].n || 'Private')"))
                view = cdp.value(f'[{SVG}.getAttribute("viewBox"), {BOX}.scrollLeft]')
                sheets = self._pdf(cdp, "document.querySelector('[data-chart-orient=landscape]').click()")
                self.assertGreater(len(sheets), 1)
                root = cdp.value(f"FHA_CHART.people['{self.FELIX}'].n")
                every = ' '.join(t for s in sheets for _, t in s[2])
                for name in want:
                    self.assertIn(name, every)
                for n, (width, height, texts) in enumerate(sheets, 1):
                    self.assertAlmostEqual(width, 11, places=1)
                    self.assertIn(f'Descendants of {root}', texts[0][1])
                    self.assertIn(f'Page {n} of {len(sheets)}.', ' '.join(t for _, t in texts))
                    for size, text in texts:
                        self.assertGreaterEqual(size, 7.95 if text in want else 6.95, text)
                # The chart on the screen is as the reader left it.
                self.assertEqual(cdp.value(f'[{SVG}.getAttribute("viewBox"), {BOX}.scrollLeft]'), view)
                self.assertFalse(cdp.value("document.body.classList.contains('chart-leaves')"))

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

