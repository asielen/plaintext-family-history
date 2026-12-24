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
from unittest import mock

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
        # A build of its own: the file tells of the last build of the archive, and the shared
        # one may be older than another class's private preview, which has more pages.
        cls.out, cls.result = example.example_site(site, copy=3)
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


    def test_full_build_says_so_and_has_its_own_file(self):
        self.assertTrue(self.data['full'])
        self.assertEqual(self.data['passes'], 1)
        mode = self.data['mode']
        self.assertEqual(mode, 'standalone')     # the build this class reads
        full = self.path.with_name(f'last-full-timings-{mode}.json')
        self.assertEqual(json.loads(full.read_text(encoding='utf-8')), self.data)


class SecondPass(unittest.TestCase):
    """A build run twice (the build-twice fallback, or a quick build that
    turned into a full one) reports both passes, not just the last."""

    def timer(self, secs, made, reused):
        t = site_status.BuildTimer()
        t.begin('persons')
        t.end()
        t.seconds['persons'] = secs
        t.pictures['made'], t.pictures['reused'] = made, reused
        t.page_time('persons/a.html', secs)
        return t

    def test_absorb_adds_seconds_pictures_and_counts_passes(self):
        first, second = self.timer(10.0, 5, 0), self.timer(3.0, 0, 5)
        second.absorb(first)
        report = second.report(mode='shared')
        self.assertAlmostEqual(report['phases']['persons']['seconds'], 13.0, places=1)
        self.assertEqual(report['pictures'], {'made': 5, 'reused': 5, 'failed': 0})
        self.assertEqual(report['passes'], 2)
        paths = [row['path'] for row in report['slowest_pages']]
        self.assertEqual(paths, ['persons/a.html'])   # one row per page
        self.assertEqual(report['slowest_pages'][0]['seconds'], 10.0)

    def test_two_passes_still_list_the_twenty_slowest_pages(self):
        # Both passes time the same 30 pages: the list is still 20 pages
        # long, one row each, at the slower of its two times.
        first, second = site_status.BuildTimer(), site_status.BuildTimer()
        for i in range(30):
            first.page_time(f'persons/p{i}.html', 1.0 + i)
            second.page_time(f'persons/p{i}.html', 0.5 + i)
        second.absorb(first)
        rows = second.report(mode='shared')['slowest_pages']
        self.assertEqual(len(rows), site_status.SLOWEST)
        self.assertEqual(rows[0], {'path': 'persons/p29.html', 'seconds': 30.0})
        self.assertEqual(len({r['path'] for r in rows}), site_status.SLOWEST)

    def test_a_shared_page_counts_the_work_before_its_write(self):
        # A list page that spends 10 s gathering its facts and 0.1 s writing
        # is a 10.1 s page: the time since the previous page (or the stage's
        # start) is the page's.
        clock = iter([0.0, 10.1, 10.5])
        t = site_status.BuildTimer()
        with mock.patch.object(site_status.time, 'perf_counter', lambda: next(clock)):
            t.begin('shared')                                  # the stage starts at 0.0
            self.assertAlmostEqual(t.page_written(), 10.1)     # facts gathered, page written
            self.assertAlmostEqual(t.page_written(), 0.4)      # the next page starts from 10.1

    def test_quick_build_leaves_the_last_full_file_alone(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.timer(1.0, 0, 0).write(root, mode='shared', full=True)
            self.timer(2.0, 0, 0).write(root, mode='shared', full=False)
            last = json.loads((root / site_status.TIMINGS_FILE).read_text(encoding='utf-8'))
            full = json.loads((root / '.cache' / 'site-builds'
                               / 'last-full-timings-shared.json').read_text(encoding='utf-8'))
            self.assertFalse(last['full'])
            self.assertTrue(full['full'])
            self.assertEqual(full['phases']['persons']['seconds'], 1.0)


if __name__ == '__main__':
    unittest.main()
