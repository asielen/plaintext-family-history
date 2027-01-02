"""
test_site_code.py - the list of site updates is right (tools/site_code.py,
tools/site_updates.json; TOOLING §12, "After an update of the tools").

An owner's next site build after `fha update-tools` trusts two files: the hash
of what the pages are made from, and the entry saying which pages a change
reached. This file fails when the first is out of date, when a change to the
site's code or a template has no entry, and when a build uses code or a file
the hash leaves out.
"""

from __future__ import annotations

import contextlib
import functools
import io
import json
import re
import shutil
import sys
import tempfile
import threading
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / 'tools'
DESIGN = ROOT / 'design'
sys.path.insert(0, str(TOOLS))

import _lib  # noqa: E402
import index as index_mod  # noqa: E402
import site_code  # noqa: E402
import site_css  # noqa: E402
import site_updates  # noqa: E402

WRITE_IT = ('Run `python tools/scaffold.py write-manifest --repo .` and commit tools/site_code.json '
            'and tools/site_updates.json with manifest.json.')


@functools.cache
def _real() -> site_code.SiteCode:
    return site_code.SiteCode(TOOLS, DESIGN)


class TestTheCommittedAnswer(unittest.TestCase):
    def test_the_committed_answer_is_what_the_source_says(self) -> None:
        kept = json.loads((TOOLS / site_updates.CODE_FILE).read_text(encoding='utf-8'))
        self.assertEqual(kept, _real().record(), WRITE_IT)

    def test_every_change_to_the_site_has_its_entry(self) -> None:
        entries = site_updates.read_list(TOOLS)
        self.assertTrue(entries)
        self.assertEqual(site_code.list_problems(entries, _real().fingerprint), [])

    def test_the_running_tools_use_the_committed_answer(self) -> None:
        self.assertEqual(site_updates.pages_fingerprint(TOOLS, DESIGN), _real().fingerprint)

    def test_the_files_are_in_the_packing_list(self) -> None:
        packed = {e['path'] for e in json.loads((ROOT / 'manifest.json').read_text(encoding='utf-8'))['files']}
        for name in (site_updates.CODE_FILE, site_updates.LIST_FILE, 'site_updates.py'):
            self.assertIn(f'.fha/tools/{name}', packed)

    def test_tools_no_page_is_made_from_are_left_out(self) -> None:
        for name in ('lint.py', 'README.md', 'serve.py', 'scaffold.py', 'fha.py', 'site_css_check.py'):
            self.assertTrue((TOOLS / name).is_file(), name)
            self.assertNotIn(name, _real().files)

    def test_the_site_imports_what_it_uses_of_lib_by_name(self) -> None:
        """`_lib.something` worked out while running would not be seen."""
        for name in _real().modules:
            text = (TOOLS / name).read_text(encoding='utf-8')
            self.assertIsNone(re.search(r'^\s*(import _lib\b|from _lib import \*)', text, re.M), name)


class TestWhatABuildUses(unittest.TestCase):
    def test_every_function_and_file_a_build_uses_is_counted(self) -> None:
        from fha import _load_site_module
        site = _load_site_module()
        called: set[str] = set()
        opened: set[str] = set()
        modules: set[str] = set()
        lib = str(Path(_lib.__file__).resolve()).casefold()
        tools = str(TOOLS.resolve()).casefold()
        watching = True

        def note_call(frame, event, _arg) -> None:
            if event != 'call':
                return
            name = frame.f_code.co_filename.casefold()
            if name == lib:
                called.add(frame.f_code.co_qualname.split('.')[0])
            elif name.startswith(tools) and name.endswith('.py'):
                modules.add(Path(frame.f_code.co_filename).name)

        def note_open(event, args) -> None:
            if watching and event == 'open' and isinstance(args[0], (str, Path)):
                path = Path(args[0])
                if path.is_absolute() and path.suffix != '.pyc' and path.is_relative_to(TOOLS):
                    opened.add(path.relative_to(TOOLS).as_posix())
        sys.addaudithook(note_open)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'archive'
            shutil.copytree(ROOT / 'example-archive', root,
                            ignore=shutil.ignore_patterns('generated', '.cache'))
            quiet = (contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()))
            with quiet[0], quiet[1]:
                index_mod.build_index(root, {})
                # The scripts are copied without a look inside: what is opened
                # is then what a page is drawn from.
                with unittest.mock.patch.object(site._SiteBuilder, '_copy_vendor', lambda self: None):
                    opened.clear()
                    threading.setprofile(note_call)
                    sys.setprofile(note_call)
                    try:
                        for linked in (False, True):
                            out = Path(tmp) / f'site-{linked}'
                            site.run_site(root, out, linked=linked)
                            site.run_site(root, out, linked=linked, changed=True)
                    finally:
                        sys.setprofile(None)
                        threading.setprofile(None)
        watching = False
        called -= {'<module>', '<lambda>', '<genexpr>', '<listcomp>', '<setcomp>', '<dictcomp>'}
        self.assertGreater(len(called), 100)
        self.assertEqual(sorted(called - _real().names), [])
        self.assertEqual(sorted(modules - set(_real().files)), [])
        answers = {site_updates.CODE_FILE, site_updates.LIST_FILE, _lib.INDEX_CODE_FILE}
        copied = {name for name in opened if site_updates.is_copied(name) and name not in _real().files}
        self.assertEqual(sorted(name for name in opened - set(_real().files) - answers - copied
                                if not name.endswith('.py')), [])
        # The fingerprint of the copies opens them all; the world outline is
        # the one script a page is drawn from.
        self.assertIn('templates/vendor/fha-world.js', _real().files)
        reads = [line for name in _real().modules
                 for line in (TOOLS / name).read_text(encoding='utf-8').splitlines()
                 if re.search(r"/ 'vendor' / '", line) and '__file__' in line]
        self.assertEqual(len(reads), 1, reads)


_LIB = '''
"""Shared code."""
def code_file_hash(paths):
    return 1
LIMIT = 3
def shown(x):
    """What it does."""
    return inner(x) + LIMIT
def inner(x):
    return x
def for_lint(x):
    return x
def _is_private(x):
    return True
'''
_SITE = '''
import site_extra
from _lib import shown, _is_private
HELD_SQL = 'AND NOT held'
def page():
    return shown(1), _is_private(2), HELD_SQL
class Builder:
    def _photos_held(self):
        return [self]
'''


class TestMadeUpTools(unittest.TestCase):
    """What counts as a change, on tools small enough to read."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tools, self.design = Path(tmp.name) / 'tools', Path(tmp.name) / 'design'
        for rel, text in {
                '_lib.py': _LIB, 'site.py': _SITE, 'site_extra.py': 'WORDS = "a"\n',
                'lint.py': 'from _lib import for_lint\n', 'README.md': 'Read me\n',
                'templates/person.html': '<p>\n', 'templates/base.html': '<html>\n',
                'templates/_chrome.html': '<nav>\n', 'templates/vendor/fha-world.js': 'world\n',
                'templates/vendor/fha-site.js': 'script\n', 'census_fields/1900.json': '{}\n'}.items():
            self.write(self.tools / rel, text)
        for rel in ('styles.css', 'custom.css', 'symbols/page-person.svg', 'fonts/a.woff2'):
            self.write(self.design / rel, rel)
        self.write(self.tools / site_updates.LIST_FILE,
                   json.dumps({'updates': [{'what': 'First', 'pages': ['all'], 'code': ''}]}))
        self.assertEqual(site_code.write_site_code(self.tools, self.design), [])
        self.before = self.prints()

    def write(self, path: Path, text: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8', newline='\n')

    def edit(self, rel: str, old: str, new: str) -> None:
        path = self.tools / rel
        text = path.read_text(encoding='utf-8')
        self.assertIn(old, text)
        self.write(path, text.replace(old, new, 1))

    def prints(self) -> tuple[str, str]:
        return (site_updates.pages_fingerprint(self.tools, self.design),
                site_updates.copied_fingerprint(self.tools, self.design))

    def rewritten(self) -> tuple[str, str]:
        """The hashes once the tool builder has run write-manifest."""
        site_code.write_site_code(self.tools, self.design)
        return self.prints()

    def test_code_no_page_uses_changes_nothing(self) -> None:
        self.write(self.tools / 'lint.py', 'from _lib import for_lint\nprint(1)\n')
        self.write(self.tools / 'README.md', 'Read me again\n')
        self.assertEqual(self.prints(), self.before)
        self.edit('_lib.py', 'def for_lint(x):\n    return x', 'def for_lint(x):\n    return -x')
        self.edit('_lib.py', 'What it does.', 'What it does, in other words.')
        self.assertEqual(self.rewritten(), self.before)

    def test_code_a_page_uses_changes_the_pages_hash_only(self) -> None:
        for rel, old, new in (('_lib.py', 'def inner(x):\n    return x', 'def inner(x):\n    return -x'),
                              ('_lib.py', 'LIMIT = 3', 'LIMIT = 4'),
                              ('site_extra.py', '"a"', '"b"'), ('site.py', 'shown(1)', 'shown(2)'),
                              ('templates/person.html', '<p>', '<div>'),
                              ('census_fields/1900.json', '{}', '[]')):
            with self.subTest(rel=rel, new=new):
                before = self.rewritten()
                self.edit(rel, old, new)
                after = self.rewritten()
                self.assertNotEqual(after[0], before[0])
                self.assertEqual(after[1], before[1])
                self.assertTrue(any('no entry says' in p for p in site_code.write_site_code(
                    self.tools, self.design)))

    def test_a_script_style_or_drawing_changes_the_copies_hash_only(self) -> None:
        for path in (self.tools / 'templates/vendor/fha-site.js', self.design / 'styles.css',
                     self.design / 'symbols/page-person.svg', self.design / 'fonts/a.woff2'):
            with self.subTest(path=path.name):
                before = self.prints()
                self.write(path, f'{path.name} changed')
                self.assertEqual(self.prints()[0], before[0])
                self.assertNotEqual(self.prints()[1], before[1])

    def test_a_doubt_is_in_no_list(self) -> None:
        """A tool edited without the answer written again, a template or a
        drawing that came, an answer that is gone."""
        known = self.before[0]

        def doubted() -> None:
            self.assertNotEqual(self.prints()[0], known)
            self.assertIsNone(site_updates.pages_changed_since(
                '-'.join(self.before), '-'.join(self.prints()), self.tools))
        self.edit('site.py', 'shown(1)', 'shown(2)')
        doubted()
        self.edit('site.py', 'shown(2)', 'shown(1)')
        self.assertEqual(self.prints(), self.before)
        for path in (self.tools / 'templates' / 'new.html', self.design / 'symbols' / 'new.svg'):
            self.write(path, 'new')
            doubted()
            path.unlink()
        (self.tools / site_updates.CODE_FILE).unlink()
        doubted()

    def test_the_owners_style_sheets_are_not_the_tools(self) -> None:
        self.write(self.design / 'custom.css', 'mine')
        self.write(self.design / 'css' / 'mine.css', 'mine')
        self.assertEqual(self.prints(), self.before)

    def test_a_change_to_what_stays_home_must_say_every_page(self) -> None:
        for rel, old, new in (('_lib.py', 'return True', 'return False'),
                              ('site.py', "HELD_SQL = 'AND NOT held'", "HELD_SQL = ''"),
                              ('site.py', 'return [self]', 'return []'),
                              ('templates/base.html', '<html>', '<html lang="en">')):
            with self.subTest(new=new):
                first = json.dumps({'updates': [{'what': 'First', 'pages': ['all'], 'code': ''}]})
                self.write(self.tools / site_updates.LIST_FILE, first)
                self.assertEqual(site_code.write_site_code(self.tools, self.design), [])
                entries = json.loads((self.tools / site_updates.LIST_FILE).read_text(encoding='utf-8'))
                entries['updates'].append({'what': 'Who is private', 'pages': ['people'], 'code': ''})
                self.write(self.tools / site_updates.LIST_FILE, json.dumps(entries))
                self.edit(rel, old, new)
                problems = site_code.write_site_code(self.tools, self.design)
                self.assertEqual(len(problems), 1, problems)
                self.assertIn('must be ["all"]', problems[0])

    def test_an_entry_names_pages_that_exist(self) -> None:
        code = 'a' * 16
        for pages, wrong in ((['sources:book', 'calendar'], False), ([], False), (['sources:'], True),
                             (['persons'], True), ('all', True)):
            with self.subTest(pages=pages):
                found = site_code.list_problems([{'what': 'x', 'pages': pages, 'code': code}], code)
                self.assertEqual(bool(found), wrong, found)


class TestPagesChangedSince(unittest.TestCase):
    def since(self, was, *pages, now: str = 'c3-x'):
        entries = [{'what': f'w{i}', 'pages': p, 'code': f'c{i}'} for i, p in enumerate(pages, 1)]
        with unittest.mock.patch.object(site_updates, 'read_list', lambda _tools: entries):
            return site_updates.pages_changed_since(was, now)

    def test_the_entries_after_the_one_a_build_was_made_by(self) -> None:
        pages = (['all'], ['sources:book'], ['calendar', 'sources:book'])
        self.assertEqual(self.since('c1-x', *pages).pages, ('sources:book', 'calendar'))
        self.assertEqual(self.since('c2-y', *pages).what, ('w3',))
        self.assertEqual(self.since('c3-y', *pages).pages, ())

    def test_a_doubt_is_a_full_build(self) -> None:
        self.assertIsNone(self.since('c0-x', [], [], []))                # not in the list
        self.assertIsNone(self.since('0123456789abcdef0123', [], [], []))  # before the list
        self.assertIsNone(self.since(None, [], [], []))
        self.assertIsNone(self.since('c1-x', [], ['all'], []))
        self.assertIsNone(self.since('c1-x', [], ['a new kind'], []))
        self.assertIsNone(self.since('c1-x', [], [], [], now='c9-x'))    # these tools are not its last

    def test_in_words(self) -> None:
        self.assertEqual(site_updates.in_words(['sources:book']), 'the pages of book sources')
        self.assertEqual(site_updates.in_words(['sources:vital-record', 'people', 'calendar']),
                         "the pages of vital record sources, every person's page and the calendar")
        self.assertEqual(site_updates.in_words(['sources', 'sources:book']), "every source's page")


if __name__ == '__main__':
    unittest.main()
