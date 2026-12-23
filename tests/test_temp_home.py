"""A test run leaves nothing of its own in the temp folder (tests/_temp_home.py).

Each test here starts a Python of its own with a made-up temp folder, so what
is counted is only what that one left."""

import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS))
sys.path.insert(0, str(TESTS.parent / 'tools'))

import site_snapshot  # noqa: E402
from _lib import pid_is_running  # noqa: E402

_CHROME = site_snapshot.find_browser()
_MAKES_AN_ARCHIVE = '''
import _temp_home, os, sys, tempfile
from pathlib import Path
home = _temp_home.move_in()
made = Path(tempfile.mkdtemp())
(made / 'people').mkdir()
(made / 'people' / 'thomas.md').write_text('Thomas Hartley')
os.chmod(made / 'people' / 'thomas.md', 0o444)
print(made, flush=True)
'''


class TempHomeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)
        self.env = {**os.environ, 'TMPDIR': temp.name, 'TEMP': temp.name, 'TMP': temp.name}
        self.env.pop('PYTEST_DEBUG_TEMPROOT', None)   # set by the run this one is in

    def python(self, *args):
        return subprocess.run([sys.executable, *args], cwd=TESTS, env=self.env, text=True,
                              capture_output=True, timeout=300)

    def live(self):
        """A run that has made an archive and is still going, and that archive."""
        run = subprocess.Popen([sys.executable, '-c', _MAKES_AN_ARCHIVE + 'sys.stdin.read()'], cwd=TESTS,
                               env=self.env, text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.addCleanup(run.communicate)
        return run, Path(run.stdout.readline().strip())

    def left(self):
        return sorted(p.name for p in (self.temp / 'fha-tests').iterdir())

    def test_what_a_run_makes_goes_when_it_ends(self):
        ran = self.python('-c', _MAKES_AN_ARCHIVE)
        self.assertEqual(ran.returncode, 0, ran.stderr)
        self.assertTrue(Path(ran.stdout.strip()).is_relative_to(self.temp / 'fha-tests'), ran.stdout)
        self.assertEqual(self.left(), [])

    def test_what_a_stopped_run_left_goes_with_the_next_and_a_live_run_keeps_its_own(self):
        stopped = self.python('-c', _MAKES_AN_ARCHIVE + 'os._exit(1)')
        self.assertTrue(Path(stopped.stdout.strip()).is_dir())
        _, made = self.live()
        self.assertFalse(Path(stopped.stdout.strip()).exists())
        self.assertEqual(self.python('-c', _MAKES_AN_ARCHIVE).returncode, 0)
        self.assertEqual((made / 'people' / 'thomas.md').read_text(), 'Thomas Hartley')

    def test_what_a_stopped_worker_left_goes_when_the_run_ends(self):
        run, _ = self.live()
        worker, made = self.live()
        worker.kill()
        worker.wait(30)
        self.assertTrue(made.is_dir())
        run.stdin.close()
        run.wait(60)
        self.assertEqual(self.left(), [])

    def test_a_folder_that_is_not_a_runs_stays(self):
        (self.temp / 'fha-tests' / 'notes').mkdir(parents=True)
        self.assertEqual(self.python('-c', _MAKES_AN_ARCHIVE).returncode, 0)
        self.assertEqual(self.left(), ['notes'])

    def test_a_tool_a_test_starts_makes_its_files_there_too(self):
        ran = self.python('-c', _MAKES_AN_ARCHIVE + 'import subprocess\nsubprocess.run([sys.executable, "-c", '
                                '"import tempfile; print(tempfile.mkdtemp())"], check=True)')
        self.assertEqual(ran.returncode, 0, ran.stderr)
        made = Path(ran.stdout.splitlines()[-1])
        self.assertTrue(made.is_relative_to(self.temp / 'fha-tests'), made)
        self.assertEqual(self.left(), [])

    def test_the_folders_pytest_keeps_stay_after_the_run(self):
        # To look into after a failure; pytest removes them itself, three runs later.
        # --rootdir, or it lists every folder above the file, the real Temp too.
        one = self.temp / 'test_one.py'
        one.write_text('def test_one(tmp_path):\n    (tmp_path / "page.html").write_text("Thomas Hartley")\n')
        ran = self.python('-c', 'import _temp_home, sys, pytest\n_temp_home.move_in()\n'
                                'sys.exit(pytest.main(["-q", "-p", "no:cacheprovider", "--rootdir", *sys.argv[1:]]))',
                          str(self.temp), str(one))
        self.assertEqual(ran.returncode, 0, ran.stdout[-2000:])
        self.assertEqual(len(list(self.temp.glob('pytest-of-*/pytest-0/test_one0/page.html'))), 1)
        self.assertEqual(self.left(), [])

    def test_a_link_goes_and_the_folder_it_points_to_stays(self):
        kept = self.temp / 'photos'
        kept.mkdir()
        (kept / 'wedding.jpg').write_bytes(b'x')
        link = ("import subprocess\nsubprocess.run(['cmd', '/c', 'mklink', '/J', str(made / 'photos'), sys.argv[1]],"
                " check=True, stdout=subprocess.DEVNULL)" if os.name == 'nt' else
                "os.symlink(sys.argv[1], made / 'photos')")
        ran = self.python('-c', _MAKES_AN_ARCHIVE + link + "\nassert (made / 'photos' / 'wedding.jpg').is_file()",
                          str(kept))
        self.assertEqual(ran.returncode, 0, ran.stderr)
        self.assertEqual(self.left(), [])
        self.assertTrue((kept / 'wedding.jpg').is_file())

    def test_a_real_run_leaves_only_what_pytest_keeps(self):
        # a file whose tests make folders with mkdtemp and remove none of them
        ran = self.python('-m', 'pytest', '-q', '-p', 'no:cacheprovider', 'test_lib_promote_atomic.py')
        self.assertEqual(ran.returncode, 0, ran.stdout[-2000:])
        self.assertEqual(self.left(), [])
        self.assertEqual([p.name for p in self.temp.iterdir() if not p.name.startswith('pytest-of-')], ['fha-tests'])

    @unittest.skipUnless(os.name == 'nt' and _CHROME, 'needs Windows and a Chrome')
    def test_the_browser_ends_with_a_run_that_is_killed(self):
        run = subprocess.Popen(
            [sys.executable, '-c', 'import sys, _cdp\nprint(_cdp.shared_browser(sys.argv[1]).proc.pid, flush=True)\n'
             'sys.stdin.read()', _CHROME], cwd=TESTS, env=self.env, text=True,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        browser = int(run.stdout.readline())
        self.assertTrue(pid_is_running(browser))
        run.kill()
        run.communicate()
        for _ in range(100):
            if not pid_is_running(browser):
                break
            time.sleep(0.1)
        self.assertFalse(pid_is_running(browser))


if __name__ == '__main__':
    unittest.main()
