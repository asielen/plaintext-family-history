"""
test_site_place_layout.py: a place's page laid out like a person's page
(TOOLING §12 "Place", the span rule "Where they lived"; SPEC §9 summary,
§15 places and restricted places, §21 privacy).

What the owner gets: a relative who follows a link from Thomas's page to
Fairview lands on a page that looks like the one she left. A trail says
where Fairview is, a sentence says what it was, Key facts say when the
family was there and who, and a chart draws each person's years in the town
with the same bars Thomas's own page draws. The timeline tells what happened
there once (the wedding is one line, not two), the town's old names wait
behind "Show town history", and every source is numbered as on a person's
page. A living cousin recorded in Fairview is not drawn, named or counted.

Builds temp copies of the example archive; the committed copy is never
written. Expected answers come from the rules (SPEC, TOOLING), not from the
code's output.
"""

import contextlib
import importlib.util
import io
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

_spec = importlib.util.spec_from_file_location('fha_site_place_layout', ROOT / 'tools' / 'site.py')
site = importlib.util.module_from_spec(_spec)
sys.modules['fha_site_place_layout'] = site
_spec.loader.exec_module(site)

FAIRVIEW = 'l-7c1a9f4e22'
HOUSE = 'l-t5dgrd3rxj'          # 214 N 5th St, restricted: true
CEMETERY = 'l-cem0000000'       # added here: Fairview Cemetery, within Fairview
THOMAS = 'p-de957bcda1'
LOUISA = 'p-nf819w33dy'
CAROL = 'p-3c4d5e6f7g'          # living unknown
ALEX = 'p-0a1b2c3d4e'           # living unknown
CALEB = 'p-075114a0f8'          # died; given an undated claim at Fairview here
WEDDING_CLAIM = 'c-60730c8524'  # the marriage the Hartley-Cole wedding gathers
THOMAS_NOTES = 'sources/other/hartley-family-notes_s-fa1234567b.md'
OBITUARY_1948 = 'sources/newspaper/fairview-gazette-hartley-obituary-1948_s-vme3hhkdm1.md'


def _copy_example(dest: Path) -> Path:
    root = dest / 'archive'
    shutil.copytree(ROOT / 'example-archive', root,
                    ignore=shutil.ignore_patterns('generated', '.cache'))
    return root


def _add_claims(root: Path, source_rel: str, claim_yaml: str) -> None:
    path = root / source_rel
    text = path.read_text(encoding='utf-8')
    head, sep, tail = text.rpartition('```\n\n## Notes')
    assert sep, f'{source_rel} has no claims block to add to'
    path.write_text(head + '\n' + claim_yaml + sep + tail, encoding='utf-8', newline='')


def _set_up(root: Path) -> None:
    """Fairview Cemetery inside Fairview, Louisa buried there in 1948, and
    Caleb recorded in Fairview with no date."""
    reg = root / 'places' / 'places.yaml'
    reg.write_text(reg.read_text(encoding='utf-8').rstrip('\n')
                   + f'\n- id: {CEMETERY}\n  name: Fairview Cemetery\n  within: {FAIRVIEW}\n',
                   encoding='utf-8', newline='')
    _add_claims(root, OBITUARY_1948, (
        f'- value: Louisa May Hartley buried in Fairview Cemetery\n  id: c-cem0000001\n'
        f'  type: burial\n  persons:\n    - "[[{LOUISA}|Louisa May Denton]]"\n'
        f'  roles:\n    deceased: {LOUISA}\n  date: 1948-03\n  place: {CEMETERY}\n'
        '  status: accepted\n  reviewed: 2026-12-03\n'))
    _add_claims(root, THOMAS_NOTES, (
        f'- value: Caleb Comstock Hartley once kept a shop in Fairview\n  id: c-cem0000002\n'
        f'  type: residence\n  persons:\n    - "[[{CALEB}|Caleb Comstock Hartley]]"\n'
        f'  roles:\n    subject: {CALEB}\n  place: {FAIRVIEW}\n'
        '  status: accepted\n  reviewed: 2026-12-03\n'))


def _build(root: Path, out: Path, **mode):
    import index as index_mod
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        index_mod.build_index(root, {})
        res = site.run_site(root, out, **mode)
    assert res['status'] == 'ok', res['messages']
    return res


def _section(page: str, anchor: str) -> str:
    m = re.search(rf'<section[^>]*id="{anchor}".*?</section>', page, re.S)
    return m.group(0) if m else ''


def _text(fragment: str) -> str:
    return ' '.join(re.sub(r'<[^>]+>', ' ', fragment).split())


def _rows(page: str) -> list[str]:
    who = _section(page, 'who-was-here')
    return [_text(m) for m in re.findall(
        r'<div class="who-row(?! who-axis)[^"]*">(.*?)</div>', who, re.S)]


def _row_of(page: str, name: str) -> str:
    return next((r for r in _rows(page) if r.startswith(name)), '')


def _facts(page: str) -> dict[str, str]:
    m = re.search(r'<dl class="summary">(.*?)</dl>', page, re.S)
    pairs = re.findall(r'<dt>(.*?)</dt><dd>(.*?)</dd>', m.group(1), re.S) if m else []
    return {_text(k): v for k, v in pairs}


class SharedFairviewTests(unittest.TestCase):
    """One shared build of the example archive with the cemetery added."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        tmp = Path(cls._tmp.name)
        cls.root = _copy_example(tmp)
        _set_up(cls.root)
        cls.out = tmp / 'site'
        _build(cls.root, cls.out)
        cls.page = (cls.out / 'places' / f'{FAIRVIEW}.html').read_text(encoding='utf-8')
        cls.cemetery = (cls.out / 'places' / f'{CEMETERY}.html').read_text(encoding='utf-8')
        cls.thomas = (cls.out / 'persons' / f'{THOMAS}.html').read_text(encoding='utf-8')

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_the_trail_runs_down_the_hierarchy(self):
        trail = _text(re.search(r'<nav class="crumbs".*?</nav>', self.page, re.S).group(0))
        self.assertEqual(trail, 'Home › Places › USA › Kansas › Breton County')
        self.assertIn('href="../places.html"', self.page)

    def test_a_place_inside_a_town_ends_its_trail_at_the_town(self):
        nav = re.search(r'<nav class="crumbs".*?</nav>', self.cemetery, re.S).group(0)
        self.assertEqual(_text(nav), 'Home › Places › USA › Kansas › Breton County › Fairview')
        self.assertIn(f'href="{FAIRVIEW}.html">Fairview</a>', nav)

    def test_the_page_says_what_it_is_and_the_summary_is_the_first_paragraph(self):
        self.assertIn('<p class="page-kind">Place</p>', self.page)
        summary = re.search(r'<div class="person-summary record-summary">(.*?)</div>',
                            self.page, re.S).group(1)
        self.assertIn('Fairview is a small river town', summary)
        self.assertNotIn('depot clock', summary)      # the second paragraph
        self.assertIn('depot clock', _section(self.page, 'history'))

    def test_who_was_here_draws_the_same_years_as_the_persons_own_page(self):
        # The places down his timeline's edge: "In Fairview<br>1871 to 1885".
        at_fairview = [_text(y) for place, y in re.findall(
            r'<p class="tl-place[^"]*"><span><span class="visually-hidden">In </span>(.*?)<br>'
            r'<span class="tl-place-years">(.*?)</span>', self.thomas, re.S)
            if _text(place) == 'Fairview']
        self.assertTrue(at_fairview)
        # His page draws one stay, 1871 to 1885 (the 1883 hunting trip is
        # inside it); the place page marks his records here, "1871 to 1880,
        # 1885", the hunt elsewhere between. Both run from 1871 to 1885.
        self.assertEqual(at_fairview, ['1871 to 1885'])
        row = _row_of(self.page, 'Thomas Edward Hartley')
        self.assertTrue(row.startswith('Thomas Edward Hartley 1871 to 1880, 1885'), row)

    def test_a_bar_for_a_span_and_a_dot_for_one_record(self):
        who = _section(self.page, 'who-was-here')
        thomas = re.search(rf'<div class="who-row">(?:(?!</div>).)*?{THOMAS}\.html.*?</div>',
                           who, re.S).group(0)
        self.assertIn('class="who-bar"', thomas)      # 1871 to 1880
        ethel = next(m for m in re.findall(r'<div class="who-row">.*?</div>', who, re.S)
                     if 'Ethel Hartley' in m)
        self.assertIn('class="who-mark"', ethel)      # the 1880 census alone
        self.assertNotIn('class="who-bar"', ethel)

    def test_a_person_here_with_no_date_gets_a_dashed_row(self):
        row = _row_of(self.page, 'Caleb Comstock Hartley')
        self.assertIn('here for a period; dates not yet known', row)
        self.assertIn('who-unknown', _section(self.page, 'who-was-here'))

    def test_the_private_house_counts_as_the_town(self):
        # Thomas's "about 1885" residence is at the restricted house; the
        # shared page draws it in Fairview's row and never names the house.
        # (The 1883 hunt on the Marsh Creek places him elsewhere between, so
        # the span rule ends his first bar at 1880.)
        row = _row_of(self.page, 'Thomas Edward Hartley')
        self.assertTrue(row.startswith('Thomas Edward Hartley 1871 to 1880, 1885'), row)
        self.assertNotIn('214 N 5th St', self.page)
        self.assertNotIn(HOUSE, self.page)

    def test_an_address_page_draws_who_was_at_the_address(self):
        row = _row_of(self.cemetery, 'Louisa May Denton')
        self.assertTrue(row.startswith('Louisa May Denton 1948'), row)

    def test_living_cousins_are_not_drawn_named_or_counted(self):
        for text in (CAROL, ALEX, 'Carol Anne Simmons', 'Alex James Bradford'):
            self.assertNotIn(text, self.page)
        people = _facts(self.page)['People']
        shown = len(re.findall(r'class="stub-ref"|href="\.\./persons/', people))
        more = re.search(r'and (\d+) more', people)
        self.assertEqual(shown + (int(more.group(1)) if more else 0), len(_rows(self.page)))

    def test_key_facts_say_when_the_family_was_here_and_link_the_events(self):
        facts = _facts(self.page)
        self.assertTrue(_text(facts['Family here']).startswith('Records from 1871 to 2015'))
        self.assertIn('Hartley-Cole wedding</a>, 1871', facts['Events'])
        self.assertIn('Fairview Cemetery', facts['Places within'])
        self.assertIn('Fairview City', facts['Also known as'])
        self.assertIn('href="#records"', facts['Sources'])

    def test_the_source_count_is_the_list_it_links_to(self):
        count = int(re.match(r'(\d+) record', _text(_facts(self.page)['Sources'])).group(1))
        listed = len(re.findall(r'<li class="rrow" id="fn-\d+">', _section(self.page, 'records')))
        self.assertEqual(count, listed)

    def test_the_wedding_is_one_line_on_the_timeline(self):
        # The event and its record are one line, in the person page's words
        # ("A married B", plan W2), linking to the event's page.
        timeline = _section(self.page, 'timeline')
        lines = [li for li in re.findall(r'<li[^>]*>.*?</li>', timeline, re.S)
                 if 'married' in _text(li) and 'Margaret A. Cole' in li]
        self.assertEqual(len(lines), 1)
        self.assertIn('href="../events/', lines[0])

    def test_the_towns_old_name_waits_behind_the_switch(self):
        timeline = _section(self.page, 'timeline')
        self.assertIn('<input type="checkbox" class="tl-toggle" id="town-history">', timeline)
        self.assertIn('Show town history', timeline)
        line = re.search(r'<li class="tl-context">.*?</li>', timeline, re.S).group(0)
        self.assertIn('Called Fairview, Breton Co., Kansas Territory, USA', line)
        # The 1850s hold only the old name, so the whole decade hides with it.
        self.assertRegex(timeline, r'<div class="tl-group tl-group-context">\s*<h3>1850s</h3>')

    def test_citations_are_numbered_in_page_order(self):
        first = re.search(r'<sup class="fn-ref"><a href="[^"]*"[^>]*>(\d+)<', self.page).group(1)
        self.assertEqual(first, '1')
        self.assertIn('id="fn-1"', _section(self.page, 'records'))

    def test_the_menu_lists_only_sections_on_the_page(self):
        menu = re.search(r'<nav class="page-menu".*?</nav>', self.page, re.S).group(0)
        for anchor in re.findall(r'href="#([^"]+)"', menu):
            self.assertIn(f'id="{anchor}"', self.page)
        self.assertNotIn('#photos', menu)             # no photo here on this build

    def test_the_page_ends_with_how_to_cite_it(self):
        self.assertIn('<p class="cite-page">Cite this page: "Fairview, Breton County, '
                      'Kansas, USA."', self.page)
        self.assertRegex(self.page, r'Facts last checked \d{1,2} [A-Z][a-z]+ 2026\.')


class ThinPlaceTests(unittest.TestCase):
    """A place with little known: the head, who was there and its sources,
    and nothing else."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        tmp = Path(cls._tmp.name)
        cls.root = _copy_example(tmp)
        _set_up(cls.root)
        cls.out = tmp / 'site'
        _build(cls.root, cls.out)
        cls.page = (cls.out / 'places' / f'{CEMETERY}.html').read_text(encoding='utf-8')

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_only_what_is_known_is_shown(self):
        self.assertIn('id="who-was-here"', self.page)
        self.assertIn('id="timeline"', self.page)
        self.assertNotIn('id="history"', self.page)
        self.assertNotIn('id="stories"', self.page)
        self.assertNotIn('record-summary', self.page)
        self.assertNotIn('Show town history', self.page)


class LinkedPreviewTests(unittest.TestCase):
    """The owner's own copy draws everyone, the living cousins included."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        tmp = Path(cls._tmp.name)
        cls.root = _copy_example(tmp)
        _set_up(cls.root)
        cls.out = tmp / 'site'
        _build(cls.root, cls.out, linked=True)
        cls.page = (cls.out / 'places' / f'{FAIRVIEW}.html').read_text(encoding='utf-8')

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_the_preview_draws_the_living_too(self):
        self.assertTrue(_row_of(self.page, 'Carol Anne Simmons'))


class AxisAndYearsTests(unittest.TestCase):
    def test_the_axis_starts_and_ends_on_round_years(self):
        # It starts on a round year and ends the year after the last the records give.
        self.assertEqual(site._who_axis(1871, 1885), (1870, 1886, [1870, 1880]))

    def test_a_long_axis_takes_a_wider_step(self):
        start, end, ticks = site._who_axis(1871, 2015)
        self.assertEqual((start, end), (1860, 2016))
        self.assertLessEqual(len(ticks), 9)
        self.assertEqual(ticks[1] - ticks[0], 20)

    def test_family_years_join_only_where_spans_touch(self):
        self.assertEqual(site._family_years([(1880, 1880), (1871, 1885), (1895, 1903), (1948, 1948)]),
                         '1871 to 1885, 1895 to 1903, 1948')
        self.assertEqual(site._family_years([(1880, 1885), (1886, 1890)]), '1880 to 1890')


LODGE = 'sources/other/hartley-lodge-roster_s-3m7k9n2p4q.md'
BRADFORD_NOTES = 'sources/other/bradford-family-genealogy-notes_s-fc3456789d.md'
FAIRVIEW_PAGE = 'places/fairview_l-7c1a9f4e22.md'
OBITUARY_2015 = 'sources/newspaper/fairview-gazette-bradford-obituary-2015_s-fe5678901f.md'
JAMES = 'p-2b3c4d5e6f'


def _set_up_review_round(root: Path) -> None:
    """The cemetery and Caleb as above; Fairview's Description opening with
    a photo, a heading and a list before its first words; the lodge's 1882
    roll placed in Fairview; and living Carol in a Fairview club."""
    _set_up(root)
    page = root / FAIRVIEW_PAGE
    text = page.read_text(encoding='utf-8')
    text = text.replace('## Description\n',
                        '## Description\n![[s-a4pr5tpsmt|The depot about 1895]]\n\n'
                        '### The town\n\n- river\n- railroad\n\n', 1)
    page.write_text(text, encoding='utf-8', newline='')
    lodge = root / LODGE
    text = lodge.read_text(encoding='utf-8')
    text = text.replace('  value_org: Fairview Masonic Lodge No. 12\n',
                        f'  value_org: Fairview Masonic Lodge No. 12\n  place: {FAIRVIEW}\n', 1)
    lodge.write_text(text, encoding='utf-8', newline='')
    _add_claims(root, BRADFORD_NOTES, (
        f'- value: Carol Anne Simmons joined the Fairview Garden Club\n  id: c-cem0000003\n'
        f'  type: relationship\n  subtype: member-of\n  persons:\n'
        f'    - "[[{CAROL}|Carol Anne Simmons]]"\n  roles:\n    member: {CAROL}\n'
        f'  date: 1985\n  place: {FAIRVIEW}\n  value_org: Fairview Garden Club\n'
        '  status: accepted\n  reviewed: 2026-12-03\n'))
    # James's club, named only on his obituary, which the shared site
    # withholds (it names his living family).
    _add_claims(root, OBITUARY_2015, (
        f'- value: James Robert Bradford, member of the Fairview Rotary Club\n  id: c-cem0000004\n'
        f'  type: relationship\n  subtype: member-of\n  persons:\n'
        f'    - "[[{JAMES}|James Robert Bradford]]"\n  roles:\n    member: {JAMES}\n'
        f'  date: 2000\n  place: {FAIRVIEW}\n  value_org: Fairview Rotary Club\n'
        '  status: accepted\n  reviewed: 2026-12-03\n'))


class ReviewRoundTests(unittest.TestCase):
    """The fixes from the review of the place page: the summary is words,
    the head says "Home, N years", the source count counts real records,
    the town-history switch says what it will do, and the organizations the
    records name at the town link a search that finds them."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        tmp = Path(cls._tmp.name)
        cls.root = _copy_example(tmp)
        _set_up_review_round(cls.root)
        cls.out = tmp / 'site'
        _build(cls.root, cls.out)
        cls.page = (cls.out / 'places' / f'{FAIRVIEW}.html').read_text(encoding='utf-8')
        cls.search = (cls.out / 'data' / 'search-data.js').read_text(encoding='utf-8')

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_the_summary_is_the_first_paragraph_of_words(self):
        summary = re.search(r'<div class="person-summary record-summary">(.*?)</div>',
                            self.page, re.S).group(1)
        self.assertIn('Fairview is a small river town', summary)
        self.assertNotIn('<img', summary)
        self.assertNotIn('<figure', summary)
        self.assertNotIn('<ul', summary)
        # The picture, the heading and the list still open the History.
        history = _section(self.page, 'history')
        self.assertIn('<figure', history)
        self.assertIn('railroad', history)
        self.assertNotIn('Fairview is a small river town', history)

    def test_the_head_says_how_many_years_it_was_home(self):
        # The chart's spans: 1871 to 1885, 1895 to 1903, 1978 to 2012, and
        # single years that add none: 14 + 8 + 34.
        self.assertIn('<p class="record-tie">The records place the family here for 56 years in all</p>', self.page)

    def test_no_page_calls_a_place_the_family_home(self):
        for page in self.out.rglob('*.html'):
            self.assertNotIn('family home', page.read_text(encoding='utf-8').lower(), page)

    def test_the_source_count_matches_the_list(self):
        records = _section(self.page, 'records')
        # The obituary names the living widow but holds facts the site keeps:
        # it is listed, not as a withheld line, by its kind and year, since
        # its title shares a living son's name (SPEC 21).
        self.assertIn('Newspaper, 2015', records)
        self.assertNotIn('Obituary - James Robert Bradford', records)
        self.assertNotIn('Restricted - not included', records)
        real = len(re.findall(r'<li class="rrow" id="fn-\d+">', records))
        count = int(re.match(r'(\d+) record', _text(_facts(self.page)['Sources'])).group(1))
        self.assertEqual(count, real)

    def test_the_town_history_switch_says_hide_once_ticked(self):
        timeline = _section(self.page, 'timeline')
        self.assertIn('<span class="tl-show">Show town history</span>', timeline)
        self.assertIn('<span class="tl-hide">Hide town history</span>', timeline)
        css = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')
        self.assertIn('.tl-toggle:not(:checked) + .tl-toggle-label .tl-hide', css)
        self.assertIn('.tl-toggle:checked + .tl-toggle-label .tl-show', css)

    def test_organizations_link_a_search_that_finds_them(self):
        row = _facts(self.page)['Organizations']
        self.assertIn('href="../search.html?q=Fairview%20Masonic%20Lodge%20No.%2012"', row)
        self.assertIn('Fairview Masonic Lodge No. 12', row)
        m = re.search(r'"organizations":\s*(\[.*?\])', self.search, re.S)
        self.assertIsNotNone(m, 'the search file has no organizations group')
        self.assertIn('"name":"Fairview Masonic Lodge No. 12"', m.group(1))
        self.assertIn('"href":"sources/s-3m7k9n2p4q.html"', m.group(1))

    def test_an_organization_on_a_kept_record_links_a_search_that_finds_it(self):
        # Its only record, an obituary naming the living widow, is kept for
        # the dead man's facts and found by its safe label (SPEC 21), so the
        # club's name links a search that finds it, never an empty one.
        row = _facts(self.page)['Organizations']
        self.assertIn('Fairview Rotary Club', row)
        self.assertIn('Rotary%20Club', row)
        m = re.search(r'"organizations":\s*(\[.*?\])', self.search, re.S)
        self.assertIn('"name":"Fairview Rotary Club"', m.group(1))

    def test_a_living_members_club_is_never_named(self):
        for text in ('Fairview Garden Club', 'Garden Club'):
            self.assertNotIn(text, self.page)
            self.assertNotIn(text, self.search)


class OrganizationsIndexTests(unittest.TestCase):
    def test_the_index_keeps_each_claims_organization(self):
        import index as index_mod
        with tempfile.TemporaryDirectory() as tmp:
            root = _copy_example(Path(tmp))
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                index_mod.build_index(root, {})
            import sqlite3
            conn = sqlite3.connect(str(root / '.cache' / 'index.sqlite'))
            try:
                orgs = {r[0] for r in conn.execute(
                    "SELECT value_org FROM claims WHERE value_org IS NOT NULL AND value_org != ''")}
            finally:
                conn.close()
        self.assertEqual(orgs, {'Fairview Masonic Lodge No. 12'})


class HomeYearsTests(unittest.TestCase):
    def test_home_years_add_up_the_spans_and_nothing_else(self):
        self.assertEqual(site._home_years([(1871, 1885), (1880, 1880), (1895, 1903), (1948, 1948)]), 22)
        self.assertEqual(site._home_years([(1880, 1880)]), 0)


NOTICE_1871 = 'sources/newspaper/1871-marriage-notice-fairview_s-ea61339378.md'
PLACE_TEMPLATE = ROOT / 'tools' / 'templates' / 'place.html'


class TimelineLineTests(unittest.TestCase):
    """The timeline's lines: no spaced hyphen as punctuation, footnotes
    numbered in the order a reader meets them, and an event's line keeping
    what its member records say about how sure they are and where they are."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        tmp = Path(cls._tmp.name)
        cls.root = _copy_example(tmp)
        _set_up(cls.root)
        # The wedding's one member claim is rated low.
        notice = cls.root / NOTICE_1871
        text = notice.read_text(encoding='utf-8')
        notice.write_text(text.replace('  confidence: high\n', '  confidence: low\n', 1),
                          encoding='utf-8', newline='')
        cls.out = tmp / 'site'
        _build(cls.root, cls.out)
        cls.page = (cls.out / 'places' / f'{FAIRVIEW}.html').read_text(encoding='utf-8')

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def _line(self, words: str) -> str:
        timeline = _section(self.page, 'timeline')
        return next(li for li in re.findall(r'<li[^>]*>.*?</li>', timeline, re.S) if words in li)

    def test_no_spaced_hyphen_stands_in_for_punctuation(self):
        # The date stands alone in its own column (plan W2), with no
        # punctuation joining it to the line.
        self.assertRegex(_text(self._line('living here')),
                         r'^June 1880 Thomas Edward Hartley ?, Margaret A\. Cole')
        self.assertRegex(_text(self._line('Called Fairview')), r'^1858 to 1861 Place history Called')
        template = PLACE_TEMPLATE.read_text(encoding='utf-8')
        self.assertNotIn('{% if e.date %} - {% endif %}', template)
        self.assertNotIn('}} - {{ e.html }}', template)
        self.assertNotIn(' - parked ', template)

    def test_footnotes_are_numbered_in_the_order_a_reader_meets_them(self):
        first_seen = []
        for n in re.findall(r'<sup class="fn-ref"><a href="[^"]*"[^>]*>(\d+)<', self.page):
            if int(n) not in first_seen:
                first_seen.append(int(n))
        self.assertEqual(first_seen, sorted(first_seen))
        self.assertEqual(first_seen[0], 1)

    def test_an_events_line_keeps_its_records_low_confidence(self):
        self.assertIn('low confidence', self._line('married Margaret A. Cole'))

    def test_an_events_line_cites_its_member_record_by_its_row(self):
        # The funeral's obituary names the living widow; it keeps its row
        # and its number, and the event's line points at it (SPEC 21).
        records = _section(self.page, 'records')
        obit = re.search(r'<li class="rrow" id="fn-(\d+)">(?:(?!</li>).)*?s-fe5678901f\.html',
                         records, re.S).group(1)
        line = self._line('Funeral of James Robert Bradford')
        self.assertIn('href="../sources/s-fe5678901f.html"', line)
        self.assertIn(f'>{obit}</a></sup>', line)


if __name__ == '__main__':
    unittest.main()
