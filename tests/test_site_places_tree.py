"""The Places list as a tree (TOOLING §12, "Indexes"): a reader starts with
the countries and opens a state, a county and a town to reach the cemetery
or the street in it, with no script, and every level says how many places
and people are inside it and the family's years there.

What must hold: levels follow each place's whole trail; a level is a link
only when it is a place with a page; people are counted once per level; a
level holding nothing but the next shares its line; countries and states go
by people, everything smaller A to Z, "Other places" last; a place the
shared site holds back is in no level and no count, and living people are
never counted. In the browser, a search, a kind or a sort shows one flat
list in the tree's place, and paper shows every level.
"""

import random
import re
import shutil
import sys
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import test_site_indexes as idx   # noqa: E402  (its fixture helpers)

site = idx.site
CHROME = idx.CHROME
THOMAS, MARGARET, EDITH, LIVE = idx.THOMAS, idx.MARGARET, idx.EDITH, idx.LIVE

# Every place but the first two has somebody at it:
# (id, name, hierarchy, kind, [(person, year)]).
PLACES = (
    ('l-0000000001', 'Kansas', 'Kansas, USA', 'state', []),
    ('l-0000000002', 'Canada', 'Canada', 'country', []),
    ('l-0000000003', 'Fairview', 'Fairview, Breton County, Kansas, USA', 'town',
     [(THOMAS, '1866'), (MARGARET, '1871')]),
    ('l-0000000004', 'Fairview Cemetery', 'Fairview Cemetery, Fairview, Breton County, Kansas, USA',
     'cemetery', [(THOMAS, '1910')]),
    ('l-0000000005', 'Millbrook', 'Millbrook, Ash County, Kansas, USA', 'town', [(THOMAS, '1849')]),
    ('l-0000000006', 'Ashton', 'Ashton, Ash County, Kansas, USA', 'town', [(EDITH, '1890')]),
    ('l-0000000007', 'Easton', 'Easton, Washington County, New York, USA', 'town', [(THOMAS, '1845')]),
    ('l-0000000008', 'Ottawa', 'Ottawa, Ontario, Canada', 'town', [(EDITH, '1901')]),
    ('l-0000000009', 'Hartley Farm', '', 'farm', [(EDITH, '1880')]),
)


class _Tree(idx._Indexes):
    def seed(self, places=PLACES):
        """Thomas, Margaret and Edith (deceased) and Walter (living), with a
        residence claim for each person at each place."""
        self.config(f'root_person: {THOMAS}\n')
        self.seed_couple()
        self.person(EDITH, 'Edith Louise Hartley')
        self.person(LIVE, 'Walter Livesey', living='true', sex='M')
        self.source('s-cccccccccc', 'Hartley family Bible', date='1880')
        self.n = 0
        for lid, name, hierarchy, kind, people in places:
            self.add(lid, name, hierarchy, kind=kind, people=people)

    def add(self, lid, name, hierarchy='', *, kind=None, within=None, restricted=None, people=(), alts=()):
        self.conn.execute(
            'INSERT INTO places(id, name, hierarchy, kind, within, restricted) VALUES (?,?,?,?,?,?)',
            (lid, name, hierarchy, kind, within, restricted))
        self.conn.executemany('INSERT INTO place_names(place_id, alt_name) VALUES (?,?)',
                              [(lid, alt) for alt in alts])
        for pid, year in people:
            self.n += 1
            cid = f'c-{self.n:010d}'
            self.claim(cid, 's-cccccccccc', 'residence', year, [pid])
            self.conn.execute('UPDATE claims SET place_id = ? WHERE id = ?', (lid, cid))

    def tree(self, **kw) -> idx._PlaceTree:
        self.build(**kw)
        return idx._PlaceTree(((kw.get('out') or self.out) / 'places.html').read_text(encoding='utf-8'))

    @staticmethod
    def level(tree, *path) -> dict:
        """The level reached by the names on each line, outermost first."""
        items = tree.items
        for names in path:
            found = next(i for i in items if 'names' in i and ' › '.join(i['names']) == names)
            items = found['items']
        return found


class TreeTests(_Tree):
    def test_places_nest_as_deep_as_their_trails_in_the_order_of_the_rule(self):
        self.seed()
        tree = self.tree()
        # USA (3 people) before Canada (1); Kansas (3) before New York (1);
        # below a state A to Z; one line where a level holds only the next.
        self.assertEqual(idx._outline(tree.items), [
            ['USA', [
                ['Kansas', [
                    ['Ash County', ['Ashton', 'Millbrook']],
                    ['Breton County › Fairview', ['Fairview Cemetery']]]],
                ['New York › Washington County', ['Easton']]]],
            ['Canada › Ontario', ['Ottawa']],
            ['Other places', ['Hartley Farm']]])
        # Each place with a page is there once, as a row or as a level.
        links = re.findall(r'<a href="places/(l-\d+)\.html"', re.search(
            r'<div class="place-tree.*?</div>', self.text('places.html'), re.S).group(0))
        self.assertEqual(sorted(links), sorted(set(links)))
        self.assertEqual(len(links), len(tree.places))

    def test_a_level_is_a_link_only_when_the_place_has_a_page(self):
        self.seed()
        tree = self.tree()
        self.assertEqual(self.level(tree, 'USA')['links'], [])
        self.assertEqual(self.level(tree, 'USA', 'Kansas')['links'], ['Kansas'])
        self.assertEqual(self.level(tree, 'USA', 'Kansas', 'Ash County')['links'], [])
        self.assertEqual(self.level(tree, 'USA', 'Kansas', 'Breton County › Fairview')['links'], ['Fairview'])

    def test_a_level_adds_up_what_is_inside_it_and_counts_a_person_once(self):
        self.seed()
        tree = self.tree()
        # Thomas is at Fairview, its cemetery and Millbrook: one person.
        # Kansas's own page is the level, not one of the places inside it.
        self.assertEqual(self.level(tree, 'USA', 'Kansas')['line'], '4 places · 3 people · 1849 to 1910')
        self.assertEqual(self.level(tree, 'USA', 'Kansas', 'Ash County')['line'],
                         '2 places · 2 people · 1849 to 1890')
        self.assertEqual(self.level(tree, 'USA')['line'], '6 places · 3 people · 1845 to 1910')
        # One place, one person, one year: no plural and no span.
        self.assertEqual(self.level(tree, 'Canada › Ontario')['line'], '1 place · 1 person · 1901')

    def test_a_row_leaves_out_where_it_is_and_keeps_its_kind_and_years(self):
        self.seed()
        tree = self.tree()
        row = self.level(tree, 'USA', 'Kansas', 'Ash County')['items'][1]
        self.assertEqual(row['text'], 'Millbrook Town · family here 1849 1 person · 1 record')
        # The flat list a search shows has no levels over it, so it says where.
        self.assertEqual(row['attrs']['data-line'], 'Town · Ash County, Kansas · family here 1849')

    def test_living_people_are_never_counted(self):
        self.seed()
        self.add('l-000000000a', 'Riverton', 'Riverton, Ash County, Kansas, USA', kind='town',
                 people=[(LIVE, '1990')])
        # Riverton is a place on the site; Walter and his 1990 are not.
        tree = self.tree()
        self.assertEqual(self.level(tree, 'USA', 'Kansas', 'Ash County')['line'],
                         '3 places · 2 people · 1849 to 1890')
        self.assertNotIn('Livesey', self.text('places.html'))

    def test_one_country_written_two_ways_is_one_level(self):
        self.seed()
        self.add('l-000000000b', 'Salem', 'Salem, Kansas, United States', kind='town',
                 people=[(THOMAS, '1870')])
        tree = self.tree()
        self.assertEqual([i['names'][0] for i in tree.items], ['USA', 'Canada', 'Other places'])
        self.assertIn('Salem', idx._outline(self.level(tree, 'USA', 'Kansas')['items']))

    def test_a_town_registered_under_a_longer_name_holds_the_places_in_it(self):
        self.seed()
        self.add('l-000000000c', 'New York City', 'New York, New York, USA', kind='town',
                 people=[(MARGARET, '1880')], alts=['New York'])
        self.add('l-000000000d', 'Trinity Church', 'Trinity Church, New York, New York, USA', kind='church',
                 people=[(MARGARET, '1880')])
        tree = self.tree()
        self.assertEqual(idx._outline(self.level(tree, 'USA', 'New York')['items']),
                         [['New York City', ['Trinity Church']], ['Washington County', ['Easton']]])

    def test_two_places_with_one_path_are_two_rows_and_neither_takes_the_level(self):
        self.seed()
        self.add('l-000000000e', 'Millbrook', 'Millbrook, Ash County, Kansas, USA', kind='township',
                 people=[(EDITH, '1880')])
        self.add('l-000000000f', 'Grace Church', 'Grace Church, Millbrook, Ash County, Kansas, USA',
                 kind='church', people=[(EDITH, '1880')])
        ash = self.level(self.tree(), 'USA', 'Kansas', 'Ash County')
        self.assertEqual(idx._outline(ash['items']),
                         ['Ashton', ['Millbrook', ['Grace Church']], 'Millbrook', 'Millbrook'])
        self.assertEqual(ash['items'][1]['links'], [])

    def test_a_place_within_a_registered_one_sits_in_it(self):
        self.seed()
        self.add('l-000000000g', 'Grace Church', within='l-0000000003', kind='church',
                 people=[(MARGARET, '1880')])
        fairview = self.level(self.tree(), 'USA', 'Kansas', 'Breton County › Fairview')
        self.assertEqual(idx._outline(fairview['items']), ['Fairview Cemetery', 'Grace Church'])

    def test_a_private_address_is_in_no_level_and_no_count_of_the_shared_site(self):
        self.seed()
        self.add('l-000000000h', '9 Hidden Lane', '9 Hidden Lane, Millbrook, Ash County, Kansas, USA',
                 restricted='true', people=[(MARGARET, '1950')])
        self.add('l-000000000j', 'Family Cemetery',
                 'Family Cemetery, 9 Hidden Lane, Millbrook, Ash County, Kansas, USA',
                 kind='cemetery', people=[(EDITH, '1880')])
        shared = self.tree()
        page = self.text('places.html')
        self.assertNotIn('Hidden Lane', page)
        self.assertNotIn('l-000000000h', page)
        ash = self.level(shared, 'USA', 'Kansas', 'Ash County')
        self.assertEqual(idx._outline(ash['items']), ['Ashton', ['Millbrook', ['Family Cemetery']]])
        # Not even by a number: Margaret's 1950 there adds no place, person or year.
        self.assertEqual(ash['line'], '3 places · 2 people · 1849 to 1890')
        preview = self.tree(linked=True, out=self.root / '.cache' / 'linked')
        ash = self.level(preview, 'USA', 'Kansas', 'Ash County')
        self.assertEqual(idx._outline(ash['items']),
                         ['Ashton', ['Millbrook › 9 Hidden Lane', ['Family Cemetery']]])
        self.assertEqual(ash['line'], '4 places · 3 people · 1849 to 1950')

    def test_a_hierarchy_that_leaves_out_the_place_itself_is_all_above_it(self):
        self.seed()
        # No "Riverton" and no "Oak Cemetery" at the front of either.
        self.add('l-000000000k', 'Riverton', 'Ash County, Kansas, USA', kind='town', people=[(EDITH, '1880')])
        self.add('l-000000000m', 'Oak Cemetery', 'Fairview, Breton County, Kansas, USA', kind='cemetery',
                 people=[(EDITH, '1880')])
        tree = self.tree()
        kansas = self.level(tree, 'USA', 'Kansas')
        self.assertEqual(idx._outline(kansas['items']), [
            ['Ash County', ['Ashton', 'Millbrook', 'Riverton']],
            ['Breton County › Fairview', ['Fairview Cemetery', 'Oak Cemetery']]])
        self.assertEqual(self.level(tree, 'USA', 'Kansas', 'Breton County › Fairview')['links'],
                         ['Fairview'])

    def test_a_hierarchy_that_opens_with_a_place_no_other_trail_names_puts_no_new_name_on_the_page(self):
        self.seed()
        # A cemetery written as at a street address: the address is in no
        # other trail, so the tree gives it no level.
        self.add('l-000000000j', 'Family Cemetery', '9 Hidden Lane, Millbrook, Ash County, Kansas, USA',
                 kind='cemetery', people=[(EDITH, '1880')])
        ash = self.level(self.tree(), 'USA', 'Kansas', 'Ash County')
        self.assertEqual(idx._outline(ash['items']), ['Ashton', ['Millbrook', ['Family Cemetery']]])
        self.assertNotIn('Hidden Lane', self.text('places.html'))

    def test_the_tree_shows_only_words_the_trails_give(self):
        """Whatever the registry, every word in a heading, a row or a data-
        attribute of the shared Places page is a place's own name or kind, or
        a word `_place_where` gives for a place with a page: grouping levels
        never puts back what the shared site leaves out."""
        lane = '9 Hidden Lane, Millbrook, Ash County, Kansas'
        shapes = {
            'country spelling': (('9 Hidden Lane', f'{lane}, USA', None, None, ()),
                                 f'Family Cemetery, {lane}, United States'),
            'same spelling': (('9 Hidden Lane', f'{lane}, USA', None, None, ()), f'Family Cemetery, {lane}, USA'),
            'curly apostrophe': (("O'Hara Farm", "O'Hara Farm, Millbrook, Ash County, Kansas, USA", None, None, ()),
                                 'Family Cemetery, O\u2019Hara Farm, Millbrook, Ash County, Kansas, USA'),
            'named house': (('Hartley Home', f'{lane}, USA', None, None, ()), f'Family Cemetery, {lane}, USA'),
            'alt name': (('Hartley Home', '', 'l-0000000005', None, ('9 Hidden Lane',)),
                         f'Family Cemetery, {lane}, USA'),
            'alt name of a parish': (('Alderton Parish', 'Alderton Parish, Ash County, Kansas, USA', None, None,
                                      ('Alderton',)), 'Family Cemetery, Alderton, Ash County, Kansas, USA'),
            'farm named as its county': (('Ash', 'Ash, Kansas, USA', None, 'farm', ()),
                                         'Family Cemetery, Millbrook, Ash County, Kansas, USA'),
            'held county': (('Ash County', 'Ash County, Kansas, USA', None, 'county', ()),
                            'Family Cemetery, Millbrook, Ash County, Kansas, USA'),
            'town of Holland': (('9 Hidden Lane', '', 'l-000000000s', None, ()),
                                'Family Cemetery, 9 Hidden Lane, Holland'),
            'state of Puerto Rico': (('9 Hidden Lane', '', 'l-000000000v', None, ()),
                                     'Family Cemetery, 9 Hidden Lane, Puerto Rico'),
            'only what is above': (('9 Hidden Lane', f'{lane}, USA', None, None, ()), f'{lane}, USA'),
        }
        self.seed()
        self.add('l-000000000s', 'Holland', kind='town', people=[(EDITH, '1880')])
        self.add('l-000000000v', 'Puerto Rico', kind='state', people=[(EDITH, '1880')])
        where = site._SiteBuilder._place_where
        for shape, ((name, hierarchy, within, kind, alts), cemetery) in shapes.items():
            with self.subTest(shape=shape):
                for table, column in (('places', 'id'), ('place_names', 'place_id')):
                    self.conn.execute(f"DELETE FROM {table} WHERE {column} IN ('l-000000000h', 'l-000000000j')")
                self.add('l-000000000h', name, hierarchy, within=within, kind=kind, restricted='true', alts=alts)
                self.add('l-000000000j', 'Family Cemetery', cemetery, kind='cemetery')
                given = set()

                def seen(builder, lid):
                    words = where(builder, lid)
                    if lid in builder.place_pages:
                        given.update(words)
                    return words
                with unittest.mock.patch.object(site._SiteBuilder, '_place_where', seen):
                    tree = self.tree()
                own = {p[1] for p in PLACES} | {'Holland', 'Puerto Rico', 'Family Cemetery'}
                self.assertNotIn('l-000000000h', self.text('places.html'))

                def check(items):
                    for it in items:
                        if 'names' in it:
                            self.assertLessEqual(set(it['names']), given | own | {'Other places'})
                            check(it['items'])
                check(tree.items)
                for place in tree.places.values():
                    words = place['data-line'].split(' · ')
                    for part in words:
                        if re.match(r'family here ', part) or part.lower() in {p[3] for p in PLACES}:
                            continue
                        self.assertLessEqual(set(part.split(', ')), given)
                    text = place['data-text']
                    for word in sorted(given | own | {p[3] for p in PLACES}, key=len, reverse=True):
                        text = re.sub(rf'(?i)(?<!\S){re.escape(word)}(?!\S)', ' ', text)
                    self.assertEqual(text.split(), [])

    def test_a_name_with_its_state_is_still_the_place_its_hierarchy_opens_with(self):
        self.seed()
        self.add('l-000000000n', 'Riverton, Kansas', 'Riverton, Ash County, Kansas, USA', kind='town',
                 people=[(EDITH, '1880')])
        self.add('l-000000000p', 'Grace Church', 'Grace Church, Riverton, Ash County, Kansas, USA', kind='church',
                 people=[(EDITH, '1880')])
        ash = self.level(self.tree(), 'USA', 'Kansas', 'Ash County')
        self.assertEqual(idx._outline(ash['items']),
                         ['Ashton', 'Millbrook', ['Riverton, Kansas', ['Grace Church']]])

    def test_a_private_place_spelled_like_a_country_does_not_take_the_country_away(self):
        self.seed()
        self.add('l-000000000s', 'Holland', kind='farm', restricted='true', people=[(MARGARET, '1950')])
        self.add('l-000000000t', 'Leiden', 'Leiden, South Holland, Netherlands', kind='town',
                 people=[(EDITH, '1880')])
        self.assertEqual(idx._outline(self.level(self.tree(), 'Netherlands › South Holland')['items']), ['Leiden'])

    def test_a_town_spelled_like_a_country_holds_the_places_written_in_it(self):
        self.seed()
        self.add('l-000000000s', 'Holland', kind='town', people=[(EDITH, '1880')])
        self.add('l-000000000u', 'Grace Church', 'Grace Church, Holland', kind='church', people=[(EDITH, '1880')])
        self.add('l-000000000v', 'Puerto Rico', kind='state', people=[(EDITH, '1880')])
        self.add('l-000000000w', 'Ponce', 'Ponce, Puerto Rico', kind='town', people=[(EDITH, '1880')])
        self.add('l-000000000t', 'Leiden', 'Leiden, South Holland, Netherlands', kind='town',
                 people=[(EDITH, '1880')])
        tree = self.tree()
        for name, inside in (('Holland', 'Grace Church'), ('Puerto Rico', 'Ponce')):
            self.assertEqual(self.level(tree, name)['links'], [name])
            self.assertEqual(idx._outline(self.level(tree, name)['items']), [inside])

    def test_a_place_page_cites_the_place_when_its_hierarchy_leaves_it_out(self):
        self.seed()
        self.add('l-000000000k', 'Riverton', 'Ash County, Kansas, USA', kind='town', people=[(EDITH, '1880')])
        self.build()
        page = self.text('places/l-000000000k.html')
        self.assertIn('Riverton, Ash County, Kansas, USA.', page)
        self.assertIn('Fairview, Breton County, Kansas, USA.', self.text('places/l-0000000003.html'))

    def test_a_place_spelled_another_way_in_its_hierarchy_is_cited_once(self):
        self.seed()
        self.add('l-000000000k', 'St. Louis', 'Saint Louis, Ash County, Kansas, USA', kind='town',
                 people=[(EDITH, '1880')])
        self.build()
        page = self.text('places/l-000000000k.html')
        self.assertIn('Saint Louis, Ash County, Kansas, USA.', page)
        self.assertNotIn('St. Louis, Saint Louis', page)

    def test_a_town_that_shares_a_countrys_name_is_not_the_country(self):
        self.seed()
        self.add('l-000000000s', 'Holland', people=[(EDITH, '1880')])
        self.add('l-000000000t', 'Leiden', 'Leiden, South Holland, Netherlands', kind='town',
                 people=[(EDITH, '1880')])
        self.add('l-000000000u', 'Grace Church', within='l-000000000s', kind='church', people=[(EDITH, '1880')])
        tree = self.tree()
        self.assertEqual(idx._outline([self.level(tree, 'Netherlands › South Holland'),
                                       self.level(tree, 'Holland')]),
                         [['Netherlands › South Holland', ['Leiden']], ['Holland', ['Grace Church']]])

    def test_a_country_with_no_kind_is_the_level_however_it_is_written(self):
        self.seed()
        self.add('l-000000000b', 'Salem', 'Salem, Kansas, United States', kind='town',
                 people=[(THOMAS, '1870')])
        for name, hierarchy, kind in (('USA', '', None), ('U.S.A.', 'U.S.A.', None),
                                      ('United States', '', 'country'), ('United States', 'USA', None)):
            with self.subTest(name=name, hierarchy=hierarchy, kind=kind):
                self.conn.execute('DELETE FROM places WHERE id = ?', ('l-000000000v',))
                self.add('l-000000000v', name, hierarchy, kind=kind)
                tree = self.tree()
                self.assertEqual([i['names'][0] for i in tree.items], [name, 'Canada', 'Other places'])
                self.assertEqual(self.level(tree, name)['links'], [name])

    def test_a_place_straight_under_a_county_sits_beside_its_towns(self):
        self.seed()
        self.add('l-000000000w', 'Prairie School', 'Prairie School, Ash County, Kansas, USA', kind='school',
                 people=[(EDITH, '1899')])
        ash = self.level(self.tree(), 'USA', 'Kansas', 'Ash County')
        self.assertEqual(idx._outline(ash['items']), ['Ashton', 'Millbrook', 'Prairie School'])

    def test_places_within_each_other_are_each_there_once(self):
        self.seed()
        self.add('l-000000000x', 'North Mill', within='l-000000000y', kind='mill', people=[(EDITH, '1880')])
        self.add('l-000000000y', 'South Mill', within='l-000000000x', kind='mill', people=[(EDITH, '1880')])
        self.tree()
        page = self.text('places.html')
        for lid in ('l-000000000x', 'l-000000000y'):
            self.assertEqual(page.count(f'href="places/{lid}.html"'), 1)

    def test_a_name_with_markup_in_it_is_only_words(self):
        self.seed()
        self.add('l-000000000z', '<b>Mill</b> & Sons', '<b>Mill</b> & Sons, <i>Oak</i> Township, Kansas, USA',
                 kind='mill', people=[(EDITH, '1880')])
        tree = self.tree()
        page = self.text('places.html')
        self.assertNotIn('<b>Mill', page)
        self.assertNotIn('<i>Oak', page)
        self.assertEqual(idx._outline(self.level(tree, 'USA', 'Kansas', '<i>Oak</i> Township')['items']),
                         ['<b>Mill</b> & Sons'])

    def test_a_long_list_starts_closed_and_a_short_one_open(self):
        self.seed()

        def opened(items):
            return [i['open'] for i in items if 'names' in i] + [
                o for i in items if 'names' in i for o in opened(i['items'])]
        self.assertEqual(set(opened(self.tree().items)), {False})
        with unittest.mock.patch.object(site, '_LIST_BAR_FROM', 12):
            super(idx._Indexes, self).build()
        page = self.text('places.html')
        self.assertEqual(set(opened(idx._PlaceTree(page).items)), {True})
        self.assertNotIn('data-fbar', page)
        self.assertNotIn('data-index-list', page)

    def test_two_builds_write_the_same_page(self):
        self.seed()
        self.build()
        first = (self.out / 'places.html').read_bytes()
        shutil.rmtree(self.out)
        self.build()
        self.assertEqual((self.out / 'places.html').read_bytes(), first)


MILLBROOK = 'Millbrook, Ash County, Kansas, USA'


class PrivateAddressTests(_Tree):
    """A private house the owner marked in places.yaml, and a public Family
    Cemetery whose own `hierarchy:` passes through it. Whatever way the
    address is written there, no page and no data file of the shared site
    prints it, and the towns around it keep their names."""

    HOUSE, GRAVE = 'l-000000000h', 'l-000000000j'

    def files(self):
        for path in sorted(self.out.rglob('*')):
            if path.suffix in ('.html', '.js', '.json') and path.is_file():
                yield path

    def assertNowhere(self, *words):
        for path in self.files():
            text = path.read_text(encoding='utf-8')
            for word in words:
                self.assertNotIn(word, text, path.relative_to(self.out))

    def crumbs(self, lid):
        found = re.search(r'<nav[^>]*crumb.*?</nav>', self.text(f'places/{lid}.html'), re.S).group(0)
        return [w.strip() for w in re.split(r'<[^>]+>', found) if w.strip(' \n\u203a/')]

    def private_address(self, name, hierarchy, cemetery, *, words='Hidden Lane', alts=(), within=None,
                        county=('Ash County',)):
        self.seed()
        self.add(self.HOUSE, name, hierarchy, restricted='true', people=[(MARGARET, '1950')],
                 alts=alts, within=within)
        self.add(self.GRAVE, 'Family Cemetery', cemetery, kind='cemetery', people=[(EDITH, '1880')])
        self.build()
        self.assertNowhere(words)
        tree = idx._PlaceTree(self.text('places.html'))
        if county == ('Ash County',):
            self.assertIn(['Millbrook', ['Family Cemetery']],
                          idx._outline(self.level(tree, 'USA', 'Kansas', *county)['items']))
            # In "Places inside this one" on the page of its town.
            self.assertIn('Family Cemetery', self.text('places/l-0000000005.html'))
        else:
            self.assertEqual(self.level(tree, 'USA', 'Kansas', *county)['items'][0]['text'].split(' Cem')[0],
                             'Family')
        self.assertIn('Family Cemetery, Millbrook, Ash C', self.text(f'places/{self.GRAVE}.html'))
        # The owner's preview says it all.
        linked = self.root / '.cache' / 'linked'
        self.build(linked=True, out=linked)
        self.assertIn(words, (linked / f'places/{self.GRAVE}.html').read_text(encoding='utf-8'))

    def test_another_spelling_of_the_country(self):
        self.private_address('9 Hidden Lane', f'9 Hidden Lane, {MILLBROOK}',
                             'Family Cemetery, 9 Hidden Lane, Millbrook, Ash County, Kansas, United States')

    def test_a_house_with_a_name_by_its_address(self):
        self.private_address('Hartley Home', f'9 Hidden Lane, {MILLBROOK}',
                             f'Family Cemetery, 9 Hidden Lane, {MILLBROOK}')

    def test_a_house_by_its_other_name(self):
        self.private_address('Hartley Home', '', f'Family Cemetery, 9 Hidden Lane, {MILLBROOK}',
                             within='l-0000000005', alts=['9 Hidden Lane'])

    def test_a_curly_apostrophe(self):
        self.private_address("O'Hara Farm", f"O'Hara Farm, {MILLBROOK}",
                             f'Family Cemetery, O\u2019Hara Farm, {MILLBROOK}', words='Hara Farm')

    def test_a_short_county(self):
        self.private_address('9 Hidden Lane', f'9 Hidden Lane, {MILLBROOK}',
                             'Family Cemetery, 9 Hidden Lane, Millbrook, Ash Co., Kansas, USA',
                             county=('Ash Co. \u203a Millbrook',))   # to the tree, another county

    def test_a_trailing_full_stop(self):
        self.private_address('9 Hidden Lane', f'9 Hidden Lane, {MILLBROOK}',
                             f'Family Cemetery, 9 Hidden Lane., {MILLBROOK}')

    def test_a_cemetery_written_as_at_the_address(self):
        self.private_address('9 Hidden Lane', f'9 Hidden Lane, {MILLBROOK}', f'9 Hidden Lane, {MILLBROOK}')

    def test_what_is_written_below_the_address_goes_with_it(self):
        self.private_address('9 Hidden Lane', f'9 Hidden Lane, {MILLBROOK}',
                             f'Family Cemetery, Hartley Orchard, 9 Hidden Lane, {MILLBROOK}',
                             words='Hartley Orchard')
        self.assertNowhere('Hidden Lane')

    def test_a_place_with_a_page_below_the_address_keeps_its_name(self):
        self.seed()
        # Ash County itself is held back; Millbrook, in it, has a page.
        self.add(self.HOUSE, 'Ash County', 'Ash County, Kansas, USA', restricted='true')
        self.add(self.GRAVE, 'Family Cemetery', f'Family Cemetery, {MILLBROOK}', kind='cemetery',
                 people=[(EDITH, '1880')])
        self.history(self.GRAVE, '1850/1890', 'Family Cemetery, Hartley Orchard, Millbrook, Ash County, '
                     'Kansas Territory')
        self.build()
        self.assertNowhere('Ash County', 'Hartley Orchard')
        self.assertIn('Called Family Cemetery, Millbrook, Kansas Territory', self.text(f'places/{self.GRAVE}.html'))
        self.assertEqual(self.crumbs(self.GRAVE)[-3:], ['USA', 'Kansas', 'Millbrook'])

    def test_a_town_spelled_like_a_country(self):
        self.seed()
        for n, (name, kind) in enumerate((('Holland', 'town'), ('Puerto Rico', 'state'), ('New Zealand', 'town'))):
            town, house, inside, grave = (f'l-00000000{n}{x}' for x in ('s1', 's2', 's3', 's4'))
            self.add(town, name, kind=kind, people=[(EDITH, '1880')])
            self.add(house, '9 Hidden Lane', within=town, restricted='true', people=[(MARGARET, '1950')])
            self.add(inside, '7 Secret Row', f'7 Secret Row, {name}', restricted='true')
            self.add(grave, 'Family Cemetery', f'Family Cemetery, 9 Hidden Lane, {name}', kind='cemetery',
                     people=[(EDITH, '1880')])
            self.add(grave[:-1] + '5', 'Grace Church', f'Grace Church, 7 Secret Row, {name}', kind='church',
                     people=[(EDITH, '1880')])
        tree = self.tree()
        self.assertNowhere('Hidden Lane', 'Secret Row')
        for name in ('Holland', 'Puerto Rico', 'New Zealand'):
            self.assertEqual(idx._outline(self.level(tree, name)['items']), ['Family Cemetery', 'Grace Church'])

    def test_a_private_house_takes_no_name_from_the_places_it_is_in(self):
        self.seed()
        trails = ('Riverton, Ash County, Kansas, USA', 'Oak Township, Kansas, USA', 'Bavaria, Germany',
                  'London, England', 'Holland')
        for n, trail in enumerate(trails):
            letter = 'ABCDE'[n]
            self.add(f'l-00000000{n}h1', f'Hartley Home {letter}', trail, kind='farm', restricted='true',
                     people=[(MARGARET, '1950')])
            self.add(f'l-00000000{n}h2', f'Church {letter}', f'Church {letter}, {trail}', kind='church',
                     people=[(EDITH, '1880')])
        self.build()
        for n, trail in enumerate(trails):
            self.assertEqual(self.crumbs(f'l-00000000{n}h2')[-1], trail.split(',')[0])
            self.assertIn(trail.split(',')[0], self.text('places.html'))
        self.assertNowhere('Hartley Home')

    def test_a_farm_named_as_its_county_leaves_the_county_its_name(self):
        self.seed()
        self.add(self.HOUSE, 'Ash', 'Ash, Kansas, USA', kind='farm', restricted='true')
        self.build()
        self.assertEqual(self.crumbs('l-0000000005')[-1], 'Ash County')

    def test_a_public_town_named_as_a_private_house_keeps_its_name(self):
        self.seed()
        self.add(self.HOUSE, 'Hartley Home', 'Ash County, Kansas, USA', kind='farm', restricted='true',
                 alts=['Millbrook'], people=[(MARGARET, '1950')])
        self.add(self.GRAVE, 'Family Cemetery', 'Family Cemetery, Millbrook, Ash Co., Kansas, United States',
                 kind='cemetery', people=[(EDITH, '1880')])
        self.build()
        self.assertEqual(self.crumbs(self.GRAVE)[-1], 'Millbrook')

    def test_a_private_farm_is_not_the_town_somebody_lived_in(self):
        # Straight under the county, the farm stands where a town would.
        self.seed()
        self.add(self.HOUSE, 'Alderton', 'Alderton, Ash County, Kansas, USA', kind='farm', restricted='true',
                 people=[(MARGARET, '1950')])
        self.add(self.GRAVE, 'Old Mill', 'Old Mill, Alderton, Ash County, Kansas, USA', kind='business',
                 people=[(EDITH, '1880'), (THOMAS, '1880')])
        # One record names the mill in words alone.
        self.claim('c-9999999999', 's-cccccccccc', 'residence', '1885', [EDITH])
        self.conn.execute("UPDATE claims SET place_text = 'Old Mill' WHERE id = 'c-9999999999'")
        self.build()
        self.assertNowhere('Alderton')
        linked = self.root / '.cache' / 'linked'
        self.build(linked=True, out=linked)
        self.assertIn('Alderton', (linked / 'index.html').read_text(encoding='utf-8'))

    def test_the_old_names_of_a_place_leave_the_address_out(self):
        self.seed()
        self.add(self.HOUSE, '9 Hidden Lane', within='l-0000000005', restricted='true',
                 people=[(EDITH, '1880')])
        self.add(self.GRAVE, 'Family Cemetery', f'Family Cemetery, {MILLBROOK}', kind='cemetery',
                 people=[(EDITH, '1860')])
        for lid, words in ((self.GRAVE, f'Old Graveyard, 9 Hidden Lane, {MILLBROOK}'),
                           (self.HOUSE, 'Hidden Lane Farm, Kansas Territory')):
            self.conn.execute('INSERT INTO place_history(place_id, period_edtf, date_min, date_max, hierarchy) '
                              "VALUES (?, '1850/1890', '1850-01-01', '1890-12-31', ?)", (lid, words))
        self.build()
        self.assertNowhere('Hidden Lane')
        self.assertIn(f'Old Graveyard, {MILLBROOK}', self.text(f'places/{self.GRAVE}.html'))

    def test_an_older_government_leaves_the_address_out_too(self):
        # The county was in Kansas Territory: another path to the same house.
        self.seed()
        self.add(self.HOUSE, '9 Hidden Lane', within='l-0000000005', restricted='true')
        self.add(self.GRAVE, 'Family Cemetery', f'Family Cemetery, 9 Hidden Lane, {MILLBROOK}', kind='cemetery',
                 people=[(EDITH, '1860'), (EDITH, '1900')])
        self.history(self.GRAVE, '1850/1890',
                     'Family Cemetery, Hartley Orchard, 9 Hidden Lane, Millbrook, Ash County, Kansas Territory')
        self.build()
        self.assertNowhere('Hidden Lane', 'Hartley Orchard')
        self.assertIn('Called Family Cemetery, Millbrook, Ash County, Kansas Territory',
                      self.text(f'places/{self.GRAVE}.html'))

    def history(self, lid, period, words):
        first, last = period.split('/')
        self.conn.execute('INSERT INTO place_history(place_id, period_edtf, date_min, date_max, hierarchy) '
                          'VALUES (?,?,?,?,?)', (lid, period, f'{first}-01-01', f'{last}-12-31', words))

    def test_a_persons_page_leaves_it_out_of_the_history_of_a_place(self):
        self.seed()
        self.add(self.HOUSE, '9 Hidden Lane', within='l-0000000005', restricted='true')
        self.add(self.GRAVE, 'Family Cemetery', f'Family Cemetery, 9 Hidden Lane, {MILLBROOK}', kind='cemetery',
                 people=[(EDITH, '1880'), (EDITH, '1900')])
        self.history(self.GRAVE, '1850/1890', 'Family Cemetery, Millbrook, Kansas Territory')
        self.build()
        page = re.sub(r'<[^>]+>', '', self.text(f'persons/{EDITH}.html'))
        self.assertIn(f'From 1891, Family Cemetery was in {MILLBROOK}.', page)
        self.assertNowhere('Hidden Lane')

    def test_a_records_sentence_on_the_cemeterys_page_leaves_it_out(self):
        self.seed()
        self.add(self.HOUSE, '9 Hidden Lane', f'9 Hidden Lane, {MILLBROOK}', restricted='true')
        self.add(self.GRAVE, 'Oak Cemetery',
                 'Oak Cemetery, 9 Hidden Lane, Millbrook, Ash County, Kansas, United States', kind='cemetery')
        for n, (pid, name, words) in enumerate((
                (EDITH, 'Edith Louise Hartley', 'was buried'),
                (THOMAS, 'Thomas Edward Hartley', 'was buried beside the sexton'))):
            cid = f'c-99999999a{n}'
            self.claim(cid, 's-cccccccccc', 'burial', f'190{n}-05-06', [pid])
            self.conn.execute('UPDATE claims SET place_id = ?, value = ? WHERE id = ?', (
                self.GRAVE, f'{name} {words} at Oak Cemetery, 9 Hidden Lane, Millbrook, '
                'Ash County, Kansas', cid))
        # A cemetery registered in the town loses the town's name as before.
        self.add('l-00000000c1', 'Elm Cemetery', within='l-0000000005', kind='cemetery')
        self.claim('c-99999999a2', 's-cccccccccc', 'burial', '1903-05-06', [MARGARET])
        self.conn.execute("UPDATE claims SET place_id = 'l-00000000c1', value = 'Margaret Cole was buried beside "
                          "the sexton at Elm Cemetery, Millbrook, Ash County, Kansas' WHERE id = 'c-99999999a2'")
        self.build()
        self.assertRegex(self.text('places/l-00000000c1.html'), r'buried beside the sexton\s*<|beside the sexton\xa0')
        page = self.text(f'places/{self.GRAVE}.html')
        self.assertIn('buried beside the sexton', page)
        self.assertIn('Edith Louise Hartley</a> buried here', page)
        self.assertNotIn('Hidden Lane', page)

    def test_a_state_nobody_has_a_record_in_leaves_its_towns_alone(self):
        self.seed(places=())
        self.add('l-0000000001', 'USA', kind='country')
        self.add('l-0000000002', 'Kansas', kind='state', within='l-0000000001')
        self.add('l-0000000003', 'Grace Church', 'Grace Church, Oakdale, Elm County, Kansas, USA', kind='church',
                 people=[(EDITH, '1880')])
        self.history('l-0000000003', '1850/1870', 'Grace Church, Oakdale, Elm County, Kansas, USA')
        self.build()
        page = self.text('places/l-0000000003.html')
        self.assertIn('Grace Church, Oakdale, Elm County, USA', page)
        self.assertIn('Called Grace Church, Oakdale, Elm County, Kansas, USA', page)
        self.assertEqual(self.crumbs('l-0000000003')[-3:], ['USA', 'Elm County', 'Oakdale'])
        for name in ('places.html', 'data/search-data.js'):
            self.assertIn('Oakdale', self.text(name), name)

    def test_a_country_registered_by_two_names(self):
        self.seed()
        self.add('l-00000000c1', 'United States', 'USA', kind='country')
        self.add('l-00000000c2', 'Ohio', kind='state', within='l-00000000c1', people=[(EDITH, '1880')])
        self.add('l-00000000c3', 'Milford', kind='town', within='l-00000000c2', people=[(EDITH, '1880')])
        self.add(self.HOUSE, '9 Hidden Lane', within='l-00000000c3', restricted='true')
        self.add(self.GRAVE, 'Family Cemetery', 'Family Cemetery, 9 Hidden Lane, Milford, Ohio, USA',
                 kind='cemetery', people=[(EDITH, '1880')])
        self.build()
        self.assertNowhere('Hidden Lane')
        self.assertEqual(self.crumbs(self.GRAVE)[-1], 'Milford')

    def test_a_ward_a_private_house_is_in_is_not_its_address(self):
        self.seed()
        trails = ('Ward 5, Chicago, Illinois, USA', 'Section 12, Oak Township, Kansas, USA', '2nd Ward, Topeka, '
                  'Kansas, USA', '10115 Berlin, Germany')
        for n, trail in enumerate(trails):
            self.add(f'l-00000000{n}h1', 'Hartley Home', trail, restricted='true')
            self.add(f'l-00000000{n}h2', f'Church {n}', f'Church {n}, {trail}', kind='church',
                     people=[(EDITH, '1880')])
        self.build()
        for n, trail in enumerate(trails):
            self.assertEqual(self.crumbs(f'l-00000000{n}h2')[-1], trail.split(',')[0])

    def test_what_reads_like_a_house_address(self):
        for words in ('9 Hidden Lane', '12B Mill Road', '214 N. 5th St', '12-14 Mill Road', '12 1/2 Mill Road',
                      '1204 Oak Hill', '1204 Broadway', '12045 Mill Road', '12045 Mill Rd. North', '7 \u00c9cole Row',
                      'RR 2 Box 114', 'RR 2, Box 114', 'R.R. 2', 'Rural Route 3', 'R.F.D. No. 3', 'Route 1 Box 20',
                      'P.O. Box 12', 'Box 114', '12045 Oak Trail', '12045 SE Oak Loop', '12045 County Road 9',
                      '12-140 Mill Road'):
            self.assertTrue(site._house_address(words), words)
        for words in ('Ward 5', 'Section 12', 'District 7', '2nd Ward', '12th Ward', '10115 Berlin', '1000 Brussels',
                      '66101 Kansas City', '66101', '00-001 Warszawa', '44-100 Gliwice', 'Route 66', 'Box Elder',
                      'Rural Hall', 'Hartley Home', ''):
            self.assertFalse(site._house_address(words), words)

    def test_the_path_as_the_registry_writes_it_always_counts(self):
        # A public town goes by the same path in another spelling.
        self.seed()
        self.add(self.HOUSE, 'St Marys', 'St Marys, Ash County, Kansas, USA', kind='farm', restricted='true')
        self.add('l-00000000c1', "St. Mary's", "St. Mary's, Ash County, Kansas, USA", kind='town',
                 people=[(EDITH, '1880')])
        self.add(self.GRAVE, 'Family Cemetery', 'Family Cemetery, Hartley Orchard, St Marys, Ash County, Kansas, USA',
                 kind='cemetery', people=[(EDITH, '1880')])
        self.build()
        self.assertEqual(self.crumbs(self.GRAVE)[-1], 'Ash County')

    def test_a_house_registered_with_its_town_in_its_name(self):
        self.private_address('9 Hidden Lane, Millbrook', '', f'Family Cemetery, 9 Hidden Lane, {MILLBROOK}',
                             within='l-0000000005')

    def test_a_private_town_inside_a_place_on_a_private_farm(self):
        # Two records name the town in words. The shared site reads them as
        # at the mill it is in, whose trail passes through the farm.
        self.seed()
        self.add(self.HOUSE, 'Alderton', 'Alderton, Ash County, Kansas, USA', kind='farm', restricted='true')
        self.add(self.GRAVE, 'Old Mill', 'Old Mill, Alderton, Ash County, Kansas, USA', kind='business',
                 people=[(MARGARET, '1880')])
        self.add('l-00000000c1', 'Millworks', within=self.GRAVE, kind='town', restricted='true')
        for n, pid in enumerate((EDITH, THOMAS)):
            self.claim(f'c-99999999b{n}', 's-cccccccccc', 'residence', '1885', [pid])
        self.conn.execute("UPDATE claims SET place_text = 'Millworks, Kansas' WHERE id LIKE 'c-99999999b%'")
        self.build()
        self.assertNowhere('Alderton')

    def test_no_page_or_data_file_shows_it_with_every_page_switched_on(self):
        self.seed()
        self.config(f'root_person: {THOMAS}\nsite:\n  search: true\n  calendar: true\n'
                    '  whats_new: true\n  statistics: true\n')
        self.add(self.HOUSE, 'Hartley Home', f'9 Hidden Lane, {MILLBROOK}', restricted='true',
                 people=[(MARGARET, '1950')])
        self.add(self.GRAVE, 'Family Cemetery',
                 'Family Cemetery, 9 Hidden Lane, Millbrook, Ash County, Kansas, United States', kind='cemetery',
                 people=[(EDITH, '1880'), (MARGARET, '1881')])
        self.conn.execute("UPDATE places SET lat = 39.5, lon = -95.1 WHERE id = ?", (self.GRAVE,))
        self.conn.execute("UPDATE places SET lat = 39.9, lon = -95.9 WHERE id = 'l-0000000003'")
        self.claim('c-9999999998', 's-cccccccccc', 'burial', '1950-05-06', [EDITH])
        self.conn.execute("UPDATE claims SET place_id = ? WHERE id = 'c-9999999998'", (self.GRAVE,))
        self.build()
        names = {path.relative_to(self.out).as_posix() for path in self.files()}
        for page in ('map.html', 'graves.html', 'calendar.html', 'calendar/05.html', 'statistics.html',
                     'whats-new.html', 'search.html', 'data/search-data.js', 'data/sources-data.js'):
            self.assertIn(page, names)
        self.assertNowhere('Hidden Lane', 'Hartley Home', self.HOUSE)
        self.assertIn('Family Cemetery, Millbrook, Ash County, Kansas, United States', self.text('map.html'))

    def test_many_names_do_not_multiply_the_paths_to_an_address(self):
        # Seven places one within the other, six names each: every pairing of
        # those names would be 279,936 paths. One entry a name, instead.
        self.seed()
        above = None
        for n in range(7):
            lid = f'l-0000000m{n:02d}'
            self.add(lid, f'Level {n}', within=above, restricted='true' if n == 6 else None,
                     alts=[f'Level {n} {x}' for x in 'abcde'])
            above = lid
        self.add(self.GRAVE, 'Family Cemetery', 'Family Cemetery, ' + ', '.join(
            f'Level {n} {"abcde"[n % 5]}' for n in range(6, -1, -1)), kind='cemetery', people=[(EDITH, '1880')])
        made = []
        paths_of = site._SiteBuilder._place_paths_of

        def kept(builder, lids, private):
            made.append((private, paths_of(builder, lids, private)))
            return made[-1][1]
        with unittest.mock.patch.object(site._SiteBuilder, '_place_paths_of', kept):
            self.build()
        self.assertNowhere('Level 6')
        (paths,) = [p for private, p in made if private]
        self.assertLess(sum(map(len, (paths._at, paths._inside, paths._over, paths._over_inside))), 200)

    def test_a_quick_build_sees_a_new_name_of_the_address(self):
        """The cemetery's record of what is left out of its trail changes
        when the private house gets another name, so a quick build writes its
        page again."""
        self.seed()
        self.add(self.HOUSE, 'Hartley Home', within='l-0000000005', restricted='true')
        self.add(self.GRAVE, 'Family Cemetery', f'Family Cemetery, 9 Hidden Lane, {MILLBROOK}', kind='cemetery')
        kept = []
        decide = site._SiteBuilder._held_word_decisions

        def seen(builder):
            kept.append(decide(builder))
            return kept[-1]
        with unittest.mock.patch.object(site._SiteBuilder, '_held_word_decisions', seen):
            self.build()
            self.conn.execute("INSERT INTO place_names(place_id, alt_name) VALUES (?, '9 Hidden Lane')",
                              (self.HOUSE,))
            self.build()
        self.assertNotIn(self.GRAVE, kept[0])
        self.assertEqual(list(kept[-1]), [self.GRAVE])


class OpenAllMarkupTests(_Tree):
    def test_a_long_list_has_open_all_and_close_all_hidden_until_script_runs(self):
        self.seed()
        self.build()
        page = self.text('places.html')
        tools = re.search(r'<p class="tree-tools" data-tree-tools hidden>(.*?)</p>', page, re.S)
        self.assertIsNotNone(tools)
        self.assertEqual(re.findall(r'<button type="button" class="ctl" data-tree-all="(\w+)">([^<]+)</button>',
                                    tools.group(1)), [('open', 'Open all'), ('close', 'Close all')])
        self.assertLess(tools.start(), page.index('class="place-tree'))

    def test_a_short_list_has_no_such_buttons(self):
        self.seed()
        super(idx._Indexes, self).build()
        self.assertNotIn('data-tree-all', self.text('places.html'))

    def test_every_level_has_a_spot_other_places_too(self):
        self.seed()
        self.build()
        page = self.text('places.html')
        self.assertEqual(page.count('<details'), len(re.findall(r'<summary>.*?</summary>\s*<span class="plevel-at"',
                                                              page, re.S)))
        self.assertIn('<span class="plevel-at" id="in-other"></span>', page)

    def test_of_two_places_one_within_the_other_the_container_comes_first(self):
        self.seed()
        # The same name and hierarchy, the township written inside the town.
        self.add('l-000000000e', 'Millbrook', 'Millbrook, Ash County, Kansas, USA', kind='township',
                 within='l-0000000005', people=[(EDITH, '1880')])
        ash = self.level(self.tree(), 'USA', 'Kansas', 'Ash County')
        self.assertEqual(idx._outline(ash['items']), ['Ashton', ['Millbrook', ['Millbrook']]])


class SpotTests(_Tree):
    """Each level's own spot in the list, which "and 8 more" on a place's
    page opens."""

    def spots(self):
        """{spot: the names on its level's line, and those above it}."""
        out, levels = {}, []
        for m in re.finditer(r'<details|</details>|<span class="plevel-name">(.*?)</span> <span class="plevel-n">'
                             r'|class="plevel-at" id="([^"]+)"', self.text('places.html'), re.S):
            if m.group(0) == '<details':
                levels.append('')
            elif m.group(0) == '</details>':
                levels.pop()
            elif m.group(2):
                self.assertNotIn(m.group(2), out)
                out[m.group(2)] = list(levels)
            else:
                levels[-1] = m.group(1)
        return out

    def test_two_places_of_one_name_in_one_county_have_a_spot_each(self):
        self.seed()
        salem, new_salem = 'l-0000000101', 'l-0000000102'
        self.add(salem, 'Salem', 'Salem, Ash County, Ohio, USA', kind='town')
        self.add(new_salem, 'Salem', 'New Salem, Ash County, Ohio, USA', kind='town', alts=['New Salem'])
        for i in range(20):
            self.add(f'l-{200 + i:010d}', f'Farm {i:02d}', f'Farm {i:02d}, Salem, Ash County, Ohio, USA',
                     people=[(THOMAS, '1880')])
            self.add(f'l-{300 + i:010d}', f'Mill {i:02d}', f'Mill {i:02d}, New Salem, Ash County, Ohio, USA',
                     people=[(THOMAS, '1880')])
        self.build()
        spots = self.spots()
        for lid in (salem, new_salem):
            link = re.search(r'places\.html#([^"]+)">and 8 more', self.text(f'places/{lid}.html')).group(1)
            self.assertIn(f'places/{lid}.html', spots[link][-1])

    def test_a_county_of_one_name_in_two_states_has_a_spot_in_each(self):
        self.seed()
        for i, state in enumerate(('Kansas', 'Ohio')):
            for n in range(2):
                self.add(f'l-{100 + 10 * i + n:010d}', f'Town {i}{n}', f'Town {i}{n}, Clay County, {state}, USA',
                         people=[(THOMAS, '1880')])
        self.build()
        clay = [levels for levels in self.spots().values() if 'Clay County' in levels[-1]]
        # Ohio holds nothing else, so its two names are on one line.
        self.assertEqual({levels[-1].count('Clay County') for levels in clay}, {1})
        self.assertEqual(len({tuple(levels) for levels in clay}), 2)

    def test_no_spot_repeats_and_every_link_finds_one(self):
        self.seed()
        pick = random.Random(7)
        names = ['Salem', 'Fairview', 'Easton', 'Clay', 'Millbrook', 'Ash']
        lids = [f'l-{1000 + i:010d}' for i in range(300)]
        for i, lid in enumerate(lids):
            name, word = pick.choice(names), pick.choice(names)
            trail = [word] + [pick.choice(names) for _ in range(pick.randrange(3))]
            trail += [pick.choice(('Kansas', 'Ohio')), pick.choice(('USA', 'United States'))]
            within = pick.choice(lids[:i]) if i and pick.random() < .3 else None
            self.add(lid, name, '' if within else ', '.join(trail), within=within,
                     alts=[word] if pick.random() < .6 and word != name else [],
                     people=[(pick.choice((THOMAS, MARGARET)), '1880')] if i % 3 else [])
        self.build()
        spots = self.spots()
        self.assertGreater(len(spots), 60)
        linked = 0
        for page in sorted((self.out / 'places').glob('*.html')):
            for spot in re.findall(r'places\.html#(in-[^"]*)"', page.read_text(encoding='utf-8')):
                self.assertIn(spot, spots, page.name)
                linked += 1
        self.assertGreater(linked, 5)


@unittest.skipUnless(CHROME, 'Chrome is not installed')
class InTheBrowserTests(_Tree):
    # What the reader sees: the levels on the screen, and the flat rows.
    SEEN = ("(function () { function on(n) { return n.checkVisibility({contentVisibilityAuto: true})"
            " && n.getClientRects().length > 0; }"
            " function names(q) { return Array.prototype.filter.call(document.querySelectorAll(q), on)"
            ".map(function (n) { return n.textContent.replace(/\\s+/g, ' ').trim(); }); }"
            " return {levels: names('.place-tree .plevel-name'), rows: names('.place-tree .prow a'),"
            " flat: names('[data-index-list] .prow-main a'), lines: names('[data-index-list] .prow-main small'),"
            " size: names('.fbar-size').length, count: names('[data-index-count]')[0]}; })()")

    def open(self, hash_=''):
        from _cdp import Cdp
        cdp = Cdp(CHROME, 1050, 900, shared=True)
        self.addCleanup(cdp.close)
        cdp.open((self.out / 'places.html').as_uri() + hash_)
        cdp.wait_for(idx.LISTS_DRAWN, 60, 'the list to be drawn')
        return cdp

    def test_the_tree_opens_level_by_level_and_its_names_are_links(self):
        self.seed()
        self.build()
        cdp = self.open()
        seen = cdp.value(self.SEEN)
        self.assertEqual(seen['levels'], ['USA', 'Canada › Ontario', 'Other places'])
        self.assertEqual((seen['rows'], seen['flat'], seen['size']), ([], [], 0))
        self.assertEqual(seen['count'], '9 places')
        cdp.value("document.querySelector('.plevel summary').click()")
        self.assertEqual(cdp.value(self.SEEN)['levels'],
                         ['USA', 'Kansas', 'New York › Washington County', 'Canada › Ontario', 'Other places'])
        # The control and the link are two stops for a keyboard.
        self.assertEqual(cdp.value(
            "(function () { var s = document.querySelectorAll('.plevel summary')[1], a = s.querySelector('a');"
            " s.focus(); var one = document.activeElement === s; a.focus();"
            " return [one, document.activeElement === a, a.getAttribute('href')]; })()"),
            [True, True, 'places/l-0000000001.html'])

    def test_a_finger_can_press_a_levels_name_or_the_rest_of_its_line(self):
        from _cdp import Cdp
        self.seed()
        self.build()
        for width in (390, 1050):
            with self.subTest(width=width):
                cdp = Cdp(CHROME, width, 900, shared=True)
                self.addCleanup(cdp.close)
                cdp.open((self.out / 'places.html').as_uri())
                cdp.wait_for(idx.LISTS_DRAWN, 60, 'the list to be drawn')
                cdp.value("document.querySelector('.plevel summary').click()")
                got = cdp.value(
                    "(function () { var a = document.querySelector('.plevel summary a'), s = a.closest('summary');"
                    " a.scrollIntoView({block: 'center'});"
                    " var r = a.getBoundingClientRect(), l = s.getBoundingClientRect();"
                    " function at(x, y) { var n = document.elementFromPoint(x, y); return n === a; }"
                    " return {link: r.height, line: l.height, over: r.top < l.top - 1 || r.bottom > l.bottom + 1,"
                    " top: at(r.left + 8, r.top + 3), rest: at(r.right + 20, r.top + r.height / 2)}; })()")
                self.assertGreaterEqual(got['link'], 43.5)
                self.assertLessEqual(got['line'], 72)
                self.assertEqual((got['over'], got['top'], got['rest']), (False, True, False))

    def test_a_search_a_kind_or_a_sort_shows_one_flat_list(self):
        self.seed()
        self.build()
        # "Breton" finds Fairview, a level of the tree, as a row of its own.
        seen = self.open('#q=breton').value(self.SEEN)
        self.assertEqual((seen['levels'], seen['flat']), ([], ['Fairview', 'Fairview Cemetery']))
        self.assertEqual(seen['lines'][0], 'Town · Breton County, Kansas · family here 1866 to 1871')
        self.assertEqual(self.open('#kind=cemetery').value(self.SEEN)['flat'], ['Fairview Cemetery'])
        cdp = self.open('#sort=people')
        self.assertEqual(cdp.value(self.SEEN)['flat'][0], 'Fairview')
        # Back to "By area": the tree again.
        cdp.value("(function () { var s = document.querySelector('[data-select=sort]'); s.value = 'area';"
                  " s.dispatchEvent(new Event('change')); })()")
        cdp.wait_for("!document.querySelector('.place-tree').hidden", 10, 'the tree to come back')
        self.assertEqual(cdp.value(self.SEEN)['flat'], [])

    def test_a_link_to_a_level_opens_it_with_its_name_just_below_the_bar(self):
        from _cdp import Cdp
        self.seed()
        for i in range(40):
            self.add(f'l-{100 + i:010d}', f'Farm {i:02d}', f'Farm {i:02d}, Clay County, Kansas, USA',
                     people=[(THOMAS, '1880')])
        self.build()
        page = self.text('places.html')
        spot = re.search(r'Clay County</span></span>.*?class="plevel-at" id="([^"]+)"', page, re.S).group(1)
        where = ("(function () { var at = document.getElementById(%r), d = at.parentNode,"
                 " l = d.querySelector('summary').getBoundingClientRect(),"
                 " b = document.querySelector('[data-fbar]').getBoundingClientRect();"
                 " return {open: d.open, gap: l.top - b.bottom, bar: b.top, moved: window.scrollY}; })()" % spot)
        for width in (700, 1050, 1400):
            for arrive in ('on a new page', 'on the page already'):
                with self.subTest(width=width, arrive=arrive):
                    cdp = Cdp(CHROME, width, 600, shared=True)
                    self.addCleanup(cdp.close)
                    url = (self.out / 'places.html').as_uri()
                    cdp.open(url + ('#' + spot if arrive == 'on a new page' else ''))
                    cdp.wait_for(idx.LISTS_DRAWN, 60, 'the list to be drawn')
                    if arrive != 'on a new page':
                        cdp.value("location.hash = '%s'" % spot)
                    cdp.wait_for('window.scrollY > 0', 10, 'the page to move to the level')
                    got = cdp.value(where)
                    self.assertTrue(got['open'])
                    # Below the bar, and no further than a finger's width.
                    self.assertGreaterEqual(got['gap'], 0, got)
                    self.assertLessEqual(got['gap'], 20, got)

    OPEN = "Array.prototype.map.call(document.querySelectorAll('.place-tree details'), function (d) { return d.open; })"
    BUTTON = "document.querySelector('[data-tree-all=%s]')"
    KEPT = "JSON.parse(sessionStorage.getItem('fha-places-open:' + location.pathname) || 'null')"

    def test_open_all_and_close_all_and_the_button_keeps_focus(self):
        self.seed()
        self.build()
        cdp = self.open()
        self.assertFalse(cdp.value("document.querySelector('[data-tree-tools]').hidden"))
        cdp.value("var b = %s; b.focus(); b.click()" % (self.BUTTON % 'open'))
        opened = cdp.value(self.OPEN)
        self.assertGreater(len(opened), 3)
        self.assertEqual(set(opened), {True})
        self.assertTrue(cdp.value("document.activeElement === " + self.BUTTON % 'open'))
        self.assertIn('Millbrook', cdp.value(self.SEEN)['rows'])
        cdp.value(self.BUTTON % 'close' + ".click()")
        self.assertEqual(set(cdp.value(self.OPEN)), {False})
        self.assertEqual(cdp.value(self.KEPT), [])

    def test_the_buttons_go_when_the_flat_list_is_shown(self):
        self.seed()
        self.build()
        hidden = "document.querySelector('[data-tree-tools]').getClientRects().length === 0"
        self.assertTrue(self.open('#q=breton').value(hidden))
        self.assertTrue(self.open('#sort=people').value(hidden))
        self.assertFalse(self.open().value(hidden))

    def test_open_levels_are_there_again_after_a_reload_and_after_back(self):
        self.seed()
        self.build()
        cdp = self.open()
        # USA, then Kansas inside it.
        cdp.value("document.querySelector('.plevel summary').click()")
        cdp.value("document.querySelectorAll('.plevel summary')[1].click()")
        was = cdp.value(self.OPEN)
        self.assertEqual(was.count(True), 2)
        cdp.wait_for("(%s || []).length === 2" % self.KEPT, 10, 'the open levels to be kept')
        # Only the levels' own spot ids.
        self.assertEqual(cdp.value(self.KEPT), cdp.value(
            "Array.prototype.map.call(document.querySelectorAll('details[open] > .plevel-at'),"
            " function (s) { return s.id; })"))
        cdp.value("window.before = true; location.reload()")
        cdp.wait_for("!window.before && document.readyState === 'complete' && " + idx.LISTS_DRAWN, 60, 'the reload')
        self.assertEqual(cdp.value(self.OPEN), was)
        cdp.value("document.querySelector('.plevel summary a').click()")
        cdp.wait_for("location.pathname.indexOf('/places/') >= 0 && document.readyState === 'complete'", 60,
                     "the place's page")
        cdp.value('history.back()')
        cdp.wait_for("/places\\.html$/.test(location.pathname) && document.readyState === 'complete' && "
                     + idx.LISTS_DRAWN, 60, 'the list again')
        self.assertEqual(cdp.value(self.OPEN), was)

    def test_a_link_to_a_level_opens_it_as_well_as_the_ones_kept(self):
        self.seed()
        self.build()
        spot = re.search(r'>Canada</a>.*?class="plevel-at" id="([^"]+)"', self.text('places.html'), re.S).group(1)
        cdp = self.open()
        cdp.value("document.querySelector('.plevel summary').click()")
        cdp.wait_for("(%s || []).length === 1" % self.KEPT, 10, 'the open level to be kept')
        cdp.value("location.hash = '%s'" % spot)
        cdp.wait_for("document.getElementById('%s').parentNode.open" % spot, 10, 'the linked level to open')
        cdp.value("window.before = true; location.reload()")
        cdp.wait_for("!window.before && document.readyState === 'complete' && " + idx.LISTS_DRAWN, 60, 'the reload')
        got = cdp.value("Array.prototype.map.call(document.querySelectorAll('details[open] .plevel-name'),"
                        " function (n) { return n.textContent.replace(/\\s+/g, ' ').trim(); })")
        self.assertEqual(got[0], 'USA')
        self.assertIn('Canada › Ontario', got)

    def test_storage_that_throws_leaves_the_page_working(self):
        from _cdp import Cdp
        self.seed()
        self.build()
        broken = {
            'no storage at all': "Object.defineProperty(window, 'sessionStorage', {configurable: true,"
                                 " get: function () { throw new DOMException('no', 'SecurityError'); }});",
            'storage that is full': "Storage.prototype.setItem = function () {"
                                    " throw new DOMException('full', 'QuotaExceededError'); };",
        }
        for name, script in broken.items():
            with self.subTest(name):
                cdp = Cdp(CHROME, 1050, 900, shared=True)
                self.addCleanup(cdp.close)
                cdp.send('Page.enable')
                cdp.send('Page.addScriptToEvaluateOnNewDocument', source=script +
                         " window.errors = []; window.addEventListener('error',"
                         " function (e) { window.errors.push(e.message); });")
                cdp.open((self.out / 'places.html').as_uri())
                cdp.wait_for(idx.LISTS_DRAWN, 60, 'the list to be drawn')
                cdp.value(self.BUTTON % 'open' + ".click()")
                self.assertEqual(set(cdp.value(self.OPEN)), {True})
                cdp.value(self.BUTTON % 'close' + ".click()")
                cdp.value("document.querySelector('.plevel summary').click()")
                self.assertEqual(cdp.value(self.OPEN).count(True), 1)
                cdp.value("window.dispatchEvent(new Event('pagehide'))")
                self.assertEqual(cdp.value('window.errors'), [])

    def test_the_sort_menu_names_the_order_in_use_while_searching(self):
        self.seed()
        self.build()
        menu = ("(function () { var s = document.querySelector('[data-select=sort]');"
                " return [s.value, s.querySelector('[value=area]').disabled]; })()")
        for address in ('#q=breton', '#kind=cemetery'):
            with self.subTest(address):
                self.assertEqual(self.open(address).value(menu), ['name', True])
        self.assertEqual(self.open('#q=breton&sort=people').value(menu), ['people', True])
        self.assertEqual(self.open('#sort=people').value(menu), ['people', False])
        cdp = self.open('#q=breton')
        cdp.value("location.hash = 'page=1'")
        cdp.wait_for("!document.querySelector('.place-tree').hidden", 10, 'the tree to come back')
        self.assertEqual(cdp.value(menu), ['area', False])

    def test_paper_shows_every_level_and_the_screen_closes_them_again(self):
        self.seed()
        self.build()
        cdp = self.open()
        cdp.value("window.dispatchEvent(new Event('beforeprint'))")
        seen = cdp.value(self.SEEN)
        self.assertIn('Breton County › Fairview', seen['levels'])
        self.assertIn('Millbrook', seen['rows'])
        cdp.value("window.dispatchEvent(new Event('afterprint'))")
        self.assertEqual(cdp.value(self.SEEN)['levels'], ['USA', 'Canada › Ontario', 'Other places'])


if __name__ == '__main__':
    unittest.main()
