"""The capture download folder follows the user's real Downloads folder.

On Windows a Downloads folder moved to another drive is not ~/Downloads, so
`fha capture --ingest`, the batch list check and Seen It used to look in a
folder that did not exist and never found the add-on's bundles or lists.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'seen-it' / 'host'))

import _lib  # noqa: E402
import capture  # noqa: E402
import seenit_host  # noqa: E402


class DownloadsFolderTests(unittest.TestCase):

    def setUp(self):
        # conftest points FHA_DOWNLOADS_DIR at a scratch folder; these tests
        # check the real lookup, so lift it for each test.
        patcher = mock.patch.dict(os.environ)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop('FHA_DOWNLOADS_DIR', None)

    def test_the_override_wins(self):
        with tempfile.TemporaryDirectory() as d:
            os.environ['FHA_DOWNLOADS_DIR'] = d
            self.assertEqual(_lib.downloads_dir(), Path(d))
            self.assertEqual(seenit_host.downloads_dir(), Path(d))

    def test_off_windows_it_is_home_downloads(self):
        with mock.patch.object(sys, 'platform', 'linux'):
            self.assertEqual(_lib.downloads_dir(), Path('~/Downloads').expanduser())
            self.assertEqual(seenit_host.downloads_dir(), Path('~/Downloads').expanduser())

    @unittest.skipUnless(sys.platform == 'win32', 'the Known Folder is a Windows idea')
    def test_on_windows_it_is_the_known_folder(self):
        found = _lib.downloads_dir()
        self.assertTrue(found.is_absolute())
        self.assertTrue(found.is_dir(), found)
        self.assertEqual(seenit_host.downloads_dir(), found)

    def test_a_home_pointed_elsewhere_wins(self):
        # Tests (and a deliberately redirected HOME) must never read the
        # real Downloads folder.
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.dict('os.environ', {'HOME': d, 'USERPROFILE': d}):
                self.assertEqual(_lib.downloads_dir(), Path(d) / 'Downloads')
                self.assertEqual(seenit_host.downloads_dir(), Path(d) / 'Downloads')

    def test_capture_staging_defaults_into_the_downloads_folder(self):
        with tempfile.TemporaryDirectory() as d:
            moved = Path(d) / 'D-drive Downloads'
            with mock.patch.object(capture, 'downloads_dir', return_value=moved):
                self.assertEqual(capture._resolve_staging_dir(None, {}),
                                 (moved / 'fha-inbox').resolve())
            with mock.patch.object(seenit_host, 'downloads_dir', return_value=moved):
                self.assertEqual(seenit_host.capture_staging({}, {}), moved / 'fha-inbox')

    def test_a_named_folder_still_wins(self):
        with tempfile.TemporaryDirectory() as d:
            named = Path(d) / 'my-captures'
            self.assertEqual(capture._resolve_staging_dir(None, {'capture_staging': str(named)}),
                             named.resolve())
            self.assertEqual(seenit_host.capture_staging({}, {'capture_staging': str(named)}),
                             seenit_host._expand(str(named)))


if __name__ == '__main__':
    unittest.main()
