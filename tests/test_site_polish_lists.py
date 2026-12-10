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
from test_site_indexes import base_id   # noqa: E402

site = lists.site
home_site = home_tests.site    # the home tests build with their own copy of the module
VENDOR = ROOT / 'tools' / 'templates' / 'vendor'
HAS_NODE = shutil.which('node') is not None


class ScriptsWaitTests(lists._Lists):
    """S8: the page's words come first; the name list loads after them."""

    def test_people_and_people_by_time_defer_both_scripts_in_order(self):
        self.many()
        self.build()
        for rel in ('people.html', 'people-by-time.html'):
            page = self.text(rel)
            data = '<script src="data/search-data.js" defer></script>'
            index = '<script src="vendor/fha-index.js" defer></script>'
            self.assertIn(data, page, rel)
            self.assertIn(index, page, rel)
            self.assertLess(page.index(data), page.index(index), rel)
            self.assertNotRegex(page, r'<script src="[^"]*(search-data|fha-index)\.js"></script>')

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
        self.assertRegex(page, r'<a href="\.\./sources\.html#q=Wren">[^<]*10 more[^<]*</a>')
        self.assertNotRegex(page, r'<p class="note">and \d+ more\.</p>')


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

    def test_a_link_goes_from_the_cards_to_every_family_name(self):
        self.seed(extra_names=7)
        self._run()
        page = self.home()
        section = re.search(r'<section class="home-section" aria-labelledby="family-lines">.*?</section>',
                            page, re.S).group(0)
        self.assertRegex(section, r'<a href="people\.html">All 8 family names</a>')
        self.assertLess(section.index('</ul>'), section.index('All 8 family names'))

    def test_no_link_when_the_cards_already_are_every_name(self):
        self.seed(extra_names=1)
        self._run()
        self.assertNotIn('family names</a>', self.home())

    def test_the_cards_fill_the_row(self):
        css = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')
        self.assertRegex(css, r'ul\.pcards\.home-lines\s*\{[^}]*repeat\(auto-fit')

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
