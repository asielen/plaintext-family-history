"""test_place_spans.py - the span rule (TOOLING §12, "Where they lived").

`_lib.place_spans` turns a person's dated places into the marks and spans the
place strip on a person page draws. The expected answers come from the rule
as TOOLING states it (owner decision on #614 Q7), not from the code:

- one record at a place is a mark at its year, never a span;
- two records at one place years apart make one span when nothing places the
  person elsewhere in between and the gap is 20 years or less; otherwise two
  marks with a gap;
- records at two places that alternate break each other's spans;
- a record whose date is a span of years is a span of its own;
- a gap between marks stays a gap.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'tools'))

from _lib import place_spans, place_span_years  # noqa: E402


def mark(key, lo, hi=None, label=None):
    return {'key': key, 'label': label or key, 'lo': lo, 'hi': lo if hi is None else hi}


def shape(spans):
    return [(s['key'], s['lo'], s['hi']) for s in spans]


class PlaceSpanTests(unittest.TestCase):

    def test_one_record_is_a_mark_not_a_span(self):
        self.assertEqual(shape(place_spans([mark('A', 1880)])), [('A', 1880, 1880)])

    def test_two_records_twenty_years_apart_make_one_span(self):
        self.assertEqual(shape(place_spans([mark('A', 1860), mark('A', 1880)])),
                         [('A', 1860, 1880)])

    def test_more_than_twenty_years_apart_stay_two_marks(self):
        self.assertEqual(shape(place_spans([mark('A', 1860), mark('A', 1881)])),
                         [('A', 1860, 1860), ('A', 1881, 1881)])

    def test_a_record_elsewhere_in_between_breaks_the_span(self):
        got = shape(place_spans([mark('A', 1860), mark('B', 1865), mark('A', 1870)]))
        self.assertEqual(got, [('A', 1860, 1860), ('B', 1865, 1865), ('A', 1870, 1870)])

    def test_a_record_elsewhere_in_the_last_year_does_not_come_between(self):
        # B in 1870 is not between A's 1860 and 1870 records: A is a span,
        # and B a mark in its last year (he moved that year).
        got = shape(place_spans([mark('A', 1860), mark('B', 1870), mark('A', 1870)]))
        self.assertEqual(got, [('A', 1860, 1870), ('B', 1870, 1870)])

    def test_a_dated_span_on_one_record_is_a_span(self):
        got = shape(place_spans([mark('A', 1869, 1874)]))
        self.assertEqual(got, [('A', 1869, 1874)])

    def test_runs_at_two_places_each_join(self):
        got = shape(place_spans([mark('A', 1850), mark('A', 1855), mark('B', 1870),
                                 mark('B', 1880)]))
        self.assertEqual(got, [('A', 1850, 1855), ('B', 1870, 1880)])

    def test_input_order_does_not_matter(self):
        marks = [mark('B', 1880), mark('A', 1855), mark('B', 1870), mark('A', 1850)]
        self.assertEqual(shape(place_spans(marks)), shape(place_spans(sorted(
            marks, key=lambda m: m['lo']))))

    def test_count_says_how_many_records_back_it(self):
        spans = place_spans([mark('A', 1860), mark('A', 1870), mark('A', 1875)])
        self.assertEqual(spans[0]['count'], 3)

    def test_years_text(self):
        self.assertEqual(place_span_years(1869, 1886), '1869 to 1886')
        self.assertEqual(place_span_years(1898, 1903), '1898 to 1903')
        self.assertEqual(place_span_years(1880, 1880), '1880')

    def test_one_year_keeps_the_order_of_the_dates_not_the_place_ids(self):
        # Moved from Zion (March) to Ashby (September) in 1870: Zion first,
        # though "Ashby" sorts first, so the Zion records still join.
        marks = [dict(mark('Zion', 1860), when='1860-01-01'),
                 dict(mark('Zion', 1870), when='1870-03-01'),
                 dict(mark('Ashby', 1870), when='1870-09-01')]
        self.assertEqual(shape(place_spans(marks)),
                         [('Zion', 1860, 1870), ('Ashby', 1870, 1870)])

    def test_nothing_in_nothing_out(self):
        self.assertEqual(place_spans([]), [])


if __name__ == '__main__':
    unittest.main()
