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
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import test_site_source_page as sp   # noqa: E402  (its fixture helpers)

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
        # The tools that need script are hidden until it runs; full size is a link.
        self.assertRegex(page, r'data-viewer-zoom="in" hidden>')
        self.assertRegex(page, r'<a class="ib ib-dark" href="[^"]+\.jpg"[^>]*data-viewer-full="">')
        # All the words are in the page, whether or not script runs.
        for n in (1, 2, 3):
            self.assertIn(f'Line 30 of page {n}', page)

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
        self.assertLess(page.index('class="source-record"'), page.index('class="source-reads"'))
        self.assertEqual(len(re.findall(r'data-scan-goto="\d"', page)), 3)
        self.assertRegex(page, r'<div class="reads-scroll" data-reads-scroll tabindex="0" role="region" '
                               r'aria-label="What it reads">')

    def test_a_record_with_no_scan_has_no_viewer(self):
        self.seed_couple()
        self.source(SID, 'Letter from Margaret', source_type='letter', date='1880')
        self.birth('c-eeeeeeeeee', SID, MARGARET, '1845')
        self.build()
        self.assertNotIn('data-viewer', self.page(SID))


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
  function done(o) { document.body.setAttribute('data-out', JSON.stringify(o)); }
  function chip() { var c = q('[data-viewer-chip]'); return c ? c.textContent : null; }
  function reading() { return qa('.tr-page').map(function (h) { return h.classList.contains('is-reading'); }); }
  var early = {stage: q('[data-viewer-stage]').offsetHeight, img: q('[data-viewer-stage] img').offsetHeight};
  var steps0 = history.length;
  window.early = early;
  var i = 0;
  function next() {
    if (i >= steps.length) return;
    steps[i++]();
    setTimeout(next, 700);
  }
  window.addEventListener('load', function () { setTimeout(next, 700); });
}());
</script>'''

    def chrome(self, steps, width=1050, hash_='', height=900):
        page = (self.out / 'sources' / f'{SID}.html').read_text(encoding='utf-8')
        probe = self.PROBE.replace('STEPS', '[' + steps + ']')
        (self.out / 'sources' / 'probe.html').write_text(page.replace('</body>', probe + '</body>'),
                                                         encoding='utf-8')
        url = (self.out / 'sources' / 'probe.html').as_uri() + (('#' + hash_) if hash_ else '')
        profile = tempfile.mkdtemp(prefix='fha-chrome-')
        self.addCleanup(shutil.rmtree, profile, True)
        r = subprocess.run([CHROME, '--headless=new', '--disable-gpu', '--allow-file-access-from-files',
                            f'--user-data-dir={profile}', '--virtual-time-budget=20000',
                            f'--window-size={width},{height}', '--dump-dom', url],
                           capture_output=True, text=True, encoding='utf-8', timeout=180)
        import html as _html
        m = re.search(r'data-out="([^"]*)"', r.stdout)
        self.assertIsNotNone(m, 'the probe did not finish: ' + r.stderr[-300:])
        return json.loads(_html.unescape(m.group(1)))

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
        self.seed()
        out = self.chrome('''
          function () { q('[data-viewer-step="1"]').click(); },
          function () { var box = q('[data-reads-scroll]'), h = qa('.tr-page')[1];
                        out = {now: reading(), scrolled: box.scrollTop > 100,
                               at: Math.round(h.getBoundingClientRect().top - box.getBoundingClientRect().top)};
                        var third = qa('.tr-page')[2];
                        box.scrollTop = third.getBoundingClientRect().top - box.getBoundingClientRect().top
                                        + box.scrollTop;
                        // The page stays quiet a moment after it moves the words itself; let it pass.
                        var was = Date.now; Date.now = function () { return was.call(Date) + 60000; };
                        // A headless page draws no frame to send the scroll event: send it.
                        box.dispatchEvent(new Event('scroll')); },
          function () { out.chip = chip(); out.after = reading(); done(out); }''')
        self.assertEqual(out['now'], [False, True, False])
        self.assertTrue(out['scrolled'])
        self.assertLessEqual(abs(out['at']), 4)         # the page's part sits at the top of the box
        self.assertEqual(out['chip'], 'Page 3 of 3')
        self.assertEqual(out['after'], [False, False, True])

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
        out = self.chrome('function () { done({early: window.early, now: {stage: q("[data-viewer-stage]").offsetHeight, '
                          'img: q("[data-viewer-stage] img").offsetHeight}}); }')
        self.assertEqual(out['early'], out['now'])
        self.assertGreater(out['now']['img'], 100)

    def test_the_keys_work_on_the_scan(self):
        self.seed()
        out = self.chrome('''
          function () { q('[data-viewer-viewport]').focus();
                        q('[data-viewer-viewport]').dispatchEvent(new KeyboardEvent('keydown', {key: 'ArrowRight', bubbles: true})); },
          function () { out = {chip: chip()};
                        q('[data-viewer-viewport]').dispatchEvent(new KeyboardEvent('keydown', {key: 'r', bubbles: true})); },
          function () { out.turned = q('.ws-item:not([hidden])').classList.contains('is-turned'); done(out); }''')
        self.assertEqual(out, {'chip': 'Page 2 of 3', 'turned': True})


if __name__ == '__main__':
    unittest.main()
