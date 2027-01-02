"""test_site_person_words.py - the words and facts of a person page (the
family-site human review, plan Part 1, sections A, B, F, H and I).

- Life at a glance says each happening in a short line, verb first, never
  repeating the page's own name: "Born in Madison", "Married Margaret Cole",
  "Daughter Ethel Hartley", "Living at 214 North 5th Street, Fairview".
  The wording lives in module functions (`life_line_html`, `tie_line_html`)
  that a place timeline can call too.
- Undated lines are left out of a family page; where the person lived runs
  beside the lines of its years (`timeline_periods`).
- Key facts: Married names the spouse; Children lists them; Lived in lists
  the places in order; a family line's age reads "aged N".
- Tags show under the name and each opens a page of everyone carrying it.
- Research notes and Open questions close the page, only when the person's
  own file has them, at most four lines each.
- Friends & associates lists the people the owner wrote under
  `## Friends & Family`.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_site import _Base, site  # noqa: E402  (tools/site.py, loaded by test_site)

life_line_html = site.life_line_html
lived_at_words = site.lived_at_words
tie_line_html = site.tie_line_html
tie_phrase = site.tie_phrase
timeline_periods = site.timeline_periods
_note_items = site._note_items
record_says_more = site.record_says_more

TOM = 'p-aaaaaaaaaa'
MAG = 'p-bbbbbbbbbb'
ETHEL = 'p-cccccccccc'
CHARLEY = 'p-dddddddddd'


class WordingTests(unittest.TestCase):
    """The wording rules, callable without a build."""

    def test_own_happenings_start_with_the_verb(self):
        self.assertEqual(life_line_html('birth', place='Madison'), 'Born in Madison')
        self.assertEqual(life_line_html('death', place='Fairview', prep='at'), 'Died at Fairview')
        self.assertEqual(life_line_html('burial'), 'Buried')

    def test_a_relative_comes_first_on_a_family_line(self):
        self.assertEqual(life_line_html('birth', who='Daughter Ethel', place='Fairview'),
                         'Daughter Ethel born in Fairview')

    def test_marriage_names_the_partner(self):
        self.assertEqual(life_line_html('marriage', partners=['Margaret'], place='Fairview'),
                         'Married Margaret in Fairview')

    def test_living_with_company(self):
        self.assertEqual(life_line_html('residence', place='Fairview', company=['Margaret']),
                         'Living in Fairview, with Margaret')

    def test_a_tie_line(self):
        self.assertEqual(tie_line_html('Daughter', ['Ethel'], joiner=' ', company=['Margaret']),
                         'Daughter Ethel, with Margaret')
        self.assertEqual(tie_line_html('Fellow lodge member', ['Charley']),
                         'Fellow lodge member of Charley')

    def test_a_tie_phrase_reads_as_one_person(self):
        self.assertEqual(tie_phrase('Thomas Hartley and Charley Layng were fellow lodge '
                                    'members (associates)', 'associate'),
                         'fellow lodge member')
        self.assertEqual(tie_phrase('', 'neighbor'), 'neighbor')

    def test_an_address_is_found_in_a_residence_value(self):
        self.assertEqual(lived_at_words('Living at 214 North 5th Street'),
                         ('at', '214 North 5th Street'))
        self.assertIsNone(lived_at_words('Census household'))

    def test_periods_are_stays_at_a_home(self):
        # A box is a town the person lived in, from its first record until
        # the next town begins. A line sits in the box whose stretch holds
        # its date, whatever place it names; a box no line falls in gets one
        # line (`home_line`), never an empty box; a line before the first
        # box or after the last closes sits outside; an undated line is in
        # no period. (More: test_site_place_boxes.py.)
        entries = [{'year': 1840, 'n': 1}, {'year': 1871, 'n': 2},
                   {'year': 1880, 'n': 3}, {'year': 1885, 'n': 4},
                   {'year': 1890, 'n': 5}, {'year': None, 'n': 6}]
        spans = [{'key': 'easton', 'label': 'Easton', 'start': '1850', 'lo': 1850, 'hi': 1871},
                 {'key': 'fairview', 'label': 'Fairview', 'start': '1871', 'lo': 1871, 'hi': 1885}]
        got = [([e['n'] for e in p['entries']], p['span']['label'] if p['span'] else None)
               for p in timeline_periods(entries, spans,
                                         lambda h: {'year': h['lo'], 'when': h['start'],
                                                    'n': h['label']})]
        self.assertEqual(got, [([1], None), (['Easton'], 'Easton'), ([2, 3, 4], 'Fairview'), ([5], None)])

    def test_a_sentence_that_says_more_keeps_its_words(self):
        # A cause of death is not dropped for the short line, so two records
        # that tell it differently still read differently.
        self.assertTrue(record_says_more('Thomas Hartley died of pneumonia at his home', 'death',
                                         names=['Thomas Edward Hartley'], place='Fairview'))
        self.assertFalse(record_says_more('T. E. Hartley born about 1840 in New York', 'birth',
                                          names=['Thomas Edward Hartley'], place='New York'))
        # A residence record worded as a move says more than "Living in".
        self.assertTrue(record_says_more('Moved to Millbrook', 'residence', place='Millbrook'))
        # The address and the start date are on the line; an age is not.
        self.assertFalse(record_says_more(
            'Thomas Edward Hartley and Margaret A. Cole lived at 214 North 5th Street from about 1885',
            'residence', names=['Thomas Edward Hartley', 'Margaret A. Cole'],
            place='Fairview 214 North 5th Street'))
        self.assertTrue(record_says_more('Resided at the family home, at age 79', 'residence',
                                         place='the family home'))

    def test_note_items_are_list_lines_or_paragraphs(self):
        self.assertEqual(_note_items('- one\n- two\n'), ['one', 'two'])
        self.assertEqual(_note_items('First para.\n\nSecond para.'),
                         ['First para.', 'Second para.'])
        self.assertEqual(_note_items('<!-- hidden -->\n\n- one'), ['one'])


class PersonPageWordsTests(_Base):

    def _family(self, tom_body='# Thomas\n', tom_extra=''):
        self._seed_person(TOM, 'Thomas Hartley', surname='Hartley', body=tom_body,
                          frontmatter_extra=tom_extra)
        self._seed_person(MAG, 'Margaret Cole', surname='Cole', sex='F')
        self._seed_person(ETHEL, 'Ethel Hartley', surname='Hartley', sex='F')
        self._seed_source('s-1111111111', 'Records', source_type='other',
                          people=(TOM, MAG, ETHEL))
        self._seed_claim('c-0000000001', 's-1111111111', 'birth', 'Thomas Hartley born',
                         date_edtf='1840', place_text='Madison, Wisconsin', persons=(TOM,),
                         roles={TOM: 'child'})
        self._seed_claim('c-0000000002', 's-1111111111', 'marriage',
                         'Thomas Hartley married Margaret Cole', date_edtf='1871',
                         place_text='Fairview, Kansas', persons=(TOM, MAG),
                         roles={TOM: 'spouse', MAG: 'spouse'})
        self._seed_claim('c-0000000003', 's-1111111111', 'residence',
                         'Living at 214 North 5th Street', date_edtf='1885',
                         place_text='Fairview, Kansas', persons=(TOM,))
        self._seed_claim('c-0000000004', 's-1111111111', 'occupation', 'Bookkeeper',
                         persons=(TOM,))                       # undated
        self._seed_rel(TOM, 'spouse', MAG, claim_id='c-0000000002')
        self._seed_rel(MAG, 'spouse', TOM, claim_id='c-0000000002')
        self._seed_rel(TOM, 'child', ETHEL)
        self._seed_rel(ETHEL, 'parent', TOM)

    def _glance(self, page):
        start = page.index('Life at a glance</h2>')
        return page[start:page.index('glance-note', start)]

    def test_lines_never_repeat_the_name(self):
        self._family()
        self._run(linked=False)
        glance = self._glance(self._read(f'persons/{TOM}.html'))
        self.assertIn('Born in Madison', glance)
        self.assertIn('Married <a', glance)
        # The 1885 address is in the town his marriage row already names:
        # no home row (TOOLING §12, "Life at a glance: one row per fact").
        self.assertNotIn('Living at', glance)
        self.assertNotIn('Thomas Hartley born', glance)
        self.assertNotIn('Thomas Hartley married', glance)

    def test_a_childs_record_reads_daughter_then_name(self):
        self._family()
        self._seed_claim('c-0000000005', 's-1111111111', 'relationship',
                         'Ethel Hartley, daughter of Thomas Hartley and Margaret Cole',
                         date_edtf='1880', persons=(TOM, MAG, ETHEL),
                         roles={TOM: 'parent', MAG: 'parent', ETHEL: 'child'})
        self._seed_rel(TOM, 'child', ETHEL, claim_id='c-0000000005')
        self._seed_rel(ETHEL, 'parent', TOM, claim_id='c-0000000005')
        self._seed_rel(ETHEL, 'parent', MAG, claim_id='c-0000000005')
        self._run(linked=False)
        glance = self._glance(self._read(f'persons/{TOM}.html'))
        # A record of the tie alone is no birth or death, so it makes no
        # row (TOOLING §12, "Life at a glance: one row per fact"); the tie
        # line's words are held by WordingTests.test_a_tie_line.
        self.assertNotIn('Daughter', glance)
        self.assertNotIn('daughter of Thomas', glance)

    def test_an_undated_line_is_left_off_the_page_outside_the_workbench(self):
        # An undated occupation is not in the timeline and not listed under
        # it either: the page has no "Also recorded, with no date" list.
        self._family()
        self._run(linked=False)
        page = self._read(f'persons/{TOM}.html')
        self.assertNotIn('Bookkeeper', self._glance(page))
        self.assertIn('Bookkeeper', page[page.index('id="records"'):])   # the Records list has it
        self.assertNotIn('Also recorded', page)
        self.assertNotIn('also-recorded', page)
        self.assertNotIn('<h3>Undated</h3>', page)
        # The workbench still lists it, under "Undated", for its edit links.
        self._run(linked=True, workbench=True)
        page = self._read(f'persons/{TOM}.html')
        self.assertIn('<h3>Undated</h3>', page)
        self.assertIn('Bookkeeper', page[page.index('<h3>Undated</h3>'):])

    def test_status_tags_stay_home_and_six_tags_show(self):
        tags = ['brick-wall', 'priority', 'Railroad worker', 'Freemason', 'Odd Fellow',
                'Civil War veteran', 'Grange member', 'Methodist', 'Bookkeeper']
        self._family(tom_extra=f'tags: [{", ".join(tags)}]\n')
        result = self._run(linked=False)
        page = self._read(f'persons/{TOM}.html')
        pills = page[page.index('class="tag-pills"'):]
        pills = pills[:pills.index('</ul></details>') if '</details>' in pills else pills.index('</ul>')]
        self.assertNotIn('brick-wall', page)
        self.assertNotIn('priority', pills)
        self.assertFalse((self.out_dir / 'tags' / 'brick-wall.html').exists())
        self.assertIn('+1 more<span class="visually-hidden"> tags</span>', pills)
        messages = result['messages']
        self.assertTrue(any('brick-wall' in m and 'research status' in m for m in messages),
                        messages)

    def test_only_the_listed_status_words_are_held_back(self):
        # A hyphen does not make a tag research status: only the fixed
        # list (site.RESEARCH_STATUS_TAGS) is held back.
        self.assertFalse(site._is_status_tag('civil-war-veteran'))
        self.assertFalse(site._is_status_tag('odd-fellow'))
        for tag in ('brick-wall', 'Brick Wall', 'todo', 'needs-review', 'priority'):
            self.assertTrue(site._is_status_tag(tag), tag)
        self._family(tom_extra='tags: [civil-war-veteran, brick-wall]\n')
        self._run(linked=False)
        page = self._read(f'persons/{TOM}.html')
        self.assertIn('civil-war-veteran', page)
        self.assertTrue((self.out_dir / 'tags' / 'civil-war-veteran.html').exists())

    def test_the_workbench_keeps_undated_lines(self):
        self._family()
        self._run(linked=True, workbench=True)
        page = self._read(f'persons/{TOM}.html')
        self.assertIn('<h3>Undated</h3>', page)
        self.assertIn('Bookkeeper', page[page.index('<h3>Undated</h3>'):])

    def test_key_facts_name_the_spouse_and_the_children(self):
        self._family()
        self._run(linked=False)
        page = self._read(f'persons/{TOM}.html')
        facts = page[page.index('class="summary'):]
        facts = facts[:facts.index('</dl>')]
        married = facts[facts.index('Married'):]
        self.assertIn('Margaret Cole', married[:married.index('</dd>')])
        children = facts[facts.index('Children'):]
        children = children[:children.index('</dd>')]
        self.assertIn('>1</a>', children)
        # The name is in the boxes beside them, not twice on one screen.
        self.assertNotIn('Ethel Hartley', children)
        self.assertIn('Ethel Hartley', page[page.index('id="children-list"'):])

    def test_lived_in_leaves_out_where_he_died_and_lies(self):
        # A cemetery is where he rests, not where he lived; the place strip
        # still marks it, but the Lived in fact does not.
        self._family()
        self._seed_claim('c-0000000006', 's-1111111111', 'burial', 'Buried',
                         date_edtf='1910', place_text='Hilltop Cemetery, Easton',
                         persons=(TOM,), roles={TOM: 'deceased'})
        self._run(linked=False)
        page = self._read(f'persons/{TOM}.html')
        lived = page[page.index('id="fact-lived-in"'):]
        lived = lived[:lived.index('</dd>')]
        # Madison is only his birthplace (#834).
        self.assertNotIn('Madison', lived)
        self.assertIn('Fairview', lived)
        self.assertNotIn('Hilltop', lived)

    def test_tags_link_to_a_page_of_everyone_carrying_them(self):
        self._family(tom_extra='tags: [Freemason, Railroad worker]\n')
        self._seed_person(CHARLEY, 'Charley Layng', surname='Layng',
                          frontmatter_extra='tags: [freemason]\n')
        self._run(linked=False)
        page = self._read(f'persons/{TOM}.html')
        pills = page[page.index('class="tag-pills"'):]
        pills = pills[:pills.index('</ul>')]
        self.assertIn('href="../tags/freemason.html">Freemason</a>', pills)
        self.assertIn('href="../tags/railroad-worker.html">Railroad worker</a>', pills)
        tag_page = self._read('tags/freemason.html')
        self.assertIn('Thomas Hartley', tag_page)
        self.assertIn('Charley Layng', tag_page)

    def test_a_living_persons_tag_makes_no_page_on_a_shared_site(self):
        self._seed_person(TOM, 'Thomas Hartley', surname='Hartley', living='true',
                          frontmatter_extra='tags: [Secret society]\n')
        self._run(linked=False)
        self.assertFalse((self.out_dir / 'tags' / 'secret-society.html').exists())

    def test_notes_close_the_page_four_lines_at_most(self):
        body = ('# Thomas\n\n## Research Notes\n- one\n- two\n- three\n- four\n- five\n\n'
                '## Open Questions\n- Where did he die?\n\n## Friends & Family\n')
        self._family(tom_body=body)
        self._run(linked=False)
        page = self._read(f'persons/{TOM}.html')
        foot = page[page.index('class="notes-pair"'):]
        foot = foot[:foot.index('</div>')]
        self.assertIn('<li>four</li>', foot)
        self.assertNotIn('five', foot)
        self.assertIn('Where did he die?', foot)
        self.assertLess(page.index('class="notes-pair"'), page.index('class="cite-page'))

    def test_notes_past_four_lines_are_named_in_the_build_messages(self):
        body = ('# Thomas\n\n## Research Notes\n- one\n- two\n- three\n- four\n- five\n'
                '- six\n\n## Friends & Family\n')
        self._family(tom_body=body)
        result = self._run(linked=False)
        messages = result['messages']
        self.assertTrue(any('## Research Notes has 6 lines' in m and 'leaves 2 off' in m
                            for m in messages), messages)

    def test_the_workbench_shows_the_profiles_open_questions(self):
        body = '# Thomas\n\n## Open Questions\n- Where did he die?\n\n## Friends & Family\n'
        self._family(tom_body=body)
        self._run(linked=True, workbench=True)
        self.assertIn('Where did he die?', self._read(f'persons/{TOM}.html'))

    def test_no_notes_section_means_no_foot(self):
        self._family(tom_body='# Thomas\n\n## Research Notes\n\n## Friends & Family\n')
        self._run(linked=False)
        page = self._read(f'persons/{TOM}.html')
        self.assertNotIn('class="notes-pair"', page)
        self.assertNotIn('Open questions</h2>', page)

    def test_friends_and_associates(self):
        body = ('# Thomas\n\n## Friends & Family\n'
                f'- [[{CHARLEY}|Charley Layng]] - fellow member of the lodge\n')
        self._family(tom_body=body)
        self._seed_person(CHARLEY, 'Charley Layng', surname='Layng')
        self._run(linked=False)
        page = self._read(f'persons/{TOM}.html')
        friends = page[page.index('class="friends-list"'):]
        friends = friends[:friends.index('</dl>')]
        self.assertIn('Charley Layng', friends)
        self.assertIn('<dd>fellow member of the lodge</dd>', friends)
        self.assertIn('Friends &amp; associates</h2>', page)


if __name__ == '__main__':
    unittest.main()
