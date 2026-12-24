#!/usr/bin/env python3
"""
fha brief: what the archive knows about the names on a new record.

  fha brief --who NAME [NAME ...] [--place P] [--year Y | --date D] [--kind K]
            [--page ADDRESS_OR_NUMBER] [--json]
  fha brief --from-file waiting.yaml [--json]

Before a fact is drafted from a new record, somebody has to look up who its
names belong to, who sounds alike, which town it is, what is already said
about the same event and whether the page is here already. That is about
fourteen commands for one record. This one answers them together, for one
record or for a pile of up to 100 (TOOLING §7e).

It reads and shows; it never chooses, and it writes nothing, not even a cache.
What it leaves out it counts: a fact missing here becomes a wrong fact there.
The rules are the ones of the single commands: `find.py` decides who carries a
name, who sounds like it and which place it is; `compare.py` decides which
claims are about a person's fact; `_lib`'s date rules (lint W163 to W168) say
who cannot be meant; `_lib.fact_rules_out` says which facts disagree.

The lists of names, places, events and working answers are read once in a run,
however many records are asked about. After that every question goes through a
lookup of the index, so 50 records cost little more than one.

CODE MAP
--------
  read_records / _record: what was typed or written in the file -> records, or a plain refusal
  _Lists: the lists read once, and the names each word sounds like
  _Brief: answers about one record at a time
    .people, ._entry: who carries a name, who sounds alike, a wife by her married name
    ._misfit: why a person cannot be the one meant (dead before, not born yet)
    .named_in: records that name somebody who has no person file
    .places: the registered places a place's wording may mean
    .said, .clashes: what is claimed already, and what cannot be true beside it
    .marks: who is living, and which people, facts and records are restricted
    .here: the same page, the same event, other records of that time
    .events, .questions: events to add to, open questions
  _Pages: the web addresses the records hold
  run_brief: the engine: a Result with every answer as fields
  _cmd_brief: the only layer that prints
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
from urllib.parse import urlsplit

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
    privacy_stat_key,
    question_ref_ids,
    question_state,
    read_record_privacy_facts,
    read_restriction_marker,
    read_text_or_report,
    resolve_path,
    resolve_root_arg,
    source_copy_groups,
    spouse_parties,
    strip_generational_suffix,
    strip_trailing_note,
    _decode_privacy_row,
    _export_marker_withholds,
)

configure_utf8_stdout()

_TABLES = find._SEARCH_REQUIRED_TABLES + (
    'person_variants', 'claim_persons', 'relationships', 'source_people', 'person_files',
    'hypothesis_persons', 'events', 'event_people', 'event_claims', 'record_privacy',
    'names_in_sources', 'names_in_links', 'source_copies')
_KEYS = ('who', 'place', 'year', 'date', 'kind', 'page')
MAX_RECORDS = 100
# How many of each the brief shows; the rest are counted, with the command that lists them.
SHOWN = {'people': 4, 'alike': 3, 'near': 8, 'places': 3, 'said': 4, 'here': 3, 'open': 3, 'clashes': 4}
# The facts of everyone who fits are looked at. Research files are opened one by
# one, so for a very common name only this many are, and the answer says so.
_RESEARCH_READ = 50
# Records the add-on's memory of addresses does not hold yet are read, this many in a run.
_PAGES_READ, _NEAR_READ = 200, 10

# A claim type here -> the types that say the same kind of thing. A census is
# often filed as the household's residence, and the other way round. The vital
# pairs are `fha compare`'s own.
_SAME_KIND = {'census': ('census', 'residence'), 'residence': ('residence', 'census')}
_ONCE = ('birth', 'baptism', 'death', 'burial')      # these happen once in a life
_COUPLE = ('marriage', 'divorce')
# A sound-alike with a birth, baptism, death or burial this many years off or fewer is shown beside
# the first ones, SHOWN['near'] of them at most.
_NEAR_YEARS = 2
_LEFT_OUT = ('rejected', 'superseded')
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
        self.merged: dict[str, list[str]] = {}      # who stays -> the records merged into them
        for old, stays in sorted(self.survivors.items()):
            self.merged.setdefault(stays, []).append(old)
        self.copy_group = source_copy_groups(conn)  # copies of one record (`copy_of:`) share a key
        self.copies: dict[str, list[str]] = {}
        for sid, key in sorted(self.copy_group.items()):
            self.copies.setdefault(key, []).append(sid)
        self.persons = {r['id']: r for r in conn.execute(
            'SELECT id, name, surname, sex, living, birth, death, path FROM persons')}
        self.everyone = find._sounds_like_candidates(conn)
        self.places = {r['id']: r for r in conn.execute('SELECT id, name, hierarchy, restricted FROM places')}
        # (folded name, name, id): what `fha find --json` looks through.
        self.names: dict[str, list[tuple[str, str, str]]] = {'p': [], 'l': []}
        rows = [(r['alias'], r['canonical_id']) for r in conn.execute('SELECT alias, canonical_id FROM aliases')]
        self.unfiled = self._names_of_nobody(conn, rows)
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
                self.answers.setdefault(self.survivors.get(r['person_id'], r['person_id']), []).append(
                    {'question': r['question'], 'id': r['id'], 'file': _posix(r['path'])})

    def _names_of_nobody(self, conn: sqlite3.Connection, aliases: list[tuple]) -> list[tuple[set, str, str, str]]:
        """(its words, name, source id, file) for each name a record gives that leads
        to no one record: `[[Zebedee Unknown]]` with no person file, or a
        name that two people have. The index ties such a name to nobody."""
        meant: dict[str, set[str]] = {}
        for alias, rid in aliases:
            meant.setdefault(alias, set()).add(self.survivors.get(rid, rid))
        an_id = '[a-z]-' + '[0-9a-z]' * 10
        rows = [(r['name'], r['source_id'], '') for r in conn.execute(
            'SELECT name, source_id FROM names_in_sources WHERE name NOT GLOB ? ORDER BY source_id, name', (an_id,))]
        rows += [(r['name'], '', r['path']) for r in conn.execute(
            'SELECT name, path FROM names_in_links WHERE name NOT GLOB ? ORDER BY path, name', (an_id,))]
        return [(_words(name), name, sid, path) for name, sid, path in rows if len(meant.get(name, ())) != 1]

    def one_record_with(self, sid: str) -> list[str]:
        """The other copies of the same record, each filed as its own source."""
        return [s for s in self.copies.get(self.copy_group.get(sid, ''), ()) if s != sid]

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


def _words(name: str) -> set[str]:
    return set(re.split(r'[\W_]+', find.fold_typed(name))) - {''}


def _in_quotes(text: str) -> str:
    """Text as it goes between the double quotes of a command to run. What a
    shell would act on is left out; both searches read past such marks."""
    return ' '.join(re.sub(r'["`$\\]', ' ', text).split())


def _posix(path: object) -> str:
    return str(path or '').replace('\\', '/')


def _bounds(row: dict) -> tuple:
    return row['date_min'], row['date_max']


def _years_off(a: tuple, b: tuple) -> int:
    """Years between two spans of dates: 0 when they meet, 9999 with no date."""
    if not (claim_has_dates(*a) and claim_has_dates(*b)):
        return 9999
    (a_lo, a_hi), (b_lo, b_hi) = ((int(lo[:4]), int(hi[:4])) for lo, hi in (a, b))
    return max(0, a_lo - b_hi, b_lo - a_hi)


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
        """`{'asked', 'found': [{source, file, address}], 'not_looked': n, 'show_all': command}`."""
        self._read(near[:_NEAR_READ])
        is_address = '//' in page or '.' in page.split('/')[0] and '/' in page
        address = self.capture._normalize_source_url(page if '//' in page else f'//{page}') if is_address else ''
        number = re.compile(rf'(?<![^\W_]){re.escape(page)}(?![^\W_])', re.I)
        found = {}
        for href, plain, facts, rel in self.held:
            if plain == address if address else number.search(href):
                found[rel] = {'source': normalize_id(str(facts.get('source') or '')), 'file': rel, 'address': href}
        # One address is written in several ways (http, www, what follows a "?"); its path is in them all.
        path = urlsplit(address).path.strip('/') if address else page
        return {'asked': page, 'found': list(found.values()), 'not_looked': len(self.unread),
                'show_all': f'fha find --text "{_in_quotes(path if len(path) > 4 else page)}"'}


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
        self._left_out: dict[str, list[dict]] = {}
        self._privacy: dict[str, tuple[bool, set[str]]] = {}
        self._sources: dict[str, dict | None] = {}
        self._public: dict[str, tuple | None] = {}
        self._card: dict[str, dict] = {}

    # What the index holds about one person.

    def claims_of(self, pid: str) -> list[dict]:
        """Every claim naming this person that nobody rejected, with its people."""
        if pid not in self._claims:
            rows = [{**dict(r), 'people': compare._claim_people(self.conn, r['id'])} for r in self.conn.execute(
                'SELECT c.* FROM claims c WHERE c.id IN (SELECT claim_id FROM claim_persons WHERE person_id = ?) '
                'ORDER BY c.id', (pid,))]
            self._claims[pid] = [c for c in rows if c['status'] in compare._DEFAULT_STATUSES]
            self._left_out[pid] = [c for c in rows if c['status'] in _LEFT_OUT]
        return self._claims[pid]

    def left_out_of(self, pid: str) -> list[dict]:
        """The rejected and superseded ones, which are counted and not shown."""
        self.claims_of(pid)
        return self._left_out[pid]

    # What is private.

    def privacy(self, path: str) -> tuple[bool, set[str]]:
        """Is the record at this index path marked `restricted:`, and which
        of its claims are. The index's note of it is used while the file is the
        one it was made from; otherwise the file is read. One that cannot be
        read counts as restricted (`read_restriction_marker`'s rule)."""
        if path not in self._privacy:
            row = self.conn.execute('SELECT path, mtime_ns, size, marker, meta_marker, restricted_names, claim_markers '
                                    'FROM record_privacy WHERE path = ?', (path,)).fetchone()
            file, facts = self.root / path, None
            if row and (row['mtime_ns'], row['size']) == privacy_stat_key(file):
                try:
                    facts = _decode_privacy_row(tuple(row))
                except ValueError:
                    facts = None
            if facts is None:
                read = read_record_privacy_facts(file)
                facts = read[1] if read else None
            self._privacy[path] = (True, set()) if facts is None else (
                _export_marker_withholds(facts.marker),
                {normalize_id(cid) for cid, value in facts.claim_markers if _export_marker_withholds(value)})
        return self._privacy[path]

    def restricted(self, pid: str) -> bool:
        """A mark on a record merged into this person still counts for them
        (`_lib.carry_to_survivors`)."""
        return any(self.privacy(self.lists.persons[p]['path'])[0]
                   for p in (pid, *self.lists.merged.get(pid, ())) if p in self.lists.persons)

    def living(self, pid: str) -> str:
        """'true', 'false' or 'unknown'; `living: true` on a merged record
        carries over (`_lib.living_carried_to_survivors`)."""
        said = [str(self.lists.persons[p]['living']) for p in (pid, *self.lists.merged.get(pid, ()))
                if p in self.lists.persons]
        return 'true' if 'true' in said else said[0]

    def source(self, sid: str) -> dict | None:
        """One source as the answer shows it, with the other copies of its record."""
        if sid not in self._sources:
            r = self.conn.execute('SELECT id, title, source_type, date_edtf, restricted, path FROM sources '
                                  'WHERE id = ?', (sid,)).fetchone()
            self._sources[sid] = {
                'source': r['id'], 'title': r['title'], 'type': r['source_type'], 'date': r['date_edtf'],
                'restricted': bool(r['restricted']) or self.privacy(r['path'])[0], 'file': _posix(r['path']),
                'copies': self.lists.one_record_with(sid)} if r else None
        return self._sources[sid]

    def claim_restricted(self, claim: dict) -> bool:
        """The claim's own mark; its source's is told with the source."""
        r = self.conn.execute('SELECT restricted, path FROM sources WHERE id = ?', (claim['source_id'],)).fetchone()
        # The index keeps no note of the claims of a restricted source, and none is needed.
        return bool(r) and not r['restricted'] and claim['id'] in self.privacy(r['path'])[1]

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
                family[r['rel']].append({'id': r['other_id'], 'name': other['name'], 'living': self.living(r['other_id']),
                                         'restricted': self.restricted(r['other_id'])})
        known = self.lists.places      # a claim with no wording of its own gives the place's id: show its name
        places = [(known[label]['name'] or label) if label in known else label
                  for label in (str(p['label']) for p in find._person_places(self.conn, pid, None))]
        self._card[pid] = {
            'id': pid, 'name': self.name(pid), 'sex': row['sex'] or '',
            'years': find._sounds_like_years(self.conn, [pid]).get(pid, ''),
            'family': {'parents': family['parent'], 'spouses': family['spouse'], 'children': family['child']},
            'places': places, 'records': self._records(pid),
            'living': self.living(pid), 'restricted': self.restricted(pid),
        }
        return self._card[pid]

    def _records(self, pid: str) -> int:
        """How many records name this person, copies of one record counted once."""
        rows = self.conn.execute(
            'SELECT c.source_id FROM claims c JOIN claim_persons cp ON cp.claim_id = c.id WHERE cp.person_id = ? '
            'UNION SELECT source_id FROM source_people WHERE person_id = ?', (pid, pid))
        return len({self.lists.copy_group.get(r[0], r[0]) for r in rows})

    # Which claims say the same kind of thing.

    def _same_fact(self, pid: str, claim: dict, record: dict) -> tuple[bool, bool]:
        """(is the claim about the fact the record is about, for this person;
        can the dates be of one event). With no kind asked, or an event or a note,
        the first is every claim dated at that time."""
        kind, new = record['kind'], edtf_bounds(record['date']) if record['date'] else None
        near = bool(new) and claim_has_dates(*_bounds(claim)) and not dates_are_two_events(*_bounds(claim), *new)
        if not kind or kind in ('event', 'note'):
            return near, near
        types = _SAME_KIND.get(kind) or compare._FACT_TYPES.get(compare._fact_of_type(kind), (kind,))
        return claim['type'] in types and compare.claim_about_fact(
            pid, compare._fact_of_type(claim['type']), claim['type'], claim['people']), near

    def _may_be_it(self, claim: dict, record: dict, near: bool) -> bool:
        """Can a claim about that fact be this very event?"""
        kind = record['kind']
        return bool(kind) and not claim['negated'] and (near or (not record['date'] and kind in _ONCE + _COUPLE)) and (
            kind not in _ONCE or claim['type'] == kind)

    # Who.

    def _part(self, record: dict, n: int) -> str:
        """What the nth name is on the record: 'own' (whose fact it is), 'parent'
        (named on a birth or a baptism), or 'named' (a witness, a widow). The
        names are given with the person or couple the record is about first."""
        kind = record['kind']
        if (kind in _ONCE and n) or (kind in _COUPLE and n > 1):
            return 'parent' if kind in ('birth', 'baptism') else 'named'
        return 'own'

    def _misfit(self, pid: str, record: dict, part: str, drafts: bool = True) -> tuple[str, list[str]]:
        """Why this person cannot be the one meant, with the claims that say
        so, or ('', []). The record is read as one more claim about them, by the
        rules `fha lint` checks dates with, and by `fha compare`'s for what
        happens once in a life. Facts not reviewed yet count too, unless
        `drafts` is False: an assistant has usually just drafted them."""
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
            if c['type'] in _ONCE and c['date_edtf'] and not c['negated'] and (
                    c['status'] == 'accepted' or drafts and c['status'] != 'disputed'):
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
        elif part == 'own' and kind in ('birth', 'death') and row[kind] and is_valid_edtf(str(row[kind])):
            if claim_dates_rule_out(*edtf_bounds(str(row[kind])), *edtf_bounds(date)):
                return f'{_VERB[kind]} {humanize_edtf(str(row[kind]))} by the estimate on the record', []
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

    def _another_date(self, pid: str, record: dict) -> tuple[int, list[str], str] | None:
        """(years between, claims, words) when this person's own birth, baptism,
        death or burial is on file under another date. Years in records
        often differ by one, so that date is shown and never hidden."""
        claims = [c for c in self.claims_of(pid) if self._same_fact(pid, c, record)[0]
                  and not c['negated'] and claim_has_dates(*_bounds(c))]
        new = edtf_bounds(record['date'])
        if claims:
            claims.sort(key=lambda c: (_years_off(_bounds(c), new), c['id']))
            return (_years_off(_bounds(claims[0]), new), [c['id'] for c in claims],
                    ' or '.join(dict.fromkeys(f'{_VERB[c["type"]]} {_when(c)}{_at(c)}' for c in claims)))
        fact = compare._fact_of_type(record['kind'])
        guess = str(self.lists.persons[pid][fact] or '')
        if guess and is_valid_edtf(guess):
            return (_years_off(edtf_bounds(guess), new), [],
                    f'{_VERB[fact]} {humanize_edtf(guess)} by the estimate on the record')
        return None

    def _dates_agree(self, pid: str, record: dict, part: str) -> bool:
        """For somebody the date fits: does anything on file bear it out? For a birth
        or a death that fact at that date; for any other a known birth or death. Only
        an accepted fact or the estimate on the record counts: a draft would bear out
        itself when the owner looks it over."""
        if not record['date']:
            return False
        row, claims = self.lists.persons[pid], [
            c for c in self.claims_of(pid) if not c['negated'] and c['status'] == 'accepted']
        if part == 'own' and record['kind'] in _ONCE:
            asked = edtf_bounds(record['date'])     # a year off may be the same event, and still does not agree
            own = [_bounds(c) for c in claims if self._same_fact(pid, c, record)[0] and claim_has_dates(*_bounds(c))]
            return any(not claim_dates_rule_out(*b, *asked) for b in own) or (
                not own and bool(row[compare._fact_of_type(record['kind'])]))
        return bool(row['birth'] or row['death']) or any(
            c['type'] in _ONCE and claim_has_dates(*_bounds(c)) and compare.claim_about_fact(
                pid, c['type'], c['type'], c['people']) for c in claims)

    def _near_in_years(self, pid: str, record: dict, part: str) -> int | None:
        """How many years a birth, baptism, death or burial of this person's
        own, or an estimate of one, lies from the date asked about; None when
        that is more than `_NEAR_YEARS`. For somebody's own birth or death only
        that fact counts, a baptism for a birth and a burial for a death: being
        born in the year another person died tells nothing."""
        if not record['date']:
            return None
        facts = ('birth', 'death')
        if part == 'own' and record['kind'] in _ONCE:
            facts = (compare._fact_of_type(record['kind']),)
        row, asked = self.lists.persons[pid], edtf_bounds(record['date'])
        dates = [_bounds(c) for c in self.claims_of(pid) for fact in facts
                 if c['type'] in compare._FACT_TYPES[fact] and not c['negated']
                 and compare.claim_about_fact(pid, fact, c['type'], c['people'])]
        dates += [edtf_bounds(str(row[f])) for f in facts if row[f] and is_valid_edtf(str(row[f]))]
        off = min((_years_off(d, asked) for d in dates), default=9999)
        return off if off <= _NEAR_YEARS else None

    def _entry(self, pid: str, record: dict, part: str, place: dict | None, match: str, written: str = '') -> dict:
        why, because = self._misfit(pid, record, part)
        once = part == 'own' and record['kind'] in _ONCE
        another = self._another_date(pid, record) if why and once else None
        there = [c for c in self.claims_of(pid) if place and (c['place_id'] or c['place_text'])
                 and self.places_reader.compare(c, place) == PLACES_AGREE]
        years = sorted({y for c in there for y in re.findall(r'\d{4}', c['date_edtf'] or '')})
        same_event = part == 'own' and not why and any(
            about and self._may_be_it(c, record, near)
            for c in self.claims_of(pid) for about, near in [self._same_fact(pid, c, record)])
        return {'id': pid, 'match': match, 'written': written, 'sure': False, 'fits': not why, 'why_not': why,
                'because': because, 'same_event': same_event,
                'another_date': {'years_off': another[0], 'claims': another[1], 'text': another[2]} if another else None,
                'in_place': bool(there), 'years_there': years[:1] + years[1:][-1:]}

    def people(self, name: str, record: dict, part: str, place: dict | None) -> dict:
        """Who one name may be. `carry` has the name, whole, as part of a longer
        one, or its first name and surname; `by_marriage` is the wife of a man
        of that surname, whose married name nobody wrote down; `alike` only
        sounds like it. Whoever fits the date comes first, then whoever has
        this very event on file, then the place; after them, those whose own
        birth or death is on file under another date, the nearest first. Of
        several people of exactly that name who fit, the only one tied to the
        place asked about comes before everyone."""
        lists = self.lists
        found: dict[str, tuple[int, str, str]] = {}
        holding = lists.holding('p', name)
        for pid, rank in holding.items():
            pid = lists.survivors.get(pid, pid)
            tier = rank[0] * 2      # leaves room for "first name and surname" before "part of a longer name"
            if pid in lists.everyone and (pid not in found or tier < found[pid][0]):
                found[pid] = (tier, 'part of the name' if tier else 'same name', '')
        short = _short_name(name)
        terms, refusal = find._sounds_like_terms(short)
        alike, heard = {}, set()
        readings = [] if refusal else find._sounds_like_readings(short, terms)
        for pid in lists.sounding(readings):
            if find._best_sound_match(lists.everyone[pid]['names'], readings, lists.word_codes) is None:
                continue
            public = self.public(pid)
            best = public and find._best_sound_match(public[1], readings, lists.word_codes)
            if not best:
                continue
            heard.add(pid)
            written = '' if best[2] == public[0] else best[2]
            if pid in found:
                found[pid] = (*found[pid][:2], written)
            elif _written_in(terms, best[2]) and len(terms) == len(name_sound_words(short)):
                left_off = len(name_sound_words(name)) > len(terms)      # a middle name nobody compared
                found[pid] = (3, 'part of the name' + (f': {" and ".join(best[0])}' if left_off else ''), written)
            else:
                # "T. Hartley" is asked by surname alone: whoever has the initial comes first.
                other_initial = public[0][:1].lower() != short[:1].lower() if len(name_sound_words(short)[0]) == 1 else False
                alike[pid] = ((other_initial, -best[1]), self._how_alike(readings, best), written)
        married = {pid: (0, f'married name, wife of {self.name(man)}', '') for pid, man in self._wives(short).items()
                   if pid not in found}

        def ranked(group: dict) -> list[dict]:
            entries = [(self._entry(pid, record, part, place, match, written), rank)
                       for pid, (rank, match, written) in group.items()]

            def order(entry: tuple) -> tuple:
                e, rank = entry
                another = e['another_date']
                return (0 if e['fits'] else 1 if another else 2, another['years_off'] if another else 0,
                        not e['same_event'], not e['in_place'], rank, lists.persons[e['id']]['name'].lower(), e['id'])
            return [e for e, _rank in sorted(entries, key=order)]

        held = {lists.survivors.get(pid, pid) for pid in holding}
        carry = [{**e, 'held': e['id'] in held} for e in ranked(found)]
        by_marriage = ranked(married)
        # The only one of exactly that name who fits, with dates that bear it out, is more than "may
        # be", unless somebody else who goes by it may be meant: "Thomas Hartley" on a record can be
        # Thomas Edward Hartley. Of several, the only one tied to the place comes first and stays "may be".
        exact = [e for e in carry if e['match'] == 'same name' and e['fits']]
        there = [e for e in exact if e['in_place']]
        first = exact if (len(exact) == 1 and self._dates_agree(exact[0]['id'], record, part) and not any(
            self._rival(e, record, part) for e in carry + by_marriage if e is not exact[0])) else []
        if first:
            first[0]['sure'] = True
        elif len(exact) > 1 and len(there) == 1:
            first = there
        carry.sort(key=lambda e: e not in first)
        sounding = ranked({p: v for p, v in alike.items() if p not in married})
        # Somebody who only sounds alike and does not fit is counted, unless a birth or a death of
        # theirs is near the date asked about, or nobody else is near the name and what does not
        # fit is that very date.
        kept = []
        for e in sounding:
            e['near'] = self._near_in_years(e['id'], record, part)
            if e['fits'] or e['near'] is not None or (e['another_date'] and not carry and not by_marriage):
                kept.append(e)
        out = {'asked': name, 'part': part, 'carry': carry, 'by_marriage': by_marriage, 'alike': kept,
               'alike_misfits': len(sounding) - len(kept), 'named_in': self.named_in(name, short),
               'cannot_compare': refusal or ''}
        fitting = [[e['id'] for e in group if e['fits']] for group in (carry, by_marriage, kept)]
        out['followed'] = next(filter(None, fitting), [])
        out['also'] = [p for group in fitting for p in group if p not in out['followed']]
        # The commands that list everyone: `holding` is what the one finds, `heard` the other.
        by_text = f'fha find --json "{_in_quotes(name)}" --kind person --limit {max(20, len(holding))}'
        by_sound = f'fha find --sounds-like "{_in_quotes(short)}"' + (f' --limit {len(heard)}' if len(heard) > 50 else '')
        rest = {e['id'] for e in carry[SHOWN['people']:]}
        out['show_all'] = {'carry': by_text if rest <= holding.keys() else by_sound if rest <= heard
                           else f'{by_text} and {by_sound}', 'alike': by_sound}
        return out

    def _rival(self, entry: dict, record: dict, part: str) -> bool:
        """May this other person who goes by the name be the one meant? Yes too when only
        a draft says they do not fit. Whoever lacks a word that was asked ("part of the
        name: James and Bradford") does not go by the name."""
        return not entry['match'].startswith('part of the name:') and (
            entry['fits'] or not self._misfit(entry['id'], record, part, drafts=False)[0])

    def _how_alike(self, readings: list[list[dict]], best: tuple) -> str:
        """How a name that is not spelled so still matched: by a nickname or a
        form in another language, by its sound, or both."""
        nickname = sound = False
        for terms in readings:
            match = find._match_name(best[2], terms, self.lists.word_codes)
            if match and match[1] == best[1]:
                for term, word in zip(terms, match[0], strict=True):
                    if find._fold_word(word) == find._fold_word(term['word']):
                        continue
                    form = find._fold_word(word) in {find._fold_word(f) for f in term['equivalents']}
                    nickname, sound = nickname or form, sound or not form
                break
        return ', '.join(filter(None, ('nickname or other form' if nickname else '',
                                       'sounds alike' if sound or not nickname else '')))

    def named_in(self, name: str, short: str) -> list[dict]:
        """The records that give this name to somebody they do not tie to one
        person on file: `{name, source, title, file, restricted}` each. The index
        keeps such names apart from the people (`names_in_sources`, `names_in_links`)."""
        asked = _words(name)
        if len(asked) > 2:      # a middle name the record may leave out
            asked = _words(short)
        found: dict[str, dict] = {}
        for words, written, sid, path in self.lists.unfiled if asked else ():
            if asked <= words:
                source = self.source(sid) if sid else None
                file = source['file'] if source else _posix(path)
                if file and file not in found:
                    found[file] = {'name': written, 'source': sid, 'title': source['title'] if source else '',
                                   'file': file, 'restricted': source['restricted'] if source else self._file_marked(path)}
        return list(found.values())

    def _file_marked(self, path: str) -> bool:
        """The mark on a file that need not be a record: a note with no header has none."""
        if str(path).startswith(('people', 'sources')):
            return self.privacy(path)[0]
        return _export_marker_withholds(read_restriction_marker(self.root / path)[0])

    def _by_private_name(self, asked: str, entry: dict) -> bool:
        """Does no name that may be shown hold what was asked? `fha find --json`
        finds a person by a private name too, and shows the public one."""
        public = self.public(entry['id'])
        return bool(public) and entry['held'] and find._Typed(asked).rank(public[0], *public[1]) is None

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
        towns of one name it is (`_lib.PlaceReader`): `agrees` is True or False,
        and None when it cannot be told."""
        out = {'asked': typed, 'looked_up': '', 'candidates': [], 'more': 0, 'show_all': ''}
        parts = [p.strip() for p in typed.split(',') if p.strip()]
        for n, part in enumerate(parts):
            ranks = self.lists.holding('l', part)
            if not ranks:
                continue
            best = min(r[0] for r in ranks.values())
            rows = []
            for lid, rank in ranks.items():
                place = self.lists.places[lid]
                agrees = {PLACES_AGREE: True, PLACES_DISAGREE: False}.get(self.places_reader.compare(
                    {'place_id': lid, 'place_text': ''}, {'place_id': '', 'place_text': ', '.join(parts[n:])}))
                inside = place_within_chain(self.conn, lid)
                rows.append((0 if agrees else 1 if agrees is None else 2, rank, place['name'] or '', {
                    'id': lid, 'name': place['name'], 'hierarchy': place['hierarchy'] or '', 'whole_name': rank[0] == 0,
                    'agrees': agrees,
                    'restricted': any(self._place_marked(p) for p in inside)}))
            rows.sort(key=lambda r: (*r[:3], r[3]['id']))
            shown = [r[3] for r in rows if best or r[1][0] == 0]
            out.update(looked_up=part, candidates=shown, more=len(rows) - len(shown),
                       show_all=f'fha find --json "{_in_quotes(part)}" --kind place --limit {max(20, len(rows))}')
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
            return all(named & {*w['followed'], *w['also']} for w in own)
        return any(named & {*w['followed'], *w['also']} for w in own)

    def _known(self, record: dict, own: list[dict]) -> list[dict]:
        """The names somebody may be meant by. A couple counts only whole: a
        man's other wedding that year is not this one."""
        known = [w for w in own if w['followed']]
        return [] if record['kind'] in _COUPLE and len(known) < len(own) else known

    def _dated_otherwise(self, own: list[dict]) -> list[dict]:
        """Those of the name whose own birth or death is on file under another
        date, the nearest first, whoever else fits."""
        entries = {e['id']: e for w in own for group in ('carry', 'by_marriage', 'alike') for e in w[group]
                   if e['another_date']}
        return sorted(entries.values(), key=lambda e: e['another_date']['years_off'])

    def said(self, record: dict, own: list[dict]) -> tuple[list[dict], list[dict]]:
        """(the claims about the same kind of fact, the rejected and superseded
        ones). They are those of everyone who has the name and fits, and of
        whoever has a birth or a death on file under another date. When some have the
        name, those who only sound alike or married into it count with what can be
        this very event, and with a birth, baptism, death or burial near its date:
        a burial tells of the death. `same_event` is set on a claim that can be."""
        new = edtf_bounds(record['date']) if record['date'] else None
        followed = dict.fromkeys(p for w in own for p in w['followed'])
        also = dict.fromkeys(p for w in own for p in w['also'] if p not in followed)
        otherwise = dict.fromkeys(e['id'] for e in self._dated_otherwise(own))
        found: dict[str, dict] = {}
        left_out: dict[str, dict] = {}
        for pid in dict.fromkeys([*followed, *also, *otherwise]):
            for c in self.claims_of(pid) + self.left_out_of(pid):
                about, near = self._same_fact(pid, c, record)
                may_be = pid not in otherwise and self._may_be_it(c, record, near) and self._together(c, own)
                near_it = (record['kind'] in _ONCE and new and not c['negated']
                           and _years_off(_bounds(c), new) <= _NEAR_YEARS)
                if not about or (pid in also and not (may_be or near_it)):
                    continue
                into = left_out if c['status'] in _LEFT_OUT else found
                item = into.setdefault(c['id'], {**c, 'about': [], 'same_event': False,
                                                 'restricted': self.claim_restricted(c),
                                                 'copies': self.lists.one_record_with(c['source_id'])})
                item['about'].append(pid)
                item['same_event'] = item['same_event'] or may_be
        return sorted(found.values(), key=lambda c: (
            not c['same_event'], _years_off(_bounds(c), new) if new else 0, c['date_min'] or '', c['id'])), [
            left_out[cid] for cid in sorted(left_out)]

    def clashes(self, record: dict, who: list[dict], said: list[dict], place: dict | None) -> list[dict]:
        """What cannot be true together with this record: a claim about the same
        fact with another date or place (`_lib.fact_rules_out`, the test of `fha
        compare`), a birth or a death of somebody of the name under another date,
        and everyone of the name when nobody could have been there."""
        out = []
        own = [w for w in who if w['part'] == 'own']
        lo, hi = edtf_bounds(record['date'] or None)
        for c in said if record['kind'] in VITAL_TYPES | {'divorce'} else ():
            if c['type'] != record['kind'] or not self._together(c, own):
                continue
            couple = frozenset(spouse_parties(c['people']))
            new = {'type': record['kind'], 'couple': couple, 'date_min': lo, 'date_max': hi,
                   'place_id': (place or {}).get('place_id'), 'place_text': (place or {}).get('place_text')}
            # Beside the others about the same person, which may give its place in full.
            facts = [new, *({**s, 'couple': frozenset(spouse_parties(s['people']))} for s in said
                            if s['type'] == c['type'] and set(s['about']) & set(c['about']))]
            old = next(f for f in facts[1:] if f['id'] == c['id'])
            text = ''
            if c['negated']:
                if not claim_dates_rule_out(*_bounds(c), lo, hi):
                    text = f'a record says the {c["type"]} did not happen'
            elif fact_rules_out(self.conn, facts, self.places_reader)(new, old):
                text = f'{_VERB.get(c["type"], c["type"])} {_when(c)}{_at(c)}'
            if text:
                out.append({'person': c['about'][0], 'claims': [c['id']], 'text': text})
        dated = self._dated_otherwise(own)
        out += [{'person': e['id'], 'claims': e['another_date']['claims'], 'text': e['another_date']['text']}
                for e in dated]
        told = {e['id'] for e in dated}
        for w in who:
            near = w['carry'] or w['by_marriage']
            if near and not any(e['fits'] for e in near):
                out += [{'person': e['id'], 'claims': e['because'], 'text': e['why_not']}
                        for e in near if e['id'] not in told]
        # Naming somebody opens their record, so only those that are printed are named.
        return [{**c, 'name': self.name(c['person']) if n < SHOWN['clashes'] else ''} for n, c in enumerate(out)]

    def here(self, record: dict, own: list[dict], said: list[dict]) -> dict:
        """The same page, the records of the same event, and other records that
        name these people at that time (filed, perhaps not drafted from yet)."""
        out: dict = {'page': None, 'same_event': [], 'same_time': []}
        same = dict.fromkeys(c['source_id'] for c in said if c['same_event'])
        out['same_event'] = [s for s in map(self.source, same) if s]
        own = self._known(record, own)
        if record['date'] and own:
            lo, hi = edtf_bounds(record['date'])
            naming = [{r[0] for pid in w['followed'] for r in self.conn.execute(
                'SELECT sp.source_id FROM source_people sp JOIN sources s ON s.id = sp.source_id WHERE sp.person_id = ? '
                'AND s.date_min <= ? AND s.date_max >= ? UNION SELECT c.source_id FROM claim_persons cp '
                'JOIN claims c ON c.id = cp.claim_id JOIN sources s ON s.id = c.source_id WHERE cp.person_id = ? '
                'AND s.date_min <= ? AND s.date_max >= ?', (pid, f'{hi[:4]}-12-31', f'{lo[:4]}-01-01') * 2)}
                for w in own]
            out['same_time'] = [s for s in map(self.source, sorted(set.intersection(*naming) - same.keys())) if s]
        if record['page']:
            if self.pages is None:
                self.pages = _Pages(self.root, self.config)
            out['page'] = self.pages.look(record['page'],
                                          [s['file'] for s in out['same_event'] + out['same_time']])
            for hit in out['page']['found']:
                source = self.source(hit['source'])
                hit.update({k: source[k] for k in ('title', 'restricted', 'copies')} if source else {
                    'title': '', 'restricted': self._file_marked(hit['file']), 'copies': []})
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

    def questions(self, pids: list[str]) -> tuple[list[dict], int]:
        """(open questions about these people, how many research files were not
        read): `notes/questions.md` (read once), their own research files, and any
        other file's question that has a working answer. What still names a
        record merged into one of them is about that person."""
        if self.shared_questions is None:
            self.shared_questions = self._open_in(self.root / 'notes' / 'questions.md')
        found: dict[tuple, dict] = {}
        opened = unread = 0
        for pid in pids:
            theirs = []
            for one in (pid, *self.lists.merged.get(pid, ())):
                row = self.conn.execute("SELECT path FROM person_files WHERE person_id = ? AND kind = 'research'",
                                        (one,)).fetchone()
                if row and opened < _RESEARCH_READ:
                    opened += 1
                    theirs += self._open_in(self.root / row['path'])
                elif row:
                    unread += 1
            theirs += [q for q in self.shared_questions if pid in q['refs']]
            for q in theirs + self.lists.answers.get(pid, []):
                found.setdefault((q['question'], q['file']),
                                 {'person': pid, **{k: q[k] for k in ('question', 'id', 'file')}})
        return list(found.values()), unread

    def _open_in(self, path: Path) -> list[dict]:
        text = read_text_or_report(path) if path.exists() else None
        return [{'question': heading, 'id': q['id'],
                 'refs': {self.lists.survivors.get(r, r) for r in question_ref_ids(q['refs'])},
                 'file': _posix(path.relative_to(self.root))}
                for heading, q in parse_question_blocks(text or '').items() if question_state(q['status']) == 'open']

    # Marks.

    def marks(self, who: list[dict], here: dict, said: list[dict], clashes: list[dict], events: list[dict],
              places: list[dict]) -> list[dict]:
        """Who is living, and what is restricted, among everything the answer
        shows: `{id, name, mark, of}`. The people asked about come first, then
        whatever is restricted, then the rest; the printed answer cuts only the rest."""
        persons = self.lists.persons
        shown = {e['id']: e for w in who for group in ('carry', 'by_marriage', 'alike') for e in w[group]}
        others = {p for w in who for p in w['followed'] + w['also']} | {p for c in said for p in c['about']} | {
            c['person'] for c in clashes}
        kin = {k['id'] for e in shown.values() for group in e['family'].values() for k in group}
        out = []
        for of, pids in (('asked', shown), ('same name', sorted(others - shown.keys())),
                         ('family', sorted(kin - others - shown.keys()))):
            for pid in pids:
                name, living = shown[pid]['name'] if pid in shown else persons[pid]['name'], self.living(pid)
                if living in ('true', 'unknown'):
                    out.append({'id': pid, 'name': name, 'mark': 'living' if living == 'true' else 'may be living', 'of': of})
                if self.restricted(pid):
                    out.append({'id': pid, 'name': name, 'mark': 'restricted', 'of': of})
        out += [{'id': e['id'], 'name': e['name'], 'mark': f'"{w["asked"]}" is kept private on the record of', 'of': 'asked'}
                for w in who for e in w['carry'] if self._by_private_name(w['asked'], e)]
        # The claims named, as what is said or as why somebody does not fit, and every record behind them.
        ids = dict.fromkeys([c for clash in clashes for c in clash['claims']] + [c for e in shown.values() for c in e['because']])
        about = {c['person'] for c in clashes} | shown.keys()
        claims = {c['id']: c for c in said} | {c['id']: c for p in about for c in self.claims_of(p) if c['id'] in ids}
        out += [{'id': c['id'], 'name': _fact(c), 'mark': 'restricted', 'of': 'claim'}
                for c in claims.values() if self.claim_restricted(c)]
        records = [s for s in here['same_event'] + here['same_time'] + [self.source(c['source_id']) for c in claims.values()] if s]
        named = [n for w in who for n in w['named_in']] + (here['page'] or {}).get('found', [])
        copies = [self.source(sid) for s in records + (here['page'] or {}).get('found', []) for sid in s['copies']]
        for s in records + named + [c for c in copies if c]:
            if s['restricted']:
                out.append({'id': s['source'] or s['file'], 'name': s['title'], 'mark': 'restricted', 'of': 'source'})
        out += [{'id': e['id'], 'name': e['title'], 'mark': 'restricted', 'of': 'event'} for e in events if e['restricted']]
        out += [{'id': p['id'], 'name': p['name'], 'mark': 'restricted', 'of': 'place'} for p in places if p['restricted']]
        unique = list({(m['id'], m['mark']): m for m in reversed(out)}.values())[::-1]
        private = {m['id'] for m in unique if m['mark'] == 'restricted'}
        return sorted(unique, key=lambda m: 0 if m['of'] == 'asked' else 1 if m['id'] in private else 2)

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
        said, left_out = self.said(record, own)
        here = self.here(record, own, said)
        events = self.events(record, own, said)
        clashes = self.clashes(record, who, said, place)
        for w in who:
            w['rest'] = {}
            for group, limit in (('carry', 'people'), ('by_marriage', 'people'), ('alike', 'alike')):
                beyond = w[group][SHOWN[limit]:]
                # A birth or a death near the date is shown too. Of a common name those can be a
                # hundred, so the nearest are, and the others come first among the rest.
                near = sorted((e for e in beyond if e.get('near') is not None), key=lambda e: e['near'])
                rest = w['rest'][group] = [e['id'] for e in near[SHOWN['near']:]
                                           + [e for e in beyond if e.get('near') is None]]
                cut = set(rest)
                w[f'more_{group}'] = len(rest)
                if group == 'alike':
                    w['more_alike'] += w.pop('alike_misfits')
                    w['more_near'] = len(near[SHOWN['near']:])
                w[group] = [{**e, **self.card(e['id'])} for e in w[group] if e['id'] not in cut]
        shown = [e['id'] for w in who for group in ('carry', 'by_marriage', 'alike') for e in w[group]]
        followed = list(dict.fromkeys(p for w in who for p in w['followed']))
        questions, unread = self.questions(followed or list(dict.fromkeys(shown)))
        marks = self.marks(who, here, said, clashes, events, (where or {}).get('candidates', []))
        for w in who:
            for e in w['carry']:
                del e['held']
            for e in w['alike']:
                del e['near']
        keep = ('id', 'type', 'date_edtf', 'place_id', 'place_text', 'value', 'status', 'source_id', 'about', 'same_event',
                'restricted', 'copies')
        return {'asked': record, 'here': here, 'who': who, 'where': where,
                'said': [{**{k: c[k] for k in keep}, 'negated': bool(c['negated'])} for c in said],
                'left_out': [{k: c[k] for k in ('id', 'type', 'status', 'source_id', 'about', 'restricted')} for c in left_out],
                'events': events, 'clashes': clashes, 'marks': marks, 'open': questions, 'research_not_read': unread}


def run_brief(archive_root: Path, fha_config: dict, records: list[dict]) -> Result:
    """The brief for each record, in the order given: `data` is `{'as_of',
    'index_behind', 'index_note', 'records': [...]}`. Exit 0, or 3 when there is no index to read (the
    message is already printed, as for `fha find --json`)."""
    behind: list[str] = []
    conn = None
    try:
        conn = open_index_db(archive_root, _TABLES, behind=behind)
        if conn is None:
            return Result(ok=False, exit_code=EXIT_FAILURE)
        as_of = datetime.datetime.fromtimestamp((archive_root / '.cache' / 'index.sqlite').stat().st_mtime)
        brief = _Brief(conn, archive_root, fha_config)
        answers = [brief.answer(r) for r in records]
    except sqlite3.DatabaseError:
        return Result(ok=False, exit_code=EXIT_FAILURE).add(
            'error', 'The search index is damaged, in use or out of date, and cannot be read. Run `fha index` to '
                     'rebuild it, then ask again.', next_step='fha index')
    finally:
        if conn is not None:
            conn.close()
    return Result(data={'as_of': as_of.strftime('%Y-%m-%d %H:%M'), 'index_behind': bool(behind),
                        'index_note': ' '.join(behind), 'records': answers})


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


def _ids(ids: list[str]) -> str:
    """Two ids, and the number of the others."""
    return ', '.join(ids[:2]) + (f' and {len(ids) - 2} more' if ids[2:] else '')


def _more(n: int, what: str = '') -> list[str]:
    return [f'and {n} more{what}, listed by --json'] if n > 0 else []


def _person_line(e: dict, place: str) -> str:
    """`p-… Thomas Edward Hartley (part of the name), born about 1840, son of …, in Fairview 1880`."""
    how = '; '.join(filter(None, ('' if e['sure'] else e['match'], e['written'] and f'also written {e["written"]}')))
    parts = [f'{e["id"]} {e["name"]}' + (f' ({how})' if how else '')]
    if e['another_date']:
        return f'{parts[0]}, {e["another_date"]["text"]}'      # its claims stand under Clashes
    if e['years']:
        parts.append(e['years'])
    if not e['fits']:       # why not is enough about somebody the record cannot mean
        return ', '.join(parts) + f'. Does not fit: {e["why_not"]}' + (f' ({_ids(e["because"])})' if e['because'] else '')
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
    """The people one name may be. "=" is said only of somebody of that very
    name with dates that agree, when nobody else who goes by it fits
    (`_Brief.people`); of anyone else, "may be" and how the name matched."""
    lines, asked = [], w['asked']
    if not w['carry']:
        lines.append(f'{asked}: nobody of that name')
    elif not w['carry'][0]['fits']:
        lines.append(f'{asked}: nobody of that name fits')
    named = [f'  named in {n["source"] or n["file"]}' + (f' {_cut(n["title"], 60)}' if n['title'] else '')
             + (f' as "{n["name"]}"' if _words(n['name']) != _words(asked) else '')
             + (' (tied to none of them)' if w['carry'] else ' (no person on file)') for n in w['named_in']]
    fitting = 0
    for group in ('carry', 'by_marriage', 'alike'):
        for e in w[group]:
            if e['fits']:
                word = '  or' if fitting else f'{asked} =' if e['sure'] else '  may be' if lines else f'{asked} may be'
                fitting += 1
            else:
                word = '  under another date:' if e['another_date'] else '  not'
            lines.append(f'{word} {_person_line(e, place)}')
        if group == 'carry':
            if w['more_carry']:
                lines.append(f'  and {w["more_carry"]} more of that name: {w["show_all"]["carry"]}')
            lines += named[:SHOWN['here']] + [f'  {m}' for m in _more(len(named) - SHOWN['here'], ' that name them')]
        elif group == 'by_marriage':
            lines += [f'  {m}' for m in _more(w['more_by_marriage'], ' by marriage')]
    if w['cannot_compare']:
        lines.append(f'  sounds not compared: {w["cannot_compare"]}')
    if w['more_alike']:
        lines.append(f'  and {w["more_alike"]} more who sound alike'
                     + ('' if w['alike'] else ' but do not fit')
                     + (f', {w["more_near"]} of them with a birth or a death within {_NEAR_YEARS} years of that date'
                        if w['more_near'] else '') + f': {w["show_all"]["alike"]}')
    return lines


def _copies(item: dict) -> str:
    """Two copies of one record are one piece of evidence (SPEC §8.5)."""
    return f', one record with {" and ".join(item["copies"])}' if item['copies'] else ''


def _here_lines(answer: dict) -> list[str]:
    here, kind, lines = answer['here'], answer['asked']['kind'], []
    page = here['page']
    if page is None:
        lines.append('this page: not asked')
    elif page['found']:
        lines += [f'THIS PAGE: {h["source"] or "waiting in the inbox"} {h["title"]} ({h["file"]}), {_cut(h["address"])}'
                  + _copies(h) for h in page['found'][:SHOWN['here']]] + _more(len(page['found']) - SHOWN['here'])
    elif page['not_looked']:
        lines.append(f'this page: not found, but {page["not_looked"]} records were not looked at. '
                     f'{page["show_all"]} reads them all')
    else:
        lines.append('this page: no')
    told: set[str] = set()
    for word, group in ((f'may be the same {kind}', here['same_event']), ('of them, that year', here['same_time'])):
        records = []        # a record filed in two copies is told once
        for s in group:
            if s['source'] not in told:
                told |= {s['source'], *s['copies']}
                records.append(s)
        lines += [f'{word}: {s["source"]} {_cut(s["title"], 70)}' + (f', {humanize_edtf(s["date"])}' if s['date'] else '')
                  + _copies(s) for s in records[:SHOWN['here']]] + _more(len(records) - SHOWN['here'])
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
    if all(p['agrees'] is False for p in where['candidates']):
        lines = [f'{where["asked"]}: not on the list of places']
    for n, p in enumerate(where['candidates'][:SHOWN['places']]):
        word = '  another place of that name:' if p['agrees'] is False else '  or' if n else (
            f'{where["looked_up"]}: only as part of a name:' if not p['whole_name']
            else f'{where["looked_up"]} {"=" if p["agrees"] else "may be"}')
        lines.append(f'{word} {p["id"]} {p["hierarchy"] or p["name"]}')
    more = where['more'] + max(0, len(where['candidates']) - SHOWN['places'])
    if more:
        lines.append(f'  and {more} more with it in the name: {where["show_all"]}')
    return lines


def _said_rest(claims: list[dict], kind: str) -> str:
    """Where to read the claims that were cut: `fha compare` when at most two
    of its tables hold them all, else the same question with --json."""
    # With no kind asked a claim may only name somebody, and no table lists that.
    tables = {(c['about'][0], compare._fact_of_type(c['type'])) for c in claims}
    if kind in ('', 'event', 'note') or len(tables) > 2:
        return ', listed by --json'
    return ': ' + ' and '.join(f'fha compare {pid} --fact {fact}' for pid, fact in sorted(tables))


def _said_lines(answer: dict) -> list[str]:
    said, kind = answer['said'], answer['asked']['kind']
    several = len({p for c in said for p in c['about']} | {p for w in answer['who'] for p in w['followed']}) > len(answer['who'])
    lines = [f'{"NOT " if c["negated"] else ""}{_fact(c)}: {c["id"]}, {c["status"]}, '
             f'{c["source_id"]}{_copies(c)}' + (', restricted' if c['restricted'] else '')
             + (f', about {" and ".join(c["about"])}' if several else '') for c in said[:SHOWN['said']]]
    rest = said[SHOWN['said']:]
    if rest:
        lines.append(f'and {len(rest)} more{_said_rest(rest, kind)}')
    lines += [f'event {e["id"]} {e["title"]}, {humanize_edtf(e["date_edtf"])}: add the new record to it'
              for e in answer['events'][:SHOWN['here']]]
    lines += _more(len(answer['events']) - SHOWN['here'], ' events')
    lines = lines or ['nothing']
    counts = [(status, sum(c['status'] == status for c in answer['left_out'])) for status in _LEFT_OUT]
    if answer['left_out']:
        lines.append('left out: ' + ', '.join(f'{n} {status}' for status, n in counts if n) + ', listed by --json')
    return lines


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
    clashes = [f'{c["name"]}: {c["text"]} ({", ".join(filter(None, [c["person"], _ids(c["claims"])]))})'
               for c in answer['clashes']]
    _print_section('Clashes', _some(clashes, 'clashes') or ['none'])
    _print_section('Marks', _mark_lines(answer['marks']) or ['nobody living, nothing restricted'])
    unread = answer['research_not_read']
    _print_section('Open', (_some([f'{q["question"]} ({q["id"] or q["file"]}, about {q["person"]})'
                                   for q in answer['open']], 'open') or ['no question written down'])
                   + ([f'research files read for {_RESEARCH_READ} of {_RESEARCH_READ + unread}'] if unread else []))


def _mark_lines(marks: list[dict]) -> list[str]:
    """One line for each person or thing. The people asked about and whatever is
    restricted are never cut; only the living around them are."""
    grouped: dict[tuple, list[dict]] = {}
    for m in marks:         # living and restricted go on one line, a private name on its own
        grouped.setdefault((m['id'], 'kept private' in m['mark']), []).append(m)
    lines, rest = [], []
    for group in grouped.values():
        first = group[0]
        into = lines if first['of'] == 'asked' or any(m['mark'] == 'restricted' for m in group) else rest
        into.append(f'{", ".join(m["mark"] for m in group)}: {first["id"]} {_cut(first["name"], 70)}'.rstrip())
    return lines + _some(rest, 'people')


def _some(lines: list[str], limit: str) -> list[str]:
    n = SHOWN[limit]
    return lines[:n] + _more(len(lines) - n)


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
    _print_section('As of', [f'index {result.data["as_of"]}'
                             + (f'. {result.data["index_note"]}' if result.data['index_behind'] else '')])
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
