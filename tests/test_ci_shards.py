"""CI's test shards run every test exactly once.

CI splits the suite into parallel jobs (tests.yml, one per shard) and
tests/ci_shards.py decides which files each job runs. A file left out of
every shard would let a broken tool reach the family unchecked; a file in
two shards would only waste time. These tests hold the split to "every
test file in exactly one shard" for the shard count tests.yml uses, and
check that pytest's own collection agrees with the file list the split
starts from.
"""

import sys
import unittest
from pathlib import Path

import yaml

TESTS_DIR = Path(__file__).resolve().parent
REPO = TESTS_DIR.parent
sys.path.insert(0, str(TESTS_DIR))

import ci_shards  # noqa: E402


def workflow_shard_count():
    """The number of shards in tests.yml's matrix."""
    text = (REPO / '.github' / 'workflows' / 'tests.yml').read_text(encoding='utf-8')
    workflow = yaml.safe_load(text)
    return len(workflow['jobs']['pytest']['strategy']['matrix']['shard'])


class ShardSplitTests(unittest.TestCase):

    def assert_partition(self, files, groups):
        flat = [f for g in groups for f in g]
        self.assertEqual(sorted(flat), sorted(files))
        self.assertEqual(len(flat), len(set(flat)), 'a file is in two shards')

    def test_workflow_shards_hold_every_file_once(self):
        files = ci_shards.collected_files()
        shards = workflow_shard_count()
        self.assertGreaterEqual(shards, 1)
        groups = ci_shards.split(files, ci_shards.load_durations(), shards)
        self.assertEqual(len(groups), shards)
        self.assert_partition(files, groups)

    def test_cli_output_for_each_shard_covers_the_suite(self):
        # The workflow runs the CLI, so check what it prints, shard by shard.
        import contextlib
        import io
        shards = workflow_shard_count()
        printed = []
        for k in range(1, shards + 1):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                ci_shards.main(['--shard', str(k), '--of', str(shards)])
            printed.append([p.removeprefix('tests/') for p in out.getvalue().split()])
        self.assert_partition(ci_shards.collected_files(), printed)

    def test_stale_or_missing_times_still_cover_everything(self):
        files = ['test_a.py', 'test_b.py', 'test_c.py', 'test_d.py', 'test_e.py']
        for durations in ({}, {'test_a.py': 100.0, 'test_gone.py': 50.0}):
            for shards in (1, 2, 3, 4, 7):
                groups = ci_shards.split(files, durations, shards)
                self.assertEqual(len(groups), shards)
                self.assert_partition(files, groups)

    def test_the_recorded_times_are_not_stale(self):
        # A fix waits longer for its results when the heavy new test files
        # have no recorded time: each counts as the median file, so they
        # pile into one shard and that shard sets the finish line (in
        # December 2026, 70 unrecorded files made two shards take 8 minutes
        # while three took 3). A few new files are fine; past this many,
        # refresh the times from a green CI run's junit-shard-* artifacts:
        #     python tests/ci_shards.py --update junit-shard-*/*.xml
        durations = ci_shards.load_durations()
        unrecorded = [f for f in ci_shards.collected_files() if f not in durations]
        self.assertLessEqual(
            len(unrecorded), 30,
            f'{len(unrecorded)} test files have no time in tests/ci_durations.json; '
            'refresh it with `python tests/ci_shards.py --update junit-shard-*/*.xml` '
            f'(first few: {unrecorded[:5]})')

    def test_split_balances_by_recorded_time(self):
        # One slow file and eight quick ones: the slow file runs alone.
        durations = {'test_slow.py': 80}
        durations.update({f'test_q{i}.py': 10 for i in range(8)})
        groups = ci_shards.split(sorted(durations), durations, 2)
        self.assertIn(['test_slow.py'], groups)
        totals = sorted(sum(durations[f] for f in g) for g in groups)
        self.assertEqual(totals, [80, 80])

    def test_split_is_deterministic(self):
        files = ci_shards.collected_files()
        durations = ci_shards.load_durations()
        self.assertEqual(ci_shards.split(files, durations, 3),
                         ci_shards.split(list(reversed(files)), durations, 3))

    def test_every_collected_test_file_is_at_the_top_of_tests(self):
        # pytest searches subfolders for test_*.py and *_test.py; the flat
        # listing in ci_shards only sees the top of tests/. A test file in a
        # subfolder would run in a full run and in no shard.
        nested = [p.relative_to(TESTS_DIR).as_posix()
                  for pattern in ('test_*.py', '*_test.py')
                  for p in TESTS_DIR.rglob(pattern)
                  if p.parent != TESTS_DIR]
        self.assertEqual(nested, [])
        self.assertIn('test_ci_shards.py', ci_shards.collected_files())

    def test_durations_from_junit_sums_per_file(self):
        import tempfile
        xml = ('<testsuites><testsuite>'
               '<testcase classname="tests.test_a.ATests" name="t1" time="1.5"/>'
               '<testcase classname="tests.test_a.BTests" name="t2" time="2.0"/>'
               '<testcase classname="tests.test_b.Tests" name="t3" time="0.5"/>'
               '</testsuite></testsuites>')
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'junit.xml'
            path.write_text(xml, encoding='utf-8')
            got = ci_shards.durations_from_junit([path])
        self.assertEqual(got, {'test_a.py': 3.5, 'test_b.py': 0.5})

    def test_durations_from_junit_averages_over_runs(self):
        import tempfile
        run = '<testsuite><testcase classname="tests.test_a.T" name="t" time="{}"/></testsuite>'
        with tempfile.TemporaryDirectory() as tmp:
            first, second = Path(tmp) / 'one.xml', Path(tmp) / 'two.xml'
            first.write_text(run.format('2.0'), encoding='utf-8')
            second.write_text(run.format('4.0'), encoding='utf-8')
            got = ci_shards.durations_from_junit([first, second])
        self.assertEqual(got, {'test_a.py': 3.0})


    def test_durations_from_junit_expands_a_wildcard_itself(self):
        # PowerShell passes `junit-shard-*.xml` through unexpanded.
        import tempfile
        run = '<testsuite><testcase classname="tests.test_a.T" name="t" time="{}"/></testsuite>'
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / 'junit-shard-1.xml').write_text(run.format('2.0'), encoding='utf-8')
            (Path(tmp) / 'junit-shard-2.xml').write_text(run.format('4.0'), encoding='utf-8')
            got = ci_shards.durations_from_junit([str(Path(tmp) / 'junit-shard-*.xml')])
            self.assertEqual(got, {'test_a.py': 3.0})
            with self.assertRaises(SystemExit):
                ci_shards.durations_from_junit([str(Path(tmp) / 'nothing-*.xml')])

class SlowMarkTests(unittest.TestCase):
    """The `slow` mark is for a quick local run only: CI still runs every
    test, and the mark only names files that are there."""

    def test_ci_runs_the_slow_tests_too(self):
        # A fix checked only by the quick run could reach the family with a
        # slow test failing. CI's pytest command must not filter by mark.
        workflow = yaml.safe_load((REPO / '.github' / 'workflows' / 'tests.yml').read_text(encoding='utf-8'))
        lines = [line for job in workflow['jobs'].values() for step in job.get('steps', [])
                 for line in step.get('run', '').splitlines() if '-m pytest' in line]
        self.assertTrue(lines, 'no pytest command found in tests.yml')
        for line in lines:
            args = line.split('-m pytest', 1)[1]     # what pytest is told, after `python -m pytest`
            self.assertNotRegex(args, r'(^|\s)-m(\s|=|$)', line)
            self.assertNotIn('slow', args, line)

    def test_the_slow_list_names_only_files_that_exist(self):
        # The list comes from tests/ci_durations.json: a deleted or renamed
        # file left in it means the times need a refresh (see above).
        import conftest
        slow = conftest.slow_files()
        self.assertTrue(slow, 'no file is marked slow; the quick run would be the full run')
        missing = [f for f in slow if not (TESTS_DIR / f).is_file()]
        self.assertEqual(missing, [], 'marked slow but not in tests/; refresh tests/ci_durations.json '
                                      'with `python tests/ci_shards.py --update junit-shard-*/*.xml`')


if __name__ == '__main__':
    unittest.main()
