"""
test_site_restricted_places.py: restricted places on the family site
(SPEC §15 "Restricted places", §19, §21; TOOLING §12).

What the owner gets: a relative's current address can sit in the registry
without the shared site gathering the people around it. A claim there shows
the town it sits in (a record's own wording is still published as written),
and the address has no page, no link, no map pin, no search entry and none of
its coordinates. An address where only living or
private people are recorded is held back with no marker; `restricted: false`
puts back a town the address rule caught by mistake. His own linked preview
keeps every place's page and says why the shared site leaves it out.

The example archive carries both cases inside Fairview: 214 N 5th St, marked
`restricted: true`, where Thomas Hartley (deceased) lived, and 88 Elm St, with
no marker, where only living people are recorded. The reader itself
(`_lib.restricted_places`) is tested on a small in-memory index. Temp copies
only; the committed example archive is never written.
"""

import contextlib
import importlib.util
import io
import json
import re
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import _lib
from index import _DDL as INDEX_DDL

_spec = importlib.util.spec_from_file_location('fha_site_restricted', ROOT / 'tools' / 'site.py')
site = importlib.util.module_from_spec(_spec)
sys.modules['fha_site_restricted'] = site
_spec.loader.exec_module(site)

FAIRVIEW = 'l-7c1a9f4e22'
MARKED = 'l-t5dgrd3rxj'       # 214 N 5th St, restricted: true, Thomas lived there
LIVING_ONLY = 'l-n97978c2y1'  # 88 Elm St, no marker, only living people recorded
EASTON = 'l-hs0wwyd15z'       # Easton, New York, where the 1850 census found Thomas
THOMAS = 'p-de957bcda1'
MARKED_COORDS = ('39.812', '-95.604', '-95.605')
LIVING_COORDS = ('39.795', '-95.591')
THOMAS_SOURCE = 'sources/other/hartley-family-notes_s-fa1234567b.md'
CENSUS_SOURCE = 'sources/census/1880-census-fairview-hartley-household_s-4f5f215e60.md'
BRADFORD_SOURCE ='sources/other/bradford-family-genealogy-notes_s-fc3456789d.md'


def _copy_example(dest: Path) -> Path:
    root = dest / 'archive'
    shutil.copytree(ROOT / 'example-archive', root,
                    ignore=shutil.ignore_patterns('generated', '.cache'))
    return root


def _build(root: Path, out: Path, **mode):
    import index as index_mod
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        index_mod.build_index(root, {})
        res = site.run_site(root, out, **mode)
    assert res['status'] == 'ok', res['messages']
    return res


def _all_text(out: Path) -> str:
    return '\n'.join(p.read_text(encoding='utf-8', errors='replace')
                     for p in sorted(out.rglob('*')) if p.is_file()
                     and p.suffix in ('.html', '.js', '.json'))


def _add_places(root: Path, yaml_text: str) -> None:
    path = root / 'places' / 'places.yaml'
    path.write_text(path.read_text(encoding='utf-8').rstrip('\n') + '\n' + yaml_text,
                    encoding='utf-8', newline='')


def _add_claim(root: Path, source_rel: str, claim_yaml: str) -> None:
    path = root / source_rel
    text = path.read_text(encoding='utf-8')
    head, sep, tail = text.rpartition('```\n\n## Notes')
    assert sep, f'{source_rel} has no claims block to add to'
    path.write_text(head + '\n' + claim_yaml + sep + tail, encoding='utf-8', newline='')


class SharedBuildTests(unittest.TestCase):
    """One shared build of the example archive, read by every test."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        tmp = Path(cls._tmp.name)
        cls.root = _copy_example(tmp)
        cls.out = tmp / 'site'
        cls.result = _build(cls.root, cls.out)
        cls.text = _all_text(cls.out)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_neither_address_has_a_page_or_a_link_or_a_search_entry(self):
        for lid in (MARKED, LIVING_ONLY):
            self.assertFalse((self.out / 'places' / f'{lid}.html').exists(), lid)
            self.assertNotIn(lid, self.text)
        search = (self.out / 'data' / 'search-data.js').read_text(encoding='utf-8')
        self.assertNotIn('214 N 5th St', search)
        self.assertNotIn('88 Elm St', search)
        self.assertTrue((self.out / 'places' / f'{FAIRVIEW}.html').exists())

    def test_no_coordinate_of_either_address_reaches_the_output(self):
        for coord in MARKED_COORDS + LIVING_COORDS:
            self.assertNotIn(coord, self.text)

    def test_the_residents_pin_is_on_fairview(self):
        page = (self.out / 'map.html').read_text(encoding='utf-8')
        data = json.loads(re.search(
            r'<script type="application/json" id="fha-map-data">(.*?)</script>', page, re.S).group(1))
        self.assertEqual(sorted(p['id'] for p in data['places']), sorted([EASTON, FAIRVIEW]))
        self.assertEqual([p['id'] for p in data.get('unmapped', [])], [])

    def test_the_deceased_residents_claim_keeps_its_words_and_names_the_town(self):
        # The claim's wording is the owner's and prints as written; its
        # place is the restricted house, which shows as Fairview (SPEC 15).
        # The timeline gives the fact in its own words, one row per fact
        # (TOOLING §12, "Life at a glance: one row per fact"), and this
        # home is already his Fairview box; the record's words are in
        # Records, under what the record says, with the town as its place.
        page = (self.out / 'persons' / f'{THOMAS}.html').read_text(encoding='utf-8')
        line = next(ln for ln in page.splitlines() if '214 North 5th Street' in ln)
        said = re.search(r'<li class="says-[^"]*">(?:(?!</li>).)*214 North 5th Street.*?</li>',
                         line).group(0)
        self.assertIn('lived at 214 North 5th Street from about 1885', said)
        self.assertIn(f'<small><a href="../places/{FAIRVIEW}.html">Fairview</a></small>', said)
        self.assertNotIn(MARKED, page)
        self.assertNotIn('214 N 5th St', page)        # the house's registry name
        self.assertNotIn('Fairview, Kansas', line)   # the house's written place_text

    def test_fairview_lists_neither_address_and_labels_the_row_at_fairview(self):
        page = (self.out / 'places' / f'{FAIRVIEW}.html').read_text(encoding='utf-8')
        self.assertIn('214 North 5th Street', page)       # the claim's own words
        self.assertNotIn('214 N 5th St', page)            # the registry name: no "at" label
        self.assertNotIn('88 Elm', page)                  # a living person's claim: not shown

    def test_the_run_names_the_address_held_back_with_no_marker(self):
        notes = ' '.join(self.result['notes'] or [])
        self.assertIn('1 place(s) have no page on the shared site', notes)
        self.assertIn('88 Elm St', notes)
        self.assertNotIn('214 N 5th St', notes)           # marked, not derived
        self.assertIn('restricted: false', notes)
        self.assertFalse(any('88 Elm' in m for m in self.result['messages']))  # never a warning


class LinkedPreviewTests(unittest.TestCase):
    """The owner's own preview keeps both pages and says why."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        tmp = Path(cls._tmp.name)
        cls.root = _copy_example(tmp)
        cls.out = tmp / 'site'
        _build(cls.root, cls.out, linked=True)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_both_addresses_keep_a_page_marked_with_the_reason(self):
        marked = (self.out / 'places' / f'{MARKED}.html').read_text(encoding='utf-8')
        self.assertIn('Not on the shared site.', marked)
        self.assertIn('marked restricted', marked)
        living = (self.out / 'places' / f'{LIVING_ONLY}.html').read_text(encoding='utf-8')
        self.assertIn('Not on the shared site.', living)
        self.assertIn('Nothing recorded here would be published', living)
        self.assertIn('restricted: false', living)
        fairview = (self.out / 'places' / f'{FAIRVIEW}.html').read_text(encoding='utf-8')
        self.assertNotIn('Not on the shared site.', fairview)
        self.assertIn(f'{MARKED}.html', fairview)         # the preview links what it shows


class ChangedArchiveTests(unittest.TestCase):
    """One build per change to a fresh copy of the example archive."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.root = _copy_example(self.tmp)
        self.out = self.tmp / 'site'

    def tearDown(self):
        self._tmp.cleanup()

    def test_a_place_inside_the_marked_address_has_no_page_and_no_pin(self):
        _add_places(self.root, '- id: l-b0000000ba\n  name: The back garden\n'
                               f'  within: {MARKED}\n  coords: [39.8166, -95.6077]\n')
        _add_claim(self.root, THOMAS_SOURCE, (
            '- value: Thomas Edward Hartley planted the back garden in 1890\n'
            '  id: c-b0000000ba\n  place: l-b0000000ba\n  type: residence\n'
            '  persons:\n    - "[[p-de957bcda1|Thomas Edward Hartley]]"\n'
            '  date: 1890\n  status: accepted\n  reviewed: 2026-12-02\n'
            '  roles:\n    subject: p-de957bcda1\n'))
        _build(self.root, self.out)
        text = _all_text(self.out)
        self.assertFalse((self.out / 'places' / 'l-b0000000ba.html').exists())
        self.assertNotIn('l-b0000000ba', text)
        self.assertNotIn('39.816', text)
        self.assertIn('planted the back garden', text)

    def test_a_dead_residents_claim_gives_the_living_only_address_its_page(self):
        _add_claim(self.root, THOMAS_SOURCE, (
            '- value: Thomas Edward Hartley boarded at 88 Elm Street in 1870\n'
            f'  id: c-b0000000bb\n  place: {LIVING_ONLY}\n  type: residence\n'
            '  persons:\n    - "[[p-de957bcda1|Thomas Edward Hartley]]"\n'
            '  date: 1870\n  status: accepted\n  reviewed: 2026-12-02\n'
            '  roles:\n    subject: p-de957bcda1\n'))
        res = _build(self.root, self.out)
        self.assertTrue((self.out / 'places' / f'{LIVING_ONLY}.html').exists())
        self.assertFalse((self.out / 'places' / f'{MARKED}.html').exists())
        self.assertNotIn('88 Elm St', ' '.join(res['notes'] or []))

    def test_a_living_cousins_claim_in_a_published_source_does_not_give_the_address_a_page(self):
        # The 1880 census keeps its page for Thomas (dead) even though it
        # names living Alex in his household. Alex's own address claim in the
        # same census must not put his house on the site.
        _add_places(self.root, f'- id: l-b0000000c2\n  name: Oak Street house\n'
                               f'  within: {FAIRVIEW}\n  coords: [39.7222, -95.4222]\n')
        _add_claim(self.root, CENSUS_SOURCE, (
            '- value: Thomas Edward Hartley household, with Alex James Bradford\n'
            f'  id: c-b0000000d1\n  place: {FAIRVIEW}\n  type: census\n'
            '  persons:\n    - "[[p-de957bcda1|Thomas Edward Hartley]]"\n'
            '    - "[[p-0a1b2c3d4e|Alex James Bradford]]"\n'
            '  date: 1880\n  status: accepted\n  reviewed: 2026-12-02\n'
            '  roles:\n    head: p-de957bcda1\n    household_member: p-0a1b2c3d4e\n'))
        _add_claim(self.root, CENSUS_SOURCE, (
            '- value: Alex James Bradford lives on Oak Street\n'
            '  id: c-b0000000d2\n  place: l-b0000000c2\n  type: residence\n'
            '  persons:\n    - "[[p-0a1b2c3d4e|Alex James Bradford]]"\n'
            '  date: 2020\n  status: accepted\n  reviewed: 2026-12-02\n'
            '  roles:\n    subject: p-0a1b2c3d4e\n'))
        res = _build(self.root, self.out)
        self.assertTrue((self.out / 'sources' / 's-4f5f215e60.html').exists())  # census publishes
        self.assertFalse((self.out / 'places' / 'l-b0000000c2.html').exists())
        text = _all_text(self.out)
        self.assertNotIn('l-b0000000c2', text)
        self.assertNotIn('39.7222', text)
        self.assertIn('Oak Street house', ' '.join(res['notes'] or []))

    def test_an_empty_church_is_not_said_to_hold_living_people(self):
        _add_places(self.root, f'- id: l-b0000000bf\n  name: Fairview Chapel\n  within: {FAIRVIEW}\n')
        res = _build(self.root, self.out)
        self.assertFalse((self.out / 'places' / 'l-b0000000bf.html').exists())
        notes = ' '.join(res['notes'] or [])
        self.assertIn('Fairview Chapel', notes)
        self.assertNotIn('because only living', notes)     # not a claim about who is there
        self.assertIn('or nothing yet', notes)
        self.assertIn('a church', notes)

    def test_restricted_false_keeps_a_leaf_place_with_only_living_people(self):
        path = self.root / 'places' / 'places.yaml'
        text = path.read_text(encoding='utf-8')
        old = '  name: 88 Elm St\n'
        self.assertIn(old, text)
        path.write_text(text.replace(old, old + '  restricted: false\n'),
                        encoding='utf-8', newline='')
        res = _build(self.root, self.out)
        self.assertTrue((self.out / 'places' / f'{LIVING_ONLY}.html').exists())
        self.assertFalse(any('no page on the shared site' in n for n in res['notes'] or []))

    def test_a_town_where_only_living_people_are_recorded_keeps_its_page(self):
        _add_places(self.root, f'- id: l-b0000000bc\n  name: Elmwood\n  within: {FAIRVIEW}\n'
                               '- id: l-b0000000bd\n  name: Elmwood Farm\n'
                               '  within: l-b0000000bc\n')
        _add_claim(self.root, BRADFORD_SOURCE, (
            '- value: Alex James Bradford lived in Elmwood\n'
            '  id: c-b0000000bc\n  place: l-b0000000bc\n  type: residence\n'
            '  persons:\n    - "[[p-0a1b2c3d4e|Alex James Bradford]]"\n'
            '  date: 1990\n  status: accepted\n  reviewed: 2026-12-02\n'
            '  roles:\n    subject: p-0a1b2c3d4e\n'))
        _build(self.root, self.out)
        self.assertTrue((self.out / 'places' / 'l-b0000000bc.html').exists())
        # The farm inside it has nothing tied to it at all: an empty address.
        self.assertFalse((self.out / 'places' / 'l-b0000000bd.html').exists())


class ReaderTests(unittest.TestCase):
    """`_lib.restricted_places` on a small index: one rule, every reason."""

    def setUp(self):
        self.conn = sqlite3.connect(':memory:')
        self.conn.executescript(INDEX_DDL)

    def tearDown(self):
        self.conn.close()

    def place(self, lid, within=None, restricted=None):
        self.conn.execute('INSERT INTO places(id, name, within, restricted) VALUES (?,?,?,?)',
                          (lid, lid, within, restricted))

    def claim(self, cid, lid, sid='s-none'):
        self.conn.execute('INSERT INTO claims(id, type, value, place_id, source_id, status) '
                          "VALUES (?, 'residence', 'lived here', ?, ?, 'accepted')", (cid, lid, sid))

    def read(self, publishes=(), sources=()):
        return _lib.restricted_places(self.conn, claim_publishes=set(publishes).__contains__,
                                      source_publishes=set(sources).__contains__)

    def test_marker_inheritance_and_the_address_rule(self):
        self.place('l-town000001')
        self.place('l-house00001', 'l-town000001', 'true')
        self.place('l-room000001', 'l-house00001')
        self.place('l-shop000001', 'l-town000001', 'by-request')
        self.place('l-empty00001', 'l-town000001')
        self.place('l-pub0000001', 'l-town000001')
        self.claim('c-a', 'l-pub0000001')
        self.place('l-city000001', 'l-town000001', 'false')
        got = self.read(publishes={'c-a'})
        self.assertEqual(got['l-house00001'], _lib.PlaceRestriction(_lib.PLACE_MARKED, 'l-house00001'))
        self.assertEqual(got['l-room000001'], _lib.PlaceRestriction(_lib.PLACE_INHERITED, 'l-house00001'))
        self.assertEqual(got['l-shop000001'].reason, _lib.PLACE_MARKED)
        self.assertEqual(got['l-empty00001'].reason, _lib.PLACE_DERIVED)
        for public in ('l-town000001', 'l-pub0000001', 'l-city000001'):
            self.assertNotIn(public, got)

    def test_a_source_naming_the_address_in_places_keeps_it_public(self):
        self.place('l-town000001')
        self.place('l-house00001', 'l-town000001')
        self.claim('c-a', 'l-house00001', 's-living')
        self.conn.execute("INSERT INTO source_places VALUES ('s-public', 'l-house00001')")
        self.assertEqual(self.read()['l-house00001'].reason, _lib.PLACE_DERIVED)
        self.assertNotIn('l-house00001', self.read(sources={'s-public'}))
        # Only the people matter: a source that publishes for other people
        # does not make an address public through a claim that is withheld.
        self.assertEqual(self.read(sources={'s-living'})['l-house00001'].reason,
                         _lib.PLACE_DERIVED)

    def test_a_place_holding_another_is_never_caught_by_the_address_rule(self):
        self.place('l-state00001')
        self.place('l-town000001', 'l-state00001')
        self.place('l-house00001', 'l-town000001', 'false')
        self.assertEqual(self.read(), {})

    def test_the_marker_text_tells_false_from_missing(self):
        self.assertIsNone(_lib.place_marker_text(None))
        self.assertIsNone(_lib.place_marker_text('  '))
        self.assertEqual(_lib.place_marker_text(False), 'false')
        self.assertEqual(_lib.place_marker_text(True), 'true')
        self.assertFalse(_lib.place_marker_withholds('false'))
        self.assertFalse(_lib.place_marker_withholds(None))
        self.assertTrue(_lib.place_marker_withholds('by-request'))


class IndexColumnTests(unittest.TestCase):
    """`fha index` keeps the registry's `restricted:` value as written."""

    def test_true_false_and_missing_are_three_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = _copy_example(Path(tmp))
            path = root / 'places' / 'places.yaml'
            text = path.read_text(encoding='utf-8')
            path.write_text(text.replace('  name: 88 Elm St\n', '  name: 88 Elm St\n  restricted: false\n'),
                            encoding='utf-8', newline='')
            import index as index_mod
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                index_mod.build_index(root, {})
            conn = sqlite3.connect(str(root / '.cache' / 'index.sqlite'))
            try:
                got = dict(conn.execute('SELECT id, restricted FROM places'))
            finally:
                conn.close()
        self.assertEqual(got, {FAIRVIEW: None, MARKED: 'true', LIVING_ONLY: 'false',
                               EASTON: None})


if __name__ == '__main__':
    unittest.main()
