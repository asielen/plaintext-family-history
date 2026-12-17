"""
test_site_final_records.py: what a relative reads on a record's own page
(TOOLING 12, "Source"), from the final records audit.

- A proof argument's page shows the argument itself (its question, evidence,
  reasoning and conclusion), cut and linked as a biography is: no
  unaccepted AI draft, no private fence, no living person's name from a
  link, and nothing of the owner's working notes.
- A record kept as a typed text file with no role (an obituary, a family
  Bible register) shows its words under "What it reads", by the rules a
  transcript follows.
- A record that names a living relative and holds a fact the site keeps
  (his obituary, naming his living widow) has its page and its citation
  (SPEC 21), with its title, citation, words and scan as written; the
  widow is never listed, linked or labelled on it, and the record of a
  living person's own birth states its date as a year. A record left out
  only because it
  names a living person reads "Withheld", never "Restricted", which is the
  owner's own mark.

Built from a synthetic index the way tests/test_site_search.py does.
Invented names only.
"""

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import test_site_search as base   # noqa: E402  (its fixture helpers)
import test_site_map as tm        # noqa: E402  (the map's fixture helpers)

site = base.site
THOMAS, MARGARET, LIVE = base.THOMAS, base.MARGARET, base.LIVE
PROOF = 's-pppppppppp'
OBIT = 's-qqqqqqqqqq'
CSS = ROOT / 'design' / 'styles.css'


class _Page(base._Base):
    def page(self, sid, out=None) -> str:
        return ((out or self.out) / 'sources' / f'{sid}.html').read_text(encoding='utf-8')

    def body(self, sid, text: str, source_type) -> None:
        path = self.root / f'sources/{source_type}/src_{sid}.md'
        path.write_bytes((path.read_text(encoding='utf-8') + text).encode('utf-8'))

    def file(self, sid, rel, role, text):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode('utf-8'))
        self.conn.execute('INSERT INTO source_files(source_id, path, role) VALUES (?,?,?)',
                          (sid, rel, role))

    def names(self, sid, *pids):
        for pid in pids:
            self.conn.execute('INSERT INTO source_people(source_id, person_id) VALUES (?,?)',
                              (sid, pid))


ARGUMENT = f'''
## The question

Who were the parents of [[{THOMAS}|Thomas Edward Hartley]]?

## The evidence

1. The 1880 census lists Thomas, 40, born in New York
   [[s-bbbbbbbbbb]].
2. A neighbour, [[{LIVE}|Walter Livesey]], recalls the family.

## The reasoning

The two Thomases agree in name and age.

<!-- private -->Aunt Rose disputes this.<!-- /private -->

<!-- AI-ACCEPTED 2026-11-30 model - reasoning (accepted 2026-12-01) -->

A guess the owner has not read yet. <!-- AI-DRAFT 2026-12-01 model - reasoning -->

## Conclusion

Thomas was the son of the couple in the 1850 household.

## Notes

Ask Aunt Rose about the Quayle cousins.
'''


class ProofArgumentTests(_Page):
    def seed(self, text=ARGUMENT):
        self.seed_couple()
        self.person(LIVE, 'Walter Livesey', living='true', sex='M')
        self.source(PROOF, 'Parents of Thomas - proof argument', source_type='proof-argument',
                    extra='source_class: authored')
        self.claim('c-pppppppppp', PROOF, 'relationship', None, [THOMAS],
                   roles={THOMAS: 'child'})
        self.body(PROOF, text, 'proof-argument')

    def test_the_argument_shows_under_its_own_headings(self):
        self.seed()
        self.build()
        page = self.page(PROOF)
        self.assertIn('>The argument</h2>', page)
        for heading in ('The question', 'The evidence', 'The reasoning', 'Conclusion'):
            self.assertIn(f'<h3>{heading}</h3>', page)
        self.assertIn('Thomas was the son of the couple in the 1850 household.', page)
        self.assertIn('The two Thomases agree in name and age.', page)
        # The evidence reads as a numbered list, each item whole, and the
        # record it cites stands apart from the sentence in parentheses.
        self.assertRegex(page, r'<ol><li>The 1880 census lists Thomas, 40, born in New York\s+'
                               r'\(<a href="s-bbbbbbbbbb\.html">[^<]+</a>\)\.</li>')

    def test_a_cited_record_never_runs_into_the_words_before_it(self):
        self.seed(ARGUMENT.replace(
            '2. A neighbour',
            '2. Both parents were born in New York [[s-bbbbbbbbbb]], [[s-aaaaaaaaaa]].\n'
            '3. The [[s-bbbbbbbbbb|census of 1880]] agrees.\n4. A neighbour'))
        self.build()
        page = self.page(PROOF)
        self.assertRegex(page, r'born in New York \(<a href="s-bbbbbbbbbb\.html">[^<]+</a>, '
                               r'<a href="s-aaaaaaaaaa\.html">[^<]+</a>\)\.')
        # A link with its own words is part of the sentence.
        self.assertIn('The <a href="s-bbbbbbbbbb.html">census of 1880</a> agrees.', page)

    def test_the_argument_title_reads_above_its_parts(self):
        # "The argument" is the section's heading (h2); its parts are h3s set
        # smaller than it, so the page does not read upside down.
        css = CSS.read_text(encoding='utf-8')
        rule = re.search(r'article\.source \.proof-argument \.prose h3 \{([^}]*)\}', css)
        self.assertIsNotNone(rule)
        self.assertIn('font-size: var(--text-base)', rule.group(1))
        self.assertIn('article.source h2 { font-size: var(--text-lg)', css)

    def test_key_facts_call_it_written_reasoning_not_hearsay(self):
        self.seed()
        self.conn.execute("UPDATE claims SET information = 'secondary' WHERE id = 'c-pppppppppp'")
        self.build()
        page = self.page(PROOF)
        self.assertIn('Written reasoning from the records it cites', page)
        self.assertNotIn('heard it from others', page)
        self.assertNotIn('own account', page)

    def test_links_drafts_fences_and_notes_follow_the_biography_rules(self):
        self.seed()
        self.build()
        page = self.page(PROOF)
        self.assertIn(f'<a href="../persons/{THOMAS}.html">Thomas Edward Hartley</a>', page)
        self.assertNotIn('Walter', page)
        self.assertNotIn('Livesey', page)
        self.assertNotIn(LIVE, page)
        self.assertNotIn('A guess the owner has not read yet', page)
        self.assertNotIn('AI-DRAFT', page)
        self.assertNotIn('Aunt Rose', page)
        self.assertNotIn('Quayle', page)

    def test_a_damaged_draft_marker_withholds_the_argument(self):
        self.seed(ARGUMENT.replace('model - reasoning -->', 'model - reasoning'))
        result = self.build()
        page = self.page(PROOF)
        self.assertNotIn('id="argument"', page)
        self.assertNotIn('The two Thomases', page)
        said = [str(m) for m in result['messages']] + [m.text for m in result.messages]
        self.assertTrue(any('draft marker' in m and 'argument' in m for m in said), said)

    def test_another_kind_of_record_shows_no_argument(self):
        self.seed_couple()
        self.body('s-bbbbbbbbbb', '\n## The question\n\nNot an argument.\n', 'vital-record')
        self.build()
        self.assertNotIn('Not an argument', self.page('s-bbbbbbbbbb'))


class TypedRecordWordsTests(_Page):
    def seed(self, text='Mrs. Margaret Hartley died at her home on Tuesday.\n', role=''):
        self.seed_couple()
        self.file('s-bbbbbbbbbb', 'documents/newspaper/obit_s-bbbbbbbbbb.txt', role, text)

    def test_a_typed_record_with_no_role_shows_its_words(self):
        self.seed()
        self.build()
        page = self.page('s-bbbbbbbbbb')
        self.assertIn('>What it reads</h2>', page)
        self.assertIn('Mrs. Margaret Hartley died at her home on Tuesday.', page)
        # Its words are on the page, so Files does not list it again.
        self.assertNotIn('original kept in the archive', page)

    def test_the_older_spelling_transcription_reads_as_a_transcript(self):
        self.seed(role='transcription')
        self.build()
        self.assertIn('died at her home on Tuesday', self.page('s-bbbbbbbbbb'))

    def test_its_words_are_cut_as_a_transcripts_are(self):
        self.seed(text='Margaret died.\n<!-- private -->The estate was in debt.<!-- /private -->\n')
        self.build()
        page = self.page('s-bbbbbbbbbb')
        self.assertIn('Margaret died.', page)
        self.assertNotIn('in debt', page)

    def test_an_unchecked_ai_reading_is_shown_with_a_note(self):
        self.seed(text='Margaret died.\n<!-- AI-DRAFT 2026-12-01 model - transcript -->\n')
        self.build()
        page = self.page('s-bbbbbbbbbb')
        self.assertIn('Margaret died.', page)
        self.assertIn('No one has checked it against the original yet.', page)
        self.assertNotIn('AI-DRAFT', page)

    def test_a_transcript_comes_before_a_typed_file_with_no_role(self):
        self.seed(text='Scanned page notes.\n')
        self.file('s-bbbbbbbbbb', 'documents/newspaper/obit-transcript_s-bbbbbbbbbb.txt',
                  'transcript', 'The checked transcription.\n')
        self.build()
        page = self.page('s-bbbbbbbbbb')
        self.assertIn('The checked transcription.', page)
        self.assertNotIn('Scanned page notes.', page)

    def test_a_restricted_typed_record_has_no_page(self):
        self.seed_couple()
        self.source('s-rrrrrrrrrr', 'Private letter', source_type='letter', restricted=1)
        self.claim('c-rrrrrrrrrr', 's-rrrrrrrrrr', 'residence', '1900', [THOMAS])
        self.file('s-rrrrrrrrrr', 'documents/letter/l_s-rrrrrrrrrr.txt', '', 'Secret words.\n')
        self.build()
        self.assertFalse((self.out / 'sources' / 's-rrrrrrrrrr.html').exists())
        self.assertNotIn('Secret words', ''.join(
            p.read_text(encoding='utf-8') for p in self.out.rglob('*.html')))


class SourceNamingTheLivingTests(_Page):
    """SPEC 21: the source of a kept claim keeps its page and citation; the
    living person on it is never listed, linked or labelled."""

    def seed(self, *, kept=True):
        self.seed_couple()
        self.person(LIVE, 'Walter Livesey', living='true', sex='M')
        self.source(OBIT, 'Obituary - Thomas Edward Hartley', source_type='newspaper',
                    date='1950')
        self.names(OBIT, THOMAS, LIVE)
        if kept:
            # A fact about Thomas alone: kept.
            self.claim('c-qqqqqqqqqq', OBIT, 'death', '1950', [THOMAS],
                       roles={THOMAS: 'deceased'})
        # The tie to the living son: withheld.
        self.claim('c-rrrrrrrrrr', OBIT, 'relationship', None, [LIVE, THOMAS],
                   roles={LIVE: 'child', THOMAS: 'parent'})
        self.conn.execute("UPDATE claims SET value = 'Walter Livesey is the son of Thomas' "
                          "WHERE id = 'c-rrrrrrrrrr'")
        self.file(OBIT, 'documents/newspaper/obit_s-qqqqqqqqqq.txt', '',
                  'Thomas Hartley died. He leaves a son, Walter.\n')

    def test_a_kept_fact_brings_the_page_and_its_citation(self):
        self.seed()
        self.build()
        page = self.page(OBIT)
        self.assertIn('Obituary - Thomas Edward Hartley', page)
        self.assertIn('A citation.', page)
        # Its own words show as printed, naming him (SPEC 21: a name is not
        # a tie)...
        self.assertIn('He leaves a son, Walter.', page)
        # ...and the page never lists, links or labels him.
        self.assertNotIn(LIVE, page)
        self.assertNotIn('Livesey', page)
        self.assertNotIn('is the son of', page)
        self.assertNotIn('Living Person', page)
        thomas = (self.out / 'persons' / f'{THOMAS}.html').read_text(encoding='utf-8')
        self.assertIn(f'{OBIT}.html', thomas)
        self.assertNotIn('Withheld from this publication', thomas)
        self.assertNotIn('Restricted - not included', thomas)
        self.assertNotIn(LIVE, thomas)

    def test_with_no_kept_fact_it_stays_home_and_reads_withheld(self):
        self.seed(kept=False)
        # Thomas's own page cites it from his life story.
        path = self.root / f'people/hartley_{THOMAS}.md'
        path.write_text(path.read_text(encoding='utf-8')
                        + f'\n## Biography\n\nThomas had one son [[{OBIT}]].\n', encoding='utf-8')
        self.build()
        self.assertFalse((self.out / 'sources' / f'{OBIT}.html').exists())
        thomas = (self.out / 'persons' / f'{THOMAS}.html').read_text(encoding='utf-8')
        self.assertIn('Withheld from this publication', thomas)
        self.assertNotIn('Restricted -', thomas)
        self.assertNotIn('Obituary - Thomas', thomas)

    def test_a_restricted_record_still_reads_restricted(self):
        self.seed_couple()
        self.source('s-rrrrrrrrrr', 'Private letter', source_type='letter', restricted=1)
        path = self.root / f'people/hartley_{THOMAS}.md'
        path.write_text(path.read_text(encoding='utf-8')
                        + '\n## Biography\n\nThomas kept a diary [[s-rrrrrrrrrr]].\n',
                        encoding='utf-8')
        self.build()
        thomas = (self.out / 'persons' / f'{THOMAS}.html').read_text(encoding='utf-8')
        self.assertIn('Restricted - not included in this publication', thomas)
        self.assertNotIn('Withheld from this publication', thomas)
        self.assertNotIn('Private letter', thomas)

    def test_a_restricted_and_a_withheld_record_keep_separate_shared_notes(self):
        self.seed(kept=False)
        self.source('s-rrrrrrrrrr', 'Private letter', source_type='letter', restricted=1)
        path = self.root / f'people/hartley_{THOMAS}.md'
        path.write_text(path.read_text(encoding='utf-8')
                        + f'\n## Biography\n\nHe wrote [[s-rrrrrrrrrr]] and died [[{OBIT}]].\n',
                        encoding='utf-8')
        self.build()
        thomas = (self.out / 'persons' / f'{THOMAS}.html').read_text(encoding='utf-8')
        self.assertEqual(len(re.findall(r'aria-label="Source \d+: Restricted', thomas)), 1)
        self.assertEqual(len(re.findall(r'aria-label="Source \d+: Withheld', thomas)), 1)



class RecordPlacesTests(_Page):
    """A place's page and the Places list count the same records, and a
    record's Key facts say where it was made, not every place it mentions."""

    seed = SourceNamingTheLivingTests.seed

    NEW_YORK = 'l-cccccccccc'

    def seed_places(self):
        self.seed()
        self.place(base.KANSAS, 'Fairview')
        self.place(self.NEW_YORK, 'New York')
        # Margaret's death and Thomas's obituary put people in Fairview; her
        # birth, on the same register, in New York.
        self.conn.execute("UPDATE claims SET place_id = ? WHERE id IN ('c-qqqqqqqqqq', 'c-cccccccccc')",
                          (base.KANSAS,))
        self.conn.execute("UPDATE claims SET place_id = ? WHERE id = 'c-bbbbbbbbbb'", (self.NEW_YORK,))

    def test_the_places_list_counts_the_records_the_place_page_lists(self):
        self.seed_places()
        self.build()
        page = (self.out / 'places' / f'{base.KANSAS}.html').read_text(encoding='utf-8')
        listed = set(re.findall(r'sources/(s-\w+)\.html', page))
        self.assertEqual(listed, {'s-bbbbbbbbbb', OBIT})
        self.assertIn('2 records', page)
        index = (self.out / 'places.html').read_text(encoding='utf-8')
        self.assertIn('2 people · 2 records', index)

    def test_key_facts_name_where_the_record_was_made(self):
        self.seed_places()
        self.conn.execute('INSERT INTO source_places(source_id, place_id) VALUES (?,?)',
                          ('s-bbbbbbbbbb', base.KANSAS))
        self.build()
        page = self.page('s-bbbbbbbbbb')
        facts = page[page.index('<dl class="meta">'):]
        facts = facts[:facts.index('</dl>')]
        self.assertEqual(self.row(facts, 'Place'), 'Fairview')
        self.assertNotIn('New York', self.row(facts, 'Place'))

    def facts(self, sid) -> str:
        page = self.page(sid)
        facts = page[page.index('<dl class="meta">'):]
        return facts[:facts.index('</dl>')]

    def row(self, facts, label):
        """The text of one fact row, or '' when the page has none."""
        m = re.search(rf'<dt>(?:<[^>]+>)*{label}</dt><dd>(.*?)</dd>', facts, re.S)
        return re.sub(r'<[^>]+>', '', m.group(1)) if m else ''

    def test_places_it_names_with_no_place_of_its_own_are_only_mentioned(self):
        # A birth in New York and a death in Fairview: the register does not
        # say where it was made, so neither is called "the" Place.
        self.seed_places()
        self.build()
        facts = self.facts('s-bbbbbbbbbb')
        self.assertEqual(self.row(facts, 'Place'), '')
        self.assertEqual(self.row(facts, 'Places'), '')
        mentioned = self.row(facts, 'Places mentioned')
        self.assertIn('Fairview', mentioned)
        self.assertIn('New York', mentioned)

    def test_a_census_is_placed_where_its_household_lived_not_where_they_were_born(self):
        self.seed_places()
        self.conn.execute("UPDATE sources SET date_edtf = '1920' WHERE id = 's-bbbbbbbbbb'")
        self.claim('c-dddddddddd', 's-bbbbbbbbbb', 'residence', '1920', [THOMAS])
        self.conn.execute("UPDATE claims SET place_id = ? WHERE id = 'c-dddddddddd'", (base.KANSAS,))
        self.build()
        facts = self.facts('s-bbbbbbbbbb')
        self.assertEqual(self.row(facts, 'Place'), 'Fairview')
        self.assertEqual(self.row(facts, 'Places mentioned'), 'New York')

    def test_a_set_place_stays_the_place_and_the_rest_are_mentioned(self):
        self.seed_places()
        self.conn.execute('INSERT INTO source_places(source_id, place_id) VALUES (?,?)',
                          ('s-bbbbbbbbbb', base.KANSAS))
        self.build()
        facts = self.facts('s-bbbbbbbbbb')
        self.assertEqual(self.row(facts, 'Place'), 'Fairview')
        self.assertEqual(self.row(facts, 'Places mentioned'), 'New York')

    def test_a_set_place_is_not_mentioned_again_under_its_longer_name(self):
        self.seed_places()
        self.conn.execute("UPDATE claims SET place_text = 'Fairview, Kansas' WHERE place_id = ?",
                          (base.KANSAS,))
        self.conn.execute('INSERT INTO source_places(source_id, place_id) VALUES (?,?)',
                          ('s-bbbbbbbbbb', base.KANSAS))
        self.build()
        facts = self.facts('s-bbbbbbbbbb')
        self.assertEqual(self.row(facts, 'Place'), 'Fairview')
        self.assertNotIn('Fairview', self.row(facts, 'Places mentioned'))

    def test_a_household_town_stays_the_place_when_a_street_in_it_is_named_too(self):
        self.seed_places()
        self.conn.execute("UPDATE sources SET date_edtf = '1920' WHERE id = 's-bbbbbbbbbb'")
        self.claim('c-dddddddddd', 's-bbbbbbbbbb', 'residence', '1920', [THOMAS])
        self.conn.execute("UPDATE claims SET place_id = ? WHERE id = 'c-dddddddddd'", (base.KANSAS,))
        self.claim('c-dddddddddc', 's-bbbbbbbbbb', 'occupation', '1920', [THOMAS])
        self.conn.execute("UPDATE claims SET place_text = '36th Street, Fairview' "
                          "WHERE id = 'c-dddddddddc'")
        self.build()
        facts = self.facts('s-bbbbbbbbbb')
        self.assertEqual(self.row(facts, 'Place'), 'Fairview')
        self.assertIn('New York', self.row(facts, 'Places mentioned'))

    def test_a_census_county_is_not_replaced_by_a_birth_town_inside_it(self):
        self.seed_places()
        county = 'l-dddddddddd'
        self.place(county, 'Breton County')
        self.place('l-eeeeeeeeee', 'Fairview, Breton County', within=county)
        self.conn.execute("UPDATE sources SET date_edtf = '1900' WHERE id = 's-bbbbbbbbbb'")
        self.conn.execute("UPDATE claims SET place_id = 'l-eeeeeeeeee' WHERE id = 'c-bbbbbbbbbb'")
        self.conn.execute("UPDATE claims SET place_id = NULL WHERE id = 'c-cccccccccc'")
        self.claim('c-dddddddddd', 's-bbbbbbbbbb', 'residence', '1900', [THOMAS])
        self.conn.execute("UPDATE claims SET place_id = ? WHERE id = 'c-dddddddddd'", (county,))
        self.build()
        facts = self.facts('s-bbbbbbbbbb')
        self.assertEqual(self.row(facts, 'Place'), 'Breton County')
        self.assertIn('Fairview', self.row(facts, 'Places mentioned'))

    def test_a_record_naming_one_place_is_set_there(self):
        self.seed_places()
        self.conn.execute("UPDATE claims SET place_id = ? WHERE id = 'c-bbbbbbbbbb'", (base.KANSAS,))
        self.build()
        facts = self.facts('s-bbbbbbbbbb')
        self.assertEqual(self.row(facts, 'Place'), 'Fairview')
        self.assertEqual(self.row(facts, 'Places mentioned'), '')

    def test_a_long_list_of_places_mentioned_folds_away(self):
        self.seed_places()
        for n in range(7):
            lid = f'l-{n:010d}'
            self.place(lid, f'Town {n}')
            self.claim(f'c-ee{n:08d}', 's-bbbbbbbbbb', 'residence', '1900', [THOMAS])
            self.conn.execute('UPDATE claims SET place_id = ? WHERE id = ?', (lid, f'c-ee{n:08d}'))
        self.build()
        facts = self.facts('s-bbbbbbbbbb')
        self.assertRegex(facts, r'Places mentioned</dt><dd><details[^>]*><summary>\d+ places</summary>')
        self.assertIn('Town 6', facts)


class RecordToldLaterTests(_Page):
    """"Told by someone who was there" says how long after, when it was long."""

    def reminiscence(self, written, lived):
        self.seed_couple()
        self.source('s-mmmmmmmmmm', 'Memories of college', source_type='memoir', date=written,
                    extra='source_class: original')
        self.claim('c-mmmmmmmmmm', 's-mmmmmmmmmm', 'education', lived, [THOMAS])
        self.conn.execute("UPDATE claims SET information = 'primary' WHERE id = 'c-mmmmmmmmmm'")
        self.conn.execute("UPDATE sources SET source_class = 'original' WHERE id = 's-mmmmmmmmmm'")
        self.build()
        page = self.page('s-mmmmmmmmmm')
        return re.sub(r'<[^>]+>', '', page[page.index('Kind of record'):][:400])

    def test_a_telling_long_after_says_how_long(self):
        self.assertIn('Original record · told by someone who was there, about 75 years later',
                      self.reminiscence('1990', '1915'))

    def test_a_telling_the_same_year_reads_as_before(self):
        text = self.reminiscence('1915', '1915')
        self.assertIn('Original record · told by people who were there', text)
        self.assertNotIn('years later', text)

    def test_a_telling_a_few_years_on_reads_as_before(self):
        self.assertNotIn('years later', self.reminiscence('1925', '1915'))


class ScrollingBoxesTests(_Page):
    """A table or typed columns wider than the page say so with a shadow
    at the edge, and a keyboard can reach and scroll them."""

    def test_the_boxes_take_focus_and_have_a_name(self):
        tpl = ROOT / 'tools' / 'templates'
        for name in ('source.html', 'event.html'):
            text = (tpl / name).read_text(encoding='utf-8')
            for div in re.findall(r'<div class="table-scroll"[^>]*>', text):
                with self.subTest(template=name, div=div):
                    self.assertIn('tabindex="0"', div)
                    self.assertIn('role="region"', div)
                    self.assertIn('aria-label="', div)

    def test_typed_columns_take_focus(self):
        self.seed_couple()
        self.file('s-bbbbbbbbbb', 'documents/vital-record/reg_s-bbbbbbbbbb.txt', 'transcript',
                  'Name                    Age  Sex  Birthplace\n'
                  'Margaret Cole           5    F    New York\n'
                  'Thomas Hartley          9    M    New York\n')
        self.build()
        self.assertRegex(self.page('s-bbbbbbbbbb'),
                         r'<pre class="tr-columns" tabindex="0" role="region" aria-label="[^"]+">')

    def test_the_edge_shows_a_shadow_while_more_is_hidden(self):
        css = CSS.read_text(encoding='utf-8')
        rule = css[css.index('.table-scroll, .transcript pre.tr-columns {'):]
        rule = rule[:rule.index('}')]
        self.assertIn('overflow-x: auto', rule)
        self.assertEqual(rule.count('no-repeat local'), 2)     # the paper bands ride the content
        self.assertEqual(rule.count('no-repeat scroll'), 2)    # the shadows stay at the edges
        self.assertIn('.table-scroll:focus-visible', css)


class ListAndLabelStylesTests(unittest.TestCase):
    """The Sources picker fits a name; the empty list lines up with the
    bar; the photo page's small labels are not in spaced capitals; the
    map's moves list keeps its colon on the name's line."""

    css = CSS.read_text(encoding='utf-8')

    def rule(self, selector):
        at = re.search(r'(?m)^\s*' + re.escape(selector) + r'\s*\{([^}]*)\}', self.css)
        self.assertIsNotNone(at, selector)
        return at.group(1)

    def test_the_person_picker_fits_a_full_name(self):
        width = re.search(r'width:\s*([\d.]+)rem', self.rule('.ctl-picker')).group(1)
        self.assertGreaterEqual(float(width), 15)    # "Calvin George Hartley" and its clear button

    def test_the_empty_list_lines_up_with_the_bar(self):
        self.assertNotIn('margin-inline: auto', self.rule('.list-empty'))

    def test_the_photo_pages_small_labels_are_plain(self):
        for sel in ('.insp-h', '.story-panel .rail-head'):
            with self.subTest(sel):
                rule = self.rule(sel)
                self.assertNotIn('uppercase', rule)
                self.assertNotIn('letter-spacing', rule)

    def test_the_moves_list_keeps_its_colon_on_the_line(self):
        self.assertIn('display: inline', self.rule('.map-moves .note'))


AMY = 'p-mmmmmmmmmm'
TALK = 's-tttttttttt'


class KeptForTheDeadTests(_Page):
    """A record kept for a dead man's facts while it names a living woman
    (SPEC 21): its page, title, citation, kept facts, words and scan show
    as written, she is never listed, linked or labelled on it, and it is
    listed and counted like any record."""

    def seed(self, title='Talk with Amy Tillman', *, source_type='interview', extra=''):
        self.seed_couple()
        self.person(AMY, 'Amy Lynn Tillman', living='true')
        self.source(TALK, title, source_type=source_type, date='1998', extra=extra)
        self.conn.execute("UPDATE sources SET date_min = '1998-01-01' WHERE id = ?", (TALK,))
        self.names(TALK, AMY)
        self.claim('c-tttttttttt', TALK, 'occupation', '1890', [THOMAS])
        self.conn.execute("UPDATE claims SET value = 'Thomas kept the store' "
                          "WHERE id = 'c-tttttttttt'")

    def site_text(self, out=None) -> str:
        return ''.join(f.read_text(encoding='utf-8', errors='replace')
                       for f in (out or self.out).rglob('*')
                       if f.is_file() and f.suffix in ('.html', '.js', '.json', '.txt', '.xml'))

    def test_its_title_and_citation_show_as_written(self):
        # A name is not a tie (owner, 2026-12-10): the title names her, but
        # nothing lists, links or labels her as a person.
        self.seed()
        path = self.root / f'sources/interview/src_{TALK}.md'
        path.write_text(path.read_text(encoding='utf-8').replace(
            'citation: "A citation."', 'citation: "Interview of Amy L. Tillman by the owner, 1998."'),
            encoding='utf-8')
        self.build()
        page = self.page(TALK)
        self.assertIn('Talk with Amy Tillman</h1>', page)
        self.assertIn('<title>Talk with Amy Tillman - ', page)
        self.assertIn('Interview of Amy L. Tillman by the owner, 1998.', page)
        thomas = (self.out / 'persons' / f'{THOMAS}.html').read_text(encoding='utf-8')
        self.assertIn('Talk with Amy Tillman', thomas)
        data = base._js_data((self.out / 'data' / 'sources-data.js').read_text(encoding='utf-8'),
                             'FHA_SOURCES')['sources']
        self.assertIn('Talk with Amy Tillman', [e['title'] for e in data])
        text = self.site_text()
        self.assertNotIn(AMY, text)
        self.assertNotIn('Amy Lynn Tillman', text)
        self.assertNotIn(site._LIVING_LABEL, page)
        self.assertIn('Thomas kept the store', page)

    def test_a_name_that_resolves_to_nobody_is_not_listed(self):
        self.seed('Store memories', extra='people:\n  - "[[Rosa Delgado]]"')
        self.build()
        self.assertNotIn('Rosa', self.page(TALK))

    def test_its_words_scan_and_argument_show_but_never_list_her(self):
        # SPEC 21: the record's own words and images may print her name, her
        # address, even her birth date; the page never lists, links or labels
        # her, and no data file names her as a person.
        self.seed('Store memories', source_type='proof-argument')
        self.body(TALK, f'\n## The question\n\nWho kept the store? [[{THOMAS}]] did, '
                        f'and [[{AMY}]] remembers.\n', 'proof-argument')
        self.file(TALK, 'documents/interviews/talk-transcript_s-tttttttttt.txt', 'transcript',
                  'Amy: Grandpa kept the store. I was born 15 March 1955.\n')
        self.conn.execute('INSERT INTO source_files(source_id, path, role, is_primary) VALUES (?,?,?,0)',
                          (TALK, 'documents/interviews/talk-transcript_s-tttttttttt.txt', 'transcript'))
        scanned = False
        if site._PIL_AVAILABLE:
            from PIL import Image
            img = self.root / 'documents' / 'interviews' / 'talk-scan_s-tttttttttt.jpg'
            Image.new('RGB', (60, 40), (90, 90, 90)).save(img)
            self.conn.execute('INSERT INTO source_files(source_id, path, role, is_primary) '
                              'VALUES (?,?,?,1)', (TALK, 'documents/interviews/talk-scan_s-tttttttttt.jpg', None))
            scanned = True
        self.build()
        page = self.page(TALK)
        self.assertIn('I was born 15 March 1955.', page)      # the record's own words
        self.assertIn('Who kept the store?', page)             # its argument
        self.assertIn('<span class="redacted">Living Person</span>', page)   # her link
        self.assertIn('Thomas kept the store', page)           # its kept fact
        if scanned:
            self.assertRegex(page, r'<img[^>]+src="[^"]*media/[^"]+"')
        self.assertNotIn('own words and pictures are kept', page)
        text = self.site_text()
        self.assertNotIn(AMY, text)
        self.assertNotIn('Amy Lynn Tillman', text)
        named = page[page.index('id="people-named"'):]
        named = named[:named.index('</ul>')]
        self.assertNotIn('Amy', named)

    def test_it_is_listed_searched_and_counted_like_any_record(self):
        self.seed('Store memories')
        self.place(base.KANSAS, 'Fairview')
        self.conn.execute("UPDATE claims SET place_id = ? WHERE id IN ('c-tttttttttt', 'c-cccccccccc')",
                          (base.KANSAS,))
        self.build()
        data = base._js_data((self.out / 'data' / 'sources-data.js').read_text(encoding='utf-8'),
                             'FHA_SOURCES')['sources']
        listed = {_e['href']: _e['title'] for _e in data}
        self.assertEqual(listed.get(f'sources/{TALK}.html'), 'Store memories')
        at_fairview = [e for e in data if e.get('l')]      # the list's place filter
        place = (self.out / 'places' / f'{base.KANSAS}.html').read_text(encoding='utf-8')
        self.assertEqual(len(set(re.findall(r'sources/(s-\w+)\.html', place))), 2)
        self.assertIn('2 records', place)
        self.assertIn('2 records', (self.out / 'places.html').read_text(encoding='utf-8'))
        self.assertEqual(len(at_fairview), 2, at_fairview)

    def test_with_no_kept_fact_it_stays_out_whole_title_and_all(self):
        self.seed('Talk with Amy Tillman')
        self.conn.execute("DELETE FROM claims WHERE id = 'c-tttttttttt'")
        self.build()
        self.assertFalse((self.out / 'sources' / f'{TALK}.html').exists())
        self.assertNotIn('Talk with Amy Tillman', self.site_text())


ZOE = 'p-zzzzzzzzzz'
CERT = 's-dddddddddd'


class KeptRecordDatesAndPeopleTests(_Page):
    """Delta audit 2: the record of a living person's own birth states its
    date as a year only (its own words keep theirs), and anyone a record
    names anywhere (`roles:`, `speakers:`, face tags) counts toward it
    naming a living person."""

    seed = KeptForTheDeadTests.seed
    site_text = KeptForTheDeadTests.site_text

    def _certificate(self, occupation_date):
        self.seed_couple()
        self.person(AMY, 'Amy Lynn Tillman', living='true')
        self.source(CERT, 'Birth certificate', source_type='vital-record', date='1950-04-03')
        self.conn.execute("UPDATE sources SET date_min = '1950-04-03' WHERE id = ?", (CERT,))
        self.claim('c-dddddddddd', CERT, 'birth', '1950-04-03', [AMY, THOMAS],
                   roles={AMY: 'child', THOMAS: 'parent'})
        self.claim('c-eeeeeeeeee', CERT, 'occupation', occupation_date, [THOMAS])
        self.conn.execute("UPDATE claims SET value = 'Thomas kept the store' "
                          "WHERE id = 'c-eeeeeeeeee'")
        self.build()

    def assert_no_birthday(self):
        text = self.site_text()
        for day in ('1950-04', '3 April 1950', 'April 3, 1950', 'April 1950', '03 Apr'):
            self.assertNotIn(day, text, day)

    def test_a_kept_birth_certificate_shows_its_year_only(self):
        self._certificate('1950')
        page = self.page(CERT)
        self.assertIn('Thomas kept the store', page)       # kept, for the father
        self.assertIn('1950', page)
        self.assert_no_birthday()
        data = base._js_data((self.out / 'data' / 'sources-data.js').read_text(encoding='utf-8'),
                             'FHA_SOURCES')['sources']
        (entry,) = [e for e in data if e['href'] == f'sources/{CERT}.html']
        self.assertNotIn('04', str(entry.get('dt', '')))
        # The owner's own preview keeps the day.
        out = self.root / 'linked'
        self.build(linked=True, out=out)
        self.assertRegex(self.page(CERT, out=out), r'April 1950|1950-04-03')

    def assert_fact_by_year(self):
        # The father's fact shows, with only its year, on the record's page
        # and on his own, in text and attributes alike.
        self.assert_no_birthday()
        thomas = (self.out / 'persons' / f'{THOMAS}.html').read_text(encoding='utf-8')
        for page in (thomas, self.page(CERT)):
            self.assertIn('Thomas kept the store', page)
            self.assertIn('1950', page)
            self.assertNotIn('3 April', page)

    def test_a_fact_dated_the_withheld_birthday_shows_its_year_only(self):
        self._certificate('1950-04-03')
        self.assert_fact_by_year()

    def test_a_fact_dated_from_the_withheld_birthday_shows_its_years_only(self):
        # Delta audit 3: a residence from the birthday on read "3 April 1950
        # to 1955", on the page and in its title attribute.
        self._certificate('1950-04-03/1955')
        self.assert_fact_by_year()
        self.assertIn('1955', self.page(CERT))

    def test_a_fact_dated_the_withheld_birth_month_shows_its_year_only(self):
        # Delta audit 3: an occupation in the birth month read "April 1950".
        self._certificate('1950-04')
        self.assert_fact_by_year()

    def _unroled_certificate(self):
        # An older record shape (PR #755 review): the birth names the baby
        # and her father with no `roles:`, so it cannot say whose birth it
        # is; the privacy reading takes everyone on it as its subject.
        self.seed_couple()
        self.person(AMY, 'Amy Lynn Tillman', living='true')
        self.source(CERT, 'Birth certificate', source_type='vital-record', date='1950-04-03')
        self.conn.execute("UPDATE sources SET date_min = '1950-04-03' WHERE id = ?", (CERT,))
        self.claim('c-dddddddddd', CERT, 'birth', '1950-04-03', [AMY, THOMAS])
        self.claim('c-eeeeeeeeee', CERT, 'occupation', '1950-04-03', [THOMAS])
        self.conn.execute("UPDATE claims SET value = 'Thomas kept the store' "
                          "WHERE id = 'c-eeeeeeeeee'")

    def test_the_cut_dates_sit_in_an_indexed_copy_of_the_claims(self):
        # A person page asks `relationships LEFT JOIN claims` about twenty
        # times. Over a view of the claims SQLite rebuilt the whole table for
        # each one (seconds a page on a big archive); a copy with the real
        # table's indexes answers by lookup. The copy keeps the rows, their
        # order and their rowids, and differs only in the cut dates.
        import unittest.mock
        seen = {}
        real = site._SiteBuilder._year_only_facts

        def spy(builder):
            real(builder)
            conn = builder.conn
            seen['kind'] = conn.execute(
                "SELECT type FROM temp.sqlite_master WHERE name = 'claims'").fetchone()
            seen['copy'] = [tuple(r) for r in conn.execute(
                'SELECT rowid, id, date_edtf FROM temp.claims ORDER BY rowid')]
            seen['main'] = [tuple(r) for r in conn.execute(
                'SELECT rowid, id, date_edtf FROM main.claims ORDER BY rowid')]
            seen['plan'] = ' | '.join(r[3] for r in conn.execute(
                'EXPLAIN QUERY PLAN SELECT r.other_id, c.subtype, c.source_id, c.status '
                'FROM relationships r LEFT JOIN claims c ON r.claim_id = c.id '
                'WHERE r.person_id = ? AND r.rel = ?', ('p-x', 'parent')))
            seen['place'] = ' | '.join(r[3] for r in conn.execute(
                'EXPLAIN QUERY PLAN SELECT id FROM claims WHERE place_id IN (?)', ('l-x',)))

        self._certificate('1950-04-03')
        with unittest.mock.patch.object(site._SiteBuilder, '_year_only_facts', spy):
            self.build()
        self.assertEqual(seen['kind'][0], 'table')
        self.assertEqual([r[:2] for r in seen['copy']], [r[:2] for r in seen['main']])
        cut = {cid: (was, now) for (_r, cid, was), (_r2, _c2, now)
               in zip(seen['main'], seen['copy']) if was != now}
        self.assertEqual(cut, {'c-eeeeeeeeee': ('1950-04-03', '1950')})
        self.assertNotIn('MATERIALIZE', seen['plan'])
        self.assertNotIn('AUTOMATIC', seen['plan'])
        self.assertIn('USING INDEX', seen['plan'])
        self.assertNotIn('SCAN', seen['place'])

    def test_a_birth_with_no_roles_still_cuts_the_dates(self):
        self._unroled_certificate()
        self.build()
        self.assert_fact_by_year()

    def test_a_vital_with_no_roles_on_that_record_gives_its_year_only(self):
        # Another birth on the same record that cannot say whose it is
        # (no roles) keeps no day: it may be the living child's.
        self._unroled_certificate()
        self.person('p-dddddddddd', 'Dora Tillman')
        self.claim('c-gggggggggg', CERT, 'baptism', '1950-04-03', ['p-dddddddddd', THOMAS])
        self.build()
        self.assert_no_birthday()
        self.assertIn('Dora Tillman', self.page(CERT))

    def test_a_family_name_page_takes_no_record_through_a_withheld_tie(self):
        # Delta audit 3: the dead mother's only link to her living
        # daughter's birth certificate is the withheld claim that she is the
        # mother; her family's page listed the certificate under her name.
        self._certificate('1950')
        self.claim('c-ffffffffff', CERT, 'relationship', None, [MARGARET, AMY],
                   roles={MARGARET: 'parent', AMY: 'child'})
        self.build()
        cole = (self.out / 'surnames' / 'cole.html').read_text(encoding='utf-8')
        hartley = (self.out / 'surnames' / 'hartley.html').read_text(encoding='utf-8')
        self.assertNotIn(f'{CERT}.html', cole)
        self.assertNotIn('Birth certificate', cole)
        self.assertIn(f'{CERT}.html', hartley)

    def test_a_person_named_only_under_roles_counts(self):
        # A living informant under `roles:` alone (W133): the claim is kept
        # without its wording, as for any living person on it.
        self.seed_couple()
        self.person(ZOE, 'Zoë Ångström', living='true')
        self.source(TALK, 'Store notes', source_type='interview', date='1998')
        self.claim('c-tttttttttt', TALK, 'occupation', '1890', [THOMAS])
        self.conn.execute("UPDATE claims SET value = 'Thomas kept the store, Zoë says' "
                          "WHERE id = 'c-tttttttttt'")
        self.conn.execute("INSERT INTO claim_role_people(claim_id, person_id, role) "
                          "VALUES ('c-tttttttttt', ?, 'informant')", (ZOE,))
        self.build()
        page = self.page(TALK)
        self.assertNotIn('Zoë says', self.site_text())
        self.assertIn(f'persons/{THOMAS}.html', page)
        self.assertNotIn(ZOE, self.site_text())

    def test_a_speaker_counts(self):
        # A living speaker on a record with no kept fact: it stays out.
        self.seed_couple()
        self.person(ZOE, 'Zoë Ångström', living='true')
        self.source(TALK, 'Kitchen talk', source_type='interview', date='1998',
                    extra=f'speakers:\n  - "[[{ZOE}]]"')
        self.conn.execute('INSERT INTO source_files(source_id, path, role, is_primary) VALUES (?,?,?,1)',
                          (TALK, 'documents/interviews/talk_s-tttttttttt.mp3', None))
        self.build()
        self.assertFalse((self.out / 'sources' / f'{TALK}.html').exists())
        self.assertNotIn('Kitchen talk', self.site_text())

    def test_a_face_tag_counts(self):
        # A photograph with a living person tagged in it stays out (SPEC 21's
        # photo rule), though only the catalog names her.
        import unittest.mock
        self.seed_couple()
        self.person(ZOE, 'Zoë Ångström', living='true')
        self.source(TALK, 'Store picnic', source_type='photo', date='1998')
        self.claim('c-tttttttttt', TALK, 'residence', '1890', [THOMAS])
        self.conn.execute('INSERT INTO source_files(source_id, path, role, is_primary) VALUES (?,?,?,1)',
                          (TALK, 'photos/picnic.jpg', None))
        catalog = base.sqlite3.connect(':memory:')
        catalog.row_factory = base.sqlite3.Row
        catalog.executescript(
            'CREATE TABLE photos(path TEXT, group_id TEXT);'
            'CREATE TABLE photo_people(path TEXT, person_ref TEXT);'
            'CREATE TABLE photo_keywords(path TEXT, keyword TEXT);')
        catalog.execute("INSERT INTO photos VALUES ('photos/picnic.jpg', 'g1')")
        catalog.execute("INSERT INTO photo_people VALUES ('photos/picnic.jpg', ?)", (ZOE,))

        def stale_catalog(builder):
            builder.photos_status = 'stale'
            builder.photos_gate_conn = catalog

        with unittest.mock.patch.object(site._SiteBuilder, '_open_photos', stale_catalog):
            self.build()
        self.assertFalse((self.out / 'sources' / f'{TALK}.html').exists())
        self.assertNotIn('Store picnic', self.site_text())


class RecordsThroughShownTiesTests(_Page):
    """A dead mother's Records list holds only records that name her in a
    fact the site shows: not one whose only word about her is that she is
    a living daughter's mother (delta audit SHOULD 4)."""

    def test_a_withheld_tie_brings_no_record(self):
        self.seed_couple()
        self.person(AMY, 'Amy Lynn Tillman', living='true')
        self.source(TALK, 'Store column', source_type='newspaper', date='1950')
        self.claim('c-tttttttttt', TALK, 'occupation', '1890', [THOMAS])
        self.claim('c-uuuuuuuuuu', TALK, 'relationship', None, [MARGARET, AMY],
                   roles={MARGARET: 'parent', AMY: 'child'})
        self.build()
        margaret = (self.out / 'persons' / f'{MARGARET}.html').read_text(encoding='utf-8')
        thomas = (self.out / 'persons' / f'{THOMAS}.html').read_text(encoding='utf-8')
        self.assertNotIn(f'{TALK}.html', margaret)
        self.assertIn(f'{TALK}.html', thomas)


class MapLifeTests(tm._JourneyBase):
    """The family map's picker and panel give a life's years as the
    person's page does: a birth known only roughly keeps its "about"."""

    def test_an_approximate_birth_keeps_its_word(self):
        self.claim('c-aaaaaaaaaa', 'birth', [tm.THOMAS], tm.ELM_CREEK,
                   roles={tm.THOMAS: 'child'}, date='1840~')
        self.claim('c-bbbbbbbbbb', 'residence', [tm.THOMAS], tm.FAIRVIEW, date='1870')
        self.claim('c-dddddddddd', 'death', [tm.THOMAS], tm.HAYS,
                   roles={tm.THOMAS: 'deceased'}, date='1941-01-19')
        self.build()
        self.assertEqual(self.journey('Thomas Edward Hartley')['life'], 'about 1840 to 1941')

    def test_exact_years_keep_the_short_form(self):
        self.claim('c-aaaaaaaaaa', 'birth', [tm.THOMAS], tm.ELM_CREEK,
                   roles={tm.THOMAS: 'child'}, date='1840-03-02')
        self.claim('c-bbbbbbbbbb', 'residence', [tm.THOMAS], tm.FAIRVIEW, date='1870')
        self.build()
        self.assertEqual(self.journey('Thomas Edward Hartley')['life'], 'born 1840')


@unittest.skipUnless(tm.shutil.which('node'), 'node is not installed')
class MapNamesOffTheRouteTests(unittest.TestCase):
    """A followed person's route never runs through a place's name."""

    run_js = tm.MapLayoutJsTests.run_js

    def test_a_name_moves_off_the_line_that_runs_through_it(self):
        body = ('const item = () => [{x: 100, y: 100, r: 4, w: 40}];'
                'const v = {w: 320, h: 200};'
                'process.stdout.write(JSON.stringify(['
                ' m.placeNames(item(), v, 12, 40)[0].anchor,'
                ' m.placeNames(item(), v, 12, 40, input.route)[0].anchor]));')
        free, routed = self.run_js(body, {'route': [[[100, 100], [300, 100]]]})
        self.assertEqual(free, 'start')      # right of the pin, with nothing in the way
        self.assertNotEqual(routed, 'start')  # the route runs off to the right

    def test_the_person_maps_pins_are_spoken_once(self):
        js = tm.MAP_JS.read_text(encoding='utf-8')
        person = js[js.index('function personMap'):]
        self.assertIn(".attr('aria-label', n.label + '. ' + p.name)", person)
        self.assertEqual(person.count(".attr('aria-hidden', 'true')"), 2)



class FaceNamesWithoutScriptTests(unittest.TestCase):
    """Without script, two name tags that would run together even on a
    laptop ("Chastina August" under "Caleb Comstock Hartley") give way to
    the frames alone at every width; a pair with room keeps its names
    there."""

    COUPLE = [{'left': 28.65, 'top': 17.95, 'width': 11.7, 'height': 10.9,
               'label': 'Chastina Augusta Reed'},
              {'left': 54.4, 'top': 15.25, 'width': 16.4, 'height': 11.7,
               'label': 'Caleb Comstock Hartley'}]

    def test_names_that_meet_on_a_laptop_hide_at_every_width(self):
        self.assertEqual(site._face_names_crowding(self.COUPLE, (854, 1280)),
                         'faces-crowded-small faces-crowded-wide')

    def test_names_with_room_on_a_laptop_hide_on_a_phone_only(self):
        apart = [dict(self.COUPLE[0], left=15.0), dict(self.COUPLE[1], left=45.0)]
        self.assertEqual(site._face_names_crowding(apart, (854, 1280)), 'faces-crowded-small')

    def test_the_wide_mark_hides_names_outside_the_phone_rule(self):
        css = CSS.read_text(encoding='utf-8')
        rule = '.faces-crowded-wide .face-box .face-name { visibility: hidden; }'
        self.assertIn(rule, css)
        self.assertLess(css.index(rule), css.index('.faces-crowded-small .face-box .face-name'))
        self.assertIn('.faces-crowded-wide .face-box:hover .face-name { visibility: visible; }', css)


class OnePlaceMapTests(unittest.TestCase):
    """An event's small map of its one place shows where the place is: a
    town in the middle of a continent is drawn out until a coast, a lake
    or a border shows, not left a dot on a plain grey square."""

    @staticmethod
    def place(lat, lon):
        return {'name': 'Fairview', 'href': 'places/x.html', 'count': 2, 'lat': lat, 'lon': lon}

    def test_an_inland_town_shows_a_coast(self):
        m = site._one_place_map(self.place(39.8, -95.6))     # Kansas
        self.assertTrue(m['variants'])
        for v in m['variants']:
            self.assertTrue(v['land'])
            self.assertIsNone(site._DM_ALL_LAND_RE.fullmatch(v['land']), v['land'][:80])

    def test_a_town_by_the_coast_keeps_the_close_view(self):
        m = site._one_place_map(self.place(43.2, -73.5))     # by the Hudson and the lakes
        self.assertEqual(m['span'], site._drawn_map([self.place(43.2, -73.5)],
                                                    min_span=site._DM_LAND_MIN_SPAN)['span'])

    def test_the_event_page_draws_its_place_this_way(self):
        src = (ROOT / 'tools' / 'site.py').read_text(encoding='utf-8')
        body = src[src.index('    def _event_map('):]
        body = body[:body.index('\n    def ', 10)]
        self.assertIn('_one_place_map(', body)


if __name__ == '__main__':
    unittest.main()
