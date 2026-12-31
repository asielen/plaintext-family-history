"""
person_split.py - `fha person split`: take one record that holds two people apart.

A father and a son of one name end up in one record more often than any other
mistake in a big archive, and taking them apart by hand is dozens of small
edits in as many files. The person who knows them says which records or facts
belong to the second one. This works out everything that follows from that and
shows it, so he can see whether the two lives come out right. With `--apply` it
then writes exactly that, into a new record (`--as`) or one that is there (`--to`).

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

The plan is worked out down to the text of every file
(`_Writing`), and `--apply` runs the same code and saves it, so the two cannot
differ, and what could not be written is refused before he says yes. `_save`
writes all of the files or none: each has to be as it was read, and an error or
a Ctrl+C part way puts back what was written.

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
    _face_names / _only_used_by - the names on faces that are taken to be him; whether a photo
                                   is likely the second person's
    names                        - bare [[Name]] links, when both have the name
    restricted / _kept_out       - what keeps either out of what is shared
    summary_lines / _lines_that_miss - the lines at the top of a page the split makes wrong
    folders                      - the couple folders whose [children] go out of date
    look_first                   - what he should see before the rest
  _Lives                         - both lives as divided, from the index
    lives / fact / estimate      - each one's facts in the order of their dates; one fact; a
                                   birth or death typed on a person's own record
    dates / _clashes             - the facts no one life can hold, by the shared date rules
  _Writing                       - the text of every file once the split is made
    files                        - {path: (text now, text then)}, each one read back
    _record / _event / _other / _new_record / _decision - one kind of file each
    _put_aside / _no_longer_living - a fact the receiver has already; the mark a death gives
    _pin                         - the id behind a bare [[Name]]
    _hand_over / _join           - the second person in place of the first; beside them
    _meant                       - what a header or a fact says, by who it means
  _with_his_endings / _line_map  - keep each line's own ending; where a line went
  _save                          - write all of it, or none
  _header_fields                 - where a source's header and household name a person
  _lines_with                    - the line numbers of a field that name a person
  _writing / _lines_of_other_facts - the parts of a file that are his own words
  _fill_in                       - put the words for the new id over the stand-in
  _said / _fact_line / _short_fact - a fact's words, wherever its id is printed
  _org                           - the organization a fact names, to compare
  _telling_words                 - the words that show a summary or a tag is about a fact
  render / _render_*             - the page, one function per part, in order, before
                                   the split or after it
"""

from __future__ import annotations

import contextlib
import datetime
import difflib
import json
import os
import re
import sqlite3
import sys
import textwrap
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path

from _lib import (
    COLUMN_LABEL_WIDTH,
    COLUMN_WIDTH,
    DEATH_CLAIM_TYPES,
    EVENT_FIELD_ORDER,
    EXIT_ERRORS,
    EXIT_WARNINGS,
    JOINED_LIFE_WORDS,
    KIN_CLAIM_TYPES,
    MERGE_NOTE_FIELD,
    NOT_SAME_PERSON_KEY,
    PERSON_FRONTMATTER_KEY_ORDER,
    SOURCE_FRONTMATTER_KEY_ORDER,
    SOURCE_PERSON_ENTRY_LISTS,
    SOURCE_PERSON_ID_LISTS,
    SOURCE_PERSON_SCALARS,
    VITAL_SUBJECT_ROLES,
    AliasLookup,
    ClaimEditRefused,
    Result,
    accepted_claims_naming,
    append_paragraph_to_section,
    bracket_given_name,
    cited_source_ids,
    claim_dates_rule_out,
    claim_death_reading,
    claim_is_own_vital,
    claim_owed_relationship_entries,
    claim_place_shown,
    claim_role_pairs,
    claim_source_lookup,
    claims_in_text,
    column_cell,
    column_lines,
    convert_written_links,
    cooccur_dismissed_paths,
    could_not_undo,
    couple_folder_dirs,
    edtf_bounds,
    extract_token_ids,
    extract_wikilinks,
    family_problems,
    fha_launcher,
    file_path_key,
    fmt_id_display,
    frontmatter_fence_span,
    frontmatter_key_line_indexes,
    frontmatter_value_end,
    frontmatter_with_field,
    generated_region_line_mask,
    hand_summary_parts,
    humanize_edtf,
    id_type_of,
    index_merge_survivors,
    index_pending_note,
    is_merged_meta,
    is_placeholder_name,
    is_valid_edtf,
    is_valid_id,
    link_field_refs,
    link_list_lines,
    link_writer,
    load_not_same_person,
    make_folder_for,
    merged_source_holder,
    mint_ids,
    name_items,
    normalize_id,
    normalize_living,
    one_person_problems,
    open_index_quietly,
    open_photo_catalog,
    parse_frontmatter_strict,
    person_name_key,
    person_other_name_entries,
    person_section_is_unfilled,
    plan_relationship_changes,
    plausibility_input_from_claims,
    read_dismissed_file,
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
    render_person_body_scaffold,
    render_stub_content,
    resolve_typed_ref,
    result_fail,
    run_undo_steps,
    shell_quote,
    stub_filename,
    vital_dates_apart,
    vital_subjects,
    write_text_exact_atomic,
    yaml_inline,
    yaml_link_item,
    # How `fha compare` and the possible-duplicate list read the index's facts
    # for the date rules, so that a split and a comparison never disagree.
    _claim_year,
    _claim_spans,
    _duplicate_claim_dicts,
    _find_claims_block,
    _own_vital_claims,
    # How `fha confirm merge` rewrites one entry of a list of people.
    _resolve_person_item,
    _rewrite_ref_item,
    _split_flow_items,
    _split_inline_comment,
)

# In a plan the second person has no id yet. The links are worked out with this
# one, which nobody has, and `_fill_in` writes words over it.
NEW_PERSON = 'p-0000000000'
_NEW_WORDS = '<new id>'

_INDEX_TABLES = ('persons', 'sources', 'claims', 'claim_persons', 'claim_role_people', 'claim_links',
                 'source_files', 'source_people', 'events', 'event_people', 'event_sources',
                 'event_claims', 'citations', 'aliases', 'names_in_sources', 'names_in_links',
                 'person_files', 'person_face_tags', 'person_variants', 'places', 'relationships', 'hypotheses', 'notes_fts')

# The kinds of fact that can stand behind each summary line (`fha lint`, W104).
_SUMMARY_FACTS = {'Born': ('birth', 'baptism'), 'Died': ('death', 'burial'), 'Married': ('marriage',),
                  'Parents': ('relationship', 'birth'), 'Children': ('relationship', 'birth')}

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
# The fields of a record, an event, a fact or a family tie that hold who it is about.
_PERSON_KEYS = _PASSING_KEYS - {'named_as', 'quotes'} | {'persons', 'to'}
_ONE_LINK_RE = re.compile(r'\[\[[^\[\]]*\]\]')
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
    """The split cannot be planned or carried out, with the plain reason and what to do."""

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
    """Work out what taking a second person out of `pid`'s record would change,
    and with `apply` change it.

    The second person is new (`as_name`) or has a record (`to`). `claims` are
    the facts that are theirs, and `sources` the records in which every fact
    about `pid` is. Without `apply` nothing is written; with it, all that the
    plan says or nothing at all. Exit code 0 when there is nothing for him to
    go through, 1 when there is, 2 for a mistyped command, 3 when the
    split cannot be done as asked. `data` is the whole plan; once it is carried
    out its `status` is 'done', and `written` names the files."""
    result = Result()
    archive_root = Path(archive_root)
    conn = None
    try:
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
        reason = ' '.join(str(reason).split())
        if '<!--' in reason or '-->' in reason:
            raise _mistyped('--reason cannot have <!-- or --> in it: it goes between two such marks on both '
                            'records, which keep it out of what you share. Say it in plain words.')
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
        if apply and to is None:
            second = normalize_id(mint_ids('P', 1, archive_root)[0])
        split = _Split(archive_root, conn, first, second, as_name, confirm_deceased, photos, done=apply)
        data = {'status': 'planned', **split.plan(chosen, records), 'reason': reason}
        files = _Writing(split, data).files()
        if apply:
            _save(archive_root, files)
            for path in files:
                result.note_changed(path)
            data |= {'status': 'done', 'written': [split._under_root(path) for path in files]}
            _point_at_lines_now(data, split, files)
            result.add('info', 'Next: run `fha index` so that both people can be found.', next_step='fha index')
        result.data = data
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
                or any(stays[k] for k in ('ties', 'links', 'own_fields', 'summary_lines', 'notes', 'events', 'photos',
                                          'photos_likely_theirs', 'photos_by_face'))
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
                 as_name: str | None, confirm_deceased: bool, photos: bool, done: bool = False) -> None:
        self.root, self.conn, self.done = root, conn, done      # done: said of a split that is made
        self.read: dict[Path, str] = {}          # each file as it was read, once
        self.first, self.second, self.new = first, second, as_name is not None
        self.confirm_deceased, self.with_photos = confirm_deceased, photos
        self.names_mean = _Names(conn)
        self.people: dict[str, tuple[Path, dict]] = {first: self._read_person(first, '')}
        self.people[second] = ((root / 'people' / 'stubs' / stub_filename(as_name, second),
                                {'id': second, 'name': as_name, 'relationships': []})
                               if self.new else self._read_person(second, ' after --to'))
        self.writes_links = link_writer(root)
        if self.new:
            self.writes_links.expect_new(second, self.people[second][0].stem, as_name)
        self.label = {first: self._name(first), second: self._name(second)}
        if person_name_key(self.label[first]) == person_name_key(self.label[second]):
            self.label[second] = (f'the new {self.label[second]}' if self.new else
                                  f'{self.label[second]} [{fmt_id_display(second)}]')
            self.label[first] = f'{self.label[first]} [{fmt_id_display(first)}]'
        # A record merged into the first person's still has its id in what was written before.
        self.ids = [first, *sorted(gone for gone, kept in self.names_mean.survivors.items() if kept == first)]
        self.token = _any_of(self.ids)
        self.answers: set[str] | None = None     # read when a guess names one
        self.files_of: dict[str, set[str]] | None = None     # file -> the records that list it, read for `--photos`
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
            if path not in self.read:
                self.read[path] = read_text_exact(path)
            return self.read[path]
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
                # With the ids: after a split of two people of one name, the names alone say nothing.
                about = ' and '.join(f'{self._name(p)} [{fmt_id_display(p)}]' for p in named) or 'nobody'
                raise _Refused('not-theirs', f'This is not a fact about {self._name(self.first)} '
                                             f'[{fmt_id_display(self.first)}]: '
                                             f'{_short_fact(_said(rows[0]))}. It names {about}. Leave it out of '
                                             '--claims.')
            self.facts[cid] = rows[0]
        for sid in map(self._one_source, sources):
            here = self._facts_in(sid)
            if not here and not self._rows('SELECT 1 FROM source_people WHERE source_id = ? AND person_id = ?',
                                           sid, self.first):
                raise _Refused('not-theirs', f'The record {fmt_id_display(sid)} does not name '
                                             f'{self._name(self.first)} [{fmt_id_display(self.first)}]. Leave it out of --sources.')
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
            text = self._text(self.root / self._rel(row['path']))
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

        def changes(people: dict[str, tuple[Path, dict]]) -> dict:
            return plan_relationship_changes(
                [(self.before[cid], None if twins.get(cid, {}).get('result') == 'superseded' else self.after[cid])
                 for cid in kin],
                people, self.names_mean, naming=lambda pairs, also: accepted_claims_naming(self.root, pairs, self.names_mean, also=also),
                claim_sources={cid: self.facts[cid]['source_id'] for cid in kin}, links=self.writes_links,
                read_text=lambda p: self._new_text() if self.new and p == path else self._text(p))
        plan = changes(people)
        shown = {pid: (p, {**m, 'name': self.label.get(pid) or m.get('name')}) for pid, (p, m) in people.items()}
        # What is written has the name itself, not "the new Thomas Hartley".
        self.tie_edits = (plan if self.label[self.second] == meta.get('name') else changes(self.people))['edits']
        self.then = {pid: self._entries((parse_frontmatter_strict(plan['edits'][p]['after']) or {})
                                        if p in plan['edits'] else m) for pid, (p, m) in self.people.items()}
        moves = []
        for level, text, p in relationship_plan_lines(plan, shown, dry_run=not self.done):
            pair = [normalize_id(x) for x in _REMOVE_RE.findall(text) for x in x]
            if pair and len({key for _on, _entry, key in self._removable(*pair)}) > 1:
                text = (f'If that {"is" if self.done else "would be"} wrong, take it out by hand. There are other ties between {self.who(pair[0])} '
                        f'and {self.who(pair[1])}, and the command that removes a tie would take them all.')
            if '--fix-reciprocal' in text:
                text += ' It does so in the whole archive, for every tie that is on one record only.'
            by = {normalize_id(c) for c in _CLAIM_WORDS_RE.findall(text)}
            moves.append({'text': text, 'path': self._under_root(p) if p else None,
                          # One left with nothing behind it is his to take off or to keep.
                          'check': level == 'warning' or ('still lists' if self.done else 'would still list') in text,
                          'fact': self.fact(by.pop()) if len(by) == 1 else None})
        own = self._typed_ties()
        return moves, own + self._ties_elsewhere()

    def _new_text(self) -> str:
        """The new record as `fha person new` writes one, with a list for its ties."""
        text = f'{render_stub_content(self.second, self._name(self.second))}\n' + render_person_body_scaffold(
            self._name(self.second))
        text = text.replace('\n---\n', '\nrelationships: []\n---\n', 1)
        kept_out = self.restricted()
        if kept_out:
            text, refusal = frontmatter_with_field(
                self.people[self.second][0], text, parse_frontmatter_strict(text) or {}, 'restricted',
                [f'restricted: {kept_out if kept_out == "true" else yaml_inline(kept_out)}'], PERSON_FRONTMATTER_KEY_ORDER)
            if refusal:
                raise _Refused('cannot-edit', refusal)
        return text

    def restricted(self) -> str | None:
        """What keeps the first person out of all that is shared (SPEC §19), and
        so a new record made from theirs: their own `restricted:`, or that of a
        record merged into theirs, which counts for them too."""
        return self._kept_out(self.first) if self.new else None

    def _kept_out(self, whose: str) -> str | None:
        """What marks one of the two as kept out of what is shared: the
        strongest `restricted:` of their record and those merged into it.
        `by-request` is the one no option lifts (SPEC §21), then comes a word
        of his, then `true`."""
        marks = []
        for pid in [whose, *sorted(gone for gone, kept in self.names_mean.survivors.items() if kept == whose)]:
            row = self._rows('SELECT path FROM persons WHERE id = ?', pid)
            meta = self.people[pid][1] if pid in self.people else self._meta(
                self.root / self._rel(row[0]['path'])) if row else {}
            value = meta.get('restricted')
            if value in (None, False, '', 'false'):
                continue
            # One that reads as a list or as fields restricts, and says no word to copy.
            marks.append('true' if value is True or isinstance(value, (list, dict)) else str(value))
        return min(marks, key=lambda mark: (mark.strip().lower() != 'by-request', mark.strip().lower() == 'true'), default=None)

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
        # Once he has said that they died, a death read by elimination counts too.
        died = self._died(named_only=not self.confirm_deceased)
        mark = normalize_living(self.people[self.second][1].get('living')) or 'unknown'
        if not died or mark == 'false':
            return []
        return [f'{self.who(self.second)} {"is" if self.done else "would be"} marked as no longer living, because of this fact: '
                f'{_short_fact(self.fact(died[0]))}.']

    def _death_in_doubt(self) -> str | None:
        """An accepted death that moves and may be the second person's, when it
        does not change their mark."""
        if normalize_living(self.people[self.second][1].get('living')) == 'false' or self.living():
            return None
        for cid, fact in self.facts.items():
            if fact['type'] in DEATH_CLAIM_TYPES and fact['status'] == 'accepted' and not fact['negated']:
                reading = claim_death_reading(self.after[cid], self.names_mean)
                if self.second in (*reading.by_elimination, *reading.unscoped) or (
                        reading.unsure and not self._parts(cid)[self.first] - {'deceased'}):
                    return cid
        return None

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

    def photos(self) -> dict:
        """The photos that show the first person by what is in the file, for him
        to go through: no photo is ever changed here (SPEC §20 rule 7).

        `photos` carry the person's id as a keyword. With `--photos` those
        that only the records that go use are apart, in `photos_likely_theirs`,
        with the commands that change the keyword. `photos_by_face` have no
        such keyword, only a name on a face. A photo that carries his name
        only because its record lists him is not here: it goes with the record.

        The photo list says who is in a photo once for all its versions (its
        back, a copy), by the surest sign on any of them. So what is on each
        file is asked of its own keywords and faces, never of `via`. The
        records count for the whole photo, whichever version they use."""
        out: dict = {'photos': [], 'photos_likely_theirs': [], 'photos_by_face': [], 'photos_known': False}
        catalog = open_photo_catalog(self.root)
        if catalog is None:
            return out
        out['photos_known'] = True
        marks = ','.join('?' * len(self.ids))
        gone = {sid for sid, r in self.records.items() if r['follows']}
        with contextlib.closing(catalog):
            marked: dict[str, tuple[str | None, set[str]]] = {}
            for path, group, word in catalog.execute(
                    'SELECT p.path, p.group_id, LOWER(TRIM(k.keyword)) FROM photo_people x JOIN photos p ON p.path = x.path '
                    'JOIN photo_keywords k ON k.path = x.path AND LOWER(TRIM(k.keyword)) = LOWER(x.person_ref) '
                    f"WHERE x.person_ref IN ({marks}) ORDER BY p.path", self.ids):
                marked.setdefault(path, (group, set()))[1].add(word)
            faces = self._face_names()
            out['photos_by_face'] = [self._rel(path).removeprefix('MISSING:') for path, in catalog.execute(
                'SELECT DISTINCT x.path FROM photo_people x JOIN photo_face_regions f ON f.path = x.path '
                f"WHERE x.person_ref IN ({marks}) AND f.name IN ({','.join('?' * len(faces))}) ORDER BY x.path", [*self.ids, *faces])
                if path not in marked]
            for path, (group, words) in marked.items():
                shown = self._rel(path).removeprefix('MISSING:')
                if self.with_photos and shown == self._rel(path) and self._only_used_by(catalog, path, group, gone):
                    name, fha = shell_quote(shown), f'{fha_launcher()} photoindex'
                    out['photos_likely_theirs'].append({'path': shown, 'commands': [
                        *(f'{fha} untag-person {name} {fmt_id_display(pid)}' for pid in sorted(words)),
                        f'{fha} tag-person {fmt_id_display(self.second)} --paths {name}']})
                else:
                    out['photos'].append(shown)
        out['photos'].sort()
        return out

    def _face_names(self) -> list[str]:
        """The names that, on a face in a photo, are taken to be the first
        person, as `fha photoindex` takes them (SPEC §20 rule 8): a name in
        `face_tags:` settles whose it is, and one that two people have is nobody's."""
        def owners(sql: str, asked: Iterable[str]) -> dict[str, set[str]]:
            out: dict[str, set[str]] = {}
            asked = list(asked)
            for row in self._rows(sql.format(','.join('?' * len(asked))), *asked):
                if row['name']:
                    out.setdefault(row['name'], set()).add(row['id'])
            return out
        tags = 'SELECT tag AS name, person_id AS id FROM person_face_tags WHERE '
        names = ('SELECT name, id FROM (SELECT name, id FROM persons UNION ALL '
                 'SELECT variant, person_id FROM person_variants) WHERE ')
        his = {name for sql in (tags, names) for name in owners(
            sql + ('person_id' if sql == tags else 'id') + ' IN ({0})', self.ids)}
        tagged, named = owners(tags + 'tag IN ({0})', his), owners(names + 'name IN ({0})', his)
        return sorted(name for name in his if len(who := tagged.get(name) or named[name]) == 1 and who <= set(self.ids))

    def _only_used_by(self, catalog: sqlite3.Connection, path: str, group: str | None, gone: set[str]) -> bool:
        """Whether every record that uses a photo, in any version of it, is one
        of these, and the second person's id is not on it too: then both may be
        in the picture, and only he can tell."""
        versions = catalog.execute('SELECT path, source_id FROM photos WHERE path = ? OR group_id = ?', (path, group)).fetchall()
        users = {normalize_id(str(sid)) for _path, sid in versions if sid}
        if self.files_of is None:
            # A record keeps a path as he typed it, with either slash.
            self.files_of = {}
            for row in self._rows('SELECT source_id, path FROM source_files WHERE path IS NOT NULL'):
                self.files_of.setdefault(file_path_key(row['path']), set()).add(row['source_id'])
        both = False
        for version, _sid in versions:
            users |= self.files_of.get(file_path_key(version.removeprefix('MISSING:')), set())
            both = both or any(self._now(normalize_id(word.strip())) == self.second for word, in catalog.execute(
                'SELECT keyword FROM photo_keywords WHERE path = ?', (version,)))
        return bool(users) and users <= gone and not both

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
        doubt = self._death_in_doubt()
        if doubt:
            living = normalize_living(self.people[self.second][1].get('living')) or 'unknown'
            out.append({'about': 'death', 'text': (
                f'{self.who(self.second)} {"is still" if self.done else "would still be"} marked `living: {living}`, because this '
                f'fact does not say outright who died: {_short_fact(self.fact(doubt))}. If it was {self.who(self.second)}, '
                f'run{"" if self.done else " afterwards"}:'),
                'command': f'fha person set-living {fmt_id_display(self.second)} false'})
        mark = None if self.new else self._kept_out(self.first)
        if mark and not self._kept_out(self.second):
            living = normalize_living(self.people[self.second][1].get('living')) or 'unknown'
            later = living != 'false' and not self.living()
            out.append({'about': 'shared', 'text': (
                f'{self.who(self.first)} is kept out of everything you share (`restricted: {mark}`) and '
                f'{self.who(self.second)} is not, so these facts will show in what you share, as '
                f"{self.who(self.second)}'s{', once they are no longer taken to be living' if later else ''}."), 'command': None})
        folders = self.folders()
        if folders:
            one = len(folders) == 1
            out.append({'about': 'folder', 'text': (
                f'{"This folder is" if one else "These folders are"} named after the children of the people in '
                f'{"it" if one else "them"}, and the split changes who those are: {"; ".join(folders)}. '
                f'{"It keeps its name" if one else "They keep their names"} until you run this afterwards:'),
                'command': 'fha views brackets --fix'})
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

    def _lost_children(self) -> set[tuple[str, str]]:
        """Each (parent, child) with the first person in it that no accepted
        fact gives any more once the facts have moved."""
        rests: dict[tuple[str, str], set[str | None]] = {}
        for row in self._rows("SELECT person_id, other_id, claim_id FROM relationships WHERE rel = 'child' AND "
                              '(person_id = ? OR other_id = ?)', self.first, self.first):
            rests.setdefault((row['person_id'], row['other_id']), set()).add(row['claim_id'])
        return {pair for pair, facts in rests.items() if facts <= set(self.facts)}

    def folders(self) -> list[str]:
        """The couple folders whose `[children]` the split makes out of date: the
        first person's, that of a parent of theirs, or the receiver's."""
        lost = self._lost_children()
        near = {self.first, self.second, *(parent for parent, _child in lost)}
        out = []
        for folder in couple_folder_dirs(self.root):
            inside = {row['person_id'] for row in self._rows(
                "SELECT person_id, path FROM person_files WHERE kind = 'profile' AND instr(path, ?)", folder.name)
                if self._rel(row['path']).startswith(f'people/{folder.name}/')}
            if not inside & near:
                continue
            asked = sorted(inside | {self.first})
            ties = self._rows("SELECT person_id, other_id, claim_id FROM relationships WHERE rel = 'child' AND "
                              f"person_id IN ({','.join('?' * len(asked))})", *asked)

            def children(divided: bool) -> list[str]:
                def now(pid: str, cid: str | None) -> str:
                    return self.second if divided and pid == self.first and cid in self.facts else pid
                pairs = {(now(t['person_id'], t['claim_id']), now(t['other_id'], t['claim_id'])) for t in ties}
                return sorted(bracket_given_name(self._name(child)) for child in {
                    child for parent, child in pairs if parent in inside and child not in inside})
            if children(True) != children(False):
                out.append(folder.name)
        return out

    def summary_lines(self, twins: dict[str, dict]) -> list[dict]:
        """The **Parents:**, **Married:** and other lines he wrote at the top of
        a page (SPEC §16) that the split makes wrong, on the first person's
        page and on the page of a parent or child they lose, and those on the
        receiver's page that lack what they get. They are his and stay. `lint` says whether `fha lint` reports the line (E013, W104): it
        reads those of curated pages, by the ids in them."""
        lost, source_of = self._lost_children(), claim_source_lookup(self.conn)
        out = [] if self.new else self._lines_that_miss(twins, source_of)
        for pid in dict.fromkeys([self.first, *sorted(p for pair in lost for p in pair)]):
            if pid not in self.people:
                path = self.root / self._rel(self._rows('SELECT path FROM persons WHERE id = ?', pid)[0]['path'])
                self.people[pid] = path, self._meta(path)
            path, meta = self.people[pid]
            curated = str(meta.get('tier') or '') == 'curated'
            for i, label, part in hand_summary_parts(self._text(path)):
                linked = {self._now(x) for x in extract_token_ids(part)}
                named = {resolve_typed_ref(target, self.names_mean, want='P') for target, *_ in extract_wikilinks(part)}
                gone = [p for p in sorted((linked | named) - {None}) if (
                    (p, pid) if label == 'Parents' else (pid, p)) in lost] if label in ('Parents', 'Children') else []
                bare = [sid for sid in dict.fromkeys(cited_source_ids(part, source_of))
                        if pid == self.first and label and self._stops_resting(label, sid)]
                said = [*([f'lists {" and ".join(self._name(p) for p in gone)}'] if gone else []),
                        *(f'cites {self._title(sid)}' for sid in bare)]
                if said:
                    out.append({'path': self._under_root(path), 'line': i + 1, 'text': f'{label}: {", and ".join(said)}',
                                'lint': curated and bool(bare or linked & set(gone))})
        return out

    def _lines_that_miss(self, twins: dict[str, dict], source_of: Callable[[str], str | None]) -> list[dict]:
        """The summary lines of the receiver that a moved fact makes incomplete:
        a parent, child or spouse it gives them who is not on the line, or a
        birth or death where no fact of theirs stood behind the line before."""
        path, _meta = self.people[self.second]
        lines: dict[str, tuple[int, set[str | None], set[str], str]] = {}
        for i, label, part in hand_summary_parts(self._text(path)):
            if label:
                at, people, cited, words = lines.get(label, (i, set(), set(), ''))
                lines[label] = (at, people | {self._now(x) for x in extract_token_ids(part)} | {
                    resolve_typed_ref(target, self.names_mean, want='P') for target, *_ in extract_wikilinks(part)},
                    cited | set(cited_source_ids(part, source_of)), f'{words} {_plain_name(part)}')
        going = {cid for cid, f in self.facts.items() if f['status'] == 'accepted' and not f['negated']
                 and twins.get(cid, {}).get('result') != 'superseded'}
        gets: dict[str, list[str]] = {}
        for label, rel in ('Parents', 'parent'), ('Children', 'child'), ('Married', 'spouse'):
            gets[label] = list(dict.fromkeys(r['other_id'] for r in self._rows(
                'SELECT other_id, claim_id FROM relationships WHERE person_id = ? AND rel = ? AND other_id NOT IN '
                '(SELECT other_id FROM relationships WHERE person_id = ? AND rel = ?) ORDER BY other_id',
                self.first, rel, self.second, rel) if r['claim_id'] in going))
        out = []
        for label, (i, people, cited, words) in lines.items():
            said = [f'does not list {self._name(p)}' for p in gets.get(label, ())
                    if p not in people and _plain_name(self._name(p)) not in words]
            if label in ('Born', 'Died'):
                kinds = _SUMMARY_FACTS[label]
                had = any(claim_is_own_vital(self.conn, self.second, r['id'], r['type']) for r in self._rows(
                    "SELECT DISTINCT c.id, c.type FROM claims c JOIN claim_persons p ON p.claim_id = c.id WHERE p.person_id = ? "
                    f"AND c.status = 'accepted' AND c.type IN ({','.join('?' * len(kinds))})", self.second, *kinds))
                rests = dict.fromkeys(self.facts[cid]['source_id'] for cid in self.facts if cid in going
                                      and self.facts[cid]['type'] in kinds
                                      and claim_is_own_vital(self.conn, self.first, cid, self.facts[cid]['type']))
                said += [f'does not cite {self._title(sid)}' for sid in rests if not had and sid not in cited]
            if said:
                out.append({'path': self._under_root(path), 'line': i + 1, 'text': f'{label}: {", and ".join(said)}',
                            'lint': False})
        return out

    def _stops_resting(self, label: str, sid: str) -> bool:
        """Whether every fact in a record that stood behind one of the first
        person's summary lines goes to the second."""
        behind = {r['id'] for r in self._rows(
            "SELECT id, type FROM claims WHERE source_id = ? AND status = 'accepted' AND type IN "
            f"({','.join('?' * len(_SUMMARY_FACTS[label]))}) AND id IN (SELECT claim_id FROM claim_persons WHERE "
            'person_id = ? UNION SELECT claim_id FROM claim_role_people WHERE person_id = ?)',
            sid, *_SUMMARY_FACTS[label], self.first, self.first)
            if label in ('Parents', 'Children') or claim_is_own_vital(self.conn, self.first, r['id'], r['type'])}
        return bool(behind) and behind <= set(self.facts)

    def _title(self, sid: str) -> str:
        row = self._rows('SELECT title FROM sources WHERE id = ?', sid)
        return f'{row[0]["title"] if row else "a record"} [{fmt_id_display(sid)}]'

    def plan(self, claims: list[str], sources: list[str]) -> dict:
        """The whole plan, refusals first."""
        self.choose(claims, sources)
        self.read_records()
        self._refuse_living()
        twins = self.twins()
        events, other_events = self.events()
        self.following = {x['path'] for x in (*self.records.values(), *events) if x['follows']}
        ties, typed = self.ties(twins)
        summary = self.summary_lines(twins)
        apart = {(x['path'], x['line']) for x in summary}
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
                      'living': self.living(), 'restricted': self.restricted()},
            'stays': {'ties': typed, 'links': self.links(), 'own_fields': self.own_fields(),
                      'summary_lines': summary,
                      'notes': [n for n in self.notes() if (n['path'], n['line']) not in apart],
                      'events': other_events, **self.photos()},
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
        two = [self.first, *([] if split.new else [self.second])]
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
                guess = self._estimate_for_rules(noted)
                if re.fullmatch(r'\d{4}', guess['date']):
                    guess['date'] += '~'        # a year he put down himself is no closer than "about"
                dated.append((noted, guess))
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


class _Writing:
    """What a split writes, worked out in memory from the plan: the text of
    every file, none of them saved yet.

    Each file is read back and held against what it said: every field and every
    fact has to mean the same, but for the second person in the places the plan
    gives them. A form of writing the tools do not know is a refusal, never a
    guess. A line that reads as it did is his and is left alone, also where it
    names the second person."""

    def __init__(self, split: _Split, data: dict) -> None:
        self.split, self.data, self.moves = split, data, data['moves']
        self.first, self.second = split.first, split.second
        self.name = split._name(self.second)
        self.path = split.people[self.second][0]
        self.today = datetime.date.today().isoformat()
        names = data['names'] or {}
        self.owner = names.get('means')
        self.pins: dict[str, list[dict]] = {}
        for use in names.get('pin', ()):
            self.pins.setdefault(use['path'], []).append(use)
        self.pinned = {_plain_name(use['name']) for uses in self.pins.values() for use in uses}
        # A fact the receiver has already from this record, and the one it repeats.
        self.aside = {f['id']: f['twin']['claim'] for f in self.moves['facts']
                      if f.get('twin') and f['twin']['result'] == 'superseded'}
        self.links_to_second = re.compile(
            rf'\[\[([^\[\]|#]*?){re.escape(self.second)}((?:#[^\[\]|]*)?)((?:\\?\|[^\[\]]*)?)\]\]', re.I)

    def files(self) -> dict[Path, tuple[str | None, str]]:
        """{path: (the text it has, the text it gets)}, None for a file that is
        not there yet."""
        split = self.split
        out: dict[Path, tuple[str | None, str]] = {self.path: (None, self._new_record())} if split.new else {}
        for item in self.moves['records']:
            out[split.root / item['path']] = self._record(item)
        for item in self.moves['events']:
            out[split.root / item['path']] = self._event(item)
        others = {*split.tie_edits, *(split.root / rel for rel in self.pins), split.people[self.first][0], self.path}
        for path in sorted(others - set(out)):
            out[path] = self._other(path)
        if not self.data['not_same_person']['already']:
            path, before, after = self._decision()
            out[path] = before, after
        return {path: texts for path, texts in out.items() if texts[0] != texts[1]}

    def _cannot(self, path: Path, key: str) -> _Refused:
        return _Refused('cannot-edit', f'{self.split._under_root(path)}: `{key}:` is written in a way the tools cannot '
                                       'change, so this split cannot be made yet. Write it as a plain list with one '
                                       'entry on each line, run `fha index`, then try again.')

    # ── One file of each kind ─────────────────────────────────────────────────

    def _record(self, item: dict) -> tuple[str, str]:
        path = self.split.root / item['path']
        before = self.split._text(path)
        text = self._pin(item['path'], _with_his_endings(before, self.split.texts[item['id']]))
        for cid, theirs in self.aside.items():
            if self.split.facts[cid]['source_id'] == item['id']:
                text = _with_his_endings(text, self._put_aside(path, text, cid, theirs))
        text = self._ours(before, self._people(path, text, item, SOURCE_FRONTMATTER_KEY_ORDER))
        self._check(path, before, text, item)
        return before, text

    def _event(self, item: dict) -> tuple[str, str]:
        path = self.split.root / item['path']
        before = self.split._text(path)
        text = self._ours(before, self._people(path, self._pin(item['path'], before), item, EVENT_FIELD_ORDER))
        self._check(path, before, text, item)
        return before, text

    def _other(self, path: Path) -> tuple[str, str]:
        """Somebody's record whose ties change, the first person's own, which
        gets the note, or a file with a bare name to pin."""
        before = text = self.split._text(path)
        edit = self.split.tie_edits.get(path)
        if edit:
            if edit['before'] != before:
                raise _changed(self.split.root, path)
            text = _with_his_endings(before, edit['after'])
        text = self._pin(self.split._under_root(path), text, before if edit else None)
        if path == self.split.people[self.first][0]:
            text = self._note(text, 'this record held two people. These facts are about '
                                    f'[[{self.second}|{self.name}]] and are on that record now')
        elif path == self.path:
            if self.moves['living']:
                text = self._no_longer_living(path, text)
            first = self.split._name(self.first)
            text = self._note(text, f'the record of [[{self.first}|{first}]] held two people. These facts came from it')
        text = self._ours(before, text)
        self._check(path, before, text, ties=bool(edit))
        return before, text

    def _no_longer_living(self, path: Path, text: str) -> str:
        lines = text.split('\n')
        top = frontmatter_fence_span(lines)
        at = frontmatter_key_line_indexes(lines, 1, top[1], 'living')
        if len(at) == 1 and (found := re.fullmatch(r'(living\s*:\s*)[^\s#]+(\s*(?:\s#.*)?)', lines[at[0]])):
            lines[at[0]] = f'{found[1]}false{found[2]}'
            return '\n'.join(lines)
        text, refusal = frontmatter_with_field(path, text, parse_frontmatter_strict(text) or {}, 'living',
                                               ['living: false'], PERSON_FRONTMATTER_KEY_ORDER)
        if refusal:
            raise self._cannot(path, 'living')
        return text

    def _put_aside(self, path: Path, text: str, cid: str, theirs: str) -> str:
        """A moved fact marked superseded today, as `fha claim --status
        superseded` marks one, its notes naming the receiver's own."""
        lines = text.splitlines()
        block = _find_claims_block(lines)
        facts = claims_in_text(text) or []
        _indent, spans = _claim_spans(lines, *block) if block else ('', [])
        n = next((n for n, c in enumerate(facts) if isinstance(c, dict) and normalize_id(str(c.get('id') or '')) == cid), None)
        if n is None or len(facts) != len(spans):
            raise self._cannot(path, 'status')
        item = lines[slice(*spans[n])]
        blank = []
        while not item[-1].strip():
            blank.append(item.pop())
        inner = re.match(r'\s*-\s+', item[0])[0]
        margin = ' ' * len(inner)
        key = re.compile(rf'(?:{re.escape(inner)}|{margin})(["\']?)(\w+)\1\s*:(?=\s|$)')

        def places() -> dict[str, int]:
            return {found[2]: i for i, line in enumerate(item) if (i == 0 or not line.startswith(inner))
                    and (found := key.match(line))}

        def put(field: str, value: str, after: str) -> None:
            at = places()
            if field in at:
                line = item[at[field]]
                kept, _comment = _split_inline_comment(line)
                item[at[field]] = f'{key.match(line)[0]} {value}{line[len(kept.rstrip()):]}'
            else:
                item.insert(at[after] + 1, f'{margin}{field}: {value}')
        if 'status' not in places():
            raise self._cannot(path, 'status')
        put('status', 'superseded', '')
        put('reviewed', self.today, 'status')
        put('reviewed_by', 'human', 'reviewed')
        said, at = self._aside_note(theirs), places()
        if 'notes' not in at:
            item.append(f'{margin}notes: {yaml_inline(said)}')
        else:
            i = at['notes']
            stop = next((j for j in sorted(at.values()) if j > i), len(item))
            while stop > i + 1 and (not item[stop - 1].strip() or item[stop - 1].startswith('#')):
                stop -= 1
            head = key.match(item[i])[0]
            value, comment = _split_inline_comment(item[i][len(head):])
            old = [line.strip() for line in str(facts[n].get('notes') or '').strip().split('\n')]
            if re.fullmatch(r'\s*[|>][-+0-9]*\s*', value) and stop > i + 1:
                # His paragraphs stay as they are laid out, and this is one more line.
                deep = re.match(r'\s*', next(line for line in item[i + 1:stop] if line.strip()))[0]
                item.insert(stop, f'{deep}{said}')
            elif len(old) > 1:
                # Paragraphs between quotes: a block keeps them apart.
                item[i:stop] = [f'{head} |', *(f'{margin}  {line}'.rstrip() for line in (*old, said))]
            else:
                item[i:stop] = [f'{head} {yaml_inline(f"{old[0]} {said}".strip())}'
                                f'{"  " + comment if comment and stop == i + 1 else ""}']
        lines[slice(*spans[n])] = [*item, *blank]
        return '\n'.join(lines)

    @staticmethod
    def _aside_note(theirs: str) -> str:
        return f'Superseded by {fmt_id_display(theirs)}, the same fact from this record.'

    def _new_record(self) -> str:
        """As `fha person new` writes one, with the ties and the mark the facts give it."""
        edit = self.split.tie_edits.get(self.path)
        text = edit['after'] if edit else self.split._new_text().replace('\nrelationships: []\n', '\n', 1)
        if self.moves['living']:
            text = text.replace('\nliving: unknown\n', '\nliving: false\n', 1)
        first = self.split._name(self.first)
        text = self._note(text, f'this record was made from the one of [[{self.first}|{first}]], which held two people. '
                                'These facts came from it')
        return convert_written_links('', text, self.split.writes_links)

    def _note(self, text: str, said: str) -> str:
        """The note both records get, where the split is found again by whoever
        wonders. It is for the owner alone, so it stays out of what is shared."""
        def listed(items: list[dict]) -> str:
            return ', '.join(fmt_id_display(x['id']) for x in items) or 'none'
        note = ('<!-- private -->\n'
                f'Split on {self.today}: {said}: {listed(self.moves["facts"])}. '
                f'Records they are in: {listed(self.moves["records"])}. Reason: {self.data["reason"]}\n'
                '<!-- /private -->')
        lines = text.split('\n')
        top = frontmatter_fence_span(lines)
        lines, _made, _old = append_paragraph_to_section(
            lines, top[1] + 1, 'Research Notes', note, '\r' if lines[0].endswith('\r') else '',
            is_placeholder=person_section_is_unfilled)
        return _with_his_endings(text, '\n'.join(lines))

    def _decision(self) -> tuple[Path, str | None, str]:
        """The list of pairs that are two different people, with these two on it."""
        data, problem = read_dismissed_file(self.split.root)
        if data is None:
            raise _Refused('cannot-edit', problem)
        path = cooccur_dismissed_paths(self.split.root)[0]
        entry = {'persons': [self.first, self.second], 'date': self.today}
        return (path, self.split._text(path) if path.exists() else None,
                json.dumps({**data, NOT_SAME_PERSON_KEY: [*data.get(NOT_SAME_PERSON_KEY, ()), entry]}, indent=2) + '\n')

    # ── A bare name that would mean two people ────────────────────────────────

    def _pin(self, rel: str, text: str, numbered: str | None = None) -> str:
        """The id it means now on each line of the plan's list. The numbers are
        those of `numbered`, when that is not `text`; a line that is gone since
        had its tie taken off."""
        uses = self.pins.get(rel)
        if not uses:
            return text
        lines = text.splitlines(keepends=True)
        where = _line_map(numbered, text) if numbered is not None else lambda n: n
        for use in uses:
            at = where(use['line'])
            line = lines[at - 1] if at else ''
            pinned = _pinned(line, _plain_name(use['name']), self.owner)
            if at and pinned != line:
                lines[at - 1] = pinned
            elif numbered is None:
                raise self._cannot(self.split.root / rel, f'line {use["line"]}')
        return ''.join(lines)

    # ── The second person in a header ─────────────────────────────────────────

    def _people(self, path: Path, text: str, item: dict, order: tuple[str, ...]) -> str:
        if item['follows']:
            for key in dict.fromkeys(f['field'] for f in item['fields']):
                text = _with_his_endings(text, self._hand_over(path, text, key))
        elif not item['already_listed']:
            text = _with_his_endings(text, self._join(path, text, order))
        return text

    def _hand_over(self, path: Path, text: str, key: str) -> str:
        """One field, or the household, with the second person where the first was."""
        lines = text.splitlines()
        inner = 'person' if key == 'household' else dict(SOURCE_PERSON_ENTRY_LISTS).get(key)
        if key == 'household':
            start = next((i for i, line in enumerate(lines) if line.strip().lower() == '## household'), len(lines))
            end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith('## ')), len(lines))
        else:
            start, end = self._field(path, lines, key)
        entry = re.compile(rf'^(\s*(?:-\s+)?(["\']?){inner}\2\s*:\s*)(.*)$' if inner else r'^(\s*-()\s+)(.*)$')
        out, seen = lines[:start], False
        there = not inner and self._listed_both(text, key)
        for i in range(start, end):
            line = lines[i]
            found = re.match(r'^([^:]*()?:\s*)(.*)$', line) if i == start and not inner else entry.match(line)
            if found and found[3].strip():
                value, _comment = _split_inline_comment(found[3])
                now = self._instead(value.strip(), there)
                if now != value.strip():
                    if not inner and i > start:
                        if seen or there:
                            continue            # once on a list is enough
                        seen = True
                    line = found[1] + now + value[len(value.rstrip()):] + found[3][len(value):]
            out.append(line)
        return '\n'.join([*out, *lines[end:]])

    def _field(self, path: Path, lines: list[str], key: str) -> tuple[int, int]:
        """Where a top-level field begins and ends."""
        top = frontmatter_fence_span(lines)
        at = frontmatter_key_line_indexes(lines, 1, top[1], key)
        if len(at) != 1:
            raise self._cannot(path, key)
        return at[0], frontmatter_value_end(lines, at[0], top[1])

    def _listed_both(self, text: str, key: str) -> bool:
        """Whether a list has the second person already, so the first only comes off."""
        return self.split._names(link_field_refs((parse_frontmatter_strict(text) or {}).get(key)), self.second)

    def _instead(self, value: str, there: bool = False) -> str:
        """One entry, or a list of them in square brackets, with the second
        person, who is on it already when it is `there`."""
        def one(entry: str) -> str:
            return (_rewrite_ref_item(entry, self.split.token, fmt_id_display(self.second))
                    if _resolve_person_item(entry, self.split.names_mean) == self.first else entry)
        if _ONE_LINK_RE.fullmatch(value) or not (value.startswith('[') and value.endswith(']')):
            return one(value)
        items, out = _split_flow_items(value[1:-1]), []
        for entry in items:
            now = one(entry)
            if now == entry or not there and not any(_resolve_person_item(x, None) == self.second for x in out):
                out.append(now)
        return value if out == items else f'[{", ".join(out)}]'

    def _join(self, path: Path, text: str, order: tuple[str, ...]) -> str:
        """The second person at the end of `people:`, in the form the list has."""
        lines = text.splitlines()
        top = frontmatter_fence_span(lines)
        if not frontmatter_key_line_indexes(lines, 1, top[1], 'people'):
            text, refusal = frontmatter_with_field(
                path, '\n'.join([*lines, '']), parse_frontmatter_strict(text) or {}, 'people',
                link_list_lines('people', [self.second], {self.second: self.name}), order)
            if refusal:
                raise self._cannot(path, 'people')
            return text
        start, end = self._field(path, lines, 'people')
        item = yaml_link_item(self.second, self.name)
        key, rest = re.match(r'^([^:]*:)(.*)$', lines[start]).groups()
        value, _comment = _split_inline_comment(rest)
        beside, value = rest[len(value.rstrip()):], value.strip()
        if value in ('', '[]', '~', 'null') or value.startswith('#'):
            if value in ('[]', '~', 'null'):
                lines[start] = key + beside
            dash = next((m[1] for m in (re.match(r'^(\s*)-(?:\s|$)', line) for line in lines[start + 1:end]) if m), '  ')
            lines.insert(end, f'{dash}- {item}')
        elif value.startswith('[') and value.endswith(']') and not _ONE_LINK_RE.fullmatch(value):
            lines[start] = f'{key} {value[:-1].rstrip().rstrip(",")}, {item}]{beside}'
        elif value[0] in '[{|>&*':
            if not _ONE_LINK_RE.fullmatch(value):
                raise self._cannot(path, 'people')
            lines[start] = f'{key} ["{value}", {item}]{beside}'
        else:
            lines[start] = f'{key} [{value}, {item}]{beside}'
        return '\n'.join(lines)

    # ── The lines written here ────────────────────────────────────────────────

    def _ours(self, before: str, text: str) -> str:
        """The links to the second person as this archive writes links. An entry
        that gave the first one's name in full gives the second one's; other
        words he put on a link stay, and so does every link he had."""
        name = self.name if not set(self.name) & set('"\\|[]') else None

        def link(found: re.Match) -> str:
            stem, heading, shown = found.groups()
            if name and _plain_name(shown.lstrip('\\|')) == _plain_name(self.split._name(self.first)):
                shown = shown[:shown.index('|') + 1] + name
            return f'[[{self.path.stem if stem else fmt_id_display(self.second)}{heading}{shown}]]'
        old, lines = before.splitlines(), text.splitlines(keepends=True)
        was = {j: old[i] for i, j in _pairs(old, text.splitlines())}
        for j, line in enumerate(lines):
            his = was.get(j, '')
            if line.rstrip('\r\n') != his:
                lines[j] = self.links_to_second.sub(lambda m, his=his: m[0] if m[0] in his else link(m), line)
        return convert_written_links(before, ''.join(lines), self.split.writes_links)

    # ── Read back ─────────────────────────────────────────────────────────────

    def _meant(self, value: object, key: str = '', passes: bool = False) -> object:
        """What a field or a fact says, with whoever it names in place of the
        way they are written. With `passes`, as it should read once the second
        person has taken the place of the first."""
        if key == 'roles' and isinstance(value, dict):
            return {part: self._meant(who, 'persons', passes) for part, who in value.items()}
        if key in _PERSON_KEYS and not (isinstance(value, list) and any(isinstance(v, dict) for v in value)):
            who = [resolve_typed_ref(ref, self.split.names_mean, want='P') or ref for ref in link_field_refs(value)]
            if passes and self.second in who:
                return [p for p in dict.fromkeys(who) if p != self.first]
            return list(dict.fromkeys(self.second if passes and p == self.first else p for p in who))
        if isinstance(value, dict):
            return {k: self._meant(v, str(k), passes) for k, v in value.items()}
        if isinstance(value, list) and len(value) == 1 and isinstance(value[0], list) and len(value[0]) == 1:
            value = f'[[{value[0][0]}]]'            # a link with no quotes round it, as YAML reads it
        if isinstance(value, list):
            return [self._meant(v, key, passes) for v in value]
        if isinstance(value, str) and self.owner:
            # A bare name and the id it gets here are the same person.
            for name in self.pinned:
                value = _pinned(value, name, self.owner).replace('"', '')
        return value

    def _check(self, path: Path, before: str, after: str, item: dict | None = None, ties: bool = False) -> None:
        """Refuse a file that would not say what the plan says it does. `ties`
        are checked where they are worked out (`plan_relationship_changes`)."""
        follows = bool(item) and item['follows']
        old, new = parse_frontmatter_strict(before) or {}, parse_frontmatter_strict(after) or {}
        want = {key: self._meant(value, key, follows and key in _PASSING_KEYS) for key, value in old.items()}
        if item and not follows and not item['already_listed']:
            want['people'] = [*(want.get('people') or []), self.second]
        if path == self.path and self.moves['living']:
            want['living'] = 'false'
        got = {key: self._meant(value, key) for key, value in new.items()}
        if path == self.path and 'living' in got:
            want['living'], got['living'] = normalize_living(want.get('living')), normalize_living(got['living'])
        for key in dict.fromkeys((*want, *got)):
            if (key not in want or key not in got or want[key] != got[key]) and not (ties and key == 'relationships'):
                raise self._cannot(path, key)
        facts, now = claims_in_text(before) or [], claims_in_text(after) or []
        for fact, is_now in zip(facts, now):
            moves = isinstance(fact, dict) and normalize_id(str(fact.get('id') or '')) in self.split.facts
            want, got = self._meant(fact, '', moves), self._meant(is_now)
            theirs = self.aside.get(normalize_id(str(fact.get('id') or ''))) if isinstance(fact, dict) else None
            if theirs and isinstance(got, dict):
                want |= {'status': 'superseded', 'reviewed': self.today, 'reviewed_by': 'human',
                         'notes': f'{fact.get("notes") or ""} {self._aside_note(theirs)}'}
                want, got = ({**c, 'reviewed': str(c.get('reviewed')), 'notes': ' '.join(str(c.get('notes')).split())}
                             for c in (want, got))
            if want != got:
                raise self._cannot(path, 'persons')
        if len(facts) != len(now):
            raise self._cannot(path, 'persons')

        def household(text: str, passes: bool) -> list:
            return [(self._meant(row['person'], 'person', passes), row['answers'])
                    for row in (read_household(text)[0] or {}).get('rows', ())]
        if household(before, follows) != household(after, False):
            raise self._cannot(path, 'person')


def _pinned(line: str, key: str, pid: str) -> str:
    """A line of a header or a list of facts with an id behind each bare `key`:
    `[[Thomas Hartley]]` or the name alone becomes `"[[p-…|Thomas Hartley]]"`."""
    def link(found: re.Match) -> str:
        target, heading, shown = found[1], found[2] or '', found[3] or f'|{found[1].strip()}'
        if _plain_name(target) != key:
            return found[0]
        new = f'[[{fmt_id_display(pid)}{heading}{shown}]]'
        # On its own it needs the quotes, or YAML reads the brackets as lists.
        alone = re.search(r'(?:^|[\[{,]|:\s|-\s)\s*$', line[:found.start()]) and re.match(
            r'\s*(?:[,\]}]|\s#|$)', line[found.end():])
        return f'"{new}"' if alone else new
    line = re.sub(r'\[\[([^\[\]|#]+)(#[^\[\]|]*)?(\\?\|[^\[\]]*)?\]\]', link, line)
    words = r'\s+'.join(map(re.escape, key.split()))
    return re.sub(rf'((?:^|[\[{{,]|:\s|-\s)\s*)(["\']?)({words})\2(?=\s*(?:[,\]}}]|\s#|$))',
                  lambda m: f'{m[1]}"[[{fmt_id_display(pid)}|{m[3]}]]"', line, flags=re.I)


# ── Keeping what he wrote as he wrote it ──────────────────────────────────────

def _pairs(old: list[str], new: list[str]) -> Iterator[tuple[int, int]]:
    """The lines (from 0) that stand for each other in two versions of a text."""
    start = 0
    while start < min(len(old), len(new)) and old[start] == new[start]:
        start += 1
    tail = 0
    while tail < min(len(old), len(new)) - start and old[-1 - tail] == new[-1 - tail]:
        tail += 1
    yield from ((i, i) for i in range(start))
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(
            None, old[start:len(old) - tail], new[start:len(new) - tail]).get_opcodes():
        if tag == 'equal' or tag == 'replace' and i2 - i1 == j2 - j1:
            yield from ((start + i, start + j) for i, j in zip(range(i1, i2), range(j1, j2)))
    yield from ((len(old) - n, len(new) - n) for n in range(tail, 0, -1))


def _with_his_endings(before: str, after: str) -> str:
    """`after`, whose line endings an edit made alike, with the ending each line
    of his had, and the usual one of the file on a new line."""
    kept, old, new = before.splitlines(keepends=True), before.splitlines(), after.splitlines()
    ends = [line[len(bare):] for line, bare in zip(kept, old)]
    usual = next(filter(None, ends), '\n')
    at = {j: i for i, j in (zip(range(len(old)), range(len(new))) if len(old) == len(new) else _pairs(old, new))}
    out = [line + ((ends[at[j]] if j in at else '') or usual) for j, line in enumerate(new)]
    if out and ends and not ends[-1]:
        out[-1] = new[-1]
    return ''.join(out)


def _line_map(before: str, after: str) -> Callable[[int], int | None]:
    """Where a line of `before` stands in `after`, both from 1; None when it is gone."""
    at = {i + 1: j + 1 for i, j in _pairs(before.splitlines(), after.splitlines())}
    return at.get


def _point_at_lines_now(data: dict, split: _Split, files: dict[Path, tuple[str | None, str]]) -> None:
    """The line numbers of the plan as they are once the files are written."""
    maps: dict[tuple[str, bool], Callable[[int], int | None]] = {}
    by_path = {r['path']: sid for sid, r in split.records.items()}

    def put_right(places: Iterable[dict], rel: str | None = None, moved: bool = False) -> None:
        for place in {id(p): p for p in places}.values():
            path = rel or place['path']
            texts = files.get(split.root / path)
            if not texts or not place['line']:
                continue
            if (path, moved) not in maps:
                before = split.texts[by_path[path]] if moved and path in by_path else texts[0]
                maps[path, moved] = _line_map(before, texts[1])
            place['line'] = maps[path, moved](place['line']) or place['line']
    for item in (*data['moves']['records'], *data['moves']['events']):
        put_right([*item['fields'], *item['stay_fields']], item['path'])
    put_right([*data['stays']['notes'], *data['stays']['summary_lines']])
    names = data['names'] or {}
    # A name is looked for in a record as it is with the facts moved.
    put_right([use for kind in ('pin', 'prose', 'unclear') for use in names.get(kind, ())], moved=True)


# ── Saving ────────────────────────────────────────────────────────────────────

def _changed(root: Path, path: Path) -> _Refused:
    return _Refused('changed-since', f'{path.relative_to(root).as_posix()} was changed while this split was being '
                                     'worked out, so the split was not made. Run `fha index`, then the same command '
                                     'again.')


def _save(root: Path, files: dict[Path, tuple[str | None, str]]) -> None:
    """Write every file, or leave every file as it was."""
    def now(path: Path) -> str | None:
        try:
            return read_text_exact(path)
        except FileNotFoundError:
            return None

    def put_back(path: Path, before: str | None, after: str, times: tuple[int, int] | None) -> None:
        there = now(path)
        if there == before:
            return                                   # it was never written
        if there != after:
            raise OSError('another program has changed it since')
        if before is None:
            path.unlink()
        else:
            write_text_exact_atomic(path, before)
            os.utime(path, ns=times)                 # as old as it was, so the index still counts
    undo: list = []
    try:
        for path, (before, _after) in files.items():
            if now(path) != before:
                raise _changed(root, path)
        for path, (before, after) in files.items():
            make_folder_for(path.parent, undo)
            if now(path) != before:                  # he may have saved it a moment ago
                raise _changed(root, path)
            stat = path.stat() if before is not None else None
            times = (stat.st_atime_ns, stat.st_mtime_ns) if stat else None
            undo.append((f'put back {path.relative_to(root).as_posix()}',
                         lambda p=path, b=before, a=after, t=times: put_back(p, b, a, t)))
            write_text_exact_atomic(path, after)
    except BaseException as why:
        failed = run_undo_steps(undo)
        back = ('Every file was put back, so nothing changed.' if not failed else
                could_not_undo(failed, 'copy those files back from a backup, and run `fha lint`.'))
        if isinstance(why, _Refused):
            raise _Refused(why.status, why.message if not failed else f'{why.message} {back}') from None
        if isinstance(why, (OSError, UnicodeDecodeError)):
            raise _Refused('failed', f'The split was not made, because a file could not be written: {why}. '
                                     f'{back}') from None
        print(f'ERROR: The split was not made, because it was stopped. {back}', file=sys.stderr)
        raise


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
    still = 'still say' if data['status'] == 'done' else 'would still say'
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
        out.append(f'These {still} {first}: {_field_list(item["stay_fields"])}.')
    return out


def _render_top(data: dict) -> list[str]:
    counts, second, done = data['counts'], data['second'], data['status'] == 'done'
    goes = f'a new record for {second["name"]}' if second['new'] else \
        f'{second["name"]} [{fmt_id_display(second["id"])}]'
    return [f'{_count(counts["facts"], "fact")} in {_count(counts["records"], "record")} {"moved" if done else "would move"} from '
            f'{data["person"]["name"]} [{fmt_id_display(data["person"]["id"])}] to {goes}'
            f'{f" [{fmt_id_display(second['id'])}]" if done and second["new"] else ""}.',
            *(['Both have the same name. That is allowed: each has an id of its own.']
              if person_name_key(second['name']) == person_name_key(data['person']['name']) else []),
            *([] if done else ['This is only the plan. Nothing has been changed.']), f'Your reason: {data["reason"]}']


def _render_look_first(data: dict) -> list[str]:
    out = []
    for item in data['look_first']:
        if data['status'] == 'done' and item['about'] not in ('living', 'folder', 'shared', 'death'):
            continue                             # that was for before he decided
        out.append(f'  {item["text"]}')
        if item['command']:
            out.append(f'    {item["command"]}')
    return ['LOOK FIRST', *out] if out else []


def _render_dates(data: dict) -> list[str]:
    """The dates no one life can hold, what is left of them first."""
    dates, first, second = data['dates'], data['person']['called'], data['second']['called']
    done = data['status'] == 'done'

    def part(fact: dict) -> str:
        if fact['estimate'] and fact['part']:
            return f'on the record of {first if fact["part"] == "stays" else second}'
        return _PART_WORDS[fact['part']]

    def listed(items: list[dict]) -> list[str]:
        return [line for item in items for line in (f'    {item["text"]}', *(
            f'      {_short_fact(fact)}, {"moved" if done and fact["part"] == "moves" else part(fact)}' for fact in item['facts']))]

    if done:
        if not dates['first'] and not dates['second']:
            return []
        return ['THE DATES THAT STILL DO NOT FIT', *(line for side, who in (('first', first), ('second', second))
                                                     if dates[side] for line in (f'  {who}:', *listed(dates[side]))),
                '  One of the records may simply have a wrong date. To see both lives:',
                f'    fha compare {fmt_id_display(data["person"]["id"])} {fmt_id_display(data["second"]["id"])}']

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
    done = data['status'] == 'done'
    out = ['WHAT MOVED' if done else 'WHAT WOULD MOVE']
    for record in moves['records']:
        out.append(f'  {record["title"]} [{fmt_id_display(record["id"])}]')
        for fact in (f for f in moves['facts'] if f['source'] == record['id']):
            out.append(f'    {_fact_line(fact)}')
            out += [f'      {line}' for line in _twin_lines(fact, second, done)]
        out += [f'    {line}' for line in _place_line(data, record)]
    for event in moves['events']:
        out.append(f'  Event: {event["title"]} [{fmt_id_display(event["id"])}]')
        out += [f'    {line}' for line in _place_line(data, event)]
    if moves['ties']:
        out += ['  Family ties:', *_tie_lines(moves['ties'])]
    out += [f'  {line}' for line in moves['living']]
    if data['second']['new'] and not moves['living'] and not any(x['about'] == 'death' for x in data['look_first']):
        # `fha lint` asks this about anyone born long ago (W173).
        out += [f'  Nothing here says that {second} has died, so the new record {"says" if done else "would say"} '
                '`living: unknown`, and what you share treats them as living. If they have died, run'
                f'{"" if done else " afterwards"}:', f'    fha person set-living {fmt_id_display(data["second"]["id"])} false']
    if moves['restricted']:
        mark = f'restricted: {moves["restricted"]}'
        out.append(f'  {first} is kept out of everything you share (`{mark}`), so the new record {"has" if done else "would get"} '
                   f'the same line, and {second} is kept out too. If {second} may be shared, ' + (
                       f'run{"" if done else " afterwards"}:' if moves['restricted'] == 'true' else
                       f'open the new record{"" if done else " afterwards"} and take that line out.'))
        if moves['restricted'] == 'true':
            out.append(f'    fha person restrict {fmt_id_display(data["second"]["id"])} --off')
    names = data['names']
    if names and names['pin']:
        out += [f'  [[{names["name"]}]] written without an id {"no longer says" if done else "would no longer say"} which one. '
                f'{"Here" if len(names["pin"]) == 1 else f"In these {len(names['pin'])} places"} it {"got" if done else "would get"} the id '
                f'it {"meant until now" if done else "means now"}, {fmt_id_display(names["means"])}:', *_place_lines(names['pin'])]
    out.append(f'  {first} and {second} are already noted as two different people. Your reason '
               f'{"is" if done else "would go"} on both records with the date.'
               if data['not_same_person']['already'] else
               f'  {first} and {second} are noted as two different people. Your reason is on both records with the '
               'date, under Research Notes, in a part that stays out of what you share.' if done else
               f'  {first} and {second} would be noted as two different people, and your reason would go on both '
               'records with the date.')
    return out


def _twin_lines(fact: dict, second: str, done: bool) -> list[str]:
    twin = fact.get('twin')
    if not twin:
        return []
    both = [f'  This one: {_short_fact(fact)}', f'  Theirs:   {_short_fact({**twin, "id": twin["claim"]})}']
    if twin['match'] == 'maybe':
        return [f'May be the same as a fact {second} has from this record. It {"moved" if done else "moves"} as it is.', *both]
    if twin['result'] == 'superseded':
        return [f'{second} has this already from this record. This one {"is" if done else "would be"} kept as superseded, with a note '
                'naming the other.', *both]
    return [f'{second} has this already from this record, but only as {twin["status"]}, and this one is accepted, '
            f'so it {"moved" if done else "moves"} as it is.', *both, f'This sets the other aside afterwards: `{twin["command"]}`']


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
    stays, names, done = data['stays'], data['names'] or {}, data['status'] == 'done'
    first, second = data['person']['called'], data['second']['called']
    out: list[str] = []
    if stays['own_fields']:
        out += [f'  On the record of {first}:',
                *(f'    {_FIELD_WORDS[f["field"]]}: {f["value"]}' for f in stays['own_fields'])]
    if stays['ties']:
        out.append('  Ties with no fact behind them. For one that belongs to '
                   f'{second}, run its commands{"" if done else " after the split"}:')
        for tie in stays['ties']:
            kind = f'{tie["type"]}{", a guess" if tie["guess"] else ""}'
            out.append(f'    {tie["name"]} ({kind})' if tie['on'] == data['person']['id'] else
                       f'    On the record of {tie["name"]}: {first} ({kind})')
            out += [f'      {line}' for line in (*tie['commands'], *tie['by_hand'])]
    if stays['links']:
        # Most are written on both facts: one line says it.
        once = {(x['rel'], frozenset((x['from']['id'], x['to']['id']))): x for x in reversed(stays['links'])}
        out += [f'  Facts that point at each other, and {"are now" if done else "would then be"} about two people:',
                *(line for x in reversed(once.values())
                  for line in (f'    {_short_fact(x["from"])}', f'      {x["rel"]} {_short_fact(x["to"])}'))]
    if stays['events']:
        out += [f'  Events that name {first} and rest on a record that {"moved" if done else "moves"}:',
                *(f'    {e["title"]} [{fmt_id_display(e["id"])}]' for e in stays['events'])]
    for lint, lead in ((True, 'and `fha lint` reports them until you change them:'),
                       (False, 'for you to change. `fha lint` does not report these:')):
        lines = [x for x in stays['summary_lines'] if x['lint'] == lint]
        if lines:
            out.append(f'  Lines you keep at the top of a page that {"are no longer" if done else "would no longer be"} '
                       f'right. They are yours, so the split leaves them as they are, {lead}')
            for path in dict.fromkeys(x['path'] for x in lines):
                out += [f'    {path}', *(f'      line {x["line"]}: {x["text"]}' for x in lines if x['path'] == path)]
    if stays['notes']:
        out.append('  What you wrote:')
        for path in dict.fromkeys(n['path'] for n in stays['notes']):
            out += [f'    {path}', *(f'      line {n["line"]}: {n["text"]}' for n in stays['notes']
                                     if n['path'] == path)]
    for key, lead in (('prose', f'in your own words {"now leads" if done else "would lead"} to nobody. Say which one you mean:'),
                      ('unclear', 'leads to nobody even now, because more than one person has the name:')):
        for name in dict.fromkeys(use['name'] for use in names.get(key, ())):
            out += [f'  [[{name}]] {lead}', *_place_lines([use for use in names[key] if use['name'] == name])]
    theirs = stays['photos_likely_theirs']
    if theirs:
        out.append(f'  {_count(len(theirs), "photo")} marked with {first}, used only by records that '
                   f'{"went" if done else "go"} to {second}. The split changes no photo. '
                   f'{"Run" if done else "After the split, run"} this first, so that the photo list knows the split (it reads only photos that changed):')
        out += [f'    {fha_launcher()} photoindex', f'  Then, for each photo that shows {second}, run its commands:']
        for photo in theirs:
            out += [f'    {photo["path"]}', *(f'      {command}' for command in photo['commands'])]
        out.append(f'  Until you run them, such a photo still shows under {first}.')
    if stays['photos_by_face']:
        out += [f'  {_count(len(stays["photos_by_face"]), "photo")} with a name on a face that is taken to be {first}:',
                *_photo_lines(stays['photos_by_face'])]
    if stays['photos']:
        out += [f'  {_count(len(stays["photos"]), "photo")} marked with {first}:', *_photo_lines(stays['photos'])]
    elif not stays['photos_known']:
        out.append('  Photos are not looked at, because there is no photo list yet. `fha photoindex` makes one.')
    return ['WHAT STAYS, FOR YOU TO LOOK AT', *out] if out else []


def _render_next(data: dict) -> list[str]:
    """What to run once the split is made: the pages that show either life."""
    around = ' '.join(fmt_id_display(data[who]['id']) for who in ('person', 'second'))
    return ['NEXT', f'  fha views refresh --around {around}',
            '    writes both timelines and lists of sources again.']


def render(data: dict) -> str:
    """The plan as he reads it: what he should see first, whether the
    dates fit, the two lives side by side, what moves, what stays. Each part is
    a list of lines, empty when it has nothing to say. Once the split is made
    the two lives are left out, and the same parts say what was done."""
    parts = [part(data) for part in (
        (_render_top, _render_moves, _render_look_first, _render_dates, _render_stays, _render_next)
        if data['status'] == 'done' else
        (_render_top, _render_look_first, _render_dates, _render_lives, _render_moves, _render_stays))]
    # "the new Thomas Hartley" is written small, as it stands in most sentences.
    return '\n\n'.join('\n'.join(re.sub(r'^( *)the new ', r'\1The new ', line) for line in lines)
                       for lines in parts if lines)
