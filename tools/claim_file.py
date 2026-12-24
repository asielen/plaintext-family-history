#!/usr/bin/env python3
"""
claim_file.py - `fha claim new --from-file`: the new people and facts of many
records, written in one go (TOOLING §3b).

An assistant that has read a day's records writes what it found into one YAML
file, and this puts it into the archive:

    - source: s-4f5f215e60
      new_people:
        bride: {name: Margaret A. Cole, sex: F, birth: about 1850}
      facts:
        - type: marriage
          value: Thomas Hartley married Margaret A. Cole in Fairview
          date: February 1871
          role: {spouse: [p-de957bcda1, bride]}

HOW A RUN GOES, in `run_claims_from_file`:
  1. Read the file. Each entry keeps its line, so a mistake can name it.
  2. Look through the archive once (`_Drafts`).
  3. Work out every record in memory (`work_out`). A person is made by
     `person.run_new` and a fact by `claim.run_claim_new`, the functions behind
     the two single commands, so checks, defaults and texts are theirs. A
     record with a mistake waits as a whole. When all are known, each two
     people taken as the couple of a marriage are looked at again
     (`couples_again`): a later record, or a fact with a mistake in it, may
     say that they are father and daughter. Where such a couple is in the
     archive already, or was given its parts, a line says so
     (`couples_who_are_family`).
  4. Look for people whose names are close to the new ones, in the archive and
     among the new ones themselves (`close_names`). Nobody waits for that: it
     is said, for the reader to judge.
  5. Note the new ids in the file, as `id:` on each person and fact.
  6. Write each record (`_write`): its new people, then the source.

Step 5 is what makes a second run safe. Whatever stops step 6, the ids are in
the file, and the next run leaves alone what the archive has under them. The
same goes for a run that was taken back: `fha undo` leaves the file as it is.

A long run holds nobody up (`_lib.let_others_in`): other commands write while
it works the records out, and every few seconds between two that it writes.

Only the owner accepts a fact, so everything here is `suggested`.

`claim.py` calls this and hands over its own `run_claim_new`, so the two files
do not import each other.
"""

from __future__ import annotations

import contextlib
import dataclasses
import datetime
import difflib
import functools
import itertools
import re
import sqlite3
import tempfile
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path

import yaml

from _lib import (
    EXIT_CLEAN, EXIT_FAILURE, EXIT_WARNINGS, FRONT_RE, KIN_INDEX_TABLES, SOURCE_FRONTMATTER_KEY_ORDER,
    VITAL_SUBJECT_ROLES, IdsInUse, RecordedKin, Result, ai_pass_lines, append_file_entry_to_record, claim_person_pids,
    claim_pids_in_role, claim_role_pairs, claim_spouse_pids, claims_in_text, clean_role_word, fha_launcher, file_stamp,
    find_people_by_name, find_person_record_path, format_edtf_error, frontmatter_edit_problem, id_type_of,
    index_manifest_path, is_placeholder_name, is_valid_id, link_field_refs, list_person_file, listing_people_once,
    locate_claim_records, normalize_date, normalize_id, open_index_quietly, parse_filename, person_name_key,
    prepare_place_registry, read_path_manifest, read_places_registry, read_text_exact, reapply_newline,
    record_display_names, recorded_kin_between, resolve_typed_ref, result_fail, role_meaning, role_near_miss,
    safe_load_yaml, same_file_stamp, scan_ids_in_tree, shell_flag, unreadable_people_note, walk_files, write_text_exact_atomic,
    between_two_parts, have_turn_back, let_others_in, not_for_undo,
)
from find import close_names, close_to_each_other
from person import NewPeople, run_new

# The keys of the file: the flags of the single commands, with `_` for a dash.
_RECORD_KEYS = ('source', 'new_people', 'facts', 'ai_pass')
_PERSON_KEYS = ('name', 'sex', 'gender', 'birth', 'birth_place', 'death', 'death_place',
                'surname', 'force', 'id')
_FACT_KEYS = ('type', 'value', 'date', 'place', 'place_text', 'persons', 'role', 'subtype', 'negated',
              'confidence', 'information', 'evidence', 'anchor', 'notes', 'status', 'id')
_PASS_KEYS = ('by', 'task', 'date', 'note')

# The facts that make two people parent and child, or brother and sister.
_KIN_FACTS = ('birth', 'relationship')

# How many people of a close name are listed for one new person. A new person
# with one common word for a name is close to everybody who has it.
_CLOSE_NAMES = 5


# ── Reading the file ─────────────────────────────────────────────────────────

def _read_yaml(text: str) -> yaml.Node | None:
    """The file as YAML nodes, which know their place in it. Every value stays
    the words typed: `1871` is no number and `no` no False. The quick parser
    counts wrong after a byte-order mark and explains a mistake less well, so
    the other one reads such a file."""
    if hasattr(yaml, 'CBaseLoader') and not text.startswith('\ufeff'):
        with contextlib.suppress(yaml.YAMLError):
            return yaml.compose(text, Loader=yaml.CBaseLoader)
    return yaml.compose(text, Loader=yaml.BaseLoader)


def _is_empty(node: yaml.Node) -> bool:
    """Nothing after the key, or YAML's own words for nothing. An assistant
    writes `null` for "not known"; kept as typed it would stand in the record
    as a word. In quotes it is a word."""
    return not node.value or (isinstance(node, yaml.ScalarNode) and node.style in (None, '')
                              and node.value in ('null', 'Null', 'NULL', '~'))


def _typed(node: yaml.Node) -> Iterator[tuple[str, str]]:
    """Every key with a plain value, anywhere in an entry."""
    pairs = node.value if isinstance(node, yaml.MappingNode) else (
        [(None, item) for item in node.value] if isinstance(node, yaml.SequenceNode) else [])
    for key, value in pairs:
        if key is not None and isinstance(value, yaml.ScalarNode):
            yield str(key.value), value.value
        yield from _typed(value)


def _new_people_of(node: yaml.Node) -> tuple[str, list[yaml.Node]]:
    """A record's source and the words its new people go by, before anything
    in it is checked. ('', []) for an entry that is not written as a record."""
    fields = {str(key.value).replace('-', '_'): value for key, value in node.value} \
        if isinstance(node, yaml.MappingNode) else {}
    source, people = fields.get('source'), fields.get('new_people')
    if not (isinstance(source, yaml.ScalarNode) and isinstance(people, yaml.MappingNode)):
        return '', []
    return normalize_id(source.value.strip()), [label for label, _person in people.value]


def _line_now(line: int) -> str:
    """A line named inside a message. Noting the ids may move it, so
    `_count_lines_again` fills in the number (no YAML file holds a \\0)."""
    return f'\0{line}\0'


def _couple(claim: dict) -> list[str]:
    """Whom a claim makes a couple. Nobody, when it says they never married or
    was set aside."""
    if claim.get('negated') in (True, 'true') or claim.get('status') not in ('accepted', 'suggested'):
        return []
    if VITAL_SUBJECT_ROLES.get(claim.get('type')) == 'spouse':
        return sorted(claim_spouse_pids(claim))
    return sorted(claim_pids_in_role(claim, 'spouse')) if claim.get('type') == 'relationship' else []


def _one_spouse(claim: dict, one: str, other: str, part: str) -> str:
    """The `--role` flags that leave a marriage one of its couple and give the
    other a part. Everybody else is named with theirs, since `--role` replaces
    all of them. '' when somebody is named without a p-id: a flag cannot."""
    roles: dict[str, list[str]] = {'spouse': []}
    if not all(resolve_typed_ref(ref, None, want='P') for ref in link_field_refs(claim.get('persons'))):
        return ''
    for word, value in (claim.get('roles') or {}).items():
        people = [resolve_typed_ref(ref, None, want='P') for ref in link_field_refs(value)]
        if not all(people):
            return ''
        meant = role_near_miss(word)            # a brother on a marriage stays a brother
        word = meant if meant not in (None, 'sibling') else re.sub(r'[\s-]+', '_', clean_role_word(word).lower())
        married = role_meaning(word) == 'spouse'
        roles.setdefault(word, []).extend(p for p in people if not (married and p == other))
    if not any(one in people for word, people in roles.items() if role_meaning(word) == 'spouse'):
        roles['spouse'].append(one)
    if part == 'parent' or not any(other in people for people in roles.values()):
        roles.setdefault(part, []).append(other)
    return ' '.join(f'--role {word}:{",".join(dict.fromkeys(people))}' for word, people in roles.items() if people)


class _Mistake(Exception):
    """Something in the file that keeps its record waiting: the line and why."""

    def __init__(self, node: yaml.Node, why: str) -> None:
        super().__init__(why)
        self.line = node.start_mark.line + 1


@dataclasses.dataclass
class _Record:
    """One record of the file, and what is worked out for it."""
    node: yaml.Node
    line: int
    sid: str = ''
    title: str = ''
    state: str = ''                 # 'new' until it is 'written'; 'in' already; or it 'waits'
    why: list[tuple[int, str]] = dataclasses.field(default_factory=list)            # (line, reason)
    notes: list[tuple[int, str, str]] = dataclasses.field(default_factory=list)     # (line, level, text)
    people: list[dict] = dataclasses.field(default_factory=list)
    facts: list[dict] = dataclasses.field(default_factory=list)
    ids: list[tuple[yaml.Node, str]] = dataclasses.field(default_factory=list)      # to note in the file
    path: Path | None = None        # the source, as it was read and as it will be
    before: str = ''
    after: str = ''
    stubs: list[tuple[Path, str]] = dataclasses.field(default_factory=list)
    leans_on: list[_Record] = dataclasses.field(default_factory=list)   # whose new people it names
    follows: _Record | None = None  # the record before it of the same source: `before` holds its facts

    def wait(self, why: str, line: int | None = None) -> None:
        self.state = 'waits'
        self.why.append((line or self.line, why))

    def wait_with_others(self) -> bool:
        """Wait when a record that this one needs does not go in."""
        def out(other: _Record) -> bool:
            return other.state not in ('new', 'written', 'in')

        gone = next(filter(out, self.leans_on), None)
        if gone is not None:
            self.wait(f'it names a new person of {gone.sid}, and that record waits.')
        elif self.follows is not None and out(self.follows):
            self.wait(f'the record of line {_line_now(self.follows.line)} adds to {self.sid} as well and comes first, '
                      'and that record waits.')
        else:
            return False
        return True


# ── Working out the records ──────────────────────────────────────────────────

class _Drafts:
    """The records of one file, worked out in memory. What the archive is asked
    is looked up here once, however many records there are."""

    def __init__(self, root: Path, text: str, drafts: Path, records: list[_Record], staging: Path,
                 new_claim: Callable[..., Result], in_hand: Callable, dry_run: bool) -> None:
        self.root, self.text, self.records, self.staging = root, text, records, staging
        self.new_claim, self.in_hand, self.dry_run = new_claim, in_hand, dry_run
        self.wrong: list[_Mistake] = []                 # the mistakes of the record in hand
        self.ids_before = scan_ids_in_tree(root, but=drafts)
        self.ids = IdsInUse(root, walked=self.ids_before)
        self.sources: dict[str, Path] = {}
        for path in sorted(walk_files(root / 'sources', suffix='.md')):
            parsed = parse_filename(path)
            if parsed and parsed.get('id_type') == 'S':
                self.sources.setdefault(parsed['id_str'], path)
        typed = [pair for record in records for pair in _typed(record.node)]
        self.unreadable: list[str] = []
        self.named = find_people_by_name(
            root, [value.strip() for key, value in typed if key == 'name'], unreadable=self.unreadable)
        self.named_here: dict[str, list[str]] = {}      # `person_name_key` -> 's-…/bride', …
        self.labels: dict[str, tuple[_Record, str]] = {}    # 's-…/bride' -> the record, the p-id
        # 's-…/bride' -> the records that call a new person that.
        self.called: dict[str, list[_Record]] = {}
        for record in {id(r.node): r for r in records}.values():
            sid, words = _new_people_of(record.node)
            for word in dict.fromkeys(str(label.value) for label in words):
                self.called.setdefault(f'{sid}/{word}', []).append(record)
        self.kin_facts_of: dict[str, list[dict]] = {}   # p-id -> the births and relationships that name them
        self.families: dict[tuple[str, ...], RecordedKin | None] = {}   # what `family` found
        # The marriages whose couple was filled in, with the claim and what makes it.
        self.couples: list[tuple[_Record, yaml.Node, dict, Callable[..., Result]]] = []
        self.noted = Counter(normalize_id(value) for key, value in typed if key == 'id')
        self.seen: set[int] = set()
        self._index: tuple | None = None
        self._places: dict | None = None

    def index(self) -> tuple:
        if self._index is None:
            self._index = open_index_quietly(self.root, KIN_INDEX_TABLES)
        return self._index

    def places(self) -> dict:
        if self._places is None:
            registry = read_places_registry(self.root)
            self._places = {'registry': registry, 'prepared': prepare_place_registry(registry[0])}
        return self._places

    def kin_facts(self, a: str, b: str) -> list[dict]:
        return [*self.kin_facts_of.get(a, ()), *self.kin_facts_of.get(b, ())]

    def hand(self, record: _Record, text: str) -> object:
        return self.in_hand(path=record.path, text=text, ids=self.ids, index=self.index, places=self.places,
                            kin_facts=self.kin_facts)

    def close(self) -> None:
        if self._index is not None and self._index[0] is not None:
            self._index[0].close()

    def somebody_gone(self, record: _Record) -> bool:
        """Wait when somebody whom the facts name is not in the archive any
        more. Others have written since the record was worked out, and one of
        them may have taken back the command that made that person."""
        new = {person['id'] for r in (record, *record.leans_on) for person in r.people if person['new']}
        named = {pid: fact['line'] for fact in reversed(record.facts) if fact['new']
                 for pid in claim_person_pids(fact['claim']) if pid not in new}
        for pid, line in named.items():
            path = find_person_record_path(self.root, pid)
            if path is None or not path.is_file():      # another name for them is another file
                path = find_person_record_path(self.root, pid, unreadable=[])
                list_person_file(self.root, pid, path)
            if path is None:
                record.wait(f'{pid} was taken out of the archive while this ran. Bring them back, or name '
                            'somebody else.', line)
        return record.state == 'waits'

    # Reading an entry. A mistake goes on the list, so one run names them all.

    def mistake(self, node: yaml.Node, why: str) -> None:
        self.wrong.append(_Mistake(node, why))

    def fields(self, node: yaml.Node, keys: tuple[str, ...], what: str, needed: tuple[str, ...]
               ) -> dict[str, yaml.Node]:
        if not isinstance(node, yaml.MappingNode):
            raise _Mistake(node, f'{what} is written as `key: value` lines. The keys are: {", ".join(keys)}.')
        out: dict[str, yaml.Node] = {}
        for key_node, value in node.value:
            key = str(key_node.value).replace('-', '_')
            if key not in keys:
                near = difflib.get_close_matches(key, keys, 1)
                self.mistake(key_node, f'`{key_node.value}` is not a key of {what}. ' + (
                    f'Did you mean `{near[0]}`? ' if near else '') + f'The keys are: {", ".join(keys)}.')
            elif key in out:
                self.mistake(key_node, f'`{key}` is there twice in {what}. Keep one.')
            elif _is_empty(value):
                self.mistake(key_node, f'`{key}` is empty. Fill it in, or leave the line out.')
            out.setdefault(key, value)
        for key in needed:
            if key not in out:
                self.mistake(node, f'{what} needs `{key}`.')
        return {key: value for key, value in out.items() if key in keys}

    def word(self, node: yaml.Node) -> str:
        """One value as typed. YAML ends an unquoted value at ` #`, which would
        lose the rest of a sentence unseen, so that is a mistake. An id is one
        word, and may have a name beside it as a comment."""
        if not isinstance(node, yaml.ScalarNode):
            self.mistake(node, 'a single value belongs here, not a list or more keys.')
            return ''
        rest = self.text[node.end_mark.index:].split('\n', 1)[0]
        if (node.style in (None, '') and rest.strip().startswith('#')
                and not re.fullmatch(r'[a-z]-\S+', node.value, re.I)):
            self.mistake(node, 'YAML reads what follows the # as a comment and leaves it out. Put the '
                               'whole value in quotes, or the comment on a line of its own.')
        return node.value.strip()

    def yes(self, node: yaml.Node | None) -> bool:
        said = 'false' if node is None else self.word(node).lower()
        if said not in ('true', 'false'):
            self.mistake(node, f'{said!r} is neither true nor false.')
        return said == 'true'

    def noted_id(self, entry: yaml.Node, node: yaml.Node | None, kind: str) -> str | None:
        """The id an earlier run noted on an entry, checked. Here too: an entry
        written with YAML's & and * has no place of its own for one."""
        if id(entry) in self.seen or self.text[entry.start_mark.index] in '&!':
            raise _Mistake(entry, 'each new person and each fact is written out in full, without & or *.')
        self.seen.add(id(entry))
        if node is None:
            return None
        noted = normalize_id(self.word(node))
        if not is_valid_id(noted) or id_type_of(noted) != kind:
            raise _Mistake(node, f'`id` is for the tool: it notes the new {kind.lower()}-id here. '
                                 'Take this line out.')
        if self.noted[noted] > 1:
            raise _Mistake(node, f'{noted} stands on two entries of this file. The tool notes an id on '
                                 'each entry it writes: take it off the one that was copied.')
        return noted

    def not_elsewhere(self, node: yaml.Node, noted: str, where: str) -> None:
        """Refuse an id noted earlier that the archive knows, but not where
        this run would write it: that would bring back something taken out."""
        if noted in self.ids_before:
            raise _Mistake(node, f'{noted} is in the archive already, but not {where}. It may have been '
                                 'moved, set aside or taken out since, so it is not written again. If it '
                                 'should be, take this `id` line out.')

    # One record.

    def work_out(self, record: _Record) -> None:
        """Fill `record` from its entry. Nothing is written yet."""
        self.wrong = []
        labels: dict[str, str | None] = {}      # a new person's word -> p-id, or None for one who waits

        def attempt(work: Callable, *args) -> object:
            try:
                return work(*args)
            except _Mistake as mistake:
                self.wrong.append(mistake)
            except Exception as e:  # noqa: BLE001 - one record never stops the others
                self.mistake(record.node, f'it could not be worked out ({type(e).__name__}: {e}).')
            return None

        fields = attempt(self.fields, record.node, _RECORD_KEYS, 'a record', ('source', 'facts')) or {}
        if 'source' in fields:
            attempt(self.open_source, record, fields['source'])
        people, facts = fields.get('new_people'), fields.get('facts')
        if people is not None and not isinstance(people, yaml.MappingNode):
            self.mistake(people, '`new_people` gives each person a word to call them by in the facts: '
                                 '`bride: {name: Margaret A. Cole, sex: F}`.')
        elif people is not None:
            for label, node in people.value:
                word = str(label.value)
                if word in labels or not re.fullmatch(r'\w[\w .-]*', word) or re.match(r'\w-', word):
                    self.mistake(label, f'`{word}` cannot stand for this person: each one needs a plain '
                                        'word of their own, like `bride`.')
                else:
                    first = self.called.get(f'{record.sid}/{word}', [record])[0]
                    if first.node is not record.node:
                        self.mistake(label, (
                            f'`{word}` is a new person of {record.sid} twice in this file, in the records of '
                            f'line {_line_now(first.line)} and line {_line_now(record.line)}. A later record that '
                            f'names {record.sid}/{word} could mean either: give this one another word, here '
                            'and in the facts about them.'))
                    labels[word] = attempt(self.person, record, word, node)
        if facts is not None and not isinstance(facts, yaml.SequenceNode):
            self.mistake(facts, '`facts` is a list: each fact starts with a dash.')
        elif facts is not None and record.path is not None:
            hand = self.hand(record, record.before)
            there = {normalize_id(str(c.get('id') or '')): c
                     for c in claims_in_text(record.before) or [] if isinstance(c, dict)}
            for node in facts.value:
                attempt(self.fact, record, node, labels, there, hand)
            record.after = hand.text
            if 'ai_pass' in fields:
                attempt(self.add_pass, record, fields['ai_pass'])

        for mistake in sorted(self.wrong, key=lambda m: m.line):
            record.wait(str(mistake), mistake.line)
        for person in record.people:
            if not self.wrong:
                self.labels[f'{record.sid}/{person["label"]}'] = (record, person['id'])
            elif person['new']:                         # nobody else may lean on them
                list_person_file(self.root, person['id'], None)
                self.named_here[person_name_key(person['name'])].pop()
        if not self.wrong:
            record.state = 'new' if record.stubs or record.after != record.before else 'in'

    def open_source(self, record: _Record, node: yaml.Node) -> None:
        sid = record.sid = record.title = normalize_id(self.word(node))
        path = self.sources.get(sid)
        if path is None:
            raise _Mistake(node, f'{sid!r} is not a source here. ' + (
                'No source record has this id: check it with `fha find`.' if is_valid_id(sid)
                else 'The ids of sources look like s-fa1234567b.'))
        record.follows = next((r for r in reversed(self.records) if r.path == path and r.state == 'new'), None)
        try:
            record.before = record.follows.after if record.follows else read_text_exact(path)
            front = FRONT_RE.match(record.before)
            meta = safe_load_yaml(front.group(1)) if front else None
        except (OSError, UnicodeDecodeError, yaml.YAMLError):
            meta = None
        if not isinstance(meta, dict):
            raise _Mistake(node, f'{path.name} does not read. Run `fha lint` to see what is wrong with it, '
                                 'mend it, and run this again.')
        record.path, record.title = path, str(meta.get('title') or sid)

    def person(self, record: _Record, label: str, node: yaml.Node) -> str | None:
        """One new person, made by `person.run_new`. Returns the p-id."""
        mistakes = len(self.wrong)
        fields = self.fields(node, _PERSON_KEYS, 'a new person', ('name',))
        given = {key: self.word(value) for key, value in fields.items() if key not in ('id', 'force')}
        if given.get('surname') == '-':                 # as in a list for `fha person new --from-file`
            given['surname'] = ''
        force = self.yes(fields.get('force'))
        noted = self.noted_id(node, fields.get('id'), 'P')
        if len(self.wrong) > mistakes:
            return None
        there = find_person_record_path(self.root, noted) if noted else None
        if there is not None:
            name = record_display_names(self.root, [noted]).get(noted, given['name'])
            record.people.append({**given, 'label': label, 'id': noted, 'name': name, 'new': False,
                                  'line': node.start_mark.line + 1, 'path': there})
            return noted
        if noted:
            self.not_elsewhere(fields['id'], noted, 'as a person')
        key = person_name_key(given['name'])            # '' for a name without a letter in it
        here = self.named_here.setdefault(key, [])
        if here and key and not force and not is_placeholder_name(given['name']):
            there = here[-1].removeprefix(f'{record.sid}/')
            raise _Mistake(node, f'{given["name"]} is a new person of this file already: write `{there}` in '
                                 'the facts and take this one out, or give this one `force: true` if it is '
                                 'somebody else of the same name, as with a father and son.')

        def keep(path: Path, content: str) -> None:
            # The facts are checked against people's files, so this one lies in
            # a temporary folder until the record is written.
            record.stubs.append((path, content))
            (self.staging / path.name).write_text(content, encoding='utf-8', newline='')

        made = run_new(self.root, **given, force=force, person_id=noted, _together=NewPeople(
            ids=self.ids, same_name=lambda name: self.named.get(name, []), keep=keep))
        if not made.ok:
            raise _Mistake(node, made.messages[-1].text + (
                ' In this file: write that p-id in the facts and take this person out, or give them '
                '`force: true`.' if made.data['duplicates'] else ''))
        pid = made.data['person_id']
        list_person_file(self.root, pid, self.staging / record.stubs[-1][0].name)
        here.append(f'{record.sid}/{label}')
        record.people.append({'label': label, 'id': pid, 'new': True, 'line': node.start_mark.line + 1, **given})
        if not noted:
            record.ids.append((node, pid))
        return pid

    def close_names(self) -> str | None:
        """Say whose name is close to a new person's ("Thomas E. Hartley"
        beside "Thomas Hartley"): somebody in the archive, or another new
        person of this file. The comparison is that of `fha find
        --sounds-like`. The same name is caught in `person`; a close one is
        often somebody else, so it holds nothing back. Returns what is to be
        said when the index cannot tell.

        People of this file whom the index has not read count as new here,
        though their files are there: they were made by a run that was killed
        before it could say anything about them."""
        new = [(r, person) for r in self.records for person in r.people if r.state == 'new' or not person['new']]
        if not new:
            return None
        conn, current = self.index()
        try:
            if conn is not None:
                new = [(r, person) for r, person in new if person['new'] or not conn.execute(
                    'SELECT 1 FROM persons WHERE id = ?', (normalize_id(person['id']),)).fetchone()]
            close = None if conn is None else close_names(
                self.root, conn, [person['name'] for _r, person in new], _CLOSE_NAMES)
        except sqlite3.Error:
            close = None
        if not new:
            return None
        self.close_among(new)
        if close is None:
            return ('There is no search index to read, so the new names were not compared with those in the '
                    'archive. Run `fha index`, then `fha find --sounds-like` with a name you want to check.')
        for record, person in new:
            name, found = person['name'], close.get(person['name'], {'people': [], 'more': False})
            for other in found['people']:
                known = ', '.join(filter(None, (
                    other['id'], other['written'] and f'also known as {other["written"]}', other['years'])))
                record.notes.append((person['line'], 'warning', (
                    f'the new {name} has a name close to {other["name"]} ({known}), who is in the archive. '
                    'Nothing was held back.')))
            if found['more']:
                record.notes.append((person['line'], 'warning', (
                    f'more people have a name close to {name}. To see them: {fha_launcher()} find '
                    f'{shell_flag("--sounds-like", name)}')))
        return None if current else (
            'The search index is older than some records, so people added or renamed since then are missing '
            'from the check for close names.')

    def close_among(self, new: list[tuple[_Record, dict]]) -> None:
        """The new people of this file whose names are close to each other. Each
        two are named once, on the line of the one that comes later."""
        alike = close_to_each_other({person['id']: person['name'] for _r, person in new})
        place = {person['id']: n for n, (_r, person) in enumerate(new)}
        for n, (record, person) in enumerate(new):
            earlier = sorted(place[pid] for pid in alike.get(person['id'], ()) if place[pid] < n)
            for other in [new[at][1] for at in earlier[:_CLOSE_NAMES]]:
                known = ', '.join([other['id'], f'line {_line_now(other["line"])}', *(
                    f'{word} {other[key]}' for key, word in (('birth', 'born'), ('death', 'died')) if other.get(key))])
                record.notes.append((person['line'], 'warning', (
                    f'the new {person["name"]} has a name close to {other["name"]} ({known}), who is new in '
                    'this file too. Nothing was held back.')))
            if len(earlier) > _CLOSE_NAMES:
                record.notes.append((person['line'], 'warning', (
                    f'more new people of this file have a name close to {person["name"]}.')))

    def people_of(self, record: _Record, value: yaml.Node, labels: dict[str, str | None]) -> list[str]:
        """The p-ids of a list, or of one value with commas as the flags take
        it. '' stands for a new person who waits: their own mistake says why."""
        found = []
        for node in value.value if isinstance(value, yaml.SequenceNode) else [value]:
            for word in filter(None, map(str.strip, self.word(node).split(','))):
                if word in labels:
                    word = labels[word] or ''
                elif len(self.called.get(word, [])) > 1:
                    both = ' and '.join(f'line {_line_now(r.line)}' for r in self.called[word])
                    self.mistake(node, f'{word!r} could be any of the new people called that in the records of '
                                       f'{both}. Give each a word of their own there, and use the right one here.')
                    word = ''
                elif word in self.labels:
                    other, word = self.labels[word]
                    record.leans_on.append(other)
                elif not re.match(r'[a-z]-', word, re.I) or '/' in word:
                    self.mistake(node, f'{word!r} is neither a p-id nor one of this record\'s new people'
                                 + (f' ({", ".join(labels)})' if labels else '') + '.' + (
                                     ' The record it names comes later in the file, waits, or has nobody '
                                     'called that.' if '/' in word else ''))
                found.append(word)
        return found

    def fact(self, record: _Record, node: yaml.Node, labels: dict[str, str | None],
             there: dict[str, dict], hand) -> None:
        """One fact, added to `hand.text` by `claim.run_claim_new`."""
        mistakes = len(self.wrong)
        fields = self.fields(node, _FACT_KEYS, 'a fact', ('type', 'value'))
        line = node.start_mark.line + 1
        persons = roles = None
        if 'persons' in fields:
            persons = self.people_of(record, fields['persons'], labels)
        if isinstance(fields.get('role'), yaml.MappingNode):
            roles = {}
            for part, people in fields['role'].value:
                if _is_empty(people):
                    self.mistake(part, f'`{part.value}` is empty. Say who it is, or leave the part out.')
                    continue
                roles.setdefault(part.value, []).extend(self.people_of(record, people, labels))
        elif 'role' in fields:
            self.mistake(fields['role'], '`role` says who has which part: '
                                         '`role: {child: p-de957bcda1, parent: [p-…, p-…]}`.')
        given = {key: self.word(value) for key, value in fields.items()
                 if key not in ('persons', 'role', 'negated', 'id')}
        negated = self.yes(fields.get('negated'))
        if given.pop('status', 'suggested') != 'suggested':
            self.mistake(fields['status'], 'only the owner accepts a fact, so a file cannot. Leave `status` '
                         'out: the fact is written as `suggested`, and the owner accepts it with '
                         '`fha claim <c-id> --status accepted`.')
        noted = self.noted_id(node, fields.get('id'), 'C')
        if len(self.wrong) > mistakes or '' in [*(persons or []), *(p for ids in (roles or {}).values() for p in ids)]:
            return
        kind = given.pop('type')
        said = {'type': kind, 'value': given['value'], 'line': line, 'at': node.start_mark.index}
        if noted in there:
            self.remember(there[noted])
            record.facts.append({**said, 'id': noted, 'new': False, 'claim': there[noted]})
            if (str(there[noted].get('type')), str(there[noted].get('value')).strip()) != (kind, given['value']):
                record.notes.append((line, 'warning', f'{noted} is in already and says something else there '
                                     'now. The archive\'s words stay; change them with `fha claim`.'))
            return
        if noted:
            self.not_elsewhere(fields['id'], noted, f'on {record.sid}')
        new_claim = functools.partial(
            self.new_claim, self.root, source_id=record.sid, claim_type=kind, **given, persons=persons,
            roles=roles, negated=negated, status='suggested')
        made = new_claim(claim_id=noted, dry_run=self.dry_run, _in_hand=hand)
        if not made.ok:
            raise _Mistake(node, made.messages[-1].text)
        self.remember(made.data['claim'])
        if not roles and VITAL_SUBJECT_ROLES.get(kind) == 'spouse':
            self.couples.append((record, node, made.data['claim'], new_claim))
        record.facts.append({**said, 'id': made.data['claim_id'], 'new': True, 'claim': made.data['claim']})
        if self.dry_run:
            record.facts[-1]['shown'] = self.fact_lines(made.data['claim'])
        if not noted:
            record.ids.append((node, made.data['claim_id']))
        record.notes += [(line, m.level, m.text) for m in made.messages]

    def remember(self, claim: dict) -> None:
        if claim.get('type') in _KIN_FACTS:
            for pid in claim_person_pids(claim):
                self.kin_facts_of.setdefault(pid, []).append(claim)

    def remember_refused(self) -> None:
        """The births and relationships of the records that wait, as far as they
        can be read. A slip in the date of her birth does not make her father
        her husband. Nothing is written from this: it only makes a couple wait.
        A misspelled word counts as the nearest one, and the line stands in for
        the id."""
        called = {f'{r.sid}/{person["label"]}': person['id'] for r in self.records for person in r.people}

        def near(word: object, words: Iterable[str]) -> str:
            return next(iter(difflib.get_close_matches(str(word).lower().replace('-', '_'), words, 1)), '')

        def fields(node: yaml.Node, keys: tuple[str, ...]) -> dict[str, yaml.Node]:
            return {near(key.value, keys): value for key, value in node.value} \
                if isinstance(node, yaml.MappingNode) else {}

        def people(record: _Record, node: yaml.Node) -> list[str]:
            words = [word.strip() for one in (node.value if isinstance(node, yaml.SequenceNode) else [node])
                     if isinstance(one, yaml.ScalarNode) for word in one.value.split(',')]
            return [called.get(f'{record.sid}/{word}') or called.get(word) or normalize_id(word) for word in words]

        for record in self.records:
            facts = fields(record.node, _RECORD_KEYS).get('facts') if record.state == 'waits' else None
            read = {fact['at'] for fact in record.facts}
            for node in facts.value if isinstance(facts, yaml.SequenceNode) else []:
                given = fields(node, _FACT_KEYS)
                typed = {key: value.value for key, value in given.items() if isinstance(value, yaml.ScalarNode)}
                kind = near(typed.get('type', 'birth'), _KIN_FACTS)
                if kind and node.start_mark.index not in read and isinstance(given.get('role'), yaml.MappingNode):
                    roles: dict[str, list[str]] = {}
                    for part, who in given['role'].value:
                        word = role_near_miss(part.value) or role_meaning(part.value)
                        roles.setdefault(word, []).extend(people(record, who))
                    self.remember({
                        'id': f'line {_line_now(node.start_mark.line + 1)}', 'type': kind, 'status': 'suggested',
                        'subtype': typed.get('subtype'), 'negated': typed.get('negated', '').lower(),
                        'roles': roles, 'persons': [pid for ids in roles.values() for pid in ids]})

    def family(self, a: str, b: str) -> RecordedKin | None:
        """Whether this file or the archive makes two people parent and child,
        or brother and sister. Asked when every record is known, and once for
        each two people."""
        pair = tuple(sorted((a, b)))
        if pair not in self.families:
            self.families[pair] = recorded_kin_between(self.root, *pair, self.kin_facts(*pair), index=self.index())[1]
        return self.families[pair]

    def couples_again(self) -> None:
        """Ask again about everybody who was taken as the couple of a marriage
        because nobody was given a part. A fact further down the file may say
        that the two are father and daughter. Their record waits then, and so
        do those that need it."""
        self.remember_refused()
        for record, node, claim, new_claim in self.couples:
            couple = _couple(claim)
            if record.state == 'new' and len(couple) == 2 and self.family(*couple):
                made = new_claim(dry_run=True, _in_hand=self.hand(record, record.after))
                if not made.ok:
                    record.wait(made.messages[-1].text, node.start_mark.line + 1)
        for record in self.records:
            if record.state == 'new':
                record.wait_with_others()

    def couples_who_are_family(self) -> None:
        """Say where a marriage and a birth or relationship disagree about two
        people, when a fact of this file is one of the two.

        Such a record does not wait. The marriage may have been in the archive
        for years and be the mistake, and then the birth that shows it has to
        get in. The line is said for as long as both facts stand, so the run
        after a killed one says it too."""
        facts = [(record, fact) for record in self.records if record.state != 'waits' for fact in record.facts]
        facts.sort(key=lambda pair: not pair[1]['new'])         # said on the line of a new one, if there is one
        lines = {fact['id']: fact['line'] for _record, fact in facts}
        married: dict[str, dict[str, str]] = {}                 # p-id -> whom they married, and which claim says so

        def marry(cid: str, claim: dict) -> None:
            for a, b in itertools.permutations(_couple(claim), 2):
                married.setdefault(a, {}).setdefault(b, cid)

        def children(claim: dict) -> list[str]:
            """Whose family a fact tells more about."""
            return sorted(claim_pids_in_role(claim, 'child') | claim_pids_in_role(claim, 'sibling')) \
                if claim.get('type') in _KIN_FACTS else []

        for record in self.records:
            for fact in record.facts:
                if record.state != 'waits' or not fact['new']:
                    marry(fact['id'], fact['claim'])
        for pid in {pid for _record, fact in facts for pid in children(fact['claim'])}:
            for claim in self.indexed_couples(pid):
                if claim['id'] not in lines:
                    marry(claim['id'], claim)

        said = set()
        for record, fact in facts:
            couple = _couple(fact['claim'])
            for a, b in [*itertools.combinations(couple, 2),
                         *((pid, other) for pid in children(fact['claim']) for other in married.get(pid, ()))]:
                kin = None if frozenset((a, b)) in said else self.family(a, b)
                if kin and (fact['id'] in kin.claims or {a, b} <= set(couple)):
                    said.add(frozenset((a, b)))
                    marriage = married[a][b]
                    claim = next((f['claim'] for _record, f in facts if f['id'] == marriage), None) \
                        or locate_claim_records(self.root, [marriage]).get(marriage, (None, {}))[1]
                    record.notes.append((fact['line'], 'warning', self.disagree(kin, a, b, marriage, claim, lines)))

    def disagree(self, kin: RecordedKin, a: str, b: str, marriage: str, claim: dict, lines: dict[str, int]) -> str:
        """What is said of a couple who are family, and what the owner can do."""
        names = record_display_names(self.root, [a, b, *kin.parents])
        one = kin.child or a
        other = b if one == a else a
        says = kin.said(a, b, lambda pid: f'{names.get(pid, "")} ({pid})'.strip())
        says = re.sub(r'\bc-\w{10}\b', lambda m: (
            f'{m[0]} on line {_line_now(lines[m[0]])}' if m[0] in lines else m[0]),
            f'{says}, but {marriage} has the two as a couple.')
        flags = _one_spouse(claim, one, other, 'parent' if kin.child else 'witness')
        if claim.get('type') == 'relationship':
            way = (f'reject that fact with `{fha_launcher()} claim {marriage} --status rejected`, and enter anew what '
                   'else it says')
        elif flags:
            way = f'say who did: `{fha_launcher()} claim {marriage} {flags}`'
        else:
            way = f'say who did in {marriage} by hand, since it names somebody without a p-id'
        return (f'{says} Nothing was held back, since either may be the mistake. If they did not marry each other, '
                f'{way}. If they are not '
                f'{"parent and child" if kin.child else "brother and sister"}, correct the fact that says so.')

    def indexed_couples(self, pid: str) -> list[dict]:
        """The marriages and divorces in the index that name one person,
        accepted or not yet reviewed, as far as `_couple` reads them."""
        conn, _current = self.index()
        rows: dict[str, tuple[str, list]] = {}
        with contextlib.suppress(sqlite3.Error):
            for cid, kind, person, role in conn.execute(
                    'SELECT c.id, c.type, x.person_id, x.role FROM claim_persons p JOIN claims c ON c.id = p.claim_id '
                    "JOIN claim_persons x ON x.claim_id = c.id WHERE p.person_id = ? AND c.status IN ('accepted', "
                    "'suggested') AND COALESCE(c.negated, 0) = 0 ORDER BY c.id, x.position", (pid,)) if conn else ():
                rows.setdefault(cid, (kind, []))[1].append((person, role))
        claims = []
        for cid, (kind, named) in rows.items():
            roles: dict[str, list[str]] = {}
            for person, role in claim_role_pairs(named):
                roles.setdefault(role or 'named', []).append(person)
            claims.append({'id': cid, 'type': kind, 'status': 'suggested', 'roles': roles,
                           'persons': [person for person, _role in named]})
        return claims

    def add_pass(self, record: _Record, node: yaml.Node) -> None:
        """Note the assistant's pass (`ai_passes:`, SPEC §14) in the source,
        unless it says so already or the record gains nothing."""
        mistakes = len(self.wrong)
        fields = self.fields(node, _PASS_KEYS, 'an `ai_pass`', ('by',))
        said = {key: self.word(value) for key, value in fields.items()}
        date = normalize_date(said.get('date') or datetime.date.today().isoformat())
        if date is None:
            raise _Mistake(fields['date'], format_edtf_error(said['date']))
        if len(self.wrong) > mistakes or record.after == record.before:
            return
        after = record.after
        lines = ai_pass_lines(date, said['by'], said.get('task', 'claims'), said.get('note'))
        front = FRONT_RE.match(after)
        meta = safe_load_yaml(front.group(1))
        held, new = meta.get('ai_passes') or [], safe_load_yaml('\n'.join(lines))['ai_passes']
        if isinstance(held, list) and new[0] in held:
            return
        if 'ai_passes' in meta:
            after = append_file_entry_to_record(after, lines[1:], key='ai_passes')
        else:                                           # above the first key that comes after it
            order = SOURCE_FRONTMATTER_KEY_ORDER
            later = '|'.join(order[order.index('ai_passes') + 1:])
            spot = re.compile(rf'^(?:{later}):', re.M).search(after, front.start(1), front.end(1))
            at = spot.start() if spot else after.index('---', front.end(1))
            after = after[:at] + reapply_newline('\n'.join(lines) + '\n', after) + after[at:]
        problem = frontmatter_edit_problem(after, before_meta=meta, changed_keys={'ai_passes'})
        if not problem and safe_load_yaml(FRONT_RE.match(after).group(1))['ai_passes'] != [*held, *new]:
            problem = 'a pass that is there already would not read as it does now'      # a note of his inside it
        if problem:
            raise _Mistake(node, f'the pass could not be added to `ai_passes` in the source: {problem}. '
                                 'Take `ai_pass` out here to write the facts without it, and add the pass to the '
                                 'source by hand.')
        record.after = after

    def fact_lines(self, claim: dict) -> list[str]:
        """One fact of a preview: what it says, then who, when and where, and
        how good the evidence is, as it would stand in the record."""
        names = record_display_names(self.root, claim_person_pids(claim))

        def who(pid: object) -> str:
            pid = normalize_id(str(pid))
            return f'{names.get(pid, "")} ({pid if pid in self.ids_before else "new"})'.strip()

        roles, shown = claim.get('roles') or {}, dict(claim)
        if claim.get('place'):
            names.update({normalize_id(str(row['id'])): str(row.get('name') or '')
                          for row in self.places()['registry'][0]})
            shown['place'] = f'{names.get(claim["place"], "")} ({claim["place"]})'.strip()
        placed = {normalize_id(str(p)) for ids in roles.values() for p in ids}
        rest = [who(p) for p in claim_person_pids(claim) if p not in placed]
        parts = [f'{word.replace("_", " ")}: {", ".join(map(who, ids))}' for word, ids in roles.items()]
        parts += [f'names {", ".join(rest)}'] if rest else []
        parts += [f'{word} {shown[key]}' for key, word in (
            ('date', 'date'), ('place', 'place'), ('place_text', 'place as written:'), ('anchor', 'at'),
            ('information', 'information'), ('evidence', 'evidence'), ('confidence', 'confidence'),
            ('notes', 'notes:')) if shown.get(key)]
        kind = ', '.join(str(claim[key]) for key in ('type', 'subtype') if claim.get(key))
        return [f'{"not found: " if claim.get("negated") else ""}{kind}: {claim["value"]}',
                f'    {"; ".join(parts)}']


# ── Writing ──────────────────────────────────────────────────────────────────

def _with_ids(text: str, noted: list[tuple[yaml.Node, str]]) -> str:
    """The file with the new ids as the first key of their entries."""
    newline = '\r\n' if '\r\n' in text else '\n'
    for node, new_id in sorted(noted, key=lambda pair: pair[0].start_mark.index, reverse=True):
        at = node.start_mark.index
        if node.flow_style:                             # {name: …}
            text = f'{text[:at + 1]}id: {new_id}, {text[at + 1:]}'
        else:
            text = f'{text[:at]}id: {new_id}{newline}{" " * node.start_mark.column}{text[at:]}'
    return text


def _count_lines_again(records: list[_Record], noted: list[tuple[yaml.Node, str]]) -> None:
    """Name the lines as they stand in the file now: an id noted above a line
    has moved it down."""
    added = [node.start_mark.line + 1 for node, _id in noted if not node.flow_style]

    def now(line: int) -> int:
        return line + sum(at < line for at in added)

    def named(text: str) -> str:
        return re.sub('\0(\\d+)\0', lambda m: str(now(int(m[1]))), text)

    for r in records:
        r.line = now(r.line)
        r.why = [(now(line), named(why)) for line, why in r.why]
        r.notes = [(now(line), level, named(said)) for line, level, said in r.notes]
        for fact in r.facts:
            fact['line'] = now(fact['line'])


def _write(record: _Record, drafts: _Drafts, changed: list[str]) -> None:
    """One whole record: its new people, then the source with all its facts.
    The one place a run writes to the archive. When it cannot be finished the
    new people are taken out again, and the message names them. The source is
    read again just before it is written: writing the people takes a moment,
    and the owner may save it in that moment."""
    def saved_meanwhile() -> bool:
        if read_text_exact(record.path) == record.before:
            return False
        record.wait(f'{record.path.name} was changed while this ran. That change is kept and '
                    'nothing was added. Run the same command again.')
        return True

    if record.wait_with_others() or drafts.somebody_gone(record):
        return
    made: list[Path] = []
    try:
        if saved_meanwhile():
            return
        for path, content in record.stubs:
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.exists():
                raise FileExistsError(f'{path.name} is there already')
            made.append(path)
            write_text_exact_atomic(path, content)
        if saved_meanwhile():
            return
        write_text_exact_atomic(record.path, record.after)
        record.state = 'written'
    except Exception as e:  # noqa: BLE001 - one record never stops the others
        record.wait(f'it could not be written ({e}). Nothing was added to {record.path.name}. Check that '
                    'the file is not open elsewhere, and run the same command again.')
    finally:
        # Ctrl+C may come just after the source was written: then all of it is in.
        with contextlib.suppress(OSError, UnicodeDecodeError):
            if record.state == 'new' and read_text_exact(record.path) == record.after:
                record.state = 'written'
        if record.state == 'written':
            changed += [str(path) for path in [*made, record.path] if str(path) not in changed]
        else:
            names = {path: person['name'] for (path, _text), person in zip(
                record.stubs, (p for p in record.people if p['new']))}
            out = []
            for path in made:
                try:
                    path.unlink(missing_ok=True)
                    out.append(names[path])
                except OSError as e:                    # the next run uses the one that stays
                    changed.append(str(path))
                    record.why.append((record.line, f'{names[path]} was made for it and could not be taken out '
                                       f'again ({e}). The file {path.name} stays in people/stubs, and the same '
                                       'command uses it when it is run again.'))
            if out and record.state == 'waits':
                record.wait(f'New people made for it, and taken out again: {", ".join(out)}.')


def _index_behind(root: Path, records: list[_Record]) -> list[Path]:
    """The files that hold what is in the archive already, but that the search
    index has not read as they are now. A run that was killed leaves such
    files, since it reaches the index last. The index keeps the time and size
    of every file it has read (`index_manifest_path`), so this looks at these
    files alone."""
    read = (read_path_manifest(index_manifest_path(root)) or {}
            if (root / '.cache' / 'index.sqlite').exists() else {})
    held = {person['path'] for r in records for person in r.people if not person['new']}
    held |= {r.path for r in records if r.path and (
        r.state == 'in' or any(not entry['new'] for entry in [*r.people, *r.facts]))}
    behind = []
    for path in sorted(held):
        now = file_stamp(path)                          # one that is gone has nothing to be read
        if now is not None and not same_file_stamp(read.get(path.relative_to(root).as_posix()), now):
            behind.append(path)
    return behind


# ── The run ──────────────────────────────────────────────────────────────────

@listing_people_once()
def run_claims_from_file(archive_root: Path, file_path: str | Path, *, new_claim: Callable[..., Result],
                         in_hand: Callable, dry_run: bool = False) -> Result:
    """Write the new people and facts of every record in a file; return a Result.

    `new_claim` and `in_hand` are `claim.run_claim_new` and
    `claim.SourceInHand`. Exit codes as for `fha process` with many files: 0
    when everything is in, 1 when some records wait or were not reached, 3
    when none could go in. `data` is {'status': 'ok'|'waits'|'stopped'|
    'refused'|'busy' (another command does not end), 'dry_run', 'records':
    [{'source_id', 'title', 'line', 'status': 'written'|'would-write'|
    'already-in'|'waits'|'not-reached', 'people', 'facts', 'notes', 'why'}],
    'index_behind': the files in the archive already that the caller has the
    index read too}. An id that is in no record yet is None.
    """
    result = Result(data={'status': None, 'dry_run': dry_run, 'records': []})
    path = Path(file_path)

    def refuse(why: str) -> Result:
        return result_fail(result, 'refused', f'{why} Nothing was written.')

    try:
        text = read_text_exact(path)
        top = _read_yaml(text)
    except (OSError, UnicodeDecodeError) as e:
        return refuse(f'{path} cannot be read ({e}). It has to be a text file saved as UTF-8.')
    except yaml.YAMLError as e:
        mark = getattr(e, 'problem_mark', None)
        return refuse(f'{path.name}{f", line {mark.line + 1}" if mark else ""}: this does not read as YAML '
                      f'({getattr(e, "problem", None) or e}). A value with a colon or a # in it goes in quotes.')
    entries = [top] if isinstance(top, yaml.MappingNode) else (     # one record may stand without its dash
        top.value if isinstance(top, yaml.SequenceNode) else [])
    records = [_Record(node, node.start_mark.line + 1) for node in entries]
    if not records:
        return refuse(f'{path.name} holds no record. Each starts with `- source: s-…`, then its `facts`.')

    writing, refused = False, None
    try:
        let_others_in()                                 # until the ids are noted it only looks
        with tempfile.TemporaryDirectory(prefix='fha-new-people-') as staging:
            drafts = _Drafts(archive_root, text, path, records, Path(staging), new_claim, in_hand, dry_run)
            with contextlib.closing(drafts):
                for record in records:
                    drafts.work_out(record)
                drafts.couples_again()
                drafts.couples_who_are_family()
                unchecked = drafts.close_names()
        if refused := have_turn_back():
            return result_fail(result, 'busy', refused)
        ready = [] if dry_run else [r for r in records if r.state == 'new']
        noted = [pair for record in ready for pair in record.ids]
        if noted:
            try:
                if read_text_exact(path) != text:
                    raise OSError('it was changed while this ran')
                with not_for_undo():
                    write_text_exact_atomic(path, _with_ids(text, noted))
            except (OSError, UnicodeDecodeError) as e:
                return refuse(f'The new ids could not be noted in {path} ({e}), and without them a second '
                              'run would write everything twice. Put the file where it can be changed, and '
                              'run this again.')
        writing = True
        for record in ready:
            if refused := between_two_parts():
                break
            _write(record, drafts, result.changed)
    except KeyboardInterrupt:
        if not writing:
            return result_fail(result, 'stopped', 'Stopped. Nothing was written.', exit_code=EXIT_WARNINGS)
    if drafts.unreadable:
        result.add('warning', unreadable_people_note(drafts.unreadable))
    if unchecked:
        result.add('warning', unchecked)
    _count_lines_again(records, noted)
    _report(result, records, path.name, dry_run, refused)
    if not dry_run:
        written = set(result.changed)
        behind = [str(p) for p in _index_behind(archive_root, records) if str(p) not in written]
        result.data['index_behind'] = behind
        if behind:
            result.add('info', f'The search index had not read {_count(len(behind), "file", "files")} '
                               'of what was in already.')
        if behind or written:                           # gives way when the index has caught up
            result.add('info', 'Run `fha index`, so that searches and pages know all of this.', next_step='fha index')
    return result


# ── What is said ─────────────────────────────────────────────────────────────

# What `fha claim new` says that a preview shows on the lines of the fact.
_SHOWN_ALREADY = ('confidence defaulted to', ' would record ', ' would both be recorded')


def _count(number: int, one: str, many: str) -> str:
    return f'{number} {one if number == 1 else many}'


def _counts(record: _Record, new: bool) -> str:
    people, facts = (sum(entry['new'] is new for entry in part) for part in (record.people, record.facts))
    word = 'new ' if new else ''
    return (f'{_count(people, f"{word}person", f"{word}people")}, ' if people else '') + _count(facts, 'fact', 'facts')


def _person_line(person: dict) -> str:
    said = [person['name'], *(person[key] for key in ('sex', 'gender') if person.get(key))]
    for key, word in (('birth', 'born'), ('death', 'died')):
        where = person.get(f'{key}_place')
        if person.get(key) or where:
            said.append(' '.join(filter(None, (word, person.get(key), f'in {where}' if where else ''))))
    return f'new person `{person["label"]}`: {", ".join(said)}'


def _report(result: Result, records: list[_Record], name: str, dry_run: bool, refused: str | None) -> None:
    """A line for each record, then what waits and why; the same in `data`.
    `refused` is what kept it from going on, when that was another command."""
    drafted = {entry['id']: entry['line'] for r in records if r.state not in ('written', 'in')
               for entry in [*r.people, *r.facts] if entry['new']}
    for r in records:
        # A fact that is not in the archive goes by its line.
        r.why = [(line, re.sub(r'\bc-[0-9a-z]{10}\b', lambda m: (
            f'line {drafted[m[0]]}' if m[0] in drafted else m[0]), why)) for line, why in r.why]
        r.notes = [(line, level, re.sub(r'\b[pc]-[0-9a-z]{10}\b', lambda m: (
            f'{m[0][:2]}…' if m[0] in drafted else m[0]), text)) for line, level, text in r.notes]
        for entry in [*r.people, *r.facts]:
            entry['id'] = None if entry['id'] in drafted else entry['id']
        result.data['records'].append({
            'source_id': r.sid, 'title': r.title, 'line': r.line,
            'status': {'new': 'would-write' if dry_run else 'not-reached', 'in': 'already-in'}.get(r.state, r.state),
            'people': [{key: p[key] for key in ('label', 'id', 'name', 'new')} for p in r.people],
            'facts': [{key: f[key] for key in ('line', 'id', 'type', 'value', 'new')} for f in r.facts],
            'notes': [{'line': line, 'level': level, 'text': text} for line, level, text in r.notes],
            'why': [{'line': line, 'text': text} for line, text in r.why]})
        said = f'{r.title} ({r.sid}): '
        if r.state == 'in':
            result.add('info', f'{said}in already, {_counts(r, new=False)}')
        elif r.state == 'written' or r.state == 'new' and dry_run:
            said += _counts(r, new=True)
            if not all(entry['new'] for entry in [*r.people, *r.facts]):
                said += f', beside {_counts(r, new=False)} in already'
            if not dry_run:
                said += f' [{", ".join([*(f"{p["label"]} {p["id"]}" for p in r.people if p["new"]), *(
                    f["id"] for f in r.facts if f["new"])])}]'
            result.add('info', said)
        else:
            continue
        if dry_run:
            for line in [*(_person_line(p) for p in r.people if p['new']),
                         *(line for f in r.facts if f['new'] for line in f['shown'])]:
                result.add('info', f'  {line}')
        for line, level, text in r.notes:
            if level != 'info' or dry_run and not any(words in text for words in _SHOWN_ALREADY):
                result.add(level, f'  line {line}: {text}')

    waits = [r for r in records if r.state == 'waits']
    went = [r for r in records if r.state == ('new' if dry_run else 'written')]
    left = [] if dry_run else [r for r in records if r.state == 'new']
    facts = sum(f['new'] for r in went for f in r.facts)
    if waits:
        result.add('warning', f'\n{_count(len(waits), "record waits", "records wait")}, and no fact of '
                              f'{"it" if len(waits) == 1 else "them"} was written:')
        for r in waits:
            result.add('warning', f'{r.title or "A record"}{f" ({r.sid})" if r.title != r.sid else ""}, line {r.line}')
            for line, why in r.why:
                result.add('warning', f'  line {line}: {why}')
    if went and dry_run:
        result.add('info', f'\n[dry-run] {_count(len(went), "record", "records")}, {_count(facts, "fact", "facts")}. '
                           'Nothing was written. Run it without --dry-run to write them.')
    elif went:
        result.add('info', f'\n{_count(facts, "fact waits", "facts wait")} as `suggested` until the owner says yes.')
    elif not waits and not left:
        result.add('info', '\nEverything in this file is in the archive already. Nothing was written.')
    if left:
        result.add('warning', f'\nStopped. {_count(len(left), "record was", "records were")} not reached.'
                              f'{f" {refused}" if refused else ""}')
        for r in left:
            for line, why in r.why:
                result.add('warning', f'  line {line}: {why}')
    if (waits or left) and not dry_run:
        result.add('info', f'{f"Mend {name}, then run" if waits else "Run"} the same command again: '
                           'what is in is left alone.')
    result.data['status'] = 'stopped' if left else 'waits' if waits else 'ok'
    if waits or left:
        result.exit_code = EXIT_WARNINGS if left or len(waits) < len(records) else EXIT_FAILURE
        result.ok = result.exit_code != EXIT_FAILURE
    else:
        result.exit_code = EXIT_CLEAN
