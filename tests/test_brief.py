"""
fha brief: one look-up before a fact is drafted (TOOLING §7e).

What is held here:

  * the brief agrees with the single commands: on a made-up archive, for a few
    hundred random names, places and years, its people are those of
    `fha find --json --kind person` and `fha find --sounds-like`, its places
    those of `fha find --json --kind place`, its claims those of `fha compare`,
    its events and questions those on file;
  * its cost: files opened and SQLite's steps are the same on a small archive
    and on one several times as large, but for reading the lists once;
  * what each part says for the cases an assistant meets: a father and son of
    one name, a married name, a misspelled one, a page that is here already;
  * what it must never leave out (`NothingLeftOutTests`): a namesake's facts, a
    date one year off, a private mark, a name with no person file, a question
    from before a merge; and that every command it prints shows what it promises;
  * it writes nothing.

Run: py -3.14 -m pytest tests/test_brief.py -q
"""

from __future__ import annotations

import contextlib
import datetime
import functools
import io
import itertools
import json
import os
import random
import re
import shlex
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import _lib  # noqa: E402
import brief  # noqa: E402
import capture  # noqa: E402
import compare  # noqa: E402
import fha  # noqa: E402
import find  # noqa: E402
import made_up_archive  # noqa: E402
import make_large_archive  # noqa: E402

THOMAS, MARGARET = 'p-de957bcda1', 'p-cd795c61e0'
SON, OLD, ELLEN, LOUISA = 'p-h000000001', 'p-h000000002', 'p-h000000003', 'p-nf819w33dy'
FAIRVIEW, WEDDING = 'l-7c1a9f4e22', 'e-5h4rq3mh5j'
PAGE = 'https://www.familysearch.org/ark:/61903/1:1:MW4K-ABC?lang=en'
EVERYTHING = {k: 10 ** 6 for k in brief.SHOWN}


def _quietly(call, *args, **kwargs):
    """(what it returned, what it printed, what it said on stderr)."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        result = call(*args, **kwargs)
    return result, out.getvalue(), err.getvalue()


def _index(root: Path) -> None:
    _quietly(fha.main, ['index', '--root', str(root)])


def _ask(root: Path, *records: dict) -> list[dict]:
    result, _out, _err = _quietly(brief.run_brief, root, _lib.load_fha_yaml(root),
                                  [brief._record(r) for r in records])
    assert result.ok, result.messages
    return result.data['records']


def _ids(entries: list[dict]) -> list[str]:
    return [e['id'] for e in entries]


def _write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')


def _person(root: Path, pid: str, name: str, extra: str = 'living: false\n') -> None:
    _write(root, f'people/stubs/{name.split()[-1].lower()}__{pid}_{pid}.md',
           f'---\nid: {pid}\nname: {name}\ntier: stub\n{extra}created: 2026-01-01\n---\n\n# {name}\n')


def _claim(n: int, kind: str, value: str, roles: str, date: str, more: str = '', status: str = 'accepted') -> str:
    people = ', '.join(dict.fromkeys(_lib.ID_RE.sub(r'\g<0>', p) for p in roles.replace('[', ' ').replace(
        ']', ' ').replace(',', ' ').split() if p.startswith('p-')))
    return (f'- value: {value}\n  id: c-h{n:09d}\n  type: {kind}\n  persons: [{people}]\n  roles: {{{roles}}}\n'
            f"  date: '{date}'\n{more}  status: {status}\n  reviewed: 2026-01-02\n")


def _source(root: Path, n: int, title: str, people: str, claims: list[str], more: str = '') -> str:
    sid = f's-h{n:09d}'
    _write(root, f'sources/other/made-up-{n}_{sid}.md',
           f'---\nid: {sid}\ntitle: {title}\nsource_type: other\n{more}people: [{people}]\ncreated: 2026-01-01\n---\n\n'
           + ('## Claims\n```yaml\n' + '\n'.join(claims) + '```\n' if claims else ''))
    return sid


def _hartleys(folder: str) -> Path:
    """The example archive with two more Thomas Hartleys (a son, and one who
    died in 1811), a living Ellen with a private name, and a page from the web."""
    root = Path(folder) / 'archive'
    shutil.copytree(REPO / 'example-archive', root, ignore=shutil.ignore_patterns('generated', '.cache'))
    _person(root, SON, 'Thomas Hartley Jr')
    _person(root, OLD, 'Thomas Hartley')
    _person(root, ELLEN, 'Ellen Louise Hartley',
            'living: true\nname_variants:\n  - {value: Nell Quillfeather, restricted: true}\n')
    _source(root, 1, 'Hartley register', SON, [
        _claim(1, 'birth', 'Thomas Jr born', f'child: {SON}, parent: [{THOMAS}, {MARGARET}]', '1873'),
        _claim(2, 'death', 'Thomas Jr died', f'deceased: {SON}', '1944', '  place_text: Fairview, Kansas\n'),
        _claim(3, 'birth', 'Thomas born', f'child: {OLD}', '1740'),
        _claim(4, 'death', 'Thomas died', f'deceased: {OLD}', '1811', status='suggested'),
        _claim(5, 'birth', 'Ellen born', f'child: {ELLEN}', '1952')],
        f'external_links:\n  - url: {PAGE}\n')
    _source(root, 2, 'Ledger page, not drafted from yet', f'{THOMAS}, {MARGARET}', [],
            'source_date: 1871-11\nrestricted: true\n')
    _index(root)
    return root


# ── What each part says ───────────────────────────────────────────────────────

class OneRecordTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.root = _hartleys(cls._tmp.name)

    def ask(self, **record) -> dict:
        return _ask(self.root, record)[0]

    def printed(self, *args: str) -> str:
        code, out, err = _quietly(fha.main, ['brief', '--root', str(self.root), *args])
        self.assertEqual((code, err), (0, ''))
        return out

    def test_the_wedding_of_the_example(self) -> None:
        a = self.ask(who=['Thomas Hartley', 'Margaret Cole'], place='Fairview', year='1871', kind='marriage')
        self.assertEqual([w['followed'] for w in a['who']], [[THOMAS], [MARGARET]])
        self.assertEqual(_ids(a['where']['candidates']), [FAIRVIEW])
        self.assertEqual([c['id'] for c in a['said']], ['c-60730c8524'])
        self.assertEqual([s['source'] for s in a['here']['same_event']], ['s-ea61339378'])
        self.assertEqual([s['source'] for s in a['here']['same_time']], ['s-h000000002'])
        self.assertEqual(_ids(a['events']), [WEDDING])
        self.assertEqual(a['clashes'], [])
        self.assertIn('h-3f2a8c1d04', _ids(a['open']))
        self.assertEqual([(m['id'], m['mark']) for m in a['marks']], [('s-h000000002', 'restricted')])

    def test_the_printed_answer_is_short_and_names_the_ids(self) -> None:
        out = self.printed('--who', 'Thomas Hartley', 'Margaret Cole', '--place', 'Fairview', '--year', '1871',
                           '--kind', 'marriage')
        for wanted in (THOMAS, MARGARET, FAIRVIEW, WEDDING, 'c-60730c8524, accepted', 's-ea61339378', 'As of'):
            self.assertIn(wanted, out)
        self.assertLess(len(out), 1800)
        alone = self.printed('--who', 'Edwin Pryor', '--year', '1901', '--kind', 'death')
        self.assertLess(len(alone), 1200)

    def test_father_and_son_of_one_name(self) -> None:
        who = self.ask(who=['Thomas Hartley'], year='1866', kind='residence')['who'][0]
        self.assertEqual(who['carry'][0]['id'], THOMAS)
        not_these = {e['id']: e['why_not'] for e in who['carry'] if not e['fits']}
        self.assertEqual(not_these, {SON: 'not born yet, born 1873', OLD: 'dead before, died 1811'})
        self.assertEqual([e['because'] for e in who['carry'] if e['id'] == OLD], [['c-h000000004']])

    def test_an_empty_namesake_is_not_taken_for_the_husband(self) -> None:
        """The record says "Thomas Hartley", as records do of Thomas Edward Hartley.
        Beside him an empty record of exactly that name, whose age would allow it."""
        empty = 'p-h000000008'
        with tempfile.TemporaryDirectory() as tmp:
            root = _hartleys(tmp)
            _person(root, empty, 'Thomas Hartley', 'living: false\nbirth: 1845~\n')
            _index(root)
            who = _ask(root, {'who': ['Thomas Hartley', 'Margaret Cole'], 'year': '1871', 'kind': 'marriage'})[0]['who'][0]
        self.assertEqual([(e['id'], e['sure']) for e in who['carry'] if e['fits']], [(THOMAS, False), (empty, False)])

    def test_a_death_of_another_year_is_somebody_elses(self) -> None:
        a = self.ask(who=['Thomas Hartley'], year='1944', kind='death')
        self.assertEqual(a['who'][0]['carry'][0]['id'], SON)
        self.assertIn(OLD, [e['id'] for e in a['who'][0]['carry'] if e['why_not'] == 'died 1811'])
        self.assertEqual([s['source'] for s in a['here']['same_event']], ['s-h000000001'])

    def test_parents_on_a_birth_are_read_as_parents(self) -> None:
        a = self.ask(who=['Calvin Hartley', 'Thomas Hartley', 'Margaret Cole'], year='1880', kind='birth')
        self.assertEqual(a['who'][1]['followed'], [THOMAS])
        self.assertEqual({e['id']: e['why_not'] for e in a['who'][1]['carry'] if not e['fits']},
                         {SON: 'too young for a parent, born 1873', OLD: 'dead before, died 1811'})

    def test_nobody_of_the_name_could_have_been_there(self) -> None:
        a = self.ask(who=['Thomas Hartley'], year='1700', kind='marriage')
        self.assertEqual({c['person'] for c in a['clashes']}, {THOMAS, SON, OLD})
        self.assertEqual(a['who'][0]['followed'], [])
        self.assertIn('Thomas Hartley: nobody of that name fits', self.printed(
            '--who', 'Thomas Hartley', '--year', '1700', '--kind', 'marriage'))

    def test_the_same_couple_on_another_day_or_in_another_town_clashes(self) -> None:
        couple = ['Thomas Hartley', 'Margaret Cole']
        for asked in ({'date': '1881-05', 'place': 'Fairview'}, {'date': '1871-02', 'place': 'Topeka, Shawnee County, Kansas'}):
            with self.subTest(asked=asked):
                a = self.ask(who=couple, kind='marriage', **asked)
                self.assertEqual([c['claims'] for c in a['clashes']], [['c-60730c8524']])
        # Another bride is another wedding, not a clash and not the same one.
        a = self.ask(who=['Thomas Hartley', 'Sarah Winterbourne'], year='1871', kind='marriage')
        self.assertEqual((a['clashes'], a['here']['same_event'], a['here']['same_time'], a['events']), ([], [], [], []))

    def test_married_name(self) -> None:
        a = self.ask(who=['Louisa Hartley'], date='1948-03-02', kind='death')
        self.assertEqual(a['who'][0]['carry'], [])
        self.assertEqual(_ids(a['who'][0]['by_marriage']), [LOUISA])
        self.assertEqual([c['id'] for c in a['said']], ['c-j7kb41gp32'])

    def test_misspelled_names_still_find_the_wedding(self) -> None:
        a = self.ask(who=['Tomas Hartly', 'Margret Cole'], year='1871', kind='marriage')
        self.assertEqual([w['followed'] for w in a['who']], [[THOMAS], [MARGARET]])
        self.assertEqual(_ids(a['events']), [WEDDING])

    def test_nobody_of_that_name(self) -> None:
        out = self.printed('--who', 'Augusta Winterbourne', '--year', '1890', '--kind', 'birth')
        self.assertIn('Augusta Winterbourne: nobody of that name\n', out)
        self.assertNotIn('new person', out)

    def test_places(self) -> None:
        self.assertEqual(self.ask(who=['Thomas Hartley'], place='Granton, Kansas')['where']['candidates'], [])
        other = self.ask(who=['Thomas Hartley'], place='Easton, Pennsylvania')['where']['candidates']
        self.assertEqual([p['agrees'] for p in other], [False])
        # Nothing on the list says which state this one was in at every time.
        unsure = self.ask(who=['Thomas Hartley'], place='Fairview, Nebraska', year='1871')
        self.assertEqual([(p['id'], p['agrees']) for p in unsure['where']['candidates']], [(FAIRVIEW, None)])
        self.assertFalse(unsure['who'][0]['carry'][0]['in_place'])
        out = self.printed('--who', 'Thomas Hartley', '--place', 'Fairview, Nebraska')
        self.assertIn(f'Fairview may be {FAIRVIEW} Fairview, Breton County, Kansas, USA', out)
        self.assertIn(f'Fairview = {FAIRVIEW} ', self.printed('--who', 'Thomas Hartley', '--place', 'Fairview, Kans.'))
        street = self.ask(who=['Thomas Hartley'], place='9 Oak Lane, Fairview, Kansas')['where']
        self.assertEqual((street['looked_up'], [(p['id'], p['agrees']) for p in street['candidates']]),
                         ('Fairview', [(FAIRVIEW, True)]))

    def test_living_and_private_names(self) -> None:
        a = self.ask(who=['Nell Quillfeather'], year='1990')
        self.assertEqual(_ids(a['who'][0]['carry']), [ELLEN])       # as `fha find --json` finds her
        self.assertEqual([m['mark'] for m in a['marks']],
                         ['living', '"Nell Quillfeather" is kept private on the record of'])
        plain = json.dumps(self.ask(who=['Ellen Hartley'], year='1990'))
        self.assertNotIn('Quillfeather', plain)

    def test_a_merged_person_is_shown_as_the_one_who_stays(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _hartleys(tmp)
            _person(root, 'p-h000000009', 'Tobias Winterbourne', f'living: false\nstatus: merged\nmerged_into: {SON}\n')
            _index(root)
            self.assertEqual(_ids(_ask(root, {'who': 'Tobias Winterbourne'})[0]['who'][0]['carry']), [SON])

    def test_page_by_address_or_number(self) -> None:
        for page in ('http://familysearch.org/ark:/61903/1:1:MW4K-ABC', 'www.familysearch.org/ark:/61903/1:1:MW4K-ABC/',
                     '1:1:MW4K-ABC', 'ark:/61903/1:1:MW4K-ABC', 'mw4k-abc'):
            with self.subTest(page=page):
                found = self.ask(who=['Ada Hartley'], page=page)['here']['page']['found']
                self.assertEqual([f['source'] for f in found], ['s-h000000001'])
        for page in ('1:1:MW4K-AB', 'https://www.familysearch.org/ark:/61903/1:1:ZZZZ-ZZZ'):
            with self.subTest(page=page):
                answer = self.ask(who=['Ada Hartley'], page=page)['here']['page']
                self.assertEqual((answer['asked'], answer['found'], answer['not_looked']), (page, [], 0))

    def test_a_no_is_not_said_for_records_nobody_looked_at(self) -> None:
        with mock.patch.object(brief, '_PAGES_READ', 1):
            out = self.printed('--who', 'Ada Hartley', '--page', '1:1:ZZZZ-ZZZ')
        self.assertIn('records were not looked at', out)
        self.assertIn('fha find --text "1:1:ZZZZ-ZZZ"', out)

    def test_it_uses_what_the_add_on_remembers(self) -> None:
        """The answer agrees with the add-on's own look-up, and with its memory
        in place no record is opened for it."""
        with tempfile.TemporaryDirectory() as tmp:
            root = _hartleys(tmp)
            past = datetime.datetime(2026, 1, 1).timestamp()
            for md in root.rglob('*.md'):
                os.utime(md, (past, past))
            _index(root)
            self.assertEqual(capture._host_check_url(root, {}, PAGE)['source'], 's-h000000001')
            capture._host_check_url(root, {}, 'https://example.org/none')
            with made_up_archive.files_opened(root) as opened:
                page = _ask(root, {'page': PAGE})[0]['here']['page']
            self.assertEqual([f['source'] for f in page['found']], ['s-h000000001'])
            self.assertEqual([f for f in opened if f.startswith(('sources/', 'inbox/'))], [])

    def test_it_writes_nothing(self) -> None:
        def state() -> dict:
            return {p.relative_to(self.root).as_posix(): (p.stat().st_mtime_ns, p.stat().st_size)
                    for p in self.root.rglob('*') if p.is_file()}
        before = state()
        self.ask(who=['Thomas Hartley', 'Margaret Cole'], place='Fairview', year='1871', kind='marriage', page=PAGE)
        self.assertEqual(state(), before)


# ── What it must never leave out ──────────────────────────────────────────────

BARLOWS = [f'p-b00000000{n}' for n in range(1, 6)]
HELEN, HELEN_UNDATED = 'p-d000000001', 'p-d000000002'
VICTOR, KEMPS = 'p-k000000001', [f'p-k00000001{n}' for n in range(5)]
FATHER, CHILD = 'p-g000000001', 'p-g000000002'
OWEN, OWEN_OLD, CARL, CARL_OLD = 'p-n000000001', 'p-n000000002', 'p-n000000003', 'p-n000000004'
WALTER, SCOTT, AMY, PAUL = 'p-w000000001', 'p-t000000001', 'p-t000000002', 'p-r000000001'


def _namesakes(folder: str) -> Path:
    """A small archive where every name is a trap."""
    root = Path(folder) / 'archive'
    _write(root, 'fha.yaml', 'roots: {}\n')
    for pid in BARLOWS:
        _person(root, pid, 'Neil Barlow')
    _person(root, HELEN, 'Helen Dorsey')
    _person(root, HELEN_UNDATED, 'Helen Dorsey')
    _person(root, VICTOR, 'Victor Kemp', 'living: true\nrestricted: true\n')
    for pid, given in zip(KEMPS, ('Ada', 'Clara', 'Edith', 'Frances', 'Hannah'), strict=True):
        _person(root, pid, f'{given} Kemp', 'living: true\n')
    _person(root, FATHER, 'James Robert Bradford')
    _person(root, CHILD, 'Alex James Bradford')
    _person(root, OWEN, 'Owen Lindqvist')
    _person(root, OWEN_OLD, 'Owen Lindquist')
    _person(root, CARL, 'Carl Penrose')
    _person(root, CARL_OLD, 'Carl Pennrose', 'living: false\nrestricted: by-request\n')
    _person(root, WALTER, 'Walter Briggs')
    _person(root, SCOTT, 'Scott Tillman')
    _person(root, AMY, 'Amy Tillman')
    _person(root, PAUL, 'Paul Penrose')
    _source(root, 1, 'Barlow register', '', [
        _claim(1, 'death', 'Neil died', f'deceased: {BARLOWS[4]}', '1901-02-03')])
    _source(root, 2, 'Dorsey register', '', [
        _claim(2, 'birth', 'Helen born', f'child: {HELEN}', '1850-06-01')])
    _source(root, 3, 'Kemp household', '', [
        _claim(10 + n, 'birth', 'a child born', f'child: {pid}, parent: {VICTOR}', f'19{60 + n}')
        for n, pid in enumerate(KEMPS)])
    _source(root, 4, 'Kemp letter', VICTOR, [
        _claim(4, 'residence', 'Victor in Easton', f'subject: {VICTOR}', '1975', '  place_text: Easton\n')],
        f'restricted: true\nsource_date: 1975\nexternal_links:\n  - url: {PAGE}\n')
    _source(root, 5, 'Bradford papers', '', [
        _claim(5, 'relationship', 'father and son', f'child: {CHILD}, parent: {FATHER}', '1880'),
        _claim(6, 'birth', 'James born', f'child: {FATHER}', '1850')])
    _source(root, 6, 'Avery papers', '"[[Cody Avery]]"', [], 'restricted: true\n')
    _write(root, 'notes/avery.md', '# Avery\n\nPerhaps a cousin of [[Cody Lee Avery]].\n')
    _source(root, 7, 'Briggs papers', '', [
        *(_claim(20 + n, 'census', f'Walter counted {n}', f'subject: {WALTER}', f'18{50 + n}') for n in range(4)),
        *(_claim(30 + n, 'residence', f'Walter lived {n}', f'subject: {WALTER}', f'18{60 + n}') for n in range(3)),
        *(_claim(40 + n, 'marriage', f'Walter married {n}', f'spouse: [{WALTER}, {BARLOWS[n]}]', f'18{70 + n}')
          for n in range(5)),
        _claim(50, 'death', 'Walter died', f'deceased: {WALTER}', '1899', status='rejected'),
        _claim(51, 'death', 'Walter died', f'deceased: {WALTER}', '1898', status='superseded'),
        _claim(52, 'burial', 'Walter buried', f'deceased: {WALTER}', '1897', '  restricted: true\n')])
    for n, more in ((8, ''), (9, 'copy_of: s-h000000008\n')):
        _source(root, n, f'Tillman wedding, copy {n - 7}', '', [
            _claim(52 + n, 'marriage', 'Scott married Amy', f'spouse: [{SCOTT}, {AMY}]', '1905')], more)
    _source(root, 10, 'Tillman note', '', [
        _claim(70, 'divorce', 'No divorce', f'spouse: [{SCOTT}, {AMY}]', '1910', '  negated: true\n')])
    _write(root, 'notes/questions.md', '# Open Questions\n\n## Q: Where did Owen land?\n- status: open\n'
           f'- refs: [{OWEN_OLD}]\n\n## Q: Who was Owen?\n- status: open\n- id: h-n000000001\n- refs: [{OWEN_OLD}]\n')
    _index(root)
    return root


class NothingLeftOutTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.root = _namesakes(cls._tmp.name)

    def ask(self, **record) -> dict:
        return _ask(self.root, record)[0]

    def run_fha(self, *args: str) -> str:
        """What a command prints. 1 is a look-up that found nothing."""
        code, out, err = _quietly(fha.main, [args[0], '--root', str(self.root), *args[1:]])
        self.assertEqual((code, err), (0, ''), args)
        return out

    def printed(self, *args: str) -> str:
        return self.run_fha('brief', *args)

    def section(self, out: str, title: str) -> list[str]:
        """The lines of one part of the answer."""
        lines, inside = [], False
        for line in out.splitlines():
            if line[:14].strip():
                inside = line.startswith(title)
            if inside:
                lines.append(line[15:])
        return lines

    # The facts of everyone who fits.

    def test_the_fifth_namesake_has_the_death(self) -> None:
        asked = ('--who', 'Neil Barlow', '--year', '1901', '--kind', 'death')
        a = self.ask(who=['Neil Barlow'], year='1901', kind='death')
        self.assertEqual([(c['id'], c['about']) for c in a['said']], [('c-h000000001', [BARLOWS[4]])])
        self.assertEqual([s['source'] for s in a['here']['same_event']], ['s-h000000001'])
        self.assertEqual(a['who'][0]['carry'][0]['id'], BARLOWS[4])      # shown first, not cut
        self.assertEqual(set(a['who'][0]['followed']), set(BARLOWS))
        out = self.printed(*asked)
        self.assertNotIn('none found', out)
        self.assertIn(f'about {BARLOWS[4]}', out)
        # Two of one name: the one the birth is of comes first, and nothing clashes.
        a = self.ask(who=['Helen Dorsey'], date='1850-06-01', kind='birth')
        self.assertEqual((a['who'][0]['carry'][0]['id'], a['clashes']), (HELEN, []))

    def test_an_event_of_somebody_who_only_sounds_alike(self) -> None:
        """Somebody has the name, and the very event is on file under a name that sounds like it."""
        a = self.ask(who=['Carl Penrose'], year='1901', kind='death')
        self.assertEqual(a['said'], [])
        with tempfile.TemporaryDirectory() as tmp:
            root = _namesakes(tmp)
            _person(root, 'p-b000000009', 'Neil Barlov')
            _source(root, 20, 'Another register', '', [
                _claim(90, 'death', 'Neil died', 'deceased: p-b000000009', '1905-02-03')])
            _index(root)
            a = _ask(root, {'who': 'Neil Barlow', 'year': '1905', 'kind': 'death'})[0]
            self.assertIn('c-h000000090', [c['id'] for c in a['said'] if c['same_event']])

    def test_research_files_beyond_the_limit_are_counted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _namesakes(tmp)
            for pid in BARLOWS:
                _write(root, f'people/stubs/barlow__research_{pid}.md',
                       f'---\nid: {pid}\n---\n\n## Open Questions\n\n## Q: When did {pid} move?\n- status: open\n')
            _index(root)
            asked = {'who': 'Neil Barlow'}
            self.assertEqual((len(_ask(root, asked)[0]['open']), _ask(root, asked)[0]['research_not_read']), (5, 0))
            with mock.patch.object(brief, '_RESEARCH_READ', 2):
                self.assertEqual(_ask(root, asked)[0]['research_not_read'], 3)
                _code, out, _err = _quietly(fha.main, ['brief', '--root', str(root), '--who', 'Neil Barlow'])
            self.assertIn('research files read for 2 of 5', out)

    # Another date.

    def test_a_birth_one_year_off_is_said_beside_a_namesake_who_fits(self) -> None:
        a = self.ask(who=['Helen Dorsey'], year='1851', kind='birth')
        self.assertEqual([c['id'] for c in a['said']], ['c-h000000002'])
        self.assertEqual([(c['person'], c['claims']) for c in a['clashes']], [(HELEN, ['c-h000000002'])])
        self.assertEqual(a['here']['same_event'], [])
        out = self.printed('--who', 'Helen Dorsey', '--year', '1851', '--kind', 'birth')
        self.assertIn(f'Helen Dorsey may be {HELEN_UNDATED}', out)
        self.assertIn(f'under another date: {HELEN} Helen Dorsey (same name), born 1 June 1850', out)
        self.assertIn('Helen Dorsey: born 1 June 1850', self.section(out, 'Clashes')[0])
        self.assertIn('c-h000000002', self.section(out, 'Said already')[0])

    def test_an_estimate_on_the_record_is_a_date_too(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _namesakes(tmp)
            _person(root, BARLOWS[0], 'Neil Barlow', "living: false\nbirth: '1850'\n")
            _index(root)
            clashes = _ask(root, {'who': 'Neil Barlow', 'year': '1851', 'kind': 'birth'})[0]['clashes']
        self.assertEqual([(c['person'], c['text']) for c in clashes],
                         [(BARLOWS[0], 'born 1850 by the estimate on the record')])

    def test_a_record_that_says_it_did_not_happen(self) -> None:
        asked = ('--who', 'Scott Tillman', 'Amy Tillman', '--kind', 'divorce')
        a = self.ask(who=['Scott Tillman', 'Amy Tillman'], year='1910', kind='divorce')
        self.assertEqual([c['claims'] for c in a['clashes']], [['c-h000000070']])
        self.assertIn('did not happen', self.section(self.printed(*asked, '--year', '1910'), 'Clashes')[0])
        self.assertEqual(self.ask(who=['Scott Tillman', 'Amy Tillman'], year='1915', kind='divorce')['clashes'], [])

    # Marks.

    def test_the_marks_of_the_person_asked_about_are_never_cut(self) -> None:
        marks = self.section(self.printed('--who', 'Victor Kemp'), 'Marks')
        self.assertEqual(marks[0], f'living, restricted: {VICTOR} Victor Kemp')
        self.assertEqual(sum('Kemp' in m and m.startswith('living: ') for m in marks), 4)
        self.assertIn('and 1 more, listed by --json', marks)
        everyone = {m['id'] for m in self.ask(who=['Victor Kemp'])['marks']}
        self.assertLessEqual({VICTOR, *KEMPS}, everyone)

    def test_a_restricted_person_of_the_family_is_marked(self) -> None:
        marks = [(m['id'], m['mark']) for m in self.ask(who=['Ada Kemp'])['marks']]
        self.assertEqual(marks, [(KEMPS[0], 'living'), (VICTOR, 'living'), (VICTOR, 'restricted')])

    def test_restricted_claims_and_sources_are_marked(self) -> None:
        a = self.ask(who=['Walter Briggs'], year='1897', kind='burial')
        self.assertIn(('c-h000000052', 'restricted'), [(m['id'], m['mark']) for m in a['marks']])
        out = self.printed('--who', 'Walter Briggs', '--year', '1897', '--kind', 'burial')
        self.assertIn('restricted: c-h000000052', out)
        self.assertIn('s-h000000007, restricted', out)
        self.assertNotIn('nothing restricted', out)
        # The claim is there of its source alone, with no person marked.
        for asked in ({'who': ['Victor Kemp'], 'year': '1990', 'kind': 'residence'}, {'page': PAGE},
                      {'who': ['Cody Avery']}):
            with self.subTest(asked=asked):
                self.assertTrue([m for m in self.ask(**asked)['marks'] if m['of'] == 'source' and m['mark'] == 'restricted'])

    def test_a_mark_made_since_the_last_index_counts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _namesakes(tmp)
            _person(root, WALTER, 'Walter Briggs', 'living: false\nrestricted: by-request\n')
            marks = _ask(root, {'who': 'Walter Briggs'})[0]['marks']
        self.assertIn((WALTER, 'restricted'), [(m['id'], m['mark']) for m in marks])

    # Names with no person file.

    def test_a_name_a_record_gives_and_nobody_has(self) -> None:
        who = self.ask(who=['Cody Avery'])['who'][0]
        self.assertEqual([(n['source'], n['file']) for n in who['named_in']],
                         [('s-h000000006', 'sources/other/made-up-6_s-h000000006.md'), ('', 'notes/avery.md')])
        out = self.section(self.printed('--who', 'Cody Avery'), 'Who')
        self.assertEqual(out[:3], ['Cody Avery: nobody of that name',
                                   '  named in s-h000000006 Avery papers (no person on file)',
                                   '  named in notes/avery.md as "cody lee avery" (no person on file)'])
        self.assertEqual(self.ask(who=['Helen Dorsey'])['who'][0]['named_in'], [])      # tied to a person

    # A merge.

    def test_questions_follow_a_merge(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _namesakes(tmp)
            self.assertEqual(_ask(root, {'who': 'Owen Lindqvist'})[0]['open'], [])
            for old, stays in ((OWEN_OLD, OWEN), (CARL_OLD, CARL)):
                code, _out, err = _quietly(fha.main, ['confirm', 'merge', old, '--into', stays, '--reason', 'one man',
                                                      '--root', str(root)])
                self.assertEqual(code, 0, err)
            # Whatever the merge rewrote, a question typed since may still carry the old id.
            questions = root / 'notes' / 'questions.md'
            questions.write_text(questions.read_text(encoding='utf-8').replace(OWEN, OWEN_OLD), encoding='utf-8')
            _index(root)
            a = _ask(root, {'who': 'Owen Lindqvist'})[0]
            self.assertEqual({q['question'] for q in a['open']}, {'Where did Owen land?', 'Who was Owen?'})
            self.assertEqual({q['person'] for q in a['open']}, {OWEN})
            # With the shared list out of the way: the working answer alone.
            with mock.patch.object(brief._Brief, '_open_in', return_value=[]):
                self.assertEqual(_ids(_ask(root, {'who': 'Owen Lindqvist'})[0]['open']), ['h-n000000001'])
            # What was asked for under the merged record still holds.
            marks = _ask(root, {'who': 'Carl Penrose'})[0]['marks']
            self.assertIn((CARL, 'restricted'), [(m['id'], m['mark']) for m in marks])

    # The commands it prints.

    def _commands(self, out: str) -> list[list[str]]:
        return [shlex.split(c)[1:] for line in out.splitlines()
                for c in re.findall(r'fha (?:find|compare) .*?(?= and fha |$| reads them all)', line)]

    def test_the_commands_for_the_rest_show_the_rest(self) -> None:
        for args in (['--kind', 'census'], ['--kind', 'residence'], ['--kind', 'marriage']):
            with self.subTest(args=args):
                asked = ['--who', 'Walter Briggs', *args]
                out = self.printed(*asked)
                hidden = [c['id'] for c in self.ask(who=['Walter Briggs'], kind=args[1])['said']][brief.SHOWN['said']:]
                self.assertTrue(hidden)
                self.assertTrue([m for m in self.section(out, 'Said already') if m.startswith(f'and {len(hidden)} more')])
                shown = ''.join(self.run_fha(*c, '--json') for c in self._commands(out))
                for cid in hidden:
                    self.assertIn(cid, shown)
        # The rest belongs to three or more people: no single table has it.
        barlows = {'who': ['Neil Barlow'], 'kind': 'marriage'}
        with mock.patch.dict(brief.SHOWN, said=1):
            self.assertIn('and 4 more, listed by --json', self.printed('--who', 'Neil Barlow', '--kind', 'marriage'))
        self.assertEqual(len(self.ask(**barlows)['said']), 5)

    def test_the_commands_for_more_people_show_them(self) -> None:
        for name in ('Neil Barlow', 'Neil Bar', 'Barlow', 'Kemp', 'Neil "Red" Barlow'):
            with self.subTest(name=name), mock.patch.dict(brief.SHOWN, people=1, alike=0):
                out = self.printed('--who', name)
                who = self.ask(who=[name])['who'][0]
                hidden = who['rest']['carry'] + who['rest']['alike']
                self.assertTrue(hidden)
                shown = ''.join(self.run_fha(*c) for c in self._commands(out))
                for pid in hidden:
                    self.assertIn(pid, shown)

    def test_the_command_for_an_address_finds_it(self) -> None:
        for page in ('1:1:MW4K-ABC', PAGE, 'http://familysearch.org/ark:/61903/1:1:MW4K-ABC'):
            with self.subTest(page=page), mock.patch.object(brief, '_PAGES_READ', 0):
                out = self.printed('--page', page)
                self.assertIn('were not looked at', out)
                self.assertIn('s-h000000004', ''.join(self.run_fha(*c) for c in self._commands(out)))
        self.assertEqual(brief._in_quotes('Neil "Red" $Barlow`'), 'Neil Red Barlow')

    def test_what_json_is_said_to_list_is_there(self) -> None:
        with mock.patch.dict(brief.SHOWN, here=0, clashes=0, people=0, open=0):
            out = self.printed('--who', 'Helen Dorsey', '--year', '1851', '--kind', 'birth')
            self.assertIn('and 1 more, listed by --json', self.section(out, 'Clashes'))
            a = json.loads(self.printed('--who', 'Helen Dorsey', '--year', '1851', '--kind', 'birth', '--json'))
        self.assertEqual(len(a['records'][0]['clashes']), 1)
        self.assertEqual(a['records'][0]['who'][0]['rest']['carry'], [HELEN_UNDATED, HELEN])

    # How a name matched.

    def test_equals_is_kept_for_the_name_with_dates_that_agree(self) -> None:
        def line(*args: str) -> str:
            return self.section(self.printed('--who', *args), 'Who')[0]
        self.assertIn(f'James Robert Bradford may be {CHILD} Alex James Bradford (part of the name: James and Bradford)',
                      '\n'.join(self.section(self.printed('--who', 'James Robert Bradford', '--year', '1890'), 'Who')
                                ).replace('  or ', 'James Robert Bradford may be '))
        self.assertIn(f'James Robert Bradford = {FATHER}', line('James Robert Bradford', '--year', '1890'))
        self.assertIn(f'James Robert Bradford may be {FATHER}', line('James Robert Bradford'))                  # no date asked
        self.assertIn(f'may be {FATHER}', line('James Robert Bradford', '--year', '1890', '--kind', 'death'))   # no death on file
        self.assertIn(f'may be {SCOTT} Scott Tillman (same name)', line('Scott Tillman', '--year', '1907'))     # no birth or death
        # A year off may be the same death, and is not one that agrees.
        self.assertIn(f'may be {BARLOWS[4]}', line('Neil Barlow', '--date', '1901-02-12', '--kind', 'death'))
        self.assertIn(f'may be {FATHER} James Robert Bradford (part of the name)', line('James Bradford', '--year', '1890'))
        # Four others of the name have no dates, so any of them may have died that year.
        self.assertIn(f'may be {BARLOWS[4]}', line('Neil Barlow', '--year', '1901', '--kind', 'death'))

    def test_two_of_one_name_whose_dates_agree_are_both_may_be(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _namesakes(tmp)
            _source(root, 20, 'Another register', '', [
                _claim(90, 'death', 'Neil died', f'deceased: {BARLOWS[0]}', '1901-09')])
            _index(root)
            carry = _ask(root, {'who': 'Neil Barlow', 'year': '1901', 'kind': 'death'})[0]['who'][0]['carry']
        self.assertEqual([e['sure'] for e in carry], [False] * 4)
        self.assertEqual([e['same_event'] for e in carry], [True, True, False, False])

    def test_how_a_name_that_is_spelled_otherwise_matched(self) -> None:
        def alike(name: str) -> dict[str, str]:
            return {e['id']: e['match'] for e in self.ask(who=[name])['who'][0]['alike']}
        self.assertEqual(alike('Walther Brigs'), {WALTER: 'sounds alike'})
        self.assertEqual(alike('Pavel Penrose')[PAUL], 'nickname or other form')

    # The smaller ones.

    def test_rejected_and_superseded_facts_are_counted(self) -> None:
        a = self.ask(who=['Walter Briggs'], year='1899', kind='death')
        self.assertEqual({c['id']: c['status'] for c in a['left_out']},
                         {'c-h000000050': 'rejected', 'c-h000000051': 'superseded'})
        self.assertIn('left out: 1 rejected, 1 superseded, listed by --json',
                      self.printed('--who', 'Walter Briggs', '--year', '1899', '--kind', 'death'))

    def test_two_copies_of_one_record_are_one(self) -> None:
        out = self.printed('--who', 'Scott Tillman', 'Amy Tillman', '--year', '1905', '--kind', 'marriage')
        here = [line for line in self.section(out, 'Here already?') if 's-h' in line]
        self.assertEqual(len(here), 1)
        self.assertIn('s-h000000008 Tillman wedding, copy 1, one record with s-h000000009', here[0])
        self.assertIn('s-h000000009, one record with s-h000000008', out)
        who = self.ask(who=['Scott Tillman'])['who'][0]['carry'][0]
        self.assertEqual(who['records'], 2)      # the wedding, and the note

    def test_a_damaged_index_names_the_command_that_mends_it(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _namesakes(tmp)
            db = root / '.cache' / 'index.sqlite'
            with sqlite3.connect(db) as conn:
                page = conn.execute("SELECT rootpage FROM sqlite_master WHERE name = 'aliases'").fetchone()[0]
                size = conn.execute('PRAGMA page_size').fetchone()[0]
            conn.close()
            data = bytearray(db.read_bytes())
            data[(page - 1) * size + 100:page * size] = b'\xff' * (size - 100)
            data[(page - 1) * size:(page - 1) * size + 8] = b'\xff' * 8
            db.write_bytes(data)
            # The first look at the table must pass, as it does when only a later page is damaged.
            for error in (None, sqlite3.DatabaseError('database disk image is malformed')):
                with self.subTest(error=error), mock.patch.object(
                        brief, '_Lists', side_effect=error) if error else contextlib.nullcontext():
                    code, out, err = _quietly(fha.main, ['brief', '--root', str(root), '--who', 'Neil Barlow'])
                    self.assertEqual((code, out), (3, ''))
                    self.assertIn('`fha index`', err)
                    self.assertNotIn('fha doctor', err)

    def test_an_index_that_may_be_behind_says_so_in_the_answer(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _namesakes(tmp)

            def data() -> tuple[dict, str]:
                args = ['brief', '--root', str(root), '--who', 'Neil Barlow']
                return json.loads(_quietly(fha.main, [*args, '--json'])[1]), _quietly(fha.main, args)[1]
            as_json, printed = data()
            self.assertEqual((as_json['index_behind'], as_json['index_note']), (False, ''))
            self.assertNotIn('fha index', printed)
            later = datetime.datetime.now().timestamp() + 60
            os.utime(next((root / 'people').rglob('*.md')), (later, later))
            as_json, printed = data()
            self.assertTrue(as_json['index_behind'])
            self.assertIn('fha index', as_json['index_note'])
            self.assertIn('fha index', printed)


ANNE, ANN, ANNA = 'p-a000000001', 'p-a000000002', 'p-a000000003'
EASTON, FAIRVIEWER, JOHN_HENRY = 'p-s000000001', 'p-s000000002', 'p-s000000003'
MARY, POLLY = 'p-s000000004', 'p-s000000005'


def _near_names(folder: str) -> Path:
    """Two women whose names sound alike, and two men of one name."""
    root = Path(folder) / 'archive'
    _write(root, 'fha.yaml', 'roots: {}\n')
    _person(root, ANNE, 'Anne Tolley')
    _person(root, ANN, 'Ann Tolley')
    _person(root, ANNA, 'Anna Tolley')
    _person(root, EASTON, 'John Smithers')
    _person(root, FAIRVIEWER, 'John Smithers')
    _person(root, JOHN_HENRY, 'John Henry Smithers')
    _person(root, MARY, 'Mary Ogden')
    _person(root, POLLY, 'Polly Ogden', 'living: false\nname_variants:\n  - Mary Ogden\n')
    _source(root, 1, 'Tolley register', '', [
        _claim(1, 'death', 'Ann died', f'deceased: {ANN}', '1888-04-01'),
        _claim(2, 'death', 'Anna died', f'deceased: {ANNA}', '1858'),
        _claim(3, 'baptism', 'Ann baptised', f'child: {ANN}', '1820-05-01')])
    _source(root, 2, 'Smithers papers', '', [
        _claim(10, 'birth', 'John born', f'child: {EASTON}', '1850'),
        _claim(11, 'residence', 'John in Easton', f'subject: {EASTON}', '1885', '  place_text: Easton\n'),
        _claim(12, 'residence', 'John in Fairview', f'subject: {FAIRVIEWER}', '1885', '  place_text: Fairview\n'),
        _claim(13, 'birth', 'Mary born', f'child: {MARY}', '1850')])
    _index(root)
    return root


class NearNamesTests(unittest.TestCase):
    """A sound-alike whose death may be this one, and "=" beside a namesake."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.root = _near_names(cls._tmp.name)

    def ask(self, **record) -> dict:
        return _ask(self.root, record)[0]

    def test_a_sound_alike_who_died_a_year_before_is_said_and_clashes(self) -> None:
        a = self.ask(who=['Anne Tolley'], year='1889', kind='death')
        self.assertEqual(_ids(a['who'][0]['carry']), [ANNE])
        self.assertEqual(_ids(a['who'][0]['alike']), [ANN])      # Anna, thirty years off, stays out
        self.assertEqual(a['who'][0]['more_alike'], 1)
        self.assertEqual([c['id'] for c in a['said']], ['c-h000000001'])
        self.assertEqual([(c['person'], c['claims']) for c in a['clashes']], [(ANN, ['c-h000000001'])])
        code, out, _err = _quietly(fha.main, ['brief', '--root', str(self.root), '--who', 'Anne Tolley',
                                              '--year', '1889', '--kind', 'death'])
        self.assertEqual(code, 0)
        self.assertIn(f'under another date: {ANN} Ann Tolley (sounds alike), died 1 April 1888', out)

    def test_two_years_is_near_and_three_is_not(self) -> None:
        for year, near in (('1890', [ANN]), ('1891', []), ('1886', [ANN]), ('1885', [])):
            with self.subTest(year=year):
                a = self.ask(who=['Anne Tolley'], year=year, kind='death')
                self.assertEqual((_ids(a['who'][0]['alike']), [c['person'] for c in a['clashes']]), (near, near))

    def test_a_burial_counts_for_a_death_and_does_not_clash_with_it(self) -> None:
        a = self.ask(who=['Anne Tolley'], year='1889', kind='burial')
        self.assertIn(ANN, _ids(a['who'][0]['alike']))
        self.assertEqual([c['id'] for c in a['said']], ['c-h000000001'])
        self.assertEqual(a['clashes'], [])

    def test_a_baptism_counts_for_a_birth(self) -> None:
        a = self.ask(who=['Anne Tolley'], year='1819', kind='birth')
        self.assertIn(ANN, _ids(a['who'][0]['alike']))
        self.assertEqual(([c['id'] for c in a['said']], a['clashes']), (['c-h000000003'], []))

    def test_a_sound_alike_dead_just_before_a_census_is_listed(self) -> None:
        alike = self.ask(who=['Anne Tolley'], year='1889', kind='census')['who'][0]['alike']
        self.assertEqual([(e['id'], e['why_not']) for e in alike], [(ANN, 'dead before, died 1 April 1888')])

    def test_a_near_death_is_not_cut_from_a_long_list(self) -> None:
        with mock.patch.dict(brief.SHOWN, alike=0):
            who = self.ask(who=['Anne Tolley'], year='1889', kind='burial')['who'][0]
        self.assertEqual((_ids(who['alike']), who['rest']['alike']), ([ANN], [ANNA]))

    def test_another_day_of_the_same_year_is_near(self) -> None:
        a = self.ask(who=['Anne Tolley'], date='1888-09-09', kind='death')
        self.assertEqual((_ids(a['who'][0]['alike']), [c['person'] for c in a['clashes']]), ([ANN], [ANN]))

    def test_of_many_near_deaths_the_nearest_are_listed_and_the_rest_counted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _near_names(tmp)
            years = {f'p-b00000000{n}': year for n, year in enumerate((1891, 1890, 1887, 1889, 1888), start=1)}
            for pid in years:
                _person(root, pid, 'Ann Tolley')
            _source(root, 3, 'Tolley burials', '', [
                _claim(30 + n, 'death', 'Ann died', f'deceased: {pid}', str(year))
                for n, (pid, year) in enumerate(years.items())])
            _index(root)
            with mock.patch.dict(brief.SHOWN, alike=0, near=1):
                who = _ask(root, {'who': ['Anne Tolley'], 'year': '1889', 'kind': 'death'})[0]['who'][0]
                code, out, _err = _quietly(fha.main, ['brief', '--root', str(root), '--who', 'Anne Tolley',
                                                      '--year', '1889', '--kind', 'death'])
        # The one of 1889, though the one of 1890 fits too and stands before them; then a year off, then two.
        self.assertEqual(_ids(who['alike']), ['p-b000000004'])
        self.assertEqual(who['rest']['alike'], ['p-b000000002', 'p-b000000005', ANN, 'p-b000000001', 'p-b000000003'])
        self.assertEqual((who['more_alike'], who['more_near']), (6, 5))      # and Anna, thirty years off
        self.assertEqual(code, 0)
        self.assertIn('  and 6 more who sound alike, 5 of them with a birth or a death within 2 years of that date: '
                      'fha find --sounds-like "Anne Tolley"', out)

    def test_equals_is_not_said_while_a_namesake_fits(self) -> None:
        a = self.ask(who=['John Smithers'], year='1885', kind='census', place='Fairview')
        carry = a['who'][0]['carry']
        # The Easton man has a record of that very year, and still does not come before the Fairview one.
        self.assertEqual([(e['id'], e['sure']) for e in carry],
                         [(FAIRVIEWER, False), (EASTON, False), (JOHN_HENRY, False)])
        # With no place, or one that tells nobody apart, the order is by the dates and the name.
        for place in ('', 'Granton'):
            with self.subTest(place=place):
                carry = self.ask(who=['John Smithers'], year='1885', kind='census', place=place)['who'][0]['carry']
                self.assertEqual(([e['sure'] for e in carry], carry[0]['id']), ([False] * 3, EASTON))

    def test_equals_is_not_said_while_somebody_has_the_name_among_others(self) -> None:
        carry = self.ask(who=['Mary Ogden'], year='1885')['who'][0]['carry']
        self.assertEqual([(e['id'], e['sure']) for e in carry], [(MARY, False), (POLLY, False)])

    def test_equals_stays_when_one_who_goes_by_the_name_fits(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _near_names(tmp)

            def fitting() -> list[tuple[str, bool]]:
                carry = _ask(root, {'who': 'John Smithers', 'year': '1885', 'kind': 'census', 'place': 'Fairview'}
                             )[0]['who'][0]['carry']
                return [(e['id'], e['sure']) for e in carry if e['fits']]
            deaths = [_claim(20, 'death', 'John died', f'deceased: {FAIRVIEWER}', '1861')]
            _source(root, 3, 'Fairview burials', '', deaths)
            _index(root)
            self.assertEqual(fitting(), [(EASTON, False), (JOHN_HENRY, False)])      # he may be on the record too
            deaths.append(_claim(21, 'death', 'John Henry died', f'deceased: {JOHN_HENRY}', '1862'))
            _source(root, 3, 'Fairview burials', '', deaths)
            _index(root)
            self.assertEqual(fitting(), [(EASTON, True)])

    def test_equals_does_not_rest_on_a_draft(self) -> None:
        """The brief is asked again while the owner looks over the draft itself."""
        with tempfile.TemporaryDirectory() as tmp:
            root = _near_names(tmp)
            for status, sure in (('suggested', False), ('accepted', True)):
                with self.subTest(status=status):
                    _source(root, 4, 'Anna in the paper', '', [
                        _claim(22, 'death', 'Mary died', f'deceased: {MARY}', '1899', status=status),
                        _claim(23, 'death', 'Polly died', f'deceased: {POLLY}', '1860')])
                    _index(root)
                    who = _ask(root, {'who': 'Mary Ogden', 'year': '1899', 'kind': 'death'})[0]['who'][0]
                    self.assertEqual([(e['id'], e['sure']) for e in who['carry'] if e['fits']], [(MARY, sure)])
                with self.subTest(rules_a_namesake_out=status):
                    _source(root, 5, 'Fairview burials', '', [
                        _claim(24, 'death', 'John died', f'deceased: {FAIRVIEWER}', '1861', status=status),
                        _claim(25, 'death', 'John Henry died', f'deceased: {JOHN_HENRY}', '1862')])
                    _index(root)
                    who = _ask(root, {'who': 'John Smithers', 'year': '1885', 'kind': 'census'})[0]['who'][0]
                    self.assertEqual([(e['id'], e['sure']) for e in who['carry'] if e['fits']], [(EASTON, sure)])


class AskedWrongTests(unittest.TestCase):

    def refused(self, raw: object, *wanted: str) -> None:
        with self.assertRaises(brief.BriefInputError) as cm:
            brief._record(raw, 3)
        for text in ('Record 3', *wanted):
            self.assertIn(text, str(cm.exception))

    def test_a_wrong_record_is_named(self) -> None:
        self.refused({'who': ['Ada Hartley'], 'plase': 'Fairview'}, '"plase"', 'did you mean "place"')
        self.refused({'who': ['Ada Hartley'], 'kind': 'wedding'}, '"wedding"', 'marriage')
        self.refused({'who': ['Ada Hartley'], 'year': 'banana'}, 'banana', 'about 1880')
        self.refused({'who': ['Ada Hartley'], 'year': '1880', 'date': '1881'}, 'not both')
        self.refused({'who': 'Thomas Hartley, Margaret Cole'}, 'two names')
        self.refused({'year': '1880'}, 'at least one name')
        self.refused({'page': '12'}, 'too short')
        self.refused('Thomas Hartley', 'not a record')
        self.assertEqual(brief._record({'who': 'Thomas Hartley, Jr.', 'year': 'about 1840'})['date'], '1840~')

    def test_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'waiting.yaml'
            path.write_text('- who: [Ada Hartley]\n  date: 1871-03-04\n  page: 0012345\n  place: null\n', encoding='utf-8')
            self.assertEqual(brief.read_records(path), [
                {'who': ['Ada Hartley'], 'place': '', 'date': '1871-03-04', 'kind': '', 'page': '0012345'}])
            path.with_suffix('.json').write_text('[{"who": ["Ada Hartley"], "year": 1871, "place": null}]', encoding='utf-8')
            self.assertEqual(brief.read_records(path.with_suffix('.json'))[0]['date'], '1871')
            for text in ('- who: [Ada\n  b: c', 'who: Ada Hartley', '', '- who: [A B]\n' * 101):
                path.write_text(text, encoding='utf-8')
                with self.subTest(text=text[:20]), self.assertRaises(brief.BriefInputError):
                    brief.read_records(path)
            path.write_bytes('- who: [Zoë Hartley]\n'.encode('cp1252'))
            with self.assertRaises(brief.BriefInputError):
                brief.read_records(path)

    def test_exit_codes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'fha.yaml').write_text('roots: {}\n', encoding='utf-8')
            for args, code in ((['--who', 'Ada Hartley'], 3), (['--who', 'Ada Hartley', '--kind', 'x'], 2),
                               (['--from-file', 'no.yaml'], 2), (['--from-file', 'a.yaml', '--who', 'Ada'], 2)):
                with self.subTest(args=args):
                    got, out, err = _quietly(fha.main, ['brief', '--root', tmp, *args])
                    self.assertEqual((got, out), (code, ''))
                    self.assertIn('ERROR', err)


# ── The same answers as the single commands ───────────────────────────────────

class SameAsTheSingleCommandsTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.root = Path(cls._tmp.name) / 'archive'
        cls.made = make_large_archive.make_archive(cls.root, 300, 900)
        cls.rng = rng = random.Random(1871)
        pids = cls.made['people']
        cls.parties = []
        for n in range(60):
            who, year = rng.sample(pids, 3), rng.randint(1800, 1990)
            cls.parties.append((who[0], year))
            _write(cls.root, f'events/party-{n}_e-h{n:09d}.md',
                   f'---\nid: e-h{n:09d}\ntitle: Party {n}\nkind: reunion\ndate: {year}\n'
                   f'subjects: ["[[{who[0]}]]"]\npeople: [{", ".join(chr(34) + "[[" + p + "]]" + chr(34) for p in who)}]\n---\n')
        questions = '# Open Questions\n\n' + '\n'.join(
            f'## Q: Question {n}?\n- status: {rng.choice(["open", "answered", "open"])}\n- refs: [{rng.choice(pids)}]\n'
            for n in range(120))
        _write(cls.root, 'notes/questions.md', questions)
        for pid in pids[::9]:
            person = next((cls.root / 'people').rglob(f'*_{pid}.md'))
            _write(cls.root, person.relative_to(cls.root).as_posix().replace(f'_{pid}', f'_research_{pid}'),
                   f'---\nid: {pid}\n---\n\n## Open Questions\n\n## Q: When did {pid} move?\n- status: open\n- refs: [{pid}]\n')
        _index(cls.root)
        cls.config = _lib.load_fha_yaml(cls.root)
        with sqlite3.connect(cls.root / '.cache' / 'index.sqlite') as conn:
            cls.towns = [r[0] for r in conn.execute('SELECT DISTINCT hierarchy FROM places WHERE hierarchy IS NOT NULL '
                                                    'ORDER BY hierarchy')]
        conn.close()

    def _name(self) -> str:
        """A name of the archive: whole, short, a surname, misspelled or mixed."""
        rng, names = self.rng, self.made['names']
        words = names[rng.choice(self.made['people'])].split()
        way = rng.randrange(6)
        if way == 1:
            words = [words[0], words[-1]]
        elif way == 2:
            words = words[-1:]
        elif way == 3:      # a letter lost, as a clerk would
            at = rng.randrange(1, len(words[-1]))
            words[-1] = words[-1][:at] + words[-1][at + 1:]
        elif way == 4:
            words = [words[0], names[rng.choice(self.made['people'])].split()[-1]]
        elif way == 5:
            words = [words[0][0] + '.', words[-1]]
        return ' '.join(words)

    def _found(self, query: str, kind: str) -> set[str]:
        result, _o, _e = _quietly(find.run_find_json, self.root, self.config, query=query, kinds=[kind], limit=10 ** 6)
        return {h['id'] for h in result['results']}

    def _sounding(self, name: str) -> dict[str, str]:
        result, _o, _e = _quietly(find.run_find_sounds_like, self.root, self.config, name, limit=10 ** 6)
        return {h['id']: h['detail'] for h in result.data.get('hits', ())}

    def test_people_places_claims_events_and_questions(self) -> None:
        rng = self.rng
        records = []
        for _ in range(240):
            kind = rng.choice(['birth', 'death', 'marriage', 'residence', 'census', 'military', ''])
            town = rng.choice(self.towns)
            records.append({'who': [self._name() for _ in range(rng.choice([1, 1, 2]))], 'kind': kind,
                            'year': str(rng.randint(1790, 2010)) if rng.random() < 0.8 else '',
                            'place': rng.choice([town, town.split(',')[0], town.split(',')[0][:5], 'Nowhere, Kansas'])})
        for pid, year in self.parties:      # a random year seldom meets an event
            records.append({'who': [self.made['names'][pid]], 'kind': 'event', 'year': str(year), 'place': self.towns[0]})
        with mock.patch.dict(brief.SHOWN, EVERYTHING):
            answers = _ask(self.root, *records)
        everyone = _lib.parse_questions(self.root)
        conn = sqlite3.connect(self.root / '.cache' / 'index.sqlite')
        conn.row_factory = sqlite3.Row
        self.addCleanup(conn.close)
        events = [(e, {p['person_id'] for p in find._event_people(conn, e['id'])})
                  for e in conn.execute('SELECT * FROM events').fetchall()]
        seen = {'carry': 0, 'alike': 0, 'places': 0, 'said': 0, 'events': 0, 'open': 0}
        for record, a in zip(records, answers, strict=True):
            with self.subTest(record=record):
                for name, w in zip(record['who'], a['who'], strict=True):
                    named = self._found(name, 'person')
                    sounding = self._sounding(brief._short_name(name))
                    carry, alike, wives = (set(_ids(w[k])) for k in ('carry', 'alike', 'by_marriage'))
                    self.assertLessEqual(named, carry)
                    self.assertLessEqual(carry | alike, named | set(sounding))
                    self.assertEqual(len(carry) + len(alike) + w['more_alike'] + len(wives & set(sounding)),
                                     len(named | set(sounding)))
                    for e in w['carry'] + w['alike']:
                        self.assertEqual(e['years'], sounding.get(e['id'], e['years']))
                    seen['carry'] += len(carry)
                    seen['alike'] += len(alike)
                parts = [p.strip() for p in record['place'].split(',')]
                expected = next(filter(None, (self._found(p, 'place') for p in parts)), set())
                shown = set(_ids(a['where']['candidates']))
                self.assertLessEqual(shown, expected)
                self.assertEqual(len(shown) + a['where']['more'], len(expected))
                seen['places'] += len(shown)
                self._check_claims(record, a, seen)
                self._check_events(record, a, events, seen)
                followed = {p for w in a['who'] for p in w['followed']}
                if followed:
                    self.assertEqual({q['question'] for q in a['open']}, {
                        q['heading'] for q in everyone.values() if set(q['refs']) & followed and q['status'] == 'open'})
                    seen['open'] += len(a['open'])
        self.assertTrue(all(n > 20 for n in seen.values()), seen)      # the names did reach every part

    @functools.cache
    def _compared(self, pid: str, fact: str) -> frozenset[tuple]:
        result, _o, _e = _quietly(compare.run_compare, self.root, self.config, person=pid, fact=fact)
        return frozenset((r['claim_id'], r['status'], r['source_id']) for r in result.data.get('rows', ()))

    def _check_claims(self, record: dict, a: dict, seen: dict) -> None:
        facts = {'residence': ('residence', 'census'), 'census': ('residence', 'census')}.get(
            record['kind'], (record['kind'],))
        if record['kind'] in ('', 'event'):     # what is said of that time, which no single command lists
            return
        def compared(pids: set[str]) -> set[tuple]:
            return set().union(*(self._compared(pid, fact) for pid, fact in itertools.product(pids, facts)))
        own = [w for w in a['who'] if w['part'] == 'own']
        said = {(c['id'], c['status'], c['source_id']) for c in a['said']}
        # Those who fit, and those with a birth or a death under another date: all of it.
        expected = compared({p for w in own for p in w['followed']} | {
            e['id'] for w in own for group in ('carry', 'by_marriage', 'alike') for e in w[group] if e['another_date']})
        self.assertLessEqual(expected, said)
        # Of those who only sound alike, what can be the same event.
        self.assertLessEqual(said - expected, compared({p for w in own for p in w['also']}))
        self.assertLessEqual({c[0] for c in said - expected}, {c['id'] for c in a['said'] if c['same_event']})
        seen['said'] += len(expected)

    def _check_events(self, record: dict, a: dict, events: list, seen: dict) -> None:
        own = [set(w['followed']) for w in a['who'] if w['part'] == 'own']
        known = [people for people in own if people]
        if not record['year'] or not known or (record['kind'] == 'marriage' and len(known) < len(own)):
            self.assertEqual(a['events'], [])
            return
        expected = {e['id'] for e, people in events if all(people & them for them in known)
                    and abs(int(e['date_edtf']) - int(record['year'])) == 0}
        self.assertLessEqual(expected, set(_ids(a['events'])))
        # A few days either side of a new year are one event to `_lib.dates_are_two_events`.
        self.assertTrue(all(abs(int(e['date_edtf']) - int(record['year'])) <= 1 for e in a['events']))
        seen['events'] += len(expected)


# ── What it costs ─────────────────────────────────────────────────────────────

STEP = 20       # count SQLite's steps in twenties


class CostTests(unittest.TestCase):
    """Counts, never time. The larger archive's extra families have nothing to
    do with the names asked about."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.roots = {}
        for size, families in (('small', 10), ('large', 80)):
            root = made_up_archive.make_archive(Path(cls._tmp.name) / size, families, families * 4)
            _index(root)
            cls.roots[size] = root
        given = ('Thomas', 'Margaret', 'Calvin', 'Louisa', 'Tomas', 'Harriet', 'Caleb')
        surnames = ('Hartley', 'Cole', 'Hartly', 'Bradford', 'Penrose', 'Webb', 'Lindqvist', 'Winterbourne')
        kinds = ('marriage', 'birth', 'death', 'residence')
        cls.fifty = [{'who': [f'{g} {s}', 'Margaret Cole'], 'place': ('Fairview', 'Easton', 'Granton')[n % 3],
                      'year': str(1850 + n), 'kind': kinds[n % 4]}
                     for n, (g, s) in enumerate(itertools.islice(itertools.product(given, surnames), 50))]

    def cost(self, size: str, records: list[dict]) -> tuple[int, int]:
        """(files opened, SQLite's steps) for one run. `records` empty: the lists alone."""
        steps = [0]
        real = _lib.open_index_db

        def counted(*args, **kwargs):
            conn = real(*args, **kwargs)

            def step() -> int:
                steps[0] += STEP
                return 0
            conn.set_progress_handler(step, STEP)
            return conn
        with mock.patch.object(brief, 'open_index_db', counted), made_up_archive.files_opened(self.roots[size]) as opened:
            _ask(self.roots[size], *records)
        return sum(opened.values()), steps[0]

    def test_fifty_records_cost_the_same_in_a_large_archive(self) -> None:
        counts = {(size, n): self.cost(size, self.fifty[:n]) for size in self.roots for n in (0, 1, 50)}
        print('files opened and SQLite steps:', counts)
        for n in (1, 50):
            self.assertEqual(counts['small', n][0], counts['large', n][0], counts)
            small, large = (counts[size, n][1] - counts[size, 0][1] for size in ('small', 'large'))
            # Beyond the lists: the same work, but for looking a row up in a longer table.
            self.assertLess(large, small * 1.1 + 500, counts)
        # The lists are read once, not once for each record.
        self.assertLess(counts['large', 50][1], counts['large', 0][1] * 3, counts)

    def test_addresses_open_no_more_than_the_limit(self) -> None:
        asked = [{**r, 'page': f'https://example.org/{n}'} for n, r in enumerate(self.fifty)]
        with mock.patch.object(brief, '_PAGES_READ', 30), mock.patch.object(brief, '_NEAR_READ', 2):
            small, large = self.cost('small', asked)[0], self.cost('large', asked)[0]
        self.assertEqual(small, large)


if __name__ == '__main__':
    unittest.main()
