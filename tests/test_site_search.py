"""
test_site_search.py: the search box on every page of the family site
(TOOLING 12 "Pages", "Search").

What a relative sees: one box at the top of every page. Typing "Kowalsky"
finds Kowalski, typing "Hartley" also finds Margaret Cole because she married
Thomas Hartley, and it works from a USB stick with no internet. The words it
searches ship as one file every visitor downloads (`data/search-data.js`), so
that file must hold nothing a page on the shared site does not already show:
no living, unknown, restricted or by-request person, no private name, no
married surname through a hidden spouse or a private marriage record, no
private record, and no count of who was left out.

Builds a synthetic .cache/index.sqlite from index.py's DDL, the way
tests/test_site_rings_calendar.py does. Temp fixtures only. The JavaScript
half is checked with node where node is installed (CI's runner has it; a
machine without node skips those tests).
"""

import html
import importlib.util
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

from index import _DDL as INDEX_DDL
from _lib import index_manifest_path, record_path_manifest, write_path_manifest

# site.py's stem collides with the stdlib `site` module, so it is loaded by
# path under a private name (as tests/test_site.py and fha.py do).
_spec = importlib.util.spec_from_file_location('fha_site_search', ROOT / 'tools' / 'site.py')
site = importlib.util.module_from_spec(_spec)
sys.modules['fha_site_search'] = site
_spec.loader.exec_module(site)

SEARCH_JS = ROOT / 'tools' / 'templates' / 'vendor' / 'fha-search.js'
INDEX_JS = ROOT / 'tools' / 'templates' / 'vendor' / 'fha-index.js'
RESULTS_JS = ROOT / 'tools' / 'templates' / 'vendor' / 'fha-results.js'
CHROME = next((c for c in (shutil.which('chrome'), shutil.which('google-chrome'), shutil.which('chromium'),
                           r'C:\Program Files\Google\Chrome\Application\chrome.exe')
               if c and Path(c).is_file()), None)

MARGARET = 'p-aaaaaaaaaa'   # deceased, married Thomas
THOMAS = 'p-bbbbbbbbbb'     # deceased
JOSEFA = 'p-cccccccccc'     # deceased, accented name
LIVE = 'p-dddddddddd'       # living: true
UNK = 'p-eeeeeeeeee'        # living: unknown
SECRET = 'p-ffffffffff'     # deceased, restricted: true
QUIET = 'p-gggggggggg'      # deceased, restricted: by-request
EDITH = 'p-hhhhhhhhhh'      # deceased, married to the living man
STUB = 'p-jjjjjjjjjj'       # deceased stub (no page on a shared site)

ELM_CREEK = 'l-aaaaaaaaaa'
KANSAS = 'l-bbbbbbbbbb'

# Every withheld person, with the words that would give them away: their
# name, each part of it, their id and the year they were born. None of these
# may appear anywhere in the shared search file.
WITHHELD = {
    LIVE: ('Walter Livesey', '1951'),
    UNK: ('Ursula Unwin', '1932'),
    SECRET: ('Rupert Sequester', '1843'),
    QUIET: ('Prudence Quayle', '1847'),
}


def _js_data(text: str, name: str = 'FHA_SEARCH') -> dict:
    """The JSON inside `window.FHA_SEARCH = {...};` (or another global)."""
    prefix = f'window.{name} = '
    assert text.startswith(prefix), text[:60]
    body = text[len(prefix):].rstrip()
    assert body.endswith(';'), body[-20:]
    return json.loads(body[:-1])


class _Base(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        cache = self.root / '.cache'
        cache.mkdir(parents=True)
        self.conn = sqlite3.connect(str(cache / 'index.sqlite'))
        self.conn.executescript(INDEX_DDL)
        self.conn.row_factory = sqlite3.Row
        self.out = self.root / '.cache' / 'site'
        self.config('')

    def tearDown(self) -> None:
        self.conn.close()
        self._tmp.cleanup()

    # Seeding

    def config(self, text: str) -> None:
        (self.root / 'fha.yaml').write_text('roots: {}\n' + text, encoding='utf-8')

    def person(self, pid, name, *, living='false', tier='curated', sex='F', extra=''):
        surname = name.split()[-1]
        rel = f'people/{surname.lower()}_{pid}.md'
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f'---\nid: {pid}\nname: {name}\nliving: {living}\n{extra}---\n# {name}\n',
                        encoding='utf-8')
        self.conn.execute(
            'INSERT INTO persons(id, name, surname, sex, living, tier, status, path) '
            'VALUES (?,?,?,?,?,?,?,?)',
            (pid, name, surname, sex, living, tier, 'active', rel))

    def source(self, sid, title, *, source_type='vital-record', restricted=0, extra='',
               restricted_claims=(), date=None):
        rel = f'sources/{source_type}/src_{sid}.md'
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = ['---', f'id: {sid}', f'title: "{title}"', f'source_type: {source_type}',
                 'citation: "A citation."']
        if extra:
            lines.append(extra.rstrip('\n'))
        lines += ['---', '', '## Claims', '```yaml']
        for cid in restricted_claims:
            lines += [f'- id: {cid}', '  type: marriage', '  value: "private"',
                      '  status: accepted', '  restricted: true']
        lines.append('```')
        path.write_text('\n'.join(lines) + '\n', encoding='utf-8')
        self.conn.execute(
            'INSERT INTO sources(id, title, source_type, date_edtf, restricted, status, path) '
            'VALUES (?,?,?,?,?,?,?)',
            (sid, title, source_type, date, restricted, 'active', rel))

    def claim(self, cid, sid, ctype, date, persons, *, status='accepted', roles=None):
        lo = (date + '-01-01')[:10] if date else None
        self.conn.execute(
            'INSERT INTO claims(id, source_id, type, value, status, date_edtf, date_min, '
            'date_max) VALUES (?,?,?,?,?,?,?,?)',
            (cid, sid, ctype, f'{ctype} record', status, date, lo, lo))
        for pos, pid in enumerate(persons):
            self.conn.execute(
                'INSERT INTO claim_persons(claim_id, person_id, position, role) '
                'VALUES (?,?,?,?)', (cid, pid, pos, (roles or {}).get(pid)))

    def marriage(self, cid, sid, a, b, *, status='accepted'):
        """A marriage claim naming both spouses, and the two spouse edges
        `fha index` derives from it."""
        self.claim(cid, sid, 'marriage', '1866', [a, b], status=status,
                   roles={a: 'spouse', b: 'spouse'})
        for x, y in ((a, b), (b, a)):
            self.conn.execute(
                'INSERT INTO relationships(person_id, rel, other_id, claim_id) VALUES (?,?,?,?)',
                (x, 'spouse', y, cid))

    def birth(self, cid, sid, pid, year):
        self.claim(cid, sid, 'birth', year, [pid])

    def place(self, lid, name, *, within=None, alt=()):
        self.conn.execute('INSERT INTO places(id, name, hierarchy, within) VALUES (?,?,?,?)',
                          (lid, name, name, within))
        for a in alt:
            self.conn.execute('INSERT INTO place_names(place_id, alt_name) VALUES (?,?)', (lid, a))

    def build(self, *, linked=False, out=None, dry_run=False, today='2026-06-15', workbench=False):
        self.conn.commit()
        future = time.time() + 5
        os.utime(self.root / '.cache' / 'index.sqlite', (future, future))
        write_path_manifest(index_manifest_path(self.root), record_path_manifest(self.root))
        with unittest.mock.patch.object(site, '_today', return_value=today):
            return site.run_site(self.root, out or self.out, linked=linked, dry_run=dry_run, workbench=workbench)

    def data_text(self, out=None) -> str:
        """Both list files a visitor can download: the names, places and
        events, then the records."""
        folder = (out or self.out) / 'data'
        text = (folder / 'search-data.js').read_text(encoding='utf-8')
        records = folder / 'sources-data.js'
        if records.is_file():
            text += records.read_text(encoding='utf-8')
        return text

    def data(self, out=None) -> dict:
        """The search box's lists as one object, the way the browser
        joins the two files (`FhaSearch.collect`)."""
        folder = (out or self.out) / 'data'
        data = _js_data((folder / 'search-data.js').read_text(encoding='utf-8'))
        records = _js_data((folder / 'sources-data.js').read_text(encoding='utf-8'), 'FHA_SOURCES')
        data['sources'] = records['sources']
        return data

    def person_entry(self, name, out=None):
        for p in self.data(out)['people']:
            if p['name'] == name:
                return p
        return None

    def seed_couple(self):
        """Thomas Hartley and Margaret Cole, married on an accepted record,
        with birth and death years."""
        self.person(MARGARET, 'Margaret Cole')
        self.person(THOMAS, 'Thomas Edward Hartley', sex='M')
        self.source('s-aaaaaaaaaa', 'Breton County marriages')
        self.marriage('c-aaaaaaaaaa', 's-aaaaaaaaaa', MARGARET, THOMAS)
        self.source('s-bbbbbbbbbb', 'Margaret Cole birth register')
        self.birth('c-bbbbbbbbbb', 's-bbbbbbbbbb', MARGARET, '1845')
        self.claim('c-cccccccccc', 's-bbbbbbbbbb', 'death', '1921', [MARGARET])


class FoldTests(unittest.TestCase):
    """One spelling rule, used to build the search file and to read a query:
    accents fold the way filenames already do, a few old-record spellings
    meet (w/v, y/i, sz/sh, cz/ch, sch/sh, tsch/ch, ph/f), doubled letters
    count once."""

    def test_fold_rules(self):
        cases = {
            'Kowalski': ['kovalski'], 'Kowalsky': ['kovalski'], 'Kovalski': ['kovalski'],
            'Szymański': ['shimanski'], 'Wiśniewska': ['visnievska'], 'Müller': ['muler'],
            'Schmitt': ['shmit'], 'Łódź': ['lodz'], 'Philipp Tscherny': ['filip', 'cherni'],
            'Czech': ['chech'], "O'Brien-Hartley": ['o', 'brien', 'hartlei'],
            '1880 census, Elm Creek': ['1880', 'census', 'elm', 'crek'], '': [],
        }
        for text, tokens in cases.items():
            with self.subTest(text):
                self.assertEqual(site._search_fold(text), tokens)

    @unittest.skipUnless(shutil.which('node'), 'node is not installed')
    def test_js_fold_matches_python_fold(self):
        names = ['Kowalski', 'Kowalsky', 'Szymański', 'Wiśniewska', 'Müller', 'Schmitt',
                 'Łódź', 'Philipp Tscherny', 'Þórður Ægisson', 'Straße', 'İstanbul',
                 'Đorđe Øster', "O'Brien-Hartley", 'O’Brien', 'D´Arcy “Tom” Hartley',
                 'Ann  Price', 'Sinéad Ní Bhriain',
                 'Иван Петров', 'Zoë Ŧest', '1880 census, Elm Creek', '']
        table = site._search_fold_table()
        script = (
            'const s = require(process.argv[1]);'
            'const input = JSON.parse(require("fs").readFileSync(0, "utf8"));'
            'process.stdout.write(JSON.stringify(input.names.map('
            'n => s.fold(n, input.table))));')
        r = subprocess.run(['node', '-e', script, str(SEARCH_JS)],
                           input=json.dumps({'names': names, 'table': table}),
                           capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), [site._search_fold(n) for n in names])

    @unittest.skipUnless(shutil.which('node'), 'node is not installed')
    def test_search_script_parses(self):
        r = subprocess.run(['node', '--check', str(SEARCH_JS)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)


class SwitchTests(_Base):
    def seed(self):
        self.seed_couple()
        self.place(ELM_CREEK, 'Elm Creek')

    def html_pages(self):
        return sorted(p for p in self.out.rglob('*.html'))

    def test_search_is_on_by_default_and_off_when_asked(self):
        self.seed()
        self.build()
        self.assertTrue((self.out / 'search.html').is_file())
        self.assertTrue((self.out / 'data' / 'search-data.js').is_file())
        for page in self.html_pages():
            rel = page.relative_to(self.out)
            prefix = '..' if len(rel.parts) > 1 else '.'
            if rel.as_posix() == '404.html':
                prefix = '/.'   # shown at any depth, so written from the host's root
            with self.subTest(str(rel)):
                self.assertIn(f'action="{prefix}/search.html"', page.read_text(encoding='utf-8'))

        self.config('site:\n  search: false\n')
        self.build()
        self.assertFalse((self.out / 'search.html').exists(),
                         'turning search off must remove the old page')
        self.assertFalse((self.out / 'data' / 'search-data.js').exists())
        for page in self.html_pages():
            with self.subTest(str(page.relative_to(self.out))):
                self.assertNotIn('site-search', page.read_text(encoding='utf-8'))

    def test_an_unreadable_value_leaves_search_off_with_a_warning(self):
        self.seed()
        self.config('site:\n  search: maybe\n')
        result = self.build()
        self.assertFalse((self.out / 'search.html').exists())
        self.assertTrue(any('site.search' in m for m in result['messages']), result['messages'])

    def test_page_counts_match_with_and_without_search(self):
        self.seed()
        for cfg in ('', 'site:\n  search: false\n'):
            with self.subTest(cfg or 'default'):
                self.config(cfg)
                preview = self.build(dry_run=True)['pages']
                real = self.build()['pages']
                self.assertEqual(preview, real)
                self.assertEqual(real, len(list(self.out.rglob('*.html'))))

    def test_search_page_loads_its_data_and_script_from_the_site(self):
        self.seed()
        self.build()
        page = (self.out / 'search.html').read_text(encoding='utf-8')
        self.assertIn('<script src="data/search-data.js"></script>', page)
        self.assertIn('<script src="data/sources-data.js"></script>', page)
        self.assertIn('<script src="./vendor/fha-search.js" defer></script>', page)
        self.assertEqual(page.count('vendor/fha-search.js'), 1, 'loaded once, by base.html')
        self.assertTrue((self.out / 'vendor' / 'fha-search.js').is_file())
        self.assertNotIn('http', page, 'search works offline: nothing is fetched')


class PrivacyTests(_Base):
    """The shared search file holds nothing a shared page does not show."""

    def seed_everyone(self):
        self.seed_couple()
        self.person(LIVE, WITHHELD[LIVE][0], living='true', sex='M')
        self.person(UNK, WITHHELD[UNK][0], living='unknown')
        self.person(SECRET, WITHHELD[SECRET][0], sex='M', extra='restricted: true\n')
        self.person(QUIET, WITHHELD[QUIET][0], extra='restricted: by-request\n')
        for n, pid in enumerate((LIVE, UNK, SECRET, QUIET)):
            sid = f's-{"kmnpq"[n] * 10}'
            self.source(sid, f'Register volume {"ABCD"[n]}')
            self.birth(f'c-{"kmnpq"[n] * 10}', sid, pid, WITHHELD[pid][1])
        # Edith, deceased, married the living man: his surname must not find her.
        self.person(EDITH, 'Edith Brown')
        self.source('s-rrrrrrrrrr', 'Brown marriage')
        self.marriage('c-rrrrrrrrrr', 's-rrrrrrrrrr', EDITH, LIVE)
        # A record about the unknown-status person and a deceased one: kept
        # for his fact without its wording, and never naming her as a person.
        self.source('s-ssssssssss', 'Unwin family letter')
        self.claim('c-ssssssssss', 's-ssssssssss', 'residence', '1960', [UNK, THOMAS])
        # A private record and a by-request record, each about Thomas.
        self.source('s-tttttttttt', 'Sealed adoption file', restricted=1)
        self.claim('c-tttttttttt', 's-tttttttttt', 'residence', '1870', [THOMAS])
        self.source('s-vvvvvvvvvv', 'Pension bundle', extra='restricted: by-request')
        self.claim('c-vvvvvvvvvv', 's-vvvvvvvvvv', 'residence', '1880', [THOMAS])
        self.source('s-wwwwwwwwww', 'Genetic match list', source_type='dna')
        self.claim('c-wwwwwwwwww', 's-wwwwwwwwww', 'residence', '1890', [THOMAS])

    def test_no_withheld_person_record_or_count_is_in_the_shared_file(self):
        self.seed_everyone()
        self.build()
        # The letter naming Ursula is kept for Thomas's fact, so it is listed
        # under its title as written (SPEC 21: a name is not a tie); every
        # other trace of her is checked with that one entry set aside.
        letter = [e for e in self.data()['sources'] if e['href'] == 'sources/s-ssssssssss.html']
        self.assertEqual([e['title'] for e in letter], ['Unwin family letter'])
        data = self.data()
        data['sources'] = [e for e in data['sources'] if e not in letter]
        text = json.dumps(data, ensure_ascii=False)
        folded = ' '.join(t for p in self.data()['people'] for t in p['t'].split())
        for pid, (name, year) in WITHHELD.items():
            with self.subTest(name):
                self.assertNotIn(pid, text)
                self.assertNotIn(year, text)
                for word in name.split():
                    self.assertNotIn(word, text)
                    self.assertNotIn(word.lower(), text.lower())
                    for tok in site._search_fold(word):
                        self.assertNotIn(tok, folded)
        for title in ('Sealed adoption file', 'Pension bundle',
                      'Genetic match list', 'Register volume'):
            self.assertNotIn(title, text)
        names = sorted(p['name'] for p in self.data()['people'])
        self.assertEqual(names, ['Edith Brown', 'Margaret Cole', 'Thomas Edward Hartley'])
        self.assertEqual(self.person_entry('Edith Brown').get('m', []), [])
        # No count of anyone left out, anywhere in the data or on the page.
        data = self.data()
        self.assertLessEqual(set(data), {'v', 'fold', 'people', 'places', 'sources', 'faces'})
        for p in data['people']:
            self.assertLessEqual(set(p), {'name', 'years', 'href', 't', 'm', 'born', 'line', 'full',
                                          'yx', 'f', 'x', 's'})
        for s in data['sources']:
            # `n` counts the claims the record's own page shows, never one it
            # holds back, and `x` those of them marked as differing; `dt` is
            # the date its page shows, `th` its page's own scan made small and
            # `g` its record tag. None carries what a claim says.
            self.assertLessEqual(set(s), {'title', 'href', 't', 'year', 'type', 'd', 'p', 'l',
                                          'r', 'n', 'x', 'dt', 'th', 'g'})
            self.assertLessEqual(s.get('x', 0), s.get('n', 0))
            page = (self.out / s['href']).read_text(encoding='utf-8')
            self.assertEqual(s.get('n', 0), len(re.findall(r'<td class="claim-mark', page)))
        page = (self.out / 'search.html').read_text(encoding='utf-8')
        # ("Show 50 more" is the list's own button, not a count of anyone.)
        self.assertNotRegex(page, r'(?<!Show )\b[0-9]+ (more|other|hidden|living)\b')

    def test_a_restricted_name_variant_is_not_a_search_token(self):
        self.person(MARGARET, 'Margaret Cole', extra=(
            'name_variants:\n  - value: Peggy Smith\n    restricted: true\n'
            '  - Maggie Cole\n'
            'name_at_birth:\n  value: Margaret Doyle\n  restricted: true\n'
            'married_name: Margaret Hartley\n'))
        self.build()
        entry = self.person_entry('Margaret Cole')
        tokens = entry['t'].split()
        self.assertIn('magie', tokens)
        self.assertIn('hartlei', tokens)
        for private in ('pegi', 'smith', 'doile'):
            self.assertNotIn(private, tokens)
        text = self.data_text()
        for word in ('Peggy', 'Smith', 'Doyle'):
            self.assertNotIn(word, text)

    def test_a_merged_record_that_says_living_keeps_the_survivor_out(self):
        self.seed_couple()
        self.person('p-kkkkkkkkkk', 'Margaret Coles', living='true')
        self.conn.execute("UPDATE persons SET status = 'merged', merged_into = ? WHERE id = ?",
                          (MARGARET, 'p-kkkkkkkkkk'))
        self.build()
        self.assertIsNone(self.person_entry('Margaret Cole'))
        self.assertNotIn('Margaret', self.data_text())


class MarriedNameTests(_Base):
    def test_married_surname_from_an_accepted_marriage_finds_her(self):
        self.seed_couple()
        self.build()
        entry = self.person_entry('Margaret Cole')
        self.assertEqual(entry['m'], [{'t': 'hartlei', 'label': 'married Thomas Edward Hartley'}])
        self.assertEqual(entry['years'], '1845-1921')
        self.assertEqual(entry['href'], f'persons/{MARGARET}.html')
        # And the other way: his entry carries her surname.
        self.assertEqual(self.person_entry('Thomas Edward Hartley')['m'],
                         [{'t': 'cole', 'label': 'married Margaret Cole'}])

    def test_no_married_surname_through_a_living_spouse(self):
        self.person(EDITH, 'Edith Brown')
        self.person(LIVE, 'Walter Livesey', living='true', sex='M')
        self.source('s-aaaaaaaaaa', 'Brown marriage')
        self.marriage('c-aaaaaaaaaa', 's-aaaaaaaaaa', EDITH, LIVE)
        self.build()
        self.assertEqual(self.person_entry('Edith Brown').get('m', []), [])
        self.assertNotIn('Livesey', self.data_text())

    def test_no_married_surname_from_a_restricted_marriage_claim(self):
        self.person(MARGARET, 'Margaret Cole')
        self.person(THOMAS, 'Thomas Edward Hartley', sex='M')
        self.source('s-aaaaaaaaaa', 'Breton County marriages', restricted_claims=('c-aaaaaaaaaa',))
        self.marriage('c-aaaaaaaaaa', 's-aaaaaaaaaa', MARGARET, THOMAS)
        self.build()
        self.assertEqual(self.person_entry('Margaret Cole').get('m', []), [])

    def test_no_married_surname_from_a_private_marriage_record(self):
        self.person(MARGARET, 'Margaret Cole')
        self.person(THOMAS, 'Thomas Edward Hartley', sex='M')
        self.source('s-aaaaaaaaaa', 'Breton County marriages', extra='restricted: by-request')
        self.marriage('c-aaaaaaaaaa', 's-aaaaaaaaaa', MARGARET, THOMAS)
        self.build()
        self.assertEqual(self.person_entry('Margaret Cole').get('m', []), [])

    def test_no_married_surname_from_an_unaccepted_marriage_in_a_shared_build(self):
        self.person(MARGARET, 'Margaret Cole')
        self.person(THOMAS, 'Thomas Edward Hartley', sex='M')
        self.source('s-aaaaaaaaaa', 'Breton County marriages')
        self.marriage('c-aaaaaaaaaa', 's-aaaaaaaaaa', MARGARET, THOMAS, status='suggested')
        self.build()
        self.assertEqual(self.person_entry('Margaret Cole').get('m', []), [])

    def test_a_shared_surname_adds_no_married_token(self):
        self.person(MARGARET, 'Margaret Hartley')
        self.person(THOMAS, 'Thomas Edward Hartley', sex='M')
        self.source('s-aaaaaaaaaa', 'Breton County marriages')
        self.marriage('c-aaaaaaaaaa', 's-aaaaaaaaaa', MARGARET, THOMAS)
        self.build()
        self.assertEqual(self.person_entry('Margaret Hartley').get('m', []), [])


class ContentTests(_Base):
    def test_places_and_records_are_listed_with_their_other_names(self):
        self.seed_couple()
        self.place(KANSAS, 'Kansas')
        self.place(ELM_CREEK, 'Elm Creek', within=KANSAS, alt=('Ulmenbach',))
        # Nothing is recorded at Elm Creek, so without `restricted: false` it
        # would read as a private address and have no page (SPEC §15).
        self.conn.execute("UPDATE places SET restricted = 'false' WHERE id = ?", (ELM_CREEK,))
        self.source('s-cccccccccc', '1880 census, Elm Creek', date='1880-06')
        self.source('s-dddddddddd', 'Family notes, circa 1940', date='1940~')
        self.build()
        data = self.data()
        elm = next(p for p in data['places'] if p['name'] == 'Elm Creek')
        self.assertEqual(elm['href'], f'places/{ELM_CREEK}.html')
        self.assertEqual(elm['within'], 'Kansas')
        self.assertEqual(elm['t'], 'elm crek ulmenbach')
        census = next(s for s in data['sources'] if s['title'] == '1880 census, Elm Creek')
        self.assertEqual(census['year'], '1880')
        self.assertEqual(census['href'], 'sources/s-cccccccccc.html')
        notes = next(s for s in data['sources'] if s['title'] == 'Family notes, circa 1940')
        self.assertEqual(notes['year'], '1940', 'the year as the record writes it')
        self.assertEqual(data['fold']['pairs'][0], ['tsch', 'ch'])

    def test_a_stub_has_an_entry_on_the_shared_site(self):
        # A stub has a page, so search finds them; a living stub stays out
        # (tests/test_site_stub_pages.py).
        self.seed_couple()
        self.person(STUB, 'Ann Price', tier='stub')
        self.build()
        self.assertEqual(self.person_entry('Ann Price')['href'], f'persons/{STUB}.html')

    def test_data_is_sorted_and_byte_identical(self):
        self.seed_couple()
        self.person(JOSEFA, 'Józefa Kowalska')
        self.person(EDITH, 'Edith Brown')
        self.build()
        other = self.root / 'site2'
        self.build(out=other)
        for rel in ('data/search-data.js', 'search.html'):
            with self.subTest(rel):
                self.assertEqual((self.out / rel).read_bytes(), (other / rel).read_bytes())
        names = [p['name'] for p in self.data()['people']]
        self.assertEqual(names, sorted(names, key=str.lower))
        self.assertNotIn(b'\r\n', (self.out / 'data' / 'search-data.js').read_bytes())
        self.assertIn('Józefa', self.data_text(), 'names keep their own spelling')

    def test_data_cannot_close_its_script(self):
        self.source('s-cccccccccc', '</script><b>bold</b> ')
        self.build()
        text = self.data_text()
        self.assertNotIn('</script', text.lower())
        self.assertNotIn('<b>', text)
        self.assertNotIn(' ', text)
        titles = [s['title'] for s in self.data()['sources']]
        self.assertIn('</script><b>bold</b> ', titles)

    def test_linked_build_lists_everyone_and_drops_the_living_note(self):
        self.seed_couple()
        self.person(LIVE, 'Walter Livesey', living='true', sex='M')
        self.build()
        self.assertIn('Living relatives are not listed',
                      (self.out / 'search.html').read_text(encoding='utf-8'))
        self.build(linked=True)
        self.assertIsNotNone(self.person_entry('Walter Livesey'))
        self.assertNotIn('Living relatives are not listed',
                         (self.out / 'search.html').read_text(encoding='utf-8'))


class OccupationTests(_Base):
    """"Bookkeeper" finds Thomas Hartley when his page says it, and the file
    says nothing of the work of anyone it should be careful of."""

    LIVING = 'p-1111111111'
    PRIVATE = 'p-2222222222'

    def job(self, cid, pid, value, *, date='1880', sid='s-dddddddddd'):
        self.claim(cid, sid, 'occupation', date, [pid])
        self.conn.execute('UPDATE claims SET value = ? WHERE id = ?', (value, cid))

    def jobs(self, *, linked=False):
        out = self.root / ('linked' if linked else 'shared')
        self.build(linked=linked, out=out)
        return {p['name']: [o['label'] for o in p['o']] for p in self.data(out)['people'] if 'o' in p}

    def seed(self):
        self.seed_couple()
        self.source('s-dddddddddd', '1880 census', date='1880', restricted_claims=('c-0000000009',))
        self.person(self.LIVING, 'Ruth Hartley', living='true')
        self.person(self.PRIVATE, 'Ada Hartley', extra='restricted: true\n')
        self.job('c-0000000001', THOMAS, 'Thomas Hartley - occupation: bookkeeper, Plains Junction Railroad')
        self.job('c-0000000002', self.LIVING, 'teacher')
        self.source('s-eeeeeeeeee', 'City directory', date='1880')
        self.job('c-0000000003', self.PRIVATE, 'seamstress', sid='s-eeeeeeeeee')
        self.job('c-0000000009', THOMAS, 'private work')
        # A job written on a claim that also names her living grandson.
        self.claim('c-0000000005', 's-dddddddddd', 'occupation', '1890', [MARGARET, self.LIVING],
                   roles={self.LIVING: 'employer'})
        self.job('c-0000000004', THOMAS, 'farmhand', date=None)
        # The living woman who told it is in the claim's `roles:` alone, so
        # the page keeps the claim and leaves its words out.
        self.job('c-0000000006', THOMAS, 'kept the store, Ruth says')
        self.conn.execute("INSERT INTO claim_role_people(claim_id, person_id, role) "
                          "VALUES ('c-0000000006', ?, 'informant')", (self.LIVING,))
        # And one that also names a private person.
        self.claim('c-0000000007', 's-eeeeeeeeee', 'occupation', '1885', [THOMAS, self.PRIVATE],
                   roles={self.PRIVATE: 'employer'})

    def test_the_words_are_the_pages_and_nobody_living_or_restricted_gives_any(self):
        self.seed()
        # "farmhand" has no date: his page gives it under Records alone.
        want = {'Thomas Edward Hartley': ['Bookkeeper, Plains Junction Railroad', 'farmhand']}
        self.assertEqual(self.jobs(), want)
        self.assertEqual(self.jobs(linked=True), want)
        page = (self.root / 'shared' / 'persons' / f'{THOMAS}.html').read_text(encoding='utf-8')
        self.assertIn('ookkeeper, Plains Junction Railroad', page)
        self.assertIn('farmhand', page)

    def test_an_occupation_the_owner_left_off_the_page_is_not_searched(self):
        self.seed()
        path = next((self.root / 'people').glob(f'*{THOMAS}.md'))
        path.write_text(path.read_text(encoding='utf-8').replace(
            'living: false\n', 'living: false\nsite:\n  hide: [timeline, records]\n'), encoding='utf-8')
        self.assertEqual(self.jobs(), {})
        page = (self.root / 'shared' / 'persons' / f'{THOMAS}.html').read_text(encoding='utf-8')
        self.assertNotIn('ookkeeper', page)

    WALTER = 'p-3333333333'      # living, and in a photograph with Thomas

    def seed_photograph(self):
        """A photograph that names a living man, so it has no page on the
        family site and no row on Thomas's: two jobs of his are read off it,
        one with a date and one without."""
        self.seed()
        self.person(self.WALTER, 'Walter Livesey', living='true', sex='M')
        self.source('s-ffffffffff', 'The shop front', source_type='photo')
        self.conn.execute('INSERT INTO source_people(source_id, person_id) VALUES (?,?)',
                          ('s-ffffffffff', self.WALTER))
        self.job('c-0000000010', THOMAS, 'Kept the ferry with Walter Livesey', date=None, sid='s-ffffffffff')
        self.job('c-0000000011', THOMAS, 'grocer, Walter Livesey his clerk', date='1885', sid='s-ffffffffff')

    def test_a_record_with_no_page_gives_the_search_file_no_words_of_its_own(self):
        self.seed_photograph()
        jobs = self.jobs()
        page = (self.root / 'shared' / 'persons' / f'{THOMAS}.html').read_text(encoding='utf-8')
        self.assertFalse((self.root / 'shared' / 'sources' / 's-ffffffffff.html').exists())
        for words in ('ferry', 'Livesey'):
            with self.subTest(words):
                self.assertNotIn(words, page)
                self.assertNotIn(words.lower(), self.data_text(self.root / 'shared').lower())
        # The dated one makes a line on his timeline, "Worked as a grocer",
        # and that is all the search box may know of it.
        self.assertIn('Worked as a grocer', page)
        self.assertEqual(jobs, {'Thomas Edward Hartley': [
            'Bookkeeper, Plains Junction Railroad', 'grocer', 'farmhand']})

    def test_every_word_of_a_job_the_box_can_find_is_on_the_persons_page(self):
        self.seed_photograph()
        self.person(STUB, 'Ann Price', tier='stub')
        self.job('c-0000000012', STUB, 'milliner to the gentry of Elm Creek', date=None)
        written = {path: path.read_text(encoding='utf-8') for pid in (THOMAS, STUB)
                   for path in (self.root / 'people').glob(f'*{pid}.md')}
        found = set()
        for hide in ('', 'records', 'timeline', 'records, timeline'):
            for roles in (False, True):
                extra = ('page_sections: [roles]\n' if roles else '') + (
                    f'site:\n  hide: [{hide}]\n' if hide else '')
                for path, text in written.items():
                    path.write_text(text.replace('living: false\n', f'living: false\n{extra}'), encoding='utf-8')
                for linked in (False, True):
                    self.jobs(linked=linked)
                    out = self.root / ('linked' if linked else 'shared')
                    for entry in self.data(out)['people']:
                        page = (out / entry['href']).read_text(encoding='utf-8').split('<main', 1)[1]
                        shown = set(site._search_tokens(html.unescape(re.sub(r'<[^>]+>', ' ', page))).split())
                        for job in entry.get('o', ()):
                            found.add(job['label'])
                            with self.subTest(job['label'], hide=hide, roles=roles, linked=linked):
                                self.assertLessEqual(set(job['t'].split()), shown)
        self.assertLessEqual({'Bookkeeper, Plains Junction Railroad', 'grocer', 'farmhand',
                              'milliner to the gentry of Elm Creek'}, found)

    @unittest.skipUnless(shutil.which('node'), 'node is not installed')
    def test_typing_the_work_finds_the_person_and_says_why(self):
        self.seed()
        self.build()
        got = QueryTests.query(self, 'bookkeeper')
        self.assertEqual([(p['name'], p['married']) for p in got['people']],
                         [('Thomas Edward Hartley', 'Bookkeeper, Plains Junction Railroad')])
        self.assertNotIn('o', got['people'][0])

    @unittest.skipUnless(shutil.which('node'), 'node is not installed')
    def test_a_nickname_and_the_work_together_find_him_as_a_close_match(self):
        self.seed()
        self.build()
        r = subprocess.run(['node', '-e', 'const s = require(process.argv[1]);'
                            'const data = JSON.parse(require("fs").readFileSync(0, "utf8"));'
                            'const found = s.search(data, "Tom bookkeeper");'
                            'process.stdout.write(JSON.stringify([found.people, '
                            's.closeMatches(data, "Tom bookkeeper", found).people]));', str(SEARCH_JS)],
                           input=json.dumps(self.data()), capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(r.returncode, 0, r.stderr)
        exact, close = json.loads(r.stdout)
        self.assertEqual(exact, [])
        self.assertEqual([(p['name'], p['married']) for p in close],
                         [('Thomas Edward Hartley', 'Bookkeeper, Plains Junction Railroad')])


@unittest.skipUnless(shutil.which('node'), 'node is not installed')
class QueryTests(_Base):
    """The query side, run in node over a real build's search file."""

    def query(self, q):
        script = (
            'const s = require(process.argv[1]);'
            'const input = JSON.parse(require("fs").readFileSync(0, "utf8"));'
            'process.stdout.write(JSON.stringify(s.search(input.data, input.q)));')
        r = subprocess.run(['node', '-e', script, str(SEARCH_JS)],
                           input=json.dumps({'data': self.data(), 'q': q}),
                           capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def seed(self):
        self.seed_couple()
        self.person(JOSEFA, 'Józefa Kowalski')
        self.place(ELM_CREEK, 'Elm Creek')
        self.source('s-cccccccccc', '1880 census, Elm Creek', date='1880-06')

    def test_a_spelling_difference_still_finds_her(self):
        self.seed()
        self.build()
        people = self.query('kowalsky')['people']
        self.assertEqual([p['name'] for p in people], ['Józefa Kowalski'])
        self.assertEqual([p['name'] for p in self.query('Jozefa')['people']], ['Józefa Kowalski'])

    def test_a_married_surname_finds_her_after_his_own_entry(self):
        self.seed()
        self.build()
        people = self.query('hartley')['people']
        self.assertEqual([p['name'] for p in people], ['Thomas Edward Hartley', 'Margaret Cole'])
        self.assertEqual(people[1]['married'], 'married Thomas Edward Hartley')
        self.assertIsNone(people[0].get('married'))

    def test_every_word_must_match_and_groups_are_separate(self):
        self.seed()
        self.build()
        self.assertEqual([p['name'] for p in self.query('margaret hart')['people']],
                         ['Margaret Cole'])
        self.assertEqual(self.query('margaret kansas')['people'], [])
        found = self.query('elm')
        self.assertEqual([p['name'] for p in found['places']], ['Elm Creek'])
        self.assertEqual([s['title'] for s in found['sources']], ['1880 census, Elm Creek'])

    def test_one_letter_finds_nothing(self):
        self.seed()
        self.build()
        found = self.query('m')
        self.assertEqual((found['people'], found['places'], found['sources']), ([], [], []))

    def test_a_name_typed_partway_through_a_folded_spelling_still_finds_him(self):
        # The box searches as she types. "Step" is on its way to "Stephen",
        # whose shipped word is "stefen": stopping after the p must not say
        # "Nothing matches". Same for tsch (Deutsch) and ph (Raphael).
        self.person(MARGARET, 'Stephen Cole', sex='M')
        self.person(THOMAS, 'Hans Deutsch', sex='M')
        self.person(JOSEFA, 'Raphael Hartley', sex='M')
        self.build()
        for typed, name in (('Step', 'Stephen Cole'), ('Deut', 'Hans Deutsch'),
                            ('Deuts', 'Hans Deutsch'), ('Deutsc', 'Hans Deutsch'),
                            ('Rap', 'Raphael Hartley'), ('step cole', 'Stephen Cole')):
            with self.subTest(typed):
                self.assertEqual([p['name'] for p in self.query(typed)['people']], [name])
        # Completing the pair adds only names that carry it: "Cos" is not Cole.
        self.assertEqual(self.query('Cos')['people'], [])

    def test_a_name_joined_or_split_at_an_apostrophe_finds_her(self):
        self.person(MARGARET, "Mary O'Brien")
        self.build()
        # The list shows the name with a book's apostrophe; a phone types that one.
        for typed in ('OBrien', "O'Brien", 'O’Brien', 'O Brien', 'brien', 'mary obr'):
            with self.subTest(typed):
                self.assertEqual([p['name'] for p in self.query(typed)['people']],
                                 ['Mary O’Brien'])

    def test_a_two_letter_name_that_folds_to_one_letter_is_found(self):
        self.person(MARGARET, 'Soon Yi')
        self.person(THOMAS, 'Ivan Cole', sex='M')
        self.build()
        self.person(JOSEFA, 'Lena Lowe')
        self.build()
        # Only the one-letter word, not every name starting with i or l.
        self.assertEqual([p['name'] for p in self.query('Yi')['people']], ['Soon Yi'])
        self.assertEqual(self.query('Ll')['people'], [])

    def test_a_name_found_as_typed_ranks_above_one_found_by_finishing_a_spelling(self):
        # "Mart" also tries "martsch" (folded "march"), but Enter must open
        # Martin, whose name starts with the letters she typed.
        self.person(MARGARET, 'Anna Marchetti')
        self.person(THOMAS, 'John Martin', sex='M')
        self.person(JOSEFA, 'Ida Hoffman')
        self.person(EDITH, 'Paul Hopkins', sex='M')
        self.build()
        self.assertEqual([p['name'] for p in self.query('Mart')['people']],
                         ['John Martin', 'Anna Marchetti'])
        self.assertEqual([p['name'] for p in self.query('Hop')['people']][0], 'Paul Hopkins')

    def test_a_copy_missing_its_name_list_points_to_the_home_page(self):
        # A cousin given the site without data/search-data.js must be told
        # where everyone is listed and how the copy gets fixed, not only
        # that something is missing.
        self.seed()
        self.build()
        page = (self.out / 'search.html').read_text(encoding='utf-8')
        m = re.search(r'<p id="search-missing"[^>]*hidden[^>]*>(.*?)</p>', page, re.S)
        self.assertIsNotNone(m, 'search.html has no hidden missing-list message')
        self.assertIn('href="people.html"', m.group(1))
        self.assertIn('copy the whole site folder again', m.group(1))
        # The page shows it when the list did not load.
        script = (
            'const nodes = {"search-missing": {hidden: true}};'
            'let ready = null;'
            'const root = {getAttribute: n => n === "data-index" ? "search" : null,'
            ' querySelector: () => null};'
            'global.window = {location: {search: "?q=cole", hash: ""}};'
            'global.document = {getElementById: id => nodes[id] || null,'
            ' querySelectorAll: () => [root],'
            ' readyState: "loading", addEventListener: (ev, fn) => { ready = fn; }};'
            'require(process.argv[1]); require(process.argv[2]); ready();'
            'process.stdout.write(JSON.stringify(nodes["search-missing"].hidden));')
        r = subprocess.run(['node', '-e', script, str(INDEX_JS), str(RESULTS_JS)],
                           capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), False)

    def test_a_whole_word_ranks_above_a_prefix(self):
        self.person(MARGARET, 'Ann Coleman')
        self.person(THOMAS, 'John Cole', sex='M')
        self.build()
        self.assertEqual([p['name'] for p in self.query('cole')['people']],
                         ['John Cole', 'Ann Coleman'])


@unittest.skipUnless(CHROME, 'Chrome is not installed')
class ResultRowLookTests(_Base):
    """The list of results as it is drawn, measured in a real browser."""

    def test_the_kind_stands_on_the_line_of_the_words_after_it(self):
        sys.path.insert(0, str(ROOT / 'tests'))
        from _cdp import Cdp
        self.seed_couple()
        self.build()
        cdp = Cdp(CHROME, 1050, 900, shared=True)
        self.addCleanup(cdp.close)
        cdp.open((self.out / 'search.html').as_uri() + '#q=margaret')
        cdp.wait_for("!!document.querySelector('.search-rows .kind-line')", 20, 'the results')
        rows = json.loads(cdp.value("""JSON.stringify((function () {
            function foot(node) { var r = document.createRange(); r.selectNodeContents(node);
              return r.getClientRects()[0].bottom; }
            return Array.prototype.filter.call(document.querySelectorAll('.search-rows .kind-line'), function (k) {
              return k.nextSibling; }).map(function (k) {
                return [k.textContent, foot(k.querySelector('span').firstChild) - foot(k.nextSibling)]; }); }()))"""))
        self.assertTrue(rows)
        for kind, off in rows:
            self.assertAlmostEqual(off, 0, delta=0.5, msg=kind)


if __name__ == '__main__':
    unittest.main()
