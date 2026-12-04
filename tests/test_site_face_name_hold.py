"""A face whose name could be a living relative's (SPEC §20 rule 8).

Two people in the archive are called Leo Hartley: one died, one is living.
A photo with a face the photo manager named "Leo Hartley" might show the
living one, so the shared site keeps it off every surface it picks photos
for itself: the strips, a source's own page, an event's photos and an
automatic portrait. The owner settles it by tagging the dead Leo (his
`face_tags:` or `fha photoindex tag-person`), and the build tells him which
photos wait for that, never naming the person. A photo he placed by hand
still shows, with the usual warning, and lint W197 says so too.
"""
from __future__ import annotations

import io
import json
import os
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
import lint  # noqa: E402
from photoindex import _DDL as PHOTOS_DDL  # noqa: E402
from _lib import (  # noqa: E402
    load_fha_yaml, path_to_alias, photoindex_manifest_path, photoindex_record_manifest,
    write_path_manifest,
)
import test_event_privacy as tep  # noqa: E402

site_mod = tep.site_mod
MF = site_mod.media_file_name
THOMAS, LEO = tep.THOMAS, tep.LEO          # tep.LEO is a living Leo Hartley
OLD_LEO = 'p-hhhhhhhhhh'                   # the Leo Hartley who died
LEO_SRC, LEO_CLAIM, LEO_EVENT = 's-7777777777', 'c-7777777777', 'e-7777777777'
MARK = 'PUBLISH: Family Site'
LEO_FACE = ('Leo Hartley', {'X': 0.5, 'Y': 0.5, 'W': 0.2, 'H': 0.2})

try:
    from PIL import Image
    _PIL = True
except ImportError:   # pragma: no cover - Pillow ships with the tools
    _PIL = False

# path -> (keywords, [(person, via)], [(face name, area)], source id)
FILES = {
    'photos/leo.jpg': ([MARK], [(THOMAS, 'pid-keyword')], [LEO_FACE], None),
    'photos/leo-source.jpg': ([], [(THOMAS, 'pid-keyword')], [LEO_FACE], LEO_SRC),
    'photos/crop-src.jpg': ([MARK], [(THOMAS, 'face-tag')],
                            [('Thomas Hartley', {'X': 0.2, 'Y': 0.5, 'W': 0.1, 'H': 0.1}),
                             ('Leo Hartley', {'X': 0.8, 'Y': 0.5, 'W': 0.1, 'H': 0.1})], None),
    'photos/leo-embed.jpg': ([], [], [LEO_FACE], None),
}


def _make_archive(root: Path, *, old_leo_tags: str = '', keyword_leo: bool = False) -> None:
    tep.build_fixture_archive(root)
    (root / 'fha.yaml').write_text('roots:\n  documents: documents\n  photos: photos\n',
                                   encoding='utf-8')
    tep._person(root, OLD_LEO, 'Leo Hartley', extra=old_leo_tags)
    thomas = next((root / 'people').glob(f'*{THOMAS}.md'))
    thomas.write_text(thomas.read_text(encoding='utf-8')
                      + '\n## Biography\nAt home.\n\n![[leo-embed.jpg|At home]]\n', encoding='utf-8')
    tep._source(root, LEO_SRC, 'Leo photo', 'photo', [THOMAS],
                tep._claim(LEO_CLAIM, 'residence', [THOMAS], f'{{subject: [{THOMAS}]}}', '1901'),
                extra='files:\n  - file: photos/leo-source.jpg\n    role: front\n    is_primary: true\n')
    tep._event(root, LEO_EVENT, kind='gathering', subjects=[THOMAS], people=[THOMAS],
               sources=[LEO_SRC], claims=[LEO_CLAIM], title='Leo gathering')
    index_mod.build_index(root, load_fha_yaml(root))
    (root / 'photos').mkdir(exist_ok=True)
    (root / '.cache').mkdir(exist_ok=True)
    conn = sqlite3.connect(str(root / '.cache' / 'photos.sqlite'))
    conn.executescript(PHOTOS_DDL)
    for i, (path, (kws, people, faces, sid)) in enumerate(FILES.items()):
        Image.new('RGB', (400, 300), (40 * i % 255, 90, 60)).save(root / path)
        conn.execute('INSERT INTO photos(path, group_id, is_primary, caption, source_id) '
                     'VALUES (?,?,?,?,?)', (path, f'g-{i}', 1, '', sid))
        for kw in kws + ([f'SOURCE: {sid}'] if sid else []):
            conn.execute('INSERT INTO photo_keywords(path, keyword) VALUES (?,?)', (path, kw))
        if keyword_leo:
            people = people + [(OLD_LEO, 'pid-keyword')]
        for pid, via in people:
            conn.execute('INSERT INTO photo_people(path, person_ref, via) VALUES (?,?,?)',
                         (path, pid, via))
        for name, area in faces:
            conn.execute('INSERT INTO photo_face_regions(path, name, region_type, area_json) '
                         'VALUES (?,?,?,?)', (path, name, 'Face', json.dumps(area)))
    conn.commit()
    conn.close()
    future = time.time() + 10_000
    os.utime(root / '.cache' / 'photos.sqlite', (future, future))
    manifest = {path_to_alias(p, 'photos', {}, root): p.stat().st_mtime
                for p in (root / 'photos').rglob('*') if p.is_file()}
    manifest.update(photoindex_record_manifest(root))
    write_path_manifest(photoindex_manifest_path(root), manifest)


class _Held(unittest.TestCase):
    old_leo_tags = ''
    keyword_leo = False

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.root = Path(cls._tmp.name)
        _make_archive(cls.root, old_leo_tags=cls.old_leo_tags, keyword_leo=cls.keyword_leo)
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
        cls.messages = list(builder.messages)

    def page(self, rel: str) -> str:
        return (self.out / rel).read_text(encoding='utf-8')

    def published(self, path: str) -> bool:
        return bool(list((self.out / 'media').rglob(MF(path))))


@unittest.skipUnless(_PIL, 'Pillow not installed')
class SharedNameHoldTests(_Held):

    def test_the_photo_stays_off_the_strips(self):
        self.assertFalse(self.published('photos/leo.jpg'))

    def test_a_source_photo_stays_off_its_source_page(self):
        self.assertNotIn(MF('photos/leo-source.jpg'), self.page(f'sources/{LEO_SRC}.html'))
        self.assertFalse(list((self.out / 'media').rglob(
            site_mod.media_file_name('photos/leo-source.jpg').split('.')[0] + '*')))

    def test_an_events_photo_stays_off_its_page(self):
        self.assertNotIn(MF('photos/leo-source.jpg'), self.page(f'events/{LEO_EVENT}.html'))

    def test_no_automatic_portrait_is_cut_from_it(self):
        self.assertFalse(list((self.out / 'media').rglob('faces/*')))

    def test_the_build_names_each_held_photo_and_never_the_person(self):
        notes = [m for m in self.messages if 'carries a name that more than one person' in m]
        held = sorted(p for p in FILES if any(p in m for m in notes))
        self.assertEqual(held, ['photos/crop-src.jpg', 'photos/leo-source.jpg', 'photos/leo.jpg'])
        for m in notes:
            self.assertIn('fha photoindex tag-person', m)
            self.assertNotIn('Leo Hartley', m)
            self.assertNotIn(LEO, m)
            self.assertNotIn(OLD_LEO, m)

    def test_a_hand_placed_photo_shows_with_a_warning(self):
        self.assertIn('class="embed-img"', self.page(f'persons/{THOMAS}.html'))
        warned = [m for m in self.messages if 'leo-embed.jpg' in m and 'WARNING' in m]
        self.assertEqual(len(warned), 1, self.messages)
        self.assertIn('a face whose name may be someone living or kept private', warned[0])
        self.assertNotIn('Leo Hartley', warned[0])

    def test_lint_w197_reports_the_hand_placed_photo(self):
        findings, _reg = lint._run_lint_core(self.root, load_fha_yaml(self.root))
        w197 = [f.message for f in findings if f.code == 'W197']
        hit = [m for m in w197 if 'leo-embed.jpg' in m]
        self.assertEqual(len(hit), 1, w197)
        self.assertIn('a face whose name may be someone living or kept private', hit[0])


@unittest.skipUnless(_PIL, 'Pillow not installed')
class FaceTagSettlesTheNameTests(_Held):
    """`face_tags: ["Leo Hartley"]` on the Leo who died: the name is his."""
    old_leo_tags = 'face_tags: ["Leo Hartley"]\n'

    def test_the_photo_ships_and_nothing_is_noted(self):
        self.assertTrue(self.published('photos/leo.jpg'))
        self.assertIn(MF('photos/leo-source.jpg'), self.page(f'sources/{LEO_SRC}.html'))
        self.assertFalse([m for m in self.messages if 'carries a name that more than one' in m])

    def test_the_hand_placed_photo_has_no_warning(self):
        self.assertFalse([m for m in self.messages if 'leo-embed.jpg' in m and 'WARNING' in m])


@unittest.skipUnless(_PIL, 'Pillow not installed')
class TagPersonSettlesTheNameTests(_Held):
    """`fha photoindex tag-person` wrote the dead Leo's `p-` keyword."""
    keyword_leo = True

    def test_the_photo_ships(self):
        self.assertTrue(self.published('photos/leo.jpg'))
        self.assertFalse([m for m in self.messages if 'carries a name that more than one' in m])


if __name__ == '__main__':
    unittest.main()
