"""
test_source_set.py - `fha source set`: correcting a source's date, type,
citation, repository, people and web links without opening the record
(SPEC §14, TOOLING §3d).

Covers:
  * each field written alone and all of them in one write, with every other
    byte of the record kept (comments, CRLF, the claims, the notes);
  * the `fha undo` it prints gives back every file as it was, with what no set
    of flags could write: a link's date and note, a comment, a name he chose;
  * `--type` moves the record and its own documents, and moves nothing that is
    a photo, shared, or filed by hand; a taken place or a failed move leaves
    everything as it was;
  * odd values are written and warned about, never refused;
  * someone the list names (`[[Caleb Hartley]]`) or lists by a merged record's
    id is the person `fha index` reads there;
  * `set-title` says when the citation still quotes the old title, and an old
    title that starts with a dash comes back.

Run: py -3.14 -m pytest tests/test_source_set.py -q
"""

import io
import re
import shlex
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import fha  # noqa: E402
import reorganize  # noqa: E402
import source  # noqa: E402
from _lib import EXIT_CLEAN, EXIT_FAILURE, parse_frontmatter_strict  # noqa: E402

THOMAS = 'p-de957bcda1'
CALEB = 'p-075114a0f8'
SID = 's-2b3c4d5e6f'
OTHER = 's-7q2x9c4m1k'

RECORD = f'''---
id: {SID}
title: 1880 census, Fairview
source_type: other   # not sure yet
source_date: 1880
repository: Kansas State Archives
citation: >
  1880 census, Fairview, Breton County,
  page 12.
people:
  - "[[{THOMAS}|Thomas Edward Hartley]]"   # head of household
  # his father, on the next line
  - "[[{CALEB}|Caleb Hartley]]"
external_links:
  - url: https://example.org/record/12
    accessed: 2026-01-05
files:
  - file: documents/other/census_{SID}.jpg
    is_primary: true
created: 2026-02-01
---

## Claims
```yaml
- value: Thomas in Fairview   # kept
  id: c-1111111111
  type: residence
  persons: ["[[{THOMAS}|Thomas Edward Hartley]]"]
  status: suggested
```

## Notes

A note.
'''


class _Base(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.write('fha.yaml', 'roots:\n  documents: documents\n  photos: photos\n')
        for pid, name in ((THOMAS, 'Thomas Edward Hartley'), (CALEB, 'Caleb Hartley'),
                          ('p-a1b2c3d4e5', 'Margaret Cole')):
            self.write(f'people/stubs/{name.split()[-1].lower()}__{name.split()[0].lower()}_{pid}.md',
                       f'---\nid: {pid}\nname: {name}\ntier: stub\nliving: false\n---\n')
        self.src = self.write(f'sources/other/census_{SID}.md', RECORD)
        self.scan = self.write(f'documents/other/census_{SID}.jpg', 'scan')

    def write(self, rel: str, text: str) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode('utf-8'))
        return path

    def fha(self, *argv: str) -> tuple[int, str]:
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            code = fha.main([*argv[:2], '--root', str(self.root), *argv[2:]])
        return code, out.getvalue()

    def set(self, *argv: str) -> tuple[int, str]:
        self.before = self.tree()
        return self.fha('source', 'set', SID, *argv)

    def run_undo(self, said: str) -> None:
        """Run the undo command as it was printed."""
        line = next(ln for ln in said.splitlines() if ln.startswith('To undo: '))
        words = shlex.split(re.sub(r'^To undo: \S*fha ', '', line))
        code, again = self.fha(*words, *['--yes'] * (words[0] == 'undo'))
        self.assertEqual(code, EXIT_CLEAN, again)

    def undo(self, said: str) -> None:
        """And after `fha source set` every file is as it was."""
        self.run_undo(said)
        self.assertEqual(self.tree(), self.before)

    def tree(self) -> dict[str, bytes]:
        return {p.relative_to(self.root).as_posix(): p.read_bytes()
                for p in self.root.rglob('*') if p.is_file() and '.cache' not in p.parts}

    def meta(self, path: Path | None = None) -> dict:
        return parse_frontmatter_strict((path or self.src).read_text(encoding='utf-8'))


class FieldsTests(_Base):
    def test_one_value_changes_and_nothing_else_does(self) -> None:
        for argv, old, new in (
            (('--date', 'about 1885'), 'source_date: 1880\n', 'source_date: 1885~\n'),
            (('--date', '15 June 1880'), 'source_date: 1880\n', "source_date: '1880-06-15'\n"),
            (('--repository', 'Breton County Clerk: vault #2'),
             'repository: Kansas State Archives\n', "repository: 'Breton County Clerk: vault #2'\n"),
            (('--citation', 'A new citation: page 13.'),
             'citation: >\n  1880 census, Fairview, Breton County,\n  page 12.\n',
             'citation: >\n  A new citation: page 13.\n'),
        ):
            with self.subTest(argv=argv):
                self.src.write_bytes(RECORD.encode())
                code, said = self.set(*argv)
                self.assertEqual(code, EXIT_CLEAN, said)
                got = self.src.read_text(encoding='utf-8').replace('"Breton County Clerk: vault #2"',
                                                                   "'Breton County Clerk: vault #2'")
                self.assertEqual(got, RECORD.replace(old, new))
                self.undo(said)

    def test_people_come_and_go_and_the_comments_stay(self) -> None:
        code, said = self.set('--add-person', 'p-a1b2c3d4e5', '--remove-person', CALEB)
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertEqual(self.src.read_text(encoding='utf-8'), RECORD.replace(
            f'  - "[[{CALEB}|Caleb Hartley]]"\n', '  - "[[p-a1b2c3d4e5|Margaret Cole]]"\n'))
        self.undo(said)

    def test_the_last_person_leaves_an_empty_list_and_an_empty_list_fills(self) -> None:
        code, said = self.set('--remove-person', f'{THOMAS},{CALEB}')
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertEqual(self.meta()['people'], [])
        self.assertIn('1 claim(s) on this source still name them', said)
        self.undo(said)

    def test_a_one_line_list_is_edited_too(self) -> None:
        head = RECORD[:RECORD.index('people:')] + f'people: ["[[{THOMAS}|Thomas: a \'k\']]", "[[{CALEB}]]"]\n'
        self.src.write_bytes((head + RECORD[RECORD.index('external_links:'):]).encode())
        code, said = self.set('--remove-person', CALEB, '--add-person', 'p-a1b2c3d4e5')
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertEqual(self.meta()['people'],
                         [f"[[{THOMAS}|Thomas: a 'k']]", '[[p-a1b2c3d4e5|Margaret Cole]]'])

    def test_web_links(self) -> None:
        url = 'https://example.org/view?id=4&db=7'
        code, said = self.set('--add-link', url)
        self.assertEqual(code, EXIT_CLEAN, said)
        links = self.meta()['external_links']
        self.assertEqual([link['url'] for link in links], ['https://example.org/record/12', url])
        self.assertTrue(str(links[1]['accessed']))
        code, said = self.set('--remove-link', url)
        self.assertEqual(self.src.read_bytes(), RECORD.encode())
        code, said = self.set('--remove-link', 'https://example.org/record/12')
        self.assertNotIn('external_links', self.meta())
        code, said = self.set('--add-link', 'example.org/x')
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertIn('does not look like a web address', said)

    def test_the_undo_it_prints_is_for_this_change_whatever_came_later(self) -> None:
        _code, said = self.set('--date', '1881')
        code, later = self.fha('person', 'set-sex', THOMAS, 'M')
        self.assertEqual(code, EXIT_CLEAN, later)
        self.run_undo(said)
        self.assertEqual(self.src.read_bytes(), RECORD.encode())
        self.assertNotEqual(self.tree(), self.before)       # what came later stays

    def test_a_blank_field_is_filled_and_the_undo_empties_it(self) -> None:
        self.src.write_bytes(RECORD.replace('source_date: 1880\n', '').encode())
        code, said = self.set('--date', '1880-06')
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertEqual(self.src.read_text(encoding='utf-8'),
                         RECORD.replace('source_date: 1880\n', 'source_date: 1880-06\n'))
        self.undo(said)

    def test_everything_at_once_in_one_write_with_windows_line_endings(self) -> None:
        self.src.write_bytes(RECORD.replace('\n', '\r\n').encode())
        with mock.patch.object(source, 'write_text_exact_atomic',
                               side_effect=source.write_text_exact_atomic) as wrote:
            code, said = self.set('--date', '1881', '--citation', 'New.', '--repository', 'A clerk',
                                  '--add-person', 'p-a1b2c3d4e5', '--add-link', 'https://example.org/2')
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertEqual(wrote.call_count, 1)
        raw = self.src.read_bytes()
        self.assertNotIn(b'\n', raw.replace(b'\r\n', b''))
        self.assertIn('value: Thomas in Fairview   # kept', raw.decode())
        self.undo(said)

    def test_what_nothing_could_read_is_refused(self) -> None:
        for argv in ((), ('--date', 'when the war ended'), ('--type', 'certificate'),
                     ('--add-person', 'p-0000000000'), ('--add-person', 'Thomas'),
                     ('--citation', ' '), ('--clear', 'title'), ('--add-link', 'two words'),
                     ('--date', '1880', '--clear', 'date')):
            with self.subTest(argv=argv):
                code, _said = self.set(*argv)
                self.assertEqual(code, EXIT_FAILURE)
                self.assertEqual(self.src.read_bytes(), RECORD.encode())

    def test_a_quoted_value_that_runs_on_at_the_margin_is_refused(self) -> None:
        text = RECORD.replace(RECORD[RECORD.index('citation:'):RECORD.index('people:')],
                              'citation: "1880 census,   # 4\nFairview"\n')
        self.src.write_bytes(text.encode())
        self.assertEqual(self.meta()['citation'], '1880 census,   # 4 Fairview')
        for argv in (('--citation', 'Page 13.'), ('--clear', 'citation')):
            with self.subTest(argv=argv):
                code, said = self.set(*argv)
                self.assertEqual(code, EXIT_FAILURE)
                self.assertIn('Nothing was written', said)
                self.assertEqual(self.src.read_text(encoding='utf-8'), text)

    def test_already_so(self) -> None:
        code, said = self.set('--date', '1880', '--type', 'other', '--add-person', THOMAS)
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertIn('Nothing to change', said)
        self.assertEqual(self.src.read_bytes(), RECORD.encode())

    def test_a_future_date_is_written_with_a_warning(self) -> None:
        code, said = self.set('--date', '2880')
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertIn('still to come', said)
        self.assertEqual(str(self.meta()['source_date']), '2880')


class ListedByNameTests(_Base):
    """The people list may name people instead of giving their p-ids."""

    def listing(self, entry: str) -> str:
        text = RECORD.replace(f'"[[{CALEB}|Caleb Hartley]]"', entry)
        self.src.write_bytes(text.encode())
        return text

    def test_someone_listed_by_name_is_taken_off_and_comes_back(self) -> None:
        for entry in ('"[[Caleb Hartley]]"', '[[Caleb Hartley]]', 'Caleb Hartley',
                      f'"[[hartley__caleb_{CALEB}|Caleb Hartley]]"'):
            with self.subTest(entry=entry):
                text = self.listing(entry)
                code, said = self.set('--remove-person', CALEB)
                self.assertEqual(code, EXIT_CLEAN, said)
                self.assertEqual(self.src.read_text(encoding='utf-8'),
                                 text.replace(f'  - {entry}\n', ''))
                self.assertIn(f'people taken off: Caleb Hartley ({CALEB})', said)
                self.undo(said)

    def test_someone_listed_by_name_is_not_added_twice(self) -> None:
        text = self.listing('"[[Caleb Hartley]]"')
        code, said = self.set('--add-person', CALEB)
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertIn(f'Caleb Hartley ({CALEB}) is already on', said)
        self.assertEqual(self.src.read_text(encoding='utf-8'), text)

    def test_a_one_line_list_of_names(self) -> None:
        head = RECORD[:RECORD.index('people:')] + 'people: [[Caleb Hartley]]\n'
        self.src.write_bytes((head + RECORD[RECORD.index('external_links:'):]).encode())
        code, said = self.set('--add-person', THOMAS)
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertEqual(self.meta()['people'],
                         ['[[Caleb Hartley]]', f'[[{THOMAS}|Thomas Edward Hartley]]'])
        code, said = self.set('--remove-person', CALEB)
        self.assertEqual(self.meta()['people'], [f'[[{THOMAS}|Thomas Edward Hartley]]'])

    def test_claims_that_name_them_by_name_are_counted(self) -> None:
        self.src.write_bytes(RECORD.replace(
            f'persons: ["[[{THOMAS}|Thomas Edward Hartley]]"]', 'persons: ["[[Caleb Hartley]]"]').encode())
        _code, said = self.set('--remove-person', CALEB)
        self.assertIn('1 claim(s) on this source still name them', said)

    def test_a_merged_record_counts_as_the_person_it_went_into(self) -> None:
        gone = 'p-b1c2d3e4f5'
        self.write(f'people/stubs/hartley__cal_{gone}.md',
                   f'---\nid: {gone}\nname: Cal Hartley\nstatus: merged\nmerged_into: {CALEB}\n---\n')
        text = self.listing(f'"[[{gone}|Cal Hartley]]"')
        _code, said = self.set('--add-person', CALEB)
        self.assertIn('is already on', said)
        self.assertEqual(self.src.read_text(encoding='utf-8'), text)
        code, said = self.set('--remove-person', gone, '--add-person', CALEB)
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertEqual(self.src.read_bytes(), RECORD.encode())
        self.undo(said)
        code, said = self.set('--remove-person', CALEB)
        self.assertEqual(self.meta()['people'], [f'[[{THOMAS}|Thomas Edward Hartley]]'])

    def test_a_name_two_people_have_is_left_and_named(self) -> None:
        self.write('people/stubs/hartley__caleb_p-b1c2d3e4f5.md',
                   '---\nid: p-b1c2d3e4f5\nname: Caleb Hartley\ntier: stub\nliving: false\n---\n')
        text = self.listing('"[[Caleb Hartley]]"')
        code, said = self.set('--remove-person', CALEB)
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertIn('is not on the people list', said)
        self.assertIn('lists Caleb Hartley by name', said)
        self.assertEqual(self.src.read_text(encoding='utf-8'), text)


class HisOwnWordsTests(_Base):
    """What he wrote beside a value goes with it only when it has to, is seen
    in the preview, and comes back with the undo."""

    def test_what_no_flag_could_write_comes_back(self) -> None:
        for old, new, argv in (
            ('accessed: 2026-01-05\n', 'accessed: 2026-01-05\n    note: Image 14 of 30\n',
             ('--remove-link', 'https://example.org/record/12')),
            ('# head of household', '# head of household', ('--remove-person', THOMAS)),
            ('Kansas State Archives', 'Kansas State Archives   # box #4', ('--clear', 'repository')),
            ('Caleb Hartley]]', 'Grandpa Cal]]', ('--remove-person', CALEB)),
            ('source_date: 1880', 'source_date: when the war ended', ('--date', '1865')),
            ('source_type: other   # not sure yet', 'source_type: certificate', ('--type', 'census')),
            ('Kansas State Archives', '-unknown-', ('--repository', 'A clerk')),
        ):
            with self.subTest(argv=argv):
                self.src.write_bytes(RECORD.replace(old, new, 1).encode())
                before = self.tree()
                _code, preview = self.set(*argv, '--dry-run')
                self.assertEqual(self.tree(), before)
                self.assertIn(new.strip().splitlines()[-1].strip(), preview)
                code, said = self.set(*argv)
                self.assertEqual(code, EXIT_CLEAN, said)
                self.undo(said)

    def test_a_comment_above_the_next_person_stays(self) -> None:
        self.set('--remove-person', THOMAS)
        self.assertIn('# his father, on the next line', self.src.read_text(encoding='utf-8'))

    def test_comments_that_can_stay_do(self) -> None:
        for old, new, argv in (
            ('people:\n', 'people:   # both are on page 12\n',
             ('--remove-person', f'{THOMAS},{CALEB}')),
            (RECORD[RECORD.index('people:'):RECORD.index('external_links:')],
             f'people: ["[[{CALEB}]]"]   # both are on page 12\n', ('--add-person', THOMAS)),
            (RECORD[RECORD.index('citation:'):RECORD.index('people:')],
             'citation: Page 12.   # both are on page 12\n', ('--citation', 'Page 13.')),
            ('citation: >\n', 'citation: >   # both are on page 12\n', ('--citation', 'Page 13.')),
        ):
            with self.subTest(argv=argv):
                self.src.write_bytes(RECORD.replace(old, new).encode())
                code, said = self.set(*argv)
                self.assertEqual(code, EXIT_CLEAN, said)
                self.assertEqual(self.src.read_text(encoding='utf-8').count('# both are on page 12'), 1)


class TypeTests(_Base):
    def test_the_record_and_its_scan_move_and_the_undo_brings_them_back(self) -> None:
        code, said = self.set('--type', 'census', '--dry-run')
        self.assertEqual(self.tree(), self.before)
        self.assertIn(f'Would move documents/other/census_{SID}.jpg -> documents/census/', said)
        code, said = self.set('--type', 'census')
        self.assertEqual(code, EXIT_CLEAN, said)
        moved = self.root / f'sources/census/census_{SID}.md'
        self.assertEqual(moved.read_text(encoding='utf-8'), RECORD.replace(
            'source_type: other ', 'source_type: census ').replace('documents/other/', 'documents/census/'))
        self.assertTrue((self.root / f'documents/census/census_{SID}.jpg').is_file())
        self.assertFalse(self.src.exists() or self.scan.exists())
        self.undo(said)

    def test_a_sources_own_folder_moves_whole(self) -> None:
        old = f'documents/other/census_{SID}'
        for page in ('1', '2'):
            self.write(f'{old}/page-{page}_{SID}.jpg', page)
        self.src.write_bytes(RECORD.replace(
            'created:', ''.join(f'  - file: {old}/page-{p}_{SID}.jpg\n' for p in '12') + 'created:').encode())
        code, said = self.set('--type', 'census')
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertTrue((self.root / f'documents/census/census_{SID}/page-2_{SID}.jpg').is_file())
        self.assertFalse((self.root / old).exists())
        self.undo(said)

    def test_photos_shared_files_and_hand_made_folders_stay(self) -> None:
        stay = ['photos/1880s/Farm.jpg', f'documents/other/shared_{SID}.pdf',
                f'documents/mine/deed_{SID}.pdf']
        for rel in stay:
            self.write(rel, rel)
        self.src.write_bytes(RECORD.replace(
            'created:', ''.join(f'  - file: {rel}\n' for rel in stay) + 'created:').encode())
        self.write(f'sources/other/kit_{OTHER}.md',
                   f'---\nid: {OTHER}\ntitle: Kit\nsource_type: other\nfiles:\n  - file: {stay[1]}\n---\n')
        code, said = self.set('--type', 'census')
        self.assertEqual(code, EXIT_CLEAN, said)
        for rel in stay:
            self.assertTrue((self.root / rel).is_file(), rel)
        self.assertTrue((self.root / f'documents/census/census_{SID}.jpg').is_file())

    def test_a_record_kept_in_a_folder_of_its_own_stays_there(self) -> None:
        kept = self.write(f'sources/hartley/census_{SID}.md', RECORD)
        self.src.unlink()
        code, said = self.set('--type', 'census')
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertEqual(self.meta(kept)['source_type'], 'census')

    def test_nothing_is_overwritten(self) -> None:
        for rel in (f'documents/census/census_{SID}.jpg', f'sources/census/census_{SID}.md'):
            with self.subTest(rel=rel):
                taken = self.write(rel, 'something else, with no id line')
                before = self.tree()
                code, said = self.set('--type', 'census')
                self.assertNotEqual(code, EXIT_CLEAN)
                self.assertEqual(self.tree(), before)
                taken.unlink()

    def test_a_failed_write_puts_the_scan_back(self) -> None:
        before = self.tree()
        with mock.patch.object(source, 'write_text_exact_atomic', side_effect=OSError('disk full')):
            code, said = self.set('--type', 'census')
        self.assertEqual(code, EXIT_FAILURE)
        self.assertIn('everything was put back', said)
        self.assertEqual(self.tree(), before)
        self.assertFalse((self.root / 'documents/census').exists())

    def test_a_scan_that_may_be_half_written_stays_beside_its_whole_copy(self) -> None:
        # The other file may be the only whole picture, and a move would part the two.
        self.scan.with_name(self.scan.name + '_exiftool_tmp').write_bytes(b'the whole new scan')
        before = self.tree()
        code, said = self.set('--type', 'census')
        self.assertEqual(code, EXIT_FAILURE, said)
        self.assertIn('may be the only whole copy', said)
        self.assertEqual(self.tree(), before)

    def test_a_scan_on_an_unplugged_drive_is_named(self) -> None:
        self.scan.unlink()
        code, said = self.set('--type', 'census')
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertIn('Not found, so not moved', said)
        # The drive is back: the command it names moves the scan, not only previews it.
        self.write(f'documents/other/census_{SID}.jpg', 'scan')
        words = re.search(r'`fha (reorganize[^`]*)`', said)[1].split()
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            reorganize._standalone_main(['--root', str(self.root), *words[1:], '--yes'])
        self.assertTrue((self.root / f'documents/census/census_{SID}.jpg').is_file(), said)

    def test_a_record_called_dna_is_kept_out_of_what_he_shares(self) -> None:
        # Filing a DNA result marks it (SPEC §8.5.5); so does saying later that it is one.
        for before, after, says in (
                ('', 'dna', True), ('restricted: false\n', 'dna', True), ('restricted: true\n', 'dna', True),
                ('restricted: dna\n', 'dna', False), ('restricted: by-request\n', 'by-request', False)):
            with self.subTest(before=before):
                self.src.write_bytes(RECORD.replace('external_links:', before + 'external_links:').encode())
                code, preview = self.set('--type', 'dna', '--dry-run')
                self.assertEqual(code, EXIT_CLEAN, preview)
                self.assertEqual('restricted: ' in preview.replace('\n restricted:', '\n '), says, preview)
                code, said = self.set('--type', 'dna')
                self.assertEqual(code, EXIT_CLEAN, said)
                moved = self.root / f'sources/dna/census_{SID}.md'
                self.assertEqual(self.meta(moved)['restricted'], after)
                self.assertEqual('restricted: ' in said, says, said)
                self.undo(said)

    def test_a_record_that_was_never_dna_stays_private_until_he_says_so(self) -> None:
        self.set('--type', 'dna')
        code, said = self.set('--type', 'other')
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertIn('still says `restricted: dna`', said)
        self.assertEqual(self.meta()['restricted'], 'dna')

    def test_odd_types_are_written_and_warned_about(self) -> None:
        for kind, words in (('proof-argument', '`authored`'), ('photo', 'documents folders')):
            with self.subTest(kind=kind):
                code, said = self.set('--type', kind)
                self.assertEqual(code, EXIT_CLEAN, said)
                self.assertIn(words, said)
                self.undo(said)


class SetTitleCitationTests(_Base):
    def test_an_old_title_left_in_the_citation_is_named_with_the_fix(self) -> None:
        code, said = self.fha('source', 'set-title', SID, '1880 census, Fairview, Kansas')
        self.assertEqual(code, EXIT_CLEAN, said)
        self.assertIn('citation still has the old title', said)
        line = next(ln for ln in said.splitlines() if 'source set ' in ln)
        code, again = self.fha(*shlex.split(re.sub(r'^\s*\S*fha ', '', line)))
        self.assertEqual(code, EXIT_CLEAN, again)
        self.assertEqual(self.meta()['citation'].strip(),
                         '1880 census, Fairview, Kansas, Breton County, page 12.')

    def test_an_old_title_that_starts_with_a_dash_comes_back(self) -> None:
        text = RECORD.replace('title: 1880 census, Fairview', 'title: -faded-roll-')
        for field, verb in (('title', 'set-title'), ('display_title', 'set-display-title'),
                            ('display_note', 'set-display-note')):
            with self.subTest(verb=verb):
                start = text if field == 'title' else text.replace(
                    'source_type:', f'{field}: -faded-roll-\nsource_type:', 1)
                self.src.write_bytes(start.encode())
                code, said = self.fha('source', verb, SID, 'Page 12')
                self.assertEqual(code, EXIT_CLEAN, said)
                self.run_undo(said)
                self.assertEqual(self.src.read_text(encoding='utf-8'), start)

    def test_nothing_is_said_when_it_does_not(self) -> None:
        self.src.write_bytes(RECORD.replace('  1880 census, Fairview, Breton', '  Breton').encode())
        _code, said = self.fha('source', 'set-title', SID, 'Something else')
        self.assertNotIn('citation', said)


if __name__ == '__main__':
    unittest.main()
