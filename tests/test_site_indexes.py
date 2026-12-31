"""
test_site_indexes.py: the index pages of the family site (TOOLING 12,
"Indexes"): People, Places, Sources and Events, the boxes that pick a person
or a place, and the search box's suggestions.

What a relative sees: a People page that lists nobody until she types a name
or opens a family name ("Hartley, 12 people"), a Places page laid out from
country down to street with how many people and records belong to each, a
Sources page showing the first 50 records with filters, a sort and "Show 50
more", and an Events page. On an archive of 2,000 people and 10,000 records
every one of them opens at once, because no page carries the whole list.

What must never show on the shared copy: a living, unknown, restricted or
by-request person by name, by count or by link, in a page or in a list file
a picker reads.

The pages are built from a synthetic .cache/index.sqlite the way
tests/test_site_search.py does. The browser half (vendor/fha-index.js,
vendor/fha-search.js) is run in node where node is installed. The timing
tests at the end build a generated archive of 2,000 people and 10,000
sources (tests/make_large_archive.py) and take a few minutes.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import test_site_search as base   # noqa: E402  (its fixture helpers)
from _cdp import dump_dom         # noqa: E402  (one Chrome for the whole run)

site = base.site
INDEX_JS = ROOT / 'tools' / 'templates' / 'vendor' / 'fha-index.js'
SEARCH_JS = base.SEARCH_JS
HAS_NODE = shutil.which('node') is not None
# The page's list scripts have all drawn their first view.
LISTS_DRAWN = ("Array.prototype.every.call(document.querySelectorAll('[data-index]'),"
               " function (r) { return r.hasAttribute('data-drawn'); })")
CHROME = next((c for c in (shutil.which('chrome'), shutil.which('google-chrome'),
                           shutil.which('chromium'),
                           r'C:\Program Files\Google\Chrome\Application\chrome.exe')
               if c and Path(c).is_file()), None)

THOMAS, MARGARET, EDITH, LIVE, UNK, SECRET = (
    base.THOMAS, base.MARGARET, base.EDITH, base.LIVE, base.UNK, base.SECRET)
CHILD = 'p-kkkkkkkkkk'       # Thomas and Margaret's daughter, deceased
GRANDSON = 'p-mmmmmmmmmm'    # living, Edith's son: never named
FAIRVIEW = 'l-aaaaaaaaaa'
ELM_ST = 'l-cccccccccc'      # a house within Fairview
PRIVATE_ST = 'l-dddddddddd'  # a house within Fairview, restricted
KANSAS_TOWN = 'l-eeeeeeeeee'  # registered by hierarchy text only


def _node(script: str, payload: dict) -> object:
    """Run `script` in node with fha-search.js and fha-index.js loaded as
    `S` and `I` and the payload as `input`; return what it prints as JSON."""
    prelude = ('const S = require(process.argv[1]); const I = require(process.argv[2]);'
               'const input = JSON.parse(require("fs").readFileSync(0, "utf8"));')
    r = subprocess.run(['node', '-e', prelude + script, str(SEARCH_JS), str(INDEX_JS)],
                       input=json.dumps(payload), capture_output=True, text=True,
                       encoding='utf-8')
    if r.returncode != 0:
        raise AssertionError(r.stderr)
    return json.loads(r.stdout)


def _text(markup: str) -> str:
    """The words of a piece of markup, spaces closed up."""
    return ' '.join(re.sub(r'<[^>]+>', ' ', markup).split())


class _PlaceTree(HTMLParser):
    """The Places list's tree read back: `items` holds, in the page's
    order, a dict per level ({'names', 'links' (the names that are links),
    'line', 'open', 'items'}) and one per place row ({'name', 'text',
    'attrs'}). `places` gives every place's own attributes, by name,
    whether it is a row or a level."""

    def __init__(self, page: str):
        super().__init__()
        self.items: list[dict] = []
        self.places: dict[str, dict] = {}
        self._stack = [self.items]
        self._level = self._row = self._link = None
        self._in = ''
        m = re.search(r'<div class="place-tree.*?</div>', page, re.S)
        self.feed(m.group(0) if m else '')

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        cls = a.get('class') or ''
        if tag == 'details':
            self._level = {'names': [], 'links': [], 'line': '', 'open': 'open' in a, 'items': []}
            self._stack[-1].append(self._level)
            self._stack.append(self._level['items'])
        elif tag == 'li' and cls == 'prow':
            self._row = {'name': '', 'text': '', 'attrs': a}
            self._stack[-1].append(self._row)
        elif tag == 'span' and cls in ('plevel-name', 'plevel-n'):
            self._in = cls
        elif tag == 'a':
            self._link = a

    def handle_endtag(self, tag):
        if tag == 'details':
            self._stack.pop()
        elif tag == 'li':
            self._row = None
        elif tag == 'summary':
            self._in, self._level = '', None
        elif tag == 'a':
            self._link = None

    def handle_data(self, data):
        words = ' '.join(data.split())
        if not words:
            return
        if self._row is not None:
            if self._link:
                self._row['name'] = words
                self.places[words] = self._row['attrs']
            self._row['text'] = f"{self._row['text']} {words}".strip()
        elif self._level is not None and self._in == 'plevel-n':
            self._level['line'] = words
        elif self._level is not None and self._in == 'plevel-name' and words != '›':
            self._level['names'].append(words)
            if self._link:
                self._level['links'].append(words)
                self.places[words] = self._link


def _outline(items: list[dict]) -> list:
    """A tree's shape: a row is its name, a level [its names, its items]."""
    return [i['name'] if 'name' in i else [' › '.join(i['names']), _outline(i['items'])]
            for i in items]


def _flat_names(page: str) -> list[str]:
    """The places in the flat list a search or a sort draws, in its order."""
    m = re.search(r'<ul class="prows place-rows" data-index-list[^>]*>(.*?)</ul>', page, re.S)
    return [_text(n) for n in re.findall(
        r'<li class="prow"[^>]*>.*?<a href="places/[^"]+">(.*?)</a>', m.group(1) if m else '', re.S)]


class _Indexes(base._Base):
    def build(self, **kw):
        # These drive the Places filter bar, which a list of a dozen or fewer
        # leaves out (test_site_polish_places.py), so ask for it at any length.
        with unittest.mock.patch.object(site, '_LIST_BAR_FROM', 0):
            return super().build(**kw)

    def text(self, rel: str) -> str:
        return (self.out / rel).read_text(encoding='utf-8')

    def sources_data(self) -> dict:
        return base._js_data(self.text('data/sources-data.js'), 'FHA_SOURCES')

    def relate(self, cid, sid, parent, child):
        """An accepted parent claim and the two edges `fha index` derives."""
        self.claim(cid, sid, 'relationship', None, [child, parent],
                   roles={child: 'child', parent: 'parent'})
        self.conn.execute('INSERT INTO relationships(person_id, rel, other_id, claim_id) '
                          'VALUES (?,?,?,?)', (child, 'parent', parent, cid))
        self.conn.execute('INSERT INTO relationships(person_id, rel, other_id, claim_id) '
                          'VALUES (?,?,?,?)', (parent, 'child', child, cid))

    def seed_family(self):
        """Thomas Hartley and Margaret Cole (married), their daughter Edith
        Hartley who married a Bradford, Edith's living son, a living man, an
        unknown-status woman and a restricted man, with places: Fairview
        (USA > Kansas > Breton County by its hierarchy), a house within it,
        a private house within it, and a town registered by hierarchy only."""
        self.config(f'root_person: {THOMAS}\n')
        self.seed_couple()
        self.person(EDITH, 'Edith Louise Hartley',
                    extra='married_name: Edith Bradford\n')
        self.person(GRANDSON, 'Walter Bradford', living='true', sex='M')
        self.person(LIVE, 'Walter Livesey', living='true', sex='M')
        self.person(UNK, 'Ursula Unwin', living='unknown')
        self.person(SECRET, 'Rupert Sequester', sex='M', extra='restricted: true\n')
        self.source('s-cccccccccc', 'Hartley family Bible', date='1880')
        self.relate('c-dddddddddd', 's-cccccccccc', THOMAS, EDITH)
        self.relate('c-eeeeeeeeee', 's-cccccccccc', MARGARET, EDITH)
        self.birth('c-ffffffffff', 's-cccccccccc', EDITH, '1872')
        self.claim('c-gggggggggg', 's-cccccccccc', 'death', '1950', [EDITH])
        self.birth('c-hhhhhhhhhh', 's-cccccccccc', THOMAS, '1840')
        self.conn.execute('INSERT INTO places(id, name, hierarchy, within) VALUES (?,?,?,?)',
                          (FAIRVIEW, 'Fairview', 'Fairview, Breton County, Kansas, USA', None))
        self.conn.execute('INSERT INTO places(id, name, hierarchy, within) VALUES (?,?,?,?)',
                          (ELM_ST, '12 Elm Street', '', FAIRVIEW))
        self.conn.execute('INSERT INTO places(id, name, hierarchy, within) VALUES (?,?,?,?)',
                          (KANSAS_TOWN, 'Millbrook', 'Millbrook, Ash County, Kansas, USA', None))
        # Residence claims: Thomas at Fairview, Edith at the house, the
        # living man at Millbrook, so Millbrook has nobody to show.
        self.source('s-dddddddddd', '1880 census, Fairview', source_type='census', date='1880')
        self.claim('c-jjjjjjjjjj', 's-dddddddddd', 'residence', '1880', [THOMAS])
        self.claim('c-kkkkkkkkkk', 's-dddddddddd', 'residence', '1880', [EDITH])
        self.conn.execute("UPDATE claims SET place_id = ? WHERE id = 'c-jjjjjjjjjj'", (FAIRVIEW,))
        self.conn.execute("UPDATE claims SET place_id = ? WHERE id = 'c-kkkkkkkkkk'", (ELM_ST,))
        self.source('s-eeeeeeeeee', 'Livesey household, Millbrook', source_type='census', date='1990')
        self.claim('c-mmmmmmmmmm', 's-eeeeeeeeee', 'residence', '1990', [LIVE])
        self.conn.execute("UPDATE claims SET place_id = ? WHERE id = 'c-mmmmmmmmmm'", (KANSAS_TOWN,))
        self.source('s-ffffffffff', 'Bradford birth register', date='1975')
        self.birth('c-nnnnnnnnnn', 's-ffffffffff', GRANDSON, '1975')
        self.relate('c-pppppppppp', 's-ffffffffff', EDITH, GRANDSON)


class PeopleIndexTests(_Indexes):
    def test_nobody_is_listed_until_she_searches_or_opens_a_surname(self):
        self.seed_family()
        self.build()
        page = self.text('people.html')
        # Family names with their counts, each linking its surname page.
        self.assertIn('<a class="sgroup-name" href="surnames/hartley.html">Hartley</a>', page)
        self.assertRegex(page, r'surnames/hartley\.html">Hartley</a><span class="sgroup-n">2 people</span>')
        self.assertRegex(page, r'surnames/cole\.html">Cole</a><span class="sgroup-n">1 person</span>')
        # The A to Z row links only the letters that have a family name.
        self.assertIn('<a href="#letter-h">H</a>', page)
        self.assertIn('<span>Z</span>', page)
        # The largest name is open to start, with its people as rows (so a
        # reader with no script still reaches them); the smaller names stay
        # closed and list nobody until opened (script) or on their own page.
        self.assertIn('id="name-hartley" data-slug="hartley" data-count="2"', page)
        self.assertRegex(page, r'<li class="sgroup is-open" id="name-hartley"')
        self.assertIn(f'persons/{EDITH}.html', page)
        self.assertNotIn(f'persons/{MARGARET}.html', page)
        # The box, sort and results are there for the script, hidden without it.
        self.assertIn('data-index-tools data-reserve data-wake', page)
        self.assertIn('placeholder="Search 3 people by name"', page)
        self.assertIn('<script type="fha/lazy" data-src="data/search-data.js"></script>', page)
        self.assertIn('<script type="fha/lazy" data-src="vendor/fha-index.js"></script>', page)

    def test_living_people_are_left_out_quietly_and_never_counted(self):
        self.seed_family()
        self.build()
        page = self.text('people.html')
        self.assertNotIn('Living people are not listed', page)   # applied quietly (P12)
        for hidden in ('Livesey', 'Unwin', 'Sequester', 'Walter'):
            self.assertNotIn(hidden, page)
        # Bradford is carried by the living grandson and, as a married name, by
        # Edith, who is listed under Hartley by the name her page gives her:
        # there is no Bradford family name to open, and no letter B link.
        self.assertNotIn('surnames/bradford', page)
        self.assertNotIn('Walter Bradford', page)
        self.assertIn('<span>B</span>', page)
        self.assertNotRegex(page, r'\b\d+ (other|hidden|living)\b|\band \d+ more\b')

    def test_linked_preview_lists_everyone_and_drops_the_living_line(self):
        self.seed_family()
        self.build(linked=True)
        page = self.text('people.html')
        self.assertNotIn('Living people are not listed', page)
        self.assertIn('surnames/livesey.html', page)

    def test_each_person_carries_a_line_that_tells_two_of_a_name_apart(self):
        self.seed_family()
        self.build()
        edith = self.person_entry('Edith Louise Hartley')
        # Where she was born, never how she is related to the home person.
        self.assertNotIn('daughter', edith.get('line', ''))
        self.assertEqual(edith['full'], 'Edith Louise (Hartley) Bradford')
        self.assertEqual(edith['born'], '1872')
        self.assertNotRegex(self.data_text(), "Hartley['’]s")

    def test_a_private_married_name_is_never_written_into_the_full_name(self):
        self.seed_family()
        self.conn.execute('DELETE FROM persons WHERE id = ?', (EDITH,))
        self.person(EDITH, 'Edith Louise Hartley',
                    extra='married_name:\n  value: Edith Quayle\n  restricted: true\n')
        self.build()
        edith = self.person_entry('Edith Louise Hartley')
        self.assertNotIn('full', edith)
        self.assertNotIn('Quayle', self.data_text())

    def test_with_search_and_surname_pages_off_everyone_is_listed_plainly(self):
        self.seed_family()
        self.config(f'root_person: {THOMAS}\nsite:\n  search: false\n  surname_pages: false\n')
        self.build()
        page = self.text('people.html')
        self.assertIn(f'persons/{EDITH}.html', page)
        self.assertNotIn('Livesey', page)
        self.assertNotIn('data/search-data.js', page)


class SurnamePageTests(_Indexes):
    def test_rows_show_the_married_name_no_relationship_and_load_fifty_at_a_time(self):
        self.seed_family()
        self.build()
        page = self.text('surnames/hartley.html')
        self.assertIn('Edith Louise (Hartley) Bradford</a>', page)
        self.assertNotIn('Thomas Edward Hartley’s daughter', page)
        # Birth order: Thomas (1840) before Edith (1872), each with the years
        # as exact as known.
        self.assertLess(page.index('Thomas Edward Hartley</a>'),
                        page.index('Edith Louise (Hartley) Bradford</a>'))
        self.assertIn('<span class="prow-years">1872 to 1950</span>', page)
        self.assertIn('<span class="prow-years">born 1840</span>', page)
        self.assertIn('data-index="surname"', page)
        # Two people need no "Show 50 more" button.
        self.assertNotIn('data-index-more', page)
        self.assertIn('<script src="../vendor/fha-index.js"></script>', page)
        self.assertIn('<a href="../people.html">All family names</a>', page)
        self.assertNotIn('Walter', page)


class SourcesIndexTests(_Indexes):
    def seed_many(self, n=120):
        self.seed_couple()
        for i in range(n):
            sid = 's-' + base_id(i)
            self.source(sid, f'Register page {i:03d}', source_type='census' if i % 2 else 'newspaper',
                        date=str(1850 + i % 60))
            self.claim('c-' + base_id(i), sid, 'residence', str(1850 + i % 60), [THOMAS])

    def test_the_page_holds_the_first_fifty_oldest_first_under_decade_headings(self):
        self.seed_many()
        self.build()
        page = self.text('sources.html')
        rows = re.findall(r'<li class="rrow">', page)
        self.assertEqual(len(rows), 50)
        self.assertIn('Showing 1 to 50 of 122 records', page)
        self.assertRegex(page, r'<span class="index-group-name">1850s</span>'
                               r'<span class="index-group-count">\d+</span>')
        years = re.findall(r'<span class="rrow-date"><b>(\d{4})</b>', page)
        self.assertEqual(len(years), 50)
        self.assertEqual(years, sorted(years))
        # The filter bar: kind pills with counts, the decade and order
        # drop-downs, the person and place pickers, the page size, the pager.
        self.assertIn('data-filter="type"', page)
        self.assertRegex(page, r'data-value="Census"[^>]*aria-pressed="false">Census '
                               r'<span class="pill-n" data-count>60</span></button>')
        self.assertIn('<option value="1880">1880s</option>', page)
        self.assertIn('<option value="new">Newest first</option>', page)
        self.assertIn('data-picker="person"', page)
        self.assertIn('data-switch="size" data-default="50"', page)
        self.assertIn('data-index-pager hidden', page)
        self.assertIn('data-page-size="50"', page)

    def test_the_list_file_holds_every_record_with_its_type_decade_and_people(self):
        self.seed_family()
        self.build()
        data = self.sources_data()['sources']
        by_title = {s['title']: s for s in data}
        bible = by_title['Hartley family Bible']
        self.assertEqual((bible['type'], bible['d'], bible['year']), ('Vital record', 1880, '1880'))
        people = [p['name'] for p in self.data()['people']]
        self.assertEqual(sorted(people[i] for i in bible['p']),
                         ['Edith Louise Hartley', 'Margaret Cole', 'Thomas Edward Hartley'])
        census = by_title['1880 census, Fairview']
        places = [p['name'] for p in self.data()['places']]
        self.assertIn('Fairview', [places[i] for i in census['l']])


class SourcesPrivacyTests(_Indexes):
    def test_no_withheld_person_or_record_reaches_the_page_or_the_list_file(self):
        self.seed_family()
        self.build()
        text = self.text('sources.html') + self.text('data/sources-data.js')
        for hidden in ('Livesey', 'Unwin', 'Sequester', 'Walter', LIVE, UNK, SECRET, GRANDSON):
            self.assertNotIn(hidden, text)
        # The living man's census and the grandson's birth register name only
        # living people, so they have no page and no line.
        self.assertNotIn('Livesey household', text)
        self.assertNotIn('Bradford birth register', text)
        # No record points at a person missing from the people list.
        people = self.data()['people']
        for s in self.sources_data()['sources']:
            for i in s.get('p', ()):
                self.assertLess(i, len(people))

    def test_without_search_the_list_file_carries_no_positions(self):
        self.seed_family()
        self.config(f'root_person: {THOMAS}\nsite:\n  search: false\n')
        self.build()
        for s in self.sources_data()['sources']:
            self.assertNotIn('p', s)
            self.assertNotIn('l', s)
        self.assertNotIn('data-picker', self.text('sources.html'))


class PlacesIndexTests(_Indexes):
    def test_places_form_a_tree_by_hierarchy_and_within_with_counts(self):
        self.seed_family()
        self.conn.execute('INSERT INTO places(id, name, hierarchy, within) VALUES (?,?,?,?)',
                          (PRIVATE_ST, '9 Hidden Lane', '', FAIRVIEW))
        self.conn.execute("INSERT INTO places(id, name, hierarchy, within, restricted) "
                          "VALUES ('l-ffffffffff', 'Sealed Farm', 'Sealed Farm, Ash County, Kansas, USA', NULL, 'true')")
        self.build()
        page = self.text('places.html')
        # Every place with a page is in one tree, whichever way it was hung
        # (hierarchy or `within:`), so each level is there once.
        tree = _PlaceTree(page)
        self.assertEqual(_outline(tree.items), [['USA › Kansas', [
            ['Ash County', ['Millbrook']],
            ['Breton County › Fairview', ['12 Elm Street']]]]])
        self.assertIn(f'<a href="places/{FAIRVIEW}.html"', page)
        # Fairview counts Thomas and Edith (the house is within it).
        self.assertEqual(tree.places['Fairview']['data-years'], '2 people · 1 record')
        self.assertTrue(tree.items[0]['items'][1]['items'][0]['text'].endswith('1 person · 1 record'))
        # A private house is no node; nor is a restricted farm.
        self.assertNotIn('9 Hidden Lane', page)
        self.assertNotIn(PRIVATE_ST, page)
        self.assertNotIn('l-ffffffffff', page)
        self.assertNotIn('Sealed Farm', page)

    def test_a_place_where_only_the_living_were_counts_nobody(self):
        self.seed_family()
        self.build()
        page = self.text('places.html')
        self.assertNotIn('Livesey', page)
        # Millbrook's only resident is living: it and its county count nobody.
        tree = _PlaceTree(page)
        self.assertEqual(tree.places['Millbrook']['data-s-people'], '0')
        ash = next(i for i in tree.items[0]['items'] if i['names'] == ['Ash County'])
        self.assertEqual(ash['line'], '1 place')


class ReviewFixTests(_Indexes):
    """Findings from the review of the first version of the indexes."""

    def test_a_restricted_birthplace_is_never_written_into_a_list(self):
        # A deceased woman born at a private address (registered and
        # restricted, or written out in words) has no relationship to the
        # home person, so her line would be "born in ...".
        self.seed_family()
        self.conn.execute("INSERT INTO places(id, name, hierarchy, within, restricted) "
                          "VALUES (?, '9 Hidden Lane', '', ?, 'true')", (PRIVATE_ST, FAIRVIEW))
        self.person('p-nnnnnnnnnn', 'Ida Wren')
        self.person('p-pppppppppp', 'Opal Wren')
        self.source('s-gggggggggg', 'Wren family Bible', date='1890')
        self.birth('c-qqqqqqqqqq', 's-gggggggggg', 'p-nnnnnnnnnn', '1890')
        self.birth('c-rrrrrrrrrr', 's-gggggggggg', 'p-pppppppppp', '1892')
        self.conn.execute("UPDATE claims SET place_id = ? WHERE id = 'c-qqqqqqqqqq'", (PRIVATE_ST,))
        # Written out in full: the words name that one registered place.
        self.conn.execute("UPDATE claims SET place_text = "
                          "'9 Hidden Lane, Fairview, Breton County, Kansas, USA' "
                          "WHERE id = 'c-rrrrrrrrrr'")
        self.build()
        for rel in ('data/search-data.js', 'surnames/wren.html', 'people.html', 'places.html'):
            with self.subTest(rel):
                self.assertNotIn('Hidden Lane', self.text(rel))
        self.assertIn('Ida Wren', self.text('data/search-data.js'))

    def test_a_place_hung_by_within_and_one_by_hierarchy_share_one_heading(self):
        self.config(f'root_person: {THOMAS}\n')
        self.seed_couple()
        for lid, name, hierarchy, within in (
                ('l-ffffffffff', 'USA', '', None),
                ('l-gggggggggg', 'Kansas', '', 'l-ffffffffff'),
                (FAIRVIEW, 'Fairview', 'Fairview, Kansas, USA', None)):
            self.conn.execute('INSERT INTO places(id, name, hierarchy, within) VALUES (?,?,?,?)',
                              (lid, name, hierarchy, within))
        # A state inside a country, with nothing recorded at it, is not
        # an address: the owner marks it so (SPEC 15).
        self.conn.execute("UPDATE places SET restricted = 'false' WHERE id = 'l-gggggggggg'")
        self.claim('c-ssssssssss', 's-aaaaaaaaaa', 'residence', '1880', [THOMAS])
        self.conn.execute("UPDATE claims SET place_id = ? WHERE id = 'c-ssssssssss'", (FAIRVIEW,))
        self.build()
        page = self.text('places.html')
        # Kansas (hung by `within:`) and Fairview's Kansas (written in its
        # hierarchy) are one level, and so is the USA over both.
        tree = _PlaceTree(page)
        self.assertEqual(_outline(tree.items), [['USA › Kansas', ['Fairview']]])
        self.assertEqual(tree.items[0]['links'], ['USA', 'Kansas'])

    def test_the_places_count_counts_places_not_headings(self):
        self.seed_family()
        self.build()
        page = self.text('places.html')
        self.assertEqual(len(_PlaceTree(page).places), 3)    # Fairview, the house, Millbrook
        self.assertRegex(page, r'<span class="fbar-count" data-index-count[^>]*>3 places</span>')

    def test_without_surname_pages_everyone_is_listed_even_with_the_box(self):
        self.seed_family()
        self.config(f'root_person: {THOMAS}\nsite:\n  surname_pages: false\n')
        self.build()
        page = self.text('people.html')
        self.assertIn(f'persons/{EDITH}.html', page)
        self.assertNotIn('Type a name in the box above', page)
        self.assertNotIn('Livesey', page)

    def test_a_person_with_no_family_name_is_listed_under_its_own_heading(self):
        self.seed_family()
        self.person('p-qqqqqqqqqq', 'Cher')
        self.conn.execute("UPDATE persons SET surname = NULL WHERE id = 'p-qqqqqqqqqq'")
        self.build()
        page = self.text('people.html')
        # A last group of its own, after every family name, open with no script.
        self.assertIn('id="name-none"', page)
        self.assertIn('No family name recorded</span>', page)
        self.assertIn('<a href="persons/p-qqqqqqqqqq.html">Cher</a>', page)
        self.assertLess(page.index('name-sequester' if 'name-sequester' in page else 'name-hartley'),
                        page.index('id="name-none"'))
        # Everyone else is on a surname page, so only Cher is under it.
        section = page.split('id="name-none"', 1)[1]
        self.assertEqual(section.count('persons/'), 1)

    def test_an_empty_site_says_so_once(self):
        self.build()
        page = self.text('sources.html')
        self.assertIn('No sources are published yet.', page)
        self.assertNotIn('data-index-count', page)


class CodexFixTests(_Indexes):
    """Findings from the automated review of the first version."""

    def test_a_hidden_control_stays_hidden_whatever_its_own_display(self):
        # "Show 50 more" is a .btn (display: inline-flex); the scripts hide
        # it with the hidden attribute, which only works if [hidden] wins.
        css = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')
        self.assertRegex(css, r'(?m)^\[hidden\] \{ display: none !important; \}')

    @unittest.skipUnless(HAS_NODE, 'node is not installed')
    def test_a_chosen_sort_still_orders_the_matches_of_a_search(self):
        script = ('const rows = [{title: "census a", y: 1850}, {title: "census b", y: 1900},'
                  ' {title: "letter", y: 1950}];'
                  'const cfg = {filters: {}, sortDefault: "old",'
                  ' sorts: {old: (a, b) => a.y - b.y, "new": (a, b) => b.y - a.y},'
                  ' query: (list, q) => list.filter(r => r.title.indexOf(q) === 0)};'
                  'process.stdout.write(JSON.stringify(['
                  ' I.select(rows, {q: "census", sort: "new"}, cfg).map(r => r.y),'
                  ' I.select(rows, {q: "census"}, cfg).map(r => r.y)]));')
        newest, best = _node(script, {})
        self.assertEqual(newest, [1900, 1850])
        self.assertEqual(best, [1850, 1900], 'with no sort chosen, best match order stays')

    @unittest.skipUnless(HAS_NODE, 'node is not installed')
    def test_enter_after_new_words_never_opens_the_old_suggestion(self):
        # She highlights "Ann", types "b" and presses Enter before the list
        # redraws: the suggestion for the new words opens, not Ann.
        script = r"""
        function node(tag) {
          return {tag, children: [], attrs: {}, handlers: {}, hidden: false, id: '',
            className: '', textContent: '', parentNode: null,
            setAttribute(k, v) { this.attrs[k] = String(v); },
            removeAttribute(k) { delete this.attrs[k]; },
            appendChild(c) { this.children.push(c); c.parentNode = this; return c; },
            removeChild(c) { this.children.splice(this.children.indexOf(c), 1); },
            get firstChild() { return this.children[0] || null; },
            insertBefore(c) { this.children.push(c); c.parentNode = this; },
            addEventListener(t, fn) { (this.handlers[t] = this.handlers[t] || []).push(fn); },
            fire(t, ev) { (this.handlers[t] || []).forEach(fn => fn(ev || {preventDefault() {}, key: ''})); }};
        }
        global.window = {};
        global.document = {createElement: node, createTextNode: t => ({t}),
          addEventListener() {}, querySelectorAll: () => [], head: node('head')};
        delete require.cache[require.resolve(process.argv[1])];
        require(process.argv[1]);
        const form = node('form');
        const box = node('input');
        form.appendChild(box);
        box.value = 'a';
        let chosen = null;
        window.FhaSearch.combobox(box, {
          options: q => q === 'a' ? [{text: 'Ann'}, {text: 'Abe'}] : [{text: 'Bob'}],
          choose: opt => { chosen = opt.text; }
        });
        const key = k => ({key: k, preventDefault() {}});
        box.fire('keydown', key('ArrowDown'));
        box.value = 'b';
        box.fire('input');
        box.fire('keydown', key('Enter'));
        process.stdout.write(JSON.stringify(chosen));
        process.exit(0);
        """
        self.assertEqual(_node(script, {}), 'Bob')

    @unittest.skipUnless(CHROME, 'Chrome is not installed')
    def test_most_people_puts_the_busier_country_first(self):
        self.config(f'root_person: {THOMAS}\n')
        self.seed_couple()
        for lid, name, hierarchy in (('l-ffffffffff', 'Ottawa', 'Ottawa, Canada'),
                                     (FAIRVIEW, 'Fairview', 'Fairview, USA')):
            self.conn.execute('INSERT INTO places(id, name, hierarchy) VALUES (?,?,?)',
                              (lid, name, hierarchy))
        for cid, pid, lid in (('c-ssssssssss', THOMAS, FAIRVIEW), ('c-tttttttttt', MARGARET, FAIRVIEW),
                              ('c-vvvvvvvvvv', THOMAS, 'l-ffffffffff')):
            self.claim(cid, 's-aaaaaaaaaa', 'residence', '1880', [pid])
            self.conn.execute('UPDATE claims SET place_id = ? WHERE id = ?', (lid, cid))
        self.build()
        # The busier country opens the tree too; the flat lists are A to Z,
        # then by people, and stand in the tree's place.
        self.assertEqual(_outline(_PlaceTree(self.text('places.html')).items),
                         [['USA', ['Fairview']], ['Canada', ['Ottawa']]])
        self.conn.execute("UPDATE claims SET place_id = 'l-ffffffffff' WHERE id = 'c-tttttttttt'")
        self.build()
        self.assertEqual(_flat_names(self.chrome_dom('places.html#sort=name')), ['Fairview', 'Ottawa'])
        self.assertEqual(_flat_names(self.chrome_dom('places.html#sort=people')), ['Ottawa', 'Fairview'])

    def chrome_dom(self, rel: str) -> str:
        url = (self.out / rel.split('#')[0]).as_uri() + ('#' + rel.split('#')[1] if '#' in rel else '')
        # Real time, read once every list on the page has drawn its first view
        # (the script's own `data-drawn` mark), not after a set stretch of page time.
        return dump_dom(CHROME, url, timeout=60, until=LISTS_DRAWN)


class PathNotNameTests(_Indexes):
    """A private place is matched by its id or its whole path, never by a
    name a public place may share (owner rule)."""

    def farmhouse(self):
        # A private farmhouse that happens to be called Fairview.
        self.conn.execute("INSERT INTO places(id, name, hierarchy, within, restricted) "
                          "VALUES ('l-hhhhhhhhhh', 'Fairview', 'Fairview, Ash County, Kansas, USA', "
                          "NULL, 'true')")

    def test_a_public_town_keeps_its_places_when_a_private_one_shares_its_name(self):
        self.seed_family()
        self.farmhouse()
        self.conn.execute("INSERT INTO places(id, name, hierarchy, within) VALUES "
                          "('l-jjjjjjjjjj', 'Oak Street', 'Oak Street, Fairview, Breton County, Kansas, USA', NULL)")
        self.claim('c-wwwwwwwwww', 's-dddddddddd', 'residence', '1880', [MARGARET])
        self.conn.execute("UPDATE claims SET place_id = 'l-jjjjjjjjjj' WHERE id = 'c-wwwwwwwwww'")
        self.build()
        page = self.text('places.html')
        # Oak Street's row says it is in Fairview, the public town, and
        # Fairview is listed once (the private farmhouse is no row).
        tree = _PlaceTree(page)
        self.assertIn('Fairview', tree.places['Oak Street']['data-line'])
        self.assertEqual(len(re.findall(r'<a [^>]*>Fairview</a>', re.search(
            r'<div class="place-tree.*?</div>', page, re.S).group(0))), 1)
        self.assertNotIn('l-hhhhhhhhhh', page)

    def test_a_birthplace_sharing_a_private_name_or_held_back_only_by_the_address_rule_shows(self):
        self.seed_family()
        self.farmhouse()
        self.person('p-nnnnnnnnnn', 'Ida Wren')
        self.person('p-pppppppppp', 'Opal Wren')
        self.source('s-gggggggggg', 'Wren family Bible', date='1890')
        self.birth('c-qqqqqqqqqq', 's-gggggggggg', 'p-nnnnnnnnnn', '1890')
        self.birth('c-rrrrrrrrrr', 's-gggggggggg', 'p-pppppppppp', '1892')
        # Fairview, Kansas: the public town's name, which the farmhouse shares.
        self.conn.execute("UPDATE claims SET place_text = 'Fairview, Kansas' WHERE id = 'c-qqqqqqqqqq'")
        # Millbrook, made an address inside Fairview with nothing linked
        # recorded at it, has no page (the address rule), but its name
        # written in a claim is no private address.
        self.conn.execute('UPDATE places SET within = ? WHERE id = ?', (FAIRVIEW, KANSAS_TOWN))
        self.conn.execute("UPDATE claims SET place_text = 'Millbrook, Kansas' WHERE id = 'c-rrrrrrrrrr'")
        self.build()
        lines = {p['name']: p.get('line') for p in self.data()['people']}
        self.assertEqual(lines['Ida Wren'], 'born in Fairview, Kansas')
        self.assertEqual(lines['Opal Wren'], 'born in Millbrook, Kansas')


class NavAndCountTests(_Indexes):
    def test_every_page_menu_points_at_the_indexes(self):
        self.seed_family()
        self.build()
        for rel in ('index.html', f'persons/{EDITH}.html', 'people.html'):
            page = self.text(rel)
            prefix = '..' if '/' in rel else '.'
            with self.subTest(rel):
                self.assertIn(f'<a href="{prefix}/people.html"', page)
                self.assertIn(f'<a href="{prefix}/places.html"', page)
                self.assertIn(f'<a href="{prefix}/sources.html"', page)
                self.assertNotIn('/events.html', page, 'events live on Stories & events')
                self.assertNotIn('Surnames</a>', page)
        self.assertIn('href="./people.html" aria-current="page"', self.text('people.html'))
        self.assertFalse((self.out / 'events.html').exists())

    def test_no_page_loads_a_list_file_on_opening_except_the_pages_that_need_it(self):
        # The header box loads the lists the first time it is used, so a
        # person page downloads none of them.
        self.seed_family()
        self.build()
        page = self.text(f'persons/{EDITH}.html')
        self.assertNotIn('data/search-data.js', page)
        self.assertNotIn('data/sources-data.js', page)
        self.assertIn('<script src="../vendor/fha-search.js" defer></script>', page)
        self.assertIn('data-root=".."', page)

    def test_page_counts_match_and_rebuild_is_identical(self):
        self.seed_family()
        preview = self.build(dry_run=True)['pages']
        real = self.build()['pages']
        self.assertEqual(preview, real)
        self.assertEqual(real, len(list(self.out.rglob('*.html'))))
        names = ('people.html', 'places.html', 'sources.html', 'data/sources-data.js',
                 'data/search-data.js')
        before = {n: (self.out / n).read_bytes() for n in names}
        self.build()
        self.assertEqual(before, {n: (self.out / n).read_bytes() for n in names})


def base_id(i: int) -> str:
    """A valid 10-character id body from a number (test fixtures only)."""
    alphabet = '0123456789abcdefghjkmnpqrstvwxyz'
    out = ''
    for _ in range(10):
        out = alphabet[i % 32] + out
        i //= 32
    return 'y' + out[1:]


@unittest.skipUnless(HAS_NODE, 'node is not installed')
class BrowserHalfTests(_Indexes):
    """vendor/fha-index.js run in node over a real build's list files."""

    def payload(self):
        return {'names': self.data(), 'sources': self.sources_data()}

    def test_the_script_parses(self):
        r = subprocess.run(['node', '--check', str(INDEX_JS)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_the_address_keeps_every_choice_and_reads_back_the_same(self):
        out = _node('process.stdout.write(JSON.stringify(['
                    'I.parseHash("#type=Vital%20record&decade=1880&person=p-aaaaaaaaaa"),'
                    'I.hashOf({type: "Vital record", decade: "1880", q: ""}),'
                    'I.parseHash("#letter-h")]));', {})
        self.assertEqual(out[0], {'type': 'Vital record', 'decade': '1880', 'person': 'p-aaaaaaaaaa'})
        self.assertEqual(out[1], 'decade=1880&type=Vital%20record')
        self.assertEqual(out[2], {})

    def test_records_filter_by_person_place_type_and_decade_and_sort(self):
        self.seed_family()
        self.build()
        script = ('const cfg = I.sourceConfig(input.names);'
                  'const rows = input.sources.sources;'
                  'const t = s => I.select(rows, s, cfg).map(r => r.title);'
                  'process.stdout.write(JSON.stringify({'
                  ' edith: t({person: "' + EDITH + '"}),'
                  ' fair: t({place: "' + FAIRVIEW + '"}),'
                  ' census: t({type: "Census"}),'
                  ' d1880: t({decade: "1880"}),'
                  ' newest: t({sort: "new"}),'
                  ' word: t({q: "bible"})}));')
        out = _node(script, self.payload())
        self.assertEqual(out['edith'], ['1880 census, Fairview', 'Hartley family Bible'])
        self.assertEqual(out['fair'], ['1880 census, Fairview'])
        self.assertEqual(out['census'], ['1880 census, Fairview'])
        self.assertEqual(sorted(out['d1880']), ['1880 census, Fairview', 'Hartley family Bible'])
        self.assertEqual(out['newest'][:2], ['1880 census, Fairview', 'Hartley family Bible'])
        self.assertEqual(set(out['newest'][-2:]),     # undated last
                         {'Breton County marriages', 'Margaret Cole birth register'})
        self.assertEqual(out['word'], ['Hartley family Bible'])

    def test_the_picker_suggests_names_with_years_and_a_line_and_finds_spellings(self):
        self.seed_family()
        self.build()
        script = ('const n = input.names;'
                  'process.stdout.write(JSON.stringify({'
                  ' edith: I.pickerOptions(n, n.people, "people", "edyth hart"),'
                  ' none: I.pickerOptions(n, n.people, "people", "walter"),'
                  ' one: I.pickerOptions(n, n.people, "people", "e"),'
                  ' place: I.pickerOptions(n, n.places, "places", "fairv")}));')
        out = _node(script, self.payload())
        self.assertEqual([o['text'] for o in out['edith']], ['Edith Louise Hartley'])
        self.assertTrue(out['edith'][0]['detail'].startswith('1872 to 1950'), out['edith'][0])
        self.assertNotIn('daughter', out['edith'][0]['detail'])
        self.assertEqual(out['edith'][0]['value'], EDITH)
        self.assertEqual(out['none'], [], 'a living person can never be picked')
        self.assertEqual(out['one'], [], 'one letter suggests nothing')
        self.assertEqual([o['value'] for o in out['place']], [FAIRVIEW])

    def test_the_header_box_suggests_each_kind_under_its_heading(self):
        self.seed_family()
        self.build()
        script = ('const data = S.collect({FHA_SEARCH: input.names, FHA_SOURCES: input.sources});'
                  'process.stdout.write(JSON.stringify(S.suggestions(data, "hartley")));')
        out = _node(script, self.payload())
        groups = [o['group'] for o in out if o['group']]
        self.assertEqual(groups, ['People', 'Records'])
        self.assertEqual({o['text'] for o in out if o['kind'] == 'people'},
                         {'Edith Louise Hartley', 'Thomas Edward Hartley', 'Margaret Cole'})
        self.assertTrue(all(o['href'] for o in out))

    def test_searching_a_larger_place_shows_the_places_inside_it(self):
        # Each row's search words carry the places above it (plan W1), so
        # typing "Breton" finds Fairview and the house inside it, and not
        # Millbrook in Ash County.
        self.seed_family()
        self.build()
        page = self.text('places.html')
        words = {n: a['data-text'].lower() for n, a in _PlaceTree(page).places.items()}
        self.assertEqual(sorted(n for n, w in words.items() if 'breton' in w),
                         ['12 Elm Street', 'Fairview'])
        self.assertNotIn('breton', words['Millbrook'])

    def test_a_broken_address_is_read_as_far_as_it_makes_sense(self):
        out = _node('process.stdout.write(JSON.stringify(['
                    'I.parseHash("#q=50%"), I.parseHash("#q=50%&type=Census")]));', {})
        self.assertEqual(out, [{}, {'type': 'Census'}])

    def test_the_header_box_does_not_load_a_list_the_page_already_has(self):
        script = (
            'const added = [];'
            'global.window = {FHA_SEARCH: {people: []}};'
            'global.document = {head: {appendChild: t => added.push(t.src)},'
            ' createElement: () => ({}), addEventListener() {}, readyState: "loading"};'
            'delete require.cache[require.resolve(process.argv[1])];'
            'require(process.argv[1]);'
            'let done = 0;'
            'window.FhaSearch.load(".", ["search-data.js", "sources-data.js"], () => { done++; });'
            'process.stdout.write(JSON.stringify({added, done}));')
        out = _node(script, {})
        self.assertEqual(out['added'], ['./data/sources-data.js'])

    def test_the_count_line_says_how_many_are_shown_of_how_many(self):
        out = _node('process.stdout.write(JSON.stringify(['
                    'I.countText(50, 9812, ["record", "records"]),'
                    'I.countText(3, 3, ["record", "records"]),'
                    'I.countText(1, 1, ["person", "people"])]));', {})
        self.assertEqual(out, ['Showing 50 of 9,812 records', '3 records', '1 person'])
        self.assertEqual(site._index_count_text(50, 9812, ('record', 'records')), out[0])


# The size of data/search-data.js on the generated 2,000-person,
# 10,000-source archive before the records moved to their own file: the
# list every visitor's search box downloads may not grow past it.
SEARCH_DATA_BYTES_BEFORE = 1_248_640


@unittest.skipUnless(os.environ.get('FHA_SCALE_TESTS') == '1',
                     'scale test, run only on request: set FHA_SCALE_TESTS=1 and run '
                     'tests/test_site_indexes.py::ScaleTests')
class ScaleTests(unittest.TestCase):
    """The owner's archive is about 2,000 people and 10,000 records. Build a
    made-up one that size (tests/make_large_archive.py), index it, and build
    the site with the person and source pages left out (the indexes do not
    read them, and they are most of the build's time), then check that
    every index page is small enough to open at once and that the browser
    half answers as fast as she types. Building it takes a few minutes, so
    it runs only when asked for."""

    @classmethod
    def setUpClass(cls):
        import make_large_archive
        from index import build_index
        from _lib import load_fha_yaml
        cls._tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls._tmp.name) / 'archive'
        cls.summary = make_large_archive.make_archive(cls.root, people=2000, sources=10000)
        started = time.monotonic()
        build_index(cls.root, load_fha_yaml(cls.root))
        cls.index_seconds = time.monotonic() - started
        cls.out = cls.root / 'generated' / 'site'
        with unittest.mock.patch.object(site._SiteBuilder, 'build_person_page', lambda self, pid: None), \
                unittest.mock.patch.object(site._SiteBuilder, 'build_source_page', lambda self, sid: None):
            started = time.monotonic()
            cls.result = site.run_site(cls.root, cls.out)
            cls.site_seconds = time.monotonic() - started

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def size(self, rel):
        return (self.out / rel).stat().st_size

    def test_every_index_page_is_small_whatever_the_archive_holds(self):
        for rel, limit in (('people.html', 150_000), ('places.html', 150_000),
                           ('sources.html', 150_000)):
            with self.subTest(rel):
                self.assertLess(self.size(rel), limit)
        sources = (self.out / 'sources.html').read_text(encoding='utf-8')
        self.assertEqual(sources.count('<li class="rrow">'), 50)
        self.assertRegex(sources, r'Showing 1 to 50 of [0-9],[0-9]{3} records')

    def test_the_search_list_is_smaller_than_before_and_no_page_loads_it_on_opening(self):
        self.assertLess(self.size('data/search-data.js'), SEARCH_DATA_BYTES_BEFORE)
        place = next((self.out / 'places').glob('*.html')).read_text(encoding='utf-8')
        self.assertNotIn('data/search-data.js', place)
        self.assertNotIn('data/sources-data.js', place)

    def test_nobody_living_or_restricted_reaches_an_index_or_a_list_file(self):
        hidden = set(self.summary['living']) | set(self.summary['restricted'])
        text = ''.join((self.out / rel).read_text(encoding='utf-8') for rel in (
            'people.html', 'places.html', 'sources.html', 'data/search-data.js',
            'data/sources-data.js'))
        found = set(re.findall(r'p-z[0-9a-z]{9}', text))
        self.assertTrue(found, 'expected people in the lists')
        self.assertFalse(found & hidden)

    @unittest.skipUnless(HAS_NODE, 'node is not installed')
    def test_the_picker_and_the_filters_answer_as_fast_as_she_types(self):
        script = (
            'const fs = require("fs"); const vm = require("vm");'
            'const box = {};'
            'vm.runInNewContext(fs.readFileSync(input.names, "utf8"), {window: box});'
            'vm.runInNewContext(fs.readFileSync(input.sources, "utf8"), {window: box});'
            'const names = box.FHA_SEARCH, rows = box.FHA_SOURCES.sources;'
            'const cfg = I.sourceConfig(names);'
            'const time = fn => { const t = process.hrtime.bigint(); const r = fn();'
            '  return [Number(process.hrtime.bigint() - t) / 1e6, r]; };'
            'const typed = ["m", "ma", "mab", "mabe", "mabel", "mabel a", "ed", "edi", "edith"];'
            'const picks = typed.map(q => time(() => I.pickerOptions(names, names.people, "people", q).length));'
            'const pid = I.idOf(names.people[0].href);'
            'const filters = [{}, {type: "Census"}, {decade: "1880"}, {person: pid},'
            '  {sort: "new"}, {sort: "type"}, {sort: "pub"}, {q: "census"}, {type: "Census", decade: "1880", sort: "new"}]'
            '  .map(s => time(() => I.select(rows, s, cfg).length));'
            'const header = typed.map(q => time(() => S.suggestions(S.collect(box), q).length));'
            'process.stdout.write(JSON.stringify({picks, filters, header, rows: rows.length,'
            '  people: names.people.length}));')
        out = _node(script, {'names': str(self.out / 'data' / 'search-data.js'),
                             'sources': str(self.out / 'data' / 'sources-data.js')})
        self.assertGreater(out['rows'], 7500)   # the rest name only living or private people
        self.assertGreater(out['people'], 1500)
        # A keystroke is about 100 ms apart; each answer must come well inside it.
        for label in ('picks', 'header'):
            for ms, found in out[label]:
                with self.subTest(label, ms=ms):
                    self.assertLess(ms, 60)
        for ms, found in out['filters']:
            with self.subTest('filters', ms=ms):
                self.assertLess(ms, 150)
        self.assertTrue(any(found for _ms, found in out['picks']))

    def test_the_build_itself_reports_no_trouble(self):
        warnings = [m for m in self.result['messages'] if m.startswith('WARNING')
                    and 'photo catalog' not in m]
        self.assertEqual(warnings, [])


if __name__ == '__main__':
    unittest.main()
