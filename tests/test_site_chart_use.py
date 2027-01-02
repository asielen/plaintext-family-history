"""test_site_chart_use.py - the charts act the way a relative expects, and
draw an awkward family right (TOOLING §12 "Charts page").

- Cousins who married are both descendants already: the second box says
  "shown above" and their children are drawn once.
- A row of children never hangs from a line that runs through a brother.
- A printed pedigree keeps the colours its key explains.
- The relationship page draws a marriage as the double line and colours men
  and women, as every other chart does.
- A name is written whole where the chart has room for it.
- A click low in a long chart is seen to do something; zooming keeps the
  middle of the chart and the button where they are.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

from test_site_charts import _node  # noqa: E402
from test_site_event_story_family_fixes import CHROME, site  # noqa: E402
from example_site import example_site  # noqa: E402
from _cdp import Cdp  # noqa: E402  (one Chrome for the whole run)

RELATE_JS = ROOT / 'tools' / 'templates' / 'vendor' / 'fha-relate.js'
HAS_NODE = shutil.which('node') is not None
LONG = 'Bartholomew Maximilian Hartley-Wickstead'


def _person(name, sex, *parents, sp=(), years='1850–1900'):
    return {'n': name, 'y': years, 's': sex, 'u': 'persons/x.html',
            'p': [[k, '', ''] for k in parents], 'sp': [list(s) for s in sp]}


# Thomas and Margaret's grandchildren Calvin (Ada's son) and Ellen (Warren's
# daughter) married, and had Ethel.
COUSINS = {'start': 'p-t', 'people': {
    'p-t': _person('Thomas Hartley', 'm', sp=[['p-m', '1870']]),
    'p-m': _person('Margaret Cole', 'f', sp=[['p-t', '1870']]),
    'p-a': _person('Ada Hartley', 'f', 'p-t', 'p-m', years='1871–1930'),
    'p-w': _person('Warren Hartley', 'm', 'p-t', 'p-m', years='1873–1930'),
    'p-c': _person('Calvin Webb', 'm', 'p-a', sp=[['p-e', '1920']]),
    'p-e': _person('Ellen Hartley', 'f', 'p-w', sp=[['p-c', '1920']]),
    'p-z': _person('Ethel Webb', 'f', 'p-c', 'p-e')}}


@unittest.skipUnless(HAS_NODE, 'node is not installed')
class AwkwardFamilyTests(unittest.TestCase):
    def _descendants(self, data):
        return _node("out(C.draw(data, C.initialState(data, '#type=descendants&gen=5')).svg)", data)

    def test_cousins_who_married_are_marked_the_second_time(self):
        svg = self._descendants(COUSINS)
        labels = re.findall(r'data-id="[^"]*"[^>]* aria-label="([^"]*)"', svg)    # the people's boxes, not the folds
        self.assertEqual(sum('Ethel Webb' in x for x in labels), 1)   # their child once
        for name in ('Calvin Webb', 'Ellen Hartley'):
            boxes = [x for x in labels if name in x]
            self.assertEqual(['shown above' in x for x in boxes], [False, True], name)
        self.assertEqual(svg.count('(shown above)'), 2)

    def test_a_long_name_is_whole_in_descendants(self):
        data = {'start': 'p-t', 'people': {'p-t': _person('Thomas Hartley', 'm'),
                                           'p-l': _person(LONG, 'm', 'p-t')}}
        svg = self._descendants(data)
        self.assertIn('>' + LONG + '<', svg)

    def test_no_line_to_the_next_row_of_children_runs_through_a_brother(self):
        # A man married three times, on a phone, with three children whose
        # mother is not recorded: the third sits in a second row.
        kid = lambda n: {'kind': 'shown', 'name': n, 'url': 'x.html', 'years': '', 'sex': 'm'}  # noqa: E731
        me = dict(kid('Thomas Hartley'), me=True)
        wed = lambda n: {'type': 'union', 'kind': 'marriage', 'short': 'm. 1900', 'label': '',  # noqa: E731
                         'children': [], 'order': n, 'nth': n, 'numbered': True}
        model = {'name': 'Thomas Hartley', 'parents': [kid('Caleb'), kid('Chastina')],
                 'line': [{'type': 'box', 'box': me}, dict(wed(1), children=[kid('Only')]),
                          {'type': 'box', 'box': kid('Margaret')}],
                 'extra': [{'type': 'union', 'kind': 'other', 'children': [kid('One'), kid('Two'), kid('Three')]}],
                 'stack': [dict(wed(2), spouse=kid('Harriet')), dict(wed(3), spouse=kid('Ida'))]}
        svg = _node('out(C.hourglassSvg(data, {width: 350}))', model)
        boxes = [tuple(map(float, m)) for m in re.findall(
            r'<rect x="([-\d.]+)" y="([-\d.]+)" width="([\d.]+)" height="([\d.]+)" rx="6"', svg)]
        self.assertGreaterEqual(len(boxes), 9)
        for x, y1, y2 in re.findall(r'M([-\d.]+) ([-\d.]+)V([-\d.]+)"', svg):
            x, y1, y2 = float(x), *sorted((float(y1), float(y2)))
            for bx, by, bw, bh in boxes:
                self.assertFalse(bx < x < bx + bw and y1 < by + bh - 1 and y2 > by + 1,
                                 f'the line at {x} from {y1} to {y2} runs through the box at {bx}, {by}')

    def test_an_adopted_child_says_so_in_the_hourglass(self):
        box = {'kind': 'shown', 'name': LONG, 'url': 'x.html', 'years': '1912 to 1976', 'sex': 'm', 'tie': 'adopted'}
        model = {'name': 'T', 'parents': [], 'line': [
            {'type': 'box', 'box': {'kind': 'shown', 'name': 'T', 'me': True}},
            {'type': 'union', 'kind': 'other', 'children': [box, dict(box, name='Arno Hartley')]}]}
        svg = _node('out(C.hourglassSvg(data, {width: 900}))', model)
        self.assertEqual(len(re.findall(r'\(adopted\)</text>', svg)), 2)

    def test_the_relationship_tree_marries_and_colours_like_the_other_charts(self):
        script = ("const R = require(process.argv[1]); const chart = JSON.parse(process.argv[2]);"
                  "process.stdout.write(JSON.stringify(R.render(chart, {}, R.buildGraph(chart, {}), {a: 'p-a', b: 'p-w', c: '', r: 0})));")
        r = subprocess.run(['node', '-e', script, str(RELATE_JS), json.dumps(COUSINS)],
                           capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(r.returncode, 0, r.stderr)
        out = json.loads(r.stdout)
        line = re.search(r'<path class="([^"]*relate-couple[^"]*)" d="([^"]*)"', out['svg'])
        self.assertIn('chart-marriage', line.group(1))
        self.assertEqual(line.group(2).count('H'), 2)      # two lines, close together
        self.assertIn('chart-sex-m', out['svg'])
        self.assertIn('chart-sex-f', out['svg'])
        self.assertIn('Blue: a man. Purple: a woman.', out['key'])


@unittest.skipUnless(CHROME, 'Chrome is not installed')
class InTheBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = example_site(site)[0]

    def _open(self, page, ready, phone=False):
        cdp = Cdp(CHROME, 1440, 900, shared=True)
        self.addCleanup(cdp.close)
        if phone:
            cdp.phone()
        cdp.open((self.out / page.split('#')[0]).as_uri() + ('#' + page.split('#')[1] if '#' in page else ''))
        cdp.wait_for(ready, 30)
        return cdp

    CHART = "!!document.querySelector('[data-chart-body] svg.family-chart')"

    def test_a_printed_pedigree_keeps_the_colours_its_key_names(self):
        cdp = self._open('charts.html#type=pedigree', self.CHART)
        cdp.value("window.dispatchEvent(new Event('beforeprint'))")
        self.assertIn('Blue: a man', cdp.value("document.querySelector('.chart-tile .chart-print-legend').textContent"))
        self.assertGreater(cdp.value("document.querySelectorAll('.chart-tile .chart-sex-m').length"), 0)

    def test_the_buttons_stay_in_sight_on_a_long_chart(self):
        for phone in (True, False):
            with self.subTest(phone=phone):
                cdp = self._open('charts.html#type=descendants', self.CHART, phone)
                cdp.value("var b = document.querySelector('[data-chart-body]'); b.style.height = '4000px';"
                          "window.scrollTo(0, b.getBoundingClientRect().top + 1500)")
                cdp.frames()
                box = cdp.value("(function () { var r = document.querySelector('.tree-frame-buttons')"
                                ".getBoundingClientRect(); return [r.top, r.bottom, innerHeight]; })()")
                self.assertGreaterEqual(box[0], -1)
                self.assertLessEqual(box[1], box[2] + 1)

    def test_zooming_keeps_the_middle_of_the_chart_and_the_button_in_place(self):
        # The middle of what can be seen: on a phone the buttons' strip hides
        # the rest. The pedigree is wider than the phone, and the descendants
        # run on below its first screen.
        seen = ("(function () { var b = document.querySelector('[data-chart-body]'), r = b.getBoundingClientRect(),"
                " svg = b.querySelector('svg'), s = svg.getBoundingClientRect(), z = document.querySelector('[data-chart-zoom=in]'),"
                " foot = document.querySelector('.tree-frame-buttons').getBoundingClientRect().top;"
                " return [(r.left + b.clientWidth / 2 - s.left) / s.width, z.getBoundingClientRect().top,"
                " ((Math.max(r.top, 0) + Math.min(r.bottom, foot)) / 2 - s.top) / s.height * svg.viewBox.baseVal.height]; })()")
        for page in ('charts.html#type=pedigree&gen=5', 'charts.html#start=p-075114a0f8&type=descendants'):
            with self.subTest(page=page):
                cdp = self._open(page, self.CHART, True)
                cdp.value("document.querySelector('[data-chart-body]').scrollLeft = 120")
                cdp.frames()
                before = cdp.value(seen)
                cdp.value("document.querySelector('[data-chart-zoom=in]').click()")
                cdp.frames()
                after = cdp.value(seen)
                self.assertAlmostEqual(before[0], after[0], delta=0.02)
                self.assertAlmostEqual(before[1], after[1], delta=2)
                self.assertAlmostEqual(before[2], after[2], delta=1)


if __name__ == '__main__':
    unittest.main()
