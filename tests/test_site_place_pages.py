"""
test_site_place_pages.py: the Places list, a place's page, the family map
and the graves list as the owner's December 2026 review asked for them
(plan Part 4, W1 to W7 and Z2; TOOLING §12 "Indexes", "Place", "Family
map", "Graves to visit"; SPEC §15 places, §21 privacy).

What a relative gets: the Places list opens with a small map of where the
places are and a switch to the family map, finds a place by name or kind,
and shows each place with its picture, what it is, where, the years the
family was there and how many people and records. A place's page tells
what happened there in the same short lines as a person's page ("Louisa
May Denton buried at Fairview Cemetery"), with Key facts beside the map,
an Elsewhere box under it, and the photos opening in the photo pop-up. The
family map lets her pick a person by typing a name, and the graves list
is a block per burial place she can print as a checklist.

Builds temp copies of the example archive; the committed copy is never
written. Expected answers come from the rules (the plan, SPEC, TOOLING),
not from the code's output.
"""

import atexit
import contextlib
import importlib.util
import io
import json
import re
import shutil
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

_spec = importlib.util.spec_from_file_location('fha_site_place_pages', ROOT / 'tools' / 'site.py')
site = importlib.util.module_from_spec(_spec)
sys.modules['fha_site_place_pages'] = site
_spec.loader.exec_module(site)

FAIRVIEW = 'l-7c1a9f4e22'
HOUSE = 'l-t5dgrd3rxj'          # 214 N 5th St, restricted: true
EASTON = 'l-hs0wwyd15z'
CEMETERY = 'l-cem0000000'       # added here: Fairview Cemetery, within Fairview
LOUISA = 'p-nf819w33dy'
THOMAS = 'p-de957bcda1'
CAROL = 'p-3c4d5e6f7g'          # living unknown
OBITUARY_1948 = 'sources/newspaper/fairview-gazette-hartley-obituary-1948_s-vme3hhkdm1.md'
PORTRAIT = 'sources/photos/thomas-hartley-studio-portrait_s-a4pr5tpsmt.md'
FAMILY_NOTES = 'sources/other/hartley-family-notes_s-fa1234567b.md'
CHROME = next((c for c in (shutil.which('chrome'), shutil.which('google-chrome'), shutil.which('chromium'),
                           r'C:\Program Files\Google\Chrome\Application\chrome.exe')
               if c and Path(c).is_file()), None)
# The photo index reads the keywords inside the example's photos with
# exiftool. Where it is not installed (CI) the site is built without the
# photo catalog, and only the tests that look at photos are skipped.
EXIFTOOL = shutil.which('exiftool')
needs_photos = unittest.skipUnless(EXIFTOOL, 'exiftool is not installed - the photo index needs it; '
                                             'these run on a machine that has it')


def _add_claims(root: Path, source_rel: str, claim_yaml: str) -> None:
    path = root / source_rel
    text = path.read_text(encoding='utf-8')
    head, sep, tail = text.rpartition('```\n\n## Notes')
    assert sep, f'{source_rel} has no claims block to add to'
    path.write_text(head + '\n' + claim_yaml + sep + tail, encoding='utf-8', newline='')


def _set_up(root: Path) -> None:
    """Fairview Cemetery (a cemetery, pinned) inside Fairview, and Louisa
    buried there in March 1948."""
    reg = root / 'places' / 'places.yaml'
    reg.write_text(reg.read_text(encoding='utf-8').rstrip('\n')
                   + f'\n- id: {CEMETERY}\n  name: Fairview Cemetery\n  kind: cemetery\n'
                     f'  within: {FAIRVIEW}\n  coords: [39.79, -95.62]\n',
                   encoding='utf-8', newline='')
    _add_claims(root, OBITUARY_1948, (
        f'- value: Louisa May Hartley buried in Fairview Cemetery\n  id: c-cem0000001\n'
        f'  type: burial\n  persons:\n    - "[[{LOUISA}|Louisa May Denton]]"\n'
        f'  roles:\n    deceased: {LOUISA}\n  date: 1948-03\n  place: {CEMETERY}\n'
        '  status: accepted\n  reviewed: 2026-12-03\n'))


def _build(root: Path, out: Path, **mode):
    import index as index_mod
    import photoindex
    from _lib import load_fha_yaml
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        index_mod.build_index(root, {})
        # The photo catalog, as `fha photoindex` leaves it, so the place
        # pages have their photos (only where exiftool can read them).
        if EXIFTOOL:
            photoindex.run_scan(root, load_fha_yaml(root))
        res = site.run_site(root, out, **mode)
    assert res['status'] == 'ok', res['messages']
    return res


def _text(fragment: str) -> str:
    return ' '.join(re.sub(r'<[^>]+>', ' ', fragment).split())


def _section(page: str, anchor: str) -> str:
    m = re.search(rf'<section[^>]*id="{anchor}".*?</section>', page, re.S)
    return m.group(0) if m else ''


_TMP: tempfile.TemporaryDirectory | None = None


def _shared_site() -> Path:
    """One shared build of the example archive with the cemetery added,
    made once for the whole module."""
    global _TMP
    if _TMP is None:
        # Cleaned at exit, not in tearDownModule: with --dist loadscope a
        # worker may finish this module between two of its classes and come
        # back, so the build has to outlive the module's teardown.
        # Kept only once the build has worked, so a failed build fails every
        # class with its own error, not a later one with a half-built site.
        made = tempfile.TemporaryDirectory()
        atexit.register(made.cleanup)
        tmp = Path(made.name)
        root = tmp / 'archive'
        shutil.copytree(ROOT / 'example-archive', root,
                        ignore=shutil.ignore_patterns('generated', '.cache'))
        _set_up(root)
        # These tests drive the filter bar and its pages, which a list of a
        # dozen places or fewer leaves out (test_site_polish_places.py), so
        # the bar is asked for at any length.
        with unittest.mock.patch.object(site, '_LIST_BAR_FROM', 0):
            _build(root, tmp / 'site')
        _TMP = made
    return Path(_TMP.name) / 'site'


class _Shared(unittest.TestCase):
    """Pages of the one shared build."""

    @classmethod
    def setUpClass(cls):
        cls.out = _shared_site()

    def page(self, rel: str) -> str:
        return (self.out / rel).read_text(encoding='utf-8')

    def probe(self, rel: str, script: str, width: int = 1050, hash_: str = '') -> object:
        """Run `script` (a function body that returns a JSON-able value)
        in a tab of the run's one headless Chrome on a copy of a built page,
        once the page is ready (loaded, its pictures in, its late scripts run
        and its lists drawn), and return what it gave. The copy sits beside
        the page, so its links, styles and pictures resolve; its pictures
        load at once."""
        from _cdp import PAGE_READY, Cdp
        src = self.out / rel
        html_text = src.read_text(encoding='utf-8').replace(' loading="lazy"', '')
        copy = src.with_name('_probe_' + src.name)
        copy.write_text(html_text, encoding='utf-8')
        cdp = Cdp(CHROME, width, 900, shared=True)
        try:
            cdp.open(copy.as_uri() + (('#' + hash_) if hash_ else ''))
            cdp.wait_for('(function (w, d) { return ' + PAGE_READY + ' && (!w.FhaIndex || Array.prototype.every.call('
                         "d.querySelectorAll('.index-page[data-index]'), function (r) { return r.hasAttribute('data-drawn'); }));"
                         ' })(window, document)', 60, 'the page and its lists to be ready')
            out = cdp.value('JSON.stringify((function () {' + script + '})())')
        finally:
            cdp.close()
            copy.unlink()
        return json.loads(out)


_TOWN: tempfile.TemporaryDirectory | None = None


def _town_site() -> Path:
    """A second build of the plain example archive (no cemetery added):
    Thomas buried in Fairview, the town, his studio portrait's record naming
    Fairview, and a residence record at Fairview naming him with his living
    cousin Carol."""
    global _TOWN
    if _TOWN is None:
        made = tempfile.TemporaryDirectory()
        atexit.register(made.cleanup)
        tmp = Path(made.name)
        root = tmp / 'archive'
        shutil.copytree(ROOT / 'example-archive', root,
                        ignore=shutil.ignore_patterns('generated', '.cache'))
        portrait = root / PORTRAIT
        text = portrait.read_text(encoding='utf-8')
        portrait.write_text(text.replace('people:\n', f'places: ["[[{FAIRVIEW}|Fairview]]"]\npeople:\n', 1),
                            encoding='utf-8', newline='')
        _add_claims(root, FAMILY_NOTES, (
            f'- value: Thomas Edward Hartley buried in Fairview\n  id: c-town000001\n'
            f'  type: burial\n  persons:\n    - "[[{THOMAS}|Thomas Edward Hartley]]"\n'
            f'  roles:\n    deceased: {THOMAS}\n  date: 1910\n  place: {FAIRVIEW}\n'
            '  status: accepted\n  reviewed: 2026-12-03\n'
            '- value: Thomas Edward Hartley and Carol Simmons lived in Fairview\n  id: c-town000002\n'
            f'  type: residence\n  persons:\n    - "[[{THOMAS}|Thomas Edward Hartley]]"\n'
            f'    - "[[{CAROL}|Carol Anne Simmons]]"\n  date: 1890\n  place: {FAIRVIEW}\n'
            '  status: accepted\n  reviewed: 2026-12-03\n'))
        _build(root, tmp / 'site')
        _TOWN = made
    return Path(_TOWN.name) / 'site'


class _Town(_Shared):
    """Pages of the second build."""

    @classmethod
    def setUpClass(cls):
        cls.out = _town_site()


class PlacesListTests(_Shared):
    """W1: the Places list is an interface, not a tree of words."""

    def rows(self) -> list[str]:
        """Each place in the tree: its row, or its name on its level."""
        page = self.page('places.html')
        return re.findall(r'<li class="prow"[^>]*>.*?</li>|<a [^>]*data-place=[^>]*>.*?</a>', page, re.S)

    def test_a_drawn_map_of_the_places_runs_across_the_top(self):
        page = self.page('places.html')
        m = re.search(r'<figure class="drawn-map dm-wide">.*?</figure>', page, re.S)
        self.assertIsNotNone(m, 'no wide drawn map on the Places list')
        self.assertIn(f'href="places/{FAIRVIEW}.html"', m.group(0))
        self.assertIn('class="dm-svg dm-xl"', m.group(0))
        self.assertLess(page.index('drawn-map'), page.index('data-index-list'))

    def test_list_and_map_are_one_switch_and_the_graves_a_button(self):
        page = self.page('places.html')
        nav = re.search(r'<nav class="seg seg-links"[^>]*>.*?</nav>', page, re.S)
        self.assertIsNotNone(nav)
        self.assertRegex(nav.group(0), r'<a href="places.html" aria-current="page">.*?List</a>')
        self.assertRegex(nav.group(0), r'<a href="map.html">.*?Map</a>')
        self.assertRegex(page, r'<a class="ctl[^"]*" href="graves.html">.*?Graves to visit</a>')
        # The map is no longer reached through one word in the lede.
        lede = re.search(r'<p class="index-lede">(.*?)</p>', page, re.S).group(1)
        self.assertNotIn('map.html', lede)

    def test_the_map_page_carries_the_same_switch(self):
        page = self.page('map.html')
        nav = re.search(r'<nav class="seg seg-links"[^>]*>.*?</nav>', page, re.S)
        self.assertIsNotNone(nav)
        self.assertRegex(nav.group(0), r'<a href="map.html" aria-current="page">')
        self.assertRegex(nav.group(0), r'<a href="places.html">')

    def test_kinds_are_pills_with_counts_and_no_list_by_kind_follows(self):
        page = self.page('places.html')
        pills = re.search(r'<div class="fbar-pills"[^>]*data-filter="kind">.*?</div>', page, re.S)
        self.assertIsNotNone(pills)
        labels = [_text(b) for b in re.findall(r'<button[^>]*class="pill"[^>]*>(.*?)</button>',
                                               pills.group(0), re.S)]
        # Most places first; a tie keeps the order of the list of kinds;
        # places with no kind last.
        self.assertEqual(labels, ['All 3', 'Towns and cities 1', 'Cemeteries 1', 'Other places 1'])
        self.assertNotIn('Places by kind', page)
        self.assertNotIn('place-kinds', page)

    def test_the_bar_sorts_searches_and_pages(self):
        page = self.page('places.html')
        self.assertIn('data-index-q', page)
        sort = re.search(r'<select data-select="sort">(.*?)</select>', page, re.S)
        self.assertIsNotNone(sort)
        self.assertEqual(re.findall(r'<option value="(\w+)"', sort.group(1)),
                         ['area', 'name', 'people', 'records', 'year'])
        self.assertIn('data-index-pager', page)

    def test_every_row_has_a_picture_or_the_place_charm(self):
        rows = self.rows()
        self.assertEqual(len(rows), 3)
        for row in rows:
            # A level hands its picture to the row a search makes of it.
            self.assertRegex(row, r'<span class="prow-face is-(pic|charm)"[^>]*><img src="[^"]+"'
                                  r'|data-(pic|charm)="[^"]+"')
        easton = next(r for r in rows if f'places/{EASTON}.html' in r)
        self.assertIn('page-place', easton)

    @needs_photos
    def test_a_place_with_photos_shows_one(self):
        fairview = next(r for r in self.rows() if f'places/{FAIRVIEW}.html' in r)
        self.assertRegex(fairview, r'data-pic="media/')

    def test_the_tree_goes_from_the_country_down(self):
        listing = re.search(r'<div class="place-tree.*?</div>', self.page('places.html'), re.S).group(0)
        heads = [_text(h) for h in re.findall(r'<span class="plevel-name">(.*?)</span> <span class="plevel-n">',
                                              listing, re.S)]
        self.assertEqual(heads[:2], ['USA', 'Kansas › Breton County › Fairview'])
        order = re.findall(r'href="places/(l-\w+)\.html"', listing)
        self.assertEqual(order, [FAIRVIEW, CEMETERY, EASTON])

    def test_a_row_says_kind_where_years_and_counts(self):
        fairview = next(r for r in self.rows() if f'places/{FAIRVIEW}.html' in r)
        # The first and last years only: the place's page draws the gaps.
        self.assertRegex(fairview, r'data-line="Town · Breton County, Kansas · family here \d{4} to \d{4}"')
        self.assertRegex(fairview, r'data-years="\d+ people · \d+ records"')
        cemetery = next(r for r in self.rows() if f'places/{CEMETERY}.html' in r)
        self.assertIn('data-line="Cemetery · Fairview, Breton County', cemetery)
        # In the tree the levels over the row already say where it is.
        self.assertEqual(_text(cemetery), 'Fairview Cemetery Cemetery · family here 1948 1 person · 1 record')

    def test_rows_carry_what_the_filters_and_sorts_read(self):
        row = next(r for r in self.rows() if f'places/{CEMETERY}.html' in r)
        self.assertIn('data-f-kind="cemetery"', row)
        self.assertIn('data-s-people="1"', row)
        self.assertIn('data-s-records="1"', row)
        self.assertRegex(row, r'data-s-year="1948"')

    def test_a_restricted_house_is_on_no_list_and_no_map(self):
        page = self.page('places.html')
        self.assertNotIn(HOUSE, page)
        self.assertNotIn('214 N 5th', page)


class PlaceTimelineTests(_Shared):
    """W2: a place's timeline reads like a person's (plan A)."""

    def lines(self, lid=FAIRVIEW) -> list[str]:
        sec = _section(self.page(f'places/{lid}.html'), 'timeline')
        return re.findall(r'<li[^>]*>.*?</li>', sec, re.S)

    def line_with(self, words: str, lid=FAIRVIEW) -> str:
        for line in self.lines(lid):
            if words in _text(line):
                return line
        self.fail(f'no timeline line with {words!r}: {[_text(x) for x in self.lines(lid)]}')

    def test_lines_are_the_person_pages_marked_lines(self):
        sec = _section(self.page(f'places/{FAIRVIEW}.html'), 'timeline')
        self.assertIn('<ul class="tl">', sec)
        self.assertRegex(sec, r'<li class="[^"]*tl-marked[^"]*"><img class="tl-mark" src="[^"]*mark-')
        self.assertRegex(sec, r'<span class="tl-date">(<time[^>]*>)?22 April 1898(</time>)?</span>')

    def test_a_burial_names_who_and_the_place_within_never_the_town(self):
        line = self.line_with('buried')
        what = _text(re.search(r'<span class="tl-what">(.*?)</span></li>', line, re.S).group(1))
        self.assertTrue(what.startswith('Louisa May Denton buried at Fairview Cemetery'), what)
        self.assertIn('mark-buried', line)
        self.assertIn(f'href="../persons/{LOUISA}.html"', line)

    def test_a_marriage_is_one_short_line_with_both_names(self):
        line = self.line_with('Harriet Frances Webb')
        what = _text(re.search(r'<span class="tl-what">(.*?)</span></li>', line, re.S).group(1))
        self.assertTrue(what.startswith('Calvin George Hartley married Harriet Frances Webb'), what)
        self.assertNotIn('Fairview, Kansas', what)
        self.assertNotIn('1898', what)

    def test_a_wedding_event_links_the_event_and_names_the_couple(self):
        line = self.line_with('Margaret A. Cole')
        self.assertIn('tl-event', line)
        self.assertRegex(line, r'<a href="\.\./events/[^"]+">Thomas Edward Hartley married Margaret A. Cole</a>')

    def test_a_residence_at_an_address_says_living_at(self):
        line = self.line_with('214 North 5th Street')
        self.assertIn('Thomas Edward Hartley and Margaret A. Cole living at 214 North 5th Street',
                      _text(line))

    def test_a_line_with_more_to_say_keeps_its_words_without_date_or_town(self):
        line = self.line_with('at her home')
        what = _text(re.search(r'<span class="tl-what">(.*?)</span></li>', line, re.S).group(1))
        self.assertTrue(what.startswith('Louisa May Denton died at her home'), what)
        self.assertNotIn('1948', what)
        self.assertNotIn('Fairview', what)

    def test_town_history_is_a_switch(self):
        page = self.page(f'places/{FAIRVIEW}.html')
        self.assertRegex(page, r'<input type="checkbox" class="tl-toggle" id="town-history"[^>]*>'
                               r'<label for="town-history" class="toggle tl-toggle-label">')


class PlaceHeaderTests(_Shared):
    """W3: Key facts left, the map right, an Elsewhere box under it."""

    def test_the_map_has_an_elsewhere_box_and_key_facts_no_map_row(self):
        page = self.page(f'places/{FAIRVIEW}.html')
        rail = re.search(r'<div class="place-rail">.*?</aside>\s*</div>', page, re.S)
        self.assertIsNotNone(rail)
        box = re.search(r'<aside id="elsewhere"[^>]*>(.*?)</aside>', rail.group(0), re.S).group(1)
        self.assertIn('openstreetmap.org/?mlat=39.8', box)
        self.assertIn('openstreetmap.org/directions', box)
        self.assertIn(f'href="../map.html#place={FAIRVIEW}"', box)
        facts = re.search(r'<dl class="summary">(.*?)</dl>', page, re.S).group(1)
        self.assertNotRegex(facts, r'>Map</dt>')

    def test_counts_in_key_facts_are_the_links(self):
        facts = re.search(r'<dl class="summary">(.*?)</dl>', self.page(f'places/{FAIRVIEW}.html'), re.S).group(1)
        self.assertRegex(facts, r'<a href="#records">\d+ records</a>')
        self.assertNotIn('see the list', facts)


class WhoWasHereTests(_Shared):
    """W4: thicker bars in branch colours, a portrait dot, the ties on hover."""

    def test_rows_have_a_face_a_branch_colour_and_their_ties(self):
        sec = _section(self.page(f'places/{FAIRVIEW}.html'), 'who-was-here')
        rows = re.findall(r'<div class="who-row(?! who-axis)[^"]*"[^>]*>.*?</div>', sec, re.S)
        self.assertTrue(rows)
        for row in rows:
            self.assertRegex(row, r'style="--who:var\(--branch-\d\)"')
            self.assertRegex(row, r'<span class="who-face[^"]*"[^>]*><img src="[^"]+"')
            self.assertIn('class="who-ties"', row)


class PlacePhotosAndRecordsTests(_Shared):
    """W5: the strip opens the pop-up; Sources are record rows."""

    @needs_photos
    def test_the_photo_strip_opens_the_popup_and_keeps_each_photos_shape(self):
        page = self.page(f'places/{FAIRVIEW}.html')
        # The person page's strip (`photo_strip` in _page.html).
        strip = re.search(r'<ul class="pcards pcards-strip[^"]*"[^>]*>.*?</ul>', page, re.S)
        self.assertIsNotNone(strip)
        self.assertIn('data-popup-group', strip.group(0))
        self.assertIn('data-popup="', strip.group(0))
        ratios = [int(w) / int(h) for w, h in
                  re.findall(r'<img src="[^"]*" alt="" width="(\d+)" height="(\d+)"', strip.group(0))]
        self.assertTrue(ratios)
        # The owner's clamp: 1:2 to 2:1.
        for r in ratios:
            self.assertGreaterEqual(r, 0.5)
            self.assertLessEqual(r, 2.0)
        self.assertIn('vendor/fha-popup.js', page)

    def test_sources_are_record_rows_that_keep_their_footnote_numbers(self):
        sec = _section(self.page(f'places/{FAIRVIEW}.html'), 'records')
        self.assertIn('<ul class="rrows">', sec)
        self.assertRegex(sec, r'<li class="rrow[^"]*" id="fn-1">')
        self.assertRegex(sec, r'<span class="rrow-num">1</span>')


class FamilyMapTests(_Shared):
    """W6: the family map's person picker, slider and panel."""

    def test_the_person_picker_is_a_typed_box_with_faces(self):
        page = self.page('map.html')
        self.assertIn('<input id="fha-map-journey" type="search"', page)
        self.assertNotIn('<select id="fha-map-journey"', page)
        data = json.loads(re.search(r'<script type="application/json" id="fha-map-data">(.*?)</script>',
                                    page, re.S).group(1))
        for j in data['journeys']:
            self.assertTrue(j['face'])

    def test_the_slider_buttons_are_controls(self):
        page = self.page('map.html')
        self.assertRegex(page, r'<button type="button" id="fha-map-play" class="ctl')
        self.assertRegex(page, r'<button type="button" id="fha-map-all" class="ctl')

    def test_the_plain_lists_are_place_rows_and_moves_in_words(self):
        page = self.page('map.html')
        self.assertIn('<ul class="prows', page)
        self.assertIn('Each person’s moves, in words', page)

    def test_the_map_page_sits_under_places_in_the_menu(self):
        page = self.page('map.html')
        self.assertRegex(page, r'<a href="\./places\.html"[^>]*aria-current="page"')


class GravesTests(_Shared):
    """Z2: a map of burial places and a printable block per place."""

    def test_a_drawn_map_of_the_burial_places(self):
        page = self.page('graves.html')
        m = re.search(r'<figure class="drawn-map[^"]*">.*?</figure>', page, re.S)
        self.assertIsNotNone(m)
        self.assertIn(f'places/{CEMETERY}.html', m.group(0))

    def test_each_place_has_directions_and_print_and_person_rows(self):
        page = self.page('graves.html')
        block = re.search(r'<section id="grave-place-\d+"[^>]*>.*?</section>', page, re.S).group(0)
        self.assertRegex(block, r'<a class="ctl" href="https://www.openstreetmap.org/directions')
        self.assertRegex(block, r'<button type="button" class="ctl[^"]*" data-print-block hidden>')
        self.assertIn('<ul class="prows grave-rows">', block)
        self.assertRegex(block, r'<span class="prow-face is-(pic|charm)"[^>]*><img src="[^"]*(mark-buried|media/)')

    def test_the_internet_note_is_gone(self):
        self.assertNotIn('need an internet connection', self.page('graves.html'))



class MenuTests(_Shared):
    """W7 (decision 17): Places and the family map are one menu entry."""

    def test_no_page_has_a_map_item_in_its_menu(self):
        for page in sorted(self.out.rglob('*.html')):
            nav = re.search(r'<nav class="site-nav"[^>]*>(.*?)</nav>', page.read_text(encoding='utf-8'), re.S)
            if nav is None:
                continue
            with self.subTest(str(page.relative_to(self.out))):
                self.assertNotIn('map.html', nav.group(1))

    def test_places_is_the_current_item_on_the_map_and_graves_pages(self):
        for rel in ('map.html', 'graves.html', 'places.html'):
            with self.subTest(rel):
                nav = re.search(r'<nav class="site-nav"[^>]*>(.*?)</nav>', self.page(rel), re.S).group(1)
                self.assertRegex(nav, r'<a href="\./places\.html" aria-current="page">Places</a>')

    def test_the_map_is_still_reached_from_places_and_keeps_its_address(self):
        self.assertTrue((self.out / 'map.html').is_file())
        self.assertIn('href="map.html"', self.page('places.html'))


@unittest.skipUnless(CHROME, 'Chrome is not installed')
class InTheBrowserTests(_Shared):
    """What a reader's browser actually draws, not what the page asks for."""

    @needs_photos
    def test_the_photo_row_draws_each_photo_in_its_own_shape(self):
        # The owner's rule: nothing between 1:2 and 2:1 is cropped.
        got = self.probe(f'places/{FAIRVIEW}.html', """
            return [].map.call(document.querySelectorAll('.pcards-strip img:not(.pcard-charm)'), function (i) {
              return [i.naturalWidth, i.naturalHeight, i.clientWidth, i.clientHeight]; });""")
        self.assertTrue(got)
        for nw, nh, cw, ch in got:
            self.assertTrue(nw and nh and ch, (nw, nh, cw, ch))
            want = min(max(nw / nh, 0.5), 2.0)
            self.assertAlmostEqual(cw / ch, want, delta=0.03 * want, msg=(nw, nh, cw, ch))

    def test_a_search_lists_the_matches_a_to_z(self):
        got = self.probe('places.html', """
            return [].filter.call(document.querySelectorAll('[data-index-list] > li.prow'), function (li) {
              return !li.hidden; }).map(function (li) { return li.querySelector('.prow-main a').textContent; });""",
                         hash_='q=e')
        self.assertEqual(got, ['Easton', 'Fairview', 'Fairview Cemetery'])

    def test_the_map_across_the_places_list_is_no_wider_than_the_list(self):
        got = self.probe('places.html', """
            var f = document.querySelector('.drawn-map').getBoundingClientRect();
            var l = document.querySelector('.place-tree').getBoundingClientRect();
            return [f.left, f.right, l.left, l.right];""", width=1440)
        fl, fr, ll, lr = got
        self.assertLessEqual(fr - fl, lr - ll + 1, got)


class DrawnMapLabelTests(unittest.TestCase):
    """A map across a list page names its busiest places first even where
    pins crowd (finding 5), and never under a pin (delta S1, tested in
    test_site_drawn_map)."""

    def test_the_busiest_place_keeps_its_label_in_a_cluster(self):
        # A busy town ringed close by small places, as Kansas reads at a
        # country's scale, closed on every side: it is still named, whole.
        pins = [{'name': 'Fairview', 'href': 'f.html', 'count': 50, 'lat': 39.0, 'lon': -95.0}]
        d = 0.3
        ring = ((0, d), (0, -d), (d * 0.7, 0), (-d * 0.7, 0),
                (d * 0.5, d * 0.7), (-d * 0.5, -d * 0.7), (d * 0.5, -d * 0.7), (-d * 0.5, d * 0.7))
        for i, (dy, dx) in enumerate(ring):
            pins.append({'name': f'Hamlet {i}', 'href': f'h{i}.html', 'count': 1,
                         'lat': 39.0 + dy, 'lon': -95.0 + dx})
        pins.append({'name': 'Far Town', 'href': 'x.html', 'count': 3, 'lat': 45.0, 'lon': -75.0})
        m = site._drawn_map(pins, wide=True)
        for v in m['variants']:
            with self.subTest(v['key']):
                fairview = next(p for p in v['pins'] if p['name'] == 'Fairview')
                lab = fairview['label']
                self.assertIsNotNone(lab)
                # Fully legible: no other name over it (any pin under it is
                # a smaller hamlet's, drawn beneath the name's halo).
                width = (len(lab['text']) + 3) * 7.2
                x0 = {'start': lab['x'], 'end': lab['x'] - width, 'middle': lab['x'] - width / 2}[lab['anchor']]
                for o in v['pins']:
                    ol = o['label']
                    if o is fairview or not ol:
                        continue
                    ow = (len(ol['text']) + 2) * 6.5
                    ox = {'start': ol['x'], 'end': ol['x'] - ow, 'middle': ol['x'] - ow / 2}[ol['anchor']]
                    self.assertFalse(x0 < ox + ow - 6 and ox < x0 + width - 6
                                     and abs(lab['y'] - ol['y']) < 11, o['name'])
                    if fairview['x'] - 1 < o['x'] < fairview['x'] + 1:
                        self.assertLess(o['count'], fairview['count'])


class GravesMapTests(_Town):
    """One burial place makes no map: one pin in an empty grid tells
    nothing (finding 5)."""

    def test_one_burial_place_draws_no_map(self):
        page = self.page('graves.html')
        self.assertEqual(len(re.findall(r'<section id="grave-place-', page)), 1, 'one place in this build')
        self.assertNotIn('class="drawn-map', page)


class GravePhotoTests(_Town):
    """A grave row shows a photo only when it is of the grave (finding 2)."""

    def test_a_portrait_taken_in_the_burial_town_is_not_the_gravestone(self):
        page = self.page('graves.html')
        row = next(r for r in re.findall(r'<li class="prow"[^>]*>.*?</li>', page, re.S)
                   if f'persons/{THOMAS}.html' in r)
        self.assertNotIn('media/', row)
        self.assertIn('mark-buried', row)


class TownTimelineTests(_Town):
    """Finding 3 and 6: a held-back record names its person once; a birth
    or death at the town itself reads "here"."""

    def tl_lines(self, lid=FAIRVIEW) -> list[str]:
        sec = _section(self.page(f'places/{lid}.html'), 'timeline')
        return [_text(x) for x in re.findall(r'<li[^>]*>.*?</li>', sec, re.S)]

    def test_a_record_held_back_for_a_living_cousin_names_thomas_once(self):
        line = next(x for x in self.tl_lines() if x.startswith('1890 '))
        self.assertEqual(line.count('Thomas Edward Hartley'), 1, line)
        self.assertNotIn('Carol', line)

    def test_a_birth_and_a_death_at_the_town_read_here(self):
        lines = self.tl_lines()
        self.assertTrue(any(re.search(r'James Robert Bradford born here( \d+)?$', x) for x in lines), lines)

    def test_the_family_maps_place_rows_say_where_not_the_name_again(self):
        page = self.page('map.html')
        rows = re.findall(r'<li class="prow"[^>]*>.*?</li>', page, re.S)
        easton = _text(next(r for r in rows if f'places/{EASTON}.html' in r))
        self.assertIn('Washington County', easton)
        self.assertEqual(easton.count('Easton'), 1, easton)

if __name__ == '__main__':
    unittest.main()
