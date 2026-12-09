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
            if rel == 'index.html':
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


if __name__ == '__main__':
    unittest.main()
