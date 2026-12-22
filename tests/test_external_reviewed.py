"""
When someone last looked at an ancestor's page on another site: the
`external_reviewed:` field (SPEC A.7), the verb that writes it one person at a
time or from a file, the list of people to look at again, the merge, the lint
line, and the promise that none of it leaves the archive.
"""

from __future__ import annotations

import contextlib
import datetime
import io
import json
import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import fha  # noqa: E402
import lint  # noqa: E402
import person  # noqa: E402
import test_confirm_merge as merge_fixture  # noqa: E402
import _lib  # noqa: E402
from _lib import read_record  # noqa: E402

THOMAS = 'p-de957bcda1'      # has wikitree Hartley-6084 and an ancestry id
SUSAN = 'p-s5a8g87at3'       # no ids
LOUISA = 'p-nf819w33dy'      # no ids
TODAY = datetime.date.today()


def day(back: int) -> str:
    return (TODAY - datetime.timedelta(days=back)).isoformat()


def extras_of(meta: dict) -> dict[str, list[tuple[str, str | None]]]:
    """`external_duplicates:` as {site: [(id, day or None)]}."""
    return {site: [(str(p['id']), str(p['reviewed']) if 'reviewed' in p else None) for p in pages]
            for site, pages in (meta.get('external_duplicates') or {}).items()}


def said(result) -> str:
    return '\n'.join(m.text for m in result.messages)


def run_cli(*argv: str, stdin: str = '') -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
            mock.patch('sys.stdin', io.StringIO(stdin)):
        code = fha.main(list(argv))
    return code, out.getvalue(), err.getvalue()


class ArchiveCase(unittest.TestCase):
    """The people of example-archive, copied fresh for each test."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / 'archive'
        self.root.mkdir()
        shutil.copy(REPO / 'example-archive' / 'fha.yaml', self.root)
        shutil.copytree(REPO / 'example-archive' / 'people', self.root / 'people')

    def path(self, pid: str) -> Path:
        # The folder order differs by system, so his own page is named, never "the first file".
        return next(p for p in self.root.rglob(f'*_{pid}.md')
                    if '_view_' not in p.name and '_research_' not in p.name)

    def meta(self, pid: str) -> dict:
        return read_record(self.path(pid))['meta']

    def look(self, pid: str, site: str) -> str | None:
        value = (self.meta(pid).get('external_reviewed') or {}).get(site)
        return None if value is None else str(value)

    def snapshot(self) -> dict[Path, bytes]:
        return {p: p.read_bytes() for p in (self.root / 'people').rglob('*.md')}

    def write_rows(self, *lines: str, header: str = 'person,site,site_id,date') -> Path:
        path = self.root / 'looks.csv'
        path.write_text('\n'.join([header, *lines]) + '\n', encoding='utf-8')
        return path

    def put(self, pid: str, block: str) -> None:
        """Hand-type `block` into a person's header."""
        path = self.path(pid)
        text = path.read_bytes().decode('utf-8')
        path.write_bytes(text.replace('\ntier:', f'\n{block}tier:', 1).encode('utf-8'))


class OneLookTests(ArchiveCase):

    def set(self, pid, site, **kw):
        return person.run_set_external_reviewed(self.root, pid, site, **kw)

    def test_today_is_written_under_the_ids_and_nothing_else_changes(self) -> None:
        before = self.path(THOMAS).read_text(encoding='utf-8')
        result = self.set(THOMAS, 'wikitree')
        self.assertEqual((result.exit_code, result.data['status']), (0, 'ok'))
        ancestry = '  ancestry: "382013742308/192837465"\n'
        self.assertEqual(
            self.path(THOMAS).read_text(encoding='utf-8'),
            before.replace(ancestry,
                           f'{ancestry}external_reviewed:\n  wikitree: {day(0)}\n'))
        self.assertEqual(result.changed, [str(self.path(THOMAS))])

    def test_a_date_with_no_id_says_no_page_is_on_record(self) -> None:
        result = self.set(SUSAN, 'wikitree', day=day(3))
        self.assertEqual(self.look(SUSAN, 'wikitree'), day(3))
        self.assertNotIn('external_ids', self.meta(SUSAN))
        self.assertIn('no page on record', said(result))

    def test_newer_replaces_and_keeps_the_note_older_and_equal_are_ignored(self) -> None:
        self.put(SUSAN, f'external_reviewed:\n  wikitree: {day(30)}  # two Susans there\n')
        self.assertEqual(self.set(SUSAN, 'wikitree', day=day(5)).data['status'], 'ok')
        self.assertIn(f'  wikitree: {day(5)}  # two Susans there\n',
                      self.path(SUSAN).read_text(encoding='utf-8'))
        before = self.snapshot()
        for older in (day(40), day(5)):
            result = self.set(SUSAN, 'wikitree', day=older)
            self.assertEqual((result.exit_code, result.data['status']), (0, 'already'))
            self.assertIn(f'stays at {day(5)}', said(result))
        self.assertEqual(self.snapshot(), before)

    def test_a_look_that_found_no_page_never_becomes_a_look_at_one(self) -> None:
        self.set(SUSAN, 'familysearch', day=day(2))
        result = self.set(SUSAN, 'familysearch', day=day(9), value='kwcd-4pq')
        self.assertEqual(result.data['status'], 'ok')
        self.assertEqual(self.meta(SUSAN)['external_ids'], {'familysearch': 'KWCD-4PQ'})
        self.assertEqual(self.look(SUSAN, 'familysearch'), day(9))
        self.assertIn(f'the look on {day(2)} found no page', said(result))
        # Ids first, then the dates, whichever was written first.
        text = self.path(SUSAN).read_text(encoding='utf-8')
        self.assertLess(text.index('external_ids:'), text.index('external_reviewed:'))

    def test_a_different_id_is_never_replaced(self) -> None:
        before = self.snapshot()
        result = self.set(THOMAS, 'wikitree', value='Hartley-7')
        self.assertEqual((result.exit_code, result.data['status']), (3, 'needs-replace'))
        self.assertIn('Hartley-6084', said(result))
        self.assertIn('--replace', said(result))
        self.assertEqual(self.snapshot(), before)

    def test_the_same_ancestry_person_without_the_tree_is_the_same_id(self) -> None:
        self.assertEqual(self.set(THOMAS, 'ancestry', value='192837465').data['status'], 'ok')
        self.assertEqual(self.meta(THOMAS)['external_ids']['ancestry'], '382013742308/192837465')

    def test_an_ancestry_id_that_names_the_tree_takes_the_place_of_the_bare_number(self) -> None:
        self.put(SUSAN, f'external_ids:\n  ancestry: "55"  # her tree\n'
                        f'external_reviewed:\n  ancestry: {day(1)}\n')
        preview = self.set(SUSAN, 'ancestry', day=day(4), value='10/55', dry_run=True)
        self.assertIn('ancestry id 55 is now 10/55', said(preview))
        result = self.set(SUSAN, 'ancestry', day=day(4), value='10/55')
        self.assertEqual((result.data['status'], result.data['id_added']), ('ok', '10/55'))
        self.assertIn('ancestry id 55 is now 10/55', said(result))
        self.assertEqual(self.meta(SUSAN)['external_ids'], {'ancestry': '10/55'})
        self.assertIn('# her tree', self.path(SUSAN).read_text(encoding='utf-8'))
        self.assertEqual(self.look(SUSAN, 'ancestry'), day(1))
        for other in ('20/55', '10/56'):
            self.assertEqual(self.set(SUSAN, 'ancestry', value=other).data['status'],
                             'needs-replace')
        self.assertEqual(self.meta(SUSAN)['external_ids'], {'ancestry': '10/55'})

    def test_a_site_name_typed_in_quotes_is_updated_in_place(self) -> None:
        for quote in ('"', "'"):
            with self.subTest(quote):
                self.setUp()
                self.put(SUSAN, f'external_reviewed:\n  {quote}wikitree{quote}: {day(9)}\n')
                self.assertEqual(self.set(SUSAN, 'wikitree', day=day(2)).data['status'], 'ok')
                self.assertEqual(self.look(SUSAN, 'wikitree'), day(2))
                text = self.path(SUSAN).read_text(encoding='utf-8')
                self.assertEqual(text.count('wikitree'), 1)

    def test_an_id_someone_else_holds_is_refused_naming_them(self) -> None:
        before = self.snapshot()
        result = self.set(SUSAN, 'wikitree', value='Hartley-6084')
        self.assertEqual(result.data['status'], 'refused')
        self.assertIn('Thomas Edward Hartley', said(result))
        self.assertEqual(self.snapshot(), before)

    def test_dates_it_cannot_use_are_refused(self) -> None:
        before = self.snapshot()
        for bad in (day(-1), '12/3/2026', '2026-06', 'June', '', '2026-02-30', '20260603'):
            with self.subTest(bad):
                result = self.set(SUSAN, 'wikitree', day=bad)
                self.assertEqual((result.exit_code, result.data['status']), (3, 'refused'))
        self.assertIn('still to come', said(self.set(SUSAN, 'wikitree', day=day(-1))))
        self.assertEqual(self.snapshot(), before)

    def test_a_hand_typed_date_nothing_can_read_is_left_alone(self) -> None:
        for block in ('external_reviewed:\n  wikitree: June 2026\n',
                      'external_reviewed: last June\n',
                      f'external_reviewed: {{wikitree: {day(9)}}}\n',
                      f'external_reviewed:\n  WikiTree: {day(9)}\n'):
            with self.subTest(block):
                original = self.path(LOUISA).read_bytes()
                self.put(LOUISA, block)
                before = self.path(LOUISA).read_bytes()
                result = self.set(LOUISA, 'wikitree')
                self.assertEqual(result.data['status'], 'refused', said(result))
                self.assertIn('by hand', said(result))
                self.assertEqual(self.path(LOUISA).read_bytes(), before)
                self.path(LOUISA).write_bytes(original)

    def test_windows_line_endings_are_kept(self) -> None:
        path = self.path(SUSAN)
        path.write_bytes(path.read_bytes().replace(b'\r\n', b'\n').replace(b'\n', b'\r\n'))
        self.set(SUSAN, 'wikitree', value='Cole-1')
        after = path.read_bytes()
        self.assertEqual(after.count(b'\n'), after.count(b'\r\n'))
        self.assertEqual(self.look(SUSAN, 'wikitree'), day(0))

    def test_a_dry_run_shows_the_lines_and_writes_nothing(self) -> None:
        before = self.snapshot()
        result = self.set(SUSAN, 'wikitree', dry_run=True)
        self.assertEqual((result.exit_code, result.data['status']), (0, 'dry-run'))
        self.assertIn(f'+  wikitree: {day(0)}', said(result))
        self.assertEqual(self.snapshot(), before)

    def test_a_merged_record_names_the_survivor(self) -> None:
        self.put(SUSAN, f'status: merged\nmerged_into: {THOMAS}\n')
        result = self.set(SUSAN, 'wikitree')
        self.assertEqual(result.data['status'], 'merged')
        self.assertIn(THOMAS, said(result))


class ExtraPageTests(ArchiveCase):
    """One ancestor with two pages on one site: Thomas's main WikiTree page is
    Hartley-6084, and Hartley-7001 is a second one someone else made."""

    def setUp(self) -> None:
        super().setUp()
        self.looked = f'external_reviewed:\n  wikitree: {day(9)}\n'

    def set_id(self, value: str, pid: str = THOMAS, site: str = 'wikitree', **kw):
        return person.run_set_external_id(self.root, pid, site, value, **kw)

    def pages(self, pid: str = THOMAS) -> tuple:
        meta = self.meta(pid)
        return ((meta.get('external_ids') or {}).get('wikitree'), self.look(pid, 'wikitree'),
                extras_of(meta).get('wikitree'))

    def test_a_second_page_is_added_beside_the_main_one(self) -> None:
        before = self.path(THOMAS).read_text(encoding='utf-8')
        preview = self.set_id('Hartley-7001', duplicate=True, dry_run=True)
        self.assertIn('+    - {id: Hartley-7001}', said(preview))
        self.assertEqual(self.path(THOMAS).read_text(encoding='utf-8'), before)
        self.assertEqual(self.set_id('Hartley-7001', duplicate=True).data['status'], 'ok')
        ancestry = '  ancestry: "382013742308/192837465"\n'
        self.assertEqual(self.path(THOMAS).read_text(encoding='utf-8'), before.replace(
            ancestry, ancestry + 'external_duplicates:\n  wikitree:\n    - {id: Hartley-7001}\n'))
        for again in ('Hartley-7001', 'Hartley-6084'):
            self.assertEqual(self.set_id(again, duplicate=True).data['status'], 'already')

    def test_an_id_added_by_itself_clears_the_look_that_found_no_page(self) -> None:
        self.set(SUSAN, 'wikitree', day=day(2))
        preview = self.set_id('Cole-1', SUSAN, dry_run=True)
        result = self.set_id('Cole-1', SUSAN)
        for shown in (preview, result):
            self.assertIn(f'The look on {day(2)} found no page', said(shown))
        self.assertEqual(self.pages(SUSAN), ('Cole-1', None, None))

    def test_a_log_with_both_keeps_the_day_of_the_row_that_names_the_page(self) -> None:
        rows = (f'{SUSAN},wikitree,,{day(2)}', f'{SUSAN},wikitree,Cole-1,{day(30)}')
        for lines in (rows, rows[::-1]):
            with self.subTest(lines):
                self.setUp()
                result = person.run_set_external_reviewed_from_file(
                    self.root, self.write_rows(*lines))
                self.assertEqual(result.data['skipped'], [lines.index(rows[0]) + 2])
                self.assertEqual(self.pages(SUSAN), ('Cole-1', day(30), None))

    def test_what_he_wrote_beside_a_page_never_moves_or_goes_unsaid(self) -> None:
        note = '{id: Hartley-7001, note: "a cousin, Joan, made it"}'
        self.put(THOMAS, f'external_duplicates:\n  wikitree:\n    - {note}\n')
        before = self.snapshot()
        for kw in ({'value': 'Hartley-7001', 'replace': True},
                   {'value': 'Hartley-6084', 'remove': True}):
            result = self.set_id(**kw)
            self.assertEqual(result.data['status'], 'refused')
            self.assertIn('note: a cousin, Joan, made it', said(result))
            self.assertIn('research notes', said(result))
        self.assertEqual(self.snapshot(), before)
        result = self.set_id('Hartley-7001', remove=True)
        self.assertEqual(result.data['status'], 'ok')
        self.assertIn('goes too: note: a cousin, Joan, made it', said(result))

    def promoted(self, block: str, swap: bool):
        """Make Hartley-7001 the main page, by swapping or by removing the main
        one, with `block` typed under his ids. The record's text before is kept."""
        self.setUp()
        self.put(THOMAS, block)
        self.typed = self.path(THOMAS).read_bytes()
        return (self.set_id('Hartley-7001', replace=True) if swap else
                self.set_id('Hartley-6084', remove=True))

    def test_a_comment_beside_a_page_never_ends_up_beside_another_or_lost(self) -> None:
        head = 'external_duplicates:\n  wikitree:\n'
        row = '    - {id: Hartley-7001}'
        for where, block in {
                'after the row': f'{head}{row}   # Joan made this page\n',
                'above the row': f'{head}    # Joan made this page\n{row}\n',
                'below the row': f'{head}{row}\n      # Joan made this page\n',
                'inside the row': f'{head}    - id: Hartley-7001\n'
                                  f'      # Joan made this page\n      reviewed: {day(9)}\n',
                'on the id': f'{head}    - id: Hartley-7001 # Joan made this page\n',
                'on the last look': f'external_reviewed:\n  wikitree: {day(3)} # Joan made this page\n'
                                    f'{head}{row}\n',
                'under the last look': f'external_reviewed:\n  wikitree: {day(3)}\n'
                                       f'    # Joan made this page\n{head}{row}\n'}.items():
            for swap in (True, False):
                with self.subTest(where, swap=swap):
                    result = self.promoted(block, swap)
                    self.assertEqual((result.exit_code, result.data['status']), (3, 'refused'))
                    self.assertIn('# Joan made this page', said(result))
                    self.assertIn('research notes', said(result))
                    self.assertEqual(self.path(THOMAS).read_bytes(), self.typed)

    def test_a_comment_on_the_main_pages_own_line_stops_it_too(self) -> None:
        for swap, gap in ((True, b'  '), (False, b'  '), (True, b'\n    '), (False, b'\n    ')):
            with self.subTest(swap=swap, gap=gap):
                self.setUp()
                self.set_id('Hartley-7001', duplicate=True)
                path = self.path(THOMAS)
                path.write_bytes(path.read_bytes().replace(
                    b'wikitree: Hartley-6084',
                    b'wikitree: Hartley-6084' + gap + b'# Joan made this page'))
                before = path.read_bytes()
                result = (self.set_id('Hartley-7001', replace=True) if swap else
                          self.set_id('Hartley-6084', remove=True))
                self.assertEqual(result.data['status'], 'refused')
                self.assertIn('beside wikitree page Hartley-6084: # Joan made', said(result))
                self.assertEqual(path.read_bytes(), before)

    def test_a_hash_that_is_no_comment_stops_nothing(self) -> None:
        # Nor does a comment beside another page.
        self.put(SUSAN, 'external_ids:\n  zzsite: "a#1"\n  geni: 6000  # another site\n'
                        'external_duplicates:\n  zzsite:\n'
                        "    - {id: 'https://example.org/p#b#2'}\n"
                        '  geni:\n    - {id: 7000}  # another page\n')
        result = self.set_id('https://example.org/p#b#2', SUSAN, 'zzsite', replace=True)
        self.assertEqual(result.data['status'], 'ok', said(result))
        self.assertEqual(self.meta(SUSAN)['external_ids']['zzsite'], 'https://example.org/p#b#2')
        self.assertEqual(extras_of(self.meta(SUSAN))['zzsite'], [('a#1', None)])
        result = self.set_id('https://example.org/p#b#2', SUSAN, 'zzsite', remove=True)
        self.assertEqual(result.data['status'], 'ok', said(result))
        self.assertEqual(self.meta(SUSAN)['external_ids']['zzsite'], 'a#1')

    def test_a_comment_that_goes_with_a_page_taken_off_is_shown(self) -> None:
        self.put(THOMAS, 'external_duplicates:  # merge these\n  wikitree:\n'
                         '    - {id: Hartley-7001}  # Joan made this page\n'
                         '      # she has the password\n'
                         '    # the nearly empty one\n'
                         '    - {id: Hartley-7002}\n')
        for page, gone, left in (('Hartley-7001', ('# Joan made', '# she has'), b'# the nearly'),
                                 ('Hartley-7002', ('# merge these',), b'')):
            result = self.set_id(page, remove=True)
            self.assertEqual(result.data['status'], 'ok', said(result))
            for words in gone:
                self.assertIn(words, said(result))
                self.assertNotIn(words.encode(), self.path(THOMAS).read_bytes())
            self.assertIn(left, self.path(THOMAS).read_bytes())

    def test_a_page_put_in_place_of_another_leaves_the_old_ones_comments_behind(self) -> None:
        self.put(SUSAN, 'external_ids:\n  geni: 6000  # another site\n'
                        '  # Joan found it\n  wikitree: Cole-1  # Joan made this page\n'
                        '    # she has the password\n  zzsite: "a#1"\n'
                        f'external_reviewed:\n  wikitree: {day(9)}  # nothing new\n'
                        '    # not since May\n')
        path = self.path(SUSAN)
        path.write_bytes(path.read_bytes().replace(b'\r\n', b'\n').replace(b'\n', b'\r\n'))
        before = path.read_bytes()
        gone = ('# Joan found it', '# Joan made this page', '# she has the password',
                '# nothing new', '# not since May')
        preview = self.set_id('Cole-2', SUSAN, replace=True, dry_run=True)
        self.assertEqual(path.read_bytes(), before)
        result = self.set_id('Cole-2', SUSAN, replace=True)
        self.assertEqual(result.data['status'], 'ok', said(result))
        for words in gone:
            self.assertIn(words, said(result))
            self.assertIn(words, said(preview))
        self.assertIn(b'external_ids:\r\n  geni: 6000  # another site\r\n  wikitree: Cole-2\r\n'
                      b'  zzsite: "a#1"\r\n', path.read_bytes())
        self.assertFalse([w for w in gone if w.encode() in path.read_bytes()])

    def test_the_same_page_in_a_fuller_form_keeps_its_comments(self) -> None:
        self.put(SUSAN, 'external_ids:\n  ancestry: "55"  # Joan made this page\n    # in May\n')
        result = self.set_id('10/55', SUSAN, 'ancestry', replace=True)
        self.assertEqual(result.data['status'], 'ok', said(result))
        text = self.path(SUSAN).read_text(encoding='utf-8')
        self.assertIn('10/55', text)
        self.assertIn('  # Joan made this page\n    # in May\n', text)
        self.assertNotIn('Joan', said(result))

    def test_a_comment_that_may_be_about_the_whole_list_stays_and_he_is_told(self) -> None:
        self.put(THOMAS, 'external_duplicates:\n  wikitree:\n    # asked Joan in May\n'
                         '    - {id: Hartley-7001}\n    - {id: Hartley-7002}\n')
        result = self.set_id('Hartley-7001', remove=True)
        self.assertIn('left there', said(result))
        self.assertIn('# asked Joan in May', said(result))
        self.assertIn(b'# asked Joan in May', self.path(THOMAS).read_bytes())
        result = self.set_id('Hartley-7002', remove=True)      # the list goes, and it with it
        self.assertNotIn('left there', said(result))
        self.assertIn('goes too: # asked Joan in May', said(result))
        self.put(SUSAN, 'external_ids:\n  # both from Joan\n  wikitree: Cole-1\n  geni: 6000\n')
        result = self.set_id('Cole-2', SUSAN, replace=True)
        self.assertIn('left there', said(result))
        self.assertIn(b'  # both from Joan', self.path(SUSAN).read_bytes())

    def test_a_field_name_typed_in_quotes_is_edited_in_place(self) -> None:
        for q in ('"', "'"):
            with self.subTest(q):
                self.setUp()
                self.put(SUSAN, f'{q}external_ids{q} :\n  wikitree: Cole-1\n'
                                f'{q}external_reviewed{q}:\n  wikitree: {day(9)}\n')
                self.assertEqual(self.set(SUSAN, 'wikitree', day=day(1)).data['status'], 'ok')
                result = self.set_id('Cole-2', SUSAN, replace=True)
                self.assertEqual(result.data['status'], 'ok', said(result))
                self.assertEqual(self.pages(SUSAN), ('Cole-2', None, None))
                text = self.path(SUSAN).read_text(encoding='utf-8')
                self.assertEqual((text.count('external_ids'), text.count('external_reviewed')), (1, 0))

    def test_capitals_never_make_a_second_page(self) -> None:
        self.set_id('Hartley-7001', duplicate=True)
        self.assertEqual(self.set(THOMAS, 'wikitree', value='hartley-7001', day=day(2))
                         .data['status'], 'ok')
        self.assertEqual(self.set(THOMAS, 'wikitree', value='hartley-6084', day=day(3))
                         .data['status'], 'ok')
        self.assertEqual(self.set_id('hartley-6084').data['status'], 'already')
        self.assertEqual(self.pages(), ('Hartley-6084', day(3), [('Hartley-7001', day(2))]))

    def test_a_page_typed_twice_goes_by_its_exact_id(self) -> None:
        self.put(SUSAN, 'external_ids:\n  geni: AbC\nexternal_duplicates:\n  geni:\n'
                        '    - {id: abc}\n')
        self.assertEqual(self.set_id('AbC', SUSAN, 'geni', remove=True).data['status'], 'refused')
        self.assertEqual(self.set_id('abc', SUSAN, 'geni', remove=True).data['status'], 'ok')
        meta = self.meta(SUSAN)
        self.assertEqual(meta['external_ids'], {'geni': 'AbC'})
        self.assertNotIn('external_duplicates', meta)

    def test_an_ancestry_number_gains_its_tree_and_is_no_second_page(self) -> None:
        for kw in ({}, {'duplicate': True}, {'replace': True}):
            with self.subTest(kw):
                self.setUp()
                self.put(SUSAN, 'external_ids:\n  ancestry: "55"\n'
                                f'external_reviewed:\n  ancestry: {day(4)}\n')
                self.assertEqual(self.set_id('10/55', SUSAN, 'ancestry', **kw).data['status'], 'ok')
                meta = self.meta(SUSAN)
                self.assertEqual(meta['external_ids'], {'ancestry': '10/55'})
                self.assertNotIn('external_duplicates', meta)
                self.assertEqual(self.look(SUSAN, 'ancestry'), day(4))

    def test_no_message_says_none(self) -> None:
        self.put(SUSAN, 'external_duplicates:\n  wikitree:\n    - {id: Cole-2}\n'
                        '    - {id: Cole-3}\n')
        self.put(THOMAS, f'external_reviewed: {{wikitree: {day(9)}}}\n')
        results = [self.set(SUSAN, 'wikitree'), self.set_id('Cole-2', SUSAN, remove=True),
                   self.set_id('Hartley-7001', replace=True)]
        for result in results:
            self.assertNotIn('None', said(result))
        self.assertIn('Cole-2, Cole-3', said(results[0]))
        self.assertIn('delete the wikitree date', said(results[2]))

    def test_a_last_look_he_must_read_stops_a_replace(self) -> None:
        self.put(THOMAS, 'external_reviewed:\n  wikitree: June\n')
        before = self.snapshot()
        result = self.set_id('Hartley-7001', replace=True)
        self.assertEqual(result.data['status'], 'refused')
        self.assertIn('June', said(result))
        self.assertEqual(self.snapshot(), before)

    def test_a_second_page_needs_a_first_and_a_plain_set_names_the_way(self) -> None:
        self.assertIn('without --duplicate', said(self.set_id('Cole-2', SUSAN, duplicate=True)))
        self.assertIn('--duplicate', said(self.set_id('Hartley-7001')))
        self.assertEqual(self.pages(), ('Hartley-6084', None, None))

    def test_a_page_already_extra_on_someone_is_taken_everywhere(self) -> None:
        self.set_id('Hartley-7001', duplicate=True)
        self.set_id('Cole-1', SUSAN)
        before = self.snapshot()
        for result in (self.set_id('Hartley-7001', LOUISA),
                       self.set_id('hartley-7001', SUSAN, duplicate=True),
                       self.set(LOUISA, 'wikitree', value='Hartley-7001'),
                       person.run_set_external_reviewed_from_file(
                           self.root, self.write_rows(f'{LOUISA},wikitree,Hartley-7001,{day(1)}'))):
            self.assertEqual(result.data['status'], 'refused')
            self.assertIn('Thomas Edward Hartley', said(result))
        self.assertEqual(self.snapshot(), before)

    def set(self, pid, site, **kw):
        return person.run_set_external_reviewed(self.root, pid, site, **kw)

    def test_a_record_merged_away_holds_no_page(self) -> None:
        self.put(LOUISA, f'status: merged\nmerged_into: {SUSAN}\n'
                         'external_ids:\n  wikitree: Cole-1\n')
        for chain in (False, True):      # then Susan is merged into Thomas as well
            if chain:
                self.put(SUSAN, f'status: merged\nmerged_into: {THOMAS}\n')
            end = 'Thomas Edward Hartley' if chain else 'Susan Cole'
            for dry_run in (True, False):
                with self.subTest(chain=chain, dry_run=dry_run):
                    result = self.set_id('Cole-1', duplicate=True, dry_run=dry_run)
                    self.assertEqual(result.exit_code, 0, said(result))
                    line = next(m.text for m in result.messages if 'The old record' in m.text)
                    self.assertIn('Louisa May Denton', line)
                    self.assertIn(f'{end}), still mentions wikitree page Cole-1', line)
            self.assertEqual(self.pages()[2], [('Cole-1', None)])
            self.set_id('Cole-1', remove=True)

    def test_a_log_may_name_a_page_a_merged_record_still_mentions(self) -> None:
        self.put(LOUISA, f'status: merged\nmerged_into: {THOMAS}\n'
                         'external_ids:\n  wikitree: Cole-1\n')
        rows = self.write_rows(f'{SUSAN},wikitree,Cole-1,{day(1)}')
        result = person.run_set_external_reviewed_from_file(self.root, rows)
        self.assertEqual(self.pages(SUSAN), ('Cole-1', day(1), None), said(result))
        self.assertIn('still mentions wikitree page Cole-1', said(result))

    def test_a_look_dates_the_page_named_and_no_other(self) -> None:
        self.put(THOMAS, self.looked)
        self.set_id('Hartley-7001', duplicate=True)
        result = self.set(THOMAS, 'wikitree', value='Hartley-7001', day=day(2))
        self.assertIn(f'wikitree page Hartley-7001 last looked at {day(2)}', said(result))
        self.assertEqual(self.pages(), ('Hartley-6084', day(9), [('Hartley-7001', day(2))]))
        self.assertEqual(self.set(THOMAS, 'wikitree', value='Hartley-7001', day=day(5))
                         .data['status'], 'already')
        self.set(THOMAS, 'wikitree', day=day(1))
        self.assertEqual(self.pages(), ('Hartley-6084', day(1), [('Hartley-7001', day(2))]))

    def test_a_log_dates_each_page_on_its_own_and_the_newest_row_wins(self) -> None:
        self.set_id('Hartley-7001', duplicate=True)
        rows = self.write_rows(
            f'{THOMAS},wikitree,Hartley-7001,{day(6)}', f'{THOMAS},wikitree,Hartley-6084,{day(3)}',
            f'{THOMAS},wikitree,Hartley-7001,{day(8)}', f'{THOMAS},wikitree,Hartley-6084,{day(4)}')
        result = person.run_set_external_reviewed_from_file(self.root, rows)
        self.assertEqual(result.data['status'], 'ok', said(result))
        self.assertEqual(self.pages(), ('Hartley-6084', day(3), [('Hartley-7001', day(6))]))

    def test_the_swap_takes_each_page_its_own_last_look(self) -> None:
        self.put(THOMAS, self.looked)
        self.set_id('Hartley-7001', duplicate=True)
        self.assertEqual(self.set_id('Hartley-7001').data['status'], 'needs-replace')
        for main, look, extra in (('Hartley-7001', None, ('Hartley-6084', day(9))),
                                  ('Hartley-6084', day(9), ('Hartley-7001', None))):
            self.assertEqual(self.set_id(main, replace=True).data['status'], 'ok')
            self.assertEqual(self.pages(), (main, look, [extra]))

    def test_an_ancestry_page_made_the_main_one_gains_the_tree_he_names(self) -> None:
        self.put(SUSAN, 'external_ids:\n  ancestry: "10/55"\n'
                        'external_duplicates:\n  ancestry:\n    - {id: "66"}\n')
        self.assertEqual(self.set_id('20/66', SUSAN, 'ancestry', replace=True).data['status'], 'ok')
        meta = self.meta(SUSAN)
        self.assertEqual(meta['external_ids'], {'ancestry': '20/66'})
        self.assertEqual(extras_of(meta), {'ancestry': [('10/55', None)]})

    def test_a_page_put_in_place_of_another_starts_with_no_last_look(self) -> None:
        self.put(THOMAS, self.looked)
        result = self.set_id('Hartley-6085', replace=True)
        self.assertIn(f'{day(9)}, was at Hartley-6084', said(result))
        self.assertEqual(self.pages(), ('Hartley-6085', None, None))

    def test_removing_the_page_that_is_gone_leaves_the_one_the_site_kept(self) -> None:
        self.put(THOMAS, self.looked)
        original = self.path(THOMAS).read_bytes()
        self.set_id('Hartley-7001', duplicate=True)
        both = self.path(THOMAS).read_bytes()
        self.assertEqual(self.set_id('Hartley-7001', remove=True).data['status'], 'ok')
        self.assertEqual(self.path(THOMAS).read_bytes(), original)
        self.path(THOMAS).write_bytes(both)
        result = self.set_id('Hartley-6084', remove=True)      # the site kept the other one
        self.assertIn('The main page is now Hartley-7001', said(result))
        self.assertEqual(self.pages(), ('Hartley-7001', None, None))

    def test_a_removal_that_cannot_be_meant_changes_nothing(self) -> None:
        self.assertIn('the only one', said(self.set_id('Hartley-6084', remove=True)))
        self.assertEqual(self.set_id('Hartley-9', remove=True).exit_code, 1)
        for extra in ('Hartley-7001', 'Hartley-7002'):
            self.set_id(extra, duplicate=True)
        before = self.snapshot()
        result = self.set_id('Hartley-6084', remove=True)
        self.assertEqual(result.data['status'], 'refused')
        self.assertIn('--replace', said(result))
        self.assertEqual(self.snapshot(), before)

    def test_his_own_layout_comments_and_line_endings_stay(self) -> None:
        self.put(THOMAS, 'external_duplicates:   # merge these\n'
                         '    "wikitree":\n'
                         '    # asked the manager in May\n'
                         "    - id: 'Hartley-7001'   # his cousin's\n"
                         '      note: two wives, one wrong\n'
                         f'    - {{id: Hartley-7002, reviewed: {day(9)}}}   # nearly empty\n')
        path = self.path(THOMAS)
        path.write_bytes(path.read_bytes().replace(b'\r\n', b'\n').replace(b'\n', b'\r\n'))
        before = path.read_bytes()
        for page in ('Hartley-7001', 'Hartley-7002'):
            self.assertEqual(self.set(THOMAS, 'wikitree', value=page, day=day(1)).data['status'],
                             'ok')
        after = path.read_bytes()
        self.assertEqual(after, before.replace(
            b'one wrong\r\n', b'one wrong\r\n      reviewed: ' + day(1).encode() + b'\r\n')
            .replace(day(9).encode(), day(1).encode()))
        self.set_id('Hartley-7001', remove=True)
        self.assertEqual(self.pages()[2], [('Hartley-7002', day(1))])
        self.assertIn(b'# asked the manager in May\r\n', path.read_bytes())
        self.assertIn(b'}   # nearly empty\r\n', path.read_bytes())

    def test_a_layout_it_cannot_edit_safely_is_left_alone(self) -> None:
        for block in ('external_duplicates: {wikitree: [{id: Hartley-7001}]}\n',
                      'external_duplicates:\n  wikitree: [{id: Hartley-7001}]\n',
                      'external_duplicates: two of them\n',
                      'external_duplicates:\n  WikiTree:\n    - {id: Hartley-7001}\n'):
            with self.subTest(block):
                self.setUp()
                self.put(THOMAS, block)
                before = self.snapshot()
                result = self.set_id('Hartley-7002', duplicate=True)
                self.assertEqual(result.data['status'], 'refused')
                self.assertIn('by hand', said(result))
                self.assertEqual(self.snapshot(), before)

    def test_the_command_line(self) -> None:
        argv = ('person', 'set-external-id', THOMAS, 'wikitree', 'Hartley-7001')
        for flag in ('--duplicate', '--replace', '--remove'):
            self.assertEqual(run_cli(*argv, flag, '--root', str(self.root))[0], 0, flag)
        self.assertEqual(self.pages(), ('Hartley-6084', None, None))


class CleanupListTests(ArchiveCase):

    def listed(self, *extra: str) -> list[dict]:
        code, out, _err = run_cli('find', '--duplicate-pages', '--json', *extra,
                                  '--root', str(self.root))
        self.assertEqual(code, 0)
        return json.loads(out)

    def setUp(self) -> None:
        super().setUp()
        self.put(THOMAS, 'external_duplicates:\n  wikitree:\n'
                         f'    - {{id: Hartley-7001, reviewed: {day(3)}}}\n')

    def test_each_page_with_its_link_and_last_look(self) -> None:
        self.assertEqual(self.listed('--site', 'WikiTree'), [{
            'id': THOMAS, 'type': 'person', 'label': 'Thomas Edward Hartley', 'site': 'wikitree',
            'pages': [
                {'ext_id': 'Hartley-6084', 'main': True, 'last_looked': None, 'written': None,
                 'url': 'https://www.wikitree.com/wiki/Hartley-6084'},
                {'ext_id': 'Hartley-7001', 'main': False, 'last_looked': day(3), 'written': None,
                 'url': 'https://www.wikitree.com/wiki/Hartley-7001'}]}])
        self.assertEqual(self.listed('--site', 'findagrave'), [])
        _code, out, _err = run_cli('find', '--duplicate-pages', '--root', str(self.root))
        self.assertIn('1 person has more than one page', out)
        self.assertIn('Hartley-6084 (main page)', out)
        self.assertIn('https://www.wikitree.com/wiki/Hartley-7001', out)

    def test_merged_and_set_aside_people_are_left_out(self) -> None:
        text = self.path(THOMAS).read_bytes()
        self.put(THOMAS, f'status: merged\nmerged_into: {LOUISA}\n')
        self.assertEqual(self.listed(), [])
        self.path(THOMAS).write_bytes(text)
        aside = self.root / 'set-aside' / '2026-12-14_hartley'
        aside.mkdir(parents=True)
        shutil.move(self.path(THOMAS), aside)
        self.assertEqual(self.listed(), [])

    def test_different_ancestry_trees_are_no_mistake_but_two_in_one_tree_are(self) -> None:
        self.put(SUSAN, 'external_ids:\n  ancestry: "10/55"\nexternal_duplicates:\n'
                        '  ancestry:\n    - {id: "20/66"}\n')
        self.assertEqual(self.listed('--site', 'ancestry'), [])
        _code, out, _err = run_cli('find', '--duplicate-pages', '--root', str(self.root))
        self.assertIn('1 person with pages in different Ancestry trees', out)
        self.put(LOUISA, 'external_ids:\n  ancestry: "10/77"\nexternal_duplicates:\n'
                         '  ancestry:\n    - {id: "20/66"}\n    - {id: "10/78"}\n')
        found = self.listed('--site', 'ancestry')
        self.assertEqual([[p['ext_id'] for p in x['pages']] for x in found], [['10/77', '10/78']])

    def test_a_number_with_no_tree_is_in_the_owners_own(self) -> None:
        self.put(SUSAN, 'external_ids:\n  ancestry: "55"\nexternal_duplicates:\n'
                        '  ancestry:\n    - {id: "10/66"}\n')
        self.assertEqual(self.listed('--site', 'ancestry'), [])
        config = self.root / 'fha.yaml'
        config.write_text(config.read_text(encoding='utf-8') + '\nsite:\n  ancestry_tree: 10\n',
                          encoding='utf-8')
        found = self.listed('--site', 'ancestry')
        self.assertEqual([[p['ext_id'] for p in x['pages']] for x in found], [['55', '10/66']])

    def test_a_page_typed_without_its_hyphen_is_named(self) -> None:
        self.put(SUSAN, 'external_ids:\n  wikitree: Cole-1\nexternal_duplicates:\n'
                        '  wikitree:\n    {id: Cole-2}\n')
        name = self.path(SUSAN).name
        for argv in (('--duplicate-pages',), ('--not-looked-at-since', day(0))):
            for extra in ((), ('--json',), ('--site', 'wikitree')):
                with self.subTest(argv=argv, extra=extra):
                    code, out, err = run_cli('find', *argv, *extra, '--root', str(self.root))
                    self.assertEqual(code, 1)
                    self.assertIn('WARNING', err)
                    self.assertIn(name, err)
                    self.assertIn('Cole-2', err)
                    self.assertIn('fha lint', err)
                    if '--json' in extra:
                        self.assertIn(THOMAS, {row['id'] for row in json.loads(out)})
            # Another site's list is complete without it.
            code, _out, err = run_cli('find', *argv, '--site', 'ancestry', '--root', str(self.root))
            self.assertEqual((code, err), (0, ''))

    def test_a_page_listed_twice_is_not_missing_from_the_lists(self) -> None:
        self.put(SUSAN, 'external_ids:\n  wikitree: Cole-1\nexternal_duplicates:\n  wikitree:\n'
                        '    - {id: Cole-2}\n    - {id: cole-2}\n    - {id: Cole-1}\n')
        for argv in (('--duplicate-pages',), ('--not-looked-at-since', day(0))):
            code, out, err = run_cli('find', *argv, '--root', str(self.root))
            self.assertEqual((code, err), (0, ''))
            self.assertIn('Cole-2', out)
        self.assertEqual(sum('on this record twice' in p for _s, p, _l in
                             _lib.external_pages(self.meta(SUSAN))[1]), 2)

    def test_a_page_with_a_day_nothing_can_read_is_still_listed(self) -> None:
        self.put(SUSAN, 'external_ids:\n  wikitree: Cole-1\nexternal_duplicates:\n'
                        '  wikitree:\n    - {id: Cole-2, reviewed: last spring}\n')
        code, out, err = run_cli('find', '--duplicate-pages', '--root', str(self.root))
        self.assertEqual((code, err), (0, ''))
        self.assertIn('last spring', out)

    def test_the_list_to_look_at_again_has_a_line_per_page(self) -> None:
        def due(since: str) -> list:
            _code, out, _err = run_cli('find', '--not-looked-at-since', since, '--site', 'wikitree',
                                       '--json', '--root', str(self.root))
            return [(x['ext_id'], x['main'], x['last_looked']) for x in json.loads(out)]
        self.assertEqual(due(day(2)), [('Hartley-6084', True, None),
                                       ('Hartley-7001', False, day(3))])
        self.assertEqual(due(day(3)), [('Hartley-6084', True, None)])
        _code, out, _err = run_cli('find', '--not-looked-at-since', day(2), '--root', str(self.root))
        self.assertIn('wikitree Hartley-7001 (extra page)  last looked at', out)

    def test_options_that_do_not_fit_are_refused(self) -> None:
        for argv in (('--kind', 'person'), ('--site', ' '), ('--limit', '0'),
                     ('--not-looked-at-since', day(1))):
            with self.subTest(argv), contextlib.suppress(SystemExit):
                self.assertEqual(run_cli('find', '--duplicate-pages', *argv,
                                         '--root', str(self.root))[0], 2)


class FromFileTests(ArchiveCase):

    def apply(self, *lines: str, **kw):
        header = kw.pop('header', 'person,site,site_id,date')
        return person.run_set_external_reviewed_from_file(
            self.root, self.write_rows(*lines, header=header), **kw)

    def test_a_log_is_applied_with_one_write_per_person(self) -> None:
        with mock.patch.object(person, 'write_text_exact_atomic',
                               wraps=person.write_text_exact_atomic) as write:
            result = self.apply(
                f'{THOMAS},wikitree,Hartley-6084,{day(9)}',
                f'{THOMAS},familysearch,,{day(4)}',
                '',
                f'{THOMAS},familysearch,KWCD-4PQ,{day(8)}',
                f'{SUSAN},WikiTree,,{day(1)}')
        self.assertEqual(result.data['status'], 'ok', said(result))
        self.assertEqual(write.call_count, 2)
        self.assertEqual(self.look(THOMAS, 'wikitree'), day(9))
        self.assertEqual(self.look(THOMAS, 'familysearch'), day(8))   # its own row's day
        self.assertEqual(self.meta(THOMAS)['external_ids']['familysearch'], 'KWCD-4PQ')
        self.assertEqual(self.look(SUSAN, 'wikitree'), day(1))
        self.assertEqual(self.apply(f'{SUSAN},wikitree,,{day(2)}').data['status'], 'already')

    def test_a_log_applied_again_never_dates_a_page_no_row_names(self) -> None:
        found_none = f'{SUSAN},wikitree,,{day(2)}'
        self.apply(found_none)
        person.run_set_external_id(self.root, SUSAN, 'wikitree', 'Cole-1')
        before = self.snapshot()
        result = self.apply(found_none, f'{SUSAN},wikitree,,{day(1)}')
        self.assertEqual((result.exit_code, result.data['status']), (0, 'already'))
        self.assertEqual(result.data['skipped'], [2, 3])
        self.assertIn('line 2: skipped', said(result))
        self.assertIn('give the page id to date it', said(result))
        self.assertEqual(self.snapshot(), before)
        # A skipped row does not hold up the others, and a second time changes nothing.
        rows = (f'{THOMAS},familysearch,KWCD-4PQ,{day(3)}', f'{THOMAS},familysearch,,{day(1)}',
                f'{THOMAS},wikitree,,{day(1)}', f'{LOUISA},wikitree,,{day(4)}')
        self.assertEqual(self.apply(*rows).data['status'], 'ok')
        self.assertEqual((self.look(THOMAS, 'familysearch'), self.look(THOMAS, 'wikitree'),
                          self.look(LOUISA, 'wikitree')), (day(3), None, day(4)))
        before = self.snapshot()
        self.assertEqual(self.apply(*rows).data['status'], 'already')
        self.assertEqual(self.snapshot(), before)
        # One person at a time, no id still means the main page.
        person.run_set_external_reviewed(self.root, SUSAN, 'wikitree', day=day(2))
        self.assertEqual(self.look(SUSAN, 'wikitree'), day(2))

    def test_columns_may_come_in_any_order_and_the_id_column_may_be_left_out(self) -> None:
        self.apply(f'{day(1)},wikitree,{SUSAN}', header='Date,Site,Person')
        self.assertEqual(self.look(SUSAN, 'wikitree'), day(1))

    def test_every_bad_row_is_named_by_line_and_nothing_is_written(self) -> None:
        before = self.snapshot()
        result = self.apply(
            f'{SUSAN},findagrave,,{day(1)}',                     # line 2, good
            f'{THOMAS},wikitree,Hartley-7,{day(1)}',             # 3, another id on record
            f'p-zzzzzzzzzz,wikitree,,{day(1)}',                  # 4, nobody
            f'{SUSAN},wikitree,,12/3/2026',                      # 5, not year-month-day
            f'{SUSAN},wikitree,,{day(-1)}',                      # 6, still to come
            f'{SUSAN},familysearch,KWCD-4PQ,{day(1)}',           # 7, good on its own
            f'{LOUISA},familysearch,KWCD-4PQ,{day(1)}',          # 8, the same page again
            f'{LOUISA},wikitree,{day(1)}',                       # 9, a column short
            f'{LOUISA},wikitree,https://example.org/A-1,{day(1)}')   # 10, an address
        self.assertEqual((result.exit_code, result.data['status']), (3, 'refused'))
        named = [int(line.split()[1].rstrip(':')) for line in said(result).splitlines()
                 if line.startswith('  line ')]
        self.assertEqual(named, [3, 4, 5, 6, 8, 9, 10])
        self.assertEqual(self.snapshot(), before)

    def test_two_ids_for_one_person_and_site_are_refused(self) -> None:
        result = self.apply(f'{SUSAN},wikitree,Cole-1,{day(2)}', f'{SUSAN},wikitree,Cole-2,{day(1)}')
        self.assertEqual(result.data['status'], 'refused')
        self.assertIn('line 3', said(result))
        self.assertIn('Cole-1', said(result))

    def test_one_page_given_to_two_people_is_refused_whatever_its_capitals(self) -> None:
        before = self.snapshot()
        result = self.apply(f'{SUSAN},wikitree,Cole-1,{day(1)}',
                            f'{LOUISA},wikitree,cole-1,{day(1)}')
        self.assertEqual((result.exit_code, result.data['status']), (3, 'refused'))
        self.assertIn('line 3', said(result))
        self.assertIn('One profile is one person', said(result))
        self.assertEqual(self.snapshot(), before)

    def test_the_ancestry_id_with_its_tree_is_kept_in_either_row_order(self) -> None:
        for ids in (('55', '10/55'), ('10/55', '55')):
            with self.subTest(ids):
                self.setUp()
                result = self.apply(*(f'{SUSAN},ancestry,{i},{day(1)}' for i in ids))
                self.assertEqual(result.data['status'], 'ok')
                self.assertIn('ancestry id 10/55 added', said(result))
                self.assertEqual(self.meta(SUSAN)['external_ids'], {'ancestry': '10/55'})

    def test_a_file_it_cannot_read_is_refused_plainly(self) -> None:
        for rows, header, words in (
                ((), 'person,site,site_id,date', 'nothing under the first line'),
                ((f'{SUSAN},wikitree,,{day(1)}',), 'person,site,siteid,date', 'name the columns'),
                ((f'{SUSAN},wikitree,,{day(1)}',), f'{SUSAN},wikitree,,{day(1)}', 'name the columns'),
                ((f'"{SUSAN},wikitree,,{day(1)}',), 'person,site,site_id,date', 'quote')):
            with self.subTest(words):
                result = self.apply(*rows, header=header)
                self.assertEqual(result.data['status'], 'refused')
                self.assertIn(words, said(result))
        missing = person.run_set_external_reviewed_from_file(self.root, self.root / 'no.csv')
        self.assertIn('there is no file', said(missing))

    def test_a_write_that_fails_part_way_puts_the_first_file_back(self) -> None:
        before = self.snapshot()
        real, calls = person.write_text_exact_atomic, []

        def second_fails(path, text):
            calls.append(path)
            if len(calls) == 2:
                raise OSError('disk full')
            real(path, text)
        with mock.patch.object(person, 'write_text_exact_atomic', second_fails):
            result = self.apply(f'{LOUISA},wikitree,,{day(1)}', f'{SUSAN},wikitree,,{day(1)}')
        self.assertEqual((result.exit_code, result.data['status']), (3, 'refused'))
        self.assertGreater(len(calls), 2)
        self.assertEqual(result.changed, [])
        self.assertEqual(self.snapshot(), before)

    def test_a_record_edited_while_it_asked_is_not_overwritten(self) -> None:
        path = self.path(SUSAN)

        def edit_then_yes(_preview):
            path.write_bytes(path.read_bytes() + b'\nHis own new line.\n')
            return True
        result = self.apply(f'{THOMAS},wikitree,,{day(1)}', f'{SUSAN},wikitree,,{day(1)}',
                            confirm=edit_then_yes)
        self.assertEqual(result.data['status'], 'refused')
        self.assertTrue(path.read_bytes().endswith(b'His own new line.\n'))
        self.assertIsNone(self.look(THOMAS, 'wikitree'))

    def test_the_command_asks_once_and_no_answer_is_a_no(self) -> None:
        rows = str(self.write_rows(f'{SUSAN},wikitree,,{day(1)}'))
        argv = ('person', 'set-external-reviewed', '--from-file', rows, '--root', str(self.root))
        before = self.snapshot()
        for stdin, extra in (('', ()), ('n\n', ()), ('', ('--dry-run',))):
            code, out, _err = run_cli(*argv, *extra, stdin=stdin)
            self.assertEqual(code, 0)
            self.assertIn('Susan Cole', out)
            self.assertEqual(self.snapshot(), before)
        code, out, _err = run_cli(*argv, stdin='y\n')
        self.assertEqual(code, 0)
        self.assertEqual(out.count('last looked at'), 1)
        self.assertEqual(self.look(SUSAN, 'wikitree'), day(1))
        self.write_rows(f'{SUSAN},wikitree,,{day(0)}')
        self.assertEqual(run_cli(*argv, '--yes')[0], 0)
        self.assertEqual(self.look(SUSAN, 'wikitree'), day(0))

    def test_a_file_and_a_person_together_are_refused(self) -> None:
        for argv in ((THOMAS, 'wikitree', '--from-file', 'x.csv'), (THOMAS,), ()):
            code, _out, err = run_cli('person', 'set-external-reviewed', *argv,
                                      '--root', str(self.root))
            self.assertEqual(code, 2)
            self.assertIn('ERROR', err)


class WhomToLookAtAgainTests(ArchiveCase):

    def listed(self, since: str, *extra: str) -> list[tuple[str, str, str | None]]:
        code, out, _err = run_cli('find', '--not-looked-at-since', since, '--json', *extra,
                                  '--root', str(self.root))
        self.assertEqual(code, 0)
        return [(x['id'], x['site'], x['last_looked']) for x in json.loads(out)]

    def setUp(self) -> None:
        super().setUp()
        self.put(SUSAN, f'external_reviewed:\n  wikitree: {day(20)}\n  geni: {day(5)}\n')

    def test_never_first_then_the_oldest_and_the_day_itself_counts_as_since(self) -> None:
        self.assertEqual(self.listed(day(10)), [
            (THOMAS, 'ancestry', None), (THOMAS, 'wikitree', None), (SUSAN, 'wikitree', day(20))])
        self.assertEqual(self.listed(day(20), '--site', 'WikiTree'), [(THOMAS, 'wikitree', None)])
        self.assertEqual(self.listed(day(19), '--site', 'geni'), [])

    def test_merged_and_set_aside_people_are_left_out(self) -> None:
        self.put(SUSAN, f'status: merged\nmerged_into: {LOUISA}\n')
        aside = self.root / 'set-aside' / '2026-12-14_hartley'
        aside.mkdir(parents=True)
        shutil.move(self.path(THOMAS), aside)
        self.assertEqual(self.listed(day(0)), [])

    def test_a_date_that_cannot_be_read_counts_as_never(self) -> None:
        self.put(LOUISA, 'external_reviewed:\n  wikitree: June 2026\n')
        self.assertIn((LOUISA, 'wikitree', None), self.listed(day(10)))

    def test_the_plain_list_names_the_page_and_the_day(self) -> None:
        code, out, _err = run_cli('find', '--not-looked-at-since', day(10), '--root', str(self.root))
        self.assertEqual(code, 0)
        self.assertIn('2 people not looked at', out)
        self.assertIn(f'Thomas Edward Hartley [{THOMAS}]  wikitree Hartley-6084  never', out)
        self.assertIn(f'wikitree (no page on record)  last looked at {day(20)}', out)

    def test_a_misspelt_site_never_reads_as_all_done(self) -> None:
        _code, out, _err = run_cli('find', '--not-looked-at-since', day(10), '--site', 'wikitre',
                                   '--root', str(self.root))
        self.assertNotIn('Nobody to look at', out)
        self.assertIn('Sites on record: ancestry, geni, wikitree', out)

    def test_a_record_it_cannot_read_is_named(self) -> None:
        self.path(LOUISA).write_bytes(b'---\nexternal_ids: [\n---\n')
        code, _out, err = run_cli('find', '--not-looked-at-since', day(10), '--root', str(self.root))
        self.assertEqual(code, 1)
        self.assertIn(self.path(LOUISA).name, err)

    def test_options_that_do_not_fit_are_refused(self) -> None:
        for argv in (('--not-looked-at-since', 'June'), ('--site', 'wikitree'),
                     ('--not-looked-at-since', day(1), '--kind', 'person'),
                     ('--not-looked-at-since', day(1), '--limit', '0')):
            with self.subTest(argv):
                code, _out, err = run_cli('find', *argv, '--root', str(self.root))
                self.assertEqual(code, 2)
                self.assertIn('ERROR', err)


class MergeTests(unittest.TestCase):
    """One page on both records keeps the newer day, whoever had it."""

    def merge(self, survivor: str, merged: str, page: str = 'Hartley-1', **kw):
        """Merge two records with these header lines, the survivor's WikiTree page
        being Hartley-1 and the merged record's `page`."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = merge_fixture.build_archive(Path(tmp.name))
        paths = [next(root.rglob(f'hartley__*_{pid}.md'))
                 for pid in (merge_fixture.SURVIVOR, merge_fixture.MERGED)]
        for path, block in zip(paths, (survivor, merged)):
            text = path.read_text(encoding='utf-8')
            path.write_text(text.replace('created:', block + 'created:', 1)
                            .replace('Hartley-2', page), encoding='utf-8')
        if kw:
            return merge_fixture.run_merge(root, **kw), paths
        result = merge_fixture.run_merge(root)
        self.assertEqual(result['status'], 'ok', said(result))
        tomb = next(root.rglob('MERGED-INTO-*.md'))
        return result, read_record(paths[0])['meta'], read_record(tomb)['meta']

    @staticmethod
    def days(meta: dict) -> dict:
        return {k: str(v) for k, v in (meta.get('external_reviewed') or {}).items()}

    def test_the_newer_day_wins_per_site(self) -> None:
        mine = (f'external_reviewed:\n  wikitree: {day(9)}\n'
                f'  familysearch: {day(2)}  # hints open\n')
        theirs = (f'external_reviewed:\n  wikitree: {day(1)}\n'
                  f'  familysearch: {day(8)}\n  ancestry: {day(7)}\n')
        result, survivor, tomb = self.merge(mine, theirs)
        self.assertEqual(self.days(survivor), {
            'wikitree': day(1), 'familysearch': day(2), 'ancestry': day(7)})
        self.assertNotIn('external_reviewed', tomb)
        self.assertIn('2 newer day(s) last looked at', said(result))

    def test_a_survivor_without_the_field_gains_it(self) -> None:
        _result, survivor, tomb = self.merge('', f'external_reviewed: {{ancestry: {day(7)}}}\n')
        self.assertEqual(self.days(survivor), {'ancestry': day(7)})
        self.assertNotIn('external_reviewed', tomb)

    def test_a_day_that_cannot_be_compared_stays_put_and_is_named(self) -> None:
        for mine, theirs in (('June 2026', day(1)), (day(1), 'June 2026')):
            with self.subTest(mine):
                result, survivor, tomb = self.merge(
                    f'external_reviewed:\n  wikitree: {mine}\n',
                    f'external_reviewed:\n  wikitree: {theirs}\n')
                self.assertEqual(self.days(survivor), {'wikitree': mine})
                self.assertEqual(self.days(tomb), {'wikitree': theirs})
                self.assertIn('external_reviewed: wikitree', said(result))

    def test_words_where_the_survivor_should_list_sites_do_not_stop_the_merge(self) -> None:
        result, survivor, tomb = self.merge(
            'external_reviewed: last June\n',
            f'external_reviewed:\n  wikitree: {day(1)}\n')
        self.assertEqual(survivor['external_reviewed'], 'last June')
        self.assertEqual(self.days(tomb), {'wikitree': day(1)})
        self.assertIn('Each record keeps what it has', said(result))


    def test_two_pages_are_both_kept_each_with_its_own_last_look(self) -> None:
        for mine, theirs in ((day(9), day(1)), (day(1), day(9))):
            with self.subTest(theirs):
                result, survivor, tomb = self.merge(
                    f'external_reviewed: {{wikitree: {mine}}}\n',
                    f'external_reviewed:\n  wikitree: {theirs}\n', page='Hartley-2')
                self.assertEqual(survivor['external_ids']['wikitree'], 'Hartley-1')
                self.assertEqual(self.days(survivor), {'wikitree': mine})
                self.assertEqual(self.extras(survivor), {'wikitree': [('Hartley-2', theirs)]})
                self.assertFalse({'external_ids', 'external_reviewed'} & set(tomb))
                self.assertIn('--duplicate-pages', said(result))

    def test_a_look_that_found_no_page_is_dropped_once_there_is_a_page(self) -> None:
        empty, page = '  familysearch: {}\n', 'external_ids:\n  familysearch: KWCD-4PQ\n'
        look = 'external_reviewed:\n' + empty
        mine = 'external_ids:\n  wikitree: Hartley-1\n'
        for own in (None, day(9)):
            dated = page + (look.format(own) if own else '')
            for survivor, merged in ((look.format(day(1)), dated), (dated, look.format(day(1)))):
                with self.subTest(own=own, survivor=survivor), \
                        mock.patch.object(merge_fixture, 'SURVIVOR_FILE',
                                          merge_fixture.SURVIVOR_FILE.replace(mine, '')), \
                        mock.patch.object(merge_fixture, 'MERGED_FILE',
                                          merge_fixture.MERGED_FILE.replace(
                                              'external_ids:\n  wikitree: Hartley-2\n'
                                              '  ancestry: "1234"\n', '')):
                    result, kept, tomb = self.merge(survivor, merged)
                    self.assertEqual(kept['external_ids'], {'familysearch': 'KWCD-4PQ'})
                    self.assertEqual(self.days(kept), {'familysearch': own} if own else {})
                    self.assertNotIn('external_reviewed', tomb)
                    self.assertIn(f'the look on {day(1)} found no page', said(result))

    def test_the_newer_day_wins_for_one_page_in_other_capitals(self) -> None:
        _result, survivor, _tomb = self.merge(
            f'external_reviewed:\n  wikitree: {day(9)}\n',
            f'external_reviewed:\n  wikitree: {day(1)}\n', page='hartley-1')
        self.assertEqual(survivor['external_ids']['wikitree'], 'Hartley-1')
        self.assertEqual(self.days(survivor), {'wikitree': day(1)})
        self.assertNotIn('external_duplicates', survivor)

    def test_what_he_wrote_beside_a_page_survives_the_merge(self) -> None:
        def extra(*pages: str) -> str:
            return 'external_duplicates:\n  wikitree:\n' + ''.join(
                f'    - {{{p}}}\n' for p in pages)
        _result, survivor, tomb = self.merge(
            extra('id: Hartley-3'), extra('id: Hartley-3, note: "Joan, his cousin"'))
        self.assertEqual(survivor['external_duplicates']['wikitree'],
                         [{'id': 'Hartley-3', 'note': 'Joan, his cousin'}])
        self.assertNotIn('external_duplicates', tomb)
        for mine, theirs in ((extra('id: Hartley-3, note: ask May'),
                              extra('id: Hartley-3, note: ask Joan')),
                             ('', extra('id: Hartley-1, note: ask Joan'))):
            with self.subTest(theirs):
                result, survivor, tomb = self.merge(mine, theirs, page='Hartley-2')
                self.assertNotIn('ask Joan', str(survivor.get('external_duplicates')))
                self.assertIn('ask Joan', str(tomb['external_duplicates']))
                warned = [m.text for m in result.messages if m.level == 'warning']
                self.assertTrue([w for w in warned if 'note: ask Joan' in w], warned)

    def test_a_field_name_typed_in_quotes_is_the_same_field(self) -> None:
        for q in ('"', "'"):
            with self.subTest(q):
                _result, kept, tomb = self.merge(
                    f'{q}external_reviewed{q} :\n  wikitree: {day(9)}\n',
                    f'{q}external_reviewed{q}:\n  wikitree: {day(2)}\n')
                self.assertEqual(self.days(kept), {'wikitree': day(2)})
                self.assertNotIn('external_reviewed', tomb)

    def test_a_comment_a_merge_cannot_carry_is_shown(self) -> None:
        result, _kept, _tomb = self.merge(
            '', 'external_duplicates:\n  wikitree:\n    - {id: Hartley-3}  # Joan made this page\n')
        self.assertIn('# Joan made this page', said(result))

    def test_a_page_never_opened_stays_never_opened(self) -> None:
        _result, survivor, _tomb = self.merge(
            '', f'external_reviewed:\n  wikitree: {day(1)}\n', page='Hartley-2')
        self.assertEqual(self.days(survivor), {})
        self.assertEqual(self.extras(survivor), {'wikitree': [('Hartley-2', day(1))]})

    def test_extra_pages_of_both_fold_together_and_never_repeat_the_main_one(self) -> None:
        mine = (f'external_duplicates:\n  wikitree:\n'
                f'    - {{id: Hartley-2, reviewed: {day(9)}}}  # his cousin made it\n'
                f'    - id: Hartley-3\n')
        theirs = (f'external_reviewed:\n  wikitree: {day(4)}\n'
                  f'external_duplicates:\n  wikitree:\n'
                  f'    - {{id: Hartley-1, reviewed: {day(2)}}}\n'
                  f'    - {{id: Hartley-3, reviewed: {day(3)}}}\n    - {{id: Hartley-4}}\n')
        _result, survivor, tomb = self.merge(mine, theirs, page='Hartley-2')
        self.assertEqual(survivor['external_ids']['wikitree'], 'Hartley-1')
        self.assertEqual(self.days(survivor), {'wikitree': day(2)})
        self.assertEqual(self.extras(survivor), {'wikitree': [
            ('Hartley-2', day(4)), ('Hartley-3', day(3)), ('Hartley-4', None)]})
        self.assertNotIn('external_duplicates', tomb)

    def test_the_dry_run_shows_what_the_merge_writes(self) -> None:
        theirs = f'external_reviewed:\n  wikitree: {day(1)}\n'
        dry, paths = self.merge('', theirs, page='Hartley-2', dry_run=True)
        self.assertNotIn('external_duplicates', paths[0].read_text(encoding='utf-8'))
        shown = said(dry)
        self.assertIn(f'+    - {{id: Hartley-2, reviewed: {day(1)}}}', shown)
        self.assertIn('Each keeps its own last look', shown)

    def test_two_ancestry_people_are_two_pages_and_one_written_two_ways_is_one(self) -> None:
        swap = 'external_duplicates:\n  ancestry:\n    - {id: "10/55"}\n'
        _result, survivor, _tomb = self.merge(swap, '')      # the merged record has 1234
        self.assertEqual(survivor['external_ids']['ancestry'], '1234')
        self.assertEqual(self.extras(survivor), {'ancestry': [('10/55', None)]})
        _result, survivor, _tomb = self.merge(
            'external_duplicates:\n  ancestry:\n    - {id: "10/1234"}\n', '')
        self.assertNotIn('ancestry', survivor['external_ids'])
        self.assertEqual(self.extras(survivor), {'ancestry': [('10/1234', None)]})

    def test_a_list_that_cannot_take_the_page_leaves_it_on_the_merged_record(self) -> None:
        result, survivor, tomb = self.merge(
            'external_duplicates: two of them\n', '', page='Hartley-2')
        self.assertEqual(survivor['external_duplicates'], 'two of them')
        self.assertEqual(tomb['external_ids'], {'wikitree': 'Hartley-2'})
        self.assertIn('Hartley-2', said(result))

    @staticmethod
    def extras(meta: dict) -> dict:
        return extras_of(meta)


class LintTests(ArchiveCase):

    def findings(self, field: str = 'external_reviewed') -> list[str]:
        found, _registry = lint._run_lint_core(self.root, {})
        return [f'{f.code} {f.message}' for f in found if field in f.message]

    def test_extra_pages_are_checked_too(self) -> None:
        self.put(SUSAN, 'external_ids:\n  wikitree: Cole-1\nexternal_duplicates:\n  wikitree:\n'
                        f'    - {{id: Cole-2, reviewed: {day(1)}}}\n    - {{id: Cole-3}}\n')
        self.assertEqual(self.findings('external_duplicates'), [])
        self.put(LOUISA, 'external_ids:\n  wikitree: Denton-1\nexternal_duplicates:\n'
                         '  geni: 600\n  wikitree:\n    - Denton-2\n    - {id: Denton-1}\n'
                         f'    - {{id: Denton-3, reviewed: {day(-400)}}}\n')
        self.put(THOMAS, 'external_duplicates: two of them\n')
        found = self.findings('external_duplicates')
        self.assertEqual(len(found), 5, found)
        self.assertTrue(all(f.startswith('W109') for f in found), found)

    def test_a_good_block_is_quiet(self) -> None:
        self.put(SUSAN, f"external_reviewed:\n  wikitree: {day(0)}\n  geni: '{day(3)}'\n")
        self.assertEqual(self.findings(), [])

    def test_one_site_under_two_spellings_is_named(self) -> None:
        self.put(SUSAN, 'external_ids:\n  WikiTree: Cole-1\n  wikitree: Cole-2\n')
        found = self.findings('WikiTree and wikitree')
        self.assertEqual(len(found), 1, found)
        self.assertTrue(found[0].startswith('W109'))

    def test_a_date_nothing_can_compare_is_one_plain_line_each(self) -> None:
        self.put(SUSAN, f'external_reviewed:\n  wikitree: June 2026\n  geni: {day(-400)}\n')
        self.put(LOUISA, 'external_reviewed: last June\n')
        found = self.findings()
        self.assertEqual(len(found), 3, found)
        self.assertTrue(all(f.startswith('W109') for f in found), found)
        self.assertEqual(len([f for f in found if 'year-month-day' in f]), 2, found)


class NothingLeavesTheArchiveTests(unittest.TestCase):
    """The days he looked at other sites are his research notes (SPEC A.7)."""

    def test_no_packet_carries_them_however_the_field_name_is_typed(self) -> None:
        for typed in ('"{}":', "'{}':", '{} :', '"{}" :'):
            with self.subTest(typed), tempfile.TemporaryDirectory() as tmp:
                root, out = Path(tmp) / 'archive', Path(tmp) / 'out'
                out.mkdir()
                shutil.copytree(REPO / 'example-archive', root,
                                ignore=shutil.ignore_patterns('generated', '.cache'))
                path = next((root / 'people').rglob(f'hartley__thomas_edward_{THOMAS}.md'))
                text = path.read_bytes().decode('utf-8').replace('\r\n', '\n')
                path.write_bytes(text.replace(
                    '\ntier:', f"\n{typed.format('external_reviewed')}\n  zzsite: 2019-04-17\n"
                    f"{typed.format('external_duplicates')}\n  wikitree:\n"
                    '    - {id: Hartley-70017, note: ask Joan}\ntier:', 1).encode('utf-8'))
                self.assertEqual(run_cli('index', '--root', str(root))[0], 0)
                code, words, err = run_cli('packet', THOMAS, '--no-photos', '-o', str(out / 'packet'),
                                           '--root', str(root))
                self.assertIn(code, (0, 1), (words, err))
                zips = list(out.rglob('*.zip'))
                self.assertTrue(zips)
                data = [p.read_bytes() for p in out.rglob('*') if p.is_file() and p not in zips]
                for archive in zips:
                    with zipfile.ZipFile(archive) as z:
                        data += [z.read(n) for n in z.namelist()]
                self.assertEqual(sum(f'id: {THOMAS}'.encode() in d.lower() for d in data), 2)
                for word in (b'external_reviewed', b'external_duplicates', b'zzsite', b'2019-04-17',
                             b'Hartley-70017', b'ask Joan'):
                    self.assertFalse([d for d in data if word in d], word)

    def test_no_site_packet_gedcom_or_wikitree_carries_them(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root, out = Path(tmp.name) / 'archive', Path(tmp.name) / 'out'
        out.mkdir()
        shutil.copytree(REPO / 'example-archive', root,
                        ignore=shutil.ignore_patterns('generated', '.cache'))
        # One known site and one nothing else mentions, both on an unusual day.
        for site in ('wikitree', 'zzsite'):
            result = person.run_set_external_reviewed(root, THOMAS, site, day='2019-04-17')
            self.assertEqual(result.data['status'], 'ok')
        result = person.run_set_external_id(
            root, THOMAS, 'wikitree', 'Hartley-70017', duplicate=True)
        self.assertEqual(result.data['status'], 'ok')
        for argv in (('index',),
                     ('site', '--full', '--out', str(out / 'site')),
                     ('site', '--full', '--linked', '--out', str(out / 'linked')),
                     ('packet', THOMAS, '--include-research', '--no-photos', '-o', str(out / 'packet')),
                     ('gedcom', '--all', '--out', str(out / 'tree.ged')),
                     ('wikitree', THOMAS, '--out', str(out / 'wikitree.txt'))):
            code, said_, err = run_cli(*argv, '--root', str(root))
            self.assertIn(code, (0, 1), (argv, said_, err))
        for archive in out.rglob('*.zip'):
            zipfile.ZipFile(archive).extractall(out / f'{archive.stem}-unzipped')
        texts = {p: p.read_bytes() for p in out.rglob('*') if p.is_file() and p.suffix != '.zip'}
        names = {p.name for p in texts}
        self.assertIn('tree.ged', names)
        self.assertIn('wikitree.txt', names)
        self.assertTrue([n for n in names if n.endswith(f'{THOMAS}.md')], 'no profile in the packet')
        self.assertTrue((out / 'site' / 'index.html').exists())
        leaks = [f'{p.relative_to(out)}: {word.decode()}' for p, data in texts.items()
                 for word in (b'external_reviewed', b'zzsite', b'2019-04-17', b'17 April 2019',
                              b'external_duplicates', b'Hartley-70017')
                 if word in data]
        self.assertEqual(leaks, [])


if __name__ == '__main__':
    unittest.main()
