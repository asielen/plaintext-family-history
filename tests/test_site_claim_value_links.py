"""
test_site_claim_value_links.py: a link inside a claim's value on the family
site (#668).

What a relative sees: the Hartley family Bible says Thomas Hartley was a
clerk for [[p-…|Margaret Cole]], a hired hand for [[p-…|Ida Wren]] (who is
living), was named in [[s-…|the Cole letter]] and moved to
[[l-…|Fairview]]. Before the fix every one of those lines printed
`clerk for [[[record]|Margaret Cole]]`: the site scrubbed the internal id
out of the value before it rendered the link, so the link never formed.

Now each link reads as a link where the record has a page (Margaret's
page, the letter's page, Fairview's page), and on the shared site a living
person named only in the value reads "Living Person", as in a biography.
No page prints `[[`, `[record]` or an internal id in its words. The owner's
linked preview and the workbench link Ida by name.

Surfaces: the person page timeline, key facts and roles panel, the source page's claims
table, the event page's records, the place page's timeline and the graves
list.

The archive is real files on disk, indexed with `fha index` and built with
`fha site`.
"""

from __future__ import annotations

import importlib.util
import re
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import index as index_mod  # noqa: E402
from _lib import load_fha_yaml  # noqa: E402

_spec = importlib.util.spec_from_file_location('fha_site_claim_value_links', ROOT / 'tools' / 'site.py')
site_mod = importlib.util.module_from_spec(_spec)
sys.modules['fha_site_claim_value_links'] = site_mod
_spec.loader.exec_module(site_mod)

THOMAS, MARGARET, IDA = 'p-aaaaaaaaaa', 'p-bbbbbbbbbb', 'p-cccccccccc'
WALT = 'p-dddddddddd'
BIBLE, LETTER = 's-aaaaaaaaaa', 's-bbbbbbbbbb'
FUNERAL = 'e-aaaaaaaaaa'
FAIRVIEW = 'l-aaaaaaaaaa'
# An internal id in a page's words (an href may carry one; words may not).
ID_WORDS = re.compile(r'\b[pscleh]-[0-9a-hjkmnp-tv-z]{10}\b', re.I)


def _person(root: Path, pid: str, name: str, sex: str, living: str, extra: str = '') -> None:
    first, last = name.lower().split()[0], name.lower().split()[-1]
    (root / 'people' / f'{last}__{first}_{pid}.md').write_text(
        f'---\nid: {pid}\nname: {name}\nsex: {sex}\nliving: {living}\ntier: curated\n{extra}---\n\n'
        f'# {name}\n', encoding='utf-8')


def _claim(cid: str, ctype: str, value: str, roles: str, persons: list[str],
           date: str = '', place: str = '') -> str:
    return (f'- id: {cid}\n  type: {ctype}\n  value: "{value}"\n'
            f'  persons: [{", ".join(persons)}]\n  roles: {roles}\n'
            + (f'  date: {date}\n' if date else '')
            + (f'  place: "[[{place}]]"\n' if place else '')
            + '  status: accepted\n  reviewed: 2026-01-01\n'
            '  information: primary\n  evidence: direct\n')


def build_archive(root: Path) -> None:
    (root / 'fha.yaml').write_text(
        f'roots:\n  documents: documents\nroot_person: {THOMAS}\n', encoding='utf-8')
    for folder in ('people', 'places', 'events', 'sources/vital-record', 'sources/letter'):
        (root / folder).mkdir(parents=True)
    (root / 'places' / 'places.yaml').write_text(
        f'- id: {FAIRVIEW}\n  name: Fairview\n  coords: [39.5631, -95.1216]\n'
        '  hierarchy: Fairview, Breton County, Kansas, USA\n', encoding='utf-8')
    # The roles panel is turned on per person (SPEC §9 `page_sections:`).
    _person(root, THOMAS, 'Thomas Hartley', 'M', 'false', 'page_sections: roles\n')
    _person(root, MARGARET, 'Margaret Cole', 'F', 'false')
    _person(root, IDA, 'Ida Wren', 'F', 'true')
    _person(root, WALT, 'Walt Hartley', 'M', 'false')
    me = f'{{subject: [{THOMAS}]}}'
    claims = (
        _claim('c-aaaaaaaaaa', 'birth', '', f'{{child: [{THOMAS}]}}', [THOMAS], '1840')
        + _claim('c-bbbbbbbbbb', 'occupation', f'clerk for [[{MARGARET}|Margaret Cole]]',
                 me, [THOMAS], '1870', FAIRVIEW)
        + _claim('c-cccccccccc', 'occupation', f'hired hand for [[{IDA}|Ida Wren]]',
                 me, [THOMAS], '1875', FAIRVIEW)
        + _claim('c-dddddddddd', 'residence', f'named in [[{LETTER}|the Cole letter]]',
                 me, [THOMAS], '1880', FAIRVIEW)
        + _claim('c-eeeeeeeeee', 'residence', f'moved to [[{FAIRVIEW}|Fairview]]',
                 me, [THOMAS], '1885', FAIRVIEW)
        # No date: the key facts and the graves list print the record's words.
        + _claim('c-ffffffffff', 'death', f'at the house of [[{MARGARET}|Margaret Cole]]',
                 f'{{deceased: [{THOMAS}]}}', [THOMAS])
        + _claim('c-gggggggggg', 'burial', f'beside [[{IDA}|Ida Wren]]',
                 f'{{deceased: [{THOMAS}]}}', [THOMAS], '', FAIRVIEW)
        + _claim('c-hhhhhhhhhh', 'event', f'service read by [[{IDA}|Ida Wren]]',
                 me, [THOMAS], '1901-05-09', FAIRVIEW)
        + _claim('c-jjjjjjjjjj', 'death', '', f'{{deceased: [{MARGARET}]}}', [MARGARET], '1921')
        # A link in bold is still a link: the bold does not hide a living name.
        + _claim('c-mmmmmmmmmm', 'occupation', f'apprentice to **[[{IDA}|Ida Wren]]**',
                 me, [THOMAS], '1886')
        # Text that looks like the build's own link markers prints as written.
        + _claim('c-nnnnnnnnnn', 'occupation',
                 f'mark 5 then [[{MARGARET}|Margaret Cole]]', me, [THOMAS], '1887')
        # Legacy `[P-…]` tokens in words the key facts and graves list print
        # as plain text.
        + _claim('c-pppppppppp', 'death', f'at the house of [{MARGARET.upper()}]',
                 f'{{deceased: [{WALT}]}}', [WALT])
        + _claim('c-qqqqqqqqqq', 'burial', f'beside [{IDA.upper()}]',
                 f'{{deceased: [{WALT}]}}', [WALT], '', FAIRVIEW))
    (root / 'sources' / 'vital-record' / f'hartley-family-bible_{BIBLE}.md').write_text(
        f'---\nid: {BIBLE}\naliases: [{BIBLE}]\ntitle: Hartley family Bible\n'
        f'source_type: vital-record\ndate: 1901\npeople:\n  - "[[{THOMAS}]]"\n'
        f'  - "[[{MARGARET}]]"\n---\n\n# Hartley family Bible\n\n'
        f'## Claims\n```yaml\n{claims}```\n', encoding='utf-8')
    (root / 'sources' / 'letter' / f'cole-letter_{LETTER}.md').write_text(
        f'---\nid: {LETTER}\naliases: [{LETTER}]\ntitle: Letter from Margaret Cole\n'
        f'source_type: letter\ndate: 1880\npeople:\n  - "[[{MARGARET}]]"\n---\n\n'
        '# Letter from Margaret Cole\n\n## Claims\n```yaml\n'
        + _claim('c-kkkkkkkkkk', 'residence', 'lived in Fairview',
                 f'{{subject: [{MARGARET}]}}', [MARGARET], '1880', FAIRVIEW)
        + '```\n', encoding='utf-8')
    (root / 'events' / f'funeral_{FUNERAL}.md').write_text(
        f'---\nid: {FUNERAL}\naliases:\n  - {FUNERAL}\ntitle: Funeral of Thomas Hartley\n'
        f'kind: funeral\ndate: 1901-05-09\nplace: "[[{FAIRVIEW}]]"\n'
        f'subjects:\n  - "[[{THOMAS}]]"\npeople:\n  - "[[{THOMAS}]]"\n'
        f'sources:\n  - "[[{BIBLE}]]"\nclaims:\n  - "[[c-hhhhhhhhhh]]"\n'
        'created: 2026-11-29\n---\n\n> Purpose block.\n\n'
        '## Story\nThe family gathered.\n', encoding='utf-8')


def build_site(root: Path, out: Path, **kw) -> dict[str, str]:
    index_mod.build_index(root, load_fha_yaml(root))
    with unittest.mock.patch.object(site_mod, '_today', return_value='2026-06-15'):
        site_mod.run_site(root, out, **kw)
    return {p.relative_to(out).as_posix(): p.read_text(encoding='utf-8')
            for p in out.rglob('*') if p.is_file() and p.suffix in ('.html', '.js', '.json')}


def words(html_text: str) -> str:
    """A page's visible words: no tags, no scripts."""
    body = re.sub(r'<script\b.*?</script>', ' ', html_text, flags=re.S)
    return re.sub(r'<[^>]*>', ' ', body)


def link(target_dir: str, rid: str, text: str) -> str:
    return rf'<a href="(?:\.\./{target_dir}/)?{rid}\.html">{re.escape(text)}</a>'


def without_edit_forms(html_text: str) -> str:
    """A workbench page less its edit controls, which carry the value as
    written for the edit form, and its help notes, which show link syntax."""
    html_text = re.sub(r"data-wb-[a-z-]+='[^']*'", '', html_text)
    html_text = re.sub(r'data-wb-[a-z-]+="[^"]*"', '', html_text)
    html_text = re.sub(r'<textarea[ >].*?</textarea>', '', html_text, flags=re.S)
    return re.sub(r'<code>.*?</code>', '', html_text, flags=re.S)


class _Built(unittest.TestCase):
    linked = False
    workbench = False

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.root = Path(cls._tmp.name)
        build_archive(cls.root)
        kw = {'linked': cls.linked}
        if cls.workbench:
            kw['workbench'] = True
        cls.files = build_site(cls.root, cls.root / '.cache' / 'site', **kw)

    def page(self, rel: str) -> str:
        self.assertIn(rel, self.files)
        return self.files[rel]

    def assertClean(self, text: str) -> None:
        self.assertNotIn('[[', text)
        self.assertNotIn('[record]', text)


class SharedSiteTests(_Built):
    """The shared site: links where there are pages, Ida withheld."""

    def assertShared(self, text: str) -> None:
        self.assertClean(text)
        self.assertNotIn('Ida Wren', text)
        self.assertIsNone(ID_WORDS.search(words(text)), ID_WORDS.search(words(text)))

    def test_person_timeline(self) -> None:
        # The timeline is one row per fact in its own words (TOOLING §12,
        # "Life at a glance: one row per fact"): the job, not the record's
        # words, so no link from a value reaches it. The record's words, links
        # and all, are on the roles panel, the source page and the place page.
        page = self.page(f'persons/{THOMAS}.html')
        self.assertShared(page)
        self.assertRegex(page, 'Worked as a clerk in ' + link('places', FAIRVIEW, 'Fairview'))
        self.assertRegex(page, 'Worked as a hired hand in ' + link('places', FAIRVIEW, 'Fairview'))

    def test_person_key_facts(self) -> None:
        page = self.page(f'persons/{THOMAS}.html')
        self.assertIn('at the house of Margaret Cole', page)

    def test_person_roles_panel(self) -> None:
        page = self.page(f'persons/{THOMAS}.html')
        self.assertRegex(page, '<span class="role-detail">clerk for '
                         + link('persons', MARGARET, 'Margaret Cole') + '</span>')
        self.assertIn('<span class="role-detail">hired hand for '
                      '<span class="redacted">Living Person</span></span>', page)

    def test_source_page_claims_table(self) -> None:
        page = self.page(f'sources/{BIBLE}.html')
        self.assertShared(page)
        self.assertRegex(page, '<td>clerk for ' + link('persons', MARGARET, 'Margaret Cole') + '(?:<span|</td>)')
        self.assertIn('<td>hired hand for <span class="redacted">Living Person</span>', page)
        self.assertRegex(page, '<td>named in ' + link('sources', LETTER, 'the Cole letter'))
        self.assertRegex(page, '<td>moved to ' + link('places', FAIRVIEW, 'Fairview'))

    def test_event_page_records(self) -> None:
        page = self.page(f'events/{FUNERAL}.html')
        self.assertShared(page)
        # The event page writes each record as a sentence, so it opens in
        # a capital; the living reader is still redacted.
        self.assertIn('Service read by <span class="redacted">Living Person</span>', page)

    def test_place_page_timeline(self) -> None:
        page = self.page(f'places/{FAIRVIEW}.html')
        self.assertShared(page)
        self.assertRegex(page, 'clerk for ' + link('persons', MARGARET, 'Margaret Cole'))
        self.assertIn('hired hand for <span class="redacted">Living Person</span>', page)
        self.assertRegex(page, 'named in ' + link('sources', LETTER, 'the Cole letter'))
        self.assertRegex(page, 'moved to ' + link('places', FAIRVIEW, 'Fairview'))

    def test_graves_list(self) -> None:
        page = self.page('graves.html')
        self.assertShared(page)
        self.assertIn('at the house of Margaret Cole', page)

    def test_a_place_the_words_link_is_named_once(self) -> None:
        # "moved to [[l-…|Fairview]]" at Fairview: not "moved to Fairview at Fairview".
        # The place page prints the record's words (the person page's
        # timeline gives the fact in its own words, TOOLING §12).
        page = self.page(f'places/{FAIRVIEW}.html')
        line = next(x for x in page.splitlines() if 'moved to' in x)
        self.assertEqual(words(line).count('Fairview'), 1, line)
        self.assertRegex(line, 'moved to ' + link('places', FAIRVIEW, 'Fairview'))

    def test_a_link_in_bold_is_withheld(self) -> None:
        for rel in (f'persons/{THOMAS}.html', f'sources/{BIBLE}.html'):
            self.assertIn('apprentice to **<span class="redacted">Living Person</span>**',
                          self.page(rel))

    def test_text_like_a_link_marker_prints_as_written(self) -> None:
        page = self.page(f'sources/{BIBLE}.html')
        self.assertRegex(page, '<td>mark 5 then '
                         + link('persons', MARGARET, 'Margaret Cole') + '(?:<span|</td>)')

    def test_legacy_tokens_on_plain_text_lines(self) -> None:
        page = self.page(f'persons/{WALT}.html')
        self.assertShared(page)
        self.assertIn('at the house of Margaret Cole', page)
        graves = self.page('graves.html')
        self.assertIn('beside [Living Person]', graves)

    def test_no_page_prints_a_broken_link(self) -> None:
        for rel, text in self.files.items():
            if rel.endswith('.html'):
                with self.subTest(rel=rel):
                    self.assertShared(text)


class LinkedPreviewTests(_Built):
    """The owner's preview shows everyone, so every link simply works."""
    linked = True

    def test_person_timeline(self) -> None:
        page = self.page(f'persons/{THOMAS}.html')
        self.assertClean(without_edit_forms(page))
        # One row per fact (TOOLING §12): the job in the timeline, the
        # record's words with their links on the roles panel.
        self.assertRegex(page, 'Worked as a hired hand in ' + link('places', FAIRVIEW, 'Fairview'))
        self.assertRegex(page, 'clerk for ' + link('persons', MARGARET, 'Margaret Cole'))
        self.assertRegex(page, '<span class="role-detail">hired hand for '
                         + link('persons', IDA, 'Ida Wren') + '</span>')

    def test_source_page_claims_table(self) -> None:
        page = self.page(f'sources/{BIBLE}.html')
        self.assertClean(without_edit_forms(page))
        self.assertRegex(page, '<td>hired hand for ' + link('persons', IDA, 'Ida Wren') + '(?:<span|</td>)')

    def test_bold_and_legacy_tokens(self) -> None:
        self.assertRegex(self.page(f'persons/{THOMAS}.html'),
                         r'apprentice to \*\*' + link('persons', IDA, 'Ida Wren') + r'\*\*')
        self.assertIn('beside Ida Wren', self.page('graves.html'))
        self.assertIn('at the house of Margaret Cole', self.page(f'persons/{WALT}.html'))

    def test_event_and_place_pages(self) -> None:
        self.assertRegex(self.page(f'events/{FUNERAL}.html'),
                         # A sentence opens in a capital; the workbench
                         # (a subclass) keeps the record's words as written.
                         '[Ss]ervice read by ' + link('persons', IDA, 'Ida Wren'))
        self.assertRegex(self.page(f'places/{FAIRVIEW}.html'),
                         'hired hand for ' + link('persons', IDA, 'Ida Wren'))


class WorkbenchTests(LinkedPreviewTests):
    """The workbench is the linked preview with edit controls."""
    workbench = True

    def test_source_page_claims_table(self) -> None:
        # The edit form keeps the value as written; the table renders it.
        page = self.page(f'sources/{BIBLE}.html')
        self.assertClean(without_edit_forms(page))
        self.assertRegex(page, '<td>hired hand for ' + link('persons', IDA, 'Ida Wren'))


if __name__ == '__main__':
    unittest.main()
