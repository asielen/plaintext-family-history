"""
test_site_hide.py - `site: hide:` on a person, source or place (#746, 5c).

What the owner gains: a page that is too busy ("the map on Grandpa's page adds
nothing") loses that one part by naming it in the record, with one command, and
the rest of the page and the rest of the site stay as they were.

The rules these tests hold:
- a hidden section is gone from its page, heading, wrapper and menu link, on
  the family site and on the preview alike, and each site still equals its own
  build; other sections and other pages are untouched;
- a name the page type does not have changes nothing on the page, and lint W207
  says so, and says the same for a `site:` that is not a block or a `hide:`
  that is not a list of words;
- `fha site hide` / `unhide` write only that key (comments and other keys stay),
  refuse unknown names with the list, change nothing on `--dry-run`, read back
  what they wrote and print the line that undoes it;
- a quick build reaches the page when its record's `site:` changes.

Run: py -3.14 -m pytest tests/test_site_hide.py -q -n 1
"""

from __future__ import annotations

import contextlib
import io
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import fha  # noqa: E402
import index as index_mod  # noqa: E402
import lint  # noqa: E402
import site_hide  # noqa: E402
from _lib import load_fha_yaml, parse_frontmatter_strict  # noqa: E402
from test_site_both import _BothCase, _quiet, site  # noqa: E402
from test_site_changed import write_photo_catalog  # noqa: E402

THOMAS = 'p-de957bcda1'
THOMAS_FILE = ('people/040 Thomas Edward Hartley [Calvin + Ethel + Frances]/'
               'hartley__thomas_edward_p-de957bcda1.md')
CENSUS = 's-4f5f215e60'
CENSUS_FILE = 'sources/census/1880-census-fairview-hartley-household_s-4f5f215e60.md'
FAIRVIEW = 'l-7c1a9f4e22'
FAIRVIEW_FILE = 'places/fairview_l-7c1a9f4e22.md'
HIDE_TWO = 'page_sections: map, roles\n'


def _run(root: Path, *argv: str) -> tuple[int, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = fha.main(['site', *argv, '--root', str(root)])
    return code, out.getvalue() + err.getvalue()


class ReadingTests(unittest.TestCase):

    def test_names_are_read_in_the_order_written_without_case(self) -> None:
        got = site_hide.read_hide({'hide': ['Life-Map', ' timeline ', 'life-map']}, 'person')
        self.assertEqual(got.names, ['life-map', 'timeline'])
        self.assertEqual((got.unknown, got.problems), ([], []))

    def test_a_name_the_page_does_not_have_is_unknown_not_hidden(self) -> None:
        got = site_hide.read_hide({'hide': ['lifemap', 'says']}, 'person')   # `says` is a source part
        self.assertEqual(got.names, [])
        self.assertEqual(got.unknown, ['lifemap', 'says'])

    def test_the_wrong_shapes_are_problems_and_hide_nothing(self) -> None:
        self.assertEqual(site_hide.read_hide('life-map', 'person').names, [])
        self.assertTrue(site_hide.read_hide('life-map', 'person').problems)
        self.assertTrue(site_hide.read_hide({'hide': {'a': 1}}, 'person').problems)
        self.assertTrue(site_hide.read_hide({'hide': [3, None]}, 'person').problems)
        self.assertTrue(site_hide.read_hide({'hid': ['life-map']}, 'person').problems)
        self.assertEqual(site_hide.read_hide(None, 'person').problems, [])


class MoreReadingTests(unittest.TestCase):

    def test_one_word_and_a_comma_line_read_as_lists(self) -> None:
        one = site_hide.read_hide({'hide': 'life-map'}, 'person')
        self.assertEqual((one.names, one.problems), (['life-map'], []))
        many = site_hide.read_hide({'hide': 'life-map, timeline'}, 'person')
        self.assertEqual((many.names, many.problems), (['life-map', 'timeline'], []))

    def test_the_workbench_names_of_the_foot_notes_mean_the_sites_own(self) -> None:
        got = site_hide.read_hide({'hide': ['research-notes', 'open-questions']}, 'person')
        self.assertEqual(got.names, ['notes-research', 'notes-questions'])
        self.assertEqual(got.workbench, [])

    def test_a_part_only_the_workbench_has_is_named_and_hides_nothing(self) -> None:
        got = site_hide.read_hide({'hide': ['question-log']}, 'person')
        self.assertEqual((got.names, got.workbench), ([], ['question-log']))
        self.assertEqual(site_hide.read_hide({'hide': ['research-notes']}, 'source').workbench,
                         ['research-notes'])


class CuttingTests(unittest.TestCase):
    PAGE = ('<body>\n<nav class="page-menu" aria-label="On this page">'
            '<a href="#a">A</a><a href="#b">B</a><a href="#c">C</a><a href="#d">D</a></nav>\n'
            '<section id="a" class="section section-a"><h2>A</h2></section>\n'
            '<section id="b" class="section section-b"><h2>B</h2>\n'
            '  <section id="inner" class="section section-inner">in</section>\n</section>\n'
            '<aside id="c" class="section section-c">C</aside>\n'
            '<section id="d" class="section section-d">D</section>\n</body>')

    def test_a_page_with_nothing_to_hide_comes_back_as_it_was(self) -> None:
        self.assertEqual(site_hide.strip_hidden(self.PAGE, ['zzz']), self.PAGE)
        self.assertEqual(site_hide.strip_hidden(self.PAGE, []), self.PAGE)

    def test_a_nested_section_goes_with_its_parent_and_its_menu_link_is_dropped(self) -> None:
        got = site_hide.strip_hidden(self.PAGE, ['b'])
        self.assertNotIn('section-b', got)
        self.assertNotIn('inner', got)
        self.assertNotIn('href="#b"', got)
        self.assertIn('section-a', got)
        self.assertIn('href="#a"', got)
        self.assertIn('<aside id="c"', got)
        self.assertNotIn('\n\n', got)

    def test_a_link_into_a_cut_part_keeps_its_words_and_loses_the_link(self) -> None:
        page = self.PAGE.replace('<aside id="c"', '<p><a class="more" href="#b">and 3 more</a> '
                                 '<a href="#a">stay</a></p><aside id="c"')
        got = site_hide.strip_hidden(page, ['b'])
        self.assertIn('and 3 more', got)
        self.assertNotIn('href="#b"', got)
        self.assertIn('<a href="#a">stay</a>', got)

    def test_the_foot_of_page_box_goes_when_both_its_parts_do(self) -> None:
        page = ('<div class="notes-pair" id="research-notes">\n'
                '<section id="notes-research" class="section section-notes-research">r</section>\n'
                '<section id="notes-questions" class="section section-notes-questions">q</section>\n'
                '</div>\n<p>end</p>')
        self.assertNotIn('notes-pair', site_hide.strip_hidden(page, ['notes-research', 'notes-questions']))
        self.assertIn('notes-pair', site_hide.strip_hidden(page, ['notes-research']))

    def test_an_aside_is_cut_too(self) -> None:
        got = site_hide.strip_hidden(self.PAGE, ['c'])
        self.assertNotIn('<aside', got)
        self.assertIn('section-d', got)

    def test_the_menu_goes_when_two_or_fewer_links_are_left(self) -> None:
        got = site_hide.strip_hidden(self.PAGE, ['b', 'c'])
        self.assertNotIn('page-menu', got)
        self.assertIn('section-a', got)


class _Edited(_BothCase):
    """A `--both` copy of the example archive with one record's header edited."""

    def person_pages(self):
        return {out.name: (out / 'persons' / f'{THOMAS}.html').read_text(encoding='utf-8')
                for out in (self.shared_out, self.linked_out)}


class SiteTests(_Edited):

    def test_a_hidden_part_is_gone_from_both_sites_and_the_rest_is_kept(self) -> None:
        self.both()
        before = self.person_pages()
        others = {p.name: p.read_bytes() for p in (self.shared_out / 'persons').glob('*.html')
                  if THOMAS not in p.name}
        for page in before.values():
            self.assertIn('id="life-map"', page)
            self.assertIn('id="timeline"', page)
            self.assertIn('href="#timeline"', page)
        self.set_field(THOMAS_FILE, HIDE_TWO, HIDE_TWO + 'site:\n  hide: [life-map, timeline]\n')
        _quiet(index_mod.build_index, self.root, {})
        self.both(fresh=True)
        for site_name, page in self.person_pages().items():
            self.assertNotIn('id="life-map"', page, site_name)
            self.assertNotIn('id="timeline"', page, site_name)
            self.assertNotIn('section-life-map', page, site_name)
            self.assertNotIn('href="#timeline"', page, site_name)
            self.assertNotIn('href="#life-map"', page, site_name)
            for kept in ('key-facts', 'life-story', 'records', 'family'):
                self.assertIn(f'id="{kept}"', page, f'{site_name}: {kept}')
            self.assertIn('href="#life-story"', page, site_name)
        for name, data in others.items():
            if name != f'{THOMAS}.html':
                self.assertEqual((self.shared_out / 'persons' / name).read_bytes(), data,
                                 f'{name} changed')
        self.assert_each_site_as_alone()

    def test_a_name_the_page_does_not_have_leaves_the_page_exactly_as_it_was(self) -> None:
        self.both()
        before = self.person_pages()
        self.set_field(THOMAS_FILE, HIDE_TWO, HIDE_TWO + 'site:\n  hide: [lifemap, says]\n')
        _quiet(index_mod.build_index, self.root, {})
        self.both(fresh=True)
        self.assertEqual(self.person_pages(), before)

    def test_a_source_part_and_a_place_part_can_be_hidden(self) -> None:
        self.both()
        census = self.shared_out / 'sources' / f'{CENSUS}.html'
        fairview = self.shared_out / 'places' / f'{FAIRVIEW}.html'
        self.assertIn('id="household"', census.read_text(encoding='utf-8'))
        self.assertIn('id="elsewhere"', fairview.read_text(encoding='utf-8'))
        self.set_field(CENSUS_FILE, 'source_type: census\n',
                       'source_type: census\nsite:\n  hide: [household]\n')
        self.set_field(FAIRVIEW_FILE, 'location: [39.8, -95.6]\n',
                       'location: [39.8, -95.6]\nsite:\n  hide: [elsewhere]\n')
        _quiet(index_mod.build_index, self.root, {})
        self.both(fresh=True)
        for out in (self.shared_out, self.linked_out):
            page = (out / 'sources' / f'{CENSUS}.html').read_text(encoding='utf-8')
            self.assertNotIn('id="household"', page)
            self.assertIn('id="says"', page)
            place = (out / 'places' / f'{FAIRVIEW}.html').read_text(encoding='utf-8')
            self.assertNotIn('id="elsewhere"', place)
            self.assertIn('id="who-was-here"', place)
        self.assert_each_site_as_alone()

    def test_a_quick_build_reaches_the_page_and_both_sites_stay_equal_to_their_own(self) -> None:
        self.both()
        self.set_field(THOMAS_FILE, HIDE_TWO, HIDE_TWO + 'site:\n  hide: [life-map]\n')
        _quiet(index_mod.update_index, self.root, {}, changed=True)
        self.both(changed=True)
        for out in (self.shared_out, self.linked_out):
            page = (out / 'persons' / f'{THOMAS}.html').read_text(encoding='utf-8')
            self.assertNotIn('id="life-map"', page)
            self.assertIn('id="timeline"', page)
        self.assert_each_site_as_alone()
        # And putting it back brings the part back in a quick build.
        self.set_field(THOMAS_FILE, 'site:\n  hide: [life-map]\n', '')
        _quiet(index_mod.update_index, self.root, {}, changed=True)
        self.both(changed=True)
        page = (self.shared_out / 'persons' / f'{THOMAS}.html').read_text(encoding='utf-8')
        self.assertIn('id="life-map"', page)
        self.assert_each_site_as_alone()

    def test_a_line_of_prose_that_says_site_is_not_the_key(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        record = Path(tmp.name) / 'p.md'
        record.write_text('---\nid: p-aaaaaaaaaa\n---\n\nBurial site: hide: [life-map]\n',
                          encoding='utf-8')
        builder = site._SiteBuilder.__new__(site._SiteBuilder)
        builder.workbench = False
        builder.archive_root = Path(tmp.name)
        builder.person_meta = {'p-aaaaaaaaaa': {'path': 'p.md'}}
        self.assertEqual(builder._hidden_sections('person.html', Path('p-aaaaaaaaaa.html')), frozenset())
        record.write_text('---\nid: p-aaaaaaaaaa\nsite:\n  hide: life-map\n---\n', encoding='utf-8')
        builder.__dict__.pop('_hide_memo')      # the build reads each record once
        self.assertEqual(builder._hidden_sections('person.html', Path('p-aaaaaaaaaa.html')),
                         frozenset({'life-map'}))

    def test_the_workbench_keeps_every_part(self) -> None:
        builder = site._SiteBuilder.__new__(site._SiteBuilder)
        builder.workbench = True
        self.assertEqual(builder._hidden_sections('person.html', Path(f'{THOMAS}.html')), frozenset())


class EveryPartTests(_BothCase):
    """Every part a person, source or place page has can be left off, and is gone
    from the finished file in a normal build, not only equal across build modes:
    the parts a slot holds (the links by the citation), the Related sources drawn once every
    source page is built, and a translation set beside a transcription."""

    RECORDS = (('persons', THOMAS, THOMAS_FILE, 'person'),
               ('sources', CENSUS, CENSUS_FILE, 'source'),
               ('places', FAIRVIEW, FAIRVIEW_FILE, 'place'))

    def prepare_archive(self) -> None:
        # a record that reads in two languages
        text = (self.root / CENSUS_FILE).read_text(encoding='utf-8')
        old = '    original_filename: 1880-census-fairview-hartley.txt\n'
        assert old in text
        (self.root / CENSUS_FILE).write_text(
            text.replace(old, old + '  - file: documents/census/1880-translation_s-4f5f215e60.txt\n'
                         '    role: translation\n', 1), encoding='utf-8', newline='\n')
        (self.root / 'documents' / 'census' / '1880-translation_s-4f5f215e60.txt').write_text(
            'The Hartley household, Fairview, in English.\n', encoding='utf-8', newline='\n')

    def parts(self, rel_dir: str, rid: str, kind: str) -> set[str]:
        found: set[str] = set()
        for out in (self.shared_out, self.linked_out):
            page = (out / rel_dir / f'{rid}.html').read_text(encoding='utf-8')
            found |= {m.group(1) for m in re.finditer(
                r'<(?:section|aside) id="([a-z-]+)" class="section section-\1[ "]', page)}
        return found & set(site_hide.section_names(kind))

    def test_each_part_of_each_kind_of_page_is_gone_from_the_written_file(self) -> None:
        self.both()
        want = {}
        for rel_dir, rid, rel, kind in self.RECORDS:
            want[rid] = self.parts(rel_dir, rid, kind)
        # the parts the example's pages are known to have
        self.assertTrue({'life-map', 'timeline', 'key-facts'} <= want[THOMAS], want[THOMAS])
        self.assertTrue({'says', 'transcription', 'related'} <= want[CENSUS], want[CENSUS])
        self.assertTrue({'elsewhere', 'who-was-here'} <= want[FAIRVIEW], want[FAIRVIEW])
        page = (self.shared_out / 'sources' / f'{CENSUS}.html').read_text(encoding='utf-8')
        self.assertIn('data-text="translation"', page)
        for rel_dir, rid, rel, kind in self.RECORDS:
            names = sorted(want[rid] | ({'translation', 'files'} if kind == 'source' else set()))
            head = {'person': HIDE_TWO, 'source': 'source_type: census\n',
                    'place': 'location: [39.8, -95.6]\n'}[kind]
            self.set_field(rel, head, head + f'site:\n  hide: [{", ".join(names)}]\n')
        _quiet(index_mod.build_index, self.root, {})
        self.both(fresh=True)
        for rel_dir, rid, rel, kind in self.RECORDS:
            for out in (self.shared_out, self.linked_out):
                page = (out / rel_dir / f'{rid}.html').read_text(encoding='utf-8')
                left = {m.group(1) for m in re.finditer(
                    r'<(?:section|aside) id="([a-z-]+)" class="section section-\1[ "]', page)}
                self.assertEqual(left & want[rid], set(), f'{out.name}/{rel_dir}/{rid}')
                self.assertNotIn('<!--fha-related-->', page)
                self.assertNotIn('data-text="translation"', page)
                self.assertNotIn('data-text-tools', page)
        self.assert_each_site_as_alone()

    def test_files_and_related_go_when_named_alone(self) -> None:
        self.both()
        for name in ('files', 'related', 'translation'):
            self.set_field(CENSUS_FILE, 'source_type: census\n',
                           f'source_type: census\nsite:\n  hide: [{name}]\n')
            _quiet(index_mod.build_index, self.root, {})
            self.both(fresh=True)
            for out in (self.shared_out, self.linked_out):
                page = (out / 'sources' / f'{CENSUS}.html').read_text(encoding='utf-8')
                self.assertNotIn(f'id="{name}" class="section', page, f'{out.name}: {name}')
                self.assertIn('id="says"', page)
            if name == 'translation':
                self.assertNotIn('data-text="translation"', page)
                self.assertIn('data-text-body="transcript"', page)
            self.set_field(CENSUS_FILE, f'site:\n  hide: [{name}]\n', '')


class PhotoLinkTests(_BothCase):
    """A photo page says where the photo appears; it must not point into a life
    story the owner left off the person's page."""
    photos = True

    def story_links(self) -> list[str]:
        out = []
        for folder in (self.shared_out, self.linked_out):
            for page in sorted((folder / 'photos').glob('*.html')):
                if f'persons/{THOMAS}.html#life-story' in page.read_text(encoding='utf-8'):
                    out.append(f'{folder.name}/{page.name}')
        return out

    def test_no_photo_page_links_into_a_hidden_life_story(self) -> None:
        self.both()
        self.assertTrue(self.story_links(), 'the example has no photo in the life story')
        self.set_field(THOMAS_FILE, HIDE_TWO, HIDE_TWO + 'site:\n  hide: [life-story]\n')
        _quiet(index_mod.build_index, self.root, {})
        write_photo_catalog(self.root)
        self.both(fresh=True)
        self.assertTrue(list((self.shared_out / 'photos').glob('*.html')))
        self.assertEqual(self.story_links(), [])
        for folder in (self.shared_out, self.linked_out):
            for page in (folder / 'photos').glob('*.html'):
                text = page.read_text(encoding='utf-8')
                if f'persons/{THOMAS}.html' not in text:
                    continue
                self.assertNotIn('In the life story', text, page.name)
        self.assert_each_site_as_alone()


class _Copy(unittest.TestCase):
    """A scratch copy of the example archive, to write to."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / 'archive'
        shutil.copytree(ROOT / 'example-archive', self.root,
                        ignore=shutil.ignore_patterns('generated', '.cache'))
        _quiet(index_mod.build_index, self.root, {})

    def text(self, rel: str) -> str:
        return (self.root / rel).read_bytes().decode('utf-8')

    def put(self, rel: str, old: str, new: str) -> None:
        path = self.root / rel
        text = path.read_bytes().decode('utf-8')
        self.assertIn(old, text)
        path.write_bytes(text.replace(old, new, 1).encode('utf-8'))


class VerbTests(_Copy):

    def test_hide_writes_one_key_and_reads_it_back_with_an_undo_line(self) -> None:
        before = self.text(THOMAS_FILE)
        code, out = _run(self.root, 'hide', THOMAS, 'life-map', 'timeline')
        self.assertEqual(code, 0, out)
        after = self.text(THOMAS_FILE)
        self.assertEqual(after, before.replace(HIDE_TWO, HIDE_TWO + 'site:\n  hide: [life-map, timeline]\n', 1))
        self.assertIn('Read back from the file: left off its page: life-map, timeline', out)
        self.assertIn(' site unhide ' + THOMAS + ' life-map timeline', out)
        self.assertIn('not what is private', out)

    def test_hiding_more_adds_to_the_list_and_a_name_already_there_is_left_alone(self) -> None:
        _run(self.root, 'hide', THOMAS, 'life-map')
        code, out = _run(self.root, 'hide', THOMAS, 'life-map')
        self.assertEqual(code, 0, out)
        self.assertIn('already left off', out)
        _run(self.root, 'hide', THOMAS, 'stories')
        meta = parse_frontmatter_strict(self.text(THOMAS_FILE))
        self.assertEqual(meta['site'], {'hide': ['life-map', 'stories']})

    def test_unhide_takes_a_name_out_and_the_last_one_takes_the_key_out(self) -> None:
        before = self.text(THOMAS_FILE)
        _run(self.root, 'hide', THOMAS, 'life-map', 'timeline')
        code, out = _run(self.root, 'unhide', THOMAS, 'life-map')
        self.assertEqual(code, 0, out)
        self.assertEqual(parse_frontmatter_strict(self.text(THOMAS_FILE))['site'], {'hide': ['timeline']})
        self.assertIn(' site hide ' + THOMAS + ' life-map', out)
        _run(self.root, 'unhide', THOMAS, 'timeline')
        self.assertEqual(self.text(THOMAS_FILE), before)

    def test_a_name_lint_warned_about_can_still_be_taken_out(self) -> None:
        self.put(THOMAS_FILE, HIDE_TWO, HIDE_TWO + 'site:\n  hide: [lifemap]\n')
        code, out = _run(self.root, 'unhide', THOMAS, 'lifemap')
        self.assertEqual(code, 0, out)
        self.assertNotIn('site:', self.text(THOMAS_FILE))

    def test_the_workbenchs_foot_note_names_are_written_as_the_sites_own(self) -> None:
        code, out = _run(self.root, 'hide', THOMAS, 'research-notes')
        self.assertEqual(code, 0, out)
        self.assertIn('notes-research', out)
        self.assertEqual(parse_frontmatter_strict(self.text(THOMAS_FILE))['site'],
                         {'hide': ['notes-research']})

    def test_a_part_only_the_workbench_shows_is_refused_with_what_to_use(self) -> None:
        before = self.text(THOMAS_FILE)
        code, out = _run(self.root, 'hide', THOMAS, 'question-log')
        self.assertNotEqual(code, 0)
        self.assertIn('only in the workbench', out)
        self.assertIn('key-facts', out)
        code, out = _run(self.root, 'hide', CENSUS, 'research-notes')
        self.assertNotEqual(code, 0)
        self.assertEqual(self.text(THOMAS_FILE), before)

    def test_a_name_hide_would_refuse_is_left_to_fha_undo(self) -> None:
        self.put(THOMAS_FILE, HIDE_TWO, HIDE_TWO + 'site:\n  hide: [lifemap, timeline, stories]\n')
        code, out = _run(self.root, 'unhide', THOMAS, 'lifemap', 'stories')
        self.assertEqual(code, 0, out)
        self.assertIn(' undo 1 ', out)       # `fha site hide` would put back only one of the two
        self.assertNotIn(' site hide ', out)
        self.assertIn('Taken out: lifemap', out)
        code, out = _run(self.root, 'unhide', THOMAS, 'timeline')
        self.assertIn('To undo:', out)
        self.assertIn(' site hide p-de957bcda1 timeline', out)

    def test_the_last_name_out_keeps_the_comments_written_under_site(self) -> None:
        self.put(THOMAS_FILE, HIDE_TWO, HIDE_TWO + 'site:\n  # busy page, kept short\n  hide: [life-map]\n')
        code, out = _run(self.root, 'unhide', THOMAS, 'life-map')
        self.assertEqual(code, 0, out)
        self.assertIn('site:\n  # busy page, kept short\n', self.text(THOMAS_FILE))
        self.assertEqual(site_hide.read_hide(parse_frontmatter_strict(self.text(THOMAS_FILE))['site'],
                                             'person').names, [])

    def test_a_one_word_hide_is_read_and_rewritten_as_a_list(self) -> None:
        self.put(THOMAS_FILE, HIDE_TWO, HIDE_TWO + 'site:\n  hide: life-map\n')
        code, out = _run(self.root, 'hide', THOMAS, 'stories')
        self.assertEqual(code, 0, out)
        self.assertEqual(parse_frontmatter_strict(self.text(THOMAS_FILE))['site'],
                         {'hide': ['life-map', 'stories']})

    def test_unhiding_a_typed_workbench_name_prints_the_undo_for_its_twin(self) -> None:
        self.put(THOMAS_FILE, HIDE_TWO, HIDE_TWO + 'site:\n  hide: [research-notes]\n')
        code, out = _run(self.root, 'unhide', THOMAS, 'research-notes')
        self.assertEqual(code, 0, out)
        self.assertIn(' site hide p-de957bcda1 notes-research', out)
        self.assertNotIn('Taken out', out)

    def test_hiding_the_twin_of_a_name_already_there_changes_nothing(self) -> None:
        self.put(THOMAS_FILE, HIDE_TWO, HIDE_TWO + 'site:\n  hide: [research-notes]\n')
        before = self.text(THOMAS_FILE)
        code, out = _run(self.root, 'hide', THOMAS, 'notes-research')
        self.assertEqual(code, 0, out)
        self.assertIn('nothing to change', out)
        self.assertEqual(self.text(THOMAS_FILE), before)

    def test_a_place_is_called_by_its_name(self) -> None:
        code, out = _run(self.root, 'hide', FAIRVIEW, 'elsewhere')
        self.assertIn('(Fairview)', out)

    def test_an_unknown_name_is_refused_with_the_list_and_nothing_is_written(self) -> None:
        before = self.text(THOMAS_FILE)
        code, out = _run(self.root, 'hide', THOMAS, 'lifemap')
        self.assertNotEqual(code, 0)
        self.assertIn('lifemap is not a part of a person page', out)
        self.assertIn('Did you mean `life-map`', out)
        self.assertIn('key-facts', out)
        self.assertEqual(self.text(THOMAS_FILE), before)
        # a name from another kind of page is refused too
        code, out = _run(self.root, 'hide', THOMAS, 'says')
        self.assertNotEqual(code, 0)
        self.assertEqual(self.text(THOMAS_FILE), before)

    def test_dry_run_writes_nothing(self) -> None:
        before = self.text(THOMAS_FILE)
        code, out = _run(self.root, 'hide', THOMAS, 'life-map', '--dry-run')
        self.assertEqual(code, 0, out)
        self.assertIn('[dry-run]', out)
        self.assertIn('+site:', out)
        self.assertEqual(self.text(THOMAS_FILE), before)

    def test_comments_and_other_keys_stay(self) -> None:
        self.put(THOMAS_FILE, HIDE_TWO,
                 HIDE_TWO + 'site:\n  # the owner likes it short\n  hide:\n    - timeline   # busy\n'
                 '    - life-map\n')
        before = self.text(THOMAS_FILE)
        self.assertTrue(site_hide.read_hide(parse_frontmatter_strict(before)['site'], 'person').names)
        # comments inside the list: refuse rather than lose them
        code, out = _run(self.root, 'hide', THOMAS, 'stories')
        self.assertNotEqual(code, 0)
        self.assertEqual(self.text(THOMAS_FILE), before)
        # a one-line list with a comment keeps both the comment and the line above it
        self.put(THOMAS_FILE, 'site:\n  # the owner likes it short\n  hide:\n    - timeline   # busy\n'
                 '    - life-map\n', 'site:\n  # the owner likes it short\n  hide: [timeline]   # busy\n')
        code, out = _run(self.root, 'hide', THOMAS, 'stories')
        self.assertEqual(code, 0, out)
        text = self.text(THOMAS_FILE)
        self.assertIn('  # the owner likes it short\n  hide: [timeline, stories]   # busy\n', text)
        self.assertEqual(text.replace('hide: [timeline, stories]', 'hide: [timeline]'),
                         before.replace('site:\n  # the owner likes it short\n  hide:\n    - timeline   # busy\n'
                                        '    - life-map\n',
                                        'site:\n  # the owner likes it short\n  hide: [timeline]   # busy\n'))

    def test_the_record_around_the_key_is_byte_for_byte(self) -> None:
        before = self.text(CENSUS_FILE)
        code, out = _run(self.root, 'hide', CENSUS, 'household')
        self.assertEqual(code, 0, out)
        after = self.text(CENSUS_FILE)
        self.assertEqual(after.replace('site:\n  hide: [household]\n', ''), before)

    def test_a_place_needs_its_page_and_then_keeps_the_choice_there(self) -> None:
        # Fairview has a page in the example; a place with none is told how to make one.
        code, out = _run(self.root, 'hide', FAIRVIEW, 'elsewhere')
        self.assertEqual(code, 0, out)
        self.assertEqual(parse_frontmatter_strict(self.text(FAIRVIEW_FILE))['site'],
                         {'hide': ['elsewhere']})
        (self.root / FAIRVIEW_FILE).unlink()
        code, out = _run(self.root, 'hide', FAIRVIEW, 'elsewhere')
        self.assertNotEqual(code, 0)
        self.assertIn('places page', out)

    def test_with_no_names_it_lists_what_is_left_off_and_the_parts_there_are(self) -> None:
        _run(self.root, 'hide', THOMAS, 'stories')
        code, out = _run(self.root, 'hide', THOMAS)
        self.assertEqual(code, 0, out)
        self.assertIn('left off its page now: stories', out)
        self.assertIn('life-map', out)

    def test_it_refuses_an_id_that_is_not_a_person_source_or_place(self) -> None:
        code, out = _run(self.root, 'hide', 'c-2e6b1f9c45', 'timeline')
        self.assertNotEqual(code, 0)
        self.assertIn('not the ID of a person, a source or a place', out)


class LintTests(_Copy):

    def w207(self) -> list[str]:
        findings, _registry = lint._run_lint_core(self.root, load_fha_yaml(self.root))
        return [f.message for f in findings if f.code == 'W207']

    def test_a_correct_key_and_a_page_without_one_are_quiet(self) -> None:
        self.assertEqual(self.w207(), [])
        _run(self.root, 'hide', THOMAS, 'life-map')
        self.assertEqual(self.w207(), [])

    def test_a_misspelt_name_is_named_with_the_parts_there_are(self) -> None:
        self.put(THOMAS_FILE, HIDE_TWO, HIDE_TWO + 'site:\n  hide: [lifemap, timeline]\n')
        found = self.w207()
        self.assertEqual(len(found), 1, found)
        self.assertIn('"lifemap"', found[0])
        self.assertIn('`life-map`', found[0])
        self.assertIn('key-facts', found[0])
        self.assertIn('Person p-de957bcda1', found[0])

    def test_a_source_and_a_place_are_checked_against_their_own_parts(self) -> None:
        self.put(CENSUS_FILE, 'source_type: census\n', 'source_type: census\nsite:\n  hide: [life-map]\n')
        self.put(FAIRVIEW_FILE, 'location: [39.8, -95.6]\n',
                 'location: [39.8, -95.6]\nsite:\n  hide: [says]\n')
        found = self.w207()
        self.assertEqual(len(found), 2, found)
        self.assertTrue(any('Source s-4f5f215e60' in m and '"life-map"' in m for m in found), found)
        self.assertTrue(any('Place l-7c1a9f4e22' in m and '"says"' in m for m in found), found)

    def test_the_wrong_shapes_are_warned(self) -> None:
        self.put(THOMAS_FILE, HIDE_TWO, HIDE_TWO + 'site: life-map\n')
        self.put(CENSUS_FILE, 'source_type: census\n', 'source_type: census\nsite:\n  hide: {a: 1}\n')
        found = self.w207()
        self.assertEqual(len(found), 2, found)
        self.assertTrue(any('should be a block' in m for m in found), found)
        self.assertTrue(any('list of section names' in m for m in found), found)
        self.assertFalse(any('until this is fixed' in m for m in found), found)

    def test_a_part_only_the_workbench_shows_is_warned_and_the_sites_own_name_is_not(self) -> None:
        self.put(THOMAS_FILE, HIDE_TWO, HIDE_TWO + 'site:\n  hide: [question-log, research-notes]\n')
        found = self.w207()
        self.assertEqual(len(found), 1, found)
        self.assertIn('question-log', found[0])
        self.assertIn('only in the workbench', found[0])


if __name__ == '__main__':
    unittest.main()
