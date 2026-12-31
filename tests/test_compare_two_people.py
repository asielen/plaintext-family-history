"""
test_compare_two_people.py - `fha compare P1 P2`: is this the same Thomas?
(TOOLING §7d "Two people side by side").

Two records of a Thomas Hartley, side by side. What cannot both be true of one
person comes first, a difference one person could have is never called a
clash, and the page never says which it is. Each test builds a small temp
archive, indexes it, and asks one question; expected answers come from the
rules TOOLING §7d states. Temp fixtures only; fictional people.

Run: py -3.14 -m pytest tests/test_compare_two_people.py -q
"""

import contextlib
import hashlib
import io
import json
import re
import shlex
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import compare
import confirm
import lint
from _lib import EXIT_CLEAN, EXIT_ERRORS, EXIT_FAILURE, EXIT_WARNINGS
from test_compare import ANN, BOB, TOM, TWIN, _Archive

HENRY = 'p-eeeeeeeeee'
WIFE = 'p-ffffffffff'
OTHER_HENRY = 'p-gggggggggg'
ADA = 'p-hhhhhhhhhh'
OTHER_ADA = 'p-jjjjjjjjjj'
CALEB = 'p-kkkkkkkkkk'


def _vital(ctype, pid, date=None, place=None, **extra):
    claim = {'type': ctype, 'persons': [pid], 'value': f'{ctype} of one person', **extra}
    if date:
        claim['date'] = date
    if place:
        claim['place_text'] = place
    return claim


def _parent(child, parent, **extra):
    return {'type': 'relationship', 'subtype': 'biological', 'persons': [child, parent],
            'roles': {'child': child, 'parent': [parent]}, 'value': 'parent and child', **extra}


def _wedding(a, b, date=None, **extra):
    claim = {'type': 'marriage', 'persons': [a, b], 'roles': {'spouse': [a, b]}, 'value': 'married', **extra}
    if date:
        claim['date'] = date
    return claim


class _Base(unittest.TestCase):
    def setUp(self):
        self.a = _Archive()
        self.addCleanup(self.a.cleanup)

    def cli(self, *args, build=True):
        """(exit code, text) from the command as he types it."""
        if build:
            self.a.build()
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = compare._standalone_main([*args, '--root', str(self.a.root)])
        return code, out.getvalue()

    def pair(self, one=TOM, two=TWIN, *options):
        code, text = self.cli(one, two, '--json', *options)
        self.assertEqual(code, EXIT_CLEAN, text)
        return json.loads(text)['data']

    @staticmethod
    def rows(data, section, topic):
        return [r for r in data[section] if r['topic'] == topic]

    def one_row(self, data, section, topic):
        rows = self.rows(data, section, topic)
        self.assertEqual(len(rows), 1, f'{topic} in {section}: {json.dumps(data, indent=1)}')
        for other in ('clashes', 'agree', 'differ', 'only_one'):
            if other != section:
                self.assertEqual(self.rows(data, other, topic), [], other)
        return rows[0]

    @staticmethod
    def cells(row):
        return [[e['text'] for e in row[side]] for side in 'ab']


class DatesAndPlacesTests(_Base):
    def test_two_exact_birth_dates_clash_and_come_first(self):
        self.a.source([_vital('birth', TOM, '1849-03-04')], title='Fairview register')
        self.a.source([_vital('birth', TWIN, '1852-06-12', status='suggested')], title='County index')
        row = self.one_row(self.pair(), 'clashes', 'birth')
        self.assertEqual(self.cells(row), [['4 March 1849'], ['12 June 1852']])
        self.assertEqual(row['b'][0]['records'][0]['source_title'], 'County index')
        _code, text = self.cli(TOM, TWIN, build=False)
        self.assertLess(text.index('Cannot both be true of one person'), text.index('What agrees'))
        self.assertIn('suggested', text)

    def test_a_census_age_that_drifts_is_a_difference_not_a_clash(self):
        """"About 1849" and 1852 do not overlap, yet one man's census ages
        drift that far, and the report's list of possible duplicates says so."""
        self.a.source([_vital('birth', TOM, '1849~')])
        self.a.source([_vital('birth', TWIN, '1852')])
        self.one_row(self.pair(), 'differ', 'birth')

    def test_dates_a_link_would_join_as_one_event_are_no_clash(self):
        """The rule of lint W174: twelve days are the old calendar beside the
        new, and an English winter before 1753 is written with either year.
        A day more than two weeks and it is two events."""
        for one, other, section in (('1868-04-05', '1868-04-17', 'differ'),
                                    ('1724-02-24', '1725-02-24', 'differ'),
                                    ('1868-04-05', '1868-04-20', 'clashes')):
            with self.subTest(one=one, other=other):
                self.a = _Archive()
                self.addCleanup(self.a.cleanup)
                self.a.person(HENRY, 'Henry Hartley', sex='M')
                self.a.person(CALEB, 'Caleb Hartley', sex='M')
                self.a.source([_vital('birth', TOM, one), _vital('death', HENRY, one), _parent(TOM, HENRY)])
                self.a.source([_vital('birth', TWIN, other), _vital('death', CALEB, other), _parent(TWIN, CALEB)])
                data = self.pair()
                self.one_row(data, section, 'birth')
                self.one_row(data, section, 'parents')

    def test_years_too_far_apart_to_be_drift_clash(self):
        self.a.source([_vital('birth', TOM, '1849~')])
        self.a.source([_vital('birth', TWIN, '1861~')])
        self.one_row(self.pair(), 'clashes', 'birth')

    def test_a_record_that_disagrees_with_itself_is_held_to_neither_year(self):
        self.a.source([_vital('birth', TOM, '1849')])
        self.a.source([_vital('birth', TOM, '1852')])
        self.a.source([_vital('birth', TWIN, '1852')])
        row = self.one_row(self.pair(), 'agree', 'birth')
        self.assertEqual(row['note'], 'Not every record agrees.')

    def test_an_exact_date_is_not_rescued_by_a_vague_one_beside_it(self):
        """Each side also has a census "about 1850", which the other's agrees
        with. The two exact birthdays still cannot both be his."""
        for pid, day in ((TOM, '1849-03-04'), (TWIN, '1850-06-12')):
            self.a.source([_vital('birth', pid, day)])
            self.a.source([_vital('birth', pid, '1850~')])
        self.one_row(self.pair(), 'clashes', 'birth')

    def test_an_open_date_never_counts_as_agreeing(self):
        self.a.source([_vital('birth', TOM, '../1880')])
        self.a.source([_vital('birth', TWIN, '1852')])
        self.one_row(self.pair(), 'differ', 'birth')

    def test_a_birthplace_or_a_place_of_death_never_rules_anyone_out(self):
        """Borders moved, and a clerk wrote the country for the town. Both
        wordings come first under what differs, for him to weigh."""
        for one, other in (('Russia', 'Suwałki, Poland'), ('Germany', 'Prussia'),
                           ('Virginia', 'West Virginia'), ('near Fairview', 'Fairview'),
                           ('Breton County, Kansas', 'Fairview, Kans.'),
                           ('Fairview, Kansas', 'Fairview, Missouri')):
            with self.subTest(one=one, other=other):
                self.a = _Archive()
                self.addCleanup(self.a.cleanup)
                self.a.person(TWIN, 'George Shaw')
                self.a.source([_vital('birth', TOM, place=one), _vital('death', TOM, place=other)])
                self.a.source([_vital('birth', TWIN, place=other), _vital('death', TWIN, place=one)])
                data = self.pair()
                self.assertEqual(data['clashes'], [])
                self.assertEqual([r['topic'] for r in data['differ']], ['birth-place', 'death-place', 'name'])
                self.assertEqual([self.cells(r) for r in data['differ'][:2]],
                                 [[[one], [other]], [[other], [one]]])
                self.assertEqual({r['note'] for r in data['differ'][:2]},
                                 {'Two places, or one place under two names: borders and names change.'})
        _code, text = self.cli(TOM, TWIN, build=False)
        self.assertIn('Cannot both be true of one person: nothing found.', text)

    def test_a_second_baptism_or_a_moved_grave_is_never_a_clash(self):
        self.a.source([_vital('baptism', TOM, '1849-05-01', 'Fairview, Kansas'),
                       _vital('burial', TOM, '1901-02-03', 'Fairview, Kansas')])
        self.a.source([_vital('baptism', TWIN, '1870-05-01', 'Lakeside, Ohio'),
                       _vital('burial', TWIN, '1911-02-03', 'Lakeside, Ohio')])
        data = self.pair()
        for topic in ('baptism', 'baptism-place', 'burial', 'burial-place'):
            with self.subTest(topic=topic):
                self.one_row(data, 'differ', topic)

    def test_an_estimate_on_the_record_is_read_and_marked_until_a_record_dates_it(self):
        self.a.person(TWIN, 'Thomas Hartley', birth='1852')
        self.a.source([_vital('birth', TOM, '1852')])
        row = self.one_row(self.pair(), 'agree', 'birth')
        self.assertEqual(self.cells(row)[1], ['1852 (an estimate, with no record)'])
        self.a.source([_vital('birth', TWIN, '1861')])
        row = self.one_row(self.pair(), 'clashes', 'birth')
        self.assertEqual(self.cells(row)[1], ['1861'])

    def test_two_homes_in_one_year_are_told_but_are_no_clash(self):
        """People were now and then counted twice, so it is for him to weigh."""
        self.a.source([_vital('residence', TOM, '1880-06-04', 'Fairview, Kansas')])
        self.a.source([_vital('residence', TWIN, '1880-06-10', 'Lakeside, Ohio')])
        row = self.one_row(self.pair(), 'differ', 'lived-one-year')
        self.assertEqual((row['label'], row['note']), ('Living in 1880', 'Two places in one year.'))

    def test_a_man_and_a_woman_clash(self):
        self.a.person(TOM, 'Thomas Hartley', sex='M')
        self.a.person(TWIN, 'Thomas Hartley', sex='F')
        self.assertEqual(self.cells(self.one_row(self.pair(), 'clashes', 'sex')), [['male'], ['female']])


class RelativesTests(_Base):
    def setUp(self):
        super().setUp()
        self.a.person(TOM, 'Thomas Hartley', sex='M')
        self.a.person(TWIN, 'Thomas Hartley', sex='M')
        self.a.person(ANN, 'Ann Hartley', sex='F')
        self.a.person(HENRY, 'Henry Hartley', sex='M')
        self.a.person(OTHER_HENRY, 'Henry Hartley', sex='M')
        self.a.person(CALEB, 'Caleb Hartley', sex='M')
        self.a.person(WIFE, 'Margaret Cole', sex='F')
        self.a.person(ADA, 'Ada Hartley', sex='F')
        self.a.person(OTHER_ADA, 'Ada Hartley', sex='F')

    def test_a_father_and_his_son_cannot_be_one_man(self):
        self.a.source([_parent(TWIN, TOM)])
        row = self.one_row(self.pair(), 'clashes', 'each-other')
        self.assertEqual(self.cells(row), [['father'], ['son']])
        self.assertTrue(row['a'][0]['records'])

    def test_a_grandfather_of_the_same_name_is_told_with_the_man_between(self):
        self.a.source([_parent(HENRY, TWIN)])
        self.a.source([_parent(TOM, HENRY)])
        row = self.one_row(self.pair(), 'clashes', 'each-other')
        self.assertEqual(self.cells(row), [['grandson'], ['grandfather']])
        self.assertEqual(row['note'], 'Through Henry Hartley.')

    def test_neighbors_on_one_record_are_two_people(self):
        self.a.source([{'type': 'relationship', 'subtype': 'neighbor', 'persons': [TOM, TWIN],
                        'value': 'neighbors'}])
        row = self.one_row(self.pair(), 'clashes', 'each-other')
        self.assertEqual(self.cells(row), [['neighbor'], ['neighbor']])

    def test_two_records_of_one_mans_son_are_not_two_brothers(self):
        """An import that brings Thomas in twice gives both the one father.
        That is a match, never a tie between the two of them."""
        self.a.source([_parent(TOM, HENRY)])
        self.a.source([_parent(TWIN, HENRY)])
        self.a.source([_parent(ADA, HENRY)])
        data = self.pair()
        self.assertEqual(data['clashes'], [])
        self.assertEqual(self.one_row(data, 'agree', 'parents')['label'], 'Father')
        for section in ('agree', 'only_one'):
            self.assertEqual(self.rows(data, section, 'siblings'), [])

    def test_fathers_of_one_name_who_are_grandfather_and_grandson_are_two_men(self):
        """No dates at all: only the man between them tells."""
        self.a.source([_parent(TOM, HENRY)])
        self.a.source([_parent(TWIN, OTHER_HENRY)])
        self.a.source([_parent(OTHER_HENRY, CALEB)])
        self.a.source([_parent(CALEB, HENRY)])
        for one, other in ((TOM, TWIN), (TWIN, TOM)):
            with self.subTest(one=one):
                row = self.one_row(self.pair(one, other), 'clashes', 'parents')
                self.assertEqual(row['note'], 'A person has one birth father, and these are two men: '
                                              'one descends from the other.')

    def test_two_fathers_who_might_be_one_man_are_no_clash(self):
        self.a.source([_parent(TOM, HENRY)])
        self.a.source([_parent(TWIN, CALEB)])
        row = self.one_row(self.pair(), 'differ', 'parents')
        self.assertIn('one birth father', row['note'])
        self.assertIn('recorded twice', row['note'])

    def test_an_uncle_and_his_nephew_have_fathers_who_cannot_be_one_man(self):
        """Tom's father is Caleb. The other Thomas's father is Henry, himself
        Caleb's son, so the two men are uncle and nephew."""
        self.a.source([_parent(TOM, CALEB)])
        self.a.source([_parent(HENRY, CALEB)])
        self.a.source([_parent(TWIN, HENRY)])
        row = self.one_row(self.pair(), 'clashes', 'parents')
        self.assertIn('two men', row['note'])

    def test_fathers_he_already_said_are_two_people_clash(self):
        self.a.source([_parent(TOM, HENRY)])
        self.a.source([_parent(TWIN, OTHER_HENRY)])
        self.a.build()
        with contextlib.redirect_stdout(io.StringIO()):
            confirm.run_dismiss(self.a.root, person_a=HENRY, person_b=OTHER_HENRY, not_same_person=True)
        self.assertIn('you noted', self.one_row(self.pair(), 'clashes', 'parents')['note'])

    def test_a_stepfather_beside_a_father_is_no_clash(self):
        self.a.source([_parent(TOM, HENRY)])
        self.a.source([_parent(TWIN, CALEB, subtype='step')])
        data = self.pair()
        self.assertEqual(data['clashes'], [])
        self.assertIn('Caleb Hartley [p-kkkkkkkkkk], step',
                      [t for r in self.rows(data, 'only_one', 'parents') for c in self.cells(r) for t in c])

    def test_one_name_on_two_relatives_agrees_and_says_how_to_compare_them(self):
        """A second import brings the whole family in twice, so the two
        Thomases have two Adas, not one."""
        self.a.source([_parent(ADA, TOM)])
        self.a.source([_parent(OTHER_ADA, TWIN)])
        row = self.one_row(self.pair(), 'agree', 'children')
        self.assertEqual([row['a'][0]['person'], row['b'][0]['person']], [ADA, OTHER_ADA])
        self.assertIn(f'fha compare {ADA} {OTHER_ADA}', row['note'])

    def test_a_relative_matched_by_another_name_says_which_and_middle_names_too(self):
        self.a.source([_parent(ADA, TOM)])
        self.a.source([_parent(OTHER_ADA, TWIN)])
        for one, other, said in (
                ({'name': 'Ada Shaw', 'name_at_birth': 'Ada Hartley'}, {'name': 'Ada Hartley'},
                 'Both have the name Ada Hartley.'),
                ({'name': 'Ada Jane Hartley'}, {'name': 'Ada Louise Hartley'},
                 'One name on two records. The middle names differ: Jane, Louise.')):
            with self.subTest(said=said):
                self.a.person(ADA, **one)
                self.a.person(OTHER_ADA, **other)
                note = self.one_row(self.pair(), 'agree', 'children')['note']
                self.assertTrue(note.startswith(f'{said} `'), note)
                self.assertTrue(note.endswith(f'fha compare {ADA} {OTHER_ADA}` sets those side by side.'), note)

    def test_two_adas_born_years_apart_are_not_offered_as_a_match(self):
        self.a.source([_parent(ADA, TOM), _vital('birth', ADA, '1875')])
        self.a.source([_parent(OTHER_ADA, TWIN), _vital('birth', OTHER_ADA, '1890')])
        self.one_row(self.pair(), 'only_one', 'children')

    def test_a_son_and_a_daughter_of_one_name_are_not_offered_as_a_match(self):
        self.a.person(ADA, 'Leslie Hartley', sex='M')
        self.a.person(OTHER_ADA, 'Leslie Hartley', sex='F')
        self.a.source([_parent(ADA, TOM)])
        self.a.source([_parent(OTHER_ADA, TWIN)])
        self.one_row(self.pair(), 'only_one', 'children')

    def test_a_junior_and_a_senior_among_relatives_are_not_offered_as_a_match(self):
        self.a.person(HENRY, 'Henry Hartley Jr.', sex='M')
        self.a.person(OTHER_HENRY, 'Henry Hartley Sr.', sex='M')
        self.a.source([_parent(HENRY, TOM)])
        self.a.source([_parent(OTHER_HENRY, TWIN)])
        row = self.one_row(self.pair(), 'only_one', 'children')
        self.assertEqual([row['a'][0]['person'], row['b'][0]['person']], [HENRY, OTHER_HENRY])

    def test_a_wife_both_name_agrees_with_each_records_wedding_date(self):
        self.a.source([_wedding(TOM, WIFE, '1872-06-04', place_text='Fairview, Kansas')])
        self.a.source([_wedding(TWIN, WIFE, '1872')])
        row = self.one_row(self.pair(), 'agree', 'spouses')
        self.assertEqual(self.cells(row), [
            ['Margaret Cole [p-ffffffffff], married 4 June 1872, Fairview, Kansas'],
            ['Margaret Cole [p-ffffffffff], married 1872']])

    def test_a_wedding_with_no_one_named_beside_him_still_shows_its_date(self):
        self.a.source([{'type': 'marriage', 'persons': [TOM], 'date': '1872', 'value': 'married'}])
        row = self.one_row(self.pair(), 'only_one', 'spouses')
        self.assertEqual(self.cells(row), [['someone not named, married 1872'], []])

    def test_two_wives_are_nothing_against_one_man(self):
        self.a.source([_wedding(TOM, WIFE, '1872')])
        self.a.source([_wedding(TWIN, ANN, '1885')])
        data = self.pair()
        self.assertEqual(data['clashes'], [])
        self.one_row(data, 'only_one', 'spouses')


class ImpossibleLifeTests(_Base):
    def test_one_dead_before_the_other_was_living_somewhere(self):
        self.a.source([_vital('death', TOM, '1880-05-03')], title='Death register')
        self.a.source([_vital('residence', TWIN, '1910', 'Lakeside, Ohio')], title='1910 census')
        row = self.one_row(self.pair(), 'clashes', 'joined-life')
        self.assertEqual(self.cells(row), [['died 3 May 1880'], ['residence 1910, Lakeside, Ohio']])
        self.assertEqual(row['b'][0]['records'][0]['source_title'], '1910 census')
        self.assertIn('after dying', row['note'])

    def test_one_living_somewhere_before_the_other_was_born(self):
        """How a father and a son of one name look."""
        self.a.source([_vital('birth', TOM, '1880-05-03')], title='Birth register')
        self.a.source([_vital('residence', TWIN, '1850', 'Lakeside, Ohio')], title='1850 census')
        row = self.one_row(self.pair(), 'clashes', 'joined-life')
        self.assertEqual(self.cells(row), [['born 3 May 1880'], ['residence 1850, Lakeside, Ohio']])
        self.assertEqual(row['b'][0]['records'][0]['source_title'], '1850 census')
        self.assertIn('before being born', row['note'])

    def test_a_census_just_before_a_birth_known_only_by_an_age_is_no_clash(self):
        """The 1860 census says he is 8, and the 1850 census has him aged 1."""
        self.a.source([_vital('birth', TOM, '1852~')], title='1860 census')
        self.a.source([_vital('census', TWIN, '1850')], title='1850 census')
        self.assertEqual(self.pair()['clashes'], [])
        self.a.source([_vital('residence', TWIN, '1845')], title='Deed')
        row = self.one_row(self.pair(), 'clashes', 'joined-life')
        self.assertEqual(self.cells(row), [['born about 1852'], ['residence 1845']])

    def test_a_record_that_only_names_someone_can_come_before_his_birth(self):
        self.a.person(HENRY, 'Henry Hartley', sex='M')
        self.a.person(WIFE, 'Margaret Cole', sex='F')
        self.a.source([_vital('birth', TOM, '1880~')])
        self.a.source([{'type': 'marriage', 'persons': [HENRY, WIFE, TWIN], 'date': '1850', 'value': 'married',
                        'roles': {'spouse': [HENRY, WIFE], 'child': [TWIN]}},
                       _vital('note', TWIN, '1850'), _vital('event', TWIN, '1850', subtype='probate')])
        self.assertEqual(self.pair()['clashes'], [])

    def test_one_life_of_more_than_a_hundred_and_twenty_years(self):
        self.a.source([_vital('birth', TOM, '1800')])
        self.a.source([_vital('death', TWIN, '1925')])
        row = self.one_row(self.pair(), 'clashes', 'joined-life')
        self.assertEqual(self.cells(row), [['born 1800'], ['died 1925']])
        self.assertEqual(row['note'], 'One person would have lived more than 120 years.')

    def test_a_widowers_two_wives_of_one_name(self):
        for pid in (TOM, TWIN):
            self.a.person(pid, 'Margaret Cole', sex='F')
        self.a.person(HENRY, 'Henry Hartley', sex='M')
        self.a.source([_vital('death', TOM, '1880'), _wedding(TOM, HENRY, '1870')])
        self.a.source([_wedding(TWIN, HENRY, '1885')])
        data = self.pair()
        self.assertEqual(self.cells(self.one_row(data, 'clashes', 'joined-life')), [['died 1880'], ['married 1885']])
        self.one_row(data, 'agree', 'spouses')

    def test_a_relatives_dates_stand_on_the_side_that_is_tied_to_them(self):
        self.a.person(ANN, 'Ann Hartley', sex='F')
        self.a.source([_vital('birth', TOM, '1870')])
        self.a.source([_parent(TWIN, ANN), _vital('death', ANN, '1865')])
        row = self.one_row(self.pair(), 'clashes', 'joined-life')
        self.assertEqual(self.cells(row), [['born 1870'], ['Ann Hartley [p-bbbbbbbbbb], died 1865']])

    def test_every_impossible_life_lint_knows_has_its_sentence(self):
        """A new rule added to lint must not stop the comparison."""
        self.assertEqual(set(compare.JOINED_LIFE_WORDS) | {'own-ancestor'}, set(lint._PLAUSIBILITY_CODES))


class NamesAndRecordsTests(_Base):
    def test_a_name_on_file_matches_and_a_close_spelling_only_differs(self):
        self.a.person(TWIN, 'Tom Hartley', name_variants=['Thomas Hartley'])
        self.one_row(self.pair(), 'agree', 'name')
        self.a.person(TWIN, 'Thomas Hartly')
        self.assertEqual(self.one_row(self.pair(), 'differ', 'name')['note'], 'Spelled almost the same.')
        self.a.person(TWIN, 'George Shaw')
        self.assertIn('No name', self.one_row(self.pair(), 'differ', 'name')['note'])

    def test_middle_names_that_differ_are_told_beside_a_name_that_agrees(self):
        for one, other, middles in (
                ('Thomas Edward Hartley', 'Thomas William Hartley', 'Edward, William'),
                ('THOMAS EDWARD HARTLEY', 'Thomas John William Hartley', 'Edward, John William'),
                ('Thomas Edward Hartley', 'Thomas E. Hartley', None),
                ('Thomas Edward Hartley', 'Thomas William Edward Hartley', None),
                ('Thomas Edward Hartley', 'Thomas Hartley', None),
                ('Thomas Edward van Hartley', 'Thomas van Hartley', None),
                ('Thomas "Tom" Hartley', 'Thomas Edward Hartley', None)):
            with self.subTest(one=one, other=other):
                self.a.person(TOM, one)
                self.a.person(TWIN, other)
                self.assertEqual(self.one_row(self.pair(), 'agree', 'name')['note'],
                                 middles and f'The middle names differ: {middles}.')

    def test_a_surname_she_had_at_another_time_is_no_middle_name(self):
        self.a.person(TOM, 'Margaret Cole Hartley', name_at_birth='Margaret Ann Cole')
        self.a.person(TWIN, 'Margaret Ann Hartley')
        self.assertIsNone(self.one_row(self.pair(), 'agree', 'name')['note'])

    def test_a_full_name_on_file_for_both_settles_the_middle_names(self):
        self.a.person(TOM, 'Thomas Edward Hartley', name_variants=['Thomas William Hartley'])
        self.a.person(TWIN, 'Thomas William Hartley')
        self.assertEqual(self.one_row(self.pair(), 'agree', 'name')['note'],
                         'Both have the name Thomas William Hartley.')

    def test_the_name_that_matched_is_told_when_it_is_not_the_main_one_of_both(self):
        self.a.person(TWIN, 'Margaret Cole')
        for field in ('name_at_birth', 'married_name', 'also_known_as', 'name_variants'):
            for typed, said in (('Margaret Cole', 'Both have the name Margaret Cole.'),
                                ('Margaret A. Cole', 'Margaret A. Cole matches Margaret Cole.')):
                with self.subTest(field=field, typed=typed):
                    many = field in ('also_known_as', 'name_variants')
                    self.a.person(TOM, 'Margaret Hartley', **{field: [typed] if many else typed})
                    row = self.one_row(self.pair(), 'agree', 'name')
                    self.assertEqual(self.cells(row), [['Margaret Hartley', typed], ['Margaret Cole']])
                    self.assertEqual(row['note'], said)

    def test_a_name_he_marked_private_matches_and_is_not_printed(self):
        self.a.person(TOM, 'Margaret Hartley', name_at_birth={'value': 'Margaret Cole', 'restricted': True})
        self.a.person(TWIN, 'Margaret Cole')
        row = self.one_row(self.pair(), 'agree', 'name')
        self.assertEqual(self.cells(row), [['Margaret Hartley'], ['Margaret Cole']])
        self.assertEqual(row['note'], 'A name you marked private matches.')

    def test_a_name_taken_off_a_record_since_the_last_index_is_not_called_private(self):
        self.a.person(TOM, 'Margaret Hartley', name_at_birth='Margaret Cole')
        self.a.person(TWIN, 'Margaret Cole')
        self.a.build()
        self.a.person(TOM, 'Margaret Hartley')
        _code, text = self.cli(TOM, TWIN, '--json', build=False)
        self.assertIn('index may be stale', text)
        row = self.one_row(json.loads(text[text.index('{'):])['data'], 'agree', 'name')
        self.assertEqual(row['note'], 'Another name on file matches.')

    def test_a_junior_and_a_senior_differ_since_a_man_is_both_in_his_time(self):
        self.a.person(TOM, 'Thomas Hartley Jr.')
        self.a.person(TWIN, 'Thomas Hartley Sr.')
        self.assertEqual(self.one_row(self.pair(), 'differ', 'name')['note'],
                         'One is written Jr, the other Sr.')

    def test_two_nameless_records_do_not_agree_on_a_name(self):
        for pid in (TOM, TWIN):
            self.a.person(pid, 'unknown')
        data = self.pair()
        self.assertEqual(self.rows(data, 'agree', 'name'), [])

    def test_a_record_that_names_both_is_listed_with_how_it_names_each(self):
        self.a.source([{'type': 'residence', 'persons': [TOM, TWIN], 'date': '1880', 'value': 'household',
                        'place_text': 'Fairview, Kansas',
                        'roles': {'head': TOM, 'household_member': [TWIN]}}], title='1880 census')
        row = self.pair()['shared_records'][0]
        self.assertEqual(row['label'], '1880 census [s-0000000001]')
        self.assertEqual(self.cells(row), [['residence (head)'], ['residence (household member)']])
        self.assertEqual(row['note'], 'One claim names them both.')

    def test_copies_of_one_record_are_one_record(self):
        """The county's copy was filed under one Thomas and the state's under
        the other, so their birth dates agree only as one witness does."""
        first = self.a.source([_vital('birth', TOM, '1849-03-04')], title='County copy')
        self.a.source([_vital('birth', TWIN, '1849-03-04')], title='State copy', copy_of=first)
        data = self.pair()
        self.assertEqual(data['shared_records'][0]['note'], 'Copies of one record.')
        self.assertEqual(self.one_row(data, 'agree', 'birth')['note'], 'One record gives both.')
        self.assertIsNotNone(data['too_little'])

    def test_one_page_on_another_site_agrees_and_two_pages_differ(self):
        self.a.person(TOM, 'Thomas Hartley', external_ids={'wikitree': 'Hartley-12', 'familysearch': 'KWAA-111'})
        self.a.person(TWIN, 'Thomas Hartley', external_ids={'wikitree': 'hartley-12', 'familysearch': 'KWBB-222'})
        data = self.pair()
        self.assertEqual([r['label'] for r in self.rows(data, 'agree', 'pages')], ['WikiTree'])
        self.assertEqual([r['label'] for r in self.rows(data, 'differ', 'pages')], ['FamilySearch'])

    def test_kinds_of_record_it_does_not_read_are_named(self):
        """A grandparent named with no parent between ties no one to him, so
        that record was not compared either, and he is told so."""
        self.a.source([{'type': 'occupation', 'persons': [TOM], 'value': 'miller'},
                       {'type': 'relationship', 'persons': [TOM, BOB], 'value': 'grandson',
                        'roles': {'grandchild': TOM, 'grandparent': [BOB]}},
                       _parent(TOM, ANN)])
        self.assertEqual(self.pair()['not_compared'], ['occupation', 'relationship'])


class TooLittleTests(_Base):
    def test_a_name_and_nothing_else(self):
        self.assertEqual(self.pair()['too_little'], 'Too little to tell. Nothing here rules out one person, '
                                                    'but only the name agrees.')

    def test_a_name_a_town_and_a_year_are_still_too_little(self):
        for pid in (TOM, TWIN):
            self.a.source([_vital('birth', pid, '1849', 'Fairview, Kansas')])
        self.assertIn('only the name, the birth date and a place agree', self.pair()['too_little'])

    def test_a_shared_wife_or_two_dates_are_enough_to_weigh(self):
        self.a.person(WIFE, 'Margaret Cole')
        for pid in (TOM, TWIN):
            self.a.source([_vital('birth', pid, '1849'), _vital('death', pid, '1901-02-03')])
        self.assertIsNone(self.pair()['too_little'])

    def test_a_clash_is_never_too_little(self):
        self.a.source([_vital('birth', TOM, '1849')])
        self.a.source([_vital('birth', TWIN, '1861')])
        self.assertIsNone(self.pair()['too_little'])

    def test_the_page_never_rules_and_never_scores(self):
        self.a.person(WIFE, 'Margaret Cole')
        for pid in (TOM, TWIN):
            self.a.source([_vital('birth', pid, '1849-03-04', 'Fairview, Kansas'), _wedding(pid, WIFE, '1872')])
        _code, text = self.cli(TOM, TWIN)
        self.assertIn('Cannot both be true of one person: nothing found.', text)
        for word in ('same person', 'score', 'likely', 'probably', '%'):
            self.assertNotIn(word, text.lower())


class ClosingCommandsTests(_Base):
    def commands(self, text):
        """The commands the page ends with, as fha reads them."""
        import argparse
        parser = argparse.ArgumentParser()
        confirm.register(parser.add_subparsers())
        lines = [line.strip() for line in text.splitlines() if re.match(r'\s*\.[\\/]fha ', line)]
        return [parser.parse_args(shlex.split(line, posix=True)[1:]) for line in lines]

    def test_it_ends_with_the_merge_and_the_note_that_they_are_two(self):
        self.a.source([_vital('birth', TWIN, '1849')])
        code, text = self.cli(TOM, TWIN)
        self.assertEqual(code, EXIT_CLEAN)
        merge, two = self.commands(text)
        # The record with more on it is the one a merge keeps.
        self.assertEqual((merge.person_merged, merge.into, merge.dry_run), (TOM, TWIN, True))
        self.assertEqual((two.person_a, two.person_b, two.not_same_person), (TOM, TWIN, True))
        self.assertTrue(text.rstrip().endswith('--not-same-person'))

    def test_the_merge_runs_as_it_is_printed(self):
        """PowerShell takes `<` and `>` for its own, so a pasted command that
        holds one does nothing but print an error."""
        self.a.source([_vital('birth', TWIN, '1849')])
        _code, text = self.cli(TOM, TWIN)
        line = next(line.strip() for line in text.splitlines() if ' confirm merge ' in line)
        self.assertNotRegex(line, '[<>]')
        self.assertIn('Put your own reason between the quotes.', text)
        before = {p: p.read_bytes() for p in self.a.root.rglob('*') if p.is_file()}
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = confirm._standalone_main([*shlex.split(line)[2:], '--root', str(self.a.root)])
        self.assertEqual(code, EXIT_CLEAN, out.getvalue())
        self.assertIn('one person recorded twice', out.getvalue())
        self.assertEqual({p: p.read_bytes() for p in self.a.root.rglob('*') if p.is_file()}, before)

    def test_a_merge_keeps_the_full_page_over_the_short_one(self):
        folder = self.a.root / 'people' / '010 Thomas Hartley'
        folder.mkdir()
        (folder / f'hartley__thomas_{TOM}.md').write_text(
            f'---\nid: {TOM}\nname: Thomas Hartley\nliving: false\ntier: curated\n---\n\n# Thomas Hartley\n',
            encoding='utf-8')
        next((self.a.root / 'people' / 'stubs').glob(f'*{TOM}.md')).unlink()
        self.a.source([_vital('birth', TWIN, '1849')])
        self.assertIn(f'merge {TWIN} --into {TOM} ', self.pair()['next']['merge'])

    def test_a_pair_he_said_are_two_people_says_when_and_how_to_take_it_back(self):
        self.a.build()
        with contextlib.redirect_stdout(io.StringIO()):
            confirm.run_dismiss(self.a.root, person_a=TOM, person_b=TWIN, not_same_person=True)
        self.assertIsNotNone(self.pair()['noted_as_two_people']['date'])
        _code, text = self.cli(TWIN, TOM)
        self.assertRegex(text, r'You noted on \d+ \w+ \d{4} that these are two different people\.')
        back, merge = self.commands(text)
        self.assertEqual({back.person_a, back.person_b}, {TOM, TWIN})
        self.assertEqual(merge.into, TWIN)


class RefusalTests(_Base):
    def test_one_record_twice_is_not_a_comparison(self):
        code, text = self.cli(TOM, TOM)
        self.assertEqual(code, EXIT_WARNINGS)
        self.assertIn('one record', text)

    def test_a_record_merged_into_the_other_says_so(self):
        self.a.person(TWIN, 'Thomas Hartley', status='merged', merged_into=TOM)
        code, text = self.cli(TOM, TWIN)
        self.assertEqual(code, EXIT_WARNINGS)
        self.assertIn(f'{TWIN} was merged into {TOM}, so there is one record to look at.', text)

    def test_a_fact_is_a_question_about_one_person(self):
        code, text = self.cli(TOM, TWIN, '--fact', 'birth')
        self.assertEqual(code, EXIT_ERRORS)
        self.assertIn('Leave it out', text)

    def test_names_work_and_a_name_two_people_carry_asks_which(self):
        self.a.person(BOB, 'Robert Shaw')
        code, _text = self.cli('Ann Hartley', 'Robert Shaw')
        self.assertEqual(code, EXIT_CLEAN)
        code, text = self.cli('Ann Hartley', 'Thomas Hartley', build=False)
        self.assertEqual(code, EXIT_ERRORS)
        self.assertIn(TWIN, text)
        self.assertIn('fha compare <p-id> <p-id>', text)

    def test_the_id_of_a_record_is_refused_and_a_missing_index_is_exit_three(self):
        code, _text = self.cli(TOM, 's-0000000001', build=False)
        self.assertEqual(code, EXIT_ERRORS)
        code, _text = self.cli(TOM, TWIN, build=False)
        self.assertEqual(code, EXIT_FAILURE)

    def test_it_changes_nothing_on_disk(self):
        self.a.source([_vital('birth', TOM, '1849')])
        self.a.build()

        def snapshot():
            return {str(p): (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns)
                    for p in sorted(self.a.root.rglob('*')) if p.is_file() and '.cache' not in p.parts}
        before = snapshot()
        self.cli(TOM, TWIN, build=False)
        self.assertEqual(before, snapshot())

    def test_accepted_only_leaves_out_what_waits_for_him(self):
        self.a.source([_vital('birth', TOM, '1849')])
        self.a.source([_vital('birth', TWIN, '1861', status='suggested')])
        self.one_row(self.pair(), 'clashes', 'birth')
        self.one_row(self.pair(TOM, TWIN, '--accepted-only'), 'only_one', 'birth')


if __name__ == '__main__':
    unittest.main()
