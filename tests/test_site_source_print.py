"""
test_site_source_print.py: a record on paper (TOOLING 12 "Print styles";
docs/DESIGN.md, "Print").

What a relative gets from "Print this page" on a record, or from the
browser's own Print: each picture of the record alone on a sheet, as large as
the sheet holds, a wide one turned; then the title, the facts, the citation,
every word of the transcript and the claims from a new sheet. A record of
many pictures asks first whether to print them all. The checks print the
built page in headless Chrome and read the sheets back from the PDF.
Invented names only.
"""

import base64
import importlib.util
import io
import re
import socket
import sys
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import test_site_source_files as sf    # noqa: E402  (its record of files)
import test_site_source_viewer as sv   # noqa: E402  (its record of scans)
from _cdp import Cdp                    # noqa: E402

site, CHROME, SID, MARGARET = sv.site, sv.CHROME, sv.SID, sv.MARGARET
TITLE = 'Letter from Margaret'
LONG_TEXT = ''.join(f'Line {k} of the long letter\n' for k in range(1, 201))

# The page's window.print, replaced: what was asked for, and how many of the
# record's pictures were on the page by then.
STUB = """window.asked = []; window.print = function () {
  window.asked.push({words: document.documentElement.classList.contains('print-words'),
    here: Array.prototype.filter.call(document.querySelectorAll('.ws-item img'), function (i) {
      return i.complete && i.naturalWidth; }).length}); };"""


class _Sheets:
    def tab(self, name=f'{SID}.html', width=1050, height=900):
        cdp = Cdp(CHROME, width, height, shared=True)
        self.addCleanup(cdp.close)
        cdp.open((self.out / 'sources' / name).as_uri())
        return cdp

    def sheets(self, cdp, **paper):
        """The printed sheets: [{'text', 'pictures': [(width, height) in
        inches as drawn]}]. A turned picture gives the room it takes. The
        pictures are fetched first, as the page's button does: the browser's
        own Print does not wait for one still on its way."""
        import pypdf
        cdp.wait_for("""Array.prototype.every.call(document.querySelectorAll('main img'), function (i) {
            i.loading = 'eager'; return i.complete; })""", 30, 'the pictures to come')
        raw = base64.b64decode(cdp.send('Page.printToPDF', displayHeaderFooter=False,
                                        preferCSSPageSize=True, **paper)['data'])
        out = []
        for page in pypdf.PdfReader(io.BytesIO(raw)).pages:
            drawn = []

            def seen(op, args, cm, tm, drawn=drawn, page=page):
                if op == b'Do' and page['/Resources']['/XObject'][args[0]].get('/Subtype') == '/Image':
                    drawn.append(((abs(cm[0]) + abs(cm[2])) / 72, (abs(cm[1]) + abs(cm[3])) / 72))
            text = page.extract_text(visitor_operand_before=seen)
            out.append({'text': re.sub(r'\s+', ' ', text).strip(), 'pictures': drawn})
        return out


class _Printed(_Sheets, sv._Record):
    pass


@unittest.skipUnless(site._PIL_AVAILABLE, 'Pillow not installed')
class PrintButtonPageTests(sv._Record):
    def test_a_record_offers_the_button_and_leaves_it_out_without_script(self):
        page = self.seed(pages=2)
        self.assertRegex(page, r'<button type="button" class="ctl" data-print-record>'
                               r'<svg class="icon icon-print"[^>]*>.*?</svg>Print this page</button>')
        self.assertIn('<noscript><style>.print-page { display: none; }</style></noscript>', page)

    def test_a_record_with_no_picture_has_the_button_too_and_no_second_title(self):
        page = self.seed(pages=0)
        self.assertIn('data-print-record', page)
        self.assertNotIn('paper-head', page)
        self.assertNotIn('has-sheets', page)

    def test_only_more_than_six_pictures_ask_first(self):
        self.assertNotIn('data-print-choice', self.seed(pages=6))

    def sheet_lines(self, *roles):
        page = sv.RecordViewerRolesAndRescansTests.scans(self, list(roles))
        return re.findall(r'data-sheet="([^"]*)"', page)

    def test_the_line_under_a_picture_calls_it_what_the_screen_does(self):
        self.assertEqual(self.sheet_lines('front', 'back'),
                         [f'{TITLE} · Front · 1 of 2', f'{TITLE} · Back · 2 of 2'])

    def test_a_clippings_pictures_are_named_for_what_they_are(self):
        self.assertEqual(self.sheet_lines('clipping', 'page'),
                         [f'{TITLE} · The clipping · 1 of 2', f'{TITLE} · Full page · 2 of 2'])

    def test_plain_pages_are_counted(self):
        self.assertEqual(self.sheet_lines('page', 'page'), [f'{TITLE} · page 1 of 2', f'{TITLE} · page 2 of 2'])

    def test_a_page_the_record_numbers_otherwise_keeps_its_number(self):
        self.assertEqual(self.sheet_lines('page-3', 'page-4'),
                         [f'{TITLE} · Page 3 · 1 of 2', f'{TITLE} · Page 4 · 2 of 2'])

    def test_seven_pictures_ask_first_in_plain_words(self):
        page = self.seed(pages=7)
        self.assertIn('Print everything (7 sheets of pictures)</button>', page)
        self.assertIn('Words only</button>', page)


@unittest.skipUnless(site._PIL_AVAILABLE and CHROME and importlib.util.find_spec('pypdf'),
                     'Pillow, Chrome or pypdf is not installed')
class RecordSheetsTests(_Printed):
    def test_each_picture_has_its_own_sheet_first_and_the_words_follow(self):
        self.seed(pages=3)
        sheets = self.sheets(self.tab())
        for n, sheet in enumerate(sheets[:3], 1):
            self.assertEqual(len(sheet['pictures']), 1, sheet)
            self.assertEqual(sheet['text'], f'{TITLE} · page {n} of 3')
            width, height = sheet['pictures'][0]
            self.assertAlmostEqual(width / height, 600 / 900, delta=0.02)   # its own shape
            self.assertGreater(height, 8.8)
        self.assertGreater(len(sheets), 3)
        self.assertTrue(all(not s['pictures'] and s['text'] for s in sheets[3:]), sheets[3:])
        self.assertIn(TITLE, sheets[3]['text'])
        words = ' '.join(s['text'] for s in sheets[3:])
        for n in (1, 2, 3):
            self.assertIn(f'Line 30 of page {n}', words)

    def test_one_picture_is_not_numbered_and_no_control_prints(self):
        self.seed(pages=1, text='Dear Thomas\n')
        sheets = self.sheets(self.tab())
        self.assertEqual(len(sheets), 2)
        self.assertEqual(sheets[0]['text'], TITLE)
        self.assertNotIn('Print this page', sheets[1]['text'])
        # Title, facts, citation, words, then what it says and who it names.
        order = [sheets[1]['text'].index(w) for w in (TITLE, '1880', 'Dear Thomas', 'What this record says', 'People named')]
        self.assertEqual(order, sorted(order))
        self.assertEqual(sheets[1]['text'].count(TITLE), 1)

    def test_a_wide_picture_is_turned_and_fills_the_sheet(self):
        self.seed(pages=1, size=(1500, 1000), text=None)
        for name, paper in (('Letter', {}), ('A4', {'paperWidth': 8.27, 'paperHeight': 11.69})):
            with self.subTest(paper=name):
                sheets = self.sheets(self.tab(), **paper)
                self.assertEqual(len(sheets), 2)
                width, height = sheets[0]['pictures'][0]
                self.assertGreater(height, 8.8)          # lying flat it is 7.3 by 4.9
                self.assertGreater(height, width)
                self.assertAlmostEqual(height / width, 1.5, delta=0.02)
                self.assertEqual(sheets[1]['pictures'], [])

    def test_on_landscape_paper_a_wide_picture_is_not_turned(self):
        self.seed(pages=1, size=(1500, 1000), text=None)
        sheets = self.sheets(self.tab(), landscape=True)
        self.assertEqual(len(sheets), 2)
        width, height = sheets[0]['pictures'][0]
        self.assertGreater(width, 9)
        self.assertGreater(width, height)

    def test_a_turned_or_zoomed_viewer_prints_the_same(self):
        self.seed(pages=2)
        plain = self.sheets(self.tab())
        cdp = self.tab()
        cdp.value("document.querySelector('[data-viewer-rotate]').click()")
        cdp.value("document.querySelector('[data-viewer-zoom=\"in\"]').click()")
        cdp.frames()
        self.assertEqual(self.sheets(cdp), plain)

    def test_no_picture_no_blank_sheet_and_the_facts_keep_their_place(self):
        self.seed(pages=0, text='Dear Thomas\n')
        sheets = self.sheets(self.tab())
        self.assertEqual(len(sheets), 1, sheets)
        self.assertEqual(sheets[0]['text'].count(TITLE), 1)
        self.assertNotIn('Print this page', sheets[0]['text'])

    def test_every_word_of_a_long_transcript_prints(self):
        self.seed(pages=1, text=LONG_TEXT)
        # Sideways, on big paper or printed smaller, the paper is as wide as
        # a screen that sets the words in a box of their own beside the scan.
        for name, paper in (('upright', {}), ('sideways', {'landscape': True}), ('at 80%', {'scale': 0.8}),
                            ('A3', {'paperWidth': 11.69, 'paperHeight': 16.54})):
            with self.subTest(paper=name):
                words = ' '.join(s['text'] for s in self.sheets(self.tab(), **paper)[1:])
                self.assertEqual([k for k in range(1, 201) if f'Line {k} of the long letter' not in words], [])

    def test_no_rule_for_a_wide_screen_reaches_the_paper(self):
        self.seed(pages=1)
        cdp = self.tab()                # 1050px wide, as a sheet can be
        cdp.send('Emulation.setEmulatedMedia', media='print')
        style = lambda sel, prop: cdp.value(f"getComputedStyle(document.querySelector('{sel}')).{prop}")
        for sel, prop, want in (('.reads-scroll', 'maxHeight', 'none'), ('.reads-scroll', 'overflowY', 'visible'),
                                ('.record-hold', 'position', 'static'), ('.source-record', 'gridColumnStart', 'auto'),
                                # Firefox lets a picture run over the next where its box is held short.
                                ('.ws-stage', 'maxHeight', 'none'), ('.paper-head', 'breakBefore', 'page')):
            with self.subTest(sel=sel, prop=prop):
                self.assertEqual(style(sel, prop), want)

    def test_a_heading_stays_with_the_first_fact_under_it(self):
        self.seed(pages=1, text='Lieber Thomas\n', translation='Dear Thomas\n')
        cdp = self.tab()
        cdp.value("document.querySelector('.paper-head').insertAdjacentHTML('beforeend', '<div id=\"push\"></div>')")
        for browser in ('Chrome', 'one that ignores break-after: avoid, as Firefox does'):
            if browser != 'Chrome':
                cdp.value("document.head.insertAdjacentHTML('beforeend', '<style>h2, h3 { break-after: auto !important; }</style>')")
            for inches in (5.5, 5.75, 6, 6.25, 6.5, 6.75, 7, 7.25, 7.5):
                with self.subTest(browser=browser, pushed_down=inches):
                    cdp.value(f"document.getElementById('push').style.height = '{inches}in'")
                    sheets = self.sheets(cdp)
                    for heading, first in (('What this record says', 'Birth'), ('Translation', 'Dear Thomas')):
                        sheet, = (s['text'] for s in sheets if heading in s['text'])
                        self.assertIn(first, sheet.split(heading)[1])

    def test_the_words_and_their_translation_both_print(self):
        self.seed(pages=1, text='Lieber Thomas\n', translation='Dear Thomas\n')
        cdp = self.tab()
        for showing in ('transcript', 'translation'):
            with self.subTest(showing=showing):
                cdp.value(f"document.querySelector('[data-show-text=\"{showing}\"]').click()")
                words = ' '.join(s['text'] for s in self.sheets(cdp))
                order = [words.index(w) for w in ('Transcript', 'Lieber Thomas', 'Translation', 'Dear Thomas')]
                self.assertEqual(order, sorted(order))
                self.assertEqual(words.count('Translation'), 1)
        self.assertEqual(cdp.value("document.querySelector('[data-text-body=\"transcript\"]').offsetHeight"), 0)

    def test_the_viewer_at_full_width_prints_the_same(self):
        self.seed(pages=2)
        plain = self.sheets(self.tab())
        cdp = self.tab()
        cdp.value("document.querySelector('[data-viewer-wide]').click()")
        cdp.frames()
        self.assertEqual(self.sheets(cdp), plain)

    def test_the_page_is_put_back_after_printing(self):
        self.seed(pages=2)
        cdp = self.tab()
        order = "Array.prototype.map.call(document.querySelector('.source-frame').children, function (c) { return c.className; }).join('|')"
        before = cdp.value(order)
        cdp.value("window.dispatchEvent(new Event('beforeprint'))")
        self.assertNotEqual(cdp.value(order), before)
        cdp.value("window.dispatchEvent(new Event('beforeprint'))")   # a second, with no afterprint between
        cdp.value("window.dispatchEvent(new Event('afterprint'))")
        self.assertEqual(cdp.value(order), before)

    def test_words_only_prints_no_picture_and_the_next_print_has_them_again(self):
        self.seed(pages=7)
        cdp = self.tab()
        cdp.value(STUB)
        cdp.value("document.querySelector('[data-print-record]').click()")
        self.assertEqual(cdp.value('window.asked.length'), 0)
        self.assertTrue(cdp.value("document.querySelector('[data-print-choice]').offsetHeight > 0"))
        cdp.value("document.querySelector('[data-print-what=\"words\"]').click()")
        cdp.wait_for('window.asked.length === 1', 20, 'the print')
        self.assertTrue(cdp.value('window.asked[0].words'))
        sheets = self.sheets(cdp)
        self.assertTrue(all(not s['pictures'] and s['text'] for s in sheets), sheets)
        self.assertIn(TITLE, sheets[0]['text'])
        self.assertIn('Line 30 of page 3', ' '.join(s['text'] for s in sheets))
        # Back on the page (a key, a tap or the mouse), the browser's own
        # Print gives the whole record again.
        cdp.value("window.dispatchEvent(new KeyboardEvent('keydown', {key: 'Control'}))")
        self.assertEqual(sum(len(s['pictures']) for s in self.sheets(cdp)), 7)


@unittest.skipUnless(site._PIL_AVAILABLE and CHROME and importlib.util.find_spec('pypdf'),
                     'Pillow, Chrome or pypdf is not installed')
class RecordFilesOnPaperTests(_Sheets, sf._Files):
    """A PDF, a video or a typed letter on the owner's preview: a PDF's first
    page prints as a scan does, and nothing that only works on a screen is on
    the paper."""
    TITLE = 'Interview with Walter Hartley, 1998'
    CITED = 'Walter Hartley, interviewed 1998.'

    def printed(self, *files, wide=False):
        def drawn(src, max_px):
            from PIL import Image
            buf = io.BytesIO()
            Image.new('RGB', (1500, 1000) if wide else (900, 1200), (200, 190, 170)).save(buf, format='JPEG')
            return buf.getvalue()
        self.letter(*files)
        if any(rel.endswith('.pdf') for rel, _role in files) and wide is not None:
            self.save_pictures(drawn)
        self.build(linked=True)
        sheets = self.sheets(self.tab(f'{sf.SID}.html'))
        everything = ' '.join(s['text'] for s in sheets)
        self.assertNotRegex(everything, r'Open (the|PDF)|Print this page')
        self.assertIn(self.TITLE, everything)
        self.assertIn(self.CITED, everything)
        return sheets

    def pdf(self, name='deed'):
        return self.doc(f'{name}_{sf.SID}.pdf', sf.small_pdf())

    def test_a_pdfs_first_page_has_a_sheet_like_a_scan(self):
        first, *rest = self.printed((self.pdf(), None))
        self.assertEqual(first['text'], f'{self.TITLE} · first page of the PDF')
        (width, height), = first['pictures']
        self.assertGreater(height, 8.8)
        self.assertAlmostEqual(width / height, 0.75, delta=0.02)
        self.assertTrue(rest[0]['text'].count(self.TITLE) == 1 and self.CITED in rest[0]['text'], rest)

    def test_a_wide_first_page_is_turned(self):
        (width, height), = self.printed((self.pdf(), None), wide=True)[0]['pictures']
        self.assertGreater(height, 8.8)
        self.assertAlmostEqual(height / width, 1.5, delta=0.02)

    def test_scans_come_first_then_each_pdf_then_the_words(self):
        sheets = self.printed(
            (self.picture(f'scan_{sf.SID}.jpg'), 'page-1'), (self.pdf('will'), 'will'), (self.pdf('map'), 'map'),
            (self.doc(f'words_{sf.SID}.txt', b'Dear Thomas\n'), 'transcript'))
        self.assertEqual([s['text'] for s in sheets[:3]],
                         [self.TITLE, f'{self.TITLE} · first page of the PDF: Will',
                          f'{self.TITLE} · first page of the PDF: Map'])
        self.assertEqual([len(s['pictures']) for s in sheets[:3]], [1, 1, 1])
        self.assertIn('Dear Thomas', sheets[3]['text'])

    def test_a_pdf_with_no_picture_leaves_only_the_words(self):
        sheets = self.printed((self.pdf(), None), wide=None)
        self.assertEqual(len(sheets), 1, sheets)

    def test_a_typed_letter_leaves_only_the_words(self):
        sheets = self.printed((self.doc(f'will_{sf.SID}.docx'), None))
        self.assertEqual(len(sheets), 1, sheets)

    def test_a_video_leaves_its_name_and_no_box(self):
        film = self.recording(f'documents/interviews/film_{sf.SID}.mp4')
        self.assertEqual(len(self.printed((film, None))), 1)
        cdp = self.tab(f'{sf.SID}.html')
        cdp.send('Emulation.setEmulatedMedia', media='print')
        self.assertEqual(cdp.value("""(function () { var f = document.querySelector('.source-player'), c = getComputedStyle(f);
            return [getComputedStyle(f.querySelector('video')).display, c.borderTopWidth, c.paddingTop,
                    c.backgroundColor].join('|'); })()"""), 'none|0px|0px|rgba(0, 0, 0, 0)')
        # Beside a scan, whose sheet comes first, it is named over the words.
        sheets = self.printed((self.picture(f'scan_{sf.SID}.jpg'), 'page-1'), (film, None))
        self.assertEqual(len(sheets), 2, sheets)
        self.assertIn(f'film_{sf.SID}.mp4', sheets[1]['text'])

    def test_the_choice_counts_a_pdfs_page_too(self):
        self.letter(*[(self.picture(f'scan{n}_{sf.SID}.jpg'), f'page-{n}') for n in range(1, 7)], (self.pdf(), None))
        self.save_pictures()
        self.build(linked=True)
        self.assertIn('Print everything (7 sheets of pictures)', self.page())


@unittest.skipUnless(site._PIL_AVAILABLE and CHROME, 'Pillow or Chrome is not installed')
class PrintButtonTests(_Printed):
    def press(self, cdp, selector='[data-print-record]'):
        cdp.value(f"document.querySelector('{selector}').click()")

    def test_the_button_prints_once_every_picture_is_here(self):
        self.seed(pages=6)
        cdp = self.tab()
        cdp.value(STUB)
        self.press(cdp)
        cdp.wait_for('window.asked.length > 0', 20, 'the print')
        self.assertEqual(cdp.value('JSON.stringify(window.asked)'), '[{"words":false,"here":6}]')
        self.assertEqual(cdp.value("document.querySelector('[data-print-record]').textContent"), 'Print this page')

    def test_print_everything_prints_the_pictures(self):
        self.seed(pages=7)
        cdp = self.tab()
        cdp.value(STUB)
        self.press(cdp)
        self.press(cdp, '[data-print-what="all"]')
        cdp.wait_for('window.asked.length > 0', 20, 'the print')
        self.assertEqual(cdp.value('JSON.stringify(window.asked)'), '[{"words":false,"here":7}]')
        self.assertEqual(cdp.value("document.querySelector('[data-print-choice]').offsetHeight"), 0)

    def test_reading_the_page_does_not_fetch_the_other_pictures(self):
        page = self.seed(pages=3)
        items = re.findall(r'<div class="ws-frame"><img [^>]*>', page)
        self.assertEqual(['loading="lazy"' in i for i in items], [False, True, True])

    def test_a_missing_picture_does_not_stop_the_print(self):
        page = self.seed(pages=2)
        second = re.findall(r'<div class="ws-frame"><img src="([^"]+)"', page)[1]
        (self.out / 'sources' / second).resolve().unlink()
        cdp = self.tab()
        cdp.value(STUB)
        self.press(cdp)
        cdp.wait_for('window.asked.length > 0', 5, 'the print')
        self.assertEqual(cdp.value('window.asked[0].here'), 1)

    def test_a_picture_that_never_arrives_does_not_hold_the_print(self):
        # A server that takes the request and never answers.
        page = self.seed(pages=2)
        quiet = socket.create_server(('127.0.0.1', 0))
        held = []

        def take():
            try:
                while True:
                    held.append(quiet.accept()[0])
            except OSError:
                return
        threading.Thread(target=take, daemon=True).start()
        self.addCleanup(lambda: [s.close() for s in (quiet, *held)])
        second = re.findall(r'<div class="ws-frame"><img src="([^"]+)"', page)[1]
        (self.out / 'sources' / 'slow.html').write_text(
            page.replace(f'<img src="{second}"', f'<img src="http://127.0.0.1:{quiet.getsockname()[1]}/x.jpg"'),
            encoding='utf-8')
        cdp = self.tab('slow.html')
        cdp.value(STUB)
        self.press(cdp)
        self.press(cdp)                          # a second press while waiting adds nothing
        cdp.frames()
        self.assertEqual(cdp.value('window.asked.length'), 0)
        self.assertIn('Getting the pictures ready', cdp.value("document.querySelector('[data-print-record]').textContent"))
        cdp.wait_for('window.asked.length > 0', 15, 'the print')
        self.assertEqual(cdp.value('JSON.stringify(window.asked)'), '[{"words":false,"here":1}]')

    def test_in_a_frame_the_record_prints_not_the_page_around_it(self):
        self.seed(pages=2)
        (self.out / 'sources' / 'around.html').write_text(
            f'<!DOCTYPE html><title>around</title><iframe src="{SID}.html" width="900" height="700"></iframe>',
            encoding='utf-8')
        cdp = self.tab('around.html')
        cdp.wait_for("frames[0].document.readyState === 'complete' && !!frames[0].document.querySelector('[data-viewer-on]')",
                     20, 'the record in its frame')
        cdp.value('window.outer = 0; window.print = function () { window.outer++; };'
                  'frames[0].eval(' + repr(STUB.replace('\n', ' ')) + ')')
        cdp.value("frames[0].document.querySelector('[data-print-record]').click()")
        cdp.wait_for('frames[0].asked.length === 1', 20, 'the print')
        self.assertEqual(cdp.value('window.outer'), 0)


if __name__ == '__main__':
    unittest.main()
