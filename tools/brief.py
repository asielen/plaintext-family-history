#!/usr/bin/env python3
"""
brief.py - fha brief: what the archive knows about the names on a new record.

  fha brief --who NAME [NAME ...] [--place P] [--year Y | --date D] [--kind K]
            [--page ADDRESS_OR_NUMBER] [--json]
  fha brief --from-file waiting.yaml [--json]

Before a fact is drafted from a new record, somebody has to look up who its
names belong to, who sounds alike, which town it is, what is already said
about the same event and whether the page is here already. That is about
fourteen commands for one record. This one answers them together, for one
record or for a pile of up to 100 (TOOLING §7e).

It reads and shows; it never chooses, and it writes nothing, not even a cache.
The rules are the ones of the single commands: `find.py` decides who carries a
name, who sounds like it and which place it is; `compare.py` decides which
claims are about a person's fact; `_lib`'s date rules (lint W163 to W168) say
who cannot be meant; `_lib.fact_rules_out` says which facts disagree.

The lists of names, places, events and working answers are read once in a run,
however many records are asked about. After that every question goes through a
lookup of the index, so 50 records cost little more than one.

CODE MAP
--------
  read_records / _record   - what was typed or written in the file -> records, or a plain refusal
  _Lists                   - the lists read once, and the names each word sounds like
  _Brief                   - answers about one record at a time
    .people, ._entry       - who carries a name, who sounds alike, a wife by her married name
    ._misfit               - why a person cannot be the one meant (dead before, not born yet)
    .places                - the registered places a place's wording may mean
    .said, .clashes        - what is claimed already, and what cannot be true beside it
    .here                  - the same page, the same event, other records of that time
    .events, .questions    - events to add to, open questions
  _Pages                   - the web addresses the records hold
  run_brief                - the engine: a Result with every answer as fields
  _print_brief             - the only layer that prints
"""

from __future__ import annotations

import argparse
import datetime
import difflib
import json
import re
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import yaml

import compare
import find
from _lib import (
    CLAIM_TYPES,
    EXIT_ERRORS,
    EXIT_FAILURE,
    PLACES_AGREE,
    PLACES_DISAGREE,
    SURNAME_PARTICLES,
    VITAL_TYPES,
    W165_BEFORE_BIRTH_TYPES,
    FhaConfigError,
    PlaceReader,
    Result,
    claim_dates_rule_out,
    claim_has_dates,
    configure_utf8_stdout,
    dates_are_two_events,
    edtf_bounds,
    fact_rules_out,
    family_problems,
    format_edtf_error,
    humanize_edtf,
    index_merge_survivors,
    is_name_suffix,
    is_template_file,
    is_valid_edtf,
    load_fha_yaml,
    name_sound_codes,
    name_sound_words,
    name_words,
    normalize_date,
    normalize_id,
    one_person_problems,
    open_index_db,
    parse_question_blocks,
    person_surname,
    place_within_chain,
    plausibility_input_from_claims,
    question_ref_ids,
    question_state,
    read_restriction_marker,
    read_text_or_report,
    resolve_path,
    resolve_root_arg,
    spouse_parties,
    strip_generational_suffix,
    strip_trailing_note,
)

configure_utf8_stdout()

_TABLES = find._SEARCH_REQUIRED_TABLES + (
    'person_variants', 'claim_persons', 'relationships', 'source_people', 'person_files',
    'hypothesis_persons', 'events', 'event_people', 'event_claims', 'record_privacy')
_KEYS = ('who', 'place', 'year', 'date', 'kind', 'page')
MAX_RECORDS = 100
# How many of each the brief shows; the rest are counted, with the command that lists them.
SHOWN = {'people': 4, 'alike': 3, 'places': 3, 'said': 4, 'here': 3, 'open': 3, 'clashes': 4}
# How many people of one name what is said, and what clashes, is worked out for.
_FOLLOWED = 3
# Records the add-on's memory of addresses does not hold yet are read, this many in a run.
_PAGES_READ, _NEAR_READ = 200, 10

# A claim type here -> the types that say the same kind of thing. A census is
# often filed as the household's residence, and the other way round. The vital
# pairs are `fha compare`'s own.
_SAME_KIND = {'census': ('census', 'residence'), 'residence': ('residence', 'census')}
_ONCE = ('birth', 'baptism', 'death', 'burial')      # these happen once in a life
_COUPLE = ('marriage', 'divorce')
_NEW, _GUESS, _PARTNER = 'new-record', 'estimate', 'p-zzzzzzzzzz'   # stand-ins in the date rules
_VERB = {'birth': 'born', 'baptism': 'baptised', 'death': 'died', 'burial': 'buried'}

# `_lib`'s names for what two dates rule out -> the words shown.
_WHY = {
    'death-before-birth': 'not born yet', 'burial-before-birth': 'not born yet',
    'baptism-before-birth': 'not born yet', 'life-before-birth': 'not born yet',
    'married-before-born': 'not born yet', 'parent-born-after-child': 'not born yet',
    'life-after-death': 'dead before', 'married-after-death': 'dead before',
    'born-after-mother-died': 'dead before', 'born-after-father-died': 'dead before',
    'burial-before-death': 'died later', 'long-life': 'over 120 years old by then',
    'married-young': 'under 14', 'parent-too-young': 'too young for a parent',
    'mother-too-old': 'too old for a parent', 'father-too-old': 'too old for a parent',
}


# ── What was asked ────────────────────────────────────────────────────────────

class BriefInputError(ValueError):
    """What was asked cannot be read; the text says what to write instead."""


def _record(raw: object, number: int | None = None) -> dict:
    """One record as asked: `{who, place, date, kind, page}`, checked. A key
    or a kind that does not exist is named, never skipped: a misspelled `plase:`
    would otherwise give a brief that looks complete."""
    at = f'Record {number}: ' if number else ''
    if not isinstance(raw, dict):
        raise BriefInputError(f'{at}this is not a record. Write each one as `- who: [Thomas Hartley]`, '
                              'with place:, year:, kind: and page: under it as you know them.')
    for key in raw:
        if key not in _KEYS:
            close = difflib.get_close_matches(str(key).lower(), _KEYS, n=1)
            raise BriefInputError(f'{at}"{key}" is not a key I know' + (f'; did you mean "{close[0]}"?' if close else '.')
                                  + f' The keys are {", ".join(_KEYS)}.')
    names = raw.get('who')
    names = names if isinstance(names, list) else [names]
    if any(isinstance(n, (dict, list)) for n in names):
        raise BriefInputError(f'{at}who: is a list of plain names, for example `who: [Thomas Hartley, Margaret Cole]`.')
    def plain(value: object) -> str:
        text = '' if value is None else ' '.join(str(value).split())
        return '' if text in ('null', '~') else text
    who = [n for n in map(plain, names) if n]
    for name in who:
        before, comma, after = name.partition(',')
        if comma and not is_name_suffix(after.strip(), before.split()):
            raise BriefInputError(f'{at}"{name}" reads as two names, or as a surname written first. Give each name '
                                  'by itself, first name first: who: [Thomas Hartley, Margaret Cole], or '
                                  '--who "Thomas Hartley" "Margaret Cole".')
    text = {k: plain(raw.get(k)) for k in _KEYS[1:]}
    if not (who or text['place'] or text['page']):
        raise BriefInputError(f'{at}give at least one name, for example --who "Thomas Hartley" (in a file, '
                              '`who: [Thomas Hartley]`).')
    if text['page'] and '/' not in text['page'] and len(text['page']) < 5:
        raise BriefInputError(f'{at}"{text["page"]}" is too short to tell one page by. Give its web address.')
    if text['year'] and text['date']:
        raise BriefInputError(f'{at}give a year or a date, not both.')
    written = text['date'] or text['year']
    date = normalize_date(written) if written else ''
    if date is None or (date and not is_valid_edtf(date)):
        raise BriefInputError(at + format_edtf_error(written))
    kind = text['kind'].lower()
    if kind and kind not in CLAIM_TYPES:
        raise BriefInputError(f'{at}"{kind}" is not a kind of fact. Use one of: {", ".join(sorted(CLAIM_TYPES))}. '
                              'An obituary is a death, a gravestone a burial.')
    return {'who': who, 'place': text['place'], 'date': date, 'kind': kind, 'page': text['page']}


def read_records(path: Path) -> list[dict]:
    """The records of a `--from-file` file, YAML or JSON: one list. Every
    value is taken as written: YAML would read a page number 0012345 as an
    octal number and lose the page."""
    try:
        text = path.read_text(encoding='utf-8-sig')
        raw = (json.loads(text, parse_int=str, parse_float=str) if path.suffix.lower() == '.json'
               else yaml.load(text, Loader=yaml.BaseLoader))
    except OSError as e:
        raise BriefInputError(f'{path} could not be read ({e.strerror or e}). Check the name and try again.') from e
    except (UnicodeDecodeError, yaml.YAMLError, ValueError) as e:
        where = getattr(e, 'problem_mark', None)
        raise BriefInputError(f'{path} is not readable YAML or JSON'
                              + (f' (near line {where.line + 1})' if where else '')
                              + '. Save it as UTF-8 text, one `- who: [...]` for each record.') from e
    if not isinstance(raw, list) or not raw:
        raise BriefInputError(f'{path} holds no list of records. Start each record with `- who: [Thomas Hartley]`.')
    if len(raw) > MAX_RECORDS:
        raise BriefInputError(f'{path} holds {len(raw)} records and one brief takes at most {MAX_RECORDS}. '
                              'Split the file.')
    return [_record(r, n) for n, r in enumerate(raw, 1)]


# ── The lists read once ───────────────────────────────────────────────────────

def _short_name(name: str) -> str:
    """The first given name and the surname, the words a sound search is asked
    with: a middle name shuts out every record that has none."""
    words, _suffix = strip_generational_suffix(name_words(strip_trailing_note(name)))
    if len(words) < 3:
        return ' '.join(words)
    start = next((i for i, w in enumerate(words) if i and w.lower() in SURNAME_PARTICLES), len(words) - 1)
    return ' '.join([words[0], *words[start:]])


def _written_in(terms: list[dict], name: str) -> bool:
    """Is every word of the query a word of this name, as spelled?"""
    words = {find._fold_word(w) for w in name_sound_words(name)}
    return all(find._fold_word(t['word']) in words for t in terms)


class _Lists:
    """Every name of a person, place, event and working answer, read once."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self.survivors = index_merge_survivors(conn)
        self.persons = {r['id']: r for r in conn.execute(
            'SELECT id, name, surname, sex, living, birth, death, path FROM persons')}
        self.everyone = find._sounds_like_candidates(conn)
        self.places = {r['id']: r for r in conn.execute('SELECT id, name, hierarchy, restricted FROM places')}
        # (folded name, name, id): what `fha find --json` looks through.
        self.names: dict[str, list[tuple[str, str, str]]] = {'p': [], 'l': []}
        rows = [(r['alias'], r['canonical_id']) for r in conn.execute('SELECT alias, canonical_id FROM aliases')]
        rows += [(text, pid) for pid, r in self.persons.items() for text in (r['name'], r['surname'])]
        rows += [(r['name'], lid) for lid, r in self.places.items()]
        rows += [(r['alt_name'], r['place_id']) for r in conn.execute('SELECT place_id, alt_name FROM place_names')]
        known = {'p': self.persons, 'l': self.places}
        for text, rid in dict.fromkeys(rows):
            kind = str(rid or '')[:1]
            if text and rid in known.get(kind, ()):
                self.names[kind].append((find.fold_typed(text), text, rid))
        self.by_code: dict[str, set[str]] = {}
        self.by_surname: dict[str, list[str]] = {}
        codes: dict[str, set[str]] = {}
        for pid, person in self.everyone.items():
            row = self.persons[pid]
            surname = person_surname(row['name'], row['surname'])
            if surname:
                self.by_surname.setdefault(find._fold_word(surname), []).append(pid)
            for name in dict.fromkeys(person['names']):
                words = name_sound_words(name)
                for word in [*words, *(''.join(words[a:b]) for a, b in find._prefix_spans(words))]:
                    if word not in codes:
                        codes[word] = name_sound_codes(word)
                    for code in codes[word]:
                        self.by_code.setdefault(code, set()).add(pid)
        self.word_codes = codes
        self.events = {r['id']: dict(r) for r in conn.execute(
            'SELECT id, title, kind, date_edtf, date_min, date_max, restricted FROM events')}
        self.event_people: dict[str, set[str]] = {}
        self.event_of_claim: dict[str, set[str]] = {}
        for r in conn.execute('SELECT event_id, person_id FROM event_people'):
            self.event_people.setdefault(self.survivors.get(r['person_id'], r['person_id']), set()).add(r['event_id'])
        for r in conn.execute('SELECT event_id, claim_id FROM event_claims'):
            self.event_of_claim.setdefault(r['claim_id'], set()).add(r['event_id'])
        self.answers: dict[str, list[dict]] = {}
        for r in conn.execute('SELECT hp.person_id, h.id, h.question, h.status, h.path FROM hypothesis_persons hp '
                              'JOIN hypotheses h ON h.id = hp.hypothesis_id'):
            if question_state(r['status']) == 'open':
                self.answers.setdefault(r['person_id'], []).append(
                    {'question': r['question'], 'id': r['id'], 'file': _posix(r['path'])})

    def holding(self, kind: str, typed: str) -> dict[str, tuple]:
        """{id: rank} for every person ('p') or place ('l') one of whose names
        holds what was typed: `fha find --json`'s test and rank
        (`find._Typed`), asked of the list instead of the index."""
        query = find._Typed(typed)
        best: dict[str, tuple] = {}
        for folded, text, rid in self.names[kind]:
            if query.plain and query.plain in folded:
                rank = query.rank(text)
                if rank is not None and (rid not in best or rank < best[rid]):
                    best[rid] = rank
        return best

    def sounding(self, readings: list[list[dict]]) -> set[str]:
        """Whoever has, for every word of one reading, some name with a code of
        it: a wide net, which `find._best_sound_match` then judges."""
        found: set[str] = set()
        for terms in readings:
            each = [set().union(*(self.by_code.get(c, ()) for c in t['codes'])) for t in terms]
            found |= set.intersection(*each) if each else set()
        return found


def _posix(path: object) -> str:
    return str(path or '').replace('\\', '/')


def _bounds(row: dict) -> tuple:
    return row['date_min'], row['date_max']


# ── The web addresses the records hold ────────────────────────────────────────

class _Pages:
    """Which record holds a web address or a page's own number.

    The index does not keep addresses. The capture add-on's lookup remembers
    them (`.cache/capture_links.json`), and that memory is read here and never
    written. Records it does not know, or that changed since, are read:
    the newest `_PAGES_READ` once in a run, and the few about the people asked
    for. Records left unread are counted, so a "no" is never said for more
    than was looked at."""

    def __init__(self, root: Path, config: dict) -> None:
        import capture        # only a record with an address needs it
        self.capture, self.root = capture, root
        self.memory = capture._RecordFacts(root, 'capture_links.json')
        self.held: list[tuple[str, str, dict, str]] = []     # (address, the same to compare by, facts, file)
        self.unread: dict[str, float] = {}
        for sub in ('sources', 'inbox'):
            folder = resolve_path(sub, config, root)
            for md in folder.rglob('*.md') if folder.is_dir() else ():
                if not is_template_file(md):
                    self._remember(md)
        self._read(sorted(self.unread, key=lambda f: (-self.unread[f], f))[:_PAGES_READ])

    def _rel(self, md: Path) -> str:
        return _posix(md.relative_to(self.root) if md.is_relative_to(self.root) else md)

    def _remember(self, md: Path) -> None:
        """Take what the memory says of an unchanged file, else note it as unread."""
        missing = object()
        facts = self.memory.facts(md, lambda _md: (missing, False), self.capture._is_link_facts)
        if facts is not missing:
            self._hold(md, facts)
            return
        try:
            self.unread[self._rel(md)] = md.stat().st_mtime
        except OSError:
            self.unread[self._rel(md)] = 0.0

    def _hold(self, md: Path, facts: dict | None) -> None:
        for href in (facts or {}).get('hrefs') or ():
            if href:
                self.held.append((str(href), self.capture._normalize_source_url(str(href)), facts, self._rel(md)))

    def _read(self, files: list[str]) -> None:
        for rel in files:
            if self.unread.pop(rel, None) is not None:
                facts, _clean = self.capture._source_link_facts(self.root / rel)
                self._hold(self.root / rel, facts)

    def look(self, page: str, near: list[str]) -> dict:
        """`{'asked', 'found': [{source, file, address}], 'not_looked': n}`."""
        self._read(near[:_NEAR_READ])
        is_address = '//' in page or '.' in page.split('/')[0] and '/' in page
        address = self.capture._normalize_source_url(page if '//' in page else f'//{page}') if is_address else ''
        number = re.compile(rf'(?<![^\W_]){re.escape(page)}(?![^\W_])', re.I)
        found = {}
        for href, plain, facts, rel in self.held:
            if plain == address if address else number.search(href):
                found[rel] = {'source': normalize_id(str(facts.get('source') or '')), 'file': rel, 'address': href}
        return {'asked': page, 'found': list(found.values()), 'not_looked': len(self.unread)}


# ── One record ────────────────────────────────────────────────────────────────

class _Brief:
    """The answers for each record of a run. What was read about a person is
    kept, so one who is on ten records of a pile is read once."""

    def __init__(self, conn: sqlite3.Connection, root: Path, config: dict) -> None:
        self.conn, self.root, self.config = conn, root, config
        self.lists = _Lists(conn)
        self.places_reader = PlaceReader(conn)
        self.pages: _Pages | None = None
        self.shared_questions: list[dict] | None = None
        self._claims: dict[str, list[dict]] = {}
        self._public: dict[str, tuple | None] = {}
        self._card: dict[str, dict] = {}

    # What the index holds about one person.

    def claims_of(self, pid: str) -> list[dict]:
        """Every claim naming this person that nobody rejected, with its people."""
        if pid not in self._claims:
            rows = self.conn.execute(
                'SELECT c.* FROM claims c WHERE c.id IN (SELECT claim_id FROM claim_persons WHERE person_id = ?) '
                f'AND c.status IN ({",".join("?" * len(compare._DEFAULT_STATUSES))})',
                (pid, *compare._DEFAULT_STATUSES)).fetchall()
            self._claims[pid] = [{**dict(r), 'people': compare._claim_people(self.conn, r['id'])} for r in rows]
        return self._claims[pid]

    def public(self, pid: str) -> tuple[str, list[str]] | None:
        """The names that may be shown, from the person's own record (`find`'s
        rule: a private name is never printed)."""
        if pid not in self._public:
            person = self.lists.everyone.get(pid)
            self._public[pid] = find._record_public_names(self.root, person) if person else None
        return self._public[pid]

    def name(self, pid: str) -> str:
        known = self.public(pid)
        return known[0] if known else '(record cannot be read)'

    def card(self, pid: str) -> dict:
        """What tells this person from a namesake, whatever the record asked about."""
        if pid in self._card:
            return self._card[pid]
        row = self.lists.persons[pid]
        family: dict[str, list[dict]] = {'parent': [], 'spouse': [], 'child': []}
        for r in self.conn.execute("SELECT DISTINCT rel, other_id FROM relationships WHERE person_id = ? "
                                   "AND rel IN ('parent', 'spouse', 'child') ORDER BY rel, other_id", (pid,)):
            other = self.lists.persons.get(r['other_id'])
            if other is not None:
                family[r['rel']].append({'id': r['other_id'], 'name': other['name'], 'living': other['living']})
        marker = self.conn.execute('SELECT marker FROM record_privacy WHERE path = ?', (row['path'],)).fetchone()
        marked = json.loads(marker['marker']) if marker else read_restriction_marker(self.root / row['path'])[0]
        known = self.lists.places      # a claim with no wording of its own gives the place's id: show its name
        places = [(known[label]['name'] or label) if label in known else label
                  for label in (str(p['label']) for p in find._person_places(self.conn, pid, None))]
        self._card[pid] = {
            'id': pid, 'name': self.name(pid), 'sex': row['sex'] or '',
            'years': find._sounds_like_years(self.conn, [pid]).get(pid, ''),
            'family': {'parents': family['parent'], 'spouses': family['spouse'], 'children': family['child']},
            'places': places, 'records': find._person_source_count(self.conn, pid),
            'living': row['living'], 'restricted': marked not in (None, False, ''),
        }
        return self._card[pid]

    # Who.

    def _part(self, record: dict, n: int) -> str:
        """What the nth name is on the record: 'own' (whose fact it is), 'parent'
        (named on a birth or a baptism), or 'named' (a witness, a widow). The
        names are given with the person or couple the record is about first."""
        kind = record['kind']
        if (kind in _ONCE and n) or (kind in _COUPLE and n > 1):
            return 'parent' if kind in ('birth', 'baptism') else 'named'
        return 'own'

    def _misfit(self, pid: str, record: dict, part: str) -> tuple[str, list[str]]:
        """Why this person cannot be the one meant, with the claims that say
        so, or ('', []). The record is read as one more claim about them, by the
        rules `fha lint` checks dates with, and by `fha compare`'s for what
        happens once in a life. Facts not reviewed yet count too: an
        assistant has usually just drafted them."""
        date, kind = record['date'], record['kind']
        if not date:
            return '', []
        row = self.lists.persons[pid]
        kind = kind if kind in VITAL_TYPES | W165_BEFORE_BIRTH_TYPES | {'divorce'} else 'residence'
        others, roles = [pid], {}
        if part == 'named':
            kind = 'military'     # the one kind whose record may follow a death, not come before a birth
        elif part == 'parent':
            kind, others, roles = 'birth', [_PARTNER, pid], {'child': [_PARTNER], 'parent': [pid]}
        elif kind in _COUPLE:
            others, roles = [pid, _PARTNER], {'spouse': [pid, _PARTNER]}
        new = {'id': _NEW, 'type': kind, 'status': 'accepted', 'date': date, 'persons': others, 'roles': roles}
        claims = []
        for c in self.claims_of(pid):
            if c['type'] in _ONCE and c['date_edtf'] and c['status'] != 'disputed' and not c['negated']:
                roles = {}
                for person, role in c['people']:
                    if role:
                        roles.setdefault(role, []).append(person)
                claims.append({'id': c['id'], 'type': c['type'], 'status': 'accepted', 'date': c['date_edtf'],
                               'persons': list(dict.fromkeys(p for p, _r in c['people'])), 'roles': roles})
        facts = plausibility_input_from_claims(claims, {}, None).facts.get(pid, {})
        for fact, guess in (('birth', row['birth']), ('death', row['death'])):
            if guess and fact not in facts and is_valid_edtf(str(guess)):   # the estimate on the record itself
                claims.append({'id': _GUESS, 'type': fact, 'status': 'accepted',
                               'date': str(guess), 'persons': [pid], 'roles': {}})
        if part == 'own' and kind in facts:
            known = facts[kind]
            if dates_are_two_events(known.lo or '0001-01-01', known.hi or '9999-12-31', *edtf_bounds(date)):
                return self._told('', known.claims)
        data = plausibility_input_from_claims([*claims, new], {pid: {'sex': row['sex']}}, None)
        for problem in one_person_problems(data) + family_problems(data):
            sides = [c for side in problem.claims for c in side]
            if problem.kind in _WHY and (any(c.claim_id == _NEW for c in sides)):
                return self._told(_WHY[problem.kind], [c for c in sides if c.claim_id != _NEW])
        return '', []

    def _told(self, why: str, claims: list) -> tuple[str, list[str]]:
        """"dead before, died 1811" and the ids of the claims that say it."""
        dates = ' or '.join(dict.fromkeys(f'{_VERB.get(c.ctype, c.ctype)} {humanize_edtf(c.date)}' for c in claims))
        return ', '.join(filter(None, (why, dates))), [c.claim_id for c in claims if c.claim_id != _GUESS]

    def _entry(self, pid: str, record: dict, part: str, place: dict | None, match: str, written: str = '') -> dict:
        why, because = self._misfit(pid, record, part)
        there = [c for c in self.claims_of(pid) if place and (c['place_id'] or c['place_text'])
                 and self.places_reader.compare(c, place) == PLACES_AGREE]
        years = sorted({y for c in there for y in re.findall(r'\d{4}', c['date_edtf'] or '')})
        return {'id': pid, 'match': match, 'written': written, 'fits': not why, 'why_not': why, 'because': because,
                'in_place': bool(there), 'years_there': years[:1] + years[1:][-1:]}

    def people(self, name: str, record: dict, part: str, place: dict | None) -> dict:
        """Who one name may be. `carry` has the name, whole, as part of a longer
        one, or its first name and surname; `by_marriage` is the wife of a man
        of that surname, whose married name nobody wrote down; `alike` only
        sounds like it. Whoever fits the year, then the place, comes first."""
        lists = self.lists
        found: dict[str, tuple[int, str, str]] = {}
        for pid, rank in lists.holding('p', name).items():
            pid = lists.survivors.get(pid, pid)
            tier = rank[0] * 2      # leaves room for "first name and surname" before "part of a longer name"
            if pid in lists.everyone and (pid not in found or tier < found[pid][0]):
                found[pid] = (tier, ('whole name', 'start of a longer name', 'part of a longer name')[rank[0]], '')
        short = _short_name(name)
        terms, refusal = find._sounds_like_terms(short)
        alike = {}
        readings = [] if refusal else find._sounds_like_readings(short, terms)
        for pid in lists.sounding(readings):
            if find._best_sound_match(lists.everyone[pid]['names'], readings, lists.word_codes) is None:
                continue
            public = self.public(pid)
            best = public and find._best_sound_match(public[1], readings, lists.word_codes)
            if not best:
                continue
            written = '' if best[2] == public[0] else best[2]
            if pid in found:
                found[pid] = (*found[pid][:2], written)
            elif _written_in(terms, best[2]) and len(terms) == len(name_sound_words(short)):
                found[pid] = (3, 'first name and surname', written)
            else:
                # "T. Hartley" is asked by surname alone: whoever has the initial comes first.
                other_initial = public[0][:1].lower() != short[:1].lower() if len(name_sound_words(short)[0]) == 1 else False
                alike[pid] = ((other_initial, -best[1]), 'sounds alike', written)
        married = {pid: (0, f'wife of {self.name(man)}', '') for pid, man in self._wives(short).items()
                   if pid not in found}

        def ranked(group: dict) -> list[dict]:
            entries = [(self._entry(pid, record, part, place, match, written), rank)
                       for pid, (rank, match, written) in group.items()]
            entries.sort(key=lambda e: (not e[0]['fits'], not e[0]['in_place'], e[1],
                                        lists.persons[e[0]['id']]['name'].lower(), e[0]['id']))
            return [e for e, _rank in entries]

        count = len(found) + len(alike)
        sounding = ranked({p: v for p, v in alike.items() if p not in married})
        out = {'asked': name, 'part': part, 'carry': ranked(found), 'by_marriage': ranked(married),
               'alike': [e for e in sounding if e['fits']], 'alike_misfits': sum(not e['fits'] for e in sounding),
               'cannot_compare': refusal or '',
               'show_all': f'fha find --sounds-like "{short}"' + (f' --limit {count}' if count > 50 else '')}
        fitting = [[e for e in out[group] if e['fits']] for group in ('carry', 'by_marriage', 'alike')]
        out['followed'] = [e['id'] for e in next(filter(None, fitting), [])[:_FOLLOWED]]
        return out

    def _by_private_name(self, asked: str, entry: dict) -> bool:
        """Does no name that may be shown hold what was asked? `fha find --json`
        finds a person by a private name too, and shows the public one."""
        public = self.public(entry['id'])
        return bool(public) and entry['match'] != 'first name and surname' and (
            find._Typed(asked).rank(public[0], *public[1]) is None)

    def _wives(self, short: str) -> dict[str, str]:
        """{wife: husband} for "Margaret Hartley" when no record writes her so:
        a spouse of someone named Hartley whose own first name is Margaret."""
        words = [find._fold_word(w) for w in name_sound_words(short)]
        if len(words) < 2 or len(words[0]) < 2:
            return {}
        men = self.lists.by_surname.get(words[-1], ())
        rows = self.conn.execute("SELECT person_id, other_id FROM relationships WHERE rel = 'spouse' AND person_id IN "
                                 '(SELECT value FROM json_each(?)) ORDER BY person_id', (json.dumps(men),)).fetchall()
        out = {}
        for r in rows:
            wife = self.lists.persons.get(r['other_id'])
            if (wife and wife['id'] in self.lists.everyone and wife['sex'] != 'M' and wife['id'] not in men
                    and words[0] in [find._fold_word(w) for w in name_sound_words(wife['name'])][:1]):
                out.setdefault(wife['id'], r['person_id'])
        return out

    # Where.

    def places(self, typed: str) -> dict:
        """The registered places the wording may mean. The town is looked up by
        its name alone, as `fha find --json --kind place` wants it, starting with
        the smallest part; the rest of the wording then says which of two
        towns of one name it is (`_lib.PlaceReader`)."""
        out = {'asked': typed, 'looked_up': '', 'candidates': [], 'more': 0, 'show_all': ''}
        for part in filter(None, (p.strip() for p in typed.split(','))):
            ranks = self.lists.holding('l', part)
            if not ranks:
                continue
            best = min(r[0] for r in ranks.values())
            rows = []
            for lid, rank in ranks.items():
                place = self.lists.places[lid]
                verdict = self.places_reader.compare({'place_id': lid, 'place_text': ''},
                                                     {'place_id': '', 'place_text': typed})
                inside = place_within_chain(self.conn, lid)
                rows.append((verdict == PLACES_DISAGREE, rank, place['name'] or '', {
                    'id': lid, 'name': place['name'], 'hierarchy': place['hierarchy'] or '', 'whole_name': rank[0] == 0,
                    'agrees': verdict != PLACES_DISAGREE,
                    'restricted': any(self._place_marked(p) for p in inside)}))
            rows.sort(key=lambda r: (*r[:3], r[3]['id']))
            shown = [r[3] for r in rows if best or r[1][0] == 0]
            out.update(looked_up=part, candidates=shown, more=len(rows) - len(shown),
                       show_all=f'fha find --json "{part}" --kind place --limit {max(20, len(rows))}')
            break
        return out

    def _place_marked(self, lid: str) -> bool:
        row = self.lists.places.get(lid)
        return row is not None and str(row['restricted'] or 'false').lower() not in ('false', 'no', 'none')

    # Said already, here already, clashes.

    def _together(self, claim: dict, own: list[dict]) -> bool:
        """Is the claim about the people of the record? For a marriage both of
        the couple must be on it, as the couple; for a household, one is enough."""
        named = {p for p, _role in claim['people']}
        if claim['type'] in _COUPLE:
            named = set(spouse_parties(claim['people'])) or named
            return all(named & set(w['followed']) for w in own)
        return any(named & set(w['followed']) for w in own)

    def _known(self, record: dict, own: list[dict]) -> list[dict]:
        """The names somebody may be meant by. A couple counts only whole: a
        man's other wedding that year is not this one."""
        known = [w for w in own if w['followed']]
        return [] if record['kind'] in _COUPLE and len(known) < len(own) else known

    def said(self, record: dict, own: list[dict]) -> list[dict]:
        """The claims about the same kind of fact for the people the names may
        mean. `same_event` is set on one that can be this very event."""
        kind, date = record['kind'], record['date']
        new = edtf_bounds(date) if date else None
        types = _SAME_KIND.get(kind) or compare._FACT_TYPES.get(compare._fact_of_type(kind), (kind,))
        found: dict[str, dict] = {}
        for pid in dict.fromkeys(p for w in own for p in w['followed']):
            for c in self.claims_of(pid):
                near = bool(new) and claim_has_dates(*_bounds(c)) and not dates_are_two_events(*_bounds(c), *new)
                if kind and kind not in ('event', 'note'):
                    if c['type'] not in types or not compare.claim_about_fact(
                            pid, compare._fact_of_type(c['type']), c['type'], c['people']):
                        continue
                elif not near:
                    continue
                item = found.setdefault(c['id'], {**c, 'about': [], 'same_event': False})
                item['about'].append(pid)
                item['same_event'] = bool(kind) and not c['negated'] and self._together(c, own) and (
                    near or (not new and kind in _ONCE + _COUPLE)) and (kind not in _ONCE or c['type'] == kind)
        year = int(new[0][:4]) if new else 0
        return sorted(found.values(), key=lambda c: (not c['same_event'], abs(int((c['date_min'] or '0001')[:4]) - year),
                                                     c['date_min'] or '', c['id']))

    def clashes(self, record: dict, who: list[dict], said: list[dict], place: dict | None) -> list[dict]:
        """What cannot be true together with this record: nobody of the name
        could have been there, or a claim about the same fact says another date
        or place (`_lib.fact_rules_out`, the test of `fha compare`)."""
        out = []
        for w in who:
            near = w['carry'] or w['by_marriage']
            if near and not any(e['fits'] for e in near):
                out += [{'person': e['id'], 'claims': e['because'], 'text': f'{self.name(e["id"])}: {e["why_not"]}'}
                        for e in near[:_FOLLOWED]]
        if record['kind'] not in VITAL_TYPES | {'divorce'}:
            return out
        own = [w for w in who if w['part'] == 'own']
        lo, hi = edtf_bounds(record['date'] or None)
        for c in said:
            if c['type'] != record['kind'] or not self._together(c, own):
                continue
            couple = frozenset(spouse_parties(c['people']))
            new = {'type': record['kind'], 'couple': couple, 'date_min': lo, 'date_max': hi,
                   'place_id': (place or {}).get('place_id'), 'place_text': (place or {}).get('place_text')}
            facts = [new, *({**s, 'couple': frozenset(spouse_parties(s['people']))} for s in said
                            if s['type'] == c['type'])]
            old = next(f for f in facts[1:] if f['id'] == c['id'])
            if c['negated']:
                text = '' if claim_dates_rule_out(*_bounds(c), lo, hi) else 'says it did not happen'
            elif fact_rules_out(self.conn, facts, self.places_reader)(new, old):
                text = f'says {_when(c)}{_at(c)}'
            else:
                text = ''
            if text:
                out.append({'person': c['about'][0], 'claims': [c['id']], 'text': text})
        return out

    def here(self, record: dict, own: list[dict], said: list[dict]) -> dict:
        """The same page, the records of the same event, and other records that
        name these people at that time (filed, perhaps not drafted from yet)."""
        out: dict = {'page': None, 'same_event': [], 'same_time': []}
        rows: dict[str, dict] = {}

        def source(sid: str) -> dict | None:
            if sid not in rows:
                r = self.conn.execute('SELECT id, title, source_type, date_edtf, restricted, path FROM sources '
                                      'WHERE id = ?', (sid,)).fetchone()
                rows[sid] = {'source': r['id'], 'title': r['title'], 'type': r['source_type'], 'date': r['date_edtf'],
                             'restricted': bool(r['restricted']), 'file': _posix(r['path'])} if r else None
            return rows[sid]

        same = dict.fromkeys(c['source_id'] for c in said if c['same_event'])
        out['same_event'] = [s for s in map(source, same) if s]
        own = self._known(record, own)
        if record['date'] and own:
            lo, hi = edtf_bounds(record['date'])
            naming = [{r[0] for pid in w['followed'] for r in self.conn.execute(
                'SELECT sp.source_id FROM source_people sp JOIN sources s ON s.id = sp.source_id WHERE sp.person_id = ? '
                'AND s.date_min <= ? AND s.date_max >= ? UNION SELECT c.source_id FROM claim_persons cp '
                'JOIN claims c ON c.id = cp.claim_id JOIN sources s ON s.id = c.source_id WHERE cp.person_id = ? '
                'AND s.date_min <= ? AND s.date_max >= ?', (pid, f'{hi[:4]}-12-31', f'{lo[:4]}-01-01') * 2)}
                for w in own]
            out['same_time'] = [s for s in map(source, sorted(set.intersection(*naming) - same.keys())) if s]
        if record['page']:
            if self.pages is None:
                self.pages = _Pages(self.root, self.config)
            out['page'] = self.pages.look(record['page'],
                                          [s['file'] for s in out['same_event'] + out['same_time']])
            for hit in out['page']['found']:
                hit['title'] = (source(hit['source']) or {}).get('title', '')
        return out

    # Events and questions.

    def events(self, record: dict, own: list[dict], said: list[dict]) -> list[dict]:
        """The event records this belongs to: one that gathers a claim of the
        same event, or one of these people at that date."""
        ids = {e for c in said if c['same_event'] for e in self.lists.event_of_claim.get(c['id'], ())}
        own = self._known(record, own)
        if record['date'] and own:
            theirs = [set().union(*(self.lists.event_people.get(p, ()) for p in w['followed'])) for w in own]
            for eid in set.intersection(*theirs):
                event = self.lists.events.get(eid)
                if event and claim_has_dates(*_bounds(event)) and not dates_are_two_events(
                        *_bounds(event), *edtf_bounds(record['date'])):
                    ids.add(eid)
        return [{k: self.lists.events[e][k] for k in ('id', 'title', 'kind', 'date_edtf', 'restricted')}
                for e in sorted(ids) if e in self.lists.events]

    def questions(self, pids: list[str]) -> list[dict]:
        """Open questions about these people: `notes/questions.md` (read once), their
        own research files, and any other file's question that has a working answer."""
        if self.shared_questions is None:
            self.shared_questions = self._open_in(self.root / 'notes' / 'questions.md')
        found: dict[tuple, dict] = {}
        for pid in pids:
            row = self.conn.execute("SELECT path FROM person_files WHERE person_id = ? AND kind = 'research'",
                                    (pid,)).fetchone()
            theirs = self._open_in(self.root / row['path']) if row else []
            theirs += [q for q in self.shared_questions if pid in q['refs']]
            for q in theirs + self.lists.answers.get(pid, []):
                found.setdefault((q['question'], q['file']),
                                 {'person': pid, **{k: q[k] for k in ('question', 'id', 'file')}})
        return list(found.values())

    def _open_in(self, path: Path) -> list[dict]:
        text = read_text_or_report(path) if path.exists() else None
        return [{'question': heading, 'id': q['id'], 'refs': question_ref_ids(q['refs']),
                 'file': _posix(path.relative_to(self.root))}
                for heading, q in parse_question_blocks(text or '').items() if question_state(q['status']) == 'open']

    def answer(self, record: dict) -> dict:
        """Everything about one record, as fields."""
        where = self.places(record['place']) if record['place'] else None
        place = None
        if where:
            sure = [c for c in where['candidates'] if c['whole_name'] and c['agrees']]
            alone = len(sure) == 1 and where['looked_up'] == where['asked'].split(',')[0].strip()
            place = {'place_id': sure[0]['id'] if alone else '', 'place_text': record['place']}
        who = [self.people(name, record, self._part(record, n), place) for n, name in enumerate(record['who'])]
        own = [w for w in who if w['part'] == 'own']
        said = self.said(record, own)
        here = self.here(record, own, said)
        events = self.events(record, own, said)
        clashes = self.clashes(record, who, said, place)
        for w in who:
            for group, limit in (('carry', 'people'), ('by_marriage', 'people'), ('alike', 'alike')):
                w[f'more_{group}'] = max(0, len(w[group]) - SHOWN[limit])
                if group == 'alike':
                    w['more_alike'] += w.pop('alike_misfits')
                w[group] = [{**e, **self.card(e['id'])} for e in w[group][:SHOWN[limit]]]
        shown = {e['id']: e for w in who for group in ('carry', 'by_marriage', 'alike') for e in w[group]}
        followed = list(dict.fromkeys(p for w in who for p in w['followed']))
        kin = {k['id']: k for e in shown.values() for group in e['family'].values() for k in group}
        marks = [{'id': i, 'name': r['name'], 'mark': 'living' if r['living'] == 'true' else 'may be living'}
                 for i, r in {**kin, **shown}.items() if r['living'] in ('true', 'unknown')]
        marks += [{'id': e['id'], 'name': e['name'], 'mark': f'"{w["asked"]}" is kept private on the record of'}
                  for w in who for e in w['carry'] if self._by_private_name(w['asked'], e)]
        marks += [{'id': e['id'], 'name': e['name'], 'mark': 'restricted'} for e in shown.values() if e['restricted']]
        marks += [{'id': s['source'], 'name': s['title'], 'mark': 'restricted'}
                  for s in here['same_event'] + here['same_time'] if s['restricted']]
        marks += [{'id': e['id'], 'name': e['title'], 'mark': 'restricted'} for e in events if e['restricted']]
        marks += [{'id': p['id'], 'name': p['name'], 'mark': 'restricted'}
                  for p in (where or {}).get('candidates', []) if p['restricted']]
        keep = ('id', 'type', 'date_edtf', 'place_id', 'place_text', 'value', 'status', 'source_id', 'about', 'same_event')
        return {'asked': record, 'here': here, 'who': who, 'where': where,
                'said': [{**{k: c[k] for k in keep}, 'negated': bool(c['negated'])} for c in said],
                'events': events, 'clashes': clashes, 'marks': marks, 'open': self.questions(followed or list(shown))}


def run_brief(archive_root: Path, fha_config: dict, records: list[dict]) -> Result:
    """The brief for each record, in the order given: `data` is `{'as_of',
    'records': [...]}`. Exit 0, or 3 when there is no index to read (the
    message is already printed, as for `fha find --json`)."""
    conn = open_index_db(archive_root, _TABLES)
    if conn is None:
        return Result(ok=False, exit_code=EXIT_FAILURE)
    try:
        as_of = datetime.datetime.fromtimestamp((archive_root / '.cache' / 'index.sqlite').stat().st_mtime)
        brief = _Brief(conn, archive_root, fha_config)
        answers = [brief.answer(r) for r in records]
    except sqlite3.OperationalError:
        return Result(ok=False, exit_code=EXIT_FAILURE).add(
            'error', 'The search index is out of date and cannot be read. Run `fha index` to rebuild it, then ask again.',
            next_step='fha index')
    finally:
        conn.close()
    return Result(data={'as_of': as_of.strftime('%Y-%m-%d %H:%M'), 'records': answers})


# ── Printing ──────────────────────────────────────────────────────────────────

_KIN = {'parents': {'M': 'son of', 'F': 'daughter of', '': 'child of'},
        'spouses': {'M': 'husband of', 'F': 'wife of', '': 'married to'}}


def _when(claim: dict) -> str:
    return humanize_edtf(claim['date_edtf']) if claim['date_edtf'] else 'no date'


def _at(claim: dict) -> str:
    return f', {claim["place_text"]}' if claim['place_text'] else f', {claim["place_id"]}' if claim['place_id'] else ''


def _fact(claim: dict) -> str:
    """`death 2 March 1948, Fairview`; a kind that says little by itself (an
    occupation, a relationship) with its wording: `occupation June 1880 "bookkeeper"`."""
    plain = claim['type'] in VITAL_TYPES or claim['type'] in _SAME_KIND
    return f'{claim["type"]} {_when(claim)}' + (_at(claim) if plain else f' "{_cut(claim["value"], 60)}"')


def _cut(text: str, limit: int = 90) -> str:
    return text if len(text) <= limit else text[:limit - 3].rstrip() + '...'


def _person_line(e: dict, place: str) -> str:
    """`p-… Thomas Edward Hartley, born about 1840, son of …, in Fairview 1880`."""
    parts = [f'{e["id"]} {e["name"]}' + (f' (also written {e["written"]})' if e['written'] else '')]
    if e['years']:
        parts.append(e['years'])
    if not e['fits']:       # why not is enough about somebody the record cannot mean
        return ', '.join(parts) + f'. Does not fit: {e["why_not"]}' + (
            f' ({", ".join(e["because"][:2])})' if e['because'] else '')
    family = e['family']
    for group in ('parents', 'spouses'):
        names = [k['name'] for k in family[group]]
        if names:
            word = _KIN[group].get(e['sex'], _KIN[group][''])
            parts.append(f'{word} {" and ".join(names[:2])}' + (f' and {len(names) - 2} more' if names[2:] else ''))
    if family['children']:
        n = len(family['children'])
        parts.append(f'{n} children' if n > 1 else f'child {family["children"][0]["name"]}')
    if e['in_place']:
        parts.append(f'in {place} {" to ".join(e["years_there"])}'.rstrip())
    elif e['places']:
        parts.append('in ' + '; '.join(_cut(p, 40) for p in e['places'][:2]))
    parts.append(f'{e["records"]} record{"" if e["records"] == 1 else "s"}')
    return ', '.join(parts)


def _who_lines(w: dict, place: str) -> list[str]:
    lines = [f'{w["asked"]} = {_person_line(e, place)}' if not n and e['fits']
             else f'  {"or" if e["fits"] else "not"} {_person_line(e, place)}' for n, e in enumerate(w['carry'])]
    if w['carry'] and not w['carry'][0]['fits']:
        lines.insert(0, f'{w["asked"]}: nobody of that name fits')
    if w['more_carry']:
        lines.append(f'  and {w["more_carry"]} more of that name: {w["show_all"]}')
    if not lines:
        others = w['by_marriage'] or w['alike']
        lines.append(f'{w["asked"]}: nobody of that name' + ('' if others or w['more_alike'] else ', a new person'))
    lines += [f'  by marriage: {_person_line(e, place)}' for e in w['by_marriage']]
    if w['cannot_compare']:
        lines.append(f'  sounds not compared: {w["cannot_compare"]}')
    lines += [f'  sounds alike: {_person_line(e, place)}' for e in w['alike']]
    if w['more_alike']:
        lines.append(f'  and {w["more_alike"]} more who sound alike'
                     + ('' if w['alike'] else ' but do not fit') + f': {w["show_all"]}')
    return lines


def _here_lines(answer: dict) -> list[str]:
    here, kind, lines = answer['here'], answer['asked']['kind'], []
    page = here['page']
    if page is None:
        lines.append('this page: not asked')
    elif page['found']:
        lines += [f'THIS PAGE: {h["source"] or "waiting in the inbox"} {h["title"]} ({h["file"]}), {_cut(h["address"])}'
                  for h in page['found'][:SHOWN['here']]]
    elif page['not_looked']:
        lines.append(f'this page: not found, but {page["not_looked"]} records were not looked at. '
                     f'fha find --text "{page["asked"]}" reads them all')
    else:
        lines.append('this page: no')
    for word, group in ((f'may be the same {kind}', here['same_event']), ('of them, that year', here['same_time'])):
        lines += [f'{word}: {s["source"]} {_cut(s["title"], 70)}' + (f', {humanize_edtf(s["date"])}' if s['date'] else '')
                  for s in group[:SHOWN['here']]]
        if len(group) > SHOWN['here']:
            lines.append(f'and {len(group) - SHOWN["here"]} more, listed by --json')
    if not here['same_event'] and kind:
        lines.append(f'the same {kind}: none found')
    return lines


def _where_lines(where: dict | None) -> list[str]:
    if where is None:
        return ['not asked']
    if not where['candidates']:
        return [f'{where["asked"]}: not on the list of places']
    whole = where['looked_up'] == where['asked'].split(',')[0].strip()
    lines = [] if whole else [f'{where["asked"].split(",")[0]}: not on the list of places, but a larger part is']
    if not any(p['agrees'] for p in where['candidates']):
        lines = [f'{where["asked"]}: not on the list of places']
    for n, p in enumerate(where['candidates'][:SHOWN['places']]):
        word = '  another place of that name:' if not p['agrees'] else '  or' if n else (
            f'{where["looked_up"]} =' if p['whole_name'] else f'{where["looked_up"]}: only as part of a name:')
        lines.append(f'{word} {p["id"]} {p["hierarchy"] or p["name"]}')
    more = where['more'] + max(0, len(where['candidates']) - SHOWN['places'])
    if more:
        lines.append(f'  and {more} more with it in the name: {where["show_all"]}')
    return lines


def _said_lines(answer: dict) -> list[str]:
    said, kind = answer['said'], answer['asked']['kind']
    several = any(len(w['followed']) > 1 for w in answer['who'])
    lines = [f'{"NOT " if c["negated"] else ""}{_fact(c)}: {c["id"]}, {c["status"]}, '
             f'{c["source_id"]}' + (f', about {" and ".join(c["about"])}' if several else '') for c in said[:SHOWN['said']]]
    if len(said) > SHOWN['said']:
        pid, fact = said[0]['about'][0], compare._fact_of_type(kind)
        show = f'fha compare {pid} --fact {fact}' if kind else f'fha find --related {pid}'
        lines.append(f'and {len(said) - SHOWN["said"]} more: {show}')
    lines += [f'event {e["id"]} {e["title"]}, {humanize_edtf(e["date_edtf"])}: add the new record to it'
              for e in answer['events'][:SHOWN['here']]]
    return lines or ['nothing']


def _print_section(title: str, lines: list[str]) -> None:
    for n, line in enumerate(lines):
        print(f'{title if not n else "":<14} {line}'.rstrip())


def _print_answer(answer: dict) -> None:
    where, place = answer['where'], answer['asked']['place'].split(',')[0]
    _print_section('Here already?', _here_lines(answer))
    names = [line for w in answer['who'] for line in _who_lines(w, place)]
    if names and not any(w['alike'] or w['more_alike'] or w['cannot_compare'] for w in answer['who']):
        names.append('sounds alike: nobody else')
    _print_section('Who', names or ['not asked'])
    _print_section('Where', _where_lines(where))
    _print_section('Said already', _said_lines(answer))
    clashes = [f'{c["text"]} ({", ".join([c["person"], *c["claims"][:2]])})'
               for c in answer['clashes']]
    _print_section('Clashes', _some(clashes, 'clashes') or ['none'])
    _print_section('Marks', _some([f'{m["mark"]}: {m["id"]} {m["name"]}' for m in answer['marks']], 'people')
                   or ['nobody living, nothing restricted'])
    _print_section('Open', _some([f'{q["question"]} ({q["id"] or q["file"]}, about {q["person"]})'
                                  for q in answer['open']], 'open') or ['no question written down'])


def _some(lines: list[str], limit: str) -> list[str]:
    n = SHOWN[limit]
    return lines[:n] + ([f'and {len(lines) - n} more, listed by --json'] if len(lines) > n else [])


def _cmd_brief(result: Result, as_json: bool) -> int:
    """The only layer that prints a brief."""
    for m in result.messages:
        print(f'ERROR: {m.text}', file=sys.stderr)
    if not result.ok:
        return result.exit_code
    if as_json:
        print(json.dumps(result.data, ensure_ascii=False))
        return result.exit_code
    answers = result.data['records']
    for n, answer in enumerate(answers, 1):
        if len(answers) > 1:
            asked = answer['asked']
            print(f'{n}. ' + '; '.join(filter(None, (', '.join(asked['who']), asked['kind'],
                                                     humanize_edtf(asked['date']) if asked['date'] else '',
                                                     asked['place'], _cut(asked['page'])))))
        _print_answer(answer)
        if len(answers) > 1:
            print()
    _print_section('As of', [f'index {result.data["as_of"]}'])
    return result.exit_code


_CLI_DESCRIPTION = """\
What the archive knows about the names on a new record, asked once, before a
fact is drafted. It shows whether the record is here already, who the names may
be, which place it is, what is said already, what clashes, who is living, and
which questions are open. It only reads, and it never chooses for you.

  fha brief --who "Thomas Hartley" "Margaret Cole" --place Fairview --year 1871 --kind marriage
  fha brief --from-file waiting.yaml       up to 100 records, one answer for each

Name the person the record is about first (the child, the one who died, the
couple), then the others it names (parents, witnesses). A file is a list:

  - who: [Thomas Hartley, Margaret Cole]
    place: Fairview
    year: 1871
    kind: marriage
    page: https://www.example.org/record/12
"""


def _add_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument('--who', nargs='+', metavar='NAME', help='The names on the record, each in quotes, '
                   'the person or couple it is about first')
    p.add_argument('--place', metavar='PLACE', help='Where, as the record writes it ("Fairview, Kansas")')
    p.add_argument('--year', metavar='YEAR', help='The year of the event (1871, or "about 1840")')
    p.add_argument('--date', metavar='DATE', help='The date of the event, in place of --year (1871-03-04)')
    p.add_argument('--kind', metavar='KIND', help='What it records: birth, death, marriage, census, residence '
                   'or another claim type')
    p.add_argument('--page', metavar='ADDRESS', help="The web address of the page, or the page's own number")
    p.add_argument('--from-file', metavar='FILE', dest='from_file',
                   help='A YAML or JSON list of up to 100 records, each with who, place, year or date, kind and page')
    p.add_argument('--json', action='store_true', dest='use_json', help='The same content in fields')
    p.add_argument('--root', metavar='PATH', help='Archive root (overrides auto-detection)')


def register(subparsers: argparse._SubParsersAction) -> None:
    p = subparsers.add_parser(
        'brief', help='What the archive knows about the names on a new record, asked once.',
        description=_CLI_DESCRIPTION, formatter_class=argparse.RawDescriptionHelpFormatter)
    _add_arguments(p)
    p.set_defaults(func=_run_brief)


def _run_brief(args: argparse.Namespace) -> int:
    archive_root = resolve_root_arg(args, command='fha brief')
    if archive_root is None:
        return EXIT_FAILURE
    typed = {k: getattr(args, k) for k in _KEYS if getattr(args, k) is not None}
    try:
        fha_config = load_fha_yaml(archive_root, strict=True)
        if args.from_file is not None:
            if typed:
                raise BriefInputError(f'--from-file takes everything from the file. Leave out --{next(iter(typed))}.')
            records = read_records(Path(args.from_file))
        else:
            records = [_record(typed)]
    except FhaConfigError as e:
        print(f'ERROR: {e}', file=sys.stderr)
        return EXIT_FAILURE
    except BriefInputError as e:
        print(f'ERROR: {e}', file=sys.stderr)
        return EXIT_ERRORS
    return _cmd_brief(run_brief(archive_root, fha_config, records), args.use_json)


def _standalone_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog='fha brief', description=_CLI_DESCRIPTION,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    _add_arguments(parser)
    return _run_brief(parser.parse_args(argv))


if __name__ == '__main__':
    sys.exit(_standalone_main())
