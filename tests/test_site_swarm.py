"""test_site_swarm.py - who shares records with a person (#652, TOOLING Â§12).

Under the family tree on a person page, a bubble chart of everyone named in
the same records or tagged in the same photographs as the person, drawn by
vendor/fha-swarm.js from data written into the page. These tests read that
data and the list a reader without script gets: who is in it, which of the
four groups each person falls in, the counts, the cap, the links, and that a
shared build leaves out the people its charts leave out (SPEC Â§21). The
layout itself runs in node with the vendored D3 where node is installed.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_site  # noqa: E402
from test_site import _Base  # noqa: E402

VENDOR = Path(__file__).resolve().parent.parent / 'tools' / 'templates' / 'vendor'
SWARM_JS = VENDOR / 'fha-swarm.js'
HAS_NODE = shutil.which('node') is not None

T, W = 'p-aaaaaaaaaa', 'p-bbbbbbbbbb'      # Thomas and his wife Margaret


class _SwarmBase(_Base):

    # Imported by attribute, so the asset tests are not collected here too.
    _make_photos_db = test_site.AssetTests._make_photos_db
    _make_photos_fresh = test_site.AssetTests._make_photos_fresh

    def _parent(self, child, parent):
        self._seed_rel(child, 'parent', parent)
        self._seed_rel(parent, 'child', child)

    def _spouses(self, a, b):
        self._seed_rel(a, 'spouse', b)
        self._seed_rel(b, 'spouse', a)

    def _swarm(self, pid=T) -> dict | None:
        """The chart's data on `pid`'s page, or None when the page has none."""
        page = self._read(f'persons/{pid}.html')
        m = re.search(r'<script type="application/json" class="swarm-data">(.*?)</script>', page, re.S)
        return json.loads(m.group(1)) if m else None

    def _by_name(self, pid=T) -> dict:
        return {n['n']: n for n in self._swarm(pid)['nodes']}

    def _noscript_list(self, pid=T) -> str:
        page = self._read(f'persons/{pid}.html')
        m = re.search(r'<noscript>\s*<ol class="swarm-list">(.*?)</ol>\s*</noscript>', page, re.S)
        self.assertIsNotNone(m, 'no list for a reader without script')
        return m.group(1)


class SwarmGroupTests(_SwarmBase):
    """The four colours follow `fha relate`'s words."""

    def _family(self):
        people = {
            T: 'Thomas Hartley', W: 'Margaret Cole',
            'p-cccccccccc': 'Caleb Hartley', 'p-dddddddddd': 'Chastina Reed',
            'p-eeeeeeeeee': 'Half Sister', 'p-ffffffffff': 'Other Mother',
            'p-gggggggggg': 'Calvin Hartley', 'p-hhhhhhhhhh': 'Calvins Wife',
            'p-jjjjjjjjjj': 'Grand Son', 'p-kkkkkkkkkk': 'Aunt Ada',
            'p-mmmmmmmmmm': 'Cousin Carl', 'p-nnnnnnnnnn': 'Old Grandfather',
            'p-pppppppppp': 'Great Grandfather', 'p-qqqqqqqqqq': 'Wifes Father',
            'p-rrrrrrrrrr': 'Sisters Husband', 'p-ssssssssss': 'Neighbour Ned',
            'p-tttttttttt': 'Second Cousin', 'p-vvvvvvvvvv': 'Cousin Parent',
        }
        females = {W, 'p-dddddddddd', 'p-eeeeeeeeee', 'p-ffffffffff', 'p-hhhhhhhhhh', 'p-kkkkkkkkkk'}
        for pid, name in people.items():
            self._seed_person(pid, name, surname=name.split()[-1], sex='F' if pid in females else 'M')
        self._spouses(T, W)
        for child, parents in (
                (T, ('p-cccccccccc', 'p-dddddddddd')),
                ('p-eeeeeeeeee', ('p-cccccccccc', 'p-ffffffffff')),     # half-sister
                ('p-gggggggggg', (T, W)),                               # son
                ('p-jjjjjjjjjj', ('p-gggggggggg',)),                    # grandson
                ('p-cccccccccc', ('p-nnnnnnnnnn',)),                    # grandfather
                ('p-kkkkkkkkkk', ('p-nnnnnnnnnn',)),                    # aunt
                ('p-mmmmmmmmmm', ('p-kkkkkkkkkk',)),                    # first cousin
                ('p-nnnnnnnnnn', ('p-pppppppppp',)),                    # great-grandfather
                (W, ('p-qqqqqqqqqq',)),                                 # wife's father
                ('p-vvvvvvvvvv', ('p-pppppppppp',)),                    # grandfather's brother
                ('p-tttttttttt', ('p-vvvvvvvvvv',))):
            for par in parents:
                self._parent(child, par)
        self._spouses('p-gggggggggg', 'p-hhhhhhhhhh')                    # son's wife
        self._spouses('p-eeeeeeeeee', 'p-rrrrrrrrrr')                    # half-sister's husband
        self._seed_source('s-1111111111', 'The family bible', source_type='bible',
                          people=list(people))

    def test_each_person_falls_in_the_right_group(self):
        self._family()
        self._run(linked=False)
        nodes = self._by_name()
        groups = {name: n['g'] for name, n in nodes.items()}
        self.assertNotIn('Thomas Hartley', groups)
        for name in ('Margaret Cole', 'Caleb Hartley', 'Chastina Reed', 'Half Sister',
                     'Calvin Hartley', 'Grand Son', 'Old Grandfather'):
            self.assertEqual(groups[name], 'immediate', name)
        for name in ('Aunt Ada', 'Cousin Carl', 'Wifes Father', 'Calvins Wife', 'Sisters Husband'):
            self.assertEqual(groups[name], 'close', name)
        for name in ('Great Grandfather', 'Cousin Parent', 'Second Cousin'):
            self.assertEqual(groups[name], 'family', name)
        # No recorded tie: his half-sister's mother is named in the same
        # records, nothing more.
        for name in ('Neighbour Ned', 'Other Mother'):
            self.assertEqual(groups[name], 'other', name)
        self.assertIn('<span class="swarm-rel">(wife)</span>', self._noscript_list())
        self.assertEqual(nodes['Margaret Cole']['rel'], 'wife')
        self.assertEqual(nodes['Half Sister']['rel'], 'half-sister')
        self.assertEqual(nodes['Neighbour Ned']['rel'], '')
        # The key names the groups the chart draws.
        page = self._read(f'persons/{T}.html')
        for label in ('Immediate family', 'Close family', 'Other family', 'Other connections'):
            self.assertIn(label, page)


class SwarmSpouseBeforeCousinTests(_SwarmBase):
    """A wife who is also a distant cousin is a wife, in immediate family
    (#865); a first cousin who married in keeps the word she always had."""

    def _line(self, tag, top, depth, last, name, sex):
        """`depth` descendants of `top`, ending at `last`; returns the ids."""
        ids, parent = [], top
        for k in range(depth):
            end = k == depth - 1
            pid = last if end else f'p-line{tag}{k:05d}'
            self._seed_person(pid, name if end else f'Line {tag}{k}',
                              surname=name.split()[-1] if end else f'Line{tag}{k}',
                              sex=sex if end else 'M')
            self._parent(pid, parent)
            ids.append(pid)
            parent = pid
        return ids

    def _couple(self, depth_a, depth_b):
        self._seed_person('p-zzzzzzzzzz', 'Remote Ancestor', surname='Ancestor', sex='M')
        mine = self._line('a', 'p-zzzzzzzzzz', depth_a, T, 'Thomas Hartley', 'M')
        hers = self._line('b', 'p-zzzzzzzzzz', depth_b, W, 'Margaret Cole', 'F')
        self._spouses(T, W)
        self._seed_source('s-1111111111', 'The family bible', source_type='bible',
                          people=[T, W] + mine + hers)

    def test_a_wife_who_is_a_seventh_cousin_once_removed_is_immediate_family(self):
        self._couple(8, 9)
        self._run(linked=False)
        wife = self._by_name()['Margaret Cole']
        self.assertEqual((wife['rel'], wife['g']), ('wife', 'immediate'))

    def test_a_wife_who_is_a_first_cousin_keeps_that_word(self):
        self._couple(2, 2)
        self._run(linked=False)
        wife = self._by_name()['Margaret Cole']
        self.assertEqual((wife['rel'], wife['g']), ('first cousin', 'close'))


class SwarmRaisedByTests(_SwarmBase):
    """A parent who raised the child is immediate family, whatever the
    paper calls the tie: adoptive, foster or step."""

    def _tie(self, child, parent, subtype, cid):
        self._seed_source('s-' + cid[2:], 'Court record', source_type='court')
        self._seed_claim(cid, 's-' + cid[2:], 'relationship', 'Tie', subtype=subtype,
                         persons=(child, parent), roles={child: 'child', parent: 'parent'})
        self._seed_rel(child, 'parent', parent, claim_id=cid)
        self._seed_rel(parent, 'child', child, claim_id=cid)

    def test_adoptive_foster_and_step_ties_are_immediate(self):
        self._seed_person(T, 'Thomas Hartley', surname='Hartley')
        self._seed_person('p-cccccccccc', 'Adoptive Father', surname='Webb')
        self._seed_person('p-dddddddddd', 'Foster Son', surname='Pryor')
        self._seed_person('p-eeeeeeeeee', 'Step Mother', surname='Ames', sex='F')
        self._seed_person('p-ffffffffff', 'Step Son', surname='Ames')
        # A stepmother the records show only as his father's later wife.
        self._seed_person('p-gggggggggg', 'Birth Father', surname='Hartley')
        self._seed_person('p-hhhhhhhhhh', 'Fathers Wife', surname='Denton', sex='F')
        self._seed_person('p-jjjjjjjjjj', 'Neighbour Ned', surname='Holt')
        self._tie(T, 'p-cccccccccc', 'adoptive', 'c-1111111111')
        self._tie('p-dddddddddd', T, 'foster', 'c-2222222222')
        self._tie(T, 'p-eeeeeeeeee', 'step', 'c-3333333333')
        self._tie('p-ffffffffff', T, 'step', 'c-4444444444')
        self._parent(T, 'p-gggggggggg')
        self._spouses('p-gggggggggg', 'p-hhhhhhhhhh')
        everyone = (T, 'p-cccccccccc', 'p-dddddddddd', 'p-eeeeeeeeee', 'p-ffffffffff',
                    'p-hhhhhhhhhh', 'p-jjjjjjjjjj')
        self._seed_source('s-9999999999', 'Family letters', source_type='letter', people=everyone)
        self._run(linked=False)
        groups = {name: n['g'] for name, n in self._by_name().items()}
        for name in ('Adoptive Father', 'Foster Son', 'Step Mother', 'Step Son', 'Fathers Wife'):
            self.assertEqual(groups[name], 'immediate', name)
        self.assertEqual(groups['Neighbour Ned'], 'other')


class SwarmCountTests(_SwarmBase):

    def test_sources_and_photos_are_counted_once_each(self):
        self._seed_person(T, 'Thomas Hartley', surname='Hartley')
        self._seed_person(W, 'Margaret Cole', surname='Cole', sex='F')
        self._seed_person('p-cccccccccc', 'Charley Layng', surname='Layng')
        # Named together by a claim on one record, and listed together on another.
        self._seed_source('s-1111111111', 'Marriage record', source_type='vital-record')
        self._seed_claim('c-1111111111', 's-1111111111', 'marriage', 'Married',
                         persons=(T, W), roles={T: 'spouse', W: 'spouse'})
        self._seed_claim('c-2222222222', 's-1111111111', 'note', 'Witness',
                         persons=(T, W, 'p-cccccccccc'))
        self._seed_source('s-2222222222', '1880 census', people=(T, W))
        # One photograph, front and back, with both of them tagged on each.
        for name in ('front.jpg', 'back.jpg'):
            f = self.archive_root / 'photos' / '1900' / name
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(b'not-a-real-image')
        pconn = self._make_photos_db()
        for name, primary in (('front.jpg', 1), ('back.jpg', 0)):
            pconn.execute('INSERT INTO photos(path, group_id, is_primary, caption) VALUES (?,?,?,?)',
                          (f'photos/1900/{name}', 'g1', primary, 'The couple'))
            for pid in (T, W):
                pconn.execute('INSERT INTO photo_people(path, person_ref, via) VALUES (?,?,?)',
                              (f'photos/1900/{name}', pid, 'pid-keyword'))
        pconn.commit()
        pconn.close()
        self._make_photos_fresh()
        self._run(linked=True)
        nodes = self._by_name()
        self.assertEqual((nodes['Margaret Cole']['s'], nodes['Margaret Cole']['p']), (2, 1))
        self.assertEqual((nodes['Charley Layng']['s'], nodes['Charley Layng']['p']), (1, 0))
        # The bigger sharer comes first.
        self.assertEqual([n['n'] for n in self._swarm()['nodes']], ['Margaret Cole', 'Charley Layng'])
        self.assertIn('2 shared sources, 1 photograph', self._noscript_list())
        self.assertIn('1 shared source</li>', self._noscript_list())

    def test_a_person_who_shares_nothing_gets_no_chart(self):
        self._seed_person(T, 'Thomas Hartley', surname='Hartley')
        self._seed_person(W, 'Margaret Cole', surname='Cole', sex='F')
        self._seed_source('s-1111111111', 'Birth record', source_type='vital-record', people=(T,))
        self._run(linked=False)
        page = self._read(f'persons/{T}.html')
        self.assertIsNone(self._swarm())
        self.assertNotIn('shared-records', page)
        self.assertNotIn('fha-swarm.js', page)

    def test_the_chart_holds_the_top_sixty_and_says_how_many_more(self):
        self._seed_person(T, 'Thomas Hartley', surname='Hartley')
        others = [f'p-{i:02d}00000000' for i in range(65)]
        for i, pid in enumerate(others):
            self._seed_person(pid, f'Person {i:02d}', surname=f'Name{i:02d}')
        self._seed_source('s-1111111111', 'A town directory', source_type='directory',
                          people=[T] + others)
        # The first five share a second record, so they lead the chart.
        self._seed_source('s-2222222222', 'A lodge roll', source_type='directory',
                          people=[T] + others[:5])
        self._run(linked=False)
        data = self._swarm()
        self.assertEqual(len(data['nodes']), 60)
        self.assertEqual([n['s'] for n in data['nodes'][:6]], [2, 2, 2, 2, 2, 1])
        page = self._read(f'persons/{T}.html')
        self.assertIn('The 60 who share most are shown, and 5 more are not.', page)
        self.assertEqual(self._noscript_list().count('<li>'), 60)

    def test_people_who_share_the_same_go_by_name_as_in_every_other_list(self):
        # The mark in O'Brien was read as a letter before "a", so Mary
        # O'Brien came before Mary Oakes here and after her everywhere else.
        self._seed_person(T, 'Thomas Hartley', surname='Hartley')
        people = {'p-cccccccccc': "Mary O'Brien", 'p-dddddddddd': 'Mary Oakes', 'p-ffffffffff': 'Łucja Wróbel',
                  'p-gggggggggg': 'Lydia Webb'}
        for pid, name in people.items():
            self._seed_person(pid, name, surname=name.split()[1])
        self._seed_source('s-1111111111', '1880 census', people=(T, *people))
        self._run(linked=False)
        self.assertEqual([n['n'] for n in self._swarm()['nodes']],
                         ['Łucja Wróbel', 'Lydia Webb', 'Mary Oakes', 'Mary O’Brien'])


class SwarmWeightTests(_SwarmBase):
    """A long interview or a county history names dozens of people once
    each. Being named in the same fact counts in full; being named in the
    same crowded record counts for less, and two people whose lives did not
    overlap are not linked by such a record at all."""

    CROWD = [f'p-{i:02d}nbr00000' for i in range(20)]
    ANN, OLD = 'p-cccccccccc', 'p-dddddddddd'

    def _seed(self):
        self._seed_person(T, 'Thomas Hartley', surname='Hartley')
        self._seed_person(self.ANN, 'Ann Cole', surname='Cole', sex='F')
        self._seed_person(self.OLD, 'Old Ned Easton', surname='Easton')
        for i, pid in enumerate(self.CROWD):
            self._seed_person(pid, f'Fairview Neighbour {i:02d}', surname=f'Neighbour{i:02d}')
        # Two long interviews name Thomas and twenty neighbours each.
        for sid in ('s-1111111111', 's-2222222222'):
            self._seed_source(sid, 'Oral history', source_type='interview',
                              people=[T] + self.CROWD)
        # One letter has a fact naming Thomas and Ann together.
        self._seed_source('s-3333333333', 'A letter', source_type='letter')
        self._seed_claim('c-3333333333', 's-3333333333', 'note', 'Thomas wrote to Ann',
                         persons=(T, self.ANN))

    def _life(self, cid, pid, ctype, year):
        sid = 's-' + cid[2:]
        self._seed_source(sid, f'{ctype} record', source_type='vital-record')
        self._seed_claim(cid, sid, ctype, f'{ctype} {year}', date_edtf=year, persons=(pid,))
        self.conn.execute('UPDATE claims SET date_max = ? WHERE id = ?', (f'{year}-12-31', cid))

    def test_a_shared_fact_outweighs_two_crowded_records(self):
        self._seed()
        self._run(linked=False)
        names = [n['n'] for n in self._swarm()['nodes']]
        self.assertEqual(names[0], 'Ann Cole')
        nodes = self._by_name()
        # The counts stay what they are: two shared sources.
        self.assertEqual(nodes['Fairview Neighbour 00']['s'], 2)
        self.assertLess(nodes['Fairview Neighbour 00']['w'], nodes['Ann Cole']['w'])

    def test_people_whose_lives_did_not_overlap_share_no_crowded_record(self):
        self._seed()
        self._seed_source('s-4444444444', 'County history', source_type='book',
                          people=[T, self.OLD])
        self._life('c-5555555555', self.OLD, 'death', '1850')
        self._life('c-6666666666', T, 'birth', '1880')
        self._run(linked=False)
        self.assertNotIn('Old Ned Easton', self._by_name())
        self.assertNotIn('Old Ned Easton', self._noscript_list())

    def test_a_sealed_death_record_does_not_decide_who_is_drawn(self):
        # Ned's only death record is sealed: the shared chart cannot know
        # when he died, so the county history still links him to Thomas.
        self._seed()
        self._seed_source('s-4444444444', 'County history', source_type='book',
                          people=[T, self.OLD])
        self._seed_source('s-5555555555', 'Sealed death record', source_type='vital-record',
                          restricted=1)
        self._seed_claim('c-5555555555', 's-5555555555', 'death', 'death 1850',
                         date_edtf='1850', persons=(self.OLD,))
        self.conn.execute("UPDATE claims SET date_max = '1850-12-31' WHERE id = 'c-5555555555'")
        self._life('c-6666666666', T, 'birth', '1880')
        self._run(linked=False)
        self.assertIn('Old Ned Easton', self._by_name())

    def test_a_fact_naming_both_keeps_them_linked_across_the_years(self):
        self._seed()
        self._seed_source('s-4444444444', 'County history', source_type='book')
        self._seed_claim('c-4444444444', 's-4444444444', 'note', 'Named for his grandfather',
                         persons=(T, self.OLD))
        self._life('c-5555555555', self.OLD, 'death', '1850')
        self._life('c-6666666666', T, 'birth', '1880')
        self._run(linked=False)
        self.assertIn('Old Ned Easton', self._by_name())


class SwarmLinkTests(_SwarmBase):

    def test_a_bubble_links_only_a_page_the_site_built(self):
        # A stub has a page like anyone the shared site shows, so its bubble
        # opens it; the links come from the pages the build wrote.
        self._seed_person(T, 'Thomas Hartley', surname='Hartley')
        self._seed_person(W, 'Margaret Cole', surname='Cole', sex='F')
        self._seed_person('p-cccccccccc', 'Charley Layng', surname='Layng', tier='stub')
        self._seed_source('s-1111111111', '1880 census', people=(T, W, 'p-cccccccccc'))
        self._run(linked=False)
        self.assertTrue((self.out_dir / 'persons' / 'p-cccccccccc.html').exists())
        nodes = self._by_name()
        self.assertEqual(nodes['Margaret Cole']['u'], f'{W}.html')
        self.assertEqual(nodes['Charley Layng']['u'], 'p-cccccccccc.html')
        listing = self._noscript_list()
        self.assertIn(f'<a href="{W}.html">Margaret Cole</a>', listing)
        self.assertIn('<a href="p-cccccccccc.html">Charley Layng</a>', listing)


class SwarmPrivacyTests(_SwarmBase):

    def test_people_the_shared_site_leaves_off_charts_are_absent(self):
        self._seed_person(T, 'Thomas Hartley', surname='Hartley')
        self._seed_person(W, 'Margaret Cole', surname='Cole', sex='F')
        self._seed_person('p-cccccccccc', 'Living Grandson', surname='Hartley', living='true')
        self._seed_person('p-dddddddddd', 'Hidden Brother', surname='Hartley',
                          frontmatter_extra='restricted: by-request')
        # The census stays on the shared site with the living grandson left
        # out of it; the record naming the by-request brother stays home.
        self._seed_source('s-1111111111', '1950 census')
        self._seed_claim('c-1111111111', 's-1111111111', 'residence', 'Lived at the farm',
                         persons=(T, W, 'p-cccccccccc'))
        self._seed_source('s-3333333333', 'A letter', source_type='letter')
        self._seed_claim('c-3333333333', 's-3333333333', 'note', 'Wrote to his brother',
                         persons=(T, 'p-dddddddddd'))
        # A sealed record shared with his wife is not counted either.
        self._seed_source('s-2222222222', 'Sealed court file', source_type='court',
                          restricted=1, people=(T, W))
        self._run(linked=False)
        self.assertTrue((self.out_dir / 'sources' / 's-1111111111.html').exists())
        page = self._read(f'persons/{T}.html')
        for leak in ('Living Grandson', 'Hidden Brother', 'p-cccccccccc', 'p-dddddddddd'):
            self.assertNotIn(leak, page)
        nodes = self._by_name()
        self.assertEqual(list(nodes), ['Margaret Cole'])
        self.assertEqual(nodes['Margaret Cole']['s'], 1)
        # The owner's preview shows everyone.
        self._run(linked=True)
        nodes = self._by_name()
        self.assertEqual(sorted(nodes), ['Hidden Brother', 'Living Grandson', 'Margaret Cole'])
        self.assertEqual(nodes['Margaret Cole']['s'], 2)


class SwarmPageTests(_SwarmBase):

    def test_the_chart_is_a_section_of_its_own_after_the_family_tree(self):
        self._seed_person(T, 'Thomas Hartley', surname='Hartley')
        self._seed_person(W, 'Margaret Cole', surname='Cole', sex='F')
        self._spouses(T, W)
        self._seed_source('s-1111111111', '1880 census', people=(T, W))
        self._run(linked=False)
        page = self._read(f'persons/{T}.html')
        family = page.index('<section id="family"')
        heading = page.index('>Who shares records with Thomas Hartley</h2>')
        self.assertLess(family, heading)
        self.assertLess(page.index('class="ptree-body"'), heading)
        # Not inside the Family section: that section closes before the chart.
        self.assertLess(page.index('</section>', family), heading)
        # Loaded once the page's words are on the screen (fha-site.js).
        near = '.family-tree, .swarm, .person-map'
        self.assertIn(f'<script type="fha/lazy" data-src="../vendor/d3.min.js" data-near="{near}"></script>', page)
        self.assertIn(f'<script type="fha/lazy" data-src="../vendor/fha-swarm.js" data-near="{near}"></script>', page)
        self.assertTrue((self.out_dir / 'vendor' / 'fha-swarm.js').is_file())

    def test_the_words_come_first_and_the_chart_takes_the_whole_column(self):
        self._seed_person(T, 'Thomas Hartley', surname='Hartley')
        self._seed_person(W, 'Margaret Cole', surname='Cole', sex='F')
        self._seed_source('s-1111111111', '1880 census', people=(T, W))
        self._run(linked=False)
        page = self._read(f'persons/{T}.html')
        body = page[page.index('<div class="swarm-body">'):page.index('<ol class="swarm-list">')]
        # One sentence and the key, before the chart.
        side = body.index('<div class="swarm-side">')
        for part in ('class="swarm-lede"', 'class="swarm-key"'):
            self.assertLess(side, body.index(part))
            self.assertLess(body.index(part), body.index('class="swarm-chart"'))
        self.assertIn('>Everyone named in the same records or photographs as Thomas: '
                      'the bigger the bubble, the more they share.</p>', body)
        self.assertNotIn('swarm-size', page)
        self.assertEqual(body.count('<p '), 2)      # that sentence, and the one for a reader with no script
        # Then the bubbles, then the names of those who share most.
        self.assertLess(body.index('class="swarm-chart"'), body.index('class="stories-more swarm-top"'))
        css = (Path(__file__).resolve().parent.parent / 'design' / 'styles.css').read_text(encoding='utf-8')
        # The chart is never squeezed beside the words (audit S6): at 1440
        # it drew 408px wide and its names came out 5 to 7px tall.
        self.assertNotIn('grid-template-areas: "chart side"', css)

    def _top(self):
        page = self._read(f'persons/{T}.html')
        part = page[page.index('<details class="stories-more swarm-top"'):]
        part = part[:part.index('</details>')]
        rows = re.findall(r'<li>(.*?)</li>', part, re.S)
        return part, [' '.join(re.sub(r'<[^>]+>', ' ', r).split()) for r in rows]

    # The words on the fold, on the screen and then on paper.
    LINE = re.compile(r'<summary class="ctl"><span class="screen-only">(.*?)</span><span class="print-only-inline">(.*?)</span><svg')

    def test_the_ten_who_share_most_are_named_with_their_counts(self):
        # On a phone a bubble has no name on it, and a tap opened the page of
        # someone the reader could not identify.
        self._seed_person(T, 'Thomas Hartley', surname='Hartley')
        ids = [f'p-{chr(98 + i) * 10}' for i in range(12)]
        for i, pid in enumerate(ids):
            self._seed_person(pid, f'Neighbour {i:02}', surname='Layng')
        for n in range(12):
            self._seed_source(f's-{n:010}', f'Record {n}', people=(T, *ids[n:]))
        self._run(linked=False)
        part, rows = self._top()
        # In a fold that starts closed.
        self.assertTrue(part.startswith('<details class="stories-more swarm-top" data-print-shut>'))
        self.assertEqual(rows, [f'Neighbour {i:02} {i + 1} shared sources' for i in range(11, 1, -1)])
        self.assertEqual(part.count('<a href='), 10)
        # Script off: everyone is in the whole list, so the ten are not repeated.
        page = self._read(f'persons/{T}.html')
        self.assertRegex(page, r'<noscript><style>[^<]*\.swarm-top \{ display: none; \}')

    def _crowded(self):
        """Ada and Bea are in six records that name many; Cal is in four and
        Dan in three that name only him and Thomas; Fay is in four that name
        many. With `_SWARM_CROWD` at 2 the bubbles run Cal 4, Dan 3, Ada and
        Bea 2.4, Fay 1.6; the numbers in words run 6, 6, 4, 4, 3."""
        self._seed_person(T, 'Thomas Hartley', surname='Hartley')
        ids = {n: f'p-{n[0].lower() * 10}' for n in ('Bea', 'Cal', 'Dan', 'Fay')} | {'Ada': 'p-zzzzzzzzzz'}
        for name, pid in ids.items():
            self._seed_person(pid, name, surname='')
        for n in range(8):
            self._seed_person(f'p-0000000{n:03}', f'Guest {n}', surname='')
        def record(n, *who):
            self._seed_source(f's-{n:010}', f'Record {n}', source_type='directory', people=(T, *who))
        guest = [f'p-0000000{n:03}' for n in range(8)]
        for n in range(6):
            record(n, ids['Ada'], ids['Bea'], guest[n], guest[n + 1])
        for n in range(4):
            record(10 + n, ids['Cal'])
            record(20 + n, ids['Fay'], guest[n], guest[n + 2], guest[n + 4])
        for n in range(3):
            record(30 + n, ids['Dan'])

    def test_the_list_goes_by_the_number_it_prints(self):
        # Crowded records make a small bubble, and people with a higher
        # number beside their name than the last of the ten were missing.
        self._crowded()
        site = test_site.site
        with unittest.mock.patch.multiple(site, _SWARM_CROWD=2, _SWARM_TOP=4):
            self._run(linked=False)
        self.assertEqual([n['n'] for n in self._swarm()['nodes'][:4]], ['Cal', 'Dan', 'Ada', 'Bea'])
        rows = self._top()[1]
        # Cal and Fay print the same number: the bigger bubble goes first.
        self.assertEqual(rows, ['Ada 6 shared sources', 'Bea 6 shared sources', 'Cal 4 shared sources', 'Fay 4 shared sources'])
        # So does the whole list a reader without script gets.
        numbers = [int(n) for n in re.findall(r': (\d+) shared', self._noscript_list())]
        self.assertEqual(len(numbers), 13)
        self.assertEqual(numbers, sorted(numbers, reverse=True))

    def test_everyone_in_the_list_has_a_bubble(self):
        self._crowded()
        site = test_site.site
        with unittest.mock.patch.multiple(site, _SWARM_CROWD=2, _SWARM_TOP=2, _SWARM_CAP=3):
            self._run(linked=False)
        self.assertEqual(self._top()[1], ['Ada 6 shared sources', 'Bea 6 shared sources'])
        self.assertEqual([n['n'] for n in self._swarm()['nodes']], ['Cal', 'Ada', 'Bea'])

    def test_a_few_people_are_all_in_the_list(self):
        self._seed_person(T, 'Thomas Hartley', surname='Hartley')
        self._seed_person(W, 'Margaret Cole', surname='Cole', sex='F')
        self._spouses(T, W)
        self._seed_source('s-1111111111', '1880 census', people=(T, W))
        self._run(linked=False)
        part, rows = self._top()
        self.assertEqual(self.LINE.search(part).groups(), ('See everyone as a list', 'Everyone, those who share most first'))
        self.assertEqual(rows, ['Margaret Cole wife, 1 shared source'])

    def test_the_line_says_whether_the_list_holds_everyone(self):
        # Worded as something to press: the reader took the title that stood
        # there for a heading with nothing under it.
        self._seed_person(T, 'Thomas Hartley', surname='Hartley')
        ids = [f'p-{chr(98 + i) * 10}' for i in range(12)]
        for i, pid in enumerate(ids):
            self._seed_person(pid, f'Neighbour {i:02}', surname='Layng')
        self._seed_source('s-1111111111', 'A town directory', source_type='directory', people=(T, *ids))
        for most, line in ((10, ('See the ten who share most', 'The ten who share most')),
                           (11, ('See the 11 who share most', 'The 11 who share most')),
                           (12, ('See everyone as a list', 'Everyone, those who share most first'))):
            with self.subTest(most=most), unittest.mock.patch.object(test_site.site, '_SWARM_TOP', most):
                self._run(linked=False)
                part, rows = self._top()
                self.assertEqual(len(rows), most)
                self.assertEqual(self.LINE.search(part).groups(), line)

    def test_without_a_family_tree_the_chart_has_a_section_of_its_own(self):
        self._seed_person(T, 'Thomas Hartley', surname='Hartley')
        self._seed_person('p-cccccccccc', 'Charley Layng', surname='Layng')
        self._seed_source('s-1111111111', '1880 census', people=(T, 'p-cccccccccc'))
        self._run(linked=False)
        page = self._read(f'persons/{T}.html')
        self.assertIn('>Who shares records with Thomas Hartley</h2>', page)


@unittest.skipUnless(HAS_NODE, 'node is not installed')
class SwarmLabelJsTests(_SwarmBase):
    """The words a reader hovers or hears come from the page's own data."""

    def test_tip_and_screen_reader_say_the_relationship_not_the_size(self):
        self._seed_person(T, 'Thomas Hartley', surname='Hartley')
        self._seed_person(W, 'Margaret Cole', surname='Cole', sex='F')
        self._spouses(T, W)
        self._seed_source('s-1111111111', '1880 census', people=(T, W))
        self._run(linked=False)
        out = _node('process.stdout.write(JSON.stringify(S.sized(input).map('
                    'd => [S.relText(d), S.ariaLabel(d)])));', self._swarm()['nodes'])
        self.assertEqual(out, [['wife', 'Margaret Cole, wife, 1 shared source']])

    def test_a_bubble_with_no_page_can_be_focused_and_does_not_navigate(self):
        # A keyboard reader reaches every bubble: focusing one with no page
        # shows its tip, while Enter or a click on it goes nowhere.
        self._seed_person(T, 'Thomas Hartley', surname='Hartley')
        self._seed_person(W, 'Margaret Cole', surname='Cole', sex='F')
        self._seed_person('p-cccccccccc', 'Charley Layng', surname='Layng', tier='stub')
        self._spouses(T, W)
        self._seed_source('s-1111111111', '1880 census', people=(T, W, 'p-cccccccccc'))
        self._run(linked=False)
        # Every bubble the shared site draws has a page now; the script still
        # handles one with none, so the data is given one here.
        nodes = self._swarm()['nodes']
        for node in nodes:
            if node['n'] == 'Charley Layng':
                node['u'] = None
        out = _node('process.stdout.write(JSON.stringify(S.sized(input).map(d => ['
                    'd.n, S.bubbleAttrs(d), S.tipLines(d), S.ariaLabel(d), S.target(d)])));',
                    nodes)
        by = {row[0]: row[1:] for row in out}
        attrs, tip, label, target = by['Charley Layng']
        self.assertEqual(attrs['tabindex'], 0)
        self.assertNotEqual(attrs['role'], 'link')
        self.assertEqual(tip, {'name': 'Charley Layng', 'rel': 'named in the same records',
                               'counts': '1 shared source', 'nopage': 'No page yet'})
        self.assertEqual(label, 'Charley Layng, 1 shared source, no page yet')
        self.assertIsNone(target)
        attrs, tip, label, target = by['Margaret Cole']
        self.assertEqual(attrs, {'tabindex': 0, 'role': 'link'})
        self.assertIsNone(tip['nopage'])
        self.assertEqual(target, f'{W}.html')


class SwarmWordsTests(_SwarmBase):

    def test_the_lede_says_what_the_bubbles_are_and_gives_no_orders(self):
        self._seed_person(T, 'Thomas Hartley', surname='Hartley')
        self._seed_person(W, 'Margaret Cole', surname='Cole', sex='F')
        self._seed_source('s-1111111111', '1880 census', people=(T, W))
        self._run(linked=False)
        page = self._read(f'persons/{T}.html')
        lede = re.search(r'<p class="swarm-lede">(.*?)</p>', page, re.S).group(1)
        self.assertNotRegex(lede, r'(?i)\b(click|tap|choose)\b')
        self.assertNotIn('Click or tap', page)
        self.assertEqual(self._swarm()['name'], 'Thomas Hartley')

    def test_dark_screens_get_the_lighter_group_colours(self):
        # The site's dark named colours are too dark for a bubble on the dark
        # sheet (navy is under 3:1), so the chart has its own dark values.
        css = (Path(__file__).resolve().parent.parent / 'design' / 'styles.css').read_text(encoding='utf-8')
        dark = css[css.index('@media (prefers-color-scheme: dark)'):]
        dark = dark[:dark.index('\n}\n')]
        for token, value in (('--swarm-immediate', '#e0695f'), ('--swarm-close', '#d1ad62'),
                             ('--swarm-family', '#93a37c'), ('--swarm-other', '#8b9bb6')):
            self.assertRegex(dark, re.escape(token) + r':\s*' + value)


def _node(script: str, payload) -> object:
    """Run `script` in node with the vendored D3 as `d3`, fha-swarm.js as `S`
    and `input` read from stdin; the script prints its answer as JSON."""
    prelude = ('const d3 = require(process.argv[1]); const S = require(process.argv[2]);'
               'const input = JSON.parse(require("fs").readFileSync(0, "utf8"));')
    r = subprocess.run(['node', '-e', prelude + script, str(VENDOR / 'd3.min.js'), str(SWARM_JS)],
                       input=json.dumps(payload), capture_output=True, text=True, encoding='utf-8')
    if r.returncode:
        raise AssertionError(r.stderr)
    return json.loads(r.stdout)


@unittest.skipUnless(HAS_NODE, 'node is not installed')
class SwarmLayoutJsTests(unittest.TestCase):
    """The packed-rings layout, run to rest in node."""

    def _family(self, n_other=24):
        nodes = [{'n': 'Wife', 'g': 'immediate', 's': 40, 'p': 10},
                 {'n': 'Father', 'g': 'immediate', 's': 15, 'p': 2},
                 {'n': 'Son', 'g': 'immediate', 's': 1, 'p': 0}]
        nodes += [{'n': f'Close {i}', 'g': 'close', 's': 1 + i % 3, 'p': 0} for i in range(8)]
        nodes += [{'n': f'Family {i}', 'g': 'family', 's': 1, 'p': 0} for i in range(6)]
        nodes += [{'n': f'Other {i}', 'g': 'other', 's': 1 + (i % 5), 'p': i % 2} for i in range(n_other)]
        return nodes

    def test_script_parses(self):
        r = subprocess.run(['node', '--check', str(SWARM_JS)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_bubble_sizes_follow_the_count_with_group_floors(self):
        out = _node('process.stdout.write(JSON.stringify(S.sized(input)));', self._family())
        by = {d['n']: d for d in out}
        self.assertEqual(by['Wife']['r'], 40)            # the biggest, on a crowded chart
        self.assertGreaterEqual(by['Son']['r'], 12)       # immediate family floor
        self.assertLess(by['Son']['r'], 13)
        self.assertGreaterEqual(by['Close 0']['r'], 8)
        self.assertGreaterEqual(by['Family 0']['r'], 4.5)
        # A small chart lets the biggest bubble grow a little more.
        small = _node('process.stdout.write(JSON.stringify(S.sized(input)));', self._family()[:3])
        self.assertEqual(small[0]['r'], 46)

    def test_one_shared_record_is_never_a_big_bubble(self):
        # Sixty people on one lodge roll each share one record: every count
        # is the largest, and still each is a small dot.
        out = _node('process.stdout.write(JSON.stringify(S.sized(input)));',
                    [{'n': f'Member {i}', 'g': 'other', 's': 1, 'p': 0} for i in range(60)])
        self.assertTrue(all(d['r'] < 10 for d in out), [d['r'] for d in out[:3]])

    def test_sixty_one_record_people_lay_out_without_overlapping(self):
        out = _node('process.stdout.write(JSON.stringify(S.layout(d3, input)));',
                    [{'n': f'Member {i}', 'g': 'other', 's': 1, 'p': 0} for i in range(60)])
        for d in out:
            self.assertGreaterEqual(d['x'] - d['r'], -0.01)
            self.assertLessEqual(d['x'] + d['r'], 900.01)
            self.assertGreaterEqual(d['y'] - d['r'], -0.01)
            self.assertLessEqual(d['y'] + d['r'], 640.01)
        overlaps = [(a['n'], b['n']) for i, a in enumerate(out) for b in out[i + 1:]
                    if ((a['x'] - b['x']) ** 2 + (a['y'] - b['y']) ** 2) ** 0.5 < a['r'] + b['r'] - 0.5]
        self.assertEqual(overlaps, [])

    def test_bubbles_too_big_for_the_box_still_never_overlap_at_its_edge(self):
        # The bounds are part of the settling, not a clamp afterwards: even
        # sixty top-size bubbles, which crowd the edge, end apart.
        script = ('const people = S.sized(input).map(d => Object.assign(d, {r: 36}));'
                  'const sim = S.simulation(d3, people).stop();'
                  'for (let i = 0; i < 300; i++) sim.tick();'
                  'process.stdout.write(JSON.stringify(people));')
        out = _node(script, [{'n': f'Member {i}', 'g': 'other', 's': 1, 'p': 0} for i in range(60)])
        for d in out:
            self.assertGreaterEqual(d['x'] - d['r'], -0.01)
            self.assertLessEqual(d['x'] + d['r'], 900.01)
            self.assertGreaterEqual(d['y'] - d['r'], -0.01)
            self.assertLessEqual(d['y'] + d['r'], 640.01)
        overlaps = sum(1 for i, a in enumerate(out) for b in out[i + 1:]
                       if ((a['x'] - b['x']) ** 2 + (a['y'] - b['y']) ** 2) ** 0.5 < a['r'] + b['r'] - 1)
        self.assertEqual(overlaps, 0)

    def test_layout_keeps_everyone_apart_inside_the_box_and_rings_by_group(self):
        out = _node('process.stdout.write(JSON.stringify(S.layout(d3, input)));', self._family())
        cx, cy = 450, 320
        for d in out:
            self.assertGreaterEqual(d['x'] - d['r'], -0.01)
            self.assertLessEqual(d['x'] + d['r'], 900.01)
            self.assertGreaterEqual(d['y'] - d['r'], -0.01)
            self.assertLessEqual(d['y'] + d['r'], 640.01)
            self.assertGreater(((d['x'] - cx) ** 2 + (d['y'] - cy) ** 2) ** 0.5, 58)
        overlaps = sum(1 for i, a in enumerate(out) for b in out[i + 1:]
                       if ((a['x'] - b['x']) ** 2 + (a['y'] - b['y']) ** 2) ** 0.5 < a['r'] + b['r'] - 2)
        self.assertEqual(overlaps, 0)

        def mean_dist(group):
            ds = [((d['x'] - cx) ** 2 + (d['y'] - cy) ** 2) ** 0.5 for d in out if d['g'] == group]
            return sum(ds) / len(ds)
        self.assertLess(mean_dist('immediate'), mean_dist('close'))
        self.assertLess(mean_dist('close'), mean_dist('other'))
        # The same data lays out the same way every time.
        again = _node('process.stdout.write(JSON.stringify(S.layout(d3, input)));', self._family())
        self.assertEqual([(round(d['x'], 6), round(d['y'], 6)) for d in out],
                         [(round(d['x'], 6), round(d['y'], 6)) for d in again])

    LABELS = ('const people = S.layout(d3, input.nodes); const view = S.frame(people);'
              'const font = input.font, widthOf = t => t.length * font * 0.55;'
              'const spots = S.placeLabels(people, font, widthOf, view);'
              'process.stdout.write(JSON.stringify({view, font, people, spots,'
              ' boxes: spots.map((s, i) => { if (!s) return null; const d = people[i], tw = widthOf(s.text);'
              '  const l = s.anchor === "start" ? d.x + s.dx : s.anchor === "end" ? d.x + s.dx - tw : d.x - tw / 2;'
              '  return [l, d.y + s.dy - font * 0.85, l + tw, d.y + s.dy + font * 0.3]; })}));')

    def _labels(self, nodes, font):
        return _node(self.LABELS, {'nodes': nodes, 'font': font})

    def test_the_drawing_is_cut_to_its_rings_so_a_phone_draws_it_large(self):
        out = self._labels(self._family(), 12)
        left, top, width, height = out['view']
        self.assertLess(width, 600)
        for d in out['people']:
            self.assertGreaterEqual(d['x'] - d['r'], left)
            self.assertLessEqual(d['x'] + d['r'], left + width)

    def test_names_go_on_the_largest_bubbles_and_touch_nothing(self):
        names = ['Margaret Ann Cole', 'Caleb Comstock Hartley', 'Chastina Augusta Reed',
                 'Bartholomew Montgomery-Fitzwilliam Hartley-Cole the Younger']
        nodes = self._family()
        for node, name in zip(nodes, names):
            node['n'] = name
        nodes[3]['s'] = 30   # the long name is a big bubble too
        for font in (12, 22):
            with self.subTest(font=font):
                out = self._labels(nodes, font)
                people, spots, boxes = out['people'], out['spots'], out['boxes']
                left, top, width, height = out['view']
                drawn = [i for i, s in enumerate(spots) if s]
                self.assertTrue(drawn)
                self.assertLessEqual(len(drawn), 10)
                # The biggest bubble is named; no name touches another name,
                # another bubble or the person in the middle, or leaves the frame.
                biggest = max(range(len(people)), key=lambda i: people[i]['r'])
                self.assertIsNotNone(spots[biggest])
                hub = {'x': 450, 'y': 320, 'r': 58}
                for i in drawn:
                    b = boxes[i]
                    self.assertGreaterEqual(b[0], left)
                    self.assertLessEqual(b[2], left + width)
                    self.assertGreaterEqual(b[1], top)
                    self.assertLessEqual(b[3], top + height)
                    for j in drawn:
                        if j > i:
                            o = boxes[j]
                            self.assertFalse(b[0] < o[2] and b[2] > o[0] and b[1] < o[3] and b[3] > o[1],
                                             (people[i]['n'], people[j]['n']))
                    for k, c in enumerate(people + [hub]):
                        if k == i:
                            continue
                        nx, ny = max(b[0], min(c['x'], b[2])), max(b[1], min(c['y'], b[3]))
                        self.assertGreaterEqual(((c['x'] - nx) ** 2 + (c['y'] - ny) ** 2) ** 0.5, c['r'],
                                                (spots[i]['text'], c.get('n', 'hub')))
                # A name too long for any room is shortened to first and last
                # names or left off, never cut.
                long = spots[3]
                self.assertIn(long and long['text'], (None, names[3], 'Bartholomew Younger'))


if __name__ == '__main__':
    unittest.main()
