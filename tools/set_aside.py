#!/usr/bin/env python3
"""
set_aside.py - fha set-aside: the plan for taking people and records that
do not belong out of the archive (TOOLING §3g, SPEC §9 "Setting aside").

  fha set-aside <p-id|s-id> … | --group-of P-ID | --from-file FILE
                --reason TEXT [--despite-tie] [--json] [--root PATH]
  fha set-aside <s-id> … | --from-file FILE  --alone
                --reason TEXT [--json] [--root PATH]

An online tree brought in a family whose tie to the owner's was later
disproved. Before anything moves he sees, in plain words with each id beside
its name: every person and record that would go, every record that stays
with them taken off, each claim that leaves or loses a person, each entry
removed from an event's lists, each link that comes out or becomes plain
words (by file and line), each document file and its new place, the photos
left where they are, and any record the set shares with his family. Nothing
is written until he runs the same command with `--apply`, which makes the
plan again, carries it out with a journal on disk (a failure or Ctrl+C puts
everything back; a run cut off harder is put back by `--resume-undo`) and
writes the folder's MANIFEST.md. `--list` shows every set-aside folder, and
`--undo FOLDER` puts one back from its manifest (the plan, then `--apply`),
through the same journal.

One record filed by mistake (the 1900 census page of another Edwin Pryor)
comes out by itself with `--alone`: the record goes with the claims in it,
and everyone it names stays. The plan then says what that costs before
anything moves: the facts and ties no other record gives as fully, under the
name of the person whose page loses them, with what the nearest other record
says, and every place that mentions the record, with what happens to each.
When a record that stays lists the same photo or document, it names that
record and the `fha source merge` command that joins the two instead.

Refused before anything, with the reason named: a person joined to
`root_person`'s family by an accepted relationship (the chain printed in
`fha relate`'s Path words) unless `--despite-tie`; the root person, the
site's home and featured people and anyone with an Ahnentafel number, even
with `--despite-tie`; a `status: hypothesis` relationship on a person who
stays that names someone in the set (unless `--despite-tie`); a source given
by id that names a person who stays (unless `--alone`); a working copy; a
folder or a record file that will not open or read. No tie is cut and nobody
goes with `--alone`, so the checks on people do not apply to it.

The record files are the truth for everything the plan lists (people,
sources, claims, events, links); the index gives the family graph, through
`_lib`'s connection engine (`connected_groups`, `connection_graph`,
`connection_path`), the Ahnentafel numbers, and for `--alone` which other
records give the same facts and ties.

CODE MAP
--------
  Engine
    run_set_aside            - selection, refusals, the plan -> Result
    _Archive                 - one walk of the record folders: people,
                               sources, events, ids, alias map
    _selection               - ids, --group-of, --from-file -> people, sources
    _refusals_*              - each refusal, before the plan
    _plan_*                  - each part of the plan
    _Photos                  - the photos of the records that go: which a page
                               names by its file, who each still shows as, and
                               which records that stay list the same files; and
                               the photos the people who go keep home
    _shared_site             - whom the shared site withholds, and which
                               records that name them have no page there
    _what_leaves_pages       - --alone: each fact and tie with what the other
                               records say of it, and who is named nowhere else
    _left_out / _tie_left_out - what another record does not give of a fact or
                               a tie: only one that leaves nothing out gives it
    _key_facts_changing      - the births, deaths and marriages the pages then
                               read from another record
    _ready_edits / _still_named / _tie_lines
                             - the records that stay as they will read, for
                               the plan and --apply alike, and the lines that
                               will still name what goes or give a tie that
                               has no record left
    _apply                   - carry the plan out (--apply): the journal
                               (UNFINISHED.json), the writes, the manifest,
                               the site's pending-rebuild logs
    _carry_out               - the journaled writes, shared by --apply and
                               --undo --apply
    _restore / resume_undo   - put a run back from its journal
    run_undo / _undo_plan / _put_lines_back
                             - --undo: the moves, each run of lines put back
                               where it still reads as the set-aside left it,
                               the claims that left; the rest for a hand fix
    run_list                 - --list
    _edited_records / _file_ops / _apply_line_ops / _edit_claims
                             - each record that stays, edited in memory
    _manifest_text           - MANIFEST.md: plain words, then the YAML block
  Interface
    _print_plan / _people_lines / _alone_lines / _change_lines / _photo_lines /
    _print_undo / _print_list / _cmd_set_aside
                             - render the Result (text or --json)
    register / _run / _standalone_main - CLI wiring
"""

from __future__ import annotations

import argparse
import collections
import contextlib
import datetime
import difflib
import io
import json
import os
import re
import sys
import textwrap
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from _lib import (  # noqa: E402
    EVENT_UNREADABLE,
    EXIT_FAILURE,
    FhaConfigError,
    CLAIM_KIND_WORDS,
    PLACES_AGREE,
    PlaceReader,
    Result,
    SAID_ANYWAY_WORDS,
    build_ahnentafel_map,
    build_alias_map,
    catalog_photo_named,
    claim_all_roles_by_person,
    claim_dates_rule_out,
    claim_has_dates,
    claim_is_own_vital,
    claim_people_verdict,
    claim_place_shown,
    claim_places_rule_out,
    claim_role_pairs,
    claim_subjects,
    claim_person_pids,
    claim_people_with_roles,
    claim_persons_with_roles,
    configure_utf8_stdout,
    connected_groups,
    connection_graph,
    connection_path,
    creative_work_is_picture,
    edtf_bounds_or_blank,
    event_files,
    export_privacy,
    extract_tokens,
    extract_wikilinks,
    find_event_record_path,
    find_person_record_path,
    find_source_record_path,
    fmt_id_display,
    fold_accents,
    frontmatter_fence_span,
    generated_region_line_mask,
    id_mentions,
    id_type_of,
    ids_re,
    is_catalogued_photo_name,
    is_generated_text,
    is_merged_meta,
    is_valid_id,
    is_working_copy,
    kin_graph,
    kinship_path,
    living_carried_to_survivors,
    load_fha_yaml,
    normalize_id,
    open_index_db,
    open_photo_catalog,
    parentage_parties,
    person_is_living,
    person_withheld,
    public_source_sql,
    related_keyword_target,
    relationship_claim_parties,
    relationship_entry_claim_ids,
    relationship_nature_word,
    extract_bare_ids,
    parse_filename,
    path_to_alias,
    picture_shown,
    read_event,
    read_record,
    read_text_exact,
    record_keeps_its_page,
    relationship_entry_is_guess,
    resolve_event_ref,
    resolve_ref,
    resolve_root_arg,
    resolve_root_generation,
    resolve_typed_ref,
    result_fail,
    root_generation_seed_position,
    safe_load_yaml,
    same_photo_key,
    sentence_spans,
    slugify,
    split_yaml_comment,
    spouse_parties,
    strip_link_wrapper,
    stub_slug_name,
    unfinished_set_aside_text,
    unfinished_set_asides,
    unreadable_dir_recorder,
    vital_pick_order,
    walk_files,
    yaml_inline,
    yaml_list_link_text,
    DOCUMENTS_SET_ASIDE_DIR,
    FRONT_RE,
    PENDING_REBUILD_PREFIX,
    PHOTOINDEX_SCANNED_KEY,
    SUMMARY_LABEL_RE,
    SET_ASIDE_DIR,
    SET_ASIDE_JOURNAL,
    SET_ASIDE_MANIFEST,
    claim_item_key_indent,
    claims_edit_problem,
    claims_in_text,
    could_not_undo,
    fha_launcher,
    frontmatter_edit_problem,
    humanize_edtf,
    add_no_wait_argument,
    heavy_run_lock_or_refusal,
    index_after_write,
    parse_frontmatter_strict,
    parse_question_blocks,
    question_state,
    pending_rebuild_add,
    pending_rebuild_logs,
    plan_rename_links,
    remove_claims_from_relationships,
    rename_link_writer,
    resolve_path,
    set_aside_manifest_block,
    shell_quote,
    to_undo,
    write_text_exact_atomic,
    _family_word,
    _find_claims_block,
    _read_set_aside_manifest,
    _relationship_block_items,
    _held_ids,
    live_record_ids,
    read_set_aside,
    set_aside_photo_people,
    NARRATIVES_REL,
)

configure_utf8_stdout()

# The record folders the plan reads. A folder under any of them that will
# not open means the plan would miss a claim, a list entry or a link.
_RECORD_DIRS = ('people', 'sources', 'events', 'notes', 'places')

# Event list fields the plan edits, and the record type each one holds.
_EVENT_LIST_FIELDS = (('subjects', 'P'), ('people', 'P'), ('sources', 'S'), ('claims', 'C'))

# Header fields that hold a list: an entry naming what goes comes off whole,
# and so does a single value written where the list would be.
_LIST_FIELDS = frozenset({'people', 'persons', 'sources', 'subjects', 'claims', 'places',
                          'refs', 'tags', 'speakers'})

_REQUIRED_TABLES = ('persons', 'relationships', 'claims', 'claim_persons',
                    'sources', 'source_people')

# A comment where the value would be (`people:   # named on the page`) is
# no value: the key holds the list under it.
_TOP_KEY_RE = re.compile(r'^([A-Za-z_][\w-]*):\s*(?:#.*)?(.*)$')
# A list item, indented or at the left edge (`people:` then `- [[p-…]]` is
# YAML too).
_LIST_ITEM_RE = re.compile(r'^\s*-\s+(.*?)\s*$')
_TO_LINE_RE = re.compile(r'^(?:\s*-\s+|\s+)to:\s*(.*?)\s*$')

class _Refused(Exception):
    """A plan that cannot be made, found before anything is read further."""

    def __init__(self, message: str, status: str = 'refused') -> None:
        super().__init__(message)
        self.message = message
        self.status = status


def _unreadable_files_refusal(paths: list[Path], root: Path) -> _Refused:
    """The plan refused over record files it cannot read, each named."""
    shown = sorted(dict.fromkeys(_rel(p, root) for p in paths))
    more = f' and {len(shown) - 5} more' if len(shown) > 5 else ''
    return _Refused(
        f'The plan was NOT made. {len(shown)} file(s) could not be read: '
        f'{", ".join(shown[:5])}{more}. A set-aside changes every record that mentions the '
        'people it takes out, and a file this run cannot read could be one of them. Run '
        '`fha lint` to see what is wrong with it, fix it (or put it back from your backup), '
        'then run the same command again. Nothing was written.', 'unreadable-files')


def _today() -> str:
    return datetime.date.today().isoformat()


def _rel(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return str(path).replace('\\', '/')


def _as_ref(value) -> str:
    """A YAML value read from a link field as the link text. An unquoted
    `[[p-…|Name]]` reads as a nested list, turned back into the link
    however deep the nesting (`yaml_list_link_text`); a list of several
    entries is not one link, and reads as ''."""
    if not isinstance(value, list):
        return '' if value is None else str(value)
    depth = 0
    while len(value) == 1 and isinstance(value[0], list):
        value, depth = value[0], depth + 1
    if (len(value) != 1 and depth != 1) or any(isinstance(part, list) for part in value):
        return ''
    return yaml_list_link_text(value)


_ONE_LINK_RE = re.compile(r'(\[\[[^\[\]]+\]\])\s*(?:#.*)?$')


def _yaml_item(text: str) -> str:
    """A frontmatter list item as written, with its YAML quotes taken off.
    A link without quotes is taken as it stands: YAML would cut one whose
    words hold a comma or a colon (`[[s-…|Marriage notice, 1871]]`)."""
    link = _ONE_LINK_RE.match(text.strip())
    if link:
        return link.group(1)
    try:
        value = safe_load_yaml(text)
    except Exception:  # noqa: BLE001 - a hand-typed item YAML cannot read stays as typed
        return text.strip().strip('"\'')
    return _as_ref(value)


def _only_a_reference(text: str) -> bool:
    """Is a value one link, or one id or file name, with no words of his
    beside it? `Check [[s-…|the page]] again` is a sentence."""
    text = text.strip()
    return bool(re.fullmatch(r'\[\[[^\[\]]+\]\]', text) or not re.search(r'\s|\[\[', text))


def _entries(value) -> list:
    """A header field that may hold a list, as YAML read it, entry by entry:
    one value is a list of one, and so is an unquoted link YAML cut at a
    comma of its words (`copy_of: [[s-…|Notice, 1891]]`)."""
    if not isinstance(value, list):
        return [] if value is None else [value]
    cut = len(value) == 1 and isinstance(value[0], list) and len(value[0]) > 1
    return [value] if cut else value


def _frontmatter_items(lines: list[str]) -> list[tuple[int, str, str]]:
    """(line index, top-level key, item as written) for every list item in
    the frontmatter, block or inline (`key: [a, b]`), the one value of a list
    field written without a list (`people: "[[p-…]]"`), and every `to:` line
    under `relationships:` (key 'relationships')."""
    span = frontmatter_fence_span(lines)
    if span is None:
        return []
    out: list[tuple[int, str, str]] = []
    key = ''
    for i in range(span[0] + 1, span[1]):
        line = lines[i].rstrip('\r')
        top = _TOP_KEY_RE.match(line)
        if top:
            key, rest = top.group(1), top.group(2).strip()
            if rest.startswith('['):
                try:
                    items = safe_load_yaml(rest)
                except Exception:  # noqa: BLE001
                    items = None
                if isinstance(items, list) and rest.startswith('[[') \
                        and not rest.startswith('[[[') and len(items) == 1:
                    # `key: [[p-…|Name]]` unquoted: one link, not a list.
                    out.append((i, key, _as_ref(items)))
                elif isinstance(items, list):
                    for item in items:
                        out.append((i, key, _as_ref(item)))
            elif rest and key in _LIST_FIELDS:
                out.append((i, key, _yaml_item(rest)))
            continue
        if key == 'relationships':
            to = _TO_LINE_RE.match(line)
            if to:
                out.append((i, key, _yaml_item(to.group(1))))
            continue
        item = _LIST_ITEM_RE.match(line)
        if item and key:
            out.append((i, key, _yaml_item(item.group(1))))
    return out


# ── One walk of the record folders ───────────────────────────────────────────

class _Archive:
    """Everything the plan reads from the record files, read once.

      people        p-id -> {'path', 'meta', 'name'} (profiles, tombstones too)
      companions    p-id -> [paths] of its other people/ files (views, research)
      sources       s-id -> {'path', 'meta', 'title', 'claims', 'lines'}
      events        e-id -> {'path', 'event', 'title', 'lines'}
      claim_ids     claim id -> the source that holds it
      prose_files   every .md file the link sweep reads
    """

    def __init__(self, root: Path, unreadable: list[Path]) -> None:
        self.root = root
        on_error = unreadable_dir_recorder(unreadable)
        self.people: dict[str, dict] = {}
        self.companions: dict[str, list[Path]] = collections.defaultdict(list)
        self.sources: dict[str, dict] = {}
        self.events: dict[str, dict] = {}
        self.claim_ids: dict[str, str] = {}
        self.claim_values: dict[str, str] = {}
        self.prose_files: list[Path] = []
        # Record files that will not read: the plan is refused, never drawn
        # around them (`_unreadable_files_refusal`).
        self.unreadable_files: list[Path] = []
        files: dict[str, list[Path]] = {}
        for name in _RECORD_DIRS:
            folder = root / name
            files[name] = (sorted(walk_files(folder, suffix='.md', on_error=on_error))
                           if folder.is_dir() else [])
        for path in files['people']:
            parsed = parse_filename(path)
            if not parsed or parsed.get('id_type') != 'P':
                continue
            pid = normalize_id(parsed['id_str'])
            meta = {}
            if not parsed.get('is_companion'):
                rec = self._read(path)
                if rec is None:
                    continue
                meta = rec.get('meta') or {}
            if meta and pid not in self.people:
                self.people[pid] = {'path': path, 'meta': meta,
                                    'name': str(meta.get('name') or fmt_id_display(pid))}
            else:
                self.companions[pid].append(path)
        for path in files['sources']:
            parsed = parse_filename(path)
            if not parsed or parsed.get('id_type') != 'S':
                continue
            rec = self._read(path)
            if rec is None:
                continue
            text = rec['text']
            meta = rec.get('meta') or {}
            sid = normalize_id(str(meta.get('id') or parsed['id_str']))
            claims = [c for c in rec.get('claims') or [] if isinstance(c, dict)]
            self.sources[sid] = {'path': path, 'meta': meta, 'claims': claims,
                                 'title': str(meta.get('title') or fmt_id_display(sid)),
                                 'lines': text.split('\n')}
            for c in claims:
                if c.get('id'):
                    self.claim_ids[normalize_id(str(c['id']))] = sid
                    self.claim_values[normalize_id(str(c['id']))] = str(c.get('value') or '')
        for path in event_files(root, on_error=on_error):
            ev = read_event(path)
            text = self.text(path)
            if ev.state == EVENT_UNREADABLE or text is None:
                self.unreadable_files.append(path)
                continue
            if not ev.id:
                continue
            lines = text.split('\n')
            self.events[normalize_id(ev.id)] = {'path': path, 'event': ev, 'lines': lines,
                                                'title': ev.title or fmt_id_display(ev.id)}
        for name in _RECORD_DIRS:
            self.prose_files.extend(files[name])
        self.alias_map = build_alias_map(
            dict(rec['meta'], id=pid) for pid, rec in self.people.items())
        self.known_ids = {*self.people, *self.sources, *self.claim_ids, *self.events}
        # Names and every id a record answers to, its `aliases:` included
        # (SPEC §18): a source merged into another keeps its old id there,
        # and a link written with that id means the record that holds it.
        self.ref_map = build_alias_map(
            [dict(rec['meta'], id=pid) for pid, rec in self.people.items()]
            + [dict(rec['meta'], id=sid) for sid, rec in self.sources.items()])

    def text(self, path: Path) -> str | None:
        """A file's text, or None when it will not open or decode."""
        try:
            return read_text_exact(path)
        except (OSError, UnicodeDecodeError):
            return None

    def _read(self, path: Path) -> dict | None:
        """One person or source record with its text (`'text'`), or None,
        noted in `unreadable_files`, when the file will not open or decode
        or its frontmatter or claims will not parse: a record read as empty
        would drop the claims and links it holds from the plan."""
        text = self.text(path)
        try:
            rec = read_record(path) if text is not None else None
        except Exception:  # noqa: BLE001 - refused below, by name
            rec = None
        if rec is None or any(code == 'E010' for code, _m in rec.get('parse_errors') or []):
            self.unreadable_files.append(path)
            return None
        return dict(rec, text=text)

    def name(self, rid: str) -> str:
        if rid in self.people:
            return self.people[rid]['name']
        if rid in self.sources:
            return self.sources[rid]['title']
        if rid in self.events:
            return self.events[rid]['title']
        return fmt_id_display(rid)

    def label(self, rid: str) -> str:
        return f'{self.name(rid)} ({fmt_id_display(rid)})'

    def person(self, ref) -> str | None:
        return resolve_typed_ref(ref, self.alias_map, want='P')

    def survivor(self, pid: str) -> str:
        """The person a merged record counts as, else `pid` itself."""
        seen = set()
        while pid in self.people and is_merged_meta(self.people[pid]['meta']) and pid not in seen:
            seen.add(pid)
            pid = normalize_id(strip_link_wrapper(
                _as_ref(self.people[pid]['meta'].get('merged_into'))))
        return pid

    def canon(self, rid: str) -> str:
        """An id as the record that holds it: an old id kept in another
        record's `aliases:` reads as that record."""
        if rid in self.known_ids:
            return rid
        held = self.ref_map.get(rid)
        return held if held and id_type_of(held) == id_type_of(rid) else rid

    def line_links(self, line: str) -> list[tuple[str, str | None, tuple[int, int]]]:
        """(id, display, span) for each link on one line: id links (an old
        aliased id read as its record), `[[Name]]` links to a person and
        `[[grandmas-album]]` links to a source by one of its `aliases:`
        (SPEC §18), in the order written."""
        out = [(self.canon(tid), display, span)
               for tid, display, _frag, span in extract_tokens(line)]
        for target, display, _frag, span in extract_wikilinks(line):
            if id_type_of(target):
                continue        # an id or file-stem link: read above
            rid = self.person(target) or resolve_ref(target, self.ref_map)
            if rid in self.people or rid in self.sources:
                out.append((rid, display, span))
        return sorted(out, key=lambda hit: hit[2])

    def plain(self, rid: str, display: str | None, written: str) -> str:
        """What a link to a record that goes becomes: the words he gave it,
        the name a `[[Edwin Pryor]]` link is written with, or the title."""
        name = strip_link_wrapper(written)
        if display or (id_type_of(rid) == 'P' and not id_type_of(name)):
            return display or name
        return self.name(rid)

    def source_people(self, sid: str) -> list[str]:
        """Everyone a source names: its `people:` list, then every claim's
        persons and roles, any status, then the people its header names
        elsewhere (`header_people`: who speaks on its recordings, how it
        writes a name), in the order first named."""
        src = self.sources[sid]
        out: list[str] = []
        for ref in _entries(src['meta'].get('people')):
            pid = self.person(_as_ref(ref))
            if pid:
                out.append(pid)
        for claim in src['claims']:
            out.extend(claim_people(claim, self.alias_map))
        out.extend(pid for _field, _line, pid in header_people(self, sid))
        return list(dict.fromkeys(out))


# A source's header fields that name a person outside `people:` (SPEC §14,
# Appendix A.8, A.10): a list of ids, a list of entries with a person key,
# or one id.
_HEADER_ID_LISTS = ('speakers',)
_HEADER_ENTRY_LISTS = (('named_as', 'person'), ('quotes', 'speaker'))
_HEADER_SCALARS = ('tested_person',)


def _entry_starts(lines: list[str], key: str, count: int) -> list[int]:
    """The line index where each entry of the top-level list `key` starts:
    each `- ` line at the list's own indent, or the key's line for every
    entry of an inline list (`key: [{…}, {…}]`)."""
    span = frontmatter_fence_span(lines)
    if span is None:
        return []
    starts: list[tuple[int, int]] = []
    inside = False
    for i in range(span[0] + 1, span[1]):
        line = lines[i].rstrip('\r')
        top = _TOP_KEY_RE.match(line)
        if top:
            if inside:
                break
            if top.group(1) == key:
                if top.group(2).strip():
                    return [i] * count       # inline: every entry on this line
                inside = True
            continue
        dash = re.match(r'^(\s*)-\s', line)
        if inside and dash:
            starts.append((len(dash.group(1)), i))
    indent = min((d for d, _i in starts), default=0)
    return [i for d, i in starts if d == indent]


def header_people(arch: '_Archive', sid: str) -> list[tuple[str, int | None, str]]:
    """(field, line number, p-id) for each person a source's header names
    outside `people:`: each `speakers:` id, each `named_as:` entry's
    `person:`, each quote's `speaker:`, a DNA source's `tested_person:`."""
    src = arch.sources[sid]
    meta, lines = src['meta'], src['lines']
    out: list[tuple[str, int | None, str]] = []
    for i, key, item in _frontmatter_items(lines):
        if key in _HEADER_ID_LISTS:
            pid = arch.person(item)
            if pid:
                out.append((key, i + 1, pid))
    for key, inner in _HEADER_ENTRY_LISTS:
        entries = meta.get(key)
        entries = [entries] if isinstance(entries, dict) else entries
        if not isinstance(entries, list):
            continue
        starts = _entry_starts(lines, key, len(entries))
        for k, entry in enumerate(entries):
            if not isinstance(entry, dict):
                continue
            pid = arch.person(_as_ref(entry.get(inner)))
            if pid:
                out.append((key, starts[k] + 1 if k < len(starts) else None, pid))
    for i, key, value in sorted(_frontmatter_scalars(lines) + _frontmatter_items(lines)):
        if key in _HEADER_SCALARS:
            pid = arch.person(value)
            if pid:
                out.append((key, i + 1, pid))
    return out


def claim_people(claim: dict, alias_map) -> list[str]:
    """Everyone one claim names, in `persons:` and in `roles:`."""
    named = claim_person_pids(claim, alias_map)
    named += list(claim_all_roles_by_person(claim, alias_map))
    return list(dict.fromkeys(named))


def _crosses(people, going: set[str]) -> bool:
    people = set(people)
    return bool(people & going) and bool(people - going)


def _pairs(people) -> set[frozenset]:
    people = list(dict.fromkeys(people))
    return {frozenset((a, b)) for i, a in enumerate(people) for b in people[i + 1:] if a != b}


def claim_tie_pairs(claim: dict, alias_map) -> set[frozenset]:
    """The pairs of people a claim, whatever its status, ties to each other:
    a relationship claim's parties (`relationship_claim_parties`; everyone it
    names when its roles say no tie), a marriage or divorce's couple, a
    birth's child and parents. A witness or informant is in no pair, and a
    negated claim ("no marriage found") ties nobody."""
    if claim.get('negated') in (True, 'true'):
        return set()
    ctype = str(claim.get('type') or '').strip().lower()
    pairs = claim_persons_with_roles(claim, alias_map)
    out: set[frozenset] = set()
    if ctype == 'relationship':
        for kind, parties in relationship_claim_parties(pairs, claim.get('subtype')):
            if kind == 'parentage':
                children, parents = parties
                out |= {frozenset((c, q)) for c in children for q in parents if c != q}
            elif kind == 'power':
                out |= {frozenset((a, b)) for a, _la, b, _lb in parties if a != b}
            else:
                out |= _pairs(parties)
        return out or _pairs(claim_people(claim, alias_map))
    if ctype in ('marriage', 'divorce'):
        return _pairs(spouse_parties(pairs))
    if ctype == 'birth':
        children, parents = parentage_parties(pairs)
        return {frozenset((c, q)) for c in children for q in parents if c != q}
    return out


# ── Selection ────────────────────────────────────────────────────────────────

def _read_id_file(path_text: str) -> list[str]:
    """One id per line; blank lines and `#` comments skipped, a `[[id|name]]`
    link read as its id. A line that holds no id is refused by number."""
    path = Path(path_text)
    try:
        text = path.read_text(encoding='utf-8-sig')
    except FileNotFoundError as e:
        raise _Refused(f'There is no file at {path_text}. Check the path and run again, '
                       'or give the ids on the command line instead. Nothing was written.',
                       'bad-file') from e
    except UnicodeDecodeError as e:
        raise _Refused(f'{path_text} is not saved as UTF-8 text. Save it again as UTF-8 '
                       '(plain text) and run again, or give the ids on the command line '
                       'instead. Nothing was written.', 'bad-file') from e
    except OSError as e:
        raise _Refused(f'{path_text} could not be opened ({e.strerror or e}). Close any '
                       'program holding it or check it is a file you can read, then run '
                       'again, or give the ids on the command line instead. Nothing was '
                       'written.', 'bad-file') from e
    ids = []
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith('#'):
            continue
        if line.startswith('[[') and ']]' in line:
            token = strip_link_wrapper(line[:line.index(']]') + 2])
        else:
            words = line.split('#', 1)[0].split()
            token = strip_link_wrapper(words[0]) if words else ''
        if not is_valid_id(token):
            raise _Refused(f'{path_text} line {n} is not an id: {line!r}. Put one p- or s- id '
                           'on each line (a # starts a comment). Nothing was written.', 'bad-id')
        ids.append(token)
    return ids


def _selection(arch: _Archive, conn, ids: list[str], group_of: str | None,
               from_file: str | None, everyone: list[str],
               alone: bool = False) -> tuple[list[str], list[str]]:
    """The people and sources asked for, each checked against the records.
    `alone` takes sources only."""
    asked = list(ids)
    if from_file:
        asked += _read_id_file(from_file)
    people: list[str] = []
    sources: list[str] = []
    for raw in asked:
        rid = arch.canon(normalize_id(strip_link_wrapper(str(raw))))
        kind = id_type_of(rid) if is_valid_id(rid) else None
        if kind not in ('P', 'S'):
            raise _Refused(f'{raw!r} is not a person or source id. Give p- and s- ids, for '
                           'example `fha set-aside p-pk4bz9swq7 --reason "..."`. Nothing was '
                           'written.', 'bad-id')
        if alone and kind == 'P':
            raise _Refused(f'--alone takes records out (s- ids) and leaves every person where '
                           f'they are, and {arch.label(rid)} is a person. To set a person aside '
                           'with the records that name only them, leave --alone off. Nothing '
                           'was written.', 'usage')
        known = arch.people if kind == 'P' else arch.sources
        if rid not in known:
            raise _Refused(f'No {"person" if kind == "P" else "source"} record has the id '
                           f'{fmt_id_display(rid)}. Check it with `fha find '
                           f'{fmt_id_display(rid)}`. Nothing was written.', 'not-found')
        if kind == 'P' and is_merged_meta(arch.people[rid]['meta']):
            into = fmt_id_display(strip_link_wrapper(_as_ref(
                arch.people[rid]['meta'].get('merged_into'))))
            raise _Refused(f'{arch.label(rid)} was merged into {into}. Set aside {into} '
                           'instead. Nothing was written.', 'merged')
        (people if kind == 'P' else sources).append(rid)
    if group_of:
        pid = normalize_id(strip_link_wrapper(group_of))
        if not (is_valid_id(pid) and id_type_of(pid) == 'P'):
            raise _Refused(f'--group-of takes one person id, for example --group-of '
                           f'p-pk4bz9swq7; {group_of!r} is not one. Nothing was written.',
                           'bad-id')
        if pid not in everyone:
            raise _Refused(f'{fmt_id_display(pid)} is not in the index. Check the id with '
                           f'`fha find {fmt_id_display(pid)}`, or run `fha index` if the '
                           'record is new. Nothing was written.', 'not-found')
        group = next(g for g in connected_groups(conn, everyone) if pid in g)
        lost = sorted(g for g in group if g not in arch.people)
        if lost:
            raise _Refused(f'The index names {len(lost)} person(s) in this group with no record '
                           f'file now ({", ".join(fmt_id_display(g) for g in lost[:5])}): it '
                           'is out of date. Run `fha index`, then the same command again. '
                           'Nothing was written.', 'stale-index')
        people.extend(group)
    people = sorted(dict.fromkeys(people), key=lambda p: (arch.name(p).casefold(), p))
    return people, list(dict.fromkeys(sources))


# ── The plan ─────────────────────────────────────────────────────────────────

# A folder named for a record keeps this much of its title: the record's own
# path sits under it, and Windows stops at 260 characters.
_FOLDER_TITLE_MAX = 40


def _folder_name(arch: _Archive, people: list[str], sources: list[str]) -> str:
    """`{yyyy-mm-dd}_{slug}`: the surname most of the people share, else the
    first record's title, cut between words when it is long; `-2`, `-3` when
    that folder is already there."""
    surnames = collections.Counter()
    for pid in people:
        meta = arch.people[pid]['meta']
        surname = meta.get('surname') or stub_slug_name(arch.people[pid]['name'])[0]
        if surname:
            surnames[slugify(str(surname).replace('_', '-'))] += 1
    if surnames:
        slug = sorted(surnames.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
    else:
        slug = slugify(arch.name(sources[0])) if sources else 'set-aside'
        if len(slug) > _FOLDER_TITLE_MAX:
            slug = slug[:_FOLDER_TITLE_MAX + 1].rsplit('-', 1)[0][:_FOLDER_TITLE_MAX]
    base = f'{_today()}_{slug}'
    name, n = base, 2
    while (arch.root / SET_ASIDE_DIR / name).exists():
        name, n = f'{base}-{n}', n + 1
    return name


def _site_person(config: dict, key: str) -> str | None:
    site = config.get('site')
    raw = site.get(key) if isinstance(site, dict) else None
    if not raw:
        return None
    pid = normalize_id(strip_link_wrapper(_as_ref(raw)))
    return pid if is_valid_id(pid) else None


def _never_set_aside(arch: _Archive, config: dict, conn, people: list[str],
                     root_pid: str | None) -> list[str]:
    """The people no override sets aside: the root person, the site's home
    and featured people, and anyone with an Ahnentafel number."""
    numbers: dict[str, int] = {}
    if root_pid:
        try:
            seed = root_generation_seed_position(resolve_root_generation(config))
        except FhaConfigError:
            seed = 1
        numbers = build_ahnentafel_map(conn, root_pid, root_position=seed)
    special = {'root_person': root_pid, 'home_person': _site_person(config, 'home_person'),
               'featured_person': _site_person(config, 'featured_person')}
    lines = []
    for pid in people:
        why = []
        if pid == special['root_person']:
            why.append("the archive's root_person (fha.yaml)")
        for key in ('home_person', 'featured_person'):
            if pid == special[key]:
                why.append(f"the site's {key} (fha.yaml)")
        if pid in numbers:
            why.append(f'Ahnentafel number {numbers[pid]}')
        if why:
            lines.append(f'  {arch.label(pid)}: {", ".join(why)}')
    return lines


def _protected_refusal(lines: list[str]) -> _Refused:
    return _Refused(
        'These people are never set aside, even with --despite-tie: the root person, '
        "the site's home and featured people, and the direct line numbered from the "
        'root person.\n' + '\n'.join(lines) + '\nTake them out of the list (or change '
        'fha.yaml first). Nothing was written.', 'protected')


def _chain_words(kin, root_pid: str, root_name: str, pid: str) -> str:
    if pid == root_pid:
        return 'the root person'
    found = kinship_path(kin, root_pid, pid)
    if not found or not found.get('path'):
        return f'joined to {root_name} by accepted ties'
    words = found['rendered']
    return f"{root_name}'s {words[len('your '):]}" if words.startswith('your ') else words


def _family(arch: _Archive, conn, everyone: list[str], people: list[str],
            root_pid: str | None, despite_tie: bool, protected: list[str]) -> dict:
    """Who in the set the family's ties reach (refused unless
    --despite-tie), and the records the set shares with the family."""
    going = set(people)
    out = {'root': root_pid, 'root_name': arch.name(root_pid) if root_pid else None,
           'tied': [], 'shares': [], 'chain': None}
    if not root_pid or root_pid not in everyone:
        out['root'] = None
        return out
    family = next((g for g in connected_groups(conn, everyone) if root_pid in g), {root_pid})
    tied = [pid for pid in people if pid in family]
    if tied:
        kin = kin_graph(conn)
        out['tied'] = [{'id': pid, 'name': arch.name(pid),
                        'chain': _chain_words(kin, root_pid, out['root_name'], pid)}
                       for pid in tied]
        if not despite_tie:
            shown = out['tied'][:10]
            more = len(tied) - len(shown)
            whole = (f'The group takes in the root person, {arch.label(root_pid)}: '
                     'accepted ties join it to the family.\n' if root_pid in going else '')
            raise _Refused(
                whole
                + f"Not set aside: {len(tied)} of them {'is' if len(tied) == 1 else 'are'} "
                f"joined to {arch.label(root_pid)}'s family by an accepted relationship.\n"
                + '\n'.join(f"  {arch.label(t['id'])}: {t['chain']}" for t in shown)
                + (f'\n  … and {more} more' if more > 0 else '')
                + ('\nSome of them are never set aside, even with --despite-tie:\n'
                   + '\n'.join(protected)
                   + '\nTake them out of the list (or change fha.yaml first). If a tie is '
                     'wrong, dispute the claim that makes it (`fha relate` shows the chain). '
                     'Nothing was written.' if protected else
                   '\nIf a tie is wrong, dispute the claim that makes it first (`fha relate` '
                   'shows the chain). To set them aside anyway, with the ties, run the same '
                   'command with --despite-tie. Nothing was written.'), 'tied')
    family = family - going
    if not family:
        return out
    graph = connection_graph(conn)
    for sid, rec in sorted(graph.sources.items()):
        theirs = [p for p in rec['people'] if p in going]
        ours = [p for p in rec['people'] if p in family]
        if theirs and ours:
            out['shares'].append({'source': sid, 'title': arch.name(sid) if sid in arch.sources
                                  else rec['title'], 'theirs': theirs, 'family': ours})
    if not out['shares']:
        found = connection_path(graph, going, family)
        if found and found.get('path'):
            out['chain'] = [{'from': h['from'], 'to': h['to'], 'kind': h['kind'],
                             'label': h['label'], 'source': h['source']}
                            for h in found['path']]
    return out


def _relationship_entries(arch: _Archive, pid: str):
    """(entry, line number) for each `relationships:` entry on one person,
    the k-th `to:` line read as the k-th entry."""
    entries = arch.people[pid]['meta'].get('relationships')
    if not isinstance(entries, list):
        return []
    text = arch.text(arch.people[pid]['path'])
    if text is None:
        raise _unreadable_files_refusal([arch.people[pid]['path']], arch.root)
    lines = text.split('\n')
    numbers = [i + 1 for i, key, _item in _frontmatter_items(lines) if key == 'relationships']
    out = []
    for k, entry in enumerate(e for e in entries if isinstance(e, dict)):
        out.append((entry, numbers[k] if k < len(numbers) else None))
    return out


def _guesses_across(arch: _Archive, going: set[str]) -> list[dict]:
    """Each guessed tie (`status: hypothesis`) between someone going and
    someone staying, on either person's record: the owner's own guess that
    they are family."""
    out = []
    for pid in sorted(arch.people):
        for entry, line in _relationship_entries(arch, pid):
            if not relationship_entry_is_guess(entry):
                continue
            to = arch.person(_as_ref(entry.get('to')))
            if to and (pid in going) != (to in going):
                out.append({'path': _rel(arch.people[pid]['path'], arch.root), 'line': line,
                            'person': pid, 'to': to})
    return out


def _entry_key_line(lines: list[str], line: int | None, key: str) -> int | None:
    """The line number of `key:` in the `relationships:` entry line `line`
    belongs to. None when the entry opens with that key (`- source: …`) or
    the list is not written one entry under the other: that one is left for
    him to change."""
    found = _relationship_block_items([_bare(ln) for ln in lines])
    for start, end in found[2] if found and line else ():
        if start <= line - 1 < end:
            indent = len(re.match(r'^\s*-\s*', lines[start]).group(0))
            return next((n + 1 for n in range(start + 1, end)
                         if re.match(rf'^ {{{indent}}}{key}\s*:', lines[n])), None)
    return None


def _plan_relationship_entries(arch: _Archive, going: set[str], leaving: set[str],
                               going_sources: set[str]) -> list[dict]:
    """Each `relationships:` entry on a person who stays that names someone
    going, cites a claim that leaves, or gives a record that goes as its
    `source:`, with its line and what it loses. One that names someone going
    comes off whole. Any other stays, even with no record left behind it
    (`bare`): the tie is still what he wrote."""
    edits = []
    for pid in sorted(arch.people):
        if pid in going or is_merged_meta(arch.people[pid]['meta']):
            continue
        path = arch.people[pid]['path']
        for entry, line in _relationship_entries(arch, pid):
            to = arch.person(_as_ref(entry.get('to')))
            claims = relationship_entry_claim_ids(entry)
            cited = [c for c in claims if c in leaving]
            source = min(_item_targets(arch, entry.get('source')) & going_sources, default=None)
            source_line = (_entry_key_line((arch.text(path) or '').split('\n'), line, 'source')
                           if source else None)
            if to in going or cited or source_line:
                guess = relationship_entry_is_guess(entry)
                edits.append({'path': _rel(path, arch.root), 'line': line,
                              'person': pid, 'to': to, 'claims': cited,
                              'source': source if source_line else None,
                              'source_line': source_line,
                              'names_them': to in going, 'guess': guess,
                              'bare': (to not in going and not guess and cited == claims
                                       and (bool(source_line) or not entry.get('source')))})
    return edits


def _source_files(arch: _Archive, sid: str) -> list[str]:
    """The files one source lists, each as an archive path."""
    files = arch.sources[sid]['meta'].get('files')
    out = []
    for entry in files if isinstance(files, list) else []:
        raw = entry.get('file') if isinstance(entry, dict) else entry
        if raw:
            out.append(str(raw).replace('\\', '/').lstrip('./'))
    return out


def _people_by_face_name(conn) -> dict[str, set[str]]:
    """{name: everyone it can mean} for the names a face in a photo can
    carry, read as `fha photoindex` reads them: a `face_tags:` entry, then a
    name or another name."""
    out: dict[str, set[str]] = {}
    for sql in ("SELECT tag, person_id FROM person_face_tags WHERE tag != ''",
                'SELECT name, id FROM persons UNION SELECT variant, person_id FROM person_variants'):
        found = collections.defaultdict(set)
        for name, pid in conn.execute(sql):
            found[name].add(pid)
        out = {**found, **out}
    return out


def _shared_site(arch: _Archive, conn):
    """What the shared site shows as the archive stands (SPEC §21): the ids
    of everyone it withholds (living, perhaps living or private), and a
    function that says whether a record that names one of them has no page
    there, given everyone the record names."""
    marks = export_privacy(conn, arch.root)
    rows = {r['id']: r for r in conn.execute('SELECT id, living, merged_into FROM persons')}
    carried = living_carried_to_survivors(conn)
    withheld = {pid for pid, row in rows.items()
                if person_withheld(conn, row, marks, rows.get, carried=carried)}
    # Each accepted claim that may be told, and whether it says "not".
    told = {cid: bool(negated) for cid, negated in conn.execute(
        'SELECT c.id, COALESCE(c.negated, 0) FROM claims c JOIN sources s ON s.id = c.source_id '
        f"WHERE c.status = 'accepted' AND {public_source_sql()}") if cid not in marks.restricted_claims}

    def no_page(sid: str, named: set[str]) -> bool:
        meta, verdicts = arch.sources[sid]['meta'], []
        for claim in arch.sources[sid]['claims']:
            cid = normalize_id(str(claim.get('id')))
            people = [(arch.survivor(p), r) for p, r in claim_people_with_roles(claim, arch.alias_map)]
            if people and cid in told:
                verdicts.append(claim_people_verdict(
                    claim.get('type'), people, withheld=withheld.__contains__,
                    restricted=marks.restricted_persons.__contains__, negated=told[cid]))
        return (sid in marks.restricted_sources
                or not marks.restricted_persons.isdisjoint(map(arch.survivor, named))
                or not record_keeps_its_page(meta.get('source_type'), verdicts, lambda: (
                    creative_work_is_picture(meta.get('subtype'), _source_files(arch, sid)))))
    return withheld, no_page


class _Photos:
    """The photos of the records that go: the files each record lists, and
    what the photo catalog adds, when there is one: other versions of the
    same photo (a crop, the back), and a photo that carries the record's code.
    One that a record that stays lists too still has a record, so it stays
    where he put it. The catalog is read as it stands, and no photo is
    opened."""

    def __init__(self, arch: _Archive, config: dict, sources: list[str]) -> None:
        self.arch, self.config, self.conn, self.sources = arch, config, None, sources
        # Each path, case folded -> (the path as written, its record).
        self.of: dict[str, tuple[str, str]] = {}
        for sid in sources:
            for path in _source_files(arch, sid):
                self.of.setdefault(path.casefold(), (path, sid))
        self.listed = [path for path, _sid in self.of.values()]
        # The records that stay and list a photo or a document, by the file.
        self.staying: dict[str, list[str]] = {}
        for sid in sorted(arch.sources.keys() - set(sources)) if sources else ():
            for path in _source_files(arch, sid):
                self.staying.setdefault(same_photo_key(path), []).append(sid)
        self.cataloged: list[str] = []
        self.conn = open_photo_catalog(arch.root)
        if self.conn is None:
            return
        rows = [(path, normalize_id(source or ''), group or path) for path, source, group in
                self.conn.execute("SELECT path, source_id, group_id FROM photos "
                                  "WHERE path NOT LIKE 'MISSING:%' ORDER BY path")]
        groups: dict[str, str] = {}
        for path, source, group in rows:
            listed = self.of.get(path.casefold())
            if listed or source in sources:
                groups.setdefault(group, listed[1] if listed else source)
        for path, source, group in rows:
            # A version filed under a record that stays is that record's.
            if group in groups and (source in ('', *sources) or path.casefold() in self.of):
                self.of.setdefault(path.casefold(), (path, groups[group]))
                self.cataloged.append(path)

    def close(self) -> None:
        if self.conn:
            self.conn.close()

    def _alias(self, path: Path) -> str:
        """A file on disk as a record writes it (`photos/1880/thomas.jpg`)."""
        photo = path_to_alias(path, 'photos', self.config, self.arch.root)
        return photo if photo.startswith('photos/') else \
            path_to_alias(path, 'documents', self.config, self.arch.root)

    def _on_disk(self, paths: list[Path]) -> str | None:
        return next((self._alias(path) for path in paths if path.is_file()), None)

    def kept_by(self, path: str) -> list[str]:
        """The records that stay and list this photo, or a version of it."""
        return self.staying.get(same_photo_key(path), [])

    def listed_too(self) -> list[dict]:
        """Each record that stays and lists a photo or a document of one that
        goes, with the files both list. If the two are records of one thing he
        wants them joined: once one is set aside, every link and caption that
        names it is off the pages. `merge` is False for two that `fha source
        merge` refuses, because their accepted claims name nobody in common
        (read as it reads them, by code only)."""
        def named(sid: str) -> set[str]:
            return {self.arch.survivor(pid) for claim in self.arch.sources[sid]['claims']
                    if str(claim.get('status') or '').strip().lower() == 'accepted'
                    for pid in claim_people(claim, None)}
        both: dict[tuple[str, str], dict[str, str]] = collections.defaultdict(dict)
        for sid in self.sources:
            for path in _source_files(self.arch, sid):
                for stays in self.kept_by(path):
                    both[stays, sid].setdefault(same_photo_key(path), path)
        out = []
        for (stays, sid), files in both.items():
            kept, gone = named(stays), named(sid)
            out.append({'source': stays, 'going': sid, 'files': list(files.values()),
                        'merge': not (kept and gone) or bool(kept & gone)})
        return out

    def meant(self, ref: object) -> tuple[str, str] | None:
        """(the photo, its record) when `ref`, a picture named by its file (a
        path or only the file name), means a photo of a record that goes that
        no record that stays lists too."""
        hit = self._named(ref)
        return hit if hit and not self.kept_by(hit[0]) else None

    def shown_by(self, sid: str, written: object) -> tuple[str, str] | None:
        """(the photo, a record that stays and lists it) for a portrait
        `written` as the code of the record `sid` that goes, or as the code of
        one that was joined to it, or None when no record that stays lists it.
        The photo is the one `fha site` shows for the code."""
        code = next((i for i in extract_bare_ids(_as_ref(written)) if self.arch.canon(i) == sid), sid)
        path = picture_shown(self.arch.sources[sid]['meta'], code, self.conn) or ''
        kept = self.kept_by(path)
        return (path, kept[0]) if kept else None

    def _named(self, ref: object) -> tuple[str, str] | None:
        """(the photo, its record) when `ref` means a photo of a record that
        goes. One not written as the record writes it is looked for as `fha
        site` looks for it, in the folder it names, in the catalog and then
        by its name on disk, and on none of them (a drive that is not
        connected) by its name among the files the record lists."""
        ref = ref.strip().replace('\\', '/') if isinstance(ref, str) else ''
        name = '/' + ref.rsplit('/', 1)[-1].casefold()
        if id_type_of(ref) or not any(f'/{path}'.endswith(name) for path in self.of):
            return None
        if os.path.isabs(ref):
            ref = self._alias(Path(ref))
        if ref.casefold() in self.of:
            return self.of[ref.casefold()]
        photos = resolve_path('photos', self.config, self.arch.root)
        ways = [resolve_path(ref, self.config, self.arch.root), self.arch.root / ref, photos / ref]
        found = self._on_disk(ways) if '/' in ref else None
        if found is None and self.conn:
            found = catalog_photo_named(self.conn, ref)
        if found is None:
            found = self._on_disk([*ways, photos / ref.rsplit('/', 1)[-1]])
        if found is not None:
            return self.of.get(found.removeprefix('MISSING:').casefold())
        return next((hit for path, hit in self.of.items()
                     if f'/{path}'.endswith(f'/{ref.casefold()}')), None)

    def shown_as(self, by_face_name: dict[str, set[str]]) -> list[dict]:
        """Who these photos show as whatever becomes of their record: the
        people whose `p-` code is among a photo's keywords (`by`: 'code'), and
        those a name on a face in it means ('face', a name that two people
        share meaning nobody), less anyone named by a record that stays and
        lists the photo. `fha photoindex` ties a photo to a person by these,
        and set-aside never writes to a photo."""
        def asked(sql: str) -> list:
            return _in_batches(self.conn, sql, self.cataloged) if self.cataloged else []
        found = [(path, normalize_id(word), 'code') for path, word in asked(
            'SELECT path, keyword FROM photo_keywords WHERE path IN ({})') if id_type_of(word) == 'P']
        found += [(path, *by_face_name[name], 'face') for path, name in asked(
            'SELECT path, name FROM photo_face_regions WHERE path IN ({})')
            if len(by_face_name.get(name, ())) == 1]
        people = self.arch.people
        return [{'path': path, 'person': pid, 'by': by} for path, pid, by in sorted(
            {hit for hit in found if hit[1] in people and not is_merged_meta(people[hit[1]]['meta'])})
            if not any(pid in self.arch.source_people(sid) for sid in self.kept_by(path))]

    def held_for(self, withheld: set[str], no_page, by_face_name, going: set[str]) -> list[str]:
        """The photos and scans that the people going keep off the shared
        site as it stands (`_shared_site`), whoever and whatever else does
        too: each has their code, or a name on a face that can mean one of
        them, or a record that names them and has no page there. One that has
        no place there is listed all the same, since he may mark it for the
        site later. What is `said` of one version of a photo (its codes and
        marks, the names on its faces, the records that list it) goes for all
        of them."""
        at, said, shows = {}, collections.defaultdict(set), collections.defaultdict(set)
        # First its codes and marks (0), then the names on its faces (1): the
        # code of one of the people a name can mean says whose face it is. A
        # `RELATED:` mark (3) does not.
        for path, group, word, kind in self.conn.execute(
                "SELECT REPLACE(path, 'MISSING:', ''), COALESCE(group_id, path), word, kind "
                'FROM photos JOIN (SELECT path, person_ref AS word, 2 AS kind FROM photo_people UNION ALL '
                'SELECT path, name, 1 FROM photo_face_regions UNION ALL '
                "SELECT path, keyword, 3 * (keyword LIKE 'RELATED%') FROM photo_keywords UNION ALL "
                'SELECT path, source_id, 0 FROM photos) USING (path) ORDER BY kind') if self.conn else ():
            at[path.casefold()] = path, group
            if kind == 2:
                shows[path.casefold()].add(word)
            if kind != 1 or not by_face_name.get(word, set()) & said[group]:
                # The code of a record since joined to another means the one that was kept.
                said[group].add(word if kind == 1 else self.arch.canon(
                    related_keyword_target(word) or normalize_id(word or '')))
        # The code of a record set aside before still says who is in the photo.
        for path, people in set_aside_photo_people(
                self.conn, self.arch.root, read_set_aside(self.arch.root)).items() if self.conn else ():
            said[at[path.casefold()][1]].update(map(self.arch.person, people))
            shows[path.casefold()].update(map(self.arch.person, people))
        theirs = withheld & going
        keeps = theirs | {name for name, people in by_face_name.items() if people & theirs}
        for sid in self.arch.sources:
            named = set(map(self.arch.survivor, self.arch.source_people(sid)))
            for path in _source_files(self.arch, sid):
                said[at.setdefault(path.casefold(), (path, path))[1]].add(sid)
                named |= shows[path.casefold()]     # a record names whoever its pictures show
            if named & theirs and no_page(sid, named):
                keeps.add(sid)
        return sorted(path for path, group in at.values()
                      if is_catalogued_photo_name(path) and said[group] & keeps)

    def not_read(self) -> list[str]:
        """The photos the records list that the catalog does not hold, so
        who they show as is not known."""
        held = {path.casefold() for path in self.cataloged}
        return [path for path in self.listed if path.startswith('photos/')
                and is_catalogued_photo_name(path) and path.casefold() not in held]

    def last_read(self) -> str:
        """The day `fha photoindex` last read every photo, '' when not known."""
        day = self.conn and self.conn.execute(
            'SELECT value FROM meta WHERE key = ?', (PHOTOINDEX_SCANNED_KEY,)).fetchone()
        return day[0] if day else ''


# Header fields that name one other record, as a value or a list: another copy
# of the same record (SPEC Appendix A.6), and a person's portrait (§9), which
# can name a photo of the record by its file too.
_RECORD_FIELDS = ('copy_of', 'profile_photo')


def _plan_fields(arch: _Archive, going: set[str], going_sources: set[str],
                 photos: _Photos) -> list[dict]:
    """Each header field of a person or record that stays that names a
    record going: `copy_of:`, `profile_photo:` (or one of its photos, by the
    file: `photo`), and the `obtained:` under `original:` (SPEC Appendix
    A.6). The field comes off, or its entry when it is a list, and
    `original:` with it when it held nothing else. A portrait whose photo a
    record that stays lists too (`kept_by`) stays: one given as the record's
    code becomes the photo (`to`)."""
    edits = []
    records = [(pid, rec) for pid, rec in arch.people.items() if pid not in going]
    records += [(sid, rec) for sid, rec in arch.sources.items() if sid not in going_sources]

    def named(value) -> str | None:
        return min(set().union(*(_item_targets(arch, v) for v in _entries(value)))
                   & going_sources, default=None)
    for _rid, rec in records if going_sources else ():
        meta = rec['meta']
        original = meta.get('original')
        obtained = named(original.get('obtained')) if isinstance(original, dict) else None
        if not (obtained or photos.meant(meta.get('profile_photo'))
                or any(meta.get(f) and named(meta[f]) for f in _RECORD_FIELDS)):
            continue
        rel = _rel(rec['path'], arch.root)
        lines = [_bare(ln) for ln in (arch.text(rec['path']) or '').split('\n')]

        def add(i: int, kind: str, field: str, sid: str, photo: str | None = None,
                stays: tuple[str, str] | None = None, rel=rel) -> None:
            to, kept_by = stays or (None, None)
            edits.append({'path': rel, 'line': i + 1, 'kind': kind, 'field': field, 'id': sid,
                          'photo': photo, 'to': to, 'kept_by': kept_by})
        for i, key, value in sorted(_frontmatter_items(lines) + _frontmatter_scalars(lines)):
            photo, sid = None, named(value) if key in _RECORD_FIELDS else None
            if key == 'profile_photo' and not sid:
                photo, sid = photos.meant(value) or (None, None)
            if sid:
                top = _TOP_KEY_RE.match(lines[i])
                whole = top and re.match(r'(?!\[)|\[\[(?!\[)', top.group(2).strip())
                stays = photos.shown_by(sid, value) \
                    if key == 'profile_photo' and whole and not photo else None
                add(i, 'value' if stays else 'scalar' if whole else 'item', key, sid, photo, stays)
        end = frontmatter_fence_span(lines)[1]
        at = next((i for i in range(end) if re.match(r'^original:\s*(#.*)?$', lines[i])), None)
        if obtained and at is not None:
            if len(original) == 1:
                add(at, 'scalar', 'original', obtained)
                continue
            for i in range(at + 1, _block_end(lines, at, end)):
                if re.match(r'^\s+obtained\s*:', lines[i]):
                    add(i, 'nested', 'original', obtained)
    return sorted(edits, key=lambda e: (e['path'], e['line']))


# The claim fields that hold other claims' ids (SPEC §8.4). A claim that
# stays and points at one that leaves loses that id, so `fha lint` finds
# nothing that stays still naming a claim that left.
_CLAIM_LINK_FIELDS = ('corroborates', 'contradicts')


def _claim_ids_in(value) -> list[str]:
    """The claim ids a `corroborates:`-style value names, as written: a
    list, one id, or `[[c-…]]` links."""
    items = value if isinstance(value, list) else ([] if value is None else [value])
    return [normalize_id(strip_link_wrapper(_as_ref(v)).strip()) for v in items]


def _plan_claim_links(arch: _Archive, going_sources: set[str],
                      leaving: set[str]) -> list[dict]:
    """Each id of a claim that leaves, named by a record that stays: a kept
    claim's `corroborates:` or `contradicts:`, and a source's `merged_from:`
    list of the claims a merge brought in. With file and line, so the owner
    can see each one and `--apply` takes exactly those off."""
    edits = []
    for sid in sorted(arch.sources):
        if sid in going_sources:
            continue
        src = arch.sources[sid]
        rel = _rel(src['path'], arch.root)
        lines = src['lines']
        block = _find_claims_block(lines)
        spans = _claim_item_spans(lines, block)[1] if block else []
        by_id = {}
        for k, (s, e) in enumerate(spans):
            m = next((re.match(r'^\s*-?\s*id:\s*(\S+)', _bare(lines[n]))
                      for n in range(s, e) if re.match(r'^\s*-?\s*id:', _bare(lines[n]))), None)
            if m:
                by_id[normalize_id(m.group(1).strip('"\''))] = (s, e)
        for claim in src['claims']:
            cid = normalize_id(str(claim.get('id') or ''))
            if not cid or cid in leaving:
                continue
            for field in _CLAIM_LINK_FIELDS:
                ids = [c for c in dict.fromkeys(_claim_ids_in(claim.get(field)))
                       if c in leaving]
                if not ids:
                    continue
                s, e = by_id.get(cid, (0, 0))
                line = next((n + 1 for n in range(s, e)
                             if re.match(rf'^\s*-?\s*{field}:', _bare(lines[n]))), None)
                edits.append({'path': rel, 'source': sid, 'claim': cid, 'field': field,
                              'ids': ids, 'line': line})
        merged = src['meta'].get('merged_from')
        if isinstance(merged, list) and any(
                set(_claim_ids_in(m.get('claims'))) & leaving for m in merged
                if isinstance(m, dict)):
            span = frontmatter_fence_span(lines)
            inside = False
            for i in range(span[0] + 1, span[1]) if span else ():
                text = _bare(lines[i])
                if _TOP_KEY_RE.match(text):
                    inside = text.startswith('merged_from:')
                    continue
                if not inside:
                    continue
                ids = [c for c in extract_bare_ids(text) if normalize_id(c) in leaving]
                if ids:
                    edits.append({'path': rel, 'source': sid, 'claim': None,
                                  'field': 'merged_from',
                                  'ids': [normalize_id(c) for c in dict.fromkeys(ids)],
                                  'line': i + 1})
    return edits


def _plan_sources(arch: _Archive, going: set[str], asked: list[str]) -> tuple[list, list, set]:
    """The records that go and those kept with people taken off, and the
    ids of every claim that leaves."""
    going_sources, kept, leaving = [], [], set()
    for sid in sorted(arch.sources):
        named = arch.source_people(sid)
        theirs = [p for p in named if p in going]
        if sid in asked or (named and not set(named) - going):
            going_sources.append(sid)
            leaving.update(normalize_id(str(c['id'])) for c in arch.sources[sid]['claims']
                           if c.get('id'))
            continue
        if not theirs:
            continue
        src = arch.sources[sid]
        removed = [{'id': pid, 'line': i + 1} for i, key, item in _frontmatter_items(src['lines'])
                   if key == 'people' for pid in [arch.person(item)] if pid in going]
        # Who speaks on it, how it writes a name (SPEC §14 needs that person
        # linked here), a quote's speaker: each entry naming them comes off.
        header_removed = [{'field': field, 'id': pid, 'line': line}
                          for field, line, pid in header_people(arch, sid) if pid in going]
        claims_leaving, claims_losing = [], []
        for claim in src['claims']:
            who = claim_people(claim, arch.alias_map)
            if not set(who) & going:
                continue
            cid = normalize_id(str(claim.get('id') or ''))
            entry = {'id': cid, 'value': str(claim.get('value') or '')}
            ties = claim_tie_pairs(claim, arch.alias_map)
            crossing = [t for t in ties if len(t & going) == 1]
            staying = sorted({p for t in ties if not t & going for p in t},
                             key=lambda p: (arch.name(p).casefold(), p))
            loses = dict(entry, loses=[p for p in who if p in going], keeps_tie=staying)
            # Whose fact the claim is, by `_lib.claim_subjects` (SPEC §8.3):
            # a birth's child, a death's deceased, a census household; every
            # party of a marriage or relationship, which records the tie.
            subjects = claim_subjects(claim.get('type'),
                                      claim_persons_with_roles(claim, arch.alias_map))
            if not set(who) - going:
                claims_leaving.append(dict(entry, why='names-only-them'))
            elif staying:
                # It also ties two people who stay ("Walter is a child of
                # Edwin and Nora" when only Edwin goes): it keeps its place,
                # so Walter keeps his mother, and only Edwin comes off it.
                claims_losing.append(loses)
            elif subjects and not set(subjects) & going:
                # A staying person's own life fact (Nora's birth naming the
                # father who goes): it stays hers, without him.
                claims_losing.append(loses)
            elif subjects and set(subjects) <= going:
                # Their own fact, with someone who stays on the side (Edwin's
                # death, Louisa the informant): it leaves whole, so his death
                # never reads as one of her events.
                claims_leaving.append(dict(entry, why='their-fact'))
            elif crossing:
                # The tie between them is what it records (a marriage, a
                # parent and child, neighbors): it leaves whole.
                claims_leaving.append(dict(entry, why='tie'))
            else:
                claims_losing.append(loses)
        leaving.update(c['id'] for c in claims_leaving if c['id'])
        kept.append({'id': sid, 'title': src['title'], 'path': _rel(src['path'], arch.root),
                     'stays': sorted(p for p in named if p not in going),
                     'people_removed': removed, 'header_removed': header_removed,
                     'claims_leaving': claims_leaving,
                     'claims_losing': claims_losing})
    return going_sources, kept, leaving


def _plan_events(arch: _Archive, going: set[str], going_sources: set[str],
                 leaving: set[str]) -> tuple[list[str], list[dict]]:
    """Events whose subjects all go (they go too), and each list entry
    removed from an event that stays."""
    goes, edits = [], []

    def resolve(raw: str, want: str) -> str | None:
        return resolve_event_ref(raw, want, arch.known_ids, arch.ref_map)

    for eid, rec in sorted(arch.events.items()):
        subjects = [resolve(r, 'P') for r in rec['event'].subjects]
        if subjects and all(s in going for s in subjects):
            goes.append(eid)
            continue
        wants = dict(_EVENT_LIST_FIELDS)
        for i, key, item in _frontmatter_items(rec['lines']):
            if key not in wants:
                continue
            rid = resolve(item, wants[key])
            if rid and (rid in going or rid in going_sources or rid in leaving):
                edits.append({'path': _rel(rec['path'], arch.root), 'line': i + 1,
                              'event': eid, 'field': key, 'id': rid})
    return goes, edits


def _events_left_bare(arch: _Archive, edits: list[dict]) -> list[str]:
    """The events that keep their place and lose the last record and claim
    behind them."""
    lost = collections.Counter(e['event'] for e in edits if e['field'] in ('sources', 'claims'))
    return [eid for eid, n in lost.items()
            if n == len(arch.events[eid]['event'].sources) + len(arch.events[eid]['event'].claims)]


_REFS_LINE_RE = re.compile(r'^\s*-\s*refs:\s*\[(.*?)\]')


def _frontmatter_scalars(lines: list[str]) -> list[tuple[int, str, str]]:
    """(line index, key, value as written) for each top-level frontmatter
    key holding one value (`author: "[[p-…|Name]]"`)."""
    span = frontmatter_fence_span(lines)
    out = []
    for i in range(span[0] + 1, span[1]) if span else ():
        top = _TOP_KEY_RE.match(lines[i].rstrip('\r'))
        if top and top.group(2).strip() and not top.group(2).strip().startswith('['):
            out.append((i, top.group(1), _yaml_item(top.group(2))))
    return out


# A picture put in his writing, by its file or its record's code (SPEC §21).
_PICTURE_RE = re.compile(r'!\[\[\s*([^\[\]|]+?)\s*(?:\|[^\[\]]*)?\]\]')

# A paragraph of his writing is read whole, however he wrapped it, and with its
# links covered, so that a comma or a full stop in one is never taken for his:
# a citation or a picture, which comes out, by `_CITED`, a record shown by its
# title by `_TITLED`, and any other link by `x`.
_CITED, _TITLED = '\x01', '\x02'
_LIST_MARK = r'(?:[-*+]|\d{1,3}[.)])'
_ONLY_MARKS_RE = re.compile(rf'\s*(?:>\s*)*(?:{_LIST_MARK}\s*)?')
# What may stand before the first word of a paragraph or of a header field.
_START_RE = re.compile(rf'(?:[A-Za-z_][\w-]*:)?\s*(?:>\s*)*(?:{_LIST_MARK}\s+)?["\'“‘]?')
_POINTS_AT_RE = re.compile(r'(?:[(\[:]|\b(?:and|as|at|by|from|in|is|of|on|or|per|see|the|to|via|was|with))'
                           r'\s*$', re.I)
# What follows a title that ends a clause: more of them, then a stop or the
# end of the line.
_CLAUSE_ENDS = rf'[\s,;{_TITLED}]*(?:[.,;:!?"\']|(?m:$))'
# What parts a citation from the words before it, or from the next citation.
_PARTED = r'\s*(?:,(?:\s*\band\b)?|\band\b|[;·&–—]|(?<=\s)-(?=\s))\s*'
# What follows a citation before his next word: the stop that ends the words
# above it, and the space.
_GOES_ON_RE = re.compile(rf'([.,;:!?)\]]*["\'”’]?)[ \t]*(?=[^\W\d_]|[("“‘{_CITED}{_TITLED}])')


def _covered(arch: _Archive, text: str, numbered: bool) -> tuple[str, list[tuple]]:
    """A paragraph with its links covered, and spaces for the `>` marks of its
    later lines; and the links in order: (id, the words he gave it, its span,
    what is done with it). `numbered`: the site shows a record cited here as
    a small number, so a link with no words of its own is a 'citation', as a
    link to a claim is everywhere."""
    links = []
    for rid, display, (a, b) in arch.line_links(text):
        embed = text[:a].endswith('!')
        kind = {'C': 'citation', 'S': 'picture' if embed else 'words' if display else
                'citation' if numbered else 'title'}.get(id_type_of(rid), 'name')
        links.append((rid, display, (a - embed, b), kind))
    for _rid, _display, (a, b), kind in links:
        mark = {'citation': _CITED, 'picture': _CITED, 'title': _TITLED}.get(kind, 'x')
        text = text[:a] + mark * (b - a) + text[b:]
    return re.sub(r'(?<=\n)[ \t]*(?:>[ \t]*)+', lambda m: ' ' * len(m.group()), text), links


def _ends_a_clause(text: str, a: int, b: int) -> bool:
    """Does the title at `a` to `b` of a covered paragraph stand after his
    words, at the end of a sentence or a part of one? The site puts it in
    brackets there in a proof ("born in New York (1880 U.S. Census …)."), or
    the title would run on from the words before it. Words that point at the
    record ("see", "from") take the title as it is."""
    return bool(re.match(_CLAUSE_ENDS, text[b:])) and not (
        _START_RE.fullmatch(text[:a]) or _POINTS_AT_RE.search(text[:a]))


def _citation_span(text: str, a: int, b: int) -> tuple[int, int, str]:
    """What comes out of a covered paragraph with the citation at `a` to `b`:
    the space before it, brackets that hold nothing else, and the comma, dash
    or "and" that parts it from another citation or would be left hanging;
    and what is put in its place. That is nothing, or, where the space before
    it is a line break, the stop that follows it and the break, so the line
    above ends the sentence and no line opens with a stop."""
    while text[:a].rstrip().endswith('(') and text[b:].lstrip().startswith(')'):
        a, b = text.rindex('(', 0, a), text.index(')', b) + 1
    opens = _START_RE.fullmatch(text[:a])
    first = opens or re.search(r'(?:[(\[“‘]|\s["\'])$', text[:a])
    before = None if first else re.search(_PARTED + '$', text[:a])
    after = re.compile(_PARTED).match(text, b)
    rest = text[b:].lstrip()
    if before and text[:before.start()].endswith(_CITED):
        a = before.start()
    elif after and text[after.end():].startswith(_CITED):
        b = after.end()
    elif before and (rest in ('', '"', "'", '”', '’') or re.match(r'[.,;:!?)·–—|]|-\s', rest)):
        a = before.start()
    if first and rest and not text[b:].startswith(_CITED):
        stops = '.!?' if opens else ''
        b = len(text) - len(re.sub(rf'^(?:[{stops},;:·&–—]|-(?=\s))\s*', '', rest))
    above = len(text[:a].rstrip())      # where his words before it end
    goes_on = None if first else _GOES_ON_RE.match(text, b)
    if goes_on and '\n' in text[above:b]:
        if not goes_on[1] and '\n' in text[above:a]:
            return a, goes_on.end(), ''         # it opened its line, and his words do now
        return above, goes_on.end(), goes_on[1] + '\n'
    if b == len(text) or not (first or re.match(rf'[\w(\[{_CITED}]', text[b:])):
        a = above
    return a, b, ''


def _link_edits(arch: _Archive, text: str, numbered: bool,
                going: set[str] | None = None) -> tuple[str, list[dict]]:
    """A paragraph as it reads without its links, and the edit for each of
    them, in order: what comes out of it (`link`, from `at`), the words put in
    its place (`plain`), its `kind`, and where the link itself stood (`from`).
    Each edit's place holds once those after it are made. `going` leaves
    every other link as it is."""
    covered, links = _covered(arch, text, numbered)
    edits = []
    for rid, display, (a, b), kind in reversed(links):
        if going is not None and rid not in going:
            continue
        at, plain = a, ''
        if kind in ('citation', 'picture'):
            a, b, plain = _citation_span(covered, a, b)
            if plain:       # the break, with the marks of the line it opens
                plain = plain[:-1] + re.findall(r'\n[ \t>]*', text[a:b])[-1]
            seen = plain.replace('>', ' ')
        else:
            plain = arch.plain(rid, display, text[a:b].lstrip('!'))
            if kind == 'title' and _ends_a_clause(covered, a, b):
                plain = f'({plain})'
                if covered[:a].rstrip().endswith(_TITLED):
                    # With a comma after it, the site keeps the other's brackets.
                    a = len(covered[:a].rstrip())
                    plain = f",{text[a:at] or ' '}{plain}"
            seen = (_TITLED if kind == 'title' else 'x') * len(plain)
        edits.append({'at': a, 'from': at, 'id': rid, 'link': text[a:b], 'plain': plain, 'kind': kind,
                      **({'caption': display or ''} if kind == 'picture' else {})})
        text, covered = text[:a] + plain + text[b:], covered[:a] + seen + covered[b:]
    return text, edits[::-1]


def _only_words(text: str) -> str:
    """His lines with spaces for the `>` marks of a quoted letter and for a
    comment (`<!-- AI-DRAFT … -->`)."""
    return re.sub(r'(?m)^[ \t]*(?:>[ \t]*)+|<!--.*?-->', lambda m: ' ' * len(m.group()), text)


def _paragraph(lines: list[str], i: int, top: int) -> tuple[int, int]:
    """The first and last line of the paragraph, list entry or header field
    that line `i` is in (`top`: the first line after the header)."""
    def apart(n: int) -> bool:
        return not re.match(r'\s*(?!#{1,6}\s|---\s*$|```)\S', _only_words(lines[n])) \
            or bool(_REFS_LINE_RE.match(lines[n]))

    def begins(n: int) -> bool:
        if n > top and re.match(r'\s*>', lines[n]) and not re.match(r'\s*>', lines[n - 1]):
            return True         # a letter he quotes, under his own words
        return bool(re.match(rf'[A-Za-z_][\w-]*:|\s*{_LIST_MARK}\s' if n < top else
                             rf'\s*(?:{_LIST_MARK}\s|[a-z][\w-]*:\s|!\[\[|\||\*\*[^*]+:\*\*)',
                             _only_words(lines[n])))
    first = last = i
    if apart(i):
        return i, i
    while first > 0 and not begins(first) and not apart(first - 1):
        first -= 1
    while last + 1 < len(lines) and not apart(last + 1) and not begins(last + 1):
        last += 1
    return first, last


def _sentence_left(arch: _Archive, text: str, at: int, targets: set[str],
                   numbered: bool, header: bool) -> dict:
    """The sentence of a paragraph, or of a `header` field, that the citation
    taken out from `at` stands in, as he will read it once what goes is out
    (a citation after the full stop is of the sentence before it; on a
    "**Children:** Ethel · Frances" line, the one entry), and how many other
    records it still cites."""
    text = _only_words(text) + '\n'
    # What stands after a full stop and cites belongs to the sentence before.
    run = rf'{_CITED}[\s{_CITED}]*'
    covered = re.sub(rf'{run}(?:{_PARTED}{run})*|(?<=[.!?])\s+{_TITLED}[\s,;{_TITLED}]*(?={_CLAUSE_ENDS})',
                     lambda m: ' ' * len(m.group()), _covered(arch, text, numbered)[0])
    start, end = 0, len(text)
    for m in re.finditer(r'\s·\s', covered):
        if m.end() > at:
            end = m.start()
            break
        start = m.end()
    label = re.match(rf'\s*(?:{_LIST_MARK}\s+)?(\*\*[^*]+:\*\*)', covered) if start else None
    a, b = next(((start + a, start + b) for a, b in sentence_spans(covered[start:end])
                 if start + b > at), (start, end))
    # What goes first, as in his file: the site reads what is left around it.
    left, _ = _link_edits(arch, text[a:b], numbered, targets)
    words, stay = _link_edits(arch, left, numbered)
    if a == 0:
        words = re.sub(rf'^\s*(?:{_LIST_MARK}|#+)\s', '', words)
    if header:
        words = words if a else re.sub(r'^[\w-]+:\s*(?:[>|][-+]?\s)?', '', words)
        words = words.strip().strip('"\'')
    if label:
        words = f'{label.group(1)} {words}'
    cited = {e['id'] if id_type_of(e['id']) == 'S' else arch.claim_ids.get(e['id'])
             for e in stay if e['kind'] != 'name'} - {None}
    return {'sentence': textwrap.shorten(words.replace('**', ''), 200, placeholder=' …'),
            'records_left': len(cited)}


def _plan_links(arch: _Archive, targets: set[str], moving: set[Path], photos: _Photos,
                ) -> tuple[list[dict], list[dict], list[str], list[str], dict[str, set[str]],
                           dict[str, set[str]]]:
    """Each link in prose to something going, by file and line; each entry a
    list outside the records' own lists loses: a question's `refs:`, and the
    header fields of a note, story or place page (`people:`, `author:`); the
    file of each line inside a generated region that names them, and each
    generated view that does (the next views refresh rewrites both);
    {file: the ids of what goes, as written} for every record of his that
    names any of it, anywhere; and {file: each picture in his writing that is
    a photo of a record that goes, named by its file}."""
    links, list_edits, generated, views, naming, pictures = [], [], [], [], {}, {}
    pages = {rec['path'] for rec in (*arch.people.values(), *arch.events.values())}

    def target(raw: str) -> str | None:
        # Only a link or an id by itself: `title: Edwin Pryor` is his words,
        # and a link in a sentence is read with the text below.
        ref = strip_link_wrapper(raw) if _only_a_reference(raw) else ''
        if is_valid_id(ref):
            rid = arch.canon(normalize_id(ref))
        elif ref and '[[' in raw:
            rid = arch.person(raw) or resolve_ref(ref, arch.ref_map)
        else:
            return None
        return rid if rid in targets else None
    unreadable = []
    for path in arch.prose_files:
        if path in moving:
            continue
        text = arch.text(path)
        if text is None:
            unreadable.append(path)
            continue
        rel = _rel(path, arch.root)
        written = {rid for rid in extract_bare_ids(text) if arch.canon(rid) in targets}
        if is_generated_text(text, after_frontmatter=True):
            if written:
                views.append(rel)
            continue
        if written:
            naming[rel] = written
        placed = {ref for ref in _PICTURE_RE.findall(text) if photos.meant(ref)}
        if placed:
            pictures[rel] = placed
        lines = text.split('\n')
        span = frontmatter_fence_span(lines)
        start = span[1] + 1 if span else 0
        handled: set[int] = set()
        if span and rel.startswith(('notes/', 'places/')):
            # An entry of a list comes off, in a field of his own too (one a
            # line, or `related: [a, b]`); a field's one value becomes words.
            def is_one_link(i: int) -> bool:
                top = _TOP_KEY_RE.match(_bare(lines[i]))
                return bool(top and _ONE_LINK_RE.match(top.group(2).strip()))
            items = [(i, k, v, 'value' if k not in _LIST_FIELDS and is_one_link(i) else 'entry')
                     for i, k, v in _frontmatter_items(lines)]
            items += [(i, k, v, 'value') for i, k, v in _frontmatter_scalars(lines)
                      if k not in _LIST_FIELDS]
            for i, key, item, kind in sorted(items):
                if key in ('id', 'aliases'):
                    continue
                rid = target(item)
                if rid:
                    handled.add(i)
                    list_edits.append({'path': rel, 'line': i + 1, 'field': key, 'id': rid,
                                       'kind': kind})
        # A header line written as prose (an event's or a note's `summary:`,
        # a `title:`) can link to someone going, the same as the body can.
        # A value folded onto the lines under its key (`summary: >-`) is read
        # with them. A record's and an event's own lists are planned with it.
        header = []
        skip = {'id', 'aliases', *_HEADER_SCALARS, *_RECORD_FIELDS}
        if rel.startswith(('sources/', 'events/')):
            skip |= _LIST_FIELDS
        for i, key, _v in (_frontmatter_scalars(lines) if span else ()):
            if key in skip or i in handled:
                continue
            header.append(i)
            j = i + 1
            while j < span[1] and lines[j][:1] in (' ', '\t') and lines[j].strip():
                header.append(j)
                j += 1
        block = _find_claims_block(lines)
        in_region = generated_region_line_mask(lines)
        numbered = path in pages or rel.startswith(('places/', f'{NARRATIVES_REL}/'))
        for i in header + list(range(start, len(lines))):
            line = lines[i]
            if block and block[0] <= i <= block[1]:
                continue
            refs = _REFS_LINE_RE.match(line)
            if refs:
                for rid in dict.fromkeys(arch.canon(r) for r in
                                         extract_bare_ids(refs.group(1))):
                    if rid in targets:
                        list_edits.append({'path': rel, 'line': i + 1, 'field': 'refs',
                                           'id': rid, 'kind': 'entry'})
                continue
            if not any(tid in targets for tid, _display, _span in arch.line_links(line)):
                continue
            if in_region[i]:
                generated.append(rel)
                continue
            first, last = _paragraph(lines, i, start)
            words = '\n'.join(map(_bare, lines[first:last + 1]))
            for e in _link_edits(arch, words, numbered, targets)[1]:
                at, stood = e.pop('at'), e.pop('from')
                if first + words.count('\n', 0, stood) == i:
                    links.append({'path': rel, 'line': i + 1, 'at': at - words.rfind('\n', 0, at) - 1,
                                  **e, **({} if e['kind'] == 'name' else _sentence_left(
                                      arch, words, at, targets, numbered, first < start))})
    if unreadable:
        raise _unreadable_files_refusal(unreadable, arch.root)
    links.sort(key=lambda link: (link['path'], link['line']))
    list_edits.sort(key=lambda e: (e['path'], e['line']))
    return links, list_edits, generated, views, naming, pictures


def _answered_questions(arch: _Archive, rels: set[str], targets: set[str]) -> list[dict]:
    """The questions marked answered whose answer may go: the `status:` line
    links a record or a claim that goes, or links none and the question names
    one. Whether the answer still stands is his to say (SPEC §17b), so they
    are named and never reopened."""
    def records(text: str) -> set[str]:
        named = {arch.canon(rid) for rid in extract_bare_ids(text)}
        return {rid for rid in named | {hit[0] for hit in arch.line_links(text)}
                if id_type_of(rid) in ('S', 'C')}
    return [{'path': rel, 'question': heading} for rel in sorted(rels)
            for heading, q in parse_question_blocks(arch.text(arch.root / rel) or '').items()
            if question_state(q['status']) == 'answered'
            and targets & (records(q['status']) or records(re.split(r'\n#{1,2}\s', q['block'])[0]))]


def _plan_files(arch: _Archive, going_sources: list[str],
                folder: str) -> tuple[list, list, list]:
    """Each documents-root file of a source going and its new place; each one
    a record that stays also lists, which stays put so that record keeps
    it; and the photos (and any other file) left where they are. A file that
    two of the sources list is there once."""
    going = set(going_sources)
    used: dict[str, list[str]] = collections.defaultdict(list)
    for sid in sorted(arch.sources):
        if sid not in going:
            for path in _source_files(arch, sid):
                used[path.casefold()].append(sid)
    documents, staying, photos = [], [], []
    done: set[str] = set()
    for sid in going_sources:
        for path in _source_files(arch, sid):
            if path.casefold() in done:
                continue
            done.add(path.casefold())
            head, _sep, rest = path.partition('/')
            if not (head == 'documents' and rest):
                photos.append({'source': sid, 'path': path})
            elif path.casefold() in used:
                staying.append({'source': sid, 'path': path,
                                'used_by': list(dict.fromkeys(used[path.casefold()]))})
            else:
                documents.append({'source': sid, 'from': path,
                                  'to': f'documents/{DOCUMENTS_SET_ASIDE_DIR}/{folder}/{rest}'})
    return documents, staying, photos


# ── What the pages lose when a record goes alone (--alone) ───────────────────

# A person is born, dies and is buried once, and marries one person once in
# most lives, so two records of one of these are about the same event. Any
# other fact (a home, a trade) can be true many times over.
_HAPPENS_ONCE = frozenset({'birth', 'baptism', 'death', 'burial', 'marriage', 'divorce'})

# Where he lived: the fact is the place and the time, not the words.
_LIVED_THERE = frozenset({'residence', 'census'})

# The ties that run one way, each with the row the index keeps for the same
# tie from its other end. Of any other tie both people have the same row.
_ONE_WAY_TIES = {'parent': 'child', 'employee': 'employer', 'enslaved-by': 'enslaver'}

# The words that say a parent is not one by birth.
_NOT_BY_BIRTH_RE = re.compile(r'(step)(?:son|daughter|child|children|father|mother|parent)?s?'
                              r'|(adopt)\w*|(foster)')

# Ways a date is written that say no more than having none.
_NO_DATE = frozenset({'', '..', '../..', '[..]'})


def _in_batches(conn, sql: str, ids) -> list:
    """The rows of `sql`, whose `{}` stands for a list of ids, asked 500 ids
    at a time (SQLite limits how many one question may hold)."""
    ids, rows = sorted(ids), []
    for at in range(0, len(ids), 500):
        part = ids[at:at + 500]
        rows += conn.execute(sql.format(','.join('?' * len(part))), part).fetchall()
    return rows


def _word_set(text) -> set[str]:
    """The words and numbers of a text, for comparing: accents and case
    folded, "12th" read as 12, a single letter (an initial) left out."""
    words = re.findall(r'\w+', fold_accents(str(text or '')).casefold())
    words = [re.sub(r'^(\d+)(?:st|nd|rd|th)$', r'\1', w) for w in words]
    return {str(int(w)) if w.isdecimal() else w for w in words if len(w) > 1 or w.isdecimal()}


def _records_naming(conn, people) -> list:
    """(`person_id`, `source_id`) of each record that names one of them, in
    its `people:` or in a claim."""
    return _in_batches(
        conn, 'SELECT person_id, source_id FROM source_people WHERE person_id IN ({})', people
    ) + _in_batches(conn, 'SELECT p.person_id, c.source_id FROM claim_persons p JOIN claims c '
                          'ON c.id = p.claim_id WHERE p.person_id IN ({})', people)


def _kept_private(conn, root: Path) -> set[str]:
    """The records and claims that give the shared site nothing, no fact and
    no tie (SPEC §21): those marked private, and a record that names someone
    who asked to be left out."""
    marked = export_privacy(conn, root)
    return marked.restricted_claims | marked.restricted_sources | {
        r[0] for r in conn.execute(f'SELECT s.id FROM sources s WHERE NOT {public_source_sql()}')} | {
        r['source_id'] for r in _records_naming(conn, marked.restricted_persons)}


def _facts_from(arch: _Archive, conn, rows, private: set[str]) -> list[dict]:
    """Claims from the index as the plan compares and prints them:

      people    everyone the claim names, and what each is called there or
                on their record (`names`)
      subjects  the people it is a fact about (`_lib.claim_subjects`; everyone
                it names when its roles say of nobody that it is theirs)
      couple    the two a marriage or divorce is between, else None
      shown     its place in words, as his page and `fha compare` give it
      value     its sentence, with each link in it as words
      words     what that sentence says beyond its date, its place and the
                word for its kind (`_lib.record_says_more`'s lists)
      private   whether it or its record is private (`_kept_private`)"""
    claims = list({r['id']: dict(r) for r in rows}.values())
    people = collections.defaultdict(list)
    for r in _in_batches(conn, 'SELECT claim_id, person_id, role FROM claim_persons '
                               'WHERE claim_id IN ({}) ORDER BY claim_id, position',
                         [c['id'] for c in claims]):
        people[r['claim_id']].append((r['person_id'], r['role']))
    names = collections.defaultdict(set)
    for r in _in_batches(conn, 'SELECT id AS pid, name FROM persons WHERE id IN ({})',
                         {p for pairs in people.values() for p, _r in pairs}) + _in_batches(
            conn, 'SELECT person_id AS pid, variant AS name FROM person_variants '
                  'WHERE person_id IN ({})', {p for pairs in people.values() for p, _r in pairs}):
        names[r['pid']] |= _word_set(r['name'])
    places = {r['id']: (r['name'] or '', r['hierarchy'] or '') for r in _in_batches(
        conn, 'SELECT id, name, hierarchy FROM places WHERE id IN ({})',
        {c['place_id'] for c in claims if c['place_id']})}
    for c in claims:
        pairs = claim_role_pairs(people[c['id']])
        c['private'] = c['id'] in private or c['source_id'] in private
        c['people'] = {p: names[p] for p, _r in pairs}
        c['subjects'] = claim_subjects(c['type'], pairs) or list(c['people'])
        c['couple'] = (frozenset(spouse_parties(pairs))
                       if c['type'] in ('marriage', 'divorce') else None)
        place = places.get(c['place_id'] or '', ('', ''))
        c['shown'] = claim_place_shown(c['place_text'], *place)
        for tid, display, (a, b) in reversed(arch.line_links(c['value'] or '')):
            c['value'] = c['value'][:a] + arch.plain(tid, display, c['value'][a:b]) + c['value'][b:]
        c['words'] = _word_set(c['value'])
        if c['type'] != 'name':
            c['words'] -= (SAID_ANYWAY_WORDS | set(CLAIM_KIND_WORDS.get(c['type'], ()))
                           | _word_set(str(c['date_edtf'] or '').replace('-', ' '))
                           | _word_set(' '.join((c['shown'], *place))))
    return claims


def _gives_date(mine: dict, other: dict) -> bool:
    """Does `other` give the date in `mine` as exactly? "About 1849" does not
    give "1849", nor "1849" the day; the day gives the year it is in. Years
    a home or a trade went on count only when they are the same years."""
    a, b = (str(c['date_edtf'] or '').strip() for c in (mine, other))
    if a in _NO_DATE or a == b:
        return True
    if set(re.findall('[~?%]', b)) - set(re.findall('[~?%]', a)):
        return False        # the other record is less sure of it
    if mine['type'] not in _HAPPENS_ONCE and ('/' in a or '..' in a):
        return False
    (first, last), (lo, hi) = (edtf_bounds_or_blank(re.sub('[~?%]', '', d)) for d in (a, b))
    return (claim_has_dates(first, last) and claim_has_dates(lo, hi)
            and first <= lo and hi <= last)


def _gives_place(places: PlaceReader, mine: dict, other: dict) -> bool:
    """Does `other` put it in the same place as `mine`, or in one inside it?
    An address written beside a registered town ("214 North 5th Street,
    Fairview") is part of the place: his page shows those words."""
    def gives(a: dict, b: dict) -> bool:
        return places.compare(a, b) == PLACES_AGREE and not places.says_less(a, b)
    if not gives(other, mine):
        return False
    if not (mine['place_id'] and mine['place_text']):
        return True
    words = dict(mine, place_id=None)
    return (gives({'place_id': mine['place_id'], 'place_text': None}, words)
            or gives(dict(other, place_id=None), words))


def _own_words(claim: dict, pid: str | None) -> set[str]:
    """What a claim's sentence says beyond its date and place, less the names
    in it that are compared as people: everyone's on a birth, a wedding or a
    tie (`pid` None), and only his own on any other fact ("worked for Calvin
    Hartley" is not "worked for Thomas Hartley")."""
    if claim['type'] == 'name':
        return claim['words']       # there the name is the fact
    names = claim['people'].values() if pid is None else [claim['people'].get(pid, set())]
    return claim['words'].difference(*names)


def _left_out(places: PlaceReader, pid: str | None, mine: dict, other: dict) -> list[str]:
    """What another accepted claim does not give of the fact in `mine`, about
    `pid`: 'date', 'place', 'words' or 'people', or 'private' when only
    `mine` is on the shared site. Nothing when it gives at least the same,
    so his page can lose `mine` and say no less.

    When it is not certain it counts as left out, so a fact is never called
    safe on a guess: he sees both and judges."""
    tie = mine['type'] == 'relationship'
    out = [] if _gives_date(mine, other) else ['date']
    if not _gives_place(places, mine, other):
        out.append('place')
    own, theirs = (_own_words(c, None if tie or mine['type'] in _HAPPENS_ONCE else pid)
                   for c in (mine, other))
    if own and own != theirs:
        out.append('words')
    if set(mine['people']) != set(other['people']) if tie else mine['couple'] != other['couple']:
        out.append('people')
    if tie and _tie_nature(mine) != _tie_nature(other):
        out.append('nature')
    if other['private'] and not mine['private']:
        out.append('private')
    return out


def _worth_showing(conn, places: PlaceReader, mine: dict, other: dict, left_out: list[str]) -> bool:
    """Is a claim that does not give the fact in `mine` near enough to it to
    show beside it: another record of the same event, a home or trade that
    may be the same one, or the same one at another time?"""
    if mine['type'] in _HAPPENS_ONCE:
        a, b = mine['couple'] or (), other['couple'] or ()
        return set(a) <= set(b) or set(b) <= set(a)
    if mine['type'] == 'relationship':
        return 'people' not in left_out
    if not (claim_dates_rule_out(mine['date_min'], mine['date_max'],
                                 other['date_min'], other['date_max'])
            or claim_places_rule_out(conn, mine, other, places)):
        return True
    if mine['type'] in _LIVED_THERE:
        return bool(mine['shown'] and other['shown']) and places.compare(mine, other) == PLACES_AGREE
    return 'words' not in left_out


def _apart(mine: dict, other: dict) -> tuple:
    """How far another record is from `mine`, to put the nearest first: in
    years, an undated one last."""
    if not all(claim_has_dates(c['date_min'], c['date_max']) for c in (mine, other)):
        return (1, 0)
    return (0, sum(abs(int(mine[end][:4]) - int(other[end][:4])) for end in ('date_min', 'date_max')))


def _tie_nature(claim: dict) -> str:
    """What kind of tie a claim makes: '' for a parent by birth or a tie with
    nothing more said, else the word ('step', 'adoptive'), from its
    `subtype:` or, where he wrote none, from its own words ("Edwin's
    stepson"; a Foster in the family is a name)."""
    word = relationship_nature_word(claim['subtype']) if claim['type'] == 'relationship' else ''
    if word:
        return '' if word == 'biological' else word
    for said in sorted(_word_set(claim['value']).difference(*claim['people'].values())):
        if hit := _NOT_BY_BIRTH_RE.fullmatch(said):
            return {'adopt': 'adoptive'}.get(hit[hit.lastindex], hit[hit.lastindex])
    return ''


def _tie_left_out(places: PlaceReader, rel: str, mine: dict, other: dict) -> list[str]:
    """What another claim that makes the same tie does not give of `mine`:
    'nature' (a stepfather is no father by birth), 'private' (`_left_out`),
    and for a tie recorded as one, its 'date', 'place' and 'words'. The date
    and place of a wedding or a birth are facts of their own, listed with
    the facts, and a census that names a man's daughter dates the census,
    not the tie. A wife named in 1900 is given by a wedding in 1891."""
    natures = [_tie_nature(c) for c in (mine, other)]
    out = ['nature'] if rel == 'parent' and natures[0] != natures[1] else []
    if other['private'] and not mine['private']:
        out.append('private')
    if mine['type'] != 'relationship':
        return out
    left_out = _left_out(places, None, mine, other)
    if rel == 'parent' and not natures[0]:
        left_out = [w for w in left_out if w == 'words']
    elif rel == 'spouse' and claim_has_dates(mine['date_min'], mine['date_max']) \
            and claim_has_dates(other['date_min'], other['date_max']) \
            and other['date_max'] <= mine['date_min']:
        left_out = [w for w in left_out if w != 'date']
    return out + [w for w in left_out if w in ('date', 'place', 'words')]


def _record_says(claim: dict) -> dict:
    """One claim beside a fact, as `--json` and the printed plan give it."""
    return {'source': claim['source_id'], 'claim': claim['id'], 'date': claim['date_edtf'] or '',
            'place': claim['shown'], 'value': claim['value']}


def _set_beside(mine: dict, others: list[tuple[dict, list[str]]]) -> dict:
    """{'same': the records that give what `mine` gives, 'near': those that
    do not, each with what it leaves out}, the nearest first."""
    others = sorted(others, key=lambda o: (_apart(mine, o[0]), len(o[1]), o[0]['source_id'], o[0]['id']))
    out: dict[str, list] = {'same': [], 'near': []}
    for c, left_out in others:
        said = _record_says(c)
        if left_out:
            said['leaves_out'] = left_out
            if 'nature' in left_out:
                said['nature'] = _tie_nature(c)
        out['near' if left_out else 'same'].append(said)
    return out


def _what_leaves_pages(arch: _Archive, conn, sources: list[str]) -> dict:
    """What the pages lose when these records go and everyone they name
    stays, read from the index (up to date, or the run was refused):

      people_staying  everyone the records name, a merged record as the
                      person it counts for
      only_here       those of them no other record names
      facts           each fact an accepted claim gives, once for each person
                      it is about, with what the other records say of it:
                      `same` for those that give at least as much, `near`
                      for those that say less or something else
                      (`_left_out`), the nearest first
      ties            each tie a claim gives the family tree, the same way
      key_facts       each birth, death and so on whose Key facts line will
                      then give less, before and after
      not_accepted    {status: how many} for the claims no page shows yet"""
    gone = set(sources)
    staying = list(dict.fromkeys(arch.survivor(p) for sid in sources
                                 for p in arch.source_people(sid)))
    elsewhere = {r['person_id'] for r in _records_naming(conn, staying) if r['source_id'] not in gone}
    rows = _in_batches(conn, 'SELECT * FROM claims WHERE source_id IN ({}) '
                             'ORDER BY source_id, date_min, id', sources)
    private = _kept_private(conn, arch.root)
    mine = _facts_from(arch, conn, [r for r in rows if r['status'] == 'accepted'], private)
    places = PlaceReader(conn)
    ties = _ties_leaving(arch, conn, places, mine, private)

    # Every other record of the same kind of fact about the same people. A
    # relationship that made a tie is listed with the ties.
    in_tree = {cid for t in ties for cid in t['claims']}
    facts_going = [c for c in mine if c['type'] != 'relationship' or c['id'] not in in_tree]
    others = collections.defaultdict(list)
    for c in _facts_from(arch, conn, [r for r in _in_batches(
            conn, "SELECT c.* FROM claims c JOIN claim_persons p ON p.claim_id = c.id "
                  "WHERE c.status = 'accepted' AND p.person_id IN ({})",
            {p for c in facts_going for p in c['subjects']}) if r['source_id'] not in gone], private):
        for pid in c['subjects']:
            others[pid, c['type'], c['negated']].append(c)

    facts = []
    for c in facts_going:
        for pid in c['subjects']:
            # The shared site has no page of a living person's to lose it from.
            his = dict(c, private=c['private'] or person_is_living(conn, pid))
            beside = [(o, _left_out(places, pid, his, o)) for o in others[pid, c['type'], c['negated']]]
            facts.append({'person': pid, 'type': c['type'], 'date': c['date_edtf'] or '',
                          'place': c['shown'], 'value': c['value'], 'claim': c['id'],
                          'source': c['source_id'],
                          **_set_beside(c, [(o, left_out) for o, left_out in beside if not left_out
                                            or _worth_showing(conn, places, c, o, left_out)])})
    order = {pid: n for n, pid in enumerate(staying)}
    facts.sort(key=lambda f: order.get(f['person'], len(order)))
    return {'people_staying': staying, 'only_here': [p for p in staying if p not in elsewhere],
            'facts': facts, 'ties': ties,
            'key_facts': _key_facts_changing(conn, places, facts_going, others),
            'not_accepted': dict(collections.Counter(
                r['status'] for r in rows if r['status'] != 'accepted'))}


def _ties_leaving(arch: _Archive, conn, places: PlaceReader, mine: list[dict],
                  private: set[str]) -> list[dict]:
    """Each tie the claims that go give the family tree, once, though the
    index holds it from both ends (a parent's `child` row beside the child's
    `parent` row, a spouse's row each), with the other records that make it.
    What the claim itself says is kept when it says more than the tie."""
    by_id = {c['id']: c for c in mine}
    sql = 'SELECT person_id, rel, other_id, claim_id FROM relationships WHERE '
    rows = _in_batches(conn, sql + 'claim_id IN ({})', by_id)
    backed = collections.defaultdict(list)
    for r in _in_batches(conn, sql + 'person_id IN ({})', {r['person_id'] for r in rows}):
        if r['claim_id'] not in by_id:
            backed[r['person_id'], r['rel'], r['other_id']].append(r['claim_id'])
    made: dict[tuple, list[str]] = {}
    for r in rows:
        a, rel, b = r['person_id'], r['rel'], r['other_id']
        if rel in _ONE_WAY_TIES or (rel not in _ONE_WAY_TIES.values() and (b, rel, a) not in made):
            made.setdefault((a, rel, b), []).append(r['claim_id'])
    others = {c['id']: c for c in _facts_from(arch, conn, _in_batches(
        conn, 'SELECT * FROM claims WHERE id IN ({})', {cid for tie in made for cid in backed[tie]}),
        private)}
    ties = []
    for (a, rel, b), cids in made.items():
        beside = {cid: [(others[o], _tie_left_out(places, rel, by_id[cid], others[o]))
                        for o in backed[a, rel, b]] for cid in cids}
        # Two records going may both make it: shown is one no other gives in full.
        c = by_id[next((cid for cid in cids if all(left_out for _o, left_out in beside[cid])), cids[0])]
        nature = _tie_nature(c)
        own = c['type'] == 'relationship'
        dated = own and not (rel == 'parent' and not nature)
        says_more = own and bool(c['words'] - set().union(*c['people'].values()))
        ties.append({'person': a, 'rel': rel, 'other': b, 'nature': nature if rel == 'parent' else '',
                     'date': (c['date_edtf'] or '') if dated else '', 'place': c['shown'] if dated else '',
                     'value': c['value'] if says_more else '', 'claims': cids,
                     **_set_beside(c, beside[c['id']])})
    return ties


def _key_facts_changing(conn, places: PlaceReader, going: list[dict], others: dict) -> list[dict]:
    """Each birth, death, marriage and so on whose line in Key facts will
    give less once these claims are gone, before and after, by the rule the
    page picks its record with (`_lib.vital_pick_order`). It can change even
    when another record gives the same: two that say 1851 then outvote the
    one left that says 12 March 1849."""
    def leads(claims: list[dict]) -> dict | None:
        return min(claims, key=vital_pick_order(conn, claims, places=places)) if claims else None
    out, seen, subjects = [], set(), {}
    for c in going:
        for pid in c['subjects'] if c['type'] in _HAPPENS_ONCE and not c['negated'] else ():
            key = (pid, c['type'], c['couple'])
            if key in seen:
                continue
            seen.add(key)

            def his(claims, key=key) -> list[dict]:
                return [x for x in claims if (x['type'], x['couple']) == key[1:]
                        and claim_is_own_vital(conn, key[0], x['id'], x['type'], subjects)]
            left = his(others[pid, c['type'], c['negated']])
            before, after = leads(his(going) + left), leads(left)
            if before and after and (not _gives_date(before, after)
                                     or not _gives_place(places, before, after)):
                out.append({'person': pid, 'type': c['type'], 'before': _record_says(before),
                            'after': _record_says(after)})
    return out


def run_set_aside(archive_root: Path, fha_config: dict, ids: list[str], *,
                  group_of: str | None = None, from_file: str | None = None,
                  reason: str | None = None, despite_tie: bool = False, alone: bool = False,
                  apply: bool = False, command: str | None = None) -> Result:
    """Work out what setting these people and records aside would do, and
    return it as a Result. `alone` takes the records named out by
    themselves and leaves everyone they name. Without `apply` it reads only;
    nothing is written. With `apply` the plan is made the same way, every
    refusal holds, and then it is carried out (`_apply`): `data['status']`
    is 'applied' and `data['manifest']` names the MANIFEST.md written.
    `command` is the command line kept in the manifest (made from the
    arguments when not given).

    A plan whose changes to the records that stay could not be made is
    refused with the plan still in `data` (`data['blocked']`), so he can see
    which line stops it."""
    result = Result(data={'status': 'plan'})
    state: dict = {}
    try:
        journals = _unfinished(Path(archive_root))
        if journals:
            raise _unfinished_refusal(Path(archive_root), journals)
        _run(archive_root, fha_config, ids, group_of, from_file, reason, despite_tie, alone,
             result, state)
        try:
            _ready_edits(Path(archive_root), fha_config, result.data, state)
        except _Refused:
            result.data['blocked'] = not apply
            raise
        if apply:
            _apply(Path(archive_root), fha_config, result, state,
                   command or _command_words(ids, group_of, from_file, reason, despite_tie, alone))
        return result
    except _Refused as e:
        return result_fail(result, e.status, e.message)


def _run(archive_root: Path, config: dict, ids, group_of, from_file, reason,
         despite_tie, alone, result: Result, state: dict) -> Result:
    archive_root = Path(archive_root)
    if alone and (group_of or despite_tie):
        flag = '--group-of' if group_of else '--despite-tie'
        raise _Refused(f'{flag} is for setting people aside, and --alone leaves every person '
                       'where they are: use one or the other. Nothing was written.', 'usage')
    if not (ids or group_of or from_file):
        raise _Refused('Say who to set aside: p- and s- ids, --group-of P-ID (everyone tied '
                       'to that person) or --from-file FILE (one id per line), with --reason. '
                       'For one record on its own, its s- id with --alone. Nothing was '
                       'written.', 'usage')
    if not (reason or '').strip():
        raise _Refused('Pass --reason "<why they do not belong>": it is kept with what is set '
                       'aside, so the decision is never lost. Nothing was written.', 'usage')
    if is_working_copy(archive_root):
        raise _Refused('This is a working copy (it holds no photos or documents), so the files '
                       'of a set-aside cannot move here. Run it in the full archive. Nothing '
                       'was written.', 'working-copy')
    unreadable: list[Path] = []
    arch = _Archive(archive_root, unreadable)
    if unreadable:
        shown = ', '.join(sorted(_rel(d, archive_root) for d in unreadable)[:5])
        raise _Refused(
            f'The plan was NOT made. {len(unreadable)} folder(s) could not be opened, so this '
            f'run cannot see the whole archive: {shown}. A set-aside changes every record '
            'that mentions the people it takes out, and a plan drawn from a partial picture '
            'would miss some of them. Usually a folder whose permissions changed, or a drive '
            'that is not connected: reconnect it, then run the same command again. Nothing '
            'was written.', 'unreadable-folders')
    if arch.unreadable_files:
        raise _unreadable_files_refusal(arch.unreadable_files, archive_root)

    # Strict: a tie accepted since the last `fha index` must not read as no
    # tie, or the plan would send it away with them.
    with contextlib.redirect_stderr(io.StringIO()):     # one refusal, ours
        conn = open_index_db(archive_root, _REQUIRED_TABLES, strict=True)
    if conn is None:
        raise _Refused('The plan needs an index that is up to date with your records: run '
                       '`fha index`, then the same command again. Nothing was written.',
                       'no-index')
    pages: dict = {}
    try:
        everyone = [normalize_id(r[0]) for r in conn.execute(
            "SELECT id FROM persons WHERE COALESCE(status, '') != 'merged'")]
        people, asked_sources = _selection(arch, conn, ids, group_of, from_file, everyone, alone)
        by_face_name = _people_by_face_name(conn)
        if alone:
            # Nobody goes, so nobody's tie to the family is in question.
            family = {'root': None, 'root_name': None, 'tied': [], 'shares': [], 'chain': None}
            pages = _what_leaves_pages(arch, conn, asked_sources)
        else:
            root_raw = config.get('root_person')
            root_pid = normalize_id(strip_link_wrapper(_as_ref(root_raw))) if root_raw else None
            if root_pid:
                root_pid = arch.canon(root_pid)
            if root_pid and root_pid not in arch.people:
                # A mistyped root must not read as no root: the direct line it
                # protects, and the family ties are measured from, would be lost.
                raise _Refused(f'root_person in fha.yaml is {root_raw!r}, which is no person '
                               'in this archive. Correct it in fha.yaml (`fha find` gives the '
                               'id), then run the same command again. Nothing was written.',
                               'bad-root')
            # A tie is the more useful answer when there is one (it says why a
            # whole group reaches the family), so it is checked first; the people
            # no override sets aside are refused whatever the ties.
            protected = _never_set_aside(arch, config, conn, people, root_pid)
            family = _family(arch, conn, everyone, people, root_pid, despite_tie, protected)
            if protected:
                raise _protected_refusal(protected)
            shared = _shared_site(arch, conn)
    finally:
        conn.close()

    # A record merged into someone going is the same person: it goes too.
    chosen = set(people)
    people += sorted((pid for pid in arch.people if pid not in chosen
                      and is_merged_meta(arch.people[pid]['meta'])
                      and arch.survivor(pid) in chosen),
                     key=lambda p: (arch.name(p).casefold(), p))
    going = set(people)

    guesses = _guesses_across(arch, going) if going else []
    if guesses and not despite_tie:
        # A guess written on both records is one tie, and one command takes it off both.
        ties = {frozenset((e['person'], e['to'])): e for e in guesses}.values()
        commands = _and([f"`{fha_launcher()} person relate {fmt_id_display(e['person'])} --remove "
                         f"{fmt_id_display(e['to'])}`" for e in ties])
        wrong, away = ('it is', 'it') if len(ties) == 1 else ('they are', 'them')
        raise _Refused(
            'Not set aside: a guess you entered says they are family.\n'
            + '\n'.join(f"  {arch.label(e['person'])} has a guessed tie (status: hypothesis) "
                        f"to {arch.label(e['to'])}, {e['path']} line {e['line']}"
                        for e in guesses)
            + f'\nIf {wrong} wrong, take {away} away first with {commands}, or run the same '
              'command with --despite-tie. Nothing was written.', 'guess')

    for sid in asked_sources if not alone else ():
        staying = [p for p in arch.source_people(sid) if p not in going]
        if staying:
            command = _command_words([fmt_id_display(sid)], None, None, reason, False, True,
                                     apply=False)
            raise _Refused(
                f'{arch.label(sid)} also names '
                + ', '.join(arch.label(p) for p in staying)
                + (', who stays' if len(staying) == 1 else ', who stay')
                + '. To take this record out by itself, with the claims in it, and leave '
                  f'everyone it names, run `{command}`: it shows what each of their pages '
                  'loses before anything moves. To keep the record and take some people off '
                  'it, name the people instead of the record. Nothing was written.',
                'source-names-others')

    going_sources, kept, leaving = _plan_sources(arch, going, asked_sources)
    relationship_edits = _plan_relationship_entries(arch, going, leaving, set(going_sources))
    claim_link_edits = _plan_claim_links(arch, set(going_sources), leaving)
    events_going, event_edits = _plan_events(arch, going, set(going_sources), leaving)
    folder = _folder_name(arch, people, going_sources)
    dest = f'{SET_ASIDE_DIR}/{folder}'

    def moved(path: Path) -> dict:
        rel = _rel(path, archive_root)
        return {'path': rel, 'to': f'{dest}/{rel}'}

    research, views = [], []
    for pid in people:
        for path in sorted(arch.companions.get(pid, ())):
            text = arch.text(path)
            if text is None:
                raise _unreadable_files_refusal([path], archive_root)
            generated = is_generated_text(text, after_frontmatter=True)
            (views if generated else research).append(_rel(path, archive_root))
    moving = {arch.people[p]['path'] for p in people}
    moving |= {path for p in people for path in arch.companions.get(p, ())}
    moving |= {arch.sources[s]['path'] for s in going_sources}
    moving |= {arch.events[e]['path'] for e in events_going}
    targets = going | set(going_sources) | set(events_going) | leaving
    with contextlib.closing(_Photos(arch, config, going_sources)) as files:
        field_edits = _plan_fields(arch, going, set(going_sources), files)
        links, list_edits, generated_in, generated_views, naming, pictures = _plan_links(
            arch, targets, moving, files)
        site = config.get('site') if isinstance(config.get('site'), dict) else {}
        hero = site['hero'].get('image') if isinstance(site.get('hero'), dict) else site.get('hero')
        if files.meant(hero):       # the picture at the top of the site
            pictures['fha.yaml'] = {hero.strip()}
        if alone:
            pages |= {'photos_shown': files.shown_as(by_face_name), 'photos_not_read': files.not_read(),
                      'listed_too': files.listed_too()}
        held = [] if alone else files.held_for(*shared, by_face_name, going)
        photos_read = None if alone or shared[0].isdisjoint(going) else files.last_read()
    documents, documents_staying, photos = _plan_files(arch, going_sources, folder)
    # A scan that moves away with its record has left the site with it.
    moved_off = {d['from'].casefold() for d in documents}
    held = [photo for photo in held if photo.casefold() not in moved_off]
    bare_events = _events_left_bare(arch, event_edits)

    result.data.update({
        'folder': dest,
        'reason': reason.strip(),
        'despite_tie': bool(despite_tie),
        'alone': bool(alone),
        **pages,
        'people': [dict(moved(arch.people[p]['path']), id=p, name=arch.name(p),
                        merged_into=(arch.survivor(p) if is_merged_meta(arch.people[p]['meta'])
                                     else None))
                   for p in people],
        'research_files': research,
        'deleted_views': views,
        'sources_going': [dict(moved(arch.sources[s]['path']), id=s, title=arch.name(s),
                               claims=len(arch.sources[s]['claims']))
                          for s in going_sources],
        'events_going': [dict(moved(arch.events[e]['path']), id=e, title=arch.name(e))
                         for e in events_going],
        'kept_sources': kept,
        'event_edits': event_edits,
        'events_left_bare': bare_events,
        'relationship_edits': relationship_edits,
        'field_edits': field_edits,
        'claim_link_edits': claim_link_edits,
        'list_edits': list_edits,
        'links': links,
        'questions_answered': _answered_questions(
            arch, {*naming, *(e['path'] for e in links + list_edits)}, targets),
        'generated_lines': len(generated_in),
        'generated_in': sorted(set(generated_in)),
        'generated_views': generated_views,
        'documents': documents,
        'documents_staying': documents_staying,
        'photos': photos,
        'photos_held': held,
        'photos_read': photos_read,
        'family': family,
        'names': {rid: arch.name(rid) for rid in (
            going | set(going_sources) | set(events_going) | {s['id'] for s in kept}
            | {e['id'] for e in event_edits if id_type_of(e['id']) != 'C'}
            | {p for s in kept for p in s['stays']}
            | {e[k] for e in relationship_edits for k in ('person', 'to', 'source') if e[k]}
            | {e['id'] for e in list_edits + field_edits}
            | {e['kept_by'] for e in field_edits if e['kept_by']}
            | {both['source'] for both in pages.get('listed_too', ())}
            | set(bare_events) | set(pages.get('people_staying', ()))
            | {f['person'] for part in ('facts', 'photos_shown') for f in pages.get(part, ())}
            | {t[k] for t in pages.get('ties', ()) for k in ('person', 'other')}
            | {o['source'] for f in pages.get('facts', ()) + pages.get('ties', ())
               for o in f['same'] + f['near']}
            | {k[at]['source'] for k in pages.get('key_facts', ()) for at in ('before', 'after')}
            | {e['source'] for e in claim_link_edits}
            | {s for d in documents_staying for s in d['used_by']}
            | {p for s in kept for c in s['claims_losing'] for p in c['keeps_tie']}
            | {p for s in family['shares'] for p in s['theirs'] + s['family']}
            | {h[k] for h in family.get('chain') or () for k in ('from', 'to')}
            | ({family['root']} if family['root'] else set()))},
    })
    # What `--apply` carries out, read in this same run.
    state.update(arch=arch, going=going, going_sources=list(going_sources),
                 events_going=list(events_going), leaving=leaving, folder=folder,
                 targets=targets, naming=naming, pictures=pictures)
    return result


# ── Carrying the plan out (--apply) ──────────────────────────────────────────
#
# The plan is made again, in the same run, and every refusal holds. Then:
#   1. every record that stays is edited in memory, as the plan lists it, and
#      each edit is read back (its header fields and claims compared with what
#      the plan meant) before anything is written; one that does not read back
#      refuses the whole run, naming the file (`_ready_edits`, which the plan
#      runs too, so he hears of it before he runs --apply);
#   2. MANIFEST.md is written out in memory: plain words, then the YAML block
#      (`_lib.set_aside_manifest_block`) with every move, every edit (file,
#      line, the lines before and after) and the claims that left, verbatim,
#      which is what `--undo` reads;
#   3. before anything changes, a journal (UNFINISHED.json in the dated
#      folder, flushed to disk) holds every staying record's text before and
#      after, every move and the claims that leave, word for word; then the
#      writes run, MANIFEST.md last, and the journal is removed. Any failure,
#      or Ctrl+C, puts everything back from the journal (`_restore`); a run
#      cut off harder (a power cut) leaves the journal, and the next
#      `fha set-aside` refuses until `--resume-undo` puts it back;
#   4. each site folder built before notes the ids in its pending-rebuild log,
#      and the index catches up (`_lib.index_after_write`, in the CLI layer).

class _EditProblem(Exception):
    """A record that stays cannot be edited as the plan says."""


# The seams the rollback tests break: every write and every move goes
# through one of these two.
def _write(path: Path, text: str) -> None:
    write_text_exact_atomic(path, text)


def _rename(src: Path, dest: Path) -> None:
    src.rename(dest)


def _bare(line: str) -> str:
    return line[:-1] if line.endswith('\r') else line


def _same_end(old: str, new: str) -> str:
    """`new` with `old`'s carriage return, so a CRLF record stays CRLF."""
    return new + '\r' if old.endswith('\r') and not new.endswith('\r') else new


def _scan_flow(line: str, open_at: int) -> tuple[int, list[str]] | None:
    """(index of the closing `]`, the items as written) for the YAML flow
    list opening at `open_at`; None when it does not close on this line. A
    comma inside a link, a quoted name or a nested list is not a separator."""
    depth, quote, start, items = 0, '', open_at + 1, []
    j = open_at
    while j < len(line):
        ch = line[j]
        if quote:
            if ch == '\\' and quote == '"':
                j += 2
                continue
            if ch == quote:
                if quote == "'" and line[j + 1:j + 2] == "'":
                    j += 2
                    continue
                quote = ''
        elif ch in '"\'' and depth == 1 and not line[start:j].strip():
            quote = ch
        elif ch in '[{':
            depth += 1
        elif ch in ']}':
            depth -= 1
            if depth == 0:
                if line[start:j].strip():
                    items.append(line[start:j].strip())
                return j, items
        elif ch == ',' and depth == 1:
            items.append(line[start:j].strip())
            start = j + 1
        j += 1
    return None


def _item_targets(arch: _Archive, value) -> set[str]:
    """Every record one list entry names: its id (an old aliased id read as
    its record), the ids in its link (a file-name link, a claim link), or the
    person a `[[Name]]` link names. `value` is the entry as written (text) or
    as YAML read it."""
    ref = _yaml_item(value) if isinstance(value, str) else _as_ref(value)
    out: set[str] = set()
    bare = normalize_id(strip_link_wrapper(ref).strip())
    if is_valid_id(bare):
        out.add(arch.canon(bare))
    out.update(rid for rid, _display, _span in arch.line_links(ref))
    if not out:
        pid = arch.person(ref)
        if pid:
            out.add(pid)
    return out


def _flow_without(line: str, open_at: int, drop) -> tuple[str, int, int]:
    """`line` with the flow list at `open_at` less the items `drop(item)`
    says go: (new line, items before, items after)."""
    scanned = _scan_flow(line, open_at)
    if scanned is None:
        raise _EditProblem('a list there runs over more than one line')
    close, items = scanned
    kept = [item for item in items if not drop(item)]
    return line[:open_at + 1] + ', '.join(kept) + line[close:], len(items), len(kept)


def _flow_without_entry(arch: _Archive, line: str, open_at: int, rid: str) -> str | None:
    """`line` with one entry naming `rid` out of the one-line list at
    `open_at`: one that is only the link or the id, before one with words of
    his beside it. None when no entry names it."""
    scanned = _scan_flow(line, open_at)
    if scanned is None:
        raise _EditProblem('a list there runs over more than one line')
    close, items = scanned
    named = [n for n, item in enumerate(items) if rid in _item_targets(arch, item)]
    if not named:
        return None
    out = next((n for n in named if _only_a_reference(_yaml_item(items[n]))), named[0])
    return line[:open_at + 1] + ', '.join(items[:out] + items[out + 1:]) + line[close:]


def _key_of_line(lines: list[str], span, i: int) -> str | None:
    """The top-level header key line `i` belongs to, or None outside the
    header."""
    if span is None or not span[0] < i < span[1]:
        return None
    for j in range(i, span[0], -1):
        top = _TOP_KEY_RE.match(_bare(lines[j]))
        if top:
            return top.group(1)
    return None


def _block_end(lines: list[str], i: int, limit: int) -> int:
    """The index after line `i` and the lines indented deeper under it; for
    a key, also a list written flush with it (`people:` then `- [[p-…]]`
    at the same column, which YAML reads as the key's list)."""
    indent = len(lines[i]) - len(lines[i].lstrip())
    is_key = not re.match(r'-(\s|$)', _bare(lines[i]).lstrip())
    j = i + 1
    while j < limit:
        text = _bare(lines[j])
        at = len(text) - len(text.lstrip())
        if text.strip() and at <= indent and not (
                is_key and at == indent and re.match(r'-(\s|$)', text.lstrip())):
            break
        j += 1
    while j > i + 1 and not _bare(lines[j - 1]).strip():
        j -= 1
    return j


def _apply_line_ops(arch: _Archive, lines: list[str], ops: list[dict]) -> list[str]:
    """The record's lines with the plan's line edits made: list entries and
    header entries taken off, links taken out or made plain words. The line
    numbers are the plan's, read against these same lines."""
    lines = list(lines)
    span = frontmatter_fence_span(lines)
    limit = span[1] if span else len(lines)
    deleted: set[int] = set()
    emptied: set[int] = set()
    rel_items = None
    merged_heads: dict[int, tuple[str, int]] = {}
    # The links last and from the end up, as `_link_edits` made them: an edit
    # can take a line break with it.
    for op in sorted(ops, key=lambda o: (1, -o['line'], -o['at']) if o['kind'] == 'link'
                     else (0, o['line'], 0)):
        i = op['line'] - 1
        if not 0 <= i < len(lines) or i in deleted:
            raise _EditProblem(f'line {op["line"]} is not as the plan read it')
        line = _bare(lines[i])
        kind, rid = op['kind'], op.get('id')
        if kind == 'item':
            top = _TOP_KEY_RE.match(line)
            value = top.group(2).strip() if top else ''
            if value and (not value.startswith('[') or _ONE_LINK_RE.match(value)):
                # One value where the list would be: `people: "[[p-…]]"`.
                if rid not in _item_targets(arch, value):
                    raise _EditProblem(f'line {op["line"]} no longer names {rid}')
                lines[i] = _same_end(lines[i], f'{top.group(1)}: []')
                continue
            if value.startswith('['):
                new = _flow_without_entry(arch, line, line.index('[', top.start(2)), rid)
                if new is None:
                    raise _EditProblem(f'line {op["line"]} no longer names {rid}')
                lines[i] = _same_end(lines[i], new)
                continue
            item = _LIST_ITEM_RE.match(line)
            if top or not item or rid not in _item_targets(arch, item.group(1)):
                raise _EditProblem(f'line {op["line"]} is not the list entry the plan read')
            deleted.update(range(i, _block_end(lines, i, limit)))
            emptied.add(i)
        elif kind == 'entry':
            if not re.match(r'^\s*-\s', line):
                raise _EditProblem(f'the {op["field"]}: entries on line {op["line"]} are '
                                   'written on one line, which this edit does not change')
            deleted.update(range(i, _block_end(lines, i, limit)))
            emptied.add(i)
        elif kind == 'scalar':
            if not _TOP_KEY_RE.match(line):
                raise _EditProblem(f'line {op["line"]} is not the {op["field"]}: line')
            deleted.update(range(i, _block_end(lines, i, limit)))
        elif kind == 'nested':
            # One `name: value` under a header key: a tie's `source:`, the
            # `obtained:` of an `original:`.
            named = re.match(r'^\s+[\w-]+\s*:\s*(.*)$', line)
            if not named or rid not in _item_targets(arch, named.group(1)):
                raise _EditProblem(f'line {op["line"]} no longer names {rid}')
            deleted.update(range(i, _block_end(lines, i, limit)))
        elif kind == 'rel-entry':
            if rel_items is None:
                rel_items = _relationship_block_items(lines)
                if rel_items is None:
                    raise _EditProblem('its relationships: list is not written as a simple '
                                       'list')
            key, _block, items = rel_items
            hit = next(((s, e) for s, e in items if s <= i < e), None)
            if hit is None:
                raise _EditProblem(f'line {op["line"]} is not a relationships: entry')
            deleted.update(range(*hit))
            if all(n in deleted for s, e in items for n in range(s, e)):
                lines[key] = _same_end(lines[key], 'relationships: []')
        elif kind == 'refs':
            m = re.match(r'^\s*-\s*refs:\s*\[', line)
            if not m:
                raise _EditProblem(f'line {op["line"]} is not a refs: line')
            new, before, after = _flow_without(
                line, m.end() - 1,
                lambda item: arch.canon(normalize_id(
                    strip_link_wrapper(_yaml_item(item)).strip())) == rid)
            if after == before:
                raise _EditProblem(f'line {op["line"]} no longer names {rid}')
            lines[i] = _same_end(lines[i], new)
        elif kind == 'value':
            # `author: "[[p-…|Name]]"` or `source: s-…`: the plain name or
            # title in its place, or the photo for a portrait (`to`), in
            # whatever quotes YAML needs for it.
            top = _TOP_KEY_RE.match(line)
            if not top or rid not in _item_targets(arch, top.group(2)):
                raise _EditProblem(f'line {op["line"]} no longer names {rid}')
            value, comment = split_yaml_comment(top.group(2))
            ref = _yaml_item(value)
            plain = op.get('to') or next(
                (arch.plain(rid, display, ref[a:b])
                 for tid, display, (a, b) in arch.line_links(ref) if tid == rid), arch.name(rid))
            plain = yaml_inline('' if id_type_of(rid) == 'C' else plain)
            lines[i] = _same_end(lines[i], f'{top.group(1)}: {plain}'
                                 + (f'  {comment}' if comment else ''))
        elif kind == 'merged-claims':
            # A `merged_from:` entry's list of the claims a merge brought in.
            def is_gone(item, ids=op['ids']) -> bool:
                return bool(set(_claim_ids_in(_yaml_item(item))) & ids)
            flow = re.match(r'^(\s*)(?:-\s+)?claims:\s*\[', line)
            item = _LIST_ITEM_RE.match(line)
            if flow:
                new, before, after = _flow_without(line, flow.end() - 1, is_gone)
                if after == before:
                    raise _EditProblem(f'line {op["line"]} no longer names that claim')
                lines[i] = _same_end(lines[i], new)
            elif item and not item.group(1).rstrip().endswith(':') and is_gone(item.group(1)):
                deleted.add(i)
                indent = len(line) - len(line.lstrip())
                key = i - 1
                while key > 0 and (len(_bare(lines[key])) - len(_bare(lines[key]).lstrip())
                                   >= indent and _LIST_ITEM_RE.match(_bare(lines[key]))):
                    key -= 1
                head = re.match(r'^(\s*(?:-\s+)?claims):\s*$', _bare(lines[key]))
                if not head:
                    raise _EditProblem(f'line {op["line"]} is not in a merged_from: claims: list')
                merged_heads[key] = (head.group(1), indent)
            else:
                raise _EditProblem(f'line {op["line"]} is not in a merged_from: claims: list')
        elif kind == 'link':
            at, count = op['at'], op['link'].count('\n') + 1
            rows = [n for n in range(i, len(lines)) if n not in deleted][:count]
            text = '\n'.join(_bare(lines[n]) for n in rows)
            if not text.startswith(op['link'], at):
                raise _EditProblem(f'line {op["line"]} no longer reads as the plan read it')
            head, tail = text[:at], text[at + len(op['link']):]
            new = (head + op['plain'] + tail).split('\n')
            for n, left in zip(rows, new):
                lines[n] = _same_end(lines[n], left)
            deleted.update(rows[len(new):])     # joined to the line above
            if not op['plain'] and not tail.strip() and _ONLY_MARKS_RE.fullmatch(head):
                deleted.add(i)      # a picture's own line, or a list entry that held only it
        else:   # pragma: no cover - the ops are made by _file_ops
            raise _EditProblem(f'an unknown edit ({kind})')
    # A merged_from: claims: list that lost every entry reads `claims: []`.
    def indent_of(n: int) -> int:
        return len(_bare(lines[n])) - len(_bare(lines[n]).lstrip())
    for key, (head, indent) in merged_heads.items():
        n, kept = key + 1, False
        while n < limit and _LIST_ITEM_RE.match(_bare(lines[n])) and indent_of(n) >= indent:
            if n not in deleted:
                kept = True
                break
            n += 1
        if not kept:
            lines[key] = _same_end(lines[key], f'{head}: []')
    # A block list that lost every entry reads `key: []`, never empty.
    for i in sorted(emptied):
        key = i - 1
        while key > (span[0] if span else 0) and not _TOP_KEY_RE.match(_bare(lines[key])):
            key -= 1
        top = _TOP_KEY_RE.match(_bare(lines[key]))
        if not top or top.group(2).strip():
            continue
        end = _block_end(lines, key, limit)
        if all(n in deleted or not _bare(lines[n]).strip() for n in range(key + 1, end)):
            lines[key] = _same_end(lines[key], f'{top.group(1)}: []')
    return [ln for n, ln in enumerate(lines) if n not in deleted]


def _claim_item_spans(lines: list[str], block: tuple[int, int]) -> tuple[str, list]:
    """(the items' indent, [(start, end)] of each claim) in a fenced block."""
    base = None
    starts = []
    for i in range(block[0] + 1, block[1]):
        m = re.match(r'^(\s*)-(\s|$)', lines[i])
        if not m:
            continue
        if base is None:
            base = m.group(1)
        if m.group(1) == base:
            starts.append(i)
    spans = [(s, starts[n + 1] if n + 1 < len(starts) else block[1])
             for n, s in enumerate(starts)]
    return base or '', spans


def _drop_from_key(arch: _Archive, item: list[str], j: int, prefix_len: int,
                   drop: set[str], limit: int, gone=None) -> tuple[set[int], bool]:
    """One key of a claim (its line `j` in `item`, edited in place) with the
    people in `drop` taken off its value (or, given `gone`, each entry it
    says goes): a flow list, one id, or a block list under it. Returns (the
    lines to delete, whether it names nobody now)."""
    line = _bare(item[j])
    m = re.match(r'^(.{%d})([^:#\s][^:]*):[ \t]*(.*)$' % prefix_len, line)
    if not m:
        raise _EditProblem('a claim key is not where its claim puts its keys')
    body = m.group(3).split(' #', 1)[0].strip()

    if gone is None:
        def gone(text) -> bool:
            return arch.person(_yaml_item(text)) in drop
    if body.startswith('{'):
        raise _EditProblem('a claim writes its roles: on one line, which this edit does '
                           'not change')
    if body.startswith('['):
        new, before, after = _flow_without(line, line.index('[', m.start(3)), gone)
        if after < before:
            item[j] = _same_end(item[j], new)
        return set(), after == 0 and before > 0
    if body:
        return ({j}, True) if gone(body) else (set(), False)
    end = _block_end(item, j, limit)
    deleted: set[int] = set()
    kept = 0
    k = j + 1
    while k < end:
        sub = _LIST_ITEM_RE.match(_bare(item[k]))
        if not sub:
            k += 1
            continue
        stop = _block_end(item, k, end)
        if gone(sub.group(1)):
            deleted.update(range(k, stop))
        else:
            kept += 1
        k = stop
    return deleted, kept == 0 and bool(deleted)


def _claim_without(arch: _Archive, item: list[str], claim: dict, base: str, drop: set[str],
                   links: dict[str, set[str]] | None = None) -> list[str]:
    """One claim's lines with the people in `drop` taken off `persons:` and
    each role under `roles:`; a role left naming nobody comes off, and
    `roles:` with it when no role is left (`_expected_claim` says the same).
    `links` ({field: claim ids}) takes ids of claims that leave off its
    `corroborates:`/`contradicts:`; a field left naming none comes off. A
    list that loses nobody (`claim` is the claim as YAML reads it) keeps the
    form he typed it in, one this edit could not change included."""
    def loses(value) -> bool:
        return any(arch.person(_as_ref(who)) in drop for who in _entries(value))
    item = list(item)
    key_indent = claim_item_key_indent(item, base)
    first = re.match(r'^(' + re.escape(base) + r'-[ \t]+)', _bare(item[0]))
    deleted: set[int] = set()

    def key_line(name: str) -> int | None:
        for j, ln in enumerate(item):
            text = _bare(ln)
            if j == 0 and first and text[len(first.group(1)):].startswith(f'{name}:'):
                return j
            if j and text.startswith(f'{key_indent}{name}:'):
                return j
        return None

    j = key_line('persons')
    if j is not None and loses(claim.get('persons')):
        prefix = len(first.group(1)) if j == 0 else len(key_indent)
        gone, empty = _drop_from_key(arch, item, j, prefix, drop, len(item))
        if j in gone:
            raise _EditProblem('a claim names one person in persons: without a list')
        deleted |= gone
        if empty and gone:
            head = _bare(item[j]).split(':', 1)[0]
            item[j] = _same_end(item[j], f'{head}: []')
    named = claim.get('roles') if isinstance(claim.get('roles'), dict) else {}
    j = key_line('roles')
    if j is not None and any(map(loses, named.values())):
        if j == 0 or _bare(item[j]).split(':', 1)[1].split(' #', 1)[0].strip():
            raise _EditProblem('a claim writes its roles: on one line, which this edit does '
                               'not change')
        end = _block_end(item, j, len(item))
        roles = [k for k in range(j + 1, end) if _bare(item[k]).strip()
                 and not _bare(item[k]).lstrip().startswith('#')]
        if roles:
            indent = len(item[roles[0]]) - len(item[roles[0]].lstrip())
            left = 0
            for k in roles:
                text = _bare(item[k])
                if len(text) - len(text.lstrip()) != indent or _LIST_ITEM_RE.match(text):
                    continue   # under the role above it, a list written flush included
                role = _yaml_item(text.strip().split(':', 1)[0])
                if role in named and not loses(named[role]):
                    left += 1
                    continue
                stop = _block_end(item, k, end)
                gone, empty = _drop_from_key(arch, item, k, indent, drop, stop)
                if empty:
                    deleted.update(range(k, stop))
                else:
                    deleted |= gone
                    left += 1
            if not left:
                deleted.update(range(j, end))
    for field, ids in sorted((links or {}).items()):
        j = key_line(field)
        if j is None:
            raise _EditProblem(f'a claim\'s {field}: is not where the plan read it')
        prefix = len(first.group(1)) if j == 0 else len(key_indent)
        if j == 0:
            raise _EditProblem(f'a claim starts with {field}:, which this edit does not change')
        end = _block_end(item, j, len(item))
        gone, empty = _drop_from_key(
            arch, item, j, prefix, set(), end,
            gone=lambda text, ids=ids: bool(set(_claim_ids_in(_yaml_item(text))) & ids))
        if empty:
            deleted.update(range(j, end))
        else:
            deleted |= gone
    return [ln for n, ln in enumerate(item) if n not in deleted]


def _expected_claim(arch: _Archive, claim: dict, drop: set[str],
                    links: dict[str, set[str]] | None = None) -> dict:
    """The claim as the edit must leave it, as YAML reads it: the people in
    `drop` off `persons:` and its roles, a role naming nobody now taken off,
    and `roles:` too when none is left; the ids in `links` off their fields,
    and a field naming none taken off."""
    out = dict(claim)
    for field, ids in (links or {}).items():
        value = out.get(field)
        items = value if isinstance(value, list) else [value]
        left = [v for v in items if not set(_claim_ids_in(v)) & ids]
        if left:
            out[field] = left if isinstance(value, list) else left[0]
        else:
            out.pop(field, None)

    def gone(value) -> bool:
        return arch.person(_as_ref(value)) in drop
    persons = out.get('persons')
    if isinstance(persons, list):
        out['persons'] = [p for p in persons if not gone(p)]
    roles = out.get('roles')
    if isinstance(roles, dict):
        kept = {}
        for role, who in roles.items():
            if isinstance(who, list):
                left = [w for w in who if not gone(w)]
                if left or not who:
                    kept[role] = left
            elif who is None or not gone(who):
                kept[role] = who
        if kept or not roles:
            out['roles'] = kept
        else:
            out.pop('roles')
    return out


def _edit_claims(arch: _Archive, text: str, leaving: set[str],
                 losing: dict[str, set[str]],
                 links: dict[str, dict[str, set[str]]] | None = None,
                 ) -> tuple[str, list[dict]]:
    """The source's text with the claims that leave taken out and the people
    who go taken off the others; and each claim that left, as written."""
    lines = text.split('\n')
    block = _find_claims_block(lines)
    if block is None:
        raise _EditProblem('its claims are not inside a ```yaml block under ## Claims '
                           '(`fha lint --fix-claims-fence` puts them in one)')
    base, spans = _claim_item_spans(lines, block)
    try:
        parsed = safe_load_yaml('\n'.join(lines[block[0] + 1:block[1]])) or []
    except Exception:  # noqa: BLE001 - refused by name below
        parsed = None
    if not isinstance(parsed, list) or len(parsed) != len(spans):
        raise _EditProblem('its claims could not be told apart line by line')
    if not spans:
        return text, []
    out = list(lines[:spans[0][0]])
    left: list[dict] = []
    for k, (s, e) in enumerate(spans):
        claim = parsed[k] if isinstance(parsed[k], dict) else {}
        cid = normalize_id(str(claim.get('id') or ''))
        if cid in leaving:
            verbatim = [_bare(ln) for ln in lines[s:e]]
            while verbatim and not verbatim[-1].strip():
                verbatim.pop()
            left.append({'id': cid, 'text': '\n'.join(verbatim) + '\n'})
            continue
        item = lines[s:e]
        if cid in losing or cid in (links or {}):
            item = _claim_without(arch, item, claim, base, losing.get(cid, set()),
                                  (links or {}).get(cid))
        out.extend(item)
    # The last claims gone, the blank line that parted them from the one
    # before goes too, when the block had none before its closing fence.
    if _bare(lines[block[1] - 1]).strip():
        while len(out) > block[0] + 1 and not _bare(out[-1]).strip():
            out.pop()
    out.extend(lines[block[1]:])
    return '\n'.join(out), left


def _check_edit(arch: _Archive, before: str, after: str, touched: dict, dropped: dict,
                expected_claims: list | None, going: set[str], leaving: set[str],
                going_sources: set[str]) -> None:
    """Read the edited record back before anything is written: the header
    fields it did not mean to touch are as they were, each list it edited
    lost exactly the entries the plan named (`dropped`: how many from each
    field), and the claims are exactly what the plan meant
    (`expected_claims`), or as they were."""
    before_meta = parse_frontmatter_strict(before)
    if before_meta is not None:
        problem = frontmatter_edit_problem(after, before_meta=before_meta,
                                           changed_keys=set(touched))
        if problem:
            raise _EditProblem(problem)
        after_meta = parse_frontmatter_strict(after) or {}
        for key, rids in touched.items():
            if key == 'merged_from':
                def merges(meta) -> list:
                    value = meta.get('merged_from')
                    return [m for m in value if isinstance(m, dict)] \
                        if isinstance(value, list) else []
                old_m, new_m = merges(before_meta), merges(after_meta)
                if len(old_m) != len(new_m) or any(
                        {k: v for k, v in o.items() if k != 'claims'}
                        != {k: v for k, v in n.items() if k != 'claims'}
                        or set(_claim_ids_in(n.get('claims')))
                        != set(_claim_ids_in(o.get('claims'))) - leaving
                        for o, n in zip(old_m, new_m)):
                    raise _EditProblem('its merged_from: would change more than the claims '
                                       'that leave')
                continue
            if key == 'relationships':
                entries = [e for e in after_meta.get(key) or [] if isinstance(e, dict)]
                if any(arch.person(_as_ref(e.get('to'))) in going for e in entries
                       if e.get('to') and 'to' in rids):
                    raise _EditProblem('a relationships: entry naming them is still there')
                if any(set(relationship_entry_claim_ids(e)) & leaving for e in entries):
                    raise _EditProblem('a relationships: entry still cites a claim that '
                                       'leaves')

                def tie(entry: dict) -> tuple:
                    """An entry less the claims that leave and a source that goes."""
                    source = entry.get('source')
                    return ({k: v for k, v in entry.items() if k not in ('claims', 'source')},
                            [c for c in relationship_entry_claim_ids(entry) if c not in leaving],
                            None if _item_targets(arch, source) & going_sources else source)
                kept = [e for e in before_meta.get(key) or [] if isinstance(e, dict)
                        and not ('to' in rids and arch.person(_as_ref(e.get('to'))) in going)]
                if [tie(e) for e in kept] != [tie(e) for e in entries]:
                    raise _EditProblem('its relationships: would change more than the plan says')
                continue
            if key == 'original':
                left = {k: v for k, v in before_meta[key].items() if k != 'obtained'}
                if (after_meta.get(key) or {}) != left:
                    raise _EditProblem('its original: would lose more than obtained:')
                continue
            if not rids:
                continue        # a header line whose link became a plain name
            inner = dict(_HEADER_ENTRY_LISTS).get(key)

            def names_it(value) -> bool:
                """Is an entry that is left a reference to what goes? A
                sentence of his that links it stays, for him to change."""
                if inner and isinstance(value, dict):
                    value = value.get(inner)
                return _only_a_reference(_as_ref(value)) and bool(_item_targets(arch, value) & rids)
            old, new = _entries(before_meta.get(key)), _entries(after_meta.get(key))
            if any(names_it(v) for v in new):
                raise _EditProblem(f'its {key}: would still name a record that goes')
            if len(new) != len(old) - dropped[key]:
                raise _EditProblem(f'its {key}: would lose other entries too')
    elif FRONT_RE.match(after):
        raise _EditProblem('a header would appear')
    old_claims = claims_in_text(before)
    if expected_claims is not None:
        problem = claims_edit_problem(after)
        if problem:
            raise _EditProblem(problem)
        if claims_in_text(after) != expected_claims:
            raise _EditProblem('its claims would not read back as planned')
    elif old_claims is not None and claims_in_text(after) != old_claims:
        raise _EditProblem('its claims would change')


def _file_ops(data: dict, arch: _Archive) -> dict[str, dict]:
    """{archive path: what changes in it} for every record that stays and
    changes, from the plan: its line edits (`ops`), the header keys they
    touch with the ids each loses (`touched`) and how many entries (one for
    each edit that takes one off, `dropped`), the claims that leave it and
    those that lose people, and the claims to take out of its
    `relationships:` entries."""
    files: dict[str, dict] = collections.defaultdict(
        lambda: {'ops': [], 'touched': collections.defaultdict(set),
                 'dropped': collections.Counter(),
                 'leaving': set(), 'losing': {}, 'rel_claims': set(),
                 'claim_links': collections.defaultdict(dict)})
    texts: dict[str, list[str]] = {}

    def lines_of(rel: str) -> list[str]:
        if rel not in texts:
            text = arch.text(arch.root / rel)
            if text is None:
                raise _unreadable_files_refusal([arch.root / rel], arch.root)
            texts[rel] = text.split('\n')
        return texts[rel]

    def add(rel: str, op: dict, key: str | None = None, rid: str | None = None) -> None:
        files[rel]['ops'].append(op)
        if key is None:
            lines = lines_of(rel)
            key = _key_of_line(lines, frontmatter_fence_span(lines), op['line'] - 1)
        if key:
            files[rel]['touched'][key]
            if rid:
                files[rel]['touched'][key].add(rid)
            if op['kind'] in ('item', 'entry', 'scalar'):
                files[rel]['dropped'][key] += 1

    for src in data['kept_sources']:
        rel = src['path']
        for r in src['people_removed']:
            add(rel, {'kind': 'item', 'line': r['line'], 'id': r['id']}, 'people', r['id'])
        for r in src.get('header_removed') or ():
            if not r['line']:
                raise _Refused(f"The {r['field']}: entry naming {arch.label(r['id'])} in {rel} "
                               'could not be found line by line, so it cannot be taken off. '
                               'Take it off by hand, then run the same command again. '
                               'Nothing was written.', 'cannot-edit')
            kind = ('item' if r['field'] in _HEADER_ID_LISTS else
                    'scalar' if r['field'] in _HEADER_SCALARS else 'entry')
            add(rel, {'kind': kind, 'line': r['line'], 'id': r['id'], 'field': r['field']},
                r['field'], r['id'])
        files[rel]['leaving'] |= {c['id'] for c in src['claims_leaving'] if c['id']}
        for c in src['claims_losing']:
            files[rel]['losing'][c['id']] = set(c['loses'])
    for e in data['event_edits']:
        add(e['path'], {'kind': 'item', 'line': e['line'], 'id': e['id']}, e['field'], e['id'])
    for e in data['relationship_edits']:
        if e['names_them']:
            add(e['path'], {'kind': 'rel-entry', 'line': e['line'], 'id': e['to']},
                'relationships', 'to')
        else:
            files[e['path']]['rel_claims'].update(e['claims'])
            files[e['path']]['touched']['relationships']
            if e['source']:
                add(e['path'], {'kind': 'nested', 'line': e['source_line'], 'id': e['source']},
                    'relationships')
    for e in data['field_edits']:
        add(e['path'], {'kind': e['kind'], 'line': e['line'], 'id': e['id'], 'field': e['field'],
                        'to': e['to']}, e['field'], None if e['to'] else e['id'])
    for e in data.get('claim_link_edits') or ():
        if e['field'] == 'merged_from':
            add(e['path'], {'kind': 'merged-claims', 'line': e['line'], 'ids': set(e['ids'])},
                'merged_from')
        else:
            files[e['path']]['claim_links'][e['claim']][e['field']] = set(e['ids'])
    for e in data['list_edits']:
        lines = lines_of(e['path'])
        span = frontmatter_fence_span(lines)
        in_header = bool(span) and span[0] < e['line'] - 1 < span[1]
        if e['kind'] == 'value':
            add(e['path'], {'kind': 'value', 'line': e['line'], 'id': e['id']}, e['field'])
        elif in_header:
            add(e['path'], {'kind': 'item', 'line': e['line'], 'id': e['id']},
                e['field'], e['id'])
        else:
            add(e['path'], {'kind': 'refs', 'line': e['line'], 'id': e['id']}, '')
    for link in data['links']:
        above = link['link'].count('\n', 0, link['link'].index('['))     # a break before the link
        add(link['path'], {'kind': 'link', 'line': link['line'] - above, 'at': link['at'],
                           'link': link['link'], 'plain': link['plain']})
    return files


def _edited_records(arch: _Archive, data: dict, state: dict) -> list[dict]:
    """Every record that stays, edited in memory and read back: [{'path',
    'rel', 'before', 'after', 'claims_left'}]. Refused, naming the file,
    when one cannot be edited as the plan says."""
    out = []
    for rel, spec in sorted(_file_ops(data, arch).items()):
        path = arch.root / rel
        before = arch.text(path)
        if before is None:
            raise _unreadable_files_refusal([path], arch.root)
        try:
            text = '\n'.join(_apply_line_ops(arch, before.split('\n'), spec['ops']))
            expected = None
            left: list[dict] = []
            links = spec['claim_links']
            if spec['leaving'] or spec['losing'] or links:
                expected = []
                for claim in claims_in_text(before) or []:
                    cid = normalize_id(str(claim.get('id') or '')) if isinstance(claim, dict) \
                        else ''
                    if cid in spec['leaving']:
                        continue
                    expected.append(_expected_claim(arch, claim, spec['losing'].get(cid, set()),
                                                    links.get(cid))
                                    if cid in spec['losing'] or cid in links else claim)
                text, left = _edit_claims(arch, text, spec['leaving'], spec['losing'], links)
            if spec['rel_claims']:
                removed = remove_claims_from_relationships(text, spec['rel_claims'])
                if removed is None:
                    raise _EditProblem('its relationships: list is not written as a simple '
                                       'list')
                text = removed[0]
            _check_edit(arch, before, text, spec['touched'], spec['dropped'], expected,
                        state['going'], state['leaving'], set(state['going_sources']))
        except _EditProblem as e:
            raise _Refused(
                f'{rel} could not be changed safely ({e}), so nothing was written. Make that '
                'change by hand (the plan, the same command without --apply, lists it), '
                'or run `fha lint` to see what is unusual in the file, then run the same '
                'command again.', 'cannot-edit') from e
        if text != before:
            out.append({'path': path, 'rel': rel, 'before': before, 'after': text,
                        'claims_left': left})
    return out


# Settings files that can name a record (the picture at the top of the site)
# and that a set-aside never edits.
_SETTINGS_FILES = ('fha.yaml', 'places/places.yaml')


def _line_now(edit: dict | None):
    """A function giving, for a line number in the record as edited, the same
    line's number in the file as it is now."""
    ops = difflib.SequenceMatcher(None, edit['before'].splitlines(), edit['after'].splitlines(),
                                  autojunk=False).get_opcodes() if edit else ()
    return lambda n: next((min(a + n - c, b) for _tag, a, b, c, d in ops if c < n <= d), n)


def _still_named(arch: _Archive, state: dict) -> tuple[list[dict], list[dict]]:
    """The lines that will still name what goes once every edit is made:
    those that refer to it, which he changes by hand and `fha lint` reports
    until he does (W217), with each picture of it he placed by its file, and
    those where its code only stands in his own notes, which stay as he wrote
    them. Each says its line in the file now (`line`) and once the edits are
    made (`line_after`)."""
    by_hand, as_written = [], []
    naming, pictures = state['naming'], state['pictures']
    changed = {e['rel']: e for e in state['edited']}
    for rel in sorted({*naming, *pictures} - {*_SETTINGS_FILES}):
        edit = changed.get(rel)
        after = edit['after'] if edit else arch.text(arch.root / rel) or ''
        new, line_now = after.splitlines(), _line_now(edit)
        in_region = generated_region_line_mask(new)
        ids = ids_re(naming.get(rel, ()))
        refers, writes = id_mentions(after, ids) if rel in naming else ({}, {})
        found = {n: ids for at in refers.values() for n in at}
        for n, line in enumerate(new, 1):
            for m in () if in_region[n - 1] else _PICTURE_RE.finditer(line):
                if m.group(1) in pictures.get(rel, ()):
                    found.setdefault(n, re.compile(re.escape(m.group())))
        for lines, out in ((found, by_hand),
                           ({n: ids for at in writes.values() for n in at}, as_written)):
            out += [{'path': rel, 'line': line_now(n), 'line_after': n,
                     'text': _around(new[n - 1], pattern)} for n, pattern in sorted(lines.items())]
    for rel in _SETTINGS_FILES:
        for n, line in enumerate((arch.text(arch.root / rel) or '').splitlines(), 1):
            ids = [i for i in extract_bare_ids(line) if arch.canon(i) in state['targets']]
            picture = re.match(r'\s+(?:hero|image):\s*(\S.*)$', line)
            if ids and not line.lstrip().startswith('#'):
                pattern = ids_re(ids)
            elif picture and _yaml_item(picture.group(1)).strip() in pictures.get(rel, ()):
                pattern = re.compile(re.escape(line.strip()))
            else:
                continue
            by_hand.append({'path': rel, 'line': n, 'line_after': n, 'text': _around(line, pattern)})
    return by_hand, as_written


def _tie_lines(arch: _Archive, ties: list[dict], edited: list[dict]) -> list[dict]:
    """The **Parents:** and **Children:** lines he wrote at the top of a page
    (SPEC §16) that will still list someone no record ties to that person any
    more. They are his words and stay; `fha lint` reports each (E013) until
    he changes it. Shaped as `_still_named` gives its lines."""
    lost = {(t['person'], t['other']) for t in ties
            if t['rel'] == 'parent' and not (t['same'] or t['near'])}
    changed = {e['rel']: e for e in edited}
    out = []
    for pid in dict.fromkeys(p for t in ties for p in (t['person'], t['other'])):
        if pid not in arch.people or not any(pid in tie for tie in lost):
            continue
        rel = _rel(arch.people[pid]['path'], arch.root)
        edit = changed.get(rel)
        lines = (edit['after'] if edit else arch.text(arch.people[pid]['path']) or '').splitlines()
        span = frontmatter_fence_span(lines)
        in_region, line_now, label = generated_region_line_mask(lines), _line_now(edit), ''
        for i in range(span[1] + 1 if span else 0, len(lines)):
            if lines[i].startswith('## '):
                break
            at, listed = 0, collections.defaultdict(list)
            for m in () if in_region[i] else (*SUMMARY_LABEL_RE.finditer(lines[i]), None):
                part = lines[i][at:m.start() if m else None]
                for tid, _display, _span in arch.line_links(part) \
                        if label in ('Parents', 'Children') else ():
                    other = arch.survivor(tid)
                    if ((pid, other) if label == 'Parents' else (other, pid)) in lost:
                        listed[label].append(other)
                if m:
                    label, at = m.group(1), m.end()
            for word, others in listed.items():
                out.append({'path': rel, 'line': line_now(i + 1), 'line_after': i + 1,
                            'text': f'{word}: {_and([arch.label(p) for p in others])}'})
    return out


def _around(line: str, pattern: re.Pattern[str], room: int = 60) -> str:
    """The part of a line that names the id, short enough to read in a list:
    a whole paragraph of his is one line."""
    m = pattern.search(line)
    start, end = max(0, m.start() - room), m.end() + room
    return ('…' if line[:start].strip() else '') + line[start:end].strip() \
        + ('…' if line[end:].strip() else '')


def _ready_edits(archive_root: Path, config: dict, data: dict, state: dict) -> None:
    """Make every change the plan lists in memory (`state['edited']`), with
    nothing written, so the plan he reads and `--apply` refuse the same
    records for the same reason; and, for a record that goes alone, list
    the lines that will still name it."""
    arch: _Archive = state['arch']
    edited = state['edited'] = _edited_records(arch, data, state)
    if data['alone']:
        # Every line left that names the record is listed for him, however
        # its link is written, so none is refused for being left.
        data['by_hand'], data['as_written'] = _still_named(arch, state)
        data['tie_lines'] = _tie_lines(arch, data['ties'], edited)
        return

    # With links: obsidian a link names the record's file; the plan read
    # those links too. Checked once more the way the rename verbs read them
    # (`plan_rename_links`): no link to a record that goes may be left.
    gone_paths = [archive_root / p['path'] for p in data['people']]
    gone_paths += [archive_root / rel for rel in data['research_files'] + data['deleted_views']]
    gone_paths += [archive_root / s['path'] for s in data['sources_going']]
    gone_paths += [archive_root / e['path'] for e in data['events_going']]
    left_over = plan_rename_links(
        archive_root, rename_link_writer(archive_root, config, _gone_ids(data)),
        pending={e['path']: e['after'] for e in edited}, gone=gone_paths)
    if left_over:
        shown = ', '.join(sorted(_rel(e.path, archive_root) for e in left_over)[:5])
        raise _Refused(f'Links to the records that go would be left in {shown}. Run `fha '
                       'normalize-links --obsidian --write`, then the same command again. '
                       'Nothing was written.', 'links-left')


def _gone_ids(data: dict) -> list[str]:
    return ([p['id'] for p in data['people']] + [s['id'] for s in data['sources_going']]
            + [e['id'] for e in data['events_going']])


def _line_edits(rel: str, before: str, after: str) -> list[dict]:
    """Each run of changed lines in one file: the line it starts on (in the
    file as it was) and its lines before and after, carriage returns off.
    A run carries the unchanged line above and below it, where there is
    one (two changes that close share a run), so a run of lines taken out
    still says where they go, and `--undo` puts a run back only where its
    lines, those two included, still read as the set-aside left them."""
    old = [_bare(ln) for ln in before.split('\n')]
    new = [_bare(ln) for ln in after.split('\n')]
    out = []
    matcher = difflib.SequenceMatcher(None, old, new, autojunk=False)
    for group in matcher.get_grouped_opcodes(1):
        i1, j1 = group[0][1], group[0][3]
        i2, j2 = group[-1][2], group[-1][4]
        section, claims = _stretch_place(old, i1, i2)
        out.append({'file': rel, 'line': i1 + 1, 'before': old[i1:i2], 'after': new[j1:j2],
                    'section': section, 'claims': claims})
    return out


_CLAIM_ID_LINE_RE = re.compile(r'^\s*(?:-\s+)?id:\s*["\']?([cC]-[0-9a-zA-Z]{10})')
_HEADING_RE = re.compile(r'^#{1,6}\s')


def _stretch_place(lines: list[str], start: int, end: int) -> tuple[str, list[str]]:
    """Where lines [start, end) of a record stand: the part of the record
    ('frontmatter', '## Claims', or the heading above them, '' with none)
    and the ids of the claims whose lines they touch. `--apply` writes it
    with each stretch of changed lines; `--undo` puts a stretch back only
    where the lines it puts back stand the same way, so a person taken off
    one claim never lands on a look-alike claim."""
    bare = [_bare(ln) for ln in lines]
    span = frontmatter_fence_span(bare)
    block = _find_claims_block(bare)
    ids: set[str] = set()
    if block:
        for s, e in _claim_item_spans(bare, block)[1]:
            if s < end and start < e:
                for i in range(s, e):
                    m = _CLAIM_ID_LINE_RE.match(bare[i])
                    if m:
                        ids.add(normalize_id(m.group(1)))
                        break
    if span and span[0] <= start <= span[1]:
        section = 'frontmatter'
    elif block and block[0] <= start <= block[1]:
        section = '## Claims'
    else:
        section = ''
        for i in range(start - 1, -1, -1):
            if block and block[0] <= i <= block[1]:
                continue
            if span and i <= span[1]:
                break
            if _HEADING_RE.match(bare[i]):
                section = bare[i].strip()
                break
    return section, sorted(ids)


def _and(items: list[str]) -> str:
    return f"{', '.join(items[:-1])} and {items[-1]}" if len(items) > 1 else ''.join(items)


def _held_words(data: dict, where: str = '') -> list[str]:
    """How many photos stay home for the people who go, the first of them or
    `where` they are listed, and to keep the folder, since only its list
    holds them; nothing when there are none."""
    held = data['photos_held']
    more = f' and {len(held) - 10} more. MANIFEST.md lists them all' if len(held) > 10 else ''
    return ['Photos and scans that stay off the shared site because of them, until `fha set-aside '
            f"--undo` puts them back ({len(held)}): {where or ', '.join(held[:10]) + more}",
            f"Keep the folder {data['folder']}/: without it these photos can show."] if held else []


def _manifest_text(data: dict, edited: list[dict], moves: list[dict],
                   views: list[str], command: str) -> str:
    """MANIFEST.md: what was set aside, when, why and by which command, in
    plain words, then the YAML block the readers and `--undo` read."""
    names = data['names']
    folder = data['folder']
    name = folder.split('/', 1)[1]
    day = _today()
    when = humanize_edtf(day)

    def label(rid: str) -> str:
        return f'{names.get(rid, fmt_id_display(rid))} ({fmt_id_display(rid)})'
    people = [label(p['id']) for p in data['people']]
    kept = 'Nothing was deleted except generated views, which `fha views refresh` makes again.'
    claims_by_hand = ('put each claim under `claims:` back at the end of its source\'s '
                      '`## Claims` block, ')
    photos_by_hand = ', then take out the lines under `photos_held:`' if data['photos_held'] else ''
    if data['alone']:
        one = len(data['sources_going']) == 1
        lead = (f"{_and([label(s['id']) for s in data['sources_going']])} "
                f'{"was" if one else "were"} taken out of the archive on {when}, on '
                f'{"its" if one else "their"} own, with the claims in {"it" if one else "them"}.')
        if data['people_staying']:
            lead += (f' Everyone {"it names" if one else "they name"} stays: '
                     + _and([label(p) for p in data['people_staying']]) + '.')
        kept, claims_by_hand = 'Nothing was deleted.', ''
    elif people:
        lead = (f'{_and(people)} {"was" if len(people) == 1 else "were"} taken out of the '
                f'archive on {when}, with the records that name only them.')
    else:
        lead = f'These records were taken out of the archive on {when}.'
    out = [f'# Set aside on {when}', '',
           f'{lead} {kept}', '',
           f"Why: {data['reason']}", '',
           f'Command: `{command}`', '',
           f'To put it all back: `{fha_launcher()} set-aside --undo {name}`. By hand: move each '
           f'file under `moves:` below back to its `from:` path, {claims_by_hand}and in each '
           'file under `edits:` put the `before:` lines back where the `after:` lines '
           f'are{photos_by_hand}.', '',
           '## What went', '']
    if people:
        out.append(f'- People ({len(people)}): ' + ', '.join(people))
    if data['sources_going']:
        out.append(f"- Records ({len(data['sources_going'])}): "
                   + ', '.join(label(s['id']) for s in data['sources_going']))
    if data['events_going']:
        out.append(f"- Events ({len(data['events_going'])}): "
                   + ', '.join(label(e['id']) for e in data['events_going']))
    claims_left = [c for e in edited for c in e['claims_left']]
    if claims_left:
        out.append(f'- Claims taken off records that stay ({len(claims_left)}): '
                   + ', '.join(fmt_id_display(c['id']) for c in claims_left))
    docs = [m for m in moves if m['kind'] == 'document']
    if docs:
        out.append(f'- Document files moved into documents/{DOCUMENTS_SET_ASIDE_DIR}/{name}/ '
                   f'({len(docs)})')
    if views:
        out.append(f'- Generated views deleted ({len(views)}): ' + ', '.join(views))
    if data['photos']:
        out.append(f"- Photos left where they are ({len(data['photos'])}): "
                   + ', '.join(p['path'] for p in data['photos']))
    out += [f'- {line}' for line in _held_words(
        data, 'one on each line under `photos_held:` below. Take a line out to let that photo show. (One that '
        'carries their id among its keywords stays off all the same.)')]
    if edited:
        out += ['', '## Records that stay, changed', '']
        out += [f"- {e['rel']}" for e in edited]
    out.append('')
    records = (
        [{'id': p['id'], 'name': p['name'], 'path': p['path']} for p in data['people']]
        + [{'id': s['id'], 'name': s['title'], 'path': s['path']}
           for s in data['sources_going']]
        + [{'id': e['id'], 'name': e['title'], 'path': e['path']}
           for e in data['events_going']])
    source_of = {s['path']: s['id'] for s in data['kept_sources']}
    claims = [{'id': c['id'], 'source': source_of.get(e['rel'], ''), 'file': e['rel'],
               'text': c['text']}
              for e in edited for c in e['claims_left']]
    # What a record that went alone leaves behind, for `--undo` to say.
    alone = {'alone': True,
             'people_staying': [{'id': p, 'name': names[p]} for p in data['people_staying']],
             'generated_views': data['generated_views'] + data['generated_in'],
             } if data['alone'] else {}
    extra = {
        'folder': folder,
        'despite_tie': bool(data['despite_tie']),
        **alone,
        'moves': moves,
        'deleted_views': views,
        'photos': [{'path': p['path'], 'source': p['source']} for p in data['photos']],
        'photos_held': data['photos_held'],
        'documents_left': [{'path': d['path'], 'source': d['source'],
                            'used_by': d['used_by']}
                           for d in data.get('documents_staying') or ()],
        'documents_not_found': list(data.get('missing_documents') or ()),
        'changed_claims': [{'id': c['id'], 'source': s['id'], 'file': s['path'],
                            'people_taken_off': c['loses']}
                           for s in data['kept_sources'] for c in s['claims_losing']],
        'edits': [edit for e in edited
                  for edit in _line_edits(e['rel'], e['before'], e['after'])],
    }
    return '\n'.join(out) + '\n' + set_aside_manifest_block(
        day, data['reason'], command, records, claims, extra=extra)


def _site_targets(archive_root: Path) -> dict[str, str | None]:
    """{pending-rebuild log name: build mode} for every site folder built
    before (its build journal, `.cache/site-builds/journal-<key>.jsonl`, the
    key the log's name shares, or a log already waiting). The workbench is
    left out: it builds every page each time."""
    out: dict[str, str | None] = {}
    try:
        journals = sorted((archive_root / '.cache' / 'site-builds').glob('journal-*.jsonl'))
    except OSError:
        journals = []
    for path in journals:
        mode = None
        try:
            with open(path, encoding='utf-8') as fh:
                head = json.loads(fh.readline() or '{}')
            mode = head.get('mode') if isinstance(head, dict) else None
        except (OSError, ValueError):
            pass
        out[f"site-{path.stem[len('journal-'):]}"] = mode
    for path in pending_rebuild_logs(archive_root, 'site'):
        out.setdefault(path.stem[len(PENDING_REBUILD_PREFIX):], None)
    return {target: mode for target, mode in out.items() if mode != 'workbench'}


def _note_site_pages(archive_root: Path, ids: list[str], reason: str = 'set-aside') -> int:
    """Each id into every built site folder's pending-rebuild log (TOOLING
    §12), with the reason (`set-aside`; `put-back` after an undo): the next
    quick build takes their pages away or brings them back, and the log
    says a full build is due. Returns how many site folders were told."""
    told = 0
    for target, mode in _site_targets(archive_root).items():
        try:
            pending_rebuild_add(archive_root, target, [(rid, reason) for rid in ids],
                                header={'mode': mode} if mode else None)
        except OSError:
            continue
        told += 1
    return told


def _apply(archive_root: Path, config: dict, result: Result, state: dict,
           command: str) -> Result:
    """Carry out the plan just made (`result.data`), with an undo journal."""
    data = result.data
    arch: _Archive = state['arch']
    folder_rel = data['folder']
    folder = archive_root / folder_rel
    if folder.exists():
        raise _Refused(f'{folder_rel}/ appeared while the plan was made. Run the same command '
                       'again. Nothing was written.', 'folder-taken')

    edited = state['edited']
    moves: list[dict] = []
    for kind, rels in (('person', [p['path'] for p in data['people']]),
                       ('research', data['research_files']),
                       ('source', [s['path'] for s in data['sources_going']]),
                       ('event', [e['path'] for e in data['events_going']])):
        for rel in rels:
            moves.append({'kind': kind, 'from': rel, 'to': f'{folder_rel}/{rel}',
                          'src': archive_root / rel, 'dest': folder / rel})
    documents_root = resolve_path('documents', config, archive_root)
    if data['documents'] and not documents_root.is_dir():
        raise _Refused(f'The documents folder ({documents_root}) is not there, so the document '
                       'files of the records that go cannot move. Connect the drive it is on, '
                       'then run the same command again. Nothing was written.',
                       'documents-root')
    missing = []
    for d in data['documents']:
        src = resolve_path(d['from'], config, archive_root)
        dest = resolve_path(d['to'], config, archive_root)
        if not src.is_file():
            missing.append(d['from'])
            continue
        if dest.exists():
            raise _Refused(f"{d['to']} is already there, so {d['from']} cannot move to it. "
                           'Move that file out of the way, then run the same command again. '
                           'Nothing was written.', 'document-taken')
        moves.append({'kind': 'document', 'from': d['from'], 'to': d['to'],
                      'src': src, 'dest': dest})
    data['missing_documents'] = missing
    views = []
    for rel in data['deleted_views']:
        path = archive_root / rel
        text = arch.text(path)
        if text is None:
            raise _unreadable_files_refusal([path], archive_root)
        if is_generated_text(text, after_frontmatter=True):
            views.append((rel, path, text))
    # A source's own folder in the documents root (`…_s-…/`), empty once its
    # files have moved, goes too: no folder is left named for a record that
    # is gone.
    going_sids = {s['id'] for s in data['sources_going']}
    moving_out = {m['src'] for m in moves if m['kind'] == 'document'}
    emptied: list[Path] = []
    for parent in sorted({src.parent for src in moving_out}):
        named = re.search(r'_([sS]-[0-9a-zA-Z]{10})$', parent.name)
        if not named or normalize_id(named.group(1)) not in going_sids:
            continue
        try:
            inside = list(parent.iterdir())
        except OSError:
            continue
        if all(child in moving_out for child in inside):
            emptied.append(parent)

    manifest = _manifest_text(data, edited,
                              [{k: m[k] for k in ('kind', 'from', 'to')} for m in moves],
                              [rel for rel, _path, _text in views], command)

    # ── The journal, on disk before anything changes ──
    # Every staying record's text as it was and as it will be, every move
    # and the claims that leave, word for word: a run cut off part way (a
    # power cut, the window closed) loses nothing, and the next run finds
    # it (`_unfinished_refusal`) and puts everything back from it
    # (`--resume-undo`).
    made: list[str] = []
    for target in [folder] + [m['dest'].parent for m in moves]:
        probe = target
        while not probe.exists() and probe != probe.parent:
            if str(probe) not in made:
                made.append(str(probe))
            probe = probe.parent
    journal = {
        'what': (f'fha set-aside --apply into {folder_rel}/ started and did not finish. Run '
                 f'`{fha_launcher()} set-aside --resume-undo` to put everything back as it '
                 'was. By hand: write each `edits:` entry\'s `before` text back over its '
                 'file, move each file under `moves:` from its `dest` back to its `src`, '
                 'write each `views:` entry back, then delete this folder.'),
        'command': command,
        'folder': folder_rel,
        'started': _today(),
        'edits': [{'file': e['rel'], 'path': str(e['path']), 'before': e['before'],
                   'after': e['after']} for e in edited],
        'moves': [{'kind': m['kind'], 'from': m['from'], 'to': m['to'],
                   'src': str(m['src']), 'dest': str(m['dest'])} for m in moves],
        'views': [{'file': rel, 'path': str(path), 'text': text}
                  for rel, path, text in views],
        'emptied_folders': [str(p) for p in emptied],
        'made_folders': made,
        'claims_left': [dict(c, file=e['rel']) for e in edited for c in e['claims_left']],
    }
    journal_path = folder / SET_ASIDE_JOURNAL

    # The dated folder is made only if no one else made it (two windows
    # running the same set-aside): this run then touches nothing.
    top = archive_root / SET_ASIDE_DIR
    made_top = not top.exists()
    top.mkdir(exist_ok=True)
    try:
        folder.mkdir()
    except FileExistsError:
        if made_top:
            with contextlib.suppress(OSError):
                top.rmdir()
        raise _Refused(f'{folder_rel}/ appeared while the plan was made (is the same set-aside '
                       'running in another window?). Run the same command again once that '
                       'one finishes. Nothing was written.', 'folder-taken') from None

    # ── Write: each step is noted in the journal before it is done; anything
    # that fails, or Ctrl+C, puts back the steps noted, and nothing else ──
    steps = folder / _STEPS_FILE

    def finish() -> None:
        for n, (_rel_view, path, _text) in enumerate(views):
            _log_step(steps, f'view {n}')
            path.unlink()
        for n, parent in enumerate(emptied):
            _log_step(steps, f'emptied {n}')
            try:
                parent.rmdir()
            except OSError:
                continue
        _log_step(steps, 'manifest')
        _write(folder / SET_ASIDE_MANIFEST, manifest)
    failed = _carry_out(journal, journal_path, edited, moves, finish, 'the set-aside')
    if failed:
        return failed(result)

    data['status'] = 'applied'
    data['manifest'] = f'{folder_rel}/{SET_ASIDE_MANIFEST}'
    data['edited'] = [e['rel'] for e in edited]
    for e in edited:
        result.note_changed(e['path'])
    for m in moves:
        if m['kind'] != 'document':
            result.note_changed(m['src'])       # gone now: the index forgets it
    for _rel_view, path, _text in views:
        result.note_changed(path)
    ids = _gone_ids(data) + sorted({c['id'] for e in edited for c in e['claims_left']})
    data['site_folders'] = _note_site_pages(archive_root, ids)
    result.add('info', 'Next: run `fha index` so search, lint and the workbench see it.',
               next_step='fha index')
    return result


# Beside the journal: one line per step, written and flushed to disk just
# before the step is done, so a run cut off part way puts back exactly the
# steps it began, and never touches a file it did not.
_STEPS_FILE = 'UNFINISHED.steps'
# Where a record's text from before the set-aside is kept when it cannot
# be put back because it was changed since, with a note saying what to do.
_BY_HAND_DIR = 'put-back-by-hand'
_BY_HAND_NOTE = 'PUT-BACK-BY-HAND.md'


def _carry_out(journal: dict, journal_path: Path, edited: list[dict], moves: list[dict],
               finish, noun: str):
    """Write the journal, then each record's new text (checked unchanged
    first), then each move, then `finish()`, each step noted in the steps
    file before it is done; then remove the journal. Used by `--apply` and
    by `--undo --apply` alike. Any failure, or Ctrl+C, puts back the steps
    begun (`_restore`). Returns None when it all went through, else a
    function that turns the Result into the failure, in plain words
    (`noun` is what ran: 'the set-aside', 'the undo')."""
    steps = journal_path.parent / _STEPS_FILE
    try:
        write_text_exact_atomic(journal_path, json.dumps(journal, indent=1, ensure_ascii=False)
                                + '\n')
        for n, e in enumerate(edited):
            if read_text_exact(e['path']) != e['before']:
                raise RuntimeError(f"{e['rel']} changed while {noun} ran")
            _log_step(steps, f'edit {n}')
            _write(e['path'], e['after'])
        for n, m in enumerate(moves):
            if m['dest'].exists():
                raise RuntimeError(f"{m['to']} appeared while {noun} ran")
            _log_step(steps, f'move {n}')
            m['dest'].parent.mkdir(parents=True, exist_ok=True)
            _rename(m['src'], m['dest'])
        finish()
        journal_path.unlink()           # the run is done: nothing to put back
        steps.unlink(missing_ok=True)
        return None
    except BaseException as e:   # Ctrl+C too: a half-done run is never left
        put = _restore(journal, journal_path)
        stopped = isinstance(e, KeyboardInterrupt)
        if not stopped and not isinstance(e, Exception):
            raise
        what = f'{noun} was stopped (Ctrl+C)' if stopped else f'{noun} failed ({e})'
        status = 'stopped' if stopped else 'failed'
        folder_rel = journal['folder']

        def failed(result: Result) -> Result:
            if put['problems']:
                return result_fail(
                    result, status, _undo_failed_text(what, put['problems'])
                    + f' What it changed is kept in {folder_rel}/{SET_ASIDE_JOURNAL}: run '
                      '`fha set-aside --resume-undo` to try again.', next_step='fha doctor')
            if put['by_hand']:
                return result_fail(result, status, f'{what[0].upper()}{what[1:]}, and '
                                   'everything else was put back as it was. '
                                   + _by_hand_text(put))
            return result_fail(result, status,
                               f'{what[0].upper()}{what[1:]}, and everything was put back as '
                               'it was. Nothing changed.',
                               next_step=None if stopped else 'fha doctor')
        return failed


def _log_step(path: Path, step: str) -> None:
    with open(path, 'a', encoding='utf-8', newline='\n') as fh:
        fh.write(step + '\n')
        fh.flush()
        os.fsync(fh.fileno())


def _steps_begun(folder: Path) -> set[str]:
    """The steps a run began, from its steps file; a line cut off part way
    is a step that never began."""
    try:
        text = read_text_exact(folder / _STEPS_FILE)
    except FileNotFoundError:
        return set()
    lines = text.split('\n')
    return {ln for ln in lines[:-1] if ln}      # the last is empty, or cut off


def _restore(journal: dict, journal_path: Path) -> dict:
    """Put back the steps a set-aside run began, from its journal and its
    steps file: the MANIFEST.md taken away, each emptied folder made again,
    each deleted view written back, each moved file moved back, each staying
    record given its old text again. A file the run never wrote is never
    touched. A step found not done is left as it is, so this can run any
    number of times, and each step runs whatever happens to the others,
    Ctrl+C included.

    A record changed since the run wrote it (his editor saved it) is left
    as he has it; its text from before is kept in the folder's
    put-back-by-hand/ for him to compare. Returns {'problems': what could
    not be done (the journal is kept, so it can be tried again), 'by_hand':
    [(record, kept copy)], 'notes': moves found neither here nor there}.
    With no problems the journal is removed, and the folders the run made
    with it when nothing was kept by hand."""
    folder = journal_path.parent
    begun = _steps_begun(folder)
    problems: list[str] = []
    by_hand: list[tuple[str, str]] = []
    notes: list[str] = []

    def step(what: str, fn) -> None:
        try:
            fn()
        except BaseException as e:  # noqa: BLE001 - Ctrl+C included: the rest still runs
            problems.append(f'{what} ({str(e) or type(e).__name__})')

    if 'manifest' in begun:
        step(f"remove {journal['folder']}/{SET_ASIDE_MANIFEST}",
             lambda: (folder / SET_ASIDE_MANIFEST).unlink(missing_ok=True))

    def unwrite(h: dict) -> None:
        path = Path(h['path'])
        if h.get('before') is None:
            path.unlink(missing_ok=True)
        elif _read_or_none(path) != h['before']:
            write_text_exact_atomic(path, h['before'])
    if 'hand' in begun:     # an undo's notes for him, from before it ran
        for h in journal.get('hand_files') or ():
            step(f"take back {h['path']}", lambda h=h: unwrite(h))
    for n, path in enumerate(journal.get('emptied_folders') or ()):
        if f'emptied {n}' in begun:
            step(f'make the folder {path} again',
                 lambda p=Path(path): p.mkdir(parents=True, exist_ok=True))

    def put_view(v: dict) -> None:
        path = Path(v['path'])
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            write_text_exact_atomic(path, v['text'])
    for n, v in enumerate(journal.get('views') or ()):
        if f'view {n}' in begun:
            step(f"put the generated view {v['file']} back", lambda v=v: put_view(v))

    def move_back(m: dict) -> None:
        src, dest = Path(m['src']), Path(m['dest'])
        if src.exists():
            if dest.exists():
                notes.append(f"{m['from']} and {m['to']} are both there now: the one in "
                             f"{journal['folder']}/ is the record as it was set aside")
            return
        if not dest.exists():
            notes.append(f"{m['from']} was not found in either place")
            return
        src.parent.mkdir(parents=True, exist_ok=True)
        dest.rename(src)
    moves = list(enumerate(journal.get('moves') or ()))
    for n, m in reversed(moves):
        if f'move {n}' in begun:
            step(f"move {m['to']} back to {m['from']}", lambda m=m: move_back(m))

    def put_text(e: dict) -> None:
        path = Path(e['path'])
        try:
            now = read_text_exact(path)
        except FileNotFoundError:
            now = None
        if now == e['before']:
            return
        if now == e['after']:
            write_text_exact_atomic(path, e['before'])
            return
        # Changed since the run wrote it: his edit stands, and the text
        # from before is kept beside it for him to compare.
        kept = folder / _BY_HAND_DIR / (e['file'] + '.txt')
        kept.parent.mkdir(parents=True, exist_ok=True)
        write_text_exact_atomic(kept, e['before'])
        by_hand.append((e['file'], _rel(kept, folder.parent.parent)))
    for n, e in enumerate(journal.get('edits') or ()):
        if f'edit {n}' in begun:
            step(f"restore {e['file']}", lambda e=e: put_text(e))
    undo = journal.get('kind') == 'undo'
    result = {'problems': problems, 'by_hand': by_hand, 'notes': notes,
              'folder': journal.get('folder'), 'undo': undo}
    if problems:
        return result
    if by_hand or notes:
        note = [f"# Put back by hand: {journal.get('folder')}", '',
                ('Putting this set-aside back was stopped part way, and everything it did '
                 'was undone, so it is still set aside, except what is listed here.' if undo
                 else 'A set-aside was stopped part way and everything it did was put back, '
                 'except what is listed here.'), '']
        note += [f'- {_by_hand_line(rec, copy, undo)}' for rec, copy in by_hand]
        note += [f'- {line}.' for line in notes]
        step(f"write {journal.get('folder')}/{_BY_HAND_NOTE}",
             lambda: write_text_exact_atomic(folder / _BY_HAND_NOTE, '\n'.join(note) + '\n'))
    if problems:
        return result
    step(f"remove {journal['folder']}/{SET_ASIDE_JOURNAL}",
         lambda: journal_path.unlink(missing_ok=True))
    with contextlib.suppress(OSError):
        (folder / _STEPS_FILE).unlink(missing_ok=True)
    for path in sorted(journal.get('made_folders') or (), key=lambda p: -len(Path(p).parts)):
        with contextlib.suppress(OSError):
            Path(path).rmdir()      # only when empty: nothing of his is removed
    return result


def _by_hand_line(rec: str, copy: str, undo: bool) -> str:
    """One record left as he has it, after a run was put back."""
    run, when = (('the undo', 'from before the undo') if undo
                 else ('the set-aside', 'from before the set-aside'))
    return (f'{rec} was changed after {run} wrote it, so it was left as you have it. Its text '
            f'{when} is in {copy}: compare the two and copy back what you want.')


def _by_hand_text(put: dict) -> str:
    """One line per record kept as he has it, and per move found neither
    here nor there."""
    lines = [_by_hand_line(rec, copy, put.get('undo', False)) for rec, copy in put['by_hand']]
    lines += [f'{line}.' for line in put['notes']]
    return ' '.join(lines) + (f" This is also written in {put['folder']}/{_BY_HAND_NOTE}.")


def _unfinished(archive_root: Path) -> list[Path]:
    """The journal of each set-aside run that was cut off part way."""
    return [f / SET_ASIDE_JOURNAL for f in unfinished_set_asides(archive_root)]


def _unfinished_refusal(archive_root: Path, journals: list[Path]) -> _Refused:
    return _Refused(unfinished_set_aside_text(archive_root, [p.parent for p in journals])
                    + ' Nothing was written.', 'unfinished')


def resume_undo(archive_root: Path) -> Result:
    """Put back each set-aside run that was cut off, from its journal."""
    archive_root = Path(archive_root)
    result = Result(data={'status': 'resume-undo', 'put_back': [], 'by_hand': []})
    journals = _unfinished(archive_root)
    if not journals:
        result.add('info', 'No set-aside was left unfinished. Nothing to put back.')
        return result
    for path in journals:
        rel = _rel(path, archive_root)
        try:
            journal = json.loads(read_text_exact(path))
        except (OSError, ValueError) as e:
            return result_fail(result, 'failed',
                               f'{rel} could not be read ({e}). It holds every record the '
                               'set-aside changed, as it was: put them back by hand from it.')
        put = _restore(journal, path)
        if put['problems']:
            return result_fail(result, 'failed', _undo_failed_text(
                f"putting back {journal.get('folder')}/ was started", put['problems'])
                + f' {rel} is kept, with every record as it was: run `fha set-aside '
                  '--resume-undo` again once that is fixed.')
        for e in journal.get('edits') or ():
            result.note_changed(Path(e['path']))
        for m in journal.get('moves') or ():
            if m['kind'] != 'document':
                # The file in the record trees: its old place after a
                # set-aside, its new one after an undo.
                result.note_changed(Path(m['dest' if journal.get('kind') == 'undo' else 'src']))
        result.data['put_back'].append(journal.get('folder'))
        if journal.get('kind') == 'undo':
            result.data.setdefault('undo_put_back', []).append(journal.get('folder'))
        if put['by_hand'] or put['notes']:
            result.data['by_hand'] += [rec for rec, _copy in put['by_hand']]
            result.add('warning', _by_hand_text(put))
    return result


def _undo_failed_text(what_happened: str, failed: list[str]) -> str:
    """What a set-aside says when putting things back could not finish."""
    return (f'{what_happened[0].upper()}{what_happened[1:]}, and putting things back could '
            'not finish. ' + could_not_undo(failed, 'run `fha doctor` to see what is off.'))


def _command_words(ids, group_of, from_file, reason, despite_tie, alone=False, *,
                   apply: bool = True) -> str:
    """The command as he would type it: for the manifest, or without
    `--apply` for a refusal that names the command to run instead."""
    words = [f'{fha_launcher()} set-aside', *[str(i) for i in ids]]
    if group_of:
        words += ['--group-of', str(group_of)]
    if from_file:
        words += ['--from-file', shell_quote(str(from_file))]
    if alone:
        words.append('--alone')
    words += ['--reason', shell_quote((reason or '').strip())]
    if despite_tie:
        words.append('--despite-tie')
    if apply:
        words.append('--apply')
    return ' '.join(words)


# ── Putting a set-aside back (--undo) and listing them (--list) ──────────────
#
# `--undo FOLDER` reads the folder's MANIFEST.md and plans: each file under
# `moves:` back to its `from:` place (refused when that place is taken
# again), each run under `edits:` put back where its lines (with the
# unchanged line above and below) still read as the set-aside left them,
# and each claim under `claims:` that no run brought back put at the end of
# its source's `## Claims`. A run whose lines were changed since is left as
# he has it and listed for a hand fix, never overwritten. Nothing is
# written without `--apply`, which carries the plan out through the same
# journal and steps file as `--apply` (`_carry_out`, kind `undo`), so a
# failure or Ctrl+C leaves it set aside as it was and a run cut off harder
# is put right by `--resume-undo`. Then the folder and its documents
# folder are removed, or the folder is kept with PUT-BACK-BY-HAND.md when
# anything was left for him.

_UNDO_RECORD_KINDS = ('person', 'source', 'event')
# The manifest keys `--undo` and `--list` read as lists.
_MANIFEST_LISTS = ('records', 'claims', 'moves', 'edits', 'deleted_views')


def _set_aside_folders(archive_root: Path) -> list[Path]:
    base = archive_root / SET_ASIDE_DIR
    try:
        return sorted(p for p in base.iterdir() if p.is_dir() and not p.name.startswith('.'))
    except OSError:
        return []


def _undo_folder(archive_root: Path, given: str) -> Path:
    """The dated folder `--undo` names: `2026-12-14_pryor`, with or without
    `set-aside/` before it or a slash after it, or its MANIFEST.md."""
    raw = str(given or '').strip().strip('"\'').replace('\\', '/').rstrip('/')
    if raw.endswith('/' + SET_ASIDE_MANIFEST):
        raw = raw[:-len(SET_ASIDE_MANIFEST) - 1]
    name = raw.rsplit('/', 1)[-1]
    folder = archive_root / SET_ASIDE_DIR / name
    if name and name not in ('.', '..') and folder.is_dir():
        return folder
    there = [f.name for f in _set_aside_folders(archive_root)]
    listed = (' The set-aside folders are: ' + ', '.join(there) + '.') if there else \
        ' Nothing is set aside in this archive.'
    raise _Refused(f'There is no set-aside folder called {given!r}.{listed} `fha set-aside '
                   '--list` shows each with its undo command. Nothing was written.', 'no-folder')


def _safe_rel(rel: object) -> str | None:
    """A manifest path as written, or None when it is not one this tool
    would have written (empty, absolute, or climbing out with `..`)."""
    if not isinstance(rel, str) or not rel.strip():
        return None
    rel = rel.strip().replace('\\', '/')
    if rel.startswith('/') or re.match(r'^[A-Za-z]:', rel) or '..' in rel.split('/'):
        return None
    return rel


def _read_or_none(path: Path) -> str | None:
    try:
        return read_text_exact(path)
    except (OSError, UnicodeDecodeError):
        return None


def _find_block(lines: list[str], block: list[str], start: int = 0) -> list[int]:
    n = len(block)
    return [p for p in range(start, len(lines) - n + 1) if lines[p:p + n] == block]


def _put_lines_back(text: str, runs: list[dict],
                    only: list[dict] | None = None) -> tuple[str, list[dict], list[dict]]:
    """Put each run's `before:` lines back where its `after:` lines are
    (`_line_edits`: a run carries the unchanged line above and below).
    Read in order of `line:`, a run goes back only where its place is
    certain: where the file as the set-aside left it had it (allowing for
    lines he added or took out above, as the runs before it found), or the
    one place in the file its lines read. `only` limits which runs are put
    back (the others still count for where the rest should be). Returns
    (the text, the runs put back, the runs left for a hand fix, each with
    `why`); a run whose `before:` lines already read there, in one place,
    is neither."""
    cur = text.split('\n')
    bare = [_bare(ln) for ln in cur]
    placed: list[tuple[int, int, list[str], dict]] = []
    hand: list[dict] = []
    wanted = None if only is None else {id(r) for r in only}
    shift = drift = low = 0
    for run in sorted(runs, key=lambda r: r['line']):
        after, before = list(run['after']), list(run['before'])
        expected = run['line'] - 1 + shift
        shift += len(after) - len(before)
        if wanted is not None and id(run) not in wanted:
            continue
        hits = _find_block(bare, after, low) if after else []
        at = (expected + drift if expected + drift in hits
              else hits[0] if len(hits) == 1 else None)
        if at is not None:
            placed.append((at, len(after), before, run))
            drift, low = at - expected, at + len(after)
            continue
        found = _find_block(bare, before) if before else []
        if len(found) == 1 and (run.get('section') is None or _same_place(_stretch_place(
                bare, found[0], found[0] + len(before)), run)):
            continue        # already back, where it stood: by hand, or by a run before this one
        hand.append(dict(run, why='uncertain' if hits else 'changed'))
    for at, n, before, _run in reversed(placed):
        crlf = any(cur[i].endswith('\r') for i in range(at, at + n))
        ends = at + n == len(cur)
        cur[at:at + n] = [ln + ('\r' if crlf and not (ends and k == len(before) - 1) else '')
                          for k, ln in enumerate(before)]
    return '\n'.join(cur), [entry[3] for entry in placed], hand


def _part(section: str) -> str:
    """The part of a record a stretch stands in, as the place check reads
    it: the header, the claims block, or the prose (whatever its headings
    say now: he may fix or rename one)."""
    return section if section in ('frontmatter', '## Claims') else 'prose'


def _same_place(where: tuple[str, list[str]], run: dict) -> bool:
    """Do lines put back at `where` (`_stretch_place`) stand where the run's
    lines stood: the same part of the record, touching the same claims?"""
    return _part(where[0]) == _part(run['section']) and where[1] == run['claims']


def _placed_starts(text: str, runs: list[dict], only: list[dict]) -> dict[int, int]:
    """{id(run): the line its `before:` lines start on once put back} for
    the runs `_put_lines_back` puts back."""
    cur = [_bare(ln) for ln in text.split('\n')]
    wanted = {id(r) for r in only}
    out: dict[int, int] = {}
    shift = drift = low = offset = 0
    for run in sorted(runs, key=lambda r: r['line']):
        after, before = list(run['after']), list(run['before'])
        expected = run['line'] - 1 + shift
        shift += len(after) - len(before)
        if id(run) not in wanted:
            continue
        hits = _find_block(cur, after, low) if after else []
        at = (expected + drift if expected + drift in hits
              else hits[0] if len(hits) == 1 else None)
        if at is None:
            continue
        out[id(run)] = at + offset
        offset += len(before) - len(after)
        drift, low = at - expected, at + len(after)
    return out


def _append_claim(text: str, claim_text: str) -> str | None:
    """`claim_text` (a claim as it stood in its block) at the end of the
    text's `## Claims` block, or None when the text has none."""
    lines = text.split('\n')
    block = _find_claims_block(lines)
    if block is None:
        return None
    close = block[1]
    crlf = lines[close].endswith('\r')
    add = claim_text.rstrip('\n').split('\n')
    if close - 1 > block[0] and _bare(lines[close - 1]).strip():
        add.insert(0, '')       # a blank line between it and the claim above
    lines[close:close] = [ln + ('\r' if crlf else '') for ln in add]
    return '\n'.join(lines)


def _id_meant(value) -> str | None:
    """The id a header value is, however it is written (`c-…`,
    `"[[C-…|the page]]"`), or None when it is something else."""
    rid = normalize_id(strip_link_wrapper(_as_ref(value)).strip())
    return rid if is_valid_id(rid) else None


# A link in a line of words, with what a set-aside takes out along with it
# (`_citation_span`): the spaces, brackets and marks beside it, and the `!` of
# an embed.
_LINK_IN_WORDS_RE = re.compile(r'(?:[\s(,;·&–—-]|\band\b)*!?\[\[[^\[\]]*\]\]'
                               r'(?:[\s).,;:!?·&–—-]|\band\b)*')


def _names_a_record(value) -> bool:
    """Is a header value an id, or a link with or without words beside it
    (`source: s-…`, `obtained: "by post, [[grandmas-album]]"`)?"""
    return bool(_id_meant(value) or _LINK_IN_WORDS_RE.search(_as_ref(value)))


def _only_adds(cur, new) -> bool:
    """Does `new` hold everything `cur` does, and add only list entries,
    map keys holding lists, maps or a link to a record, or a link or id
    where `cur` has the plain words the set-aside left for it? What putting
    a set-aside's lines back does to a header or a claim: anything else
    would undo a change he made since. One id written two ways is the same
    entry (taking a claim off a relationship writes the claims left in one
    form)."""
    if isinstance(cur, dict):
        if not isinstance(new, dict):
            return False
        if any(k not in new or not _only_adds(v, new[k]) for k, v in cur.items()):
            return False
        return all(isinstance(v, (list, dict)) or _names_a_record(v)
                   for k, v in new.items() if k not in cur)
    if isinstance(cur, list):
        if not isinstance(new, list):
            return not cur and _names_a_record(new)
        j = 0
        for item in cur:
            while j < len(new) and not _only_adds(item, new[j]):
                j += 1
            if j == len(new):
                return False
            j += 1
        return True
    if cur == new or (_id_meant(cur) and _id_meant(cur) == _id_meant(new)):
        return True
    if not isinstance(cur, str):
        return False
    if _id_meant(cur):      # one of the links `new` holds, or a change of his
        return _id_meant(cur) in {tid for tid, *_ in extract_tokens(_as_ref(new))}
    first, *more = map(re.escape, _LINK_IN_WORDS_RE.split(_as_ref(new)))
    return bool(_id_meant(new)) or (bool(more) and bool(re.fullmatch(
        '.*?'.join([first, *filter(None, more[:-1]), more[-1]]), cur, re.S)))


def _header_of(text: str):
    """A record's frontmatter as YAML reads it: {} with none, None when it
    will not read."""
    lines = [_bare(ln) for ln in text.split('\n')]
    span = frontmatter_fence_span(lines)
    if span is None:
        return {}
    try:
        meta = safe_load_yaml('\n'.join(lines[span[0] + 1:span[1]]))
    except Exception:  # noqa: BLE001 - a header that will not read
        return None
    return meta if isinstance(meta, dict) else ({} if meta is None else None)


_HEADER_KEY_RE = re.compile(r'^([A-Za-z_][\w-]*)\s*:')


def _keys_taken(runs: list[dict]) -> set[str]:
    """The header fields these runs show the set-aside took off whole: a
    `key:` line in what was there before and in no line it left."""
    def keys(lines):
        return {m.group(1) for m in (_HEADER_KEY_RE.match(ln) for ln in lines) if m}
    return set().union(*(keys(r['before']) - keys(r['after']) for r in runs)) if runs else set()


def _restore_problem(now: str, new: str, left: dict[str, dict], live: set[str],
                     taken: set[str] = frozenset()):
    """Why putting lines back into one record, `now` becoming `new`, is not
    safe, or None. Every header field and claim he has now must come
    through with only what the set-aside took off added back (`taken`: the
    header fields it took off whole, such as a DNA test's `tested_person:`,
    which come back when he has not set them since); a claim that comes
    back must read word for word as it left (`left`: id -> the claim as it
    left) and must not be in the archive already. Returns (why, claim id
    or '')."""
    head_now, head_new = _header_of(now), _header_of(new)
    if isinstance(head_now, dict) and isinstance(head_new, dict):
        head_new = {k: v for k, v in head_new.items() if k in head_now or k not in taken}
    if head_now is not None and (head_new is None or not _only_adds(head_now, head_new)):
        return 'his-edit', ''
    claims_now, claims_new = claims_in_text(now), claims_in_text(new)
    if claims_now is None:
        return None
    if claims_new is None:
        return 'claims', ''

    def by_id(claims) -> tuple[dict, list[str]]:
        out, ids = {}, []
        for c in claims:
            if isinstance(c, dict) and c.get('id'):
                cid = normalize_id(str(c['id']))
                ids.append(cid)
                out[cid] = c
        return out, ids
    was, _ids = by_id(claims_now)
    will, ids = by_id(claims_new)
    for cid in ids:
        if ids.count(cid) > 1:
            return 'twice', cid
    for cid, claim in was.items():
        if cid not in will or not _only_adds(claim, will[cid]):
            return 'his-edit', ''
    for cid in will:
        if cid in was:
            continue
        if cid in live:
            return 'claim-back', cid
        if left.get(cid) != will[cid]:
            return 'his-edit', ''
    return None


def _claim_ids(text: str) -> set[str] | None:
    claims = claims_in_text(text)
    if claims is None:
        return None
    return {normalize_id(str(c.get('id'))) for c in claims if isinstance(c, dict) and c.get('id')}


def _holders(archive_root: Path, ids: set[str]) -> dict[str, str]:
    """Which record in people/, sources/ or events/ holds each of `ids` now
    (`id:` lines, claims included, or `aliases:`): the file to name when
    one would be held twice."""
    found: dict[str, str] = {}
    for top in ('people', 'sources', 'events'):
        for dirpath, dirnames, filenames in os.walk(archive_root / top):
            dirnames.sort()
            for name in sorted(filenames):
                if not name.lower().endswith('.md'):
                    continue
                path = Path(dirpath) / name
                for hid in _held_ids(_read_or_none(path) or '') & (ids - found.keys()):
                    found[hid] = _rel(path, archive_root)
    return found


def _undo_plan(archive_root: Path, config: dict, given: str) -> dict:
    """What `--undo` would do, read from the folder's MANIFEST.md and the
    files as they are now. Refused when an original place is taken again,
    when a record is back in the archive under another name, or when the
    manifest does not list the moves."""
    folder = _undo_folder(archive_root, given)
    folder_rel = f'{SET_ASIDE_DIR}/{folder.name}'
    manifest_path = folder / SET_ASIDE_MANIFEST
    data = _read_set_aside_manifest(manifest_path) if manifest_path.is_file() else {}

    def damaged(what: str) -> _Refused:
        return _Refused(f'{folder_rel}/{SET_ASIDE_MANIFEST} has {what}, so it cannot be read '
                        'safely. Put the folder back by hand from its plain words, or restore '
                        'the manifest from your backup. Nothing was written.', 'bad-manifest')
    for key in _MANIFEST_LISTS:
        if data.get(key) is not None and not isinstance(data[key], list):
            raise damaged(f'a `{key}:` that is not a list')
    raw_moves = data.get('moves')
    if not raw_moves:
        why = ('has no MANIFEST.md' if not manifest_path.is_file() else
               'has a MANIFEST.md that does not list its moves (it was not written by '
               '`fha set-aside --apply`, or it was changed by hand)')
        by_hand = ' PUT-BACK-BY-HAND.md in it says what is left to do.' \
            if (folder / _BY_HAND_NOTE).is_file() else ''
        raise _Refused(f'{folder_rel}/ {why}, so the tool cannot put it back.{by_hand} Each '
                       'record in it keeps the path it had under the folder: move it back '
                       'there by hand, then delete the folder. Nothing was written.',
                       'no-manifest')
    if is_working_copy(archive_root):
        raise _Refused('This is a working copy (it holds no photos or documents), so the files '
                       'of a set-aside cannot move back here. Run it in the full archive. '
                       'Nothing was written.', 'working-copy')

    # Every move checked before anything is looked at on disk: a record
    # went to `set-aside/{folder}/` under the path it had, a document file
    # to `documents/_set-aside/{folder}/` under its path in the root.
    checked = []
    for m in raw_moves:
        if not isinstance(m, dict):
            raise damaged('a move that is not a from/to pair')
        kind = str(m.get('kind') or '')
        old, new = _safe_rel(m.get('from')), _safe_rel(m.get('to'))
        if not old or not new:
            raise damaged(f'a move with a path this tool would not write ({m!r})')
        head, _sep, rest = old.partition('/')
        if kind == 'document':
            if head != 'documents' or not rest or rest.split('/')[0] == DOCUMENTS_SET_ASIDE_DIR \
                    or new != f'documents/{DOCUMENTS_SET_ASIDE_DIR}/{folder.name}/{rest}':
                raise damaged(f'a document move that is not into its own set-aside folder '
                              f'({old} to {new})')
        elif kind in _UNDO_RECORD_KINDS + ('research',):
            if head not in ('people', 'sources', 'events') or new != f'{folder_rel}/{old}':
                raise damaged(f'a record move that is not into the folder itself '
                              f'({old} to {new})')
        else:
            raise damaged(f'a move of a kind this tool does not write ({kind!r})')
        checked.append((kind, old, new))

    documents_root = resolve_path('documents', config, archive_root)
    documents = [(old, new) for kind, old, new in checked if kind == 'document']
    if documents and not documents_root.is_dir():
        # A drive not connected. Files missing from a root that is there
        # are said one by one below, and the records still come back.
        raise _Refused(f'The documents folder ({documents_root}) is not there, so the document '
                       'files set aside cannot move back. Connect the drive it is on, then run '
                       'the same command again. Nothing was written.', 'documents-root')

    moves, back, taken, notes, elsewhere = [], [], [], [], []
    held_twice: list[tuple[str, str]] = []    # (id, set-aside file holding it)
    live = live_record_ids(archive_root)
    for kind, old, new in checked:
        if kind == 'document':
            src = resolve_path(new, config, archive_root)
            dest = resolve_path(old, config, archive_root)
        else:
            src, dest = archive_root / new, archive_root / old
        here, there = src.exists(), dest.exists()
        if here and there:
            taken.append((old, new))
        elif here:
            parsed = parse_filename(dest)
            rid = normalize_id(parsed['id_str']) if parsed and parsed.get('id_str') else ''
            if kind in _UNDO_RECORD_KINDS and rid and rid in live:
                elsewhere.append((rid, old))
            elif kind in _UNDO_RECORD_KINDS:
                inside = _held_ids(_read_or_none(src) or '') - {rid}
                held_twice += [(hid, new) for hid in sorted(inside & live)]
            moves.append({'kind': kind, 'from': new, 'to': old, 'src': src, 'dest': dest})
        elif there:
            back.append(old)
        else:
            where = (f'documents/{DOCUMENTS_SET_ASIDE_DIR}/{folder.name}' if kind == 'document'
                     else folder_rel)
            notes.append(f'not found in {where}/ or at its old place, so nothing moved back: '
                         f'{old}')
    if taken:
        raise _Refused(
            'Not put back: ' + ('this place is' if len(taken) == 1 else 'these places are')
            + ' taken again, so the set-aside copy cannot go back to it: '
            + '; '.join(f'{old} (the set-aside copy is {new})' for old, new in taken)
            + '. Move the file that is there now out of the way, or, if it is the same record '
              'put back by hand, delete the set-aside copy; then run the same command again. '
              'Nothing was written.', 'path-taken')
    if held_twice:
        holders = _holders(archive_root, {hid for hid, _new in held_twice})
        raise _Refused(
            'Not put back: ' + '; '.join(
                f'{fmt_id_display(hid)} is in {new} and in '
                f'{holders.get(hid, "another record")} now'
                for hid, new in held_twice)
            + '. Putting the set-aside record back would make two with one id. Keep it in only '
              'one of the two files (it may be a claim you copied out by hand), then run the '
              'same command again. Nothing was written.', 'id-twice')
    if elsewhere:
        raise _Refused(
            'Not put back: ' + '; '.join(
                f'{fmt_id_display(rid)} ({old}) is in the archive again under another file name'
                for rid, old in elsewhere)
            + '. Putting the set-aside copy back too would make two records with one id. '
              '`fha find <id>` shows where it is now: keep one of the two, delete the set-aside '
              'copy if that one is it, then run the same command again. Nothing was written.',
            'back-elsewhere')
    where_now: dict[str, str] = {}

    def now_at(rel: str) -> str:
        """Where a record the set-aside changed stands now: its own place, or
        the one with its code when it was moved since (`fha source set --type`
        moves a record to its new type's folder)."""
        if rel not in where_now:
            where_now[rel] = rel
            parsed = parse_filename(Path(rel)) or {}
            find = {'people': find_person_record_path, 'sources': find_source_record_path,
                    'events': find_event_record_path}.get(rel.split('/')[0])
            if (find and parsed.get('id_str') and not parsed.get('is_companion')
                    and not (archive_root / rel).is_file()):
                found = find(archive_root, parsed['id_str'])
                where_now[rel] = _rel(found, archive_root) if found else rel
        return where_now[rel]
    # The lines of the records that stay, put back run by run.
    runs_by_file: dict[str, list[dict]] = collections.defaultdict(list)
    for run in data.get('edits') or ():
        rel = _safe_rel(run.get('file')) if isinstance(run, dict) else None
        if not rel or not isinstance(run.get('line'), int) \
                or not isinstance(run.get('before'), list) \
                or not isinstance(run.get('after'), list):
            raise damaged('a changed-lines entry without its file, line, before and after')
        if rel.split('/')[0] not in _RECORD_DIRS:
            raise damaged(f'a changed-lines entry for a file outside the record folders ({rel})')
        rel = now_at(rel)
        entry = {'file': rel, 'line': run['line'],
                 'before': [str(x) for x in run['before']],
                 'after': [str(x) for x in run['after']]}
        if 'section' in run or 'claims' in run:
            if not isinstance(run.get('section'), str) or not isinstance(run.get('claims'), list):
                raise damaged('a changed-lines entry whose section or claims cannot be read')
            entry.update(section=run['section'],
                         claims=sorted(normalize_id(str(c)) for c in run['claims']))
        runs_by_file[rel].append(entry)
    # The claims that left, as they read when they left.
    left_claims: dict[str, dict] = {}
    for c in data.get('claims') or ():
        if isinstance(c, dict) and c.get('id') and isinstance(c.get('text'), str):
            try:
                parsed = safe_load_yaml(c['text'])
            except Exception:  # noqa: BLE001 - a hand-damaged entry: never matched
                parsed = None
            if isinstance(parsed, list) and len(parsed) == 1 and isinstance(parsed[0], dict):
                left_claims[normalize_id(str(c['id']))] = parsed[0]
    texts: dict[str, str] = {}
    now: dict[str, str] = {}
    lines_back, hand = [], []
    for rel, runs in sorted(runs_by_file.items()):
        text = _read_or_none(archive_root / rel)
        if text is None:
            hand += [dict(r, why='gone') for r in runs]
            continue
        # Run by run, each kept only while the record still reads as he
        # left it with every run kept so far put back (`_restore_problem`).
        kept: list[dict] = []
        new = text
        for run in sorted(runs, key=lambda r: r['line']):
            trial, put, left = _put_lines_back(text, runs, kept + [run])
            if left:
                hand += left
                continue
            if not put:
                continue            # already back
            problem = None
            if run.get('section') is not None:
                at = _placed_starts(text, runs, kept + [run]).get(id(run))
                where = _stretch_place(trial.split('\n'), at, at + len(run['before'])) \
                    if at is not None else None
                if where is None or _part(where[0]) != _part(run['section']):
                    problem = ('other-part', '')
                elif where[1] != run['claims']:
                    problem = (('elsewhere', ', '.join(run['claims'])) if run['claims']
                               else ('other-claim', ', '.join(where[1])))
            problem = problem or _restore_problem(text, trial, left_claims, live,
                                                  _keys_taken(kept + [run]))
            if problem:
                hand.append(dict(run, why=problem[0], claim_back=problem[1]))
                continue
            kept.append(run)
            new = trial
        now[rel], texts[rel] = text, new
        lines_back += [{'file': rel, 'line': r['line']} for r in sorted(kept, key=lambda r: r['line'])]

    # The claims that left: back through their lines above, else at the
    # end of their source's `## Claims`.
    claims_back, claims_appended = [], []
    for c in data.get('claims') or ():
        if not isinstance(c, dict) or not c.get('id') or not c.get('text'):
            continue
        cid = normalize_id(str(c['id']))
        rel = _safe_rel(c.get('file'))
        if not rel:
            continue
        if rel.split('/')[0] != 'sources':
            raise damaged(f'a claim whose record is outside sources/ ({rel})')
        rel = now_at(rel)
        if rel not in texts:
            text = _read_or_none(archive_root / rel)
            if text is None:
                hand.append({'file': rel, 'line': 0, 'before': str(c['text']).split('\n'),
                             'after': [], 'why': 'claim-gone', 'claim': cid})
                continue
            now[rel] = texts[rel] = text
        if cid in (_claim_ids(texts[rel]) or set()):
            if cid not in (_claim_ids(now[rel]) or set()):
                claims_back.append({'id': cid, 'file': rel})
            continue
        if cid in live or any(cid in (_claim_ids(text) or set()) for text in texts.values()):
            notes.append(f'claim {fmt_id_display(cid)} is in another record again, so it was '
                         f'not put back into {rel}')
            continue
        added = _append_claim(texts[rel], str(c['text']))
        if added is None or cid not in (_claim_ids(added) or set()):
            hand.append({'file': rel, 'line': 0, 'before': str(c['text']).split('\n'),
                         'after': [], 'why': 'claim', 'claim': cid})
            continue
        texts[rel] = added
        claims_back.append({'id': cid, 'file': rel})
        claims_appended.append({'id': cid, 'file': rel})

    edited = [{'path': archive_root / rel, 'rel': rel, 'before': now[rel], 'after': texts[rel]}
              for rel in sorted(texts) if texts[rel] != now[rel]]
    records = [r for r in data.get('records') or () if isinstance(r, dict) and r.get('id')]
    views_people = sorted({normalize_id(p['id_str']) for p in
                           (parse_filename(Path(v)) for v in data.get('deleted_views') or ()
                            if isinstance(v, str))
                           if p and p.get('id_str')})
    day = re.match(r'^(\d{4}-\d{2}-\d{2})', folder.name)
    views_naming = data.get('generated_views')
    return {
        'folder_path': folder, 'folder': folder_rel, 'name': folder.name,
        'date': str(data.get('date') or (day.group(1) if day else '')),
        'reason': str(data.get('reason') or ''),
        'records': [{'id': normalize_id(str(r['id'])), 'name': str(r.get('name') or ''),
                     'path': str(r.get('path') or '')} for r in records],
        'moves': moves, 'already_back': back, 'notes': notes,
        'lines_back': lines_back, 'claims_back': claims_back,
        'claims_appended': claims_appended, 'hand': hand, 'edited': edited,
        'views_people': views_people, 'documents_root': documents_root,
        'alone': data.get('alone') is True,
        'photos_held': bool(data.get('photos_held')),
        'generated_views': [v for v in views_naming if isinstance(v, str)]
                           if isinstance(views_naming, list) else [],
    }


def _hand_fix_copy(rel: str, runs: list[dict]) -> str:
    """put-back-by-hand/{file}.txt after an undo: each run left for him,
    the lines as they were before the set-aside and as it left them."""
    out = [f'{rel}: lines the set-aside changed and that were changed again since, so '
           '`fha set-aside --undo` left them as you have them. Below, each one as it was '
           'before the set-aside, then as the set-aside left it (what to look for in the '
           'file). Copy back what you want.', '']
    for run in runs:
        if run.get('claim'):
            out += [f'----- claim {run["claim"]}, as it stood in the ## Claims block -----',
                    *run['before'], '']
            continue
        out += [f'----- near line {run["line"]}, as it was before the set-aside -----',
                *run['before'], '----- as the set-aside left it -----', *run['after'], '']
    return '\n'.join(out)


_HAND_WHY = {
    'changed': 'they were changed after the set-aside',
    'uncertain': 'the same lines read in more than one place, so where they go is not certain',
    'his-edit': 'putting them back would undo a change you made since',
    'claims': 'putting them back would leave its claims unreadable',
}


def _hand_why(run: dict) -> str:
    cid = fmt_id_display(run.get('claim_back') or '')
    if run['why'] == 'twice':
        return f'claim {cid} is already back in this record'
    if run['why'] == 'claim-back':
        return f'claim {cid} is already back, in another record'
    if run['why'] == 'elsewhere':
        return (f'they belong to claim {run["claim_back"]}, which is not where they would go '
                'now (it was deleted or moved)')
    if run['why'] == 'other-claim':
        return (f'they would land in claim {run["claim_back"]}, and they belonged to no claim '
                'before')
    if run['why'] == 'other-part':
        return ('where their lines read now is a different part of the record (its header, '
                'its claims or its text) from the one they came from')
    return _HAND_WHY.get(run['why'], 'they were changed after the set-aside')


def _hand_fix_line(run: dict, copy: str) -> str:
    if run.get('claim'):
        where = ('the record is not there any more' if run['why'] == 'claim-gone'
                 else 'its ## Claims block could not be found')
        return (f'Claim {fmt_id_display(run["claim"])} of {run["file"]} was not put back '
                f'({where}). It is in {copy}, word for word.')
    if run['why'] == 'gone':
        return (f'{run["file"]} is not there any more, so its lines near line {run["line"]} '
                f'were not put back. They are in {copy}.')
    return (f'{run["file"]} near line {run["line"]}: not put back, because {_hand_why(run)}. '
            f'The lines as they were are in {copy}: compare and copy back what you want.')


def _undo_note(plan: dict, copies: dict[str, str]) -> str:
    lines = [f"# Put back by hand: {plan['folder']}", '',
             f'`fha set-aside --undo` put this set-aside back on {humanize_edtf(_today())}: '
             'every record and document file it could is back in its place. What is listed '
             'here was left for you, and nothing of yours was overwritten.', '']
    lines += [f'- {_hand_fix_line(run, copies[run["file"]])}' for run in plan['hand']]
    lines += [f'- {note[0].upper()}{note[1:]}.' for note in plan['notes']]
    hand_files = {r['file'] for r in plan['hand']}
    lines += [f"- Claim {fmt_id_display(c['id'])} was put back at the end of the ## Claims "
              f"block of {c['file']}, because the lines it stood among were changed."
              for c in plan['claims_appended'] if c['file'] in hand_files]
    lines += ['', f"When you have copied back what you want, delete this folder "
              f"({plan['folder']}/)."
              + (' Until then the photos and scans listed in its MANIFEST.md stay off the shared site.'
                 if plan['photos_held'] else '')]
    return '\n'.join(lines) + '\n'


def _is_link(path: Path) -> bool:
    """A symlink or a Windows junction: never followed, never removed."""
    check = getattr(path, 'is_junction', None)
    try:
        return path.is_symlink() or bool(check and check())
    except OSError:
        return True


def _prune_empty(top: Path) -> bool:
    """Remove `top` and the folders under it that are empty, deepest
    first. A link or junction is never gone into or removed, so a folder
    holding one stays. True when `top` is gone (or was never there)."""
    if not os.path.lexists(top):
        return True
    if _is_link(top) or not top.is_dir():
        return False
    try:
        entries = list(os.scandir(top))
    except OSError:
        return False
    for entry in entries:
        path = Path(entry.path)
        if not _is_link(path) and entry.is_dir(follow_symlinks=False):
            _prune_empty(path)
    try:
        top.rmdir()
    except OSError:
        return False
    return True


def run_undo(archive_root: Path, fha_config: dict, folder: str, *,
             apply: bool = False) -> Result:
    """Put a set-aside back (`fha set-aside --undo FOLDER`): the plan by
    default, nothing written; with `apply` it is carried out
    (`data['status']` 'undone')."""
    archive_root = Path(archive_root)
    result = Result(data={'status': 'undo-plan'})
    try:
        journals = _unfinished(archive_root)
        if journals:
            raise _unfinished_refusal(archive_root, journals)
        plan = _undo_plan(archive_root, fha_config, folder)
    except _Refused as e:
        return result_fail(result, e.status, e.message)
    result.data.update({
        'folder': plan['folder'], 'name': plan['name'], 'date': plan['date'],
        'reason': plan['reason'], 'records': plan['records'],
        'moves': [{'kind': m['kind'], 'from': m['from'], 'to': m['to']} for m in plan['moves']],
        'already_back': plan['already_back'], 'notes': plan['notes'],
        'lines_back': plan['lines_back'], 'claims_back': plan['claims_back'],
        'hand': [dict(r) for r in plan['hand']],
        'views_people': plan['views_people'], 'photos_held': plan['photos_held'],
        'alone': plan['alone'], 'generated_views': plan['generated_views'],
    })
    if apply:
        return _undo_apply(archive_root, result, plan)
    return result


def _undo_apply(archive_root: Path, result: Result, plan: dict) -> Result:
    folder: Path = plan['folder_path']
    folder_rel = plan['folder']
    edited, moves = plan['edited'], plan['moves']
    # What is left for him, written as the undo's last step while the
    # journal still stands: if it will not write, the undo is put back
    # whole (by `--resume-undo` too) rather than left done with no note.
    left = bool(plan['hand'] or plan['notes'])
    hand_writes: list[tuple[Path, str]] = []
    if left:
        copies: dict[str, str] = {}
        runs_of: dict[str, list[dict]] = collections.defaultdict(list)
        for run in plan['hand']:
            runs_of[run['file']].append(run)
        for rel, runs in runs_of.items():
            copy = folder / _BY_HAND_DIR / (rel + '.txt')
            hand_writes.append((copy, _hand_fix_copy(rel, runs)))
            copies[rel] = _rel(copy, archive_root)
        hand_writes.append((folder / _BY_HAND_NOTE, _undo_note(plan, copies)))
    made: list[str] = []
    for target in [m['dest'].parent for m in moves] + [p.parent for p, _t in hand_writes]:
        probe = target
        while not probe.exists() and probe != probe.parent:
            if str(probe) not in made:
                made.append(str(probe))
            probe = probe.parent
    journal = {
        'kind': 'undo',
        'what': (f'fha set-aside --undo {plan["name"]} --apply started and did not finish. Run '
                 f'`{fha_launcher()} set-aside --resume-undo` to leave {folder_rel}/ set aside '
                 'as it was before the undo started. By hand: write each `edits:` entry\'s '
                 '`before` text back over its file, and move each file under `moves:` from its '
                 '`dest` back to its `src`.'),
        'command': f'{fha_launcher()} set-aside --undo {plan["name"]} --apply',
        'folder': folder_rel,
        'started': _today(),
        'edits': [{'file': e['rel'], 'path': str(e['path']), 'before': e['before'],
                   'after': e['after']} for e in edited],
        'moves': [{'kind': m['kind'], 'from': m['from'], 'to': m['to'],
                   'src': str(m['src']), 'dest': str(m['dest'])} for m in moves],
        'views': [], 'emptied_folders': [], 'made_folders': made, 'claims_left': [],
        'hand_files': [{'path': str(path), 'before': _read_or_none(path)}
                       for path, _text in hand_writes],
    }

    def write_hand_fixes() -> None:
        _log_step(folder / _STEPS_FILE, 'hand')
        for path, text in hand_writes:
            path.parent.mkdir(parents=True, exist_ok=True)
            write_text_exact_atomic(path, text)

    failed = _carry_out(journal, folder / SET_ASIDE_JOURNAL, edited, moves,
                        write_hand_fixes if left else (lambda: None), 'the undo')
    if failed:
        return failed(result)

    # Done: the journal is gone. Tidy the folders away, or keep the folder
    # with a note when anything was left for him.
    if not left:
        for name in (SET_ASIDE_MANIFEST, _BY_HAND_NOTE):
            with contextlib.suppress(OSError):
                (folder / name).unlink(missing_ok=True)
        _prune_empty(folder)
        if not _set_aside_folders(archive_root):
            _prune_empty(archive_root / SET_ASIDE_DIR)
    documents_folder = plan['documents_root'] / DOCUMENTS_SET_ASIDE_DIR
    documents_gone = _prune_empty(documents_folder / plan['name'])
    if not _is_link(documents_folder):
        with contextlib.suppress(OSError):
            documents_folder.rmdir()        # only when empty

    data = result.data
    data['status'] = 'undone'
    data['kept'] = left
    data['left_in_place'] = [rel for rel, gone in (
        (folder_rel, left or not os.path.lexists(folder)),
        (f'documents/{DOCUMENTS_SET_ASIDE_DIR}/{plan["name"]}', documents_gone)) if not gone]
    for e in edited:
        result.note_changed(e['path'])
    for m in moves:
        if m['kind'] != 'document':
            result.note_changed(m['dest'])
    ids = [r['id'] for r in plan['records']] + [c['id'] for c in plan['claims_back']]
    data['site_folders'] = _note_site_pages(archive_root, ids, reason='put-back')
    result.add('info', 'Next: run `fha index` so search, lint and the workbench see it.',
               next_step='fha index')
    return result


def run_list(archive_root: Path) -> Result:
    """Every set-aside folder (`fha set-aside --list`): its day, why, who,
    how many records, and the command that puts it back."""
    archive_root = Path(archive_root)
    result = Result(data={'status': 'list', 'folders': []})
    journals = _unfinished(archive_root)
    if journals:
        return result_fail(result, 'unfinished',
                           _unfinished_refusal(archive_root, journals).message)
    for folder in _set_aside_folders(archive_root):
        manifest = folder / SET_ASIDE_MANIFEST
        data = _read_set_aside_manifest(manifest) if manifest.is_file() else {}
        day = re.match(r'^(\d{4}-\d{2}-\d{2})', folder.name)
        damaged = [key for key in _MANIFEST_LISTS
                   if data.get(key) is not None and not isinstance(data[key], list)]
        if damaged:
            data = {'date': data.get('date')}
        records = [r for r in data.get('records') or () if isinstance(r, dict) and r.get('id')]
        kinds = collections.Counter(id_type_of(normalize_id(str(r['id']))) for r in records)
        moves = [mv for mv in data.get('moves') or () if isinstance(mv, dict)]
        in_folder = sum(1 for mv in moves if mv.get('kind') != 'document'
                        and _safe_rel(mv.get('to')) and (archive_root / mv['to']).exists())
        result.data['folders'].append({
            'folder': f'{SET_ASIDE_DIR}/{folder.name}', 'name': folder.name,
            'date': str(data.get('date') or (day.group(1) if day else '')),
            'reason': str(data.get('reason') or ''),
            'people': [str(r.get('name') or r['id']) for r in records
                       if id_type_of(normalize_id(str(r['id']))) == 'P'],
            'titles': [str(r.get('name') or r['id']) for r in records
                       if id_type_of(normalize_id(str(r['id']))) != 'P'],
            'records': len(records),
            'counts': {'people': kinds.get('P', 0), 'sources': kinds.get('S', 0),
                       'events': kinds.get('E', 0)},
            'has_manifest': manifest.is_file(),
            'damaged': damaged,
            'can_undo': bool(moves),
            'records_in_folder': in_folder,
            'by_hand_note': (f'{SET_ASIDE_DIR}/{folder.name}/{_BY_HAND_NOTE}'
                             if (folder / _BY_HAND_NOTE).is_file() else None),
            'undo': f'{fha_launcher()} set-aside --undo {folder.name}',
        })
    return result


def _count_words(counts: dict) -> str:
    parts = []
    for key, one, many in (('people', 'person', 'people'), ('sources', 'source', 'sources'),
                           ('events', 'event', 'events')):
        n = counts.get(key, 0)
        if n:
            parts.append(f'{n} {one if n == 1 else many}')
    return ', '.join(parts)


def _print_list(data: dict) -> None:
    folders = data['folders']
    if not folders:
        print('Nothing is set aside in this archive.')
        return
    out = [f'Set aside ({len(folders)}):']
    for f in folders:
        when = humanize_edtf(f['date']) if f['date'] else 'no date'
        out.append(f"  {f['folder']}/, {when}")
        if f['by_hand_note'] and not f['records_in_folder']:
            out.append(f"    Put back, with some lines left for you: {f['by_hand_note']} lists "
                       'them. Delete the folder when you have copied back what you want.')
            continue
        if not f['has_manifest']:
            out.append('    It has no MANIFEST.md saying why or what went: move its records '
                       'back by hand (each keeps the path it had under the folder).')
            continue
        if f.get('damaged'):
            out.append('    Its MANIFEST.md could not be read (' + _join(
                f'`{key}:` is not a list' for key in f['damaged']) + '): put it back by hand '
                '(each record keeps the path it had under the folder), or restore the '
                'manifest from your backup.')
            continue
        if f['reason']:
            out.append(f"    Why: {f['reason']}")
        who = f['people'] or f['titles']
        if who:
            shown = ', '.join(who[:6]) + (f' and {len(who) - 6} more' if len(who) > 6 else '')
            out.append(f"    {'Who' if f['people'] else 'What'}: {shown}")
        words = _count_words(f['counts'])
        out.append(f"    {f['records']} record{'s' if f['records'] != 1 else ''}"
                   + (f': {words}' if words else ''))
        if f['can_undo']:
            out.append(f"    To put it back: {f['undo']}")
        else:
            out.append('    Its MANIFEST.md does not list the moves, so it is put back by hand.')
    print('\n'.join(out))


def _hand_line_short(run: dict) -> str:
    if run.get('claim'):
        return (f"claim {fmt_id_display(run['claim'])} of {run['file']}: "
                + ('the record is not there' if run['why'] == 'claim-gone'
                   else 'its ## Claims block was not found'))
    why = ('the file is not there' if run['why'] == 'gone'
           else 'changed since the set-aside' if run['why'] == 'changed' else _hand_why(run))
    return f"{run['file']} near line {run['line']}: {why}"


def _print_undo(data: dict) -> None:
    done = data.get('status') == 'undone'
    when = f", set aside on {humanize_edtf(data['date'])}" if data.get('date') else ''
    out = [f"Put back from {data['folder']}/{when}:" if done else
           f"Plan (nothing is written yet). Putting back {data['folder']}/{when}:"]
    if data['reason']:
        out.append(f"  Why it was set aside: {data['reason']}")
    records = [m for m in data['moves'] if m['kind'] != 'document']
    documents = [m for m in data['moves'] if m['kind'] == 'document']
    if records:
        out.append(f'  Records moving back ({len(records)}):')
        out += [f"    {m['from']} -> {m['to']}" for m in records]
    if documents:
        out.append(f'  Document files moving back ({len(documents)}):')
        out += [f"    {m['from']} -> {m['to']}" for m in documents]
    if data['already_back']:
        out.append(f"  Already back in their places ({len(data['already_back'])}): "
                   + _join(data['already_back']))
    if data['lines_back']:
        n = len(data['lines_back'])
        files = len({e['file'] for e in data['lines_back']})
        out.append(f"  Lines put back in records that stay ({n} place{'s' if n != 1 else ''} "
                   f"in {files} file{'s' if files != 1 else ''}):")
        out += [f"    {e['file']} line {e['line']}" for e in data['lines_back']]
    if data['claims_back']:
        out.append(f"  Claims back in their records ({len(data['claims_back'])}): "
                   + _join(f"{fmt_id_display(c['id'])} in {c['file']}"
                           for c in data['claims_back']))
    if data['hand']:
        out.append(f"  Left for you to put back by hand, never overwritten "
                   f"({len(data['hand'])}):")
        out += [f'    {_hand_line_short(run)}' for run in data['hand']]
    for note in data['notes']:
        out.append(f'  {note[0].upper()}{note[1:]}.')
    if data['views_people']:
        out.append('  Their generated views were deleted when they were set aside: `'
                   f"{fha_launcher()} views refresh --around {' '.join(data['views_people'])} "
                   '--degrees 0` makes them again.')
    refresh = _refresh_command(data.get('generated_views') or [])
    if refresh:
        out.append(f'  The generated pages that named it show it again once you run `{refresh}`.')
    if not done:
        if data['hand'] or data['notes']:
            out.append(f"  {data['folder']}/ will be kept, with {_BY_HAND_NOTE} saying what is "
                       'left for you and the lines as they were.')
        out.append('Run the same command with --apply to do it. Nothing was written.')
    else:
        if data.get('kept'):
            out.append(f"Done. {data['folder']}/ is kept, with {_BY_HAND_NOTE} listing what is "
                       'left for you to put back by hand.')
        elif data.get('left_in_place'):
            out.append('Done. Everything is back in its place. '
                       + _join(f'{rel}/' for rel in data['left_in_place'])
                       + (' are left in place, because something that is not part of the '
                          'set-aside is still in each: look inside, and delete them when you '
                          'are sure.' if len(data['left_in_place']) > 1 else
                          ' is left in place, because something that is not part of the '
                          'set-aside is still in it: look inside, and delete it when you are '
                          'sure.'))
        else:
            out.append(f"Done. {data['folder']}/ and its documents folder are removed.")
        if data.get('photos_held'):
            out.append('Run `fha photoindex` before the next `fha site`: until then the photo catalog '
                       'does not say which photos show the people put back.')
        if data.get('site_folders'):
            back = 'shows it again' if data.get('alone') else 'brings their pages back'
            out.append(f'The family site {back} at its next build (`fha site`); a full build '
                       '(`fha site --full`) is due before you share it.')
    print('\n'.join(out))


# ── Interface ────────────────────────────────────────────────────────────────

def _join(items: list[str]) -> str:
    return ', '.join(items)


# More people than this and the whole refresh is the shorter thing to type.
_REFRESH_PEOPLE = 12


def _refresh_command(files: list[str]) -> str | None:
    """The command that writes these generated views (or files with a
    generated part) again: the people whose files they are and their close
    family, or every view when one is not a person's or there are many."""
    if not files:
        return None
    parsed = [parse_filename(Path(rel)) if rel.startswith('people/') else None for rel in files]
    people = list(dict.fromkeys(fmt_id_display(p['id_str']) for p in parsed
                                if p and p.get('id_type') == 'P'))
    around = '' if len(people) > _REFRESH_PEOPLE or not all(parsed) else \
        f" --around {' '.join(people)}"
    return f'{fha_launcher()} views refresh{around}'


def _change_lines(data: dict, label) -> list[tuple[str, str, int | None, str]]:
    """Each change to what stays as (kind, file, line, the change in words),
    kind by kind."""
    out: list[tuple[str, str, int | None, str]] = []
    for e in data['event_edits']:
        what = fmt_id_display(e['id']) if id_type_of(e['id']) == 'C' else label(e['id'])
        out.append(('event', e['path'], e['line'], f"{e['field']}: {what}"))
    for e in data['relationship_edits']:
        loses = []
        if e['claims']:
            loses.append(f"the claim{'s' if len(e['claims']) > 1 else ''} "
                         + _join(fmt_id_display(c) for c in e['claims']))
        if e['source']:
            loses.append(f"its source {label(e['source'])}")
        what = 'taken off' if e['names_them'] else f'loses {_and(loses)}'
        if e['bare']:
            what += ', which leaves no record behind it'
            if e['to']:
                what += (f" (`{fha_launcher()} person relate {fmt_id_display(e['person'])} "
                         f"--remove {fmt_id_display(e['to'])}` takes the tie away too)")
        out.append(('relationship', e['path'], e['line'],
                    f"{label(e['person'])} to {label(e['to']) if e['to'] else 'someone'}"
                    f"{' (a guess)' if e['guess'] else ''}, {what}"))
    for e in data['claim_link_edits']:
        whose = f"claim {fmt_id_display(e['claim'])}" if e['claim'] else label(e['source'])
        out.append(('claim-link', e['path'], e['line'],
                    f"{whose} {e['field']}: loses {_join(fmt_id_display(c) for c in e['ids'])}"))
    for e in data['field_edits']:
        field = 'original: obtained' if e['field'] == 'original' else e['field']
        what = f"{e['photo']}, a photo of {label(e['id'])}" if e['photo'] else label(e['id'])
        what += (f" becomes {e['to']}, which {label(e['kept_by'])} lists too" if e['to'] else
                 ', taken off')
        out.append(('field', e['path'], e['line'], f'{field}: {what}'))
    for e in data['list_edits']:
        plain = e['kind'] == 'value' and id_type_of(e['id']) != 'C'
        what = 'becomes the plain name' if plain else 'taken off'
        out.append(('list', e['path'], e['line'], f"{e['field']}: {label(e['id'])}, {what}"))
    for link in data['links']:
        written = re.search(r'!?\[\[.*?\]\]|\[[^\[\]]*\]', link['link']).group()
        n = link.get('records_left')
        words = {'name': f"{written} -> {link['plain']}",
                 'picture': f'the picture {written} is taken out'
                            + (', with its caption' if link.get('caption') else ''),
                 'citation': f'{written} is taken out',
                 'words': f'{written} becomes plain words',
                 'title': f'{written} becomes its title'}[link['kind']]
        if link.get('sentence') and link['kind'] != 'picture':
            words += (f" {'of' if link['kind'] == 'citation' else 'in'} \"{link['sentence']}\", which then has "
                      f"{n or 'no'} record{'' if n == 1 or not n else 's'} behind it")
        out.append(('link', link['path'], link['line'], words))
    return out


# Where in the archive a mention stands, in the order the plan of a record
# that goes alone lists them.
_MENTION_PLACES = ('Life stories', 'Portraits', 'Relationships', 'Events', 'Place pages',
                   'Proofs', 'Other records', 'Stories', 'Questions, research and notes')


def _mention_place(kind: str, path: str) -> str:
    top = path.split('/', 1)[0]
    if top == 'people':
        if (parse_filename(Path(path)) or {}).get('is_companion'):
            return 'Questions, research and notes'
        return {'relationship': 'Relationships', 'field': 'Portraits'}.get(kind, 'Life stories')
    if path.startswith('sources/proofs/'):
        return 'Proofs'
    if path.startswith(f'{NARRATIVES_REL}/'):
        return 'Stories'
    return {'events': 'Events', 'places': 'Place pages', 'sources': 'Other records'}.get(
        top, 'Questions, research and notes')


def _parent_word(nature: str) -> str:
    """'parent', 'step-parent', 'adoptive parent': the site's word for it,
    else the word he wrote before "parent"."""
    word = _family_word('parent', '', nature)
    return f'{nature} parent' if nature and word == 'parent' else word


def _tie_words(tie: dict, label) -> str:
    """One tie of the family tree, read from the row `fha index` keeps."""
    a, b = label(tie['person']), label(tie['other'])
    parent = _parent_word(tie['nature'])
    parent = f"{'an' if parent[0] in 'aeiou' else 'a'} {parent}"
    return {'parent': f'{b} is {parent} of {a}', 'spouse': f'{a} and {b}, married',
            'employee': f'{a} worked for {b}', 'enslaved-by': f'{a} was enslaved by {b}',
            }.get(tie['rel'], f"{a} and {b}, {tie['rel']}s")


def _alone_lines(data: dict, label) -> list[str]:
    """The plan of records that go alone: who stays, what the pages and the
    tree lose, and every mention of them in what stays, by where it stands."""
    applied = data.get('status') == 'applied'
    one = len(data['sources_going']) == 1
    it, they_name = ('it', 'it names') if one else ('them', 'they name')
    out = []
    for s in data['sources_going']:
        n = s['claims']
        held = f'the {n} claims in it' if n > 1 else 'the claim in it' if n else 'no claims in it'
        out.append(f"  {label(s['id'])}, with {held}")
    for both in data['listed_too'] if not applied else ():
        n, photos = len(both['files']), [f.startswith('photos/') for f in both['files']]
        kind = 'photo' if all(photos) else 'file' if any(photos) else 'document'
        merge = f"source merge {fmt_id_display(both['source'])} {fmt_id_display(both['going'])}"
        out.append(f"  {label(both['source'])} lists the same "
                   + (kind if n == 1 else f'{n} {kind}s')
                   + ('.' if one else f" as {label(both['going'])}.")
                   + (f' If the two are records of one thing, `{fha_launcher()} {merge}` joins '
                      'them and keeps every link and caption.' if both['merge'] else ''))

    def said(claim: dict, beside: dict | None = None, words: bool = True) -> str:
        """A record's date, place and words, and which of them it leaves out
        that the fact it stands beside gives ("about 1849, no place")."""
        when = humanize_edtf(claim['date']) if claim['date'] else \
            'no date' if beside and beside['date'] else ''
        where = claim['place'] or ('no place' if beside and beside['place'] else '')
        value = f'"{claim["value"]}"' if words and claim['value'] else ''
        return ', '.join(w for w in (when, where, value) if w) or 'no date, place or words'

    def nearest(f: dict, at: str) -> list[str]:
        """What the nearest other record says of a fact or a tie, under it."""
        if not (f['same'] or f['near']):
            return []
        first, *more = f['same'] or f['near']
        left_out = first.get('leaves_out', ())
        once = f.get('type') in _HAPPENS_ONCE
        text = said(first, f, words=not once or 'words' in left_out
                    or not (first['date'] or first['place']))
        if 'nature' in left_out:
            text = f"{_parent_word(first['nature']) if first['nature'] else 'parent by birth'}, {text}"
        if 'private' in left_out:
            text += ', which the shared site does not show'
        if f['same']:
            too = [r for r in dict.fromkeys(o['source'] for o in more) if r != first['source']]
            text += f". {_and([label(r) for r in too])} give{'s' if len(too) == 1 else ''} it too" \
                if too else ''
        elif more and (once or 'rel' in f):
            text += f". {len(more)} more record{'s say' if len(more) > 1 else ' says'} something else"
        return [f"{at}{label(first['source'])} says {text}"]

    def on_pages(facts: list[dict]) -> list[str]:
        """Each fact under the name of the person whose page shows it."""
        lines = []
        for pid in dict.fromkeys(f['person'] for f in facts):
            lines.append(f'    {label(pid)}')
            for f in (f for f in facts if f['person'] == pid):
                lines.append(f"      {f['type'].replace('-', ' ')}: {said(f)} "
                             f"({fmt_id_display(f['claim'])})")
                lines += nearest(f, ' ' * 8)
        return lines

    def tie_lines(ties: list[dict]) -> list[str]:
        lines = []
        for t in ties:
            own = f': {said(t)}' if t['date'] or t['place'] or t['value'] else ''
            lines += [f'    {_tie_words(t, label)}{own}', *nearest(t, ' ' * 6)]
        return lines
    if data['people_staying']:
        out.append(f"  Everyone {they_name} stays ({len(data['people_staying'])}): "
                   + _join(label(p) for p in data['people_staying']))
    if data['only_here']:
        out.append(f"    Named in no other record ({len(data['only_here'])}): "
                   + _join(label(p) for p in data['only_here'])
                   + f'. If only {"this record" if one else "these records"} brought them in, '
                     'set them aside next.')
    lost = [f for f in data['facts'] if not f['same']]
    if lost:
        out.append('  Facts no other record gives in full, so these pages lose them or a part of them '
                   f'({len(lost)}):')
        out += on_pages(lost)
    # The nearest record beside a lost fact is often the one the page then
    # shows; only another answer is worth a line of its own.
    shown = {(f['person'], f['claim'], f['near'][0]['claim']) for f in lost if f['near']}
    changing = [k for k in data['key_facts']
                if (k['person'], k['before']['claim'], k['after']['claim']) not in shown]
    if changing:
        out.append(f'  Key facts that will then read otherwise ({len(changing)}):')
        out += [f"    {label(k['person'])}, {k['type']}: {said(k['before'], words=False)} becomes "
                f"{said(k['after'], k['before'], words=False)}, from {label(k['after']['source'])}"
                for k in changing]
    shared = [f for f in data['facts'] if f['same']]
    if shared:
        out.append(f'  Facts other records give too ({len(shared)}):')
        out += on_pages(shared)
    if not data['facts'] and not data['ties']:
        out.append(f'  No accepted claim is in {it}, so no page loses a fact.')
    lost = [t for t in data['ties'] if not t['same']]
    if lost:
        out.append('  Ties no other record gives in full, so the pages and the family tree lose them '
                   f'or a part of them ({len(lost)}):')
        out += tie_lines(lost)
    shared = [t for t in data['ties'] if t['same']]
    if shared:
        out.append(f'  Ties other records give too ({len(shared)}):')
        out += tie_lines(shared)
    if data['not_accepted']:
        counts = data['not_accepted']
        out.append(f"  Claims in {it} that are not accepted ({sum(counts.values())}): "
                   + _join(f'{n} {status}' for status, n in sorted(counts.items())))

    places = collections.defaultdict(collections.Counter)
    changes = _change_lines(data, label)
    for kind, path, line, words in changes:
        at = f'{path} line {line}' if line else path
        places[_mention_place(kind, path)][
            f'      {at}: {words}' + (', taken off' if kind == 'event' else '')] += 1
    for eid in data['events_left_bare']:
        places['Events'][f'      {label(eid)} stays, with no record or claim behind it'] = 1
    if changes:
        out.append(f'  Mentions of {it} in what stays ({len(changes)}). A citation comes out, any '
                   'other link becomes plain words, and an entry in a list comes off:')
        for place in _MENTION_PLACES:
            if places[place]:
                out.append(f'    {place}:')
                out += [text + (f' ({n} times)' if n > 1 else '')
                        for text, n in places[place].items()]
    out += _question_lines(data, it, it)
    line_key = 'line_after' if applied else 'line'
    for key, heading in (
            ('by_hand', f'Still naming {it}, for you to change by hand'),
            ('tie_lines', 'Lines you wrote that still list a parent or child no record gives, for '
                          'you to change by hand'),
            ('as_written', f'Your own notes that write {"its" if one else "their"} code, left as '
                           'you wrote them')):
        found = data.get(key) or ()
        if found:
            out.append(f'  {heading} ({len(found)}):')
            out += [f"    {m['path']} line {m[line_key]}: {m['text']}" for m in found]
    views = data['generated_views'] + data['generated_in']
    if views and not applied:
        out.append(f'  Generated pages that show {it} ({len(views)}): run `{_refresh_command(views)}` '
                   'afterwards to write them again.')
    if not (changes or views or data.get('by_hand') or data.get('as_written')):
        out.append(f'  Nothing that stays mentions {it}.')
    return out


def _question_lines(data: dict, named: str, it: str) -> list[str]:
    """The questions marked answered that a record that goes had a part in."""
    found = data['questions_answered']
    return [f'  Questions marked answered that name {named} ({len(found)}), left as they are. If the '
            f'answer went with {it}, set `status:` back to `open`:',
            *(f"    {q['path']}: {q['question']}" for q in found)] if found else []


def _photo_lines(data: dict, label) -> list[str]:
    """The photos of a record that goes alone that still show as somebody's,
    since a photo is never written to, and what changes that for each."""
    applied = data.get('status') == 'applied'
    out = []
    for by, why, remedy in (
            ('code', "the photo carries that person's code", 'run `fha photoindex`, then the '
             'command under the photo'),
            ('face', "a face in the photo has that person's name", 'change the name in your photo '
             'program, then run `fha photoindex`')):
        found = [p for p in data.get('photos_shown') or () if p['by'] == by]
        if not found:
            continue
        out.append(f'  Photos that still show as someone, because {why} ({len(found)}). '
                   f'If it is not them, {remedy}:')
        for p in found:
            out.append(f"    {p['path']} still shows as {label(p['person'])}"
                       + (', by the name on a face in it' if by == 'face' else ''))
            if by == 'code':
                out.append(f"      {fha_launcher()} photoindex untag-person {shell_quote(p['path'])} "
                           f"{fmt_id_display(p['person'])}")
    unread = data.get('photos_not_read')
    if unread:
        out.append(f"  The photo catalog has not read {unread[0] if len(unread) == 1 else f'{len(unread)} of these photos'}, "
                   'so this cannot say whether a photo still shows as someone. Run `fha photoindex`, '
                   + ('then look at the pages of the people it names.' if applied else
                      'then the same command again.'))
    return out


def _print_plan(data: dict) -> None:
    names = data['names']
    applied = data.get('status') == 'applied'
    alone = data['alone']
    one = alone and len(data['sources_going']) == 1

    def label(rid: str) -> str:
        return f'{names.get(rid, fmt_id_display(rid))} ({fmt_id_display(rid)})'

    if alone:
        out = [(f"Set aside into {data['folder']}/, on " if applied else
                f"Plan (nothing is written yet). {'This record' if one else 'These records'} "
                f"would go to {data['folder']}/ on ") + f"{'its' if one else 'their'} own:"]
        out += _alone_lines(data, label)
    else:
        out = [f"Set aside into {data['folder']}/:" if applied else
               f"Plan (nothing is written yet). These would go to {data['folder']}/:"]
        out += _people_lines(data, label)
    if data['documents']:
        folder = data['folder'].split('/', 1)[1]
        out.append(f"  Document files moving to documents/_set-aside/{folder}/ "
                   f"({len(data['documents'])}):")
        for d in data['documents']:
            out.append(f"    {d['from']} -> {d['to']}")
    if data.get('documents_staying'):
        out.append(f"  Document files that stay, because a record that stays uses them too "
                   f"({len(data['documents_staying'])}):")
        for d in data['documents_staying']:
            out.append(f"    {d['path']} stays where it is: "
                       f"{_join(label(s) for s in d['used_by'])} uses it too")
    if data['photos']:
        out.append(f"  Photos left where they are ({len(data['photos'])}): "
                   + _join(f"{p['path']} ({fmt_id_display(p['source'])})" for p in data['photos']))
    out += [f'  {line}' for line in _held_words(data)]
    read = data['photos_read']
    if read is not None and not applied:
        out.append((f'  Your photos were last read on {humanize_edtf(read)}. If you have tagged or added '
                    'any since, ' if read else '  When your photos were last read is not known: ')
                   + 'run `fha photoindex`, then the same command again, so that every photo of them '
                     'stays off the shared site.')
    out += _photo_lines(data, label)
    if not alone:
        out += _family_lines(data, label)
    out.append(f"Reason: {data['reason']}")
    if applied:
        for missing in data.get('missing_documents') or ():
            out.append(f'  {missing} was not on disk, so there was nothing to move.')
        out.append(f"Done. Every move and every change is listed in {data['manifest']}"
                   + ('' if alone else ', with the claims that left, word for word')
                   + '. ' + to_undo(f"{fha_launcher()} set-aside --undo {data['folder'].split('/', 1)[1]}",
                                    'To put it all back'))
        if data.get('site_folders'):
            out.append(f"The family site drops {'it' if one else 'them'} at its next build (`fha "
                       'site`); a full build (`fha site --full`) is due before you share it.')
        refresh = _refresh_command(data['generated_views'] + data['generated_in'])
        if alone and refresh:
            out.append(f"The generated pages still show {'it' if one else 'them'} until you run "
                       f'`{refresh}`.')
        elif data['generated_lines']:
            out.append('Run `fha views refresh` to rewrite the generated lines that still '
                       'name them.')
    elif not data.get('blocked'):
        out.append('Run the same command with --apply to do it. Nothing was written.')
    print('\n'.join(out))


def _people_lines(data: dict, label) -> list[str]:
    """The plan of people set aside: who and what goes with them, the
    records kept with them taken off, and each change to what stays."""
    out = []
    if data['people']:
        out.append(f"  People ({len(data['people'])}): "
                   + _join(label(p['id']) + (f" (merged into {fmt_id_display(p['merged_into'])})"
                                             if p.get('merged_into') else '')
                           for p in data['people']))
        if data['research_files']:
            out.append(f"    their research files go with them ({len(data['research_files'])}): "
                       + _join(data['research_files']))
        if data['deleted_views']:
            out.append(f"    generated views deleted ({len(data['deleted_views'])}): "
                       + _join(data['deleted_views']))
    if data['sources_going']:
        out.append(f"  Records ({len(data['sources_going'])}) that name only these people: "
                   + _join(label(s['id']) for s in data['sources_going']))
    if data['events_going']:
        out.append(f"  Events ({len(data['events_going'])}) whose subjects all go: "
                   + _join(label(e['id']) for e in data['events_going']))
    kept = data['kept_sources']
    if kept:
        out.append(f'  Kept, with them taken off ({len(kept)}):')
        for s in kept:
            out.append(f"    {label(s['id'])}. It still names "
                       + _join(label(p) for p in s['stays']) + '.')
            for r in s['people_removed']:
                out.append(f"      people: list loses {label(r['id'])}, {s['path']} line {r['line']}")
            for r in s.get('header_removed') or ():
                where = f", {s['path']} line {r['line']}" if r['line'] else f", {s['path']}"
                out.append(f"      {r['field']}: loses {label(r['id'])}{where}")
            n = len(s['claims_leaving'])
            if n:
                out.append(f"      {n} claim{'s leave' if n != 1 else ' leaves'} with them:")
                for c in s['claims_leaving']:
                    why = {'tie': 'it ties them to someone who stays',
                           'their-fact': 'it is their own fact'}.get(c['why'], 'it names only them')
                    out.append(f"        {fmt_id_display(c['id'])} \"{c['value']}\" ({why})")
            for c in s['claims_losing']:
                still = (' (it still ties ' + ' and '.join(label(p) for p in c['keeps_tie'])
                         + ')' if c.get('keeps_tie') else '')
                out.append(f"      claim {fmt_id_display(c['id'])} \"{c['value']}\" keeps its "
                           f"place{still} and loses " + _join(label(p) for p in c['loses']))
    changes = collections.defaultdict(list)
    for kind, path, line, words in _change_lines(data, label):
        changes[kind].append(f"    {f'{path} line {line}' if line else path}: {words}")
    files = len({link['path'] for link in data['links']})
    for kind, heading in (
            ('event', 'Entries taken off events that stay ({n}):'),
            ('relationship', 'Relationship entries on people who stay ({n}):'),
            ('claim-link', 'Claims that leave, taken off what stays ({n}):'),
            ('field', 'Records that go, taken off the fields that name them ({n}):'),
            ('list', 'Entries taken off notes and stories ({n}):'),
            ('link', f"Links taken out or made plain words ({{n}} in {files} "
                     f"file{'s' if files != 1 else ''}):")):
        if changes[kind]:
            out += [f'  {heading.format(n=len(changes[kind]))}', *changes[kind]]
    out += _question_lines(data, 'a record that goes', 'it')
    if data['generated_lines']:
        out.append(f"  Generated lines naming them ({data['generated_lines']}): the next "
                   '`fha views refresh` rewrites them.')
    return out


def _family_lines(data: dict, label) -> list[str]:
    """How the people set aside are joined to the family, if they are."""
    names, out = data['names'], []
    fam = data['family']
    if not fam['root']:
        out.append('  No root_person is set in fha.yaml, so ties to the family were not checked.')
    else:
        root = names.get(fam['root'], fmt_id_display(fam['root']))
        if fam['tied']:
            out.append(f"  Joined to {root}'s family, set aside anyway (--despite-tie); "
                       "a staying person's own records keep their place without them, and the "
                       'claims that tie them leave with them:')
            for t in fam['tied']:
                out.append(f"    {label(t['id'])}: {t['chain']}")
        else:
            out.append(f"  Not connected to {root}'s family by any accepted tie.")
        for s in fam['shares']:
            out.append(f"  Shares a record with the family: {label(s['source'])}, which names "
                       + _join(label(p) for p in s['theirs']) + ' with '
                       + _join(label(p) for p in s['family']) + '.')
        if not fam['shares'] and fam.get('chain'):
            steps = []
            for h in fam['chain']:
                if h['kind'] == 'record':
                    steps.append(f"{label(h['from'])} is named with {label(h['to'])} in "
                                 f"{label(h['source'])}")
                else:
                    steps.append(f"{label(h['from'])}'s {h['label']} {label(h['to'])}")
            out.append('  Joined to the family only through records: ' + '; '.join(steps) + '.')
        elif not fam['shares'] and not fam['tied']:
            out.append('  No record they are named in names anyone in the family.')
    return out


def _cmd_messages(result: Result, use_json: bool) -> int:
    """Print a result that is only messages (`--resume-undo`)."""
    if use_json:
        print(json.dumps(result.as_dict(), indent=2))
        return result.exit_code
    for m in result.messages:
        stream = sys.stderr if m.level in ('warning', 'error') else sys.stdout
        prefix = {'error': 'ERROR: ', 'warning': 'WARNING: '}.get(m.level, '')
        print(f'{prefix}{m.text}', file=stream)
    return result.exit_code


def _cmd_set_aside(result: Result, use_json: bool = False) -> int:
    if use_json:
        print(json.dumps(result.as_dict(), indent=2))
        return result.exit_code
    if not result.ok:
        if result.data.get('blocked'):
            _print_plan(result.data)        # the refusal below names a line of it
            sys.stdout.flush()
        for m in result.messages:
            if m.level == 'error':
                print(f'ERROR: {m.text}', file=sys.stderr)
        return result.exit_code
    _print_plan(result.data)
    for m in result.messages:
        stream = sys.stderr if m.level in ('warning', 'error') else sys.stdout
        print(f'{"WARNING: " if m.level == "warning" else ""}{m.text}', file=stream)
    return result.exit_code


_CLI_DESCRIPTION = """\
Take people and records that do not belong out of the archive: a branch from
an online tree whose tie to the family was disproved. Shows the plan; nothing
is written until you run the same command with --apply.

  fha set-aside --group-of P-ID --reason "..."   Everyone tied to that person
  fha set-aside P-ID P-ID S-ID --reason "..."    These people and records
  fha set-aside --from-file FILE --reason "..."  The ids in a file, one a line
  fha set-aside S-ID --alone --reason "..."      One record filed by mistake

The plan lists every person and record that would go, the records kept with
them taken off, each claim and event entry that changes, each link that
comes out or becomes plain words (by file and line), each document file and
its new place, the photos left where they are, and any record they share
with the family. A person tied to root_person's family is refused unless you add
--despite-tie; the root person, the site's home and featured people and the
numbered direct line are never set aside.

--alone takes a wrongly filed record out with the claims in it and leaves
everyone it names. Its plan says first what that costs: the facts and ties
no other record gives as fully, under the name of the person whose page
loses them, with what the nearest other record says, and every life story,
relationship, event, place page, proof, record and note that mentions it,
with what becomes of each mention. When a record that stays lists the same
photo or document, it gives the command that joins the two instead.

--apply makes the plan again and carries it out: the records move to
set-aside/{date}_{name}/, their document files to documents/_set-aside/,
the records that stay are edited as the plan lists, and MANIFEST.md in the
folder lists every move and change. A failure or Ctrl+C puts everything
back. Photos never move.

  fha set-aside --list                           Every set-aside, with its undo
  fha set-aside --undo FOLDER [--apply]          Put one back

--undo reads the folder's MANIFEST.md: the records and document files move
back to their places, and each line it changed in a record that stays is
put back where it still reads as the set-aside left it, the claims and
names it took off included. A line changed since is left as you have it
and listed, with the line as it was, for you to copy back by hand. It is
refused when a record's old place is taken again. The plan comes first;
--apply does it.

If a run was cut off before it finished (a power cut, the window closed),
the next run says so, and --resume-undo puts everything back as it was."""


def _add_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument('ids', metavar='ID', nargs='*', help='p- and s- ids to set aside')
    p.add_argument('--group-of', metavar='P-ID', dest='group_of',
                   help='Everyone joined to this person by accepted family and tie relationships')
    p.add_argument('--from-file', metavar='FILE', dest='from_file',
                   help='A file with one p- or s- id on each line (# starts a comment)')
    p.add_argument('--alone', action='store_true',
                   help='Take records (s- ids) out by themselves, with the claims in them, and '
                        'leave everyone they name')
    p.add_argument('--reason', metavar='TEXT', help='Why they do not belong (required)')
    p.add_argument('--despite-tie', action='store_true', dest='despite_tie',
                   help='Set aside people tied to the family, and those ties, anyway')
    p.add_argument('--root', metavar='PATH', help='Archive root (overrides auto-detection)')
    p.add_argument('--json', action='store_true', dest='use_json',
                   help='Machine-readable JSON output')
    p.add_argument('--apply', action='store_true',
                   help='Carry the plan out (made again first; nothing changes without it)')
    p.add_argument('--resume-undo', action='store_true', dest='resume_undo',
                   help='Put back a set-aside that was cut off before it finished')
    add_no_wait_argument(p)
    p.add_argument('--undo', metavar='FOLDER',
                   help='Put a set-aside back (its dated folder, as --list shows it); the plan '
                        'first, --apply to do it')
    p.add_argument('--list', action='store_true', dest='list_folders',
                   help='Show every set-aside folder: when, why, who, and its undo command')


def register(subparsers: argparse._SubParsersAction) -> None:
    p = subparsers.add_parser(
        'set-aside',
        help='Take people and records that do not belong out of the archive (plan, then --apply).',
        description=_CLI_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    _add_arguments(p)
    p.set_defaults(func=_run_set_aside)


def _run_set_aside(args: argparse.Namespace) -> int:
    archive_root = resolve_root_arg(args)
    if archive_root is None:
        return EXIT_FAILURE
    if not (getattr(args, 'apply', False) or getattr(args, 'resume_undo', False)):
        return _run_set_aside_in(args, archive_root)
    # Writing runs one at a time (TOOLING §1): the same set-aside started
    # in a second window waits for the first instead of running over it.
    with heavy_run_lock_or_refusal(archive_root, 'fha set-aside',
                                   wait=not getattr(args, 'no_wait', False)) as refused:
        if refused:
            print(refused, file=sys.stderr, flush=True)
            return EXIT_FAILURE
        return _run_set_aside_in(args, archive_root)


def _run_set_aside_in(args: argparse.Namespace, archive_root: Path) -> int:
    use_json = getattr(args, 'use_json', False)
    if getattr(args, 'resume_undo', False):
        result = resume_undo(archive_root)
        if result.ok and result.data['put_back']:
            result = index_after_write(result, archive_root, command='fha set-aside')
            undone = result.data.get('undo_put_back') or []
            redo = [f for f in result.data['put_back'] if f not in undone]
            if redo:
                result.add('info', 'Put back as it was before: '
                           + ', '.join(f'{f}/' for f in redo)
                           + '. Run the set-aside again when you are ready.')
            for f in undone:
                result.add('info', f'Left set aside as it was before the undo started: {f}/. '
                           f'Run `{fha_launcher()} set-aside --undo {f.split("/", 1)[-1]}` '
                           'again when you are ready.')
        return _cmd_messages(result, use_json)
    journals = _unfinished(archive_root)
    if journals:
        # Whatever was asked, a run cut off part way is put right first.
        print(f'ERROR: {_unfinished_refusal(archive_root, journals).message}', file=sys.stderr)
        return EXIT_FAILURE
    undo = getattr(args, 'undo', None)
    if getattr(args, 'list_folders', False) or undo is not None:
        if (args.ids or args.group_of or args.from_file or args.reason or args.despite_tie
                or getattr(args, 'alone', False)
                or (undo is not None and getattr(args, 'list_folders', False))):
            print('ERROR: --undo FOLDER and --list each stand alone: say which folder to put '
                  'back (`fha set-aside --undo FOLDER`), or list them (`fha set-aside --list`). '
                  'Nothing was written.', file=sys.stderr)
            return EXIT_FAILURE
    if getattr(args, 'list_folders', False):
        if getattr(args, 'apply', False):
            print('ERROR: --list only shows the set-aside folders; nothing to apply. '
                  'Nothing was written.', file=sys.stderr)
            return EXIT_FAILURE
        result = run_list(archive_root)
        if use_json or not result.ok:
            return _cmd_messages(result, use_json)
        _print_list(result.data)
        return result.exit_code
    try:
        fha_config = load_fha_yaml(archive_root, strict=True)
    except FhaConfigError as e:
        print(f'ERROR: {e}', file=sys.stderr)
        return EXIT_FAILURE
    apply = bool(getattr(args, 'apply', False))
    if undo is not None:
        try:
            result = run_undo(archive_root, fha_config, undo, apply=apply)
        except KeyboardInterrupt:
            print('Stopped (Ctrl+C). Nothing was written.', file=sys.stderr)
            return EXIT_FAILURE
        if apply and result.ok:
            # The index catches up in the same run (TOOLING §2): the records
            # put back are read again, and so are the records that stay.
            result = index_after_write(result, archive_root, command='fha set-aside --undo')
        if use_json or not result.ok:
            return _cmd_set_aside(result, use_json=use_json)
        _print_undo(result.data)
        for m in result.messages:
            stream = sys.stderr if m.level in ('warning', 'error') else sys.stdout
            print(f'{"WARNING: " if m.level == "warning" else ""}{m.text}', file=stream)
        return result.exit_code
    try:
        result = run_set_aside(archive_root, fha_config, list(args.ids or ()),
                               group_of=args.group_of, from_file=args.from_file,
                               reason=args.reason, despite_tie=args.despite_tie,
                               alone=getattr(args, 'alone', False), apply=apply)
    except KeyboardInterrupt:
        # Before any write (once writing starts, `_apply` puts things back
        # and says so itself).
        print('Stopped (Ctrl+C). Nothing was written.', file=sys.stderr)
        return EXIT_FAILURE
    if apply and result.ok:
        # The index catches up in the same run (TOOLING §2): the records set
        # aside drop out of it, and the records that stay are read again.
        result = index_after_write(result, archive_root, command='fha set-aside')
    return _cmd_set_aside(result, use_json=use_json)


def _standalone_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog='fha set-aside', description=_CLI_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    _add_arguments(parser)
    return _run_set_aside(parser.parse_args(argv))


if __name__ == '__main__':
    sys.exit(_standalone_main())
