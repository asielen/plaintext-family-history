"""test_site_event_line_not_name.py - a Life at a glance row never reads as
only the person's own name (#847)."""
from __future__ import annotations

import html
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_site import _Base  # noqa: E402

MARY = 'p-aaaaaaaaaa'
JOHN = 'p-bbbbbbbbbb'


class EventLineNotNameTests(_Base):

    def _cruise(self, value='John and Mary Hartley took a cruise through the canal.',
                subtype=None, second=None):
        self._seed_person(MARY, 'Mary Hartley', surname='Hartley')
        self._seed_person(JOHN, 'John Hartley', surname='Hartley', living='true')
        self._seed_source('s-1111111111', 'Cruise diary', source_type='diary',
                          people=(MARY, JOHN))
        self._seed_claim('c-0000000001', 's-1111111111', 'event', value,
                         status='accepted', date_edtf='[1991..]', place_text=None,
                         persons=(MARY, JOHN))
        if subtype:
            self.conn.execute("UPDATE claims SET subtype = ? WHERE id = 'c-0000000001'",
                              (subtype,))

    def _rows(self):
        self._run(linked=False)
        page = self._read(f'persons/{MARY}.html')
        if '<div class="timeline">' not in page:
            return ''
        timeline = page[page.index('<div class="timeline">'):]
        return timeline[:timeline.index('</section>')]

    def _texts(self, timeline):
        return [' '.join(re.sub(r'<[^>]+>', ' ', m).split())
                for m in re.findall(r'<span class="tl-what">(.*?)</span>', timeline, re.S)]

    def test_a_withheld_companion_leaves_no_row_that_is_only_her_name(self):
        # John is living: a shared page may not quote the sentence, which
        # names him, and wrote only her own name in its place.
        self._cruise()
        rows = self._rows()
        self.assertEqual([], self._texts(rows))
        self.assertNotIn('after 1991', rows)

    def test_a_withheld_companion_keeps_the_subtype_words(self):
        self._cruise(subtype='cruise')
        texts = self._texts(self._rows())
        self.assertEqual(1, len(texts))
        self.assertTrue(texts[0].startswith('Cruise'), texts)
        self.assertNotIn('John', texts[0])


if __name__ == '__main__':
    unittest.main()
