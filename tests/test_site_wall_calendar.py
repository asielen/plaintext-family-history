"""
test_site_wall_calendar.py - the family site's calendar pages
(`site: calendar: true` also writes calendar.html, the year's front page, and
calendar/01.html to calendar/12.html, one a month; TOOLING §12).

A relative opens June and sees June's births, weddings and deaths, a small
face beside each name, and steps to the next month. It is held to the same
privacy rules as the home page's month panel: the living, the restricted and
the by-request never appear, and nothing hints at how many events were left
off. Expected answers come from those rules (SPEC §19, §21) and from
TOOLING §7b, not from the code's output.

Reuses the synthetic-index fixtures of tests/test_site_rings_calendar.py.
"""

import os
import re
import shutil
import sqlite3
import sys
import time
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

from test_site_rings_calendar import (   # noqa: E402
    BOTH_ON, LIVE, ME, OTHER, QUIET, UNK, _Base, site,
)

ON = 'site:\n  calendar: true\n'
JUNE = 'calendar/06.html'
MONTHS = [f'calendar/{n:02d}.html' for n in range(1, 13)]
MONTH_NAMES = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August',
               'September', 'October', 'November', 'December']


def day_list(html):
    """The part of a month page that lists its events day by day."""
    return html.split('<div class="wall-list">', 1)[1].split('</div>', 1)[0]


class WallCalendarTests(_Base):
    def seed_ada(self, date='1850-06-14'):
        self.person(ME, 'Ada Example')
        self.source('s-1111111111', 'Birth register')
        self.claim('c-1111111111', 's-1111111111', 'birth', date, [ME])

    def calendar_files(self):
        """Every calendar page in the site folder, by its address."""
        return sorted(p.relative_to(self.out).as_posix() for p in self.out.rglob('*.html')
                      if p.name == 'calendar.html' or p.parent.name == 'calendar')

    def whole_calendar(self):
        """The words of all the calendar pages, for "is on none of them"."""
        files = self.calendar_files()
        self.assertEqual(len(files), 13)
        return '\n'.join(self.page(rel) for rel in files)

    def assert_links_resolve(self, rel):
        """Every link and file a page names is there, and so is the place in
        it that a # points to."""
        here = (self.out / rel).parent
        found = re.findall(r'(?:href|src|action)="([^"]*)"', self.page(rel))
        self.assertTrue(found)
        for link in found:
            if link.startswith(('http', 'data:', 'mailto:')):
                continue
            path, _, frag = link.partition('#')
            target = here / path if path else self.out / rel
            self.assertTrue(target.is_file(), f'{rel} links {link}, which is not there')
            if frag:
                self.assertIn(f'id="{frag}"', target.read_text(encoding='utf-8'), link)

    def test_off_by_default_and_on_with_calendar_true(self):
        self.seed_ada()
        self.build()
        self.assertEqual(self.calendar_files(), [])
        self.config(ON)
        for linked in (False, True):
            self.build(linked=linked)
            self.assertEqual(self.calendar_files(), sorted(['calendar.html', *MONTHS]))

    def test_home_panel_links_to_the_wall_calendar(self):
        self.seed_ada()
        self.config(ON)
        self.build()
        self.assertIn('<a href="calendar.html" data-cal-link>The whole family calendar</a>',
                      self.page('index.html'))

    def test_a_phone_gets_the_month_as_a_list_of_dated_lines(self):
        # A day square on a phone is too narrow to read a name in, so a
        # narrow screen shows the page's list of days in place of the grid.
        self.seed_ada()
        self.config(ON)
        self.build()
        listed = day_list(self.page(JUNE))
        self.assertIn('id="d-14"', listed)
        self.assertIn('<h3>14 June</h3>', listed)
        self.assertIn('Ada Example', listed)
        css = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')
        phone = '\n'.join(re.findall(r'@media screen and \(max-width: 40rem\) \{\n(.*?)\n\}\n', css, re.S))
        self.assertRegex(phone, r'\.wall-calendar \.wall-month\s*\{\s*display:\s*none')
        self.assertNotRegex(css, r'\.wall-list[^{}]*\{[^}]*display:\s*none')

    def test_a_month_page_holds_its_own_month_only(self):
        self.seed_ada()
        self.person(OTHER, 'Fern Example')
        self.claim('c-2222222222', 's-1111111111', 'death', '1921-07-02', [OTHER])
        self.config(ON)
        self.build(today='2026-06-15')
        june, july = self.page(JUNE), self.page('calendar/07.html')
        self.assertIn('<title>June 2026, family calendar', june)
        self.assertRegex(june, r'<h1[^>]*>.*?June 2026</h1>')
        self.assertEqual(june.count('<table class="wall-month">'), 1)
        self.assertIn(f'b. <a href="../persons/{ME}.html">Ada Example</a> (1850)', june)
        self.assertNotIn('Fern Example', june)
        self.assertIn(f'd. <a href="../persons/{OTHER}.html">Fern Example</a> (1921)', july)
        self.assertNotIn('Ada Example', july)
        self.assertIn('Nothing on file for January yet.', self.page('calendar/01.html'))

    def test_the_grid_is_first_then_the_legend_the_list_and_the_undated(self):
        # The legend explains the short forms the grid uses, and on a busy
        # month the list below runs for many screens: it comes before the
        # list, so a phone, which hides the grid, still opens with it.
        self.seed_ada()
        self.person(OTHER, 'Fern Example')
        self.claim('c-2222222222', 's-1111111111', 'death', '1921-06', [OTHER])
        self.config(ON)
        self.build()
        html = self.page(JUNE)
        at = [html.index(part) for part in (
            '<h1', '<table class="wall-month">', '<p class="wall-legend">',
            '<h2>June, day by day</h2>', '<div class="wall-list">',
            'Also in June, day not recorded:')]
        self.assertEqual(at, sorted(at))
        self.assertEqual(html.count('class="wall-legend"'), 1)

    def test_a_busy_month_prints_its_grid_under_its_title(self):
        # A grid taller than a sheet, told not to split, leaves the first
        # sheet with the title alone. Only its rows are kept whole.
        css = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')
        self.assertIsNone(re.search(r'\.wall-month\s*\{[^}]*break-inside', css))
        self.assertTrue(re.search(r'table tr,[^{}]*\{\s*break-inside:\s*avoid', css))

    def test_every_event_is_in_the_list_once_and_and_more_links_its_day(self):
        self.person(ME, 'Ada Example')
        self.source('s-1111111111', 'Register')
        for n in range(5):
            self.claim(f'c-{n}000000000', 's-1111111111', 'birth', f'185{n}-06-14', [ME])
        self.claim('c-6000000000', 's-1111111111', 'death', '1921-06-30', [ME])
        self.config(ON)
        self.build()
        html = self.page(JUNE)
        grid = html.split('<table class="wall-month">', 1)[1].split('</table>', 1)[0]
        # Read aloud on its own, the link still says which day it opens.
        self.assertIn('<a href="#d-14" aria-label="and 2 more on 14 June">and 2 more</a>', grid)
        self.assertNotIn('#d-30', grid)           # nothing more to see that day
        listed = day_list(html)
        for year in ('1850', '1851', '1852', '1853', '1854', '1921'):
            self.assertEqual(listed.count(f'({year})'), 1, year)
        self.assertEqual(re.findall(r'id="(d-\d+)"', listed), ['d-14', 'd-30'])
        # The grid and the one list: no third copy anywhere on the page.
        self.assertEqual(html.count('(1850)'), 2)
        self.assertNotIn('All of June', html)
        self.assert_links_resolve(JUNE)

    def test_a_reader_can_step_through_the_months(self):
        self.seed_ada()
        self.config(ON)
        self.build(today='2026-06-15')
        for n, rel in enumerate(MONTHS):
            with self.subTest(rel):
                html = self.page(rel)
                before, after = (n - 1) % 12, (n + 1) % 12    # December and January meet
                self.assertIn(f'<a href="{before + 1:02d}.html" rel="prev">Previous month: '
                              f'{MONTH_NAMES[before]}</a>', html)
                self.assertIn(f'<a href="{after + 1:02d}.html" rel="next">Next month: '
                              f'{MONTH_NAMES[after]}</a>', html)
                self.assertIn('<a href="../calendar.html">The whole year 2026</a>', html)
                row = html.split('aria-label="Months of 2026"', 1)[1].split('</nav>', 1)[0]
                self.assertEqual(re.findall(r'aria-current="page">(\w+)<', row), [MONTH_NAMES[n]])
                self.assertEqual(re.findall(r'href="(\d\d)\.html"', row),
                                 [f'{m:02d}' for m in range(1, 13) if m != n + 1])
                self.assert_links_resolve(rel)

    def test_the_year_page_has_a_card_a_month_with_its_count(self):
        self.seed_ada()
        self.person(OTHER, 'Fern Example')
        self.person(LIVE, 'Cleo Example', living='true')
        self.claim('c-2222222222', 's-1111111111', 'death', '1921-06', [OTHER])
        self.claim('c-3333333333', 's-1111111111', 'birth', '1851-07-04', [OTHER])
        # A living cousin's birthdays are never counted.
        self.claim('c-4444444444', 's-1111111111', 'birth', '1990-06-20', [LIVE])
        self.claim('c-5555555555', 's-1111111111', 'baptism', '1990-08-20', [LIVE])
        self.config(ON)
        self.build(today='2026-06-15')
        html = self.page('calendar.html')
        self.assertIn('<title>Family calendar 2026', html)
        cards = re.findall(r'<li id="m-(\d+)"><a href="([^"]+)"><b>(\w+)</b> <span>([^<]*)</span>', html)
        self.assertEqual([c[:3] for c in cards],
                         [(str(n), MONTHS[n - 1], MONTH_NAMES[n - 1]) for n in range(1, 13)])
        said = {name: words for _n, _href, name, words in cards}
        self.assertEqual(said['June'], '2 events')
        self.assertEqual(said['July'], '1 event')
        self.assertEqual(said['August'], 'Nothing on file for August yet.')
        self.assertNotIn('wall-month', html)
        self.assertNotIn('Ada Example', html)
        self.assert_links_resolve('calendar.html')

    def test_year_only_dates_are_left_off_and_month_only_ones_are_listed(self):
        self.seed_ada(date='1850')
        self.person(OTHER, 'Fern Example')
        self.claim('c-2222222222', 's-1111111111', 'death', '1921-06', [OTHER])
        self.config(ON)
        self.build()
        html = self.page(JUNE)
        self.assertNotIn('Ada Example', self.whole_calendar())
        self.assertIn('Also in June, day not recorded:', html)
        self.assertIn('Fern Example', html)

    def test_every_exclusion_the_panel_makes_the_wall_calendar_makes(self):
        self.person(LIVE, 'Cleo Example', living='true')
        self.person(UNK, 'Dora Example', living='unknown')
        self.person(QUIET, 'Edna Example', extra='restricted: by-request\n')
        self.person(ME, 'Ada Example')
        self.person(OTHER, 'Fern Example')
        self.source('s-1111111111', 'Register')
        self.source('s-2222222222', 'Adoption file', restricted=1)
        self.source('s-3333333333', 'Death register')
        self.claim('c-1111111111', 's-1111111111', 'birth', '1990-06-14', [LIVE])
        self.claim('c-2222222222', 's-1111111111', 'birth', '1991-06-20', [UNK])
        self.claim('c-3333333333', 's-1111111111', 'death', '1930-06-21', [QUIET])
        self.claim('c-4444444444', 's-2222222222', 'birth', '1850-06-22', [ME])
        self.claim('c-5555555555', 's-1111111111', 'birth', '1851-06-23', [OTHER],
                   status='suggested')
        # A death that names a by-request informant keeps the record home.
        self.claim('c-6666666666', 's-3333333333', 'death', '1930-06-24', [ME, QUIET],
                   roles={ME: 'deceased', QUIET: 'informant'})
        self.config(ON)
        self.build()
        html = self.whole_calendar()
        for name in ('Cleo', 'Dora', 'Edna', 'Ada', 'Fern'):
            self.assertNotIn(name, html)
        for year in ('1990', '1991', '1930', '1850', '1851'):
            self.assertNotIn(f'({year})', html)
        # Nothing left to show, and nothing says how much was held back.
        for rel in ('calendar.html', JUNE):
            self.assertIn('Nothing on file for June yet.', self.page(rel))
            body = self.page(rel).split('<main', 1)[1].split('</main>', 1)[0]
            # The words a reader sees, not the markup (a drawing's aria-hidden).
            words = re.sub(r'<[^>]+>', ' ', body)
            self.assertNotRegex(words, r'(?i)left off|hidden|withheld|private|living')

    def test_the_living_are_off_the_calendar_in_a_linked_preview_too(self):
        self.person(LIVE, 'Cleo Example', living='true')
        self.source('s-1111111111', 'Register')
        self.claim('c-1111111111', 's-1111111111', 'birth', '1990-06-14', [LIVE])
        self.config(ON)
        self.build(linked=True)
        self.assertNotIn('Cleo', self.whole_calendar())

    def test_a_record_that_also_names_a_living_person_names_only_the_dead(self):
        self.person(ME, 'Ada Example')
        self.person(LIVE, 'Cleo Example', living='true')
        self.source('s-1111111111', 'Birth register')
        self.claim('c-1111111111', 's-1111111111', 'birth', '1950-06-14', [ME, LIVE],
                   roles={ME: 'child', LIVE: 'parent'})
        self.config(ON)
        self.build()
        self.assertIn('Ada Example', self.page(JUNE))
        self.assertNotIn('Cleo', self.whole_calendar())

    def test_feb_29_goes_on_feb_28_in_a_common_year_and_stays_in_a_leap_year(self):
        self.seed_ada(date='1852-02-29')
        self.config(ON)
        self.build(today='2027-03-01')
        common = self.page('calendar/02.html')
        self.assertIn('<h3>28 February</h3>', common)
        self.assertIn('Ada Example</a> (29 February) (1852)', common)
        self.build(today='2028-03-01')
        leap = self.page('calendar/02.html')
        self.assertIn('<h3>29 February</h3>', leap)
        self.assertIn('Ada Example</a> (1852)', leap)
        self.assertNotIn('(29 February)', leap)

    def test_more_than_three_in_a_day_shows_and_more_and_counts_only_shown(self):
        self.person(ME, 'Ada Example')
        self.person(OTHER, 'Fern Example')
        self.person(LIVE, 'Cleo Example', living='true')
        self.source('s-1111111111', 'Register')
        for i, pid in enumerate((ME, OTHER)):
            for j in range(2):
                self.claim(f'c-{i}{j}00000000', 's-1111111111', 'birth',
                           f'18{i}{j}-06-14', [pid])
        # Four people's worth of events on 14 June, plus a living one.
        self.claim('c-9900000000', 's-1111111111', 'birth', '1990-06-14', [LIVE])
        self.config(ON)
        self.build()
        html = self.page(JUNE)
        self.assertIn('and 1 more', html)
        self.assertNotIn('and 2 more', html)

    def test_switching_off_removes_every_calendar_page_and_the_folder(self):
        self.seed_ada()
        self.config(ON)
        self.build()
        self.assertEqual(len(self.calendar_files()), 13)
        self.config('')
        self.build()
        self.assertEqual(self.calendar_files(), [])
        self.assertFalse((self.out / 'calendar').exists())

    def test_a_person_who_becomes_private_is_gone_after_a_rebuild(self):
        self.seed_ada()
        self.config(ON)
        self.build()
        self.assertIn('Ada Example', self.page(JUNE))
        self.conn.execute("UPDATE persons SET living='true' WHERE id=?", (ME,))
        self.build()
        self.assertNotIn('Ada Example', self.whole_calendar())
        self.assertIn('Nothing on file for June yet.', self.page('calendar.html'))

    def test_the_workbench_keeps_its_week_panel_and_writes_no_wall_page(self):
        self.seed_ada()
        self.config(ON)
        self.build()
        self.out.joinpath('calendar.html').unlink()
        shutil.rmtree(self.out / 'calendar')
        with unittest.mock.patch.object(site, '_today', return_value='2026-06-15'):
            site.run_site(self.root, self.out, linked=True, workbench=True)
        self.assertEqual(self.calendar_files(), [])
        self.assertNotIn('wall calendar', self.page('index.html'))

    def test_a_rebuild_of_an_unchanged_archive_is_byte_identical(self):
        self.seed_ada()
        self.config(ON)
        self.build()
        first = {rel: (self.out / rel).read_bytes() for rel in self.calendar_files()}
        self.build()
        self.assertEqual(len(first), 13)
        self.assertEqual(first, {rel: (self.out / rel).read_bytes() for rel in self.calendar_files()})

    def test_the_dry_run_page_count_matches_the_pages_written(self):
        self.seed_ada()
        self.config(ON)
        res = self.build()
        written = len(list(self.out.rglob('*.html')))
        self.assertEqual(res['pages'], written)
        dry = site.run_site(self.root, self.out, linked=False, dry_run=True)
        self.assertEqual(dry['pages'], written)

    @unittest.skipUnless(site._PIL_AVAILABLE, 'Pillow not installed')
    def test_a_chosen_portrait_shows_beside_the_name(self):
        from PIL import Image
        img = self.root / 'photos' / '1950' / 'ada.png'
        img.parent.mkdir(parents=True, exist_ok=True)
        Image.new('RGB', (60, 40), (10, 20, 30)).save(img)
        self.person(ME, 'Ada Example', extra='profile_photo: ada.png\n')
        self.source('s-1111111111', 'Birth register')
        self.claim('c-1111111111', 's-1111111111', 'birth', '1850-06-14', [ME])
        (self.root / 'fha.yaml').write_text(
            'roots:\n  photos: photos\n' + ON, encoding='utf-8')
        for linked in (False, True):
            with self.subTest(linked=linked):
                self.build(linked=linked)
                self.assertIn('class="wall-face"', self.page(JUNE))
                self.assert_links_resolve(JUNE)

    @unittest.skipUnless(site._PIL_AVAILABLE, 'Pillow not installed')
    def test_a_chosen_portrait_that_also_shows_a_living_person_is_used_with_a_warning(self):
        # Ada has died; her chosen portrait is a group photo tagged to a
        # living cousin. The owner chose it, so it is her portrait everywhere
        # (owner decision on #622), the build warns, and the cousin is named
        # nowhere.
        from PIL import Image
        from photoindex import _DDL as PHOTOS_DDL
        img = self.root / 'photos' / '1950' / 'ada.png'
        img.parent.mkdir(parents=True, exist_ok=True)
        Image.new('RGB', (60, 40), (10, 20, 30)).save(img)
        self.person(ME, 'Ada Example', extra='profile_photo: photos/1950/ada.png\n')
        self.person(LIVE, 'Cleo Example', living='true')
        self.source('s-1111111111', 'Birth register')
        self.claim('c-1111111111', 's-1111111111', 'birth', '1850-06-14', [ME])
        (self.root / 'fha.yaml').write_text(
            'roots:\n  photos: photos\n' + ON, encoding='utf-8')
        pconn = sqlite3.connect(str(self.root / '.cache' / 'photos.sqlite'))
        pconn.executescript(PHOTOS_DDL)
        pconn.execute('INSERT INTO photos(path, group_id, is_primary, caption) '
                      'VALUES (?,?,?,?)', ('photos/1950/ada.png', 'g1', 1, ''))
        for pid in (ME, LIVE):
            pconn.execute('INSERT INTO photo_people(path, person_ref, via) VALUES (?,?,?)',
                          ('photos/1950/ada.png', pid, 'pid-keyword'))
        pconn.commit()
        pconn.close()
        future = time.time() + 10_000
        os.utime(self.root / '.cache' / 'photos.sqlite', (future, future))
        res = self.build()
        html = self.page(JUNE)
        self.assertIn('Ada Example', html)
        self.assertIn('wall-face', html)
        self.assertNotIn('Cleo', self.whole_calendar())
        self.assertTrue([m for m in res['messages']
                         if 'because you placed it there' in m and 'ada.png' in m
                         and 'shows someone living' in m], res['messages'])

    def test_month_only_events_pass_the_same_privacy_filter(self):
        self.person(LIVE, 'Cleo Example', living='true')
        self.person(QUIET, 'Edna Example', extra='restricted: by-request\n')
        self.person(OTHER, 'Fern Example')
        self.source('s-1111111111', 'Register')
        self.claim('c-1111111111', 's-1111111111', 'birth', '1990-06', [LIVE])
        self.claim('c-2222222222', 's-1111111111', 'death', '1930-06', [QUIET])
        self.source('s-2222222222', 'Death register')
        self.claim('c-3333333333', 's-2222222222', 'death', '1931-06', [OTHER])
        self.config(ON)
        self.build()
        html = self.whole_calendar()
        self.assertIn('Fern Example', html)
        self.assertIn('<b>June</b> <span>1 event</span>', self.page('calendar.html'))
        for leaked in ('Cleo', 'Edna', '(1990)', '(1930)'):
            self.assertNotIn(leaked, html)

    def test_feb_29_of_a_living_person_never_reaches_the_page(self):
        self.person(LIVE, 'Cleo Example', living='true')
        self.source('s-1111111111', 'Register')
        self.claim('c-1111111111', 's-1111111111', 'birth', '1992-02-29', [LIVE])
        self.config(ON)
        self.build(today='2027-03-01')
        html = self.whole_calendar()
        self.assertNotIn('Cleo', html)
        self.assertNotIn('(29 February)', html)

    def test_no_portrait_means_no_placeholder(self):
        self.seed_ada()
        self.config(ON)
        self.build()
        self.assertNotIn('wall-face', self.page(JUNE))


class BothPanelsStillWork(_Base):
    def test_rings_and_calendar_together_still_build(self):
        self.person(ME, 'Ada Example')
        self.config(BOTH_ON)
        self.build()
        self.assertTrue((self.out / 'calendar.html').exists())


if __name__ == '__main__':
    unittest.main()
