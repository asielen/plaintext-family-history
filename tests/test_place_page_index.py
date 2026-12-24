"""
test_place_page_index.py: a place's page is read by the index and checked by
lint (SPEC §15, Part IV index builder and linter rows).

The owner writes up Fairview on its page: what the town was, a story, a
source cited in passing. `fha find --text` finds his words and names the
place; the lists the tools keep on the page never look like his citations or
his words; editing the page tells the tools the index is out of date, while
`fha views places` refreshing the lists does not. Lint checks his links on
the page as on any record, and says when two pages claim one place, when a
page's place has left the registry, when the title no longer matches the
place's name, and when the page's `aliases:` are out of step.

Temp copies throughout; the example archive itself is never written.
"""

import contextlib
import io
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import fha  # noqa: E402
import find  # noqa: E402
import index as index_mod  # noqa: E402
import lint  # noqa: E402
import places  # noqa: E402
import views  # noqa: E402
from index_equivalence import assert_matches_full_rebuild  # noqa: E402
from made_up_archive import files_opened  # noqa: E402
from _lib import (  # noqa: E402
    load_fha_yaml,
    newest_record_mtime,
    place_page_prose_lines,
    place_page_search_text,
    record_manifest_is_stale,
)

PLACE = 'l-7c1a9f4e22'
STEM = f'fairview_{PLACE}'
PAGE = f'places/{STEM}.md'
# How the index keys the page: the archive-relative path in the platform's form.
PAGE_ROW = str(Path(PAGE))


def _quiet(fn, *args, **kwargs):
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return fn(*args, **kwargs)


def _loud(fn, *args, **kwargs):
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        result = fn(*args, **kwargs)
    return result, out.getvalue()


def _set_mode(root: Path, mode: str) -> None:
    path = root / 'fha.yaml'
    text = re.sub(r'(?m)^links:.*\n', '', path.read_text(encoding='utf-8'))
    path.write_text(text + f'\nlinks: {mode}\n', encoding='utf-8')


def _index(root: Path) -> None:
    _quiet(index_mod.build_index, root, load_fha_yaml(root))


def _db(root: Path) -> sqlite3.Connection:
    return sqlite3.connect(str(root / '.cache' / 'index.sqlite'))


def _undated(text: str) -> str:
    # The refresh stamps today's date on each list's GENERATED-BEGIN line;
    # compare pages with that date masked so the test passes on any day.
    return re.sub(r'(<!-- GENERATED-BEGIN [^>]*? on )\d{4}-\d{2}-\d{2}', r'\1DATE', text)


def _fresh(root: Path) -> bool:
    return find._index_is_fresh(root)


def _push_mtime_ahead(path: Path) -> None:
    """An edit made after the index was built, whatever the clock's grain."""
    later = time.time() + 5
    os.utime(path, (later, later))


def _lint(root: Path) -> list:
    findings, _reg = lint._run_lint_core(root, load_fha_yaml(root))
    return findings


def _codes(findings, code: str) -> list:
    return [f for f in findings if f.code == code]


class _TmpCase(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='fha-583i-'))
        self.root = self.tmp / 'archive'
        shutil.copytree(ROOT / 'example-archive', self.root,
                        ignore=shutil.ignore_patterns('generated', '.cache'))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def page_text(self) -> str:
        return (self.root / PAGE).read_text(encoding='utf-8')

    def write_page(self, text: str) -> None:
        (self.root / PAGE).write_text(text, encoding='utf-8')


# ── What counts as the page's prose ──────────────────────────────────────────

class ProseTests(_TmpCase):

    def test_prose_lines_keep_line_numbers_and_drop_the_tools_lines(self):
        text = self.page_text()
        lines = place_page_prose_lines(text)
        self.assertEqual(len(lines), len(text.splitlines()))
        prose = '\n'.join(lines)
        self.assertIn('depot clock', prose)
        self.assertIn('# Fairview', prose)
        for gone in ('bookkeeper', 'GENERATED-BEGIN', 'yours to write', '(none yet)',
                     '1858 to 1861', '## Who was here', '## Through the years'):
            self.assertNotIn(gone, prose)
        # The description's citation stays on its own line.
        n = next(i for i, ln in enumerate(text.splitlines()) if 'depot' not in ln
                 and '[[s-4f5f215e60]]' in ln and 'Thomas Hartley kept' in ln)
        self.assertIn('[[s-4f5f215e60]]', lines[n])

    def test_a_list_with_no_end_line_is_dropped_up_to_the_next_section(self):
        text = self.page_text().replace('<!-- GENERATED-END people -->\n', '')
        prose = place_page_search_text(text)
        self.assertNotIn('Thomas Edward Hartley', prose)
        self.assertIn('depot clock', prose)

    def test_region_mask_odd_markers_written_by_hand(self):
        from _lib import generated_region_line_mask as mask
        # An unnamed marker closes on its END line, newline or not.
        lines = ['x\n', '<!-- GENERATED-BEGIN -->\n', 'g\n', '<!-- GENERATED-END -->\n',
                 'mine [[p-3]]\n']
        self.assertEqual(mask(lines), [False, True, True, True, False])
        # A region nested in another ends with the outer one.
        lines = ['<!-- GENERATED-BEGIN a -->\n', '<!-- GENERATED-BEGIN b -->\n', 'g\n',
                 '<!-- GENERATED-END b -->\n', '<!-- GENERATED-END a -->\n', 'mine\n']
        self.assertEqual(mask(lines), [True] * 5 + [False])
        # With its END line lost, a region stops at the next section.
        lines = ['<!-- GENERATED-BEGIN a -->\n', 'g\n', '## Notes\n', 'mine\n']
        self.assertEqual(mask(lines), [True, True, False, False])

    def test_search_text_leaves_out_the_frontmatter(self):
        self.assertNotIn('Fairview City', place_page_search_text(self.page_text()))


# ── The index reads the page ─────────────────────────────────────────────────

class IndexTests(_TmpCase):

    def test_the_pages_words_are_searchable_and_its_lists_are_not(self):
        _index(self.root)
        with _db(self.root) as conn:
            hits = [r[0] for r in conn.execute(
                "SELECT path FROM notes_fts WHERE notes_fts MATCH 'depot'")]
            self.assertEqual(hits, [PAGE_ROW])
            hits = [r[0] for r in conn.execute(
                "SELECT path FROM notes_fts WHERE notes_fts MATCH 'bookkeeper'")]
            self.assertNotIn(PAGE_ROW, hits)
            hits = [r[0] for r in conn.execute(
                "SELECT path FROM notes_fts WHERE notes_fts MATCH 'yours'")]
            self.assertNotIn(PAGE_ROW, hits)

    def test_only_the_prose_cites_sources(self):
        _index(self.root)
        lines = self.page_text().splitlines()
        with _db(self.root) as conn:
            rows = conn.execute('SELECT token, line FROM citations WHERE path = ?',
                                (PAGE_ROW,)).fetchall()
        self.assertEqual(sorted({t for t, _l in rows}),
                         ['s-4f5f215e60', 's-fb2345678c', 's-ha06hegpmx'])
        for token, line in rows:
            self.assertIn(token, lines[line - 1])
            self.assertIn('Thomas Hartley kept the books', lines[line - 1])

    def test_a_generated_note_is_still_not_read(self):
        _set_mode(self.root, 'obsidian')
        (self.root / PAGE).unlink()
        _index(self.root)
        _quiet(views.run_places, self.root)
        self.assertIn('<!-- GENERATED by fha views places', self.page_text())
        _index(self.root)
        with _db(self.root) as conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM citations WHERE path = ?',
                                          (PAGE_ROW,)).fetchone()[0], 0)
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM notes_fts WHERE path = ?',
                                          (PAGE_ROW,)).fetchone()[0], 0)

    def test_a_page_saved_in_the_wrong_encoding_is_named(self):
        # A Windows editor saved it as cp1252: the build says so and how to
        # fix it, rather than drop his page from search without a word.
        (self.root / PAGE).write_bytes(
            self.page_text().replace('depot clock', 'café clock').encode('cp1252'))
        result = _quiet(index_mod.build_index, self.root, load_fha_yaml(self.root))
        self.assertEqual(result.exit_code, 1)
        text = '\n'.join(m.text for m in result.messages).replace('\\', '/')
        self.assertIn(STEM, text)
        self.assertIn('UTF-8', text)

    def test_find_text_finds_the_page_and_names_the_place(self):
        _index(self.root)
        code, out = _loud(find._text_search, 'depot clock', self.root,
                          load_fha_yaml(self.root))
        self.assertEqual(code, 0)
        self.assertIn(PAGE_ROW, out)
        self.assertIn('page for Fairview', out)
        self.assertNotIn('index not fresh', out)
        # A word only in the tools' lists is not a hit on the page.
        _code, out = _loud(find._text_search, 'bookkeeper', self.root,
                           load_fha_yaml(self.root))
        self.assertNotIn(PAGE_ROW, out)

    def test_find_text_without_an_index_reads_the_prose_only(self):
        _code, out = _loud(find._text_search, 'depot clock', self.root,
                           load_fha_yaml(self.root))
        self.assertIn(PAGE_ROW, out)
        _code, out = _loud(find._text_search, 'bookkeeper', self.root,
                           load_fha_yaml(self.root))
        self.assertNotIn(PAGE_ROW, out)


# ── Freshness: his edit stales the index, the tools' refresh does not ───────

class FreshnessTests(_TmpCase):

    def test_editing_the_page_stales_the_index(self):
        _index(self.root)
        self.assertTrue(_fresh(self.root))
        self.write_page(self.page_text().replace('depot clock', 'station clock'))
        _push_mtime_ahead(self.root / PAGE)
        self.assertFalse(_fresh(self.root))

    def test_deleting_the_page_stales_the_index(self):
        _index(self.root)
        (self.root / PAGE).unlink()
        self.assertTrue(record_manifest_is_stale(self.root))

    def test_a_generated_note_never_stales_it(self):
        _set_mode(self.root, 'obsidian')
        (self.root / PAGE).unlink()
        _index(self.root)
        _quiet(views.run_places, self.root)
        self.assertTrue((self.root / PAGE).is_file())
        self.assertTrue(_fresh(self.root))

    def test_refreshing_the_lists_keeps_the_index_fresh(self):
        # A list gone out of date (as after a claim is accepted), then
        # `fha index`, then the refresh that brings the list back.
        text = self.page_text()
        stale = re.sub(r'(?m)^- June 1880 - occupation:.*\n', '', text)
        self.assertNotEqual(stale, text)
        self.write_page(stale)
        _index(self.root)
        self.assertTrue(_fresh(self.root))
        res = _quiet(views.run_places, self.root)
        self.assertEqual(res.exit_code, 0)
        self.assertEqual(_undated(self.page_text()), _undated(text))
        self.assertTrue(_fresh(self.root))
        self.assertLessEqual(newest_record_mtime(self.root),
                             (self.root / '.cache' / 'index.sqlite').stat().st_mtime)
        with _db(self.root) as conn:
            hits = [r[0] for r in conn.execute(
                "SELECT path FROM notes_fts WHERE notes_fts MATCH 'depot'")]
        self.assertEqual(hits, [PAGE_ROW])

    def test_views_refresh_keeps_the_index_fresh_too(self):
        text = self.page_text()
        self.write_page(re.sub(r'(?m)^- June 1880 - occupation:.*\n', '', text))
        _index(self.root)
        _quiet(views.run_refresh, self.root)
        self.assertEqual(_undated(self.page_text()), _undated(text))
        self.assertTrue(_fresh(self.root))

    def test_deleting_the_page_then_views_places_brings_the_note_back(self):
        # SPEC §15: deleting the page undoes it, and the next `fha views
        # places` writes the generated note again - no `fha index` between.
        _set_mode(self.root, 'obsidian')
        _index(self.root)
        (self.root / PAGE).unlink()
        res = _quiet(views.run_places, self.root)
        self.assertEqual(res.exit_code, 0)
        self.assertIn('<!-- GENERATED by fha views places', self.page_text())
        self.assertTrue(_fresh(self.root))
        with _db(self.root) as conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM notes_fts WHERE path = ?',
                                          (PAGE_ROW,)).fetchone()[0], 0)
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM citations WHERE path = ?',
                                          (PAGE_ROW,)).fetchone()[0], 0)

    def test_views_refresh_after_deleting_the_page(self):
        _index(self.root)
        (self.root / PAGE).unlink()
        res = _quiet(views.run_refresh, self.root)
        self.assertNotEqual(res.exit_code, 3)
        self.assertTrue(_fresh(self.root))

    def test_a_page_renamed_by_hand_goes_back_to_its_name_and_the_index_follows(self):
        _index(self.root)
        moved = f'places/fairview-depot_{PLACE}.md'
        (self.root / PAGE).rename(self.root / moved)
        res = _quiet(views.run_places, self.root)
        self.assertNotEqual(res.exit_code, 3)
        # The run moves it back to its place's name (SPEC §15).
        self.assertTrue((self.root / PAGE).is_file())
        self.assertTrue(_fresh(self.root))
        with _db(self.root) as conn:
            hits = [r[0] for r in conn.execute(
                "SELECT path FROM notes_fts WHERE notes_fts MATCH 'depot'")]
        self.assertEqual(hits, [PAGE_ROW])

    def test_a_page_moved_after_a_rename_leaves_the_index_fresh(self):
        # He renames Fairview in places.yaml and runs `fha index`; `fha views
        # places` moves the page to its new name and the index stays current.
        reg = self.root / 'places' / 'places.yaml'
        reg.write_text(reg.read_text(encoding='utf-8').replace(
            f'id: {PLACE}\n  name: Fairview\n', f'id: {PLACE}\n  name: Fair View\n'),
            encoding='utf-8')
        _index(self.root)
        res = _quiet(views.run_places, self.root)
        moved = f'places/fair-view_{PLACE}.md'
        self.assertTrue((self.root / moved).is_file())
        self.assertFalse((self.root / PAGE).exists())
        self.assertFalse(res.data.get('index_stale'), res.data)
        self.assertTrue(_fresh(self.root))
        with _db(self.root) as conn:
            hits = [r[0] for r in conn.execute(
                "SELECT path FROM notes_fts WHERE notes_fts MATCH 'depot'")]
        self.assertEqual(hits, [str(Path(moved))])

    def test_a_page_whose_name_changed_only_in_case_keeps_the_index_fresh(self):
        # He capitalised the file in Obsidian. On Windows the old name still
        # opens it, and the index must not keep both spellings.
        _index(self.root)
        shouty = self.root / 'places' / f'Fairview_{PLACE}.md'
        (self.root / PAGE).rename(shouty)
        res = _quiet(views.run_places, self.root)
        self.assertNotEqual(res.exit_code, 3)
        self.assertTrue(_fresh(self.root))
        with _db(self.root) as conn:
            hits = [r[0] for r in conn.execute(
                "SELECT path FROM notes_fts WHERE notes_fts MATCH 'depot'")]
        self.assertEqual(len(hits), 1, hits)

    def test_a_dry_run_after_a_page_edit_previews_like_the_real_run(self):
        _index(self.root)
        self.write_page(self.page_text().replace('depot clock', 'station clock'))
        _push_mtime_ahead(self.root / PAGE)
        db = self.root / '.cache' / 'index.sqlite'
        before = db.stat().st_mtime
        res = _quiet(views.run_places, self.root, dry_run=True)
        self.assertNotEqual(res.exit_code, 3)
        self.assertEqual(db.stat().st_mtime, before)
        res = _quiet(places.run_place_page, self.root, PLACE, dry_run=True)
        self.assertNotEqual(res.exit_code, 3)
        self.assertEqual(db.stat().st_mtime, before)

    def test_a_claim_he_cites_on_the_page_opens_its_source(self):
        # As after `fha index`: the cited claim is an alias of its source.
        _index(self.root)
        with _db(self.root) as conn:
            had = conn.execute("SELECT COUNT(*) FROM aliases WHERE alias = 'c-9r4t7y2b6h'"
                               ).fetchone()[0]
        self.write_page(self.page_text().replace(
            'set their own by it.', 'set their own by it [[c-9r4t7y2b6h]].'))
        _push_mtime_ahead(self.root / PAGE)
        _quiet(views.run_places, self.root)
        with _db(self.root) as conn:
            caught = sorted(conn.execute('SELECT alias, canonical_id, kind FROM aliases'))
        _index(self.root)
        with _db(self.root) as conn:
            full = sorted(conn.execute('SELECT alias, canonical_id, kind FROM aliases'))
        self.assertEqual(had, 0)
        self.assertEqual(caught, full)

    def test_another_records_edit_still_needs_fha_index(self):
        # Only the pages are caught up: an edited person record still stales
        # the index, so `fha views places` still refuses.
        _set_mode(self.root, 'obsidian')
        _index(self.root)
        (self.root / PAGE).unlink()
        # His own profile, not a generated view (those never stale the index).
        person = next((self.root / 'people').rglob('hartley__thomas_edward_p-de957bcda1.md'))
        person.write_text(person.read_text(encoding='utf-8') + '\nMore.\n', encoding='utf-8')
        _push_mtime_ahead(person)
        res = _quiet(views.run_places, self.root)
        self.assertEqual(res.exit_code, 3)
        self.assertFalse((self.root / PAGE).exists())

    def test_a_page_the_index_could_not_take_in_says_so(self):
        text = self.page_text()
        self.write_page(re.sub(r'(?m)^- June 1880 - occupation:.*\n', '', text))
        _index(self.root)
        real = views.resync_place_page_rows
        views.resync_place_page_rows = lambda *_a, **_k: 'index_error'
        try:
            res = _quiet(views.run_places, self.root)
        finally:
            views.resync_place_page_rows = real
        self.assertEqual(res.exit_code, 1)
        self.assertTrue(res.data.get('index_stale'))

    def test_a_new_page_keeps_the_index_fresh(self):
        (self.root / PAGE).unlink()
        _index(self.root)
        res = _quiet(places.run_place_page, self.root, PLACE)
        self.assertEqual(res.exit_code, 0)
        self.assertTrue(_fresh(self.root))
        with _db(self.root) as conn:
            content = conn.execute('SELECT content FROM notes_fts WHERE path = ?',
                                   (PAGE_ROW,)).fetchone()[0]
        self.assertIn('# Fairview', content)
        self.assertNotIn('none yet', content)


# ── Lint ─────────────────────────────────────────────────────────────────────

class OpenedTests(_TmpCase):
    """A saved fact opens the place notes it needs. An archive can have
    thousands of them, and to open them all costs him most of a minute."""

    def places_opened(self, *argv: str) -> set[str]:
        with files_opened(self.root) as opened:
            code = _quiet(fha.main, [*argv, '--root', str(self.root)])
        self.assertEqual(code, 0)
        return {name for name in opened if name.startswith('places/') and name.endswith('.md')}

    def setUp(self):
        super().setUp()
        note = '<!-- GENERATED by fha views places on 2026-01-01 -->\n# Mill {n}\n'
        for n in range(8):
            path = self.root / f'places/mill-{n}_l-000000000{n}.md'
            path.write_text(note.format(n=n), encoding='utf-8')
            os.utime(path, (1_600_000_000, 1_600_000_000))   # long settled
        _index(self.root)
        # The first quick update reads each note once and keeps what it is.
        _quiet(fha.main, ['index', '--changed', '--root', str(self.root)])

    def test_a_fact_opens_no_place_note(self):
        self.assertEqual(self.places_opened('claim', 'c-r6r1xk7aym', '--status', 'accepted'), set())
        assert_matches_full_rebuild(self, self.root)

    def test_a_page_he_changed_is_the_only_one_opened(self):
        self.write_page(self.page_text().replace('depot clock', 'station clock [[c-9r4t7y2b6h]]'))
        self.assertEqual(self.places_opened('index', '--changed'), {PAGE})
        with _db(self.root) as conn:
            hits = [r[0] for r in conn.execute(
                "SELECT path FROM notes_fts WHERE notes_fts MATCH 'station'")]
        self.assertEqual(hits, [PAGE_ROW])
        assert_matches_full_rebuild(self, self.root)


class LintTests(_TmpCase):

    def test_the_example_page_is_clean(self):
        findings = _lint(self.root)
        for code in ('W186', 'W187', 'W188', 'W189'):
            self.assertEqual(_codes(findings, code), [], code)
        self.assertFalse([f for f in findings if f.path.endswith(STEM + '.md')])

    def test_a_broken_link_in_the_prose_is_reported(self):
        self.write_page(self.page_text().replace(
            'set their own by it.', 'set their own by it [[s-0000000000]].'))
        e004 = [f for f in _codes(_lint(self.root), 'E004') if f.path.endswith(STEM + '.md')]
        self.assertEqual(len(e004), 1)
        self.assertIn('s-0000000000', e004[0].message)

    def test_a_link_in_a_list_is_not_his_to_fix(self):
        self.write_page(self.page_text().replace(
            '[[e-ghwvgcn0g7|Bradford and Hartley family reunion]]',
            '[[e-0000000000|Bradford and Hartley family reunion]]'))
        self.assertFalse([f for f in _codes(_lint(self.root), 'E004')
                          if f.path.endswith(STEM + '.md')])

    def test_obsidian_mode_names_id_links_in_the_prose(self):
        _set_mode(self.root, 'obsidian')
        w161 = [f for f in _codes(_lint(self.root), 'W161') if f.path.endswith(STEM + '.md')]
        self.assertEqual(len(w161), 1)
        self.assertIn('3 link(s)', w161[0].message)

    def test_normalize_links_tidies_his_prose_and_leaves_the_lists(self):
        # A name link the tools copied into the facts (from places.yaml's
        # notes) is theirs: a tidy-up there would be undone by the next
        # refresh. One he wrote in his description is tidied.
        import normalize_links
        self.write_page(self.page_text()
                        .replace('<!-- GENERATED-END facts -->',
                                 'Kept by [[Thomas Edward Hartley]].\n<!-- GENERATED-END facts -->')
                        .replace('set their own by it.',
                                 'set their own by it, [[Thomas Edward Hartley]] too.'))
        _index(self.root)
        _quiet(normalize_links.run_normalize_links, self.root, load_fha_yaml(self.root),
               write=True)
        text = self.page_text()
        self.assertIn('Kept by [[Thomas Edward Hartley]].', text)
        self.assertIn('[[p-de957bcda1|Thomas Edward Hartley]] too.', text)

    def test_a_lost_end_line_hides_only_its_own_section_from_normalize(self):
        import normalize_links
        self.write_page(self.page_text()
                        .replace('<!-- GENERATED-END facts -->\n', '')
                        .replace('set their own by it.',
                                 'set their own by it, [[Thomas Edward Hartley]] too.'))
        _index(self.root)
        _quiet(normalize_links.run_normalize_links, self.root, load_fha_yaml(self.root),
               write=True)
        self.assertIn('[[p-de957bcda1|Thomas Edward Hartley]] too.', self.page_text())

    def test_two_pages_for_one_place(self):
        shutil.copy(self.root / PAGE, self.root / 'places' / f'fairview-town_{PLACE}.md')
        w186 = _codes(_lint(self.root), 'W186')
        self.assertEqual(len(w186), 1)
        self.assertIn('fairview-town_l-7c1a9f4e22.md', w186[0].message)
        self.assertIn(PAGE, w186[0].message)

    def test_a_page_whose_place_is_gone(self):
        gone = 'l-0a0a0a0a0a'
        text = self.page_text().replace(f'  - {PLACE}\n', f'  - {gone}\n')
        (self.root / 'places' / f'old-mill_{gone}.md').write_text(text, encoding='utf-8')
        w187 = _codes(_lint(self.root), 'W187')
        self.assertEqual(len(w187), 1)
        self.assertIn(f'old-mill_{gone}.md', w187[0].path)
        self.assertIn('never removed', w187[0].message)

    def test_a_title_unlike_the_name(self):
        self.write_page(self.page_text().replace('\n# Fairview\n', '\n# Fairview, Kansas\n'))
        w188 = _codes(_lint(self.root), 'W188')
        self.assertEqual(len(w188), 1)
        self.assertIn('Fairview, Kansas', w188[0].message)
        # Case and spacing aside it is the same name.
        self.write_page(self.page_text().replace('\n# Fairview, Kansas\n', '\n#  fairview\n'))
        self.assertEqual(_codes(_lint(self.root), 'W188'), [])

    def test_a_tag_line_is_not_a_title(self):
        # No title, and an Obsidian tag in his notes: nothing to report.
        self.write_page(self.page_text().replace(
            '\n# Fairview\n', '\n#todo look for the depot deed\n'))
        self.assertEqual(_codes(_lint(self.root), 'W188'), [])
        # Nor a heading inside a code block.
        self.write_page(self.page_text().replace(
            '\n#todo look for the depot deed\n', '\n```\n# Elsewhere\n```\n'))
        self.assertEqual(_codes(_lint(self.root), 'W188'), [])

    def test_aliases_out_of_step_with_the_registry(self):
        self.write_page(self.page_text().replace('  - "Fairview City"\n', ''))
        w189 = _codes(_lint(self.root), 'W189')
        self.assertEqual(len(w189), 1)
        self.assertIn('fha views places', w189[0].message)
        # `fha views places` puts them back, and lint is quiet again.
        _index(self.root)
        _quiet(views.run_places, self.root)
        self.assertEqual(_codes(_lint(self.root), 'W189'), [])

    def test_a_file_at_the_pages_name_whose_aliases_lost_the_id(self):
        self.write_page(self.page_text().replace(f'  - {PLACE}\n', ''))
        w189 = _codes(_lint(self.root), 'W189')
        self.assertEqual(len(w189), 1)
        self.assertIn(f'begin with {PLACE}', w189[0].message)

    def test_a_page_in_the_wrong_encoding_gets_no_aliases_warning(self):
        # Lint could not read it, so it names the encoding (W128), not his
        # aliases, which are fine.
        (self.root / PAGE).write_bytes(
            self.page_text().replace('depot clock', 'café clock').encode('cp1252'))
        findings = _lint(self.root)
        self.assertEqual([f for f in _codes(findings, 'W189') if f.path.endswith(STEM + '.md')],
                         [])
        self.assertTrue([f for f in _codes(findings, 'W128') if f.path.endswith(STEM + '.md')])

    def test_his_own_notes_file_named_with_the_id_is_fine(self):
        (self.root / 'places' / f'fairview-research_{PLACE}.md').write_text(
            '# My Fairview research\n', encoding='utf-8')
        findings = _lint(self.root)
        for code in ('W186', 'W187', 'W188', 'W189'):
            self.assertEqual(_codes(findings, code), [], code)


if __name__ == '__main__':
    unittest.main()
