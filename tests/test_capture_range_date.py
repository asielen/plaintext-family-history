"""A collection's year range is not the record's date (#835).

A page from "U.S., School Catalogs, 1765-1935" used to be filed dated 1765, so
a man who graduated in the 1860s showed a record from 1765. The capture
recipes skip a year that is either end of a range, and `fha lint` (W212) lets
an owner find the sources already filed that way.
"""

import contextlib
import io
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import index as index_mod  # noqa: E402
import lint  # noqa: E402
from capture_recipes._common import harvest_date  # noqa: E402

NOTES = ('sources', 'other', 'hartley-family-notes_s-fa1234567b.md')


class HarvestDateRangeTests(unittest.TestCase):
    def test_a_year_range_gives_no_date(self):
        self.assertIsNone(harvest_date('U.S., School Catalogs, 1765-1935'))

    def test_every_range_shape_is_skipped(self):
        for title in ('Catalogs, 1765-1935', 'Catalogs, 1765–1935', 'Catalogs, 1765 to 1935',
                      'Catalogs, 1765-35', 'Catalogs, 1930-Current', 'Catalogs, 1800s-present'):
            with self.subTest(title=title):
                self.assertIsNone(harvest_date(title))

    def test_an_ordinary_census_is_still_dated(self):
        self.assertEqual(harvest_date('1880 United States Federal Census'), '1880')

    def test_a_later_text_with_one_year_supplies_the_date(self):
        self.assertEqual(
            harvest_date('City Directories, 1822-1995', 'Hartley, Thomas, 1911 directory page'),
            '1911')

    def test_a_single_year_next_to_a_range_in_the_same_text_is_kept(self):
        self.assertEqual(harvest_date('Hartley diary 1911, from the 1822-1995 collection'), '1911')

    def test_an_iso_date_is_not_a_range(self):
        self.assertEqual(harvest_date('1898-06-17'), '1898')
        self.assertEqual(harvest_date('Obituary, 1898-06'), '1898')

    def test_no_text_gives_no_date(self):
        self.assertIsNone(harvest_date(None, ''))


class RangeStartLintTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls._tmp.name) / 'archive'
        shutil.copytree(ROOT / 'example-archive', cls.root,
                        ignore=shutil.ignore_patterns('generated', '.cache', 'out'))
        cls.path = cls.root.joinpath(*NOTES)
        cls.original = cls.path.read_text(encoding='utf-8')

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def _w212(self, title: str, date: str) -> list:
        text = self.original
        text = text.replace('title: Hartley family notes - typescript, circa 1940', f'title: {title}')
        text = text.replace('source_date: 1940~', f'source_date: {date}')
        self.path.write_bytes(text.encode('utf-8'))
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            index_mod.build_index(self.root, {})
            findings, _ = lint._run_lint_core(self.root, {})
        return [f for f in findings if f.code == 'W212']

    def test_the_untouched_example_archive_has_none(self):
        self.assertEqual(self._w212('Hartley family notes - typescript, circa 1940', '1940~'), [])

    def test_a_date_equal_to_the_range_start_is_named(self):
        found = self._w212('Hartley Family Papers, 1765-1935', '1765')
        self.assertEqual(len(found), 1)
        self.assertIn('1765', found[0].message)
        self.assertIn('s-fa1234567b', found[0].message)

    def test_an_en_dash_range_is_named_too(self):
        self.assertEqual(len(self._w212('Hartley Family Papers, 1765–1935', '1765')), 1)

    def test_a_date_inside_the_range_is_not(self):
        self.assertEqual(self._w212('Hartley Family Papers, 1765-1935', '1911'), [])

    def test_the_range_end_is_not(self):
        self.assertEqual(self._w212('Hartley Family Papers, 1765-1935', '1935'), [])

    def test_a_full_date_is_not(self):
        self.assertEqual(self._w212('Hartley Family Papers, 1765-1935', '1765-03-02'), [])

    def test_a_life_span_in_parentheses_is_not(self):
        self.assertEqual(self._w212('Birth certificate, Thomas Hartley (1850-1920)', '1850'), [])

    def test_a_percent_mark_is_ignored_like_a_tilde(self):
        self.assertEqual(len(self._w212('Hartley Family Papers, 1765-1935', '1765%')), 1)

    def test_the_message_gives_the_span_fix(self):
        found = self._w212('Diary of Thomas Hartley, 1898-1899', '1898')
        self.assertIn('1898/1899', found[0].message)

    def test_the_message_span_uses_the_titles_own_end_year(self):
        self.assertIn('`1765/1935`', self._w212('Hartley Family Papers, 1765-1935', '1765')[0].message)
        self.assertIn('`1942/1945`', self._w212('Hartley letters, 1942-45', '1942')[0].message)
        self.assertIn('`1898/1914`', self._w212('Hartley Family Papers, 1898-14', '1898')[0].message)

    def test_every_suggested_span_is_a_date_the_archive_accepts(self):
        import re as _re
        from _lib import is_valid_edtf
        for title, date in (('Hartley Family Papers, 1765-1935', '1765'), ('Hartley letters, 1942-45', '1942'),
                            ('Hartley Family Papers, 1898-14', '1898'), ('City Directories, 1930-Current', '1930'),
                            ('Fairview Directory, 1930 to present', '1930')):
            span = _re.findall(r'`([^`]*\d[^`]*)`', self._w212(title, date)[0].message)[-1]
            self.assertTrue(is_valid_edtf(span), f'{title}: {span}')

    def test_a_title_with_an_iso_date_is_not(self):
        self.assertEqual(self._w212('Marriage notice 1898-06-17', '1898'), [])

    def test_a_title_with_one_year_is_not(self):
        self.assertEqual(self._w212('1880 census, Fairview', '1880'), [])


if __name__ == '__main__':
    unittest.main()
