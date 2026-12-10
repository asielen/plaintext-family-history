"""Which photos the shared family site shows (SPEC §20 rule 9, §21).

A relative opening the family site sees the photos the owner chose to share
and no others: a source photo always (it is evidence), any other photo only
when it is marked `PUBLISH: Family Site`, on the page of the person in it or
the person, event or place it is marked `RELATED:` to. A photo marked
related to a living person stays off, as a photo showing them does.
"""
from __future__ import annotations

import io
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
import lint  # noqa: E402
from photoindex import _DDL as PHOTOS_DDL  # noqa: E402
from _lib import (  # noqa: E402
    album_keyword_name, album_name_key, is_publish_keyword, load_fha_yaml, path_to_alias,
    photoindex_manifest_path, photoindex_record_manifest, related_keyword_target,
    site_photo_settings, write_path_manifest,
)
import test_event_privacy as tep  # noqa: E402

site_mod = tep.site_mod
MF = site_mod.media_file_name   # a web copy's name: a hash, never the file's own name
THOMAS, LIVIA, E1 = tep.THOMAS, tep.LIVIA, tep.E1
FAIRVIEW = 'l-aaaaaaaaaa'
PORCH = 's-6666666666'

try:
    from PIL import Image
    _PIL = True
except ImportError:   # pragma: no cover - Pillow ships with the tools
    _PIL = False

# name -> (people in it, keywords, source id)
PHOTOS = {
    'unmarked': ([THOMAS], [], None),
    'marked': ([THOMAS], ['PUBLISH: Family Site'], None),
    'marked-oddly': ([THOMAS], ['publish :   family  site'], None),
    'porch': ([THOMAS], [], PORCH),
    'house': ([], ['PUBLISH: Family Site', f'RELATED: {THOMAS}'], None),
    'house-unmarked': ([], [f'RELATED: {THOMAS}'], None),
    'reunion': ([], ['PUBLISH: Family Site', f'RELATED: {E1}'], None),
    'town': ([], ['PUBLISH: Family Site', f'RELATED: {FAIRVIEW}'], None),
    'livia-house': ([], ['PUBLISH: Family Site', f'RELATED: {THOMAS}', f'RELATED: {LIVIA}'],
                    None),
    'faces': ([THOMAS], [], None),
}


def _build_catalog(root: Path, photos: dict) -> None:
    """A photo catalog as `fha photoindex` leaves it, written by hand, and
    stamped fresh (the site reads only a fresh catalog)."""
    folder = root / 'photos'
    folder.mkdir(exist_ok=True)
    (root / '.cache').mkdir(exist_ok=True)
    conn = sqlite3.connect(str(root / '.cache' / 'photos.sqlite'))
    conn.executescript(PHOTOS_DDL)
    for i, (name, (people, keywords, sid)) in enumerate(photos.items()):
        path = f'photos/{name}.jpg'
        if _PIL:
            Image.new('RGB', (400, 300), (20 * i % 255, 90, 60)).save(folder / f'{name}.jpg')
        else:
            (folder / f'{name}.jpg').write_bytes(b'x')
        conn.execute('INSERT INTO photos(path, group_id, is_primary, caption, source_id) '
                     'VALUES (?,?,?,?,?)', (path, f'g-{name}', 1, '', sid))
        for kw in keywords + ([f'SOURCE: {sid}'] if sid else []):
            conn.execute('INSERT INTO photo_keywords(path, keyword) VALUES (?,?)', (path, kw))
        for pid in people:
            via = 'face-tag' if name == 'faces' else 'pid-keyword'
            conn.execute('INSERT INTO photo_people(path, person_ref, via) VALUES (?,?,?)',
                         (path, pid, via))
        if name == 'faces':
            conn.execute('INSERT INTO photo_face_regions(path, name, region_type, area_json) '
                         'VALUES (?,?,?,?)', (path, 'Thomas Hartley', 'Face',
                                              '{"X": 0.5, "Y": 0.5, "W": 0.3, "H": 0.4}'))
    conn.commit()
    conn.close()
    future = time.time() + 10_000
    os.utime(root / '.cache' / 'photos.sqlite', (future, future))
    manifest = {path_to_alias(p, 'photos', {}, root): p.stat().st_mtime
                for p in folder.rglob('*') if p.is_file()}
    manifest.update(photoindex_record_manifest(root))
    write_path_manifest(photoindex_manifest_path(root), manifest)


class _PhotoSite(unittest.TestCase):
    """The event-privacy fixture archive (Thomas has died, Livia is living,
    the wedding E1 is at Fairview), with photos, built as a shared site."""
    site_yaml = ''
    linked = False

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        root = cls.root = Path(cls._tmp.name)
        tep.build_fixture_archive(root)
        (root / 'fha.yaml').write_text(
            'roots:\n  documents: documents\n  photos: photos\n' + cls.site_yaml,
            encoding='utf-8')
        (root / 'places' / 'places.yaml').write_text(
            f'- id: {FAIRVIEW}\n  name: Fairview\n', encoding='utf-8')
        event = root / 'events' / f'event_{E1}.md'
        event.write_text(event.read_text(encoding='utf-8').replace(
            'date: 1900\n', f'date: 1900\nplace: "[[{FAIRVIEW}]]"\n', 1), encoding='utf-8')
        tep._source(root, PORCH, 'Porch photo', 'photo', [THOMAS])
        cfg = load_fha_yaml(root)
        index_mod.build_index(root, cfg)
        _build_catalog(root, PHOTOS)
        conn = sqlite3.connect(str(root / '.cache' / 'index.sqlite'))
        conn.row_factory = sqlite3.Row
        cls.addClassCleanup(conn.close)
        cls.out = root / '.cache' / 'site'
        builder = site_mod._SiteBuilder(conn, root, cfg, cls.out, linked=cls.linked)
        cls.addClassCleanup(builder.close)
        builder.prepare()
        with redirect_stdout(io.StringIO()):
            builder.run()
        cls.messages = list(builder.messages)

    def page(self, rel: str) -> str:
        return (self.out / rel).read_text(encoding='utf-8')

    def section(self, html: str, start: str, end: str = '</div>') -> str:
        if start not in html:
            return ''
        i = html.index(start)
        return html[i:html.index(end, i)]


@unittest.skipUnless(_PIL, 'Pillow not installed')
class SharedSitePhotoSelectionTests(_PhotoSite):

    def test_an_unmarked_photo_of_a_person_stays_off_the_shared_site(self):
        thomas = self.page(f'persons/{THOMAS}.html')
        self.assertNotIn(MF('photos/unmarked.jpg'), thomas)

    def test_a_marked_photo_shows_on_the_page_of_the_person_in_it(self):
        strip = self.section(self.page(f'persons/{THOMAS}.html'), 'class="pcards pcards-strip"', '</ul>')
        self.assertIn(MF('photos/marked.jpg'), strip)

    def test_the_mark_is_read_whatever_its_case_and_spacing(self):
        strip = self.section(self.page(f'persons/{THOMAS}.html'), 'class="pcards pcards-strip"', '</ul>')
        self.assertIn(MF('photos/marked-oddly.jpg'), strip)

    def test_a_source_photo_shows_without_a_mark(self):
        strip = self.section(self.page(f'persons/{THOMAS}.html'), 'class="pcards pcards-strip"', '</ul>')
        self.assertIn(MF('photos/porch.jpg'), strip)

    def test_a_related_photo_shows_after_his_own_and_not_as_him_in_it(self):
        strip = self.section(self.page(f'persons/{THOMAS}.html'), 'class="pcards pcards-strip"', '</ul>')
        tiles = re.findall(r'(<a class="pcard is-strip".*?</a>)', strip, re.S)
        house = [t for t in tiles if MF('photos/house.jpg') in t]
        self.assertEqual(len(house), 1)
        self.assertIn('title="Connected to Thomas"', house[0])
        self.assertLess(strip.index(MF('photos/marked.jpg')), strip.index(MF('photos/house.jpg')))

    def test_a_related_photo_needs_the_mark_too(self):
        self.assertNotIn(MF('photos/house-unmarked.jpg'), self.page(f'persons/{THOMAS}.html'))

    def test_a_photo_related_to_a_living_person_is_withheld_everywhere(self):
        for rel in (f'persons/{THOMAS}.html', f'places/{FAIRVIEW}.html', f'events/{E1}.html'):
            self.assertNotIn(MF('photos/livia-house.jpg'), self.page(rel), rel)
        self.assertFalse(list((self.out / 'media').rglob(MF('photos/livia-house.jpg'))))

    def test_an_event_page_shows_the_photos_related_to_it(self):
        self.assertIn(MF('photos/reunion.jpg'), self.page(f'events/{E1}.html'))

    def test_a_place_page_shows_the_photos_related_to_it(self):
        self.assertIn(MF('photos/town.jpg'), self.page(f'places/{FAIRVIEW}.html'))

    def test_a_face_from_an_unmarked_photo_never_becomes_the_portrait(self):
        self.assertFalse(list((self.out / 'media').rglob('faces*')))

    def test_the_build_says_how_many_photos_were_left_out_unmarked(self):
        notes = [m for m in self.messages if 'not marked for the family site' in m]
        self.assertEqual(len(notes), 1, self.messages)
        # unmarked, faces (Thomas's strip) and house-unmarked (connected group).
        self.assertIn('3 photos', notes[0])
        self.assertIn('fha photoindex publish', notes[0])


@unittest.skipUnless(_PIL, 'Pillow not installed')
class AllPhotosSettingTests(_PhotoSite):
    site_yaml = 'site:\n  photos: all\n'

    def test_site_photos_all_shows_every_photo_with_a_home(self):
        thomas = self.page(f'persons/{THOMAS}.html')
        self.assertIn(MF('photos/unmarked.jpg'), thomas)
        self.assertIn(MF('photos/house-unmarked.jpg'), thomas)

    def test_privacy_still_wins_with_all(self):
        self.assertNotIn(MF('photos/livia-house.jpg'), self.page(f'persons/{THOMAS}.html'))

    def test_nothing_is_reported_left_out(self):
        self.assertFalse([m for m in self.messages if 'not marked for the family site' in m])


class LinkedPreviewTests(_PhotoSite):
    linked = True

    def test_the_owners_own_preview_shows_unmarked_photos(self):
        self.assertIn('unmarked.jpg', self.page(f'persons/{THOMAS}.html'))


class KeywordReaderTests(unittest.TestCase):

    def test_publish_keyword_ignores_case_and_spacing(self):
        for kw in ('PUBLISH: Family Site', 'publish:family site', ' Publish :  FAMILY   SITE '):
            self.assertTrue(is_publish_keyword(kw), kw)
        for kw in ('PUBLISH: Family', 'PUBLISHED: Family Site', 'Family Site'):
            self.assertFalse(is_publish_keyword(kw), kw)

    def test_related_reads_person_event_and_place_codes_only(self):
        self.assertEqual(related_keyword_target('RELATED: P-AAAAAAAAAA'), 'p-aaaaaaaaaa')
        self.assertEqual(related_keyword_target('related:e-1111111111'), 'e-1111111111')
        self.assertEqual(related_keyword_target('RELATED: l-aaaaaaaaaa'), 'l-aaaaaaaaaa')
        self.assertIsNone(related_keyword_target('RELATED: s-1111111111'))
        self.assertIsNone(related_keyword_target('RELATED: Grandma'))
        self.assertIsNone(related_keyword_target('p-aaaaaaaaaa'))

    def test_album_names_compare_without_case_or_spacing(self):
        self.assertEqual(album_keyword_name('ALBUM:  The Farm '), 'The Farm')
        self.assertEqual(album_name_key('the  farm'), album_name_key('The Farm'))
        self.assertIsNone(album_keyword_name('ALBUMS: x'))

    def test_site_settings(self):
        self.assertEqual(site_photo_settings({})[:2], ('marked', []))
        self.assertEqual(site_photo_settings({'site': {'photos': 'ALL', 'albums': 'Farm'}})[:2],
                         ('all', ['Farm']))
        mode, albums, warnings = site_photo_settings(
            {'site': {'photos': 'everything', 'albums': ['A', ' ', 'B']}})
        self.assertEqual((mode, albums), ('marked', ['A', 'B']))
        self.assertEqual(len(warnings), 1)


class LintSitePhotoTests(unittest.TestCase):
    """W194 a marked photo with nowhere to live, W195 a listed album nobody
    published, W196 a RELATED: code that names nothing."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        tep.build_fixture_archive(self.root)
        (self.root / 'fha.yaml').write_text(
            'roots:\n  documents: documents\n  photos: photos\n'
            'site:\n  albums: [The Farm, Reunions]\n', encoding='utf-8')
        (self.root / 'places' / 'places.yaml').write_text(
            f'- id: {FAIRVIEW}\n  name: Fairview\n', encoding='utf-8')
        _build_catalog(self.root, {
            'homeless': ([], ['PUBLISH: Family Site'], None),
            'in-album': ([], ['PUBLISH: Family Site', 'ALBUM: the  farm'], None),
            'unlisted-album': ([], ['PUBLISH: Family Site', 'ALBUM: Vacations'], None),
            'tagged': ([THOMAS], ['PUBLISH: Family Site'], None),
            'related': ([], ['PUBLISH: Family Site', f'RELATED: {FAIRVIEW}'], None),
            'bad-code': ([], ['PUBLISH: Family Site', 'RELATED: p-zzzzzzzzzz'], None),
            'not-marked': ([], [], None),
        })

    def codes(self) -> dict[str, list[str]]:
        findings, _reg = lint._run_lint_core(self.root, load_fha_yaml(self.root))
        out: dict[str, list[str]] = {}
        for f in findings:
            if f.code in ('W194', 'W195', 'W196'):
                out.setdefault(f.code, []).append(f'{f.path} {f.message}')
        return out

    def test_a_marked_photo_with_no_home_is_reported(self):
        w194 = ' '.join(self.codes().get('W194', []))
        self.assertIn('homeless', w194)
        self.assertIn('unlisted-album', w194)
        self.assertIn('bad-code', w194)
        for fine in ('tagged', 'related', 'not-marked'):
            self.assertNotIn(f'photos/{fine}.jpg', w194)

    def test_a_photo_in_a_listed_album_has_a_home(self):
        # A listed album is a gallery of its own on the site.
        album_only = [m for m in self.codes().get('W194', []) if 'photos/in-album.jpg' in m]
        self.assertEqual(album_only, [])

    def test_a_listed_album_no_published_photo_carries_is_reported(self):
        w195 = self.codes().get('W195', [])
        self.assertEqual(len(w195), 1, w195)
        self.assertIn('Reunions', w195[0])

    def test_a_related_code_that_names_nothing_is_reported(self):
        w196 = self.codes().get('W196', [])
        self.assertEqual(len(w196), 1, w196)
        self.assertIn('p-zzzzzzzzzz', w196[0])

    def test_no_catalog_means_no_photo_findings(self):
        (self.root / '.cache' / 'photos.sqlite').unlink()
        self.assertEqual(self.codes(), {})


GARDEN = 's-7777777777'
SECRET = 's-8888888888'
HAND_PICKED = {
    # Each way the owner places a photo by hand, each with a reason the
    # shared site would otherwise hold it back.
    'hp-embed': ([], [f'RELATED: {LIVIA}'], None),          # tied to living Livia
    'hp-depicted': ([LIVIA], [], None),                      # shows Livia
    'hp-source': ([LIVIA], [], GARDEN),                      # shows Livia, by code
    'hp-secret': ([], [], SECRET),                           # restricted record
    'hp-portrait': ([LIVIA], [], None),                      # shows Livia
    'hp-hero': ([LIVIA], [f'RELATED: {LIVIA}'], None),      # both
    # Automatic choices keep every hold: a strip photo showing her, and one
    # tied to her.
    'hp-strip': ([THOMAS, LIVIA], ['PUBLISH: Family Site'], None),
    'hp-strip-related': ([THOMAS], ['PUBLISH: Family Site', f'RELATED: {LIVIA}'], None),
}
SHOWS = 'shows someone living'
TIED = 'RELATED:'
KEPT_OFF = 'record is kept off the shared site'


def _hand_picked_archive(root: Path) -> None:
    tep.build_fixture_archive(root)
    (root / 'fha.yaml').write_text(
        'roots:\n  documents: documents\n  photos: photos\nsite:\n  hero: hp-hero.jpg\n',
        encoding='utf-8')
    tep._source(root, GARDEN, 'Garden scan', 'photo', [THOMAS],
                extra='files:\n  - file: photos/hp-source.jpg\n    role: front\n')
    tep._source(root, SECRET, 'Sealed snapshot', 'photo', [THOMAS],
                extra='restricted: true\nfiles:\n  - file: photos/hp-secret.jpg\n    role: front\n')
    thomas = root / 'people' / f'hartley__thomas_{THOMAS}.md'
    text = thomas.read_text(encoding='utf-8').replace(
        'tier: curated\n', 'tier: curated\nprofile_photo: hp-portrait.jpg\n', 1)
    thomas.write_text(text + (
        '\n## Biography\nThomas kept a garden.\n\n![[hp-embed.jpg|The house]]\n\n'
        f'![[{GARDEN}|The garden]]\n\n![[hp-depicted.jpg|A visit]]\n\n'
        f'![[{SECRET}|An old snapshot]]\n'), encoding='utf-8')


@unittest.skipUnless(_PIL, 'Pillow not installed')
class HandPickedPhotoTests(unittest.TestCase):
    """Owner decision on #622: "Hand picked photos should show no matter
    what." A photo placed by hand (an embed, a `profile_photo:`, `site.hero`)
    ships even when it shows a living person, is tied RELATED: to one, or
    comes from a record kept off the site, and the build warns. It opens
    nothing else: no page, name or link for anyone withheld. Strips and the
    source's own page keep every hold."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        root = cls.root = Path(cls._tmp.name)
        _hand_picked_archive(root)
        cfg = load_fha_yaml(root)
        index_mod.build_index(root, cfg)
        _build_catalog(root, HAND_PICKED)
        conn = sqlite3.connect(str(root / '.cache' / 'index.sqlite'))
        conn.row_factory = sqlite3.Row
        cls.addClassCleanup(conn.close)
        cls.out = root / '.cache' / 'site'
        builder = site_mod._SiteBuilder(conn, root, cfg, cls.out, linked=False)
        cls.addClassCleanup(builder.close)
        builder.prepare()
        with redirect_stdout(io.StringIO()):
            builder.run()
        cls.messages = list(builder.messages)
        cls.media = [p.name for p in (cls.out / 'media').rglob('*') if p.is_file()]
        cls.files = {p.relative_to(cls.out).as_posix() for p in cls.out.rglob('*') if p.is_file()}

    def shipped(self, ref: str) -> bool:
        """Was a web copy made for `ref`, the reference as it was placed (a
        file name, or an s- code), or a catalog path for a strip photo?"""
        return MF(ref) in self.media

    def warning(self, stem: str, use: str, why: str) -> list[str]:
        return [m for m in self.messages
                if m.startswith('WARNING') and stem in m and use in m and why in m]

    def page_thomas(self) -> str:
        return (self.out / 'persons' / f'{THOMAS}.html').read_text(encoding='utf-8')

    def test_an_embedded_file_tied_to_a_living_person_ships_with_a_warning(self):
        self.assertTrue(self.shipped('hp-embed.jpg'), self.media)
        self.assertTrue(self.warning('hp-embed', f'persons/{THOMAS}.html', TIED), self.messages)

    def test_an_embedded_file_showing_a_living_person_ships_with_a_warning(self):
        self.assertTrue(self.shipped('hp-depicted.jpg'), self.media)
        self.assertTrue(self.warning('hp-depicted', f'persons/{THOMAS}.html', SHOWS),
                        self.messages)

    def test_a_source_embedded_by_its_code_showing_a_living_person_ships_with_a_warning(self):
        self.assertTrue(self.shipped(GARDEN), self.media)
        self.assertTrue(self.warning('hp-source', f'persons/{THOMAS}.html', SHOWS), self.messages)

    def test_a_photo_from_a_restricted_record_ships_where_placed_with_a_warning(self):
        self.assertTrue(self.shipped(SECRET), self.media)
        self.assertTrue(self.warning('hp-secret', f'persons/{THOMAS}.html', KEPT_OFF), self.messages)
        # ...and opens nothing: the record still has no page and no link.
        self.assertNotIn(f'sources/{SECRET}.html', self.files)
        self.assertNotIn(f'{SECRET}.html', self.page_thomas())

    def test_a_chosen_portrait_showing_a_living_person_ships_with_a_warning(self):
        self.assertTrue(self.shipped('hp-portrait.jpg'), self.media)
        self.assertTrue(self.warning('hp-portrait', 'profile_photo:', SHOWS), self.messages)

    def test_the_banner_showing_a_living_person_ships_with_a_warning(self):
        self.assertTrue(self.shipped('hp-hero.jpg'), self.media)
        self.assertTrue(self.warning('hp-hero', 'site: hero', SHOWS), self.messages)

    def test_no_name_or_link_of_the_living_person_appears(self):
        page = self.page_thomas()
        self.assertNotIn(f'{LIVIA}.html', page)
        self.assertNotIn('Livia', page)
        self.assertNotIn(f'persons/{LIVIA}.html', self.files)
        for m in self.messages:
            if 'because you placed it there' in m:
                self.assertNotIn(LIVIA, m)
                self.assertNotIn('Livia', m)

    def test_the_picture_is_the_stripped_web_copy(self):
        self.assertFalse([f for f in self.files if f.endswith('/hp-depicted.jpg')], self.files)

    def test_a_strip_photo_showing_a_living_person_is_still_withheld(self):
        self.assertFalse(self.shipped('photos/hp-strip.jpg'), self.media)

    def test_a_strip_photo_related_to_a_living_person_is_still_withheld(self):
        self.assertFalse(self.shipped('photos/hp-strip-related.jpg'), self.media)

    def test_the_source_page_itself_still_withholds_it(self):
        # The catalog tags Livia in its only picture, so the photograph names
        # a living person and, with no fact the site keeps, stays out whole
        # (SPEC 21); only the owner's own placing ships the picture.
        self.assertFalse((self.out / 'sources' / f'{GARDEN}.html').exists())


class HandPickedLintTests(unittest.TestCase):

    def test_each_hand_picked_use_gets_a_warning(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            _hand_picked_archive(root)
            _build_catalog(root, HAND_PICKED)
            findings, _reg = lint._run_lint_core(root, load_fha_yaml(root))
            w197 = [f for f in findings if f.code == 'W197']
            text = ' '.join(f.message for f in w197)
            self.assertTrue(all(f.severity == 'W' for f in w197))
            for ref in ('hp-hero.jpg', 'hp-portrait.jpg', 'hp-embed.jpg', 'hp-depicted.jpg',
                        GARDEN, SECRET):
                self.assertIn(ref, text)
            self.assertNotIn('hp-strip', text)
            self.assertNotIn(LIVIA, text)


def _build_site(root: Path, photos):
    """Index, a hand-built catalog (or none), and a shared build of `root`."""
    cfg = load_fha_yaml(root)
    index_mod.build_index(root, cfg)
    if photos is not None:
        _build_catalog(root, photos)
    conn = sqlite3.connect(str(root / '.cache' / 'index.sqlite'))
    conn.row_factory = sqlite3.Row
    out = root / '.cache' / 'site'
    builder = site_mod._SiteBuilder(conn, root, cfg, out, linked=False)
    try:
        builder.prepare()
        with redirect_stdout(io.StringIO()):
            builder.run()
        return out, list(builder.messages)
    finally:
        builder.close()
        conn.close()


def _fixture(root: Path) -> None:
    tep.build_fixture_archive(root)
    (root / 'fha.yaml').write_text(
        'roots:\n  documents: documents\n  photos: photos\n', encoding='utf-8')


SEALED_DOC = 's-9999999999'


def _sealed_letter(root: Path) -> None:
    """A restricted letter whose scan lives under documents/, placed by hand
    in Thomas's biography by its code."""
    doc = root / 'documents' / 'letter'
    doc.mkdir(parents=True, exist_ok=True)
    if _PIL:
        Image.new('RGB', (300, 200), (10, 20, 30)).save(doc / f'sealed-letter_{SEALED_DOC}.jpg')
    tep._source(root, SEALED_DOC, 'Sealed letter', 'letter', [THOMAS],
                extra=f'restricted: true\nfiles:\n  - file: documents/letter/'
                      f'sealed-letter_{SEALED_DOC}.jpg\n    role: front\n')
    thomas = root / 'people' / f'hartley__thomas_{THOMAS}.md'
    thomas.write_text(thomas.read_text(encoding='utf-8')
                      + f'\n## Biography\nHe wrote.\n\n![[{SEALED_DOC}|A letter]]\n',
                      encoding='utf-8')


@unittest.skipUnless(_PIL, 'Pillow not installed')
class HandPickedWarningPlaceTests(unittest.TestCase):
    """The warning for a hand-placed photo names the page it is on, even on
    pages that are not a person, event, place or source page (#622 audit C1)."""

    def test_discoveries_and_surname_notes_are_named(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            _fixture(root)
            (root / 'notes' / 'surnames').mkdir(parents=True)
            (root / 'notes' / 'discoveries.md').write_text(
                '# Discoveries\n\n- 2026-10-02: Found the visit photo.\n\n'
                '![[disc-livia.jpg|A visit]]\n', encoding='utf-8')
            (root / 'notes' / 'surnames' / 'hartley.md').write_text(
                '---\n---\nThe Hartleys.\n\n![[surname-livia.jpg|Cousins]]\n', encoding='utf-8')
            _out, msgs = _build_site(root, {'disc-livia': ([LIVIA], [], None),
                                            'surname-livia': ([LIVIA], [], None)})
            warned = [m for m in msgs if 'because you placed it there' in m]
            disc = [m for m in warned if 'disc-livia' in m]
            surname = [m for m in warned if 'surname-livia' in m]
            self.assertTrue(disc and all('discoveries.html' in m or 'index.html' in m for m in disc),
                            warned)
            self.assertTrue(any('discoveries.html' in m for m in disc), warned)
            self.assertTrue(surname and all('surnames/hartley.html' in m for m in surname), warned)
            self.assertFalse([m for m in warned if 'events/' in m], warned)
            w197 = ' '.join(f.message for f in lint._run_lint_core(root, load_fha_yaml(root))[0]
                            if f.code == 'W197')
            self.assertIn('disc-livia.jpg', w197)
            self.assertIn('surname-livia.jpg', w197)


@unittest.skipUnless(_PIL, 'Pillow not installed')
class SealedDocumentByCodeTests(unittest.TestCase):
    """`![[s-…]]` of a restricted record whose scan sits under documents/
    (#622 audit C2, N1, N2)."""

    def test_one_warning_no_code_in_the_address_and_lint_sees_it(self):
        for with_catalog in (True, False):
            with self.subTest(with_catalog=with_catalog), tempfile.TemporaryDirectory() as d:
                root = Path(d)
                _fixture(root)
                _sealed_letter(root)
                out, msgs = _build_site(root, {'other': ([THOMAS], [], None)}
                                        if with_catalog else None)
                warned = [m for m in msgs if 'because you placed it there' in m]
                self.assertEqual(len(warned), 1, warned)          # N2: one per file
                media = [p.relative_to(out).as_posix() for p in (out / 'media').rglob('*')
                         if p.is_file()]
                self.assertTrue(media, media)
                self.assertFalse([m for m in media if SEALED_DOC in m or 'letter' in m], media)  # N1
                page = (out / 'persons' / f'{THOMAS}.html').read_text(encoding='utf-8')
                self.assertNotIn(SEALED_DOC, page)
                w197 = [f.message for f in lint._run_lint_core(root, load_fha_yaml(root))[0]
                        if f.code == 'W197']
                self.assertTrue([m for m in w197 if SEALED_DOC in m and 'kept off' in m], w197)


@unittest.skipUnless(_PIL, 'Pillow not installed')
class WebCopyNameTests(unittest.TestCase):
    """No web copy's address carries the file's own name (#622 audit N1)."""

    def test_strip_and_hand_placed_copies_are_named_by_hash(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            _fixture(root)
            thomas = root / 'people' / f'hartley__thomas_{THOMAS}.md'
            thomas.write_text(thomas.read_text(encoding='utf-8')
                              + '\n## Biography\nThe day.\n\n![[jane-smith-wedding.jpg|A day]]\n',
                              encoding='utf-8')
            out, _msgs = _build_site(root, {
                'jane-smith-wedding': ([], [], None),
                'bob-jones-picnic': ([THOMAS], ['PUBLISH: Family Site'], None)})
            media = [p.name for p in (out / 'media').rglob('*') if p.is_file()]
            # Two photos: the strip's copy of the marked one shares its name
            # with its gallery tile's small picture (media/thumbs/).
            self.assertEqual(len(set(media)), 2, media)
            for name in media:
                self.assertRegex(name, r'^[0-9a-f]{16}\.jpg$')


@unittest.skipUnless(_PIL, 'Pillow not installed')
class LeftOutCountTests(unittest.TestCase):
    """The "left out" line counts only photos marking would publish (#622 C5)."""

    def test_a_photo_showing_a_living_person_is_not_counted(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            _fixture(root)
            _out, msgs = _build_site(root, {'with-livia': ([THOMAS, LIVIA], [], None),
                                            'plain': ([THOMAS], [], None)})
            notes = [m for m in msgs if 'not marked for the family site' in m]
            self.assertEqual(len(notes), 1, msgs)
            self.assertIn('1 photo ', notes[0])


@unittest.skipUnless(_PIL, 'Pillow not installed')
class FiledWithoutKeywordTests(unittest.TestCase):
    """A photo a source record lists in `files:` is a source photo even when
    the file has no SOURCE: keyword (Codex P2 on #622)."""

    def _archive(self, root: Path) -> None:
        _fixture(root)
        tep._source(root, 's-7777777777', 'Porch photo', 'photo', [THOMAS],
                    extra='files:\n  - file: photos/porch-by-hand.jpg\n    role: front\n')

    def test_the_strip_shows_it_without_a_mark(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            self._archive(root)
            out, msgs = _build_site(root, {'porch-by-hand': ([THOMAS], [], None)})
            page = (out / 'persons' / f'{THOMAS}.html').read_text(encoding='utf-8')
            self.assertIn(MF('photos/porch-by-hand.jpg'), page)
            self.assertFalse([m for m in msgs if 'not marked for the family site' in m], msgs)

    def test_lint_and_publish_treat_it_as_a_source(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            self._archive(root)
            index_mod.build_index(root, load_fha_yaml(root))
            _build_catalog(root, {'porch-by-hand': ([], ['PUBLISH: Family Site'], None)})
            w194 = [f.message for f in lint._run_lint_core(root, load_fha_yaml(root))[0]
                    if f.code == 'W194']
            self.assertEqual(w194, [])
            import photoindex
            plan = photoindex.run_publish_plan(root, load_fha_yaml(root), ['photos/porch-by-hand.jpg'])
            self.assertEqual(plan['sources'], ['photos/porch-by-hand.jpg'])
            self.assertEqual(plan['plan'], [])


@unittest.skipUnless(_PIL, 'Pillow not installed')
class LiteralFileNameTests(unittest.TestCase):
    """A `_` in a hand-placed file name is a character, not a wildcard (sweep
    of Codex P1 on #622)."""

    def test_an_embed_never_finds_a_photo_that_only_matches_by_wildcard(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            _fixture(root)
            thomas = root / 'people' / f'hartley__thomas_{THOMAS}.md'
            thomas.write_text(thomas.read_text(encoding='utf-8')
                              + '\n## Biography\nThe day.\n\n![[a_b.jpg|A day]]\n',
                              encoding='utf-8')
            out, _msgs = _build_site(root, {'aXb': ([LIVIA], [], None)})
            # Only aXb.jpg exists; a_b.jpg must not be read as a pattern for it.
            self.assertFalse(list((out / 'media').rglob('*.jpg')) if (out / 'media').is_dir()
                             else [])


SEALED_PHOTO = 's-6565656565'


def _group_catalog(root: Path, rows) -> None:
    """A catalog whose rows share groups: (path, group, people, keywords,
    source id, face name or None)."""
    folder = root / 'photos'
    folder.mkdir(exist_ok=True)
    (root / '.cache').mkdir(exist_ok=True)
    conn = sqlite3.connect(str(root / '.cache' / 'photos.sqlite'))
    conn.executescript(PHOTOS_DDL)
    for i, (path, group, people, keywords, sid, face) in enumerate(rows):
        Image.new('RGB', (400, 300), (30 * i % 255, 90, 60)).save(root / path)
        conn.execute('INSERT INTO photos(path, group_id, is_primary, caption, source_id) '
                     'VALUES (?,?,?,?,?)', (path, group, 1 if i == 0 else 0, '', sid))
        for kw in keywords:
            conn.execute('INSERT INTO photo_keywords(path, keyword) VALUES (?,?)', (path, kw))
        for pid in people:
            conn.execute('INSERT INTO photo_people(path, person_ref, via) VALUES (?,?,?)',
                         (path, pid, 'face-tag' if face else 'pid-keyword'))
        if face:
            conn.execute('INSERT INTO photo_face_regions(path, name, region_type, area_json) '
                         'VALUES (?,?,?,?)', (path, face, 'Face',
                                              '{"X": 0.5, "Y": 0.5, "W": 0.3, "H": 0.4}'))
    conn.commit()
    conn.close()
    future = time.time() + 10_000
    os.utime(root / '.cache' / 'photos.sqlite', (future, future))
    manifest = {path_to_alias(p, 'photos', {}, root): p.stat().st_mtime
                for p in folder.rglob('*') if p.is_file()}
    manifest.update(photoindex_record_manifest(root))
    write_path_manifest(photoindex_manifest_path(root), manifest)


@unittest.skipUnless(_PIL, 'Pillow not installed')
class SealedVersionTests(unittest.TestCase):
    """A restricted source lists the front of a photo; a restored copy in the
    same group is not listed. The copy is the sealed photo too, so no strip or
    face crop shows it (#622 delta audit R1)."""

    def _build(self, keyword_on_front: bool):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        root = Path(d.name)
        _fixture(root)
        tep._source(root, SEALED_PHOTO, 'Sealed photo', 'photo', [THOMAS],
                    extra='restricted: true\nfiles:\n  - file: photos/sealed.jpg\n'
                          '    role: front\n')
        cfg = load_fha_yaml(root)
        index_mod.build_index(root, cfg)
        _group_catalog(root, [
            ('photos/sealed.jpg', 'g-s', [THOMAS],
             [f'SOURCE: {SEALED_PHOTO}'] if keyword_on_front else [],
             SEALED_PHOTO if keyword_on_front else None, 'Thomas Hartley'),
            ('photos/sealed-restored.jpg', 'g-s', [THOMAS], ['PUBLISH: Family Site'], None,
             'Thomas Hartley'),
        ])
        conn = sqlite3.connect(str(root / '.cache' / 'index.sqlite'))
        conn.row_factory = sqlite3.Row
        out = root / '.cache' / 'site'
        builder = site_mod._SiteBuilder(conn, root, cfg, out, linked=False)
        try:
            builder.prepare()
            with redirect_stdout(io.StringIO()):
                builder.run()
        finally:
            builder.close()
            conn.close()
        return out

    def test_the_restored_copy_stays_off_the_strip_and_faces(self):
        for keyword_on_front in (False, True):
            with self.subTest(keyword_on_front=keyword_on_front):
                out = self._build(keyword_on_front)
                media = [p.relative_to(out).as_posix() for p in (out / 'media').rglob('*')
                         if p.is_file()] if (out / 'media').is_dir() else []
                self.assertEqual(media, [])
                page = (out / 'persons' / f'{THOMAS}.html').read_text(encoding='utf-8')
                self.assertNotIn(MF('photos/sealed-restored.jpg'), page)


class W197PublishedWritingOnlyTests(unittest.TestCase):
    """W197 reads only the writing the site prints: a picture in a private
    fence or an unaccepted AI draft never ships, so it draws no warning
    (Codex P2 on #622)."""

    def test_fenced_and_drafted_pictures_are_not_reported(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            _fixture(root)
            thomas = root / 'people' / f'hartley__thomas_{THOMAS}.md'
            thomas.write_text(thomas.read_text(encoding='utf-8') + (
                '\n## Biography\nHe kept bees.\n\n<!-- private -->\n![[fenced.jpg|Kept home]]\n'
                '<!-- /private -->\n\n![[shown.jpg|Shown]]\n\n'
                # A draft runs back to the heading above it (SPEC §16c).
                '## Stories\n![[drafted.jpg|A draft]]\n\n'
                '<!-- AI-DRAFT 2026-12-02 test-model - seeded -->\n\n'
                '## Research Notes\n![[notes.jpg|Never published]]\n'), encoding='utf-8')
            _build_catalog(root, {name: ([LIVIA], [], None)
                                  for name in ('fenced', 'drafted', 'shown', 'notes')})
            w197 = ' '.join(f.message for f in lint._run_lint_core(root, load_fha_yaml(root))[0]
                            if f.code == 'W197')
            self.assertIn('shown.jpg', w197)
            for kept in ('fenced.jpg', 'drafted.jpg', 'notes.jpg'):
                self.assertNotIn(kept, w197)


DUP = 'p-hhhhhhhhhh'


@unittest.skipUnless(_PIL, 'Pillow not installed')
class RelatedToMergedPersonTests(unittest.TestCase):
    """A RELATED: code naming a person merged away belongs to the survivor
    (Codex P2 on #622)."""

    def test_the_survivor_shows_it_and_lint_knows_the_code(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            _fixture(root)
            tep._person(root, DUP, 'Tom Dup', extra=f'status: merged\nmerged_into: {THOMAS}\n')
            out, _msgs = _build_site(root, {
                'old-house': ([], ['PUBLISH: Family Site', f'RELATED: {DUP}'], None)})
            page = (out / 'persons' / f'{THOMAS}.html').read_text(encoding='utf-8')
            self.assertIn('Connected to', page)
            self.assertIn(MF('photos/old-house.jpg'), page)
            codes = {f.code for f in lint._run_lint_core(root, load_fha_yaml(root))[0]}
            self.assertNotIn('W196', codes)
            self.assertNotIn('W194', codes)

    def test_a_code_kept_only_in_the_survivors_aliases_is_known_to_lint(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            _fixture(root)
            thomas = root / 'people' / f'hartley__thomas_{THOMAS}.md'
            thomas.write_text(thomas.read_text(encoding='utf-8').replace(
                'tier: curated\n', f'tier: curated\naliases: [{DUP}]\n', 1), encoding='utf-8')
            index_mod.build_index(root, load_fha_yaml(root))
            _build_catalog(root, {'old-house': ([], ['PUBLISH: Family Site', f'RELATED: {DUP}'],
                                                None)})
            codes = {f.code for f in lint._run_lint_core(root, load_fha_yaml(root))[0]}
            self.assertNotIn('W196', codes)


BETH = tep.BETH          # a person who asked to be left out (restricted: by-request)
DNA_SRC = 's-5454545454'


@unittest.skipUnless(_PIL, 'Pillow not installed')
class HandPlacedOverridesEveryHoldTests(unittest.TestCase):
    """Owner, 2026-12-03: "human edits beat everything. But still warn." A
    picture placed by hand shows a person who asked to be left out, and DNA
    evidence too, each with the reason in the warning and in W197, naming
    no one and opening nothing else."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        root = cls.root = Path(cls._tmp.name)
        _fixture(root)
        dna_dir = root / 'documents' / 'dna'
        dna_dir.mkdir(parents=True)
        Image.new('RGB', (300, 200), (90, 20, 30)).save(dna_dir / f'chart_{DNA_SRC}.jpg')
        tep._source(root, DNA_SRC, 'DNA match chart', 'dna', [THOMAS],
                    extra=f'restricted: true\nfiles:\n  - file: documents/dna/chart_{DNA_SRC}.jpg\n'
                          '    role: front\n')
        thomas = root / 'people' / f'hartley__thomas_{THOMAS}.md'
        thomas.write_text(thomas.read_text(encoding='utf-8') + (
            '\n## Biography\nHe and his sister.\n\n![[beth.jpg|Siblings]]\n\n'
            '![[beth-house.jpg|The house]]\n\n'
            f'![[{DNA_SRC}|A match]]\n'), encoding='utf-8')
        cls.out, cls.msgs = _build_site(root, {
            'beth': ([BETH], [], None),
            'beth-house': ([], [f'RELATED: {BETH}'], None),
            'beth-strip': ([THOMAS, BETH], ['PUBLISH: Family Site'], None)})
        cls.media = [p.name for p in (cls.out / 'media').rglob('*') if p.is_file()]
        cls.page = (cls.out / 'persons' / f'{THOMAS}.html').read_text(encoding='utf-8')
        cls.w197 = [f.message for f in lint._run_lint_core(root, load_fha_yaml(root))[0]
                    if f.code == 'W197']

    def warned(self, photo: str, why: str) -> list[str]:
        return [m for m in self.msgs if 'because you placed it there' in m
                and photo in m and why in m]

    def test_a_picture_of_a_person_who_asked_to_be_left_out_ships_with_the_reason(self):
        self.assertIn(MF('beth.jpg'), self.media)
        self.assertTrue(self.warned('beth.jpg', 'a person who asked to be left out'), self.msgs)
        self.assertTrue([m for m in self.w197 if 'beth.jpg' in m
                         and 'a person who asked to be left out' in m], self.w197)

    def test_a_picture_tied_to_them_ships_with_the_reason(self):
        self.assertIn(MF('beth-house.jpg'), self.media)
        self.assertTrue(self.warned('beth-house.jpg', 'RELATED: to a person who asked to be left out'),
                        self.msgs)

    def test_a_picture_of_dna_evidence_ships_with_the_reason(self):
        self.assertIn(MF(DNA_SRC), self.media)
        self.assertTrue(self.warned(f'chart_{DNA_SRC}.jpg', 'DNA evidence'), self.msgs)
        self.assertTrue([m for m in self.w197 if DNA_SRC in m and 'DNA evidence' in m], self.w197)

    def test_nothing_else_opens_and_no_one_is_named(self):
        self.assertFalse((self.out / 'persons' / f'{BETH}.html').exists())
        self.assertFalse((self.out / 'sources' / f'{DNA_SRC}.html').exists())
        self.assertNotIn(BETH, self.page)
        self.assertNotIn('Beth', self.page)
        self.assertNotIn(DNA_SRC, self.page)
        for m in self.msgs + self.w197:
            if 'placed it' in m:
                self.assertNotIn(BETH, m)
                self.assertNotIn('Beth', m)

    def test_a_strip_still_withholds_them(self):
        self.assertNotIn(MF('photos/beth-strip.jpg'), self.media)


def _built(root: Path):
    cfg = load_fha_yaml(root)
    conn = sqlite3.connect(str(root / '.cache' / 'index.sqlite'))
    conn.row_factory = sqlite3.Row
    out = root / '.cache' / 'site'
    builder = site_mod._SiteBuilder(conn, root, cfg, out, linked=False)
    try:
        builder.prepare()
        with redirect_stdout(io.StringIO()):
            builder.run()
        return out, list(builder.messages)
    finally:
        builder.close()
        conn.close()


@unittest.skipUnless(_PIL, 'Pillow not installed')
class SameNameIsNotASourceSelectionTests(unittest.TestCase):
    """A private source lists photos/old/IMG_0001.jpg, which cannot be found.
    An unrelated marked photo whose file is also called IMG_0001.jpg ships
    whole: a file name alone never makes a photo a source's (owner decision
    on #622)."""

    def test_an_unrelated_photo_sharing_the_name_ships_when_marked(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            _fixture(root)
            tep._source(root, SEALED_PHOTO, 'Sealed photo', 'photo', [THOMAS],
                        extra='restricted: true\nfiles:\n  - file: photos/old/IMG_0001.jpg\n'
                              '    role: front\n')
            index_mod.build_index(root, load_fha_yaml(root))
            (root / 'photos' / 'a').mkdir(parents=True)
            (root / 'photos' / 'b').mkdir(parents=True)
            pub = ['PUBLISH: Family Site']
            _group_catalog(root, [
                ('photos/a/IMG_0001.jpg', 'g-a', [THOMAS], pub, None, None),
                ('photos/a/front.jpg', 'g-a', [THOMAS], pub, None, None),
                ('photos/b/IMG_0001.jpg', 'g-b', [THOMAS], pub, None, None),
            ])
            out, msgs = _built(root)
            media = {p.name for p in (out / 'media').rglob('*') if p.is_file()}
            # Each group shows once, by its primary (first) file.
            self.assertIn(MF('photos/a/IMG_0001.jpg'), media)
            self.assertIn(MF('photos/b/IMG_0001.jpg'), media)
            self.assertFalse([m for m in msgs if 'left out of the site' in m], msgs)
            w = [f.message for f in lint._run_lint_core(root, load_fha_yaml(root))[0]
                 if f.code in ('W194', 'W197')]
            self.assertEqual(w, [])


@unittest.skipUnless(_PIL, 'Pillow not installed')
class SourcePageOmissionNoteTests(unittest.TestCase):
    """A public source's own picture held back because a sealed record holds
    another version of the same photo says only that the picture stays in the
    archive; it never claims a living person is in it (#622 round 3)."""

    def test_the_note_is_neutral(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            _fixture(root)
            pub_sid = 's-6767676767'
            tep._source(root, pub_sid, 'Porch photo', 'photo', [THOMAS],
                        extra='files:\n  - file: photos/porch.jpg\n    role: front\n')
            tep._source(root, SEALED_PHOTO, 'Sealed crop', 'photo', [THOMAS],
                        extra='restricted: true\nfiles:\n  - file: photos/porch-crop.jpg\n'
                              '    role: front\n')
            index_mod.build_index(root, load_fha_yaml(root))
            _group_catalog(root, [
                ('photos/porch.jpg', 'g-p', [], [f'SOURCE: {pub_sid}'], pub_sid, None),
                ('photos/porch-crop.jpg', 'g-p', [], [f'SOURCE: {SEALED_PHOTO}'], SEALED_PHOTO,
                 None)])
            out, _msgs = _built(root)
            page = (out / 'sources' / f'{pub_sid}.html').read_text(encoding='utf-8')
            self.assertIn('image kept in the archive', page)
            article = page.split('<article', 1)[1].split('</article>', 1)[0]
            self.assertNotIn('living', article.lower())


@unittest.skipUnless(_PIL, 'Pillow not installed')
class MovedSealedPhotoWarningTests(unittest.TestCase):
    """A private record lists photos/old/sealed1.jpg, gone from there; a
    marked photos/new/sealed1.jpg with no SOURCE: keyword ships (a name alone
    proves nothing), but the build and lint ask the owner to check it (#622
    round 4)."""

    def test_the_build_and_lint_warn_and_name_no_record(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            _fixture(root)
            tep._source(root, SEALED_PHOTO, 'Sealed snapshot', 'photo', [THOMAS],
                        extra='restricted: true\nfiles:\n  - file: photos/old/sealed1.jpg\n'
                              '    role: front\n')
            index_mod.build_index(root, load_fha_yaml(root))
            (root / 'photos' / 'new').mkdir(parents=True)
            _group_catalog(root, [('photos/new/sealed1.jpg', 'g-n', [THOMAS],
                                   ['PUBLISH: Family Site'], None, None)])
            out, msgs = _built(root)
            media = {p.name for p in (out / 'media').rglob('*') if p.is_file()}
            self.assertIn(MF('photos/new/sealed1.jpg'), media)
            said = [m for m in msgs if 'cannot be found' in m and 'sealed1.jpg' in m]
            self.assertEqual(len(said), 1, msgs)
            self.assertIn(f'persons/{THOMAS}.html', said[0])
            self.assertIn('fha reconcile', said[0])
            findings = lint._run_lint_core(root, load_fha_yaml(root))[0]
            w199 = [f.message for f in findings if f.code == 'W199']
            self.assertEqual(len(w199), 1, w199)
            for m in said + w199:
                self.assertNotIn(SEALED_PHOTO, m)
                self.assertNotIn('Sealed snapshot', m)
            e011 = [f.message for f in findings if f.code == 'E011' and 'sealed1.jpg' in f.message]
            self.assertTrue(e011 and 'same-named candidates' in e011[0], e011)

    def test_no_warning_when_the_listed_file_is_on_disk(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            _fixture(root)
            tep._source(root, SEALED_PHOTO, 'Sealed snapshot', 'photo', [THOMAS],
                        extra='restricted: true\nfiles:\n  - file: photos/old/sealed1.jpg\n'
                              '    role: front\n')
            index_mod.build_index(root, load_fha_yaml(root))
            (root / 'photos' / 'new').mkdir(parents=True)
            (root / 'photos' / 'old').mkdir(parents=True)
            _group_catalog(root, [('photos/new/sealed1.jpg', 'g-n', [THOMAS],
                                   ['PUBLISH: Family Site'], None, None),
                                  ('photos/old/sealed1.jpg', 'g-o', [], [], None, None)])
            _out, msgs = _built(root)
            self.assertFalse([m for m in msgs if 'cannot be found' in m], msgs)
            codes = {f.code for f in lint._run_lint_core(root, load_fha_yaml(root))[0]}
            self.assertNotIn('W199', codes)


class W197OnlyPublishedPagesTests(unittest.TestCase):
    """W197 counts only writing on a page the shared site builds (Codex P2
    on #622): a living relative's own biography, a story without
    `share: true`, or a restricted source never ships its pictures."""

    def test_unbuilt_pages_draw_no_warning(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            _fixture(root)
            livia = next((root / 'people').glob(f'*_{LIVIA}.md'))
            livia.write_text(livia.read_text(encoding='utf-8')
                             + '\n## Biography\nShe gardens.\n\n![[livia-own.jpg|Her]]\n',
                             encoding='utf-8')
            (root / 'notes' / 'narratives').mkdir(parents=True)
            (root / 'notes' / 'narratives' / 'kept-home.md').write_text(
                '---\ntitle: Kept home\n---\n![[kept-story.jpg|Home]]\n', encoding='utf-8')
            tep._source(root, 's-4343434343', 'Private notes', 'notes', [THOMAS],
                        extra='restricted: true\n')
            src = next((root / 'sources').rglob('*_s-4343434343.md'))
            src.write_text(src.read_text(encoding='utf-8') + '\n![[sealed-notes.jpg|x]]\n',
                           encoding='utf-8')
            thomas = root / 'people' / f'hartley__thomas_{THOMAS}.md'
            thomas.write_text(thomas.read_text(encoding='utf-8')
                              + '\n## Biography\nHe gardened.\n\n![[thomas-shown.jpg|Him]]\n',
                              encoding='utf-8')
            _build_catalog(root, {name: ([LIVIA], [], None) for name in (
                'livia-own', 'kept-story', 'sealed-notes', 'thomas-shown')})
            w197 = ' '.join(f.message for f in lint._run_lint_core(root, load_fha_yaml(root))[0]
                            if f.code == 'W197')
            self.assertIn('thomas-shown.jpg', w197)
            for unbuilt in ('livia-own.jpg', 'kept-story.jpg', 'sealed-notes.jpg'):
                self.assertNotIn(unbuilt, w197)


class W197ResolvesLikeTheSiteTests(unittest.TestCase):
    """A path reference reaches that photo only; a bare name reaches the
    photos with that name only when no photo has the path (Codex P2 on #622)."""

    def test_an_exact_path_does_not_borrow_a_same_named_photo(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            _fixture(root)
            (root / 'photos' / 'a').mkdir(parents=True)
            (root / 'photos' / 'b').mkdir(parents=True)
            thomas = root / 'people' / f'hartley__thomas_{THOMAS}.md'
            thomas.write_text(thomas.read_text(encoding='utf-8')
                              + '\n## Biography\nA visit.\n\n![[photos/a/visit.jpg|Visit]]\n',
                              encoding='utf-8')
            _group_catalog(root, [('photos/a/visit.jpg', 'g-a', [THOMAS], [], None, None),
                                  ('photos/b/visit.jpg', 'g-b', [LIVIA], [], None, None)])
            w197 = [f.message for f in lint._run_lint_core(root, load_fha_yaml(root))[0]
                    if f.code == 'W197']
            self.assertEqual(w197, [])


@unittest.skipUnless(_PIL, 'Pillow not installed')
class W199AllPhotosModeTests(unittest.TestCase):
    """With `site: photos: all` an unmarked photo with a place ships, so a
    moved sealed photo among them gets W199 too (#622 round 5)."""

    def test_an_unmarked_photo_gets_w199_under_photos_all(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            _fixture(root)
            (root / 'fha.yaml').write_text(
                'roots:\n  documents: documents\n  photos: photos\nsite:\n  photos: all\n',
                encoding='utf-8')
            tep._source(root, SEALED_PHOTO, 'Sealed snapshot', 'photo', [THOMAS],
                        extra='restricted: true\nfiles:\n  - file: photos/old/sealed1.jpg\n'
                              '    role: front\n')
            index_mod.build_index(root, load_fha_yaml(root))
            (root / 'photos' / 'new').mkdir(parents=True)
            _group_catalog(root, [('photos/new/sealed1.jpg', 'g-n', [THOMAS], [], None, None)])
            codes = [f.code for f in lint._run_lint_core(root, load_fha_yaml(root))[0]]
            self.assertIn('W199', codes)


@unittest.skipUnless(_PIL, 'Pillow not installed')
class W197MatchesTheSiteTests(unittest.TestCase):
    """W197 speaks about exactly the hand-placed pictures the shared site
    ships: a picture showing living Livia is placed in every event story,
    person biography and source record of the event-privacy fixture; the
    site's own build decides which ship (#622 round 5)."""

    def test_no_false_warning_and_none_missed(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            tep.build_fixture_archive(root)
            (root / 'fha.yaml').write_text(
                'roots:\n  documents: documents\n  photos: photos\n', encoding='utf-8')
            photos = {}
            for f in sorted((root / 'events').glob('*.md')):
                name = 'ev-' + re.search(r'e-[0-9a-z]{10}', f.name).group(0)
                photos[name] = ([LIVIA], [], None)
                t = f.read_text(encoding='utf-8')
                if '## Story\n' in t:
                    t = t.replace('## Story\n', f'## Story\n![[{name}.jpg|x]]\n\n', 1)
                else:
                    t += f'\n## Story\n![[{name}.jpg|x]]\n'
                f.write_text(t, encoding='utf-8')
            for f in sorted((root / 'people').glob('*.md')):
                name = 'pe-' + re.search(r'p-[0-9a-z]{10}', f.name).group(0)
                photos[name] = ([LIVIA], [], None)
                f.write_text(f.read_text(encoding='utf-8')
                             + f'\n## Biography\nText.\n\n![[{name}.jpg|x]]\n', encoding='utf-8')
            for f in sorted((root / 'sources').rglob('*.md')):
                name = 'so-' + re.search(r's-[0-9a-z]{10}', f.name).group(0)
                photos[name] = ([LIVIA], [], None)
                f.write_text(f.read_text(encoding='utf-8') + f'\n## Notes\n![[{name}.jpg|x]]\n',
                             encoding='utf-8')
            index_mod.build_index(root, load_fha_yaml(root))
            _build_catalog(root, photos)
            _out, msgs = _built(root)
            shipped = {m.group(1) for m in (
                re.search(r'photos/((?:ev|pe|so)-[a-z0-9-]+)\.jpg is on the shared site', x)
                for x in msgs) if m}
            linted = {m.group(1) for m in (
                re.search(r'photo ((?:ev|pe|so)-[a-z0-9-]+)\.jpg', f.message)
                for f in lint._run_lint_core(root, load_fha_yaml(root))[0] if f.code == 'W197')
                if m}
            self.assertTrue(shipped)
            self.assertEqual(sorted(linted - shipped), [], 'W197 about pictures the site never ships')
            self.assertEqual(sorted(shipped - linted), [], 'shipped pictures W197 missed')


@unittest.skipUnless(_PIL, 'Pillow not installed')
class HandPlacedCopyOfSealedPhotoTests(unittest.TestCase):
    """A hand-placed restored copy whose physical photo holds a sealed
    record's file ships with the private-record warning whether the photo
    catalog is fresh or out of date (Codex P2 on #622, round 5)."""

    def _build(self, stale: bool) -> list[str]:
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        root = Path(d.name)
        _fixture(root)
        tep._source(root, SEALED_PHOTO, 'Sealed photo', 'photo', [THOMAS],
                    extra='restricted: true\nfiles:\n  - file: photos/sealed.jpg\n'
                          '    role: front\n')
        thomas = root / 'people' / f'hartley__thomas_{THOMAS}.md'
        thomas.write_text(thomas.read_text(encoding='utf-8')
                          + '\n## Biography\nRestored.\n\n![[sealed-restored.jpg|Restored]]\n',
                          encoding='utf-8')
        index_mod.build_index(root, load_fha_yaml(root))
        _group_catalog(root, [
            ('photos/sealed.jpg', 'g-s', [], [f'SOURCE: {SEALED_PHOTO}'], SEALED_PHOTO, None),
            ('photos/sealed-restored.jpg', 'g-s', [], [], None, None)])
        if stale:
            long_ago = time.time() - 100_000
            os.utime(root / '.cache' / 'photos.sqlite', (long_ago, long_ago))
        out, msgs = _built(root)
        self.assertIn(MF('sealed-restored.jpg'),
                      {p.name for p in (out / 'media').rglob('*') if p.is_file()})
        return [m for m in msgs if 'because you placed it there' in m
                and 'sealed-restored.jpg' in m and 'kept off the shared site' in m]

    def test_fresh_catalog_warns(self):
        self.assertEqual(len(self._build(stale=False)), 1)

    def test_out_of_date_catalog_warns(self):
        self.assertEqual(len(self._build(stale=True)), 1)


BIRTH_CERT = 's-3232323232'


@unittest.skipUnless(_PIL, 'Pillow not installed')
class W197SourceHeldForALivingPersonTests(unittest.TestCase):
    """A living relative's birth certificate: not restricted, but the shared
    site withholds it because it is her own birth. Its scan placed by hand in
    her late grandfather's biography ships with a warning, and W197 says so
    too, with or without a photo catalog (Codex P2 on #622, round 6)."""

    def _archive(self, root: Path) -> None:
        _fixture(root)
        doc = root / 'documents' / 'vital'
        doc.mkdir(parents=True)
        Image.new('RGB', (300, 200), (40, 40, 90)).save(doc / f'birth_{BIRTH_CERT}.jpg')
        tep._source(root, BIRTH_CERT, 'Birth certificate', 'vital', [LIVIA],
                    tep._claim('c-3232323232', 'birth', [LIVIA], f'{{child: [{LIVIA}]}}',
                               '1980-05-02'),
                    extra=f'files:\n  - file: documents/vital/birth_{BIRTH_CERT}.jpg\n'
                          '    role: front\n')
        thomas = root / 'people' / f'hartley__thomas_{THOMAS}.md'
        thomas.write_text(thomas.read_text(encoding='utf-8')
                          + f'\n## Biography\nHis granddaughter.\n\n![[{BIRTH_CERT}|Her]]\n',
                          encoding='utf-8')
        index_mod.build_index(root, load_fha_yaml(root))

    def test_no_catalog(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            self._archive(root)
            _out, msgs = _built(root)
            self.assertTrue([m for m in msgs if 'because you placed it there' in m
                             and 'kept off the shared site' in m], msgs)
            w197 = [f.message for f in lint._run_lint_core(root, load_fha_yaml(root))[0]
                    if f.code == 'W197']
            self.assertTrue([m for m in w197 if BIRTH_CERT in m and 'kept off' in m], w197)
            for m in w197:
                self.assertNotIn('Livia', m)

    def test_with_a_catalog(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            self._archive(root)
            _build_catalog(root, {'unrelated': ([THOMAS], [], None)})
            w197 = [f.message for f in lint._run_lint_core(root, load_fha_yaml(root))[0]
                    if f.code == 'W197']
            self.assertTrue([m for m in w197 if BIRTH_CERT in m and 'kept off' in m], w197)


class W197AsksTheSiteOnlyWhenNeededTests(unittest.TestCase):
    """Lint asks the site's own build (`_site_pages`, slow on a large
    archive) only for a hand-placed picture it could change: here a banner,
    portraits and a restricted source exist, but no picture touches anything
    private, so the site is never asked (#622 delta audit, round 6)."""

    def test_the_site_is_not_built_for_nothing(self):
        from unittest import mock
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            _fixture(root)
            (root / 'fha.yaml').write_text(
                'roots:\n  documents: documents\n  photos: photos\nsite:\n  hero: hero.jpg\n',
                encoding='utf-8')
            tep._source(root, 's-2121212121', 'Sealed notes', 'notes', [THOMAS],
                        extra='restricted: true\n')
            thomas = root / 'people' / f'hartley__thomas_{THOMAS}.md'
            thomas.write_text(thomas.read_text(encoding='utf-8').replace(
                'tier: curated\n', 'tier: curated\nprofile_photo: portrait.jpg\n', 1)
                + '\n## Biography\nHe farmed.\n\n![[farm.jpg|The farm]]\n', encoding='utf-8')
            index_mod.build_index(root, load_fha_yaml(root))
            _build_catalog(root, {'hero': ([], [], None), 'portrait': ([THOMAS], [], None),
                                  'farm': ([THOMAS], [], None)})
            with mock.patch.object(lint, '_site_pages',
                                   side_effect=AssertionError('the site was built')):
                findings = lint._run_lint_core(root, load_fha_yaml(root))[0]
            self.assertFalse([f for f in findings if f.code in ('W197', 'W199')])


class W197CodeResolvesThroughTheRecordTests(unittest.TestCase):
    """`![[s-…]]` reaches the source's attached photo even when the file has
    no SOURCE: keyword, as the site resolves it (Codex P2 on #622, round 7)."""

    def test_an_unkeyworded_attached_photo_of_a_living_relative_warns(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            _fixture(root)
            sid = 's-1818181818'
            tep._source(root, sid, 'Garden photo', 'photo', [THOMAS],
                        extra='files:\n  - file: photos/garden.jpg\n    role: front\n')
            thomas = root / 'people' / f'hartley__thomas_{THOMAS}.md'
            thomas.write_text(thomas.read_text(encoding='utf-8')
                              + f'\n## Biography\nThe garden.\n\n![[{sid}|Garden]]\n',
                              encoding='utf-8')
            index_mod.build_index(root, load_fha_yaml(root))
            _build_catalog(root, {'garden': ([LIVIA], [], None)})
            w197 = [f.message for f in lint._run_lint_core(root, load_fha_yaml(root))[0]
                    if f.code == 'W197']
            self.assertTrue([m for m in w197 if sid in m and 'shows someone living' in m], w197)


class W194RelatedNeedsAPageTests(unittest.TestCase):
    """A marked photo tied only to someone with no page on the shared site
    has nowhere to show, so W194 says so (Codex P2 on #622, round 7). A stub
    who has died has a page like anyone else; a living stub has none. Asked
    both ways lint decides: through the site's own build, and from the
    records when there is no index."""

    def _check(self, *, drop_index: bool) -> str:
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            _fixture(root)
            stub, living = 'p-1717171717', 'p-1818181818'
            tep._person(root, stub, 'Ethel Hartley')
            tep._person(root, living, 'Amy Tillman', living='true')
            for pid in (stub, living):
                path = next((root / 'people').glob(f'*_{pid}.md'))
                path.write_text(path.read_text(encoding='utf-8').replace(
                    'tier: curated', 'tier: stub'), encoding='utf-8')
            index_mod.build_index(root, load_fha_yaml(root))
            _build_catalog(root, {
                'stub-house': ([], ['PUBLISH: Family Site', f'RELATED: {stub}'], None),
                'living-house': ([], ['PUBLISH: Family Site', f'RELATED: {living}'], None),
                'thomas-house': ([], ['PUBLISH: Family Site', f'RELATED: {THOMAS}'], None)})
            if drop_index:
                (root / '.cache' / 'index.sqlite').unlink()
            return ' '.join(f.message for f in lint._run_lint_core(root, load_fha_yaml(root))[0]
                            if f.code == 'W194')

    def test_a_photo_tied_only_to_a_living_stub_has_no_home(self):
        for drop_index in (False, True):
            w194 = self._check(drop_index=drop_index)
            self.assertIn('living-house.jpg', w194, drop_index)
            self.assertNotIn('stub-house.jpg', w194, drop_index)
            self.assertNotIn('thomas-house.jpg', w194, drop_index)

if __name__ == '__main__':
    unittest.main()
