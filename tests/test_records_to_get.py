"""
test_records_to_get.py - the owner's list of records to order, visit or request.

`notes/records-to-get.md` (SPEC §17d) holds the certificates, files and film
images he knows exist but has not got, grouped under a heading per office;
a source's `original:` (SPEC Appendix A.6) says where the original of an
index entry is held. These tests pin the line grammar the parser reads,
lint W182 for a line it cannot read, the report's §5c section, the template
`fha install` ships, and the privacy rule: the file is private, so the site
and packets never carry a word of it.
"""

import contextlib
import io
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import _lib
import lint
import report


GOOD = """\
# Records to get

Some words about the list. A line of prose like this one
is never read as an entry.

## Kansas State Vital Records Office

- Thomas Edward Hartley: death certificate (abt. 1915, Breton Co., Kansas). Order by letter. Cost not known (check this). Refs: p-de957bcda1
- T. E. Hartley: obituary page (1915, Fairview Gazette). Library visit. Free. Refs: p-de957bcda1 REQUESTED 2026-11-01
  - an indented sub-point is not a line of its own

## FamilySearch Center

- Thomas Edward Hartley: 1850 census image (1850, Easton). Film at a center. Free. Refs: s-7k2m9q4w1e REQUESTED 2026-05-01 DONE 2026-06-12 (s-7k2m9q4w1e)
- Margaret A. Cole: church register entry (1841). Done when the film comes. DONE 2026-07-01 (no entry for her in the register)

<!--
- Not a line: the example inside a comment
-->

```
- Not a line either: inside fenced code
```
"""


class ParseRecordsToGetTests(unittest.TestCase):
    """The fixed line shape SPEC §17d gives, read the way he writes it."""

    def setUp(self) -> None:
        self.entries = _lib.parse_records_to_get(GOOD)

    def test_only_top_level_lines_under_a_heading_are_entries(self) -> None:
        self.assertEqual([e['line'] for e in self.entries], [8, 9, 14, 15])
        self.assertTrue(all(not e['problems'] for e in self.entries), self.entries)

    def test_person_record_group_and_refs(self) -> None:
        first = self.entries[0]
        self.assertEqual(first['group'], 'Kansas State Vital Records Office')
        self.assertEqual(first['person'], 'Thomas Edward Hartley')
        # Abbreviations inside the brackets do not end the record.
        self.assertEqual(first['record'], 'death certificate (abt. 1915, Breton Co., Kansas)')
        self.assertEqual(first['refs'], ['p-de957bcda1'])
        self.assertEqual(first['state'], 'open')
        # A name with initials keeps them.
        self.assertEqual(self.entries[1]['person'], 'T. E. Hartley')

    def test_stamps(self) -> None:
        asked, done, nothing = self.entries[1], self.entries[2], self.entries[3]
        self.assertEqual((asked['state'], asked['requested'], asked['done']),
                         ('requested', '2026-11-01', None))
        self.assertEqual((done['state'], done['requested'], done['done']),
                         ('done', '2026-05-01', '2026-06-12'))
        self.assertEqual(done['done_source'], 's-7k2m9q4w1e')
        self.assertEqual(done['refs'], ['s-7k2m9q4w1e'], 'each id once')
        # An arrival that found nothing keeps its words and names no source.
        self.assertEqual(nothing['state'], 'done')
        self.assertIsNone(nothing['done_source'])
        self.assertEqual(nothing['done_note'], 'no entry for her in the register')
        # The lowercase word "Done" in the text is not a stamp.
        self.assertEqual(nothing['done'], '2026-07-01')

    def test_lines_the_tools_cannot_read_say_why(self) -> None:
        text = ('- Calvin George Hartley: marriage license (1898). Above every heading.\n'
                '## Breton County clerk\n'
                '- marriage license for Calvin, no person first\n'
                '- Calvin George Hartley: marriage license (1898). Letter. DONE last week\n'
                '- Calvin George Hartley: birth record (1875). Letter. REQUESTED 2026-13-40\n')
        entries = _lib.parse_records_to_get(text)
        self.assertEqual(len(entries), 4)
        self.assertIn('not under a heading', entries[0]['problems'][0])
        self.assertIn('whose record it is', entries[1]['problems'][0])
        self.assertIn('DONE has no date', entries[2]['problems'][0])
        self.assertEqual(entries[2]['state'], 'open')
        self.assertIn('REQUESTED has no date', entries[3]['problems'][0])

    def test_crlf_and_empty_text(self) -> None:
        self.assertEqual(_lib.parse_records_to_get(''), [])
        crlf = GOOD.replace('\n', '\r\n')
        self.assertEqual([e['line'] for e in _lib.parse_records_to_get(crlf)], [8, 9, 14, 15])

    def test_every_markdown_bullet_shape_is_a_line(self) -> None:
        # A list merged from four older lists uses whatever bullet each one
        # had; none of those records may drop out of view unread.
        text = ('## Breton County clerk\n'
                '* Ada Hartley: death certificate (1920). Letter. $10.\n'
                '+ Ada Hartley: probate file (1921). Letter.\n'
                '1. Ada Hartley: marriage license (1890). Letter.\n'
                '12) Ada Hartley: birth record (1870). Letter.\n'
                '-\tAda Hartley: burial permit (1920). Letter.\n'
                '*emphasis in prose is not a line*\n'
                '* * *\n'
                '- - -\n'
                '1999 was the year the courthouse burned.\n')
        entries = _lib.parse_records_to_get(text)
        self.assertEqual([e['line'] for e in entries], [2, 3, 4, 5, 6], entries)
        self.assertEqual([e['record'] for e in entries],
                         ['death certificate (1920)', 'probate file (1921)',
                          'marriage license (1890)', 'birth record (1870)',
                          'burial permit (1920)'])
        self.assertTrue(all(e['person'] == 'Ada Hartley' and not e['problems'] for e in entries),
                        entries)

    def test_a_stamp_typed_in_another_case_still_counts(self) -> None:
        text = ('## Breton County clerk\n'
                '- Ada Hartley: death certificate (1920). Letter. Done 2026-11-01 (s-7k2m9q4w1e)\n'
                '- Ada Hartley: probate file (1921). Letter. requested 2026-10-01\n'
                '- Ada Hartley: will (1921). Not done yet; the clerk has not been asked.\n')
        done, asked, prose = _lib.parse_records_to_get(text)
        self.assertEqual((done['state'], done['done'], done['done_source']),
                         ('done', '2026-11-01', 's-7k2m9q4w1e'))
        self.assertEqual((asked['state'], asked['requested']), ('requested', '2026-10-01'))
        self.assertEqual((prose['state'], prose['problems']), ('open', []))

    def test_a_byte_order_mark_does_not_hide_the_first_heading(self) -> None:
        text = '﻿## Breton County clerk\n- Ada Hartley: death certificate (1920). Letter.\n'
        entry, = _lib.parse_records_to_get(text)
        self.assertEqual((entry['group'], entry['problems']), ('Breton County clerk', []))
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / 'notes').mkdir()
            (Path(tmp) / 'notes' / 'records-to-get.md').write_text(text, encoding='utf-8')
            entry, = _lib.read_records_to_get(Path(tmp))
            self.assertEqual((entry['group'], entry['problems']), ('Breton County clerk', []))


class SourceOriginalTests(unittest.TestCase):
    """`original:` (SPEC A.6): where the original of an index entry is held."""

    def test_mapping_string_and_absent(self) -> None:
        self.assertIsNone(_lib.source_original({}))
        self.assertIsNone(_lib.source_original({'original': {'cost': '$15'}}),
                          'no repository, nothing to order from')
        for word in ('true', 'yes', 'no', True, ['Breton County clerk']):
            with self.subTest(original=word):
                self.assertIsNone(_lib.source_original({'original': word}),
                                  'names no office to send to')
        self.assertEqual(_lib.source_original({'original': 'Breton County clerk'}),
                         {'repository': 'Breton County clerk', 'locator': '', 'cost': '',
                          'obtained': ''})
        info = _lib.source_original({'original': {
            'repository': 'Kansas State Vital Records Office', 'locator': 'certificate 1915-0042',
            'cost': 15, 'obtained': 's-7k2m9q4w1e'}})
        self.assertEqual(info['cost'], '15')
        self.assertEqual(info['obtained'], 's-7k2m9q4w1e')

    def test_key_order_and_hash_check_know_the_field(self) -> None:
        order = _lib.SOURCE_FRONTMATTER_KEY_ORDER
        self.assertEqual(order.index('original'), order.index('physical_location') + 1)
        self.assertIn('locator', _lib.SOURCE_FREE_TEXT_FIELDS['original'])

    def test_match_repository_is_exact(self) -> None:
        rows = [{'id': 'us:ks-vital', 'name': 'Kansas State Vital Records Office',
                 'access': 'paid', 'channel': ['online', 'by letter']},
                {'id': 'x', 'name': 'Twin'}, {'id': 'y', 'name': 'twin'}]
        row = _lib.match_repository('kansas state  vital records office', rows)
        self.assertIs(row, rows[0])
        self.assertEqual(_lib.repository_labels(row), ('paid', 'online or by letter'))
        self.assertIsNone(_lib.match_repository('Kansas State Archives', rows))
        self.assertIsNone(_lib.match_repository('Twin', rows), 'two rows share it')


class _Fixture(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / 'people' / 'stubs').mkdir(parents=True)
        (self.root / 'sources' / 'vital-record').mkdir(parents=True)
        (self.root / 'notes').mkdir()
        (self.root / 'fha.yaml').write_text('roots:\n  documents: documents\n', encoding='utf-8')
        (self.root / 'people' / 'stubs' / 'hartley__thomas_p-de957bcda1.md').write_text(
            '---\nid: p-de957bcda1\nname: Thomas Hartley\nsex: M\nliving: false\ntier: stub\n'
            '---\n\n# Thomas Hartley\n', encoding='utf-8')

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def source(self, sid: str, title: str, original: str = '') -> None:
        (self.root / 'sources' / 'vital-record' / f'x_{sid}.md').write_text(
            f'---\nid: {sid}\ntitle: {title}\nsource_type: vital-record\n{original}---\n\nx\n',
            encoding='utf-8')

    def notes(self, text: str) -> None:
        (self.root / 'notes' / 'records-to-get.md').write_text(text, encoding='utf-8')


class LintW182Tests(_Fixture):
    def _w182(self) -> list:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            findings, _registry = lint._run_lint_core(self.root, _lib.load_fha_yaml(self.root))
        return [f for f in findings if f.code == 'W182']

    def test_no_file_and_a_clean_file_say_nothing(self) -> None:
        self.assertEqual(self._w182(), [])
        self.notes(GOOD)
        self.assertEqual(self._w182(), [])

    def test_each_unreadable_line_is_a_warning_naming_the_line(self) -> None:
        self.notes('# Records to get\n\n## Breton County clerk\n\n'
                   '- marriage license for Calvin\n'
                   '- Calvin George Hartley: marriage license (1898). DONE soon\n')
        found = self._w182()
        self.assertEqual(len(found), 2, [f.message for f in found])
        self.assertTrue(all(f.severity == 'W' for f in found))
        self.assertIn('Line 5 of notes/records-to-get.md', found[0].message)
        self.assertIn('Line 6 of notes/records-to-get.md', found[1].message)
        self.assertIn('`DONE 2026-11-29`', found[1].message)

    def test_an_original_the_tools_cannot_read_is_named(self) -> None:
        # A misspelled key would quietly take the record off the list to order.
        self.source('s-0000000001', 'Index entry one', 'original:\n  repositry: Breton County clerk\n')
        self.source('s-0000000002', 'Index entry two', 'original: true\n')
        self.source('s-0000000003', 'Index entry three', 'original:\n  - Breton County clerk\n')
        self.source('s-0000000004', 'Index entry four', 'original: Breton County clerk\n')
        self.source('s-0000000006', 'Index entry six', 'original: no\n')
        self.source('s-0000000005', 'Index entry five',
                    'original:\n  repository: Breton County clerk\n  locater: vol 3\n')
        found = sorted(f.message for f in self._w182())
        self.assertEqual(len(found), 4, found)
        for sid, word in (('s-0000000001', 'repositry'), ('s-0000000002', 'names no office'),
                          ('s-0000000003', 'repository'), ('s-0000000005', 'locater')):
            with self.subTest(sid=sid):
                self.assertTrue(any(sid in m and word in m for m in found), found)

    def test_a_file_saved_in_another_encoding_is_named(self) -> None:
        (self.root / 'notes' / 'records-to-get.md').write_bytes(
            '## Müller\n- Jürgen Müller: birth\n'.encode('cp1252'))
        found = self._w182()
        self.assertEqual(len(found), 1)
        self.assertIn('save it as UTF-8', found[0].message)


class ReportRecordsToGetTests(_Fixture):
    def _run(self):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return report.run_report(self.root, _lib.load_fha_yaml(self.root), full=True)

    def test_section_sits_after_answerable_questions(self) -> None:
        keys = [key for key, _n, _t in report.SECTIONS]
        self.assertIn(('records-to-get', '5c', 'Records to get'), report.SECTIONS)
        self.assertEqual(keys.index('records-to-get'), keys.index('answerable-questions') + 1)

    def test_nothing_to_order(self) -> None:
        self.source('s-0000000001', 'Plain record')
        body = self._run()['sections']['records-to-get']
        self.assertEqual(len(body), 1)
        self.assertIn('Nothing to order', body[0])

    def test_index_only_sources_grouped_by_repository_until_obtained(self) -> None:
        self.source('s-0000000001', 'Thomas Hartley death index entry',
                    'original:\n  repository: Breton County clerk\n  locator: vol 3 p 12\n'
                    '  cost: "$10"\n')
        self.source('s-0000000002', 'Thomas Hartley probate index entry',
                    'original: breton county  clerk\n')
        self.source('s-0000000003', 'Thomas Hartley pension index card',
                    'original:\n  repository: National Archives\n')
        self.source('s-0000000004', 'Thomas Hartley marriage index entry',
                    'original:\n  repository: Breton County clerk\n  obtained: s-0000000001\n')
        result = self._run()
        body = result['sections']['records-to-get']
        text = '\n'.join(body)
        self.assertIn('**3 record(s) held here only as an index or a copy', body[0])
        self.assertEqual(body[1], '- **Breton County clerk**: 2')
        self.assertIn('  - Thomas Hartley death index entry [s-0000000001]: vol 3 p 12; $10', body)
        self.assertIn('  - Thomas Hartley probate index entry [s-0000000002]', body)
        self.assertIn('- **National Archives**: 1', body)
        self.assertNotIn('marriage index entry', text, 'its original is in hand')
        self.assertIn('## 5c. Records to get', result['markdown'])

    def test_a_listed_repository_gets_its_cost_and_access_labels(self) -> None:
        catalog = _lib.load_repositories()
        row = next(r for r in catalog if r.get('access') and r.get('channel'))
        self.source('s-0000000001', 'An index entry',
                    f'original:\n  repository: "{row["name"]}"\n')
        body = self._run()['sections']['records-to-get']
        cost, reach = _lib.repository_labels(row)
        self.assertEqual(body[1], f'- **{row["name"]}**: 1 ({cost}; {reach}; check this)')

    def test_the_hand_kept_list_is_counted_by_heading(self) -> None:
        self.source('s-0000000001', 'Plain record')
        self.notes(GOOD + '\n## Library\n\n- broken line\n')
        body = self._run()['sections']['records-to-get']
        self.assertIn('2 to get, 1 asked for and waiting, 2 arrived', body[0])
        self.assertIn('- Kansas State Vital Records Office: 1 to get, 1 waiting (asked 2026-11-01)',
                      body)
        self.assertIn('- Library: 1 to get', body)
        self.assertTrue(any('W182' in line for line in body))
        self.assertNotIn('FamilySearch Center', '\n'.join(body), 'nothing open there')


class TemplateAndPrivacyTests(unittest.TestCase):
    def test_install_ships_an_empty_list(self) -> None:
        text = (ROOT / 'archive-template' / 'notes' / 'records-to-get.md').read_text(encoding='utf-8')
        self.assertEqual(_lib.parse_records_to_get(text), [],
                         'a new archive starts with no records listed')
        self.assertIn('never read it', text)

    def test_example_archive_list_reads_cleanly(self) -> None:
        entries = _lib.read_records_to_get(ROOT / 'example-archive')
        self.assertTrue(entries)
        self.assertEqual([p for e in entries for p in e['problems']], [])

    def test_no_shared_output_tool_names_the_file(self) -> None:
        # The file names living relatives and what he paid; the tools that
        # make what leaves the archive never open it.
        for name in ('site.py', 'packet.py', 'wikitree.py', 'gedcom.py', 'views.py'):
            path = ROOT / 'tools' / name
            with self.subTest(tool=name):
                text = path.read_text(encoding='utf-8')
                self.assertNotIn('records-to-get', text, name)
                self.assertNotIn('RECORDS_TO_GET', text, name)
                self.assertNotIn('read_records_to_get', text, name)

    def test_packet_copy_drops_only_the_original_key(self) -> None:
        import packet
        cases = {
            'block, CRLF': ('---\r\nid: s-1\r\noriginal:\r\n  repository: Clerk\r\n'
                            '  cost: "$10"\r\ntitle: T\r\n---\r\nbody\r\n',
                            '---\r\nid: s-1\r\ntitle: T\r\n---\r\nbody\r\n'),
            'string, last key': ('---\nid: s-1\noriginal: Clerk\n---\nbody\n',
                                 '---\nid: s-1\n---\nbody\n'),
            'list, blank line': ('---\noriginal:\n- Clerk\n\n  # note\nid: s-1\n---\nb\n',
                                 '---\nid: s-1\n---\nb\n'),
            'comment inside': ('---\nid: s-1\noriginal:\n# cousin Sam pays\n  repository: X\n'
                               'next: 1\n---\nb\n', '---\nid: s-1\nnext: 1\n---\nb\n'),
            'none there': ('---\nid: s-1\noriginal_filename: x\n---\nb\n',
                           '---\nid: s-1\noriginal_filename: x\n---\nb\n'),
            'only key': ('---\noriginal: Clerk\n---\nb\n', '---\n{}\n---\nb\n'),
            'in the body': ('---\nid: s-1\n---\noriginal: kept\n', '---\nid: s-1\n---\noriginal: kept\n'),
        }
        for name, (before, after) in cases.items():
            with self.subTest(case=name):
                self.assertEqual(packet._strip_source_original(before), after)

    def test_site_and_packet_carry_none_of_it(self) -> None:
        import index as index_mod
        import packet
        site = _lib.load_site_module()
        marker = 'Zebulon Quackenbush'
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'archive'
            shutil.copytree(ROOT / 'example-archive', root,
                            ignore=shutil.ignore_patterns('generated', '.cache'))
            path = root / 'notes' / 'records-to-get.md'
            path.write_text(path.read_text(encoding='utf-8')
                            + f'\n## Breton County clerk\n\n- {marker}: birth record (2001). '
                            'Letter. $25 paid. Refs: p-de957bcda1\n', encoding='utf-8')
            # `original:` on a source can name who pays and what it costs;
            # the packet's copy of the source leaves it at home too.
            src = root / 'sources' / 'census' / '1850-census-easton-hartley-household_s-7k2m9q4w1e.md'
            text = src.read_text(encoding='utf-8')
            self.assertTrue(text.startswith('---\n'))
            src.write_text('---\noriginal:\n  repository: Breton County clerk\n'
                           f'  cost: "$10, {marker} pays"\n' + text[4:], encoding='utf-8')
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                index_mod.build_index(root, _lib.load_fha_yaml(root))
                for linked in (False, True):
                    out = Path(tmp) / f'site-{linked}'
                    res = site.run_site(root, out, linked=linked)
                    self.assertEqual(res['status'], 'ok', res['messages'])
                    for p in out.rglob('*'):
                        if p.is_file() and p.suffix in {'.html', '.js', '.json', '.txt', '.md'}:
                            self.assertNotIn(marker, p.read_text(encoding='utf-8', errors='replace'),
                                             p)
                pk_out = Path(tmp) / 'packets'
                res = packet.run_packet(root, 'p-de957bcda1', pk_out, include_research=True,
                                        no_photos=True)
            self.assertTrue(res.ok, res.data)
            self.assertTrue(any(pk_out.rglob('*.md')), 'the packet was written')
            copied = list(pk_out.rglob('*_s-7k2m9q4w1e.md'))
            self.assertEqual(len(copied), 1, 'the source itself still ships')
            self.assertIn('1850', copied[0].read_text(encoding='utf-8'))
            for p in pk_out.rglob('*'):
                if p.is_file() and p.suffix in {'.html', '.md', '.txt', '.json'}:
                    self.assertNotIn(marker, p.read_text(encoding='utf-8', errors='replace'), p)


if __name__ == '__main__':
    unittest.main()
