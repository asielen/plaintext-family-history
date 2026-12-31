"""
test_site_places_inside.py: "Places inside this one" on a place's page, and
the trail above it as links (TOOLING §12, "Place").

What a relative sees: the page for the USA leads to Kansas and the towns under
it, a town's page lists its cemetery and street addresses, and "Kansas" in the
line above a town is a link. A house the owner keeps private is nowhere on the
shared site.

What is inside what is the Places list's own answer (its tree), so the two
pages never disagree. The expected lines below come from the places' trails
and the claims in the fixture.
"""

from __future__ import annotations

import importlib.util
import re
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import index as index_mod  # noqa: E402
from _lib import load_fha_yaml  # noqa: E402

# tools/site.py, loaded under its own name: `import site` is Python's own.
_spec = importlib.util.spec_from_file_location('fha_site_places_inside', ROOT / 'tools' / 'site.py')
site_mod = importlib.util.module_from_spec(_spec)
sys.modules['fha_site_places_inside'] = site_mod
_spec.loader.exec_module(site_mod)

THOMAS, MARGARET = 'p-aaaaaaaaaa', 'p-bbbbbbbbbb'
BIBLE = 's-aaaaaaaaaa'
USA, KANSAS, FAIRVIEW = 'l-aaaaaaaaaa', 'l-bbbbbbbbbb', 'l-cccccccccc'
CEMETERY, HOUSE, ELM = 'l-dddddddddd', 'l-eeeeeeeeee', 'l-ffffffffff'
EASTON, OTHER_FAIRVIEW = 'l-gggggggggg', 'l-hhhhhhhhhh'
PRIVATE = 'Hidden Lane'


def _place(lid: str, name: str, *lines: str) -> str:
    return f'- id: {lid}\n  name: {name}\n' + ''.join(f'  {line}\n' for line in lines)


PLACES = (
    _place(USA, 'USA', 'kind: country')
    + _place(KANSAS, 'Kansas', 'kind: state', 'hierarchy: Kansas, USA')
    + _place(FAIRVIEW, 'Fairview', 'kind: town',
             'hierarchy: Fairview, Breton County, Kansas, USA')
    + _place(CEMETERY, 'Fairview Cemetery', 'kind: cemetery',
             'hierarchy: Fairview Cemetery, Fairview, Breton County, Kansas, USA')
    + _place(HOUSE, f'9 {PRIVATE}', 'kind: address', f'within: {FAIRVIEW}', 'restricted: true')
    + _place(ELM, '88 Elm St', 'kind: address', f'within: {FAIRVIEW}')
    + _place(EASTON, 'Easton', 'kind: town', 'hierarchy: Easton, Washington County, New York, USA')
    # A town of the same name elsewhere: a Kansas trail never leads to it.
    + _place(OTHER_FAIRVIEW, 'Fairview', 'hierarchy: Fairview, Ash County, Ohio')
)


def _claim(n: int, ctype: str, pid: str, date: str, lid: str, role: str = 'subject') -> str:
    return (f'- id: c-{n:010d}\n  type: {ctype}\n  value: {ctype}\n  persons: [{pid}]\n'
            f'  roles: {{{role}: [{pid}]}}\n  date: {date}\n  place: "[[{lid}]]"\n'
            '  status: accepted\n  reviewed: 2026-01-01\n'
            '  information: primary\n  evidence: direct\n')


CLAIMS = (
    _claim(1, 'residence', THOMAS, '1880', FAIRVIEW)
    + _claim(2, 'residence', MARGARET, '1890', FAIRVIEW)
    + _claim(3, 'burial', THOMAS, '1901-05-09', CEMETERY, 'deceased')
    + _claim(4, 'burial', MARGARET, '1921-04-02', CEMETERY, 'deceased')
    + _claim(5, 'residence', THOMAS, '1872', ELM)
    + _claim(6, 'residence', THOMAS, '1875', HOUSE)
    + _claim(7, 'residence', MARGARET, '1860', EASTON)
)


def build_archive(root: Path, places: str = PLACES, claims: str = CLAIMS) -> None:
    (root / 'fha.yaml').write_text(
        f'roots:\n  documents: documents\nroot_person: {THOMAS}\n', encoding='utf-8')
    for folder in ('people', 'places', 'sources/vital-record'):
        (root / folder).mkdir(parents=True, exist_ok=True)
    (root / 'places' / 'places.yaml').write_text(places, encoding='utf-8')
    for pid, name, sex in ((THOMAS, 'Thomas Hartley', 'M'), (MARGARET, 'Margaret Cole', 'F')):
        first, last = name.lower().split()
        (root / 'people' / f'{last}__{first}_{pid}.md').write_text(
            f'---\nid: {pid}\nname: {name}\nsex: {sex}\nliving: false\ntier: curated\n---\n\n'
            f'# {name}\n', encoding='utf-8')
    (root / 'sources' / 'vital-record' / f'hartley-family-bible_{BIBLE}.md').write_text(
        f'---\nid: {BIBLE}\ntitle: Hartley family Bible\nsource_type: vital-record\ndate: 1901\n'
        f'people:\n  - "[[{THOMAS}]]"\n  - "[[{MARGARET}]]"\n---\n\n# Hartley family Bible\n\n'
        f'## Claims\n```yaml\n{claims}```\n', encoding='utf-8')


def build_site(root: Path, out: Path, *, linked: bool = False, changed: bool = False) -> dict[str, bytes]:
    index_mod.build_index(root, load_fha_yaml(root))
    with unittest.mock.patch.object(site_mod, '_today', return_value='2026-06-15'):
        result = site_mod.run_site(root, out, linked=linked, changed=changed)
    assert result['status'] not in ('failed', 'bad-config'), result['messages']
    return {p.relative_to(out).as_posix(): p.read_bytes() for p in out.rglob('*.html')}


def section(page: str) -> str:
    """The "Places inside this one" section of a place's page, or ''."""
    found = re.search(r'<section[^>]*id="places-inside".*?</section>', page, re.S)
    return found.group(0) if found else ''


def lines(html: str) -> list[str]:
    """Each heading, list line and "more" line of a section as plain words,
    a link written as `[words](page)`."""
    out = []
    for body in re.findall(r'<(?:h3|li|p)[^>]*>(.*?)</(?:h3|li|p)>', html, re.S):
        body = re.sub(r'<a href="(?:\.\./)?(?:places/)?([^"]+)\.html">(.*?)</a>', r'[\2](\1)', body)
        out.append(' '.join(re.sub(r'<[^>]+>', ' ', body).split()))
    return out


def crumbs(page: str) -> str:
    return re.search(r'<nav class="crumbs".*?</nav>', page, re.S).group(0)


def kind_line(page: str) -> str:
    return re.search(r'<p class="place-kind">(.*?)</p>', page, re.S).group(1)


class _Built(unittest.TestCase):
    linked = False

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.root = Path(cls._tmp.name)
        build_archive(cls.root)
        cls.files = build_site(cls.root, cls.root / '.cache' / 'site', linked=cls.linked)

    def page(self, lid: str) -> str:
        return self.files[f'places/{lid}.html'].decode('utf-8')


class SharedPlacesInsideTests(_Built):

    def test_a_country_lists_its_states_and_the_towns_under_them(self) -> None:
        self.assertEqual(lines(section(self.page(USA))), [
            # Kansas has a page, with nothing recorded at it itself.
            f'[Kansas]({KANSAS})',
            f'[88 Elm St]({ELM}) family here 1872 · 1 person',
            f'[Fairview]({FAIRVIEW}) family here 1872 to 1890 · 2 people',
            f'[Fairview Cemetery]({CEMETERY}) family here 1901 to 1921 · 2 people',
            # New York has no page: a plain heading over its town.
            'New York',
            f'[Easton]({EASTON}) family here 1860 · 1 person',
        ])

    def test_a_state_groups_its_places_under_the_county(self) -> None:
        self.assertEqual(lines(section(self.page(KANSAS))), [
            'Breton County',
            f'[88 Elm St]({ELM}) family here 1872 · 1 person',
            f'[Fairview]({FAIRVIEW}) family here 1872 to 1890 · 2 people',
            f'[Fairview Cemetery]({CEMETERY}) family here 1901 to 1921 · 2 people',
        ])

    def test_a_town_lists_its_cemetery_and_public_address(self) -> None:
        self.assertEqual(lines(section(self.page(FAIRVIEW))), [
            f'[88 Elm St]({ELM}) family here 1872 · 1 person',
            f'[Fairview Cemetery]({CEMETERY}) family here 1901 to 1921 · 2 people',
        ])
        self.assertIn('href="#places-inside"', self.page(FAIRVIEW))

    def test_a_place_with_nothing_inside_has_no_section(self) -> None:
        for lid in (CEMETERY, ELM, EASTON, OTHER_FAIRVIEW):
            self.assertNotIn('Places inside', self.page(lid), lid)

    def test_a_private_house_is_nowhere_on_the_shared_site(self) -> None:
        self.assertNotIn(f'places/{HOUSE}.html', self.files)
        for rel, data in self.files.items():
            text = data.decode('utf-8')
            self.assertNotIn(PRIVATE, text, rel)
            self.assertNotIn(HOUSE, text, rel)

    def test_trail_levels_with_a_page_are_links(self) -> None:
        trail = crumbs(self.page(CEMETERY))
        self.assertIn(f'<a href="{FAIRVIEW}.html">Fairview</a>', trail)
        self.assertIn(f'<a href="{KANSAS}.html">Kansas</a>', trail)
        self.assertIn(f'<a href="{USA}.html">USA</a>', trail)
        # No place is registered for the county: its name stays plain.
        self.assertIn('Breton County', trail)
        self.assertNotRegex(trail, r'<a [^>]*>Breton County</a>')
        self.assertEqual(kind_line(self.page(CEMETERY)),
                         f'Cemetery, <a href="{FAIRVIEW}.html">Fairview</a>, Breton County')
        self.assertEqual(kind_line(self.page(FAIRVIEW)),
                         f'Town, Breton County, <a href="{KANSAS}.html">Kansas</a>')

    def test_a_trail_word_links_by_its_whole_trail_not_its_name(self) -> None:
        trail = crumbs(self.page(OTHER_FAIRVIEW))
        self.assertIn('Ohio', trail)
        self.assertNotRegex(trail, r'<a [^>]*>(?:Ohio|Ash County)</a>')


class PreviewPlacesInsideTests(_Built):
    linked = True

    def test_the_owner_preview_lists_the_private_house_too(self) -> None:
        self.assertEqual(lines(section(self.page(FAIRVIEW))), [
            f'[88 Elm St]({ELM}) family here 1872 · 1 person',
            f'[9 {PRIVATE}]({HOUSE}) family here 1875 · 1 person',
            f'[Fairview Cemetery]({CEMETERY}) family here 1901 to 1921 · 2 people',
        ])


def built(places: str, claims: str = CLAIMS, *, linked: bool = False) -> dict[str, str]:
    """The pages of a site with these places, as words."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        build_archive(root, places, claims)
        files = build_site(root, root / '.cache' / 'site', linked=linked)
    return {rel: data.decode('utf-8') for rel, data in files.items()}


class PrivateAddressTests(unittest.TestCase):
    """A public burial ground on a private farm, whose trail passes through
    the private address."""
    GROUND = 'l-kkkkkkkkkk'
    PLACES = (
        _place(FAIRVIEW, 'Fairview', 'kind: town', 'hierarchy: Fairview, Breton County, Kansas, USA')
        + _place(HOUSE, f'9 {PRIVATE}', 'kind: address', 'restricted: true',
                 f'hierarchy: 9 {PRIVATE}, Fairview, Breton County, Kansas, USA')
        + _place(GROUND, 'Family Cemetery', 'kind: cemetery',
                 f'hierarchy: Family Cemetery, 9 {PRIVATE}, Fairview, Breton County, Kansas, USA'))
    CLAIMS = (_claim(1, 'residence', THOMAS, '1880', FAIRVIEW) + _claim(2, 'residence', THOMAS, '1875', HOUSE)
              + _claim(3, 'burial', THOMAS, '1901-05-09', GROUND, 'deceased'))

    def test_the_towns_page_neither_lists_nor_counts_it_on_the_shared_site(self) -> None:
        pages = built(self.PLACES, self.CLAIMS)
        self.assertEqual(lines(section(pages[f'places/{FAIRVIEW}.html'])),
                         [f'[Family Cemetery]({self.GROUND}) family here 1901 · 1 person'])
        for rel, text in pages.items():
            self.assertNotIn(PRIVATE, text, rel)
            self.assertNotIn(HOUSE, text, rel)

    def test_the_towns_page_lists_it_on_the_owner_preview(self) -> None:
        pages = built(self.PLACES, self.CLAIMS, linked=True)
        self.assertEqual(lines(section(pages[f'places/{FAIRVIEW}.html'])), [
            f'[9 {PRIVATE}]({HOUSE}) family here 1875 · 1 person',
            f'[Family Cemetery]({self.GROUND}) family here 1901 · 1 person'])


class SameAsThePlacesListTests(unittest.TestCase):
    """A place's page and the Places list give one answer to what is inside
    what, in the ways of writing a trail that the list reads."""
    RIVERTON, OAK, SALEM, TWIN_A, TWIN_B, CHURCH = (f'l-{c * 10}' for c in 'kmnpqr')

    def inside_by_tree(self, pages: dict[str, str]) -> dict[str, set[str]]:
        """{the page of a level that is one place: the pages of the places
        under it}, read from `places.html`."""
        out: dict[str, set[str]] = {}
        tree = re.search(r'<div class="place-tree.*?</div>', pages['places.html'], re.S).group(0)
        levels: list[list[str]] = []   # the places on the line of each open <details>
        in_line = False
        for m in re.finditer(r'<details|</details>|</summary>|<a href="places/(l-\w+)\.html"', tree):
            if m.group(0) == '<details':
                levels.append([])
                in_line = True
            elif m.group(0) == '</summary>':
                in_line = False
            elif m.group(0) == '</details>':
                levels.pop()
            else:
                # On one line ("Kansas › Fairview") each holds the next.
                for up in (up for line in levels for up in line):
                    out.setdefault(up, set()).add(m.group(1))
                if in_line:
                    levels[-1].append(m.group(1))
        return out

    def assert_agree(self, pages: dict[str, str]) -> dict[str, set[str]]:
        tree = self.inside_by_tree(pages)
        for rel, text in pages.items():
            if rel.startswith('places/'):
                lid = rel[len('places/'):-len('.html')]
                listed = set(re.findall(r'<a href="(l-\w+)\.html"', section(text)))
                self.assertEqual(listed, tree.get(lid, set()), rel)
        return tree

    def test_every_page_lists_what_the_places_list_has_under_it(self) -> None:
        places = (
            PLACES
            # Written with only what is above it.
            + _place(self.RIVERTON, 'Riverton', 'kind: town', 'hierarchy: Breton County, Kansas, USA')
            + _place(self.OAK, 'Oak Cemetery', 'kind: cemetery',
                     'hierarchy: Fairview, Breton County, Kansas, USA')
            # Another spelling of the country, and of the state.
            + _place(self.SALEM, 'Salem', 'kind: town', 'hierarchy: Salem, KANSAS, United States')
            # Two places with one path: neither holds the church.
            + _place(self.TWIN_A, 'Millbrook', 'hierarchy: Millbrook, Ash County, Kansas, USA')
            + _place(self.TWIN_B, 'Millbrook', 'kind: township',
                     'hierarchy: Millbrook, Ash County, Kansas, USA')
            + _place(self.CHURCH, 'Grace Church', 'kind: church',
                     'hierarchy: Grace Church, Millbrook, Ash County, Kansas, USA'))
        for linked in (False, True):
            with self.subTest(linked=linked):
                tree = self.assert_agree(built(places, linked=linked))
                self.assertIn(self.OAK, tree[FAIRVIEW])
                self.assertIn(self.RIVERTON, tree[KANSAS])
                self.assertIn(self.SALEM, tree[KANSAS])
                self.assertNotIn(self.TWIN_A, tree)
                self.assertEqual(HOUSE in tree[FAIRVIEW], linked)

    def test_a_town_called_holland_is_not_the_netherlands(self) -> None:
        holland, leiden, church = 'l-kkkkkkkkkk', 'l-mmmmmmmmmm', 'l-nnnnnnnnnn'
        pages = built(_place(holland, 'Holland', 'kind: town')
                      + _place(leiden, 'Leiden', 'hierarchy: Leiden, South Holland, Netherlands')
                      + _place(church, 'Grace Church', 'hierarchy: Grace Church, Holland'),
                      _claim(1, 'residence', THOMAS, '1880', holland))
        self.assertEqual(self.assert_agree(pages), {holland: {church}})

    def test_the_figures_are_the_ones_of_the_places_row(self) -> None:
        pages = built(PLACES)
        text = section(pages[f'places/{USA}.html'])
        row = next(li for li in re.findall(r'<li class="prow".*?</li>', pages['places.html'], re.S)
                   if f'places/{CEMETERY}.html' in li)
        self.assertIn('family here 1901 to 1921', row)
        self.assertIn('2 people', row)
        self.assertIn('family here 1901 to 1921 · 2 people', text)

    def test_a_place_in_key_facts_and_in_the_list_has_one_name(self) -> None:
        page = built(PLACES, linked=True)[f'places/{FAIRVIEW}.html']
        row = re.search(r'Places within</dt>\s*<dd[^>]*>(.*?)</dd>', page, re.S).group(1)
        facts = dict(re.findall(r'<a href="(l-\w+)\.html">(.*?)</a>', row))
        listed = dict(re.findall(r'<a href="(l-\w+)\.html">(.*?)</a>', section(page)))
        self.assertEqual(facts, {ELM: '88 Elm St', HOUSE: f'9 {PRIVATE}'})
        self.assertEqual({lid: listed.get(lid) for lid in facts}, facts)


class ManyPlacesTests(unittest.TestCase):

    def test_a_long_list_shows_the_dozen_with_most_people_then_the_rest_as_a_count(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            farms = [f'l-{i:010d}' for i in range(1, 16)]
            places = _place(KANSAS, 'Kansas', 'hierarchy: Kansas, USA') + ''.join(
                _place(lid, f'Farm {i:02d}',
                       f'hierarchy: Farm {i:02d}, Breton County, Kansas, USA')
                for i, lid in enumerate(farms, 1))
            # One person at every farm, two at the last one.
            claims = ''.join(_claim(i, 'residence', THOMAS, '1880', lid)
                             for i, lid in enumerate(farms, 1))
            claims += _claim(100, 'residence', MARGARET, '1881', farms[-1])
            build_archive(root, places, claims)
            files = build_site(root, root / '.cache' / 'site')
            got = lines(section(files[f'places/{KANSAS}.html'].decode('utf-8')))
        self.assertEqual(got[0], 'Breton County')
        names = [re.match(r'\[(.*?)\]', line).group(1) for line in got[1:-1]]
        # Farm 15 has two people, the rest one each: the dozen are Farm 15
        # and the first eleven A to Z, shown A to Z.
        self.assertEqual(names, [f'Farm {i:02d}' for i in range(1, 12)] + ['Farm 15'])
        self.assertEqual(got[-1], '[and 3 more](places)')


class RebuildTests(unittest.TestCase):

    def test_a_rebuild_is_byte_identical_and_a_quick_build_keeps_the_figures(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            build_archive(root)
            out = root / '.cache' / 'site'
            first = build_site(root, out)
            self.assertEqual(build_site(root, root / '.cache' / 'again'), first)
            # A new record at the cemetery: the pages above it say so after a
            # quick build, though their own records did not change.
            build_archive(root, claims=CLAIMS + _claim(8, 'burial', THOMAS, '1950', CEMETERY,
                                                       'deceased'))
            quick = build_site(root, out, changed=True)
            self.assertIn('family here 1901 to 1950', section(
                quick[f'places/{FAIRVIEW}.html'].decode('utf-8')))
            full = build_site(root, root / '.cache' / 'full')
            for lid in (USA, KANSAS, FAIRVIEW):
                rel = f'places/{lid}.html'
                self.assertEqual(quick[rel], full[rel], rel)
            # A new town under the county, then gone again: the lists and
            # the trails follow in a quick build.
            farm = 'l-jjjjjjjjjj'
            added = PLACES + _place(farm, 'Cole Farm',
                                    'hierarchy: Cole Farm, Breton County, Kansas, USA',
                                    'restricted: false')
            build_archive(root, places=added)
            quick = build_site(root, out, changed=True)
            self.assertIn('Cole Farm', section(quick[f'places/{KANSAS}.html'].decode('utf-8')))
            without_state = added.replace(
                _place(KANSAS, 'Kansas', 'kind: state', 'hierarchy: Kansas, USA'), '')
            build_archive(root, places=without_state)
            quick = build_site(root, out, changed=True)
            full = build_site(root, root / '.cache' / 'full2')
            for rel in sorted(r for r in full if r.startswith('places/')):
                self.assertEqual(quick[rel], full[rel], rel)


if __name__ == '__main__':
    unittest.main()
