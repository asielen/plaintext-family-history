#!/usr/bin/env python3
"""
places.py - fha places: place registry hygiene, recurrence detection, and
human-directed registry edits (TOOLING §10, SPEC §15).

  fha places lint [--root PATH]
  fha places candidates [--root PATH] [--threshold N] [--include-suggested]
                        [--register [--dry-run]]
  fha places candidates --unsettled [--threshold N] [--include-suggested]
  fha places candidates --person P-id [--include-suggested]
  fha places link [--apply] [--root PATH]
  fha places geocode [--place L-id] [--all] [--offline] [--root PATH]
  fha places set l-id [--coords "LAT, LON"] [--kind WORD] [--aka NAME]... [--history "PERIOD | HIERARCHY"]...
  fha places note l-id --text TEXT [--dry-run]
  fha places page l-id [--dry-run]

`fha places lint` checks `places/places.yaml` (via the index's `places`/
`place_names`/`place_history` tables) plus `claims.place_id` for registry
hygiene:
  - orphan L-ids referenced by a claim's `place_id` but absent from the registry
  - duplicate place names (case-folded across `name` + `alt_names`)
  - dangling `within:` links (target L-id not in the registry)
  - cyclic `within:` chains
  - a `within:` link whose source is itself a settlement - i.e. it is already
    the target of some other place's `within:` link, so it cannot also point
    further up the containment chain (SPEC §15: settlement-to-jurisdiction
    links live only in dated `history:` strings, never in `within:`)
  - a place with no coordinates whose hierarchy stops before a country, so
    the site cannot say where it is
  - one level (a county, a country) written two ways in the hierarchies

`fha places candidates` is the recurrence detector (TOOLING §10), sibling to
`fha cooccur`: distinct *unlinked*, active (accepted, or looked at and still open) claim
`place_text` values (no `place_id`) are normalized (case-fold, punctuation, whitespace, St/Street and Co/County
expansion) and clustered by a sorted token-set key so word-order variants and
abbreviation variants land in the same group; groups with >= `--threshold`
(default 3) occurrences are surfaced with their claim count and EDTF date
spread. `--include-suggested` widens the status filter to also count
`status: suggested` claims - off by default (a still-unreviewed claim might
be disputed away before it becomes fact), meant for a one-time backlog scan
right after a fresh `fha gedcom import` (which mints everything as
`suggested`), not everyday use. A second, independent detector clusters
geotagged photos (`.cache/photos.sqlite`) that have no known place within
~150m of them.

`fha places candidates --unsettled` is the same place names put in the order a
reader is hurt by them, for settling which names mean one place: first the
names that make two accepted records of one birth, baptism, death, burial or
marriage disagree, then the names those records could not be compared on, then
the rest by count. One-offs are listed too (the threshold is 1 unless given),
each with every wording it covers, its claims, the person and the other
record. The records are held together by the rule `fha compare` and the site
use (`_lib.fact_rules_out`), on the place alone, so a difference in dates
never puts a name on the list. It reads only.

`fha places candidates --person P-id` lists the places on one person's facts in
date order, the pairs that may be one place (names alike, or a home inside the
years of another), and other people's unlinked facts with the same words or in
the same records, so settling one page settles theirs with it. It reads only.

`fha places link` applies the write-time rule (SPEC §15) to claims written
before their place was registered: a claim whose `place_text` fits exactly
one registered place (its name or an alt name, or a first part naming the
place with every other part in its hierarchy) gains a `place:` line. Dry run
by default; `--apply` writes. `fha places candidates --register` registers a
place for every cluster at once, with coordinates, hierarchy and spellings
from the GeoNames data already saved, after one yes for the whole list, and
links the clusters' claims. Both add one `place:` line per claim and nothing
else (`_lib.add_places_to_claims`), each record rewritten atomically, and a
failure partway puts every file back.

`fha places geocode` (TOOLING §10) fills in `coords` for registry places that
lack them, plus a missing county, state or country in `hierarchy` and GeoNames'
spellings as `alt_names`, from the **GeoNames** export saved in
`.cache/geonames/`: the country/state/county name files and one dump per
country the registry names, downloaded once (never with `--offline`), filtered
to towns and divisions and cached as SQLite. No live API. A place's name is
looked up in its countries and every other part of its hierarchy must be the
candidate's commune, county, state or country; only a *single* fitting
candidate is proposed (place identity is a research judgment, not a string
match). Every proposal is shown in one table with one `[y/N]`; a yes writes
them all in one atomic rewrite. Places with several candidates list each with
its `fha places set --coords` command. A place that has coordinates and whose
hierarchy stops before a country is looked up the other way round: the
nearest town in the saved data that fits the words already there gives the
county, state and country, and the coordinates stay as they are. Writes edit `places/places.yaml`
surgically (the matched blocks only) so hand comments and unrelated entries
survive without needing `ruamel.yaml`.

`fha places set` / `fha places note` are the human-directed registry edits the
workbench place page drives: coordinates, the also-known-as list, the dated
names-over-time entries (each a FULL per-field replace), and a dated research
note appended to `notes:`. Same surgical one-block writes as geocode; no [y/N]
gate because the values are the human's own, previewed and applied by them
(see the write-backs section comment for how this satisfies the AGENTS.md
coordinate-confirmation rule).

CODE MAP
--------
  Lint
    _within_map, _lint_orphan_place_ids, _lint_duplicate_names,
    _lint_dangling_within, _lint_cyclic_within, _lint_within_on_settlement
    _saved_country_names                   : country names in the saved GeoNames data
    _lint_short_trails, _lint_two_spellings : PL007 and PL008
    _first_ten                             : a long list cut, with its count
    run_lint

  Candidates
    _expand_abbreviations, _candidate_key  - normalization for clustering
    _place_text_candidates                 - unlinked place_text clusters
    _haversine_meters, _gps_clusters        - photo-GPS clusters
    run_candidates
    _place_pairs                           - records of one fact whose places disagree or
                                             could not be compared
    run_unsettled, _print_unsettled        - --unsettled: names in the order readers meet them
    _why_alike, _stays_inside              : what makes two places a pair to look at
    _person_place_groups, _alike_pairs     : one person's places, and those pairs
    _also_elsewhere                        : other people's facts with the same words
    run_person_places, _print_person_places : --person, the places on one person's facts

  Geocode
    _fold, _geo_key, _hierarchy_parts      : name comparison forms; hierarchy split
    GeoRow, _is_site, _feature_rank        : one GeoNames feature, and its level
    _fetch_url                             : the one network call (download to .part, rename)
    _read_country_info, _open_gazetteer_db,
    _import_admin_codes, _import_country   : GeoNames files to .cache/geonames/gazetteer.sqlite
    _Gazetteer                             : lookups: names, divisions, labels, descriptions
    _place_name_and_context, _place_countries : what to look up, and in which countries
    _is_general_name                       : a country or region by name needs no coordinates
    _city_country                          : a lone country name that is also its capital city
    _says_division, _skipped_levels        : tie-break helpers
    _match_place                           : name+hierarchy to hit / ambiguous / partial / none
    _filled_hierarchy, _proposed_alt_names : what a hit adds besides coordinates
    _locate_place_block                    : one `- id:` block's line span (shared grammar)
    _value_is_empty, _apply_geocode_to_yaml : surgical places.yaml block edit
    _place_spans, _place_block_end         : every block's span in one pass, for a batch
    _geocode_registry, _geocode_edits      : every proposal written in, and checked
    _geocode_split                         : the proposals that can be written, and why not the rest
    _place_block_text                      : block snapshot, rechecked after the yes
    _hierarchy_is_one_plain_line           : is a hierarchy safe to rewrite (no comment)
    _prepare_gazetteer, _load_countries    : download/import what the places need
    _registry_country_spellings,
    _registry_division_spellings,
    _own_spellings                         : write a country, state or county the registry's way
    _trail_from_coords, _trail_lines,
    _either_lines                          : county, state, country from coordinates
    _country_code                          : the country `--country` names
    _proposal_table, run_geocode           : one table, one yes, one atomic write

  Link and register (claims gain place:)
    _claim_source_paths                    : where each claim lives (from the index)
    _plan_claim_links                      : every place: line, planned per record before any write
    _write_all_or_nothing, _failed_write_message : per-file atomic writes, put back on failure,
                                             naming any file that could not be put back
    run_link                               : fha places link: the write-time rule over old claims
    _appended_registry                     : new entries at the registry's end, checked
    _new_place_block, _register_table      : a new places.yaml block; the one list shown
    run_register_candidates                : fha places candidates --register: one list, one yes

  Place page (page)
    run_place_page                         - scaffold a place's page, or turn its generated
                                             note into one (SPEC §15); builders in _lib

  Registry write-backs (set / note)
    _key_span, _set_block_key              - one key's span within a block; replace/insert
    _bracket_list                          - a list written in brackets, and its comments
    _note_text_problem                     - a pasted note the file cannot hold, said plainly
    _same_note, _entry_field               - what an edit must leave, for the check every
                                             write passes (_lib.places_registry_edit_problem)
    _list_lines, _history_value            - a list's new lines, kept entries word for word
    _history_period                        - a period, open at one end or not, as stored
    _names_of_other_places                 - new alternate names another place answers to
    _parse_coords_text, _parse_history_lines - human-typed field values → stored shapes
    _parse_coords_detail, _parse_coord_half - decimal or degrees-minutes-seconds coordinates
    _place_write_result, _finish_place_write - shared head (validate/read) and tail (diff/write)
    run_place_set                          - coords / alt_names / history, full per-field replace
    run_place_note                         - dated research note appended to notes:
    run_place_edit_note                    - rewrite ONE notes: entry (matched by exact text)

  CLI
    _cmd_places_lint, _cmd_places_candidates, _cmd_places_link, _cmd_places_geocode,
    _cmd_places_set, _cmd_places_note, _cmd_places_page, register, _standalone_main
"""

from __future__ import annotations

import argparse
import datetime
import difflib
import io
import os
import re
import shutil
import sqlite3
import sys
import urllib.request
import zipfile
import zlib
from collections.abc import Iterable
from dataclasses import dataclass, replace
from math import atan2, cos, floor, radians, sin, sqrt
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import yaml

from _lib import (
    write_through_index,  # `places link` writes source records the index can re-read (#658)
    index_after_write,    # set/note/edit-note: the index reads places.yaml itself (#699)
    PARKED_CLAIM_SQL,
    PLACES_AGREE,
    PLACES_DISAGREE,
    PLACES_NOT_COMPARED,
    PlaceReader,
    claim_role_pairs,
    compare_claim_places,
    fact_rules_out,
    spouse_parties,
    vital_subjects,
    PLACE_DIVISION_WORDS,
    PlaceLevels,
    PLACE_STATE_UNITS,
    _UNIT_SHORT,
    _UNIT_WORDS,
    _written_state,
    place_is_at_sea,
    place_trail_reaches_country,
    _written_country,
    _place_levels_of,
    _PlaceLevels,
    claim_place_parts,
    claim_subjects,
    sqlite_readonly_uri,
    _names_a_county,
    add_places_to_claims,
    fold_place_words,
    match_place_text_to_registry,
    mint_ids,
    place_part_key,
    place_first_key,
    places_registry_edit_problem,
    prepare_place_registry,
    read_places_registry,
    indexed_places,
    is_owned_place_note,
    is_place_page,
    is_place_page_file,
    link_writer,
    place_facts_region_body,
    place_note_stem,
    place_page_list_bodies,
    render_place_page,
    GeneratedRegionStamps,
    PLACE_FACTS_REGION,
    PLACE_PAGE_LIST_REGIONS,
    resync_place_page_rows,
    catch_up_place_pages,
    place_page_only_changes,
    configure_utf8_stdout,
    EXIT_CLEAN,
    EXIT_ERRORS,
    EXIT_FAILURE,
    EXIT_WARNINGS,
    Finding,
    FhaConfigError,
    Result,
    edtf_bounds,
    format_date_spread,
    expand_place_abbreviations,
    fmt_id_display,
    format_edtf_error,
    id_type_of,
    is_valid_id,
    load_fha_yaml,
    normalize_date,
    normalize_id,
    normalize_place_text,
    open_index_db,
    photoindex_status,
    place_text_cluster_key,
    read_text_exact,
    reapply_newline,
    resolve_root_arg,
    result_fail,
    match_log_entry,
    split_log_entries,
    write_text_exact_atomic,
    yaml_inline,
    safe_load_yaml,
    shell_quote,
    fha_launcher,
    to_undo,
    place_kind_key,
    place_kind_text,
    place_kind_words,
)
from _lib import add_no_wait_argument, heavy_command  # one long run at a time

configure_utf8_stdout()

_LINT_REQUIRED_TABLES = ('places', 'place_names', 'place_history', 'claims')
_CANDIDATES_REQUIRED_TABLES = ('claims', 'places')
_UNSETTLED_REQUIRED_TABLES = ('claims', 'places', 'place_names', 'place_history',
                              'claim_persons', 'persons')
_GEOCODE_REQUIRED_TABLES = ('places', 'place_names')
_PAGE_REQUIRED_TABLES = ('places', 'place_names', 'place_history', 'claims',
                         'claim_persons', 'persons', 'sources')

_GPS_CLUSTER_RADIUS_M = 150.0
_EARTH_RADIUS_M = 6371000.0


# ── Lint ──────────────────────────────────────────────────────────────────────

def _lint_orphan_place_ids(conn: sqlite3.Connection) -> list[Finding]:
    known = {row['id'] for row in conn.execute('SELECT id FROM places')}
    findings = []
    seen: set[str] = set()
    for row in conn.execute(
        "SELECT id, place_id FROM claims WHERE place_id IS NOT NULL AND place_id != ''"
    ):
        pid = normalize_id(row['place_id'])
        if pid and pid not in known and pid not in seen:
            seen.add(pid)
            findings.append(Finding(
                'E', 'PL001', 'places/places.yaml',
                f'Claim {fmt_id_display(row["id"])} references unknown place {fmt_id_display(pid)}',
            ))
    return findings


def _lint_duplicate_names(conn: sqlite3.Connection) -> list[Finding]:
    names_by_key: dict[str, set[str]] = {}
    for row in conn.execute('SELECT id, name FROM places WHERE name IS NOT NULL'):
        key = normalize_place_text(row['name'])
        if key:
            names_by_key.setdefault(key, set()).add(row['id'])
    for row in conn.execute('SELECT place_id, alt_name FROM place_names WHERE alt_name IS NOT NULL'):
        key = normalize_place_text(row['alt_name'])
        if key:
            names_by_key.setdefault(key, set()).add(row['place_id'])

    findings = []
    for key, place_ids in sorted(names_by_key.items()):
        if len(place_ids) > 1:
            ids_display = ', '.join(fmt_id_display(p) for p in sorted(place_ids))
            findings.append(Finding(
                'W', 'PL002', 'places/places.yaml',
                f'Duplicate place name {key!r} shared by {ids_display}',
            ))
    return findings


def _within_map(conn: sqlite3.Connection) -> tuple[dict[str, str | None], list[Finding]]:
    """
    Build {place_id: normalized within: target or None}, flagging (PL006)
    any `within:` value that isn't a string (e.g. a YAML scalar like `within:
    123`) instead of letting normalize_id's `.strip()` raise.
    """
    rows: dict[str, str | None] = {}
    findings: list[Finding] = []
    for row in conn.execute('SELECT id, within FROM places'):
        raw = row['within']
        if raw is None or raw == '':
            rows[row['id']] = None
        elif isinstance(raw, str):
            rows[row['id']] = normalize_id(raw) or None
        else:
            findings.append(Finding(
                'E', 'PL006', 'places/places.yaml',
                f'{fmt_id_display(row["id"])} has a non-string within: value ({raw!r}) - within: must be an L-id string',
            ))
            rows[row['id']] = None
    return rows, findings


def _lint_dangling_within(rows: dict[str, str | None]) -> list[Finding]:
    known = set(rows.keys())
    findings = []
    for pid, target in sorted(rows.items()):
        if target and target not in known:
            findings.append(Finding(
                'E', 'PL003', 'places/places.yaml',
                f'{fmt_id_display(pid)} has a dangling within: link to unknown place {fmt_id_display(target)}',
            ))
    return findings


def _lint_cyclic_within(rows: dict[str, str | None]) -> list[Finding]:
    findings = []
    reported: set[frozenset[str]] = set()
    for start in sorted(rows.keys()):
        visited: list[str] = []
        seen: set[str] = set()
        cur: str | None = start
        while cur is not None and cur in rows:
            if cur in seen:
                cycle = visited[visited.index(cur):]
                key = frozenset(cycle)
                if key not in reported:
                    reported.add(key)
                    chain = ' -> '.join(fmt_id_display(p) for p in cycle + [cur])
                    findings.append(Finding(
                        'E', 'PL004', 'places/places.yaml',
                        f'Cyclic within: chain: {chain}',
                    ))
                break
            seen.add(cur)
            visited.append(cur)
            cur = rows.get(cur)
    return findings


def _lint_within_on_settlement(rows: dict[str, str | None]) -> list[Finding]:
    """
    A place that is itself the target of another place's `within:` link has
    been established as a containing settlement (something physically inside
    it); SPEC §15 says settlement-to-jurisdiction containment is never
    expressed via `within:` (only via dated `history:` strings), so that same
    place carrying its own outward `within:` link is invalid.
    """
    targets = {target for target in rows.values() if target}
    findings = []
    for pid, target in sorted(rows.items()):
        if target and pid in targets:
            findings.append(Finding(
                'E', 'PL005', 'places/places.yaml',
                f'{fmt_id_display(pid)} is itself a within: target (a settlement) but also '
                f'links within: {fmt_id_display(target)} - settlement-to-jurisdiction containment '
                'belongs in history:, not within:',
            ))
    return findings


# Of PL007 and PL008 each, how many a plain run prints; `--all` prints all.
_LINT_SHOWN = 10


def _saved_country_names(archive_root: Path) -> set[str]:
    """The folded country names in the saved GeoNames data, or none: they
    make a hierarchy ending in a country's name in its own language as
    complete as one ending "Poland"."""
    gdir = archive_root / '.cache' / 'geonames'
    names: set[str] = set()
    try:
        names |= set(_read_country_info(gdir / 'countryInfo.txt')[0])
    except (OSError, UnicodeDecodeError):
        pass
    if (gdir / _GAZETTEER_DB).is_file():
        try:
            conn = sqlite3.connect(sqlite_readonly_uri(gdir / _GAZETTEER_DB), uri=True)
            try:
                names |= {r[0] for r in conn.execute(
                    'SELECT DISTINCT key FROM names WHERE gid IN (SELECT gid FROM features '
                    "WHERE fclass = 'A' AND fcode LIKE 'PCL%')")}
            finally:
                conn.close()
        except sqlite3.Error:
            pass
    return names


def _needs_trail(row, known: set[str]) -> bool:
    """Whether a place does not say its country and should. A historic
    region on its own ("Galicia") lies in several countries now, and a place
    at sea in none."""
    if (place_trail_reaches_country(row['name'], row['hierarchy'], row['kind'], known)
            or place_is_at_sea(row['name'], row['hierarchy'])):
        return False
    words = _hierarchy_parts(row['hierarchy'] or row['name'])
    return len(words) != 1 or _geo_key(words[0]) not in _HISTORIC_REGIONS


def _lint_short_trails(conn: sqlite3.Connection, within: dict[str, str | None],
                       known: set[str]) -> list[Finding]:
    """PL007: a place with neither a hierarchy up to a country nor
    coordinates. The site lists such a place under "Other places", away from
    its county. A place inside another is where that one is, so only the
    outermost is named and settling it settles every place inside."""
    findings = []
    for row in conn.execute('SELECT id, name, hierarchy, kind, lat, lon FROM places ORDER BY id'):
        if (within.get(row['id']) in within or None not in (row['lat'], row['lon'])
                or not _needs_trail(row, known)):
            continue
        pid = fmt_id_display(row['id'])
        has = (f'its hierarchy "{row["hierarchy"]}" stops before a country'
               if _hierarchy_parts(row['hierarchy']) else 'it has no hierarchy')
        findings.append(Finding(
            'W', 'PL007', 'places/places.yaml',
            f'{row["name"] or "A place with no name"} ({pid}) does not say which country it is in: '
            f'{has}, and it has no coordinates. Either finish its `hierarchy:` up to the country '
            '(Fairview, Breton County, Kansas, USA), or give it coordinates with '
            f'`fha places set {pid} --coords "LAT, LON"` and run '
            f'`fha places geocode --place {pid} --country COUNTRY`, naming the country they are '
            'in, which looks up the state and county of the nearest town.'))
    return findings


def _lint_two_spellings(archive_root: Path, conn: sqlite3.Connection) -> list[Finding]:
    """PL008: one level written two ways, which shows a reader one county
    twice (`_lib.PlaceLevels` says when two spellings are one level)."""
    findings = []
    with PlaceLevels(indexed_places(conn) or [],
                     archive_root / '.cache' / 'geonames' / _GAZETTEER_DB) as levels:
        for group in levels.spelled_twice():
            said = []
            for i, (text, ids) in enumerate(group['spellings']):
                which = ''
                if i:
                    which = ': ' + ', '.join(fmt_id_display(x) for x in ids[:5])
                    which += f' and {len(ids) - 5} more' if len(ids) > 5 else ''
                said.append(f'"{text}" ({_plural(len(ids), "place")}{which})')
            where = f' in {", ".join(group["under"])}' if group['under'] else ''
            findings.append(Finding(
                'W', 'PL008', 'places/places.yaml',
                f'One place{where} is written {len(said)} ways in the hierarchies: '
                f'{", ".join(said)}.'
                + (' GeoNames lists these names as one place.' if group['by_geonames'] else '')
                + ' Pick one and write it the same in each `hierarchy:`; the assistant does this '
                'when you say "clean up my place names" (the normalize-places skill). A name it '
                'had in the past goes in `history:`.'))
    return findings


def _first_ten(findings: list[Finding], show_all: bool) -> list[Finding]:
    """A long list of one warning cut to its first ten, with the count."""
    if show_all or len(findings) <= _LINT_SHOWN:
        return findings
    return findings[:_LINT_SHOWN] + [Finding(
        'W', findings[0].code, 'places/places.yaml',
        f'{len(findings)} warnings like these in all; the first {_LINT_SHOWN} are above. '
        '`fha places lint --all` lists every one.')]


def run_lint(archive_root: Path, *, show_all: bool = False) -> Result:
    """Lint the place registry; return a Result.

    `data` is {'status': 'ok'|'failed', 'findings': [Finding, ...]}.  Result
    exposes dict-style access (_lib.py), so callers keep reading
    `result['findings']` unchanged.

    `exit_code` is derived from the findings' severities right here (any E ->
    EXIT_ERRORS, else any finding -> EXIT_WARNINGS, else EXIT_CLEAN) so a
    headless caller reading Result.exit_code sees the same verdict the CLI
    exits with - the CLI renders findings and returns this code unchanged.
    """
    conn = open_index_db(archive_root, _LINT_REQUIRED_TABLES)
    if conn is None:
        return Result(ok=False, exit_code=EXIT_FAILURE,
                      data={'status': 'failed', 'findings': []})

    try:
        findings: list[Finding] = []
        findings += _lint_orphan_place_ids(conn)
        findings += _lint_duplicate_names(conn)
        rows, within_findings = _within_map(conn)
        findings += within_findings
        findings += _lint_dangling_within(rows)
        findings += _lint_cyclic_within(rows)
        findings += _lint_within_on_settlement(rows)
        findings += _first_ten(
            _lint_short_trails(conn, rows, _saved_country_names(archive_root)), show_all)
        findings += _first_ten(_lint_two_spellings(archive_root, conn), show_all)
    except sqlite3.OperationalError:
        print(
            'ERROR: .cache/index.sqlite is unreadable or has an incompatible schema. '
            'Run `fha index` to rebuild.',
            file=sys.stderr,
        )
        return Result(ok=False, exit_code=EXIT_FAILURE,
                      data={'status': 'failed', 'findings': []})
    finally:
        conn.close()

    if any(f.severity == 'E' for f in findings):
        exit_code = EXIT_ERRORS
    elif findings:
        exit_code = EXIT_WARNINGS
    else:
        exit_code = EXIT_CLEAN
    return Result(exit_code=exit_code, data={'status': 'ok', 'findings': findings})


# ── Candidates: place-text clustering ──────────────────────────────────────────

# `_expand_abbreviations`/`_candidate_key` moved to `_lib.py` as
# `expand_place_abbreviations`/`place_text_cluster_key` (issue #79 point 3):
# `fha claim`'s write-time registry lookup needs this exact normalization too
# (a write-time auto-attach and this file's own clustering must never
# disagree about what counts as "the same place"), and tools never import
# tools (TOOLING §15) - _lib is the one place both can share it from. Kept
# as thin aliases here so this file's own call sites below, and any test
# importing `places._expand_abbreviations`/`places._candidate_key`, are
# unchanged.
_expand_abbreviations = expand_place_abbreviations
_candidate_key = place_text_cluster_key


def _place_text_candidates(
    conn: sqlite3.Connection, threshold: int, *, include_suggested: bool = False,
) -> list[dict]:
    """Cluster distinct unlinked `place_text` values into candidate groups.

    Normal use (the everyday `fha places candidates`/`fha report` §6b view)
    scopes to ACTIVE claims only - `accepted`, plus `suggested` claims a
    reviewer already looked at (a `reviewed:` date, SPEC §8.1) - deliberately
    excluding never-reviewed `suggested`: a still-unreviewed claim's `place_text` might be
    disputed away by the human before it ever becomes a fact worth a
    registry entry, so folding it into "here is what your archive actually
    says" would overstate the case.

    `include_suggested=True` widens the status filter to also count
    `suggested` claims (Codex review, PR #150, following issue #79 point 4).
    This exists for exactly one caller today: the setup-interview skill's
    one-time, pre-family-interview backlog check. `fha gedcom import` - an
    order this project's own docs sanction running BEFORE that interview -
    mints every claim at `status: suggested`, so a fresh import with a real
    place-text backlog and zero registered places produced ZERO candidate
    clusters under the accepted-or-reviewed-only filter, silently missing
    the exact scenario that check exists to catch. Widening is safe there
    because that check is a one-time informational scan ("is there a
    backlog worth an interruption"), not a "confirmed data" report - it
    never counts as ground truth and never itself decides anything. The
    flag is opt-in and defaults to the normal, conservative scope so every
    other caller (this file's own CLI default, `fha report`) is unaffected.
    """
    status_filter = ("c.status IN ('accepted', 'suggested')" if include_suggested
                     else f"(c.status = 'accepted' OR {PARKED_CLAIM_SQL})")
    rows = conn.execute(
        f"""
        SELECT id, place_text, date_edtf FROM claims c
        WHERE (place_id IS NULL OR place_id = '')
          AND place_text IS NOT NULL AND place_text != ''
          AND {status_filter}
        """,
    ).fetchall()

    groups: dict[str, dict] = {}
    for row in rows:
        key = _candidate_key(row['place_text'])
        if not key:
            continue
        group = groups.setdefault(key, {'labels': {}, 'claim_ids': [], 'date_bounds': []})
        group['labels'][row['place_text']] = group['labels'].get(row['place_text'], 0) + 1
        group['claim_ids'].append(row['id'])
        if row['date_edtf']:
            group['date_bounds'].append(edtf_bounds(row['date_edtf']))

    out = []
    for key, group in groups.items():
        if len(group['claim_ids']) < threshold:
            continue
        label = max(group['labels'].items(), key=lambda kv: kv[1])[0]
        date_min, date_max = _known_date_spread(group['date_bounds'])
        out.append({
            'label': label,
            'key': key,
            'wordings': sorted(group['labels'].items(), key=lambda kv: (-kv[1], kv[0])),
            'claim_ids': sorted(group['claim_ids']),
            'claim_count': len(group['claim_ids']),
            'date_min': date_min,
            'date_max': date_max,
        })

    out.sort(key=lambda g: (-g['claim_count'], g['label']))
    return out


_OPEN_LOW = '0001-01-01'
_OPEN_HIGH = '9999-12-31'


def _known_date_spread(bounds: list) -> tuple[str | None, str | None]:
    """The earliest and latest dates a place's claims actually name.

    `edtf_bounds` writes an open side as a sentinel ('0001-01-01' for
    "before 1900", '9999-12-31' for "after 1920"). Those are not dates, so
    they never reach the spread line. Dropping them from each side
    separately (the #218 audit fix) turned "before 1900" plus "after 1920"
    into a spread that ran backwards, 1920-01-01/1900-12-31 (Codex, #218).
    Each claim's open side now stands in for its known side instead, so the
    spread always runs forward over the dates the claims name. A side is
    left open (None, shown "from …" / "up to …") only when EVERY dated
    claim is open on it, e.g. a place known only from "after" dates.
    """
    lows: list[str] = []
    highs: list[str] = []
    open_low = open_high = True
    for lo, hi in bounds:
        lo = lo if lo and lo != _OPEN_LOW else None
        hi = hi if hi and hi != _OPEN_HIGH else None
        if not lo and not hi:
            continue                     # undated: names no date at all
        open_low = open_low and lo is None
        open_high = open_high and hi is None
        lows.append(lo or hi)
        highs.append(hi or lo)
    if not lows:
        return None, None
    return (None if open_low else min(lows),
            None if open_high else max(highs))


# ── Candidates: GPS clustering ─────────────────────────────────────────────────

def _haversine_meters(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    phi1, phi2 = radians(lat1), radians(lat2)
    dphi = radians(lat2 - lat1)
    dlambda = radians(lon2 - lon1)
    a = sin(dphi / 2) ** 2 + cos(phi1) * cos(phi2) * sin(dlambda / 2) ** 2
    return 2 * _EARTH_RADIUS_M * atan2(sqrt(a), sqrt(1 - a))


# Two points further apart than this in latitude alone are more than
# `_GPS_CLUSTER_RADIUS_M` apart (0.002 of a degree is 222 metres).
_LAT_BAND_DEGREES = 0.002


def _lat_band(lat: float) -> int | None:
    """The strip of latitude a point lies in. None for a latitude that does
    not exist: the rule above does not hold there, so such a point is measured
    against every other."""
    return floor(lat / _LAT_BAND_DEGREES) if -90 <= lat <= 90 else None


def _by_lat_band(lats: list[float]) -> dict[int | None, list[int]]:
    """The positions in `lats`, by the strip each lies in."""
    bands: dict[int | None, list[int]] = {}
    for i, lat in enumerate(lats):
        bands.setdefault(_lat_band(lat), []).append(i)
    return bands


def _could_be_near(bands: dict[int | None, list[int]], lat: float) -> list[int]:
    """The positions that can lie within the cluster radius of `lat`, in their
    order: its own strip, the one on each side, and the latitudes that do not
    exist. Measuring only these keeps a library of tens of thousands of photos
    from being measured against every place and every other photo."""
    band = _lat_band(lat)
    keys = list(bands) if band is None else [band - 1, band, band + 1, None]
    return sorted(i for key in keys for i in bands.get(key, ()))


def _gps_clusters(
    archive_root: Path, fha_config: dict, known_coords: list[tuple[float, float]], threshold: int,
    photo_status: str | None = None,
) -> list[dict]:
    """
    Cluster geotagged photos (>= threshold within ~150m of each other) that
    have no known place within that same radius. Returns [] when the photo
    index is absent/unreadable/corrupt - this is an optional, best-effort
    detector, not a hard dependency (mirrors `fha packet --no-photos`'s
    treatment of an unusable photoindex as "skip", not "fail"). `photo_status`
    is `photoindex_status`'s answer when the caller already has it: finding it
    walks the whole photo library.
    """
    status = photo_status or photoindex_status(archive_root, fha_config)[0]
    if status in ('absent', 'unreadable'):
        return []
    if status == 'stale':
        print(
            'WARNING: photo index may be stale - skipping GPS cluster detection. '
            'Run `fha photoindex` to refresh.',
            file=sys.stderr,
        )
        return []

    db_path = archive_root / '.cache' / 'photos.sqlite'
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        # One row per group_id (preferring the primary variant) so front/
        # back/crop/copy variants of the same logical photo count once
        # toward the cluster threshold, matching the photoindex contract.
        by_group: dict[str, tuple[str, float, float]] = {}
        for row in conn.execute(
            'SELECT path, group_id, gps_lat, gps_lon FROM photos '
            "WHERE gps_lat IS NOT NULL AND gps_lon IS NOT NULL AND path NOT LIKE 'MISSING:%' "
            'ORDER BY group_id, is_primary DESC'
        ):
            by_group.setdefault(row['group_id'], (row['path'], row['gps_lat'], row['gps_lon']))
        points = list(by_group.values())
    except sqlite3.OperationalError:
        return []
    finally:
        conn.close()

    # Drop points already near a known place - only "no known L-id coords
    # nearby" photos are candidates for a *new* place.
    far_points = []
    known_bands = _by_lat_band([lat for lat, _lon in known_coords])
    for path, lat, lon in points:
        if any(_haversine_meters(lat, lon, *known_coords[i]) <= _GPS_CLUSTER_RADIUS_M
               for i in _could_be_near(known_bands, lat)):
            continue
        far_points.append((path, lat, lon))

    # Simple greedy clustering: each unclustered point seeds a cluster that
    # absorbs every remaining point within the radius of the seed.
    bands = _by_lat_band([lat for _path, lat, _lon in far_points])
    clustered: set[int] = set()
    clusters: list[list[tuple[str, float, float]]] = []
    for i, seed in enumerate(far_points):
        if i in clustered:
            continue
        cluster = [seed]
        for j in _could_be_near(bands, seed[1]):
            if j <= i or j in clustered:
                continue
            point = far_points[j]
            if _haversine_meters(seed[1], seed[2], point[1], point[2]) <= _GPS_CLUSTER_RADIUS_M:
                cluster.append(point)
                clustered.add(j)
        clusters.append(cluster)

    out = []
    for cluster in clusters:
        if len(cluster) < threshold:
            continue
        avg_lat = sum(p[1] for p in cluster) / len(cluster)
        avg_lon = sum(p[2] for p in cluster) / len(cluster)
        out.append({
            'paths': sorted(p[0] for p in cluster),
            'photo_count': len(cluster),
            'lat': avg_lat,
            'lon': avg_lon,
        })
    out.sort(key=lambda c: -c['photo_count'])
    return out


# ── Top-level query ───────────────────────────────────────────────────────────

def run_candidates(
    archive_root: Path, fha_config: dict, threshold: int = 3, *, include_suggested: bool = False,
    photo_status: str | None = None,
) -> Result:
    """
    Cluster unlinked place-text and GPS candidates; return a Result.

    `data` is {'status': 'ok'|'failed', 'groups': [str, ...],
    'place_text_groups': [dict, ...], 'gps_clusters': [dict, ...]}.  `groups` is a
    flat list of pre-formatted summary strings - the shape `fha report`'s §6b
    section expects (it just prints `f"- {g}"` for each).  Result exposes
    dict-style access (_lib.py), so callers keep reading `result['groups']`.

    `include_suggested` (Codex review, PR #150) widens the place-text
    clustering to also count `status: suggested` claims - see
    `_place_text_candidates`'s docstring for why this stays off by default
    (`fha report` and the plain CLI both leave it False) and who actually
    needs it on (the setup-interview skill's one-time pre-family-interview
    backlog scan, which runs right after a `fha gedcom import` that mints
    everything as `suggested`). GPS clustering is untouched either way - it
    has no claim `status:` to filter on.

    `photo_status` is `photoindex_status`'s answer when the caller already
    has it (`fha report` asks once for this and for its photo triage).
    """
    conn = open_index_db(archive_root, _CANDIDATES_REQUIRED_TABLES)
    if conn is None:
        return Result(ok=False, exit_code=EXIT_FAILURE, data={
            'status': 'failed', 'groups': [], 'place_text_groups': [], 'gps_clusters': []})

    try:
        place_text_groups = _place_text_candidates(conn, threshold, include_suggested=include_suggested)
        known_coords = []
        for row in conn.execute('SELECT lat, lon FROM places WHERE lat IS NOT NULL AND lon IS NOT NULL'):
            try:
                known_coords.append((float(row['lat']), float(row['lon'])))
            except (TypeError, ValueError):
                continue
    except sqlite3.OperationalError:
        print(
            'ERROR: .cache/index.sqlite is unreadable or has an incompatible schema. '
            'Run `fha index` to rebuild.',
            file=sys.stderr,
        )
        return Result(ok=False, exit_code=EXIT_FAILURE, data={
            'status': 'failed', 'groups': [], 'place_text_groups': [], 'gps_clusters': []})
    finally:
        conn.close()

    gps_clusters = _gps_clusters(
        archive_root, fha_config, known_coords, threshold, photo_status)

    groups = []
    for g in place_text_groups:
        spread = format_date_spread(g['date_min'], g['date_max'])
        groups.append(f"{g['label']} - {g['claim_count']} claim(s), {spread}")
    for c in gps_clusters:
        groups.append(
            f"GPS cluster near {c['lat']:.4f},{c['lon']:.4f} - {c['photo_count']} photo(s), no known place nearby"
        )

    return Result(exit_code=EXIT_CLEAN, data={
        'status': 'ok',
        'groups': groups,
        'place_text_groups': place_text_groups,
        'gps_clusters': gps_clusters,
    })


# ── Candidates: names in the order readers meet them (--unsettled, #942) ─────

# The facts whose records are held against each other. A person lives in many
# places, so two residences that differ are no question about a name.
_ONE_PLACE_TYPES = ('birth', 'baptism', 'death', 'burial', 'marriage')

_REST = 'rest'
_STANDING_ORDER = (PLACES_DISAGREE, PLACES_NOT_COMPARED, _REST)


def _place_pairs(conn: sqlite3.Connection) -> dict[str, list[dict]]:
    """{claim id: its pairs} for each unlinked accepted record whose place
    disagrees with, or could not be compared with, another record of the same
    fact of the same person.

    Dates are left out of every record compared: two birth years that cannot
    both be right would otherwise put a place name on the list that nobody
    needs to settle."""
    people: dict[str, list] = {}
    marks = ','.join('?' * len(_ONE_PLACE_TYPES))
    of_a_fact = (f"c.type IN ({marks}) AND c.status = 'accepted' "
                 "AND COALESCE(c.negated, 0) = 0")
    for row in conn.execute(
            f'SELECT cp.claim_id, cp.person_id, cp.role FROM claim_persons cp '
            f'JOIN claims c ON c.id = cp.claim_id WHERE {of_a_fact} '
            f'ORDER BY cp.claim_id, cp.position', _ONE_PLACE_TYPES):
        people.setdefault(row['claim_id'], []).append((row['person_id'], row['role']))

    facts: dict[tuple, list[dict]] = {}
    for row in conn.execute(
            f'SELECT c.id, c.type, c.place_id, c.place_text FROM claims c '
            f'WHERE {of_a_fact} ORDER BY c.id', _ONE_PLACE_TYPES):
        pairs = claim_role_pairs(people.get(row['id'], []))
        if not pairs or not (row['place_id'] or row['place_text']):
            continue
        rec = {'id': row['id'], 'type': row['type'], 'place_id': row['place_id'],
               'place_text': row['place_text'], 'date_min': None, 'date_max': None}
        if row['type'] == 'marriage':
            rec['couple'] = frozenset(spouse_parties(pairs))
            if len(rec['couple']) >= 2:
                # One entry per couple, so a wedding is not listed once per spouse.
                facts.setdefault(('marriage', rec['couple']), []).append(rec)
                continue
            # A spouse with no record here leaves no couple to go by: the two
            # records are then his alone, as `fha compare` and his page read them.
        subjects = vital_subjects(row['type'], pairs)
        if subjects is None:
            subjects = [pairs[0][0]] if len({pid for pid, _ in pairs}) == 1 else []
        for pid in subjects:
            facts.setdefault((row['type'], pid), []).append(rec)

    names = {r['id']: r['name'] for r in conn.execute('SELECT id, name FROM persons')}
    place_names = {r['id']: r['name'] for r in conn.execute('SELECT id, name FROM places')}

    def place_label(rec: dict) -> str:
        if rec['place_id']:
            name = place_names.get(rec['place_id']) or rec['place_text'] or 'a place'
            return f"{name} [{fmt_id_display(rec['place_id'])}]"
        return f"\"{rec['place_text']}\""

    places = PlaceReader(conn)
    out: dict[str, list[dict]] = {}
    for (ctype, whose), recs in facts.items():
        if len(recs) < 2 or all(r['place_id'] for r in recs):
            continue
        pids = sorted(whose) if isinstance(whose, frozenset) else [whose]
        rules_out = fact_rules_out(conn, recs, places)
        for i, a in enumerate(recs):
            for b in recs[i + 1:]:
                if a['place_id'] and b['place_id']:
                    continue
                standing = compare_claim_places(conn, a, b, places)
                if standing == PLACES_AGREE:
                    continue
                if standing == PLACES_DISAGREE and not rules_out(a, b):
                    standing = PLACES_NOT_COMPARED   # another record shows they may be one
                for mine, other in ((a, b), (b, a)):
                    if mine['place_id']:
                        continue
                    out.setdefault(mine['id'], []).append({
                        'standing': standing, 'type': ctype, 'person_id': pids[0],
                        'people': [(pid, names.get(pid) or pid) for pid in pids],
                        'claim_id': mine['id'], 'other_id': other['id'],
                        'other_place': place_label(other)})
    return out


def run_unsettled(archive_root: Path, threshold: int = 1, *,
                  include_suggested: bool = False) -> Result:
    """Every unlinked place name, the ones that cost a reader most first.

    `data` is {'status', 'groups': [dict, ...]}: the groups of
    `_place_text_candidates`, each with `standing` ('disagree',
    'not-compared' or 'rest') and `pairs`, the records that put it there."""
    conn = open_index_db(archive_root, _UNSETTLED_REQUIRED_TABLES)
    if conn is None:
        return Result(ok=False, exit_code=EXIT_FAILURE, data={'status': 'failed', 'groups': []})
    try:
        groups = _place_text_candidates(conn, threshold, include_suggested=include_suggested)
        pairs = _place_pairs(conn)
    except sqlite3.OperationalError:
        print('ERROR: .cache/index.sqlite is unreadable or has an incompatible schema. '
              'Run `fha index` to rebuild.', file=sys.stderr)
        return Result(ok=False, exit_code=EXIT_FAILURE, data={'status': 'failed', 'groups': []})
    finally:
        conn.close()

    for g in groups:
        mine = [p for cid in g['claim_ids'] for p in pairs.get(cid, [])]
        g['standing'] = next((s for s in _STANDING_ORDER
                              if any(p['standing'] == s for p in mine)), _REST)
        g['pairs'] = [p for p in mine if p['standing'] == g['standing']]
    groups.sort(key=lambda g: _STANDING_ORDER.index(g['standing']))   # stable: count order kept
    return Result(exit_code=EXIT_CLEAN, data={'status': 'ok', 'groups': groups})


# How many names of the last section the command prints before "and N more":
# an imported archive holds hundreds of one-offs that bother nobody yet.
_REST_SHOWN = 40


def _print_unsettled(groups: list[dict], show_all: bool = False) -> None:
    headings = {
        PLACES_DISAGREE: 'Names the records disagree over',
        PLACES_NOT_COMPARED: 'Names that could not be compared with another record of the same fact',
        _REST: 'Every other unlinked name, most used first',
    }
    if not groups:
        print('No unlinked place names to settle.')
        return
    for standing in _STANDING_ORDER:
        section = [g for g in groups if g['standing'] == standing]
        if not section:
            continue
        print(f'{headings[standing]} ({len(section)}):')
        shown = section if show_all or standing != _REST else section[:_REST_SHOWN]
        for g in shown:
            words = '; '.join(f'"{text}"' + (f' x{n}' if n > 1 else '') for text, n in g['wordings'])
            spread = format_date_spread(g['date_min'], g['date_max'])
            print(f"  {words} - {g['claim_count']} claim(s), {spread}")
            print(f"    claims: {', '.join(fmt_id_display(c) for c in g['claim_ids'])}")
            for p in g['pairs']:
                who = ' and '.join(f'{name} [{fmt_id_display(pid)}]' for pid, name in p['people'])
                print(f"    {p['type']} of {who}: {fmt_id_display(p['claim_id'])} beside "
                      f"{fmt_id_display(p['other_id'])}, {p['other_place']}")
        if len(shown) < len(section):
            print(f'  … and {len(section) - len(shown)} more. To see them all: '
                  f'{fha_launcher()} places candidates --unsettled --all')
        print()
    print('Listed only; nothing was written.')


# ── Candidates: the places on one person's facts (--person) ──────────────────

# Words that say what kind of place a name is, past the division words
# ("County") every comparison drops: "Dry Fork District" and "Dry Fork" can be
# the same place or a place and the area round it, and only a record can say.
_KIND_OF_PLACE_WORDS = PLACE_DIVISION_WORDS | {
    'district', 'township', 'twp', 'town', 'city', 'village', 'borough', 'precinct', 'area',
    'magisterial', 'hamlet', 'community'}
# Words too common in place names for two of them in common to mean anything.
_COMMON_NAME_WORDS = _KIND_OF_PLACE_WORDS | {
    'new', 'north', 'south', 'east', 'west', 'old', 'upper', 'lower', 'saint', 'of', 'the',
    'cemetery', 'church', 'school', 'hospital', 'memorial', 'high', 'street', 'avenue', 'road',
    'park', 'fort', 'mount', 'san', 'santa', 'los', 'las', 'la', 'el', 'de'}
_HOME_TYPES = ('residence', 'census')
_POSTCODE_RE = re.compile(r'\s+\d{5}(-\d{4})?(?=\s*(,|$))')
# A street address, and what its words are shortened to. "St." is spelled out
# as "saint" before it gets here.
_HOUSE_NUMBER_RE = re.compile(r'\d+[a-z]?$')
_STREET_WORDS = {'saint': 'street', 'ave': 'avenue', 'av': 'avenue', 'rd': 'road', 'dr': 'drive',
                 'ln': 'lane', 'blvd': 'boulevard', 'ct': 'court', 'pl': 'place', 'hwy': 'highway',
                 'n': 'north', 's': 'south', 'e': 'east', 'w': 'west'}
_IN_TWO_TOWNS = ', in two towns'
# Other people's facts printed under one pair before "and N more".
_ALSO_SHOWN = 10
# How near two spellings must be: "Fairvue" and "Fairview".
_SPELLING_RATIO = 0.8


def _written_levels(text: str) -> _PlaceLevels:
    """A place as a record writes it, in levels, without a postcode."""
    return _place_levels_of(claim_place_parts(_POSTCODE_RE.sub('', str(text or '').strip())))


def _names_several(text: str, levels: _PlaceLevels) -> bool:
    """Does the wording name more than one place ("Fairview and Lakeside,
    Kansas"), so that it cannot be another name for either? An "and" counts
    only in the first part, and not in a county or country: Trinidad and
    Tobago is one place, and so is King and Queen County."""
    if ';' in text or '/' in text:
        return True
    first = levels.below[0] if levels.below else ''
    return 'and' in first.split() and first != levels.county


def _why_alike(a: _PlaceLevels, b: _PlaceLevels) -> str | None:
    """Why two places may be one, in plain words, or None. A lead for somebody
    to check, so it asks for little: nothing that rules them out (another
    country, state or county) and names that share most of their words."""
    if not a.below or not b.below or a.below[0] in b.below[1:] or b.below[0] in a.below[1:]:
        return None     # no name to hold against the other, or one is inside the other
    # Kansas Territory and Kansas are one place at two dates.
    if any(x and y and x != y for x, y in (
            (a.country, b.country), (a.county, b.county),
            (a.state.removesuffix(' territory'), b.state.removesuffix(' territory')))):
        return None
    towns = [{part for part in x.below[1:] if part != x.county} for x in (a, b)]
    apart = _IN_TWO_TOWNS if all(towns) and not towns[0] & towns[1] else ''
    ours, theirs = a.below[0].split(), b.below[0].split()
    houses = [len(words) > 1 and bool(_HOUSE_NUMBER_RE.match(words[0])) for words in (ours, theirs)]
    if any(houses):
        same = all(houses) and len({' '.join(_STREET_WORDS.get(w, w) for w in words)
                                    for words in (ours, theirs)}) == 1
        return 'the same street address' + apart if same else None
    mine, other = ([w for w in words if w not in _KIND_OF_PLACE_WORDS] or words
                   for words in (ours, theirs))
    if mine == other:
        extra = [w for w in dict.fromkeys(ours + theirs) if (w in ours) != (w in theirs)]
        return (f'the same name apart from "{" ".join(extra).title()}"' if extra
                else 'the same name') + apart
    if a.alone or b.alone or not (a.state or a.country or b.state or b.country or set(a.below[1:]) & set(b.below[1:])):
        return None     # nothing says they are in one part of the world
    shared = [w for w in mine if w in other and w not in _COMMON_NAME_WORDS]
    if len(shared) >= 2:
        return f'both names have "{" ".join(shared).title()}" in them'
    x, y = ' '.join(mine), ' '.join(other)
    if not apart and x[0] == y[0] and min(len(x), len(y)) > 4 and (
            difflib.SequenceMatcher(None, x, y).ratio() >= _SPELLING_RATIO):
        return 'the spelling is close'
    return None


def _year(bound) -> int | None:
    return int(bound[:4]) if bound and bound not in (_OPEN_LOW, _OPEN_HIGH) else None


def _stays_inside(homes: list[tuple[int, int]], other: list[tuple[int, int]]) -> tuple | None:
    """The first of the `other` stays that falls between two of `homes`:
    (the home before, that stay, the home after), each (first year, last)."""
    for stay in other:
        before = [h for h in homes if h[0] < stay[0]]
        after = [h for h in homes if h[1] > stay[1]]
        if before and after:
            return max(before), stay, min(after, key=lambda h: h[1])
    return None


def _person_place_groups(conn: sqlite3.Connection, pids: list[str], status_filter: str) -> list[dict]:
    """The places on the facts that name these people, one entry for each
    registered place and for each unlinked name (its wordings together), in
    date order. A child's birth counts, since his page tells it too, but only
    a residence of his own is a home of his: a witness did not live there."""
    marks = ','.join('?' * len(pids))
    parties: dict[str, list[tuple[str, str]]] = {}
    for row in conn.execute(
            'SELECT claim_id, person_id, role FROM claim_persons WHERE claim_id IN '
            f'(SELECT claim_id FROM claim_persons WHERE person_id IN ({marks})) '
            'ORDER BY claim_id, position', pids):
        parties.setdefault(row['claim_id'], []).append((row['person_id'], row['role']))
    groups: dict[str, dict] = {}
    for row in conn.execute(
            'SELECT DISTINCT c.id, c.type, c.source_id, c.date_edtf, c.place_id, c.place_text, '
            'p.name, p.hierarchy FROM claims c JOIN claim_persons cp ON cp.claim_id = c.id '
            'LEFT JOIN places p ON p.id = c.place_id '
            f'WHERE cp.person_id IN ({marks}) AND {status_filter} AND COALESCE(c.negated, 0) = 0 '
            "AND (COALESCE(c.place_id, '') != '' OR COALESCE(c.place_text, '') != '') "
            'ORDER BY c.date_min, c.id', pids):
        linked = row['place_id'] or None
        words = '' if linked else _candidate_key(row['place_text'])
        if not (linked or words):
            continue
        # By levels: Kansas City, Missouri and Missouri City, Kansas are the
        # same words and two places.
        key = linked or _written_levels(row['place_text'])
        g = groups.setdefault(key, {
            'place_id': linked, 'key': key, 'name': row['name'] or row['place_text'] or linked,
            'hierarchy': row['hierarchy'], 'wordings': {}, 'claims': [], 'sources': set(),
            'bounds': [], 'homes': [], 'words': set()})
        g['words'].add(words)
        if row['place_text']:
            g['wordings'][row['place_text']] = g['wordings'].get(row['place_text'], 0) + 1
        g['claims'].append(row['id'])
        g['sources'].add(row['source_id'])
        if row['date_edtf']:
            bounds = edtf_bounds(row['date_edtf'])
            g['bounds'].append(bounds)
            first, last = _year(bounds[0]), _year(bounds[1])
            if (row['type'] in _HOME_TYPES and first and last and set(pids) & set(
                    claim_subjects(row['type'], claim_role_pairs(parties.get(row['id'], ()))))):
                g['homes'].append((first, last))
    for g in groups.values():
        g['date_min'], g['date_max'] = _known_date_spread(g.pop('bounds'))
        g['homes'].sort()
    return sorted(groups.values(), key=lambda g: (g['date_min'] or g['date_max'] or '9999', g['name']))


def run_person_places(archive_root: Path, person_id: str, *, include_suggested: bool = False) -> Result:
    """The places on one person's facts, the ones that may be one place, and
    who else's facts use the same words.

    Two names for one home read on a page as two homes. Across the whole
    archive a name used once is far down any list; on the one page it is
    plain to see. Settling it there helps others too: a fact naming several
    people is settled for all of them, and the same words on other people's
    facts are listed so they can be looked at with it.

    `data`: {'status', 'person': (id, name), 'places': the groups of
    `_person_place_groups`, 'pairs': [{'one', 'other': groups, 'why', 'kind':
    'alike' | 'overlap' | 'registered', 'between': the group inside the other's
    years or None, 'shared': [names], 'also': [other
    people's facts]}]}.
    It reads only and decides nothing."""
    def failed(text: str | None = None) -> Result:
        if text:
            print(f'ERROR: {text}', file=sys.stderr)
        return Result(ok=False, exit_code=EXIT_FAILURE, data={'status': 'failed', 'places': [], 'pairs': []})
    if id_type_of(person_id) != 'P' or not is_valid_id(person_id):
        return failed(f'"{person_id}" is not the ID of a person. It looks like p-de957bcda1.')
    conn = open_index_db(archive_root, _UNSETTLED_REQUIRED_TABLES)
    if conn is None:
        return failed()
    try:
        merged = {normalize_id(r['id']): normalize_id(r['merged_into']) for r in conn.execute(
            "SELECT id, merged_into FROM persons WHERE COALESCE(merged_into, '') != ''")}
        pid = normalize_id(person_id)
        for _step in merged:
            pid = merged.get(pid, pid)
        found = conn.execute('SELECT name FROM persons WHERE id = ?', (pid,)).fetchone()
        if found is None:
            return failed(f'{fmt_id_display(pid)} is not in the index. Check the ID, or run '
                          '`fha index` if the record is new.')
        pids = [pid]
        for one in pids:        # grows: a record merged into one merged into this one
            pids += [old for old, into in merged.items() if into == one and old not in pids]
        status_filter = ("c.status IN ('accepted', 'suggested')" if include_suggested
                         else f"(c.status = 'accepted' OR {PARKED_CLAIM_SQL})")
        groups = _person_place_groups(conn, pids, status_filter)
        pairs = _alike_pairs(conn, groups)
        _also_elsewhere(conn, pairs, set(pids), status_filter)
        for g in [*groups, *(pair['other'] for pair in pairs)]:
            g.pop('levels', None)
    except sqlite3.OperationalError:
        return failed('.cache/index.sqlite is unreadable or has an incompatible schema. '
                      'Run `fha index` to rebuild.')
    finally:
        conn.close()
    return Result(exit_code=EXIT_CLEAN, data={
        'status': 'ok', 'person': (pid, found['name']), 'places': groups, 'pairs': pairs})


def _alike_pairs(conn: sqlite3.Connection, groups: list[dict]) -> list[dict]:
    """The pairs of these places to look at: names alike, a home inside the
    years of another, and an unlinked name like a registered place that none of
    the person's facts is linked to."""
    reader = PlaceReader(conn)

    def levels(g: dict) -> _PlaceLevels:
        if g['place_id']:
            path = next(iter(reader.paths(g['place_id'])), ())
            # "Dry Creek District, Breton County" as the name of a place whose
            # path starts "Dry Creek District, Breton County, ...": once is enough.
            if any(path[0] == ' '.join(path[1:n]) for n in range(3, len(path) + 1)):
                path = path[1:]
            return _place_levels_of(path)
        return _written_levels(g['name'])

    def as_record(g: dict) -> dict:
        return {'place_id': g['place_id'], 'place_text': None if g['place_id'] else g['name']}

    # The other and older names the list of places has for each place.
    known: dict[str, list[str]] = {}
    for row in conn.execute('SELECT place_id, alt_name AS name FROM place_names '
                            'UNION SELECT place_id, hierarchy FROM place_history'):
        below = _written_levels(row['name']).below
        if below:
            known.setdefault(below[0], []).append(row['place_id'])

    def listed_name(a: dict, b: dict) -> str | None:
        for g, place in ((a, b), (b, a)):
            if (place['place_id'] and not g['place_id'] and g['levels'].below
                    and place['place_id'] in known.get(g['levels'].below[0], ())
                    and reader.compare(as_record(g), as_record(place)) == PLACES_AGREE):
                return 'the list of places has it as another or older name of that place'
        return None

    for g in groups:
        g['levels'] = levels(g)
        g['several'] = not g['place_id'] and _names_several(g['name'], g['levels'])
    pairs: list[dict] = []
    for i, a in enumerate(groups):
        for b in groups[i + 1:]:
            if a['several'] or b['several']:
                continue
            between = None      # the home that falls inside the other's years
            why, kind = listed_name(a, b) or _why_alike(a['levels'], b['levels']), 'alike'
            agree = reader.compare(as_record(a), as_record(b)) == PLACES_AGREE
            if agree and (not why or (a['place_id'] and b['place_id'])):
                continue        # one is inside the other
            if not why and not any(x['levels'].below and x['levels'].below[0] in y['levels'].below[1:]
                                   for x, y in ((a, b), (b, a))):
                for home, other in ((a, b), (b, a)):
                    inside = _stays_inside(home['homes'], other['homes'])
                    if inside:
                        before, stay, after = inside
                        why = f'a home at {other["name"]} in {_years(stay)} falls '
                        if before == after:
                            why += f'inside {home["name"]} in {_years(before)}'
                        else:
                            why += f'between {home["name"]} in {_years(before)} and in {_years(after)}'
                        kind, between = 'overlap', other
                        break
            if why:
                pairs.append({'one': a, 'other': b, 'why': why, 'kind': kind, 'between': between})
    here = {g['place_id'] for g in groups if g['place_id']}
    unlinked = [g for g in groups if not g['place_id'] and not g['several']]
    if unlinked:
        for row in conn.execute('SELECT id, name, hierarchy FROM places ORDER BY name, id').fetchall():
            if row['id'] in here:
                continue
            place = {'place_id': row['id'], 'name': row['name'], 'hierarchy': row['hierarchy'],
                     'wordings': {}, 'claims': [], 'sources': set(), 'homes': []}
            place['levels'] = levels(place)
            for g in unlinked:
                why = listed_name(g, place) or _why_alike(g['levels'], place['levels'])
                # Off his page there are many "City Cemetery"s: ask for the town too.
                if why and not why.startswith('both names') and not why.endswith(_IN_TWO_TOWNS):
                    pairs.append({'one': g, 'other': place, 'why': why, 'kind': 'registered', 'between': None})
    # Two unlinked names that both look like one registered place are settled
    # by looking at each beside it, so the pair of them adds nothing.
    beside: dict[str, set[str]] = {}
    for pair in pairs:
        for x, y in ((pair['one'], pair['other']), (pair['other'], pair['one'])):
            if y['place_id'] and not x['place_id'] and pair['kind'] != 'overlap':
                beside.setdefault(x['key'], set()).add(y['place_id'])
    pairs = [p for p in pairs if p['one']['place_id'] or p['other']['place_id']
             or not beside.get(p['one']['key'], set()) & beside.get(p['other']['key'], set())]
    return pairs


def _years(span: tuple[int, int]) -> str:
    return str(span[0]) if span[0] == span[1] else f'{span[0]} to {span[1]}'


def _also_elsewhere(conn: sqlite3.Connection, pairs: list[dict], pids: set[str],
                    status_filter: str) -> None:
    """Give each pair `shared`, the other people named on its own facts to
    settle (a link there is theirs too), and `also`, the facts of other people
    to look at with it: unlinked ones with the same words, and ones in the same
    records at the same place. When both places are registered only the records
    count, since many people may rightly be linked to either; two homes
    that only overlap in time reach other people through a shared record alone."""
    if not pairs:
        return
    people: dict[str, list[tuple[str, str]]] = {}
    for row in conn.execute('SELECT cp.claim_id, cp.person_id, p.name FROM claim_persons cp '
                            'LEFT JOIN persons p ON p.id = cp.person_id '
                            'ORDER BY cp.claim_id, cp.position'):
        people.setdefault(row['claim_id'], []).append(
            (row['person_id'], row['name'] or fmt_id_display(row['person_id'])))
    # The other facts, found by their words and by their record: a big archive
    # has hundreds of thousands, and a pair asks about a handful.
    by_key: dict[str, list[dict]] = {}
    by_source: dict[str, list[dict]] = {}
    sources = {source for p in pairs for g in (p['one'], p['other']) for source in g['sources']}
    for found in conn.execute(
            'SELECT c.id, c.source_id, c.place_id, c.place_text, c.date_edtf FROM claims c '
            "WHERE (COALESCE(c.place_id, '') != '' OR COALESCE(c.place_text, '') != '') "
            f'AND {status_filter} AND COALESCE(c.negated, 0) = 0 ORDER BY c.id'):
        if found['place_id'] and found['source_id'] not in sources:
            continue
        if pids & {pid for pid, _name in people.get(found['id'], ())}:
            continue
        row = dict(found)
        row['key'] = row['place_id'] or _candidate_key(row['place_text'])
        by_key.setdefault(row['key'], []).append(row)
        if row['source_id'] in sources:
            row['levels'] = None if row['place_id'] else _written_levels(row['place_text'])
            by_source.setdefault(row['source_id'], []).append(row)
    for p in pairs:
        sides = (p['one'], p['other'])
        overlap = p['kind'] == 'overlap'
        # Of two registered homes, the one inside the other's years is in question.
        to_settle = [g for g in sides if not g['place_id']] or ([p['between']] if overlap else sides)
        p['shared'] = sorted({name for g in to_settle for c in g['claims']
                              for pid, name in people.get(c, ()) if pid not in pids})
        also: dict[str, dict] = {}
        for g in to_settle:
            # Its whole path: a house placed only by `within:` a town is in
            # that town's state, and not the house of that name in another.
            mine = g['levels']
            rows = [] if g['place_id'] or overlap else [
                row for words in sorted(g['words']) for row in by_key.get(words, ())
                if _written_levels(row['place_text']) == mine]
            rows += [row for source in sorted(g['sources']) for row in by_source.get(source, ())
                     if row['key'] == g['place_id'] or (row['levels'] and (
                         row['levels'] == mine or _why_alike(mine, row['levels'])))]
            for row in rows:
                also.setdefault(row['id'], {
                    'claim_id': row['id'], 'place_id': row['place_id'] or None,
                    'place_text': row['place_text'], 'date': row['date_edtf'],
                    'people': people.get(row['id'], []), 'same_record': row['source_id'] in g['sources']})
        # The same record first: the likeliest to be the same home.
        p['also'] = sorted(also.values(), key=lambda o: (not o['same_record'], o['claim_id']))


def _print_person_places(data: dict) -> None:
    pid, name = data['person']
    who = f'{name} [{fmt_id_display(pid)}]'
    if not data['places']:
        print(f'No fact that names {who} gives a place.')
        return

    def label(g: dict) -> str:
        if g['place_id']:
            return f"{g['hierarchy'] or g['name']} [{fmt_id_display(g['place_id'])}]"
        return f'"{g["name"]}" (not linked)'

    print(f'Places on the facts that name {who}, in date order:')
    for g in data['places']:
        print(f"  {format_date_spread(g['date_min'], g['date_max'])}  {label(g)} "
              f"({_plural(len(g['claims']), 'fact')})")
        words = [f'"{text}"' + (f' x{n}' if n > 1 else '')
                 for text, n in sorted(g['wordings'].items(), key=lambda kv: (-kv[1], kv[0]))
                 if g['place_id'] or text != g['name'] or n > 1]
        if words:
            print(f"    written {'; '.join(words)}")
        if not g['place_id']:
            print(f"    facts: {', '.join(fmt_id_display(c) for c in g['claims'])}")
        if g['several']:
            print('    names more than one place, so it is not compared with the others')
    print()
    if not data['pairs']:
        print('No two of them look like one place.')
    else:
        print(f"{_plural(len(data['pairs']), 'pair')} to look at. Each can be one place with two names, "
              'one home a record describes loosely, or two places:')
        for p in data['pairs']:
            print(f"  {label(p['one'])}\n  {label(p['other'])}")
            print(f"    why: {p['why']}")
            if p['shared']:
                print(f"    these facts also name {', '.join(p['shared'])}: a link here is theirs too")
            if p['also']:
                print("    other people's facts to look at with it:")
                for other in p['also'][:_ALSO_SHOWN]:
                    names = ', '.join(name for _pid, name in other['people']) or 'nobody named'
                    print(f"      {fmt_id_display(other['claim_id'])} {other['date'] or 'no date'} {names}: "
                          + (f'"{other["place_text"]}"' if other['place_text']
                             else fmt_id_display(other['place_id']))
                          + (' (in the same record)' if other['same_record'] else ''))
                if len(p['also']) > _ALSO_SHOWN:
                    print(f"      and {len(p['also']) - _ALSO_SHOWN} more")
            ids = {g['place_id'] for g in (p['one'], p['other']) if g['place_id']}
            facts = [c for g in (p['one'], p['other']) if not g['place_id'] for c in g['claims']]
            if len(ids) == 1 and facts:
                print('    if it is that place: '
                      + _confirm_place_commands(facts, sorted(ids))[0] + ' --dry-run')
    print('Listed only; nothing was written.')


# ── Geocode ─────────────────────────────────────────────────────────────────────
# The gazetteer is GeoNames' free export (download.geonames.org/export/dump/):
#
#   countryInfo.txt       every country's name and two-letter code
#   admin1CodesASCII.txt  every state/province name, keyed "US.IL"
#   admin2Codes.txt       every county-level name, keyed "US.IL.031"
#   {CC}.zip              one country's every feature, of which geocode keeps
#                         the populated places (class P: cities, towns,
#                         villages) and the administrative divisions (class A:
#                         states, counties, communes, and the country itself)
#
# The three name files are fetched once; a country's dump is fetched only when
# a place in the registry names that country (or a state only it has). Each
# dump is read once, filtered while streaming to towns and divisions (classes
# P and A) plus churches and cemeteries (class S, codes CH, CMTY, SYG), and stored
# in `.cache/geonames/gazetteer.sqlite`, so later runs look names up instead of
# re-reading a 300 MB text file. Delete `.cache/geonames` and the next run
# fetches it again.

_GEONAMES_BASE_URL = 'https://download.geonames.org/export/dump/'
_GEONAMES_NAME_FILES = ('countryInfo.txt', 'admin1CodesASCII.txt', 'admin2Codes.txt')
_GAZETTEER_DB = 'gazetteer.sqlite'
# Bump when the gazetteer tables change shape: an older cache is then rebuilt
# from the dumps already on disk, never trusted.
_GAZETTEER_SCHEMA = '2'
_DOWNLOAD_TIMEOUT_S = 60
_KEPT_FEATURE_CLASSES = ('P', 'A')
# Of the spots and buildings (class S), only the ones families are recorded
# at: churches, cemeteries and synagogues.
_KEPT_SITE_CODES = frozenset({'CH', 'CMTY', 'SYG'})

# A dump can be damaged on disk (a bad sector, an antivirus quarantine): the
# zip and zlib layers report it with any of these.
_DUMP_READ_ERRORS = (OSError, EOFError, KeyError, ValueError, zipfile.BadZipFile,
                     zlib.error, UnicodeDecodeError, sqlite3.DatabaseError)

# Regions that were countries or provinces in the records' day but are not a
# GeoNames country or state now. Like a country or a state, they are general
# places: specific enough as they stand, with no one point to pin.
_HISTORIC_REGIONS = frozenset({
    'prussia', 'east prussia', 'west prussia', 'galicia', 'bohemia', 'moravia',
    'silesia', 'pomerania', 'austria hungary', 'austro hungarian empire',
    'russian empire', 'ottoman empire', 'holy roman empire', 'congress poland',
    'kingdom of poland', 'czechoslovakia', 'yugoslavia', 'soviet union', 'ussr',
})

# Country spellings genealogy hierarchies use that countryInfo.txt does not
# carry (it has "United States", "United Kingdom", "Poland", "France", ...).
# Two-letter and three-letter codes are deliberately absent apart from USA/US/
# UK: as the last part of a hierarchy, "IL" or "Ind." is a state, not Israel
# or India.
_COUNTRY_EXTRA_NAMES = {
    'usa': 'US', 'us': 'US', 'u s a': 'US', 'u s': 'US',
    'united states of america': 'US', 'america': 'US',
    'england': 'GB', 'scotland': 'GB', 'wales': 'GB', 'northern ireland': 'GB',
    'great britain': 'GB', 'britain': 'GB', 'uk': 'GB', 'u k': 'GB',
    'holland': 'NL', 'polska': 'PL', 'deutschland': 'DE', 'czech republic': 'CZ',
    'vatican city': 'VA',
}

# Words that name a kind of division rather than the division itself
# ("County", "Co.", "powiat"); see `_lib.PLACE_DIVISION_WORDS`.
_ADMIN_WORDS = PLACE_DIVISION_WORDS

# GeoNames feature codes for a neighbourhood, an abandoned, destroyed or
# historical settlement. When a living town of the same name also fits, these
# step aside so "Chicago" is the city, not a ghost town or a district of it.
_NOT_CURRENT_CODES = frozenset({'PPLX', 'PPLQ', 'PPLW', 'PPLH', 'PPLCH'})

# Hierarchy ranks, smallest place first: the place itself, then (for a
# church or cemetery) its town, then commune/township, county, state, country.
_RANK_SELF, _RANK_TOWN, _RANK_ADMIN3, _RANK_ADMIN2, _RANK_ADMIN1, _RANK_COUNTRY = 5, 4, 3, 2, 1, 0
# Candidates listed per unsettled place in an --all run; --place lists all.
_MAX_CANDIDATES_SHOWN = 10
_SITE_KINDS = {'CH': 'church', 'CMTY': 'cemetery', 'SYG': 'synagogue'}


# The name folding lives in _lib, shared with the write-time place rule that
# `fha claim` and `fha places link` use, so the gazetteer match and the claim
# link read "Cook County", "Cook Co." and "Cook" the same way. Every name on
# both sides (the registry's and GeoNames') goes through `_geo_key`.
_fold = fold_place_words
_geo_key = place_part_key


def _hierarchy_parts(hierarchy: str | None) -> list[str]:
    """A hierarchy string split on its commas, blanks dropped."""
    return [p.strip() for p in str(hierarchy or '').split(',') if p.strip()]


@dataclass(frozen=True)
class GeoRow:
    """One GeoNames feature: a town or village (class P), an administrative
    division (class A: a state, a county, a commune, a country) or a church
    or cemetery (class S). `admin1`,
    `admin2`, `admin3` are GeoNames' codes for the divisions it sits in."""
    gid: int
    name: str
    asciiname: str
    lat: float
    lon: float
    fclass: str
    fcode: str
    country: str
    admin1: str
    admin2: str
    admin3: str
    population: int


def _is_site(geo: GeoRow) -> bool:
    """A church, cemetery or synagogue (class S)."""
    return geo.fclass == 'S'


def _feature_rank(geo: GeoRow) -> int:
    """Where a feature sits in a hierarchy: a country, a state, a county, a
    commune, or (for a town and anything else) the place itself. A division
    is never its own context: "New York" the state does not count the state
    of New York among the divisions it sits in."""
    code = geo.fcode or ''
    if geo.fclass == 'A':
        if code.startswith('PCL'):
            return _RANK_COUNTRY
        if code.startswith('ADM1'):
            return _RANK_ADMIN1
        if code.startswith('ADM2'):
            return _RANK_ADMIN2
        if code.startswith('ADM3'):
            return _RANK_ADMIN3
    return _RANK_SELF


def _fetch_url(url: str, dest: Path) -> str | None:
    """Download `url` to `dest` (via a `.part` file renamed into place, so an
    interrupted download never leaves a half file that looks complete).

    The only network access in the tools. Returns None on success or a plain
    reason on any failure; no exception escapes, so a missing connection
    reads as one sentence, not a traceback."""
    part = dest.with_name(dest.name + '.part')
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(url, timeout=_DOWNLOAD_TIMEOUT_S) as resp, \
                open(part, 'wb') as out:
            shutil.copyfileobj(resp, out, 1024 * 1024)
        os.replace(part, dest)
    except Exception as e:  # urllib, ssl, socket and disk errors are many and platform-varied
        try:
            part.unlink()
        except OSError:
            pass
        return str(e) or e.__class__.__name__
    return None


def _read_country_info(
    path: Path,
) -> tuple[dict[str, str], dict[str, str], dict[str, str]]:
    """countryInfo.txt -> ({name key: country code}, {code: country name},
    {code: capital name key}).

    The name map also carries `_COUNTRY_EXTRA_NAMES`. The capital column is
    what tells, before any download, that a country may be its own capital
    city (Luxembourg, Singapore, Monaco). Comment lines start with '#'; a
    short or malformed line is skipped."""
    names: dict[str, str] = {}
    labels: dict[str, str] = {}
    capitals: dict[str, str] = {}
    with open(path, encoding='utf-8') as fh:
        for line in fh:
            if line.startswith('#'):
                continue
            cols = line.rstrip('\r\n').split('\t')
            if len(cols) < 5 or len(cols[0]) != 2 or not cols[4].strip():
                continue
            cc, label = cols[0].upper(), cols[4].strip()
            labels[cc] = label
            key = _geo_key(label)
            if key:
                names.setdefault(key, cc)
            capital = _geo_key(cols[5]) if len(cols) > 5 else ''
            if capital:
                capitals[cc] = capital
    for raw, cc in _COUNTRY_EXTRA_NAMES.items():
        names.setdefault(_geo_key(raw), cc)
    return names, labels, capitals


_GAZETTEER_DDL = """
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS loaded(cc TEXT PRIMARY KEY, features INTEGER);
CREATE TABLE IF NOT EXISTS features(
    gid INTEGER PRIMARY KEY, cc TEXT, name TEXT, asciiname TEXT, lat REAL, lon REAL,
    fclass TEXT, fcode TEXT, a1 TEXT, a2 TEXT, a3 TEXT, population INTEGER);
CREATE TABLE IF NOT EXISTS names(key TEXT, cc TEXT, gid INTEGER);
CREATE INDEX IF NOT EXISTS names_key ON names(key, cc);
CREATE TABLE IF NOT EXISTS admin_keys(cc TEXT, level INTEGER, code TEXT, key TEXT);
CREATE INDEX IF NOT EXISTS admin_keys_code ON admin_keys(cc, level, code);
CREATE INDEX IF NOT EXISTS admin_keys_key ON admin_keys(key, level);
CREATE TABLE IF NOT EXISTS admin_labels(
    cc TEXT, level INTEGER, code TEXT, label TEXT, PRIMARY KEY(cc, level, code));
"""


_CACHE_UNAVAILABLE = frozenset({sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED,
                                sqlite3.SQLITE_READONLY, sqlite3.SQLITE_CANTOPEN})


def _cache_unavailable(e: Exception) -> bool:
    """Whether the saved data is only read-only or in use, not damaged."""
    return (getattr(e, 'sqlite_errorcode', 0) & 0xff) in _CACHE_UNAVAILABLE


def _open_gazetteer_db(path: Path) -> sqlite3.Connection:
    """Open (or create) the gazetteer cache; a cache from another schema
    version, or one SQLite cannot read, is deleted and started fresh, since
    it is rebuilt from the dumps on disk. One that is only read-only or in
    use is kept."""
    for _attempt in range(2):
        conn = None
        try:
            conn = sqlite3.connect(str(path))
            # A disposable cache rebuilt from the dumps: speed over durability.
            conn.execute('PRAGMA synchronous = OFF')
            conn.executescript(_GAZETTEER_DDL)
            try:
                # Not in every saved cache. Without it `towns_near` is slower.
                conn.execute('CREATE INDEX IF NOT EXISTS features_where ON features(fclass, lat, lon)')
            except sqlite3.OperationalError:
                pass
            row = conn.execute("SELECT v FROM meta WHERE k = 'schema'").fetchone()
            if row is None:
                conn.execute("INSERT INTO meta(k, v) VALUES ('schema', ?)", (_GAZETTEER_SCHEMA,))
                conn.commit()
                return conn
            if row[0] == _GAZETTEER_SCHEMA:
                return conn
        except sqlite3.DatabaseError as e:
            if _cache_unavailable(e):
                if conn is not None:
                    conn.close()
                raise
        if conn is not None:
            conn.close()
        path.unlink(missing_ok=True)
    raise sqlite3.DatabaseError(f'cannot create {path}')


def _import_admin_codes(conn: sqlite3.Connection, gdir: Path) -> None:
    """Load admin1CodesASCII.txt and admin2Codes.txt (every country's states
    and counties) into the cache, once. Their names are the labels a filled-in
    hierarchy uses ("Illinois", "Cook County")."""
    if conn.execute("SELECT 1 FROM meta WHERE k = 'admin_codes'").fetchone():
        return
    for level, fname in ((1, 'admin1CodesASCII.txt'), (2, 'admin2Codes.txt')):
        with open(gdir / fname, encoding='utf-8') as fh:
            for line in fh:
                cols = line.rstrip('\r\n').split('\t')
                if len(cols) < 3 or '.' not in cols[0]:
                    continue
                cc, _, code = cols[0].partition('.')
                cc = cc.upper()
                conn.execute('INSERT OR REPLACE INTO admin_labels VALUES (?,?,?,?)',
                             (cc, level, code, cols[1]))
                for key in {_geo_key(cols[1]), _geo_key(cols[2])} - {''}:
                    conn.execute('INSERT INTO admin_keys VALUES (?,?,?,?)', (cc, level, code, key))
    conn.execute("INSERT OR REPLACE INTO meta(k, v) VALUES ('admin_codes', '1')")
    conn.commit()


def _import_country(conn: sqlite3.Connection, zip_path: Path, cc: str) -> str | None:
    """Read one country's dump ({CC}.zip holding {CC}.txt) into the cache.

    Streams the text out of the zip and keeps only towns/villages (class P),
    divisions (class A) and churches/cemeteries (class S, `_KEPT_SITE_CODES`):
    for the United States a few hundred thousand of 2.2 million lines, read
    without holding the file in memory.
    A division also files its names under its code, so a town's county and
    state can be matched by any spelling GeoNames knows. One transaction: a
    failed import leaves the country unloaded, never half loaded. Returns
    None or a plain reason."""
    member = f'{cc}.txt'
    count = 0
    try:
        with zipfile.ZipFile(zip_path) as zf, zf.open(member) as raw:
            conn.execute('DELETE FROM names WHERE cc = ?', (cc,))
            conn.execute('DELETE FROM admin_keys WHERE cc = ? AND level = 3', (cc,))
            conn.execute('DELETE FROM features WHERE cc = ?', (cc,))
            for line in io.TextIOWrapper(raw, encoding='utf-8'):
                cols = line.rstrip('\r\n').split('\t')
                if len(cols) < 15:
                    continue
                if cols[6] not in _KEPT_FEATURE_CLASSES and not (
                        cols[6] == 'S' and cols[7] in _KEPT_SITE_CODES):
                    continue
                try:
                    gid, lat, lon = int(cols[0]), float(cols[4]), float(cols[5])
                except ValueError:
                    continue
                try:
                    population = int(cols[14] or 0)
                except ValueError:
                    population = 0
                fcode = cols[7]
                a1, a2, a3 = cols[10], cols[11], cols[12]
                conn.execute('INSERT OR REPLACE INTO features VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
                             (gid, cc, cols[1], cols[2], lat, lon, cols[6], fcode,
                              a1, a2, a3, population))
                keys = {_geo_key(cols[1]), _geo_key(cols[2])}
                keys.update(_geo_key(a) for a in cols[3].split(','))
                keys.discard('')
                conn.executemany('INSERT INTO names VALUES (?,?,?)',
                                 [(k, cc, gid) for k in keys])
                level = {'ADM1': 1, 'ADM2': 2, 'ADM3': 3}.get(fcode)
                if level:
                    code = '.'.join((a1, a2, a3)[:level])
                    conn.execute('INSERT OR IGNORE INTO admin_labels VALUES (?,?,?,?)',
                                 (cc, level, code, cols[1]))
                    conn.executemany('INSERT INTO admin_keys VALUES (?,?,?,?)',
                                     [(cc, level, code, k) for k in keys])
                count += 1
            conn.execute('INSERT OR REPLACE INTO loaded VALUES (?,?)', (cc, count))
            conn.commit()
    except _DUMP_READ_ERRORS as e:
        try:
            conn.rollback()
        except sqlite3.Error:
            pass
        if _cache_unavailable(e):
            return (f'The places in {zip_path.name} could not be added to the saved GeoNames data, '
                    f'which is in use by another program or cannot be written to ({e}). Try again later')
        return f'{zip_path.name} could not be read ({e}). Delete it and run the command again to fetch it fresh'
    return None


class _Gazetteer:
    """The cached GeoNames data one geocode run matches against.

    `country_names` maps a country-name key to its code (from countryInfo.txt
    plus `_COUNTRY_EXTRA_NAMES`); `country_labels` maps a code to the name a
    filled-in hierarchy writes, preferring the spelling the registry already
    uses most for that country ("USA") over GeoNames' ("United States")."""

    def __init__(self, conn: sqlite3.Connection, country_names: dict[str, str],
                 country_labels: dict[str, str],
                 capital_keys: dict[str, str] | None = None):
        self.conn = conn
        self.country_names = country_names
        self.country_labels = dict(country_labels)
        # Code -> the capital's name key, from countryInfo.txt (`_city_country`).
        self.capital_keys = dict(capital_keys or {})
        self.loaded = {r[0] for r in conn.execute('SELECT cc FROM loaded')}
        self.asked: str | None = None   # the code `--country` named
        self._ctx_cache: dict[tuple[str, int, str], set[str]] = {}
        # The registry's own spelling of a state or county, which a filled-in
        # hierarchy uses before GeoNames' (`_registry_country_spellings`).
        self.division_labels: dict[tuple[str, int, str], str] = {}
        self._admin_labels: dict[tuple[str, int, str], str | None] = {}
        self._county_units: dict[tuple[str, str], set[str]] = {}

    def country_keys(self, cc: str) -> set[str]:
        return {k for k, c in self.country_names.items() if c == cc}

    def admin1_countries(self, key: str) -> set[str]:
        """Countries with a state/province spelled `key`, from the all-country
        code file and from every dump already loaded."""
        return {r[0] for r in self.conn.execute(
            'SELECT DISTINCT cc FROM admin_keys WHERE key = ? AND level = 1', (key,))}

    def features_named(self, key: str, countries: list[str]) -> list[GeoRow]:
        if not countries:
            return []
        marks = ','.join('?' * len(countries))
        rows = self.conn.execute(
            'SELECT DISTINCT f.* FROM names n JOIN features f ON f.gid = n.gid '
            f'WHERE n.key = ? AND n.cc IN ({marks})', [key, *countries]).fetchall()
        return [_georow(r) for r in rows]

    def admin_keys(self, cc: str, level: int, code: str) -> set[str]:
        ck = (cc, level, code)
        if ck not in self._ctx_cache:
            self._ctx_cache[ck] = {r[0] for r in self.conn.execute(
                'SELECT key FROM admin_keys WHERE cc = ? AND level = ? AND code = ?', ck)}
        return self._ctx_cache[ck]

    def town_fits(self, geo: GeoRow, key: str) -> bool:
        """Whether a town or village spelled `key` lies in the same county
        (or, when GeoNames gives no county, the same state) as the church or
        cemetery `geo`. GeoNames does not record a cemetery's town, so this
        is how "Oak Hill Cemetery, Fairview, Breton County" is checked."""
        sql = ('SELECT 1 FROM names n JOIN features f ON f.gid = n.gid '
               "WHERE n.key = ? AND n.cc = ? AND f.fclass = 'P' AND f.a1 = ?")
        args = [key, geo.country, geo.admin1]
        if geo.admin2:
            sql += ' AND f.a2 = ?'
            args.append(geo.admin2)
        return self.conn.execute(sql + ' LIMIT 1', args).fetchone() is not None

    def has_county(self, cc: str, key: str) -> bool:
        """Whether a country has a county-level division of this name."""
        return self.conn.execute('SELECT 1 FROM admin_keys WHERE key = ? AND level = 2 AND cc = ? '
                                 'LIMIT 1', (key, cc)).fetchone() is not None

    def county_units(self, cc: str, state: str) -> set[str]:
        """The unit words a state's counties carry: parish in Louisiana."""
        if (cc, state) not in self._county_units:
            self._county_units[cc, state] = {
                _own_unit(name) for table, name_col in (('admin_labels', 'label'), ('admin_keys', 'key'))
                for (name,) in self.conn.execute(
                    f'SELECT {name_col} FROM {table} WHERE cc = ? AND level = 2 '
                    'AND substr(code, 1, ?) = ?', (cc, len(state) + 1, state + '.'))}
        return self._county_units[cc, state]

    def towns_near(self, lat: float, lon: float, km: float) -> list[tuple[float, GeoRow]]:
        """The towns and villages within `km` of a point, neighbourhoods and
        former ones too, nearest first, as (kilometres away, town)."""
        up = km / 111.0
        across = up / max(cos(radians(lat)), 0.01)
        near = [(_haversine_meters(lat, lon, g.lat, g.lon) / 1000, g) for g in map(
            _georow, self.conn.execute(
                "SELECT * FROM features WHERE lat BETWEEN ? AND ? AND lon BETWEEN ? AND ? "
                "AND fclass = 'P'", (lat - up, lat + up, lon - across, lon + across)))]
        return sorted((n for n in near if n[0] <= km), key=lambda n: (n[0], n[1].gid))

    def admin_label(self, cc: str, level: int, code: str) -> str | None:
        ask = (cc, level, code)
        if ask not in self._admin_labels:
            row = self.conn.execute(
                'SELECT label FROM admin_labels WHERE cc = ? AND level = ? AND code = ?',
                ask).fetchone()
            self._admin_labels[ask] = row[0] if row else None
        return self._admin_labels[ask]

    def context(self, geo: GeoRow) -> dict[str, set[int]]:
        """Every spelling of the divisions `geo` sits in, each mapped to the
        ranks it names: its commune, county, state and country. A division
        lists only the ones above it."""
        own = _feature_rank(geo)
        out: dict[str, set[int]] = {}
        codes = (geo.admin1, geo.admin2, geo.admin3)
        for level, rank in ((1, _RANK_ADMIN1), (2, _RANK_ADMIN2), (3, _RANK_ADMIN3)):
            if rank >= own or not all(c and c != '00' for c in codes[:level]):
                continue
            for key in self.admin_keys(geo.country, level, '.'.join(codes[:level])):
                out.setdefault(key, set()).add(rank)
        if own > _RANK_COUNTRY:
            for key in self.country_keys(geo.country):
                out.setdefault(key, set()).add(_RANK_COUNTRY)
        return out

    def describe(self, geo: GeoRow) -> str:
        """"Name, county, state, country" for a candidate line; a church,
        cemetery or synagogue says which it is."""
        kind = _SITE_KINDS.get(geo.fcode) if _is_site(geo) else None
        bits = [f'{geo.name} ({kind})' if kind else geo.name]
        own = _feature_rank(geo)
        for level, rank in ((2, _RANK_ADMIN2), (1, _RANK_ADMIN1)):
            codes = (geo.admin1, geo.admin2)[:level]
            if rank < own and all(codes):
                label = self.admin_label(geo.country, level, '.'.join(codes))
                if label and label not in bits:
                    bits.append(label)
        country = self.country_labels.get(geo.country, geo.country)
        if own > _RANK_COUNTRY and country not in bits:
            bits.append(country)
        return ', '.join(bits)


def _georow(row) -> GeoRow:
    return GeoRow(gid=row[0], country=row[1], name=row[2], asciiname=row[3],
                  lat=row[4], lon=row[5], fclass=row[6], fcode=row[7],
                  admin1=row[8] or '', admin2=row[9] or '', admin3=row[10] or '',
                  population=row[11] or 0)


@dataclass
class _PlaceMatch:
    """What the gazetteer says about one registry place.

    status: 'hit' (one feature fits every part of the hierarchy),
    'ambiguous' (several fit), 'partial' (the name is known but some part of
    the hierarchy fits none of them), 'none' (no feature has the name),
    'no-data' (the countries it names could not be loaded), 'general' (a
    country, state or historic region, which needs no coordinates).
    `no_country` marks a place whose name and hierarchy name no country.
    `countries` are the countries searched; `unmatched` the hierarchy parts
    the best candidates did not fit."""
    status: str
    hit: GeoRow | None = None
    candidates: list[GeoRow] = None
    unmatched: list[str] = None
    part_ranks: list[set[int]] = None
    countries: list[str] = None
    no_country: bool = False


def _place_name_and_context(name: str, hierarchy: str | None) -> tuple[str, list[str], list[str]]:
    """(lookup name, hierarchy parts, the parts above the place).

    A name written with commas ("Weston, Missouri") is looked up by its first
    part. The hierarchy normally starts with the place itself ("Chicago, Cook
    County, Illinois, USA"); that first part is not context. A hierarchy that
    lists only the places above ("Cook County, Illinois") is context whole.
    A place with no hierarchy whose name carries commas ("Krakow, Poland")
    has its name read as the hierarchy, so its country is never ignored."""
    lookup = (str(name or '').split(',')[0]).strip() or str(name or '').strip()
    parts = _hierarchy_parts(hierarchy) or _hierarchy_parts(name if ',' in str(name or '') else None)
    if parts and _geo_key(parts[0]) == _geo_key(lookup):
        return lookup, parts, parts[1:]
    return lookup, parts, parts


def _place_countries(name_key: str, context: list[str], gaz: _Gazetteer) -> set[str]:
    """The countries a place's hierarchy points at, loaded or not.

    Read from the hierarchy's last part: a country name ("Poland", "USA",
    "England"), or a state or province only one country has ("Illinois" is
    the US; "podlaskie" is Poland once Poland is loaded). Both readings
    count, so "Atlanta, Georgia" searches the country Georgia and the US
    state alike, and the hierarchy check keeps the one that fits. A place
    that is itself a country ("Poland" with no parents) names its own."""
    found: set[str] = set()
    if context:
        last = _geo_key(context[-1])
        cc = gaz.country_names.get(last)
        if cc:
            found.add(cc)
        owners = gaz.admin1_countries(last)
        if len(owners) == 1:
            found |= owners
    elif name_key in gaz.country_names:
        found.add(gaz.country_names[name_key])
    # A lone name that is only a state somewhere ("Berlin") never implies
    # that country: it may be the Berlin in Kansas.
    return found


def _city_country(name_key: str, context: list[str], gaz: _Gazetteer) -> str | None:
    """The country code when a lone country name may also be its capital
    city, else None.

    "Luxembourg", "Singapore" and "Monaco" each name a country and its
    capital at once, and a family record that says "born in Luxembourg"
    means a place with coordinates. countryInfo.txt names each capital, so
    the candidates are known before anything is downloaded: the place's
    folded name must equal its country's capital. `_match_place` then asks
    the country's own data for a capital (`PPLC`) of that same folded name,
    so the coordinates come from GeoNames' capital and never from a guess.
    Any other lone country name ("Poland", "Wales", "Georgia") stays a
    general place."""
    if context:
        return None
    cc = gaz.country_names.get(name_key)
    if cc and gaz.capital_keys.get(cc) == name_key:
        return cc
    return None


def _is_general_name(name_key: str, context: list[str], gaz: _Gazetteer) -> bool:
    """Whether a place is a country or a historic region by its words alone:
    "Poland", "Wales", "Prussia". Such a place is specific enough as it is
    and gets no coordinates (owner's rule), and needs no download. A state
    ("Kansas") is decided after matching instead, because a state can also
    be a city (Berlin, Hamburg, New York). A country that is also its own
    capital city ("Luxembourg") is not general here: `_match_place` looks
    for the capital (`_city_country`)."""
    if name_key in _HISTORIC_REGIONS and len(context) <= 1:
        return True
    return (not context and name_key in gaz.country_names
            and _city_country(name_key, context, gaz) is None)


def _says_division(name: str) -> bool:
    """Whether a name itself says it is a division: "Cook County", "Gmina
    Tykocin", "Powiat białostocki"."""
    return any(t in _ADMIN_WORDS for t in _fold(name))


def _skipped_levels(geo: GeoRow, part_ranks: list[set[int]]) -> int:
    """How many of the divisions `geo` sits in (commune, county, state) the
    hierarchy leaves out. "Illinois, USA" leaves out nothing for the state
    of Illinois but two levels for a town that happens to be called
    Illinois, so the state is the closer reading."""
    present = set().union(*part_ranks) if part_ranks else set()
    own = _feature_rank(geo)
    codes = (geo.admin1, geo.admin2, geo.admin3)
    skipped = 0
    for level, rank in ((1, _RANK_ADMIN1), (2, _RANK_ADMIN2), (3, _RANK_ADMIN3)):
        if rank < own and all(c and c != '00' for c in codes[:level]) and rank not in present:
            skipped += 1
    return skipped


def _match_place(name: str, hierarchy: str | None, gaz: _Gazetteer) -> _PlaceMatch:
    """Match one registry place against the gazetteer.

    The place's name is looked up among the towns, villages and divisions of
    the countries its hierarchy names (all loaded countries when it names
    none). A candidate fits when every other part of the hierarchy is the
    name of its commune, county, state or country. Only a single fitting
    candidate is a hit: place identity is a research judgment, so two
    fitting Fairviews stay a question for the human, never a guess.

    When several fit, four tie-breaks, in order, keep the obvious answer
    from reading as ambiguous: a living town outranks a neighbourhood, ghost
    town or historical entry of the same name; an entry whose own name is
    the place's name outranks one that lists it only among its other
    spellings ("Yakima" is Yakima, not the town once called Yakima); a
    town outranks a division named after it ("Ventura" is the city, not
    Ventura County; the commune of Reims is the town) unless the place's
    own name says "County", "Gmina" and the like; and the candidate whose
    divisions the hierarchy names most completely wins ("Mississippi, USA"
    is the state, not a town in some county of another state)."""
    lookup, _parts, context = _place_name_and_context(name, hierarchy)
    name_key = _geo_key(lookup)
    if not name_key:
        return _PlaceMatch('none', candidates=[], unmatched=[], countries=[])
    if _is_general_name(name_key, context, gaz):
        return _PlaceMatch('general', candidates=[], unmatched=[], countries=[])
    city_cc = _city_country(name_key, context, gaz)
    if city_cc is not None:
        # A country that is its own capital: the capital (`PPLC`) of that
        # country with the same folded name is the one candidate, and the
        # owner still confirms it in the review table like any other hit.
        # Without the country's data there is nothing to check it against.
        if city_cc not in gaz.loaded:
            return _PlaceMatch('no-data', candidates=[], unmatched=[], countries=[city_cc])
        capitals = [g for g in gaz.features_named(name_key, [city_cc])
                    if g.fcode == 'PPLC' and name_key in (_geo_key(g.name), _geo_key(g.asciiname))]
        if len(capitals) == 1:
            return _PlaceMatch('hit', hit=capitals[0], candidates=capitals, unmatched=[],
                               part_ranks=[], countries=[city_cc])
        return _PlaceMatch('general', candidates=[], unmatched=[], countries=[city_cc])
    named = _place_countries(name_key, context, gaz)
    countries = sorted(named & gaz.loaded) if named else sorted(gaz.loaded)
    if not countries:
        return _PlaceMatch('no-data', candidates=[], unmatched=[], countries=sorted(named),
                           no_country=not named)

    feats = gaz.features_named(name_key, countries)
    if not feats:
        return _PlaceMatch('none', candidates=[], unmatched=[], countries=countries,
                           no_country=not named)

    # A church or cemetery is never matched on its name alone.
    feats = [g for g in feats if context or not _is_site(g)]
    if not feats:
        return _PlaceMatch('none', candidates=[], unmatched=[], countries=countries,
                           no_country=not named)

    scored = []
    for geo in feats:
        ctx = gaz.context(geo)
        ranks = []
        for p in context:
            r = set(ctx.get(_geo_key(p), set()))
            if not r and _is_site(geo) and gaz.town_fits(geo, _geo_key(p)):
                r = {_RANK_TOWN}
            ranks.append(r)
        missing = [p for p, r in zip(context, ranks) if not r]
        scored.append((geo, ranks, missing))

    fitting = [s for s in scored if not s[2]]
    # A church or cemetery never stands in for a town or division (living
    # or historical) of the same name that fits the same hierarchy.
    if any(not _is_site(s[0]) for s in fitting):
        fitting = [s for s in fitting if not _is_site(s[0])]
    # A state is a general place, unless a town of the same name lies inside
    # it (the city-states Berlin and Hamburg, New York City): then the state
    # steps aside and the town is matched like any other. A namesake village
    # in another state does not count, and other fitting towns stay listed.
    states = [s for s in fitting if _feature_rank(s[0]) == _RANK_ADMIN1]
    if states:
        inside = [s for s in fitting if s[0].fclass == 'P' and any(
            s[0].country == st[0].country and s[0].admin1 == st[0].admin1 for st in states)]
        if not inside:
            return _PlaceMatch('general', candidates=[], unmatched=[], countries=countries)
        fitting = [s for s in fitting if _feature_rank(s[0]) != _RANK_ADMIN1]
    if len(fitting) > 1:
        current = [s for s in fitting if s[0].fcode not in _NOT_CURRENT_CODES
                   and not (s[0].fclass == 'A' and s[0].fcode.endswith('H'))]
        fitting = current or fitting
    if len(fitting) > 1:
        # Whole words compared, division words included: "New York County"
        # is not named "New York".
        folded = _fold(lookup)
        own_name = [s for s in fitting
                    if folded in (_fold(s[0].name), _fold(s[0].asciiname))]
        fitting = own_name or fitting
    if len(fitting) > 1:
        towns = [s for s in fitting if s[0].fclass == 'P']
        divisions = [s for s in fitting if s[0].fclass == 'A']
        if _says_division(lookup) and divisions:
            fitting = divisions
        elif towns:
            fitting = towns + [s for s in divisions if _feature_rank(s[0]) < _RANK_ADMIN3
                               and not _says_division(s[0].name)]
    if len(fitting) > 1 and context:
        fewest = min(_skipped_levels(s[0], s[1]) for s in fitting)
        fitting = [s for s in fitting if _skipped_levels(s[0], s[1]) == fewest]
    if len(fitting) == 1:
        geo, ranks, _ = fitting[0]
        if _feature_rank(geo) <= _RANK_ADMIN1:
            # A country or state needs no coordinates (owner's rule).
            return _PlaceMatch('general', candidates=[], unmatched=[], countries=countries)
        if not named:
            # Nothing in the name or hierarchy says which country: one entry
            # fitting the saved countries is still a guess, so the human
            # reviews it with its command.
            return _PlaceMatch('ambiguous', candidates=[geo], unmatched=[],
                               countries=countries, no_country=True)
        return _PlaceMatch('hit', hit=geo, candidates=[geo], unmatched=[],
                           part_ranks=ranks, countries=countries)

    # Population only orders the list; every candidate is returned, and the
    # caller says how many it does not show.
    def _rank_key(s):
        return (len(s[2]), -s[0].population)

    if fitting:
        best = sorted(fitting, key=_rank_key)
        return _PlaceMatch('ambiguous', candidates=[s[0] for s in best], unmatched=[],
                           countries=countries, no_country=not named)
    best = sorted(scored, key=_rank_key)
    return _PlaceMatch('partial', candidates=[s[0] for s in best],
                       unmatched=best[0][2], countries=countries)


def _filled_hierarchy(name: str, hierarchy: str | None, match: _PlaceMatch,
                      gaz: _Gazetteer) -> str | None:
    """The hierarchy with the county, state and country GeoNames gives added
    where it has none, or None when nothing is missing.

    Existing parts are kept word for word and in order; a missing level is
    slotted in where it belongs ("Chicago, Illinois" becomes "Chicago, Cook
    County, Illinois, USA"). A part that could be two levels ("New York" is
    both a county and a state of New York City) counts as both, so nothing
    that might repeat it is added. A hierarchy whose parts run out of order
    is left alone."""
    geo = match.hit
    lookup, parts, context = _place_name_and_context(name, hierarchy)
    if not parts:
        items = [(_RANK_SELF, lookup)]
    elif context is not parts:
        items = [(_RANK_SELF, parts[0])]
    else:
        items = []
    present: set[int] = set()
    prev = _RANK_SELF
    for text, ranks in zip(context, match.part_ranks or []):
        lower = [r for r in ranks if r < prev]
        if not lower:
            return None
        prev = max(lower)
        present |= ranks
        items.append((prev, text))

    own = _feature_rank(geo)
    added = False
    for level, rank in ((2, _RANK_ADMIN2), (1, _RANK_ADMIN1)):
        codes = (geo.admin1, geo.admin2)[:level]
        if rank >= own or rank in present or not all(c and c != '00' for c in codes):
            continue
        code = '.'.join(codes)
        label = (gaz.division_labels.get((geo.country, level, code))
                 or gaz.admin_label(geo.country, level, code))
        if rank == _RANK_ADMIN2 and label and _fold(gaz.admin_label(geo.country, level, code) or label) == _fold(
                gaz.admin_label(geo.country, 1, geo.admin1) or ''):
            continue    # the District of Columbia is its own county
        # A city-state is its own state: "Berlin, Germany" gains no second
        # "Berlin". Only a city with no county between it and the state;
        # New York City keeps New York State.
        city_state = (rank == _RANK_ADMIN1 and geo.admin2 in ('', '00')
                      and _fold(label or '') == _fold(lookup))
        if label and not city_state:
            items.append((rank, label))
            added = True
    if own > _RANK_COUNTRY and _RANK_COUNTRY not in present:
        label = gaz.country_labels.get(geo.country)
        if label:
            items.append((_RANK_COUNTRY, label))
            added = True
    if not added:
        return None
    items.sort(key=lambda it: -it[0])   # stable: existing parts keep their order
    return ', '.join(text for _, text in items)


# A place more than this far from every town in the saved data is most likely
# in a country not downloaded yet, so nothing is guessed for it.
_NEAREST_TOWN_KM = 25.0
# Within this, a house, church or farm is written as in the nearest town;
# farther out, only its county, state and country are. A place named like a
# town farther off than this may be another one.
_IN_TOWN_KM = 5.0
# A town in another state or country up to this many times as far as the
# nearest one may be the right one: GeoNames holds no borders to ask.
_RIVAL_DISTANCE = 1.5
_SETTLED_KINDS = frozenset({'state', 'county', 'township', 'district', 'town'})
# Units smaller than a county, which GeoNames often leaves out.
_SMALL_UNITS = frozenset("""
    township gmina parish parafia borough hundred municipality commune comune kommune gemeinde
    obec sogn socken freguesia parroquia paroisse
""".split())
# Unit words that come before the name. The English ones do not: Parish Hall
# and County Line Church are buildings.
_LEADING_UNITS = frozenset("""
    gmina powiat parafia wojewodztwo landkreis stadtkreis kreis bezirk gemeinde okres obec judet
    provincia comune commune
""".split())
_RANK_UNLISTED = 3.5     # a small unit GeoNames lacks: under its town, above its commune


def _own_unit(text: str) -> str:
    """The unit a name says it is ("Shawnee Twp." a township, "powiat
    Tykwin" a powiat, "Township of Shawnee"), else ''. "Hartley & Co." is a firm."""
    words = [_UNIT_SHORT.get(w, w) for w in _fold(text)]
    if len(words) < 2 or '&' in text or words[-2:] == ['and', 'county']:
        return ''
    if words[-1] in _UNIT_WORDS:
        return words[-1]
    return words[0] if words[0] in _LEADING_UNITS or (
        words[1] == 'of' and words[0] in _UNIT_WORDS) else ''


def _unit_there(text: str, cc: str, gaz: _Gazetteer) -> str:
    """`_own_unit`, and "County Cork" or "Co. Cork" is a county too where the
    country has a county Cork. "County Line Church" is none."""
    words = _fold(text)
    return _own_unit(text) or ('county' if len(words) > 1 and words[0] in ('county', 'co')
                               and gaz.has_county(cc, _geo_key(text)) else '')


def _small_unit_keys(text: str) -> set[str]:
    """The ways GeoNames may key a small unit: "Marsh Twp." as Marsh, Marsh
    Township or Township of Marsh."""
    words, unit = _fold(text), _own_unit(text)
    if _UNIT_SHORT.get(words[-1], words[-1]) == unit:
        bare = ' '.join(words[:-1])
    else:
        bare = ' '.join(words[2 if words[1] == 'of' else 1:])
    return {_geo_key(k) for k in (bare, f'{bare} {unit}', f'{unit} of {bare}')}


def _is_country_itself(row, gaz: _Gazetteer) -> bool:
    """Whether a place is a country or a historic region, which its
    coordinates say nothing about: its kind says so, or its name is one and
    nothing but a country stands above it. Moravia, New York is a town."""
    kind = place_kind_key(row['kind'])
    lookup, _parts, context = _place_name_and_context(row['name'], row['hierarchy'])
    return kind == 'country' or (kind is None and all(map(_written_country, context))
                                 and _is_general_name(_geo_key(lookup), [], gaz))


def _levels_named(text: str, town: GeoRow, gaz: _Gazetteer) -> set[int]:
    """The levels `town` sits in (commune, county, state, country) that a
    name names, by any spelling GeoNames has. A state may be shortened
    ("Mo.") and a country in its own language. The unit must fit: powiat
    Tykwin is not the commune of Tykwin."""
    key, unit = _geo_key(text), _unit_there(text, town.country, gaz)
    says = 1 if unit in PLACE_STATE_UNITS else 3 if unit in _SMALL_UNITS else 2
    out: set[int] = set()
    codes = (town.admin1, town.admin2, town.admin3)
    for level in (_RANK_ADMIN1, _RANK_ADMIN2, _RANK_ADMIN3):
        code = '.'.join(codes[:level])
        if key in (names := gaz.admin_keys(town.country, level, code)) or (
                level == _RANK_ADMIN1 and _written_state(text) in names):
            theirs = _own_unit(gaz.admin_label(town.country, level, code) or '')
            if unit in ('', theirs) or level == says or (says == 3 and not theirs):
                out.add(level)
    if key in gaz.country_keys(town.country) or (
            _written_country(text) and _country_code(text, gaz) == town.country):
        out.add(_RANK_COUNTRY)
    return out


def _trail_from_coords(row, gaz: _Gazetteer, *, country: str | None = None,
                       again: str = '') -> dict:
    """The hierarchy a place's own coordinates give it: {'hierarchy', 'town',
    'km', 'nearest', 'geo', 'spelled' (what to say of his words)}, or
    {'why': what to tell him when nothing is offered}.

    GeoNames holds points and no borders, so the nearest living town says
    the county, state and country. A hierarchy is offered only when every
    word he wrote is found there, and only the missing levels are added
    (`_filled_hierarchy`). Anything else is not sure, and so is a town of
    another county about as near that fits his words too: he is told where
    the coordinates are and nothing is offered. No other town is tried, except
    the one the place itself is, or one in the county or state it is.

    `country` (a code) keeps to that country's towns; `again` is the command
    a message tells him to run with a country."""
    if country and country not in gaz.loaded:
        return {'why': 'no GeoNames data could be loaded for '
                       f'{gaz.country_labels.get(country, country)}'}
    around = f'within {_NEAREST_TOWN_KM:.0f} km of its coordinates'
    near = [n for n in gaz.towns_near(row['lat'], row['lon'], _NEAREST_TOWN_KM)
            if country in (None, n[1].country)]
    towns = [n for n in near if n[1].fcode not in _NOT_CURRENT_CODES]
    if not towns and country:
        return {'why': f'no town {around} in {gaz.country_labels.get(country, country)}; '
                       'check the coordinates and the country'}
    if not towns:
        saved = ', '.join(sorted(gaz.country_labels.get(c, c) for c in gaz.loaded))
        return {'why': (f'no town {around} in the GeoNames data saved here ({saved})' if saved else
                        "no country's GeoNames data is saved here yet")
                + f'. If the coordinates are right, run `{again} --country COUNTRY`, naming '
                'the country they are in: it fetches that country\'s data once and looks again'}

    lookup, parts, context = _place_name_and_context(row['name'], row['hierarchy'])
    kind, unit = place_kind_key(row['kind']), _unit_there(lookup, towns[0][1].country, gaz)

    def unsure(reason: str, conflict: bool = False) -> dict:
        return {'why': f'its coordinates are nearest {gaz.describe(towns[0][1])} '
                       f'({towns[0][0]:.1f} km away), and '
                       + (f'its hierarchy says "{row["hierarchy"]}"' if row['hierarchy'] else
                          'it has no hierarchy') + f'. {reason}. Nothing was changed', 'unsure': True, 'conflict': conflict}

    def county(g: GeoRow) -> tuple[str, str, str]:
        return g.country, g.admin1, g.admin2

    def called(text: str, among: list[tuple]) -> list[tuple]:
        """Those of `among` with this name, by any spelling GeoNames has."""
        gids = {g.gid for g in gaz.features_named(_geo_key(text), sorted({g.country for _, g in among}))}
        return [n for n in among if n[1].gid in gids]

    def small_units(text: str) -> list[GeoRow]:
        """The small units of this name GeoNames has in the state."""
        if _own_unit(text) not in _SMALL_UNITS:
            return []
        return [g for k in _small_unit_keys(text) for g in gaz.features_named(k, [town.country])
                if g.fclass == 'A' and g.admin1 == town.admin1 and _feature_rank(g) >= _RANK_ADMIN3]

    def named_at(text: str, at: GeoRow) -> set[int]:
        """`_levels_named`, and a small unit GeoNames has in that town's
        county: the levels above it are the same wherever in it the town is."""
        return _levels_named(text, at, gaz) | {
            _RANK_ADMIN3 for g in small_units(text) if county(g) == county(at)}

    def found_at(at: GeoRow) -> list[set]:
        """The levels each part names at a town, none for a part not there."""
        out = []
        for p in context:
            r = named_at(p, at)
            if not _unit_there(p, at.country, gaz) and any(county(g) == county(at) for _, g in called(p, near)):
                r.add(_RANK_TOWN)     # "Oak Hill Cemetery, Fairview, Kansas"
            out.append(r)
        return out

    km, town = towns[0]
    itself = None         # the place as GeoNames has it: a town, or a division
    namesakes = [] if unit or kind not in (None, 'town', 'township', 'district') else called(lookup, near)
    here = [n for n in namesakes if n[0] <= _IN_TOWN_KM or county(n[1]) == county(town)]
    if here:
        # A living town before a former village or a neighbourhood.
        km, town = min(here, key=lambda n: (n[1].fcode in _NOT_CURRENT_CODES, n[0]))
        itself = town
    levels = {None: {1, 2, 3}, 'state': {1}, 'county': {2}, 'township': {3}, 'district': {3}}.get(kind, set())
    # Only a name that says what it is may be a county the nearest town is not in.
    for n in () if itself else towns if unit or kind else towns[:1]:
        mine = named_at(lookup, n[1]) & levels
        if county(n[1]) != county(towns[0][1]):
            mine.discard(_RANK_ADMIN3)     # a township of the next county is another one
        if mine:
            (km, town), itself = n, replace(n[1], fclass='A', fcode=f'ADM{min(mine)}')
            break
    ranks = found_at(town)
    unlisted = [p for p, r in zip(context, ranks) if not r]
    if unlisted and all(r == {_RANK_COUNTRY} for r in ranks[context.index(unlisted[-1]) + 1:]):
        # A state or country none of these towns is in is the one real conflict.
        last = unlisted[-1]
        if (_written_state(last) or _country_code(last, gaz)) and not any(
                _levels_named(last, g, gaz) for _, g in towns):
            return unsure(f'They do not agree: no town {around} is in {last}. Correct whichever is wrong',
                          conflict=True)
    if not itself and namesakes:
        return unsure(f'The town of its name is {namesakes[0][0]:.1f} km from them')
    if not itself and (kind in ('state', 'county') or unit):
        unlisted.insert(0, lookup)
    for p in unlisted:
        # GeoNames may lack a township. Not one it has in another county,
        # nor a parish where the parishes are the counties.
        if _own_unit(p) not in _SMALL_UNITS or not ranks or not ranks[-1] or small_units(p) or (
                _own_unit(p) in gaz.county_units(town.country, town.admin1)):
            return unsure(f'GeoNames has no "{p}" there')
    below: float = _feature_rank(itself or town)
    for r in (r or {_RANK_UNLISTED} for r in ranks):
        below = max((x for x in r if x < below), default=-1)
    if below < 0:
        return unsure('The hierarchy does not run in order from the place up to the country')
    level = min(_feature_rank(itself or town), _RANK_ADMIN2) + 1
    for far, g in namesakes if itself is town else towns:
        if far > _RIVAL_DISTANCE * km or county(g)[:level] == county(town)[:level] or not all(
                there for r, there in zip(ranks, found_at(g)) if r):
            continue
        if itself and itself is not town and not named_at(lookup, g) & {_feature_rank(itself)}:
            continue     # "Breton Co." is not the county of that one
        line = 'county' if (g.country, g.admin1) == (town.country, town.admin1) else 'state or country'
        return unsure(f'That is near a {line} line, with {gaz.describe(g)} about as near ({far:.1f} km)')

    full = _filled_hierarchy(row['name'], row['hierarchy'],
                             _PlaceMatch('hit', hit=itself or town,
                                         part_ranks=[r or {_RANK_UNLISTED} for r in ranks]), gaz)
    if not full:
        return {'why': 'GeoNames has nothing to add to its hierarchy'}
    if not (itself or parts or kind in _SETTLED_KINDS) and km <= _IN_TOWN_KM:
        own_name, _, above = full.partition(', ')
        full = f'{own_name}, {town.name}, {above}'
    return {'hierarchy': full, 'town': gaz.describe(town), 'km': km, 'nearest': town is towns[0][1],
            'geo': itself or town,
            'spelled': [f'GeoNames does not list "{p}" there, so it stays as you wrote it'
                        for p in unlisted]}


def _proposed_alt_names(geo: GeoRow, current_name: str, existing_alts: set[str],
                        taken: set[str] | None = None) -> list[str]:
    """Alt-name spellings worth adding: the gazetteer's name/asciiname when they
    differ from what the registry already records (case-folded comparison).

    `taken` holds the names and alt names of every OTHER place: a spelling
    another place already answers to is not added, since two places sharing
    a name is exactly what `fha places lint` warns about (PL002) and what
    keeps a claim's place text from linking."""
    have = {normalize_place_text(current_name)} | {normalize_place_text(a) for a in existing_alts}
    out: list[str] = []
    for cand in (geo.name, geo.asciiname):
        key = normalize_place_text(cand)
        if key and key not in have and key not in (taken or set()):
            have.add(key)
            out.append(cand)
    return out


def _block_indent(lines: list[str], start: int, end: int) -> str:
    """Infer the key indentation of a places.yaml block (the indent of its first
    `key:` line under `- id:`), defaulting to two spaces. Comment and blank
    lines are skipped: a hand comment may sit at any indent."""
    for line in lines[start + 1:end]:
        m = re.match(r'^(\s+)[^\s#]', line)
        if m:
            return m.group(1)
    return '  '


# A file saved with a byte-order mark carries it before the first entry.
_PLACE_ID_LINE_RE = re.compile(
    r'^(?:\N{ZERO WIDTH NO-BREAK SPACE})?\s*-\s+id:\s*'
    r'([PSCLHpsclh]-[0-9a-hjkmnp-tv-z]{10})\s*(?:#.*)?$')


def _locate_place_block(lines: list[str], place_id: str) -> tuple[int, int] | None:
    """[start, end) line span of the `- id:` block for `place_id`, or None.

    The one block grammar every surgical places.yaml writer shares (geocode,
    set, note): the block starts at the matching `- id:` line and ends at the
    next list item at the SAME or a shallower indent - not only at column 0,
    since the registry list may be written flush-left or uniformly indented
    (both valid YAML). A deeper-indented dash is a nested alt_names/history
    item inside the block, never a sibling, so it never ends the block."""
    pid = normalize_id(place_id)
    for i, line in enumerate(lines):
        m = _PLACE_ID_LINE_RE.match(line)
        if m and normalize_id(m.group(1)) == pid:
            return i, _place_block_end(lines, i)
    return None


def _place_spans(lines: list[str]) -> dict[str, tuple[int, int]]:
    """Every place's `_locate_place_block` span by id, in one pass, for a
    batch: looking each place up on its own reads the file once per place."""
    out: dict[str, tuple[int, int]] = {}
    for i, line in enumerate(lines):
        m = _PLACE_ID_LINE_RE.match(line)
        if m and (pid := normalize_id(m.group(1))) not in out:
            out[pid] = (i, _place_block_end(lines, i))
    return out


def _place_block_end(lines: list[str], start: int) -> int:
    """Where the block whose `- id:` line is `start` ends (`_locate_place_block`)."""
    # Measured after the byte-order mark: before it, an indented list reads
    # as indent 0 and the next entries would fall inside this one's block.
    start_indent = len(re.match(r'^(\s*)', lines[start].lstrip(chr(0xFEFF))).group(1))
    for j in range(start + 1, len(lines)):
        m = re.match(r'^(\s*)-\s', lines[j])
        if m and len(m.group(1)) <= start_indent:
            return j
    return len(lines)


_EMPTY_VALUE_COMMENT_RE = re.compile(
    r'''^\s*[^\s:#][^:#]*:(?:[ \t]*(?:\[\]|\{\}|~|null|''|""))?([ \t]+#.*)$''')


def _empty_value_comment(line: str) -> str:
    """The `#` comment, with the spaces before it, on a `key:` line whose
    value is empty ("  alt_names: []   # none found yet"), or ''. A writer
    that fills the value in appends it, so the owner's note stays on its
    line."""
    m = _EMPTY_VALUE_COMMENT_RE.match(line)
    return m.group(1) if m else ''


def _value_is_empty(span_lines: list[str]) -> bool:
    """Whether one `key: value` span holds no value: `[]`, `~`, `null`,
    nothing, or a value YAML cannot read (never treated as empty)."""
    try:
        parsed = yaml.safe_load('\n'.join(ln.strip() if i == 0 else ln
                                           for i, ln in enumerate(span_lines)))
    except yaml.YAMLError:
        return False
    if not isinstance(parsed, dict) or len(parsed) != 1:
        return False
    return next(iter(parsed.values())) in (None, [], '')


def _apply_geocode_to_yaml(
    text: str, place_id: str, lat: float | None, lon: float | None, alt_names: list[str],
    hierarchy: str | None = None,
) -> tuple[str, bool]:
    """Surgically set `coords:` (and add `alt_names:` when absent, and set a
    filled-in `hierarchy:` when given) on one place block, leaving `coords:`
    alone when `lat` is None, preserving every
    other line and comment. Returns (new_text, changed).

    Only the block whose `- id:` matches `place_id` (case-insensitive) is touched.
    An existing `coords:` line in that block is replaced; `alt_names:` is added
    only when the block has none (a human-curated list is never clobbered).
    `hierarchy` is the old hierarchy with missing levels added
    (`_filled_hierarchy`), so replacing the key loses none of its words.

    Block bounds come from `_locate_place_block` (shared with the set/note
    write-backs): the block ends at the next list item at the SAME or a
    shallower indent than the matched `- id:` line - not only at column 0
    (the registry list may be written flush-left or uniformly indented, and
    a deeper-indented dash is a nested alt_names/history item, never a
    sibling)."""
    lines = text.splitlines()
    span = _locate_place_block(lines, place_id)
    if span is None:
        return text, False
    start, end = span

    indent = _block_indent(lines, start, end)
    block = lines[start:end]

    coords_line = f'{indent}coords: [{lat}, {lon}]'
    coords_idx = None
    for k, line in enumerate(block):
        if re.match(rf'^{re.escape(indent)}coords:', line):
            coords_idx = k
    # An `alt_names:` that is present but empty (`[]`, nothing, `~`) counts
    # as missing, the way the index reads it, so the table and the write agree.
    alt_span = _key_span(block, 'alt_names', indent)
    has_alt = alt_span is not None and not _value_is_empty(block[alt_span[0]:alt_span[1]])
    # Read before any line is inserted above it.
    note = _empty_value_comment(block[alt_span[0]]) if alt_span is not None else ''

    if lat is None:
        pass   # only the hierarchy is filled in: his coordinates stay as written
    elif coords_idx is not None:
        block[coords_idx] = coords_line
    else:
        block.insert(1, coords_line)  # right after the `- id:` line

    if hierarchy:
        _set_block_key(block, 'hierarchy', indent,
                       [f'{indent}hierarchy: {yaml_inline(hierarchy)}'])

    if alt_names and not has_alt:
        # `_set_block_key` replaces an empty key in place, or adds the key
        # before any trailing blank lines so it stays in its own mapping. A
        # note on the empty line ("alt_names: []  # none found yet") stays.
        _set_block_key(block, 'alt_names', indent,
                       [f'{indent}alt_names: {yaml_inline(list(alt_names))}{note}'])

    new_lines = lines[:start] + block + lines[end:]
    trailing_nl = '\n' if text.endswith('\n') else ''
    return '\n'.join(new_lines) + trailing_nl, True


def _geocode_registry(text: str, proposals: list[dict]) -> tuple[str, str | None]:
    """The registry with every proposal written into it, and why that must not
    be written (`_lib.places_registry_edit_problem`) or None."""
    lines = text.splitlines()
    changes: dict[str, dict] = {}
    # From the last block up, so the spans above stay true.
    for (start, end), _old, new_block, pid, change in sorted(
            _geocode_edits(lines, proposals), key=lambda e: e[0], reverse=True):
        lines[start:end] = new_block.splitlines()
        changes[pid] = change
    new_text = '\n'.join(lines) + ('\n' if text.endswith('\n') else '')
    return new_text, places_registry_edit_problem(text, new_text, changes)


def _geocode_edits(lines: list[str], proposals: list[dict]) -> list[tuple]:
    """(span, block, new block, place id, {field: wanted}) for each proposal,
    each worked out on its own block and never on the whole file."""
    spans = _place_spans(lines)
    out = []
    for p in proposals:
        span = spans.get(normalize_id(p['place_id']))
        if span is None:
            continue
        block = '\n'.join(lines[span[0]:span[1]]) + '\n'
        new_block, _ = _apply_geocode_to_yaml(
            block, p['place_id'], p['lat'], p['lon'], p['alt_names'], p['hierarchy'])
        change = {} if p['lat'] is None else {'coords': [p['lat'], p['lon']]}
        if p['hierarchy']:
            change['hierarchy'] = p['hierarchy']
        if p['alt_names'] and not _entry_field(block, p['place_id'], 'alt_names'):
            change['alt_names'] = list(p['alt_names'])
        out.append((span, block, new_block, p['place_id'], change))
    return out


def _geocode_split(text: str, proposals: list[dict]) -> tuple[list[dict], list[tuple[dict, str]]]:
    """(the proposals this can write, [(proposal, why not)]), asked when the
    whole batch may not be written. Each entry is checked as a registry of
    its own, so finding the odd one out never reads the whole file again."""
    why = {pid: places_registry_edit_problem(old, new, {pid: change})
           for _span, old, new, pid, change in _geocode_edits(text.splitlines(), proposals)}
    return ([p for p in proposals if not why.get(p['place_id'])],
            [(p, why[p['place_id']]) for p in proposals if why.get(p['place_id'])])


def _place_block_text(text: str, place_id: str) -> str | None:
    """The place's whole block as text (None when it is gone): the snapshot
    a confirmed write compares against, so a place edited while the
    question was open is noticed."""
    lines = text.splitlines()
    span = _locate_place_block(lines, place_id)
    return None if span is None else '\n'.join(lines[span[0]:span[1]])


def _no_block_line(p: dict, text: str) -> str:
    """Why a place with something to add has no block this can edit."""
    who = f'{p["place_id"]} ({p["name"]})'
    if not re.search(rf'\bid["\']?\s*:\s*["\']?{re.escape(normalize_id(p["place_id"]))}\b',
                     text, re.IGNORECASE):
        return f'{who} is in the index but not in places.yaml; run `fha index` and try again.'
    adds = [f'  coords: [{p["lat"]}, {p["lon"]}]'] if p['lat'] is not None else []
    adds += [f'  hierarchy: {yaml_inline(p["hierarchy"])}'] if p['hierarchy'] else []
    return (f'{who}: its entry in places.yaml does not begin with a `- id:` line, so it was left '
            'as it is. To add by hand:\n' + '\n'.join(adds))


def _hierarchy_is_one_plain_line(text: str, place_id: str) -> bool:
    """Whether the place's `hierarchy:` is absent or a single line with no
    `#` comment, so replacing it with a filled-in one loses nothing."""
    lines = text.splitlines()
    span = _locate_place_block(lines, place_id)
    if span is None:
        return False
    block = lines[span[0]:span[1]]
    key = _key_span(block, 'hierarchy', _block_indent(lines, *span))
    if key is None:
        return True
    return key[1] - key[0] == 1 and '#' not in block[key[0]]


def _country_code(name: str, gaz: _Gazetteer) -> str | None:
    """The country a `--country` names, by any name the tools know it by, or
    its two-letter code."""
    words = re.sub(r'^\s*the\s+(?=\S)', '', name, flags=re.IGNORECASE)
    code = gaz.country_names.get(_geo_key(words))
    if code is None and (written := _written_country(name)):
        code = next((cc for key, cc in gaz.country_names.items()
                     if _written_country(key) == written), None)
    return code or (words.strip().upper() if words.strip().upper() in gaz.country_labels else None)


def _prepare_gazetteer(
    archive_root: Path, rows: list, *, offline: bool, progress, country: str | None = None,
) -> tuple[_Gazetteer | None, list[str]]:
    """Make sure the name files and every needed country are in the cache.

    Downloads (unless `offline`) the three name files when missing, then the
    dump of each country the places point at (`_place_countries`) that is not
    loaded yet, importing each into the SQLite cache. A place that points at
    no country searches the countries already loaded; nothing is fetched for
    it, unless `country` names one. Returns (gazetteer, notes) or (None,
    notes) when there is nothing to match against. A failed download is one plain note, never a traceback,
    and the other countries carry on."""
    gdir = archive_root / '.cache' / 'geonames'
    notes: list[str] = []
    missing = [f for f in _GEONAMES_NAME_FILES if not (gdir / f).is_file()]
    if missing:
        if offline:
            notes.append(
                'No GeoNames place-name data is saved yet, and --offline says not '
                'to fetch it. Run `fha places geocode --all` without --offline once '
                'to download it.')
            return None, notes
        progress('Downloading the GeoNames country, state and county names (one time)...')
        for fname in missing:
            err = _fetch_url(_GEONAMES_BASE_URL + fname, gdir / fname)
            if err:
                notes.append(
                    f'Could not download {fname} from GeoNames ({err}). Check the '
                    'internet connection and run the same command again.')
                return None, notes
    conn = None
    try:
        country_names, country_labels, capital_keys = _read_country_info(
            gdir / 'countryInfo.txt')
        conn = _open_gazetteer_db(gdir / _GAZETTEER_DB)
        _import_admin_codes(conn, gdir)
        gaz = _Gazetteer(conn, country_names, country_labels, capital_keys)
        gaz.asked = _country_code(country, gaz) if country is not None else None
        if country is not None and gaz.asked is None:
            conn.close()
            notes.append(f'GeoNames has no country called "{country}". Write its English name '
                         '(for example --country Poland) and run the command again.')
            return None, notes
        return _load_countries(gaz, gdir, rows, offline=offline, progress=progress,
                               notes=notes)
    except (OSError, UnicodeDecodeError, ValueError, sqlite3.DatabaseError) as e:
        if conn is not None:
            conn.close()
        if _cache_unavailable(e):
            notes.append(f'The saved GeoNames data in {gdir} is in use by another program or '
                         f'cannot be written to ({e}). Nothing was changed; try again later.')
            return None, notes
        notes.append(
            f'The saved GeoNames data in {gdir} could not be read ({e}). Delete that '
            'folder and run the command again to fetch it fresh.')
        return None, notes


def _load_countries(gaz: _Gazetteer, gdir: Path, rows: list, *, offline: bool,
                    progress, notes: list[str]) -> tuple[_Gazetteer | None, list[str]]:
    """The country half of `_prepare_gazetteer`: fetch and import the dump of
    every country the places point at. A general place (a country, state or
    region on its own) needs no coordinates, so it never causes a download;
    a country that is its own capital city (`_city_country`) does, since its
    capital is looked up in that country's data.
    Closes the cache itself when nothing could be loaded."""
    conn, country_labels = gaz.conn, gaz.country_labels
    wanted: set[str] = {gaz.asked} if gaz.asked else set()
    for r in rows:
        lookup, _parts, context = _place_name_and_context(r['name'], r['hierarchy'])
        if _is_general_name(_geo_key(lookup), context, gaz):
            continue
        wanted |= _place_countries(_geo_key(lookup), context, gaz)
    for cc in sorted(wanted - gaz.loaded):
        label = country_labels.get(cc, cc)
        zip_path = gdir / f'{cc}.zip'
        if not zip_path.is_file():
            if offline:
                notes.append(f'No GeoNames data saved for {label}; --offline skips '
                             'fetching it, so its places are not matched.')
                continue
            progress(f'Downloading the GeoNames places of {label} (one time; a large '
                     'country takes a few minutes)...')
            err = _fetch_url(f'{_GEONAMES_BASE_URL}{cc}.zip', zip_path)
            if err:
                notes.append(f'Could not download the GeoNames places of {label} ({err}); '
                             'its places are not matched this time. Run the command '
                             'again to retry.')
                continue
        progress(f'Reading the GeoNames places of {label}...')
        err = _import_country(conn, zip_path, cc)
        if err:
            notes.append(f'{err}.')
            continue
        gaz.loaded.add(cc)
    if not gaz.loaded and wanted:
        conn.close()
        notes.append('None of the countries these places name could be loaded from '
                     'GeoNames, so nothing was matched.')
        return None, notes
    # With nothing loaded and nothing wanted (only general places, or places
    # naming no country), the gazetteer still sorts out the general ones.
    return gaz, notes


def _registry_country_spellings(rows: list, gaz: _Gazetteer) -> None:
    """Prefer the registry's own way of writing a country in filled-in
    hierarchies: if most places end "USA", an added country reads "USA", not
    GeoNames' "United States". A spelling that is also one of the country's
    states ("England" for the United Kingdom) is not a name for the whole
    country, so it never stands in for one."""
    counts: dict[str, dict[str, int]] = {}
    for r in rows:
        parts = _hierarchy_parts(r['hierarchy'])
        if len(parts) < 2:
            continue
        key = _geo_key(parts[-1])
        cc = gaz.country_names.get(key)
        if cc and cc not in gaz.admin1_countries(key):
            spelled = counts.setdefault(cc, {})
            spelled[parts[-1]] = spelled.get(parts[-1], 0) + 1
    for cc, spelled in counts.items():
        gaz.country_labels[cc] = max(sorted(spelled), key=lambda s: spelled[s])


def _registry_division_spellings(rows: Iterable[dict], gaz: _Gazetteer, archive_root: Path) -> None:
    """The same for a state or county, so filling one place in never brings a
    second spelling of a county the archive already names (PL008)."""
    with PlaceLevels(rows, archive_root / '.cache' / 'geonames' / _GAZETTEER_DB) as levels:
        gaz.division_labels = levels.division_spellings()


def _fmt_coord(value: float) -> str:
    return f'{value:.5f}'.rstrip('0').rstrip('.')


def _own_spellings(hierarchy: str | None, before: str | None, geo: GeoRow, gaz: _Gazetteer) -> list[str]:
    """What to say of each level filled in with the archive's own spelling
    where GeoNames writes another. Only the two levels `geo` sits in are
    looked up, so a long registry costs nothing more per place."""
    had = {p.casefold() for p in _hierarchy_parts(before)}
    out = []
    for level, code in ((1, geo.admin1), (2, f'{geo.admin1}.{geo.admin2}')):
        ours = gaz.division_labels.get((geo.country, level, code))
        theirs = gaz.admin_label(geo.country, level, code) if ours else None
        if ours in _hierarchy_parts(hierarchy) and ours.casefold() not in had and theirs not in (None, ours):
            out.append(f'"{ours}" as your other places write it (GeoNames: "{theirs}")')
    return out


def _trail_lines(trails: list[dict]) -> list[str]:
    """The part of the review for places filled in from their coordinates."""
    lines = [f'From the coordinates of {_plural(len(trails), "place")}, the hierarchy would be:']
    for p in trails:
        lines.append(f'  {p["place_id"]} {p["name"]}: "{p["hierarchy"]}"')
        lines.append(f'      {_trail_town(p)}; '
                     + (f'now "{p["was"]}"' if p['was'] else 'it has no hierarchy now')
                     + ''.join(f'; {s}' for s in p['spelled']))
    return lines


def _trail_town(choice: dict) -> str:
    """Which town a hierarchy was read from, and how far off it is."""
    which = 'nearest town' if choice['nearest'] else 'nearest town that fits'
    return f'{which} {choice["town"]}, {choice["km"]:.1f} km away'


def _proposal_table(proposals: list[dict]) -> list[str]:
    """The one table the human reviews: place, coordinates, and what else is
    added (hierarchy, also-known-as names), one line per place."""
    width = min(max([len(p['name']) for p in proposals] + [5]), 30)
    lines = [f'  {"Place":<13} {"Name":<{width}}  {"Coordinates":<22} Also adds']
    for p in proposals:
        adds = []
        if p.get('kind'):
            # The pin is a building or burial ground, not a town: say so.
            adds.append(f'the pin is the {p["kind"]}')
        if p['hierarchy']:
            adds.append(f'hierarchy "{p["hierarchy"]}"')
            adds += p['spelled']
        if p['alt_names']:
            adds.append('also known as ' + ', '.join(p['alt_names']))
        if p['replaces']:
            adds.append(f'(replaces {p["replaces"]})')
        name = p['name'] if len(p['name']) <= width else p['name'][:width - 1] + '…'
        lines.append(f'  {p["place_id"]:<13} {name:<{width}}  {p["coords"]:<22} '
                     + ('; '.join(adds) or '-'))
    return lines


def run_geocode(
    archive_root: Path,
    fha_config: dict,
    *,
    place_id: str | None = None,
    country: str | None = None,
    offline: bool = False,
    dry_run: bool = False,
    confirm=None,
    progress=None,
) -> Result:
    """
    Fill in coordinates (and missing county/state/country, and GeoNames'
    spellings as also-known-as names) for registry places, from the saved
    GeoNames data, after ONE yes from the human for the whole batch.

    Every place without coordinates (or the one `place_id`) is matched
    (`_match_place`). The hits become one table, shown once with one
    question; a yes writes them all in one atomic rewrite of places.yaml, so
    the registry holds either every change or none. The AGENTS.md rule that
    coordinates are never written without the human's confirmation is that
    one question. Places with several fitting candidates are listed after,
    each candidate with the exact `fha places set --coords` command that
    settles it; places with no fit say why.

    A place that has coordinates and a hierarchy that stops before a country
    keeps the coordinates and gets the missing levels from them
    (`_trail_from_coords`), under the same one question.
    `country` fetches one country's data that no place names yet, and for one
    place keeps to that country's towns.

    `confirm` is a callable `(prompt: str) -> bool` (an interactive `[y/N]`
    reader by default; tests inject one). `progress` is a callable taking one
    line, for download progress while the run is under way (the CLI prints
    it to stderr). Network access happens only here, only for missing data,
    and never with `offline`.

    Returns a `Result` whose `data` is {'status': 'ok'|'failed'|'no-gazetteer'|
    'not-found', 'written': int, 'messages': [str, ...], 'proposals': [...],
    'ambiguous': [...], 'unmatched': [...]}, with `changed` listing
    `places.yaml` when it is written. `written` counts places written (or, in
    a dry run, that would be).
    """
    _exit_for = {
        'failed': EXIT_FAILURE, 'not-found': EXIT_WARNINGS,
        'no-gazetteer': EXIT_WARNINGS, 'ok': EXIT_CLEAN,
    }
    report: dict = {'proposals': [], 'ambiguous': [], 'unmatched': [], 'general': [],
                    'at_sea': [], 'unsure': False}

    def _geo_result(status: str, written: int, msgs: list[str],
                    changed: list[str] | None = None) -> Result:
        return Result(
            ok=(status == 'ok'),
            exit_code=_exit_for.get(status, EXIT_FAILURE),
            data={'status': status, 'written': written, 'messages': msgs, **report},
            changed=changed or [],
        )

    messages: list[str] = []
    if confirm is None:
        confirm = _interactive_confirm
    if progress is None:
        def progress(_line: str) -> None:
            return None

    conn = open_index_db(archive_root, _GEOCODE_REQUIRED_TABLES, strict=True)
    if conn is None:
        return _geo_result('failed', 0, messages)

    try:
        if place_id:
            pid = normalize_id(place_id)
            rows = conn.execute(
                'SELECT id, name, hierarchy, within, kind, lat, lon FROM places WHERE id = ?', (pid,)
            ).fetchall()
            if not rows:
                return _geo_result(
                    'not-found', 0,
                    [f'{fmt_id_display(pid)} is not in the place registry. Check the id '
                     f'with `fha find {fmt_id_display(pid)}`.'])
        else:
            rows = conn.execute(
                'SELECT id, name, hierarchy, within, kind, lat, lon FROM places ORDER BY id'
            ).fetchall()
        known = _saved_country_names(archive_root)
        # A place inside another is where that one is, and needs no hierarchy.
        short = {r['id'] for r in rows if None not in (r['lat'], r['lon']) and not r['within']
                 and _needs_trail(r, known)}
        if not place_id:
            rows = [r for r in rows if None in (r['lat'], r['lon']) or r['id'] in short]
        all_rows = conn.execute('SELECT id, name, hierarchy, within FROM places').fetchall()

        alts_by_place: dict[str, set[str]] = {}
        # Every name and alt name in the registry -> the places answering to it.
        names_in_use: dict[str, set[str]] = {}
        for r in all_rows:
            names_in_use.setdefault(normalize_place_text(r['name']), set()).add(r['id'])
        for r in conn.execute('SELECT place_id, alt_name FROM place_names'):
            alts_by_place.setdefault(r['place_id'], set()).add(r['alt_name'])
            names_in_use.setdefault(normalize_place_text(r['alt_name']), set()).add(r['place_id'])
    except sqlite3.OperationalError:
        print(
            'ERROR: .cache/index.sqlite is unreadable or has an incompatible schema. '
            'Run `fha index` to rebuild.',
            file=sys.stderr,
        )
        return _geo_result('failed', 0, messages)
    finally:
        conn.close()

    if not rows:
        messages.append('No places need geocoding (all have coordinates and a hierarchy '
                        'up to a country).')
        return _geo_result('ok', 0, messages)

    # Snapshot every place's block now, before any download: the run can
    # take minutes, and an edit the human makes meanwhile (workbench,
    # `fha places set`) must be noticed and kept, never written over.
    places_yaml = archive_root / 'places' / 'places.yaml'
    try:
        start_text = read_text_exact(places_yaml)
    except OSError as e:
        messages.append(f'ERROR: cannot read {places_yaml}: {e}. Check the file '
                        'exists and is not open elsewhere, then retry.')
        return _geo_result('failed', 0, messages)

    gaz, notes = _prepare_gazetteer(archive_root, rows, offline=offline, progress=progress,
                                    country=country)
    messages.extend(notes)
    if gaz is None:
        return _geo_result('no-gazetteer', 0, messages)

    # One place asked for: every candidate. A whole run: the first ten of
    # each, with a count of the rest and the command that lists them all.
    shown = None if place_id else _MAX_CANDIDATES_SHOWN
    try:
        _registry_country_spellings(all_rows, gaz)
        _registry_division_spellings(
            ({**dict(r), 'alt_names': sorted(alts_by_place.get(r['id'], ()))} for r in all_rows),
            gaz, archive_root)
        again = f'{fha_launcher()} places geocode ' + (
            f'--place {fmt_id_display(normalize_id(place_id))}' if place_id else '--all')
        for r in rows:
            pid_disp = fmt_id_display(r['id'])
            pinned = None not in (r['lat'], r['lon'])
            if place_is_at_sea(r['name'], r['hierarchy']):
                report['at_sea'].append(pid_disp)
                continue
            if pinned and _is_country_itself(r, gaz):
                report['general'].append(pid_disp)
                continue
            stays = 'it has coordinates and sits inside another place, so nothing is missing'
            if pinned and not r['within']:
                trail = _trail_from_coords(r, gaz, country=gaz.asked if place_id else None,
                                           again=again)
                base = {'place_id': pid_disp, 'name': r['name'], 'was': r['hierarchy']}
                if 'hierarchy' in trail:
                    trail['spelled'] += _own_spellings(
                        trail['hierarchy'], r['hierarchy'], trail.pop('geo'), gaz)
                    report['proposals'].append(
                        {**base, 'lat': None, 'lon': None, 'alt_names': [], **trail})
                    continue
                stays = trail['why']
                report['unsure'] = report['unsure'] or 'unsure' in trail
                if r['id'] in short or trail.get('conflict'):
                    report['unmatched'].append({
                        'place_id': pid_disp, 'name': r['name'],
                        'where': r['hierarchy'] or r['name'], 'reason': stays})
                    continue
            match = _match_place(r['name'], r['hierarchy'], gaz)
            where = r['hierarchy'] or r['name']
            if match.status == 'general':
                report['general'].append(pid_disp)
            elif pinned and match.status != 'hit':
                # He gave these coordinates: no other ones are put forward.
                report['unmatched'].append({'place_id': pid_disp, 'name': r['name'],
                                            'where': where, 'reason': stays})
            elif pinned and not r['within'] and _filled_hierarchy(r['name'], r['hierarchy'], match, gaz):
                # Other coordinates are only put forward for a whole hierarchy.
                report['unmatched'].append({'place_id': pid_disp, 'name': r['name'],
                                            'where': where, 'reason': stays})
            elif match.status == 'hit':
                geo = match.hit
                existing_alts = alts_by_place.get(r['id'], set())
                taken = {k for k in map(normalize_place_text, (geo.name, geo.asciiname))
                         if names_in_use.get(k, set()) - {r['id']}}
                alt_names = ([] if existing_alts else
                             _proposed_alt_names(geo, r['name'], set(), taken))
                for alt in alt_names:
                    names_in_use.setdefault(normalize_place_text(alt), set()).add(r['id'])
                hierarchy = _filled_hierarchy(r['name'], r['hierarchy'], match, gaz)
                report['proposals'].append({
                    'place_id': pid_disp, 'name': r['name'],
                    'lat': geo.lat, 'lon': geo.lon,
                    'coords': f'{_fmt_coord(geo.lat)}, {_fmt_coord(geo.lon)}',
                    'hierarchy': hierarchy,
                    'spelled': _own_spellings(hierarchy, r['hierarchy'], geo, gaz),
                    # A curated alt_names list is never extended or rewritten.
                    'alt_names': alt_names,
                    'replaces': (f'{_fmt_coord(r["lat"])}, {_fmt_coord(r["lon"])}'
                                 if r['lat'] is not None and r['lon'] is not None else None),
                    'kind': _SITE_KINDS.get(geo.fcode) if _is_site(geo) else None,
                    'match': gaz.describe(geo),
                })
            elif match.status in ('ambiguous', 'partial'):
                report['ambiguous'].append({
                    'place_id': pid_disp, 'name': r['name'], 'where': where,
                    'unmatched': match.unmatched, 'no_country': match.no_country,
                    'total': len(match.candidates),
                    'candidates': [{
                        'describe': gaz.describe(g),
                        'coords': f'{_fmt_coord(g.lat)}, {_fmt_coord(g.lon)}',
                        'command': (f'{fha_launcher()} places set {pid_disp} --coords '
                                    + shell_quote(f'{_fmt_coord(g.lat)}, {_fmt_coord(g.lon)}')),
                    } for g in match.candidates[:shown]],
                })
            else:
                searched = ', '.join(gaz.country_labels.get(c, c) for c in match.countries)
                add_country = ('its name and hierarchy name no country; add the country '
                               'to its hierarchy (for example ", USA") and run again')
                if match.status == 'no-data' and match.no_country:
                    reason = f'no GeoNames country data is saved yet, and {add_country}'
                elif match.status == 'no-data':
                    reason = f'no GeoNames data could be loaded for {searched}'
                elif match.no_country:
                    reason = f'no place of that name in {searched}; {add_country}'
                else:
                    reason = f'no place of that name in {searched}'
                report['unmatched'].append({
                    'place_id': pid_disp, 'name': r['name'], 'where': where,
                    'reason': reason,
                })
    except sqlite3.DatabaseError as e:
        gdb = archive_root / '.cache' / 'geonames' / _GAZETTEER_DB
        messages.append(f'The saved GeoNames data in {gdb} is damaged ({e}). Delete that '
                        'file and run the command again; it is rebuilt from the saved '
                        'downloads.')
        return _geo_result('no-gazetteer', 0, messages)
    finally:
        gaz.conn.close()

    proposals = report['proposals']
    changed: list[str] = []
    written = 0
    if proposals:
        # Preflight the whole batch against the registry as it stood when the
        # run began (the index the proposals came from matched it then).
        text = start_text
        kept = []
        lines = text.splitlines()
        spans = _place_spans(lines)
        for p in proposals:
            span = spans.get(normalize_id(p['place_id']))
            p['block'] = None if span is None else '\n'.join(lines[span[0]:span[1]])
            if span is None:
                messages.append(_no_block_line(p, text))
                continue
            if p['hierarchy'] and not _hierarchy_is_one_plain_line(p['block'], p['place_id']):
                # A hierarchy carrying a hand comment, or written over several
                # lines, is not rewritten: the comment would be lost.
                if p['lat'] is None:
                    messages.append(f'{p["place_id"]} ({p["name"]}): its hierarchy has a comment '
                                    'or several lines, so it is left as it is. Its coordinates '
                                    f'say "{p["hierarchy"]}"; add what is missing by hand.')
                    continue
                p['hierarchy'] = None
            kept.append(p)
        if kept and _geocode_registry(text, kept)[1]:
            # One entry written in a way this cannot edit must not stop the
            # rest; a file unreadable as it stands stops them all.
            problem = places_registry_edit_problem(text, text)
            if problem is None:
                kept, refused = _geocode_split(text, kept)
                messages.extend(f'{p["place_id"]} ({p["name"]}): {why}' for p, why in refused)
                problem = _geocode_registry(text, kept)[1] if kept else None
            if problem:
                messages.append(f'ERROR: {problem}')
                return _geo_result('failed', 0, messages)
        report['proposals'] = proposals = kept

    if proposals:
        n = len(proposals)
        pins = [p for p in proposals if p['lat'] is not None]
        trails = [p for p in proposals if p['lat'] is None]

        def what(pinned: int, filled: int, these: str = '') -> str:
            """What is written, in the words of the question and the report."""
            said = []
            for count, thing in ((pinned, 'coordinates'), (filled, 'the hierarchy')):
                if count:
                    said.append(f'{thing} for ' + ('this place' if these and count == 1
                                                   else these + _plural(count, 'place')))
            return ' and '.join(said)

        table = []
        if pins:
            table += [f'GeoNames found a match for {_plural(len(pins), "place")}:',
                      *_proposal_table(pins)]
        if trails:
            table += _trail_lines(trails)
            if n > 1:
                table.append('One yes writes them all. To take them one at a time, answer no and run '
                             f'`{fha_launcher()} places geocode --place L-id` for each.')
        asked = what(len(pins), len(trails), 'these ')
        if not dry_run:
            yes = confirm('\n'.join(table) + f'\nWrite {asked}?')
        if dry_run:
            messages.extend(table)
            messages.append(f'[dry-run] Would write {asked}. '
                            'Nothing written; run without --dry-run to review and apply.')
            written = n
        elif yes:
            # The question may stay open a long time, and the workbench,
            # `fha places set` or `fha confirm place` may write the registry
            # meanwhile. Re-read it now and apply the edits to what is there;
            # a place whose block changed since the table was built is
            # skipped, never overwritten.
            try:
                text = read_text_exact(places_yaml)
            except OSError as e:
                messages.append(f'ERROR: cannot read {places_yaml}: {e}. Nothing was '
                                'changed; check the file is not open elsewhere and retry.')
                return _geo_result('failed', 0, messages)
            still = []
            lines = text.splitlines()
            spans = _place_spans(lines)
            for p in proposals:
                start, end = spans.get(normalize_id(p['place_id']), (0, 0))
                if '\n'.join(lines[start:end]) != p['block']:
                    messages.append(f'{p["place_id"]} ({p["name"]}) changed in places.yaml '
                                    'while the question was open, so it was left as it is. '
                                    f'Run `fha index`, then `fha places geocode --place '
                                    f'{p["place_id"]}` to look again.')
                    continue
                still.append(p)
            written = len(still)
            new_text, problem = _geocode_registry(text, still)
            if problem:
                messages.append(f'ERROR: {problem}')
                return _geo_result('failed', 0, messages)
            if written:
                try:
                    # The registry for every place in the archive, rewritten
                    # whole: atomic, so it holds all of these changes or none.
                    write_text_exact_atomic(places_yaml, reapply_newline(new_text, text))
                except OSError as e:
                    messages.append(f'ERROR: cannot write {places_yaml}: {e}. Nothing was '
                                    'changed; check the file is not open elsewhere and retry.')
                    return _geo_result('failed', 0, messages)
                changed.append(str(places_yaml))
                filled = sum(p['lat'] is None for p in still)
                messages.append(f'Wrote {what(written - filled, filled)} to '
                                'places/places.yaml.')
            else:
                messages.append('Nothing written.')
        else:
            messages.append('Nothing written.')

    if report['ambiguous']:
        messages.append('')
        messages.append('Not written: more than one GeoNames entry could be these places. '
                        'If you know which, run its command:')
        for a in report['ambiguous']:
            head = f'  {a["place_id"]} {a["name"]} ({a["where"]})'
            if a['unmatched']:
                head += (': no entry fits "' + '", "'.join(a['unmatched'])
                         + '" in its hierarchy')
            elif a['no_country']:
                head += ': its name and hierarchy name no country, so please check it'
            messages.append(head)
            for c in a['candidates']:
                messages.append(f'    {c["describe"]} ({c["coords"]})')
                messages.append(f'      {c["command"]}')
            hidden = a['total'] - len(a['candidates'])
            if hidden > 0:
                messages.append(f'    and {hidden} more; to see them all: '
                                f'fha places geocode --place {a["place_id"]}')
    if report['unmatched']:
        messages.append('')
        messages.append('Not settled from GeoNames:')
        for u in report['unmatched']:
            messages.append(f'  {u["place_id"]} {u["name"]} ({u["where"]}): {u["reason"]}')
        if report['unsure']:
            messages.append('  To settle one: correct or finish its hierarchy in places/places.yaml, or, '
                            f'if its coordinates are wrong, run `{fha_launcher()} places set L-id '
                            '--coords "LAT, LON"`.')

    if report['general']:
        g = len(report['general'])
        messages.append('')
        messages.append(f'{g} general place{"" if g == 1 else "s"} (countries, states, '
                        f'regions) need{"s" if g == 1 else ""} no coordinates.')

    if report['at_sea']:
        messages.append('')
        messages.append(f'{_plural(len(report["at_sea"]), "place")} at sea: no country and no '
                        'coordinates to look up.')

    if written and not dry_run:
        messages.append('Next: run `fha index` so maps and place pages show what '
                        'was written.')
    return _geo_result('ok', written, messages, changed)


def _interactive_confirm(prompt: str) -> bool:
    try:
        ans = input(f'{prompt} [y/N] ').strip().lower()
    except EOFError:
        return False
    return ans in ('y', 'yes')


# ── Link: attach registered places to the claims that name them ─────────────────
# Write-time resolution (SPEC §15) links a claim as it is written. Claims written
# before their place was registered, or before an alt name was added, stay
# unlinked until `fha places link` applies the same rule to them. `fha places
# candidates --register` mints the places for the clusters that still have none.
# Both write the claim side the same way: `_lib.add_places_to_claims` adds one
# `place:` line and nothing else, each source record is rewritten whole and
# atomically, and a failure partway puts every file back as it was.

_LINK_REQUIRED_TABLES = ('claims', 'sources')
_REGISTER_REQUIRED_TABLES = ('claims', 'sources', 'places')


def _claim_source_paths(conn: sqlite3.Connection, archive_root: Path,
                        claim_ids: list[str]) -> dict[str, Path]:
    """Each claim's source record, from the index (a path relative to the
    archive root). The write reads the record itself and checks the claim is
    there, so a stale row can only make a claim be skipped, never misplaced."""
    out: dict[str, Path] = {}
    wanted = set(claim_ids)
    for row in conn.execute('SELECT c.id, s.path FROM claims c JOIN sources s ON s.id = c.source_id'):
        if row['id'] in wanted and row['path']:
            out[row['id']] = archive_root / row['path']
    return out


def _plan_claim_links(archive_root: Path, links: dict[str, str], paths: dict[str, Path],
                      accepts) -> tuple[dict[Path, tuple[str, str]], list[str], list[dict]]:
    """Work out every `place:` line to add, in memory, before anything is written.

    `links` maps a claim id to the place id it gets; `accepts(cid,
    place_text)` says whether the claim's `place_text` as it now stands in
    its record is still the text the link was decided on. Returns ({path:
    (original text, new text)}, [linked claim ids], [skipped: {claim_id,
    path, reason}]). Each record is read once and all of its links are
    planned together (`_lib.add_places_to_claims`), so a record holding
    thousands of claims costs the same two parses as one holding one. A
    claim this cannot link safely is skipped with a plain reason; the
    record's other claims still go ahead."""
    by_path: dict[Path, list[str]] = {}
    skipped: list[dict] = []
    for cid in sorted(links):
        path = paths.get(cid)
        if path is None:
            skipped.append({'claim_id': fmt_id_display(cid), 'path': '',
                            'reason': 'its source record is not in the index; run `fha index`'})
            continue
        by_path.setdefault(path, []).append(cid)

    def text_ok(cid: str, place_text) -> bool:
        return isinstance(place_text, str) and accepts(cid, place_text)

    plans: dict[Path, tuple[str, str]] = {}
    linked: list[str] = []
    for path, cids in sorted(by_path.items()):
        rel = _rel_display(path, archive_root)
        try:
            original = read_text_exact(path)
        except OSError as e:
            for cid in cids:
                skipped.append({'claim_id': fmt_id_display(cid), 'path': rel,
                                'reason': f'the record could not be read ({e})'})
            continue
        new, done, refused = add_places_to_claims(
            original, {cid: links[cid] for cid in cids}, text_ok)
        for cid in cids:
            if cid in refused:
                skipped.append({'claim_id': fmt_id_display(cid), 'path': rel,
                                'reason': refused[cid]})
        linked.extend(done)
        if new != original:
            plans[path] = (original, new)
    return plans, linked, skipped


def _rel_display(path: Path, archive_root: Path) -> str:
    try:
        return path.relative_to(archive_root).as_posix()
    except ValueError:
        return str(path)


def _write_all_or_nothing(writes: list[tuple[Path, str, str | None, str]]
                          ) -> tuple[str | None, list[tuple[Path, str]]]:
    """Write each (path, new text, original text or None for a new file,
    what the new text adds) in order, atomically per file.

    On the first failure every file already written is put back (or removed,
    if this run created it). Returns (None, []) when everything landed, else
    (the reason, [(path, what it now holds)] for each file that could not be
    put back), so the message never claims a full rollback that did not
    happen. Windows can refuse the restore for the same reason it refused
    the write (another program holding the file)."""
    done: list[tuple[Path, str | None, str]] = []
    for path, new_text, original, adds in writes:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            write_text_exact_atomic(path, new_text)
        except OSError as e:
            stuck: list[tuple[Path, str]] = []
            for back_path, back_text, back_adds in reversed(done):
                try:
                    if back_text is None:
                        back_path.unlink()
                    else:
                        write_text_exact_atomic(back_path, back_text)
                except OSError:
                    stuck.append((back_path, back_adds))
            return f'cannot write {path}: {e}', stuck
        done.append((path, original, adds))
    return None, []


def _failed_write_message(error: str, stuck: list[tuple[Path, str]], archive_root: Path,
                          *, nothing: str, retry: str) -> str:
    """The plain message for a failed batch write. `nothing` is the sentence
    for a clean rollback; when some files could not be put back, each is
    named with what it now holds, and `retry` is the next step."""
    if not stuck:
        return f'{error}. {nothing} Check the file is not open elsewhere and run again.'
    kept = '; '.join(f'{_rel_display(p, archive_root)} still holds {adds}' for p, adds in stuck)
    return (f'{error}. Some files could not be put back either, so they keep this run\'s '
            f'change: {kept}. Close any program holding them, then run `fha index` and '
            f'{retry} to finish; it picks up where this one stopped.')


def _plural(n: int, word: str, many: str | None = None) -> str:
    return f'{n} {word if n == 1 else (many or word + "s")}'


def _confirm_place_commands(claim_ids: list[str], place_ids: list[str]) -> list[str]:
    ids = ' '.join(fmt_id_display(c) for c in claim_ids)
    return [f'{fha_launcher()} confirm place {ids} --into {pid}' for pid in place_ids]


def _skipped_lines(skipped: list[dict]) -> list[str]:
    if not skipped:
        return []
    lines = ['', 'Left as they are:']
    for s in skipped:
        where = f' in {s["path"]}' if s['path'] else ''
        lines.append(f'  {s["claim_id"]}{where}: {s["reason"]}')
    return lines


def run_link(archive_root: Path, *, apply: bool = False) -> Result:
    """Attach `place:` to existing claims whose `place_text` fits a registered
    place by the write-time rule (SPEC §15, `_lib.place_text_fits`).

    A dry run unless `apply`: it lists every place text that fits exactly one
    registered place, with its claim count and the place, and says how many
    claims and records a run with `--apply` would change. `--apply` is the
    human's yes, so there is no further question. `place_text` is never
    altered; each claim gains one `place:` line. Texts that fit several
    places, or come close to one without fitting, are listed with the
    `fha confirm place` command that links them on the human's say-so.

    Every claim's `place_text` is matched once per distinct text against the
    registry read once. Claims of every status are linked, as the write-time
    rule links them when they are written.

    `data`: {'status': 'ok'|'failed', 'linked': int, 'files': int,
    'links': [{place_text, place_id, name, claim_ids}], 'ambiguous': [...],
    'near': [...], 'skipped': [{claim_id, path, reason}], 'messages': [...]}.
    `linked` and `files` count what was written, or in a dry run what would be.
    """
    data: dict = {'status': 'ok', 'linked': 0, 'files': 0, 'links': [], 'ambiguous': [],
                  'near': [], 'skipped': [], 'messages': []}
    messages = data['messages']

    def _failed(msg: str | None = None) -> Result:
        data['status'] = 'failed'
        if msg:
            messages.append(f'ERROR: {msg}')
        return Result(ok=False, exit_code=EXIT_FAILURE, data=data)

    rows, registry_error = read_places_registry(archive_root)
    if registry_error:
        return _failed(f'{registry_error} Nothing was linked; fix places.yaml and run again.')
    if not rows:
        messages.append('No places are registered yet, so there is nothing to link to. '
                        '`fha places candidates --register` registers the place names your '
                        'claims use most.')
        return Result(exit_code=EXIT_CLEAN, data=data)
    by_id = {normalize_id(str(r.get('id'))): r for r in rows}
    prepared = prepare_place_registry(rows)

    conn = open_index_db(archive_root, _LINK_REQUIRED_TABLES, strict=True)
    if conn is None:
        return _failed()
    try:
        claim_rows = conn.execute(
            "SELECT id, place_text FROM claims WHERE (place_id IS NULL OR place_id = '') "
            "AND place_text IS NOT NULL AND place_text != '' ORDER BY id").fetchall()
        texts: dict[str, list[str]] = {}
        for r in claim_rows:
            texts.setdefault(r['place_text'], []).append(r['id'])
        matched: dict[str, dict] = {}
        for text in texts:
            matched[text] = match_place_text_to_registry(archive_root, text, registry=(rows, None),
                                                         prepared=prepared)
        to_link = {cid: matched[t]['place_id'] for t, cids in texts.items()
                   if matched[t]['tier'] == 'exact' for cid in cids}
        paths = _claim_source_paths(conn, archive_root, list(to_link))
    except sqlite3.OperationalError:
        return _failed('.cache/index.sqlite is unreadable or has an incompatible schema. '
                       'Run `fha index` to rebuild it, then run this again.')
    finally:
        conn.close()

    for text, cids in sorted(texts.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        m = matched[text]
        if m['tier'] == 'exact':
            data['links'].append({'place_text': text, 'place_id': m['place_id'],
                                  'name': m['name'], 'claim_ids': cids})
        elif m['ambiguous_ids']:
            data['ambiguous'].append({'place_text': text, 'place_ids': m['ambiguous_ids'],
                                      'claim_ids': cids})
        elif m['tier'] == 'near':
            data['near'].append({'place_text': text, 'place_ids': [m['place_id']],
                                 'name': m['name'], 'claim_ids': cids})

    expected_text = {cid: normalize_place_text(t) for t, cids in texts.items() for cid in cids}
    plans, linked, skipped = _plan_claim_links(
        archive_root, to_link, paths,
        lambda cid, now: normalize_place_text(now) == expected_text.get(cid))
    data['skipped'] = skipped
    data['linked'] = len(linked)
    data['files'] = len(plans)
    linked_set = set(linked)

    def _place_label(pid: str) -> str:
        row = by_id.get(normalize_id(pid)) or {}
        label = f'{pid} {row.get("name") or ""}'.rstrip()
        hierarchy = row.get('hierarchy')
        return f'{label} ({hierarchy})' if isinstance(hierarchy, str) and hierarchy else label

    shown = [ln for ln in data['links'] if any(c in linked_set for c in ln['claim_ids'])]
    if shown:
        messages.append('These place texts each fit one registered place:')
        for ln in shown:
            n = sum(1 for c in ln['claim_ids'] if c in linked_set)
            messages.append(f'  "{ln["place_text"]}" ({_plural(n, "claim")}) -> '
                            f'{_place_label(ln["place_id"])}')
    if data['ambiguous']:
        messages.append('')
        messages.append('Not linked: each of these fits more than one registered place. If you '
                        'know which is meant, run its command:')
        for a in data['ambiguous']:
            messages.append(f'  "{a["place_text"]}" ({_plural(len(a["claim_ids"]), "claim")}) fits '
                            + ', '.join(_place_label(p) for p in a['place_ids']))
            messages.extend(f'    {c}' for c in _confirm_place_commands(a['claim_ids'], a['place_ids']))
    if data['near']:
        messages.append('')
        messages.append('Not linked: these are close to a registered place but do not fit it. '
                        'If one is the same place, run its command:')
        for a in data['near']:
            messages.append(f'  "{a["place_text"]}" ({_plural(len(a["claim_ids"]), "claim")}) is '
                            f'close to {_place_label(a["place_ids"][0])}')
            messages.extend(f'    {c}' for c in _confirm_place_commands(a['claim_ids'], a['place_ids']))
    messages.extend(_skipped_lines(skipped))

    if messages:
        messages.append('')
    if not plans:
        messages.append('No claims to link: every claim whose place text fits a registered '
                        'place is already linked.' if not skipped else 'No claims were linked.')
        return Result(exit_code=EXIT_CLEAN, data=data)
    summary = (f'{_plural(len(linked), "claim")} in '
               f'{_plural(len(plans), "source record")}')
    if not apply:
        messages.append(f'[dry-run] Would link {summary}. Nothing written; run '
                        '`fha places link --apply` to write them.')
        return Result(exit_code=EXIT_CLEAN, data=data)

    error, stuck = _write_all_or_nothing(
        [(p, new, old, 'its new place: lines') for p, (old, new) in plans.items()])
    if error:
        data['linked'] = data['files'] = 0
        return _failed(_failed_write_message(
            error, stuck, archive_root,
            nothing='Nothing was linked (every record is as it was).',
            retry='`fha places link --apply`'))
    result = Result(exit_code=EXIT_CLEAN, data=data)
    for p in plans:
        result.note_changed(p)
    messages.append(f'Linked {summary}.')
    # Its own line, so the command line can drop it once the index has caught
    # up with these records itself (#658 write-through).
    messages.append(_LINK_INDEX_REMINDER)
    return result


_LINK_INDEX_REMINDER = 'Next: run `fha index` so place pages and maps show them.'


# ── Register: one place per recurring cluster, one yes ──────────────────────────

def _new_place_block(place_id: str, plan: dict) -> list[str]:
    """The places.yaml lines for one newly registered place: id, name, and the
    coordinates, hierarchy and also-known-as names the gazetteer gave."""
    lines = [f'- id: {place_id}', f'  name: {yaml_inline(plan["name"])}']
    if plan.get('lat') is not None:
        lines.append(f'  coords: [{plan["lat"]}, {plan["lon"]}]')
    if plan.get('hierarchy'):
        lines.append(f'  hierarchy: {yaml_inline(plan["hierarchy"])}')
    if plan.get('alt_names'):
        lines.append(f'  alt_names: {yaml_inline(list(plan["alt_names"]))}')
    return lines


def _appended_registry(text: str, blocks: list[str]) -> tuple[str, str | None]:
    """The registry with new entries at its end, and why it must not be written
    or None. The new lines take the registry's own line ending, so a
    places.yaml saved by a Windows editor stays all CRLF."""
    nl = '\r\n' if '\r\n' in text else '\n'
    sep = '' if (not text or text.endswith('\n')) else nl
    new_text = text + sep + nl.join(blocks) + nl
    return new_text, places_registry_edit_problem(text, new_text, added='\n'.join(blocks))


def _register_table(new_places: list[dict], joins: list[dict]) -> list[str]:
    """The one list the human answers: each new place with what it gets, then
    each cluster that joins a place instead of becoming one."""
    lines: list[str] = []
    for p in new_places:
        n = sum(len(g['claim_ids']) for g in p['groups'])
        bits = []
        if p.get('lat') is not None:
            bits.append(f'coordinates {_fmt_coord(p["lat"])}, {_fmt_coord(p["lon"])}'
                        + (f' (the pin is the {p["kind"]})' if p.get('kind') else ''))
        elif p['pin'] == 'general':
            bits.append('a country, state or region: needs no coordinates')
        elif p['pin'] == 'ambiguous':
            bits.append('no coordinates yet: `fha places geocode` asks which GeoNames entry it is')
        else:
            bits.append('no coordinates yet')
        if p.get('hierarchy'):
            bits.append(f'hierarchy "{p["hierarchy"]}"')
        if p.get('alt_names'):
            bits.append('also known as ' + ', '.join(p['alt_names']))
        lines.append(f'  New place "{p["name"]}" ({_plural(n, "claim")}): ' + '; '.join(bits))
        for g in p['groups']:
            if g['label'] == p['name']:
                continue
            lines.append(f'    with "{g["label"]}" ({_plural(len(g["claim_ids"]), "claim")})')
    for j in joins:
        lines.append(f'  "{j["label"]}" ({_plural(len(j["claim_ids"]), "claim")}) links to '
                     f'{j["place_id"]} {j["name"]}, already registered')
    return lines


def _cluster_order(g: dict) -> tuple:
    """Biggest cluster first, then by label: the order every list here uses."""
    return (-len(g['claim_ids']), g['label'])


def _label_parts(label: str) -> tuple[str, frozenset[str]]:
    """A cluster label as (its first part, the set of its other parts), each
    folded the way the write-time rule folds them, for comparing spellings."""
    parts = [p for p in label.split(',') if p.strip()]
    if not parts:
        return '', frozenset()
    rest = frozenset(k for k in (place_part_key(p) for p in parts[1:]) if k)
    return place_first_key(parts[0]), rest


def _spelling_groups(clusters: list[dict]) -> tuple[list[list[dict]], list[tuple[dict, list[dict]]]]:
    """Which unmatched clusters are spellings of one new place.

    One label is contained in another when both name the same place first
    and every other part of the first appears in the second: "Fairview,
    Kansas" is contained in "Fairview, Breton County, Kansas", so the two are
    one place. Decided from the labels alone, so the answer is the same
    whichever cluster is bigger. A label contained in two longer labels that
    disagree ("Fairview, Breton County, Kansas" and "Fairview, Ellis County,
    Kansas") could be either town: it is returned on its own for the human,
    and neither place is registered from it.

    Returns ([clusters of one place, biggest first], [(ambiguous cluster,
    the clusters it could belong to)]), the places biggest first."""
    keys = [_label_parts(g['label']) for g in clusters]
    parent = list(range(len(clusters)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def inside(i: int, j: int) -> bool:
        return keys[i][0] == keys[j][0] and keys[i][1] <= keys[j][1]

    ambiguous: list[tuple[dict, list[dict]]] = []
    alone: set[int] = set()
    for i in range(len(clusters)):
        holders = [j for j in range(len(clusters)) if j != i and inside(i, j)]
        if any(not inside(a, b) and not inside(b, a) for a in holders for b in holders):
            ambiguous.append((clusters[i], sorted((clusters[j] for j in holders),
                                                   key=_cluster_order)))
            alone.add(i)
            continue
        for j in holders:
            parent[find(i)] = find(j)
    comps: dict[int, list[dict]] = {}
    for i, g in enumerate(clusters):
        if i not in alone:
            comps.setdefault(find(i), []).append(g)
    groups = [sorted(c, key=_cluster_order) for c in comps.values()]
    groups.sort(key=lambda c: (-sum(len(g['claim_ids']) for g in c), c[0]['label']))
    ambiguous.sort(key=lambda a: _cluster_order(a[0]))
    return groups, ambiguous


def _plan_new_place(clusters: list[dict], gaz, taken: set[str]) -> dict:
    """One new place for clusters that spell it differently, named with the
    most specific label (the one naming the most levels; then the biggest
    cluster). Coordinates, the missing hierarchy levels and GeoNames
    spellings come from a single fitting GeoNames entry for that label, from
    the data already saved; `taken` (every name already in use) keeps an
    added spelling from duplicating another place's."""
    label = min((g['label'] for g in clusters),
                key=lambda lb: (-len(_label_parts(lb)[1]),
                                -max(len(g['claim_ids']) for g in clusters if g['label'] == lb),
                                lb))
    match = _match_place(label, None, gaz) if gaz is not None else None
    hit = match.hit if match is not None and match.status == 'hit' else None
    plan = {'name': label, 'groups': sorted(clusters, key=_cluster_order), 'lat': None,
            'lon': None, 'hierarchy': None, 'alt_names': [], 'kind': None, 'gid': None,
            'pin': 'none'}
    if match is not None and match.status in ('general', 'ambiguous'):
        plan['pin'] = match.status
    if hit is not None:
        plan.update(pin='hit', lat=hit.lat, lon=hit.lon, gid=hit.gid,
                    hierarchy=_filled_hierarchy(label, None, match, gaz),
                    kind=_SITE_KINDS.get(hit.fcode) if _is_site(hit) else None)
        plan['alt_names'] = _proposed_alt_names(hit, label, set(), taken)
    taken.add(normalize_place_text(label))
    taken.update(normalize_place_text(a) for a in plan['alt_names'])
    return plan


def _hierarchy_above(row: dict | None, name: str | None) -> str:
    """A registered place's hierarchy without its own name in front, for a
    "may be" line: "Sangamon County, Illinois, USA"."""
    hierarchy = (row or {}).get('hierarchy')
    if not isinstance(hierarchy, str):
        return ''
    parts = [p.strip() for p in hierarchy.split(',') if p.strip()]
    if parts and name and place_first_key(parts[0]) == place_first_key(name.split(',')[0]):
        parts = parts[1:]
    return ', '.join(parts)


def _parts_not_fitting(label: str, place: dict) -> list[str]:
    """The later parts of a cluster label that keep it from fitting a
    registered place of the same name, each said plainly: a part the
    place's hierarchy does not hold ('"Massachusetts"'), or a County part
    the hierarchy does not write as a county ('a county written as "Cook
    County"'). These are what the human would add if it is the same place."""
    lacks = []
    for part in [p.strip() for p in label.split(',')[1:] if p.strip()]:
        key = place_part_key(part)
        if not key:
            continue
        if key not in place['levels']:
            lacks.append(f'"{part}"')
        elif _names_a_county(part) and not (place['levels'][key] if place['marked']
                                         else key in place['bare_county']):
            lacks.append(f'county written as "{part}"')
    return lacks


def _register_review_lines(review: list[dict], planned_ids: dict[str, str]) -> list[str]:
    """The clusters `--register` leaves for the human, each with the
    `fha confirm place` command that settles it. A cluster that could be
    several of the places this run registers names them by their new ids
    once `planned_ids` holds them, and by name before."""
    review_lines: list[str] = []
    if review:
        review_lines += ['', 'Not registered: these need you to say which place is meant.']
        for r in review:
            head = f'  "{r["label"]}" ({_plural(len(r["claim_ids"]), "claim")})'
            if r.get('planned'):
                head += (' could be any of the new places "' + '", "'.join(r['planned'])
                         + '", so it is not linked')
                ids = [planned_ids.get(n) for n in r['planned']]
                if all(ids):
                    review_lines.append(head + '. If you know which, run its command:')
                    review_lines.extend(f'    {c}' for c in _confirm_place_commands(
                        r['claim_ids'], ids))
                else:
                    review_lines.append(head + '; once they are registered, this command '
                                        'names the one to run for each.')
                continue
            if r.get('maybe'):
                ids = ' '.join(fmt_id_display(c) for c in r['claim_ids'])
                for cand in r['maybe']:
                    where = f'{cand["where"]}; ' if cand['where'] else ''
                    review_lines.append(f'{head} may be {cand["name"]} ({where}'
                                        f'{cand["place_id"]}); it is not registered yet.')
                    review_lines.append(f'    If it is the same place: {fha_launcher()} confirm place {ids} '
                                        f'--into {cand["place_id"]}')
                    if cand['lacks']:
                        review_lines.append(
                            f'      (its hierarchy has no {", ".join(cand["lacks"])}; adding '
                            'that, if it is the same place, lets text like this link by itself)')
                review_lines.append(f'    If it is a different place: {fha_launcher()} confirm place {ids} '
                                    f'--name={shell_quote(r["label"])}')
                continue
            what = 'is close to' if r['near'] else 'fits'
            review_lines.append(f'{head} {what} {", ".join(r["place_ids"])}; if one is meant:')
            review_lines.extend(f'    {c}' for c in _confirm_place_commands(r['claim_ids'],
                                                                           r['place_ids']))

    return review_lines


def run_register_candidates(
    archive_root: Path,
    fha_config: dict,
    *,
    threshold: int = 3,
    include_suggested: bool = False,
    dry_run: bool = False,
    confirm=None,
) -> Result:
    """Register a place for every place-text cluster of `threshold` or more
    claims (`fha places candidates --register`), and link the clusters'
    claims to them, after ONE yes from the human for the whole list.

    Each cluster (biggest first) becomes one of:

    - a link to an already-registered place, when its label fits exactly one
      by the write-time rule (`_lib.place_text_fits`);
    - part of one new place with the other spellings of it
      (`_spelling_groups`, decided from the labels alone, whatever the
      cluster sizes), or with a group GeoNames matched to the same entry
      ("Chicago, Illinois" and "Chicago, Cook, Illinois" make one place);
    - a new place named with the cluster's label, carrying the coordinates,
      missing county/state/country and spellings GeoNames gives, read only
      from the GeoNames data already saved in `.cache/geonames/` (nothing is
      downloaded). A country, state or region needs no coordinates; a name
      GeoNames has more than once gets none, and `fha places geocode` asks
      about it later. Population never picks.
    - left out and listed for the human, when its label fits several
      registered places or comes close to one without fitting.

    The list is shown once and `confirm` asks once (`[y/N]` by default;
    tests inject one). A yes re-reads `places.yaml`: a cluster whose label
    now fits a place registered in the meantime, or whose target place's
    block changed, is left out with a line saying so. The new places are
    appended in one atomic rewrite of `places.yaml`, then each source record
    gains its `place:` lines; a failure puts every file back. `--dry-run`
    prints the same list, including every claim that would be skipped.

    `data`: {'status', 'registered': int, 'linked': int, 'new_places': [...],
    'joins': [...], 'review': [...], 'skipped': [...], 'messages': [...]}.
    """
    data: dict = {'status': 'ok', 'registered': 0, 'linked': 0, 'new_places': [],
                  'joins': [], 'review': [], 'skipped': [], 'messages': []}
    messages = data['messages']
    if confirm is None:
        confirm = _interactive_confirm

    def _failed(msg: str | None = None) -> Result:
        data['status'] = 'failed'
        if msg:
            messages.append(f'ERROR: {msg}')
        return Result(ok=False, exit_code=EXIT_FAILURE, data=data)

    places_yaml = archive_root / 'places' / 'places.yaml'
    rows, registry_error = read_places_registry(archive_root)
    if registry_error:
        return _failed(f'{registry_error} Nothing was registered; fix places.yaml and run again.')
    try:
        start_text = read_text_exact(places_yaml) if places_yaml.exists() else ''
    except OSError as e:
        return _failed(f'cannot read {places_yaml}: {e}. Check the file is not open '
                       'elsewhere, then run again.')

    conn = open_index_db(archive_root, _REGISTER_REQUIRED_TABLES, strict=True)
    if conn is None:
        return _failed()
    try:
        groups = _place_text_candidates(conn, threshold, include_suggested=include_suggested)
        paths = _claim_source_paths(conn, archive_root,
                                    [c for g in groups for c in g['claim_ids']])
    except sqlite3.OperationalError:
        return _failed('.cache/index.sqlite is unreadable or has an incompatible schema. '
                       'Run `fha index` to rebuild it, then run this again.')
    finally:
        conn.close()
    if not groups:
        messages.append(f'No unlinked place text recurs {threshold} or more times, so there '
                        'is nothing to register.')
        return Result(exit_code=EXIT_CLEAN, data=data)

    prepared = prepare_place_registry(rows)
    by_id = {p['id']: p for p in prepared}
    rows_by_id = {normalize_id(str(r.get('id'))): r for r in rows}
    taken = {normalize_place_text(n) for r in rows
             for n in [r.get('name'), *(r.get('alt_names') or [])] if isinstance(n, str)}

    # Coordinates come only from the GeoNames data already saved: this run
    # never downloads. Without it, places are registered without coordinates.
    gaz = None
    try:
        gaz, _notes = _prepare_gazetteer(
            archive_root, [{'name': g['label'], 'hierarchy': None} for g in groups],
            offline=True, progress=lambda _line: None)
        if gaz is not None:
            _registry_country_spellings(
                [{'name': r.get('name'), 'hierarchy': r.get('hierarchy')} for r in rows], gaz)
            _registry_division_spellings(rows, gaz, archive_root)
    except sqlite3.DatabaseError:
        gaz = None

    new_places: list[dict] = []
    pending: list[dict] = []
    for g in groups:
        label = g['label']
        m = match_place_text_to_registry(archive_root, label, registry=(rows, None),
                                         prepared=prepared)
        if m['tier'] == 'exact':
            data['joins'].append({'label': label, 'claim_ids': g['claim_ids'],
                                  'key': g['key'], 'place_id': m['place_id'],
                                  'name': (by_id.get(normalize_id(m['place_id'])) or {})
                                  .get('name') or m['name']})
        elif m['ambiguous_ids'] or m['tier'] == 'near':
            data['review'].append({'label': label, 'claim_ids': g['claim_ids'],
                                   'place_ids': m['ambiguous_ids'] or [m['place_id']],
                                   'near': m['tier'] == 'near'})
        else:
            # The label names a registered place but does not fit its
            # hierarchy (often a county the registry writes bare). A new
            # place here would be a second Chicago: ask instead.
            first = place_first_key(label.split(',')[0])
            same = [p for p in prepared if first and first in p['first']]
            if same:
                data['review'].append({
                    'label': label, 'claim_ids': g['claim_ids'], 'near': False,
                    'maybe': [{'place_id': fmt_id_display(p['id']), 'name': p['name'],
                               'where': _hierarchy_above(rows_by_id.get(p['id']), p['name']),
                               'lacks': _parts_not_fitting(label, p)} for p in same],
                    'place_ids': [fmt_id_display(p['id']) for p in same]})
            else:
                pending.append(g)

    # Spellings of one place, worked out from the labels alone so the answer
    # never depends on which cluster happens to be bigger.
    components, ambiguous = _spelling_groups(pending)
    for g, containers in ambiguous:
        data['review'].append({'label': g['label'], 'claim_ids': g['claim_ids'],
                               'place_ids': [], 'near': False,
                               'planned': [c['label'] for c in containers]})

    try:
        for comp in components:
            plan = _plan_new_place(comp, gaz, taken)
            # GeoNames can tie two spellings the labels could not ("Fairview,
            # Breton County, Kansas" and "Fairview City, Kansas"): one entry,
            # one place.
            twin = next((p for p in new_places
                         if plan['gid'] is not None and p['gid'] == plan['gid']), None)
            if twin is not None:
                twin['groups'] = sorted(twin['groups'] + comp, key=_cluster_order)
                continue
            new_places.append(plan)
    except sqlite3.DatabaseError as e:
        return _failed(f'the saved GeoNames data in .cache/geonames is damaged ({e}). Delete '
                       'that folder and run again; nothing was written.')
    finally:
        if gaz is not None:
            gaz.conn.close()
    new_places.sort(key=lambda p: (-sum(len(g['claim_ids']) for g in p['groups']), p['name']))
    place_of = {g['label']: p['name'] for p in new_places for g in p['groups']}
    for r in data['review']:
        if r.get('planned'):
            r['planned'] = sorted({place_of.get(lb, lb) for lb in r['planned']})

    # Plan every claim edit now, against a stand-in id, so the preview names
    # every claim the write would have to skip.
    def _claim_links(placeholder: dict[int, str]) -> dict[str, str]:
        out: dict[str, str] = {}
        for i, p in enumerate(new_places):
            for g in p['groups']:
                out.update({cid: placeholder[i] for cid in g['claim_ids']})
        for j in data['joins']:
            out.update({cid: j['place_id'] for cid in j['claim_ids']})
        return out

    cluster_key = {cid: g['key'] for g in groups for cid in g['claim_ids']}

    def _accepts(cid: str, now: str) -> bool:
        return place_text_cluster_key(now) == cluster_key.get(cid)

    stand_in = {i: f'l-{i:010d}' for i in range(len(new_places))}
    _plans, linked, skipped = _plan_claim_links(archive_root, _claim_links(stand_in), paths,
                                                _accepts)

    def _describe() -> list[dict]:
        return [{k: v for k, v in p.items() if k != 'groups'}
                | {'labels': [g['label'] for g in p['groups']],
                   'claim_ids': [c for g in p['groups'] for c in g['claim_ids']]}
                for p in new_places]

    data['new_places'] = _describe()
    data['skipped'] = skipped

    planned_ids: dict[str, str] = {}

    def _review_lines() -> list[str]:
        return _register_review_lines(data['review'], planned_ids)

    review_lines = _review_lines()

    if not new_places and not data['joins']:
        messages.extend(review_lines[1:] if review_lines else [])
        messages.extend(_skipped_lines(skipped))
        return Result(exit_code=EXIT_CLEAN, data=data)

    if new_places:
        # Can this registry take an entry at its end at all? Asked before the
        # list is shown, so he never answers a question that cannot be kept.
        problem = _appended_registry(start_text, _new_place_block('l-0000000000', new_places[0]))[1]
        if problem:
            return _failed(problem)

    table = [f'Register {_plural(len(new_places), "new place")} and link '
             f'{_plural(len(linked), "claim")}:', *_register_table(new_places, data['joins'])]
    question = (f'Register {_plural(len(new_places), "place")} and link '
                f'{_plural(len(linked), "claim")}?')
    if dry_run:
        messages.extend(table)
        messages.extend(review_lines)
        messages.extend(_skipped_lines(skipped))
        messages.append('')
        messages.append(f'[dry-run] {question[:-1].replace("Register", "Would register", 1)}. '
                        'Nothing written; run without --dry-run to review and answer yes.')
        data['registered'] = len(new_places)
        data['linked'] = len(linked)
        return Result(exit_code=EXIT_CLEAN, data=data)

    if not confirm('\n'.join(table + review_lines + _skipped_lines(skipped)) + '\n' + question):
        messages.append('Nothing written.')
        return Result(exit_code=EXIT_CLEAN, data=data)

    # The question may stay open a long time. Re-read the registry and leave
    # out whatever it now answers differently.
    rows_now, registry_error = read_places_registry(archive_root)
    if registry_error:
        return _failed(f'{registry_error} Nothing was written; fix places.yaml and run again.')
    try:
        now_text = read_text_exact(places_yaml) if places_yaml.exists() else ''
    except OSError as e:
        return _failed(f'cannot read {places_yaml}: {e}. Nothing was written.')
    if now_text != start_text:
        prepared_now = prepare_place_registry(rows_now)
        for p in list(new_places):
            if any(match_place_text_to_registry(archive_root, g['label'], registry=(rows_now, None),
                                                prepared=prepared_now)['tier'] == 'exact'
                   for g in p['groups']):
                new_places.remove(p)
                messages.append(f'"{p["name"]}" was registered while the question was open, so '
                                'it was left out. Run `fha index`, then `fha places link`.')
        for j in list(data['joins']):
            if _place_block_text(now_text, j['place_id']) != _place_block_text(start_text,
                                                                               j['place_id']):
                data['joins'].remove(j)
                messages.append(f'{j["place_id"]} {j["name"]} changed while the question was '
                                f'open, so "{j["label"]}" was not linked to it. Run `fha index`, '
                                'then `fha places candidates --register` to look again.')

    new_ids = [fmt_id_display(normalize_id(i))
               for i in mint_ids('L', len(new_places), archive_root)] if new_places else []
    plans, linked, skipped = _plan_claim_links(
        archive_root, _claim_links(dict(enumerate(new_ids))), paths, _accepts)
    data['skipped'] = skipped
    blocks: list[str] = []
    for pid, p in zip(new_ids, new_places):
        blocks.extend(_new_place_block(pid, p))
    writes: list[tuple[Path, str, str | None, str]] = []
    if blocks:
        new_registry, problem = _appended_registry(now_text, blocks)
        if problem:
            return _failed(problem)
        writes.append((places_yaml, new_registry,
                       now_text if places_yaml.exists() else None,
                       'the newly registered places'))
    writes.extend((path, new, old, 'its new place: lines') for path, (old, new) in plans.items())
    if not writes:
        messages.append('Nothing written.')
        messages.extend(_skipped_lines(skipped))
        return Result(exit_code=EXIT_CLEAN, data=data)
    error, stuck = _write_all_or_nothing(writes)
    if error:
        return _failed(_failed_write_message(
            error, stuck, archive_root,
            nothing='Nothing was registered or linked (every file is as it was).',
            retry='`fha places candidates --register`'))

    result = Result(exit_code=EXIT_CLEAN, data=data)
    for path, _new, _old, _adds in writes:
        result.note_changed(path)
    data['registered'] = len(new_ids)
    data['linked'] = len(linked)
    data['new_places'] = _describe()
    for pid, entry in zip(new_ids, data['new_places']):
        entry['place_id'] = pid
    messages.append(f'Registered {_plural(len(new_ids), "place")} and linked '
                    f'{_plural(len(linked), "claim")}.')
    for pid, p in zip(new_ids, new_places):
        messages.append(f'  {pid} {p["name"]}')
    planned_ids.update({p['name']: pid for pid, p in zip(new_ids, new_places)})
    messages.extend(_review_lines())
    messages.extend(_skipped_lines(skipped))
    without = sum(1 for p in new_places if p['lat'] is None and p['pin'] != 'general')
    nxt = 'Next: run `fha index` so place pages and maps show them'
    if without:
        nxt += (f', then `fha places geocode --all` for the {_plural(without, "place")} still '
                'without coordinates (it shows what it finds and asks before writing)')
    messages.append(nxt + '.')
    return result


# ── Registry write-backs (set / note) ─────────────────────────────────────────
# The human-directed edits the workbench place page drives: coordinates, the
# alt-names ("also known as") list, the dated `history:` entries, and a dated
# research note appended to `notes:`. All of them are the same text surgery
# `_apply_geocode_to_yaml` performs - one block, one key, comments and every
# other entry untouched. The AGENTS.md rule "no editing places.yaml
# coordinates without human confirmation" is satisfied by construction here:
# unlike geocode (which INFERS coordinates and so asks [y/N] per write),
# these engines only ever write values the human personally supplied - typed
# into the command or into the workbench form, previewed as a dry-run diff,
# and applied by their own click. The command IS the confirmation, the same
# way directing `fha claim` is the human's accept.

def _key_span(block: list[str], key: str, indent: str) -> tuple[int, int] | None:
    """[start, end) span of `key:` plus its continuation lines within a block.

    A mapping value may continue over following lines (a block scalar, a
    multi-line list) - every continuation line is MORE indented than the key,
    or is a list item at the key's own indent. A value opened with a bracket
    on the key's line runs to the bracket that closes it, at any indent. A `#` comment at the key's
    indent or left of it belongs to the value only when more of the value
    follows: one after the last item may be about the next field.
    An internal blank line belongs to the value only when more-indented
    content follows it, so the span ends after the LAST more-indented line
    and a trailing blank separator between registry entries is never
    swallowed into a rewrite."""
    key_re = re.compile(rf'^{re.escape(indent)}{re.escape(key)}:')
    for k, line in enumerate(block):
        if not key_re.match(line):
            continue
        if re.match(r'\s*[\[{]', line[len(indent) + len(key) + 1:]):
            for j in range(k, len(block)):
                try:
                    safe_load_yaml('\n'.join(block[k:j + 1]))
                    return k, j + 1
                except yaml.YAMLError:
                    continue          # not closed yet
        last_content = k
        for j in range(k + 1, len(block)):
            if not block[j].strip():
                continue
            depth = len(re.match(r'^(\s*)', block[j]).group(1))
            # YAML lets a list sit at its key's own indent ("history:" with
            # "- {...}" straight below it). Left out of the span, those lines
            # stayed behind a rewrite and the registry no longer parsed.
            if depth > len(indent) or (depth == len(indent)
                                       and re.match(r'\s*-(\s|$)', block[j])):
                last_content = j
            elif not block[j].lstrip().startswith('#'):
                break
        return k, last_content + 1
    return None


def _set_block_key(block: list[str], key: str, indent: str, value_lines: list[str]) -> None:
    """Replace `key:`'s span with `value_lines`, or insert them into the block.

    In-place. A fresh key lands before any trailing blank separator lines
    (the same rule `_apply_geocode_to_yaml` follows for alt_names) so it
    stays attached to its own mapping instead of drifting toward the next
    entry."""
    span = _key_span(block, key, indent)
    if span is not None:
        block[span[0]:span[1]] = value_lines
        return
    insert_at = len(block)
    while insert_at > 0 and not block[insert_at - 1].strip():
        insert_at -= 1
    block[insert_at:insert_at] = value_lines


def _list_lines(block: list[str], key: str, indent: str, values: list, read, render) -> list[str]:
    """The lines for `key:` holding `values`, each value already there keeping
    its own lines: its comments, and any `source:` or `note:` beside it.

    `--history` and `--aka` are given the whole list again, and the one new
    entry must not cost the others what he wrote on them. `read` turns a
    parsed item into the form `values` uses, `render` writes a new one. A
    list in brackets (`[A, B]`) has no lines to keep: `_bracket_list` reads it."""
    out = [f'{indent}{key}:']
    dash = f'{indent}  '
    items: list[list[str]] = []
    waiting: list[str] = []           # comments and blanks: they go with the item below
    span = _key_span(block, key, indent)
    if span is not None and re.match(rf'^{re.escape(indent)}{key}:\s*(#.*)?$', block[span[0]]):
        out = [block[span[0]]]
        body = block[span[0] + 1:span[1]]
        first = next((m for ln in body if (m := re.match(r'^(\s*)-(\s|$)', ln))), None)
        if first:
            dash = first.group(1)
        for line in body:
            if re.match(rf'^{re.escape(dash)}-(\s|$)', line):
                items.append([*waiting, line])
                waiting = []
            elif items and line.strip() and len(line) - len(line.lstrip()) > len(dash):
                items[-1] += [*waiting, line]
                waiting = []
            else:
                waiting.append(line)

    def value_of(item: list[str]):
        try:
            loaded = safe_load_yaml('\n'.join(item))
            return read(loaded[0]) if isinstance(loaded, list) and loaded else None
        except yaml.YAMLError:
            return None
    held = [(value_of(item), item) for item in items]
    for value in values:
        at = next((i for i, (was, _) in enumerate(held) if was == value), None)
        out += held.pop(at)[1] if at is not None else [f'{dash}- {render(value)}']
    return out + waiting


def _bracket_list(lines: list[str]) -> tuple[list, str, bool] | None:
    """A `key: [...]` span read as (its items, the comment after the closing
    bracket, whether a comment sits inside it), or None when the value is not
    a bracketed list. A comment inside has no place to go in a rewrite."""
    text = '\n'.join(lines)
    try:
        value = next(iter(safe_load_yaml(text).values()))
        tokens = [t for t in yaml.scan(text) if t.end_mark.index > t.start_mark.index]
    except (yaml.YAMLError, AttributeError, StopIteration):
        return None
    if not isinstance(value, list) or not isinstance(tokens[-1], yaml.FlowSequenceEndToken):
        return None
    inside = any('#' in text[a.end_mark.index:b.start_mark.index]
                 for a, b in zip(tokens, tokens[1:]))
    after = text[tokens[-1].end_mark.index:].strip()
    return value, after.split('\n')[0], inside or '\n' in after


def _history_value(item) -> dict | None:
    """A `history:` entry as `_parse_history_lines` would give it."""
    if not isinstance(item, dict):
        return None
    out = {}
    if period := str(item.get('period') or '').strip():
        out['period'] = _history_period(period) or period
    out['hierarchy'] = str(item.get('hierarchy') or '').strip()
    return out


# Minutes start only after a degree mark or a space, seconds only after a
# minute mark or a space: with every separator optional, a slipped mark
# ("39°33"N") or a run of digits ("012345N") was split into some other
# degrees/minutes/seconds and stored as a wrong pin that looked right.
_COORD_HALF_RE = re.compile(
    r'^(?P<pre>[NSEW])?\s*(?P<sign>[+-])?\s*(?P<deg>\d{1,3}(?:\.\d+)?)\s*°?\s*'
    r'(?:(?<=[°\s])(?P<min>\d{1,2}(?:\.\d+)?)\s*\'?\s*'
    r'(?:(?<=[\'\s])(?P<sec>\d{1,2}(?:\.\d+)?)\s*"?)?)?'
    r'\s*(?P<post>[NSEW])?$')
_COORD_COMMA_HINT = 'Put a comma between them, like 39°33\'47"N, 95°07\'18"W.'


def _normalise_coord_text(raw: str) -> str:
    """Strip one pair of brackets and fold look-alike degree, minute and
    second marks (a copied gravestone listing) to plain ones; uppercase the
    direction letters."""
    text = str(raw).strip()
    if len(text) >= 2 and (text[0], text[-1]) in (('[', ']'), ('(', ')')):
        text = text[1:-1].strip()
    for odd in ('º', '˚'):
        text = text.replace(odd, '°')
    text = text.replace("''", '"')
    for odd in ('′', '’', '‘'):
        text = text.replace(odd, "'")
    for odd in ('″', '”', '“'):
        text = text.replace(odd, '"')
    return text.upper()


def _parse_coord_half(text: str, which: str) -> tuple[float, str | None] | str:
    """One half of a degrees-minutes-seconds pair: return (signed value,
    N/S/E/W letter or None) or a plain error naming the half (`which`)."""
    half = text.strip()
    m = _COORD_HALF_RE.match(half)
    if not m:
        if re.search(r'\d-\d', half):
            return (f'the {which} part {half!r} has hyphens between degrees, minutes '
                    'and seconds, which look like minus signs. Write it as '
                    '39°33\'47"N or 39 33 47 N.')
        return (f'could not read the {which} part {half!r} as degrees, minutes '
                'and seconds. It looks like 39°33\'47"N or 39.5631.')
    pre, post = m.group('pre'), m.group('post')
    if pre and post:
        return f'the {which} part {half!r} has two direction letters; give one.'
    letter = pre or post
    if letter and m.group('sign'):
        return (f'the {which} part {half!r} has both a sign and a direction letter; '
                'give either a minus sign or a direction letter, not both.')
    deg, mins, secs = m.group('deg'), m.group('min'), m.group('sec')
    if mins is not None and '.' in deg:
        return f'the {which} part {half!r}: degrees must be a whole number when minutes are given.'
    if secs is not None and '.' in mins:
        return f'the {which} part {half!r}: minutes must be a whole number when seconds are given.'
    if mins is not None and float(mins) >= 60:
        return f'the {which} part {half!r}: minutes must be under 60.'
    if secs is not None and float(secs) >= 60:
        return f'the {which} part {half!r}: seconds must be under 60.'
    value = (float(deg) + (float(mins) / 60 if mins is not None else 0.0)
             + (float(secs) / 3600 if secs is not None else 0.0))
    if letter in ('S', 'W') or m.group('sign') == '-':
        value = -value
    return value, letter


def _split_dms_halves(text: str, raw: str) -> tuple[str, str] | str:
    """Split a degrees-minutes-seconds pair into its two halves: at the one
    comma or semicolon, else after the first direction letter that is
    followed by more text (or before the second letter of `N39.5 W95.1`)."""
    for sep in (',', ';'):
        if text.count(sep) == 1:
            a, b = text.split(sep)
            return a, b
    if text[:1] in ('N', 'S', 'E', 'W'):
        m = re.match(r'^(?P<a>[NSEW][^NSEW]*?)\s+(?P<b>[NSEW].*)$', text)
    else:
        m = re.match(r'^(?P<a>.*?[NSEW])\s+(?P<b>[\d+\-NSEW].*)$', text)
    if m:
        return m.group('a'), m.group('b')
    return (f'could not tell where latitude ends and longitude begins in {raw!r}. '
            + _COORD_COMMA_HINT)


def _check_coord_range(lat: float, lon: float) -> str | None:
    if not (-90.0 <= lat <= 90.0):
        return (f'latitude {lat} is out of range (-90 to 90). Latitude comes '
                'first - the pair may be swapped.')
    if not (-180.0 <= lon <= 180.0):
        return f'longitude {lon} is out of range (-180 to 180).'
    return None


def _parse_coords_detail(raw: str) -> tuple[float, float, str | None, bool] | str:
    """Parse a human-typed coordinate pair; return (lat, lon, note, dms) or a
    plain error. `dms` is True for degrees-minutes-seconds or direction-letter
    input (stored rounded to 6 places); `note` says so when a longitude-first
    pair was swapped.

    Decimal input ("39.8, -95.6") keeps the original forgiving shape, byte for
    byte. Anything with a degree, minute or second mark or an N/S/E/W letter
    is read the way a gravestone or survey gives it."""
    text = _normalise_coord_text(raw)
    if not re.search(r'[°\'"NSEW]', text):
        cleaned = str(raw).strip().strip('[]()')
        parts = [p for p in re.split(r'[,\s]+', cleaned) if p]
        if len(parts) != 2:
            return ('coordinates need two numbers - latitude, longitude - like '
                    '"39.8000, -95.6000".')
        try:
            lat, lon = float(parts[0]), float(parts[1])
        except ValueError:
            return (f'could not read {raw!r} as numbers. Coordinates look like '
                    '"39.8000, -95.6000" (latitude first).')
        err = _check_coord_range(lat, lon)
        return err if err else (lat, lon, None, False)

    halves = _split_dms_halves(text, str(raw).strip())
    if isinstance(halves, str):
        return halves
    first = _parse_coord_half(halves[0], 'first')
    if isinstance(first, str):
        return first
    second = _parse_coord_half(halves[1], 'second')
    if isinstance(second, str):
        return second
    axes = {'N': 'lat', 'S': 'lat', 'E': 'lon', 'W': 'lon'}
    ax1 = axes.get(first[1] or '')
    ax2 = axes.get(second[1] or '')
    if ax1 and ax1 == ax2:
        which = 'north or south' if ax1 == 'lat' else 'east or west'
        return (f'both parts say {which} in {str(raw).strip()!r}; one should be '
                'latitude (N or S) and the other longitude (E or W).')
    swap = ax1 == 'lon' or ax2 == 'lat'
    lat, lon = (second[0], first[0]) if swap else (first[0], second[0])
    lat, lon = round(lat, 6) + 0.0, round(lon, 6) + 0.0
    err = _check_coord_range(lat, lon)
    if err:
        return err
    note = f'read as latitude {lat}, longitude {lon}' if swap else None
    return lat, lon, note, True


def _parse_coords_text(raw: str) -> tuple[float, float] | str:
    """Parse a human-typed coordinate pair; return (lat, lon) or a plain error.

    Decimal degrees in any forgiving shape, or degrees, minutes and seconds
    as a gravestone gives them (`_parse_coords_detail` has the grammar);
    strict on meaning: latitude within +-90, longitude within +-180."""
    parsed = _parse_coords_detail(raw)
    if isinstance(parsed, str):
        return parsed
    return parsed[0], parsed[1]


def _history_period(text: str) -> str | None:
    """A period in the form the registry stores, or None when it cannot be
    read: a claim date, or a span open at one end ("1861/..", "../1858"), which
    is how a name still in use, or one used from the start, is written. Dots
    with no slash ("..1858") are refused: `normalize_date` reads past them,
    and "until 1858" would be stored as that one year."""
    if re.search(r'(^|/)\s*\.\.\s*[^\s/]', text.strip()):
        return None
    if m := re.fullmatch(r'(?:(\.\.)\s*/)?([^/\[\]]+?)(?:/\s*(\.\.))?', text.strip()):
        since, date, until = m.groups()
        if bool(since) != bool(until):
            known = normalize_date(date.strip())
            if known is None or '/' in known or '[' in known:
                return None
            return f'../{known}' if since else f'{known}/..'
    return normalize_date(text)


def _parse_history_lines(entries: list[str]) -> list[dict] | str:
    """Parse "PERIOD | HIERARCHY" lines into SPEC §15 history entries, or
    return a plain error string (the `_parse_coords_text` contract).

    The workbench textarea and the repeatable --history flag both speak this
    one plain shape: an EDTF period, a pipe, the hierarchy of that era. A
    line with no pipe is taken as a hierarchy with no period (legal - the
    period is optional in the spec's `{period, hierarchy}` mapping).

    The period is validated BEFORE it is written: loose forms are read the
    same way claim dates are (`normalize_date`: "circa 1858" -> "1858~"),
    and a period with no clear reading is a refusal - an unreadable period
    would silently index at the all-time `0001..9999` bounds, scrambling the
    place page's names-over-time order while looking accepted."""
    out: list[dict] = []
    for raw in entries:
        line = str(raw).strip()
        if not line:
            continue
        if '|' in line:
            period, _, hierarchy = line.partition('|')
            entry = {'period': period.strip(), 'hierarchy': hierarchy.strip()}
            # A period with no name is refused, not silently dropped: the
            # workbench prefills an (illegal but hand-authorable) empty
            # hierarchy as exactly 'PERIOD | ', and a silent drop here would
            # delete that entry from the registry on the human's next
            # unrelated history edit.
            if not entry['hierarchy']:
                return (f'history entry "{line}" names a period but no place '
                        'name - write it as "PERIOD | Name, Parent, ..." (the '
                        'name the place bore then), or delete the line to '
                        'drop the entry.')
            if not entry['period']:
                entry.pop('period')
            else:
                normalized = _history_period(entry['period'])
                if normalized is None:
                    return (format_edtf_error(entry['period'], field='history period')
                            + ' Periods may also be a range like "1858/1861", or '
                            'open at one end like "1861/.." or "../1858".')
                entry['period'] = normalized
        else:
            entry = {'hierarchy': line}
        if entry.get('hierarchy'):
            out.append(entry)
    return out


def _place_write_result(archive_root: Path, place_id: str) -> tuple[Result, str | None, str | None]:
    """The shared head of run_place_set/run_place_note: validate the L-id,
    read places/places.yaml, and confirm the block exists.

    Returns (result, text, error): on any failure `result` already carries
    the refusal and `(text, error)` explain nothing further needs doing
    (`error` non-None); on success `text` is the registry's current content."""
    result = Result(data={'status': None, 'place_id': None, 'path': None})
    if not (is_valid_id(place_id) and id_type_of(place_id) == 'L'):
        result_fail(result, 'refused',
                    f'{place_id!r} is not a valid place ID. l-ids look like '
                    'l-7c1a9f4e22: an l, a dash and 10 characters '
                    'from the archive alphabet.')
        return result, None, 'refused'
    pid = normalize_id(place_id)
    result.data['place_id'] = fmt_id_display(pid)
    path = archive_root / 'places' / 'places.yaml'
    result.data['path'] = str(path)
    if not path.is_file():
        result_fail(result, 'not-found',
                    f'there is no place registry at {path} yet - nothing to edit.',
                    exit_code=EXIT_WARNINGS, level='warning',
                    next_step='fha confirm place')
        return result, None, 'not-found'
    try:
        text = read_text_exact(path)
    except OSError as e:
        result_fail(result, 'refused', f'cannot read {path}: {e}')
        return result, None, 'refused'
    if _locate_place_block(text.splitlines(), pid) is None:
        result_fail(result, 'not-found',
                    f'no place {fmt_id_display(pid)} in the registry - check the '
                    f'id with `fha find {fmt_id_display(pid)}`.',
                    exit_code=EXIT_WARNINGS, level='warning',
                    next_step=f'fha find {fmt_id_display(pid)}')
        return result, None, 'not-found'
    return result, text, None


def _note_text_problem(notes: str) -> str | None:
    """Why `notes:` cannot hold this text, or None. A pasted note may carry a
    character the file reads as a line break or cannot hold at all, and a first
    line that starts with spaces sets the indent of the whole block."""
    if odd := re.search(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u2028\u2029]|\r(?!\n)', notes):
        near = ' '.join(notes[max(0, odd.start() - 20):odd.start()].split())
        return ("the note's text holds a hidden character (U+%04X%s) that places.yaml cannot "
                'keep. Nothing was written. Type that spot again as an ordinary space or a new '
                'line.' % (ord(odd.group()[0]), f', after "{near}"' if near else ''))
    if notes[:1].isspace():
        return ("the note's text starts with spaces. Nothing was written. Take the spaces at "
                'its start away, then run this again.')
    return None


def _same_note(wanted: str):
    """A test for `notes:`: the wanted text, line ends aside (a block scalar
    is written without trailing spaces and reads back with a last newline)."""
    def plain(value) -> str:
        return '\n'.join(ln.rstrip() for ln in str(value or '').split('\n')).strip()
    return lambda now: plain(now) == plain(wanted)


def _finish_place_write(result: Result, path: Path, old_text: str, new_text: str,
                        summary: str, dry_run: bool, changes: dict) -> Result:
    """The shared tail of run_place_set/run_place_note: diff preview or write.
    Neither happens unless the new text changes `changes` ({field: wanted}) on
    this place and nothing else (`_lib.places_registry_edit_problem`)."""
    problem = places_registry_edit_problem(old_text, new_text,
                                           {result.data['place_id']: changes})
    if problem:
        return result_fail(result, 'refused', problem)
    if dry_run:
        result.data['status'] = 'dry-run'
        result.add('info', f'[dry-run] {summary}')
        for dline in difflib.unified_diff(
            old_text.splitlines(), new_text.splitlines(),
            fromfile='places/places.yaml (before)',
            tofile='places/places.yaml (after)', lineterm='',
        ):
            result.add('info', dline)
        result.add('info', '[dry-run] No file written. Re-run without --dry-run to apply.')
        return result
    try:
        # Atomic, not the plain writer: this one file is the registry for EVERY
        # place in the archive, so a write that dies partway (disk full, the
        # process killed) would truncate every other place's block along with
        # the one being edited - and the refusal below would tell the human
        # nothing had changed. `write_text_exact_atomic` writes a sibling temp
        # and renames it over the target, so the registry holds either the old
        # text or the new one and the message stays true.
        write_text_exact_atomic(path, reapply_newline(new_text, old_text))
    except OSError as e:
        return result_fail(result, 'refused',
                           f'cannot write {path}: {e}. Check the file is not open '
                           'elsewhere and the folder is writable, then retry.')
    result.data['status'] = 'ok'
    result.note_changed(path)
    result.add('info', summary, path=path)
    result.add('info',
               'Next: run `fha index` when convenient so pages and search see the change.',
               next_step='fha index')
    return result


def _entry_field(text: str, place_id: str, field: str):
    """One field of a place as YAML reads it, or None (an unreadable registry
    is refused by `_finish_place_write`)."""
    try:
        entries = safe_load_yaml(text)
    except yaml.YAMLError:
        return None
    pid = normalize_id(place_id)
    return next((e.get(field) for e in (entries if isinstance(entries, list) else [])
                 if isinstance(e, dict) and normalize_id(str(e.get('id') or '')) == pid), None)


def _names_of_other_places(text: str, place_id: str, names: list[str]) -> list[str]:
    """A line for each of `names` this place does not have yet and another
    registered place answers to: an alternate name joins the two on every page."""
    try:
        entries = [e for e in safe_load_yaml(text) or [] if isinstance(e, dict)]
    except (yaml.YAMLError, TypeError):
        return []
    pid = normalize_id(place_id)
    mine: set[str] = set()
    theirs: dict[str, dict] = {}
    for e in entries:
        alts = e.get('alt_names')
        for name in [e.get('name'), *(alts if isinstance(alts, list) else [])]:
            key = normalize_place_text(str(name or ''))
            if key and normalize_id(str(e.get('id') or '')) == pid:
                mine.add(key)
            elif key:
                theirs.setdefault(key, e)
    out = []
    for name in names:
        key = normalize_place_text(name)
        if key not in mine and key in theirs:
            other = theirs[key]
            where = other.get('hierarchy') or other.get('name')
            out.append(f'WARNING: "{name}" is already a name of {where} '
                       f'[{fmt_id_display(str(other.get("id")))}]. With it here too, a record '
                       'that says only that name fits both places.')
    return out


def run_place_set(
    archive_root: Path, place_id: str, *,
    coords: str | None = None, aka: list[str] | None = None,
    history: list[str] | None = None, kind: str | None = None,
    dry_run: bool = False,
) -> Result:
    """Set a registry place's coords / alt_names / history / kind; return a Result.

    `kind` is one word from SPEC §15's list or the owner's own `place_kinds:`
    in fha.yaml (the same list lint W202 reads); any other word is refused
    with that list. It is written lowercase on the line after `name:`, and a
    lone `-` takes the line off. The old kind is printed with the command
    that puts it back.

    Each given field is a FULL replacement of that key (the workbench form
    shows the current value and the human rewrites it); an omitted field is
    untouched. A list entry given again keeps its own lines (`_list_lines`). `coords` is the human's "lat, lon" text, `aka` the complete
    alt-names list, `history` "PERIOD | HIERARCHY" lines. The write is the
    same one-block text surgery geocode does; see the section comment above
    for why no [y/N] gate applies to these human-supplied values."""
    result, text, err = _place_write_result(archive_root, place_id)
    if err is not None:
        return result
    if coords is None and aka is None and history is None and kind is None:
        return result_fail(result, 'refused',
                           'nothing to change - give --coords, --aka, --history and/or --kind.')

    kind_value: str | None = None      # the word to write; '' takes the line off
    if kind is not None:
        typed = str(kind).strip()
        if typed == '-':
            kind_value = ''
        else:
            key = place_kind_key(typed)
            if key is None or ' ' in key:
                return result_fail(result, 'refused',
                                   f'{typed!r} is not a kind: a kind is one word, such as '
                                   'cemetery, church or farm. Nothing was changed.')
            try:
                config = load_fha_yaml(archive_root, strict=True)
            except FhaConfigError as exc:
                return result_fail(result, 'refused', f'{exc} Nothing was changed.')
            words, _warning = place_kind_words(config)
            if key not in words:
                return result_fail(
                    result, 'refused',
                    f'"{typed}" is not on the list of place kinds. The words are: '
                    + ', '.join(words) + '. To add a word of your own, put it in fha.yaml '
                    f'as a line like `place_kinds: [{key}]` (it adds to this list, never '
                    'replaces it), then run this again. Nothing was changed.')
            kind_value = key

    latlon: tuple[float, float] | None = None
    coords_from = ''
    if coords is not None:
        parsed = _parse_coords_detail(coords)
        if isinstance(parsed, str):
            return result_fail(result, 'refused', parsed)
        latlon = (parsed[0], parsed[1])
        if parsed[3]:
            coords_from = f'from {str(coords).strip()}'
            if parsed[2]:
                coords_from += f'; {parsed[2]}'
    history_entries: list[dict] | None = None
    if history is not None:
        parsed_history = _parse_history_lines(history)
        if isinstance(parsed_history, str):
            return result_fail(result, 'refused', parsed_history)
        history_entries = parsed_history
        if history_entries == [] and any(str(h).strip() for h in history):
            return result_fail(result, 'refused',
                               'no usable history entries - write one per line as '
                               '"1858/1861 | Fairview, Breton Co., Kansas Territory, USA".')

    lines = text.splitlines()
    start, end = _locate_place_block(lines, place_id)
    indent = _block_indent(lines, start, end)
    block = lines[start:end]

    changed_fields: list[str] = []
    changes: dict[str, object] = {}   # what the finished text must hold (checked below)
    shared: list[str] = []
    in_brackets: dict[str, tuple[list, str, bool]] = {}
    for field, given in (('alt_names', aka), ('history', history)):
        span = _key_span(block, field, indent) if given is not None else None
        held = _bracket_list(block[span[0]:span[1]]) if span is not None else None
        if held is None:
            continue
        if held[2] and any(str(v).strip() for v in given):
            return result_fail(
                result, 'refused',
                f'the `{field}:` list of {result.data["place_id"]} has a comment inside its '
                'brackets that this command would lose. Nothing was written. Put each item on '
                f'a line of its own under `{field}:` in places/places.yaml, starting with a '
                'dash and with its comment after it, then run this again.')
        in_brackets[field] = held
    if latlon is not None:
        changes['coords'] = [latlon[0], latlon[1]]
        _set_block_key(block, 'coords', indent,
                       [f'{indent}coords: [{latlon[0]}, {latlon[1]}]'])
        changed_fields.append(f'coordinates -> [{latlon[0]}, {latlon[1]}]'
                              + (f' ({coords_from})' if coords_from else ''))
    if aka is not None:
        cleaned = [a.strip() for a in aka if str(a).strip()]
        # An empty replacement of a key that was never there is already
        # clear: writing 'alt_names: []' onto such a place would mutate the
        # registry on a no-op apply (the workbench modal posts an empty
        # field even untouched, by design - data-wb-allowempty).
        if cleaned or any(re.match(rf'^{re.escape(indent)}alt_names:', ln)
                          for ln in block):
            shared = _names_of_other_places(text, place_id, cleaned)
            # Compared as trimmed text: a hand-written `- 1905` reads as a number.
            changes['alt_names'] = lambda now: (
                isinstance(now, list) and [str(n).strip() for n in now] == cleaned)
            span = _key_span(block, 'alt_names', indent)
            if cleaned and span is not None and span[1] - span[0] > 1 and re.match(
                    r'\s*alt_names:\s*(#.*)?$', block[span[0]]):
                value_lines = _list_lines(block, 'alt_names', indent, cleaned,
                                          lambda item: str(item).strip(), yaml_inline)
            else:
                note = in_brackets['alt_names'][1] if 'alt_names' in in_brackets else ''
                value_lines = [f'{indent}alt_names: {yaml_inline(cleaned)}'
                               + (f'  {note}' if note else '')]
            _set_block_key(block, 'alt_names', indent, value_lines)
            changed_fields.append('also-known-as -> ' + (', '.join(cleaned) or '(none)'))
    if history_entries is not None:
        # Each entry is dumped as ONE flow mapping by yaml itself (not
        # hand-spliced from yaml_inline'd scalars: a hierarchy's own commas
        # would break a hand-built `{...}`). sort_keys=False keeps the
        # spec's period-first shape.
        # An entry given again keeps all it holds, a `source:` or `note:` beside
        # the two fields the command line can say included.
        held = _entry_field(text, place_id, 'history')
        held = [(_history_value(h), h) for h in held] if isinstance(held, list) else []
        wanted_history = []
        for entry in history_entries:
            at = next((i for i, (was, _) in enumerate(held) if was == entry), None)
            wanted_history.append(held.pop(at)[1] if at is not None else entry)

        def dumped(entry: dict) -> str:
            return yaml.safe_dump(entry, default_flow_style=True, allow_unicode=True,
                                  width=10 ** 9, sort_keys=False).strip()
        if 'history' in in_brackets:
            note = in_brackets['history'][1]
            value_lines = [f'{indent}history:' + (f'  {note}' if note else ''),
                           *(f'{indent}  - {dumped(entry)}' for entry in wanted_history)]
        else:
            value_lines = _list_lines(block, 'history', indent, history_entries,
                                      _history_value, dumped)
        if not history_entries:
            note = in_brackets['history'][1] if 'history' in in_brackets else ''
            value_lines = [f'{indent}history: []' + (f'  {note}' if note else '')]
        # Same no-op guard as alt_names above: clearing a history that was
        # never recorded writes nothing.
        if history_entries or any(re.match(rf'^{re.escape(indent)}history:', ln)
                                  for ln in block):
            _set_block_key(block, 'history', indent, value_lines)
            changes['history'] = wanted_history
            changed_fields.append(f'names-over-time -> {len(history_entries)} entr'
                                  + ('y' if len(history_entries) == 1 else 'ies'))

    old_kind: str | None = None
    if kind_value is not None:
        try:
            entry = safe_load_yaml('\n'.join(block))
            entry = entry[0] if isinstance(entry, list) and entry else {}
            old_kind = place_kind_text(entry.get('kind')) if isinstance(entry, dict) else None
        except yaml.YAMLError:
            old_kind = None
        if kind_value == '':
            span = _key_span(block, 'kind', indent)
            if span is not None:
                block[span[0]:span[1]] = []
                changes['kind'] = None
                changed_fields.append('kind -> (none)')
        elif place_kind_key(old_kind) != kind_value or _key_span(block, 'kind', indent) is None:
            value_lines = [f'{indent}kind: {kind_value}']
            span = _key_span(block, 'kind', indent)
            name_span = _key_span(block, 'name', indent)
            if span is None and name_span is not None:
                block[name_span[1]:name_span[1]] = value_lines   # SPEC §15: right after name:
            else:
                _set_block_key(block, 'kind', indent, value_lines)
            changed_fields.append(f'kind -> {kind_value}')
            changes['kind'] = kind_value

    new_text = '\n'.join(lines[:start] + block + lines[end:])
    if text.endswith('\n'):
        new_text += '\n'
    if new_text == text:
        result.data['status'] = 'ok'
        result.add('info', 'no change - the registry already matches.')
        return result
    summary = (f'Update {result.data["place_id"]} in places/places.yaml: '
               + '; '.join(changed_fields) + '.')
    for line in shared:
        result.add('warning', line)
    result = _finish_place_write(result, Path(result.data['path']), text, new_text,
                                 summary, dry_run, changes)
    if kind_value is not None and result.data.get('status') == 'ok':
        result.data['old_kind'] = old_kind
        if list(changes) == ['kind']:
            result.add('info', to_undo(f'{fha_launcher()} places set {result.data["place_id"]} --kind '
                                       + (shell_quote(old_kind) if old_kind else '-'), 'To undo the kind'))
    return result


def run_place_edit_note(
    archive_root: Path, place_id: str, old_text: str, text: str,
    dry_run: bool = False,
) -> Result:
    """Rewrite ONE entry of a place's `notes:` append-log; return a Result.

    The `fha person edit-note` twin for the registry: `notes:` holds dated,
    blank-line-separated paragraphs (what `run_place_note` appends), and this
    swaps exactly one of them - named by its exact current text, the same
    position-free match every per-entry editor uses (`_lib`'s
    `split_log_entries` defines the entry grammar). No match, an ambiguous
    duplicate, or an empty replacement are plain refusals with nothing
    written; removals stay a deliberate hand edit. The whole `notes:` value
    is then re-emitted as a `notes: |` block scalar, same as the appender."""
    result, registry_text, err = _place_write_result(archive_root, place_id)
    if err is not None:
        return result
    if not (old_text or '').strip():
        return result_fail(result, 'refused',
                           'no entry was named - --old-text (the entry\'s current '
                           'text) was empty.')
    if not (text or '').strip():
        return result_fail(result, 'refused',
                           'the replacement text was empty. To remove a note '
                           'entirely, edit places/places.yaml itself - this tool '
                           'only rewrites notes, never deletes them.')

    pid = normalize_id(place_id)
    try:
        entries = safe_load_yaml(registry_text) or []
    except yaml.YAMLError as e:
        return result_fail(result, 'refused',
                           f'places/places.yaml could not be parsed ({e}) - fix the '
                           'registry first (`fha places lint` points at problems).',
                           next_step='fha places lint')
    old_notes = ''
    for entry in entries if isinstance(entries, list) else []:
        if isinstance(entry, dict) and normalize_id(str(entry.get('id') or '')) == pid:
            old_notes = str(entry.get('notes') or '').strip()
            break

    notes_entries = split_log_entries(old_notes)
    found, reason, message = match_log_entry(
        notes_entries, old_text, noun='note',
        where=f'the notes on {result.data["place_id"]}',
        file_hint='places/places.yaml')
    if found is None:
        result.data['reason'] = reason
        return result_fail(result, 'refused', message)
    notes_entries[found] = '\n'.join(
        ln.rstrip('\r') for ln in text.strip('\n').split('\n'))
    new_value = '\n\n'.join(notes_entries)
    if problem := _note_text_problem(new_value):
        return result_fail(result, 'refused', problem)

    lines = registry_text.splitlines()
    start, end = _locate_place_block(lines, pid)
    indent = _block_indent(lines, start, end)
    block = lines[start:end]
    value_lines = [f'{indent}notes: |']
    for ln in new_value.split('\n'):
        value_lines.append(f'{indent}  {ln}'.rstrip())
    _set_block_key(block, 'notes', indent, value_lines)

    new_text = '\n'.join(lines[:start] + block + lines[end:])
    if registry_text.endswith('\n'):
        new_text += '\n'
    summary = f'Rewrite one research note on {result.data["place_id"]} in places/places.yaml.'
    return _finish_place_write(result, Path(result.data['path']), registry_text,
                               new_text, summary, dry_run, {'notes': _same_note(new_value)})


def run_place_note(
    archive_root: Path, place_id: str, text: str, dry_run: bool = False,
) -> Result:
    """Append a dated research note to a registry place's `notes:`; return a
    Result.

    Place notes are reference prose (SPEC §15 - loose citations welcome, a
    place is not a genealogical conclusion), and this keeps them an append
    log like a person's Research Notes: the existing value is preserved and
    the new note lands after it as its own dated paragraph, so the key is
    rewritten as a `notes: |` block scalar (the one YAML shape that holds
    paragraphs legibly). Whatever scalar style the value had before is
    parsed with plain yaml.safe_load, never guessed from the text."""
    result, registry_text, err = _place_write_result(archive_root, place_id)
    if err is not None:
        return result
    note_body = (text or '').strip()
    if not note_body:
        return result_fail(result, 'refused',
                           'there is no note text to add - --text was empty.')

    pid = normalize_id(place_id)
    try:
        entries = safe_load_yaml(registry_text) or []
    except yaml.YAMLError as e:
        return result_fail(result, 'refused',
                           f'places/places.yaml could not be parsed ({e}) - fix the '
                           'registry first (`fha places lint` points at problems).',
                           next_step='fha places lint')
    old_notes = ''
    for entry in entries if isinstance(entries, list) else []:
        if isinstance(entry, dict) and normalize_id(str(entry.get('id') or '')) == pid:
            old_notes = str(entry.get('notes') or '').strip()
            break

    stamp = datetime.date.today().isoformat()
    new_value = (old_notes + '\n\n' if old_notes else '') + f'{stamp}: {note_body}'
    if problem := _note_text_problem(new_value):
        return result_fail(result, 'refused', problem)

    lines = registry_text.splitlines()
    start, end = _locate_place_block(lines, pid)
    indent = _block_indent(lines, start, end)
    block = lines[start:end]
    value_lines = [f'{indent}notes: |']
    for ln in new_value.split('\n'):
        value_lines.append(f'{indent}  {ln}'.rstrip())
    _set_block_key(block, 'notes', indent, value_lines)

    new_text = '\n'.join(lines[:start] + block + lines[end:])
    if registry_text.endswith('\n'):
        new_text += '\n'
    summary = f'Add a research note to {result.data["place_id"]} in places/places.yaml.'
    return _finish_place_write(result, Path(result.data['path']), registry_text,
                               new_text, summary, dry_run, {'notes': _same_note(new_value)})


# ── Place page (SPEC §15) ─────────────────────────────────────────────────────
# The owner who wants to write up the family home asks for its page once; the
# page is his from then on, and `fha views places` keeps its facts and lists
# current. Nothing else ever creates one.

def run_place_page(archive_root: Path, place_id: str, dry_run: bool = False) -> Result:
    """`fha places page <l-id>`: give a place its page; return a Result.

    Writes `places/{slug}_{l-id}.md` in either link mode: the place's
    `aliases:` and `location:`, its name as the title, the purpose block,
    the facts region, empty `## Description`, `## Stories` and `## Research
    Notes` sections, and the `## Who was here`, `## Through the years` and
    `## Sources` lists filled from the index (`_lib.render_place_page`). In
    Obsidian link mode the place's generated note is turned into the page,
    under the same name, so every link to it still lands. A page already
    there is never overwritten, and neither is any other file of the
    owner's at that name."""
    result = Result(data={'status': None, 'place_id': None, 'path': None})
    if not (is_valid_id(place_id) and id_type_of(place_id) == 'L'):
        return result_fail(result, 'refused',
                           f'{place_id!r} is not a place ID. Place IDs look like '
                           'l-7c1a9f4e22: an l, a dash and 10 characters. '
                           '`fha find` with the place\'s name shows its ID.')
    pid = normalize_id(place_id)
    shown = fmt_id_display(pid)
    result.data['place_id'] = shown
    # A page he deleted or renamed by hand is no reason to send him to `fha
    # index` first: the index catches up on the pages alone.
    # A dry run writes nothing, so it reads the index as it is then.
    pages_only = False
    if dry_run:
        diff = place_page_only_changes(archive_root)
        pages_only = diff is not None and any(diff.values())
    else:
        catch_up_place_pages(archive_root)
    conn = open_index_db(archive_root, _PAGE_REQUIRED_TABLES, strict=not pages_only)
    if conn is None:
        # open_index_db has already said why and what to run.
        result.ok = False
        result.exit_code = EXIT_FAILURE
        result.data['status'] = 'no-index'
        return result
    try:
        places = indexed_places(conn) or []
        place = next((p for p in places if p['id'] == pid), None)
        if place is None:
            return result_fail(
                result, 'not-found',
                f'{shown} is not a registered place, so it cannot have a page. Check the '
                f'ID with `fha find {shown}`. If you have just added it to '
                'places/places.yaml, run `fha index` first.',
                exit_code=EXIT_WARNINGS, level='warning', next_step=f'fha find {shown}')
        path = archive_root / 'places' / f'{place_note_stem(pid, place["name"])}.md'
        rel = path.relative_to(archive_root).as_posix()
        result.data['path'] = str(path)
        title = place['name'] or shown
        converting = False
        # His page left under the place's old name (renamed in places.yaml)
        # is still its page: a second, empty one beside it would split his
        # writing in two. `fha views places` moves it to the new name.
        for other in sorted((archive_root / 'places').glob(f'*_{shown}.md')):
            if other != path and is_place_page_file(other):
                old = other.relative_to(archive_root).as_posix()
                return result_fail(
                    result, 'exists',
                    f'{title} already has a page under its old name: {old}. Run '
                    f'`fha views places`, which moves it to {path.name} with everything '
                    'you wrote in it, rather than making a second page.',
                    exit_code=EXIT_WARNINGS, level='warning', next_step='fha views places')
        if path.exists():
            try:
                existing = read_text_exact(path)
            except (OSError, UnicodeDecodeError) as e:
                return result_fail(result, 'refused',
                                   f'cannot read {rel} ({getattr(e, "strerror", None) or e}); '
                                   'it was left as it is.')
            if is_place_page(path, existing, place['name']):
                return result_fail(
                    result, 'exists',
                    f'{title} already has a page: {rel}. It is yours to write in; '
                    '`fha views places` keeps its lists up to date.',
                    exit_code=EXIT_WARNINGS, level='warning')
            if not is_owned_place_note(path):
                return result_fail(
                    result, 'refused',
                    f'{rel} is already there and it is not the generated note for '
                    f'{title}, so it was left as it is. Move or rename it, then run '
                    f'`fha places page {shown}` again.')
            converting = True
        links = link_writer(archive_root)
        names = {p['id']: p['name'] for p in places if p['name']}
        facts = links.convert(place_facts_region_body(place, names))
        bodies = {k: links.convert(v) for k, v in
                  place_page_list_bodies(conn, pid, places).items()}
    finally:
        conn.close()
    text = render_place_page(place, facts, bodies)
    what = (f'Turn the generated note {rel} into the page for {title}' if converting
            else f'Write the page for {title}: {rel}')
    if dry_run:
        result.data['status'] = 'dry-run'
        result.add('info', f'[dry-run] {what}.')
        result.add('info', '[dry-run] No file written. Run it again without --dry-run '
                           'to make the page.')
        return result
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        write_text_exact_atomic(path, text)
    except OSError as e:
        return result_fail(result, 'refused',
                           f'cannot write {rel} ({e.strerror or e}). Check the file is not '
                           'open in another program, then run this again.')
    result.data['status'] = 'ok'
    result.note_changed(path)
    result.add('info', f'{what}.', path=path)
    # Remember the lists as the tools wrote them, so an edit typed into one
    # before the first refresh is still named, not lost in silence (#623).
    stamps = GeneratedRegionStamps(archive_root)
    stamps.stamp(path, text, (PLACE_FACTS_REGION,
                              *(n for n, _h in PLACE_PAGE_LIST_REGIONS)))
    stamps.save()
    # The new page counts toward the index's freshness; reading it in now
    # keeps the very next `fha views` or `fha find` from calling it stale.
    if resync_place_page_rows(archive_root, [path]) != 'indexed':
        result.add('warning', 'The index could not take in the new page. Run `fha index` '
                              'before the next `fha views` or `fha find`.',
                   next_step='fha index')
    result.add('info',
               'Write what the place is under `## Description` and its stories under '
               '`## Stories`. The facts at the top and the lists of people, dates and '
               'sources are kept up to date by `fha views places` (and `fha views '
               'refresh`).', next_step='fha views places')
    return result


# ── CLI ───────────────────────────────────────────────────────────────────────

@heavy_command('fha places lint')
def _cmd_places_lint(args: argparse.Namespace) -> int:
    archive_root = resolve_root_arg(args)
    if archive_root is None:
        return EXIT_FAILURE

    result = run_lint(archive_root, show_all=bool(getattr(args, 'show_all', False)))
    if result['status'] == 'failed':
        # The engine already printed the cause; its exit_code is EXIT_FAILURE.
        return result.exit_code

    findings = result['findings']
    for f in findings:
        print(str(f))
    if not findings:
        print('No place lint findings.')

    # The severity -> exit-code mapping lives in run_lint (one source of truth),
    # so a headless caller and this CLI can never disagree about the verdict.
    return result.exit_code


def _cmd_places_candidates(args: argparse.Namespace) -> int:
    archive_root = resolve_root_arg(args)
    if archive_root is None:
        return EXIT_FAILURE
    try:
        fha_config = load_fha_yaml(archive_root, strict=True)
    except FhaConfigError as exc:
        print(f'ERROR: {exc}', file=sys.stderr)
        return EXIT_FAILURE

    unsettled = bool(getattr(args, 'unsettled', False))
    threshold = getattr(args, 'threshold', None)
    person = getattr(args, 'person', None)
    if person:
        if (unsettled or threshold is not None
                or any(getattr(args, flag, False) for flag in ('register', 'dry_run', 'show_all'))):
            print("ERROR: --person lists one person's places and goes only with "
                  f'--include-suggested. Run `{fha_launcher()} places candidates --person '
                  f'{shell_quote(person)}` on its own.', file=sys.stderr)
            return EXIT_FAILURE
        result = run_person_places(archive_root, person,
                                   include_suggested=bool(getattr(args, 'include_suggested', False)))
        if result['status'] == 'ok':
            _print_person_places(result.data)
        return result.exit_code
    if threshold is None:
        threshold = 1 if unsettled else 3
    if threshold < 1:
        print('ERROR: --threshold must be a positive integer.', file=sys.stderr)
        return EXIT_FAILURE

    include_suggested = bool(getattr(args, 'include_suggested', False))
    if unsettled:
        if getattr(args, 'register', False) or getattr(args, 'dry_run', False):
            print('ERROR: --unsettled only lists names, so it does not go with --register or '
                  '--dry-run. Run `fha places candidates --unsettled` on its own.',
                  file=sys.stderr)
            return EXIT_FAILURE
        result = run_unsettled(archive_root, threshold, include_suggested=include_suggested)
        if result['status'] == 'ok':
            _print_unsettled(result['groups'], bool(getattr(args, 'show_all', False)))
        return result.exit_code
    if getattr(args, 'show_all', False):
        print('ERROR: --all goes with --unsettled. Run `fha places candidates --unsettled --all`.',
              file=sys.stderr)
        return EXIT_FAILURE
    if getattr(args, 'register', False):
        result = run_register_candidates(
            archive_root, fha_config, threshold=threshold, include_suggested=include_suggested,
            dry_run=bool(getattr(args, 'dry_run', False)))
        for m in result['messages']:
            print(m, file=sys.stderr if m.startswith('ERROR: ') else sys.stdout)
        return result.exit_code
    if getattr(args, 'dry_run', False):
        print('ERROR: --dry-run goes with --register (a plain `fha places candidates` only '
              'lists, it never writes). Run `fha places candidates --register --dry-run`.',
              file=sys.stderr)
        return EXIT_FAILURE
    result = run_candidates(archive_root, fha_config, threshold=threshold,
                             include_suggested=include_suggested)
    if result['status'] == 'failed':
        return EXIT_FAILURE

    place_text_groups = result['place_text_groups']
    if place_text_groups:
        print(f'Found {len(place_text_groups)} candidate place-text cluster(s):')
        for g in place_text_groups:
            spread = format_date_spread(g['date_min'], g['date_max'])
            print(f"  {g['label']} - {g['claim_count']} claim(s), {spread}")
            for cid in g['claim_ids']:
                print(f"    {fmt_id_display(cid)}")
    else:
        print('No candidate place-text clusters found.')

    gps_clusters = result['gps_clusters']
    if gps_clusters:
        print(f'\nFound {len(gps_clusters)} candidate GPS cluster(s):')
        for c in gps_clusters:
            print(f"  {c['lat']:.4f},{c['lon']:.4f} - {c['photo_count']} photo(s)")
            for p in c['paths']:
                print(f"    {p}")
    else:
        print('\nNo candidate GPS clusters found.')

    return EXIT_CLEAN


def _cmd_places_link(args: argparse.Namespace) -> int:
    archive_root = resolve_root_arg(args)
    if archive_root is None:
        return EXIT_FAILURE
    result = run_link(archive_root, apply=bool(getattr(args, 'apply', False)))
    if result.changed:
        # The links are written into source records, which the index can
        # re-read on its own; places.yaml itself is untouched.
        status, line, _warnings = write_through_index(
            archive_root, 'fha places link', result.changed)
        if line:
            result['messages'][:] = [m for m in result['messages']
                                     if m != _LINK_INDEX_REMINDER] + [line]
    for m in result['messages']:
        print(m, file=sys.stderr if m.startswith('ERROR: ') else sys.stdout)
    return result.exit_code


def _cmd_places_geocode(args: argparse.Namespace) -> int:
    archive_root = resolve_root_arg(args)
    if archive_root is None:
        return EXIT_FAILURE
    try:
        fha_config = load_fha_yaml(archive_root, strict=True)
    except FhaConfigError as exc:
        print(f'ERROR: {exc}', file=sys.stderr)
        return EXIT_FAILURE

    place_id = getattr(args, 'place', None)
    # --all is the explicit opt-in for the bulk mode; the CLI requires a scope so
    # a bare `fha places geocode` can't silently process every place. The engine
    # itself needs no all_places flag - place_id=None IS the all-mode.
    all_places = getattr(args, 'all', False)
    if not place_id and not all_places:
        print('ERROR: pass --place L-id or --all.', file=sys.stderr)
        return EXIT_FAILURE
    if place_id and not (is_valid_id(place_id) and id_type_of(place_id) == 'L'):
        print(f'ERROR: {place_id!r} is not a valid l-id. l-ids look like l-7c1a9f4e22.', file=sys.stderr)
        return EXIT_FAILURE

    result = run_geocode(
        archive_root, fha_config,
        place_id=place_id,
        country=getattr(args, 'country', None),
        offline=getattr(args, 'offline', False),
        dry_run=getattr(args, 'dry_run', False),
        progress=lambda line: print(line, file=sys.stderr, flush=True),
    )
    for m in result['messages']:
        print(m)

    status = result['status']
    if status == 'failed':
        return EXIT_FAILURE
    if status in ('no-gazetteer', 'not-found'):
        return EXIT_WARNINGS
    return EXIT_CLEAN


def _emit_place_result(result: Result) -> int:
    """Print a set/note Result's messages the standard engine way."""
    for msg in result.messages:
        stream = sys.stderr if msg.level == 'error' else sys.stdout
        prefix = 'ERROR: ' if msg.level == 'error' else ''
        print(f'{prefix}{msg.text}', file=stream)
    return result.exit_code


def _cmd_places_set(args: argparse.Namespace) -> int:
    archive_root = resolve_root_arg(args)
    if archive_root is None:
        return EXIT_FAILURE
    aka = None
    if getattr(args, 'aka', None) is not None:
        # Each --aka value is ONE name, verbatim - "Washington, D.C." keeps
        # its comma (P2 codex finding, round 2, PR #31: the old comma-split
        # made a comma-bearing alias impossible to record or round-trip).
        # A lone `--aka -` clears the list (the `fha person estimate` clear
        # sentinel), so the workbench's emptied-textarea apply has an exact
        # CLI spelling.
        aka = [str(a).strip() for a in args.aka]
        if aka == ['-']:
            aka = []
    history = getattr(args, 'history', None)
    if history is not None and [str(h).strip() for h in history] == ['-']:
        history = []   # lone `--history -` clears the list, same sentinel
    dry_run = bool(getattr(args, 'dry_run', False))
    return _emit_place_result(index_after_write(run_place_set(
        archive_root, args.place_id,
        coords=getattr(args, 'coords', None), aka=aka,
        history=history, kind=getattr(args, 'kind', None),
        dry_run=dry_run), archive_root, command='fha places set', dry_run=dry_run))


def _cmd_places_note(args: argparse.Namespace) -> int:
    archive_root = resolve_root_arg(args)
    if archive_root is None:
        return EXIT_FAILURE
    dry_run = bool(getattr(args, 'dry_run', False))
    return _emit_place_result(index_after_write(run_place_note(
        archive_root, args.place_id, args.text,
        dry_run=dry_run), archive_root, command='fha places note', dry_run=dry_run))


def _cmd_places_page(args: argparse.Namespace) -> int:
    archive_root = resolve_root_arg(args)
    if archive_root is None:
        return EXIT_FAILURE
    return _emit_place_result(run_place_page(
        archive_root, args.place_id, dry_run=bool(getattr(args, 'dry_run', False))))


def _cmd_places_edit_note(args: argparse.Namespace) -> int:
    archive_root = resolve_root_arg(args)
    if archive_root is None:
        return EXIT_FAILURE
    dry_run = bool(getattr(args, 'dry_run', False))
    return _emit_place_result(index_after_write(run_place_edit_note(
        archive_root, args.place_id, args.old_text, args.text,
        dry_run=dry_run), archive_root, command='fha places edit-note', dry_run=dry_run))


# User-facing --help text (the module docstring stays developer-facing).
_CLI_DESCRIPTION = """\
Keep your places tidy, fill in their coordinates, and record what you learn.

  fha places lint                    Check the place registry for problems
  fha places candidates              Place text that recurs often enough for a registry entry
  fha places candidates --register   Register all of them at once (one list, one yes)
  fha places candidates --unsettled  Every unlinked name, the ones records disagree over first
  fha places candidates --person p-id  One person's places, and which may be one place
  fha places link [--apply]          Link claims to the registered places their text names
  fha places geocode (--place l-id | --all)  Fill in coordinates from GeoNames (one table, one yes)
  fha places set l-id [--coords "LAT, LON"] [--kind WORD] [--aka NAME]... [--history "PERIOD | HIERARCHY"]...
  fha places note l-id --text "..."  Append a dated research note to the place
  fha places edit-note l-id --old-text "..." --text "..."  Rewrite one existing note
                                     (--old-text is the note's whole paragraph)
  fha places page l-id [--dry-run]   Give a place a page of its own to write in

"Am I spelling this town three different ways?", "which place should become a
real entry?", "fill in the coordinates for these towns", "move the pin",
"note what I found out about this town", "I want to write up the family home.\""""


def register(subs: argparse._SubParsersAction) -> argparse.ArgumentParser:
    """Register 'places' onto the main fha parser."""
    p = subs.add_parser(
        'places',
        help='Place registry hygiene (lint) and recurrence detection (candidates)',
        description=_CLI_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument('--root', metavar='PATH', help='Archive root (auto-detected if omitted).')
    deferred = p.add_subparsers(dest='places_command', metavar='SUBCOMMAND')

    lint_p = deferred.add_parser('lint', help='Check places/places.yaml + claims.place_id for registry hygiene')
    lint_p.add_argument('--root', metavar='PATH', default=argparse.SUPPRESS, help='Archive root (auto-detected if omitted).')
    lint_p.add_argument('--all', action='store_true', dest='show_all',
                        help='List every place that does not say its country and every name '
                             f'written two ways, not only the first {_LINT_SHOWN} of each.')
    add_no_wait_argument(lint_p)
    lint_p.set_defaults(func=_cmd_places_lint)

    candidates_p = deferred.add_parser('candidates', help='Find the places that claims name often and your list of places does not have yet')
    candidates_p.add_argument('--root', metavar='PATH', default=argparse.SUPPRESS, help='Archive root (auto-detected if omitted).')
    candidates_p.add_argument('--threshold', type=int, default=None, metavar='N',
                               help='Minimum occurrences for a candidate cluster '
                                    '(default: 3, or 1 with --unsettled).')
    candidates_p.add_argument('--unsettled', action='store_true',
                               help='List every unlinked place name, one-offs too: first the names '
                                    'that make two records of one birth, death or marriage '
                                    'disagree, then those that could not be compared, then the '
                                    'rest. Lists only.')
    candidates_p.add_argument('--person', metavar='P-id',
                               help="List the places on one person's facts in date order, the ones "
                                    "that may be one place, and other people's facts with the same "
                                    'words. Lists only.')
    candidates_p.add_argument('--all', action='store_true', dest='show_all',
                               help='With --unsettled: print every name of the last section, '
                                    f'not only the first {_REST_SHOWN}.')
    candidates_p.add_argument('--include-suggested', action='store_true', dest='include_suggested',
                               help='Also cluster place_text on status: suggested claims (normally '
                                    'excluded): a one-time scan of a backlog not yet reviewed, e.g. right after '
                                    'a fresh `fha gedcom import`, not the everyday view.')
    candidates_p.add_argument('--register', action='store_true',
                               help='Register a place for every cluster listed and link its '
                                    'claims: one list, one yes. Coordinates come from GeoNames '
                                    'data already saved; nothing is downloaded.')
    candidates_p.add_argument('--dry-run', action='store_true', dest='dry_run',
                               help='With --register: show the list without asking or writing.')
    candidates_p.set_defaults(func=_cmd_places_candidates)

    link_p = deferred.add_parser(
        'link', help='Link existing claims to the registered places their place text names',
        description=('Link claims written before their place was registered. A claim is '
                     'linked when its place text names exactly one registered place: the '
                     'first part is the name of the place or another name for it, and every other '
                     'part is in its hierarchy ("Chicago, Cook, Illinois" for Chicago, Cook '
                     'County, Illinois, USA). The place text itself is never changed. Shows '
                     'what it would link; --apply writes it.'))
    link_p.add_argument('--root', metavar='PATH', default=argparse.SUPPRESS, help='Archive root (auto-detected if omitted).')
    link_p.add_argument('--apply', action='store_true',
                        help='Write the links (without it, nothing is written).')
    link_p.set_defaults(func=_cmd_places_link)

    geocode_p = deferred.add_parser(
        'geocode', help='Fill in coordinates, missing county/state/country and spellings from GeoNames',
        description=('Match places without coordinates against GeoNames, the free world '
                     'gazetteer: towns, villages, counties, states and countries. The data '
                     'is downloaded once into .cache/geonames/ (only the countries your '
                     'places name). Every match is shown in one table and nothing is '
                     'written until you answer yes. A place that has coordinates and whose '
                     'hierarchy stops before a country keeps them and gets the county, state '
                     'and country of the nearest town. Places that could be more than one '
                     'GeoNames entry are listed with the command that settles each.'))
    geocode_p.add_argument('--root', metavar='PATH', default=argparse.SUPPRESS, help='Archive root (auto-detected if omitted).')
    geocode_p.add_argument('--place', metavar='l-id', help='Geocode only this place.')
    geocode_p.add_argument('--all', action='store_true', help='Every place with no coordinates, or with a hierarchy '
                                'that stops before a country.')
    geocode_p.add_argument('--country', metavar='NAME',
                           help='Fetch this country\'s GeoNames data too, once. Needed for a place '
                                'that has only coordinates when no other place names its country; '
                                'with --place, only that country\'s towns are looked at.')
    geocode_p.add_argument('--offline', action='store_true',
                           help='Never download; match only against GeoNames data already saved.')
    geocode_p.add_argument('--dry-run', action='store_true', dest='dry_run',
                           help='Show the same table without asking or writing.')
    geocode_p.set_defaults(func=_cmd_places_geocode)

    set_p = deferred.add_parser(
        'set', help="Set a place's coordinates, kind, other names or names over time (each replaces what was there)")
    set_p.add_argument('place_id', metavar='l-id', help='The place to update.')
    set_p.add_argument('--coords', metavar='"LAT, LON"',
                       help='New coordinates, latitude first, e.g. "39.8000, -95.6000"; '
                            'degrees, minutes and seconds work too, as a gravestone gives '
                            'them, e.g. "39°33\'47"N, 95°07\'18"W".')
    set_p.add_argument('--aka', metavar='NAME', action='append',
                       help='One also-known-as name, taken verbatim, commas and all '
                            '("Washington, D.C." is one name); repeat the flag for more. '
                            'The given set replaces the old list; a lone `--aka -` '
                            'clears it.')
    set_p.add_argument('--history', metavar='"PERIOD | HIERARCHY"', action='append',
                       help='One names-over-time entry; repeat the flag for more (replaces '
                            'the old list; a lone `--history -` clears it).')
    set_p.add_argument('--kind', metavar='WORD',
                       help='What the place is now: one word such as cemetery, church or farm '
                            '(the words of SPEC §15 plus any `place_kinds:` in fha.yaml); a '
                            'lone `--kind -` takes the kind off.')
    set_p.add_argument('--root', metavar='PATH', default=argparse.SUPPRESS,
                       help='Archive root (auto-detected if omitted).')
    set_p.add_argument('--dry-run', action='store_true', dest='dry_run',
                       help='Preview the change without writing.')
    set_p.set_defaults(func=_cmd_places_set)

    note_p = deferred.add_parser('note', help='Append a dated research note to a place')
    note_p.add_argument('place_id', metavar='l-id', help='The place the note is about.')
    note_p.add_argument('--text', metavar='TEXT', required=True,
                        help='The note, in your own words (loose citations welcome).')
    note_p.add_argument('--root', metavar='PATH', default=argparse.SUPPRESS,
                        help='Archive root (auto-detected if omitted).')
    note_p.add_argument('--dry-run', action='store_true', dest='dry_run',
                        help='Preview the change without writing.')
    note_p.set_defaults(func=_cmd_places_note)

    edit_note_p = deferred.add_parser(
        'edit-note',
        help="Rewrite one existing research note on a place (named by its whole current paragraph)",
        description=("Rewrite one existing research note on a place; the other notes are "
                     "untouched. --old-text names the note by its exact current text: give the "
                     "whole paragraph, word for word, not one sentence of it. If it is only part "
                     "of a note, is not found, or appears more than once, nothing is written and "
                     "the message says which."))
    edit_note_p.add_argument('place_id', metavar='l-id', help='The place whose note is being corrected.')
    edit_note_p.add_argument('--old-text', metavar='TEXT', required=True, dest='old_text',
                             help="The note's current text: the whole paragraph, exactly as it stands.")
    edit_note_p.add_argument('--text', metavar='TEXT', required=True,
                             help='The corrected note text.')
    edit_note_p.add_argument('--root', metavar='PATH', default=argparse.SUPPRESS,
                             help='Archive root (auto-detected if omitted).')
    edit_note_p.add_argument('--dry-run', action='store_true', dest='dry_run',
                             help='Preview the change without writing.')
    edit_note_p.set_defaults(func=_cmd_places_edit_note)

    page_p = deferred.add_parser(
        'page', help='Give a place a page of its own to write in',
        description=('Make the page for one place: places/{name}_{l-id}.md, a file of '
                     'your own for what the place is, its stories and your working '
                     'notes. The facts at the top and the lists of who was there, what '
                     'happened there and which records mention it are kept up to date by '
                     '`fha views places`. In Obsidian link mode the place\'s generated note '
                     'becomes the page, so links to it still work. A page already there is '
                     'never overwritten.'))
    page_p.add_argument('place_id', metavar='l-id', help='The place to make the page for.')
    page_p.add_argument('--root', metavar='PATH', default=argparse.SUPPRESS,
                        help='Archive root (auto-detected if omitted).')
    page_p.add_argument('--dry-run', action='store_true', dest='dry_run',
                        help='Say what would be written, and write nothing.')
    page_p.set_defaults(func=_cmd_places_page)

    # Bare `fha places` (no verb) is a usage error, not a tool failure: exit 2,
    # matching `fha person`/`fha confirm` (audit flag 15).
    p.set_defaults(func=lambda a: p.print_help() or EXIT_ERRORS)
    return p


def _standalone_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog='fha places',
        description=_CLI_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    subs = parser.add_subparsers(dest='places_command', metavar='SUBCOMMAND')

    lint_p = subs.add_parser('lint')
    lint_p.add_argument('--root', metavar='PATH')
    lint_p.add_argument('--all', action='store_true', dest='show_all')
    add_no_wait_argument(lint_p)
    lint_p.set_defaults(func=_cmd_places_lint)

    candidates_p = subs.add_parser('candidates')
    candidates_p.add_argument('--root', metavar='PATH')
    candidates_p.add_argument('--threshold', type=int, default=None)
    candidates_p.add_argument('--unsettled', action='store_true')
    candidates_p.add_argument('--person', metavar='P-id')
    candidates_p.add_argument('--all', action='store_true', dest='show_all')
    candidates_p.add_argument('--include-suggested', action='store_true', dest='include_suggested')
    candidates_p.add_argument('--register', action='store_true')
    candidates_p.add_argument('--dry-run', action='store_true', dest='dry_run')
    candidates_p.set_defaults(func=_cmd_places_candidates)

    link_p = subs.add_parser('link')
    link_p.add_argument('--root', metavar='PATH')
    link_p.add_argument('--apply', action='store_true')
    link_p.set_defaults(func=_cmd_places_link)

    geocode_p = subs.add_parser('geocode')
    geocode_p.add_argument('--root', metavar='PATH')
    geocode_p.add_argument('--place', metavar='l-id')
    geocode_p.add_argument('--all', action='store_true')
    geocode_p.add_argument('--country', metavar='NAME')
    geocode_p.add_argument('--offline', action='store_true')
    geocode_p.add_argument('--dry-run', action='store_true', dest='dry_run')
    geocode_p.set_defaults(func=_cmd_places_geocode)

    set_p = subs.add_parser('set')
    set_p.add_argument('place_id', metavar='l-id')
    set_p.add_argument('--coords', metavar='"LAT, LON"')
    set_p.add_argument('--aka', metavar='NAME', action='append')
    set_p.add_argument('--history', metavar='"PERIOD | HIERARCHY"', action='append')
    set_p.add_argument('--kind', metavar='WORD')
    set_p.add_argument('--root', metavar='PATH')
    set_p.add_argument('--dry-run', action='store_true', dest='dry_run')
    set_p.set_defaults(func=_cmd_places_set)

    note_p = subs.add_parser('note')
    note_p.add_argument('place_id', metavar='l-id')
    note_p.add_argument('--text', metavar='TEXT', required=True)
    note_p.add_argument('--root', metavar='PATH')
    note_p.add_argument('--dry-run', action='store_true', dest='dry_run')
    note_p.set_defaults(func=_cmd_places_note)

    edit_note_p = subs.add_parser('edit-note')
    edit_note_p.add_argument('place_id', metavar='l-id')
    edit_note_p.add_argument('--old-text', metavar='TEXT', required=True, dest='old_text')
    edit_note_p.add_argument('--text', metavar='TEXT', required=True)
    edit_note_p.add_argument('--root', metavar='PATH')
    edit_note_p.add_argument('--dry-run', action='store_true', dest='dry_run')
    edit_note_p.set_defaults(func=_cmd_places_edit_note)

    page_p = subs.add_parser('page')
    page_p.add_argument('place_id', metavar='l-id')
    page_p.add_argument('--root', metavar='PATH')
    page_p.add_argument('--dry-run', action='store_true', dest='dry_run')
    page_p.set_defaults(func=_cmd_places_page)

    args = parser.parse_args(argv)
    if not getattr(args, 'func', None):
        parser.print_help()
        return EXIT_ERRORS
    return args.func(args)


if __name__ == '__main__':
    sys.exit(_standalone_main())
