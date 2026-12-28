"""
test_site_source_viewer.py: a record's scan on the shared viewer, and the
record's words read beside it (TOOLING 12, "Source"; docs/DESIGN.md,
"Viewer").

What a relative sees on a record with a scan and a typed text: the scan on a
dark table with its tools (zoom, fit, full size, rotate), arrows and a strip
of the pages, the page being read named ("Page 2 of 3"); the words ("What it
reads") at the right of the scan on a laptop and under it on a phone; turning
a page moves the words to that page's part, and reading down the words turns
the page. The zoom stays as the pages turn, a sideways ledger stays turned,
and a reload or a link opens the same page (`#page-2`). Without script the
first page shows, the strip is links to every page and all the words are
there. On paper every page prints, upright, with the words in full.

The page-level checks build a small archive the way tests/test_site_source_page.py
does; the browser checks run the built page in headless Chrome. Invented
names only.
"""

import json
import re
import shutil
import subprocess
import sys
import time
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import test_site_source_page as sp   # noqa: E402  (its fixture helpers)
import test_site_photo_pages as tpp  # noqa: E402  (a photo page to check the shared parts against)
from _cdp import Cdp, dump_dom       # noqa: E402  (a real phone, paper, and one Chrome for the run)

site = sp.site
MARGARET = sp.MARGARET
VIEWER_JS = ROOT / 'tools' / 'templates' / 'vendor' / 'fha-viewer.js'
SOURCE_JS = ROOT / 'tools' / 'templates' / 'vendor' / 'fha-source.js'
CHROME = next((c for c in (shutil.which('chrome'), shutil.which('google-chrome'), shutil.which('chromium'),
                           r'C:\Program Files\Google\Chrome\Application\chrome.exe')
               if c and Path(c).is_file()), None)
SID = 's-eeeeeeeeee'

# Three pages, a screenful of words under each: enough that the words box
# scrolls and each page's part is a long way from the next.
THREE_PAGES = ''.join(f'## p. {n}\n' + ''.join(f'Line {k} of page {n}\n' for k in range(1, 31)) + '\n'
                      for n in (1, 2, 3))


@unittest.skipUnless(shutil.which('node'), 'node is not installed')
class ViewerScriptTests(unittest.TestCase):
    """The pure parts of vendor/fha-viewer.js the record's page relies on."""

    def node(self, expr):
        script = 'const v = require(process.argv[1]); console.log(JSON.stringify(' + expr + '));'
        r = subprocess.run(['node', '-e', script, str(VIEWER_JS)], capture_output=True, text=True,
                           encoding='utf-8', check=True)
        return json.loads(r.stdout)

    def test_the_chip_for_a_records_pages_does_not_say_page_twice(self):
        self.assertEqual(self.node('[v.chipText("Page 2", 2, 5), v.chipText("Back", 3, 3), '
                                   'v.chipText("Page 1", 2, 5)]'),
                         ['Page 2 of 5', 'Back · 3 of 3', 'Page 1 · 2 of 5'])

    def test_a_download_name_is_readable_with_the_files_own_extension(self):
        self.assertEqual(self.node('[v.downloadName("Page 2 of Letter: from/Margaret", "../media/s-e/ab12.JPG?x=1"), '
                                   'v.downloadName("  ..  ", "a.jpg"), v.downloadName("Clipping", "scan"), '
                                   'v.downloadName("", "a.tif")]'),
                         ['Page 2 of Letter from Margaret.jpg', '', 'Clipping', ''])

    def test_the_address_remembers_the_page_and_its_turn(self):
        self.assertEqual(self.node('[v.hashFor(1, 0), v.hashFor(2, 0), v.hashFor(3, 1), v.hashFor(1, 2), '
                                   'v.hashFor(2, 5)]'),
                         ['', '#page-2', '#page-3-turn-1', '#page-1-turn-2', '#page-2-turn-1'])

    def test_an_address_is_read_back_within_the_pages_there_are(self):
        self.assertEqual(self.node('[v.readHash("#page-2", 3), v.readHash("#page-9", 3), '
                                   'v.readHash("#page-2-turn-3", 3), v.readHash("#transcription", 3), '
                                   'v.readHash("", 3), v.readHash("#page-0", 3), v.readHash("#page-2-turn-4", 3)]'),
                         [{'at': 2, 'turn': 0}, {'at': 3, 'turn': 0}, {'at': 2, 'turn': 3}, None, None,
                          {'at': 1, 'turn': 0}, None])


class _Record(sp._SourcePage):
    def seed(self, pages=3, text=THREE_PAGES, size=(600, 900), copies=None, translation=None):
        from PIL import Image
        self.seed_couple()
        self.source(SID, 'Letter from Margaret', source_type='letter', date='1880')
        self.birth('c-eeeeeeeeee', SID, MARGARET, '1845')
        for n in range(pages):
            rel = f'documents/letters/letter-{n}_{SID}.jpg'
            img = self.root / rel
            img.parent.mkdir(parents=True, exist_ok=True)
            Image.new('RGB', size, (40 * n + 60, 120, 150 - 30 * n)).save(img)
            self.conn.execute('INSERT INTO source_files(source_id, path, role, copy) VALUES (?,?,?,?)',
                              (SID, rel, 'page', (copies or [None] * pages)[n]))
        if text is not None:
            self.file(SID, f'documents/letters/letter-transcript_{SID}.txt', 'transcript', text=text)
        if translation:
            self.file(SID, f'documents/letters/letter-translation_{SID}.txt', 'translation', text=translation)
        self.build()
        return self.page(SID)


@unittest.skipUnless(site._PIL_AVAILABLE, 'Pillow not installed')
class RecordViewerPageTests(_Record):
    """The built page: the shared viewer's parts, in order, with every
    picture sized so nothing moves while it loads."""

    def test_the_record_is_the_shared_viewer_with_its_remembering_options(self):
        page = self.seed()
        root = re.search(r'<div class="ws"[^>]*>', page).group(0)
        for attr in ('data-viewer', 'data-viewer-noun="page"', 'data-viewer-keep-zoom',
                     'data-viewer-keep-turn', 'data-viewer-remember'):
            self.assertIn(attr, root)
        self.assertIn('data-viewer-stage', page)
        self.assertIn('data-viewer-rotate', page)
        self.assertIn('data-viewer-zoom="fit"', page)
        self.assertIn('data-viewer-step="1"', page)
        self.assertRegex(page, r'aria-label="Next page"')
        self.assertIn('<p class="ws-chip" data-viewer-chip aria-live="polite">Page 1 of 3</p>', page)
        # The viewer's script comes first, so the page's own can ask it for the scan.
        self.assertLess(page.index('vendor/fha-viewer.js'), page.index('vendor/fha-source.js'))

    def test_no_second_viewer_is_left_on_the_page(self):
        page = self.seed()
        for old in ('data-scan-view', 'data-scan-img', 'data-scan-page', 'data-scan-tools', 'scan-view',
                    'scan-tools', 'data-zoom', 'data-page-step', 'Read alongside', 'source-scan'):
            self.assertNotIn(old, page)
        js = SOURCE_JS.read_text(encoding='utf-8')
        for old in ('turnedFit', 'nextTurn', 'arrowTurns', 'data-scan-view', 'data-alongside', 'is-alongside'):
            self.assertNotIn(old, js)

    def test_every_picture_has_its_size_so_nothing_jumps_while_it_loads(self):
        page = self.seed()
        stage = page[page.index('data-viewer-stage'):page.index('class="ws-film"')]
        imgs = re.findall(r'<img [^>]*>', stage)
        self.assertEqual(len(imgs), 3)
        for img in imgs:
            self.assertIn('width="600" height="900"', img)
        self.assertIn('style="--ar: 600 / 900"', stage)
        # The small pictures of the strip are sized too, and wait to be scrolled to.
        film = page[page.index('class="ws-film"'):]
        film = film[:film.index('</ol>')]
        for img in re.findall(r'<img [^>]*>', film):
            self.assertIn('width="64" height="48"', img)
            self.assertIn('loading="lazy"', img)

    def test_without_script_the_first_page_shows_and_every_page_is_a_plain_link(self):
        page = self.seed()
        stage = page[page.index('data-viewer-stage'):page.index('class="ws-film"')]
        self.assertEqual(len(re.findall(r'data-viewer-item="\d"', stage)), 3)
        # Only the first is shown; the rest wait for script (hidden), and the
        # strip links to each picture itself.
        items = re.findall(r'<figure class="ws-item"[^>]*>', stage)
        self.assertEqual([' hidden' in i for i in items], [False, True, True])
        film = page[page.index('class="ws-film"'):]
        links = re.findall(r'<a href="([^"]+\.jpg)" data-viewer-show="(\d)"', film)
        self.assertEqual([n for _, n in links], ['1', '2', '3'])
        self.assertEqual(len({h for h, _ in links}), 3)
        # The tools stand in a strip above the picture, never over it.
        self.assertLess(page.index('class="ws-bar"'), page.index('class="ws-tools"'))
        self.assertLess(page.index('data-viewer-download'), page.index('class="ws-stage"'))
        # The tools that need script are hidden until it runs; full size is a link.
        self.assertRegex(page, r'data-viewer-zoom="in" hidden>')
        self.assertRegex(page, r'<a class="ib ib-dark" href="[^"]+\.jpg"[^>]*data-viewer-download="">')
        # All the words are in the page, whether or not script runs.
        for n in (1, 2, 3):
            self.assertIn(f'Line 30 of page {n}', page)

    def test_the_last_tools_are_full_width_and_a_download_that_says_what_it_is(self):
        page = self.seed()
        tools = page[page.index('class="ws-tools"'):page.index('</div>', page.index('class="ws-tools"'))]
        # Full width needs script, so it starts hidden, off, and says what pressing does.
        wide = re.search(r'<button [^>]*data-viewer-wide[^>]*>', tools).group(0)
        for part in ('aria-pressed="false"', 'aria-label="Full width"', 'title="Make the viewer full width"', ' hidden'):
            self.assertIn(part, wide)
        # Download is a plain link with the download attribute to the first page's original.
        link = re.search(r'<a [^>]*data-viewer-download[^>]*>', tools).group(0)
        self.assertRegex(link, r' download[ >]')
        self.assertIn('aria-label="Download this picture"', link)
        self.assertNotIn('target=', link)
        first = re.search(r'href="([^"]+)"', link).group(1)
        film = re.findall(r'<a href="([^"]+)" data-viewer-show="(\d)"', page)
        self.assertEqual(first, dict((n, h) for h, n in film)['1'])   # the first page's file
        self.assertLess(tools.index('data-viewer-wide'), tools.index('data-viewer-download'))
        # The old "open at full size" button is gone.
        self.assertNotIn('data-viewer-full', page)
        self.assertNotIn('Open the picture at full size', page)

    def test_a_page_the_record_names_is_the_caption_under_the_table(self):
        page = self.seed(copies=['p2055', 'p2056', 'p2057'],
                         text='## p. 2055\nOne\n\n## p. 2056\nTwo\n\n## p. 2057\nThree\n')
        cap = page[page.index('class="ws-caption"'):]
        self.assertIn('<p data-viewer-for="2">Page, copy p2056</p>', cap)

    def test_one_page_has_no_strip_arrows_or_chip(self):
        page = self.seed(pages=1)
        self.assertNotIn('class="ws-film"', page)
        self.assertNotIn('data-viewer-step', page)
        self.assertNotIn('data-viewer-chip', page)
        self.assertIn('data-viewer-rotate', page)

    def test_the_words_follow_the_scan_in_the_page_and_name_each_page(self):
        page = self.seed()
        self.assertLess(page.index('class="source-record"'), page.index('class="section section-transcription source-reads"'))
        self.assertEqual(len(re.findall(r'data-scan-goto="\d"', page)), 3)
        self.assertRegex(page, r'<div class="reads-scroll" data-reads-scroll tabindex="0" role="region" '
                               r'aria-label="Transcript">')

    def test_a_record_with_no_scan_has_no_viewer(self):
        self.seed_couple()
        self.source(SID, 'Letter from Margaret', source_type='letter', date='1880')
        self.birth('c-eeeeeeeeee', SID, MARGARET, '1845')
        self.build()
        self.assertNotIn('data-viewer', self.page(SID))


@unittest.skipUnless(site._PIL_AVAILABLE, 'Pillow not installed')
class RecordViewerRolesAndRescansTests(_Record):
    """A captured clipping opens on the clipping and names each picture for
    what it is (#859); a scanned manuscript counts its pages, not its
    rescans and format copies (#870)."""

    def scans(self, roles, text=None, missing=(), withheld=()):
        """One picture per role, in the order given (a role may be a pair of
        (role, is_primary)); returns the built page."""
        from PIL import Image
        self.seed_couple()
        self.source(SID, 'Letter from Margaret', source_type='letter', date='1880')
        self.birth('c-eeeeeeeeee', SID, MARGARET, '1845')
        for n, role in enumerate(roles):
            primary = 0
            if isinstance(role, tuple):
                role, primary = role
            rel = f'documents/letters/letter-{n}-{role}_{SID}.jpg'
            img = self.root / rel
            img.parent.mkdir(parents=True, exist_ok=True)
            if role not in missing:
                Image.new('RGB', (600, 900), (30 + 20 * n, 120, 150)).save(img)
            self.conn.execute('INSERT INTO source_files(source_id, path, role, is_primary) VALUES (?,?,?,?)',
                              (SID, rel, role, primary))
        if text:
            self.file(SID, f'documents/letters/letter-transcript_{SID}.txt', 'transcript', text=text)
        real = site._SiteBuilder._source_file_withheld
        with unittest.mock.patch.object(
                site._SiteBuilder, '_source_file_withheld',
                lambda this, path: any(f'-{w}_' in path for w in withheld) or real(this, path)):
            self.build()
        return self.page(SID)

    def labels(self, page):
        if 'class="ws-film"' not in page:
            return []
        film = page[page.index('class="ws-film"'):]
        return re.findall(r'<span class="ws-film-label">([^<]*)</span>', film[:film.index('</ol>')])

    def test_a_clipping_opens_on_the_clipping_and_every_picture_is_named_for_what_it_is(self):
        # The capture marks the annotated composite as the main image and lists it first.
        page = self.scans([('annotated', 1), 'clipping', 'page'])
        self.assertEqual(self.labels(page), ['The clipping', 'Where it sits on the page', 'Full page'])
        self.assertIn('data-viewer-chip aria-live="polite">The clipping · 1 of 3</p>', page)
        self.assertNotIn('Page 1 of 3', page)
        # The picture shown first is the clipping's own file.
        first = re.search(r'<figure class="ws-item"[^>]*data-label="The clipping"[^>]*>\s*<div class="ws-frame"><img src="([^"]+)"', page)
        self.assertIsNotNone(first)
        self.assertEqual(re.search(r'href="([^"]+)" data-viewer-show="1"', page).group(1), first.group(1))

    def test_pages_of_a_record_with_no_clipping_keep_their_page_numbers(self):
        page = self.scans(['page', 'page', 'page'])
        self.assertEqual(self.labels(page), ['Page 1', 'Page 2', 'Page 3'])
        self.assertIn('>Page 1 of 3</p>', page)

    def test_rescans_and_format_copies_sit_behind_other_scans_of_their_page(self):
        page = self.scans(['page-1', 'page-2', 'page-2-rescan-a', 'page-2-jpg-copy',
                           'page-3', 'page-3-copy-b-jpg-copy'])
        self.assertEqual(self.labels(page), ['Page 1', 'Page 2', 'Page 3'])
        self.assertIn('>Page 1 of 3</p>', page)
        self.assertEqual(len(re.findall(r'data-viewer-item="\d"', page)), 3)
        # Page 2's control lists its two other scans, page 3's its one; page 1 has none.
        controls = re.findall(r'<details class="ws-others" data-viewer-for="(\d)">(.*?)</details>', page, re.S)
        self.assertEqual([(n, len(re.findall(r'<a ', body))) for n, body in controls], [('2', 2), ('3', 1)])
        self.assertIn('Other scans of this page', controls[0][1])
        # A rescan is not listed again under Files.
        self.assertEqual(page.count('Page 2 rescan a'), 1)
        self.assertEqual(page.count('Page 3 copy b jpg copy'), 1)

    def test_a_rescan_is_not_the_page_shown_when_a_plain_scan_exists(self):
        # The rescan is listed first; the page still opens on the plain scan.
        page = self.scans(['page-1-rescan-a', 'page-1'])
        self.assertEqual(self.labels(page), [])   # one picture: no strip
        self.assertIn('data-viewer-item="1"', page)
        self.assertNotIn('data-viewer-item="2"', page)
        others = re.search(r'<details class="ws-others"[^>]*>(.*?)</details>', page, re.S).group(1)
        self.assertIn('Page 1 rescan a', others)
        self.assertEqual(len(re.findall(r'<a ', others)), 1)

    def test_two_pictures_of_one_kind_never_share_a_name(self):
        page = self.scans(['clipping', 'clipping', 'page'])
        self.assertEqual(self.labels(page), ['The clipping, part 1', 'The clipping, part 2', 'Full page'])

    def test_two_full_pages_are_numbered(self):
        page = self.scans([('page', 1), 'clipping', 'page'])
        self.assertEqual(self.labels(page), ['The clipping', 'Full page 1', 'Full page 2'])

    def test_pages_are_ordered_and_named_by_the_number_in_their_role(self):
        page = self.scans(['page-1', 'page-10-jpg-copy', 'page-10', 'page-2'])
        self.assertEqual(self.labels(page), ['Page 1', 'Page 2', 'Page 10'])
        self.assertEqual(page.count('Page 10 jpg copy'), 1)   # behind "Other scans", not a page

    def test_the_main_image_the_owner_chose_is_still_the_page_it_opens_on(self):
        page = self.scans(['page-1', 'page-2', ('page-3', 1)])
        self.assertEqual(self.labels(page), ['Page 3', 'Page 1', 'Page 2'])
        self.assertIn('data-viewer-chip aria-live="polite">Page 3 · 1 of 3</p>', page)

    def test_the_picture_a_list_shows_is_the_page_the_viewer_opens_on(self):
        from PIL import Image
        page = self.scans(['page-2', 'page-1'])   # page-1 is the second file: red 50
        opens = re.search(r'<img src="([^"]+)"', page[page.index('data-viewer-item="1"'):]).group(1)
        index = ((self.out / 'sources.html').read_text(encoding='utf-8')
                 + (self.out / 'data' / 'sources-data.js').read_text(encoding='utf-8'))
        listed = re.search(r'(media/thumbs/[^"\'\\ ]+\.\w+)', index)
        self.assertIsNotNone(listed)

        def red(href):
            return Image.open((self.out / 'sources' / href).resolve()).convert('RGB').getpixel((5, 5))[0]
        self.assertAlmostEqual(red('../' + listed.group(1)), red(opens), delta=6)
        self.assertAlmostEqual(red(opens), 50, delta=6)

    def _list_thumb_red(self):
        from PIL import Image
        index = ((self.out / 'sources.html').read_text(encoding='utf-8')
                 + (self.out / 'data' / 'sources-data.js').read_text(encoding='utf-8'))
        listed = re.search(r'(media/thumbs/[^"\'\\ ]+\.\w+)', index)
        self.assertIsNotNone(listed)
        return Image.open((self.out / 'sources' / '..' / listed.group(1)).resolve()).convert('RGB').getpixel((5, 5))[0]

    def test_a_missing_scan_does_not_change_the_page_the_list_shows(self):
        # page-1 is the second file (red 50); the unnumbered note is missing on disk.
        self.scans(['page-2', 'page-1', 'note'], missing=('note',))
        self.assertAlmostEqual(self._list_thumb_red(), 50, delta=6)

    def test_a_held_back_scan_does_not_change_the_page_the_list_shows(self):
        self.scans(['page-2', 'page-1', 'note'], withheld=('note',))
        self.assertAlmostEqual(self._list_thumb_red(), 50, delta=6)

    def test_a_format_copy_with_no_original_page_is_one_page_not_two(self):
        page = self.scans(['page-1', 'page-2-jpg-copy', 'page-2-rescan-b'])
        self.assertEqual(self.labels(page), ['Page 1', 'Page 2'])


@unittest.skipUnless(site._PIL_AVAILABLE and CHROME, 'Pillow or Chrome is not installed')
class RecordViewerBrowserTests(_Record):
    """The built page run in headless Chrome. Each probe is a list of steps
    (functions of the page) run a moment apart; the last calls `done(value)`."""

    PROBE = '''
<script>
(function () {
  var steps = STEPS, out = null;
  function q(s) { return document.querySelector(s); }
  function qa(s) { return Array.prototype.slice.call(document.querySelectorAll(s)); }
  function done(o) {
    if (o && typeof o === 'object' && capped) o.settleCapped = true;
    document.body.setAttribute('data-out', JSON.stringify(o));
  }
  var capped = false;
  // A step that throws ends the probe at once, with what went wrong.
  function fail(e) { document.body.setAttribute('data-out', JSON.stringify({probeError: String(e && e.stack || e)})); }
  window.addEventListener('error', function (ev) { fail(ev.error || ev.message); });
  function chip() { var c = q('[data-viewer-chip]'); return c ? c.textContent : null; }
  function reading() { return qa('.tr-page').map(function (h) { return h.classList.contains('is-reading'); }); }
  // How tall the picture's stage is and where the words after it start.
  function room() {
    var stage = q('[data-viewer-stage]'), after = q('.ws-table').getBoundingClientRect();
    return {stage: stage.offsetHeight, bottom: Math.round(after.bottom + scrollY)};
  }
  var early = room();
  var steps0 = history.length;
  window.early = early;
  var i = 0;
  function next() {
    if (i >= steps.length) return;
    try { steps[i++](); } catch (e) { fail(e); return; }
    settle(next);
  }
  // Ready for the next step once the last one has played out: a moment has
  // passed, every picture on show has arrived, nothing is animating and
  // nothing is still scrolling (the page's own smooth scrolls included).
  function where() {
    return [scrollX, scrollY].concat(qa('[data-reads-scroll], [data-viewer-viewport], .ws-film').map(function (b) {
      return b.scrollTop + ',' + b.scrollLeft; })).join(' ');
  }
  function settle(then) {
    var start = Date.now(), last = where(), still = 0;
    (function wait() {
      var now = where();
      still = now === last ? still + 1 : 0;
      last = now;
      var late = qa('img').some(function (m) {
        var r = m.getBoundingClientRect();
        return m.offsetParent && !m.complete && r.bottom > 0 && r.right > 0 && r.top < innerHeight && r.left < innerWidth;
      }) || (document.getAnimations && document.getAnimations().length > 0);
      if (Date.now() - start > 30000) { capped = true; then(); }
      else if (Date.now() - start >= 150 && !late && still >= 4) then();
      else setTimeout(wait, 25);
    }());
  }
  window.addEventListener('load', function () { settle(next); });
}());
</script>'''

    def chrome(self, steps, width=1050, hash_='', height=900):
        page = (self.out / 'sources' / f'{SID}.html').read_text(encoding='utf-8')
        probe = self.PROBE.replace('STEPS', '[' + steps + ']')
        (self.out / 'sources' / 'probe.html').write_text(page.replace('</body>', probe + '</body>'),
                                                         encoding='utf-8')
        url = (self.out / 'sources' / 'probe.html').as_uri() + (('#' + hash_) if hash_ else '')
        # Real time: the probe says when it is done, however long a picture takes.
        dom = dump_dom(CHROME, url, width=width, height=height, timeout=60,
                       until="document.body.hasAttribute('data-out')")
        import html as _html
        m = re.search(r'data-out="([^"]*)"', dom)
        self.assertIsNotNone(m, 'the probe did not finish')
        out = json.loads(_html.unescape(m.group(1)))
        if isinstance(out, dict) and 'probeError' in out:
            self.fail('a probe step failed: ' + out['probeError'])
        return out

    def test_a_probe_step_that_throws_fails_at_once_with_its_error(self):
        self.seed()
        started = time.time()
        with self.assertRaises(AssertionError) as caught:
            self.chrome('function () { throw new Error("no such button"); }')
        self.assertIn('no such button', str(caught.exception))
        self.assertLess(time.time() - started, 30)   # seconds, not the minutes of a wait for an answer

    def test_the_zoom_stays_as_the_pages_turn(self):
        self.seed()
        out = self.chrome('''
          function () { q('[data-viewer-zoom="in"]').click(); },
          function () { out = {zoomA: q('[data-viewer-viewport]').classList.contains('is-zoomed')};
                        q('[data-viewer-step="1"]').click(); },
          function () { out.chip = chip();
                        out.zoomB = q('[data-viewer-viewport]').classList.contains('is-zoomed');
                        q('[data-viewer-zoom="fit"]').click(); },
          function () { out.fit = q('[data-viewer-viewport]').classList.contains('is-zoomed');
                        done(out); }''')
        self.assertEqual(out, {'zoomA': True, 'chip': 'Page 2 of 3', 'zoomB': True, 'fit': False})

    def test_a_turned_ledger_stays_turned_page_after_page(self):
        self.seed()
        out = self.chrome('''
          function () { q('[data-viewer-rotate]').click(); },
          function () { q('[data-viewer-step="1"]').click(); },
          function () { done({turned: qa('.ws-item').slice(0, 2).map(function (f) { return f.classList.contains('is-turned'); }),
                              hash: location.hash}); }''')
        self.assertEqual(out['turned'], [True, True])
        self.assertEqual(out['hash'], '#page-2-turn-1')

    def test_a_reload_or_a_link_opens_the_page_that_was_in_view(self):
        self.seed()
        out = self.chrome('''
          function () { q('[data-viewer-step="1"]').click(); },
          function () { done({hash: location.hash, chip: chip(), added: history.length - steps0}); }''')
        self.assertEqual(out['hash'], '#page-2')
        self.assertEqual(out['chip'], 'Page 2 of 3')
        self.assertEqual(out['added'], 0)   # no step added to Back
        out = self.chrome('function () { done({chip: chip(), shown: qa(".ws-item").map(function (f) { '
                          'return !f.hidden; }), now: reading()}); }', hash_='page-3-turn-1')
        self.assertEqual(out['chip'], 'Page 3 of 3')
        self.assertEqual(out['shown'], [False, False, True])
        self.assertEqual(out['now'], [False, False, True])   # and the words are at its part

    def test_turning_the_page_moves_the_words_and_reading_the_words_turns_the_page(self):
        # Real time and a real scroll, on a laptop-sized window: every target is
        # measured from where the page's parts are drawn, and every wait polls
        # for the state it expects (never a fixed pause or a faked clock).
        self.seed()
        for rate in (1, 4):                      # an ordinary machine and a slow one
            with self.subTest(cpu_slowdown=rate):
                cdp = Cdp(CHROME, shared=True)
                self.addCleanup(cdp.close)
                cdp.send('Emulation.setDeviceMetricsOverride', width=1050, height=900,
                         deviceScaleFactor=1, mobile=False)
                if rate > 1:
                    cdp.throttle(rate)
                cdp.open((self.out / 'sources' / f'{SID}.html').as_uri())
                probe = """(function () { var box = document.querySelector('[data-reads-scroll]'),
                    heads = Array.prototype.slice.call(document.querySelectorAll('.tr-page')),
                    chip = document.querySelector('[data-viewer-chip]');
                    return {chip: chip.textContent, top: box.scrollTop, max: box.scrollHeight - box.clientHeight,
                            at: heads.map(function (h) { return Math.round(h.getBoundingClientRect().top - box.getBoundingClientRect().top); }),
                            reading: heads.map(function (h) { return h.classList.contains('is-reading'); })}; }())"""
                # Turn the scan to page 2: the words glide until page 2's part is at the top of the box.
                cdp.value("document.querySelector('[data-viewer-step=\"1\"]').click()")
                cdp.wait_for("(function () { var m = " + probe + "; return m.chip === 'Page 2 of 3' && Math.abs(m.at[1]) <= 4; }())",
                             20, 'the words to reach page 2')
                m = cdp.value('JSON.stringify(' + probe + ')')
                m = json.loads(m)
                self.assertEqual(m['reading'], [False, True, False], m)
                self.assertGreater(m['top'], 100, m)
                self.assertLessEqual(abs(m['at'][1]), 4, m)
                # Read down to page 3: put its part at the top of the box. A move the page
                # made itself keeps it quiet for a moment, so nudge by a pixel until the
                # scan answers (a reader's scroll is never exactly one event).
                target = m['top'] + m['at'][2]
                self.assertLessEqual(target, m['max'] + 1, m)     # the part can reach the top
                cdp.wait_for("(function () { var box = document.querySelector('[data-reads-scroll]');"
                             " box.scrollTop = " + str(target) + " + (Math.random() < 0.5 ? 0 : 1);"
                             " return " + probe + ".chip === 'Page 3 of 3'; }())",
                             20, 'the scan to turn to page 3 as the words are read')
                m = json.loads(cdp.value('JSON.stringify(' + probe + ')'))
                self.assertEqual(m['chip'], 'Page 3 of 3', m)
                self.assertEqual(m['reading'], [False, False, True], m)

    def test_the_words_sit_beside_the_scan_on_a_laptop_and_under_it_on_a_phone(self):
        self.seed()
        where = '''function () { var r = q('.source-record').getBoundingClientRect(), w = q('.source-reads').getBoundingClientRect();
                      var box = q('[data-reads-scroll]'), cs = getComputedStyle(box);
                      done({beside: w.left >= r.right - 1, below: w.top >= r.bottom - 1,
                            scrolls: cs.overflowY === 'auto', over: document.documentElement.scrollWidth > innerWidth}); }'''
        laptop = self.chrome(where, width=1050)
        self.assertEqual(laptop, {'beside': True, 'below': False, 'scrolls': True, 'over': False})
        phone = self.chrome(where, width=390)
        self.assertEqual(phone, {'beside': False, 'below': True, 'scrolls': False, 'over': False})

    def test_on_a_phone_see_this_page_still_opens_the_page(self):
        self.seed()
        out = self.chrome('''
          function () { var a = q('[data-scan-goto="2"]'); var ev = new MouseEvent('click', {bubbles: true, cancelable: true});
                        a.dispatchEvent(ev); done({prevented: ev.defaultPrevented, chip: chip()}); }''', width=390)
        self.assertEqual(out, {'prevented': False, 'chip': 'Page 1 of 3'})

    def test_on_a_laptop_see_this_page_turns_the_scan(self):
        self.seed()
        out = self.chrome('''
          function () { q('[data-scan-goto="2"]').click(); },
          function () { done({chip: chip(), reading: reading()}); }''')
        self.assertEqual(out, {'chip': 'Page 3 of 3', 'reading': [False, False, True]})

    def test_nothing_moves_while_the_picture_loads(self):
        self.seed()
        # The stage keeps its height and what follows it stays put, whether
        # or not the picture has arrived by the first look. Taking the
        # picture away gives the not yet arrived case every time: it then
        # has no height of its own, as on a slow connection.
        out = self.chrome('''
          function () { var img = q('[data-viewer-stage] img');
                        var o = {early: window.early, now: room(), img: img.offsetHeight};
                        img.removeAttribute('src'); img.removeAttribute('alt');
                        o.bare = img.offsetHeight; o.waiting = room(); done(o); }''')
        self.assertGreater(out['img'], 100)
        self.assertLess(out['bare'], 10)
        self.assertGreater(out['now']['stage'], out['img'])
        self.assertEqual(out['early']['stage'], out['now']['stage'])
        self.assertEqual(out['waiting'], out['now'])

    def test_the_keys_work_on_the_scan(self):
        self.seed()
        out = self.chrome('''
          function () { q('[data-viewer-viewport]').focus();
                        q('[data-viewer-viewport]').dispatchEvent(new KeyboardEvent('keydown', {key: 'ArrowRight', bubbles: true})); },
          function () { out = {chip: chip()};
                        q('[data-viewer-viewport]').dispatchEvent(new KeyboardEvent('keydown', {key: 'r', bubbles: true})); },
          function () { out.turned = q('.ws-item:not([hidden])').classList.contains('is-turned'); done(out); }''')
        self.assertEqual(out, {'chip': 'Page 2 of 3', 'turned': True})


@unittest.skipUnless(site._PIL_AVAILABLE and CHROME, 'Pillow or Chrome is not installed')
class RecordFullWidthAndDownloadTests(_Record):
    """The viewer's last two tools, in a real browser: Download follows the
    page in view; Full width makes the box as wide as the window, in place,
    and back, keeping the page, the zoom and the turn."""

    def open(self, width=1050, height=900, scripts=True, dark=False, phone=False):
        if not self.page_seeded:
            self.seed()
            self.page_seeded = True
        cdp = Cdp(CHROME, width=width, height=height, shared=True)
        self.addCleanup(cdp.close)
        if phone:
            cdp.phone(width, height)
        if not scripts:
            cdp.send('Emulation.setScriptExecutionDisabled', value=True)
        if dark:
            cdp.send('Emulation.setEmulatedMedia', features=[{'name': 'prefers-color-scheme', 'value': 'dark'}])
        cdp.open((self.out / 'sources' / f'{SID}.html').as_uri())
        return cdp

    page_seeded = False

    STATE = """JSON.stringify((function () {
        var ws = document.querySelector('.ws'), b = document.querySelector('[data-viewer-wide]'),
            r = ws.getBoundingClientRect(), v = document.querySelector('[data-viewer-viewport]'),
            stage = document.querySelector('[data-viewer-stage]'), root = document.documentElement;
        return {wide: ws.classList.contains('is-wide'), pressed: b.getAttribute('aria-pressed'),
                label: b.getAttribute('aria-label'), title: b.getAttribute('title'),
                btnTop: Math.round(b.getBoundingClientRect().top), wsTop: Math.round(r.top),
                stageTop: Math.round(stage.getBoundingClientRect().top), stageBottom: Math.round(stage.getBoundingClientRect().bottom),
                left: Math.round(r.left), width: Math.round(r.width), inner: root.clientWidth,
                scrollW: root.scrollWidth, stageH: Math.round(stage.getBoundingClientRect().height),
                innerH: innerHeight, zoomed: v.classList.contains('is-zoomed'),
                chip: document.querySelector('[data-viewer-chip]').textContent,
                turned: !!document.querySelector('.ws-item:not([hidden]).is-turned')}; }()))"""

    def state(self, cdp):
        return json.loads(cdp.value(self.STATE))

    def press(self, cdp, selector):
        cdp.value(f"document.querySelector('{selector}').click()")

    def test_download_saves_the_page_in_view(self):
        cdp = self.open()
        link = "document.querySelector('[data-viewer-download]')"
        pages = json.loads(cdp.value("JSON.stringify(Array.prototype.map.call(document.querySelectorAll('[data-viewer-item] img'), "
                                     "function (i) { return i.getAttribute('src'); }))"))
        got = json.loads(cdp.value(f"JSON.stringify({{has: {link}.hasAttribute('download'), href: {link}.getAttribute('href')}})"))
        self.assertTrue(got['has'])
        self.assertEqual(got['href'], pages[0])
        self.press(cdp, '[data-viewer-step="1"]')
        cdp.wait_for(f"{link}.getAttribute('href') === {json.dumps(pages[1])}", 20, 'the download to follow page 2')
        got = json.loads(cdp.value(f"JSON.stringify({{has: {link}.hasAttribute('download')}})"))
        self.assertTrue(got['has'])

    def test_full_width_makes_the_box_as_wide_as_the_window_and_puts_it_back(self):
        for dark in (False, True):
            with self.subTest(dark=dark):
                cdp = self.open(dark=dark)
                before = self.state(cdp)
                self.assertFalse(before['wide'])
                self.assertEqual(before['pressed'], 'false')
                self.assertEqual(before['label'], 'Full width')
                self.assertEqual(before['title'], 'Make the viewer full width')
                self.assertGreater(before['left'], 0)            # inside the page's column
                self.assertLess(before['width'], before['inner'])
                # Page 2, zoomed in and turned: all must survive the change.
                self.press(cdp, '[data-viewer-step="1"]')
                cdp.wait_for("document.querySelector('[data-viewer-chip]').textContent === 'Page 2 of 3'", 20, 'page 2')
                self.press(cdp, '[data-viewer-rotate]')
                self.press(cdp, '[data-viewer-zoom="in"]')
                cdp.wait_for("document.querySelector('[data-viewer-viewport]').classList.contains('is-zoomed')", 20, 'zoom')
                kept = self.state(cdp)
                self.press(cdp, '[data-viewer-wide]')
                cdp.wait_for("document.querySelector('.ws').classList.contains('is-wide')", 20, 'full width')
                cdp.wait_for("Math.round(document.querySelector('.ws').getBoundingClientRect().width) === "
                             "document.documentElement.clientWidth", 20, 'the box to reach the window')
                on = self.state(cdp)
                self.assertEqual(on['pressed'], 'true')
                self.assertEqual(on['label'], 'Full width')      # the name stays; aria-pressed says it is on
                self.assertEqual(on['title'], 'Back to normal width')
                self.assertEqual(on['left'], 0)
                self.assertEqual(on['width'], on['inner'])         # the window without its scroll bar
                self.assertLessEqual(on['scrollW'], on['inner'])   # nothing runs off sideways
                self.assertGreater(on['stageH'], kept['stageH'])
                self.assertLessEqual(on['stageH'], on['innerH'])   # the tools stay reachable
                self.assertEqual((on['chip'], on['zoomed'], on['turned']), (kept['chip'], True, True))
                self.press(cdp, '[data-viewer-wide]')
                cdp.wait_for("!document.querySelector('.ws').classList.contains('is-wide')", 20, 'normal width')
                off = self.state(cdp)
                self.assertEqual((off['left'], off['width']), (before['left'], before['width']))
                self.assertEqual(off['pressed'], 'false')
                self.assertEqual(off['label'], 'Full width')
                self.assertEqual(off['title'], 'Make the viewer full width')
                self.assertEqual((off['chip'], off['zoomed'], off['turned']), (kept['chip'], True, True))

    def test_escape_puts_the_box_back(self):
        cdp = self.open()
        self.press(cdp, '[data-viewer-wide]')
        cdp.wait_for("document.querySelector('.ws').classList.contains('is-wide')", 20, 'full width')
        cdp.value("""(function () { var v = document.querySelector('[data-viewer-viewport]'); v.focus();
            v.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true})); }())""")
        cdp.wait_for("!document.querySelector('.ws').classList.contains('is-wide')", 20, 'Escape to put it back')
        self.assertEqual(self.state(cdp)['pressed'], 'false')

    def test_a_window_that_is_resized_keeps_the_box_as_wide_as_the_window(self):
        cdp = self.open(width=1050)
        self.press(cdp, '[data-viewer-wide]')
        cdp.wait_for("document.querySelector('.ws').classList.contains('is-wide')", 20, 'full width')
        cdp.send('Emulation.setDeviceMetricsOverride', width=1400, height=900, deviceScaleFactor=1, mobile=False)
        cdp.wait_for("innerWidth === 1400 && Math.round(document.querySelector('.ws').getBoundingClientRect().width) === "
                     "document.documentElement.clientWidth", 20, 'the box to follow the window')
        got = self.state(cdp)
        self.assertGreater(got['inner'], 1050)
        self.assertEqual((got['left'], got['width'], got['scrollW']), (0, got['inner'], got['inner']))

    def test_the_button_and_the_scan_stay_in_view_when_the_page_moves_around_the_box(self):
        # The title and facts go above the record when it widens, so the box
        # is brought to the top of the window, each way, from the top of the
        # page and from a page already scrolled to the viewer.
        for scrolled in (False, True):
            with self.subTest(scrolled=scrolled):
                cdp = self.open(height=800)
                if scrolled:
                    cdp.value("document.querySelector('.ws').scrollIntoView(true)")
                for turn in ('on', 'off'):
                    self.press(cdp, '[data-viewer-wide]')
                    cdp.wait_for(f"{'' if turn == 'on' else '!'}document.querySelector('.ws').classList.contains('is-wide')",
                                 20, 'the width to change')
                    got = self.state(cdp)
                    shown = min(got['stageBottom'], got['innerH']) - max(got['stageTop'], 0)
                    self.assertGreaterEqual(got['btnTop'], 0, (turn, got))
                    self.assertLess(got['btnTop'], got['innerH'] - 40, (turn, got))
                    self.assertGreaterEqual(shown, 0.6 * got['stageH'], (turn, got))

    def test_the_wide_state_ends_when_the_window_narrows_to_a_phone(self):
        cdp = self.open(width=1050)
        self.press(cdp, '[data-viewer-wide]')
        cdp.wait_for("document.querySelector('.ws').classList.contains('is-wide')", 20, 'full width')
        cdp.send('Emulation.setDeviceMetricsOverride', width=500, height=900, deviceScaleFactor=1, mobile=False)
        cdp.wait_for("!document.querySelector('.ws').classList.contains('is-wide')", 20, 'the state to end')
        got = self.state(cdp)
        self.assertEqual(got['pressed'], 'false')
        self.assertEqual(got['title'], 'Make the viewer full width')

    def test_the_wide_source_frame_is_marked_so_old_browsers_stack_it_too(self):
        cdp = self.open()
        frame = "document.querySelector('.source-frame').classList.contains('has-wide-viewer')"
        self.assertFalse(cdp.value(frame))
        self.press(cdp, '[data-viewer-wide]')
        cdp.wait_for(frame, 20, 'the frame to be marked')
        self.press(cdp, '[data-viewer-wide]')
        cdp.wait_for('!' + frame, 20, 'the mark to go')

    def test_the_download_is_named_for_the_page_in_view(self):
        cdp = self.open()
        link = "document.querySelector('[data-viewer-download]').getAttribute('download')"
        self.assertEqual(cdp.value(link), 'Page 1 of Letter from Margaret.jpg')
        self.press(cdp, '[data-viewer-step="1"]')
        cdp.wait_for(f"{link} === 'Page 2 of Letter from Margaret.jpg'", 20, 'the name to follow page 2')

    def test_the_rest_of_the_page_keeps_its_order_around_the_wide_box(self):
        cdp = self.open()
        order = """JSON.stringify(['.source-head', '.ws', '.source-reads'].map(function (s) {
            var e = document.querySelector(s); return e ? Math.round(e.getBoundingClientRect().top + scrollY) : null; }))"""
        self.press(cdp, '[data-viewer-wide]')
        cdp.wait_for("document.querySelector('.ws').classList.contains('is-wide')", 20, 'full width')
        head, ws, reads = json.loads(cdp.value(order))
        self.assertLess(head, ws)                  # the title and citation stay above
        self.assertGreater(reads, ws)              # the words come after it, not beside it
        self.assertGreaterEqual(reads, ws + self.state(cdp)['stageH'])

    def test_without_script_the_button_is_not_there_and_the_download_still_is(self):
        cdp = self.open(scripts=False)
        got = json.loads(cdp.value("""JSON.stringify({wide: getComputedStyle(document.querySelector('[data-viewer-wide]')).display,
            download: getComputedStyle(document.querySelector('[data-viewer-download]')).display})"""))
        self.assertEqual(got['wide'], 'none')
        self.assertNotEqual(got['download'], 'none')

    def test_on_a_phone_the_button_is_hidden_and_nothing_overflows(self):
        cdp = self.open(width=390, height=844, phone=True)
        got = json.loads(cdp.value("""JSON.stringify({wide: getComputedStyle(document.querySelector('[data-viewer-wide]')).display,
            download: getComputedStyle(document.querySelector('[data-viewer-download]')).display,
            scrollW: document.documentElement.scrollWidth})"""))
        self.assertEqual(got['wide'], 'none')
        self.assertNotEqual(got['download'], 'none')
        self.assertEqual(got['scrollW'], 390)

    def test_on_paper_the_tools_do_not_print(self):
        cdp = self.open()
        self.press(cdp, '[data-viewer-wide]')
        cdp.wait_for("document.querySelector('.ws').classList.contains('is-wide')", 20, 'full width')
        cdp.paper()
        got = json.loads(cdp.value("""JSON.stringify({tools: getComputedStyle(document.querySelector('.ws-bar')).display,
            shift: getComputedStyle(document.querySelector('.ws')).marginLeft})"""))
        self.assertEqual(got['tools'], 'none')
        self.assertEqual(got['shift'], '0px')               # the sheet is not pulled out of its margins


class ScanShapeTests(unittest.TestCase):
    """Which records show their scan across the whole page."""

    def wide(self, *sizes):
        return site._scans_lie_wide([{'size': size} for size in sizes])

    def test_a_ledger_is_wide_and_a_certificate_or_a_square_is_not(self):
        self.assertTrue(self.wide((1600, 1000)))
        self.assertFalse(self.wide((1000, 1600)))
        self.assertFalse(self.wide((1000, 1000)))

    def test_most_of_the_pages_decide_and_the_first_on_a_tie(self):
        self.assertFalse(self.wide((900, 500), (600, 900), (600, 900)))
        self.assertTrue(self.wide((900, 500), (600, 900)))
        self.assertFalse(self.wide((600, 900), (900, 500)))

    def test_a_picture_of_unknown_size_has_no_say(self):
        self.assertFalse(self.wide(None, (0, 0)))
        self.assertFalse(self.wide())
        self.assertTrue(self.wide(None, (900, 500)))

    def test_only_lines_kept_as_typed_are_measured_as_the_page_draws_them(self):
        def letters(text):
            return site._set_apart_letters(site._transcript_to_html(text)[0])
        self.assertEqual(letters('A sentence far too long for one line of a narrow column, and it wraps.\n'), 0)
        self.assertEqual(letters('Groom:   Thomas & Sons\nBride:   Margaret\n'), len('Groom:   Thomas & Sons'))
        self.assertEqual(letters('Groom:\tThomas\nBride:\tMargaret\n'), 8 + len('Margaret'))


def _set_apart(letters):
    """A certificate typed in columns, its longest line `letters` long,
    after a sentence longer than any column."""
    return ('The clerk copied this out of the register for the family in the spring of 1880, by hand.\n\n'
            'Groom:    Thomas\n' + 'Bride:    '.ljust(letters, 'M') + '\n')


@unittest.skipUnless(site._PIL_AVAILABLE and CHROME, 'Pillow or Chrome is not installed')
class RecordLayoutTests(_Record):
    """Where the parts of a record's page sit, measured in a real browser:
    the title across the page, the scan first, the tools above the picture."""

    def boxes(self, size, width=1440, phone=False, text=THREE_PAGES, linked=False):
        page = self.seed(size=size, text=text)
        out = self.out
        if linked:
            out = self.root / 'linked'
            self.build(linked=True, out=out)
            page = (out / 'sources' / f'{SID}.html').read_text(encoding='utf-8')
        cdp = Cdp(CHROME, width=width, height=900, shared=True)
        self.addCleanup(cdp.close)
        if phone:
            cdp.phone(width, 844)
        cdp.open((out / 'sources' / f'{SID}.html').as_uri())
        return page, json.loads(cdp.value("""JSON.stringify((function () { var out = {};
            [['frame', '.source-frame'], ['head', '.source-head'], ['scan', '.source-record .ws'], ['about', '.source-about'],
             ['facts', '.source-facts'], ['words', '.source-reads'], ['tools', '.ws-bar'], ['stage', '.ws-stage'],
             ['says', '#says table'], ['named', '#people-named ul']].forEach(function (p) {
              var r = document.querySelector(p[1]).getBoundingClientRect();
              out[p[0]] = {l: Math.round(r.left), r: Math.round(r.right), t: Math.round(r.top + scrollY), b: Math.round(r.bottom + scrollY)}; });
            // The set-apart lines whose end is out of sight.
            out.cut = Array.prototype.filter.call(document.querySelectorAll('pre.tr-columns'), function (p) {
              return p.scrollWidth > p.clientWidth; }).length;
            return out; }()))"""))

    def test_a_wide_scan_takes_the_page_with_everything_else_under_it(self):
        page, b = self.boxes((900, 600))
        self.assertIn(' scan-wide', page)
        self.assertEqual((b['scan']['l'], b['scan']['r']), (b['frame']['l'], b['frame']['r']))
        self.assertGreaterEqual(b['scan']['t'], b['head']['b'])
        self.assertLessEqual(b['tools']['b'], b['stage']['t'])      # the tools never cover the picture
        for above, below in (('scan', 'about'), ('about', 'facts'), ('facts', 'words')):
            self.assertGreaterEqual(b[below]['t'], b[above]['b'], below)

    def test_an_upright_scan_keeps_two_columns_in_its_favour(self):
        page, b = self.boxes((600, 900))
        self.assertNotIn(' scan-wide', page)
        self.assertEqual((b['head']['l'], b['head']['r']), (b['frame']['l'], b['frame']['r']))
        self.assertGreaterEqual(b['about']['l'], b['scan']['r'])
        self.assertGreaterEqual(b['words']['l'], b['scan']['r'])
        share = (b['scan']['r'] - b['scan']['l']) / (b['frame']['r'] - b['frame']['l'])
        self.assertAlmostEqual(share, 0.6, delta=0.03)
        self.assertLessEqual(b['tools']['b'], b['stage']['t'])

    def test_a_line_kept_as_typed_that_is_too_long_for_that_column_sends_the_words_under_the_scan(self):
        # Beside the scan it was cut at the edge ("occupation farme"). The
        # facts take the place the words leave.
        _, b = self.boxes((600, 900), text=_set_apart(39))
        self.assertEqual(b['cut'], 0)
        self.assertEqual((b['words']['l'], b['words']['r']), (b['frame']['l'], b['frame']['r']))
        self.assertGreaterEqual(b['words']['t'], max(b['scan']['b'], b['facts']['b']))
        for name in ('about', 'facts'):
            self.assertGreaterEqual(b[name]['l'], b['scan']['r'], name)

    def test_lines_that_fit_and_plain_sentences_stay_beside_the_scan(self):
        _, b = self.boxes((600, 900), text=_set_apart(38))
        self.assertEqual(b['cut'], 0)
        self.assertGreaterEqual(b['words']['l'], b['scan']['r'])

    def test_the_owners_preview_keeps_the_same_rule_with_its_wider_table_under_the_scan(self):
        _, b = self.boxes((600, 900), text=_set_apart(60), linked=True)
        self.assertEqual(b['cut'], 0)
        self.assertGreaterEqual(b['about']['l'], b['scan']['r'])
        for name in ('says', 'named', 'words'):
            self.assertEqual((b[name]['l'], b[name]['r']), (b['frame']['l'], b['frame']['r']), name)
        for above, below in (('scan', 'says'), ('says', 'named'), ('named', 'words')):
            self.assertGreaterEqual(b[below]['t'], b[above]['b'], below)

    def test_the_headings_have_one_space_above_them_and_side_by_side_lists_start_level(self):
        _, b = self.boxes((900, 600))
        self.assertEqual(b['says']['t'], b['named']['t'])
        self.assertEqual((b['facts']['t'] - b['about']['b'], b['words']['t'] - b['facts']['b']), (32, 32))

    def test_the_workbenchs_strip_leaves_the_title_its_room(self):
        # The grey "record:" strip stood on the title's last line and covered
        # the tails of its letters.
        self.seed()
        out = self.root / 'workbench'
        self.build(linked=True, out=out, workbench=True)
        cdp = Cdp(CHROME, width=1440, height=900, shared=True)
        self.addCleanup(cdp.close)
        cdp.open((out / 'sources' / f'{SID}.html').as_uri())
        above, below = json.loads(cdp.value("""JSON.stringify((function () {
            function box(s) { return document.querySelector(s).getBoundingClientRect(); }
            return [box('.wb-record').top - box('.source-head h1').bottom, box('.source-record').top - box('.wb-record').bottom];
            }()))"""))
        self.assertGreaterEqual(above, 8)
        self.assertLessEqual(below, 32)

    def test_a_phone_reads_title_scan_facts_then_words(self):
        _, b = self.boxes((600, 900), 390, True)
        self.assertLessEqual(b['tools']['b'], b['stage']['t'])
        for above, below in (('head', 'scan'), ('scan', 'about'), ('about', 'facts'), ('facts', 'words')):
            self.assertGreaterEqual(b[below]['t'], b[above]['b'], below)


@unittest.skipUnless(site._PIL_AVAILABLE and CHROME, 'Pillow or Chrome is not installed')
class RecordOnAPhoneTests(_Record):
    """A real phone (a mobile viewport at 390, touch, three device pixels to a
    CSS one) and a long record: the page is as wide as the screen, the strip
    of pages scrolls inside itself, and the page in view stays in the strip."""

    def phone(self, hash_=''):
        cdp = Cdp(CHROME, shared=True)
        self.addCleanup(cdp.close)
        cdp.phone()
        cdp.open((self.out / 'sources' / f'{SID}.html').as_uri() + hash_)
        return cdp

    def test_a_record_of_twelve_pages_is_as_wide_as_the_phone(self):
        self.seed(pages=12)
        cdp = self.phone()
        got = json.loads(cdp.value("""JSON.stringify({wide: document.documentElement.scrollWidth, inner: innerWidth,
            film: (function () { var f = document.querySelector('.ws-film'); return [f.scrollWidth > f.clientWidth, f.clientWidth]; }()),
            out: Array.prototype.filter.call(document.querySelectorAll('main *'), function (e) {
                   var r = e.getBoundingClientRect(); return r.width && r.right > innerWidth + 1 && !e.closest('.ws-film'); }).length})"""))
        self.assertEqual(got['inner'], 390)
        self.assertEqual(got['wide'], 390, got)          # nothing runs off the right edge
        self.assertEqual(got['out'], 0)
        self.assertTrue(got['film'][0])                   # the strip scrolls inside itself
        self.assertLessEqual(got['film'][1], 390)

    def test_a_very_wide_scan_does_not_widen_the_phone(self):
        self.seed(pages=3, size=(7000, 500))
        cdp = self.phone()
        self.assertEqual(cdp.value('document.documentElement.scrollWidth'), 390)

    def test_the_words_stay_under_the_scan_on_the_phone(self):
        self.seed(pages=12)
        cdp = self.phone()
        got = json.loads(cdp.value("""JSON.stringify((function () {
            var r = document.querySelector('.source-record').getBoundingClientRect(),
                w = document.querySelector('.source-reads').getBoundingClientRect();
            return {below: w.top >= r.bottom - 1, fits: w.left >= 0 && w.right <= innerWidth}; }()))"""))
        self.assertEqual(got, {'below': True, 'fits': True})

    def test_the_strip_follows_the_page_in_view(self):
        self.seed(pages=24, size=(200, 300))
        cdp = self.phone(hash_='#page-20')
        got = json.loads(cdp.value("""JSON.stringify((function () {
            var f = document.querySelector('.ws-film'), a = f.querySelector('[aria-current]'),
                fr = f.getBoundingClientRect(), ar = a.getBoundingClientRect();
            return {page: a.getAttribute('data-viewer-show'), inside: ar.left >= fr.left - 1 && ar.right <= fr.right + 1,
                    scrolled: f.scrollLeft > 0, y: scrollY}; }()))"""))
        self.assertEqual(got['page'], '20')
        self.assertTrue(got['inside'], got)
        self.assertTrue(got['scrolled'])
        self.assertEqual(got['y'], 0)                     # the window itself did not move

    def test_the_strip_is_one_tab_stop_and_follows_the_arrows(self):
        self.seed(pages=24, size=(200, 300))
        cdp = self.phone()
        stops = """document.querySelectorAll('.ws-film a:not([tabindex="-1"])').length"""
        self.assertEqual(cdp.value(stops), 1)
        cdp.value("""(function () { var a = document.querySelector('.ws-film a[aria-current]'); a.focus();
            a.dispatchEvent(new KeyboardEvent('keydown', {key: 'ArrowRight', bubbles: true})); }())""")
        got = json.loads(cdp.value("""JSON.stringify({stops: document.querySelectorAll('.ws-film a:not([tabindex="-1"])').length,
            current: document.querySelector('.ws-film a[aria-current]').getAttribute('data-viewer-show'),
            focus: document.activeElement.getAttribute('data-viewer-show')})"""))
        self.assertEqual(got, {'stops': 1, 'current': '2', 'focus': '2'})


@unittest.skipUnless(site._PIL_AVAILABLE and CHROME, 'Pillow or Chrome is not installed')
class WordsBoxLooksLikeThePageTests(_Record):
    """The scroll shadows at the ends of "Transcript" are cut from the
    colour the words sit on, in light and in dark, so no grey band shows."""

    def test_the_covers_are_the_colour_of_the_sheet(self):
        self.seed()
        for dark in (False, True):
            cdp = Cdp(CHROME, shared=True)
            self.addCleanup(cdp.close)
            if dark:
                cdp.send('Emulation.setEmulatedMedia', features=[{'name': 'prefers-color-scheme', 'value': 'dark'}])
            cdp.open((self.out / 'sources' / f'{SID}.html').as_uri())
            got = json.loads(cdp.value(r"""JSON.stringify((function () {
                var probe = document.createElement('div'); probe.style.background = 'var(--paper)';
                document.body.appendChild(probe);
                var paper = getComputedStyle(probe).backgroundColor; probe.remove();
                var bg = getComputedStyle(document.querySelector('[data-reads-scroll]')).backgroundImage;
                var covers = bg.match(/(?:linear|radial)-gradient\((?:[^()]|\([^()]*\))*\)/g).slice(0, 2).map(function (g) {
                    return (g.match(/rgb\([^)]*\)/) || [''])[0]; });
                return {paper: paper, covers: covers}; }()))"""))
            self.assertEqual(got['covers'], [got['paper'], got['paper']], (dark, got))


@unittest.skipUnless(site._PIL_AVAILABLE and CHROME, 'Pillow or Chrome is not installed')
class PhotoPageOnPaperTests(tpp._PhotoPages):
    """The record's print rules must not reach the photo page: its front alone
    prints, with each face box on its face."""

    def test_the_photo_prints_its_front_with_the_face_boxes_on_the_faces(self):
        cdp = Cdp(CHROME, shared=True)
        self.addCleanup(cdp.close)
        cdp.paper()
        cdp.open((self.out / 'photos' / site.photo_page_name('g-family')).as_uri())
        got = json.loads(cdp.value("""JSON.stringify((function () {
            var items = Array.prototype.slice.call(document.querySelectorAll('.ws-item'));
            var shown = items.filter(function (i) { return getComputedStyle(i).display !== 'none'; });
            var frame = shown[0].querySelector('.ws-frame'), img = frame.querySelector('img');
            var box = frame.querySelector('.face-box[data-face]'), ir = img.getBoundingClientRect(), br = box.getBoundingClientRect();
            return {versions: items.length, shown: shown.length, position: getComputedStyle(frame).position,
                    left: (br.left - ir.left) / ir.width, top: (br.top - ir.top) / ir.height}; }()))"""))
        self.assertEqual(got['versions'], 3)
        self.assertEqual(got['shown'], 1)                 # the front alone, as before
        self.assertEqual(got['position'], 'relative')
        self.assertAlmostEqual(got['left'], 0.40, delta=0.02)   # the face box where the tool put it
        self.assertAlmostEqual(got['top'], 0.25, delta=0.02)

    def test_the_photo_page_is_as_wide_as_the_phone_and_its_inspector_prints_whole(self):
        cdp = Cdp(CHROME, shared=True)
        self.addCleanup(cdp.close)
        cdp.phone()
        url = (self.out / 'photos' / site.photo_page_name('g-family')).as_uri()
        cdp.open(url)
        self.assertEqual(cdp.value('document.documentElement.scrollWidth'), 390)
        cdp.paper()
        got = json.loads(cdp.value("""JSON.stringify(Array.prototype.map.call(document.querySelectorAll('.insp'), function (i) {
            var c = getComputedStyle(i); return [c.overflowY, c.maxHeight]; }))"""))
        for overflow, max_height in got:
            self.assertEqual((overflow, max_height), ('visible', 'none'))


@unittest.skipUnless(site._PIL_AVAILABLE and CHROME, 'Pillow or Chrome is not installed')
class RecordOnPaperTests(_Record):
    def test_every_page_of_a_record_stands_at_the_left_edge_of_the_sheet(self):
        # The room beside the picture for the arrows is the screen's: on
        # paper it stood an upright scan half an inch in from the edge.
        self.seed(pages=3)
        cdp = Cdp(CHROME, shared=True)
        self.addCleanup(cdp.close)
        cdp.paper()
        cdp.open((self.out / 'sources' / f'{SID}.html').as_uri())
        lefts = json.loads(cdp.value("""JSON.stringify(Array.prototype.map.call(
            document.querySelectorAll('.source-head h1, .ws-item img'), function (e) { return e.getBoundingClientRect().left; }))"""))
        self.assertEqual(len(lefts), 4)
        self.assertEqual(len(set(lefts)), 1, lefts)

    def test_every_page_of_a_record_prints_upright(self):
        self.seed(pages=5)
        cdp = Cdp(CHROME, shared=True)
        self.addCleanup(cdp.close)
        cdp.paper()
        cdp.open((self.out / 'sources' / f'{SID}.html').as_uri() + '#page-2-turn-1')
        # A print fetches the pages not turned to yet; a picture has no size
        # until it is there.
        cdp.value("window.dispatchEvent(new Event('beforeprint'))")
        cdp.wait_for("""Array.prototype.every.call(document.querySelectorAll('.ws-item img'),
            function (i) { return i.complete && i.naturalWidth; })""", 20, 'the five pictures')
        got = json.loads(cdp.value("""JSON.stringify(Array.prototype.map.call(document.querySelectorAll('.ws-item'), function (i) {
            var c = getComputedStyle(i.querySelector('img'));
            return [getComputedStyle(i).display, getComputedStyle(i.querySelector('.ws-frame')).transform,
                    c.transform === 'none' && c.objectFit === 'contain']; }))"""))
        self.assertEqual(len(got), 5)
        for display, transform, upright in got:
            self.assertEqual(display, 'block')
            self.assertEqual(transform, 'none')
            self.assertTrue(upright)


if __name__ == '__main__':
    unittest.main()
