"""
test_site_tree_frame.py: the one frame every family tree on the site sits in
(vendor/fha-frame.js), on the Charts page, a person page and the
relationship page.

What a relative gets:
- A chart is held and moved like a map: drag it, zoom with Ctrl and the
  wheel or two fingers at the pointer, three buttons in the corner.
- The page always scrolls past a chart: a plain wheel and one finger never
  catch on it.
- A drag never counts as a click. On the Charts page a click opens a small
  card beside the box ("Her page", "Start here"); elsewhere a box is a link.
- Names open at 14px and years at 12, and the Charts page's controls are
  short enough that the chart is on the first screen.
- By keyboard a chart is one Tab stop, and the arrow keys go box to box.
"""

import importlib.util
import json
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
                                 clear: s.right <= t.left + 1, high: s.height, window: innerHeight}}; }})()""")
                    self.assertTrue(got['inside'], got)
                    self.assertTrue(got['clear'], got)
                    self.assertLess(got['high'], got['window'])

    def test_the_controls_are_one_row_and_the_chart_is_on_the_first_screen(self):
        cdp = self.tab(self.PAGES[0])
        got = cdp.value("""(function () { var tops = Array.prototype.map.call(document.querySelector('.chart-bar').children, function (c) {
            var r = c.getBoundingClientRect(); return Math.round(r.top + r.height / 2); });
            return {tops: tops, chart: document.querySelector('.tree-frame').getBoundingClientRect().top}; })()""")
        self.assertEqual(len(got['tops']), 5)
        self.assertLessEqual(max(got['tops']) - min(got['tops']), 2, got)
        self.assertLess(got['chart'], 480)
        for page in self.PAGES[:3]:
            phone = self.tab(page.replace('&gen=5', ''), phone=True)
            top = phone.value("document.querySelector('.chart-root, .chart-hub').getBoundingClientRect().top")
            self.assertLess(top, 780, 'the person the chart starts from is below the first screen')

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


if __name__ == '__main__':
    unittest.main()
