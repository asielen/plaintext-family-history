"""
test_site_shared_parts.py: the parts every family-site page builds its lists
and controls from (docs/DESIGN.md, "Shared parts"; tools/templates/_parts.html
and vendor/fha-index.js).

What a relative gets: one filter bar over every list, which says how many
rows it shows and pages through them; record rows that show the record's
scan or, without one, its drawn tag; a breadcrumb over every page's title
saying where the page sits; a picture card that is never a blank box.

What must never show: a record's small picture when its own page would keep
the scan at home (a living person tagged on it, or its photo withheld).

Built from a synthetic .cache/index.sqlite the way tests/test_site_search.py
does. Invented names only.
"""

import os
import re
import sys
import time
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import test_site_indexes as idx   # noqa: E402  (its fixture helpers)
from _cdp import dump_dom         # noqa: E402  (one Chrome for the whole run)

base = idx.base
site = base.site
jinja2 = site.jinja2
THOMAS, MARGARET, EDITH = base.THOMAS, base.MARGARET, base.EDITH
REGISTER = 's-bbbbbbbbbb'     # Margaret Cole birth register (seed_couple)
SCAN = 'documents/vital-record/birth_s-bbbbbbbbbb.jpg'


def _parts(call: str, **values) -> str:
    """Render one macro call from _parts.html the way a page does."""
    env = jinja2.Environment(loader=jinja2.FileSystemLoader(str(ROOT / 'tools' / 'templates')),
                             autoescape=True)
    tmpl = env.from_string('{% import "_parts.html" as parts %}' + call)
    return tmpl.render(**values)


def _squash(html: str) -> str:
    """Markup with the space between tags taken out, so a row the page
    built and the row the script drew compare as equal."""
    return re.sub(r'>\s+<', '><', re.sub(r'\s+', ' ', html)).strip()


class MacroTests(unittest.TestCase):
    """Each part renders the markup docs/DESIGN.md shows for it."""

    def test_the_breadcrumb_links_each_step_and_hides_its_arrows(self):
        html = _parts('{{ parts.breadcrumb(c) }}', c=[
            {'label': 'Home', 'href': 'index.html'}, {'label': 'People', 'href': 'people.html'},
            {'label': 'Hartley'}])
        self.assertIn('<nav class="crumbs" aria-label="Where this is">', html)
        self.assertIn('<a href="index.html">Home</a>', html)
        self.assertIn('<span>Hartley</span>', html)
        self.assertEqual(html.count('<span class="crumb-sep" aria-hidden="true">›</span>'), 2)
        self.assertEqual(_parts('{{ parts.breadcrumb([]) }}').strip(), '')

    def test_the_bar_folds_rare_kinds_under_more_and_starts_hidden(self):
        kinds = [{'value': f'k{i}', 'label': f'Kind {i}', 'count': 10 - i} for i in range(8)]
        html = _parts('{% call parts.filter_bar("Find a record", search=s, pills=p, sizes=[25, 50, 100], '
                      'size=50, count="Showing 1 to 50 of 104 records") %}x{% endcall %}',
                      s={'label': 'Search', 'placeholder': 'Search titles'},
                      p={'key': 'type', 'label': 'Kind of record', 'options': kinds, 'all_count': 45})
        self.assertIn('data-fbar data-index-tools hidden', html)
        self.assertIn('aria-pressed="false">All <span class="pill-n" data-count>45</span>', html)
        before, more = html.split('data-pill-more', 1)
        self.assertEqual(re.findall(r'data-value="(k\d)"', before), ['k0', 'k1', 'k2', 'k3', 'k4'])
        self.assertEqual(re.findall(r'data-value="(k\d)"', more), ['k5', 'k6', 'k7'])
        self.assertIn('<div class="fbar-ctls">x</div>', html)
        self.assertIn('id="index-q" type="search" data-index-q', html)
        self.assertIn('aria-controls="fbar-more" data-fbar-toggle', html)
        self.assertIn('>Showing 1 to 50 of 104 records</span>', html)
        self.assertIn('data-index-clear hidden', html)
        self.assertIn('<button type="button" data-value="50" aria-pressed="true">50</button>', html)
        self.assertIn('<button type="button" data-value="25" aria-pressed="false">25</button>', html)

    def test_two_bars_on_one_page_keep_their_ids_apart(self):
        bar = ('{% call parts.filter_bar("Records", search=s, sizes=[10, 25], size=10) %}'
               '{{ parts.picker("person", "Person", "Any person") }}{% endcall %}'
               '{% call parts.filter_bar("Photos", search=s, size=60, ns="ph", display="tile") %}'
               '{{ parts.picker("person", "Person", "Any person", ns="ph") }}{% endcall %}')
        html = _parts(bar, s={'label': 'Search', 'placeholder': 'Search titles and people',
                              'short': 'Search records'})
        ids = re.findall(r'\bid="([^"]+)"', html)
        self.assertEqual(sorted(ids), sorted(set(ids)), 'an id repeats')
        self.assertIn('id="phindex-q"', html)
        # A picker is named by its label, not by an id, so the namespace is
        # given once, on the bar, and two pickers never clash.
        self.assertNotIn('pick-person', html)
        self.assertEqual(html.count('aria-label="Person"'), 2)
        self.assertIn('aria-controls="phfbar-more"', html)
        # The page size is given once, on the bar; the namespace and the
        # display keys ride on it too.
        self.assertIn('data-page-size="10"', html)
        self.assertRegex(html, r'data-ns="ph" data-page-size="60" data-display="tile"')
        self.assertIn('data-short-placeholder="Search records"', html)
        self.assertIn('data-fbar-done>Show the list</button>', html)

    def test_rows_and_cards_carry_the_attributes_an_in_page_list_reads(self):
        a = {'data-f-type': 'Census', 'data-s-year': 1880, 'data-text': 'census "fairview"'}
        row = {'href': 'r.html', 'title': 'Census', 'date': '1880', 'facts': 0}
        rr = _parts('{{ parts.record_row(r, a) }}', r=row, a=a)
        self.assertIn('<li class="rrow no-pic" data-f-type="Census" data-s-year="1880" '
                      'data-text="census &#34;fairview&#34;">', rr)
        # No facts: no empty last column; no scan and no tag: no picture column.
        self.assertNotIn('rrow-n', rr)
        self.assertNotIn('rrow-pic', rr)
        pr = _parts('{{ parts.person_row(p, a) }}', p={'href': 'p.html', 'name': 'Edith'}, a=a)
        self.assertIn('<li class="prow" data-f-type="Census"', pr)
        card = _parts('{{ parts.card("p.html", "Edith", "1905", picture="e.jpg", overlay=true, '
                      'fit="whole", badges=b, attrs=a) }}',
                      a=a, b=[{'label': '3 people', 'icon': 'people'}, {'label': 'Portrait'}])
        self.assertIn('<a class="pcard is-overlay is-whole" href="p.html" data-f-type="Census"', card)
        self.assertEqual(card.count('class="pcard-badge"'), 2)
        # The badges are drawn for the eye: what they say is in the card's
        # words, so a screen reader does not hear it twice.
        self.assertIn('<span class="pcard-badges" aria-hidden="true">', card)
        self.assertIn('<span class="pcard-badge-words">3 people</span>', card)

    def test_a_picker_can_carry_its_own_choices(self):
        html = _parts('{{ parts.picker("person", "Person", "Any person", options=o) }}',
                      o=[{'value': 'p-1', 'text': 'Edith </script> Hartley', 'detail': '1880-1950'}])
        self.assertIn('<script type="application/json" data-picker-options="person">', html)
        self.assertNotIn('Edith </script>', html)

    def test_show_more_says_how_many_and_loads_on_scroll_when_asked(self):
        html = _parts('{{ parts.more(60, auto=true) }}')
        self.assertIn('data-index-more data-step="60" data-more-auto hidden>Show 60 more</button>', html)

    def test_a_sort_option_names_the_number_it_sorts_on(self):
        html = _parts('{{ parts.dropdown("sort", "Order", o) }}', o=[
            {'value': 'old', 'label': 'Oldest first', 'by': 'year'},
            {'value': 'new', 'label': 'Newest first', 'by': 'year', 'desc': True}])
        self.assertIn('<option value="new" data-by="year" data-desc="true">Newest first</option>', html)

    def test_one_more_kind_than_kept_shows_without_a_fold(self):
        kinds = [{'value': f'k{i}', 'label': f'Kind {i}'} for i in range(6)]
        html = _parts('{{ parts.pill_filter("type", "Kind", k) }}', k=kinds)
        self.assertNotIn('data-pill-more', html)
        self.assertEqual(len(re.findall(r'data-value="k\d"', html)), 6)

    def test_a_card_without_a_picture_shows_the_charm(self):
        with_pic = _parts('{{ parts.card("g.html", "Hartley", "12 photos", picture="a.jpg") }}')
        self.assertIn('<span class="pcard-pic"><img src="a.jpg"', with_pic)
        charm = _parts('{{ parts.card("g.html", "Hartley", charm="page-gallery.svg", badge="3", '
                       'badge_icon="photo") }}')
        self.assertIn('class="pcard-pic is-charm"', charm)
        self.assertIn('<img class="pcard-charm" src="page-gallery.svg"', charm)
        self.assertIn('class="pcard-badge"><svg', charm)

    def test_a_record_row_shows_its_scan_with_the_tag_as_a_badge_or_the_tag_alone(self):
        row = {'href': 'sources/s-x.html', 'title': 'Birth register', 'date': '3 March 1845',
               'kind': 'Vital record', 'held': 'Breton County courthouse', 'people': 'Margaret Cole',
               'facts': 1, 'differ': 2, 'thumb': 'media/thumbs/a.jpg', 'tag': 'tag.svg'}
        html = _parts('{{ parts.record_row(r) }}', r=row)
        self.assertIn('<img class="rrow-thumb" src="media/thumbs/a.jpg"', html)
        self.assertIn('<img class="rrow-badge" src="tag.svg"', html)
        self.assertIn('Vital record · Breton County courthouse · Margaret Cole', html)
        self.assertIn('1 fact', html)
        self.assertIn('⚠ 2<span class="visually-hidden"> differ from a person\'s page</span>', html)
        bare = _parts('{{ parts.record_row(r) }}', r={**row, 'thumb': '', 'differ': 0})
        self.assertIn('class="rrow-pic is-tag"', bare)
        self.assertIn('<img class="rrow-tag" src="tag.svg"', bare)
        self.assertNotIn('rrow-differ', bare)

    def test_a_person_row_marks_the_drawn_face(self):
        html = _parts('{{ parts.person_row(p) }}', p={
            'href': 'persons/p-x.html', 'name': 'Margaret Cole', 'years': '1845-1921',
            'line': "Thomas Edward Hartley's wife", 'face': 'ph.svg', 'drawn': True})
        self.assertIn('class="prow-face is-drawn"', html)
        self.assertIn('<span class="prow-years">1845-1921</span>', html)

    def test_an_icon_button_is_named_in_words_and_can_be_a_toggle(self):
        html = _parts('{{ parts.icon_button("zoom", "Zoom in", pressed=False, data={"zoom": "in"}, '
                      'tone="dark") }}')
        self.assertIn('class="ib ib-dark" aria-label="Zoom in" title="Zoom in" aria-pressed="false" '
                      'data-zoom="in"><svg', html)

    def test_every_new_icon_draws(self):
        for name in ('story', 'chart', 'grave', 'filter', 'sort', 'grid', 'map-view', 'zoom', 'copy',
                     'swap', 'person', 'prev', 'next', 'down', 'close'):
            with self.subTest(name):
                self.assertIn('<svg', _parts('{% from "_icons.html" import icon %}{{ icon(n) }}', n=name))

    def test_the_page_charm_shows_at_every_width(self):
        css = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')
        # Inline beside the title by default, not hidden below the wide layout.
        rule = re.search(r'\n\.page-symbol\s*\{([^}]*)\}', css).group(1)
        self.assertIn('display: inline-block', rule)
        for m in re.finditer(r'\.page-symbol[^{]*\{[^}]*display:\s*none', css):
            media = css[css.rfind('@media', 0, m.start()):m.start()].split('{')[0]
            self.assertIn('print', media, 'the charm is hidden only on paper')


class _Built(idx._Indexes):
    def scan(self, sid=REGISTER, rel=SCAN):
        from PIL import Image
        img = self.root / rel
        img.parent.mkdir(parents=True, exist_ok=True)
        Image.new('RGB', (900, 600), (90, 90, 90)).save(img)
        # Settled an hour ago: a file still being edited is never saved.
        old = time.time() - 3600
        os.utime(img, (old, old))
        self.conn.execute('INSERT INTO source_files(source_id, path, role, is_primary) VALUES (?,?,?,1)',
                          (sid, rel, None))

    def entry(self, title, out=None):
        data = base._js_data(((out or self.out) / 'data' / 'sources-data.js').read_text(encoding='utf-8'),
                             'FHA_SOURCES')
        return next(s for s in data['sources'] if s['title'] == title), data


@unittest.skipUnless(site._PIL_AVAILABLE, 'Pillow not installed')
class RecordThumbTests(_Built):
    """A record with a scan shows a small copy of it in its row, made once
    and kept in media/thumbs, behind the gate its own page's scan passes."""

    def test_a_scan_gives_its_row_a_small_picture_with_the_tag_in_the_corner(self):
        self.seed_couple()
        self.scan()
        self.build()
        row, data = self.entry('Margaret Cole birth register')
        thumb = self.out / row['th']
        self.assertTrue(row['th'].startswith('media/thumbs/'), row['th'])
        self.assertTrue(thumb.is_file())
        from PIL import Image
        with Image.open(thumb) as im:
            self.assertLessEqual(max(im.size), site._THUMB_MAX_PX)
        self.assertTrue((self.out / data['tags'][row['g']]).is_file())
        page = self.text('sources.html')
        self.assertIn(f'<img class="rrow-thumb" src="{row["th"]}"', page)
        self.assertIn('<img class="rrow-badge" src="assets/symbols/', page)
        # A record with no scan has its tag as the picture, and no thumb.
        other, _ = self.entry('Breton County marriages')
        self.assertNotIn('th', other)
        self.assertIn('<img class="rrow-tag" src="assets/symbols/', page)

    def test_a_second_build_copies_the_small_picture_without_reading_the_scan(self):
        self.seed_couple()
        self.scan()
        self.build()
        first = (self.out / self.entry('Margaret Cole birth register')[0]['th']).read_bytes()
        with unittest.mock.patch.object(site, '_make_derivative', wraps=site._make_derivative) as spy:
            self.build()
        self.assertEqual(spy.call_args_list, [])
        row, _ = self.entry('Margaret Cole birth register')
        self.assertEqual((self.out / row['th']).read_bytes(), first)

    def test_a_withheld_scan_gives_no_small_picture_either(self):
        self.seed_couple()
        self.scan()
        with unittest.mock.patch.object(site._SiteBuilder, '_source_file_withheld',
                                        lambda self, path: path == SCAN):
            self.build()
        row, _ = self.entry('Margaret Cole birth register')
        self.assertNotIn('th', row)
        thumbs = self.out / 'media' / 'thumbs'
        self.assertEqual(list(thumbs.rglob('*.jpg')) if thumbs.is_dir() else [], [])
        self.assertNotIn('birth_s-bbbbbbbbbb', self.text(f'sources/{REGISTER}.html'))
        self.assertNotIn('birth_s-bbbbbbbbbb', self.text('sources.html'))

    def test_a_record_without_a_page_gets_no_small_picture(self):
        self.seed_couple()
        self.source('s-gggggggggg', 'Sealed register', restricted=1)
        self.birth('c-gggggggggg', 's-gggggggggg', MARGARET, '1845')
        self.scan('s-gggggggggg', 'documents/vital-record/sealed_s-gggggggggg.jpg')
        self.build()
        thumbs = self.out / 'media' / 'thumbs'
        self.assertEqual([p.name for p in thumbs.rglob('*') if 'sealed' in p.name]
                         if thumbs.is_dir() else [], [])
        self.assertNotIn('Sealed register', self.text('data/sources-data.js'))

    def test_the_linked_preview_shows_the_scan_itself(self):
        self.seed_couple()
        self.scan()
        out = self.root / 'linked'
        self.build(linked=True, out=out)
        row, _ = self.entry('Margaret Cole birth register', out=out)
        self.assertIn('birth_s-bbbbbbbbbb.jpg', row['th'])
        self.assertNotIn('media/thumbs', row['th'])


class RowDataTests(_Built):
    def test_a_row_counts_its_facts_and_marks_those_that_differ(self):
        self.config(f'root_person: {THOMAS}\n')
        self.person(THOMAS, 'Thomas Edward Hartley', sex='M')
        self.source('s-aaaaaaaaaa', 'Birth register', date='1840-03-03')
        self.claim('c-aaaaaaaaaa', 's-aaaaaaaaaa', 'birth', '1840-03-03', [THOMAS])
        self.conn.execute("UPDATE claims SET date_min = '1840-03-03', date_max = '1840-03-03' "
                          "WHERE id = 'c-aaaaaaaaaa'")
        self.source('s-eeeeeeeeee', 'Obituary', source_type='newspaper', date='1920')
        self.claim('c-eeeeeeeeee', 's-eeeeeeeeee', 'birth', '1838', [THOMAS])
        self.conn.execute("UPDATE claims SET date_min = '1838-01-01', date_max = '1838-12-31' "
                          "WHERE id = 'c-eeeeeeeeee'")
        self.build()
        register, data = self.entry('Birth register')
        obituary, _ = self.entry('Obituary')
        self.assertEqual((register['n'], register.get('x')), (1, None))
        self.assertEqual((obituary['n'], obituary['x']), (1, 1))
        # The date in words when it says more than the year.
        self.assertEqual(register['dt'], '3 March 1840')
        self.assertNotIn('dt', obituary)
        # Each kind's tag is listed once and pointed at.
        self.assertNotEqual(data['tags'][register['g']], data['tags'][obituary['g']])
        self.assertEqual(len(data['tags']), len(set(data['tags'])))
        page = self.text('sources.html')
        self.assertIn('<span class="rrow-differ" title="1 fact here differs from what a person\'s '
                      'page says">⚠ 1', page)


class PersonRowTests(_Built):
    """A person row is a link to the person's page, so it is made only for
    someone the site may list: the next page to use it cannot name a living
    grandson by forgetting to check."""

    def test_a_person_the_site_may_not_list_gets_no_row(self):
        self.seed_family()
        seen = {}
        real = site._SiteBuilder.build_sources_index

        def spy(builder):
            # Asked while the build is open: a row may read the index. The
            # builder writes in its staging folder, so links are made from there.
            seen['rows'] = [builder._person_row(p, builder.out_dir)
                            for p in (EDITH, idx.GRANDSON, 'p-zzzzzzzzzz')]
            return real(builder)
        with unittest.mock.patch.object(site._SiteBuilder, 'build_sources_index', spy):
            self.build()
        row, grandson, nobody = seen['rows']
        self.assertEqual(row['href'], f'persons/{EDITH}.html')
        self.assertIsNone(grandson)
        self.assertIsNone(nobody)


class CrumbTests(_Built):
    """Every page but the home page says where it sits (decision 13)."""

    def test_every_page_has_a_trail_and_the_home_page_none(self):
        self.seed_family()
        self.conn.execute("UPDATE places SET within = NULL")
        self.build()
        self.assertNotIn('class="crumbs"', self.text('index.html'))
        missing = []
        for page in sorted(self.out.rglob('*.html')):
            rel = page.relative_to(self.out).as_posix()
            if rel in ('index.html', '404.html'):
                continue
            text = page.read_text(encoding='utf-8')
            if '<main' in text and 'class="crumbs"' not in text:
                missing.append(rel)
        self.assertEqual(missing, [])

    def test_a_record_steps_back_to_records_of_its_kind_and_decade(self):
        self.seed_family()
        self.build()
        page = self.text('sources/s-cccccccccc.html')
        trail = re.search(r'<nav class="crumbs".*?</nav>', page, re.S).group(0)
        self.assertEqual(re.findall(r'<a href="([^"]+)">([^<]+)</a>', trail), [
            ('../index.html', 'Home'), ('../sources.html', 'Sources'),
            ('../sources.html#type=Vital%20record', 'Vital record'),
            ('../sources.html#decade=1880&amp;type=Vital%20record', '1880s')])

    def test_a_person_steps_back_to_their_family_name(self):
        self.seed_family()
        self.build()
        page = self.text(f'persons/{EDITH}.html')
        trail = re.search(r'<nav class="crumbs".*?</nav>', page, re.S).group(0)
        labels = re.findall(r'>([^<>]+)</a>', trail)
        self.assertEqual(labels[:2], ['Home', 'People'])
        self.assertEqual(labels[2:], ['Hartley'])


@unittest.skipUnless(idx.HAS_NODE, 'node is not installed')
class ScriptTests(_Built):
    """vendor/fha-index.js says and counts what the page says and counts."""

    def test_the_count_line_reads_the_same_in_both_halves(self):
        cases = [(1, 50, 122, 122), (51, 100, 122, 122), (3, 3, 3, 3), (1, 1, 1, 1),
                 (1, 7, 7, 122), (0, 0, 0, 122), (1, 1000, 1500, 1500)]
        js = idx._node('process.stdout.write(JSON.stringify(input.cases.map(c => '
                       'I.rangeText(c[0], c[1], c[2], c[3], ["record", "records"]))));',
                       {'cases': cases})
        py = [site._index_range_text(*c, ('record', 'records')) for c in cases]
        self.assertEqual(js, py)
        self.assertEqual(py[0], 'Showing 1 to 50 of 122 records')
        self.assertEqual(py[4], 'Showing 1 to 7 of 7 records (filtered from 122)')
        self.assertEqual(py[6], 'Showing 1 to 1,000 of 1,500 records')

    def test_each_kind_pill_counts_what_it_would_show_with_the_other_choices(self):
        self.seed_family()
        self.build()
        script = ('const cfg = I.sourceConfig(input.names); const rows = input.sources.sources;'
                  'const f = s => I.facets(rows, s, cfg);'
                  'process.stdout.write(JSON.stringify({all: f({}).counts.type,'
                  ' d1880: f({decade: "1880"}).counts.type,'
                  ' census: [f({type: "Census"}).counts.type, f({type: "Census"}).list.map(r => r.title)]}));')
        out = idx._node(script, {'names': self.data(), 'sources': self.sources_data()})
        self.assertEqual(out['all'], {'': 4, 'Vital record': 3, 'Census': 1})
        self.assertEqual(out['d1880'], {'': 2, 'Vital record': 1, 'Census': 1})
        # Choosing a kind does not shrink the kind counts themselves.
        self.assertEqual(out['census'][0], out['all'])
        self.assertEqual(out['census'][1], ['1880 census, Fairview'])

    def test_an_anchor_after_the_hash_keeps_the_choices(self):
        out = idx._node('process.stdout.write(JSON.stringify(['
                        'I.readAddress("#main", "type=Census"), I.readAddress("#rec-27", ""),'
                        'I.readAddress("#type=Census&page=2", "x=1"), I.readAddress("", "type=Census")]));', {})
        self.assertEqual(out, [{'choices': 'type=Census', 'anchor': 'main'},
                               {'choices': '', 'anchor': 'rec-27'},
                               {'choices': 'type=Census&page=2', 'anchor': ''},
                               {'choices': '', 'anchor': ''}])

    def test_each_list_reads_and_writes_only_its_own_keys(self):
        full = {'type': 'Census', 'page': '2', 'ph.type': 'Portrait', 'ph.tile': 's'}
        out = idx._node('const f = input.full; process.stdout.write(JSON.stringify(['
                        'I.scoped(f, ""), I.scoped(f, "ph"),'
                        'I.unscoped(f, "ph", {type: "Group"}), I.unscoped(f, "", {})]));', {'full': full})
        self.assertEqual(out[0], {'type': 'Census', 'page': '2'})
        self.assertEqual(out[1], {'type': 'Portrait', 'tile': 's'})
        self.assertEqual(out[2], {'type': 'Census', 'page': '2', 'ph.type': 'Group'})
        self.assertEqual(out[3], {'ph.type': 'Portrait', 'ph.tile': 's'})

    def test_a_display_key_is_no_filter_and_survives_clear(self):
        state = {'type': 'Census', 'view': 'map', 'sort': 'new', 'size': '25', 'page': '3'}
        out = idx._node('const s = input.state; process.stdout.write(JSON.stringify(['
                        'I.chosenKeys(s, ["view"]), I.chosenKeys(s), I.keepOnClear(s, ["view"]),'
                        'I.pageHolding(0, 25), I.pageHolding(24, 25), I.pageHolding(25, 25), I.pageHolding(50, 25)]));',
                        {'state': state})
        self.assertEqual(out[0], ['type'])
        self.assertEqual(sorted(out[1]), ['type', 'view'])
        self.assertEqual(out[2], {'view': 'map', 'sort': 'new', 'size': '25'})
        self.assertEqual(out[3:], [1, 1, 2, 3])

    def test_a_picker_over_the_pages_own_choices_matches_word_starts(self):
        people = [{'value': 'p-1', 'text': 'Thomas Edward Hartley', 'detail': '1840-1900'},
                  {'value': 'p-2', 'text': 'Margaret Cole', 'detail': '1845-1921'},
                  {'value': 'p-3', 'text': 'Édith Hartley', 'detail': '1880-1950'}]
        out = idx._node('const t = q => I.localOptions(input.people, q).map(o => o.value);'
                        'process.stdout.write(JSON.stringify([t("hart"), t("ed hart"), t("cole"),'
                        ' t("e"), t("artley")]));', {'people': people})
        self.assertEqual(out, [['p-1', 'p-3'], ['p-1', 'p-3'], ['p-2'], [], []])

    def test_words_find_a_record_by_where_it_is_held_and_who_it_names(self):
        self.seed_family()
        self.conn.execute("UPDATE sources SET repository = 'Breton County courthouse' "
                          "WHERE id = 's-aaaaaaaaaa'")
        self.build()
        script = ('const cfg = I.sourceConfig(input.names); const rows = input.sources.sources;'
                  'const t = q => cfg.query(rows, q).map(r => r.title);'
                  'process.stdout.write(JSON.stringify([t("courthouse"), t("edith"), t("bible"),'
                  ' t("edith bible")]));')
        out = idx._node(script, {'names': self.data(), 'sources': self.sources_data()})
        self.assertEqual(out[0], ['Breton County marriages'])
        self.assertEqual(sorted(out[1]), ['1880 census, Fairview', 'Hartley family Bible'])
        self.assertEqual(out[2], ['Hartley family Bible'])
        self.assertEqual(out[3], ['Hartley family Bible'])


@unittest.skipUnless(idx.CHROME, 'Chrome is not installed')
class PagingInChromeTests(_Built):
    """The Sources page in a real browser: the address picks the page and
    its size, the script redraws the rows the page built the same way."""

    chrome_dom = idx.CodexFixTests.chrome_dom

    def seed_many(self):
        idx.SourcesIndexTests.seed_many(self)

    def test_the_address_opens_page_two_of_twenty_five(self):
        self.seed_many()
        self.build()
        dom = self.chrome_dom('sources.html#page=2&size=25')
        self.assertIn('Showing 26 to 50 of 122 records', dom)
        self.assertIn('Page 2 of 5', dom)
        self.assertEqual(len(re.findall(r'<li class="rrow">', dom)), 25)
        self.assertRegex(dom, r'data-value="25" aria-pressed="true"')
        self.assertNotIn('data-index-pager="" hidden', dom)

    def test_a_kind_pill_is_pressed_and_counted_when_the_address_names_it(self):
        self.seed_many()
        self.build()
        dom = self.chrome_dom('sources.html#type=Census')
        self.assertRegex(dom, r'data-value="Census" data-label="Census" aria-pressed="true"')
        self.assertIn('Showing 1 to 50 of 60 records (filtered from 122)', dom)
        self.assertRegex(dom, r'data-index-clear=""(?! hidden)')

    def test_the_script_draws_the_first_page_as_the_page_built_it(self):
        self.seed_many()
        self.conn.execute("UPDATE sources SET repository = 'Breton County courthouse'")
        self.build()
        built = self.text('sources.html')
        dom = self.chrome_dom('sources.html')

        def rows(html):
            ul = re.search(r'<ul class="rrows"[^>]*>(.*?)</ul>', html, re.S).group(1)
            return _squash(ul).split('</li>')
        self.maxDiff = None
        self.assertEqual(rows(dom), rows(built))


FIXTURE = ROOT / 'tests' / 'fixtures' / 'shared-parts'
KINDS = ['Census', 'Vital record', 'Newspaper', 'Letter']
PEOPLE = [{'value': 'p-1', 'text': 'Thomas Edward Hartley', 'detail': '1840-1900'},
          {'value': 'p-2', 'text': 'Margaret Cole', 'detail': '1845-1921'},
          {'value': 'p-3', 'text': 'Edith Hartley', 'detail': '1880-1950'}]
# A grey square, so a photo tile has a picture without a file.
GREY = ('data:image/svg+xml,%3Csvg xmlns=%22http://www.w3.org/2000/svg%22 viewBox=%220 0 4 3%22%3E'
        '%3Crect width=%224%22 height=%223%22 fill=%22%23999%22/%3E%3C/svg%3E')

# The probe's helpers: run steps 80ms apart, then write what it saw on the
# body for --dump-dom to carry out.
PROBE = '''
function q(s) { return document.querySelector(s); }
function qa(s) { return Array.prototype.slice.call(document.querySelectorAll(s)); }
function rec(s) { return q('[data-index="records"] ' + s); }
function ph(s) { return q('[data-index="photos"] ' + s); }
function steps(list) {
  var i = 0;
  (function next() { if (i < list.length) { list[i++](); setTimeout(next, 80); } })();
}
function done(o) { document.body.setAttribute('data-out', JSON.stringify(o)); }
window.addEventListener('load', function () { setTimeout(function () { steps(STEPS); }, 50); });
'''


def fixture_page(out: Path, probe: str = '') -> Path:
    """The fixture list page with invented rows, the shared scripts and the
    style sheet beside it; `probe` is the steps a test runs in it."""
    import shutil
    records = []
    for i in range(1, 61):
        year = 1840 + i
        who = PEOPLE[i % 3]
        records.append({'id': f'rec-{i}', 'href': f'r{i}.html', 'title': f'Record {i}', 'date': str(year),
                        'year': year, 'decade': str(year // 10 * 10), 'kind': KINDS[i % 4],
                        'people': who['text'], 'pids': who['value'], 'facts': i % 5})
    photos = [{'href': f'ph{i}.html', 'title': f'Photo {i}', 'year': str(1900 + i), 'picture': GREY,
               'kind': 'Portrait' if i % 2 else 'Group',
               'badges': [{'label': f'{i % 4 + 2} people', 'icon': 'people'}] if i % 3 else []}
              for i in range(1, 31)]
    count = lambda rows, key, v: sum(1 for r in rows if r[key] == v)   # noqa: E731
    env = jinja2.Environment(loader=jinja2.FileSystemLoader([str(ROOT / 'tools' / 'templates'), str(FIXTURE)]),
                             autoescape=True)
    page = env.get_template('list-page.html').render(
        records=records, photos=photos, people=PEOPLE,
        kinds=[{'value': k, 'label': k, 'count': count(records, 'kind', k)} for k in KINDS],
        photo_kinds=[{'value': k, 'label': k, 'count': count(photos, 'kind', k)} for k in ('Portrait', 'Group')],
        decades=[{'value': d, 'label': d + 's'} for d in sorted({r['decade'] for r in records})],
        probe=probe)
    out.mkdir(parents=True, exist_ok=True)
    vendor = ROOT / 'tools' / 'templates' / 'vendor'
    shutil.copy(vendor / 'fha-fold.js', out / 'fha-fold.js')
    shutil.copy(vendor / 'fha-index.js', out / 'fha-index.js')
    shutil.copy(vendor / 'fha-search.js', out / 'fha-search.js')
    shutil.copy(ROOT / 'design' / 'styles.css', out / 'styles.css')
    (out / 'list-page.html').write_text(page, encoding='utf-8', newline='\n')
    return out / 'list-page.html'


@unittest.skipUnless(idx.CHROME, 'Chrome is not installed')
class InPageListTests(unittest.TestCase):
    """A list already in the page, built only from the shared parts the way
    docs/DESIGN.md says (tests/fixtures/shared-parts/list-page.html): a
    records table and a photo grid on one page, each with its own bar."""

    def setUp(self):
        import tempfile
        self.dir = Path(tempfile.mkdtemp(prefix='fha-parts-'))
        self.addCleanup(__import__('shutil').rmtree, self.dir, True)

    def dom(self, hash_='', steps='', width=None):
        page = fixture_page(self.dir, PROBE.replace('STEPS', '[' + steps + ']') if steps else '')
        url = page.as_uri() + (('#' + hash_) if hash_ else '')
        # A fresh tab of the shared browser for each load, so each address opens
        # as a page that has never seen another. Real time, read when the page
        # says it is done: the probe's `data-out` mark, or (with no probe) every
        # list's `data-drawn` mark.
        until = "document.body.hasAttribute('data-out')" if steps else idx.LISTS_DRAWN
        return dump_dom(idx.CHROME, url, width=width or 800, height=900 if width else 600,
                        timeout=60, until=until)

    def out(self, dom):
        import html as _html
        import json
        m = re.search(r'data-out="([^"]*)"', dom)
        self.assertIsNotNone(m, 'the probe did not finish')
        return json.loads(_html.unescape(m.group(1)))

    def ids(self, dom, part='records'):
        block = dom.split(f'data-index="{part}"', 1)[1].split('</article>', 1)[0]
        return re.findall(r'<li class="rrow[^"]*" id="(rec-\d+)"', block)

    # - the parts work on a list already in the page -

    def test_pills_pages_and_sizes_work_on_rows_in_the_page(self):
        dom = self.dom('type=Census&size=25')
        self.assertIn('Showing 1 to 15 of 15 records (filtered from 60)', dom)
        self.assertRegex(dom, r'data-value="Census" data-label="Census" aria-pressed="true">'
                              r'Census <span class="pill-n" data-count="">15</span>')
        self.assertEqual(len(self.ids(dom)), 15)
        dom = self.dom('page=2')
        self.assertEqual(self.ids(dom)[0], 'rec-11')
        self.assertIn('Page 2 of 6', dom)

    def test_the_decade_and_sort_drop_downs_and_the_picker_choose_rows(self):
        dom = self.dom('decade=1880')
        self.assertEqual(self.ids(dom), [f'rec-{i}' for i in range(40, 50)])
        dom = self.dom('sort=new')
        self.assertEqual(self.ids(dom)[:2], ['rec-60', 'rec-59'])
        # One load answers both: the rows the address picks, and (the probe
        # only reads) the name the picker shows for it.
        dom = self.dom('person=p-2', 'function () { done(rec("[data-picker]").value); }')
        self.assertEqual(self.ids(dom)[:3], ['rec-1', 'rec-4', 'rec-7'])
        self.assertIn('of 20 records (filtered from 60)', dom)
        # The picker shows whom the address names.
        self.assertEqual(self.out(dom), 'Margaret Cole')

    def test_the_picker_suggests_the_pages_own_people_and_chooses_one(self):
        out = self.out(self.dom('', '''
          function () { var i = rec("[data-picker]"); i.focus(); i.value = "edi";
                        i.dispatchEvent(new Event("input", {bubbles: true})); },
          function () {},
          function () { var o = qa('[role="option"]').map(function (x) { return x.textContent; });
                        var first = q('[role="option"]');
                        if (first) first.dispatchEvent(new MouseEvent("mousedown", {bubbles: true}));
                        window._opts = o; },
          function () {},
          function () { done({opts: window._opts, hash: location.hash}); }'''))
        self.assertTrue(any('Edith Hartley' in o for o in out['opts']), out)
        self.assertEqual(out['hash'], '#person=p-3')

    # - an anchor is not a choice -

    def test_skip_to_the_page_keeps_the_filters(self):
        out = self.out(self.dom('type=Census', '''
          function () { q(".skip-link").click(); },
          function () { done({count: rec("[data-index-count]").textContent,
                              pressed: rec('[data-value="Census"]').getAttribute("aria-pressed")}); }'''))
        self.assertEqual(out, {'count': 'Showing 1 to 10 of 15 records (filtered from 60)', 'pressed': 'true'})

    def test_an_anchor_to_a_row_on_another_page_opens_that_page(self):
        dom = self.dom('rec-37')
        self.assertIn('Page 4 of 6', dom)
        self.assertIn('id="rec-37"', dom)
        self.assertRegex(dom, r'<li class="rrow[^"]* is-found" id="rec-37"')
        # Under a filter that leaves it out, the filter gives way.
        out = self.out(self.dom('type=Census', '''
          function () { location.hash = "rec-37"; },
          function () { done({here: !!document.getElementById("rec-37"),
                              at: rec("[data-page-at]").textContent}); }'''))
        self.assertEqual(out, {'here': True, 'at': 'Page 4 of 6'})

    # - two lists on one page -

    def test_two_lists_keep_their_choices_apart(self):
        out = self.out(self.dom('type=Census&page=2', '''
          function () { ph('[data-value="Portrait"]').click(); },
          function () { done({hash: location.hash, recAt: rec("[data-page-at]").textContent,
                              recClear: rec("[data-index-clear]").hidden,
                              phClear: ph("[data-index-clear]").hidden,
                              tiles: qa('[data-index="photos"] .pcard').length}); }'''))
        self.assertEqual(out['hash'], '#page=2&ph.type=Portrait&type=Census')
        self.assertEqual(out['recAt'], 'Page 2 of 2')
        self.assertEqual((out['recClear'], out['phClear']), (False, False))
        self.assertEqual(out['tiles'], 12)
        out = self.out(self.dom('ph.type=Portrait', '''
          function () { done({recClear: rec("[data-index-clear]").hidden,
                              phClear: ph("[data-index-clear]").hidden}); }'''))
        self.assertEqual(out, {'recClear': True, 'phClear': False})

    def test_a_display_switch_is_not_a_filter(self):
        out = self.out(self.dom('', '''
          function () { ph('[data-switch="tile"] [data-value="s"]').click(); },
          function () { window._a = {clear: ph("[data-index-clear]").hidden,
                                     set: ph("[data-fbar-set]").textContent}; },
          function () { ph('[data-value="Group"]').click(); },
          function () { ph("[data-index-clear]").click(); },
          function () { done({a: window._a, hash: location.hash,
                              view: q('[data-index="photos"]').getAttribute("data-view-tile")}); }'''))
        self.assertEqual((out['a']['clear'], out['a']['set']), (True, ''))
        self.assertEqual(out['hash'], '#ph.tile=s')
        self.assertEqual(out['view'], 's')

    def test_show_more_adds_the_next_tiles(self):
        out = self.out(self.dom('', '''
          function () { window._b = ph("[data-index-more]").textContent; ph("[data-index-more]").click(); },
          function () { done({before: window._b, after: ph("[data-index-more]").textContent,
                              tiles: qa('[data-index="photos"] .pcard').length}); }'''))
        self.assertEqual(out, {'before': 'Show 12 more', 'after': 'Show 6 more', 'tiles': 24})

    # - reading the list -

    def test_nothing_found_shows_a_sentence_and_a_way_back(self):
        dom = self.dom('q=zzzz')
        empty = re.search(r'<div class="list-empty" data-index-empty="">(.*?)</div>', dom, re.S)
        self.assertIsNotNone(empty, 'no empty state')
        self.assertIn('No record matches these choices.', empty.group(1))
        self.assertIn('Clear filters', empty.group(1))
        self.assertRegex(dom, r'<span class="fbar-size" hidden="">')

    def test_a_new_page_size_keeps_the_first_row_in_view(self):
        out = self.out(self.dom('page=6', '''
          function () { rec('[data-switch="size"] [data-value="25"]').click(); },
          function () { done({hash: location.hash, first: rec(".rrow").id}); }'''))
        self.assertEqual(out, {'hash': '#page=3&size=25', 'first': 'rec-51'})

    def test_a_squeezed_search_field_takes_the_short_placeholder(self):
        out = self.out(self.dom('', '''
          function () { window._wide = rec("[data-index-q]").placeholder;
                        rec(".ctl-search").style.maxWidth = "7rem";
                        window.dispatchEvent(new Event("resize")); },
          function () {},
          function () { done({wide: window._wide, narrow: rec("[data-index-q]").placeholder}); }''',
                       width=1440))
        self.assertEqual(out, {'wide': 'Search titles and people', 'narrow': 'Search records'})

    def test_next_moves_the_focus_to_the_count_line(self):
        out = self.out(self.dom('', '''
          function () { rec('[data-page-step="1"]').click(); },
          function () { done(document.activeElement.hasAttribute("data-index-count")); }'''))
        self.assertTrue(out)

    def test_the_phone_sheet_says_what_it_will_show_and_closes(self):
        out = self.out(self.dom('', '''
          function () { rec("[data-fbar-toggle]").click(); },
          function () { rec('[data-value="Letter"]').click(); },
          function () { window._t = rec("[data-fbar-done]").textContent;
                        window._open = rec("[data-fbar]").classList.contains("is-open");
                        rec("[data-fbar-done]").click(); },
          function () { window._closed = !rec("[data-fbar]").classList.contains("is-open");
                        rec("[data-fbar-toggle]").click(); },
          function () { rec("[data-fbar] .pill").dispatchEvent(new KeyboardEvent("keydown",
                          {key: "Escape", bubbles: true})); },
          function () { done({text: window._t, open: window._open, closed: window._closed,
                              escaped: !rec("[data-fbar]").classList.contains("is-open")}); }''', width=390))
        self.assertEqual(out, {'text': 'Show 15 records', 'open': True, 'closed': True, 'escaped': True})


@unittest.skipUnless(idx.CHROME, 'Chrome is not installed')
class PictureCardLookTests(unittest.TestCase):
    """A picture stands on the page the way it does in a book: no box round
    it, and its caption under it. Read from the drawn page, so a later rule
    that brings a border back to one kind of card is caught."""

    PAGE = '''<ul class="pcards">
      <li>{{ parts.card('g.html', 'Hartley', '46 photos', picture=grey, badge='46') }}</li>
      <li>{{ parts.card('o.html', 'Old Fairview', '1901', picture=grey, overlay=true) }}</li></ul>
      <ul class="pcards is-wide"><li>{{ parts.card('s.html', 'How the Hartleys came to Fairview', picture=grey) }}</li></ul>
      <ul class="pcards pcards-strip"><li>{{ parts.card('p.html', 'The farm', picture=grey, shape={'in': 'strip'}) }}</li>
      <li>{{ parts.card('q.html', '+5 more', 'Open gallery', shape={'in': 'strip'}) }}</li></ul>
      <ul class="pcards is-wall">{{ parts.tile('t.html', grey, {'span': 31, 'caption': 'The farm', 'date': '1901',
        'name': 'The farm, 1901', 'size': (4, 3), 'badges': []}) }}</ul>
      <ul class="prows prows-cards">{{ parts.person_row({'name': 'Thomas Edward Hartley', 'href': 't.html', 'line': 'Groom',
        'years': '', 'face': grey}) }}</ul>'''

    READ = '''(function () {
      function s(sel, what) { return getComputedStyle(document.querySelector(sel))[what]; }
      var out = {boxed: [], ink: getComputedStyle(document.body).color};
      document.querySelectorAll('.pcard, .pcard-pic, .prows-cards > .prow').forEach(function (e) {
        var c = getComputedStyle(e);
        var line = ['Top', 'Right', 'Bottom', 'Left'].some(function (side) { return parseFloat(c['border' + side + 'Width']) > 0; });
        if (line || parseFloat(c.borderTopLeftRadius) > 0) out.boxed.push(e.className);
      });
      var pic = document.querySelector('.pcard-pic').getBoundingClientRect();
      var words = document.querySelector('.pcard-title').getBoundingClientRect();
      out.under = words.top >= pic.bottom;
      out.title = [s('.pcard-title', 'fontFamily'), s('.pcard-title', 'color')];
      out.wide = [s('.is-wide .pcard-title', 'fontFamily'), s('.is-wide .pcard-title', 'color')];
      out.over = [s('.is-overlay .pcard-title', 'fontFamily'), s('.is-overlay .pcard-title', 'color')];
      out.more = s('.is-words .pcard-title', 'fontFamily');
      return JSON.stringify(out); })()'''

    def look(self, scheme):
        import json
        import shutil
        import tempfile
        from _cdp import Cdp
        folder = Path(tempfile.mkdtemp(prefix='fha-cards-'))
        self.addCleanup(shutil.rmtree, folder, True)
        shutil.copy(ROOT / 'design' / 'styles.css', folder / 'styles.css')
        (folder / 'cards.html').write_text(
            '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><link rel="stylesheet" href="styles.css"></head>'
            f'<body><main>{_parts(self.PAGE, grey=GREY)}</main></body></html>', encoding='utf-8')
        cdp = Cdp(idx.CHROME, 1050, 900, shared=True)
        self.addCleanup(cdp.close)
        cdp.color_scheme(scheme)
        cdp.open((folder / 'cards.html').as_uri())
        return json.loads(cdp.value(self.READ))

    def test_a_card_is_its_picture_and_a_caption_with_no_box(self):
        for scheme in ('light', 'dark'):
            with self.subTest(scheme=scheme):
                got = self.look(scheme)
                self.assertEqual(got['boxed'], [])
                self.assertTrue(got['under'])
                for title in (got['title'], got['wide']):   # the serif, in the text's own colour
                    self.assertIn('Playfair Display', title[0])
                    self.assertEqual(title[1], got['ink'])

    def test_words_on_a_picture_stay_in_the_plain_face_so_they_read_small(self):
        got = self.look('light')
        self.assertNotIn('Playfair', got['over'][0])
        self.assertEqual(got['over'][1], 'rgb(255, 255, 255)')
        self.assertNotIn('Playfair', got['more'])


if __name__ == '__main__':
    unittest.main()
