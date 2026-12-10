"""
test_site_event_story_family.py: the event page, the story page, the charts
controls and the "How are two people related?" page, rebuilt to read as one
site with the rest (plan sections X and Y; docs/DESIGN.md, "Shared parts";
TOOLING §12). The family group sheet's tests are in test_site_family_group.py.

What a relative gets:
- A wedding page opens with its facts beside a small drawn map; the people
  who were there are cards that say their part in plain words (Groom, Bride,
  Witness) and how old they were that day; the records are record rows, and
  a marriage notice's own scan sits beside the story.
- A story page has one byline row, a larger summary, a rail whose rows carry
  an icon and (for people) a small portrait, photographs that run the width
  of the text and open the photo pop-up, and Previous / Next story.
- The charts page has joined buttons for the chart type, pressed pills for
  the options, a paper size, an orientation switch, a print button, a Preview
  button, and Zoom / Fit buttons on the chart.
- The related page has two person cards as pickers, a round swap button, a
  dashed card for a third person and a few ready pairs to try.

Built from the unmodified example archive (tests/example_site.py), plus a
temporary copy with extra events and a second story where a rule needs them.
Invented names only (example-archive's Hartleys).
"""

import contextlib
import importlib.util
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

from example_site import example_site  # noqa: E402

_spec = importlib.util.spec_from_file_location('fha_site_esf', ROOT / 'tools' / 'site.py')
site = importlib.util.module_from_spec(_spec)
sys.modules['fha_site_esf'] = site
_spec.loader.exec_module(site)

CHROME = next((p for p in ('C:/Program Files/Google/Chrome/Application/chrome.exe',
                           'C:/Program Files (x86)/Google/Chrome/Application/chrome.exe',
                           shutil.which('google-chrome') or '', shutil.which('chromium') or '')
               if p and Path(p).is_file()), None)

WEDDING = 'events/e-5h4rq3mh5j.html'
STORY = 'stories/how-the-hartleys-came-to-fairview.html'
NOTICE = 's-ea61339378'
CLIPPING = 'documents/newspaper/1883-hunters-return-fairview_s-ge9ac9h64p/1883-hunters-return-fairview_s-ge9ac9h64p.jpg'
OTHER_WEDDING = 'e-w3dd1ng001'
PICNIC = 'e-p1cn1c0001'
SECOND_STORY = 'notes/narratives/the-fairview-years.md'


def _event_file(root: Path, eid: str, title: str, kind: str, date: str, place: bool = True) -> None:
    (root / 'events' / f'{title.lower().replace(" ", "-")}_{eid}.md').write_text(
        f'---\nid: {eid}\naliases:\n  - {eid}\ntitle: {title}\nkind: {kind}\ndate: {date}\n'
        + ('place: "[[l-7c1a9f4e22|Fairview]]"\n' if place else '')
        + 'subjects:\n  - "[[p-de957bcda1|Thomas Edward Hartley]]"\n'
        'people:\n  - "[[p-de957bcda1|Thomas Edward Hartley]]"\n'
        'sources:\n  - "[[s-fa1234567b|Hartley family notes]]"\ncreated: 2026-12-04\n---\n\n## Story\nA day.\n',
        encoding='utf-8', newline='')


class _Rich(unittest.TestCase):
    """A temporary copy of the example archive with a scan on the marriage
    notice, a second wedding and a picnic at Fairview in the 1870s, and a
    second story, built with its photo catalog (so pictures open the pop-up)."""

    out: Path

    @classmethod
    def setUpClass(cls):
        import index as index_mod
        cls._tmp = tempfile.TemporaryDirectory()
        tmp = Path(cls._tmp.name)
        root = tmp / 'archive'
        shutil.copytree(ROOT / 'example-archive', root,
                        ignore=shutil.ignore_patterns('generated', '.cache'))
        note = root / 'sources' / 'newspaper' / '1871-marriage-notice-fairview_s-ea61339378.md'
        scan = root / 'documents' / 'newspaper' / '1871-marriage-notice-fairview_s-ea61339378.jpg'
        shutil.copy2(root / CLIPPING, scan)
        text = note.read_text(encoding='utf-8').replace(
            'created: 2026-06-12', '  - file: documents/newspaper/1871-marriage-notice-fairview_s-ea61339378.jpg\n'
            '    role: clipping\ncreated: 2026-06-12', 1)
        note.write_text(text, encoding='utf-8', newline='')
        _event_file(root, OTHER_WEDDING, 'Calvin Hartley wedding', 'wedding', '1898-01')
        _event_file(root, PICNIC, 'Fairview picnic', 'picnic', '1874-07')
        story = (root / 'notes' / 'narratives' / 'how-the-hartleys-came-to-fairview.md').read_text(encoding='utf-8')
        head = story.split('---', 2)[1]
        second = ('---' + head.replace('How the Hartleys came to Fairview', 'The Fairview years')
                  .replace('created: 2026-12-03', 'created: 2026-12-05') + '---\n\n# The Fairview years\nThey stayed.\n')
        (root / 'notes' / 'narratives' / 'the-fairview-years.md').write_text(second, encoding='utf-8', newline='')
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            index_mod.build_index(root, {})
            subprocess.run([sys.executable, str(ROOT / 'tools' / 'fha.py'), 'photoindex', '--root', str(root)],
                           capture_output=True, check=False)
            cls.out = tmp / 'site'
            site.run_site(root, cls.out, linked=False)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def page(self, rel: str) -> str:
        return (self.out / rel).read_text(encoding='utf-8')


def _read(rel: str) -> str:
    out, _res = example_site(site)
    return (out / rel).read_text(encoding='utf-8')


def _section(page: str, anchor: str) -> str:
    """The text of `<section id="anchor">` to its end tag."""
    return page.split(f'<section id="{anchor}">', 1)[1].split('</section>', 1)[0]


class WordsTests(unittest.TestCase):
    """The small rules the pages share, read straight from their functions."""

    def test_a_spouse_at_a_wedding_is_the_groom_or_the_bride(self):
        part = site._event_part_word
        self.assertEqual(part(['spouse'], 'M', 'wedding'), 'Groom')
        self.assertEqual(part(['spouse'], 'F', 'Wedding'), 'Bride')
        self.assertEqual(part(['spouse'], '', 'wedding'), 'Spouse')
        self.assertEqual(part(['spouse'], 'M', 'anniversary party'), 'Spouse')

    def test_other_parts_read_in_plain_words(self):
        part = site._event_part_word
        self.assertEqual(part(['witness'], 'M', 'wedding'), 'Witness')
        self.assertEqual(part(['deceased'], 'M', 'funeral'), 'The one who died')
        self.assertEqual(part(['best_man', 'witness'], 'M', 'wedding'), 'Best man, witness')
        self.assertEqual(part([], 'M', 'wedding'), '')

    def test_age_that_day(self):
        age = site._event_age_words
        self.assertEqual(age('1840-05-02', '1871-06-10'), 'aged 31')
        self.assertEqual(age('1840', '1871-06-10'), 'aged 30 or 31')
        # Too loose to say within a year: no age, never a vague one.
        self.assertEqual(age('1830/1850', '1871-06-10'), '')
        self.assertEqual(age(None, '1871-06-10'), '')
        self.assertEqual(age('1840', None), '')

    def test_the_plural_of_a_kind_of_event(self):
        plural = site._kind_plural
        self.assertEqual(plural('wedding'), 'weddings')
        self.assertEqual(plural('Family party'), 'Family parties')
        self.assertEqual(plural('mass'), 'masses')
        self.assertEqual(plural('church service'), 'church services')


class EventPageTests(unittest.TestCase):

    def test_who_was_there_is_cards_not_a_table(self):
        who = _section(_read(WEDDING), 'who-was-there')
        self.assertRegex(who, r'class="prows [^"]*event-people"')
        self.assertNotIn('<table', who)
        self.assertEqual(who.count('class="prow"'), 2)

    def test_each_person_says_their_part_in_plain_words(self):
        who = _section(_read(WEDDING), 'who-was-there')
        thomas = who.split('Thomas Edward Hartley', 1)[1].split('</li>', 1)[0]
        margaret = who.split('Margaret A.', 1)[1].split('</li>', 1)[0]
        self.assertIn('Groom', thomas)
        self.assertIn('Bride', margaret)
        self.assertNotIn('Spouse', who)

    def test_the_facts_are_counts_that_are_links(self):
        page = _read(WEDDING)
        facts = page.split('<dl class="summary">', 1)[1].split('</dl>', 1)[0]
        self.assertIn('<a href="#who-was-there">2 people</a>', facts)
        self.assertIn('<a href="#records">2 records</a>', facts)
        self.assertNotIn('see who', facts)
        self.assertNotIn('see the list', facts)

    def test_the_header_has_a_drawn_map_of_where_it_was(self):
        page = _read(WEDDING)
        top = page.split('<div class="record-top', 1)[1].split('</div>\n  {%', 1)[0].split('id="who-was-there"')[0]
        self.assertIn('record-top-rail', page)
        self.assertIn('class="drawn-map"', top)
        self.assertIn('Fairview', top.split('class="drawn-map"', 1)[1])

    def test_the_records_are_record_rows_with_their_footnote_numbers(self):
        records = _section(_read(WEDDING), 'records')
        self.assertIn('<ul class="rrows">', records)
        self.assertEqual(records.count('<li class="rrow'), 2)
        self.assertIn('id="fn-1"', records)
        self.assertIn('class="rrow-num"', records)
        self.assertNotIn('class="footnotes"', records)

    def test_a_page_with_no_other_events_has_no_related_block(self):
        self.assertNotIn('Other weddings', _read(WEDDING))
        self.assertNotIn('class="event-more"', _read(WEDDING))


class EventPageRichTests(_Rich):

    def test_the_marriage_notice_is_shown_beside_the_story(self):
        story = _section(self.page(WEDDING), 'story')
        self.assertIn('class="event-evidence"', story)
        evidence = story.split('class="event-evidence"', 1)[1].split('</figure>', 1)[0]
        self.assertRegex(evidence, r'<img src="\.\./media/thumbs/[^"]+" width="\d+" height="\d+"')
        self.assertIn('Marriage notice', evidence)
        self.assertRegex(evidence, r'<a href="\.\./sources/')

    def test_other_events_of_the_same_kind_and_place_are_rows(self):
        page = self.page(WEDDING)
        weddings = _section(page, 'more-1') if '<section id="more-1"' in page else page.split('aria-labelledby="more-1">', 1)[1].split('</section>', 1)[0]
        self.assertIn('Other weddings in the family', weddings)
        self.assertIn('Calvin Hartley wedding', weddings)
        self.assertEqual(weddings.count('<li class="rrow'), 1)
        here = page.split('aria-labelledby="more-2">', 1)[1].split('</section>', 1)[0]
        self.assertIn('Also in Fairview in the 1870s', here)
        self.assertIn('Fairview picnic', here)
        self.assertNotIn('Calvin Hartley wedding', here)

    def test_the_other_events_page_lists_this_one_back(self):
        page = self.page(f'events/{OTHER_WEDDING}.html')
        self.assertIn('Hartley-Cole wedding', page.split('aria-labelledby="more-1">', 1)[1])


class StoryPageTests(unittest.TestCase):

    def test_one_byline_row(self):
        page = _read(STORY)
        self.assertIn('class="story-byline"', page)
        row = page.split('class="story-byline">', 1)[1].split('</p>', 1)[0]
        self.assertRegex(row, r'^By Alex Bradford &middot; covers 1850 to 1882 &middot; \d+ min read$')
        self.assertNotIn('class="story-years"', page)

    def test_the_rail_rows_carry_their_icon_and_people_their_portrait(self):
        rail = _read(STORY).split('<aside class="story-panel"', 1)[1].split('</aside>', 1)[0]
        self.assertIn('icon-place', rail)
        self.assertIn('icon-event', rail)
        self.assertIn('icon-source', rail)
        self.assertIn('class="prows story-rail-people"', rail)
        self.assertIn('class="prow-face', rail)
        self.assertIn('Thomas Edward Hartley', rail)

    def test_photographs_keep_their_place(self):
        self.assertRegex(_read(STORY), r'<img class="embed-img" src="[^"]+" alt="[^"]*" width="\d+" height="\d+" loading="lazy">')


class StoryPageRichTests(_Rich):

    @unittest.skipUnless(shutil.which('exiftool'), 'exiftool is not installed - the photo index needs it')
    def test_photographs_open_the_pop_up(self):
        page = self.page(STORY)
        self.assertIn('data-popup-group', page)
        self.assertIn('data-popup="', page)
        self.assertIn('vendor/fha-popup.js', page)

    def test_previous_and_next_story(self):
        newer = self.page('stories/the-fairview-years.html')
        older = self.page(STORY)
        nav = lambda page: page.split('<nav class="story-nav"', 1)[1].split('</nav>', 1)[0]
        # The list is newest written first: "The Fairview years" is first.
        self.assertIn('rel="next"', nav(newer))
        self.assertNotIn('rel="prev"', nav(newer))
        self.assertIn('How the Hartleys came to Fairview', nav(newer))
        self.assertIn('rel="prev"', nav(older))
        self.assertNotIn('rel="next"', nav(older))


@unittest.skipUnless(CHROME, 'Chrome is not installed')
class ChartsControlsTests(unittest.TestCase):

    def test_chart_type_is_a_joined_switch_with_a_drawing_each(self):
        page = _read('charts.html')
        switch = page.split('data-chart-types', 1)[1].split('</span>', 1)[0]
        self.assertIn('class="seg"', page.split('data-chart-types', 1)[0].rsplit('<span', 1)[1])
        for kind, icon in (('fan', 'chart-fan'), ('pedigree', 'chart'), ('descendants', 'chart-descendants')):
            self.assertRegex(switch, rf'<button type="button" data-chart-type="{kind}"[^>]*>\s*<svg[^>]*icon-{icon}')

    def test_options_are_pressed_pills_not_check_boxes(self):
        tools = _read('charts.html').split('data-chart-tools', 1)[1].split('data-chart-selection', 1)[0]
        self.assertNotIn('type="checkbox"', tools)
        for key in ('dates', 'shade', 'walls'):
            self.assertRegex(tools, rf'<button type="button" class="pill" data-chart-opt="{key}" aria-pressed="(?:true|false)"')

    def test_preview_print_zoom_and_fit_are_buttons(self):
        page = _read('charts.html')
        self.assertRegex(page, r'<button type="button" class="pill" data-chart-opt="preview"[^>]*>[^<]*(?:<svg.*?</svg>)?[^<]*Preview the page')
        self.assertIn('data-chart-zoom="in"', page)
        self.assertIn('data-chart-zoom="out"', page)
        self.assertIn('data-chart-zoom="fit"', page)
        self.assertIn('data-chart-do="print"', page)
        self.assertRegex(page, r'class="ctl ctl-select"[^>]*>.*?data-chart-paper', )

    def test_orientation_is_a_switch_drawn_as_two_page_shapes(self):
        page = _read('charts.html')
        self.assertRegex(page, r'data-chart-orient="landscape"[^>]*>\s*<svg class="icon icon-page-landscape"')
        self.assertRegex(page, r'data-chart-orient="portrait"[^>]*>\s*<svg class="icon icon-page-portrait"')

    def dom(self, rel: str) -> str:
        out, _res = example_site(site)
        url = (out / rel.split('#')[0]).as_uri() + ('#' + rel.split('#')[1] if '#' in rel else '')
        r = subprocess.run([CHROME, '--headless=new', '--disable-gpu', '--allow-file-access-from-files',
                            '--virtual-time-budget=4000', '--dump-dom', url],
                           capture_output=True, text=True, encoding='utf-8', timeout=120)
        return r.stdout

    def test_the_script_keeps_the_pressed_states_and_fills_the_width(self):
        dom = self.dom('charts.html#start=p-de957bcda1&type=descendants')
        self.assertRegex(dom, r'data-chart-type="descendants"[^>]*aria-pressed="true"')
        self.assertRegex(dom, r'data-chart-type="pedigree"[^>]*aria-pressed="false"')
        self.assertRegex(dom, r'data-chart-opt="dates"[^>]*aria-pressed="true"')
        self.assertIn('<svg', dom.split('data-chart-body', 1)[1])

    def test_unknown_ancestors_are_dashed_boxes_with_no_words(self):
        dom = self.dom('charts.html#start=p-de957bcda1&type=pedigree')
        body = dom.split('data-chart-body', 1)[1].split('</svg>', 1)[0]
        self.assertIn('class="chart-empty"', body)
        self.assertNotIn('>Not recorded<', body)
        self.assertIn('<title>Not recorded yet</title>', body)

    def test_preview_starts_off_and_the_chart_is_sized_for_reading(self):
        dom = self.dom('charts.html#start=p-de957bcda1&type=pedigree')
        self.assertRegex(dom, r'data-chart-opt="preview"[^>]*aria-pressed="false"')
        self.assertRegex(dom, r'<svg class="family-chart chart-pedigree[^>]*style="width: [0-9]+px')


class RelatedPageTests(unittest.TestCase):

    def test_two_person_cards_a_round_swap_and_a_dashed_third_card(self):
        page = _read('related.html')
        self.assertEqual(len(re.findall(r'<div class="relate-card[ "]', page)), 3)
        self.assertRegex(page, r'<button type="button" class="ib relate-swap"[^>]*data-relate-swap')
        self.assertRegex(page, r'<button type="button" class="relate-card relate-add"[^>]*data-relate-add')
        for k in ('a', 'b', 'c'):
            self.assertIn(f'id="relate-{k}"', page)
        self.assertNotIn('chart-link" data-relate-swap', page)

    def test_ready_pairs_to_try(self):
        page = _read('related.html')
        pairs = page.split('data-relate-pairs', 1)[1].split('</ul>', 1)[0]
        self.assertRegex(pairs, r'<button type="button" class="pill" data-relate-pair="p-[0-9a-z]+ p-[0-9a-z]+"')
        self.assertIn('Thomas', pairs)

    def test_the_trail_is_not_said_twice(self):
        page = _read('related.html')
        self.assertNotIn('<p class="page-kind"><a href="charts.html">Charts</a></p>', page)


if __name__ == '__main__':
    unittest.main()
