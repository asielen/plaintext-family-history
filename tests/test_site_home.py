"""
test_site_home.py: the family site's home page (TOOLING §12, "Home").

What a cousin sees when she opens the site: the welcome, this week in the
family and one story, a featured ancestor when the owner chose one, then
three bands to explore (a family line, the family trees, the places) and
what was added lately. The full lists of people, places and records live on their own
index pages, so the home page stays short on an archive of thousands.

What must never reach the shared copy: a living, unknown, restricted or
by-request person on the featured card, in a family line, in a half
century's list or count, or an article that rests on a private record or names one
of them, in the page or in the count of the week's newspaper articles.

Built from a synthetic .cache/index.sqlite, as tests/test_site.py does.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import test_site as base   # noqa: E402  (its fixture helpers)

site = base.site
HOME_JS = ROOT / 'tools' / 'templates' / 'vendor' / 'fha-home.js'
HAS_NODE = shutil.which('node') is not None

THOMAS = 'p-aaaaaaaaaa'      # dead, the home person
CALEB = 'p-bbbbbbbbbb'       # Thomas's father, dead
LIVE = 'p-cccccccccc'        # living
SECRET = 'p-dddddddddd'      # dead, restricted
MARGARET = 'p-eeeeeeeeee'    # dead
FAIRVIEW = 'l-aaaaaaaaaa'
EASTON = 'l-bbbbbbbbbb'

LONG_TEXT = ' '.join(['The hunting party came home with a wagon load of game.'] * 20)  # 220 words
SHORT_TEXT = 'Married. Hartley and Cole, at the bride\'s home, last week.'


def _words(n: int) -> str:
    return ' '.join(f'word{i}' for i in range(n))


class _Home(base._Base):
    def setUp(self) -> None:
        super().setUp()
        self._n = 0

    def _config(self, site_yaml: str = '', root: str = THOMAS) -> None:
        (self.archive_root / 'fha.yaml').write_text(
            f'roots: {{}}\nroot_person: {root}\nsite:\n  home_person: {root}\n{site_yaml}',
            encoding='utf-8')

    def _article(self, sid, title, text, *, date='1883-12-20', source_type='newspaper',
                 people=(), restricted=0, role='transcript', paper='Fairview Champion',
                 scan=True, repository='family scrapbook'):
        """A newspaper source with its transcription on disk, printed in
        `paper` (its `newspaper:`) and kept in a family scrapbook; with
        `scan`, the clipping's picture too."""
        self._seed_source(sid, title, source_type=source_type, restricted=restricted,
                          people=people,
                          frontmatter=(f'---\nid: {sid}\ntitle: "{title}"\n'
                                       f'source_type: {source_type}\n'
                                       'repository: family scrapbook\n'
                                       f'newspaper: "{paper}"\n---\n\n## Claims\n'))
        self.conn.execute('UPDATE sources SET date_edtf = ?, date_min = ?, repository = ? '
                          'WHERE id = ?', (date, date, repository, sid))
        if text is not None:
            rel = f'documents/newspaper/{sid}.txt'
            path = self.archive_root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(text.encode('utf-8'))
            self.conn.execute('INSERT INTO source_files(source_id, path, role) VALUES (?,?,?)',
                              (sid, rel, role))
        if scan and site._PIL_AVAILABLE:
            from PIL import Image
            rel = f'documents/newspaper/{sid}.jpg'
            img = self.archive_root / rel
            img.parent.mkdir(parents=True, exist_ok=True)
            Image.new('RGB', (300, 400), (230, 220, 200)).save(img)
            old = time.time() - 3600       # settled: a file still being edited is never shown
            os.utime(img, (old, old))
            self.conn.execute('INSERT INTO source_files(source_id, path, role) VALUES (?,?,?)',
                              (sid, rel, 'clipping'))

    def _place(self, lid, name):
        self.conn.execute('INSERT INTO places(id, name) VALUES (?,?)', (lid, name))

    def _at(self, pid, lid, year, ctype='residence'):
        """An accepted claim putting `pid` at `lid` in `year`."""
        self._n += 1
        sid = f's-r{self._n:09d}'
        self._seed_source(sid, f'Record {self._n}', source_type='census', people=(pid,))
        cid = f'c-r{self._n:09d}'
        self._seed_claim(cid, sid, ctype, f'{ctype} record', date_edtf=str(year),
                         persons=(pid,), roles={pid: 'subject'} if ctype != 'birth' else {pid: 'child'})
        self.conn.execute('UPDATE claims SET place_id = ? WHERE id = ?', (lid, cid))

    def _born(self, pid, year):
        self._n += 1
        sid = f's-b{self._n:09d}'
        self._seed_source(sid, f'Birth {self._n}', source_type='vital-record', people=(pid,))
        self._seed_claim(f'c-b{self._n:09d}', sid, 'birth', 'born', date_edtf=str(year),
                         persons=(pid,), roles={pid: 'child'})

    def _parent(self, child, parent):
        self._seed_rel(child, 'parent', parent)
        self._seed_rel(parent, 'child', child)

    def home(self) -> str:
        return self._read('index.html')


class FeaturedPersonTests(_Home):
    """The featured ancestor: only the owner's choice (`site.featured_person`).
    Nothing is picked by who the root person is."""

    def setUp(self) -> None:
        super().setUp()
        self._seed_person(THOMAS, 'Thomas Hartley', surname='Hartley',
                          frontmatter_extra='summary: Railroad bookkeeper in Fairview [[s-9999999999]].')
        self._seed_person(CALEB, 'Caleb Hartley', surname='Hartley',
                          frontmatter_extra='summary: A farmer in Easton.')
        self._parent(THOMAS, CALEB)
        self._born(THOMAS, 1840)

    def card(self) -> str:
        m = re.search(r'<div class="home-ancestor".*?</div>\s*</div>', self.home(), re.S)
        return m.group(0) if m else ''

    def test_the_chosen_person_is_featured_with_years_and_their_line(self):
        self._config('  featured_person: p-aaaaaaaaaa\n')
        self._run()
        card = self.card()
        self.assertIn('Featured ancestor', card)
        self.assertIn('Thomas Hartley', card)
        self.assertIn('persons/p-aaaaaaaaaa.html', card)
        self.assertIn('Railroad bookkeeper in Fairview', card)
        self.assertIn('1840', card)
        # No portrait: the drawn picture his own page shows.
        self.assertIn('<img class="home-ancestor-photo portrait-placeholder" '
                      f'src="assets/placeholders/{site.placeholder_picture(THOMAS, "M")}.svg" alt="">', card)
        self.assertNotIn('No photo yet', card)
        self.assertNotIn('s-9999999999', card)   # a citation has nowhere to point here

    def test_nobody_is_featured_unless_the_owner_chooses_someone(self):
        # A dead home person, and a living one with a dead parent, make no difference.
        self._seed_person(LIVE, 'Living Larry', living='true', surname='Hartley')
        self._parent(LIVE, THOMAS)
        for root in (THOMAS, LIVE):
            with self.subTest(root):
                self._config(root=root)
                res = self._run()
                self.assertEqual(self.card(), '')
                self.assertNotIn('Featured ancestor', self.home())
                self.assertFalse(any('site.featured_person' in m for m in res['messages']))

    def test_a_linked_summary_keeps_its_links_outside_any_other_link(self):
        # "Father of [[p-…|Nell Quill]]": a link inside a card that is itself
        # one link is a link in a link, which browsers split apart. The card
        # is a box; its picture and name link the person, the line its own.
        self._seed_person(MARGARET, 'Nell Quill', surname='Quill')
        self._seed_person('p-gggggggggg', 'Amos Quill', surname='Quill',
                          frontmatter_extra=f'summary: Father of [[{MARGARET}|Nell Quill]].')
        self._config('  featured_person: p-gggggggggg\n')
        self._run()
        home = self.home()
        start = home.index('class="home-ancestor"')
        box = home[home.rindex('<', 0, start):home.index('</div>', start)]
        self.assertIn('persons/p-eeeeeeeeee.html">Nell Quill</a>', box)
        self.assertIn('persons/p-gggggggggg.html', box)
        depth = 0
        for m in re.finditer(r'<(/?)a[\s>]', box):
            depth += -1 if m.group(1) else 1
            self.assertLessEqual(depth, 1, 'a link sits inside another link')
        self.assertEqual(depth, 0)

    def test_the_setting_chooses_the_person(self):
        self._config(f'  featured_person: {CALEB}\n')
        self._run()
        self.assertIn('Caleb Hartley', self.card())
        self.assertIn('A farmer in Easton.', self.card())

    def test_a_living_or_private_choice_is_passed_over_with_a_warning(self):
        self._seed_person(LIVE, 'Living Larry', living='true', surname='Larry')
        self._seed_person(SECRET, 'Sealed Sam', surname='Sam',
                          frontmatter_extra='restricted: by-request')
        for chosen, name in ((LIVE, 'Living Larry'), (SECRET, 'Sealed Sam'),
                             ('p-zzzzzzzzzz', 'nobody')):
            with self.subTest(chosen):
                self._config(f'  featured_person: {chosen}\n')
                res = self._run()
                self.assertNotIn(name, self.home())
                self.assertEqual(self.card(), '')
                warned = [m for m in res['messages'] if 'site.featured_person' in m]
                self.assertEqual(len(warned), 1, res['messages'])
                self.assertIn('no featured ancestor', warned[0])
                self.assertNotIn(name, warned[0])

    def test_a_stub_can_be_featured_and_opens_her_page(self):
        # A stub has a page like anyone the shared site shows.
        self._seed_person('p-ffffffffff', 'Stub Stan', tier='stub', surname='Stan')
        self._config('  featured_person: p-ffffffffff\n')
        res = self._run()
        self.assertIn('Stub Stan', self.card())
        self.assertIn('persons/p-ffffffffff.html', self.card())
        self.assertFalse(any('site.featured_person' in m for m in res['messages']),
                         res['messages'])


class FamilyLineTests(_Home):
    """"Explore a family line": the names with the most people, each with
    its places in the order the family reached them and its first year."""

    def test_lines_rank_by_people_and_list_places_in_time_order(self):
        self._place(FAIRVIEW, 'Fairview')
        self._place(EASTON, 'Easton')
        self._seed_person(THOMAS, 'Thomas Hartley', surname='Hartley')
        self._seed_person(CALEB, 'Caleb Hartley', surname='Hartley')
        self._seed_person(MARGARET, 'Margaret Cole', surname='Cole')
        self._born(CALEB, 1810)
        self._at(CALEB, EASTON, 1850)
        self._at(THOMAS, FAIRVIEW, 1880)
        self._at(THOMAS, EASTON, 1850)
        self._config()
        self._run()
        home = self.home()
        section = re.search(r'<ul class="pcards home-lines".*?</ul>', home, re.S).group(0)
        self.assertLess(section.index('Hartley'), section.index('Cole'))
        self.assertIn('Easton → Fairview', section)
        self.assertIn('from 1810', section)
        self.assertIn('surnames/hartley.html', section)
        self.assertIn('2 people', section)
        # No one in the line has a portrait or a photo: the card shows a
        # drawing chosen by the name, as a story with no photo does.
        self.assertIn(f'assets/placeholders/{site.story_standin("Hartley")}.svg', section)

    def _line_sub(self, name='Hartley') -> str:
        """The words under one family line's name on its card."""
        section = re.search(r'<ul class="pcards home-lines".*?</ul>', self.home(), re.S).group(0)
        card = re.search(rf'<li[^>]*>(?:(?!</li>).)*?{name}.*?</li>', section, re.S).group(0)
        return card

    def test_route_follows_where_they_lived_not_how_many_records_name_a_place(self):
        # Fairview has the most records and Easton came first: Easton leads.
        self._place(FAIRVIEW, 'Fairview')
        self._place(EASTON, 'Easton')
        self._seed_person(THOMAS, 'Thomas Hartley', surname='Hartley')
        self._seed_person(CALEB, 'Caleb Hartley', surname='Hartley')
        self._parent(THOMAS, CALEB)
        self._born(CALEB, 1810)
        self._at(CALEB, EASTON, 1850)
        self._at(CALEB, EASTON, 1860)
        self._at(THOMAS, EASTON, 1870)
        self._at(THOMAS, FAIRVIEW, 1880)
        self._at(THOMAS, FAIRVIEW, 1900)
        self._at(THOMAS, FAIRVIEW, 1910)
        self._config()
        self._run()
        self.assertIn('Easton → Fairview', self._line_sub())

    def test_route_never_names_a_cemetery_or_a_state_beside_its_town(self):
        self._place(FAIRVIEW, 'Fairview')
        self._place(EASTON, 'Easton')
        self._place('l-cccccccccc', 'Fairview Cemetery')
        self._place('l-dddddddddd', 'Kansas')
        self.conn.execute("UPDATE places SET kind = 'cemetery', within = ? WHERE id = ?",
                          (FAIRVIEW, 'l-cccccccccc'))
        self.conn.execute("UPDATE places SET kind = 'state' WHERE id = ?", ('l-dddddddddd',))
        self.conn.execute("UPDATE places SET kind = 'town', within = ? WHERE id IN (?, ?)",
                          ('l-dddddddddd', FAIRVIEW, EASTON))
        self._seed_person(THOMAS, 'Thomas Hartley', surname='Hartley')
        self._at(THOMAS, EASTON, 1850)
        self._at(THOMAS, 'l-dddddddddd', 1860)
        self._at(THOMAS, FAIRVIEW, 1880)
        self._at(THOMAS, 'l-cccccccccc', 1890, ctype='burial')
        self._config()
        self._run()
        sub = self._line_sub()
        self.assertNotIn('Cemetery', sub)
        self.assertNotIn('Kansas', sub)
        self.assertIn('Easton → Fairview', sub)

    def test_route_uses_middots_when_no_move_links_the_places(self):
        # Two Hartleys in two towns, no tie between them and nothing shows
        # one family went from one town to the other: no arrow.
        self._place(FAIRVIEW, 'Fairview')
        self._place(EASTON, 'Easton')
        self._seed_person(THOMAS, 'Thomas Hartley', surname='Hartley')
        self._seed_person(CALEB, 'Caleb Hartley', surname='Hartley')
        self._at(CALEB, EASTON, 1850)
        self._at(THOMAS, FAIRVIEW, 1880)
        self._config()
        self._run()
        sub = self._line_sub()
        self.assertNotIn('→', sub)
        self.assertRegex(sub, r'Easton · Fairview|Fairview · Easton')

    def test_route_never_points_against_the_only_move(self):
        # The only person in both towns went Fairview then Easton.
        self._place(FAIRVIEW, 'Fairview')
        self._place(EASTON, 'Easton')
        self._seed_person(THOMAS, 'Thomas Hartley', surname='Hartley')
        self._seed_person(CALEB, 'Caleb Hartley', surname='Hartley')
        self._at(THOMAS, EASTON, 1840)
        self._at(CALEB, FAIRVIEW, 1850)
        self._at(CALEB, EASTON, 1860)
        self._at(CALEB, EASTON, 1870)
        self._config()
        self._run()
        sub = self._line_sub()
        self.assertNotIn('Easton → Fairview', sub)
        self.assertNotIn('→', sub)

    def test_towns_with_one_name_are_told_apart_by_state(self):
        self._place(FAIRVIEW, 'Springfield, Illinois')
        self._place(EASTON, 'Springfield, Missouri')
        self._seed_person(THOMAS, 'Thomas Hartley', surname='Hartley')
        self._at(THOMAS, FAIRVIEW, 1850)
        self._at(THOMAS, EASTON, 1860)
        self._config()
        self._run()
        sub = self._line_sub()
        self.assertNotIn('Springfield → Springfield', sub)
        self.assertIn('Springfield, Illinois', sub)
        self.assertIn('Springfield, Missouri', sub)

    def test_a_name_only_living_people_carry_is_not_a_line(self):
        self._seed_person(THOMAS, 'Thomas Hartley', surname='Hartley')
        self._seed_person(LIVE, 'Living Larry', living='true', surname='Larrimore')
        self._seed_person(SECRET, 'Sealed Sam', surname='Samsonite',
                          frontmatter_extra='restricted: true')
        self._config()
        self._run()
        home = self.home()
        self.assertIn('Hartley', home)
        self.assertNotIn('Larrimore', home)
        self.assertNotIn('Samsonite', home)


class WaysInTests(_Home):
    """The places, the family trees, the search box, and the half centuries
    whose pages the People page leads to."""

    def setUp(self) -> None:
        super().setUp()
        self._place(FAIRVIEW, 'Fairview')
        self._seed_person(THOMAS, 'Thomas Hartley', surname='Hartley')
        self._seed_person(CALEB, 'Caleb Hartley', surname='Hartley')
        self._seed_person(LIVE, 'Living Larry', living='true', surname='Hartley')
        self._born(THOMAS, 1840)
        self._born(CALEB, 1812)
        self._born(LIVE, 1960)
        self._at(THOMAS, FAIRVIEW, 1880)
        self._at(LIVE, FAIRVIEW, 1990)
        self._config()

    def test_by_time_pages_list_the_people_born_then(self):
        self._run()
        # The home page has no time bar; People leads to these pages.
        self.assertNotIn('1800 to 1849', self.home())
        self.assertNotIn('period-bar', self.home())
        self.assertIn('href="people-by-time.html"', self._read('people.html'))
        by_time = self._read('people-by-time.html')
        self.assertIn('href="born/1800.html"', by_time)
        self.assertIn('1800 to 1849', by_time)
        page = self._read('born/1800.html')
        self.assertIn('People born 1800 to 1849', page)
        self.assertLess(page.index('Caleb Hartley'), page.index('Thomas Hartley'))
        self.assertIn('../persons/p-aaaaaaaaaa.html', page)

    def test_by_time_never_lists_or_counts_the_living(self):
        self._run()
        self.assertFalse((self.out_dir / 'born' / '1950.html').exists())
        by_time = self._read('people-by-time.html')
        self.assertNotIn('1950 to 1999', by_time)
        m = re.search(r'aria-label="1800 to 1849, (\d+) people"', by_time)
        self.assertEqual(m.group(1), '2')
        for page in (self.out_dir / 'born').glob('*.html'):
            self.assertNotIn('Living Larry', page.read_text(encoding='utf-8'))

    def test_the_map_counts_only_people_the_site_shows(self):
        # A pin needs a position, and a map two pins.
        self._place(EASTON, 'Easton')
        self._at(CALEB, EASTON, 1860)
        self.conn.execute('UPDATE places SET lat = 39.56, lon = -95.12 WHERE id = ?', (FAIRVIEW,))
        self.conn.execute('UPDATE places SET lat = 40.69, lon = -75.22 WHERE id = ?', (EASTON,))
        self._run()
        self.assertIn('class="drawn-map dm-wide"', self.home())
        m = re.search(r'aria-label="Fairview, (\d+) (person|people)"', self.home())
        self.assertEqual(m.group(1), '1')
        self.assertIn('All 2 places', self.home())

    def test_places_with_no_map_position_are_listed_by_name(self):
        self._run()
        home = self.home()
        self.assertNotIn('drawn-map', home)
        self.assertRegex(home, r'<ul class="leaders">\s*<li><a class="nm" href="places/' + FAIRVIEW)
        self.assertIn('All 1 place<', home)
        self.assertNotIn('no map position', home)

    def test_the_only_search_box_is_the_one_in_the_masthead(self):
        self._run()
        self.assertEqual(self.home().count('type="search"'), 1)
        self.assertIn('id="site-q"', self.home().split('</header>', 1)[0])
        self.assertNotIn('Try:', self.home())
        self._config('  search: false\n')
        self._run()
        self.assertNotIn('type="search"', self.home())
        self.assertNotIn('site-search', self.home())

    def test_the_family_chart_is_on_its_own_page(self):
        self._run()
        home = self.home()
        self.assertNotIn('id="pedigree"', home)
        self.assertNotIn('pedigree-home-wrap', home)
        # The family trees: a card for each chart, opening the Charts page on its chart.
        for kind in ('pedigree', 'fan', 'descendants'):
            self.assertIn(f'href="charts.html#type={kind}"', home)
        charts = self._read('charts.html')
        self.assertIn('id="pedigree"', charts)
        self.assertIn('Thomas Hartley', charts)

    def test_no_home_person_means_no_family_chart_on_the_charts_page(self):
        # The Charts page (#612) is built whenever anyone has a page; with
        # no home person it has no family chart to show without script, and
        # opens on the first person instead.
        (self.archive_root / 'fha.yaml').write_text('roots: {}\nsite: {}\n', encoding='utf-8')
        res = self._run()
        charts = self._read('charts.html')
        self.assertNotIn('id="pedigree"', charts)
        self.assertIn('href="charts.html#type=pedigree"', self.home())
        dry = self._run(dry_run=True)
        self.assertEqual(dry['pages'], res['pages'])

    def test_are_you_family_makes_no_promise_about_every_page(self):
        # Only a blood relative of the home person carries a relationship
        # line, so the home page never says every page has one, even here
        # where every page but Thomas's own happens to.
        self._seed_source('s-f000000001', 'Family Bible')
        self._seed_claim('c-f000000001', 's-f000000001', 'relationship', 'father',
                         persons=(THOMAS, CALEB), roles={THOMAS: 'child', CALEB: 'parent'})
        self._seed_rel(THOMAS, 'parent', CALEB, claim_id='c-f000000001')
        self._seed_rel(CALEB, 'child', THOMAS, claim_id='c-f000000001')
        self._run()
        home = self.home()
        self.assertNotRegex(home, r"(?i)(every|each|most) (person['’]s|people['’]s) pages? says?")
        self.assertNotIn('how they are related to Thomas Hartley', home)

    def test_page_count_matches_the_pages_written(self):
        res = self._run()
        written = len(list(self.out_dir.rglob('*.html')))
        self.assertEqual(res['pages'], written)


class HomeListsTests(_Home):
    """The home page lists nothing in full; the owner's workbench keeps its
    A to Z with the "+" for a name the claims use."""

    def setUp(self) -> None:
        super().setUp()
        self._seed_person(THOMAS, 'Thomas Hartley', surname='Hartley')
        self._seed_source('s-1111111111', 'Census of 1880')
        self._config()

    def test_shared_home_lists_no_everyone(self):
        self._run()
        home = self.home()
        self.assertNotIn('Census of 1880', home)
        self.assertNotIn('<h3>H</h3>', home)

    def test_workbench_keeps_the_a_to_z(self):
        self._seed_claim('c-1111111111', 's-1111111111', 'census', 'x', persons=('p-zzzzzzzzzz',))
        self._run(linked=True, workbench=True)
        home = self.home()
        self.assertIn('<h3>H</h3>', home)
        self.assertIn('Thomas Hartley', home)
        self.assertIn('data-wb-open="tpl-mint"', home)
        self.assertIn('P-ZZZZZZZZZZ', home.upper())


class OldHomeTextTests(_Home):
    """A notes/home.md written for the old layout links `#tree`, `#people`
    and `#sources`, parts of the homepage that are now pages of their own.
    His words are kept as written; the build and lint say where to point
    each link."""

    OLD = ('Start with the [family tree](#tree) below, browse the [people](#people) by '
           'surname, or look through the [sources](#sources). See [the chart](#pedigree).\n')

    def setUp(self) -> None:
        super().setUp()
        self._seed_person(THOMAS, 'Thomas Hartley', surname='Hartley')
        self._config()

    def _home_md(self, text: str) -> Path:
        path = self.archive_root / 'notes' / 'home.md'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode('utf-8'))
        return path

    def test_the_build_names_each_dead_link_and_where_it_should_go(self):
        path = self._home_md(self.OLD)
        res = self._run()
        warned = [m for m in res['messages'] if 'notes/home.md' in m and '#tree' in m]
        self.assertEqual(len(warned), 1, res['messages'])
        for anchor, page in (('#tree', 'charts.html'), ('#people', 'people.html'),
                             ('#sources', 'sources.html'), ('#pedigree', 'charts.html')):
            self.assertIn(f'"{anchor}" to {page}', warned[0])
        self.assertEqual(path.read_bytes().decode('utf-8'), self.OLD)   # his words untouched

    def test_new_style_links_draw_no_warning(self):
        # `#places` is "Explore the places", a part of the home page itself.
        self._home_md('Browse the [people](people.html), jump to [the top](#top) or see [the places](#places).\n')
        res = self._run()
        self.assertFalse([m for m in res['messages'] if 'notes/home.md' in m])

    def test_lint_gives_the_same_warning(self):
        import lint
        from types import SimpleNamespace
        self._home_md(self.OLD)
        findings = []
        lint._check_home_links(SimpleNamespace(archive_root=self.archive_root), findings)
        self.assertEqual([f.code for f in findings], ['W200'])
        self.assertIn('"#people" to people.html', findings[0].message)
        self._home_md('Plain words.\n')
        findings = []
        lint._check_home_links(SimpleNamespace(archive_root=self.archive_root), findings)
        self.assertEqual(findings, [])


class HomeAuditTests(_Home):
    """The audit of the home page (site human review, 9 Dec): one title, one
    use of each portrait, the owner's words near the top, nothing empty."""

    def setUp(self) -> None:
        super().setUp()
        self._seed_person(THOMAS, 'Thomas Hartley', surname='Hartley')
        self._seed_person(CALEB, 'Caleb Hartley', surname='Hartley')
        self._parent(THOMAS, CALEB)
        self._born(THOMAS, 1840)
        self._born(CALEB, 1810)

    def _two_months(self):
        """Claims accepted in April, and one of them in May."""
        self.conn.execute("UPDATE claims SET reviewed = '2026-04-02'")
        self.conn.execute("UPDATE claims SET reviewed = '2026-05-09' "
                          "WHERE id = (SELECT MIN(id) FROM claims)")

    def test_recently_added_is_left_off_when_everything_was_added_on_one_day(self):
        # A whole archive arriving at once says nothing about what is new;
        # an archive built over several days of one month keeps its list.
        self.conn.execute("UPDATE claims SET reviewed = '2026-04-02'")
        self._config()
        self._run()
        home = self.home()
        self.assertNotIn('Recently added', home)
        self.assertNotIn('home-recent', home)
        self.assertNotIn('id="recently-added"', home)
        self.conn.execute("UPDATE claims SET reviewed = '2026-04-09' "
                          "WHERE id = (SELECT MIN(id) FROM claims)")
        self._run()
        self.assertIn('Recently added', self.home())

    def test_recently_added_leaves_off_a_month_every_row_shares(self):
        # "April 2026" six times over tells a reader nothing about the rows.
        self.conn.execute("UPDATE claims SET reviewed = '2026-04-02'")
        self.conn.execute("UPDATE claims SET reviewed = '2026-04-09' "
                          "WHERE id = (SELECT MIN(id) FROM claims)")
        self._config('  whats_new: true\n')
        self._run()
        recent = re.search(r'<ul class="home-recent">.*?</ul>', self.home(), re.S).group(0)
        self.assertNotIn('2026', recent)

    def test_recently_added_shows_no_month_unless_whats_new_is_on(self):
        self._two_months()
        self._config()
        self._run()
        recent = re.search(r'<ul class="home-recent">.*?</ul>', self.home(), re.S)
        self.assertIsNotNone(recent, 'Recently added shows by default')
        self.assertNotIn('April 2026', recent.group(0))
        # Each line carries its kind's drawing, drawn in the page itself.
        self.assertIn('<svg class="icon', recent.group(0))
        self.assertNotIn('<img', recent.group(0))
        self._config('  whats_new: true\n')
        self._run()
        recent = re.search(r'<ul class="home-recent">.*?</ul>', self.home(), re.S).group(0)
        self.assertIn('April 2026', recent)
        self.assertIn('May 2026', recent)

    def test_the_family_line_is_the_one_visible_title(self):
        self._config('  archive_name: The Hartley Archive\n  hero:\n    title: The Hartley and Bradford families\n')
        self._run()
        home = self.home()
        self.assertEqual(re.findall(r'<h1>(.*?)</h1>', home, re.S), ['The Hartley and Bradford families'])
        self.assertEqual(home.count('The Hartley Archive</a>'), 1)    # the masthead keeps the name

    def test_without_a_family_line_the_masthead_name_steps_aside_on_home(self):
        self._config('  archive_name: The Hartley Archive\n')
        self._run()
        home = self.home()
        self.assertEqual(re.findall(r'<h1>(.*?)</h1>', home, re.S), ['The Hartley Archive'])
        header = re.search(r'<header class="site-header">.*?</header>', home, re.S).group(0)
        self.assertNotIn('The Hartley Archive', header)
        people = re.search(r'<header class="site-header">.*?</header>', self._read('people.html'), re.S)
        self.assertIn('The Hartley Archive', people.group(0))

    def test_a_portrait_is_shown_once(self):
        from unittest import mock
        files = {THOMAS: Path('thomas.jpg'), CALEB: Path('caleb.jpg')}
        with mock.patch.object(site._SiteBuilder, '_profile_photo_file',
                               lambda self, pid: files.get(pid)), \
             mock.patch.object(site._SiteBuilder, '_profile_photo_href',
                               lambda self, pid, page_dir: f'media/{pid}.jpg' if pid in files else None):
            self._config(f'  featured_person: {CALEB}\n')
            self._run()
        home = self.home()
        self.assertEqual(home.count(f'media/{CALEB}.jpg'), 1)
        lines = re.search(r'<ul class="pcards home-lines".*?</ul>', home, re.S).group(0)
        self.assertIn(f'media/{THOMAS}.jpg', lines)   # the next oldest face in the line

    def test_a_line_with_no_picture_gets_a_drawing_chosen_by_its_name(self):
        self._config()
        self._run()
        lines = re.search(r'<ul class="pcards home-lines".*?</ul>', self.home(), re.S).group(0)
        self.assertIn(f'assets/placeholders/{site.story_standin("Hartley")}.svg', lines)
        self.assertNotIn('page-family.svg', lines)

    def test_no_places_means_no_places_band(self):
        self._config()
        self._run()
        self.assertNotIn('Explore the places', self.home())
        self.assertNotIn('All 0 places', self.home())

    def test_the_owners_words_sit_under_the_welcome(self):
        (self.archive_root / 'notes').mkdir(parents=True, exist_ok=True)
        (self.archive_root / 'notes' / 'home.md').write_text('Welcome, cousins.\n', encoding='utf-8')
        self._config()
        self._run()
        home = self.home()
        self.assertLess(home.index('Welcome, cousins.'), home.index('Explore a family line'))
        self.assertLess(home.index('<h1>'), home.index('Welcome, cousins.'))


class HomeTopTests(_Home):
    """The top of the home page as one piece (owner, 9 Dec): no drawing
    over the title, the banner photo as the top of the white sheet itself,
    and the featured ancestor's picture in its own shape."""

    def setUp(self) -> None:
        super().setUp()
        self._seed_person(THOMAS, 'Thomas Hartley', surname='Hartley')
        self._born(THOMAS, 1840)

    def _config(self, site_yaml: str = '', root: str = THOMAS) -> None:
        # The featured ancestor is the owner's choice only: these tests are
        # about the featured picture, so Thomas is chosen.
        super()._config(f'  featured_person: {THOMAS}\n' + site_yaml, root)

    def _hero_config(self, hero_yaml: str, size=(1600, 900)) -> None:
        from PIL import Image
        img = self.archive_root / 'photos' / 'reunion.jpg'
        img.parent.mkdir(parents=True, exist_ok=True)
        Image.new('RGB', size, (120, 90, 60)).save(img)
        (self.archive_root / 'fha.yaml').write_text(
            f'roots:\n  photos: photos\nroot_person: {THOMAS}\nsite:\n  home_person: {THOMAS}\n'
            f'  featured_person: {THOMAS}\n  hero:\n{hero_yaml}', encoding='utf-8')

    def test_no_drawing_hangs_over_the_title(self):
        self._config()
        self._run()
        self.assertNotIn('curtain', self.home())
        css = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')
        self.assertNotIn('home-curtain', css)

    def test_the_banner_photo_is_the_top_of_the_sheet(self):
        self._hero_config('    image: reunion.jpg\n    focus: center 30%\n')
        res = self._run()
        self.assertEqual(res['status'], 'ok', res['messages'])
        home = self.home()
        self.assertNotIn('site-hero', home)
        main = home.index('<main')
        article = home.index('<article class="home', main)
        hero = home.index('<figure class="home-hero"', main)
        # The first thing on the sheet, before the welcome.
        self.assertLess(article, hero)
        self.assertEqual(home[article:hero].count('<'), 1)
        self.assertLess(hero, home.index('<h1>'))
        figure = re.search(r'<figure class="home-hero".*?</figure>', home, re.S).group(0)
        self.assertIn('style="object-position: center 30%"', figure)
        self.assertRegex(figure, r'<img src="media/hero/[^"]+" width="1200" height="675"')

    def test_the_sheet_does_not_ride_over_a_band(self):
        css = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')
        self.assertNotIn('sheet-overlap', css)
        self.assertNotIn('.site-hero', css)
        hero = re.search(r'\n\.home-hero \{([^}]*)\}', css).group(1)
        # Edge to edge: out through the sheet's own padding, no further.
        self.assertIn('calc(-1 * var(--sheet-pad-x))', hero)
        self.assertIn('calc(-1 * var(--sheet-pad-top))', hero)
        img = re.search(r'\n\.home-hero img \{([^}]*)\}', css).group(1)
        self.assertIn('max-height: min(30vh, 20rem)', img)
        self.assertIn('min-height: 9rem', img)
        self.assertIn('object-fit: cover', img)
        main = re.search(r'\nmain \{([^}]*padding[^}]*)\}', css).group(1)
        self.assertIn('var(--sheet-pad-top) var(--sheet-pad-x)', main)

    def test_no_banner_photo_means_the_sheet_starts_with_the_welcome(self):
        self._config('  hero:\n    title: The Hartley family\n')
        self._run()
        home = self.home()
        self.assertNotIn('home-hero', home)
        self.assertNotIn('site-hero', home)

    def test_an_upright_banner_shows_whole_and_the_build_says_so(self):
        # Round 3 audit: a portrait as the banner showed as a thin strip of
        # forehead on a computer. It now shows whole, centred, and the
        # build suggests a photo wider than tall.
        self._hero_config('    image: reunion.jpg\n', size=(720, 1280))
        res = self._run()
        figure = re.search(r'<figure class="home-hero[^"]*"', self.home()).group(0)
        self.assertEqual(figure, '<figure class="home-hero is-upright"')
        self.assertEqual(sum('taller than wide' in m for m in res['messages']), 1, res['messages'])
        css = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')
        rule = re.search(r'\.home-hero\.is-upright img \{([^}]*)\}', css).group(1)
        self.assertIn('width: auto', rule)
        self.assertIn('margin: 0 auto', rule)
        # A photo wider than tall is not marked and draws no line.
        self._hero_config('    image: reunion.jpg\n')
        res = self._run()
        self.assertIn('<figure class="home-hero"', self.home())
        self.assertFalse(any('taller than wide' in m for m in res['messages']))

    def test_an_upright_banner_has_a_known_height(self):
        # Round 4 audit: with only a width the page jumped as the photo
        # arrived. A set height keeps the words where they are.
        css = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')
        rule = re.search(r'\.home-hero\.is-upright img \{([^}]*)\}', css).group(1)
        self.assertRegex(rule, r'(?<![-\w])height: min\(30vh, 20rem\)')

    def test_a_small_portrait_column_uses_a_smaller_name(self):
        css = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')
        rule = re.search(r'\.home-top\.portrait-small \.home-ancestor-name \{([^}]*)\}', css).group(1)
        self.assertIn('font-size: var(--text-lg)', rule)

    def test_a_focus_that_is_not_a_position_is_left_out_with_a_warning(self):
        self._hero_config('    image: reunion.jpg\n    focus: "red; background: url(x)"\n')
        res = self._run()
        self.assertNotIn('object-position', re.search(r'<figure class="home-hero".*?</figure>',
                                                      self.home(), re.S).group(0))
        self.assertTrue(any('site.hero.focus' in m for m in res['messages']), res['messages'])

    def _featured_with(self, size):
        from unittest import mock
        from PIL import Image
        pic = self.archive_root / 'portrait.jpg'
        Image.new('RGB', size, (90, 90, 90)).save(pic)
        with mock.patch.object(site._SiteBuilder, '_profile_photo_file',
                               lambda self, pid: pic if pid == THOMAS else None), \
             mock.patch.object(site._SiteBuilder, '_profile_photo_href',
                               lambda self, pid, page_dir: 'media/t.jpg' if pid == THOMAS else None):
            self._run()
        return re.search(r'<img class="home-ancestor-photo"[^>]*>', self.home()).group(0)

    def test_the_featured_picture_keeps_its_own_shape(self):
        self._config()
        for what, size in (('portrait', (300, 450)), ('square', (400, 400)),
                           ('landscape', (450, 300))):
            with self.subTest(what):
                img = self._featured_with(size)
                self.assertIn(f'width="{size[0]}" height="{size[1]}"', img)
                self.assertNotIn('aspect-ratio', img)

    def test_a_very_tall_or_wide_picture_is_cut_to_the_limit(self):
        self._config()
        img = self._featured_with((200, 500))
        self.assertIn('width="200" height="500"', img)
        self.assertIn('aspect-ratio: 2 / 3', img)
        img = self._featured_with((600, 200))
        self.assertIn('aspect-ratio: 3 / 2', img)

    def test_the_owner_sets_the_featured_picture_size(self):
        for setting, want in (('', 'medium'), ('    portrait_size: large\n', 'large'),
                              ('    portrait_size: small\n', 'small')):
            with self.subTest(want):
                self._config('  hero:\n    title: The Hartleys\n' + setting)
                self._run()
                self.assertIn(f'<div class="home-top is-short portrait-{want}">', self.home())
        self._config('  hero:\n    portrait_size: huge\n')
        res = self._run()
        self.assertIn('<div class="home-top is-short portrait-medium">', self.home())
        self.assertTrue(any('portrait_size' in m for m in res['messages']), res['messages'])
        css = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')
        for size, rem in (('small', '11rem'), ('medium', '15rem'), ('large', '19rem')):
            self.assertRegex(css, r'\.home-top\.portrait-' + size + r' \{[^}]*--portrait-w: ' + rem)


class HomeTopBalanceTests(_Home):
    """Owner review of the 1440 shot (9 Dec): no white hole under the search
    box. His home text sits in the welcome column beside the featured
    ancestor; with little or none, the ancestor's picture is held lower."""

    def setUp(self) -> None:
        super().setUp()
        self._seed_person(THOMAS, 'Thomas Hartley', surname='Hartley')
        self._born(THOMAS, 1840)

    def _config(self, site_yaml: str = '', root: str = THOMAS) -> None:
        # The featured ancestor is the owner's choice only: these tests are
        # about the featured picture, so Thomas is chosen.
        super()._config(f'  featured_person: {THOMAS}\n' + site_yaml, root)

    def _home_md(self, text: str) -> None:
        (self.archive_root / 'notes').mkdir(parents=True, exist_ok=True)
        (self.archive_root / 'notes' / 'home.md').write_text(text, encoding='utf-8')

    def welcome(self) -> str:
        home = self.home()
        start = home.index('<div class="home-welcome">')
        return home[start:home.index('<div class="home-ancestor">', start)]

    def test_the_owners_words_sit_in_the_welcome_column(self):
        self._home_md('Welcome, cousins.\n')
        self._config()
        self._run()
        welcome = self.welcome()
        self.assertIn('Welcome, cousins.', welcome)
        self.assertLess(welcome.index('</h1>'), welcome.index('Welcome, cousins.'))
        self.assertNotIn('type="search"', welcome)

    def test_a_short_welcome_holds_the_picture_lower(self):
        self._home_md('Welcome, cousins.\n')
        self._config()
        self._run()
        self.assertIn('<div class="home-top is-short portrait-medium">', self.home())
        self._home_md(' '.join(['The family farmed the bottom land for three generations.'] * 8) + '\n')
        self._run()
        self.assertIn('<div class="home-top portrait-medium">', self.home())
        css = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')
        rule = re.search(r'\.home-top\.is-short \.home-ancestor-photo \{([^}]*)\}', css).group(1)
        # A known height, so nothing moves when the picture arrives, scaled
        # with the owner's size; the width follows the picture's shape.
        self.assertRegex(rule, r'(?<![-\w])height: min\(var\(--short-h\)')
        self.assertNotIn('max-height', rule)
        self.assertIn('width: auto', rule)
        for size, rem in (('small', '12rem'), ('medium', '15rem'), ('large', '18rem')):
            self.assertRegex(css, r'\.home-top\.portrait-' + size + r' \{[^}]*--short-h: ' + rem)
        # Beside a short welcome the column narrows to the picture's drawn
        # width (never under 11rem), so large is never smaller than small
        # and no empty space sits beside it.
        cols = re.search(r'\.home-top\.is-short \{([^}]*)\}', css).group(1)
        self.assertIn('calc(var(--short-h) * var(--portrait-ratio, 0.8))', cols)
        self.assertIn('max(11rem,', cols)

    def test_a_short_row_knows_the_pictures_shape(self):
        from unittest import mock
        from PIL import Image
        pic = self.archive_root / 'portrait.jpg'
        Image.new('RGB', (300, 450), (90, 90, 90)).save(pic)
        self._config('  hero:\n    portrait_size: large\n')
        with mock.patch.object(site._SiteBuilder, '_profile_photo_file',
                               lambda self, pid: pic if pid == THOMAS else None), \
             mock.patch.object(site._SiteBuilder, '_profile_photo_href',
                               lambda self, pid, page_dir: 'media/t.jpg' if pid == THOMAS else None):
            self._run()
        self.assertIn('<div class="home-top is-short portrait-large" style="--portrait-ratio: 0.667">',
                      self.home())


class HomeDeltaTests(_Home):
    """The delta audit (9 Dec): four family cards with no picture differ,
    the name boxes show their words, no blank under the story card, and a photo in the owner's words stays modest."""

    CSS = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')

    def test_a_stand_in_steps_on_past_the_ones_taken(self):
        first = site.story_standin('Hartley')
        second = site.story_standin('Hartley', {first})
        third = site.story_standin('Hartley', {first, second})
        self.assertEqual(len({first, second, third}), 3)
        # Once every drawing is in use, the name's own comes back.
        self.assertEqual(site.story_standin('Hartley', set(site._STORY_STANDINS)), first)

    def test_family_cards_without_pictures_get_different_drawings(self):
        for n, surname in enumerate(('Hartley', 'Bradford', 'Cole')):
            pid = f'p-{"abc"[n] * 10}'
            self._seed_person(pid, f'Ann {surname}', surname=surname)
            self._born(pid, 1850 + n)
        self._config(root='p-aaaaaaaaaa')
        self._run()
        lines = re.search(r'<ul class="pcards home-lines".*?</ul>', self.home(), re.S).group(0)
        drawn = re.findall(r'assets/placeholders/(story-[a-z]+)\.svg', lines)
        self.assertEqual(len(drawn), 3)
        self.assertEqual(len(set(drawn)), 3, drawn)

    def test_the_newspaper_stories_sit_under_the_story_card(self):
        rule = re.search(r'\n\.home-stories \{([^}]*)\}', self.CSS).group(1)
        self.assertIn('grid-template-columns: minmax(0, 1fr);', rule)

    def test_a_photo_in_the_owners_words_stands_beside_them(self):
        rule = re.search(r'\n\.home-intro figure\.embed \{([^}]*)\}', self.CSS).group(1)
        self.assertIn('float: right', rule)
        self.assertIn('width: min(50%, 22rem)', rule)
        home_md = (ROOT / 'example-archive' / 'notes' / 'home.md').read_text(encoding='utf-8')
        self.assertNotIn('above', home_md)
        self.assertFalse(home_md.lstrip().startswith('#'))


class _Bands(_Home):
    """A family with something for every band."""

    CSS = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')
    BANDS = ['Explore a family line', 'Explore the family trees', 'Explore the places', 'Recently added']

    def setUp(self) -> None:
        super().setUp()
        self._place(FAIRVIEW, 'Fairview')
        self._seed_person(THOMAS, 'Thomas Hartley', surname='Hartley')
        self._seed_person(CALEB, 'Caleb Hartley', surname='Hartley')
        self._parent(THOMAS, CALEB)
        self._born(THOMAS, '1840-06-15')
        self._born(CALEB, 1812)
        self._at(THOMAS, FAIRVIEW, 1880)
        self.conn.execute("UPDATE claims SET reviewed = '2026-04-02'")
        self.conn.execute("UPDATE claims SET reviewed = '2026-04-09' "
                          "WHERE id = (SELECT MIN(id) FROM claims)")

    def _story(self) -> None:
        path = self.archive_root / 'notes' / 'narratives' / 'to-fairview.md'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('---\ntitle: How the Hartleys came to Fairview\nshare: true\n---\n\nThey came by rail.\n',
                        encoding='utf-8')

    def _built(self, site_yaml: str = '') -> str:
        self._config(site_yaml)
        self._run()
        return self.home()

    def _bands(self, home: str) -> list:
        return re.findall(r'<div class="sect-head home-head"><h2 class="section-heading"[^>]*>(.*?)</h2>', home)

    def _top(self, home: str) -> str:
        return re.search(r'<div class="(home-top[^"]*)"', home).group(1)


class HomeBandsTests(_Bands):
    """The top (the welcome, this week, one story) and the bands under it, in
    the order a relative meets them, with any optional part missing."""

    def test_the_bands_come_in_order_each_with_its_link(self):
        home = self._built()
        self.assertEqual(self._bands(home), self.BANDS)
        for words, link in (('Explore the family trees', 'href="charts.html">All charts'),
                            ('Explore the places', 'href="places.html">All 1 place')):
            self.assertRegex(home, re.escape(words) + r'</h2> <a ' + re.escape(link) + '</a></div>')
        self.assertNotIn('Or explore another way', home)

    def test_four_cards_for_the_trees_and_three_with_the_search_off(self):
        cards = re.search(r'<ul class="home-charts".*?</ul>', self._built(), re.S).group(0)
        self.assertEqual(re.findall(r'<b>(.*?)</b>', cards),
                         ['Family tree', 'Fan chart', 'Descendants', 'How are two people related?'])
        self.assertEqual(cards.count('<svg class="chart-pic"'), 4)
        self.assertIn('--tiles: 4', cards)
        cards = re.search(r'<ul class="home-charts".*?</ul>', self._built('  search: false\n'), re.S).group(0)
        self.assertEqual(cards.count('<li>'), 3)
        self.assertIn('--tiles: 3', cards)
        self.assertNotIn('related.html', cards)

    def test_a_part_with_nothing_to_show_takes_its_heading_with_it(self):
        self.assertEqual(self._bands(self._built('  surname_pages: false\n')), self.BANDS[1:])

    def test_no_places_heading_over_nothing(self):
        # Fairview has a page, but its only record is a draft, so no one is
        # counted there and it has no map position.
        self.conn.execute("UPDATE claims SET status = 'suggested' WHERE place_id = ?", (FAIRVIEW,))
        home = self._built()
        self.assertNotIn('Explore the places', home)
        self.assertNotIn('id="places"', home)

    def test_this_week_comes_before_the_story(self):
        # The page's order is what a phone shows and a screen reader reads.
        self._story()
        home = self._built('  calendar: true\n')
        order = [home.index(x) for x in ('class="home-welcome"', 'id="this-month"', 'id="home-stories"',
                                         'id="family-lines"')]
        self.assertEqual(order, sorted(order))
        self.assertEqual(self._top(home), 'home-top is-alone portrait-medium has-week has-story')
        self.assertNotIn('home-second', home)

    def test_the_top_with_no_week_or_no_story(self):
        self.assertEqual(self._top(self._built()), 'home-top is-alone portrait-medium')
        self.assertEqual(self._top(self._built('  calendar: true\n')), 'home-top is-alone portrait-medium has-week')
        self._story()
        self.assertEqual(self._top(self._built()), 'home-top is-alone portrait-medium has-story')

    def test_beside_a_featured_ancestor_the_week_and_story_come_under(self):
        self._story()
        home = self._built(f'  calendar: true\n  featured_person: {CALEB}\n')
        self.assertNotIn('has-', self._top(home))
        order = [home.index(x) for x in ('class="home-ancestor"', 'class="home-second"', 'id="this-month"',
                                         'id="home-stories"', 'id="family-lines"')]
        self.assertEqual(order, sorted(order))

    def test_no_dates_or_no_script_leaves_only_the_link(self):
        # A box with a heading and nothing in it looks broken.
        self.conn.execute("UPDATE claims SET date_edtf = '1840' WHERE date_edtf = '1840-06-15'")
        home = self._built('  calendar: true\n')
        week = re.search(r'<section id="this-month".*?</section>', home, re.S).group(0)
        self.assertIn('data-empty', week.split('>', 1)[0])
        self.assertIn('href="calendar.html"', week)
        self.assertNotIn('cal-week', week)
        self.assertNotIn('has-week', self._top(home))
        self.assertLess(home.index('id="this-month"'), home.index('id="family-lines"'))
        self.assertRegex(self.CSS, r'@media \(scripting: none\) \{\s*\.section-this-month \{[^}]*background: none;'
                                   r'[^}]*\}\s*\.section-this-month > h2 \{ display: none; \}')
        self.assertIn('.section-this-month[data-empty] > h2 { display: none; }', self.CSS)

    def test_a_rule_for_the_old_ways_in_still_finds_its_parts(self):
        home = self._built()
        for name in ('family-trees', 'places'):
            tag = re.search(r'<section id="' + name + r'"[^>]*>', home).group(0)
            self.assertIn('section-other-ways', tag)
            self.assertIn('home-section', tag)


class HomeSectionsSettingTests(_Bands):
    """`site: home:`: the owner orders, leaves out and renames what comes
    under the welcome."""

    def _ids(self, home: str) -> list:
        return re.findall(r'<section id="([a-z-]+)"', home)

    def _messages(self, site_yaml: str) -> str:
        self._config(site_yaml)
        return '\n'.join(self._run()['messages'])

    def test_the_sections_in_his_order_and_no_others(self):
        self._story()
        home = self._built('  calendar: true\n  home:\n    sections: [places, this-week, home-stories, family-lines]\n')
        self.assertEqual(self._ids(home), ['places', 'this-month', 'home-stories', 'family-lines'])
        self.assertEqual(self._top(home), 'home-top is-alone portrait-medium')
        self.assertLess(home.index('class="home-welcome"'), home.index('id="places"'))
        # Lower on the page each has the space and the heading of a band.
        self.assertRegex(home, r'id="this-month" class="[^"]*\bhome-section\b')
        self.assertRegex(home, r'id="home-stories" class="[^"]*\bis-band\b')
        self.assertIn('A story</h2> <a href="stories.html">All stories &amp; events</a>', home)
        self.assertIn('vendor/fha-home.js', home)

    def test_the_usual_order_written_out_is_the_usual_page(self):
        self._story()
        for more in ('', f'  featured_person: {CALEB}\n'):
            plain = self._built('  calendar: true\n' + more)
            names = ', '.join(site.HOME_SECTIONS)
            self.assertEqual(self._built(f'  calendar: true\n{more}  home:\n    sections: [{names}]\n'), plain)

    def test_first_in_the_list_the_week_and_story_stand_with_the_welcome(self):
        self._story()
        home = self._built('  calendar: true\n  home:\n    sections: home-stories, this-week, places\n')
        self.assertEqual(self._ids(home), ['home-stories', 'this-month', 'places'])
        # The two change places on a wide screen: the first listed is at the right.
        self.assertEqual(self._top(home), 'home-top is-alone portrait-medium has-week has-story is-story-first')
        self.assertIn('.is-story-first > .section-home-stories { grid-area: 1 / 2 / span 2; }', self.CSS)
        home = self._built(f'  calendar: true\n  featured_person: {CALEB}\n  home:\n    sections: [places, this-week]\n')
        self.assertNotIn('home-second', home)
        self.assertEqual(self._ids(home), ['places', 'this-month'])

    def test_a_week_left_out_leaves_the_calendar_whole(self):
        home = self._built('  calendar: true\n  home:\n    sections: [places]\n')
        self.assertEqual(self._ids(home), ['places'])
        self.assertNotIn('has-', self._top(home))
        self.assertNotIn('fha-home.js', home)
        self.assertTrue((self.out_dir / 'calendar.html').is_file())
        self.assertTrue((self.out_dir / 'data' / 'calendar-data.js').is_file())

    def test_his_words_for_a_heading(self):
        self._story()
        home = self._built('  calendar: true\n  home:\n    headings:\n      places: Where <they> lived\n'
                           '      this-week: These days\n      home-stories: To read\n')
        self.assertEqual(self._bands(home), [*self.BANDS[:2], 'Where &lt;they&gt; lived', self.BANDS[3]])
        self.assertRegex(home, r'<h2 class="section-heading"[^>]*>These days</h2>')
        self.assertRegex(home, r'<h2 class="section-heading page-kind"[^>]*>To read</h2>')
        self.assertNotIn('This week in the family', home)

    def test_a_link_in_his_words_to_a_section_left_out_is_plain_words(self):
        notes = self.archive_root / 'notes' / 'home.md'
        notes.parent.mkdir(parents=True, exist_ok=True)
        words = 'See [our places](#places) or [the names](#family-lines).\n'
        notes.write_text(words, encoding='utf-8')
        self.assertIn('href="#places"', self._built())
        said = self._messages('  home:\n    sections: [family-lines]\n')
        self.assertIn('#places', said)
        self.assertNotIn('#family-lines', said)
        home = self.home()
        self.assertIn('See our places or <a', home)
        self.assertNotIn('#places', home)
        self.assertIn('href="#family-lines"', home)
        self.assertEqual(notes.read_text(encoding='utf-8'), words)

    def test_a_link_to_this_week_by_either_name_finds_it(self):
        notes = self.archive_root / 'notes' / 'home.md'
        notes.parent.mkdir(parents=True, exist_ok=True)
        notes.write_text('See [the dates](#this-week) and [again](#this-month).\n', encoding='utf-8')
        home = self._built('  calendar: true\n')
        self.assertEqual(home.count('href="#this-month"'), 2)
        self.assertNotIn('#this-week', home)
        self._run(linked=True, workbench=True)
        self.assertEqual(self.home().count('href="#this-week"'), 2)
        self.assertNotIn('href="#this-month"', self.home())   # the edit box keeps his own words

    def test_on_paper_the_storys_picture_keeps_to_its_box(self):
        paper = self.CSS[self.CSS.index('/* The home page on paper'):]
        rule = re.search(r'\.home \.home-story \.pcard-pic:not\(\.is-drawn\) > img \{([^}]*)\}', paper).group(1)
        self.assertIn('height: 100%', rule)
        self.assertIn('object-fit: cover', rule)

    def test_names_and_shapes_it_cannot_read_are_said_and_never_stop_the_build(self):
        plain = self._bands(self._built())
        for block, words in (
                ('  home: [places]\n', 'site.home should have'),
                ('  home:\n    sections: {places: 1}\n', 'not a list'),
                ('  home:\n    sections: [plases]\n', '"plases"'),
                ('  home:\n    headings: places\n', 'a line for each heading'),
                ('  home:\n    headings: {plases: x, places: [a]}\n', '"plases"')):
            with self.subTest(block=block):
                self.assertIn(words, self._messages(block))
                self.assertEqual(self._bands(self.home()), plain)
        self.assertIn('"plases"', self._messages('  home:\n    sections: [plases, places]\n'))
        self.assertEqual(self._ids(self.home()), ['places'])
        self.assertEqual(self._messages('  home:\n    sections:\n    headings:\n').count('site.home'), 0)
        self.assertEqual(self._bands(self.home()), plain)
        self._messages('  home:\n    sections: []\n')
        self.assertEqual(self._ids(self.home()), [])

    def test_every_section_has_a_published_name_and_its_band_looks_right(self):
        import site_sections
        for name in site.HOME_SECTIONS:
            self.assertIn(name, site_sections.SECTIONS['home'])
        self.assertRegex(self.CSS, r'\.section-home-stories\.is-band \{ margin-top: var\(--space-6\); border-top: 0;')


class HomeFamilyFirstTests(_Home):
    """#851: the home page is the same whoever the root person is, carries no
    search hints, no Graves / "Are you family?" / Discoveries, and no
    newspaper section of its own; "This week in the family" says how many
    articles were printed on its days (data/calendar-data.js, `news`), and the
    workbench's week shows the clippings as cards."""

    def setUp(self) -> None:
        super().setUp()
        self._place(FAIRVIEW, 'Fairview')
        self._seed_person(THOMAS, 'Thomas Hartley', surname='Hartley')
        self._seed_person(CALEB, 'Caleb Hartley', surname='Hartley')
        self._seed_person(MARGARET, 'Margaret Cole', surname='Cole')
        self._parent(THOMAS, CALEB)
        self._born(THOMAS, 1840)
        self._born(CALEB, 1812)
        self._at(THOMAS, FAIRVIEW, 1880)

    def _data(self) -> dict:
        text = (self.out_dir / 'data' / 'calendar-data.js').read_text(encoding='utf-8')
        return json.loads(text[len('window.FHA_CALENDAR = '):].rstrip().rstrip(';'))

    def test_there_are_no_suggested_searches(self):
        self._config()
        self._run()
        self.assertIn('id="site-q"', self.home())
        self.assertNotIn('Try:', self.home())
        self.assertNotIn('home-examples', self.home())

    def test_the_page_is_the_same_whoever_the_root_person_is(self):
        # Nothing on the home page is chosen, ranked or worded by closeness
        # to the root person: change the root and the page does not change.
        self._born(MARGARET, '1850-06-14')
        self._born(THOMAS, '1840-06-15')
        self._config('  calendar: true\n')
        self._run()
        first = self.home()
        data = (self.out_dir / 'data' / 'calendar-data.js').read_text(encoding='utf-8')
        self._config('  calendar: true\n', root=MARGARET)
        self._run()
        self.assertEqual(self.home(), first)
        self.assertEqual((self.out_dir / 'data' / 'calendar-data.js').read_text(encoding='utf-8'), data)

    def test_no_featured_ancestor_is_chosen_for_the_root_person(self):
        self._config()
        self._run()
        self.assertNotIn('Featured ancestor', self.home())
        self.assertNotIn('home-ancestor"', self.home())

    def test_equal_family_lines_run_in_name_order_not_root_first(self):
        self._seed_person(LIVE, 'Zed Zimmer', surname='Zimmer')
        self._seed_person('p-ffffffffff', 'Zoe Zimmer', surname='Zimmer')
        self._seed_person('p-gggggggggg', 'Abe Able', surname='Able')
        self._seed_person('p-hhhhhhhhhh', 'Ann Able', surname='Able')
        self._config(root='p-gggggggggg')
        self._run()
        section = re.search(r'<ul class="pcards home-lines".*?</ul>', self.home(), re.S).group(0)
        self.assertLess(section.index('Able'), section.index('Zimmer'))
        self._config(root='p-ffffffffff')
        self._run()
        section = re.search(r'<ul class="pcards home-lines".*?</ul>', self.home(), re.S).group(0)
        self.assertLess(section.index('Able'), section.index('Zimmer'))

    def test_the_owners_tagline_is_the_only_opening_line(self):
        self._config('  hero:\n    tagline: "Our people, since 1840."\n')
        self._run()
        self.assertIn('<p class="home-lede">Our people, since 1840.</p>', self.home())
        self._config()
        self._run()
        self.assertNotIn('home-lede', self.home())

    def test_graves_are_you_family_and_discoveries_are_off_the_home_page(self):
        self._config()
        self._seed_source('s-bbbbbbbbbb', 'Burial register', source_type='burial', people=(THOMAS,))
        self._seed_claim('c-bbbbbbbbbb', 's-bbbbbbbbbb', 'burial', 'buried at Fairview',
                         date_edtf='1900-05-05', persons=(THOMAS,), roles={THOMAS: 'subject'})
        self._run()
        home = self.home()
        for gone in ('Graves to visit', 'home-graves', 'Are you family', 'home-family-box',
                     'home-discoveries', 'All discoveries', 'disc-cards'):
            self.assertNotIn(gone, home)
        # Their own pages stay.
        self.assertTrue((self.out_dir / 'discoveries.html').is_file())

    def test_no_newspaper_section_is_on_the_home_page(self):
        self._article('s-1111111111', 'Hunters return', LONG_TEXT, people=(THOMAS,))
        self._config()
        self._run()
        home = self.home()
        for gone in ('From the newspapers', 'featured-article', 'fha-featured-data', 'home-news'):
            self.assertNotIn(gone, home)

    # - the week's clippings -

    def _news(self) -> list:
        """The records the workbench's week picks its clipping cards from."""
        import unittest.mock
        real, seen = site._SiteBuilder._week_news, []

        def keep(builder, page_dir):
            seen.append(real(builder, page_dir))
            return seen[-1]
        with unittest.mock.patch.object(site._SiteBuilder, '_week_news', keep):
            self._run(linked=True, workbench=True)
        return seen[-1]

    def test_a_clipping_dated_to_the_day_is_a_record_for_a_workbench_card(self):
        self._article('s-1111111111', 'Hunters return', LONG_TEXT, people=(THOMAS,),
                      date='1883-12-20')
        self._config()
        news = self._news()
        self.assertEqual(len(news), 1)
        md, year, title, paper, when, excerpt, href = news[0]
        self.assertEqual((md, year, title, paper), ('12-20', 1883, 'Hunters return', 'Fairview Champion'))
        self.assertEqual(when, '20 December 1883')
        self.assertIn('The hunting party came home', excerpt)
        self.assertLess(len(excerpt), len(LONG_TEXT))
        self.assertEqual(href, 'sources/s-1111111111.html')

    def test_the_home_page_has_a_count_by_day_and_no_clipping(self):
        for n, date in enumerate(('1883-12-20', '1901-12-20', '1883-03-01'), 1):
            self._article(f's-{n}111111111', f'Hunters return {n}', LONG_TEXT, people=(THOMAS,), date=date)
        self._config('  calendar: true\n  calendar_box_years: 90\n')
        self._run()
        data = self._data()
        self.assertEqual(data['news'], {'03-01': 1, '12-20': 2})
        self.assertEqual(data['years'], 90)
        self.assertNotIn('Hunters return', json.dumps(data))
        panel = re.search(r'<section id="this-month".*?</section>', self.home(), re.S).group(0)
        self.assertNotIn('cal-news', panel)
        self.assertIn('id="cal-printed" hidden><a href="calendar.html"></a>', panel)

    def test_a_year_only_or_month_only_clipping_has_no_day_to_fall_on(self):
        self._article('s-1111111111', 'Year only', LONG_TEXT, date='1883')
        self._article('s-2222222222', 'Month only', LONG_TEXT, date='1883-12')
        self._config('  calendar: true\n')
        self._run()
        self.assertFalse((self.out_dir / 'data' / 'calendar-data.js').exists())
        self.assertNotIn('cal-news', self.home())

    def test_clippings_without_a_week_have_no_box(self):
        self._config('  calendar: true\n')
        self._run()
        self.assertNotIn('cal-news', self.home())

    def test_a_card_quotes_the_record_without_the_ai_notice_or_file_header(self):
        text = ('# NEWSPAPER CLIPPING\n\nRead and typed out from the clipping by an AI pass.\n\n'
                + LONG_TEXT)
        self._article('s-1111111111', 'Hunters return', text, people=(THOMAS,))
        self._config('  calendar: true\n')
        self._run()
        excerpt = self._news()[0][5]
        self.assertTrue(excerpt.startswith('The hunting party'), excerpt)

    def test_a_first_line_in_capitals_or_the_title_is_not_quoted_again(self):
        self._config('  calendar: true\n')
        for n, first in enumerate(('HOME FROM THE MARSH CREEK.', 'Hunters return')):
            with self.subTest(first):
                self._article('s-11111111%d1' % n, 'Hunters return', f'{first}\n{LONG_TEXT}',
                              date=f'188{n}-12-20')
        self._run()
        excerpts = [n[5] for n in self._news()]
        self.assertEqual(len(excerpts), 2)
        for excerpt in excerpts:
            self.assertTrue(excerpt.startswith('The hunting party'), excerpt)

    def test_the_workbench_week_shows_the_same_clipping_cards(self):
        import unittest.mock
        self._article('s-1111111111', 'Hunters return', LONG_TEXT, people=(THOMAS,),
                      date='1883-12-20')
        self._article('s-2222222222', 'Far off', LONG_TEXT, people=(THOMAS,), date='1883-03-01')
        self._config()
        with unittest.mock.patch.object(site, '_today', return_value='2026-12-18'):
            self._run(linked=True, workbench=True)
        home = self.home()
        panel = home[home.index('id="this-week"'):]
        self.assertIn('class="cal-news-card"', panel)
        self.assertIn('Hunters return', panel)
        self.assertIn('Fairview Champion', panel)
        self.assertNotIn('Far off', panel)

    def test_a_transcribers_bracketed_header_lines_are_not_the_excerpt(self):
        text = ('[Transcription of an obituary - FICTIONAL DOCUMENT for the example archive]\n'
                '[Fairview Gazette, 4 March 1948, page 2]\n\n' + LONG_TEXT)
        self._article('s-1111111111', 'Obituary', text, people=(THOMAS,))
        self._config('  calendar: true\n')
        self._run()
        excerpt = self._news()[0][5]
        self.assertTrue(excerpt.startswith('The hunting party'), excerpt)
        self.assertNotIn('Transcription of', excerpt)

    def test_an_unchecked_ai_reading_is_quoted_with_no_note(self):
        # Owner ruling: the site never says how a record's words were read.
        text = ('Read and typed out from the clipping by an AI pass. '
                'Not yet checked against the original.\n\n' + LONG_TEXT)
        self._article('s-1111111111', 'Hunters return', text, people=(THOMAS,))
        self._article('s-2222222222', 'Checked one', LONG_TEXT, people=(THOMAS,), date='1884-12-20')
        self._config('  calendar: true\n')
        self._run()
        by_title = {n[2]: n for n in self._news()}
        unchecked, checked = by_title['Hunters return'], by_title['Checked one']
        self.assertTrue(unchecked[5].startswith('The hunting party'), unchecked[5])
        self.assertEqual(len(unchecked), 7)
        self.assertEqual(len(checked), 7)

    def _one_card(self, text: str) -> list:
        self._article('s-1111111111', 'Hunters return', text, people=(THOMAS,))
        self._config('  calendar: true\n')
        self._run()
        return self._news()[0]

    def test_a_week_card_reads_the_reader_title_and_still_drops_the_printed_headline(self):
        # SPEC §14: the card names the clipping by its `display_title:`, and
        # the excerpt still skips the headline the paper printed, which is
        # the filing title.
        self._article('s-1111111111', 'Hunters return', 'Hunters return\n\n' + LONG_TEXT,
                      people=(THOMAS,))
        self.conn.execute("UPDATE sources SET display_title = 'Thomas is home from the hunt' "
                          "WHERE id = 's-1111111111'")
        self._config('  calendar: true\n')
        self._run()
        card = self._news()[0]
        self.assertEqual(card[2], 'Thomas is home from the hunt')
        self.assertTrue(card[5].startswith('The hunting party came home'), card[5])

    def test_a_notice_run_into_the_words_is_left_off_the_card(self):
        text = ('AI transcription (some-model, 2026-11-23); not yet checked by a person against '
                'the image. Full text of the clipping: ' + LONG_TEXT + '\n')
        card = self._one_card(text)
        self.assertTrue(card[5].startswith('The hunting party came home'), card[5])

    def test_a_forty_word_notice_under_a_bracketed_header_is_records_only(self):
        header = ('[Transcription of a newspaper clipping - an invented sample document]\n'
                  '[Fairview Champion, Fairview, Kansas, March 1871; page 3]\n\n')
        card = self._one_card(header + _words(45) + '\n\n[end of transcription]')
        self.assertNotIn('Transcription of', card[5])
        self.assertNotIn('Fairview Champion', card[5])

    def test_notice_and_words_in_one_paragraph_keep_the_words(self):
        words = site._reader_words(
            'Read and typed out from c.jpg by an AI pass. Married at the bride\'s home, last week.')
        self.assertEqual(words, "Married at the bride's home, last week.")
        words = site._reader_words(
            'AI transcription; not yet checked.\nMarried at the bride\'s home.')
        self.assertEqual(words, "Married at the bride's home.")

    def test_a_record_sentence_with_a_notice_word_is_never_cut(self):
        notice = 'Read and typed out from c.jpg by an AI pass. '
        for sentence in ('The estate was not yet checked by the appraisers.',
                         'The deed was entered as evidence of record on May 2, 1891.'):
            words = site._reader_words(notice + sentence)
            self.assertEqual(words, sentence)
        words = site._reader_words(notice + 'The deed was entered as evidence of record.')
        self.assertTrue(words)

    def test_the_skill_templates_wrapped_notice_goes_whole(self):
        wrapped = ('# Transcript - Hunters return [s-1111111111]\n\n'
                   'Read and typed out from clip.jpg by an AI pass. The image is the evidence of record; this text is an\n'
                   'index into it, not a substitute for it. Uncertain readings are marked in line: `[illegible]`, `[word?]`,\n'
                   '`[unclear: a or b]`, `[sic]`.\n\n[Page 1]\nMarried at the bride\'s home.\n')
        words = site._reader_words(wrapped)
        self.assertEqual(words, "[Page 1]\nMarried at the bride's home.\n")
        one_line = ('Read and typed out from clip.jpg by an AI pass. The image is the evidence of record; '
                    'this text is an index into it, not a substitute for it. Uncertain readings are marked '
                    'in line: `[illegible]`, `[sic]`.\n\nMarried at the bride\'s home.')
        self.assertEqual(site._reader_words(one_line), "Married at the bride's home.")

    def test_a_notice_line_with_no_full_stop_keeps_the_lines_under_it(self):
        poem = 'In memory of Ruth\nWho fell asleep\nAged 81.'
        words = site._reader_words('Read and typed out from poem.jpg by an AI pass\n' + poem)
        self.assertEqual(words, poem)
        ledger = '1891 May 2 Hartley J.'
        words = site._reader_words('AI transcription (m, 2026-11-23)\n' + ledger)
        self.assertEqual(words, ledger)
        # A notice line ending in a comma or a colon is no soft wrap when the
        # next line starts with a capital or a digit: the record's first line
        # stays.
        ledger = '1891 May 2 Hartley J.\n3 bu. wheat\n'
        self.assertEqual(site._reader_words('AI transcription (m, 2026-11-23):\n' + ledger), ledger)
        words = site._reader_words('Read and typed out from poem.jpg by an AI pass,\n' + poem)
        self.assertEqual(words, poem)

    def test_only_known_role_labels_are_dropped(self):
        header = '# Transcript - Deed [s-1111111111]\n\nRead and typed out from d.jpg by an AI pass.\n\n'
        self.assertEqual(site._reader_words(header + '[Seal]\n\nSigned.'), '[Seal]\n\nSigned.')
        self.assertEqual(site._reader_words(header + '[Clipping]\n\nSigned.'), 'Signed.')

    def test_the_reader_words_drop_the_header_in_the_forms_tools_write(self):
        article = 'DIED.-At the home of her son, Mrs. Cole, aged 80 years.'
        header = ('# Transcript - Cole death notice [s-1111111111]\n\n'
                  'Read and typed out from clip.jpg by an AI pass.\n\n[Clipping]\n\n')
        self.assertEqual(site._reader_words(header + article).strip(), article)
        run_in = ('AI transcription (some-model, 2026-11-23); not yet checked by a person '
                  'against the image. Full text of the clipping: ' + article)
        self.assertEqual(site._reader_words(run_in).strip(), article)
        # A document's own heading and a lone mark are its words.
        letter = '# Letter from Ruth\n\n[illegible] the wheat is in.'
        self.assertEqual(site._reader_words(letter), letter)

    def test_bracketed_header_and_footer_notes_are_not_the_articles_words(self):
        header = ('[Transcription of a newspaper clipping - an invented sample document]\n'
                  '[Fairview Champion, Fairview, Kansas, March 1871; page 3]\n\n')
        count = site._article_word_count
        self.assertEqual(count(site._article_words(header + _words(45))), 45)
        # A heading line above the notes does not make them the article's.
        self.assertEqual(count(site._article_words('MARRIED.\n' + header + _words(45) + '\n\n[end of transcription]')), 46)
        self.assertEqual(count(site._article_words(header + _words(70) + '\n\n[end of transcription]')), 70)

    def test_a_bare_mark_counts_as_no_word_and_a_reading_as_one(self):
        count = site._article_word_count
        marked = _words(55) + ' [illegible] [illegible] [sic] [illegible]\n\n[end of transcription]'
        self.assertEqual(count(site._article_words(marked)), 55)
        self.assertEqual(count('Mr. [Hartlee?] was elected clerk'), 5)
        self.assertEqual(count('Miss [unclear: Cole or Coe] of Fairview'), 4)

    def test_quoted_text_keeps_its_marks_and_its_bracketed_lines(self):
        words = site._article_words
        self.assertEqual(words('Mr. [Hartlee?] was elected clerk'), 'Mr. [Hartlee?] was elected clerk')
        self.assertEqual(words('Miss [unclear: Cole or Coe] of Fairview'), 'Miss [unclear: Cole or Coe] of Fairview')
        line = '[illegible] the farm of Mr. Cole was sold at auction [sic]'
        self.assertEqual(words(line), line)
        # A whole text that is one bracketed line is kept as it was.
        self.assertEqual(words('[Torn at the fold]'), '[Torn at the fold]')
        # A bracketed line in the middle of the article is the article's own.
        mid = '\n'.join([_words(10)] * 5 + ['[a note from the editor]'] + [_words(10)] * 5)
        self.assertIn('[a note from the editor]', words(mid))

    def test_a_notice_is_skipped_only_before_the_articles_own_words(self):
        notice = 'Read and typed out from clip.jpg by an AI pass. The image is the evidence of record.'
        article = 'The jury found the evidence of record plain and the deed void.'
        self.assertEqual(site._article_words(f'# Transcript\n\n{notice}\n\n{article}'), article)
        # The same words inside a short article are the article's own.
        short = f'Court notice.\n\n{article}'
        self.assertEqual(site._article_words(short), short)
        # The text a PDF dump starts with is a notice too.
        dump = ('# Extracted text - Hunters [s-1111111111]\n\nMachine-extracted from the embedded '
                'text layer of clip.pdf by `fha source extract`. A derived working copy.\n\n' + article)
        self.assertEqual(site._article_words(dump), article)

    def test_the_card_excerpt_starts_at_the_articles_own_words(self):
        # A typed-up record carries the transcriber's heading, its notice
        # that a program read it, a bracketed id and page labels; none of
        # that is the article.
        text = ('# Transcript - Hunters return [s-1111111111]\n\n'
                'Read and typed out from clipping.jpg by an AI pass. The image is the evidence of '
                'record; this text is an index into it, not a substitute for it.\n\n'
                '[Page 1]\n[s-1111111111]\n\n' + LONG_TEXT + '\n')
        excerpt = self._one_card(text)[5]
        self.assertTrue(excerpt.startswith('The hunting party came home'), excerpt)
        for stray in ('Transcript', 'AI pass', 'evidence', 's-1111111111', 'Page 1'):
            self.assertNotIn(stray, excerpt)

    def test_a_first_line_in_capitals_or_the_title_is_skipped(self):
        for n, first in enumerate(('HOME FROM THE MARSH CREEK.', 'Hunters return')):
            with self.subTest(first):
                excerpt = self._one_card(f'{first}\n{LONG_TEXT}')[5]
                self.assertTrue(excerpt.startswith('The hunting party'), excerpt)
                self.conn.execute('DELETE FROM sources')

    def test_a_clipping_with_no_words_on_file_still_gets_a_card_without_an_excerpt(self):
        self._article('s-1111111111', 'Picture only', None, people=(THOMAS,))
        self._config('  calendar: true\n')
        self._run()
        news = self._news()
        self.assertEqual([n[2] for n in news], ['Picture only'])
        self.assertEqual(news[0][5], '')

    def test_an_index_entry_made_from_another_record_is_not_a_card(self):
        self._article('s-1111111111', 'Index entry', LONG_TEXT, people=(THOMAS,))
        self.conn.execute("UPDATE sources SET source_class = 'derivative' WHERE id = ?",
                          ('s-1111111111',))
        self._article('s-2222222222', 'Real clipping', LONG_TEXT, people=(THOMAS,))
        self._config('  calendar: true\n')
        self._run()
        self.assertEqual([n[2] for n in self._news()], ['Real clipping'])

    def test_living_restricted_and_private_clippings_are_never_counted(self):
        self._seed_person(SECRET, 'Sealed Sam', surname='Sam', frontmatter_extra='restricted: by-request')
        self._seed_person(LIVE, 'Living Larry', living='true', surname='Larry')
        self._article('s-1111111111', 'Open article', LONG_TEXT, people=(THOMAS,))
        self._article('s-2222222222', 'Names the living', LONG_TEXT, people=(LIVE,))
        self._article('s-3333333333', 'Restricted article', LONG_TEXT, restricted=1)
        self._article('s-4444444444', 'Names the sealed', LONG_TEXT, people=(SECRET,))
        self._config('  calendar: true\n')
        self._run()
        text = (self.out_dir / 'data' / 'calendar-data.js').read_text(encoding='utf-8')
        self.assertEqual(self._data()['news'], {'12-20': 1})   # the open one alone
        for gone in ('Names the living', 'Restricted article', 'Names the sealed'):
            self.assertNotIn(gone, text)

    def test_a_clipping_alone_is_enough_for_the_week_panel(self):
        # No family dates at all, one clipping: the data file still counts it.
        self._article('s-1111111111', 'Hunters return', LONG_TEXT, people=(THOMAS,))
        self._config('  calendar: true\n')
        self._run()
        self.assertEqual(self._data()['events'], [])
        self.assertIn('data/calendar-data.js', self.home())


@unittest.skipUnless(HAS_NODE, 'node is not installed')
class HomeScriptTests(unittest.TestCase):
    """vendor/fha-home.js: the two name boxes, and the week around today."""

    def _run(self, script: str):
        r = subprocess.run(['node', '-e', 'const H = require(process.argv[1]);' + script,
                            str(HOME_JS)], capture_output=True, text=True, encoding='utf-8')
        if r.returncode != 0:
            raise AssertionError(r.stderr)
        return json.loads(r.stdout)

    def test_the_pickers_say_why_they_cannot_help(self):
        out = self._run('console.log(JSON.stringify(['
                        ' H.familyNote("p-1", "p-1", false, false),'
                        ' H.familyNote("p-1", "", true, false),'
                        ' H.familyNote("p-1", "p-2", false, false)]));')
        self.assertEqual(out, ['Pick two different people', 'No one by that name', ''])


    def _href(self, today, events=(), news=(), articles=False):
        data = {'events': [[md, 'birth', 1850, [0]] for md in events], 'news': {md: 1 for md in news}}
        return self._run(f'console.log(JSON.stringify(H.dayHref({json.dumps(data)},'
                         f' new Date({today[0]}, {today[1] - 1}, {today[2]}), {json.dumps(articles)})));')

    def test_the_calendar_links_open_the_nearest_day_with_something_on_it(self):
        day = (2026, 6, 15)
        self.assertEqual(self._href(day, ['06-15', '06-16'], ['06-14']), 'calendar/06.html#d-15')
        # A quiet day is not on the month's page: the nearest day is, one ahead first.
        self.assertEqual(self._href(day, ['06-13', '06-17']), 'calendar/06.html#d-17')
        self.assertEqual(self._href(day, ['06-20'], ['06-14']), 'calendar/06.html#d-14')
        # The line about articles goes to a day that has one.
        self.assertEqual(self._href(day, ['06-15'], ['06-18'], articles=True), 'calendar/06.html#d-18')
        # Across a month end and New Year, on the day's own month.
        self.assertEqual(self._href((2026, 12, 31), ['01-02']), 'calendar/01.html#d-2')
        self.assertEqual(self._href((2027, 1, 1), ['12-31']), 'calendar/12.html#d-31')
        # Nothing in the week: the month, and no day.
        self.assertEqual(self._href(day, ['08-01']), 'calendar/06.html')
        self.assertEqual(self._href(day), 'calendar/06.html')

    # - the family calendar's week (TOOLING 12, "This week in the family") -

    @staticmethod
    def _rec(md, kind='birth', year=1850, who='Ada'):
        """A test event: one person of its own."""
        return [md, kind, year, who]

    def _week(self, today, recs, years=0):
        """The ordered `md` and `who` of what the panel would show on `today`."""
        people = [[r[3], f'persons/{n}.html'] for n, r in enumerate(recs)]
        events = [[r[0], r[1], r[2], [n]] for n, r in enumerate(recs)]
        return self._run(
            f'const t = new Date({today[0]}, {today[1] - 1}, {today[2]});'
            f'const r = H.calendarWeek({json.dumps({"people": people, "events": events, "years": years})}, t);'
            f'const people = {json.dumps(people)};'
            'console.log(JSON.stringify(r.map(x => x.event[0] + " " + people[x.event[3][0]][0]'
            ' + (x.today ? " (today)" : ""))));')

    def test_the_week_runs_from_three_days_before_to_seven_days_after_today(self):
        recs = [self._rec(f'06-{d:02d}', who=f'd{d}') for d in range(8, 26)]
        got = self._week((2026, 6, 15), recs)
        # Five of the window's days, 12 to 22 June: the nearest to the 15th.
        self.assertEqual(got, ['06-15 d15 (today)', '06-16 d16', '06-14 d14', '06-17 d17', '06-13 d13'])
        edges = [self._rec(md, who=md) for md in ('06-11', '06-12', '06-22', '06-23')]
        self.assertEqual(self._week((2026, 6, 15), edges), ['06-12 06-12', '06-22 06-22'])

    def test_a_week_that_crosses_the_new_year_takes_days_on_both_sides(self):
        recs = [self._rec('01-03', who='jan'), self._rec('12-30', who='dec'),
                self._rec('12-28', who='before'), self._rec('01-08', who='later')]
        self.assertEqual(self._week((2026, 12, 31), recs), ['12-30 dec', '01-03 jan', '12-28 before'])
        self.assertEqual(self._week((2027, 1, 2), recs), ['01-03 jan', '12-30 dec', '01-08 later'])

    def test_29_february_counts_as_the_28th_in_a_year_without_one(self):
        recs = [self._rec('02-29', who='leapday')]
        self.assertEqual(self._week((2027, 2, 27), recs), ['02-29 leapday'])
        self.assertEqual(self._week((2027, 3, 4), recs), [])   # past the 28th, gone
        self.assertEqual(self._week((2028, 2, 27), recs), ['02-29 leapday'])
        self.assertEqual(self._week((2028, 3, 4), recs), [])

    def test_within_a_day_the_most_recent_year_comes_first(self):
        # A large tree has dozens of dates on any day; a relative used to see
        # the five oldest, from the 1500s, and no one she had heard of.
        recs = [self._rec('06-15', year=y, who=str(y)) for y in (1584, 1612, 1639, 1880, 1902, 1931, 1955)]
        recs.append(self._rec('06-16', year=1990, who='tomorrow'))
        self.assertEqual(self._week((2026, 6, 15), recs, years=150),
                         [f'06-15 {y} (today)' for y in (1955, 1931, 1902, 1880)] + ['06-16 tomorrow'])

    def test_older_dates_fill_only_the_places_left(self):
        recs = [self._rec('06-15', year=1612, who='old today'), self._rec('06-14', year=1601, who='older'),
                self._rec('06-18', year=1903, who='recent')]
        # Room for all three: today's is still first.
        self.assertEqual(self._week((2026, 6, 15), recs, years=150),
                         ['06-15 old today (today)', '06-14 older', '06-18 recent'])
        # A week with only older dates still shows them.
        self.assertEqual(self._week((2026, 6, 15), recs[:2], years=150),
                         ['06-15 old today (today)', '06-14 older'])
        # 150 years back from 2026 is 1876, that year with it.
        edge = [self._rec('06-20', year=y, who=str(y)) for y in (1875, 1876, 1877, 1878, 1879, 1880)]
        self.assertNotIn('06-20 1875', self._week((2026, 6, 15), edge, years=150))
        # No limit: nearness alone.
        near = [self._rec('06-15', year=1600, who='today')] + edge
        self.assertEqual(self._week((2026, 6, 15), near)[0], '06-15 today (today)')

    def test_a_year_still_to_come_never_takes_a_place(self):
        recs = [self._rec('06-15', year=2105, who='slip')]
        recs += [self._rec('06-16', year=1900 + n, who=f'n{n}') for n in range(5)]
        self.assertNotIn('06-15 slip (today)', self._week((2026, 6, 15), recs, years=150))

    def test_nothing_in_the_window_is_an_empty_list(self):
        self.assertEqual(self._week((2026, 6, 15), [self._rec('01-01')]), [])
        self.assertEqual(self._week((2026, 6, 15), []), [])

    def _printed(self, today, news):
        return self._run(f'console.log(JSON.stringify(H.printedLine({json.dumps({"news": news})},'
                         f' new Date({today[0]}, {today[1] - 1}, {today[2]}))));')

    def test_the_line_counts_the_articles_of_the_week(self):
        news = {'06-11': 50, '06-12': 2, '06-15': 3, '06-22': 1, '06-23': 50}
        self.assertEqual(self._printed((2026, 6, 15), news), '6 newspaper articles were printed in this week')
        self.assertEqual(self._printed((2026, 6, 15), {'06-16': 1}), '1 newspaper article was printed in this week')
        self.assertEqual(self._printed((2026, 6, 15), {'01-01': 4}), '')
        self.assertEqual(self._printed((2026, 6, 15), {}), '')
        self.assertEqual(self._printed((2027, 2, 27), {'02-29': 1}), '1 newspaper article was printed in this week')

    def test_a_line_reads_date_year_kind_and_people(self):
        out = self._run('console.log(JSON.stringify(['
                        ' H.calendarDate("06-04", 1850), H.CALENDAR_WORDS.death]));')
        self.assertEqual(out, ['4 June 1850', 'Died'])


if __name__ == '__main__':
    unittest.main()
