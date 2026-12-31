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
        # Its own page's trail says the county too.
        crumbs = re.search(r'<nav[^>]*crumb.*?</nav>', self.text('places/l-000000000k.html'), re.S).group(0)
        self.assertIn('Ash County', crumbs)

    def test_a_name_with_its_state_is_still_the_place_its_hierarchy_opens_with(self):
        self.seed()
        self.add('l-000000000n', 'Riverton, Kansas', 'Riverton, Ash County, Kansas, USA', kind='town',
                 people=[(EDITH, '1880')])
        self.add('l-000000000p', 'Grace Church', 'Grace Church, Riverton, Ash County, Kansas, USA', kind='church',
                 people=[(EDITH, '1880')])
        ash = self.level(self.tree(), 'USA', 'Kansas', 'Ash County')
        self.assertEqual(idx._outline(ash['items']),
                         ['Ashton', 'Millbrook', ['Riverton, Kansas', ['Grace Church']]])

    def assertNowhere(self, words):
        for path in sorted(self.out.rglob('*')):
            if path.suffix in ('.html', '.js', '.json') and path.is_file():
                self.assertNotIn(words, path.read_text(encoding='utf-8'), path.name)

    def private_address(self, name, hierarchy, words, cemetery, *, alts=(), within=None):
        """A private place and a public Family Cemetery whose hierarchy
        passes through it: `words` are in no file of the shared site that
        says where the cemetery is, and its trail closes over the gap."""
        self.seed()
        self.add('l-000000000h', name, hierarchy, restricted='true', people=[(MARGARET, '1950')],
                 alts=alts, within=within)
        self.add('l-000000000j', 'Family Cemetery', cemetery, kind='cemetery', people=[(EDITH, '1880')])
        self.build()
        self.assertNowhere(words)
        tree = idx._PlaceTree(self.text('places.html'))
        self.assertIn(['Millbrook', ['Family Cemetery']],
                      idx._outline(self.level(tree, 'USA', 'Kansas', 'Ash County')['items']))
        self.assertIn('Millbrook', self.text('places/l-000000000j.html'))
        self.build(linked=True, out=self.root / '.cache' / 'linked')
        self.assertIn(words, (self.root / '.cache' / 'linked' / 'places.html').read_text(encoding='utf-8'))

    def test_another_spelling_of_the_country_does_not_show_a_private_address(self):
        self.private_address('9 Hidden Lane', '9 Hidden Lane, Millbrook, Ash County, Kansas, USA', 'Hidden Lane',
                             'Family Cemetery, 9 Hidden Lane, Millbrook, Ash County, Kansas, United States')

    def test_a_private_house_with_a_name_does_not_show_by_its_address(self):
        self.private_address('Hartley Home', '9 Hidden Lane, Millbrook, Ash County, Kansas, USA', 'Hidden Lane',
                             'Family Cemetery, 9 Hidden Lane, Millbrook, Ash County, Kansas, USA')

    def test_a_private_house_does_not_show_by_its_other_name(self):
        self.private_address('Hartley Home', '', 'Hidden Lane', within='l-0000000005', alts=['9 Hidden Lane'],
                             cemetery='Family Cemetery, 9 Hidden Lane, Millbrook, Ash County, Kansas, USA')

    def test_a_curly_apostrophe_does_not_show_a_private_farm(self):
        self.private_address("O'Hara Farm", "O'Hara Farm, Millbrook, Ash County, Kansas, USA", 'Hara Farm',
                             'Family Cemetery, O\u2019Hara Farm, Millbrook, Ash County, Kansas, USA')

    def test_a_cemetery_written_as_at_a_private_address_does_not_show_it(self):
        self.private_address('9 Hidden Lane', '9 Hidden Lane, Millbrook, Ash County, Kansas, USA', 'Hidden Lane',
                             '9 Hidden Lane, Millbrook, Ash County, Kansas, USA')

    def test_a_short_county_or_a_full_stop_does_not_show_a_private_address(self):
        self.seed()
        self.add('l-000000000h', '9 Hidden Lane', '9 Hidden Lane, Millbrook, Ash County, Kansas, USA',
                 restricted='true', people=[(MARGARET, '1950')])
        for lid, trail in (('l-000000000j', '9 Hidden Lane, Millbrook, Ash Co., Kansas, USA'),
                           ('l-000000000k', '9 Hidden Lane., Millbrook, Ash County, Kansas, USA')):
            self.add(lid, 'Family Cemetery', f'Family Cemetery, {trail}', kind='cemetery', people=[(EDITH, '1880')])
        ash = self.level(self.tree(), 'USA', 'Kansas', 'Ash County')
        self.assertNowhere('Hidden Lane')
        self.assertEqual(idx._outline(ash['items']),
                         ['Ashton', ['Millbrook', ['Family Cemetery', 'Family Cemetery']]])

    def test_words_inside_a_private_address_go_with_it(self):
        self.private_address('Hartley Home', '9 Hidden Lane, Millbrook, Ash County, Kansas, USA', 'Hartley Home',
                             'Family Cemetery, Hartley Home, 9 Hidden Lane, Millbrook, Ash County, Kansas, USA',
                             alts=['9 Hidden Lane'])

    def test_a_private_address_in_a_town_spelled_like_a_country_does_not_show(self):
        self.seed()
        # "Holland" is a town here and "Puerto Rico" a state; each is
        # written on the cemetery's trail as on the list of countries.
        for n, (name, kind) in enumerate((('Holland', 'town'), ('Puerto Rico', 'state'), ('New Zealand', 'town'))):
            town, house, grave = (f'l-00000000{n}{x}' for x in ('s1', 's2', 's3'))
            self.add(town, name, kind=kind, people=[(EDITH, '1880')])
            self.add(house, '9 Hidden Lane', within=town, restricted='true', people=[(MARGARET, '1950')])
            self.add(grave, 'Family Cemetery', f'Family Cemetery, 9 Hidden Lane, {name}', kind='cemetery',
                     people=[(EDITH, '1880')])
        tree = self.tree()
        self.assertNowhere('Hidden Lane')
        for name in ('Holland', 'Puerto Rico', 'New Zealand'):
            self.assertEqual(idx._outline(self.level(tree, name)['items']), ['Family Cemetery'])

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

    def test_a_private_house_takes_no_word_from_the_places_it_is_in(self):
        self.seed()
        trails = ('Riverton, Ash County, Kansas, USA', 'Oak Township, Kansas, USA', 'Bavaria, Germany',
                  'London, England')
        for n, trail in enumerate(trails):
            self.add(f'l-00000000{n}h1', f'Hartley Home {"ABCD"[n]}', trail, kind='farm', restricted='true',
                     people=[(MARGARET, '1950')])
            self.add(f'l-00000000{n}h2', f'Church {"ABCD"[n]}', f'Church {"ABCD"[n]}, {trail}', kind='church',
                     people=[(EDITH, '1880')])
        self.build()
        for n, trail in enumerate(trails):
            page = self.text(f'places/l-00000000{n}h2.html')
            crumbs = re.search(r'<nav[^>]*crumb.*?</nav>', page, re.S).group(0)
            self.assertIn(trail.split(',')[0], crumbs)
            self.assertIn(trail.split(',')[0], self.text('places.html'))
        self.assertNowhere('Hartley Home')

    def test_a_place_page_cites_the_place_when_its_hierarchy_leaves_it_out(self):
        self.seed()
        self.add('l-000000000k', 'Riverton', 'Ash County, Kansas, USA', kind='town', people=[(EDITH, '1880')])
        self.build()
        page = self.text('places/l-000000000k.html')
        self.assertIn('Riverton, Ash County, Kansas, USA.', page)
        self.assertIn('Fairview, Breton County, Kansas, USA.', self.text('places/l-0000000003.html'))

    def test_a_private_farm_is_not_named_as_the_town_somebody_lived_in(self):
        # The home page says which towns a family lived in, read from the
        # cemetery's hierarchy, where the farm stands in a town's place.
        self.seed()
        self.add('l-000000000h', 'Alderton', 'Alderton, Ash County, Kansas, USA', kind='farm', restricted='true',
                 people=[(MARGARET, '1950')])
        self.add('l-000000000j', 'Family Cemetery', 'Family Cemetery, Alderton, Ash County, Kansas, USA',
                 kind='cemetery', people=[(EDITH, '1880')])
        self.build()
        self.assertNowhere('Alderton')

    def test_many_other_names_do_not_multiply_the_paths_to_a_private_address(self):
        # Seven places one within the other, six names each: every pairing
        # of those names would be 279,936 paths. One entry a name, instead.
        self.seed()
        above = None
        for n in range(7):
            lid = f'l-0000000m{n:02d}'
            self.add(lid, f'Level {n}', within=above, restricted='true' if n == 6 else None,
                     alts=[f'Level {n} {x}' for x in 'abcde'])
            above = lid
        self.add('l-000000000j', 'Family Cemetery', 'Family Cemetery, ' + ', '.join(
            f'Level {n} {"abcde"[n % 5]}' for n in range(6, -1, -1)), kind='cemetery', people=[(EDITH, '1880')])
        made = []
        index = site._SiteBuilder._index_place_paths

        def kept(builder):
            made.append(index(builder))
            return made[-1]
        with unittest.mock.patch.object(site._SiteBuilder, '_index_place_paths', kept):
            self.build()
        self.assertNowhere('Level 6')
        private = made[0][0]
        self.assertLess(len(private._at) + len(private._inside), 100)

    def test_a_public_town_named_as_a_private_house_keeps_its_words(self):
        self.seed()
        # A private farmhouse called Millbrook, elsewhere; and one whose
        # hierarchy names only the county and the town it is in.
        self.add('l-000000000h', 'Millbrook', 'Millbrook, Breton County, Kansas, USA', kind='farm',
                 restricted='true', people=[(MARGARET, '1950')])
        self.add('l-000000000q', 'Hartley Home', 'Ash County, Kansas, USA', kind='farm',
                 restricted='true', people=[(MARGARET, '1950')])
        self.add('l-000000000r', 'Hartley Cabin', 'Millbrook, Ash County, Kansas, USA', kind='farm',
                 restricted='true', people=[(MARGARET, '1950')])
        self.add('l-000000000j', 'Family Cemetery', 'Family Cemetery, Millbrook, Ash County, Kansas, United States',
                 kind='cemetery', people=[(EDITH, '1880')])
        ash = self.level(self.tree(), 'USA', 'Kansas', 'Ash County')
        self.assertEqual(idx._outline(ash['items']), ['Ashton', ['Millbrook', ['Family Cemetery']]])
        for word in ('Hartley Home', 'Hartley Cabin'):
            self.assertNotIn(word, self.text('places.html'))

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
