"""A book's source page on the shared site: its saved page pictures in page
order, each fact linking its page, and no cover from the whole book's PDF
(SPEC §14, Books).

Run: python -m pytest tests/test_site_book_pages.py -q   (from the repo root)
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import test_site_search as base   # noqa: E402  (its fixture helpers)
from _lib import page_position, scan_order

site = base.site
BOOK = 's-9k9k9k9k9k'


class PageOrderTests(unittest.TestCase):
    def test_pages_in_the_books_order(self) -> None:
        files = [(False, 'page-317-318'), (False, 'page-xiv'), (False, 'page-9'), (False, 'page-iv')]
        self.assertEqual(scan_order(files), [3, 1, 2, 0])
        self.assertIsNone(page_position('front'))

    def test_a_fact_finds_its_page(self) -> None:
        scans = [{'page_no': 114}, {'page_no': '317-318'}]
        self.assertEqual(site._book_page_link(['317-318'], scans), {'at': 2, 'label': '317-318', 'href': None})
        self.assertEqual(site._book_page_link(['114'], scans), {'at': 1, 'label': '114', 'href': None})
        self.assertIsNone(site._book_page_link(['200'], scans))
        self.assertIsNone(site._book_page_link([], scans))


class BookPageTests(base._Base):
    def seed(self, roles=('page-236', 'page-114'), *, primary=None, pdf_role='',
             anchor='p. 236') -> None:
        from PIL import Image
        self.config(f'root_person: {base.THOMAS}\n')
        self.seed_couple()
        self.source(BOOK, 'History of Fairview', source_type='book',
                    extra='external_links:\n  - url: https://archive.org/details/histfairview')
        for n, role in enumerate(roles):
            rel = f'documents/book/fairview-{role}_{BOOK}.png'
            path = self.root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            Image.new('RGB', (600, 900), (40 * n + 20, 100, 120)).save(path)
            self.conn.execute('INSERT INTO source_files(source_id, path, role, is_primary) '
                              'VALUES (?,?,?,?)', (BOOK, rel, role, int(role == primary)))
        rel = f'documents/book/fairview_{BOOK}.pdf'
        (self.root / rel).write_bytes(b'%PDF-1.4 whole book')
        self.conn.execute('INSERT INTO source_files(source_id, path, role) VALUES (?,?,?)',
                          (BOOK, rel, pdf_role))
        self.claim('c-mmmmmmmmmm', BOOK, 'residence', '1880', [base.THOMAS])
        self.conn.execute("UPDATE claims SET anchor = ? WHERE id = 'c-mmmmmmmmmm'", (anchor,))

    def test_the_family_page(self) -> None:
        self.seed()
        self.build()
        page = (self.out / 'sources' / f'{BOOK}.html').read_text(encoding='utf-8')
        self.assertRegex(page, r'href="[^"#]+\.(png|jpg)" target="_blank" rel="noopener" data-scan-goto="1">See page 236</a>')
        self.assertLess(page.index('Page 114'), page.index('Page 236'))
        self.assertIn('The whole book is kept in the archive', page)
        self.assertIn('https://archive.org/details/histfairview', page)
        self.assertNotIn('First page of', page)
        self.assertNotIn('.pdf', page)

    def page(self, **kwargs) -> str:
        self.seed(**kwargs)
        self.build()
        return (self.out / 'sources' / f'{BOOK}.html').read_text(encoding='utf-8')

    def test_the_main_picture_does_not_break_page_order(self) -> None:
        page = self.page(roles=('page-236', 'page-114', 'page-9'), primary='page-236')
        self.assertLess(page.index('Page 9'), page.index('Page 114'))
        self.assertLess(page.index('Page 114'), page.index('Page 236'))

    def test_a_title_page_does_not_turn_page_numbers_off(self) -> None:
        page = self.page(roles=('page-236', 'page-title', 'page-114'))
        self.assertIn('>See page 236</a>', page)
        self.assertIn('The whole book is kept in the archive', page)
        self.assertNotIn('Page 3', page)
        self.assertNotIn('First page of', page)

    def test_a_title_page_and_a_main_picture_open_the_book(self) -> None:
        page = self.page(roles=('page-2', 'page-title', 'record'), primary='record')
        self.assertLess(page.index('History of Fairview, picture'), page.index('Page 2 of'))
        self.assertLess(page.index('History of Fairview, page title'), page.index('Page 2 of'))

    def test_page_pdfs_mean_an_unnamed_pdf_may_not_be_the_book(self) -> None:
        self.seed()
        rel = f'documents/book/fairview-page-9_{BOOK}.pdf'
        (self.root / rel).write_bytes(b'%PDF-1.4 one page')
        self.conn.execute('INSERT INTO source_files(source_id, path, role) VALUES (?,?,?)',
                          (BOOK, rel, 'page-9'))
        self.build()
        page = (self.out / 'sources' / f'{BOOK}.html').read_text(encoding='utf-8')
        self.assertNotIn('The whole book is kept', page)

    def test_a_whole_book_pdf_that_is_gone_is_not_said_to_be_kept(self) -> None:
        self.seed()
        (self.root / f'documents/book/fairview_{BOOK}.pdf').unlink()
        self.build()
        page = (self.out / 'sources' / f'{BOOK}.html').read_text(encoding='utf-8')
        self.assertNotIn('The whole book is kept', page)

    def test_a_cited_range_links_its_first_saved_page(self) -> None:
        page = self.page(anchor='pp. 235-236')
        self.assertRegex(page, r'href="[^"#]+\.(png|jpg)" target="_blank" rel="noopener" data-scan-goto="1">See page 236</a>')

    def test_a_pdf_of_one_page_is_not_called_the_whole_book(self) -> None:
        page = self.page(pdf_role='page-237')
        self.assertNotIn('The whole book is kept', page)

    def test_one_saved_page_is_named_by_its_number(self) -> None:
        self.seed(roles=('page-236',))
        self.build()
        page = (self.out / 'sources' / f'{BOOK}.html').read_text(encoding='utf-8')
        self.assertIn('Page 236', page)
        self.assertRegex(page, r'href="[^"#]+\.(png|jpg)" target="_blank" rel="noopener" data-scan-goto="0">See page 236</a>')


if __name__ == '__main__':
    unittest.main()
