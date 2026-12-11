"""
Extra style sheets (#746, 5b): what the owner gains is that a colour change, or
a new style sheet dropped into `.fha/design/css/`, reaches the site at the next
`fha site` as a quick build, not as the half hour a full build takes.

The tests run against a copy of the design package, so the repo's own is never
touched.
"""

from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import site_changes  # noqa: E402
import site_css  # noqa: E402
from site_equivalence import site_files  # noqa: E402
from test_site_changed import _ArchiveCase  # noqa: E402

_DESIGN = tempfile.TemporaryDirectory()
_COPY = Path(_DESIGN.name) / 'design'
shutil.copytree(ROOT / 'design', _COPY)
_BASE_CUSTOM = (_COPY / 'custom.css').read_bytes()


def _reset_design() -> None:
    shutil.rmtree(_COPY / 'css', ignore_errors=True)
    (_COPY / 'custom.css').write_bytes(_BASE_CUSTOM)


class _CssCase(_ArchiveCase):
    def setUp(self) -> None:
        _reset_design()
        patcher = unittest.mock.patch.object(site_css, 'DESIGN_DIR', _COPY)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(_reset_design)
        super().setUp()

    def add_css(self, name: str, text: str) -> None:
        (_COPY / 'css').mkdir(exist_ok=True)
        (_COPY / 'css' / name).write_text(text, encoding='utf-8', newline='\n')

    def pages(self) -> dict[str, bytes]:
        return {k: v for k, v in site_files(self.out).items() if k.endswith('.html')}


class TestExtraCssLinks(_CssCase):
    def test_extra_sheets_are_linked_after_custom_css_in_name_order(self) -> None:
        self.add_css('b-print.css', '.x { color: red }\n')
        self.add_css('a-big.css', '.y { color: blue }\n')
        self.add_css('notes.txt', 'not a style sheet\n')
        self.full_build()
        person = next(k for k in self.pages() if k.startswith('persons/'))
        for page in (person, 'people.html', 'index.html'):
            text = self.pages()[page].decode('utf-8').replace('\r\n', '\n')
            order = [text.index(x) for x in ('assets/custom.css', 'assets/css/a-big.css',
                                             'assets/css/b-print.css')]
            self.assertEqual(order, sorted(order), page)
            self.assertNotIn('notes.txt', text)
        self.assertEqual((self.out / 'assets' / 'css' / 'a-big.css').read_text(encoding='utf-8'),
                         '.y { color: blue }\n')
        self.assertFalse((self.out / 'assets' / 'css' / 'notes.txt').exists())


class TestExtraCssQuickBuild(_CssCase):
    def test_editing_custom_css_is_a_quick_build_and_reaches_the_site(self) -> None:
        (_COPY / 'custom.css').write_text(':root { --accent: #123456 }\n', encoding='utf-8')
        result = self.changed_build()
        self.assert_targeted(result)
        self.assertEqual((self.out / 'assets' / 'custom.css').read_text(encoding='utf-8'),
                         ':root { --accent: #123456 }\n')
        self.assert_matches_full()

    def test_the_fingerprint_ignores_custom_css_and_the_css_folder_only(self) -> None:
        before = site_changes.site_tools_fingerprint()
        (_COPY / 'custom.css').write_text('b { color: red }\n', encoding='utf-8')
        self.add_css('more.css', 'i { color: red }\n')
        self.assertEqual(site_changes.site_tools_fingerprint(), before)
        # Anything else in the design package is still the tools.
        with open(_COPY / 'styles.css', 'a', encoding='utf-8') as handle:
            handle.write('\n/* changed */\n')
        try:
            self.assertNotEqual(site_changes.site_tools_fingerprint(), before)
        finally:
            shutil.copyfile(ROOT / 'design' / 'styles.css', _COPY / 'styles.css')

    def test_adding_a_sheet_links_it_on_every_page_without_rebuilding_them(self) -> None:
        self.add_css('extra.css', 'p { color: green }\n')
        result = self.changed_build()
        self.assert_targeted(result)
        self.assertEqual([k for k in result['rebuilt'] if not k.startswith('e:')], [])
        self.assertTrue(any('style sheets changed' in n for n in result['notes']), result['notes'])
        pages = self.pages()
        self.assertGreater(len(pages), 50)
        for page, data in pages.items():
            if b'<!-- fha:css' in data:
                self.assertIn(b'assets/css/extra.css">', data, page)
        self.assertIn(b'assets/css/extra.css">', pages['index.html'])
        self.assert_matches_full()

    def test_removing_a_sheet_unlinks_it_and_takes_the_file_out(self) -> None:
        self.add_css('extra.css', 'p { color: green }\n')
        self.changed_build()
        shutil.rmtree(_COPY / 'css')
        result = self.changed_build()
        self.assert_targeted(result)
        self.assertFalse((self.out / 'assets' / 'css').exists())
        self.assertTrue(all(b'assets/css/' not in v for v in self.pages().values()))
        self.assert_matches_full()

    def test_editing_a_sheet_that_is_already_linked_rewrites_no_page(self) -> None:
        self.add_css('extra.css', 'p { color: green }\n')
        self.changed_build()
        before = self.pages()
        self.add_css('extra.css', 'p { color: purple }\n')
        result = self.changed_build()
        self.assert_targeted(result)
        self.assertEqual(self.pages(), before)
        self.assertEqual((self.out / 'assets' / 'css' / 'extra.css').read_text(encoding='utf-8'),
                         'p { color: purple }\n')
        self.assert_matches_full()

    def test_a_page_without_the_markers_is_left_alone_and_reported(self) -> None:
        import jinja2
        env =jinja2.Environment(loader=jinja2.FileSystemLoader(str(ROOT / 'tools' / 'templates')),
                                 autoescape=jinja2.select_autoescape(['html']))
        out = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, out, True)
        (out / 'persons').mkdir()
        marked = out / 'persons' / 'a.html'
        marked.write_text('<!-- fha:css root=".." --><!-- /fha:css -->', encoding='utf-8')
        bare = out / 'persons' / 'b.html'
        bare.write_text('<html>made by hand</html>', encoding='utf-8')
        changed, unmarked = site_css.patch_site(out, env, ['x.css'], ['persons'])
        self.assertEqual((changed, unmarked), (1, ['persons/b.html']))
        self.assertIn('../assets/css/x.css', marked.read_text(encoding='utf-8'))
        self.assertEqual(bare.read_text(encoding='utf-8'), '<html>made by hand</html>')

if __name__ == '__main__':
    unittest.main()
