"""
test_site_person_records.py: a person page's Records table, its strip of
photos and the small record pictures on its timeline (docs/DESIGN.md,
"Person page"; TOOLING §12).

What a relative gets: every record about the person in date order, each
keeping the footnote number the text cites and an anchor that number lands
on; how many facts each record gives and a mark when one differs from the
page; what the record says, behind its count of facts; a filter bar only
once the list is long enough to need one; a strip of photos that includes
the photos the life story shows, ending in "+N more" when there are more;
and, with `site: timeline_record_pictures` on, the record's scan at the end
of the timeline line it supports, once.

What must never show: a scan the record's own page would keep at home.

Built from a synthetic .cache/index.sqlite the way tests/test_site_search.py
does, and the photo catalog the way tests/test_site_galleries.py does.
Invented names only.

Run: py -3.14 -m pytest tests/test_site_person_records.py
"""

from __future__ import annotations

import os
import re
import sys
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import test_site_search as base  # noqa: E402  (its fixture helpers)

site = base.site
THOMAS = base.THOMAS
REGISTER, CENSUS, OBIT = 's-aaaaaaaaaa', 's-cccccccccc', 's-eeeeeeeeee'
SCAN = 'documents/vital-record/birth_s-aaaaaaaaaa.jpg'


class _Records(base._Base):
    def person_page(self) -> str:
        return (self.out / 'persons' / f'{THOMAS}.html').read_text(encoding='utf-8')

    def records(self) -> str:
        page = self.person_page()
        return page[page.index('<h2 id="records">'):page.index('id="records-says"')]

    def dated(self, cid, sid, ctype, edtf, lo, hi):
        self.claim(cid, sid, ctype, edtf, [THOMAS])
        self.conn.execute('UPDATE claims SET value = ?, date_min = ?, date_max = ? WHERE id = ?',
                          (f'{ctype} {edtf}', lo, hi, cid))

    def seed(self, extra_config=''):
        """Thomas: born 3 March 1840 by a register, about 1840 by an 1850
        census, and 1838 by an obituary of 1920 that also gives his death."""
        self.config(f'root_person: {THOMAS}\n' + extra_config)
        self.person(THOMAS, 'Thomas Edward Hartley', sex='M')
        self.source(REGISTER, 'Easton birth register', date='1840-03-03')
        self.dated('c-aaaaaaaaaa', REGISTER, 'birth', '1840-03-03', '1840-03-03', '1840-03-03')
        self.source(CENSUS, '1850 census', source_type='census', date='1850')
        self.dated('c-bbbbbbbbbb', CENSUS, 'birth', '1840~', '1839-01-01', '1841-12-31')
        self.source(OBIT, 'Fairview Herald obituary', source_type='newspaper', date='1920')
        self.dated('c-eeeeeeeeee', OBIT, 'birth', '1838', '1838-01-01', '1838-12-31')
        self.dated('c-ffffffffff', OBIT, 'death', '1920', '1920-01-01', '1920-12-31')

    def scan(self, sid=REGISTER, rel=SCAN):
        from PIL import Image
        img = self.root / rel
        img.parent.mkdir(parents=True, exist_ok=True)
        Image.new('RGB', (900, 600), (90, 90, 90)).save(img)
        old = time.time() - 3600
        os.utime(img, (old, old))
        self.conn.execute('INSERT INTO source_files(source_id, path, role, is_primary) VALUES (?,?,?,1)',
                          (sid, rel, None))


def _row(records: str, sid: str) -> str:
    m = re.search(rf'<li class="rrow[^"]*" id="fn-\d+"(?:(?!<li class="rrow).)*?sources/{sid}\.html'
                  r'(?:(?!<li class="rrow).)*', records, re.S)
    return m.group(0)


class RecordsTableTests(_Records):
    def test_rows_run_oldest_first_and_keep_their_note_numbers(self):
        self.seed()
        self.build()
        records = self.records()
        self.assertIn('<span class="sect-count">3 records</span>', records)
        order = re.findall(r'id="fn-(\d+)".*?sources/(s-\w+)\.html', records, re.S)
        self.assertEqual([sid for _n, sid in order], [REGISTER, CENSUS, OBIT])
        for n, sid in order:
            self.assertIn(f'<span class="rrow-num">{n}</span>', _row(records, sid))
        # Every footnote number in the page has its row to land on.
        page = self.person_page()
        for n in set(re.findall(r'href="#fn-(\d+)"', page)):
            self.assertIn(f'id="fn-{n}"', records)

    def test_each_row_counts_its_facts_and_marks_the_one_that_differs(self):
        self.seed()
        self.build()
        records = self.records()
        self.assertIn('<span class="rrow-n">1 fact</span>', _row(records, REGISTER))
        obit = _row(records, OBIT)
        self.assertIn('2 facts', obit)
        self.assertIn('<span class="rrow-differ" title="1 fact here differs from what this page says">',
                      obit)
        self.assertNotIn('rrow-differ', _row(records, REGISTER))

    def test_what_the_record_says_sits_behind_its_count(self):
        self.seed()
        self.build()
        obit = _row(self.records(), OBIT)
        says = re.search(r'<template class="rrow-says">(.*?)</template>', obit, re.S).group(1)
        self.assertIn(f'<a href="../sources/{OBIT}.html">Fairview Herald obituary</a>', says)
        self.assertIn('<li class="says-conflicts"><span class="says-mark" aria-hidden="true">⚠</span>'
                      '<span class="visually-hidden">Differs from this page: </span>', says)
        self.assertIn('This page has <time datetime="1840-03-03">3 March 1840</time>.', says)
        self.assertIn("Open the record's page &rarr;", says)
        register = _row(self.records(), REGISTER)
        self.assertIn('<li class="says-agrees">', register)
        self.assertIn('<script src="../vendor/fha-records.js" defer></script>', self.person_page())

    def test_three_records_get_no_bar_and_no_pager(self):
        self.seed()
        self.build()
        records = self.records()
        self.assertNotIn('data-index="records"', records)
        self.assertNotIn('data-index-pager', records)
        self.assertNotIn('fha-index.js', self.person_page())

    def test_many_records_get_the_shared_bar_twenty_five_at_a_time(self):
        self.seed()
        for i in range(20):
            sid = f's-m{i:09d}'
            self.source(sid, f'Fairview Herald notice {i}', source_type='newspaper', date=str(1860 + i))
            self.dated(f'c-m{i:09d}', sid, 'residence', str(1860 + i), f'{1860 + i}-01-01',
                       f'{1860 + i}-12-31')
        self.build()
        records = self.records()
        self.assertIn('<article class="index-page records-list" data-index="records"', records)
        self.assertIn('data-ns="rec"', records)
        for size in (10, 25, 50):
            self.assertRegex(records, rf'data-value="{size}" aria-pressed="{str(size == 25).lower()}"')
        self.assertRegex(records, r'data-value="Newspaper"[^>]*>Newspaper <span class="pill-n"[^>]*>21</span>')
        self.assertIn('<script src="../vendor/fha-index.js" defer></script>', self.person_page())
        # The rows carry what the bar sorts and filters by.
        self.assertRegex(_row(records, OBIT), r'data-f-type="Newspaper" data-f-decade="1920"')


@unittest.skipUnless(site._PIL_AVAILABLE, 'Pillow not installed')
class RecordPictureTests(_Records):
    def test_the_register_row_shows_its_scan(self):
        self.seed()
        self.scan()
        self.build()
        self.assertIn('<img class="rrow-thumb" src="../media/thumbs/', _row(self.records(), REGISTER))

    def test_the_timeline_shows_the_scan_once_when_the_switch_is_on(self):
        self.seed('site:\n  timeline_record_pictures: true\n')
        self.dated('c-gggggggggg', REGISTER, 'baptism', '1840-03-10', '1840-03-10', '1840-03-10')
        self.scan()
        self.build()
        page = self.person_page()
        self.assertEqual(page.count('class="tl-thumb"'), 1)
        self.assertIn(f'<a class="tl-thumb" href="../sources/{REGISTER}.html" title="Easton birth register" '
                      'tabindex="-1" aria-hidden="true"><img src="../media/thumbs/', page)

    def test_the_timeline_has_no_pictures_with_the_switch_off(self):
        self.seed()
        self.scan()
        self.build()
        self.assertNotIn('tl-thumb', self.person_page())

    def test_a_withheld_scan_is_on_neither_the_timeline_nor_the_row(self):
        self.seed('site:\n  timeline_record_pictures: true\n')
        self.scan()
        with unittest.mock.patch.object(site._SiteBuilder, '_source_file_withheld',
                                        lambda self, path: path == SCAN):
            self.build()
        page = self.person_page()
        self.assertNotIn('tl-thumb', page)
        self.assertNotIn('rrow-thumb', page)


class _Strip(unittest.TestCase):
    """The galleries fixture (tests/test_site_galleries.py) with `big` more
    photos of Thomas, and his life story showing the barn, a photo of
    nobody that his gallery does not hold."""
    big = 0

    @classmethod
    def setUpClass(cls):
        import test_site_galleries as gal
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        root = Path(cls._tmp.name)
        gal.tep.build_fixture_archive(root)
        prof = next((root / 'people').glob(f'*_{gal.THOMAS}.md'))
        prof.write_text(prof.read_text(encoding='utf-8')
                        + '\n## Biography\nThomas built the barn.\n\n![[barn.jpg|The new barn]]\n',
                        encoding='utf-8')
        (root / 'fha.yaml').write_text('roots:\n  documents: documents\n  photos: photos\n',
                                       encoding='utf-8')
        gal.index_mod.build_index(root, gal.load_fha_yaml(root))
        gal._build_catalog(root, cls.big)
        cls.out = root / '.cache' / 'site'
        gal._build(root, cls.out)
        cls.thomas = gal.THOMAS

    def strip(self) -> str:
        """The section from its heading to the end of the strip."""
        html = (self.out / 'persons' / f'{self.thomas}.html').read_text(encoding='utf-8')
        return html[html.index('<h2 id="photos">'):html.index('</ul>', html.index('class="pcards pcards-strip"'))]


@unittest.skipUnless(base.site._PIL_AVAILABLE, 'Pillow not installed')
class StripTests(_Strip):
    def test_the_life_story_photo_is_a_tile_with_its_caption(self):
        strip = self.strip()
        self.assertIn('title="The new barn"', strip)
        # His three gallery photos and the barn: four tiles, no "more".
        self.assertEqual(strip.count('class="pcard is-strip"'), 4)
        self.assertNotRegex(strip, r'\+\d+ more')


@unittest.skipUnless(base.site._PIL_AVAILABLE, 'Pillow not installed')
class LongStripTests(_Strip):
    """Thirteen photos in his gallery: the strip's two numbers count what
    their links open, so the barn the gallery does not hold adds to neither."""
    big = 10

    def test_more_and_all_count_the_gallery(self):
        strip = self.strip()
        self.assertIn('All 13 photos', strip)
        self.assertEqual(strip.count('class="pcard is-strip"'), 7)
        # Seven of his gallery photos shown, six more in the gallery.
        self.assertIn('+6 more', strip)


# The shapes a family's photos come in: (file, width, height, face centre).
SHAPES = [('portrait.jpg', 600, 900, None), ('square.jpg', 600, 600, None),
          ('classic.jpg', 800, 600, None), ('group.jpg', 1600, 900, None),
          ('panorama.jpg', 2400, 600, (0.7, 0.5)), ('strip.jpg', 300, 1500, None)]


@unittest.skipUnless(base.site._PIL_AVAILABLE, 'Pillow not installed')
class StripShapeTests(unittest.TestCase):
    """Every tile in the strip is one row tall and as wide as its picture's
    own shape, so a portrait keeps its heads; only a shape past 2:3 or 16:9
    is cropped, around the faces when the photo has them marked."""

    @classmethod
    def setUpClass(cls):
        import io
        import json
        import sqlite3
        import test_site_galleries as gal
        from PIL import Image
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        root = Path(cls._tmp.name)
        gal.tep.build_fixture_archive(root)
        (root / 'fha.yaml').write_text('roots:\n  documents: documents\n  photos: photos\n',
                                       encoding='utf-8')
        gal.index_mod.build_index(root, gal.load_fha_yaml(root))
        (root / 'photos').mkdir(exist_ok=True)
        conn = sqlite3.connect(str(root / '.cache' / 'photos.sqlite'))
        conn.executescript(gal.PHOTOS_DDL)
        for i, (name, w, h, face) in enumerate(SHAPES):
            path = f'photos/{name}'
            buf = io.BytesIO()
            Image.new('RGB', (w, h), (80, 90, 60)).save(buf, format='JPEG')
            (root / path).write_bytes(buf.getvalue())
            group = f'g-{name[:-4]}'
            conn.execute('INSERT INTO photos(path, group_id, is_primary, variant_role, caption, edtf) '
                         'VALUES (?,?,?,?,?,?)', (path, group, 1, None, name[:-4].title(), str(1900 + i)))
            conn.execute('INSERT INTO photo_groups(group_id, primary_path, edtf_resolved) VALUES (?,?,?)',
                         (group, path, str(1900 + i)))
            conn.execute('INSERT INTO photo_keywords(path, keyword) VALUES (?,?)', (path, gal.MARK))
            conn.execute('INSERT INTO photo_people(path, person_ref, via) VALUES (?,?,?)',
                         (path, gal.THOMAS, 'pid-keyword'))
            if face:
                conn.execute('INSERT INTO photo_face_regions(path, name, region_type, area_json) '
                             'VALUES (?,?,?,?)', (path, '', 'Face', json.dumps(
                                 {'X': face[0], 'Y': face[1], 'W': 0.05, 'H': 0.2, 'Unit': 'normalized'})))
        conn.commit()
        conn.close()
        future = time.time() + 10_000
        os.utime(root / '.cache' / 'photos.sqlite', (future, future))
        manifest = {gal.path_to_alias(q, 'photos', {}, root): q.stat().st_mtime
                    for q in (root / 'photos').rglob('*') if q.is_file()}
        manifest.update(gal.photoindex_record_manifest(root))
        gal.write_path_manifest(gal.photoindex_manifest_path(root), manifest)
        cls.out = root / '.cache' / 'site'
        gal._build(root, cls.out)
        html = (cls.out / 'persons' / f'{gal.THOMAS}.html').read_text(encoding='utf-8')
        strip = html[html.index('class="pcards pcards-strip"'):]
        cls.strip = strip[:strip.index('</ul>')]

    def tile(self, caption: str) -> str:
        return re.search(rf'<a class="pcard is-strip[^"]*"[^>]*title="{caption}".*?</a>', self.strip, re.S).group(0)

    def size(self, tile: str) -> tuple[int, int]:
        img = re.search(r'<img [^>]*>', tile).group(0)
        return (int(re.search(r'width="(\d+)"', img).group(1)),
                int(re.search(r'height="(\d+)"', img).group(1)))

    def test_every_tile_is_one_row_tall(self):
        for name, *_ in SHAPES:
            with self.subTest(name):
                self.assertEqual(self.size(self.tile(name[:-4].title()))[1], 144)

    def test_a_portrait_keeps_its_shape_and_is_not_cropped(self):
        tile = self.tile('Portrait')
        self.assertEqual(self.size(tile), (96, 144))
        self.assertNotIn('is-cropped', tile)
        self.assertIn('style="aspect-ratio: 96 / 144"', tile)
        self.assertEqual(self.size(self.tile('Square')), (144, 144))
        self.assertEqual(self.size(self.tile('Classic')), (192, 144))
        self.assertEqual(self.size(self.tile('Group')), (256, 144))
        self.assertNotIn('is-cropped', self.tile('Group'))

    def test_a_panorama_is_clamped_and_cropped_around_its_faces(self):
        tile = self.tile('Panorama')
        self.assertEqual(self.size(tile), (256, 144))     # 16:9 at most
        self.assertIn('is-cropped', tile)
        # The face at 70% across: the crop shows the 4/9 of the width
        # around it, (0.7 - 2/9) / (1 - 4/9) = 86% of the way along.
        self.assertIn('style="aspect-ratio: 256 / 144; object-position: 86% 50%"', tile)

    def test_a_long_strip_is_clamped_and_cropped_in_the_middle(self):
        tile = self.tile('Strip')
        self.assertEqual(self.size(tile), (96, 144))      # 2:3 at least
        self.assertIn('is-cropped', tile)
        self.assertNotIn('object-position', tile)


if __name__ == '__main__':
    unittest.main()
