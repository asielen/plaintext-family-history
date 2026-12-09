"""test_site_family_tree.py - the Family section of a person page (#606, #612).

One family tree with up to four views (Ancestors, Hourglass, Descendants,
In the full family chart), drawn as plain boxes with a no-script switch and
a no-script Step-family box, in place of the old person-page
charts (family chart, ancestor fan, "Where the family came from", "Who
overlapped", the family explorer and the completeness ring). On a shared
build a living or unknown adult is a "Private" box with nothing else on it,
a living person not known to be an adult is left out, and a restricted
person is left out (SPEC §21).
"""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_site import ROOT, _Base  # noqa: E402


class FamilyTreeTests(_Base):

    def _spouses(self, a, b, date=None, claim_id='c-rrrrrrrrrr'):
        for x, y in ((a, b), (b, a)):
            self.conn.execute(
                'INSERT INTO relationships(person_id, rel, other_id, claim_id, date_start) '
                'VALUES (?,?,?,?,?)', (x, 'spouse', y, claim_id, date))

    def _parent(self, child, parent, claim_id='c-rrrrrrrrrr'):
        self._seed_rel(child, 'parent', parent, claim_id=claim_id)
        self._seed_rel(parent, 'child', child, claim_id=claim_id)

    def _tree(self, page):
        start = page.index('class="family-tree"')
        return page[start:page.index('</section>', start)]

    def _view(self, tree, key):
        start = tree.index(f'ftree-view-{key}')
        nxt = tree.find('<div class="ftree-view ', start + 1)
        return tree[start:nxt if nxt != -1 else len(tree)]

    def _louisa(self):
        self._seed_person('p-1111111111', 'Louisa Denton', surname='Denton', sex='F')
        self._seed_person('p-2222222222', 'Edwin Pryor', surname='Pryor')
        self._seed_person('p-3333333333', 'Calvin Hartley', surname='Hartley')
        self._seed_person('p-4444444444', 'Nora Pryor', surname='Pryor', sex='F')
        self._seed_person('p-5555555555', 'Ada Hartley', surname='Hartley', sex='F')
        self._seed_person('p-6666666666', 'Warren Hartley', surname='Hartley')
        self._seed_person('p-7777777777', 'Harriet Webb', surname='Webb', sex='F')
        self._seed_person('p-8888888888', 'Abel Denton', surname='Denton')
        self._seed_person('p-9999999999', 'Rose Pryor', surname='Pryor', sex='F')
        self._spouses('p-1111111111', 'p-2222222222', '1895-01-01')
        self._spouses('p-1111111111', 'p-3333333333', '1903-09-10')
        for kid, parents in (('p-4444444444', ('p-1111111111', 'p-2222222222')),
                             ('p-5555555555', ('p-1111111111', 'p-3333333333')),
                             ('p-6666666666', ('p-3333333333', 'p-7777777777')),
                             ('p-1111111111', ('p-8888888888',)),
                             ('p-9999999999', ('p-4444444444',))):
            for par in parents:
                self._parent(kid, par)
        self._seed_source('s-5555555555', 'Obituary', source_type='newspaper')
        self._seed_claim('c-5555555555', 's-5555555555', 'relationship', 'Her stepson',
                         subtype='step', persons=('p-6666666666', 'p-1111111111'),
                         roles={'p-6666666666': 'child', 'p-1111111111': 'parent'})
        self._parent('p-6666666666', 'p-1111111111', claim_id='c-5555555555')

    def test_three_views_with_two_marriages_and_a_stepson(self):
        self._louisa()
        self._run(linked=False)
        page = self._read('persons/p-1111111111.html')
        tree = self._tree(page)
        # The switch: three plain-word choices, Hourglass chosen.
        self.assertIn('id="ftree-hourglass" checked', tree)
        for key in ('ancestors', 'hourglass', 'descendants'):
            self.assertIn(f'ftree-view-{key}', tree)
        hour = self._view(tree, 'hourglass')
        # Her father above her, and an empty slot for the mother not recorded.
        self.assertIn('Abel Denton', hour)
        self.assertIn('Not recorded', hour)
        # Her marriages left to right in date order with her in the middle:
        # Edwin, their daughter, Louisa, their daughter, Calvin, then
        # Calvin's other marriage on his far side.
        order = [hour.index(x) for x in (
            'Edwin Pryor', 'Nora Pryor', 'ftree-me', 'Ada Hartley', 'Calvin Hartley',
            'Warren Hartley', 'Harriet Webb')]
        self.assertEqual(order, sorted(order))
        self.assertIn('married 1895, first marriage', hour)
        self.assertIn('married 1903, her second marriage', hour)
        self.assertIn('Her child with Edwin', hour)
        self.assertIn('Her child with Calvin', hour)
        # Warren is a dashed stepchild, never one of her own children.
        self.assertRegex(hour, r'ftree-step ftree-stepfam[^>]*>Warren Hartley')
        self.assertIn('Her stepchild', hour)
        # Her granddaughter shows in Descendants only.
        self.assertNotIn('Rose Pryor', hour)
        self.assertIn('Rose Pryor', self._view(tree, 'descendants'))
        self.assertIn("A dashed box is a stepchild or a husband's or wife's other family.",
                      tree.replace('&#39;', "'"))

    def test_old_charts_are_gone_from_the_page(self):
        self._louisa()
        self._run(linked=False)
        page = self._read('persons/p-1111111111.html')
        for gone in ('fan-chart', 'heritage-chart', 'lifespan', 'fha-tree-explorer',
                     'class="pedigree', 'Who overlapped', 'Where the family came from',
                     'Ancestor fan', 'chart-save', 'How well documented'):
            self.assertNotIn(gone, page)
        # No chart data file is written for the page either.
        self.assertFalse(list((self.out_dir / 'data').glob('tree_p-1111111111_*')))

    def test_living_adult_is_a_private_box_and_living_child_is_left_out(self):
        self._seed_person('p-aaaaaaaaaa', 'Arthur Bell', surname='Bell')
        self._seed_person('p-bbbbbbbbbb', 'Living Wife', surname='Bell', sex='F', living='true')
        self._seed_person('p-cccccccccc', 'Living Grown Son', surname='Bell', living='true')
        self._seed_person('p-dddddddddd', 'Living Little Girl', surname='Bell', sex='F',
                          living='true')
        self._seed_person('p-eeeeeeeeee', 'Hidden Brother', surname='Bell',
                          frontmatter_extra='restricted: by-request')
        self._seed_person('p-ffffffffff', 'Grand Child', surname='Bell', living='true')
        self._spouses('p-aaaaaaaaaa', 'p-bbbbbbbbbb', '1970-01-01')
        self._parent('p-cccccccccc', 'p-aaaaaaaaaa')
        self._parent('p-dddddddddd', 'p-aaaaaaaaaa')
        self._parent('p-eeeeeeeeee', 'p-aaaaaaaaaa')
        # The grown son is an adult because he has a recorded child.
        self._parent('p-ffffffffff', 'p-cccccccccc')
        for pid, date in (('p-bbbbbbbbbb', '1945'), ('p-dddddddddd', '2019'),
                          ('p-ffffffffff', '2000')):
            self._seed_source('s-' + pid[2:], 'Birth', source_type='vital-record')
            self._seed_claim('c-' + pid[2:], 's-' + pid[2:], 'birth', 'Born', date_edtf=date,
                             persons=(pid,), roles={pid: 'child'})
        self._run(linked=False)
        tree = self._tree(self._read('persons/p-aaaaaaaaaa.html'))
        for leak in ('Living Wife', 'Living Grown Son', 'Living Little Girl',
                     'Hidden Brother', 'Grand Child', '1970', 'p-bbbbbbbbbb',
                     'p-cccccccccc', 'p-dddddddddd', 'p-eeeeeeeeee'):
            self.assertNotIn(leak, tree)
        hour = self._view(tree, 'hourglass')
        # Wife and grown son each a Private box; the girl and the
        # by-request son leave no box at all.
        self.assertEqual(hour.count('ftree-private'), 2)
        # A living wife's marriage gives no year.
        self.assertNotIn('married', hour)
        self.assertIn('Private&#34; is a relative who is living, or whose living status is not known.', tree)
        # Nothing is walked below a Private box.
        self.assertNotIn('ftree-view-descendants', tree)

        self._run(linked=True)
        tree = self._tree(self._read('persons/p-aaaaaaaaaa.html'))
        for name in ('Living Wife', 'Living Grown Son', 'Living Little Girl', 'Grand Child'):
            self.assertIn(name, tree)

    def test_a_private_ancestor_box_keeps_the_tree_shape(self):
        self._seed_person('p-aaaaaaaaaa', 'Dead Child', surname='Bell')
        self._seed_person('p-bbbbbbbbbb', 'Living Father', surname='Bell', living='unknown')
        self._parent('p-aaaaaaaaaa', 'p-bbbbbbbbbb')
        self._run(linked=False)
        tree = self._tree(self._read('persons/p-aaaaaaaaaa.html'))
        self.assertNotIn('Living Father', tree)
        self.assertIn('ftree-private', self._view(tree, 'ancestors'))

    def test_a_person_with_no_family_shows_no_section(self):
        self._seed_person('p-aaaaaaaaaa', 'Lone Person', surname='Lone')
        self._run(linked=False)
        page = self._read('persons/p-aaaaaaaaaa.html')
        self.assertNotIn('class="family-tree"', page)

    def _calvin_two_wives(self, louisa_first):
        """Calvin married Louisa and Harriet; Warren is Harriet's son and
        Louisa's stepson. With Louisa as the first wife, a child hung under
        the first marriage that lists him would land under hers."""
        self._seed_person('p-3333333333', 'Calvin Hartley', surname='Hartley')
        self._seed_person('p-1111111111', 'Louisa Denton', surname='Denton', sex='F')
        self._seed_person('p-7777777777', 'Harriet Webb', surname='Webb', sex='F')
        self._seed_person('p-6666666666', 'Warren Hartley', surname='Hartley')
        first, second = ((('p-1111111111', '1890-01-01'), ('p-7777777777', '1898-01-01'))
                         if louisa_first else
                         (('p-7777777777', '1890-01-01'), ('p-1111111111', '1898-01-01')))
        for wife, date in (first, second):
            self._spouses('p-3333333333', wife, date)
        self._parent('p-6666666666', 'p-3333333333')
        self._parent('p-6666666666', 'p-7777777777')
        self._seed_source('s-5555555555', 'Obituary', source_type='newspaper')
        self._seed_claim('c-5555555555', 's-5555555555', 'relationship', 'Her stepson',
                         subtype='step', persons=('p-6666666666', 'p-1111111111'),
                         roles={'p-6666666666': 'child', 'p-1111111111': 'parent'})
        self._parent('p-6666666666', 'p-1111111111', claim_id='c-5555555555')

    def test_a_son_hangs_under_his_own_mothers_marriage_not_his_stepmothers(self):
        self._calvin_two_wives(louisa_first=True)
        self._run(linked=False)
        hour = self._view(self._tree(self._read('persons/p-3333333333.html')), 'hourglass')
        # Louisa (first) is left of Calvin and Harriet (second) right of
        # him; Warren hangs under the marriage to Harriet, between them.
        louisa = hour[hour.index('Louisa Denton'):hour.index('ftree-me')]
        harriet = hour[hour.index('ftree-me'):hour.index('Harriet Webb')]
        self.assertNotIn('Warren Hartley', louisa)
        self.assertIn('Warren Hartley', harriet)
        self.assertIn('His child with Harriet', harriet)

    def _three_wives(self, *, third_living=False, undated=False):
        self._seed_person('p-aaaaaaaaaa', 'Arthur Bell', surname='Bell')
        self._seed_person('p-bbbbbbbbbb', 'Ann Bell', surname='Bell', sex='F')
        self._seed_person('p-cccccccccc', 'Beth Bell', surname='Bell', sex='F')
        self._spouses('p-aaaaaaaaaa', 'p-bbbbbbbbbb', '1950-01-01')
        self._spouses('p-aaaaaaaaaa', 'p-cccccccccc', None if undated else '1960-01-01')
        if third_living:
            # Living and not known to be an adult: left out, no box at all.
            self._seed_person('p-dddddddddd', 'Living Cora', surname='Bell', sex='F',
                              living='true')
            self._spouses('p-aaaaaaaaaa', 'p-dddddddddd', '1970-01-01')

    def test_marriages_are_numbered_when_all_are_shown_and_dated(self):
        self._three_wives()
        self._run(linked=False)
        tree = self._tree(self._read('persons/p-aaaaaaaaaa.html'))
        self.assertIn('married 1950, first marriage', tree)
        self.assertIn('married 1960, his second marriage', tree)

    def test_a_marriage_left_out_takes_the_numbers_away(self):
        self._three_wives(third_living=True)
        self._run(linked=False)
        tree = self._tree(self._read('persons/p-aaaaaaaaaa.html'))
        self.assertIn('married 1950', tree)
        self.assertNotIn('first marriage', tree)
        self.assertNotIn('Living Cora', tree)

    def test_an_undated_marriage_takes_the_numbers_away(self):
        self._three_wives(undated=True)
        self._run(linked=False)
        tree = self._tree(self._read('persons/p-aaaaaaaaaa.html'))
        self.assertIn('married 1950', tree)
        self.assertNotIn('first marriage', tree)
        self.assertNotIn('second marriage', tree)

    def test_one_view_has_no_switch(self):
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley', surname='Hartley')
        self._seed_person('p-bbbbbbbbbb', 'Margaret Cole', surname='Cole', sex='F')
        self._spouses('p-aaaaaaaaaa', 'p-bbbbbbbbbb', '1871-02-15')
        self._run(linked=False)
        tree = self._tree(self._read('persons/p-aaaaaaaaaa.html'))
        self.assertNotIn('ftree-mode', tree)
        self.assertIn('ftree-only', tree)
        self.assertIn('married 1871', tree)
        self.assertNotIn('first marriage', tree)

    def test_friends_and_family_lists_only_people_outside_the_family(self):
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley', surname='Hartley')
        self._seed_person('p-bbbbbbbbbb', 'Margaret Cole', surname='Cole', sex='F')
        self._seed_person('p-cccccccccc', 'Charley Layng', surname='Layng')
        self._spouses('p-aaaaaaaaaa', 'p-bbbbbbbbbb', '1871')
        self._seed_rel('p-aaaaaaaaaa', 'associate', 'p-cccccccccc')
        self._run(linked=False)
        page = self._read('persons/p-aaaaaaaaaa.html')
        friends = page[page.index('id="friends"'):]
        friends = friends[:friends.index('</dl>')]
        self.assertIn('Charley Layng', friends)
        self.assertNotIn('Margaret Cole', friends)

    def test_the_ring_is_the_workbench_alone(self):
        (self.archive_root / 'fha.yaml').write_text(
            'site:\n  completeness_rings: true\n', encoding='utf-8')
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley', surname='Hartley')
        result = self._run(linked=False)
        self.assertNotIn('How well documented', self._read('persons/p-aaaaaaaaaa.html'))
        self.assertTrue(any('completeness_rings' in m for m in result['messages']))
        self._run(linked=True, workbench=True)
        self.assertIn('How well documented', self._read('persons/p-aaaaaaaaaa.html'))



class TwoMarriagesTests(_Base):
    """The owner's worked example (#612): a widow who married again, her
    children by each husband, and the second husband's children by a first
    wife the records do not name. Ida married Arthur (1902), who died, then
    Harold (1917). Paul and Mary Ann are Arthur's; Joan is Harold's; Terry,
    Carl and Susan are Harold's by his first wife. Paul married Helen and had
    Emily; Mary Ann married twice and had no children; James never married;
    Carl married Gail and had Owen; Susan married Glenn, Neil and Victor and
    had Cody with Glenn."""

    IDA, ARTHUR, HAROLD = 'p-1000000000', 'p-1100000000', 'p-1200000000'
    PAUL, MARYANN, JAMES, JOAN = 'p-2000000000', 'p-2100000000', 'p-2200000000', 'p-2300000000'
    TERRY, CARL, SUSAN = 'p-3000000000', 'p-3100000000', 'p-3200000000'
    HELEN, WALTER, FRANK, GAIL = 'p-4000000000', 'p-4100000000', 'p-4200000000', 'p-4300000000'
    GLENN, NEIL, VICTOR = 'p-4400000000', 'p-4500000000', 'p-4600000000'
    EMILY, OWEN, CODY = 'p-5000000000', 'p-5100000000', 'p-5200000000'

    def _spouses(self, a, b, date=None, claim_id='c-rrrrrrrrrr'):
        for x, y in ((a, b), (b, a)):
            self.conn.execute(
                'INSERT INTO relationships(person_id, rel, other_id, claim_id, date_start) '
                'VALUES (?,?,?,?,?)', (x, 'spouse', y, claim_id, date))

    def _parent(self, child, parent, claim_id='c-rrrrrrrrrr'):
        self._seed_rel(child, 'parent', parent, claim_id=claim_id)
        self._seed_rel(parent, 'child', child, claim_id=claim_id)

    def _family(self):
        for pid, name, surname, sex in (
                (self.IDA, 'Ida Castle', 'Castle', 'F'),
                (self.ARTHUR, 'Arthur Penrose', 'Penrose', 'M'),
                (self.HAROLD, 'Harold Lindqvist', 'Lindqvist', 'M'),
                (self.PAUL, 'Paul Penrose', 'Penrose', 'M'),
                (self.MARYANN, 'Mary Ann Penrose', 'Penrose', 'F'),
                (self.JAMES, 'James Penrose', 'Penrose', 'M'),
                (self.JOAN, 'Joan Lindqvist', 'Lindqvist', 'F'),
                (self.TERRY, 'Terry Lindqvist', 'Lindqvist', 'unknown'),
                (self.CARL, 'Carl Lindqvist', 'Lindqvist', 'M'),
                (self.SUSAN, 'Susan Lindqvist', 'Lindqvist', 'F'),
                (self.HELEN, 'Helen Dorsey', 'Dorsey', 'F'),
                (self.WALTER, 'Walter Briggs', 'Briggs', 'M'),
                (self.FRANK, 'Frank Odell', 'Odell', 'M'),
                (self.GAIL, 'Gail Hensley', 'Hensley', 'F'),
                (self.GLENN, 'Glenn Avery', 'Avery', 'M'),
                (self.NEIL, 'Neil Barlow', 'Barlow', 'M'),
                (self.VICTOR, 'Victor Kemp', 'Kemp', 'M'),
                (self.EMILY, 'Emily Penrose', 'Penrose', 'F'),
                (self.OWEN, 'Owen Lindqvist', 'Lindqvist', 'M'),
                (self.CODY, 'Cody Avery', 'Avery', 'M')):
            self._seed_person(pid, name, surname=surname, sex=sex)
        for a, b, date in ((self.IDA, self.ARTHUR, '1902-01-01'),
                           (self.IDA, self.HAROLD, '1917-01-01'),
                           (self.PAUL, self.HELEN, '1929-01-01'),
                           (self.MARYANN, self.WALTER, '1926-01-01'),
                           (self.MARYANN, self.FRANK, '1940-01-01'),
                           (self.CARL, self.GAIL, '1923-01-01'),
                           (self.SUSAN, self.GLENN, '1920-01-01'),
                           (self.SUSAN, self.NEIL, '1931-01-01'),
                           (self.SUSAN, self.VICTOR, '1945-01-01')):
            self._spouses(a, b, date)
        for kid, parents in ((self.PAUL, (self.IDA, self.ARTHUR)),
                             (self.MARYANN, (self.IDA, self.ARTHUR)),
                             (self.JAMES, (self.IDA, self.ARTHUR)),
                             (self.JOAN, (self.IDA, self.HAROLD)),
                             (self.TERRY, (self.HAROLD,)),
                             (self.CARL, (self.HAROLD,)),
                             (self.SUSAN, (self.HAROLD,)),
                             (self.EMILY, (self.PAUL, self.HELEN)),
                             (self.OWEN, (self.CARL, self.GAIL)),
                             (self.CODY, (self.SUSAN, self.GLENN))):
            for par in parents:
                self._parent(kid, par)

    def _tree(self, pid):
        page = self._read(f'persons/{pid}.html')
        start = page.index('class="family-tree"')
        return page[start:page.index('</section>', start)]

    def _view(self, tree, key):
        start = tree.index(f'ftree-view-{key}')
        nxt = tree.find('<div class="ftree-view ', start + 1)
        return tree[start:nxt if nxt != -1 else len(tree)]

    def test_hourglass_runs_left_to_right_with_her_in_the_middle(self):
        self._family()
        self._run(linked=False)
        hour = self._view(self._tree(self.IDA), 'hourglass')
        # First husband, their children, Ida, her child with Harold, Harold,
        # then his first marriage: its children and a wife not recorded.
        order = [hour.index(x) for x in (
            'Arthur Penrose', 'Her children with Arthur', 'ftree-me', 'Joan Lindqvist',
            'Her child with Harold', 'Harold Lindqvist', 'Her stepchildren', 'Not recorded')]
        self.assertEqual(order, sorted(order))
        for kid in ('Paul Penrose', 'Mary Ann Penrose', 'James Penrose'):
            self.assertTrue(order[0] < hour.index(kid) < order[1], kid)
        for kid in ('Terry Lindqvist', 'Carl Lindqvist', 'Susan Lindqvist'):
            self.assertTrue(order[5] < hour.index(kid) < order[6], kid)
        self.assertIn('married 1902, first marriage', hour)
        self.assertIn('married 1917, her second marriage', hour)
        # The stepchildren and the unnamed first wife are dashed, and the
        # Step-family switch hides them; her own children are not.
        for name in ('Terry Lindqvist', 'Carl Lindqvist', 'Susan Lindqvist'):
            self.assertRegex(hour, r'ftree-step ftree-stepfam[^>]*>' + name)
        self.assertRegex(hour, r'ftree-cell ftree-stepfam"><span class="ftree-node ftree-empty '
                               r'ftree-stepfam">Not recorded')
        for name in ('Paul Penrose', 'Joan Lindqvist'):
            self.assertNotRegex(hour, r'ftree-stepfam[^>]*>' + name)
        # The parents' row sits over her column.
        self.assertNotIn('ftree-hg-parents', hour)   # no parents recorded here
        # Grandchildren stay in Descendants.
        self.assertNotIn('Emily Penrose', hour)

    def test_the_step_family_switch(self):
        self._family()
        self._run(linked=False)
        tree = self._tree(self.IDA)
        self.assertIn('<input type="checkbox" class="ftree-stepswitch" id="ftree-stepfam" checked>', tree)
        self.assertIn('>Step-family</label>', tree)
        # The switch sits before the views, so the stylesheet can reach them.
        self.assertLess(tree.index('ftree-stepswitch'), tree.index('ftree-body'))
        css = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')
        self.assertIn('.ftree-stepswitch:not(:checked) ~ .ftree-body .ftree-stepfam { display: none; }',
                      css)
        # Arthur has no other family: no switch on his page... he has no
        # page here either, so check Paul, whose family has no step ties.
        self.assertNotIn('ftree-stepswitch', self._tree(self.PAUL))

    def test_descendants_has_two_columns_and_each_childs_marriages(self):
        self._family()
        self._run(linked=False)
        desc = self._view(self._tree(self.IDA), 'descendants')
        self.assertEqual(desc.count('<p class="ftree-dhead">Children</p>'
                                    '<p class="ftree-dhead">Grandchildren</p>'), 3)
        # One group per marriage, then the stepchildren.
        groups = desc.split('<div class="ftree-dgroup')[1:]
        self.assertEqual(len(groups), 3)
        self.assertIn('Arthur Penrose', groups[0])
        self.assertIn('Harold Lindqvist', groups[1])
        self.assertIn('ftree-stepfam', groups[2][:30])
        self.assertIn('Her stepchildren, children of Harold', groups[2])

        def row(group, name):
            # The child's cell and the grandchildren cell beside it.
            start = group.index('<div class="ftree-dchild">', group.index(name) - 200)
            end = group.index('</div>', group.index('<div class="ftree-dkids">', start)) + 6
            return group[start:end]

        paul = row(groups[0], 'Paul Penrose')
        self.assertIn('married <a href="p-4000000000.html">Helen Dorsey</a>', paul)
        self.assertIn('Emily Penrose', paul[paul.index('ftree-dkids'):])
        # A child who married twice and had no children: both husbands, an
        # empty second column.
        mary = row(groups[0], 'Mary Ann Penrose')
        self.assertIn('Walter Briggs</a> and <a href="p-4200000000.html">Frank Odell</a>', mary)
        self.assertIn('<div class="ftree-dkids"></div>', mary)
        # A child who never married: no "married", an empty second column.
        james = row(groups[0], 'James Penrose')
        self.assertNotIn('married', james)
        self.assertIn('<div class="ftree-dkids"></div>', james)
        # A stepchild with a husband or wife and children.
        carl = row(groups[2], 'Carl Lindqvist')
        self.assertIn('Gail Hensley', carl)
        self.assertIn('Owen Lindqvist', carl)
        # Married three times with a child from the first: the child says
        # which marriage; a once-married child's children do not.
        susan = row(groups[2], 'Susan Lindqvist')
        self.assertIn('Glenn Avery</a>, <a href="p-4500000000.html">Neil Barlow</a> and '
                      '<a href="p-4600000000.html">Victor Kemp</a>', susan)
        self.assertRegex(susan, r'Cody Avery<small>with Glenn</small>')
        self.assertNotIn('<small>with ', paul)
        # Stepchildren and their families are dashed and switchable.
        self.assertRegex(carl, r'ftree-step ftree-stepfam[^>]*>Owen Lindqvist')

    def test_boxes_are_coloured_by_sex_and_a_private_box_is_not(self):
        self._family()
        self._seed_person('p-6000000000', 'Living Granddaughter', surname='Lindqvist', sex='F',
                          living='true')
        self._parent('p-6000000000', self.JOAN)
        # A recorded child makes her a known adult: a Private box.
        self._seed_person('p-6100000000', 'Great Grandson', surname='Lindqvist', living='false')
        self._parent('p-6100000000', 'p-6000000000')
        self._run(linked=False)
        tree = self._tree(self.IDA)
        self.assertRegex(tree, r'ftree-sex-m" href="p-1100000000.html">Arthur Penrose')
        self.assertRegex(tree, r'ftree-sex-f" href="p-2300000000.html">Joan Lindqvist')
        # Terry's record says sex unknown: no colour.
        self.assertRegex(tree, r'class="ftree-node ftree-step ftree-stepfam" href="p-3000000000.html"')
        self.assertIn('<span class="ftree-node ftree-private">Private</span>', tree)
        self.assertNotIn('Living Granddaughter', tree)
        self.assertIn('Pale blue boxes are men and lilac boxes women.', tree)

    def test_a_private_husband_brings_no_step_family(self):
        self._family()
        self.conn.execute("UPDATE persons SET living = 'true' WHERE id = ?", (self.HAROLD,))
        self._run(linked=False)
        tree = self._tree(self.IDA)
        self.assertNotIn('Harold Lindqvist', tree)
        for name in ('Terry Lindqvist', 'Carl Lindqvist', 'Susan Lindqvist', 'Owen Lindqvist'):
            self.assertNotIn(name, tree)
        self.assertNotIn('ftree-stepswitch', tree)
        # Her own child by him still shows, under a Private husband.
        self.assertIn('Joan Lindqvist', self._view(tree, 'hourglass'))

    def test_a_living_stepchild_follows_the_tree_rule(self):
        self._family()
        # Susan living with a recorded child: a Private box with nothing
        # walked below it. Terry living with no birth: left out.
        self.conn.execute("UPDATE persons SET living = 'true' WHERE id IN (?, ?)",
                          (self.SUSAN, self.TERRY))
        self._run(linked=False)
        tree = self._tree(self.IDA)
        for leak in ('Susan Lindqvist', 'Terry Lindqvist', 'Cody Avery', 'Glenn Avery'):
            self.assertNotIn(leak, tree)
        self.assertIn('Private', self._view(tree, 'hourglass'))
        self.assertIn('Carl Lindqvist', tree)

    def test_his_page_mirrors_hers(self):
        # From Harold's side, Ida is on his right and her first marriage
        # hangs off her far side as his stepchildren. His own children by a
        # wife the records do not name sit in a row of their own.
        self._family()
        self._run(linked=False)
        hour = self._view(self._tree(self.HAROLD), 'hourglass')
        order = [hour.index(x) for x in (
            'ftree-me', 'Joan Lindqvist', 'His child with Ida', 'Ida Castle',
            'her first marriage', 'Paul Penrose', 'His stepchildren', 'Arthur Penrose',
            'ftree-extra', 'Terry Lindqvist', 'His other children')]
        self.assertEqual(order, sorted(order))

    def _dated(self, pid, ctype, year):
        sid, cid = 's-' + ctype[0] + pid[3:], 'c-' + ctype[0] + pid[3:]
        self._seed_source(sid, ctype.title(), source_type='vital-record')
        self._seed_claim(cid, sid, ctype, ctype.title(), date_edtf=year, persons=(pid,))
        self.conn.execute('UPDATE claims SET date_max = ? WHERE id = ?', (f'{year}-12-31', cid))

    def test_a_child_born_after_the_marriage_ended_is_no_stepchild(self):
        # Ida died in 1962, ending her marriage to Harold. A son Harold had
        # in 1965 with a later wife was never her stepson; Carl, born 1898,
        # was; Terry and Susan have no dates and stay.
        self._family()
        self._seed_person('p-3300000000', 'Late Son', surname='Lindqvist')
        self._parent('p-3300000000', self.HAROLD)
        self._dated(self.IDA, 'death', '1962')
        self._dated('p-3300000000', 'birth', '1965')
        self._dated(self.CARL, 'birth', '1898')
        self.conn.execute("UPDATE relationships SET date_end = '1962-01-01' WHERE rel = 'spouse' "
                          "AND ((person_id = ? AND other_id = ?) OR (person_id = ? AND other_id = ?))",
                          (self.IDA, self.HAROLD, self.HAROLD, self.IDA))
        self._run(linked=False)
        tree = self._tree(self.IDA)
        self.assertNotIn('Late Son', tree)
        for name in ('Carl Lindqvist', 'Terry Lindqvist', 'Susan Lindqvist'):
            self.assertIn(name, self._view(tree, 'hourglass'))

    def test_later_marriages_say_whose_they_are(self):
        # Three husbands: the label on the third rule sits between husbands
        # two and three, so it names whose marriage it is.
        self._family()
        self._seed_person('p-1300000000', 'Otto Brandt', surname='Brandt')
        self._spouses(self.IDA, 'p-1300000000', '1955-01-01')
        self._run(linked=False)
        hour = self._view(self._tree(self.IDA), 'hourglass')
        self.assertIn('married 1902, first marriage', hour)
        self.assertIn('married 1917, her second marriage', hour)
        self.assertIn('married 1955, her third marriage', hour)
        self.assertLess(hour.index('Harold Lindqvist'), hour.index('her third marriage'))
        self.assertLess(hour.index('her third marriage'), hour.index('Otto Brandt'))

    def test_the_key_explains_only_boxes_that_show(self):
        self._family()
        self._seed_person('p-0100000000', 'Ida Father', surname='Castle')
        self._parent(self.IDA, 'p-0100000000')
        self._run(linked=False)
        tree = self._tree(self.IDA)
        anc = self._view(tree, 'ancestors')
        # Ancestors draws no dashed box and no step-family.
        self.assertNotIn('A dashed box', anc)
        self.assertIn('"Not recorded"', anc.replace('&#34;', '"'))   # her mother
        hour = self._view(tree, 'hourglass').replace('&#39;', "'").replace('&#34;', '"')
        # In the hourglass every dashed box is step-family, so the Step-family
        # switch hides the line with them; the mother's "Not recorded" box
        # is not step-family, so that line stays.
        self.assertIn('<span class="ftree-stepfam">A dashed box is a stepchild', hour)
        self.assertIn('<span>"Not recorded" is a parent', hour)
        self.assertIn('<span>Pale blue boxes', hour)

    # - a sealed record never changes the shared tree -

    def _sealed(self, pid, ctype, year):
        """A birth or death the shared site may not show: its source is
        restricted, as in the module's other privacy fixtures."""
        sid, cid = 's-x' + ctype[0] + pid[4:], 'c-x' + ctype[0] + pid[4:]
        self._seed_source(sid, 'Sealed ' + ctype, source_type='vital-record', restricted=1)
        self._seed_claim(cid, sid, ctype, ctype.title(), date_edtf=year, persons=(pid,))
        self.conn.execute('UPDATE claims SET date_max = ? WHERE id = ?', (f'{year}-12-31', cid))

    def _retie(self, kid, parent, *ties):
        """Replace the plain parent tie of `kid` and `parent` with claims:
        each tie is (claim id, subtype, restricted)."""
        self.conn.execute(
            "DELETE FROM relationships WHERE claim_id = 'c-rrrrrrrrrr' AND "
            "((person_id = ? AND other_id = ?) OR (person_id = ? AND other_id = ?))",
            (kid, parent, parent, kid))
        for cid, subtype, restricted in ties:
            sid = 's-' + cid[2:]
            self._seed_source(sid, 'Tie', source_type='other', restricted=restricted)
            self._seed_claim(cid, sid, 'relationship', 'Tie', subtype=subtype,
                             persons=(kid, parent), roles={kid: 'child', parent: 'parent'})
            self._parent(kid, parent, claim_id=cid)

    def _ida_widowed_harold(self):
        # Ida died in 1962, ending her marriage to Harold; Late Son was born
        # to Harold in 1965.
        self._family()
        self._seed_person('p-3300000000', 'Late Son', surname='Lindqvist')
        self._parent('p-3300000000', self.HAROLD)
        self.conn.execute("UPDATE relationships SET date_end = '1962-01-01' WHERE rel = 'spouse' "
                          "AND ((person_id = ? AND other_id = ?) OR (person_id = ? AND other_id = ?))",
                          (self.IDA, self.HAROLD, self.HAROLD, self.IDA))

    def test_a_sealed_birth_never_drops_a_stepchild(self):
        self._ida_widowed_harold()
        self._dated(self.IDA, 'death', '1962')
        self._sealed('p-3300000000', 'birth', '1965')
        self._run(linked=False)
        self.assertIn('Late Son', self._view(self._tree(self.IDA), 'hourglass'))
        # The private preview reads every record, and the rule applies.
        self._run(linked=True)
        self.assertNotIn('Late Son', self._tree(self.IDA))

    def test_a_sealed_death_never_ends_a_marriage_for_the_step_rule(self):
        self._ida_widowed_harold()
        self._sealed(self.IDA, 'death', '1962')
        self._dated('p-3300000000', 'birth', '1965')
        self._run(linked=False)
        self.assertIn('Late Son', self._view(self._tree(self.IDA), 'hourglass'))

    def test_a_sealed_birth_never_makes_a_stepmother_sentence(self):
        # Carl's only birth record is sealed, so the shared page cannot
        # show he was alive during her marriage to his father.
        self._family()
        self._sealed(self.CARL, 'birth', '1898')
        self._run(linked=False)
        self.assertNotIn('Stepmother of', self._read(f'persons/{self.IDA}.html'))
        self._run(linked=True)
        self.assertIn('Stepmother of', self._read(f'persons/{self.IDA}.html'))

    def test_a_sealed_birth_tie_never_makes_an_adopted_child_a_stepchild(self):
        # Harold adopted Terry by a public record; a sealed record calls him
        # Harold's son by birth. The shared tree reads only the adoption, so
        # Terry is not Ida's stepchild there.
        self._family()
        self._retie(self.TERRY, self.HAROLD, ('c-t1aaaaaaaa', 'adoptive', 0),
                    ('c-t2aaaaaaaa', 'biological', 1))
        self._run(linked=False)
        self.assertNotIn('Terry Lindqvist', self._tree(self.IDA))
        self._run(linked=True)
        self.assertIn('Terry Lindqvist', self._view(self._tree(self.IDA), 'hourglass'))

    def test_a_sealed_birth_tie_never_makes_her_stepchild_her_own(self):
        # Kay is Harold's daughter. A public record calls her Ida's
        # stepdaughter; a sealed one calls her Ida's own. The shared tree
        # draws her with Harold's other family, dashed.
        self._family()
        self._seed_person('p-3400000000', 'Kay Lindqvist', surname='Lindqvist', sex='F')
        self._parent('p-3400000000', self.HAROLD)
        self._parent('p-3400000000', self.IDA)
        self._retie('p-3400000000', self.IDA, ('c-k1aaaaaaaa', 'step', 0),
                    ('c-k2aaaaaaaa', 'biological', 1))
        self._run(linked=False)
        hour = self._view(self._tree(self.IDA), 'hourglass')
        self.assertRegex(hour, r'ftree-step ftree-stepfam[^>]*>Kay Lindqvist')

    def test_a_sealed_birth_tie_never_puts_a_child_under_a_marriage(self):
        # Joan is Ida's daughter. Harold is her stepfather by a public
        # record and her father by a sealed one. On the shared site she is
        # not drawn as Harold's child, nor written as Ida's child "with" him.
        self._family()
        self._retie(self.JOAN, self.HAROLD, ('c-j1aaaaaaaa', 'step', 0),
                    ('c-j2aaaaaaaa', 'biological', 1))
        self._run(linked=False)
        page = self._read(f'persons/{self.IDA}.html')
        hour = self._view(self._tree(self.IDA), 'hourglass')
        self.assertNotIn('Her child with Harold', hour)
        self.assertIn('Her other children', hour)
        self.assertNotRegex(page, r'Joan Lindqvist</a> with <a[^>]*>Harold Lindqvist')

    def test_a_grandchild_names_the_marriage_by_birth_not_a_stepfather(self):
        # Susan's later husband Abe (an id that sorts before Glenn's) is
        # recorded as Cody's stepfather. Cody still came from her marriage
        # to Glenn, and Descendants says so.
        self._family()
        self._seed_person('p-4050000000', 'Abe Ames', surname='Ames')
        self._spouses(self.SUSAN, 'p-4050000000', '1950-01-01')
        self._retie(self.CODY, 'p-4050000000', ('c-a1aaaaaaaa', 'step', 0))
        self._run(linked=False)
        desc = self._view(self._tree(self.IDA), 'descendants')
        self.assertIn('Cody Avery<small>with Glenn</small>', desc)
        self.assertNotIn('with Abe', desc)

    def _arthurs_first_family(self):
        # Arthur had a first wife, Rose, and a son with her before Ida.
        self._seed_person('p-1400000000', 'Rose Hale', surname='Hale', sex='F')
        self._seed_person('p-2400000000', 'Early Penrose', surname='Penrose')
        self._spouses(self.ARTHUR, 'p-1400000000', '1898-01-01')
        self._parent('p-2400000000', self.ARTHUR)
        self._parent('p-2400000000', 'p-1400000000')

    def test_the_first_husbands_other_marriage_sits_between_its_two_partners(self):
        # On the left the line reads [Rose][their rule, Early under it]
        # [Arthur][his rule with Ida][Ida]: the other marriage's rule sits
        # between its own two partners, never outside them.
        self._family()
        self._arthurs_first_family()
        self._run(linked=False)
        hour = self._view(self._tree(self.IDA), 'hourglass')
        cells = re.findall(r'<div class="ftree-(cell|u)[^"]*">', hour)
        self.assertEqual(cells[:5], ['cell', 'u', 'cell', 'u', 'cell'])
        order = [hour.index(x) for x in ('Rose Hale', 'Early Penrose', 'Arthur Penrose',
                                         'Her children with Arthur', 'ftree-me')]
        self.assertEqual(order, sorted(order))

    def test_the_parents_follow_her_when_the_step_family_is_hidden(self):
        # Two step cells sit left of Arthur, so Ida is in column 5 with them
        # and column 3 without them; the parents carry both and the
        # stylesheet picks one by the Step-family box.
        self._family()
        self._arthurs_first_family()
        self._seed_person('p-0100000000', 'Ida Father', surname='Castle')
        self._parent(self.IDA, 'p-0100000000')
        self._run(linked=False)
        hour = self._view(self._tree(self.IDA), 'hourglass')
        self.assertIn('style="--ftree-col: 5; --ftree-col-nostep: 3"', hour)
        css = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')
        self.assertIn('.ftree-hg > .ftree-hg-parents { grid-column: var(--ftree-col); }', css)
        self.assertIn('.ftree-stepswitch:not(:checked) ~ .ftree-body .ftree-hg > .ftree-hg-parents '
                      '{ grid-column: var(--ftree-col-nostep); }', css)

    def test_descendants_is_offered_for_a_stepchilds_family_alone(self):
        # Mae married Harold and had no children; his son Carl has a wife
        # and a son. Descendants still has something to show.
        self._family()
        self._seed_person('p-1500000000', 'Mae Orr', surname='Orr', sex='F')
        self._spouses('p-1500000000', self.HAROLD, '1955-01-01')
        self._run(linked=False)
        tree = self._tree('p-1500000000')
        self.assertIn('ftree-view-descendants', tree)
        desc = self._view(tree, 'descendants')
        self.assertIn('Owen Lindqvist', desc)
        self.assertIn('Her stepchildren', desc)

    def test_a_guessed_marriage_of_a_child_says_it_is_a_guess(self):
        # Workbench: Paul's record guesses a second wife with no source. The
        # Descendants row must not read as a recorded marriage.
        self._family()
        self._seed_person('p-4700000000', 'Guess Wife', surname='Guess', sex='F')
        path = next((self.archive_root / 'people').glob(f'*{self.PAUL}.md'))
        path.write_text(f'---\nid: {self.PAUL}\nname: Paul Penrose\nrelationships:\n'
                        '  - to: "[[p-4700000000|Guess Wife]]"\n    type: spouse\n'
                        '    status: hypothesis\n---\n# Paul\n', encoding='utf-8', newline='')
        self._run(linked=True, workbench=True)
        desc = self._view(self._tree(self.IDA), 'descendants')
        row = desc[desc.index('Paul Penrose'):]
        row = row[:row.index('</span>', row.index('ftree-spouses'))]
        self.assertIn('Guess Wife</a> (unsourced hypothesis)', row)
        self.assertNotRegex(row, r'Helen Dorsey</a> \(unsourced')

    def test_one_marriage_with_both_parents_keeps_the_rule_on_the_person(self):
        # The common case: a man with both parents and one wife. The parents
        # must not widen his column (or the marriage rule stops short of his
        # box), and with him first in the line they hang from his left edge.
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley', surname='Hartley')
        self._seed_person('p-bbbbbbbbbb', 'Margaret Cole', surname='Cole', sex='F')
        self._seed_person('p-cccccccccc', 'Caleb Hartley', surname='Hartley')
        self._seed_person('p-dddddddddd', 'Chastina Reed', surname='Reed', sex='F')
        self._seed_person('p-eeeeeeeeee', 'Calvin Hartley', surname='Hartley')
        self._spouses('p-aaaaaaaaaa', 'p-bbbbbbbbbb', '1871-01-01')
        for kid, par in (('p-aaaaaaaaaa', 'p-cccccccccc'), ('p-aaaaaaaaaa', 'p-dddddddddd'),
                         ('p-eeeeeeeeee', 'p-aaaaaaaaaa'), ('p-eeeeeeeeee', 'p-bbbbbbbbbb')):
            self._parent(kid, par)
        self._run(linked=False)
        hour = self._view(self._tree('p-aaaaaaaaaa'), 'hourglass')
        self.assertIn('<div class="ftree-hg-parents ftree-hg-parents-start ftree-hg-parents-start-nostep" '
                      'style="--ftree-col: 1; --ftree-col-nostep: 1">',
                      hour)
        order = [hour.index(x) for x in ('Caleb Hartley', 'Chastina Reed', 'ftree-me',
                                         'married 1871', 'Calvin Hartley', 'Margaret Cole')]
        self.assertEqual(order, sorted(order))
        css = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')
        rule = css[css.index('.ftree-hg-parents {'):]
        self.assertIn('contain: inline-size', rule[:rule.index('}')])
        self.assertIn('.ftree-hg-parents-start .ftree-row { align-self: flex-start; }', css)
        # The script that brings his box into view on a narrow screen.
        self.assertIn("querySelector('.ftree-me')", self._read('persons/p-aaaaaaaaaa.html'))


class FullFamilyChartTests(_Base):
    """The "In the full family chart" view: the line from an ancestor of
    the home person down to the home person."""

    def _spouses(self, a, b, date=None, claim_id='c-rrrrrrrrrr'):
        for x, y in ((a, b), (b, a)):
            self.conn.execute(
                'INSERT INTO relationships(person_id, rel, other_id, claim_id, date_start) '
                'VALUES (?,?,?,?,?)', (x, 'spouse', y, claim_id, date))

    def _parent(self, child, parent, claim_id='c-rrrrrrrrrr'):
        self._seed_rel(child, 'parent', parent, claim_id=claim_id)
        self._seed_rel(parent, 'child', child, claim_id=claim_id)

    def _line(self, *, home_living='false'):
        """Alex (home) is the son of James and Karen; James is the son of
        Arthur and Ida; Ida also married Harold."""
        self._seed_person('p-aaaaaaaaaa', 'Alex Bradford', surname='Bradford', living=home_living)
        self._seed_person('p-bbbbbbbbbb', 'James Bradford', surname='Bradford')
        self._seed_person('p-cccccccccc', 'Karen Holt', surname='Holt', sex='F')
        self._seed_person('p-dddddddddd', 'Arthur Bradford', surname='Bradford')
        self._seed_person('p-eeeeeeeeee', 'Ida Castle', surname='Castle', sex='F')
        self._seed_person('p-ffffffffff', 'Harold Lindqvist', surname='Lindqvist')
        self._seed_person('p-gggggggggg', 'Unrelated Neighbour', surname='Neighbour')
        self._parent('p-aaaaaaaaaa', 'p-bbbbbbbbbb')
        self._parent('p-aaaaaaaaaa', 'p-cccccccccc')
        self._parent('p-bbbbbbbbbb', 'p-dddddddddd')
        self._parent('p-bbbbbbbbbb', 'p-eeeeeeeeee')
        self._spouses('p-dddddddddd', 'p-eeeeeeeeee', '1902-01-01')
        self._spouses('p-eeeeeeeeee', 'p-ffffffffff', '1917-01-01')
        self._spouses('p-bbbbbbbbbb', 'p-cccccccccc', '1950-01-01')
        self._seed_rel('p-gggggggggg', 'associate', 'p-eeeeeeeeee')
        (self.archive_root / 'fha.yaml').write_text(
            'roots: {}\nroot_person: p-aaaaaaaaaa\nsite:\n  home_person: p-aaaaaaaaaa\n',
            encoding='utf-8')

    def _chart(self, pid):
        page = self._read(f'persons/{pid}.html')
        start = page.index('ftree-view-chart')
        return page[start:page.index('</div>\n  </div>', start)]

    def test_an_ancestor_sees_the_line_down_to_the_home_person(self):
        self._line()
        self._run(linked=False)
        page = self._read('persons/p-eeeeeeeeee.html')
        self.assertIn('id="ftree-chart"', page)
        self.assertIn('>In the full family chart</label>', page)
        chart = self._chart('p-eeeeeeeeee')
        order = [chart.index(x) for x in ('Arthur Bradford', 'ftree-me', 'James Bradford',
                                          'Karen Holt', 'Alex Bradford')]
        self.assertEqual(order, sorted(order))
        # Her other husband rides beside her, dashed, with the switch.
        self.assertRegex(chart, r'ftree-step ftree-stepfam[^>]*>Harold Lindqvist'
                                r'<small>also married</small>')
        self.assertIn('the person the family chart starts from', chart)

    def test_a_living_wife_on_the_line_is_one_box_and_no_step_family(self):
        # The common case: Arthur (dead) is Alex's grandfather; Alex's
        # father James (dead) married only Karen, who is living. On
        # Arthur's page the line shows Karen once, as James's partner, and
        # there is no step-family to switch.
        self._seed_person('p-aaaaaaaaaa', 'Alex Bradford', surname='Bradford')
        self._seed_person('p-bbbbbbbbbb', 'James Bradford', surname='Bradford')
        self._seed_person('p-cccccccccc', 'Karen Holt', surname='Holt', sex='F', living='true')
        self._seed_person('p-dddddddddd', 'Arthur Bradford', surname='Bradford')
        self._parent('p-aaaaaaaaaa', 'p-bbbbbbbbbb')
        self._parent('p-aaaaaaaaaa', 'p-cccccccccc')
        self._parent('p-bbbbbbbbbb', 'p-dddddddddd')
        self._spouses('p-bbbbbbbbbb', 'p-cccccccccc', '1950-01-01')
        (self.archive_root / 'fha.yaml').write_text(
            'roots: {}\nroot_person: p-aaaaaaaaaa\nsite:\n  home_person: p-aaaaaaaaaa\n',
            encoding='utf-8')
        self._run(linked=False)
        page = self._read('persons/p-dddddddddd.html')
        chart = self._chart('p-dddddddddd')
        self.assertEqual(chart.count('ftree-private'), 1)
        self.assertNotIn('also married', chart)
        self.assertNotIn('ftree-stepswitch', page)
        self.assertNotIn('Karen Holt', page)

    def test_no_chart_view_for_someone_off_the_line(self):
        self._line()
        self._run(linked=False)
        self.assertNotIn('ftree-chart', self._read('persons/p-ffffffffff.html'))
        self.assertNotIn('ftree-chart', self._read('persons/p-aaaaaaaaaa.html'))

    def test_a_living_home_person_is_a_private_box(self):
        self._line(home_living='true')
        # A recorded child makes Alex a known adult, so he is a Private box.
        self._seed_person('p-hhhhhhhhhh', 'Alex Junior', surname='Bradford')
        self._parent('p-hhhhhhhhhh', 'p-aaaaaaaaaa')
        self._run(linked=False)
        chart = self._chart('p-eeeeeeeeee')
        self.assertNotIn('Alex Bradford', chart)
        self.assertIn('ftree-private', chart)
        self.assertIn('down to the person the family chart starts from', chart)


if __name__ == '__main__':
    unittest.main()
