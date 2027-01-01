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

import html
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

HOW_IT_WAS_READ = re.compile(
    r'computer|\bAI\b|\bAI-|unchecked|No one has|not (?:yet |been )*checked|laid (?:this )?out|typed out from', re.I)


def assert_says_nothing_of_how_it_was_read(case, page: str) -> None:
    """No text, tooltip or label on the page says a computer made the words
    or that nobody has checked them (scripts and styles aside)."""
    shown = re.sub(r'<(script|style)\b.*?</\1>|<!--.*?-->', '', page, flags=re.S)
    found = HOW_IT_WAS_READ.search(shown)
    case.assertIsNone(found, shown[max(0, found.start() - 80):found.end() + 80] if found else '')


THOMAS, MARGARET, LIVE, UNK, SECRET, QUIET, STUB, EDITH = (
    base.THOMAS, base.MARGARET, base.LIVE, base.UNK, base.SECRET, base.QUIET, base.STUB,
    base.EDITH)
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
        # How Roland is related to the home person is the relationship
        # page's answer, not the table's.
        self.assertNotIn('Thomas Edward Hartley’s son', table)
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
        main = page[page.index('<main'):page.index('</main>')]
        # The household says nothing of who was left out. The one line under
        # "What this record says" (a claim kept without its sentence, #869)
        # names no one and is the only mention of anything private.
        main = main.replace('Some details are kept private in this copy.', '')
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
        self.assertIn('The family site leaves these answers out.', linked)
        assert_says_nothing_of_how_it_was_read(self, linked)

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
        self.assertIn('>Transcript</h2>', page)
        self.assertIn('Dear sister,\nThe wheat is in.', page)
        self.assertNotIn('owes us money', page)

    OPEN = '<!-- AI-DRAFT 2026-12-01 some-model - transcript of letter.jpg; not yet checked -->'

    def put_transcript(self, text):
        if not getattr(self, '_letter_seeded', False):
            self.seed_letter()
            self._letter_seeded = True
        self.file('s-eeeeeeeeee', 'documents/letters/letter-transcript_s-eeeeeeeeee.md', 'transcript',
                  text=text)

    @staticmethod
    def damage_warnings(res):
        return [m for m in res['messages'] if 'draft marker' in m and 'damaged' in m]

    ACCEPTED = '<!-- AI-ACCEPTED 2026-12-01 some-model (accepted 2026-12-02) -->'

    def both_sites(self):
        shared = self.build()
        linked_dir = self.root / 'linked'
        linked = self.build(linked=True, out=linked_dir)
        return (shared, self.page('s-eeeeeeeeee'),
                linked, self.page('s-eeeeeeeeee', out=linked_dir))

    def test_an_unchecked_ai_reading_shows_as_the_records_words_on_both_sites(self):
        # The marker the tools write: one line after the words.
        self.put_transcript(f'# Transcript\n\nDear sister, the wheat is in.\n\n{self.OPEN}\n')
        shared, shared_page, linked, linked_page = self.both_sites()
        for page in (shared_page, linked_page):
            self.assertIn('Dear sister, the wheat is in.', page)
            assert_says_nothing_of_how_it_was_read(self, page)
            self.assertNotIn('AI-DRAFT', page)
            self.assertNotIn('&lt;!--', page)
        self.assertEqual(self.damage_warnings(shared) + self.damage_warnings(linked), [])

    HEADER = ('# Transcript - Letter from Ruth [s-eeeeeeeeee]\n\n'
              'Read and typed out from letter.jpg by an AI pass. The image is the evidence of '
              'record; this text is an index into it, not a substitute for it. Uncertain readings '
              'are marked in line: `[illegible]`, `[word?]`, `[unclear: a or b]`, `[sic]`.\n\n'
              '[Letter]\n\n')

    def test_the_companion_files_header_is_not_printed_as_the_words(self):
        # A reader sees the letter: not
        # the title again with an archive id, the file's name or its role.
        self.put_transcript(self.HEADER + 'Dear sister, the wheat is in.\n\n' + self.OPEN + '\n')
        _s, shared_page, _l, linked_page = self.both_sites()
        for page in (shared_page, linked_page):
            box = re.search(r'<div class="transcript" data-text-body="transcript"[^>]*>(.*?)</div>',
                            page, re.S).group(1)
            self.assertIn('Dear sister, the wheat is in.', box)
            for stray in ('Transcript - ', 's-eeeeeeeeee', 'letter.jpg', 'Read and typed out',
                          'evidence of record', '[Letter]', 'Uncertain readings'):
                self.assertNotIn(stray, box)
            assert_says_nothing_of_how_it_was_read(self, page)

    def test_the_legend_shows_only_when_a_mark_is_in_the_words(self):
        self.put_transcript(self.HEADER + 'Dear sister, the wheat is in.\n')
        _s, plain, _l, _lp = self.both_sites()
        self.assertNotIn('tr-legend', plain)
        self.put_transcript(self.HEADER + 'Dear [Hartlee?], the wheat is in. Some [illegible] words.\n')
        _s, marked, _l, _lp = self.both_sites()
        legend = re.search(r'<p class="note tr-legend">(.*?)</p>', marked, re.S).group(1)
        self.assertIn('[illegible]', legend)
        self.assertIn('[word?]', legend)
        self.assertNotIn('[sic]', legend)

    def test_a_marker_on_the_first_line_is_never_printed(self):
        self.put_transcript(f'{self.OPEN}\nDear sister, the wheat is in.\n')
        _s, shared_page, _l, linked_page = self.both_sites()
        for page in (shared_page, linked_page):
            self.assertIn('Dear sister, the wheat is in.', page)
            assert_says_nothing_of_how_it_was_read(self, page)

    def test_a_pair_shows_with_no_closing_line(self):
        # An opening line, the words, a closing line: a well-formed unchecked
        # reading, shown like the one-line form, never reported as damaged.
        self.put_transcript(f'{self.OPEN}\nDear sister, the wheat is in.\n<!-- /AI-DRAFT -->\n')
        shared, shared_page, linked, linked_page = self.both_sites()
        for page in (shared_page, linked_page):
            self.assertIn('Dear sister, the wheat is in.', page)
            assert_says_nothing_of_how_it_was_read(self, page)
            self.assertNotIn('AI-DRAFT', page)
            self.assertNotIn('&lt;!--', page)
        self.assertEqual(self.damage_warnings(shared) + self.damage_warnings(linked), [])

    def test_a_pair_on_each_page_shows_every_page(self):
        self.put_transcript(f'{self.OPEN}\n[Page 1]\nFirst words.\n<!-- /AI-DRAFT -->\n\n'
                            f'{self.OPEN}\n[Page 2]\nSecond words.\n<!-- /AI-DRAFT -->\n')
        shared, shared_page, _l, linked_page = self.both_sites()
        for page in (shared_page, linked_page):
            self.assertIn('First words.', page)
            self.assertIn('Second words.', page)
            assert_says_nothing_of_how_it_was_read(self, page)
        self.assertEqual(self.damage_warnings(shared), [])

    def test_a_pair_around_page_one_only_shows_the_whole_reading(self):
        self.put_transcript(f'{self.OPEN}\n[Page 1]\nFirst words.\n<!-- /AI-DRAFT -->\n\n'
                            '[Page 2]\nSecond words.\n')
        _s, shared_page, _l, linked_page = self.both_sites()
        for page in (shared_page, linked_page):
            self.assertIn('First words.', page)
            self.assertIn('Second words.', page)
            assert_says_nothing_of_how_it_was_read(self, page)

    def test_a_checked_or_unmarked_transcript_has_no_note(self):
        for text in (f'{self.ACCEPTED}\nDear sister.\n', 'Dear sister.\n'):
            with self.subTest(text=text):
                self.conn.execute('DELETE FROM source_files')
                self.put_transcript(text)
                _s, shared_page, _l, linked_page = self.both_sites()
                for page in (shared_page, linked_page):
                    self.assertIn('Dear sister.', page)
                    assert_says_nothing_of_how_it_was_read(self, page)
                    self.assertNotIn('AI-ACCEPTED', page)

    def test_a_pair_the_owner_accepted_by_hand_shows_with_no_note(self):
        # He accepts by changing the opening marker; the page must not lose
        # the transcript, the old closing line is never printed, no note.
        for closer in ('<!-- /AI-ACCEPTED -->', '<!-- /AI-DRAFT -->', '<!--/AI-DRAFT end-->'):
            with self.subTest(closer=closer):
                self.conn.execute('DELETE FROM source_files')
                self.put_transcript(f'{self.ACCEPTED}\nDear sister, the wheat is in.\n{closer}\n')
                shared, shared_page, linked, linked_page = self.both_sites()
                for page in (shared_page, linked_page):
                    self.assertIn('Dear sister, the wheat is in.', page)
                    assert_says_nothing_of_how_it_was_read(self, page)
                    self.assertNotIn('AI-ACCEPTED', page)
                    self.assertNotIn('AI-DRAFT', page)
                    self.assertNotIn('&lt;!--', page)
                self.assertEqual(self.damage_warnings(shared) + self.damage_warnings(linked), [])

    NOTES_LABEL = "Transcriber's notes: working notes kept with this file."
    WITH_NOTES = ('> My parents were living in Fairview, so I stayed at home.\n\n'
                  "## Transcriber's notes\n\n"
                  'Claim c-0000000001 joined two separate sentences; corrected 2026-08-16.\n'
                  'The archive has no siblings for him. Same mistake as the conflation found '
                  "on John Hartley's page.\n")

    def test_working_notes_never_reach_the_family_site(self):
        # The issue's repro: the claim id and the research remark are not on
        # the shared page, the record's words are.
        self.put_transcript(self.WITH_NOTES)
        _s, shared_page, _l, linked_page = self.both_sites()
        self.assertIn('My parents were living in Fairview', shared_page)
        for words in ('c-0000000001', 'siblings for him', "Transcriber's notes",
                      'Transcriber&#39;s notes', 'Transcriber’s notes', 'corrected 2026-08-16'):
            self.assertNotIn(words, shared_page)
        self.assertNotIn('transcript-notes', shared_page)

    def test_the_owner_preview_shows_the_notes_under_a_label_after_the_words(self):
        self.put_transcript(self.WITH_NOTES)
        _s, _sp, _l, linked_page = self.both_sites()
        self.assertIn('c-0000000001', linked_page)
        self.assertIn('siblings for him', linked_page)
        label = linked_page.replace('&#39;', "'").index(self.NOTES_LABEL)
        page = linked_page.replace('&#39;', "'")
        self.assertLess(page.index('My parents were living'), label)
        self.assertLess(label, page.index('c-0000000001'))
        self.assertIn('not part of the record', page)
        # The notes sit inside the words' own box, so the text switch hides
        # them with their transcription.
        box = page[page.index('data-text-body="transcript"'):]
        self.assertLess(box.index('c-0000000001'), box.index('</aside>'))

    def test_notes_inside_a_private_fence_cut_everything_after_on_the_family_site(self):
        self.put_transcript('Dear sister, the wheat is in.\n<!-- private -->\n'
                            "## Transcriber's notes\nAunt owes us money.\n<!-- /private -->\n"
                            'Remark after the fence.\n')
        _s, shared_page, _l, linked_page = self.both_sites()
        self.assertIn('Dear sister, the wheat is in.', shared_page)
        self.assertNotIn('owes us money', shared_page)
        self.assertNotIn('Remark after the fence', shared_page)
        self.assertIn('Remark after the fence', linked_page)

    def test_notes_before_the_words_leave_them_off_with_a_build_warning(self):
        # Fail closed: nothing after the heading prints, and the build says
        # why the record lost its words, and what to do.
        self.put_transcript("**Transcriber's notes:**\nAunt Rose Smith (living).\n\n"
                            '[Page 1]\nDear sister, the wheat is in.\n')
        shared = self.build()
        page = self.page('s-eeeeeeeeee')
        self.assertNotIn('Aunt Rose', page)
        self.assertNotIn('Dear sister', page)
        warned = [m for m in shared['messages'] if "Transcriber's notes" in m]
        self.assertEqual(len(warned), 1, shared['messages'])
        self.assertIn('letter-transcript_s-eeeeeeeeee.md', warned[0])
        self.assertIn('end of the file', warned[0])

    def test_notes_after_only_a_title_still_warn(self):
        self.put_transcript("# Letter of 1880\n\n## Transcriber's notes\n\nRe-read.\n\n"
                            '[Page 1]\nDear sister, the wheat is in.\n')
        shared = self.build()
        warned = [m for m in shared['messages'] if "Transcriber's notes" in m]
        self.assertEqual(len(warned), 1, shared['messages'])

    def test_near_miss_note_headings_never_reach_the_family_site(self):
        for heading in ('**Transcriber\'s notes**', "Transcriber's notes:", "## Transcriber's note",
                        "Transcriber's notes\n---", "[Transcriber's notes]",
                        "## Transcriber's notes (2025)", 'Transcription notes'):
            with self.subTest(heading=heading):
                self.conn.execute('DELETE FROM source_files')
                self.put_transcript(f'Dear sister, the wheat is in.\n\n{heading}\n\n'
                                    'Aunt Rose Smith (living).\n')
                self.build()
                page = self.page('s-eeeeeeeeee')
                self.assertIn('Dear sister, the wheat is in.', page)
                self.assertNotIn('Aunt Rose', page)

    def test_an_unchecked_reading_with_notes_drops_the_notes(self):
        self.put_transcript(f'Dear sister, the wheat is in.\n\n{self.OPEN}\n\n'
                            "## Notes on this transcript\n\nc-0000000001 re-read.\n")
        shared, shared_page, _l, _lp = self.both_sites()
        assert_says_nothing_of_how_it_was_read(self, shared_page)
        self.assertIn('Dear sister, the wheat is in.', shared_page)
        self.assertNotIn('c-0000000001', shared_page)
        self.assertEqual(self.damage_warnings(shared), [])

    def test_a_private_fence_in_a_draft_pair_is_cut_on_the_shared_site_only(self):
        self.put_transcript(f'{self.OPEN}\nDear sister.\n<!-- private -->Aunt owes us money.'
                            '<!-- /private -->\n<!-- /AI-DRAFT -->\n')
        _s, shared_page, _l, linked_page = self.both_sites()
        self.assertIn('Dear sister.', shared_page)
        self.assertNotIn('owes us money', shared_page)
        self.assertIn('owes us money', linked_page)
        assert_says_nothing_of_how_it_was_read(self, shared_page)

    def test_the_words_of_a_recording_that_may_not_play_stay_home_whatever_the_marker(self):
        self.seed_letter()
        self.file('s-eeeeeeeeee', 'documents/interviews/talk_s-eeeeeeeeee.mp3', 'recording')
        self.file('s-eeeeeeeeee', 'documents/interviews/talk-transcript_s-eeeeeeeeee.md', 'transcript',
                  text=f'{self.OPEN}\nWe moved to Fairview.\n<!-- /AI-DRAFT -->\n')
        self.build()
        self.assertNotIn('We moved to Fairview', self.page('s-eeeeeeeeee'))
        out = self.root / 'linked'
        self.build(linked=True, out=out)
        self.assertIn('We moved to Fairview', self.page('s-eeeeeeeeee', out=out))
        assert_says_nothing_of_how_it_was_read(self, self.page('s-eeeeeeeeee', out=out))

    def test_the_forms_a_person_might_write_never_show_the_marker(self):
        # Each shows its words alone (a well-formed unchecked reading) or is
        # reported as damaged; none may print the marker.
        o, c = self.OPEN, '<!-- /AI-DRAFT -->'
        forms = {
            'plain pair': f'{o}\nDear sister.\n{c}\n',
            'closer with no inner spaces': f'{o}\nDear sister.\n<!--/AI-DRAFT-->\n',
            'closer with a note': f'{o}\nDear sister.\n<!-- /AI-DRAFT end -->\n',
            'trailing spaces': f'{o}  \nDear sister.\n{c}   \n',
            'indented': f'    {o}\nDear sister.\n    {c}\n',
            'in a blockquote': f'> {o}\n> Dear sister.\n> {c}\n',
            'in a code fence': f'```\n{o}\nDear sister.\n{c}\n```\n',
            'in a private fence': f'<!-- private -->\n{o}\nDear sister.\n{c}\n<!-- /private -->\n',
            'nested pairs': f'{o}\nDear sister.\n{o}\nInner.\n{c}\nMore.\n{c}\n',
            'under a title heading': f'# Transcript\n\n{o}\nDear sister.\n{c}\n',
            'a section heading inside': f'{o}\n## Page 1\nDear sister.\n## Page 2\nMore.\n{c}\n',
            'an accepted marker inside': f'{o}\nDear sister.\n{self.ACCEPTED}\nMore.\n{c}\n',
            'text above the pair': f'Intro words.\n{o}\nDear sister.\n{c}\n',
            'marker at the end': f'Dear sister.\n\n{o}\n',
            'bare words in the text': 'Dear sister. This AI-DRAFT is mine.\n',
            'a closer and nothing else': f'Dear sister.\n{c}\n',
        }
        self.seed_letter()
        rel = 'documents/letters/letter-transcript_s-eeeeeeeeee.md'
        for what, text in forms.items():
            with self.subTest(what):
                self.conn.execute('DELETE FROM source_files')
                self.file('s-eeeeeeeeee', rel, 'transcript', text=text)
                shared, shared_page, _l, linked_page = self.both_sites()
                for page in (shared_page, linked_page):
                    assert_says_nothing_of_how_it_was_read(self, page)
                    self.assertNotIn('AI-DRAFT', page, what)
                if what in ('bare words in the text', 'a closer and nothing else'):
                    self.assertNotIn('Dear sister.', shared_page)
                    self.assertEqual(len(self.damage_warnings(shared)), 1, what)
                elif what == 'in a private fence':
                    self.assertNotIn('Dear sister.', shared_page)   # a private fence is cut
                    self.assertIn('Dear sister.', linked_page)
                else:
                    self.assertIn('Dear sister.', shared_page, what)
                    self.assertEqual(self.damage_warnings(shared), [], what)

    def test_a_marker_missing_its_arrow_never_runs_into_a_private_fence(self):
        # The opening or closing line lost its "-->": it must not run on to the
        # next "-->" (a private fence's), or the fenced text prints on the
        # shared site. Withheld whole, with one warning.
        private = '<!-- private -->Aunt owes us money.<!-- /private -->'
        forms = {
            'opening without its arrow, then a fence':
                f'<!-- AI-DRAFT 2026 model - transcript\nDear sister.\n{private}\nMore words.\n',
            'closing without its arrow, then a fence':
                f'{self.OPEN}\nDear sister.\n<!-- /AI-DRAFT\n{private}',
            'opening without its arrow, then a closing line':
                '<!-- AI-DRAFT 2026 model - transcript\nDear sister.\n<!-- /AI-DRAFT -->\n',
            'opening without its arrow, then a page marker':
                '<!-- AI-DRAFT 2026 model - transcript\nDear sister.\n<!-- page 2 -->\nMore words.\n',
            'a pair on each page, page one without its arrow':
                f'<!-- AI-DRAFT 2026 model\n[Page 1]\nDear sister.\n<!-- /AI-DRAFT -->\n\n'
                f'{self.OPEN}\n[Page 2]\nMore words.\n<!-- /AI-DRAFT -->\n',
        }
        self.seed_letter()
        rel = 'documents/letters/letter-transcript_s-eeeeeeeeee.md'
        for what, text in forms.items():
            with self.subTest(what):
                self.conn.execute('DELETE FROM source_files')
                self.file('s-eeeeeeeeee', rel, 'transcript', text=text)
                shared, shared_page, linked, linked_page = self.both_sites()
                for page in (shared_page, linked_page):
                    for words in ('Aunt owes', 'Dear sister.', 'More words.'):
                        self.assertNotIn(words, page, what)
                self.assertEqual(len(self.damage_warnings(shared)), 1, what)

    def test_a_marker_split_over_lines_shows_no_marker_text(self):
        # A marker comment may span lines when its "-->" ends the line.
        self.put_transcript('Dear sister.\n\n<!--\n  AI-DRAFT 2026-08-16 some-model\n'
                            '  transcript of letter.jpg, pages 1-1\n-->\n')
        shared, shared_page, linked, linked_page = self.both_sites()
        for page in (shared_page, linked_page):
            self.assertIn('Dear sister.', page)
            assert_says_nothing_of_how_it_was_read(self, page)
            self.assertNotIn('AI-DRAFT', page)
            self.assertNotIn('some-model', page)
        self.assertEqual(self.damage_warnings(shared), [])

    def test_a_damaged_marker_is_still_left_off_with_the_build_warning(self):
        self.seed_letter()
        rel = 'documents/letters/letter-transcript_s-eeeeeeeeee.md'
        for what, text in (
                ('words in visible text', 'Dear sister.\nUnchecked AI-DRAFT reading.\n'),
                ('a closing line with no opening', 'Dear sister.\n<!-- /AI-DRAFT -->\n'),
                ('an opening that never closes', '<!-- AI-DRAFT 2026-12-01 m\nDear sister.\n'),
                ('a second closing line', f'{self.OPEN}\nDear sister.\n<!-- /AI-DRAFT -->\n'
                                          '<!-- /AI-DRAFT -->\n')):
            with self.subTest(what):
                self.conn.execute('DELETE FROM source_files')
                self.file('s-eeeeeeeeee', rel, 'transcript', text=text)
                res = self.build()
                self.assertNotIn('Dear sister.', self.page('s-eeeeeeeeee'))
                warns = self.damage_warnings(res)
                self.assertEqual(len(warns), 1, res['messages'])
                self.assertIn(rel, warns[0])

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
        self.assertIn('<div class="transcript" data-text-body="transcript" lang="de"><p>Liebe Schwester</p></div>',
                      page)
        self.assertIn('<h3 id="translation" data-text-head>Translation</h3>', page)
        self.assertIn('Dear sister', page)

    def test_the_transcription_reads_formatted_with_its_lines_and_marks_kept(self):
        self.seed_letter()
        self.file('s-eeeeeeeeee', 'documents/letters/letter-transcript_s-eeeeeeeeee.txt', 'transcript',
                  text='# Letter\n\nDear sister,\n  The **wheat** is in [illegible] and ____.\n'
                       'Say "hello" <b>to</b> all.\n')
        self.build()
        page = self.page('s-eeeeeeeeee')
        self.assertIn('<h3 dir="auto">Letter</h3>', page)
        self.assertNotIn('# Letter', page)
        self.assertIn('<p>Dear sister,\n  The <strong>wheat</strong> is in '
                      '<span class="tr-mark">[illegible]</span> and <span class="tr-blank">____</span>.', page)
        self.assertIn('Say "hello" &lt;b&gt;to&lt;/b&gt; all.', page)   # never tidied, never HTML

    def test_a_right_to_left_language_reads_right_to_left(self):
        self.seed_letter()
        path = self.root / 'sources/letter/src_s-eeeeeeeeee.md'
        path.write_bytes(path.read_text(encoding='utf-8').replace(
            'source_type: letter', 'source_type: letter\noriginal_language: yi').encode('utf-8'))
        self.file('s-eeeeeeeeee', 'documents/letters/l-transcript_s-eeeeeeeeee.txt', 'transcript',
                  text='טייערע שוועסטער')
        self.build()
        self.assertIn('lang="yi" dir="rtl"', self.page('s-eeeeeeeeee'))

    def test_a_recordings_times_play_from_there_and_it_can_follow_along(self):
        self.seed_letter()
        self.file('s-eeeeeeeeee', 'documents/interviews/talk_s-eeeeeeeeee.mp3', 'recording')
        self.file('s-eeeeeeeeee', 'documents/interviews/talk-transcript_s-eeeeeeeeee.txt', 'transcript',
                  text='[00:01:05] We moved to Fairview.\n[01:10] The farm was small.\n')
        out = self.root / 'linked'
        self.build(linked=True, out=out)
        page = self.page('s-eeeeeeeeee', out=out)
        self.assertRegex(page, r'<a class="play-from tr-time" href="[^"]+#t=65" data-audio="rec-1" '
                               r'data-t="65">\[00:01:05\]</a> We moved')
        self.assertIn('data-t="70">[01:10]</a>', page)
        self.assertIn('data-follow-play data-audio="rec-1"', page)
        self.assertIn('id="fha-recording-script"', page)

    def test_a_pdfs_page_headings_open_the_pdf_at_that_page(self):
        self.seed_letter()
        self.file('s-eeeeeeeeee', 'documents/letters/deed_s-eeeeeeeeee.pdf', 'scan', data=b'%PDF-1.4\n')
        self.file('s-eeeeeeeeee', 'documents/letters/deed-transcript_s-eeeeeeeeee.txt', 'transcript',
                  text='## Page 3\nKnow all men\n\n## Page 4\nWitness my hand\n\n## Seal\nL.S.\n')
        out = self.root / 'linked'   # the shared site keeps a PDF home
        self.build(linked=True, out=out)
        page = self.page('s-eeeeeeeeee', out=out)
        # The heading's own number, not its place among the headings.
        self.assertRegex(page, r'id="tr-page-2" data-tr-page="1" dir="auto">Page 4 <a class="tr-page-link" '
                               r'href="[^"]+\.pdf#page=4" target="_blank" rel="noopener" lang="en" '
                               r'dir="ltr">See page 4</a>')

    def test_a_record_page_number_is_not_a_page_of_the_pdf(self):
        # "p. 2055" is the register's own folio; the PDF holds two pages.
        self.seed_letter()
        self.file('s-eeeeeeeeee', 'documents/letters/deed_s-eeeeeeeeee.pdf', 'scan', data=b'%PDF-1.4\n')
        self.file('s-eeeeeeeeee', 'documents/letters/deed-transcript_s-eeeeeeeeee.txt', 'transcript',
                  text='## p. 2055\nKnow all men\n\n## p. 2056\nWitness my hand\n')
        out = self.root / 'linked'
        self.build(linked=True, out=out)
        page = self.page('s-eeeeeeeeee', out=out)
        self.assertEqual(re.findall(r'\.pdf#page=(\d+)', page), ['1', '2'])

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
    def test_a_scan_with_no_transcription_has_no_bare_heading(self):
        # Nothing to read is left out, never a heading over "Not transcribed yet".
        from PIL import Image
        self.seed_letter()
        img = self.root / 'documents' / 'letters' / 'letter_s-eeeeeeeeee.jpg'
        img.parent.mkdir(parents=True, exist_ok=True)
        Image.new('RGB', (60, 40), (90, 90, 90)).save(img)
        self.conn.execute('INSERT INTO source_files(source_id, path, role, is_primary) '
                          'VALUES (?,?,?,1)', ('s-eeeeeeeeee', 'documents/letters/letter_s-eeeeeeeeee.jpg', None))
        self.build()
        page = self.page('s-eeeeeeeeee')
        self.assertNotIn('Not transcribed yet', page)
        self.assertNotIn('id="transcription"', page)

class NothingSaysHowTheWordsWereMadeTests(_SourcePage):
    """No page of either site says a computer read, laid out or translated the
    words, or that no one has checked them, whatever the record holds: the
    owner wants the record there, and the file keeps its marker (#1017). An
    index entry's page also leaves out the website's working details."""

    SID = 's-eeeeeeeeee'
    OPEN = '<!-- AI-DRAFT 2026-12-01 some-model - not yet checked -->'

    def setUp(self):
        super().setUp()
        self.seed_couple()
        self.source(self.SID, 'Hartley death index entry', source_type='death-record', date='1920')
        self.birth('c-eeeeeeeeee', self.SID, MARGARET, '1845')

    def put(self, text, *others):
        self.file(self.SID, 'documents/index/entry-transcript_s-eeeeeeeeee.md', 'transcript', text=text)
        for rel, role in others:
            self.file(self.SID, rel, role)

    def words(self, page):
        return re.search(r'<div class="transcript"[^>]*>(.*?)</div>', page, re.S).group(1)

    def test_no_kind_of_record_says_how_its_words_were_made(self):
        kinds = {
            'a picture': ('documents/index/entry-record_s-eeeeeeeeee.jpg', 'record'),
            'a recording': ('documents/interviews/talk_s-eeeeeeeeee.mp3', 'recording'),
            'an index entry': ('documents/index/entry-site-data_s-eeeeeeeeee.json', 'site-data'),
            'a saved page': ('documents/index/entry_s-eeeeeeeeee.html', 'webpage'),
        }
        combos = {**{k: (v,) for k, v in kinds.items()},
                  'a recording and a picture': (kinds['a recording'], kinds['a picture']),
                  'nothing else': ()}
        for what, others in combos.items():
            with self.subTest(what):
                self.conn.execute('DELETE FROM source_files WHERE source_id = ?', (self.SID,))
                self.put(f'Margarethe Hartley, gestorben 1920.\n\n{self.OPEN}\n', *others)
                self.file(self.SID, 'documents/index/entry-translation_s-eeeeeeeeee.md', 'translation',
                          text=f'Margaret Hartley, died 1920.\n\n{self.OPEN}\n')
                for linked in (False, True):
                    out = self.root / ('linked' if linked else 'shared')
                    self.build(linked=linked, out=out)
                    page = self.page(self.SID, out=out)
                    assert_says_nothing_of_how_it_was_read(self, page)
                    if linked or 'recording' not in what:
                        self.assertIn('<p>Margarethe Hartley, gestorben 1920.</p>', page)
                        self.assertIn('<p>Margaret Hartley, died 1920.</p>', page)

    MERGED = ('Laid out from the 2 site-data files held for this source (the sites\' own data for the '
              'record, as captured; several index entries were merged into this one source). No image of '
              'the original is held, so the original record is the evidence and this text is an index '
              'into what the sites show, not a substitute for it. Seen-It add-on badges captured into '
              'the data are left out.')

    def test_a_merged_index_entry_opens_with_the_records_own_words(self):
        self.put(f'# Transcript - Hartley death index entry [s-eeeeeeeeee]\n\n{self.MERGED}\n\n'
                 '## Index entry 1 of 2 (entry-site-data_s-eeeeeeeeee.json)\n\n'
                 'Name: Margaret Hartley\nVis Status: VISIBLE\nDeath Date: 1920\n\n'
                 '## Index entry 2 of 2 (entry-site-data-b_s-eeeeeeeeee.json)\n\n'
                 f'Name: Margaret Cole Hartley\n\n{self.OPEN}\n',
                 ('documents/index/entry-site-data_s-eeeeeeeeee.json', 'site-data'))
        rel = 'documents/index/entry-transcript_s-eeeeeeeeee.md'
        before = (self.root / rel).read_bytes()
        for linked in (False, True):
            out = self.root / ('linked' if linked else 'shared')
            self.build(linked=linked, out=out)
            page = self.page(self.SID, out=out)
            words = self.words(page)
            self.assertTrue(words.startswith('<h3 dir="auto">Index entry 1 of 2</h3>'), words[:120])
            self.assertIn('<h3 dir="auto">Index entry 2 of 2</h3>', words)
            self.assertIn('Name: Margaret Hartley\nDeath Date: 1920', words)
            for left_out in ('Laid out', 'Seen-It', 'Vis Status', '.json'):
                self.assertNotIn(left_out, words)
        self.assertEqual((self.root / rel).read_bytes(), before)

    def test_every_form_of_the_index_header_goes_and_the_words_stay(self):
        words = 'Laid out in the parlor, she was buried Friday.'
        single = ("Laid out from the site-data file held for this source (the site's own data for the "
                  'record, as captured). No image of the original is held, so the original record is the '
                  'evidence and this text is an index into what the site shows, not a substitute for it.')
        forms = {
            'merged, with the badges sentence': self.MERGED,
            'merged, without it': self.MERGED[:self.MERGED.index(' Seen-It')],
            'one file': single,
            'one file, counted': single.replace('the site-data file', 'the 1 site-data file'),
            'the first sentence alone': 'Laid out from the 3 site-data files held for this source.',
            'wrapped': self.MERGED.replace('No image of the original', 'No image of\nthe original')
                                  .replace(' (the sites', '\n(the sites'),
        }
        for what, header in forms.items():
            for gap in ('\n\n', '\n', ' '):
                with self.subTest(what, gap=gap):
                    self.assertEqual(site._reader_words(header + gap + words), words)

    def test_a_record_that_begins_laid_out_loses_nothing(self):
        for words in ('Laid out the body of Margaret Hartley, 1920.',
                      'Laid out from the 2 surveys held for this county. No image of the original is held.',
                      'Laid out from the site-data files. Fairview, Kansas.',
                      'The plat was laid out from the 2 site-data files held for this source.',
                      'Seen-It add-on badges captured into the data are left out.\n\nMore.'):
            with self.subTest(words):
                self.assertEqual(site._reader_words(words), words)

    def test_the_data_files_name_goes_from_the_index_entry_line_only(self):
        for line, want in (
                ('## Index entry 1 of 2: `hartley-site-data_s-eeeeeeeeee.json`', '## Index entry 1 of 2'),
                ('[Index entry 1 of 2: record-data.json]', '[Index entry 1 of 2]'),
                ('Index entry 2 of 2 (from record-data.json): FamilySearch', 'Index entry 2 of 2: FamilySearch'),
                ('Index entry 2 of 2 (record-data.json, FamilySearch)', 'Index entry 2 of 2 (FamilySearch)'),
                ('**Index entry 2 of 2** - record-data.json', '**Index entry 2 of 2**'),
                ('## Index entry 1 of 2 (Ancestry)', '## Index entry 1 of 2 (Ancestry)'),
                ('Filed as record-data.json', 'Filed as record-data.json')):
            with self.subTest(line):
                self.assertEqual(site._without_site_details(line), want)

    def test_only_a_websites_own_housekeeping_field_goes(self):
        self.assertEqual(
            site._without_site_details(
                '[FamilySearch index entry - Kansas, Census, 1895, AB1C-2DE; from '
                'record-data-site-data_S-1a2b3c4d5e.json and its page snapshot]\n'
                'System Of Origin: VR\nFs Model Ver: 1\nFs Vis Status: SHOWN\nUnique Id: 12\n'
                '[note: from record-data-site-data_S-1a2b3c4d5e.json]\nName: Margaret Hartley'),
            '[FamilySearch index entry - Kansas, Census, 1895, AB1C-2DE]\nName: Margaret Hartley')
        self.assertEqual(site._reader_words(
            "# Transcript - Margaret Hartley\n\nRead and typed out from a.html by an AI pass. These are the "
            "websites' own index entries for\nthe record, as captured.\n\nName: Margaret Hartley"),
            'Name: Margaret Hartley')
        self.assertEqual(site._without_site_details(
            '## Photographs (AI reading by a program, 2026-12-26; not checked by a person)\n## Deed (copy)'),
            '## Photographs\n## Deed (copy)')
        self.assertEqual(site._reader_words(
            '# Transcript - Margaret Hartley\n\nRead and typed out from a.html by an AI pass. The original '
            'record is the evidence;\nthis text is an index into it.\n\nName: Margaret Hartley'),
            'Name: Margaret Hartley')
        for line in ('Vis Status: VISIBLE', '- Vis Status: VISIBLE', '- **Vis Status:** VISIBLE',
                     '**Vis Status**: VISIBLE', '| Vis Status | VISIBLE |', 'VIS_STATUS: VISIBLE'):
            with self.subTest(line):
                self.assertEqual(site._without_site_details(f'Name: Margaret\n{line}\nAge: 75'),
                                 'Name: Margaret\nAge: 75')
        for line in ('Marital Status: Widowed', 'Status: VISIBLE', 'Vis Status', 'Film Number: 5505',
                     'Her vis status: visible to all'):
            with self.subTest(line):
                self.assertEqual(site._without_site_details(line), line)

    def test_the_headers_the_tools_write_go_whole(self):
        dump = ('# Extracted text - Deed [s-eeeeeeeeee]\n\nMachine-extracted from the embedded text layer '
                "of deed_s-eeeeeeeeee.pdf (copy: b) by `fha source extract`. A derived working copy - the PDF "
                "stays the original. Page numbers are this PDF's own, so claim anchors (`anchor: \"page N\"`) "
                'point at its pages; another copy of the same work may number its pages differently.\n\n')
        run_on = ("Words run together on page(s) 2, 3: the PDF's text layer gives no spaces between words "
                  'there, so `fha find --text` will miss phrases on those pages. Read them in the PDF itself '
                  '(or with vision) rather than trusting an empty search.\n\n')
        whisper = ('# Whisper transcript: talk\n\nRecording: talk_s-eeeeeeeeee.mp3\nModel: faster-whisper '
                   "medium\n\nSegments are unlabeled - speaker attribution is a human's (or a review pass's) "
                   'job, matched against the recording. Timestamps reference the original audio file.\n\n')
        words = '[Page 1]\nKnow all men by these presents.'
        for what, header in (('a PDF dump', dump), ('one with words run together', dump + run_on),
                             ('a whisper transcript', whisper),
                             ('typed from a file', 'Transcribed from deed.jpg by an AI pass; not yet checked by a person.\n\n'),
                             ('a file alone', 'Typed out from deed_s-eeeeeeeeee.jpg.\n\n'),
                             ('an AI translation', 'AI translation (some-model, 2026-11-23); unreviewed.\n\n'),
                             ('translated by an AI', 'Translated from the transcript by an AI pass.\n\n')):
            with self.subTest(what):
                self.assertEqual(site._reader_words(header + words), words)

    def test_the_import_recordings_script_still_writes_the_header_the_page_drops(self):
        import importlib.util
        path = ROOT / '.claude/skills/import-recordings/scripts/transcribe_audio.py'
        spec = importlib.util.spec_from_file_location('transcribe_audio_for_site', path)
        script = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(script)
        said = '**[00:00:01]** We came in the spring.'
        self.assertEqual(site._reader_words(script.md_header('talk', 'talk.mp3', 'medium') + said), said)

    IMAGE_NOTICE = ('Read and typed out from will.jpg by an AI pass. The image is the evidence of record; this '
                    'text is an\nindex into it, not a substitute for it. Uncertain readings are marked in line: '
                    '`[illegible]`,\n`[word?]`, `[sic]`.')

    def test_a_notice_goes_whatever_it_opens_with(self):
        # Hand-written headers vary, so the rule is by sentence: at the top of
        # the file, one that says how the text was made goes.
        words = 'In the name of God amen, I Thomas Hartley of Easton.\n\nItem, to my son Caleb.'
        json_name = 'record-data-site-data_s-eeeeeeeeee.json'
        for what, header in {
            'a title with no id': '# Transcript - Will of Thomas Hartley, 1724/5\n\n' + self.IMAGE_NOTICE,
            'a title after a colon': '# Transcript: Will of Thomas Hartley\n\n' + self.IMAGE_NOTICE,
            'a title that ends in transcript': '# Will of Thomas Hartley: transcript\n\n' + self.IMAGE_NOTICE,
            'laid out from a named file':
                f"Laid out from {json_name} (the site's own data for this record, as captured). No image of the\n"
                'original is held, so the original record is the evidence and this text is an index into what the '
                'site shows, not a substitute for it.',
            'an index-only note after it':
                f"Laid out from {json_name} (the site's own data for this record, as captured).\n\n"
                "[note: index-only source. No image of the original was captured; what follows is the website's own\n"
                'index of the record, field by field as the captured page and its site data give it (labels are the\n'
                "site's). Where the site gives a value twice, the second is left out.]",
            'a page reading helped by OCR':
                'AI reading of the page image (helped by OCR), not checked by a '
                'person.',
            'copied from a website':
                'Copied from Example Records results pages by an AI pass on 2026-11-19 (no screenshot: the browser '
                'would not capture one).',
            'a quote block':
                '> **Unreviewed.** Machine transcription (faster-whisper `medium`, run locally on 2026-11-29), not\n'
                '> checked against the audio by a person. Speaker names are an AI reading of what each caller\n'
                '> says.',
            'opening with other words':
                'Transcribed line by line (page image; the page numbers come from its TOML metadata) by an AI pass. '
                'The image is the evidence of record; this text is an index into it, not a substitute for it. '
                'Uncertain readings are marked in line: `[illegible]`.',
            'wrapped before a capital': 'AI reading of the image by the\nAI on 22\nNov 2026, not yet\nchecked by a person.',
            'a rule drawn under it': 'Read by the AI from the image.\n\n---',
            'its legend in a paragraph of its own':
                'Read by the AI from the image.\n\nUncertain readings are marked in line: `[sic]`.',
        }.items():
            with self.subTest(what):
                self.assertEqual(site._reader_words(f'{header}\n\n{words}'), words)

    def test_where_a_record_came_from_stays_when_its_notice_goes(self):
        for text, want in (
                ('Death certificate of Caleb Hartley, from the State Archives (images.example.org/1.gif). Read by '
                 'the AI from the image on 22 Nov 2026; not yet checked by a person.\n\nName: Caleb Hartley',
                 'Death certificate of Caleb Hartley, from the State Archives (images.example.org/1.gif).\n\n'
                 'Name: Caleb Hartley'),
                ('A page of the Cole Bible (the name the attachment was titled as). AI reading of the image by '
                 'some-model on 2 Dec 2026, not yet checked by a person. The names are written Cole and Coale in '
                 'the book.\n\nRuth Cole',
                 'A page of the Cole Bible (the name the attachment was titled as). The names are written Cole and '
                 'Coale in the book.\n\nRuth Cole'),
                ('AI reading of the page image (helped by OCR), not checked by a person. Only the family passage '
                 'is copied.\n\nRuth Cole', 'Only the family passage is copied.\n\nRuth Cole'),
                ('Copy of a deed; read by the AI from the image.\n\nKnow all men', 'Copy of a deed.\n\nKnow all men'),
                ('[note: The left edge is torn. Read by the AI from the image.]\n\nKnow all men',
                 '[note: The left edge is torn.]\n\nKnow all men'),
                ('AI transcription (some-model): Dear sister, the wheat is in.', 'Dear sister, the wheat is in.'),
                ('# Letter from Ruth\n\nRead by the AI from the image.\n\nDear sister,',
                 '# Letter from Ruth\n\nDear sister,'),
                ('> Read by the AI from the image.\n>\n> Dear sister,\n> the wheat is in.',
                 '> Dear sister,\n> the wheat is in.')):
            with self.subTest(text[:40]):
                self.assertEqual(site._reader_words(text), want)

    def test_only_the_top_of_the_file_is_read_for_a_notice(self):
        for words in ('His farm was laid out on the east of the plain.\n\nRead by the AI from the image.',
                      'Page 1 of the will.\n\n' + self.IMAGE_NOTICE,
                      '# Letter from Ruth\n\nDear sister.',
                      '# Translation of the Psalms, a poem\n\nThe Lord is my shepherd.',
                      'This copy was not checked against the original. No image of the original is held.',
                      'Whereas his farm was laid out on the east of the plain, and not yet checked by the surveyor.',
                      'Ai Tanaka read the letter aloud. It was not checked by the teller.',
                      '## Index entry 1 of 1 (record-data.json)\nName: Caleb'):
            with self.subTest(words[:40]):
                self.assertEqual(site._reader_words(words), words)

    def test_a_persons_own_line_that_reads_like_a_notice_stays(self):
        for words in ('Transcribed from the church book by Ruth Cole, 1931.',
                      'Translated by Pastor Lindqvist. The AI marks are the clerk\'s.',
                      'Recording: the Hartley deed.\nModel: Ford, 1921.',
                      'Typed out from the original by the clerk of court.'):
            with self.subTest(words):
                self.assertEqual(site._reader_words(words), words)
        kept = 'Transcribed by the clerk, May 2, 1891.'
        self.assertEqual(site._reader_words('Read and typed out from c.jpg by an AI pass. ' + kept), kept)


class ReadAlongsideTests(_SourcePage):
    """A long letter of several pages: each page heading in the transcription
    finds its page of the scan, by the label the record gives the file, and
    the reader may read with the scan turning beside the text (#704)."""

    def seed_pages(self, copies, text, translation=None, roles=None):
        from PIL import Image
        self.seed_couple()
        self.source('s-eeeeeeeeee', 'Letter from Margaret', source_type='letter', date='1880')
        self.birth('c-eeeeeeeeee', 's-eeeeeeeeee', MARGARET, '1845')
        for n, copy in enumerate(copies):
            rel = f'documents/letters/letter-{n}_s-eeeeeeeeee.jpg'
            img = self.root / rel
            img.parent.mkdir(parents=True, exist_ok=True)
            Image.new('RGB', (60, 40), (20 * n, 90, 90)).save(img)
            self.conn.execute('INSERT INTO source_files(source_id, path, role, copy) VALUES (?,?,?,?)',
                              ('s-eeeeeeeeee', rel, roles[n] if roles else 'page', copy))
        if text is not None:
            self.file('s-eeeeeeeeee', 'documents/letters/letter-transcript_s-eeeeeeeeee.txt', 'transcript',
                      text=text)
        if translation:
            self.file('s-eeeeeeeeee', 'documents/letters/letter-translation_s-eeeeeeeeee.txt',
                      'translation', text=translation)
        self.build()
        return self.page('s-eeeeeeeeee')

    def test_what_it_reads_sits_beside_the_scan_and_the_facts_go_under_the_frame(self):
        page = self.seed_pages(['p1'], '## p. 1' + chr(10) + 'Dear sister' + chr(10) + ('Line' + chr(10)) * 40)
        frame = page[page.index('<div class="source-frame'):page.index('</article>')]
        self.assertIn('has-reads', frame)
        self.assertIn('facts-below', frame)
        self.assertNotIn('has-facts', frame)
        # In the page: the scan, then what the record says, then the words, so
        # a phone (one column) reaches the facts before every page of the text;
        # on a wide screen the facts sit under both columns, full width.
        self.assertLess(frame.index('class="source-record"'), frame.index('id="says"'))
        self.assertLess(frame.index('id="says"'), frame.index('class="section section-transcription source-reads"'))
        self.assertIn('>Transcript</h2>', frame)
        self.assertIn('class="transcript"', frame)
        self.assertNotIn('class="source-top', page)

    def test_a_record_with_no_scan_gives_the_left_to_its_words(self):
        self.seed_couple()
        self.source('s-eeeeeeeeee', 'Letter from Margaret', source_type='letter', date='1880')
        self.birth('c-eeeeeeeeee', 's-eeeeeeeeee', MARGARET, '1845')
        self.file('s-eeeeeeeeee', 'documents/letters/letter-transcript_s-eeeeeeeeee.txt', 'transcript',
                  text='Dear sister')
        self.build()
        page = self.page('s-eeeeeeeeee')
        self.assertIn('source-frame has-record has-reads reads-left facts-below', page)
        self.assertNotIn('class="source-record"', page)
        self.assertIn('>Transcript</h2>', page)
        # What the record says comes before its words in the page.
        self.assertLess(page.index('id="says"'), page.index('id="transcription"'))
        self.assertNotIn('data-viewer', page)
        self.assertNotIn('vendor/fha-viewer.js', page)

    def test_with_neither_scan_nor_words_the_left_is_left_out(self):
        self.seed_couple()
        self.source('s-eeeeeeeeee', 'Letter from Margaret', source_type='letter', date='1880')
        self.birth('c-eeeeeeeeee', 's-eeeeeeeeee', MARGARET, '1845')
        self.build()
        page = self.page('s-eeeeeeeeee')
        self.assertNotIn('has-record', page)
        self.assertNotIn('class="source-record"', page)
        self.assertNotIn('>Transcript<', page)

    def _claims_in_page(self, page):
        says = page[page.index('id="says"'):]
        return says[:says.index('</table>')].count('<tr') - 1

    def test_a_long_list_of_facts_goes_under_the_frame_not_beside_a_short_scan(self):
        self.seed_pages(['p1'], None)
        self.build()
        base = self._claims_in_page(self.page('s-eeeeeeeeee'))
        # Five claims still sit beside the scan; the sixth moves them under it.
        for n in range(5 - base):
            self.claim(f'c-longlist{n}', 's-eeeeeeeeee', 'residence', '1880', [MARGARET])
        self.build()
        page = self.page('s-eeeeeeeeee')
        self.assertEqual(self._claims_in_page(page), 5)
        self.assertIn('has-facts', page)
        self.claim('c-longlist-six', 's-eeeeeeeeee', 'residence', '1881', [MARGARET])
        self.build()
        page = self.page('s-eeeeeeeeee')
        self.assertEqual(self._claims_in_page(page), 6)
        self.assertNotIn('has-facts', page)
        self.assertGreater(page.index('id="says"'), page.index('class="source-record"'))

    def test_a_short_list_stays_beside_a_scan_with_no_words(self):
        page = self.seed_pages(['p1'], None)
        self.assertIn('has-facts', page)

    def test_a_tie_that_is_not_family_never_reads_family_tie(self):
        import _lib
        for nature in sorted(_lib.RELATIONSHIP_NATURES):
            word = site._claim_supports_word('relationship', nature)
            kin = nature not in (_lib.SOCIAL_TIE_SUBTYPES | {'member-of', 'employer', 'employee',
                                                            'enslaver', 'enslaved-by'})
            with self.subTest(nature):
                self.assertEqual(word == 'Family tie', kin, word)
        self.assertEqual(site._claim_supports_word('relationship', None), 'Family tie')
        self.assertEqual(site._claim_supports_word('relationship', 'member-of'), 'Membership')

    def test_a_lodge_roster_page_has_no_family_tie(self):
        from example_site import example_site
        out, _ = example_site(site)
        roster = (out / 'sources' / 's-3m7k9n2p4q.html').read_text(encoding='utf-8')
        self.assertIn('Membership', roster)
        self.assertNotIn('Family tie', roster)

    def test_sections_are_a_step_under_the_title_and_lists_end_with_the_facts(self):
        css = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')
        self.assertRegex(css, r'article\.source h2 \{ font-size: var\(--text-lg\)')
        self.assertRegex(css, r'\nul\.rrows, ul\.prows \{[^}]*max-width: none; \}')
        self.assertIn('.mark-legend .legend-item { display: inline-block; }', css)   # a mark stays beside its meaning

    def test_a_heading_finds_its_page_by_the_label_the_record_gives_it(self):
        page = self.seed_pages(['p2056', 'p2055'], '## p. 2055\nDear sister\n\n## p. 2056\nYour Margaret\n')
        self.assertRegex(page, r'id="tr-page-1" data-tr-page="0" dir="auto">p\. 2055 <a class="tr-page-link" '
                               r'href="[^"]+" target="_blank" rel="noopener" lang="en" dir="ltr" '
                               r'data-scan-goto="1">')
        # A page's picture is described in words, never by the `role:` key.
        self.assertIn('alt="Page 2 of Letter from Margaret, page, copy p2055"', page)
        # Each link names its page, so a screen reader's list tells them apart.
        self.assertIn('data-scan-goto="0">See page 1</a>', page)
        self.assertIn('data-scan-goto="1">See page 2</a>', page)
        self.assertNotIn('See this page', page)
        # There is no "read alongside" switch to offer: the words sit beside
        # the scan already, and turn with it.
        self.assertNotIn('data-alongside', page)
        self.assertNotIn('Read alongside', page)

    def test_a_heading_finds_a_books_page_by_its_role(self):
        page = self.seed_pages([None, None], '## Page 236\nDear sister\n',
                               roles=['page-114', 'page-236'])
        self.assertRegex(page, r'>Page 236 <a class="tr-page-link" [^>]*data-scan-goto="1">')

    def test_a_page_of_a_spread_opens_the_spread(self):
        page = self.seed_pages([None, None], '## Page 317\nA\n\n## Page 318\nB\n',
                               roles=['page-114', 'page-317-318'])
        self.assertRegex(page, r'>Page 317 <a class="tr-page-link" [^>]*data-scan-goto="1">')
        self.assertRegex(page, r'>Page 318 <a class="tr-page-link" [^>]*data-scan-goto="1">')

    def test_a_page_never_saved_opens_no_other_page(self):
        page = self.seed_pages([None, None], '## Page 237\nDear sister\n',
                               roles=['page-114', 'page-236'])
        self.assertNotIn('tr-page-link', page)

    def test_a_sideways_scan_turns_with_the_viewers_rotate_button_and_keeps_its_turn(self):
        page = self.seed_pages([None, None], '## Page 1\nDear sister\n\n## Page 2\nYour Margaret\n')
        root = page[page.index('<div class="ws"'):page.index('>', page.index('<div class="ws"'))]
        self.assertIn('data-viewer-keep-turn', root)
        # The button stays hidden until the script runs, so a page without
        # script offers no Rotate.
        self.assertRegex(page, r'data-viewer-rotate="" hidden>')
        self.assertIn('Rotate a quarter turn (R)', page)
        self.assertRegex(page, r'role="group" aria-label="Scan of Letter from Margaret"')

    def test_without_labels_the_headings_take_the_pages_in_order(self):
        page = self.seed_pages([None, None], 'Dear sister\n\n[Page 1]\nOne\n\n[Page 2]\nTwo\n')
        self.assertIn('<span class="tr-mark">[Page 1]</span> <a class="tr-page-link"', page)
        self.assertIn('data-scan-goto="1">See page 2</a>', page)

    def test_a_text_with_no_page_headings_has_no_page_links(self):
        page = self.seed_pages([None, None], 'Dear sister,\nthe wheat is in.\n')
        self.assertNotIn('tr-page-link', page)
        self.assertIn('data-reads-scroll', page)

    def test_a_translation_shares_the_pane_with_a_switch(self):
        page = self.seed_pages([None, None], '## Page 1\nLiebe\n\n## Page 2\nDeine\n',
                               translation='## Page 1\nDear\n\n## Page 2\nYours\n')
        top = page[page.index('data-source-text'):page.index('</section>', page.index('data-source-text'))]
        self.assertIn('data-show-text="translation"', top)
        self.assertIn('<h3 id="translation" data-text-head>Translation</h3>', top)
        self.assertEqual(page.count('id="translation"'), 1)
        # One fixed heading; the switch under it does the choosing.
        self.assertIn('>Transcript</h2>', top)
        self.assertIn('role="group" aria-label="Which text to show"', top)
        self.assertIn('data-show-text="transcript" aria-pressed="true"', top)


class TranscriptRenderTests(unittest.TestCase):

    def render(self, text, **kw):
        return site._transcript_to_html(text, **kw)

    def test_lines_numbered_from_one_are_an_ordered_list(self):
        html, _ = self.render('1. Ruth\n2. Sam\n')
        self.assertEqual(html, '<ol><li value="1">Ruth</li><li value="2">Sam</li></ol>')

    def test_a_table_takes_its_shape(self):
        html, _ = self.render('| Name | Age |\n|---|---|\n| Ruth | 4 |\n')
        self.assertIn('<thead><tr><th>Name</th><th>Age</th></tr></thead><tbody><tr><td>Ruth</td>', html)

    def test_page_headings_are_found_in_their_usual_spellings(self):
        _, pages = self.render('## p. 2055\na\n\n## Page 3\nb\n\n[sheet 10]\nc\n\n## Folio 4v\nd\n\n## Chapter 2\ne\n')
        self.assertEqual([p['key'] for p in pages], ['2055', '3', '10', '4v'])

    def test_greater_than_lines_are_a_blockquote_not_literal_marks(self):
        # #856: a verbatim extract set apart with ">" showed the marks.
        html, _ = self.render('> **75 Years Ago**\n> *Campus Days as Reviewed by One Who Was There*\n'
                              '> **by John Hartley**\n')
        self.assertEqual(html, '<blockquote><p><strong>75 Years Ago</strong>\n'
                               '<em>Campus Days as Reviewed by One Who Was There</em>\n'
                               '<strong>by John Hartley</strong></p></blockquote>')
        self.assertNotIn('&gt;', html)

    def test_a_blockquote_continues_across_a_quoted_blank_line_and_nests(self):
        html, _ = self.render('> First.\n>\n> Second.\n>> Inner.\n\nAfter.')
        self.assertIn('<blockquote><p>First.</p><p>Second.</p>'
                      '<blockquote><p>Inner.</p></blockquote></blockquote>', html)
        self.assertIn('<p>After.</p>', html)

    def test_a_quote_of_only_bare_marks_shows_nothing(self):
        for text in ('>\n>\n', '>>\n', '> \n>\n'):
            html, _ = self.render(text)
            self.assertNotIn('<blockquote></blockquote>', html)
            self.assertNotIn('<blockquote>', html)

    def test_the_home_card_leaves_out_the_quote_marks(self):
        words = site._article_words('> **75 Years Ago**\n> He came home in 1898.\n>\n> He married in 1902.')
        self.assertNotIn('>', words)
        self.assertEqual(site._opening_lines(words, 40),
                         '**75 Years Ago** He came home in 1898. He married in 1902.')

    def test_a_blockquote_never_lets_html_through(self):
        html, _ = self.render('> <script>x</script> & more\n')
        self.assertNotIn('<script>', html)
        self.assertIn('&lt;script&gt;', html)

    def test_a_plain_whisper_transcript_reads_as_paragraphs(self):
        html, pages = self.render('[00:00:01] Hello.\n[00:00:04] We came in 1920.\n\nThen the war.')
        self.assertEqual(html.count('<p>'), 2)
        self.assertEqual(pages, [])

    def test_a_numbered_line_of_evidence_is_not_a_list(self):
        for text in ('12. März 1890 schrieb er\nund dann kam er heim',
                     '1850. We moved west\nThen the war came'):
            html, _ = self.render(text)
            self.assertEqual(html, '<p>' + text + '</p>', text)

    def test_numbers_that_do_not_count_up_from_one_are_not_a_list(self):
        html, _ = self.render('3. Ruth\n7. Sam\n')
        self.assertEqual(html, '<p>3. Ruth\n7. Sam</p>')

    def test_a_list_inside_a_paragraph_does_not_split_it(self):
        html, _ = self.render('Signed by:\n1. Ruth\n2. Sam')
        self.assertEqual(html, '<p>Signed by:\n1. Ruth\n2. Sam</p>')

    def test_a_hash_before_a_number_or_lowercase_word_is_not_a_heading(self):
        for text in ('# of children: 4', '# 12 Main St'):
            html, _ = self.render(text)
            self.assertEqual(html, '<p>' + text + '</p>', text)

    def test_two_or_more_hashes_make_a_heading_whatever_it_starts_with(self):
        for text, words in (('## 1891 Census', '1891 Census'), ('## 12 March 1890', '12 March 1890'),
                            ('### 2. Item', '2. Item'), ('## «Brief»', '«Brief»')):
            html, _ = self.render(text)
            self.assertNotIn('##', html, text)
            self.assertIn(words + '</h', html, text)
        html, pages = self.render('## [sheet 10]\nc\n')
        self.assertNotIn('##', html)
        self.assertEqual([p['key'] for p in pages], ['10'])

    def test_a_translations_page_headings_have_their_own_ids(self):
        html, pages = self.render('## Page 1\nDear\n', id_prefix='tl')
        self.assertIn('id="tl-page-1"', html)

    def test_a_dash_line_inside_a_paragraph_stays_text(self):
        html, _ = self.render('Signed\n- J. Smith')
        self.assertEqual(html, '<p>Signed\n- J. Smith</p>')

    def test_a_page_label_compares_however_it_is_written(self):
        key = site._page_match_key
        self.assertEqual(key('p2055'), key('p. 2055'))
        self.assertEqual(key('Page 3'), '3')


@unittest.skipUnless(shutil.which('node'), 'node is not installed')
class SourceScriptTests(unittest.TestCase):

    def test_the_page_being_read_is_the_last_heading_above_the_line(self):
        script = ('const s = require(process.argv[1]);'
                  'console.log(JSON.stringify([s.lastAtOrBefore([-300, 100, 900], 250), '
                  's.lastAtOrBefore([10, 20], 5), s.lastAtOrBefore([0, 65, 70], 66)]));')
        r = subprocess.run(['node', '-e', script, str(SOURCE_JS)], capture_output=True,
                           text=True, check=True)
        self.assertEqual(json.loads(r.stdout), [1, -1, 1])

    def node(self, expr):
        script = 'const s = require(process.argv[1]); console.log(JSON.stringify(' + expr + '));'
        r = subprocess.run(['node', '-e', script, str(SOURCE_JS)], capture_output=True,
                           text=True, check=True)
        return json.loads(r.stdout)

    def test_the_words_and_the_scan_turn_together_only_where_they_sit_side_by_side(self):
        # Words that start right of an upright scan turn with it; words under a
        # wide one (or under the full-width viewer) do not.
        self.assertEqual(self.node('[s.sideBySide(700, 732), s.sideBySide(700, 700), '
                                   's.sideBySide(1140, 80)]'), [True, True, False])

    def test_a_page_link_turns_the_scan_here_except_on_a_phone(self):
        # A phone (390px) opens the picture of the page instead.
        self.assertEqual(self.node('[s.roomy(390, 16), s.roomy(767, 16), '
                                   's.roomy(768, 16), s.roomy(1200, 20)]'),
                         [False, False, True, True])

    def test_following_along_stops_once_the_reader_scrolls_away(self):
        # nextFollow(held, readerScrolled, offScreen) -> {held, scroll}
        self.assertEqual(self.node('[s.nextFollow(false, false, false), '   # on screen: nothing to do
                                   's.nextFollow(false, false, true), '     # the words moved on: follow
                                   's.nextFollow(false, true, true), '      # the reader scrolled away: stop
                                   's.nextFollow(true, false, true), '      # and stay stopped
                                   's.nextFollow(true, false, false)]'),    # even when it comes back
                         [{'held': False, 'scroll': False}, {'held': False, 'scroll': True},
                          {'held': True, 'scroll': False}, {'held': True, 'scroll': False},
                          {'held': True, 'scroll': False}])

    def test_the_page_to_show_is_the_one_whose_part_of_the_words_is_at_the_top(self):
        # pageToRead(tops, pages, line): tops of the page headings in the
        # box, the scan page each opens, the reading line.
        self.assertEqual(self.node('[s.pageToRead([-300, 100, 900], [0, 1, 2], 250), '
                                   's.pageToRead([40, 500], [3, 4], 10), s.pageToRead([], [], 10)]'),
                         [1, 3, None])


class RecordViewerStyleTests(unittest.TestCase):
    """What the stylesheet promises the record's viewer and its words."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.css = re.sub(r'/\*.*?\*/', '', (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8'),
                         flags=re.S)

    def test_the_old_scan_viewer_is_gone(self):
        for old in ('.scan-view', '.source-scan', 'ol.scan-pages', '.scan-tools', '.tool-group',
                    '.is-alongside', '.is-beside-scan'):
            with self.subTest(old):
                self.assertNotIn(old, self.css)

    def test_the_words_scroll_inside_a_box_only_beside_the_scan(self):
        m = re.search(r'@media screen and \(min-width: 48rem\) \{\s*\.source-frame\.has-reads:not\(\.scan-wide\) \.reads-scroll \{([^}]*)\}', self.css)
        self.assertTrue(m)
        self.assertIn('overflow-y: auto', m.group(1))
        self.assertIn('max-height', m.group(1))
        # The words take the right column, under Key facts and the citation.
        self.assertRegex(self.css, r'\.source-frame\.has-reads:not\(\.scan-wide\) \.source-reads \{ grid-column: 2; grid-row: 3; \}')

    def test_paper_prints_every_page_upright_and_the_words_in_full(self):
        block = re.sub(r'/\*.*?\*/', '', _print_css(), flags=re.S)
        self.assertRegex(block, r'\.source-record \.ws-item\[hidden\]\s*\{[^}]*display:\s*block !important')
        self.assertRegex(block, r'\.ws-item \.ws-frame(?:,[^{]*)?\s*\{[^}]*transform:\s*none !important')
        self.assertRegex(block, r'\.source-reads \.reads-scroll[^{]*\{[^}]*max-height:\s*none')


def _print_css() -> str:
    css = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')
    start = css.index('@media print {\n  @page')
    return css[start:]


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
        self.assertIn('<p class="page-kind has-symbol">Source, Census</p>', page)
        self.assertIn('Held at</dt><dd>National Archives</dd>', page)
        # A relative reads what kind of record it is and who said it, not
        # the genealogist's "secondhand information".
        self.assertIn('Kind of record</dt><dd>Original record · some told by people who were '
                      'there, some heard from others</dd>', page)
        self.assertNotIn('About this record', page)
        self.assertNotIn('Reliability', page)
        self.assertNotIn('secondhand', page)
        self.assertIn('data-cite-copy hidden', page)
        self.assertIn('vendor/fha-source.js', page)
        # The owner's own preview keeps his terms.
        out = self.root / 'linked'
        self.build(linked=True, out=out)
        self.assertIn('Reliability</dt><dd>Original record, firsthand and secondhand information</dd>',
                      self.page(out=out))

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

    def test_a_held_at_of_unknown_prints_no_row(self):
        # A relative never reads "Held at: unknown": the row is left out (#858).
        self.seed_couple()
        self.source('s-eeeeeeeeee', 'Wedding notice', source_type='newspaper', date='1866')
        self.conn.execute("UPDATE sources SET repository = 'unknown' WHERE id = 's-eeeeeeeeee'")
        self.claim('c-eeeeeeeeee', 's-eeeeeeeeee', 'marriage', '1866', [THOMAS, MARGARET],
                   roles={THOMAS: 'spouse', MARGARET: 'spouse'})
        self.build()
        page = self.page('s-eeeeeeeeee')
        self.assertNotIn('Held at', page)
        self.assertNotIn('>unknown<', page)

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
        pages = re.findall(r'<a href="[^"]*?([\w-]+\.jpg)" data-viewer-show="\d+"', page)
        self.assertEqual(pages, ['front.jpg', 'back.jpg', 'page-2.jpg'])
        # A side the record names is named in the chip and the strip, as the
        # photo workshop names a photo's sides; any other page by its number.
        self.assertIn('Front · 1 of 3', page)
        self.assertEqual(re.findall(r'<span class="ws-film-label">([^<]+)</span>', page),
                         ['Front', 'Back', 'Page 3'])
        self.assertIn('data-viewer-zoom="in"', page)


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


def _marks(page: str) -> dict[str, str]:
    """{what the claim says: its mark class} from a page's claims table."""
    return dict((value, mark) for mark, value in re.findall(
        r'<td class="claim-mark(?: mark-(\w+))?">.*?</td>\s*<td>([^<]*)', page, re.S))


class ClaimMarkTests(_SourcePage):
    """Each claim is marked against the conclusion on the page of the
    person it is about, by `fha compare`'s rule."""

    def dated(self, cid, sid, ctype, edtf, lo, hi, persons, roles=None, place=None):
        self.claim(cid, sid, ctype, edtf, persons, roles=roles)
        self.conn.execute('UPDATE claims SET value = ?, date_min = ?, date_max = ?, place_text = ? '
                          'WHERE id = ?', (f'{ctype} {edtf}', lo, hi, place, cid))

    def seed_births(self):
        """Thomas's birth from a register (3 March 1840, Easton), the page's
        conclusion; a census that says about 1840, New York; and an obituary
        that says 1838."""
        self.config(f'root_person: {THOMAS}\n')
        self.person(THOMAS, 'Thomas Edward Hartley', sex='M')
        self.source('s-aaaaaaaaaa', 'Birth register', date='1840')
        self.dated('c-aaaaaaaaaa', 's-aaaaaaaaaa', 'birth', '1840-03-03', '1840-03-03', '1840-03-03',
                   [THOMAS], place='Easton, New York')
        self.source(CENSUS, '1850 census', source_type='census', date='1850')
        self.dated('c-bbbbbbbbbb', CENSUS, 'birth', '1840~', '1839-01-01', '1841-12-31', [THOMAS],
                   place='New York')
        self.dated('c-cccccccccc', CENSUS, 'residence', '1850', '1850-01-01', '1850-12-31', [THOMAS])
        self.source('s-eeeeeeeeee', 'Obituary', source_type='newspaper', date='1920')
        self.dated('c-eeeeeeeeee', 's-eeeeeeeeee', 'birth', '1838', '1838-01-01', '1838-12-31', [THOMAS])

    def test_agrees_less_precise_and_conflicts(self):
        self.seed_births()
        self.build()
        self.assertEqual(_marks(self.page('s-aaaaaaaaaa')), {'birth 1840-03-03': 'agrees'})
        census = self.page(CENSUS)
        self.assertEqual(_marks(census), {'birth 1840~': 'less', 'residence 1850': ''})
        self.assertIn('agrees, but less exact than the person’s page', census)
        self.assertEqual(_marks(self.page('s-eeeeeeeeee')), {'birth 1838': 'conflicts'})
        obituary = self.page('s-eeeeeeeeee')
        # Never colour alone: the words are there for a screen reader, and a
        # legend names only the marks the table uses.
        self.assertIn('<span class="visually-hidden">differs from the person’s page</span>', obituary)
        legend = re.search(r'<p class="note mark-legend">(.*?)</p>', obituary, re.S).group(1)
        self.assertIn('differs from', legend)
        self.assertNotIn('agrees', legend)

    def test_places_written_two_ways_are_marked_by_what_they_say(self):
        self.config(f'root_person: {THOMAS}\n')
        self.person(THOMAS, 'Thomas Edward Hartley', sex='M')
        day = '1840-03-03'
        for n, (letter, place) in enumerate((('a', 'Fairview, Kans.'), ('b', 'Kansas'),
                                             ('c', 'Fairview, Kansas, USA'),
                                             ('d', 'Breton County, Kansas'), ('e', 'Fairview, Missouri'))):
            self.source(f's-{letter * 10}', f'Record {n}', date='1840')
            self.dated(f'c-{letter * 10}', f's-{letter * 10}', 'birth', day, day, day, [THOMAS], place=place)
        self.conn.execute("UPDATE claims SET confidence = 'high' WHERE id = 'c-aaaaaaaaaa'")
        self.build()
        marks = {x: _marks(self.page(f's-{x * 10}'))[f'birth {day}'] for x in 'abcde'}
        # The county record can be neither ticked nor warned about.
        self.assertEqual(marks, {'a': 'agrees', 'b': 'less', 'c': 'agrees', 'd': '', 'e': 'conflicts'})
        self.assertNotIn('agrees with the person', self.page('s-dddddddddd'))
        self.assertNotIn('say-instead', self.page('s-dddddddddd'))
        # One full stop after a place that ends in its own.
        differs = re.sub(r'<[^>]+>', '', self.page('s-eeeeeeeeee'))
        self.assertIn('in Fairview, Kans.', differs)
        self.assertNotIn('Kans..', differs)
        person = re.sub(r'<[^>]+>', '', (self.out / 'persons' / f'{THOMAS}.html').read_text(encoding='utf-8'))
        self.assertIn('The page shows 3 March 1840, Fairview, Kans. Not settled yet.', person)
        self.assertNotIn('Kans..', person)

    def test_a_registered_place_is_held_against_a_written_one(self):
        self.config(f'root_person: {THOMAS}\n')
        self.person(THOMAS, 'Thomas Edward Hartley', sex='M')
        self.conn.execute("INSERT INTO places(id, name, hierarchy) VALUES ('l-7c1a9f4e22', 'Fairview', "
                          "'Fairview, Breton County, Kansas, USA')")
        day = '1840-03-03'
        for letter, place in (('a', None), ('b', 'Breton County, Kansas'),
                              ('c', 'Easton, Washington County, New York')):
            self.source(f's-{letter * 10}', f'Record {letter}', date='1840')
            self.dated(f'c-{letter * 10}', f's-{letter * 10}', 'birth', day, day, day, [THOMAS], place=place)
        self.conn.execute("UPDATE claims SET confidence = 'high', place_id = 'l-7c1a9f4e22' "
                          "WHERE id = 'c-aaaaaaaaaa'")
        self.build()
        marks = {x: _marks(self.page(f's-{x * 10}'))[f'birth {day}'] for x in 'abc'}
        self.assertEqual(marks, {'a': 'agrees', 'b': 'less', 'c': 'conflicts'})

    def test_a_mark_reads_the_fullest_place_as_the_persons_page_does(self):
        # "Breton, Kansas" looks like another town than "Fairview, Kansas"
        # until a third record says Breton is the county.
        self.config(f'root_person: {THOMAS}\n')
        self.person(THOMAS, 'Thomas Edward Hartley', sex='M')
        day = '1840-03-03'
        for letter, place in (('a', 'Fairview, Kansas'), ('b', 'Breton, Kansas'),
                              ('c', 'Fairview, Breton County, Kansas'), ('d', 'Millbrook, Kansas')):
            self.source(f's-{letter * 10}', f'Record {letter}', date='1840')
            self.dated(f'c-{letter * 10}', f's-{letter * 10}', 'birth', day, day, day, [THOMAS], place=place)
        self.conn.execute("UPDATE claims SET confidence = 'high' WHERE id = 'c-aaaaaaaaaa'")
        self.build()
        marks = {x: _marks(self.page(f's-{x * 10}'))[f'birth {day}'] for x in 'abcd'}
        self.assertEqual(marks, {'a': 'agrees', 'b': '', 'c': 'agrees', 'd': 'conflicts'})

    def test_a_place_by_a_past_county_or_another_country_name_agrees(self):
        self.config(f'root_person: {THOMAS}\n')
        self.person(THOMAS, 'Thomas Edward Hartley', sex='M')
        self.conn.execute("INSERT INTO places(id, name, hierarchy) VALUES ('l-7c1a9f4e22', 'Fairview', "
                          "'Fairview, Breton County, Kansas, USA')")
        self.conn.execute("INSERT INTO place_history(place_id, period_edtf, date_min, date_max, hierarchy) "
                          "VALUES ('l-7c1a9f4e22', '../1861', '0001-01-01', '1861-12-31', "
                          "'Fairview, Old County, Kansas, USA')")
        day = '1840-03-03'
        for letter, place in (('a', None), ('b', 'Fairview, Old County, Kansas'),
                              ('c', 'Mercy Hospital'), ('d', 'Breton, Kansas')):
            self.source(f's-{letter * 10}', f'Record {letter}', date='1840')
            self.dated(f'c-{letter * 10}', f's-{letter * 10}', 'birth', day, day, day, [THOMAS], place=place)
        self.conn.execute("UPDATE claims SET confidence = 'high', place_id = 'l-7c1a9f4e22' "
                          "WHERE id = 'c-aaaaaaaaaa'")
        import _lib
        made = []
        start = _lib.PlaceReader.__init__
        with unittest.mock.patch.object(_lib.PlaceReader, '__init__', autospec=True,
                                        side_effect=lambda reader, conn: (made.append(1),
                                                                          start(reader, conn))[1]):
            self.build()
        marks = {x: _marks(self.page(f's-{x * 10}'))[f'birth {day}'] for x in 'abcd'}
        self.assertEqual(marks, {'a': 'agrees', 'b': 'agrees', 'c': '', 'd': ''})
        person = (self.out / 'persons' / f'{THOMAS}.html').read_text(encoding='utf-8')
        self.assertNotIn('records disagree', person)
        # A big registry is read once for the whole build, not once a person.
        self.assertEqual(len(made), 1)

    def test_a_claim_is_used_on_the_page_of_whose_fact_it_is(self):
        self.seed_births()
        self.person(MARGARET, 'Margaret Cole')
        self.person(LIVE, 'Walter Livesey', living='true', sex='M')
        self.claim('c-ffffffffff', 's-aaaaaaaaaa', 'baptism', '1840', [THOMAS, MARGARET, LIVE],
                   roles={THOMAS: 'child', MARGARET: 'parent', LIVE: 'godparent'})
        self.build()
        page = self.page('s-aaaaaaaaaa')
        row = page[page.index('<span class="say-type">Baptism</span>'):]
        used_on = row[:row.index('</td>')]
        self.assertIn('Thomas Edward Hartley', used_on)
        self.assertNotIn('Margaret', used_on)
        self.assertNotIn('Livesey', page)

    def test_the_legend_says_what_an_unmarked_row_means(self):
        # The 1850 census: a less exact birth (~) and a home with no mark.
        # The owner checking evidence must not read the blank as "differs".
        self.seed_births()
        self.build()
        legend = re.search(r'<p class="note mark-legend">(.*?)</p>',
                           self.page(CENSUS), re.S).group(1)
        self.assertIn('no mark: a fact the person’s page does not check', legend)
        self.assertIn('a job', legend)
        # A record whose every row is marked does not explain a blank.
        legend = re.search(r'<p class="note mark-legend">(.*?)</p>',
                           self.page('s-eeeeeeeeee'), re.S).group(1)
        self.assertNotIn('no mark', legend)

    def test_a_record_with_no_marked_claim_has_no_legend(self):
        self.config(f'root_person: {THOMAS}\n')
        self.person(THOMAS, 'Thomas Edward Hartley', sex='M')
        self.source(CENSUS, 'Census', source_type='census', date='1850')
        self.claim('c-cccccccccc', CENSUS, 'residence', '1850', [THOMAS], status='suggested')
        out = self.root / 'linked'
        self.build(linked=True, out=out)
        page = self.page(out=out)
        self.assertIn('residence record', page)
        self.assertNotIn('mark-legend', page)
        self.assertNotIn('class="claim-mark mark-', page)


class RedesignedSourcePageTests(_SourcePage):
    """The page of one record as the redesign lays it out: what differs
    first and saying what the person's page has, the most exact place only,
    people named by their part in the record, related records as shared
    rows (at most four), and the records before and after in date order."""

    dated = ClaimMarkTests.dated
    seed_births = ClaimMarkTests.seed_births

    def test_what_differs_comes_first_and_says_what_the_persons_page_has(self):
        self.seed_births()
        # A second claim on the obituary that agrees, dated before the
        # differing one, must still come after it.
        self.dated('c-ffffffffff', 's-eeeeeeeeee', 'residence', '1850', '1850-01-01', '1850-12-31', [THOMAS])
        self.conn.execute("UPDATE claims SET date_min = '1830-01-01' WHERE id = 'c-ffffffffff'")
        self.build()
        page = self.page('s-eeeeeeeeee')
        says = page[page.index('<section id="says"'):]
        self.assertLess(says.index('birth 1838'), says.index('residence 1850'))
        self.assertRegex(says, r'say-instead">[^<]*<a href="\.\./persons/' + THOMAS + r'\.html">Thomas Edward Hartley</a>'
                               r'&rsquo;s page has <time datetime="1840-03-03">3 March 1840</time> in Easton')
        # A claim that agrees says nothing of the sort.
        census = self.page(CENSUS)
        self.assertNotIn('say-instead', census)

    def test_two_places_are_told_apart(self):
        self.seed_births()
        self.conn.execute("UPDATE claims SET place_text = 'Columbus, Ohio' WHERE id = 'c-cccccccccc'")
        self.conn.execute("UPDATE claims SET place_text = 'Fairview' WHERE id = 'c-bbbbbbbbbb'")
        self.build()
        page = self.page(CENSUS)
        # The household lived in Columbus in 1850; Fairview is where a birth was.
        self.assertRegex(page, r'Place</dt><dd>Columbus, Ohio</dd>')
        self.assertRegex(page, r'Places mentioned</dt><dd>Fairview</dd>')

    def test_a_line_nothing_is_compared_with_has_no_mark(self):
        self.seed_births()
        self.build()
        census = self.page(CENSUS)
        # Residence is not compared with the person's page: no tick.
        self.assertEqual(census.count('class="claim-mark mark-agrees"'), 0)
        self.assertNotIn('agrees with the person', census)

    def test_a_tie_between_associates_is_named_for_what_it_is(self):
        self.seed_births()
        self.person(MARGARET, 'Margaret Cole')
        self.claim('c-gggggggggg', CENSUS, 'relationship', '1850', [THOMAS, MARGARET],
                   roles={THOMAS: 'associate', MARGARET: 'associate'})
        self.conn.execute("UPDATE claims SET subtype = 'associate' WHERE id = 'c-gggggggggg'")
        self.claim('c-hhhhhhhhhh', CENSUS, 'relationship', '1850', [THOMAS, MARGARET],
                   roles={THOMAS: 'spouse', MARGARET: 'spouse'})
        self.build()
        page = self.page(CENSUS)
        self.assertIn('<span class="say-type">Associate</span>', page)
        self.assertEqual(page.count('<span class="say-type">Family tie</span>'), 1)

    def test_the_most_exact_place_only(self):
        self.seed_births()
        self.conn.execute("UPDATE claims SET place_text = 'Easton, Washington County, New York' "
                          "WHERE id = 'c-cccccccccc'")
        self.build()
        page = self.page(CENSUS)
        facts = page[page.index('<dl class="meta">'):page.index('</dl>')]
        self.assertIn('<dt>', facts)
        self.assertIn('Easton, Washington County, New York', facts)
        self.assertNotRegex(facts, r'<dd>New York, ')
        self.assertIn('>Place<', facts.replace('</svg>', '>').replace('</dt>', '<'))

    def test_people_named_are_shared_person_rows_with_their_part_only(self):
        self.seed_census()
        self.build()
        page = self.page()
        named = page[page.index('<section id="people-named"'):]
        named = named[:named.index('</ul>')]
        self.assertNotIn('Livesey', named)
        self.assertEqual(named.count('<li class="prow">'), 3)
        self.assertIn('<small>Head of household</small>', named)

    def test_a_person_row_with_no_page_is_plain_words_and_not_a_link(self):
        import jinja2
        env = jinja2.Environment(loader=jinja2.FileSystemLoader(str(ROOT / 'tools' / 'templates')),
                                 autoescape=True)
        out = env.from_string('{% import "_parts.html" as parts %}{{ parts.person_row(p) }}').render(
            p={'href': '', 'name': 'Ida Wren', 'years': '', 'line': 'Witness · not in the tree yet',
               'face': '', 'drawn': False})
        self.assertIn('<span class="prow-name">Ida Wren</span>', out)
        self.assertNotIn('<a ', out)
        self.assertIn('not in the tree yet', out)

    def test_related_records_are_shared_rows_nearest_first_and_at_most_four(self):
        self.seed_census()
        for n, year in enumerate(('1941', '1942', '1943', '1944', '1945')):
            sid = f's-{"vwxyz"[n] * 10}'
            self.source(sid, f'{year} census, Hartley household', source_type='census', date=year)
            self.claim(f'c-{"vwxyz"[n] * 10}', sid, 'residence', year, [THOMAS], roles={THOMAS: 'head'})
        self.build()
        page = self.page()
        related = page[page.index('<section id="related"'):]
        related = related[:related.index('</section>')]
        self.assertEqual(related.count('<li class="rrow'), 4)
        self.assertIn('Same household', related)
        self.assertNotIn('1945 census', related)    # the farthest in time is the one left out
        self.assertNotIn('fha-related', page)         # the marker is always replaced

    def test_a_record_naming_a_living_person_is_related_and_next_by_its_title(self):
        # Kept for Thomas while it names the living lodger (SPEC 21), it has
        # a page and is listed like any record.
        self.seed_census()
        self.source('s-ffffffffff', '1950 census, Hartley household', source_type='census', date='1950')
        self.claim('c-ffffffffff', 's-ffffffffff', 'residence', '1950', [THOMAS, LIVE],
                   roles={THOMAS: 'head', LIVE: 'household_member'})
        self.build()
        page = self.page()
        self.assertIn('1950 census, Hartley household', page)
        self.assertNotIn('Livesey', page)

    def test_a_title_naming_the_living_lodger_shows_as_written(self):
        # A name is not a tie (owner, 2026-12-10): the title reads as the
        # owner wrote it, and nothing lists, links or labels him.
        self.seed_census()
        self.source('s-ffffffffff', '1950 census, Hartley and Walter Livesey', source_type='census',
                    date='1950')
        self.claim('c-ffffffffff', 's-ffffffffff', 'residence', '1950', [THOMAS, LIVE],
                   roles={THOMAS: 'head', LIVE: 'household_member'})
        self.build()
        self.assertIn('1950 census, Hartley and Walter Livesey', self.page())
        other = self.page('s-ffffffffff')
        self.assertIn('1950 census, Hartley and Walter Livesey</h1>', other)
        self.assertNotIn(LIVE, other)
        self.assertNotIn(f'persons/{LIVE}', other)

    def test_a_census_with_a_living_lodger_keeps_its_date_and_scan(self):
        # Not the lodger's own birth record: its date stays as exact as
        # written, and its scan shows; his row and name stay off the page.
        self.seed_census()
        self.file(CENSUS, 'documents/census/hartley-1940_s-dddddddddd.jpg', None)
        if site._PIL_AVAILABLE:
            from PIL import Image
            Image.new('RGB', (60, 40), (90, 90, 90)).save(
                self.root / 'documents/census/hartley-1940_s-dddddddddd.jpg')
        self.build()
        page = self.page()
        self.assertIn('April 1940', page)
        if site._PIL_AVAILABLE:
            self.assertRegex(page, r'<img[^>]+src="[^"]*media/[^"]+"')
        named = page[page.index('id="people-named"'):]
        self.assertNotIn('Livesey', page)
        self.assertNotIn(LIVE, named)
        self.assertNotIn('Lodger', page)

    def test_previous_and_next_in_date_order(self):
        self.seed_census()
        for sid, title, date in (('s-gggggggggg', 'Wedding notice', '1930'),
                                 ('s-hhhhhhhhhh', 'Obituary', '1950')):
            self.source(sid, title, source_type='newspaper', date=date)
            self.claim('c-' + sid[2:], sid, 'death', date, [THOMAS])
            self.conn.execute('UPDATE sources SET date_min = ? WHERE id = ?', (date + '-01-01', sid))
        self.conn.execute("UPDATE sources SET date_min = '1940-04-01' WHERE id = ?", (CENSUS,))
        self.build()
        page = self.page()
        step = page[page.index('<nav class="source-step"'):]
        self.assertIn('Wedding notice', step[:step.index('step-next')])
        self.assertIn('Obituary', step[step.index('step-next'):])

    def test_earlier_and_later_step_through_the_main_persons_own_records(self):
        # Edith's school notice falls between Thomas's wedding notice and his
        # census, but it says nothing of him: his census steps past it.
        self.seed_census()
        self.person(EDITH, 'Edith Cole')
        for sid, title, date, who in (('s-gggggggggg', 'Wedding notice', '1930', THOMAS),
                                      ('s-schoolnote', 'School notice', '1935', EDITH),
                                      ('s-hhhhhhhhhh', 'Obituary', '1950', THOMAS)):
            self.source(sid, title, source_type='newspaper', date=date)
            self.claim('c-' + sid[2:], sid, 'residence', date, [who])
            self.conn.execute('UPDATE sources SET date_min = ? WHERE id = ?', (date + '-01-01', sid))
        self.conn.execute("UPDATE sources SET date_min = '1940-04-01' WHERE id = ?", (CENSUS,))
        self.build()
        page = self.page()
        step = page[page.index('<nav class="source-step"'):]
        step = step[:step.index('</nav>')]
        self.assertNotIn('School notice', step)
        self.assertIn('Wedding notice', step[:step.index('step-next')])
        self.assertIn('Obituary', step[step.index('step-next'):])
        self.assertIn('Earlier record about Thomas Edward Hartley', step)
        self.assertIn('Later record about Thomas Edward Hartley', step)
        # Edith has no other record, so her notice has no neighbours at all.
        self.assertNotIn('class="source-step"', self.page('s-schoolnote'))

    def test_a_step_gives_the_date_only_when_the_title_does_not(self):
        # "March 1930, Marriage notice, 1930" said the year twice.
        self.seed_census()
        for sid, title, date, first in (('s-gggggggggg', 'Marriage notice, 1930', '1930-03', '1930-03-01'),
                                        ('s-hhhhhhhhhh', 'Obituary', '1950-06', '1950-06-01')):
            self.source(sid, title, source_type='newspaper', date=date)
            self.claim('c-' + sid[2:], sid, 'death', date, [THOMAS])
            self.conn.execute('UPDATE sources SET date_min = ? WHERE id = ?', (first, sid))
        self.conn.execute("UPDATE sources SET date_min = '1940-04-01' WHERE id = ?", (CENSUS,))
        self.build()
        page = self.page()
        step = page[page.index('<nav class="source-step"'):]
        step = step[:step.index('</nav>')]
        self.assertIn('<span>Marriage notice, 1930</span>', step)
        self.assertNotIn('March', step)
        self.assertIn('<span>June 1950, Obituary</span>', step)

    def test_what_counts_as_a_title_that_gives_the_year(self):
        for title, date, given in (
                ('Marriage notice, 1871', '1871-03', True),
                ('1880 U.S. Census', '1880-06', True),
                ('Family notes, typed about 1940', '1940~', True),
                ('Studio portrait c1895', '1895~', True),
                ('Letters from camp, 1914-1918', '1914/1918', True),
                ('Letters of the 1870s', '187X', True),
                # Another year, no year, half of a span, a year for a
                # decade: the date still says something the title does not.
                ('Bible page for a birth in 1840', '1870', False),
                ('Obituary', '1950', False),
                ('Letters from camp, 1914', '1914/1918', False),
                ('Letter of 1870', '187X', False),
                ('Box 18711', '1871', False),
                ('Marriage notice, 1871', '', False)):
            with self.subTest(title=title, date=date):
                self.assertIs(site._title_gives_year(title, site._humanize_edtf(date)), given)

    def test_a_living_person_is_never_the_one_a_shared_page_steps_through(self):
        # Most of the lodge roll is about the living lodger; the shared page
        # steps through Thomas's records and never names the lodger.
        self.seed_census()
        self.source('s-lodgeroll1', 'Lodge roll', source_type='other', date='1945')
        self.claim('c-lodgeroll1', 's-lodgeroll1', 'residence', '1945', [LIVE])
        self.claim('c-lodgeroll2', 's-lodgeroll1', 'occupation', '1945', [LIVE])
        self.claim('c-lodgeroll3', 's-lodgeroll1', 'residence', '1945', [THOMAS])
        self.conn.execute("UPDATE sources SET date_min = '1945-01-01' WHERE id = 's-lodgeroll1'")
        self.conn.execute("UPDATE sources SET date_min = '1940-04-01' WHERE id = ?", (CENSUS,))
        self.build()
        page = self.page('s-lodgeroll1')
        step = page[page.index('<nav class="source-step"'):]
        step = step[:step.index('</nav>')]
        self.assertIn('Earlier record about Thomas Edward Hartley', step)
        self.assertIn('1940 census', step)
        self.assertNotIn('Livesey', page)

    def test_the_citation_is_a_soft_box_with_an_icon_copy_button(self):
        self.seed_census()
        self.build()
        page = self.page()
        self.assertIn('<div class="cite-box">', page)
        self.assertRegex(page, r'data-cite-copy hidden><button type="button" class="ib" aria-label="Copy the citation"')


class SaysRowWordsTests(_SourcePage):
    """The "What this record says" rows name the kind of fact (#861) and,
    where the family site holds a sentence back, say so instead of printing a
    bare name as if it were the fact (#869)."""

    def _says(self, page):
        says = page[page.index('<section id="says"'):]
        return says[:says.index('</table>')]

    def _row(self, page, cid_value):
        says = self._says(page)
        start = says.rindex('<tr', 0, says.index(cid_value))
        return says[start:says.index('</tr>', start)]

    def test_an_event_is_named_by_its_subtype_and_an_office_by_what_it_is(self):
        self.config(f'root_person: {THOMAS}\n')
        self.person(THOMAS, 'Thomas Edward Hartley', sex='M')
        self.source(CENSUS, 'Town record', source_type='other', date='1880')
        for n, (sub, value) in enumerate([('education', 'Studied at Fairview Academy'),
                                          ('photograph', 'Photographed in Easton'),
                                          ('social-security-application', 'Applied for a card')]):
            cid = f'c-event{n}'
            self.claim(cid, CENSUS, 'event', '1880', [THOMAS])
            self.conn.execute('UPDATE claims SET subtype = ?, value = ? WHERE id = ?',
                              (sub, value, cid))
        self.claim('c-office', CENSUS, 'relationship', '1881', [THOMAS])
        self.conn.execute("UPDATE claims SET subtype = 'member-of', "
                          "value = 'clerk of the board of trustees' WHERE id = 'c-office'")
        self.claim('c-member', CENSUS, 'relationship', '1882', [THOMAS])
        self.conn.execute("UPDATE claims SET subtype = 'member-of', "
                          "value = 'member, Fairview Masonic Lodge' WHERE id = 'c-member'")
        self.build()
        page = self.page(CENSUS)
        self.assertNotIn('<span class="say-type">Event</span>', page)
        edu = self._row(page, 'Studied at Fairview Academy')
        self.assertIn('<span class="say-type">Education</span>', edu)
        self.assertIn('for <a', edu)
        photo = self._row(page, 'Photographed in Easton')
        self.assertIn('<span class="say-type">Photograph</span>', photo)
        self.assertRegex(photo, r'say-who">of <a')
        self.assertIn('<span class="say-type">Social security application</span>',
                      self._row(page, 'Applied for a card'))
        office = self._row(page, 'clerk of the board of trustees')
        self.assertIn('<span class="say-type">Office held</span>', office)
        self.assertRegex(office, r'say-who">by <a')
        self.assertIn('<span class="say-type">Membership</span>',
                      self._row(page, 'Fairview Masonic Lodge'))

    def test_only_the_role_itself_makes_a_membership_an_office(self):
        word = lambda v: site._claim_supports_word('relationship', 'member-of', v)  # noqa: E731
        self.assertEqual(word('clerk of the board of trustees'), 'Office held')
        self.assertEqual(word('served as treasurer of the lodge'), 'Office held')
        self.assertEqual(word('President, Fairview Library Society'), 'Office held')
        for plain in ('member, Fairview Masonic Lodge No. 12, raised Master Mason 1882',
                      'member of Elder Street Methodist Church',
                      'member, Grand Army of the Republic, Post 12 (Commander Hall post)',
                      'member, Fairview Masonic Lodge'):
            with self.subTest(plain):
                self.assertEqual(word(plain), 'Membership')

    def test_the_set_aside_list_names_a_claim_by_its_kind_with_the_value(self):
        import inspect
        self.assertIn("_claim_supports_word(r['type'], r['subtype'], r['value'])",
                      inspect.getsource(site._SiteBuilder))

    def _seed_funerals(self):
        self.config(f'root_person: {THOMAS}\n')
        self.person(THOMAS, 'Thomas Edward Hartley', sex='M')
        self.person(MARGARET, 'Margaret Cole')
        self.person(LIVE, 'Walter Livesey', living='true', sex='M')
        self.source(CENSUS, 'Interview', source_type='interview', date='1970')
        # A funeral that names only the dead: shown as written.
        self.claim('c-funeralaa', CENSUS, 'event', '1970', [MARGARET], roles={MARGARET: 'subject'})
        # One whose mourner is still living: kept, without its sentence.
        self.claim('c-funeralbb', CENSUS, 'event', '1971', [THOMAS, LIVE],
                   roles={THOMAS: 'subject', LIVE: 'witness'})
        self.claim('c-funeralcc', CENSUS, 'event', '1972', [THOMAS, LIVE],
                   roles={THOMAS: 'subject', LIVE: 'witness'})
        for cid, value in (('c-funeralaa', 'Margaret Cole funeral service was held at Grace Chapel'),
                           ('c-funeralbb', 'Thomas Hartley funeral, Walter Livesey carried the casket'),
                           ('c-funeralcc', 'Thomas Hartley memorial, Walter Livesey spoke')):
            self.conn.execute("UPDATE claims SET subtype = 'funeral', value = ? WHERE id = ?",
                              (value, cid))

    def test_a_held_back_sentence_is_not_replaced_by_a_bare_name(self):
        self._seed_funerals()
        self.build()
        page = self.page(CENSUS)
        self.assertIn('Margaret Cole funeral service was held at Grace Chapel', page)
        says = self._says(page)
        self.assertNotIn('Livesey', page)
        self.assertNotIn('carried the casket', page)
        rows = says.split('<tr id=')[1:]
        funeral_rows = [r for r in rows if 'Thomas Edward Hartley' in r]
        self.assertEqual(len(funeral_rows), 2)
        for row in funeral_rows:
            # The words of the kind come first; the name is only who it is for.
            self.assertRegex(row, r'<td>\s*Funeral')
            self.assertNotRegex(row, r'<td>\s*<a')
        # Said once for the page, not on every row.
        self.assertEqual(page.count('Some details are kept private in this copy.'), 1)
        # The row that was shown whole needs no apology.
        self.assertNotIn('Some details', self._row(page, 'Grace Chapel'))

    def test_the_owner_preview_shows_every_sentence_and_no_note(self):
        self._seed_funerals()
        out = self.root / 'linked'
        self.build(linked=True, out=out)
        page = self.page(out=out)
        self.assertIn('Walter Livesey carried the casket', page)
        self.assertNotIn('kept private in this copy', page)

    def test_a_page_with_nothing_held_back_has_no_note(self):
        self._seed_funerals()
        self.conn.execute("DELETE FROM claims WHERE id IN ('c-funeralbb', 'c-funeralcc')")
        self.conn.execute("DELETE FROM claim_persons WHERE claim_id IN ('c-funeralbb', 'c-funeralcc')")
        self.build()
        self.assertNotIn('kept private in this copy', self.page(CENSUS))


class PeopleNamedTests(_SourcePage):
    def test_everyone_the_page_may_name_with_their_part_and_tie(self):
        self.seed_census()
        self.person(STUB, 'Stella Stubb', tier='stub')
        for pid in (STUB, LIVE):
            self.conn.execute('INSERT INTO source_people(source_id, person_id) VALUES (?,?)',
                              (CENSUS, pid))
        self.build()
        page = self.page()
        named = page[page.index('<section id="people-named"'):]
        named = named[:named.index('</ul>')]
        self.assertIn('Head of household', named)
        # The part in this record, and a tie only to the record's main person.
        self.assertIn('<small>Son of Thomas Edward Hartley, household member</small>', named)
        # A stub has a page like anyone the shared site shows.
        self.assertIn(f'<a href="../persons/{STUB}.html">Stella Stubb</a>', named)
        self.assertNotIn('Not in the tree yet', named)
        for hidden in ('Livesey', 'Walter', LIVE):
            self.assertNotIn(hidden, page)
        self.assertEqual(named.count('<li class="prow">'), 4)   # Thomas, Margaret, Roland, Stella

    def test_a_role_is_told_relative_to_the_records_main_person_or_not_at_all(self):
        # Thomas heads the census. Roland is his son; a claim that calls
        # Margaret "mentioned, giver" and a "mother-in-law" says nothing a
        # reader can use, and no word is pooled from another claim's other end.
        self.seed_census()
        self.claim('c-rrrrrrrrrr', CENSUS, 'event', '1940', [MARGARET],
                   roles={MARGARET: 'mentioned'})
        self.claim('c-ssssssssss', CENSUS, 'relationship', '1940', [MARGARET, ROLAND],
                   roles={MARGARET: 'mother-in-law', ROLAND: 'giver'})
        self.build()
        page = self.page()
        named = page[page.index('<section id="people-named"'):]
        named = named[:named.index('</ul>')]
        self.assertNotIn('entioned', named)
        self.assertNotIn('in-law', named.lower())
        self.assertNotIn('iver', named)
        self.assertIn('<small>Head of household</small>', named)
        self.assertIn('<small>Son of Thomas Edward Hartley, household member</small>', named)
        self.assertIn('<small>Household member</small>', named)
        self.assertNotIn('<small>Child', named)
        self.assertNotIn('Parent', named)

    def test_roles_that_say_who_did_what_still_show(self):
        # A deed tells seller from buyer; a birth names the physician and the
        # godparent; a wedding the officiant.
        self.seed_census()
        for n, (pid, role) in enumerate(((MARGARET, 'physician'), (ROLAND, 'officiant'),
                                         (THOMAS, 'grantor'))):
            self.claim(f'c-uuuuuuuuu{n}', CENSUS, 'event', '1940', [pid], roles={pid: role})
        self.person(STUB, 'Stella Stubb', tier='stub')
        self.claim('c-vvvvvvvvv0', CENSUS, 'event', '1940', [STUB], roles={STUB: 'grantee'})
        self.claim('c-vvvvvvvvv1', CENSUS, 'event', '1940', [STUB], roles={STUB: 'godparent'})
        self.build()
        page = self.page()
        named = page[page.index('<section id="people-named"'):]
        named = named[:named.index('</ul>')]
        for word in ('Household member, physician', 'household member, officiant', 'Head of household, grantor',
                     'Grantee, godparent'):
            self.assertIn(word, named)

    def test_kin_words_in_any_spelling_never_show_as_a_role(self):
        self.assertTrue(site._people_named_role_hidden('mother in law'))
        for word in ('grandmother', 'Mother in law', 'brother', 'stepson', 'step-son',
                     'step son', 'half sister', 'halfbrother', 'great aunt',
                     'great-grandfather', 'granddaughter', 'nephew', 'niece', 'uncle',
                     'cousin', 'husband', 'wife', 'son', 'daughter', 'father', 'mother',
                     'sister', 'grandson', 'grandfather', 'aunt', 'mentioned', 'giver',
                     'first cousin', 'Second Cousin', 'cousins', 'brothers', 'children',
                     'first cousin once removed', 'great-great-grandmother', 'step-children',
                     'foster son', 'adopted daughter', 'adoptive mother', 'twin brother',
                     'eldest son'):
            self.assertTrue(site._people_named_role_hidden(word), word)
        for word in ('physician', 'officiant', 'grantor', 'grantee', 'godparent',
                     'witness', 'head', 'household_member', 'grand master', 'Grand Juror',
                     'grand marshal', 'steward', 'godmother', 'bride', 'groom', 'widow',
                     'great speaker', 'great chief', 'sponsor', 'godparent', 'godfather', 'godson'):
            self.assertFalse(site._people_named_role_hidden(word), word)

    def test_no_tie_is_drawn_to_a_person_the_page_withholds(self):
        # The living lodger is the main person's child in this claim; the
        # shared page never says so and never names him.
        self.seed_census()
        self.claim('c-tttttttttt', CENSUS, 'relationship', '1940', [LIVE, THOMAS],
                   roles={LIVE: 'child', THOMAS: 'parent'})
        self.build()
        page = self.page()
        self.assertNotIn('Livesey', page)
        self.assertNotIn('Walter', page)
        named = page[page.index('<section id="people-named"'):]
        self.assertEqual(named[:named.index('</ul>')].count('<li class="prow">'), 3)


class PeopleNotInTheTreeTests(_SourcePage):
    """A list of lodge members names people who have no record. The page
    lists them by the name the record gives, as plain words, and never
    prints a code."""

    GHOST1, GHOST2, GHOST3 = 'p-zzzzzzzza1', 'p-zzzzzzzza2', 'p-zzzzzzzza3'

    def seed(self):
        self.config(f'root_person: {THOMAS}\n')
        self.person(THOMAS, 'Thomas Edward Hartley', sex='M')
        extra = (f'people:\n  - "[[{THOMAS}]]"\n  - "Jonas Pike"\n'
                 f'  - "[[{self.GHOST1}|Hiram Coombs]]"\n  - "[[{self.GHOST3}]]"\n')
        self.source('s-lodgelist1', 'Lodge picnic list', source_type='other',
                    date='1885', extra=extra)
        self.claim('c-lodgelist1', 's-lodgelist1', 'residence', '1885',
                   [THOMAS, self.GHOST1, self.GHOST2, self.GHOST3],
                   roles={self.GHOST2: 'witness'})

    def named(self, page):
        named = page[page.index('<section id="people-named"'):]
        return named[:named.index('</ul>')]

    def test_a_name_the_record_gives_is_listed_with_no_link_on_both_builds(self):
        # Hiram has a number but no record, so the shared page counts him as
        # living and leaves him out; Jonas is only a name, and stays.
        self.seed()
        self.build()
        linked = self.root / 'linked'
        self.build(linked=True, out=linked)
        for out, rows in ((self.out, 2), (linked, 3)):       # Thomas, Jonas, Hiram
            named = self.named(self.page('s-lodgelist1', out))
            self.assertIn('Jonas Pike', named)
            self.assertEqual('Hiram Coombs' in named, out == linked)
            self.assertEqual(named.count('<li class="prow">'), rows)
            self.assertNotIn('<a href="../persons/p-zzz', named)
            self.assertIn('Not in the tree yet', named)

    def test_no_page_prints_a_code_or_a_dangling_mark(self):
        self.seed()
        self.build()
        page = self.page('s-lodgelist1')
        for ghost in (self.GHOST1, self.GHOST2, self.GHOST3):
            self.assertNotIn(ghost, page)
        self.assertNotRegex(page, r'<mark>\[p-')
        self.assertNotIn('[p-', page)


class SamePlaceAndTimeTests(_SourcePage):
    """Two records are "Same place and time" when facts in them are at the
    same small place within five years of each other, by the facts' own
    dates, not the dates of the papers they are written on."""

    TOWN, HOUSE = 'l-tttttttttt', 'l-hhhhhhhhhh'
    ANNA = 'p-aaaaaaaaaa'

    def seed(self, place_kind, fact_a='1880', fact_b='1955', persons_b=None):
        self.config(f'root_person: {THOMAS}\n')
        self.person(THOMAS, 'Thomas Edward Hartley', sex='M')
        self.person(MARGARET, 'Margaret Cole')
        self.place(self.TOWN, 'Fairview')
        self.conn.execute('UPDATE places SET kind = ? WHERE id = ?', (place_kind, self.TOWN))
        self.source('s-letterlett', 'Letter written in 1950', source_type='letter', date='1950')
        self.claim('c-letterlett', 's-letterlett', 'residence', fact_a, [THOMAS])
        self.source('s-certcertif', 'Birth certificate, 1955', source_type='vital-record', date='1955')
        self.claim('c-certcertif', 's-certcertif', 'birth', fact_b, persons_b or [MARGARET])
        self.conn.execute('UPDATE claims SET place_id = ?', (self.TOWN,))

    def related(self, sid):
        page = self.page(sid)
        return page[page.index('<section id="related"'):] if '<section id="related"' in page else ''

    def test_records_near_in_date_in_one_town_are_not_related_by_the_town(self):
        self.seed('town')
        self.build()
        self.assertNotIn('Same place and time', self.related('s-letterlett'))
        self.assertNotIn('Same place and time', self.related('s-certcertif'))

    def test_the_papers_own_date_is_not_the_facts_date(self):
        self.seed('address', fact_a='1880', fact_b='1955')
        self.build()
        self.assertNotIn('Birth certificate', self.related('s-letterlett'))

    def test_two_facts_at_one_address_in_the_same_years_are_related(self):
        self.seed('address', fact_a='1953', fact_b='1955')
        self.build()
        rel = self.related('s-letterlett')
        self.assertIn('Birth certificate, 1955', rel)
        self.assertIn('Same place and time', rel)

    def test_a_town_relates_records_that_name_the_same_person(self):
        self.seed('town', fact_a='1953', fact_b='1955', persons_b=[THOMAS])
        self.build()
        self.assertIn('Same place and time', self.related('s-letterlett'))

    def test_equal_distance_records_come_in_date_order(self):
        self.seed('address', fact_a='1950', fact_b='1952')
        for n, (title, yr) in enumerate((('Zed record', '1948'), ('Abe record', '1952'))):
            sid = f's-orderorde{n}'
            self.source(sid, title, source_type='letter', date=yr)
            self.claim(f'c-orderorde{n}', sid, 'residence', yr, [MARGARET])
            self.conn.execute('UPDATE claims SET place_id = ? WHERE id = ?', (self.TOWN, f'c-orderorde{n}'))
        self.build()
        rel = self.related('s-letterlett')
        self.assertLess(rel.index('Zed record'), rel.index('Abe record'))

    def seed_notices(self):
        """A four-line notice of October 1853 at the Hartley farm, a notice
        of the next year there, and a 1936 reminiscence whose one fact at
        the farm spans 185X to 1861 (his parents lived there for years)."""
        self.config(f'root_person: {THOMAS}\n')
        self.person(THOMAS, 'Thomas Edward Hartley', sex='M')
        self.person(MARGARET, 'Margaret Cole')
        self.place(self.HOUSE, 'Hartley farm')
        self.conn.execute("UPDATE places SET kind = 'farm' WHERE id = ?", (self.HOUSE,))
        for sid, title, year, fact in (('s-notice1853', 'Notice, October 1853', '1853', '1853-10'),
                                       ('s-notice1854', 'Notice, May 1854', '1854', '1854-05'),
                                       ('s-memoir1936', 'Reminiscence, 1936', '1936', '185X/1861')):
            self.source(sid, title, source_type='newspaper', date=year)
            self.claim('c-' + sid[2:], sid, 'residence', fact, [THOMAS])
        self.conn.execute("UPDATE claims SET date_min = '1850-01-01', date_max = '1861-12-31' "
                          "WHERE id = 'c-memoir1936'")
        self.conn.execute('UPDATE claims SET place_id = ?', (self.HOUSE,))

    def test_a_fact_spanning_many_years_is_not_the_same_time_as_everything(self):
        self.seed_notices()
        self.build()
        rel = self.related('s-notice1853')
        self.assertIn('Notice, May 1854', rel)
        self.assertNotIn('Reminiscence, 1936', rel)
        self.assertNotIn('Notice, October 1853', self.related('s-memoir1936'))

    def test_a_paper_written_decades_later_is_the_same_place_only(self):
        # The reminiscence's fact at the farm is "185X", nine years wide, so
        # it is near the 1853 notice; but it was written in 1936, so the row
        # says "Same place", never "Same place and time".
        self.seed_notices()
        self.conn.execute("UPDATE claims SET date_min = '1850-01-01', date_max = '1859-12-31' "
                          "WHERE id = 'c-memoir1936'")
        self.build()
        rel = self.related('s-notice1853')
        rows = dict(re.findall(r'>([^<]+)</a><small class="rrow-line">([^<]+?) · ', rel))
        self.assertEqual(rows.get('Notice, May 1854'), 'Same place and time')
        self.assertEqual(rows.get('Reminiscence, 1936'), 'Same place')
        self.assertEqual(dict(re.findall(
            r'>([^<]+)</a><small class="rrow-line">([^<]+?) · ',
            self.related('s-memoir1936'))).get('Notice, October 1853'), 'Same place')

    def test_the_nearest_paper_comes_first_when_both_facts_are_near(self):
        # A 1900 record with a fact of 1853 at the farm, and an 1855 record
        # with a fact of 1856 there: the paper written two years later
        # comes before the one written fifty years later.
        self.seed_notices()
        for sid, title, year, fact in (('s-late190000', 'Recollection, 1900', '1900', '1853'),
                                       ('s-near185500', 'Letter, 1855', '1855', '1856')):
            self.source(sid, title, source_type='letter', date=year)
            self.claim('c-' + sid[2:], sid, 'residence', fact, [THOMAS])
            self.conn.execute('UPDATE claims SET place_id = ? WHERE id = ?',
                              (self.HOUSE, 'c-' + sid[2:]))
        self.build()
        rel = self.related('s-notice1853')
        self.assertLess(rel.index('Notice, May 1854'), rel.index('Letter, 1855'))
        self.assertLess(rel.index('Letter, 1855'), rel.index('Recollection, 1900'))


class RelatedPassTests(_SourcePage):
    """"Related sources" needs other pages' fact counts, so it is drawn after
    every source page is built. That pass must not read the pages back from
    disk (it once took minutes on a big archive), and the small pictures it
    makes belong to the page that shows them."""

    def seed(self):
        from PIL import Image
        self.seed_census()
        self.source('s-vvvvvvvvvv', '1930 census, Hartley household', source_type='census', date='1930')
        self.claim('c-vvvvvvvvvv', 's-vvvvvvvvvv', 'residence', '1930', [THOMAS], roles={THOMAS: 'head'})
        rel = 'documents/census/1930_s-vvvvvvvvvv.jpg'
        img = self.root / rel
        img.parent.mkdir(parents=True, exist_ok=True)
        Image.new('RGB', (60, 40), (90, 90, 20)).save(img)
        self.conn.execute('INSERT INTO source_files(source_id, path, role) VALUES (?,?,?)',
                          ('s-vvvvvvvvvv', rel, 'front'))

    def test_no_page_is_read_back_and_every_page_has_its_rows(self):
        self.seed()
        reads = []
        real = Path.read_text

        def counting(path, *a, **kw):
            if path.suffix == '.html' and path.parent.name == 'sources':
                reads.append(path.name)
            return real(path, *a, **kw)
        with unittest.mock.patch.object(Path, 'read_text', counting):
            self.build()
        self.assertEqual(reads, [])
        page = self.page()
        self.assertIn('1930 census, Hartley household', page)
        self.assertNotIn('fha-related', page)

    def test_a_picture_first_made_for_a_related_row_is_the_pages_own_file(self):
        self.seed()
        self.build()
        import site_changes
        units = site_changes.load_manifest(self.root, self.out)['units']
        thumbs = [f for f in units[f's:{CENSUS}']['files'] if f.startswith('media/thumbs/')]
        self.assertTrue(thumbs, units[f's:{CENSUS}']['files'])


@unittest.skipUnless(__import__('os').environ.get('FHA_SCALE_TESTS') == '1',
                     'scale test, run only on request: set FHA_SCALE_TESTS=1')
class RelatedPassScaleTests(unittest.TestCase):
    """On a made-up archive of hundreds of people and thousands of records,
    drawing every page's related sources takes a small part of the time the
    pages take to build."""

    def test_the_related_pass_is_a_small_part_of_building_the_pages(self):
        import tempfile
        import time
        import make_large_archive
        from index import build_index
        from _lib import load_fha_yaml
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'archive'
            make_large_archive.make_archive(root, people=600, sources=3000)
            build_index(root, load_fha_yaml(root))
            spent = {'pages': 0.0, 'related': 0.0}

            def timed(key, fn):
                def wrapper(*a, **kw):
                    started = time.monotonic()
                    try:
                        return fn(*a, **kw)
                    finally:
                        spent[key] += time.monotonic() - started
                return wrapper
            cls = site._SiteBuilder
            with unittest.mock.patch.object(cls, 'build_source_page',
                                            timed('pages', cls.build_source_page)),                     unittest.mock.patch.object(cls, '_fill_related_sources',
                                               timed('related', cls._fill_related_sources)):
                site.run_site(root, Path(tmp) / 'site')
        self.assertGreater(spent['pages'], 0)
        self.assertLess(spent['related'], 0.25 * spent['pages'], spent)


class RelatedSourcesTests(_SourcePage):
    def test_same_household_as_record_cards_and_where_held_links_nothing(self):
        self.seed_census()
        self.source('s-ffffffffff', '1930 census, Hartley household', source_type='census', date='1930')
        self.claim('c-ffffffffff', 's-ffffffffff', 'residence', '1930', [THOMAS], roles={THOMAS: 'head'})
        for sid, title, year in (('s-gggggggggg', 'Wedding notice', '1866'),
                                 ('s-hhhhhhhhhh', 'Obituary of Thomas', '1941')):
            self.source(sid, title, source_type='newspaper', date=year)
            # Both clippings were found on one website: that is where they
            # are held, not the paper they were printed in.
            self.conn.execute("UPDATE sources SET repository = 'Newspapers.com' WHERE id = ?", (sid,))
            self.claim('c-' + sid[2:], sid, 'death' if year == '1941' else 'marriage', year, [THOMAS],
                       roles={THOMAS: 'deceased' if year == '1941' else 'spouse'})
        self.build()
        census = self.page()
        related = census[census.index('<section id="related"'):]
        related = related[:related.index('</ul>')]
        self.assertIn('1930 census, Hartley household', related)
        self.assertIn('Same household · Census', related)
        self.assertIn('class="rrow', related)   # the shared record row
        notice = self.page('s-gggggggggg')
        self.assertNotIn('Obituary of Thomas', notice)
        self.assertNotIn('Same newspaper', notice)

    def test_a_record_kept_for_the_dead_is_a_card_by_its_safe_title(self):
        self.seed_census()
        # The living lodger is on this census, so its page is kept for the
        # dead (SPEC 21); its title names nobody living, so its card does.
        self.source('s-ffffffffff', '1930 census, Hartley household', source_type='census', date='1930')
        self.claim('c-ffffffffff', 's-ffffffffff', 'residence', '1930', [THOMAS], roles={THOMAS: 'head'})
        self.build()
        page = self.page('s-ffffffffff')
        self.assertIn('1940 census, Hartley household', page)
        self.assertNotIn('Livesey', page)


class SourcesIndexCardTests(_SourcePage):
    def test_a_card_names_where_the_record_is_held_and_how_many_facts_it_gives(self):
        self.seed_couple()
        self.conn.execute("UPDATE sources SET repository = 'Breton County courthouse' "
                          "WHERE id = 's-aaaaaaaaaa'")
        self.build()
        data = base._js_data((self.out / 'data' / 'sources-data.js').read_text(encoding='utf-8'),
                             'FHA_SOURCES')['sources']
        marriages = next(s for s in data if s['title'] == 'Breton County marriages')
        self.assertEqual((marriages['r'], marriages['n']), ('Breton County courthouse', 1))
        page = (self.out / 'sources.html').read_text(encoding='utf-8')
        self.assertIn('<small class="rrow-line">Vital record · Breton County courthouse · '
                      'Margaret Cole, Thomas Edward Hartley</small>', page)
        self.assertRegex(page, r'<span class="rrow-n">1 fact\s*</span>')
        self.assertIn('<option value="pub">By where it is held</option>', page)

    @unittest.skipUnless(shutil.which('node'), 'node is not installed')
    def test_the_browser_writes_the_same_card_line_and_sorts_by_where_held(self):
        self.seed_couple()
        self.conn.execute("UPDATE sources SET repository = 'Breton County courthouse' "
                          "WHERE id = 's-aaaaaaaaaa'")
        self.conn.execute("UPDATE sources SET repository = 'Archive of Ash County' "
                          "WHERE id = 's-bbbbbbbbbb'")
        self.build()
        folder = self.out / 'data'
        names = base._js_data((folder / 'search-data.js').read_text(encoding='utf-8'))
        rows = base._js_data((folder / 'sources-data.js').read_text(encoding='utf-8'),
                             'FHA_SOURCES')['sources']
        index_js = ROOT / 'tools' / 'templates' / 'vendor' / 'fha-index.js'
        script = ('const I = require(process.argv[1]);'
                  'const input = JSON.parse(require("fs").readFileSync(0, "utf8"));'
                  'const cfg = I.sourceConfig(input.names);'
                  'process.stdout.write(JSON.stringify({'
                  ' lines: input.rows.map(r => I.peopleWords(r, input.names)),'
                  ' pub: I.select(input.rows, {sort: "pub"}, cfg).map(r => r.r || "")}));')
        r = subprocess.run(['node', '-e', script, str(index_js)],
                           input=json.dumps({'names': names, 'rows': rows}),
                           capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(r.returncode, 0, r.stderr)
        out = json.loads(r.stdout)
        people = names['people']
        self.assertEqual(out['lines'], [site._people_words(e, people) for e in rows])
        self.assertIn('Margaret Cole, Thomas Edward Hartley', out['lines'])
        self.assertEqual(out['pub'][:2], ['Archive of Ash County', 'Breton County courthouse'])

    @unittest.skipUnless(shutil.which('node'), 'node is not installed')
    def test_where_held_sorts_case_and_spacing_aside_with_unknown_last(self):
        rows = [{'title': 'A', 'year': '1900', 'r': 'unknown'},
                {'title': 'B', 'year': '1900'},
                {'title': 'C', 'year': '1900', 'r': 'ancestry.com'},
                {'title': 'D', 'year': '1890', 'r': 'Zion church'},
                {'title': 'E', 'year': '1880', 'r': ' Ancestry.com'},
                {'title': 'F', 'year': '1870', 'r': 'Unknown '}]
        index_js = ROOT / 'tools' / 'templates' / 'vendor' / 'fha-index.js'
        script = ('const I = require(process.argv[1]);'
                  'const rows = JSON.parse(require("fs").readFileSync(0, "utf8"));'
                  'const cfg = I.sourceConfig({people: [], places: []});'
                  'const sorted = I.select(rows, {sort: "pub"}, cfg);'
                  'const group = cfg.group("pub");'
                  'process.stdout.write(JSON.stringify({'
                  ' order: sorted.map(r => r.title), groups: sorted.map(group)}));')
        r = subprocess.run(['node', '-e', script, str(index_js)], input=json.dumps(rows),
                           capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(r.returncode, 0, r.stderr)
        out = json.loads(r.stdout)
        # The two spellings of Ancestry.com sort together (oldest first), then
        # Zion church; none recorded and "unknown" come last, oldest first.
        self.assertEqual(out['order'], ['E', 'C', 'D', 'F', 'A', 'B'])
        self.assertEqual(out['groups'], ['Ancestry.com', 'Ancestry.com', 'Zion church',
                                         'Not recorded', 'Not recorded', 'Not recorded'])


@unittest.skipUnless(shutil.which('node'), 'node is not installed')
class ScriptTests(unittest.TestCase):
    def test_the_script_parses(self):
        r = subprocess.run(['node', '--check', str(SOURCE_JS)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_the_browsers_person_row_draws_a_name_with_no_page_as_the_macro_does(self):
        js = (ROOT / 'tools' / 'templates' / 'vendor' / 'fha-index.js').read_text(encoding='utf-8')
        row = js[js.index('function personRow'):js.index('api.personRow')]
        self.assertIn("'prow-name'", row)
        self.assertIn('personIcon()', row)
        self.assertIn('if (p.href)', row)
        macro = (ROOT / 'tools' / 'templates' / '_parts.html').read_text(encoding='utf-8')
        self.assertIn('<span class="prow-name">', macro)


if __name__ == '__main__':
    unittest.main()
