"""
test_bad_dates.py - one odd date never stops the whole archive (#506).

A claim dated with an EDTF season (`1880-21`, spring 1880) or a day the
calendar never had (`0001-02-29`) used to crash `fha index`, and with it the
report, the site and every view: the human got nothing until he found the one
claim by hand. SPEC §11 does not take season codes, so lint E014 names each
such date and says what to write instead, and every other tool reads it as a
date it cannot place.

The entry-point tests run each command on a copy of example-archive with bad
dates planted in a claim, a source's own date, an event and a person's
provisional birth.
"""

from __future__ import annotations

import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

from _lib import (  # noqa: E402
    edtf_bounds, edtf_bounds_or_blank, format_edtf_error, is_valid_edtf,
    safe_load_yaml, yaml_alias_entry,
)

FHA = ROOT / 'tools' / 'fha.py'
CENSUS = 'sources/census/1850-census-easton-hartley-household_s-7k2m9q4w1e.md'
NOTICE = 'sources/newspaper/1871-marriage-notice-fairview_s-ea61339378.md'
WEDDING = 'events/hartley-cole-wedding_e-5h4rq3mh5j.md'
ADA = 'people/stubs/hartley__ada_jane_p-htyn3mpg9g.md'
THOMAS, CALEB, ADA_ID = 'p-de957bcda1', 'p-075114a0f8', 'p-htyn3mpg9g'

# (file, text in example-archive, the bad date written in its place)
PLANTED = [
    (CENSUS, '  date: 1850-08-14\n', '  date: 1880-21\n'),       # residence: spring 1880
    (CENSUS, '  date: 1840~\n', '  date: 0001-02-29\n'),         # birth: no such day
    (NOTICE, '  date: 1871-02/1871-03\n', '  date: 1871-02-30\n'),  # marriage: no such day
    (NOTICE, 'source_date: 1871-03\n', 'source_date: 1871-22\n'),   # summer 1871
    (WEDDING, 'date: 1871-02/1871-03\n', 'date: 1871-22\n'),
    (ADA, 'birth: 1905~ ', 'birth: 1905-23 '),                    # autumn 1905
]


class DateReadersTest(unittest.TestCase):
    """The shared readers: a bad date reads as one no tool can place."""

    def test_bounds_of_a_season_or_impossible_day_are_the_open_window(self) -> None:
        for bad in ('1880-21', '1880-13', '0001-02-29', '1880-02-30', '[1900-02-31..]',
                    '1880-21/1881', '[..1880-13]'):
            with self.subTest(bad=bad):
                self.assertEqual(edtf_bounds(bad), ('0001-01-01', '9999-12-31'))
                self.assertFalse(is_valid_edtf(bad))

    def test_index_bounds_file_a_bad_date_with_the_undated(self) -> None:
        self.assertEqual(edtf_bounds_or_blank('1880-21'), ('', ''))
        self.assertEqual(edtf_bounds_or_blank('0001-02-29'), ('', ''))
        self.assertEqual(edtf_bounds_or_blank(None), ('', ''))
        self.assertEqual(edtf_bounds_or_blank('1880-06'), ('1880-06-01', '1880-06-30'))
        # Loose words still read, as before.
        self.assertEqual(edtf_bounds_or_blank('circa 1870'), edtf_bounds('1870~'))

    def test_good_dates_keep_their_bounds(self) -> None:
        self.assertEqual(edtf_bounds('[..1900-02]'), ('0001-01-01', '1900-02-28'))
        self.assertEqual(edtf_bounds('[..1920]'), ('0001-01-01', '1920-12-31'))
        self.assertEqual(edtf_bounds('0004-02-29'), ('0004-02-29', '0004-02-29'))
        self.assertTrue(is_valid_edtf('1880-03/1880-05'))

    def test_yaml_keeps_an_impossible_day_as_its_text(self) -> None:
        data = safe_load_yaml('a: 0001-02-29\nb: 1880-02-28\n')
        self.assertEqual(data['a'], '0001-02-29')
        self.assertEqual(str(data['b']), '1880-02-28')

    def test_writing_an_impossible_day_back_quotes_it(self) -> None:
        self.assertEqual(yaml_alias_entry('1880-02-30'), "'1880-02-30'")

    def test_a_season_is_named_with_the_span_to_write(self) -> None:
        msg = format_edtf_error('1880-21')
        self.assertIn('spring 1880', msg)
        self.assertIn('1880-03/1880-05', msg)
        self.assertIn('northern half', msg)
        self.assertIn('1880-12/1881-02', format_edtf_error('1880-24'))   # winter
        self.assertIn('1880-09/1880-11', format_edtf_error('1880-29'))   # southern spring
        self.assertIn('1880-01/1880-03', format_edtf_error('1880-33'))   # first quarter
        # Every span offered is one the archive takes.
        for code in range(21, 42):
            msg = format_edtf_error(f'1880-{code}')
            span = msg.split('span instead: ')[1].split(',')[0]
            self.assertTrue(is_valid_edtf(span), (code, span))

    def test_an_impossible_day_says_how_long_the_month_is(self) -> None:
        self.assertIn('February 0001 has 28 days', format_edtf_error('0001-02-29'))
        self.assertIn('no month 13', format_edtf_error('1880-13-01'))
        # TOOLING §1's promise holds for a month alone and inside before/after.
        self.assertIn('no month 13', format_edtf_error('1880-13'))
        self.assertIn('February 1900 has 28 days', format_edtf_error('[..1900-02-31]'))
        self.assertIn('February 1900 has 28 days', format_edtf_error('[1900-02-31..]'))

    def test_a_hedged_season_keeps_its_hedge_on_the_span(self) -> None:
        msg = format_edtf_error('1880-21~')
        self.assertIn('1880-03~/1880-05~', msg)
        # Every span offered, hedged or not, is one the archive takes.
        for hedge in ('', '~', '?', '%'):
            for code in range(21, 42):
                msg = format_edtf_error(f'1880-{code}{hedge}')
                span = msg.split('span instead: ')[1].split(',')[0]
                self.assertTrue(is_valid_edtf(span), (code, hedge, span))

    def test_a_season_inside_before_or_after_gets_the_season_advice(self) -> None:
        self.assertIn('[..1880-05]', format_edtf_error('[..1880-21]'))
        self.assertIn('[1880-03..]', format_edtf_error('[1880-21..]'))
        self.assertIn('spring 1880', format_edtf_error('[1880-21..]'))


class BadDateEntryPointsTest(unittest.TestCase):
    """Every command that reads dates runs to the end on an archive holding
    bad ones."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.tmp = Path(cls._tmp.name)
        cls.archive = cls.tmp / 'archive'
        shutil.copytree(ROOT / 'example-archive', cls.archive,
                        ignore=shutil.ignore_patterns('generated', '.cache'))
        for rel, old, new in PLANTED:
            path = cls.archive / rel
            text = path.read_text(encoding='utf-8')
            assert old in text, (rel, old)
            path.write_text(text.replace(old, new, 1), encoding='utf-8')
        cls.index_run = cls.fha('index')

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    @classmethod
    def fha(cls, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(FHA), '--debug', '--root', str(cls.archive), *args],
            capture_output=True, text=True, encoding='utf-8', errors='replace',
            stdin=subprocess.DEVNULL, timeout=600)

    def assertRuns(self, *args: str) -> str:
        run = self.fha(*args)
        out = run.stdout + run.stderr
        self.assertNotIn('Traceback', out, out[-3000:])
        self.assertNotIn('something went wrong', out, out[-3000:])
        self.assertIn(run.returncode, (0, 1, 2), out[-3000:])
        return out

    def test_index_runs_and_files_the_bad_dates_as_undated(self) -> None:
        out = self.index_run.stdout + self.index_run.stderr
        self.assertEqual(self.index_run.returncode, 0, out[-3000:])
        con = sqlite3.connect(self.archive / '.cache' / 'index.sqlite')
        try:
            rows = dict((r[0], r[1:]) for r in con.execute(
                "SELECT id, date_edtf, date_min, date_max FROM claims "
                "WHERE id IN ('c-9r4t7y2b6h', 'c-2d5g8j1k4m', 'c-60730c8524')"))
            src = con.execute("SELECT date_edtf, date_min FROM sources "
                              "WHERE id = 's-ea61339378'").fetchone()
        finally:
            con.close()
        self.assertEqual(rows['c-9r4t7y2b6h'], ('1880-21', '', ''))
        self.assertEqual(rows['c-2d5g8j1k4m'], ('0001-02-29', '', ''))
        self.assertEqual(rows['c-60730c8524'], ('1871-02-30', '', ''))
        self.assertEqual(src, ('1871-22', ''))

    def test_lint_names_each_bad_date(self) -> None:
        out = self.assertRuns('lint')
        for needle in ("Claim c-9r4t7y2b6h: date '1880-21' uses the EDTF code for spring 1880",
                       "Claim c-2d5g8j1k4m: date '0001-02-29' is not a real day",
                       "Claim c-60730c8524: date '1871-02-30' is not a real day",
                       "source_date '1871-22' uses the EDTF code for summer 1871",
                       "Person record: birth '1905-23' uses the EDTF code for autumn 1905",
                       '(1871-22) is not a date the tools can read'):
            self.assertIn(needle, out)

    def test_report(self) -> None:
        self.assertRuns('report', '--full')

    def test_views(self) -> None:
        self.assertRuns('views', 'refresh')
        self.assertRuns('views', 'timeline', THOMAS)

    def test_compare(self) -> None:
        self.assertRuns('compare', THOMAS)
        self.assertRuns('compare', THOMAS, '--fact', 'birth')
        self.assertRuns('compare', CALEB, '--fact', 'residence')
        self.assertRuns('compare', ADA_ID)

    def test_calendar(self) -> None:
        out = self.assertRuns('calendar', 'february', '--include-suggested')
        self.assertNotIn('30 February', out)
        self.assertRuns('calendar', '--birthdays', '--days', '365')

    def test_xref_and_cooccur(self) -> None:
        self.assertRuns('xref')
        self.assertRuns('cooccur')

    def test_find_metrics_relate(self) -> None:
        self.assertRuns('find', THOMAS)
        self.assertRuns('metrics')
        self.assertRuns('metrics', THOMAS)
        self.assertRuns('relate', THOMAS, CALEB)

    def test_exports(self) -> None:
        self.assertRuns('gedcom', '--all', '--out', str(self.tmp / 'tree.ged'))
        self.assertRuns('wikitree', THOMAS)
        self.assertRuns('packet', THOMAS, '--no-photos', '-o', str(self.tmp / 'packet'))

    def test_site(self) -> None:
        out = self.assertRuns('site', '--standalone', '--out', str(self.tmp / 'site'))
        self.assertIn('Site built', out)
        # The wedding's bad date files it with the undated lines of
        # Fairview's timeline, not first, above the town's 1858 name.
        page = (self.tmp / 'site' / 'places' / 'l-7c1a9f4e22.html').read_text(encoding='utf-8')
        timeline = page.split('<h2 class="section-heading">Timeline</h2>', 1)[1].split('</section>', 1)[0]
        self.assertIn('1858', timeline)
        undated = timeline.split('<h3>Undated</h3>', 1)[1]
        # The wedding's line names the couple, as on a person's timeline
        # (plan W2), and links the event's page.
        wedding = 'events/e-5h4rq3mh5j.html'
        self.assertIn(wedding, undated)
        self.assertLess(timeline.index('1858'), timeline.index(wedding))


if __name__ == '__main__':
    unittest.main()
