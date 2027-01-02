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

import base64
import datetime
import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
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

import _lib   # noqa: E402
from test_site_indexes import CHROME   # noqa: E402
from test_site_print import _hidden_selectors, _print_block   # noqa: E402

CALENDAR_JS = ROOT / 'tools' / 'templates' / 'vendor' / 'fha-calendar.js'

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
        self.assertIn('<a href="calendar.html" data-cal-link>Explore the family calendar</a>',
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
        self.assertRegex(june, r'<h1[^>]*>.*?June <span data-year-word>2026</span></h1>')
        self.assertEqual(june.count('<table class="wall-month">'), 1)
        self.assertRegex(june, rf'alt="Born"[^>]*> <a href="../persons/{ME}.html">Ada Example</a> \(1850\)')
        self.assertNotIn('Fern Example', june)
        self.assertRegex(july, rf'alt="Died"[^>]*> <a href="../persons/{OTHER}.html">Fern Example</a> \(1921\)')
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

    def test_every_event_is_in_the_list_once_and_the_day_number_links_it(self):
        self.person(ME, 'Ada Example')
        self.source('s-1111111111', 'Register')
        for n in range(5):
            self.claim(f'c-{n}000000000', 's-1111111111', 'birth', f'188{n}-06-14', [ME])
        self.claim('c-6000000000', 's-1111111111', 'death', '1921-06-30', [ME])
        self.config(ON)
        self.build()
        html = self.page(JUNE)
        grid = html.split('<table class="wall-month">', 1)[1].split('</table>', 1)[0]
        # Read aloud on its own, the link still says which day it opens. It
        # says nothing about how much more the day holds.
        self.assertIn('<a class="day-num" href="#d-14" aria-label="14 June, everything on this day">14</a>', grid)
        self.assertIn('<a class="day-num" href="#d-30"', grid)
        self.assertIn('<span class="day-num">15</span>', grid)
        self.assertNotIn('more on this day', html)
        listed = day_list(html)
        for year in ('1880', '1881', '1882', '1883', '1884', '1921'):
            self.assertEqual(listed.count(f'({year})'), 1, year)
        self.assertEqual(re.findall(r'id="(d-\d+)"', listed), ['d-14', 'd-30'])
        # The grid and the one list: no third copy anywhere on the page.
        self.assertEqual(html.count('(1884)'), 2)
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
                self.assertIn('<a href="../calendar.html#all">All months</a>', html)
                row = html.split('aria-label="Months"', 1)[1].split('</nav>', 1)[0]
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
        self.assertIn('<title>Family calendar - ', html)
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

    def test_a_line_names_the_record_a_merged_one_now_stands_for(self):
        # "Ancestors of" matches lines against the family file, which knows
        # only the surviving record.
        self.seed_ada()
        self.person(OTHER, 'Ada Example')
        path = next(self.root.rglob(f'*{ME}*.md'))
        path.write_text(path.read_text(encoding='utf-8').replace('---\n', f'---\nmerged_into: {OTHER}\n', 1),
                        encoding='utf-8')
        self.conn.execute('UPDATE persons SET merged_into=? WHERE id=?', (OTHER, ME))
        self.config(ON)
        self.build()
        self.assertEqual(re.findall(r'data-p="([^"]*)"', self.page(JUNE)), [OTHER])

    def test_feb_29_is_listed_as_the_29th_and_squared_on_the_28th_in_a_common_year(self):
        # The list is the same in every year; only the grid depends on which.
        self.seed_ada(date='1952-02-29')
        self.config(ON)
        self.build(today='2027-03-01')
        common = self.page('calendar/02.html')
        self.assertIn('<h3>29 February</h3>', common)
        grid = common.split('<table class="wall-month">', 1)[1].split('</table>', 1)[0]
        self.assertRegex(grid, r'href="#d-29" aria-label="28 February[^<]*>28</a>'
                               r'<span class="wall-line">.*?Ada Example</a> \(29 February\) \(1952\)')
        self.build(today='2028-03-01')
        leap = self.page('calendar/02.html')
        self.assertIn('<a class="day-num" href="#d-29"', leap)
        self.assertNotIn('(29 February)', leap)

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


class DayBoxTests(_Base):
    """What a day's square on the site shows: birthdays and wedding
    anniversaries of the last 150 years, newest first, four at most, and a
    link to the rest of the day. A large tree's squares were full of the
    1600s, and the birthday to remember was not in them."""

    def setUp(self):
        super().setUp()
        self.person(ME, 'Ada Example')
        self.person(OTHER, 'Fern Example')
        self.source('s-1111111111', 'Register')
        self.config(ON)
        self._claims = 0

    def event(self, kind, date, people=(ME,), **kw):
        self._claims += 1
        self.claim(f'c-{self._claims:010d}', 's-1111111111', kind, date, list(people), **kw)

    def square(self, day, rel=JUNE):
        """The HTML of one day's square."""
        found = re.search(rf'<td><(?:a|span) class="day-num"[^>]*>{day}</(?:a|span)>(.*?)</td>', self.page(rel))
        self.assertIsNotNone(found)
        return found.group(1)

    def years(self, day, rel=JUNE):
        return re.findall(r'\((\d{4})\)', self.square(day, rel))

    def test_a_square_shows_births_and_marriages_and_leaves_the_rest_to_the_list(self):
        self.event('birth', '1890-06-14')
        self.event('marriage', '1912-06-14', (ME, OTHER))
        for kind in ('baptism', 'death', 'burial', 'immigration'):
            self.event(kind, '1920-06-14')
        self.build()
        self.assertEqual(self.years(14), ['1912', '1890'])
        listed = day_list(self.page(JUNE))
        for word in ('Born', 'Married', 'Baptised', 'Died', 'Buried', 'Arrived'):
            self.assertIn(f'alt="{word}"', listed)

    def test_a_square_goes_150_years_back_from_the_year_of_the_build(self):
        self.event('birth', '1876-06-14')
        self.event('birth', '1875-06-14', (OTHER,))
        self.build(today='2026-06-15')
        self.assertEqual(self.years(14), ['1876'])
        self.build(today='2027-01-01')
        self.assertEqual(self.years(14), [])

    def test_a_square_has_four_lines_newest_first(self):
        for year in (1900, 1880, 1920, 1890, 1910, 1700):
            self.event('birth', f'{year}-06-14')
        self.build()
        self.assertEqual(self.years(14), ['1920', '1910', '1900', '1890'])
        # The day's list is newest first too.
        self.assertEqual(re.findall(r'\((\d{4})\)', day_list(self.page(JUNE))),
                         ['1920', '1910', '1900', '1890', '1880', '1700'])

    def test_a_day_with_nothing_has_no_link(self):
        self.event('birth', '1890-06-14')
        self.build()
        self.assertEqual(self.square(15), '')
        self.assertNotIn('href="#d-15"', self.page(JUNE))

    def test_a_birth_dated_after_this_year_is_a_slip_and_stays_in_the_list(self):
        self.event('birth', '2090-06-14')
        self.config(ON + '  calendar_box_years: 0\n')
        self.build()
        self.assertEqual(self.years(14), [])

    def test_each_line_has_its_drawn_mark_with_the_word_for_a_screen_reader(self):
        self.event('birth', '1890-06-14')
        self.event('marriage', '1912-06-14', (ME, OTHER))
        self.build()
        marks = re.findall(r'<img class="icon-mark wall-mark" src="([^"]+)" alt="([^"]+)"',
                           self.square(14))
        self.assertEqual(marks, [('../assets/symbols/mark-married.svg', 'Married'),
                                 ('../assets/symbols/mark-born.svg', 'Born')])
        for src, _word in marks:
            self.assertTrue((self.out / 'calendar' / src).is_file(), src)
        self.assertNotIn('b. ', self.square(14))
        self.assertNotIn('m. ', self.square(14))

    def test_a_missing_drawing_leaves_the_short_form(self):
        self.event('birth', '1890-06-14')
        with unittest.mock.patch.object(site._SiteBuilder, '_symbol_href', return_value=None):
            self.build()
        self.assertIn('b. ', self.square(14))
        self.assertNotIn('wall-mark', self.page(JUNE))

    def test_the_legend_says_what_the_marks_mean_and_how_far_back_they_go(self):
        self.event('birth', '1890-06-14')
        self.event('death', '1700-07-14')
        self.build()
        legend = re.search(r'<p class="wall-legend">.*?</p>', self.page(JUNE)).group(0)
        self.assertEqual(re.findall(r'mark-(\w+)\.svg', legend), ['born', 'married', 'born'])
        words = ' '.join(re.sub(r'<[^>]+>', '', legend).split())
        self.assertEqual(words, 'In the squares, since 1876: born, married. In the list: born')
        # No square of July shows a mark, so the squares' half is put away.
        july = self.page('calendar/07.html')
        self.assertIn('<span class="wall-legend-marks" hidden>', july)
        self.assertIn('mark-died.svg', july)
        # A phone hides the squares, and with them what their marks mean.
        css = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')
        phone = '\n'.join(re.findall(r'@media screen and \(max-width: 40rem\) \{\n(.*?)\n\}\n', css, re.S))
        self.assertRegex(phone, r'\.wall-legend-marks[^{}]*\{\s*display:\s*none')

    def test_the_setting_moves_the_limit_and_0_takes_it_off(self):
        for year in (1650, 1850, 1990):
            self.event('birth', f'{year}-06-14')
        for value, years in (('', ['1990']), (' 40', ['1990']), (' "200"', ['1990', '1850']),
                             (' 0', ['1990', '1850', '1650'])):
            with self.subTest(value=value):
                self.config(f'{ON}  calendar_box_years:{value}\n')
                res = self.build()
                self.assertEqual(self.years(14), years)
                self.assertFalse([m for m in res['messages'] if 'calendar_box_years' in m])
        self.assertIn('In the squares<span class="wall-since"></span>: ', self.page(JUNE))      # no year to name

    def test_a_wrong_value_warns_and_uses_150(self):
        self.event('birth', '1890-06-14')
        self.event('birth', '1870-06-14', (OTHER,))
        for value in ('-5', 'many', 'true', '12.5'):
            with self.subTest(value=value):
                self.config(f'{ON}  calendar_box_years: {value}\n')
                res = self.build()
                self.assertEqual(self.years(14), ['1890'])
                self.assertTrue([m for m in res['messages']
                                 if 'calendar_box_years' in m and '150' in m], res['messages'])

    def test_a_square_never_shows_or_counts_what_the_list_leaves_out(self):
        self.person(LIVE, 'Cleo Example', living='true')
        self.person(QUIET, 'Edna Example', extra='restricted: by-request\n')
        self.source('s-2222222222', 'Adoption file', restricted=1)
        self.source('s-3333333333', 'Death register')
        self.event('birth', '1890-06-14')
        self.event('death', '1950-06-14')
        self.event('birth', '1990-06-14', (LIVE,))
        self.event('marriage', '2010-06-14', (LIVE, OTHER))
        self.claim('c-8888888888', 's-3333333333', 'death', '1930-06-14', [QUIET])
        self.claim('c-9999999999', 's-2222222222', 'birth', '1895-06-14', [OTHER])
        self.event('birth', '1991-06-20', (LIVE,))
        self.build()
        self.assertEqual(self.years(14), ['1890'])
        self.assertEqual(self.square(20), '')
        self.assertEqual(day_list(self.page(JUNE)).count('<li '), 2)

    def test_the_owners_printed_calendar_is_the_same_whatever_the_site_shows(self):
        # `fha calendar --format html` lays its months out with the same code.
        def ev(kind, name, year):
            return {'type': kind, 'word': kind.title(), 'year': year, 'people': [{'name': name}]}
        month = {'month': 6, 'month_only': [], 'days': {14: [
            ev('death', 'Caleb Hartley', 1650), ev('birth', 'Thomas Hartley', 1840),
            ev('burial', 'Margaret Cole', 1921), ev('birth', 'Ida Castle', 1950)]}}
        before = _lib.wall_month_html(2026, month)
        page = (_lib.wall_month_squares_html(2026, month, mark=lambda kind: f'{kind}.svg', box_years=0)
                + _lib.wall_month_days_html(month, mark=lambda kind: f'{kind}.svg'))
        self.assertIn('data-kind="death" data-year="1650"', page)
        self.assertIn('wall-mark', page)
        self.assertEqual(_lib.wall_month_html(2026, month), before)
        self.assertIn('d. Caleb Hartley (1650)</span>', before)
        self.assertIn('<span class="wall-line">and 1 more</span>', before)
        for site_only in ('wall-mark', '#d-', 'In the squares', 'data-', 'wall-undated', 'wall-legend-list'):
            self.assertNotIn(site_only, before)


class DayNewsTests(_Base):
    """The newspaper articles printed on a day of any year, in a closed fold
    at the end of the day, and the small newspaper in its square."""

    def setUp(self):
        super().setUp()
        self.person(ME, 'Ada Example')
        self.config(ON)

    def article(self, sid, title, date, *, paper='Fairview Champion', people=(), restricted=0,
                source_class='original'):
        self.source(sid, title, source_type='newspaper', restricted=restricted)
        path = self.root / f'sources/newspaper/src_{sid}.md'
        path.write_text(path.read_text(encoding='utf-8').replace(
            'citation:', f'newspaper: "{paper}"\ncitation:' if paper else 'citation:'), encoding='utf-8')
        self.conn.execute('UPDATE sources SET date_edtf = ?, date_min = ?, source_class = ? WHERE id = ?',
                          (date, date, source_class, sid))
        for pid in people:
            self.conn.execute('INSERT INTO source_people(source_id, person_id) VALUES (?,?)', (sid, pid))

    def birth(self, date='1850-06-14', cid='c-1111111111'):
        self.source(f's-{cid[2:]}', 'Birth register')
        self.claim(cid, f's-{cid[2:]}', 'birth', date, [ME])

    def day(self, day, rel=JUNE):
        """One day of the list, or None when the list has no such day."""
        found = re.search(rf'<section class="wall-day[^"]*" id="d-{day}">.*?</section>', self.page(rel), re.S)
        return found and found.group(0)

    def links_resolve(self, rel=JUNE):
        WallCalendarTests.assert_links_resolve(self, rel)

    def test_a_day_ends_with_its_articles_oldest_first(self):
        self.birth()
        self.article('s-aaaaaaaaaa', 'Hartley barn <raised>', '1903-06-14', paper='Easton Star & Sun')
        self.article('s-bbbbbbbbbb', 'Hunters return', '1883-06-14')
        self.article('s-cccccccccc', 'Picnic at the mill', '1890-06-14', paper=None)
        self.build()
        day = self.day(14)
        self.assertRegex(day, r'(?s)Ada Example.*</ul>\s*<details class="wall-news" data-print-shut>')
        self.assertIn('<span>3 newspaper articles printed on 14 June</span></summary>', day)
        self.assertEqual(re.findall(r'<li><span class="page-kind">([^<]*)</span> <a href="([^"]*)">([^<]*)</a></li>', day), [
            ('Fairview Champion \u00b7 1883', '../sources/s-bbbbbbbbbb.html', 'Hunters return'),
            ('1890', '../sources/s-cccccccccc.html', 'Picnic at the mill'),
            ('Easton Star &amp; Sun \u00b7 1903', '../sources/s-aaaaaaaaaa.html', 'Hartley barn &lt;raised&gt;')])
        square = re.search(r'class="day-num"[^>]*>14</a>(.*?)</td>', self.page(JUNE)).group(1)
        self.assertIn('<a class="wall-news-mark" href="#d-14" aria-label="3 newspaper articles printed on 14 June"', square)
        self.links_resolve()

    def test_a_day_with_one_article_and_no_event_is_in_the_list(self):
        self.birth()
        self.article('s-aaaaaaaaaa', 'Hunters return', '1883-06-20')
        self.build()
        self.assertIn('wall-only-news', self.day(20))
        self.assertIn('>1 newspaper article printed on 20 June<', self.day(20))
        self.assertNotIn('<ul></ul>', self.day(20))
        self.assertNotIn('wall-news', self.day(14))
        # The articles are not events: the year's card counts the birth alone.
        self.assertIn('<b>June</b> <span>1 event</span>', self.page('calendar.html'))

    def test_a_month_with_articles_alone_is_not_called_empty(self):
        self.article('s-aaaaaaaaaa', 'Hunters return', '1883-06-20')
        self.build()
        june, july = self.page(JUNE), self.page('calendar/07.html')
        self.assertNotIn('Nothing on file', june)
        self.assertNotIn('wall-no-days', june)
        self.assertNotIn('Also print the full list', june)      # there is nothing it would print
        self.assertIn('<h2 class="wall-only-news">June, day by day</h2>', june)
        self.assertIn('<b>June</b> <span>1 newspaper article</span>', self.page('calendar.html'))
        self.assertIn('Nothing on file for July yet.', july)
        self.assertNotIn('wall-news', july)
        self.links_resolve()

    def test_an_article_of_29_february_is_listed_there_and_marked_on_the_28th_in_a_common_year(self):
        self.article('s-aaaaaaaaaa', 'Leap day dance', '1884-02-29')
        feb = 'calendar/02.html'
        self.build(today='2027-03-01')
        self.assertIn('>1 newspaper article printed on 29 February<', self.day(29, feb))
        self.assertIsNone(self.day(28, feb))
        self.assertIn('<a class="wall-news-mark" href="#d-29" aria-label="1 newspaper article printed on 29 February"',
                      self.page(feb))
        self.links_resolve(feb)
        self.article('s-bbbbbbbbbb', 'Ice on the creek', '1885-02-28')
        self.build(today='2027-03-01')
        self.assertIn('aria-label="2 newspaper articles printed on 28 and 29 February"', self.page(feb))
        self.assertIn('>1 newspaper article printed on 28 February<', self.day(28, feb))
        self.links_resolve(feb)

    def test_only_an_article_dated_to_the_day_and_no_index_entry_is_listed(self):
        self.article('s-aaaaaaaaaa', 'Year only', '1883')
        self.article('s-bbbbbbbbbb', 'Month only', '1883-06')
        self.article('s-cccccccccc', 'No such day', '1883-06-31')
        self.article('s-dddddddddd', 'An index entry', '1883-06-20', source_class='derivative')
        self.build()
        self.assertIn('Nothing on file for June yet.', self.page(JUNE))
        self.assertNotIn('wall-news', self.page(JUNE))

    def test_the_shared_site_lists_nothing_private_or_naming_the_living(self):
        self.person(LIVE, 'Cleo Example', living='true')
        self.person(UNK, 'Dora Example', living='unknown')
        self.person(QUIET, 'Edna Example', extra='restricted: by-request\n')
        self.article('s-aaaaaaaaaa', 'Open notice', '1883-06-20', people=(ME,))
        self.article('s-bbbbbbbbbb', 'Sealed notice', '1884-06-20', restricted=1)
        for sid, title, who in (('s-cccccccccc', 'Cleo wins a prize', LIVE), ('s-dddddddddd', 'Dora visits', UNK),
                                ('s-eeeeeeeeee', 'Edna sings', QUIET)):
            self.article(sid, title, '1985-06-21', people=(ME, who))
        self.article('s-ffffffffff', f'A visit from [[{LIVE}|Cleo]]', '1886-06-22')
        self.build()
        html = self.page(JUNE)
        self.assertIn('>1 newspaper article printed on 20 June<', self.day(20))
        self.assertIsNone(self.day(21))
        self.assertNotIn('href="#d-21"', html)
        for gone in ('Sealed', 'Cleo', 'Dora', 'Edna', '1884', '1985'):
            self.assertNotIn(gone, html)
        self.links_resolve()

    def test_the_owners_printed_calendar_has_no_articles(self):
        month = {'month': 6, 'month_only': [], 'days': {}, 'news': {20: [
            {'title': 'Hunters return', 'href': 'x.html', 'paper': '', 'year': 1883}]}}
        self.assertNotIn('Hunters', _lib.wall_month_html(2026, month))
        self.assertNotIn('news', _lib.wall_month_html(2026, month))


def pills(html):
    """{the kind's button: (its words, its count)} on a month's page."""
    return {value: (label, int(n)) for value, label, n in re.findall(
        r'class="pill" data-value="([^"]*)" data-label="([^"]*)".*?data-count>([\d,]+)<', html, re.S)}


class _Busy(_Base):
    """A June with nineteen events: ten births from 1700 on, one marriage, five
    deaths, a burial and a baptism on days, and a death known only to June."""

    def setUp(self):
        super().setUp()
        self.person(ME, 'Ada O\'Brien')
        self.person(OTHER, 'Fern Hartley')
        self.source('s-1111111111', 'Register')
        self.config(ON)
        self._claims = 0
        for n in range(10):
            self.event('birth', f'{1700 + 25 * n}-06-{n + 1:02d}')
        self.event('marriage', '1912-06-14', (ME, OTHER))
        for n in range(5):
            self.event('death', f'19{20 + n}-06-20', (OTHER,))
        self.event('burial', '1921-06-21', (OTHER,))
        self.event('baptism', '1890-06-22', (OTHER,))
        self.event('death', '1931-06', (OTHER,))

    def event(self, kind, date, people=(ME,)):
        self._claims += 1
        self.claim(f'c-{self._claims:010d}', 's-1111111111', kind, date, list(people))


class FindInAMonthTests(_Busy):
    """A name can be found in a month's list, and the list narrowed by kind and
    by years. The page holds it all and nothing more than the list says."""

    def test_every_line_carries_the_kind_and_year_it_already_says(self):
        self.build()
        html = self.page(JUNE)
        lines = re.findall(r'<li data-kind="(\w+)" data-year="(\d+)" data-p="[^"]+"><img[^>]*? alt="(\w+)".*?\((\d+)\)</li>', html)
        self.assertEqual(len(lines), 19)
        word = {'birth': 'Born', 'marriage': 'Married', 'death': 'Died', 'baptism': 'Baptised', 'burial': 'Buried'}
        for kind, year, said, said_year in lines:
            self.assertEqual((word[kind], year), (said, said_year))
        self.assertEqual(len(re.findall(r'data-year=', html)), 19)

    def test_the_controls_are_hidden_until_the_script_shows_them(self):
        self.build()
        html = self.page(JUNE)
        self.assertRegex(html, r'<div class="fbar"[^>]* hidden>')
        self.assertRegex(html, r'<p class="print-page wall-print" hidden>')
        self.assertRegex(html, r'<div class="list-empty" data-index-empty hidden>')
        self.assertIn('<script src="../vendor/fha-calendar.js" defer></script>', html)
        self.assertTrue((self.out / 'vendor' / 'fha-calendar.js').is_file())
        self.assertNotIn(' hidden', day_list(html))

    def test_the_buttons_are_the_kinds_of_the_month_with_their_counts(self):
        self.build()
        html = self.page(JUNE)
        self.assertEqual(pills(html), {
            '': ('All', 19), 'birth': ('Births', 10), 'marriage': ('Marriages', 1), 'death': ('Deaths', 6),
            'baptism': ('Baptisms', 1), 'burial': ('Burials', 1)})
        self.assertNotIn('Arrivals', html)
        self.assertIn('aria-live="polite">19 events<', html)
        self.assertIn('Show the whole month', html)

    def test_the_years_switch_is_there_unless_there_is_no_limit(self):
        self.build()
        self.assertIn('data-box-years="150"', self.page(JUNE))
        self.assertIn('Last 150 years', self.page(JUNE))
        self.config(f'{ON}  calendar_box_years: 0\n')
        self.build()
        self.assertNotIn('All years', self.page(JUNE))

    def test_a_short_month_is_a_plain_list(self):
        self.event('birth', '1890-07-01')
        self.build()
        for rel in ('calendar/07.html', 'calendar/08.html'):
            html = self.page(rel)
            self.assertNotIn('data-fbar', html)
            self.assertIn('Print this month', html)
        self.assertIn('Also print the full list', self.page('calendar/07.html'))
        self.assertNotIn('Also print the full list', self.page('calendar/08.html'))    # there is none

    def test_the_year_has_a_box_that_loads_nothing_by_itself(self):
        self.build()
        html = self.page('calendar.html')
        self.assertRegex(html, r'<div class="fbar"[^>]* hidden>')
        self.assertNotIn('calendar-data.js"', html)
        self.assertNotIn('Fern', html)
        self.assertTrue((self.out / 'data' / 'calendar-data.js').is_file())


@unittest.skipUnless(shutil.which('node'), 'node is not installed')
class CalendarScriptTests(unittest.TestCase):
    """vendor/fha-calendar.js: what it finds, counts and links."""

    def node(self, script, given=None):
        r = subprocess.run(['node', '-e', 'const C = require(process.argv[1]); const input = JSON.parse(process.argv[2]);'
                            + script, str(CALENDAR_JS), json.dumps(given)],
                           capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_only_the_names_of_a_line_are_looked_in(self):
        got = self.node('console.log(JSON.stringify(input.map(C.namesOf)));', [
            'b. Ada Hartley (1850)', ' bap. Ada (Addie) Hartley (1850)', 'm. Ada Hartley and Bert Cole (1870)',
            'd. Ada Hartley (29 February) (1852)', 'm. Ada Hartley, Bert Cole and Ida Anderson (1870)'])
        self.assertEqual(got, ['Ada Hartley', 'Ada (Addie) Hartley', 'Ada Hartley Bert Cole', 'Ada Hartley',
                               'Ada Hartley Bert Cole Ida Anderson'])
        # "and" on the way to Anderson is not every wedding, here as in the year's box.
        lines = ['m. Ada Hartley and Bert Cole (1870)', 'b. Ida Anderson (1880)', 'm. Cole Hartley and Ida Anderson (1890)']
        got = self.node('console.log(JSON.stringify(input.map((l) => C.passes('
                        "{names: C.namesOf(l), kind: '', year: 1}, {q: 'and', kind: '', period: ''}, 0))));", lines)
        self.assertEqual(got, [False, True, True])

    ROWS = [{'names': 'Mary O\u2019Brien', 'kind': 'birth', 'year': 1700},
            {'names': 'Thomas Hartley', 'kind': 'birth', 'year': 1876},
            {'names': 'Thomas Hartley and Mary O\u2019Brien', 'kind': 'marriage', 'year': 1875}]

    def shown(self, **state):
        state = {'q': '', 'kind': '', 'period': '', **state}
        return self.node('console.log(JSON.stringify(input[0].map((r) => C.passes(r, input[1], 1876))));',
                         [self.ROWS, state])

    def test_a_name_a_kind_and_the_years_choose_together(self):
        self.assertEqual(self.shown(), [True, True, True])
        for typed in ("o'brien", 'OBrien', 'mary o', 'brien'):
            self.assertEqual(self.shown(q=typed), [True, False, True], typed)
        self.assertEqual(self.shown(q='tho har', kind='marriage'), [False, False, True])
        self.assertEqual(self.shown(period='near'), [False, True, False])      # the first year is in
        self.assertEqual(self.shown(period='before', kind='birth'), [True, False, False])

    def test_a_button_counts_what_it_would_show(self):
        got = self.node('console.log(JSON.stringify(C.kindCounts(input[0], input[1], 1876)));',
                        [self.ROWS, {'q': 'mary', 'kind': 'marriage', 'period': ''}])
        self.assertEqual(got, {'': 2, 'birth': 1, 'marriage': 1})

    def test_the_count_line(self):
        got = self.node('console.log(JSON.stringify(input.map((a) => C.countWords(...a))));',
                        [[340, 340, False], [12, 1340, True], [0, 340, True], [1, 1, False]])
        self.assertEqual(got, ['340 events', '12 of 1,340 events', '0 of 340 events', '1 event'])

    def test_the_choices_in_words_for_paper(self):
        got = self.node('console.log(JSON.stringify(input.map((a) => C.chosenWords(...a))));', [
            [{'q': 'hartley', 'kind': 'marriage', 'period': 'before'}, 'Marriages', 1876],
            [{'q': '', 'kind': '', 'period': 'near'}, 'All', 1876], [{'q': '', 'kind': '', 'period': ''}, 'All', 0]])
        self.assertEqual(got, ['names with \u201chartley\u201d, marriages, before 1876', '1876 and later', ''])

    def test_a_name_is_read_once_however_often_the_year_is_searched(self):
        # Eleven thousand names read again for each word of each search held up
        # every letter typed on a slow computer.
        data = {'people': [[f'Zo\u00eb Hartley{i}', ''] for i in range(50)],
                'events': [['06-14', 'birth', 1875, [i]] for i in range(50)]}
        got = self.node('let n = 0; const real = String.prototype.normalize;'
                        'String.prototype.normalize = function (f) { n++; return real.call(this, f); };'
                        "const out = []; for (const q of ['zoe', 'zoe hart', 'zoe hartley1 z h'])"
                        ' { n = 0; out.push([C.findInYear(input, q).length, n]); }'
                        'console.log(JSON.stringify(out));', data)
        self.assertEqual([found for found, _n in got], [50, 50, 11])
        self.assertLessEqual(got[0][1], 150)
        self.assertEqual([n for _found, n in got[1:]], [0, 0])

    def test_the_years_file_gives_names_dates_and_the_day_on_its_page(self):
        data = {'people': [['Thomas Hartley', 'persons/a.html'], ['Mary O\u2019Brien', ''], ['Ada Cole', '']],
                'events': [['06-14', 'marriage', 1875, [0, 1]], ['02-29', 'birth', 1848, [0]],
                           ['12-05', 'death', 1901, [0], 0], ['01-01', 'birth', 1850, [2]]]}
        def find(q):
            return self.node('console.log(JSON.stringify(C.findInYear(input[0], input[1])));', [data, q])
        got = find('hartley')
        self.assertEqual([(e['names'], e['when'], e['href']) for e in got], [
            ('Thomas Hartley', 'Born 29 February 1848', 'calendar/02.html#d-29'),
            ('Thomas Hartley', 'Died 5 December 1901', 'calendar/12.html#d-5'),
            ('Thomas Hartley and Mary O\u2019Brien', 'Married 14 June 1875', 'calendar/06.html#d-14')])
        self.assertEqual(len(find("thomas o'brien")), 1)       # both names, one wedding
        self.assertEqual((find('  '), find('zzyzx')), ([], []))


@unittest.skipUnless(CHROME, 'Chrome is not installed')
class InTheBrowserTests(_Busy):
    """What the reader sees, from file://, with no server."""

    SEEN = ("(function () { function on(q) { return Array.prototype.filter.call(document.querySelectorAll(q),"
            " function (n) { return n.getClientRects().length > 0; }); }"
            " return {lines: on('.wall-days li[data-kind]').length, days: on('.wall-day').map(function (n) { return n.id; }),"
            " undated: on('.wall-undated').length, empty: on('[data-index-empty]').length,"
            " count: document.querySelector('[data-index-count]').textContent, clear: on('[data-index-clear]').length,"
            " focus: document.activeElement.id}; })()")

    def open(self, rel, width=1050, phone=False):
        from _cdp import Cdp
        cdp = Cdp(CHROME, width, 900, shared=True)
        self.addCleanup(cdp.close)
        if phone:
            cdp.phone()
        cdp.open((self.out / rel.split('#')[0]).as_uri() + rel[len(rel.split('#')[0]):])
        cdp.wait_for("document.querySelector('[data-index]').hasAttribute('data-drawn')", 20, 'the controls')
        return cdp

    def type(self, cdp, words):
        cdp.value("(function () { var q = document.getElementById('index-q'); q.focus(); q.value = " + json.dumps(words)
                  + "; q.dispatchEvent(new Event('input', {bubbles: true})); })()")

    def press(self, cdp, selector):
        cdp.value(f'(function () {{ var b = document.querySelector({json.dumps(selector)}); b.focus(); b.click(); }})()')
        return cdp.value(self.SEEN)

    def test_typing_and_buttons_narrow_the_list_and_one_button_brings_it_back(self):
        self.build()
        cdp = self.open(JUNE)
        self.assertEqual(cdp.value(self.SEEN)['count'], '19 events')
        kinds = ("(function () { var out = {}; document.querySelectorAll('[data-filter=kind] [data-value]').forEach(function (b) {"
                 " out[b.getAttribute('data-value')] = [Number(b.querySelector('[data-count]').textContent),"
                 " b.classList.contains('is-empty')]; }); return out; })()")
        self.assertEqual(cdp.value(kinds)['birth'], [10, False])
        self.type(cdp, 'hartley')
        cdp.wait_for("document.querySelector('[data-index-count]').textContent === '9 of 19 events'")
        seen = cdp.value(self.SEEN)
        self.assertEqual((seen['lines'], seen['days'], seen['undated'], seen['focus']),
                         (9, ['d-14', 'd-20', 'd-21', 'd-22'], 1, 'index-q'))
        self.assertEqual(cdp.value(kinds), {'': [9, False], 'birth': [0, True], 'marriage': [1, False],
                                            'death': [6, False], 'baptism': [1, False], 'burial': [1, False]})
        seen = self.press(cdp, '[data-value="marriage"]')
        self.assertEqual((seen['lines'], seen['days'], seen['undated']), (1, ['d-14'], 0))
        self.assertTrue(cdp.value("document.activeElement.getAttribute('aria-pressed') === 'true'"))
        seen = self.press(cdp, '[data-value="before"]')
        self.assertEqual((seen['lines'], seen['empty'], seen['count']), (0, 1, '0 of 19 events'))
        seen = self.press(cdp, '[data-index-clear]')
        self.assertEqual((seen['lines'], seen['empty'], seen['count'], seen['clear'], seen['focus']),
                         (19, 0, '19 events', 0, 'index-q'))
        self.assertEqual(cdp.value('location.hash'), '')

    def test_a_square_goes_to_its_day_even_when_the_day_was_left_out(self):
        self.build()
        cdp = self.open(JUNE)
        self.press(cdp, '[data-value="marriage"]')
        cdp.value("document.querySelector('td[data-day=d-20] a.day-num').click()")
        cdp.frames()
        got = cdp.value("(function () { var d = document.querySelector('.wall-day:target');"
                        " return {id: d && d.id, top: d.getBoundingClientRect().top,"
                        " bar: document.querySelector('.fbar').getBoundingClientRect().bottom}; })()")
        self.assertEqual(got['id'], 'd-20')
        self.assertGreaterEqual(got['top'], got['bar'] - 1)      # not under the bar
        self.assertEqual(cdp.value(self.SEEN)['lines'], 19)
        # A day with nothing on it is not a button.
        self.assertFalse(cdp.value("document.querySelectorAll('.wall-month td')[29].hasAttribute('data-day')"))

    def test_an_address_with_a_day_opens_on_that_day(self):
        for n in range(40):
            self.event('death', f'{1850 + n}-06-{15 + n % 15}', (OTHER,))
        self.build()
        # On a slow line the page has gone to the day before the script comes
        # and puts the bar in over the list.
        page, tag = self.out / JUNE, '<script src="../vendor/fha-calendar.js" defer></script>'
        html = page.read_text(encoding='utf-8')
        self.assertIn(tag, html)
        page.write_text(html.replace(tag, ''), encoding='utf-8')
        from _cdp import Cdp
        cdp = Cdp(CHROME, 1050, 900, shared=True)
        self.addCleanup(cdp.close)
        cdp.open(page.as_uri() + '#d-14')
        cdp.wait_for('window.scrollY > 0')
        cdp.value("(function () { var s = document.createElement('script'); s.src = '../vendor/fha-calendar.js';"
                  " document.body.appendChild(s); })()")
        cdp.wait_for("document.querySelector('[data-index]').hasAttribute('data-drawn')")
        cdp.frames()
        top, bar, down = cdp.value(
            "[document.getElementById('d-14').getBoundingClientRect().top,"
            " document.querySelector('.fbar').getBoundingClientRect().bottom, window.scrollY]")
        self.assertGreater(down, 0)
        self.assertGreaterEqual(top, bar - 1)      # below the bar, which has just come in
        self.assertLess(top, bar + 40)

    def test_a_phone_has_room_for_a_finger(self):
        self.build()
        cdp = self.open(JUNE, phone=True)
        cdp.value("document.querySelector('[data-fbar-toggle]').click()")
        small = cdp.value(
            "Array.prototype.filter.call(document.querySelectorAll('.wall-calendar :is(.fbar, .wall-print) :is(button, .ctl, label)'),"
            " function (n) { var r = n.getBoundingClientRect(); return r.width > 2 && r.height > 0 && r.height < 43.5; })"
            ".map(function (n) { return n.outerHTML.slice(0, 120); })")
        self.assertEqual(small, [])
        self.assertTrue(cdp.value('document.documentElement.scrollWidth <= window.innerWidth'))

    def test_the_year_opens_on_this_month_and_finds_a_name(self):
        self.build()
        cdp = self.open('calendar.html#all')
        self.assertEqual(cdp.value("(function () { var li = document.querySelector('.wall-year li');"
                                   " return [li.id, li.textContent.indexOf('This month') >= 0,"
                                   " document.querySelectorAll('.wall-year [aria-current]').length,"
                                   " document.querySelectorAll('.wall-year li').length]; })()"),
                         [f'm-{datetime.date.today().month}', True, 1, 12])
        self.assertFalse(cdp.value('!!window.FHA_CALENDAR'))       # nothing fetched yet
        self.type(cdp, 'obrien')
        cdp.wait_for("document.querySelectorAll('.wall-found li').length === 11")
        self.assertEqual(cdp.value("document.querySelector('[data-index-count]').textContent"), '11 events dated to the day')
        self.assertEqual(cdp.value("document.querySelector('.wall-found a').getAttribute('href')"), 'calendar/06.html#d-1')
        self.type(cdp, 'zzyzx')
        cdp.wait_for("!document.querySelector('[data-index-empty]').hidden")
        self.assertIn('Events known only to the month are on the month\u2019s page.',
                      cdp.value("document.querySelector('[data-index-empty]').innerText"))

    def test_the_year_shows_fifty_names_and_then_more(self):
        for n in range(60):
            self.event('death', f'{1800 + n}-07-{n % 28 + 1:02d}')
        self.build()
        cdp = self.open('calendar.html#all')
        self.type(cdp, 'obrien')
        cdp.wait_for("document.querySelectorAll('.wall-found li').length > 0")
        seen = ("(function () { var m = document.querySelector('[data-index-more]'); return ["
                "document.querySelectorAll('.wall-found li').length, m.getClientRects().length > 0]; })()")
        self.assertEqual(cdp.value(seen), [50, True])
        cdp.value("(function () { var m = document.querySelector('[data-index-more]'); m.focus(); m.click(); })()")
        self.assertEqual(cdp.value(seen), [71, False])
        self.assertEqual(cdp.value("Array.prototype.indexOf.call(document.querySelectorAll('.wall-found a'),"
                                   " document.activeElement)"), 50)

    def test_the_year_says_when_the_names_did_not_arrive_and_asks_again(self):
        self.build()
        names = self.out / 'data' / 'calendar-data.js'
        kept = names.read_bytes()
        names.unlink()
        cdp = self.open('calendar.html#all')
        self.type(cdp, 'obrien')
        cdp.wait_for("document.querySelector('[data-index-count]').textContent === 'The list of names did not arrive. Type again to try once more; the months below still open.'")
        self.assertTrue(cdp.value("document.querySelector('[data-index-empty]').hidden"))
        names.write_bytes(kept)
        self.type(cdp, 'obrie')
        cdp.wait_for("document.querySelectorAll('.wall-found li').length === 11")

    def sheets(self, cdp, paper=(8.5, 11)):
        """The words on each printed sheet, which must lie on its side."""
        try:
            from pypdf import PdfReader
        except ImportError:
            self.skipTest('pypdf is not installed')
        pdf = base64.b64decode(cdp.send('Page.printToPDF', preferCSSPageSize=True,
                                        paperWidth=paper[0], paperHeight=paper[1])['data'])
        pages = PdfReader(io.BytesIO(pdf)).pages
        self.assertTrue(all(p.mediabox.width > p.mediabox.height for p in pages))
        return [' '.join(p.extract_text().split()) for p in pages]

    def ask_for_the_list(self, cdp):
        cdp.value("document.querySelector('[data-print-list]').click()")

    def test_a_month_with_nothing_in_its_squares_prints_its_list(self):
        this_year = datetime.date.today().year
        for n in range(20):
            self.event('birth', f'{1650 + n}-07-{n + 3:02d}')      # all before the squares' first year
        self.event('birth', '1661-09')                             # and one month with no day at all
        self.build(today=f'{this_year}-06-15')
        for rel, said in (('calendar/07.html', '(1669)'), ('calendar/09.html', '(1661)')):
            with self.subTest(rel):
                cdp = self.cdp_plain(rel)
                self.assertTrue(cdp.value("document.querySelector('[data-print-list]').checked"))
                for paper in ((8.5, 11), (8.27, 11.69)):
                    sheets = self.sheets(cdp, paper)
                    self.assertEqual(len(sheets), 1, sheets)
                    self.assertIn(said, sheets[0])
        self.ask_for_the_list(cdp := self.cdp_plain('calendar/07.html'))      # not wanted after all
        sheets = self.sheets(cdp)
        self.assertEqual(len(sheets), 1)
        self.assertNotIn('(1669)', sheets[0])
        self.assertFalse(self.cdp_plain(JUNE).value("document.querySelector('[data-print-list]').checked"))

    def cdp_plain(self, rel):
        """`open` for a month too short to have the filter bar."""
        from _cdp import Cdp
        cdp = Cdp(CHROME, 1050, 900, shared=True)
        self.addCleanup(cdp.close)
        cdp.open((self.out / rel).as_uri())
        cdp.wait_for("!document.querySelector('.wall-print').hidden", 20, 'the print button')
        return cdp

    def test_a_filtered_list_on_paper_says_so_and_has_only_its_lines(self):
        since = datetime.date.today().year - 150       # the script counts from the year shown
        self.build()
        cdp = self.open(JUNE)
        self.assertNotIn('more on this day', self.sheets(cdp)[0])
        self.ask_for_the_list(cdp)
        whole = ' '.join(self.sheets(cdp))
        self.assertIn('(1921)', whole)
        self.assertNotIn('19 events', whole)
        self.assertNotIn('more on this day', whole)
        self.type(cdp, 'hartley')
        cdp.wait_for("document.querySelector('[data-index-count]').textContent === '9 of 19 events'")
        self.press(cdp, '[data-value="death"]')
        self.press(cdp, '[data-value="near"]')
        _grid, listed = self.sheets(cdp)
        self.assertIn('6 of 19 events: names with \u201chartley\u201d, deaths, %d and later' % since, listed)
        self.assertEqual(re.findall(r'Fern Hartley \((\d+)\)', listed)[-6:],
                         [str(y) for y in (1924, 1923, 1922, 1921, 1920, 1931)])
        self.assertNotIn('Ada', listed)
        # The screen has its own count, once.
        self.assertFalse(cdp.value("document.querySelector('.wall-chosen').getClientRects().length > 0"))
        self.press(cdp, '[data-index-clear]')
        self.assertNotIn('of 19 events', ' '.join(self.sheets(cdp)))

    def test_the_foot_line_is_never_alone_on_a_sheet(self):
        for day in range(1, 32):
            for n in range(5):
                self.event('death', f'{1900 + n}-08-{day:02d}', (OTHER,))
        self.event('birth', '1899-08-01', (OTHER,))      # a square with a line, so the list is asked for
        self.build(today='2026-06-15')
        cdp = self.open('calendar/08.html')
        self.ask_for_the_list(cdp)
        for left in range(155, 60, -5):      # a sheet that is just full is somewhere on the way
            cdp.value("document.querySelectorAll('.wall-days li').forEach(function (li, i) { li.hidden = i >= %d; });"
                      "document.querySelectorAll('.wall-day').forEach(function (d) {"
                      " d.hidden = !d.querySelector('li:not([hidden])'); });" % left)
            last = self.sheets(cdp)[-1]
            self.assertIn('Printed from', last, left)
            self.assertIn('Fern Hartley', last, left)
        self.assertTrue(cdp.value("!!document.querySelector('main > .print-foot')"))      # and it is put back

    def test_a_quiet_month_prints_larger_than_a_full_one(self):
        self.event('birth', '1950-09-09')
        for day in range(1, 32):
            for n in range(4):
                self.event('marriage', f'{1900 + n}-08-{day:02d}', (ME, OTHER))
        self.build(today='2026-06-15')
        size = {}
        for rel in ('calendar/08.html', 'calendar/09.html'):
            size[rel] = self.cdp_plain(rel).value(
                "(function () { window.dispatchEvent(new Event('beforeprint'));"
                " var pt = parseFloat(document.querySelector('.wall-month').style.getPropertyValue('--wall-pt'));"
                " window.dispatchEvent(new Event('afterprint')); return pt; })()")
        self.assertEqual(size['calendar/09.html'], 10)
        self.assertLess(size['calendar/08.html'], 8)

    def printed(self, cdp):
        """(the number of sheets, True when each lies on its side)."""
        pdf = base64.b64decode(cdp.send('Page.printToPDF', preferCSSPageSize=True)['data'])
        boxes = re.findall(rb'/MediaBox\s*\[\s*0 0 ([\d.]+) ([\d.]+)', pdf)
        self.assertTrue(boxes)
        return len(boxes), all(float(w) > float(h) for w, h in boxes)

    def test_a_month_prints_on_one_sheet_and_the_list_when_asked(self):
        # The fullest month there is: six weeks, four long lines in every square.
        for day in range(1, 32):
            for n in range(5):
                self.event('marriage', f'{1900 + n}-08-{day:02d}', (ME, OTHER))
        self.build(today='2026-06-15')      # August 2026 has six weeks
        for rel in (JUNE, 'calendar/08.html'):
            with self.subTest(rel):
                cdp = self.open(rel)
                self.assertEqual(self.printed(cdp), (1, True))
                self.assertFalse(cdp.value("!!document.querySelector('.for-paper')"))     # the screen is as it was
                cdp.value("document.querySelector('[data-print-list]').click()")
                sheets, sideways = self.printed(cdp)
                self.assertGreater(sheets, 1)
                self.assertTrue(sideways)


@unittest.skipUnless(CHROME, 'Chrome is not installed')
class AnyYearAndAncestorsTests(_Base):
    """The month is drawn for whatever year is asked, and can be narrowed to
    one person and those they descend from."""

    GRID = ("(function () { var out = {}; document.querySelectorAll('.wall-month td').forEach(function (td) {"
            " var n = td.querySelector('.day-num'); if (!n) return;"
            " out[n.textContent] = [td.cellIndex, [].map.call(td.querySelectorAll('.wall-line'),"
            " function (l) { return l.textContent.trim(); })]; }); return out; })()")

    def setUp(self):
        super().setUp()
        self.person(ME, 'Ada Example')
        self.person(OTHER, 'Fern Example')
        self.person(QUIET, 'Cole Example')
        self.source('s-1111111111', 'Register')
        self.claim('c-1111111111', 's-1111111111', 'birth', '1890-06-14', [ME])
        self.claim('c-2222222222', 's-1111111111', 'birth', '1920-06-14', [OTHER])
        self.claim('c-3333333333', 's-1111111111', 'birth', '1892-06-20', [QUIET])
        self.claim('c-4444444444', 's-1111111111', 'birth', '1892-02-29', [QUIET])
        # Fern is Ada's child; Cole is no relation.
        self.conn.execute('INSERT INTO relationships (person_id, rel, other_id) VALUES (?,?,?)',
                          (OTHER, 'parent', ME))
        self.config(ON)
        self.build()

    def open(self, rel, query=''):
        from _cdp import Cdp
        cdp = Cdp(CHROME, 1050, 900, shared=True)
        self.addCleanup(cdp.close)
        cdp.open((self.out / rel).as_uri() + query)
        cdp.wait_for("document.querySelector('.wall-calendar').hasAttribute('data-drawn')", 20, 'the grid')
        return cdp

    def test_a_month_opens_on_todays_year_and_steps_to_any_other(self):
        cdp = self.open(JUNE, '?y=2026')
        self.assertEqual(cdp.value(self.GRID)['14'][0], 0)            # 14 June 2026 is a Sunday
        cdp.value("document.querySelector('[data-year-step=\\'1\\']').click()")
        self.assertEqual(cdp.value(self.GRID)['14'][0], 1)            # and a Monday in 2027
        self.assertEqual(cdp.value("document.querySelector('h1 [data-year-word]').textContent"), '2027')
        self.assertIn('y=2027', cdp.value("document.querySelector('[rel=next]').getAttribute('href')")
                      + ('y=2027' if datetime.date.today().year == 2027 else ''))
        # Squares reach 150 years back from the year shown.
        cdp.value("(function () { var y = document.querySelector('[data-year-box]'); y.value = 1900;"
                  " y.dispatchEvent(new Event('change')); })()")
        grid = cdp.value(self.GRID)
        self.assertEqual(grid['14'][1], ['Ada Example (1890)'])       # Fern is not born yet
        plain = self.open(JUNE)
        self.assertEqual(plain.value("document.querySelector('[data-year-box]').value"),
                         str(datetime.date.today().year))

    def test_february_follows_the_year(self):
        cdp = self.open('calendar/02.html', '?y=2028')
        self.assertEqual(cdp.value(self.GRID)['29'][1], ['Cole Example (1892)'])
        cdp.value("document.querySelector('[data-year-step=\\'-1\\']').click()")
        grid = cdp.value(self.GRID)
        self.assertNotIn('29', grid)
        self.assertEqual(grid['28'][1], ['Cole Example (29 February) (1892)'])

    def test_ancestors_of_one_person_leaves_their_line_only(self):
        cdp = self.open(JUNE, f'?of={OTHER}')
        cdp.wait_for("!document.querySelector('.wall-of').hidden", 20, 'the choice')
        grid = cdp.value(self.GRID)
        self.assertEqual(grid['14'][1], ['Fern Example (1920)', 'Ada Example (1890)'])
        self.assertEqual(grid['20'][1], [])
        self.assertFalse(cdp.value("document.querySelector('#d-20').getClientRects().length > 0"))
        self.assertIn('Only Fern Example and their ancestors: 2 events in June.',
                      cdp.value("document.querySelector('.wall-of').textContent"))
        self.assertIn(f'of={OTHER}', cdp.value("document.querySelector('[rel=next]').getAttribute('href')"))
        cdp.value("document.querySelector('[data-everyone]').click()")
        self.assertEqual(cdp.value(self.GRID)['20'][1], ['Cole Example (1892)'])

    def test_a_person_is_chosen_by_typing_their_name(self):
        cdp = self.open(JUNE)
        cdp.value("(function () { var q = document.getElementById('wall-of-box'); q.focus(); q.value = 'fern';"
                  " q.dispatchEvent(new Event('input')); })()")
        cdp.wait_for("!!document.querySelector('.wall-pick [role=option]')", 20, 'the names')
        cdp.value("document.querySelector('.wall-pick [role=option]')"
                  ".dispatchEvent(new MouseEvent('mousedown', {bubbles: true}))")
        self.assertEqual(cdp.value(self.GRID)['20'][1], [])

    def test_a_name_is_still_offered_with_the_search_box_turned_off(self):
        self.config(ON + '  search: false\n')
        self.build()
        html = self.page(JUNE)
        self.assertNotIn('site-search', html)
        self.assertEqual(html.count('vendor/fha-search.js'), 1)
        cdp = self.open(JUNE)
        cdp.value("(function () { var q = document.getElementById('wall-of-box'); q.focus(); q.value = 'fern';"
                  " q.dispatchEvent(new Event('input')); })()")
        cdp.wait_for("!!document.querySelector('.wall-pick [role=option]')", 20, 'the names')

    def test_the_calendar_opens_on_todays_month(self):
        from _cdp import Cdp
        cdp = Cdp(CHROME, 1050, 900, shared=True)
        self.addCleanup(cdp.close)
        cdp.send('Page.navigate', url=(self.out / 'calendar.html').as_uri())
        cdp.wait_for(f"location.pathname.endsWith('/calendar/{datetime.date.today().month:02d}.html')", 20, 'today')


@unittest.skipUnless(CHROME, 'Chrome is not installed')
class NewsInTheBrowserTests(_Busy):
    """The folds beside the choices, the squares and paper, from file://."""

    article = DayNewsTests.article
    SEEN = InTheBrowserTests.SEEN
    open, type, press = InTheBrowserTests.open, InTheBrowserTests.type, InTheBrowserTests.press
    sheets, cdp_plain = InTheBrowserTests.sheets, InTheBrowserTests.cdp_plain
    ask_for_the_list = InTheBrowserTests.ask_for_the_list

    def setUp(self):
        super().setUp()
        self.article('s-aaaaaaaaaa', 'Hartley wins at the fair', '1883-06-01')   # Ada O'Brien's day
        self.article('s-bbbbbbbbbb', 'Hartley barn raised', '1884-06-20')        # Fern Hartley's day
        self.article('s-cccccccccc', 'Hartley picnic', '1885-06-25')             # nobody's day

    FOLDS = ("Array.prototype.filter.call(document.querySelectorAll('.wall-news'), function (d) {"
             " return d.getClientRects().length > 0; }).map(function (d) { return [d.parentNode.id, d.open]; })")

    def test_a_choice_never_looks_in_the_articles(self):
        self.build()
        cdp = self.open(JUNE)
        everything = [['d-1', False], ['d-20', False], ['d-25', False]]
        self.assertEqual(cdp.value(self.FOLDS), everything)
        self.assertEqual(cdp.value(self.SEEN)['count'], '19 events')
        cdp.value("document.querySelector('#d-20 summary').click()")
        self.type(cdp, 'hartley')
        cdp.wait_for("document.querySelector('[data-index-count]').textContent === '9 of 19 events'")
        # The 1st and the 25th have the name in an article alone. The 20th has
        # an event that matches, and keeps its fold as the reader left it.
        self.assertEqual(cdp.value(self.FOLDS), [['d-20', True]])
        self.assertEqual(cdp.value(self.SEEN)['days'], ['d-14', 'd-20', 'd-21', 'd-22'])
        self.type(cdp, 'picnic')
        cdp.wait_for("!document.querySelector('[data-index-empty]').hidden")
        self.assertEqual(cdp.value(self.FOLDS), [])
        self.press(cdp, '[data-index-clear]')
        self.assertEqual(cdp.value(self.FOLDS), [['d-1', False], ['d-20', True], ['d-25', False]])

    def test_the_mark_goes_to_its_day_even_when_the_day_was_left_out(self):
        self.build()
        cdp = self.open(JUNE)
        self.press(cdp, '[data-value="marriage"]')
        self.assertEqual(cdp.value(self.FOLDS), [])
        cdp.value("document.querySelector('td[data-day=d-25] .wall-news-mark').click()")
        cdp.frames()
        self.assertEqual(cdp.value('location.hash'), '#d-25')
        self.assertTrue(cdp.value("document.querySelector('#d-25').matches(':target')"
                                  " && !document.querySelector('#d-25').hidden"))
        self.assertEqual(cdp.value(self.SEEN)['lines'], 19)

    def test_a_phone_has_the_folds_and_room_to_press_them(self):
        self.build()
        cdp = self.open(JUNE, phone=True)
        self.assertEqual(len(cdp.value(self.FOLDS)), 3)
        self.assertGreaterEqual(cdp.value("document.querySelector('.wall-news summary').offsetHeight"), 44)
        cdp.value("document.querySelectorAll('.wall-news').forEach(function (d) { d.open = true; })")
        self.assertTrue(cdp.value('document.documentElement.scrollWidth <= window.innerWidth'))

    def test_paper_has_no_articles_and_no_day_with_only_them(self):
        self.event('death', '1931-07')                       # July: a death with no day, and an article
        self.article('s-dddddddddd', 'July parade', '1886-07-04')
        self.article('s-eeeeeeeeee', 'August heat', '1887-08-05')      # August: an article alone
        self.build(today='2026-06-15')
        cdp = self.open(JUNE)
        cdp.value("document.querySelector('#d-20 .wall-news').open = true")
        for asked in (False, True):
            if asked:
                self.ask_for_the_list(cdp)
            words = ' '.join(self.sheets(cdp))
            self.assertNotRegex(words, r'(?i)newspaper|barn raised|picnic')
            self.assertNotIn('25 June', words)
            self.assertEqual('20 June' in words, asked)
        for rel in ('calendar/07.html', 'calendar/08.html'):
            sheets = self.sheets(self.cdp_plain(rel))
            self.assertEqual(len(sheets), 1, sheets)
            self.assertNotRegex(sheets[0], r'(?i)newspaper|parade|heat|day by day|4 July|5 August|Nothing on file')
            self.assertIn('Printed from', sheets[0])
        self.assertTrue(cdp.value("document.querySelector('#d-20 .wall-news').open"))     # as the reader left it


class HomeLinksTests(_Base):
    """The home page's two links into the calendar open a day its month page
    has. They went to today's date whatever was on file, and on a quiet day
    the reader was left at the top of the month."""

    article = DayNewsTests.article

    def setUp(self):
        super().setUp()
        self.person(ME, 'Ada Example')
        self.source('s-1111111111', 'Register')
        for n, date in enumerate(('1850-08-17', '1852-08-23', '1848-02-29', '1901-12-30')):
            self.claim(f'c-{n}111111111', 's-1111111111', 'birth', date, [ME])
        self.article('s-aaaaaaaaaa', 'Hunters return', '1883-08-26')
        self.article('s-bbbbbbbbbb', 'Leap year ball', '1884-02-29')
        self.config(ON)

    def assert_opens(self, href):
        path, _, day = href.partition('#')
        page = self.page(path)
        if day:
            self.assertIn(f'id="{day}"', page, href)

    @unittest.skipUnless(shutil.which('node'), 'node is not installed')
    def test_every_day_of_the_year_opens_a_day_that_is_there(self):
        script = ("const H = require(process.argv[1]); globalThis.window = {}; require(process.argv[2]);"
                  "const out = []; for (const y of [2027, 2028]) for (let n = 1; n <= 366; n++) {"
                  " const t = new Date(y, 0, n); for (const a of [false, true])"
                  " out.push([t.getMonth() + 1, t.getDate(), a, y, H.dayHref(window.FHA_CALENDAR, t, a)]); }"
                  "console.log(JSON.stringify(out));")
        for built in ('2027-01-05', '2028-01-05'):      # without and with a 29 February
            self.build(today=built)
            r = subprocess.run(['node', '-e', script, str(CALENDAR_JS.with_name('fha-home.js')),
                                str(self.out / 'data' / 'calendar-data.js')],
                               capture_output=True, text=True, encoding='utf-8')
            self.assertEqual(r.returncode, 0, r.stderr)
            got = json.loads(r.stdout)
            for *_when, href in got:
                self.assert_opens(href)
            at = {tuple(when): href for *when, href in got}
            self.assertEqual(at[8, 20, False, 2027], 'calendar/08.html#d-23')     # three days each way: ahead
            self.assertEqual(at[8, 20, True, 2027], 'calendar/08.html#d-26')
            self.assertEqual(at[5, 1, False, 2027], 'calendar/05.html')
            # Only the 29th has anything, and the data cannot say whether the page does.
            self.assertEqual(at[2, 29, False, 2028], 'calendar/02.html#d-29')

    @unittest.skipUnless(CHROME, 'Chrome is not installed')
    def test_the_links_on_the_page_on_a_quiet_day(self):
        from _cdp import Cdp
        self.build(today='2027-08-20')
        cdp = Cdp(CHROME, 1050, 900, shared=True)
        self.addCleanup(cdp.close)
        cdp.send('Page.enable')
        cdp.send('Page.addScriptToEvaluateOnNewDocument', source=(
            '(function () { var Real = Date; function Fixed() { return arguments.length'
            ' ? new (Function.prototype.bind.apply(Real, [null].concat([].slice.call(arguments))))()'
            ' : new Real(2027, 7, 20, 12); } Fixed.prototype = Real.prototype; Fixed.now = Real.now;'
            ' window.Date = Fixed; })();'))
        cdp.open((self.out / 'index.html').as_uri())
        cdp.wait_for("!document.getElementById('cal-printed').hidden", 20, 'the week')
        links = cdp.value("[].map.call(document.querySelectorAll('.family-calendar > p:not([hidden]) a'),"
                          " function (a) { return [a.textContent, a.getAttribute('href')]; })")
        self.assertEqual(links, [
            ['Explore the family calendar', 'calendar/08.html#d-23'],
            ['1 newspaper article was printed in this week', 'calendar/08.html#d-26']])
        for _words, href in links:
            self.assert_opens(href)


class CalendarOnPaperTests(unittest.TestCase):
    def test_paper_has_the_grid_and_no_controls(self):
        css = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')
        self.assertRegex(css, r'@page wall-month \{ size: landscape;')
        block = _print_block(css)
        self.assertRegex(block, r'\.page-calendar-month main \{ page: wall-month; \}')
        hidden = ' '.join(_hidden_selectors(block))
        for part in ('.wall-nav', '.print-page', '.fbar', '.page-calendar-month .site-header',
                     '.wall-calendar:not(.prints-list) :is(.wall-days'):
            self.assertIn(part, hidden)


class BothPanelsStillWork(_Base):
    def test_rings_and_calendar_together_still_build(self):
        self.person(ME, 'Ada Example')
        self.config(BOTH_ON)
        self.build()
        self.assertTrue((self.out / 'calendar.html').exists())


if __name__ == '__main__':
    unittest.main()
