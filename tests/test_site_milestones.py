"""
The person page's timeline as the life in about twenty rows, one per fact
(TOOLING §12, "Life at a glance: one row per fact"; tools/site_milestones.py).

A well-documented ancestor's timeline ran to seventy lines: one per record,
so a dozen records of his birth made a dozen lines and forty newspaper items
buried his three marriages. A relative reading the page should see the life:
born, married, the towns, the work, the children, died, each once, with
"(14 records)" where fourteen record numbers were.

Run:  py -3.14 -m pytest tests/test_site_milestones.py -q
"""

from __future__ import annotations

import contextlib
import io
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / 'tools'))

from test_site import _Base, site  # noqa: E402  (tools/site.py, loaded by test_site)
import busy_person  # noqa: E402
import example_site  # noqa: E402
import site_milestones as sm  # noqa: E402
import site_trace  # noqa: E402
from _lib import edtf_bounds, load_fha_yaml  # noqa: E402
from test_site_changed import CENSUS_1880, _ArchiveCase  # noqa: E402

TOM = 'p-aaaaaaaaaa'
MAG = 'p-bbbbbbbbbb'
ETHEL = 'p-cccccccccc'
EZRA = 'p-dddddddddd'
JANE = 'p-eeeeeeeeee'


def _lines(page: str) -> list[str]:
    """Each timeline row as plain words: date, words, record count (not the
    age, which other tests hold)."""
    tl = page[page.index('<div class="timeline">'):]
    ends = [e for e in (tl.find('glance-note'), tl.find('<section id="records"')) if e != -1]
    tl = tl[:min(ends)] if ends else tl
    out = []
    for li in re.findall(r'<li[^>]*>(.*?)</li>', tl, re.S):
        li = re.sub(r'<sup.*?</sup>|<span class="tl-age">.*?</span>', '', li, flags=re.S)
        out.append(' '.join(re.sub(r'<[^>]+>', ' ', li).replace('&nbsp;', ' ').split()))
    return out


# - the words-only rules -

class JobWordTests(unittest.TestCase):
    def test_the_job_is_the_words_before_the_comma(self):
        self.assertEqual(sm.job_phrase('bookkeeper, Plains Junction Railroad'), 'bookkeeper')
        self.assertEqual(sm.job_phrase('Hartley, miller', names=['Hartley']), 'miller')
        # A record's own spelling of the surname is not a trade.
        names = ['Thomas Edward Hartley', 'Hartley', 'Thomas']
        for value, job in (('Thomas Hartly, 16, was logging in Millbrook', None),
                           ('Thomas Hartly, farmer', 'farmer'),
                           ('Thomas E. Hartly, 40, farmer', 'farmer'),
                           ('Thomas E. Hartly was a farmer', 'farmer'),
                           ('Thomas Denton, 16, was logging', None),
                           ('Thomas Hartly, born at Millbrook, was a clerk', None),
                           ('Thomas Miller, 16, Millbrook', 'miller'),
                           ('Thomas Sailor, Millbrook', 'sailor'),
                           ('Thomas Hartly; farmer', 'farmer'),
                           ('Thomas Hartly Jr., farmer', 'farmer'),
                           ('Thomas Hartly (16), logging', None),
                           # After the surname, a word is a trade, age or not.
                           ('Hartley Logger, 45, Millbrook', 'logger'),
                           ('Thomas Edward Hartley Sailor, 24', 'sailor')):
            with self.subTest(value=value):
                self.assertEqual(sm.job_phrase(value, names=names), job)
        # Two surnames a letter apart can be a surname and a trade.
        self.assertEqual(sm.job_phrase('Thomas Potter, Millbrook',
                                       names=['Thomas Porter', 'Thomas']), 'potter')
        self.assertEqual(sm.job_phrase('Clerk of the district court in Millbrook'),
                         'clerk of the district court')
        self.assertEqual(sm.job_phrase('hardware dealer'), 'hardware dealer')

    def test_a_sentence_gives_a_job_only_from_the_fixed_list(self):
        self.assertEqual(sm.job_phrase('appointed postmaster of Stowbridge'), 'postmaster')
        self.assertIsNone(sm.job_phrase('has opened his mill for the season'))
        self.assertIsNone(sm.job_phrase('is hauling grain to the elevator'))

    def test_a_newspaper_sentence_gives_no_job(self):
        # A newspaper's sentence names many jobs it does not give the person.
        self.assertIsNone(sm.job_phrase('has been named a judge of the township election',
                                        sentences=False))
        self.assertEqual(sm.job_phrase('teacher', sentences=False), 'teacher')

    def test_a_hired_hand_is_a_job(self):
        # A census "hired man" is a job, though "hired" reads like a verb.
        self.assertEqual(sm.job_phrase('hired man'), 'hired man')
        self.assertEqual(sm.job_phrase('Hired hand for Margaret Cole'), 'hired hand')
        self.assertIsNone(sm.job_phrase('opened a store'))

    def test_a_census_non_job_is_no_job(self):
        # A census writes what a person did all day, job or not.
        for words in ('at home', 'At School', 'scholar', 'none', 'None.', 'keeping house',
                      'Keeps house', 'housekeeping', 'housework', 'own means',
                      'living on own means', 'retired', 'retired farmer', 'unemployed',
                      'invalid', 'pauper', 'inmate', 'student', 'housewife'):
            self.assertIsNone(sm.job_phrase(words), words)
        # A housekeeper is paid; that is a job.
        self.assertEqual(sm.job_phrase('housekeeper'), 'housekeeper')

    def test_a_relation_is_no_job(self):
        for words in ('son of a miller', 'Daughter of the late Ezra Hartley, miller',
                      'wife of a farmer', 'widow of Ezra Hartley, blacksmith',
                      'child of a merchant'):
            self.assertIsNone(sm.job_phrase(words), words)

    def test_a_relatives_job_is_no_job(self):
        # A census's "farmer's wife" is the wife of a farmer, not a farmer.
        for words in ("farmer's wife", "Butcher's son", "miller's widow", "wife, farmer",
                      'a farmer, his wife'):
            self.assertIsNone(sm.job_phrase(words), words)

    def test_master_is_a_job_word(self):
        for words in ('master mariner', 'harbor master', 'station master', 'master carpenter'):
            self.assertEqual(sm.job_phrase(words), words)

    def test_capitals_of_an_initialism_stay(self):
        self.assertEqual(sm.job_phrase('US Marshal'), 'US Marshal')
        self.assertEqual(sm.job_phrase('IRS agent'), 'IRS agent')
        self.assertEqual(sm.job_phrase('M.D.'), 'M.D.')
        self.assertEqual(sm.job_phrase('Miller'), 'miller')

    def test_a_sentence_about_someone_else_gives_no_job(self):
        # The fixed list reads a job only when no relation or other person
        # comes before it.
        for words in ('His father was a farmer', 'his brother is a blacksmith in Ashford',
                      'lives with her husband, a carpenter', 'son-in-law of Ezra Hartley, merchant',
                      'boarded with Ezra Hartley, blacksmith'):
            self.assertIsNone(sm.job_phrase(words), words)
        self.assertEqual(sm.job_phrase('appointed postmaster of Stowbridge'), 'postmaster')

    def test_his_surname_can_be_his_job(self):
        # John Miller, miller: his name is taken off only when words follow.
        self.assertEqual(sm.job_phrase('miller', names=['John Miller', 'Miller', 'John']),
                         'miller')
        self.assertEqual(sm.job_phrase('Miller, carpenter', names=['Miller']), 'carpenter')

    def test_initials_and_surname_are_his_name_not_his_job(self):
        names = ['John Quincy Hartley', 'John Hartley', 'John', 'Hartley']
        text = ('J. Q. Hartley, newly elected Clerk of the District Court, was to take '
                'office on 11 January 1875')
        self.assertEqual(sm.job_phrase(text, names), 'clerk')
        for form in ('J. Q. Hartley', 'J.Q. Hartley', 'J. Hartley'):
            self.assertIsNone(sm.job_phrase(form, names), form)
            self.assertEqual(sm.job_phrase(f'{form}, miller', names), 'miller', form)
        self.assertEqual(sm.job_phrase('Hartley, miller', names), 'miller')
        # No job in the value: the claim's subtype says it, else nothing.
        self.assertEqual(sm.job_phrase('J. Q. Hartley', names, subtype='school-teacher'),
                         'school teacher')
        self.assertIsNone(sm.job_phrase('J. Q. Hartley', names, subtype=''))

    def test_a_membership_written_with_initials_names_the_lodge(self):
        self.assertEqual(sm.org_of('J. Q. Hartley, member, Fairview Masonic Lodge No. 12',
                                   ['John Quincy Hartley', 'Hartley']),
                         'Fairview Masonic Lodge No. 12')

    def test_married_surname_before_a_comma_and_titles_before_the_name(self):
        names = ['Mary Hartley', 'Mary Cole', 'Thomas Hartley', 'Hartley']
        self.assertEqual(sm.job_phrase('Mary Hartley Cole, bookkeeper', names), 'bookkeeper')
        self.assertEqual(sm.org_of('Mary Hartley Cole, member of the DAR', names), 'DAR')
        self.assertEqual(sm.job_phrase('Dr. T. Hartley, physician', names), 'physician')
        self.assertEqual(sm.job_phrase('Rev. Thomas Hartley, pastor of the Fairview church',
                                       names), 'pastor of the Fairview church')
        self.assertEqual(sm.job_phrase('Mrs. Mary Hartley, milliner', names), 'milliner')

    def test_a_job_word_after_the_name_is_not_a_surname_and_suffixes_go(self):
        names = ['Thomas Hartley', 'Hartley']
        self.assertEqual(sm.job_phrase('Thomas Hartley Farmer, Millbrook', names), 'farmer')
        self.assertEqual(sm.job_phrase('Thomas Hartley Teacher, Fairview school', names),
                         'teacher')
        for job in ('Sailor', 'Soldier', 'Rancher', 'Forester'):
            self.assertEqual(sm.job_phrase(f'Thomas Hartley {job}, Millbrook', names),
                             job.lower())
        self.assertEqual(sm.job_phrase('Thomas Hartley Sr., farmer', names), 'farmer')
        self.assertEqual(sm.job_phrase('Thomas Hartley III, miller', names), 'miller')

    def test_maiden_plus_married_name_is_not_a_job(self):
        names = ['Mary Hartley']
        self.assertEqual(sm.job_phrase('Mary Hartley Cole worked as a bookkeeper, per the '
                                       '1940 census', names), 'bookkeeper')
        self.assertEqual(sm.job_phrase('Mary Hartley worked as a bookkeeper, per the 1940 '
                                       'census', names), 'bookkeeper')
        self.assertEqual(sm.job_phrase('Cole worked as a bookkeeper'), 'bookkeeper')
        self.assertIsNone(sm.job_phrase('Cole was in the county', sentences=False))

    def test_one_job_spelled_two_ways_is_one_key(self):
        self.assertEqual(sm.job_key('clerk of the district court'),
                         sm.job_key('Clerk of District Court'))
        self.assertEqual(sm.job_key('Hardware-dealer'), sm.job_key('hardware dealer'))
        self.assertNotEqual(sm.job_key('clerk'), sm.job_key('clerk of the district court'))

    def test_the_article(self):
        self.assertEqual(sm.with_article('miller'), 'a miller')
        self.assertEqual(sm.with_article('engineer'), 'an engineer')
        self.assertEqual(sm.with_article('hired hand'), 'a hired hand')
        self.assertEqual(sm.with_article('union organizer'), 'a union organizer')
        self.assertEqual(sm.with_article('clerk of the district court'),
                         'clerk of the district court')
        self.assertEqual(sm.with_article('the town clerk'), 'the town clerk')
        self.assertEqual(sm.with_article('farm laborers'), 'farm laborers')
        self.assertEqual(sm.with_article('Justice of the Peace'), 'Justice of the Peace')
        # An initialism takes its article by the sound of its first letter.
        self.assertEqual(sm.with_article('US Marshal'), 'a US Marshal')
        self.assertEqual(sm.with_article('IRS agent'), 'an IRS agent')
        self.assertEqual(sm.with_article('RN'), 'an RN')
        self.assertEqual(sm.with_article('M.D.'), 'an M.D.')

    def test_event_words(self):
        self.assertEqual(sm.event_words('court-case'), 'Court case')
        self.assertEqual(sm.event_words('bar-mitzvah', 'in X'), 'Bar mitzvah in X')
        self.assertEqual(sm.event_words('social-security-application', 'in Baltimore'),
                         'Social security application in Baltimore')
        self.assertEqual(sm.event_words('visit', 'in Pellham', 'Pellham'), 'Visited Pellham')
        self.assertEqual(sm.event_words('visit'), 'Visit')


class SchoolTests(unittest.TestCase):
    def test_a_college_and_its_degree(self):
        self.assertEqual(sm.school_of('Kansas State University, BA History, 1903'),
                         {'school': 'Kansas State University', 'degree': 'BA History',
                          'rank': 2, 'graduated': True})

    def test_a_high_school_ranks_below_a_college(self):
        found = sm.school_of('graduated from Millbrook High School, 1899')
        self.assertEqual((found['school'], found['rank'], found['graduated']),
                         ('Millbrook High School', 1, True))

    def test_a_degree_name_with_of_is_not_the_school(self):
        found = sm.school_of('John Hartley received a master of arts degree from the '
                             'University of Ohio in 1865')
        self.assertEqual((found['school'], found['degree'], found['graduated']),
                         ('the University of Ohio', 'master of arts', True))
        found = sm.school_of('John Hartley received a bachelor of science from Fairview College')
        self.assertEqual((found['school'], found['degree']),
                         ('Fairview College', 'bachelor of science'))
        found = sm.school_of('graduated from the University of Ohio')
        self.assertEqual((found['school'], found['degree']), ('the University of Ohio', None))
        found = sm.school_of('studied at the State Normal School at Easton')
        self.assertEqual(found['school'], 'the State Normal School at Easton')

    def test_the_school_is_the_name_not_a_generic_school_word(self):
        for words, school in (
                ('attended school at Fairview Academy', 'Fairview Academy'),
                ('went to school at Millbrook High School', 'Millbrook High School'),
                ('went to high school at Millbrook High School', 'Millbrook High School'),
                ('attended night school at the YMCA', 'the YMCA'),
                ('attended the Academy at Fairview', 'Fairview')):
            self.assertEqual(sm.school_of(words)['school'], school, words)

    def test_grade_school_and_no_school_make_no_row(self):
        self.assertIsNone(sm.school_of('finished the eighth grade at the district school'))
        self.assertIsNone(sm.school_of('could read and write'))


class ServiceTests(unittest.TestCase):
    def test_what_a_military_record_says(self):
        self.assertEqual(sm.service_kind('enlisted in Company B'), 'enlisted')
        self.assertEqual(sm.service_kind('mustered out at Nashville'), 'discharged')
        self.assertEqual(sm.service_kind('private, Company B, Civil War'), 'served')

    def test_draft_pension_and_soldiers_home_are_no_service(self):
        for words in ('registered for the draft', 'World War I draft registration',
                      'pension application', "admitted to the soldiers' home"):
            self.assertIsNone(sm.service_kind(words), words)

    def test_the_war_named(self):
        self.assertEqual(sm.war_name('Served in the Civil War'), 'Civil War')
        self.assertEqual(sm.war_name('private, War of 1812'), 'War of 1812')
        self.assertEqual(sm.war_name('drafted, World War I'), 'World War I')
        self.assertIsNone(sm.war_name('private, Company B'))

    def test_a_naturalization_is_no_arrival(self):
        self.assertTrue(sm.is_naturalization('naturalized at Millbrook'))
        self.assertTrue(sm.is_naturalization('filed first papers'))
        self.assertFalse(sm.is_naturalization('arrived at New York on the Elbe'))


class DateWordsTests(unittest.TestCase):
    def test_the_shapes_a_row_words_its_own_way(self):
        self.assertEqual(sm.milestone_date_words('1858/1859'), '1858 or 1859')
        self.assertEqual(sm.milestone_date_words('1922~/1923~'), 'about 1922')
        self.assertEqual(sm.milestone_date_words('1871-02/1871-05'), '1871')
        self.assertEqual(sm.milestone_date_words('1871-01-10/1871-12-20'), '1871')
        self.assertEqual(sm.milestone_date_words('1840/1852'), 'between 1840 and 1852')
        self.assertEqual(sm.before_words('on or before 15 February 1871'),
                         'before 15 February 1871')

    def test_other_dates_keep_the_sites_words(self):
        # A span inside one year under three months keeps its detail
        # ("February or March 1871"): the site's own words.
        for raw in ('1871-02-15', '1871', '1840/1843', '[..1871-02-15]', '',
                    '1871-02/1871-03', '1871-02-15/1871-02-20', '1871-11-20/1872-01-10'):
            self.assertIsNone(sm.milestone_date_words(raw), raw)

    def test_counts(self):
        self.assertEqual(sm.count_words(14), '(14 records)')
        self.assertEqual(sm.number_word(4), 'four')
        self.assertEqual(sm.number_word(14), '14')


def _row(rule, when='1900', records=1, **kw):
    return dict(rule=rule, when=when, records=records, **kw)


class DropOrderTests(unittest.TestCase):
    """`fit_rows`: the owner's drop order, one step at a time."""

    def test_a_short_life_keeps_every_row(self):
        rows = [_row(sm.BIRTH), _row(sm.BAPTISM), _row(sm.WORK)]
        kept, ran, dropped = sm.fit_rows(rows, limit=3)
        self.assertEqual((kept, ran, dropped), (rows, [], []))

    def test_the_baptism_goes_first_when_there_is_a_birth(self):
        rows = [_row(sm.BIRTH), _row(sm.BAPTISM), _row(sm.WORK), _row(sm.WORK, '1910')]
        kept, ran, dropped = sm.fit_rows(rows, limit=3)
        # The first step (memberships and his own events) finds none.
        self.assertEqual(ran, ['memberships and events', 'baptism'])
        self.assertEqual([r['rule'] for r, _s in dropped], [sm.BAPTISM])

    def test_a_baptism_with_no_birth_stays(self):
        rows = [_row(sm.BAPTISM), _row(sm.DEATH), _row(sm.SCHOOL, rank=1),
                _row(sm.SCHOOL, '1905', rank=2)]
        kept, ran, _dropped = sm.fit_rows(rows, limit=3)
        self.assertIn(rows[0], kept)
        self.assertEqual(ran, ['memberships and events', 'baptism', 'jobs', 'schools'])

    def test_jobs_go_fewest_records_first_and_the_two_best_stay(self):
        jobs = [_row(sm.WORK, '1870', 1, n='a'), _row(sm.WORK, '1880', 5, n='b'),
                _row(sm.WORK, '1890', 2, n='c'), _row(sm.WORK, '1900', 3, n='d')]
        kept, _ran, dropped = sm.fit_rows([_row(sm.BIRTH)] + jobs, limit=2)
        self.assertEqual([r['n'] for r, _s in dropped if _s == 'jobs'], ['a', 'c'])
        self.assertEqual(sorted(r.get('n') for r in kept if r['rule'] == sm.WORK), ['b', 'd'])

    def test_schools_below_the_highest_go(self):
        rows = [_row(sm.SCHOOL, '1895', rank=1, n='high'), _row(sm.SCHOOL, '1903', rank=2, n='college'),
                _row(sm.BIRTH)]
        kept, _ran, _dropped = sm.fit_rows(rows, limit=2)
        self.assertEqual([r.get('n') for r in kept if r['rule'] == sm.SCHOOL], ['college'])

    def test_short_stays_go_shortest_first(self):
        rows = [_row(sm.HOME, '1870', stay_years=1, n='one'), _row(sm.HOME, '1880', stay_years=0, n='zero'),
                _row(sm.HOME, '1890', stay_years=10, n='ten'), _row(sm.BIRTH)]
        kept, ran, dropped = sm.fit_rows(rows, limit=3)
        self.assertEqual([r['n'] for r, _s in dropped], ['zero'])
        self.assertEqual(ran[-1], 'short stays')

    def test_memberships_and_his_own_events_go_first(self):
        rows = [_row(sm.BIRTH), _row(sm.BAPTISM), _row(sm.MEMBERSHIP, '1882', 2, n='lodge'),
                _row(sm.OWN_EVENT, '1883', 1, n='trip'), _row(sm.WORK)]
        kept, ran, dropped = sm.fit_rows(rows, limit=4)
        self.assertEqual(ran, ['memberships and events'])
        self.assertEqual([r['n'] for r, _s in dropped], ['trip'])
        kept, ran, dropped = sm.fit_rows(rows, limit=2)
        self.assertEqual([r.get('n') or r['rule'] for r, _s in dropped],
                         ['trip', 'lodge', sm.BAPTISM, sm.WORK][:len(dropped)])
        self.assertEqual(ran[:2], ['memberships and events', 'baptism'])

    def test_children_fold_last_and_birth_marriage_death_never_go(self):
        never = [_row(sm.BIRTH), _row(sm.MARRIAGE), _row(sm.DEATH)]
        kids = [_row(sm.FAMILY, str(1870 + n), kid=True) for n in range(3)]

        def fold(rows):
            return [r for r in rows if not r.get('kid')] + [_row(sm.CHILDREN, '1870')]
        kept, ran, _dropped = sm.fit_rows(never + kids, limit=2, fold_children=fold)
        self.assertEqual(ran, list(sm.DROP_STEPS))
        for r in never:
            self.assertIn(r, kept)
        self.assertEqual(len(kept), 4)   # still over: a life past every step keeps its rows


# - the rows a page shows -

class _Seeded(_Base):
    """A seeded archive: Thomas Hartley, born 1840, and what is said of him."""

    def setUp(self):
        super().setUp()
        # These tests read the timeline's rows, so the person gets the full
        # layout whatever the count of their facts (#838).
        (self.archive_root / 'fha.yaml').write_text(
            'roots: {}\npromotion:\n  claims_threshold: 1\n', encoding='utf-8')

    def _claim(self, cid, sid, ctype, value, **kw):
        self._seed_claim(cid, sid, ctype, value, **kw)
        if kw.get('date_edtf'):
            lo, hi = edtf_bounds(kw['date_edtf'])
            self.conn.execute('UPDATE claims SET date_min = ?, date_max = ? WHERE id = ?',
                              (lo, hi, cid))

    def _source(self, n, title, kind='vital-record', **kw):
        sid = f's-{n:010d}'
        self._seed_source(sid, title, source_type=kind, **kw)
        return sid

    def _thomas(self):
        self._seed_person(TOM, 'Thomas Hartley', surname='Hartley')
        s = self._source(1, 'Birth register', people=(TOM,))
        self._claim('c-0000000001', s, 'birth', 'Thomas Hartley born', date_edtf='1840-03-14',
                    place_text='Millbrook', persons=(TOM,), roles={TOM: 'child'})

    def _page(self, linked=False):
        self._run(linked=linked)
        return _lines(self._read(f'persons/{TOM}.html'))


class VitalRowTests(_Seeded):
    def test_a_birth_is_one_row_counting_the_records_that_agree(self):
        self._thomas()
        for n in (2, 3):
            s = self._source(n, f'Census {n}', kind='census', people=(TOM,))
            self._claim(f'c-000000000{n}', s, 'birth', 'Thomas Hartley born',
                        date_edtf='1840-03-14', place_text='Millbrook', persons=(TOM,),
                        roles={TOM: 'child'})
        # A record that gives another year is not counted with them.
        s = self._source(4, 'Pension file', kind='military-record', people=(TOM,))
        self._claim('c-0000000004', s, 'birth', 'Thomas Hartley born', date_edtf='1842',
                    persons=(TOM,), roles={TOM: 'child'})
        lines = self._page()
        births = [x for x in lines if 'Born' in x]
        self.assertEqual(births, ['14 March 1840 Born in Millbrook (3 records)'], lines)

    def test_each_marriage_is_one_row(self):
        self._thomas()
        self._seed_person(MAG, 'Margaret Cole', surname='Cole', sex='F')
        self._seed_person(JANE, 'Jane Webb', surname='Webb', sex='F')
        s = self._source(2, 'Marriage register', people=(TOM, MAG, JANE))
        self._claim('c-0000000002', s, 'marriage', 'Thomas Hartley and Margaret Cole married',
                    date_edtf='1862-05-01', place_text='Millbrook', persons=(TOM, MAG),
                    roles={TOM: 'spouse', MAG: 'spouse'})
        s = self._source(3, 'Newspaper notice', kind='newspaper', people=(TOM, MAG))
        self._claim('c-0000000003', s, 'marriage', 'Thomas Hartley and Margaret Cole married',
                    date_edtf='1862-05-01', place_text='Millbrook', persons=(TOM, MAG),
                    roles={TOM: 'spouse', MAG: 'spouse'})
        s = self._source(4, 'Second marriage register', people=(TOM, JANE))
        self._claim('c-0000000004', s, 'marriage', 'Thomas Hartley and Jane Webb married',
                    date_edtf='1880-09-12', place_text='Stowbridge', persons=(TOM, JANE),
                    roles={TOM: 'spouse', JANE: 'spouse'})
        lines = self._page()
        wed = [x for x in lines if 'Married' in x]
        self.assertEqual(wed, ['1 May 1862 Married Margaret Cole in Millbrook (2 records)',
                               '12 September 1880 Married Jane Webb in Stowbridge'], lines)

    def test_a_marriage_record_naming_no_one_still_shows_the_marriage(self):
        self._thomas()
        s = self._source(2, 'Pension affidavit', kind='military-record', people=(TOM,))
        self._claim('c-0000000002', s, 'marriage', 'swore he was married in June 1864',
                    date_edtf='1864-06', place_text='Ashford', persons=(TOM,),
                    roles={TOM: 'spouse'})
        lines = self._page()
        self.assertIn('June 1864 Married in Ashford', lines)

    def test_a_nameless_record_folds_as_key_facts_folds_it(self):
        # A pension affidavit's "married in 1862" is his marriage to Margaret
        # (Key facts' `_marriage_fold`): one row counting it, never a second
        # "Married" row.
        self._thomas()
        self._seed_person(MAG, 'Margaret Cole', surname='Cole', sex='F')
        s = self._source(2, 'Marriage register', people=(TOM, MAG))
        self._claim('c-0000000002', s, 'marriage', 'Thomas Hartley and Margaret Cole married',
                    date_edtf='1862-05-01', place_text='Millbrook', persons=(TOM, MAG),
                    roles={TOM: 'spouse', MAG: 'spouse'})
        s = self._source(3, 'Pension affidavit', kind='military-record', people=(TOM,))
        self._claim('c-0000000003', s, 'marriage', 'swore he was married in 1862',
                    date_edtf='1862~', persons=(TOM,), roles={TOM: 'spouse'})
        lines = self._page()
        self.assertEqual([x for x in lines if 'Married' in x],
                         ['1 May 1862 Married Margaret Cole in Millbrook (2 records)'], lines)

    def test_an_arrival_is_a_row_and_a_naturalization_none(self):
        self._thomas()
        s = self._source(2, 'Passenger list', kind='immigration', people=(TOM,))
        self._claim('c-0000000002', s, 'immigration', 'arrived on the Elbe',
                    date_edtf='1866-06-02', place_text='New York', persons=(TOM,))
        s = self._source(3, 'Naturalization', kind='court-record', people=(TOM,))
        self._claim('c-0000000003', s, 'immigration', 'naturalized at Millbrook',
                    date_edtf='1872', persons=(TOM,))
        lines = self._page()
        self.assertIn('2 June 1866 Arrived in New York', lines)
        self.assertFalse([x for x in lines if '1872' in x], lines)

    def test_a_date_no_year_reads_from_makes_no_row_and_the_page_builds(self):
        self._thomas()
        s = self._source(2, 'Family notes', kind='other', people=(TOM,))
        self._seed_claim('c-0000000002', s, 'occupation', 'farmer', date_edtf='sometime',
                         date_min='', persons=(TOM,))
        lines = self._page()
        self.assertEqual(lines, ['14 March 1840 Born in Millbrook'])

    def test_an_undated_record_makes_no_row(self):
        self._thomas()
        s = self._source(2, 'Family notes', kind='other', people=(TOM,))
        self._claim('c-0000000002', s, 'occupation', 'farmer', persons=(TOM,))
        lines = self._page()
        self.assertFalse([x for x in lines if 'farmer' in x], lines)


class DoingRowTests(_Seeded):
    def test_a_census_job_is_a_row_and_a_lone_newspaper_job_none(self):
        self._thomas()
        s = self._source(2, '1870 census', kind='census', people=(TOM,))
        self._claim('c-0000000002', s, 'occupation', 'bookkeeper, Plains Junction Railroad',
                    date_edtf='1870-06-14', place_text='Millbrook', persons=(TOM,))
        s = self._source(3, 'Courier', kind='newspaper', people=(TOM,))
        self._claim('c-0000000003', s, 'occupation', 'has opened a store on Main Street',
                    date_edtf='1875-05-01', place_text='Millbrook', persons=(TOM,))
        lines = self._page()
        self.assertIn('14 June 1870 Worked as a bookkeeper in Millbrook', lines)
        self.assertFalse([x for x in lines if '1875' in x], lines)

    def test_a_career_an_obituary_sums_up_is_a_row(self):
        self._thomas()
        s = self._source(2, 'Obituary - Thomas Hartley, Millbrook Courier', kind='newspaper',
                         people=(TOM,))
        self._claim('c-0000000002', s, 'occupation', 'history teacher, then principal',
                    date_edtf='1878/1912', place_text='Millbrook', persons=(TOM,))
        lines = self._page()
        self.assertIn('between 1878 and 1912 Worked as a history teacher in Millbrook', lines)

    def test_a_job_in_his_death_notice_is_a_row(self):
        # One date, but the item is his death notice: it sums up his life.
        self._thomas()
        s = self._source(2, 'Millbrook Courier, 3 April 1912', kind='newspaper', people=(TOM,))
        self._claim('c-0000000002', s, 'death', 'Thomas Hartley died', date_edtf='1912-04-01',
                    place_text='Millbrook', persons=(TOM,), roles={TOM: 'deceased'})
        self._claim('c-0000000003', s, 'occupation', 'harness maker', date_edtf='1912',
                    place_text='Millbrook', persons=(TOM,))
        lines = self._page()
        self.assertIn('1912 Worked as a harness maker in Millbrook', lines)

    def test_one_job_spelled_two_ways_is_one_row(self):
        self._thomas()
        for n, (words, year) in enumerate((('clerk of the district court', '1880'),
                                           ('Clerk of District Court', '1885')), 2):
            s = self._source(n, f'Directory {year}', kind='directory', people=(TOM,))
            self._claim(f'c-000000000{n}', s, 'occupation', words, date_edtf=year,
                        place_text='Millbrook', persons=(TOM,))
        lines = self._page()
        self.assertEqual([x for x in lines if 'Worked' in x],
                         ['1880 Worked as clerk of the district court in Millbrook (2 records)'])

    def test_a_job_that_is_his_surname(self):
        self._seed_person(TOM, 'John Miller', surname='Miller')
        s = self._source(1, 'Census', kind='census', people=(TOM,))
        self._claim('c-0000000001', s, 'occupation', 'miller', date_edtf='1870',
                    place_text='Millbrook', persons=(TOM,))
        lines = self._page()
        self.assertIn('1870 Worked as a miller in Millbrook', lines)

    def test_a_census_non_job_makes_no_row(self):
        self._thomas()
        s = self._source(2, '1850 census', kind='census', people=(TOM,))
        self._claim('c-0000000002', s, 'occupation', 'at school', date_edtf='1850',
                    place_text='Millbrook', persons=(TOM,))
        lines = self._page()
        self.assertFalse([x for x in lines if 'Worked' in x], lines)

    def test_a_membership_and_his_own_event_are_rows(self):
        self._thomas()
        for n, (cid, year) in enumerate((('c-0000000002', '1882'), ('c-0000000003', '1890')), 5):
            s = self._source(n, f'Lodge roster {year}', kind='other', people=(TOM,))
            self._claim(cid, s, 'relationship',
                        f'Thomas Hartley, member, Millbrook Masonic Lodge No. 12 ({year} roster)',
                        date_edtf=year, persons=(TOM,), roles={TOM: 'member'})
            self.conn.execute("UPDATE claims SET subtype = 'member-of' WHERE id = ?", (cid,))
        s = self._source(3, 'Hartley family letters', kind='letter', people=(TOM,))
        self._claim('c-0000000004', s, 'event', 'Thomas Hartley spent a week hunting',
                    date_edtf='1883-12', place_text='Millbrook', persons=(TOM,))
        self.conn.execute("UPDATE claims SET subtype = 'hunting trip' WHERE id = 'c-0000000004'")
        lines = self._page()
        self.assertIn('1882 Member of Millbrook Masonic Lodge No. 12 (2 records)', lines)
        self.assertIn('December 1883 Hunting trip in Millbrook', lines)

    def test_a_newspaper_mention_is_no_milestone(self):
        # A newspaper item's event ("lost a horse") or lone membership is
        # a mention, not a milestone: it stays in Stories and Records.
        self._thomas()
        s = self._source(2, 'Courier', kind='newspaper', people=(TOM,))
        self._claim('c-0000000002', s, 'event', 'Hartley lost a horse to the fever',
                    date_edtf='1883-12', place_text='Millbrook', persons=(TOM,))
        self._claim('c-0000000003', s, 'relationship',
                    'Thomas Hartley, member, Millbrook Grange', date_edtf='1884',
                    persons=(TOM,), roles={TOM: 'member'})
        self.conn.execute("UPDATE claims SET subtype = 'member-of' WHERE id = 'c-0000000003'")
        lines = self._page()
        self.assertEqual(lines, ['14 March 1840 Born in Millbrook'])

    def test_a_membership_his_obituary_names_is_a_row(self):
        # His obituary: the item records his own accepted death.
        self._thomas()
        s = self._source(2, 'Millbrook Courier, 4 April 1912', kind='newspaper', people=(TOM,))
        self._claim('c-0000000009', s, 'death', 'Thomas Hartley died', date_edtf='1912-04-01',
                    place_text='Millbrook', persons=(TOM,), roles={TOM: 'deceased'})
        self._claim('c-0000000002', s, 'relationship',
                    'Thomas Hartley, member, Millbrook Grange', date_edtf='1912',
                    persons=(TOM,), roles={TOM: 'member'})
        self.conn.execute("UPDATE claims SET subtype = 'member-of' WHERE id = 'c-0000000002'")
        lines = self._page()
        self.assertIn('1912 Member of Millbrook Grange', lines)

    def test_his_wifes_obituary_gives_him_no_job(self):
        # "Obituary" in the title is not enough: the item records her death,
        # not his, so his job in it is a passing mention.
        self._thomas()
        self._seed_person(MAG, 'Margaret Cole', surname='Cole', sex='F')
        s = self._source(2, 'Obituary - Margaret Cole, Millbrook Courier', kind='newspaper',
                         people=(TOM, MAG))
        self._claim('c-0000000002', s, 'death', 'Margaret Cole died', date_edtf='1900-03-01',
                    place_text='Millbrook', persons=(MAG,), roles={MAG: 'deceased'})
        self._claim('c-0000000003', s, 'occupation', 'harness maker', date_edtf='1900',
                    place_text='Millbrook', persons=(TOM,))
        lines = self._page()
        self.assertFalse([x for x in lines if 'Worked' in x], lines)

    def test_a_job_in_his_parked_death_notice_is_no_row(self):
        # The item's death claim is parked (reviewed, not accepted): not his
        # obituary yet.
        self._thomas()
        s = self._source(2, 'Millbrook Courier, 3 April 1912', kind='newspaper', people=(TOM,))
        self._claim('c-0000000002', s, 'death', 'Thomas Hartley died', date_edtf='1912-04-01',
                    place_text='Millbrook', persons=(TOM,), roles={TOM: 'deceased'},
                    status='suggested')
        self._claim('c-0000000003', s, 'occupation', 'harness maker', date_edtf='1912',
                    place_text='Millbrook', persons=(TOM,))
        lines = self._page()
        self.assertFalse([x for x in lines if 'Worked' in x], lines)

    def test_event_rows_say_their_kind_in_words(self):
        self._thomas()
        s = self._source(2, 'Court docket', kind='court-record', people=(TOM,))
        self._claim('c-0000000002', s, 'event', 'Hartley v. Dunn', date_edtf='1880',
                    place_text='Millbrook', persons=(TOM,))
        self._claim('c-0000000003', s, 'event', 'went to Stowbridge', date_edtf='1882',
                    place_text='Stowbridge', persons=(TOM,))
        self.conn.execute("UPDATE claims SET subtype = 'court-case' WHERE id = 'c-0000000002'")
        self.conn.execute("UPDATE claims SET subtype = 'visit' WHERE id = 'c-0000000003'")
        lines = self._page()
        self.assertIn('1880 Court case in Millbrook', lines)
        self.assertIn('1882 Visited Stowbridge', lines)

    def test_schools_join_a_later_degree(self):
        self._thomas()
        s = self._source(2, 'Diploma', kind='other', people=(TOM,))
        self._claim('c-0000000002', s, 'education', 'Kansas State University, BA',
                    date_edtf='1862', persons=(TOM,))
        self._claim('c-0000000003', s, 'education', 'Kansas State University, master\'s degree',
                    date_edtf='1865', persons=(TOM,))
        s = self._source(3, 'School list', kind='other', people=(TOM,))
        self._claim('c-0000000004', s, 'education', 'district school, eighth grade',
                    date_edtf='1854', persons=(TOM,))
        lines = self._page()
        school = [x for x in lines if 'Kansas State' in x or 'school' in x.lower()]
        self.assertEqual(school, ["1862 Graduated from Kansas State University, BA; "
                                  "master’s degree 1865"], lines)

    def test_a_wide_service_summary_does_not_date_the_enlistment(self):
        self._thomas()
        s = self._source(2, 'Alumni roll', kind='other', people=(TOM,))
        self._claim('c-0000000002', s, 'military',
                    'Thomas Hartley was one of the forty alumni who joined the Union forces, '
                    'Civil War', date_edtf='1861/1865', persons=(TOM,))
        lines = self._page()
        self.assertFalse([x for x in lines if 'Enlisted' in x], lines)
        self.assertTrue([x for x in lines if 'Served in the Civil War' in x], lines)
        s = self._source(3, 'Enlistment paper', kind='military-record', people=(TOM,))
        self._claim('c-0000000003', s, 'military', 'enlisted 14 August 1862, Civil War',
                    date_edtf='1862-08-14', persons=(TOM,))
        lines = self._page()
        self.assertEqual([x for x in lines if 'Enlisted' in x or 'Served' in x],
                         ['14 August 1862 Enlisted for the Civil War'], lines)

    def test_a_re_enlistment_does_not_move_the_enlistment_date(self):
        self._thomas()
        s = self._source(2, 'Enlistment paper', kind='military-record', people=(TOM,))
        self._claim('c-0000000002', s, 'military', 'enlisted in Company B, Civil War',
                    date_edtf='1861', persons=(TOM,))
        self._claim('c-0000000003', s, 'military', 're-enlisted as a veteran volunteer',
                    date_edtf='1864-01-04', persons=(TOM,))
        lines = self._page()
        self.assertEqual([x for x in lines if 'nlisted' in x],
                         ['1861 Enlisted for the Civil War'], lines)

    def test_a_wide_summary_still_names_the_war_beside_a_discharge(self):
        self._thomas()
        s = self._source(2, 'Alumni roll', kind='other', people=(TOM,))
        self._claim('c-0000000002', s, 'military',
                    'Thomas Hartley joined the Union forces, Civil War', date_edtf='1861/1865',
                    persons=(TOM,))
        self._claim('c-0000000003', s, 'military', 'mustered out at Nashville',
                    date_edtf='1865-06-20', persons=(TOM,))
        lines = self._page()
        self.assertEqual([x for x in lines if 'Civil War' in x or 'Discharged' in x],
                         ['1861 to 1865 Served in the Civil War', '20 June 1865 Discharged'],
                         lines)

    def test_an_exact_enlistment_day_beats_a_wider_interval(self):
        self._thomas()
        s = self._source(2, 'Enlistment paper', kind='military-record', people=(TOM,))
        self._claim('c-0000000002', s, 'military', 'enlisted in Company B, Civil War',
                    date_edtf='1861-01-01', persons=(TOM,))
        self._claim('c-0000000003', s, 'military', 'enlisted, Civil War',
                    date_edtf='1861-02/1861-06', persons=(TOM,))
        lines = self._page()
        self.assertEqual([x for x in lines if 'nlisted' in x],
                         ['1 January 1861 Enlisted for the Civil War'], lines)

    def test_the_graduation_row_is_dated_by_the_earliest_degree(self):
        self._thomas()
        s = self._source(2, 'Diploma', kind='other', people=(TOM,))
        self._claim('c-0000000002', s, 'education',
                    'Thomas Hartley received a master of arts degree from Fairview College in '
                    '1865', date_edtf='1865', persons=(TOM,))
        self._claim('c-0000000003', s, 'education',
                    'Thomas Hartley received a bachelor of science from Fairview College',
                    date_edtf='1862', persons=(TOM,))
        lines = self._page()
        school = [x for x in lines if 'Fairview College' in x]
        self.assertEqual(len(school), 1, lines)
        self.assertTrue(school[0].startswith('1862 Graduated from Fairview College'), school)

    def test_service_rows_and_no_draft(self):
        self._thomas()
        s = self._source(2, 'Enlistment paper', kind='military-record', people=(TOM,))
        self._claim('c-0000000002', s, 'military', 'enlisted in Company B, Civil War',
                    date_edtf='1862-08-14', place_text='Columbus', persons=(TOM,))
        self._claim('c-0000000003', s, 'military', 'mustered out at Nashville',
                    date_edtf='1865-06-20', place_text='Nashville', persons=(TOM,))
        s = self._source(3, 'Draft list', kind='military-record', people=(TOM,))
        self._claim('c-0000000004', s, 'military', 'registered for the draft',
                    date_edtf='1863', persons=(TOM,))
        lines = self._page()
        mil = [x for x in lines if x[:4] in ('1862', '1863', '1865') or 'August 1862' in x
               or 'June 1865' in x]
        self.assertEqual(mil, ['14 August 1862 Enlisted for the Civil War',
                               '20 June 1865 Discharged'], lines)


class HomeRowTests(_Seeded):
    def test_a_town_he_was_born_in_gets_no_home_row(self):
        self._thomas()
        s = self._source(2, 'Census', kind='census', people=(TOM,))
        self._claim('c-0000000002', s, 'residence', 'Millbrook', date_edtf='1850',
                    place_text='Millbrook', persons=(TOM,))
        lines = self._page()
        self.assertFalse([x for x in lines if 'Living' in x], lines)

    def test_a_new_town_is_one_row_counting_where_he_lived(self):
        self._thomas()
        s = self._source(2, '1870 census', kind='census', people=(TOM,))
        self._claim('c-0000000002', s, 'residence', 'Stowbridge', date_edtf='1870-06-14',
                    place_text='Stowbridge', persons=(TOM,))
        self._claim('c-0000000003', s, 'occupation', 'blacksmith', date_edtf='1870-06-14',
                    place_text='Stowbridge', persons=(TOM,))
        s = self._source(3, 'Tax roll', kind='other', people=(TOM,))
        self._claim('c-0000000004', s, 'residence', 'Stowbridge', date_edtf='1876',
                    place_text='Stowbridge', persons=(TOM,))
        lines = self._page()
        self.assertEqual(lines, ['14 March 1840 Born in Millbrook',
                                 'in 1870 Living in Stowbridge (2 records)',
                                 '14 June 1870 Worked as a blacksmith in Stowbridge'])


class DateRowTests(_Seeded):
    def test_two_years_in_a_row_and_a_before_date(self):
        self._thomas()
        self._seed_person(ETHEL, 'Ethel Hartley', surname='Hartley', sex='F')
        s = self._source(2, 'Register', people=(TOM, ETHEL))
        self._claim('c-0000000002', s, 'birth', 'Ethel Hartley born', date_edtf='[..1871-02-15]',
                    place_text='Millbrook', persons=(ETHEL, TOM),
                    roles={ETHEL: 'child', TOM: 'father'})
        self._claim('c-0000000003', s, 'death', 'Thomas Hartley died', date_edtf='1880/1881',
                    place_text='Millbrook', persons=(TOM,), roles={TOM: 'deceased'})
        self._seed_rel(TOM, 'child', ETHEL)
        self._seed_rel(ETHEL, 'parent', TOM)
        lines = self._page()
        self.assertIn('before 15 February 1871 Daughter Ethel Hartley born in Millbrook', lines)
        self.assertIn('1880 or 1881 Died in Millbrook', lines)


class BeforeDateMarriageTests(_Seeded):
    """A marriage known only as "before X" (a record of the wife, made at X)."""

    def _two_wives(self, second_before, wife_died, his_death, extra=()):
        self._thomas()
        self._seed_person(MAG, 'Margaret Cole', surname='Cole', sex='F')
        self._seed_person(JANE, 'Jane Webb', surname='Webb', sex='F')
        s = self._source(2, 'Register', people=(TOM, MAG, JANE))
        self._claim('c-0000000002', s, 'marriage', 'Thomas Hartley and Margaret Cole married',
                    date_edtf='1862-05-01', place_text='Millbrook', persons=(TOM, MAG),
                    roles={TOM: 'spouse', MAG: 'spouse'})
        self._claim('c-0000000003', s, 'death', 'Margaret Cole died', date_edtf=wife_died,
                    place_text='Millbrook', persons=(MAG,), roles={MAG: 'deceased'})
        self._claim('c-0000000004', s, 'marriage', 'Thomas Hartley and Jane Webb married',
                    date_edtf=second_before, place_text='Stowbridge', persons=(TOM, JANE),
                    roles={TOM: 'spouse', JANE: 'spouse'})
        self._claim('c-0000000005', s, 'death', 'Thomas Hartley died', date_edtf=his_death,
                    place_text='Stowbridge', persons=(TOM,), roles={TOM: 'deceased'})
        for n, (cid, words, year) in enumerate(extra, 6):
            self._claim(f'c-000000000{n}', s, 'occupation', words, date_edtf=year,
                        place_text='Stowbridge', persons=(TOM,))
        for a, rel, b in ((TOM, 'spouse', MAG), (MAG, 'spouse', TOM),
                          (TOM, 'spouse', JANE), (JANE, 'spouse', TOM)):
            self._seed_rel(a, rel, b)
        return self._page()

    def _order(self, lines, *starts):
        at = [next((i for i, x in enumerate(lines) if w in x), None) for w in starts]
        self.assertNotIn(None, at, lines)
        return at

    def test_a_marriage_dated_before_his_death_follows_the_first_wife(self):
        # The second marriage is known only from his death record: "before
        # 11 February 1906". It follows the first marriage and that wife's
        # death, never sits just above "Died".
        lines = self._two_wives('[..1906-02-11]', '1880-03-01', '1906-02-11',
                                extra=(('c', 'grocer', '1890'),))
        first, her_death, second, died = self._order(
            lines, 'Married Margaret Cole', 'Wife Margaret Cole died', 'Married Jane Webb',
            '11 February 1906 Died')
        self.assertEqual((first < her_death, second), (True, her_death + 1), lines)
        self.assertLess(second, died)

    def test_a_marriage_dated_before_his_death_year_follows_the_first_wife(self):
        # "before 1906" beside a death of 11 February 1906: the death's date.
        lines = self._two_wives('[..1906]', '1880-03-01', '1906-02-11',
                                extra=(('c', 'grocer', '1890'),))
        first, her_death, second, died = self._order(
            lines, 'Married Margaret Cole', 'Wife Margaret Cole died', 'Married Jane Webb',
            '11 February 1906 Died')
        self.assertEqual((first < her_death, second), (True, her_death + 1), lines)

    def test_a_marriage_dated_before_a_later_marriage_follows_the_first(self):
        # Married Margaret 1862 and Harriet 5 May 1890; Jane only "before 1
        # January 1900": her X falls after the next marriage, so she follows
        # Margaret's marriage and death, before Harriet's.
        self._seed_person(EZRA, 'Harriet Dunn', surname='Dunn', sex='F')
        s = self._source(9, 'Second register', people=(TOM, EZRA))
        self._claim('c-0000000009', s, 'marriage', 'Thomas Hartley and Harriet Dunn married',
                    date_edtf='1890-05-05', place_text='Millbrook', persons=(TOM, EZRA),
                    roles={TOM: 'spouse', EZRA: 'spouse'})
        self._seed_rel(TOM, 'spouse', EZRA)
        self._seed_rel(EZRA, 'spouse', TOM)
        lines = self._two_wives('[..1900-01-01]', '1880-03-01', '1906-02-11')
        first, her_death, second, third = self._order(
            lines, 'Married Margaret Cole', 'Wife Margaret Cole died', 'Married Jane Webb',
            'Married Harriet Dunn')
        self.assertEqual((first < her_death, second, third), (True, her_death + 1, her_death + 2),
                         lines)

    def test_a_marriage_dated_before_a_census_stays_at_the_census(self):
        # "Before 1 June 1880" from the 1880 census, long before his death
        # and with no later marriage: the row stays at 1880.
        lines = self._two_wives('[..1880-06-01]', '1878-03-01', '1906-02-11',
                                extra=(('c', 'grocer', '1879'),))
        her_death, job, second, died = self._order(
            lines, 'Wife Margaret Cole died', 'Worked as a grocer', 'Married Jane Webb',
            '11 February 1906 Died')
        self.assertEqual(sorted((her_death, job, second, died)), [her_death, job, second, died],
                         lines)
        self.assertIn('before 1 June 1880 Married Jane Webb in Stowbridge', lines)


class FamilyRowTests(_Seeded):
    def _family(self):
        self._thomas()
        self._seed_person(MAG, 'Margaret Cole', surname='Cole', sex='F')
        self._seed_person(ETHEL, 'Ethel Hartley', surname='Hartley', sex='F')
        self._seed_person(EZRA, 'Ezra Hartley', surname='Hartley')
        self._seed_person(JANE, 'Jane Hartley', surname='Hartley', sex='F')
        s = self._source(2, 'Register', people=(TOM, MAG, ETHEL, EZRA, JANE))
        self._claim('c-0000000002', s, 'marriage', 'Thomas Hartley and Margaret Cole married',
                    date_edtf='1861-05-01', place_text='Millbrook', persons=(TOM, MAG),
                    roles={TOM: 'spouse', MAG: 'spouse'})
        self._claim('c-0000000003', s, 'birth', 'Ethel Hartley born', date_edtf='1862-03-02',
                    place_text='Millbrook', persons=(ETHEL, TOM, MAG),
                    roles={ETHEL: 'child', TOM: 'father', MAG: 'mother'})
        self._claim('c-0000000004', s, 'death', 'Ethel Hartley died', date_edtf='1862-09-30',
                    place_text='Millbrook', persons=(ETHEL,), roles={ETHEL: 'deceased'})
        # His father's death, and his sister's birth (no row).
        self._claim('c-0000000005', s, 'death', 'Ezra Hartley died', date_edtf='1870-01-20',
                    place_text='Ashford', persons=(EZRA,), roles={EZRA: 'deceased'})
        self._claim('c-0000000006', s, 'birth', 'Jane Hartley born', date_edtf='1844',
                    place_text='Ashford', persons=(JANE, EZRA), roles={JANE: 'child', EZRA: 'father'})
        self._claim('c-0000000007', s, 'death', 'Thomas Hartley died', date_edtf='1880-04-02',
                    place_text='Millbrook', persons=(TOM,), roles={TOM: 'deceased'})
        # Margaret dies after him: no row.
        self._claim('c-0000000008', s, 'death', 'Margaret Cole died', date_edtf='1890',
                    persons=(MAG,), roles={MAG: 'deceased'})
        for a, rel, b in ((TOM, 'child', ETHEL), (ETHEL, 'parent', TOM), (TOM, 'spouse', MAG),
                          (MAG, 'spouse', TOM), (TOM, 'parent', EZRA), (EZRA, 'child', TOM),
                          (JANE, 'parent', EZRA), (EZRA, 'child', JANE),
                          (TOM, 'sibling', JANE), (JANE, 'sibling', TOM)):
            self._seed_rel(a, rel, b)

    def test_the_family_rows(self):
        self._family()
        lines = self._page()
        self.assertEqual(lines, [
            '14 March 1840 Born in Millbrook',
            '1 May 1861 Married Margaret Cole in Millbrook',
            '2 March 1862 Daughter Ethel Hartley born in Millbrook and died 30 September 1862',
            '20 January 1870 Father Ezra Hartley died in Ashford',
            '2 April 1880 Died in Millbrook',
        ])


    def test_a_childs_month_wide_death_never_reads_before_her_birth(self):
        # #866: born the 28th, died the 29th; one record says only "October
        # 1916". The row says the day the exact record gives.
        self._family()
        baby = 'p-ffffffffff'
        self._seed_person(baby, 'Anna Hartley', surname='Hartley', sex='F')
        s = self._source(5, 'Register', people=(TOM, baby))
        self._claim('c-0000000010', s, 'birth', 'Anna Hartley born', date_edtf='1862-10-28',
                    persons=(baby, TOM), roles={baby: 'child', TOM: 'father'})
        s2 = self._source(6, 'Interview', kind='interview', people=(baby,))
        self._claim('c-0000000011', s2, 'death', 'Anna Hartley died', date_edtf='1862-10~',
                    persons=(baby,), roles={baby: 'deceased'})
        s3 = self._source(7, 'Death index', people=(baby,))
        self._claim('c-0000000012', s3, 'death', 'Anna Hartley died', date_edtf='1862-10-29',
                    persons=(baby,), roles={baby: 'deceased'})
        self._seed_rel(TOM, 'child', baby)
        self._seed_rel(baby, 'parent', TOM)
        text = '\n'.join(self._page())
        self.assertIn('Daughter Anna Hartley born and died 29 October 1862', text)
        self.assertNotIn('about October 1862', text)

    def test_a_death_dated_in_an_earlier_year_that_overlaps_the_birth_sorts_after_it(self):
        # A death "about 1862" can be the 1863 day she was born: the page
        # never lists it above her birth.
        self._family()
        baby = 'p-ffffffffff'
        self._seed_person(baby, 'Anna Hartley', surname='Hartley', sex='F')
        s = self._source(5, 'Register', people=(TOM, baby))
        self._claim('c-0000000010', s, 'birth', 'Anna Hartley born', date_edtf='1863-02-01',
                    persons=(baby, TOM), roles={baby: 'child', TOM: 'father'})
        s2 = self._source(6, 'Interview', kind='interview', people=(baby,))
        self._claim('c-0000000011', s2, 'death', 'Anna Hartley died', date_edtf='1862~',
                    persons=(baby,), roles={baby: 'deceased'})
        self._seed_rel(TOM, 'child', baby)
        self._seed_rel(baby, 'parent', TOM)
        lines = [x for x in self._page() if 'Anna' in x]
        born = next(i for i, x in enumerate(lines) if 'born' in x)
        for i, x in enumerate(lines):
            if 'died' in x and 'born' not in x:
                self.assertGreater(i, born, lines)


class PrivacyTests(_Seeded):
    """A row never names, or counts, what the family site holds back."""

    def test_a_restricted_record_is_not_counted(self):
        self._thomas()
        s = self._source(2, 'Sealed record', people=(TOM,), restricted=1)
        self._claim('c-0000000002', s, 'birth', 'Thomas Hartley born', date_edtf='1840-03-14',
                    place_text='Millbrook', persons=(TOM,), roles={TOM: 'child'})
        lines = self._page()
        self.assertIn('14 March 1840 Born in Millbrook', lines)
        self.assertFalse([x for x in lines if 'records' in x], lines)

    def test_a_relatives_event_that_rests_on_records_with_no_page_keeps_the_page(self):
        # One page that cannot be built keeps the whole family site from
        # being put in place, so nobody would see the new site.
        self._thomas()
        self._claim('c-0000000009', 's-0000000001', 'death', 'Thomas Hartley died', date_edtf='1880-04-02',
                    persons=(TOM,), roles={TOM: 'deceased'})
        self._seed_person(EZRA, 'Ezra Hartley', surname='Hartley')
        self._seed_person(JANE, 'Jane Hartley', surname='Hartley', sex='F', living='true')
        self._seed_rel(TOM, 'parent', EZRA)
        self._seed_rel(EZRA, 'child', TOM)
        for n in (2, 3):
            # It names Jane, who is living, so it has no page there; what it
            # says of Ezra stays.
            s = self._source(n, f'Album page {n}', kind='photo', people=(TOM, EZRA, JANE))
            self._claim(f'c-000000000{n}', s, 'death', 'Ezra Hartley died', date_edtf='1870-01-20',
                        place_text='Ashford', persons=(EZRA, TOM), roles={EZRA: 'deceased', TOM: 'informant'})
        self.assertIn('20 January 1870 Father Ezra Hartley died in Ashford', self._page())
        page = self._read(f'persons/{TOM}.html')
        for held_back in ('Album page', 'Jane', '(2 records)'):
            self.assertNotIn(held_back, page)

    def test_a_living_child_is_neither_named_nor_counted(self):
        self._thomas()
        self._seed_person(MAG, 'Margaret Cole', surname='Cole', sex='F')
        kids = [(ETHEL, 'Ethel Hartley', 'false', '1862'), (JANE, 'Jane Hartley', 'false', '1864'),
                ('p-ffffffffff', 'Rose Hartley', 'false', '1866'),
                ('p-gggggggggg', 'Living Hartley', 'true', '1930')]
        s = self._source(2, 'Register', people=(TOM, MAG) + tuple(k for k, *_ in kids))
        for n, (kid, name, living, year) in enumerate(kids, 3):
            self._seed_person(kid, name, surname='Hartley', sex='F', living=living)
            self._claim(f'c-00000000{n:02d}', s, 'birth', f'{name} born', date_edtf=year,
                        place_text='Millbrook', persons=(kid, TOM, MAG),
                        roles={kid: 'child', TOM: 'father', MAG: 'mother'})
            self._seed_rel(TOM, 'child', kid)
            self._seed_rel(kid, 'parent', TOM)
        with mock.patch.object(sm, 'ROW_LIMIT', 2):
            self._run(linked=False)
        page = self._read(f'persons/{TOM}.html')
        lines = _lines(page)
        self.assertIn('1862 to 1866 Three children born', lines)
        self.assertNotIn('Living Hartley', page)
        self.assertNotIn('Four children', page)

    def test_a_private_place_is_not_named(self):
        self._thomas()
        s = self._source(2, 'Census', kind='census', people=(TOM,))
        self._claim('c-0000000002', s, 'occupation', 'blacksmith', date_edtf='1870',
                    persons=(TOM,))
        self.conn.execute(
            "INSERT INTO places(id, name, hierarchy, kind, restricted) VALUES "
            "('l-zzzzzzzzzz', 'Hidden Valley', 'Hidden Valley, Ash County, Kansas, USA', 'town', 'true')")
        self.conn.execute("UPDATE claims SET place_id = 'l-zzzzzzzzzz' WHERE id = 'c-0000000002'")
        lines = self._page()
        self.assertIn('1870 Worked as a blacksmith', lines)
        self.assertNotIn('Hidden Valley', ' '.join(lines))


# - the busy man and every person in the two made-up archives -

def _builder(root: Path, linked: bool = False):
    conn = site.open_index_db(root, site._REQUIRED_TABLES, strict=False)
    b = site._SiteBuilder(conn, root, load_fha_yaml(root) or {}, root / '.cache' / 'unused',
                          linked=linked)
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        b.prepare()
    return conn, b


class _Busy(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls._tmp.name) / 'archive'
        cls.ids = busy_person.make_busy_archive(cls.root)
        busy_person.build_busy_index(cls.root)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()


class BusyManTests(_Busy):
    """Amos Walter Hartley: seventy-eight timeline lines before, nineteen now."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.out = cls.root / 'generated' / 'site'
        busy_person.build_busy_site(cls.root, cls.out, site, linked=False)
        cls.page = (cls.out / 'persons' / f'{cls.ids["man"]}.html').read_text(encoding='utf-8')

    def test_his_life_in_nineteen_rows(self):
        # The 14 March birth row holds six records: the three at Ashford and
        # the three that give the same day with only "Ohio" (no `within:` is
        # recorded, but Ohio, USA is the end of Ashford, Marlow County, Ohio,
        # USA, so they agree with it rather than make a second version).
        # Word for word, each row with its town. His 21 newspaper items
        # (`event` claims of his own) are mentions, not milestones: no row.
        # His day in Pellham comes from the town's printed program, not a
        # newspaper, so it is a row of his own events.
        self.assertEqual(_lines(self.page), [
            '14 March 1838 Born in Ashford (6 records)',
            '3 September 1862 Father Ezra Hartley died in Ashford',
            '12 June 1864 Married Sarah Ellen Cole in Ashford (5 records)',
            'in 1865 Living in Millbrook (9 records)',
            '8 February 1865 Daughter Clara Hartley born in Millbrook',
            '30 September 1868 Son Edwin Hartley born in Millbrook',
            '14 June 1870 Worked as a miller in Millbrook',
            '20 January 1871 Mother Lydia Fenwick died in Ashford',
            '19 May 1872 Daughter Nellie Hartley born in Millbrook',
            '4 July 1875 Visited Pellham',
            '9 June 1880 Worked as a grocer in Millbrook',
            '5 October 1881 Married Harriet Dunn in Millbrook',
            'in 1886 Living in Stowbridge (5 records)',
            '1890 Worked as a hardware dealer in Stowbridge',
            '1 June 1892 Worked as a postmaster in Stowbridge (2 records)',
            '20 April 1893 Married Nora Lindqvist in Stowbridge',
            '3 July 1895 Daughter Ruth Hartley born in Stowbridge',
            '11 February 1906 Died in Stowbridge (4 records)',
            '15 February 1906 Buried in Millbrook (3 records)',
        ])

    def test_no_newspaper_job_and_no_undated_record_makes_a_row(self):
        # His one-off newspaper jobs (hauling, the ferry, the livery) and
        # newspaper mentions make no row.
        text = ' '.join(_lines(self.page))
        for words in ('newspaper', 'hauling', 'ferryman', 'livery', 'Quillan'):
            self.assertNotIn(words, text)

    def test_the_records_list_stays_complete(self):
        records = self.page[self.page.index('<section id="records"'):]
        self.assertIn('Pellham Independence Day program', records)
        self.assertIn('Hartley family notes, undated recollections', records)

    def test_trace_names_every_record_behind_each_row(self):
        res = site_trace.trace(self.root, f'persons/{self.ids["man"]}.html', 'timeline',
                               out_dir=self.out)
        rows = [r for r in res['answer']['rows'] if not r['left_off']]
        self.assertEqual(len(rows), 19)
        born = rows[0]
        self.assertEqual((born['rule'], len(born['claims'])), ('birth', 6))
        wed = next(r for r in rows if 'Sarah' in r['words'])
        self.assertEqual((wed['rule'], len(wed['claims'])), ('event', 5))
        # The wedding row counts the records its event lists as well as its
        # claims' records: the trace names those sources too.
        self.assertTrue(wed['sources'], wed)
        self.assertEqual(len(wed['sources']), len(set(wed['sources'])))
        for r in rows:
            self.assertTrue(r['claims'], r)


class QuickBuildTests(_ArchiveCase):
    """A one-record edit, built with `fha site --changed`, gives the same
    timeline rows as a full build."""

    def test_a_changed_job_word(self):
        self.edit(CENSUS_1880, 'bookkeeper, Plains Junction Railroad',
                  'telegrapher, Plains Junction Railroad')
        self.changed_build()
        files = self.assert_matches_full()
        page = next(v for k, v in files.items()
                    if k.endswith('p-de957bcda1.html') and k.startswith('persons/'))
        self.assertIn('Worked as a telegrapher', page.decode('utf-8'))

    def test_a_changed_childs_birth_year(self):
        self.edit('sources/other/castle-family-bible-register_s-7xzcj5506r.md',
                  'id: c-z1am43mpqc\n  type: birth\n  persons:\n'
                  '    - "[[p-s1dxbbn2j6|Paul Penrose]]"\n  date: 1903',
                  'id: c-z1am43mpqc\n  type: birth\n  persons:\n'
                  '    - "[[p-s1dxbbn2j6|Paul Penrose]]"\n  date: 1904')
        self.changed_build()
        self.assert_matches_full()


_OWN_BIRTH_ROLES = ('', 'child', 'subject', 'self', 'principal')
_OWN_DEATH_ROLES = ('', 'deceased', 'subject', 'self', 'principal')
_SPOUSE_ROLE_WORDS = ('', 'subject', 'spouse', 'bride', 'groom', 'husband', 'wife')


def _expected_from_index(b, pid) -> dict:
    """What the timeline must show, read from the index alone (not from the
    milestone code): the person's own accepted, dated, shown birth and
    death, and each named husband or wife (with a page) they married, with
    that spouse's death when it falls before the person's own. "Shown"
    is the site's line: a record the site gives a page and does not
    restrict."""
    conn = b.conn

    def shown(cid, sid, status, date) -> bool:
        if status != 'accepted' or not date or not re.search(r'\d{4}', str(date)):
            return False
        if not b.linked and (cid in b.restricted_claims or (sid or '') not in b.source_pages):
            return False
        return True

    deaths = own_of(conn, pid, 'death', _OWN_DEATH_ROLES, shown)
    want = {'born': bool(own_of(conn, pid, 'birth', _OWN_BIRTH_ROLES, shown)),
            'died': bool(deaths), 'spouses': {}}
    his_death = min((edtf_bounds(d)[0] or '' for d in deaths), default='')
    for cid, sid, status, date, role in conn.execute(
            "SELECT c.id, c.source_id, c.status, c.date_edtf, COALESCE(cp.role, '') "
            "FROM claims c JOIN claim_persons cp ON cp.claim_id = c.id "
            "WHERE cp.person_id = ? AND c.type = 'marriage' AND COALESCE(c.negated, 0) = 0",
            (pid,)):
        if role.strip().lower() not in _SPOUSE_ROLE_WORDS or not shown(cid, sid, status, date):
            continue
        for other, orole in conn.execute(
                "SELECT person_id, COALESCE(role, '') FROM claim_persons "
                "WHERE claim_id = ? AND person_id != ?", (cid, pid)):
            if orole.strip().lower() not in _SPOUSE_ROLE_WORDS or other not in b.person_pages:
                continue
            name = conn.execute('SELECT name FROM persons WHERE id = ?', (other,)).fetchone()[0]
            # Their death has a row when it falls before the person's own:
            # a life with no death recorded may end before it.
            theirs = [d for d in own_of(conn, other, 'death', _OWN_DEATH_ROLES, shown)
                      if his_death and (edtf_bounds(d)[1] or '9999') < his_death]
            dates = want['spouses'].get(other, (name, False, set()))[2] | {date}
            want['spouses'][other] = (name, bool(theirs), dates)
    return want


def own_of(conn, pid, ctype, roles, shown) -> list:
    """`pid`'s own shown records of one kind (their death), their dates."""
    out = []
    for cid, sid, status, date, role, n in conn.execute(
            "SELECT c.id, c.source_id, c.status, c.date_edtf, COALESCE(cp.role, ''), "
            "(SELECT COUNT(*) FROM claim_persons x WHERE x.claim_id = c.id) "
            "FROM claims c JOIN claim_persons cp ON cp.claim_id = c.id "
            "WHERE cp.person_id = ? AND c.type = ? AND COALESCE(c.negated, 0) = 0", (pid, ctype)):
        role = role.strip().lower()
        if role in roles and (role or n == 1) and shown(cid, sid, status, date):
            out.append(date)
    return out


def _walk(case: unittest.TestCase, b, pids) -> int:
    """For each person with a page, the rows the page draws (`fha site
    trace`'s row list) hold a row for every fact `_expected_from_index`
    finds: "Born", "Died", and for each named husband or wife a "Married"
    row naming them and, when they died first, a row of that death naming
    them. A nameless "Married" row never stands in for a named one. Each
    Born and Died row carries the date words of the record Key facts picks
    (`_person_picked_vitals`), and each Married row from a marriage record
    the date words of one of that marriage's records (a wedding's event row
    carries its event's date). No timeline is over twenty rows unless every
    drop step ran. Returns how many people were walked."""
    def words(raw) -> str:
        return ' '.join(re.sub(r'<[^>]+>', ' ', str(b._milestone_date_html(raw))).split())

    walked = 0
    for pid in sorted(pids):
        found = b._milestone_rows(pid, b._person_timeline_claims(pid), b.persons_dir)
        traced = [r for r in b.trace_timeline_rows(pid, b.persons_dir) if not r['left_off']]
        rows = [r['words'] for r in traced]
        want = _expected_from_index(b, pid)
        picked = b._person_picked_vitals(pid)
        for word, kind in (('Born', 'birth'), ('Died', 'death')):
            if not want[{'birth': 'born', 'death': 'died'}[kind]]:
                continue
            hits = [r for r in traced if r['words'].startswith(word)]
            case.assertTrue(hits, (pid, rows))
            if kind in picked and picked[kind]['date_edtf']:
                case.assertEqual(hits[0]['date'], words(picked[kind]['date_edtf']),
                                 (pid, kind, hits[0]))
        for name, died, dates in want['spouses'].values():
            hits = [r for r in traced if r['words'].startswith('Married') and name in r['words']]
            case.assertTrue(hits, (pid, name, rows))
            if hits[0]['rule'] == sm.MARRIAGE:
                case.assertIn(hits[0]['date'], {words(d) for d in dates}, (pid, name, hits[0]))
            if died:
                case.assertTrue([w for w in rows if name in w and ' died' in w and
                                 not w.startswith('Married')], (pid, name, rows))
        if len(found['rows']) > sm.ROW_LIMIT:
            case.assertEqual(found['steps'], list(sm.DROP_STEPS), pid)
        walked += 1
    return walked


class WalkTests(_Busy):
    def test_every_person_in_the_busy_archive_on_both_sites(self):
        for linked in (False, True):
            conn, b = _builder(self.root, linked=linked)
            try:
                self.assertGreater(_walk(self, b, b.person_pages), 10, linked)
            finally:
                conn.close()

    def test_every_person_in_the_example_archive_on_both_sites(self):
        root = example_site._archive()
        for linked in (False, True):
            conn, b = _builder(root, linked=linked)
            try:
                self.assertGreater(_walk(self, b, b.person_pages), 20, linked)
            finally:
                conn.close()


if __name__ == '__main__':
    unittest.main()
