"""test_site_family_group.py - family group pages (#612, TOOLING §12).

One page per couple (`families/{a}_{b}.html`), printable as a family group
sheet: the couple, their marriage, each one's parents and their children.
A couple gets a page only when the site shows both in full; on a shared
build a living adult child is a row reading "Private", and a living child
not known to be an adult, or a restricted one, leaves no row and no count
(SPEC §21).
"""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_site import _Base  # noqa: E402

PAGE = 'families/p-aaaaaaaaaa_p-bbbbbbbbbb.html'


class FamilyGroupTests(_Base):

    def _spouses(self, a, b, date=None, claim_id='c-rrrrrrrrrr'):
        for x, y in ((a, b), (b, a)):
            self.conn.execute(
                'INSERT INTO relationships(person_id, rel, other_id, claim_id, date_start) '
                'VALUES (?,?,?,?,?)', (x, 'spouse', y, claim_id, date))

    def _parent(self, child, parent, claim_id='c-rrrrrrrrrr'):
        self._seed_rel(child, 'parent', parent, claim_id=claim_id)
        self._seed_rel(parent, 'child', child, claim_id=claim_id)

    def _born(self, pid, date):
        sid, cid = 's-' + pid[2:], 'c-' + pid[2:]
        self._seed_source(sid, 'Birth', source_type='vital-record')
        self._seed_claim(cid, sid, 'birth', 'Born', date_edtf=date, persons=(pid,),
                         roles={pid: 'child'})

    def _couple(self):
        """Thomas and Margaret, married 1871, with a son, a living grown
        daughter, a living little boy and a by-request son; Thomas's
        parents; the son's own marriage."""
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley', surname='Hartley')
        self._seed_person('p-bbbbbbbbbb', 'Margaret Cole', surname='Cole', sex='F')
        self._seed_person('p-cccccccccc', 'Calvin Hartley', surname='Hartley')
        self._seed_person('p-dddddddddd', 'Living Daughter', surname='Hartley', sex='F',
                          living='true')
        self._seed_person('p-eeeeeeeeee', 'Living Little Boy', surname='Hartley', living='true')
        self._seed_person('p-ffffffffff', 'Hidden Son', surname='Hartley',
                          frontmatter_extra='restricted: by-request')
        self._seed_person('p-gggggggggg', 'Caleb Hartley', surname='Hartley')
        self._seed_person('p-hhhhhhhhhh', 'Chastina Reed', surname='Reed', sex='F')
        self._seed_person('p-jjjjjjjjjj', 'Harriet Webb', surname='Webb', sex='F')
        self._seed_source('s-1111111111', 'Marriage register', source_type='vital-record')
        self._seed_claim('c-1111111111', 's-1111111111', 'marriage', 'Married',
                         date_edtf='1871-02-15', place_text='Fairview, Ohio',
                         persons=('p-aaaaaaaaaa', 'p-bbbbbbbbbb'),
                         roles={'p-aaaaaaaaaa': 'spouse', 'p-bbbbbbbbbb': 'spouse'},
                         reviewed='2026-03-04')
        self._spouses('p-aaaaaaaaaa', 'p-bbbbbbbbbb', '1871-02-15', claim_id='c-1111111111')
        self._spouses('p-cccccccccc', 'p-jjjjjjjjjj', '1898-01-01')
        for kid in ('p-cccccccccc', 'p-dddddddddd', 'p-eeeeeeeeee', 'p-ffffffffff'):
            self._parent(kid, 'p-aaaaaaaaaa')
            self._parent(kid, 'p-bbbbbbbbbb')
        self._parent('p-aaaaaaaaaa', 'p-gggggggggg')
        self._parent('p-aaaaaaaaaa', 'p-hhhhhhhhhh')
        self._born('p-dddddddddd', '1950')
        self._born('p-eeeeeeeeee', '2018')

    def test_the_family_group_page(self):
        self._couple()
        self._run(linked=False)
        page = self._read(PAGE)
        self.assertIn('Thomas Hartley &amp; Margaret Cole', page)
        self.assertIn('1871-02-15', page)
        self.assertIn('Fairview', page)
        # Husband first, with his parents.
        self.assertLess(page.index('Husband'), page.index('Wife'))
        self.assertIn('Caleb Hartley', page)
        self.assertIn('Chastina Reed', page)
        # Calvin's row names his wife and links their own family page.
        self.assertIn('Calvin Hartley', page)
        self.assertRegex(page, r'Harriet Webb</a> <a class="fgs-down" href="p-cccccccccc_p-jjjjjjjjjj.html"'
                               r'[^>]*><svg[^>]*>.*?</svg>Family sheet</a>')
        self.assertIn('Last updated 4 March 2026.', page)
        # Only married children: the column stays "Married".
        self.assertIn('<th>Married</th></tr></thead>', page)

    def test_the_foot_gives_no_day_when_an_agent_made_every_review(self):
        # #853: an AI's bulk acceptance is not "last updated" by a person.
        self._couple()
        self.conn.execute("UPDATE claims SET reviewed_by = 'claude (owner rule 2026-03)' "
                          "WHERE id = 'c-1111111111'")
        self._run(linked=False)
        page = self._read(PAGE)
        self.assertNotIn('4 March 2026', page)
        self.assertNotIn('reviewed by', page)
        self.assertNotIn('Last updated', page)

    def test_married_shows_the_rings_the_person_pages_show(self):
        # The marriage's own page draws "Married" with the two rings his and
        # her Key facts and timeline lines show, not a second picture of it.
        self._couple()
        self._run(linked=False)
        facts = self._read(PAGE).split('<dl class="summary family-facts">', 1)[1].split('</dl>', 1)[0]
        self.assertIn('<dt><img class="icon icon-mark" src="../assets/symbols/mark-married.svg" '
                      'width="18" height="18" alt="" aria-hidden="true">Married</dt>', facts)
        self.assertNotIn('icon-married', facts)
        # Children has no drawn mark and keeps its line icon.
        self.assertRegex(facts, r'<dt><svg class="icon icon-people"[^>]*>.*?</svg>Children</dt>')
        self.assertTrue((self.out_dir / 'assets' / 'symbols' / 'mark-married.svg').is_file())

    def test_the_sheet_links_the_family_in_a_chart(self):
        self._couple()
        self._run(linked=False)
        page = self._read(PAGE)
        self.assertRegex(page, r'<a class="ctl" href="\.\./charts\.html#start=p-aaaaaaaaaa&amp;type=descendants"><svg[^>]*>.*?</svg>Chart</a>')
        self.assertNotIn('See this family in a chart', page)

    def test_a_button_row_offers_the_chart_and_printing(self):
        self._couple()
        self._run(linked=False)
        page = self._read(PAGE)
        tools = page.split('<p class="sheet-tools">', 1)[1].split('</p>', 1)[0]
        # Print needs script: hidden until the page's script shows it.
        self.assertRegex(tools, r'<span class="sheet-print" hidden><button type="button" class="ctl" data-fha-print><svg[^>]*>.*?</svg>Print this sheet</button>')

    def test_the_couple_is_drawn_with_the_marriage_between_them(self):
        self._couple()
        self._run(linked=False)
        page = self._read(PAGE)
        sheet = page.split('<div class="fgs"', 1)[1].split('<dl class="summary family-facts">', 1)[0]
        self.assertEqual(sheet.count('class="fgs-person"'), 2)
        self.assertLess(sheet.index('Thomas Hartley'), sheet.index('class="fgs-mar"'))
        self.assertLess(sheet.index('class="fgs-mar"'), sheet.rindex('Margaret Cole'))
        self.assertIn('<em>m. 1871</em>', sheet)
        # A round face (the drawn stand-in when there is no portrait).
        self.assertEqual(sheet.count('<span class="prow-face'), 2)

    def test_the_parents_are_small_boxes_over_the_person_they_belong_to(self):
        self._couple()
        self._run(linked=False)
        page = self._read(PAGE)
        husband = page.split('aria-label="Husband"', 1)[1].split('</section>', 1)[0]
        self.assertRegex(husband, r'<span class="fgs-parent"><span class="fgs-word">Father</span><a [^>]*>Caleb Hartley')
        self.assertRegex(husband, r'<span class="fgs-word">Mother</span><a [^>]*>Chastina Reed')
        self.assertLess(husband.index('class="fgs-parents"'), husband.index('class="fgs-person"'))
        wife = page.split('aria-label="Wife"', 1)[1].split('</section>', 1)[0]
        self.assertIn('<span class="fgs-word">Father</span><span class="note">Not recorded</span>', wife)

    def test_children_have_life_marks_and_a_down_arrow_to_their_own_family(self):
        self._couple()
        self._born('p-cccccccccc', '1872-05-01')
        self._run(linked=False)
        page = self._read(PAGE)
        row = page.split('<table class="claims family-children">', 1)[1].split('</tr>', 2)[1]
        self.assertIn('mark-born.svg', row)
        self.assertIn('1872', row)
        self.assertIn('class="fgs-down"', row)
        self.assertIn('prow-face fgs-kid-face', row)

    def test_living_and_restricted_children(self):
        self._couple()
        self._run(linked=False)
        page = self._read(PAGE)
        for leak in ('Living Daughter', 'Living Little Boy', 'Hidden Son', '1950', '2018',
                     'p-dddddddddd', 'p-eeeeeeeeee', 'p-ffffffffff'):
            self.assertNotIn(leak, page)
        # Calvin and the grown daughter: two children, the little boy and
        # the by-request son not counted. The grown daughter is one grey
        # line under the table, with no row and no name.
        self.assertRegex(page, r'<dt>(?:<svg[^>]*><path[^>]*/></svg>)?Children</dt>\s*<dd>2</dd>')
        self.assertIn('<p class="fgs-held">1 more child is not shown, because they may still be living.</p>', page)
        self.assertEqual(page.count('<tr>'), 2)          # the header row and Calvin's
        self.assertNotIn('<span class="ftree-private">Private</span></td>', page)
        self._run(linked=True)
        page = self._read(PAGE)
        for name in ('Living Daughter', 'Living Little Boy', 'Hidden Son'):
            self.assertIn(name, page)

    def test_with_no_child_shown_the_held_line_does_not_say_more(self):
        # "1 more child is not shown" under no children reads as if one
        # had been shown.
        self._couple()
        self.conn.execute("DELETE FROM relationships WHERE person_id = 'p-cccccccccc' AND rel = 'parent'")
        self.conn.execute("DELETE FROM relationships WHERE other_id = 'p-cccccccccc' AND rel = 'child'")
        self._run(linked=False)
        page = self._read(PAGE)
        self.assertNotIn('Calvin', page)
        self.assertIn('<p class="fgs-held">1 child is not shown, because they may still be living.</p>', page)

    def test_the_lived_column_shows_only_when_a_child_has_a_year(self):
        # Calvin has no dates: a "Lived" column empty for every child reads
        # as something gone missing, so it is left off.
        self._couple()
        self._run(linked=False)
        page = self._read(PAGE)
        self.assertNotIn('>Lived</th>', page)
        self.assertNotIn('class="date-cell"', page)
        self.assertIn('<td class="fgs-married">', page)
        self._born('p-cccccccccc', '1872')
        self._run(linked=False)
        page = self._read(PAGE)
        self.assertIn('>Lived</th>', page)
        self.assertRegex(page, r'<td class="date-cell">.*1872')

    def test_a_marriage_to_a_living_person_has_no_page_and_no_link(self):
        self._seed_person('p-aaaaaaaaaa', 'Arthur Bell', surname='Bell')
        self._seed_person('p-bbbbbbbbbb', 'Living Wife', surname='Bell', sex='F', living='true')
        self._seed_person('p-cccccccccc', 'Grown Son', surname='Bell')
        self._spouses('p-aaaaaaaaaa', 'p-bbbbbbbbbb', '1970-01-01')
        self._parent('p-cccccccccc', 'p-aaaaaaaaaa')
        self._parent('p-cccccccccc', 'p-bbbbbbbbbb')
        self._born('p-bbbbbbbbbb', '1945')
        self._run(linked=False)
        self.assertFalse((self.out_dir / 'families').exists()
                         and any((self.out_dir / 'families').iterdir()))
        self.assertNotIn('Family group sheet', self._read('persons/p-aaaaaaaaaa.html'))
        self.assertNotIn('families/', self._read('persons/p-aaaaaaaaaa.html'))

    def test_a_sealed_marriage_has_no_page(self):
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley', surname='Hartley')
        self._seed_person('p-bbbbbbbbbb', 'Margaret Cole', surname='Cole', sex='F')
        self._seed_source('s-1111111111', 'Sealed register', source_type='vital-record',
                          restricted=1)
        self._seed_claim('c-1111111111', 's-1111111111', 'marriage', 'Married',
                         persons=('p-aaaaaaaaaa', 'p-bbbbbbbbbb'),
                         roles={'p-aaaaaaaaaa': 'spouse', 'p-bbbbbbbbbb': 'spouse'})
        self._spouses('p-aaaaaaaaaa', 'p-bbbbbbbbbb', '1871-02-15', claim_id='c-1111111111')
        self._run(linked=False)
        self.assertFalse((self.out_dir / PAGE).exists())
        self.assertNotIn('families/', self._read('persons/p-aaaaaaaaaa.html'))

    def test_two_marriages_give_two_pages_and_two_links(self):
        self._seed_person('p-aaaaaaaaaa', 'Louisa Denton', surname='Denton', sex='F')
        self._seed_person('p-bbbbbbbbbb', 'Edwin Pryor', surname='Pryor')
        self._seed_person('p-cccccccccc', 'Calvin Hartley', surname='Hartley')
        self._seed_person('p-dddddddddd', 'Nora Pryor', surname='Pryor', sex='F')
        self._seed_person('p-eeeeeeeeee', 'Ada Hartley', surname='Hartley', sex='F')
        self._spouses('p-aaaaaaaaaa', 'p-bbbbbbbbbb', '1895-01-01')
        self._spouses('p-aaaaaaaaaa', 'p-cccccccccc', '1903-09-10')
        for kid, dad in (('p-dddddddddd', 'p-bbbbbbbbbb'), ('p-eeeeeeeeee', 'p-cccccccccc')):
            self._parent(kid, 'p-aaaaaaaaaa')
            self._parent(kid, dad)
        self._run(linked=False)
        first = self._read('families/p-aaaaaaaaaa_p-bbbbbbbbbb.html')
        second = self._read('families/p-aaaaaaaaaa_p-cccccccccc.html')
        # The husband is named first; each page lists only that marriage's child.
        self.assertIn('Edwin Pryor &amp; Louisa Denton', first)
        self.assertIn('Nora Pryor', first)
        self.assertNotIn('Ada Hartley', first)
        self.assertIn('Ada Hartley', second)
        self.assertNotIn('Nora Pryor', second)
        page = self._read('persons/p-aaaaaaaaaa.html')
        links = page[page.index('class="ptree-plain"'):]
        self.assertLess(links.index('aria-label="Family group sheet: Louisa and Edwin"'),
                        links.index('aria-label="Family group sheet: Louisa and Calvin"'))
        self.assertIn('href="../families/p-aaaaaaaaaa_p-bbbbbbbbbb.html"', links)
        # The children's own family pages link back up.
        self.assertIn('href="../families/p-aaaaaaaaaa_p-cccccccccc.html"',
                      self._read('persons/p-cccccccccc.html'))

    def _labelled_couple(self, sex_a, sex_b):
        self._seed_person('p-aaaaaaaaaa', 'Ann Bell', surname='Bell', sex=sex_a)
        self._seed_person('p-bbbbbbbbbb', 'Bob Bell', surname='Bell', sex=sex_b)
        self._spouses('p-aaaaaaaaaa', 'p-bbbbbbbbbb', '1900-01-01')
        self._run(linked=False)
        page = self._read(PAGE)
        return page, re.findall(r'<p class="page-kind">(Husband|Wife|Spouse)</p>', page)

    def test_a_known_husband_is_first_when_the_wife_has_no_sex(self):
        # p-aaaa has no sex recorded, p-bbbb is a man: the man is the
        # husband, and the other is a spouse, never labelled "Husband".
        page, labels = self._labelled_couple('', 'M')
        self.assertEqual(labels, ['Husband', 'Spouse'])
        self.assertIn('Bob Bell &amp; Ann Bell', page)

    def test_a_known_wife_is_second_when_the_husband_has_no_sex(self):
        page, labels = self._labelled_couple('F', '')
        self.assertEqual(labels, ['Spouse', 'Wife'])
        self.assertIn('Bob Bell &amp; Ann Bell', page)

    def _spouse_twice(self, a, b):
        page, labels = self._labelled_couple(a, b)
        self.assertEqual(labels, ['Spouse', 'Spouse'])
        self.assertIn('Ann Bell &amp; Bob Bell', page)

    def test_neither_sex_known_reads_spouse_twice(self):
        self._spouse_twice('', '')

    def test_two_women_read_spouse_twice(self):
        self._spouse_twice('F', 'F')

    def test_two_men_read_spouse_twice(self):
        self._spouse_twice('M', 'M')

    def test_a_childs_wedding_is_not_the_parents_marriage(self):
        # Calvin's 1898 marriage record names his parents too: it must not
        # date Thomas and Margaret's own marriage.
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley', surname='Hartley')
        self._seed_person('p-bbbbbbbbbb', 'Margaret Cole', surname='Cole', sex='F')
        self._seed_person('p-cccccccccc', 'Calvin Hartley', surname='Hartley')
        self._seed_person('p-dddddddddd', 'Harriet Webb', surname='Webb', sex='F')
        self._spouses('p-aaaaaaaaaa', 'p-bbbbbbbbbb')
        self._seed_source('s-1111111111', 'Marriage register', source_type='vital-record')
        self._seed_claim('c-1111111111', 's-1111111111', 'marriage', 'Married',
                         date_edtf='1898-06-01', place_text='Topeka',
                         persons=('p-cccccccccc', 'p-dddddddddd', 'p-aaaaaaaaaa', 'p-bbbbbbbbbb'),
                         roles={'p-cccccccccc': 'spouse', 'p-dddddddddd': 'spouse',
                                'p-aaaaaaaaaa': 'parent', 'p-bbbbbbbbbb': 'parent'})
        self._run(linked=False)
        page = self._read(PAGE)
        self.assertNotIn('1898', page)
        self.assertNotIn('Topeka', page)

    def test_a_sealed_record_does_not_name_how_a_child_joined_the_family(self):
        # A public record says adopted; a sealed one says foster. The sheet
        # may only say what the public record says.
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley', surname='Hartley')
        self._seed_person('p-bbbbbbbbbb', 'Margaret Cole', surname='Cole', sex='F')
        self._seed_person('p-cccccccccc', 'Calvin Hartley', surname='Hartley')
        self._spouses('p-aaaaaaaaaa', 'p-bbbbbbbbbb')
        self._seed_source('s-1111111111', 'Sealed file', source_type='court', restricted=1)
        self._seed_source('s-2222222222', 'Decree', source_type='court')
        for cid, sid, sub in (('c-1111111111', 's-1111111111', 'foster'),
                              ('c-2222222222', 's-2222222222', 'adoptive')):
            self._seed_claim(cid, sid, 'relationship', 'Son', subtype=sub,
                             persons=('p-cccccccccc', 'p-aaaaaaaaaa', 'p-bbbbbbbbbb'),
                             roles={'p-cccccccccc': 'child', 'p-aaaaaaaaaa': 'parent',
                                    'p-bbbbbbbbbb': 'parent'})
            for par in ('p-aaaaaaaaaa', 'p-bbbbbbbbbb'):
                self._parent('p-cccccccccc', par, claim_id=cid)
        self._run(linked=False)
        page = self._read(PAGE)
        self.assertIn('Calvin Hartley', page)
        self.assertIn('(adopted)', page)
        self.assertNotIn('foster', page)

    def test_a_parent_of_unrecorded_sex_reads_parent(self):
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley', surname='Hartley')
        self._seed_person('p-bbbbbbbbbb', 'Margaret Cole', surname='Cole', sex='F')
        self._seed_person('p-cccccccccc', 'Lee Hartley', surname='Hartley', sex='')
        self._spouses('p-aaaaaaaaaa', 'p-bbbbbbbbbb')
        self._parent('p-aaaaaaaaaa', 'p-cccccccccc')
        self._run(linked=False)
        page = self._read(PAGE)
        husband = page[page.index('aria-label="Husband"'):page.index('aria-label="Wife"')]
        self.assertRegex(husband, r'<span class="fgs-word">Parent</span><a [^>]*>Lee Hartley')
        self.assertNotIn('<span class="fgs-word">Father</span><a', husband)

    def test_a_guessed_marriage_gets_no_sheet(self):
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley', surname='Hartley',
                          frontmatter_extra='relationships:\n  - type: spouse\n'
                                            '    to: "[[p-bbbbbbbbbb]]"\n    status: hypothesis')
        self._seed_person('p-bbbbbbbbbb', 'Maybe Wife', surname='Cole', sex='F')
        self._run(linked=True, workbench=True)
        self.assertFalse((self.out_dir / PAGE).exists())

    def test_a_stepchild_is_not_the_couples_child(self):
        self._seed_person('p-aaaaaaaaaa', 'Calvin Hartley', surname='Hartley')
        self._seed_person('p-bbbbbbbbbb', 'Louisa Denton', surname='Denton', sex='F')
        self._seed_person('p-cccccccccc', 'Warren Hartley', surname='Hartley')
        self._spouses('p-aaaaaaaaaa', 'p-bbbbbbbbbb', '1903-09-10')
        self._parent('p-cccccccccc', 'p-aaaaaaaaaa')
        self._seed_source('s-5555555555', 'Obituary', source_type='newspaper')
        self._seed_claim('c-5555555555', 's-5555555555', 'relationship', 'Her stepson',
                         subtype='step', persons=('p-cccccccccc', 'p-bbbbbbbbbb'),
                         roles={'p-cccccccccc': 'child', 'p-bbbbbbbbbb': 'parent'})
        self._parent('p-cccccccccc', 'p-bbbbbbbbbb', claim_id='c-5555555555')
        self._run(linked=False)
        page = self._read(PAGE)
        self.assertNotIn('Warren Hartley', page)
        self.assertRegex(page, r'<dt>(?:<svg[^>]*><path[^>]*/></svg>)?Children</dt>\s*<dd>0</dd>')

    def test_parents_family_link_goes_up_a_generation(self):
        self._couple()
        self._run(linked=False)
        # Caleb and Chastina are his parents with no marriage recorded: they
        # still have a family page, and the arrow goes up to it.
        up = (r"<a class=\"ib fgs-up\" href=\"p-gggggggggg_p-hhhhhhhhhh.html\" "
              r"aria-label=\"Their parents' family: Thomas Hartley\"")
        self.assertRegex(self._read(PAGE), up)
        # A marriage recorded later keeps the same page and the same link.
        self._spouses('p-gggggggggg', 'p-hhhhhhhhhh', '1838-01-01')
        self._run(linked=False)
        self.assertRegex(self._read(PAGE), up)


class CoParentSheetTests(_Base):
    """Two parents of one child with no marriage recorded (#751): the couple
    the descendants chart draws with no "m." gets the same family group
    page as a married couple, with no marriage anywhere on it."""

    _spouses = FamilyGroupTests._spouses
    _parent = FamilyGroupTests._parent
    _born = FamilyGroupTests._born

    def _parents(self):
        """Thomas and Margaret, never recorded married, with a son Calvin by
        both; Thomas's son Warren by no recorded mother, his daughter Nora
        by Louisa Denton, and Margaret's stepson Edwin."""
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley', surname='Hartley')
        self._seed_person('p-bbbbbbbbbb', 'Margaret Cole', surname='Cole', sex='F')
        self._seed_person('p-cccccccccc', 'Calvin Hartley', surname='Hartley')
        self._seed_person('p-dddddddddd', 'Warren Hartley', surname='Hartley')
        self._seed_person('p-eeeeeeeeee', 'Nora Hartley', surname='Hartley', sex='F')
        self._seed_person('p-ffffffffff', 'Louisa Denton', surname='Denton', sex='F')
        self._seed_person('p-gggggggggg', 'Edwin Pryor', surname='Pryor')
        self._parent('p-cccccccccc', 'p-aaaaaaaaaa')
        self._parent('p-cccccccccc', 'p-bbbbbbbbbb')
        self._parent('p-dddddddddd', 'p-aaaaaaaaaa')
        self._parent('p-eeeeeeeeee', 'p-aaaaaaaaaa')
        self._parent('p-eeeeeeeeee', 'p-ffffffffff')
        self._seed_source('s-5555555555', 'Obituary', source_type='newspaper')
        self._seed_claim('c-5555555555', 's-5555555555', 'relationship', 'Her stepson',
                         subtype='step', persons=('p-gggggggggg', 'p-bbbbbbbbbb'),
                         roles={'p-gggggggggg': 'child', 'p-bbbbbbbbbb': 'parent'})
        self._parent('p-gggggggggg', 'p-bbbbbbbbbb', claim_id='c-5555555555')
        self._born('p-cccccccccc', '1866')

    def test_two_parents_never_married_get_a_sheet_with_no_marriage_on_it(self):
        self._parents()
        self._run(linked=False)
        page = self._read(PAGE)
        self.assertIn('<title>Thomas Hartley &amp; Margaret Cole', page)
        self.assertIn('Thomas Hartley &amp; Margaret Cole</h1>', page)
        self.assertEqual(re.findall(r'<p class="page-kind">(\w+)</p>', page),
                         ['Father', 'Mother'])
        # No marriage anywhere: no word for it and no double line.
        for word in ('Husband', 'Wife', 'Spouse', 'Married</dt>', 'm. ', 'marriage',
                     'fgs-mar-line'):
            self.assertNotIn(word, page)
        self.assertRegex(page, r'<dt>(?:<svg[^>]*><path[^>]*/></svg>)?Children</dt>\s*<dd>1</dd>')
        # Their child by both, never a half-brother, a half-sister or a
        # stepchild.
        self.assertIn('Calvin Hartley', page)
        for other in ('Warren Hartley', 'Nora Hartley', 'Edwin Pryor'):
            self.assertNotIn(other, page)
        # A father with a second family gets a second sheet.
        self.assertIn('Nora Hartley', self._read('families/p-aaaaaaaaaa_p-ffffffffff.html'))
        # No sheet for a stepmother and her stepson's father, or for a
        # father and an unrecorded mother.
        self.assertEqual(sorted(p.name for p in (self.out_dir / 'families').iterdir()),
                         ['p-aaaaaaaaaa_p-bbbbbbbbbb.html', 'p-aaaaaaaaaa_p-ffffffffff.html'])

    def test_each_parents_page_links_the_sheet(self):
        self._parents()
        self._run(linked=False)
        for pid in ('p-aaaaaaaaaa', 'p-bbbbbbbbbb'):
            page = self._read(f'persons/{pid}.html')
            plain = page[page.index('class="ptree-plain"'):page.index('</ul>', page.index('class="ptree-plain"'))]
            with self.subTest(pid):
                # In the sheet's own words, never "Other parent", which
                # reads as another parent of the person.
                self.assertRegex(plain, r'<li>Child with <a href="p-[ab]{10}\.html">[^<]+</a>: '
                                        r'<a href="p-cccccccccc\.html">Calvin Hartley</a>\.'
                                        r' <a class="ptree-sheet" href="\.\./families/'
                                        r'p-aaaaaaaaaa_p-bbbbbbbbbb\.html"')
                self.assertNotIn('Other parent', plain)
                self.assertNotIn('arried', plain.split('Child with', 1)[1].split('</li>', 1)[0])
                # The Descendants view, which draws the two of them
                # together, is offered and carries the sheet for their union.
                self.assertIn('data-ptree-view="descendants"', page)
                data = page.split('class="ptree-data"', 1)[1]
                self.assertIn('families/p-aaaaaaaaaa_p-bbbbbbbbbb.html', data)
        thomas = self._read('persons/p-aaaaaaaaaa.html')
        self.assertIn('aria-label="Family group sheet: Thomas and Margaret"', thomas)
        # Warren, with no other parent recorded, stays a plain child line.
        self.assertIn('<li>Child: <a href="p-dddddddddd.html">Warren Hartley</a>.', thomas)

    def test_a_marriage_recorded_later_keeps_the_same_page(self):
        self._parents()
        self._run(linked=False)
        self.assertNotIn('Husband', self._read(PAGE))
        self._spouses('p-aaaaaaaaaa', 'p-bbbbbbbbbb', '1867-01-01')
        self._run(linked=False)
        page = self._read(PAGE)
        self.assertEqual(re.findall(r'<p class="page-kind">(\w+)</p>', page),
                         ['Husband', 'Wife'])
        self.assertIn('<span class="fgs-mar-line"></span><em>m. 1867</em>', page)
        self.assertEqual(sorted(p.name for p in (self.out_dir / 'families').iterdir()),
                         ['p-aaaaaaaaaa_p-bbbbbbbbbb.html', 'p-aaaaaaaaaa_p-ffffffffff.html'])

    def test_a_childs_row_names_the_other_parent_of_their_children(self):
        # Thomas and Margaret married; their son Calvin had a daughter with
        # Louisa, never recorded married to him.
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley', surname='Hartley')
        self._seed_person('p-bbbbbbbbbb', 'Margaret Cole', surname='Cole', sex='F')
        self._seed_person('p-cccccccccc', 'Calvin Hartley', surname='Hartley')
        self._seed_person('p-ffffffffff', 'Louisa Denton', surname='Denton', sex='F')
        self._seed_person('p-eeeeeeeeee', 'Nora Hartley', surname='Hartley', sex='F')
        self._spouses('p-aaaaaaaaaa', 'p-bbbbbbbbbb', '1860-01-01')
        self._parent('p-cccccccccc', 'p-aaaaaaaaaa')
        self._parent('p-cccccccccc', 'p-bbbbbbbbbb')
        self._parent('p-eeeeeeeeee', 'p-cccccccccc')
        self._parent('p-eeeeeeeeee', 'p-ffffffffff')
        self._run(linked=False)
        page = self._read(PAGE)
        self.assertRegex(page, r'<td class="fgs-married fgs-unwed"><span class="fgs-spouse">Children with '
                               r'<a href="\.\./persons/p-ffffffffff\.html">Louisa Denton</a> '
                               r'<a class="fgs-down" href="p-cccccccccc_p-ffffffffff\.html"')
        # "Married" over "Children with Louisa Denton" would say Calvin
        # married her: the column is "Family".
        self.assertIn('<th>Family</th></tr></thead>', page)
        self.assertNotIn('<th>Married</th>', page)

    def _foster_pair(self, *, adopted_child=False):
        """Ada and Harriet, never recorded married, foster Calvin; with
        `adopted_child`, the two also adopted Edwin."""
        self._seed_person('p-aaaaaaaaaa', 'Ada Hartley', surname='Hartley', sex='F')
        self._seed_person('p-bbbbbbbbbb', 'Harriet Webb', surname='Webb', sex='F')
        self._seed_person('p-cccccccccc', 'Calvin Hartley', surname='Hartley')
        self._seed_source('s-2222222222', 'Court file', source_type='court')
        self._seed_claim('c-2222222222', 's-2222222222', 'relationship', 'Foster son',
                         subtype='foster',
                         persons=('p-cccccccccc', 'p-aaaaaaaaaa', 'p-bbbbbbbbbb'),
                         roles={'p-cccccccccc': 'child', 'p-aaaaaaaaaa': 'parent',
                                'p-bbbbbbbbbb': 'parent'})
        for par in ('p-aaaaaaaaaa', 'p-bbbbbbbbbb'):
            self._parent('p-cccccccccc', par, claim_id='c-2222222222')
        if adopted_child:
            self._seed_person('p-gggggggggg', 'Edwin Pryor', surname='Pryor')
            self._seed_claim('c-3333333333', 's-2222222222', 'relationship', 'Adopted son',
                             subtype='adoptive',
                             persons=('p-gggggggggg', 'p-aaaaaaaaaa', 'p-bbbbbbbbbb'),
                             roles={'p-gggggggggg': 'child', 'p-aaaaaaaaaa': 'parent',
                                    'p-bbbbbbbbbb': 'parent'})
            for par in ('p-aaaaaaaaaa', 'p-bbbbbbbbbb'):
                self._parent('p-gggggggggg', par, claim_id='c-3333333333')

    def test_two_foster_parents_get_no_sheet_and_no_link(self):
        # "Mother" and "Mother" over a foster child read as his birth
        # parents: the chart still draws the couple, with no sheet.
        self._foster_pair()
        self._run(linked=False)
        self.assertFalse((self.out_dir / PAGE).exists())
        for pid in ('p-aaaaaaaaaa', 'p-bbbbbbbbbb'):
            self.assertNotIn('p-aaaaaaaaaa_p-bbbbbbbbbb', self._read(f'persons/{pid}.html'))

    def test_a_foster_pair_who_also_adopted_a_child_gets_a_sheet(self):
        # Edwin, adopted by both, gives them a sheet; the foster son is on
        # it too, marked so.
        self._foster_pair(adopted_child=True)
        self._run(linked=False)
        page = self._read(PAGE)
        self.assertIn('Edwin Pryor', page)
        self.assertIn('(adopted)', page)
        self.assertIn('(foster)', page)

    def test_a_pair_whose_only_child_is_living_gets_no_sheet_on_the_shared_site(self):
        # Thomas and Margaret's one child together may still be living: a
        # page of theirs would hold no child and say they had one.
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley', surname='Hartley')
        self._seed_person('p-bbbbbbbbbb', 'Margaret Cole', surname='Cole', sex='F')
        self._seed_person('p-cccccccccc', 'Living Daughter', surname='Hartley', sex='F',
                          living='true')
        self._born('p-cccccccccc', '1950')
        self._parent('p-cccccccccc', 'p-aaaaaaaaaa')
        self._parent('p-cccccccccc', 'p-bbbbbbbbbb')
        self._run(linked=False)
        self.assertFalse((self.out_dir / PAGE).exists())
        for page in (self.out_dir / 'persons').glob('*.html'):
            self.assertNotIn('p-aaaaaaaaaa_p-bbbbbbbbbb', page.read_text(encoding='utf-8'))
        # The owner's preview shows the daughter, and so the sheet.
        self._run(linked=True)
        self.assertIn('Living Daughter', self._read(PAGE))

    def test_a_living_parent_gets_no_sheet_and_no_link(self):
        self._parents()
        self.conn.execute("UPDATE persons SET living = 'true' WHERE id = 'p-bbbbbbbbbb'")
        self._born('p-bbbbbbbbbb', '1950')
        self._run(linked=False)
        self.assertFalse((self.out_dir / PAGE).exists())
        self.assertNotIn('p-aaaaaaaaaa_p-bbbbbbbbbb', self._read('persons/p-aaaaaaaaaa.html'))

    def test_two_adoptive_mothers_get_a_sheet(self):
        self._seed_person('p-aaaaaaaaaa', 'Ada Hartley', surname='Hartley', sex='F')
        self._seed_person('p-bbbbbbbbbb', 'Harriet Webb', surname='Webb', sex='F')
        self._seed_person('p-cccccccccc', 'Calvin Hartley', surname='Hartley')
        self._seed_source('s-2222222222', 'Decree', source_type='court')
        self._seed_claim('c-2222222222', 's-2222222222', 'relationship', 'Son', subtype='adoptive',
                         persons=('p-cccccccccc', 'p-aaaaaaaaaa', 'p-bbbbbbbbbb'),
                         roles={'p-cccccccccc': 'child', 'p-aaaaaaaaaa': 'parent',
                                'p-bbbbbbbbbb': 'parent'})
        for par in ('p-aaaaaaaaaa', 'p-bbbbbbbbbb'):
            self._parent('p-cccccccccc', par, claim_id='c-2222222222')
        self._run(linked=False)
        page = self._read(PAGE)
        self.assertEqual(re.findall(r'<p class="page-kind">(\w+)</p>', page),
                         ['Mother', 'Mother'])
        self.assertIn('(adopted)', page)

    def test_a_birth_parent_and_a_step_parent_get_no_sheet(self):
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley', surname='Hartley')
        self._seed_person('p-bbbbbbbbbb', 'Margaret Cole', surname='Cole', sex='F')
        self._seed_person('p-cccccccccc', 'Calvin Hartley', surname='Hartley')
        self._parent('p-cccccccccc', 'p-aaaaaaaaaa')
        self._seed_source('s-5555555555', 'Obituary', source_type='newspaper')
        self._seed_claim('c-5555555555', 's-5555555555', 'relationship', 'Her stepson',
                         subtype='step', persons=('p-cccccccccc', 'p-bbbbbbbbbb'),
                         roles={'p-cccccccccc': 'child', 'p-bbbbbbbbbb': 'parent'})
        self._parent('p-cccccccccc', 'p-bbbbbbbbbb', claim_id='c-5555555555')
        self._run(linked=False)
        self.assertFalse((self.out_dir / PAGE).exists())


class SmallLabelTests(unittest.TestCase):
    """DESIGN's Don't list: no small labels in letterspaced capitals. The
    final audit found "FATHER" and "MOTHER" on the family sheet and "WHAT
    THIS RECORD SAYS ABOUT THOMAS" on every person page."""

    # The blank "Private" card in small capitals is DESIGN's own; the photo
    # page's inspector heads belong to another piece of work.
    ALLOWED = ('.fha-node-private .fha-name', '.tree-card-private .ped-name',
               '.family-chart .chart-private text', '.insp-h')

    def test_no_small_label_is_set_in_letterspaced_capitals(self):
        css = (Path(__file__).resolve().parents[1] / 'design' / 'styles.css').read_text(encoding='utf-8')
        css = re.sub(r'/\*.*?\*/', '', css, flags=re.S)
        caps = []
        for sel, body in re.findall(r'([^{}]+)\{([^{}]*)\}', css):
            sel = ' '.join(sel.split())
            if ('uppercase' in body or 'small-caps' in body) and 'letter-spacing' in body \
                    and sel not in self.ALLOWED:
                caps.append(sel)
        self.assertEqual(caps, [])


if __name__ == '__main__':
    unittest.main()
