"""test_site_family_tree.py - the Family section of a person page (#606).

One family tree with three views (Ancestors, Hourglass, Descendants), drawn
as plain boxes with a no-script switch, in place of the old person-page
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

from test_site import _Base  # noqa: E402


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
        # Each marriage in date order, children under the marriage they came from.
        edwin, calvin = hour.index('Edwin Pryor'), hour.index('Calvin Hartley')
        self.assertLess(edwin, calvin)
        self.assertIn('married 1895, first marriage', hour)
        self.assertIn('married 1903, second marriage', hour)
        self.assertLess(edwin, hour.index('Nora Pryor'))
        self.assertLess(hour.index('Nora Pryor'), calvin)
        self.assertLess(calvin, hour.index('Ada Hartley'))
        # Warren is a dashed stepchild, never one of her own children.
        self.assertRegex(hour, r'(?s)Stepchildren.*ftree-step[^>]*>(<[^>]+>)?Warren Hartley')
        # Her granddaughter shows in Descendants only.
        self.assertNotIn('Rose Pryor', hour)
        self.assertIn('Rose Pryor', self._view(tree, 'descendants'))
        self.assertIn('A dashed box is a stepchild.', tree)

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
        louisa = hour[hour.index('Louisa Denton'):hour.index('Harriet Webb')]
        harriet = hour[hour.index('Harriet Webb'):]
        self.assertNotIn('Warren Hartley', louisa)
        self.assertIn('Warren Hartley', harriet)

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
        self.assertIn('married 1960, second marriage', tree)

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
        friends = friends[:friends.index('</ul>')]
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


if __name__ == '__main__':
    unittest.main()
