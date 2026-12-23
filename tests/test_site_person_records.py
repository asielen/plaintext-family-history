"""
test_site_person_records.py: a person page's Records table, its strip of
photos and the small record pictures on its timeline (docs/DESIGN.md,
"Person page"; TOOLING §12).

What a relative gets: every record about the person in date order, each
keeping the footnote number the text cites and an anchor that number lands
on; how many facts each record gives and a mark when one differs from the
page; what the record says, behind its count of facts; a filter bar only
once the list is long enough to need one; a strip of photos that includes
the photos the life story shows, ending in "+N more" when there are more;
and, with `site: timeline_record_pictures` on, the record's scan at the end
of the timeline line it supports, once.

What must never show: a scan the record's own page would keep at home.

Built from a synthetic .cache/index.sqlite the way tests/test_site_search.py
does, and the photo catalog the way tests/test_site_galleries.py does.
Invented names only.

Run: py -3.14 -m pytest tests/test_site_person_records.py
"""

from __future__ import annotations

import os
import re
import sys
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import test_site_search as base  # noqa: E402  (its fixture helpers)
import test_site_indexes as idx  # noqa: E402  (where Chrome is)
from _cdp import Cdp             # noqa: E402  (one Chrome for the whole run)

site = base.site
THOMAS = base.THOMAS
REGISTER, CENSUS, OBIT = 's-aaaaaaaaaa', 's-cccccccccc', 's-eeeeeeeeee'
SCAN = 'documents/vital-record/birth_s-aaaaaaaaaa.jpg'
THOMAS_EXAMPLE = 'p-de957bcda1'   # in example-archive


class _Records(base._Base):
    def person_page(self) -> str:
        return (self.out / 'persons' / f'{THOMAS}.html').read_text(encoding='utf-8')

    def records(self) -> str:
        page = self.person_page()
        start = page.index('<section id="records"')
        return page[start:page.index('</section>', start)]

    def dated(self, cid, sid, ctype, edtf, lo, hi):
        self.claim(cid, sid, ctype, edtf, [THOMAS])
        self.conn.execute('UPDATE claims SET value = ?, date_min = ?, date_max = ? WHERE id = ?',
                          (f'{ctype} {edtf}', lo, hi, cid))

    def seed(self, extra_config=''):
        """Thomas: born 3 March 1840 by a register, about 1840 by an 1850
        census, and 1838 by an obituary of 1920 that also gives his death."""
        self.config(f'root_person: {THOMAS}\n' + extra_config)
        self.person(THOMAS, 'Thomas Edward Hartley', sex='M')
        self.source(REGISTER, 'Easton birth register', date='1840-03-03')
        self.dated('c-aaaaaaaaaa', REGISTER, 'birth', '1840-03-03', '1840-03-03', '1840-03-03')
        self.source(CENSUS, '1850 census', source_type='census', date='1850')
        self.dated('c-bbbbbbbbbb', CENSUS, 'birth', '1840~', '1839-01-01', '1841-12-31')
        self.source(OBIT, 'Fairview Herald obituary', source_type='newspaper', date='1920')
        self.dated('c-eeeeeeeeee', OBIT, 'birth', '1838', '1838-01-01', '1838-12-31')
        self.dated('c-ffffffffff', OBIT, 'death', '1920', '1920-01-01', '1920-12-31')

    def scan(self, sid=REGISTER, rel=SCAN):
        from PIL import Image
        img = self.root / rel
        img.parent.mkdir(parents=True, exist_ok=True)
        Image.new('RGB', (900, 600), (90, 90, 90)).save(img)
        old = time.time() - 3600
        os.utime(img, (old, old))
        self.conn.execute('INSERT INTO source_files(source_id, path, role, is_primary) VALUES (?,?,?,1)',
                          (sid, rel, None))


def _row(records: str, sid: str) -> str:
    m = re.search(rf'<li class="rrow[^"]*" id="fn-\d+"(?:(?!<li class="rrow).)*?sources/{sid}\.html'
                  r'(?:(?!<li class="rrow).)*', records, re.S)
    return m.group(0)


class RecordsTableTests(_Records):
    def test_rows_run_oldest_first_and_keep_their_note_numbers(self):
        self.seed()
        self.build()
        records = self.records()
        self.assertIn('<span class="sect-count">3 records</span>', records)
        order = re.findall(r'id="fn-(\d+)".*?sources/(s-\w+)\.html', records, re.S)
        self.assertEqual([sid for _n, sid in order], [REGISTER, CENSUS, OBIT])
        for n, sid in order:
            self.assertIn(f'<span class="rrow-num">{n}</span>', _row(records, sid))
        # Every footnote number in the page has its row to land on.
        page = self.person_page()
        for n in set(re.findall(r'href="#fn-(\d+)"', page)):
            self.assertIn(f'id="fn-{n}"', records)

    def test_each_row_counts_its_facts_and_marks_the_one_that_differs(self):
        self.seed()
        self.build()
        records = self.records()
        self.assertIn('<span class="rrow-n">1 fact</span>', _row(records, REGISTER))
        obit = _row(records, OBIT)
        self.assertIn('2 facts', obit)
        self.assertIn('<span class="rrow-differ" title="1 fact here differs from what this page says">',
                      obit)
        self.assertNotIn('rrow-differ', _row(records, REGISTER))

    def test_what_the_record_says_sits_behind_its_count(self):
        self.seed()
        self.build()
        obit = _row(self.records(), OBIT)
        says = re.search(r'<template class="rrow-says">(.*?)</template>', obit, re.S).group(1)
        self.assertIn('<li class="says-conflicts"><span class="says-what">', says)
        self.assertIn('This page has <time datetime="1840-03-03">3 March 1840</time>.', says)
        # Only the facts: the title, date, marks and link the panel shows
        # are made from the row by the script, so no row carries them twice.
        for again in ('Fairview Herald obituary', 'says-mark', 'Differs from this page', 'says-open'):
            self.assertNotIn(again, says)
        register = _row(self.records(), REGISTER)
        self.assertIn('<li class="says-agrees">', register)
        self.assertIn('<script src="../vendor/fha-records.js" defer></script>', self.person_page())

    def test_three_records_get_no_bar_and_no_pager(self):
        self.seed()
        self.build()
        records = self.records()
        self.assertNotIn('data-index="records"', records)
        self.assertNotIn('data-index-pager', records)
        self.assertNotIn('fha-index.js', self.person_page())

    def test_many_records_get_the_shared_bar_fifteen_at_a_time(self):
        self.seed()
        for i in range(20):
            sid = f's-m{i:09d}'
            self.source(sid, f'Fairview Herald notice {i}', source_type='newspaper', date=str(1860 + i))
            self.dated(f'c-m{i:09d}', sid, 'residence', str(1860 + i), f'{1860 + i}-01-01',
                       f'{1860 + i}-12-31')
        self.build()
        records = self.records()
        self.assertIn('<article class="index-page records-list" data-index="records"', records)
        self.assertIn('data-ns="rec"', records)
        for size in (15, 25, 50):
            self.assertRegex(records, rf'data-value="{size}" aria-pressed="{str(size == 15).lower()}"')
        self.assertRegex(records, r'data-value="Newspaper"[^>]*>Newspaper <span class="pill-n"[^>]*>21</span>')
        self.assertIn('<script src="../vendor/fha-index.js" defer></script>', self.person_page())
        # The rows carry what the bar sorts and filters by.
        self.assertRegex(_row(records, OBIT), r'data-f-type="Newspaper" data-f-decade="1920"')


class AlsoLinkedTests(_Records):
    """A record that only names the person folds under "Also linked" (#838),
    and the list folds past fifteen rows."""

    def test_a_record_with_no_fact_of_theirs_sits_under_also_linked(self):
        self.seed()
        self.source('s-iiiiiiiiii', 'Margaret Cole death certificate', date='1901')
        self.person(base.MARGARET, 'Margaret Cole')
        self.claim('c-iiiiiiiiii', 's-iiiiiiiiii', 'death', '1901', [base.MARGARET, THOMAS],
                   roles={base.MARGARET: 'deceased', THOMAS: 'informant'})
        self.build()
        records = self.records()
        main, _sep, folded = records.partition('<details class="records-also"')
        self.assertTrue(folded, 'no Also linked fold')
        self.assertIn('Also linked (1)', folded)
        self.assertIn('s-iiiiiiiiii', folded)
        self.assertNotIn('s-iiiiiiiiii', main)
        self.assertIn('<span class="sect-count">3 records, and 1 more under “Also linked”</span>', records)

    def test_no_also_linked_when_every_record_says_something(self):
        self.seed()
        self.build()
        self.assertNotIn('records-also', self.records())

    def many(self, n):
        self.config(f'root_person: {THOMAS}\n')
        self.person(THOMAS, 'Thomas Edward Hartley', sex='M')
        for i in range(n):
            sid = f's-m{i:09d}'
            self.source(sid, f'Fairview Herald notice {i}', source_type='newspaper', date=str(1860 + i))
            self.dated(f'c-m{i:09d}', sid, 'residence', str(1860 + i), f'{1860 + i}-01-01',
                       f'{1860 + i}-12-31')
        self.build()

    def test_fifteen_records_need_no_bar(self):
        self.many(15)
        self.assertNotIn('data-index="records"', self.records())

    def test_sixteen_records_fold_behind_the_bar_and_pager(self):
        self.many(16)
        self.assertIn('data-index="records"', self.records())


class AuditFixTests(_Records):
    """What the independent audit found (reports, 9 December 2026)."""

    def row_of(self, sid):
        return _row(self.records(), sid)

    def test_an_informant_is_named_and_gets_no_fact_of_someone_else(self):
        self.seed()
        self.person(base.MARGARET, 'Margaret Cole')
        self.source('s-iiiiiiiiii', 'Margaret Cole death certificate', date='1901')
        self.claim('c-iiiiiiiiii', 's-iiiiiiiiii', 'death', '1901', [base.MARGARET, THOMAS],
                   roles={base.MARGARET: 'deceased', THOMAS: 'informant'})
        path = next((self.root / 'people').glob(f'*_{THOMAS}.md'))
        path.write_text(path.read_text(encoding='utf-8')
                        + '\n## Biography\n\nHe reported her death. [[s-iiiiiiiiii]]\n', encoding='utf-8')
        self.build()
        row = self.row_of('s-iiiiiiiiii')
        self.assertIn('<span class="rrow-n rrow-named">Named in this record</span>', row)
        self.assertNotIn('fact', row)
        self.assertNotIn('rrow-says', row)

    def test_about_dates_file_and_sort_by_their_middle(self):
        self.seed()
        for sid, title, date in (('s-pppppppppa', 'Hartley family notes', '1940~'),
                                 ('s-pppppppppb', 'Fairview directory', '1904~'),
                                 ('s-pppppppppc', 'Marriage certificate', '1903-09-10')):
            self.source(sid, title, date=date)
            self.dated('c' + sid[1:], sid, 'residence', date, '1900-01-01', '1900-01-01')
        self.build()
        records = self.records()
        self.assertRegex(self.row_of('s-pppppppppa'), r'data-f-decade="1940"')
        order = [sid for _n, sid in re.findall(r'id="fn-(\d+)".*?sources/(s-\w+)\.html', records, re.S)]
        self.assertLess(order.index('s-pppppppppc'), order.index('s-pppppppppb'))

    def test_an_about_birth_gives_an_about_age(self):
        self.config(f'root_person: {THOMAS}\n')
        self.person(THOMAS, 'Thomas Edward Hartley', sex='M')
        self.source(CENSUS, '1850 census', source_type='census', date='1850')
        self.dated('c-bbbbbbbbbb', CENSUS, 'birth', '1840~', '1839-01-01', '1841-12-31')
        self.source(OBIT, 'Fairview Herald obituary', source_type='newspaper', date='1880')
        self.dated('c-ffffffffff', OBIT, 'residence', '1880', '1880-01-01', '1880-12-31')
        self.source(REGISTER, 'A loose register', date='184X')
        self.dated('c-aaaaaaaaaa', REGISTER, 'residence', '184X', '1840-01-01', '1849-12-31')
        self.build()
        self.assertIn('<small>age about 10</small>', self.row_of(CENSUS))
        self.assertIn('<small>age about 40</small>', self.row_of(OBIT))
        self.assertNotIn('age', re.sub(r'<template.*?</template>', '', self.row_of(REGISTER), flags=re.S)
                         .split('rrow-date', 1)[1].split('</span>', 1)[0])

    def test_no_age_past_his_life_with_no_death_known(self):
        # Born about 1840 and no death on record: a family typescript copied
        # out in 1940 and a proof argument written in 2026 look back on his
        # life (not "age about 100", "age about 186"), and his burial record
        # and the probate of his estate come after it. The 1880 census, and
        # a portrait of 1895 with no fact dated then, still give his age.
        self.config(f'root_person: {THOMAS}\n')
        self.person(THOMAS, 'Thomas Edward Hartley', sex='M')
        self.source(CENSUS, '1850 census', source_type='census', date='1850')
        self.dated('c-bbbbbbbbbb', CENSUS, 'birth', '1840~', '1839-01-01', '1841-12-31')
        self.source(OBIT, '1880 census', source_type='census', date='1880')
        self.dated('c-ffffffffff', OBIT, 'residence', '1880', '1880-01-01', '1880-12-31')
        later = (('s-pppppppppa', 'Hartley family typescript', None, '1940~', 'residence', '1870'),
                 ('s-pppppppppb', 'Who was Thomas Hartley', 'proof-argument', '2026-07-03', 'birth', '1840~'),
                 ('s-pppppppppc', 'Fairview burial register', 'vital-record', '1890', 'burial', '1890'),
                 ('s-pppppppppd', 'Estate of Thomas Hartley', 'probate', '1885', 'residence', '1880'))
        self.source('s-pppppppppe', 'Studio portrait of Thomas', source_type='photo', date='1895~')
        self.dated('c-pppppppppe', 's-pppppppppe', 'note', None, None, None)
        self.conn.execute("UPDATE sources SET source_class = 'original' WHERE id = 's-pppppppppe'")
        # After his last dated record, a record that does not say it is an
        # original (most in a real archive say nothing) gives no age, and no
        # record at all says he was 100 or more.
        unsure = (('s-pppppppppf', 'Fairview directory', 'directory', '1898', None),
                  ('s-pppppppppg', 'A letter naming him', 'letter', '1945', 'original'))
        for sid, title, kind, date, klass in unsure:
            self.source(sid, title, source_type=kind, date=date)
            self.dated('c' + sid[1:], sid, 'note', None, None, None)
            if klass:
                self.conn.execute('UPDATE sources SET source_class = ? WHERE id = ?', (klass, sid))
        for sid, title, kind, date, ctype, when in later:
            self.source(sid, title, **({'source_type': kind} if kind else {}), date=date)
            if kind is None:          # a later copy
                self.conn.execute("UPDATE sources SET source_class = 'derivative' WHERE id = ?", (sid,))
            lo, hi = site.edtf_bounds(when)
            self.dated('c' + sid[1:], sid, ctype, when, lo, hi)
        self.build()
        self.assertIn('<small>age about 40</small>', self.row_of(OBIT))
        self.assertIn('<small>age about 55</small>', self.row_of('s-pppppppppe'))
        for sid, *_ in later + unsure:
            with self.subTest(sid):
                row = re.sub(r'<template.*?</template>', '', self.row_of(sid), flags=re.S)
                self.assertNotRegex(row, r'age (about )?\d')

    def test_an_undated_record_says_no_date(self):
        self.seed()
        self.source('s-uuuuuuuuuu', 'A loose letter', source_type='letter')
        self.dated('c-uuuuuuuuuu', 's-uuuuuuuuuu', 'residence', None, None, None)
        self.build()
        self.assertIn('<b>No date</b>', self.row_of('s-uuuuuuuuuu'))

    def test_the_restricted_row_lines_up_and_has_a_kind_and_a_number(self):
        self.seed()
        # A photograph naming a living person: no page of its own (a letter
        # holding a fact the site shows would keep its page, SPEC 21), so
        # the one shared "Withheld" row.
        self.person(base.LIVE, 'Walter Livesey', living='true', sex='M')
        self.source('s-rrrrrrrrrr', 'Livesey family photograph', source_type='photo')
        self.dated('c-rrrrrrrrrr', 's-rrrrrrrrrr', 'birth', '1840', '1840-01-01', '1840-12-31')
        self.claim('c-rrrrrrrrrs', 's-rrrrrrrrrr', 'residence', '1990', [base.LIVE])
        self.build()
        row = re.search(r'<li class="rrow[^"]*is-restricted"[^>]*>.*?</li>', self.records(), re.S).group(0)
        self.assertRegex(row, r'data-f-type="Withheld" data-s-num="\d+"><span class="rrow-pic" aria-hidden="true"></span>')

    def test_a_lodge_membership_is_not_a_family_tie(self):
        self.seed()
        self.source('s-llllllllll', 'Fairview Masonic Lodge roster', date='1882')
        self.claim('c-llllllllll', 's-llllllllll', 'relationship', '1882', [THOMAS], roles={THOMAS: 'member'})
        self.conn.execute("UPDATE claims SET subtype = 'member-of', value = 'Fairview Lodge' WHERE id = 'c-llllllllll'")
        self.build()
        row = self.row_of('s-llllllllll')
        self.assertIn('<b>Membership.</b>', row)
        self.assertNotIn('Family tie', row)
        self.assertIn('Membership', (self.out / 'sources' / 's-llllllllll.html').read_text(encoding='utf-8'))

    def test_what_a_record_says_is_carried_once(self):
        self.seed()
        self.build()
        self.assertNotIn('data-text', self.records())
        self.assertEqual(self.records().count('birth 1838'), 1)


@unittest.skipUnless(site._PIL_AVAILABLE, 'Pillow not installed')
class RecordPictureTests(_Records):
    def test_the_register_row_shows_its_scan(self):
        self.seed()
        self.scan()
        self.build()
        self.assertIn('<img class="rrow-thumb" src="../media/thumbs/', _row(self.records(), REGISTER))

    def test_the_timeline_shows_the_scan_once_when_the_switch_is_on(self):
        self.seed('site:\n  timeline_record_pictures: true\n')
        self.dated('c-gggggggggg', REGISTER, 'baptism', '1840-03-10', '1840-03-10', '1840-03-10')
        self.scan()
        self.build()
        page = self.person_page()
        self.assertEqual(page.count('class="tl-thumb"'), 1)
        self.assertIn(f'<a class="tl-thumb" href="../sources/{REGISTER}.html" title="Easton birth register" '
                      'tabindex="-1" aria-hidden="true"><img src="../media/thumbs/', page)

    def test_a_line_whose_record_has_no_scan_shows_its_drawn_tag(self):
        self.seed('site:\n  timeline_record_pictures: true\n')
        self.build()
        page = self.person_page()
        self.assertRegex(page, rf'<a class="tl-thumb is-tag" href="\.\./sources/{REGISTER}\.html"[^>]*>'
                               r'<img src="\.\./assets/symbols/record-[a-z-]+\.svg"')
        css = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')
        rule = re.search(r'\n\.tl-thumb \{([^}]*)\}', css).group(1)
        self.assertNotIn('float', rule)          # right after the line's words

    def test_the_timeline_has_no_pictures_with_the_switch_off(self):
        self.seed()
        self.scan()
        self.build()
        self.assertNotIn('tl-thumb', self.person_page())

    def test_a_withheld_scan_is_on_neither_the_timeline_nor_the_row(self):
        self.seed('site:\n  timeline_record_pictures: true\n')
        self.scan()
        with unittest.mock.patch.object(site._SiteBuilder, '_source_file_withheld',
                                        lambda self, path: path == SCAN):
            self.build()
        page = self.person_page()
        self.assertNotIn('media/thumbs', page)
        self.assertNotIn('rrow-thumb', page)
        # The line still shows its record, by the drawn tag for its kind.
        self.assertIn(f'<a class="tl-thumb is-tag" href="../sources/{REGISTER}.html"', page)


class _Strip(unittest.TestCase):
    """The galleries fixture (tests/test_site_galleries.py) with `big` more
    photos of Thomas, and his life story showing the barn, a photo of
    nobody that his gallery does not hold."""
    big = 0

    @classmethod
    def setUpClass(cls):
        import test_site_galleries as gal
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        root = Path(cls._tmp.name)
        gal.tep.build_fixture_archive(root)
        prof = next((root / 'people').glob(f'*_{gal.THOMAS}.md'))
        prof.write_text(prof.read_text(encoding='utf-8')
                        + '\n## Biography\nThomas built the barn.\n\n![[barn.jpg|The new barn]]\n',
                        encoding='utf-8')
        (root / 'fha.yaml').write_text('roots:\n  documents: documents\n  photos: photos\n',
                                       encoding='utf-8')
        gal.index_mod.build_index(root, gal.load_fha_yaml(root))
        gal._build_catalog(root, cls.big)
        cls.out = root / '.cache' / 'site'
        gal._build(root, cls.out)
        cls.thomas = gal.THOMAS

    def strip(self) -> str:
        """The section from its heading to the end of the strip."""
        html = (self.out / 'persons' / f'{self.thomas}.html').read_text(encoding='utf-8')
        return html[html.index('<section id="photos"'):html.index('</ul>', html.index('class="pcards pcards-strip"'))]


@unittest.skipUnless(base.site._PIL_AVAILABLE, 'Pillow not installed')
class StripTests(_Strip):
    def test_the_life_story_photo_is_a_tile_with_its_caption(self):
        strip = self.strip()
        self.assertIn('title="The new barn"', strip)
        # His three gallery photos and the barn: four tiles, no "more".
        self.assertEqual(strip.count('class="pcard is-strip"'), 4)
        self.assertNotRegex(strip, r'\+\d+ more')


@unittest.skipUnless(base.site._PIL_AVAILABLE, 'Pillow not installed')
class LongStripTests(_Strip):
    """Thirteen photos in his gallery: the strip's two numbers count what
    their links open, so the barn the gallery does not hold adds to neither."""
    big = 10

    def test_more_and_all_count_the_gallery(self):
        strip = self.strip()
        self.assertIn('All 13 photos', strip)
        self.assertEqual(strip.count('class="pcard is-strip"'), 7)
        # Seven of his gallery photos shown, six more in the gallery.
        self.assertIn('+6 more', strip)


@unittest.skipUnless(idx.CHROME, 'Chrome is not installed')
class RecordsInChromeTests(_Records):
    """The Records list in a real browser, on a wide screen: paper gets
    every record, and the panel goes when its row leaves the list."""

    # Run by the test (`window.fhaProbe()`) once the list has drawn its first
    # page and the panel has opened: the page's own marks, never a time.
    PROBE = """<script>
    (function () {
      window.fhaProbe = function probe() {
        try { measure(); } catch (e) {
          document.body.setAttribute('data-out', JSON.stringify({probeError: String(e && e.stack || e)}));
        }
      }
      function measure() {
        var list = document.querySelector('ul.rrows-person');
        var out = {before: list.children.length, chosen: !!list.querySelector('.is-chosen'),
                   panel: document.querySelector('[data-says-body]').innerHTML,
                   firstShown: list.children[0].id,
                   shown: Array.prototype.map.call(list.children, function (li) { return li.id; }),
                   chosenId: (list.querySelector('.is-chosen') || {}).id || ''};
        var also = document.querySelector('details.records-also');
        out.alsoBefore = also ? also.open : null;
        window.dispatchEvent(new Event('beforeprint'));
        out.alsoPrinting = also ? also.open : null;
        out.printing = list.querySelectorAll(':scope > li:not([hidden])').length;
        out.order = Array.prototype.map.call(list.children, function (li) { return li.id; }).slice(0, 3);
        window.dispatchEvent(new Event('afterprint'));
        out.alsoAfter = also ? also.open : null;
        out.after = list.children.length;
        var next = document.querySelector('[data-index-pager] [data-page-step="1"]');
        if (next) next.click();
        out.chosenAfterPaging = !!document.querySelector('.rrow.is-chosen');
        out.panelHidden = document.getElementById('records-says').hidden;
        document.body.setAttribute('data-out', JSON.stringify(out));
      }
    })();
    </script></body>"""

    # The shared list starts late: its DOMContentLoaded start waits 400 ms,
    # as on a slow machine, while the records script runs on time.
    SLOW_LIST = """<script>
    (function () {
      var add = document.addEventListener;
      document.addEventListener = function (type, fn, opts) {
        if (type === 'DOMContentLoaded' && fn && fn.name === 'start') {
          return add.call(document, type, function () { setTimeout(fn, 400); }, opts);
        }
        return add.call(document, type, fn, opts);
      };
    })();
    </script></head>"""

    def probe(self, slow_list=False, anchor='') -> dict:
        import json
        page = self.out / 'persons' / f'{THOMAS}.html'
        text = page.read_text(encoding='utf-8').replace('</body>', self.PROBE)
        if slow_list:
            text = text.replace('</head>', self.SLOW_LIST, 1)
        page.write_text(text, encoding='utf-8')
        cdp = Cdp(idx.CHROME, 1440, 900, shared=True)
        try:
            cdp.open(page.as_uri() + anchor)
            # The list's own mark that its first view is drawn, then the
            # records script's answer to it: a chosen row. Once measured after
            # a fixed wait, which a busy CI runner outran (#744). A panel that
            # never opens is still measured, so the assertions say so.
            cdp.wait_for("document.querySelector('.records-list').hasAttribute('data-drawn')", 30,
                         'the list to draw its first view')
            try:
                cdp.wait_for("!!document.querySelector('ul.rrows-person .is-chosen')", 15, 'a row to be chosen')
            except AssertionError:
                pass
            cdp.value('window.fhaProbe()')
            got = cdp.value("document.body.getAttribute('data-out')")
        finally:
            cdp.close()
        self.assertIsNotNone(got, 'the probe did not finish')
        out = json.loads(got)
        if 'probeError' in out:
            self.fail('the probe failed: ' + out['probeError'])
        return out

    def many(self):
        self.seed()
        for i in range(30):
            sid = f's-m{i:09d}'
            self.source(sid, f'Fairview Herald notice {i}', source_type='newspaper', date=str(1860 + i))
            self.dated(f'c-m{i:09d}', sid, 'residence', str(1860 + i), f'{1860 + i}-01-01', f'{1860 + i}-12-31')
        self.build()

    def test_a_footnote_on_page_two_opens_the_panel_on_a_row_of_that_page(self):
        # The address names a record beyond the first 15: the list draws that
        # page, and the panel opens on the first record shown there that differs
        # from the page (else the first with facts), not on page 1's.
        self.many()
        out = self.probe(anchor='#fn-30')
        self.assertNotEqual(out['firstShown'], 'fn-1')      # page 2 is showing
        self.assertTrue(out['chosen'], 'the space beside the list is empty')
        # The record that differs from the page (fn-3, of 1920) is on a later
        # page, so the panel opens on the first record with facts shown here.
        self.assertIn(out['chosenId'], out['shown'])
        self.assertNotEqual(out['chosenId'], 'fn-1')

    def test_a_list_that_starts_late_still_opens_on_a_row_of_its_first_page(self):
        # The record that differs from the page is on page 2: opening before
        # the list drew would pick it, and the panel would close at once.
        self.many()
        out = self.probe(slow_list=True)
        self.assertEqual(out['before'], 15)
        self.assertTrue(out['chosen'], 'the space beside the list is empty')
        self.assertEqual(out['chosenId'], out['firstShown'])
        self.assertIn('Easton birth register', out['panel'])

    def test_paper_opens_also_linked_and_the_page_gets_it_back_after(self):
        # A footnote in the printed text can point at a record that only names
        # the person: that record is on the paper too (#838). fha-site.js opens
        # every closed fold before printing and closes it after; this holds
        # that for the Also linked fold.
        self.seed()
        for i in range(30):
            sid = f's-m{i:09d}'
            self.source(sid, f'Fairview Herald notice {i}', source_type='newspaper', date=str(1860 + i))
            self.dated(f'c-m{i:09d}', sid, 'residence', str(1860 + i), f'{1860 + i}-01-01', f'{1860 + i}-12-31')
        self.source('s-iiiiiiiiii', 'Margaret Cole death certificate', date='1901')
        self.person(base.MARGARET, 'Margaret Cole')
        self.claim('c-iiiiiiiiii', 's-iiiiiiiiii', 'death', '1901', [base.MARGARET, THOMAS],
                   roles={base.MARGARET: 'deceased', THOMAS: 'informant'})
        self.build()
        out = self.probe()
        self.assertIs(out['alsoBefore'], False)
        self.assertIs(out['alsoPrinting'], True)
        self.assertIs(out['alsoAfter'], False)

    def test_paper_gets_every_record_and_the_panel_follows_the_list(self):
        self.many()
        out = self.probe()
        self.assertEqual(out['before'], 15)          # the first page on screen
        self.assertEqual(out['printing'], 33)        # every record on paper
        self.assertEqual(out['order'], ['fn-1', 'fn-2', 'fn-4'])   # in date order (3 is of 1920)
        self.assertEqual(out['after'], 15)           # the screen as it was
        self.assertTrue(out['chosen'])               # opened on a row of page 1
        # ...the first with facts (the one that differs is on page 2), its
        # panel made from the row and the facts.
        panel = out['panel']
        self.assertIn(f'<p class="says-title"><a href="../sources/{REGISTER}.html">Easton birth register</a></p>',
                      panel)
        self.assertIn('<p class="says-when">3 March 1840 · Vital record</p>', panel)
        self.assertIn('<li class="says-agrees"><span class="says-mark" aria-hidden="true">✓</span>'
                      '<span class="visually-hidden">Agrees with this page: </span><span class="says-what">', panel)
        self.assertIn(f'<p class="says-open"><a href="../sources/{REGISTER}.html">Open the record’s page →</a></p>',
                      panel)
        self.assertFalse(out['chosenAfterPaging'])   # page 2: that row is gone
        self.assertTrue(out['panelHidden'])


@unittest.skipUnless(idx.CHROME, 'Chrome is not installed')
class AlsoLinkedLookTests(_Records):
    """The fold the Records heading sends a reader to, drawn: its button
    stands clear of the lists above and below it, and on a phone its rows
    break between words."""

    LOOK = """JSON.stringify((function () {
      var fold = document.querySelector('.records-also');
      fold.open = true;
      var box = function (el) { return el.getBoundingClientRect(); };
      var button = box(fold.querySelector('summary')), row = fold.querySelector('.rrow');
      var date = row.querySelector('.rrow-date'), split = [];
      Array.prototype.forEach.call(date.querySelectorAll('b, small'), function (el) {
        var text = el.firstChild, at = 0;
        text.data.split(' ').forEach(function (word) {
          var r = document.createRange();
          r.setStart(text, at); r.setEnd(text, at + word.length);
          if (r.getClientRects().length > 1) split.push(word);
          at += word.length + 1;
        });
      });
      return {above: button.top - box(document.querySelector('.records-list')).bottom,
              below: box(fold.querySelector('ul')).top - button.bottom,
              split: split, says: date.innerText.replace(/\\s+/g, ' ').trim(),
              dateLines: Math.round(box(date).height / parseFloat(getComputedStyle(date).lineHeight)),
              over: row.scrollWidth - row.clientWidth};
    })())"""

    def portrait(self):
        self.seed()
        # A portrait whose one fact about Thomas nobody has reviewed: the
        # longest words a row's last column can hold, beside a date and an age.
        self.source('s-iiiiiiiiii', 'Studio portrait of Thomas', source_type='photo', date='1895~')
        self.conn.execute("INSERT INTO source_people(source_id, person_id) VALUES ('s-iiiiiiiiii', ?)", (THOMAS,))
        self.claim('c-iiiiiiiiii', 's-iiiiiiiiii', 'residence', '1895', [THOMAS], status='suggested')
        self.build()
        self.assertIn('Names Thomas, not reviewed yet', self.records())

    def look(self, width: int) -> dict:
        import json
        cdp = Cdp(idx.CHROME, width, 900, shared=True)
        try:
            if width < 600:
                cdp.phone(width, 844)
            cdp.open((self.out / 'persons' / f'{THOMAS}.html').as_uri())
            cdp.frames(2)
            return json.loads(cdp.value(self.LOOK))
        finally:
            cdp.close()

    def test_the_button_stands_clear_of_both_lists(self):
        self.portrait()
        for width in (1440, 390):
            with self.subTest(width=width):
                look = self.look(width)
                self.assertGreaterEqual(look['above'], 8)
                self.assertGreaterEqual(look['below'], 8)

    def test_a_phone_breaks_the_date_and_the_age_between_words(self):
        # They read "about 1895 a / ge about / 55".
        self.portrait()
        look = self.look(390)
        self.assertEqual(look['split'], [])
        self.assertEqual(look['says'], '4 about 1895 age about 55')
        self.assertEqual(look['dateLines'], 1)
        self.assertLessEqual(look['over'], 0)


# The shapes a family's photos come in: (file, width, height, faces as
# (x, y) centres, 5% wide, or (x, y, width)).
SHAPES = [('portrait.jpg', 600, 900, []), ('square.jpg', 600, 600, []),
          ('group.jpg', 1600, 900, []),
          ('panorama.jpg', 2400, 600, [(0.7, 0.5)]), ('strip.jpg', 300, 1500, []),
          # One face at the left, two together at the right.
          ('crowd.jpg', 2400, 600, [(0.08, 0.5), (0.86, 0.5), (0.94, 0.5)]),
          # Two faces whose centres are 50% apart, just inside the half the
          # crop shows, but whose edges, 6% wide each, are 56% apart: both
          # cannot show whole.
          ('ends.jpg', 2400, 600, [(0.10, 0.5, 0.06), (0.60, 0.5, 0.06)])]


@unittest.skipUnless(base.site._PIL_AVAILABLE, 'Pillow not installed')
class StripShapeTests(unittest.TestCase):
    """Every tile in the strip is one row tall and as wide as its picture's
    own shape, so a portrait keeps its heads; only a shape past 1:2 or 2:1
    (the owner's clamp) is cropped, around the faces when the photo has them
    marked."""

    @classmethod
    def setUpClass(cls):
        import io
        import json
        import sqlite3
        import test_site_galleries as gal
        from PIL import Image
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        root = Path(cls._tmp.name)
        gal.tep.build_fixture_archive(root)
        (root / 'fha.yaml').write_text('roots:\n  documents: documents\n  photos: photos\n',
                                       encoding='utf-8')
        gal.index_mod.build_index(root, gal.load_fha_yaml(root))
        (root / 'photos').mkdir(exist_ok=True)
        conn = sqlite3.connect(str(root / '.cache' / 'photos.sqlite'))
        conn.executescript(gal.PHOTOS_DDL)
        for i, (name, w, h, faces) in enumerate(SHAPES):
            path = f'photos/{name}'
            buf = io.BytesIO()
            Image.new('RGB', (w, h), (80, 90, 60)).save(buf, format='JPEG')
            (root / path).write_bytes(buf.getvalue())
            group = f'g-{name[:-4]}'
            conn.execute('INSERT INTO photos(path, group_id, is_primary, variant_role, caption, edtf) '
                         'VALUES (?,?,?,?,?,?)', (path, group, 1, None, name[:-4].title(), str(1900 + i)))
            conn.execute('INSERT INTO photo_groups(group_id, primary_path, edtf_resolved) VALUES (?,?,?)',
                         (group, path, str(1900 + i)))
            conn.execute('INSERT INTO photo_keywords(path, keyword) VALUES (?,?)', (path, gal.MARK))
            conn.execute('INSERT INTO photo_people(path, person_ref, via) VALUES (?,?,?)',
                         (path, gal.THOMAS, 'pid-keyword'))
            for face in faces:
                conn.execute('INSERT INTO photo_face_regions(path, name, region_type, area_json) '
                             'VALUES (?,?,?,?)', (path, '', 'Face', json.dumps(
                                 {'X': face[0], 'Y': face[1], 'W': (face[2] if len(face) > 2 else 0.05), 'H': 0.2,
                                  'Unit': 'normalized'})))
        # A file that is not a picture at all.
        (root / 'photos' / 'broken.jpg').write_bytes(b'not a picture at all')
        conn.execute('INSERT INTO photos(path, group_id, is_primary, variant_role, caption, edtf) '
                     'VALUES (?,?,?,?,?,?)', ('photos/broken.jpg', 'g-broken', 1, None, 'Broken', '1890'))
        conn.execute('INSERT INTO photo_groups(group_id, primary_path, edtf_resolved) VALUES (?,?,?)',
                     ('g-broken', 'photos/broken.jpg', '1890'))
        conn.execute('INSERT INTO photo_keywords(path, keyword) VALUES (?,?)', ('photos/broken.jpg', gal.MARK))
        conn.execute('INSERT INTO photo_people(path, person_ref, via) VALUES (?,?,?)',
                     ('photos/broken.jpg', gal.THOMAS, 'pid-keyword'))
        conn.commit()
        conn.close()
        future = time.time() + 10_000
        os.utime(root / '.cache' / 'photos.sqlite', (future, future))
        manifest = {gal.path_to_alias(q, 'photos', {}, root): q.stat().st_mtime
                    for q in (root / 'photos').rglob('*') if q.is_file()}
        manifest.update(gal.photoindex_record_manifest(root))
        gal.write_path_manifest(gal.photoindex_manifest_path(root), manifest)
        cls.out = root / '.cache' / 'site'
        gal._build(root, cls.out)

        def strip_of(out):
            html = (out / 'persons' / f'{gal.THOMAS}.html').read_text(encoding='utf-8')
            strip = html[html.index('class="pcards pcards-strip"'):]
            return strip[:strip.index('</ul>')]
        cls.strip = strip_of(cls.out)
        # The owner's preview links each photo's own file.
        gal._build(root, root / 'linked', linked=True)
        cls.linked_strip = strip_of(root / 'linked')

    def tile(self, caption: str) -> str:
        return re.search(rf'<a class="pcard is-strip[^"]*"[^>]*title="{caption}".*?</a>', self.strip, re.S).group(0)

    def size(self, tile: str) -> tuple[int, int]:
        img = re.search(r'<img [^>]*>', tile).group(0)
        return (int(re.search(r'width="(\d+)"', img).group(1)),
                int(re.search(r'height="(\d+)"', img).group(1)))

    def test_every_tile_is_one_row_tall(self):
        for name, *_ in SHAPES:
            with self.subTest(name):
                self.assertEqual(self.size(self.tile(name[:-4].title()))[1], 144)

    def test_a_portrait_keeps_its_shape_and_is_not_cropped(self):
        tile = self.tile('Portrait')
        self.assertEqual(self.size(tile), (96, 144))
        self.assertNotIn('is-cropped', tile)
        self.assertIn('style="aspect-ratio: 96 / 144"', tile)
        self.assertEqual(self.size(self.tile('Square')), (144, 144))
        self.assertEqual(self.size(self.tile('Group')), (256, 144))
        self.assertNotIn('is-cropped', self.tile('Group'))

    def test_a_panorama_is_clamped_and_cropped_around_its_faces(self):
        tile = self.tile('Panorama')
        self.assertEqual(self.size(tile), (288, 144))     # 2:1 at most
        self.assertIn('is-cropped', tile)
        # The face at 70% across: the crop shows the half of the width
        # around it, (0.7 - 1/4) / (1 - 1/2) = 90% of the way along.
        self.assertIn('style="aspect-ratio: 288 / 144; object-position: 90% 50%"', tile)

    def test_faces_too_far_apart_to_show_together_keep_the_biggest_group(self):
        # Not the empty middle between them: the two faces together at the
        # right (centre 90%: past the last place the crop can sit, so 100%).
        self.assertIn('object-position: 100% 50%"', self.tile('Crowd'))
        # Two faces that fit by their centres but not by their edges: never
        # both cut in half at the window's edges (centring on the pair gives
        # 20%, showing 10% to 60%), but the first face whole (10%: before
        # the first place the crop can sit, so 0%).
        self.assertIn('object-position: 0% 50%"', self.tile('Ends'))

    def test_a_photo_that_cannot_be_read_is_never_a_broken_picture(self):
        # The shared site leaves it out (no web copy can be made of it).
        self.assertNotIn('title="Broken"', self.strip)
        # The owner's preview, which links the file itself, draws the
        # photo stand-in in its place.
        tile = re.search(r'<a class="pcard is-strip[^"]*"[^>]*title="Broken".*?</a>', self.linked_strip, re.S).group(0)
        self.assertIn('<span class="pcard-pic is-charm"><img class="pcard-charm" src="../assets/symbols/page-photo.svg"', tile)
        self.assertNotIn('broken.jpg"', tile)
        # Its pop-up shows the same stand-in, never a picture that was not
        # made.
        import html as html_mod
        import json
        item = json.loads(html_mod.unescape(re.search(r'data-popup="([^"]*)"', tile).group(1)))
        self.assertTrue(item['w'].endswith('/assets/symbols/page-photo.svg'), item)
        self.assertNotIn('v', item)

    def test_a_long_strip_is_clamped_and_cropped_in_the_middle(self):
        tile = self.tile('Strip')
        self.assertEqual(self.size(tile), (72, 144))      # 1:2 at least
        self.assertIn('is-cropped', tile)
        self.assertNotIn('object-position', tile)


class RecordsKeyTests(unittest.TestCase):
    """The final audit: "Family tie" and "Residence" lines carry no mark,
    while the key under the panel explained only the three marks."""

    def test_the_key_says_what_no_mark_means(self):
        from example_site import example_site
        out, _ = example_site(site)
        page = (out / 'persons' / 'p-de957bcda1.html').read_text(encoding='utf-8')
        legend = page.split('<p class="says-legend">', 1)[1].split('</p>', 1)[0]
        self.assertIn('no mark: a fact this page has nothing to compare with', legend)


if __name__ == '__main__':
    unittest.main()


class ExampleThomasTests(unittest.TestCase):
    """Thomas Hartley's page in the example archive, the one a relative
    opens first (delta audit of 42879636)."""

    @classmethod
    def setUpClass(cls):
        from example_site import example_site
        cls.page = (example_site(site)[0] / 'persons' / f'{THOMAS_EXAMPLE}.html').read_text(encoding='utf-8')

    def test_his_wedding_line_shows_its_record(self):
        line = re.search(r'<li[^>]*class="[^"]*tl-event[^"]*".*?</li>', self.page, re.S).group(0)
        self.assertIn('Married', line)
        self.assertIn('class="tl-thumb', line)

    def test_no_age_past_his_life(self):
        records = self.page[self.page.index('<section id="records"'):]
        ages = [int(a) for a in re.findall(r'<small>age (?:about )?(\d+)', records)]
        self.assertTrue(ages)
        self.assertLess(max(ages), 60)
        # His studio portrait of about 1895 is of his own day.
        self.assertIn('<small>age about 55</small>', records)
