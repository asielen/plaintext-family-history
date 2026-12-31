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
import sqlite3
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
        body = re.sub(r'<a href="(?:\.\./)?(?:places/)?([^"#]+)\.html(?:#[^"]*)?"[^>]*>(.*?)</a>', r'[\2](\1)', body)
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


class SharedPathTests(unittest.TestCase):
    """Two places with one path: the words cannot say which of them holds a
    house, but the house's own `within:` can."""
    TOWN, TOWNSHIP, BARN = 'l-pppppppppp', 'l-qqqqqqqqqq', 'l-rrrrrrrrrr'
    PLACES = (
        _place(TOWN, 'Millbrook', 'kind: town', 'hierarchy: Millbrook, Ash County, Kansas, USA')
        + _place(TOWNSHIP, 'Millbrook', 'kind: township', 'hierarchy: Millbrook, Ash County, Kansas, USA')
        + _place(ELM, '88 Elm St', 'kind: address', f'within: {TOWN}')
        + _place(BARN, 'Barn', f'within: {ELM}')
        + _place(HOUSE, f'9 {PRIVATE}', 'kind: address', f'within: {TOWN}', 'restricted: true'))
    CLAIMS = (_claim(1, 'residence', THOMAS, '1872', ELM) + _claim(2, 'residence', THOMAS, '1874', BARN)
              + _claim(3, 'residence', THOMAS, '1875', HOUSE) + _claim(4, 'residence', THOMAS, '1880', TOWN)
              + _claim(5, 'residence', THOMAS, '1881', TOWNSHIP))

    def test_a_place_written_within_one_of_them_is_on_its_page(self) -> None:
        pages = built(self.PLACES, self.CLAIMS)
        got = lines(section(pages[f'places/{self.TOWN}.html']))
        self.assertEqual([re.match(r'\[.*?\]\(.*?\)', line).group(0) for line in got],
                         [f'[88 Elm St]({ELM})', f'[Barn]({self.BARN})'])
        self.assertEqual(section(pages[f'places/{self.TOWNSHIP}.html']), '')
        for rel, text in pages.items():
            self.assertNotIn(PRIVATE, text, rel)
        for text in pages.values():
            self.assertNotIn('Places within', text)
        preview = built(self.PLACES, self.CLAIMS, linked=True)
        self.assertIn(f'9 {PRIVATE}', section(preview[f'places/{self.TOWN}.html']))

    def test_a_quick_build_follows_a_place_moved_out_of_it(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            build_archive(root, self.PLACES, self.CLAIMS)
            out = root / '.cache' / 'site'
            build_site(root, out)
            moved = self.PLACES.replace(f'within: {self.TOWN}', f'within: {self.TOWNSHIP}', 1)
            build_archive(root, moved, self.CLAIMS)
            quick = build_site(root, out, changed=True)
            full = build_site(root, root / '.cache' / 'full')
            self.assertIn('88 Elm St', section(full[f'places/{self.TOWNSHIP}.html'].decode('utf-8')))
            for rel in sorted(r for r in full if r.startswith('places')):
                self.assertEqual(quick[rel], full[rel], rel)


def figures_the_slow_way(builder, lid: str) -> tuple[int, str]:
    """A place's people and years worked out from its claims alone."""
    scope = [r[0] for r in builder.conn.execute(
        'WITH RECURSIVE scope(id, depth) AS (SELECT ?, 0 UNION '
        'SELECT p.id, scope.depth + 1 FROM places p JOIN scope ON p.within = scope.id '
        'WHERE scope.depth < 8) SELECT DISTINCT id FROM scope ORDER BY id', (lid,))]
    assert builder._place_scope(lid) == scope
    found, here = builder._place_found(builder._place_scope_claims(lid)[1])
    spans = [s for one in builder._place_spans_here(lid, scope, here).values() for s in one]
    return (len([p for p in found if p in builder.person_pages]),
            site_mod._first_to_last(min((s['lo'] for s in spans), default=None),
                                    max((s['hi'] for s in spans), default=None)))


class FiguresTests(unittest.TestCase):
    """The figures are the same however they are come by, and a quick build
    works out only those of the places that changed."""

    def test_they_are_what_the_records_say_and_unchanged_ones_are_read_back(self) -> None:
        asked: list[tuple[str, tuple[int, str]]] = []
        worked: list[str] = []
        figures, claims_of = site_mod._SiteBuilder._place_figures, site_mod._SiteBuilder._place_scope_claims

        def checked(builder, lid):
            answer = figures(builder, lid)
            asked.append((lid, answer))
            before = list(worked)
            self.assertEqual(answer, figures_the_slow_way(builder, lid), lid)
            worked[:] = before
            return answer

        def noted(builder, lid):
            worked.append(lid)
            return claims_of(builder, lid)
        farms = [f'l-{i:010d}' for i in range(1, 41)]
        places = PLACES + ''.join(
            _place(lid, f'Farm {i:02d}', f'within: {farms[i - 3]}' if i % 4 == 0 else
                   f'hierarchy: Farm {i:02d}, County {i % 2}, Kansas, USA')
            for i, lid in enumerate(farms, 1))

        # The first twenty farms are Thomas's and Margaret's, on their Bible;
        # the rest Caleb's, on a census of his own.
        caleb, census = 'p-cccccccccc', 's-cccccccccc'

        def claims(year: str) -> str:
            return CLAIMS + ''.join(
                _claim(100 + i, 'residence', (THOMAS, MARGARET)[i % 3 == 0], year if i == 7 else f'{1850 + i}', lid)
                for i, lid in enumerate(farms[:20], 1))
        his = ''.join(_claim(200 + i, 'residence', caleb, f'{1850 + i}', lid)
                      for i, lid in enumerate(farms[20:], 21))
        with tempfile.TemporaryDirectory() as tmp, \
                unittest.mock.patch.object(site_mod._SiteBuilder, '_place_figures', checked), \
                unittest.mock.patch.object(site_mod._SiteBuilder, '_place_scope_claims', noted):
            root = Path(tmp)
            out = root / '.cache' / 'site'
            build_archive(root, places, claims('1857'))
            (root / 'people' / f'pryor__caleb_{caleb}.md').write_text(
                f'---\nid: {caleb}\nname: Caleb Pryor\nsex: M\nliving: false\ntier: curated\n---\n\n'
                '# Caleb Pryor\n', encoding='utf-8')
            (root / 'sources' / 'vital-record' / f'pryor-census_{census}.md').write_text(
                f'---\nid: {census}\ntitle: Pryor census\nsource_type: census\ndate: 1900\n---\n\n'
                f'# Pryor census\n\n## Claims\n```yaml\n{his}```\n', encoding='utf-8')
            build_site(root, out)
            self.assertGreater(len(asked), 40)
            asked.clear()
            worked.clear()
            build_archive(root, places, claims('1799'))
            quick = build_site(root, out, changed=True)
            self.assertIn((farms[6], (1, '1799')), asked)
            # Caleb's farms are on the same lists, and none is worked out.
            self.assertLessEqual(set(farms[20:]), {lid for lid, _figures in asked})
            self.assertEqual(set(farms[20:]) & set(worked), set())
            full = build_site(root, root / '.cache' / 'full')
            for rel in sorted(r for r in full if r.startswith('places/')):
                self.assertEqual(quick[rel], full[rel], rel)


class LoopTests(unittest.TestCase):
    """A place written inside itself is a mistake to fix, never a reason for
    the family to have no site."""

    def test_a_loop_of_places_never_stops_the_build(self) -> None:
        a, b, c, d = (f'l-{x * 10}' for x in 'pqrs')
        cases = {
            'two loops of the same names': (
                _place(a, 'Oak Farm', f'within: {b}') + _place(b, 'Oak Barn', f'within: {a}')
                + _place(c, 'Oak Farm', f'within: {d}') + _place(d, 'Oak Barn', f'within: {c}')),
            'one place in itself': _place(a, 'Oak Farm', f'within: {a}'),
            'two in each other': _place(a, 'Oak Farm', f'within: {b}') + _place(b, 'Oak Barn', f'within: {a}'),
            'three in a ring': (_place(a, 'Oak Farm', f'within: {b}') + _place(b, 'Oak Barn', f'within: {c}')
                                + _place(c, 'Oak House', f'within: {a}')),
            'in a place that is not there': _place(a, 'Oak Farm', f'within: {d}'),
        }
        for name, places in cases.items():
            with self.subTest(name):
                pages = built(places, _claim(1, 'residence', THOMAS, '1880', a), linked=True)
                self.assertIn(f'places/{a}.html', pages)
                self.assertIn('Oak Farm', pages['places.html'])


class DeepTests(unittest.TestCase):

    def test_a_place_counts_what_is_five_places_down(self) -> None:
        chain = [f'l-{i:010d}' for i in range(1, 7)]
        places = _place(chain[0], 'Oak Farm', 'hierarchy: Oak Farm, Kansas, USA') + _place(
            KANSAS, 'Kansas', 'hierarchy: Kansas, USA') + ''.join(
            _place(lid, f'Room {i}', f'within: {chain[i - 1]}') for i, lid in enumerate(chain[1:], 1))
        pages = built(places, _claim(1, 'burial', THOMAS, '1901', chain[-1], 'deceased'), linked=True)
        self.assertIn(f'[Oak Farm]({chain[0]}) family here 1901 · 1 person',
                      lines(section(pages[f'places/{KANSAS}.html'])))


class PageCommandTests(unittest.TestCase):

    def update(self, root: Path, out: Path, *ids: str) -> None:
        index_mod.build_index(root, load_fha_yaml(root))
        with unittest.mock.patch.object(site_mod, '_today', return_value='2026-06-15'):
            result = site_mod.run_site(root, out, changed=True, only=site_mod.site_page.Asked(list(ids)))
        self.assertEqual(result['status'], 'ok', result['messages'])

    def test_a_place_moved_elsewhere_leaves_the_page_it_was_on(self) -> None:
        cemetery = PLACES.split(f'- id: {CEMETERY}')[1].split('- id:')[0]
        moves = {
            'by its hierarchy': (PLACES, PLACES.replace(cemetery, cemetery.replace(
                'Fairview Cemetery, Fairview, Breton County, Kansas, USA',
                'Fairview Cemetery, Easton, Washington County, New York, USA')), CEMETERY),
            'by its within': (PLACES, PLACES.replace(
                _place(ELM, '88 Elm St', 'kind: address', f'within: {FAIRVIEW}'),
                _place(ELM, '88 Elm St', 'kind: address', 'restricted: false')), ELM),
        }
        for name, (before, after, lid) in moves.items():
            with self.subTest(name), tempfile.TemporaryDirectory() as tmp:
                self.assertNotEqual(before, after)
                root = Path(tmp)
                out = root / '.cache' / 'site'
                build_archive(root, before)
                first = build_site(root, out)
                self.assertIn(lid, section(first[f'places/{FAIRVIEW}.html'].decode('utf-8')))
                build_archive(root, after)
                self.update(root, out, lid)
                full = build_site(root, root / '.cache' / 'full')
                for up in (USA, KANSAS, FAIRVIEW):
                    rel = f'places/{up}.html'
                    self.assertEqual((out / rel).read_bytes(), full[rel], up)
                self.assertNotIn(lid, section((out / f'places/{FAIRVIEW}.html').read_text(encoding='utf-8')))

    def test_a_page_updated_now_has_the_new_figures_of_places_still_waiting(self) -> None:
        caleb, census, farm = 'p-cccccccccc', 's-cccccccccc', 'l-jjjjjjjjjj'
        places = PLACES + _place(farm, 'Pryor Farm', 'hierarchy: Pryor Farm, Ohio, USA')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out = root / '.cache' / 'site'

            def write(burial: str, year: str) -> None:
                build_archive(root, places, CLAIMS.replace('1901-05-09', burial))
                (root / 'people' / f'pryor__caleb_{caleb}.md').write_text(
                    f'---\nid: {caleb}\nname: Caleb Pryor\nsex: M\nliving: false\ntier: curated\n---\n\n'
                    '# Caleb Pryor\n', encoding='utf-8')
                (root / 'sources' / 'vital-record' / f'pryor-census_{census}.md').write_text(
                    f'---\nid: {census}\ntitle: Pryor census\nsource_type: census\ndate: 1900\n---\n\n'
                    f'# Pryor census\n\n## Claims\n```yaml\n'
                    f'{_claim(50, "residence", caleb, year, farm)}```\n', encoding='utf-8')
            write('1901-05-09', '1870')
            build_site(root, out)
            farm_page = (out / f'places/{farm}.html').read_bytes()
            write('1950-05-09', '1840')
            self.update(root, out, CEMETERY)
            self.assertEqual((out / f'places/{farm}.html').read_bytes(), farm_page)   # still waiting
            self.assertIn(f'[Pryor Farm]({farm}) family here 1840 · 1 person',
                          lines(section((out / f'places/{USA}.html').read_text(encoding='utf-8'))))

    def test_updating_a_cemetery_updates_every_page_that_lists_it(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out = root / '.cache' / 'site'
            build_archive(root)
            build_site(root, out)
            build_archive(root, claims=CLAIMS.replace('1901-05-09', '1950-05-09'))
            index_mod.build_index(root, load_fha_yaml(root))
            result = site_mod.run_site(root, out, changed=True, only=site_mod.site_page.Asked([CEMETERY]))
            self.assertEqual(result['status'], 'ok', result['messages'])
            for lid in (USA, KANSAS, FAIRVIEW):
                text = section((out / 'places' / f'{lid}.html').read_text(encoding='utf-8'))
                self.assertIn('family here 1921 to 1950', text, lid)

    def test_the_index_alone_names_every_page_that_lists_a_place(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            build_archive(root)
            index_mod.build_index(root, load_fha_yaml(root))
            conn = sqlite3.connect(root / '.cache' / 'index.sqlite')
            try:
                files = site_mod.site_changes.pages_naming(conn, [CEMETERY])
            finally:
                conn.close()
            for lid in (USA, KANSAS, FAIRVIEW, CEMETERY):
                self.assertIn(f'places/{lid}.html', files)


class ManyPlacesTests(unittest.TestCase):

    def assert_leads_into(self, places_page: str, link: str, name: str) -> None:
        """`link` (a page's href to the Places list) is a spot inside the
        level called `name`."""
        spot = re.fullmatch(r'\.\./places\.html#(in-[0-9a-f]+)', link).group(1)
        self.assertEqual(places_page.count(f'id="{spot}"'), 1)
        before = places_page[:places_page.index(f'id="{spot}"')]
        names = re.sub(r'<[^>]+>', '', before[before.rindex('class="plevel-name">') + 20:])
        self.assertIn(name, names)

    def test_a_state_of_many_counties_gives_each_a_line_and_a_count(self) -> None:
        places = _place(KANSAS, 'Kansas', 'hierarchy: Kansas, USA') + ''.join(
            _place(f'l-{c:05d}{i:05d}', f'Farm {c:02d}-{i}', f'hierarchy: Farm {c:02d}-{i}, County {c:02d}, Kansas, USA')
            for c in range(1, 21) for i in range(1, 4 if c > 18 else 3))
        pages = built(places, _claim(1, 'residence', THOMAS, '1880', KANSAS), linked=True)
        text = section(pages[f'places/{KANSAS}.html'])
        self.assertNotIn('<h3', text)
        # The two with three places, then the first ten A to Z.
        self.assertEqual(lines(text), [f'County {c:02d} [2 places](places)' for c in range(1, 11)]
                         + [f'County {c} [3 places](places)' for c in (19, 20)] + ['[and 8 more](places)'])
        links = re.findall(r'href="(\.\./places\.html[^"]*)"', text)
        for link, name in zip(links, [f'County {c:02d}' for c in (*range(1, 11), 19, 20)] + ['Kansas']):
            self.assert_leads_into(pages['places.html'], link, name)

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
            text = section(files[f'places/{KANSAS}.html'].decode('utf-8'))
            got = lines(text)
            self.assert_leads_into(files['places.html'].decode('utf-8'), re.search(
                r'<p class="inside-more"><a href="([^"]+)"', text).group(1), 'Breton County')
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
