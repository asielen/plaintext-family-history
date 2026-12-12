"""
test_place_page_prose.py: a place page's own words on the family site, and
accepting an AI draft on it (SPEC §15 "Place pages", §16c, Part IV static
site; TOOLING §12 "Place", the `confirm draft` row).

What the owner gets: the Fairview page he wrote says on the family site what
the town was and what the family remembers of it, its sources numbered as on
a person's page. What he kept back stays home: a draft he has not accepted, a
note fenced private, his working Research Notes, and the name of a living
cousin he linked. A draft marker he broke by accident withholds the page's
prose rather than publish a draft. The house on 5th Street, restricted, has no
page on the shared site, so nothing he wrote about it leaves. `fha confirm
draft <l-id>` marks a drafted history as his own, as for a biography.

Builds a temp copy of the example archive; the committed copy is never
written. Expected answers come from the rules (SPEC §15, §16c, §21a).
"""

import contextlib
import importlib.util
import io
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import confirm   # noqa: E402
from _lib import (   # noqa: E402
    EXIT_CLEAN,
    public_prose_sections,
)

_spec = importlib.util.spec_from_file_location('fha_site_place_prose', ROOT / 'tools' / 'site.py')
site = importlib.util.module_from_spec(_spec)
sys.modules['fha_site_place_prose'] = site
_spec.loader.exec_module(site)

FAIRVIEW = 'l-7c1a9f4e22'
FAIRVIEW_PAGE = 'places/fairview_l-7c1a9f4e22.md'
HOUSE = 'l-t5dgrd3rxj'          # 214 N 5th St, restricted: true
HOUSE_PAGE = 'places/214-n-5th-st_l-t5dgrd3rxj.md'
CAROL = 'p-3c4d5e6f7g'          # living

DESCRIPTION = (
    'Fairview is a river town where the family married and worked '
    '[[s-4f5f215e60]]. Carol, [[p-3c4d5e6f7g|Carol Anne Simmons]], still '
    'visits the depot. The family lived at [[l-t5dgrd3rxj|214 N 5th St]].\n\n'
    '<!-- private -->Uncle Ned never paid the grocer.<!-- /private -->\n')
# A draft runs back to the heading above it (SPEC §16c), so the whole
# section is the draft until he accepts it.
STORIES = ('Drafted sentence nobody has read yet.\n\n'
           '<!-- AI-DRAFT 2026-12-02 test-model - seeded -->\n')
BIOGRAPHY = ('Laid out in the 1850s, the town grew with the railroad.\n\n'
             '<!-- AI-ACCEPTED 2026-12-01 test-model (accepted 2026-12-02) -->\n')
RESEARCH = 'Check the county plat book for the depot lot.'


def _copy_example(dest: Path) -> Path:
    root = dest / 'archive'
    shutil.copytree(ROOT / 'example-archive', root,
                    ignore=shutil.ignore_patterns('generated', '.cache'))
    return root


def _set_section(text: str, heading: str, body: str) -> str:
    """`text` with `## {heading}`'s body replaced (the section is added
    before `## Research Notes` when missing)."""
    pat = re.compile(rf'(^## {re.escape(heading)}\n)(.*?)(?=^## )', re.S | re.M)
    if pat.search(text):
        return pat.sub(lambda m: m.group(1) + body.rstrip('\n') + '\n\n', text, count=1)
    return text.replace('## Research Notes\n',
                        f'## {heading}\n{body.rstrip()}\n\n## Research Notes\n', 1)


def _write_fairview(root: Path, *, description: str = DESCRIPTION,
                    stories: str = STORIES) -> None:
    path = root / FAIRVIEW_PAGE
    text = path.read_text(encoding='utf-8')
    text = _set_section(text, 'Description', description)
    text = _set_section(text, 'Stories', stories)
    text = _set_section(text, 'Biography', BIOGRAPHY)
    text = _set_section(text, 'Research Notes', RESEARCH)
    path.write_text(text, encoding='utf-8', newline='')


def _write_house_page(root: Path) -> None:
    (root / HOUSE_PAGE).write_text(
        '---\naliases:\n  - l-t5dgrd3rxj\n  - "214 N 5th St"\n---\n\n# 214 N 5th St\n\n'
        '## Description\nThe tall house with the green door, bought in 1885.\n\n'
        '## Stories\n*(none yet)*\n\n## Research Notes\n*(none yet)*\n',
        encoding='utf-8', newline='')


def _build(root: Path, out: Path, **mode):
    import index as index_mod
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        index_mod.build_index(root, {})
        res = site.run_site(root, out, **mode)
    assert res['status'] == 'ok', res['messages']
    return res


def _h2(page: str, heading: str) -> str:
    """The HTML from an <h2> heading to the next <h2> (or the article's end)."""
    m = re.search(rf'<h2[^>]*>{re.escape(heading)}</h2>.*?(?=<h2[ >]|</article>)', page, re.S)
    return m.group(0) if m else ''


def _described(page: str) -> str:
    """What the page shows of `## Description`: its first paragraph is the
    summary under the name (SPEC §9), the rest opens the History section."""
    m = re.search(r'<div class="person-summary record-summary">.*?</div>', page, re.S)
    return (m.group(0) if m else '') + _h2(page, 'History')


def _all_html(out: Path) -> str:
    return '\n'.join(p.read_text(encoding='utf-8', errors='ignore')
                     for p in out.rglob('*') if p.suffix in ('.html', '.json', '.js')
                     and p.is_file())


class SharedSiteTests(unittest.TestCase):
    """One shared build with Fairview's page written up and a page for the
    restricted house on 5th Street."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        tmp = Path(cls._tmp.name)
        cls.root = _copy_example(tmp)
        _write_fairview(cls.root)
        _write_house_page(cls.root)
        cls.out = tmp / 'site'
        cls.res = _build(cls.root, cls.out)
        cls.page = (cls.out / 'places' / f'{FAIRVIEW}.html').read_text(encoding='utf-8')

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_description_and_biography_are_shown(self):
        self.assertIn('Fairview is a river town', _described(self.page))
        self.assertIn('the town grew with the railroad', _h2(self.page, 'History'))
        self.assertNotIn('AI-ACCEPTED', self.page)

    def test_a_section_holding_only_a_draft_gets_no_heading(self):
        # His `## Stories` holds only a draft: no prose block under that
        # heading and none of the draft. (A "Stories" list of the owner's
        # written stories that mention the place may still be there.)
        self.assertNotRegex(self.page, r'<h2 class="section-heading">Stories</h2>\s*<div class="prose">')
        self.assertNotIn('Drafted sentence', self.page)
        stories = _h2(self.page, 'Stories')
        if stories:
            self.assertIn('class="story-list"', stories)
            self.assertNotIn('class="prose"', stories)

    def test_research_notes_stay_home(self):
        self.assertNotIn('county plat book', self.page)

    def test_a_draft_and_a_private_note_stay_home(self):
        self.assertNotIn('Drafted sentence', self.page)
        self.assertNotIn('Uncle Ned', self.page)
        self.assertNotIn('AI-DRAFT', self.page)

    def test_a_linked_living_cousin_is_anonymized(self):
        self.assertNotIn('Carol Anne Simmons', self.page)
        self.assertNotIn(CAROL, self.page)
        self.assertIn('[Living Person]', _described(self.page))

    def test_citations_are_numbered_footnotes(self):
        desc = _described(self.page)
        self.assertRegex(desc, r'<sup class="fn-ref"><a href="\.\./sources/s-4f5f215e60\.html" aria-label="Source 1: [^"]+">1</a></sup>')
        # Source 1 is the first row of the Sources list (shared record
        # rows, plan W5), which the footnote points at.
        self.assertRegex(self.page, r'(?s)<li class="rrow" id="fn-1">.*?<span class="rrow-num">1</span>'
                                    r'.*?<a href="\.\./sources/s-4f5f215e60\.html">1880 U\.S\. Census')

    def test_the_restricted_house_reads_as_its_town(self):
        # A link to the private house names the public town it sits in
        # (SPEC 15), never the house.
        description = _described(self.page)
        self.assertIn('The family lived at <a href="', description)
        self.assertIn(f'{FAIRVIEW}.html">Fairview</a>', description)
        self.assertNotIn('214 N 5th St', self.page)
        self.assertNotIn(f'{HOUSE}.html', self.page)

    def test_the_restricted_houses_page_prose_never_publishes(self):
        self.assertFalse((self.out / 'places' / f'{HOUSE}.html').exists())
        self.assertNotIn('green door', _all_html(self.out))


class LinkedPreviewTests(unittest.TestCase):
    """The owner's own copy keeps his private note and the cousin's name,
    still drops an unaccepted draft and still never shows Research Notes."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        tmp = Path(cls._tmp.name)
        cls.root = _copy_example(tmp)
        _write_fairview(cls.root)
        _write_house_page(cls.root)
        cls.out = tmp / 'site'
        _build(cls.root, cls.out, linked=True)
        cls.page = (cls.out / 'places' / f'{FAIRVIEW}.html').read_text(encoding='utf-8')
        cls.house = (cls.out / 'places' / f'{HOUSE}.html').read_text(encoding='utf-8')

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_his_copy_keeps_the_private_note_and_the_cousin(self):
        desc = _described(self.page)
        self.assertIn('Uncle Ned never paid the grocer', desc)
        self.assertIn('Carol Anne Simmons', desc)
        self.assertNotIn('Drafted sentence', self.page)
        self.assertNotIn('county plat book', self.page)

    def test_the_restricted_houses_page_shows_his_words(self):
        self.assertIn('green door', _described(self.house))

    def test_a_none_yet_section_reads_as_empty(self):
        self.assertNotIn('<h2 class="section-heading">Stories</h2>', self.house)
        self.assertNotIn('none yet', self.house)


class DamagedMarkerTests(unittest.TestCase):

    def test_a_damaged_marker_withholds_all_the_pages_prose(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = _copy_example(Path(tmp))
            _write_fairview(root, description='Good words here.\n\n<!-- /AI-DRAFT -->\n',
                            stories='A story.\n')
            out = Path(tmp) / 'site'
            res = _build(root, out)
            page = (out / 'places' / f'{FAIRVIEW}.html').read_text(encoding='utf-8')
            self.assertNotIn('Good words here', page)
            self.assertNotIn('the town grew with the railroad', page)   # Biography too
            self.assertNotIn('<h2>Description</h2>', page)
            self.assertTrue(any(FAIRVIEW_PAGE in m and 'damaged' in m for m in res['messages']))

    def test_a_list_missing_its_opening_line_is_named_in_the_build(self):
        # His story above the list is held back with it; the build says
        # which line to repair so he can get it back.
        with tempfile.TemporaryDirectory() as tmp:
            root = _copy_example(Path(tmp))
            _write_fairview(root, description='Good words here.\n',
                            stories='The depot clock story.\n\n- Alex Hartley: lived, 1980\n'
                                    '<!-- GENERATED-END people -->\n')
            out = Path(tmp) / 'site'
            res = _build(root, out)
            page = (out / 'places' / f'{FAIRVIEW}.html').read_text(encoding='utf-8')
            self.assertIn('Good words here', page)
            self.assertNotIn('Alex Hartley: lived', page)
            self.assertNotIn('GENERATED-END', page)
            self.assertTrue(any(FAIRVIEW_PAGE in m and 'GENERATED-BEGIN' in m and 'line' in m
                                for m in res['messages']), res['messages'])


class ProseReaderTests(unittest.TestCase):
    """`_lib.public_prose_sections`, the reader events and place pages share."""

    def test_sections_placeholders_and_a_fence_across_a_heading(self):
        text = ('# X\n\n## Description\nShown.\n\n<!-- private -->\n## Stories\nHidden.\n'
                '<!-- /private -->\n\n## Biography\n*(none yet)*\n')
        got = public_prose_sections(text, ('Description', 'Biography', 'Stories'))
        self.assertEqual(got, {'Description': 'Shown.'})

    def test_a_fence_over_the_research_notes_heading_keeps_the_notes_home(self):
        # He fences the heading and his first note, thinking that hides the
        # lot; the note after the fence is still a research note, not a story.
        text = ('## Stories\nA story.\n\n<!-- private -->\n## Research Notes\n'
                '- first note\n<!-- /private -->\n- may be the wrong Thomas\n')
        got = public_prose_sections(text, ('Description', 'Biography', 'Stories'))
        self.assertEqual(got, {'Stories': 'A story.'})
        linked = public_prose_sections(text, ('Stories',), drop_private=False)
        self.assertEqual(linked, {'Stories': 'A story.'})

    def test_a_fence_from_one_section_into_the_next_still_hides_its_text(self):
        text = ('## Description\nShown.\n<!-- private -->\nkept home\n\n## Stories\n'
                'also home\n<!-- /private -->\nA story.\n\n## Research Notes\n- note\n')
        got = public_prose_sections(text, ('Description', 'Stories'))
        self.assertEqual(got, {'Description': 'Shown.', 'Stories': 'A story.'})

    def test_a_draft_still_empties_its_section(self):
        text = ('## Description\nDrafted.\n<!-- AI-DRAFT by agent -->\n\n'
                '## Stories\nA story.\n\n## Research Notes\n- note\n')
        got = public_prose_sections(text, ('Description', 'Stories'))
        self.assertEqual(got, {'Stories': 'A story.'})

    def test_a_tool_list_moved_into_description_stays_off_the_site(self):
        # He dragged the "who lived here" list up into Description; the
        # tools' lines are not his prose and never print as it.
        text = ('## Description\nA mill town.\n<!-- GENERATED-BEGIN people -->\n'
                '- Alex Hartley lived here 1990-2020\n<!-- GENERATED-END people -->\n\n'
                '## Stories\nA story.\n')
        got = public_prose_sections(text, ('Description', 'Stories'), place_page=True)
        self.assertEqual(got, {'Description': 'A mill town.', 'Stories': 'A story.'})
        # A list's own heading still ends the section above it.
        text = ('## Stories\nA story.\n\n## Who was here\n<!-- GENERATED-BEGIN people -->\n'
                '- Alex Hartley\n<!-- GENERATED-END people -->\nnot a story\n')
        got = public_prose_sections(text, ('Stories',), place_page=True)
        self.assertEqual(got, {'Stories': 'A story.'})

    def test_a_list_whose_begin_line_was_deleted_stays_off_the_site(self):
        # He deleted the "Who was here" heading and the BEGIN line under it;
        # the list itself is still the tools' lines, not his story.
        text = ('## Stories\nThe depot clock story.\n\n'
                '- Alex Hartley: lived, 1980\n<!-- GENERATED-END people -->\n'
                'Written after the list.\n')
        got = public_prose_sections(text, ('Stories',), place_page=True)
        self.assertEqual(got, {'Stories': 'Written after the list.'})

    def test_a_damaged_marker_anywhere_returns_none(self):
        text = '## Description\nShown.\n\n## Research Notes\n<!-- AI-DRAFT oops\n'
        self.assertIsNone(public_prose_sections(text, ('Description',)))


class ConfirmDraftOnPlacePageTests(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = _copy_example(Path(self._tmp.name))
        _write_fairview(self.root)
        self.path = self.root / FAIRVIEW_PAGE

    def tearDown(self):
        self._tmp.cleanup()

    def test_accepting_flips_the_marker_and_keeps_the_words(self):
        before = self.path.read_text(encoding='utf-8')
        result = confirm.run_accept_draft(self.root, person_id=FAIRVIEW)
        self.assertEqual(result.exit_code, EXIT_CLEAN, [m.text for m in result.messages])
        self.assertEqual(result['count'], 1)
        after = self.path.read_text(encoding='utf-8')
        self.assertNotIn('AI-DRAFT', after)
        self.assertIn('<!-- AI-ACCEPTED 2026-12-02 test-model - seeded (accepted ', after)
        self.assertIn('Drafted sentence nobody has read yet.', after)
        fm_end = before.index('\n---\n', 4)
        self.assertEqual(after[:fm_end], before[:fm_end])

    def test_dry_run_writes_nothing(self):
        before = self.path.read_bytes()
        result = confirm.run_accept_draft(self.root, person_id=FAIRVIEW, dry_run=True)
        self.assertEqual(result.exit_code, EXIT_CLEAN)
        self.assertEqual(self.path.read_bytes(), before)

    def test_a_damaged_marker_refuses_and_names_the_line(self):
        _write_fairview(self.root, description='Words.\n\n<!-- /AI-DRAFT -->\n',
                        stories='A story.\n')
        before = self.path.read_bytes()
        result = confirm.run_accept_draft(self.root, person_id=FAIRVIEW)
        self.assertNotEqual(result.exit_code, EXIT_CLEAN)
        self.assertIn('line', ' '.join(m.text for m in result.messages))
        self.assertEqual(self.path.read_bytes(), before)

    def test_a_place_with_no_page_names_the_command_that_makes_one(self):
        result = confirm.run_accept_draft(self.root, person_id=HOUSE)
        self.assertNotEqual(result.exit_code, EXIT_CLEAN)
        self.assertIn(f'fha places page {HOUSE}', ' '.join(m.text for m in result.messages))

    def test_an_unregistered_place_is_not_found(self):
        result = confirm.run_accept_draft(self.root, person_id='l-zzzzzzzzzz')
        self.assertNotEqual(result.exit_code, EXIT_CLEAN)
        self.assertIn('not a registered place', ' '.join(m.text for m in result.messages))

    def test_a_broken_registry_says_so_instead_of_not_registered(self):
        # A typo in places.yaml must not read as "Fairview is not a place".
        registry = self.root / 'places' / 'places.yaml'
        registry.write_text(registry.read_text(encoding='utf-8') + '\n- id: [oops\n',
                            encoding='utf-8')
        before = self.path.read_bytes()
        for dry_run in (False, True):
            result = confirm.run_accept_draft(self.root, person_id=FAIRVIEW, dry_run=dry_run)
            text = ' '.join(m.text for m in result.messages)
            self.assertNotEqual(result.exit_code, EXIT_CLEAN)
            self.assertNotIn('not a registered place', text)
            self.assertIn('places.yaml has a problem', text)
            self.assertIn('fha lint', text)
        self.assertEqual(self.path.read_bytes(), before)


if __name__ == '__main__':
    unittest.main()
