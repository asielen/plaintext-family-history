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

    def test_every_face_draws_central_european_letters(self):
        # Polish, Czech, Hungarian, Romanian and Turkish names (Dvořák,
        # Wróblewska, Kőrösi, Ştefan) must come out in one typeface, not with
        # a letter or two in the computer's fallback font. A letter a font
        # lacks draws as its placeholder box, the same as a private-use code
        # point no font defines.
        from PIL import ImageFont
        letters = 'čřťďňůőűğşţăąęłśżźćńŁŚŻșțİ'
        for path in sorted(FONTS.glob('*-latin-ext.woff2')):
            font = ImageFont.truetype(str(path), 48)
            missing_box = bytes(font.getmask(''))
            missing = [c for c in letters if bytes(font.getmask(c)) == missing_box]
            with self.subTest(path.name):
                self.assertEqual(missing, [], f'{path.name} has no {"".join(missing)}')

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

    def test_dark_outranks_an_owners_light_colours(self):
        # An owner's custom.css from before dark mode sets `:root { --paper:
        # cream }`. If dark mode lost to it, a dark-mode phone would show the
        # dark mode's white text on his cream page. The dark tokens sit on a
        # selector stronger than :root, so his light colours stay light-only.
        css = _rules_only(_css())
        dark = css[css.index('@media (prefers-color-scheme: dark)'):]
        self.assertRegex(dark[:dark.index('{', dark.index('{') + 1) + 1], r'html:root\s*\{')
        start = css.rfind('@media print')
        printed = _block_after(css[start:], '@media print')
        self.assertRegex(printed, r'html:root\s*\{')

    def _light_colour_tokens(self) -> set:
        """Every token in the light :root block that holds a colour: a hex
        value, or a var() pointing at another colour token."""
        css = _rules_only(_css())
        light = css[css.index(':root {'):]
        light = light[:light.index('}')]
        tokens = set()
        for name, value in re.findall(r'(--[\w-]+)\s*:\s*([^;]+);', light):
            value = value.strip()
            if value.startswith('#') or re.fullmatch(r'var\(--[\w-]+\)', value):
                if not re.match(r'--(font|text|space|page-pad|measure|content|figure|sheet)', name):
                    tokens.add(name)
        return tokens

    def test_dark_names_every_colour_token(self):
        # An owner who sets any colour in custom.css (`--link`, not just
        # `--accent`) must not have it carry into dark mode: the dark block
        # names every colour token, the ones that only point at another too.
        css = _rules_only(_css())
        dark = _block_after(css, '@media (prefers-color-scheme: dark)')
        tokens = self._light_colour_tokens()
        self.assertIn('--link', tokens)
        for token in sorted(tokens):
            with self.subTest(token):
                self.assertRegex(dark, re.escape(token) + r'\s*:')

    def test_a_saved_picture_uses_the_print_colours(self):
        # "Save as a picture" on a dark screen copies the chart in the light
        # colours print uses, so the two blocks set the same tokens.
        css = _rules_only(_css())
        on_request = _block_after(css, 'html:root[data-fha-light]')
        start = css.rfind('@media print')
        printed = _block_after(_block_after(css[start:], '@media print'), 'html:root')
        tokens = lambda b: set(re.findall(r'(--[\w-]+)\s*:', b))
        self.assertEqual(tokens(on_request), tokens(printed))
        # Every colour is reset for paper except the --branch-N chart
        # colours: they point at the named colours reset here, so an owner's
        # light retint of them (custom.css :root) still prints.
        branch = {f'--branch-{n}' for n in range(1, 8)}
        self.assertTrue(self._light_colour_tokens() - branch <= tokens(printed))
        self.assertFalse(branch & tokens(printed))

    def test_print_resets_every_colour_a_dark_screen_changes(self):
        # Printing from a phone in dark mode still gives white paper with
        # readable ink: every colour token the dark block sets is set again
        # for print, so no pale dark-mode ink (a status word) reaches paper.
        # The --branch-N chart colours are the exception: in the dark block
        # they point at the named colours (--clay, …), which print resets, so
        # they print light while an owner's own retint of them still prints.
        css = _rules_only(_css())
        dark = _block_after(css, '@media (prefers-color-scheme: dark)')
        start = css.rfind('@media print')
        printed = _block_after(css[start:], '@media print')
        for n in range(1, 8):
            self.assertRegex(dark, rf'--branch-{n}:\s*var\(--[a-z-]+\)')
        for token in sorted(set(re.findall(r'(--[\w-]+)\s*:', dark)) - {f'--branch-{n}' for n in range(1, 8)}):
            with self.subTest(token):
                self.assertRegex(printed, re.escape(token) + r'\s*:')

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


def _rule(css: str, selector: str) -> str:
    """The declarations of the first rule whose selector is exactly `selector`."""
    m = re.search(r'(?:^|\})\s*' + re.escape(selector) + r'\s*\{([^}]*)\}', _rules_only(css), re.M)
    return m.group(1) if m else ''


class BannerTests(unittest.TestCase):
    """The white page rides up over the banner. A title or tagline the owner
    set (site.hero, with or without a photo) stays readable above it."""

    def test_the_owners_words_sit_on_the_sheet_not_on_the_picture(self):
        # The family line, title and tagline are read on white, under the
        # banner, however long the tagline or narrow the phone.
        template = (ROOT / 'tools' / 'templates' / 'index.html').read_text(encoding='utf-8')
        banner = re.search(r'{% block banner %}(.*?){% endblock %}', template, re.S).group(1)
        self.assertNotIn('hero.title', banner)
        self.assertNotIn('hero.tagline', banner)
        content = template.split('{% block content %}', 1)[1]
        self.assertIn('hero.title', content)
        self.assertIn('hero.tagline', content)

    def test_banner_keeps_the_overlap_clear_below_its_text(self):
        hero = _rule(_css(), '.site-hero')
        self.assertRegex(hero, r'padding[^;]*var\(--sheet-overlap\)')
        self.assertNotRegex(hero, r'(?<![-\w])height:')
        default = _rule(_css(), '.site-hero-default')
        self.assertNotRegex(default, r'(?<![-\w])height:')

    def test_banner_picture_sits_behind_the_text(self):
        img = _rule(_css(), '.site-hero img')
        self.assertRegex(img, r'position:\s*absolute')


class HomeSearchTests(unittest.TestCase):
    """The home page's search box sits under the welcome, full width, in
    its place in the column. The header box's rule (`order: -1`, pushed to
    the right) matches it too, so its own rule undoes both."""

    def test_home_search_keeps_its_place_and_width(self):
        rule = _rule(_css(), '.site-search.home-search')
        self.assertTrue(rule, '.site-search.home-search rule not found')
        self.assertRegex(rule, r'(?<![-\w])order:\s*0')
        self.assertRegex(rule, r'align-self:\s*stretch')


class ClaimsTableDateTests(unittest.TestCase):
    """A date in a ledger table stays on one line ("1955-03-15", never
    "1955-" over "03-15"); the long text columns wrap instead (#489)."""

    def test_a_date_cell_never_wraps(self):
        rule = _rule(_css(), 'table.claims .date-cell')
        self.assertTrue(rule, 'table.claims .date-cell rule not found')
        self.assertRegex(rule, r'white-space:\s*nowrap')

    def test_a_date_in_words_may_wrap_between_its_words(self):
        # The shared site writes "November 1871 to February 1872": kept on
        # one line it would push a phone's table sideways.
        rule = _rule(_css(), 'table.claims .date-cell .date-words')
        self.assertTrue(rule, 'table.claims .date-cell .date-words rule not found')
        self.assertRegex(rule, r'white-space:\s*normal')

    def test_the_claims_and_children_tables_mark_their_date_column(self):
        source = (TEMPLATES / 'source.html').read_text(encoding='utf-8')
        self.assertIn('<td class="date-cell">{{ c.date }}</td>', source)
        self.assertIn('<th class="date-cell">Date</th>', source)
        family = (TEMPLATES / 'family.html').read_text(encoding='utf-8')
        self.assertIn('<td class="date-cell">{{ c.years }}</td>', family)

    def test_a_narrow_screen_still_scrolls_the_table_sideways(self):
        self.assertRegex(_rules_only(_css()),
                         r'@media \(max-width: 40rem\) \{ table\.claims \{ display: block; overflow-x: auto; \} \}')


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
        # Beside a word in its labelled dt or span, or inside a control whose
        # words say the same (a pill, a drop-down's label, a Filters or
        # Previous button, a link such as "Next photo"); an icon button's
        # word is its aria-label, which a screen reader reads and the tooltip
        # shows, and an icon button may be a link (docs/DESIGN.md, "Shared
        # parts").
        tags = ('dt', 'span', 'button', 'summary', 'label', 'a')
        pages = sorted(SHOWCASE.rglob('*.html'))
        self.assertTrue(pages)
        seen = 0
        for page in pages:
            html = page.read_text(encoding='utf-8')
            for svg in re.finditer(r'<svg class="icon', html):
                at = svg.start()
                # The innermost of those elements still open where it sits.
                opened = []
                for tag in tags:
                    last = max((m.start() for m in re.finditer(rf'<{tag}\b', html[:at])), default=-1)
                    if last > html.rfind(f'</{tag}>', 0, at):
                        opened.append((last, tag))
                seen += 1
                with self.subTest(page=page.name, at=at):
                    self.assertTrue(opened, 'an icon outside a labelled dt, span or control')
                    begin, tag = max(opened)
                    end = html.index(f'</{tag}>', at)
                    words = re.sub(r'<svg.*?</svg>|<[^>]+>', '', html[begin:end], flags=re.S).strip()
                    if not words and tag in ('button', 'a'):
                        label = re.search(r'aria-label="([^"]*)"', html[begin:html.index('>', begin)])
                        words = label.group(1) if label else ''
                    self.assertTrue(words, 'an icon with no word beside it')
        self.assertGreater(seen, 0)


if __name__ == '__main__':
    unittest.main()
