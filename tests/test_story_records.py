"""The records the family site's story pages read (SPEC §14, §15a, §17e).

What the owner would notice: a story he wrote in notes/narratives/, a census
page's household he typed out, a one-line summary on a person or a series
name on an event, written so the tools cannot read it, would simply never
show on the family site. `fha lint` now says so, naming the file and the fix
(W191 a story, W192 a household, W193 a summary, series or newspaper line), and the
readers the site will use read each one the same way every time.

Run: py -3.14 -m pytest tests/test_story_records.py -q
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import _lib  # noqa: E402
import lint  # noqa: E402

PID = 'p-de957bcda1'
SID = 's-ea61339378'

HOUSEHOLD = '''## Household

```yaml
columns: [Name, Relation, Age, Birthplace]
rows:
  - person: "[[p-de957bcda1|Thomas Edward Hartley]]"
    line: 12
    answers: [Thomas Hartley, Head, 40, New York]
  - person: Anna Lindqvist
    answers: [Anna Lindqvist, Servant, 19, Sweden]
```
'''


def _person(extra: str = '') -> str:
    return (f'---\nid: {PID}\naliases:\n  - {PID}\nname: Thomas Edward Hartley\n'
            f'living: false\n{extra}tier: curated\n---\n\n# Thomas Edward Hartley\n')


def _source(body: str) -> str:
    return (f'---\nid: {SID}\naliases:\n  - {SID}\ntitle: 1880 census, Hartley household\n'
            'source_type: census\nsource_date: 1880\n---\n\n## Claims\n\n```yaml\n[]\n```\n\n'
            f'{body}\n')


class ReaderTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _narrative(self, text: str) -> dict:
        path = self.dir / 'story.md'
        path.write_text(text, encoding='utf-8')
        return _lib.read_narrative(path)

    def test_a_story_reads_with_its_title_date_share_and_links(self):
        n = self._narrative(
            '---\ntitle: How the Hartleys came to Fairview\nsummary: West by rail.\n'
            'date: 1868/1871\nshare: true\npeople:\n  - "[[p-de957bcda1|Thomas]]"\n---\n\n# x\n')
        self.assertEqual(n['problems'], [])
        self.assertEqual(n['title'], 'How the Hartleys came to Fairview')
        self.assertEqual(n['summary'], 'West by rail.')
        self.assertEqual(n['date'], '1868/1871')
        self.assertIs(n['share'], True)
        self.assertEqual(n['people'], [PID])

    def test_a_story_reads_its_author_and_the_day_it_was_written(self):
        n = self._narrative('---\ntitle: A\nauthor: "[[p-de957bcda1|Thomas]]"\n'
                            'created: 2026-12-04\n---\n')
        self.assertEqual(n['problems'], [])
        self.assertEqual(n['author'], '[[p-de957bcda1|Thomas]]')
        self.assertEqual(n['created'], '2026-12-04')
        quoted = self._narrative("---\ntitle: A\nauthor: Alex Bradford\ncreated: '2026-01-05'\n---\n")
        self.assertEqual((quoted['author'], quoted['created']), ('Alex Bradford', '2026-01-05'))
        # Written without quotes, YAML reads the link as a list in a list;
        # it is read back as the link, never dropped.
        unquoted = self._narrative('---\ntitle: A\nauthor: [[p-de957bcda1|Thomas]]\n---\n')
        self.assertEqual(unquoted['problems'], [])
        self.assertEqual(unquoted['author'], '[[p-de957bcda1|Thomas]]')
        bare = self._narrative('---\ntitle: A\n---\n')
        self.assertEqual((bare['author'], bare['created']), (None, None))

    def test_an_author_or_created_the_site_cannot_read_says_so(self):
        for line in ('author:\n  - Alex\n  - Sam\n', 'created: last spring\n',
                     'created: 2026-02-30\n', 'created: 2026-12\n'):
            with self.subTest(line):
                n = self._narrative(f'---\ntitle: A\n{line}---\n')
                key = line.split(':')[0]
                self.assertTrue(any(f'`{key}' in p for p in n['problems']), n['problems'])
                self.assertIsNone(n[key])

    def test_a_story_is_not_shared_unless_it_says_true(self):
        self.assertIs(self._narrative('---\ntitle: A\n---\n')['share'], False)
        n = self._narrative('---\ntitle: A\nshare: yes please\n---\n')
        self.assertIs(n['share'], False)
        self.assertTrue(any('share' in p for p in n['problems']))

    def test_a_story_with_no_title_or_a_bad_date_says_so(self):
        n = self._narrative('---\ndate: around then\n---\n')
        self.assertTrue(any('title' in p for p in n['problems']))
        self.assertTrue(any('date' in p for p in n['problems']))
        self.assertIsNone(n['date'])

    def test_a_story_with_no_frontmatter_says_how_to_start_it(self):
        n = self._narrative('Just some words.\n')
        self.assertTrue(n['problems'])
        self.assertIn('Just some words.', n['body'])

    def test_a_household_reads_rows_in_column_order(self):
        household, problems = _lib.read_household(HOUSEHOLD)
        self.assertEqual(problems, [])
        self.assertEqual(household['columns'], ['Name', 'Relation', 'Age', 'Birthplace'])
        self.assertEqual(household['rows'][0]['refs'], [PID])
        self.assertEqual(household['rows'][0]['line'], 12)
        self.assertEqual(household['rows'][0]['answers'][2], '40')
        self.assertEqual(household['rows'][1]['person'], 'Anna Lindqvist')

    def test_a_short_row_is_kept_and_named(self):
        text = HOUSEHOLD.replace('[Anna Lindqvist, Servant, 19, Sweden]', '[Anna Lindqvist, Servant]')
        household, problems = _lib.read_household(text)
        self.assertEqual(len(household['rows']), 2)
        self.assertEqual(len(problems), 1)
        self.assertIn('row 2', problems[0])
        self.assertIn('2 answers for 4 columns', problems[0])

    def test_a_row_with_no_answers_yet_is_named_as_unfinished(self):
        # `answers: []` is a transcription not done yet, not a blank row.
        text = HOUSEHOLD.replace('[Anna Lindqvist, Servant, 19, Sweden]', '[]')
        household, problems = _lib.read_household(text)
        self.assertEqual(len(household['rows']), 2)
        self.assertEqual(len(problems), 1)
        self.assertIn('row 2', problems[0])
        self.assertIn('0 answers for 4 columns', problems[0])

    def test_no_household_section_is_no_problem(self):
        self.assertEqual(_lib.read_household('## Notes\n\nNothing.\n'), (None, []))

    def test_a_household_with_no_block_or_bad_yaml_says_so(self):
        self.assertTrue(_lib.read_household('## Household\n\nThomas, 40\n')[1])
        self.assertTrue(_lib.read_household('## Household\n\n```yaml\ncolumns: [a\n```\n')[1])

    def test_series_names_compare_case_spacing_and_punctuation_aside(self):
        self.assertEqual(_lib.series_key('Hartley  Reunions!'), _lib.series_key('hartley reunions'))
        self.assertEqual(_lib.series_key('Reunión'), _lib.series_key('Reunion'))
        self.assertEqual(_lib.series_key('Łódź reunions'), _lib.series_key('Lodz reunions'))
        self.assertEqual(_lib.series_key('Hartley_reunions'), _lib.series_key('Hartley reunions'))
        self.assertEqual(_lib.series_key(None), '')

    def test_household_answers_are_kept_as_the_enumerator_wrote_them(self):
        # A 1900-1940 page has Yes/No columns and zero-padded numbers. They
        # are text on the page, so they stay text: never True/False, never 8.
        text = ('## Household\n\n```yaml\ncolumns: [Name, Can read, Attended school, Dwelling]\n'
                'rows:\n  - person: Hattie Quorn\n    answers: [Hattie Quorn, Yes, No, 010]\n```\n')
        household, problems = _lib.read_household(text)
        self.assertEqual(problems, [])
        self.assertEqual(household['rows'][0]['answers'], ['Hattie Quorn', 'Yes', 'No', '010'])

    def test_a_household_never_hides_claims_typed_without_a_fence(self):
        # He typed his claims under ## Claims and forgot the ```yaml fence;
        # the tools still read them. A ## Household block further down must
        # not be taken for the claims block.
        claims = ('## Claims\n\n- value: Thomas Hartley, bookkeeper\n  id: c-1111111111\n'
                  '  type: occupation\n  persons: [p-de957bcda1]\n  status: suggested\n\n')
        path = self.dir / f'census_{SID}.md'
        path.write_text(_source('').replace('## Claims\n\n```yaml\n[]\n```\n\n', claims) + HOUSEHOLD,
                        encoding='utf-8')
        rec = _lib.read_record(path)
        self.assertEqual([c.get('id') for c in rec['claims']], ['c-1111111111'])
        self.assertEqual([e for e in rec['parse_errors'] if e[0] == 'E010'], [])


class PhotoVersionTests(unittest.TestCase):
    """A restored copy of a photo is the same photo (SPEC §14 "Photo
    versions"): it groups with the original, says what it is, and is the
    main picture only when there is no original scan."""

    @staticmethod
    def _parsed(name: str):
        return _lib.parse_media_filename(name.rsplit('.', 1)[0])

    def test_a_restored_copy_groups_with_its_photo(self):
        for name, role in (('Quorn-1910-restored', 'restored'),
                           ('Quorn-1910-restored-crop', 'restored-crop'),
                           ('Quorn-1910-back-restored', 'back-restored'),
                           ('Quorn-1910-crop', 'crop')):
            with self.subTest(name):
                parsed = _lib.parse_media_filename(name)
                self.assertEqual(_lib.grouping_stem(parsed), 'quorn-1910')
                self.assertEqual(_lib.variant_role(parsed), role)

    def test_a_restored_back_is_never_filed_as_the_original_back(self):
        # A repaired copy of the photo's reverse is a version, not the back
        # itself: processing the front must not rename it to plain -back,
        # and beside the real back it must not make the back look ambiguous.
        import process
        import doctor  # noqa: F401  (imported for its own twin of the rule)
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for name in ('photo.jpg', 'photo-back-restored.jpg'):
                (folder / name).write_bytes(b'x')
            self.assertIsNone(process._find_back_sibling(folder / 'photo.jpg'))
            (folder / 'photo-back.jpg').write_bytes(b'x')
            self.assertEqual(process._find_back_sibling(folder / 'photo.jpg'),
                             folder / 'photo-back.jpg')

    def test_the_original_scan_stays_the_main_picture(self):
        pick = lambda names: _lib.select_variation_primary(names, self._parsed)
        self.assertEqual(pick(['Quorn-1910-restored.jpg', 'Quorn-1910.jpg']), 'Quorn-1910.jpg')
        self.assertEqual(pick(['Quorn-1910-front.jpg', 'Quorn-1910-restored.jpg', 'Quorn-1910-crop.jpg']),
                         'Quorn-1910-front.jpg')
        # No original scan: the restored copy, not the back, is the picture.
        self.assertEqual(pick(['Quorn-1910-restored.jpg', 'Quorn-1910-back.jpg']),
                         'Quorn-1910-restored.jpg')


class LintTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / 'archive'
        for sub in ('people/connections', 'sources/census', 'notes/narratives', 'events'):
            (self.root / sub).mkdir(parents=True)
        (self.root / 'fha.yaml').write_text('archive_name: Test\n', encoding='utf-8')

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _write(self, rel: str, text: str) -> None:
        (self.root / rel).write_text(text, encoding='utf-8')

    def _codes(self, code: str) -> list:
        findings, _registry = lint._run_lint_core(self.root, _lib.load_fha_yaml(self.root))
        return [f for f in findings if f.code == code]

    def test_a_good_story_household_summary_and_series_are_quiet(self):
        self._write(f'people/connections/hartley__thomas_edward_{PID}.md',
                    _person('summary: Railroad bookkeeper in Fairview.\n'))
        self._write(f'sources/census/census_{SID}.md', _source(HOUSEHOLD))
        self._write('notes/narratives/west.md',
                    f'---\ntitle: West\nshare: true\npeople:\n  - "[[{PID}|Thomas]]"\n---\n\n# West\n')
        for code in ('W191', 'W192', 'W193'):
            with self.subTest(code):
                self.assertEqual(self._codes(code), [])

    def test_W191_a_story_with_no_title_or_a_missing_person(self):
        self._write('notes/narratives/west.md',
                    '---\nshare: true\npeople:\n  - "[[p-zzzzzzzzzz|Nobody]]"\n---\n\n# West\n')
        messages = [f.message for f in self._codes('W191')]
        self.assertTrue(any('title' in m for m in messages), messages)
        self.assertTrue(any('p-zzzzzzzzzz' in m for m in messages), messages)

    def test_W192_a_short_row_and_a_person_who_is_not_there(self):
        self._write(f'people/connections/hartley__thomas_edward_{PID}.md', _person())
        text = (HOUSEHOLD.replace('[Anna Lindqvist, Servant, 19, Sweden]', '[Anna Lindqvist]')
                .replace('[[p-de957bcda1|Thomas Edward Hartley]]', '[[p-zzzzzzzzzz|Nobody]]'))
        self._write(f'sources/census/census_{SID}.md', _source(text))
        messages = [f.message for f in self._codes('W192')]
        self.assertTrue(any('row 2' in m for m in messages), messages)
        self.assertTrue(any('p-zzzzzzzzzz' in m for m in messages), messages)

    def test_W193_a_summary_written_as_a_list(self):
        self._write(f'people/connections/hartley__thomas_edward_{PID}.md',
                    _person('summary:\n  - bookkeeper\n  - father\n'))
        self.assertEqual(len(self._codes('W193')), 1)

    def test_W191_a_merged_source_is_not_called_missing(self):
        # A story lists a source that was later merged into another. The old
        # ID still resolves through the survivor's aliases, so W191 must not
        # tell him to delete the line (W107 already says to update it).
        old = 's-9w8v7t6r5q'
        self._write(f'sources/census/census_{SID}.md',
                    _source('').replace(f'aliases:\n  - {SID}\n', f'aliases:\n  - {SID}\n  - {old}\n'))
        self._write('notes/narratives/west.md',
                    f'---\ntitle: West\nsources:\n  - "[[{old}|Census]]"\n---\n\n# West\n')
        self.assertEqual([f for f in self._codes('W191') if old in f.message], [])

    def test_W157_a_hash_that_cuts_a_summary_series_or_story_title(self):
        self._write(f'people/connections/hartley__thomas_edward_{PID}.md',
                    _person('summary: Member of Fairview Lodge #12 and a bookkeeper.\n'))
        self._write('events/reunion_e-5h4rq3mh5j.md',
                    '---\nid: e-5h4rq3mh5j\ntitle: Reunion\nkind: reunion\nsubjects: none\n'
                    'series: Lodge #12 picnics\ncreated: 2026-12-03\n---\n\n## Story\n')
        self._write('notes/narratives/west.md',
                    '---\ntitle: The Lodge #12 years\n---\n\n# West\n')
        messages = ' '.join(f.message for f in self._codes('W157'))
        for field in ('summary', 'series', 'title'):
            with self.subTest(field):
                self.assertIn(f'{field}:', messages)

    def test_W191_an_author_on_several_lines_or_an_unreadable_created(self):
        self._write('notes/narratives/west.md',
                    '---\ntitle: West\nauthor: [Alex, Sam]\ncreated: someday\n---\n\n# West\n')
        messages = ' '.join(f.message for f in self._codes('W191'))
        self.assertIn('`author:`', messages)
        self.assertIn('`created: someday`', messages)

    def test_W157_a_hash_that_cuts_a_story_author(self):
        self._write('notes/narratives/west.md',
                    '---\ntitle: West\nauthor: Lodge #12 secretary\n---\n\n# West\n')
        self.assertIn('author:', ' '.join(f.message for f in self._codes('W157')))

    def test_W193_a_newspaper_name_written_as_a_list(self):
        self._write(f'sources/census/census_{SID}.md',
                    _source('').replace('source_type: census\n',
                                        'source_type: newspaper\nnewspaper: [Champion, Gazette]\n'))
        messages = [f.message for f in self._codes('W193')]
        self.assertEqual(len(messages), 1, messages)
        self.assertIn('newspaper:', messages[0])

    def test_a_newspaper_name_on_one_line_is_quiet(self):
        self._write(f'sources/census/census_{SID}.md',
                    _source('').replace('source_type: census\n',
                                        'source_type: newspaper\nnewspaper: Fairview Champion\n'))
        self.assertEqual(self._codes('W193'), [])
        self.assertEqual(_lib.newspaper_name('Fairview Champion'), 'Fairview Champion')
        for value in (None, '', ['a'], {'a': 1}, True):
            self.assertIsNone(_lib.newspaper_name(value))

    def test_W193_a_series_written_as_a_list(self):
        self._write('events/reunion_e-5h4rq3mh5j.md',
                    '---\nid: e-5h4rq3mh5j\ntitle: Reunion\nkind: reunion\nsubjects: none\n'
                    'series: [a, b]\ncreated: 2026-12-03\n---\n\n## Story\n')
        self.assertEqual(len(self._codes('W193')), 1)


if __name__ == '__main__':
    unittest.main()
