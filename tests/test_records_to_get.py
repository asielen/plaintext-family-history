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


class SourceOriginalTests(unittest.TestCase):
    """`original:` (SPEC A.6): where the original of an index entry is held."""

    def test_mapping_string_and_absent(self) -> None:
        self.assertIsNone(_lib.source_original({}))
        self.assertIsNone(_lib.source_original({'original': {'cost': '$15'}}),
                          'no repository, nothing to order from')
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
            for p in pk_out.rglob('*'):
                if p.is_file() and p.suffix in {'.html', '.md', '.txt', '.json'}:
                    self.assertNotIn(marker, p.read_text(encoding='utf-8', errors='replace'), p)


if __name__ == '__main__':
    unittest.main()
