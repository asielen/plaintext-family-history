"""A newspaper clipping's copyable citation names the paper, date and page (#858).

A relative copying the citation box on a clipping's page used to get "J. Hartley
Clerk, 1853. Newspapers.com. https://...": no paper, no date, no page, though
the capture knew them. A new capture now composes the full citation, `fha lint`
(W213) finds the ones already filed, and the family site never prints a field
whose value is `unknown`.
"""

import contextlib
import io
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import index as index_mod  # noqa: E402
import lint  # noqa: E402
from capture_recipes import newspapers  # noqa: E402

PAGE = '''<html><head>
<meta property="og:site_name" content="Newspapers.com">
<meta property="og:title" content="Home from the Marsh Creek">
<meta property="article:publication" content="Fairview Champion">
<meta property="og:description" content="Fairview Champion, December 20, 1883, page 3.">
</head><body><h1>Fairview Champion</h1></body></html>'''


class CaptureCitationTests(unittest.TestCase):
    def test_the_citation_names_title_paper_date_page_site_url_and_access_date(self):
        res = newspapers.extract(PAGE, 'https://www.newspapers.com/article/x/123456/')
        cite = res['citation']
        self.assertIn('"Home from the Marsh Creek," Fairview Champion, 20 Dec 1883, p. 3', cite)
        self.assertIn('Newspapers.com (https://www.newspapers.com/article/x/123456/ : accessed ', cite)
        self.assertTrue(cite.endswith(').'))

    def test_a_page_with_no_url_still_cites_the_site(self):
        cite = newspapers.extract(PAGE, None)['citation']
        self.assertIn('p. 3; Newspapers.com (accessed ', cite)


class LintTests(unittest.TestCase):
    SRC = ('sources', 'newspaper', '1883-hunters-return-fairview_s-ge9ac9h64p.md')

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls._tmp.name) / 'archive'
        shutil.copytree(ROOT / 'example-archive', cls.root,
                        ignore=shutil.ignore_patterns('generated', '.cache', 'out'))
        cls.path = cls.root.joinpath(*cls.SRC)
        cls.original = cls.path.read_text(encoding='utf-8')

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def _w213(self, citation: str, extra_body: str = '') -> list:
        old = ('"Home from the Marsh Creek," Fairview Champion, Fairview, Kansas, '
               '20 December 1883, p. 3 (fictional example record).')
        text = self.original.replace(old, citation) + extra_body
        self.path.write_bytes(text.encode('utf-8'))
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            index_mod.build_index(self.root, {})
            findings, _ = lint._run_lint_core(self.root, {})
        return [f for f in findings if f.code == 'W213']

    def test_the_untouched_example_archive_has_none(self):
        self.path.write_bytes(self.original.encode('utf-8'))
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            index_mod.build_index(self.root, {})
            findings, _ = lint._run_lint_core(self.root, {})
        self.assertEqual([f for f in findings if f.code == 'W213'], [])

    def test_a_citation_without_the_paper_is_named(self):
        found = self._w213('J. Hartley Clerk, 1883. Newspapers.com. https://www.newspapers.com/x/')
        self.assertEqual(len(found), 1)
        self.assertIn('s-ge9ac9h64p', found[0].message)
        self.assertIn('Fairview Champion', found[0].message)

    def test_a_citation_without_the_date_is_named(self):
        found = self._w213('"Home from the Marsh Creek," Fairview Champion, p. 3.')
        self.assertEqual(len(found), 1)
        self.assertIn('date', found[0].message)

    def test_a_page_the_notes_hold_but_the_citation_lacks_is_named(self):
        found = self._w213('"Home from the Marsh Creek," Fairview Champion, 20 Dec 1883.',
                           '\n## Notes\n\nFairview Champion, December 20, 1883, Page 3, via Newspapers.com\n')
        self.assertEqual(len(found), 1)
        self.assertIn('page', found[0].message)

    def test_the_add_ons_image_page_number_is_not_the_printed_page(self):
        self.assertEqual(self._w213('"Home," Fairview Champion, 20 Dec 1883.',
                         '\n## Notes\n\nNewspapers.com page 5550001, 1200 x 3000 pixels\n'), [])

    def test_a_page_of_some_other_book_in_the_notes_is_not_the_printed_page(self):
        self.assertEqual(self._w213('"Home," Fairview Champion, 20 Dec 1883.',
                         '\n## Notes\n\nSee also the family Bible, page 12.\n'), [])

    def test_other_ways_to_write_the_page_count(self):
        for cite in ('"Home," Fairview Champion, 20 Dec 1883, pg. 3.',
                     'Newspaper: Fairview Champion; Date: 20 Dec 1883; Page: 3.',
                     '"Home," Fairview Champion, 20 Dec 1883, page no. 3.',
                     '"Home," Fairview Champion, 20 Dec 1883, 3:2.'):
            with self.subTest(cite=cite):
                self.assertEqual(self._w213(cite,
                    '\n## Notes\n\nFairview Champion, December 20, 1883, Page 3, via Newspapers.com\n'), [])

    def test_a_leading_the_in_the_paper_name_is_ignored(self):
        text = self.original.replace('newspaper: Fairview Champion', 'newspaper: The Fairview Champion')
        self.path.write_bytes(text.encode('utf-8'))
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            index_mod.build_index(self.root, {})
            findings, _ = lint._run_lint_core(self.root, {})
        self.assertEqual([f for f in findings if f.code == 'W213'], [])

    def test_a_full_citation_is_not(self):
        self.assertEqual(self._w213('"Home," Fairview Champion, 20 Dec 1883, p. 3.'), [])


if __name__ == '__main__':
    unittest.main()
