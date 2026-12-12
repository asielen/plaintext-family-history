"""
test_site_polish_places.py: the places, map, graves and shared-layer fixes
from the whole-site audit (part B).

What a relative sees: the menu marks People, Places, Sources or Photos on a
detail page; a mistyped address on a published site shows a 404 page with the
menu and search; a place's records read in date order; "Who was here"
never states a stay the records do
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
        self._open_the_404(decoy=False)

    def test_the_404_tries_the_nearest_folder_first(self):
        # A second site at the host's root also serves /assets/styles.css; the
        # family folder is nearer to the address, so it must win.
        self._open_the_404(decoy=True)

    def _open_the_404(self, decoy):
        import http.server
        import json
        import threading
        from _cdp import Cdp
        tmp = Path(tempfile.mkdtemp(prefix='fha-404-'))
        try:
            shutil.copytree(self.out, tmp / 'family')
            if decoy:
                shutil.copytree(self.out / 'assets', tmp / 'assets')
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
                cdp.send('Emulation.setFocusEmulationEnabled', enabled=True)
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
                # The header search works on the corrected page too: its script
                # was put back in after the page had loaded.
                cdp.wait_for("document.getElementById('site-q').getAttribute('role') === 'combobox'",
                             10, 'the search script to start on the corrected page')
                box = json.loads(cdp.value("(function () { var b = document.getElementById('site-q')"
                                           ".getBoundingClientRect(); return JSON.stringify([b.left + 20,"
                                           " b.top + b.height / 2]); })()"))
                for kind in ('mousePressed', 'mouseReleased'):
                    cdp.send('Input.dispatchMouseEvent', type=kind, x=box[0], y=box[1], button='left', clickCount=1)
                cdp.send('Input.insertText', text='Thomas')
                cdp.wait_for("document.querySelectorAll('.site-search [role=option]').length > 1",
                             10, 'the search box to suggest names')
            finally:
                cdp.close()
                server.shutdown()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class PlacePageTests(SharedBuild):
    def setUp(self):
        self.page = _read(self.out, f'places/{FAIRVIEW}.html')

    def test_sources_read_in_date_order_with_their_own_numbers(self):
        sec = re.search(r'<section id="records" class="section section-records"[^>]*>.*?</section>', self.page, re.S).group(0)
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
    """The map's hard rules: a name is drawn only within a short reach of its
    own pin, touching no other name, pin or leader; otherwise it is not drawn."""


    @unittest.skipUnless(shutil.which('node'), 'node is not installed')
    def test_a_bystander_pin_keeps_a_followed_name_off_it(self):
        js = (ROOT / 'tools' / 'templates' / 'vendor' / 'fha-map.js').as_posix()
        script = f"""
const m = require({js!r});
const items = [{{x: 400, y: 250, r: 5, n: 1, w: 100}},
  {{x: 425, y: 250, r: 5, w: 0, n: 0, skip: true}}];
console.log(JSON.stringify(m.placeNames(items, {{w: 900, h: 500}}, 14, 60)));
"""
        res = subprocess.run(['node', '-e', script], capture_output=True, text=True, encoding='utf-8', check=True)
        import json
        out = json.loads(res.stdout)
        self.assertEqual(out[0]['anchor'], 'end', 'the name goes left, away from the other pin')
        self.assertIsNone(out[1], 'an obstacle is never given a name')

    @unittest.skipUnless(shutil.which('node'), 'node is not installed')
    def test_a_crowd_gets_only_near_clean_names(self):
        js = (ROOT / 'tools' / 'templates' / 'vendor' / 'fha-map.js').as_posix()
        script = f"""
const m = require({js!r});
const items = [];
for (let i = 0; i < 16; i++) items.push({{x: 400 + (i % 4) * 9, y: 250 + Math.floor(i / 4) * 9,
  r: 5, n: 60 - i, w: 64}});
console.log(JSON.stringify([m.placeNames(items, {{w: 900, h: 500}}, 14, 60), items]));
"""
        res = subprocess.run(['node', '-e', script], capture_output=True, text=True, encoding='utf-8', check=True)
        import json
        out, items = json.loads(res.stdout)
        self.assertTrue(any(out), 'some names fit')
        self.assertFalse(all(out), 'a crowd of 16 pins in a 36 pixel square cannot all be named')
        boxes, leaders = [], []
        for it, o in zip(items, out):
            if not o:
                continue
            x0 = o['x'] - (64 if o['anchor'] == 'end' else 32 if o['anchor'] == 'middle' else 0)
            box = (x0, o['y'] - 12, x0 + 64, o['y'] + 3)
            # never farther from its own pin than the reach
            dx = max(box[0] - it['x'], 0, it['x'] - box[2])
            dy = max(box[1] - it['y'], 0, it['y'] - box[3])
            self.assertLessEqual((dx * dx + dy * dy) ** 0.5, 60)
            for pin in items:
                if pin is it:
                    continue
                self.assertFalse(box[0] < pin['x'] + 6 and box[2] > pin['x'] - 6
                                 and box[1] < pin['y'] + 6 and box[3] > pin['y'] - 6,
                                 'a name stands over another pin')
            for other in boxes:
                self.assertFalse(box[0] < other[2] and box[2] > other[0]
                                 and box[1] < other[3] and box[3] > other[1], 'two names overlap')
            boxes.append(box)
            if o['leader']:
                l = o['leader']
                leaders.append(((l['x1'], l['y1']), (l['x2'], l['y2'])))
                self.assertLessEqual(((l['x2'] - l['x1']) ** 2 + (l['y2'] - l['y1']) ** 2) ** 0.5, 60)

        def turn(p, q, r):
            return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
        for i, a in enumerate(leaders):
            for b in leaders[i + 1:]:
                d1, d2 = turn(a[0], a[1], b[0]), turn(a[0], a[1], b[1])
                d3, d4 = turn(b[0], b[1], a[0]), turn(b[0], b[1], a[1])
                self.assertFalse(d1 * d2 < 0 and d3 * d4 < 0, 'two leaders cross')

    @unittest.skipUnless(shutil.which('node'), 'node is not installed')
    def test_a_move_reads_in_the_timelines_words(self):
        js = (ROOT / 'tools' / 'templates' / 'vendor' / 'fha-map.js').as_posix()
        script = (f"const m = require({js!r});"
                  "console.log(m.stopText({place:'l-x', year_from:1828, year_to:1828, what:['residence'],"
                  " words:'Living in Halifax'}, {name:'Halifax'}));")
        res = subprocess.run(['node', '-e', script], capture_output=True, text=True, encoding='utf-8', check=True)
        self.assertEqual(res.stdout.strip(), '1828 · Living in Halifax')


EMIGRANT = 'p-cr00000001'
SLIDER = 'p-cr00000002'
BYSTANDER = 'p-cr00000003'
NEIGHBOUR = 'l-cr99999999'


def _crowded_county(root: Path) -> None:
    """The example archive plus a crowded Breton County: 14 towns within a
    third of a degree of Fairview, and one person who lived in them, with
    Fairview three more times (a journey with piled stops)."""
    import random
    names = ['Kettle Creek', 'Glenrock', 'Dunmore', 'Ivydale', 'Norwood', 'Millbrook Junction', 'Easton',
             'Ashby', 'Bellmont', 'Cobb Hill', 'Dover Flats', 'Elm Ridge', 'Foxton', 'Granger']
    random.seed(4)
    ids = [FAIRVIEW]
    lines = []
    for i, n in enumerate(names):
        lid = f'l-cr{i:08d}'
        ids.append(lid)
        if i == 0:
            first = (39.8 + random.uniform(-0.3, 0.3), -95.6 + random.uniform(-0.3, 0.3))
            random.seed(4)
        lines.append(f"- id: {lid}\n  name: {n}\n  kind: town\n  hierarchy: {n}, Breton County, Kansas, USA\n"
                     f"  coords: [{39.8 + random.uniform(-0.3, 0.3):.4f}, {-95.6 + random.uniform(-0.3, 0.3):.4f}]\n")
    with open(root / 'places' / 'places.yaml', 'a', encoding='utf-8', newline='\n') as f:
        f.write('\n' + ''.join(lines))
    (root / 'people' / 'stubs').mkdir(parents=True, exist_ok=True)
    (root / 'people' / 'stubs' / f'walter_quill_{EMIGRANT}.md').write_text(
        f'---\nid: {EMIGRANT}\naliases: [{EMIGRANT}, Walter Quill]\nname: Walter Quill\nsex: M\nliving: false\n'
        f'created: 2026-12-01\n---\n\n# Walter Quill\n', encoding='utf-8', newline='\n')
    order = [FAIRVIEW] + ids[1:6] + [FAIRVIEW] + ids[6:11] + [FAIRVIEW] + ids[11:14] + [FAIRVIEW]
    claims = ''
    for i, lid in enumerate(order):
        claims += (f"- value: Walter Quill lived at stop {i}\n  id: c-cr{i:08d}\n  place: {lid}\n  type: residence\n"
                   f"  persons:\n    - \"[[{EMIGRANT}|Walter Quill]]\"\n  date: '{1820 + i * 4}'\n"
                   f"  status: accepted\n  reviewed: 2026-12-02\n  reviewed_by: human\n  confidence: high\n"
                   f"  roles:\n    subject: {EMIGRANT}\n  information: primary\n  evidence: direct\n")
    # A bystander whose one place stands near Fairview (on the map while the
    # emigrant is followed, but not on his journey), and a second traveller
    # who goes Fairview, Kettle Creek, Fairview for the year slider.
    with open(root / 'places' / 'places.yaml', 'a', encoding='utf-8', newline='\n') as f:
        f.write(f"- id: {NEIGHBOUR}\n  name: Neighbour Mills\n  kind: town\n"
                f"  hierarchy: Neighbour Mills, Breton County, Kansas, USA\n  coords: [{first[0]:.4f}, {first[1] + 0.03:.4f}]\n")
    for pid, who in ((SLIDER, 'Ada Slider'), (BYSTANDER, 'Ned Bystander')):
        (root / 'people' / 'stubs' / f'{who.lower().replace(" ", "_")}_{pid}.md').write_text(
            f'---\nid: {pid}\naliases: [{pid}, {who}]\nname: {who}\nsex: M\nliving: false\n'
            f'created: 2026-12-01\n---\n\n# {who}\n', encoding='utf-8', newline='\n')
    extra = ''
    for n, (pid, lid, year) in enumerate(((SLIDER, FAIRVIEW, 1840), (SLIDER, ids[1], 1860),
                                          (SLIDER, FAIRVIEW, 1880), (BYSTANDER, NEIGHBOUR, 1850))):
        who = 'Ada Slider' if pid == SLIDER else 'Ned Bystander'
        extra += (f"- value: {who} lived at {lid}\n  id: c-sl{n:08d}\n  place: {lid}\n  type: residence\n"
                  f"  persons:\n    - \"[[{pid}|{who}]]\"\n  date: '{year}'\n"
                  f"  status: accepted\n  reviewed: 2026-12-02\n  reviewed_by: human\n  confidence: high\n"
                  f"  roles:\n    subject: {pid}\n  information: primary\n  evidence: direct\n")
    (root / 'sources' / 'other' / 's-cr00000002.md').write_text(
        "---\nid: s-cr00000002\naliases: [s-cr00000002]\ntitle: Slider family notes\nsource_type: other\n"
        "source_date: '1890'\nsource_class: original\ncitation: Test.\ncreated: 2026-12-02\n---\n\n"
        f"## Claims\n```yaml\n{extra}```\n", encoding='utf-8', newline='\n')
    (root / 'sources' / 'other' / 's-cr00000001.md').write_text(
        "---\nid: s-cr00000001\naliases: [s-cr00000001]\ntitle: Quill family notes\nsource_type: other\n"
        "source_date: '1890'\nsource_class: original\ncitation: Test.\ncreated: 2026-12-02\n---\n\n"
        f"## Claims\n```yaml\n{claims}```\n", encoding='utf-8', newline='\n')


# Reads every drawn name, marker and pin on the map in screen pixels.
_MEASURE = """(function () {
  var out = {labels: [], pins: []};
  document.querySelectorAll('.map-pin').forEach(function (g) {
    var c = g.querySelector('circle').getBoundingClientRect();
    var pin = {cx: c.left + c.width / 2, cy: c.top + c.height / 2, r: c.width / 2};
    out.pins.push(pin);
    var t = g.querySelector('text.map-label');
    var m = g.querySelector('text.map-cluster');
    [t, m].forEach(function (el) {
      if (!el || (el === t && !el.classList.contains('is-named'))) return;
      var b = el.getBoundingClientRect();
      if (!b.width) return;
      out.labels.push({text: el.textContent, l: b.left, t: b.top, r: b.right, b: b.bottom, pin: pin});
    });
  });
  return JSON.stringify(out);
})()"""


@unittest.skipUnless(CHROME, 'Chrome is not installed')
class CrowdedMapInChrome(unittest.TestCase):
    """At 390 and 1440, on a crowded county and an emigrant's journey, every
    drawn name stays near its own pin and touches nothing; the numbered list
    is there to name every stop."""

    @classmethod
    def setUpClass(cls):
        import index as index_mod
        cls._tmp = tempfile.TemporaryDirectory()
        root = pp._copy_example(Path(cls._tmp.name))
        _crowded_county(root)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            index_mod.build_index(root, {})
            res = site.run_site(root, Path(cls._tmp.name) / 'site', linked=False)
        assert res['status'] == 'ok', res['messages']
        cls.url = (Path(cls._tmp.name) / 'site' / 'map.html').as_uri()

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def _look(self, width, hash_=''):
        import json
        import time
        from _cdp import Cdp
        cdp = Cdp(CHROME, width, 1700)
        try:
            if width < 600:
                cdp.phone(width, 844)
            cdp.open(self.url + hash_)
            cdp.wait_for("document.querySelectorAll('.map-label').length > 0", 20, 'the map to draw')
            time.sleep(1.5)
            data = json.loads(cdp.value(_MEASURE))
            data['stops'] = cdp.value("(function () { var l = document.querySelector('.map-stops');"
                                      " return l ? l.getBoundingClientRect().height + ',' + l.children.length : ''; })()")
            return data
        finally:
            cdp.close()

    def _check(self, data, label):
        self.assertTrue(data['labels'], label + ': some names are drawn')
        for lb in data['labels']:
            # near its own pin: the box's nearest edge within the reach (and a pixel or two)
            p = lb['pin']
            dx = max(lb['l'] - p['cx'], 0, p['cx'] - lb['r'])
            dy = max(lb['t'] - p['cy'], 0, p['cy'] - lb['b'])
            self.assertLessEqual((dx * dx + dy * dy) ** 0.5, 44, (label, lb['text']))
            for q in data['pins']:
                if q is p:
                    continue
                self.assertFalse(lb['l'] < q['cx'] + q['r'] and lb['r'] > q['cx'] - q['r']
                                 and lb['t'] < q['cy'] + q['r'] and lb['b'] > q['cy'] - q['r'],
                                 (label, lb['text'], 'stands over another pin'))
        for i, a in enumerate(data['labels']):
            for b in data['labels'][i + 1:]:
                self.assertFalse(a['l'] < b['r'] and a['r'] > b['l'] and a['t'] < b['b'] and a['b'] > b['t'],
                                 (label, a['text'], b['text'], 'overlap'))

    def test_the_year_slider_changes_the_numbers_and_the_list_together(self):
        # Fairview (1840), Kettle Creek (1860), Fairview (1880): at 1850 only
        # the first stop has happened, so Fairview is "1", not "1, 3", and
        # the list under the map holds that one stop.
        import time
        from _cdp import Cdp
        cdp = Cdp(CHROME, 1440, 1700)
        try:
            cdp.open(self.url + f'#person={SLIDER}')
            cdp.wait_for("document.querySelectorAll('.map-stops li').length === 3", 20, 'the list')
            time.sleep(1.0)
            cdp.value("(function () { var i = document.getElementById('fha-map-year'); i.value = '1850';"
                      " i.dispatchEvent(new Event('input', {bubbles: true})); return 1; })()")
            cdp.wait_for("document.querySelectorAll('.map-stops li').length === 1", 5, 'the list to follow the year')
            time.sleep(0.5)
            named = cdp.value("Array.from(document.querySelectorAll('text.map-label.is-named'))"
                              ".map(function (t) { return t.textContent; }).join('|')")
            self.assertIn('1 Fairview', named)
            self.assertNotIn('1, 3', named)
            self.assertNotIn('Kettle Creek', named)
        finally:
            cdp.close()

    def test_a_pin_beside_a_followed_stop_is_never_written_over(self):
        # Ned Bystander's town sits just beside Kettle Creek, a stop on Ada's
        # journey. Following her, no name may be drawn over his pin.
        for width in (390, 1440):
            data = self._look(width, f'#person={SLIDER}')
            self._check(data, f'beside a followed stop at {width}')

    def test_a_mouse_click_on_the_stops_marker_opens_the_list(self):
        # A real press and release (not element.click()): the map must not
        # redraw its names between them, or the click lands on a new node.
        import json
        import time
        from _cdp import Cdp
        cdp = Cdp(CHROME, 1440, 1700)
        try:
            cdp.open(self.url + f'#person={EMIGRANT}')
            cdp.wait_for("document.querySelectorAll('text.map-cluster').length > 0", 20, 'the marker to draw')
            time.sleep(1.5)
            cdp.value("document.querySelector('svg.map-svg').scrollIntoView()")
            time.sleep(0.5)
            box = json.loads(cdp.value("(function () { var b = document.querySelector('text.map-cluster')"
                                       ".getBoundingClientRect(); return JSON.stringify([b.left + b.width / 2,"
                                       " b.top + b.height / 2]); })()"))
            for kind in ('mousePressed', 'mouseReleased'):
                cdp.send('Input.dispatchMouseEvent', type=kind, x=box[0], y=box[1], button='left', clickCount=1)
            cdp.wait_for("document.activeElement && document.activeElement.classList.contains('map-stops')",
                         5, 'the numbered list to take focus')
        finally:
            cdp.close()

    def test_the_county_names_are_near_and_clean_at_390_and_1440(self):
        for width in (390, 1440):
            self._check(self._look(width), f'county at {width}')

    def test_the_emigrants_stops_are_near_clean_and_listed_at_390_and_1440(self):
        for width in (390, 1440):
            data = self._look(width, f'#person={EMIGRANT}')
            self._check(data, f'journey at {width}')
            height, count = data['stops'].split(',')
            self.assertGreater(float(height), 100, f'the numbered list shows at {width}')
            self.assertEqual(int(count), 17)


if __name__ == '__main__':
    unittest.main()
