"""
test_site_people_lists.py: the People list, a family name's page, People by
time, the search page, "How to read the dates" and "Where the records
differ" (the site-review unit "people-lists", V1 to V6 and Z3 to Z5).

What a relative sees: the People page opens with the biggest family name
already open and every name one tap from opening in place; every person in
every list has the same row (a round picture or a drawn stand-in, the name
as her page gives it, how she is related, her years); one People by time
page replaces four born pages; search results look like the lists; the date
marks are a small table; "records differ" is a soft box when nothing does.

What must stay true: the lists carry nobody and nothing that the pages do
not show (the shared copy is compared page by page), and no page asks the
reader a question or counts anyone left out.
"""

import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

from test_site import _Base as _PagesBase   # noqa: E402
import test_site_indexes as idx   # noqa: E402
import test_site_search as base   # noqa: E402

site = base.site
SEARCH_JS = base.SEARCH_JS
HAS_NODE = shutil.which('node') is not None
SURNAMES = ['Ashbrook', 'Birch', 'Calder', 'Dunmore', 'Ellery', 'Fenwick']


class _Lists(idx._Indexes):
    def many(self, per_name=(14, 3, 2, 1, 1, 1), start_year=1800):
        """Several family names of different sizes, each person born in a
        different year, so the biggest is Ashbrook and the order is known."""
        self.source('s-bbbbbbbbbb', 'Parish register', date='1850')
        n = 0
        for name, count in zip(SURNAMES, per_name):
            for k in range(count):
                n += 1
                pid = f'p-{n:03d}aaaaaaa'
                self.person(pid, f'{name[:3]}{k} {name}', sex='F' if k % 2 else 'M')
                self.birth(f'c-{n:03d}aaaaaaa', 's-bbbbbbbbbb', pid, str(start_year + n * 3))


class PeopleListTests(_Lists):
    def test_the_biggest_name_is_open_and_the_rest_are_closed_rows(self):
        self.many()
        self.build()
        page = self.text('people.html')
        self.assertRegex(page, r'<li class="sgroup is-open" id="name-ashbrook"')
        for closed in ('birch', 'calder', 'dunmore'):
            self.assertRegex(page, rf'<li class="sgroup" id="name-{closed}"')
        # The open name lists its people with the shared row, years and all.
        self.assertEqual(len(re.findall(r'<li class="prow"', page)), 12)
        self.assertIn('All 14 on the Ashbrook page', page)
        self.assertIn('class="prow-years"', page)

    def test_every_name_links_its_own_page_and_the_open_one_works_without_script(self):
        self.many()
        self.build()
        page = self.text('people.html')
        for slug in ('ashbrook', 'birch', 'calder', 'dunmore', 'ellery', 'fenwick'):
            self.assertIn(f'href="surnames/{slug}.html"', page)
            self.assertTrue((self.out / 'surnames' / f'{slug}.html').is_file())
        # Every person is on their family name's page, in the page itself.
        ashbrook = self.text('surnames/ashbrook.html')
        self.assertEqual(len(re.findall(r'<li class="prow"', ashbrook)), 14)

    def test_the_buttons_are_buttons_and_the_sort_menu_waits_for_a_search(self):
        self.many()
        self.build()
        page = self.text('people.html')
        for href in ('charts.html', 'people-by-time.html'):
            self.assertRegex(page, rf'<a class="ctl" href="{href}">')
        self.assertIn('data-people-sort hidden', page)
        self.assertNotIn('born/', page)

    def test_no_family_name_is_the_last_group(self):
        self.many()
        self.person('p-999aaaaaaa', 'Cher')
        self.conn.execute("UPDATE persons SET surname = NULL WHERE id = 'p-999aaaaaaa'")
        self.build()
        page = self.text('people.html')
        self.assertLess(page.index('id="name-fenwick"'), page.index('id="name-none"'))
        self.assertIn('No family name recorded', page)

    def test_the_search_file_carries_no_one_a_page_does_not_show(self):
        self.seed_family()
        self.build()
        data = self.data()
        listed = {p['href'] for p in data['people']}
        pages = {f'persons/{p.name}' for p in (self.out / 'persons').glob('*.html')}
        self.assertLessEqual(listed, pages)
        text = self.data_text()
        for hidden in ('Livesey', 'Unwin', 'Sequester', 'Walter'):
            self.assertNotIn(hidden, text)
        # The new per-person keys say nothing a row does not show.
        for p in data['people']:
            self.assertLessEqual(set(p), {'name', 'years', 'href', 't', 'm', 'born', 'line',
                                          'full', 'yx', 'f', 'x', 's', 'fp'})

    def test_a_row_without_a_portrait_gets_the_drawn_stand_in(self):
        self.many()
        self.build()
        data = self.data()
        self.assertIn('faces', data)
        self.assertTrue(all(f.startswith('assets/placeholders/') for f in data['faces']))
        for p in data['people']:
            self.assertIn('x', p)
            self.assertNotIn('f', p)

    def test_exact_years_ride_along_only_when_they_say_more(self):
        self.seed_family()
        self.build()
        edith = self.person_entry('Edith Louise Hartley')
        self.assertEqual(edith['years'], '1872-1950')
        self.assertNotIn('yx', edith)     # "1872 to 1950" is what the row shows anyway
        thomas = self.person_entry('Thomas Edward Hartley')
        self.assertEqual(thomas['born'], '1840')

    def test_with_search_off_every_name_still_opens_its_own_page(self):
        self.many()
        self.config('site:\n  search: false\n')
        self.build()
        page = self.text('people.html')
        self.assertNotIn('data/search-data.js', page)
        # The open name shows its first rows and links the rest on its own page.
        self.assertEqual(len(re.findall(r'<li class="prow"', page)), 12)
        self.assertIn('All 14 on the Ashbrook page', page)

    def test_the_page_stays_light_with_many_people(self):
        # 300 people across 30 names: the page is a list of names with one
        # name open, not a list of people.
        n = 0
        self.source('s-bbbbbbbbbb', 'Parish register', date='1850')
        for s in range(30):
            for k in range(10):
                n += 1
                pid = f'p-{n:03d}aaaaaaa'
                self.person(pid, f'Given{k} Surname{chr(97 + s % 26)}{s}')
                self.birth(f'c-{n:03d}aaaaaaa', 's-bbbbbbbbbb', pid, str(1800 + k))
        self.build()
        size = len(self.text('people.html').encode('utf-8'))
        self.assertLess(size, 40_000, f'people.html is {size} bytes')


class SurnamePageTests(_Lists):
    def test_the_facts_row_the_people_and_the_records(self):
        self.many()
        self.build()
        page = self.text('surnames/ashbrook.html')
        self.assertIn('14 people on this site carry this name', page)
        self.assertRegex(page, r'From \d{4} to \d{4}')
        self.assertIn('class="surname-facts"', page)
        self.assertIn('data-index="surname"', page)
        # More than a dozen people: the search box shows (script), the list
        # still lists everyone.
        self.assertIn('data-index-q', page)
        self.assertIn('Records that mention them', page)

    def test_a_small_name_has_no_filter_bar(self):
        self.many()
        self.build()
        page = self.text('surnames/birch.html')
        self.assertNotIn('data-index-q', page)
        self.assertNotIn('data-index-more', page)

    def test_no_page_counts_anyone_left_out(self):
        self.many()
        self.build()
        for p in (self.out / 'surnames').glob('*.html'):
            self.assertNotRegex(p.read_text(encoding='utf-8'), r'(?i)not shown|may be living|\d+ (more people|hidden)')


class ByTimeTests(_Lists):
    def test_one_page_lists_people_by_when_they_were_born(self):
        self.many()
        self.build()
        page = self.text('people-by-time.html')
        self.assertIn('data-index="time"', page)
        self.assertIn('data-filter="when"', page)
        self.assertIn('<script type="fha/lazy" data-src="data/search-data.js"></script>', page)

    def test_with_script_off_the_page_links_each_period_to_its_full_list(self):
        self.many()
        self.build()
        page = self.text('people-by-time.html')
        m = re.search(r'<noscript>\s*(<p>Choose a period.*?)</noscript>', page, re.S)
        self.assertIsNotNone(m, 'no no-script list of the periods')
        self.assertRegex(m.group(1), r'<a href="born/\d{4}\.html">')

    def test_an_old_born_page_forwards_and_still_lists_everyone(self):
        self.many()
        self.build()
        files = sorted((self.out / 'born').glob('*.html'))
        self.assertTrue(files)
        text = files[0].read_text(encoding='utf-8')
        self.assertIn('people-by-time.html#when=', text)
        self.assertIn('<li class="prow"', text)

    def test_the_born_pages_without_search_do_not_forward(self):
        self.many()
        self.config('site:\n  search: false\n')
        self.build()
        files = sorted((self.out / 'born').glob('*.html'))
        self.assertTrue(files)
        self.assertNotIn('location.replace', files[0].read_text(encoding='utf-8'))

    def test_a_withheld_person_is_in_no_period(self):
        self.seed_family()
        self.build()
        everything = ' '.join(p.read_text(encoding='utf-8')
                              for p in list(self.out.glob('people-by-time.html')) +
                              list((self.out / 'born').glob('*.html')))
        for hidden in ('Livesey', 'Unwin', 'Sequester', 'Walter'):
            self.assertNotIn(hidden, everything)

    def test_page_counts_include_the_by_time_page(self):
        self.many()
        preview = self.build(dry_run=True)['pages']
        real = self.build()['pages']
        self.assertEqual(preview, real)
        self.assertEqual(real, len(list(self.out.rglob('*.html'))))


class SearchPageTests(_Lists):
    def test_the_page_has_kind_pills_rows_and_no_ask(self):
        self.many()
        self.place('l-aaaaaaaaaa', 'Elm Creek')
        self.build()
        page = self.text('search.html')
        self.assertIn('data-filter="kind"', page)
        self.assertIn('class="prows search-rows"', page)
        self.assertIn('data-kind-icons', page)
        self.assertIn('<noscript>', page)
        self.assertNotRegex(page, r'(?i)if you know|let us know|tell us')
        self.assertIn('<script src="vendor/fha-results.js"></script>', page)

    @unittest.skipUnless(HAS_NODE, 'node is not installed')
    def test_matched_words_are_cut_into_bold_pieces(self):
        script = ('const S = require(process.argv[1]);'
                  'process.stdout.write(JSON.stringify(S.matchSegments("Thomas Edward Hartley", "edw", null)));')
        r = subprocess.run(['node', '-e', script, str(SEARCH_JS)], capture_output=True,
                           text=True, encoding='utf-8')
        self.assertEqual(r.returncode, 0, r.stderr)
        import json
        segs = json.loads(r.stdout)
        self.assertEqual(''.join(s['text'] for s in segs), 'Thomas Edward Hartley')
        self.assertEqual([s['text'] for s in segs if s['hit']], ['Edward'])


class DatesAndDifferTests(_Lists):
    def test_the_date_marks_are_a_table_of_the_words_their_meaning_and_the_code(self):
        self.many()
        self.build()
        page = self.text('dates.html')
        self.assertIn('<table class="date-marks">', page)
        self.assertEqual(len(re.findall(r'<tr><th scope="row">', page)), 7)
        for head in ('What you see', 'What it means', 'As written in the files'):
            self.assertIn(head, page)

    def test_records_differ_is_a_soft_box_when_nothing_differs(self):
        self.many()
        self.build()
        page = self.text('records-differ.html')
        self.assertIn('soft-box', page)
        self.assertNotRegex(page, r'(?i)if you know|let us know')


class PortraitRowTests(_PagesBase):
    def test_a_portrait_shows_in_the_row_and_in_the_search_file(self):
        (self.archive_root / 'fha.yaml').write_text('roots:\n  photos: photos\n', encoding='utf-8')
        photo = self.archive_root / 'photos' / '1890' / 'ida.jpg'
        photo.parent.mkdir(parents=True, exist_ok=True)
        photo.write_bytes(b'not-a-real-image-but-exists')
        self._seed_person('p-agg57k0gwy', 'Ida Mae Castle', surname='Castle', sex='F',
                          frontmatter_extra='profile_photo: ida.jpg')
        self._seed_person('p-bbbbbbbbbb', 'Zed Castle', surname='Castle', sex='M')
        self._run(linked=True)
        page = self._read('surnames/castle.html')
        rows = re.findall(r'<li class="prow".*?</li>', page, re.S)
        ida = next(r for r in rows if 'Ida Mae Castle' in r)
        zed = next(r for r in rows if 'Zed Castle' in r)
        self.assertNotIn('is-drawn', ida)
        self.assertIn('is-drawn', zed)


CSS = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')


def _print_rules() -> str:
    from test_site_print import _print_block
    return _print_block(CSS)


class RoundTwoTests(_Lists):
    """What the independent audit found (people-lists-audit.md S1 to S8)."""

    def test_s1_on_a_phone_a_person_rows_years_sit_under_the_name(self):
        # Years beside the name leave it a third of the row: three lines each.
        m = re.search(r'@media \(max-width: 40rem\) \{[^@]*?\.prow-years\s*\{[^}]*grid-column:\s*2', CSS)
        self.assertIsNotNone(m, 'no phone rule puts .prow-years under the name')
        self.assertRegex(CSS, r'@media \(max-width: 40rem\) \{[^@]*?(?<![-\w])\.prow\s*\{[^}]*grid-template-columns')

    def test_s2_paper_has_whole_faces_no_buttons_and_a_selected_period_you_can_see(self):
        rules = _print_rules()
        self.assertRegex(rules, r'\.sgroup-rest[^{]*\{[^}]*display:\s*none')
        self.assertRegex(rules, r'\.sgroup-page[^{]*\{[^}]*display:\s*none')
        # The sheet's photo cap is `main img:not(.person-portrait)` with
        # !important on height: a round face must outrank it or it prints as
        # a half oval (the delta audit saw exactly that).
        self.assertRegex(rules, r'main \.prow-face img[^{]*\{[^}]*width:\s*100% !important')
        self.assertRegex(rules, r'main \.prow-face img[^{]*\{[^}]*height:\s*100% !important')
        self.assertRegex(rules, r'main \.prow-face img[^{]*\{[^}]*max-height:\s*none !important')
        # Every other round face on a main page keeps its box on paper too:
        # the who chart's and the suggestion list's (search and map picker).
        self.assertRegex(rules, r'main \.prow-face img, main \.who-face img')
        self.assertRegex(rules, r'main img\.combo-face\s*\{[^}]*height:\s*1\.75rem !important')
        self.assertRegex(rules, r'\[aria-pressed="true"\][^{]*\{[^}]*(border|font-weight)')

    def test_s2_the_script_puts_every_row_on_paper(self):
        js = (ROOT / 'tools' / 'templates' / 'vendor' / 'fha-index.js').read_text(encoding='utf-8')
        self.assertIn("'beforeprint'", js)
        self.assertIn("'afterprint'", js)

    def test_s3_records_differ_row_names_no_birthplace(self):
        self.seed_family()
        self.conn.execute("UPDATE claims SET place_text = 'Brookfield' WHERE id = 'c-hhhhhhhhhh'")
        self.birth('c-zzzzzzzzzz', 's-cccccccccc', idx.THOMAS, '1840')
        self.conn.execute("UPDATE claims SET place_text = 'Norwood' WHERE id = 'c-zzzzzzzzzz'")
        self.build()
        page = self.text('records-differ.html')
        if 'differ-block' in page:
            row = page.split('<ul class="prows">', 1)[1].split('</ul>', 1)[0]
            self.assertNotIn('born in', row)

    def test_s4_a_range_birth_is_not_joined_to_the_death_with_another_to(self):
        self.many()
        self.person('p-900aaaaaaa', 'Charles Ashbrook', sex='M')
        self.birth('c-900aaaaaaa', 's-bbbbbbbbbb', 'p-900aaaaaaa', '1880/1882')
        self.claim('c-901aaaaaaa', 's-bbbbbbbbbb', 'death', '1915', ['p-900aaaaaaa'])
        self.build()
        entry = self.person_entry('Charles Ashbrook')
        text = entry.get('yx', '')
        self.assertNotIn('to 1882 to', text)
        self.assertIn('born 1880 to 1882', text)
        self.assertIn('died 1915', text)
        self.assertNotIn('to 1882 to', self.text('surnames/ashbrook.html'))

    def test_s4_a_one_of_birth_is_worded(self):
        self.assertEqual(site._humanize_edtf('[1772..1774]'), 'between 1772 and 1774')

    def test_s5_the_late_lists_hold_their_place_while_the_data_loads(self):
        self.assertRegex(CSS, r'\[data-index="(?:search|time)"\][^{]*:empty[^{]*\{[^}]*min-height')

    def test_s6_the_dates_table_leads_with_the_words_the_lists_print(self):
        self.many()
        self.build()
        page = self.text('dates.html')
        for words in ('about 1891', '1891 (unconfirmed)', '1930s', 'before 1920', 'after 1920',
                      'between 1772 and 1774'):
            self.assertIn(words, page)
        heads = re.findall(r'<th scope="col">([^<]*)</th>', page)
        self.assertEqual(heads, ['What you see', 'What it means', 'As written in the files'])

    def test_s7_the_places_a_name_is_found_say_people_and_the_head_spans_the_row(self):
        self.many()
        self.place('l-aaaaaaaaaa', 'Elm Creek')
        for n in (1, 2):
            self.conn.execute("UPDATE claims SET place_id = 'l-aaaaaaaaaa' WHERE id = ?", (f'c-{n:03d}aaaaaaa',))
        self.build()
        self.assertRegex(self.text('surnames/ashbrook.html'), r'Elm Creek</a> \(2 people\)')
        self.assertRegex(CSS, r'\.sgroup-head\s*\{[^}]*max-width:\s*none')


class SurnameRecordsOrderTests(_Lists):
    def test_records_that_mention_them_run_oldest_first_undated_last(self):
        # The final audit read the dates on the Hartley page as "June 1880,
        # about 1940, 14 August 1850, ..." in no order a reader could see.
        self.many(per_name=(3, 1, 1, 1, 1, 1))
        a, b, c = 'p-001aaaaaaa', 'p-002aaaaaaa', 'p-003aaaaaaa'
        self.source('s-1900aaaaaa', 'Zeta census', date='1900')
        self.source('s-1850aaaaaa', 'Omega census', date='1850-08-14')
        self.source('s-0000aaaaaa', 'Alpha letter')
        self.source('s-1880aaaaaa', 'Beta census', date='1880-06')
        self.claim('c-1900aaaaaa', 's-1900aaaaaa', 'residence', '1900', [a, b, c])
        self.claim('c-1850aaaaaa', 's-1850aaaaaa', 'residence', '1850-08-14', [a])
        self.claim('c-0000aaaaaa', 's-0000aaaaaa', 'residence', None, [a, b])
        self.claim('c-1880aaaaaa', 's-1880aaaaaa', 'residence', '1880-06', [b])
        self.build()
        page = self.text('surnames/ashbrook.html')
        titles = [t for t in re.findall(r'>(\w+ (?:census|letter))<', page)]
        self.assertEqual(titles, ['Omega census', 'Beta census', 'Zeta census', 'Alpha letter'])
        # "Most of the family first" can still put the census naming all
        # three near the top (after the register that names them too).
        row = page.split('Zeta census', 1)[0].rsplit('<li', 1)[1]
        self.assertIn('data-s-rank="1"', row)
        self.assertIn("{'value': 'old', 'label': 'Oldest first'",
                      (Path(site.__file__).parent / 'templates' / 'surname.html').read_text(encoding='utf-8')
                      .split("dropdown('sort'", 1)[1][:80].replace('[', ''))


CHROME = Path('C:/Program Files/Google/Chrome/Application/chrome.exe')


@unittest.skipUnless(CHROME.exists(), 'Chrome is not installed')
class PeopleOnPaperTests(unittest.TestCase):
    """The final audit printed the People list and got a first sheet with
    only the title and the A to Z strip, and only one family name's people."""

    @classmethod
    def setUpClass(cls):
        from example_site import example_site
        cls.out, _ = example_site(site)

    def test_the_list_starts_on_the_first_sheet(self):
        import pypdf
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp) / 'people.pdf'
            subprocess.run([str(CHROME), '--headless=new', '--disable-gpu', '--allow-file-access-from-files',
                            '--no-pdf-header-footer', f'--print-to-pdf={pdf}',
                            (self.out / 'people.html').as_uri()], capture_output=True, timeout=120)
            first = pypdf.PdfReader(pdf).pages[0].extract_text()
        self.assertIn('Avery', first)
        self.assertIn('Bradford', first)

    def test_with_script_off_paper_still_names_everyone(self):
        # Delta audit: with script off the closed family names printed as
        # bare headings with a count.
        import json as _json
        import pypdf
        import tempfile
        data = (self.out / 'data' / 'search-data.js').read_text(encoding='utf-8')
        people = _json.loads(data[data.index('{'):data.rindex('}') + 1])['people']
        # Headless Chrome will not print with script switched off, so the
        # page is printed with its scripts taken out.
        page = (self.out / 'people.html').read_text(encoding='utf-8')
        with tempfile.TemporaryDirectory() as tmp:
            bare = self.out / 'people-no-script.html'
            bare.write_text(re.sub(r'<script\b[^>]*>.*?</script>', '', page, flags=re.S), encoding='utf-8')
            pdf = Path(tmp) / 'people.pdf'
            try:
                subprocess.run([str(CHROME), '--headless=new', '--disable-gpu', '--allow-file-access-from-files',
                                '--no-pdf-header-footer', f'--print-to-pdf={pdf}', bare.as_uri()],
                               capture_output=True, timeout=120)
            finally:
                bare.unlink()
            text = ' '.join(' '.join(p.extract_text().split()) for p in pypdf.PdfReader(pdf).pages)
        self.assertEqual(len(people), 42)

        def named(name):
            # A married woman prints as "Margaret A. (Cole) Hartley".
            words = name.split()
            return name in text or bool(re.search(
                r'\s+'.join(map(re.escape, words[:-1])) + r'\s+\(' + re.escape(words[-1]) + r'\)', text))
        self.assertEqual([e['name'] for e in people if not named(e['name'])], [])

    def test_the_screen_never_shows_the_paper_lines(self):
        # Without script they are print-only; with it the script takes them
        # out, so paper gets the full rows once.
        page = (self.out / 'people.html').read_text(encoding='utf-8')
        self.assertIn('<ul class="sgroup-paper print-only">', page)
        from test_site_event_story_family_fixes import measure
        r = measure(self.out, 'people.html', 'return {late: !w.FHA_LAZY_LOADED,'
                    ' left: d.querySelectorAll(".sgroup-paper").length};', wait=4000, budget=9000)
        self.assertEqual(r, {'late': False, 'left': 0})

    def test_paper_gets_every_family_name_open_with_all_its_people(self):
        from test_site_event_story_family_fixes import measure
        script = ('var before = d.querySelectorAll(".sgroup.is-open").length;'
                  'w.dispatchEvent(new Event("beforeprint"));'
                  'var gs = d.querySelectorAll(".sgroup");'
                  'var shut = [].filter.call(gs, function (g) { return !g.classList.contains("is-open"); }).length;'
                  'var rows = d.querySelectorAll(".sgroup-body .prow").length;'
                  'var hidden = [].filter.call(d.querySelectorAll(".sgroup-body"), function (b) { return b.hidden; }).length;'
                  'w.dispatchEvent(new Event("afterprint"));'
                  'var after = [].filter.call(gs, function (g) { return g.classList.contains("is-open"); }).length;'
                  'return {shut: shut, rows: rows, hidden: hidden, after: after, before: before,'
                  ' total: [].reduce.call(gs, function (n, g) { return n + (+g.getAttribute("data-count")); }, 0)};')
        # The list's script loads once the page is idle (within two seconds).
        r = measure(self.out, 'people.html', 'if (!w.FHA_LAZY_LOADED) return {late: true};' + script,
                    wait=4000, budget=9000)
        self.assertNotIn('late', r)
        self.assertEqual(r['shut'], 0, r)
        self.assertEqual(r['hidden'], 0, r)
        self.assertEqual(r['rows'], r['total'], r)
        # The screen gets its one open name back.
        self.assertEqual(r['after'], r['before'], r)


if __name__ == '__main__':
    unittest.main()
