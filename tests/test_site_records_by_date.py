"""
test_site_records_by_date.py: "All 208 records, by date", the one line under
a person's timeline that takes a reader to every record in date order
(TOOLING §12, "Person page"; #773, 2d).

What a relative gets: the timeline is a short summary of a life, and the
whole list is one tap away, oldest first, from the first page, whatever
order or filter they had left on it. The number is what that site shows
(the shared family site does not count a record it withholds). With
nothing to list, no timeline, or Records left off the page with `site:
hide:`, there is no line. On paper it is gone.

Built the way tests/test_site_person_records.py builds Thomas Hartley.
Invented names only.

Run: py -3.14 -m pytest tests/test_site_records_by_date.py
"""

from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import test_site_person_records as rec  # noqa: E402
import test_site_indexes as idx  # noqa: E402
import test_site_search as base  # noqa: E402

THOMAS = rec.THOMAS
LINE = re.compile(r'<p class="records-by-date"><a href="#records" data-records-by-date>([^<]*)</a></p>')


class _ByDate(rec._Records):
    def page(self, out=None) -> str:
        return ((out or self.out) / 'persons' / f'{THOMAS}.html').read_text(encoding='utf-8')

    def line(self, out=None):
        m = LINE.search(self.page(out))
        return m.group(1) if m else None

    def sealed_record(self):
        """A private record about Thomas: the shared site leaves it out of his
        list, and the preview shows it."""
        self.source('s-rrrrrrrrrr', 'Sealed adoption file', restricted=1)
        self.dated('c-rrrrrrrrrr', 's-rrrrrrrrrr', 'residence', '1870', '1870-01-01', '1870-12-31')


class LineTests(_ByDate):
    def test_the_line_counts_the_records_and_goes_to_the_records_list(self):
        self.seed()
        self.build()
        self.assertEqual(self.line(), 'All 3 records, by date')
        page = self.page()
        # Under the timeline, inside its section, before the Records section.
        timeline = page[page.index('<section id="timeline"'):page.index('<section id="records"')]
        self.assertIn('class="records-by-date"', timeline)
        self.assertIn('</section>', page[page.index('class="records-by-date"'):])
        self.assertLess(page.index('class="records-by-date"'), page.index('</section>', page.index('<section id="timeline"')))
        self.assertIn('<span class="sect-count">3 records</span>', self.records())
        # After the note that explains the timeline, so that key stays next to it.
        self.assertIn('glance-note', page)
        self.assertLess(page.index('glance-note'), page.index('class="records-by-date"'))

    def test_the_count_is_the_one_in_the_records_heading(self):
        self.seed()
        self.build()
        heading = re.search(r'<span class="sect-count">([\d,]+) records</span>', self.records()).group(1)
        self.assertEqual(self.line(), f'All {heading} records, by date')

    def named_only(self):
        """A record that says nothing of Thomas himself: his wife's death
        certificate, which only names him as the one who reported it. It
        folds under "Also linked", below the list in date order."""
        self.source('s-iiiiiiiiii', 'Margaret Cole death certificate', date='1901')
        self.person(base.MARGARET, 'Margaret Cole')
        self.claim('c-iiiiiiiiii', 's-iiiiiiiiii', 'death', '1901', [base.MARGARET, THOMAS],
                   roles={base.MARGARET: 'deceased', THOMAS: 'informant'})

    def test_the_heading_tells_a_folded_record_apart_from_the_ones_in_the_list(self):
        # The heading once added the folded record in: "4 records" over a
        # list its own link called "All 3 records".
        self.seed()
        self.named_only()
        self.build()
        self.assertEqual(self.line(), 'All 3 records, by date')
        self.assertIn('<span class="sect-count">3 records, and 1 more under “Also linked”</span>',
                      self.records())

    def test_a_heading_of_one_record_and_one_folded_reads_right(self):
        self.config(f'root_person: {THOMAS}\n')
        self.person(THOMAS, 'Thomas Edward Hartley', sex='M')
        self.source(rec.REGISTER, 'Easton birth register', date='1840-03-03')
        self.dated('c-aaaaaaaaaa', rec.REGISTER, 'birth', '1840-03-03', '1840-03-03', '1840-03-03')
        self.named_only()
        self.build()
        self.assertIsNone(self.line())
        self.assertIn('<span class="sect-count">1 record, and 1 more under “Also linked”</span>',
                      self.records())

    def test_one_record_gets_no_line(self):
        self.config(f'root_person: {THOMAS}\n')
        self.person(THOMAS, 'Thomas Edward Hartley', sex='M')
        self.source(rec.REGISTER, 'Easton birth register', date='1840-03-03')
        self.dated('c-aaaaaaaaaa', rec.REGISTER, 'birth', '1840-03-03', '1840-03-03', '1840-03-03')
        self.build()
        self.assertIsNone(self.line())
        self.assertNotIn('records-by-date', self.page())

    def test_the_shared_site_counts_what_it_shows_and_the_preview_what_it_has(self):
        self.seed()
        self.sealed_record()
        self.build()
        shared = self.line()
        preview_out = self.root / 'preview'
        self.build(linked=True, out=preview_out)
        preview = self.line(preview_out)
        for out, line in ((self.out, shared), (preview_out, preview)):
            heading = re.search(r'<span class="sect-count">([\d,]+) records</span>',
                                (lambda p: p[p.index('<section id="records"'):])(self.page(out))).group(1)
            self.assertEqual(line, f'All {heading} records, by date')
        self.assertNotEqual(shared, preview)

    def test_no_line_with_no_records(self):
        self.config(f'root_person: {THOMAS}\n')
        self.person(THOMAS, 'Thomas Edward Hartley', sex='M')
        self.build()
        self.assertIsNone(self.line())
        self.assertNotIn('records-by-date', self.page())

    def test_no_line_with_no_timeline(self):
        self.seed()
        self.build()
        self.assertIsNotNone(self.line())
        # Leaving the timeline off the page takes the line with it.
        path = next((self.root / 'people').glob(f'*_{THOMAS}.md'))
        path.write_text(path.read_text(encoding='utf-8').replace(
            'living: false\n', 'living: false\nsite:\n  hide: [timeline]\n', 1), encoding='utf-8')
        self.build()
        self.assertNotIn('id="timeline"', self.page())
        self.assertNotIn('records-by-date', self.page())

    def test_no_line_when_records_are_hidden(self):
        self.seed()
        path = next((self.root / 'people').glob(f'*_{THOMAS}.md'))
        path.write_text(path.read_text(encoding='utf-8').replace(
            'living: false\n', 'living: false\nsite:\n  hide: [records]\n', 1), encoding='utf-8')
        self.build()
        page = self.page()
        self.assertNotIn('<section id="records"', page)
        self.assertNotIn('records-by-date', page)
        self.assertNotIn('by date', page)

    def test_the_line_is_hidden_on_paper(self):
        css = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')
        self.assertRegex(css, r'@media print \{ \.records-by-date \{ display: none; \} \}')


@unittest.skipUnless(idx.CHROME, 'Chrome is not installed')
class ScriptTests(_ByDate):
    """The link in a real browser: it lands on Records, and with the shared
    list on the page it clears the order, filters and page the reader left."""

    # What the list shows: its order, first row, address and more.
    STATE = """JSON.stringify((function () {
      var sel = function (k) { return document.querySelector('select[data-select="' + k + '"]'); };
      var list = document.querySelector('ul.rrows-person');
      return {sort: sel('sort').value, first: list.children[0].id, hash: location.hash,
              shown: list.children.length, search: document.querySelector('[data-index-q]').value,
              size: document.querySelector('[data-switch="size"] [aria-pressed="true"]').textContent,
              top: Math.round(document.getElementById('records').getBoundingClientRect().top)};
    })())"""

    def probe(self, anchor='') -> dict:
        """The list before and after a click on the link, in a tab of the
        run's one Chrome. Each step waits for the page's own mark, never a
        time: the list's `data-drawn` before, and after the click the
        address change the list answers (its `hashchange`, which the link
        sends at once or the browser sends a moment later)."""
        from _cdp import Cdp
        cdp = Cdp(idx.CHROME, 1440, 900, shared=True)
        try:
            cdp.open((self.out / 'persons' / f'{THOMAS}.html').as_uri() + anchor)
            cdp.wait_for("document.querySelector('.records-list').hasAttribute('data-drawn')", 30,
                         'the list to draw its first view')
            before = json.loads(cdp.value(self.STATE))
            # The list's own listener came first, so by the time this one
            # runs the list has drawn what the new address says.
            cdp.value("window.__answered = 0; window.addEventListener('hashchange', function () { window.__answered++; });"
                      " document.querySelector('a[data-records-by-date]').click(); true")
            cdp.wait_for('window.__answered > 0', 30, 'the list to follow the new address')
            after = json.loads(cdp.value(self.STATE))
        finally:
            cdp.close()
        return {'before': {k: before[k] for k in ('sort', 'first', 'hash')}, 'after': after}

    def many(self):
        self.seed()
        for i in range(30):
            sid = f's-m{i:09d}'
            self.source(sid, f'Fairview Herald notice {i}', source_type='newspaper', date=str(1860 + i))
            self.dated(f'c-m{i:09d}', sid, 'residence', str(1860 + i), f'{1860 + i}-01-01',
                       f'{1860 + i}-12-31')
        self.build()

    def test_it_sets_oldest_first_from_the_first_page(self):
        self.many()
        # The reader had chosen newest first, on page 2, of 25 a page.
        out = self.probe(anchor='#rec.page=2&rec.size=25&rec.sort=new')
        self.assertEqual(out['before']['sort'], 'new')
        self.assertNotEqual(out['before']['first'], 'fn-1')
        self.assertEqual(out['after']['sort'], 'old')
        self.assertEqual(out['after']['first'], 'fn-1')
        self.assertEqual(out['after']['hash'], '#rec.size=25')     # her page size stays
        self.assertEqual(out['after']['shown'], 25)

    def test_it_clears_a_filter_so_every_record_is_there(self):
        self.many()
        out = self.probe(anchor='#rec.type=Census&rec.sort=kind')
        self.assertEqual(out['before']['sort'], 'kind')
        self.assertEqual(out['after']['sort'], 'old')
        self.assertEqual(out['after']['hash'], '')
        self.assertEqual(out['after']['shown'], 15)

    def test_it_takes_the_reader_to_the_records(self):
        self.many()
        out = self.probe()
        self.assertLess(abs(out['after']['top']), 40)


class QuickBuildTests(_ByDate):
    def test_a_new_record_for_the_person_changes_the_count_on_a_quick_build(self):
        # The count is the Records list's own, on the same page, so whatever
        # rebuilds the list rebuilds the line: tests/test_site_changed.py
        # proves a quick build equals a full one for a new record.
        self.seed()
        self.build()
        self.assertEqual(self.line(), 'All 3 records, by date')
        self.source('s-nnnnnnnnnn', 'Fairview directory', date='1870')
        self.dated('c-nnnnnnnnnn', 's-nnnnnnnnnn', 'residence', '1870', '1870-01-01', '1870-12-31')
        self.build()
        self.assertEqual(self.line(), 'All 4 records, by date')


if __name__ == '__main__':
    unittest.main()
