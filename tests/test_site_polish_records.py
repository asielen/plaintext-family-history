"""
test_site_polish_records.py: a record's page and a photo's page, as a
relative reads them on a phone, a laptop and paper (the December 2026
whole-site audit, part B: record and photo pages).

What a relative must get:
- a printed record keeps "What this record says";
- a census transcript keeps its columns, so a birthplace never reads as
  belonging to the wrong heading;
- on a phone, what a long record says and who it names come before every
  page of its words; on a laptop the scan stays beside the words as they
  scroll;
- a recording plays at the top of its record, where a scan would show, its
  words are "What it reads" as on every record, and the people heard on it
  are named as speakers;
- a front and a back are "Front" and "Back" in the viewer, as in the photo
  workshop; Files lists only what the page does not already show;
- a record with nothing to say leaves the section out, never a bare heading;
- a photo's record leads back to the photo's page;
- on a group photo no name covers a face or another name: when they cannot
  all fit, the frames show alone and a name shows for the face tapped;
- a printed photo page starts its picture on the first sheet.

Pages are built from small invented archives (the fixtures of
test_site_source_page.py and test_site_photo_pages.py); the browser checks
run them in headless Chrome. Invented names only.
"""

import base64
import io
import json
import re
import shutil
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import test_site_source_page as sp        # noqa: E402  (record page fixtures)
import test_site_source_viewer as sv      # noqa: E402  (a record with scanned pages)
import test_site_photo_pages as tpp       # noqa: E402  (photo page fixtures)
from _cdp import Cdp                      # noqa: E402

site = sp.site
CHROME = sv.CHROME
SID = sv.SID
MARGARET = sp.MARGARET
VIEWER_JS = ROOT / 'tools' / 'templates' / 'vendor' / 'fha-viewer.js'
POPUP_JS = ROOT / 'tools' / 'templates' / 'vendor' / 'fha-popup.js'

CENSUS_TEXT = (
    '1850 UNITED STATES CENSUS\n'
    '\n'
    'State: New York    County: Washington    Town: Easton\n'
    'Enumerated 14 August 1850, page 207.\n'
    '\n'
    'Name                    Age  Sex  Occupation  Real estate  Birthplace\n'
    'Caleb C. Hartley        40   M    Farmer      1,800        Vermont\n'
    'Chastina A. Hartley     36   F                             New York\n'
    'Thomas E. Hartley       10   M                             New York\n'
    '\n'
    'The 1850 schedule names everyone in a household but does not say how they are related.\n')

COLUMNS_WITH_MARKS = (
    'Name                    Age\n'
    '[torn] C. Hartley       40\n'
    'Thomas ______           41\n'
    '**Chastina** Hartley    42\n'
    '*Ada* Hartley           43\n'
    '[00:01:05] John         44\n')
COLUMNS_IN_LINE = {'Age': 0, '40': 0, '41': 0, '42': 0, '43': 0, '44': 0}


def _css() -> str:
    return (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')


class ColumnsKeptTests(unittest.TestCase):
    """A block the transcriber lined up in columns keeps them exactly;
    prose stays prose."""

    def test_columns_lined_up_with_spaces_are_kept_as_typed(self):
        body, _ = site._transcript_to_html(CENSUS_TEXT)
        block = re.search(r'<pre class="tr-columns"[^>]*>(.*?)</pre>', body, re.S)
        self.assertIsNotNone(block, body)
        self.assertIn('Caleb C. Hartley        40   M    Farmer      1,800        Vermont', block.group(1))
        self.assertEqual(block.group(1).count('\n'), 3)
        # One line with gaps is not a table; the closing sentence is prose.
        self.assertIn('<p>State: New York    County: Washington    Town: Easton\n'
                      'Enumerated 14 August 1850, page 207.</p>', body)
        self.assertIn('<p>The 1850 schedule names everyone', body)

    def test_a_letter_is_never_set_in_columns(self):
        body, _ = site._transcript_to_html('Dear sister,\nthe wheat is in.\nYour Margaret\n')
        self.assertNotIn('tr-columns', body)

    def test_the_columns_scroll_sideways_in_one_width_and_print_whole(self):
        css = _css()
        rule = re.search(r'\.transcript pre\.tr-columns \{([^}]*)\}', css).group(1)
        for want in ('var(--font-mono)', 'white-space: pre', 'overflow-x: auto'):
            self.assertIn(want, rule)


class _Words(sv._Record):
    """A record with scanned pages, words beside them and facts."""


@unittest.skipUnless(site._PIL_AVAILABLE, 'Pillow not installed')
class RecordPageOrderTests(_Words):
    def test_files_lists_only_what_the_page_does_not_already_show(self):
        page = self.seed(pages=2)
        # The scans are in the viewer, whose Download button saves each;
        # the transcript's words are on the page.
        self.assertNotIn('>Files</h2>', page)
        self.assertNotIn('full-size-link', page)
        self.assertIn('data-viewer-download', page)
        self.assertNotIn('Transcript', page[page.index('</article>') - 400:])

    def test_the_owners_preview_keeps_every_file_by_name(self):
        self.seed(pages=2)
        out = self.root / 'linked'
        self.build(linked=True, out=out)
        page = self.page(SID, out=out)
        files = page[page.index('>Files</h2>'):]
        files = files[:files.index('</ul>')]
        for n in range(2):
            self.assertIn(f'letter-{n}_{SID}.jpg', files)
        self.assertIn(f'letter-transcript_{SID}.txt', files)

    def test_a_record_with_nothing_drawn_from_it_leaves_the_section_out(self):
        self.seed_couple()
        self.source(SID, 'Letter from Margaret', source_type='letter', date='1880')
        self.build()
        page = self.page(SID)
        self.assertNotIn('What this record says', page)
        self.assertNotIn('No claims recorded', page)

    def test_the_arrow_to_the_next_record_keeps_to_the_title(self):
        tpl = (ROOT / 'tools' / 'templates' / 'source.html').read_text(encoding='utf-8')
        self.assertIn('<span class="step-line">', tpl)
        self.assertRegex(_css(), r'\.source-step \.step-line \{ display: flex;')

    def test_short_facts_beside_the_scan_read_one_under_another(self):
        self.assertRegex(_css(), r'\.has-facts table\.claims\.says\.says-bare tbody tr \{ display: grid;')


@unittest.skipUnless(site._PIL_AVAILABLE and CHROME, 'Pillow or Chrome is not installed')
class RecordInTheBrowserTests(_Words):
    def chrome(self, width=1050, height=900, phone=False, paper=False):
        cdp = Cdp(CHROME, width, height, shared=True)   # a fresh tab of the run's one Chrome
        self.addCleanup(cdp.close)
        if phone:
            cdp.phone()
        if paper:
            cdp.paper()
        cdp.open((self.out / 'sources' / f'{SID}.html').as_uri())
        return cdp

    def test_a_printed_record_keeps_what_it_says(self):
        self.seed(pages=1)
        cdp = self.chrome(paper=True)
        got = json.loads(cdp.value("""JSON.stringify((function () {
            var t = document.querySelector('table.claims.says'), r = t.getBoundingClientRect();
            return {display: getComputedStyle(t).display, height: r.height,
                    text: t.innerText.indexOf('1845') >= 0}; }()))"""))
        self.assertNotEqual(got['display'], 'none')
        self.assertGreater(got['height'], 20)
        self.assertTrue(got['text'])

    def test_a_census_answer_stays_under_its_heading(self):
        self.seed(pages=1, text=CENSUS_TEXT)
        cdp = self.chrome()
        got = json.loads(cdp.value("""JSON.stringify((function () {
            var pre = document.querySelector('pre.tr-columns'), node = pre.firstChild, text = node.textContent;
            function left(word, from) {
                var i = text.indexOf(word, from), r = document.createRange();
                r.setStart(node, i); r.setEnd(node, i + word.length);
                return r.getBoundingClientRect().left; }
            var head = left('Birthplace', 0);
            return {head: head, vermont: left('Vermont', 0), york: left('New York', text.indexOf('Chastina'))}; }()))"""))
        self.assertAlmostEqual(got['vermont'], got['head'], delta=1)
        self.assertAlmostEqual(got['york'], got['head'], delta=1)

    def ages_out_of_line(self, cdp):
        """How many pixels each age in COLUMNS_WITH_MARKS stands beside its heading."""
        return json.loads(cdp.value("""JSON.stringify((function () {
            var walk = document.createTreeWalker(document.querySelector('pre.tr-columns'), NodeFilter.SHOW_TEXT),
                at = {}, node, m;
            while ((node = walk.nextNode())) for (var find = /Age|4\\d/g; (m = find.exec(node.textContent));) {
                var r = document.createRange();
                r.setStart(node, m.index); r.setEnd(node, m.index + m[0].length);
                at[m[0]] = r.getBoundingClientRect().left; }
            Object.keys(at).forEach(function (age) { at[age] = Math.round(at[age] - at.Age); });
            return at; }()))"""))

    def test_an_answer_after_a_mark_stays_under_its_heading(self):
        """A note, a blank, a time or a word in **bold** keeps the room it was
        typed in, or the rest of its line slides out of the column."""
        self.seed(pages=1, text=COLUMNS_WITH_MARKS)
        self.assertEqual(self.ages_out_of_line(self.chrome()), COLUMNS_IN_LINE)

    def test_a_time_between_columns_stays_on_paper(self):
        # A recording's times are links to play from, which paper leaves out elsewhere.
        RecordingTests.seed_interview(self, more='\n' + COLUMNS_WITH_MARKS)
        cdp = Cdp(CHROME, 1050, 900, shared=True)
        self.addCleanup(cdp.close)
        cdp.paper()
        cdp.open((self.root / 'linked' / 'sources' / f'{SID}.html').as_uri())
        self.assertEqual(self.ages_out_of_line(cdp), COLUMNS_IN_LINE)

    def bar_beside(self, cdp, lit, mark):
        """How many pixels wide the bar beside the first `lit` is, once it is marked as read or heard now."""
        from PIL import Image
        left, middle = json.loads(cdp.value("""JSON.stringify((function () {
            var p = document.querySelector('.transcript %s');
            p.classList.add('%s');
            p.scrollIntoView({block: 'center'});
            var r = p.getBoundingClientRect();
            return [Math.round(r.left), Math.round(r.top + r.height / 2)]; }()))""" % (lit, mark)))
        # The window as it stands: a picture of one part of the page moves the page first.
        shot = cdp.send('Page.captureScreenshot', format='png')['data']
        with Image.open(io.BytesIO(base64.b64decode(shot))) as window:
            beside = [window.convert('RGB').getpixel((x, middle)) for x in range(left - 20, left)]
        # The bar has the full accent colour; the paper and the tint next to it are far paler.
        return sum(red - blue > 100 for red, _green, blue in beside)

    def test_the_bar_beside_the_page_being_read_is_thin(self):
        self.seed(pages=2, text='## p. 1\nThe wheat is in.\n\n## p. 2\nYour brother, Thomas\n')
        self.assertEqual(self.bar_beside(self.chrome(), '.tr-page', 'is-reading'), 3)

    def test_the_bar_beside_the_words_being_heard_is_thin(self):
        RecordingTests.seed_interview(self)
        cdp = Cdp(CHROME, 1050, 900, shared=True)
        self.addCleanup(cdp.close)
        cdp.open((self.root / 'linked' / 'sources' / f'{SID}.html').as_uri())
        self.assertEqual(self.bar_beside(cdp, 'p', 'is-spoken'), 3)

    def test_on_a_phone_the_facts_come_before_twelve_pages_of_words(self):
        self.seed(pages=12, text=''.join(f'## p. {n}\n' + 'A line of the letter\n' * 40 + '\n'
                                         for n in range(1, 13)))
        cdp = self.chrome(phone=True)
        got = json.loads(cdp.value("""JSON.stringify((function () {
            function top(s) { return document.querySelector(s).getBoundingClientRect().top + scrollY; }
            return {says: top('#says'), people: top('#people-named'), words: top('.source-reads'),
                    screen: innerHeight}; }()))"""))
        self.assertLess(got['says'], got['words'])
        self.assertLess(got['people'], got['words'])
        self.assertLess(got['says'], 4 * got['screen'])

    def test_on_a_laptop_a_recordings_words_run_beside_its_player(self):
        RecordingTests.seed_interview(self, lines=80)
        cdp = Cdp(CHROME, 1050, 900, shared=True)
        self.addCleanup(cdp.close)
        cdp.open((self.root / 'linked' / 'sources' / f'{SID}.html').as_uri())
        where = """JSON.stringify((function () {
            var p = document.querySelector('.source-player').getBoundingClientRect(),
                w = document.querySelector('#transcription').getBoundingClientRect();
            return {player: [p.left, p.right, p.top, p.bottom], words: [w.left, w.top]}; }()))"""
        got = json.loads(cdp.value(where))
        # The words start beside the player, on the first screen...
        self.assertGreater(got['words'][0], got['player'][1])
        self.assertLess(got['words'][1], 900)
        # ...and the player stays in view as they are read down the page.
        cdp.value('window.scrollTo(0, 1500)')
        got = json.loads(cdp.wait_for("""(function () {
            var r = document.querySelector('.source-player').getBoundingClientRect();
            return scrollY > 1000 ? JSON.stringify({top: r.top, bottom: r.bottom}) : null; }())"""))
        self.assertGreaterEqual(got['top'], 0)
        self.assertLess(got['bottom'], 900)

    def test_on_a_laptop_the_scan_stays_beside_the_words(self):
        self.seed(pages=3, size=(700, 700))
        cdp = self.chrome(width=1050, height=900)
        cdp.value('window.scrollTo(0, 380)')
        got = json.loads(cdp.wait_for("""(function () {
            var r = document.querySelector('.source-record .ws').getBoundingClientRect();
            return scrollY > 350 ? JSON.stringify({top: r.top, bottom: r.bottom}) : null; }())"""))
        self.assertGreaterEqual(got['top'], 0)
        self.assertLess(got['top'], 40)
        # ...and it never slides over the facts under the words.
        cdp.value('window.scrollTo(0, document.documentElement.scrollHeight)')
        got = json.loads(cdp.value("""JSON.stringify((function () {
            var r = document.querySelector('.source-record .ws').getBoundingClientRect(),
                f = document.querySelector('.source-facts').getBoundingClientRect();
            return {scan: r.bottom, facts: f.top}; }()))"""))
        self.assertLessEqual(got['scan'], got['facts'])


class RecordingTests(sp._SourcePage):
    """An interview: the player where a scan would show, the words under one
    name, the speakers named as speakers."""

    def seed_interview(self, lines=0, more=''):
        self.seed_couple()
        self.source(SID, 'Talk with Margaret', source_type='interview', date='1960',
                    extra=f'speakers: [{MARGARET}]')
        self.birth('c-eeeeeeeeee', SID, MARGARET, '1845')
        self.file(SID, f'documents/interviews/talk_{SID}.mp3', 'recording')
        more += ''.join(f'\n[{2 + n // 60:02d}:{n % 60:02d}] We kept the cows on the north field that year.\n'
                        for n in range(lines))
        self.file(SID, f'documents/interviews/talk-transcript_{SID}.txt', 'transcript',
                  text='[00:01:05] We moved to Fairview.\n[01:10] The farm was small.\n' + more)
        out = self.root / 'linked'   # the owner's preview plays every recording
        self.build(linked=True, out=out)
        return self.page(SID, out=out)

    def test_the_player_is_where_the_scan_would_be(self):
        page = self.seed_interview()
        record = page[page.index('class="source-record"'):page.index('id="says"')]
        self.assertIn('<audio id="rec-1"', record)
        # The owner's preview lists the recording by its file name, as a
        # link: one player on the page.
        files = page[page.index('>Files</h2>'):]
        self.assertIn(f'talk_{SID}.mp3', files[:files.index('</ul>')])
        self.assertEqual(page.count('<audio '), 1)
        self.assertIn('href="#transcription"', record)

    def test_the_words_are_what_it_reads_as_on_every_record(self):
        page = self.seed_interview()
        self.assertIn('>What it reads</h2>', page)
        self.assertNotIn('>Transcription</h2>', page)

    def test_the_people_heard_are_speakers(self):
        page = self.seed_interview()
        named = page[page.index('id="people-named"'):]
        named = named[:named.index('</ul>')]
        self.assertIn('Speaker', named)


@unittest.skipUnless(tpp._PIL, 'Pillow not installed')
class PhotoRecordTests(tpp._PhotoPages):
    def test_a_photos_record_leads_back_to_the_photo(self):
        page = self.page(f'sources/{tpp.PORCH}.html')
        href = '../photos/' + site.photo_page_name('g-porch')
        self.assertIn(f'<p class="record-photo-link"><a href="{href}">See the photo’s page</a></p>', page)
        self.assertTrue((self.out / 'photos' / site.photo_page_name('g-porch')).is_file())

    def test_without_script_each_version_line_says_which_version(self):
        page = self.photo_page('g-family')
        self.assertIn('<p class="insp-what" data-viewer-for="3"><span class="insp-of">Back: </span>', page)


# Eight faces in a row, nobody the archive can name: their names cannot all
# sit on a phone without covering one another.
CROWD = {**tpp.FILES,
         'crowd.jpg': ('g-crowd', 1, None, '', None, [tpp.MARK], [tpp.THOMAS],
                       [(f'Guest {n}', 'Face', {'X': 0.08 + n * 0.12, 'Y': 0.4, 'W': 0.09, 'H': 0.15})
                        for n in range(8)]),
         # Two faces side by side: their names would touch on a phone, not
         # on a laptop.
         'pair.jpg': ('g-pair', 1, None, '', None, [tpp.MARK], [tpp.THOMAS],
                      [('Thomas Hartley', 'Face', {'X': 0.4, 'Y': 0.4, 'W': 0.12, 'H': 0.2}),
                       ('Mystery Guest', 'Face', {'X': 0.6, 'Y': 0.4, 'W': 0.12, 'H': 0.2})]),
         # A cabinet card, twice as tall as wide, as most portraits are.
         'tall.jpg': ('g-tall', 1, None, 'A cabinet card', None, [tpp.MARK], [tpp.THOMAS], [])}


@unittest.skipUnless(tpp._PIL, 'Pillow not installed')
class CrowdedFacesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.root = Path(cls._tmp.name)
        tpp._make_archive(cls.root, tpp._PhotoPages.site_yaml, files=CROWD)
        import os
        from PIL import Image
        tall = cls.root / 'photos' / 'tall.jpg'
        stamp = tall.stat()
        Image.new('RGB', (600, 1200), (90, 80, 70)).save(tall)
        os.utime(tall, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))   # the catalog stays fresh
        cls.out = cls.root / '.cache' / 'site'
        builder = tpp.site_mod._SiteBuilder   # the module the photo fixture builds with
        real = builder._person_row

        def born_row(self, pid, page_dir):
            row = real(self, pid, page_dir)
            if row is not None:
                row = {**row, 'line': 'born in Springfield', 'years': 'born 1828'}
            return row
        with unittest.mock.patch.object(builder, '_person_row', born_row):
            tpp._build(cls.root, cls.out)

    def url(self, key):
        return (self.out / 'photos' / site.photo_page_name(key)).as_uri()

    def html(self, key):
        return (self.out / 'photos' / site.photo_page_name(key)).read_text(encoding='utf-8')

    def test_the_build_marks_a_crowd_for_a_page_without_script(self):
        self.assertIn('class="ws-item faces-crowded-small"', self.html('g-crowd'))

    def test_without_script_a_pair_hides_its_names_on_a_phone_only(self):
        self.assertIn('class="ws-item faces-crowded-small"', self.html('g-pair'))
        shown = """Array.prototype.filter.call(document.querySelectorAll('.ws-item:not([hidden]) .face-name'),
                     function (n) { return getComputedStyle(n).visibility === 'visible'; }).length"""
        for phone, want in ((False, 2), (True, 0)):
            with self.subTest(phone=phone):
                if not CHROME:
                    self.skipTest('Chrome is not installed')
                cdp = Cdp(CHROME, 1440, 1000, shared=True)
                self.addCleanup(cdp.close)
                if phone:
                    cdp.phone()
                cdp.send('Emulation.setScriptExecutionDisabled', value=True)
                cdp.open(self.url('g-pair'))
                self.assertEqual(cdp.value(shown), want)

    def test_the_rule_reads_the_faces_as_a_phone_draws_them(self):
        far = [{'left': 5, 'top': 10, 'width': 10, 'height': 10, 'label': 'Ann Cole'},
               {'left': 70, 'top': 60, 'width': 10, 'height': 10, 'label': 'Ruth Cole'}]
        near = [{'left': 30, 'top': 30, 'width': 8, 'height': 10, 'label': 'Abel Bradford'},
                {'left': 40, 'top': 30, 'width': 8, 'height': 10, 'label': 'Bertha Bradford'}]
        self.assertFalse(site._face_names_crowd(far, (400, 300)))
        self.assertTrue(site._face_names_crowd(near, (400, 300)))
        self.assertFalse(site._face_names_crowd(near[:1], (400, 300)))

    def test_the_inspector_says_born_once(self):
        page = self.html('g-family')
        people = page[page.index('insp-people'):page.index('</ul>', page.index('insp-people'))]
        self.assertIn('<small>born 1828 in Springfield</small>', people)
        self.assertNotIn('<span class="prow-years">born 1828</span>', people)

    @unittest.skipUnless(CHROME, 'Chrome is not installed')
    def test_on_a_phone_no_name_covers_a_face_or_another_name(self):
        cdp = Cdp(CHROME, shared=True)
        self.addCleanup(cdp.close)
        cdp.phone()
        cdp.open(self.url('g-crowd'))
        visible = """Array.prototype.filter.call(document.querySelectorAll('.ws-item:not([hidden]) .face-name'),
                       function (n) { return getComputedStyle(n).visibility === 'visible'; })"""
        got = json.loads(cdp.value('JSON.stringify({crowded: document.querySelector(".ws-item").classList'
                                   '.contains("faces-crowded"), shown: ' + visible + '.length,'
                                   ' hint: (document.querySelector(".ws-hint") || {}).textContent})'))
        self.assertEqual(got, {'crowded': True, 'shown': 0, 'hint': 'Tap a face to see the name'})
        # A tap on a face shows its name and lights its line in the list.
        cdp.value("document.querySelectorAll('.face-box')[3].click()")
        got = json.loads(cdp.value('JSON.stringify({shown: ' + visible + '.map(function (n) {'
                                   ' return n.textContent; }), lit: document.querySelectorAll('
                                   '".photo-people .prow.is-picked").length})'))
        self.assertEqual(got['shown'], ['Not identified'])
        self.assertEqual(got['lit'], 1)

    @unittest.skipUnless(CHROME, 'Chrome is not installed')
    def test_where_the_names_fit_they_all_show(self):
        cdp = Cdp(CHROME, 1440, 1000, shared=True)
        self.addCleanup(cdp.close)
        cdp.open(self.url('g-family'))
        got = cdp.value("""Array.prototype.every.call(document.querySelectorAll('.ws-item:not([hidden]) .face-name'),
                             function (n) { return getComputedStyle(n).visibility === 'visible'; })""")
        self.assertTrue(got)
        self.assertFalse(cdp.value("document.querySelector('.ws-item').classList.contains('faces-crowded')"))

    @unittest.skipUnless(CHROME, 'Chrome is not installed')
    def test_a_printed_photo_starts_on_the_first_sheet(self):
        cdp = Cdp(CHROME, 816, 1056, shared=True)   # a Letter sheet at 96 to the inch
        self.addCleanup(cdp.close)
        cdp.paper()
        cdp.open(self.url('g-tall'))
        bottom = cdp.value("document.querySelector('.ws-item:not([hidden]) img').getBoundingClientRect().bottom")
        # The sheet's room under its 1.5cm margins, about 943 px; the site's
        # name and the title sit above the picture.
        self.assertLess(bottom, 11 * 96 - 2 * 57)


@unittest.skipUnless(shutil.which('node'), 'node is not installed')
class ViewerScriptTests(unittest.TestCase):
    def node(self, script):
        import subprocess
        r = subprocess.run(['node', '-e', 'const p = require(process.argv[1]);' + script, str(VIEWER_JS)],
                           capture_output=True, text=True, encoding='utf-8', check=True)
        return json.loads(r.stdout)

    def test_names_that_cannot_all_fit_are_called_crowded(self):
        got = self.node('const row = [0, 1, 2, 3, 4, 5].map(n => ({x: 10 + n * 30, y: 100, w: 20, h: 20, lw: 90, lh: 16}));'
                        'const two = [{x: 10, y: 10, w: 20, h: 20, lw: 60, lh: 16},'
                        '             {x: 250, y: 200, w: 20, h: 20, lw: 60, lh: 16}];'
                        'console.log(JSON.stringify([p.crowded(p.placeLabels(row, 300, 300)),'
                        ' p.crowded(p.placeLabels(two, 300, 300))]));')
        self.assertEqual(got, [True, False])

    def test_long_names_step_aside_or_take_two_lines_before_hiding(self):
        # Eight faces in three staggered rows on a laptop, long names among
        # them: each finds a place that covers no face and no other name.
        got = self.node(
            'const at = [[20,75],[82,122],[144,168],[207,75],[269,122],[331,168],[393,75],[456,122]];'
            'const len = [13, 21, 14, 14, 13, 36, 21, 19];'
            'const f = at.map((q, i) => { const lw = len[i] * 7 + 8;'
            '  return {x: q[0], y: q[1], w: 54, h: 48, lw: lw, lh: 18, wrapped: {lw: Math.max(112, lw / 2 + 20), lh: 36}}; });'
            'const out = p.placeLabels(f, 585, 391);'
            'console.log(JSON.stringify([p.crowded(out), out.some(o => o.wrap)]));')
        self.assertEqual(got, [False, True])


class PopupTabOrderTests(unittest.TestCase):
    def test_the_edge_arrows_are_not_a_second_tab_stop(self):
        js = POPUP_JS.read_text(encoding='utf-8')
        self.assertRegex(js, r"\[back, fwd\]\.forEach\(function \(b\) \{ b\.tabIndex = -1;")
        self.assertIn('n.tabIndex < 0', js)


if __name__ == '__main__':
    unittest.main()
