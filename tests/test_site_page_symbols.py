"""test_site_page_symbols.py: small drawn symbols on the family site.

What a relative sees: Thomas Edward Hartley's page opens with a small framed
portrait charm beside his name, a census page with a census tag beside its
title, and his timeline with a star beside his birth and two rings beside his
wedding. The home page has a curtain across its top. The symbols are
decoration: the page still says what it is in words, a screen reader skips
them, a phone gets no extra scrolling and paper gets none of them. Only the
drawings a build's pages show are copied into the site (docs/DESIGN.md,
"Symbols"; TOOLING §12).
"""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_site import ROOT, _Base, site  # noqa: E402

SYMBOLS = ROOT / 'design' / 'symbols'
TEMPLATES = ROOT / 'tools' / 'templates'
STYLES = ROOT / 'design' / 'styles.css'

PAGE_KINDS = ('home', 'person', 'family', 'source', 'place', 'event', 'story', 'photo',
              'gallery', 'map', 'graves', 'trees', 'questions', 'discoveries', 'on-this-day',
              'what-s-new', 'search', 'numbers', 'surnames')
RECORD_KINDS = ('census', 'birth-marriage-death', 'letter', 'newspaper', 'photograph',
                'interview', 'gravestone', 'book', 'will-or-deed', 'church-record',
                'passenger-list', 'military', 'proof-argument', 'keepsake', 'other')
MARKS = ('born', 'baptised', 'married', 'moved', 'sailed', 'worked', 'counted', 'served',
         'died', 'buried')
RULES = ('beads', 'contour', 'lights', 'moons', 'stitch')

# An <img> that a screen reader skips: empty alt text and aria-hidden.
DECORATION = r'<img class="{cls}" src="([^"]+)" alt="" aria-hidden="true">'


def _symbol_src(html: str, cls: str) -> list[str]:
    return re.findall(DECORATION.format(cls=cls), html)


class ShippedFilesTests(unittest.TestCase):

    def test_all_fifty_drawings_ship_with_the_tools(self):
        want = ({f'page-{k}.svg' for k in PAGE_KINDS} | {f'record-{k}.svg' for k in RECORD_KINDS}
                | {f'mark-{k}.svg' for k in MARKS} | {f'rule-{k}.svg' for k in RULES}
                | {'curtain.svg'})
        self.assertEqual(len(want), 50)
        self.assertEqual({f.name for f in SYMBOLS.iterdir()}, want)

    def test_the_drawings_carry_no_words_and_no_script(self):
        # The page says what it is in words; the drawing adds none.
        for f in SYMBOLS.iterdir():
            text = f.read_text(encoding='utf-8')
            with self.subTest(f.name):
                self.assertTrue(text.startswith('<svg'))
                self.assertNotIn('<script', text)
                self.assertNotIn('<text', text)
                self.assertNotIn('<a ', text)

    def test_every_symbol_the_tools_name_ships(self):
        named = (set(site._PAGE_SYMBOLS.values()) | set(site._RECORD_TAGS.values())
                 | set(site._CLAIM_TYPE_MARKS.values()) | set(site._EVENT_KIND_MARKS.values())
                 | {'record-passenger-list', 'curtain'})
        for stem in named:
            self.assertTrue((SYMBOLS / f'{stem}.svg').is_file(), stem)
        for name in site._STYLESHEET_SYMBOLS:
            self.assertTrue((SYMBOLS / name).is_file(), name)

    def test_every_page_symbol_has_a_kind_of_page(self):
        self.assertEqual({v for v in site._PAGE_SYMBOLS.values()},
                         {f'page-{k}' for k in PAGE_KINDS})

    def test_every_template_named_draws_its_symbol(self):
        for template in site._PAGE_SYMBOLS:
            text = (TEMPLATES / template).read_text(encoding='utf-8')
            with self.subTest(template):
                self.assertIn('<img class="page-symbol" src="{{ page_symbol }}" alt="" '
                              'aria-hidden="true">', text)


class RecordTagTests(unittest.TestCase):
    """A source page's tag, from SPEC §14's source_type vocabulary."""

    def test_each_source_type_with_a_tag(self):
        for source_type, tag in (
                ('census', 'census'), ('vital-record', 'birth-marriage-death'),
                ('newspaper', 'newspaper'), ('photo', 'photograph'),
                ('interview', 'interview'), ('letter', 'letter'),
                ('military-record', 'military'), ('land-record', 'will-or-deed'),
                ('probate', 'will-or-deed'), ('directory', 'book'), ('book', 'book'),
                ('artifact', 'keepsake'), ('proof-argument', 'proof-argument'),
                ('other', 'other')):
            self.assertEqual(site.record_tag(source_type), f'record-{tag}', source_type)

    def test_a_type_with_no_tag_falls_back_to_the_source_symbol(self):
        for source_type in ('dna', 'website', 'ephemera', '', None, 'scrapbook'):
            self.assertEqual(site.record_tag(source_type), 'page-source', source_type)

    def test_an_immigration_record_gets_the_passenger_list(self):
        # SPEC §14: a passenger list is `other` with `subtype: immigration`.
        self.assertEqual(site.record_tag('other', 'immigration'), 'record-passenger-list')
        self.assertEqual(site.record_tag('Other', ' Immigration '), 'record-passenger-list')
        self.assertEqual(site.record_tag('other', 'campaign card'), 'record-other')
        self.assertEqual(site.record_tag('census', 'immigration'), 'record-census')

    def test_case_does_not_matter(self):
        self.assertEqual(site.record_tag(' Census '), 'record-census')


class TimelineMarkTests(unittest.TestCase):

    def test_each_claim_type_with_a_mark(self):
        for claim_type, mark in (
                ('birth', 'born'), ('baptism', 'baptised'), ('marriage', 'married'),
                ('residence', 'moved'), ('immigration', 'sailed'), ('occupation', 'worked'),
                ('census', 'counted'), ('military', 'served'), ('death', 'died'),
                ('burial', 'buried')):
            self.assertEqual(site.timeline_mark(claim_type), f'mark-{mark}', claim_type)

    def test_other_claim_types_keep_the_bullet(self):
        for claim_type in ('relationship', 'event', 'note', 'name', 'education', 'divorce',
                           '', None):
            self.assertIsNone(site.timeline_mark(claim_type), claim_type)

    def test_an_event_line_reads_the_event_kind(self):
        self.assertEqual(site.timeline_mark(event_kind='wedding'), 'mark-married')
        self.assertEqual(site.timeline_mark(event_kind='Baptism'), 'mark-baptised')
        self.assertEqual(site.timeline_mark(event_kind='voyage'), 'mark-sailed')
        self.assertEqual(site.timeline_mark(event_kind='funeral'), 'mark-buried')
        self.assertIsNone(site.timeline_mark(event_kind='reunion'))
        self.assertIsNone(site.timeline_mark(event_kind=''))


class SitePageTests(_Base):

    PID = 'p-de957bcda1'

    def _copied(self) -> set[str]:
        folder = self.out_dir / 'assets' / 'symbols'
        return {f.name for f in folder.iterdir()} if folder.is_dir() else set()

    def _seed_life(self):
        self._seed_person(self.PID, 'Thomas Edward Hartley', surname='Hartley')
        self._seed_source('s-4f5f215e60', '1880 census, the Hartley household',
                          source_type='census', people=(self.PID,))
        self._seed_claim('c-aaaaaaaaa1', 's-4f5f215e60', 'birth', 'Thomas born about 1840',
                         date_edtf='1840~', persons=(self.PID,))
        self._seed_claim('c-aaaaaaaaa2', 's-4f5f215e60', 'relationship', 'Thomas is a son',
                         date_edtf='1880', persons=(self.PID,))

    def test_a_person_page_shows_the_person_symbol(self):
        self._seed_life()
        self._run()
        html = self._read(f'persons/{self.PID}.html')
        self.assertEqual(_symbol_src(html, 'page-symbol'), ['../assets/symbols/page-person.svg'])
        self.assertIn('<h1>Thomas Edward Hartley</h1>', html)
        copied = self.out_dir / 'assets' / 'symbols' / 'page-person.svg'
        self.assertEqual(copied.read_bytes(), (SYMBOLS / 'page-person.svg').read_bytes())

    def test_a_source_page_shows_its_record_tag_and_its_kind_in_words(self):
        self._seed_life()
        self._run()
        html = self._read('sources/s-4f5f215e60.html')
        self.assertEqual(_symbol_src(html, 'page-symbol'), ['../assets/symbols/record-census.svg'])
        self.assertIn('<p class="page-kind">Source, Census</p>', html)

    def test_a_source_type_with_no_tag_shows_the_source_symbol(self):
        self._seed_person(self.PID, 'Thomas Edward Hartley', surname='Hartley')
        self._seed_source('s-7k2m9q4w1e', 'A family web page', source_type='website',
                          people=(self.PID,))
        self._run()
        html = self._read('sources/s-7k2m9q4w1e.html')
        self.assertEqual(_symbol_src(html, 'page-symbol'), ['../assets/symbols/page-source.svg'])

    def test_a_passenger_list_shows_its_own_tag(self):
        self._seed_person(self.PID, 'Thomas Edward Hartley', surname='Hartley')
        self._seed_source(
            's-ge9ac9h64p', 'Passenger list, 1866', source_type='other', people=(self.PID,),
            frontmatter=('---\nid: s-ge9ac9h64p\ntitle: Passenger list, 1866\n'
                         'source_type: other\nsubtype: immigration\ncitation: "A list."\n'
                         '---\n\n## Claims\n'))
        self._run()
        html = self._read('sources/s-ge9ac9h64p.html')
        self.assertEqual(_symbol_src(html, 'page-symbol'),
                         ['../assets/symbols/record-passenger-list.svg'])

    def test_timeline_lines_with_an_event_get_its_mark(self):
        self._seed_life()
        self._run()
        timeline = self._timeline_part(self._read(f'persons/{self.PID}.html'))
        born = re.search(r'<li class="tl-marked">' + DECORATION.format(cls='tl-mark')
                         + r'1840~ - birth:', timeline)
        self.assertIsNotNone(born, timeline)
        self.assertEqual(born.group(1), '../assets/symbols/mark-born.svg')
        # A relationship has no mark and keeps its plain bullet.
        self.assertIn('<li>1880 - relationship:', timeline)
        self.assertEqual(len(_symbol_src(timeline, 'tl-mark')), 1)

    def test_the_home_page_has_the_curtain_and_the_home_symbol(self):
        self._seed_life()
        self._run()
        html = self._read('index.html')
        self.assertEqual(_symbol_src(html, 'home-curtain'), ['assets/symbols/curtain.svg'])
        self.assertEqual(_symbol_src(html, 'page-symbol'), ['assets/symbols/page-home.svg'])

    def test_index_pages_show_what_they_list(self):
        self._seed_life()
        self._run()
        for page, stem in (('people.html', 'page-person'), ('sources.html', 'page-source'),
                           ('places.html', 'page-place'), ('discoveries.html', 'page-discoveries')):
            with self.subTest(page):
                self.assertEqual(_symbol_src(self._read(page), 'page-symbol'),
                                 [f'assets/symbols/{stem}.svg'])

    def test_only_the_symbols_the_pages_show_are_copied(self):
        self._seed_life()
        self._run()
        copied = self._copied()
        self.assertIn('mark-born.svg', copied)
        self.assertIn('record-census.svg', copied)
        # Nothing here is a letter, a death or a voyage.
        for name in ('record-letter.svg', 'mark-died.svg', 'mark-sailed.svg', 'rule-moons.svg'):
            self.assertNotIn(name, copied)
        # Every copied drawing is shown on some page, apart from the rule the
        # stylesheet draws for a divider.
        pages = ''.join(p.read_text(encoding='utf-8') for p in self.out_dir.rglob('*.html'))
        for name in copied - set(site._STYLESHEET_SYMBOLS):
            self.assertIn(f'assets/symbols/{name}', pages, name)

    def test_the_stylesheets_rule_comes_with_the_stylesheet(self):
        self._seed_person(self.PID, 'Thomas Edward Hartley', surname='Hartley')
        self._run()
        for name in site._STYLESHEET_SYMBOLS:
            self.assertIn(name, self._copied())
            self.assertIn(f'url(symbols/{name})', STYLES.read_text(encoding='utf-8'))


def _print_blocks(css: str) -> list[str]:
    """The text inside every `@media print { ... }` block, braces matched."""
    blocks = []
    for m in re.finditer(r'@media print', css):
        open_at = css.index('{', m.end())
        depth = 0
        for i in range(open_at, len(css)):
            depth += {'{': 1, '}': -1}.get(css[i], 0)
            if depth == 0:
                blocks.append(css[open_at + 1:i])
                break
    return blocks


class StylesheetTests(unittest.TestCase):

    def test_the_symbols_stay_off_paper(self):
        from test_site_print import _hidden_selectors
        css = STYLES.read_text(encoding='utf-8')
        hidden = [s for b in _print_blocks(css) for s in _hidden_selectors(b)]
        for selector in ('.page-symbol', '.tl-mark', '.home-curtain'):
            self.assertIn(selector, hidden)

    def test_the_curtain_takes_no_room_and_is_off_on_a_phone(self):
        css = re.sub(r'/\*.*?\*/', '', STYLES.read_text(encoding='utf-8'), flags=re.S)
        rule = re.search(r'\.home-curtain\s*\{([^}]*)\}', css).group(1)
        self.assertIn('position: absolute', rule)
        self.assertRegex(css, r'@media \(max-width: 48rem\) \{ \.home-curtain \{ display: none; \} \}')


class QuickRebuildTests(unittest.TestCase):
    """`fha site --changed` on a copy of example-archive (test_site_changed)."""

    def test_a_tag_no_page_shows_any_more_is_dropped(self):
        from test_site_changed import _ArchiveCase

        class Case(_ArchiveCase):
            def runTest(self):
                tag = self.out / 'assets' / 'symbols' / 'record-proof-argument.svg'
                self.assertTrue(tag.is_file())
                # Thomas's wedding line carries the wedding's mark.
                thomas = (self.out / 'persons' / 'p-de957bcda1.html').read_text(encoding='utf-8')
                self.assertIn('<li class="tl-event tl-marked"><img class="tl-mark" '
                              'src="../assets/symbols/mark-married.svg"', thomas)
                self.edit('sources/proofs/thomas-hartley-parentage_s-3p8v6n0d5t.md',
                          'source_type: proof-argument', 'source_type: other')
                self.changed_build()
                self.assertFalse(tag.exists())
                self.assert_matches_full()

        result = unittest.TestResult()
        Case().run(result)
        self.assertEqual(result.errors + result.failures, [])


if __name__ == '__main__':
    unittest.main()
