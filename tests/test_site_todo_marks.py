"""test_site_todo_marks.py - the family site leaves out "(TODO: import
source)" marks; the owner's preview keeps them (SPEC §14, TOOLING §12).

A sentence he means to back up later carries "(TODO: import source)", and
the linter keeps it on his list. A relative reading the family site has no
use for the mark, and it reads like an unfinished page, so the shared build
takes out every "(TODO …)" parenthetical, with the space before it. A
paragraph that was only a mark leaves nothing behind. His own preview still
shows each one, so he can see what still needs a source.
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
import test_site_both  # noqa: E402

site = _load_site_module()

THOMAS = 'p-de957bcda1'
THOMAS_FILE = ('people/040 Thomas Edward Hartley [Calvin + Ethel + Frances]/'
               'hartley__thomas_edward_p-de957bcda1.md')
ARMY = 'He served in the Union army during the war.'
BIO_ADD = (f'{ARMY} (TODO: import source) Afterwards he went out to Kansas.\n\n'
           '(TODO find the lodge minutes)\n\n')
NOTE_ADD = '- Find his army papers (TODO: check the pension index)\n'


def _render(text: str, *, shared: bool) -> str:
    return site._prose_to_html(text, lambda t, d=None: t, drop_private=shared)


class ProseTodoTests(unittest.TestCase):

    def test_the_family_site_leaves_the_mark_out(self):
        out = _render(BIO_ADD, shared=True)
        self.assertNotIn('TODO', out.upper())
        self.assertIn(f'{ARMY} Afterwards he went out to Kansas.', out)

    def test_the_preview_keeps_the_mark(self):
        out = _render(BIO_ADD, shared=False)
        self.assertIn('(TODO: import source)', out)
        self.assertIn('(TODO find the lodge minutes)', out)

    def test_a_paragraph_that_was_only_a_mark_leaves_no_empty_paragraph(self):
        out = _render('He farmed.\n\n(TODO: import source)\n\nHe died.', shared=True)
        self.assertEqual(out.count('<p>'), 2)
        self.assertNotIn('<p></p>', out)
        self.assertNotIn('TODO', out)

    def test_a_list_item_that_was_only_a_mark_leaves_no_empty_item(self):
        out = _render('- (TODO: find his papers)\n- Look in the pension index', shared=True)
        self.assertEqual(out.count('<li>'), 1)
        self.assertNotIn('TODO', out)

    def test_a_mark_with_brackets_inside_is_still_left_out(self):
        out = _render('He farmed. (TODO: check the (1880) census) He died.', shared=True)
        self.assertIn('He farmed. He died.', out)
        self.assertNotIn('census', out)

    def test_lowercase_todo_is_a_word_and_stays(self):
        # Spanish and Portuguese "todo" (all) in brackets is the writer's own text.
        line = 'She wrote "lo dejo todo (todo lo que tengo) a mi hija" in 1901.'
        out = _render(line, shared=True)
        self.assertIn('(todo lo que tengo)', out)
        self.assertIn('(Todo es tuyo)', _render('He said (Todo es tuyo) to her.', shared=True))

    def test_a_mark_in_a_code_span_is_the_scaffold_wording_and_stays(self):
        out = _render('Mark it with `(TODO: import source)` later.', shared=True)
        self.assertIn('TODO', out)


def _with_marks(root: Path) -> None:
    path = root / THOMAS_FILE
    body = path.read_text(encoding='utf-8')
    for anchor, add in (('## Biography\n', BIO_ADD), ('## Research Notes\n', NOTE_ADD)):
        assert anchor in body
        body = body.replace(anchor, anchor + add, 1)
    path.write_text(body, encoding='utf-8', newline='\n')


class PersonPageTests(unittest.TestCase):

    def _page(self, linked: bool) -> str:
        _root, out = example_site.edited_site(site, 'todo-marks', _with_marks, linked=linked)
        return (out / 'persons' / f'{THOMAS}.html').read_text(encoding='utf-8')

    def test_the_family_site_hides_every_mark(self):
        page = self._page(linked=False)
        self.assertIn(ARMY, page)
        self.assertIn('Find his army papers', page)
        self.assertNotIn('import source', page)
        self.assertNotIn('lodge minutes', page)
        self.assertNotIn('pension index', page)

    def test_the_preview_shows_every_mark(self):
        page = self._page(linked=True)
        self.assertIn('(TODO: import source)', page)
        self.assertIn('(TODO find the lodge minutes)', page)
        self.assertIn('(TODO: check the pension index)', page)


STORY_FILE = 'notes/narratives/how-the-hartleys-came-to-fairview.md'


def _story_marks(root: Path) -> None:
    path = root / STORY_FILE
    text = path.read_text(encoding='utf-8')
    for old in ('title: How the Hartleys came to Fairview',
                'summary: A New York-born bookkeeper settles in a Kansas railroad town and raises his family there.'):
        assert old in text
        key, value = old.split(': ', 1)
        text = text.replace(old, f"{key}: '{value} (TODO: check the year)'", 1)
    path.write_text(text, encoding='utf-8', newline='\n')


def _html(out: Path) -> str:
    return '\n'.join(f.read_text(encoding='utf-8', errors='replace')
                     for f in sorted(out.rglob('*')) if f.suffix in ('.html', '.json', '.js'))


class StoryLineTests(unittest.TestCase):

    def test_the_family_site_leaves_marks_out_of_a_story_title_and_summary(self):
        _root, out = example_site.edited_site(site, 'todo-story', _story_marks, linked=False)
        everything = _html(out)
        self.assertIn('How the Hartleys came to Fairview', everything)
        self.assertNotIn('check the year', everything)

    def test_the_preview_shows_them(self):
        _root, out = example_site.edited_site(site, 'todo-story', _story_marks, linked=True)
        self.assertIn('(TODO: check the year)', _html(out))


class BothSitesTests(test_site_both._BothCase):

    def prepare_archive(self) -> None:
        _with_marks(self.root)

    def test_each_site_still_equals_its_own_build(self):
        self.both()
        page = (self.linked_out / 'persons' / f'{THOMAS}.html').read_text(encoding='utf-8')
        self.assertIn('(TODO: import source)', page)
        shared = (self.shared_out / 'persons' / f'{THOMAS}.html').read_text(encoding='utf-8')
        self.assertNotIn('import source', shared)
        self.assert_each_site_as_alone()


if __name__ == '__main__':
    unittest.main()
