"""test_site_prose_comments.py - a note the owner hides in an HTML comment
stays hidden on the family site (#840; SPEC §16a, TOOLING §12).

An HTML comment is the plain-text way to leave a note for yourself that no
reader sees: Obsidian, GitHub and any markdown viewer hide it. The site used
to print it as text, so a line like "<!-- imported from the family website,
two dates corrected -->" under a biography showed up on the person page,
angle brackets and all. The write-biography skill's import mode leaves just
such a note to say where an imported biography came from and what was
changed, so the site now drops every comment from prose, on the family site
and on the owner's preview alike. Draft markers and private fences are read
before that, exactly as they were.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

from fha import _load_site_module  # noqa: E402

import example_site  # noqa: E402

site = _load_site_module()

THOMAS = 'p-de957bcda1'
THOMAS_FILE = ('people/040 Thomas Edward Hartley [Calvin + Ethel + Frances]/'
               'hartley__thomas_edward_p-de957bcda1.md')
NOTE = 'imported 2026-12-17 from the family website'
COMMENT = f'<!-- {NOTE} (written 2014); wedding year changed 1872 to 1871 -->'


def _render(text: str, *, drop_private: bool = False) -> str:
    return site._prose_to_html(text, lambda t, d=None: t, drop_private=drop_private)


class ProseCommentTests(unittest.TestCase):

    def test_a_comment_on_its_own_line_is_not_printed(self):
        out = _render(f'He farmed at Fairview.\n\n{COMMENT}\n\nHe kept the books.')
        self.assertNotIn('imported', out)
        self.assertNotIn('&lt;!--', out)
        self.assertIn('He farmed at Fairview.', out)
        self.assertIn('He kept the books.', out)

    def test_a_comment_inside_a_paragraph_is_not_printed(self):
        out = _render(f'He farmed at Fairview. {COMMENT} He kept the books.')
        self.assertNotIn('imported', out)
        self.assertNotIn('&lt;!--', out)
        self.assertIn('He farmed at Fairview.', out)
        self.assertIn('He kept the books.', out)

    def test_a_comment_over_several_lines_is_not_printed(self):
        out = _render('He farmed.\n\n<!--\nimported from a Word file\n-->\n\nHe died.')
        self.assertNotIn('imported', out)
        self.assertNotIn('&lt;!--', out)
        self.assertEqual(out.count('<p>'), 2)

    def test_a_private_fence_still_works_in_both_builds(self):
        text = 'Public line.\n\n<!-- private -->\nHis cousin\'s address.\n<!-- /private -->'
        shared = _render(text, drop_private=True)
        preview = _render(text, drop_private=False)
        self.assertNotIn('cousin', shared)
        self.assertIn('cousin', preview)
        for out in (shared, preview):
            self.assertIn('Public line.', out)
            self.assertNotIn('&lt;!--', out)

    def test_a_stray_opener_never_swallows_the_paragraphs_below_it(self):
        # An unclosed "<!--" in one paragraph must not run on to a later
        # comment's "-->" and take the paragraphs between them off the page.
        out = _render('Tom noted <!-- see the letter.\n\nHe served in the Union army.\n\n'
                      f'{COMMENT}\n\nHe kept the books.')
        self.assertIn('He served in the Union army.', out)
        self.assertIn('see the letter', out)
        self.assertIn('He kept the books.', out)
        self.assertNotIn('imported', out)

    def test_a_comment_over_lines_with_no_blank_line_is_hidden(self):
        out = _render('He farmed.\n<!-- imported from a Word file,\nwedding year corrected -->\nHe died.')
        self.assertNotIn('imported', out)
        self.assertNotIn('wedding year', out)
        self.assertIn('He farmed.', out)
        self.assertIn('He died.', out)

    def test_text_that_only_looks_like_a_comment_opener_is_kept(self):
        # No closing "-->": not a comment, so the words still print.
        out = _render('He wrote <!-- and never finished.')
        self.assertIn('never finished', out)


def _with_comment(root: Path) -> None:
    path = root / THOMAS_FILE
    body = path.read_text(encoding='utf-8')
    anchor = '## Biography\n'
    assert anchor in body
    path.write_text(body.replace(anchor, anchor + COMMENT + '\n', 1),
                    encoding='utf-8', newline='\n')


class PersonPageTests(unittest.TestCase):

    def _check(self, linked: bool) -> None:
        _root, out = example_site.edited_site(site, 'prose-comment', _with_comment,
                                              linked=linked)
        page = (out / 'persons' / f'{THOMAS}.html').read_text(encoding='utf-8')
        self.assertNotIn(NOTE, page)
        self.assertIn('Plains Junction Railroad', page)   # his own words still show

    def test_the_family_site_hides_the_comment(self):
        self._check(linked=False)

    def test_the_preview_hides_the_comment(self):
        self._check(linked=True)


if __name__ == '__main__':
    unittest.main()
