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
        self.assertEqual(site._book_page_link(['317-318'], scans), {'at': 2, 'label': '317-318'})
        self.assertEqual(site._book_page_link(['114'], scans), {'at': 1, 'label': '114'})
        self.assertIsNone(site._book_page_link(['200'], scans))
        self.assertIsNone(site._book_page_link([], scans))


class BookPageTests(base._Base):
    def seed(self, roles=('page-236', 'page-114')) -> None:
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
            self.conn.execute('INSERT INTO source_files(source_id, path, role) VALUES (?,?,?)',
                              (BOOK, rel, role))
        rel = f'documents/book/fairview_{BOOK}.pdf'
        (self.root / rel).write_bytes(b'%PDF-1.4 whole book')
        self.conn.execute('INSERT INTO source_files(source_id, path, role) VALUES (?,?,?)',
                          (BOOK, rel, ''))
        self.claim('c-mmmmmmmmmm', BOOK, 'residence', '1880', [base.THOMAS])
        self.conn.execute("UPDATE claims SET anchor = 'p. 236' WHERE id = 'c-mmmmmmmmmm'")

    def test_the_family_page(self) -> None:
        self.seed()
        self.build()
        page = (self.out / 'sources' / f'{BOOK}.html').read_text(encoding='utf-8')
        self.assertIn('href="#page-2">See page 236</a>', page)
        self.assertLess(page.index('Page 114'), page.index('Page 236'))
        self.assertIn('The whole book is kept in the archive', page)
        self.assertIn('https://archive.org/details/histfairview', page)
        self.assertNotIn('First page of', page)
        self.assertNotIn('.pdf', page)

    def test_one_saved_page_is_named_by_its_number(self) -> None:
        self.seed(roles=('page-236',))
        self.build()
        page = (self.out / 'sources' / f'{BOOK}.html').read_text(encoding='utf-8')
        self.assertIn('Page 236', page)
        self.assertIn('href="#page-1">See page 236</a>', page)


if __name__ == '__main__':
    unittest.main()
