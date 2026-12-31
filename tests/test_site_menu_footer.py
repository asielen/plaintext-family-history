"""
test_site_menu_footer.py: the menu, the footer, Stories & events and the
Discoveries cards (site human review, Part 4: U, Z1, Z6, Z7).

A relative on a phone sees a menu of at most seven items and finds every
other page from the home page or the footer; the counts sit on the home
page only, so a quick build never leaves an old count on another page; an
old Events link lands on the events section of the Stories & events page;
a story with no photo still has a picture; and each discovery reads as a
card with the record that proves it.

Built from a synthetic .cache/index.sqlite, as tests/test_site.py does.
"""

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import test_site as base   # noqa: E402  (its fixture helpers)

site = base.site

THOMAS = 'p-aaaaaaaaaa'
LIVE = 'p-cccccccccc'
CENSUS = 's-1111111111'


class _Site(base._Base):
    def setUp(self) -> None:
        super().setUp()
        self._seed_person(THOMAS, 'Thomas Hartley', surname='Hartley')
        self._seed_person(LIVE, 'Living Larry', living='true', surname='Hartley')
        self._seed_source(CENSUS, '1880 census of Fairview', source_type='census', people=(THOMAS,))
        self._seed_claim('c-1111111111', CENSUS, 'residence', 'Lived in Fairview',
                         persons=(THOMAS,), date_edtf='1880')
        (self.archive_root / 'fha.yaml').write_text(
            f'roots: {{}}\nroot_person: {THOMAS}\nsite:\n  home_person: {THOMAS}\n',
            encoding='utf-8')

    def story(self, name: str, body: str = 'Words.') -> None:
        folder = self.archive_root / 'notes' / 'narratives'
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f'{name}.md').write_bytes(
            (f'---\ntitle: The {name} story\nsummary: About {name}.\ndate: 1880\nshare: true\n'
             f'---\n\n{body}\n').encode('utf-8'))

    def discoveries(self, text: str) -> None:
        (self.archive_root / 'notes').mkdir(parents=True, exist_ok=True)
        (self.archive_root / 'notes' / 'discoveries.md').write_bytes(text.encode('utf-8'))

    def menu(self, rel: str) -> list[str]:
        nav = re.search(r'<nav class="site-nav".*?</nav>', self._read(rel), re.S).group(0)
        return re.findall(r'>([^<]+)</a>', nav)

    def footer(self, rel: str) -> str:
        return re.search(r'<p class="footer-row">.*?</p>', self._read(rel), re.S).group(0)


class MenuTests(_Site):
    def test_the_menu_has_at_most_seven_items_and_never_the_small_pages(self):
        self.story('hunting')
        self.discoveries('# Discoveries\n- 2026-07-03: Found him. [[s-1111111111]]\n')
        self._run()
        for rel in ('index.html', 'people.html', f'persons/{THOMAS}.html', 'stories.html'):
            with self.subTest(rel):
                items = self.menu(rel)
                self.assertLessEqual(len(items), 7)
                self.assertEqual(items[0], 'Home')
                self.assertIn('Stories &amp; events', items)
                for gone in ('Map', 'Events', 'Discoveries', 'Questions', 'Records differ'):
                    self.assertNotIn(gone, items)

    def test_the_page_she_is_on_is_marked(self):
        self.story('hunting')
        self._run()
        self.assertIn('<a href="./index.html" aria-current="page">Home</a>', self._read('index.html'))
        self.assertRegex(self._read('stories.html'),
                         r'<a href="\./stories\.html" aria-current="page">Stories &amp; events</a>')


class FooterTests(_Site):
    def test_the_counts_are_on_the_home_page_only_and_count_no_one_withheld(self):
        self._run()
        home = self.footer('index.html')
        self.assertIn('<a href="people.html">1 person</a>', home)   # Living Larry is not counted
        self.assertIn('<a href="sources.html">1 record</a>', home)
        self.assertNotIn('people.html', self.footer('people.html'))
        self.assertNotIn('1 record', self.footer(f'persons/{THOMAS}.html'))

    def test_one_row_with_the_dates_link_and_the_privacy_line(self):
        self._run()
        row = self.footer('people.html')
        self.assertIn('<span class="footer-item date-notation-link"><a href="./dates.html">'
                      'How to read the dates</a></span>', row)
        self.assertIn('<span class="footer-item footer-note">Living people and private records '
                      'are left out of this copy.</span>', row)

    def test_discoveries_is_linked_from_every_page_even_before_the_first_entry(self):
        # The page is always built; the footer is its way in (issue #121).
        self._run()
        self.assertIn('<a href="./discoveries.html">Discoveries</a>', self.footer('index.html'))
        self.assertIn('<a href="./discoveries.html">Discoveries</a>', self.footer('people.html'))

    def test_the_home_page_leaves_out_the_chart_saving_script(self):
        self._run()
        self.assertNotIn('fha-save-chart.js', self._read('index.html'))
        self.assertIn('fha-save-chart.js', self._read('charts.html'))


class StoriesAndEventsTests(_Site):
    def test_the_old_events_address_lands_on_the_events_section(self):
        self._seed_event_page()
        self._run()
        old = self._read('events.html')
        self.assertIn('url=stories.html#events', old)
        self.assertIn('href="stories.html#events"', old)
        page = self._read('stories.html')
        self.assertIn('id="events"', page)
        self.assertIn('Hartley-Cole wedding', page)

    def _seed_event_page(self):
        folder = self.archive_root / 'events'
        folder.mkdir(parents=True, exist_ok=True)
        eid = 'e-aaaaaaaaaa'
        (folder / f'hartley-cole-wedding_{eid}.md').write_bytes(
            (f'---\nid: {eid}\naliases:\n  - {eid}\ntitle: Hartley-Cole wedding\nkind: wedding\n'
             f'date: 1871\nsubjects:\n  - "[[{THOMAS}]]"\npeople:\n  - "[[{THOMAS}]]"\n'
             f'sources:\n  - "[[{CENSUS}]]"\nclaims:\n  - "[[c-1111111111]]"\n'
             'created: 2026-11-29\n---\n\n## Story\nThey married.\n').encode('utf-8'))

    def test_a_story_with_no_photo_gets_a_drawn_stand_in_that_ships_with_the_site(self):
        self.story('hunting')
        self._run()
        stem = site.story_standin('hunting')
        self.assertIn(stem, site._STORY_STANDINS)
        self.assertEqual(stem, site.story_standin('hunting'))   # the same every build
        page = self._read('stories.html')
        self.assertIn(f'<img src="assets/placeholders/{stem}.svg"', page)
        self.assertIn('is-drawn', page)
        self.assertTrue((self.out_dir / 'assets' / 'placeholders' / f'{stem}.svg').is_file())

    def test_a_lone_story_and_the_home_story_are_wide_cards(self):
        # The mock-up's wide card (T7): the picture at the left, the words
        # beside it, so one story does not leave two thirds of a row empty.
        self.story('hunting')
        self._run()
        self.assertRegex(self._read('stories.html'), r'<ul class="pcards is-wide[" ]')
        self.assertRegex(self._read('index.html'), r'<ul class="pcards is-wide home-story"')
        self.story('wedding')
        self._run()
        self.assertNotRegex(self._read('stories.html'), r'<ul class="pcards is-wide[" ]')

    def test_a_short_list_has_no_filter_bar(self):
        self.story('hunting')
        self._run()
        self.assertNotIn('data-fbar', self._read('stories.html'))
        self.assertNotIn('fha-index.js', self._read('stories.html'))


class DiscoveryCardTests(_Site):
    def test_each_entry_is_a_card_with_its_day_headline_words_and_links(self):
        self.discoveries('# Discoveries\n'
                         '- 2026-07-03: Proved the parents of Thomas Hartley: Caleb and Chastina, '
                         f'from the 1880 census. [[{THOMAS}]] [[{CENSUS}]]\n'
                         '- 2026-08-01: Found the farm. [[s-1111111111]]\n')
        self._run()
        page = self._read('discoveries.html')
        cards = re.findall(r'<li class="disc-card">.*?</li>', page, re.S)
        self.assertEqual(len(cards), 2)
        self.assertIn('Found the farm', cards[0])               # newest first
        first = cards[1]
        self.assertIn('<p class="disc-date">3 July 2026</p>', first)
        self.assertIn('<h2 class="disc-head">Proved the parents of Thomas Hartley</h2>', first)
        self.assertIn('Caleb and Chastina, from the 1880 census.', first)
        self.assertIn(f'See: <a href="persons/{THOMAS}.html">Thomas Hartley</a>', first)
        # The record that proves it: no scan, so its record tag.
        self.assertIn(f'<a class="disc-pic is-tag" href="sources/{CENSUS}.html"', first)
        self.assertIn('assets/symbols/record-census.svg', first)
        # The home page does not carry them (#851).
        self.assertNotIn('Proved the parents of Thomas Hartley', self._read('index.html'))

    def test_a_living_person_in_an_entry_is_never_named(self):
        self.discoveries(f'# Discoveries\n- 2026-07-03: Found a cousin: [[{LIVE}]] lives nearby. '
                         f'[[{LIVE}]]\n')
        self._run()
        for rel in ('discoveries.html', 'index.html'):
            self.assertNotIn('Living Larry', self._read(rel))

    def test_entries_span_years_get_year_headings(self):
        self.discoveries('# Discoveries\n- 2025-03-01: First find.\n- 2026-01-02: Second find.\n')
        self._run()
        page = self._read('discoveries.html')
        self.assertLess(page.index('<h2 class="disc-year">2026</h2>'),
                        page.index('<h2 class="disc-year">2025</h2>'))

    def test_an_undated_entry_comes_last(self):
        self.discoveries('# Discoveries\n- 2025-03-01: First find.\n- 2026-07-03: Second find.\n'
                         '- No date on this one: a note.\n')
        self._run()
        page = self._read('discoveries.html')
        self.assertLess(page.index('Second find'), page.index('First find'))
        self.assertLess(page.index('First find'), page.index('No date on this one'))

    def test_a_withheld_person_reads_the_same_in_the_headline_and_the_links(self):
        self.discoveries(f'# Discoveries\n- 2026-07-03: Found [[{LIVE}]]: a cousin. [[{LIVE}]]\n')
        self._run()
        card = re.search(r'<li class="disc-card">.*?</li>', self._read('discoveries.html'), re.S).group(0)
        head = re.search(r'<h2 class="disc-head">(.*?)</h2>', card, re.S).group(1)
        links = re.search(r'<p class="disc-links">See: (.*?)</p>', card, re.S).group(1)
        self.assertNotIn('[', head)
        self.assertIn(re.sub(r'<[^>]+>', '', links).strip(), re.sub(r'<[^>]+>', '', head))

    def test_the_words_after_the_headline_start_with_a_capital(self):
        self.discoveries('# Discoveries\n- 2026-07-03: Found the deed: the deed names him.\n')
        self._run()
        self.assertIn('The deed names him.', self._read('discoveries.html'))

    def test_an_intro_under_the_title_sits_above_the_cards(self):
        self.discoveries('# Discoveries\n\nWhat we found, as we found it.\n\n'
                         '- 2026-07-03: Found the farm.\n- 2026-08-01: Found the church.\n')
        self._run()
        page = self._read('discoveries.html')
        self.assertEqual(len(re.findall(r'<li class="disc-card">', page)), 2)
        self.assertIn('What we found, as we found it.', page)
        self.assertLess(page.index('What we found'), page.index('class="disc-card"'))


class MapMenuTests(_Site):
    def test_the_map_page_marks_places_in_the_menu(self):
        self.conn.execute("INSERT INTO places(id, name, lat, lon) VALUES "
                          "('l-aaaaaaaaaa', 'Fairview', 39.5, -95.1)")
        self.conn.execute("UPDATE claims SET place_id = 'l-aaaaaaaaaa'")
        self._run()
        self.assertIn('<a href="./places.html" aria-current="page">Places</a>', self._read('map.html'))


class FooterLayoutTests(unittest.TestCase):
    """The footer's dots end a line and never start one (Z7), and the home
    page prints without its controls."""

    CSS = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')

    def test_the_separator_follows_its_item(self):
        self.assertNotIn('.footer-item + .footer-item::before', self.CSS)
        self.assertRegex(self.CSS, r'\.footer-item:not\(:last-child\)::after\s*\{[^}]*content:\s*"\\00b7"')

    def test_no_line_starts_or_ends_with_a_dot(self):
        # Delta audit, 9 Dec: `p { max-width: var(--measure) }` capped the
        # row, so it wrapped on a wide screen with a dot ending the line.
        # Each line now stays whole where it has dots, and has none where
        # it may wrap.
        row = re.search(r'\n\.footer-row \{([^}]*)\}', self.CSS).group(1)
        self.assertIn('max-width: none', row)
        self.assertRegex(self.CSS, r'\n\.footer-line \{ display: block; \}')
        narrow = re.search(r'@media \(max-width: 48rem\) \{\s*\.footer-item \{[^}]*\}\s*'
                           r'\.footer-item:not\(:last-child\)::after \{ content: none; \}', self.CSS)
        self.assertIsNotNone(narrow)
        base = (ROOT / 'tools' / 'templates' / 'base.html').read_text(encoding='utf-8')
        foot = base[base.index('<p class="footer-row">'):base.index('</footer>')]
        self.assertEqual(foot.count('<span class="footer-line">'), 3)

    def test_the_home_page_prints_without_its_controls(self):
        start = self.CSS.index('@media print')
        printed = self.CSS[start:]
        for sel in ('.home-family-box', '[data-featured-another]', '.site-search', '.site-bar'):
            self.assertIn(sel, printed)
        self.assertRegex(printed, r'\.home-graves img\s*\{[^}]*max-width:\s*46px')


if __name__ == '__main__':
    unittest.main()
