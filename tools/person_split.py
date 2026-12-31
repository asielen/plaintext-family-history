"""
person_split.py - `fha person split`: take one record that holds two people apart.

A father and a son of one name end up in one record more often than any other
mistake in a big archive, and taking them apart by hand is dozens of small
edits in as many files. The person who knows them says which records or facts
belong to the second one. This works out everything that follows from that and
shows it, so he can see whether the two lives come out right.

It is the plan only: nothing is written, and `--apply` is refused.

ARCHITECTURE
------------
`run_split` is the engine (it returns a `_lib.Result` and prints nothing) and
`render` turns its data into the page he reads. `tools/person.py` holds the
command line and loads this file only when `fha person split` runs.

The index says which files the plan touches, and only those are opened, so a
split of three facts costs the same in an archive of 100 records and of
100,000. That is why an index older than the records is refused: a fact it has
not seen would be missing from the plan with no sign of it. The moved facts are
relinked in memory by the code `fha confirm merge` writes with
(`_lib.relink_claims_in_source`), and the family ties by the code `fha claim`
corrects them with (`_lib.plan_relationship_changes`), so a record that could
not be changed is refused here.

The two lives, set side by side as they would be, and the dates in them that no
one person can have, come from the index alone (`_Lives`). The date rules are
the ones `fha lint` and `fha compare` go by, asked three times: of the record as
it is now, and of each life as divided.

What decides who gets what: a fact he chose moves, whatever its status. A
record's header and an event's lists follow when no fact about the first person
is left there, else the second person joins and the rest is listed. What he
typed himself (a tie, an estimate, a life story, a photo's mark) stays, and is
listed for him to go through.

CODE MAP
--------
  NEW_PERSON / _Refused          - the stand-in id of a record not made yet; a refusal
  run_split                      - check what he typed, then `_Split.plan`; Result
  _ids                           - the ids he typed, or the mistyped one
  _any_of                        - finds any of some ids in a line
  _Names                         - what a name means, from the index, through merges
  _Split                         - one split being worked out
    who / person                 - somebody's name in a sentence; one person of the two
    choose / _one_source         - the facts that move
    _refuse_shared / _refuse_living - the refusals that need the facts
    read_records                 - relink each record in memory; follow or join
    twins                        - facts the receiver has from the same record
    events / ties / living       - what else follows
    _typed_ties / _ties_elsewhere / _removable / _tie_commands / links / own_fields / notes / photos - what stays, for him to look at
    names                        - bare [[Name]] links, when both have the name
    look_first                   - what he should see before the rest
  _Lives                         - both lives as divided, from the index
    lives / fact / estimate      - each one's facts in the order of their dates; one fact; a
                                   birth or death typed on a person's own record
    dates / _clashes             - the facts no one life can hold, by the shared date rules
  _header_fields                 - where a source's header and household name a person
  _lines_with                    - the line numbers of a field that name a person
  _writing / _lines_of_other_facts - the parts of a file that are his own words
  _fill_in                       - put the words for the new id over the stand-in
  _said / _fact_line / _short_fact - a fact's words, wherever its id is printed
  _org                           - the organization a fact names, to compare
  _telling_words                 - the words that show a summary or a tag is about a fact
  render / _render_*             - the page, one function per part, in order
"""

from __future__ import annotations

import contextlib
import re
import sqlite3
import textwrap
from collections.abc import Iterable, Iterator
from pathlib import Path

from _lib import (
    COLUMN_LABEL_WIDTH,
    COLUMN_WIDTH,
    DEATH_CLAIM_TYPES,
    EXIT_ERRORS,
    EXIT_WARNINGS,
    JOINED_LIFE_WORDS,
    KIN_CLAIM_TYPES,
    MERGE_NOTE_FIELD,
    SOURCE_PERSON_ENTRY_LISTS,
    SOURCE_PERSON_ID_LISTS,
    SOURCE_PERSON_SCALARS,
    VITAL_SUBJECT_ROLES,
    AliasLookup,
    ClaimEditRefused,
    Result,
    accepted_claims_naming,
    claim_dates_rule_out,
    claim_death_reading,
    claim_is_own_vital,
    claim_owed_relationship_entries,
    claim_place_shown,
    claim_role_pairs,
    claims_in_text,
    column_cell,
    column_lines,
    edtf_bounds,
    extract_wikilinks,
    family_problems,
    fmt_id_display,
    frontmatter_fence_span,
    generated_region_line_mask,
    humanize_edtf,
    id_type_of,
    index_merge_survivors,
    index_pending_note,
    is_merged_meta,
    is_placeholder_name,
    is_valid_edtf,
    is_valid_id,
    link_field_refs,
    link_writer,
    load_not_same_person,
    merged_source_holder,
    name_items,
    normalize_id,
    normalize_living,
    one_person_problems,
    open_index_quietly,
    open_photo_catalog,
    parse_frontmatter_strict,
    person_name_key,
    person_other_name_entries,
    plan_relationship_changes,
    plausibility_input_from_claims,
    read_event,
    read_household,
    read_text_exact,
    records_to_get_path,
    relationship_entry_claim_ids,
    relationship_entry_hypothesis,
    relationship_entry_is_guess,
    relationship_entry_nature,
    relationship_entry_proofs,
    relationship_entry_target,
    relationship_plan_lines,
    relink_claims_in_source,
    resolve_typed_ref,
    result_fail,
    shell_quote,
    vital_dates_apart,
    vital_subjects,
    # How `fha compare` and the possible-duplicate list read the index's facts
    # for the date rules, so that a split and a comparison never disagree.
    _claim_year,
    _duplicate_claim_dicts,
    _own_vital_claims,
)

# The second person has no id until their record is made. The links are worked
# out with this one, which nobody has, and `_fill_in` writes words over it.
NEW_PERSON = 'p-0000000000'
_NEW_WORDS = '<new id>'

_INDEX_TABLES = ('persons', 'sources', 'claims', 'claim_persons', 'claim_role_people', 'claim_links',
                 'source_files', 'source_people', 'events', 'event_people', 'event_sources',
                 'event_claims', 'citations', 'aliases', 'names_in_sources', 'names_in_links',
                 'person_files', 'places', 'relationships', 'hypotheses', 'notes_fts')

# Two facts of these kinds from one record are one fact when the date and the
# place agree, however each is worded. Others have to be worded alike too. With
# neither a date nor a place, nothing shows that two facts are one.
_WORDING_FREE = frozenset(VITAL_SUBJECT_ROLES) | {'residence', 'census'}

# The facts a life is read from, as `fha compare` counts them: a rejected or
# superseded one says nothing about anybody.
_LIFE_STATUSES = ('accepted', 'suggested', 'disputed')
# What no one life can hold, in words. The rest of the kinds are in JOINED_LIFE_WORDS.
_CLASH_WORDS = {kind: words for kind, (_topic, words) in JOINED_LIFE_WORDS.items()} | {
    'own-ancestor': 'One person would be their own ancestor.',
    'two-births': 'The records give two births that do not agree.',
    'two-deaths': 'The records give two deaths that do not agree.'}
_PART_WORDS = {'moves': 'moves', 'stays': 'stays', 'theirs': 'there already', None: "a relative's"}

_RELATE_FLAGS = ('parent', 'child', 'sibling', 'spouse')
_OTHER_SIDE = {'parent': 'child', 'child': 'parent'}      # the rest read the same both ways

_OWN_FIELDS = ('birth', 'birth_place', 'death', 'death_place', 'profile_photo', 'external_ids',
               'external_duplicates')
_FIELD_WORDS = {'birth': 'your estimate of the birth', 'birth_place': 'your estimate of the birthplace',
                'death': 'your estimate of the death', 'death_place': 'your estimate of the place of death',
                'profile_photo': 'the portrait', 'external_ids': 'pages on other sites',
                'external_duplicates': 'second pages on other sites', 'name_variants': 'another name',
                'name_at_birth': 'the name at birth', 'married_name': 'the married name',
                'also_known_as': 'a nickname or other spelling', 'summary': 'your summary', 'tags': 'a tag',
                'face_tags': 'a name on faces in photos'}
# Words of four letters or more that say nothing about which fact a summary means.
_COMMON_WORDS = frozenset('about after also before born came child children county daughter died family father from '
                          'have household into lived married mother named near person record state that their '
                          'there they this three were when where which while wife with year'.split())
_LIST_WORDS = {'people': 'the list of people', 'named_as': 'the name as the record writes it',
               'speakers': 'the speakers', 'quotes': 'a quote', 'tested_person': 'whose DNA was tested',
               'household': 'the household row', 'subjects': 'the people it is about'}

# The fields whose text is his own and may link somebody the tools do not move.
_SAYING_KEYS = frozenset({'title', 'display_title', 'display_note', 'value', 'as_written', 'notes', 'citation',
                          'summary', 'note', 'text', 'author', 'series', 'provenance', 'needs_info_reason',
                          'place_text', 'value_org'})
# The fields of a record and of an event that pass to the second person when it follows.
_PASSING_KEYS = frozenset({'people', 'person', 'speakers', 'speaker',
                           'tested_person', 'named_as', 'quotes', 'subjects'})
# How an entry of each list begins. Elsewhere a question is the one entry there is.
_QUESTION_RE = re.compile(r'^#{2,6}\s+Q:')
_ENTRY_STARTS = {'notes/questions.md': re.compile(r'^##\s'), 'notes/research-log.md': re.compile(r'^-\s'),
                 'notes/records-to-get.md': re.compile(r'^(?:[-*+]|\d+[.)])\s')}

_SHOWN_PHOTOS = 10
_HEADING_RE = re.compile(r'^#{1,6}\s+(.*?)\s*$')
_KEY_RE = re.compile(r'^\s*(?:-\s+)?["\']?([A-Za-z_][\w-]*)["\']?\s*:(?:\s|$)')
_REMOVE_RE = re.compile(r'person relate (p-[0-9a-z]{10}) --remove (p-[0-9a-z]{10})', re.I)
_CLAIM_WORDS_RE = re.compile(r'\bclaim (c-[0-9a-z]{10})\b', re.I)
# The fields whose text is words, so a name there names nobody in particular.
_WORD_KEYS = frozenset({'title', 'display_title', 'display_note', 'value', 'as_written', 'notes', 'citation',
                        'name', 'aliases', 'summary', 'note', 'text', 'answers', 'id', 'repository'})


class _Refused(Exception):
    """The split cannot be planned, with the plain reason and what to do."""

    def __init__(self, status: str, message: str, exit_code: int | None = None) -> None:
        super().__init__(message)
        self.status, self.message, self.exit_code = status, message, exit_code


def _mistyped(message: str) -> _Refused:
    return _Refused('mistyped', message, EXIT_ERRORS)


def _ids(typed: Iterable[str], kind: str, flag: str) -> list[str]:
    """The ids given to one flag, each once. One of another kind, or that is no
    id at all, is a slip of the pen, not a record that is missing."""
    out: list[str] = []
    for word in typed:
        rid = normalize_id(str(word).strip().strip('[]'))
        if not is_valid_id(rid) or id_type_of(rid) != kind:
            raise _mistyped(f'{word!r} after {flag} is not the id of a {_KIND_WORDS[kind]}. '
                            f'Those look like {kind.lower()}-2b3c4d5e6f.')
        if rid not in out:
            out.append(rid)
    return out


_KIND_WORDS = {'P': 'person', 'S': 'record', 'C': 'fact'}


def _any_of(ids: Iterable[str]) -> re.Pattern:
    """What finds any of these ids in a line, whole."""
    return re.compile(r'(?<![0-9a-z-])(?:' + '|'.join(map(re.escape, ids)) + r')(?![0-9a-z])', re.I)


class _Names(AliasLookup):
    """What a name or an id in a record means, read through any merge, asked of
    the index one name at a time (`_lib.SurvivorAliasMap` holds them all)."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        super().__init__(conn, ('P', 'L'))
        self.survivors = index_merge_survivors(conn)


def run_split(
    archive_root: str | Path, pid: str, *, as_name: str | None = None, to: str | None = None,
    reason: str = '', sources: Iterable[str] = (), claims: Iterable[str] = (),
    confirm_deceased: bool = False, photos: bool = False, apply: bool = False,
) -> Result:
    """Work out what taking a second person out of `pid`'s record would change.

    The second person is new (`as_name`) or has a record (`to`). `claims` are
    the facts that are theirs, and `sources` the records in which every fact
    about `pid` is. Nothing is written. Exit code 0 when there is nothing for
    him to go through, 1 when there is, 2 for a mistyped command, 3 when the
    split cannot be done as asked. `data` is the whole plan."""
    result = Result()
    archive_root = Path(archive_root)
    conn = None
    try:
        if apply:
            raise _Refused('refused', 'This version of the tools shows the plan of a split and does not carry '
                                      'it out yet. Run the same command without --apply to see the plan.')
        if (as_name is None) == (to is None):
            raise _Refused('refused', 'Say who the second person is, in one of two ways: --as "Their Name" makes '
                                      'a new record, and --to <p-id> uses the record they have already.')
        first, = _ids([pid], 'P', 'fha person split')
        second = _ids([to], 'P', '--to')[0] if to is not None else NEW_PERSON
        chosen, records = _ids(claims, 'C', '--claims'), _ids(sources, 'S', '--sources')
        as_name = None if as_name is None else ' '.join(as_name.split())
        if as_name is not None and is_placeholder_name(as_name):
            raise _mistyped('--as needs the name of the second person, for example --as "Mary Cole".')
        if not str(reason or '').strip():
            raise _mistyped('--reason needs a few words on why these are two people. They go on both records.')
        if not chosen and not records:
            raise _mistyped('Say what belongs to the second person: --claims with the ids of facts, --sources with '
                            'the ids of records, or both.')
        if first == second:
            raise _Refused('refused', f'{fmt_id_display(first)} is the same person on both sides. Give the id of '
                                      'the other person after --to, or use --as "Their Name" for a new record.')
        conn, current = open_index_quietly(archive_root, _INDEX_TABLES)
        if conn is None or not current:
            raise _Refused('stale-index', ('There is no index of this archive yet'
                                           if conn is None else 'The index is older than the records')
                           + ', so the plan could miss a fact. Run `fha index`, then the same command again.')
        split = _Split(archive_root, conn, first, second, as_name, confirm_deceased, photos)
        result.data = {'status': 'planned', **split.plan(chosen, records), 'reason': reason.strip()}
    except _Refused as no:
        return result_fail(result, no.status, no.message,
                           **({'exit_code': no.exit_code} if no.exit_code else {}))
    finally:
        if conn is not None:
            conn.close()
    result.data = _fill_in(result.data)
    if _to_check(result.data):
        result.exit_code = EXIT_WARNINGS
    return result


def _to_check(data: dict) -> bool:
    """Whether the plan has anything he should go through himself."""
    moves, stays, names = data['moves'], data['stays'], data['names'] or {}
    return bool(data['look_first'] or data['dates']['first'] or data['dates']['second']
                or any(stays[k] for k in ('ties', 'links', 'own_fields', 'notes', 'events', 'photos'))
                or any(r['stay_facts'] or r['stay_fields'] for r in moves['records'] + moves['events'])
                or any(f.get('twin') for f in moves['facts']) or any(t['check'] for t in moves['ties'])
                or names.get('prose') or names.get('unclear'))


def _fill_in(value):
    """`value` with words in place of the stand-in id, all the way down."""
    if isinstance(value, dict):
        return {k: _fill_in(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_fill_in(v) for v in value]
    return value.replace(NEW_PERSON, _NEW_WORDS) if isinstance(value, str) else value


def _plain_name(text: object) -> str:
    """A name the way the index keeps it: small letters, single spaces."""
    return ' '.join(str(text or '').lower().split())


def _said(row: dict) -> dict:
    """What to print of one fact beside its id, from its row in the index."""
    return {'id': row['id'], 'type': row['type'], 'value': row['value'], 'date': row['date_edtf'],
            'status': row['status'], 'organization': row['value_org']}


def _org(row: dict) -> str:
    """The lodge, regiment or employer a fact names (SPEC §8.4), to compare."""
    return person_name_key(row['value_org'] or '')


def _telling_words(*texts: object) -> set[str]:
    """The years and longer words of some texts, small, without a plural s."""
    words = re.findall(r'[^\W_]{4,}', ' '.join(str(t) for t in texts if t).lower())
    return {w.removesuffix('s') for w in words if w not in _COMMON_WORDS}


class _Split:
    """One split being worked out: the two people, the facts that move, and the
    text of each record as it would read."""

    def __init__(self, root: Path, conn: sqlite3.Connection, first: str, second: str,
                 as_name: str | None, confirm_deceased: bool, photos: bool) -> None:
        self.root, self.conn = root, conn
        self.first, self.second, self.new = first, second, as_name is not None
        self.confirm_deceased, self.with_photos = confirm_deceased, photos
        self.names_mean = _Names(conn)
        self.people: dict[str, tuple[Path, dict]] = {first: self._read_person(first, '')}
        self.people[second] = ((root / 'people' / 'stubs' / f'{NEW_PERSON}.md',
                                {'id': NEW_PERSON, 'name': as_name, 'relationships': []})
                               if self.new else self._read_person(second, ' after --to'))
        self.label = {first: self._name(first), second: self._name(second)}
        if person_name_key(self.label[first]) == person_name_key(self.label[second]):
            self.label[second] = (f'the new {self.label[second]}' if self.new else
                                  f'{self.label[second]} [{fmt_id_display(second)}]')
            self.label[first] = f'{self.label[first]} [{fmt_id_display(first)}]'
        # A record merged into the first person's still has its id in what was written before.
        self.ids = [first, *sorted(gone for gone, kept in self.names_mean.survivors.items() if kept == first)]
        self.token = _any_of(self.ids)
        self.answers: set[str] | None = None     # read when a guess names one
        self.tie_edits: dict[Path, dict] = {}    # the records whose ties the moved facts change
        self.then: dict[str, list[dict]] = {}    # person -> the ties on their record once that is done
        self.facts: dict[str, dict] = {}         # the ones that move, by id
        self.asked_for: set[str] = set()         # records given with --sources
        self.records: dict[str, dict] = {}
        self.following: set[str] = set()         # the files of the records and events that go whole
        self.texts: dict[str, str] = {}          # record id -> its text with the facts moved
        self.before: dict[str, dict] = {}        # fact id -> the claim as it is, and as it would be
        self.after: dict[str, dict] = {}

    # ── The two people ────────────────────────────────────────────────────────

    def _rows(self, sql: str, *params) -> list[dict]:
        """The rows of one question to the index, each as a dict."""
        found = self.conn.execute(sql, params)
        columns = [c[0] for c in found.description]
        return [dict(zip(columns, row)) for row in found]

    def _rel(self, stored: object) -> str:
        return str(stored).replace('\\', '/')

    def _read_person(self, pid: str, where: str) -> tuple[Path, dict]:
        """One of the two people's record, or the refusal: not here, or merged."""
        rows = self._rows('SELECT path, merged_into FROM persons WHERE id = ?', pid)
        if not rows:
            raise _Refused('not-found', f'There is no person {fmt_id_display(pid)}{where} in this archive. Run '
                                        f'`fha find "their name"` to find the id.')
        path = self.root / self._rel(rows[0]['path'])
        meta = self._meta(path)
        if is_merged_meta(meta) or rows[0]['merged_into']:
            kept = self.names_mean.survivors.get(pid) or normalize_id(str(rows[0]['merged_into'] or ''))
            raise _Refused('merged', f'{fmt_id_display(pid)} was merged into {fmt_id_display(kept)}, so its facts '
                                     f'are on that record now. Use {fmt_id_display(kept)} instead. If the merge '
                                     f'itself was wrong, `fha confirm unmerge {fmt_id_display(pid)} --dry-run` '
                                     'shows how it comes apart.')
        return path, meta

    def _text(self, path: Path) -> str:
        """A record's text, or the refusal that names the file."""
        try:
            return read_text_exact(path)
        except (OSError, UnicodeDecodeError) as why:
            raise _Refused('unreadable', f'{self._under_root(path)} could not be read ({why}), so the plan would '
                                         'be incomplete. Run `fha lint`, put that file right, then try '
                                         'again.') from None

    def _meta(self, path: Path) -> dict:
        meta = parse_frontmatter_strict(self._text(path))
        if meta is None:
            raise _Refused('unreadable', f'The top part of {self._under_root(path)} does not read, so the plan '
                                         'would be incomplete. Run `fha lint`, put that file right, then try again.')
        return meta

    def _under_root(self, path: Path) -> str:
        return path.relative_to(self.root).as_posix()

    def _name(self, pid: str) -> str:
        """Somebody's name, or their id when the record has none."""
        if pid in self.people:
            return str(self.people[pid][1].get('name') or '').strip() or fmt_id_display(pid)
        rows = self._rows('SELECT name FROM persons WHERE id = ?', pid)
        return (rows[0]['name'] if rows else '') or fmt_id_display(pid)

    def who(self, pid: str) -> str:
        """Somebody in a sentence: the two are told apart when they share a name."""
        return self.label.get(pid) or self._name(pid)

    def _now(self, pid: str) -> str:
        """Whose an id is, through a merge."""
        return self.names_mean.survivors.get(pid, pid)

    def fact(self, cid: str) -> dict:
        return _said(self.facts.get(cid) or self._rows('SELECT * FROM claims WHERE id = ?', cid)[0])

    def person(self, pid: str) -> dict:
        meta = self.people[pid][1]
        return {'id': pid, 'name': self._name(pid), 'called': self.label[pid],
                'living': normalize_living(meta.get('living')) or 'unknown'}

    # ── The facts that move ───────────────────────────────────────────────────

    def _parts(self, cid: str) -> dict[str, frozenset]:
        """{person: the parts they have} of one fact, whoever only `roles:` names too."""
        parts: dict[str, set] = {}
        for row in self._rows('SELECT person_id, role FROM claim_persons WHERE claim_id = ? UNION ALL '
                              'SELECT person_id, role FROM claim_role_people WHERE claim_id = ?', cid, cid):
            parts.setdefault(row['person_id'], set()).update(filter(None, str(row['role'] or '').split('\x1f')))
        return {pid: frozenset(roles) for pid, roles in parts.items()}

    def _facts_in(self, sid: str) -> list[dict]:
        """Every fact about the first person in one record, whatever its status."""
        return [row for row in self._rows('SELECT * FROM claims WHERE source_id = ? ORDER BY rowid', sid)
                if self.first in self._parts(row['id'])]

    def _one_source(self, sid: str) -> str:
        """The record an id means, through a merge of two records."""
        if self._rows('SELECT 1 FROM sources WHERE id = ?', sid):
            return sid
        kept = merged_source_holder(self.conn, sid)
        if kept is None:
            raise _Refused('not-found', f'There is no record {fmt_id_display(sid)} in this archive. Run '
                                        '`fha find "words from its title"` to find the id.')
        return kept

    def choose(self, claims: list[str], sources: list[str]) -> None:
        """The facts he named and the ones in the records he named."""
        for cid in claims:
            rows = self._rows('SELECT * FROM claims WHERE id = ?', cid)
            if not rows:
                raise _Refused('not-found', f'There is no fact {fmt_id_display(cid)} in this archive. Run '
                                            f'`fha find {fmt_id_display(self.first)}` to see the facts with their ids.')
            named = self._parts(cid)
            if self.first not in named:
                about = ' and '.join(self.who(p) for p in named) or 'nobody'
                raise _Refused('not-theirs', f'This is not a fact about {self.who(self.first)}: '
                                             f'{_short_fact(_said(rows[0]))}. It names {about}. Leave it out of '
                                             '--claims.')
            self.facts[cid] = rows[0]
        for sid in map(self._one_source, sources):
            here = self._facts_in(sid)
            if not here and not self._rows('SELECT 1 FROM source_people WHERE source_id = ? AND person_id = ?',
                                           sid, self.first):
                raise _Refused('not-theirs', f'The record {fmt_id_display(sid)} does not name '
                                             f'{self.who(self.first)}. Leave it out of --sources.')
            self.asked_for.add(sid)
            self.facts.update({row['id']: row for row in here})
        self._refuse_shared()

    def _refuse_shared(self) -> None:
        """A fact about both ("father and son at the fair") belongs to both."""
        shared = [cid for cid in self.facts if self.second in self._parts(cid)]
        if shared:
            one = len(shared) == 1
            raise _Refused('names-both', (
                f'{"This fact names" if one else "These facts name"} both {self.who(self.first)} and '
                f'{self.who(self.second)} already: {"; ".join(_short_fact(self.fact(c)) for c in shared)}. So {"it cannot" if one else "they cannot"} move '
                f'from one to the other. Leave {"it" if one else "them"} out by naming the other facts with --claims. '
                f'If one of the two does not belong on {"it" if one else "them"}, put that right with '
                f'`fha claim {fmt_id_display(shared[0])} --persons …` first.'))

    # ── The records they are in ───────────────────────────────────────────────

    def read_records(self) -> None:
        """Each record with a fact that moves: move it in memory, then see
        whether anything about the first person is left there."""
        for sid in dict.fromkeys([*(f['source_id'] for f in self.facts.values()), *sorted(self.asked_for)]):
            row = self._rows('SELECT title, source_type, path FROM sources WHERE id = ?', sid)[0]
            rel = self._rel(row['path'])
            text = self._text(self.root / rel)
            going = [cid for cid, f in self.facts.items() if f['source_id'] == sid]
            try:
                after, moved, _both = relink_claims_in_source(
                    text, self.first, self.second, self.names_mean, self.token, only=going)
            except ClaimEditRefused as why:
                raise _Refused('cannot-edit', f'{rel}: {why}.') from None
            missing = set(going) - {normalize_id(c) for c in moved}
            if missing:
                raise _Refused('cannot-edit', f'{rel} does not name {self.who(self.first)} on '
                                              f'{", ".join(map(fmt_id_display, sorted(missing)))} in a way the tools '
                                              'can change. Run `fha lint`, put that file right, then try again.')
            self.texts[sid] = after
            for into, words in (self.before, text), (self.after, after):
                into.update({normalize_id(str(c.get('id') or '')): c for c in claims_in_text(words) or []
                             if isinstance(c, dict)})
            meta = parse_frontmatter_strict(text) or {}
            fields = _header_fields(meta, text, self.first, self.names_mean, self.token)
            for field in fields:
                # A list of ids holds each person once, so there the first one only comes off.
                field['both'] = field['field'] in ('people', *SOURCE_PERSON_ID_LISTS) and self._names(
                    link_field_refs(meta.get(field['field'])), self.second)
            stay = [_said(f) for f in self._facts_in(sid) if f['id'] not in self.facts]
            # Whose kit it is does not follow from one match in it.
            dna = str(row['source_type'] or '').lower() == 'dna' or 'tested_person' in meta
            follows = not stay and (not dna or sid in self.asked_for)
            left = [] if follows else [f for f in fields if f['field'] != 'people']
            self.records[sid] = {'id': sid, 'title': row['title'], 'path': rel, 'follows': follows,
                                 'fields': fields if follows else left, 'stay_fields': left, 'stay_facts': stay,
                                 'dna': dna, 'already_listed': bool(self._rows(
                                     'SELECT 1 FROM source_people WHERE source_id = ? AND person_id = ?',
                                     sid, self.second))}

    def _refuse_living(self) -> None:
        """A death record on somebody marked living is either the wrong person
        or a mark nobody has changed yet. Only he knows which."""
        died = self._died()
        living = normalize_living(self.people[self.second][1].get('living'))
        if died and living == 'true' and not self.confirm_deceased:
            raise _Refused('living', f'{self.who(self.second)} is marked as living, and this fact records their '
                                     f'death: {_short_fact(self.fact(died[0]))}. If they have died, add --confirm-deceased. If not, that '
                                     'fact belongs to somebody else: leave it out.')

    def _died(self, named_only: bool = False) -> list[str]:
        """The accepted facts that would say the second person has died; with
        `named_only`, not those read so only because everybody else on them has
        another part."""
        found = []
        for cid, fact in self.facts.items():
            if fact['type'] in DEATH_CLAIM_TYPES and fact['status'] == 'accepted' and not fact['negated']:
                reading = claim_death_reading(self.after[cid], self.names_mean)
                if self.second in reading.named or (not named_only and self.second in reading.by_elimination):
                    found.append(cid)
        return found

    # ── What the receiver has already ─────────────────────────────────────────

    def twins(self) -> dict[str, dict]:
        """For each fact, the one the receiver has from the same record already."""
        if self.new:
            return {}
        out = {}
        for cid, fact in self.facts.items():
            if fact['status'] in ('rejected', 'superseded'):
                continue
            theirs = [row for row in self._rows(
                "SELECT * FROM claims WHERE source_id = ? AND type = ? AND status NOT IN ('rejected', 'superseded')",
                fact['source_id'], fact['type'])
                if row['id'] not in self.facts and self.second in self._parts(row['id'])]
            # An accepted one first: that is the one to keep.
            theirs.sort(key=lambda row: row['status'] != 'accepted')
            found = [(row, how) for row in theirs if (how := self._how_alike(fact, row))]
            if not found:
                continue
            row, how = min(found, key=lambda pair: pair[1] != 'same')
            twin = {'claim': row['id'], 'type': row['type'], 'value': row['value'], 'date': row['date_edtf'],
                    'status': row['status'], 'organization': row['value_org'], 'match': how,
                    'result': 'moves', 'command': None}
            if how == 'same' and fact['status'] == 'accepted' and row['status'] != 'accepted':
                twin['command'] = f'fha claim {fmt_id_display(row["id"])} --status superseded'
            elif how == 'same':
                twin['result'] = 'superseded'
            out[cid] = twin
        return out

    def _how_alike(self, mine: dict, theirs: dict) -> str | None:
        """'same' when the two say one thing, 'maybe' when they could, else None."""
        ours, others = self._parts(mine['id']), self._parts(theirs['id'])
        part, their_part = ours.pop(self.first), others.pop(self.second)
        if (part != their_part or bool(mine['negated']) != bool(theirs['negated'])
                or claim_dates_rule_out(mine['date_min'], mine['date_max'], theirs['date_min'], theirs['date_max'])):
            return None

        def place(row: dict) -> tuple:
            return (row['place_id'] or '', '' if row['place_id'] else person_name_key(row['place_text']))
        same = ((mine['date_edtf'] or any(place(mine)))
                and _plain_name(mine['subtype']) == _plain_name(theirs['subtype']) and ours == others
                and _org(mine) == _org(theirs) and (mine['date_edtf'] or '') == (theirs['date_edtf'] or '')
                and place(mine) == place(theirs)
                and (mine['type'] in _WORDING_FREE
                     or person_name_key(mine['value']) == person_name_key(theirs['value'])))
        return 'same' if same else 'maybe'

    # ── What else follows ─────────────────────────────────────────────────────

    def events(self) -> tuple[list[dict], list[dict]]:
        """The events a moved fact is part of, by the rule for records, and the
        others that rest on a record that goes: those are his to decide."""
        moving, look = [], []
        marks = ','.join('?' * len(self.facts))
        for row in self._rows(f'SELECT id, title, path FROM events WHERE id IN (SELECT event_id FROM event_claims '
                              f'WHERE claim_id IN ({marks})) ORDER BY id', *self.facts):
            event = read_event(self.root / self._rel(row['path']))
            stay = [self.fact(cid) for x in self._rows('SELECT claim_id FROM event_claims WHERE event_id = ? ORDER BY rowid',
                                            row['id'])
                    if (cid := x['claim_id']) not in self.facts and self.first in self._parts(cid)]
            text = self._text(event.path)
            fields = [{'field': field, 'line': line, 'text': None, 'both': self._names(refs, self.second)}
                      for field, refs in (('subjects', event.subjects), ('people', event.people))
                      if self._names(refs, self.first)
                      for line in _lines_with(text, field, self.first, self.names_mean, self.token)[:1] or [None]]
            left = [f for f in fields if f['field'] != 'people'] if stay else []
            moving.append({'id': row['id'], 'title': row['title'], 'path': self._rel(row['path']),
                           'follows': not stay, 'fields': left if stay else fields, 'stay_fields': left,
                           'stay_facts': stay, 'already_listed': bool(self._rows(
                               'SELECT 1 FROM event_people WHERE event_id = ? AND person_id = ?',
                               row['id'], self.second))})
        known = {e['id'] for e in moving}
        gone = [sid for sid, r in self.records.items() if r['follows']]
        for row in self._rows(
                'SELECT DISTINCT e.id, e.title, e.path FROM events e JOIN event_people p ON p.event_id = e.id '
                'JOIN event_sources s ON s.event_id = e.id WHERE p.person_id = ? AND COALESCE(p.derived, 0) = 0 '
                f'AND s.source_id IN ({",".join("?" * len(gone))}) ORDER BY e.id', self.first, *gone):
            if row['id'] not in known:
                look.append({**row, 'path': self._rel(row['path'])})
        return moving, look

    def _names(self, refs: Iterable[object], pid: str) -> bool:
        return any(resolve_typed_ref(ref, self.names_mean, want='P') == pid for ref in refs)

    def ties(self, twins: dict[str, dict]) -> tuple[list[dict], list[dict]]:
        """The family ties the moved facts make, as they would be written, and
        the ones he typed, which stay. A fact kept as superseded makes none: the
        one it repeats does already."""
        kin = [cid for cid, f in self.facts.items()
               if f['status'] == 'accepted' and not f['negated'] and f['type'] in KIN_CLAIM_TYPES]
        for pid in dict.fromkeys(p for cid in kin for p in self._parts(cid)):
            if pid not in self.people:
                rows = self._rows('SELECT path FROM persons WHERE id = ?', pid)
                if rows:
                    path = self.root / self._rel(rows[0]['path'])
                    self.people[pid] = (path, self._meta(path))
        self._read_relatives()
        people = dict(self.people)
        path, meta = people[self.second]
        # Only their own entries are matched word for word, and nobody has one
        # naming the second person for these facts yet, so the label is safe.
        people[self.second] = path, {**meta, 'name': self.label[self.second]}
        plan = plan_relationship_changes(
            [(self.before[cid], None if twins.get(cid, {}).get('result') == 'superseded' else self.after[cid])
             for cid in kin],
            people, self.names_mean, naming=lambda pairs, also: accepted_claims_naming(self.root, pairs, self.names_mean, also=also),
            claim_sources={cid: self.facts[cid]['source_id'] for cid in kin}, links=link_writer(self.root),
            read_text=lambda p: ('---\nid: x\nrelationships: []\n---\n' if p == people[NEW_PERSON][0]
                                 else read_text_exact(p)) if self.new else read_text_exact(p))
        shown = {pid: (p, {**m, 'name': self.label.get(pid) or m.get('name')}) for pid, (p, m) in people.items()}
        self.tie_edits = plan['edits']
        self.then = {pid: self._entries((parse_frontmatter_strict(plan['edits'][p]['after']) or {})
                                        if p in plan['edits'] else m) for pid, (p, m) in self.people.items()}
        moves = []
        for level, text, p in relationship_plan_lines(plan, shown, dry_run=True):
            pair = [normalize_id(x) for x in _REMOVE_RE.findall(text) for x in x]
            if pair and len({key for _on, _entry, key in self._removable(*pair)}) > 1:
                text = (f'If that would be wrong, take it out by hand. There are other ties between {self.who(pair[0])} '
                        f'and {self.who(pair[1])}, and the command that removes a tie would take them all.')
            if '--fix-reciprocal' in text:
                text += ' It does so in the whole archive, for every tie that is on one record only.'
            by = {normalize_id(c) for c in _CLAIM_WORDS_RE.findall(text)}
            moves.append({'text': text, 'path': self._under_root(p) if p else None,
                          # One left with nothing behind it is his to take off or to keep.
                          'check': level == 'warning' or 'would still list' in text,
                          'fact': self.fact(by.pop()) if len(by) == 1 else None})
        own = self._typed_ties()
        return moves, own + self._ties_elsewhere()

    def _typed_ties(self) -> list[dict]:
        """The ties no fact makes: a guess, or an entry with nothing behind it."""
        out = []
        for entry, other, kind in self._unproven(self.first):
            if other and self._proven(entry, self.first, kind, other):
                continue
            name = self.who(other) if other else ' '.join(link_field_refs(entry.get('to'))) or 'somebody'
            out.append({'person': other, 'name': name, 'type': kind, 'on': self.first,
                        'guess': relationship_entry_is_guess(entry), **(
                            self._tie_commands(entry, (self.second, kind, other), (self.first, other))
                            if other and other != self.second else {'commands': [], 'by_hand': []})})
        return out

    def _read_relatives(self) -> None:
        """The record of everybody whose own names the first person."""
        for row in self._rows(f"SELECT DISTINCT p.id, p.path FROM citations c JOIN persons p ON p.path = c.path WHERE "
                              f"c.token IN ({','.join('?' * len(self.ids))}) AND COALESCE(p.merged_into, '') = '' "
                              'ORDER BY p.id', *self.ids):
            if row['id'] not in self.people:
                path = self.root / self._rel(row['path'])
                self.people[row['id']] = (path, self._meta(path))

    def _ties_elsewhere(self) -> list[dict]:
        """The same on everybody else's record, where a tie to the first person
        may be written that is not on his own. Left there after the fact behind
        it has moved, it would give a child two fathers. One that is on his own
        record as well is listed there, and dealt with on both."""
        listed = {(other, _OTHER_SIDE.get(kind, kind), relationship_entry_nature(entry))
                  for entry, other, kind in self._unproven(self.first)
                  if other and not self._proven(entry, self.first, kind, other)}
        out = []
        for owner in sorted(set(self.people) - {self.first, self.second}):
            for entry, other, kind in self._unproven(owner):
                if (other != self.first or (owner, kind, relationship_entry_nature(entry)) in listed
                        or self._proven(entry, owner, kind, self.first)):
                    continue
                out.append({'person': owner, 'name': self.who(owner), 'type': kind, 'on': owner,
                            'guess': relationship_entry_is_guess(entry), **self._tie_commands(
                                entry, (owner, kind, self.second), (owner, self.first))})
        return out

    @staticmethod
    def _entries(meta: dict) -> list[dict]:
        block = meta.get('relationships')
        return [e for e in block if isinstance(e, dict)] if isinstance(block, list) else []

    def _unproven(self, pid: str) -> Iterator[tuple[dict, str | None, str]]:
        """(entry, who it names, kind) for each tie on a record that is a guess or cites no fact."""
        for entry in self._entries(self.people[pid][1]):
            if relationship_entry_is_guess(entry) or not relationship_entry_claim_ids(entry):
                yield (entry, relationship_entry_target(entry, self.names_mean),
                       str(entry.get('type') or '').strip().lower())

    def _proven(self, entry: dict, pid: str, kind: str, other: str) -> bool:
        """Whether a fact that stays makes this very tie, so that there is
        nothing to do about it. A birth does not prove a guess of adoption."""
        near = {row['claim_id'] for row in self._rows(
            'SELECT claim_id FROM relationships WHERE person_id = ? AND rel = ? AND other_id = ?', pid, kind, other)}
        return bool(near - {None, *self.facts}) and any(cid not in self.facts for cid in relationship_entry_proofs(
            entry, pid, accepted_claims_naming(self.root, [(pid, other)], self.names_mean), self.names_mean))

    def _removable(self, one: str, other: str) -> list[tuple[str, dict, tuple[str, str]]]:
        """What `fha person relate ONE --remove OTHER` would take once the split
        is made: (whose record, entry, (kind as `one` says it, nature)). That is
        every tie between the two no fact makes, whichever he had in mind."""
        out = []
        for me, them in (one, other), (other, one):
            for entry in self.then.get(me, ()):
                kind = str(entry.get('type') or '').strip().lower()
                if relationship_entry_target(entry, self.names_mean) == them and (
                        relationship_entry_is_guess(entry) or not self._proven(entry, me, kind, them)):
                    out.append((me, entry, (kind if me == one else _OTHER_SIDE.get(kind, kind),
                                            relationship_entry_nature(entry))))
        return out

    def _tie_commands(self, entry: dict, gives: tuple[str, str, str], takes: tuple[str, str]) -> dict:
        """The command that gives the second person a tie, unless they have it
        by then, and the one that takes it from the first, off both records.

        Neither may lose anything. `relate` writes one tie of a kind between two
        people, so it cannot add a guess of adoption beside a birth; and
        `--remove` takes every tie between them, so it is printed only where
        this is the one there is. `by_hand` says what is left for him to do."""
        owner, kind, other = gives
        if kind not in _RELATE_FLAGS:
            return {'commands': [], 'by_hand': []}
        nature = relationship_entry_nature(entry)
        between = self._removable(*takes)
        same = [(on, e) for on, e, key in between if key == (kind, nature) and e != entry]
        others = {key for _on, _e, key in between} - {(kind, nature)}
        mirrored = any(on == takes[1] for on, _e in same)

        def natures(pid: str, kind: str, whom: str) -> set[str]:
            return {relationship_entry_nature(e) for e in self.then.get(pid, ())
                    if str(e.get('type') or '').strip().lower() == kind
                    and relationship_entry_target(e, self.names_mean) == whom}
        has = natures(owner, kind, other)
        across = natures(other, _OTHER_SIDE.get(kind, kind), owner) if mirrored else set()
        by_fact = any((pid, k, o) == gives and (not n or n == nature) for cid in self.facts
                      for pid, k, o, n in claim_owed_relationship_entries(self.after[cid], self.names_mean))
        answer = relationship_entry_hypothesis(entry)
        known = answer is not None and answer in self._answers()
        said = [(key, value) for e in (entry, *(e for _on, e in same)) for key, value in e.items()
                if value not in (None, '', []) and key not in ('to', 'type', 'subtype', 'status')]
        records = f'the record of {self.who(takes[0])}' + (f' and of {self.who(takes[1])}' if mirrored else '')

        def in_lines(pairs: Iterable[tuple[str, object]]) -> str:
            return '; '.join(dict.fromkeys(f'{key}: {_in_line(value)}' for key, value in pairs))
        if (has | across) - {nature}:
            whole = [(key, entry[key]) for key in ('type', 'subtype', 'status') if entry.get(key)]
            return {'commands': [], 'by_hand': [
                f'{self.who(owner)} would have a {kind} tie to {self.who(other)} of another nature, and the command '
                f'writes only one. If this one belongs to {self.who(self.second)}, copy it over by hand '
                f'({in_lines([*whole, *said])}), then take it out of {records} by hand.']}
        commands, by_hand, left = [], [], said
        if not by_fact and not (has and (across or not mirrored)):
            give = f'fha person relate {fmt_id_display(owner)} --{kind} {fmt_id_display(other)}'
            words = ' '.join(str(entry.get('subtype') or '').split())
            if words:
                give += f' --subtype {shell_quote(words)}'
            if known:
                give += f' --working-answer {fmt_id_display(answer)}'
                left = [(k, v) for k, v in said if not (
                    k == 'hypothesis' and relationship_entry_hypothesis({k: v}) == answer)]
            commands.append(give + (' --reciprocal' if mirrored else ''))
        if left:
            by_hand.append(f'Before you take it from {self.who(self.first)}, copy these lines over by hand: '
                           f'{in_lines(left)}')
        if commands and not relationship_entry_is_guess(entry):
            by_hand.append('It is written as a guess (`status: hypothesis`). Take that line out if you are sure of it.')
        if others:
            by_hand.append(f'Then take it out of {records} by hand. There are other ties between the two, and the '
                           'command that removes a tie would take them all.')
        else:
            commands.append(f'fha person relate {fmt_id_display(takes[0])} --remove {fmt_id_display(takes[1])}')
        return {'commands': commands, 'by_hand': by_hand}

    def _answers(self) -> set[str]:
        """The ids of the working answers there are: a command naming another is refused."""
        if self.answers is None:
            self.answers = {row['id'] for row in self._rows('SELECT id FROM hypotheses')}
        return self.answers

    def living(self) -> list[str]:
        """What a death record does to the mark of the person who receives it, as
        when one is accepted (TOOLING §3b)."""
        died = self._died(named_only=True)
        mark = normalize_living(self.people[self.second][1].get('living')) or 'unknown'
        if not died or mark == 'false':
            return []
        return [f'{self.who(self.second)} would be marked as no longer living, because of this fact: '
                f'{_short_fact(self.fact(died[0]))}.']

    # ── What stays, for him to look at ────────────────────────────────────────

    def links(self) -> list[dict]:
        """`corroborates:` and `contradicts:` links that would run from a fact
        about one of the two to a fact about the other."""
        marks = ','.join('?' * len(self.facts))
        out = []
        for row in self._rows(
                f"SELECT DISTINCT claim_id, rel, target_id FROM claim_links WHERE rel IN ('corroborates', "
                f"'contradicts') AND (claim_id IN ({marks}) OR target_id IN ({marks})) ORDER BY claim_id, target_id",
                *self.facts, *self.facts):
            ends = row['claim_id'], row['target_id']
            staying = [cid for cid in ends if cid not in self.facts]
            if len(staying) == 1:
                named = self._parts(staying[0])
                if self.first in named and self.second not in named:
                    out.append({'from': self.fact(ends[0]), 'rel': row['rel'], 'to': self.fact(ends[1])})
        return out

    def own_fields(self) -> list[dict]:
        """What he wrote about the first person that may be about the second."""
        meta = self.people[self.first][1]
        out = []
        for field in _OWN_FIELDS:
            value = meta.get(field)
            if isinstance(value, dict):
                value = ', '.join(f'{k}: {", ".join(map(str, v)) if isinstance(v, list) else v}'
                                  for k, v in value.items() if v)
            if value not in (None, '', [], 'unknown'):
                out.append({'field': field, 'value': str(value)})
        said = [f['text'] for r in self.records.values() for f in r['fields'] if f['field'] == 'named_as' and f['text']]
        said += [str(f['value']) for f in self.facts.values() if f['type'] == 'name']
        keys = [f' {person_name_key(words)} ' for words in said]
        for field, name in (*((f, n) for f, n, _marker in person_other_name_entries(meta)),
                            *(('face_tags', str(tag)) for tag in name_items(meta.get('face_tags')))):
            key = person_name_key(name)
            if key and any(f' {key} ' in words for words in keys):
                out.append({'field': field, 'value': name})
        about = _telling_words(*(words for f in self.facts.values() for words in (
            f['value'], f['date_edtf'], f['place_text'], f['value_org'])))
        about -= _telling_words(*(self._name(p) for p in (self.first, self.second)))
        for field in ('summary', 'tags'):
            value = meta.get(field)
            out += [{'field': field, 'value': str(v)} for v in (value if isinstance(value, list) else [value])
                    if about & _telling_words(v)]
        return out

    def notes(self) -> list[dict]:
        """The lines he wrote that may be about the second person, wherever in
        the archive they are; `_look_for` has what counts in each kind of file.

        The index says which files name either of the two or what moves, by a
        link (`citations`) or by a bare id (`notes_fts`), so only those are
        opened, with the few lists there is one of."""
        moved = [*self.records, *self.facts]
        ids = set(self.ids)
        linked: dict[str, dict[int, set[str]]] = {}
        for row in self._rows(f"SELECT token, path, line FROM citations WHERE token IN "
                              f"({','.join('?' * len(moved + self.ids))}) ORDER BY path, line", *moved, *self.ids):
            linked.setdefault(self._rel(row['path']), {}).setdefault(row['line'], set()).add(row['token'])

        def written(tokens: Iterable[str]) -> set[str]:
            return {self._rel(r['path']) for r in self._rows(
                'SELECT path FROM notes_fts WHERE notes_fts MATCH ?', ' OR '.join(f'"{x}"' for x in tokens))}
        him = written(self.ids) | {rel for rel, at in linked.items() if any(ids & found for found in at.values())}
        what = written(moved) | {rel for rel, at in linked.items() if any(found - ids for found in at.values())}
        # The page left where a record was merged away: nobody reads it for his story.
        left = {self._rel(r['path']) for r in self._rows(
            f"SELECT path FROM persons WHERE id IN ({','.join('?' * len(ids))}) AND id != ?", *self.ids, self.first)}
        kept = {self._rel(r['path']): (r['person_id'], r['kind']) for r in self._rows(
            'SELECT path, person_id, kind FROM person_files WHERE COALESCE(generated, 0) = 0 '
            f"AND (kind = 'research' OR person_id IN ({','.join('?' * len(ids))}))", *self.ids)}
        own = sorted(rel for rel, (pid, _kind) in kept.items() if pid in ids and rel not in left)
        own.sort(key=lambda rel: rel != self._under_root(self.people[self.first][0]))
        always = [rel for rel in ('notes/questions.md', 'notes/research-log.md',
                                  self._under_root(records_to_get_path(self.root)), 'fha.yaml', 'places/places.yaml')
                  if (self.root / rel).is_file()]
        find = _any_of([*self.ids, *moved])
        tests = {'named': lambda found: found & ids, 'moved': lambda found: found - ids,
                 'both': lambda found: found & ids and found - ids, 'any': bool, 'every': lambda found: True}
        out = []
        for rel in dict.fromkeys([*own, *always, *sorted(him | what)]):
            if rel in left or '_view_' in rel:
                continue
            look = self._look_for(rel, rel in own, kept.get(rel, ('', ''))[1] == 'research')
            if look is None or rel not in (*own, *always) and not (
                    rel in him and rel in what if look == ('both', 'both') else
                    rel in what if look[0] == 'moved' else rel in him or rel in what):
                continue
            out += self._note_lines(rel, find, linked.get(rel, {}), tests[look[0]], tests[look[1]])
        return out

    def _look_for(self, rel: str, own: bool, research: bool) -> tuple[str, str] | None:
        """Which lines of a file are for him to go through: those that name the
        first person (`named`), that cite what moves (`moved`), `both` on one
        line, or `any` of these. Second, the same for a line inside an entry of
        a list (a question, a search), where `every` one can count. None for a file nobody has to look at:
        an original, a page the tools make, the manual."""
        if own:
            # All of it is about him, so his name says nothing there. A question may be about the other one,
            # and one that names nobody is about him (SPEC §17b).
            return 'moved', 'every' if research else 'moved'
        if rel in ('fha.yaml', 'START_HERE.md') or rel.startswith(('notes/', 'events/')):
            return 'any', 'any'
        if rel.startswith('inbox/') and not rel.startswith('inbox/processed/'):
            return 'any', 'any'                    # his note on something still to be filed
        if rel.startswith('sources/'):
            follows = {r['path']: r['follows'] for r in self.records.values()}.get(rel)
            # A proof above all may rest on what moves. Where the whole record
            # moves, what it says of its own facts still holds.
            return {None: ('moved', 'moved'), True: ('named', 'named'), False: ('any', 'any')}[follows]
        if rel.startswith(('people/', 'places/')):
            # On somebody else's page the first person's name alone says nothing new.
            return 'both', 'any' if research else 'both'
        return None

    def _note_lines(self, rel: str, find: re.Pattern, linked: dict[int, set[str]], outside, inside) -> list[dict]:
        """The lines of one file that pass, with their words: `outside` an entry
        of a list, or `inside` one, which is shown once, by its first line."""
        out: list[dict] = []
        start = _ENTRY_STARTS.get(rel) or (_ENTRY_STARTS['notes/records-to-get.md'] if rel == self._under_root(
            records_to_get_path(self.root)) else _QUESTION_RE)
        begin, seen = None, None
        for number, line, heading in _writing(self._text(self.root / rel), rel, set(self.facts)):
            if start.match(line):
                begin = number, line
            elif _HEADING_RE.match(line):
                begin = None
            found = {normalize_id(x) for x in find.findall(line)} | linked.get(number, set())
            if not (inside if begin else outside)(found):
                continue
            at, words = begin if begin else (number, line)
            if begin and at == seen:
                continue
            seen = at
            if begin and not extract_wikilinks(words) and words.startswith('- date'):
                words = line                       # a search: its question says more than its day
            out.append({'path': rel, 'line': at, 'section': heading, 'text': _in_words(words)})
        return out

    def photos(self) -> tuple[list[str], list[str], bool]:
        """(photos whose mark would move, photos that keep it, is there a photo
        list). A photo that carries his name only because its record lists him
        has no mark of its own: it goes with the record."""
        catalog = open_photo_catalog(self.root)
        if catalog is None:
            return [], [], False
        with contextlib.closing(catalog):
            marked = [(self._rel(path), sid) for path, sid in catalog.execute(
                "SELECT DISTINCT p.path, p.source_id FROM photo_people x JOIN photos p ON p.path = x.path "
                f"WHERE x.person_ref IN ({','.join('?' * len(self.ids))}) AND x.via != 'source-people' "
                'ORDER BY p.path', self.ids)]
        gone = {sid for sid, r in self.records.items() if r['follows']}
        used: dict[str, set[str]] = {path.removeprefix('MISSING:'): {normalize_id(str(sid))} if sid else set()
                                     for path, sid in marked}
        for row in self._rows('SELECT source_id, path FROM source_files') if used else ():
            if (path := self._rel(row['path'])) in used:
                used[path].add(row['source_id'])
        going, staying = [], []
        for path, users in used.items():
            (going if users and users <= gone else staying).append(path)
        return (going, staying, True) if self.with_photos else ([], sorted(going + staying), True)

    # ── A name both of them have ──────────────────────────────────────────────

    def names(self) -> dict | None:
        """What becomes of `[[Name]]` links written without an id.

        While one person has the name such a link means them. Once a second has
        it, it means nobody, so those in facts, people lists and ties would get
        the id of the one they mean today, and those in his own writing are
        listed. Where the two have the name already the links mean nobody now."""
        if self.new:
            shared = [self._name(self.second)]
        else:
            # `aliases:` in a record can hold its name too, so every kind counts but the ids.
            written = {_plain_name(name): str(name) for pid in (self.second, self.first)
                       for meta in [self.people[pid][1]]
                       for name in (*(n for _f, n, _m in person_other_name_entries(meta)),
                                    *link_field_refs(meta.get('aliases')), meta.get('name') or '')}
            shared = [written.get(r['alias'], r['alias']) for r in self._rows(
                "SELECT DISTINCT a.alias FROM aliases a JOIN aliases b ON b.alias = a.alias WHERE a.canonical_id = ? "
                "AND b.canonical_id = ? AND a.kind NOT IN ('id', 'claim') AND b.kind NOT IN ('id', 'claim') "
                "ORDER BY a.alias", self.first, self.second) if not is_valid_id(normalize_id(r['alias']))]
        out = {'name': None, 'means': None, 'pin': [], 'prose': [], 'unclear': []}
        for name in shared:
            key = _plain_name(name)
            owners = list(dict.fromkeys(self._now(r['canonical_id']) for r in self._rows(
                "SELECT DISTINCT canonical_id FROM aliases WHERE alias = ? AND kind != 'claim'", key)
                if id_type_of(r['canonical_id']) == 'P'))
            if not owners:
                continue
            out['name'] = out['name'] or name
            owner = owners[0] if len(owners) == 1 else None
            out['means'] = out['means'] or owner
            for use in self._uses(key, owner):
                structured = use.pop('structured')
                use['name'] = name
                out['pin' if owner and structured else 'prose' if owner else 'unclear'].append(use)
        return out if out['pin'] or out['prose'] or out['unclear'] else None

    def _uses(self, key: str, owner: str | None) -> Iterator[dict]:
        """Each line where a name stands without an id, and whether it is in a
        field the tools read (a fact, a list of people, a tie) or in his words.
        A record is read as it would be once the facts have moved."""
        paths = {self._rel(r['path']): r['id'] for r in self._rows(
            'SELECT s.id, s.path FROM names_in_sources n JOIN sources s ON s.id = n.source_id WHERE n.name = ?', key)}
        paths |= {rel: paths.get(rel) for r in self._rows('SELECT path FROM names_in_links WHERE name = ?', key)
                  for rel in [self._rel(r['path'])]}
        # The place list is no page, so the index does not know the links in it.
        places = self.root / 'places' / 'places.yaml'
        if places.is_file() and f'[[{key}' in self._text(places).lower():
            paths.setdefault(self._under_root(places), None)
        by_path = {r['path']: sid for sid, r in self.records.items()}
        for rel, _sid in sorted(paths.items()):
            sid = by_path.get(rel)
            text = self.texts[sid] if sid else self._text(self.root / rel)
            lines = text.splitlines()
            top = frontmatter_fence_span(lines)
            generated, fence, field = generated_region_line_mask(lines), False, ''
            for number, line in enumerate(lines, 1):
                header = bool(top) and number - 1 < top[1]
                if not header and line.lstrip().startswith('```'):
                    fence = not fence
                    continue
                if generated[number - 1]:
                    continue
                structured = header or fence
                found = _KEY_RE.match(line)
                field = found[1] if found else field
                linked = any(_plain_name(target) == key for target, *_ in extract_wikilinks(line))
                bare = structured and field not in _WORD_KEYS and any(
                    _plain_name(part.strip(' "\'')) == key
                    for part in re.split(r'[\[\]{},]|(?<!\S)-\s|:\s', line))
                if not linked and not bare:
                    continue
                if structured and owner == self.first and rel in self.following and field in _PASSING_KEYS:
                    continue               # this one gets the second person's id
                yield {'path': rel, 'line': number, 'structured': structured and field not in _WORD_KEYS}

    # ── What he should see first ──────────────────────────────────────────────

    def look_first(self) -> list[dict]:
        out = []
        behind = index_pending_note(self.root)
        if behind:
            out.append({'about': 'index', 'text': behind, 'command': None})
        for row in self._rows('SELECT id, name, path FROM persons WHERE merged_into = ? ORDER BY id', self.first):
            note = self._meta(self.root / self._rel(row['path'])).get(MERGE_NOTE_FIELD)
            came = {normalize_id(str(c)) for entry in (note if isinstance(note, list) else [])
                    if isinstance(entry, dict) and isinstance(entry.get('claims'), list) for c in entry['claims']}
            if self.facts and set(self.facts) <= came:
                out.append({'about': 'merge', 'text': (
                    f'Every one of these facts came in when {row["name"]} [{fmt_id_display(row["id"])}] was merged '
                    f'into this record. If that merge was the mistake, taking it apart may be the better way: it '
                    f'gives the old record back whole.'),
                    'command': f'fha confirm unmerge {fmt_id_display(row["id"])} --dry-run'})
        if normalize_living(self.people[self.first][1].get('living')) == 'false':
            deaths = [r['id'] for r in self._rows(
                f"SELECT DISTINCT c.id, c.type FROM claims c JOIN claim_persons p ON p.claim_id = c.id WHERE "
                f"p.person_id = ? AND c.status = 'accepted' AND COALESCE(c.negated, 0) = 0 AND c.type IN "
                f"({','.join('?' * len(DEATH_CLAIM_TYPES))})", self.first, *DEATH_CLAIM_TYPES)
                if claim_is_own_vital(self.conn, self.first, r['id'], r['type'])]
            if deaths and set(deaths) <= set(self.facts):
                out.append({'about': 'living', 'text': (
                    f'{self.who(self.first)} is marked as no longer living, and the only record of the death goes to '
                    f'{self.who(self.second)}. The mark stays as it is. If {self.who(self.first)} may still be '
                    'living, change it afterwards, so that nothing about them is shared.'),
                    'command': f'fha person set-living {fmt_id_display(self.first)} unknown'})
        if self.new:
            same = [r['id'] for r in self._rows(
                "SELECT DISTINCT a.canonical_id AS id FROM aliases a JOIN persons p ON p.id = a.canonical_id "
                "WHERE a.alias = ? AND COALESCE(p.merged_into, '') = '' ORDER BY 1",
                _plain_name(self._name(self.second)))]
            # That the first person has it too is the usual reason for a split.
            others = [pid for pid in same if pid != self.first]
            if others:
                said = ' and '.join(f'{self._name(p)} [{fmt_id_display(p)}]' for p in others)
                out.append({'about': 'name', 'text': (
                    f'The name {self._name(self.second)} is already used by {said}. That is allowed, and the new '
                    f'record gets an id of its own. If that is the second person, give --to '
                    f'{" or ".join(map(fmt_id_display, others))} in place of --as.'), 'command': None})
        left = self._rows('SELECT COUNT(DISTINCT claim_id) AS n FROM claim_persons WHERE person_id = ?',
                          self.first)[0]['n']
        if self.facts and left == len(self.facts):
            out.append({'about': 'everything', 'text': (
                f'This moves every fact {self.who(self.first)} has, so that record would be left with none.'),
                'command': None})
        return out

    def plan(self, claims: list[str], sources: list[str]) -> dict:
        """The whole plan, refusals first."""
        self.choose(claims, sources)
        self.read_records()
        self._refuse_living()
        twins = self.twins()
        events, other_events = self.events()
        self.following = {x['path'] for x in (*self.records.values(), *events) if x['follows']}
        ties, typed = self.ties(twins)
        moving_photos, staying_photos, known = self.photos()
        facts = [{'id': cid, 'source': f['source_id'], 'type': f['type'], 'subtype': f['subtype'],
                  'value': f['value'], 'date': f['date_edtf'], 'place': f['place_text'], 'status': f['status'],
                  'organization': f['value_org'],
                  **({'twin': twins[cid]} if cid in twins else {})} for cid, f in self.facts.items()]
        return {
            'person': self.person(self.first), 'second': {**self.person(self.second), 'new': self.new},
            'counts': {'facts': len(facts), 'records': len(self.records)},
            'look_first': self.look_first(),
            **_Lives(self, twins).data(),
            'moves': {'facts': facts, 'records': list(self.records.values()), 'events': events, 'ties': ties,
                      'photos': moving_photos, 'living': self.living()},
            'stays': {'ties': typed, 'links': self.links(), 'own_fields': self.own_fields(), 'notes': self.notes(),
                      'events': other_events, 'photos': staying_photos, 'photos_known': known},
            'names': self.names(),
            'not_same_person': {'already': frozenset((self.first, self.second)) in {
                frozenset(map(self._now, pair)) for pair in load_not_same_person(self.root)}},
        }


class _Lives:
    """Both lives as the split would leave them, side by side, and the facts
    in them that no one person can have.

    Everything comes from the index: the facts that name either of the two,
    and the births and deaths of their parents, children and spouses, which
    the date rules need. A fact that moves is read with the second person in
    the place of the first. One the receiver has already is put aside by the
    split (`twins`), so it counts for nobody."""

    def __init__(self, split: _Split, twins: dict[str, dict]) -> None:
        self.split, self.first, self.second = split, split.first, split.second
        self.aside = {cid for cid, twin in twins.items() if twin['result'] == 'superseded'}
        self.rows: dict[str, dict] = {}
        self.people: dict[str, list[tuple[str, str | None]]] = {}     # fact -> who is on it, with their parts
        two = [pid for pid in (self.first, self.second) if pid != NEW_PERSON]
        # Whoever only `roles:` names is on the fact too, as `_Split._parts` reads it.
        self._read('SELECT claim_id FROM claim_persons WHERE person_id IN ({0}) UNION '
                   'SELECT claim_id FROM claim_role_people WHERE person_id IN ({0})', two, two)
        self.own = list(self.rows)
        kin = {pid for cid in self.own if self.rows[cid]['type'] in ('birth', 'relationship', 'marriage', 'divorce')
               for pid, _role in self.people[cid]} - set(two)
        self._read("SELECT p.claim_id FROM claim_persons p JOIN claims c ON c.id = p.claim_id WHERE p.person_id IN ({0}) "
                   "AND c.type IN ('birth', 'baptism', 'death', 'burial')", sorted(kin))
        self.persons = {row['id']: row for row in self._in(
            'SELECT id, sex, birth, death FROM persons WHERE id IN ({0})',
            sorted({p for on in self.people.values() for p, _r in on} | set(two)))}
        # What a person's own record says of a birth or a death, under an id for the rules only.
        self.estimates: dict[str, tuple[str, str, str]] = {
            f'estimate-{kind}-{pid}': (pid, kind, noted) for pid, row in self.persons.items() for kind in ('birth', 'death')
            if (noted := str(row[kind] or '').strip()) and is_valid_edtf(noted)}

    def _in(self, sql: str, *lists: list[str]) -> list[dict]:
        """The rows of a question about a list of ids, which stands in `{0}`."""
        return self.split._rows(sql.format(','.join('?' * len(lists[0]))), *(x for ids in lists for x in ids))

    def _read(self, which: str, *lists: list[str]) -> None:
        """Take in the facts `which` asks for, with the people on them."""
        new = [cid for row in self._in(which, *lists) if (cid := row['claim_id']) not in self.rows]
        self.rows |= {row['id']: row for row in self._in(
            'SELECT c.*, s.title, l.name AS place_name, l.hierarchy AS place_hierarchy FROM claims c '
            'LEFT JOIN sources s ON s.id = c.source_id LEFT JOIN places l ON l.id = c.place_id '
            'WHERE c.id IN ({0}) ORDER BY c.rowid', new)}
        on: dict[str, list] = {cid: [] for cid in new}
        for row in self._in('SELECT claim_id, person_id, role FROM claim_persons WHERE claim_id IN ({0}) '
                            'ORDER BY claim_id, position', new):
            on[row['claim_id']].append((row['person_id'], row['role']))
        self.people |= {cid: claim_role_pairs(rows) for cid, rows in on.items()}

    # ── Each life ──

    def _on(self, cid: str, divided: bool = True) -> list[tuple[str, str | None]]:
        """Who is on a fact, once the split is made or as it is now."""
        if not divided or cid not in self.split.facts:
            return self.people[cid]
        return [(self.second if pid == self.first else pid, role) for pid, role in self.people[cid]]

    def fact(self, cid: str, whose: str | None = None) -> dict:
        """One fact as it is shown: what it says, when, where, its record, whose
        birth or wedding it is when it is not `whose`, and what becomes of it."""
        if cid in self.estimates:
            return self.estimate(cid, whose)
        row = self.rows[cid]
        on = self._on(cid)
        named = {pid for pid, _role in on}
        of = vital_subjects(row['type'], on) or []
        both = {self.first: 'stays', self.second: 'theirs'}
        part = 'moves' if cid in self.split.facts else next(
            (both[pid] for pid in (whose, self.first, self.second) if pid in named), None)
        day = _day(row['date_min'], row['date_max']) if row['date_edtf'] else None
        place = claim_place_shown(row['place_text'], row['place_name'] or '', row['place_hierarchy'] or '')
        return {**_said(row), 'day': day, 'place': place or None,
                'source': row['source_id'], 'source_title': row['title'], 'negated': bool(row['negated']),
                'of': None if whose in of or not of else ' and '.join(map(self.split.who, of)), 'part': part,
                'estimate': False}

    def estimate(self, cid: str, whose: str | None = None) -> dict:
        """A birth or death typed on a person's own record, in the form of a
        fact. It rests on no record, and it stays where it is typed."""
        pid, kind, noted = self.estimates[cid]
        return {**dict.fromkeys(('id', 'value', 'status', 'organization', 'place', 'source', 'source_title')),
                'type': kind, 'date': noted, 'day': _day(*edtf_bounds(noted)), 'negated': False,
                'of': None if pid == whose else self.split.who(pid),
                'part': {self.first: 'stays', self.second: 'theirs'}.get(pid), 'estimate': True}

    def lives(self) -> dict:
        """Each one's facts in the order of their dates, those with none last."""
        out = {}
        for side, pid in ('first', self.first), ('second', self.second):
            theirs = [cid for cid in self.own if cid in self.split.facts] if pid == self.second else []
            theirs += [cid for cid in self.own if cid not in self.split.facts and pid in self.split._parts(cid)]
            left_out = [cid for cid in theirs if cid in self.aside or self.rows[cid]['status'] not in _LIFE_STATUSES]
            out[side] = {'facts': sorted((self.fact(cid, pid) for cid in theirs if cid not in left_out), key=_when),
                         'estimates': [self.estimate(cid, pid) for cid, (on, _k, _d) in self.estimates.items() if on == pid],
                         'left_out': left_out}
        return out

    # ── What no one life can hold ──

    def _facts_for_rules(self, divided: bool) -> dict:
        """The facts in the form the shared rules read (`_lib.completeness_context`)."""
        claims, people, of = {}, {}, {}
        for cid, row in self.rows.items():
            lo, hi = _claim_year(row['date_min'], row['date_max'], row['date_edtf'])
            claims[cid] = {
                'type': row['type'].strip().lower(), 'subtype': (row['subtype'] or '').strip().lower(),
                'status': 'superseded' if divided and cid in self.aside else row['status'].strip().lower(),
                'negated': bool(row['negated']), 'date': (row['date_edtf'] or '').strip(), 'y_lo': lo, 'y_hi': hi,
                'd_lo': str(row['date_min'] or '')[:10], 'd_hi': str(row['date_max'] or '')[:10]}
            people[cid] = self._on(cid, divided)
            for pid in dict.fromkeys(p for p, _role in people[cid]):
                of.setdefault(pid, []).append(cid)
        ctx = {'claims': claims, 'claim_people': people, 'person_claims': of}
        # An estimate counts until a dated record says better, as `fha compare` has it.
        for cid, (pid, kind, _noted) in self.estimates.items():
            if not self._dated(ctx, pid, kind):
                claims[cid], people[cid] = self._estimate_for_rules(cid), [(pid, None)]
                of.setdefault(pid, []).append(cid)
        return ctx

    def _estimate_for_rules(self, cid: str) -> dict:
        _pid, kind, noted = self.estimates[cid]
        start, end = edtf_bounds(noted)
        lo, hi = _claim_year(start, end, noted)
        return {'type': kind, 'subtype': '', 'status': 'accepted', 'negated': False, 'date': noted,
                'y_lo': lo, 'y_hi': hi, 'd_lo': start, 'd_hi': end}

    def _dated(self, ctx: dict, pid: str, kind: str) -> list[tuple[str, dict]]:
        """The dated births (or deaths) that are this person's own."""
        return [(cid, c) for cid, c in _own_vital_claims(ctx, pid, _LIFE_STATUSES, (kind,))
                if _day(c['d_lo'], c['d_hi'])]

    def _clashes(self, pid: str, divided: bool) -> dict[str, list[str]]:
        """{kind: the facts that cannot all be true of this person}, by the
        rules `fha lint` goes by (W163 to W170) and, for two births or two
        deaths, the one `fha compare` does. Those rules take every birth a
        record gives as one span, so two births would hide what does not fit
        with either: that they are two is said first."""
        ctx = self._facts_for_rules(divided)
        found: dict[str, list[str]] = {}
        for kind in 'birth', 'death':
            dated = self._dated(ctx, pid, kind)
            # A birth that moves to somebody who has only an estimate is held
            # against it, or a father's birth would pass for his son's.
            noted = f'estimate-{kind}-{pid}'
            if (divided and pid == self.second and noted in self.estimates and dated
                    and all(cid in self.split.facts for cid, _c in dated)):
                dated.append((noted, self._estimate_for_rules(noted)))
            apart = [cid for cid, c in dated if any(vital_dates_apart(c, other) for _cid, other in dated)]
            if apart:
                found[f'two-{kind}s'] = apart
        known = plausibility_input_from_claims(_duplicate_claim_dicts(ctx, _LIFE_STATUSES).values(), self.persons, None,
                                               statuses=_LIFE_STATUSES)
        for problem in one_person_problems(known) + family_problems(known):
            if pid in problem.pids and not (pid == self.second and self.first in problem.pids):
                facts = [fact.claim_id for side in problem.claims for fact in side]
                found.setdefault(problem.kind, []).extend([*facts, *problem.numbers.get('ties', ())])
        return {kind: list(dict.fromkeys(facts)) for kind, facts in found.items()}

    def dates(self) -> dict:
        """What cannot be true of one person: of each of the two as divided, and
        of the record as it is now, where it hints at what to move. `remains`
        says that the split leaves some of it on one side: two of its facts are
        still together in a clash of that kind."""
        def told(clashes: dict[str, list[str]], pid: str) -> list[dict]:
            return [{'kind': kind, 'text': _CLASH_WORDS[kind],
                     'facts': sorted((self.fact(cid, pid) for cid in facts), key=_when)}
                    for kind, facts in clashes.items()]
        first, second, now = (self._clashes(self.first, True), self._clashes(self.second, True),
                              self._clashes(self.first, False))
        return {'first': told(first, self.first), 'second': told(second, self.second), 'now': [
            {**item, 'remains': any(len(set(side.get(kind, ())) & set(now[kind])) > 1 for side in (first, second))}
            for item, kind in zip(told(now, self.first), now)]}

    def data(self) -> dict:
        return {'lives': self.lives(), 'dates': self.dates()}


# ── Reading a record's lines ──────────────────────────────────────────────────

def _lines_with(text: str, field: str, pid: str, names, token: re.Pattern) -> list[int]:
    """The lines (from 1) of one header field, or of the household, that name a person."""
    lines = text.splitlines()
    top = frontmatter_fence_span(lines)
    span = range(1, top[1]) if top else range(0)
    inside = False
    if field == 'household':
        span = range(top[1] if top else 0, len(lines))
    out = []
    for i in span:
        line = lines[i]
        if field == 'household':
            if line.startswith('## '):
                inside = line[3:].strip().lower() == 'household'
        elif line[:1].strip() and not line.startswith(('-', '#')):
            inside = re.match(rf'["\']?{re.escape(field)}["\']?\s*:', line) is not None
        if inside and (token.search(line) or any(
                resolve_typed_ref(target, names, want='P') == pid for target, *_ in extract_wikilinks(line))):
            out.append(i + 1)
    return out


def _header_fields(meta: dict, text: str, pid: str, names, token: re.Pattern) -> list[dict]:
    """Each place outside the facts where a source names a person: `{field,
    line, text}`, the text being what the entry says beside the person."""
    def is_him(ref: object) -> bool:
        return any(resolve_typed_ref(r, names, want='P') == pid for r in link_field_refs(ref))

    def entries(key: str) -> list:
        value = meta.get(key)
        return value if isinstance(value, list) else [] if value is None else [value]
    found: list[tuple[str, str | None]] = []
    for key in ('people', *SOURCE_PERSON_ID_LISTS, *SOURCE_PERSON_SCALARS):
        if is_him(meta.get(key)):
            found.append((key, None))
    for key, person in SOURCE_PERSON_ENTRY_LISTS:
        found += [(key, str(e.get('as_written') or e.get('text') or e.get('quote') or '') or None)
                  for e in entries(key) if isinstance(e, dict) and is_him(e.get(person))]
    household, _problems = read_household(text)
    found += [('household', ', '.join(filter(None, row['answers'][:3])) or None)
              for row in (household or {}).get('rows', ()) if any(map(is_him, row['refs']))]
    at = {key: iter(_lines_with(text, key, pid, names, token)) for key in dict(found)}
    out = [{'field': key, 'line': next(at[key], None), 'text': words} for key, words in found]
    order = ('people', 'named_as', 'speakers', 'quotes', 'tested_person', 'household')
    return sorted(out, key=lambda f: order.index(f['field']))


def _writing(text: str, rel: str, moving: set[str]) -> Iterator[tuple[int, str, str]]:
    """(line number, line, the heading it is under) for his own words in one
    file: not a list the tools make. A note is his to its first line. In a
    record's top part, and in its lists of facts and household, only the fields
    that hold words count (`_SAYING_KEYS`), and of the facts only those that
    are `moving`: the lists of people there are the plan's own business."""
    lines = text.splitlines()
    top = None if rel.startswith(('notes/', 'inbox/')) else frontmatter_fence_span(lines)
    generated = generated_region_line_mask(lines)
    staying = _lines_of_other_facts(lines, moving) if rel.startswith('sources/') else set()
    heading, fence, field = '', False, ''
    for i, line in enumerate(lines):
        header = bool(top) and i <= top[1]
        if not header and rel.startswith('sources/') and line.lstrip().startswith('```'):
            fence, field = not fence, ''
            continue
        if header or fence:
            found = _KEY_RE.match(line)
            field = found[1] if found else field
            if field in _SAYING_KEYS and i not in staying:
                yield i + 1, line, heading
            continue
        if rel.endswith('.yaml'):
            line = '' if line.lstrip().startswith('#') else line.split(' #')[0]
        elif (found := _HEADING_RE.match(line)):
            heading = found[1]
        if not generated[i] and line.strip():
            yield i + 1, line, heading


def _lines_of_other_facts(lines: list[str], moving: set[str]) -> set[int]:
    """The lines (from 0) of the facts in a record that do not move."""
    out: set[int] = set()
    fence, item, cid = False, [], None

    def close() -> None:
        if cid and cid not in moving:
            out.update(item)
    for i, line in enumerate(lines):
        if line.lstrip().startswith('```'):
            close()
            fence, item, cid = not fence, [], None
        elif fence:
            if re.match(r'-\s', line):
                close()
                item, cid = [], None
            item.append(i)
            if (found := re.match(r'(?:-\s+|\s+)id:\s*["\']?(c-[0-9a-z]{10})', line, re.I)):
                cid = normalize_id(found[1])
    return out


def _in_words(line: str, limit: int = 100) -> str:
    """A line as he would read it on the page, cut at a word."""
    words = re.sub(r'\[\[([^\]|]*)\|([^\]]*)\]\]', r'\2', line)
    words = re.sub(r'\s*\[\[[^\]]*\]\]', '', words).replace('**', '').strip().lstrip('#').strip()
    words = re.sub(r'^-\s+', '', words)
    words = re.sub(r'^question:\s*', '', words).strip('" ')
    return words if len(words) <= limit else words[:limit].rsplit(' ', 1)[0] + ' ...'


# ── The page he reads ─────────────────────────────────────────────────────────

def _count(n: int, one: str, many: str | None = None) -> str:
    return f'{n} {one if n == 1 else many or one + "s"}'


def _fact_line(fact: dict) -> str:
    """One fact on one line: its kind, what it says, when, and its id."""
    when = humanize_edtf(fact['date']) if fact['date'] else ''
    if fact.get('estimate'):
        return f'{fact["type"]}{f" of {fact['of']}" if fact["of"] else ""}: {when} (an estimate, with no record)'
    more = ', '.join(filter(None, [when, '' if fact['status'] == 'accepted' else fact['status'],
                                   'found not to be so' if fact.get('negated') else '']))
    org = str(fact.get('organization') or '').strip()
    said = fact['value'] if not org or org.lower() in str(fact['value']).lower() else f'{fact["value"]}, {org}'
    kind = f'{fact["type"]} of {fact["of"]}' if fact.get('of') else fact['type']
    return f'{kind}: {said}{f" ({more})" if more else ""} [{fmt_id_display(fact["id"])}]'


def _day(start: object, end: object) -> str | None:
    """The day a date stands at in a life, or None when nothing is known of it:
    "before 1880" is at the end of 1880."""
    start, end = str(start or '')[:10], str(end or '')[:10]
    return start if start > '0001-01-01' else end if '' < end < '9999-12-31' else None


def _when(fact: dict) -> tuple[str, str]:
    """Where a fact stands in a life; one with no date comes last."""
    return fact['day'] or '9999-12-31', fact['date'] or ''


def _in_line(value: object) -> str:
    """What one field of a tie holds, on one line."""
    return ', '.join(' '.join(str(v).split()) for v in (value if isinstance(value, list) else [value]))


def _short_fact(fact: dict, limit: int = 80) -> str:
    """The same where a fact is only mentioned: a long one is cut at a word."""
    value = ' '.join(str(fact['value'] or '').split())
    return _fact_line({**fact, 'value': value if len(value) <= limit else value[:limit].rsplit(' ', 1)[0] + ' ...'})


def _field_list(fields: list[dict]) -> str:
    said = [f'{_LIST_WORDS.get(f["field"], f["field"])}{f" ({f['text']})" if f["text"] else ""}'
            f'{f", line {f['line']}" if f["line"] else ""}' for f in fields]
    return '; '.join(said)


def _place_line(data: dict, item: dict) -> list[str]:
    """What becomes of the first person's place in one record or event."""
    first, second = data['person']['called'], data['second']['called']
    if item['follows']:
        off, passes = [f for f in item['fields'] if f['both']], [f for f in item['fields'] if not f['both']]
        return [*([f'{first} comes off {_field_list(off)}, which {second} is on already.'] if off else []),
                *([f'{second} takes the place of {first} in {_field_list(passes)}.'] if passes else [])]
    out = [f'{second} is already on its list of people.' if item['already_listed'] else
           f'{second} joins its list of people.']
    if item['stay_facts']:
        out += [f'{first} stays on it, with {_count(len(item["stay_facts"]), "fact")}:',
                *(f'  {_short_fact(fact)}' for fact in item['stay_facts'])]
    elif item.get('dna'):
        out.append(f'It is a DNA record, so {first} stays on it. To move the whole record, name it with '
                   f'--sources {fmt_id_display(item["id"])}.')
    if item['stay_fields']:
        out.append(f'These would still say {first}: {_field_list(item["stay_fields"])}.')
    return out


def _render_top(data: dict) -> list[str]:
    counts, second = data['counts'], data['second']
    goes = f'a new record for {second["name"]}' if second['new'] else \
        f'{second["name"]} [{fmt_id_display(second["id"])}]'
    return [f'{_count(counts["facts"], "fact")} in {_count(counts["records"], "record")} would move from '
            f'{data["person"]["name"]} [{fmt_id_display(data["person"]["id"])}] to {goes}.',
            *(['Both have the same name. That is allowed: each has an id of its own.']
              if person_name_key(second['name']) == person_name_key(data['person']['name']) else []),
            'This is only the plan. Nothing has been changed.', f'Your reason: {data["reason"]}']


def _render_look_first(data: dict) -> list[str]:
    out = []
    for item in data['look_first']:
        out.append(f'  {item["text"]}')
        if item['command']:
            out.append(f'    {item["command"]}')
    return ['LOOK FIRST', *out] if out else []


def _render_dates(data: dict) -> list[str]:
    """The dates no one life can hold, what is left of them first."""
    dates, first, second = data['dates'], data['person']['called'], data['second']['called']

    def part(fact: dict) -> str:
        if fact['estimate'] and fact['part']:
            return f'on the record of {first if fact["part"] == "stays" else second}'
        return _PART_WORDS[fact['part']]

    def listed(items: list[dict]) -> list[str]:
        return [line for item in items for line in (f'    {item["text"]}', *(
            f'      {_short_fact(fact)}, {part(fact)}' for fact in item['facts']))]

    # What is wrong between the two of them, as when one would be the other's
    # parent, stands with the first, so a fact that moves is looked for in both.
    parts = {side: {fact['part'] for item in dates[side] for fact in item['facts'] if not fact['estimate']}
             for side in ('first', 'second')}
    out = []
    for side, who in ('first', first), ('second', second):
        if dates[side]:
            out += [f'  {who}, as divided:', *listed(dates[side])]
    if dates['first'] or dates['second']:
        out.append('  One of the records may simply have a wrong date, and then nothing has to move for it.')
    if 'stays' in parts['first']:
        out.append(f'  If a fact that stays belongs to {second}, add its id to --claims.')
    if 'moves' in parts['first'] | parts['second']:
        out.append(f'  If a fact that moves belongs to {first}, leave it out: name the others with --claims.')
    settled = [item for item in dates['now'] if not item['remains']]
    if settled:
        out += [f'  In the record of {first} as it is now. This split takes them apart:', *listed(settled)]
    if not dates['first'] and not dates['second']:
        out.append('  As divided, no dates in either life rule each other out.')
    return ['DO THE DATES FIT?', *out]


def _render_lives(data: dict) -> list[str]:
    """The two lives in two columns, one row for each date, so that each can
    be read down and the years compared across."""
    sides = [data['lives'][side] for side in ('first', 'second')]

    def head(who: dict, facts: list[dict]) -> list[str]:
        return [*textwrap.wrap(who['name'], COLUMN_WIDTH),
                '(a new record)' if who.get('new') else f'[{fmt_id_display(who["id"])}]', _count(len(facts), 'fact')]

    def entry(fact: dict) -> dict:
        # The date is the label of the row, and the status stands with the record.
        return {'text': _short_fact({**fact, 'date': None, 'status': 'accepted'}),
                'lines': [*([f'Place: {fact["place"]}'] if fact['place'] else []),
                          *(['There already'] if fact['part'] == 'theirs' else [])],
                'records': [{'source_title': fact['source_title'] or 'record', 'source_id': fact['source'],
                             'status': fact['status']}]}
    out = ['THE TWO LIVES, AS THEY WOULD BE', *column_lines([], *(
        head(who, side['facts']) for who, side in zip((data['person'], data['second']), sides)))]
    if any(side['estimates'] for side in sides):
        out += column_lines(['Estimates'], *(column_cell([{'text': _short_fact(fact), 'records': []} for fact in side[
            'estimates']]) for side in sides))
    for date, cells in _by_date(*(side['facts'] for side in sides)):
        label = textwrap.wrap(humanize_edtf(date) if date else 'No date', COLUMN_LABEL_WIDTH - 1)
        out += column_lines(label, *(column_cell([entry(fact) for fact in cell]) for cell in cells))
    left = sum(len(side['left_out']) for side in sides)
    if left:
        out.append(f'  Not shown: {_count(left, "fact")} that {"is" if left == 1 else "are"} rejected or superseded, '
                   'or would be.')
    return out


def _by_date(first: list[dict], second: list[dict]) -> Iterator[tuple[str | None, tuple[list[dict], list[dict]]]]:
    """(date, the facts of each with that date), in the order both lists have."""
    first, second = list(first), list(second)
    while first or second:
        nearest = min((side[0] for side in (first, second) if side), key=_when)
        cells: tuple[list[dict], list[dict]] = ([], [])
        for side, cell in (first, cells[0]), (second, cells[1]):
            while side and side[0]['date'] == nearest['date']:
                cell.append(side.pop(0))
        yield nearest['date'], cells


def _render_moves(data: dict) -> list[str]:
    moves = data['moves']
    first, second = data['person']['called'], data['second']['called']
    out = ['WHAT WOULD MOVE']
    for record in moves['records']:
        out.append(f'  {record["title"]} [{fmt_id_display(record["id"])}]')
        for fact in (f for f in moves['facts'] if f['source'] == record['id']):
            out.append(f'    {_fact_line(fact)}')
            out += [f'      {line}' for line in _twin_lines(fact, second)]
        out += [f'    {line}' for line in _place_line(data, record)]
    for event in moves['events']:
        out.append(f'  Event: {event["title"]} [{fmt_id_display(event["id"])}]')
        out += [f'    {line}' for line in _place_line(data, event)]
    if moves['ties']:
        out += ['  Family ties:', *_tie_lines(moves['ties'])]
    if moves['photos']:
        out += [f'  The mark on {_count(len(moves["photos"]), "photo")} that only these records use:',
                *_photo_lines(moves['photos'])]
    out += [f'  {line}' for line in moves['living']]
    names = data['names']
    if names and names['pin']:
        out += [f'  [[{names["name"]}]] written without an id would no longer say which one. '
                f'{"Here" if len(names["pin"]) == 1 else f"In these {len(names['pin'])} places"} it would get the id '
                f'it means now, {fmt_id_display(names["means"])}:', *_place_lines(names['pin'])]
    out.append(f'  {first} and {second} are already noted as two different people.'
               if data['not_same_person']['already'] else
               f'  {first} and {second} would be noted as two different people, and your reason would go on both '
               'records with the date.')
    return out


def _twin_lines(fact: dict, second: str) -> list[str]:
    twin = fact.get('twin')
    if not twin:
        return []
    both = [f'  This one: {_short_fact(fact)}', f'  Theirs:   {_short_fact({**twin, "id": twin["claim"]})}']
    if twin['match'] == 'maybe':
        return [f'May be the same as a fact {second} has from this record. It moves as it is.', *both]
    if twin['result'] == 'superseded':
        return [f'{second} has this already from this record. This one would be kept as superseded, with a note '
                'naming the other.', *both]
    return [f'{second} has this already from this record, but only as {twin["status"]}, and this one is accepted, '
            'so it moves as it is.', *both, f'This sets the other aside afterwards: `{twin["command"]}`']


def _tie_lines(ties: list[dict]) -> list[str]:
    """What happens to each family tie, under the fact that makes it."""
    out = []
    for fact in {t['fact']['id']: t['fact'] for t in ties if t['fact']}.values():
        out.append(f'    {_short_fact(fact)}')
        for tie in ties:
            if tie['fact'] == fact:
                text = re.sub(rf' \({_CLAIM_WORDS_RE.pattern}\)', '', tie['text'], flags=re.I)
                out.append(f'      {_CLAIM_WORDS_RE.sub("this fact", text)}')
    return out + [f'    {t["text"]}' for t in ties if not t['fact']]


def _place_lines(places: list[dict]) -> list[str]:
    """`file, lines 3 and 9`, one line per file."""
    by_file: dict[str, list[int]] = {}
    for place in places:
        by_file.setdefault(place['path'], []).append(place['line'])
    return [f'    {path}, line{"s" if len(lines) > 1 else ""} {", ".join(map(str, lines))}'
            for path, lines in by_file.items()]


def _photo_lines(photos: list[str]) -> list[str]:
    more = len(photos) - _SHOWN_PHOTOS
    return [*(f'    {p}' for p in photos[:_SHOWN_PHOTOS]),
            *([f'    and {more} more (--json lists them all)'] if more > 0 else [])]


def _render_stays(data: dict) -> list[str]:
    stays, names = data['stays'], data['names'] or {}
    first, second = data['person']['called'], data['second']['called']
    out: list[str] = []
    if stays['own_fields']:
        out += [f'  On the record of {first}:',
                *(f'    {_FIELD_WORDS[f["field"]]}: {f["value"]}' for f in stays['own_fields'])]
    if stays['ties']:
        out.append('  Ties with no fact behind them. For one that belongs to '
                   f'{second}, run its commands after the split:')
        for tie in stays['ties']:
            kind = f'{tie["type"]}{", a guess" if tie["guess"] else ""}'
            out.append(f'    {tie["name"]} ({kind})' if tie['on'] == data['person']['id'] else
                       f'    On the record of {tie["name"]}: {first} ({kind})')
            out += [f'      {line}' for line in (*tie['commands'], *tie['by_hand'])]
    if stays['links']:
        # Most are written on both facts: one line says it.
        once = {(x['rel'], frozenset((x['from']['id'], x['to']['id']))): x for x in reversed(stays['links'])}
        out += ['  Facts that point at each other, and would then be about two people:',
                *(line for x in reversed(once.values())
                  for line in (f'    {_short_fact(x["from"])}', f'      {x["rel"]} {_short_fact(x["to"])}'))]
    if stays['events']:
        out += [f'  Events that name {first} and rest on a record that moves:',
                *(f'    {e["title"]} [{fmt_id_display(e["id"])}]' for e in stays['events'])]
    if stays['notes']:
        out.append('  What you wrote:')
        for path in dict.fromkeys(n['path'] for n in stays['notes']):
            out += [f'    {path}', *(f'      line {n["line"]}: {n["text"]}' for n in stays['notes']
                                     if n['path'] == path)]
    for key, lead in (('prose', 'in your own words would lead to nobody. Say which one you mean:'),
                      ('unclear', 'leads to nobody even now, because more than one person has the name:')):
        for name in dict.fromkeys(use['name'] for use in names.get(key, ())):
            out += [f'  [[{name}]] {lead}', *_place_lines([use for use in names[key] if use['name'] == name])]
    if stays['photos']:
        out += [f'  {_count(len(stays["photos"]), "photo")} marked with {first}:', *_photo_lines(stays['photos'])]
    elif not stays['photos_known']:
        out.append('  Photos are not looked at, because there is no photo list yet. `fha photoindex` makes one.')
    return ['WHAT STAYS, FOR YOU TO LOOK AT', *out] if out else []


def render(data: dict) -> str:
    """The plan as he reads it: what he should see first, whether the
    dates fit, the two lives side by side, what moves, what stays. Each part is
    a list of lines, empty when it has nothing to say."""
    parts = [part(data) for part in (
        _render_top, _render_look_first, _render_dates, _render_lives, _render_moves, _render_stays)]
    # "the new Thomas Hartley" is written small, as it stands in most sentences.
    return '\n\n'.join('\n'.join(re.sub(r'^( *)the new ', r'\1The new ', line) for line in lines)
                       for lines in parts if lines)
