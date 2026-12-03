"""
test_design.py: the site's look travels with the site (docs/DESIGN.md).

What a relative sees: the family site opened from a USB stick with no
network still has its own typefaces, a dark screen gets a readable dark page,
and every small icon has a word beside it saying the same thing. These check
the design package by text, and the committed example site by its pages.
"""

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DESIGN = ROOT / 'design'
STYLES = DESIGN / 'styles.css'
FONTS = DESIGN / 'fonts'
TEMPLATES = ROOT / 'tools' / 'templates'
SHOWCASE = ROOT / 'example-archive' / 'generated' / 'site'
sys.path.insert(0, str(ROOT / 'tools'))


def _css() -> str:
    return STYLES.read_text(encoding='utf-8')


def _rules_only(css: str) -> str:
    return re.sub(r'/\*.*?\*/', '', css, flags=re.S)


def _block_after(css: str, opener: str) -> str:
    """The text inside the `{ ... }` that follows `opener`, braces matched."""
    at = css.index(opener)
    open_at = css.index('{', at)
    depth = 0
    for i in range(open_at, len(css)):
        if css[i] == '{':
            depth += 1
        elif css[i] == '}':
            depth -= 1
            if depth == 0:
                return css[open_at + 1:i]
    return ''


class FontTests(unittest.TestCase):
    """The typefaces ship with the site, with their licences, and nothing
    asks another computer for anything."""

    def test_every_font_the_stylesheet_names_is_in_the_package(self):
        urls = re.findall(r'url\(([^)]+)\)', _rules_only(_css()))
        self.assertTrue(urls)
        for u in urls:
            u = u.strip('\'"')
            with self.subTest(u):
                self.assertTrue(u.startswith('fonts/'), u)
                self.assertTrue((DESIGN / u).is_file(), u)

    def test_every_font_file_is_used(self):
        css = _css()
        for f in FONTS.glob('*.woff2'):
            with self.subTest(f.name):
                self.assertIn(f'fonts/{f.name}', css)

    def test_both_subsets_for_each_face(self):
        css = _rules_only(_css())
        for face in re.findall(r"font-family:'([^']+)'", css):
            for subset in ('latin', 'latin-ext'):
                with self.subTest(face=face, subset=subset):
                    self.assertRegex(css, rf"font-family:'{face}'[^}}]*-{subset}\.woff2")

    def test_each_face_has_its_licence_beside_it(self):
        lic = FONTS / 'licenses'
        readme = (lic / 'README.txt').read_text(encoding='utf-8')
        for licence, stem in (('OFL-PlayfairDisplay.txt', 'playfair-display'), ('OFL-Lato.txt', 'lato')):
            with self.subTest(licence):
                text = (lic / licence).read_text(encoding='utf-8')
                self.assertIn('SIL Open Font License', text)
                self.assertIn(licence, readme)
                self.assertIn(stem, readme)

    def test_no_stylesheet_reaches_another_computer(self):
        for name in ('styles.css', 'view.css', 'custom.css'):
            rules = _rules_only((DESIGN / name).read_text(encoding='utf-8'))
            with self.subTest(name):
                self.assertNotIn('@import', rules)
                self.assertNotRegex(rules, r'url\(\s*[\'"]?(https?:|//)')


class DarkModeTests(unittest.TestCase):
    """A dark screen gets the same page in darker colours: the dark block
    only changes colour tokens, so nothing moves."""

    def test_dark_block_sets_only_tokens(self):
        block = _block_after(_css(), '@media (prefers-color-scheme: dark)')
        self.assertTrue(block)
        inner = _block_after(block, ':root')
        decls = [d.strip() for d in _rules_only(inner).split(';') if d.strip()]
        self.assertTrue(decls)
        for d in decls:
            with self.subTest(d):
                self.assertTrue(d.startswith('--'), d)

    def test_dark_block_darkens_the_page_and_lightens_the_ink(self):
        block = _block_after(_css(), '@media (prefers-color-scheme: dark)')
        for token in ('--page', '--paper', '--ink', '--muted', '--rule', '--accent'):
            with self.subTest(token):
                self.assertRegex(block, rf'{token}:\s*#')

    def test_print_is_black_on_white_whatever_the_screen(self):
        css = _css()
        start = css.rfind('@media print')
        block = _block_after(css[start:], '@media print')
        self.assertRegex(block, r'--paper:\s*#fff')
        self.assertRegex(block, r'--ink:\s*#000')
        hidden = re.search(r'([^{}]*)\{[^}]*display:\s*none', block).group(1)
        for sel in ('.site-hero', '.btn', '.site-search', '.site-nav'):
            with self.subTest(sel):
                self.assertIn(sel, hidden)


class IconTests(unittest.TestCase):
    """Each icon is a drawing beside a word, hidden from screen readers, so
    the page reads the same without it."""

    @classmethod
    def setUpClass(cls):
        import jinja2
        env = jinja2.Environment(loader=jinja2.FileSystemLoader(str(TEMPLATES)), autoescape=True)
        cls.mod = env.get_template('_icons.html').module

    def test_every_icon_is_hidden_from_screen_readers(self):
        names = re.findall(r"^\s*'([a-z]+)':\s*'M", (TEMPLATES / '_icons.html').read_text(encoding='utf-8'), re.M)
        self.assertGreaterEqual(len(names), 12)
        for name in names:
            svg = str(self.mod.icon(name))
            with self.subTest(name):
                self.assertIn('aria-hidden="true"', svg)
                self.assertIn('focusable="false"', svg)
                self.assertIn('stroke="currentColor"', svg)
                self.assertNotIn('<title', svg)

    def test_a_label_with_no_icon_draws_nothing(self):
        self.assertEqual(str(self.mod.label_icon('Not a label we draw')).strip(), '')
        self.assertIn('icon-born', str(self.mod.label_icon('Born')))

    def test_every_icon_on_the_example_site_sits_beside_a_word(self):
        pages = sorted(SHOWCASE.rglob('*.html'))
        self.assertTrue(pages)
        seen = 0
        for page in pages:
            html = page.read_text(encoding='utf-8')
            for m in re.finditer(r'<(dt|span)\b[^>]*>(?:(?!</\1>).)*?<svg class="icon[^"]*"', html, re.S):
                end = html.index(f'</{m.group(1)}>', m.end())
                words = re.sub(r'<svg.*?</svg>|<[^>]+>', '', html[m.start():end], flags=re.S).strip()
                seen += 1
                with self.subTest(page=page.name, at=m.start()):
                    self.assertTrue(words, 'an icon with no word beside it')
            self.assertEqual(html.count('<svg class="icon'),
                             len(re.findall(r'<(?:dt|span)\b[^>]*>(?:(?!</(?:dt|span)>).)*?<svg class="icon', html, re.S)),
                             f'{page.name}: an icon outside a labelled dt or span')
        self.assertGreater(seen, 0)


if __name__ == '__main__':
    unittest.main()
