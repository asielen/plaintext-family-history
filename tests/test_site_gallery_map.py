"""A gallery's Map view and its photo viewer (TOOLING §12, "Galleries").

A relative switches a gallery from Grid to Map and sees the photos pinned
where the archive says they were taken, with no internet, and the photos
with no known place counted under it. A private address gets no pin and is
not named, and the photos' own GPS is never read. Clicking a tile opens the
photo large, with Previous and Next, the back when there is one, and the
arrow keys and Escape working.
"""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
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
from photoindex import _DDL as PHOTOS_DDL  # noqa: E402
from _lib import (  # noqa: E402
    load_fha_yaml, path_to_alias, photoindex_manifest_path, photoindex_record_manifest,
    write_path_manifest,
)
import test_event_privacy as tep  # noqa: E402

site_mod = tep.site_mod
MF = site_mod.media_file_name
THOMAS, LIVIA, E1 = tep.THOMAS, tep.LIVIA, tep.E1
FAIRVIEW, ELM = 'l-aaaaaaaaaa', 'l-bbbbbbbbbb'
GALLERY_JS = ROOT / 'tools' / 'templates' / 'vendor' / 'fha-gallery.js'
POPUP_JS = ROOT / 'tools' / 'templates' / 'vendor' / 'fha-popup.js'
INDEX_JS = ROOT / 'tools' / 'templates' / 'vendor' / 'fha-index.js'
HAS_NODE = shutil.which('node') is not None
MARK = 'PUBLISH: Family Site'

try:
    from PIL import Image
    _PIL = True
except ImportError:   # pragma: no cover - Pillow ships with the tools
    _PIL = False

# path -> (group, is_primary, role, keywords, people, gps)
FILES = {
    'photos/farm.jpg': ('g-farm', 1, None, [MARK, f'RELATED: {FAIRVIEW}'], [THOMAS], None),
    'photos/house.jpg': ('g-house', 1, None, [MARK, f'RELATED: {ELM}'], [THOMAS], None),
    'photos/porch.jpg': ('g-porch', 1, None, [MARK], [THOMAS], (12.3456, -65.4321)),
    'photos/family.jpg': ('g-family', 1, None, [MARK], [THOMAS], None),
    'photos/family-back.jpg': ('g-family', 0, 'back', [], [], None),
    'photos/garden.jpg': ('g-garden', 1, None, [MARK, f'RELATED: {FAIRVIEW}'], [THOMAS, LIVIA], None),
}


def _make_archive(root: Path) -> None:
    tep.build_fixture_archive(root)
    (root / 'fha.yaml').write_text('roots:\n  documents: documents\n  photos: photos\n',
                                   encoding='utf-8')
    (root / 'places' / 'places.yaml').write_text(
        f'- id: {FAIRVIEW}\n  name: Fairview\n  coords: [39.8, -95.6]\n'
        f'- id: {ELM}\n  name: 88 Elm Street\n  coords: [39.81234, -95.61234]\n  restricted: true\n',
        encoding='utf-8')
    event = root / 'events' / f'event_{E1}.md'
    event.write_text(event.read_text(encoding='utf-8').replace(
        'date: 1900\n', f'date: 1900\nplace: "[[{FAIRVIEW}]]"\n', 1), encoding='utf-8')
    index_mod.build_index(root, load_fha_yaml(root))
    (root / 'photos').mkdir(exist_ok=True)
    (root / '.cache').mkdir(exist_ok=True)
    conn = sqlite3.connect(str(root / '.cache' / 'photos.sqlite'))
    conn.executescript(PHOTOS_DDL)
    for i, (path, (group, primary, role, kws, people, gps)) in enumerate(FILES.items()):
        Image.new('RGB', (40, 30), (40 * i % 255, 90, 60)).save(root / path)
        conn.execute('INSERT INTO photos(path, group_id, is_primary, variant_role, caption, '
                     'gps_lat, gps_lon) VALUES (?,?,?,?,?,?,?)',
                     (path, group, primary, role, '', *(gps or (None, None))))
        for kw in kws:
            conn.execute('INSERT INTO photo_keywords(path, keyword) VALUES (?,?)', (path, kw))
        for pid in people:
            conn.execute('INSERT INTO photo_people(path, person_ref, via) VALUES (?,?,?)',
                         (path, pid, 'pid-keyword'))
    conn.commit()
    conn.close()
    future = time.time() + 10_000
    os.utime(root / '.cache' / 'photos.sqlite', (future, future))
    manifest = {path_to_alias(p, 'photos', {}, root): p.stat().st_mtime
                for p in (root / 'photos').rglob('*') if p.is_file()}
    manifest.update(photoindex_record_manifest(root))
    write_path_manifest(photoindex_manifest_path(root), manifest)


def _data(out: Path, gid: str) -> dict:
    text = (out / 'data' / f'gallery-{gid}.js').read_text(encoding='utf-8')
    return json.loads(text[text.index('{'):text.rindex('}') + 1])


def _item(data: dict, group: str) -> dict:
    page = '../photos/' + site_mod.photo_page_name(group)
    return next(i for i in data['items'] if i['h'] == page)


@unittest.skipUnless(_PIL, 'Pillow not installed')
class GalleryMapTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.root = Path(cls._tmp.name)
        _make_archive(cls.root)
        cls.out = cls.root / '.cache' / 'site'
        cfg = load_fha_yaml(cls.root)
        conn = sqlite3.connect(str(cls.root / '.cache' / 'index.sqlite'))
        conn.row_factory = sqlite3.Row
        cls.addClassCleanup(conn.close)
        builder = site_mod._SiteBuilder(conn, cls.root, cfg, cls.out, linked=False)
        cls.addClassCleanup(builder.close)
        builder.prepare()
        with redirect_stdout(io.StringIO()):
            builder.run()
        cls.data = _data(cls.out, THOMAS)
        cls.page = (cls.out / 'galleries' / f'{THOMAS}.html').read_text(encoding='utf-8')

    def test_a_photo_is_pinned_at_the_place_it_is_tied_to(self):
        self.assertEqual([p['n'] for p in self.data['places']], ['Fairview'])
        fairview = self.data['places'][0]
        self.assertEqual((fairview['la'], fairview['lo']), (39.8, -95.6))
        self.assertEqual(fairview['h'], f'../places/{FAIRVIEW}.html')
        self.assertEqual(_item(self.data, 'g-farm')['l'], [0])

    def test_a_private_address_gets_no_pin_and_no_name(self):
        self.assertNotIn('l', _item(self.data, 'g-house'))
        text = json.dumps(self.data) + self.page
        self.assertNotIn('Elm', text)
        self.assertNotIn('39.81234', text)

    def test_the_photos_own_gps_is_never_read(self):
        self.assertNotIn('l', _item(self.data, 'g-porch'))
        everything = ''.join(p.read_text(encoding='utf-8') for p in self.out.rglob('*')
                             if p.suffix in ('.html', '.js') and 'vendor' not in p.parts)
        self.assertNotIn('12.3456', everything)
        self.assertNotIn('65.4321', everything)

    def test_the_map_view_works_offline(self):
        self.assertIn('data-gallery-map', self.page)
        scripts = re.findall(r'<script (?:type="fha/lazy" data-)?src="([^"]+)"', self.page)
        self.assertIn('../vendor/fha-map.js', scripts)
        self.assertIn('../vendor/fha-world.js', scripts)
        for src in scripts:
            self.assertFalse(src.startswith(('http:', 'https:', '//')), src)
            self.assertTrue((self.out / 'galleries' / src).resolve().is_file(), src)

    def test_the_viewer_shows_the_web_picture_and_the_back(self):
        family = _item(self.data, 'g-family')
        self.assertEqual(family['w'], '../media/people/' + MF('photos/family.jpg'))
        # Each version a button in the pop-up, front first.
        self.assertEqual([label for label, _ in family['v']], ['Front', 'Back'])
        self.assertEqual(family['v'][-1][1], '../media/people/' + MF('photos/family-back.jpg'))
        self.assertTrue((self.out / 'media' / 'people' / MF('photos/family-back.jpg')).is_file())
        self.assertNotIn('v', _item(self.data, 'g-farm'))

    def test_a_photo_showing_a_living_person_is_on_no_map(self):
        pages = [i['h'] for i in self.data['items']]
        self.assertNotIn('../photos/' + site_mod.photo_page_name('g-garden'), pages)
        fairview = _data(self.out, FAIRVIEW)
        self.assertEqual([i['h'] for i in fairview['items']],
                         ['../photos/' + site_mod.photo_page_name('g-farm')])


@unittest.skipUnless(HAS_NODE, 'node is not installed')
class GalleryScriptTests(unittest.TestCase):

    def run_node(self, body: str) -> object:
        script = ('const g = require(process.argv[1]); const idx = require(process.argv[2]);'
                  f'console.log(JSON.stringify((function () {{ {body} }})()));')
        r = subprocess.run(['node', '-e', script, str(GALLERY_JS), str(INDEX_JS), str(POPUP_JS)],
                           capture_output=True, text=True, check=True)
        return json.loads(r.stdout)

    def test_nearby_pins_join_and_far_ones_stay_apart(self):
        pins = self.run_node(
            'return g.clusterPins([{place: 0, x: 100, y: 100, count: 9},'
            '{place: 1, x: 110, y: 105, count: 2}, {place: 2, x: 400, y: 300, count: 4}], 28);')
        self.assertEqual(pins, [{'places': [0, 1], 'x': 100, 'y': 100, 'count': 11},
                                {'places': [2], 'x': 400, 'y': 300, 'count': 4}])

    def test_photos_are_counted_by_place_and_with_no_place(self):
        got = self.run_node('return g.placeCounts([{l: [0]}, {l: [0, 1]}, {}, {l: []}]);')
        self.assertEqual(got, {'counts': {'0': 2, '1': 1}, 'none': 2})

    def test_a_pin_shows_its_places_photos_and_the_none_line_the_rest(self):
        got = self.run_node(
            'const at = id => [["A place", "../places/" + id + ".html"]];'
            'const rows = g.numbered([{l: [0], pl: at("l-aaaaaaaaaa")}, {l: [1], pl: at("l-bbbbbbbbbb")},'
            ' {l: [2], pl: at("l-cccccccccc")}, {}]);'
            'const cfg = g.galleryConfig();'
            'return [idx.select(rows, {place: "l-aaaaaaaaaa,l-bbbbbbbbbb"}, cfg).map(r => r.i),'
            ' idx.select(rows, {place: "none"}, cfg).map(r => r.i)];')
        self.assertEqual(got, [[0, 1], [3]])

    def test_the_arrow_keys_move_and_escape_closes(self):
        got = self.run_node(
            'const p = require(process.argv[3]);'
            'return [p.popupKey(0, 3, "ArrowLeft"), p.popupKey(0, 3, "ArrowRight"),'
            ' p.popupKey(2, 3, "ArrowRight"), p.popupKey(1, 3, "Escape"), p.popupKey(1, 3, "a")];')
        self.assertEqual(got, [{'at': 0, 'close': False}, {'at': 1, 'close': False},
                               {'at': 2, 'close': False}, {'at': 1, 'close': True}, None])

    def test_focus_stays_inside_the_viewer(self):
        got = self.run_node('const p = require(process.argv[3]);'
                            'return [p.trapFocus(4, 5, false), p.trapFocus(0, 5, true),'
                            ' p.trapFocus(2, 5, false), p.trapFocus(-1, 5, true),'
                            ' p.trapFocus(-1, 5, false)];')
        self.assertEqual(got, [0, 4, -1, 4, 0])

    def test_a_map_of_few_pins_names_every_pin(self):
        got = self.run_node('return [g.labelsAll(1, 12), g.labelsAll(12, 12), g.labelsAll(13, 12)];')
        self.assertEqual(got, [True, True, False])
        # The gallery's map sets the family map's class, so the names show.
        self.assertIn("classed('map-few'", GALLERY_JS.read_text(encoding='utf-8'))

    def test_the_popup_ground_hides_the_page_on_a_dark_screen(self):
        # The page under it shows through only dimly, in both themes.
        css = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')
        self.assertRegex(css, r'\.popup \{[^}]*background: rgb\(0 0 0 / 0\.82\)')

    def test_the_keyboard_keeps_working_whatever_has_focus(self):
        # tests/js/viewer_harness.js drives the real viewer over a stand-in DOM.
        r = subprocess.run(['node', str(ROOT / 'tests' / 'js' / 'viewer_harness.js')],
                           capture_output=True, text=True, check=True)
        got = json.loads(r.stdout)
        # Opening the last photo, or the only one, focuses the viewer, never
        # a disabled button, and the arrows and Escape work.
        self.assertEqual(got['lastFocus'], 'viewer')
        self.assertEqual(got['lastAfterLeft'], 1)
        self.assertTrue(got['lastClosed'])
        self.assertFalse(got['oneFocusDisabled'])
        self.assertTrue(got['oneClosed'])
        # Next disables itself at the last photo and hands focus on first.
        self.assertEqual(got['nextAt'], 2)
        self.assertEqual(got['nextFocus'], 'viewer')
        self.assertEqual(got['nextAfterLeft'], 1)
        # A click on the picture left focus on the page: the keys still
        # work, Tab goes back into the viewer, and once it is closed the
        # page has its keys back.
        self.assertEqual(got['clickAt'], 2)
        self.assertEqual(got['clickTab'], 'Previous photo')
        self.assertTrue(got['clickClosed'])
        self.assertFalse(got['closedKeyHandled'])
        # Versions are buttons that switch the picture; the button to the
        # photo's page carries the gallery, so its Previous and Next follow it.
        self.assertEqual(got['versionButtons'], [True, True])
        self.assertEqual(got['backShown'], 1)
        self.assertEqual(got['pageLink'], 'p0.html#in=album-1')
        self.assertEqual(got['where'], 'named')
        self.assertTrue(got['noVersionButtons'])

    def test_the_back_button_closes_the_popup_and_leaves_no_stray_step(self):
        # On a phone, Back closes the photo instead of leaving the page;
        # Escape or Close takes the pop-up's step off, so the next Back
        # leaves the page in one press.
        r = subprocess.run(['node', str(ROOT / 'tests' / 'js' / 'viewer_harness.js')],
                           capture_output=True, text=True, check=True)
        got = json.loads(r.stdout)
        self.assertEqual(got['historyPushedOnce'], 1)
        self.assertTrue(got['historyBackCloses'])
        self.assertEqual(got['historyBackCallsBack'], 0)
        self.assertTrue(got['historyEscapeClosed'])
        self.assertEqual(got['historyEscapeBacks'], 1)
        self.assertEqual(got['historyAfterBacks'], 1)
        self.assertEqual(got['historyPushedTotal'], 2)

    def test_a_link_followed_from_the_popup_leaves_no_dead_back_step(self):
        # "See the photo's page", then Back: the reader is on the gallery
        # again, and one more Back leaves it. A Ctrl-click opens a tab as usual.
        r = subprocess.run(['node', str(ROOT / 'tests' / 'js' / 'viewer_harness.js')],
                           capture_output=True, text=True, check=True)
        got = json.loads(r.stdout)
        self.assertFalse(got['followCtrlLeft'])
        self.assertTrue(got['followPrevented'])
        self.assertTrue(got['followClosed'])
        self.assertEqual(got['followBacks'], 1)
        self.assertEqual(got['followAssignedEarly'], 0)
        self.assertEqual(got['followAssigned'], ['a.html#in=album-1'])
        self.assertEqual(got['followAssignedOnce'], 1)


if __name__ == '__main__':
    unittest.main()
