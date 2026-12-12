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
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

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
        self.assertEqual(lazy[0], ('fha-charts.js', '.family-tree, .swarm, .person-map'))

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
        self.assertNotIn('class="section section-family family-tree"', page)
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
        self.assertEqual(len(re.findall(r'class="chart-marriage[ "]', svg)), 5)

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
        # Three husbands: the label on the third marriage sits between
        # husbands two and three, so it names whose marriage it is.
        self._family()
        self._seed_person('p-1300000000', 'Otto Brandt', surname='Brandt')
        self._spouses(self.IDA, 'p-1300000000', '1955-01-01')
        self._run(linked=False)
        hour = self._hour(self.IDA)
        self.assertIn('married 1902, first marriage', hour)
        self.assertIn('married 1917, her second marriage', hour)
        self.assertIn('married 1955, her third marriage', hour)
        self.assertLess(hour.index('Harold Lindqvist'), hour.index('her third marriage'))
        self.assertLess(hour.index('her third marriage'), hour.index('Otto Brandt'))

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
        self.assertIn('Pale blue boxes', hour)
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
        # The drawing fits 2, 4, 5 and 6 children across in the four bands
        # of screen width (the tree's box on a phone, from 48rem, from 57rem
        # and from 68.125rem, where the sheet stops growing at 1052px).
        for pid in pids:
            page = self._page(pid)
            m = re.search(r'--ptree-h-phone: (\d+)px; --ptree-h-mid: (\d+)px; '
                          r'--ptree-h-wide: (\d+)px; --ptree-h-widest: (\d+)px', page)
            self.assertIsNotNone(m, pid)
            for width, want in ((350, m.group(1)), (700, m.group(2)), (900, m.group(3)), (1052, m.group(4))):
                svg = draw(page, 'hourglass', width=width)['svg']
                self.assertEqual(re.search(r' height="(\d+)"', svg).group(1), want, (pid, width))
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
        self.assertIn('min-height: calc(var(--ptree-h-phone, 0px)', css)
        for width, var in (('48rem', 'mid'), ('57rem', 'wide'), ('68.125rem', 'widest')):
            self.assertRegex(css, r'@media \(min-width: ' + re.escape(width) +
                             r'\) \{\s*\.ptree-body \{ min-height: calc\(var\(--ptree-h-' + var + r',')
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
        self.assertEqual(len(re.findall(r'free\(\); render\(\)', tree)), 3)   # view, step-family, resize
        # A desktop's sideways scrollbar under a drawing wider than its box
        # takes its height out of the box's padding, not out of the page.
        self.assertIn('var bar = body.offsetHeight - body.clientHeight;', tree)
        self.assertIn("body.style.paddingTop = body.style.paddingBottom = '';", tree)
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
        self.assertIn('paperView(cfg, view, step)', tree)
        self.assertIn('body.innerHTML = plain;', tree)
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
        self.assertIn("key.textContent = lines[1]", js)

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
