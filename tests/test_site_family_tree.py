"""test_site_family_tree.py - the Family section of a person page (#606, #612).

One family tree with up to three views (Ancestors, Hourglass, Descendants),
drawn in the browser by the Charts page's own renderer (vendor/fha-charts.js)
from data the page carries: the person's part of the Charts page's data for
Ancestors and Descendants, and the hourglass fha site works out. On a
shared build a living or unknown adult is a "Private" box with nothing else
on it, a living person not known to be an adult is left out, and a
restricted person is left out (SPEC §21). The hourglass's own rules are
checked on the data; the drawings run in node where node is installed.
"""
from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from example_site import children_lists  # noqa: E402
from test_site import ROOT, _Base  # noqa: E402

CHARTS_JS = ROOT / 'tools' / 'templates' / 'vendor' / 'fha-charts.js'
HAS_NODE = shutil.which('node') is not None
_DATA = re.compile(r'<script type="application/json" class="ptree-data">(.*?)</script>', re.S)


def tree_data(page: str) -> dict:
    """The family tree's data on a person page."""
    m = _DATA.search(page)
    assert m, 'no family tree data on the page'
    return json.loads(m.group(1))


def flat_hourglass(model: dict | None) -> str:
    """The hourglass model as one line of text in drawing order, each box
    <b flags>Name years</b> and each marriage or group <u ...>children</u>,
    for order and flag checks."""
    if not model:
        return ''

    def box(b):
        flags = [f for f, on in (('me', b.get('me')), ('step', b.get('step')),
                                 ('stepfam', b.get('stepfam')), (b['kind'], True),
                                 ('sex-' + (b.get('sex') or ''), b.get('sex')),
                                 ('hypothesis', b.get('hypothesis'))) if on]
        years = f" {b['years']}" if b.get('years') else ''
        return f'<b {" ".join(flags)}>{b["name"]}{years}</b>'

    def cell(c):
        if c['type'] == 'box':
            return box(c['box'])
        kids = ''.join(box(k) for k in c['children'])
        sheet = (c.get('sheet') or {}).get('title', '')
        return (f'<u {c["kind"]} label="{c.get("label", "")}" short="{c.get("short", "")}"'
                f' stepfam={c["stepfam"]} caption="{c.get("caption", "")}" sheet="{sheet}">{kids}</u>')

    return ('<parents>' + ''.join(box(b) for b in model['parents']) + '</parents>'
            + ''.join(cell(c) for c in model['line'])
            + '<extra>' + ''.join(cell(c) for c in model['extra']) + '</extra>')


def draw(page: str, view: str, step: bool = True, width: int = 900) -> dict:
    """One view of the page's family tree as fha-charts.js draws it:
    {'svg', 'key'}."""
    script = ('const C = require(process.argv[1]); const cfg = JSON.parse(process.argv[2]);'
              'const r = C.personView(cfg, process.argv[3], +process.argv[5], process.argv[4] === "1");'
              'process.stdout.write(JSON.stringify({svg: r.svg, key: r.key}));')
    m = _DATA.search(page)
    r = subprocess.run(['node', '-e', script, str(CHARTS_JS), m.group(1), view,
                        '1' if step else '0', str(width)],
                       capture_output=True, text=True, encoding='utf-8')
    if r.returncode:
        raise AssertionError(r.stderr)
    return json.loads(r.stdout)


class _TreeBase(_Base):

    def _spouses(self, a, b, date=None, claim_id='c-rrrrrrrrrr'):
        for x, y in ((a, b), (b, a)):
            self.conn.execute(
                'INSERT INTO relationships(person_id, rel, other_id, claim_id, date_start) '
                'VALUES (?,?,?,?,?)', (x, 'spouse', y, claim_id, date))

    def _parent(self, child, parent, claim_id='c-rrrrrrrrrr'):
        self._seed_rel(child, 'parent', parent, claim_id=claim_id)
        self._seed_rel(parent, 'child', child, claim_id=claim_id)

    def _page(self, pid):
        return self._read(f'persons/{pid}.html')

    def _tree(self, pid):
        """The Family section's markup."""
        page = self._page(pid)
        start = page.index('class="section section-family family-tree"')
        return page[start:page.index('</section>', start)]

    def _views(self, pid):
        return re.findall(r'data-ptree-view="(\w+)"', self._tree(pid))

    def _hour(self, pid):
        return flat_hourglass(tree_data(self._page(pid))['hourglass'])


class FamilyTreeTests(_TreeBase):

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
        tree = self._tree('p-1111111111')
        # The switch: three buttons, Hourglass pressed.
        self.assertEqual(self._views('p-1111111111'), ['ancestors', 'hourglass', 'descendants'])
        self.assertIn('data-ptree-view="hourglass" aria-pressed="true"', tree)
        hour = self._hour('p-1111111111')
        # Her father above her, and an empty slot for the mother not recorded.
        parents = hour[:hour.index('</parents>')]
        self.assertIn('Abel Denton', parents)
        self.assertIn('Not recorded', parents)
        # Her marriages left to right in date order with her in the middle:
        # Edwin, their daughter, Louisa, their daughter, Calvin, then
        # Calvin's other marriage on his far side.
        order = [hour.index(x) for x in (
            'Edwin Pryor', 'Nora Pryor', '<b me', 'Ada Hartley', 'Calvin Hartley',
            'Warren Hartley', 'Harriet Webb')]
        self.assertEqual(order, sorted(order))
        self.assertIn('label="married 1895, first marriage" short="m. 1895"', hour)
        self.assertIn('label="married 1903, her second marriage" short="m. 1903"', hour)
        # Warren is a dashed stepchild, never one of her own children.
        self.assertRegex(hour, r'<b step stepfam[^>]*>Warren Hartley')
        self.assertIn('caption="Her stepchild"', hour)
        # Her granddaughter shows in Descendants only.
        self.assertNotIn('Rose Pryor', hour)
        self.assertIn('p-9999999999', tree_data(self._page('p-1111111111'))['people'])

    def test_the_group_sheet_is_a_symbol_on_the_marriage_and_the_charts_link_is_short(self):
        self._louisa()
        self._run(linked=False)
        page = self._page('p-1111111111')
        hour = self._hour('p-1111111111')
        self.assertIn('sheet="Family group sheet: Louisa and Edwin"', hour)
        self.assertIn('sheet="Family group sheet: Louisa and Calvin"', hour)
        tree = self._tree('p-1111111111')
        self.assertIn('<a href="../charts.html#start=p-1111111111">Explore other charts &rarr;</a>',
                      tree)
        # The tree's script loads first once the reader nears the section.
        lazy = re.findall(r'<script type="fha/lazy" data-src="[^"]*/vendor/([^"]+)" data-near="([^"]+)"', page)
        self.assertEqual(lazy[:2], [(name, '.family-tree, .swarm, .person-map') for name in ('fha-frame.js', 'fha-charts.js')])

    def test_old_charts_and_the_old_tree_are_gone_from_the_page(self):
        self._louisa()
        self._run(linked=False)
        page = self._page('p-1111111111')
        for gone in ('fan-chart', 'heritage-chart', 'lifespan', 'fha-tree-explorer',
                     'class="pedigree', 'Who overlapped', 'Where the family came from',
                     'Ancestor fan', 'chart-save', 'How well documented',
                     'ftree-view', 'ftree-node', 'ftree-mode', 'In the full family chart'):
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
        tree = self._tree('p-aaaaaaaaaa')
        for leak in ('Living Wife', 'Living Grown Son', 'Living Little Girl',
                     'Hidden Brother', 'Grand Child', '1970', 'p-bbbbbbbbbb',
                     'p-cccccccccc', 'p-dddddddddd', 'p-eeeeeeeeee'):
            self.assertNotIn(leak, tree)
        hour = self._hour('p-aaaaaaaaaa')
        # Wife and grown son each a Private box; the girl and the
        # by-request son leave no box at all.
        self.assertEqual(hour.count(' private'), 2)
        # A living wife's marriage gives no year.
        self.assertNotIn('married', hour)
        # Nothing is walked below a Private box.
        self.assertNotIn('descendants', self._views('p-aaaaaaaaaa'))

        self._run(linked=True)
        tree = self._tree('p-aaaaaaaaaa')
        for name in ('Living Wife', 'Living Grown Son', 'Living Little Girl', 'Grand Child'):
            self.assertIn(name, tree)

    @unittest.skipUnless(HAS_NODE, 'node is not installed')
    def test_a_private_ancestor_box_keeps_the_tree_shape(self):
        self._seed_person('p-aaaaaaaaaa', 'Dead Child', surname='Bell')
        self._seed_person('p-bbbbbbbbbb', 'Living Father', surname='Bell', living='unknown')
        self._parent('p-aaaaaaaaaa', 'p-bbbbbbbbbb')
        self._run(linked=False)
        page = self._page('p-aaaaaaaaaa')
        self.assertNotIn('Living Father', self._tree('p-aaaaaaaaaa'))
        anc = draw(page, 'ancestors')
        self.assertIn('chart-private', anc['svg'])
        self.assertIn('“Private” is a relative who is living', anc['key'])

    def test_a_person_with_no_family_shows_no_section(self):
        self._seed_person('p-aaaaaaaaaa', 'Lone Person', surname='Lone')
        self._run(linked=False)
        page = self._page('p-aaaaaaaaaa')
        self.assertNotIn('family-tree', page)
        self.assertNotIn('fha-charts.js', page)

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
        hour = self._hour('p-3333333333')
        # Louisa (first) is left of Calvin and Harriet (second) right of
        # him; Warren hangs under the marriage to Harriet, between them.
        louisa = hour[hour.index('Louisa Denton'):hour.index('<b me')]
        harriet = hour[hour.index('<b me'):hour.index('Harriet Webb')]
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
        hour = self._hour('p-aaaaaaaaaa')
        self.assertIn('married 1950, first marriage', hour)
        self.assertIn('married 1960, his second marriage', hour)

    def test_a_marriage_left_out_takes_the_numbers_away(self):
        self._three_wives(third_living=True)
        self._run(linked=False)
        hour = self._hour('p-aaaaaaaaaa')
        self.assertIn('married 1950', hour)
        self.assertNotIn('first marriage', hour)
        self.assertNotIn('Living Cora', self._tree('p-aaaaaaaaaa'))

    def test_an_undated_marriage_takes_the_numbers_away(self):
        self._three_wives(undated=True)
        self._run(linked=False)
        hour = self._hour('p-aaaaaaaaaa')
        self.assertIn('married 1950', hour)
        self.assertNotIn('first marriage', hour)
        self.assertNotIn('second marriage', hour)

    def test_one_view_has_no_switch(self):
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley', surname='Hartley')
        self._seed_person('p-bbbbbbbbbb', 'Margaret Cole', surname='Cole', sex='F')
        self._spouses('p-aaaaaaaaaa', 'p-bbbbbbbbbb', '1871-02-15')
        self._run(linked=False)
        tree = self._tree('p-aaaaaaaaaa')
        self.assertNotIn('data-ptree-view', tree)
        self.assertIn('short="m. 1871"', self._hour('p-aaaaaaaaaa'))
        self.assertNotIn('first marriage', self._hour('p-aaaaaaaaaa'))

    def test_friends_and_family_lists_only_people_outside_the_family(self):
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley', surname='Hartley')
        self._seed_person('p-bbbbbbbbbb', 'Margaret Cole', surname='Cole', sex='F')
        self._seed_person('p-cccccccccc', 'Charley Layng', surname='Layng')
        self._spouses('p-aaaaaaaaaa', 'p-bbbbbbbbbb', '1871')
        self._seed_rel('p-aaaaaaaaaa', 'associate', 'p-cccccccccc')
        self._run(linked=False)
        page = self._page('p-aaaaaaaaaa')
        friends = page[page.index('id="friends"'):]
        friends = friends[:friends.index('</dl>')]
        self.assertIn('Charley Layng', friends)
        self.assertNotIn('Margaret Cole', friends)

    def test_the_ring_is_the_workbench_alone(self):
        (self.archive_root / 'fha.yaml').write_text(
            'site:\n  completeness_rings: true\n', encoding='utf-8')
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley', surname='Hartley')
        result = self._run(linked=False)
        self.assertNotIn('How well documented', self._page('p-aaaaaaaaaa'))
        self.assertTrue(any('completeness_rings' in m for m in result['messages']))
        self._run(linked=True, workbench=True)
        self.assertIn('How well documented', self._page('p-aaaaaaaaaa'))


class TwoMarriagesTests(_TreeBase):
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

    def test_hourglass_runs_left_to_right_with_her_in_the_middle(self):
        self._family()
        self._run(linked=False)
        hour = self._hour(self.IDA)
        # First husband, their children, Ida, her child with Harold, Harold,
        # then his first marriage: its children and a wife not recorded.
        order = [hour.index(x) for x in (
            'Arthur Penrose', 'Paul Penrose', '<b me', 'Joan Lindqvist',
            'Harold Lindqvist', 'Her stepchildren', 'Terry Lindqvist', 'Not recorded')]
        self.assertEqual(order, sorted(order))
        self.assertIn('married 1902, first marriage', hour)
        self.assertIn('married 1917, her second marriage', hour)
        # The stepchildren and the unnamed first wife are dashed, and the
        # Step-family switch hides them; her own children are not.
        for name in ('Terry Lindqvist', 'Carl Lindqvist', 'Susan Lindqvist'):
            self.assertRegex(hour, r'<b step stepfam[^>]*>' + name)
        self.assertRegex(hour, r'<b step stepfam empty>Not recorded')
        for name in ('Paul Penrose', 'Joan Lindqvist'):
            self.assertNotRegex(hour, r'stepfam[^>]*>' + name)
        self.assertIn('<parents></parents>', hour)   # no parents recorded here
        # Grandchildren stay in Descendants.
        self.assertNotIn('Emily Penrose', hour)

    @unittest.skipUnless(HAS_NODE, 'node is not installed')
    def test_the_step_family_switch(self):
        self._family()
        self._run(linked=False)
        tree = self._tree(self.IDA)
        self.assertIn('<button type="button" class="toggle" data-ptree-step aria-pressed="true">'
                      'Step-family</button>', tree)
        page = self._page(self.IDA)
        shown, hidden = draw(page, 'hourglass')['svg'], draw(page, 'hourglass', step=False)['svg']
        for name in ('Terry Lindqvist', 'Not recorded', 'Her stepchildren'):
            self.assertIn(name, shown)
            self.assertNotIn(name, hidden)
        for name in ('Paul Penrose', 'Joan Lindqvist', 'Harold Lindqvist'):
            self.assertIn(name, hidden)
        # Paul's family has no step ties: no switch on his page.
        self.assertNotIn('data-ptree-step', self._tree(self.PAUL))

    @unittest.skipUnless(HAS_NODE, 'node is not installed')
    def test_descendants_draws_each_marriage_and_its_children(self):
        self._family()
        self._run(linked=False)
        svg = draw(self._page(self.IDA), 'descendants')['svg']
        names = [n for n in re.findall(r'aria-label="([^",]+)', svg)
                 if not n.startswith('Family group sheet')]
        # Ida, Arthur beside her, their children (none dated, so by name as
        # on the person page: James; Mary Ann with both husbands; Paul with
        # Helen beside him and Emily under them), then her marriage to
        # Harold and Joan under it. Stepchildren are not her descendants.
        self.assertEqual(names[1:5], ['Ida Castle', 'Arthur Penrose', 'James Penrose', 'Mary Ann Penrose'])
        order = [names.index(n) for n in ('James Penrose', 'Mary Ann Penrose', 'Walter Briggs',
                                          'Frank Odell', 'Paul Penrose', 'Helen Dorsey',
                                          'Emily Penrose', 'Harold Lindqvist', 'Joan Lindqvist')]
        self.assertEqual(order, sorted(order))
        self.assertNotIn('Carl Lindqvist', svg)
        # Five marriage lines (the rails that join a later husband to his wife's
        # row are not marriages of their own).
        self.assertEqual(len(re.findall(r'class="chart-marriage(?! chart-marriage-rail)[ "]', svg)), 5)

    def test_boxes_are_coloured_by_sex_and_a_private_box_is_not(self):
        self._family()
        self._seed_person('p-6000000000', 'Living Granddaughter', surname='Lindqvist', sex='F',
                          living='true')
        self._parent('p-6000000000', self.JOAN)
        # A recorded child makes her a known adult: a Private box.
        self._seed_person('p-6100000000', 'Great Grandson', surname='Lindqvist', living='false')
        self._parent('p-6100000000', 'p-6000000000')
        self._run(linked=False)
        hour = self._hour(self.IDA)
        self.assertRegex(hour, r'<b shown sex-m>Arthur Penrose')
        self.assertRegex(hour, r'<b shown sex-f>Joan Lindqvist')
        # Terry's record says sex unknown: no colour.
        self.assertRegex(hour, r'<b step stepfam shown>Terry Lindqvist')
        data = tree_data(self._page(self.IDA))
        self.assertNotIn('Living Granddaughter', json.dumps(data))
        private = [v for v in data['people'].values() if v.get('pv')]
        self.assertEqual(len(private), 1)
        self.assertEqual(set(private[0]) - {'pv', 'p'}, set())

    def test_a_private_husband_brings_no_step_family(self):
        self._family()
        self.conn.execute("UPDATE persons SET living = 'true' WHERE id = ?", (self.HAROLD,))
        self._run(linked=False)
        tree = self._tree(self.IDA)
        self.assertNotIn('Harold Lindqvist', tree)
        for name in ('Terry Lindqvist', 'Carl Lindqvist', 'Susan Lindqvist', 'Owen Lindqvist'):
            self.assertNotIn(name, tree)
        self.assertNotIn('data-ptree-step', tree)
        # Her own child by him still shows, under a Private husband.
        self.assertIn('Joan Lindqvist', self._hour(self.IDA))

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
        self.assertIn('Private', self._hour(self.IDA))
        self.assertIn('Carl Lindqvist', tree)

    def test_his_page_mirrors_hers(self):
        # From Harold's side, Ida is on his right and her first marriage
        # hangs off her far side as his stepchildren. His own children by a
        # wife the records do not name sit in a row of their own.
        self._family()
        self._run(linked=False)
        hour = self._hour(self.HAROLD)
        order = [hour.index(x) for x in (
            '<b me', 'Joan Lindqvist', 'Ida Castle', 'her first marriage', 'His stepchildren',
            'Paul Penrose', 'Arthur Penrose', '<extra>', 'His other children',
            'Terry Lindqvist')]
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
        hour = self._hour(self.IDA)
        self.assertNotIn('Late Son', hour)
        for name in ('Carl Lindqvist', 'Terry Lindqvist', 'Susan Lindqvist'):
            self.assertIn(name, hour)

    def test_later_marriages_say_whose_they_are(self):
        # Three husbands: each marriage's words name whose it is, and with
        # three the later husbands are stacked, each joined to her alone
        # (#773), never in a row where one stands between her and another.
        self._family()
        self._seed_person('p-1300000000', 'Otto Brandt', surname='Brandt')
        self._spouses(self.IDA, 'p-1300000000', '1955-01-01')
        self._run(linked=False)
        model = tree_data(self._page(self.IDA))['hourglass']
        self.assertIn('married 1902, first marriage', flat_hourglass(model))
        self.assertEqual([(s['spouse']['name'], s['label']) for s in model['stack']],
                         [('Harold Lindqvist', 'married 1917, her second marriage'),
                          ('Otto Brandt', 'married 1955, her third marriage')])
        self.assertNotIn('Otto Brandt', flat_hourglass(model))

    @unittest.skipUnless(HAS_NODE, 'node is not installed')
    def test_the_key_explains_only_boxes_that_show(self):
        self._family()
        self._seed_person('p-0100000000', 'Ida Father', surname='Castle')
        self._parent(self.IDA, 'p-0100000000')
        self._run(linked=False)
        page = self._page(self.IDA)
        anc = draw(page, 'ancestors')['key']
        # Ancestors draws no dashed box and no step-family.
        self.assertNotIn('A dashed box', anc)
        self.assertIn('“Not recorded”', anc)   # her mother
        hour = draw(page, 'hourglass')['key']
        self.assertIn('A dashed box is a stepchild', hour)
        self.assertIn('Blue boxes are men and purple boxes women.', hour)
        # With the step-family hidden, the key no longer explains it.
        self.assertNotIn('A dashed box', draw(page, 'hourglass', step=False)['key'])

    @unittest.skipUnless(HAS_NODE, 'node is not installed')
    def test_a_key_that_names_not_recorded_has_a_box_that_says_it(self):
        # A reader told '"Not recorded" is a parent the records do not
        # name yet' should find those words in the tree, not a blank box.
        self._family()
        self._seed_person('p-0100000000', 'Ida Father', surname='Castle')
        self._parent(self.IDA, 'p-0100000000')
        self._run(linked=False)
        page = self._page(self.IDA)
        for view in ('ancestors', 'hourglass'):
            r = draw(page, view)
            self.assertIn('“Not recorded”', r['key'], view)
            self.assertIn('class="chart-empty-text"', r['svg'], view)
            self.assertIn('>Not recorded</text>', r['svg'], view)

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

    def test_a_child_the_couple_adopted_hangs_under_their_marriage_and_says_so(self):
        # Ida and Harold adopted Joan together: she was drawn as Ida's own
        # child by nobody, with no word that she was adopted.
        self._family()
        self._retie(self.JOAN, self.IDA, ('c-j1aaaaaaaa', 'adoptive', 0))
        self._retie(self.JOAN, self.HAROLD, ('c-j2aaaaaaaa', 'adoptive', 0))
        self._run(linked=False)
        page = self._page(self.IDA)
        hour = self._hour(self.IDA)
        harold = hour[hour.index('married 1917'):hour.index('Harold Lindqvist')]
        self.assertIn('Joan Lindqvist', harold)
        joan = next(b for c in tree_data(page)['hourglass']['line'] if c['type'] == 'union'
                    for b in c['children'] if b['name'] == 'Joan Lindqvist')
        self.assertEqual(joan['tie'], 'adopted')

    def _children_fact(self, pid):
        page = self._page(pid)
        row = page[page.index('>Children<'):]
        return ' '.join(re.sub(r'<[^>]+>', '', row[:row.index('</dd>')]).split())

    def test_key_facts_groups_an_adopted_child_as_the_tree_does(self):
        # Ann Vale bore Joan; Ida and Harold adopted her. Ida's Key facts
        # read "with Ann Vale: Joan", as if the two women had a child.
        self._family()
        self._seed_person('p-6200000000', 'Ann Vale', surname='Vale', sex='F')
        self._parent(self.JOAN, 'p-6200000000')
        self._retie(self.JOAN, self.IDA, ('c-j1aaaaaaaa', 'adoptive', 0))
        self._retie(self.JOAN, self.HAROLD, ('c-j2aaaaaaaa', 'adoptive', 0))
        self._run(linked=False)
        self.assertNotIn('Ann Vale', self._children_fact(self.IDA))
        self.assertJoanIsWithHarold()

    def test_key_facts_puts_a_husbands_child_she_adopted_with_him(self):
        self._family()
        self._retie(self.JOAN, self.IDA, ('c-j1aaaaaaaa', 'adoptive', 0))
        self._run(linked=False)
        self.assertJoanIsWithHarold()

    def assertJoanIsWithHarold(self):  # noqa: N802 - reads as an assertion
        self.assertIn('with Harold Lindqvist', self._children_fact(self.IDA))
        lists = dict(children_lists(self._page(self.IDA)))
        ((who, kids),) = lists['Adoptive mother of']
        self.assertTrue(who.startswith('with Harold Lindqvist'), who)
        self.assertTrue(kids[0].startswith('Joan'), kids)

    def test_one_stepchild_is_a_child_not_children(self):
        # Ida's first husband Arthur had one son before her: three marriages
        # put the caption that names the parent under the line.
        self._family()
        self._seed_person('p-6000000000', 'Neil Ford', surname='Ford')
        self._spouses(self.IDA, 'p-6000000000', '1925-01-01')
        self._seed_person('p-6100000000', 'Abe Ford', surname='Ford')
        self._parent('p-6100000000', 'p-6000000000')
        self._run(linked=False)
        hour = self._hour(self.IDA)
        self.assertIn('caption="Her stepchild, child of Neil"', hour)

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
        self.assertIn('Late Son', self._hour(self.IDA))
        # The private preview reads every record, and the rule applies.
        self._run(linked=True)
        self.assertNotIn('Late Son', self._hour(self.IDA))

    def test_a_sealed_death_never_ends_a_marriage_for_the_step_rule(self):
        self._ida_widowed_harold()
        self._sealed(self.IDA, 'death', '1962')
        self._dated('p-3300000000', 'birth', '1965')
        self._run(linked=False)
        self.assertIn('Late Son', self._hour(self.IDA))

    def test_a_sealed_birth_never_makes_a_stepmother_sentence(self):
        # Carl's only birth record is sealed, so the shared page cannot
        # show he was alive during her marriage to his father.
        self._family()
        self._sealed(self.CARL, 'birth', '1898')
        self._run(linked=False)
        self.assertNotIn('Stepmother of', self._page(self.IDA))
        self._run(linked=True)
        self.assertIn('Stepmother of', self._page(self.IDA))

    def test_a_sealed_birth_tie_never_makes_an_adopted_child_a_stepchild(self):
        # Harold adopted Terry by a public record; a sealed record calls him
        # Harold's son by birth. The shared tree reads only the adoption, so
        # Terry is not Ida's stepchild there.
        self._family()
        self._retie(self.TERRY, self.HAROLD, ('c-t1aaaaaaaa', 'adoptive', 0),
                    ('c-t2aaaaaaaa', 'biological', 1))
        self._run(linked=False)
        self.assertNotIn('Terry Lindqvist', self._hour(self.IDA))
        self._run(linked=True)
        self.assertIn('Terry Lindqvist', self._hour(self.IDA))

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
        self.assertRegex(self._hour(self.IDA), r'<b step stepfam[^>]*>Kay Lindqvist')

    def test_a_sealed_birth_tie_never_puts_a_child_under_a_marriage(self):
        # Joan is Ida's daughter. Harold is her stepfather by a public
        # record and her father by a sealed one. On the shared site she is
        # not drawn as Harold's child, nor written as Ida's child "with" him.
        self._family()
        self._retie(self.JOAN, self.HAROLD, ('c-j1aaaaaaaa', 'step', 0),
                    ('c-j2aaaaaaaa', 'biological', 1))
        self._run(linked=False)
        page = self._page(self.IDA)
        hour = self._hour(self.IDA)
        harold = hour[hour.index('married 1917'):hour.index('Harold Lindqvist')]
        self.assertNotIn('Joan Lindqvist', harold)
        self.assertIn('caption="Her other children"', hour)
        self.assertNotRegex(page, r'Joan Lindqvist</a> with <a[^>]*>Harold Lindqvist')

    @unittest.skipUnless(HAS_NODE, 'node is not installed')
    def test_a_grandchild_hangs_under_the_marriage_by_birth_not_a_stepfather(self):
        # Susan's later husband Abe (an id that sorts before Glenn's) is
        # recorded as Cody's stepfather. On Harold's Descendants, Cody still
        # hangs under Susan's marriage to Glenn, never Abe's.
        self._family()
        self._seed_person('p-4050000000', 'Abe Ames', surname='Ames')
        self._spouses(self.SUSAN, 'p-4050000000', '1950-01-01')
        self._retie(self.CODY, 'p-4050000000', ('c-a1aaaaaaaa', 'step', 0))
        self._run(linked=False)
        svg = draw(self._page(self.HAROLD), 'descendants')['svg']
        names = re.findall(r'aria-label="([^",]+)', svg)
        at = names.index('Susan Lindqvist')
        self.assertEqual(names[at:at + 3], ['Susan Lindqvist', 'Glenn Avery', 'Cody Avery'])

    def _arthurs_first_family(self):
        # Arthur had a first wife, Rose, and a son with her before Ida.
        self._seed_person('p-1400000000', 'Rose Hale', surname='Hale', sex='F')
        self._seed_person('p-2400000000', 'Early Penrose', surname='Penrose')
        self._spouses(self.ARTHUR, 'p-1400000000', '1898-01-01')
        self._parent('p-2400000000', self.ARTHUR)
        self._parent('p-2400000000', 'p-1400000000')

    def test_the_first_husbands_other_marriage_sits_between_its_two_partners(self):
        # On the left the line reads [Rose][their marriage, Early under it]
        # [Arthur][his marriage with Ida][Ida]: the other marriage sits
        # between its own two partners, never outside them.
        self._family()
        self._arthurs_first_family()
        self._run(linked=False)
        line = tree_data(self._page(self.IDA))['hourglass']['line']
        self.assertEqual([c['type'] for c in line[:5]], ['box', 'union', 'box', 'union', 'box'])
        hour = self._hour(self.IDA)
        order = [hour.index(x) for x in ('Rose Hale', 'Early Penrose', 'Arthur Penrose',
                                         'Paul Penrose', '<b me')]
        self.assertEqual(order, sorted(order))

    @unittest.skipUnless(HAS_NODE, 'node is not installed')
    def test_the_parents_stay_over_her_when_the_step_family_is_hidden(self):
        self._family()
        self._arthurs_first_family()
        self._seed_person('p-0100000000', 'Ida Father', surname='Castle')
        self._parent(self.IDA, 'p-0100000000')
        self._run(linked=False)
        page = self._page(self.IDA)
        for step in (True, False):
            svg = draw(page, 'hourglass', step=step)['svg']
            me = re.search(r'aria-current="page"><rect x="([\d.-]+)" y="[\d.-]+" width="(\d+)"', svg)
            centre = float(me.group(1)) + float(me.group(2)) / 2
            stem = re.findall(r'<path class="chart-line" d="M([\d.-]+) [\d.-]+V', svg)[0]
            self.assertAlmostEqual(float(stem), centre, places=1)

    @unittest.skipUnless(HAS_NODE, 'node is not installed')
    def test_descendants_is_offered_only_when_it_shows_more(self):
        # Mae married Harold and had no children: her Descendants would
        # show nothing more than her hourglass, so it is not offered. On
        # Harold's page his son Carl's wife and son are.
        self._family()
        self._seed_person('p-1500000000', 'Mae Orr', surname='Orr', sex='F')
        self._spouses('p-1500000000', self.HAROLD, '1955-01-01')
        self._run(linked=False)
        self.assertNotIn('descendants', self._views('p-1500000000'))
        self.assertIn('descendants', self._views(self.HAROLD))
        svg = draw(self._page(self.HAROLD), 'descendants')['svg']
        self.assertIn('Owen Lindqvist', svg)
        self.assertIn('Gail Hensley', svg)

    @unittest.skipUnless(HAS_NODE, 'node is not installed')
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
        drawn = draw(self._page(self.IDA), 'descendants')
        self.assertRegex(drawn['svg'], r'class="chart-node chart-spouse chart-guess[^"]*"[^>]*aria-label="Guess Wife')
        self.assertNotRegex(drawn['svg'], r'chart-guess[^"]*"[^>]*aria-label="Helen Dorsey')
        self.assertIn('unsourced guess', drawn['key'])

    def test_one_marriage_with_both_parents(self):
        # The common case: a man with both parents and one wife.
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
        hour = self._hour('p-aaaaaaaaaa')
        order = [hour.index(x) for x in ('Caleb Hartley', 'Chastina Reed', '<b me',
                                         'married 1871', 'Calvin Hartley', 'Margaret Cole')]
        self.assertEqual(order, sorted(order))


def draw_main(page: str, main: str | None, width: int = 900) -> str:
    """The hourglass drawn with the marriage `main` (its number in marriage
    order, as a "Show" link names it) swapped beside the person."""
    script = ('const C = require(process.argv[1]); const cfg = JSON.parse(process.argv[2]);'
              'const r = C.personView(cfg, "hourglass", +process.argv[4], true, false, process.argv[3] || null);'
              'process.stdout.write(r.svg);')
    m = _DATA.search(page)
    r = subprocess.run(['node', '-e', script, str(CHARTS_JS), m.group(1), main or '', str(width)],
                       capture_output=True, text=True, encoding='utf-8')
    if r.returncode:
        raise AssertionError(r.stderr)
    return r.stdout


def _no_line_through_a_box(test, svg, why=''):
    boxes = [tuple(map(float, b)) for b in re.findall(
        r'<rect x="([\d.-]+)" y="([\d.-]+)" width="(\d+)" height="(\d+)"', svg)]
    for x, y1, y2 in re.findall(r'class="chart-[a-z-]+[^"]*" d="M([\d.-]+) ([\d.-]+)V([\d.-]+)"', svg):
        x, y1, y2 = float(x), float(y1), float(y2)
        for bx, by, bw, bh in boxes:
            test.assertFalse(bx < x < bx + bw and min(y1, y2) < by + 1 and max(y1, y2) > by + bh - 1,
                             (why, x, y1, y2, bx, by))
    for x1, y, x2 in re.findall(r'class="chart-[a-z-]+[^"]*" d="M([\d.-]+) ([\d.-]+)H([\d.-]+)"', svg):
        x1, y, x2 = float(x1), float(y), float(x2)
        for bx, by, bw, bh in boxes:
            test.assertFalse(by < y < by + bh and min(x1, x2) < bx + 1 and max(x1, x2) > bx + bw - 1,
                             (why, x1, y, x2, bx, by))


class SeveralMarriagesTests(_TreeBase):
    """#773 (3b): a man married three times read as if one wife had married
    another, and it was unclear whose children were whose. Every wife now
    joins him and nobody else: one marriage sits beside him with its
    children under it, the others stack on his other side, numbered in
    marriage order with their years, and a wife with children of her own
    carries a link that swaps her marriage beside him."""

    MAN, ANN, BETH, CORA, DORA = ('p-a000000000', 'p-a100000000', 'p-a200000000',
                                  'p-a300000000', 'p-a400000000')
    DAN, EVE, FINN, GUS = 'p-b000000000', 'p-b100000000', 'p-b200000000', 'p-b300000000'

    def _wives(self, *, wives=3, kids_by_cora=False, beth_undated=False, dora_living=False):
        self._seed_person(self.MAN, 'Arthur Bell', surname='Bell')
        for pid, name, surname, date in ((self.ANN, 'Ann Cole', 'Cole', '1950-01-01'),
                                         (self.BETH, 'Beth Dunn', 'Dunn',
                                          None if beth_undated else '1960-01-01'),
                                         (self.CORA, 'Cora Reed', 'Reed', '1970-01-01'))[:wives]:
            self._seed_person(pid, name, surname=surname, sex='F')
            self._spouses(self.MAN, pid, date)
        for kid, name, mother in ((self.DAN, 'Dan Bell', self.ANN), (self.EVE, 'Eve Bell', self.ANN),
                                  *(((self.FINN, 'Finn Bell', self.CORA),) if kids_by_cora else ())):
            self._seed_person(kid, name, surname='Bell')
            self._parent(kid, self.MAN)
            self._parent(kid, mother)
        if dora_living:
            # A living wife known to be grown (born 1945) is a Private box;
            # their living little boy is left out altogether.
            self._seed_person(self.DORA, 'Living Dora', surname='Wells', sex='F', living='true')
            self._seed_person(self.GUS, 'Living Gus', surname='Bell', living='true')
            self._spouses(self.MAN, self.DORA, '1980-01-01')
            self._parent(self.GUS, self.MAN)
            self._parent(self.GUS, self.DORA)
            for pid, date in ((self.DORA, '1945'), (self.GUS, '2019')):
                self._seed_source('s-' + pid[2:], 'Birth', source_type='vital-record')
                self._seed_claim('c-' + pid[2:], 's-' + pid[2:], 'birth', 'Born', date_edtf=date,
                                 persons=(pid,), roles={pid: 'child'})

    def _model(self, pid=None):
        return tree_data(self._page(pid or self.MAN))['hourglass']

    @staticmethod
    def _names(cells):
        return [c['box']['name'] if c['type'] == 'box' else
                'union:' + ','.join(k['name'] for k in c['children']) for c in cells]

    @staticmethod
    def _stack(model):
        return [(s['order'], s['spouse']['name'], s['short'], s['show']) for s in model.get('stack', [])]

    def test_one_wife_draws_as_before(self):
        self._wives(wives=1)
        self._run(linked=False)
        model = self._model()
        self.assertEqual(set(model), {'name', 'parents', 'line', 'extra'})
        self.assertEqual(self._names(model['line']), ['Arthur Bell', 'union:Dan Bell,Eve Bell', 'Ann Cole'])
        union = model['line'][1]
        self.assertEqual(set(union), {'type', 'kind', 'label', 'short', 'children', 'stepfam', 'sheet'})
        self.assertEqual(union['short'], 'm. 1950')

    def test_two_wives_keep_one_on_each_side(self):
        self._wives(wives=2)
        self._run(linked=False)
        model = self._model()
        self.assertNotIn('stack', model)
        self.assertEqual(self._names(model['line']),
                         ['Ann Cole', 'union:Dan Bell,Eve Bell', 'Arthur Bell', 'union:', 'Beth Dunn'])

    def test_three_wives_children_by_one(self):
        self._wives()
        self._run(linked=False)
        model = self._model()
        # Beside him only the marriage with children, its children under it.
        self.assertEqual(self._names(model['line']), ['Arthur Bell', 'union:Dan Bell,Eve Bell', 'Ann Cole'])
        main = model['line'][1]
        self.assertEqual((main['order'], main['numbered'], main['short']), (1, True, 'm. 1950'))
        # The other two stacked on his other side, in marriage order, each
        # joined to him alone; with no children of their own, no link.
        self.assertEqual(self._stack(model), [(2, 'Beth Dunn', 'm. 1960', None),
                                              (3, 'Cora Reed', 'm. 1970', None)])
        self.assertTrue(all(s['numbered'] for s in model['stack']))
        self.assertNotIn('swap', model)

    def test_three_wives_children_by_two_can_swap(self):
        self._wives(kids_by_cora=True)
        self._run(linked=False)
        model = self._model()
        # The earliest marriage with children sits beside him.
        self.assertEqual(self._names(model['line']), ['Arthur Bell', 'union:Dan Bell,Eve Bell', 'Ann Cole'])
        # Cora has a child with him: her "Show" link names her marriage, 3.
        self.assertEqual(self._stack(model), [(2, 'Beth Dunn', 'm. 1960', None),
                                              (3, 'Cora Reed', 'm. 1970', '3')])
        self.assertEqual([k['name'] for k in model['stack'][1]['children']], ['Finn Bell'])
        # Each way the hourglass can be shown is in the page.
        self.assertEqual(set(model['swap']), {'1', '3'})
        cora = model['swap']['3']
        self.assertEqual(self._names(cora['line']), ['Arthur Bell', 'union:Finn Bell', 'Cora Reed'])
        self.assertEqual(self._stack(cora), [(1, 'Ann Cole', 'm. 1950', '1'), (2, 'Beth Dunn', 'm. 1960', None)])
        self.assertEqual(model['swap']['1'], {'line': model['line'], 'extra': model['extra'],
                                              'stack': model['stack']})
        # Without script every marriage and its own children are listed.
        tree = self._tree(self.MAN)
        plain = re.sub(r'<[^>]+>', '', tree[tree.index('class="ptree-plain"'):tree.index('</ul>')])
        for line in ('Married 1950, first marriage: Ann Cole.', 'Children: Dan Bell and Eve Bell.',
                     'Married 1960, his second marriage: Beth Dunn.',
                     'Married 1970, his third marriage: Cora Reed.', 'Child: Finn Bell.'):
            self.assertIn(line, plain)

    def test_an_undated_marriage_is_stacked_last_with_no_numbers(self):
        self._wives(beth_undated=True)
        self._run(linked=False)
        model = self._model()
        self.assertEqual(self._names(model['line']), ['Arthur Bell', 'union:Dan Bell,Eve Bell', 'Ann Cole'])
        self.assertFalse(model['line'][1]['numbered'])
        self.assertEqual(self._stack(model), [(2, 'Cora Reed', 'm. 1970', None), (3, 'Beth Dunn', '', None)])
        self.assertFalse(any(s['numbered'] for s in model['stack']))

    def test_a_withheld_wife_and_child_stay_withheld(self):
        self._wives(dora_living=True)
        self._run(linked=False)
        tree = self._tree(self.MAN)
        for leak in ('Living Dora', 'Living Gus', '1980', '1945', '2019', self.DORA, self.GUS):
            self.assertNotIn(leak, tree)
        model = self._model()
        # Her box says "Private" and nothing else; her marriage has no year,
        # and with one marriage not shown in full none is numbered.
        self.assertEqual(self._stack(model)[-1], (4, 'Private', '', None))
        self.assertEqual(model['stack'][-1]['spouse']['kind'], 'private')
        self.assertEqual(model['stack'][-1]['children'], [])
        self.assertFalse(any(s['numbered'] for s in model['stack']))
        self.assertNotIn('swap', model)
        self._run(linked=True)
        tree = self._tree(self.MAN)
        for name in ('Living Dora', 'Living Gus'):
            self.assertIn(name, tree)

    def test_a_marriage_year_reads_the_same_in_both_charts(self):
        # "m. 1908" here, "m. abt. 1909" in Descendants and "1909~" in Key
        # facts: the hourglass read the earliest bound the index sorts by.
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley', surname='Hartley')
        self._seed_person('p-bbbbbbbbbb', 'Margaret Cole', surname='Cole', sex='F')
        self._seed_person('p-cccccccccc', 'Second Wife', surname='Webb', sex='F')
        self._seed_source('s-1111111111', 'Register', source_type='vital-record')
        for cid, wife, date, low in (('c-1111111111', 'p-bbbbbbbbbb', '1909~', '1908-01-01'),
                                     ('c-2222222222', 'p-cccccccccc', '[..1920]', '0001-01-01')):
            self._seed_claim(cid, 's-1111111111', 'marriage', 'Married', date_edtf=date,
                             persons=('p-aaaaaaaaaa', wife),
                             roles={'p-aaaaaaaaaa': 'spouse', wife: 'spouse'})
            self._spouses('p-aaaaaaaaaa', wife, low, claim_id=cid)
        self._run(linked=False)
        hour = self._hour('p-aaaaaaaaaa')
        self.assertIn('short="m. about 1909"', hour)
        self.assertIn('short="m. before 1920"', hour)
        self.assertNotIn('1908', hour)
        self.assertNotIn('0001', hour)
        data = tree_data(self._page('p-aaaaaaaaaa'))
        self.assertEqual(data['people']['p-aaaaaaaaaa']['sp'],
                         [['p-bbbbbbbbbb', 'about 1909'], ['p-cccccccccc', 'before 1920']])
        # Key facts says the date in the same words.
        facts = self._page('p-aaaaaaaaaa')
        self.assertIn('about 1909', facts)
        if HAS_NODE:
            svg = draw(self._page('p-aaaaaaaaaa'), 'descendants')['svg']
            self.assertIn('>m. about 1909<', svg)
            self.assertIn('>m. before 1920<', svg)

    def test_an_open_before_date_never_beats_the_exact_wedding(self):
        # #863: "by 1914 they were married" and a wedding on 30 July 1913.
        # The index stores the open date's start as year 1, so it sorted
        # first and the Family section said "Married before 1914".
        self._seed_person('p-aaaaaaaaaa', 'John Hartley', surname='Hartley')
        self._seed_person('p-bbbbbbbbbb', 'Mary Cole', surname='Cole', sex='F')
        self._seed_source('s-1111111111', 'Register', source_type='vital-record')
        for cid, date, low in (('c-1111111111', '1913-07-30', '1913-07-30'),
                               ('c-0000000000', '[..1914]', '0001-01-01')):
            self._seed_claim(cid, 's-1111111111', 'marriage', 'Married', date_edtf=date,
                             persons=('p-aaaaaaaaaa', 'p-bbbbbbbbbb'),
                             roles={'p-aaaaaaaaaa': 'spouse', 'p-bbbbbbbbbb': 'spouse'})
            self._spouses('p-aaaaaaaaaa', 'p-bbbbbbbbbb', low, claim_id=cid)
        self._run(linked=False)
        hour = self._hour('p-aaaaaaaaaa')
        self.assertIn('short="m. 1913"', hour)
        self.assertNotIn('before 1914', hour)
        data = tree_data(self._page('p-aaaaaaaaaa'))
        self.assertEqual(data['people']['p-aaaaaaaaaa']['sp'], [['p-bbbbbbbbbb', '1913']])
        self.assertIn('Married 1913', self._tree('p-aaaaaaaaaa'))
        self.assertNotIn('before 1914', self._tree('p-aaaaaaaaaa'))

    def _couple_with(self, *records):
        """John Hartley and Mary Cole with one marriage claim per
        (edtf, date_start, date_min, date_max)."""
        self._seed_person('p-aaaaaaaaaa', 'John Hartley', surname='Hartley')
        self._seed_person('p-bbbbbbbbbb', 'Mary Cole', surname='Cole', sex='F')
        self._seed_source('s-1111111111', 'Register', source_type='vital-record')
        for n, (edtf, start, lo, hi) in enumerate(records):
            cid = f'c-{n + 1:010d}'
            self._seed_claim(cid, 's-1111111111', 'marriage', 'Married', date_edtf=edtf,
                             date_min=lo, persons=('p-aaaaaaaaaa', 'p-bbbbbbbbbb'),
                             roles={'p-aaaaaaaaaa': 'spouse', 'p-bbbbbbbbbb': 'spouse'})
            self.conn.execute('UPDATE claims SET date_max = ? WHERE id = ?', (hi, cid))
            self._spouses('p-aaaaaaaaaa', 'p-bbbbbbbbbb', start, claim_id=cid)

    def test_an_open_after_date_never_beats_the_exact_wedding(self):
        self._couple_with(('1913-07-30', '1913-07-30', '1913-07-30', '1913-07-30'),
                          ('[1900..]', '1900-01-01', '1900-01-01', '9999-12-31'))
        self._run(linked=False)
        self.assertIn('short="m. 1913"', self._hour('p-aaaaaaaaaa'))
        data = tree_data(self._page('p-aaaaaaaaaa'))
        self.assertEqual(data['people']['p-aaaaaaaaaa']['sp'], [['p-bbbbbbbbbb', '1913']])
        tree = self._tree('p-aaaaaaaaaa')
        self.assertIn('Married 1913', tree)
        self.assertNotIn('after 1900', tree)

    def test_a_date_the_index_cannot_parse_still_dates_the_marriage(self):
        # "Spring 1913" is stored from year 1 to year 9999 like an open date,
        # but it is written text, not "../..": the Family section and the
        # charts both say 1913.
        self._couple_with(('Spring 1913', '0001-01-01', '0001-01-01', '9999-12-31'))
        self._run(linked=False)
        tree = self._tree('p-aaaaaaaaaa')
        data = tree_data(self._page('p-aaaaaaaaaa'))
        sp = data['people']['p-aaaaaaaaaa']['sp'][0][1]
        self.assertTrue(sp)
        self.assertIn(f'Married {sp}', tree)

    def test_a_marriage_open_at_both_ends_counts_as_undated(self):
        # "First marriage: Mary Cole." with no year, before "Married 1915,
        # his second marriage": a date that says nothing is no date.
        self._couple_with(('../..', '0001-01-01', '0001-01-01', '9999-12-31'))
        self._seed_person('p-cccccccccc', 'Second Wife', surname='Webb', sex='F')
        self._seed_claim('c-2222222222', 's-1111111111', 'marriage', 'Married', date_edtf='1915',
                         persons=('p-aaaaaaaaaa', 'p-cccccccccc'),
                         roles={'p-aaaaaaaaaa': 'spouse', 'p-cccccccccc': 'spouse'})
        self._spouses('p-aaaaaaaaaa', 'p-cccccccccc', '1915-01-01', claim_id='c-2222222222')
        self._run(linked=False)
        tree = self._tree('p-aaaaaaaaaa')
        plain = re.sub(r'<[^>]+>', '', tree[tree.index('class="ptree-plain"'):tree.index('</ul>')])
        self.assertIn('Married 1915', plain)
        self.assertNotIn('first marriage', plain.lower())
        self.assertNotIn('0001', self._hour('p-aaaaaaaaaa'))

    def test_two_marriages_read_first_to_second_left_to_right(self):
        # The owner (#773): with two marriages the first husband or wife is
        # on the person's left and the second on the right. "Before 1920"
        # sorts first in the index (its earliest bound is year 1), but it is
        # read as the later marriage, after "about 1909".
        self.test_a_marriage_year_reads_the_same_in_both_charts()
        model = tree_data(self._page('p-aaaaaaaaaa'))['hourglass']
        self.assertEqual(self._names(model['line']),
                         ['Margaret Cole', 'union:', 'Thomas Hartley', 'union:', 'Second Wife'])
        self.assertEqual([c['label'] for c in model['line'] if c['type'] == 'union'],
                         ['married about 1909, first marriage', 'married before 1920, his second marriage'])
        tree = self._tree('p-aaaaaaaaaa')
        plain = re.sub(r'<[^>]+>', '', tree[tree.index('class="ptree-plain"'):tree.index('</ul>')])
        self.assertLess(plain.index('Margaret Cole'), plain.index('Second Wife'))

    def test_an_undated_second_marriage_stays_on_the_right(self):
        self._wives(wives=2, beth_undated=True)
        self._run(linked=False)
        self.assertEqual(self._names(self._model()['line']),
                         ['Ann Cole', 'union:Dan Bell,Eve Bell', 'Arthur Bell', 'union:', 'Beth Dunn'])

    def _later_undated_wife_with_a_son(self, *, his_own: bool):
        # Married Ann in 1930; Beth later, on no dated record. Beth's son
        # Finn was born in 1925: Arthur's own son, or, by a record calling
        # the tie step, only his stepson.
        self._seed_person(self.MAN, 'Arthur Bell', surname='Bell')
        self._seed_person(self.ANN, 'Ann Cole', surname='Cole', sex='F')
        self._seed_person(self.BETH, 'Beth Dunn', surname='Dunn', sex='F')
        self._seed_person(self.FINN, 'Finn Dunn', surname='Dunn')
        self._spouses(self.MAN, self.ANN, '1930-01-01')
        self._spouses(self.MAN, self.BETH, None)
        self._parent(self.FINN, self.BETH)
        self._seed_source('s-1111111111', 'Register', source_type='vital-record')
        self._seed_claim('c-1111111111', 's-1111111111', 'birth', 'Born', date_edtf='1925',
                         persons=(self.FINN,), roles={self.FINN: 'child'})
        if his_own:
            self._parent(self.FINN, self.MAN)
        else:
            self._seed_claim('c-2222222222', 's-1111111111', 'relationship', 'His stepson',
                             subtype='step', persons=(self.FINN, self.MAN),
                             roles={self.FINN: 'child', self.MAN: 'parent'})
            self._parent(self.FINN, self.MAN, claim_id='c-2222222222')
        self._run(linked=False)
        model = self._model()
        sp = [t[0] for t in tree_data(self._page(self.MAN))['people'][self.MAN]['sp']]
        return self._names(model['line']), sp

    def test_a_stepchilds_birth_does_not_date_a_marriage(self):
        # Codex on #797: Finn's 1925 birth put the later marriage first.
        line, sp = self._later_undated_wife_with_a_son(his_own=False)
        # Ann on his left, Beth (with her son's other family) on his right.
        self.assertLess(line.index('Ann Cole'), line.index('Arthur Bell'))
        self.assertLess(line.index('Arthur Bell'), line.index('Beth Dunn'))
        self.assertEqual(sp, [self.ANN, self.BETH])

    def test_the_couples_own_child_dates_an_undated_marriage(self):
        line, sp = self._later_undated_wife_with_a_son(his_own=True)
        self.assertLess(line.index('Beth Dunn'), line.index('Arthur Bell'))
        self.assertLess(line.index('Arthur Bell'), line.index('Ann Cole'))
        self.assertEqual(sp, [self.BETH, self.ANN])

    def test_an_unconfirmed_marriage_year_fits_its_line(self):
        # "m. about 1909 (unconfirmed)" ran into both boxes on Descendants.
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley', surname='Hartley')
        self._seed_person('p-bbbbbbbbbb', 'Margaret Cole', surname='Cole', sex='F')
        self._seed_source('s-1111111111', 'Register', source_type='vital-record')
        self._seed_claim('c-1111111111', 's-1111111111', 'marriage', 'Married', date_edtf='1909%',
                         persons=('p-aaaaaaaaaa', 'p-bbbbbbbbbb'),
                         roles={'p-aaaaaaaaaa': 'spouse', 'p-bbbbbbbbbb': 'spouse'})
        self._spouses('p-aaaaaaaaaa', 'p-bbbbbbbbbb', '1908-01-01', claim_id='c-1111111111')
        self._run(linked=False)
        self.assertIn('short="m. about 1909"', self._hour('p-aaaaaaaaaa'))
        data = tree_data(self._page('p-aaaaaaaaaa'))
        self.assertEqual(data['people']['p-aaaaaaaaaa']['sp'], [['p-bbbbbbbbbb', 'about 1909']])

    @unittest.skipUnless(HAS_NODE, 'node is not installed')
    def test_the_drawing_joins_every_wife_to_him_and_swaps_on_show(self):
        self._wives(kids_by_cora=True)
        self._run(linked=False)
        page = self._page(self.MAN)
        for width in (350, 900, 1200):
            svg = draw_main(page, None, width)
            at = {name: float(x) for name, x in re.findall(
                r'aria-label="([A-Z][a-z]+ [A-Z][a-z]+)[^"]*"[^>]*><rect x="([\d.-]+)"', svg)}
            me = float(re.search(r'aria-current="page"><rect x="([\d.-]+)"', svg).group(1))
            # Ann beside him on one side, Beth and Cora stacked on the other.
            self.assertGreater(at['Ann Cole'], me, width)
            self.assertLess(at['Beth Dunn'], me, width)
            self.assertLess(at['Cora Reed'], me, width)
            self.assertIn('>1. m. 1950<', svg)
            self.assertIn('>2. m. 1960<', svg)
            self.assertIn('>3. m. 1970<', svg)
            self.assertIn('Dan Bell', svg)
            self.assertNotIn('Finn Bell', svg)
            self.assertRegex(svg, r'<a class="chart-swap" href="#" role="button" data-hg-main="3" '
                                  r'aria-label="Show 1 child, with Cora Reed">')
            _no_line_through_a_box(self, svg, width)
            swapped = draw_main(page, '3', width)
            at = {name: float(x) for name, x in re.findall(
                r'aria-label="([A-Z][a-z]+ [A-Z][a-z]+)[^"]*"[^>]*><rect x="([\d.-]+)"', swapped)}
            self.assertGreater(at['Cora Reed'], me, width)
            self.assertLess(at['Ann Cole'], me, width)
            self.assertIn('Finn Bell', swapped)
            self.assertNotIn('Dan Bell', swapped)
            self.assertIn('data-hg-main="1"', swapped)
            _no_line_through_a_box(self, swapped, width)
        # Swapping is the page's own: a click on the link draws it again.
        js = CHARTS_JS.read_text(encoding='utf-8')
        tree = js[js.index('function personTree'):]
        self.assertIn("closest('[data-hg-main]')", tree)
        # A button is pressed with Space as well as Enter, and the keyboard
        # lands on the link that swaps back.
        self.assertIn("body.addEventListener('keydown'", tree)
        self.assertIn("e.key !== ' '", tree)
        self.assertIn("'[data-hg-main=\"' + was.order + '\"]'", tree)

    @unittest.skipUnless(HAS_NODE, 'node is not installed')
    def test_the_room_is_kept_for_a_stacked_hourglass(self):
        self._wives(kids_by_cora=True)
        self._run(linked=False)
        WhileTheTreeLoadsTests._room(self, [self.MAN])

    @unittest.skipUnless(HAS_NODE, 'node is not installed')
    def test_paper_shows_every_marriages_children(self):
        # Paper cannot press "Show": a stack hiding children prints with
        # each marriage on its own row, all their children under them.
        self._wives(kids_by_cora=True)
        self._run(linked=False)
        got = WhileTheTreeLoadsTests._paper(self, self.MAN)
        self.assertIn('chart-stacked', got['svg'])
        for name in ('Ann Cole', 'Beth Dunn', 'Cora Reed', 'Dan Bell', 'Eve Bell', 'Finn Bell'):
            self.assertIn(f'aria-label="{name}', got['svg'])
        self.assertNotIn('chart-swap', got['svg'])


class UnmarriedPartnerTests(_TreeBase):
    """A partner no record says the person married, when the two have
    children together on record, was on the Descendants view, the family
    list and the family group sheet and missing from the hourglass: the
    children hung from the person with no word of their other parent. The
    partner now has a box joined to the person, with no "m." and no year."""

    MAN, WIFE, RUTH, CORA, DORA = ('p-c000000000', 'p-c100000000', 'p-c200000000',
                                   'p-c300000000', 'p-c400000000')
    AMOS, HENRY, NORA, ABEL = 'p-d000000000', 'p-d100000000', 'p-d200000000', 'p-d300000000'

    def _born(self, pid, date):
        self._seed_source('s-' + pid[2:], 'Birth', source_type='vital-record')
        self._seed_claim('c-' + pid[2:], 's-' + pid[2:], 'birth', 'Born', date_edtf=date,
                         persons=(pid,), roles={pid: 'child'})

    def _child(self, pid, name, born, *parents, **kw):
        self._seed_person(pid, name, surname=name.split()[-1], **kw)
        for par in parents:
            self._parent(pid, par)
        if born:
            self._born(pid, born)

    def _wife_and_partner(self, *, amos_born='1866', **ruth):
        """Josiah married Anna in 1872 and had Henry; he had Amos with Ruth,
        whom no record says he married."""
        self._seed_person(self.MAN, 'Josiah Webb', surname='Webb', sex='M')
        self._seed_person(self.WIFE, 'Anna Cole', surname='Cole', sex='F')
        self._seed_person(self.RUTH, 'Ruth Denton', surname='Denton', sex='F', **ruth)
        self._spouses(self.MAN, self.WIFE, '1872-01-01')
        self._child(self.AMOS, 'Amos Webb', amos_born, self.MAN, self.RUTH)
        self._child(self.HENRY, 'Henry Webb', '1874', self.MAN, self.WIFE)

    def _three_partners(self):
        """Ruth (Amos, 1866), Anna (married 1872, Henry), Cora (Nora,
        1880): three partners, one of them a wife."""
        self._wife_and_partner()
        self._seed_person(self.CORA, 'Cora Reed', surname='Reed', sex='F')
        self._child(self.NORA, 'Nora Webb', '1880', self.MAN, self.CORA, sex='F')

    def _model(self, pid=None):
        return tree_data(self._page(pid or self.MAN))['hourglass']

    def _plain(self, pid=None):
        tree = self._tree(pid or self.MAN)
        return re.sub(r'<[^>]+>', '', tree[tree.index('class="ptree-plain"'):tree.index('</ul>')])

    names = staticmethod(SeveralMarriagesTests._names)

    def test_the_partner_has_a_box_with_no_marriage_on_the_line(self):
        self._wife_and_partner()
        self._run(linked=False)
        model = self._model()
        # Amos was born before the 1872 wedding: Ruth comes first.
        self.assertEqual(self.names(model['line']),
                         ['Ruth Denton', 'union:Amos Webb', 'Josiah Webb', 'union:Henry Webb', 'Anna Cole'])
        self.assertEqual(model['extra'], [])
        ruth, anna = (c for c in model['line'] if c['type'] == 'union')
        self.assertEqual((ruth['label'], ruth['short']), ('', ''))
        self.assertEqual(ruth['sheet']['title'], 'Family group sheet: Josiah and Ruth')
        self.assertEqual(anna['short'], 'm. 1872')
        # Her own page draws him the same way.
        hers = self._model(self.RUTH)
        self.assertEqual(self.names(hers['line']), ['Ruth Denton', 'union:Amos Webb', 'Josiah Webb'])
        self.assertEqual(hers['line'][1]['short'], '')
        # The list a reader without script has says the same, in the same order.
        plain = self._plain()
        self.assertIn('Child with Ruth Denton: Amos Webb.', plain)
        self.assertLess(plain.index('Child with Ruth Denton'), plain.index('Married 1872: Anna Cole'))

    def test_a_partner_whose_child_came_after_the_wedding_is_second(self):
        self._wife_and_partner(amos_born='1879')
        self._run(linked=False)
        self.assertEqual(self.names(self._model()['line']),
                         ['Anna Cole', 'union:Henry Webb', 'Josiah Webb', 'union:Amos Webb', 'Ruth Denton'])

    @unittest.skipUnless(HAS_NODE, 'node is not installed')
    def test_the_order_is_the_descendants_views(self):
        script = ('const C = require(process.argv[1]); const d = JSON.parse(process.argv[2]);'
                  'const rows = C.descendantRows({people: d.people}, {root: d.start, gen: 3, dates: true, hide: false});'
                  'process.stdout.write(JSON.stringify(rows.filter(r => r.kind === "wed" ? r.depth === 0 : r.beside && !r.depth)'
                  '.map(r => d.people[r.kind === "wed" ? r.key : r.beside.key].n)));')
        for amos_born in ('1866', '1879', None):
            with self.subTest(amos_born):
                self.tearDown()
                self.setUp()
                self._wife_and_partner(amos_born=amos_born)
                self._seed_person(self.DORA, 'Dora Pryor', surname='Pryor', sex='F')
                self._spouses(self.MAN, self.DORA, '1890-01-01')
                self._run(linked=False)
                page = self._page(self.MAN)
                r = subprocess.run(['node', '-e', script, str(CHARTS_JS), _DATA.search(page).group(1)],
                                   capture_output=True, text=True, encoding='utf-8')
                self.assertEqual(r.returncode, 0, r.stderr)
                model = self._model()
                places = {model['line'][1]['order']: model['line'][2]['box']['name'],
                          **{s['order']: s['spouse']['name'] for s in model['stack']}}
                self.assertEqual([places[n] for n in sorted(places)], json.loads(r.stdout))

    def test_a_child_with_no_other_parent_still_hangs_from_the_person(self):
        self._wife_and_partner()
        self._child(self.ABEL, 'Abel Webb', '1869', self.MAN)
        self._run(linked=False)
        model = self._model()
        self.assertEqual([(c['kind'], [k['name'] for k in c['children']]) for c in model['extra']],
                         [('other', ['Abel Webb'])])
        self.assertIn('Child: Abel Webb.', self._plain())

    def test_a_partners_other_children_are_no_stepchildren(self):
        # Ruth's son with another man is nothing to Josiah: no marriage
        # made him a stepson.
        self._wife_and_partner()
        self._child(self.ABEL, 'Abel Denton', '1860', self.RUTH)
        self._run(linked=False)
        self.assertNotIn('Abel Denton', self._hour(self.MAN))

    def test_two_who_adopted_a_child_together_are_joined(self):
        self._seed_person(self.WIFE, 'Anna Cole', surname='Cole', sex='F')
        self._seed_person(self.RUTH, 'Ruth Denton', surname='Denton', sex='F')
        self._seed_person(self.AMOS, 'Amos Cole', surname='Cole')
        self._seed_source('s-2222222222', 'Decree', source_type='court')
        self._seed_claim('c-2222222222', 's-2222222222', 'relationship', 'Son', subtype='adoptive',
                         persons=(self.AMOS, self.WIFE, self.RUTH),
                         roles={self.AMOS: 'child', self.WIFE: 'parent', self.RUTH: 'parent'})
        for par in (self.WIFE, self.RUTH):
            self._parent(self.AMOS, par, claim_id='c-2222222222')
        self._run(linked=False)
        model = self._model(self.WIFE)
        self.assertEqual(self.names(model['line']), ['Anna Cole', 'union:Amos Cole', 'Ruth Denton'])
        self.assertEqual(model['line'][1]['children'][0]['tie'], 'adopted')

    def test_two_guardians_of_a_child_are_no_couple(self):
        # A court named a brother and a sister. Descendants still shows both.
        for nature in ('guardian', 'foster'):
            with self.subTest(nature):
                self.tearDown()
                self.setUp()
                self._seed_person(self.WIFE, 'Anna Cole', surname='Cole', sex='F')
                self._seed_person(self.RUTH, 'Edwin Cole', surname='Cole', sex='M')
                self._seed_person(self.AMOS, 'Amos Webb', surname='Webb')
                self._seed_source('s-2222222222', 'Order', source_type='court')
                self._seed_claim('c-2222222222', 's-2222222222', 'relationship', 'Ward', subtype=nature,
                                 persons=(self.AMOS, self.WIFE, self.RUTH),
                                 roles={self.AMOS: 'child', self.WIFE: 'parent', self.RUTH: 'parent'})
                for par in (self.WIFE, self.RUTH):
                    self._parent(self.AMOS, par, claim_id='c-2222222222')
                self._run(linked=False)
                self.assertNotIn('Edwin Cole', self._hour(self.WIFE))
                self.assertIn('Amos Webb', self._hour(self.WIFE))
                self.assertNotIn('Edwin Cole', self._plain(self.WIFE))
                self.assertIn('descendants', self._views(self.WIFE))

    def test_descendants_is_not_offered_for_the_couple_alone(self):
        # The hourglass draws the two together now, so Descendants shows
        # nothing more until a child has a family.
        self._wife_and_partner()
        self._run(linked=False)
        self.assertNotIn('descendants', self._views(self.MAN))
        self._child(self.ABEL, 'Abel Webb', '1899', self.AMOS)
        self._run(linked=False)
        self.assertIn('descendants', self._views(self.MAN))

    def _hangs_alone(self, *leaks):
        """Amos hangs from Josiah, and Josiah's page says nothing of
        another parent."""
        page = self._page(self.MAN)
        for leak in (*leaks, self.RUTH):
            self.assertNotIn(leak, page)
        model = self._model()
        self.assertEqual(self.names(model['line']), ['Josiah Webb', 'union:Henry Webb', 'Anna Cole'])
        self.assertEqual([(c['kind'], [k['name'] for k in c['children']]) for c in model['extra']],
                         [('other', ['Amos Webb'])])
        self.assertNotIn('Child with', self._plain())
        self.assertIn('Child: Amos Webb.', self._plain())
        self.assertNotIn(' private', self._hour(self.MAN))

    def test_a_living_or_unknown_partner_is_not_hinted_at_on_the_shared_site(self):
        for living in ('true', 'unknown'):
            with self.subTest(living):
                self.tearDown()
                self.setUp()
                self._wife_and_partner(living=living)
                self._born(self.RUTH, '1845')
                self._run(linked=False)
                self._hangs_alone('Ruth Denton')
                self._run(linked=True)
                self.assertEqual(self.names(self._model()['line'])[0], 'Ruth Denton')

    def test_a_restricted_partner_is_not_hinted_at_on_the_shared_site(self):
        for marker in ('true', 'by-request'):
            with self.subTest(marker):
                self.tearDown()
                self.setUp()
                self._wife_and_partner(frontmatter_extra=f'restricted: {marker}')
                self._run(linked=False)
                self._hangs_alone('Ruth Denton')

    def test_a_tie_on_a_sealed_record_is_not_hinted_at_on_the_shared_site(self):
        self._wife_and_partner()
        self.conn.execute("DELETE FROM relationships WHERE ? IN (person_id, other_id)", (self.RUTH,))
        self._seed_source('s-3333333333', 'Sealed', source_type='court', restricted='true')
        self._seed_claim('c-3333333333', 's-3333333333', 'relationship', 'Her son',
                         persons=(self.AMOS, self.RUTH),
                         roles={self.AMOS: 'child', self.RUTH: 'parent'})
        self._parent(self.AMOS, self.RUTH, claim_id='c-3333333333')
        self._run(linked=False)
        self._hangs_alone('Ruth Denton')
        self._run(linked=True)
        self.assertEqual(self.names(self._model()['line'])[0], 'Ruth Denton')

    def test_a_private_child_of_the_couple_carries_nothing(self):
        # As on the Descendants view: the two parents, both dead, and a box
        # reading "Private" between them, with no sheet of their own.
        self._wife_and_partner()
        self.conn.execute("UPDATE persons SET living = 'true' WHERE id = ?", (self.AMOS,))
        self._run(linked=False)
        page = self._page(self.MAN)
        for leak in ('Amos', self.AMOS, '1866'):
            self.assertNotIn(leak, page)
        union = next(c for c in self._model()['line'] if c['type'] == 'union' and not c['short'])
        self.assertEqual([k['kind'] for k in union['children']], ['private'])
        self.assertIsNone(union['sheet'])

    def test_a_partner_held_by_a_guess_is_marked_as_one(self):
        # Workbench: only Amos's own record says Ruth is his mother, with no
        # source. Her box is the dotted one Descendants draws.
        self._wife_and_partner()
        self.conn.execute("DELETE FROM relationships WHERE ? IN (person_id, other_id)", (self.RUTH,))
        path = next((self.archive_root / 'people').glob(f'*{self.AMOS}.md'))
        path.write_text(f'---\nid: {self.AMOS}\nname: Amos Webb\nrelationships:\n'
                        f'  - to: "[[{self.RUTH}|Ruth Denton]]"\n    type: parent\n'
                        '    status: hypothesis\n---\n# Amos\n', encoding='utf-8', newline='')
        self._run(linked=True, workbench=True)
        ruth = self._model()['line'][0]['box']
        self.assertEqual((ruth['name'], ruth['hypothesis']), ('Ruth Denton', True))

    def test_three_partners_stack_and_only_the_marriage_says_so(self):
        self._three_partners()
        self._run(linked=False)
        model = self._model()
        self.assertEqual(self.names(model['line']), ['Josiah Webb', 'union:Amos Webb', 'Ruth Denton'])
        self.assertEqual(SeveralMarriagesTests._stack(model),
                         [(2, 'Anna Cole', 'm. 1872', '2'), (3, 'Cora Reed', '', '3')])
        self.assertEqual(set(model['swap']), {'1', '2', '3'})
        self.assertEqual(self.names(model['swap']['3']['line']), ['Josiah Webb', 'union:Nora Webb', 'Cora Reed'])
        self.assertFalse(any(c['numbered'] for c in [model['line'][1], *model['stack']]))

    @unittest.skipUnless(HAS_NODE, 'node is not installed')
    def test_a_partner_takes_no_number_from_the_marriages(self):
        # Ruth stands first and was never recorded married: the wedding of
        # 1872 is his first marriage and the one of 1890 his second.
        self._wife_and_partner()
        self._seed_person(self.DORA, 'Dora Pryor', surname='Pryor', sex='F')
        self._spouses(self.MAN, self.DORA, '1890-01-01')
        self._run(linked=False)
        svg = draw_main(self._page(self.MAN), None)
        self.assertEqual(re.findall(r'class="chart-marriage-label"[^>]*>([^<]*)<', svg),
                         ['1. m. 1872', '2. m. 1890'])
        self.assertEqual([c['label'] for c in self._model()['stack']],
                         ['married 1872, first marriage', 'married 1890, his second marriage'])

    @unittest.skipUnless(HAS_NODE, 'node is not installed')
    def test_the_drawing_joins_the_partner_and_keeps_the_room(self):
        self._three_partners()
        self._child(self.ABEL, 'Abel Webb', '1869', self.MAN)
        two = WhileTheTreeLoadsTests._big_family(self, 'Twice', [4], alone=3)
        partner = 'p-c500000000'
        self._seed_person(partner, 'Ida Castle', surname='Castle', sex='F')
        for n in range(3):
            self._child('p-e%09d' % n, f'Kit{n} Mason', f'189{n}', two, partner)
        self._run(linked=False)
        WhileTheTreeLoadsTests._room(self, [self.MAN, self.WIFE, self.RUTH, two, partner])
        page = self._page(self.MAN)
        for width in (254, 400, 900):
            for main in (None, '2', '3'):
                svg = draw_main(page, main, width)
                _no_line_through_a_box(self, svg, (width, main))
                self.assertEqual(re.findall(r'class="chart-marriage-label"[^>]*>([^<]*)<', svg), ['m. 1872'])
                for name in ('Ruth Denton', 'Anna Cole', 'Cora Reed'):
                    self.assertIn(f'aria-label="{name}', svg)
            _no_line_through_a_box(self, draw(self._page(two), 'hourglass', width=width)['svg'], width)
        svg = draw_main(page, None)
        self.assertIn('aria-label="Show 1 child, with Cora Reed"', svg)
        # Read a family at a time: the partner, the sheet, the child.
        order = [svg.index(x) for x in ('aria-label="Ruth Denton', 'aria-label="Family group sheet: Josiah and Ruth"',
                                        'aria-label="Amos Webb')]
        self.assertEqual(order, sorted(order))
        # Paper shows every family, each partner on a row of their own.
        got = WhileTheTreeLoadsTests._paper(self, self.MAN)
        for name in ('Ruth Denton', 'Anna Cole', 'Cora Reed', 'Amos Webb', 'Henry Webb', 'Nora Webb', 'Abel Webb'):
            self.assertIn(f'aria-label="{name}', got['svg'])

    @unittest.skipUnless(HAS_NODE, 'node is not installed')
    def test_a_tree_as_wide_as_its_drawing_takes_the_sheets_width(self):
        # The page decides from `_hourglass_min_width` whether Friends &
        # associates still fits beside the tree. Two children by a wife and
        # two by a mother nobody recorded were counted as the wife's alone.
        from test_site import site
        self._three_partners()
        small = WhileTheTreeLoadsTests._big_family(self, 'Small', [1])
        both = WhileTheTreeLoadsTests._big_family(self, 'Both', [2], alone=2)
        self._run(linked=False)
        room, beside = site._ptree_room(1006), site._ptree_room(site._PTREE_PAIRED_WIDTH)
        for pid, wide in ((self.MAN, True), (self.RUTH, False), (small, False), (both, True)):
            svg = draw(self._page(pid), 'hourglass', width=room)['svg']
            drawn = int(re.search(r' width="(\d+)"', svg).group(1)) - 24
            least = site._hourglass_min_width(self._model(pid), room)
            self.assertLessEqual(least, drawn, pid)
            self.assertEqual((drawn > beside, least > beside), (wide, wide), pid)


class BusyHourglassTests(unittest.TestCase):
    """The busy-person archive's Amos Walter Hartley: three wives, children
    by the first and the third."""

    @classmethod
    def setUpClass(cls):
        import tempfile
        import busy_person
        from test_site import site
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        root = Path(cls._tmp.name) / 'archive'
        cls.ids = busy_person.make_busy_archive(root)
        busy_person.build_busy_index(root)
        cls.out = Path(cls._tmp.name) / 'site'
        cls.result = busy_person.build_busy_site(root, cls.out, site, linked=False)

    def test_amos_has_his_first_family_beside_him_and_can_show_the_third(self):
        page = (self.out / 'persons' / f'{self.ids["man"]}.html').read_text(encoding='utf-8')
        model = tree_data(page)['hourglass']
        line = SeveralMarriagesTests._names(model['line'])
        self.assertEqual(line[0], 'Amos Walter Hartley')
        self.assertEqual(line[2], 'Sarah Ellen Cole')
        self.assertEqual(sorted(line[1][len('union:'):].split(',')),
                         ['Clara Hartley', 'Edwin Hartley', 'Nellie Hartley'])
        self.assertEqual(SeveralMarriagesTests._stack(model),
                         [(2, 'Harriet Dunn', 'm. 1881', None), (3, 'Nora Lindqvist', 'm. 1893', '3')])
        self.assertEqual(SeveralMarriagesTests._names(model['swap']['3']['line'])[1:],
                         ['union:Ruth Hartley', 'Nora Lindqvist'])


def _make_twice_married(root: Path, *, first_dated: bool = True, early_husband: bool = False) -> dict:
    """A woman married twice, as real records often have it (#773): each
    marriage has dated records and one or two that give no date, and the
    second husband was divorced and married again. The first marriage is
    1948, its children born 1949 to 1956; the second 1962, a divorce in
    1974 and a second wedding in 1978, one child born 1964. The second
    husband's id sorts first. `first_dated=False` leaves every record of
    the first marriage undated; `early_husband` adds a marriage before both,
    with no date on any record of it and a son born 1944."""
    import busy_person
    from make_large_archive import _write
    root.mkdir(parents=True)
    b = busy_person._Builder(root)
    _write(root / 'places' / 'places.yaml', '# none\n')
    ids = {'wife': b.person('Louisa Denton', 'F'), 'second': b.person('Calvin Hartley', 'M'),
           'first': b.person('Edwin Pryor', 'M')}
    if early_husband:
        ids['early'] = b.person('Abel Webb', 'M')
    kids = [('Nora Pryor', 'F', 'first', '1949-03-02'), ('Rose Pryor', 'F', 'first', '1952-05-14'),
            ('Warren Pryor', 'M', 'first', '1956-07-30'), ('Ada Hartley', 'F', 'second', '1964-02-11')]
    if early_husband:
        kids.append(('Amos Webb', 'M', 'early', '1944-10-05'))
    n = [0]

    def record(ctype, a, z, date=None, roles=None):
        n[0] += 1
        persons = [p for p in (a, z) if p]
        b.source(f'r{n[0]}', 'vital-record', f'Record {n[0]}', '1990',
                 [b.claim(ctype, ctype, persons, date=date, roles=roles or {'spouse': persons})], persons)

    wife = ids['wife']
    for date in (('1948', '1948-08-28', None) if first_dated else (None, None)):
        record('marriage', wife, ids['first'], date)
    for date in ('1962-09-01', '1962-09-01', None, '1978-07-29', None):
        record('marriage', wife, ids['second'], date)
    record('divorce', wife, ids['second'], '1974-10')
    if early_husband:
        record('marriage', wife, ids['early'])
    for name, sex, father, born in kids:
        kid = b.person(name, sex)
        ids.setdefault('kids', []).append(kid)
        n[0] += 1
        b.source(f'r{n[0]}', 'vital-record', f'Birth {name}', born,
                 [b.claim('birth', 'born', [kid, wife, ids[father]], date=born,
                          roles={'child': kid, 'parent': [wife, ids[father]]})], [kid, wife, ids[father]])
    for pid in b.people:
        n[0] += 1
        b.source(f'r{n[0]}', 'vital-record', f'Death {n[0]}', '2010',
                 [b.claim('death', 'died', [pid], date='2010', roles={'deceased': pid})], [pid])
    for pid, p in b.people.items():
        _write(root / 'people' / 'connections' / f'person_{pid}.md',
               f'---\nid: {pid}\nname: "{p["name"]}"\nsex: {p["sex"]}\nliving: false\n'
               f'tier: curated\n---\n# {p["name"]}\n')
    _write(root / 'fha.yaml', f'roots:\n  photos: photos\n  documents: documents\nroot_person: {wife}\n')
    (root / 'photos').mkdir()
    busy_person.build_busy_index(root)
    return ids


class UndatedMarriageRecordsTests(unittest.TestCase):
    """#773: on the owner's site a woman married twice had her second
    husband on her left, her first on her right, and no year on either
    marriage. One record of each marriage gave no date; the index keeps
    that as '' rather than nothing, and '' sorted before every year and
    blanked the year. A marriage now reads by its earliest dated record,
    and one with no dated record by its eldest child's birth."""

    @classmethod
    def setUpClass(cls):
        import tempfile
        import busy_person
        from test_site import site
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.pages = {}
        cls.ids = {}
        for case, kw in (('both', {}), ('first-undated', {'first_dated': False}),
                         ('three', {'early_husband': True})):
            root = Path(cls._tmp.name) / case / 'archive'
            cls.ids[case] = _make_twice_married(root, **kw)
            out = Path(cls._tmp.name) / case / 'site'
            busy_person.build_busy_site(root, out, site, linked=False)
            cls.pages[case] = (out / 'persons' / f'{cls.ids[case]["wife"]}.html').read_text(encoding='utf-8')

    @staticmethod
    def _text(page: str) -> str:
        return ' '.join(re.sub(r'<[^>]+>', ' ', page[:page.index('class="ptree-data"')]).split())

    def _unions(self, case):
        model = tree_data(self.pages[case])['hourglass']
        return [(c['label'], c['short']) for c in model['line'] if c['type'] == 'union']

    def test_first_husband_left_second_right_with_their_years(self):
        model = tree_data(self.pages['both'])['hourglass']
        self.assertEqual(SeveralMarriagesTests._names(model['line']),
                         ['Edwin Pryor', 'union:Nora Pryor,Rose Pryor,Warren Pryor', 'Louisa Denton',
                          'union:Ada Hartley', 'Calvin Hartley'])
        # The second marriage's year is the first wedding to him, not 1978.
        self.assertEqual(self._unions('both'), [('married 1948, first marriage', 'm. 1948'),
                                                ('married 1962, her second marriage', 'm. 1962')])
        self.assertNotIn('stack', model)

    def test_the_plain_list_family_in_brief_and_key_facts_agree(self):
        page = self.pages['both']
        tree = page[page.index('class="ptree-plain"'):]
        plain = ' '.join(re.sub(r'<[^>]+>', ' ', tree[:tree.index('</ul>')]).split())
        self.assertLess(plain.index('Married 1948, first marriage: Edwin Pryor'),
                        plain.index('Married 1962, her second marriage: Calvin Hartley'))
        text = self._text(page)
        self.assertIn('Wife of Edwin Pryor (first marriage) and Calvin Hartley (second marriage)', text)
        self.assertRegex(text, r'Married Edwin Pryor , 28 August 1948 .*Married Calvin Hartley , 1 September 1962')

    def test_descendants_reads_the_same_order_and_years(self):
        data = tree_data(self.pages['both'])
        ids = self.ids['both']
        self.assertEqual(data['people'][ids['wife']]['sp'], [[ids['first'], '1948'], [ids['second'], '1962']])
        if HAS_NODE:
            svg = draw(self.pages['both'], 'descendants')['svg']
            self.assertLess(svg.index('>m. 1948<'), svg.index('>m. 1962<'))

    @unittest.skipUnless(HAS_NODE, 'node is not installed')
    def test_the_drawing_puts_the_first_husband_on_her_left(self):
        svg = draw(self.pages['both'], 'hourglass')['svg']
        at = {name: float(x) for name, x in re.findall(
            r'aria-label="([A-Z][a-z]+ [A-Z][a-z]+)[^"]*"[^>]*><rect x="([\d.-]+)"', svg)}
        me = float(re.search(r'aria-current="page"><rect x="([\d.-]+)"', svg).group(1))
        self.assertLess(at['Edwin Pryor'], me)
        self.assertGreater(at['Calvin Hartley'], me)
        self.assertIn('>m. 1948<', svg)
        self.assertIn('>m. 1962<', svg)

    def test_an_undated_marriage_goes_by_its_eldest_childs_birth(self):
        # No record of the first marriage gives a date, but its children
        # were born from 1949: it still reads before the 1962 one, without
        # a year or a number it cannot back.
        model = tree_data(self.pages['first-undated'])['hourglass']
        self.assertEqual(SeveralMarriagesTests._names(model['line'])[0], 'Edwin Pryor')
        self.assertEqual(SeveralMarriagesTests._names(model['line'])[-1], 'Calvin Hartley')
        self.assertEqual(self._unions('first-undated'), [('', ''), ('married 1962', 'm. 1962')])
        ids = self.ids['first-undated']
        self.assertEqual(tree_data(self.pages['first-undated'])['people'][ids['wife']]['sp'],
                         [[ids['first'], ''], [ids['second'], '1962']])
        self.assertIn('Wife of Edwin Pryor and Calvin Hartley', self._text(self.pages['first-undated']))

    def test_three_marriages_keep_the_same_order(self):
        model = tree_data(self.pages['three'])['hourglass']
        ids = self.ids['three']
        cells = [c for c in model['line'] if c['type'] == 'union'] + model['stack']
        order = sorted(cells, key=lambda c: c['order'])
        self.assertEqual([c['children'][0]['name'] if c['children'] else None for c in order],
                         ['Amos Webb', 'Nora Pryor', 'Ada Hartley'])
        self.assertEqual([c['short'] for c in order], ['', 'm. 1948', 'm. 1962'])
        self.assertEqual([t[0] for t in tree_data(self.pages['three'])['people'][ids['wife']]['sp']],
                         [ids['early'], ids['first'], ids['second']])
        self.assertIn('Wife of Abel Webb , Edwin Pryor and Calvin Hartley', self._text(self.pages['three']))


class PrivateChildCountTests(_TreeBase):
    """#867: Key facts and Family in brief count a child the tree draws as a
    Private box ("2, one not shown"), so the page never
    says one child over a tree of two. A child the tree leaves out is in no
    count."""

    TOM, JANE, GUS, KIT = 'p-aaaaaaaaaa', 'p-bbbbbbbbbb', 'p-cccccccccc', 'p-dddddddddd'

    def _family(self, *, gus_born='1950'):
        self._seed_person(self.TOM, 'Thomas Hartley', surname='Hartley')
        self._seed_person(self.JANE, 'Jane Hartley', surname='Hartley', sex='F')
        self._seed_person(self.GUS, 'Gus Hartley', surname='Hartley', living='true')
        for child in (self.JANE, self.GUS):
            self._parent(child, self.TOM)
        for pid, date in ((self.TOM, '1880'), (self.JANE, '1910'), (self.GUS, gus_born)):
            self._seed_source('s-' + pid[2:], 'Birth', source_type='vital-record')
            self._seed_claim('c-' + pid[2:], 's-' + pid[2:], 'birth', 'Born', date_edtf=date,
                             persons=(pid,), roles={pid: 'child'})
        self._seed_claim('c-tomdeath01', 's-' + self.TOM[2:], 'death', 'Died', date_edtf='1950',
                         persons=(self.TOM,), roles={self.TOM: 'deceased'})
        self._seed_claim('c-janedeath1', 's-' + self.JANE[2:], 'death', 'Died', date_edtf='1980',
                         persons=(self.JANE,), roles={self.JANE: 'deceased'})

    def _text(self, pid, marker):
        page = self._page(pid)
        i = page.index(marker)
        return ' '.join(re.sub(r'<[^>]+>', ' ', page[i:i + 1500]).split()).replace(' ,', ',')

    def test_a_private_box_is_counted_in_key_facts_and_the_brief(self):
        self._family()
        self._run(linked=False)
        facts = self._text(self.TOM, 'fact-children')
        self.assertIn('2, one not shown', facts)
        self.assertEqual(children_lists(self._page(self.TOM)),
                         [('Father of 2', [('', ['Jane Hartley 1910 to 1980', 'one not shown'])])])
        self.assertNotIn('Gus', self._page(self.TOM))
        self.assertEqual(self._hour(self.TOM).count(' private'), 1)

    def test_the_preview_names_everyone(self):
        self._family()
        self._run(linked=True)
        facts = self._text(self.TOM, 'fact-children')
        self.assertNotIn('not shown', facts)
        ((lead, ((_who, kids),)),) = children_lists(self._page(self.TOM))
        self.assertEqual((lead, len(kids)), ('Father of 2', 2))
        self.assertNotIn('not shown', self._text(self.TOM, 'family-sentences'))

    def test_a_child_the_tree_leaves_out_is_not_counted(self):
        # A living child not known to be an adult has no box.
        self._family(gus_born='2019')
        self._run(linked=False)
        facts = self._text(self.TOM, 'fact-children')
        self.assertRegex(facts, r'Children 1\b')
        self.assertNotIn('not shown', facts)
        self.assertNotIn('not shown', self._text(self.TOM, 'family-sentences'))

    def test_a_hidden_adopted_child_carries_no_tie_word(self):
        self._family()
        self.conn.execute("DELETE FROM relationships WHERE person_id = ? AND rel = 'parent'",
                          (self.GUS,))
        self._seed_rel(self.GUS, 'parent', self.TOM, claim_id='c-adopt00001')
        self._seed_claim('c-adopt00001', 's-' + self.GUS[2:], 'relationship', 'Adopted',
                         persons=(self.TOM, self.GUS), subtype='adoptive',
                         roles={self.TOM: 'parent', self.GUS: 'child'})
        self._run(linked=False)
        text = self._text(self.TOM, 'family-sentences')
        for word in ('Adoptive', 'adoptive', 'Foster', 'Guardian'):
            self.assertNotIn(word, text[:400])
        self.assertIn('one not shown', text)

    def test_only_private_children_are_a_bare_count(self):
        self._family()
        self.conn.execute("UPDATE persons SET living = 'true' WHERE id = ?", (self.JANE,))
        self._run(linked=False)
        facts = self._text(self.TOM, 'fact-children')
        self.assertIn('2, not shown', facts)
        self.assertEqual(children_lists(self._page(self.TOM)), [('Father of 2', [('', ['two not shown'])])])


class WhileTheTreeLoadsTests(_TreeBase):
    """The audit of the drawn tree (Dec 2026): the Family section is never
    blank, nothing moves when the drawing arrives, it prints readably, and
    a keyboard or screen reader reaches every link in order."""

    def _louisa(self):
        FamilyTreeTests._louisa(self)

    def test_the_section_shows_a_plain_list_with_the_sheets_until_the_drawing_arrives(self):
        self._louisa()
        self._run(linked=False)
        tree = self._tree('p-1111111111')
        # Never hidden: with script, without it, and on paper before it comes.
        self.assertIn('<div class="ptree" data-ptree>', tree)
        body = tree[tree.index('data-ptree-body'):tree.index('data-ptree-key')]
        self.assertIn('Parent: <a href="p-8888888888.html">Abel Denton</a>.', body)
        self.assertIn('Married 1903, her second marriage: <a href="p-3333333333.html">Calvin Hartley</a>.'
                      ' Child: <a href="p-5555555555.html">Ada Hartley</a>.', body)
        # The family group sheets are reachable before the drawing too.
        self.assertIn('<a class="ptree-sheet" href="../families/p-1111111111_p-3333333333.html" '
                      'aria-label="Family group sheet: Louisa and Calvin">Family group sheet</a>', body)
        # The stepson is the drawing's, not the plain list's.
        self.assertNotIn('Warren', body)
        self.assertNotIn('<noscript><p', tree)

    def _room(self, pids):
        # The page keeps exactly the drawing's height on a phone and on a
        # wide screen, and the key line already says what the drawing's will.
        # The drawing, its names at 14px beside the frame's buttons, fits 2,
        # 3, 4 and 5 children across in the four bands of screen width.
        for pid in pids:
            page = self._page(pid)
            m = re.search(r'--ptree-h-phone: (\d+)px; --ptree-h-mid: (\d+)px; '
                          r'--ptree-h-wide: (\d+)px; --ptree-h-widest: (\d+)px', page)
            self.assertIsNotNone(m, pid)
            for width, want in ((350, m.group(1)), (620, m.group(2)), (812, m.group(3)), (1006, m.group(4))):
                svg = draw(page, 'hourglass', width=(width - 54) * 12 // 14)['svg']
                tall = math.ceil(int(re.search(r' height="(\d+)"', svg).group(1)) * 14 / 12)
                self.assertEqual(max(136, tall), int(want), (pid, width))
            key = re.search(r'data-ptree-key>([^<]*)</p>', page).group(1)
            self.assertEqual(key, draw(page, 'hourglass')['key'], pid)

    @unittest.skipUnless(HAS_NODE, 'node is not installed')
    def test_the_room_and_the_key_are_kept_for_the_drawing(self):
        self._louisa()
        self._run(linked=False)
        self._room(['p-1111111111', 'p-3333333333', 'p-4444444444'])

    @unittest.skipUnless(HAS_NODE, 'node is not installed')
    def test_the_room_is_kept_for_a_big_family_too(self):
        TwoMarriagesTests._family(self)
        nine = self._big_family('Nine', [9])
        twice = self._big_family('Twice', [9, 5], parents=1)
        self._run(linked=False)
        T = TwoMarriagesTests
        self._room([T.IDA, T.HAROLD, T.SUSAN, T.PAUL, nine, twice])

    def _big_family(self, label, counts, parents=0, alone=0):
        """A person with `parents` parents, a marriage for each count in
        `counts` with that many children, and `alone` children of no
        recorded marriage; the person's id."""
        n = len(getattr(self, '_made', []))
        self._made = getattr(self, '_made', []) + [label]
        base = 9000000000 - n * 1000

        def pid(k):
            return 'p-%010d' % (base + k)

        me = pid(0)
        self._seed_person(me, f'{label} Mason', surname='Mason', sex='M')
        for k in range(parents):
            self._seed_person(pid(1 + k), f'{label} Parent{k} Mason', surname='Mason')
            self._parent(me, pid(1 + k))
        for m, count in enumerate(counts):
            wife = pid(10 + m)
            self._seed_person(wife, f'{label} Wife{m} Reed', surname='Reed', sex='F')
            self._spouses(me, wife, f'{1890 + 10 * m}-01-01')
            for k in range(count):
                kid = pid(100 + 50 * m + k)
                self._seed_person(kid, f'Kid{k} {label}{m} Mason', surname='Mason')
                self._parent(kid, me)
                self._parent(kid, wife)
        for k in range(alone):
            kid = pid(900 + k)
            self._seed_person(kid, f'Lone{k} {label} Mason', surname='Mason')
            self._parent(kid, me)
        return me

    @unittest.skipUnless(HAS_NODE, 'node is not installed')
    def test_a_tree_taller_than_a_sheet_prints_as_the_list(self):
        # A stacked tree taller than one sheet left "Family" alone on a blank
        # page and cut boxes in half. Every view printed fits one sheet once
        # shrunk to the paper, or the plain list prints instead.
        tall = [self._big_family('Three', [1, 3, 9], parents=2, alone=2),
                self._big_family('Nines', [9, 9], parents=2, alone=9),
                self._big_family('Fives', [5, 5, 5], alone=4)]
        fits = self._big_family('Twice', [9, 5], parents=1)
        self._run(linked=False)
        got = json.loads(subprocess.run(
            ['node', '-e', 'const C = require(process.argv[1]); process.stdout.write(JSON.stringify(C.PRINT_HEIGHT))',
             str(CHARTS_JS)], capture_output=True, text=True).stdout)
        self.assertEqual(got, 880)
        for pid in [*tall, fits]:
            for view in ('ancestors', 'hourglass', 'descendants'):
                drawn = self._paper(pid, view)
                if drawn:
                    h = float(re.search(r'viewBox="0 0 [\d.]+ ([\d.]+)"', drawn['svg']).group(1))
                    self.assertLessEqual(h * drawn["scale"], 880, (pid, view))
        # A family that fits a sheet still prints as a drawing.
        self.assertIsNotNone(self._paper(fits))

    def test_the_room_is_kept_by_the_stylesheet_and_not_on_paper(self):
        css = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')
        self.assertIn('min-height: var(--ptree-h-phone, 0px)', css)
        for width, var in (('44.25rem', 'mid'), ('57.5rem', 'wide'), ('71rem', 'widest')):
            self.assertRegex(css, r'@media \(min-width: ' + re.escape(width) +
                             r'\) \{\s*\.ptree-body \{ min-height: var\(--ptree-h-' + var + r',')
        self.assertRegex(css, r'@media print \{[^@]*\.ptree-body \{[^}]*min-height: 0;')
        # The first drawing keeps the room, so nothing below it moves; once
        # the reader picks another view or the screen's width changes, the
        # drawing's own height is the section's.
        self.assertNotIn('.ptree-live .ptree-body { min-height: 0; }', css)
        self.assertIn('.ptree-free .ptree-body { min-height: 0; }', css)
        js = CHARTS_JS.read_text(encoding='utf-8')
        tree = js[js.index('function personTree'):]
        self.assertEqual(tree.count("root.classList.add('ptree-free')"), 1)
        self.assertIn('function free()', tree)
        self.assertEqual(len(re.findall(r'free\(\); render\(', tree)), 4)   # view, step-family, resize, Show
        # Until then the plain list sits at the top of the room, with the
        # switches (hidden, keeping their place) below it, not above it.
        self.assertIn('.ptree { display: flex; flex-direction: column; }', css)
        self.assertIn('.ptree:not(.ptree-live) .ptree-body { order: -1; }', css)

    def test_the_plain_list_reads_like_the_other_lines_and_prints_no_dead_link(self):
        TwoMarriagesTests._family(self)
        self._seed_person('p-0100000000', 'Ida Father', surname='Castle')
        self._seed_person('p-0200000000', 'Ida Mother', surname='Castle', sex='F')
        self._parent(TwoMarriagesTests.IDA, 'p-0100000000')
        self._parent(TwoMarriagesTests.IDA, 'p-0200000000')
        self._run(linked=False)
        T = TwoMarriagesTests

        def plain(pid):
            tree = self._tree(pid)
            return re.sub(r'<[^>]+>', '', tree[tree.index('class="ptree-plain"'):tree.index('</ul>')])

        self.assertIn('Parents: Ida Father and Ida Mother.', plain(T.IDA))
        self.assertIn('Children: James Penrose, Mary Ann Penrose and Paul Penrose.', plain(T.IDA))
        self.assertIn('Children: Carl Lindqvist, Susan Lindqvist and Terry Lindqvist.', plain(T.HAROLD))
        self.assertNotIn(' and Carl', plain(T.HAROLD))
        self.assertIn('Parent: Harold Lindqvist.', plain(T.CARL))
        self.assertIn('Child: Owen Lindqvist.', plain(T.CARL))
        # "Family group sheet" goes nowhere on paper: it is left off there.
        css = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')
        self.assertRegex(css, r'@media print \{[^@]*\.ptree-sheet \{ display: none; \}')

    @unittest.skipUnless(HAS_NODE, 'node is not installed')
    def test_a_wide_tree_is_drawn_again_for_the_paper(self):
        # Harold's hourglass from a wide window came out at about 8px text.
        # For printing the tree is drawn for the paper's width; past the
        # smallest readable scale the plain list prints instead.
        js = CHARTS_JS.read_text(encoding='utf-8')
        tree = js[js.index('function personTree'):]
        self.assertIn("addEventListener('beforeprint', forPaper)", tree)
        self.assertIn("addEventListener('afterprint'", tree)
        self.assertIn('paperView(cfg, view, step, main)', tree)
        self.assertIn('frame.forPaper(plain);', tree)
        got = json.loads(subprocess.run(
            ['node', '-e', 'const C = require(process.argv[1]);'
             'process.stdout.write(JSON.stringify([C.PRINT_WIDTH, C.MIN_PRINT_SCALE, C.printScale(1360), C.printScale(500)]))',
             str(CHARTS_JS)], capture_output=True, text=True).stdout)
        self.assertEqual(got, [680, 0.8, 0.5, 1])
        # Every view of Ida's family prints at a readable size: drawn for the
        # paper, and Ida's own hourglass without the step-family it has no
        # room for.
        TwoMarriagesTests._family(self)
        self._run(linked=False)
        script = ('const C = require(process.argv[1]); const cfg = JSON.parse(process.argv[2]);'
                  'process.stdout.write(JSON.stringify(["ancestors", "hourglass", "descendants"].map(v => {'
                  ' const d = C.paperView(cfg, v, true); if (!d) return null;'
                  ' const w = +/viewBox="0 0 ([\\d.]+) /.exec(d.svg)[1];'
                  ' return [C.printScale(w), d.svg.includes("Terry")]; })))')
        for pid, terry in ((TwoMarriagesTests.IDA, False), (TwoMarriagesTests.HAROLD, True)):
            data = _DATA.search(self._page(pid)).group(1)
            got = json.loads(subprocess.run(['node', '-e', script, str(CHARTS_JS), data],
                                            capture_output=True, text=True, encoding='utf-8').stdout)
            hourglass = got[1]
            self.assertIsNotNone(hourglass, pid)
            self.assertGreaterEqual(hourglass[0], 0.8, pid)
            self.assertEqual(hourglass[1], terry, pid)   # Terry is Ida's stepchild, Harold's son
            for drawn in got:
                if drawn:
                    self.assertGreaterEqual(drawn[0], 0.8, pid)

    @unittest.skipUnless(HAS_NODE, 'node is not installed')
    def test_every_view_with_links_is_a_group_and_the_person_is_not_a_link(self):
        TwoMarriagesTests._family(self)
        self._seed_person('p-0100000000', 'Ida Father', surname='Castle')
        self._parent(TwoMarriagesTests.IDA, 'p-0100000000')
        self._run(linked=False)
        page = self._page(TwoMarriagesTests.IDA)
        for view in ('ancestors', 'hourglass', 'descendants'):
            with self.subTest(view):
                svg = draw(page, view)['svg']
                self.assertRegex(svg, r'^<svg [^>]*role="group"')
                self.assertNotIn(f'{TwoMarriagesTests.IDA}.html', svg)
                self.assertRegex(svg, r'<g class="chart-node[^"]*chart-root[^"]*"[^>]*aria-current="page"')

    @unittest.skipUnless(HAS_NODE, 'node is not installed')
    def test_the_sheet_ring_is_easy_to_tap_and_comes_after_its_couple(self):
        self._louisa()
        self._run(linked=False)
        svg = draw(self._page('p-1111111111'), 'hourglass')['svg']
        self.assertRegex(svg, r'<circle class="chart-sheet-hit" cx="[\d.]+" cy="[\d.]+" r="14"/>'
                              r'<circle class="chart-sheet-ring" cx="[\d.]+" cy="[\d.]+" r="9"/>')
        # Reading order: Edwin, Louisa, the ring of their marriage, Calvin,
        # the ring of theirs.
        order = [svg.index(x) for x in ('aria-label="Edwin Pryor', 'aria-current="page"',
                                        'aria-label="Family group sheet: Louisa and Edwin"',
                                        'aria-label="Calvin Hartley',
                                        'aria-label="Family group sheet: Louisa and Calvin"')]
        self.assertEqual(order, sorted(order))
        # The children come after the line they hang from.
        self.assertLess(order[-1], svg.index('aria-label="Ada Hartley'))

    @unittest.skipUnless(HAS_NODE, 'node is not installed')
    def test_the_other_children_row_has_no_bar_tying_it_to_one_parent(self):
        # Harold's children by a wife the records do not name hung in a
        # captioned row under the line, with a bar tied to no one. They hang
        # from Harold himself, as in Descendants, with no caption.
        TwoMarriagesTests._family(self)
        self._run(linked=False)
        svg = draw(self._page(TwoMarriagesTests.HAROLD), 'hourglass', width=900)['svg']
        self.assertNotIn('His other children', svg)
        me = re.search(r'<g class="chart-node[^"]*chart-root[^"]*" aria-current="page"><rect x="([\d.-]+)" '
                       r'y="([\d.-]+)" width="(\d+)" height="(\d+)"', svg)
        cx = float(me.group(1)) + float(me.group(3)) / 2
        bottom = float(me.group(2)) + float(me.group(4))
        stems = re.findall(r'class="chart-line" d="M([\d.-]+) ([\d.-]+)V', svg)
        self.assertIn((cx, bottom), [(float(a), float(b)) for a, b in stems])
        # Every bar reaches a child's drop: none hangs in the air.
        drops = {float(x) for x, _ in re.findall(r'class="chart-line" d="M([\d.-]+) ([\d.-]+)V', svg)}
        for x1, x2 in re.findall(r'class="chart-line" d="M([\d.-]+) [\d.-]+H([\d.-]+)"', svg):
            self.assertTrue({float(x1), float(x2)} & drops, (x1, x2))
        # No line runs through a box, at any width (the paper's too), so no
        # child seems to hang from a brother.
        page = self._page(TwoMarriagesTests.HAROLD)
        for width in (350, 680, 900, 1200):
            for step in (True, False):
                svg = draw(page, 'hourglass', step=step, width=width)['svg']
                boxes = [tuple(map(float, b)) for b in re.findall(
                    r'<rect x="([\d.-]+)" y="([\d.-]+)" width="(\d+)" height="(\d+)"', svg)]
                for x, y1, y2 in re.findall(r'class="chart-line[^"]*" d="M([\d.-]+) ([\d.-]+)V([\d.-]+)"', svg):
                    x, y1, y2 = float(x), float(y1), float(y2)
                    for bx, by, bw, bh in boxes:
                        crosses = bx < x < bx + bw and min(y1, y2) < by + 1 and max(y1, y2) > by + bh - 1
                        self.assertFalse(crosses, (width, step, x, y1, y2, bx, by))

    @unittest.skipUnless(HAS_NODE, 'node is not installed')
    def test_years_read_the_same_in_every_view(self):
        TwoMarriagesTests._family(self)
        self._seed_person('p-0100000000', 'Ida Father', surname='Castle')
        self._parent(TwoMarriagesTests.IDA, 'p-0100000000')
        TwoMarriagesTests._dated(self, 'p-0100000000', 'birth', '1850')
        TwoMarriagesTests._dated(self, 'p-0100000000', 'death', '1920')
        self._run(linked=False)
        page = self._page(TwoMarriagesTests.IDA)
        self.assertIn('1850 to 1920', draw(page, 'ancestors')['svg'])
        self.assertIn('1850 to 1920', flat_hourglass(tree_data(page)['hourglass']))
        self.assertNotIn('1850–1920', draw(page, 'ancestors')['svg'])

    @unittest.skipUnless(HAS_NODE, 'node is not installed')
    def test_the_shade_box_says_what_it_shades(self):
        got = json.loads(subprocess.run(
            ['node', '-e', 'const C = require(process.argv[1]);'
             'process.stdout.write(JSON.stringify(["fan", "pedigree", "descendants"].map(C.shadeWords)))',
             str(CHARTS_JS)], capture_output=True, text=True).stdout)
        self.assertEqual(got, ['Shade men and women'] * 3)
        html = (ROOT / 'tools' / 'templates' / 'charts.html').read_text(encoding='utf-8')
        self.assertIn('<span data-chart-shade-label>Shade men and women</span>', html)
        # The key is on screen under the chart, not only on the printed sheet.
        self.assertIn('<p class="note chart-key" data-chart-key hidden></p>', html)
        js = CHARTS_JS.read_text(encoding='utf-8')
        self.assertIn("key.textContent = legend(", js)

    def _paper(self, pid, view='hourglass'):
        """{'svg', 'note', 'scale'} of the view drawn for the paper, or None."""
        script = ('const C = require(process.argv[1]); const cfg = JSON.parse(process.argv[2]);'
                  'const d = C.paperView(cfg, process.argv[3], true);'
                  'process.stdout.write(JSON.stringify(d && {svg: d.svg, note: d.note || "",'
                  ' scale: C.printScale(+/viewBox="0 0 ([\\d.]+) /.exec(d.svg)[1])}));')
        data = _DATA.search(self._page(pid)).group(1)
        r = subprocess.run(['node', '-e', script, str(CHARTS_JS), data, view],
                           capture_output=True, text=True, encoding='utf-8')
        if r.returncode:
            raise AssertionError(r.stderr)
        return json.loads(r.stdout)

    @unittest.skipUnless(HAS_NODE, 'node is not installed')
    def test_paper_says_when_the_step_family_is_left_off(self):
        TwoMarriagesTests._family(self)
        self._run(linked=False)
        self.assertEqual(self._paper(TwoMarriagesTests.IDA)['note'], 'Step-family left off to fit the page.')
        self.assertEqual(self._paper(TwoMarriagesTests.HAROLD)['note'], 'Step-family left off to fit the page.')
        # A family that fits says nothing.
        self.assertEqual(self._paper(TwoMarriagesTests.CARL)['note'], '')
        js = CHARTS_JS.read_text(encoding='utf-8')
        tree = js[js.index('function personTree'):]
        self.assertIn('drawn.note', tree)

    @unittest.skipUnless(HAS_NODE, 'node is not installed')
    def test_each_family_is_read_together(self):
        # Row by row, Susan (Harold's, on the second row) was read after
        # Joan and the Penroses. Each marriage's family is read together.
        TwoMarriagesTests._family(self)
        self._run(linked=False)
        T = TwoMarriagesTests
        page = self._page(T.HAROLD)
        for width in (350, 900, 1200):
            svg = draw(page, 'hourglass', width=width)['svg']
            got = re.findall(r'aria-label="([A-Z][a-z]+(?: Ann)? [A-Z][a-z]+)[,"]', svg)
            self.assertEqual(got[:2], ['Ida Castle', 'Joan Lindqvist'], width)
            self.assertEqual(set(got[2:5]), {'Terry Lindqvist', 'Carl Lindqvist', 'Susan Lindqvist'}, width)
            self.assertEqual(got[5], 'Arthur Penrose', width)
            self.assertEqual(set(got[6:]), {'Paul Penrose', 'Mary Ann Penrose', 'James Penrose'}, width)
            self.assertLess(svg.index('aria-current="page"'), svg.index('aria-label="Ida Castle'))

    def _two_big_marriages(self):
        self._louisa()
        for pid, name, parents in (('p-4444444445', 'Clara Pryor', ('p-1111111111', 'p-2222222222')),
                                   ('p-4444444446', 'Hugh Pryor', ('p-1111111111', 'p-2222222222')),
                                   ('p-5555555556', 'Ruth Hartley', ('p-1111111111', 'p-3333333333')),
                                   ('p-5555555557', 'Owen Hartley', ('p-1111111111', 'p-3333333333'))):
            self._seed_person(pid, name, surname=name.split()[1])
            for par in parents:
                self._parent(pid, par)

    @unittest.skipUnless(HAS_NODE, 'node is not installed')
    def test_two_big_marriages_print_as_a_drawing_with_one_marriage_a_row(self):
        # Married twice with children in each: the hourglass is too wide for
        # the paper even without the step-family. Each marriage on its own
        # row is narrow enough, so a drawing prints, not the plain list.
        self._two_big_marriages()
        self._run(linked=False)
        got = self._paper('p-1111111111')
        self.assertIsNotNone(got)
        self.assertGreaterEqual(got['scale'], 0.8)
        self.assertIn('chart-stacked', got['svg'])
        for name in ('Edwin Pryor', 'Calvin Hartley', 'Nora Pryor', 'Clara Pryor', 'Hugh Pryor',
                     'Ada Hartley', 'Ruth Hartley', 'Owen Hartley', 'Abel Denton'):
            self.assertIn(f'aria-label="{name}', got['svg'])
        self.assertEqual(got['note'], 'Step-family left off to fit the page.')
        # Each family read together, the first marriage first.
        svg = got['svg']
        at = {n: svg.index(f'aria-label="{n}') for n in
              ('Abel Denton', 'Edwin Pryor', 'Nora Pryor', 'Clara Pryor', 'Hugh Pryor',
               'Calvin Hartley', 'Ada Hartley', 'Ruth Hartley', 'Owen Hartley')}
        self.assertLess(at['Abel Denton'], at['Edwin Pryor'])
        self.assertLess(at['Edwin Pryor'], min(at['Nora Pryor'], at['Clara Pryor'], at['Hugh Pryor']))
        self.assertLess(max(at['Nora Pryor'], at['Clara Pryor'], at['Hugh Pryor']), at['Calvin Hartley'])
        self.assertLess(at['Calvin Hartley'], min(at['Ada Hartley'], at['Ruth Hartley'], at['Owen Hartley']))
        # No line through a box.
        boxes = [tuple(map(float, b)) for b in re.findall(
            r'<rect x="([\d.-]+)" y="([\d.-]+)" width="(\d+)" height="(\d+)"', svg)]
        for x, y1, y2 in re.findall(r'class="chart-line[^"]*" d="M([\d.-]+) ([\d.-]+)V([\d.-]+)"', svg):
            x, y1, y2 = float(x), float(y1), float(y2)
            for bx, by, bw, bh in boxes:
                self.assertFalse(bx < x < bx + bw and min(y1, y2) < by + 1 and max(y1, y2) > by + bh - 1,
                                 (x, y1, y2, bx, by))


# The worked example's people, for the fixtures borrowed above.
for _name in [n for n in vars(TwoMarriagesTests) if n.isupper()]:
    setattr(WhileTheTreeLoadsTests, _name, getattr(TwoMarriagesTests, _name))


if __name__ == '__main__':
    unittest.main()


class CouplesInOrderTests(unittest.TestCase):
    """The research links take the first husband or wife (tools/site.py)."""

    def _row(self, other, start, open_=False, date_max=None, claim='c-1'):
        return {'other_id': other, 'date_start': start, 'open': open_,
                'date_max': date_max, 'claim_id': claim}

    def test_an_open_first_marriage_stays_ahead_of_a_dated_second(self):
        from test_site import site
        rows = [self._row('p-second', '1920-01-01', claim='c-2'),
                self._row('p-first', '0001-01-01', True, '1914-12-31', 'c-1')]
        self.assertEqual([r['other_id'] for r in site._couples_in_order(rows)],
                         ['p-first', 'p-second'])

    def test_within_a_couple_the_dated_record_is_the_one_used(self):
        from test_site import site
        rows = [self._row('p-first', '0001-01-01', True, '1914-12-31', 'c-0'),
                self._row('p-first', '1913-07-30', claim='c-1'),
                self._row('p-second', '1920-01-01', claim='c-2'),
                self._row('p-none', '', claim='c-3')]
        got = site._couples_in_order(rows)
        self.assertEqual([r['other_id'] for r in got], ['p-first', 'p-second', 'p-none'])
        self.assertEqual(got[0]['claim_id'], 'c-1')

    def test_an_undated_mention_never_speaks_for_a_couple_with_a_dated_wedding(self):
        from test_site import site
        rows = [self._row('p-first', '', claim='c-0'),
                self._row('p-first', '1913-07-30', claim='c-1'),
                self._row('p-second', '1920-01-01', claim='c-2')]
        got = site._couples_in_order(rows)
        self.assertEqual([r['other_id'] for r in got], ['p-first', 'p-second'])
        self.assertEqual(got[0]['claim_id'], 'c-1')
