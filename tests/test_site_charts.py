"""test_site_charts.py - the Charts page (#612, TOOLING §12 "Charts page").

charts.html offers a fan, a pedigree and descendants starting from anyone,
drawn in the browser by vendor/fha-charts.js from one data file,
data/chart-data.js. That file is the shared site's family after its privacy
rules: a living or unknown adult is a "Private" card under a placeholder key
with nothing else, and a living child, a restricted or by-request person, or
a tie only a sealed record backs is not in it at all (SPEC §21). The drawing
functions run in node where node is installed.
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

from test_site import _Base, site  # noqa: E402

CHARTS_JS = Path(__file__).resolve().parent.parent / 'tools' / 'templates' / 'vendor' / 'fha-charts.js'
HAS_NODE = shutil.which('node') is not None


def _node(script: str, data: dict) -> object:
    """Run `script` in node with fha-charts.js as `C` and the chart data as
    `data`; the script writes its answer with `out(value)`."""
    prelude = ("const C = require(process.argv[1]); const data = JSON.parse(process.argv[2]);"
               "const out = v => process.stdout.write(JSON.stringify(v));")
    r = subprocess.run(['node', '-e', prelude + script, str(CHARTS_JS), json.dumps(data)],
                       capture_output=True, text=True, encoding='utf-8')
    if r.returncode:
        raise AssertionError(r.stderr)
    return json.loads(r.stdout)


class _ChartsBase(_Base):

    def _spouses(self, a, b, date=None, claim_id='c-rrrrrrrrrr'):
        for x, y in ((a, b), (b, a)):
            self.conn.execute(
                'INSERT INTO relationships(person_id, rel, other_id, claim_id, date_start) '
                'VALUES (?,?,?,?,?)', (x, 'spouse', y, claim_id, date))

    def _parent(self, child, parent, claim_id='c-rrrrrrrrrr'):
        self._seed_rel(child, 'parent', parent, claim_id=claim_id)
        self._seed_rel(parent, 'child', child, claim_id=claim_id)

    def _data(self) -> dict:
        text = self._read('data/chart-data.js')
        self.assertTrue(text.startswith('window.FHA_CHART = '))
        return json.loads(text[len('window.FHA_CHART = '):].rstrip().rstrip(';'))

    def _born(self, pid, date):
        sid, cid = 's-' + pid[2:], 'c-' + pid[2:]
        self._seed_source(sid, 'Birth', source_type='vital-record')
        self._seed_claim(cid, sid, 'birth', 'Born', date_edtf=date, persons=(pid,),
                         roles={pid: 'child'})

    def _family(self):
        """Thomas and Margaret, their son Calvin; Calvin's living wife and a
        living grown son with a living daughter of his own; a living little
        girl; a by-request brother; Thomas's parents."""
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley', surname='Hartley')
        self._seed_person('p-bbbbbbbbbb', 'Margaret Cole', surname='Cole', sex='F')
        self._seed_person('p-cccccccccc', 'Calvin Hartley', surname='Hartley')
        self._seed_person('p-dddddddddd', 'Living Wife', surname='Webb', sex='F', living='true')
        self._seed_person('p-eeeeeeeeee', 'Living Grown Son', surname='Hartley', living='true')
        self._seed_person('p-ffffffffff', 'Living Granddaughter', surname='Hartley', sex='F',
                          living='true')
        self._seed_person('p-gggggggggg', 'Living Little Girl', surname='Hartley', sex='F',
                          living='true')
        self._seed_person('p-hhhhhhhhhh', 'Hidden Brother', surname='Hartley',
                          frontmatter_extra='restricted: by-request')
        self._seed_person('p-jjjjjjjjjj', 'Caleb Hartley', surname='Hartley')
        self._seed_person('p-kkkkkkkkkk', 'Chastina Reed', surname='Reed', sex='F')
        self._spouses('p-aaaaaaaaaa', 'p-bbbbbbbbbb', '1871-02-15')
        self._spouses('p-cccccccccc', 'p-dddddddddd', '1970-06-01')
        for kid, parents in (('p-cccccccccc', ('p-aaaaaaaaaa', 'p-bbbbbbbbbb')),
                             ('p-hhhhhhhhhh', ('p-aaaaaaaaaa', 'p-bbbbbbbbbb')),
                             ('p-eeeeeeeeee', ('p-cccccccccc', 'p-dddddddddd')),
                             ('p-gggggggggg', ('p-cccccccccc',)),
                             ('p-ffffffffff', ('p-eeeeeeeeee',)),
                             ('p-aaaaaaaaaa', ('p-jjjjjjjjjj', 'p-kkkkkkkkkk'))):
            for par in parents:
                self._parent(kid, par)
        self._born('p-dddddddddd', '1945')
        self._born('p-gggggggggg', '2019')
        self._born('p-ffffffffff', '1990')


class ChartsPageTests(_ChartsBase):

    def test_page_offers_three_charts_and_the_menu_links_it(self):
        self._family()
        self._run(linked=False)
        page = self._read('charts.html')
        for word in ('>Fan<', '>Pedigree<', '>Descendants<', 'Start from', 'Generations',
                     'Show unknown ancestors', 'Shade men and women', 'Preview the page',
                     'Print the chart', '>Save PDF<', 'Save SVG', '>Options<', '>Print or save<'):
            self.assertIn(word, page)
        self.assertIn('<script src="data/chart-data.js"></script>', page)
        for name in ('fha-frame.js', 'fha-charts.js'):
            self.assertIn(f'<script src="vendor/{name}"></script>', page)
            self.assertTrue((self.out_dir / 'vendor' / name).is_file())
        self.assertIn('href="./charts.html"', self._read('index.html'))
        # Paper sizes are a choice the print stylesheet reads.
        for paper in ('letter', 'a4', 'tabloid', 'a3'):
            self.assertIn(f'value="{paper}"', page)

    def test_without_script_the_page_shows_the_start_persons_fan(self):
        self._family()
        self._run(linked=False)
        page = self._read('charts.html')
        self.assertIn('fan-chart', page)
        self.assertIn('Caleb Hartley', page)
        self.assertIn('Ancestors of Thomas Hartley', page)

    def test_person_page_links_to_the_charts_page_on_that_person(self):
        self._family()
        self._run(linked=False)
        page = self._read('persons/p-cccccccccc.html')
        self.assertIn('href="../charts.html#start=p-cccccccccc"', page)

    def test_no_charts_page_without_anyone_to_chart(self):
        self._seed_person('p-aaaaaaaaaa', 'Only Living', surname='Bell', living='true')
        self._run(linked=False)
        self.assertFalse((self.out_dir / 'charts.html').exists())
        self.assertNotIn('charts.html', self._read('index.html'))

    def test_a_rebuild_names_charts_html_once(self):
        # The stale-file list (`_reset_targets`), which `--dry-run` reports,
        # names each output once.
        self._family()
        self._run(linked=False)
        conn = site.open_index_db(self.archive_root, site._REQUIRED_TABLES, strict=False)
        try:
            builder = site._SiteBuilder(conn, self.archive_root,
                                        site.load_fha_yaml(self.archive_root, strict=False),
                                        self.out_dir, linked=False)
            targets = builder._reset_targets()
            self.assertEqual(len(targets), len(set(targets)))
            self.assertEqual(builder.reset_preview().count('charts.html'), 1)
        finally:
            conn.close()

    def test_hide_living_option_only_on_the_private_preview(self):
        self._family()
        self._run(linked=False)
        self.assertNotIn('Hide living people', self._read('charts.html'))
        self.assertFalse(self._data()['living_option'])
        self._run(linked=True)
        self.assertIn('Hide living people', self._read('charts.html'))
        data = self._data()
        self.assertTrue(data['living_option'])
        # Everyone is named in the preview; the living are marked so the
        # option can hide them.
        self.assertEqual(data['people']['p-dddddddddd']['n'], 'Living Wife')
        self.assertEqual(data['people']['p-dddddddddd']['l'], 1)
        self.assertNotIn('l', data['people']['p-aaaaaaaaaa'])


class ChartDataPrivacyTests(_ChartsBase):
    """Nothing the shared build withholds reaches data/chart-data.js."""

    def test_living_and_restricted_people_leave_no_trace(self):
        self._family()
        self._run(linked=False)
        text = self._read('data/chart-data.js')
        for leak in ('Living Wife', 'Living Grown Son', 'Living Granddaughter',
                     'Living Little Girl', 'Hidden Brother', 'Webb', '1945', '1970', '1990',
                     '2019', 'p-dddddddddd', 'p-eeeeeeeeee', 'p-ffffffffff', 'p-gggggggggg',
                     'p-hhhhhhhhhh'):
            self.assertNotIn(leak, text)
        data = self._data()
        private = {k: v for k, v in data['people'].items() if v.get('pv')}
        # Calvin's wife and grown son are Private cards and nothing else; the
        # granddaughter (reached only through a Private card), the little
        # girl and the by-request brother are not in the file at all.
        self.assertEqual(len(private), 2)
        for key, card in private.items():
            self.assertRegex(key, r'^x\d+$')
            self.assertFalse(set(card) - {'pv', 'p', 'sp'})
        calvin = data['people']['p-cccccccccc']
        self.assertEqual(sorted(s[0] for s in calvin['sp']), sorted(
            k for k, v in private.items() if any(s[0] == 'p-cccccccccc' for s in v.get('sp', []))))
        # The marriage to a Private card gives no year.
        self.assertTrue(all(s[1] == '' for s in calvin['sp']))
        thomas = data['people']['p-aaaaaaaaaa']
        self.assertEqual(thomas['sp'], [['p-bbbbbbbbbb', '1871']])
        self.assertEqual(thomas['u'], 'persons/p-aaaaaaaaaa.html')

    def test_a_tie_only_a_sealed_record_backs_is_not_drawn(self):
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley', surname='Hartley')
        self._seed_person('p-bbbbbbbbbb', 'Sealed Father', surname='Hartley')
        self._seed_source('s-1111111111', 'Sealed adoption file', source_type='court',
                          restricted=1)
        self._seed_claim('c-1111111111', 's-1111111111', 'relationship', 'Father',
                         persons=('p-aaaaaaaaaa', 'p-bbbbbbbbbb'),
                         roles={'p-aaaaaaaaaa': 'child', 'p-bbbbbbbbbb': 'parent'})
        self._parent('p-aaaaaaaaaa', 'p-bbbbbbbbbb', claim_id='c-1111111111')
        self._run(linked=False)
        data = self._data()
        self.assertNotIn('p', data['people']['p-aaaaaaaaaa'])
        # He has a page of his own, so he is in the file, with no line to Thomas.
        self.assertNotIn('p', data['people']['p-bbbbbbbbbb'])
        self.assertNotIn('sp', data['people']['p-bbbbbbbbbb'])

    def test_ancestors_behind_a_private_parent_still_draw(self):
        self._seed_person('p-aaaaaaaaaa', 'Dead Child', surname='Bell')
        self._seed_person('p-bbbbbbbbbb', 'Living Father', surname='Bell', living='unknown')
        self._seed_person('p-cccccccccc', 'Old Grandfather', surname='Bell')
        self._parent('p-aaaaaaaaaa', 'p-bbbbbbbbbb')
        self._parent('p-bbbbbbbbbb', 'p-cccccccccc')
        self._run(linked=False)
        data = self._data()
        self.assertNotIn('Living Father', self._read('data/chart-data.js'))
        father = data['people']['p-aaaaaaaaaa']['p'][0][0]
        self.assertTrue(data['people'][father]['pv'])
        self.assertEqual(data['people'][father]['p'][0][0], 'p-cccccccccc')

    def test_a_dead_grandson_hangs_under_his_living_mother(self):
        # Pat is living with a recorded child, so an adult: a Private card, with
        # her dead son Carl under her. Kim is living with no birth and no child
        # recorded, so may be a child: not in the file.
        people = {'p-aaaaaaaaaa': ('Gus Hartley', 'false'), 'p-bbbbbbbbbb': ('Pat Hartley', 'true'),
                  'p-cccccccccc': ('Carl Webb', 'false'), 'p-dddddddddd': ('Umberto Hartley', 'false'),
                  'p-eeeeeeeeee': ('Kim Hartley', 'true')}
        for pid, (name, living) in people.items():
            self._seed_person(pid, name, surname=name.split()[-1], living=living)
        for child, parent in (('p-bbbbbbbbbb', 'p-aaaaaaaaaa'), ('p-cccccccccc', 'p-bbbbbbbbbb'),
                              ('p-dddddddddd', 'p-aaaaaaaaaa'), ('p-eeeeeeeeee', 'p-dddddddddd')):
            self._parent(child, parent)
        self._run(linked=False)
        data = self._data()['people']
        self.assertEqual(set(data), {'p-aaaaaaaaaa', 'p-cccccccccc', 'p-dddddddddd', 'x1'})
        self.assertEqual(data['x1'], {'pv': 1, 'p': [['p-aaaaaaaaaa', '', '']]})
        self.assertEqual([t[0] for t in data['p-cccccccccc']['p']], ['x1'])
        # A link goes only to a page that is there.
        for person in data.values():
            if person.get('u'):
                self.assertTrue((self.out_dir / person['u']).is_file(), person['u'])

    def _written(self):
        """(name, text) of each page and data file the build wrote from the
        records (the scripts in vendor/ are the same on every site)."""
        for path in sorted(self.out_dir.rglob('*')):
            if path.suffix in ('.html', '.json', '.js') and path.parent.name != 'vendor':
                yield path.name, path.read_text(encoding='utf-8')

    def _two_records(self):
        self._seed_person('p-aaaaaaaaaa', 'Pat Hartley', surname='Hartley', sex='F')
        self._seed_person('p-bbbbbbbbbb', 'Gus Hartley', surname='Hartley')
        self._seed_source('s-1111111111', 'Family record', source_type='interview')
        self._seed_source('s-2222222222', 'Sealed record', source_type='vital-record', restricted=1)

    def _tie(self, n, child, parent, confidence='high', *, source='s-1111111111', subtype=None):
        cid = f'c-{n:010d}'
        self._seed_claim(cid, source, 'relationship', 'Parent', confidence=confidence,
                         subtype=subtype, persons=(child, parent),
                         roles={child: 'child', parent: 'parent'})
        self._parent(child, parent, claim_id=cid)
        return cid

    def test_a_sealed_certificate_does_not_lift_a_family_story(self):
        # A family story on the shared record, a certificate in a sealed one.
        # A firm line on the shared site would say that better proof exists.
        self._two_records()
        self._tie(1, 'p-aaaaaaaaaa', 'p-bbbbbbbbbb', 'low')
        self._tie(2, 'p-aaaaaaaaaa', 'p-bbbbbbbbbb', 'high', source='s-2222222222')
        for linked, mark in ((False, 'w'), (True, '')):
            self._run(linked=linked)
            self.assertEqual(self._data()['people']['p-aaaaaaaaaa']['p'],
                             [['p-bbbbbbbbbb', '', mark]], linked)

    def test_a_census_naming_both_does_not_draw_a_sealed_tie(self):
        # That Pat is Sam's mother is in a sealed record only. A shared census
        # line names the two of them, and says nothing about whose child he is.
        for living in ('false', 'true'):
            with self.subTest(living=living):
                self.tearDown()
                self.setUp()
                self._two_records()
                self.conn.execute("UPDATE persons SET living = ? WHERE id = 'p-aaaaaaaaaa'", (living,))
                self._born('p-aaaaaaaaaa', '1961')
                self._seed_person('p-cccccccccc', 'Sam Webb', surname='Webb')
                self._tie(1, 'p-aaaaaaaaaa', 'p-bbbbbbbbbb')
                sealed = self._tie(2, 'p-cccccccccc', 'p-aaaaaaaaaa', source='s-2222222222')
                self._seed_source('s-3333333333', '1990 census')
                self._seed_claim('c-3333333333', 's-3333333333', 'residence', 'Lived at 4 Elm St',
                                 persons=('p-aaaaaaaaaa', 'p-cccccccccc'))
                self._run(linked=False)
                self.assertNotIn('p', self._data()['people']['p-cccccccccc'])
                for name, text in self._written():
                    self.assertNotIn(sealed, text, name)

    def test_a_tie_to_a_private_card_says_nothing_about_its_proof(self):
        # Every tie is a family story. Umberto's own fades. Pat is living, so
        # neither her tie to Gus nor her dead son Carl's tie to her does: a
        # faded line would tell a visitor that her parentage rests on a story.
        self._two_records()
        self.conn.execute("UPDATE persons SET living = 'true' WHERE id = 'p-aaaaaaaaaa'")
        self._seed_person('p-cccccccccc', 'Carl Webb', surname='Webb')
        self._seed_person('p-dddddddddd', 'Umberto Hartley', surname='Hartley')
        self._tie(1, 'p-aaaaaaaaaa', 'p-bbbbbbbbbb', 'low')
        self._tie(2, 'p-cccccccccc', 'p-aaaaaaaaaa', 'low')
        self._tie(3, 'p-dddddddddd', 'p-bbbbbbbbbb', 'low')
        self._run(linked=False)
        data = self._data()['people']
        self.assertEqual(data['p-dddddddddd']['p'], [['p-bbbbbbbbbb', '', 'w']])
        self.assertEqual(data['x1']['p'], [['p-bbbbbbbbbb', '', '']])
        self.assertEqual([t[:3] for t in data['p-cccccccccc']['p']], [['x1', '', '']])

    def test_withheld_mothers_and_a_sealed_marriage_leave_no_trace(self):
        # Tom has a son by one restricted woman and a daughter by another, and
        # married Cleo, the daughter's stepmother, in a sealed record.
        self._seed_person('p-aaaaaaaaaa', 'Tom Webb', surname='Webb')
        for pid, name in (('p-bbbbbbbbbb', 'Ann Secret'), ('p-cccccccccc', 'Bea Hidden')):
            self._seed_person(pid, name, surname=name.split()[-1], sex='F',
                              frontmatter_extra='restricted: true')
        self._seed_person('p-dddddddddd', 'Sam Webb', surname='Webb')
        self._seed_person('p-eeeeeeeeee', 'Sue Webb', surname='Webb', sex='F')
        self._seed_person('p-ffffffffff', 'Cleo Ford', surname='Ford', sex='F')
        self._seed_source('s-1111111111', 'Family record', source_type='vital-record')
        self._seed_source('s-2222222222', 'Sealed record', source_type='vital-record', restricted=1)
        self._seed_source('s-3333333333', 'Birth record', source_type='vital-record')
        self._tie(1, 'p-dddddddddd', 'p-aaaaaaaaaa')
        self._tie(2, 'p-dddddddddd', 'p-bbbbbbbbbb', source='s-3333333333')
        self._tie(3, 'p-eeeeeeeeee', 'p-aaaaaaaaaa')
        self._tie(4, 'p-eeeeeeeeee', 'p-cccccccccc', source='s-3333333333')
        self._tie(5, 'p-eeeeeeeeee', 'p-ffffffffff', subtype='step')
        self._seed_claim('c-6666666666', 's-2222222222', 'marriage', 'Married', date_edtf='1950',
                         persons=('p-aaaaaaaaaa', 'p-ffffffffff'),
                         roles={'p-aaaaaaaaaa': 'spouse', 'p-ffffffffff': 'spouse'})
        self._spouses('p-aaaaaaaaaa', 'p-ffffffffff', '1950-01-01', claim_id='c-6666666666')
        self._run(linked=False)
        data = self._data()['people']
        # Each child sits under Tom, with no hint of a mother held back.
        self.assertEqual(data['p-dddddddddd']['p'], [['p-aaaaaaaaaa', '', '']])
        self.assertEqual(data['p-eeeeeeeeee']['p'],
                         [['p-aaaaaaaaaa', '', ''], ['p-ffffffffff', 'step', '']])
        self.assertFalse([k for k, v in data.items() if v.get('sp') or v.get('pv')])
        for name, text in self._written():
            for word in ('p-bbbbbbbbbb', 'p-cccccccccc', 'c-6666666666', '1950'):
                self.assertNotIn(word, text, f'{word} in {name}')

    def test_a_private_cards_own_living_family_stays_out(self):
        # A living adult's living wife and living children are not drawn
        # through them, even as Private cards.
        self._seed_person('p-aaaaaaaaaa', 'Dead Mother', surname='Bell', sex='F')
        self._seed_person('p-bbbbbbbbbb', 'Living Son', surname='Bell', living='true')
        self._seed_person('p-cccccccccc', 'His Living Wife', surname='Bell', sex='F',
                          living='true')
        self._seed_person('p-dddddddddd', 'His Living Son', surname='Bell', living='true')
        self._parent('p-bbbbbbbbbb', 'p-aaaaaaaaaa')
        self._spouses('p-bbbbbbbbbb', 'p-cccccccccc')
        self._parent('p-dddddddddd', 'p-bbbbbbbbbb')
        self._parent('p-dddddddddd', 'p-cccccccccc')
        self._born('p-cccccccccc', '1950')
        self._born('p-dddddddddd', '1975')
        self._run(linked=False)
        data = self._data()
        self.assertEqual(sum(1 for v in data['people'].values() if v.get('pv')), 1)

    def test_the_chart_never_opens_on_a_living_home_person(self):
        self._family()
        self._run(linked=False)
        start = self._data()['start']
        self.assertTrue(start.startswith('p-'))
        self.assertNotIn(start, ('p-dddddddddd', 'p-eeeeeeeeee'))

    def test_a_living_persons_adoption_is_not_in_the_file(self):
        # A living adult adopted by a dead father: the card is Private, and
        # how they came into the family stays home too.
        self._seed_person('p-aaaaaaaaaa', 'Dead Father', surname='Bell')
        self._seed_person('p-bbbbbbbbbb', 'Living Adoptee', surname='Bell', living='true')
        self._seed_person('p-cccccccccc', 'Dead Grandson', surname='Bell')
        self._seed_source('s-1111111111', 'Adoption decree', source_type='court')
        self._seed_claim('c-1111111111', 's-1111111111', 'relationship', 'Adopted',
                         subtype='adoptive', persons=('p-bbbbbbbbbb', 'p-aaaaaaaaaa'),
                         roles={'p-bbbbbbbbbb': 'child', 'p-aaaaaaaaaa': 'parent'})
        self._parent('p-bbbbbbbbbb', 'p-aaaaaaaaaa', claim_id='c-1111111111')
        self._parent('p-cccccccccc', 'p-bbbbbbbbbb')
        self._born('p-bbbbbbbbbb', '1950')
        self._run(linked=False)
        text = self._read('data/chart-data.js')
        self.assertNotIn('adoptive', text)
        data = self._data()
        private = next(k for k, v in data['people'].items() if v.get('pv'))
        # No tie from the Private card to an adoptive parent at all.
        self.assertNotIn('p', data['people'][private])

    def test_two_private_cards_are_never_shown_married(self):
        # Two living adults, each the parent of a different dead child, who
        # married each other: the file must not say the two are a couple.
        self._seed_person('p-aaaaaaaaaa', 'Dead Son', surname='Bell')
        self._seed_person('p-bbbbbbbbbb', 'Dead Daughter', surname='Webb', sex='F')
        self._seed_person('p-cccccccccc', 'Living Father', surname='Bell', living='true')
        self._seed_person('p-dddddddddd', 'Living Mother', surname='Webb', sex='F',
                          living='true')
        self._parent('p-aaaaaaaaaa', 'p-cccccccccc')
        self._parent('p-bbbbbbbbbb', 'p-dddddddddd')
        self._spouses('p-cccccccccc', 'p-dddddddddd', '1990-01-01')
        self._run(linked=False)
        data = self._data()
        private = [k for k, v in data['people'].items() if v.get('pv')]
        self.assertEqual(len(private), 2)
        for k in private:
            self.assertNotIn('sp', data['people'][k])

    def test_a_weak_tie_is_marked(self):
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley', surname='Hartley')
        self._seed_person('p-bbbbbbbbbb', 'Story Father', surname='Hartley')
        self._seed_source('s-1111111111', 'Family story', source_type='interview')
        self._seed_claim('c-1111111111', 's-1111111111', 'relationship', 'Father',
                         confidence='low', persons=('p-aaaaaaaaaa', 'p-bbbbbbbbbb'),
                         roles={'p-aaaaaaaaaa': 'child', 'p-bbbbbbbbbb': 'parent'})
        self._parent('p-aaaaaaaaaa', 'p-bbbbbbbbbb', claim_id='c-1111111111')
        self._run(linked=False)
        self.assertEqual(self._data()['people']['p-aaaaaaaaaa']['p'],
                         [['p-bbbbbbbbbb', '', 'w']])


class ChartReviewFixTests(_ChartsBase):
    """Review round on #645: guesses stay guesses, marriage years keep
    their meaning, and a Private parent keeps her place in the pedigree."""

    def _guess(self, kind, to, subtype=None):
        extra = f'    subtype: {subtype}\n' if subtype else ''
        return (f'relationships:\n  - type: {kind}\n    to: "[[{to}]]"\n'
                f'{extra}    status: hypothesis')

    def test_a_guessed_marriage_is_marked_a_guess(self):
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley', surname='Hartley',
                          frontmatter_extra=self._guess('spouse', 'p-bbbbbbbbbb'))
        self._seed_person('p-bbbbbbbbbb', 'Maybe Wife', surname='Cole', sex='F')
        self._run(linked=True, workbench=True)
        data = self._data()
        self.assertEqual(data['people']['p-aaaaaaaaaa']['sp'], [['p-bbbbbbbbbb', '', 'h']])
        if HAS_NODE:
            res = _node("""
                const s = C.initialState(data, '#start=p-aaaaaaaaaa&type=descendants');
                const d = C.draw(data, s);
                out([d.svg, C.legend(d.marks, s)]);""", data)
            self.assertRegex(res[0], r'chart-spouse chart-guess[^>]*aria-label="Maybe Wife"')
            self.assertIn('class="chart-marriage chart-line-guess"', res[0])
            self.assertIn('unsourced guess', res[1])

    def test_a_guessed_step_parent_keeps_its_nature(self):
        self._seed_person('p-aaaaaaaaaa', 'Warren Hartley', surname='Hartley',
                          frontmatter_extra=self._guess('parent', 'p-bbbbbbbbbb', 'step'))
        self._seed_person('p-bbbbbbbbbb', 'Louisa Denton', surname='Denton', sex='F')
        self._run(linked=True, workbench=True)
        self.assertEqual(self._data()['people']['p-aaaaaaaaaa']['p'],
                         [['p-bbbbbbbbbb', 'step', 'h']])

    def test_the_marriage_year_keeps_what_the_record_says(self):
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley', surname='Hartley')
        self._seed_person('p-bbbbbbbbbb', 'Margaret Cole', surname='Cole', sex='F')
        self._seed_person('p-cccccccccc', 'Second Wife', surname='Webb', sex='F')
        self._seed_source('s-1111111111', 'Register', source_type='vital-record')
        for cid, wife, date, low in (('c-1111111111', 'p-bbbbbbbbbb', '1850~', '1849-01-01'),
                                     ('c-2222222222', 'p-cccccccccc', '[..1920]', '0001-01-01')):
            self._seed_claim(cid, 's-1111111111', 'marriage', 'Married', date_edtf=date,
                             persons=('p-aaaaaaaaaa', wife),
                             roles={'p-aaaaaaaaaa': 'spouse', wife: 'spouse'})
            self._spouses('p-aaaaaaaaaa', wife, low, claim_id=cid)
        self._run(linked=False)
        sp = self._data()['people']['p-aaaaaaaaaa']['sp']
        # In the words the person page says a year in, and in the order it
        # reads them: "before 1920" after "about 1850", though the index's
        # earliest bound for it is year 1 (#773).
        self.assertEqual(sp, [['p-bbbbbbbbbb', 'about 1850'], ['p-cccccccccc', 'before 1920']])

    def test_a_private_mother_sits_in_the_mothers_place(self):
        # Father not recorded, mother living: her card goes in the mother's
        # slot, so her dead parents shade lilac (mother's side), not blue.
        self._seed_person('p-aaaaaaaaaa', 'Dead Son', surname='Bell')
        self._seed_person('p-bbbbbbbbbb', 'Living Mother', surname='Webb', sex='F',
                          living='true')
        self._seed_person('p-cccccccccc', 'Her Father', surname='Webb')
        self._parent('p-aaaaaaaaaa', 'p-bbbbbbbbbb')
        self._parent('p-bbbbbbbbbb', 'p-cccccccccc')
        self._born('p-bbbbbbbbbb', '1940')
        self._run(linked=False)
        data = self._data()
        mother = data['people']['p-aaaaaaaaaa']['p'][0][0]
        self.assertEqual(set(data['people'][mother]), {'pv', 'p'})
        if HAS_NODE:
            res = _node("""
                const sl = C.slots(data, 'p-aaaaaaaaaa', 3);
                out([sl.ids[2], sl.ids[3], sl.ids[6]]);""", data)
            self.assertEqual(res, [None, mother, 'p-cccccccccc'])

    def test_a_sheets_drawing_is_no_taller_than_the_paper(self):
        css = (Path(__file__).resolve().parent.parent / 'design' / 'styles.css').read_text(encoding='utf-8')
        block = css[css.index('/* Printing a chart (charts.html).'):]
        block = block[block.index('@media print {'):]
        self.assertRegex(block, r'\.chart-tile svg[^{]*\{[^}]*max-height: (?:calc\()?var\(--chart-h')


@unittest.skipUnless(HAS_NODE, 'node is not installed')
class ChildOrderTests(_ChartsBase):
    """A family's children read in one order on the person page and on every
    chart, however close their births are."""

    def test_close_births_come_in_the_person_pages_order(self):
        # "About 1880" begins in 1879, so Anna ties Zeke on the earliest day
        # and comes first by name; Ned's January birth comes before Mary's
        # December one in the same year. Sorting on the bare year read Zeke,
        # Anna, Mary, Ned.
        self._seed_person('p-aaaaaaaaaa', 'Dad Hartley', surname='Hartley')
        kids = {'p-bbbbbbbbbb': ('Anna Hartley', '1880~'), 'p-cccccccccc': ('Zeke Hartley', '1879'),
                'p-dddddddddd': ('Mary Hartley', '1880-12-01'), 'p-eeeeeeeeee': ('Ned Hartley', '1880-01-05')}
        for pid, (name, born) in kids.items():
            self._seed_person(pid, name, surname='Hartley', sex='F' if name[0] in 'AM' else 'M')
            self._born(pid, born)
            self._parent(pid, 'p-aaaaaaaaaa')
        self._run(linked=False)
        data = self._data()
        chart = _node("out(C.childrenIndex(data)['p-aaaaaaaaaa'].map(k => data.people[k[0]].n));", data)
        self.assertEqual(chart, ['Anna Hartley', 'Zeke Hartley', 'Ned Hartley', 'Mary Hartley'])
        page = self._read('persons/p-aaaaaaaaaa.html')
        self.assertEqual(sorted(chart, key=page.index), chart)


@unittest.skipUnless(HAS_NODE, 'node is not installed')
class ChartDrawingTests(_ChartsBase):
    """vendor/fha-charts.js run in node over a real build's data file."""

    def test_script_parses(self):
        r = subprocess.run(['node', '--check', str(CHARTS_JS)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_every_chart_draws_private_cards_as_private_only(self):
        self._family()
        self._run(linked=False)
        data = self._data()
        drawn = _node("""
            const res = {};
            for (const t of ['fan', 'pedigree', 'descendants']) {
              const s = C.initialState(data, '#start=p-aaaaaaaaaa&type=' + t + '&gen=4');
              res[t] = C.draw(data, s);
              res[t + '_title'] = C.chartTitle(data, s);
              res[t + '_legend'] = C.legend(res[t].marks, s);
            }
            const s = C.initialState(data, '#start=p-cccccccccc&type=descendants');
            res.desc_calvin = C.draw(data, s).svg;
            const priv = Object.keys(data.people).find(k => data.people[k].pv);
            res.sel_private = C.cardHtml(data, priv, s);
            res.sel_thomas = C.cardHtml(data, 'p-aaaaaaaaaa', s);
            out(res);""", data)
        self.assertEqual(drawn['fan_title'], 'Ancestors of Thomas Hartley, 4 generations')
        self.assertIn('Caleb Hartley', drawn['fan']['svg'])
        self.assertIn('Chastina Reed', drawn['pedigree']['svg'])
        # Blue and lilac mean a man and a woman on every chart, never a side.
        for t in ('fan', 'pedigree', 'descendants'):
            self.assertIn('Blue: a man. Purple: a woman.', drawn[t + '_legend'])
            self.assertNotIn('side', drawn[t + '_legend'])
            self.assertNotIn('chart-side-', drawn[t]['svg'])
        # Thomas is a man, so his box is blue on the pedigree as everywhere.
        self.assertRegex(drawn['pedigree']['svg'],
                         r'class="chart-node chart-root chart-sex-m"[^>]*aria-label="Thomas Hartley')
        self.assertRegex(drawn['fan']['svg'], r'chart-sex-f[^>]*aria-label="Chastina Reed')
        desc = drawn['desc_calvin']
        self.assertRegex(desc, r'chart-spouse chart-private[^>]*aria-label="Private"')
        self.assertIn('chart-private', desc)
        # Nothing is drawn under the grown son's Private card: the line from
        # his parents' knot, and the one down to him, and no more.
        self.assertEqual(desc.count('class="chart-line'), 2)
        self.assertIn('Private', drawn['sel_private'])
        self.assertNotIn('href', drawn['sel_private'])
        self.assertNotIn('data-chart-reroot', drawn['sel_private'])
        self.assertIn('>His page</a>', drawn['sel_thomas'])
        self.assertIn('href="persons/p-aaaaaaaaaa.html"', drawn['sel_thomas'])
        self.assertIn('>Start here</button>', drawn['sel_thomas'])

    def test_a_chart_cannot_start_from_a_private_card(self):
        self._family()
        self._run(linked=False)
        data = self._data()
        priv = next(k for k, v in data['people'].items() if v.get('pv'))
        start = _node(f"out(C.initialState(data, '#start={priv}').root)", data)
        self.assertEqual(start, data['start'])

    def test_hide_living_draws_the_preview_like_the_shared_site(self):
        self._family()
        self._run(linked=True)
        data = self._data()
        res = _node("""
            const s = C.initialState(data, '#start=p-cccccccccc&type=descendants');
            s.hide = true;
            const hidden = C.draw(data, s).svg;
            s.hide = false;
            out([hidden, C.draw(data, s).svg]);""", data)
        self.assertNotIn('Living Wife', res[0])
        self.assertIn('Living Wife', res[1])

    def test_hide_living_starts_off_in_the_owners_preview(self):
        # Owner decision: the private preview shows everyone until he ticks
        # the box; the shared build never has living people to show.
        self._family()
        self._run(linked=True)
        page = self._read('charts.html')
        box = page[page.index('data-chart-opt="hide"') - 40:page.index('Hide living people')]
        self.assertNotIn('checked', box)
        data = self._data()
        state = _node("out(C.initialState(data, '#start=p-cccccccccc&type=descendants'))", data)
        self.assertFalse(state['hide'])
        svg = _node("""out(C.draw(data, C.initialState(data, '#start=p-cccccccccc&type=descendants')).svg)""", data)
        self.assertIn('Living Wife', svg)

    def test_fan_labels_stay_upright_on_a_full_circle(self):
        self._family()
        self._run(linked=False)
        data = self._data()
        data['fan_degrees'] = 360
        rots = _node("""
            const s = C.initialState(data, '#start=p-aaaaaaaaaa&gen=4');
            const svg = C.fanSvg(data, s, {});
            out([...svg.matchAll(/rotate\\((-?[0-9.]+)\\)/g)].map(m => +m[1]));""", data)
        self.assertTrue(rots)
        for r in rots:
            norm = ((r + 180) % 360) - 180
            self.assertLessEqual(abs(norm), 90.5, rots)

    def test_an_adopted_label_survives_a_long_name(self):
        data = {'start': 'p-a', 'people': {
            'p-a': {'n': 'Thomas Hartley', 'y': '', 's': 'm'},
            'p-b': {'n': 'Bartholomew Montgomery Fitzwilliam Hartley', 'y': '', 's': 'm',
                    'p': [['p-a', 'adoptive', '']]}}}
        svg = _node("out(C.draw(data, C.initialState(data, '#type=descendants')).svg)", data)
        self.assertIn('(adopted)', svg)

    def test_every_printed_sheet_carries_the_title_key_and_footer(self):
        self._family()
        self._run(linked=False)
        data = self._data()
        for tiles, page in ((4, ' Page 2 of 4.'), (1, '')):
            title, key, foot = _node("""
                const s = C.initialState(data, '#start=p-aaaaaaaaaa&type=pedigree&gen=4');
                s.tiles = %d;
                const plan = C.paperPlan(data, s), n = plan.pages.length, i = n > 1 ? 1 : 0;
                out([plan.pages[i].title].concat(C.footLines(s, plan.marks, 'The Archive', new Date(2026, 11, 4), i, n)));""" % tiles, data)
            self.assertEqual(title, 'Pedigree of Thomas Hartley, 4 generations')
            self.assertIn('Blue: a man. Purple: a woman.', key)
            self.assertEqual(foot, 'The Archive. Printed 4 December 2026.' + page)

    def test_print_tiles_cover_the_chart(self):
        tiles = _node('out([C.tiles([0, 0, 800, 400], 1), C.tiles([0, 0, 800, 400], 4)])', {})
        self.assertEqual(tiles[0], [[0, 0, 800, 400]])
        self.assertEqual(tiles[1], [[0, 0, 400, 200], [400, 0, 400, 200],
                                    [0, 200, 400, 200], [400, 200, 400, 200]])

    def test_saved_file_name_names_the_chart_once(self):
        self._family()
        self._run(linked=False)
        data = self._data()
        names = _node("""
            out(['fan', 'pedigree', 'descendants'].map(t =>
              C.chartFileName(data, C.initialState(data, '#start=p-aaaaaaaaaa&gen=4&type=' + t))));""", data)
        self.assertEqual(names, ['ancestors-of-thomas-hartley-4-generations-fan',
                                 'pedigree-of-thomas-hartley-4-generations',
                                 'descendants-of-thomas-hartley-4-generations'])

    def test_saved_file_name_is_the_title_never_an_id(self):
        self.assertEqual(_node("out(C.slug('Ancestors of Józef Wróbel, 4 generations fan'))", {}),
                         'ancestors-of-jozef-wrobel-4-generations-fan')
        # Letters and marks are read as in every box on the site: the Ł was
        # dropped ("ucja") and the mark cut the name in two ("o-brien").
        self.assertEqual(_node("out(C.slug('Descendants of Łucja O’Brien, 3 generations'))", {}),
                         'descendants-of-lucja-obrien-3-generations')

    def test_saved_file_name_keeps_a_name_in_any_letters(self):
        # A name in Hebrew, Cyrillic or Hindi letters was left out of it
        # ("ancestors-of-4-generations"). The letters stay as written: й is
        # not и, and no vowel sign is lost.
        for name, kept in (('תומאס הארטלי', 'תומאס-הארטלי'), ('Алексей Хартли', 'алексей-хартли'),
                           ('थॉमस हार्टली', 'थॉमस-हार्टली')):
            with self.subTest(name=name):
                self.assertEqual(_node('out(C.slug(data))', f'Ancestors of {name}, 4 generations'),
                                 f'ancestors-of-{kept}-4-generations')


@unittest.skipUnless(HAS_NODE, 'node is not installed')
class MarriageDrawingTests(unittest.TestCase):
    """A man married twice, with a child by each wife and a son whose
    mother is not recorded: the Descendants chart shows each marriage as
    its own row in date order, each child under the right one."""

    DATA = {'start': 'p-a', 'people': {
        'p-a': {'n': 'Thomas Hartley', 'y': '1846–1913', 's': 'm',
                'sp': [['p-b', '1871'], ['p-c', '1890']]},
        'p-b': {'n': 'Margaret Cole', 'y': '1850–1888', 's': 'f', 'sp': [['p-a', '1871']]},
        'p-c': {'n': 'Harriet Webb', 'y': '', 's': 'f', 'sp': [['p-a', '1890']]},
        'p-d': {'n': 'Calvin Hartley', 'y': '', 's': 'm', 'p': [['p-a', '', ''], ['p-b', '', '']]},
        'p-e': {'n': 'Warren Hartley', 'y': '', 's': 'm', 'p': [['p-a', '', ''], ['p-c', '', '']]},
        'p-f': {'n': 'Abel Hartley', 'y': '', 's': 'm', 'p': [['p-a', '', '']]}}}

    def _desc(self):
        return _node("out(C.draw(data, C.initialState(data, '#type=descendants')).svg)", self.DATA)

    def test_each_marriage_is_its_own_row_with_its_children_under_it(self):
        svg = self._desc()
        names = re.findall(r'class="chart-node[^"]*"[^>]*aria-label="([^",]+)', svg)
        # The son with no recorded mother hangs from his father first; then
        # each marriage in date order, its children under it.
        self.assertEqual(names, ['Thomas Hartley', 'Abel Hartley', 'Margaret Cole', 'Calvin Hartley',
                                 'Harriet Webb', 'Warren Hartley'])
        ys = {n: float(y) for n, y in re.findall(
            r'aria-label="([^",]+)[^"]*"[^>]*><rect x="[\d.]+" y="([\d.]+)"', svg)}
        self.assertLess(ys['Margaret Cole'], ys['Calvin Hartley'])
        self.assertLess(ys['Calvin Hartley'], ys['Harriet Webb'])
        self.assertLess(ys['Harriet Webb'], ys['Warren Hartley'])
        labels = re.findall(r'class="chart-marriage-label"[^>]*>([^<]+)<', svg)
        self.assertEqual(labels, ['m. 1871', 'm. 1890'])

    def test_a_marriage_is_two_thin_lines_with_the_year_above(self):
        svg = self._desc()
        path = re.search(r'class="chart-marriage" d="M([\d.]+) ([\d.]+)H([\d.]+)M([\d.]+) ([\d.]+)H([\d.]+)"', svg)
        self.assertIsNotNone(path, svg)
        x1, y1, x2, x1b, y2, x2b = map(float, path.groups())
        self.assertEqual((x1, x2), (x1b, x2b))
        self.assertAlmostEqual(y2 - y1, 3)
        label = re.search(r'class="chart-marriage-label" x="[\d.]+" y="([\d.]+)"', svg)
        self.assertLess(float(label.group(1)), y1)

    def test_the_hourglass_centres_the_parents_and_drops_the_stem_below_the_lines(self):
        model = {'name': 'Calvin Hartley',
                 'parents': [{'kind': 'shown', 'name': 'Thomas Hartley', 'sex': 'm'},
                             {'kind': 'shown', 'name': 'Margaret Cole', 'sex': 'f'}],
                 'line': [{'type': 'box', 'box': {'kind': 'shown', 'name': 'Calvin Hartley', 'me': True}},
                          {'type': 'union', 'kind': 'marriage', 'short': 'm. 1898', 'stepfam': False,
                           'label': 'married 1898',
                           'sheet': {'href': '../families/f.html',
                                     'title': 'Family group sheet: Calvin and Louisa'},
                           'children': [{'kind': 'shown', 'name': 'Ada Hartley'}]},
                          {'type': 'box', 'box': {'kind': 'shown', 'name': 'Louisa Denton'}}],
                 'extra': []}
        svg = _node('out(C.hourglassSvg(data, {width: 900}, null))', model)
        marriages = re.findall(r'class="chart-marriage" d="M([\d.]+) ([\d.]+)H([\d.]+)M[\d.]+ ([\d.]+)H', svg)
        self.assertEqual(len(marriages), 2)
        stems = re.findall(r'class="chart-line" d="M([\d.]+) ([\d.]+)V([\d.]+)"', svg)
        me = re.search(r'aria-current="page"><rect x="([\d.]+)" y="[\d.]+" width="(\d+)"', svg)
        centre = float(me.group(1)) + float(me.group(2)) / 2
        # The parents' double line sits centred over him, one stem down.
        px1, py1, px2, py2 = map(float, marriages[0])
        self.assertAlmostEqual((px1 + px2) / 2, centre)
        stem = [s for s in stems if abs(float(s[0]) - centre) < 0.01]
        self.assertEqual(len(stem), 1)
        self.assertGreaterEqual(float(stem[0][1]), py2)
        # Each child's line drops from the middle of the marriage, below
        # both lines (and below the sheet symbol on it).
        mx1, my1, mx2, my2 = map(float, marriages[1])
        drop = [s for s in stems if abs(float(s[0]) - (mx1 + mx2) / 2) < 0.01]
        self.assertTrue(drop)
        self.assertGreater(float(drop[0][1]), my2)
        # The sheet symbol sits on the line and names the couple; no words.
        self.assertIn('<a class="chart-sheet-link" href="../families/f.html" '
                      'aria-label="Family group sheet: Calvin and Louisa">'
                      '<title>Family group sheet: Calvin and Louisa</title>', svg)
        self.assertIn('>m. 1898</text>', svg)


def _paths(svg: str, kind: str) -> list[list[tuple[float, float]]]:
    """Every `chart-<kind>` path of a drawing as lists of corner points,
    one list per sub-path (a double line is two sub-paths)."""
    out = []
    for cls, d in re.findall(r'<path class="(chart-[a-z -]+)" d="([^"]+)"', svg):
        if not cls.split()[0] == f'chart-{kind}' and not (kind == 'line' and cls.startswith('chart-line')):
            continue
        for sub in re.findall(r'M[^M]+', d):
            x, y = map(float, re.match(r'M([\d.-]+) ([\d.-]+)', sub).groups())
            pts = [(x, y)]
            for cmd, n in re.findall(r'([HV])([\d.-]+)', sub):
                x, y = (float(n), y) if cmd == 'H' else (x, float(n))
                pts.append((x, y))
            out.append(pts)
    return out


def _boxes(svg: str) -> dict[str, tuple[float, float]]:
    """Every person's box: name -> (x, y), 200 wide and 36 tall."""
    return {n: (float(x), float(y)) for n, x, y in re.findall(
        r'aria-label="([^",]+)[^"]*"[^>]*><rect x="([\d.]+)" y="([\d.]+)"', svg)}


def _no_stroke_through_a_box(test, svg, why=''):
    """No line, single or double, crosses the inside of any person's box."""
    rects = [tuple(map(float, b)) for b in re.findall(
        r'<rect x="([\d.-]+)" y="([\d.-]+)" width="(\d+)" height="(\d+)"', svg)]
    for kind in ('line', 'marriage'):
        for pts in _paths(svg, kind):
            for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
                for bx, by, bw, bh in rects:
                    inside_x = max(min(x1, x2), bx + 1) < min(max(x1, x2), bx + bw - 1) \
                        or (bx + 1 < x1 < bx + bw - 1 and x1 == x2)
                    inside_y = max(min(y1, y2), by + 1) < min(max(y1, y2), by + bh - 1) \
                        or (by + 1 < y1 < by + bh - 1 and y1 == y2)
                    test.assertFalse(inside_x and inside_y, (why, (x1, y1), (x2, y2), (bx, by)))


@unittest.skipUnless(HAS_NODE, 'node is not installed')
class DescendantsKnotTests(unittest.TestCase):
    """The descendants chart of a man with several wives (#773, 3c): a
    child's line drops from the knot between the child's father and mother,
    so the chart says which wife was whose; a later wife is joined to him by
    the marriage line alone, off the children's trunk, and a marriage's
    words never run into a box."""

    @staticmethod
    def _people(wives, kids):
        """Thomas with `wives` ([id, name, year words]) and `kids`
        ([id, name, mother id or None])."""
        people = {'p-a': {'n': 'Thomas Hartley', 'y': '1846–1913', 's': 'm',
                          'sp': [[w[0], w[2]] for w in wives]}}
        for pid, name, year in wives:
            people[pid] = {'n': name, 'y': '', 's': 'f', 'sp': [['p-a', year]]}
        for pid, name, mother in kids:
            people[pid] = {'n': name, 'y': '', 's': 'm',
                           'p': [['p-a', '', '']] + ([[mother, '', '']] if mother else [])}
        return {'start': 'p-a', 'people': people}

    def _svg(self, data):
        return _node("out(C.draw(data, C.initialState(data, '#type=descendants')).svg)", data)

    THREE = [['p-b', 'Margaret Cole', '1874'], ['p-c', 'Ida Brown', '1906'], ['p-d', 'Nellie Reed', 'about 1909']]

    @staticmethod
    def _starts(svg):
        return {pts[0] for pts in _paths(svg, 'line')}

    def test_a_childs_line_drops_from_the_knot_between_its_parents(self):
        data = self._people(self.THREE, [['p-e', 'Robert Hartley', 'p-b'], ['p-f', 'Edith Hartley', 'p-b']])
        svg = self._svg(data)
        at = _boxes(svg)
        man_x, man_y = at['Thomas Hartley']
        # The marriage line to Margaret runs from his box to hers.
        line = next(p for p in _paths(svg, 'marriage') if p[0][0] == man_x + 200 and p[0][1] < man_y + 18)
        knot_x = (line[0][0] + line[1][0]) / 2
        starts = self._starts(svg)
        self.assertTrue(any(x == knot_x and y > line[0][1] for x, y in starts), (knot_x, starts))
        # None starts at his box: his children are Margaret's too.
        self.assertFalse(any(y == man_y + 36 for x, y in starts), starts)

    def test_a_later_wife_is_off_the_childrens_trunk(self):
        data = self._people(self.THREE, [['p-e', 'Robert Hartley', 'p-b'], ['p-f', 'Edith Hartley', 'p-b']])
        svg = self._svg(data)
        at = _boxes(svg)
        for wife in ('Ida Brown', 'Nellie Reed'):
            row_mid = at[wife][1] + 18
            for pts in _paths(svg, 'line'):
                for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
                    self.assertFalse(x1 == x2 and min(y1, y2) < row_mid < max(y1, y2),
                                     (wife, 'a child line runs past her row', pts))
        # Joined to him by a marriage line from his own box, and by nothing else.
        man_x, man_y = at['Thomas Hartley']
        rail = [p for p in _paths(svg, 'marriage') if p[0][1] == man_y + 36 or p[0][1] > man_y + 36 and p[0][0] < man_x + 40]
        self.assertTrue(rail, 'no marriage line leaves his box')
        _no_stroke_through_a_box(self, svg)

    def test_children_by_two_marriages_hang_from_their_own_knots(self):
        data = self._people(self.THREE, [['p-e', 'Robert Hartley', 'p-b'], ['p-f', 'Warren Hartley', 'p-d']])
        svg = self._svg(data)
        at = _boxes(svg)
        starts = self._starts(svg)
        for wife in ('Margaret Cole', 'Nellie Reed'):
            wx, wy = at[wife]
            mark = next(p for p in _paths(svg, 'marriage') if p[1][0] == wx and abs(p[0][1] - (wy + 16.5)) < 0.1)
            knot_x = (mark[0][0] + mark[1][0]) / 2
            self.assertTrue(any(x == knot_x and wy + 18 < y < wy + 36 for x, y in starts), (wife, starts))
        _no_stroke_through_a_box(self, svg)

    def test_no_line_through_a_box_with_every_kind_of_child(self):
        data = self._people(self.THREE, [['p-e', 'Robert Hartley', 'p-b'], ['p-f', 'Warren Hartley', 'p-d'],
                                         ['p-g', 'Abel Hartley', None]])
        data['people']['p-h'] = {'n': 'Ned Hartley', 'y': '', 's': 'm', 'p': [['p-e', '', '']]}
        _no_stroke_through_a_box(self, self._svg(data))

    def test_a_marriages_words_never_run_into_a_box(self):
        for words in ('1874', 'before 1930', 'about 1909', 'between 1905 and 1909 (about)'):
            data = self._people([['p-b', 'Margaret Cole', words], ['p-c', 'Ida Brown', words]],
                                [['p-e', 'Robert Hartley', 'p-b']])
            svg = self._svg(data)
            labels = re.findall(r'class="chart-marriage-label" x="([\d.]+)" y="([\d.]+)"[^>]*>([^<]+)<', svg)
            self.assertEqual(len(labels), 2, words)
            for x, y, text in labels:
                # 6 pixels a letter is wider than this size's real average.
                half = 6 * len(text) / 2
                for bx, by in _boxes(svg).values():
                    if by <= float(y) <= by + 36:
                        self.assertFalse(float(x) - half < bx + 200 and bx < float(x) + half,
                                         (words, text, x, bx))
            _no_stroke_through_a_box(self, svg, words)

    def test_a_weak_or_guessed_later_marriage_is_drawn_that_way_all_the_way_to_her(self):
        data = self._people(self.THREE, [['p-e', 'Robert Hartley', 'p-b']])
        data['people']['p-a']['sp'][1].append('w')
        data['people']['p-a']['sp'][2].append('h')
        for pid, mark in (('p-c', 'w'), ('p-d', 'h')):
            data['people'][pid]['sp'][0].append(mark)
        svg = self._svg(data)
        rails = re.findall(r'<path class="(chart-marriage chart-marriage-rail[^"]*)"', svg)
        self.assertEqual(rails, ['chart-marriage chart-marriage-rail chart-line-weak',
                                 'chart-marriage chart-marriage-rail chart-line-guess'])

    def test_a_daughter_with_two_husbands_under_a_man_with_three_wives(self):
        data = self._people(self.THREE, [['p-e', 'Edith Hartley', 'p-b'], ['p-f', 'Warren Hartley', 'p-b'],
                                         ['p-g', 'Ned Hartley', 'p-d']])
        data['people']['p-e'].update({'s': 'f', 'sp': [['p-h', '1900'], ['p-i', 'about 1910']]})
        data['people']['p-h'] = {'n': 'Carl Moss', 'y': '', 's': 'm', 'sp': [['p-e', '1900']]}
        data['people']['p-i'] = {'n': 'Dan Pratt', 'y': '', 's': 'm', 'sp': [['p-e', 'about 1910']]}
        data['people']['p-j'] = {'n': 'Alice Moss', 'y': '', 's': 'f', 'p': [['p-e', '', ''], ['p-h', '', '']]}
        data['people']['p-k'] = {'n': 'Rose Pratt', 'y': '', 's': 'f', 'p': [['p-e', '', ''], ['p-i', '', '']]}
        svg = self._svg(data)
        _no_stroke_through_a_box(self, svg)
        # No marriage line crosses a line running down the chart, and none
        # of them runs through another marriage's row.
        segs = [seg for kind in ('line', 'marriage') for pts in _paths(svg, kind)
                for seg in zip(pts, pts[1:])]
        eps = 0.01
        for (hx1, hy), (hx2, hy2) in (s for s in segs if s[0][1] == s[1][1]):
            for (vx, vy1), (vx2, vy2) in (s for s in segs if s[0][0] == s[1][0]):
                self.assertFalse(min(hx1, hx2) + eps < vx < max(hx1, hx2) - eps
                                 and min(vy1, vy2) + eps < hy < max(vy1, vy2) - eps,
                                 ((hx1, hy), (hx2, hy2), (vx, vy1), (vx2, vy2)))

    def test_one_marriage_keeps_its_look_and_the_child_starts_at_the_knot(self):
        data = self._people([['p-b', 'Margaret Cole', '1874']], [['p-e', 'Robert Hartley', 'p-b']])
        svg = self._svg(data)
        at = _boxes(svg)
        # Same columns as before: her box is one 56-pixel marriage line from his.
        self.assertEqual(at['Margaret Cole'], (266.0, 10.0))
        self.assertEqual(at['Robert Hartley'][0], 50.0)
        knot = (10 + 200 + 28, 10 + 18 + 1.5)
        self.assertIn(knot, [p[0] for p in _paths(svg, 'line')])
        _no_stroke_through_a_box(self, svg)


if __name__ == '__main__':
    unittest.main()
