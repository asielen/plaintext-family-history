"""Book punctuation on the finished pages (`site_punct`): curly quotation
marks and apostrophes in what a relative reads, and the owner's own marks
everywhere else (tags, scripts, measurements, words copied from a record).
"""
from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for p in (str(ROOT / 'tests'), str(ROOT / 'tools')):
    if p not in sys.path:
        sys.path.insert(0, p)

import site_punct  # noqa: E402
import test_site_source_page as sp  # noqa: E402

THOMAS = sp.THOMAS
MARGARET = sp.MARGARET


class CurlTests(unittest.TestCase):

    def check(self, *pairs):
        for typed, set_ in pairs:
            with self.subTest(typed):
                self.assertEqual(site_punct.curl(typed), set_)

    def test_quotes_and_apostrophes_are_set_as_in_a_book(self):
        self.check(("Thomas's own work", 'Thomas’s own work'), ("the Hartleys' farm", 'the Hartleys’ farm'),
                   ('"The Evening Freight"', '“The Evening Freight”'), ('Margaret ("Peggy") Cole', 'Margaret (“Peggy”) Cole'),
                   ("called 'Tom' by all", 'called ‘Tom’ by all'), ("\"'Hello,' she said.\"", '“‘Hello,’ she said.”'),
                   ("Mary O'Brien", 'Mary O’Brien'), ('in "1880"', 'in “1880”'))

    def test_a_missing_letter_or_century_is_an_apostrophe_not_a_quotation(self):
        self.check(("the '80s", 'the ’80s'), ("class of '49", 'class of ’49'), ("'Tis said", '’Tis said'),
                   ("rock 'n' roll", 'rock ’n’ roll'), ("the 1880's", 'the 1880’s'))

    def test_measurements_stay_straight(self):
        for words in ('5\'10"', "6' tall", '6\' 2" tall', 'a 12" board', '41°30\'20"', '10\'x12\''):
            with self.subTest(words):
                self.assertEqual(site_punct.curl(words), words)
        self.check(('he was "5\'10" tall" then', 'he was “5\'10" tall” then'))

    def test_words_already_curled_are_left_alone(self):
        for words in ('Thomas’s “Freight”', 'no marks at all', 'a " b'):
            self.assertEqual(site_punct.curl(words), words)


class PageTests(unittest.TestCase):

    def test_only_words_a_reader_sees_change(self):
        page = ('<!DOCTYPE html><html lang="en"><head><style>a::after { content: "x"; }</style></head><body>'
                '<p class=\'a b\'><a href="x.html?q=\'1\'" title="Thomas\'s">Thomas&#39;s</a> "work"</p>'
                '<script>var a = \'b\', c = "d\'e";</script><code>it\'s</code><textarea>it\'s</textarea>'
                '<!-- it\'s --></body></html>')
        self.assertEqual(site_punct.curl_page(page), page.replace('Thomas&#39;s</a> "work"', 'Thomas’s</a> “work”'))

    def test_a_quotation_may_hold_a_link(self):
        self.assertEqual(site_punct.curl_page('<p>He wrote "<a href="p.html">The Evening Freight</a>" in 1874.</p>'),
                         '<p>He wrote “<a href="p.html">The Evening Freight</a>” in 1874.</p>')

    def test_a_block_starts_afresh(self):
        # A mark left open in one paragraph does not turn the next one round.
        self.assertEqual(site_punct.curl_page('<p>"Dear sister,</p><p>"Line 2"</p>'), '<p>“Dear sister,</p><p>“Line 2”</p>')

    def test_words_copied_from_a_record_stay_as_typed(self):
        for kept in ('<div class="transcript"><p>it\'s <b>"so"</b></p><p>it\'s</p></div>',
                     '<blockquote class="photo-inscription">it\'s</blockquote>', '<small data-verbatim>"T.E."</small>',
                     '<table class="claims household-table"><tr><td>Father\'s</td></tr></table>',
                     '<p lang="pl">"it\'s"</p>'):
            with self.subTest(kept):
                self.assertEqual(site_punct.curl_page(kept + '<p>it\'s</p>'), kept + '<p>it’s</p>')

    def test_a_pages_data_curls_its_words_and_never_its_addresses(self):
        data = {'c': 'Thomas\'s "Freight"', 'h': "o'brien.html", 'id': "o'b", 'p': [["Mary O'Brien", '../persons/x.html']]}
        want = {**data, 'c': 'Thomas’s “Freight”', 'p': [['Mary O’Brien', '../persons/x.html']]}
        self.assertEqual(json.loads(site_punct.curl_data(json.dumps(data))), want)
        page = site_punct.curl_page(f'<script type="application/json">{json.dumps(data)}</script>')
        self.assertEqual(json.loads(re.search(r'>(\{.*\})<', page).group(1)), want)

    def test_data_still_cannot_close_its_script(self):
        text = '{"title":"\\u003c/script\\u003e it\'s"}'
        self.assertEqual(site_punct.curl_data(text), '{"title":"\\u003c/script\\u003e it\\u2019s"}'.replace('\\u2019', '’'))


class BuiltSiteTests(sp._SourcePage):

    def test_the_page_is_curled_and_the_transcription_and_the_record_are_not(self):
        self.seed_couple()
        self.source('s-eeeeeeeeee', "Margaret's letter", source_type='letter', date='1880')
        self.birth('c-eeeeeeeeee', 's-eeeeeeeeee', MARGARET, '1845')
        self.file('s-eeeeeeeeee', 'documents/letters/letter-transcript_s-eeeeeeeeee.txt', 'transcript',
                  text='It\'s "Tom\'s" turn')
        record = next((self.root / 'sources').rglob('*s-eeeeeeeeee.md'))
        before = record.read_bytes()
        self.build()
        page = self.page('s-eeeeeeeeee')
        self.assertIn('Margaret’s letter</h1>', page)
        words = page[page.index('class="transcript"'):]
        words = words[:words.index('</div>')].replace('&#39;', "'").replace('&#34;', '"').replace('&quot;', '"')
        self.assertIn('It\'s "Tom\'s" turn', words)
        self.assertEqual(record.read_bytes(), before)
        data = (self.out / 'data' / 'sources-data.js').read_text(encoding='utf-8')
        self.assertIn('"title":"Margaret’s letter"', data)


class KeyFactTests(unittest.TestCase):

    def test_a_fact_joins_its_date_and_place_with_a_comma(self):
        template = (ROOT / 'tools' / 'templates' / 'person.html').read_text(encoding='utf-8')
        self.assertIn('{% if row.place %}{% if row.value %}, {% endif %}{{ row.place }}', template)





if __name__ == '__main__':
    unittest.main()
