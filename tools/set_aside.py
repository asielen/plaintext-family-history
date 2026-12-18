#!/usr/bin/env python3
"""
set_aside.py - fha set-aside: the plan for taking a branch that does not
belong out of the archive (TOOLING §3g, SPEC §9 "Setting aside").

  fha set-aside <p-id|s-id> … | --group-of P-ID | --from-file FILE
                --reason TEXT [--despite-tie] [--json] [--root PATH]

An online tree brought in a family whose tie to the owner's was later
disproved. Before anything moves he sees, in plain words with each id beside
its name: every person and record that would go, every record that stays
with them taken off, each claim that leaves or loses a person, each entry
removed from an event's lists, each link that becomes a plain name (by file
and line), each document file and its new place, the photos left where they
are, and any record the set shares with his family. Nothing is written
until he runs the same command with `--apply`, which makes the plan again,
carries it out with a journal on disk (a failure or Ctrl+C puts everything
back; a run cut off harder is put back by `--resume-undo`) and writes the
folder's MANIFEST.md. Putting a finished set-aside back (`--undo`, `--list`)
is not built yet, and says so.

Refused before anything, with the reason named: a person joined to
`root_person`'s family by an accepted relationship (the chain printed in
`fha relate`'s Path words) unless `--despite-tie`; the root person, the
site's home and featured people and anyone with an Ahnentafel number, even
with `--despite-tie`; a `status: hypothesis` relationship on a person who
stays that names someone in the set (unless `--despite-tie`); a source given
by id that names a person who stays; a working copy; a folder or a record
file that will not open or read.

The record files are the truth for everything the plan lists (people,
sources, claims, events, links); the index gives the family graph, through
`_lib`'s connection engine (`connected_groups`, `connection_graph`,
`connection_path`), and the Ahnentafel numbers.

CODE MAP
--------
  Engine
    run_set_aside            - selection, refusals, the plan -> Result
    _Archive                 - one walk of the record folders: people,
                               sources, events, ids, alias map
    _selection               - ids, --group-of, --from-file -> people, sources
    _refusals_*              - each refusal, before the plan
    _plan_*                  - each part of the plan
    _apply                   - carry the plan out (--apply): edits read back
                               first, then the journal (UNFINISHED.json),
                               the writes, the manifest, the site's
                               pending-rebuild logs
    _restore / resume_undo   - put a run back from its journal
    _edited_records / _file_ops / _apply_line_ops / _edit_claims
                             - each record that stays, edited in memory
    _manifest_text           - MANIFEST.md: plain words, then the YAML block
  Interface
    _print_plan / _cmd_set_aside - render the Result (text or --json)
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
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from _lib import (  # noqa: E402
    EVENT_UNREADABLE,
    EXIT_FAILURE,
    FhaConfigError,
    Result,
    build_ahnentafel_map,
    build_alias_map,
    claim_all_roles_by_person,
    claim_subjects,
    claim_person_pids,
    claim_persons_with_roles,
    configure_utf8_stdout,
    connected_groups,
    connection_graph,
    connection_path,
    event_files,
    extract_tokens,
    extract_wikilinks,
    fmt_id_display,
    frontmatter_fence_span,
    id_type_of,
    is_generated_text,
    is_merged_meta,
    is_valid_id,
    is_working_copy,
    kin_graph,
    kinship_path,
    load_fha_yaml,
    normalize_id,
    open_index_db,
    parentage_parties,
    relationship_claim_parties,
    relationship_entry_claim_ids,
    extract_bare_ids,
    parse_filename,
    read_event,
    read_record,
    read_text_exact,
    relationship_entry_is_guess,
    resolve_event_ref,
    resolve_root_arg,
    resolve_root_generation,
    resolve_typed_ref,
    result_fail,
    root_generation_seed_position,
    safe_load_yaml,
    slugify,
    spouse_parties,
    strip_link_wrapper,
    stub_slug_name,
    unfinished_set_aside_text,
    unfinished_set_asides,
    unreadable_dir_recorder,
    walk_files,
    DOCUMENTS_SET_ASIDE_DIR,
    FRONT_RE,
    PENDING_REBUILD_PREFIX,
    SET_ASIDE_DIR,
    SET_ASIDE_JOURNAL,
    SET_ASIDE_MANIFEST,
    claim_item_key_indent,
    claims_edit_problem,
    claims_in_text,
    fha_launcher,
    frontmatter_edit_problem,
    humanize_edtf,
    add_no_wait_argument,
    heavy_run_lock_or_refusal,
    index_after_write,
    parse_frontmatter_strict,
    pending_rebuild_add,
    pending_rebuild_logs,
    plan_rename_links,
    remove_claims_from_relationships,
    rename_link_writer,
    resolve_path,
    set_aside_manifest_block,
    shell_quote,
    write_text_exact_atomic,
    _find_claims_block,
    _relationship_block_items,
)

configure_utf8_stdout()

# The record folders the plan reads. A folder under any of them that will
# not open means the plan would miss a claim, a list entry or a link.
_RECORD_DIRS = ('people', 'sources', 'events', 'notes', 'places')

# Event list fields the plan edits, and the record type each one holds.
_EVENT_LIST_FIELDS = (('subjects', 'P'), ('people', 'P'), ('sources', 'S'), ('claims', 'C'))

_REQUIRED_TABLES = ('persons', 'relationships', 'claims', 'claim_persons',
                    'sources', 'source_people')

# A comment where the value would be (`people:   # named on the page`) is
# no value: the key holds the list under it.
_TOP_KEY_RE = re.compile(r'^([A-Za-z_][\w-]*):\s*(?:#.*)?(.*)$')
# A list item, indented or at the left edge (`people:` then `- [[p-…]]` is
# YAML too).
_LIST_ITEM_RE = re.compile(r'^\s*-\s+(.*?)\s*$')
_TO_LINE_RE = re.compile(r'^(?:\s*-\s+|\s+)to:\s*(.*?)\s*$')

_NOT_BUILT = ('{flag} is not built yet: this version of `fha set-aside` shows the plan '
              'and carries it out (--apply), but cannot yet put a set-aside back or list '
              'them. Each set-aside folder\'s MANIFEST.md lists every change, to undo by '
              'hand. Nothing was written.')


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
    """A YAML value read from a link field as the link text: an unquoted
    `[[p-…|Name]]` reads as a nested list, which is turned back into the
    link, however deep the nesting."""
    if isinstance(value, list):
        while isinstance(value, list) and len(value) == 1:
            value = value[0]
        if isinstance(value, list):
            return ''
        return f'[[{value}]]'
    return '' if value is None else str(value)


def _yaml_item(text: str) -> str:
    """A frontmatter list item as written, with its YAML quotes taken off."""
    try:
        value = safe_load_yaml(text)
    except Exception:  # noqa: BLE001 - a hand-typed item YAML cannot read stays as typed
        return text.strip().strip('"\'')
    return _as_ref(value)


def _frontmatter_items(lines: list[str]) -> list[tuple[int, str, str]]:
    """(line index, top-level key, item as written) for every list item in
    the frontmatter, block or inline (`key: [a, b]`), and for every `to:`
    line under `relationships:` (key 'relationships')."""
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
      claim_ids     every claim id the sources hold
      prose_files   every .md file the link sweep reads
    """

    def __init__(self, root: Path, unreadable: list[Path]) -> None:
        self.root = root
        on_error = unreadable_dir_recorder(unreadable)
        self.people: dict[str, dict] = {}
        self.companions: dict[str, list[Path]] = collections.defaultdict(list)
        self.sources: dict[str, dict] = {}
        self.events: dict[str, dict] = {}
        self.claim_ids: set[str] = set()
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
                    self.claim_ids.add(normalize_id(str(c['id'])))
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
        self.known_ids = (set(self.people) | set(self.sources) | self.claim_ids
                          | set(self.events))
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

    def canon(self, rid: str) -> str:
        """An id as the record that holds it: an old id kept in another
        record's `aliases:` reads as that record."""
        if rid in self.known_ids:
            return rid
        held = self.ref_map.get(rid)
        return held if held and id_type_of(held) == id_type_of(rid) else rid

    def line_links(self, line: str) -> list[tuple[str, str | None, tuple[int, int]]]:
        """(id, display, span) for each link on one line: id links (an old
        aliased id read as its record) and `[[Name]]` links to a person
        (SPEC §18), in the order written."""
        out = [(self.canon(tid), display, span)
               for tid, display, _frag, span in extract_tokens(line)]
        for target, display, _frag, span in extract_wikilinks(line):
            if id_type_of(target):
                continue        # an id or file-stem link: read above
            pid = self.person(target)
            if pid:
                out.append((pid, display, span))
        return sorted(out, key=lambda hit: hit[2])

    def source_people(self, sid: str) -> list[str]:
        """Everyone a source names: its `people:` list, then every claim's
        persons and roles, any status, then the people its header names
        elsewhere (`header_people`: who speaks on its recordings, how it
        writes a name), in the order first named."""
        src = self.sources[sid]
        out: list[str] = []
        people = src['meta'].get('people')
        for ref in people if isinstance(people, list) else ([people] if people else []):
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
    for i, key, value in _frontmatter_scalars(lines):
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
               from_file: str | None, everyone: list[str]) -> tuple[list[str], list[str]]:
    """The people and sources asked for, each checked against the records."""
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

def _folder_name(arch: _Archive, people: list[str], sources: list[str]) -> str:
    """`{yyyy-mm-dd}_{slug}`: the surname most of the people share, else the
    first record's title; `-2`, `-3` when that folder is already there."""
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


def _plan_relationship_entries(arch: _Archive, going: set[str], leaving: set[str]) -> list[dict]:
    """Each `relationships:` entry on a person who stays that names someone
    going or cites a claim that leaves, with its line and the leaving claims
    it cites."""
    edits = []
    for pid in sorted(arch.people):
        if pid in going or is_merged_meta(arch.people[pid]['meta']):
            continue
        for entry, line in _relationship_entries(arch, pid):
            to = arch.person(_as_ref(entry.get('to')))
            cited = [c for c in relationship_entry_claim_ids(entry) if c in leaving]
            if to in going or cited:
                edits.append({'path': _rel(arch.people[pid]['path'], arch.root), 'line': line,
                              'person': pid, 'to': to, 'claims': cited,
                              'names_them': to in going,
                              'guess': relationship_entry_is_guess(entry)})
    return edits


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


# Header fields that hold a list: an entry naming them comes off whole.
_LIST_FIELDS = frozenset({'people', 'persons', 'sources', 'subjects', 'claims', 'places',
                          'refs', 'tags'})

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


def _plan_links(arch: _Archive, targets: set[str], moving: set[Path],
                ) -> tuple[list[dict], int, list[dict]]:
    """Each link in prose to something going, by file and line; how many
    lines inside generated regions name them (the next views refresh
    rewrites those); and each entry a list outside the records' own lists
    loses: a question's `refs:`, and the header fields of a note, story or
    place page (`people:`, `author:`)."""
    links, generated, list_edits = [], 0, []

    def target(raw: str) -> str | None:
        # Only a link or an id counts: `title: Edwin Pryor` is his words.
        ref = strip_link_wrapper(str(raw))
        if is_valid_id(ref):
            rid = arch.canon(normalize_id(ref))
        elif '[[' in str(raw):
            rid = arch.person(raw)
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
        if is_generated_text(text, after_frontmatter=True):
            continue
        lines = text.split('\n')
        span = frontmatter_fence_span(lines)
        start = span[1] + 1 if span else 0
        rel = _rel(path, arch.root)
        handled: set[int] = set()
        if span and rel.startswith(('notes/', 'places/')):
            items = [(i, k, v, 'entry' if k in _LIST_FIELDS
                      or not _TOP_KEY_RE.match(lines[i].rstrip('\r')) else 'value')
                     for i, k, v in _frontmatter_items(lines)]
            items += [(i, k, v, 'value') for i, k, v in _frontmatter_scalars(lines)]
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
        # with them.
        header = []
        for i, key, _v in (_frontmatter_scalars(lines) if span else ()):
            if key in ('id', 'aliases', *_HEADER_SCALARS) or i in handled:
                continue
            header.append(i)
            j = i + 1
            while j < span[1] and lines[j][:1] in (' ', '\t') and lines[j].strip():
                header.append(j)
                j += 1
        block = _find_claims_block(lines)
        in_region = False
        for i in header + list(range(start, len(lines))):
            line = lines[i]
            if block and block[0] <= i <= block[1]:
                continue
            stripped = line.lstrip()
            if stripped.startswith('<!-- GENERATED-BEGIN'):
                in_region = True
                continue
            if stripped.startswith('<!-- GENERATED-END'):
                in_region = False
                continue
            refs = _REFS_LINE_RE.match(line)
            if refs:
                for rid in dict.fromkeys(arch.canon(r) for r in
                                         extract_bare_ids(refs.group(1))):
                    if rid in targets:
                        list_edits.append({'path': rel, 'line': i + 1, 'field': 'refs',
                                           'id': rid, 'kind': 'entry'})
                continue
            hits = [h for h in arch.line_links(line) if h[0] in targets]
            if not hits:
                continue
            if in_region:
                generated += 1
                continue
            for tid, display, (a, b) in hits:
                if id_type_of(tid) == 'C':
                    # A link to a claim that leaves is taken out, with the
                    # space before it, never swapped for the claim's words.
                    start = a - 1 if a > 0 and line[a - 1] == ' ' else a
                    links.append({'path': rel, 'line': i + 1, 'id': tid,
                                  'link': line[start:b], 'plain': ''})
                    continue
                written = line[a:b]
                if not display and not id_type_of(strip_link_wrapper(written)):
                    display = strip_link_wrapper(written)   # `[[Edwin Pryor]]`
                links.append({'path': rel, 'line': i + 1, 'id': tid,
                              'link': written, 'plain': display or arch.name(tid)})
    if unreadable:
        raise _unreadable_files_refusal(unreadable, arch.root)
    links.sort(key=lambda link: (link['path'], link['line']))
    list_edits.sort(key=lambda e: (e['path'], e['line']))
    return links, generated, list_edits


def _source_files(arch: _Archive, sid: str) -> list[str]:
    """The files one source lists, each as an archive path."""
    files = arch.sources[sid]['meta'].get('files')
    out = []
    for entry in files if isinstance(files, list) else []:
        raw = entry.get('file') if isinstance(entry, dict) else entry
        if raw:
            out.append(str(raw).replace('\\', '/').lstrip('./'))
    return out


def _plan_files(arch: _Archive, going_sources: list[str],
                folder: str) -> tuple[list, list, list]:
    """Each documents-root file of a source going and its new place; each one
    a record that stays also lists, which stays put so that record keeps
    it; and the photos (and any other file) left where they are."""
    going = set(going_sources)
    used: dict[str, list[str]] = collections.defaultdict(list)
    for sid in sorted(arch.sources):
        if sid not in going:
            for path in _source_files(arch, sid):
                used[path.casefold()].append(sid)
    documents, staying, photos = [], [], []
    for sid in going_sources:
        for path in _source_files(arch, sid):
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


def run_set_aside(archive_root: Path, fha_config: dict, ids: list[str], *,
                  group_of: str | None = None, from_file: str | None = None,
                  reason: str | None = None, despite_tie: bool = False,
                  apply: bool = False, command: str | None = None) -> Result:
    """Work out what setting these people and records aside would do, and
    return it as a Result. Without `apply` it reads only; nothing is
    written. With `apply` the plan is made the same way, every refusal
    holds, and then it is carried out (`_apply`): `data['status']` is
    'applied' and `data['manifest']` names the MANIFEST.md written.
    `command` is the command line kept in the manifest (made from the
    arguments when not given)."""
    result = Result(data={'status': 'plan'})
    state: dict = {}
    try:
        journals = _unfinished(Path(archive_root))
        if journals:
            raise _unfinished_refusal(Path(archive_root), journals)
        _run(archive_root, fha_config, ids, group_of, from_file, reason, despite_tie,
             result, state)
        if apply:
            _apply(Path(archive_root), fha_config, result, state,
                   command or _command_words(ids, group_of, from_file, reason, despite_tie))
        return result
    except _Refused as e:
        return result_fail(result, e.status, e.message)


def _run(archive_root: Path, config: dict, ids, group_of, from_file, reason,
         despite_tie, result: Result, state: dict | None = None) -> Result:
    archive_root = Path(archive_root)
    if not (ids or group_of or from_file):
        raise _Refused('Say who to set aside: p- and s- ids, --group-of P-ID (everyone tied '
                       'to that person) or --from-file FILE (one id per line), with --reason. '
                       'Nothing was written.', 'usage')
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
    try:
        everyone = [normalize_id(r[0]) for r in conn.execute(
            "SELECT id FROM persons WHERE COALESCE(status, '') != 'merged'")]
        people, asked_sources = _selection(arch, conn, ids, group_of, from_file, everyone)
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
    finally:
        conn.close()

    # A record merged into someone going is the same person: it goes too.
    def survivor(pid: str) -> str:
        seen = set()
        while pid in arch.people and is_merged_meta(arch.people[pid]['meta']) \
                and pid not in seen:
            seen.add(pid)
            pid = normalize_id(strip_link_wrapper(
                _as_ref(arch.people[pid]['meta'].get('merged_into'))))
        return pid
    chosen = set(people)
    people += sorted((pid for pid in arch.people if pid not in chosen
                      and is_merged_meta(arch.people[pid]['meta'])
                      and survivor(pid) in chosen),
                     key=lambda p: (arch.name(p).casefold(), p))
    going = set(people)

    guesses = _guesses_across(arch, going)
    if guesses and not despite_tie:
        raise _Refused(
            'Not set aside: a guess you entered says they are family.\n'
            + '\n'.join(f"  {arch.label(e['person'])} has a guessed tie (status: hypothesis) "
                        f"to {arch.label(e['to'])}, {e['path']} line {e['line']}"
                        for e in guesses)
            + '\nDelete the guess first if it is wrong, or run the same command with '
              '--despite-tie. Nothing was written.', 'guess')

    for sid in asked_sources:
        staying = [p for p in arch.source_people(sid) if p not in going]
        if staying:
            raise _Refused(
                f'{arch.label(sid)} also names '
                + ', '.join(arch.label(p) for p in staying)
                + (', who stays' if len(staying) == 1 else ', who stay')
                + '. A record is set aside only with everyone it names. To take some people '
                  'off it and keep it, name the people instead of the record. Nothing '
                  'was written.',
                'source-names-others')

    going_sources, kept, leaving = _plan_sources(arch, going, asked_sources)
    relationship_edits = _plan_relationship_entries(arch, going, leaving)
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
    links, generated_lines, list_edits = _plan_links(
        arch, going | set(going_sources) | set(events_going) | leaving, moving)
    documents, documents_staying, photos = _plan_files(arch, going_sources, folder)

    result.data.update({
        'folder': dest,
        'reason': reason.strip(),
        'despite_tie': bool(despite_tie),
        'people': [dict(moved(arch.people[p]['path']), id=p, name=arch.name(p),
                        merged_into=(survivor(p) if is_merged_meta(arch.people[p]['meta'])
                                     else None))
                   for p in people],
        'research_files': research,
        'deleted_views': views,
        'sources_going': [dict(moved(arch.sources[s]['path']), id=s, title=arch.name(s))
                          for s in going_sources],
        'events_going': [dict(moved(arch.events[e]['path']), id=e, title=arch.name(e))
                         for e in events_going],
        'kept_sources': kept,
        'event_edits': event_edits,
        'relationship_edits': relationship_edits,
        'claim_link_edits': claim_link_edits,
        'list_edits': list_edits,
        'links': links,
        'generated_lines': generated_lines,
        'documents': documents,
        'documents_staying': documents_staying,
        'photos': photos,
        'family': family,
        'names': {rid: arch.name(rid) for rid in (
            going | set(going_sources) | set(events_going) | {s['id'] for s in kept}
            | {e['id'] for e in event_edits if id_type_of(e['id']) != 'C'}
            | {p for s in kept for p in s['stays']}
            | {e['person'] for e in relationship_edits}
            | {e['to'] for e in relationship_edits if e['to']}
            | {e['id'] for e in list_edits}
            | {e['source'] for e in claim_link_edits}
            | {s for d in documents_staying for s in d['used_by']}
            | {p for s in kept for c in s['claims_losing'] for p in c['keeps_tie']}
            | {p for s in family['shares'] for p in s['theirs'] + s['family']}
            | {h[k] for h in family.get('chain') or () for k in ('from', 'to')}
            | ({family['root']} if family['root'] else set()))},
    })
    if state is not None:
        # What `--apply` carries out, read in this same run.
        state.update(arch=arch, going=going, going_sources=list(going_sources),
                     events_going=list(events_going), leaving=leaving, folder=folder)
    return result


# ── Carrying the plan out (--apply) ──────────────────────────────────────────
#
# The plan is made again, in the same run, and every refusal holds. Then:
#   1. every record that stays is edited in memory, as the plan lists it, and
#      each edit is read back (its header fields and claims compared with what
#      the plan meant) before anything is written; one that does not read back
#      refuses the whole run, naming the file;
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
    header entries taken off, links made plain names. The line numbers are
    the plan's, read against these same lines."""
    lines = list(lines)
    span = frontmatter_fence_span(lines)
    limit = span[1] if span else len(lines)
    deleted: set[int] = set()
    emptied: set[int] = set()
    rel_items = None
    merged_heads: dict[int, tuple[str, int]] = {}
    for op in sorted(ops, key=lambda o: o['line']):
        i = op['line'] - 1
        if not 0 <= i < len(lines) or i in deleted:
            raise _EditProblem(f'line {op["line"]} is not as the plan read it')
        line = _bare(lines[i])
        kind, rid = op['kind'], op.get('id')
        if kind == 'item':
            top = _TOP_KEY_RE.match(line)
            if top and top.group(2).strip().startswith('['):
                new, before, after = _flow_without(
                    line, line.index('[', top.start(2)),
                    lambda item: rid in _item_targets(arch, item))
                if after == before:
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
            hits = [h for h in arch.line_links(line) if h[0] == rid]
            if not hits:
                raise _EditProblem(f'line {op["line"]} no longer links {rid}')
            for _tid, display, (a, b) in reversed(hits):
                written = line[a:b]
                if not display and not id_type_of(strip_link_wrapper(written)):
                    display = strip_link_wrapper(written)
                line = line[:a] + (display or arch.name(rid)) + line[b:]
            lines[i] = _same_end(lines[i], line)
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
            if op['link'] not in line:
                raise _EditProblem(f'line {op["line"]} no longer reads as the plan read it')
            lines[i] = _same_end(lines[i], line.replace(op['link'], op['plain'], 1))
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


def _claim_without(arch: _Archive, item: list[str], base: str, drop: set[str],
                   links: dict[str, set[str]] | None = None) -> list[str]:
    """One claim's lines with the people in `drop` taken off `persons:` and
    each role under `roles:`; a role left naming nobody comes off, and
    `roles:` with it when no role is left (`_expected_claim` says the same).
    `links` ({field: claim ids}) takes ids of claims that leave off its
    `corroborates:`/`contradicts:`; a field left naming none comes off."""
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
    if j is not None:
        prefix = len(first.group(1)) if j == 0 else len(key_indent)
        gone, empty = _drop_from_key(arch, item, j, prefix, drop, len(item))
        if j in gone:
            raise _EditProblem('a claim names one person in persons: without a list')
        deleted |= gone
        if empty and gone:
            head = _bare(item[j]).split(':', 1)[0]
            item[j] = _same_end(item[j], f'{head}: []')
    j = key_line('roles')
    if j is not None:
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
                if len(text) - len(text.lstrip()) != indent:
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
        if kept:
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
            item = _claim_without(arch, item, base, losing.get(cid, set()),
                                  (links or {}).get(cid))
        out.extend(item)
    # The last claims gone, the blank line that parted them from the one
    # before goes too, when the block had none before its closing fence.
    if _bare(lines[block[1] - 1]).strip():
        while len(out) > block[0] + 1 and not _bare(out[-1]).strip():
            out.pop()
    out.extend(lines[block[1]:])
    return '\n'.join(out), left


def _list_count(value) -> int:
    if value is None:
        return 0
    return len(value) if isinstance(value, list) else 1


def _check_edit(arch: _Archive, before: str, after: str, touched: dict,
                expected_claims: list | None, going: set[str], leaving: set[str]) -> None:
    """Read the edited record back before anything is written: the header
    fields it did not mean to touch are as they were, each list it edited
    lost exactly the entries the plan named, and the claims are exactly what
    the plan meant (`expected_claims`), or as they were."""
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
                continue
            if not rids:
                continue        # a header line whose link became a plain name
            inner = dict(_HEADER_ENTRY_LISTS).get(key)

            def names(value) -> set[str]:
                if inner and isinstance(value, dict):
                    value = value.get(inner)
                return _item_targets(arch, value) if value is not None else set()
            old, new = before_meta.get(key), after_meta.get(key)
            old_items = old if isinstance(old, list) else ([] if old is None else [old])
            new_items = new if isinstance(new, list) else ([] if new is None else [new])
            if any(names(v) & rids for v in new_items):
                raise _EditProblem(f'its {key}: would still name a record that goes')
            dropped = sum(1 for v in old_items if names(v) & rids)
            if _list_count(new) != _list_count(old) - dropped:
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
    touch with the ids each loses (`touched`), the claims that leave it and
    those that lose people, and the claims to take out of its
    `relationships:` entries."""
    files: dict[str, dict] = collections.defaultdict(
        lambda: {'ops': [], 'touched': collections.defaultdict(set),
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
        add(link['path'], {'kind': 'link', 'line': link['line'], 'link': link['link'],
                           'plain': link['plain']})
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
            _check_edit(arch, before, text, spec['touched'], expected,
                        state['going'], state['leaving'])
        except _EditProblem as e:
            raise _Refused(
                f'{rel} could not be changed safely ({e}), so nothing was written. Make that '
                'change by hand (the plan lists it: run the same command without --apply), '
                'or run `fha lint` to see what is unusual in the file, then run the same '
                'command again.', 'cannot-edit') from e
        if text != before:
            out.append({'path': path, 'rel': rel, 'before': before, 'after': text,
                        'claims_left': left})
    return out


def _line_edits(rel: str, before: str, after: str) -> list[dict]:
    """Each run of changed lines in one file: the line it starts on (in the
    file as it was) and its lines before and after, carriage returns off."""
    old = [_bare(ln) for ln in before.split('\n')]
    new = [_bare(ln) for ln in after.split('\n')]
    out = []
    matcher = difflib.SequenceMatcher(None, old, new, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag != 'equal':
            out.append({'file': rel, 'line': i1 + 1, 'before': old[i1:i2],
                        'after': new[j1:j2]})
    return out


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
    if people:
        who = ', '.join(people[:-1]) + f' and {people[-1]}' if len(people) > 1 else people[0]
        lead = (f'{who} {"was" if len(people) == 1 else "were"} taken out of the archive on '
                f'{when}, with the records that name only them.')
    else:
        lead = f'These records were taken out of the archive on {when}.'
    out = [f'# Set aside on {when}', '',
           lead + ' Nothing was deleted except generated views, which `fha views refresh` '
           'makes again.', '',
           f"Why: {data['reason']}", '',
           f'Command: `{command}`', '',
           f'To put it all back: `{fha_launcher()} set-aside --undo {name}`. By hand: move each '
           'file under `moves:` below back to its `from:` path, put each claim under `claims:` '
           "back at the end of its source's `## Claims` block, and in each file under `edits:` "
           'put the `before:` lines back where the `after:` lines are.', '',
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
    extra = {
        'folder': folder,
        'despite_tie': bool(data['despite_tie']),
        'moves': moves,
        'deleted_views': views,
        'photos': [{'path': p['path'], 'source': p['source']} for p in data['photos']],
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


def _note_site_pages(archive_root: Path, ids: list[str]) -> int:
    """Each set-aside id into every built site folder's pending-rebuild log
    (TOOLING §12): the next quick build takes their pages away, and the log
    says a full build is due. Returns how many site folders were told."""
    told = 0
    for target, mode in _site_targets(archive_root).items():
        try:
            pending_rebuild_add(archive_root, target, [(rid, 'set-aside') for rid in ids],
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

    edited = _edited_records(arch, data, state)

    # With links: obsidian a link names the record's file; the plan read
    # those links too. Checked once more the way the rename verbs read them
    # (`plan_rename_links`): no link to a record that goes may be left.
    gone_paths = [archive_root / p['path'] for p in data['people']]
    gone_paths += [archive_root / rel for rel in data['research_files'] + data['deleted_views']]
    gone_paths += [archive_root / s['path'] for s in data['sources_going']]
    gone_paths += [archive_root / e['path'] for e in data['events_going']]
    gone_ids = ([p['id'] for p in data['people']] + [s['id'] for s in data['sources_going']]
                + [e['id'] for e in data['events_going']])
    left_over = plan_rename_links(
        archive_root, rename_link_writer(archive_root, config, gone_ids),
        pending={e['path']: e['after'] for e in edited}, gone=gone_paths)
    if left_over:
        shown = ', '.join(sorted(_rel(e.path, archive_root) for e in left_over)[:5])
        raise _Refused(f'Links to the records that go would be left in {shown}. Run `fha '
                       'normalize-links --obsidian --write`, then the same command again. '
                       'Nothing was written.', 'links-left')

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
    try:
        write_text_exact_atomic(journal_path, json.dumps(journal, indent=1, ensure_ascii=False)
                                + '\n')
        for n, e in enumerate(edited):
            if read_text_exact(e['path']) != e['before']:
                raise RuntimeError(f"{e['rel']} changed while the set-aside ran")
            _log_step(steps, f'edit {n}')
            _write(e['path'], e['after'])
        for n, m in enumerate(moves):
            if m['dest'].exists():
                raise RuntimeError(f"{m['to']} appeared while the set-aside ran")
            _log_step(steps, f'move {n}')
            m['dest'].parent.mkdir(parents=True, exist_ok=True)
            _rename(m['src'], m['dest'])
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
        journal_path.unlink()           # the run is done: nothing to put back
        steps.unlink(missing_ok=True)
    except BaseException as e:   # Ctrl+C too: a half-done set-aside is never left
        put = _restore(journal, journal_path)
        stopped = isinstance(e, KeyboardInterrupt)
        if not stopped and not isinstance(e, Exception):
            raise
        what = ('the set-aside was stopped (Ctrl+C)' if stopped
                else f'the set-aside failed ({e})')
        status = 'stopped' if stopped else 'failed'
        if put['problems']:
            return result_fail(
                result, status, _undo_failed_text(what, put['problems'])
                + f' What it changed is kept in {folder_rel}/{SET_ASIDE_JOURNAL}: run '
                  '`fha set-aside --resume-undo` to try again.', next_step='fha doctor')
        if put['by_hand']:
            return result_fail(result, status, f'{what[0].upper()}{what[1:]}, and everything '
                               'else was put back as it was. ' + _by_hand_text(put))
        return result_fail(result, status,
                           f'{what[0].upper()}{what[1:]}, and everything was put back as it '
                           'was. Nothing changed.',
                           next_step=None if stopped else 'fha doctor')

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
    ids = gone_ids + sorted({c['id'] for e in edited for c in e['claims_left']})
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
    result = {'problems': problems, 'by_hand': by_hand, 'notes': notes,
              'folder': journal.get('folder')}
    if problems:
        return result
    if by_hand or notes:
        note = [f"# Put back by hand: {journal.get('folder')}", '',
                'A set-aside was stopped part way and everything it did was put back, '
                'except what is listed here.', '']
        note += [f'- {rec} was changed after the set-aside wrote it, so it was left as you '
                 f'have it. Its text from before the set-aside is in {copy}: compare the two '
                 'and copy back what you want.' for rec, copy in by_hand]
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


def _by_hand_text(put: dict) -> str:
    """One line per record kept as he has it, and per move found neither
    here nor there."""
    lines = [f'{rec} was changed after the set-aside wrote it, so it was left as you have it; '
             f'its text from before the set-aside is in {copy}: compare the two and copy back '
             'what you want.' for rec, copy in put['by_hand']]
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
                result.note_changed(Path(m['src']))
        result.data['put_back'].append(journal.get('folder'))
        if put['by_hand'] or put['notes']:
            result.data['by_hand'] += [rec for rec, _copy in put['by_hand']]
            result.add('warning', _by_hand_text(put))
    return result


def _undo_failed_text(what_happened: str, failed: list[str]) -> str:
    """What a set-aside says when putting things back could not finish."""
    return (f'{what_happened[0].upper()}{what_happened[1:]}, and putting things back could '
            'not finish. Could not undo: ' + '; '.join(failed) + '. Run `fha doctor` to see '
            'what is off.')


def _command_words(ids, group_of, from_file, reason, despite_tie) -> str:
    """The command as he would type it, for the manifest."""
    words = [f'{fha_launcher()} set-aside', *[str(i) for i in ids]]
    if group_of:
        words += ['--group-of', str(group_of)]
    if from_file:
        words += ['--from-file', shell_quote(str(from_file))]
    words += ['--reason', shell_quote((reason or '').strip())]
    if despite_tie:
        words.append('--despite-tie')
    words.append('--apply')
    return ' '.join(words)


# ── Interface ────────────────────────────────────────────────────────────────

def _join(items: list[str]) -> str:
    return ', '.join(items)


def _print_plan(data: dict) -> None:
    names = data['names']
    applied = data.get('status') == 'applied'

    def label(rid: str) -> str:
        return f'{names.get(rid, fmt_id_display(rid))} ({fmt_id_display(rid)})'

    out = [f"Set aside into {data['folder']}/:" if applied else
           f"Plan (nothing is written yet). These would go to {data['folder']}/:"]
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
    if data['event_edits']:
        out.append(f"  Entries taken off events that stay ({len(data['event_edits'])}):")
        for e in data['event_edits']:
            what = (fmt_id_display(e['id']) if id_type_of(e['id']) == 'C'
                    else label(e['id']))
            out.append(f"    {e['path']} line {e['line']}: {e['field']}: {what}")
    if data['relationship_edits']:
        out.append(f"  Relationship entries on people who stay ({len(data['relationship_edits'])}):")
        for e in data['relationship_edits']:
            kind = ' (a guess)' if e['guess'] else ''
            what = ('taken off' if e['names_them'] else
                    'loses the claim' + ('s ' if len(e['claims']) > 1 else ' ')
                    + _join(fmt_id_display(c) for c in e['claims']))
            out.append(f"    {e['path']} line {e['line']}: {label(e['person'])} to "
                       f"{label(e['to']) if e['to'] else 'someone'}{kind}, {what}")
    if data.get('claim_link_edits'):
        out.append(f"  Claims that leave, taken off what stays ({len(data['claim_link_edits'])}):")
        for e in data['claim_link_edits']:
            where = f"{e['path']} line {e['line']}" if e['line'] else e['path']
            ids = _join(fmt_id_display(c) for c in e['ids'])
            whose = (f"claim {fmt_id_display(e['claim'])} " if e['claim']
                     else f"{label(e['source'])} ")
            out.append(f"    {where}: {whose}{e['field']}: loses {ids}")
    if data['list_edits']:
        out.append(f"  Entries taken off notes and stories ({len(data['list_edits'])}):")
        for e in data['list_edits']:
            what = 'becomes the plain name' if e['kind'] == 'value' else 'taken off'
            out.append(f"    {e['path']} line {e['line']}: {e['field']}: {label(e['id'])}, {what}")
    if data['links']:
        files = len({link['path'] for link in data['links']})
        out.append(f"  Links turned into plain names ({len(data['links'])} in {files} "
                   f"file{'s' if files != 1 else ''}):")
        for link in data['links']:
            where = f"    {link['path']} line {link['line']}: "
            if link['plain']:
                out.append(f"{where}{link['link']} -> {link['plain']}")
            else:
                out.append(f"{where}{link['link'].strip()} is taken out (the claim leaves)")
    if data['generated_lines']:
        out.append(f"  Generated lines naming them ({data['generated_lines']}): the next "
                   '`fha views refresh` rewrites them.')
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
    out.append(f"Reason: {data['reason']}")
    if applied:
        for missing in data.get('missing_documents') or ():
            out.append(f'  {missing} was not on disk, so there was nothing to move.')
        out.append(f"Done. Every move and every change is listed in {data['manifest']}, "
                   'with the claims that left, word for word.')
        if data.get('site_folders'):
            out.append('The family site drops them at its next build (`fha site`); a full '
                       'build (`fha site --full`) is due before you share it.')
        if data['generated_lines']:
            out.append('Run `fha views refresh` to rewrite the generated lines that still '
                       'name them.')
    else:
        out.append('Run the same command with --apply to do it. Nothing was written.')
    print('\n'.join(out))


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

The plan lists every person and record that would go, the records kept with
them taken off, each claim and event entry that changes, each link that
becomes a plain name (by file and line), each document file and its new
place, the photos left where they are, and any record they share with the
family. A person tied to root_person's family is refused unless you add
--despite-tie; the root person, the site's home and featured people and the
numbered direct line are never set aside.

--apply makes the plan again and carries it out: the records move to
set-aside/{date}_{name}/, their document files to documents/_set-aside/,
the records that stay are edited as the plan lists, and MANIFEST.md in the
folder lists every move and change. A failure or Ctrl+C puts everything
back. Photos never move.

If a run was cut off before it finished (a power cut, the window closed),
the next run says so, and --resume-undo puts everything back as it was."""


def _add_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument('ids', metavar='ID', nargs='*', help='p- and s- ids to set aside')
    p.add_argument('--group-of', metavar='P-ID', dest='group_of',
                   help='Everyone joined to this person by accepted family and tie relationships')
    p.add_argument('--from-file', metavar='FILE', dest='from_file',
                   help='A file with one p- or s- id on each line (# starts a comment)')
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
    # Not built yet: refused plainly, kept out of --help until they are.
    p.add_argument('--undo', metavar='FOLDER', help=argparse.SUPPRESS)
    p.add_argument('--list', action='store_true', dest='list_folders', help=argparse.SUPPRESS)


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
            result.add('info', 'Put back as it was before: '
                       + ', '.join(f'{f}/' for f in result.data['put_back'])
                       + '. Run the set-aside again when you are ready.')
        return _cmd_messages(result, use_json)
    journals = _unfinished(archive_root)
    if journals:
        # Whatever was asked, a run cut off part way is put right first.
        print(f'ERROR: {_unfinished_refusal(archive_root, journals).message}', file=sys.stderr)
        return EXIT_FAILURE
    for flag, given in (('--undo', getattr(args, 'undo', None)),
                        ('--list', getattr(args, 'list_folders', False))):
        if given:
            print(f'ERROR: {_NOT_BUILT.format(flag=flag)}', file=sys.stderr)
            return EXIT_FAILURE
    try:
        fha_config = load_fha_yaml(archive_root, strict=True)
    except FhaConfigError as e:
        print(f'ERROR: {e}', file=sys.stderr)
        return EXIT_FAILURE
    apply = bool(getattr(args, 'apply', False))
    try:
        result = run_set_aside(archive_root, fha_config, list(args.ids or ()),
                               group_of=args.group_of, from_file=args.from_file,
                               reason=args.reason, despite_tie=args.despite_tie, apply=apply)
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
