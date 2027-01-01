"""
Names for the parts of every page (#746, 5a): what the owner gains is that
`custom.css`, and any tool that helps change a page, can say "the life map on
a person's page" or "the Records section of a source" and have it still work
after the next update.

The rules these tests hold:
- every `<section>` a page writes is `<section id="NAME" class="section
  section-NAME ...">` with NAME registered for that kind of page
  (`tools/site_sections.py`), on the family site and on the preview alike;
- every page is `<body class="page page-TYPE">`, and a page that is one
  record's carries that record's ID as the body's id, which no inner anchor
  of the page reuses;
- a template cannot open a section the registry does not name;
- every registered name is in TOOLING 12's table, and the table names
  nothing the registry does not.
"""

from __future__ import annotations

import json
import re
import sys
import unittest
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import site_sections  # noqa: E402
from site_sections import SECTIONS  # noqa: E402
from test_site_both import _BothCase  # noqa: E402


class _Page(HTMLParser):
    """The body's id and classes, and every id and every section of a page."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.body: dict | None = None
        self.ids: list[str] = []
        self.links: list[str] = []
        self.sections: list[dict] = []
        self.classes: set[str] = set()
        self._open: list[dict] = []        # the sections and asides now open

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == 'body':
            self.body = a
        if a.get('id'):
            self.ids.append(a['id'])
        if tag == 'a' and a.get('href'):
            self.links.append(a['href'])
        self.classes.update(a.get('class', '').split())
        if tag in ('section', 'aside'):
            named = tag == 'section' or 'section' in a.get('class', '').split()
            a = dict(a, _tag=tag, _heading=None, _named=named)
            self._open.append(a)
            if named:
                self.sections.append(a)
        elif re.fullmatch(r'h[1-6]', tag) and 'section-heading' in a.get('class', '').split():
            owner = next((o for o in reversed(self._open) if o['_named']), None)
            if owner is not None and owner['_heading'] is None:
                owner['_heading'] = a.get('id')

    def handle_endtag(self, tag):
        if tag in ('section', 'aside') and self._open:
            self._open.pop()


def parse(path: Path) -> _Page:
    page = _Page()
    page.feed(path.read_text(encoding='utf-8'))
    return page


def page_type_of(page: _Page) -> str:
    return next(c[len('page-'):] for c in page.body['class'].split() if c.startswith('page-'))


class _Both(_BothCase):
    photos = True

    def setUp(self) -> None:
        super().setUp()
        self.both()


class SectionNameTests(_Both):

    def pages(self):
        for out in (self.shared_out, self.linked_out):
            for path in sorted(out.rglob('*.html')):
                yield out, path

    def test_every_page_says_what_it_is_on_its_body(self):
        seen = set()
        for out, path in self.pages():
            page = parse(path)
            rel = path.relative_to(out).as_posix()
            self.assertIsNotNone(page.body, rel)
            classes = page.body['class'].split()
            self.assertEqual(classes[0], 'page', rel)
            kinds = [c for c in classes if c.startswith('page-')]
            self.assertEqual(len(kinds), 1, f'{rel}: {classes}')
            seen.add(kinds[0])
        # The kinds the example archive writes, each at least once.
        for kind in ('page-person', 'page-source', 'page-place', 'page-event', 'page-photo',
                     'page-family', 'page-home', 'page-story', 'page-charts'):
            self.assertIn(kind, seen)

    def test_a_record_page_carries_its_record_id_and_no_inner_anchor_reuses_it(self):
        records = 0
        for out, path in self.pages():
            page = parse(path)
            rel = path.relative_to(out).as_posix()
            kind = page_type_of(page)
            if kind in ('person', 'source', 'place', 'event', 'photo', 'family'):
                records += 1
                self.assertEqual(page.body.get('id'), path.stem, rel)
                self.assertEqual(page.ids.count(path.stem), 1,
                                 f'{rel}: an anchor on the page reuses the body\'s id')
            else:
                self.assertNotIn('id', page.body, rel)
        self.assertGreater(records, 20)

    def test_every_section_is_named_for_its_page(self):
        counted = 0
        for out, path in self.pages():
            page = parse(path)
            rel = path.relative_to(out).as_posix()
            kind = page_type_of(page)
            names = SECTIONS.get(kind, {})
            for sec in page.sections:
                counted += 1
                classes = sec.get('class', '').split()
                sid = sec.get('id', '')
                self.assertIn('section', classes, f'{rel}: <section id="{sid}"> has no name')
                self.assertTrue(sid, f'{rel}: a section with no id')
                name = next((c[len('section-'):] for c in classes
                             if c.startswith('section-')), None)
                self.assertIsNotNone(name, f'{rel}: <section id="{sid}"> has no section- class')
                self.assertIn(name, names, f'{rel}: "{name}" is not a {kind} section')
                self.assertTrue(sid == name or sid.startswith(name + '-'), f'{rel}: {sid} vs {name}')
        self.assertGreater(counted, 200)

    def test_a_section_with_a_heading_is_labelled_by_it(self):
        """A screen reader's list of regions names each part by its heading."""
        labelled = 0
        for out, path in self.pages():
            page = parse(path)
            for sec in page.sections:
                heading = sec['_heading']
                if heading is None and 'aria-labelledby' not in sec:
                    continue
                labelled += 1
                self.assertEqual(sec.get('aria-labelledby'), heading,
                                 f'{path.name}: #{sec["id"]} is not labelled by its heading')
                self.assertIn(heading, page.ids, f'{path.name}: #{sec["id"]}')
        self.assertGreater(labelled, 300)

    def test_a_story_panel_and_a_places_elsewhere_box_are_asides(self):
        story = next((self.shared_out / 'stories').glob('*.html'))
        self.assertRegex(story.read_text(encoding='utf-8'), r'<aside id="in-this-story" class="section ')
        place = next(p for p in (self.shared_out / 'places').glob('*.html')
                     if 'id="elsewhere"' in p.read_text(encoding='utf-8'))
        self.assertRegex(place.read_text(encoding='utf-8'), r'<aside id="elsewhere" class="section ')

    def test_the_two_partners_of_a_family_page_have_neutral_names(self):
        for path in (self.shared_out / 'families').glob('*.html'):
            ids = [s['id'] for s in parse(path).sections]
            self.assertEqual([i for i in ids if i.startswith('partner')], ['partner-1', 'partner-2'], path.name)

    def test_every_class_the_pages_had_before_the_names_is_still_there(self):
        """Only additions: a rule written for the old markup keeps matching.
        The tokens are from the example archive's pages before this change
        (tests/fixtures/site_classes_before_section_names.json), by folder,
        less the Files list's, which only the workbench draws, and three parts
        the home page no longer has: its own search box, its time bar, and
        the two columns the map and the chart buttons stood in."""
        before = json.loads((ROOT / 'tests' / 'fixtures'
                             / 'site_classes_before_section_names.json').read_text(encoding='utf-8'))
        now: dict[str, set[str]] = {}
        for out, path in self.pages():
            rel = path.relative_to(out).as_posix()
            now.setdefault(rel.split('/')[0] if '/' in rel else rel, set()).update(parse(path).classes)
        for group, tokens in before.items():
            self.assertIn(group, now)
            self.assertEqual(sorted(set(tokens) - now[group]), [], f'{group}: class names that went missing')

    def test_section_ids_are_unique_on_a_page(self):
        for out, path in self.pages():
            page = parse(path)
            ids = [s['id'] for s in page.sections]
            self.assertEqual(len(ids), len(set(ids)), f'{path.name}: {ids}')
            for sid in ids:
                self.assertEqual(page.ids.count(sid), 1,
                                 f'{path.name}: another element also has id "{sid}"')

    def test_every_link_to_a_part_of_a_page_still_finds_it(self):
        """A menu, a cross-page link or a bookmark to `page.html#part` lands
        on something: naming the sections lost no anchor."""
        from urllib.parse import unquote, urldefrag, urlsplit
        cache: dict[Path, set[str]] = {}
        checked = 0
        for out, path in self.pages():
            for href in parse(path).links:
                if '#' not in href or href.startswith(('http:', 'https:', 'mailto:')):
                    continue
                base, frag = urldefrag(href)
                frag = unquote(frag)
                if not frag or '=' in frag or urlsplit(base).scheme:
                    continue    # a chart or list choice the page's script reads
                target = path if not base else (path.parent / unquote(base)).resolve()
                if target.suffix != '.html' or not target.is_file():
                    continue
                if target not in cache:
                    cache[target] = set(parse(target).ids)
                checked += 1
                self.assertIn(frag, cache[target], f'{path.name} links to {href}')
        self.assertGreater(checked, 100)

    def test_the_family_site_and_the_preview_name_a_page_the_same(self):
        both = 0
        for path in sorted(self.shared_out.rglob('*.html')):
            other = self.linked_out / path.relative_to(self.shared_out)
            if not other.is_file():
                continue
            both += 1
            a, b = parse(path), parse(other)
            self.assertEqual((a.body.get('id'), a.body['class']), (b.body.get('id'), b.body['class']),
                             path.name)
            kind = page_type_of(a)
            for page in (a, b):
                for sec in page.sections:
                    name = next(c[len('section-'):] for c in sec['class'].split()
                                if c.startswith('section-'))
                    self.assertIn(name, SECTIONS[kind])
        self.assertGreater(both, 30)


class WithoutJinjaTests(unittest.TestCase):
    """A machine without Jinja2 still gets `fha site`'s and `fha serve`'s own
    "install Jinja2" message, not a traceback from loading the names."""

    def test_site_and_serve_load_without_jinja2(self):
        import subprocess
        code = ("import sys; sys.modules['jinja2'] = None; sys.modules['markupsafe'] = None; "
                f"sys.path.insert(0, {str(ROOT / 'tools')!r}); "
                "import site_sections, site, serve; print('ok')")
        run = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True,
                             encoding='utf-8')
        self.assertEqual(run.returncode, 0, run.stderr[-2000:])
        self.assertIn('ok', run.stdout)


class RegistryTests(unittest.TestCase):

    def test_a_name_the_registry_does_not_have_is_refused(self):
        with self.assertRaises(site_sections.UnregisteredSection):
            site_sections.section_markup('person', 'no-such-part')
        with self.assertRaises(site_sections.UnregisteredSection):
            site_sections.section_markup('no-such-page', 'records')

    def test_the_tag_carries_id_class_legacy_class_and_attributes(self):
        tag = site_sections.section_markup('person', 'family', 'family-tree', {'data-x': True, 'data-y': 'a"b', 'data-z': None})
        self.assertEqual(tag, '<section id="family" class="section section-family family-tree" data-x data-y="a&quot;b">')
        tag = site_sections.section_markup('event', 'more', 'event-more', n=2)
        self.assertEqual(tag, '<section id="more-2" class="section section-more event-more">')

    def test_page_types(self):
        self.assertEqual(site_sections.page_type('person.html'), 'person')
        self.assertEqual(site_sections.page_type('index.html'), 'home')
        self.assertEqual(site_sections.page_type('404.html'), 'not-found')
        self.assertEqual(site_sections.body_id('person.html', Path('persons/p-abc.html')), 'p-abc')
        self.assertIsNone(site_sections.body_id('people.html', Path('people.html')))

    def test_every_section_a_template_opens_is_registered(self):
        # Catches a section only the workbench shows, which no site build here draws.
        templates = ROOT / 'tools' / 'templates'
        opened = 0
        for path in sorted(templates.glob('*.html')):
            text = path.read_text(encoding='utf-8')
            for m in re.finditer(r"section_open\('([a-z-]+)'(.*?)\)\s*\}\}", text):
                opened += 1
                name, rest = m.group(1), m.group(2)
                page = re.search(r"page='([a-z-]+)'", rest)
                if page is None and path.name.startswith('_'):
                    # A shared part says its page when it is called (`page=page`).
                    self.assertTrue(any(name in names for names in SECTIONS.values()), name)
                    continue
                kind = page.group(1) if page else site_sections.page_type(path.name)
                self.assertIn(name, SECTIONS.get(kind, {}), f'{path.name}: {name} on a {kind} page')
        self.assertGreater(opened, 80)

    def test_no_template_writes_a_section_tag_by_hand(self):
        for path in sorted((ROOT / 'tools' / 'templates').glob('*.html')):
            if path.name in ('gallery.html', 'view.html', 'review.html', 'inbox.html'):
                continue   # not pages of the site: the photo gallery tool's and the workbench's own
            text = path.read_text(encoding='utf-8')
            self.assertNotRegex(text, r'<section[\s>]', path.name)


class TheTableInToolingTests(unittest.TestCase):

    def table(self) -> set[tuple[str, str]]:
        text = (ROOT / 'TOOLING.md').read_text(encoding='utf-8')
        start = text.index('### Section names')
        end = text.find('\n#', start + 10)
        rows = set()
        for line in text[start:end].splitlines():
            cells = [c.strip().strip('`') for c in line.strip().strip('|').split('|')]
            if line.startswith('|') and len(cells) >= 2 and cells[0] in SECTIONS:
                rows.add((cells[0], cells[1]))
        return rows

    def test_every_registered_name_is_in_the_table_and_nothing_else_is(self):
        want = {(kind, name) for kind, names in SECTIONS.items() for name in names}
        got = self.table()
        self.assertEqual(sorted(want - got), [], 'in site_sections.py but not in TOOLING 12')
        self.assertEqual(sorted(got - want), [], 'in TOOLING 12 but not in site_sections.py')

    def test_the_customizing_page_names_the_body_and_a_section(self):
        text = (ROOT / 'docs' / 'CUSTOMIZING_SITE.md').read_text(encoding='utf-8')
        for word in ('page-person', 'section-life-map', 'section-heading'):
            self.assertIn(word, text)


if __name__ == '__main__':
    unittest.main()
