"""
test_site_every_box.py: every box on the site that finds by typing finds a
name whichever way its marks and accents are typed.

What a relative sees: the pages print Mary O’Brien with the curly mark, her
keyboard types O'Brien with the straight one, and her phone may type either.
Both find Mary in every box: the search box, every list's search field, the
boxes that pick a person or a place, the map's and the charts'. So does the
name with no mark at all, and Suwalki finds Suwałki.

One small archive holds enough of everything (sixteen people, places,
newspaper pieces, events, photos, a tag, an album, all of them O'Brien's) for
every list to draw its box. The test finds the boxes in the pages the build
wrote, so a new list is tested the day it is added; and a page template that
holds a box no page here shows fails the last test, so it cannot be forgotten.

The reading itself is one small script, vendor/fha-fold.js, and the sorting
done by the build takes the same steps (`_index_plain`), or a list would jump
as its script arrived.

Run: py -3.14 -m pytest tests/test_site_every_box.py
"""

import contextlib
import io
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import index as index_mod   # noqa: E402
import site_sections   # noqa: E402
import test_site_galleries as galleries   # noqa: E402  (its photo catalog)
import test_site_indexes as idx   # noqa: E402  (where Chrome is)
from _cdp import PAGE_READY, Cdp   # noqa: E402
from _lib import ACCENT_FOLD, load_fha_yaml   # noqa: E402

site = idx.site
TEMPLATES = ROOT / 'tools' / 'templates'
VENDOR = TEMPLATES / 'vendor'
FOLD_JS = VENDOR / 'fha-fold.js'
HAS_NODE = shutil.which('node') is not None

GIVEN = ['Mary', 'Thomas', 'Margaret', 'Edith', 'Caleb', 'Ethel', 'Frances', 'Calvin',
         'George', 'Alice', 'Walter', 'Clara', 'Henry', 'Ruth', 'Samuel', 'Agnes']
# The three ways one name is typed. The records are typed with the straight
# mark, and the site prints the curly one.
TYPED = {"the keyboard's mark": "O'Brien", 'the curly mark': 'O’Brien', 'no mark': 'OBrien'}


def _pid(i: int) -> str:
    return f'p-{i:02d}aaaaaaaa'


def _lid(i: int) -> str:
    return f'l-{i:02d}aaaaaaaa'


def _sid(i: int) -> str:
    return f's-{i:02d}aaaaaaaa'


MARY = _pid(0)


def _claim(cid: str, ctype: str, persons: str, date: str = '', place: str = '', extra: str = '') -> str:
    return (f'- id: {cid}\n  type: {ctype}\n  value: "{ctype} of an O\'Brien"\n  persons: [{persons}]\n'
            + (f'  date: "{date}"\n' if date else '') + (f'  place: {place}\n' if place else '') + extra +
            '  status: accepted\n  reviewed: 2026-01-01\n  information: primary\n  evidence: direct\n')


def make_archive(root: Path, more=None) -> None:
    """Sixteen O'Briens, sixteen places, eighteen newspaper pieces that all
    name Mary (their titles do not hold the name, so a list of records finds
    them only by the people they name), fourteen events and three photos, so
    that every list on the site is long enough to have its box. `more(root)`
    writes what another test file needs beside them."""
    for folder in ('people', 'places', 'events', 'sources/newspaper'):
        (root / folder).mkdir(parents=True)
    (root / 'fha.yaml').write_text(
        'roots:\n  documents: documents\n  photos: photos\n'
        f'root_person: {MARY}\n'
        "site:\n  albums: [\"O'Brien album\"]\n", encoding='utf-8')
    for i, given in enumerate(GIVEN):
        (root / 'people' / f'o_brien__{given.lower()}_{_pid(i)}.md').write_text(
            f"---\nid: {_pid(i)}\naliases: [{_pid(i)}]\nname: {given} O'Brien\nliving: false\n"
            f"tier: curated\ntags: [O'Brien farmer]\n---\n\n# {given} O'Brien\n", encoding='utf-8')
    (root / 'places' / 'places.yaml').write_text(''.join(
        f"- id: {_lid(i)}\n  name: O'Brien Farm {i + 1}\n  kind: farm\n"
        f"  hierarchy: O'Brien Farm {i + 1}, Breton County, Kansas, USA\n"
        f'  coords: [{39 + i / 10:.1f}, {-95 - i / 10:.1f}]\n' for i in range(16)), encoding='utf-8')
    for i in range(18):
        who = _pid(i % 16)
        claims = _claim(f'c-{i:02d}aaaaaaaa', 'residence', MARY, str(1880 + i), _lid(i % 16))
        claims += _claim(f'c-{i:02d}bbbbbbbb', 'residence', who, str(1900 + i), _lid((i + 1) % 16))
        if i < 16:
            claims += _claim(f'c-{i:02d}dddddddd', 'birth', who, str(1840 + i))
        if i == 0:
            claims += _claim('c-00cccccccc', 'relationship', f'{_pid(1)}, {MARY}', extra=(
                f'  roles: {{child: [{_pid(1)}], parent: [{MARY}]}}\n'))
        people = ''.join(f'\n  - "[[{p}]]"' for p in dict.fromkeys((MARY, who)))
        (root / 'sources' / 'newspaper' / f'notice-{i}_{_sid(i)}.md').write_text(
            f"---\nid: {_sid(i)}\naliases: [{_sid(i)}]\ntitle: Harvest notice {i + 1}\n"
            f'source_type: newspaper\nsource_date: {1880 + i}\nnewspaper: Fairview Champion\n'
            f'citation: "Harvest notice, Fairview Champion, {1880 + i}"\npeople:{people}\n---\n\n'
            f'## Claims\n```yaml\n{claims}```\n', encoding='utf-8')
    for i in range(14):
        eid = f'e-{i:02d}aaaaaaaa'
        (root / 'events' / f'gathering_{eid}.md').write_text(
            f"---\nid: {eid}\naliases: [{eid}]\ntitle: O'Brien gathering {i + 1}\nkind: reunion\n"
            f'date: {1901 + i}\nsubjects:\n  - "[[{MARY}]]"\npeople:\n  - "[[{MARY}]]"\n'
            f'sources:\n  - "[[{_sid(i)}]]"\ncreated: 2026-11-29\n---\n\n## Story\n\n## Notes\n',
            encoding='utf-8')
    if more:
        more(root)
    index_mod.build_index(root, load_fha_yaml(root))
    marks = [galleries.MARK, "ALBUM: O'Brien album", f'RELATED: {_lid(0)}', f'RELATED: {_lid(1)}']
    photos = [(f'photos/porch{i}.jpg', f'g-porch{i}', 1, None, marks, [MARY, _pid(i + 1)], str(1901 + i))
              for i in range(3)]
    with mock.patch.object(galleries, '_photos', lambda big: photos):
        galleries._build_catalog(root, 0)


# Every box on the page that finds by typing: each has a key that says which.
KEY_JS = ("function keyOf(n) { return n.id || (n.dataset.picker && 'picker-' + n.dataset.picker)"
          " || (n.dataset.relatePick && 'relate-' + n.dataset.relatePick) || 'a box with no name'; }")
# The box is awake: its list has drawn, or its suggestions are tied to it.
AWAKE_JS = ("(function (n) { var root = n.closest('[data-index]');"
            " return n.hasAttribute('data-index-q') ? !!root && root.hasAttribute('data-drawn')"
            " : n.hasAttribute('aria-controls'); })")
TYPE_JS = ("(function (n, words) { n.focus(); n.dispatchEvent(new FocusEvent('focus')); n.value = words;"
           " n.dispatchEvent(new Event('input', { bubbles: true })); return true; })")
# What the box found: the rows of its list, or its suggestions (never the
# line at their foot that opens the search page).
FOUND_JS = ("(function (n) { var root = n.closest('[data-index]'); var rows = n.hasAttribute('data-index-q')"
            " ? root.querySelectorAll('[data-index-list] > li:not(.index-group), .wall-days li:not([hidden])')"
            " : document.getElementById(n.getAttribute('aria-controls'))"
            ".querySelectorAll('[role=option]:not(.combo-extra)');"
            " return Array.prototype.map.call(rows, function (r) { return r.textContent.replace(/\\s+/g, ' ').trim(); }); })")


def boxes(page: str) -> list[str]:
    """The key (`KEY_JS`) of every box that finds by typing in a page's HTML."""
    out = []
    for tag in re.findall(r'<input\b[^>]*type="search"[^>]*>', page):
        got = {k: v for k, v in re.findall(r'\b([\w-]+)="([^"]*)"', tag)}
        out.append(got.get('id') or (got.get('data-picker') and f'picker-{got["data-picker"]}')
                   or (got.get('data-relate-pick') and f'relate-{got["data-relate-pick"]}')
                   or 'a box with no name')
    return out


def templates_with_a_box() -> dict[str, list[str]]:
    """Each page template that draws a box, by itself or through a part it
    takes in: {template: the page types it makes}. `_parts.html` and
    `_index.html` only define the box, and every page takes in `base.html`,
    whose box is tested once."""
    texts = {p.name: p.read_text(encoding='utf-8') for p in TEMPLATES.glob('*.html')}
    makes = re.compile(r'type="search"|parts\.filter_bar\(|parts\.picker\(')
    out: dict[str, list[str]] = {}
    for name, text in texts.items():
        if name in ('_parts.html', '_index.html', 'base.html') or not makes.search(text):
            continue
        pages = [name] if not name.startswith('_') else [
            other for other, words in texts.items() if not other.startswith('_') and f'"{name}"' in words]
        out[name] = [site_sections.page_type(p) for p in pages]
    return out


class _Built(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        root = Path(cls._tmp.name)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            make_archive(root, cls.calendar)
            cls.out = root / '.cache' / 'site'
            result = site.run_site(root, cls.out)
        assert result['status'] == 'ok', result['messages']
        cls.boxes = cls.boxes_of(cls.out)

    @staticmethod
    def calendar(root: Path) -> None:
        """The family calendar, with a wedding on each of sixteen days of June."""
        config = root / 'fha.yaml'
        config.write_text(config.read_text(encoding='utf-8') + '  calendar: true\n', encoding='utf-8')
        weddings = ''.join(_claim(f'c-{i:02d}eeeeeeee', 'marriage', MARY, f'1890-06-{i + 1:02d}') for i in range(16))
        notice = next((root / 'sources' / 'newspaper').glob('notice-17_*'))
        text = notice.read_text(encoding='utf-8')
        at = text.rindex('```')
        notice.write_text(text[:at] + weddings + text[at:], encoding='utf-8')

    @staticmethod
    def boxes_of(out: Path) -> dict[tuple[str, str], str]:
        # One page of each type for each box it draws: {(page type, box): page}.
        found: dict[tuple[str, str], str] = {}
        for path in sorted(out.rglob('*.html')):
            if path.name == '404.html':   # its scripts load only from a host's root
                continue
            page = path.read_text(encoding='utf-8')
            kind = re.search(r'<body[^>]*class="page page-([\w-]+)', page)
            for key in boxes(page):
                found.setdefault((kind.group(1) if kind else '', key), path.relative_to(out).as_posix())
        return found


class EveryBoxIsVisitedTests(_Built):
    def test_every_page_that_can_have_a_box_has_one_here(self):
        # A template that draws a box, with no page here that shows it: give
        # `make_archive` enough of whatever it lists.
        drawn = {kind for kind, key in self.boxes if key != 'site-q'}
        for name, kinds in templates_with_a_box().items():
            with self.subTest(template=name):
                self.assertTrue(kinds, f'{name} draws a box but no page takes it in')
                self.assertTrue(set(kinds) & drawn, f'{name}: no page built here shows its box')

    def test_every_box_has_a_name_of_its_own(self):
        self.assertNotIn('a box with no name', {key for _kind, key in self.boxes})


class CommittedExampleTests(unittest.TestCase):
    def test_every_committed_page_with_a_list_loads_the_shared_reading(self):
        # The scripts of the workbench's example pages are copied over by hand
        # and the pages stay as they are, so a script the others have come to
        # need is a line to add to them. Without it their lists find nothing.
        missing = []
        for page in sorted((ROOT / 'example-archive' / 'generated').rglob('*.html')):
            text = page.read_text(encoding='utf-8')
            if re.search(r'vendor/fha-(index|map|search)\.js"', text) and 'vendor/fha-fold.js"' not in text:
                missing.append(page.relative_to(ROOT).as_posix())
        self.assertEqual(missing, [])


@unittest.skipUnless(HAS_NODE, 'node is not installed')
class FoldTests(unittest.TestCase):
    """vendor/fha-fold.js: the one way every box reads what is typed."""

    def node(self, script: str, given: object) -> object:
        r = subprocess.run(
            ['node', '-e', 'const F = require(process.argv[1]);'
             ' const input = JSON.parse(require("fs").readFileSync(0, "utf8"));' + script, str(FOLD_JS)],
            input=json.dumps(given), capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_every_mark_every_accent_and_either_case_read_the_same(self):
        same = ["O'Brien", 'O’Brien', 'O‘Brien', 'OBrien', 'o`brien', 'O´BRIEN', '"O\'Brien"', '“O’Brien”']
        got = self.node('console.log(JSON.stringify(input.map((t) => F.fold(t))));', same)
        self.assertEqual(set(got), {'obrien'})
        words = {'Suwałki': 'suwalki', 'Żółć': 'zolc', 'Þórður': 'thordur', 'Straße': 'strasse',
                 'Иван': 'иван', 'ΟΔΟΣ': 'οδος', '': '', 'Thomas Hartley': 'thomas hartley'}
        got = self.node('console.log(JSON.stringify(input.map((t) => F.fold(t))));', list(words))
        self.assertEqual(dict(zip(words, got)), words)

    def test_a_word_finds_the_name_from_its_start_or_from_after_its_mark(self):
        for query in ("O'Brien", 'O’Brien', 'obrien', 'brien', 'mary obr', 'O Brien', ''):
            with self.subTest(query):
                self.assertTrue(self.node('console.log(F.starts("Mary O’Brien", input));', query))
        for query in ('rien', 'mary cole', 'OBrienne'):
            with self.subTest(query):
                self.assertFalse(self.node('console.log(F.starts("Mary O’Brien", input));', query))
        self.assertTrue(self.node('console.log(F.starts("Edith Hartley-Cole", input));', 'cole'))
        self.assertTrue(self.node('console.log(F.starts("Иван Петров", input));', 'петр'))

    def test_the_letters_and_marks_are_the_builds_own(self):
        got = self.node('console.log(JSON.stringify([F.LETTERS, F.MARKS]));', None)
        self.assertEqual(got, [{chr(k): v for k, v in ACCENT_FOLD.items()}, site._FOLD_MARKS])

    def test_a_list_sorted_by_the_build_does_not_jump_in_the_browser(self):
        names = ["O'Brien", 'Oakes', 'O’Malley', 'Obermann', 'Łódź', 'Lodge', 'Ægir', 'Aegis', 'Straße',
                 '“Tom” Hartley', 'Zoë', 'zoe', 'Nguyễn', 'हिन्दी', 'İstanbul', 'ŉ', '']
        got = self.node('console.log(JSON.stringify(input.map((t) => F.fold(t))));', names)
        self.assertEqual(got, [site._index_plain(n) for n in names])


@unittest.skipUnless(idx.CHROME, 'Chrome is not installed')
class EveryBoxTests(_Built):
    def test_either_mark_finds_the_name_in_every_box(self):
        pages: dict[str, list[str]] = {'index.html': ['site-q']}   # the box every page has, once
        for (_kind, key), rel in self.boxes.items():
            if key != 'site-q':
                pages.setdefault(rel, []).append(key)
        c = Cdp(idx.CHROME, 1280, 900, shared=True)
        try:
            for rel, keys in pages.items():
                # calendar.html alone goes on to today's month.
                c.open((self.out / rel).as_uri() + ('#all' if rel == 'calendar.html' else ''))
                c.wait_for(f'(function (w, d) {{ return {PAGE_READY}; }})(window, document)', 30, f'{rel} to be ready')
                c.value(KEY_JS + ' window.boxNamed = function (key) { return Array.prototype.filter.call('
                        "document.querySelectorAll('input[type=search]'), function (n) { return keyOf(n) === key; })[0]; }; true")
                for key in keys:
                    with self.subTest(page=rel, box=key):
                        self.finds_all_three_ways(c, f'boxNamed({json.dumps(key)})')
        finally:
            c.close()

    def finds_all_three_ways(self, c, box: str) -> None:
        c.wait_for(f'{AWAKE_JS}({box})', 20, 'the box to wake')
        found = {}
        for way, words in TYPED.items():
            # Words nothing holds, first: what is read next is this search's own.
            c.value(f'{TYPE_JS}({box}, "zzyzx")')
            c.wait_for(f'{FOUND_JS}({box}).length === 0', 10, 'the box to find nothing')
            c.value(f'{TYPE_JS}({box}, {json.dumps(words)})')
            try:
                c.wait_for(f'{FOUND_JS}({box}).length > 0', 3, 'something found')
            except AssertionError:
                pass
            found[way] = c.value(f'{FOUND_JS}({box})')
        for way, rows in found.items():
            self.assertTrue(rows, f'{TYPED[way]} ({way}) finds nothing')
        self.assertEqual(len({tuple(rows) for rows in found.values()}), 1,
                         {way: len(rows) for way, rows in found.items()})


# The two kinds of box in the workbench, and a server that answers when told to.
WORKBENCH_BOXES = """<!DOCTYPE html><meta charset="utf-8">
<form class="wb-search"><input name="wbq"><div class="wb-search-results" hidden><ul class="wb-lookup-results"></ul></div></form>
<div class="wb-lookup"><input class="wb-lookup-q" data-wb-kind="person"><ul class="wb-lookup-results"></ul></div>
<script>
var asked = {};
window.fetch = function (url) {
  return new Promise(function (answer, fail) {
    asked[new URL(url, 'http://localhost').searchParams.get('q')] = { fail: fail, answer: function (name) {
      answer({ json: function () { return { results: [{ id: 'p-typ0000001', type: 'person', label: name }] }; } });
    } };
  });
};
</script>
<script src="SCRIPT"></script>
"""


@unittest.skipUnless(idx.CHROME, 'Chrome is not installed')
class WorkbenchBoxTests(unittest.TestCase):
    def test_a_late_answer_does_not_replace_the_list(self):
        # The workbench asks as he types, and "o" can take longer than "obrien".
        c = Cdp(idx.CHROME, 800, 600, shared=True)
        self.addCleanup(c.close)
        with tempfile.TemporaryDirectory() as tmp:
            page = Path(tmp) / 'boxes.html'
            page.write_text(WORKBENCH_BOXES.replace(
                'SCRIPT', (TEMPLATES / 'workbench' / 'workbench.js').as_uri()), encoding='utf-8')
            c.open(page.as_uri())
            for box, found in (('.wb-search input', '.wb-search li'), ('.wb-lookup-q', '.wb-lookup-q + ul li')):
                for late in ("answer('Olive Cole')", 'fail()'):
                    with self.subTest(box=box, late=late):
                        c.value('asked = {}; true')
                        for words in ('o', 'obrien'):
                            c.value(f'{TYPE_JS}(document.querySelector({json.dumps(box)}), {json.dumps(words)})')
                            c.wait_for(f'!!asked[{json.dumps(words)}]', 10, 'the question to be asked')
                        first = f'document.querySelector({json.dumps(found)}).textContent'
                        c.value("asked.obrien.answer('Mary O’Brien')")
                        c.wait_for(f"{first}.includes('Mary O’Brien')", 10, 'the answer')
                        c.value(f'asked.o.{late}')
                        c.frames()
                        self.assertIn('Mary O’Brien', c.value(first))


if __name__ == '__main__':
    unittest.main()
