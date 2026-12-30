"""
test_site_left_out.py - after a build, `fha site` says which optional pages it
left out and how to get each (tools/site_optional.py; TOOLING §12, "Pages left
out").

What the owner gains: someone who read about the family map or the statistics
page, and cannot find it on the site, is told whether it is off or waiting for
information, and the command that brings it.

What these protect: a line is there exactly when its page is not; it is never a
warning, so a clean build still ends with exit code 0; the dry run says the
same; `fha site page`, the workbench and a build with nothing to do say
nothing; and the map's line never tells that a hidden person is behind it.

Run:
    py -3.14 -m pytest tests/test_site_left_out.py -q
"""
from __future__ import annotations

import contextlib
import io
import os
import re
import sys
import time
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import _lib  # noqa: E402
import site_optional  # noqa: E402
import test_site_map as family  # noqa: E402

site = family.site

MAP = ('Family map: not built. No accepted fact on this site is at a place with a map position '
       'yet. `fha places geocode --all` looks up the places that have none and asks before it '
       'saves.')
CALENDAR = 'Family calendar: off. Turn it on with `fha site set calendar true`.'
STATISTICS = 'Family statistics: off. Turn it on with `fha site set statistics true`.'
WHATS_NEW = "What's new: off. Turn it on with `fha site set whats_new true`."
QUESTIONS = 'Questions for the family: off. Turn it on with `fha site set questions_page true`.'
ALL_OFF = {MAP, CALENDAR, STATISTICS, WHATS_NEW, QUESTIONS}
PAGE_OF = {MAP: 'map.html', CALENDAR: 'calendar.html', STATISTICS: 'statistics.html',
           WHATS_NEW: 'whats-new.html', QUESTIONS: 'questions.html'}
SETTING_OF = {CALENDAR: 'calendar', STATISTICS: 'statistics', WHATS_NEW: 'whats_new',
              QUESTIONS: 'questions_page'}


def said(lines) -> list[str]:
    """The left-out lines among `lines`, repeats kept."""
    lines = [line.removeprefix('- ') for line in lines]
    return [line for line in lines if line in ALL_OFF]


def block(lines) -> list[str]:
    """The "Pages not built:" block as printed: its heading and its lines."""
    at = lines.index('Pages not built:')
    end = next((i for i in range(at + 1, len(lines)) if not lines[i].startswith('- ')), len(lines))
    return lines[at:end]


class _Case(family._Base):

    def setUp(self) -> None:
        super().setUp()
        self.seed_family()

    def switch_on(self, *names: str) -> None:
        body = ''.join(f'  {name}: true\n' for name in names)
        (self.root / 'fha.yaml').write_text(
            'roots: {}\n' + (f'site:\n{body}' if body else ''), encoding='utf-8')

    def pin_ethel(self) -> None:
        self.claim('c-aaaaaaaaaa', 'birth', [family.ETHEL], family.FAIRVIEW,
                   roles={family.ETHEL: 'child'})

    def ready(self) -> None:
        """The index up to date with the records, as after `fha index`."""
        self.conn.commit()
        future = time.time() + 5
        os.utime(self.root / '.cache' / 'index.sqlite', (future, future))
        _lib.write_path_manifest(_lib.index_manifest_path(self.root),
                                 _lib.record_path_manifest(self.root))

    def command(self, *words: str, indexed: bool = True) -> tuple[int, list[str]]:
        """`fha site ...` as typed: its exit code and every line it printed.
        `indexed=False` leaves the index alone, so nothing has changed."""
        if indexed:
            self.ready()
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = site._standalone_main([*words, '--root', str(self.root), '--no-wait'])
        return code, out.getvalue().splitlines() + err.getvalue().splitlines()


class SharedSiteTests(_Case):

    def test_every_page_left_out_is_said_and_the_build_is_still_clean(self):
        code, lines = self.command()
        self.assertEqual(code, _lib.EXIT_CLEAN, lines)
        self.assertEqual(sorted(said(lines)), sorted(ALL_OFF))
        self.assertEqual(sorted(said(block(lines))), sorted(ALL_OFF))
        for page in PAGE_OF.values():
            self.assertFalse((self.root / 'generated' / 'site' / page).exists(), page)

    def test_a_page_that_is_built_has_no_line(self):
        for line, name in SETTING_OF.items():
            with self.subTest(name):
                self.switch_on(name)
                result = self.build()
                self.assertEqual(result['status'], 'ok', result['messages'])
                self.assertTrue((self.out / PAGE_OF[line]).is_file())
                self.assertEqual(set(said(result['left_out'])), ALL_OFF - {line})

    def test_with_all_of_them_built_nothing_is_said(self):
        self.pin_ethel()
        self.switch_on(*SETTING_OF.values())
        result = self.build()
        self.assertEqual(result['left_out'], [])
        _code, lines = self.command()
        self.assertNotIn('Pages not built:', lines)
        for page in PAGE_OF.values():
            self.assertTrue((self.out / page).is_file(), page)

    def test_a_map_only_hidden_people_would_fill_has_the_same_line(self):
        self.person(family.SECRET, 'Rupert Sequester', extra='restricted: true\n')
        self.person(family.LIVE, 'Walter Livesey', living='true')
        self.claim('c-aaaaaaaaaa', 'residence', [family.SECRET], family.FAIRVIEW)
        self.claim('c-bbbbbbbbbb', 'residence', [family.LIVE], family.ELM_CREEK)
        result = self.build()
        self.assertFalse((self.out / 'map.html').exists())
        self.assertEqual([n for n in result['notes'] + result['left_out'] if 'map' in n.lower()],
                         [MAP])

    def test_the_dry_run_says_the_same(self):
        self.switch_on('statistics')
        code, before = self.command('--dry-run')
        self.assertEqual(code, _lib.EXIT_CLEAN, before)
        self.assertFalse((self.root / 'generated' / 'site').exists())
        _code, after = self.command()
        self.assertEqual(block(before), block(after))
        self.assertEqual(set(said(before)), ALL_OFF - {STATISTICS})

    def test_a_quick_build_says_only_the_map_and_one_with_nothing_to_do_says_nothing(self):
        self.command()
        for extra in ([], ['--dry-run']):
            _code, lines = self.command(*extra, indexed=False)
            self.assertTrue(any('is up to date' in line for line in lines), lines)
            self.assertEqual(said(lines), [])
        path = self.root / f'people/hartley_{family.THOMAS}.md'
        path.write_text(path.read_text(encoding='utf-8') + '\n## Biography\n\nHe kept bees.\n',
                        encoding='utf-8')
        # A page switched off is a choice he is not reminded of at every edit.
        _code, lines = self.command('--dry-run')
        self.assertEqual(set(said(lines)), ALL_OFF)
        result = site.run_site(self.root, self.root / 'generated' / 'site', changed=True)
        self.assertIsNotNone(result['rebuilt'], result['notes'])
        self.assertEqual(result['left_out'], [MAP])

    def test_they_are_kept_apart_from_the_notes_and_the_workbench_messages(self):
        # The workbench's Publish shows a build's messages: a choice he made
        # is not repeated to him after every publish.
        result = self.build()
        self.assertEqual(set(result['left_out']), ALL_OFF)
        self.assertEqual(said(result['notes']), [])
        self.assertEqual(said(m.text for m in result.messages), [])

    def test_the_view_on_a_terminal_says_the_same_lines(self):
        # Without the cemetery, which no record names and a note is about.
        self.conn.execute('DELETE FROM places WHERE id = ?', (family.CEMETERY,))
        _code, plain = self.command()
        self.ready()
        err = io.StringIO()
        with unittest.mock.patch.object(site.site_status, 'is_terminal', lambda stream: True), \
                unittest.mock.patch.object(site.shutil, 'get_terminal_size',
                                           lambda *a, **k: os.terminal_size((80, 40))), \
                contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            site._standalone_main(['--full', '--root', str(self.root), '--no-wait'])
        drawn = ' '.join(re.sub(r'\x1b\[[0-9;?]*[A-Za-z]', '', err.getvalue()).split())
        self.assertIn(' '.join(block(plain)), drawn)
        self.assertIn('Nothing needs you. Pages not built:', drawn)

    def test_updating_one_page_says_nothing_of_them(self):
        self.command()
        for extra in ([], ['--dry-run']):
            code, lines = self.command('page', family.THOMAS, *extra)
            self.assertEqual(code, _lib.EXIT_CLEAN, lines)
            self.assertTrue(any('ebuil' in line for line in lines), lines)
            self.assertEqual(said(lines), [])


class PreviewTests(_Case):

    def test_a_preview_says_nothing_of_the_questions_page_it_never_has(self):
        for names in ((), ('questions_page',)):
            with self.subTest(names):
                self.switch_on(*names)
                result = self.build(linked=True)
                self.assertFalse((self.out / 'questions.html').exists())
                self.assertEqual(set(said(result['left_out'])), ALL_OFF - {QUESTIONS})

    def test_the_workbench_says_nothing(self):
        self.ready()
        result = site.run_site(self.root, self.out, linked=True, workbench=True)
        self.assertEqual(result['status'], 'ok', result['messages'])
        self.assertEqual(said(result['left_out']), [])

    def test_both_sites_in_one_run_say_each_line_once(self):
        for names, want in (((), ALL_OFF), (('questions_page',), ALL_OFF - {QUESTIONS})):
            self.switch_on(*names)
            for extra in (['--dry-run'], ['--full']):
                with self.subTest(names=names, extra=extra):
                    code, lines = self.command('--both', *extra)
                    self.assertEqual(code, _lib.EXIT_CLEAN, lines)
                    self.assertEqual(sorted(said(lines)), sorted(want))
                    self.assertEqual(lines.count('Pages not built:'), 1)

    def test_both_sites_say_nothing_of_a_map_the_preview_has(self):
        # Only a private person is placed: the preview has a map of it and the
        # shareable site has none. "Not built" would be false, and naming the
        # one site would tell that someone hidden is behind it.
        self.person(family.SECRET, 'Rupert Sequester', extra='restricted: true\n')
        self.claim('c-aaaaaaaaaa', 'residence', [family.SECRET], family.FAIRVIEW)
        for extra in (['--dry-run'], []):
            with self.subTest(extra):
                _code, lines = self.command('--both', *extra)
                self.assertEqual(set(said(lines)), ALL_OFF - {MAP}, lines)
        shared, preview = (self.root / 'generated' / name / 'map.html'
                           for name in ('site', 'site-linked'))
        self.assertEqual((shared.exists(), preview.exists()), (False, True))
        # The preview is up to date and only the shareable site is built.
        page = self.root / 'generated' / 'site' / 'persons' / f'{family.THOMAS}.html'
        page.write_bytes(page.read_bytes() + b'\n')
        for extra in (['--dry-run'], []):
            with self.subTest(extra, preview='up to date'):
                _code, lines = self.command('--both', *extra, indexed=False)
                self.assertTrue(any('is up to date' in line for line in lines), lines)
                self.assertNotIn(MAP, said(lines))


class TableTests(unittest.TestCase):

    # The other on and off settings: a part of a page, or on unless he turns
    # it off, so a build that lacks it needs no line.
    NOT_PAGES = {'completeness_rings', 'timeline_record_pictures', 'search', 'surname_pages'}

    def test_a_new_optional_page_cannot_be_forgotten(self):
        switches = {s.name for s in _lib.SITE_SETTINGS if s.kind == 'bool'}
        table = {p.setting for p in site_optional.PAGES if p.setting}
        self.assertEqual(switches - self.NOT_PAGES, table,
                         'a new switch: add its page to site_optional.PAGES and to '
                         '_SiteBuilder.left_out_notes, or name it in NOT_PAGES here')

    def test_every_setting_named_is_one_fha_site_set_knows(self):
        names = [p.setting for p in site_optional.PAGES if p.setting]
        self.assertEqual(sorted(names), sorted(SETTING_OF.values()))
        for name in names:
            setting = _lib.SITE_SETTING_BY_NAME[name]
            self.assertEqual((setting.kind, setting.default), ('bool', 'off'), name)

    def test_every_page_is_called_what_its_own_heading_says(self):
        for page in site_optional.PAGES:
            text = (ROOT / 'tools' / 'templates' / page.file).read_text(encoding='utf-8')
            heading = re.search(r'<h1.*?_page_symbol\.html" %}(.*?)</h1>', text).group(1)
            self.assertEqual(heading.replace(' {{ year }}', ''), page.title)


if __name__ == '__main__':
    unittest.main()
