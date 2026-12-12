"""`fha site snapshot PAGE`: pictures of one built page at phone and desktop width.

What the owner gains: before he changes how a page looks he can see it the way
his phone and his computer show it, and see it again after. The browser call is
mocked in most tests; one test drives a real Chrome and is skipped when there
is none.
"""
from __future__ import annotations

import contextlib
import io
import json
import struct
import sys
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import fha  # noqa: E402
import site_snapshot as snap  # noqa: E402
from _lib import EXIT_FAILURE  # noqa: E402


def _run(root: Path, *argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = fha.main(['site', 'snapshot', *argv, '--root', str(root)])
    return code, out.getvalue(), err.getvalue()


class _Site(unittest.TestCase):
    PAGE = 'persons/p-aaaaaaaaaa.html'

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / 'fha.yaml').write_text('archive_name: Test\n', encoding='utf-8')
        for folder in ('site', 'site-linked'):
            site = self.root / 'generated' / folder
            (site / 'persons').mkdir(parents=True)
            (site / '.fha-site').write_text('x', encoding='utf-8')
            (site / self.PAGE).write_text('<html><body>hi</body></html>', encoding='utf-8')
        self.shots: list[tuple] = []

        def fake_capture(chrome, url, width, dark, dest):
            self.shots.append((chrome, url, width, dark, Path(dest)))
            Path(dest).parent.mkdir(parents=True, exist_ok=True)
            Path(dest).write_bytes(b'png')
            return width, 1000, False
        patch = mock.patch.object(snap, 'capture', fake_capture)
        patch.start()
        self.addCleanup(patch.stop)
        patch = mock.patch.object(snap, 'find_browser', lambda environ=None: 'C:/fake/chrome.exe')
        patch.start()
        self.addCleanup(patch.stop)


class CommandTests(_Site):

    def test_two_widths_by_default_under_cache_and_the_paths_are_printed(self) -> None:
        code, out, err = _run(self.root, 'p-aaaaaaaaaa')
        self.assertEqual(code, 0, err)
        self.assertEqual([s[2] for s in self.shots], [390, 1280])
        folder = self.root / '.cache' / 'site-snapshots'
        self.assertEqual([s[4] for s in self.shots],
                         [folder / 'persons-p-aaaaaaaaaa-390.png', folder / 'persons-p-aaaaaaaaaa-1280.png'])
        self.assertIn(str(folder / 'persons-p-aaaaaaaaaa-390.png'), out)
        self.assertIn('phone width 390', out)
        self.assertIn('desktop width 1280', out)
        self.assertTrue(self.shots[0][1].startswith('file:///'))
        self.assertEqual(list((self.root / 'generated' / 'site').rglob('*.png')), [])

    def test_widths_out_site_and_dark(self) -> None:
        out_dir = self.root / 'before'
        code, out, err = _run(self.root, self.PAGE, '--widths', '320, 800', '--out', str(out_dir),
                              '--site', 'preview', '--dark')
        self.assertEqual(code, 0, err)
        self.assertEqual([(s[2], s[3]) for s in self.shots], [(320, True), (800, True)])
        self.assertTrue(all(s[4].parent == out_dir for s in self.shots))
        self.assertIn('site-linked', self.shots[0][1])
        self.assertTrue(self.shots[0][4].name.endswith('-320-dark.png'))
        self.assertIn('dark mode', out)

    def test_dark_before_the_page_still_finds_the_page(self) -> None:
        code, _out, err = _run(self.root, '--dark', 'p-aaaaaaaaaa')
        self.assertEqual(code, 0, err)
        self.assertTrue(self.shots[0][3])

    def test_json(self) -> None:
        code, out, _err = _run(self.root, 'p-aaaaaaaaaa', '--json')
        self.assertEqual(code, 0)
        got = json.loads(out)
        self.assertEqual([g['width'] for g in got], [390, 1280])

    def test_a_page_that_is_not_built_is_said_and_nothing_is_built(self) -> None:
        code, _out, err = _run(self.root, 'p-bbbbbbbbbb')
        self.assertEqual(code, EXIT_FAILURE)
        self.assertIn('never builds', err)
        self.assertEqual(self.shots, [])
        self.assertFalse((self.root / 'generated' / 'site' / 'persons' / 'p-bbbbbbbbbb.html').exists())

    def test_no_site_at_all_says_to_build_it(self) -> None:
        import shutil
        shutil.rmtree(self.root / 'generated' / 'site')
        code, _out, err = _run(self.root, 'p-aaaaaaaaaa')
        self.assertEqual(code, EXIT_FAILURE)
        self.assertIn('Build it with `fha site` first', err)

    def test_pictures_may_not_go_inside_the_built_site(self) -> None:
        code, _out, err = _run(self.root, 'p-aaaaaaaaaa', '--out', str(self.root / 'generated' / 'site' / 'shots'))
        self.assertEqual(code, EXIT_FAILURE)
        self.assertIn('inside a built site', err)
        self.assertEqual(self.shots, [])

    def test_a_relative_out_is_taken_from_the_archive_and_the_other_site_is_refused(self) -> None:
        code, _out, err = _run(self.root, 'p-aaaaaaaaaa', '--out', '.cache/before')
        self.assertEqual(code, 0, err)
        self.assertEqual(self.shots[0][4].parent, self.root / '.cache' / 'before')
        self.shots.clear()
        code, _out, err = _run(self.root, 'p-aaaaaaaaaa', '--out', 'generated/site-linked/shots')
        self.assertEqual(code, EXIT_FAILURE)
        self.assertIn('inside a built site', err)
        self.assertEqual(self.shots, [])

    def test_out_inside_the_pages_own_site_folder_is_refused(self) -> None:
        elsewhere = self.root / 'web'          # a site built with `fha site --out web`
        (elsewhere / 'persons').mkdir(parents=True)
        (elsewhere / '.fha-site').write_text('x', encoding='utf-8')
        page = elsewhere / 'persons' / 'p-aaaaaaaaaa.html'
        page.write_text('<html></html>', encoding='utf-8')
        code, _out, err = _run(self.root, str(page), '--out', str(elsewhere / 'shots'))
        self.assertEqual(code, EXIT_FAILURE)
        self.assertIn('inside a built site', err)
        self.assertEqual(self.shots, [])

    def test_a_bad_width_is_explained(self) -> None:
        code, _out, err = _run(self.root, 'p-aaaaaaaaaa', '--widths', '12,abc')
        self.assertEqual(code, EXIT_FAILURE)
        self.assertIn('is not a screen width', err)

    def test_build_flags_mean_nothing_here(self) -> None:
        code, _out, err = _run(self.root, 'p-aaaaaaaaaa', '--full')
        self.assertEqual(code, EXIT_FAILURE)
        self.assertIn('only photographs a built page', err)

    def test_widths_and_site_are_refused_on_other_site_commands(self) -> None:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = fha.main(['site', '--widths', '390', '--root', str(self.root)])
        self.assertEqual(code, EXIT_FAILURE)
        self.assertIn('only mean something with `snapshot`', err.getvalue())


class NoBrowserTests(_Site):

    def test_no_browser_says_what_to_install_and_does_not_crash(self) -> None:
        with mock.patch.object(snap, 'find_browser', lambda environ=None: None):
            code, _out, err = _run(self.root, 'p-aaaaaaaaaa')
        self.assertEqual(code, EXIT_FAILURE)
        self.assertIn('Install Google Chrome', err)
        self.assertIn('Microsoft Edge', err)
        self.assertEqual(self.shots, [])


class FindBrowserTests(unittest.TestCase):

    def test_the_setting_wins_then_the_machine_is_searched(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp) / 'mybrowser.exe'
            fake.write_text('x')
            self.assertEqual(snap.find_browser({'FHA_BROWSER': str(fake)}), str(fake))

    def test_picture_names_are_safe_and_say_the_width_and_mode(self) -> None:
        self.assertEqual(snap.picture_name('persons/p-1.html', 390, False), 'persons-p-1-390.png')
        self.assertEqual(snap.picture_name('index.html', 1280, True), 'index-1280-dark.png')


def _png_size(path: Path) -> tuple[int, int]:
    data = path.read_bytes()
    assert data[:8] == b'\x89PNG\r\n\x1a\n'
    return struct.unpack('>II', data[16:24])


_CHROME = snap.find_browser()


@unittest.skipUnless(_CHROME, 'Chrome is not installed')
class RealBrowserTests(unittest.TestCase):

    def test_a_page_comes_out_as_a_png_at_each_width_and_dark_mode_differs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            page = tmp / 'p.html'
            page.write_text(
                '<!doctype html><style>body{margin:0;background:#fff;color:#000}'
                '@media (prefers-color-scheme: dark){body{background:#000;color:#fff}}'
                'div{height:3000px}</style><body><div>tall</div></body>', encoding='utf-8')
            sizes = {}
            for width, dark in ((390, False), (1280, False), (1280, True)):
                dest = tmp / f'{width}-{dark}.png'
                w, h, cut = snap.capture(_CHROME, page.as_uri(), width, dark, dest)
                self.assertEqual(_png_size(dest), (w, h))
                sizes[(width, dark)] = (w, h, dest.read_bytes())
            self.assertEqual(sizes[(390, False)][0], 780)          # a phone draws two pixels to one
            self.assertEqual(sizes[(1280, False)][:2], (1280, 3000))   # the whole page, not one screen
            self.assertNotEqual(sizes[(1280, False)][2], sizes[(1280, True)][2])


    def test_a_page_that_grows_a_moment_after_the_resize_is_photographed_whole(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            page = tmp / 'p.html'
            page.write_text(
                '<!doctype html><body style="margin:0"><div id="d" style="height:1000px">x</div>'
                '<script>var done = false; window.addEventListener("resize", function () {'
                ' if (done) return; done = true;'
                ' setTimeout(function () { document.getElementById("d").style.height = "4000px"; }, 250);'
                '});</script></body>', encoding='utf-8')
            dest = tmp / 'p.png'
            w, h, cut = snap.capture(_CHROME, page.as_uri(), 1280, False, dest)
            self.assertEqual((h, cut), (4000, False))


if __name__ == '__main__':
    unittest.main()
