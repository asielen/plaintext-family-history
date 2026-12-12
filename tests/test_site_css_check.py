"""An owner's own style rule that names nothing the site writes is reported
(`site_css_check`, lint W208, and the lines `fha update-tools` prints).

What the owner gains: after an update renames a part of a page, a rule he
wrote against the old name does not go quiet without a word. Each unmatched
rule is named with its line and what the part is called now; the dials block,
element-only rules and names the site still writes are left alone.
"""
from __future__ import annotations

import contextlib
import io
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import index as index_mod  # noqa: E402
import lint  # noqa: E402
import scaffold  # noqa: E402
import site_css_check as chk  # noqa: E402
from _lib import load_fha_yaml  # noqa: E402

PUBLISHED = chk.Published(ROOT / 'tools', ROOT / 'design')


def found(css: str) -> list[tuple[int, str]]:
    return [(f.line, f.message) for f in chk.check_text(css, PUBLISHED, Path('custom.css'))]


class SelectorTests(unittest.TestCase):

    def test_a_renamed_section_is_named_with_what_it_is_called_now(self) -> None:
        got = found('p { color: red }\n\n.section-lifemap { display: none }\n')
        self.assertEqual(len(got), 1, got)
        self.assertEqual(got[0][0], 3)
        self.assertIn('`.section-lifemap` matches nothing on the site any more', got[0][1])
        self.assertIn('The section is now called `section-life-map`.', got[0][1])

    def test_an_id_and_a_page_class_get_the_same_help(self) -> None:
        got = found('#lifemap, .page-persons h2 { a: b }')
        self.assertEqual(len(got), 2, got)
        self.assertIn('`#life-map`', got[0][1] + got[1][1])
        self.assertIn('`.page-person`', got[0][1] + got[1][1])

    def test_names_the_site_writes_are_quiet(self) -> None:
        css = ('.page-person .section-life-map { display: none }\n'
               '#p-de957bcda1 .section-friends { display: none }\n'
               '.person-portrait { width: 8rem }\n'
               '.section-heading, h2, a:hover, ul > li::before { x: y }\n'
               '#life-map, #grave-place-3 { x: y }\n')
        self.assertEqual(found(css), [])

    def test_an_old_class_still_matches_but_is_said_to_be_going(self) -> None:
        got = found('.person-facts-main { border: 0 }')
        self.assertEqual(len(got), 1, got)
        self.assertIn('still matches', got[0][1])
        self.assertIn('will stop matching after the next release', got[0][1])
        self.assertIn('`.section-key-facts`', got[0][1])

    def test_the_old_class_goes_quiet_when_the_registry_stops_naming_a_release(self) -> None:
        import site_sections
        old = site_sections.LEGACY_DROPPED_IN
        site_sections.LEGACY_DROPPED_IN = ''
        try:
            self.assertEqual(found('.person-facts-main { border: 0 }'), [])
        finally:
            site_sections.LEGACY_DROPPED_IN = old

    def test_rules_inside_media_and_supports_are_read_with_their_own_line(self) -> None:
        css = ('@media (max-width: 600px) {\n'
               '  .section-lifemap { display: none }\n'
               '}\n'
               '@supports (display: grid) { @media print { .nothere { x: y } } }\n')
        got = found(css)
        self.assertEqual([line for line, _ in got], [2, 4], got)

    def test_keyframes_font_face_comments_strings_and_pseudo_arguments_are_skipped(self) -> None:
        css = ('@keyframes spin { from { transform: none } to { transform: none } }\n'
               '@font-face { font-family: "X"; src: url(x.woff2) }\n'
               '/* .commented-out { x: y } */\n'
               'a::after { content: ".not-a-class" }\n'
               'li:not(.never) , li:is(.alsonever) { x: y }\n'
               'a[href*=".zip"] { x: y }\n')
        self.assertEqual(found(css), [])

    def test_the_dials_block_is_never_read(self) -> None:
        css = ('/* fha:look - written by fha site look; edit the rest of this file freely */\n'
               ':root { --accent: #336699; }\n.nonsense { x: y }\n'
               '/* /fha:look */\n'
               '.section-lifemap { x: y }\n')
        got = found(css)
        self.assertEqual([line for line, _ in got], [5], got)

    def test_classes_the_tools_also_write_for_their_own_sake_are_not_called_old(self) -> None:
        # `prose`, `index-page` and `chart-fallback` are passed to section_open as a
        # section's old class but are written elsewhere too: the rules work.
        css = '.prose { line-height: 1.6 }\n.index-page { x: y }\n.chart-fallback { x: y }\n'
        self.assertEqual(found(css), [])
        # `.swarm`, `.person-map`, `.family-tree` and `.wn-month` are read by the pages' own scripts.
        self.assertEqual(found('.swarm, .person-map, .family-tree, .wn-month { x: y }'), [])

    def test_a_class_only_the_stylesheet_mentions_is_still_called_old(self) -> None:
        got = found('.person-facts-main { x: y }')
        self.assertIn('will stop matching after the next release', got[0][1])

    def test_the_line_is_the_one_the_bad_name_is_on(self) -> None:
        got = found('.page,\n.section-life-mapp {\n  x: y }\n')
        self.assertEqual([line for line, _ in got], [2], got)

    def test_a_typo_does_not_say_it_stopped_matching(self) -> None:
        got = found('.section-life-mapp { x: y }')[0][1]
        self.assertNotIn('any more', got)
        self.assertIn('Did you mean `.section-life-map`?', got)
        self.assertIn('any more', found('.section-lifemap { x: y }')[0][1])

    def test_a_name_found_nowhere_gets_a_plain_pointer_to_the_list(self) -> None:
        got = found('.zzzqqq { x: y }')
        self.assertIn('Check the spelling', got[0][1])
        self.assertIn('docs/CUSTOMIZING_SITE.md', got[0][1])

    def test_a_name_is_said_once_per_rule(self) -> None:
        self.assertEqual(len(found('.zzzqqq .zzzqqq, .zzzqqq:hover { x: y }')), 1)


class EverythingTheSiteWritesTests(unittest.TestCase):
    """No class or id in any page of the example site is called a name that
    matches nothing: a rule against any of them must never be warned about."""

    def test_no_class_or_id_in_the_built_example_site_is_flagged(self) -> None:
        import re
        from fha import _load_site_module
        from example_site import example_site
        out, _res = example_site(_load_site_module())
        classes: dict[str, str] = {}
        ids: dict[str, str] = {}
        for page in sorted(out.rglob('*.html')):
            text = page.read_text(encoding='utf-8', errors='replace')
            for m in re.finditer(r'class="([^"{}]*)"', text):
                for cls in m.group(1).split():
                    classes.setdefault(cls, page.name)
            for m in re.finditer(r'id="([^"{}]*)"', text):
                ids.setdefault(m.group(1), page.name)
        self.assertGreater(len(classes), 100)
        flagged = [f'.{c} ({p}): {PUBLISHED.message_for_class(c)}' for c, p in classes.items()
                   if PUBLISHED.message_for_class(c) and 'old name' not in PUBLISHED.message_for_class(c)]
        flagged += [f'#{i} ({p}): {PUBLISHED.message_for_id(i)}' for i, p in ids.items()
                    if PUBLISHED.message_for_id(i)]
        self.maxDiff = None
        self.assertEqual(flagged, [])

    def test_every_page_type_class_is_known_and_none_is_corrected_to_another(self) -> None:
        for cls in ('page-people', 'page-places', 'page-sources', 'page-events', 'page-born',
                    'page-by-time', 'page-person', 'page-place'):
            self.assertIsNone(PUBLISHED.message_for_class(cls), cls)
        self.assertIsNone(PUBLISHED.message_for_id('fact-birth'))
        self.assertIsNone(PUBLISHED.message_for_id('fn-3'))
        self.assertIsNone(PUBLISHED.message_for_id('letter-a'))


class FilesTests(unittest.TestCase):

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / '.fha' / 'design' / 'css').mkdir(parents=True)

    def test_custom_css_then_the_extra_files_are_read_in_link_order(self) -> None:
        d = self.root / '.fha' / 'design'
        (d / 'custom.css').write_text('.zzzone { x: y }\n', encoding='utf-8')
        (d / 'css' / '2-print.css').write_text('.zzztwo { x: y }\n', encoding='utf-8')
        (d / 'css' / '1-colours.css').write_text('.zzzthree { x: y }\n', encoding='utf-8')
        (d / 'css' / 'notes.txt').write_text('.zzzfour { x: y }\n', encoding='utf-8')
        got = chk.check_archive(self.root)
        self.assertEqual([f.path.name for f in got], ['custom.css', '1-colours.css', '2-print.css'])
        self.assertTrue(got[0].plain().startswith('custom.css line 1: `.zzzone` matches nothing'))

    def test_the_stock_custom_css_never_builds_the_word_sets(self) -> None:
        from unittest import mock
        d = self.root / '.fha' / 'design'
        shutil.copy(ROOT / 'design' / 'custom.css', d / 'custom.css')
        (d / 'custom.css').write_text(
            (d / 'custom.css').read_text(encoding='utf-8')
            + '\n/* fha:look - written by fha site look; edit the rest of this file freely */\n'
              ':root { --text-scale: 1.1; }\n.in-the-dials {}\n/* /fha:look */\n', encoding='utf-8')
        with mock.patch.object(chk, 'published_words', side_effect=AssertionError('read the tools')), \
                mock.patch.object(chk, '_legacy_map', side_effect=AssertionError('read the tools')):
            self.assertEqual(chk.check_archive(self.root), [])

    def test_the_markup_words_are_read_only_when_an_old_class_turns_up(self) -> None:
        from unittest import mock
        real = chk.published_words
        calls: list[bool] = []

        def counting(tools, design, markup_only=False):
            calls.append(markup_only)
            return real(tools, design, markup_only)
        with mock.patch.object(chk, 'published_words', counting):
            pub = chk.Published(ROOT / 'tools', ROOT / 'design')
            pub.message_for_class('zzzqqq')
            self.assertEqual(calls, [False])
            pub.message_for_class('person-facts-main')
            self.assertEqual(calls, [False, True])

    def test_no_style_files_is_quiet(self) -> None:
        self.assertEqual(chk.check_archive(self.root), [])


class LintAndUpdateTests(unittest.TestCase):

    def test_lint_reports_it_as_w208_and_a_clean_archive_has_none(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name) / 'archive'
        shutil.copytree(ROOT / 'example-archive', root, ignore=shutil.ignore_patterns('generated', '.cache'))
        with contextlib.redirect_stdout(io.StringIO()):
            index_mod.build_index(root, {})

        def w208() -> list[str]:
            findings, _r = lint._run_lint_core(root, load_fha_yaml(root))
            return [f.message for f in findings if f.code == 'W208']
        self.assertEqual(w208(), [])
        design = root / '.fha' / 'design'
        design.mkdir(parents=True)
        (design / 'custom.css').write_text('\n.section-lifemap { display: none }\n', encoding='utf-8')
        got = w208()
        self.assertEqual(len(got), 1, got)
        self.assertIn('custom.css line 2: `.section-lifemap` matches nothing on the site any more.', got[0])

    def test_update_tools_prints_the_lines_from_the_tools_it_just_installed(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / '.fha' / 'tools' / 'templates').mkdir(parents=True)
        (root / '.fha' / 'design').mkdir()
        for name in ('site_css_check.py', 'site_sections.py'):
            shutil.copy(ROOT / 'tools' / name, root / '.fha' / 'tools' / name)
        (root / '.fha' / 'design' / 'custom.css').write_text('.section-lifemap { x: y }\n', encoding='utf-8')
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            scaffold._warn_unmatched_style_rules(root)
        text = out.getvalue()
        self.assertIn('1 line in your own style files needs a look', text)
        self.assertIn('custom.css line 1: `.section-lifemap`', text)
        self.assertIn('W208', text)

    def test_update_tools_says_nothing_when_all_rules_match(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / '.fha' / 'tools' / 'templates').mkdir(parents=True)
        (root / '.fha' / 'design').mkdir()
        for name in ('site_css_check.py', 'site_sections.py'):
            shutil.copy(ROOT / 'tools' / name, root / '.fha' / 'tools' / name)
        (root / '.fha' / 'design' / 'custom.css').write_text('.section-life-map { x: y }\n', encoding='utf-8')
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            scaffold._warn_unmatched_style_rules(root)
        self.assertEqual(out.getvalue(), '')


if __name__ == '__main__':
    unittest.main()
