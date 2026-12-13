"""
test_site_private_place.py: a private address on the shared family site
(SPEC 15, 21).

What a relative sees: the owner marked the family's old house at 9 Hidden
Lane private in places/places.yaml. Thomas was born there, lived there and
died there, and his funeral was held there. On the shared site every one of
those lines says "Fairview", the public town the house sits in, and nothing
anywhere prints the house's name: not his page, the Bible's page, the
funeral's page, his timeline, the search box's list, the Hartley family-name
page, the index pages, the calendar, the charts or the family tree. A claim
at a private place with no public place above it shows no place at all. The
owner's own linked preview still shows the house by name.

Places are matched by their registered id, or by written words that spell
one registered place's whole path. Words that spell no whole path ("9 Hidden
Lane" on its own) are the owner's typing and print as written.

The archive is real files on disk, indexed with `fha index` and built with
`fha site`, so every surface reads what it reads in an archive.
"""

from __future__ import annotations

import importlib.util
import json
import re
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import gedcom  # noqa: E402
import index as index_mod  # noqa: E402
import wikitree  # noqa: E402
from _lib import load_fha_yaml  # noqa: E402

# tools/site.py, loaded under its own name: `import site` is Python's own.
_spec = importlib.util.spec_from_file_location('fha_site_private_place', ROOT / 'tools' / 'site.py')
site_mod = importlib.util.module_from_spec(_spec)
sys.modules['fha_site_private_place'] = site_mod
_spec.loader.exec_module(site_mod)

THOMAS, MARGARET, EDITH, IDA = 'p-aaaaaaaaaa', 'p-bbbbbbbbbb', 'p-cccccccccc', 'p-dddddddddd'
BIBLE, FUNERAL = 's-aaaaaaaaaa', 'e-aaaaaaaaaa'
FAIRVIEW, HOUSE, FARM = 'l-aaaaaaaaaa', 'l-bbbbbbbbbb', 'l-cccccccccc'
WHOLE_PATH = '9 Hidden Lane, Fairview, Breton County, Kansas, USA'
PRIVATE = 'Hidden Lane'     # never on a shared page
FARM_NAME = 'Sealed Farm'   # private, with no public place above it

PLACES = f"""\
- id: {FAIRVIEW}
  name: Fairview
  coords: [39.5631, -95.1216]
  hierarchy: Fairview, Breton County, Kansas, USA
- id: {HOUSE}
  name: 9 Hidden Lane
  coords: [39.5644, -95.1209]
  within: {FAIRVIEW}
  restricted: true
- id: {FARM}
  name: {FARM_NAME}
  coords: [38.1, -96.2]
  hierarchy: {FARM_NAME}, Ash County, Kansas, USA
  restricted: true
"""


def _person(root: Path, pid: str, name: str, sex: str, body: str = '') -> None:
    first, last = name.lower().split()[0], name.lower().split()[-1]
    (root / 'people' / f'{last}__{first}_{pid}.md').write_text(
        f'---\nid: {pid}\nname: {name}\nsex: {sex}\nliving: false\ntier: curated\n---\n\n'
        f'# {name}\n{body}', encoding='utf-8')


def _claim(cid: str, ctype: str, persons: list[str], roles: str, date: str,
           place: str = '') -> str:
    return (f'- id: {cid}\n  type: {ctype}\n  value: {ctype}\n'
            f'  persons: [{", ".join(persons)}]\n  roles: {roles}\n  date: {date}\n'
            f'{place}'
            '  status: accepted\n  reviewed: 2026-01-01\n'
            '  information: primary\n  evidence: direct\n')


def build_archive(root: Path, *, extra_claims: str = '') -> None:
    """Thomas Hartley and Margaret Cole, married at the private house, and
    their daughter Edith, born there. Thomas lived there (the words and the
    id), died there (only the whole path written out), was buried at the
    private farm and had his funeral at the house. His biography links the
    house. Margaret is buried at the house. Ida Wren, no relation, was born
    there. Everyone has died."""
    (root / 'fha.yaml').write_text(
        f'roots:\n  documents: documents\nroot_person: {THOMAS}\n'
        'site:\n  search: true\n  calendar: true\n  whats_new: true\n', encoding='utf-8')
    for folder in ('people', 'places', 'events', 'sources/vital-record'):
        (root / folder).mkdir(parents=True)
    (root / 'places' / 'places.yaml').write_text(PLACES, encoding='utf-8')
    _person(root, THOMAS, 'Thomas Hartley', 'M',
            f'\n## Biography\nHe kept the house at [[{HOUSE}]] for forty years [[{BIBLE}]].\n')
    _person(root, MARGARET, 'Margaret Cole', 'F')
    _person(root, EDITH, 'Edith Hartley', 'F')
    _person(root, IDA, 'Ida Wren', 'F')
    at_house = f'  place: "[[{HOUSE}]]"\n'
    claims = (
        _claim('c-aaaaaaaaaa', 'marriage', [THOMAS, MARGARET],
               f'{{spouse: [{THOMAS}, {MARGARET}]}}', '1866-06-01', at_house)
        + _claim('c-bbbbbbbbbb', 'birth', [EDITH, THOMAS, MARGARET],
                 f'{{child: [{EDITH}], parent: [{THOMAS}, {MARGARET}]}}', '1872-03-04', at_house)
        + _claim('c-cccccccccc', 'relationship', [EDITH, THOMAS],
                 f'{{child: [{EDITH}], parent: [{THOMAS}]}}', '1872')
        + _claim('c-dddddddddd', 'relationship', [EDITH, MARGARET],
                 f'{{child: [{EDITH}], parent: [{MARGARET}]}}', '1872')
        + _claim('c-eeeeeeeeee', 'residence', [THOMAS], f'{{subject: [{THOMAS}]}}', '1880',
                 f'  place: "[[{HOUSE}]]"\n  place_text: "9 Hidden Lane, Fairview"\n')
        + _claim('c-ffffffffff', 'death', [THOMAS], f'{{deceased: [{THOMAS}]}}', '1901-05-06',
                 f'  place_text: "{WHOLE_PATH}"\n')
        + _claim('c-gggggggggg', 'burial', [THOMAS], f'{{deceased: [{THOMAS}]}}', '1901-05-09',
                 f'  place: "[[{FARM}]]"\n')
        + _claim('c-hhhhhhhhhh', 'birth', [THOMAS], f'{{child: [{THOMAS}]}}', '1840-02-02',
                 f'  place: "[[{FARM}]]"\n')
        + _claim('c-jjjjjjjjjj', 'death', [MARGARET], f'{{deceased: [{MARGARET}]}}', '1921')
        + _claim('c-kkkkkkkkkk', 'death', [EDITH], f'{{deceased: [{EDITH}]}}', '1950')
        + _claim('c-mmmmmmmmmm', 'burial', [MARGARET], f'{{deceased: [{MARGARET}]}}',
                 '1921-04-02', at_house)
        + _claim('c-nnnnnnnnnn', 'birth', [IDA], f'{{child: [{IDA}]}}', '1890', at_house)
        + _claim('c-pppppppppp', 'death', [IDA], f'{{deceased: [{IDA}]}}', '1960')
        + extra_claims)
    (root / 'sources' / 'vital-record' / f'hartley-family-bible_{BIBLE}.md').write_text(
        f'---\nid: {BIBLE}\naliases: [{BIBLE}]\ntitle: Hartley family Bible\n'
        f'source_type: vital-record\ndate: 1901\npeople:\n  - "[[{THOMAS}]]"\n'
        f'  - "[[{MARGARET}]]"\n  - "[[{EDITH}]]"\n  - "[[{IDA}]]"\n---\n\n# Hartley family Bible\n\n'
        f'## Claims\n```yaml\n{claims}```\n', encoding='utf-8')
    (root / 'events' / f'funeral_{FUNERAL}.md').write_text(
        f'---\nid: {FUNERAL}\naliases:\n  - {FUNERAL}\ntitle: Funeral of Thomas Hartley\n'
        f'kind: funeral\ndate: 1901-05-09\nplace: "[[{HOUSE}]]"\n'
        f'subjects:\n  - "[[{THOMAS}]]"\npeople:\n  - "[[{THOMAS}]]"\n'
        f'sources:\n  - "[[{BIBLE}]]"\ncreated: 2026-11-29\n---\n\n> Purpose block.\n\n'
        '## Story\nThe family gathered.\n', encoding='utf-8')


def build_site(root: Path, out: Path, *, linked: bool = False) -> dict[str, str]:
    """`fha index`, then `fha site`; every text file of the output by path."""
    index_mod.build_index(root, load_fha_yaml(root))
    with unittest.mock.patch.object(site_mod, '_today', return_value='2026-06-15'):
        site_mod.run_site(root, out, linked=linked)
    return {p.relative_to(out).as_posix(): p.read_text(encoding='utf-8')
            for p in out.rglob('*') if p.is_file() and p.suffix in ('.html', '.js', '.json')}


class _Built(unittest.TestCase):
    """The fixture archive built once into a shared site."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.root = Path(cls._tmp.name)
        build_archive(cls.root)
        cls.files = build_site(cls.root, cls.root / '.cache' / 'site')

    def page(self, rel: str) -> str:
        return self.files[rel]


FAIRVIEW_LINK = r'<a href="(?:\.\./)?places/l-aaaaaaaaaa\.html">Fairview</a>'


def _search_people(text: str) -> list[dict]:
    """The people of the search file (`window.FHA_SEARCH = {...};`)."""
    return json.loads(text[text.index('{'):text.rindex('}') + 1])['people']


class SharedSitePagesTests(_Built):
    """Each surface of the shared site that prints a place names the town."""

    def assertTown(self, text: str, before: str) -> None:
        """`before` is followed by the town, linked to its page."""
        self.assertRegex(text, re.escape(before) + r'\s*' + FAIRVIEW_LINK)

    def test_person_page_summary_names_the_town(self) -> None:
        page = self.page(f'persons/{THOMAS}.html')
        self.assertNotIn(PRIVATE, page)
        self.assertTown(page, '1 June 1866</time> - ')          # married at the house (by id)
        self.assertTown(page, '6 May 1901</time> - ')          # died there (whole path written)
        self.assertTown(self.page(f'persons/{EDITH}.html'), '4 March 1872</time> - ')

    def test_timeline_lines_name_the_town(self) -> None:
        page = self.page(f'persons/{THOMAS}.html')
        # Married at the house (by id). His residence there (words and id:
        # the id decides) makes no row of its own, the marriage having opened
        # the Fairview box first (TOOLING §12, "Life at a glance"); the
        # source page's claims name the town for it.
        self.assertTown(page, 'Margaret Cole</a> in ')
        self.assertTown(page, 'Died in ')
        self.assertTown(page, 'Edith Hartley</a> born in ')   # his daughter's birth
        self.assertTown(page, 'Funeral</a> in ')   # an event line, on his own page

    def test_the_where_they_lived_list_names_the_town_as_one_place(self) -> None:
        # The house is the town on the shared site, so his records at the
        # house and at the town are one place on the list, never split into
        # alternating "Fairview" entries, and the sealed farm is no place.
        page = self.page(f'persons/{THOMAS}.html')
        # The places down his timeline's edge (plan A).
        strip = ' '.join(re.findall(r'<p class="tl-place[^"]*".*?</p>', page, re.S))
        strip = strip.replace(' title="Fairview"', '')   # the box names the town in full
        self.assertNotIn(PRIVATE, strip)
        self.assertNotIn(FARM_NAME, strip)
        self.assertRegex(strip, FAIRVIEW_LINK)
        # The house and the town are one town, so 1866 to the 1901 death is
        # one box (a box runs until the next town begins).
        self.assertEqual(re.findall(r'class="tl-place-years">([^<]+)<', strip),
                         ['1866 to 1901'])
        self.assertEqual(len(re.findall(FAIRVIEW_LINK, strip)), 1)

    def test_a_link_in_the_biography_names_the_town(self) -> None:
        self.assertTown(self.page(f'persons/{THOMAS}.html'), 'He kept the house at ')

    def test_source_page_claims_name_the_town(self) -> None:
        page = self.page(f'sources/{BIBLE}.html')
        self.assertNotIn(PRIVATE, page)
        # marriage, two births, residence, death and burial at the house
        self.assertEqual(len(re.findall('say-detail">(?:[^<]|<(?!/span))*?' + FAIRVIEW_LINK, page)), 6)

    def test_source_page_key_facts_name_the_town_once(self) -> None:
        # Five claims at the house and one spelled out to it: the record's
        # Places line names the town once, never the house, and not the
        # farm, which has no public place above it.
        page = self.page(f'sources/{BIBLE}.html')
        places = re.search(r'Places?</dt><dd>(.*?)</dd>', page, re.S).group(1)
        self.assertEqual(len(re.findall(FAIRVIEW_LINK, places)), 1, places)
        self.assertNotIn(PRIVATE, places)
        self.assertNotIn(FARM_NAME, places)

    def test_event_page_names_the_town(self) -> None:
        page = self.page(f'events/{FUNERAL}.html')
        self.assertNotIn(PRIVATE, page)
        self.assertRegex(page, 'Where</dt><dd>' + FAIRVIEW_LINK + '</dd>')

    def test_events_index_names_the_town(self) -> None:
        # The Events section of Stories & events: kind and town under the title.
        page = self.page('stories.html')
        self.assertNotIn(PRIVATE, page)
        self.assertIn('<small class="rrow-line">Funeral · Fairview</small>', page)

    def calendar_data(self) -> dict:
        text = self.page('data/calendar-data.js')
        return json.loads(text[len('window.FHA_CALENDAR = '):].rstrip().rstrip(';'))

    def test_calendar_panel_names_the_town(self) -> None:
        # The rows are drawn in the browser from data/calendar-data.js: the
        # town is in the data, once, against the events that happened there.
        self.assertNotIn(PRIVATE, self.page('index.html'))
        data = self.calendar_data()
        self.assertEqual(data['places'], ['Fairview'])
        named = {data['people'][i][0] for e in data['events'] if len(e) > 4 for i in e[3]}
        self.assertIn('Edith Hartley', named)
        self.assertIn('Margaret Cole', named)    # married there

    def test_search_file_and_surname_page_say_born_in_the_town(self) -> None:
        entry = next(p for p in _search_people(self.page('data/search-data.js'))
                     if p['name'] == 'Ida Wren')
        self.assertEqual(entry.get('line'), 'born in Fairview')
        surname = self.page('surnames/wren.html')
        self.assertNotIn(PRIVATE, surname)
        self.assertIn('Fairview', surname)

    def test_graves_list_her_under_the_town(self) -> None:
        page = self.page('graves.html')
        self.assertNotIn(PRIVATE, page)
        self.assertRegex(page, '(?s)' + FAIRVIEW_LINK + '.*Margaret Cole')
        self.assertNotIn('Other burial places', page)

    def test_a_private_place_with_no_public_place_above_shows_no_place(self) -> None:
        page = self.page(f'persons/{THOMAS}.html')
        self.assertNotIn(FARM_NAME, page)
        # The date, then straight to its footnote (a no-break space keeps
        # the number on the date's line): no place between them.
        self.assertRegex(page, r'Born</dt>\s*<dd><time datetime="1840-02-02">2 February 1840</time>'
                               r'(?: |&nbsp;)<sup class="fn-ref">')
        data = self.calendar_data()
        thomas = next(i for i, p in enumerate(data['people']) if p[0] == 'Thomas Hartley')
        buried = [e for e in data['events'] if e[1] == 'burial' and thomas in e[3]]
        self.assertEqual(len(buried), 1)
        self.assertEqual(len(buried[0]), 4)       # no place on the row

    def test_no_file_of_the_shared_site_names_a_private_place(self) -> None:
        # Every page, list file, chart, family tree and map the build wrote.
        for rel, text in self.files.items():
            with self.subTest(rel):
                self.assertNotIn(PRIVATE, text)
                self.assertNotIn(FARM_NAME, text)
                self.assertNotIn(HOUSE, text)
                self.assertNotIn(FARM, text)


class LinkedPreviewTests(unittest.TestCase):
    """The owner's own preview keeps every place's name."""

    def test_the_linked_preview_names_the_house(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            build_archive(root)
            files = build_site(root, root / '.cache' / 'site', linked=True)
        self.assertIn('9 Hidden Lane', files[f'persons/{THOMAS}.html'])
        self.assertIn(WHOLE_PATH, files[f'persons/{THOMAS}.html'])
        self.assertIn('9 Hidden Lane', files[f'events/{FUNERAL}.html'])


class WrittenWordsTests(unittest.TestCase):
    """Words that spell no registered place's whole path are the owner's
    typing and print as written (SPEC 2, principle 6)."""

    def test_part_of_a_path_prints_as_written(self) -> None:
        extra = _claim('c-qqqqqqqqqq', 'residence', [MARGARET], f'{{subject: [{MARGARET}]}}',
                       '1900', '  place_text: "9 Hidden Lane"\n')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            build_archive(root, extra_claims=extra)
            files = build_site(root, root / '.cache' / 'site')
        # A residence at no registered place makes no timeline row (TOOLING
        # §12, "Life at a glance"); her Records print its words.
        self.assertIn('<small>1900, 9 Hidden Lane</small>', files[f'persons/{MARGARET}.html'])


class ExportTests(unittest.TestCase):
    """A GEDCOM file and a WikiTree profile are public output (SPEC 21)."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.root = Path(cls._tmp.name)
        build_archive(cls.root)
        index_mod.build_index(cls.root, load_fha_yaml(cls.root))

    def test_gedcom_writes_the_town(self) -> None:
        text = gedcom.run_gedcom(self.root, None, all_persons=True)['text']
        self.assertNotIn(PRIVATE, text)
        self.assertNotIn(FARM_NAME, text)
        self.assertIn('2 PLAC Fairview, Breton County, Kansas, USA', text)
        # Thomas's birth at the farm keeps its date and has no place.
        self.assertRegex(text, r'1 BIRT\r?\n2 DATE 2 FEB 1840\r?\n2 SOUR')

    def test_wikitree_writes_the_town(self) -> None:
        result = wikitree.run_wikitree(self.root, THOMAS)
        text = result['text'] or ''
        self.assertIn('He kept the house at Fairview', text, result['messages'])
        self.assertNotIn(PRIVATE, text)


if __name__ == '__main__':
    unittest.main()
