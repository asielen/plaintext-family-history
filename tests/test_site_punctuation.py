"""Book punctuation on the finished pages (`site_punct`): curly quotation
marks and apostrophes in what a relative reads, and the owner's own marks
everywhere else (tags, scripts, measurements, words copied from a record).
"""
from __future__ import annotations

import contextlib
import datetime
import html
import io
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for p in (str(ROOT / 'tests'), str(ROOT / 'tools')):
    if p not in sys.path:
        sys.path.insert(0, p)

import site_punct  # noqa: E402
import test_site_every_box as boxes  # noqa: E402  (its small archive of O'Briens)
import test_site_source_page as sp  # noqa: E402
from _cdp import PAGE_READY, Cdp  # noqa: E402

CHROME = boxes.idx.CHROME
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
        for words in ('5\'10"', "6' tall", '6\' 2" tall', 'a 12" board', '41°30\'20"', '10\'x12\'',
                      '3½" x 5½"', 'a 3½" x 5½" card', "5½' long", '5\'10½"', '5\' 10 1/2" tall', '3 1/2" tape', "8'' wide"):
            with self.subTest(words):
                self.assertEqual(site_punct.curl(words), words)
        self.check(('he was "5\'10" tall" then', 'he was “5\'10" tall” then'),
                   ('marked "a 3½" x 5½" print" on the back', 'marked “a 3½" x 5½" print” on the back'),
                   ("'He was 6' tall,' she wrote", "‘He was 6' tall,’ she wrote"))

    def test_a_number_can_end_a_quotation(self):
        self.check(('"from 1880" and "to 1890"', '“from 1880” and “to 1890”'), ('"Lot 6" and "Lot 7"', '“Lot 6” and “Lot 7”'),
                   ('"the class of 1880" had a 12" rule', '“the class of 1880” had a 12" rule'),
                   ("'Lot 6' and the Hartleys' farm", '‘Lot 6’ and the Hartleys’ farm'))

    def test_a_mark_whose_partner_comes_later_opens_a_quotation(self):
        self.check(("'Cause of death' is blank", '‘Cause of death’ is blank'),
                   ("they sang 'Till we meet again'", 'they sang ‘Till we meet again’'),
                   ("a book, 'Round the Horn', lent by Edith", 'a book, ‘Round the Horn’, lent by Edith'),
                   ("'Cause of death' and 'Till we meet again'", '‘Cause of death’ and ‘Till we meet again’'),
                   ("'Twas the night before Christmas' she read", '‘Twas the night before Christmas’ she read'))

    def test_a_mark_with_no_partner_of_its_own_is_a_dropped_letter(self):
        self.check(("'Cause he was tired", '’Cause he was tired'), ("wait 'till spring", 'wait ’till spring'),
                   ("he went 'round by 'Old Fairview' to town", 'he went ’round by ‘Old Fairview’ to town'),
                   ("'He went 'round the Horn,' she said", '‘He went ’round the Horn,’ she said'),
                   ("\"'Cause he was tired,\" she said of 'Old Tom'", '“’Cause he was tired,” she said of ‘Old Tom’'),
                   ("the '49 fire was 'terrible'", 'the ’49 fire was ‘terrible’'),
                   ("class of '49, at the Hartleys' farm", 'class of ’49, at the Hartleys’ farm'),
                   ("give 'em the Hartleys' horse", 'give ’em the Hartleys’ horse'),
                   ("He stayed 'til the Hartleys' barn burned", 'He stayed ’til the Hartleys’ barn burned'),
                   ("'Twas his brothers' farm, 'round the hill", '’Twas his brothers’ farm, ’round the hill'),
                   ("a song, 'Round the Hartleys' table', lost now", 'a song, ‘Round the Hartleys’ table’, lost now'))

    def test_a_letter_that_stands_for_a_word_always_takes_the_apostrophe(self):
        self.check(("Jan van 't Hooft of 'Old Fairview'", 'Jan van ’t Hooft of ‘Old Fairview’'),
                   ("'Jan van 't Hooft' is his name", '‘Jan van ’t Hooft’ is his name'),
                   ("'t Hooft's farm, 'by the sea'", '’t Hooft’s farm, ‘by the sea’'),
                   ("born in 's-Gravenhage, 'by the sea'", 'born in ’s-Gravenhage, ‘by the sea’'),
                   # An initial, or the letter itself, is quoted like any word.
                   ("signed 'T. E. Hartley'", 'signed ‘T. E. Hartley’'), ("marked with a 't'", 'marked with a ‘t’'))

    def test_a_web_address_is_never_changed(self):
        for words in ("https://example.org/o'brien?q='a'", 'https://example.org/find?name="Hartley"', "www.example.org/o'brien",
                      "example.org/o'brien/1880", "o'brien@example.org"):
            with self.subTest(words):
                self.assertEqual(site_punct.curl(words), words)
        self.check(("Thomas's copy (https://example.org/o'brien).", "Thomas’s copy (https://example.org/o'brien)."),
                   ("See 'https://example.org/o'brien' for Thomas's record", "See ‘https://example.org/o'brien’ for Thomas’s record"),
                   ("Born and/or Thomas's", 'Born and/or Thomas’s'))

    def test_words_already_curled_are_left_alone(self):
        for words in ('Thomas’s “Freight”', 'no marks at all', 'a " b', '“a 3½" x 5½" print”'):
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

    def test_words_kept_as_typed_inside_a_line_do_not_break_its_quotations(self):
        self.assertEqual(site_punct.curl_page('<p>He called \'the <code>it\'s</code> file\' <span data-verbatim>`it\'s`</span>\'s twin</p>'),
                         '<p>He called ‘the <code>it\'s</code> file’ <span data-verbatim>`it\'s`</span>’s twin</p>')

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

    def test_a_list_file_curls_every_text_that_is_not_an_address(self):
        data = {'places': ["St. John's, Newfoundland"], 'people': [["Mary D'Arcy", "../../photos/o'brien farm/x.jpg"]],
                'news': [['06-14', 1880, "Thomas's \"Freight\"", "o'brien.html"]], 'n': 3, 'w': "file:///photos/o'brien.jpg",
                'c': '<a href="o\'brien.html">Thomas\'s</a>', 'see': None}
        self.assertEqual(site_punct.curl_words(data), {
            **data, 'places': ['St. John’s, Newfoundland'], 'people': [['Mary D’Arcy', "../../photos/o'brien farm/x.jpg"]],
            'news': [['06-14', 1880, 'Thomas’s “Freight”', "o'brien.html"]], 'c': '<a href="o\'brien.html">Thomas’s</a>'})

    def test_words_copied_from_a_record_stay_as_typed_in_a_list_file(self):
        self.assertEqual(site_punct.curl_words({'news': [["Thomas's hen", site_punct.Typed('It\'s "so"')]]}),
                         {'news': [['Thomas’s hen', 'It\'s "so"']]})

    def test_the_words_a_script_prints_from_a_tag_are_curled(self):
        self.assertEqual(
            site_punct.curl_page('<ul data-popup-title="Mary O&#39;Brien"><li><a data-label="Dad\'s" data-value="Dad\'s">Dad\'s</a></li></ul>'),
            '<ul data-popup-title="Mary O’Brien"><li><a data-label="Dad’s" data-value="Dad\'s">Dad’s</a></li></ul>')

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


CITATION = 'O\'Brien\'s "Harvest" notice, https://example.org/o\'brien?q="1880"'


class WholeSiteTests(unittest.TestCase):
    """The small site of tests/test_site_every_box.py, where everyone and
    every place is an O'Brien, with a biography, a story, a place called St.
    John's and a baptism and a newspaper piece dated today."""

    PRINTED = 'Mary O\'Brien\'s hens took the "first" prize at the fair.'

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        root = Path(cls._tmp.name)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            boxes.make_archive(root, cls.write)
            cls.out = root / '.cache' / 'site'
            result = boxes.site.run_site(root, cls.out)
        assert result['status'] == 'ok', result['messages']

    @classmethod
    def write(cls, root: Path) -> None:
        """What this file needs beside the O'Briens."""
        mary = next((root / 'people').glob('*mary*'))
        mary.write_text(mary.read_text(encoding='utf-8') + (
            '\n## Biography\n\nMary\'s "own" words:\n> "Don\'t sell the farm," she wrote.\n\n'
            '> "It\'s ours."\n\nHer file is `O\'Brien "farm"`, in Thomas\'s desk.\n'), encoding='utf-8')
        folder = root / 'notes' / 'narratives'
        folder.mkdir(parents=True)
        (folder / 'harvest.md').write_text(
            '---\ntitle: The O\'Briens\' harvest\nshare: true\n---\n\nThe O\'Briens\' harvest.\n\n'
            '> "It\'s ours," wrote Mary.\n', encoding='utf-8')
        with (root / 'places' / 'places.yaml').open('a', encoding='utf-8') as f:
            f.write("- id: l-ffaaaaaaaa\n  name: St. John's\n  kind: city\n  hierarchy: St. John's, Newfoundland, Canada\n")
        today = datetime.date.today().strftime('1880-%m-%d')
        notice = next((root / 'sources' / 'newspaper').glob('notice-0_*'))
        text = notice.read_text(encoding='utf-8')
        text = re.sub(r'citation: .*', lambda m: "citation: '" + CITATION.replace("'", "''") + "'", text)
        text = re.sub(r'source_date: .*', f'source_date: {today}\nfiles:\n  - file: documents/harvest.txt\n    role: transcript', text)
        at = text.rindex('```')
        notice.write_text(text[:at] + boxes._claim('c-ffdddddddd', 'baptism', boxes.MARY, today, 'l-ffaaaaaaaa') + text[at:],
                          encoding='utf-8')
        (root / 'documents').mkdir(exist_ok=True)
        (root / 'documents' / 'harvest.txt').write_text(cls.PRINTED + '\n', encoding='utf-8')
        config = root / 'fha.yaml'
        config.write_text(config.read_text(encoding='utf-8') + '  calendar: true\n  archive_name: "The O\'Briens\' pages"\n',
                          encoding='utf-8')

    def page(self, rel: str) -> str:
        return html.unescape((self.out / rel).read_text(encoding='utf-8'))

    def test_no_list_file_holds_a_typewriters_mark(self):
        # The home page printed "Mary D’Arcy - St. John's": the names were
        # curled and the places, in a list of their own, were not.
        read = typed = 0
        for path in sorted((self.out / 'data').glob('*.js*')):
            text = path.read_text(encoding='utf-8')
            stack = [json.loads(text[text.index('{'):text.rindex('}') + 1])]
            while stack:
                value = stack.pop()
                if isinstance(value, dict):
                    stack.extend(value.values())
                elif isinstance(value, list):
                    stack.extend(value)
                elif isinstance(value, str) and re.search('[\'"]', value):
                    # The one text copied from a record: a newspaper piece's first words.
                    self.assertEqual((path.name, value), ('calendar-data.js', self.PRINTED))
                    typed += 1
            read += 1
        self.assertGreater(read, 5)
        self.assertEqual(typed, 1)

    def test_a_quotation_and_words_in_backticks_stay_as_typed(self):
        page = self.page(f'persons/{boxes.MARY}.html')
        self.assertIn('Mary’s “own” words:', page)
        self.assertIn('> "Don\'t sell the farm," she wrote.', page)
        self.assertIn('> "It\'s ours."', page)
        self.assertRegex(page, r'Her file is (<span data-verbatim>)?`O\'Brien "farm"`(</span>)?, in Thomas’s desk\.')
        story = self.page('stories/harvest.html')
        self.assertIn('The O’Briens’ harvest.', story)
        self.assertIn('> "It\'s ours," wrote Mary.', story)

    def test_an_address_in_a_citation_is_not_changed(self):
        self.assertIn('O’Brien’s “Harvest” notice, https://example.org/o\'brien?q="1880"', self.page(f'sources/{boxes._sid(0)}.html'))

    def open(self, rel: str) -> Cdp:
        tab = Cdp(CHROME, 1280, 900, shared=True)
        self.addCleanup(tab.close)
        tab.send('Page.addScriptToEvaluateOnNewDocument', source=(
            "Object.defineProperty(navigator, 'clipboard', {value: {writeText: function (t) {"
            " window.copied = t; return Promise.resolve(); }}});"))
        page, at, words = rel.partition('#')
        tab.open((self.out / page).as_uri() + at + words)
        tab.wait_for(f'(function (w, d) {{ return {PAGE_READY}; }})(window, document)', timeout=30)
        return tab

    @unittest.skipUnless(CHROME, 'no Chrome or Edge on this machine')
    def test_copy_gives_the_citation_as_he_typed_it(self):
        tab = self.open(f'sources/{boxes._sid(0)}.html')
        tab.value("document.querySelector('[data-cite-copy] button').click()")
        self.assertEqual(tab.value('window.copied'), CITATION)

    @unittest.skipUnless(CHROME, 'no Chrome or Edge on this machine')
    def test_the_week_on_the_home_page_is_curled_like_the_rest(self):
        tab = self.open('index.html')
        week = tab.wait_for("document.querySelector('#cal-week li') && document.querySelector('#cal-week').textContent",
                            what='the dates near today')
        self.assertIn('Mary O’Brien - St. John’s', week)
        self.assertNotIn("'", week)

    @unittest.skipUnless(CHROME, 'no Chrome or Edge on this machine')
    def test_the_words_a_chart_writes_are_curled_like_the_rest(self):
        # The charts, the tree on a person's page and "How are two people
        # related?" write their words in the browser, after the page is curled.
        said = """(function (sel) {
            var part = document.querySelector(sel).cloneNode(true), out;
            part.querySelectorAll('script, noscript, style').forEach(function (e) { e.remove(); });
            out = [part.textContent];
            part.querySelectorAll('[aria-label], [title]').forEach(function (e) {
              out.push(e.getAttribute('aria-label') || '', e.getAttribute('title') || ''); });
            return out.join(' ').replace(/\\s+/g, ' '); })"""
        mary, thomas = boxes.MARY, boxes._pid(1)
        # The site's own name stands at the foot of a printed chart.
        foot = 'The O’Briens’ pages. Printed'
        for rel, part, *words in (
                (f'charts.html#start={thomas}&type=fan', '.chart-page', 'Mary O’Brien', foot),
                (f'charts.html#start={thomas}&type=pedigree', '.chart-page', 'Mary O’Brien', foot),
                (f'charts.html#start={mary}&type=descendants', '.chart-page', 'Thomas O’Brien', foot),
                (f'persons/{mary}.html', '.family-tree', 'Thomas O’Brien'),
                (f'related.html#a={mary}&b={thomas}', '.relate-page', 'Thomas O’Brien is Mary O’Brien’s child'),
                (f'related.html#a={mary}&b={boxes._pid(2)}', '.relate-page', 'No family tie is recorded')):
            with self.subTest(rel=rel):
                tab = self.open(rel)
                tab.wait_for(f"!!document.querySelector('{part} svg.family-chart') || /No family tie/.test(document.body.textContent)",
                             what='the drawing')
                if foot in words:
                    tab.value("window.dispatchEvent(new Event('beforeprint'))")
                text = tab.value(f"{said}('{part}')")
                for told in words:
                    self.assertIn(told, text)
                self.assertNotRegex(text, '[\'"]')

    @unittest.skipUnless(CHROME, 'no Chrome or Edge on this machine')
    def test_an_albums_button_still_finds_its_photos(self):
        tab = self.open('galleries/all.html')
        tab.wait_for("document.querySelector('[data-index]').hasAttribute('data-drawn')", what='the gallery')
        tab.value("document.querySelector('[data-filter=album] .pill:not([data-value=\"\"])').click()")
        self.assertEqual(tab.value("document.querySelectorAll('.pcards.is-wall a[data-row]').length"), 3)
        self.assertEqual(tab.value("document.querySelector('[data-filter=album] [aria-pressed=true]').textContent.trim()")[:13],
                         'O’Brien album')


class KeyFactTests(unittest.TestCase):

    def test_a_fact_joins_its_date_and_place_with_a_comma(self):
        template = (ROOT / 'tools' / 'templates' / 'person.html').read_text(encoding='utf-8')
        self.assertIn('{% if row.place %}{% if row.value %}, {% endif %}{{ row.place }}', template)


if __name__ == '__main__':
    unittest.main()
