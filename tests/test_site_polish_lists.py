"""
test_site_polish_lists.py: the whole-site audit's findings on the lists and the
home page's family lines (S8, S9, S10, P10 to P13, and the home page's half of M1).

What a relative sees: People and People by time show their words before the
big name list has arrived and do not jump when it does; a family name's page
reaches every record that names the family; the home page says where all the
family names are and shows each line's oldest face whole; a search offers only
the kinds of result it found, and says years the way the lists do; the lists
open without a sentence about who is left out; the small link beside a family
name says what it opens.
"""

import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import test_site_home as home_tests   # noqa: E402
import test_site_people_lists as lists   # noqa: E402
import test_site_indexes as idx   # noqa: E402
import test_site_person_records as pr   # noqa: E402
from test_site_indexes import base_id   # noqa: E402

site = lists.site
home_site = home_tests.site    # the home tests build with their own copy of the module
VENDOR = ROOT / 'tools' / 'templates' / 'vendor'
HAS_NODE = shutil.which('node') is not None


class ScriptsWaitTests(lists._Lists):
    """S8: the page's words come first; the name list loads after them."""

    def test_both_scripts_start_after_the_page_has_painted_in_order(self):
        self.many()
        self.build()
        for rel in ('people.html', 'people-by-time.html'):
            page = self.text(rel)
            data = '<script type="fha/lazy" data-src="data/search-data.js"></script>'
            index = '<script type="fha/lazy" data-src="vendor/fha-index.js"></script>'
            self.assertIn(data, page, rel)
            self.assertIn(index, page, rel)
            self.assertLess(page.index(data), page.index(index), rel)
            # No plain or deferred script tag asks for them while the page paints.
            self.assertNotRegex(page, r'<script src="[^"]*(search-data|fha-index)\.js"')

    def test_the_search_box_has_its_room_from_the_first_paint(self):
        self.many()
        self.build()
        for rel in ('people.html', 'people-by-time.html'):
            page = self.text(rel)
            self.assertRegex(page, r'<div class="fbar"[^>]*data-reserve data-wake', rel)
            self.assertIn('<noscript><style>.fbar[data-reserve] { display: none; }</style></noscript>', page, rel)
            # The count line the script writes is already there, so the bar
            # does not grow a line when it binds.
            self.assertRegex(page, r'<span class="fbar-count" data-index-count aria-live="polite">[^<\s][^<]*</span>', rel)

    def test_the_index_script_starts_at_once_when_the_page_is_already_loaded(self):
        js = (VENDOR / 'fha-index.js').read_text(encoding='utf-8')
        self.assertIn('document.currentScript', js)
        self.assertNotIn('setTimeout(start', js)

    def shifts(self, pages):
        """Each page's layout-shift score once its script has bound the
        search box, with the site's fonts held back."""
        from _cdp import Cdp
        self.many()
        self.build()
        scores = {}
        c = Cdp(idx.CHROME, 1050, 900, shared=True)
        try:
            c.send('Page.enable')
            # The words stay in the fallback font from the first paint. The
            # site's fonts swap in when they arrive (font-display: swap), and
            # on a busy machine they arrive after the first paint: the swap
            # nudges the header and title a few pixels (about 0.002, measured),
            # which on top of the list's own move once read 0.0102. That is
            # the font, not the lists; this measures what the lists move.
            c.send('Network.enable')
            c.send('Network.setBlockedURLs', urls=['*.woff2'])
            c.send('Page.addScriptToEvaluateOnNewDocument', source=(
                "window.__cls=0;new PerformanceObserver(l=>{for(const e of l.getEntries())"
                "if(!e.hadRecentInput)window.__cls+=e.value}).observe({type:'layout-shift',buffered:true})"))
            for rel in pages:
                c.open((self.out / rel).as_uri())
                c.wait_for("document.querySelector('[data-index-q]') && !document.querySelector('.fbar[inert]')",
                           20, 'the script to bind the search box')
                self.assertFalse(c.value("Array.prototype.some.call(document.fonts,"
                                         " function (f) { return f.status === 'loaded'; })"),
                                 'a site font got through: the measure would include its swap')
                scores[rel] = c.value('window.__cls')
        finally:
            c.close()
        return scores

    @unittest.skipUnless(idx.CHROME, 'Chrome is not installed')
    def test_in_a_browser_the_lists_arrive_and_nothing_moves(self):
        for rel, score in self.shifts(('people.html', 'people-by-time.html')).items():
            self.assertLess(score, 0.01, rel)

    @unittest.skipUnless(idx.CHROME, 'Chrome is not installed')
    def test_the_people_by_time_list_does_not_drop_when_its_script_arrives(self):
        # The count line under the search box is in the page from the start,
        # so the bar does not grow a line (23 px, 0.0084) when the script
        # writes the count and the list under it stays where she is reading.
        score = self.shifts(('people-by-time.html',))['people-by-time.html']
        self.assertLess(score, 0.001)

    def test_the_largest_name_is_open_in_the_html_itself(self):
        self.many()
        self.build()
        page = self.text('people.html')
        self.assertRegex(page, r'(?s)<li class="sgroup is-open" id="name-ashbrook"[^>]*>\s*<p class="sgroup-head">'
                               r'.*?<div class="sgroup-body">\s*<ul class="prows">\s*<li class="prow"')
        self.assertEqual(len(re.findall(r'<li class="prow"', page)), 12)


class QuietListsTests(lists._Lists):
    """P12: privacy is applied without a lead sentence about it."""

    def test_no_list_opens_with_who_is_left_out(self):
        self.seed_family()
        self.build()
        for rel in ('people.html', 'people-by-time.html', 'born/1800.html', 'born/1850.html'):
            path = self.out / rel
            if path.is_file():
                self.assertNotIn('Living people are not listed', path.read_text(encoding='utf-8'), rel)
        self.assertNotIn('Living people are not listed', self.text('people.html'))
        self.assertNotIn('Living people are not listed', self.text('people-by-time.html'))
        for born in (self.out / 'born').glob('*.html'):
            self.assertNotIn('Living people are not listed', born.read_text(encoding='utf-8'))


class AboutTheNameTests(unittest.TestCase):
    """P13: the small link beside a family name says what it opens."""

    def test_the_link_reads_about_the_name(self):
        js = (VENDOR / 'fha-index.js').read_text(encoding='utf-8')
        self.assertIn("'sgroup-page', 'About the name'", js)
        self.assertNotIn("'Name page'", js)


class SurnameRecordsTests(lists._Lists):
    """S9: every record that names the family is reachable."""

    def records(self, n):
        self.person('p-001aaaaaaa', 'Ann Wren')
        for i in range(n):
            sid = 's-' + base_id(i)
            self.source(sid, f'Register page {i:03d}', date=str(1850 + i % 60))
            self.claim('c-' + base_id(i), sid, 'residence', str(1850 + i % 60), ['p-001aaaaaaa'])

    def test_a_name_with_more_than_a_hundred_records_lists_them_all(self):
        self.records(130)
        self.build()
        page = self.text('surnames/wren.html')
        self.assertEqual(len(re.findall(r'<li class="rrow"', page)), 130)
        self.assertNotRegex(page, r'and \d+ more\.')

    def test_past_the_most_a_page_lists_a_real_link_to_the_sources_search(self):
        self.records(30)
        with mock.patch.object(site, '_SURNAME_RECORDS', 20):
            self.build()
        page = self.text('surnames/wren.html')
        self.assertEqual(len(re.findall(r'<li class="rrow"', page)), 20)
        self.assertRegex(page, r'Showing 20 of 30 records[^<]*<a href="\.\./sources\.html#q=Wren">Search all 30 in the sources</a>')
        self.assertNotRegex(page, r'<p class="note">and \d+ more\.</p>')

    def test_a_long_list_prints_its_first_fifty_and_says_how_many_more(self):
        self.records(70)
        self.build()
        page = self.text('surnames/wren.html')
        self.assertIn('data-print-limit="50"', page)
        self.assertIn('<p class="print-only">20 more records that mention this family are on the site.</p>', page)
        css = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')
        self.assertIn('.index-embedded[data-print-limit] .rrows > li:nth-child(n+51) { display: none; }', css)
        js = (VENDOR / 'fha-index.js').read_text(encoding='utf-8')
        self.assertIn('cfg.printLimit ? Math.min(list.length, cfg.printLimit)', js)

    @unittest.skipUnless(idx.CHROME, 'Chrome is not installed')
    def test_on_paper_with_no_script_only_fifty_rows_print(self):
        from _cdp import Cdp
        self.records(70)
        self.build()
        c = Cdp(idx.CHROME, 1050, 900, shared=True)
        try:
            c.send('Emulation.setScriptExecutionDisabled', value=True)
            c.paper()
            c.open((self.out / 'surnames' / 'wren.html').as_uri())
            shown = c.value("Array.from(document.querySelectorAll('.rrows > li')).filter(l => l.offsetParent !== null).length")
            self.assertEqual(shown, 50)
            self.assertTrue(c.value("getComputedStyle(document.querySelector('.print-only')).display !== 'none'"))
        finally:
            c.close()


class HomeFamilyLinesTests(home_tests._Home):
    """S10 and M1 (home page): a way to every family name, cards that fill
    the row, and each line's face centred on the tagged face."""

    def seed(self, extra_names=0):
        self._seed_person(home_tests.THOMAS, 'Thomas Hartley', surname='Hartley')
        self._seed_person(home_tests.CALEB, 'Caleb Hartley', surname='Hartley')
        for i in range(extra_names):
            self._seed_person(f'p-{i:03d}zzzzzzz', f'Ann Name{chr(97 + i)}', surname=f'Name{chr(97 + i)}')
        self._born(home_tests.CALEB, 1810)
        # Caleb is the featured ancestor, so the line's card shows Thomas's face.
        self._config(f'  featured_person: {home_tests.CALEB}\n')

    def test_the_heading_links_every_family_name(self):
        self.seed(extra_names=7)
        self._run()
        page = self.home()
        section = re.search(r'<section id="family-lines" class="section section-family-lines home-section"[^>]*>.*?</section>',
                            page, re.S).group(0)
        self.assertRegex(section, r'</h2> <a class="home-lines-all" href="people\.html">All 8 family names</a>')
        self.assertLess(section.index('All 8 family names'), section.index('<ul'))

    def test_no_link_when_the_cards_already_are_every_name(self):
        self.seed(extra_names=1)
        self._run()
        self.assertNotIn('family names</a>', self.home())

    def test_the_cards_fill_the_row(self):
        css = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')
        self.assertRegex(css, r'ul\.pcards\.home-lines\s*\{[^}]*repeat\(auto-fit')

    CARDS = ("Array.from(document.querySelectorAll('ul.home-lines > li')).map(function (li) {"
             "var r = li.getBoundingClientRect(); return [Math.round(r.top), Math.round(r.width)]; })")

    def cards(self, width, phone=False):
        from _cdp import Cdp
        c = Cdp(idx.CHROME, width, 900, shared=True)
        try:
            if phone:
                c.phone(width)
            c.open((self.out_dir / 'index.html').as_uri())
            return c.value(self.CARDS)
        finally:
            c.close()

    @unittest.skipUnless(idx.CHROME, 'Chrome is not installed')
    def test_cards_keep_a_card_size_with_one_name_and_fill_the_row_with_four(self):
        self.seed(extra_names=3)
        self._run()
        four_wide = self.cards(1440)
        self.assertEqual(len(four_wide), 4)
        self.assertEqual({t for t, _w in four_wide}, {four_wide[0][0]}, 'four across at 1440')
        four_desk = self.cards(1050)
        self.assertEqual({t for t, _w in four_desk}, {four_desk[0][0]}, 'four across at 1050')
        phone = self.cards(390, phone=True)
        self.assertEqual([t for t, _w in phone][:2], [phone[0][0]] * 2, 'two across on a phone')
        self.assertLess(phone[0][1], 200)
        self.assertGreater(phone[2][0], phone[0][0])

    @unittest.skipUnless(idx.CHROME, 'Chrome is not installed')
    def test_one_name_is_one_card_size_not_a_banner(self):
        self.seed()
        self._run()
        for width, phone in ((1440, False), (390, True)):
            cards = self.cards(width, phone)
            self.assertEqual(len(cards), 1)
            self.assertLessEqual(cards[0][1], 290, width)

    def test_a_cropped_portrait_is_centred_on_the_tagged_face(self):
        from PIL import Image
        picture = self.archive_root / 'wide.jpg'
        Image.new('RGB', (1200, 600), 'white').save(picture)
        face = (0.85, 0.3, 0.1, 0.2)
        files = {home_tests.THOMAS: picture}
        self.seed()
        with mock.patch.object(home_site._SiteBuilder, '_profile_photo_file',
                               lambda s, pid: files.get(pid)), \
             mock.patch.object(home_site._SiteBuilder, '_profile_photo_href',
                               lambda s, pid, page_dir: 'media/wide.jpg' if pid in files else None), \
             mock.patch.object(home_site._SiteBuilder, '_face_boxes_of_file',
                               lambda s, f: [face]):
            self._run()
        lines = re.search(r'<ul class="pcards home-lines".*?</ul>', self.home(), re.S).group(0)
        want = home_site._crop_focus(2.0, 4 / 3, [face])
        self.assertTrue(want and want != '50% 50%')
        self.assertIn(f'<img src="media/wide.jpg" alt="" loading="lazy" style="object-position: {want}">', lines)

    def test_a_picture_with_no_marked_face_keeps_the_middle(self):
        from PIL import Image
        picture = self.archive_root / 'wide.jpg'
        Image.new('RGB', (1200, 600), 'white').save(picture)
        files = {home_tests.THOMAS: picture}
        self.seed()
        with mock.patch.object(home_site._SiteBuilder, '_profile_photo_file',
                               lambda s, pid: files.get(pid)), \
             mock.patch.object(home_site._SiteBuilder, '_profile_photo_href',
                               lambda s, pid, page_dir: 'media/wide.jpg' if pid in files else None):
            self._run()
        lines = re.search(r'<ul class="pcards home-lines".*?</ul>', self.home(), re.S).group(0)
        self.assertIn('<img src="media/wide.jpg" alt="" loading="lazy">', lines)


class StartUpTests(lists._Lists):
    """The People list comes alive however the page loads."""

    def chrome_page(self, script, *, width=1050):
        from _cdp import Cdp
        self.many()
        self.build()
        c = Cdp(idx.CHROME, width, 900, shared=True)
        c.send('Page.enable')
        c.send('Page.addScriptToEvaluateOnNewDocument', source=script)
        return c

    @unittest.skipUnless(idx.CHROME, 'Chrome is not installed')
    def test_printing_before_the_page_has_loaded_still_brings_the_list_to_life(self):
        # beforeprint at the end of parsing starts the lazy scripts early; the
        # script then runs while the page is still "interactive".
        c = self.chrome_page("document.addEventListener('DOMContentLoaded', function () {"
                             " window.dispatchEvent(new Event('beforeprint')); });")
        try:
            c.open((self.out / 'people.html').as_uri())
            c.wait_for("document.querySelectorAll('.sgroup-toggle').length > 0 && !document.querySelector('.fbar[inert]')",
                       20, 'the list to come alive')
        finally:
            c.close()

    @unittest.skipUnless(idx.CHROME, 'Chrome is not installed')
    def test_reaching_for_the_search_box_starts_the_scripts_and_keeps_it_usable(self):
        # The page never "finishes": the load event waits on a picture that
        # never comes, as on a slow line, so only the reader's touch can start
        # the scripts.
        c = self.chrome_page("window.addEventListener('DOMContentLoaded', function () {"
                             " var i = new Image(); i.src = 'http://10.255.255.1/never.png'; document.body.appendChild(i);"
                             " window.pageRead = true; });")
        try:
            c.send('Page.navigate', url=(self.out / 'people.html').as_uri())
            # Read to its end, so fha-site.js is listening for the touch below.
            c.wait_for("window.pageRead && !!document.querySelector('[data-index-q]')", 20, 'the box')
            self.assertFalse(c.value("document.querySelector('[data-index-q]').readOnly"))
            self.assertFalse(c.value("document.querySelector('.fbar').hasAttribute('inert')"))
            self.assertEqual(c.value("document.querySelectorAll('.sgroup-toggle').length"), 0)
            # Typed before the scripts arrive: it is kept and searched once they do.
            c.value("(function () { var q = document.querySelector('[data-index-q]'); q.value = 'Ash';"
                    " q.dispatchEvent(new Event('pointerdown', {bubbles: true})); })()")
            c.wait_for("document.querySelectorAll('.sgroup-toggle').length > 0 && document.querySelector('[data-index-results]') && !document.querySelector('[data-index-results]').hidden",
                       20, 'the typed search to run')
            self.assertEqual(c.value("document.querySelector('[data-index-q]').value"), 'Ash')
            self.assertGreater(c.value("document.querySelectorAll('[data-index-results] .prow').length"), 0)
        finally:
            c.close()

    def test_the_wake_markup_and_loader(self):
        self.many()
        self.build()
        page = self.text('people.html')
        self.assertRegex(page, r'<div class="fbar"[^>]*data-reserve data-wake')
        self.assertNotIn('readonly', page)   # a phone opens its keyboard
        site_js = (VENDOR / 'fha-site.js').read_text(encoding='utf-8')
        self.assertIn("querySelectorAll('[data-wake]')", site_js)


class LateRecordsScriptTests(pr._Records):
    """The person page's Records rows keep their "N facts" buttons when the
    records script is slow to arrive."""

    @unittest.skipUnless(idx.CHROME, 'Chrome is not installed')
    def test_every_row_with_facts_has_its_button_on_page_two_with_a_late_script(self):
        import functools
        import http.server
        import threading
        import time
        from _cdp import Cdp
        self.seed()
        for i in range(30):
            sid = f's-m{i:09d}'
            self.source(sid, f'Fairview Herald notice {i}', source_type='newspaper', date=str(1860 + i))
            self.dated(f'c-m{i:09d}', sid, 'residence', str(1860 + i), f'{1860 + i}-01-01', f'{1860 + i}-12-31')
        self.build()

        class Slow(http.server.SimpleHTTPRequestHandler):
            def do_GET(self):
                if self.path.endswith('fha-records.js'):
                    time.sleep(2.5)
                super().do_GET()

            def log_message(self, *a):
                pass
        server = http.server.ThreadingHTTPServer(
            ('127.0.0.1', 0), functools.partial(Slow, directory=str(self.out)))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        c = Cdp(idx.CHROME, 1440, 900, shared=True)
        try:
            c.open(f'http://127.0.0.1:{server.server_address[1]}/persons/{pr.THOMAS}.html')
            c.wait_for("document.querySelectorAll('ul.rrows-person > li .rrow-says-btn').length > 0", 20, 'the records buttons')
            c.value("document.querySelector('[data-index-pager] [data-page-step=\"1\"]').click()")
            c.wait_for("document.querySelectorAll('ul.rrows-person > li').length > 0", 10)
            missing = c.value("Array.from(document.querySelectorAll('ul.rrows-person > li.has-says'))"
                              ".filter(function (li) { return !li.querySelector('.rrow-says-btn'); }).length")
            shown = c.value("document.querySelectorAll('ul.rrows-person > li.has-says').length")
            self.assertGreater(shown, 0)
            self.assertEqual(missing, 0)
        finally:
            c.close()
            server.shutdown()


class FootnoteOpensItsRecordTests(unittest.TestCase):
    """Choosing "1" in a life story lands on the 1880 census row; the panel
    beside the list went on showing the 1850 census."""

    @unittest.skipUnless(idx.CHROME, 'Chrome is not installed')
    def test_the_panel_shows_the_record_the_number_points_at(self):
        from _cdp import Cdp
        from example_site import example_site
        out = example_site(site)[0]
        c = Cdp(idx.CHROME, 1440, 900, shared=True)
        title = "document.querySelector('[data-records] .says .says-title').textContent"
        try:
            c.open((out / 'persons' / 'p-de957bcda1.html').as_uri())
            c.wait_for("!!document.querySelector('[data-records] .says .says-title')", 20, 'the panel')
            self.assertIn('1850', c.value(title))
            c.value("document.querySelector('a[href=\"#fn-1\"]').click()")
            c.wait_for(f"{title}.indexOf('1880') === 0", 10, 'the record of footnote 1')
            self.assertTrue(c.value("document.getElementById('fn-1').classList.contains('is-chosen')"))
        finally:
            c.close()


class FootnoteInALongListTests(pr._Records):
    """A person with 130 records: a source number shows its own record beside
    the list whichever page the row is on, however often it is chosen."""

    CHOSEN = "((document.querySelector('ul.rrows-person > li.is-chosen') || {}).id || '')"
    SHOWN = "!document.querySelector('[data-records] .says').hidden"
    TITLE = "document.querySelector('[data-records] .says .says-title').textContent"

    def _long(self):
        self.seed()
        for i in range(130):
            sid = f's-m{i:09d}'
            self.source(sid, f'Fairview Herald notice {i}', source_type='newspaper', date=str(1700 + i))
            self.dated(f'c-m{i:09d}', sid, 'residence', str(1700 + i), f'{1700 + i}-01-01', f'{1700 + i}-12-31')
        self.build()
        return self.out / 'persons' / f'{pr.THOMAS}.html'

    def _strip(self, page, n):
        """The same page with record `n` saying nothing about the person."""
        text = page.read_text(encoding='utf-8')
        at = text.index(f'id="fn-{n}"')
        start = text.index('<template class="rrow-says">', at)
        end = text.index('</template>', start) + len('</template>')
        self.assertNotIn('id="fn-', text[at + 4:start], 'the facts are of another record')
        page.write_text(text[:start] + text[end:], encoding='utf-8')

    def _open(self, c, uri):
        c.open('about:blank')
        c.open(uri)
        c.wait_for("!!document.querySelector('[data-drawn] ul.rrows-person')", 20, 'the list')

    def _number(self, c, n):
        """Choose footnote `n` the way a reader does (a click, or Enter)."""
        c.value("(function () { var a = document.querySelector('a[href=\"#fn-%d\"]');"
                " if (!a) { a = document.createElement('a'); a.href = '#fn-%d'; a.textContent = '%d';"
                " document.querySelector('main').prepend(a); } a.focus(); a.click(); })()" % (n, n, n))

    def _shows(self, c, n):
        c.wait_for(f"{self.CHOSEN} === 'fn-{n}' && {self.SHOWN}", 10, f'record {n} beside the list')
        self.assertEqual(c.value(self.TITLE), c.value(
            f"document.querySelector('#fn-{n} .rrow-main > a').textContent"))

    @unittest.skipUnless(idx.CHROME, 'Chrome is not installed')
    def test_each_number_shows_its_own_record(self):
        from _cdp import Cdp
        page = self._long()
        self._strip(page, 60)
        self._strip(page, 61)
        c = Cdp(idx.CHROME, 1440, 900, shared=True)
        try:
            self._open(c, page.as_uri())
            first = c.value(self.CHOSEN)
            on_first = c.value("Array.from(document.querySelectorAll('ul.rrows-person > li.has-says')).map(l => l.id)")
            # A row on a later page: the list turns, then its record shows.
            self.assertIsNone(c.value("document.getElementById('fn-104')"))
            self._number(c, 104)
            self._shows(c, 104)
            # The same number again, after closing and after another row.
            c.value("document.querySelector('[data-says-close]').click()")
            self.assertFalse(c.value(self.SHOWN))
            self._number(c, 104)
            self._shows(c, 104)
            self._number(c, 104)
            self._shows(c, 104)
            c.value("document.querySelector('ul.rrows-person > li.has-says:not(.is-chosen) .rrow-says-btn').click()")
            self.assertNotEqual(c.value(self.CHOSEN), 'fn-104')
            self._number(c, 104)
            self._shows(c, 104)
            # A record that says nothing about him: nobody else's words stay.
            self._number(c, 60)
            c.wait_for("!!document.getElementById('fn-60')", 10, 'the page of record 60')
            c.wait_for(f"!({self.SHOWN})", 10, 'the panel put away')
            self.assertEqual(c.value(self.CHOSEN), '')

            # Back, between two rows of the page shown.
            self._open(c, page.as_uri())
            a, b = [int(i[3:]) for i in on_first if i != first][:2]
            self._number(c, a)
            self._shows(c, a)
            self._number(c, b)
            self._shows(c, b)
            c.value('history.back()')
            self._shows(c, a)

            # Straight to an address, on the first page, on a later one, and
            # to a record with nothing to show.
            self._open(c, page.as_uri() + f'#fn-{b}')
            self._shows(c, b)
            self._open(c, page.as_uri() + '#fn-104')
            self._shows(c, 104)
            self._open(c, page.as_uri() + '#fn-61')
            c.wait_for("!!document.getElementById('fn-61')", 10, 'the page of record 61')
            self.assertFalse(c.value(self.SHOWN))

            # The keyboard: Enter on the number.
            self._open(c, page.as_uri())
            c.value("(function () { var a = document.createElement('a'); a.href = '#fn-104'; a.textContent = '104';"
                    " document.querySelector('main').prepend(a); a.focus(); })()")
            for kind in ('keyDown', 'keyUp'):
                c.send('Input.dispatchKeyEvent', type=kind, key='Enter', code='Enter',
                       windowsVirtualKeyCode=13, **({'text': '\r'} if kind == 'keyDown' else {}))
            self._shows(c, 104)
        finally:
            c.close()


class AvatarFocusTests(lists._Lists):
    """A list row's round face shows the tagged face of a wide portrait."""

    def test_the_row_and_the_search_file_carry_the_face_position(self):
        self.many()
        pid = 'p-001aaaaaaa'
        with mock.patch.object(site._SiteBuilder, '_row_face_focus',
                               lambda s_, p: '12% 50%' if p == pid else ''),              mock.patch.object(site._SiteBuilder, '_row_face',
                               lambda s_, p, d: ('media/x.jpg', False)):
            self.build()
        page = self.text('surnames/ashbrook.html')
        self.assertIn('<img src="media/x.jpg" alt="" width="40" height="40" loading="lazy" style="object-position: 12% 50%">', page)
        self.assertEqual(page.count('object-position'), 1)
        first = next(p for p in self.data()['people'] if p['href'].endswith(pid + '.html'))
        self.assertEqual(first['fp'], '12% 50%')
        self.assertNotIn('fp', next(p for p in self.data()['people'] if not p['href'].endswith(pid + '.html')))

    def test_the_focus_is_worked_out_from_the_original_and_its_marked_faces(self):
        from PIL import Image
        self.many()
        self.build()
        picture = self.root / 'wide.jpg'
        Image.new('RGB', (1200, 400), 'white').save(picture)
        b = site._SiteBuilder.__new__(site._SiteBuilder)
        b.linked = False  # the family site: only it measures a focus
        b._row_focus_cache = {}
        b._row_face_origin = {'p-x': picture}
        b._profile_photo_file = lambda pid: picture
        face = (0.9, 0.4, 0.1, 0.3)
        b._face_boxes_of_file = lambda f: [face]
        self.assertEqual(b._row_face_focus('p-x'), site._crop_focus(3.0, 1.0, [face]))
        self.assertNotIn(b._row_face_focus('p-x'), ('', '50% 50%'))
        b._row_focus_cache = {}
        b._face_boxes_of_file = lambda f: []
        self.assertEqual(b._row_face_focus('p-x'), '')

    def test_the_browser_rows_use_it(self):
        js = (VENDOR / 'fha-index.js').read_text(encoding='utf-8')
        self.assertIn('img.style.objectPosition = p.focus', js)
        self.assertIn('focus: e.fp', js)


class EmptyListTests(idx._Indexes):
    """A list that matches nothing says so once and offers one button."""

    @unittest.skipUnless(idx.CHROME, 'Chrome is not installed')
    def test_one_message_and_one_clear_button_and_the_block_lines_up_with_the_bar(self):
        from _cdp import Cdp
        self.seed_couple()
        for i in range(30):
            sid = 's-' + base_id(i)
            self.source(sid, f'Register page {i:03d}', date=str(1850 + i))
            self.claim('c-' + base_id(i), sid, 'residence', str(1850 + i), [idx.THOMAS])
        self.build()
        c = Cdp(idx.CHROME, 1440, 900, shared=True)
        try:
            c.open((self.out / 'sources.html').as_uri() + '#q=zzzz')
            c.wait_for("document.querySelector('[data-index-empty]') && !document.querySelector('[data-index-empty]').hidden",
                       20, 'the empty block')
            self.assertEqual(c.value("document.querySelector('[data-index-count]').textContent.trim()"), '')
            self.assertEqual(c.value("Array.from(document.querySelectorAll('main button')).filter(b => b.textContent.trim() === 'Clear filters' && b.offsetParent !== null).length"), 1)
            self.assertEqual(c.value("(document.querySelector('main').textContent.match(/Nothing matches|No record matches/g) || []).length"), 1)
            # Lined up with the filter bar above it, not centred 46px off it.
            off = c.value("(function(){var r=document.querySelector('[data-index-empty]').getBoundingClientRect();"
                          "var b=document.querySelector('.fbar').getBoundingClientRect();"
                          "return Math.abs(r.left-b.left);})()")
            self.assertLess(off, 2)
        finally:
            c.close()


class LargeTextTests(unittest.TestCase):
    """A phone with its text at double size."""

    @unittest.skipUnless(idx.CHROME, 'Chrome is not installed')
    def test_every_word_is_on_the_screen_with_nothing_over_it(self):
        # On People "About the name" lay over every family name and its count,
        # and a long name made the page wider than the screen, as "Recently
        # added" did on the home page. There each period's years ran under the
        # next one's box.
        from _cdp import Cdp
        from example_site import example_site
        out, _ = example_site(site)
        covered = """[...document.querySelectorAll('%s')].filter(function (e) {
            e.scrollIntoView({block: 'center'});
            var words = document.createRange();
            words.selectNodeContents(e);
            var r = words.getBoundingClientRect();
            // Half a digit in from each end: a word may touch the line beside it.
            return [r.left + 4, r.right - 4].some(x => document.elementFromPoint(x, (r.top + r.bottom) / 2) !== e);
        }).map(e => e.textContent)"""
        c = Cdp(idx.CHROME, shared=True)
        try:
            c.phone(390)
            c.text_size(32)
            for page, words in (('people.html', '.sgroup-toggle .sgroup-name, .sgroup-n, .sgroup-page'), ('index.html', '.pb-label')):
                with self.subTest(page=page):
                    c.open((out / page).as_uri())
                    if page == 'people.html':
                        c.wait_for("!!document.querySelector('.sgroup-page')", 20, 'the list to come alive')
                        c.value("document.querySelector('.sgroup-toggle .sgroup-name').textContent = 'Featherstonehaugh'")
                    c.frames(6)
                    self.assertEqual(c.value(covered % words), [])
                    self.assertEqual(c.value('innerWidth'), 390, 'the page is wider than the screen')
        finally:
            c.close()

    @unittest.skipUnless(idx.CHROME, 'Chrome is not installed')
    def test_every_page_fits_the_smallest_phone(self):
        # A census's typed answers, the key to its marks, the bar over a list and
        # the last link of the footer each made the page wider than the phone, so
        # each line had to be read by pushing the page from side to side.
        from _cdp import Cdp
        from example_site import example_site
        out, _ = example_site(site)
        def text(page):
            return page.read_text(encoding='utf-8')
        # (404.html finds its styles from the web address it is shown at.)
        pages = [p for p in out.glob('*.html') if p.name != '404.html' and 'http-equiv="refresh"' not in text(p)]
        pages += [min(d.glob('*.html')) for d in out.iterdir() if d.name in ('places', 'events', 'families', 'stories')]
        pages += (out / 'persons').glob('*.html')
        typed = [p for p in (out / 'sources').glob('*.html') if '<dl class="answers"' in text(p) or 'mark-legend' in text(p)]
        self.assertTrue(typed)
        look = """(function () {
            var shown = q => [...document.querySelectorAll(q)].filter(e => e.offsetParent);
            var bar = document.querySelector('.fbar');
            return {
              'wider than the screen by': Math.max(innerWidth, document.documentElement.scrollWidth) - 320,
              'boxes too small to type in': shown('input[type=search], input[type=text]')
                .filter(e => e.getBoundingClientRect().width < 100).map(e => e.placeholder),
              // More lines than words: beside its count each date stood one letter to a line.
              'dates broken inside a word': shown('.rrow-date b').filter(function (e) {
                var r = document.createRange();
                r.selectNodeContents(e);
                return new Set([...r.getClientRects()].map(x => Math.round(x.top))).size > e.textContent.trim().split(/\\s+/).length;
              }).map(e => e.textContent),
              'the bar held over half the list': !!bar && getComputedStyle(bar).position === 'sticky'
                && bar.offsetHeight > innerHeight / 2};
        })()"""
        c = Cdp(idx.CHROME, shared=True)
        try:
            c.phone(320, 640)
            c.text_size(32)
            for page in sorted(pages + typed):
                with self.subTest(page=page.relative_to(out).as_posix()):
                    c.open(page.as_uri())
                    c.frames(3)
                    self.assertEqual({k: v for k, v in c.value(look).items() if v}, {})
        finally:
            c.close()


class SuggestionListTests(unittest.TestCase):
    """The names a search box offers while someone types in it."""

    @unittest.skipUnless(idx.CHROME, 'Chrome is not installed')
    def test_suggestions_open_right_under_their_box(self):
        # On "How are two people related?" they opened at the foot of the first
        # screen, where a phone never showed them; under the header's box they ran
        # across the whole page, the names far from the words being typed.
        from _cdp import Cdp
        from example_site import example_site
        out, _ = example_site(site)
        c = Cdp(idx.CHROME, 1200, 850, shared=True)
        try:
            for screen in ('computer', 'phone'):
                if screen == 'phone':
                    c.phone(390)
                for page, box in (('index.html', 'site-q'), ('people.html', 'site-q'), ('related.html', 'relate-a'), ('related.html', 'relate-b')):
                    with self.subTest(screen=screen, page=page, box=box):
                        c.open((out / page).as_uri())
                        c.value("""(function (e) {
                            e.scrollIntoView({block: 'center'});
                            e.focus();
                            e.value = 'har';
                            e.dispatchEvent(new Event('input', {bubbles: true}));
                        })(document.getElementById('%s'))""" % box)
                        below, off, wide = c.wait_for("""(function (e, l) {
                            l = l.filter(x => x.offsetParent && x.children.length)[0];
                            if (!l) return null;
                            var a = e.getBoundingClientRect(), b = l.getBoundingClientRect();
                            return [b.top - a.bottom, Math.max(b.left - a.left, a.right - b.right), b.width / a.width];
                        })(document.getElementById('%s'), [...document.querySelectorAll('.combo-list')])""" % box, 10, 'the suggestions')
                        self.assertTrue(0 <= below < 20, below)
                        self.assertLess(off, 20, 'the list starts or ends short of its box')
                        self.assertLess(wide, 2.1, 'the list is far wider than its box')
        finally:
            c.close()

    @unittest.skipUnless(idx.CHROME, 'Chrome is not installed')
    def test_the_box_never_runs_into_the_menu_at_any_width(self):
        # The longest menu: seven items and "More pages", on a page with the
        # archive's name in the masthead and on one without.
        from _cdp import Cdp
        from example_site import example_site
        out, _ = example_site(site)
        c = Cdp(idx.CHROME, shared=True)
        try:
            for page in ('people.html', 'index.html'):
                for width in (1440, 1024, 1023, 768, 390, 320):
                    with self.subTest(page=page, width=width):
                        c.send('Emulation.setDeviceMetricsOverride', width=width, height=800,
                               deviceScaleFactor=1, mobile=False)
                        c.open((out / page).as_uri())
                        got = c.value("""(function () {
                            var nav = document.querySelector('.site-nav'), name = document.querySelector('.home-link');
                            nav.innerHTML = ['Home', 'People', 'Places', 'Sources', 'Photos', 'Charts',
                              'Stories &amp; events', 'More pages'].map(w => '<a href="#">' + w + '</a>').join(' ');
                            if (name && %s) name.remove();
                            var box = document.querySelector('.site-search-box').getBoundingClientRect();
                            var links = [...nav.children].map(a => a.getBoundingClientRect());
                            return {height: box.height, page: document.documentElement.clientWidth, left: box.left, right: box.right,
                                    beside: links.every(l => l.right < box.left && l.top < box.bottom && l.bottom > box.top),
                                    above: links.every(l => l.top >= box.bottom),
                                    rows: new Set(links.map(l => l.top)).size,
                                    wide: document.documentElement.scrollWidth > innerWidth};
                        })()""" % ('true' if page == 'index.html' else 'false'))
                        self.assertGreaterEqual(got['height'], 44)
                        self.assertFalse(got['wide'], 'the page runs off the side')
                        if width >= 1024:
                            self.assertTrue(got['beside'], got)
                            self.assertEqual(got['rows'], 1, 'the menu wraps')
                        else:
                            self.assertTrue(got['above'], got)
                        if width <= 390:   # full width, but for the page's own margin
                            self.assertLessEqual(got['left'], 24)
                            self.assertGreaterEqual(got['right'], got['page'] - 24)
        finally:
            c.close()


class SearchWordsTests(unittest.TestCase):
    """P10 and P11, run in node over the real scripts."""

    @unittest.skipUnless(HAS_NODE, 'node is not installed')
    def test_suggestions_say_years_the_way_the_lists_do(self):
        script = r'''
const api = require(process.argv[1]);
const people = [
  { name: 'Ada Wren', years: '1902-1909' },
  { name: 'Bea Wren', years: '1902-1909', yx: '1902 to about 1909' },
  { name: 'Cy Wren', years: 'b. 1840' }];
console.log(JSON.stringify(people.map(p => api.detailOf(p, 'people'))));
'''
        r = subprocess.run(['node', '-e', script, str(VENDOR / 'fha-search.js')],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), '["1902 to 1909","1902 to about 1909","born 1840"]')

    def test_a_kind_with_no_results_is_not_offered(self):
        js = (VENDOR / 'fha-results.js').read_text(encoding='utf-8')
        self.assertRegex(js, r"p\.hidden = p\.classList\.contains\('is-empty'\)")


if __name__ == '__main__':
    unittest.main()
