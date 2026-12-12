"""
test_site_event_story_family_fixes.py: the audit's findings on the event,
story, family group, charts and related pages, each pinned by what is drawn
or computed (a headless Chrome measures the page; the ages are worked out by
the same helper the Records rows use).

What a relative gets:
- An event page never says someone was 118, or was 81 thirty years after they
  died, or was any age at their own funeral; an approximate birth reads
  "aged about 58".
- A long guest list keeps its columns lined up after the fold, says "aged 38"
  on a phone, and says "1 person" for one.
- The Save / Start from / Show in the tree buttons read as underlined words,
  not grey browser buttons, in light and dark.
- Fit puts any chart back to the page width after zooming, and the zoom
  buttons sit over the chart.
- The family sheet gives its born and died marks their words.
"""

import contextlib
import importlib.util
import io
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

from example_site import example_site  # noqa: E402

_spec = importlib.util.spec_from_file_location('fha_site_esf_fixes', ROOT / 'tools' / 'site.py')
site = importlib.util.module_from_spec(_spec)
sys.modules['fha_site_esf_fixes'] = site
_spec.loader.exec_module(site)

CHROME = next((p for p in ('C:/Program Files/Google/Chrome/Application/chrome.exe',
                           'C:/Program Files (x86)/Google/Chrome/Application/chrome.exe',
                           shutil.which('google-chrome') or '', shutil.which('chromium') or '')
               if p and Path(p).is_file()), None)

THOMAS = 'p-de957bcda1'
OTHER_WEDDING = 'e-w3dd1ng001'
FUNERAL = 'e-p2kzccfeth'
BIG13 = 'e-b1g1300001'
BIG14 = 'e-b1g1400001'
FAMILY = 'families/p-cd795c61e0_p-de957bcda1.html'


def measure(out: Path, rel: str, script: str, *, width: int = 1050, dark: bool = False,
            budget: int = 6000, wait: int = 1500, then: str = '', then_wait: int = 800) -> dict:
    """Open `rel` in a headless Chrome inside a frame `width` wide, run
    `script` (JavaScript; `w` is the page's window, `d` its document, and it
    returns something JSON can hold) a moment after the page's own script has
    run, and give the result back. With `then`, `script` acts (say, narrows
    the frame) and `then`, run `then_wait` ms later with `first` (what
    `script` gave back), gives the result."""
    tmp = Path(tempfile.mkdtemp())
    try:
        url = (out / rel.split('#')[0]).as_uri() + ('#' + rel.split('#', 1)[1] if '#' in rel else '')
        wrap = tmp / 'wrap.html'
        wrap.write_text(
            f'<!doctype html><body style="margin:0"><iframe id="f" src="{url}" style="width:{width}px;height:1400px;border:0"></iframe>'
            f'<pre id="out"></pre><script>'
            f'var f=document.getElementById("f");f.onload=function(){{setTimeout(function(){{'
            f'function put(r){{document.getElementById("out").textContent=JSON.stringify(r);}}'
            f'try{{var w=f.contentWindow,d=w.document;var r=(function(w,d){{{script}}})(w,d);'
            + (f'setTimeout(function(){{try{{put((function(w,d,first){{{then}}})(w,d,r));}}catch(e){{put({{error:String(e)}});}}}},{then_wait});'
               if then else 'put(r);')
            + f'}}catch(e){{put({{error:String(e)}});}}'
            f'}},{wait});}};</script>', encoding='utf-8')
        r = subprocess.run([CHROME, '--headless=new', '--disable-gpu', '--allow-file-access-from-files',
                            f'--virtual-time-budget={budget}',
                            f'--blink-settings=preferredColorScheme={0 if dark else 1}',
                            f'--window-size={max(width, 600)},1400', '--dump-dom', wrap.as_uri()],
                           capture_output=True, text=True, encoding='utf-8', timeout=180)
        m = re.search(r'<pre id="out">(.*?)</pre>', r.stdout, re.S)
        assert m and m.group(1).strip(), r.stdout[-400:] + r.stderr[-400:]
        import html as _html
        return json.loads(_html.unescape(m.group(1)))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


class _Big(unittest.TestCase):
    """The example archive plus a funeral, a second wedding, and two weddings
    with thirteen and fourteen people named, built to a temporary folder."""

    out: Path

    @classmethod
    def setUpClass(cls):
        import index as index_mod
        cls._tmp = tempfile.TemporaryDirectory()
        tmp = Path(cls._tmp.name)
        root = tmp / 'archive'
        shutil.copytree(ROOT / 'example-archive', root, ignore=shutil.ignore_patterns('generated', '.cache'))
        ids = sorted({m.group(1) for f in (root / 'people').rglob('*.md')
                      for m in [re.search(r'_(p-[0-9a-z]{10})\.md$', f.name)] if m})
        cls.ids = ids

        def write(eid, title, kind, date, people, subjects=(THOMAS, 'p-cd795c61e0')):
            ppl = ''.join(f'  - "[[{p}|Guest]]"\n' for p in people)
            sub = ''.join(f'  - "[[{p}|Subject]]"\n' for p in subjects)
            (root / 'events' / f'{title.lower().replace(" ", "-")}_{eid}.md').write_text(
                f'---\nid: {eid}\naliases:\n  - {eid}\ntitle: {title}\nkind: {kind}\ndate: {date}\n'
                f'place: "[[l-7c1a9f4e22|Fairview]]"\nsubjects:\n{sub}people:\n{ppl}'
                'claims:\n  - "[[c-60730c8524]]"\ncreated: 2026-12-04\n---\n\n## Story\nA day.\n',
                encoding='utf-8', newline='')

        write(OTHER_WEDDING, 'Calvin Hartley wedding', 'wedding', '1898-01', [THOMAS])
        write(BIG13, 'Thirteen at the table', 'wedding', '1899-06', ids[:13])
        write(BIG14, 'Fourteen at the table', 'wedding', '1899-07', ids[:14])
        ETHEL = 'p-c4b26bb4bc'
        claims = ''
        for n, (kind, date) in enumerate((('birth', '1872-03-04'), ('death', '1950-05-06'))):
            claims += (
                f'- value: Ethel Hartley {kind} {date}\n  id: c-94d40000{n}1\n  type: {kind}\n  persons:\n'
                f'    - "[[{ETHEL}|Ethel Hartley]]"\n  date: {date}\n  status: accepted\n  reviewed: 2026-12-01\n'
                f'  reviewed_by: human\n  confidence: high\n  roles:\n    subject: {ETHEL}\n'
                f'  information: primary\n  evidence: direct\n')
        (root / 'sources' / 'other' / 'ethel-dates_s-94d4000002.md').write_text(
            '---\nid: s-94d4000002\naliases: [s-94d4000002]\ntitle: Ethel dates\nsource_type: other\nsource_class: original\n'
            'citation: Test record.\ncreated: 2026-12-01\n---\n\n## Claims\n\n```yaml\n' + claims + '```\n',
            encoding='utf-8', newline='')
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            index_mod.build_index(root, {})
            cls.out = tmp / 'site'
            site.run_site(root, cls.out, linked=False)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def page(self, rel: str) -> str:
        return (self.out / rel).read_text(encoding='utf-8')


class AgeWordsTests(unittest.TestCase):

    def test_no_age_past_a_recorded_death(self):
        age = site._event_age_words
        self.assertEqual(age('1840-05-02', '1920-04', '1890-01-01'), '')
        self.assertEqual(age('1840-05-02', '1871-06-10', '1890-01-01'), 'aged 31')

    def test_no_age_past_a_human_span(self):
        self.assertEqual(site._event_age_words('1802', '1920-04'), '')

    def test_no_age_at_ones_own_funeral(self):
        self.assertEqual(site._event_age_words('1840-05-02', '1871-06-10', own_funeral=True), '')

    def test_an_approximate_birth_reads_aged_about(self):
        self.assertEqual(site._event_age_words('1840~', '1871-06-10'), 'aged about 30')


class FootnoteWrapTests(_Big):

    def test_a_record_number_stays_with_the_word_before_it(self):
        # At 390px "2, 5" wrapped onto a line of its own after "New York".
        sup = lambda t, d=None: f'<sup class="fn-ref"><a href="#fn-1">1</a></sup>'
        out = site._inline_html('born in New York [[s-0000000001]].', sup)
        self.assertIn('New York <sup class="fn-ref">', out)
        page = self.page(f'persons/{THOMAS}.html')
        self.assertIn('New York <sup class="fn-ref">', page)
        # Nowhere on the site: a place page's timeline joined its record
        # numbers with a plain space too.
        loose = [f.name for f in self.out.rglob('*.html')
                 if re.search(r'\S[ \t\r\n]+<sup class="fn-ref">', f.read_text(encoding='utf-8'))]
        self.assertEqual(loose, [])


class EventPeopleTests(_Big):

    def test_an_event_with_its_own_story_has_one_story_heading(self):
        # The wedding read "Story" and then "Stories" straight after it.
        page = self.page('events/e-5h4rq3mh5j.html')
        self.assertEqual(page.count('<h2 class="section-heading">Story</h2>'), 1)
        self.assertNotIn('<h2 class="section-heading">Stories</h2>', page)
        self.assertNotIn('href="#stories"', page)
        story = page[page.index('<section id="story" class="section section-story">'):]
        story = story[:story.index('</section>')]
        self.assertIn('Also told in:', story)
        self.assertIn('class="story-list"', story)

    def test_an_approximate_birth_is_aged_about_on_the_page(self):
        page = self.page(f'events/{OTHER_WEDDING}.html')
        self.assertRegex(page, r'aged about \d+')

    def test_the_one_who_died_has_no_age_at_their_own_funeral(self):
        page = self.page(f'events/{FUNERAL}.html')
        who = page.split('id="who-was-there"', 1)[1].split('</section>', 1)[0]
        row = who.split('James Robert Bradford', 1)[1].split('</li>', 1)[0]
        self.assertNotIn('aged', row)

    def test_the_fold_says_how_many_in_words(self):
        self.assertIn('Show the other 1 person<', self.page(f'events/{BIG13}.html'))
        self.assertIn('Show the other 2 people<', self.page(f'events/{BIG14}.html'))

    def test_ages_in_the_table_keep_their_word(self):
        page = self.page(f'events/{BIG13}.html')
        cells = re.findall(r'<td>(aged[^<]*)</td>', page)
        self.assertTrue(cells or 'aged' not in page.split('who-was-there', 1)[1].split('</section>', 1)[0])
        self.assertNotRegex(page, r'<td>\d+( or \d+)?</td>')

    def test_the_two_halves_of_the_table_line_up_and_share_one_rule(self):
        got = measure(self.out, f'events/{BIG14}.html', '''
            var det = d.querySelector('.event-people-rest'); det.open = true;
            var t = d.querySelectorAll('table.event-people');
            var x = function (tb, n) { return tb.querySelectorAll('tr')[n].children[n === 0 ? 2 : 2].getBoundingClientRect().left; };
            var first = t[0].querySelector('tbody tr').children[2].getBoundingClientRect().left;
            var rest = t[1].querySelector('tbody tr').children[2].getBoundingClientRect().left;
            return {first: first, rest: rest, rule: w.getComputedStyle(t[1]).borderTopWidth};
        ''')
        self.assertAlmostEqual(got['first'], got['rest'], delta=1)
        self.assertEqual(got['rule'], '0px')

    def test_the_header_map_draws_land_around_its_pin(self):
        page = self.page(f'events/{BIG14}.html')
        self.assertIn('class="dm-land"', page.split('class="record-top', 1)[1].split('</figure>', 1)[0])

    def test_the_map_is_small(self):
        got = measure(self.out, f'events/{BIG14}.html', '''
            var m = d.querySelector('.record-top .drawn-map'); var b = m.getBoundingClientRect();
            return {w: b.width, h: b.height};
        ''', width=1440)
        self.assertLessEqual(got['w'], 330)
        self.assertLessEqual(got['h'], 210)


class FamilySheetTests(_Big):

    def test_the_marks_have_their_words(self):
        page = self.page(FAMILY)
        self.assertRegex(page, r'<span class="visually-hidden">Born </span>')

    def test_a_childs_number_sits_level_with_their_name(self):
        got = measure(self.out, FAMILY, '''
            var tr = d.querySelector('table.family-children tbody tr');
            var no = tr.children[0]; var rng = d.createRange(); rng.selectNodeContents(no);
            var a = rng.getBoundingClientRect(); var n = tr.querySelector('a').getBoundingClientRect();
            return {no: (a.top + a.bottom) / 2, name: (n.top + n.bottom) / 2};
        ''', width=1050)
        self.assertAlmostEqual(got['no'], got['name'], delta=3)


class ChartsPageTests(_Big):

    def test_every_button_on_the_charts_page_is_styled(self):
        for dark in (False, True):
            with self.subTest(dark=dark):
                got = measure(self.out, 'charts.html#start=p-de957bcda1&type=pedigree', '''
                    var node = d.querySelector('.chart-node:not(.chart-root)'); if (node) node.dispatchEvent(new w.MouseEvent('click', {bubbles: true}));
                    var bad = [];
                    d.querySelectorAll('button').forEach(function (b) {
                        var c = w.getComputedStyle(b);
                        if (b.offsetParent === null) return;
                        if (c.borderTopStyle === 'outset' || c.borderTopStyle === 'inset' || c.backgroundColor === 'rgb(239, 239, 239)' || c.backgroundColor === 'rgb(107, 107, 107)')
                            bad.push((b.className || b.textContent).slice(0, 40));
                    });
                    return {bad: bad, n: d.querySelectorAll('button').length};
                ''', dark=dark)
                self.assertEqual(got['bad'], [])

    def test_save_links_read_as_underlined_words(self):
        got = measure(self.out, 'charts.html#start=p-de957bcda1&type=pedigree', '''
            var c = w.getComputedStyle(d.querySelector('[data-chart-do="svg"]'));
            return {bg: c.backgroundColor, border: c.borderTopWidth, deco: c.textDecorationLine};
        ''')
        self.assertEqual(got['border'], '0px')
        self.assertEqual(got['deco'], 'underline')
        self.assertIn(got['bg'], ('rgba(0, 0, 0, 0)', 'transparent'))

    def test_fit_returns_every_chart_to_the_page_width_after_zooming(self):
        for kind in ('fan', 'pedigree', 'descendants'):
            with self.subTest(kind=kind):
                got = measure(self.out, f'charts.html#start=p-de957bcda1&type={kind}', '''
                    var svg = function () { return d.querySelector('[data-chart-body] svg').getBoundingClientRect().width; };
                    var click = function (k) { d.querySelector('[data-chart-zoom="' + k + '"]').click(); };
                    var fit = svg(); click('in'); click('in'); var zin = svg(); click('fit'); var back = svg();
                    var room = d.querySelector('[data-chart-body]').clientWidth;
                    click('out'); var zout = svg();
                    return {fit: fit, zin: zin, back: back, zout: zout, room: room};
                ''')
                self.assertGreater(got['zin'], got['fit'] + 20)
                self.assertLessEqual(got['back'], got['room'] + 1, 'Fit shows the whole chart in the column')
                self.assertLess(got['zout'], got['back'] - 5)

    def test_the_zoom_buttons_sit_over_the_chart_not_mid_page(self):
        got = measure(self.out, 'charts.html#start=p-de957bcda1&type=pedigree', '''
            var z = d.querySelector('.chart-zoom').getBoundingClientRect();
            var b = d.querySelector('.chart-body').getBoundingClientRect();
            return {zr: z.right, br: b.right};
        ''', width=1440)
        self.assertAlmostEqual(got['zr'], got['br'], delta=4)


class RelatedPageButtonsTests(_Big):

    def test_every_button_on_the_related_page_is_styled(self):
        for dark in (False, True):
            with self.subTest(dark=dark):
                got = measure(self.out, 'related.html#a=p-de957bcda1&b=p-fa7541e871', '''
                    // Two ways to be related: the answer then offers "Show in the tree".
                    var g = {people: {x: {name: 'A'}, y: {name: 'B'}, z: {name: 'C'}}};
                    var route = function (r) { return {relationship: 'cousin', half: false, common_ancestors: [r]}; };
                    d.querySelector('[data-relate-answer]').innerHTML = w.FhaRelate.sentencesHtml(g, 'x', 'y',
                        {kind: 'blood', blood: {relationship: 'cousin', routes: [route('z'), route('x')]}}, 0, true);
                    var offered = d.querySelectorAll('[data-relate-route]').length;
                    var bad = [];
                    d.querySelectorAll('button').forEach(function (b) {
                        var c = w.getComputedStyle(b);
                        if (b.offsetParent === null) return;
                        if (c.borderTopStyle === 'outset' || c.borderTopStyle === 'inset' || c.backgroundColor === 'rgb(239, 239, 239)' || c.backgroundColor === 'rgb(107, 107, 107)')
                            bad.push((b.className || b.textContent).slice(0, 40));
                    });
                    return {bad: bad, offered: offered};
                ''', dark=dark)
                self.assertEqual(got['offered'], 1)
                self.assertEqual(got['bad'], [])


class SharedRulesTests(unittest.TestCase):

    def test_a_name_with_no_page_is_not_bold_in_every_person_list(self):
        css = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')
        self.assertNotRegex(css, r'(?m)^\.prow-name \{[^}]*font-weight')

    def test_the_event_page_does_not_keep_its_own_photo_row(self):
        tpl = (ROOT / 'tools' / 'templates' / 'event.html').read_text(encoding='utf-8')
        self.assertNotIn("event.photos | selectattr", tpl)
        src = Path(ROOT / 'tools' / 'site.py').read_text(encoding='utf-8')
        body = src.split('def build_event_page', 1)[1].split('\n    def ', 1)[0]
        self.assertNotIn("p['focus']", body)

    def test_shipped_docs_do_not_say_unit_ev_or_describe_removed_parts(self):
        tooling = (ROOT / 'TOOLING.md').read_text(encoding='utf-8')
        design = (ROOT / 'docs' / 'DESIGN.md').read_text(encoding='utf-8')
        for text in (tooling, design):
            self.assertNotIn('Unit EV', text)
            self.assertNotIn('unit EV', text)
        self.assertNotIn('`.story-years`', design)
        self.assertNotIn('plain underlined words (`.chart-word`', design)
        self.assertNotIn('a portrait circle', design)
        self.assertNotIn('a row reading "Private"', tooling)


if __name__ == '__main__':
    unittest.main()
