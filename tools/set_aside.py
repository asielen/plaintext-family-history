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
are, and any record the set shares with his family. This version shows the
plan only: nothing is written. Carrying it out (`--apply`) and putting it
back (`--undo`, `--list`) are not built yet, and say so.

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
  Interface
    _print_plan / _cmd_set_aside - render the Result (text or --json)
    register / _run / _standalone_main - CLI wiring
"""

from __future__ import annotations

import argparse
import collections
import contextlib
import io
import datetime
import json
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
    unreadable_dir_recorder,
    walk_files,
    _find_claims_block,
)

configure_utf8_stdout()

SET_ASIDE_DIR = 'set-aside'
DOCUMENTS_SET_ASIDE_DIR = '_set-aside'

# The record folders the plan reads. A folder under any of them that will
# not open means the plan would miss a claim, a list entry or a link.
_RECORD_DIRS = ('people', 'sources', 'events', 'notes', 'places')

# Event list fields the plan edits, and the record type each one holds.
_EVENT_LIST_FIELDS = (('subjects', 'P'), ('people', 'P'), ('sources', 'S'), ('claims', 'C'))

_REQUIRED_TABLES = ('persons', 'relationships', 'claims', 'claim_persons',
                    'sources', 'source_people')

_TOP_KEY_RE = re.compile(r'^([A-Za-z_][\w-]*):\s*(.*)$')
# A list item, indented or at the left edge (`people:` then `- [[p-…]]` is
# YAML too).
_LIST_ITEM_RE = re.compile(r'^\s*-\s+(.*?)\s*$')
_TO_LINE_RE = re.compile(r'^(?:\s*-\s+|\s+)to:\s*(.*?)\s*$')

_NOT_BUILT = ('{flag} is not built yet: this version of `fha set-aside` shows the plan '
              'only. Run it without {flag} to see what would be set aside. Nothing was '
              'written.')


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
                  reason: str | None = None, despite_tie: bool = False) -> Result:
    """Work out what setting these people and records aside would do, and
    return it as a Result. Reads only; nothing is written."""
    result = Result(data={'status': 'plan'})
    try:
        return _run(archive_root, fha_config, ids, group_of, from_file, reason,
                    despite_tie, result)
    except _Refused as e:
        return result_fail(result, e.status, e.message)


def _run(archive_root: Path, config: dict, ids, group_of, from_file, reason,
         despite_tie, result: Result) -> Result:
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
            | {s for d in documents_staying for s in d['used_by']}
            | {p for s in kept for c in s['claims_losing'] for p in c['keeps_tie']}
            | {p for s in family['shares'] for p in s['theirs'] + s['family']}
            | {h[k] for h in family.get('chain') or () for k in ('from', 'to')}
            | ({family['root']} if family['root'] else set()))},
    })
    return result


# ── Interface ────────────────────────────────────────────────────────────────

def _join(items: list[str]) -> str:
    return ', '.join(items)


def _print_plan(data: dict) -> None:
    names = data['names']

    def label(rid: str) -> str:
        return f'{names.get(rid, fmt_id_display(rid))} ({fmt_id_display(rid)})'

    out = [f"Plan (nothing is written yet). These would go to {data['folder']}/:"]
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
    out.append('This is the plan only: carrying it out (--apply) and undoing it are not built '
               'yet. Nothing was written.')
    print('\n'.join(out))


def _cmd_set_aside(result: Result, use_json: bool = False) -> int:
    if use_json:
        print(json.dumps(result.as_dict(), indent=2))
        return result.exit_code
    if not result.ok:
        for m in result.messages:
            print(f'ERROR: {m.text}', file=sys.stderr)
        return result.exit_code
    _print_plan(result.data)
    return result.exit_code


_CLI_DESCRIPTION = """\
Take people and records that do not belong out of the archive: a branch from
an online tree whose tie to the family was disproved. Shows the plan; nothing
is written.

  fha set-aside --group-of P-ID --reason "..."   Everyone tied to that person
  fha set-aside P-ID P-ID S-ID --reason "..."    These people and records
  fha set-aside --from-file FILE --reason "..."  The ids in a file, one a line

The plan lists every person and record that would go, the records kept with
them taken off, each claim and event entry that changes, each link that
becomes a plain name (by file and line), each document file and its new
place, the photos left where they are, and any record they share with the
family. A person tied to root_person's family is refused unless you add
--despite-tie; the root person, the site's home and featured people and the
numbered direct line are never set aside."""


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
    # Not built yet: refused plainly, kept out of --help until they are.
    p.add_argument('--apply', action='store_true', help=argparse.SUPPRESS)
    p.add_argument('--undo', metavar='FOLDER', help=argparse.SUPPRESS)
    p.add_argument('--list', action='store_true', dest='list_folders', help=argparse.SUPPRESS)


def register(subparsers: argparse._SubParsersAction) -> None:
    p = subparsers.add_parser(
        'set-aside',
        help='Plan taking people and records that do not belong out of the archive.',
        description=_CLI_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    _add_arguments(p)
    p.set_defaults(func=_run_set_aside)


def _run_set_aside(args: argparse.Namespace) -> int:
    for flag, given in (('--apply', getattr(args, 'apply', False)),
                        ('--undo', getattr(args, 'undo', None)),
                        ('--list', getattr(args, 'list_folders', False))):
        if given:
            print(f'ERROR: {_NOT_BUILT.format(flag=flag)}', file=sys.stderr)
            return EXIT_FAILURE
    archive_root = resolve_root_arg(args)
    if archive_root is None:
        return EXIT_FAILURE
    try:
        fha_config = load_fha_yaml(archive_root, strict=True)
    except FhaConfigError as e:
        print(f'ERROR: {e}', file=sys.stderr)
        return EXIT_FAILURE
    result = run_set_aside(archive_root, fha_config, list(args.ids or ()),
                           group_of=args.group_of, from_file=args.from_file,
                           reason=args.reason, despite_tie=args.despite_tie)
    return _cmd_set_aside(result, use_json=getattr(args, 'use_json', False))


def _standalone_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog='fha set-aside', description=_CLI_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    _add_arguments(parser)
    return _run_set_aside(parser.parse_args(argv))


if __name__ == '__main__':
    sys.exit(_standalone_main())
