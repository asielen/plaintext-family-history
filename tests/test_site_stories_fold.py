"""
test_site_stories_fold.py: a much-written-about ancestor's Stories section
shows a handful of newspaper stories and a way to open the rest (#773, 3a).

What a relative sees: a person with ten or fewer clippings sees them all, as
before. A person with more (one real ancestor has 184) sees the written
stories first and never folded, then "In the newspapers (N)" with eight rows
spread across the life and one "Show all N" control that opens the full list
in place, with a row of decade links to jump about it. A newspaper index
entry with no article text stays out of Stories once the list is long (it is
still in Records at the foot of the page). It works with no script and prints
in full.

What must never happen: the count in the heading or the opened list counting a
clipping the shared site withholds (one naming a living person).

Built from a synthetic index, as tests/test_site.py does, plus the made-up
busy-person archive for the real-shaped case.
Run: py -3.14 -m pytest tests/test_site_stories_fold.py
"""

from __future__ import annotations

import importlib.util
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import busy_person  # noqa: E402
import test_site as base  # noqa: E402
import test_site_person_extras as pe  # noqa: E402

site = base.site
THOMAS = pe.THOMAS
LIVING = 'p-cccccccccc'


def _sid(n: int) -> str:
    return f's-c{n:09d}'


class _Fold(pe._Person):
    def clip(self, n: int, year: int, *, text: bool = True, people=(THOMAS,)) -> str:
        """Clipping `n`, printed in `year`, titled "Clipping NN"; `text` False
        makes it an index entry (a title and a date, no article words)."""
        sid = _sid(n)
        title = f'Clipping {n:02d}'
        self._seed_source(sid, title, source_type='newspaper', people=people)
        date = f'{year}-06-01'
        self.conn.execute('UPDATE sources SET date_edtf = ?, date_min = ?, repository = ? '
                          'WHERE id = ?', (date, date, 'family scrapbook', sid))
        if text:
            rel = f'documents/newspaper/{sid}.txt'
            path = self.archive_root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes((f'Our townsman, item {n}. ' + 'The whole town came out to see it done. ' * 10).encode('utf-8'))
            self.conn.execute('INSERT INTO source_files(source_id, path, role) VALUES (?,?,?)',
                              (sid, rel, 'transcript'))
        return title

    def clips(self, count: int, *, first_year: int = 1860, step: int = 1, no_text=()) -> list[str]:
        return [self.clip(i + 1, first_year + i * step, text=(i + 1) not in no_text)
                for i in range(count)]

    def story(self, name: str = 'west', title: str = 'Going west') -> None:
        folder = self.archive_root / 'notes' / 'narratives'
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f'{name}.md').write_text(
            f'---\ntitle: {title}\nsummary: A move.\ndate: 1870\nshare: true\npeople:\n'
            f'  - "[[{THOMAS}]]"\n---\n\n# {title}\n\nWords.\n', encoding='utf-8')

    def stories(self, *, linked: bool = False) -> str:
        self._run(linked=linked)
        page = self.page()
        start = page.find('<section id="stories"')
        return page[start:page.find('</section>', start)] if start != -1 else ''

    @staticmethod
    def rows(part: str) -> list[str]:
        """Every newspaper row, in the one list, as its opening tag and text."""
        start = part.index('<ul class="rrows newspaper-stories">')
        body = part[start:part.index('</ul>', start)]
        return re.findall(r'<li class="rrow[^>]*>.*?</li>', body, re.S)

    @classmethod
    def shown(cls, part: str) -> list[str]:
        """The rows in view while the control is closed (no np-rest)."""
        return [r for r in cls.rows(part) if 'np-rest' not in r.split('>', 1)[0]]

    @staticmethod
    def control(part: str) -> str:
        start = part.index('<details class="stories-more"')
        return part[start:part.index('</details>', start)]


class FoldRuleTests(unittest.TestCase):
    def test_the_spread_is_even_deterministic_and_keeps_both_ends(self):
        for count in (9, 11, 40, 184):
            picks = site._spread_picks(count)
            self.assertEqual(picks, site._spread_picks(count))
            self.assertEqual(len(picks), 8)
            self.assertEqual(picks[0], 0)
            self.assertEqual(picks[-1], count - 1)
            self.assertEqual(picks, sorted(set(picks)))
            gaps = [b - a for a, b in zip(picks, picks[1:])]
            self.assertLessEqual(max(gaps) - min(gaps), 1, (count, picks))

    def test_few_rows_are_all_picked(self):
        self.assertEqual(site._spread_picks(5), [0, 1, 2, 3, 4])


class StoriesFoldTests(_Fold):
    def test_ten_clippings_are_listed_as_today(self):
        self.thomas()
        titles = self.clips(10)
        part = self.stories()
        for t in titles:
            self.assertIn(t, part)
        self.assertNotIn('<details', part)
        self.assertNotIn('Show all', part)
        self.assertNotIn('In the newspapers', part)
        self.assertEqual(part.count('<li class="rrow'), 10)

    def test_eleven_fold_to_eight_with_the_count_and_a_control(self):
        self.thomas()
        self.clips(11)
        part = self.stories()
        self.assertRegex(part, r'<h3 id="newspaper-stories" class="section-subheading">In the newspapers \(11\)</h3>')
        self.assertEqual(len(self.shown(part)), 8)
        self.assertIn('Show all 11', part)
        # One list holds all eleven, in date order; the other three are np-rest.
        rows = self.rows(part)
        self.assertEqual(len(rows), 11)
        self.assertIn('Clipping 01', rows[0])
        self.assertIn('Clipping 11', rows[-1])
        self.assertEqual(part.count('Clipping 01'), 1)

    def short_ones_stay_in_records(self, count, no_text):
        self.thomas()
        self.clips(count, no_text=no_text)
        part = self.stories()
        self.assertEqual(part.count('<li class="rrow'), count - len(no_text))
        page = self.page()
        records = page[page.index('<section id="records"'):]
        for n in no_text:
            self.assertNotIn(f'Clipping {n:02d}', part)
            self.assertIn(f'Clipping {n:02d}', records)

    def test_an_index_entry_stays_in_records_on_a_short_list(self):
        self.short_ones_stay_in_records(6, (2, 4))

    def test_an_index_entry_stays_in_records_on_a_long_list(self):
        self.short_ones_stay_in_records(12, (2, 5, 9))

    def test_a_twenty_word_notice_stays_in_records_and_a_long_article_shows_in_stories(self):
        self.thomas()
        short, article = self.clip(1, 1860), self.clip(2, 1861)
        for n, words in ((1, 20), (2, 120)):
            (self.archive_root / 'documents' / 'newspaper' / f'{_sid(n)}.txt').write_text(
                'Our townsman was seen about town. ' * (words // 6 + 1), encoding='utf-8')
        part = self.stories()
        self.assertIn(article, part)
        self.assertNotIn(short, part)
        page = self.page()
        self.assertIn(short, page[page.index('<section id="records"'):])

    def test_a_page_with_no_long_clipping_has_no_stories_section(self):
        self.thomas()
        self.clips(11, no_text=tuple(range(1, 12)))
        self._run()
        self.assertNotIn('<section id="stories"', self.page())

    def test_a_long_list_with_few_texts_shows_them_without_a_control(self):
        self.thomas()
        self.clips(14, no_text=tuple(range(4, 15)))
        part = self.stories()
        self.assertNotIn('Show all', part)
        self.assertNotIn('<details', part)
        self.assertEqual(part.count('<li class="rrow'), 3)

    def test_the_eight_are_spread_across_the_life(self):
        self.thomas()
        self.clips(30)
        part = self.stories()
        shown = re.findall(r'Clipping (\d\d)', ''.join(self.shown(part)))
        self.assertEqual(shown, [f'{i + 1:02d}' for i in site._spread_picks(30)])
        self.assertEqual(shown[0], '01')
        self.assertEqual(shown[-1], '30')

    def test_written_stories_come_first_and_are_never_folded(self):
        self.thomas()
        for i in range(3):
            self.story(f'west{i}', f'Tale number {i}')
        self.clips(15)
        part = self.stories()
        self.assertEqual(part.count('<a class="pcard '), 3)
        for i in range(3):
            self.assertLess(part.index(f'Tale number {i}'), part.index('In the newspapers'))
            self.assertNotIn(f'Tale number {i}', self.control(part))
        self.assertIn('id="written-stories"', part)

    def test_the_decade_jump_lists_only_decades_with_rows(self):
        self.thomas()
        # 1860s, 1880s and 1900s only: twelve clippings, four a decade.
        for n, year in enumerate([1861, 1863, 1865, 1868, 1881, 1883, 1885, 1888,
                                  1901, 1903, 1905, 1908], 1):
            self.clip(n, year)
        part = self.stories()
        jump = re.search(r'<nav class="decade-jump".*?</nav>', part, re.S).group(0)
        self.assertEqual(re.findall(r'>(\d{4}s)', jump), ['1860s', '1880s', '1900s'])
        self.assertNotIn('1870s', jump)
        for decade in ('1860', '1880', '1900'):
            self.assertIn(f'href="#np-d{decade}"', jump)
        # Each link lands on the first row of its decade.
        m = re.search(r'<li class="rrow[^>]*id="np-d1880"[^>]*>.*?Clipping (\d\d)', part, re.S)
        self.assertEqual(m.group(1), '05')

    def test_it_opens_without_script(self):
        self.thomas()
        self.clips(12)
        part = self.stories()
        self.assertRegex(part, r'<details class="stories-more"(?! open)[^>]*>\s*<summary')
        self.assertIn('<nav class="decade-jump"', self.control(part))
        self.assertNotIn('<script', part)

    def test_the_shared_count_leaves_out_a_clipping_about_a_living_person(self):
        self.thomas()
        self._seed_person(LIVING, 'Lee Living', surname='Living', living='true')
        self.clips(11)
        # A twelfth names Thomas and a living person.
        self.clip(12, 1871, people=(THOMAS, LIVING))
        shared = self.stories(linked=False)
        self.assertIn('In the newspapers (11)', shared)
        self.assertIn('Show all 11', shared)
        self.assertNotIn('Clipping 12', shared)
        preview = self.stories(linked=True)
        self.assertIn('In the newspapers (12)', preview)

    def test_the_records_list_at_the_foot_is_unchanged(self):
        # Every clipping, text or not, is a row of Records exactly as it was.
        self.thomas()
        self.clips(14, no_text=(3,))
        self._run()
        page = self.page()
        records = page[page.index('<section id="records"'):]
        titles = re.findall(r'<a href="\.\./sources/[^"]+">(Clipping \d\d)</a>', records)
        self.assertEqual(sorted(titles), [f'Clipping {n:02d}' for n in range(1, 15)])
        self.assertNotIn('np-rest', records)
        self.assertNotIn('np-d', records)

    def test_the_rows_outside_the_eight_are_hidden_only_while_closed_and_never_in_print(self):
        css = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')
        hide = re.search(r'([^\n]*\.np-rest \{ display: none; \}[^\n]*)', css).group(1)
        self.assertIn(':not([open])', hide)
        self.assertTrue(hide.lstrip().startswith('@media screen'), hide)
        # No print rule hides a row.
        for m in re.finditer(r'@media print \{', css):
            depth, i = 1, m.end()
            while depth:
                depth += {'{': 1, '}': -1}.get(css[i], 0)
                i += 1
            self.assertNotIn('np-rest', css[m.end():i])

    def test_undated_clippings_never_take_a_place_among_the_eight(self):
        self.thomas()
        self.clips(12)
        # Three more with no date at all.
        for n in (13, 14, 15):
            sid = self.clip(n, 1900)
            self.conn.execute('UPDATE sources SET date_edtf = NULL, date_min = NULL WHERE id = ?',
                              (_sid(n),))
        part = self.stories()
        shown = ''.join(self.shown(part))
        for n in (13, 14, 15):
            self.assertNotIn(f'Clipping {n}', shown)
        self.assertEqual(len(self.shown(part)), 8)
        self.assertIn('In the newspapers (15)', part)
        self.assertIn('Show all 15', part)

    def test_undated_clippings_fill_in_when_fewer_than_eight_are_dated(self):
        self.thomas()
        self.clips(5)
        for n in range(6, 14):
            self.clip(n, 1900)
            self.conn.execute('UPDATE sources SET date_edtf = NULL, date_min = NULL WHERE id = ?',
                              (_sid(n),))
        part = self.stories()
        shown = ''.join(self.shown(part))
        for n in range(1, 6):
            self.assertIn(f'Clipping {n:02d}', shown)
        self.assertEqual(len(self.shown(part)), 8)

    def test_ten_shared_clippings_and_one_withheld_do_not_fold_on_the_shared_site(self):
        self.thomas()
        self._seed_person(LIVING, 'Lee Living', surname='Living', living='true')
        self.clips(10)
        self.clip(11, 1871, people=(THOMAS, LIVING))
        shared = self.stories(linked=False)
        self.assertNotIn('<details', shared)
        self.assertNotIn('In the newspapers', shared)
        self.assertEqual(len(re.findall('<li class="rrow', shared)), 10)
        preview = self.stories(linked=True)
        self.assertIn('In the newspapers (11)', preview)
        self.assertIn('Show all 11', preview)


class BusyPersonStoriesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        root = Path(cls._tmp.name) / 'archive'
        cls.ids = busy_person.make_busy_archive(root)
        busy_person.build_busy_index(root)
        out = Path(cls._tmp.name) / 'site'
        spec = importlib.util.spec_from_file_location('fha_site_stories_fold', ROOT / 'tools' / 'site.py')
        mod = importlib.util.module_from_spec(spec)
        sys.modules['fha_site_stories_fold'] = mod
        spec.loader.exec_module(mod)
        busy_person.build_busy_site(root, out, mod, linked=False)
        page = (out / 'persons').glob(f'{cls.ids["man"]}*.html')
        text = next(iter(page)).read_text(encoding='utf-8')
        start = text.index('<section id="stories"')
        cls.part = text[start:text.index('</section>', start)]

    def test_the_man_shows_three_stories_and_none_of_forty_short_clippings(self):
        # His forty clippings are one-line mentions (well under 60 words), so
        # they stay in Records and Stories rests on the written stories.
        part = self.part
        self.assertEqual(part.count('class="pcard '), 3)
        self.assertNotIn('newspaper-stories', part)
        self.assertNotIn('In the newspapers', part)


if __name__ == '__main__':
    unittest.main()
