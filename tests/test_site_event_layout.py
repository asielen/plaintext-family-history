"""
test_site_event_layout.py: an event's page laid out like a person's page
(TOOLING §12 "Event pages"; SPEC §15a events and `series:`, §21a events in
public output, §9 summary lines).

What the owner gets: the Hartley-Cole wedding's page opens like Thomas's
page. A trail leads back to the Events list, "Event, Wedding" sits over the
title, the story's first sentence is the summary, and Key facts say when,
where, who and how many records. A table says who was there, their part in
it and how they are related to the home person. When he groups events into
a series ("Bradford and Hartley reunions"), each event's page lists the
others in date order, this one in bold. A reunion with a living cousin as
its only record, or a series member about someone living, is never listed,
linked or counted, and the cousin is not in the table.

Builds temp copies of the example archive; the committed copy is never
written. Expected answers come from the rules (SPEC, TOOLING).
"""

import contextlib
import importlib.util
import io
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

_spec = importlib.util.spec_from_file_location('fha_site_event_layout', ROOT / 'tools' / 'site.py')
site = importlib.util.module_from_spec(_spec)
sys.modules['fha_site_event_layout'] = site
_spec.loader.exec_module(site)

WEDDING = 'e-5h4rq3mh5j'
FUNERAL = 'e-p2kzccfeth'
REUNION_1962 = 'e-f5srb3vf0q'
REUNION_1985 = 'e-ghwvgcn0g7'
PICNIC = 'e-p1cn1c0000'        # added here: a third reunion, about a living cousin
THOMAS = 'p-de957bcda1'
CAROL = 'p-3c4d5e6f7g'         # living unknown
ALEX = 'p-0a1b2c3d4e'          # living unknown
EDITH = 'p-5e6f7g8h9j'
FAMILY_NOTES = 'sources/other/bradford-family-genealogy-notes_s-fc3456789d.md'
HARTLEY_NOTES = 'sources/other/hartley-family-notes_s-fa1234567b.md'


def _copy_example(dest: Path) -> Path:
    root = dest / 'archive'
    shutil.copytree(ROOT / 'example-archive', root,
                    ignore=shutil.ignore_patterns('generated', '.cache'))
    return root


def _add_source(root: Path, event_rel: str, sid_link: str) -> None:
    """Give an event record a member source (`sources:`), so a shared site
    may show it (SPEC §21a)."""
    path = root / 'events' / event_rel
    text = path.read_text(encoding='utf-8')
    text = text.replace('\nseries:', f'\nsources:\n  - "{sid_link}"\nseries:', 1)
    path.write_text(text, encoding='utf-8', newline='')


def _set_up(root: Path) -> None:
    """Both reunions get a record, so the series has two public members
    (the 1962 story cut to one sentence), and a third event in the series is
    about living Carol alone."""
    _add_source(root, 'bradford-hartley-reunion-1962_e-f5srb3vf0q.md',
                f'[[s-fa1234567b|Hartley family notes]]')
    path = root / 'events' / 'bradford-hartley-reunion-1962_e-f5srb3vf0q.md'
    path.write_text(path.read_text(encoding='utf-8').replace(' No record of it is filed yet.', ''),
                    encoding='utf-8', newline='')
    _add_source(root, 'bradford-hartley-reunion_e-ghwvgcn0g7.md',
                f'[[s-fa1234567b|Hartley family notes]]')
    (root / 'events' / 'carol-picnic_e-p1cn1c0000.md').write_text(
        '---\nid: e-p1cn1c0000\naliases:\n  - e-p1cn1c0000\ntitle: Carol\'s summer picnic\n'
        'kind: party\ndate: 1990-07\n'
        f'subjects:\n  - "[[{CAROL}|Carol Anne Simmons]]"\n'
        f'people:\n  - "[[{CAROL}|Carol Anne Simmons]]"\n'
        'sources:\n  - "[[s-fa1234567b|Hartley family notes]]"\n'
        'series: Bradford & Hartley  reunions\ncreated: 2026-12-04\n---\n\n## Story\nA picnic.\n',
        encoding='utf-8', newline='')


def _build(root: Path, out: Path, **mode):
    import index as index_mod
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        index_mod.build_index(root, {})
        res = site.run_site(root, out, **mode)
    assert res['status'] == 'ok', res['messages']
    return res


def _section(page: str, anchor: str) -> str:
    m = re.search(rf'<section[^>]*id="{anchor}".*?</section>', page, re.S)
    return m.group(0) if m else ''


def _text(fragment: str) -> str:
    return ' '.join(re.sub(r'<[^>]+>', ' ', fragment).split())


def _facts(page: str) -> dict[str, str]:
    m = re.search(r'<dl class="summary">(.*?)</dl>', page, re.S)
    pairs = re.findall(r'<dt>(.*?)</dt><dd>(.*?)</dd>', m.group(1), re.S) if m else []
    return {_text(k): v for k, v in pairs}


def _series(page: str) -> list[str]:
    m = re.search(r'<ol class="series-list">(.*?)</ol>', page, re.S)
    return [_text(li) for li in re.findall(r'<li[^>]*>(.*?)</li>', m.group(1), re.S)] if m else []


class SharedEventTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        tmp = Path(cls._tmp.name)
        cls.root = _copy_example(tmp)
        _set_up(cls.root)
        cls.out = tmp / 'site'
        _build(cls.root, cls.out)
        read = lambda e: (cls.out / 'events' / f'{e}.html').read_text(encoding='utf-8')  # noqa: E731
        cls.wedding = read(WEDDING)
        cls.funeral = read(FUNERAL)
        cls.r1962 = read(REUNION_1962)
        cls.r1985 = read(REUNION_1985)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_the_head_reads_like_a_person_page(self):
        trail = _text(re.search(r'<nav class="crumbs".*?</nav>', self.wedding, re.S).group(0))
        self.assertEqual(trail, 'Events')
        self.assertIn('href="../events.html"', self.wedding)
        self.assertIn('<p class="page-kind">Event, Wedding</p>', self.wedding)
        self.assertIn('<h1>Hartley-Cole wedding</h1>', self.wedding)

    def test_the_summary_is_the_storys_first_sentence(self):
        summary = _text(re.search(r'<div class="person-summary record-summary">(.*?)</div>',
                                  self.wedding, re.S).group(1))
        self.assertTrue(summary.startswith('Thomas Edward Hartley married Margaret A. Cole'))
        self.assertNotIn('typescript', summary)       # the second sentence

    def test_a_one_sentence_story_is_not_printed_twice(self):
        self.assertNotIn('record-summary', self.r1962)
        self.assertIn('earlier summer reunion', _section(self.r1962, 'story'))
        self.assertEqual(_text(_facts(self.r1962)['Who']), '2 people, none in the tree, see who')

    def test_key_facts_say_when_where_who_and_how_many_records(self):
        facts = _facts(self.wedding)
        self.assertEqual(_text(facts['When']), 'February 1871 to March 1871')
        self.assertIn('l-7c1a9f4e22.html">Fairview</a>', facts['Where'])
        self.assertTrue(_text(facts['Who']).startswith('2 people, 1 in the tree'))
        count = int(re.match(r'(\d+) record', _text(facts['Sources'])).group(1))
        self.assertEqual(count, _section(self.wedding, 'records').count('<li id="fn-'))

    def test_who_was_there_gives_each_part_and_relationship(self):
        table = _section(self.wedding, 'who-was-there')
        rows = [_text(r) for r in re.findall(r'<tr>(.*?)</tr>', table, re.S)][1:]
        self.assertEqual(len(rows), 2)
        thomas = next(r for r in rows if r.startswith('Thomas Edward Hartley'))
        self.assertIn('Spouse', thomas)
        margaret = next(r for r in rows if r.startswith('Margaret A. Cole'))
        self.assertIn('Not in the tree', margaret)    # no page of her own

    def test_a_living_relative_is_not_in_the_table_or_the_count(self):
        # The funeral names Carol and Alex, both living unknown.
        for text in (CAROL, ALEX, 'Carol Anne Simmons', 'Alex James Bradford'):
            self.assertNotIn(text, _section(self.funeral, 'who-was-there'))
            self.assertNotIn(text, _text(_facts(self.funeral).get('Who', '')))
        self.assertTrue(_text(_facts(self.funeral)['Who']).startswith('1 person'))

    def test_a_series_lists_its_shown_events_in_date_order(self):
        self.assertEqual(_series(self.r1962), [
            'about August 1962 Bradford and Hartley family reunion, 1962',
            'about July 1985 Bradford and Hartley family reunion'])
        self.assertIn('Part of a series: Bradford and Hartley reunions', self.r1962)

    def test_this_event_is_marked_and_the_others_linked(self):
        m = re.search(r'<ol class="series-list">.*?</ol>', self.r1962, re.S).group(0)
        self.assertIn('<li class="series-this" aria-current="page">', m)
        self.assertIn(f'href="{REUNION_1985}.html"', m)
        self.assertNotIn(f'href="{REUNION_1962}.html"', m)

    def test_a_withheld_member_leaves_no_trace_in_the_series(self):
        # Carol's picnic matches the series ("&", spacing aside) but is
        # about a living person, so it has no page and is not listed.
        self.assertFalse((self.out / 'events' / f'{PICNIC}.html').exists())
        for page in (self.r1962, self.r1985):
            self.assertNotIn('picnic', page)
            self.assertNotIn(PICNIC, page)
            self.assertEqual(len(_series(page)), 2)

    def test_an_event_alone_in_its_series_shows_no_series(self):
        self.assertNotIn('series-list', self.wedding)

    def test_the_story_and_records_follow(self):
        self.assertIn('Fairview Champion', _section(self.wedding, 'story'))
        self.assertIn('What the records say', self.wedding)
        self.assertIn('<li id="fn-1">', _section(self.wedding, 'records'))

    def test_the_page_ends_with_how_to_cite_it(self):
        self.assertIn('<p class="cite-page">Cite this page: "Hartley-Cole wedding."', self.wedding)


class SeriesWithOneShownEventTests(unittest.TestCase):
    """The example archive as it is: neither reunion has a record yet, so
    neither has a page, and nothing anywhere names the series."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        tmp = Path(cls._tmp.name)
        cls.root = _copy_example(tmp)
        cls.out = tmp / 'site'
        _build(cls.root, cls.out)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_no_page_names_a_withheld_series(self):
        for page in self.out.rglob('*.html'):
            self.assertNotIn('Bradford and Hartley reunions', page.read_text(encoding='utf-8'))


class FirstSentenceTests(unittest.TestCase):
    def test_the_first_sentence_stops_outside_brackets_and_after_initials(self):
        self.assertEqual(site._first_sentence('J. J. Doyle came [[s-x|the notice. Fairview]]. Then.'),
                         'J. J. Doyle came [[s-x|the notice. Fairview]].')
        self.assertEqual(site._first_sentence('One line only'), 'One line only')
        self.assertEqual(site._first_sentence('First.\n\nSecond paragraph.'), 'First.')


if __name__ == '__main__':
    unittest.main()
