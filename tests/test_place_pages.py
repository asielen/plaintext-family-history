"""
test_place_pages.py: a place may have a page of its own (SPEC §15), the
owner's file at the place note's name, which `fha places page` makes and
`fha views places` keeps current.

The owner writes up Fairview: what the town was, its stories, his working
notes. The tools keep the facts at the top and the lists of who was there,
what happened there and which records mention it up to date, in either link
mode, and never touch a word he wrote. Covered here:

  * `fha places page`: a new page in `id` mode, a generated note turned into
    the page in Obsidian mode, refusals (an existing page, an unknown place,
    someone else's file at the name), `--dry-run`;
  * `fha views places` / `fha views refresh`: the four regions and the
    `aliases:`/`location:` keys rewritten, a second run writes nothing, the
    owner's prose byte for byte, a BEGIN line with no END line reported and
    left alone;
  * deleting the page: the generated note comes back in Obsidian mode,
    nothing is written in `id` mode;
  * `fha views clean` never removes a page; `scan_place_note_stems` and
    `is_place_page` take the page as the place's link target;
  * the example archive's own page is current.

Temp copies throughout; the example archive itself is never written.
"""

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

import fha  # noqa: E402
import index as index_mod  # noqa: E402
import person  # noqa: E402
import places  # noqa: E402
import views  # noqa: E402
from _lib import (  # noqa: E402
    LinkWriter,
    indexed_places,
    link_record_files,
    place_page_list_bodies,
    is_place_page,
    load_fha_yaml,
    scan_place_note_stems,
    write_summary_region,
)

PLACE = 'l-7c1a9f4e22'
STEM = f'fairview_{PLACE}'
PAGE = f'places/{STEM}.md'
HOME = 'l-9e2210ab44'
HOME_STEM = f'hartley-family-home_{HOME}'
SUSAN = 'people/connections/cole__susan_p-s5a8g87at3.md'


def _quiet(fn, *args, **kwargs):
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return fn(*args, **kwargs)


def _loud(fn, *args, **kwargs):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        result = fn(*args, **kwargs)
    return result, out.getvalue(), err.getvalue()


def _copy_example(dest: Path, *, keep_page: bool = True) -> Path:
    shutil.copytree(ROOT / 'example-archive', dest,
                    ignore=shutil.ignore_patterns('generated', '.cache'))
    if not keep_page:
        (dest / PAGE).unlink()
    return dest


def _set_mode(root: Path, mode: str | None) -> None:
    path = root / 'fha.yaml'
    text = re.sub(r'(?m)^links:.*\n', '', path.read_text(encoding='utf-8'))
    if mode is not None:
        text += f'\nlinks: {mode}\n'
    path.write_text(text, encoding='utf-8')


def _index(root: Path) -> None:
    _quiet(index_mod.build_index, root, load_fha_yaml(root))


def _tree(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes()
            for p in root.rglob('*') if p.is_file() and '.cache' not in p.parts}


def _add_home(root: Path) -> None:
    """A house inside Fairview, so Fairview's page gathers what is inside it."""
    path = root / 'places' / 'places.yaml'
    path.write_text(path.read_text(encoding='utf-8') + (
        f'- id: {HOME}\n'
        '  name: Hartley family home\n'
        f'  within: {PLACE}\n'
        '  coords: [39.5644, -95.1209]\n'), encoding='utf-8')


def _move_coords(root: Path) -> None:
    path = root / 'places' / 'places.yaml'
    text = path.read_text(encoding='utf-8')
    assert 'coords: [39.8, -95.6]' in text
    path.write_text(text.replace('coords: [39.8, -95.6]', 'coords: [39.81, -95.6]'),
                    encoding='utf-8')


def _section(text: str, heading: str) -> str:
    """One `## ` section's lines, heading included, as written."""
    m = re.search(rf'(?ms)^## {re.escape(heading)}\n.*?(?=^## |\Z)', text)
    assert m, heading
    return m.group(0)


def _archive(tmp: Path, name: str, mode: str | None = None, *, keep_page: bool = True) -> Path:
    root = _copy_example(tmp / name, keep_page=keep_page)
    if mode is not None:
        _set_mode(root, mode)
    _index(root)
    return root


class _TmpCase(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='fha-583p-'))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


# ── fha places page ──────────────────────────────────────────────────────────

class MakePageTests(_TmpCase):

    def test_a_new_page_in_id_mode(self):
        root = _archive(self.tmp, 'id', keep_page=False)
        res = _quiet(places.run_place_page, root, PLACE)
        self.assertEqual(res.exit_code, 0)
        self.assertIn(str(root / PAGE), res.changed)
        text = (root / PAGE).read_text(encoding='utf-8')
        self.assertTrue(text.startswith(
            f'---\naliases:\n  - {PLACE}\n  - "Fairview"\n  - "Fairview City"\n'
            'location: [39.8, -95.6]\n---\n\n# Fairview\n\n'
            "> **This place's page - yours to write.**"))
        self.assertTrue(is_place_page(root / PAGE, text, 'Fairview'))
        headings = re.findall(r'(?m)^## (.+)$', text)
        self.assertEqual(headings, ['Description', 'Stories', 'Research Notes',
                                    'Who was here', 'Through the years', 'Sources'])
        self.assertNotIn('## Biography', text)
        # The facts sit under the title in their own region, before any section.
        facts = text[text.index('<!-- GENERATED-BEGIN facts'):text.index('## Description')]
        self.assertIn('- **Place:** Fairview, Breton County, Kansas, USA', facts)
        self.assertIn('  - 1858 to 1861: Fairview, Breton Co., Kansas Territory, USA', facts)
        self.assertIn('<!-- GENERATED-END facts -->', facts)
        # The lists come from accepted claims at the place.
        who = _section(text, 'Who was here')
        self.assertIn('[[p-de957bcda1|Thomas Edward Hartley]]: married, lived, worked, '
                      '1871 to 1885 [[s-ea61339378]] [[s-4f5f215e60]] [[s-fa1234567b]]', who)
        years = _section(text, 'Through the years')
        self.assertIn('- February 1871 to March 1871 - event: '
                      '[[e-5h4rq3mh5j|Hartley-Cole wedding]]', years)
        self.assertLess(years.index('1880'), years.index('1898'))
        self.assertIn('[[s-4f5f215e60]] - 2 claims here', _section(text, 'Sources'))
        # Nothing for the refresh to do straight after.
        before = _tree(root)
        res = _quiet(views.run_places, root)
        self.assertEqual(res.data.get('pages', 0), 0)
        self.assertEqual(_tree(root), before)

    def test_obsidian_mode_turns_the_note_into_the_page(self):
        root = _archive(self.tmp, 'obs', 'obsidian', keep_page=False)
        _quiet(views.run_places, root)
        note = (root / PAGE).read_text(encoding='utf-8')
        self.assertIn('<!-- GENERATED by fha views places', note)
        res, out, _err = _loud(places.run_place_page, root, PLACE)
        self.assertEqual(res.exit_code, 0)
        for msg in res.messages:
            out += msg.text
        self.assertIn('Turn the generated note places/fairview_l-7c1a9f4e22.md into the page', out)
        text = (root / PAGE).read_text(encoding='utf-8')
        self.assertNotIn('<!-- GENERATED by fha views places', text)
        self.assertTrue(is_place_page(root / PAGE, text, 'Fairview'))
        # Links in the Obsidian form, and the place keeps its link target.
        self.assertIn('[[hartley__thomas_edward_p-de957bcda1|Thomas Edward Hartley]]', text)
        self.assertEqual(scan_place_note_stems(root)[PLACE], STEM)
        self.assertEqual(LinkWriter(root, 'obsidian').convert(f'[[{PLACE}|Fairview]]'),
                         f'[[{STEM}|Fairview]]')
        # No note is written over it, and a second run writes nothing.
        res, _out, err = _loud(views.run_places, root)
        self.assertEqual(res.exit_code, 0)
        self.assertNotIn('skipped', err)
        self.assertEqual((root / PAGE).read_text(encoding='utf-8'), text)

    def test_an_existing_page_is_never_overwritten(self):
        root = _archive(self.tmp, 'exists')
        before = (root / PAGE).read_bytes()
        res = _quiet(places.run_place_page, root, PLACE)
        self.assertEqual(res.exit_code, 1)
        self.assertEqual(res.data['status'], 'exists')
        self.assertIn('already has a page', res.messages[0].text)
        self.assertEqual((root / PAGE).read_bytes(), before)

    def test_someone_elses_file_at_the_name_is_left_alone(self):
        root = _archive(self.tmp, 'hand', keep_page=False)
        (root / PAGE).write_text('# My Fairview notes\n', encoding='utf-8')
        res = _quiet(places.run_place_page, root, PLACE)
        self.assertEqual(res.exit_code, 3)
        self.assertIn('not the generated note', res.messages[0].text)
        self.assertEqual((root / PAGE).read_text(encoding='utf-8'), '# My Fairview notes\n')

    def test_an_unknown_place_gets_a_next_step(self):
        root = _archive(self.tmp, 'unknown', keep_page=False)
        res = _quiet(places.run_place_page, root, 'l-0000000000')
        self.assertEqual(res.exit_code, 1)
        self.assertIn('is not a registered place', res.messages[0].text)
        self.assertIn('fha find l-0000000000', res.messages[0].text)
        res = _quiet(places.run_place_page, root, 'Fairview')
        self.assertEqual(res.exit_code, 3)
        self.assertIn('is not a place ID', res.messages[0].text)
        self.assertFalse((root / PAGE).exists())

    def test_dry_run_writes_nothing(self):
        root = _archive(self.tmp, 'dry', keep_page=False)
        before = _tree(root)
        res = _quiet(places.run_place_page, root, PLACE, dry_run=True)
        self.assertEqual(res.exit_code, 0)
        self.assertEqual(res.data['status'], 'dry-run')
        self.assertEqual(_tree(root), before)

    def test_the_verb_is_on_the_command_line(self):
        root = _archive(self.tmp, 'cli', keep_page=False)
        code = _quiet(fha.main, ['places', 'page', PLACE, '--root', str(root)])
        self.assertEqual(code, 0)
        self.assertTrue((root / PAGE).is_file())


# ── Keeping a page current ───────────────────────────────────────────────────

class RefreshTests(_TmpCase):

    def test_the_example_archives_page_is_current(self):
        root = _archive(self.tmp, 'current')
        before = _tree(root)
        res = _quiet(views.run_places, root)
        self.assertEqual(res.exit_code, 0)
        self.assertEqual(res.data['pages'], 0)
        self.assertEqual(_tree(root), before)

    def test_refresh_rewrites_the_lists_keeps_the_prose_and_then_writes_nothing(self):
        for mode in ('id', 'obsidian'):
            with self.subTest(mode=mode):
                root = _archive(self.tmp, f'refresh-{mode}', mode)
                if mode == 'obsidian':
                    _quiet(views.run_places, root)
                page = root / PAGE
                old = page.read_text(encoding='utf-8')
                # His own words, including a story and a hand-added key.
                mine = old.replace('## Stories\n*(none yet)*',
                                   '## Stories\nThe depot clock ran two minutes fast.')
                mine = mine.replace('---\n\n# Fairview', 'tags: [hometown]\n---\n\n# Fairview', 1)
                page.write_text(mine, encoding='utf-8', newline='')
                _add_home(root)
                _move_coords(root)
                _index(root)
                res = _quiet(views.run_refresh, root)
                self.assertEqual(res.exit_code, 0)
                new = page.read_text(encoding='utf-8')
                self.assertIn('location: [39.81, -95.6]\n', new)
                self.assertIn('tags: [hometown]\n', new)
                self.assertIn('- **Coordinates:** 39.81, -95.6', new)
                for heading in ('Description', 'Stories', 'Research Notes'):
                    self.assertEqual(_section(new, heading), _section(mine, heading))
                self.assertIn('The depot clock ran two minutes fast.', new)
                # A second run, and a run on a new day, write nothing.
                before = _tree(root)
                res = _quiet(views.run_places, root)
                self.assertEqual(res.data['pages'], 0)
                self.assertEqual(_tree(root), before)
                dated = re.sub(r'(GENERATED-BEGIN \w+ by fha views places on )\d{4}-\d{2}-\d{2}',
                               r'\g<1>2026-01-02', new)
                page.write_text(dated, encoding='utf-8', newline='')
                before = _tree(root)
                _quiet(views.run_refresh, root)
                self.assertEqual(_tree(root), before)

    def test_a_place_inside_is_gathered_and_named(self):
        root = _archive(self.tmp, 'inside')
        _add_home(root)
        # The census's residence claim, moved to the house inside Fairview.
        census = next((root / 'sources' / 'census').glob('1880-census-fairview*'))
        text = census.read_text(encoding='utf-8')
        self.assertIn(f'  place: {PLACE}\n', text)
        census.write_text(text.replace(f'  place: {PLACE}\n', f'  place: {HOME}\n', 1),
                          encoding='utf-8')
        _index(root)
        _quiet(views.run_places, root)
        text = (root / PAGE).read_text(encoding='utf-8')
        years = _section(text, 'Through the years')
        self.assertRegex(years, rf'June 1880 - residence: .* @ \[\[{HOME}\|Hartley family home\]\]')
        self.assertIn('[[p-c4b26bb4bc|Ethel Hartley]]: lived, 1880', _section(text, 'Who was here'))

    def test_a_begin_line_with_no_end_line_is_reported_and_left_alone(self):
        root = _archive(self.tmp, 'damaged')
        page = root / PAGE
        text = page.read_text(encoding='utf-8').replace('<!-- GENERATED-END people -->\n', '')
        page.write_text(text, encoding='utf-8', newline='')
        _move_coords(root)
        _index(root)
        res, _out, err = _loud(views.run_places, root)
        self.assertEqual(res.exit_code, 1)
        self.assertEqual(res.data['skipped'], 1)
        self.assertIn('"Who was here"', err)
        self.assertIn('<!-- GENERATED-END people -->', err)
        new = page.read_text(encoding='utf-8')
        # The damaged list and every word of his are as they were; the facts
        # region, which is whole, still follows places.yaml.
        self.assertEqual(_section(new, 'Who was here'), _section(text, 'Who was here'))
        self.assertEqual(_section(new, 'Description'), _section(text, 'Description'))
        self.assertIn('- **Coordinates:** 39.81, -95.6', new)

    def test_a_fuzzy_date_reads_as_its_own_year(self):
        # "About 1885" is 1885, not 1884; "before 1890" is not "1 to ...".
        root = _archive(self.tmp, 'years')
        text = (root / PAGE).read_text(encoding='utf-8')
        who = _section(text, 'Who was here')
        self.assertIn('[[p-0a1b2c3d4e|Alex James Bradford]]: lived, 1980', who)
        self.assertRegex(who, r'Margaret A\. Cole\]\]: married, lived, 1871 to 1885 ')
        census = next((root / 'sources' / 'census').glob('1880-census-fairview*'))
        ctext = census.read_text(encoding='utf-8')
        census.write_text(re.sub(r"(?m)^(  date: )'?1880-06(-\d\d)?'?$", r"\g<1>'../1890'",
                                 ctext, count=1), encoding='utf-8')
        _index(root)
        _quiet(views.run_places, root)
        who = _section((root / PAGE).read_text(encoding='utf-8'), 'Who was here')
        self.assertNotRegex(who, r', 1 to ')

    def test_an_event_with_no_date_sits_where_its_records_put_it(self):
        root = _archive(self.tmp, 'undated-event')
        ev = root / 'events' / 'hartley-cole-wedding_e-5h4rq3mh5j.md'
        text = ev.read_text(encoding='utf-8')
        self.assertIn('date: 1871-02/1871-03\n', text)
        ev.write_text(text.replace('date: 1871-02/1871-03\n', '', 1), encoding='utf-8')
        _index(root)
        _quiet(views.run_places, root)
        years = _section((root / PAGE).read_text(encoding='utf-8'), 'Through the years')
        self.assertNotIn('(undated) - event: [[e-5h4rq3mh5j', years)
        self.assertRegex(years, r'- \S.* 1871 - event: \[\[e-5h4rq3mh5j')
        self.assertLess(years.index('e-5h4rq3mh5j'), years.index('June 1880'))
        # A member claim that says it did NOT happen in 1870 never dates it.
        import sqlite3
        conn = sqlite3.connect(root / '.cache' / 'index.sqlite')
        try:
            member = conn.execute("SELECT claim_id FROM event_claims WHERE LOWER(event_id) = "
                                  "'e-5h4rq3mh5j' ORDER BY claim_id LIMIT 1").fetchone()[0]
            conn.execute("UPDATE claims SET negated = 1, date_edtf = '1870', "
                         "date_min = '1870-01-01', date_max = '1870-12-31' WHERE id = ?",
                         (member,))
            conn.commit()
            bodies = place_page_list_bodies(conn, PLACE, indexed_places(conn))
        finally:
            conn.close()
        line = next(ln for ln in bodies['timeline'].split('\n') if 'e-5h4rq3mh5j' in ln)
        self.assertNotIn('1870', line)

    def test_words_typed_after_the_last_list_are_kept(self):
        root = _archive(self.tmp, 'eof')
        page = root / PAGE
        text = page.read_text(encoding='utf-8') + '\nAunt Rose says the depot burned in 1911.\n'
        page.write_text(text, encoding='utf-8', newline='')
        _move_coords(root)
        _add_home(root)
        _index(root)
        res = _quiet(views.run_places, root)
        self.assertEqual(res.exit_code, 0)
        new = page.read_text(encoding='utf-8')
        self.assertIn('- **Coordinates:** 39.81, -95.6', new)
        self.assertTrue(new.endswith('<!-- GENERATED-END sources -->\n\n'
                                     'Aunt Rose says the depot burned in 1911.\n'))

    def test_a_notepad_saved_page_stays_crlf(self):
        root = _archive(self.tmp, 'crlf')
        page = root / PAGE
        text = page.read_text(encoding='utf-8').rstrip('\n').replace('\n', '\r\n')
        self.assertIn('[[s-4f5f215e60]] - 2 claims here', text)
        text = text.replace('[[s-4f5f215e60]] - 2 claims here', '[[s-4f5f215e60]] - 9 claims here')
        page.write_bytes(text.encode('utf-8'))    # CRLF, no final newline
        _move_coords(root)
        _add_home(root)
        _index(root)
        _quiet(views.run_places, root)
        new = page.read_bytes().decode('utf-8')
        self.assertIn('- **Coordinates:** 39.81, -95.6', new)
        self.assertIn('[[s-4f5f215e60]] - 2 claims here', new)
        self.assertNotRegex(new, r'(?<!\r)\n')
        before = _tree(root)
        _quiet(views.run_places, root)
        self.assertEqual(_tree(root), before)

    def test_a_list_whose_markers_were_deleted_keeps_his_words(self):
        root = _archive(self.tmp, 'nomarks')
        page = root / PAGE
        text = page.read_text(encoding='utf-8')
        text = re.sub(r'<!-- GENERATED-(BEGIN|END) timeline[^\n]*\n', '', text)
        text = text.replace('## Through the years\n',
                            '## Through the years\nThe flood came in 1903.\n', 1)
        page.write_text(text, encoding='utf-8', newline='')
        _move_coords(root)
        _index(root)
        res, _out, err = _loud(views.run_places, root)
        self.assertEqual(res.exit_code, 1)
        self.assertIn('"Through the years" list has no GENERATED-BEGIN line', err)
        new = page.read_text(encoding='utf-8')
        # His section is left exactly as it is, never doubled; the rest is current.
        self.assertEqual(_section(new, 'Through the years'), _section(text, 'Through the years'))
        self.assertNotIn('GENERATED-BEGIN timeline', new)
        self.assertIn('- **Coordinates:** 39.81, -95.6', new)
        # Deleting only the BEGIN line leaves one list, not two.
        root2 = _archive(self.tmp, 'orphan-end')
        page2 = root2 / PAGE
        text2 = re.sub(r'<!-- GENERATED-BEGIN people[^\n]*\n', '',
                       page2.read_text(encoding='utf-8'))
        page2.write_text(text2, encoding='utf-8', newline='')
        _quiet(views.run_places, root2)
        self.assertEqual(page2.read_text(encoding='utf-8').count('Thomas Edward Hartley]]:'), 1)

    def test_a_page_with_no_title_or_purpose_block_is_still_a_page(self):
        root = _archive(self.tmp, 'notitle', 'obsidian')
        page = root / PAGE
        text = page.read_text(encoding='utf-8')
        start = text.index('# Fairview')
        text = text[:start] + text[text.index('<!-- GENERATED-BEGIN facts'):]
        page.write_text(text, encoding='utf-8', newline='')
        self.assertTrue(is_place_page(page, text, 'Fairview'))
        self.assertEqual(scan_place_note_stems(root)[PLACE], STEM)
        _move_coords(root)
        _index(root)
        res = _quiet(views.run_places, root)
        self.assertEqual(res.exit_code, 0)
        self.assertIn('- **Coordinates:** 39.81, -95.6', page.read_text(encoding='utf-8'))

    def test_a_facts_begin_with_no_end_is_left_alone(self):
        root = _archive(self.tmp, 'damaged-facts')
        page = root / PAGE
        text = page.read_text(encoding='utf-8').replace('<!-- GENERATED-END facts -->\n', '')
        page.write_text(text, encoding='utf-8', newline='')
        _move_coords(root)
        _index(root)
        res, _out, err = _loud(views.run_places, root)
        self.assertEqual(res.exit_code, 1)
        self.assertIn('facts lines', err)
        new = page.read_text(encoding='utf-8')
        head = new[:new.index('## Description')]
        self.assertEqual(head.split('---\n', 2)[2], text[:text.index('## Description')]
                         .split('---\n', 2)[2])


# ── Deleting a page, and views clean ────────────────────────────────────────

class RemoveTests(_TmpCase):

    def test_deleting_the_page_brings_the_note_back_in_obsidian_mode(self):
        root = _archive(self.tmp, 'del-obs', 'obsidian')
        _quiet(views.run_places, root)
        (root / PAGE).unlink()
        res = _quiet(views.run_places, root)
        self.assertEqual(res.exit_code, 0)
        self.assertEqual(res.data['count'], 1)
        self.assertIn('<!-- GENERATED by fha views places',
                      (root / PAGE).read_text(encoding='utf-8'))

    def test_deleting_the_page_writes_nothing_in_id_mode(self):
        root = _archive(self.tmp, 'del-id')
        (root / PAGE).unlink()
        before = _tree(root)
        res = _quiet(views.run_places, root)
        self.assertEqual(res.exit_code, 0)
        self.assertEqual(_tree(root), before)
        self.assertEqual(sorted(p.name for p in (root / 'places').iterdir()), ['places.yaml'])

    def test_views_clean_never_removes_a_page(self):
        root = _archive(self.tmp, 'clean', 'obsidian')
        _add_home(root)
        _index(root)
        _quiet(views.run_places, root)
        home = root / 'places' / f'{HOME_STEM}.md'
        self.assertTrue(home.exists())
        page = (root / PAGE).read_bytes()
        preview = _quiet(views.run_clean, root, dry_run=True)
        self.assertEqual(preview.exit_code, 0)
        res = _quiet(views.run_clean, root)
        self.assertEqual(res.exit_code, 0)
        self.assertFalse(home.exists())
        self.assertEqual((root / PAGE).read_bytes(), page)
        self.assertNotIn(str(root / PAGE), res.changed)


# ── Renaming a place ─────────────────────────────────────────────────────────

NEW_STEM = f'fair-view_{PLACE}'
NEW_PAGE = f'places/{NEW_STEM}.md'
THOMAS = 'p-de957bcda1'
THOMAS_STEM = f'hartley__thomas_edward_{THOMAS}'
LETTER = 'notes/research/fairview-letter.md'


def _rename_fairview(root: Path) -> None:
    path = root / 'places' / 'places.yaml'
    text = path.read_text(encoding='utf-8')
    assert '  name: Fairview\n' in text
    path.write_text(text.replace('  name: Fairview\n', '  name: Fair View\n', 1),
                    encoding='utf-8')
    _index(root)


def _with_his_words(root: Path) -> str:
    """His story on the page, and a note of his linking the page by its file name."""
    page = root / PAGE
    text = page.read_text(encoding='utf-8').replace(
        '## Stories\n*(none yet)*',
        f'## Stories\nThe depot clock ran two minutes fast, said [[{THOMAS_STEM}|Thomas]].')
    page.write_text(text, encoding='utf-8', newline='')
    letter = root / LETTER
    letter.parent.mkdir(parents=True, exist_ok=True)
    letter.write_text(f'# A letter\n\nWritten from [[{STEM}|Fairview]] in 1881.\n',
                      encoding='utf-8')
    return text


class RenameTests(_TmpCase):

    def test_the_page_follows_its_place_to_the_new_name(self):
        for mode in ('id', 'obsidian'):
            with self.subTest(mode=mode):
                root = _archive(self.tmp, f'rename-{mode}', mode)
                if mode == 'obsidian':
                    _quiet(views.run_places, root)
                mine = _with_his_words(root)
                _rename_fairview(root)
                res, out, err = _loud(views.run_places, root)
                out = out.replace('\\', '/')
                self.assertEqual(err, '')
                self.assertIn(f'move the page for Fair View: {PAGE} -> {NEW_PAGE}', out)
                self.assertFalse((root / PAGE).exists())
                new = (root / NEW_PAGE).read_text(encoding='utf-8')
                # His words byte for byte, his title kept; only the aliases follow.
                self.assertEqual(new, mine.replace('  - "Fairview"\n', '  - "Fair View"\n', 1))
                self.assertTrue(new.startswith(f'---\naliases:\n  - {PLACE}\n  - "Fair View"\n'))
                self.assertIn('\n# Fairview\n', new)
                self.assertEqual(res.data['moved'], 1)
                # The link he wrote by file name now reaches the page.
                self.assertEqual((root / LETTER).read_text(encoding='utf-8'),
                                 f'# A letter\n\nWritten from [[{NEW_STEM}|Fairview]] in 1881.\n')
                self.assertEqual(scan_place_note_stems(root).get(PLACE), NEW_STEM)
                # No note beside it, and a second run changes nothing.
                self.assertEqual(sorted(p.name for p in (root / 'places').glob(f'*_{PLACE}.md')),
                                 [f'{NEW_STEM}.md'])
                _index(root)
                before = _tree(root)
                res = _quiet(views.run_places, root)
                self.assertEqual(res.exit_code, 0)
                self.assertEqual(_tree(root), before)

    def test_refresh_moves_the_page_too(self):
        root = _archive(self.tmp, 'refresh', 'obsidian')
        _quiet(views.run_places, root)
        page = (root / PAGE).read_bytes()
        _rename_fairview(root)
        _quiet(views.run_refresh, root)
        self.assertFalse((root / PAGE).exists())
        self.assertEqual((root / NEW_PAGE).read_bytes(),
                         page.replace(b'  - "Fairview"\n', b'  - "Fair View"\n', 1))

    def test_a_link_to_his_research_file_on_the_place_stays_on_it(self):
        # His deed notes carry Fairview's ID in their file name. Moving the
        # page must not send his link to them off to the page instead.
        for mode in ('id', 'obsidian'):
            with self.subTest(mode=mode):
                root = _archive(self.tmp, f'research-{mode}', mode)
                research = root / 'places' / f'fairview-research_{PLACE}.md'
                research.write_text('# My deed notes\n', encoding='utf-8')
                todo = root / 'notes' / 'research' / 'todo.md'
                todo.parent.mkdir(parents=True, exist_ok=True)
                mine = (f'See [[fairview-research_{PLACE}|my deed notes]] and '
                        f'[[{STEM}|the page]].\n')
                todo.write_text(mine, encoding='utf-8')
                _rename_fairview(root)
                _quiet(views.run_places, root)
                self.assertTrue((root / NEW_PAGE).is_file())
                self.assertEqual(todo.read_text(encoding='utf-8'),
                                 mine.replace(f'[[{STEM}|', f'[[{NEW_STEM}|'))

    def test_a_link_the_move_could_not_update_is_fixed_on_the_next_run(self):
        # His letter was open in another program when the page moved: the
        # run says so, and running it again, as it says, fixes the link.
        for mode in ('id', 'obsidian'):
            with self.subTest(mode=mode):
                root = _archive(self.tmp, f'retry-{mode}', mode)
                _with_his_words(root)
                _rename_fairview(root)
                real = views.write_text_exact_atomic

                def refuse(path, text, *a, **k):
                    if Path(path).name == Path(LETTER).name:
                        raise PermissionError(13, 'Permission denied')
                    return real(path, text, *a, **k)

                views.write_text_exact_atomic = refuse
                try:
                    res, _out, err = _loud(views.run_places, root)
                finally:
                    views.write_text_exact_atomic = real
                self.assertEqual(res.exit_code, 1)
                self.assertIn('could not update the place links', err)
                self.assertTrue((root / NEW_PAGE).is_file())
                _index(root)
                # The preview names the fix once, as the real run makes it.
                _res, out, _err = _loud(views.run_places, root, dry_run=True)
                self.assertEqual(out.replace('\\', '/').count(
                    f'would re-point 1 place link(s) in {LETTER}'), 1)
                _quiet(views.run_places, root)
                self.assertEqual((root / LETTER).read_text(encoding='utf-8'),
                                 f'# A letter\n\nWritten from [[{NEW_STEM}|Fairview]] in 1881.\n')

    def test_a_link_to_the_old_note_follows_when_the_page_was_made_after_the_rename(self):
        # He renamed Fairview, then made its page before running views: the
        # old generated note goes, and his letter's link goes to the page.
        root = _archive(self.tmp, 'late-page', 'obsidian', keep_page=False)
        _quiet(views.run_places, root)
        letter = root / LETTER
        letter.parent.mkdir(parents=True, exist_ok=True)
        letter.write_text(f'From [[{STEM}|Fairview]].\n', encoding='utf-8')
        _rename_fairview(root)
        _quiet(places.run_place_page, root, PLACE)
        self.assertTrue((root / NEW_PAGE).is_file())
        _quiet(views.run_places, root)
        self.assertFalse((root / PAGE).exists())
        self.assertEqual(letter.read_text(encoding='utf-8'), f'From [[{NEW_STEM}|Fairview]].\n')

    def test_a_page_whose_name_differs_only_in_case_takes_the_places_name(self):
        # He capitalised the file in Obsidian. On Windows that is the same
        # file as the place's name, not "a file of his" in the way.
        root = _archive(self.tmp, 'case')
        page = (root / PAGE).read_bytes()
        shouty = root / 'places' / f'Fairview_{PLACE}.md'
        (root / PAGE).rename(shouty)
        res, _out, err = _loud(views.run_places, root)
        self.assertEqual(err, '')
        self.assertEqual(res.exit_code, 0)
        self.assertEqual(sorted(p.name for p in (root / 'places').glob(f'*_{PLACE}.md')),
                         [f'{STEM}.md'])
        self.assertEqual((root / PAGE).read_bytes(), page)

    def test_a_dry_run_says_so_and_moves_nothing(self):
        root = _archive(self.tmp, 'dry', 'obsidian')
        _quiet(views.run_places, root)
        _with_his_words(root)
        _rename_fairview(root)
        before = _tree(root)
        res, out, _err = _loud(views.run_places, root, dry_run=True)
        out = out.replace('\\', '/')
        self.assertEqual(_tree(root), before)
        self.assertIn(f'would move the page for Fair View: {PAGE} -> {NEW_PAGE}', out)
        self.assertIn(f'would re-point 1 place link(s) in {LETTER}', out)
        self.assertIn(f'would update place page -> {NEW_PAGE}', out)
        self.assertNotIn('write place note -> ' + NEW_PAGE, out)
        self.assertEqual(res.data['moved'], 1)

    def test_a_file_of_his_at_the_new_name_is_never_overwritten(self):
        root = _archive(self.tmp, 'taken')
        _rename_fairview(root)
        (root / NEW_PAGE).write_text('# My Fair View notes\n', encoding='utf-8')
        before = _tree(root)
        res, _out, err = _loud(views.run_places, root)
        err = err.replace('\\', '/')
        self.assertEqual(res.exit_code, 1)
        self.assertIn(f'{NEW_PAGE} is already there and is a file of yours', err)
        self.assertEqual(_tree(root), before)

    def test_the_generated_note_at_the_new_name_gives_way(self):
        # A run that wrote the note under the new name while the page was
        # elsewhere: the note is the tools' own, the page takes its place.
        root = _archive(self.tmp, 'note', 'obsidian')
        _quiet(views.run_places, root)
        page = (root / PAGE).read_bytes()
        away = self.tmp / 'away.md'
        (root / PAGE).rename(away)
        _rename_fairview(root)
        _quiet(views.run_places, root)
        self.assertIn('<!-- GENERATED by fha views places',
                      (root / NEW_PAGE).read_text(encoding='utf-8'))
        away.rename(root / PAGE)
        res = _quiet(views.run_places, root)
        self.assertEqual(res.data['moved'], 1)
        self.assertFalse((root / PAGE).exists())
        self.assertEqual((root / NEW_PAGE).read_bytes(),
                         page.replace(b'  - "Fairview"\n', b'  - "Fair View"\n', 1))

    def test_two_pages_for_one_place_are_both_left(self):
        root = _archive(self.tmp, 'two')
        shutil.copyfile(root / PAGE, root / 'places' / f'fairview-copy_{PLACE}.md')
        _rename_fairview(root)
        before = _tree(root)
        res, _out, err = _loud(views.run_places, root)
        self.assertEqual(res.exit_code, 1)
        self.assertIn('has another page too', err)
        self.assertEqual(_tree(root), before)

    def test_places_page_points_at_views_places_for_a_page_under_an_old_name(self):
        root = _archive(self.tmp, 'oldname')
        _rename_fairview(root)
        before = _tree(root)
        res = _quiet(places.run_place_page, root, PLACE)
        self.assertEqual(res.exit_code, 1)
        self.assertEqual(res.data['status'], 'exists')
        self.assertIn(f'under its old name: {PAGE}', res.messages[0].text)
        self.assertIn('`fha views places`', res.messages[0].text)
        self.assertEqual(_tree(root), before)
        _quiet(views.run_places, root)
        self.assertTrue((root / NEW_PAGE).is_file())

    def test_a_person_rename_re_points_links_on_a_place_page(self):
        root = _archive(self.tmp, 'person', 'obsidian')
        _quiet(views.run_places, root)
        _with_his_words(root)
        self.assertIn(PAGE, [p.relative_to(root).as_posix() for p in link_record_files(root)])
        res = _quiet(person.run_rename, root, THOMAS, 'Thomas Edwin Hartley')
        self.assertEqual(res.exit_code, 0, [m.text for m in res.messages])
        stories = _section((root / PAGE).read_text(encoding='utf-8'), 'Stories')
        self.assertIn(f'[[hartley__thomas_edwin_{THOMAS}|Thomas]]', stories)
        self.assertNotIn(THOMAS_STEM, stories)

    def test_only_pages_join_the_link_walk(self):
        root = _archive(self.tmp, 'walk', 'obsidian')
        _add_home(root)
        _index(root)
        _quiet(views.run_places, root)
        self.assertTrue((root / 'places' / f'{HOME_STEM}.md').is_file())
        walked = [p.relative_to(root).as_posix() for p in link_record_files(root)
                  if p.parent.name == 'places']
        self.assertEqual(walked, [PAGE])


# ── What counts as a page ───────────────────────────────────────────────────

class PageShapeTests(_TmpCase):

    def test_the_page_is_the_places_link_target(self):
        root = _copy_example(self.tmp / 'stems')
        self.assertEqual(scan_place_note_stems(root), {PLACE: STEM})

    def test_what_is_and_is_not_a_page(self):
        path = Path('places') / f'{STEM}.md'
        page = f'---\naliases:\n  - {PLACE}\n---\n\n# Fairview\n'
        self.assertTrue(is_place_page(path, page))
        self.assertTrue(is_place_page(path, page, 'Fairview'))
        self.assertFalse(is_place_page(path, page, 'Fair View'))
        self.assertFalse(is_place_page(Path('notes') / f'{STEM}.md', page))
        self.assertFalse(is_place_page(Path('places') / 'fairview.md', page))
        # The generated note, a file with no aliases, the ID not first.
        self.assertFalse(is_place_page(path, page.replace(
            '---\n\n# Fairview', '---\n<!-- GENERATED by fha views places on 2026-01-02 -->\n')))
        self.assertFalse(is_place_page(path, '# My Fairview research\n'))
        self.assertFalse(is_place_page(path, f'---\naliases: [Fairview, {PLACE}]\n---\n'))
        self.assertTrue(is_place_page(path, f'---\naliases: [{PLACE}, Fairview]\n---\n'))

    def test_the_profile_summary_writer_is_unchanged(self):
        text = '---\nid: p-x\n---\n\n# Tom\n\n> purpose\n\n## Sources\n'
        new, status = write_summary_region(text, '**Born:** 1840')
        self.assertEqual(status, 'written')
        self.assertIn('# Tom\n\n> purpose\n\n<!-- GENERATED-BEGIN summary', new)
        self.assertEqual(write_summary_region(new, '**Born:** 1840'), (new, 'unchanged'))
        self.assertEqual(write_summary_region(text, ''), (text, 'empty'))
        hand = text.replace('> purpose\n', '> purpose\n\n**Born:** 1840\n')
        self.assertEqual(write_summary_region(hand, '**Born:** 1841'), (hand, 'hand-written'))
        broken = new.replace('<!-- GENERATED-END summary -->', '')
        self.assertEqual(write_summary_region(broken, '**Born:** 1841'), (broken, 'damaged'))


if __name__ == '__main__':
    unittest.main()
