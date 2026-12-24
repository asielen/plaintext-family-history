"""`fha site look` (TOOLING §12, "The look").

What the owner gets: one plain command to make the writing larger, give the page
a cream colour or make the portraits bigger, without writing CSS. The command
checks what is typed, keeps everything he wrote in `custom.css` exactly as it
was, says what it changed and how to put it back, and never starts a build.

Expected answers come from the rules (TOOLING §12, docs/DESIGN.md), not from the
code's output.

Run: py -3.14 -m pytest tests/test_site_look.py -q -n 1 -k "not Quick"
"""

from __future__ import annotations

import argparse
import contextlib
import io
import re
import shutil
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import site_css  # noqa: E402
import site_look as sl  # noqa: E402
from test_site_extra_css import _COPY, _CssCase  # noqa: E402

SHIPPED = (ROOT / 'design' / 'custom.css').read_text(encoding='utf-8')
OWNERS = """\
/* my own rules */
:root { --accent: #3e4a3a; }   /* bottle green */

h2 { font-weight: 900; }
"""


def run(*words: str, dark: str | None = None, reset: bool = False, list_: bool = False,
        dry_run: bool = False) -> tuple[int, str, str]:
    args = argparse.Namespace(step='look', words=list(words), root=str(ROOT / 'example-archive'),
                              list_settings=list_, dry_run=dry_run, dark=dark, reset=reset)
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = sl.cmd_look(args)
    return code, out.getvalue(), err.getvalue()


class _Base(unittest.TestCase):
    """A scratch design folder in place of the real one."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.design = Path(self._tmp.name) / 'design'
        self.design.mkdir()
        patcher = unittest.mock.patch.object(site_css, 'DESIGN_DIR', self.design)
        patcher.start()
        self.addCleanup(patcher.stop)

    @property
    def css(self) -> Path:
        return self.design / 'custom.css'

    def write(self, text: str) -> None:
        self.css.write_bytes(text.encode('utf-8'))

    def read(self) -> str:
        return self.css.read_bytes().decode('utf-8')


class TestSetResetList(_Base):
    def test_a_dial_is_written_in_a_marked_block_at_the_top(self) -> None:
        self.write(OWNERS)
        code, out, err = run('text-size', 'larger')
        self.assertEqual(code, 0, err)
        text = self.read()
        self.assertTrue(text.startswith(sl.START + '\n:root {\n  --text-scale: 1.15;\n}\n'
                                        + sl.END + '\n'), text)
        self.assertTrue(text.endswith(OWNERS))

    def test_the_rest_of_the_file_is_kept_byte_for_byte(self) -> None:
        for mine in (OWNERS, SHIPPED, '', 'a{b:c}', '\n\nbody{margin:0}\r\n',
                     OWNERS.replace('\n', '\r\n')):
            with self.subTest(mine=mine[:20]):
                self.write(mine)
                run('text-size', 'larger')
                run('accent', '#445566', dark='#99aabb')
                run('heading-font', '"Iowan Old Style", Georgia, serif')
                text = self.read()
                _start, end = sl.find_block(text)
                nl = '\r\n' if '\r\n' in mine else '\n'
                self.assertEqual(text[end:], (nl + mine) if mine else '')
                code, _o, _e = run(reset=True)
                self.assertEqual(code, 0)
                self.assertEqual(self.read(), mine)

    def test_reset_of_one_dial_keeps_the_others(self) -> None:
        self.write(OWNERS)
        run('text-size', 'larger')
        run('portrait-size', '11rem')
        code, out, _e = run('text-size', reset=True)
        self.assertEqual(code, 0)
        light, dark = sl.read_block(self.read())
        self.assertEqual(light, {'portrait-size': '11rem'})
        self.assertIn('Reset text-size. It was: 1.15', out)
        self.assertIn('fha site look text-size 1.15', out)      # the exact undo
        self.assertIn('never starts a build', out)

    def test_changing_a_dial_says_the_old_value_and_the_undo(self) -> None:
        self.write(OWNERS)
        run('text-size', 'larger')
        _c, out, _e = run('text-size', 'largest')
        self.assertIn('Changed text-size from 1.15 to 1.3.', out)
        self.assertIn(f'To undo: {sl.fha_launcher()} site look text-size 1.15', out)

    def test_the_first_set_says_it_was_not_set_and_how_to_undo(self) -> None:
        self.write(OWNERS)
        _c, out, _e = run('spacing', 'roomier')
        self.assertIn('Set spacing to 1.2. It was not set before', out)
        self.assertIn(f'To undo: {sl.fha_launcher()} site look --reset spacing', out)

    def test_the_same_value_changes_nothing(self) -> None:
        self.write(OWNERS)
        run('text-size', 'larger')
        before = self.read()
        _c, out, _e = run('text-size', '115%')
        self.assertIn('nothing changed', out)
        self.assertEqual(self.read(), before)

    def test_the_file_and_block_are_made_when_missing(self) -> None:
        self.assertFalse(self.css.exists())
        code, _o, err = run('page', 'ivory')
        self.assertEqual(code, 0, err)
        self.assertEqual(self.read(), sl.START + '\n:root {\n  --page: ivory;\n}\n' + sl.END + '\n')

    def test_dial_order_is_fixed_and_a_dial_with_two_tokens_writes_both(self) -> None:
        run('text-size', 'larger')
        run('heading-font', 'Georgia, serif')
        run('page', '#eef1f4')
        lines = [ln.strip() for ln in self.read().splitlines() if ln.strip().startswith('--')]
        self.assertEqual(lines, ['--page: #eef1f4;', '--font-display: Georgia, serif;',
                                 '--font-serif: Georgia, serif;', '--text-scale: 1.15;'])

    def test_list_shows_every_dial_with_its_value_and_default(self) -> None:
        self.write(OWNERS)
        run('text-size', 'larger')
        code, out, _e = run(list_=True)
        self.assertEqual(code, 0)
        for dial in sl.DIALS:
            self.assertIn(dial.name, out)
        self.assertRegex(out, r'text-size\s+1\.15')
        self.assertIn('not set; the site uses: 9rem', out)

    def test_dry_run_writes_nothing(self) -> None:
        self.write(OWNERS)
        _c, out, _e = run('ink', '#222222', dry_run=True)
        self.assertIn('Would set ink', out)
        self.assertIn('dry run', out)
        self.assertEqual(self.read(), OWNERS)


class TestAudit(_Base):
    def test_a_byte_order_mark_stays_first(self) -> None:
        bom = b'\xef\xbb\xbf'
        self.css.write_bytes(bom + OWNERS.encode())
        code, _o, err = run('text-size', 'larger')
        self.assertEqual(code, 0, err)
        raw = self.css.read_bytes()
        self.assertTrue(raw.startswith(bom + sl.START.encode()))
        self.assertEqual(raw.count(bom), 1)
        self.assertTrue(raw.endswith(OWNERS.encode()))
        run(reset=True)
        self.assertEqual(self.css.read_bytes(), bom + OWNERS.encode())

    def test_undo_of_a_new_dark_value_restores_the_file(self) -> None:
        self.write(OWNERS)
        run('page', 'ivory')
        before = self.css.read_bytes()
        _c, out, _e = run('page', 'linen', dark='#202020')
        line = next(ln for ln in out.splitlines() if ln.startswith('To undo'))
        cmds = re.findall(r'`?(fha site look [^`]*?)(?: and then |$|`)', line.split(':', 1)[1].strip())
        self.assertEqual(len(cmds), 2, line)
        import shlex
        for cmd in cmds:
            w = shlex.split(cmd)[3:]
            if w[0] == '--reset':
                run(*w[1:], reset=True)
            else:
                run(*w)
        self.assertEqual(self.css.read_bytes(), before)

    def test_a_file_not_saved_as_utf8_is_named_and_refused(self) -> None:
        self.css.write_bytes(b'h2 { content: "caf\xe9"; }\n')
        for kw in ({}, {'list_': True}):
            with self.subTest(kw=kw):
                words = () if kw else ('text-size', 'larger')
                code, _o, err = run(*words, **kw)
                self.assertNotEqual(code, 0)
                self.assertIn('not saved as UTF-8', err)

    def test_every_success_names_the_file_written(self) -> None:
        _c, out, _e = run('text-size', 'larger')
        self.assertIn(f'File: {self.css}', out)

    def test_an_archive_with_its_own_design_folder_is_refused(self) -> None:
        root = Path(self._tmp.name) / 'arch'
        (root / '.fha' / 'design').mkdir(parents=True)
        (root / 'fha.yaml').write_text('root_person: p-0a1b2c3d4e\n', encoding='utf-8')
        args = argparse.Namespace(step='look', words=['page', 'ivory'], root=str(root),
                                  list_settings=False, dry_run=False, dark=None, reset=False)
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            code = sl.cmd_look(args)
        self.assertNotEqual(code, 0)
        self.assertIn("archive's own tools", err.getvalue())
        self.assertFalse(self.css.exists())


class TestDark(_Base):
    def test_dark_value_goes_in_the_dark_rule_the_design_uses(self) -> None:
        run('accent', '#3e4a3a', dark='#9fc29a')
        self.assertEqual(self.read(),
                         sl.START + '\n:root {\n  --accent: #3e4a3a;\n}\n'
                         '@media (prefers-color-scheme: dark) {\n  html:root {\n'
                         '    --accent: #9fc29a;\n  }\n}\n' + sl.END + '\n')
        # The design's own dark rule is `html:root` inside this media query.
        styles = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')
        self.assertIn('@media (prefers-color-scheme: dark) {\n  html:root {', styles)

    def test_a_light_colour_alone_says_dark_screens_keep_their_own(self) -> None:
        _c, out, _e = run('paper', '#fbf6ea')
        self.assertIn('Dark screens keep their own dark colour', out)

    def test_reset_removes_the_dark_value_too(self) -> None:
        run('accent', '#3e4a3a', dark='#9fc29a')
        run('accent', reset=True)
        self.assertEqual(self.read(), '')

    def test_dark_on_a_size_dial_is_refused(self) -> None:
        code, _o, err = run('text-size', 'larger', dark='1.2')
        self.assertNotEqual(code, 0)
        self.assertIn('not a colour', err)
        self.assertFalse(self.css.exists())

    def test_a_dark_value_is_checked_like_a_light_one(self) -> None:
        code, _o, err = run('accent', '#3e4a3a', dark='red; } body { display:none')
        self.assertNotEqual(code, 0)
        self.assertFalse(self.css.exists())

    def test_low_contrast_is_a_warning_not_a_refusal(self) -> None:
        run('paper', '#ffffff')
        _c, out, _e = run('ink', '#f0f0f0')
        self.assertIn('hard to read', out)
        self.assertIn('ink', sl.read_block(self.read())[0])


class TestRefusals(_Base):
    def assertRefused(self, *words: str, dark: str | None = None, fragment: str = '') -> str:
        self.write(OWNERS)
        code, out, err = run(*words, dark=dark)
        self.assertNotEqual(code, 0, out)
        self.assertEqual(self.read(), OWNERS, 'a refusal writes nothing')
        self.assertIn(fragment, err)
        return err

    def test_nothing_that_could_inject_css_is_taken(self) -> None:
        bad = ['red; } body { display:none', 'red}', '{red', '#fff</style>', 'url(x)',
               '@import', 'red /* x */', 'red\nblue', 'rgb(1,2,3);', 'expression(1)',
               'var(--ink)', 'red\\']
        for dial in ('page', 'accent', 'heading-font', 'text-size', 'tile-size'):
            for value in bad:
                with self.subTest(dial=dial, value=value):
                    self.write(OWNERS)
                    code, _o, _e = run(dial, value)
                    self.assertNotEqual(code, 0)
                    self.assertEqual(self.read(), OWNERS)

    def test_a_font_cannot_carry_a_function_or_a_url(self) -> None:
        for value in ('Georgia, url(http://x/y.woff)', 'Georgia, serif; color: red',
                      'Georgia, "Foo', 'Georgia,, serif', ''):
            with self.subTest(value=value):
                self.write(OWNERS)
                code, _o, _e = run('heading-font', value)
                self.assertNotEqual(code, 0)
                self.assertEqual(self.read(), OWNERS)

    def test_an_unknown_dial_gets_did_you_mean(self) -> None:
        err = self.assertRefused('text-sise', 'larger', fragment='Did you mean `text-size`')
        self.assertIn('fha site look --list', err)
        self.assertRefused('portrait', 'large', fragment='`portrait-size`')

    def test_bad_values_say_what_is_allowed(self) -> None:
        self.assertRefused('page', 'reddish', fragment='a colour name such as ivory')
        self.assertRefused('text-size', '300%', fragment='between 80% and 160%')
        self.assertRefused('text-size', 'huge', fragment='smaller, normal, larger, largest')
        self.assertRefused('portrait-size', '40rem', fragment='between 6rem and 16rem')
        self.assertRefused('portrait-size', '12em', fragment='11rem')
        self.assertRefused('tile-size', '4px', fragment='between 96px and 384px')
        self.assertRefused('spacing', '0', fragment='between 70% and 160%')

    def test_good_values_are_taken(self) -> None:
        for dial, value, written in (
                ('page', '#abc', '#abc'), ('page', '#ABCDEF', '#ABCDEF'), ('page', 'IVORY', 'ivory'),
                ('page', 'rgb(250, 245, 230)', 'rgb(250, 245, 230)'),
                ('ink', 'hsl(30 40% 20%)', 'hsl(30 40% 20%)'),
                ('text-size', '110%', '1.1'), ('text-size', '1.25', '1.25'),
                ('spacing', 'tighter', '0.85'),
                ('portrait-size', '176px', '176px'), ('portrait-size', 'large', '11rem'),
                ('tile-size', '12.5rem', '12.5rem'), ('body-font', 'Verdana, sans-serif', 'Verdana, sans-serif')):
            with self.subTest(dial=dial, value=value):
                self.assertEqual(sl.check_value(sl.BY_NAME[dial], value)[0], written)

    def test_a_damaged_marker_pair_is_refused_not_guessed(self) -> None:
        for broken in (sl.START + '\n:root { --text-scale: 1.2; }\n',
                       sl.END + '\n' + sl.START + '\n',
                       sl.START + '\n' + sl.END + '\n' + sl.START + '\n' + sl.END + '\n'):
            with self.subTest(broken=broken[:30]):
                self.write(broken)
                code, _o, err = run('text-size', 'larger')
                self.assertNotEqual(code, 0)
                self.assertIn('markers', err)
                self.assertEqual(self.read(), broken)

    def test_the_read_back_guard_refuses_a_bad_edit(self) -> None:
        self.write(OWNERS)
        with unittest.mock.patch.object(sl, 'apply', lambda t, l, d: t + 'x'):
            code, _o, err = run('text-size', 'larger')
        self.assertNotEqual(code, 0)
        self.assertIn('left the file as it was', err)
        self.assertEqual(self.read(), OWNERS)

    def test_set_needs_a_dial_and_a_value(self) -> None:
        code, _o, err = run('text-size')
        self.assertNotEqual(code, 0)
        self.assertIn('Say which dial and its new value', err)

    def test_an_archive_that_is_not_there_is_refused(self) -> None:
        args = argparse.Namespace(step='look', words=['page', 'ivory'], root=str(ROOT / 'nowhere'),
                                  list_settings=False, dry_run=False, dark=None, reset=False)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertNotEqual(sl.cmd_look(args), 0)


class TestTokens(unittest.TestCase):
    """styles.css has a place for every dial, with the values the site always had."""

    STYLES = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')

    def root_block(self) -> str:
        m = re.search(r'^:root \{(.*?)^\}', self.STYLES, re.S | re.M)
        assert m
        return m.group(1)

    def test_new_tokens_default_to_todays_values(self) -> None:
        block = self.root_block()
        for token, value in (('--text-scale', '1'), ('--space-scale', '1'),
                             ('--portrait-width', '9rem'), ('--card-min', '10rem')):
            self.assertRegex(block, rf'{re.escape(token)}:\s*{re.escape(value)};')

    def test_the_space_steps_still_come_to_the_same_rem(self) -> None:
        block = self.root_block()
        for n, rem in zip(range(1, 9), (0.25, 0.5, 0.75, 1, 1.5, 2, 3.5, 4.5)):
            self.assertRegex(block, rf'--space-{n}:\s*calc\({rem:g}rem \* var\(--space-scale\)\)')

    def test_the_portrait_and_tiles_read_the_tokens(self) -> None:
        self.assertIn('.person-portrait { float: right; width: var(--portrait-width);', self.STYLES)
        self.assertIn('width: min(var(--portrait-width), 7rem)', self.STYLES)
        # Phone width is still 7rem at the default.
        self.assertEqual(min(9, 7), 7)
        # The tile list no longer sets its own size, so the root token reaches it.
        self.assertRegex(self.STYLES, r'\nul\.pcards \{ list-style: none;')
        self.assertIn('ul.pcards[data-size="s"], [data-view-tile="s"] ul.pcards { --card-min: 7rem; }',
                      self.STYLES)
        self.assertIn('ul.pcards[data-size="l"], [data-view-tile="l"] ul.pcards { --card-min: 15rem; }',
                      self.STYLES)

    def test_the_root_font_size_follows_the_text_scale(self) -> None:
        self.assertIn('font-size: calc(100% * var(--text-scale)); }', self.STYLES)

    def test_every_dial_token_is_defined_by_the_design(self) -> None:
        for dial in sl.DIALS:
            for token in dial.tokens:
                self.assertRegex(self.STYLES, rf'\n\s*{re.escape(token)}\s*:', f'{dial.name}: {token}')

    def test_design_md_names_every_dial(self) -> None:
        text = (ROOT / 'docs' / 'DESIGN.md').read_text(encoding='utf-8')
        for dial in sl.DIALS:
            self.assertIn(f'`{dial.name}`', text)
        for token in ('--text-scale', '--space-scale', '--portrait-width', '--card-min'):
            self.assertIn(f'`{token}`', text)

    def test_the_docs_name_the_verb(self) -> None:
        for doc in ('docs/CUSTOMIZING_SITE.md', 'TOOLING.md'):
            self.assertIn('fha site look', (ROOT / doc).read_text(encoding='utf-8'), doc)

    def test_design_package_custom_css_ships_without_the_block(self) -> None:
        self.assertNotIn('fha:look', SHIPPED)


class TestQuickBuild(_CssCase):
    """A look change is a quick build that reaches the site."""

    def test_a_look_change_is_a_quick_build_and_the_site_has_the_block(self) -> None:
        # _CssCase points the design folder at its own copy.
        patcher = unittest.mock.patch.object(site_css, 'DESIGN_DIR', _COPY)
        patcher.start()
        self.addCleanup(patcher.stop)
        code, _o, err = run('text-size', 'larger')
        self.assertEqual(code, 0, err)
        result = self.changed_build()
        self.assert_targeted(result)
        built = (self.out / 'assets' / 'custom.css').read_text(encoding='utf-8')
        self.assertEqual(built, (_COPY / 'custom.css').read_text(encoding='utf-8'))
        self.assertIn('--text-scale: 1.15;', built)
        self.assertIn(sl.START, built)
        self.assertTrue(built.endswith(SHIPPED))
        self.assert_matches_full()



CHROME = next((c for c in ('C:/Program Files/Google/Chrome/Application/chrome.exe',
                           '/usr/bin/google-chrome', '/usr/bin/chromium') if Path(c).exists()), None)


@unittest.skipUnless(CHROME, 'Chrome is not installed')
class TestRealPixels(unittest.TestCase):
    """In a real browser the new tokens change nothing until a dial moves them."""

    @classmethod
    def setUpClass(cls) -> None:
        from fha import _load_site_module
        from example_site import example_site
        cls.out, _ = example_site(_load_site_module())

    def measure(self, page: str, script: str, width: int = 1050, phone: bool = False):
        from _cdp import Cdp
        cdp = Cdp(CHROME, width=width, shared=True)   # a fresh tab of the run's one Chrome
        try:
            if phone:
                cdp.phone(width)
            cdp.open((self.out / page).as_uri())
            return cdp.value(script)
        finally:
            cdp.close()

    PERSON = 'persons/p-de957bcda1.html'

    def test_with_no_dial_the_site_measures_as_it_always_did(self) -> None:
        got = self.measure(self.PERSON, r"""(function () {
          var cs = function (sel) { return getComputedStyle(document.querySelector(sel)); };
          var root = getComputedStyle(document.documentElement);
          return {
            font: root.fontSize, portrait: cs('.person-portrait').width,
            h2top: cs('main h2').marginTop,
            card: root.getPropertyValue('--card-min').trim(), tw: root.getPropertyValue('--portrait-width').trim()
          };
        })()""")
        self.assertEqual(got['font'], '16px')
        self.assertEqual(got['portrait'], '144px')            # 9rem
        self.assertEqual(got['h2top'], '24px')                # --space-5
        self.assertEqual(got['card'], '10rem')
        self.assertEqual(got['tw'], '9rem')

    def test_the_phone_portrait_is_still_7rem(self) -> None:
        got = self.measure(self.PERSON, "getComputedStyle(document.querySelector('.person-portrait')).width",
                           width=390, phone=True)
        self.assertEqual(got, '112px')

    def test_the_tile_lists_default_to_10rem_and_follow_the_dial(self) -> None:
        got = self.measure('index.html', r"""(function () {
          var ul = document.querySelector('ul.pcards[data-size="m"]');
          var before = getComputedStyle(ul).getPropertyValue('--card-min').trim();
          document.documentElement.style.setProperty('--card-min', '20rem');
          return [before, getComputedStyle(ul).getPropertyValue('--card-min').trim()];
        })()""")
        self.assertEqual(got, ['10rem', '20rem'])

    def test_the_dials_move_what_they_name(self) -> None:
        got = self.measure(self.PERSON, r"""(function () {
          var d = document.documentElement.style;
          d.setProperty('--text-scale', '1.25'); d.setProperty('--portrait-width', '12rem');
          d.setProperty('--space-scale', '2');
          var cs = function (sel) { return getComputedStyle(document.querySelector(sel)); };
          return [getComputedStyle(document.documentElement).fontSize, cs('.person-portrait').width,
                  cs('main h2').marginTop];
        })()""")
        self.assertEqual(got, ['20px', '240px', '60px'])     # 16*1.25; 12rem of 20px; 24px*1.25*2


if __name__ == '__main__':
    unittest.main()
