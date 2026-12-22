"""test_site_map_moving.py - moving about on the family map (TOOLING §12,
"Family map").

The page scrolls past the map, by wheel and by one finger, as it does past a
picture in the viewer: a relative on a phone was held on the map and could
not get past it. The two zoom buttons, the wheel with Ctrl held, and two
fingers zoom it.
"""
from __future__ import annotations

import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

from test_site_event_story_family_fixes import CHROME, site  # noqa: E402
from example_site import example_site  # noqa: E402
from _cdp import Cdp  # noqa: E402  (one Chrome for the whole run)


def _pinch(cdp, x, y, start=30, end=90):
    def points(r):
        return [{'x': x - r, 'y': y, 'id': 1}, {'x': x + r, 'y': y, 'id': 2}]
    cdp.send('Input.dispatchTouchEvent', type='touchStart', touchPoints=points(start))
    for i in range(1, 9):
        cdp.send('Input.dispatchTouchEvent', type='touchMove', touchPoints=points(start + (end - start) * i / 8))
    cdp.send('Input.dispatchTouchEvent', type='touchEnd', touchPoints=[])


@unittest.skipUnless(CHROME, 'Chrome is not installed')
class MovingAboutTests(unittest.TestCase):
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

    MAP = "!!document.querySelector('#fha-map .map-pin')"
    SCALE = "d3.zoomTransform(document.querySelector('#fha-map svg')).k"
    MIDDLE = ("(function () { var s = document.querySelector('#fha-map svg'); s.scrollIntoView({block: 'center'});"
              " var r = s.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; })()")

    def test_the_wheel_scrolls_the_page_past_the_map_and_ctrl_zooms_it(self):
        cdp = self._open('map.html', self.MAP)
        x, y = cdp.value(self.MIDDLE)
        cdp.value('window.__held = null; addEventListener("wheel", function (e) { __held = e.defaultPrevented; })')

        def wheel(modifiers):
            cdp.value('window.__held = null')
            cdp.send('Input.dispatchMouseEvent', type='mouseWheel', x=x, y=y, deltaX=0, deltaY=-100, modifiers=modifiers)
            cdp.wait_for('window.__held !== null || ' + self.SCALE + ' > 1')
            cdp.frames()
        wheel(0)
        self.assertEqual(cdp.value(self.SCALE), 1)
        self.assertIs(cdp.value('window.__held'), False)     # the page scrolls
        x, y = cdp.value(self.MIDDLE)
        wheel(2)
        self.assertGreater(cdp.value(self.SCALE), 1)
        self.assertLess(cdp.value(self.SCALE), 2)            # one notch, one step

    def test_the_maps_buttons_zoom_it(self):
        cdp = self._open('map.html', self.MAP)
        for how, compare in (('in', self.assertGreater), ('out', self.assertAlmostEqual)):
            cdp.value(f"document.querySelector('[data-map-zoom={how}]').click()")
            compare(cdp.value(self.SCALE), 1)

    def test_one_finger_scrolls_past_the_map_and_two_zoom_it(self):
        cdp = self._open('map.html', self.MAP, True)
        x, y = cdp.value(self.MIDDLE)
        start = cdp.value('scrollY')
        cdp.send('Input.dispatchTouchEvent', type='touchStart', touchPoints=[{'x': x, 'y': y, 'id': 1}])
        for i in range(1, 11):
            cdp.send('Input.dispatchTouchEvent', type='touchMove', touchPoints=[{'x': x, 'y': y - 15 * i, 'id': 1}])
            time.sleep(0.016)
        cdp.send('Input.dispatchTouchEvent', type='touchEnd', touchPoints=[])
        cdp.wait_for(f'scrollY > {start} + 50', what='the page to scroll past the map')
        x, y = cdp.value(self.MIDDLE)
        cdp.frames(10)
        _pinch(cdp, x, y)
        cdp.wait_for(self.SCALE + ' > 1.2', what='two fingers to zoom the map')


if __name__ == '__main__':
    unittest.main()
