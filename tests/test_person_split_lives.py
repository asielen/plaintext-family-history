"""Tests for the two lives the plan of `fha person split` shows side by side.

Before the owner says yes to taking a father and a son apart he wants to see
who ends up with what, and to be told when one of the two could not have lived
the life he would get. The archive is the one of `test_person_split_plan`:
Thomas Hartley's record holds his own life and his son's.
"""

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import lint  # noqa: E402
import person_split  # noqa: E402
from _lib import EXIT_CLEAN, EXIT_WARNINGS  # noqa: E402
from test_person_split_plan import (  # noqa: E402
    BIRTH, CENSUS, CHILD, DEATH, ETHEL, HOME, JR_MEMBER, JR_WORK, MARGARET, MEMBER, NOTICE, REJECTED, ROSTER, THOMAS,
    THOMAS_JR, WED, WORK, PlanCase, claim, person_file, source)

SON_BIRTH, LATE_HOME, GIRL_BIRTH = 'c-c000000000', 'c-d000000000', 'c-e000000000'
REGISTER, LATE = 's-ffffffffff', 's-gggggggggg'


class LivesCase(PlanCase):
    def add(self, sid, title, people, *claims):
        self.write(f'sources/other/more_{sid}.md', source(sid, title, people, claims, 'other'))
        self.index()

    def add_son_birth(self, date='1872-05-01'):
        self.add(REGISTER, 'Birth register', [THOMAS], claim(
            SON_BIRTH, 'birth', 'Thomas Hartley born in Fairview', [THOMAS], extra=f'  date: {date}\n'))

    def dates(self, side, code=None, **asked):
        """{what cannot be: [(fact, what becomes of it)]} on one side of the plan."""
        return {item['kind']: [(f['id'] or f'{f["type"]} {f["date"]}', f['part']) for f in item['facts']]
                for item in self.plan(code, **asked)['dates'][side]}

    def page(self, *words):
        out, _err = self.shown(*words, '--reason', 'x')
        return out

    def part(self, page, heading):
        return next(p for p in page.split('\n\n') if p.startswith(heading))

    def row(self, lines, date):
        """What the two columns say at one date, each run together."""
        at = next(i for i, line in enumerate(lines) if line.startswith(f'  {date}'))
        end = next((i for i in range(at + 1, len(lines)) if lines[i][:19].strip()), len(lines))
        return tuple(' '.join(' '.join(line[a:b] for line in lines[at:end]).split()) for a, b in ((19, 50), (50, None)))

    def note(self, who, line):
        self.change(f'people/stubs/{who}.md', 'tier: stub', f'{line}\ntier: stub')


class TestTheTwoColumns(LivesCase):
    def ids(self, side, **asked):
        return [f['id'] for f in self.plan(**asked)['lives'][side]['facts']]

    def test_each_fact_is_on_the_side_of_the_one_who_gets_it(self):
        self.assertEqual(self.ids('second', claims=[WORK, BIRTH]), [BIRTH, WORK])
        stay = self.ids('first', claims=[WORK, BIRTH])
        self.assertFalse({WORK, BIRTH} & set(stay))
        self.assertEqual([c for c in stay if c in (WED, HOME, MEMBER, DEATH)], [WED, HOME, MEMBER, DEATH],
                         'in the order of their dates')
        self.assertIn(CHILD, stay[-2:], 'a fact with no date comes last')

    def test_every_fact_has_its_date_place_and_record(self):
        lives = self.part(self.page('--claims', BIRTH, '--as', 'Tom Hartley'), 'THE TWO LIVES')
        lines = lives.splitlines()
        self.assertIn('Thomas Hartley', lines[1])
        self.assertIn('Tom Hartley', lines[1])
        self.assertEqual(self.row(lines, 'about 1840'), (
            '', f'birth: Thomas Hartley born about 1840 [{BIRTH}] Place: New York 1880 census [{CENSUS}]'))
        home, other = self.row(lines, 'June 1880')
        self.assertTrue(home.startswith(f'residence: Hartley household in Fairview [{HOME}] Place: Fairview 1880 census'),
                        home)
        self.assertEqual(other, '')

    def test_what_the_second_person_has_already_is_marked(self):
        facts = {f['id']: f['part'] for f in self.plan(claims=[BIRTH], to=THOMAS_JR)['lives']['second']['facts']}
        self.assertEqual(facts, {BIRTH: 'moves', JR_WORK: 'theirs', JR_MEMBER: 'theirs'})
        page = self.page('--claims', BIRTH, '--to', THOMAS_JR)
        self.assertEqual(self.part(page, 'THE TWO LIVES').count('There already'), 2)

    def test_a_rejected_fact_and_a_doubled_one_are_counted_and_not_shown(self):
        asked = {'sources': [ROSTER], 'to': THOMAS_JR}
        self.assertEqual(self.plan(**asked)['lives']['second']['left_out'], [MEMBER, REJECTED])
        lives = self.part(self.page('--sources', ROSTER, '--to', THOMAS_JR), 'THE TWO LIVES')
        self.assertIn('Not shown: 2 facts', lives)
        self.assertNotIn(MEMBER, lives)
        self.assertIn(JR_MEMBER, lives)

    def test_a_drafted_fact_says_so(self):
        self.change('sources/newspaper/1871-notice_s-bbbbbbbbbb.md', f'persons: ["[[{THOMAS}]]"]\n  status: accepted',
                    f'persons: ["[[{THOMAS}]]"]\n  status: suggested')
        self.assertIn('suggested', self.part(self.page('--claims', WORK, '--as', 'Tom'), 'THE TWO LIVES'))

    def test_a_childs_birth_says_whose_it_is(self):
        self.add(REGISTER, 'Birth register', [ETHEL, THOMAS], claim(
            GIRL_BIRTH, 'birth', 'Born at home', [ETHEL, THOMAS],
            extra=f'  roles: {{child: {ETHEL}, parent: {THOMAS}}}\n  date: 1875\n'))
        fact = next(f for f in self.plan(claims=[BIRTH])['lives']['first']['facts'] if f['id'] == GIRL_BIRTH)
        self.assertEqual(fact['of'], 'Ethel Hartley')
        self.assertIn('birth of Ethel Hartley:', self.page('--claims', BIRTH, '--as', 'Tom'))

    def test_a_date_open_at_its_start_is_not_the_first_of_a_life(self):
        self.add(REGISTER, 'Deed', [THOMAS], claim(
            LATE_HOME, 'residence', 'Had a farm', [THOMAS], extra='  date: "[..1900]"\n'))
        dated = [f['id'] for f in self.plan(claims=[WORK])['lives']['first']['facts']]
        self.assertLess(dated.index(HOME), dated.index(LATE_HOME))
        self.assertLess(dated.index(LATE_HOME), dated.index(DEATH))


class TestDatesNoOneLifeCanHold(LivesCase):
    def test_two_births_point_at_what_to_move(self):
        """The hint in the record as it is, gone once the son's birth moves."""
        self.add_son_birth()
        self.assertEqual(self.dates('now', claims=[SON_BIRTH]), {'two-births': [(BIRTH, 'stays'), (SON_BIRTH, 'moves')]})
        plan = self.plan(claims=[SON_BIRTH])
        self.assertEqual((plan['dates']['first'], plan['dates']['second']), ([], []))
        page = self.part(self.page('--claims', SON_BIRTH, '--as', 'Tom'), 'DO THE DATES')
        self.assertIn('This split takes them apart', page)
        self.assertIn('two births that do not agree', page)
        self.assertIn(f'(1 May 1872) [{SON_BIRTH}], moves', page)
        self.assertIn('no dates in either life rule each other out', page)

    def test_two_births_that_both_stay_are_still_there(self):
        self.add_son_birth()
        self.assertEqual(self.dates('first', EXIT_WARNINGS, claims=[WORK]),
                         {'two-births': [(BIRTH, 'stays'), (SON_BIRTH, 'stays')]})
        page = self.part(self.page('--claims', WORK, '--as', 'Tom'), 'DO THE DATES')
        self.assertIn('Thomas Hartley, as divided:', page)
        self.assertIn('add its id to --claims', page)
        self.assertEqual(page.count('two births that do not agree'), 1, 'said once, not again of the record as it is')

    def test_ages_that_drift_are_one_birth(self):
        """"About 1840" and 1843 are how one man's census ages differ."""
        self.add_son_birth('1843')
        self.assertEqual(self.dates('now', claims=[WORK]), {})

    def test_the_second_person_married_before_he_was_born(self):
        self.add_son_birth()
        self.assertEqual(self.dates('second', EXIT_WARNINGS, claims=[SON_BIRTH, WED]),
                         {'married-before-born': [(WED, 'moves'), (SON_BIRTH, 'moves')]})
        page = self.part(self.page('--claims', f'{SON_BIRTH},{WED}', '--as', 'Tom'), 'DO THE DATES')
        self.assertIn('on a marriage record before being born', page)
        self.assertIn('leave it out', page)

    def test_a_home_after_the_death(self):
        self.add(LATE, '1920 census', [THOMAS], claim(
            LATE_HOME, 'residence', 'Living in Fairview', [THOMAS], extra='  date: 1920\n'))
        clash = {'life-after-death': [(DEATH, 'stays'), (LATE_HOME, 'stays')]}
        self.assertEqual(self.dates('first', claims=[WORK]), clash)
        self.assertEqual(self.dates('first', claims=[LATE_HOME]), {})
        self.assertEqual(set(self.dates('now', claims=[LATE_HOME])), {'life-after-death'})

    def test_born_after_his_own_childs_birth(self):
        """Ethel's birth is in a record that does not name him at all."""
        self.add_son_birth()
        self.add(LATE, 'Baptisms', [ETHEL], claim(GIRL_BIRTH, 'birth', 'Ethel born', [ETHEL], extra='  date: 1868\n'))
        found = self.dates('second', claims=[SON_BIRTH, CHILD])
        self.assertEqual(found, {'parent-born-after-child': [(GIRL_BIRTH, None), (SON_BIRTH, 'moves'), (CHILD, 'moves')]})
        page = self.part(self.page('--claims', f'{SON_BIRTH},{CHILD}', '--as', 'Tom'), 'DO THE DATES')
        self.assertIn('A parent would be younger than the child.', page)
        self.assertIn("a relative's", page)

    def test_a_moved_birth_that_does_not_fit_the_parent_says_to_leave_it_out(self):
        """What is wrong between the two is said with the first person, and the
        fact to look at is still the one that moves."""
        self.add(REGISTER, 'Bible page', [THOMAS, THOMAS_JR], claim(
            GIRL_BIRTH, 'relationship', 'Thomas Jr is a child of Thomas', [THOMAS_JR, THOMAS],
            extra=f'  subtype: child-of\n  roles: {{child: {THOMAS_JR}, parent: {THOMAS}}}\n'))
        self.add(LATE, 'His own Bible', [THOMAS], claim(
            SON_BIRTH, 'birth', 'Thomas born', [THOMAS], extra='  date: 1841\n'))
        self.assertIn((BIRTH, 'moves'), self.dates('first', EXIT_WARNINGS, claims=[BIRTH], to=THOMAS_JR)['parent-too-young'])
        page = self.part(self.page('--claims', BIRTH, '--to', THOMAS_JR), 'DO THE DATES')
        self.assertIn('leave it out', page)

    def test_what_the_receiver_has_already_counts(self):
        self.add(REGISTER, 'Birth register', [THOMAS_JR], claim(
            SON_BIRTH, 'birth', 'Thomas Jr born', [THOMAS_JR], extra='  date: 1872\n'))
        found = self.dates('second', EXIT_WARNINGS, claims=[WORK], to=THOMAS_JR)['life-before-birth']
        self.assertIn((WORK, 'moves'), found)
        self.assertIn((SON_BIRTH, 'theirs'), found)

    def test_the_receivers_estimate_rules_out_an_earlier_marriage(self):
        self.note('hartley__thomas_p-bbbbbbbbbb', 'birth: 1872')
        asked = {'claims': [WED], 'to': THOMAS_JR}
        self.assertEqual(self.dates('second', EXIT_WARNINGS, **asked)['married-before-born'],
                         [(WED, 'moves'), ('birth 1872', 'theirs')])
        page = self.page('--claims', WED, '--to', THOMAS_JR)
        dates = self.part(page, 'DO THE DATES')
        self.assertIn('birth: 1872 (an estimate, with no record), on the record of Thomas Hartley Jr', dates)
        self.assertNotIn('no dates in either life', dates)
        lines = self.part(page, 'THE TWO LIVES').splitlines()
        self.assertEqual(self.row(lines, 'Estimates'), ('birth: about 1840 (an estimate, with no record)',
                                                        'birth: 1872 (an estimate, with no record)'))
        estimate, = self.plan(**asked)['lives']['second']['estimates']
        self.assertEqual((estimate['id'], estimate['type'], estimate['date'], estimate['estimate']),
                         (None, 'birth', '1872', True))

    def test_the_fathers_birth_does_not_pass_for_the_sons_estimate(self):
        self.note('hartley__thomas_p-bbbbbbbbbb', 'birth: 1872')
        self.assertEqual(self.dates('second', EXIT_WARNINGS, claims=[BIRTH], to=THOMAS_JR)['two-births'],
                         [(BIRTH, 'moves'), ('birth 1872', 'theirs')])

    def test_a_year_he_put_down_himself_may_be_two_years_out(self):
        self.note('hartley__thomas_p-bbbbbbbbbb', 'birth: 1872')
        for year, clash in (1874, False), (1875, True), (1870, False), (1869, True):
            with self.subTest(year):
                self.add_son_birth(str(year))
                self.assertEqual('two-births' in self.dates('second', claims=[SON_BIRTH], to=THOMAS_JR), clash)

    def test_moving_a_clash_whole_to_a_third_birth_does_not_settle_it(self):
        self.add_son_birth('1872')
        self.add(LATE, 'Birth register, 1900', [THOMAS_JR], claim(
            GIRL_BIRTH, 'birth', 'Thomas Hartley Jr born', [THOMAS_JR], extra='  date: 1900\n'))
        births = next(i for i in self.plan(claims=[BIRTH, SON_BIRTH], to=THOMAS_JR)['dates']['now']
                      if i['kind'] == 'two-births')
        self.assertTrue(births['remains'])
        self.assertNotIn('takes them apart', self.page('--claims', f'{BIRTH},{SON_BIRTH}', '--to', THOMAS_JR))

    def test_a_dated_record_counts_before_the_estimate(self):
        self.note('hartley__thomas_p-aaaaaaaaaa', 'death: 1860')
        self.assertEqual(self.dates('first', claims=[WORK]), {})
        self.assertIn(('death 1860', 'stays'),
                      self.dates('first', EXIT_WARNINGS, claims=[DEATH])['life-after-death'])

    def test_a_childs_estimate_counts(self):
        self.note('hartley__ethel_p-eeeeeeeeee', 'birth: 1845')
        self.assertIn(('birth 1845', None), self.dates('first', EXIT_WARNINGS, claims=[WORK])['parent-too-young'])
        self.assertIn("birth of Ethel Hartley: 1845 (an estimate, with no record), a relative's",
                      self.page('--claims', WORK, '--as', 'Tom'))

    def test_a_childs_dated_birth_counts_before_the_estimate(self):
        self.note('hartley__ethel_p-eeeeeeeeee', 'birth: 1845')
        self.add(LATE, 'Baptisms', [ETHEL], claim(GIRL_BIRTH, 'birth', 'Ethel born', [ETHEL], extra='  date: 1890\n'))
        self.assertEqual(self.dates('first', claims=[WORK]), {}, 'her own dated birth counts instead')

    def test_records_a_year_or_two_apart_may_be_a_wrong_date(self):
        """Ordinary for one person, so he is not only told to move a fact."""
        self.add(LATE, 'Burial register', [THOMAS], claim(
            LATE_HOME, 'death', 'Thomas Hartley died', [THOMAS], extra='  date: 1916\n'))
        page = self.part(self.page('--claims', WORK, '--as', 'Tom'), 'DO THE DATES')
        self.assertIn('two deaths that do not agree', page)
        self.assertIn('One of the records may simply have a wrong date', page)
        self.assertNotIn('twice', page)

    def test_a_rejected_date_rules_nothing_out(self):
        self.add(REGISTER, 'Birth register', [THOMAS], claim(
            SON_BIRTH, 'birth', 'Thomas Hartley born', [THOMAS], 'rejected', '  date: 1872\n'))
        self.assertEqual(self.dates('now', claims=[WORK]), {})

    def test_nothing_wrong_is_said_too(self):
        page = self.part(self.page('--claims', WORK, '--as', 'Tom'), 'DO THE DATES')
        self.assertEqual(len(page.splitlines()), 2)
        self.assertIn('no dates in either life rule each other out', page)

    def test_it_comes_before_the_two_columns_and_those_before_what_moves(self):
        page = self.page('--claims', DEATH, '--as', 'Tom')
        order = [page.index(x) for x in ('LOOK FIRST', 'DO THE DATES', 'THE TWO LIVES', 'WHAT WOULD MOVE')]
        self.assertEqual(order, sorted(order))

    def test_every_rule_of_the_check_has_its_words_here(self):
        self.assertEqual(set(lint._PLAUSIBILITY_CODES) - set(person_split._CLASH_WORDS), set())


class TestTheSameInJson(LivesCase):
    def test_both_columns_and_the_dates(self):
        self.add_son_birth()
        out, _err = self.shown('--claims', SON_BIRTH, '--as', 'Tom Hartley', '--reason', 'x', '--json')
        data = json.loads(out)['data']
        fact, = data['lives']['second']['facts']
        self.assertEqual({k: fact[k] for k in ('id', 'date', 'place', 'source', 'source_title', 'status', 'part')}, {
            'id': SON_BIRTH, 'date': '1872-05-01', 'place': None, 'source': REGISTER, 'source_title': 'Birth register',
            'status': 'accepted', 'part': 'moves'})
        now, = data['dates']['now']
        self.assertEqual((now['kind'], now['remains'], [f['id'] for f in now['facts']]),
                         ('two-births', False, [BIRTH, SON_BIRTH]))
        self.assertNotIn(person_split.NEW_PERSON, out)

    def test_a_plan_with_nothing_to_look_at_is_still_clean(self):
        dora = 'p-hhhhhhhhhh'
        self.write('people/stubs/hartley__dora_p-hhhhhhhhhh.md', person_file(dora, 'Dora Hartley'))
        self.add(REGISTER, 'School list', [dora], claim(SON_BIRTH, 'event', 'At school', [dora]))
        self.add(LATE, 'School list 2', [dora], claim(LATE_HOME, 'event', 'Again', [dora]))
        self.plan(EXIT_CLEAN, pid=dora, as_name='Dora Cole', claims=[SON_BIRTH])


if __name__ == '__main__':
    unittest.main()
