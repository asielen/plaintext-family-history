"""`fha site set`, `fha site unset`, `fha site set --list` (TOOLING §12, "Site settings").

What the owner gets: a plain command that changes one setting of his site in
`fha.yaml` after checking its name and value, leaves every comment and blank
line of the file where it was, and says in words what changed and how to put
it back. A misspelt name is refused with the name he probably meant, and
`fha lint` (W206) warns about one already in the file.

Expected answers come from the rules (TOOLING §12, docs/CUSTOMIZING_SITE.md),
not from the code's output. `tools/site.py` is read as text to make sure the list of
settings here is the list the build reads.

Run: py -3.14 -m pytest tests/test_site_settings.py -q -n 1
"""

from __future__ import annotations

import argparse
import contextlib
import importlib.util
import io
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import lint  # noqa: E402
import site_settings as ss  # noqa: E402
from _lib import HOME_SECTIONS, SITE_SETTINGS, load_fha_yaml, shell_quote  # noqa: E402

_spec = importlib.util.spec_from_file_location('fha_site_settings_tests', ROOT / 'tools' / 'site.py')
site = importlib.util.module_from_spec(_spec)
sys.modules['fha_site_settings_tests'] = site
_spec.loader.exec_module(site)

EXAMPLE = ROOT / 'example-archive'
HARTLEY = 'p-de957bcda1'   # Thomas Hartley, in the example archive

CONFIG = """\
# fha.yaml - my archive
root_person: p-0a1b2c3d4e     # Alex James Bradford

roots:
  photos: photos

site:
  archive_name: The Hartley Family Archive   # shown on every page
  hero:
    image: s-ea61339378
    title: The Hartley and Bradford families
  home_person: p-de957bcda1   # pedigree starts at Thomas
  albums: [Old Fairview]

# trailing note
"""


def run(root: Path, *words: str, dry_run: bool = False) -> tuple[int, str, str]:
    args = argparse.Namespace(step=words[0], words=list(words[1:]), root=str(root),
                              list_settings=False, dry_run=dry_run)
    if '--list' in words:
        args.words = [w for w in words[1:] if w != '--list']
        args.list_settings = True
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = ss.cmd_settings(args)
    return code, out.getvalue(), err.getvalue()


class _Base(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / 'archive'
        self.root.mkdir()
        self.write(CONFIG)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def write(self, text: str, newline: str = '\n') -> None:
        (self.root / 'fha.yaml').write_bytes(text.replace('\n', newline).encode('utf-8'))

    def text(self) -> str:
        return (self.root / 'fha.yaml').read_bytes().decode('utf-8')

    def site_cfg(self) -> dict:
        return yaml.safe_load(self.text())['site']

    def refused(self, *words: str) -> str:
        code, _out, err = run(self.root, *words)
        self.assertEqual(code, 2, err)
        self.assertEqual(self.text(), CONFIG, 'a refused change must write nothing')
        return err


class SettingTests(_Base):
    def test_a_new_setting_is_added_to_the_site_block_and_nothing_else_moves(self) -> None:
        code, out, _err = run(self.root, 'set', 'calendar', 'yes')
        self.assertEqual(code, 0)
        self.assertEqual(self.text(), CONFIG.replace(
            '  albums: [Old Fairview]\n', '  albums: [Old Fairview]\n  calendar: true\n'))
        self.assertIn('Set calendar to true', out)
        self.assertIn('fha site unset calendar', out)

    def test_a_changed_setting_keeps_its_comment_and_says_what_it_was(self) -> None:
        code, out, _err = run(self.root, 'set', 'archive_name', 'The Bradford Family')
        self.assertEqual(code, 0)
        self.assertIn('  archive_name: The Bradford Family   # shown on every page\n', self.text())
        self.assertIn('from The Hartley Family Archive to The Bradford Family', out)
        self.assertIn(f'To undo: {ss.fha_launcher()} site set archive_name '
                      + shell_quote('The Hartley Family Archive'), out)

    def test_a_dotted_key_writes_inside_the_banner(self) -> None:
        run(self.root, 'set', 'hero.focus', 'center 30%')
        self.assertEqual(self.site_cfg()['hero']['focus'], 'center 30%')
        self.assertIn('    title: The Hartley and Bradford families\n    focus: center 30%\n',
                      self.text())

    def test_a_banner_written_as_a_bare_photo_becomes_a_mapping_keeping_the_photo(self) -> None:
        self.write(CONFIG.replace('  hero:\n    image: s-ea61339378\n    title: The Hartley '
                                  'and Bradford families\n', '  hero: s-ea61339378   # the banner\n'))
        code, _out, _err = run(self.root, 'set', 'hero.tagline', 'Six generations')
        self.assertEqual(code, 0)
        self.assertEqual(self.site_cfg()['hero'], {'image': 's-ea61339378', 'tagline': 'Six generations'})
        self.assertIn('hero:   # the banner\n', self.text())

    def test_a_file_with_no_site_block_gets_one_at_the_end(self) -> None:
        self.write('# mine\nroot_person: p-0a1b2c3d4e\n')
        run(self.root, 'set', 'hero.focus', 'left top')
        self.assertEqual(self.text(), '# mine\nroot_person: p-0a1b2c3d4e\n\nsite:\n  hero:\n'
                                      '    focus: left top\n')

    def test_a_list_is_written_in_one_line_in_place_of_the_old_one(self) -> None:
        self.write(CONFIG.replace('  albums: [Old Fairview]\n', '  albums:\n    - Old Fairview\n'
                                  '  search: false\n'))
        run(self.root, 'set', 'albums', 'Reunions, The Farm')
        self.assertEqual(self.site_cfg()['albums'], ['Reunions', 'The Farm'])
        self.assertEqual(self.site_cfg()['search'], False)
        self.assertNotIn('- Old Fairview', self.text())

    def test_windows_line_endings_stay(self) -> None:
        self.write(CONFIG, newline='\r\n')
        run(self.root, 'set', 'calendar', 'true')
        raw = self.text()
        self.assertEqual(raw.count('\n'), raw.count('\r\n'))
        self.assertEqual(self.site_cfg()['calendar'], True)

    def test_a_dry_run_shows_the_change_and_writes_nothing(self) -> None:
        code, out, _err = run(self.root, 'set', 'calendar', 'true', dry_run=True)
        self.assertEqual(code, 0)
        self.assertIn('Would set calendar', out)
        self.assertEqual(self.text(), CONFIG)

    def test_unset_removes_the_line_and_says_how_to_put_it_back(self) -> None:
        code, out, _err = run(self.root, 'unset', 'home_person')
        self.assertEqual(code, 0)
        self.assertNotIn('home_person', self.text())
        self.assertIn('fha site set home_person p-de957bcda1', out)

    def test_unset_of_the_last_banner_part_takes_the_empty_banner_with_it(self) -> None:
        run(self.root, 'unset', 'hero.image')
        run(self.root, 'unset', 'hero.title')
        self.assertNotIn('hero', self.site_cfg())
        self.assertNotIn('hero:', self.text())

    def test_unset_of_a_setting_that_is_not_there_changes_nothing(self) -> None:
        code, out, _err = run(self.root, 'unset', 'calendar')
        self.assertEqual(code, 0)
        self.assertIn('was not set', out)
        self.assertEqual(self.text(), CONFIG)

    def test_set_then_unset_gives_back_the_same_file(self) -> None:
        run(self.root, 'set', 'hero.focus', 'center 30%')
        run(self.root, 'set', 'fan_degrees', '270')
        run(self.root, 'unset', 'hero.focus')
        run(self.root, 'unset', 'fan_degrees')
        self.assertEqual(self.text(), CONFIG)

    def test_a_site_block_written_on_one_line_is_refused_not_rewritten(self) -> None:
        one_line = 'root_person: p-0a1b2c3d4e\nsite: {archive_name: Mine}\n'
        self.write(one_line)
        code, _out, err = run(self.root, 'set', 'calendar', 'true')
        self.assertEqual(code, 2)
        self.assertIn('one line', err)
        self.assertEqual(self.text(), one_line)


class RefusalTests(_Base):
    def test_a_misspelt_name_gets_the_nearest_name(self) -> None:
        self.assertIn('`fan_degrees`', self.refused('set', 'fan_dgrees', '180'))
        self.assertIn('`hero.focus`', self.refused('set', 'focus', 'top'))
        self.assertIn('`search`', self.refused('set', 'serach', 'false'))

    def test_a_name_with_dashes_is_read_as_the_setting(self) -> None:
        code, _out, _err = run(self.root, 'set', 'fan-degrees', '360')
        self.assertEqual(code, 0)
        self.assertEqual(self.site_cfg()['fan_degrees'], 360)

    def test_values_are_checked_the_way_the_build_checks_them(self) -> None:
        for words in (
            ('calendar', 'maybe'), ('fan_degrees', '90'), ('fan_generations', '7'),
            ('home_pedigree_generations', '9'), ('home_pedigree_generations', '0'),
            ('featured_article_min_words', '0'), ('featured_article_min_words', 'many'),
            ('calendar_box_years', '-1'), ('calendar_box_years', 'many'),
            ('picture_workers', '0'), ('photos', 'everything'), ('hero.portrait_size', 'huge'),
            ('hero.focus', 'somewhere nice'), ('hero.focus', '10px 20px'),
            ('contact_email', 'not an address'), ('ancestry_tree', 'abc'),
            ('archive_name', ''), ('hero', 'a.jpg'), ('albums', ' , '),
        ):
            with self.subTest(words=words):
                self.refused('set', *words)

    def test_good_values_are_accepted(self) -> None:
        for name, value, expected in (
            ('fan_degrees', '360', 360), ('fan_generations', '6', 6),
            ('home_pedigree_generations', '8', 8), ('picture_workers', 'AUTO', 'auto'),
            ('calendar_box_years', '0', 0), ('calendar_box_years', '100', 100),
            ('picture_workers', '3', 3), ('photos', 'All', 'all'),
            ('hero.portrait_size', 'Large', 'large'), ('ancestry_tree', '382013742308', '382013742308'),
            ('contact_email', 'family@example.com', 'family@example.com'),
            ('search', 'off', False), ('hero.focus', '50% 20%', '50% 20%'),
            ('archive_name', 'Hartley: a family', 'Hartley: a family'),
        ):
            with self.subTest(name=name):
                code, _out, err = run(self.root, 'set', name, value)
                self.assertEqual(code, 0, err)
                parts = name.split('.')
                got = self.site_cfg()
                for p in parts:
                    got = got[p]
                self.assertEqual(got, expected)

    def test_a_tree_number_stays_text_so_the_build_reads_it_as_digits(self) -> None:
        run(self.root, 'set', 'ancestry_tree', '382013742308')
        self.assertIsInstance(self.site_cfg()['ancestry_tree'], str)

    def test_the_wrong_number_of_words_says_how_to_ask(self) -> None:
        self.assertIn('fha site set hero.focus', self.refused('set', 'calendar'))
        self.assertIn('fha site unset hero.focus', self.refused('unset'))
        self.assertIn('fha site unset hero.focus', self.refused('unset', 'a', 'b'))


class ReviewFixTests(_Base):
    def test_a_comment_inside_a_list_is_never_dropped_in_silence(self) -> None:
        original = 'site:\n  albums:\n    # the family ones\n    - Old Fairview\n'
        self.write(original)
        for words in (('set', 'albums', 'Reunions'), ('unset', 'albums')):
            code, _out, err = run(self.root, *words)
            self.assertEqual(code, 2)
            self.assertIn('line 3', err)
            self.assertEqual(self.text(), original)

    def test_a_comment_beside_a_one_line_value_still_stays(self) -> None:
        self.write('site:\n  albums: [A]   # mine\n')
        run(self.root, 'set', 'albums', 'B, C')
        self.assertEqual(self.text(), 'site:\n  albums: [B, C]   # mine\n')

    def test_unsetting_the_whole_banner_prints_a_runnable_undo_for_each_part(self) -> None:
        code, out, _err = run(self.root, 'unset', 'hero')
        self.assertEqual(code, 0)
        self.assertNotIn('hero', self.site_cfg())
        undo = [ln.split('fha site ', 1)[1] for ln in out.splitlines()
                if ln.startswith('To put it back: ')]
        self.assertEqual(len(undo), 2, out)
        import shlex
        import unittest.mock
        with unittest.mock.patch.object(ss, 'find_source_record_path', return_value=self.root):
            self._replay(undo, shlex)
        self.assertEqual(self.site_cfg()['hero'], {'image': 's-ea61339378',
                                                    'title': 'The Hartley and Bradford families'})

    def _replay(self, undo, shlex) -> None:
        for ln in undo:
            words = shlex.split(ln, posix=sys.platform != 'win32')
            if sys.platform == 'win32':
                words = [w.strip('"') for w in words]
            self.assertEqual(words[0], 'set')
            self.assertEqual(run(self.root, *words)[0], 0, ln)

    def test_the_undo_of_a_bare_banner_is_the_image_part(self) -> None:
        self.write('site:\n  hero: s-ea61339378\n')
        _code, out, _err = run(self.root, 'unset', 'hero')
        self.assertIn('fha site set hero.image s-ea61339378', out)

    def test_one_is_not_the_same_setting_as_true(self) -> None:
        self.write('site:\n  calendar: 1\n')
        code, _out, _err = run(self.root, 'set', 'calendar', 'true')
        self.assertEqual(code, 0)
        self.assertEqual(self.text(), 'site:\n  calendar: true\n')


class AlbumUndoTests(_Base):
    def test_the_undo_of_a_plain_list_puts_the_same_list_back(self) -> None:
        self.write('site:\n  albums: [Reunions, The Farm]\n')
        _c, out, _e = run(self.root, 'set', 'albums', 'Other')
        undo = [ln for ln in out.splitlines() if ln.startswith('To undo: ')][0]
        import shlex
        words = shlex.split(undo.split('fha site ', 1)[1], posix=sys.platform != 'win32')
        words = [w.strip('"') for w in words]
        run(self.root, *words)
        self.assertEqual(self.site_cfg()['albums'], ['Reunions', 'The Farm'])

    def test_a_name_with_a_comma_gets_no_undo_command_that_would_write_two_albums(self) -> None:
        self.write('site:\n  albums: ["Christmas, 1980"]\n')
        _c, out, _e = run(self.root, 'set', 'albums', 'Other')
        self.assertNotIn('fha site set albums', out)
        self.assertIn('by hand', out)
        self.assertIn('Christmas, 1980', out)
        self.write('site:\n  albums: ["Christmas, 1980"]\n')
        _c, out, _e = run(self.root, 'unset', 'albums')
        self.assertNotIn('fha site set albums', out)
        self.assertIn('by hand', out)


class HeroFinderTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / 'fha.yaml').write_text(
            'roots:\n  photos: photos\nphotos_ignore:\n  - Flickr Export\n', encoding='utf-8')
        for rel in ('1900/a.jpg', 'Flickr Export/dup.jpg', '1900/dup.jpg',
                    '1910/two.jpg', '1920/two.jpg'):
            f = self.root / 'photos' / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(b'x')

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_a_copy_in_an_ignored_folder_does_not_make_the_name_ambiguous(self) -> None:
        finder = site._hero_finder(self.root)
        self.assertIsNotNone(finder('dup.jpg'))
        code, _out, err = run_with_finder(self.root, 'hero.image', 'dup.jpg')
        self.assertEqual(code, 0, err)

    def test_two_real_copies_are_still_refused(self) -> None:
        code, _out, err = run_with_finder(self.root, 'hero.image', 'two.jpg')
        self.assertEqual(code, 2)
        self.assertIn('could not find', err)


def run_with_finder(root: Path, name: str, value: str) -> tuple[int, str, str]:
    args = argparse.Namespace(step='set', words=[name, value], root=str(root),
                              list_settings=False, dry_run=False)
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = ss.cmd_settings(args, find_picture_for=site._hero_finder)
    return code, out.getvalue(), err.getvalue()


class HiddenKeyTests(_Base):
    def refused_unchanged(self, original: str, *words: str) -> None:
        self.write(original)
        code, _out, err = run(self.root, *words)
        self.assertEqual(code, 2, err)
        self.assertEqual(self.text(), original)

    def test_a_key_the_line_editor_cannot_see_is_refused_not_written_twice(self) -> None:
        self.refused_unchanged('site:\n  "archive_name": A\n', 'set', 'archive_name', 'B')
        self.refused_unchanged('site:\n  archive_name : A\n', 'set', 'archive_name', 'B')

    def test_search_with_a_space_before_the_colon_is_refused_too(self) -> None:
        self.refused_unchanged('site:\n  search : false\n', 'set', 'search', 'true')

    def test_unsetting_the_photo_of_a_bare_banner_removes_the_banner_line(self) -> None:
        self.write('site:\n  hero: s-ea61339378\n  search: false\n')
        code, _out, err = run(self.root, 'unset', 'hero.image')
        self.assertEqual(code, 0, err)
        self.assertEqual(self.text(), 'site:\n  search: false\n')


class LockTests(unittest.TestCase):
    def test_every_heavy_command_decorates_a_command_function(self) -> None:
        import ast
        tree = ast.parse((ROOT / 'tools' / 'site.py').read_text(encoding='utf-8'))
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef):
                for dec in node.decorator_list:
                    if isinstance(dec, ast.Call) and getattr(dec.func, 'id', '') == 'heavy_command':
                        self.assertTrue(node.name.startswith('_cmd_'),
                                        f'heavy_command wraps {node.name}, not a command')

    def test_the_picture_command_keeps_its_one_run_at_a_time_lock(self) -> None:
        self.assertTrue(hasattr(site._cmd_site_pictures, '__wrapped__'))
        self.assertFalse(hasattr(site._hero_finder, '__wrapped__'))


class WarningTests(_Base):
    @classmethod
    def setUpClass(cls) -> None:
        cls._copy = tempfile.TemporaryDirectory()
        cls.archive = Path(cls._copy.name) / 'example'
        shutil.copytree(EXAMPLE, cls.archive, ignore=shutil.ignore_patterns('generated', '.cache'))

    @classmethod
    def tearDownClass(cls) -> None:
        cls._copy.cleanup()

    def setUp(self) -> None:
        self.root = self.archive
        self.original = (self.root / 'fha.yaml').read_bytes()

    def tearDown(self) -> None:
        (self.root / 'fha.yaml').write_bytes(self.original)

    def test_the_last_line_names_commands_that_work_in_that_order(self) -> None:
        # fha.yaml counts as a record, so the shareable site is refused until
        # the index has read it: "run `fha site`" alone led to an error.
        import index as index_mod
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            index_mod.build_index(self.root, {})
            for words in (('set', 'statistics', 'true'), ('unset', 'statistics')):
                _code, out, _err = run(self.root, *words)
                self.assertEqual(out.splitlines()[-1],
                                 'Run `fha index`, then `fha site`, to rebuild the pages this changes.')
                self.assertEqual(site.run_site(self.root, self.root / 'generated' / 'site')['status'],
                                 'no-index')
                index_mod.update_index(self.root, {}, changed=True)
                self.assertEqual(site.run_site(self.root, self.root / 'generated' / 'site',
                                               dry_run=True)['status'], 'dry-run')

    def test_setting_what_is_already_there_changes_nothing(self) -> None:
        code, out, _err = run(self.root, 'set', 'home_person', HARTLEY.upper())
        self.assertEqual(code, 0)
        self.assertIn('already', out)
        self.assertEqual((self.root / 'fha.yaml').read_bytes(), self.original)

    def test_a_person_who_is_not_in_the_archive_is_refused(self) -> None:
        for name in ('home_person', 'featured_person'):
            code, _out, err = run(self.root, 'set', name, 'p-0000000000')
            self.assertEqual(code, 2)
            self.assertIn('no person p-0000000000', err)
        self.assertEqual((self.root / 'fha.yaml').read_bytes(), self.original)

    def test_something_that_is_not_a_person_number_is_refused(self) -> None:
        code, _out, err = run(self.root, 'set', 'home_person', 's-ea61339378')
        self.assertEqual(code, 2)
        self.assertIn('person number', err)

    def test_a_banner_source_that_does_not_exist_is_refused(self) -> None:
        code, _out, err = run(self.root, 'set', 'hero.image', 's-0000000000')
        self.assertEqual(code, 2)
        self.assertIn('no source s-0000000000', err)

    def test_sharing_all_photos_and_albums_say_what_stays_private(self) -> None:
        _c, out, _e = run(self.root, 'set', 'photos', 'all')
        self.assertIn('Living people and private records are still left out', out)
        _c, out, _e = run(self.root, 'set', 'albums', 'Reunions')
        self.assertIn('Living people and private records are still left out', out)

    def test_a_featured_person_who_is_living_is_allowed_with_a_note(self) -> None:
        living = None
        for path in (self.root / 'people').rglob('*.md'):
            id_ = re.search(r'_(p-[0-9a-z]{10})\.md$', path.name)
            if id_ and re.search(r'^living: true\s*$', path.read_text(encoding='utf-8'), re.M):
                living = id_.group(1)
        self.assertIsNotNone(living, 'the example archive has a living person')
        code, out, _err = run(self.root, 'set', 'featured_person', living)
        self.assertEqual(code, 0)
        self.assertIn('marked as living', out)


class HomeSectionTests(_Base):
    """`home.sections` and `home.headings.*`: the home page's order and words."""

    def test_the_order_and_a_heading_are_written_under_home(self) -> None:
        code, out, _err = run(self.root, 'set', 'home.sections', 'places, Family Lines, this_week')
        self.assertEqual(code, 0)
        self.assertIn('Left off the home page: home-stories, family-trees, own-pages, recently-added.', out)
        self.assertIn('fha site set calendar true', out)
        self.assertIn('fha site unset home.sections', out)
        code, out, _err = run(self.root, 'set', 'home.headings.family-lines', 'The families: where to start')
        self.assertEqual(code, 0)
        self.assertEqual(self.site_cfg()['home'], {
            'sections': ['places', 'family-lines', 'this-week'],
            'headings': {'family-lines': 'The families: where to start'}})
        self.assertEqual(self.text(), CONFIG.replace(
            '  albums: [Old Fairview]\n',
            '  albums: [Old Fairview]\n  home:\n    sections: [places, family-lines, this-week]\n'
            "    headings:\n      family-lines: 'The families: where to start'\n"))

    def test_undo_puts_the_file_back_to_the_byte(self) -> None:
        for newline in ('\n', '\r\n'):
            self.write(CONFIG, newline)
            before = self.text()
            for name, value in (('home.sections', 'places'), ('home.headings.places', 'Where they lived')):
                run(self.root, 'set', name, value)
                self.assertNotEqual(self.text(), before)
                code, out, _err = run(self.root, 'unset', name)
                self.assertEqual(code, 0)
                self.assertIn(f'site set {name} ', out)
                self.assertEqual(self.text(), before)

    def test_a_change_keeps_the_notes_around_it(self) -> None:
        self.write('site:\n  home:   # mine\n    headings:\n      # the map\n      places: Our places   # old\n'
                   '    sections:\n      - places\n      - own-pages\n  search: true\n')
        self.assertEqual(run(self.root, 'set', 'home.headings.places', 'Where they lived')[0], 0)
        code, out, _err = run(self.root, 'set', 'home.sections', 'own-pages')
        self.assertEqual(code, 0)
        self.assertIn(f'site set home.sections {shell_quote("places, own-pages")}', out)
        self.assertEqual(self.text(), 'site:\n  home:   # mine\n    headings:\n      # the map\n'
                         '      places: Where they lived   # old\n    sections: [own-pages]\n  search: true\n')

    def test_a_name_that_is_no_section_is_refused_with_the_list(self) -> None:
        err = self.refused('set', 'home.sections', 'places, famly-lines')
        self.assertIn('no section "famly-lines"', err)
        self.assertIn('Did you mean `family-lines`', err)
        self.assertIn('recently-added', err)
        self.assertIn('fha site unset home.sections', self.refused('set', 'home.sections', ' , '))
        self.assertIn('`home.headings.places`', self.refused('set', 'home.headings.plases', 'x'))
        self.assertIn('home.sections', self.refused('set', 'home', 'places'))
        self.assertIn('home.headings.places', self.refused('set', 'home.headings', 'places'))
        self.refused('set', 'home.headings.places', '')

    def test_a_home_block_it_cannot_edit_is_left_alone(self) -> None:
        for block in ('  home: {sections: [places]}\n', '  home: places\n'):
            self.write('site:\n' + block)
            code, _out, err = run(self.root, 'set', 'home.sections', 'own-pages')
            self.assertEqual(code, 2)
            self.assertIn('on one line', err)
            self.assertEqual(self.text(), 'site:\n' + block)

    def test_taking_out_the_whole_block_names_what_puts_each_part_back(self) -> None:
        run(self.root, 'set', 'home.sections', 'places')
        run(self.root, 'set', 'home.headings.places', 'Where they lived')
        code, out, _err = run(self.root, 'unset', 'home')
        self.assertEqual(code, 0)
        self.assertIn('site set home.sections ', out)
        self.assertIn('site set home.headings.places ', out)
        self.assertEqual(self.text(), CONFIG)

    def test_an_old_list_the_command_would_refuse_goes_back_with_fha_undo(self) -> None:
        self.write('site:\n  home:\n    sections: [plases]\n')
        _code, out, _err = run(self.root, 'set', 'home.sections', 'places')
        self.assertIn('fha undo', out)
        self.assertNotIn('site set home.sections', out)


class ListTests(_Base):
    def test_the_list_shows_every_setting_with_its_value_or_its_default(self) -> None:
        code, out, _err = run(self.root, 'set', '--list')
        self.assertEqual(code, 0)
        for setting in SITE_SETTINGS:
            self.assertIn(setting.name, out)
        self.assertRegex(out, r'archive_name\s+The Hartley Family Archive')
        self.assertRegex(out, r'calendar\s+\(not set; the site uses: off\)')

    def test_the_list_names_a_setting_the_site_does_not_read(self) -> None:
        self.write(CONFIG.replace('  albums: [Old Fairview]\n', '  fan_dgrees: 270\n'))
        _code, out, _err = run(self.root, 'set', '--list')
        self.assertIn('fan_dgrees (Did you mean `fan_degrees`', out)


class LintTests(_Base):
    def w206(self) -> list[str]:
        (self.root / 'people').mkdir(exist_ok=True)
        (self.root / 'sources').mkdir(exist_ok=True)
        (self.root / 'places').mkdir(exist_ok=True)
        findings, _registry = lint._run_lint_core(self.root, load_fha_yaml(self.root))
        return [f.message for f in findings if f.code == 'W206']

    def test_a_site_setting_the_build_does_not_read_is_named_with_the_nearest_name(self) -> None:
        self.write(CONFIG.replace('  albums: [Old Fairview]\n',
                                  '  fan_dgrees: 270\n  hero2: x\n').replace(
                                      '    title:', '    taglin: hi\n    title:'))
        found = self.w206()
        self.assertEqual(len(found), 3, found)
        self.assertTrue(any('"fan_dgrees"' in m and '`fan_degrees`' in m for m in found), found)
        self.assertTrue(any('"hero.taglin"' in m and '`hero.tagline`' in m for m in found), found)

    def test_the_home_pages_sections_are_known_and_a_misspelt_one_is_named(self) -> None:
        good = ('  home:\n    sections: [places, this-week]\n    headings:\n'
                '      places: Where they lived\n')
        self.write(CONFIG.replace('  albums: [Old Fairview]\n', good))
        self.assertEqual(self.w206(), [])
        self.write(CONFIG.replace('  albums: [Old Fairview]\n',
                                  good.replace('[places', '[plases').replace('  places:', '  plases:')
                                  + '    section: x\n'))
        found = self.w206()
        self.assertEqual(len(found), 3, found)
        for name, near in (('home.sections: plases', 'places'), ('home.headings.plases', 'home.headings.places'),
                           ('home.section', 'home.sections')):
            self.assertTrue(any(f'"{name}"' in m and f'`{near}`' in m for m in found), (name, found))

    def test_a_name_written_with_its_dots_is_named_with_how_to_write_it(self) -> None:
        # The build reads `hero:` with `focus:` under it, never a key `hero.focus:`.
        for block, name, above, key in (
                ('  hero.focus: center top\n', 'hero.focus', 'hero:', 'focus:'),
                ('  home.sections: [places]\n', 'home.sections', 'home:', 'sections:'),
                ('  home.headings.places: Our places\n', 'home.headings.places', 'home: headings:', 'places:'),
                ('  home:\n    headings.places: Our places\n', 'home.headings.places', 'home: headings:', 'places:')):
            with self.subTest(block=block):
                self.write(CONFIG.replace('  albums: [Old Fairview]\n', block))
                found = self.w206()
                self.assertEqual(len(found), 1, found)
                self.assertIn(f'"{name}"', found[0])
                self.assertIn(f'Write `{key}` on a line of its own under `{above}`', found[0])
                self.assertNotIn('Did you mean', found[0])
                _code, out, _err = run(self.root, 'set', '--list')
                self.assertIn(f'Write `{key}` on a line of its own under `{above}`', out)

    def test_home_settings_of_the_wrong_kind_are_an_e010_and_never_a_crash(self) -> None:
        for block, name in (('  home: [places]\n', 'site: home'),
                            ('  home:\n    sections: {places: 1}\n', 'site: home: sections'),
                            ('  home:\n    headings: places\n', 'site: home: headings'),
                            ('  home:\n    headings:\n      places: [a]\n', 'site: home: headings: places')):
            with self.subTest(block=block):
                self.write(CONFIG.replace('  albums: [Old Fairview]\n', block))
                self.w206()
                findings, _r = lint._run_lint_core(self.root, load_fha_yaml(self.root))
                self.assertTrue(any(f.code == 'E010' and f'`{name}:`' in f.message for f in findings), findings)

    def test_a_correct_file_is_quiet(self) -> None:
        self.assertEqual(self.w206(), [])


class SameListAsTheBuildTests(unittest.TestCase):
    """The list here is the list `tools/site.py` reads (so a new build setting
    cannot be left out of `fha site set` and lint W206)."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.source = (ROOT / 'tools' / 'site.py').read_text(encoding='utf-8')
        # Every tool that reads the site block, not only the build.
        cls.sources = [p.read_text(encoding='utf-8') for p in sorted((ROOT / 'tools').glob('*.py'))
                       if p.name != 'site_settings.py']

    def read_by_build(self) -> set[str]:
        names: set[str] = set()
        for s in self.sources:
            names |= set(re.findall(r"site_cfg\.get\('(\w+)'\)", s))
            names |= set(re.findall(r"site_cfg\[\s*'(\w+)'\s*\]", s))
            names |= set(re.findall(r"_site_switch\(\s*site_cfg,\s*'(\w+)'", s))
            names |= set(re.findall(r"whole\('(\w+)'", s))
            names |= {f'hero.{k}' for k in re.findall(r"hero_cfg\.get\('(\w+)'\)", s)}
        return names

    def test_every_setting_the_build_reads_is_on_the_list(self) -> None:
        known = {x.name for x in SITE_SETTINGS}
        missing = self.read_by_build() - known
        self.assertFalse(missing, f'a tool reads these `site:` settings that fha site set does not '
                                  f'know (add them to _lib.SITE_SETTINGS): {sorted(missing)}')

    def test_every_setting_on_the_list_is_read_by_a_tool(self) -> None:
        read = self.read_by_build()
        # Read through a table or a mapping rather than a literal `.get('x')`.
        indirect = {'hero', 'hero.image', 'hero.title', 'hero.tagline', 'hero.focus',
                    'hero.portrait_size', 'home', 'home.sections', 'home.headings'}
        # One line for each section, read together from `home.headings`.
        headings = {f'home.headings.{name}' for name in HOME_SECTIONS}
        for setting in SITE_SETTINGS:
            with self.subTest(setting=setting.name):
                if setting.name in headings:
                    continue
                if setting.name in indirect:
                    key = setting.name.split('.')[-1]
                    self.assertTrue(any(f"get('{key}')" in s for s in self.sources), setting.name)
                else:
                    self.assertIn(setting.name, read,
                                  f'{setting.name} is on the list but no tool reads it')

    def test_the_limits_match_the_build(self) -> None:
        by = {x.name: x for x in SITE_SETTINGS}
        self.assertEqual(by['home_pedigree_generations'].high, site._HOME_PEDIGREE_GENERATIONS_MAX)
        self.assertEqual(by['fan_generations'].high, site._FAN_GENERATIONS_MAX)
        self.assertEqual(tuple(by['fan_degrees'].choices), tuple(site._FAN_DEGREES))
        self.assertEqual(tuple(by['hero.portrait_size'].choices), tuple(site._PORTRAIT_SIZES))
        self.assertEqual(ss._PICTURE_WORKERS_LIMIT, site._PICTURE_WORKERS_LIMIT)
        for good in ('center 30%', 'left top', '50% 20%', 'Center', 'top'):
            self.assertTrue(ss._FOCUS_RE.match(good) and site._HERO_FOCUS_RE.match(good), good)
        for bad in ('middle', '10px', 'left top bottom', ''):
            self.assertFalse(ss._FOCUS_RE.match(bad) or site._HERO_FOCUS_RE.match(bad), bad)


class CommandLineTests(unittest.TestCase):
    def parse(self, *argv: str) -> argparse.Namespace:
        parser = argparse.ArgumentParser()
        site._add_site_args(parser)
        return parser.parse_args(list(argv))

    def test_set_unset_and_list_parse_and_a_plain_build_is_not_one_of_them(self) -> None:
        a = self.parse('set', 'hero.focus', 'center 30%')
        self.assertEqual((a.step, a.words), ('set', ['hero.focus', 'center 30%']))
        b = self.parse('set', '--list')
        self.assertTrue(b.list_settings)
        c = self.parse('unset', 'hero.focus')
        self.assertEqual((c.step, c.words), ('unset', ['hero.focus']))
        d = self.parse('--full')
        self.assertEqual((d.step, d.words, d.list_settings), (None, [], False))

    def test_the_list_flag_without_set_is_not_taken_for_a_build(self) -> None:
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = site._cmd_site(self.parse('--list'))
        self.assertNotEqual(code, 0)


if __name__ == '__main__':
    unittest.main()
