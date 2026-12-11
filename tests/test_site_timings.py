"""
test_site_timings.py: every `fha site` build leaves a timing file, so an owner
can see where a long build spent its time.

The file is `.cache/site-builds/last-timings.json`: seconds and page count per
phase, pictures made, reused and failed, and the slowest pages by output path.
The phase names come from one list in `tools/site_status.py`.
"""

import importlib.util
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import site_status  # noqa: E402
import example_site as example  # noqa: E402

# site.py's stem collides with the stdlib `site` module, so it is loaded by
# path under a private name (as tests/test_site_search.py does).
_spec = importlib.util.spec_from_file_location('fha_site_timings', ROOT / 'tools' / 'site.py')
site = importlib.util.module_from_spec(_spec)
sys.modules['fha_site_timings'] = site
_spec.loader.exec_module(site)


class TimingFile(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out, cls.result = example.example_site(site)
        path = example._archive() / site_status.TIMINGS_FILE
        cls.path = path
        cls.data = json.loads(path.read_text(encoding='utf-8')) if path.exists() else None

    def test_file_is_written(self):
        self.assertEqual(self.result['status'], 'ok')
        self.assertIsNotNone(self.data, 'no last-timings.json after a build')
        self.assertFalse(self.path.with_suffix('.tmp').exists())

    def test_phase_names_come_from_the_list(self):
        names = list(self.data['phases'])
        self.assertTrue(names)
        self.assertTrue(set(names) <= set(site_status.PHASES), names)
        # kept in build order
        self.assertEqual(names, [k for k in site_status.PHASES if k in names])
        for key, row in self.data['phases'].items():
            self.assertEqual(row['group'], site_status.PHASE_GROUP[key])
            self.assertIn(row['group'], site_status.GROUPS)
            self.assertGreaterEqual(row['seconds'], 0)
        for key in ('ready', 'sources', 'persons', 'shared', 'finish'):
            self.assertIn(key, names)
        self.assertGreater(self.data['phases']['persons']['pages'], 0)

    def test_every_phase_maps_to_one_group_in_order(self):
        self.assertEqual(set(site_status.PHASE_GROUP.values()), set(site_status.GROUPS))
        order = [site_status.GROUPS.index(site_status.PHASE_GROUP[k]) for k in site_status.PHASES]
        self.assertEqual(order, sorted(order))

    def test_pictures_and_slowest_pages(self):
        self.assertEqual(set(self.data['pictures']), {'made', 'reused', 'failed'})
        slow = self.data['slowest_pages']
        self.assertTrue(0 < len(slow) <= 20)
        seconds = [row['seconds'] for row in slow]
        self.assertEqual(seconds, sorted(seconds, reverse=True))
        for row in slow:
            self.assertTrue(row['path'].endswith('.html'), row['path'])
            self.assertTrue((self.out / row['path']).exists(), row['path'])


if __name__ == '__main__':
    unittest.main()
