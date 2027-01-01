"""
test_site_reader_titles.py: a source's reader title and note on the family
site (SPEC §14 "Reader titles and notes"; TOOLING §12).

What a relative gets: a record filed as "Potentially T.E. reciting poetry
(check)" reads "Recites at the church social, March 1879" everywhere the
site names it (its own page, the page title, a person's Records, the
Sources list, search), with the owner's one-line note under the title.
A record linked to nobody says it is kept as a lead, or for an ephemera
source that it is background reading.

What must never show: the researcher's filing title on a page a relative
reads, or a linked record labelled a lead.

Built from a synthetic .cache/index.sqlite the way tests/test_site_search.py
does. Invented names only.
"""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import test_site_search as base  # noqa: E402  (its fixture helpers)

THOMAS = base.THOMAS
POEM, LEAD, BOOK = 's-aaaaaaaaaa', 's-bbbbbbbbbb', 's-cccccccccc'
FILING = 'Potentially T.E. reciting poetry (check)'
READER = 'Recites at the church social, March 1879'
NOTE = 'Reported in the Easton paper the week after.'


class _Titles(base._Base):
    def seed(self):
        self.config(f'root_person: {THOMAS}\n')
        self.person(THOMAS, 'Thomas Edward Hartley', sex='M')
        self.source(POEM, FILING, source_type='newspaper', date='1879-03',
                    extra=f'display_title: {READER}\ndisplay_note: {NOTE}')
        self.conn.execute('UPDATE sources SET display_title = ?, display_note = ? WHERE id = ?',
                          (READER, NOTE, POEM))
        self.claim('c-aaaaaaaaaa', POEM, 'event', '1879-03', [THOMAS])

    def page(self, sid) -> str:
        return (self.out / 'sources' / f'{sid}.html').read_text(encoding='utf-8')

    def everything(self) -> dict:
        """Every page and data file of the build, by relative path."""
        return {str(p.relative_to(self.out)): p.read_text(encoding='utf-8', errors='replace')
                for p in self.out.rglob('*') if p.suffix in ('.html', '.js', '.json')
                and 'vendor' not in p.parts}


class ReaderTitleTests(_Titles):
    def test_the_source_page_heading_and_page_title_use_the_reader_title(self):
        self.seed()
        self.build()
        page = self.page(POEM)
        self.assertRegex(page, r'<h1[^>]*>(?:<img[^>]*>)?' + re.escape(READER) + '</h1>')
        self.assertIn(f'<title>{READER} - ', page)

    def test_the_note_sits_under_the_title(self):
        self.seed()
        self.build()
        page = self.page(POEM)
        self.assertRegex(page, re.escape(READER) + r'</h1>\s*(?:<[^>]*>\s*)*' + re.escape(NOTE))

    def test_no_page_a_relative_reads_carries_the_filing_title(self):
        self.seed()
        self.build()
        for rel, text in self.everything().items():
            self.assertNotIn('Potentially', text, rel)

    def test_the_owners_preview_also_reads_the_reader_title(self):
        self.seed()
        self.build(linked=True)
        self.assertRegex(self.page(POEM), r'<h1[^>]*>(?:<img[^>]*>)?' + re.escape(READER) + '</h1>')

    def test_a_person_records_row_uses_the_reader_title_and_note(self):
        self.seed()
        self.build()
        page = (self.out / 'persons' / f'{THOMAS}.html').read_text(encoding='utf-8')
        self.assertIn(READER, page)
        self.assertIn(NOTE, page)

    def test_search_lists_the_record_by_its_reader_title(self):
        self.seed()
        self.build()
        titles = [s['title'] for s in self.data()['sources']]
        self.assertIn(READER, titles)

    def test_a_record_with_neither_field_reads_as_it_always_did(self):
        self.seed()
        self.source(BOOK, 'Easton county history', source_type='book', date='1900')
        self.claim('c-bbbbbbbbbb', BOOK, 'event', '1900', [THOMAS])
        self.build()
        page = self.page(BOOK)
        self.assertRegex(page, r'<h1[^>]*>(?:<img[^>]*>)?Easton county history</h1>')
        self.assertNotIn('Kept as a lead', page)


class KeptAsALeadTests(_Titles):
    def test_a_record_linked_to_nobody_says_it_is_kept_as_a_lead(self):
        self.seed()
        self.source(LEAD, '1830 census, Caleb Hartley household', source_type='census',
                    date='1830')
        self.build()
        self.assertIn('Kept as a lead. Not linked to anyone in this family.', self.page(LEAD))

    def test_the_owners_note_says_why_beside_the_line(self):
        self.seed()
        self.source(LEAD, '1830 census, Caleb Hartley household', source_type='census',
                    date='1830')
        self.conn.execute('UPDATE sources SET display_note = ? WHERE id = ?',
                          ('Kept because the head shares a name. Probably a different man.', LEAD))
        self.build()
        page = self.page(LEAD)
        self.assertIn('Probably a different man.', page)
        self.assertIn('Kept as a lead.', page)

    def test_ephemera_is_background_reading(self):
        self.seed()
        self.source(LEAD, 'Easton in 1880', source_type='ephemera', date='1880')
        self.build()
        page = self.page(LEAD)
        self.assertIn('Background reading. Not about anyone in this family.', page)
        self.assertNotIn('Kept as a lead', page)

    def test_a_linked_record_has_no_such_line(self):
        self.seed()
        self.build()
        page = self.page(POEM)
        self.assertNotIn('Kept as a lead', page)
        self.assertNotIn('Background reading', page)


class PrintedReportTests(unittest.TestCase):
    def test_a_printed_reports_notes_name_the_record_by_its_reader_title(self):
        import sqlite3
        import views
        conn = sqlite3.connect(':memory:')
        conn.row_factory = sqlite3.Row
        conn.execute('CREATE TABLE sources(id TEXT, title TEXT, display_title TEXT, path TEXT)')
        conn.execute('INSERT INTO sources VALUES (?,?,?,?)', (POEM, FILING, READER, None))
        conn.execute('INSERT INTO sources VALUES (?,?,?,?)', (BOOK, 'Easton county history', None, None))

        class _Rp:
            def __init__(self):
                self.conn = conn
                self.archive_root, self.privacy = ROOT, None

            def source_info(self, _sid):
                return None, True
        notes = views._Footnotes(_Rp())
        notes.cite(POEM)
        notes.cite(BOOK)
        self.assertEqual([f'1. {READER}.', '2. Easton county history.'], notes.lines())


class PhotoPageNoteTests(unittest.TestCase):
    """The note of a record that is a photo sits under the photo's heading."""

    def test_the_owners_note_reads_as_the_photos_caption(self):
        import tempfile
        import test_site_photo_pages as pp
        from _lib import load_fha_yaml
        import index as index_mod
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            pp._make_archive(root, pp.PhotoPageTests.site_yaml)
            record = next((root / 'sources').rglob(f'*{pp.PORCH}.md'))
            text = record.read_text(encoding='utf-8')
            record.write_text(text.replace(
                'source_type: letter\n',
                'source_type: letter\ndisplay_title: The porch, 1901\ndisplay_note: ' + NOTE + '\n', 1),
                encoding='utf-8')
            index_mod.build_index(root, load_fha_yaml(root))
            out = root / '.cache' / 'site'
            pp._build(root, out)
            page = (out / 'photos' / pp.site_mod.photo_page_name('g-porch')).read_text(encoding='utf-8')
        self.assertIn(NOTE, page)


class PhotoPageCardTests(unittest.TestCase):
    def test_a_changed_reader_note_changes_what_a_photo_page_checks(self):
        import sqlite3
        from types import SimpleNamespace
        import site_shared
        conn = sqlite3.connect(':memory:')
        conn.execute('CREATE TABLE source_places(source_id TEXT, place_id TEXT)')

        def card(note):
            b = SimpleNamespace(
                photos_dir=Path('photos'), slots=None, conn=conn, source_pages={POEM},
                source_meta={POEM: {'id': POEM, 'title': READER, 'display_note': note}},
                _source_page_ctx={})
            return site_shared.card(b, POEM)
        self.assertNotEqual(card('One note.'), card('Another note.'))


if __name__ == '__main__':
    unittest.main()
