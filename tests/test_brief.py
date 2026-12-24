"""
test_brief.py - fha brief: one look-up before a fact is drafted (TOOLING §7e).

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
  * it writes nothing.

Run: py -3.14 -m pytest tests/test_brief.py -q
"""

from __future__ import annotations

import contextlib
import datetime
import io
import itertools
import json
import os
import random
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
        self.assertIn('Augusta Winterbourne: nobody of that name, a new person',
                      self.printed('--who', 'Augusta Winterbourne', '--year', '1890', '--kind', 'birth'))

    def test_places(self) -> None:
        self.assertEqual(self.ask(who=['Thomas Hartley'], place='Granton, Kansas')['where']['candidates'], [])
        other = self.ask(who=['Thomas Hartley'], place='Easton, Pennsylvania')['where']['candidates']
        self.assertEqual([p['agrees'] for p in other], [False])
        street = self.ask(who=['Thomas Hartley'], place='9 Oak Lane, Fairview, Kansas')['where']
        self.assertEqual((street['looked_up'], _ids(street['candidates'])[:1]), ('Fairview', [FAIRVIEW]))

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
                self.assertEqual(self.ask(who=['Ada Hartley'], page=page)['here']['page'],
                                 {'asked': page, 'found': [], 'not_looked': 0})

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

    def _check_claims(self, record: dict, a: dict, seen: dict) -> None:
        facts = {'residence': ('residence', 'census'), 'census': ('residence', 'census')}.get(
            record['kind'], (record['kind'],))
        if record['kind'] in ('', 'event'):     # what is said of that time, which no single command lists
            return
        expected = set()
        for pid in {p for w in a['who'] if w['part'] == 'own' for p in w['followed']}:
            for fact in facts:
                result, _o, _e = _quietly(compare.run_compare, self.root, self.config, person=pid, fact=fact)
                expected |= {(r['claim_id'], r['status'], r['source_id']) for r in result.data.get('rows', ())}
        self.assertEqual({(c['id'], c['status'], c['source_id']) for c in a['said']}, expected)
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
