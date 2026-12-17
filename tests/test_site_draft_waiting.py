"""test_site_draft_waiting.py - the owner's preview says when a drafted
biography is waiting for review (#839; TOOLING §12, "Person").

A biography the AI drafted stays off the family site until the owner accepts
it. On the owner's own preview the page used to look as if no biography had
been written, so drafts sat for months. The preview now carries one line
saying a draft is waiting, with the command that accepts it. The family site
never carries it: a relative reading the site is not asked to review anything.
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

CALEB = 'p-075114a0f8'
CALEB_FILE = 'people/stubs/hartley__caleb_comstock_p-075114a0f8.md'
NOTE = 'A drafted biography is waiting for your review'
PLACEHOLDER = ('Write their story in plain sentences. Uncited prose is welcome - it\'s story '
               'and context, never treated as proven fact. Mark anything you mean to back up '
               'later with `(TODO: import source)` and a tool will keep it on a gentle to-do list.')
DRAFT = ('Caleb farmed near Fairview until his death.\n\n'
         '<!-- AI-DRAFT 2026-12-01 claude-x - from the 1850 census -->')
ACCEPTED = ('Caleb farmed near Fairview until his death.\n\n'
            '<!-- AI-ACCEPTED 2026-12-01 claude-x - from the 1850 census (accepted 2026-12-02) -->')


def _write_bio(text: str):
    def edit(root: Path) -> None:
        path = root / CALEB_FILE
        body = path.read_text(encoding='utf-8')
        assert PLACEHOLDER in body
        path.write_text(body.replace(PLACEHOLDER, text, 1), encoding='utf-8', newline='\n')
    return edit


def _drafted(root: Path) -> None:
    _write_bio(DRAFT)(root)


def _accepted(root: Path) -> None:
    _write_bio(ACCEPTED)(root)


def _page(out: Path) -> str:
    return (out / 'persons' / f'{CALEB}.html').read_text(encoding='utf-8')


def _everything(out: Path) -> str:
    return '\n'.join(f.read_text(encoding='utf-8', errors='replace')
                     for f in sorted(out.rglob('*'))
                     if f.suffix in ('.html', '.js', '.json') and f.parent.name != 'vendor')


class PreviewTests(unittest.TestCase):

    def test_the_preview_says_a_draft_is_waiting_and_names_the_command(self):
        _root, out = example_site.edited_site(site, 'draft', _drafted, linked=True)
        page = _page(out)
        self.assertIn(NOTE, page)
        self.assertIn(f'fha confirm draft {CALEB}', page)
        self.assertNotIn('Caleb farmed near Fairview', page)   # the draft itself stays off

    def test_an_accepted_biography_has_no_note(self):
        _root, out = example_site.edited_site(site, 'accepted', _accepted, linked=True)
        page = _page(out)
        self.assertNotIn(NOTE, page)
        self.assertIn('Caleb farmed near Fairview', page)

    def test_a_person_with_no_draft_has_no_note(self):
        _root, out = example_site.edited_site(site, 'draft', _drafted, linked=True)
        other = (out / 'persons' / 'p-de957bcda1.html').read_text(encoding='utf-8')
        self.assertNotIn(NOTE, other)


class FamilySiteTests(unittest.TestCase):

    def test_the_family_site_never_says_a_draft_is_waiting(self):
        _root, out = example_site.edited_site(site, 'draft', _drafted, linked=False)
        self.assertNotIn(NOTE, _everything(out))
        self.assertNotIn('fha confirm draft', _everything(out))
        self.assertNotIn('Caleb farmed near Fairview', _everything(out))


class BothSitesTests(test_site_both._BothCase):

    def prepare_archive(self) -> None:
        _drafted(self.root)

    def test_one_run_puts_the_note_on_the_preview_only(self):
        self.both()
        self.assertIn(NOTE, _page(self.linked_out))
        self.assertNotIn(NOTE, _everything(self.shared_out))

    def test_each_site_still_equals_its_own_build(self):
        self.both()
        self.assert_each_site_as_alone()


if __name__ == '__main__':
    unittest.main()
