"""
test_site_source_page.py: a source's own page on the family site (TOOLING 12,
"Source"): the scan first with zoom and pages, what kind of record it is and
how far to trust it, how to cite it, a census household with every answer on
the form, the transcription, and the owner's notes on the record.

What a relative sees on a census page: one row per person in the household,
one column per question the census asked, each name linking to that person's
page with how they are related to the home person under it, and below it each
person's answers grouped under Identity, Birth and residence and so on, with
what a code means ("H-1", high school, 1st year) and the accepted fact the
answer supports.

What must never show on the shared copy: anything of a living, unknown,
restricted or by-request person in the household (name, link, answers, line
number), any sign that a row was left out, an unchecked AI reading of the
household or the transcription, a private note, and the words of a recording
that may not play.

The pages are built from a synthetic .cache/index.sqlite the way
tests/test_site_search.py does. Invented names only.
"""

import json
import re
import shutil
import subprocess
import sys
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import test_site_search as base   # noqa: E402  (its fixture helpers)

site = base.site
SOURCE_JS = ROOT / 'tools' / 'templates' / 'vendor' / 'fha-source.js'
FIELDS_DIR = ROOT / 'tools' / 'census_fields'

THOMAS, MARGARET, LIVE, UNK, SECRET, QUIET, STUB = (
    base.THOMAS, base.MARGARET, base.LIVE, base.UNK, base.SECRET, base.QUIET, base.STUB)
ROLAND = 'p-kkkkkkkkkk'       # Thomas and Margaret's son, deceased
CENSUS = 's-dddddddddd'

HOUSEHOLD_1940 = '''
## Household

```yaml
columns: [Name, Relation, Sex, Color or race, Age, Marital status, Highest grade completed, Place of birth, Wages 1939]
rows:
  - person: "[[{thomas}|Thomas Edward Hartley]]"
    line: 12
    answers: ["Hartley, Thomas", Head, M, W, 52, M, C-2, Kansas, "1400"]
  - person: "[[{margaret}|Margaret Cole]]"
    line: 13
    answers: ["---, Margaret", Wife, F, W, 49, M, H-4, Iowa, "0"]
  - person: "[[{live}|Walter Livesey]]"
    line: 14
    answers: ["---, Walter", Lodger, M, W, 19, S, H-3, Nebraska, "0"]
  - person: "[[{roland}|Roland Hartley]]"
    line: 15
    answers: ["---, Roland", Son, M, W, 15, S, H-1]
```
'''.format(thomas=THOMAS, margaret=MARGARET, live=LIVE, roland=ROLAND)


class _SourcePage(base._Base):
    def page(self, sid=CENSUS, out=None) -> str:
        return ((out or self.out) / 'sources' / f'{sid}.html').read_text(encoding='utf-8')

    def body(self, sid, text: str, source_type='census') -> None:
        """Append `text` to the source record `self.source` wrote."""
        path = self.root / f'sources/{source_type}/src_{sid}.md'
        path.write_bytes((path.read_text(encoding='utf-8') + text).encode('utf-8'))

    def file(self, sid, rel, role, text=None, data=b'x'):
        """A file on the source: written under the archive root, listed in
        the index's source_files with its role."""
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if text is not None:
            path.write_bytes(text.encode('utf-8'))
        else:
            path.write_bytes(data)
        self.conn.execute('INSERT INTO source_files(source_id, path, role) VALUES (?,?,?)',
                          (sid, rel, role))

    def seed_census(self, household=HOUSEHOLD_1940, date='1940-04'):
        """Thomas and Margaret (married), their son Roland, a living lodger
        Walter, on one census whose claims are accepted; Thomas is the home
        person."""
        self.config(f'root_person: {THOMAS}\n')
        self.seed_couple()
        self.person(ROLAND, 'Roland Hartley', sex='M')
        self.person(LIVE, 'Walter Livesey', living='true', sex='M')
        self.source(CENSUS, '1940 census, Hartley household', source_type='census', date=date,
                    extra='repository: National Archives\nsource_class: original')
        self.conn.execute("UPDATE sources SET repository = 'National Archives', "
                          "source_class = 'original' WHERE id = ?", (CENSUS,))
        self.claim('c-mmmmmmmmmm', CENSUS, 'residence', '1940', [THOMAS, MARGARET, ROLAND, LIVE],
                   roles={THOMAS: 'head', MARGARET: 'household_member',
                          ROLAND: 'household_member', LIVE: 'household_member'})
        self.claim('c-nnnnnnnnnn', CENSUS, 'birth', '1924', [ROLAND], roles={ROLAND: 'child'})
        self.conn.execute("UPDATE claims SET value = 'Roland born about 1924', "
                          "information = 'secondary' WHERE id = 'c-nnnnnnnnnn'")
        self.claim('c-pppppppppp', CENSUS, 'occupation', '1940', [THOMAS])
        self.conn.execute("UPDATE claims SET value = 'Thomas worked as a clerk', "
                          "information = 'primary' WHERE id = 'c-pppppppppp'")
        self.conn.execute('INSERT INTO relationships(person_id, rel, other_id, claim_id) '
                          "VALUES (?, 'parent', ?, 'c-qqqqqqqqqq')", (ROLAND, THOMAS))
        self.conn.execute('INSERT INTO relationships(person_id, rel, other_id, claim_id) '
                          "VALUES (?, 'child', ?, 'c-qqqqqqqqqq')", (THOMAS, ROLAND))
        self.claim('c-qqqqqqqqqq', CENSUS, 'relationship', '1940', [ROLAND, THOMAS],
                   roles={ROLAND: 'child', THOMAS: 'parent'})
        if household is not None:
            self.body(CENSUS, household)


class HouseholdTableTests(_SourcePage):
    def test_every_person_shown_has_a_row_and_each_answered_question_a_column(self):
        self.seed_census()
        self.build()
        page = self.page()
        table = page[page.index('household-table'):page.index('</table>', page.index('household-table'))]
        heads = re.findall(r'<th>([^<]*)</th>', table)
        # The linked name, then the questions in the form's order (the
        # census's own Name column is in each person's answers instead; no
        # Line column, since the living lodger's row is left out).
        self.assertEqual(heads[:2], ['Name', 'Relation'])
        self.assertNotIn('Name', heads[1:])
        self.assertIn('Highest grade completed', heads)
        self.assertIn(f'persons/{THOMAS}.html">Thomas Edward Hartley</a>', table)
        # How Roland is related to the home person sits under his name.
        self.assertIn("Thomas Edward Hartley&#39;s son", table)
        # Roland's last two answers were never typed in: a dot, and a note.
        self.assertEqual(table.count('title="Not transcribed yet"'), 2)
        self.assertIn('has not been typed in from the page yet', page)

    def test_a_persons_answers_are_grouped_with_meanings_and_the_facts_they_support(self):
        self.seed_census()
        self.build()
        page = self.page()
        roland = page[page.index('id="answers-3"'):]
        roland = roland[:roland.index('</details>')]
        for group in ('Identity', 'Birth and residence', 'Education', 'Work and income'):
            self.assertIn(f'<p class="facts-head">{group}</p>', roland)
        self.assertIn('<span class="answer-code">H-1</span> '
                      '<span class="answer-meaning">High school, 1st year</span>', roland)
        self.assertIn('<span class="answer-code">S</span> <span class="answer-meaning">Single</span>', roland)
        # The birth he is the child of, beside his age: the owner's accepted fact.
        age = roland[roland.index('<dt>Age</dt>'):]
        age = age[:age.index('</dd>')]
        self.assertIn('&rarr; Roland born about 1924', age)
        # A claim is shown beside one answer only, not beside his birthplace too.
        self.assertEqual(roland.count('Roland born about 1924'), 1)
        self.assertIn('<dt>Place of birth</dt>', roland)
        self.assertIn('Not transcribed yet', roland)

    def test_columns_come_from_the_record_and_an_unknown_year_shows_raw_codes(self):
        household = ('\n## Household\n\n```yaml\ncolumns: [Name, Stand, Wohnort]\nrows:\n'
                     f'  - person: "[[{THOMAS}|Thomas Edward Hartley]]"\n'
                     '    answers: ["Hartley, Thomas", Schreiber, Fairview]\n```\n')
        self.seed_census(household=household, date='1885')
        self.build()
        page = self.page()
        table = page[page.index('household-table'):page.index('</table>', page.index('household-table'))]
        self.assertEqual(re.findall(r'<th>([^<]*)</th>', table), ['Name', 'Stand', 'Wohnort'])
        self.assertIn('<p class="facts-head">Other answers</p>', page)
        self.assertIn('<span class="answer-code">Schreiber</span>', page)

    def test_a_record_with_no_household_has_no_household_section(self):
        self.seed_census(household=None)
        self.build()
        self.assertNotIn('household-table', self.page())


class HouseholdPrivacyTests(_SourcePage):
    def seed_withheld(self):
        """Add an unknown-status, a restricted and a by-request person and a
        name with no record to the household, each with an answer nobody
        else gave."""
        self.person(UNK, 'Ursula Unwin', living='unknown')
        self.person(SECRET, 'Rupert Sequester', sex='M', extra='restricted: true\n')
        self.person(QUIET, 'Prudence Quayle', extra='restricted: by-request\n')
        rows = ''.join(
            f'  - person: "{ref}"\n    line: {line}\n'
            f'    answers: ["{name}", Boarder, F, W, 30, S, H-2, Ohio, "777"]\n'
            for ref, line, name in ((f'[[{UNK}|Ursula Unwin]]', 21, 'Unwin, Ursula'),
                                    (f'[[{SECRET}|Rupert Sequester]]', 22, 'Sequester, Rupert'),
                                    (f'[[{QUIET}|Prudence Quayle]]', 23, 'Quayle, Prudence'),
                                    ('Nobody Known', 24, 'Known, Nobody')))
        household = HOUSEHOLD_1940.replace('```\n', rows + '```\n', 1)
        household = household[:household.rindex('```')] + '```\n'
        return household

    def test_no_withheld_person_leaves_a_name_an_answer_a_line_or_a_count(self):
        self.seed_census(household=None)
        self.body(CENSUS, self.seed_withheld())
        self.build()
        page = self.page()
        for hidden in ('Livesey', 'Walter', LIVE, 'Unwin', 'Ursula', UNK, 'Sequester', SECRET,
                       'Quayle', 'Prudence', QUIET, 'Nobody Known', 'Known, Nobody',
                       'Lodger', 'Boarder', 'Nebraska', 'Ohio', '777', 'H-3', 'H-2'):
            self.assertNotIn(hidden, page, hidden)
        # The form's line numbers would read 12, 13, 15 and show the gap,
        # so with a row left out there is no Line column at all.
        self.assertNotIn('<th>Line</th>', page)
        self.assertNotRegex(page, r'<tr data-answers="answers-[0-9]+"><td>[0-9]')
        # Three people shown, numbered as if nobody was left out.
        self.assertEqual(re.findall(r'id="(answers-\d+)"', page),
                         ['answers-1', 'answers-2', 'answers-3'])
        main = page[page.index('<main>'):page.index('</main>')]
        self.assertNotRegex(main, r'(?i)left out|withheld|living person|private')

    def test_the_owners_preview_shows_everyone(self):
        self.seed_census(household=None)
        self.body(CENSUS, self.seed_withheld())
        out = self.root / 'linked'
        self.build(linked=True, out=out)
        page = self.page(out=out)
        for shown in ('Walter Livesey', 'Ursula Unwin', 'Rupert Sequester', 'Nobody Known'):
            self.assertIn(shown, page)
        self.assertIn('Not in the tree yet', page)
        lines = re.findall(r'<tr data-answers="answers-\d+"><td>(\d*)</td>', page)
        self.assertEqual(lines, ['12', '13', '14', '15', '21', '22', '23', '24'])

    def test_with_nobody_left_out_the_line_numbers_show(self):
        household = HOUSEHOLD_1940.replace(
            f'  - person: "[[{LIVE}|Walter Livesey]]"\n    line: 14\n'
            '    answers: ["---, Walter", Lodger, M, W, 19, S, H-3, Nebraska, "0"]\n', '')
        self.assertNotIn('Livesey', household)
        self.seed_census(household=household)
        self.build()
        page = self.page()
        self.assertIn('<th>Line</th>', page)
        lines = re.findall(r'<tr data-answers="answers-\d+"><td>(\d*)</td>', page)
        self.assertEqual(lines, ['12', '13', '15'])

    def test_an_unchecked_ai_reading_of_the_household_stays_off_the_shared_site(self):
        household = HOUSEHOLD_1940.rstrip('\n') + (
            '\n\n<!-- AI-DRAFT 2026-11-30 some-model - household read from the page; '
            'not yet checked by a human -->\n')
        self.seed_census(household=household)
        self.build()
        self.assertNotIn('household-table', self.page())
        self.assertNotIn('H-4', self.page())
        out = self.root / 'linked'
        self.build(linked=True, out=out)
        linked = self.page(out=out)
        self.assertIn('household-table', linked)
        self.assertIn('has not been checked against the page yet', linked)

    def test_a_household_of_only_withheld_people_shows_no_section(self):
        household = ('\n## Household\n\n```yaml\ncolumns: [Name, Age]\nrows:\n'
                     f'  - person: "[[{LIVE}|Walter Livesey]]"\n    answers: ["Livesey, Walter", 19]\n```\n')
        self.seed_census(household=household)
        self.build()
        page = self.page()
        self.assertNotIn('id="household"', page)
        self.assertNotIn('Livesey', page)

    def test_a_column_only_a_withheld_person_answered_is_not_shown(self):
        household = ('\n## Household\n\n```yaml\ncolumns: [Name, Age, Naturalization]\nrows:\n'
                     f'  - person: "[[{THOMAS}|Thomas Edward Hartley]]"\n    answers: ["Hartley, Thomas", 52, ""]\n'
                     f'  - person: "[[{LIVE}|Walter Livesey]]"\n    answers: ["Livesey, Walter", 19, Al]\n```\n')
        self.seed_census(household=household)
        self.build()
        table = self.page()
        table = table[table.index('household-table'):table.index('</table>', table.index('household-table'))]
        self.assertNotIn('Naturalization', table)


class TranscriptionTests(_SourcePage):
    def seed_letter(self):
        self.seed_couple()
        self.source('s-eeeeeeeeee', 'Letter from Margaret', source_type='letter', date='1880')
        self.birth('c-eeeeeeeeee', 's-eeeeeeeeee', MARGARET, '1845')

    def test_the_transcription_shows_with_private_fences_cut(self):
        self.seed_letter()
        self.file('s-eeeeeeeeee', 'documents/letters/letter-transcript_s-eeeeeeeeee.txt', 'transcript',
                  text='Dear sister,\nThe wheat is in.\n<!-- private -->Aunt owes us money.<!-- /private -->\n')
        self.build()
        page = self.page('s-eeeeeeeeee')
        self.assertIn('<h2 id="transcription">Transcription</h2>', page)
        self.assertIn('Dear sister,\nThe wheat is in.', page)
        self.assertNotIn('owes us money', page)

    def test_an_unchecked_ai_reading_is_not_shown(self):
        self.seed_letter()
        self.file('s-eeeeeeeeee', 'documents/letters/letter-transcript_s-eeeeeeeeee.txt', 'transcript',
                  text='# Transcript\n\nDear sister, the wheat is in.\n\n'
                       '<!-- AI-DRAFT 2026-11-30 some-model - transcript of letter.jpg; '
                       'not yet checked against the image by a human -->\n')
        self.build()
        page = self.page('s-eeeeeeeeee')
        self.assertNotIn('wheat', page)
        self.assertNotIn('AI-DRAFT', page)

    def test_a_translation_shows_under_its_own_heading_and_the_language_is_marked(self):
        self.seed_letter()
        path = self.root / 'sources/letter/src_s-eeeeeeeeee.md'
        path.write_bytes(path.read_text(encoding='utf-8').replace(
            'source_type: letter', 'source_type: letter\noriginal_language: de').encode('utf-8'))
        self.file('s-eeeeeeeeee', 'documents/letters/l-transcript_s-eeeeeeeeee.txt', 'transcript',
                  text='Liebe Schwester')
        self.file('s-eeeeeeeeee', 'documents/letters/l-translation_s-eeeeeeeeee.txt', 'translation',
                  text='Dear sister')
        self.build()
        page = self.page('s-eeeeeeeeee')
        self.assertIn('<div class="transcript" lang="de">Liebe Schwester</div>', page)
        self.assertIn('<h2 id="translation">Translation</h2>', page)
        self.assertIn('Dear sister', page)

    def test_the_words_of_a_recording_that_may_not_play_stay_home(self):
        self.seed_letter()
        self.file('s-eeeeeeeeee', 'documents/interviews/talk_s-eeeeeeeeee.mp3', 'recording')
        self.file('s-eeeeeeeeee', 'documents/interviews/talk-transcript_s-eeeeeeeeee.txt', 'transcript',
                  text='We moved to Fairview the spring Walter was born.')
        self.build()
        self.assertNotIn('the spring Walter was born', self.page('s-eeeeeeeeee'))
        out = self.root / 'linked'
        self.build(linked=True, out=out)
        self.assertIn('the spring Walter was born', self.page('s-eeeeeeeeee', out=out))

    @unittest.skipUnless(site._PIL_AVAILABLE, 'Pillow not installed')
    def test_a_scan_with_no_transcription_says_so(self):
        from PIL import Image
        self.seed_letter()
        img = self.root / 'documents' / 'letters' / 'letter_s-eeeeeeeeee.jpg'
        img.parent.mkdir(parents=True, exist_ok=True)
        Image.new('RGB', (60, 40), (90, 90, 90)).save(img)
        self.conn.execute('INSERT INTO source_files(source_id, path, role, is_primary) '
                          'VALUES (?,?,?,1)', ('s-eeeeeeeeee', 'documents/letters/letter_s-eeeeeeeeee.jpg', None))
        self.build()
        self.assertIn('Not transcribed yet.', self.page('s-eeeeeeeeee'))


class NotesTests(_SourcePage):
    """A source's `## Notes` are the owner's working notes (often tool-written
    page text and lists of people not yet sorted out): by his decision they
    never reach a shared copy. Only the workbench shows them, to edit."""

    def seed_notes(self):
        self.seed_couple()
        self.body('s-bbbbbbbbbb',
                  '\n## Notes\n\nCaptured from the county index page; ask Aunt Rose about the '
                  'Quayle cousins.\n', source_type='vital-record')

    def test_the_shared_site_shows_none_of_a_sources_notes(self):
        self.seed_notes()
        self.build()
        page = self.page('s-bbbbbbbbbb')
        self.assertIn('Margaret Cole birth register', page)
        for word in ('county index page', 'Aunt Rose', 'Quayle', 'Notes on this record'):
            self.assertNotIn(word, page)

    def test_the_workbench_shows_them_under_research_notes(self):
        self.seed_notes()
        out = self.root / 'workbench'
        self.conn.commit()
        with unittest.mock.patch.object(site, '_today', return_value='2026-06-15'):
            site.run_site(self.root, out, linked=True, workbench=True)
        page = self.page('s-bbbbbbbbbb', out=out)
        self.assertIn('Research Notes', page)
        self.assertIn('ask Aunt Rose about the Quayle cousins', page)


class HeadTests(_SourcePage):
    def test_kind_line_repository_word_and_reliability_in_plain_words(self):
        self.seed_census()
        self.build()
        page = self.page()
        self.assertIn('<p class="page-kind">Source, Census</p>', page)
        self.assertIn('Held at</dt><dd>National Archives</dd>', page)
        self.assertIn('<dd>Original record, firsthand and secondhand information</dd>', page)
        self.assertIn('data-cite-copy hidden', page)
        self.assertIn('vendor/fha-source.js', page)

    def test_a_newspaper_is_held_somewhere_like_any_record(self):
        # `repository:` says where the clipping was found (Ancestry.com,
        # "family collection"), not the paper it was printed in.
        self.seed_couple()
        self.source('s-eeeeeeeeee', 'Wedding notice', source_type='newspaper', date='1866')
        self.conn.execute("UPDATE sources SET repository = 'Fairview Champion' WHERE id = 's-eeeeeeeeee'")
        self.claim('c-eeeeeeeeee', 's-eeeeeeeeee', 'marriage', '1866', [THOMAS, MARGARET],
                   roles={THOMAS: 'spouse', MARGARET: 'spouse'})
        self.build()
        page = self.page('s-eeeeeeeeee')
        self.assertIn('Held at</dt><dd>Fairview Champion</dd>', page)
        self.assertNotIn('Published in', page)

    def test_the_scan_pages_through_every_picture_main_image_first(self):
        self.seed_couple()
        for name, role, primary in (('back.jpg', 'back', 0), ('front.jpg', 'front', 0),
                                    ('page-2.jpg', 'page-2', 0)):
            path = self.root / 'photos' / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'x')
            self.conn.execute('INSERT INTO source_files(source_id, path, role, is_primary) '
                              'VALUES (?,?,?,?)', ('s-bbbbbbbbbb', f'photos/{name}', role, primary))
        out = self.root / 'linked'
        self.build(linked=True, out=out)
        page = self.page('s-bbbbbbbbbb', out=out)
        pages = re.findall(r'data-scan-page="\d+" data-src="[^"]*?([\w-]+\.jpg)"', page)
        self.assertEqual(pages, ['front.jpg', 'back.jpg', 'page-2.jpg'])
        self.assertIn('Page 1 of 3', page)
        self.assertIn('data-zoom="in"', page)


class DataFileTests(unittest.TestCase):
    """The census-year files in tools/census_fields/ read, and say only
    what the page can use."""

    def test_every_file_reads_and_every_field_is_in_a_known_group(self):
        files = sorted(FIELDS_DIR.glob('*.json'))
        self.assertTrue(files)
        for path in files:
            with self.subTest(path.name):
                self.assertRegex(path.stem, r'^\d{4}$')
                data = json.loads(path.read_text(encoding='utf-8'))
                self.assertTrue(data['census'])
                headings = set()
                for f in data['fields']:
                    self.assertIn(f['group'], site._CENSUS_GROUPS)
                    for h in [f['heading'], *f.get('also', [])]:
                        key = site._census_heading_key(h)
                        self.assertNotIn(key, headings, f'{h} is listed twice')
                        headings.add(key)
                    for t in f.get('supports', []):
                        self.assertIn(t, ('birth', 'death', 'marriage', 'baptism', 'burial',
                                          'residence', 'census', 'occupation', 'education',
                                          'military', 'immigration', 'divorce', 'name',
                                          'relationship', 'event', 'note'))
                self.assertIsNotNone(site._census_fields(path.stem))

    def test_headings_match_whatever_their_case_and_punctuation(self):
        fields = site._census_fields('1880')['by_heading']
        for written in ("Father's birthplace", 'FATHERS BIRTHPLACE', 'Place of birth of father'):
            self.assertIn(site._census_heading_key(written), fields, written)
        self.assertIsNone(site._census_fields('1885'))
        self.assertIsNone(site._census_fields('188X'))


@unittest.skipUnless(shutil.which('node'), 'node is not installed')
class ScriptTests(unittest.TestCase):
    def test_the_script_parses(self):
        r = subprocess.run(['node', '--check', str(SOURCE_JS)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == '__main__':
    unittest.main()
