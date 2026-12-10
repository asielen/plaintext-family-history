"""
test_site_polish_places.py: the places, map, graves and shared-layer fixes
from the whole-site audit (part B).

What a relative sees: the menu marks People, Places, Sources or Photos on a
detail page; a mistyped address on a published site shows a 404 page with the
menu and search; a place's records read in date order; every photo in its
strip has a line of words; "Who was here" never states a stay the records do
not give; the family map names its places and tells moves in the timeline's
words; a short Places list is just there; a gravestone filed as a record shows
on Graves to visit.
"""

import contextlib
import io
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

import test_site_place_page as pp   # noqa: E402  (loads tools/site.py by path)
from example_site import example_site   # noqa: E402

site = pp.site
FAIRVIEW = pp.FAIRVIEW


def _read(out: Path, rel: str) -> str:
    return (out / rel).read_text(encoding='utf-8')


class SharedBuild(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out, _ = example_site(site)


class MenuAndNotFoundTests(SharedBuild):
    def current(self, rel: str) -> list[str]:
        nav = re.search(r'<nav class="site-nav".*?</nav>', _read(self.out, rel), re.S).group(0)
        return re.findall(r'aria-current="page">([^<]+)<', nav)

    def test_detail_pages_mark_their_menu_item(self):
        person = next((self.out / 'persons').glob('*.html')).relative_to(self.out).as_posix()
        source = next((self.out / 'sources').glob('*.html')).relative_to(self.out).as_posix()
        photos = [p.relative_to(self.out).as_posix() for p in (self.out / 'photos').glob('*.html')]
        pairs = [(person, 'People'), (f'places/{FAIRVIEW}.html', 'Places'), (source, 'Sources')]
        pairs += [(photos[0], 'Photos')] if photos else []
        for rel, item in pairs:
            with self.subTest(rel):
                self.assertEqual(self.current(rel), [item])

    def test_graves_trail_runs_through_places(self):
        page = _read(self.out, 'graves.html')
        crumbs = re.search(r'<nav class="crumbs".*?</nav>', page, re.S).group(0)
        self.assertIn('>Places<', crumbs)

    def test_a_404_page_has_menu_search_and_links_from_the_root(self):
        page = _read(self.out, '404.html')
        self.assertIn('class="site-nav"', page)
        self.assertIn('class="site-search"', page)
        self.assertIn('Page not found', page)
        # Shown at any depth, so no link or file is relative to the page.
        for ref in re.findall(r'(?:href|src)="([^"#][^"]*)"', page):
            if ref.startswith(('http', 'mailto')):
                continue
            self.assertTrue(ref.startswith('/'), ref)

    def test_a_404_page_follows_the_hosts_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pp._copy_example(Path(tmp))
            cfg = root / 'fha.yaml'
            cfg.write_text(cfg.read_text(encoding='utf-8') + '\nsite:\n  base_path: /family/\n',
                           encoding='utf-8')
            out = Path(tmp) / 'site'
            pp._build(root, out, linked=False)
            page = _read(out, '404.html')
            self.assertIn('href="/family/people.html"', page)


CHROME = next((c for c in (shutil.which('chrome'), shutil.which('google-chrome'), shutil.which('chromium'),
                           r'C:\Program Files\Google\Chrome\Application\chrome.exe')
               if c and Path(c).is_file()), None)


@unittest.skipUnless(CHROME, 'Chrome is not installed')
class NotFoundOnAFolderHost(SharedBuild):
    """A site kept in a folder of its host (`user.github.io/family/`), with no
    `site: base_path:` set, still gets a styled 404 with working menu links."""

    def test_the_404_finds_its_own_folder(self):
        import http.server
        import threading
        from _cdp import Cdp
        tmp = Path(tempfile.mkdtemp(prefix='fha-404-'))
        try:
            shutil.copytree(self.out, tmp / 'family')
            page404 = (tmp / 'family' / '404.html').read_bytes()

            class Host(http.server.SimpleHTTPRequestHandler):
                def __init__(self, *a, **k):
                    super().__init__(*a, directory=str(tmp), **k)

                def send_error(self, code, message=None, explain=None):
                    if code == 404:
                        self.send_response(404)
                        self.send_header('Content-Type', 'text/html; charset=utf-8')
                        self.send_header('Content-Length', str(len(page404)))
                        self.end_headers()
                        self.wfile.write(page404)
                    else:
                        super().send_error(code, message, explain)

                def log_message(self, *a):
                    pass
            server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Host)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            cdp = Cdp(CHROME, 1050, 800)
            try:
                cdp.send('Page.enable')
                cdp.send('Page.navigate', url=f'http://127.0.0.1:{server.server_port}/family/nope/deeper.html')
                cdp.wait_for("document.readyState === 'complete'", 20, 'the 404 to load')
                cdp.wait_for("document.querySelector('.site-nav a').getAttribute('href').indexOf('/family/') === 0",
                             10, 'the links to find the folder')
                self.assertEqual(cdp.value("document.querySelector('.site-nav a[href$=\"people.html\"]')"
                                           ".getAttribute('href')"), '/family/people.html')
                self.assertIn('/family/assets/styles.css',
                              cdp.value("document.querySelector('link[rel=stylesheet]').href"))
                cdp.wait_for("getComputedStyle(document.querySelector('.site-nav')).display === 'flex'",
                             10, 'the stylesheet to apply')
            finally:
                cdp.close()
                server.shutdown()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class PlacePageTests(SharedBuild):
    def setUp(self):
        self.page = _read(self.out, f'places/{FAIRVIEW}.html')

    @unittest.skipUnless(shutil.which('exiftool'), 'exiftool is not installed')
    def test_every_strip_photo_has_a_line_of_words(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pp._copy_example(Path(tmp))
            for cmd in ('index', 'photoindex'):
                subprocess.run([sys.executable, str(ROOT / 'tools' / 'fha.py'), cmd, '--root', str(root)],
                               capture_output=True, check=True)
            out = Path(tmp) / 'site'
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                site.run_site(root, out, linked=False)
            page = _read(out, f'places/{FAIRVIEW}.html')
            strip = re.search(r'<ul class="pcards pcards-strip.*?</ul>', page, re.S).group(0)
            caps = re.findall(r'<span class="pcard-cap">(.*?)</span>', strip, re.S)
            self.assertTrue(caps)
            for c in caps:
                self.assertTrue(c.strip())

    def test_sources_read_in_date_order_with_their_own_numbers(self):
        sec = re.search(r'<section id="records">.*?</section>', self.page, re.S).group(0)
        years = []
        for li in re.findall(r'<li class="rrow[^>]*>.*?</li>', sec, re.S):
            m = re.search(r'rrow-date"><span class="rrow-num">\d+</span><b>([^<]*)</b>', li)
            if m and (y := re.search(r'\d{4}', m.group(1))):
                years.append(int(y.group(0)))
        self.assertGreater(len(years), 3, 'the rows carry their dates')
        self.assertEqual(years, sorted(years))
        nums = [int(n) for n in re.findall(r'id="fn-(\d+)"', sec)]
        self.assertNotEqual(nums, sorted(nums), 'each row keeps its own citation number')
        self.assertIn('id="fn-', sec)

    def test_the_embedded_map_is_out_of_the_tab_order(self):
        self.assertRegex(self.page, r'<iframe[^>]*tabindex="-1"')

    def test_the_head_line_has_a_subject_and_a_long_run_of_years_is_told_by_its_ends(self):
        self.assertIn('The records place the family here for', self.page)
        self.assertNotIn('>Home, ', self.page)
        row = re.search(r'Family here</dt>\s*<dd>(.*?)</dd>', self.page, re.S).group(1)
        self.assertRegex(row, r'Records from \d{4} to 2015, at several times')

    def test_each_who_row_keeps_its_years_apart_from_the_ties(self):
        self.assertIn('class="who-when"', self.page)


class WhoWasHereWords(unittest.TestCase):
    def test_two_records_decades_apart_are_not_a_stay(self):
        self.assertEqual(site._place_tie_when('lived', [(1822, 1822), (1883, 1883)]), '1822, 1883')

    def test_records_the_chart_joins_are_one_stay(self):
        self.assertEqual(site._place_tie_when('lived', [(1880, 1882), (1882, 1885)]), '1880\u20131885')
        self.assertEqual(site._place_tie_when('lived', [(1890, 1890), (1895, 1895)]), '1890\u20131895')

    def test_the_axis_ends_at_the_last_year_the_records_give(self):
        start, end, ticks = site._who_axis(1799, 2015)
        self.assertEqual(end, 2016)
        self.assertLessEqual(max(ticks), 2016)


class ListsAndGraves(SharedBuild):
    def test_a_short_places_list_has_no_bar_or_pager(self):
        page = _read(self.out, 'places.html')
        self.assertNotIn('data-fbar', page)
        self.assertNotIn('data-index-pager', page)

    def test_the_family_map_counts_people_as_the_places_list_does(self):
        data = re.search(r'id="fha-map-data">(.*?)</script>', _read(self.out, 'map.html'), re.S).group(1)
        self.assertIn('"count":', data)
        rows = re.findall(r'(\d+) (?:person|people)</span>', _read(self.out, 'map.html'))
        self.assertTrue(rows)
        self.assertNotRegex(_read(self.out, 'map.html'), r'\d+ events?</span>')

    def test_the_map_page_hides_its_switch_and_click_hint_on_paper(self):
        css = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')
        self.assertRegex(css, r'@media print \{ \.view-row \{ display: none; \} \}')
        self.assertIn('<span class="screen-only"> Click a pin', _read(self.out, 'map.html'))

    def test_the_discoveries_page_does_not_jump_from_h1_to_h3(self):
        page = _read(self.out, 'discoveries.html')
        levels = [int(n) for n in re.findall(r'<h([1-6])', page)]
        for a, b in zip(levels, levels[1:]):
            self.assertLessEqual(b - a, 1, levels)


class GravestoneRecord(unittest.TestCase):
    """A gravestone filed as a record, not a catalog photo, is the row's picture."""

    def test_the_burials_own_gravestone_scan_shows_and_a_certificate_does_not(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as tmp:
            root = pp._copy_example(Path(tmp))
            death_dates = {'p-gq00000001': '1917-03-02', 'p-gq00000003': '1917'}

            def death_claim(pid, name, when):
                return (f"- value: {name} died {when}\n  id: c-gq1{pid[-1]}00000000\n"
                        f"  place: {FAIRVIEW}\n  type: death\n  persons:\n    - \"[[{pid}|{name}]]\"\n"
                        f"  date: '{when}'\n  status: accepted\n  reviewed: 2026-12-02\n  reviewed_by: human\n"
                        f"  confidence: high\n  roles:\n    deceased: {pid}\n  information: primary\n"
                        f"  evidence: direct\n")
            for pid, name, sid, title, role in (
                    ('p-gq00000001', 'Walter Quill', 's-gq00000001', 'Gravestone of Walter Quill, Fairview Cemetery', 'front'),
                    ('p-gq00000002', 'Henry Penhal', 's-gq00000002', 'Burial certificate for Henry Penhal', 'front'),
                    ('p-gq00000003', 'Ruth Penhal', 's-gq00000003', 'Interment card, Forest Lawn Memorial Park', 'front'),
                    ('p-gq00000004', 'Mary Penhal', 's-gq00000004', 'Find a Grave page for Mary Penhal', 'grave-1'),
                    ('p-gq00000005', 'Thomas Graves', 's-gq00000005', 'Will of Thomas Graves', 'front'),
                    ('p-gq00000006', 'Ada Penhal', 's-gq00000006', 'Graves County deed for Ada Penhal', 'front')):
                (root / 'people' / 'stubs').mkdir(parents=True, exist_ok=True)
                (root / 'people' / 'stubs' / f'{name.lower().replace(" ", "_")}_{pid}.md').write_text(
                    f'---\nid: {pid}\naliases: [{pid}, {name}]\nname: {name}\nsex: M\nliving: false\n'
                    f'created: 2026-12-01\n---\n\n# {name}\n', encoding='utf-8')
                img = f'documents/other/{sid}/{sid}.jpg'
                (root / img).parent.mkdir(parents=True, exist_ok=True)
                Image.new('RGB', (300, 400), (150, 150, 140)).save(root / img)
                (root / 'sources' / 'other' / f'{sid}.md').write_text(
                    f"---\nid: {sid}\naliases: [{sid}]\ntitle: {title}\nsource_type: other\n"
                    f"source_date: '1917'\nsource_class: original\ncitation: Test.\nfiles:\n"
                    f"  - file: {img}\n    role: {role}\n    is_primary: true\ncreated: 2026-12-02\n---\n\n"
                    f"## Claims\n```yaml\n- value: {name} buried 1917\n  id: c-gq0000000{pid[-1]}\n"
                    f"  place: {FAIRVIEW}\n  type: burial\n  persons:\n    - \"[[{pid}|{name}]]\"\n"
                    f"  date: '1917'\n  status: accepted\n  reviewed: 2026-12-02\n  reviewed_by: human\n"
                    f"  confidence: high\n  roles:\n    deceased: {pid}\n  information: primary\n"
                    f"  evidence: direct\n"
                    + (death_claim(pid, name, death_dates[pid]) if pid in death_dates else '')
                    + "```\n", encoding='utf-8')
            out = Path(tmp) / 'site'
            pp._build(root, out, linked=False)
            page = _read(out, 'graves.html')

            def row_img(name):
                m = re.search(rf'<img src="([^"]+)"[^>]*>(?:(?!</li>).)*?{name}', page, re.S)
                return m.group(1) if m else ''
            self.assertIn('media/thumbs/', row_img('Walter Quill'))
            self.assertIn('mark-buried', row_img('Henry Penhal'))
            # the year is said once: a whole date then "that year", or one year for both
            def text(name):
                li = re.search(rf'<li(?:(?!</li>).)*?{name}(?:(?!</li>).)*', page, re.S).group(0)
                return re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', li))
            self.assertIn('died 2 March 1917', text('Walter Quill'))
            self.assertIn('buried that year', text('Walter Quill'))
            self.assertIn('died and buried 1917', text('Ruth Penhal'))
            # a register of a memorial park is not a picture of a grave
            self.assertIn('mark-buried', row_img('Ruth Penhal'))
            # a surname or a county is not a grave
            self.assertIn('mark-buried', row_img('Thomas Graves'))
            self.assertIn('mark-buried', row_img('Ada Penhal'))
            # a captured memorial's own grave file still counts
            self.assertIn('media/thumbs/', row_img('Mary Penhal'))


class MapLabelPlacer(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'node is not installed')
    def test_the_busiest_places_are_always_named_and_no_two_names_overlap(self):
        js = (ROOT / 'tools' / 'templates' / 'vendor' / 'fha-map.js').as_posix()
        script = f"""
const m = require({js!r});
const items = [];
for (let i = 0; i < 12; i++) items.push({{x: 300 + (i % 4) * 14, y: 200 + Math.floor(i / 4) * 12,
  r: 6, n: 40 - i, w: 70, always: false}});
const out = m.placeNames(items, {{w: 960, h: 540}}, 14, []);
console.log(JSON.stringify(out));
"""
        res = subprocess.run(['node', '-e', script], capture_output=True, text=True, encoding='utf-8', check=True)
        import json
        out = json.loads(res.stdout)
        self.assertTrue(all(out[i] for i in range(3)), 'the busiest three are always named')
        boxes = []
        for it, o in zip(range(12), out):
            if not o:
                continue
            x0 = o['x'] - (70 if o['anchor'] == 'end' else 35 if o['anchor'] == 'middle' else 0)
            boxes.append((x0, o['y'] - 12, x0 + 70, o['y'] + 3))
        for i, a in enumerate(boxes):
            for b in boxes[i + 1:]:
                self.assertFalse(a[0] < b[2] and a[2] > b[0] and a[1] < b[3] and a[3] > b[1])

    @unittest.skipUnless(shutil.which('node'), 'node is not installed')
    def test_in_a_crowd_no_leader_runs_through_another_name_or_leader(self):
        js = (ROOT / 'tools' / 'templates' / 'vendor' / 'fha-map.js').as_posix()
        script = f"""
const m = require({js!r});
const items = [];
for (let i = 0; i < 16; i++) items.push({{x: 400 + (i % 4) * 9, y: 250 + Math.floor(i / 4) * 9,
  r: 5, n: 60 - i, w: 64, always: i % 5 === 0}});
items.sort((a, b) => (b.always - a.always) || (b.n - a.n));   // as the map does
console.log(JSON.stringify([m.placeNames(items, {{w: 900, h: 500}}, 14, []), items]));
"""
        res = subprocess.run(['node', '-e', script], capture_output=True, text=True, encoding='utf-8', check=True)
        import json
        out, items = json.loads(res.stdout)
        for it, o in zip(items, out):
            if it['always']:
                self.assertTrue(o, 'every pin that must be named is named')
        boxes, leaders = [], []
        for o in out:
            if not o:
                continue
            name_box = (o['x'] - (64 if o['anchor'] == 'end' else 32 if o['anchor'] == 'middle' else 0),
                        o['y'] - 12, 0, o['y'] + 3)
            for pin in items:
                x0 = name_box[0]
                self.assertFalse(x0 < pin['x'] + 6 and x0 + 64 > pin['x'] - 6
                                 and name_box[1] < pin['y'] + 6 and name_box[3] > pin['y'] - 6,
                                 'a name stands over a pin')
            x0 = o['x'] - (64 if o['anchor'] == 'end' else 32 if o['anchor'] == 'middle' else 0)
            boxes.append((x0, o['y'] - 12, x0 + 64, o['y'] + 3))
            if o['leader']:
                l = o['leader']
                leaders.append(((l['x1'], l['y1']), (l['x2'], l['y2'])))

        def turn(p, q, r):
            return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

        def cross(a, b):
            d1, d2 = turn(a[0], a[1], b[0]), turn(a[0], a[1], b[1])
            d3, d4 = turn(b[0], b[1], a[0]), turn(b[0], b[1], a[1])
            return d1 * d2 < 0 and d3 * d4 < 0
        for i, a in enumerate(leaders):
            for b in leaders[i + 1:]:
                self.assertFalse(cross(a, b), 'two leaders cross')
            for box in boxes:
                (x1, y1), (x2, y2) = a
                # sample along the leader, ending a pixel short of its own name
                for t in range(0, 99):
                    x, y = x1 + (x2 - x1) * t / 100, y1 + (y2 - y1) * t / 100
                    inside = box[0] < x < box[2] and box[1] < y < box[3]
                    own = abs(box[0] - x2) < 70 and abs(((box[1] + box[3]) / 2) - y2) < 16 and \
                        (x2, y2) != (x1, y1) and (box[0] - 2 <= x2 <= box[2] + 2 and box[1] - 2 <= y2 <= box[3] + 2)
                    self.assertFalse(inside and not own, 'a leader runs through a name')

    @unittest.skipUnless(shutil.which('node'), 'node is not installed')
    def test_a_move_reads_in_the_timelines_words(self):
        js = (ROOT / 'tools' / 'templates' / 'vendor' / 'fha-map.js').as_posix()
        script = (f"const m = require({js!r});"
                  "console.log(m.stopText({place:'l-x', year_from:1828, year_to:1828, what:['residence'],"
                  " words:'Living in Halifax'}, {name:'Halifax'}));")
        res = subprocess.run(['node', '-e', script], capture_output=True, text=True, encoding='utf-8', check=True)
        self.assertEqual(res.stdout.strip(), '1828 \u00b7 Living in Halifax')


if __name__ == '__main__':
    unittest.main()
