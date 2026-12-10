"""
test_site_strip_captions.py: the photo strip on place and event pages says
what each photo is, under it, the way the place pages did before the strip
was shared with the person page (PR #738 head check).

What a relative gets: under each picture on a place or event page, up to two
short lines with the photo's own caption, cut with an ellipsis when it is long, no
wider than the picture, and the row the same height whether a photo has a
caption or not, so nothing jumps; a photo with no caption shows no line of
words, and its name for a screen reader is what the photo pop-up calls it
("Photo taken in Fairview"), never a bare "A photo". An event's tiles are
named for their own captions, not seven times for the event. A person
page's strip keeps no captions.

Built on the event-privacy fixture archive with a photo catalog written by
hand, as tests/test_site_photo_selection.py does. Invented names only.

Run: py -3.14 -m pytest tests/test_site_strip_captions.py
"""

from __future__ import annotations

import html
import io
import json
import os
import re
import sqlite3
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import index as index_mod  # noqa: E402
from _lib import load_fha_yaml  # noqa: E402

import test_event_privacy as tep  # noqa: E402
import test_site_photo_selection as sps  # noqa: E402
import test_site_place_pages as tspp  # noqa: E402  (headless Chrome probe)

site_mod = sps.site_mod
THOMAS, E1, FAIRVIEW = sps.THOMAS, sps.E1, sps.FAIRVIEW
LONG = 'The whole town of Fairview on Main Street for the Fourth of July parade'

# name -> (people in it, keywords, source id), and the captions set after.
PHOTOS = {
    'marked': ([THOMAS], ['PUBLISH: Family Site'], None),
    'reunion': ([], ['PUBLISH: Family Site', f'RELATED: {E1}'], None),
    'reunion-2': ([], ['PUBLISH: Family Site', f'RELATED: {E1}'], None),
    'town': ([], ['PUBLISH: Family Site', f'RELATED: {FAIRVIEW}'], None),
    'town-2': ([], ['PUBLISH: Family Site', f'RELATED: {FAIRVIEW}'], None),
}
CAPTIONS = {'marked': 'Thomas on the porch', 'reunion': 'The reunion picnic', 'town': LONG}


def _tiles(page: str) -> list[str]:
    strip = re.search(r'<ul class="pcards pcards-strip[^"]*"[^>]*>.*?</ul>', page, re.S)
    return re.findall(r'<li>\s*<a class="pcard is-strip.*?</a></li>', strip.group(0), re.S) if strip else []


def _name(tile: str) -> str:
    return html.unescape(re.search(r'aria-label="([^"]*)"', tile).group(1))


def _popup_words(tile: str) -> str:
    return json.loads(html.unescape(re.search(r'data-popup="([^"]*)"', tile).group(1)))['c']


@unittest.skipUnless(sps._PIL, 'Pillow not installed')
class StripCaptionTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        root = Path(cls._tmp.name)
        tep.build_fixture_archive(root)
        (root / 'fha.yaml').write_text('roots:\n  documents: documents\n  photos: photos\n',
                                       encoding='utf-8')
        (root / 'places' / 'places.yaml').write_text(f'- id: {FAIRVIEW}\n  name: Fairview\n',
                                                     encoding='utf-8')
        event = root / 'events' / f'event_{E1}.md'
        event.write_text(event.read_text(encoding='utf-8').replace(
            'date: 1900\n', f'date: 1900\nplace: "[[{FAIRVIEW}]]"\n', 1), encoding='utf-8')
        cfg = load_fha_yaml(root)
        index_mod.build_index(root, cfg)
        sps._build_catalog(root, PHOTOS)
        db = root / '.cache' / 'photos.sqlite'
        conn = sqlite3.connect(str(db))
        for name, caption in CAPTIONS.items():
            conn.execute('UPDATE photos SET caption = ? WHERE path = ?', (caption, f'photos/{name}.jpg'))
        conn.commit()
        conn.close()
        future = time.time() + 10_000
        os.utime(db, (future, future))
        conn = sqlite3.connect(str(root / '.cache' / 'index.sqlite'))
        conn.row_factory = sqlite3.Row
        cls.addClassCleanup(conn.close)
        cls.out = root / '.cache' / 'site'
        builder = site_mod._SiteBuilder(conn, root, cfg, cls.out, linked=False)
        cls.addClassCleanup(builder.close)
        builder.prepare()
        with redirect_stdout(io.StringIO()):
            builder.run()

    def page(self, rel: str) -> str:
        return (self.out / rel).read_text(encoding='utf-8')

    probe = tspp._Shared.probe

    def test_an_event_tile_is_named_for_its_own_caption(self):
        tiles = _tiles(self.page(f'events/{E1}.html'))
        self.assertEqual(len(tiles), 2)
        names = [_name(t) for t in tiles]
        self.assertIn('The reunion picnic', names)
        other = next(t for t in tiles if 'The reunion picnic' not in t)
        self.assertEqual(_name(other), _popup_words(other))
        self.assertNotIn('A photo of', ' '.join(names))

    def test_place_and_event_tiles_carry_one_caption_line_and_the_person_page_none(self):
        for rel, caption in ((f'places/{FAIRVIEW}.html', LONG), (f'events/{E1}.html', 'The reunion picnic')):
            with self.subTest(rel):
                page = self.page(rel)
                self.assertRegex(page, r'<ul class="pcards pcards-strip has-caps"')
                tiles = _tiles(page)
                caps = [re.search(r'<span class="pcard-cap">(.*?)</span>', t, re.S) for t in tiles]
                # Every tile keeps its line, so the row is one height ...
                self.assertTrue(all(caps), tiles)
                words = sorted(html.unescape(c.group(1)) for c in caps)
                # ... and a photo with no caption leaves it empty.
                self.assertEqual(words, ['', caption])
        self.assertNotIn('pcard-cap', self.page(f'persons/{THOMAS}.html'))

    def test_an_uncaptioned_place_photo_is_named_as_the_popup_names_it(self):
        tiles = _tiles(self.page(f'places/{FAIRVIEW}.html'))
        bare = next(t for t in tiles if LONG not in t)
        self.assertNotEqual(_name(bare), 'A photo')
        self.assertEqual(_name(bare), _popup_words(bare))

    @unittest.skipUnless(tspp.CHROME, 'Chrome is not installed')
    def test_the_caption_shows_under_the_picture_within_its_width_and_the_row_keeps_one_height(self):
        for width in (390, 1050):
            with self.subTest(width=width):
                got = self.probe(f'places/{FAIRVIEW}.html', """
                    return [].map.call(document.querySelectorAll('.pcards-strip .pcard.is-strip'), function (a) {
                      var pic = a.querySelector('.pcard-pic').getBoundingClientRect();
                      var cap = a.querySelector('.pcard-cap'), c = cap.getBoundingClientRect();
                      var box = a.getBoundingClientRect();
                      return {text: cap.textContent, capW: c.width, capH: c.height, capTop: c.top,
                              picBottom: pic.bottom, picW: pic.width, tileH: box.height,
                              cut: cap.scrollHeight > cap.clientHeight + 1,
                              lines: Math.round(c.height / parseFloat(getComputedStyle(cap).lineHeight)),
                              shown: getComputedStyle(cap).visibility === 'visible' && c.height > 0};
                    });""", width=width)
                self.assertEqual(len(got), 2, got)
                self.assertEqual(len({round(t['tileH']) for t in got}), 1, got)   # one row height
                for t in got:
                    self.assertTrue(t['shown'], t)
                    self.assertGreaterEqual(t['capTop'], t['picBottom'] - 0.5, t)   # under the picture
                    self.assertLessEqual(t['capW'], t['picW'] + 0.5, t)            # no wider than it
                    self.assertGreater(t['capH'], 8, t)
                long = next(t for t in got if t['text'] == LONG)
                self.assertTrue(long['cut'], long)       # two lines, cut with an ellipsis
                self.assertLessEqual(long['lines'], 2, long)


if __name__ == '__main__':
    unittest.main()
