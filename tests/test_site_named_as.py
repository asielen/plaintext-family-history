"""
test_site_named_as.py: the name a record prints, and how the person was
identified, on the family site (SPEC §14 "Names as written", TOOLING §12).

What a relative gets: a notice that prints only "T. E. Hartley, Clerk" says
so on its page, under the person it was matched to ("Printed as ... .
Identified by initials and place."), and that person's own page marks the
record's row when the match was made without the full name, so nobody takes
an initials-only match for a full-name one.

What must never show: an entry about a person the shared site withholds (a
living, unknown or restricted person), the words of a person with no page of
their own, or any marker on a record the person's full name identifies.

Built from a synthetic .cache/index.sqlite as tests/test_site_search.py does.
Invented names only.

Run: py -3.14 -m pytest tests/test_site_named_as.py
"""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import test_site_person_records as rec   # noqa: E402
import test_site_source_page as src      # noqa: E402

THOMAS = src.THOMAS
CENSUS = src.CENSUS
LIVE = src.LIVE
PRINTED = 'T. E. Hartley, Clerk'


def named_as(conn, sid, pid, as_written, words, position=0):
    conn.execute('INSERT INTO source_named_as(source_id, person_id, position, as_written, '
                 'identified_by) VALUES (?,?,?,?,?)',
                 (sid, pid, position, as_written, '\n'.join(words) or None))


class SourcePageTests(src._SourcePage):
    def people_named(self) -> str:
        page = self.page()
        named = page[page.index('<section id="people-named"'):]
        return named[:named.index('</ul>')]

    def test_the_printed_name_and_how_it_was_matched_sit_under_the_person(self):
        self.seed_census()
        named_as(self.conn, CENSUS, THOMAS, PRINTED, ['initials', 'place'])
        self.build()
        named = self.people_named()
        self.assertIn('Printed as “T. E. Hartley, Clerk”. Identified by initials and place.', named)

    def test_an_entry_with_no_words_says_only_what_was_printed(self):
        self.seed_census()
        named_as(self.conn, CENSUS, THOMAS, 'Tho. Hartley', [])
        self.build()
        named = self.people_named()
        self.assertIn('Printed as “Tho. Hartley”.', named)
        self.assertNotIn('Identified', named)

    def test_three_words_read_as_a_list_and_hyphens_as_spaces(self):
        self.seed_census()
        named_as(self.conn, CENSUS, THOMAS, 'Hartley', ['surname-only', 'place', 'household'])
        self.build()
        self.assertIn('Identified by surname only, place and household.', self.people_named())

    def test_words_of_his_own_print_as_he_wrote_them(self):
        self.seed_census()
        named_as(self.conn, CENSUS, THOMAS, 'Hartley', ['DNA', 'Bible record'])
        self.build()
        self.assertIn('Identified by DNA and Bible record.', self.people_named())

    def test_a_withheld_person_has_no_printed_name(self):
        self.seed_census()
        named_as(self.conn, CENSUS, LIVE, 'W. Livesey, lodger', ['initials'])
        self.build()
        page = self.page()
        self.assertNotIn('Livesey', page)
        self.assertNotIn('lodger', self.people_named())

    def test_a_record_with_no_entry_shows_no_printed_line(self):
        self.seed_census()
        self.build()
        self.assertNotIn('Printed as', self.page())


class PersonPageTests(rec._Records):
    def test_a_match_without_the_full_name_is_marked_on_the_row(self):
        self.seed()
        named_as(self.conn, rec.OBIT, THOMAS, 'T. E. Hartley', ['initials', 'place'])
        self.build()
        row = rec._row(self.records(), rec.OBIT)
        self.assertIn('Printed as “T. E. Hartley”. Identified by initials and place.', row)

    def test_a_capitalised_full_name_still_means_no_marker(self):
        self.seed()
        named_as(self.conn, rec.REGISTER, THOMAS, 'Thomas Edward Hartley', ['Full-Name'])
        self.build()
        self.assertNotIn('Printed as', self.records())

    def test_a_full_name_match_or_a_bare_entry_has_no_marker(self):
        self.seed()
        named_as(self.conn, rec.REGISTER, THOMAS, 'Thomas Edward Hartley', ['full-name', 'date'])
        named_as(self.conn, rec.CENSUS, THOMAS, 'Tho. Hartley', [])
        self.build()
        self.assertNotIn('Printed as', self.records())

    def test_a_record_with_no_entry_has_no_marker(self):
        self.seed()
        self.build()
        self.assertNotIn('Identified by', self.records())


if __name__ == '__main__':
    unittest.main()
