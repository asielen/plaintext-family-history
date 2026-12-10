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
import html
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

from _lib import event_summary_text   # noqa: E402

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
    text = path.read_text(encoding='utf-8').replace(' No record of it is filed yet.', '')
    # A story that opens with a photo, and "Mr. and Mrs.", and no summary.
    text = text.replace('## Story\n', '## Story\n![[s-a4pr5tpsmt|The family about 1895]]\n\n'
                        'Mr. and Mrs. Bradford came. ', 1)
    path.write_text(text, encoding='utf-8', newline='')
    path = root / 'events' / 'bradford-hartley-reunion_e-ghwvgcn0g7.md'
    text = path.read_text(encoding='utf-8').replace(
        '\nseries:', f'\nsummary: "A summer day in Fairview with [[{CAROL}|Carol Anne Simmons]].'
        '<!-- private --> Uncle Ned left early.<!-- /private -->"\nseries:', 1)
    path.write_text(text, encoding='utf-8', newline='')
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
    return html.unescape(' '.join(re.sub(r'<[^>]+>', ' ', fragment).split()))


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
        self.assertEqual(trail, 'Home › Stories & events')
        self.assertIn('href="../stories.html#events"', self.wedding)
        self.assertIn('<p class="page-kind">Event, Wedding</p>', self.wedding)
        self.assertRegex(self.wedding, r'<h1(?: class="has-symbol")?>(?:<img class="page-symbol[^>]*>)?Hartley-Cole wedding</h1>')

    def test_the_summary_is_the_owners_own_line(self):
        summary = _text(re.search(r'<div class="person-summary record-summary">(.*?)</div>',
                                  self.wedding, re.S).group(1))
        self.assertEqual(summary, 'Thomas Hartley and Margaret Cole married in Fairview early in 1871.')

    def test_an_event_with_no_summary_line_shows_none(self):
        # Nothing is cut out of the story: "Mr. and Mrs." never becomes "Mr."
        self.assertNotIn('record-summary', self.r1962)
        self.assertNotIn('record-summary', self.funeral)
        self.assertIn('Mr. and Mrs. Bradford came.', _section(self.r1962, 'story'))

    def test_a_story_opening_with_a_photo_shows_it_once(self):
        self.assertLessEqual(self.r1962.count('<figure class="embed"'), 1)
        self.assertNotIn('record-summary', self.r1962)

    def test_a_living_person_linked_in_a_summary_is_anonymized(self):
        summary = re.search(r'<div class="person-summary record-summary">(.*?)</div>',
                            self.r1985, re.S).group(1)
        self.assertIn('A summer day in Fairview with', summary)
        self.assertNotIn('Carol', summary)
        self.assertNotIn(CAROL, self.r1985)

    def test_a_private_fence_in_a_summary_stays_home(self):
        # The owner fenced part of the summary private (SPEC §16c): the
        # shared page prints the rest and never the fenced words.
        summary = re.search(r'<div class="person-summary record-summary">(.*?)</div>',
                            self.r1985, re.S).group(1)
        self.assertIn('A summer day in Fairview with', summary)
        self.assertNotIn('Uncle Ned', self.r1985)
        self.assertNotIn('private', summary)

    def test_the_event_page_loads_nothing_from_the_internet(self):
        for page in (self.wedding, self.funeral, self.r1962, self.r1985):
            self.assertNotIn('<iframe', page)
            self.assertNotIn('openstreetmap.org/export/embed', page)

    def test_a_stub_is_linked_and_no_relationship_to_the_home_person_is_given(self):
        # Margaret is a stub: she has a page like anyone the site shows. How
        # she is related to the home person is the relationship page's answer.
        cards = _section(self.wedding, 'who-was-there')
        rows = [_text(r) for r in re.findall(r'<li class="prow">(.*?)</li>', cards, re.S)]
        margaret = next(r for r in rows if r.startswith('Margaret A.'))
        self.assertNotIn("Thomas Edward Hartley's wife", margaret)
        self.assertNotIn('no page yet', margaret.lower())
        self.assertIn('persons/p-cd795c61e0.html">Margaret A.', cards)
        self.assertNotIn('Not in the tree', self.wedding)
        self.assertEqual(_text(_facts(self.r1962)['Who']), '2 people')

    def test_the_source_count_matches_the_list(self):
        # The funeral's only record, the obituary, names the living widow but
        # holds the facts the site keeps: it is listed and counted (SPEC 21),
        # by its own title, since the "James" in it is the dead man's own
        # name, struck before it is tested against his living son's.
        records = _section(self.funeral, 'records')
        self.assertIn('Obituary - James Robert Bradford', records)
        self.assertNotIn('Restricted - not included', records)
        self.assertEqual(_text(_facts(self.funeral)['Sources']), '1 record')

    def test_key_facts_say_when_where_who_and_how_many_records(self):
        facts = _facts(self.wedding)
        self.assertEqual(_text(facts['When']), 'February or March 1871')
        self.assertIn('l-7c1a9f4e22.html">Fairview</a>', facts['Where'])
        self.assertEqual(_text(facts['Who']), '2 people')
        self.assertIn('<a href="#who-was-there">2 people</a>', facts['Who'])
        count = int(re.match(r'(\d+) record', _text(facts['Sources'])).group(1))
        self.assertEqual(count, len(re.findall(r'<li class="rrow" id="fn-', _section(self.wedding, 'records'))))

    def test_who_was_there_gives_each_part_and_relationship(self):
        cards = _section(self.wedding, 'who-was-there')
        rows = [_text(r) for r in re.findall(r'<li class="prow">(.*?)</li>', cards, re.S)]
        self.assertEqual(len(rows), 2)
        thomas = next(r for r in rows if r.startswith('Thomas Edward Hartley'))
        self.assertIn('Groom', thomas)
        margaret = next(r for r in rows if r.startswith('Margaret A.'))
        self.assertIn('Bride', margaret)
        self.assertNotIn('no page yet', margaret.lower())     # a stub has a page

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
        self.assertIn('id="fn-1"', _section(self.wedding, 'records'))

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


class SummaryLineTests(unittest.TestCase):
    def test_a_shared_summary_drops_fences_and_unaccepted_drafts(self):
        import _lib
        keep = lambda text: text   # noqa: E731
        self.assertEqual(_lib.public_event_summary(
            'Kept.<!-- private --> Hidden.<!-- /private -->', keep), 'Kept.')
        self.assertEqual(_lib.public_event_summary(
            'Drafted line. <!-- AI-DRAFT 2026-12-04 test-model - seeded -->', keep), '')

    def test_a_summary_is_one_line_of_text_or_nothing(self):
        self.assertEqual(event_summary_text('A day in Fairview.'), 'A day in Fairview.')
        self.assertEqual(event_summary_text(['A list', 'of lines']), '')
        self.assertEqual(event_summary_text('One line\nand another'), '')
        self.assertEqual(event_summary_text(None), '')

    def test_lint_names_a_summary_the_site_cannot_show(self):
        import lint
        from _lib import load_fha_yaml
        with tempfile.TemporaryDirectory() as tmp:
            root = _copy_example(Path(tmp))
            path = root / 'events' / 'hartley-cole-wedding_e-5h4rq3mh5j.md'
            text = path.read_text(encoding='utf-8')
            text = text.replace('\nsummary: ', '\nold_summary: ', 1)
            text = text.replace('\ncreated:', '\nsummary:\n  - one\n  - two\ncreated:', 1)
            path.write_text(text, encoding='utf-8', newline='')
            findings, _reg = lint._run_lint_core(root, load_fha_yaml(root))
        found = [f for f in findings if f.code == 'W193' and 'hartley-cole-wedding' in str(f.path)]
        self.assertEqual(len(found), 1, found)
        self.assertIn('summary', found[0].message)


if __name__ == '__main__':
    unittest.main()
