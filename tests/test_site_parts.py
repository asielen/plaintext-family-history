"""
test_site_parts.py: the Records page and the search box of a large family
site, fetched a part at a time (tools/site_parts.py, vendor/fha-parts.js;
TOOLING 12, "Long lists in parts").

What a cousin gains: on a phone, the Records page and the search box of a
site with 100,000 records answer after about a megabyte, not 40. What must
not change: every record is still found, every count is right, the order
holds, nobody withheld is in any part, and it works by double click from a
USB stick as it does from the web.

The same made-up archive is built twice, once as whole lists and once cut
into parts, and the two are asked the same questions, in node and in a real
browser.
"""

import contextlib
import functools
import http.server
import json
import re
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import site_parts                 # noqa: E402
import test_site_both as both_tests   # noqa: E402  (its two-site archive)
import test_site_indexes as idx   # noqa: E402  (its fixture helpers)
from _cdp import Cdp              # noqa: E402

base, site = idx.base, idx.site
VENDOR = ROOT / 'tools' / 'templates' / 'vendor'
B32 = '0123456789abcdefghjkmnpqrstvwxyz'
SURNAMES = ('Hartley', 'Cole', "O'Brien", 'Kowalski', 'Bradford', 'Ashby')
GIVEN = ('Thomas', 'Margaret', 'Edith', 'Philip', 'Józefa', 'William', 'Mary')
TITLES = ('census, Fairview', 'marriage of the {s} family', '{s} family Bible', 'Letter from “{s}” (copy)',
          'St. Mary’s baptisms', 'Obituary, {s}')
KINDS = ('census', 'vital-record', 'letter', 'newspaper', 'photo')
HELD = ('FamilySearch', 'familysearch ', 'National Archives', '', 'unknown', 'Breton County (courthouse)')


def _id(prefix, n):
    return f'{prefix}-n' + ''.join(B32[(n >> s) % 32] for s in range(40, -1, -5))


def smaller(**kw):
    """Lists cut from a handful of entries up, into parts of a few."""
    want = {'PARTS_FROM': 20, 'FIND_MEAN': 4, 'RECORD_MEAN': 7, **kw}
    return unittest.mock.patch.multiple(site_parts, **want)


class _Many(base._Base):
    """Forty people and 180 records, a living man and a private record."""

    def seed(self):
        self.config('')
        self.pids = [_id('p', n * 7919) for n in range(40)]
        for n, pid in enumerate(self.pids):
            self.person(pid, f'{GIVEN[n % 7]} {SURNAMES[n % 6]}', sex='FM'[n % 2])
        self.person(base.LIVE, 'Walter Livesey', living='true')
        self.place(base.ELM_CREEK, 'Elm Creek, Kansas')
        for n in range(180):
            self.record(n)
        self.source('s-pppppppppp', 'Sealed register of Rupert Sequester', restricted=1)
        self.claim('c-pppppppppp', 's-pppppppppp', 'residence', '1880', [self.pids[0], base.LIVE])
        # One old letter names two lodges: the search box opens it for either.
        self.source('s-qqqqqqqqqq', 'Letter about the lodges', source_type='letter', date='1839')
        for n, name in enumerate(('Harmony Lodge', 'Zion Lodge')):
            self.claim(_id('c', 900 + n), 's-qqqqqqqqqq', 'residence', '1839', [self.pids[0]])
            self.conn.execute('UPDATE claims SET value_org = ? WHERE id = ?', (name, _id('c', 900 + n)))

    def record(self, n, title=None):
        sid = _id('s', n * 104729)
        year = None if n % 11 == 0 else str(1840 + (n * 37) % 90)
        self.source(sid, title or f'{year or ""} {TITLES[n % 6].format(s=SURNAMES[n % 5])} {n}'.strip(),
                    source_type=KINDS[n % 5], date=year)
        self.conn.execute('UPDATE sources SET repository = ? WHERE id = ?', (HELD[n % 6], sid))
        self.claim(_id('c', n), sid, 'residence', year, sorted({self.pids[n % 40], self.pids[(n * 3) % 40]}))
        self.conn.execute('UPDATE claims SET place_id = ? WHERE id = ?', (base.ELM_CREEK, _id('c', n)))
        return sid


class CuttingTests(unittest.TestCase):
    """One new entry leaves nearly every part as it was."""

    def entries(self, n):
        return [{'href': f'sources/{_id("s", i * 7)}.html'} for i in range(n)]

    def test_a_new_entry_changes_one_part_and_no_other_name(self):
        was = self.entries(3000)
        for at in (0, 1, 1500, 3000):
            new = was[:at] + [{'href': f'sources/{_id("s", 999_983)}.html'}] + was[at:]
            old, got = (dict(site_parts.cut(e, site_parts._href, 50)) for e in (was, new))
            same = [c for c in old if got.get(c) == old[c]]
            self.assertGreaterEqual(len(same), len(old) - 1, at)
            old, got = (site_parts.Refs(site_parts.cut(e, site_parts._href, 50), site_parts._href) for e in (was, new))
            moved = [k for k in old.at
                     if (old.codes[old.at[k][0]], old.at[k][1]) != (got.codes[got.at[k][0]], got.at[k][1])]
            self.assertLess(len(moved), 400, at)

    def test_every_entry_has_its_own_place(self):
        refs = site_parts.Refs(site_parts.cut(self.entries(3000), site_parts._href, 50), site_parts._href)
        self.assertEqual(len({(refs.codes[i], s) for i, s in refs.at.values()}), 3000)
        self.assertEqual(len(set(refs.codes)), len(refs.codes))

    def test_a_short_list_is_not_cut(self):
        self.assertFalse(site_parts.in_parts({'sources': [1] * site_parts.PARTS_FROM}))
        self.assertTrue(site_parts.in_parts({'sources': [1] * site_parts.PARTS_FROM, 'people': [1]}))


# Loads both builds in one node process and answers a list of questions with
# each. `parts` reads its files at once, as `api.fetch` is made to here.
_ASK = r"""
const fs = require('fs'), vm = require('vm'), path = require('path');
const input = JSON.parse(fs.readFileSync(0, 'utf8'));
global.window = {};
const S = require(input.vendor + '/fha-search.js'), I = require(input.vendor + '/fha-index.js');
const P = require(input.vendor + '/fha-parts.js');
const read = (dir, name) => new Function(fs.readFileSync(path.join(dir, 'data', name), 'utf8'))();
read(input.whole, 'search-data.js'); read(input.whole, 'sources-data.js'); read(input.parts, 'find.js');
let asked = new Set();
global.FHA_PART = window.FHA_PART;
P.fetch = (name, done) => { asked.add(name); read(input.parts, name + '.js'); done(); };
const data = S.collect(window), names = window.FHA_SEARCH, rows = window.FHA_SOURCES.sources;
const cfg = I.sourceConfig(names);
const bare = l => l.map(e => ({href: e.href, name: e.name || e.title, married: e.married, near: e.near,
                               line: e.line, years: e.years}));
const run = fn => { let out; P.work(() => { out = fn(); }, () => { throw new Error('a part is missing'); }); return out; };
const kinds = P.OWN_WORDS, out = [];
for (const q of input.search) {
  const found = S.search(data, q), close = S.closeMatches(data, q, found);
  const whole = kinds.map(k => bare(found[k])).concat([bare(close.people), bare(close.places)]);
  const cut = run(() => kinds.map(k => bare(P.entries(P.matches(k, q), q)))
    .concat([bare(P.entries(P.near('people', q), q)), bare(P.entries(P.near('places', q), q))]));
  out.push([q, whole, cut, S.suggestions(data, q), run(() => P.suggestions(q))]);
}
const list = run(() => P.records()), lists = [];
const show = (r) => ({href: r.href, title: r.title, date: r.date, kind: r.kind, held: r.held, people: r.people,
  facts: r.facts, differ: r.differ, thumb: r.thumb, note: r.note, tag: r.tag});
for (const state of input.lists) {
  const side = (rows, cfg, row) => {
    const chosen = I.facets(rows, state, cfg), group = !state.q && cfg.group(state.sort || 'old');
    return {counts: chosen.counts, rows: chosen.list.map(row), groups: group ? chosen.list.map(group) : null,
            tally: group ? I.groupCounts(chosen.list, group) : null};
  };
  lists.push([state, side(rows, cfg, r => show(I.sourceRowData ? I.sourceRowData(r, names, window.FHA_SOURCES.tags) : r)),
              run(() => { list.ready(state); return side(list.rows, list.cfg, r => show(list.row(r))); })]);
}
process.stdout.write(JSON.stringify({out, lists, asked: asked.size,
  at: [0, 7, 90, rows.length - 1].map(i => [rows[i].href, run(() => P.sourceAt(i)).href]),
  past: P.sourceAt(rows.length)}));
"""


@unittest.skipUnless(idx.HAS_NODE, 'node is not installed')
class SameAnswersTests(_Many):
    """Whatever is typed or chosen, the parts answer as the whole lists do."""

    SEARCHES = ('hartley', 'edyth hart', 'ha', 'marg cole', 'Molly', 'tom hartley', 'hartly', 'obrien', "O'Brien",
                'josefa', 'step', 'phil', 'census fair', '1880', 'j kowalsky', 'x', 'yy', 'elm crek', 'letter copy',
                'zzz', 'bible hartley', 'st mary', 'wm bradford', 'ashbi', 'a',
                'harmony lodge', 'zion', 'lodge')
    LISTS = [{}, *({'sort': s} for s in ('new', 'type', 'title', 'pub')),
             {'type': 'Census'}, {'decade': '1880'}, {'decade': 'undated'}, {'type': 'Letter', 'decade': '1850'},
             {'q': 'hartley'}, {'q': 'hartley', 'sort': 'title'}, {'q': 'familysearch'}, {'q': 'artley'},
             {'q': 'margaret census'}, {'q': 'mary’s'}, {'q': 'courthouse)'}, {'q': 'bible', 'type': 'Letter'},
             {'q': 'nothing here'}, {'q': '(copy'}, {'q': 'kowalsky'}, {'q': 'hartley', 'sort': 'pub', 'decade': '1880'}]

    def test_the_parts_answer_as_the_whole_lists_do(self):
        self.seed()
        whole, parts = self.root / 'whole', self.root / 'parts'
        self.build(out=whole)
        with smaller():
            self.build(out=parts)
        self.assertTrue((whole / 'data' / 'sources-data.js').is_file())
        self.assertFalse((parts / 'data' / 'sources-data.js').exists())
        lists = [*self.LISTS, {'person': self.pids[3]}, {'person': self.pids[3], 'sort': 'new', 'q': 'census'},
                 {'person': 'p-zzzzzzzzzz'}, {'place': base.ELM_CREEK, 'type': 'Census'}]
        r = subprocess.run(['node', '-e', _ASK], capture_output=True, text=True, encoding='utf-8', input=json.dumps(
            {'vendor': VENDOR.as_posix(), 'whole': str(whole), 'parts': str(parts),
             'search': self.SEARCHES, 'lists': lists}))
        self.assertEqual(r.returncode, 0, r.stderr)
        got = json.loads(r.stdout)
        self.maxDiff = 3000
        for q, want, cut, want_box, cut_box in got['out']:
            with self.subTest(search=q):
                self.assertEqual(cut, want)
                self.assertEqual(cut_box, want_box)
        found = {q: sum(map(len, want)) for q, want, *_ in got['out']}
        self.assertTrue(all(found[q] for q in ('hartley', 'Molly', 'hartly', 'obrien', 'elm crek', 'harmony lodge', 'zion')), found)
        for state, want, cut in got['lists']:
            with self.subTest(records=state):
                self.assertEqual(cut, want)
        self.assertEqual(len(got['lists'][0][1]['rows']), 181)
        for want, have in got['at']:
            self.assertEqual(have, want)
        self.assertIsNone(got['past'])


class FilesTests(_Many):
    def build(self, **kw):
        with smaller():
            return super().build(**kw)

    def data_files(self):
        return {p.relative_to(self.out).as_posix(): p.read_bytes()
                for p in sorted((self.out / 'data').rglob('*.js'))}

    def test_nobody_withheld_is_in_any_part_or_count(self):
        self.seed()
        self.build()
        files = self.data_files()
        self.assertGreater(len(files), 60)
        text = b''.join(files.values()).decode('utf-8').lower()
        for word in ('livesey', 'walter', base.LIVE, 'sequester', 'sealed', 's-pppppppppp'):
            self.assertNotIn(word, text)
        self.assertIn('"n":181', files['data/records/index.js'].decode())

    def test_one_new_record_rewrites_few_files_and_leaves_no_old_one(self):
        self.seed()
        self.build()
        was = self.data_files()
        self.record(500, title='Hartley deed')
        self.build()
        now = self.data_files()
        parts = {n for n in was if n.startswith(('data/find/', 'data/records/'))}
        changed = [n for n in parts if now.get(n) != was[n]]
        self.assertLess(len(changed), len(parts) / 2, changed)
        whole_lists = {'index', 'found', 'by-title', 'by-held', 'words'}
        rows = [n for n in changed if n.startswith('data/records/')
                and Path(n).stem not in whole_lists and not Path(n).stem.startswith(('w-', 'who-'))]
        self.assertLessEqual(len(rows), 1)
        # The folder is what an empty one would get.
        other = self.root / 'other'
        self.build(out=other)
        fresh = {p.relative_to(other).as_posix(): p.read_bytes() for p in (other / 'data').rglob('*.js')}
        self.assertEqual(now, fresh)

    def test_a_list_that_grows_past_the_line_or_back_leaves_no_file_of_the_other_form(self):
        self.seed()
        self.build()
        self.assertTrue((self.out / 'data' / 'records').is_dir())
        base._Base.build(self)
        self.assertFalse((self.out / 'data' / 'records').exists())
        self.assertFalse((self.out / 'data' / 'find').exists())
        self.assertIn('"whole":true', (self.out / 'data' / 'find.js').read_text(encoding='utf-8'))
        self.assertTrue((self.out / 'data' / 'sources-data.js').is_file())

    def test_with_search_off_the_list_still_comes_in_parts_and_says_nothing_more(self):
        self.seed()
        self.config('site:\n  search: false\n')
        self.build()
        files = self.data_files()
        self.assertIn('data/records/index.js', files)
        self.assertFalse([n for n in files if '/names-' in n or '/people-' in n or '/who-' in n or '/w-' in n])
        self.assertTrue([n for n in files if '/find/sources-' in n])   # titles for the relationship page

    def test_with_search_off_a_surname_page_leads_to_the_whole_sources_page(self):
        # There is no search to send them to: the words would find nothing.
        self.seed()
        self.config('site:\n  search: false\n')
        with unittest.mock.patch.object(site, '_SURNAME_RECORDS', 3):
            self.build()
            page = next((self.out / 'surnames').glob('*hartley*.html')).read_text(encoding='utf-8')
            self.assertIn('the ones that name most of the family', page)
            self.assertNotIn('#q=', page)
            self.assertIn('href="../sources.html">', page)
            self.config('')
            self.build()
        page = next((self.out / 'surnames').glob('*hartley*.html')).read_text(encoding='utf-8')
        self.assertIn('sources.html#q=Hartley', page)

    def test_every_record_is_reached_with_no_script(self):
        self.seed()
        self.build()
        page = (self.out / 'sources.html').read_text(encoding='utf-8')
        noscript = ''.join(re.findall(r'<noscript>(.*?)</noscript>', page, re.S))
        found = set()
        for href in re.findall(r'href="(records/[^"]+)"', noscript):
            found |= set(re.findall(r'href="\.\./(sources/[^"]+)"', (self.out / href).read_text(encoding='utf-8')))
        self.assertEqual(len(found), 181)
        self.assertTrue(all((self.out / f).is_file() for f in found))


class QuickAndBothTests(both_tests._BothCase):
    """After an edit, the site a quick build leaves is the site a full build
    makes, for the family site and the owner's preview built together."""

    SOURCE = 'sources/census/1880-census-fairview-hartley-household_s-4f5f215e60.md'

    def setUp(self):
        for patch in (smaller(PARTS_FROM=5), unittest.mock.patch.object(both_tests.site, '_INDEX_PAGE_SIZE', 5)):
            patch.start()
            self.addCleanup(patch.stop)
        super().setUp()

    def test_both_sites_in_parts_equal_each_built_alone_after_edits(self):
        self.both()
        for out in (self.shared_out, self.linked_out):
            self.assertTrue((out / 'data' / 'records' / 'index.js').is_file())
            self.assertTrue(list((out / 'data' / 'find').glob('*.js')))
            self.assertTrue(list((out / 'records').glob('*.html')))
        text = (self.root / self.SOURCE).read_text(encoding='utf-8')
        title = re.search(r'^title: *(.+)$', text, re.M).group(0)
        self.set_field(self.SOURCE, title, 'title: Quillfeather household, counted in 1880')
        both_tests._quiet(both_tests.index_mod.update_index, self.root, {}, changed=True)
        self.both(changed=True)
        found = b''.join(p.read_bytes() for p in (self.shared_out / 'data').rglob('*.js'))
        self.assertIn(b'Quillfeather household', found)
        self.assert_each_site_as_alone()
        (self.root / self.SOURCE).unlink()      # a record taken away
        both_tests._quiet(both_tests.index_mod.update_index, self.root, {}, changed=True)
        self.both(changed=True)
        found = b''.join(p.read_bytes() for p in (self.shared_out / 'data').rglob('*.js'))
        self.assertNotIn(b'Quillfeather', found)
        self.assert_each_site_as_alone()


class LongPagesTests(_Many):
    """What's new and Where the records differ, cut into linked pages."""

    def assert_links_arrive(self, pages):
        for page in pages:
            text = page.read_text(encoding='utf-8')
            for link in set(re.findall(r'(?:href|src)="([^"#?:]+)["#?]', text)):
                self.assertTrue((page.parent / link).exists(), (page.name, link))

    def test_a_busy_month_is_started_on_whats_new_and_whole_on_its_own_pages(self):
        self.seed()
        self.config('site:\n  whats_new: true\n')
        self.conn.execute("UPDATE claims SET reviewed = '2026-05-04'")
        with unittest.mock.patch.multiple(site, _NEWS_WHOLE_MONTH=30, _NEWS_ON_PAGE=5, _NEWS_A_PAGE=20):
            result = self.build()
        page = (self.out / 'whats-new.html').read_text(encoding='utf-8')
        self.assertEqual(page.count('New record:'), 5)
        self.assertRegex(page, r'<a href="whats-new/2026-05\.html">All \d+ changes in May 2026</a>')
        pages = sorted(self.out.glob('whats-new/2026-05*.html'))
        self.assertGreater(len(pages), 2)
        records = [r for p in pages for r in re.findall(r'New record: <a href="\.\./(sources/[^"]+)"', p.read_text(encoding='utf-8'))]
        self.assertEqual((len(records), len(set(records))), (181, 181))
        first = (self.out / 'whats-new' / '2026-05.html').read_text(encoding='utf-8')
        for p in pages:
            if p.name != '2026-05.html':
                self.assertIn(f'href="{p.name}"', first)
        self.assertEqual(result['pages'], len(list(self.out.rglob('*.html'))))
        self.assert_links_arrive(pages)
        with unittest.mock.patch.object(site, '_NEWS_WHOLE_MONTH', 1000):
            self.build()     # the month whole again: its pages go
        self.assertFalse((self.out / 'whats-new').exists())

    def test_a_long_list_of_differing_records_is_cut_into_linked_pages(self):
        self.seed()
        for n, pid in enumerate(self.pids):
            for k, year in enumerate(('1840', '1861')):
                sid = self.record(1000 + 2 * n + k)
                self.birth(_id('c', 5000 + 2 * n + k), sid, pid, year)
        with unittest.mock.patch.multiple(site, _DIFFER_ON_ONE_PAGE=10, _DIFFER_A_PAGE=6):
            self.build()
        pages = [self.out / 'records-differ.html', *self.out.glob('records-differ/*.html')]
        self.assertGreater(len(pages), 2)
        heads = [h for p in pages for h in re.findall(r'<h2 class="section-heading visually-hidden"', p.read_text(encoding='utf-8'))]
        self.assertEqual(len(heads), 40)
        first = pages[0].read_text(encoding='utf-8')
        for p in pages[1:]:
            self.assertIn(f'href="records-differ/{p.name}"', first)
            self.assertIn('href="../records-differ.html"', p.read_text(encoding='utf-8'))
        self.assert_links_arrive(pages)
        self.build()        # short enough for one page: the further ones go
        self.assertFalse((self.out / 'records-differ').exists())


class _Quiet(http.server.SimpleHTTPRequestHandler):
    asked: list = []
    lost = ''
    slow = ''

    def do_GET(self):   # noqa: N802
        self.asked.append(self.path)
        if self.slow and self.slow in self.path:
            self.in_two_pieces()
            return
        if self.lost and self.lost in self.path:
            self.send_error(503)
            return
        super().do_GET()

    def in_two_pieces(self):
        """The page as a slow line brings it: for a moment it is open with
        its list not there yet."""
        page = Path(self.translate_path(self.path)).read_bytes()
        cut = page.index(b'<article')
        self.send_response(200)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(page)))
        self.end_headers()
        self.wfile.write(page[:cut])
        self.wfile.flush()
        time.sleep(0.5)
        self.wfile.write(page[cut:])

    def log_message(self, *args):
        pass


class _Host(http.server.ThreadingHTTPServer):
    # A page asks for a dozen parts at once. Python lets five connections
    # wait, and Windows refuses the rest, as if those parts were lost.
    request_queue_size = 128


@contextlib.contextmanager
def served(folder):
    """The site from a plain web host: (address, handler); the handler's
    `asked` lists what was fetched, `lost` is a path it refuses, `slow` a page
    it sends in two pieces."""
    handler = type('_Handler', (_Quiet,), {'asked': [], 'lost': '', 'slow': ''})
    server = _Host(('127.0.0.1', 0), functools.partial(handler, directory=str(folder)))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f'http://127.0.0.1:{server.server_port}/', handler
    finally:
        server.shutdown()
        server.server_close()


_ROWS = "Array.from(document.querySelectorAll('[data-index-list] a')).map(function (a) { return a.textContent; })"
_COUNT = "document.querySelector('[data-index-count]').textContent"
# False, never an error, while a page is still arriving and has no list yet.
_DRAWN = "!!document.querySelector('[data-index][data-drawn]')"


@unittest.skipUnless(idx.CHROME, 'Chrome is not installed')
class InTheBrowserTests(_Many):
    """The pages as a cousin uses them, from the web and from a USB stick,
    beside the same site with its lists whole."""

    @classmethod
    def setUpClass(cls):
        cls._home = tempfile.TemporaryDirectory()
        maker = cls('seed')
        maker.setUp()
        try:
            maker.seed()
            cls.whole, cls.cut = Path(cls._home.name) / 'whole', Path(cls._home.name) / 'cut'
            maker.build(out=cls.whole)
            with smaller():
                maker.build(out=cls.cut)
            cls.person_id = maker.pids[3]
        finally:
            maker.tearDown()

    @classmethod
    def tearDownClass(cls):
        cls._home.cleanup()

    def setUp(self):
        super().setUp()
        if self._testMethodName == 'seed':
            return
        self.cdp = Cdp(idx.CHROME, 1050, 900, shared=True)
        self.addCleanup(self.cdp.close)

    def both(self):
        """The cut site's address, from the web and from a folder."""
        with served(self.cut) as (address, _handler):
            yield address
        yield self.cut.as_uri() + '/'

    def see(self, address, count=None):
        self.cdp.open('about:blank')
        self.cdp.open(address)
        self.cdp.wait_for(_DRAWN, 20, 'the list')
        if count:
            self.cdp.wait_for(f'{_COUNT}.indexOf({json.dumps(count)}) >= 0', 20, count)
        return self.cdp.value(f'JSON.stringify([{_COUNT}, {_ROWS}])')

    def test_a_list_reads_the_same_as_the_whole_one(self):
        views = ('sources.html', 'sources.html#page=3', 'sources.html#sort=new&page=2', 'sources.html#type=Census',
                 'sources.html#decade=1880&sort=title', 'sources.html#q=hartley',
                 f'sources.html#person={self.person_id}', 'search.html#q=hartley', 'search.html#q=hartly&kind=people',
                 'search.html#q=Molly')
        want = {v: self.see(self.whole.as_uri() + '/' + v) for v in views}
        self.assertEqual(len(json.loads(want['sources.html'])[1]), 50)
        for address in self.both():
            for v in views:
                with self.subTest(address.split(':')[0], view=v):
                    self.assertEqual(self.see(address + v), want[v])

    def test_the_header_box_and_the_pickers_suggest_as_before(self):
        def type_into(selector, words):
            self.cdp.value(f"document.querySelector({json.dumps(selector)}).focus()")
            self.cdp.send('Input.insertText', text=words)
            return self.cdp.wait_for("(function () { var o = Array.from(document.querySelectorAll('.combo-list:not([hidden]) li'));"
                                     " return o.length ? o.map(function (x) { return x.textContent; }).join('|') : ''; })()",
                                     20, 'the suggestions')
        page = 'persons/' + self.person_id + '.html'
        for where, selector in ((page, '#site-q'), ('sources.html', '[data-picker="person"]')):
            self.see_page(self.whole.as_uri() + '/' + where)
            want = type_into(selector, 'hartl')
            self.assertIn('Hartley', want)
            for address in self.both():
                with self.subTest(address.split(':')[0], where=where):
                    self.see_page(address + where)
                    self.assertEqual(type_into(selector, 'hartl'), want)

    def see_page(self, address):
        self.cdp.open('about:blank')
        self.cdp.open(address)

    def test_choosing_a_kind_keeps_focus_and_says_the_new_count(self):
        for address in self.both():
            with self.subTest(address.split(':')[0]):
                self.see(address + 'sources.html')
                self.cdp.value("""(function () { var b = document.querySelector('[data-filter="type"] [data-value="Census"]');
                                   b.focus(); b.click(); })()""")
                self.cdp.wait_for(f"{_COUNT}.indexOf('of 36 records (filtered from 181)') > 0", 20, 'the count')
                self.assertEqual(self.cdp.value('document.activeElement.getAttribute("data-value")'), 'Census')
                self.assertEqual(self.cdp.value(
                    "document.querySelector('[data-index-count]').getAttribute('aria-live')"), 'polite')
                self.assertFalse(self.cdp.value("document.querySelector('[data-index-list]').hasAttribute('aria-busy')"))

    def test_the_header_box_leaves_the_pages_own_list_working(self):
        # Using it loads the parts script; the page already has its own.
        want = self.see(self.whole.as_uri() + '/sources.html#sort=title&page=3')
        for address in self.both():
            with self.subTest(address.split(':')[0]):
                self.see(address + 'sources.html')
                self.cdp.value("(function () { window.firstParts = FhaParts;"
                               " document.querySelector('#site-q').focus(); })()")
                self.cdp.send('Input.insertText', text='hartl')
                self.cdp.wait_for("!!document.querySelector('.combo-list:not([hidden]) li')", 20, 'the suggestions')
                self.assertTrue(self.cdp.value('window.firstParts === FhaParts'))
                self.cdp.value("location.hash = 'sort=title&page=3'")
                self.cdp.wait_for(f"{_COUNT}.indexOf('Showing 101 to') === 0", 20, 'the third page')
                self.assertEqual(self.cdp.value(f'JSON.stringify([{_COUNT}, {_ROWS}])'), want)

    def test_an_old_address_with_words_opens_the_whole_list_when_search_is_off(self):
        self.seed()
        self.config('site:\n  search: false\n')
        with smaller():
            self.build()
        for state in ('q=hartley', f'person={self.pids[3]}'):
            with self.subTest(state):
                self.see(self.out.as_uri() + '/sources.html#' + state, 'of 181 records')
                self.assertTrue(self.cdp.value("!document.querySelector('.list-stuck:not([hidden])')"))

    def test_paper_that_cannot_hold_the_whole_list_says_so(self):
        # Printed from a folder before the rest of the list was read.
        self.see(self.cut.as_uri() + '/sources.html')
        self.cdp.value("(function () { Object.keys(FhaParts.got).forEach(function (n) {"
                       " if (/^records\\/[0-9a-z]{5}$/.test(n) && n !== 'records/index') delete FhaParts.got[n]; }); })()")
        self.cdp.value("window.dispatchEvent(new Event('beforeprint'))")
        self.assertEqual(self.cdp.value("document.querySelectorAll('.rrow').length"), 50)
        said = self.cdp.value("document.querySelector('.print-short').textContent")
        self.assertIn('Showing 1 to 50 of 181 records', said)
        self.assertEqual(self.cdp.value("document.querySelector('.fbar .print-short')"), None)
        self.cdp.value("window.dispatchEvent(new Event('afterprint'))")
        self.assertFalse(self.cdp.value("!!document.querySelector('.print-short')"))

    def test_a_site_published_while_the_page_is_open_is_never_mixed_with_the_old_one(self):
        self.seed()
        def publish():
            with smaller():
                self.build()
        publish()
        with served(self.out) as (address, handler):
            self.see(address + 'sources.html')
            gone = _id('s', 11 * 104729)       # one with no date, so on the last page
            self.conn.execute('DELETE FROM sources WHERE id = ?', (gone,))
            self.conn.execute('DELETE FROM claims WHERE source_id = ?', (gone,))
            publish()
            self.cdp.value("location.hash = 'page=4'")
            self.cdp.wait_for("!!document.querySelector('.list-stuck:not([hidden])')", 20, 'the button')
            self.assertEqual(self.cdp.value(_COUNT), 'The list has changed since this page was opened.')
            handler.slow = '/sources.html'
            self.cdp.value("window.before = true; document.querySelector('.list-stuck button').click()")
            self.cdp.wait_for(f"!window.before && {_DRAWN} && {_COUNT}.indexOf('Showing 151 to 180 of 180') === 0", 20, 'the new list')
        # The scripts are asked for under the build's own mark, so a copy the
        # browser kept from the last build is never read with this one.
        self.assertTrue([p for p in handler.asked if re.search(r'/data/records/index\.js\?v=.', p)])
        self.assertFalse([p for p in handler.asked if '/data/records/' in p and '?v=' not in p])

    def test_a_person_filter_never_counts_with_a_newer_sites_file(self):
        # Her records' file arrives from a newer site: it names records this
        # list does not have, so the number would be neither site's.
        self.see(self.cut.as_uri() + '/sources.html')
        last = self.person_id[-1]
        for words in ('zzzzz00', '0000000'):       # an unknown part, an unknown place in a known one
            with self.subTest(words):
                self.see(self.cut.as_uri() + '/sources.html')
                self.cdp.value(f"FHA_PART('records/who-{last}', {{'{self.person_id}': ['Edith', '{words}']}})")
                self.cdp.value(f"location.hash = 'person={self.person_id}'")
                self.cdp.wait_for("!!document.querySelector('.list-stuck:not([hidden])')", 20, 'the button')
                self.assertEqual(self.cdp.value(_COUNT), 'The list has changed since this page was opened.')

    def test_a_search_result_that_is_gone_is_left_out_of_the_box(self):
        with served(self.cut) as (address, _handler):
            self.see(address + 'sources.html')
            self.cdp.value("FhaParts.work(function () { FhaParts.suggestions('hartley'); window.allIn = true; }, null)")
            self.cdp.wait_for('window.allIn === true', 20, 'the suggestions and all they need')
            got = self.cdp.value("""(function () {
              Object.keys(FhaParts.got).forEach(function (n) {
                if (/^find\\/people-/.test(n)) FhaParts.got[n] = { s: '', e: [] };
              });
              var out = FhaParts.suggestions('hartley');
              return JSON.stringify(out.map(function (o) { return o.kind || 'x'; }));
            })()""")
            self.assertTrue(json.loads(got))

    def test_only_the_parts_shown_are_fetched_from_the_web(self):
        with served(self.cut) as (address, handler):
            self.see(address + 'sources.html')
            data = [p for p in handler.asked if '/data/' in p]
            every = len(list((self.cut / 'data' / 'records').glob('*.js')))
            self.assertLess(len(data), every / 2, data)
            self.assertFalse([p for p in data if 'search-data' in p or 'sources-data' in p])

    def test_paper_holds_the_whole_list(self):
        for address in self.both():
            with self.subTest(address.split(':')[0]):
                self.see(address + 'sources.html#type=Census')
                if address.startswith('file'):     # the rest of the list is loading quietly
                    self.cdp.wait_for("Object.keys(FhaParts.got).filter(function (n) {"
                                      " return /^records/.test(n); }).length > 3", 20, 'the rest')
                    self.cdp.wait_for("FhaParts.now(function () { FhaParts.all(FhaParts.records().files("
                                      "FhaParts.records().rows.filter(function (r) {"
                                      " return FhaParts.records().cfg.filters.type(r, 'Census'); }))); })", 20, 'the rest')
                self.cdp.value("window.dispatchEvent(new Event('beforeprint'))")
                self.assertEqual(self.cdp.value("document.querySelectorAll('.rrow').length"), 36)
                self.cdp.value("window.dispatchEvent(new Event('afterprint'))")

    def test_a_part_that_does_not_arrive_never_leaves_a_wrong_count(self):
        with served(self.cut) as (address, handler):
            self.see(address + 'sources.html')
            handler.lost = '/data/records/by-title'
            self.cdp.value("location.hash = 'sort=title'")
            self.cdp.wait_for("!!document.querySelector('.list-stuck:not([hidden])')", 20, 'the button')
            self.assertEqual(self.cdp.value(_COUNT), 'This part of the list did not arrive.')
            handler.lost = ''
            self.cdp.value("document.querySelector('.list-stuck button').click()")
            self.cdp.wait_for(f"{_COUNT} === 'Showing 1 to 50 of 181 records'", 20, 'the list')
            self.assertTrue(self.cdp.value("document.querySelector('.list-stuck').hidden"))


if __name__ == '__main__':
    unittest.main()
