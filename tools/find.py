#!/usr/bin/env python3
"""
find.py - fha find: the universal locator.

  fha find <ID>                       Locate any archive ID (P/S/C/L/H/E)
  fha find --text "phrase"            Full-text search across records, notes, transcripts
  fha find --related <ID> [--date E]  Neighborhood of any ID, optionally time-sliced
  fha find --related --date <EDTF>    Standalone time-slice neighborhood (no ID)
  fha find --json <ID|text>           Machine-readable result list (a reference-resolver
                                       backend - see search_json below), optionally narrowed
                                       with --kind and --limit
  fha find --sounds-like NAME         People whose names sound like NAME in any
                                       spelling (Daitch-Mokotoff), grouped by spelling
  fha find --spelling-groups          Surnames in your records that sound alike, with counts
  fha find --not-looked-at-since DATE [--site SITE]
                                      People whose pages on other sites were last looked at
                                       before DATE, or never (external_reviewed:, SPEC A.7)
  fha find --duplicate-pages [--site SITE]
                                      People with more than one page on another site
                                       (external_duplicates:, SPEC A.7)

Detects ID type from its prefix letter and prints structured output.
Uses the SQLite index when present.  If the index is stale, it prints a
warning and still gives the structured report; if the index is absent or
unreadable, it degrades to a tree scan.

Both tree-scan passes (the id scan and --text's regex pass) walk with an
error seam.  A folder that will not list looks exactly like an empty one to
`os.walk` and `rglob`, so a search over one quietly answers for less than the
whole archive - and "not found in archive tree" is the one answer a human has
no way to check.  Nothing here deletes or certifies anything, so an
unreadable folder is not a refusal; the caveat is printed with the result,
naming the folders, and the scan exits 1 (warnings) rather than 0 so a script
does not read a partial answer as a complete one.

fha id check <ID> is wired as an alias in fha.py.  The canonical
implementation of "where does this ID live?" now lives here.  TOOLING §4a.

Design decisions in TOOLING §4a:
  D4: --related is built after fha xref / fha cooccur.
      It is a pure read-only query over the index - no schema change, no
      writes. Unlike find_by_id, --related requires a real index (the
      relational joins it runs have no meaningful tree-scan fallback): an
      absent or unreadable index is a hard error (exit 3), not a degrade.
  D7: --text searches records + notes; photo captions are searched when
      .cache/photos.sqlite is fresh (else find prints a skip note); and
      transcripts_fts carries every `role: transcript` / `transcription` /
      `extracted-text` companion `fha index` has loaded.  Whatever it cannot
      read, it says so: every text search ends with a count of the sources in
      the archive that hold no text at all (#46), on a hit as readily as on a
      miss, because a search that only half read its corpus is misleading
      either way.  And what it read second-hand it also says: a hit whose
      matching words came from a transcript no human has checked against the
      image is labelled `[unchecked AI transcript]` on its own result line.

  --json (plan 17; documented in TOOLING §4a): a pure, machine-readable ranked
  search over the index - the backend the fha serve reference resolver (and
  any autocomplete UI) calls to turn a typed name/ID fragment into candidates.
  Like --related, an absent/incompatible index is a hard error (no tree-scan
  fallback - the alias/name/title ranking has no meaningful equivalent
  outside the index) using the exact same open_index_db plain-message +
  exit-3 contract --related already established. Not yet combinable with
  --related (no defined meaning for "the neighborhood of X, as ranked
  search results" - refused with a plain message naming the supported
  combinations, exit 2).
  The machine surface carries the same two warnings the human one does, and
  that is the point of D14/D15 rather than an afterthought: its reader is
  usually another model, which is precisely the reader whose mistake #46
  records. stdout stays the bare `[{id, type, label, detail}, …]` array it has
  always been - the coverage caveat goes to STDERR (so nothing that parses
  stdout sees a change), and an unchecked transcript hit gains one additive
  key, `"unchecked": true`, present only when true. A source found by its
  own ID carries one more additive key, `"citations"`, the same citation
  sites the plain listing prints (`source_citation_sites`).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
import textwrap
import unicodedata
from itertools import islice
from collections.abc import Iterable, Iterator
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import yaml

from _lib import (
    claim_date_order_sql,
    claim_source_lookup,
    token_source_id,
    EXIT_CLEAN,
    EXIT_ERRORS,
    EXIT_FAILURE,
    EXIT_WARNINGS,
    EVENTS_DIR,
    TEXT_SEARCH_SUFFIXES,
    TRANSCRIPT_TEXT_SUFFIXES,
    FhaConfigError,
    Result,
    configure_utf8_stdout,
    edtf_bounds, edtf_bounds_strict,
    EXTERNAL_DUPLICATES,
    external_pages,
    external_profile_links,
    pages_to_clean_up,
    FRONT_RE,
    iso_day,
    is_merged_meta,
    parse_filename,
    read_text_exact,
    safe_load_yaml,
    file_entry_carries_text,
    files_carry_searchable_text,
    format_edtf_error,
    id_type_of,
    is_valid_edtf,
    is_valid_id,
    is_working_copy,
    load_fha_yaml,
    record_freshness_snapshot,
    normalize_date,
    normalize_id,
    strip_link_wrapper,
    fmt_id_display,
    index_merge_survivors,
    merged_source_holder,
    normalize_place_text,
    PageTextCache,
    is_markup_text_file,
    read_searchable_text,
    place_page_files,
    place_page_id,
    place_page_search_text,
    read_places_registry,
    open_index_db,
    print_index_pending_note,
    path_to_alias,
    PHOTO_EXTENSIONS,
    photoindex_status,
    read_record,
    record_manifest_is_stale,
    resolve_path,
    resolve_root_arg,
    source_copy_groups,
    transcript_text_is_unchecked,
    unsaved_image_checker_for_index,
    unreadable_dir_recorder,
    walk_files,
    walk_documents,
    read_set_aside,
    set_aside_words,
    SET_ASIDE_DIR,
    DOCUMENTS_SET_ASIDE_DIR,
    ID_RE,
    american_soundex,
    claim_is_own_vital,
    fold_accents,
    fold_typed,
    TYPED_MARKS,
    given_name_equivalents,
    has_cyrillic,
    humanize_edtf,
    is_placeholder_name,
    name_sound_codes,
    person_surname,
    surname_spelling_groups,
    recorded_surname,
    name_sound_words,
    translit,
    vital_pick_order,
    _person_frontmatter_all,
    alias_key_text,
    yaml_list_link_text,
    person_alias_mirror,
    person_restricted_names,
)

configure_utf8_stdout()

# ── CODE MAP ──────────────────────────────────────────────────────────────────
#
#  Index freshness helpers (record_freshness_snapshot imported from _lib)
#    _index_is_fresh           - compare index.sqlite vs record mtimes
#    _open_index               - open .cache/index.sqlite; returns None on failure
#
#  Per-ID-type finders (index path)
#    _find_person              - P-id: file, couple folder, companions, claims, cites
#    _find_source              - S-id: record, files (resolved + on-disk), claims, cites
#    _find_claim               - C-id: source record, line, status, value, links
#    _find_place               - L-id: place entry, claims referencing it, mentions
#    _find_hypothesis          - H-id: research file, heading, status, verified_claim
#    _find_event               - E-id: title, kind, date, place, record, subjects,
#                                 people, sources, claims, mentions (SPEC §15a)
#
#  Tree-scan fallback (no fresh index)
#    _find_by_scan             - grep all text files for bare ID string
#
#  Text search
#    _count_sources_without_text - how many sources hold no text at all (#46)
#    _searchable_text_note     - the coverage caveat printed with every result
#    _indexed_transcript_paths - which paths transcripts_fts holds (for the regex pass)
#    _Typed, _letters          - what was typed, read past marks and accents, so that
#                                 O'Brien, O’Brien and OBrien find the same names
#    _full_text_hits           - the passages of a full text table that hold what was typed
#                                 (_as_written: a word such a table reads as two)
#    _match_context            - a short line of words around a text match
#    _find_text                - FTS (when index fresh), then the words of the files themselves
#
#  --related: neighborhood queries over the relational index
#    (opened via _lib.open_index_db with the full relational table set - see
#    _RELATED_REQUIRED_TABLES below)
#    _related_person           - P-id world: edges, co-occurrence, places, hubs, sources, photos
#    _person_cooccur_neighbors - co-occurring persons with no existing relationship edge
#    _person_places            - places ranked by this person's claim frequency
#    _person_org_hubs          - recurring occupation/military/membership affiliations shared
#                                 with others
#    _person_source_count      - distinct source count for a person
#    _live_alias, _is_missing_key - reconcile's 'MISSING:' catalog key, read/tested
#    _photo_locator            - which path to show for a group (live member preferred)
#    _print_person_photos      - photo_people lookup in .cache/photos.sqlite
#    _related_place            - L-id world: claims, people, sources, micro-places, photos
#    _print_place_photos       - GPS-proximity photo lookup for a place
#    _related_source           - S-id world: claims, persons, places, linked/sibling sources
#    _related_claim            - C-id neighborhood: source, persons, place, links, siblings
#    _related_hypothesis       - H-id neighborhood: person, referencing claims, verifying claim
#    _related_event            - E-id neighborhood: members, place, events sharing people
#    _related_date             - standalone --date time-slice neighborhood
#    _related_dispatch         - top-level neighborhood dispatcher (prints, returns int)
#    run_related                - wraps _related_dispatch into the Result contract
#
#  --json (plan 17): the reference-resolver backend - a pure ranked search,
#    no printing (opened via _lib.open_index_db with _SEARCH_REQUIRED_TABLES)
#    _like_pattern              - escape a search term for a SQL LIKE substring match
#    _holds_typed               - the SQL test for "this column holds what was typed"
#    _person_label_detail, _source_label_detail, _place_label_detail
#                               - (label, detail) formatters per SPEC §9/§14 field shape
#    _lookup_label_detail       - alias canonical_id → (label, detail) by resolved type
#    _bare_id_hit               - direct table lookup for a whole-string ID query
#    _ranked_search             - the merge: aliases + persons + sources + places/place_names
#                                 + notes_fts, deduped by id, sorted by tier then label
#    search_json_with_coverage  - one connection, one open: the hits AND the D14 coverage note
#                                 (the note only for an unfiltered search - see its docstring)
#    search_json                - public engine: opens/closes its own connection, returns list[dict]
#    run_find_json               - wraps _ranked_search into the Result contract (own connection,
#                                 shared with search_json's core, not a second open_index_db call)
#    _cmd_find_json              - the only layer that prints: one json.dumps document on stdout,
#                                 the coverage note on stderr, or nothing
#    _parse_kind_filter          - CLI --kind comma list → (kinds, error_message)
#
#  --sounds-like: names that sound alike (read-only: the index, then each match's record)
#    _sounds_like_terms:          the typed name → words with their D-M codes, or a refusal
#    _sounds_like_candidates:     every active person and every name the index holds
#    _record_public_names:        the names of one person that may be shown
#    _match_name:                 does one name sound like every query word?
#    close_names:                 the same question for many names at once (`fha claim new --from-file`)
#    close_to_each_other:         and among those names themselves
#    _sounds_like_years:          "born about 1840, died 1923" from own accepted vitals
#    run_find_sounds_like:        the engine: ranked, grouped people in a Result
#    _sounds_like_code_line:      one query word's D-M and census Soundex codes
#    _cmd_find_sounds_like:       the only layer that prints a --sounds-like result
#    run_find_spelling_groups:    --spelling-groups: surnames that sound alike, from public names
#    _cmd_find_spelling_groups:   the only layer that prints a --spelling-groups result
#
#  Public API
#    find_by_id                - locate a single ID; called by fha id check alias in fha.py
#    run_find                  - full dispatcher (id | text | --related); returns a Result
#    _as_find_result           - wrap a find/related exit code into a Result
#
#  CLI
#    register                  - attach 'find' to the main fha parser
#    _reader_went_away         - a closed pipe (`| head`) is normal use, not an error
#    _run_find / _find_command - argparse → run_find bridge (returns the int exit code)
#    _sounds_like_command:      --sounds-like's flag checks, then engine and printer
#    _spelling_groups_command:  --spelling-groups's flag checks, then engine and printer
#    _run_search / _search_command - the same bridge for `fha search <words>`
#    _standalone_main          - for `python tools/find.py` direct invocation
#
# ─────────────────────────────────────────────────────────────────────────────

_OK  = '✓'
_BAD = '✗'

_REL_INVERSE: dict[str, str] = {
    'corroborates': 'corroborated-by',
    'contradicts':  'contradicted-by',
}

# Sentinel distinguishing "--related not given at all" from "--related given
# with no ID value" (the standalone `--related --date EDTF` form). Both end
# up routed to run_related, but only the latter sets related_requested=True
# with related_id=None.
_NO_RELATED = object()


# ── Index freshness ───────────────────────────────────────────────────────────

def _index_is_fresh(archive_root: Path) -> bool:
    """Return True if .cache/index.sqlite exists and is not stale vs record files.

    #48: ORs the path-manifest check onto the mtime watermark below - a
    DELETED source/person/notes file never raises any remaining file's
    mtime, so the watermark alone would keep reading 'fresh' over a record
    it lost (the reported bug: `fha find` still "finding" a source whose
    file is gone). record_manifest_is_stale catches exactly that, without
    touching what the watermark already caught (a modified or added file).
    """
    db_path = archive_root / '.cache' / 'index.sqlite'
    if not db_path.exists():
        return False
    try:
        db_mtime = db_path.stat().st_mtime
    except OSError:
        return False
    snapshot = record_freshness_snapshot(archive_root)
    if snapshot.newest != 0.0 and db_mtime < snapshot.newest:
        return False
    return not record_manifest_is_stale(archive_root, snapshot.manifest)


def _open_index(archive_root: Path) -> sqlite3.Connection | None:
    """
    Open .cache/index.sqlite for reading; return None if missing, corrupt, or
    schema-less - silently, with no printed message.

    Deliberately not `_lib.open_index_db`: this is the find_by_id / --text
    path, where an absent or unreadable index is *not* fatal - the caller
    falls back to a tree scan and prints its own warning about that
    fallback. `open_index_db` (used by --related, which has no tree-scan
    fallback) prints its own ERROR/WARNING and is meant to be the final
    word on whether the index is usable.
    """
    db_path = archive_root / '.cache' / 'index.sqlite'
    if not db_path.exists():
        return None
    conn: sqlite3.Connection | None = None
    try:
        # sqlite3.connect() itself can raise (path is a directory, permission
        # denied, locked) - keep it inside the guard so this fallback-eligible
        # path returns None and lets find_by_id/_text_search degrade to a tree
        # scan instead of raising a traceback.
        conn = sqlite3.connect(str(db_path))
        conn.row_factory = sqlite3.Row
        # Probe for a required table so empty/corrupt files fail fast here
        # rather than raising DatabaseError inside per-ID queries.
        conn.execute('SELECT 1 FROM persons LIMIT 1')
    except Exception:
        if conn is not None:
            conn.close()
        return None
    # Records a quick update left for a full rebuild (#699): the answer
    # still comes, with one line saying it may be out of date.
    print_index_pending_note(archive_root)
    return conn


# ── Per-ID-type finders (index path) ─────────────────────────────────────────

def _find_person(
    pid: str,
    conn: sqlite3.Connection,
    archive_root: Path,
    fha_config: dict,
) -> int:
    """
    Print the P-id report: file path, couple folder, companion files,
    claim summary grouped by type+status, citation sites, and photo note.

    The couple folder is the parent directory of the profile file - the
    meaningful unit of organisation in the people/ tree.  Companion files
    (research, timeline, sources-index, draft-queue) share the P-id and
    live alongside the profile; they're stored in person_files with kind != 'profile'.
    """
    row = conn.execute(
        "SELECT id, name, living, tier, path FROM persons WHERE id = ?", (pid,)
    ).fetchone()
    if row is None:
        print(f'{pid}: not found in index.')
        return EXIT_WARNINGS

    profile_path = row['path']
    # couple folder = parent dir name (the "NNN Surname + Surname [children]" folder)
    folder_path = Path(profile_path).parent
    couple_folder = folder_path.name if str(folder_path) not in ('.', '') else '(archive root)'

    print(f'{pid}  [{row["name"]}]')
    print(f'  living: {row["living"]}   tier: {row["tier"]}')
    print(f'  file:          {profile_path}')
    print(f'  couple folder: {couple_folder}')
    # A merged duplicate (SPEC §9): `fha index` counts its claims for the
    # survivor, so this record shows none of its own. Say where they went,
    # rather than a bare "claims: none" that reads as lost evidence.
    survivor = index_merge_survivors(conn).get(normalize_id(pid))
    survivor_name = None
    if survivor:
        srow = conn.execute('SELECT name FROM persons WHERE id = ?', (survivor,)).fetchone()
        survivor_name = srow['name'] if srow else None
        print(f'  merged into:   {fmt_id_display(survivor)}'
              + (f'  [{survivor_name}]' if survivor_name else ''))

    # Companion files: research, timeline, sources-index, draft-queue
    companions = conn.execute(
        """
        SELECT kind, path FROM person_files
        WHERE person_id = ? AND kind != 'profile'
        ORDER BY kind
        """,
        (pid,)
    ).fetchall()
    if companions:
        print('  companion files:')
        for c in companions:
            print(f'    {c["kind"]}: {c["path"]}')
    else:
        print('  companion files: none')

    # Claim summary: type + status → count
    claim_rows = conn.execute(
        """
        SELECT c.type, c.status, COUNT(*) AS n
        FROM claims c
        JOIN claim_persons cp ON c.id = cp.claim_id
        WHERE cp.person_id = ?
        GROUP BY c.type, c.status
        ORDER BY c.type, c.status
        """,
        (pid,)
    ).fetchall()
    if claim_rows:
        print('  claims:')
        for r in claim_rows:
            print(f'    {r["type"]} / {r["status"]}: {r["n"]}')
    elif survivor:
        print(f'  claims: none of its own - every claim that names this record counts for '
              f'{fmt_id_display(survivor)} now (run `fha find {fmt_id_display(survivor)}` to see them)')
    else:
        print('  claims: none')

    # Citation sites: prose [P-id] references in other records
    citations = conn.execute(
        "SELECT path, line FROM citations WHERE token = ? ORDER BY path, line",
        (pid,)
    ).fetchall()
    if citations:
        print(f'  citation sites ({len(citations)}):')
        for c in citations:
            print(f'    {c["path"]}:{c["line"]}')
    else:
        print('  citation sites: none')

    # Photo count requires photoindex
    photos_db = archive_root / '.cache' / 'photos.sqlite'
    if photos_db.exists():
        try:
            pconn = sqlite3.connect(str(photos_db))
            pconn.row_factory = sqlite3.Row
            # A photo reconcile has flagged as gone from disk still counts as
            # a photo of this person (its caption and tags are kept on
            # purpose), but the human hunting for the file needs to know some
            # of them will not be there - and this line is often the only
            # place he looks.
            count, gone = pconn.execute(
                "SELECT COUNT(DISTINCT path), "
                "COUNT(DISTINCT CASE WHEN path LIKE ? THEN path END) "
                "FROM photo_people WHERE person_ref = ?",
                (f'{_MISSING_PREFIX}%', pid),
            ).fetchone()
            pconn.close()
            suffix = f' ({gone} not on disk - run fha photoindex reconcile)' if gone else ''
            print(f'  photos: {count}{suffix}')
        except Exception:
            print('  photos: not indexed (run fha photoindex)')
    else:
        print('  photos: not indexed (run fha photoindex)')

    return EXIT_CLEAN


def source_citation_sites(conn: sqlite3.Connection, sid: str) -> list[dict]:
    """Every place the archive cites a source, as [{'path', 'line', 'claim'}]
    in path and line order: links to the source itself (`claim` None) and
    links to any of its claims (`[[c-…]]`, `[[s-…#Claims|c-…]]` or the
    file-name form Obsidian link mode writes), each marked with that claim's
    ID.

    In Obsidian link mode most citations point at a claim, so a listing of
    `[[s-…]]` links alone would miss most of them. A claim link is read as
    citing the source that holds the claim, through `_lib.token_source_id`,
    the per-link rule of `cited_source_ids` that the exports use, so `fha
    find`, `--related`, `--json` and the workbench all count the same
    citations an export does. One shared helper feeds every surface."""
    rows = conn.execute(
        'SELECT DISTINCT path, line, token FROM citations '
        'WHERE token = ? OR token IN (SELECT id FROM claims WHERE source_id = ?) '
        'ORDER BY path, line, token', (sid, sid)).fetchall()
    claim_source = claim_source_lookup(conn)
    sites = []
    for path, line, token in rows:
        if token_source_id(token, None, claim_source) != sid:
            continue
        sites.append({'path': path, 'line': line,
                      'claim': token if id_type_of(token) == 'C' else None})
    return sites


def _print_source_citation_sites(conn: sqlite3.Connection, sid: str, heading: str) -> None:
    """The citation-site lines `fha find <s-id>` and `--related` print."""
    sites = source_citation_sites(conn, sid)
    if not sites:
        print(f'  {heading}: none')
        return
    print(f'  {heading} ({len(sites)}):')
    for site in sites:
        via = f'  (claim {site["claim"]})' if site['claim'] else ''
        print(f'    {site["path"]}:{site["line"]}{via}')


def _merged_source_line(sid: str, kept: str) -> str:
    """The one line a lookup prints before showing the kept record."""
    return (f'{sid} was merged into {kept}: its id is in the aliases: of that record, '
            'so links to it lead there. Showing the kept record.')


def _find_source(
    sid: str,
    conn: sqlite3.Connection,
    archive_root: Path,
    fha_config: dict,
) -> int:
    """
    Print the S-id report: record path, files with resolved paths and on-disk
    status (✓ / ✗ / missing-fixture), claim counts by status, citation sites.

    On-disk status is drawn from source_files.exists_on_disk; 'missing-fixture'
    is detected by re-reading the source record's files: list for entries that
    carry status: missing-fixture in the YAML (a fixture-only exception).
    """
    row = conn.execute(
        "SELECT id, title, source_type, path, restricted FROM sources WHERE id = ?",
        (sid,)
    ).fetchone()
    if row is None:
        kept = merged_source_holder(conn, sid)
        if kept is not None:
            print(_merged_source_line(sid, kept))
            return _find_source(kept, conn, archive_root, fha_config)
        print(f'{sid}: not found in index.')
        return EXIT_WARNINGS

    restricted_label = '  [restricted]' if row['restricted'] else ''
    print(f'{sid}  [{row["title"]}]{restricted_label}')
    print(f'  source_type: {row["source_type"] or "(none)"}')
    print(f'  record: {row["path"]}')

    # Files: pull from source_files, but also re-read the YAML inventory to
    # catch 'status: missing-fixture' which the index doesn't store separately.
    file_rows = conn.execute(
        "SELECT path, role, exists_on_disk, is_primary FROM source_files WHERE source_id = ? ORDER BY path",
        (sid,)
    ).fetchall()
    if file_rows:
        # Build missing-fixture set from the YAML record so we don't incorrectly mark ✗
        missing_fixture_paths: set[str] = set()
        record_abs = archive_root / row['path']
        if record_abs.exists():
            rec = read_record(record_abs)
            for f_entry in rec['meta'].get('files') or []:
                if isinstance(f_entry, dict):
                    status_val = str(f_entry.get('status', ''))
                    if 'missing-fixture' in status_val:
                        missing_fixture_paths.add(str(f_entry.get('file', '')))

        print(f'  files ({len(file_rows)}):')
        for f in file_rows:
            # The main file (SPEC §14 `is_primary: true`) is the one to open first.
            tags = (['main'] if f['is_primary'] else []) + ([f['role']] if f['role'] else [])
            role_str = f'  [{", ".join(tags)}]' if tags else ''
            resolved = None
            try:
                resolved = resolve_path(f['path'], fha_config, archive_root)
                resolved_str = str(resolved)
            except Exception:
                resolved_str = '(unresolvable)'
            if f['path'] in missing_fixture_paths:
                status_sym = 'missing-fixture'
            elif f['exists_on_disk'] is None:
                status_sym = '~'  # NULL = assumed present on main machine (working-copy mode)
            elif f['exists_on_disk'] == 0 and is_working_copy(archive_root):
                # Stale index built before the WORKING_COPY marker existed - WC mode overrides
                status_sym = '~'
            elif resolved is not None and resolved.exists():
                status_sym = _OK
            else:
                status_sym = _BAD
            print(f'    {f["path"]}{role_str}  →  {resolved_str}  {status_sym}')
    else:
        print('  files: none in inventory')

    # Claim counts by status
    status_rows = conn.execute(
        "SELECT status, COUNT(*) AS n FROM claims WHERE source_id = ? GROUP BY status ORDER BY status",
        (sid,)
    ).fetchall()
    if status_rows:
        parts = [f'{r["status"]}: {r["n"]}' for r in status_rows]
        print(f'  claims: {", ".join(parts)}')
    else:
        print('  claims: none')

    # Citation sites: the source's own links and its claims' links.
    _print_source_citation_sites(conn, sid, 'citation sites')

    return EXIT_CLEAN


def _find_claim(
    cid: str,
    conn: sqlite3.Connection,
    archive_root: Path,
    fha_config: dict,
) -> int:
    """
    Print the C-id report: source record path and approximate line (found by
    scanning the source file for the claim ID), status, value, and any
    corroborates/contradicts links.

    Line number is approximate because the claims block is YAML - the line
    shown is the first occurrence of the C-id string in the file.
    """
    row = conn.execute(
        "SELECT id, source_id, type, status, value, date_edtf FROM claims WHERE id = ?",
        (cid,)
    ).fetchone()
    if row is None:
        print(f'{cid}: not found in index.')
        return EXIT_WARNINGS

    # Source record path
    src_row = conn.execute(
        "SELECT path FROM sources WHERE id = ?", (row['source_id'],)
    ).fetchone()
    src_path = src_row['path'] if src_row else '(source not found)'

    # Approximate line - scan the source file for the first occurrence of cid
    approx_line: int | None = None
    if src_row:
        src_abs = archive_root / src_path
        if src_abs.exists():
            try:
                cid_norm = cid.lower()
                with open(src_abs, encoding='utf-8', errors='ignore') as fh:
                    for lineno, line in enumerate(fh, start=1):
                        if cid_norm in line.lower():
                            approx_line = lineno
                            break
            except OSError:
                pass

    loc = f'{src_path}:{approx_line}' if approx_line else src_path
    print(f'{cid}')
    print(f'  source:  {loc}')
    print(f'  type:    {row["type"]}')
    if row['date_edtf']:
        print(f'  date:    {row["date_edtf"]}')
    print(f'  status:  {row["status"]}')
    print(f'  value:   {row["value"]}')

    links = conn.execute(
        "SELECT rel, target_id FROM claim_links WHERE claim_id = ? ORDER BY rel, target_id",
        (cid,)
    ).fetchall()
    for lnk in links:
        print(f'  {lnk["rel"]}: {lnk["target_id"]}')

    incoming = conn.execute(
        "SELECT rel, claim_id FROM claim_links WHERE target_id = ? ORDER BY rel, claim_id",
        (cid,)
    ).fetchall()
    for lnk in incoming:
        label = _REL_INVERSE.get(lnk['rel'], f'{lnk["rel"]}-by')
        print(f'  {label}: {lnk["claim_id"]}')

    return EXIT_CLEAN


def _find_place(
    lid: str,
    conn: sqlite3.Connection,
    archive_root: Path,
) -> int:
    """
    Print the L-id report: place name, hierarchy, coordinates, every claim
    referencing this place (via place_id), and records that mention [L-id]
    (via citations table).
    """
    row = conn.execute(
        "SELECT id, name, hierarchy, lat, lon FROM places WHERE id = ?", (lid,)
    ).fetchone()
    if row is None:
        print(f'{lid}: not found in index.')
        return EXIT_WARNINGS

    coords = f'({row["lat"]}, {row["lon"]})' if row['lat'] is not None else 'no coords'
    print(f'{lid}  {row["name"]}')
    print(f'  hierarchy: {row["hierarchy"] or "(none)"}')
    print(f'  coords:    {coords}')

    # Claims referencing this place
    claim_rows = conn.execute(
        """
        SELECT c.id, c.type, c.value, c.status, c.date_edtf,
               GROUP_CONCAT(cp.person_id, ', ') AS persons
        FROM claims c
        LEFT JOIN claim_persons cp ON c.id = cp.claim_id
        WHERE c.place_id = ?
        GROUP BY c.id
        ORDER BY """ + claim_date_order_sql('c') + """
        """,
        (lid,)
    ).fetchall()
    if claim_rows:
        print(f'  claims ({len(claim_rows)}):')
        for c in claim_rows:
            date_str = f'  {c["date_edtf"]}' if c['date_edtf'] else ''
            value_preview = c['value'][:60] + ('…' if len(c['value']) > 60 else '')
            print(f'    {c["id"]}  {c["type"]}{date_str}: {value_preview}  [{c["status"]}]')
            if c['persons']:
                # GROUP_CONCAT has no portable ORDER BY (SQLite added one
                # only in 3.44), and the order it joins in follows whichever
                # lookup the planner picks - so sort the ids here, the order
                # this line printed them in before the lookup indexes.
                persons = ', '.join(sorted(c['persons'].split(', ')))
                print(f'      persons: {persons}')
    else:
        print('  claims: none reference this place')

    # Records mentioning [L-id] in prose
    citations = conn.execute(
        "SELECT path, line FROM citations WHERE token = ? ORDER BY path, line",
        (lid,)
    ).fetchall()
    if citations:
        print(f'  mentioned in ({len(citations)}):')
        for c in citations:
            print(f'    {c["path"]}:{c["line"]}')
    else:
        print('  mentioned in: none')

    return EXIT_CLEAN


def _find_hypothesis(
    hid: str,
    conn: sqlite3.Connection,
    archive_root: Path,
) -> int:
    """
    Print the H-id report: research file path, section heading (by scanning the
    file for the H-id to locate its ## heading), status, verified_claim if set,
    and every record mentioning [H-id].

    Section heading is found by walking upward from the H-id's line in the file
    to the most recent ## heading - this reflects where the hypothesis is
    documented in the research narrative.
    """
    row = conn.execute(
        "SELECT id, person_id, question, guess, status, verified_claim, path "
        "FROM hypotheses WHERE id = ?",
        (hid,)
    ).fetchone()
    if row is None:
        # A missing row is not proof there is no such hypothesis: the index
        # builder populates `hypotheses` from question entries on its last
        # `fha index`/`fha views` run, so a stale index misses one just as
        # easily as a genuinely undefined H-id does. Fall back to a tree scan
        # so a real H-id is still located either way.
        return _find_by_scan(hid, archive_root)

    print(f'{hid}')
    print(f'  file:   {row["path"]}')
    if row['question']:
        print(f'  question: {row["question"]}')
    people = _hypothesis_person_ids(conn, hid, row['person_id'])
    if people:
        print(f'  person: {", ".join(people)}')
    print(f'  status: {row["status"] or "(none)"}')
    if row['verified_claim']:
        print(f'  verified_claim: {row["verified_claim"]}')
    if row['guess']:
        preview = row['guess'][:100] + ('…' if len(row['guess']) > 100 else '')
        print(f'  guess: {preview}')

    # Find section heading in the research file
    if row['path']:
        res_abs = archive_root / row['path']
        if res_abs.exists():
            heading = _find_section_heading(res_abs, hid)
            if heading:
                print(f'  section: {heading}')

    # Records mentioning [H-id]
    citations = conn.execute(
        "SELECT path, line FROM citations WHERE token = ? ORDER BY path, line",
        (hid,)
    ).fetchall()
    if citations:
        print(f'  mentioned in ({len(citations)}):')
        for c in citations:
            print(f'    {c["path"]}:{c["line"]}')
    else:
        print('  mentioned in: none')

    return EXIT_CLEAN


def _hypothesis_person_ids(conn: sqlite3.Connection, hid: str,
                           fallback: str | None) -> list[str]:
    """Every person a working answer is about (the people in its
    question's `refs:`), or the row's one `person_id` on an index built
    before `hypothesis_persons` existed."""
    try:
        people = [r[0] for r in conn.execute(
            'SELECT person_id FROM hypothesis_persons WHERE hypothesis_id = ? '
            'ORDER BY person_id', (hid,))]
    except sqlite3.OperationalError:
        people = []
    return people or ([fallback] if fallback else [])


def _find_section_heading(path: Path, target_id: str) -> str | None:
    """
    Walk the file and return the most recent ## heading before the line
    containing target_id.  Used to locate where a hypothesis is documented.
    """
    id_norm = target_id.lower()
    last_heading: str | None = None
    try:
        for line in path.read_text(encoding='utf-8', errors='ignore').splitlines():
            if line.startswith('## '):
                last_heading = line.lstrip('# ').strip()
            if id_norm in line.lower():
                return last_heading
    except OSError:
        pass
    return None


_SUBJECTS_SAID = {
    'none': 'none (a group event: it belongs to everyone there)',
    'blank': ('(blank - it says nothing about whose event it is, so a shared '
              'site leaves it out; see `fha lint`)'),
    'bad': ('(not a list of people nor the word none, so a shared site leaves '
            'it out; see `fha lint`)'),
}


def _event_row(conn: sqlite3.Connection, eid: str):
    """The events row for an e-id, or None (also on an index too old to hold
    the table: the caller then falls back like any missing row)."""
    try:
        return conn.execute(
            'SELECT id, title, kind, date_edtf, place_id, subjects, unresolved_subjects, '
            'restricted, restricted_marker, path FROM events WHERE id = ?', (eid,)).fetchone()
    except sqlite3.OperationalError:
        return None


def _event_people(conn: sqlite3.Connection, eid: str) -> list:
    return conn.execute(
        'SELECT ep.person_id, ep.role, ep.derived, p.name FROM event_people ep '
        'LEFT JOIN persons p ON p.id = ep.person_id WHERE ep.event_id = ? '
        "ORDER BY CASE ep.role WHEN 'subject' THEN 0 ELSE 1 END, ep.derived, ep.rowid",
        (eid,)).fetchall()


def _print_event_members(conn: sqlite3.Connection, eid: str, subjects: str,
                         unresolved: str | None = None) -> None:
    """The people, sources and claims lines `fha find <e-id>` and `--related`
    share. A row the index added from a member claim says so, since the
    event file itself does not list it. A subject that names no person is
    shown as written, since it keeps the event off shared output."""
    people = _event_people(conn, eid)
    subject_rows = [r for r in people if r['role'] == 'subject']
    if subjects == 'list':
        named = ', '.join(f"{r['name'] or r['person_id']} [{r['person_id']}]"
                          for r in subject_rows)
        print(f'  subjects: {named or "(none of them is a person record; see `fha lint`)"}')
        missing = [m for m in (unresolved or '').split('\n') if m]
        if missing:
            print(f'  not found: {", ".join(missing)} (no person record; a shared site '
                  'leaves the event out until this is fixed, see `fha lint`)')
    else:
        print(f'  subjects: {_SUBJECTS_SAID.get(subjects, subjects)}')
    others = [r for r in people if r['role'] != 'subject']
    if others:
        heading = 'also there' if subjects == 'list' else 'people'
        print(f'  {heading} ({len(others)}):')
        for r in others:
            via = '  (named on a member claim)' if r['derived'] else ''
            print(f"    {r['name'] or r['person_id']} [{r['person_id']}]{via}")
    sources = conn.execute(
        'SELECT es.source_id, es.derived, s.title FROM event_sources es '
        'LEFT JOIN sources s ON s.id = es.source_id WHERE es.event_id = ? '
        'ORDER BY es.derived, es.rowid', (eid,)).fetchall()
    if sources:
        print(f'  sources ({len(sources)}):')
        for r in sources:
            via = '  (holds a member claim)' if r['derived'] else ''
            print(f"    {r['source_id']}  {r['title'] or '(not in the index)'}{via}")
    else:
        print('  sources: none')
    claims = conn.execute(
        'SELECT ec.claim_id, c.type, c.value, c.status FROM event_claims ec '
        'LEFT JOIN claims c ON c.id = ec.claim_id WHERE ec.event_id = ? ORDER BY ec.rowid',
        (eid,)).fetchall()
    if claims:
        print(f'  claims ({len(claims)}):')
        for r in claims:
            value = r['value'] or ''
            preview = value[:60] + ('…' if len(value) > 60 else '')
            print(f"    {r['claim_id']}  {r['type']}: {preview}  [{r['status']}]")
    else:
        print('  claims: none')


def _find_event(eid: str, conn: sqlite3.Connection) -> int:
    """
    Print the E-id report (SPEC §15a): title, kind, date, place, the record
    file, whose event it is, who else was there, its sources and claims, and
    every record that links it.
    """
    row = _event_row(conn, eid)
    if row is None:
        print(f'{eid}: not found in index.')
        return EXIT_WARNINGS
    restricted_label = '  [restricted]' if row['restricted'] else ''
    print(f'{eid}  [{row["title"]}]{restricted_label}')
    print(f'  kind:   {row["kind"] or "(none)"}')
    if row['date_edtf']:
        print(f'  date:   {row["date_edtf"]}')
    if row['place_id']:
        place = conn.execute('SELECT name FROM places WHERE id = ?', (row['place_id'],)).fetchone()
        print(f'  place:  {place["name"] if place else row["place_id"]} [{row["place_id"]}]')
    print(f'  record: {row["path"]}')
    _print_event_members(conn, eid, row['subjects'], row['unresolved_subjects'])
    citations = conn.execute(
        'SELECT path, line FROM citations WHERE token = ? ORDER BY path, line', (eid,)
    ).fetchall()
    if citations:
        print(f'  mentioned in ({len(citations)}):')
        for c in citations:
            print(f'    {c["path"]}:{c["line"]}')
    else:
        print('  mentioned in: none')
    return EXIT_CLEAN


# ── Tree-scan fallback ────────────────────────────────────────────────────────

def _find_by_scan(id_str: str, archive_root: Path) -> int:
    """
    Grep all text files for id_str when the index is absent or stale.
    Reports one hit per file (enough to locate the record); prints a
    WARNING header so the caller knows this is a degraded fallback.

    Walked with an error seam rather than `rglob`, because the one answer this
    function gives that a human cannot check is "not found in archive tree" -
    and a folder that will not list produces exactly that answer for a record
    sitting inside it. Nothing here is deleted or certified, so an unreadable
    folder is not a reason to refuse; it is a reason to say so, in the same
    breath as the result, with the folder named.
    """
    id_norm = id_str.lower()
    hits: list[tuple[str, int]] = []

    unreadable: list[Path] = []
    candidates = [
        p for p in walk_files(
            archive_root, on_error=unreadable_dir_recorder(unreadable),
            skip_top=(SET_ASIDE_DIR,))
        if p.is_file()
        and p.suffix.lower() in ('.md', '.yaml', '.yml', '.txt')
        and '.cache' not in p.parts
        # A documents root inside the archive keeps its set-aside files in
        # `_set-aside/`: out of the archive, as the index's scans treat them.
        and DOCUMENTS_SET_ASIDE_DIR not in p.parts
    ]
    for path in sorted(candidates):
        try:
            for lineno, line in enumerate(
                path.read_text(encoding='utf-8', errors='ignore').splitlines(),
                start=1,
            ):
                if id_norm in line.lower():
                    hits.append((str(path.relative_to(archive_root)), lineno))
                    break   # one hit per file is enough
        except OSError:
            pass

    if not hits:
        print(f'{id_str}: not found in archive tree.')
        _print_unseen_folders(unreadable, archive_root, found_something=False)
        return EXIT_WARNINGS

    print(f'{id_str}: found in {len(hits)} file(s):')
    for rel, lineno in hits:
        print(f'  {rel}:{lineno}')
    _print_unseen_folders(unreadable, archive_root, found_something=True)
    return EXIT_WARNINGS if unreadable else EXIT_CLEAN


def _print_unseen_folders(
    unreadable: list[Path], archive_root: Path, *, found_something: bool,
) -> None:
    """Say which folders a search could not look in, and what that means.

    A search that quietly looked in less than the whole archive gives a wrong
    answer in the one direction the human cannot detect: he sees a result, or
    a clean "not found", and has no way to know a folder was skipped. So the
    caveat is printed with the result rather than instead of it - the answer
    is still useful, it is just not the whole archive - and the wording
    changes with the answer, because "nothing found" over an unread folder
    means something quite different from "here are three hits, and there may
    be more".
    """
    if not unreadable:
        return
    shown = []
    for path in unreadable:
        try:
            shown.append(path.relative_to(archive_root).as_posix())
        except ValueError:
            shown.append(str(path).replace('\\', '/'))
    listed = ', '.join(sorted(shown)[:5])
    if len(shown) > 5:
        listed += f' and {len(shown) - 5} more'
    lead = ('This search could not look everywhere, so "not found" here does '
            'not mean it is not in your archive'
            if not found_something else
            'This search could not look everywhere, so there may be more')
    print(
        f'WARNING: {lead}: {len(shown)} folder(s) could not be opened '
        f'({listed}). This is usually a folder whose permissions changed, or '
        f'a drive or network share that is not connected - reconnect it (or '
        f'restore your access to the folder), then search again.',
        file=sys.stderr,
    )


# ── Text search ───────────────────────────────────────────────────────────────

def _count_sources_without_text(
    conn: sqlite3.Connection,
) -> tuple[int, int, int] | None:
    """How many of the sources this search covered hold no text at all?

    Returns `(unreadable, not_in_index, total)`, or None when the index cannot
    answer. `unreadable` is for the CLI text search, which also reads the
    documents folder and so sees a family tree export (`.ged`); `not_in_index`
    is for a search that reads only the index (`fha find --json`, the
    workbench), which never holds a tree export (#316). Both come from one pass
    so neither surface pays twice.

    A source whose files are all scans, photographs, PDFs or recordings puts
    nothing into the archive as text. A text search over it returns nothing and
    looks exactly like a text search that read it and found nothing - which is
    how a null result gets read as a finding about the family rather than a fact
    about the corpus (#46). Counting them is what lets the search say which of
    the two it just did.

    Answered entirely from the index, because this runs on EVERY text search:
    one pass over `source_files` (a handful of rows per source) and one over
    `transcripts_fts`'s key column (one row per transcript companion), never a
    walk of the photo or document roots. The transcripts_fts pass is belt and
    braces - `fha index` only ever fills that table from the same roles the
    first pass reads - but it means a source the index found text in is never
    reported as mute, whatever wrote the row.

    A file the index recorded as absent from disk (`exists_on_disk = 0`) does
    not count as text: a `files:` line promising a transcript that is not there
    is exactly as unsearchable as no transcript at all. A source with no files
    listed at all is left out of both halves of the count - there is nothing to
    read, so nothing was missed.
    """
    try:
        total = conn.execute('SELECT COUNT(*) FROM sources').fetchone()[0]
        with_files: set[str] = set()
        with_index_text: set[str] = set()
        on_disk: dict[str, list[tuple[str, str]]] = {}
        for sid, role, path, exists in conn.execute(
            'SELECT source_id, role, path, exists_on_disk FROM source_files'
        ):
            if not sid:
                continue
            with_files.add(sid)
            if exists == 0:
                continue
            on_disk.setdefault(sid, []).append((role or '', path or ''))
            if file_entry_carries_text(role or '', path or '',
                                       TRANSCRIPT_TEXT_SUFFIXES):
                with_index_text.add(sid)
        # The source-level rule lint and metrics share: a .ged counts, and so
        # does a source whose files are only saved web pages.
        image_unsaved = unsaved_image_checker_for_index(conn)
        with_text = {sid for sid, entries in on_disk.items()
                     if files_carry_searchable_text(entries, image_unsaved)}
        for row in conn.execute('SELECT DISTINCT source_id FROM transcripts_fts'):
            if row[0]:
                with_text.add(row[0])
                with_index_text.add(row[0])
    except sqlite3.Error:
        # An old-schema or damaged index: the rest of the search still works off
        # whatever tables it does have, and the caller says plainly that the
        # coverage question went unanswered rather than implying full coverage.
        return None
    return (len(with_files - with_text), len(with_files - with_index_text),
            int(total))


def _searchable_text_note(
    conn: sqlite3.Connection | None, *, found_something: bool,
    index_only: bool = False,
) -> str | None:
    """The line that tells the reader how much of the archive this search read.

    Printed with the result, never instead of it, and printed on a HIT as
    readily as on a miss. Three matches drawn from a corpus the search could
    only half read are as misleading as none - more so, because hits feel like
    confirmation and nobody re-examines a question they think is answered.

    Returns None when there is nothing to say (every source has text, or the
    count came back zero).

    The named next steps are the ones that exist today: `fha source extract`
    for a PDF carrying its own text layer, and reading the file. Naming a verb
    the tools do not have would be a promise this program cannot keep.

    `index_only` is for a surface that searches the index alone (`--json`, the
    workbench). The index never holds a family tree export, so those sources
    are counted as unread there and named, with `fha find --text` as the way to
    search them (#316).
    """
    if conn is None:
        return ('Note: could not check which sources have no searchable text - '
                'there is no usable search index. Run `fha index`, then search '
                'again.')
    counted = _count_sources_without_text(conn)
    if counted is None:
        return ('Note: could not check which sources have no searchable text - '
                'the search index is out of date. Run `fha index`, then search '
                'again.')
    no_words, not_in_index, total = counted
    unreadable = not_in_index if index_only else no_words
    if not unreadable:
        return None
    trees = (not_in_index - no_words) if index_only else 0
    lead = ('These results are not the whole picture'
            if found_something else
            'Nothing was found, but this search could not look everywhere')
    return (
        f'Note: {lead} - this archive holds no searchable text for '
        f'{unreadable} of its {total} sources. Those files are scans, '
        'photographs, PDFs or recordings with no transcript written out beside '
        'them, so what those documents say is not in the archive as words and '
        'this search never read them. `fha source extract <S-id>` makes a PDF '
        'searchable when it carries its own text layer; a scan or a photograph '
        'has to be read and typed out. `fha find <S-id>` lists what files a '
        'source has.'
        + ((' 1 of them is a family tree export or another plain-text file '
            'this search does not read; `fha find --text "<words>"` searches it.'
            if trees == 1 else
            f' {trees} of them are family tree exports or other plain-text '
            'files this search does not read; `fha find --text "<words>"` '
            'searches those.') if trees else '')
    )


# ── What was typed, compared with what is written ────────────────────────────
#
# A name is O'Brien from the keyboard, O’Brien pasted from a page and OBrien in
# an old index; Müller is Muller to anyone with no ü to type. Both searches
# here (the ranked one behind --json and the workbench, and the text search)
# read the typed words and the written ones with `_lib.fold_typed`, as every
# box on the site does, so whichever way he types it he gets the same people,
# places, records and events. A name marked private is found like any other: it
# is hidden only in what leaves the archive (SPEC §18).

_NO_MARKS = str.maketrans('', '', TYPED_MARKS)


def _letters(text: str) -> str:
    """`text` with its accents but not its marks: tells Müller from Muller,
    not O'Brien from O’Brien."""
    return unicodedata.normalize('NFC', text.translate(_NO_MARKS)).lower()


class _Typed:
    """What was typed, as both searches compare it."""

    def __init__(self, query: str) -> None:
        self.query = query
        self.letters = _letters(query).strip()
        self.read = fold_typed
        self.plain = fold_typed(query).strip()
        if not self.plain:      # marks alone: look for those very marks
            self.read, self.plain = str.lower, query.lower()

    def rank(self, *texts: str | None) -> tuple[int, bool] | None:
        """How well the names of one record hold it, the best of them, or
        None: 0 the whole name, 1 its start, 2 anywhere in it; then the
        accents as he typed them (False) before any others (True)."""
        ranks = []
        for text in filter(None, texts):
            read = self.read(text)
            if self.plain in read:
                tier = 0 if read == self.plain else 1 if read.startswith(self.plain) else 2
                ranks.append((tier, self.letters not in (read if text.isascii() else _letters(text))))
        return min(ranks, default=None)

    def find(self, text: str) -> tuple[int, int] | None:
        """Where `text` first holds it, as (start, end) in `text` itself: just
        as he typed it or, failing that, in another spelling. That one must
        start a word, so that "Ann" does not find Hannah, nor I'll a mill."""
        read = self.read(text)
        at = read.find(self.plain)
        if at < 0:
            return None
        if m := re.search(re.escape(self.query), text, re.I):
            return m.span()
        while at > 0 and read[at - 1].isalnum():
            at = read.find(self.plain, at + 1)
        if at < 0:
            return None
        return self._written_at(text, at), self._written_at(text, at + len(self.plain) - 1) + 1

    def _written_at(self, text: str, at: int) -> int:
        """The character of `text` that character `at` of `read(text)` came
        from: marks are gone from it and ß is two letters, so the places
        differ. Skips ahead in long steps, then short ones."""
        pos = 0
        for step in (65536, 256, 1):
            while (n := len(self.read(text[pos:pos + step]))) <= at:
                pos, at = pos + step, at - n
        return pos


# The full text tables read past accents and case themselves, but a mark parts a
# word in two there: O’Brien is `o brien`, and Hartley's is `hartley s`, like
# `Hartley]] [[s-…`. (Not the keyboard's double quotation mark, which starts or
# ends a phrase in a question to them.)
_MARK = '[' + TYPED_MARKS.replace('"', '') + ']'
_WORD = re.compile(rf'{_MARK}*\w(?:\w|{_MARK})*')
_WORD_WITH_MARK = re.compile(rf'[^\W_]+(?:{_MARK}+[^\W_]+)+')
# O'Brien, D’Angelo and LHeureux: a name some pages write with a mark and some without.
_NAME_WITH_MARK = re.compile(rf'([odl]){_MARK}*([^\W\d_]{{3,}})', re.I)


def _as_written(word: str) -> re.Pattern | None:
    """A word that a full text table reads as two (Hartley's, O’Brien, and OBrien
    since the page may have O’Brien), as a page may write it: its pieces one
    character apart at most. None for any other word."""
    name = _NAME_WITH_MARK.fullmatch(word)
    pieces = [re.escape(fold_typed(p)) for p in (name.groups() if name else re.split(_MARK, word)) if p]
    if len(pieces) < 2:
        return None
    # The letters stand before the test for the start of a word: far faster.
    pieces[0] += rf'(?<![^\W_]{pieces[0]})'
    return re.compile(r'\W?'.join(pieces) + r'(?![^\W_])')


def _full_text_hits(conn: sqlite3.Connection, table: str, column: int, snippet: str,
                    query: str) -> sqlite3.Cursor:
    """The passages of a full text table that hold what was typed, each as
    (path, the words around it, the whole of `column`).

    Words alone may stand anywhere in a passage. Any other question is asked
    as it is typed (`Hartley OR Cole`, a phrase in quotation marks). What the
    table can't read is asked again with the words that hold a mark in
    quotation marks (`O'Brien AND Müller`), and then as one phrase, so the
    words of `Hartley, Thomas`, `Thomas E. Hartley` and `p. 12` stand together.
    A word with a mark counts only where the page has it (`_as_written`)."""
    query = unicodedata.normalize('NFC', query)
    words = query.split()
    if {'AND', 'OR', 'NOT'}.isdisjoint(words) and all(map(_WORD.fullmatch, words)):
        asks = [' AND '.join(
            f'("{name[1]}{name[2]}" OR "{name[1]} {name[2]}")'
            if (name := _NAME_WITH_MARK.fullmatch(word)) else f'"{word}"' for word in words)]
    else:
        asks = [query, _WORD_WITH_MARK.sub(r'"\g<0>"', query), '"' + query.replace('"', '""') + '"']
        # With OR, NOT or a star a passage need not hold every word, or not whole.
        words = [] if re.search(r'\b(OR|NOT)\b|\*', query) else _WORD_WITH_MARK.findall(query)
    names = [c[0] for c in conn.execute(f'SELECT * FROM {table} LIMIT 0').description]
    sql = (f'SELECT path, snippet({table}, {column}, {snippet}), {names[column]} '
           f'FROM {table} WHERE {table} MATCH ?')
    if written := list(filter(None, map(_as_written, words))):
        def holds(*columns: str | None) -> bool:
            # As it stands or, more slowly, with its accents off.
            text = '\n'.join(filter(None, columns))
            return all(word.search(text.lower()) or word.search(fold_typed(text)) for word in written)
        conn.create_function('as_written', -1, holds)
        sql += f' AND as_written({", ".join(names)})'
    for ask in asks:
        try:
            return conn.execute(sql, (ask,))
        except sqlite3.OperationalError:
            if ask is asks[-1]:
                raise


# ── Marking a hit that came from an unchecked machine reading ────────────────
# The coverage note above is a caveat on the whole search. This one is a caveat
# on a single line of it, and it has to be: one search can return a transcript a
# human has compared to the scan and a transcript no one has ever looked at, and
# the difference between those two results is the whole question of whether the
# hit is evidence. #46 closed "the search cannot see"; an unchecked transcript is
# the same hole facing the other way - it does not return silence, it returns
# confident hits, and nobody re-examines a question they believe is answered.
#
# The label rides on the result line so it cannot be missed while skimming; the
# sentence explaining it prints ONCE, after the results, because ten identical
# paragraphs between ten hits would bury exactly the results it is warning about.
_UNCHECKED_LABEL = '[unchecked AI transcript]'
_UNCHECKED_NOTE = (
    'Note: [unchecked AI transcript] marks words a computer wrote that no '
    'one has checked yet. The record itself is the evidence: read it before '
    'you rely on those words. '
    '`fha find <S-id>` lists which files a source has.'
)


def _indexed_transcript_paths(conn: sqlite3.Connection | None) -> set[str]:
    """The paths `fha index` loaded into transcripts_fts, for the regex pass.

    The FTS pass knows a hit came from a transcript because it queried the
    transcript table. The re.search pass that follows it does not: it walks the
    documents root for `.md`/`.txt` and a transcript companion looks the same as
    any other text file there. FTS MATCH and a substring regex do not agree on
    what matches (a partial word matches one and not the other), so a transcript
    really can be found only by the second pass - and it would then print
    unmarked.

    One cheap key-column query answers it. Reading the roles out of
    `source_files` would work too, but this is the set `fha index` actually
    loaded, which is the set whose text the marker rule is defined over.
    """
    if conn is None:
        return set()
    try:
        return {row[0] for row in conn.execute(
            'SELECT DISTINCT path FROM transcripts_fts') if row[0]}
    except sqlite3.Error:
        return set()   # old-schema or damaged index: the search still runs


# More unread saved pages than this and the search says it is reading them.
_FIRST_READ_NOTE_AT = 20


def _match_context(text: str, start: int, end: int) -> str:
    """The words around a match at `text[start:end]`, as one short line for
    the result list.

    A record keeps its lines short, so its matching line is the context. A web
    page's visible text or a site's data can be one very long line, where the
    first 120 characters would show the page's menu and not the match, so a
    long line is cut to a window around the match instead.
    """
    line_start = text.rfind('\n', 0, start) + 1
    line_end = text.find('\n', end)
    if line_end == -1:
        line_end = len(text)
    if line_end - line_start <= 120:
        return text[line_start:line_end].strip()
    start = max(line_start, start - 50)
    return text[start:min(line_end, start + 120)].strip()


def _find_text(
    query: str,
    archive_root: Path,
    fha_config: dict,
    conn: sqlite3.Connection | None,
) -> int:
    """
    Search records and notes for query text, plus photo captions when available.

    When the index is fresh: query notes_fts and transcripts_fts (transcript
    and extracted-text companions) first, then read the files themselves to
    catch anything the FTS tables may not cover (e.g. a fresh lint-only run
    without FTS populated). That pass finds the words as typed, or else in
    another spelling (`_Typed`: O'Brien, O’Brien, OBrien; Muller, Müller).

    When the index is absent: the files only.

    Either way the result carries the coverage note (_searchable_text_note):
    the sources whose files this search cannot read inside are counted and
    named as a number, so a null result is never mistaken for a negative
    finding and a handful of hits is never mistaken for the whole story.

    And a hit whose matching text came from a transcript no human has checked
    against the image carries its own per-line mark (_UNCHECKED_LABEL). Only the
    transcript surfaces can earn it: a match in a record body or a claim value
    is a match on what someone wrote down, not on a machine's reading of a
    picture, and marking those would train the reader to ignore the mark.

    Design decision D7 (TOOLING §4a): photo captions ARE searched when
    .cache/photos.sqlite is verifiably fresh (DB present, schema OK, newer than
    the photos root).  When the photoindex is absent/stale/unreadable, captions
    are skipped and an explicit note tells the user why.
    """
    # (relative path, context snippet, matched unchecked machine-read text)
    hits: list[tuple[str, str, bool]] = []
    seen_paths: set[str] = set()
    transcript_paths = _indexed_transcript_paths(conn)

    # FTS queries from the index
    if conn is not None:
        try:
            # FTS5 snippet: 32 tokens, mark matches with [...]
            for rel, context, _text in _full_text_hits(
                    conn, 'notes_fts', 1, "'[', ']', '…', 32", query):
                # Registry place notes share one physical file: every place's
                # notes row carries the path places/places.yaml, so a word
                # matching several places' notes is still ONE file hit here
                # (the ranked JSON search already dedupes by path the same
                # way).
                if rel in seen_paths:
                    continue
                # notes_fts is record prose and note bodies - what a person
                # wrote down. Never a machine's reading of a picture.
                hits.append((rel, context, False))
                seen_paths.add(rel)
            # transcripts_fts carries the companion's whole text, so the marker
            # state is decided from the row already in hand - no file is opened
            # to answer it.
            for rel, context, text in _full_text_hits(
                    conn, 'transcripts_fts', 2, "'[', ']', '…', 32", query):
                if rel not in seen_paths:
                    hits.append((rel, context, transcript_text_is_unchecked(text)))
                    seen_paths.add(rel)
        except Exception:
            pass   # FTS tables absent (index built without note content) - fall through

    # Then the files of all record directories.
    # The documents root is read for every plain-text kind a source can hold
    # (_lib.TEXT_SEARCH_SUFFIXES): transcripts, a family tree exported as a
    # GEDCOM, a captured page's saved copy and a site's data (#316). Without
    # that, a name that appears only in the tree export comes back "not found"
    # with no hint that the tree was never read.
    # Resolve the documents root via fha.yaml 'roots:' so external asset roots work.
    doc_root_raw = (fha_config or {}).get('roots', {}).get('documents')
    if doc_root_raw:
        doc_root_p = Path(str(doc_root_raw))
        docs_root = doc_root_p if doc_root_p.is_absolute() else archive_root / doc_root_p
    else:
        docs_root = archive_root / 'documents'

    typed = _Typed(query)

    def words_around(text: str) -> str | None:
        """The words around the first place that holds what was typed, or None."""
        place = typed.find(text)
        return _match_context(text, *place) if place else None

    scan_dirs = [
        (archive_root / 'sources', ('*.md',)),
        (archive_root / 'people',  ('*.md',)),
        (archive_root / EVENTS_DIR, ('*.md',)),   # "Hartley-Cole wedding": FTS rejects the hyphen
        (archive_root / 'notes',   ('*.md',)),
        (docs_root,               tuple(f'*{s}' for s in sorted(TEXT_SEARCH_SUFFIXES))),
    ]
    # Same error seam as the id scan: this pass IS the answer when the index is
    # absent, and a folder that will not list turns "no results" into a wrong
    # answer the human has no way to question.
    text_unreadable: list[Path] = []
    text_on_error = unreadable_dir_recorder(text_unreadable)
    page_cache: PageTextCache | None = None   # opened on the first saved page
    for scan_dir, globs in scan_dirs:
        if not scan_dir.is_dir():
            continue
        suffixes = tuple(g.lstrip('*').lower() for g in globs)
        # The documents root without its `_set-aside/` folder (SPEC §12.1).
        walk = walk_documents if scan_dir == docs_root else walk_files
        files = sorted(
            f for f in walk(scan_dir, on_error=text_on_error)
            if f.name.lower().endswith(suffixes)
        )
        pages = [f for f in files if is_markup_text_file(f)]
        if pages:
            if page_cache is None:
                page_cache = PageTextCache(archive_root)
            unread = sum(1 for f in pages if not page_cache.is_fresh(f))
            if unread > _FIRST_READ_NOTE_AT:
                # Say so before the wait, so a long first search does not
                # look like a hang. `fha index` normally does this reading.
                print(f'Reading {unread} saved web pages for the first time; '
                      'later searches are fast.', file=sys.stderr, flush=True)
        for p in files:
            # `rel` is the line printed, and for a record or note it is also
            # the name notes_fts keys it by (`str(relative_to)`, this
            # platform's slashes). A documents-root file prints with forward
            # slashes, like the transcript hits above, or as its absolute
            # path when the documents root is on another drive.
            if scan_dir == docs_root:
                try:
                    rel = p.relative_to(archive_root).as_posix()
                except ValueError:
                    rel = str(p)
            else:
                rel = str(p.relative_to(archive_root))
            if rel in seen_paths:
                continue
            try:
                # A saved page is read by what it shows and a site's data by
                # its values (_lib.read_searchable_text), so a search never
                # matches a tag, a script or a field name. A page's text comes
                # from the page cache, so it is parsed once, not every search.
                if is_markup_text_file(p):
                    if page_cache is None:
                        page_cache = PageTextCache(archive_root)
                    text = page_cache.text(p)
                else:
                    text = read_searchable_text(p)
                context = words_around(text)
                if context is not None:
                    # The index keys a transcript by its alias-form path
                    # ('documents/charts/…', forward slashes) whichever drive
                    # the documents root is on. path_to_alias gives that name,
                    # so a transcript the full-text pass above already listed
                    # is not listed a second time under its disk path, and an
                    # archive whose documents live on another drive gets the
                    # same marker as one that keeps them inside.
                    key = rel
                    if scan_dir == docs_root:
                        key = path_to_alias(
                            p, 'documents', fha_config or {}, archive_root)
                        if key in seen_paths:
                            continue
                    # The transcript's own text is already in hand from the read
                    # above, so deciding the marker state costs nothing extra.
                    unchecked = (
                        key in transcript_paths
                        and transcript_text_is_unchecked(text))
                    hits.append((rel, context, unchecked))
                    seen_paths.update((rel, key))
            except OSError:
                pass
    if page_cache is not None:
        page_cache.close()

    # Place pages (SPEC §15): the owner's own words about Fairview, never the
    # lists the tools keep on the page, so a name that is only in a list is
    # not a hit here. Each hit says which place the page is for.
    page_places: dict[str, str] = {}
    pages = place_page_files(archive_root)
    if pages:
        registry_rows, _problem = read_places_registry(archive_root)
        place_names = {normalize_id(str(r.get('id', ''))): str(r.get('name') or '').strip()
                       for r in registry_rows}
        for p in pages:
            rel = str(p.relative_to(archive_root))
            lid = place_page_id(p)
            page_places[rel] = place_names.get(lid) or fmt_id_display(lid)
            if rel in seen_paths:
                continue
            try:
                text = place_page_search_text(p.read_text(encoding='utf-8', errors='ignore'))
            except OSError:
                continue
            context = words_around(text)
            if context is not None:
                hits.append((rel, context, False))
                seen_paths.add(rel)

    # places/places.yaml is the record store for places (TOOLING) but isn't a
    # directory of .md files like the scan_dirs above, so it needs its own pass.
    places_path = archive_root / 'places' / 'places.yaml'
    if places_path.is_file():
        rel = str(places_path.relative_to(archive_root))
        if rel not in seen_paths:
            try:
                text = places_path.read_text(encoding='utf-8', errors='ignore')
                context = words_around(text)
                if context is not None:
                    hits.append((rel, context, False))
                    seen_paths.add(rel)
            except OSError:
                pass

    # Photo captions: search photo_fts only when the photo index is verifiably
    # fresh (DB present, schema OK, newer than the photos root). When it is
    # absent/stale/unreadable we skip and say so explicitly - never silently.
    photo_note: str | None = None
    photo_status, _ = photoindex_status(archive_root, fha_config)
    if photo_status == 'fresh':
        try:
            pconn = sqlite3.connect(str(archive_root / '.cache' / 'photos.sqlite'))
            pconn.row_factory = sqlite3.Row
            try:
                for path, context, _text in _full_text_hits(
                        pconn, 'photo_fts', 2, "'[', ']', '…', 32", query):
                    # A caption is kept searchable after its photo leaves the
                    # disk - that is the whole point of reconcile's MISSING:
                    # row - so the hit is real and belongs in the results.
                    # Show the path the photo had, marked, rather than the
                    # internal key: 'MISSING:photos/…' is not a path anyone
                    # can act on.
                    if _is_missing_key(path):
                        rel = f'[photo] {_live_alias(path)} (not on disk)'
                    else:
                        rel = f'[photo] {path}'
                    if rel not in seen_paths:
                        # A caption is what a person wrote about a photo, not a
                        # reading of what the photo says.
                        hits.append((rel, context, False))
                        seen_paths.add(rel)
            finally:
                pconn.close()
        except sqlite3.OperationalError:
            photo_note = ('Note: photo captions not searched, because the photo index could '
                          'not be read. Rebuild it with fha photoindex.')
    elif photo_status == 'stale':
        photo_note = 'Note: photo captions not searched - photo index is stale; run fha photoindex.'
    elif photo_status == 'unreadable':
        photo_note = 'Note: photo captions not searched - photo index is unreadable; rebuild with fha photoindex.'
    else:  # 'absent'
        photo_note = 'Note: photo captions not searched - run fha photoindex to include.'

    if not hits:
        print(f'No results for: {query!r}')
        if photo_note:
            print(photo_note)
        # The coverage caveat prints on a miss AND on a hit - see
        # _searchable_text_note. This is the miss.
        text_note = _searchable_text_note(conn, found_something=False)
        if text_note:
            print(text_note)
        _print_unseen_folders(text_unreadable, archive_root, found_something=False)
        return EXIT_WARNINGS if text_unreadable else EXIT_CLEAN

    print(f'Found {len(hits)} result(s) for: {query!r}')
    for rel_path, context, unchecked in hits:
        label = f'  {_UNCHECKED_LABEL}' if unchecked else ''
        if rel_path in page_places:
            label += f'  (the page for {page_places[rel_path]})'
        print(f'\n  {rel_path}{label}')
        if context:
            print(f'    … {context} …')
    if any(unchecked for _rel, _context, unchecked in hits):
        print(f'\n{_UNCHECKED_NOTE}')
    if photo_note:
        print(f'\n{photo_note}')
    text_note = _searchable_text_note(conn, found_something=True)
    if text_note:
        print(f'\n{text_note}')
    _print_unseen_folders(text_unreadable, archive_root, found_something=True)

    return EXIT_WARNINGS if text_unreadable else EXIT_CLEAN


# ── --related: neighborhood queries over the relational index ────────

# Unlike _open_index (used by find_by_id, which can fall back to a tree
# scan), --related's joins across relationships/claim_links/claim_persons
# have no meaningful tree-scan equivalent - a missing or incompatible index
# is a hard error (caller returns exit 3), so --related uses _lib's shared
# open_index_db (same as xref.py/cooccur.py) instead of the quieter
# _open_index above. A stale index still warns but is queried, since
# --related is read-only and a slightly stale index is more useful than no
# answer at all.
_RELATED_REQUIRED_TABLES = (
    'persons', 'sources', 'claims', 'claim_persons', 'claim_links',
    'relationships', 'places', 'source_people', 'hypotheses',
)


def _overlap_clause(start_col: str, end_col: str) -> str:
    """
    SQL predicate for "this row's [start_col, end_col] range overlaps the
    caller's date_bounds", with both ends NULL-and-empty-string safe.

    index.py stores an undated claim's date_min/date_max as '' (not the
    unbounded sentinel edtf_bounds() would return for None) - see TOOLING
    §1 / edtf_bounds docstring. A raw `end_col >= ?` comparison would treat
    '' as the lowest possible value and exclude every undated row from a
    --date filter; the explicit '' / NULL checks restore the intended
    "undated = unbounded" semantics for the relational queries here.
    """
    return (
        f"({start_col} IS NULL OR {start_col} = '' OR {start_col} <= ?) "
        f"AND ({end_col} IS NULL OR {end_col} = '' OR {end_col} >= ?)"
    )


def _person_cooccur_neighbors(
    conn: sqlite3.Connection,
    pid: str,
    exclude_others: set[str],
    date_bounds: tuple[str, str] | None,
) -> list[dict]:
    """
    Other persons sharing a source with pid that have no existing
    relationship edge - the person-pair half of TOOLING §4a's "people tied by
    ... co-occurrence" bullet, narrowed to one person's neighborhood.

    This duplicates cooccur.py's person co-occurrence grouping logic
    (TOOLING §690) rather than importing it - tools never import other tools.

    When date_bounds is set, only claim_persons participation is considered:
    each row carries a date via its backing claim, but source_people (a
    source's optional frontmatter `people:` list) has no per-claim date, so
    it's excluded from the date-filtered path rather than silently treated
    as always-in-range.
    """
    persons_by_source: dict[str, set[str]] = {}
    sources_for_pid: set[str] = set()

    if date_bounds:
        rows = conn.execute(
            f'''
            SELECT DISTINCT c.source_id AS source_id, cp.person_id AS person_id
            FROM claims c JOIN claim_persons cp ON cp.claim_id = c.id
            WHERE (c.status = 'accepted' OR (c.status = 'suggested' AND COALESCE(c.reviewed, '') != ''))
              AND {_overlap_clause('c.date_min', 'c.date_max')}
            ''',
            (date_bounds[1], date_bounds[0]),
        ).fetchall()
    else:
        rows = list(conn.execute(
            '''
            SELECT DISTINCT c.source_id AS source_id, cp.person_id AS person_id
            FROM claims c JOIN claim_persons cp ON cp.claim_id = c.id
            WHERE (c.status = 'accepted' OR (c.status = 'suggested' AND COALESCE(c.reviewed, '') != ''))
            '''
        )) + list(conn.execute('SELECT source_id, person_id FROM source_people'))

    # Copies of one record (`copy_of:`) are one shared source (SPEC §8.5).
    copies = source_copy_groups(conn)
    for row in rows:
        key = copies.get(row['source_id'], row['source_id'])
        persons_by_source.setdefault(key, set()).add(row['person_id'])
        if row['person_id'] == pid:
            sources_for_pid.add(key)

    counts: dict[str, int] = {}
    for sid in sources_for_pid:
        for other in persons_by_source.get(sid, ()):
            if other == pid or other in exclude_others:
                continue
            counts[other] = counts.get(other, 0) + 1

    out = [{'other_id': oid, 'source_count': n} for oid, n in counts.items()]
    out.sort(key=lambda c: (-c['source_count'], c['other_id']))
    return out


def _person_places(
    conn: sqlite3.Connection, pid: str, date_bounds: tuple[str, str] | None
) -> list[dict]:
    """
    Places this person's claims name, ranked by claim frequency
    (TOOLING §4a "places they recur in"). Grouped on structured place_id
    when present, else normalized place_text - same precedence cooccur.py's
    shared-place detector uses, so the two tools agree on what counts as
    "the same place."
    """
    # Same accepted/parked gate as _person_cooccur_neighbors and
    # _person_org_hubs use - without it, `suggested`/`rejected` draft
    # placed claims silently get promoted into the person's place ranking.
    sql = '''
        SELECT c.place_id, c.place_text
        FROM claims c JOIN claim_persons cp ON cp.claim_id = c.id
        WHERE cp.person_id = ?
          AND (c.status = 'accepted' OR (c.status = 'suggested' AND COALESCE(c.reviewed, '') != ''))
          AND ((c.place_id IS NOT NULL AND c.place_id != '')
               OR (c.place_text IS NOT NULL AND c.place_text != ''))
    '''
    params: list = [pid]
    if date_bounds:
        sql += ' AND ' + _overlap_clause('c.date_min', 'c.date_max')
        params += [date_bounds[1], date_bounds[0]]

    counts: dict[str, dict] = {}
    for row in conn.execute(sql, params):
        key = (row['place_id'] or '').strip().lower() or normalize_place_text(row['place_text'])
        if not key:
            continue
        entry = counts.setdefault(key, {'label': row['place_text'] or row['place_id'], 'count': 0})
        entry['count'] += 1

    out = list(counts.values())
    out.sort(key=lambda p: (-p['count'], p['label'] or ''))
    return out


def _person_org_hubs(
    conn: sqlite3.Connection, pid: str, date_bounds: tuple[str, str] | None
) -> list[dict]:
    """
    Recurring occupation/military/membership affiliations this person shares
    with at least one other person - TOOLING §4a's "shared entities ...
    ranked by how many others share each" bullet.

    Duplicates cooccur.py's (category, normalized value) grouping for org/
    entity recurrence (occupation and military are direct categories;
    membership rides the subtype of event/note claims), filtered to hubs
    that include pid.

    With a date window, the same overlap predicate the rest of the
    neighborhood uses (`_overlap_clause` on `date_min/date_max`) narrows
    affiliations - otherwise a person's 1880 job would still parade their
    1950 club membership in `fha find --related P-… --date 1880`.
    """
    sql = '''
        SELECT c.type, c.subtype, c.value, cp.person_id
        FROM claims c JOIN claim_persons cp ON cp.claim_id = c.id
        WHERE (c.status = 'accepted' OR (c.status = 'suggested' AND COALESCE(c.reviewed, '') != ''))
          AND (c.negated IS NULL OR c.negated = 0)
          AND (c.type IN ('occupation', 'military')
               OR (c.type IN ('event', 'note') AND LOWER(COALESCE(c.subtype, '')) = 'membership')
               OR (c.type = 'relationship' AND LOWER(COALESCE(c.subtype, '')) = 'member-of'))
    '''
    params: list = []
    if date_bounds:
        sql += ' AND ' + _overlap_clause('c.date_min', 'c.date_max')
        params += [date_bounds[1], date_bounds[0]]
    rows = conn.execute(sql, params).fetchall()

    groups: dict[tuple[str, str], dict] = {}
    for row in rows:
        category = row['type'] if row['type'] in ('occupation', 'military') else 'membership'
        label = (row['value'] or '').strip()
        # occupation/military values follow the documented "role, entity"
        # convention (SPEC §8.4) - split on the FIRST comma so an entity name
        # that itself contains a comma stays intact (same rule as cooccur.py).
        if category in ('occupation', 'military') and ',' in label:
            label = label.split(',', 1)[1].strip()
        normalized = normalize_place_text(label)
        if not normalized:
            continue
        key = (category, normalized)
        group = groups.setdefault(key, {'label': label, 'category': category, 'persons': set()})
        group['persons'].add(row['person_id'])

    out = []
    for group in groups.values():
        if pid in group['persons'] and len(group['persons']) > 1:
            others = sorted(p for p in group['persons'] if p != pid)
            out.append({'label': group['label'], 'category': group['category'], 'others': others})
    out.sort(key=lambda h: (-len(h['others']), h['label']))
    return out


def _person_source_count(
    conn: sqlite3.Connection,
    pid: str,
    date_bounds: tuple[str, str] | None = None,
) -> int:
    """Distinct sources naming pid, via claim_persons (claims) or source_people (frontmatter).

    With a date window, only the claim-backed half is counted (with the same
    `_overlap_clause` the rest of the neighborhood uses) - source_people is a
    frontmatter-level list with no date and can't be filtered, so a person's
    1880 source count would otherwise still include a 1950-only source whose
    frontmatter merely names them.
    """
    if date_bounds is not None:
        rows = conn.execute(
            f'''
            SELECT DISTINCT c.source_id AS sid
            FROM claims c JOIN claim_persons cp ON cp.claim_id = c.id
            WHERE cp.person_id = ?
              AND {_overlap_clause('c.date_min', 'c.date_max')}
            ''',
            (pid, date_bounds[1], date_bounds[0]),
        ).fetchall()
    else:
        rows = conn.execute(
            '''
            SELECT DISTINCT c.source_id AS sid
            FROM claims c JOIN claim_persons cp ON cp.claim_id = c.id
            WHERE cp.person_id = ?
            UNION
            SELECT source_id AS sid FROM source_people WHERE person_id = ?
            ''',
            (pid, pid),
        ).fetchall()
    return len(rows)


def _photo_edtf_overlaps(edtf_str: str | None, date_bounds: tuple[str, str]) -> bool:
    """True if a photo's EDTF overlaps the user's `--date` window.

    Undated photos are treated as unbounded (always included), mirroring the
    `_overlap_clause` convention used for claim/relationship rows: a missing
    EDTF means "no documented date," not "definitely outside the window."
    Unparseable EDTF gets the same benefit of the doubt.
    """
    if not edtf_str:
        return True
    try:
        pmin, pmax = edtf_bounds_strict(edtf_str)
    except Exception:
        return True
    lo, hi = date_bounds
    return pmax >= lo and pmin <= hi


# `fha photoindex reconcile` keeps a vanished photo in the catalog under the
# synthetic key 'MISSING:' + its last known path, so its caption, keywords and
# dates outlive the file. photoindex.py owns the rule; it is restated here
# because tools never import tools (TOOLING §15). `find` is a locator, so it
# reads THROUGH the prefix (the path still says where the photo was) but must
# never hand the human a path that cannot be opened without saying so.
_MISSING_PREFIX = 'MISSING:'


def _live_alias(path: str) -> str:
    """The alias a cached photo key names, with any 'MISSING:' prefix off."""
    return path[len(_MISSING_PREFIX):] if path.startswith(_MISSING_PREFIX) else path


def _is_missing_key(path: str) -> bool:
    """True when a cached photo path is reconcile's synthetic missing-file key."""
    return path.startswith(_MISSING_PREFIX)


# One line for the human when any listed photo is off disk. Named once so the
# person and place neighborhoods say it identically.
_MISSING_PHOTO_HINT = (
    '    (not on disk = the catalog still has the photo, the file does not. '
    'Put it back, then run fha photoindex reconcile --with-exif.)'
)


def _photo_locator(
    pconn: sqlite3.Connection, group_id: str | None, primary_path: str,
) -> tuple[str, bool]:
    """Where to tell the human one photo group lives: (path to show, is-missing).

    A group's `primary_path` is whatever file the last full scan picked, and
    reconcile only renames it in place - so the primary of a photo whose front
    scan vanished is a 'MISSING:' key even when the back scan is still sitting
    on disk. Printing that key would be a lie about the group twice over: the
    photo IS locatable, just under another name. So a live member is preferred,
    exactly as the gallery does; only when every member is gone does the last
    known path get printed, flagged, with the fix named alongside.
    """
    if not _is_missing_key(primary_path):
        return (primary_path, False)
    if group_id:
        row = pconn.execute(
            'SELECT path FROM photos WHERE group_id = ? AND path NOT LIKE ? '
            'ORDER BY path LIMIT 1',
            (group_id, f'{_MISSING_PREFIX}%'),
        ).fetchone()
        if row is not None:
            return (row[0], False)
    return (_live_alias(primary_path), True)


def _print_person_photos(
    pid: str,
    archive_root: Path,
    fha_config: dict,
    date_bounds: tuple[str, str] | None,
) -> None:
    """
    Photos tagged to this person via any resolution confidence
    (pid-keyword/face-tag/name-match - photo_people already records the
    winning method per photo). Mirrors _find_person's photo-count lookup but
    lists the group's primary_path so the photos are actually locatable - via
    `_photo_locator`, which prefers a member that is still on disk and flags a
    group that has none.

    Gated on `photoindex_status()` so a stale photos.sqlite - e.g. after a
    name-variant change or photo rename/delete - is reported as stale rather
    than silently surfacing old `photo_people`/`photo_groups` rows that may
    point to renamed people or missing files.

    With `date_bounds`, each candidate group is filtered against
    `photo_groups.edtf_resolved` (which already merges variant EDTF agreement)
    so a 1950 photo doesn't appear in `fha find --related P-… --date 1880`.
    """
    status, _ = photoindex_status(archive_root, fha_config)
    if status == 'absent':
        print('  photos: not indexed (run fha photoindex)')
        return
    if status == 'stale':
        print('  photos: photo index is stale - run fha photoindex')
        return
    if status in ('unreadable', 'old-schema'):
        print('  photos: photo index is unreadable; rebuild with fha photoindex')
        return
    photos_db = archive_root / '.cache' / 'photos.sqlite'
    try:
        pconn = sqlite3.connect(str(photos_db))
        try:
            pconn.row_factory = sqlite3.Row
            rows = pconn.execute(
                '''
                SELECT DISTINCT pg.group_id, pg.primary_path, pg.edtf_resolved
                FROM photo_people pp
                JOIN photos p ON p.path = pp.path
                JOIN photo_groups pg ON pg.group_id = p.group_id
                WHERE pp.person_ref = ?
                ''',
                (pid,),
            ).fetchall()
            if date_bounds is not None:
                rows = [
                    r for r in rows
                    if _photo_edtf_overlaps(r['edtf_resolved'], date_bounds)
                ]
            listed = [
                _photo_locator(pconn, r['group_id'], r['primary_path'])
                for r in rows
            ]
        finally:
            pconn.close()
    except Exception:
        print('  photos: not indexed (run fha photoindex)')
        return
    if listed:
        print(f'  photos ({len(listed)}):')
        for path_text, gone in listed[:10]:
            print(f'    {path_text}' + ('   (not on disk)' if gone else ''))
        if any(gone for _path, gone in listed[:10]):
            print(_MISSING_PHOTO_HINT)
    else:
        print('  photos: none')


def _related_person(
    pid: str,
    conn: sqlite3.Connection,
    archive_root: Path,
    fha_config: dict,
    date_bounds: tuple[str, str] | None,
) -> int:
    """Print a P-id's neighborhood: relationship edges, co-occurrence, places, shared affiliations, sources, photos."""
    person = conn.execute('SELECT id, name FROM persons WHERE id = ?', (pid,)).fetchone()
    if person is None:
        print(f'{pid}: not found in index.')
        return EXIT_WARNINGS

    print(f"{pid}'s world  [{person['name']}]")
    names = {row['id']: row['name'] for row in conn.execute('SELECT id, name FROM persons')}

    if date_bounds:
        # Filter on the edge's own date_start/date_end, not the originating
        # claim's date_min/date_max: for spouse edges, date_end is backfilled
        # from a later divorce/death claim (TOOLING §relationships) and can
        # extend well past the marriage claim's own narrow date bounds. NULL
        # means open-ended (no divorce/death recorded yet).
        edge_rows = conn.execute(
            f'''
            SELECT r.rel, r.other_id, COUNT(DISTINCT c.source_id) AS source_count,
                   GROUP_CONCAT(DISTINCT c.source_id) AS source_ids
            FROM relationships r JOIN claims c ON c.id = r.claim_id
            WHERE r.person_id = ?
              AND {_overlap_clause('r.date_start', 'r.date_end')}
            GROUP BY r.rel, r.other_id
            ORDER BY r.rel, r.other_id
            ''',
            (pid, date_bounds[1], date_bounds[0]),
        ).fetchall()
    else:
        edge_rows = conn.execute(
            '''
            SELECT r.rel, r.other_id, COUNT(DISTINCT c.source_id) AS source_count,
                   GROUP_CONCAT(DISTINCT c.source_id) AS source_ids
            FROM relationships r LEFT JOIN claims c ON c.id = r.claim_id
            WHERE r.person_id = ?
            GROUP BY r.rel, r.other_id
            ORDER BY r.rel, r.other_id
            ''',
            (pid,),
        ).fetchall()

    if edge_rows:
        # Copies of one record (`copy_of:`) count as one source (SPEC §8.5).
        copies = source_copy_groups(conn)
        print('  relationships:')
        for r in edge_rows:
            other_name = names.get(r['other_id'], r['other_id'])
            n = r['source_count']
            if copies:
                n = len({copies.get(s, s) for s in (r['source_ids'] or '').split(',') if s})
            print(f"    {r['rel']}: {other_name} [{r['other_id']}] - {n} source(s)")
    else:
        print('  relationships: none')

    # Existing edges exclude a candidate from co-occurrence regardless of the
    # date window - a confirmed relationship doesn't stop being confirmed
    # just because this particular time slice predates the backing claim.
    all_edge_others = {
        row['other_id'] for row in
        conn.execute('SELECT other_id FROM relationships WHERE person_id = ?', (pid,))
    }
    cooccur_rows = _person_cooccur_neighbors(conn, pid, all_edge_others, date_bounds)
    if cooccur_rows:
        print('  co-occurring persons (no relationship edge yet):')
        for c in cooccur_rows[:10]:
            other_name = names.get(c['other_id'], c['other_id'])
            print(f"    {other_name} [{c['other_id']}] - {c['source_count']} shared source(s)")
    else:
        print('  co-occurring persons: none')

    place_rows = _person_places(conn, pid, date_bounds)
    if place_rows:
        print('  places (by claim frequency):')
        for p in place_rows[:10]:
            print(f"    {p['label']} - {p['count']} claim(s)")
    else:
        print('  places: none')

    hub_rows = _person_org_hubs(conn, pid, date_bounds)
    if hub_rows:
        print('  shared affiliations:')
        for h in hub_rows:
            others = ', '.join(f"{names.get(o, o)} [{o}]" for o in h['others'][:5])
            print(f"    {h['label']} [{h['category']}] - also: {others}")
    else:
        print('  shared affiliations: none')

    print(f'  sources: {_person_source_count(conn, pid, date_bounds)}')
    _print_person_photos(pid, archive_root, fha_config, date_bounds)

    return EXIT_CLEAN


def _print_place_photos(
    place: sqlite3.Row,
    archive_root: Path,
    fha_config: dict,
    date_bounds: tuple[str, str] | None,
) -> None:
    """
    Photos geotagged within ~0.002 degrees of the place's coords
    (roughly 200m at mid-latitudes - TOOLING §4a "photos geotagged within
    it"). Coordinate-only proximity; a place with no within: children and no
    coords simply has no photo neighborhood to report.

    Same `photoindex_status()` gating as `_print_person_photos` so stale GPS
    rows (after photos move or get re-geotagged) aren't surfaced silently.
    A photo whose file has gone missing is still part of this place's story -
    the archive knows a picture was taken here - so it is listed through
    `_photo_locator` (live member preferred, "(not on disk)" when there is
    none) rather than dropped.

    With `date_bounds`, each photo is filtered against its own `photos.edtf`
    via `_photo_edtf_overlaps`, so a 1950 photo near the place doesn't appear
    in a 1880 slice.
    """
    if place['lat'] is None or place['lon'] is None:
        print('  photos: place has no coordinates')
        return
    status, _ = photoindex_status(archive_root, fha_config)
    if status == 'absent':
        print('  photos: not indexed (run fha photoindex)')
        return
    if status == 'stale':
        print('  photos: photo index is stale - run fha photoindex')
        return
    if status in ('unreadable', 'old-schema'):
        print('  photos: photo index is unreadable; rebuild with fha photoindex')
        return
    photos_db = archive_root / '.cache' / 'photos.sqlite'
    try:
        pconn = sqlite3.connect(str(photos_db))
        try:
            pconn.row_factory = sqlite3.Row
            rows = pconn.execute(
                '''
                SELECT DISTINCT pg.group_id, pg.primary_path,
                       COALESCE(pg.edtf_resolved, p.edtf) AS edtf
                FROM photos p JOIN photo_groups pg ON pg.group_id = p.group_id
                WHERE p.gps_lat IS NOT NULL AND p.gps_lon IS NOT NULL
                  AND ABS(p.gps_lat - ?) <= 0.002 AND ABS(p.gps_lon - ?) <= 0.002
                ''',
                (place['lat'], place['lon']),
            ).fetchall()
            if date_bounds is not None:
                rows = [r for r in rows if _photo_edtf_overlaps(r['edtf'], date_bounds)]
            listed = [
                _photo_locator(pconn, r['group_id'], r['primary_path'])
                for r in rows
            ]
        finally:
            pconn.close()
    except Exception:
        print('  photos: not indexed (run fha photoindex)')
        return
    if listed:
        print(f'  photos near coords ({len(listed)}):')
        for path_text, gone in listed[:10]:
            print(f'    {path_text}' + ('   (not on disk)' if gone else ''))
        if any(gone for _path, gone in listed[:10]):
            print(_MISSING_PHOTO_HINT)
    else:
        print('  photos near coords: none')


def _related_place(
    lid: str,
    conn: sqlite3.Connection,
    archive_root: Path,
    fha_config: dict,
    date_bounds: tuple[str, str] | None,
) -> int:
    """Print an L-id's neighborhood: claims naming it, people ranked by frequency, sources, micro-places, photos."""
    place = conn.execute(
        'SELECT id, name, hierarchy, lat, lon, within FROM places WHERE id = ?', (lid,)
    ).fetchone()
    if place is None:
        print(f'{lid}: not found in index.')
        return EXIT_WARNINGS

    print(f"{lid}'s world  [{place['name']}]")

    sql = '''
        SELECT c.id, c.type, c.value, c.status, c.date_edtf, c.source_id,
               GROUP_CONCAT(DISTINCT cp.person_id) AS persons
        FROM claims c LEFT JOIN claim_persons cp ON cp.claim_id = c.id
        WHERE c.place_id = ?
    '''
    params: list = [lid]
    if date_bounds:
        sql += ' AND ' + _overlap_clause('c.date_min', 'c.date_max')
        params += [date_bounds[1], date_bounds[0]]
    sql += ' GROUP BY c.id ORDER BY ' + claim_date_order_sql('c')
    claim_rows = conn.execute(sql, params).fetchall()

    if claim_rows:
        print(f'  claims ({len(claim_rows)}):')
        for c in claim_rows:
            date_str = f"  {c['date_edtf']}" if c['date_edtf'] else ''
            value_preview = c['value'][:60] + ('…' if len(c['value']) > 60 else '')
            print(f"    {c['id']}  {c['type']}{date_str}: {value_preview}  [{c['status']}]")
    else:
        print('  claims: none')

    person_freq: dict[str, int] = {}
    source_ids: set[str] = set()
    for c in claim_rows:
        source_ids.add(c['source_id'])
        if c['persons']:
            for p in c['persons'].split(','):
                person_freq[p] = person_freq.get(p, 0) + 1

    if person_freq:
        names = {row['id']: row['name'] for row in conn.execute('SELECT id, name FROM persons')}
        print('  people (by frequency):')
        for pid, n in sorted(person_freq.items(), key=lambda kv: (-kv[1], kv[0]))[:10]:
            print(f"    {names.get(pid, pid)} [{pid}] - {n} claim(s)")
    else:
        print('  people: none')

    print(f'  sources: {len(source_ids)}')

    micro = conn.execute('SELECT id, name FROM places WHERE within = ?', (lid,)).fetchall()
    if micro:
        print('  micro-places:')
        for m in micro:
            print(f"    {m['name']} [{m['id']}]")
    else:
        print('  micro-places: none')

    _print_place_photos(place, archive_root, fha_config, date_bounds)

    return EXIT_CLEAN


def _related_source(
    sid: str,
    conn: sqlite3.Connection,
    date_bounds: tuple[str, str] | None,
) -> int:
    """Print an S-id's neighborhood: claims by status, persons, places, linked sources, sibling sources."""
    source = conn.execute(
        'SELECT id, title, repository FROM sources WHERE id = ?', (sid,)
    ).fetchone()
    if source is None:
        kept = merged_source_holder(conn, sid)
        if kept is not None:
            print(_merged_source_line(sid, kept))
            return _related_source(kept, conn, date_bounds)
        print(f'{sid}: not found in index.')
        return EXIT_WARNINGS

    print(f"{sid}'s world  [{source['title']}]")

    sql = 'SELECT id, status FROM claims WHERE source_id = ?'
    params: list = [sid]
    if date_bounds:
        sql += ' AND ' + _overlap_clause('date_min', 'date_max')
        params += [date_bounds[1], date_bounds[0]]
    claim_rows = conn.execute(sql, params).fetchall()

    by_status: dict[str, int] = {}
    for c in claim_rows:
        by_status[c['status']] = by_status.get(c['status'], 0) + 1
    print('  claims: ' + (', '.join(f'{k}: {v}' for k, v in sorted(by_status.items())) or 'none'))

    claim_ids = [c['id'] for c in claim_rows]
    persons: set[str] = set()
    places: set[str] = set()
    if claim_ids:
        placeholders = ','.join('?' * len(claim_ids))
        for row in conn.execute(
            f'SELECT DISTINCT person_id FROM claim_persons WHERE claim_id IN ({placeholders})', claim_ids
        ):
            persons.add(row['person_id'])
        for row in conn.execute(
            f'SELECT place_id, place_text FROM claims WHERE id IN ({placeholders})', claim_ids
        ):
            if row['place_id']:
                places.add(row['place_id'])
            elif row['place_text']:
                places.add(row['place_text'])
    # source_people is a frontmatter-level list with no date - including it
    # in a dated slice would surface persons whose only connection to this
    # source is an out-of-window claim (or no claim at all). Skip it when
    # date_bounds is set; otherwise keep the cross-listing as before.
    if date_bounds is None:
        for row in conn.execute('SELECT person_id FROM source_people WHERE source_id = ?', (sid,)):
            persons.add(row['person_id'])

    names = {row['id']: row['name'] for row in conn.execute('SELECT id, name FROM persons')}
    if persons:
        print('  persons:')
        for p in sorted(persons):
            print(f"    {names.get(p, p)} [{p}]")
    else:
        print('  persons: none')

    if places:
        print('  places:')
        for p in sorted(places):
            print(f'    {p}')
    else:
        print('  places: none')

    # Corroborating/contradicting sources via claim_links - a source's claims
    # may link out (claim_id) or be linked to (target_id); both directions
    # have to be checked, with the inverse-rel label for the incoming side
    # (same convention as _find_claim's links/incoming split).
    related_sources: dict[str, set[str]] = {}
    if claim_ids:
        placeholders = ','.join('?' * len(claim_ids))
        for row in conn.execute(
            f'''
            SELECT cl.rel, c2.source_id AS other_source
            FROM claim_links cl JOIN claims c2 ON c2.id = cl.target_id
            WHERE cl.claim_id IN ({placeholders})
            ''', claim_ids
        ):
            if row['other_source'] != sid:
                related_sources.setdefault(row['rel'], set()).add(row['other_source'])
        for row in conn.execute(
            f'''
            SELECT cl.rel, c2.source_id AS other_source
            FROM claim_links cl JOIN claims c2 ON c2.id = cl.claim_id
            WHERE cl.target_id IN ({placeholders})
            ''', claim_ids
        ):
            if row['other_source'] != sid:
                label = _REL_INVERSE.get(row['rel'], f"{row['rel']}-by")
                related_sources.setdefault(label, set()).add(row['other_source'])

    if related_sources:
        print('  linked sources:')
        for rel, sids in sorted(related_sources.items()):
            for other in sorted(sids):
                print(f'    {rel}: {other}')
    else:
        print('  linked sources: none')

    # Sibling sources: share a named person, or the same repository.
    siblings: set[str] = set()
    if persons:
        placeholders = ','.join('?' * len(persons))
        person_list = list(persons)
        if date_bounds is not None:
            # Dated slice: only claim-backed sibling links, and only those
            # whose claim overlaps the window. source_people has no date to
            # filter on, so dropping it here is consistent with how this
            # block already drops it from the persons set above.
            for row in conn.execute(
                f'''
                SELECT c.source_id FROM claims c JOIN claim_persons cp ON cp.claim_id = c.id
                WHERE cp.person_id IN ({placeholders})
                  AND {_overlap_clause('c.date_min', 'c.date_max')}
                ''', person_list + [date_bounds[1], date_bounds[0]]
            ):
                if row['source_id'] != sid:
                    siblings.add(row['source_id'])
        else:
            for row in conn.execute(
                f'''
                SELECT source_id FROM source_people WHERE person_id IN ({placeholders})
                UNION
                SELECT c.source_id FROM claims c JOIN claim_persons cp ON cp.claim_id = c.id
                WHERE cp.person_id IN ({placeholders})
                ''', person_list + person_list
            ):
                if row['source_id'] != sid:
                    siblings.add(row['source_id'])
    if source['repository']:
        for row in conn.execute(
            'SELECT id FROM sources WHERE repository = ? AND id != ?', (source['repository'], sid)
        ):
            siblings.add(row['id'])

    if siblings:
        print(f'  sibling sources ({len(siblings)}):')
        for s in sorted(siblings)[:15]:
            print(f'    {s}')
    else:
        print('  sibling sources: none')

    # The same citation sites the plain `fha find <s-id>` lists.
    _print_source_citation_sites(conn, sid, 'citation sites')

    return EXIT_CLEAN


def _related_claim(cid: str, conn: sqlite3.Connection) -> int:
    """
    Print a C-id's neighborhood: source, persons, place, linked claims,
    sibling claims (same person + same type - the cluster a researcher would
    weigh together, per TOOLING §4a).

    Unlike the person/place/source neighborhoods, a single claim has no
    meaningful date-bounds narrowing - its own date_edtf already pins it to
    one point - so --date is not accepted here.
    """
    claim = conn.execute(
        'SELECT id, source_id, type, value, status, place_id, place_text, date_edtf '
        'FROM claims WHERE id = ?', (cid,)
    ).fetchone()
    if claim is None:
        print(f'{cid}: not found in index.')
        return EXIT_WARNINGS

    print(f"{cid}'s neighborhood")
    print(f"  source: {claim['source_id']}")

    persons = [row['person_id'] for row in conn.execute(
        'SELECT person_id FROM claim_persons WHERE claim_id = ? ORDER BY rowid', (cid,)
    )]
    names = {row['id']: row['name'] for row in conn.execute('SELECT id, name FROM persons')}
    if persons:
        print('  persons:')
        for p in persons:
            print(f"    {names.get(p, p)} [{p}]")
    else:
        print('  persons: none')

    place_label = claim['place_text'] or claim['place_id']
    print(f"  place: {place_label or '(none)'}")

    links = conn.execute('SELECT rel, target_id FROM claim_links WHERE claim_id = ?', (cid,)).fetchall()
    incoming = conn.execute('SELECT rel, claim_id FROM claim_links WHERE target_id = ?', (cid,)).fetchall()
    if links or incoming:
        print('  linked claims:')
        for lnk in links:
            print(f"    {lnk['rel']}: {lnk['target_id']}")
        for lnk in incoming:
            label = _REL_INVERSE.get(lnk['rel'], f"{lnk['rel']}-by")
            print(f"    {label}: {lnk['claim_id']}")
    else:
        print('  linked claims: none')

    siblings: set[str] = set()
    if persons:
        placeholders = ','.join('?' * len(persons))
        for row in conn.execute(
            f'''
            SELECT DISTINCT c.id FROM claims c
            JOIN claim_persons cp ON cp.claim_id = c.id
            WHERE c.type = ? AND c.id != ? AND cp.person_id IN ({placeholders})
            ''', [claim['type'], cid] + persons
        ):
            siblings.add(row['id'])

    if siblings:
        print(f'  sibling claims (same person + type) ({len(siblings)}):')
        for s in sorted(siblings):
            print(f'    {s}')
    else:
        print('  sibling claims: none')

    return EXIT_CLEAN


def _related_hypothesis(hid: str, conn: sqlite3.Connection) -> int:
    """
    Print an H-id's neighborhood: the person it concerns, claims referencing
    it (claims.hypothesis = hid), and the verifying claim if one is set.

    The `hypotheses` table is populated from question entries (see
    _find_hypothesis's matching note above), so a missing row usually means
    the index is stale rather than that this H-id is unindexable. claims.hypothesis is indexed
    independently of that table, so this still falls back to deriving the
    neighborhood entirely from claims.hypothesis and the persons named on
    those claims when the row is absent.
    """
    row = conn.execute(
        'SELECT id, person_id, status, verified_claim FROM hypotheses WHERE id = ?', (hid,)
    ).fetchone()
    claim_rows = conn.execute(
        'SELECT id, source_id, type, value, status FROM claims WHERE hypothesis = ?', (hid,)
    ).fetchall()

    print(f"{hid}'s neighborhood")
    names = {r['id']: r['name'] for r in conn.execute('SELECT id, name FROM persons')}

    if row is None:
        print('  (no hypotheses-table row - the index may be stale, run `fha index`; '
              'deriving the neighborhood from claims.hypothesis instead)')
        person_ids: set[str] = set()
        for c in claim_rows:
            for p in conn.execute('SELECT person_id FROM claim_persons WHERE claim_id = ?', (c['id'],)):
                person_ids.add(p['person_id'])
        if person_ids:
            print('  person(s) concerned:')
            for p in sorted(person_ids):
                print(f"    {names.get(p, p)} [{p}]")
        else:
            print('  person(s) concerned: none found')
    else:
        for pid in _hypothesis_person_ids(conn, hid, row['person_id']):
            print(f"  person: {names.get(pid, pid)} [{pid}]")
        print(f"  status: {row['status'] or '(none)'}")
        if row['verified_claim']:
            vrow = conn.execute(
                'SELECT id, source_id, type, value FROM claims WHERE id = ?', (row['verified_claim'],)
            ).fetchone()
            if vrow:
                print(f"  verifying claim: {vrow['id']}  {vrow['type']}: {vrow['value']}  [{vrow['source_id']}]")
            else:
                print(f"  verifying claim: {row['verified_claim']} (not found)")

    if claim_rows:
        print(f'  claims referencing {hid} ({len(claim_rows)}):')
        for c in claim_rows:
            value_preview = c['value'][:60] + ('…' if len(c['value']) > 60 else '')
            print(f"    {c['id']}  {c['type']}: {value_preview}  [{c['status']}]  ({c['source_id']})")
    else:
        print('  claims referencing this hypothesis: none')

    if row is None and not claim_rows:
        return EXIT_WARNINGS
    return EXIT_CLEAN


def _related_event(eid: str, conn: sqlite3.Connection) -> int:
    """
    Print an E-id's neighborhood: its people, sources and claims (as `fha
    find` shows them), its place, and the other events that share a person
    with it - the wedding's guests who were also at the funeral.
    """
    row = _event_row(conn, eid)
    if row is None:
        print(f'{eid}: not found in index.')
        return EXIT_WARNINGS
    print(f"{eid}'s neighborhood  [{row['title']}]")
    if row['place_id']:
        place = conn.execute('SELECT name FROM places WHERE id = ?', (row['place_id'],)).fetchone()
        print(f"  place: {place['name'] if place else row['place_id']} [{row['place_id']}]")
    else:
        print('  place: (none)')
    _print_event_members(conn, eid, row['subjects'], row['unresolved_subjects'])
    others = conn.execute(
        'SELECT e.id, e.title, e.date_edtf, COUNT(DISTINCT b.person_id) AS shared '
        'FROM event_people a JOIN event_people b ON b.person_id = a.person_id '
        'JOIN events e ON e.id = b.event_id '
        'WHERE a.event_id = ? AND b.event_id != ? '
        'GROUP BY e.id ORDER BY shared DESC, e.date_min, e.id', (eid, eid)).fetchall()
    if others:
        print(f'  other events with these people ({len(others)}):')
        for r in others:
            when = f"  {r['date_edtf']}" if r['date_edtf'] else ''
            print(f"    {r['id']}  {r['title']}{when}  ({r['shared']} in common)")
    else:
        print('  other events with these people: none')
    return EXIT_CLEAN


def _related_date(date_bounds: tuple[str, str], date_str: str, conn: sqlite3.Connection) -> int:
    """
    Print the standalone time-slice neighborhood: every accepted/parked
    claim whose bounds overlap date_bounds, and the people/sources/places
    behind them (TOOLING §4a's `--related --date` bullet).

    Photos are omitted here (unlike the P-id/L-id neighborhoods) - photo
    EDTFs live in a separate database with no person/place join key back to
    this query's claim set, so a meaningful photo count would require a
    second, unrelated date-overlap pass; TOOLING describes this as a future
    refinement, not a same-claim join.
    """
    rows = conn.execute(
        f'''
        SELECT id, source_id, place_id, place_text
        FROM claims
        WHERE {_overlap_clause('date_min', 'date_max')}
          AND (status = 'accepted' OR (status = 'suggested' AND COALESCE(reviewed, '') != ''))
        ''',
        (date_bounds[1], date_bounds[0]),
    ).fetchall()

    claim_ids = [r['id'] for r in rows]
    persons: set[str] = set()
    if claim_ids:
        placeholders = ','.join('?' * len(claim_ids))
        for row in conn.execute(
            f'SELECT DISTINCT person_id FROM claim_persons WHERE claim_id IN ({placeholders})', claim_ids
        ):
            persons.add(row['person_id'])

    sources: set[str] = set()
    places: set[str] = set()
    for r in rows:
        sources.add(r['source_id'])
        if r['place_id']:
            places.add(r['place_id'])
        elif r['place_text']:
            places.add(r['place_text'])

    print(f'Active in {date_str}: {len(rows)} claims, {len(persons)} people, {len(sources)} sources')

    names = {row['id']: row['name'] for row in conn.execute('SELECT id, name FROM persons')}
    if persons:
        print('  people:')
        for p in sorted(persons):
            print(f"    {names.get(p, p)} [{p}]")
    if sources:
        print('  sources:')
        for s in sorted(sources):
            print(f'    {s}')
    if places:
        print('  places:')
        for p in sorted(places):
            print(f'    {p}')

    return EXIT_CLEAN


def _related_dispatch(
    related_id: str | None,
    date_filter: str | None,
    archive_root: Path,
    fha_config: dict,
) -> int:
    """
    Top-level --related dispatcher; prints the neighborhood report, returns int.

    related_id is None for the standalone `--related --date EDTF` form;
    date_filter is None when narrowing isn't requested. At least one of the
    two must be set (the CLI layer guarantees this - see _run_find).

    Printing stays here (rather than in a renderer) because the neighborhood
    report is assembled across many small `_related_*`/`_print_*` helpers that
    each print as they go; `run_related` wraps the resulting exit code into the
    Result contract without disturbing that byte-for-byte output.
    """
    if related_id is None and date_filter is None:
        print('ERROR: --related requires an ID, --date EDTF, or both.', file=sys.stderr)
        return EXIT_FAILURE

    date_bounds = None
    if date_filter is not None:
        date_filter = normalize_date(date_filter) or date_filter
        if not is_valid_edtf(date_filter):
            print(f'ERROR: {format_edtf_error(date_filter, field="--date")}', file=sys.stderr)
            return EXIT_FAILURE
        date_bounds = edtf_bounds(date_filter)

    id_norm = None
    if related_id is not None:
        id_norm = normalize_id(strip_link_wrapper(related_id))
        if not is_valid_id(id_norm):
            print(f'ERROR: {related_id!r} is not a valid archive ID.', file=sys.stderr)
            return EXIT_FAILURE

    conn = open_index_db(archive_root, _RELATED_REQUIRED_TABLES)
    if conn is None:
        return EXIT_FAILURE

    try:
        try:
            if id_norm is None:
                return _related_date(date_bounds, date_filter, conn)

            id_type = id_type_of(id_norm)
            if id_type == 'P':
                return _related_person(id_norm, conn, archive_root, fha_config, date_bounds)
            elif id_type == 'L':
                return _related_place(id_norm, conn, archive_root, fha_config, date_bounds)
            elif id_type == 'S':
                return _related_source(id_norm, conn, date_bounds)
            elif id_type == 'C':
                return _related_claim(id_norm, conn)
            elif id_type == 'H':
                return _related_hypothesis(id_norm, conn)
            elif id_type == 'E':
                return _related_event(id_norm, conn)
            else:
                print(f'{id_norm}: unknown ID type prefix.', file=sys.stderr)
                return EXIT_FAILURE
        except sqlite3.OperationalError:
            # open_index_db only probes that the required tables exist, not
            # that every column a related query touches is present. An older
            # cache (e.g. with `relationships` but no `date_start`) would
            # otherwise traceback out of dispatch - same incompatible-schema
            # failure mode xref/cooccur catch with the documented rebuild
            # message and exit 3.
            print(
                'ERROR: .cache/index.sqlite is unreadable or has an incompatible schema. '
                'Run `fha index` to rebuild.',
                file=sys.stderr,
            )
            return EXIT_FAILURE
    finally:
        conn.close()


# ── --json (plan 17): the reference-resolver backend ────────────────────────
#
# A pure, ranked index search with no printing and no tree-scan fallback -
# the machine-readable surface a future reference-resolver skill or UI
# autocomplete calls to turn a typed fragment ("hartl", a pasted P-id, "the
# 1900 census") into a short candidate list. Unlike find_by_id's tolerant
# degrade-to-scan behavior, this follows --related's contract exactly: the
# alias/name/title ranking below has no meaningful equivalent without the
# index, so a missing/stale/incompatible index is the same hard stop
# --related already uses (open_index_db's plain message, exit 3).
_SEARCH_REQUIRED_TABLES = (
    'aliases', 'persons', 'sources', 'places', 'place_names',
    'claims', 'hypotheses', 'notes_fts',
)

# The type values a hit can carry, and the CLI's --kind filter vocabulary.
# 'photo-source' is a filter value, not a hit type: it narrows the source
# search to sources that actually own photo assets (source_type 'photo', or
# any file with a PHOTO_EXTENSIONS suffix in source_files) - the hits it
# yields still carry type 'source'. Built for pickers that only make sense
# over photos (the workbench's set-profile-photo lookup).
_JSON_RESULT_KINDS = ('person', 'source', 'place', 'hypothesis', 'claim', 'event', 'text',
                      'photo-source')

# The source_files filter behind kind 'photo-source'. PHOTO_EXTENSIONS is a
# fixed frozenset of literal suffixes ('.jpg', ...), so splicing it into SQL
# is safe - there is no user input in this string.
_PHOTO_FILE_SQL = ' OR '.join(
    f"lower(sf.path) LIKE '%{ext}'" for ext in sorted(PHOTO_EXTENSIONS))

# id_type_of's letter → the hit 'type' string search_json returns. Deliberately
# excludes nothing: even though the general (non-bare-ID) ranking path only
# ever produces person/source/place/text hits (claims and hypotheses are
# never registered in the aliases table - see _register_cited_claim_aliases
# and _index_question_working_answers in index.py), _bare_id_hit uses this same map
# for a bare C-id/H-id/E-id query, so all six entries live in one place.
_ID_TYPE_TO_HIT_TYPE: dict[str, str] = {
    'P': 'person', 'S': 'source', 'L': 'place', 'C': 'claim', 'H': 'hypothesis',
    'E': 'event',
}

# Every notes_fts hit ranks below every exact/prefix/substring name match -
# FTS relevance isn't on the same scale as the 0/1/2 ladder below it.
_TIER_TEXT = 3


def _like_pattern(term: str) -> str:
    """Escape `%`/`_`/`\\` in a search term, then wrap it for a SQL LIKE
    substring match (`ESCAPE '\\'` at each call site turns the escaping on).

    A human's query is untrusted text that may itself contain LIKE wildcards
    (a source titled "50% Off", a place "Under_Hill") - without escaping,
    those characters would be interpreted as SQL wildcards instead of the
    literal characters the human typed, silently widening or narrowing the
    match in a way no user could predict.
    """
    escaped = term.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
    return f'%{escaped}%'


def _holds_typed(*columns: str) -> str:
    """The SQL test for "one of these columns holds what was typed" (`_Typed`),
    asked of every name on every keystroke in the workbench. SQLite compares
    plain text itself. Only text with an accent or a mark in it can hold
    another spelling, so only that is read in Python (`holds_typed`, which
    `_ranked_search` gives it): reading all of it would take twice as long."""
    return ' OR '.join(
        f"{c} LIKE :typed ESCAPE '\\' OR "
        f"(length({c}) <> length(CAST({c} AS BLOB)) OR instr({c}, '''')"
        f" OR instr({c}, '\"') OR instr({c}, '`')) AND holds_typed({c})"
        for c in columns)


def _person_label_detail(row: sqlite3.Row) -> tuple[str | None, str]:
    """(label, detail) for a `persons` row: display name, and "birth - death ·
    tier" - e.g. "1840~ - 1923 · stub" - trimmed to whichever vitals exist so
    a person with neither reads as just their tier."""
    label = row['name'] or None
    if not label:
        return None, ''
    birth = (row['birth'] or '').strip()
    death = (row['death'] or '').strip()
    tier = row['tier'] or 'stub'
    if birth or death:
        return label, f"{birth or '?'} - {death or '?'} · {tier}"
    return label, tier


def _source_label_detail(row: sqlite3.Row) -> tuple[str | None, str]:
    """(label, detail) for a `sources` row: title, and "source_type · date"
    (either half omitted when blank, e.g. a source with no date yet)."""
    label = row['title'] or None
    if not label:
        return None, ''
    parts = [p for p in (row['source_type'], row['date_edtf']) if p]
    return label, ' · '.join(parts)


def _place_label_detail(row: sqlite3.Row) -> tuple[str | None, str]:
    """(label, detail) for a `places` row: name, and its hierarchy string."""
    label = row['name'] or None
    if not label:
        return None, ''
    return label, (row['hierarchy'] or '')


def _lookup_label_detail(
    conn: sqlite3.Connection, hit_type: str, canonical_id: str,
) -> tuple[str | None, str]:
    """Resolve an alias row's `canonical_id` to a display (label, detail) by
    re-reading the record it names.

    A `None` label (no matching row) means a dangling alias - a merged
    tombstone whose old alias rows a stale-but-passing index still carries,
    or any other alias→record mismatch - and the caller treats that as no
    hit rather than crashing on it, the same "degrade, don't fail" instinct
    `find_by_id`'s scan fallback applies elsewhere in this file.
    """
    if hit_type == 'person':
        row = conn.execute(
            'SELECT name, birth, death, tier FROM persons WHERE id = ?', (canonical_id,)
        ).fetchone()
        return _person_label_detail(row) if row else (None, '')
    if hit_type == 'source':
        row = conn.execute(
            'SELECT title, source_type, date_edtf FROM sources WHERE id = ?', (canonical_id,)
        ).fetchone()
        return _source_label_detail(row) if row else (None, '')
    if hit_type == 'place':
        row = conn.execute(
            'SELECT name, hierarchy FROM places WHERE id = ?', (canonical_id,)
        ).fetchone()
        return _place_label_detail(row) if row else (None, '')
    return None, ''


def _truncate_label(text: str, limit: int = 80) -> str:
    """Shorten a claim value / hypothesis text to a one-line label."""
    text = text.strip()
    return text if len(text) <= limit else text[: limit - 1] + '…'


def _bare_id_hit(conn: sqlite3.Connection, id_norm: str) -> dict | None:
    """Look up a whole-string ID query directly against its own table - never
    through `aliases`, because a hypothesis is never registered there
    (`_index_question_working_answers` in index.py never calls `_insert_record_aliases`)
    and a cited claim's only alias row resolves to its OWNING SOURCE, not the
    claim itself (`_register_cited_claim_aliases`). Returns one hit dict, or
    None if the ID names nothing in the index.
    """
    hit_type = _ID_TYPE_TO_HIT_TYPE.get(id_type_of(id_norm) or '')
    if hit_type in ('person', 'source', 'place'):
        label, detail = _lookup_label_detail(conn, hit_type, id_norm)
        if label is None and hit_type == 'source':
            # A source merged into another answers as the kept record, the
            # one its links lead to, and says so in the detail.
            kept = merged_source_holder(conn, id_norm)
            if kept is not None:
                label, detail = _lookup_label_detail(conn, 'source', kept)
                if label is not None:
                    note = f'{id_norm} was merged into this record'
                    return {'id': kept, 'type': 'source', 'label': label,
                            'detail': f'{note}; {detail}' if detail else note,
                            'citations': source_citation_sites(conn, kept)}
        if label is None:
            return None
        hit = {'id': id_norm, 'type': hit_type, 'label': label, 'detail': detail}
        if hit_type == 'source':
            # The citation sites the plain listing shows (additive key).
            hit['citations'] = source_citation_sites(conn, id_norm)
        return hit

    if hit_type == 'claim':
        row = conn.execute(
            'SELECT id, source_id, type, value, status FROM claims WHERE id = ?', (id_norm,)
        ).fetchone()
        if row is None:
            return None
        label = _truncate_label(row['value'] or f'{row["type"]} claim')
        src = conn.execute(
            'SELECT title FROM sources WHERE id = ?', (row['source_id'],)
        ).fetchone()
        detail = ' · '.join(p for p in (row['status'], src['title'] if src else None) if p)
        return {'id': id_norm, 'type': 'claim', 'label': label, 'detail': detail}

    if hit_type == 'event':
        row = _event_row(conn, id_norm)
        if row is None:
            return None
        detail = ' · '.join(p for p in (row['kind'], row['date_edtf']) if p)
        return {'id': id_norm, 'type': 'event',
                'label': _truncate_label(row['title'] or 'event'), 'detail': detail}

    if hit_type == 'hypothesis':
        row = conn.execute(
            'SELECT id, person_id, question, guess, status FROM hypotheses WHERE id = ?',
            (id_norm,)
        ).fetchone()
        if row is None:
            return None
        label = _truncate_label(row['guess'] or row['question'] or 'working answer')
        person_name = None
        if row['person_id']:
            prow = conn.execute(
                'SELECT name FROM persons WHERE id = ?', (row['person_id'],)
            ).fetchone()
            person_name = prow['name'] if prow else None
        detail = ' · '.join(p for p in (row['status'], person_name) if p)
        return {'id': id_norm, 'type': 'hypothesis', 'label': label, 'detail': detail}

    return None


def _ranked_search(
    conn: sqlite3.Connection,
    query: str,
    kinds: list[str] | None,
    limit: int,
) -> list[dict]:
    """The core of `search_json`/`run_find_json`, over an already-open connection.

    Two modes, per TOOLING §4a (proposed) / the plan-17 contract:

    1. `query` is a bare valid ID (`_lib.is_valid_id`/`normalize_id`) - look
       it up directly in its own table (`_bare_id_hit`) and return that one
       record, first and alone. This is the "I have an ID, resolve it" path;
       it does not also run the ranked search below.
    2. Otherwise, a ranked search across four index surfaces:
         - `aliases`      - every person/place name+variant+stem, every
                             source's own stems (never its title - a
                             source's title is not registered as an alias,
                             see index.py's `_insert_record_aliases` calls)
         - `persons`      - name/surname directly (catches a bare surname,
                             which has no alias row of its own)
         - `sources`      - title directly (the alias table can't do this)
         - `places`/`place_names` - name/alt_name directly
         - `notes_fts`    - full-text prose hit, always lowest priority
       The typed text and the written one are both read past accents and
       marks (`_Typed`), so O'Brien, O’Brien and OBrien find the same
       records, and Muller finds Müller.
       Each candidate keeps only its BEST rank across every field/source
       that named it (`_Typed.rank`: the tier, then the accents as typed),
       then results are deduped by id, sorted by (rank, label) for a
       deterministic order, and cut to `limit`.

    `kinds` (a set of the six type strings, or None for "everything") is
    applied per-candidate before dedup so it also bounds how much work later
    tiers do (a `kinds=['text']` search skips the alias/persons/sources/
    places queries entirely - see the guard on the notes_fts block).

    Every hit carries the four documented keys `{id, type, label, detail}`. A
    text hit whose words came from a transcript no human has checked against
    the image carries one more, `'unchecked': True` (D15) - additive, and
    present only when true, so a consumer written to the four-key contract
    reads exactly what it always read. The rule is the same one the CLI's
    `_find_text` applies: the SURFACE decides, so only `transcripts_fts` rows
    are eligible, and `_lib.transcript_text_is_unchecked` makes the fail-closed
    call so this file never restates it.
    """
    q = (query or '').strip()
    limit = max(0, limit)
    if not q or limit == 0:
        return []

    kind_set = set(kinds) if kinds is not None else None

    # 'photo-source' is a FILTER on source hits, not a result type of its
    # own: candidates are gathered as if 'source' had been asked for (title
    # AND alias passes - an alias/stem that finds a source under
    # `--kind source` must find that same source here), then sources that
    # own no photo are dropped just before ranking.
    gen_kinds = kind_set
    if kind_set is not None and 'photo-source' in kind_set:
        gen_kinds = (kind_set - {'photo-source'}) | {'source'}

    # A pasted link or file stem (`hartley__thomas_edward_p-…`) finds by its ID.
    id_norm = normalize_id(strip_link_wrapper(q))
    if is_valid_id(id_norm):
        hit = _bare_id_hit(conn, id_norm)
        if hit is None:
            return []
        if kind_set is not None and hit['type'] not in kind_set:
            # A pasted S-id is an explicit pick, so a photo-source filter
            # still resolves it even when the source has no photo file -
            # the picker's own note says a typed S-id always works.
            if not (hit['type'] == 'source' and 'photo-source' in kind_set):
                return []
        return [hit]

    typed = _Typed(q)
    conn.create_function('holds_typed', 1, lambda text: typed.plain in typed.read(text or ''))
    asked = {'typed': _like_pattern(typed.plain)}
    candidates: dict[str, dict] = {}

    def improves(cid: str, type_: str, rank: tuple[int, bool] | None) -> bool:
        return (rank is not None and (gen_kinds is None or type_ in gen_kinds)
                and (cid not in candidates or rank < candidates[cid]['rank']))

    def consider(cid: str, type_: str, rank: tuple[int, bool] | None,
                 label: str | None, detail: str) -> None:
        if label is not None and improves(cid, type_, rank):
            candidates[cid] = {
                'rank': rank,
                'hit': {'id': cid, 'type': type_, 'label': label, 'detail': detail},
            }

    if gen_kinds is None or gen_kinds & {'person', 'source', 'place'}:
        for alias, canonical_id in conn.execute(
                f"SELECT alias, canonical_id FROM aliases WHERE {_holds_typed('alias')}", asked):
            hit_type = _ID_TYPE_TO_HIT_TYPE.get(id_type_of(canonical_id) or '')
            if hit_type not in ('person', 'source', 'place'):
                continue   # a 'claim' alias resolves to its owning source, already covered above
            rank = typed.rank(alias)
            if improves(canonical_id, hit_type, rank):
                consider(canonical_id, hit_type, rank,
                         *_lookup_label_detail(conn, hit_type, canonical_id))

    if gen_kinds is None or 'person' in gen_kinds:
        for row in conn.execute(
                'SELECT id, name, surname, birth, death, tier FROM persons '
                f"WHERE {_holds_typed('name', 'surname')}", asked):
            consider(row['id'], 'person', typed.rank(row['name'], row['surname']),
                     *_person_label_detail(row))

    if gen_kinds is None or 'source' in gen_kinds:
        for row in conn.execute(
                'SELECT id, title, source_type, date_edtf FROM sources '
                f"WHERE {_holds_typed('title')}", asked):
            consider(row['id'], 'source', typed.rank(row['title']), *_source_label_detail(row))

    if kind_set is not None and 'photo-source' in kind_set and 'source' not in kind_set:
        # The photo-ownership filter: keep only source hits typed photo
        # outright or owning at least one photo file. Applied to the FULL
        # candidate set (title and alias hits alike) - the round-3 codex
        # finding was that alias/stem matches skipped this path entirely, so
        # a search that worked under `--kind source` silently returned
        # nothing here even when the source owned a photo.
        for cid in [c for c, v in candidates.items() if v['hit']['type'] == 'source']:
            owns = conn.execute(
                "SELECT 1 FROM sources s WHERE s.id = ? AND (s.source_type = 'photo' "
                "OR EXISTS (SELECT 1 FROM source_files sf WHERE sf.source_id = s.id "
                f"AND ({_PHOTO_FILE_SQL})))",
                (cid,),
            ).fetchone()
            if owns is None:
                del candidates[cid]

    if gen_kinds is None or 'place' in gen_kinds:
        for row in conn.execute(
                f"SELECT id, name, hierarchy FROM places WHERE {_holds_typed('name')}", asked):
            consider(row['id'], 'place', typed.rank(row['name']), *_place_label_detail(row))
        # A single JOIN, not one `SELECT ... WHERE id = ?` per matching
        # alt_name row (that was an N+1 - one extra query per hit). The
        # INNER JOIN drops any alt_name row whose place_id no longer matches
        # a place - the same "skip it" the old `if place_row is None`
        # check gave, just done by the join instead of a follow-up query.
        for row in conn.execute(
            "SELECT place_names.place_id AS place_id, place_names.alt_name AS alt_name, "
            "places.name AS name, places.hierarchy AS hierarchy "
            "FROM place_names JOIN places ON place_names.place_id = places.id "
            f"WHERE {_holds_typed('place_names.alt_name')}", asked,
        ):
            consider(row['place_id'], 'place', typed.rank(row['alt_name']), *_place_label_detail(row))

    if gen_kinds is None or 'event' in gen_kinds:
        # A wedding or reunion record by its title (SPEC §15a), so `--kind
        # event` finds "Hartley-Cole wedding" and a picker can offer events.
        try:
            event_rows = conn.execute(
                f"SELECT id, title, kind, date_edtf FROM events WHERE {_holds_typed('title')}",
                asked).fetchall()
        except sqlite3.OperationalError:
            event_rows = []      # an index built before events existed
        for row in event_rows:
            detail = ' · '.join(p for p in (row['kind'], row['date_edtf']) if p)
            consider(row['id'], 'event', typed.rank(row['title']),
                     _truncate_label(row['title'] or 'event'), detail)

    if kind_set is None or 'text' in kind_set:
        # Both prose (notes_fts) and extracted PDF text (transcripts_fts) are
        # text hits at the same tier. The workbench and `fha find --json` read
        # text ONLY here, so transcripts_fts must be queried too - otherwise
        # `fha source extract`'s dumped page text stays unfindable through the
        # JSON backend even after `fha index` (the CLI `_text_search` already
        # searches both tables). The content column differs: notes_fts is
        # (path, content) so content is col 1; transcripts_fts is
        # (source_id, path, content) so content is col 2. Hits from both tables
        # are deduped by path through the shared `candidates` dict below. The
        # table/column pairs are code literals, never user input.
        for table, content_col in (('notes_fts', 1), ('transcripts_fts', 2)):
            # THE SURFACE DECIDES, NOT THE MARKER WORD (D15): only a hit read
            # out of the transcript table can carry `unchecked`. A person profile
            # carrying `<!-- AI-DRAFT … -->` biography prose arrives through
            # notes_fts and is never marked - it is the same marker pair on a
            # file that is nobody's reading of a picture.
            is_transcript_table = table == 'transcripts_fts'
            try:
                fts_rows = list(islice(
                    _full_text_hits(conn, table, content_col, "'', '', ' … ', 10", q),
                    max(limit * 5, 50)))
            except sqlite3.OperationalError:
                # The table is absent in an older index: no hits from it
                # rather than fail the whole search.
                fts_rows = []
            for path, snip, body in fts_rows:
                if improves(path, 'text', (_TIER_TEXT, False)):
                    hit = {
                        'id': path, 'type': 'text',
                        'label': (snip or '').strip(), 'detail': path,
                    }
                    # Present-or-absent, never `"unchecked": false`. A consumer
                    # reads "the key is here" as the warning; an explicit false
                    # would read as "checked", which is a claim nobody has made
                    # about an unmarked transcript or a record body.
                    if is_transcript_table and transcript_text_is_unchecked(body or ''):
                        hit['unchecked'] = True
                    candidates[path] = {'rank': (_TIER_TEXT, False), 'hit': hit}

    ordered = sorted(candidates.values(), key=lambda c: (c['rank'], c['hit']['label'].lower()))
    return [c['hit'] for c in ordered[:limit]]


def search_json_with_coverage(
    archive_root: Path,
    fha_config: dict,
    query: str,
    *,
    kinds: list[str] | None = None,
    limit: int = 20,
) -> tuple[list[dict], str | None]:
    """The ranked search AND the D14 coverage caveat, from one open connection.

    `(hits, note)`. The note is `_searchable_text_note`'s own sentence - the
    same words the CLI text search prints, composed once in one place so the
    two surfaces can never drift into disagreeing about how much of the archive
    a search could read. It is None when there is nothing to caveat.

    This exists because the caveat needs the connection the search already has.
    Asking for it separately would mean a second `open_index_db`, which prints
    its own stale/missing-index message as a side effect - the same
    double-message `run_find_json`'s docstring explains avoiding.

    THE NOTE IS FOR AN UNFILTERED SEARCH ONLY (`kinds is None`). A `--kind`
    lookup is asking "which record do you mean" - a person picker, a place
    picker, an id resolving to a name - not "what does this archive say", and
    the caveat answers the second question. So a filtered call returns None and
    does not pay for the count: two indexed scans (`source_files` and
    `transcripts_fts`'s key column) that the caller was never going to show,
    on every debounced keystroke of the workbench's pickers.

    None is the only other answer this can give, and that is the point: the
    count is archive-wide, so recomputing it over the filtered rows would give a
    second, smaller number for the same archive and the surface would be
    answering one question two ways. Absent, or the one sentence - never a rival
    number.
    """
    conn = open_index_db(archive_root, _SEARCH_REQUIRED_TABLES)
    if conn is None:
        return [], None
    try:
        hits = _ranked_search(conn, query, kinds, limit)
        if kinds is not None:
            return hits, None
        return hits, _searchable_text_note(
            conn, found_something=bool(hits), index_only=True)
    except sqlite3.OperationalError:
        # Mirrors _related_dispatch's belt-and-braces catch: open_index_db's
        # table probe confirms the required tables EXIST, not that every
        # column a query touches is present in an older schema.
        return [], None
    finally:
        conn.close()


def search_json(
    archive_root: Path,
    fha_config: dict,
    query: str,
    *,
    kinds: list[str] | None = None,
    limit: int = 20,
) -> list[dict]:
    """The reference-resolver engine: a pure index query, no printing.

    Opens and closes its own connection (via `_lib.open_index_db`, the same
    missing/stale-index contract `--related` uses) and returns a plain list
    of hit dicts - `[]` on a missing/incompatible index or a genuinely empty
    result, indistinguishably, because this function makes no report; a
    caller that must tell those two apart (the CLI) uses `run_find_json`
    instead, which carries the outcome in a `Result`.

    A caller that also wants to tell its reader how much of the archive the
    search could read uses `search_json_with_coverage`, whose first element
    this is; this signature is left alone because it is the documented one.

    `fha_config` is accepted for signature parity with every other finder in
    this file (`_find_person`, `_related_person`, …) and to leave room for a
    later asset-root-aware hit (e.g. resolving a text hit's path through
    `resolve_path` for an external documents root); today's hit sources
    (aliases/persons/sources/places/place_names/notes_fts) all carry
    archive-relative paths and IDs already, so it is not read yet.
    """
    return search_json_with_coverage(
        archive_root, fha_config, query, kinds=kinds, limit=limit)[0]


def run_find_json(
    archive_root: Path,
    fha_config: dict,
    *,
    query: str,
    kinds: list[str] | None = None,
    limit: int = 20,
) -> Result:
    """Wrap the reference-resolver search in the `Result` contract.

    Deliberately does not call `search_json` (which owns its own open/close
    connection lifecycle) - opening a second connection here would mean a
    second `open_index_db` call, and since that helper prints its own
    ERROR/WARNING as a side effect, a missing or stale index would print its
    plain-language message TWICE. Instead this opens once and shares the
    connection with `_ranked_search`, `search_json`'s same core, so the
    plain message - and the exit code - are identical to calling
    `search_json` directly, printed exactly once.

    The `Result` carries the D14 coverage caveat alongside the hits, under
    `data['coverage_note']` (None when there is nothing to caveat). It rides
    in `data` rather than in `messages` because `_cmd_find_json` prints it
    verbatim - the sentence already opens with its own "Note:" and is the
    identical text the human search prints, and running it through the
    message-level prefixes would emit "NOTE: Note: …".

    `data['cut_at']` is `limit` when more matched than the list holds, else
    None. The search is asked for one hit more than wanted, which tells the two
    apart without counting every match. A list cut short in silence reads as
    the whole answer, and the record wanted may be the one left out.
    """
    limit = max(0, limit)
    conn = open_index_db(archive_root, _SEARCH_REQUIRED_TABLES)
    if conn is None:
        # open_index_db already printed the plain ERROR/WARNING to stderr -
        # the same missing/stale-index contract _related_dispatch uses.
        return Result(ok=False, exit_code=EXIT_FAILURE)
    try:
        try:
            found = _ranked_search(conn, query, kinds, limit + 1 if limit else 0)
            results = found[:limit]
            coverage_note = _searchable_text_note(
                conn, found_something=bool(results), index_only=True)
        except sqlite3.OperationalError:
            return Result(ok=False, exit_code=EXIT_FAILURE).add(
                'error',
                '.cache/index.sqlite is unreadable or has an incompatible schema; '
                'your search index is out of date. Run `fha index` to rebuild it.',
                next_step='fha index',
            )
    finally:
        conn.close()
    return Result(ok=True, exit_code=EXIT_CLEAN,
                  data={'results': results, 'coverage_note': coverage_note,
                        'cut_at': limit if len(found) > limit else None})


def _cmd_find_json(result: Result) -> int:
    """The only layer that prints a --json result: exactly one `json.dumps`
    document on stdout when the search actually ran, nothing on stdout
    otherwise.

    A missing/stale/incompatible index never reaches this with a 'results'
    key in `result.data` - `run_find_json` returns before setting one, and
    `open_index_db` (or the schema-mismatch catch) already put the plain
    cause + `fha index` next step on stderr. Printing a second, empty JSON
    document on top of that would be noise nobody asked for, so the choice
    here is binary: the one real document, or nothing on stdout at all (same
    as `--related` today).

    The documented shape (TOOLING.md §4a, tools/README.md) is the bare hit
    list `[{id, type, label, detail}, ...]`, not `Result.data`'s own wrapper
    dict - printing `result.data` whole would hand a consumer written to
    that contract `{"results": [...]}` instead of the array it expects.

    THE COVERAGE CAVEAT GOES ON STDERR (D14, extended to --json). stdout is a
    parsed contract and stays a bare array, byte for byte what it has always
    been; the caveat is prose for whoever is reading the stream - which for
    this surface is usually another model, the exact reader #46 was written
    about. A pipe consumer sees no change, a terminal or a log sees the
    warning. It is printed BEFORE the document so it is not mistaken for a
    trailer on the JSON, and only when there is something to caveat: an
    archive whose sources all hold text emits nothing on stderr at all,
    because a warning that always fires is a warning nobody reads.

    A list cut at `--limit` says so on stderr too, as `--sounds-like --json`
    does, for the same reason: the array has no room for it.
    """
    if 'results' in result.data:
        note = result.data.get('coverage_note')
        if note:
            print(note, file=sys.stderr)
        cut_at = result.data.get('cut_at')
        if cut_at:
            print(f'NOTE: the list stops at {cut_at} and more match. Add --limit '
                  f'{max(500, cut_at * 2)}, or use more exact words, to see the rest.',
                  file=sys.stderr)
        print(json.dumps(result.data['results']))
        return result.exit_code
    for m in result.messages:
        prefix = {'error': 'ERROR', 'warning': 'WARNING'}.get(m.level, 'NOTE')
        print(f'{prefix}: {m.text}', file=sys.stderr)
    return result.exit_code


def _parse_kind_filter(raw: str | None) -> tuple[list[str] | None, str | None]:
    """Parse `--kind`'s comma list into (kinds, error_message).

    `kinds` is None when `--kind` wasn't given at all (no filter - the
    default, "search everything"); `error_message` is None on success and a
    plain, copy-pasteable-fix message otherwise (the AGENTS_TOOLING
    jargon-needs-a-valid-list rule).
    """
    if raw is None:
        return None, None
    kinds = [k.strip() for k in raw.split(',') if k.strip()]
    bad = [k for k in kinds if k not in _JSON_RESULT_KINDS]
    if bad:
        return None, (
            f'unrecognised --kind value(s): {", ".join(bad)}. '
            f'Use a comma list from: {", ".join(_JSON_RESULT_KINDS)}.'
        )
    return kinds, None


# ── --sounds-like: names that sound alike ─────────────────────────────────────
#
# One surname spelled four ways across a family's records (Kowalski, Kowalska,
# Kovalsky; Hartley, Hartly) is one family to the researcher and four strings
# to every other search. This lists the people whose names sound like the one
# he typed, grouped by how each is spelled, using the Daitch-Mokotoff codes in
# `_lib` (`dm_soundex`, `name_sound_codes`). It reads the index and the
# matched people's records, changes nothing, and says plainly that sounding alike is a hint.
#
# The names it shows are the public ones, taken from the person's own record:
# `name:`, the public values of `name_variants`, `name_at_birth`,
# `married_name` and `also_known_as` (`person_alias_mirror`), and any other
# name typed into `aliases:`. A name marked restricted in any field is never
# shown, even where an older copy of it still sits in `aliases:` or a public
# field repeats it (SPEC §9, §19). The index only narrows the search to the
# people worth reading: it holds every name, private ones included, so a
# person it picks out is matched again on the record's public names alone.

_SOUNDS_LIKE_REQUIRED_TABLES = ('persons', 'person_variants', 'aliases', 'claims', 'claim_persons')
_SOUNDS_LIKE_DEFAULT_LIMIT = 50
_SOUNDS_LIKE_NOT_LATIN = (
    'I can only compare names written in Latin or Cyrillic letters. Type the name as '
    'it would be spelled in English or Polish, for example "Moskowitz".')
_SOUNDS_LIKE_HINT = (
    'Sounding alike is only a hint: these can be different families.\n'
    'To compare two of them, ask to check whether they are the same person\n'
    '(the merge-identities skill), or run `fha find --related <p-id>` on each.')
# The vital claims whose dates give the years beside a name: the start of a
# life, then its end, each as (claim type, the word printed), best first.
_SOUNDS_LIKE_VITALS = (
    (('birth', 'born'), ('baptism', 'baptised')),
    (('death', 'died'), ('burial', 'buried')),
)


def _fold_word(word: str) -> str:
    """A word as two spellings are compared for "the same spelling": lower
    case with accents folded, so Kowalski and KOWALSKI are one spelling."""
    return fold_accents(word).lower()


def _sounds_like_terms(query: str) -> tuple[list[dict], str | None]:
    """Read the typed name into the words to match, or say why it cannot be.

    Each term is `{word, own_codes, codes, soundex, equivalents}`: the word
    as typed, its own D-M codes (printed), the codes it matches (its own,
    plus those of its other-language forms when it is a known given name, so
    Jan finds Ivan), its census Soundex code, and those other forms. Returns
    (terms, None) or ([], message).

    One-letter words are initials ("T. E. Hartley"): an initial has no sound
    to compare, so it is left out of the match; a query of initials alone is
    refused. A word in another script (Hebrew, Greek) has no code and is
    refused rather than silently dropped, since dropping it would widen the
    search without saying so.
    """
    words = name_sound_words(query)
    if not words or any(not name_sound_codes(w) for w in words):
        return [], _SOUNDS_LIKE_NOT_LATIN
    whole = [w for w in words if len(w) > 1]
    if not whole:
        return [], ('A single letter has no sound to compare. Type a whole name, '
                    'for example "Hartley" or "Jan Kowalski".')
    return [_sound_term(word) for word in whole], None


def _sound_term(word: str) -> dict:
    """One query word as `_sounds_like_terms` describes a term."""
    own = name_sound_codes(word)
    equivalents = given_name_equivalents(word)
    codes = set(own)
    for form in equivalents:
        codes |= name_sound_codes(form)
    latin = translit(word, 'passport') if has_cyrillic(word) else word
    return {'word': word, 'own_codes': sorted(own), 'codes': codes,
            'soundex': american_soundex(latin), 'equivalents': equivalents}


def _sounds_like_readings(query: str, terms: list[dict]) -> list[list[dict]]:
    """The ways to read the typed words for the match: as typed, then with
    a surname prefix written onto the word after it (`_joins_next`), so
    "Van Deusen" also finds a record that writes Vandeusen (and
    `_match_name` joins the record's words the same way, so Vandeusen finds
    Van Deusen)."""
    words = name_sound_words(query)
    readings = [terms]
    for i, end in _prefix_spans(words):
        joined = [*words[:i], ''.join(words[i:end]), *words[end:]]
        readings.append([_sound_term(w) for w in joined if len(w) > 1])
    return readings


# Longer surname prefixes that are written both apart and joined; any word
# of one to three letters (Van, De, Le, O, Mc, Mac, St, Ten) counts too.
_SOUNDS_LIKE_LONG_PREFIXES = frozenset(
    ('vande', 'vander', 'vanden', 'vonder', 'della', 'delle', 'dela', 'saint', 'fitz'))


# The second word of a two-word prefix (Van der, de la, von den). Only these
# chain on: two short given names (Max Lyn Hartley) must not, or their
# six-digit code matches Max Lynch.
_SOUNDS_LIKE_PARTICLES = frozenset(
    ('der', 'den', 'de', 'la', 'le', 'los', 'las', 'van', 'von', 'du', 'des', 'di', 'da', 'del', 'ten', 'ter'))


def _joins_next(word: str) -> bool:
    """Is `word` a surname prefix that may be written onto the next word
    (Van Deusen, Vandeusen)? Only short words and a few known prefixes: a
    D-M code stops at six digits, so a long first word joined to anything
    codes the same whatever follows, and "Calvin George" would find every
    Calvin."""
    return len(word) <= 3 or _fold_word(word) in _SOUNDS_LIKE_LONG_PREFIXES


def _prefix_spans(words: list[str]) -> list[tuple[int, int]]:
    """The runs of words to read as one: a prefix with the word after it
    (Van Deusen), and a prefix and a particle with the word after them (Van
    der Meer, de la Cruz; `_SOUNDS_LIKE_PARTICLES`), as (start, end) slices."""
    spans = []
    for i in range(len(words) - 1):
        if _joins_next(words[i]):
            spans.append((i, i + 2))
            if i + 2 < len(words) and _fold_word(words[i + 1]) in _SOUNDS_LIKE_PARTICLES:
                spans.append((i, i + 3))
    return spans


def _name_key(text: str) -> str:
    """A name as two copies of it are compared for "the same name": one
    Unicode form (an accent pasted from a Mac or a PDF arrives as a separate
    mark), spaces collapsed, lower case."""
    return ' '.join(unicodedata.normalize('NFC', text).split()).lower()


def _sounds_like_candidates(conn: sqlite3.Connection) -> dict[str, dict]:
    """Every active person, with every name the index holds for them:
    `{pid: {'name', 'path', 'names': [...]}}`. Only for narrowing the
    search: these include private names (`aliases` keeps every variant so a
    link to a former name still resolves), so a person found here is matched
    again on `_record_public_names` before anything is shown.

    A merged tombstone is left out (its names were folded into the survivor,
    which is listed under them)."""
    people: dict[str, dict] = {}
    for row in conn.execute(
        "SELECT id, name, path FROM persons "
        "WHERE lower(trim(COALESCE(status, 'active'))) != 'merged'"
    ):
        names = [] if is_placeholder_name(row['name']) else [row['name']]
        people[row['id']] = {'name': row['name'], 'path': row['path'], 'names': names}
    for row in conn.execute('SELECT person_id, variant FROM person_variants'):
        person = people.get(row['person_id'])
        if person is not None and row['variant']:
            person['names'].append(row['variant'])
    for row in conn.execute("SELECT canonical_id, alias FROM aliases WHERE kind != 'id'"):
        person = people.get(row['canonical_id'])
        alias = (row['alias'] or '').strip()
        if person is not None and alias and not ID_RE.search(alias):
            person['names'].append(alias)
    return people


def _record_public_names(archive_root: Path, person: dict) -> tuple[str, list[str]] | None:
    """The names of one person that may be shown, read from their record:
    `name:`, each public other name (`person_alias_mirror`, which leaves out
    a value marked restricted in any field, even where another field lists
    it as public), then any other name typed into `aliases:` that is neither
    ID-shaped nor restricted. A name still sitting in `aliases:` from before
    it was marked private is not shown (SPEC §9). A record that cannot be
    read gives None: its names cannot be checked, and the index's copies may
    be ones he has since marked private, so none of them is shown.

    Returns (the name to label them with, the names). The label is the
    record's `name:` as it is now, not the index's copy: a main name made
    private since the last `fha index` must not be shown either."""
    meta = None
    if person.get('path'):
        meta = _person_frontmatter_all(archive_root / person['path'])
    if meta is None:
        return None
    label = str(meta.get('name') or '').strip() or person['name']
    # Compared by `_name_key`, so a copy that differs from the private value
    # only by accent encoding or spacing is still taken as that value.
    private = {_name_key(v) for v in person_restricted_names(meta)}
    names = [n for n in person_alias_mirror(meta)
             if not is_placeholder_name(n) and _name_key(n) not in private]
    seen = {_name_key(n) for n in names}
    raw = meta.get('aliases')
    for item in (raw if isinstance(raw, list) else [raw]):
        if item is None or isinstance(item, dict):
            continue
        # A link (`"[[Name]]"`, or unquoted, which YAML reads as a nested
        # list) names the same handle as the bare text: read it the way the
        # alias mirror does, or a private name written as a link is shown.
        text = yaml_list_link_text(item) if isinstance(item, list) else str(item)
        alias = alias_key_text(text).strip()
        if not alias or ID_RE.search(alias) or _name_key(alias) in private:
            continue
        if '_' in alias:
            alias = _stem_display(alias)
        if _name_key(alias) in seen or _name_key(alias) in private:
            continue
        seen.add(_name_key(alias))
        names.append(alias)
    return label, names


def _stem_display(stem: str) -> str:
    """A file-stem alias (`margaret_hartley`) as a name to show: underscores
    read as spaces and each word capitalised ("Margaret Hartley")."""
    return ' '.join(w[:1].upper() + w[1:] for w in re.sub(r'_+', ' ', stem).split())


def _name_units(name: str) -> list[tuple[str, str]]:
    """The words of a name to compare, as (as written, as one word): each word
    longer than an initial, and each surname prefix with the word after it (Van
    Deusen as Vandeusen, O Brien as OBrien, Van der Meer as Vandermeer;
    `_prefix_spans`)."""
    words = name_sound_words(name)
    units = [(w, w) for w in words if len(w) > 1]
    return units + [(' '.join(words[i:end]), ''.join(words[i:end])) for i, end in _prefix_spans(words)]


def _match_name(name: str, terms: list[dict],
                word_codes: dict[str, set[str]]) -> tuple[list[str], int] | None:
    """Does this one name sound like every query word? Returns (the name's
    words that matched, in query order, and how many of them are the query
    word's exact spelling), or None. A query word takes the name word with
    its own spelling when there is one, else the first that shares a code.

    A surname prefix and the word after it also count as one word
    (`_name_units`), shown as written."""
    units = _name_units(name)
    matched: list[str] = []
    exact = 0
    for term in terms:
        key = _fold_word(term['word'])
        pick, pick_exact = None, False
        for shown, word in units:
            if _fold_word(word) == key:
                pick, pick_exact = shown, True
                break
            if pick is None:
                codes = word_codes.get(word)
                if codes is None:
                    codes = word_codes[word] = name_sound_codes(word)
                if codes & term['codes']:
                    pick = shown
        if pick is None:
            return None
        matched.append(pick)
        exact += pick_exact
    return matched, exact


def _best_sound_match(names: list[str], readings: list[list[dict]],
                      word_codes: dict[str, set[str]]) -> tuple | None:
    """The best (matched words, exact count, name) over every name and every
    reading of the query, or None when no name sounds like it."""
    best = None
    for terms in readings:
        if not terms:
            continue
        for written in names:
            match = _match_name(written, terms, word_codes)
            if match is not None and (best is None or match[1] > best[1]):
                best = (*match, written)
    return best


def _sounds_like_years(conn: sqlite3.Connection, pids: list[str]) -> dict[str, str]:
    """A short "born about 1840, died 1923" for each person, from their own
    accepted birth (else baptism) and death (else burial) claims, the best
    dated one of each (`vital_pick_order`, `claim_is_own_vital`: the same
    pick the person page makes), else the provisional `birth:`/`death:` on the
    record. Someone with neither gets no years. Only for telling two people
    of one name apart; no date is judged here."""
    picked: dict[tuple[str, str], str] = {}
    subjects: dict[str, list[str] | None] = {}
    types = [ctype for pair in _SOUNDS_LIKE_VITALS for ctype, _verb in pair]
    for start in range(0, len(pids), 500):
        chunk = pids[start:start + 500]
        rows = conn.execute(
            f"""SELECT cp.person_id, c.id, c.type, c.date_edtf, c.date_min, c.date_max,
                       c.confidence
                FROM claim_persons cp JOIN claims c ON cp.claim_id = c.id
                WHERE cp.person_id IN ({','.join('?' * len(chunk))})
                  AND c.type IN ({','.join('?' * len(types))})
                  AND c.status = 'accepted' AND COALESCE(c.negated, 0) = 0""",
            [*chunk, *types],
        ).fetchall()
        # Undated records are weighed too, as on the page. The first row is
        # the pick; when it gives no date, the next fact (a baptism for a
        # birth) speaks instead, never another version's row.
        rows = [r for r in rows
                if claim_is_own_vital(conn, r['person_id'], r['id'], r['type'], subjects)]
        first: dict[tuple[str, str], str] = {}
        for r in sorted(rows, key=vital_pick_order(conn, rows)):
            first.setdefault((r['person_id'], r['type']), r['date_edtf'] or '')
        picked.update({k: v for k, v in first.items() if v})
    provisional = {}
    for start in range(0, len(pids), 500):
        chunk = pids[start:start + 500]
        for r in conn.execute(
            f"SELECT id, birth, death FROM persons WHERE id IN ({','.join('?' * len(chunk))})",
            chunk,
        ):
            provisional[r['id']] = (r['birth'], r['death'])
    out: dict[str, str] = {}
    for pid in pids:
        birth_est, death_est = provisional.get(pid, (None, None))
        parts = []
        for pair, estimate in zip(_SOUNDS_LIKE_VITALS, (birth_est, death_est)):
            for ctype, verb in pair:
                if (pid, ctype) in picked:
                    parts.append(f'{verb} {humanize_edtf(picked[(pid, ctype)])}')
                    break
            else:
                if estimate:
                    parts.append(f'{pair[0][1]} {humanize_edtf(str(estimate))}')
        out[pid] = ', '.join(parts)
    return out


def run_find_sounds_like(archive_root: Path, fha_config: dict, query: str,
                         limit: int = _SOUNDS_LIKE_DEFAULT_LIMIT) -> Result:
    """`fha find --sounds-like NAME`: the people whose names sound like NAME.

    The rule (TOOLING §4a): every word of the query must sound like some
    word of one of the person's public names, in any order; a query word
    that is a known given name also matches its forms in other languages.
    Two words sound alike when their Daitch-Mokotoff code sets share a code.

    Ranking: people with more query words in their exact spelling come
    first, then by name. People are grouped by the spelling that matched;
    a group's place is its best person's. `limit` cuts the people listed
    (the groups are built from those kept), and `data['more']` says how many
    were left out.

    Exit codes: 0 found; 1 no one sounds like it; 2 the name cannot be
    compared (another script, initials only, empty); 3 no usable index.
    `data`: `{query, codes: [{word, codes, soundex, equivalents}], groups:
    [{spelling, people: [{id, name, years, written}]}], hits: [{id, type,
    label, detail, matched}], more}`. `written` is the name that matched when
    it is not the person's main name (a married name), else ''.
    """
    terms, refusal = _sounds_like_terms(query)
    if refusal:
        return Result(ok=False, exit_code=EXIT_ERRORS).add('error', refusal)
    codes_data = [{'word': t['word'], 'codes': t['own_codes'], 'soundex': t['soundex'],
                   'equivalents': t['equivalents']} for t in terms]
    conn = open_index_db(archive_root, _SOUNDS_LIKE_REQUIRED_TABLES)
    if conn is None:
        return Result(ok=False, exit_code=EXIT_FAILURE)
    try:
        try:
            people = _sounds_like_candidates(conn)
            readings = _sounds_like_readings(query, terms)
            word_codes: dict[str, set[str]] = {}
            found = []
            unreadable: list[str] = []
            for pid, person in people.items():
                if _best_sound_match(person['names'], readings, word_codes) is None:
                    continue
                record = _record_public_names(archive_root, person)
                if record is None:
                    unreadable.append(pid)
                    continue
                label, public = record
                best = _best_sound_match(public, readings, word_codes)
                if best is None:
                    continue
                matched_words, exact, written = best
                found.append({'id': pid, 'name': label, 'exact': exact,
                              'matched': ' '.join(matched_words),
                              'written': '' if written == label else written})
            found.sort(key=lambda p: (-p['exact'], p['name'].lower(), p['id']))
            kept = found[:limit]
            years = _sounds_like_years(conn, [p['id'] for p in kept])
        except sqlite3.OperationalError:
            return Result(ok=False, exit_code=EXIT_FAILURE).add(
                'error',
                '.cache/index.sqlite is unreadable or has an incompatible schema; '
                'your search index is out of date. Run `fha index` to rebuild it.',
                next_step='fha index',
            )
    finally:
        conn.close()

    groups: dict[str, dict] = {}
    for p in kept:
        group = groups.setdefault(p['matched'].lower(),
                                  {'spelling': p['matched'], 'people': []})
        group['people'].append({'id': p['id'], 'name': p['name'],
                                'years': years.get(p['id'], ''), 'written': p['written']})
    hits = [{'id': p['id'], 'type': 'person', 'label': p['name'],
             'detail': years.get(p['id'], ''), 'matched': p['matched']} for p in kept]
    data = {'query': query, 'codes': codes_data, 'groups': list(groups.values()),
            'hits': hits, 'more': len(found) - len(kept), 'unreadable': sorted(unreadable)}
    if not found:
        return Result(ok=True, exit_code=EXIT_WARNINGS, data=data).add(
            'warning',
            f'No one in the archive has a name that sounds like "{query.strip()}". '
            'Names are compared as written in the Latin or Cyrillic alphabet.')
    return Result(ok=True, exit_code=EXIT_CLEAN, data=data)


def _readings_of(names: Iterable[str]) -> dict[str, list[list[dict]]]:
    """The ways to read each name (`_sounds_like_readings`), without the names
    that cannot be compared: initials alone, another script, a placeholder."""
    asked: dict[str, list[list[dict]]] = {}
    for name in dict.fromkeys(names):
        terms, refusal = _sounds_like_terms(name)
        if not refusal and not is_placeholder_name(name):
            asked[name] = _sounds_like_readings(name, terms)
    return asked


def _sound_matches(asked: dict[str, list[list[dict]]], names_of: dict[str, list[str]],
                   word_codes: dict[str, set[str]]) -> Iterator[tuple[str, list[tuple[int, str]]]]:
    """For each name asked about, who sounds like it: (words spelled the same,
    who). `names_of` holds everybody's names. `word_codes` is filled here.

    Going through everybody again for each name would cost names times people.
    So everybody's names are gone through once, and each of their words noted
    under its sound codes and its spelling. A name then looks only at those
    who have its rarest word."""
    having: dict[str, set[str]] = {}            # a sound code or a spelling -> who has such a word
    for who, names in names_of.items():
        for written in names:
            for _shown, word in _name_units(written):
                if word not in word_codes:
                    word_codes[word] = name_sound_codes(word)
                for key in (*word_codes[word], _fold_word(word)):
                    having.setdefault(key, set()).add(who)

    def who_may_match(terms: list[dict]) -> set[str]:
        sets = sorted(([having[key] for key in {*term['codes'], _fold_word(term['word'])} if key in having]
                       for term in terms), key=lambda found: sum(map(len, found)))
        if not sets:
            return set()
        return {who for who in set().union(*sets[0])
                if all(any(who in found for found in more) for more in sets[1:])}

    for name, readings in asked.items():
        matches = []
        for who in set().union(*map(who_may_match, readings)):
            best = _best_sound_match(names_of[who], readings, word_codes)
            if best is not None:
                matches.append((best[1], who))
        yield name, matches


def close_to_each_other(names: dict[str, str]) -> dict[str, set[str]]:
    """Which of these names sound alike, by the comparison of `close_names`:
    `{key: the keys of the others}` for `names` as `{key: name}`. A longer name
    is not found by asking for it ("Orrin Bartholomew Kemp" is not what
    "Orrin Kemp" says), only by asking for the shorter one, so a pair counts
    whichever of the two finds the other."""
    out: dict[str, set[str]] = {}
    keys: dict[str, list[str]] = {}
    for key, name in names.items():
        keys.setdefault(name, []).append(key)
    asked = _readings_of(names.values())
    for name, matches in _sound_matches(asked, {key: [name] for key, name in names.items()}, {}):
        for key in keys[name]:
            for _exact, other in matches:
                if other != key:
                    out.setdefault(key, set()).add(other)
                    out.setdefault(other, set()).add(key)
    return out


def close_names(archive_root: Path, conn: sqlite3.Connection, names: list[str],
                limit: int) -> dict[str, dict]:
    """`fha find --sounds-like` for many names at once: `{name: {'people':
    [{'id', 'name', 'years', 'written'}], 'more'}}`, best first, without the
    names nobody sounds like. `more` says that there are others beyond `limit`.
    A name that cannot be compared (initials alone, another script) has no
    entry. `conn` is an open index with `_SOUNDS_LIKE_REQUIRED_TABLES`.

    The names in the index are gone through once (`_sound_matches`), and only
    the records of the people a name lists are read. As there, the index only
    says whose record to read, and the names shown are the public ones in it."""
    asked = _readings_of(names)
    if not asked:
        return {}
    was, conn.row_factory = conn.row_factory, sqlite3.Row
    try:
        people = _sounds_like_candidates(conn)
        word_codes: dict[str, set[str]] = {}
        records: dict[str, tuple[str, list[str]] | None] = {}
        out: dict[str, dict] = {}
        names_of = {pid: person['names'] for pid, person in people.items()}
        for name, matches in _sound_matches(asked, names_of, word_codes):
            readings = asked[name]
            kept: list[dict] = []
            for _exact, _name, pid in sorted(
                    (-exact, str(people[pid]['name']).lower(), pid) for exact, pid in matches):
                if pid not in records:
                    records[pid] = _record_public_names(archive_root, people[pid])
                label, public = records[pid] or ('', [])
                best = _best_sound_match(public, readings, word_codes)
                if best is not None:
                    kept.append({'id': pid, 'name': label, 'written': '' if best[2] == label else best[2]})
                if len(kept) > limit:
                    break
            if kept:
                out[name] = {'people': kept[:limit], 'more': len(kept) > limit}
        listed = list(dict.fromkeys(p['id'] for found in out.values() for p in found['people']))
        years = _sounds_like_years(conn, listed)
        for found in out.values():
            for person in found['people']:
                person['years'] = years.get(person['id'], '')
        return out
    finally:
        conn.row_factory = was


def _sounds_like_code_line(term: dict) -> str:
    """One query word's codes, for the header: "Hartley: Daitch-Mokotoff code
    593800; census Soundex H634". The D-M code is the one to type into
    JewishGen or Stephen Morse's search pages to find every spelling there;
    the census Soundex code is the one the 1880-1930 census cards are filed
    under."""
    codes = term['codes']
    label = 'code' if len(codes) == 1 else 'codes'
    line = f"{term['word']}: Daitch-Mokotoff {label} {' or '.join(codes)}"
    if term['soundex']:
        line += f"; census Soundex {term['soundex']}"
    return line


def _cmd_find_sounds_like(result: Result, as_json: bool, limit: int) -> int:
    """The only layer that prints a --sounds-like result.

    `--json`: one JSON array on stdout (`[]` when no one matched), every
    message on stderr. Otherwise the header with the sound codes, any given
    name that was widened to its other forms, the groups, how many more were
    left out, and the "only a hint" lines."""
    data = result.data
    if data.get('unreadable'):
        # Only the IDs: the names in the index may be ones since made private.
        print(f"NOTE: left out {len(data['unreadable'])} record(s) that could not be read, "
              f"so their names could not be checked: {', '.join(data['unreadable'])}. "
              'Run `fha lint` to see what is wrong with them.', file=sys.stderr)
    if as_json:
        for m in result.messages:
            prefix = {'error': 'ERROR', 'warning': 'NOTE'}.get(m.level, 'NOTE')
            print(f'{prefix}: {m.text}', file=sys.stderr)
        if data.get('more'):
            print(f"NOTE: {data['more']} more not listed. Add --limit "
                  f"{limit + data['more']} to list them all.", file=sys.stderr)
        if 'hits' in data:
            print(json.dumps(data['hits']))
        return result.exit_code
    if 'hits' not in data:
        for m in result.messages:
            print(f'ERROR: {m.text}', file=sys.stderr)
        return result.exit_code
    if not data['hits']:
        for m in result.messages:
            print(m.text)
        for term in data['codes']:
            print(f'  {_sounds_like_code_line(term)}')
        return result.exit_code

    print(f'People whose names sound like "{data["query"].strip()}":')
    for term in data['codes']:
        print(f'  {_sounds_like_code_line(term)}')
    for term in data['codes']:
        if term['equivalents']:
            print(textwrap.fill(
                f'  "{term["word"]}" is a given name, so its forms in other languages '
                f'count too: {", ".join(term["equivalents"])}.',
                width=78, subsequent_indent='    '))
    rows = []
    for group in data['groups']:
        for person in group['people']:
            notes = [f"as {person['written']}"] if person['written'] else []
            if person['years']:
                notes.append(person['years'])
            rows.append(person['name'] + (f" ({'; '.join(notes)})" if notes else ''))
    width = min(max(len(r) for r in rows), 56)
    print()
    row_iter = iter(rows)
    for group in data['groups']:
        count = len(group['people'])
        print(f"  {group['spelling']}   {count} {'person' if count == 1 else 'people'}")
        for person in group['people']:
            print(f"    {next(row_iter):<{width}}  {person['id']}")
    if data['more']:
        print(f"\n  {data['more']} more not shown. Add --limit {limit + data['more']} to see them all.")
    print()
    print(_SOUNDS_LIKE_HINT)
    return result.exit_code


# ── --spelling-groups: surnames that probably belong together ────────────────
#
# A researcher whose records spell one family Hartley, Hartly and Hartlie
# sees three families. This lists the surnames that sound alike (the same
# first Daitch-Mokotoff code), with how many people write each, so he can
# decide which to search under. It only reads: names stay as each record
# wrote them. Only public names are grouped: each person's names come
# through `_record_public_names`, the same check `--sounds-like` makes, so a
# private spelling never appears even though the index holds it.

_SPELLING_GROUPS_NONE = 'No surnames in your records sound alike.'
_SPELLING_GROUPS_FOOTER = (
    'Names are left exactly as each record wrote them; nothing has been changed.\n'
    'To see the people in a group: fha find --sounds-like "<surname>"')


def run_find_spelling_groups(archive_root: Path, limit: int = _SOUNDS_LIKE_DEFAULT_LIMIT) -> Result:
    """`fha find --spelling-groups`: surnames in the archive that sound alike.

    Exit codes: 0 whether or not groups exist (a detector); 3 no usable
    index. `data`: `{groups: [{code, spellings: [{spelling, count}],
    people}], more}`, `limit` cutting the groups listed."""
    conn = open_index_db(archive_root, _SOUNDS_LIKE_REQUIRED_TABLES)
    if conn is None:
        return Result(ok=False, exit_code=EXIT_FAILURE)
    try:
        try:
            people = _sounds_like_candidates(conn)
        except sqlite3.OperationalError:
            return Result(ok=False, exit_code=EXIT_FAILURE).add(
                'error',
                '.cache/index.sqlite is unreadable or has an incompatible schema; '
                'your search index is out of date. Run `fha index` to rebuild it.',
                next_step='fha index',
            )
    finally:
        conn.close()
    surnames: dict[str, list[str]] = {}
    unreadable: list[str] = []
    for pid, person in people.items():
        record = _record_public_names(archive_root, person)
        if record is None:
            unreadable.append(pid)
            continue
        _label, public = record
        # Only the names that passed the privacy check. The label is the
        # record's `name:` even when that name is marked private elsewhere.
        # The main name keeps its hand-set `surname:` (SPEC §13), a `surname:
        # ""` meaning no surname at all; other names split by the usual rule.
        meta = _person_frontmatter_all(archive_root / person['path']) or {}
        main_key = _name_key(str(meta.get('name') or ''))
        recorded = recorded_surname(meta)
        found = []
        for written in public:
            is_main = recorded is not None and _name_key(written) == main_key
            surname = person_surname(written, recorded if is_main else None)
            if surname:
                found.append(surname)
        surnames[pid] = found
    groups = surname_spelling_groups(surnames)
    data = {'groups': groups[:limit], 'more': max(len(groups) - limit, 0),
            'unreadable': sorted(unreadable)}
    return Result(ok=True, exit_code=EXIT_CLEAN, data=data)


def _cmd_find_spelling_groups(result: Result, as_json: bool, limit: int) -> int:
    """The only layer that prints a --spelling-groups result. `--json`: the
    groups array on stdout, notes on stderr."""
    data = result.data
    for m in result.messages:
        print(f'ERROR: {m.text}', file=sys.stderr)
    if 'groups' not in data:
        return result.exit_code
    if data.get('unreadable'):
        print(f"NOTE: left out {len(data['unreadable'])} record(s) that could not be read, "
              f"so their names could not be checked: {', '.join(data['unreadable'])}. "
              'Run `fha lint` to see what is wrong with them.', file=sys.stderr)
    if as_json:
        print(json.dumps(data['groups']))
        return result.exit_code
    if not data['groups']:
        print(_SPELLING_GROUPS_NONE)
        return result.exit_code
    print('Surnames in your records that sound alike:\n')
    rows = [', '.join(f"{s['spelling']} ({s['count']})" for s in g['spellings'])
            for g in data['groups']]
    width = max(len(r) for r in rows)
    for row, group in zip(rows, data['groups']):
        count = group['people']
        print(f"  {row:<{width}}   {count} {'person' if count == 1 else 'people'}")
    if data['more']:
        print(f"\n  {data['more']} more not shown. Add --limit {limit + data['more']} to see them all.")
    print()
    print(_SPELLING_GROUPS_FOOTER)
    return result.exit_code


# ── --not-looked-at-since, --duplicate-pages: people's pages on other sites ──

def _read_outside_pages(
    archive_root: Path,
) -> tuple[list[tuple[str, str, dict]], list[str], list[dict]]:
    """Every person's pages on other sites, as (p-id, name, {site: pages})
    (`_lib.external_pages`), the files and folders that could not be read, and
    each entry in a readable file that names no page a list can show, as
    {path, site ('' for the whole field), problem}.

    Read from the person files, so it needs no index and is never behind.
    Merged-away records are left out; people set aside are not in `people/`."""
    folders: list[Path] = []
    unreadable: list[str] = []
    people: list[tuple[str, str, dict]] = []
    skipped: list[dict] = []
    people_dir = archive_root / 'people'
    walk = (walk_files(people_dir, suffix='.md', on_error=unreadable_dir_recorder(folders))
            if people_dir.is_dir() else ())
    for path in walk:
        parsed = parse_filename(path)
        if not parsed or parsed.get('id_type') != 'P':
            continue
        try:
            fm = FRONT_RE.match(read_text_exact(path))
            if fm is None or 'external_' not in fm.group(1):
                continue
            meta = safe_load_yaml(fm.group(1))
        except (OSError, ValueError, yaml.YAMLError):   # ValueError: not UTF-8, or 2026-02-30
            unreadable.append(path.relative_to(archive_root).as_posix())
            continue
        if not isinstance(meta, dict) or is_merged_meta(meta):
            continue
        pid = fmt_id_display(normalize_id(parsed['id_str']))
        pages, problems = external_pages(meta)
        people.append((pid, str(meta.get('name') or '').strip() or pid, pages))
        skipped += [{'path': path.relative_to(archive_root).as_posix(),
                     'site': site.strip().lower(), 'problem': wrong}
                    for site, wrong, left_out in problems if left_out]
    return people, sorted([*unreadable, *(f'{p} (the whole folder)' for p in folders)]), skipped


def _outside_pages_result(data: dict, unreadable: list[str], skipped: list[dict],
                          site: str | None) -> Result:
    """A list of pages as a Result: exit 1, with a warning for each entry it
    had to leave out, when something could not be read, since a page missing
    from the list would otherwise look like a page that is fine."""
    skipped = [s for s in skipped if site is None or s['site'] in ('', site)]
    result = Result(ok=True, exit_code=EXIT_WARNINGS if unreadable or skipped else EXIT_CLEAN,
                    data={**data, 'unreadable': unreadable, 'skipped': skipped})
    for s in skipped:
        result.add('warning', f'{s["path"]}: {EXTERNAL_DUPLICATES}: '
                   f'{s["site"] + ": " if s["site"] else ""}{s["problem"]}, so it is not in this '
                   'list. Run `fha lint` to see how to write it.', next_step='fha lint')
    return result


def _site_filter(site: str | None) -> tuple[str | None, Result | None]:
    """`--site` as the lower-case site name, or the refusal of an empty one."""
    if site is None or site.strip():
        return site and site.strip().lower(), None
    return None, Result(ok=False, exit_code=EXIT_ERRORS).add(
        'error', '--site needs a site name, for example --site wikitree.')


def run_find_not_looked_at(archive_root: Path, since: str, site: str | None = None) -> Result:
    """`fha find --not-looked-at-since DATE [--site SITE]`: each person's page on
    a site whose last look (SPEC A.7) was before DATE, or was never noted. A
    person with two pages there has a line for each one that is due.

    A day that cannot be read counts as no look, with what is written beside
    it. Exit codes: 0 with or without anyone to list; 1 when a file, a folder
    or an entry in a file could not be read, since the list may be short; 2 a
    date or site it cannot use. `data`: `{looks: [{id, type, label, site, ext_id, main, last_looked,
    written}], sites: [every site on record], unreadable: [path],
    skipped: [{path, site, problem}]}`,
    never-looked-at first, then oldest first."""
    day = iso_day(since)
    if day is None:
        return Result(ok=False, exit_code=EXIT_ERRORS).add(
            'error', f'{since!r} is not a date this can use. Write it as year-month-day, '
                     'for example `fha find --not-looked-at-since 2026-06-01`.')
    site, refused = _site_filter(site)
    if refused is not None:
        return refused
    people, unreadable, skipped = _read_outside_pages(archive_root)
    looks = [{'id': pid, 'type': 'person', 'label': label, 'site': name, 'ext_id': page['id'],
              'main': page['main'], 'last_looked': page['day'], 'written': page['written']}
             for pid, label, sites in people for name, pages in sites.items()
             if site in (None, name) for page in pages if (page['day'] or '') < day]
    looks.sort(key=lambda x: (x['last_looked'] or '', x['label'].casefold(), x['id'], x['site'],
                              not x['main']))
    on_record = sorted({name for _pid, _label, sites in people for name in sites})
    return _outside_pages_result({'looks': looks, 'sites': on_record}, unreadable, skipped, site)


def run_find_duplicate_pages(archive_root: Path, site: str | None = None,
                             ancestry_tree: str | None = None) -> Result:
    """`fha find --duplicate-pages [--site SITE]`: people with more than one
    page on a site (SPEC A.7 `external_duplicates:`), so the owner can merge
    them there. Pages of one ancestor in different Ancestry trees are no
    mistake and are left out (`_lib.pages_to_clean_up`), but counted.

    `ancestry_tree` (fha.yaml) is the tree of an Ancestry number with none. Exit
    codes as `run_find_not_looked_at`. `data`: `{people: [{id, type, label,
    site, pages: [{ext_id, main, url, last_looked, written}]}], other_trees:
    how many people have pages only in different trees, unreadable, skipped}`."""
    site, refused = _site_filter(site)
    if refused is not None:
        return refused
    read, unreadable, skipped = _read_outside_pages(archive_root)
    people: list[dict] = []
    other_trees = 0
    for pid, label, sites in read:
        for name, pages in sites.items():
            if site not in (None, name):
                continue
            wrong = pages_to_clean_up(name, pages, ancestry_tree)
            if not wrong:
                other_trees += sum(bool(p['id']) for p in pages) > 1
                continue
            rows = []
            for page in wrong:
                links = external_profile_links({name: page['id']}, ancestry_tree)
                rows.append({'ext_id': page['id'], 'main': page['main'],
                             'url': links[0]['url'] if links else None,
                             'last_looked': page['day'], 'written': page['written']})
            people.append({'id': pid, 'type': 'person', 'label': label, 'site': name,
                           'pages': rows})
    people.sort(key=lambda x: (x['site'], x['label'].casefold(), x['id']))
    return _outside_pages_result({'people': people, 'other_trees': other_trees}, unreadable,
                                 skipped, site)


def _note_unreadable(unreadable: list[str]) -> None:
    if unreadable:
        print(f'NOTE: could not read {len(unreadable)} person file(s) or folder(s), so this list '
              f'may be short: {", ".join(unreadable)}. Run `fha lint` to see what is wrong.',
              file=sys.stderr)


def _print_json_page(rows: list[dict], limit: int) -> None:
    print(json.dumps(rows[:limit]))
    if len(rows) > limit:
        print(f'NOTE: {len(rows) - limit} more left off. Add --limit {len(rows)} to get them '
              'all.', file=sys.stderr)


def _cmd_find_duplicate_pages(result: Result, site: str | None, as_json: bool, limit: int) -> int:
    """The only layer that prints a --duplicate-pages result. `--json`: the
    array on stdout, notes on stderr."""
    for m in result.messages:
        print(f'{m.level.upper()}: {m.text}', file=sys.stderr)
    if 'people' not in result.data:
        return result.exit_code
    people = result.data['people']
    _note_unreadable(result.data['unreadable'])
    if as_json:
        _print_json_page(people, limit)
        return result.exit_code
    where = f' on {site.strip().lower()}' if site else ' on the same site'
    if people:
        count = len({x['id'] for x in people})
        print(f'{count} {"person has" if count == 1 else "people have"} more than one page'
              f'{where}:')
    else:
        print(f'Nobody on record has more than one page to clean up{where}.')
    for x in people[:limit]:
        print(f'\n  {x["label"]} [{x["id"]}]  {x["site"]}')
        for page in x['pages']:
            print(f'    {page["ext_id"]}{" (main page)" if page["main"] else ""}  '
                  f'{_last_look_words(page)}' + (f'  {page["url"]}' if page['url'] else ''))
    if len(people) > limit:
        print(f'\n  {len(people) - limit} more not shown. Add --limit {len(people)} to see '
              'them all.')
    if result.data['other_trees']:
        n = result.data['other_trees']
        print(f'\n{n} {"person" if n == 1 else "people"} with pages in different Ancestry trees '
              'left out: each tree there keeps its own page, so that is no mistake.')
    if people:
        print('\nOnce the site has merged two, take the page that is gone off the record with '
              '`fha person set-external-id <p-id> SITE ID --remove`.')
    return result.exit_code


def _last_look_words(page: dict) -> str:
    """`last looked at 2026-06-11`, or that no look is on record."""
    if page['last_looked']:
        return f'last looked at {page["last_looked"]}'
    if page['written'] is None:
        return 'never looked at'
    return f'never looked at (the date on record cannot be read: {page["written"] or "empty"})'


def _cmd_find_not_looked_at(result: Result, since: str, site: str | None, as_json: bool,
                            limit: int) -> int:
    """The only layer that prints a --not-looked-at-since result. `--json`: the
    array on stdout, notes on stderr."""
    for m in result.messages:
        print(f'{m.level.upper()}: {m.text}', file=sys.stderr)
    if 'looks' not in result.data:
        return result.exit_code
    looks, unreadable = result.data['looks'], result.data['unreadable']
    _note_unreadable(unreadable)
    if as_json:
        _print_json_page(looks, limit)
        return result.exit_code
    where = f' on {site.strip().lower()}' if site else ''
    sites = result.data['sites']
    if not sites or (site and site.strip().lower() not in sites):
        # Not the same as "all looked at": a misspelt site must not read as done.
        print(f'No person record has a page or a look{where or " on any other site"} yet.'
              + (f' Sites on record: {", ".join(sites)}.' if sites else
                 ' Note a page with `fha person set-external-id <p-id> SITE ID`.'))
        return result.exit_code
    if not looks:
        print(f'Nobody to look at again{where}: every person with a page on record there has '
              f'been looked at since {since}.')
        return result.exit_code
    people = len({x['id'] for x in looks})
    print(f'{people} {"person" if people == 1 else "people"} not looked at{where} since '
          f'{since}, never looked at first:\n')
    for x in looks[:limit]:
        page = x['ext_id'] or '(no page on record)'
        extra = '' if x['main'] else ' (extra page)'
        print(f'  {x["label"]} [{x["id"]}]  {x["site"]} {page}{extra}  {_last_look_words(x)}')
    if len(looks) > limit:
        print(f'\n  {len(looks) - limit} more not shown. Add --limit {len(looks)} to see them all.')
    print('\nAfter you look, run `fha person set-external-reviewed <p-id> SITE`'
          + (', with --id ID for an extra page.' if any(not x['main'] for x in looks) else '.'))
    return result.exit_code


# ── Public API ────────────────────────────────────────────────────────────────

def _text_search(query: str, archive_root: Path, fha_config: dict) -> int:
    """
    Open the index when present, then call _find_text.

    A stale index still has useful FTS tables, and _find_text also performs a
    live re.search pass over record bodies.  So stale means "warn and search
    both surfaces," not "throw away the structured search surface."  Only an
    absent or unreadable index runs scan-only.
    """
    fresh = _index_is_fresh(archive_root)
    if not fresh:
        print('WARNING: index not fresh, results may be incomplete')
    conn = _open_index(archive_root)
    if conn is None and fresh:
        # _index_is_fresh only compares mtimes; a corrupt/schema-less index can
        # still look fresh by that measure. Warn here so the silent scan-only
        # fallback below isn't mistaken for a full structured search.
        print('WARNING: index not readable, results may be incomplete')
    try:
        return _find_text(query, archive_root, fha_config, conn)
    finally:
        if conn is not None:
            conn.close()


def find_by_id(
    id_str: str,
    archive_root: Path,
    fha_config: dict,
) -> int:
    """
    Locate a single archive ID and print a structured report.

    Called by run_find and also directly from fha.py's main() for the
    `fha id check <ID>` alias.  Uses the SQLite index when present; stale
    indexes produce a warning but still give the structured report.  This keeps
    `find` useful after generated views change their mtimes.  An absent or
    unreadable index falls back to a tree scan outright; a stale index that
    has no row for the ID also falls back to a scan, since the record may
    simply have been added since the last `fha index` run.
    """
    id_str = normalize_id(id_str)
    if not is_valid_id(id_str):
        print(f'ERROR: {id_str!r} is not a valid archive ID.', file=sys.stderr)
        return EXIT_FAILURE

    id_type = id_type_of(id_str)

    # A record the owner set aside (SPEC §9) is not in the record trees any
    # more, so the index and a scan would answer "not found" for someone who
    # is safe in a dated folder. Said first. A record put back by hand, at
    # any path, holds its id again and is not set aside (`read_set_aside`).
    gone = read_set_aside(archive_root).get(id_str)
    if gone is not None:
        print(f'{id_str}: {set_aside_words(gone)}')
        if gone.name:
            print(f'  name: {gone.name}')
        return EXIT_CLEAN

    fresh = _index_is_fresh(archive_root)
    if not fresh:
        print('WARNING: index not fresh, results may be incomplete')

    conn = _open_index(archive_root)
    if conn is None:
        if fresh:
            # _index_is_fresh only compares mtimes; a corrupt/schema-less index
            # can still look fresh by that measure. Warn here so the silent
            # scan-only fallback below isn't mistaken for an index-backed result.
            print('WARNING: index not readable, results may be incomplete')
        return _find_by_scan(id_str, archive_root)

    try:
        if id_type == 'P':
            result = _find_person(id_str, conn, archive_root, fha_config)
        elif id_type == 'S':
            result = _find_source(id_str, conn, archive_root, fha_config)
        elif id_type == 'C':
            result = _find_claim(id_str, conn, archive_root, fha_config)
        elif id_type == 'L':
            result = _find_place(id_str, conn, archive_root)
        elif id_type == 'H':
            return _find_hypothesis(id_str, conn, archive_root)
        elif id_type == 'E':
            result = _find_event(id_str, conn)
        else:
            print(f'{id_str}: unknown ID type prefix.', file=sys.stderr)
            return EXIT_FAILURE
    finally:
        conn.close()

    # A stale index may simply be missing a record added since the last
    # `fha index` run - rescan the tree before reporting "not found".
    if result == EXIT_WARNINGS and not fresh:
        return _find_by_scan(id_str, archive_root)
    return result


def _as_find_result(exit_code: int) -> Result:
    """Wrap a find/related exit code into the structured Result contract.

    find is a read tool: its per-ID and neighborhood reports are printed by the
    finder/`_related_*` helpers as they run, so that human report is the tool's
    primary surface.  The Result therefore carries the outcome (exit_code + ok)
    rather than re-deriving the printed rows; `Result == int` (see _lib.py) keeps
    every caller and test that compared the old int return against EXIT_*
    working unchanged.
    """
    return Result(ok=(exit_code == EXIT_CLEAN), exit_code=exit_code)


def run_related(
    related_id: str | None,
    date_filter: str | None,
    archive_root: Path,
    fha_config: dict,
) -> Result:
    """Run the --related neighborhood report and return a Result (prints inline)."""
    return _as_find_result(
        _related_dispatch(related_id, date_filter, archive_root, fha_config)
    )


def run_find(
    id_or_text: str | None,
    archive_root: Path,
    fha_config: dict,
    text_mode: bool = False,
    related_id: str | None = None,
    related_requested: bool = False,
    date_filter: str | None = None,
) -> Result:
    """
    Top-level dispatcher; prints the report and returns a Result:
      - --related <ID> [--date E]  → run_related (Design decision D4)
      - --related --date <EDTF>    → run_related, standalone time-slice (related_id None)
      - --text "phrase"            → full-text search
      - bare valid ID               → find_by_id
      - bare non-ID string          → treated as text search

    related_requested distinguishes "--related typed with no ID" (route to
    run_related's standalone date form) from "--related not typed at all"
    (related_id is None in both cases, so the flag alone isn't enough).

    The finder helpers print as they go (find's human report is its surface), so
    this returns a Result wrapping their exit code rather than print-free data -
    `_run_find` renders nothing further and just returns `result.exit_code`.
    """
    if related_requested or date_filter is not None:
        return run_related(related_id, date_filter, archive_root, fha_config)

    # Text search path
    if text_mode:
        return _as_find_result(_text_search(id_or_text or '', archive_root, fha_config))

    # Bare argument - distinguish ID from text
    if not id_or_text:
        print('ERROR: provide an ID or --text "phrase"', file=sys.stderr)
        return _as_find_result(EXIT_FAILURE)

    # A pasted link or file stem (`hartley__thomas_edward_p-…`) finds by its ID.
    id_norm = normalize_id(strip_link_wrapper(id_or_text))
    if is_valid_id(id_norm):
        return _as_find_result(find_by_id(id_norm, archive_root, fha_config))

    # Doesn't look like an ID - treat as text search
    return _as_find_result(_text_search(id_or_text, archive_root, fha_config))


# ── CLI ───────────────────────────────────────────────────────────────────────

# User-facing --help text (the module docstring stays developer-facing).
_CLI_DESCRIPTION = """\
Locate anything in the archive, or search its full text.

  fha find <ID>              Everything about one ID (person, source, place...)
  fha find --text "phrase"   Full-text search across records, notes, captions
  fha find --related <ID>    Everything connected to an ID (add --date for a time slice)
  fha find --json <ID|text>  Machine-readable result list (add --kind/--limit to narrow it)
  fha find --sounds-like "Kowalski"   People whose names sound alike, in every spelling
  fha find --spelling-groups          Surnames in your records that sound alike (changes nothing)
  fha find --not-looked-at-since 2026-06-01 --site wikitree
                             People whose page there you have not looked at since then, or ever
  fha find --duplicate-pages --site wikitree
                             People with two pages on one site, to clean up there

This is your search box. For plain word search, `fha search <words>` is the same
as `fha find --text`."""


def register(subparsers: argparse._SubParsersAction) -> None:
    """Register 'find' onto the main fha parser."""
    p = subparsers.add_parser(
        'find',
        help='Locate any ID, or full-text search across records and notes',
        description=_CLI_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument('--root', metavar='PATH', help='Archive root')

    # Mutually exclusive modes
    mode = p.add_mutually_exclusive_group()
    mode.add_argument(
        '--text', metavar='PHRASE',
        help='Full-text search across records, notes, transcripts',
    )
    mode.add_argument(
        '--related', nargs='?', default=_NO_RELATED, const=None, metavar='ID',
        help='Neighborhood of an ID: the people, places and sources next to it. '
             'Combine with --date for a time slice, or pass --related --date EDTF alone '
             'for the standalone time-slice neighborhood.',
    )
    mode.add_argument(
        '--spelling-groups', action='store_true', dest='spelling_groups',
        help='List surnames in your records that sound alike (Hartley, Hartly, Hartlie) '
             'with how many people write each. Names are never changed. Works with '
             '--json and --limit.',
    )
    mode.add_argument(
        '--sounds-like', metavar='NAME', dest='sounds_like',
        help='People whose names sound like NAME in any spelling (Kowalski, Kowalska, '
             'Kovalsky), grouped by spelling, with the Daitch-Mokotoff and census Soundex '
             'codes. Works with --json and --limit.',
    )
    mode.add_argument(
        '--not-looked-at-since', metavar='DATE', dest='not_looked_at_since',
        help='People whose pages on other sites (WikiTree, FamilySearch, ...) were last '
             'looked at before DATE (YYYY-MM-DD), or never. Works with --site, --json and '
             '--limit.',
    )
    mode.add_argument(
        '--duplicate-pages', action='store_true', dest='duplicate_pages',
        help='People with more than one page on the same other site, with the id and link of '
             'each, for cleaning up that site. Works with --site, --json and --limit.',
    )
    p.add_argument(
        '--site', metavar='SITE',
        help='With --not-looked-at-since or --duplicate-pages: only this site, e.g. wikitree.',
    )

    p.add_argument(
        '--date', metavar='EDTF',
        help='Time-slice filter. With --related <ID>, narrows that neighborhood to the '
             'given EDTF range; with --related and no ID, reports everything active in that range.',
    )

    # --json is not part of the --text/--related mutex group above: it is a
    # rendering choice (machine-readable vs. human report), valid with a
    # bare ID/text query or --text, but not yet with --related (checked in
    # _run_find, not by argparse, since the "not supported yet" refusal needs
    # its own plain message naming the combinations that DO work).
    p.add_argument(
        '--json', action='store_true', dest='use_json',
        help='Machine-readable result list instead of a human report. Valid with a bare '
             'ID/text query, --text or --sounds-like; combine with --kind/--limit to '
             'narrow it. Not yet valid with --related.',
    )
    p.add_argument(
        '--kind', metavar='KIND[,KIND...]',
        help='With --json: only these result kinds (person, source, place, hypothesis, '
             'claim, text (comma list; photo-source = only sources that have photo '
             'files)). Default: every kind.',
    )
    p.add_argument(
        '--limit', type=int, default=None, metavar='N',
        help='Maximum number of results: with --json (default 20), or the people '
             '--sounds-like, --not-looked-at-since and --duplicate-pages list (default 50).',
    )

    p.add_argument(
        'query',
        nargs='?',
        metavar='ID_OR_TEXT',
        help='Archive ID (P-/S-/C-/L-/H-) or text to search',
    )
    p.set_defaults(func=_run_find)

    # `fha search <words>` - the plainest verb for full-text search, the one a
    # human who never read the docs will reach for first (persona B2). Same
    # engine as `fha find --text`; a separate subparser (not an argparse alias)
    # because the argument shape differs - a bare positional phrase joined with
    # spaces, so `fha search rose hartley` works unquoted.
    s = subparsers.add_parser(
        'search',
        help='Search everything for a word or phrase (same as `fha find --text`)',
        description='Search everything for a word or phrase: records, notes, '
                    'transcripts, photo captions.\n\n'
                    'Examples:\n'
                    '  fha search rose hartley\n'
                    '  fha search "1880 census"\n\n'
                    'Same as `fha find --text "..."`.',
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    s.add_argument('--root', metavar='PATH', help='Archive root')
    s.add_argument(
        'phrase', nargs='+', metavar='WORD',
        help='Word or phrase to search for (joined with spaces if several words)',
    )
    s.set_defaults(func=_run_search)


def _reader_went_away() -> int:
    """Exit quietly after a BrokenPipeError: `fha find … | head` is normal use.

    `head` closes the pipe the moment it has its lines, so the next print
    raises. That is the shell doing its job, not the archive being broken -
    but the exception used to travel up to fha.py's catch-all and print
    `ERROR: something went wrong: [Errno 32] Broken pipe` with a `fha doctor`
    next step, blaming the archive and sending the human off to fix nothing.

    Pointing stdout at the null device before returning is the standard
    recipe: without it the interpreter tries to flush the dead pipe on the way
    out and prints its own `Exception ignored in: <_io.TextIOWrapper …>`
    afterwards - the traceback we just avoided, arriving late. Under a
    redirected stdout (tests, the workbench) there is no real file descriptor
    to swap, which is fine: there is no doomed flush either.
    """
    try:
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    except (OSError, ValueError, AttributeError):
        pass
    return EXIT_CLEAN


def _run_find(args: argparse.Namespace) -> int:
    """argparse → run_find bridge; returns the plain int exit code.

    Root resolution (including the refusal of a typo'd --root without
    fha.yaml, which once made find scan an arbitrary folder and report a
    false "not found in archive tree") lives in `_lib.resolve_root_arg`,
    the shared chokepoint. The `fha id check` alias resolves its root in
    fha.py through the same helper, not here.

    A closed pipe is caught here, at find's CLI boundary, rather than in
    fha.py's generic handler: this is where the reports long enough to be
    piped through `head` are printed.
    """
    try:
        return _find_command(args)
    except BrokenPipeError:
        return _reader_went_away()


def _find_command(args: argparse.Namespace) -> int:
    """The dispatch itself - see `_run_find`, which wraps it."""
    archive_root = resolve_root_arg(args, command='fha find')
    if archive_root is None:
        return EXIT_FAILURE

    try:
        fha_config = load_fha_yaml(archive_root, strict=True)
    except FhaConfigError as e:
        print(f'ERROR: {e}', file=sys.stderr)
        return EXIT_FAILURE

    text_query = getattr(args, 'text', None)
    related = getattr(args, 'related', _NO_RELATED)
    query = getattr(args, 'query', None)
    date = getattr(args, 'date', None)
    use_json = getattr(args, 'use_json', False)

    related_requested = related is not _NO_RELATED
    related_id = related if (related_requested and related) else None

    since = getattr(args, 'not_looked_at_since', None)
    if since is not None or getattr(args, 'duplicate_pages', False):
        return _outside_pages_command(args, archive_root, since, fha_config)
    if getattr(args, 'site', None) is not None:
        print('ERROR: --site only works with --not-looked-at-since and --duplicate-pages, for example '
              '`fha find --not-looked-at-since 2026-06-01 --site wikitree`.', file=sys.stderr)
        return EXIT_ERRORS
    if getattr(args, 'spelling_groups', False):
        return _spelling_groups_command(args, archive_root)
    sounds_like = getattr(args, 'sounds_like', None)
    if sounds_like is not None:
        return _sounds_like_command(args, archive_root, fha_config, sounds_like, query)

    # --date only has defined behavior alongside --related (TOOLING §4a D4).
    # Catch it before the --text branch - otherwise `fha find --text "X" --date Y`
    # silently runs an unfiltered text search and drops the date.
    if date is not None and not related_requested:
        print('ERROR: --date requires --related.', file=sys.stderr)
        return EXIT_FAILURE

    if use_json:
        if related_requested:
            # --text/--related are mutually exclusive at the argparse level,
            # so the only way to reach --json + --related is --related alone
            # (with or without an ID/--date). EXIT_ERRORS (2, not the usual
            # EXIT_FAILURE 3 this file uses for bad input) - this is a
            # well-formed request the tool understands and refuses, not a
            # missing/corrupt index or a malformed argument.
            print(
                'ERROR: --json does not support --related yet. Combine --json with a bare '
                'ID/text query, or with --text "phrase" - add --kind/--limit to narrow either.',
                file=sys.stderr,
            )
            return EXIT_ERRORS
        kinds, kind_error = _parse_kind_filter(getattr(args, 'kind', None))
        if kind_error:
            print(f'ERROR: {kind_error}', file=sys.stderr)
            return EXIT_FAILURE
        json_query = text_query if text_query is not None else (query or '')
        if not json_query:
            # Mirror the non-JSON branch's refusal below: a missing query is
            # a malformed call, not a real search with zero matches. Without
            # this, `_ranked_search` happily runs on '' and returns an empty
            # result set with exit 0 - a mistyped automation call (a bare
            # `fha find --json`, or a shell variable that expanded empty)
            # would look exactly like a real search that found nothing.
            print(
                'ERROR: fha find --json needs a query - fha find --json <ID|text>, '
                'or add --text "phrase".',
                file=sys.stderr,
            )
            return EXIT_FAILURE
        limit = getattr(args, 'limit', None)
        if limit is None:
            limit = 20
        result = run_find_json(
            archive_root, fha_config, query=json_query, kinds=kinds, limit=limit,
        )
        return _cmd_find_json(result)

    # run_find returns a Result; this CLI bridge renders nothing further (the
    # finder helpers already printed) and hands fha.py the plain int exit code.
    if text_query is not None:
        return run_find(text_query, archive_root, fha_config, text_mode=True).exit_code
    elif related_requested:
        # `fha find --related --date 1900 P-…` parses as --related-with-no-value
        # + --date 1900 + positional query 'P-…'. Without this rescue the
        # positional silently routes to the standalone date-slice branch and
        # the user's P-id is dropped on the floor. Treat the leftover positional
        # as the related ID - that's almost certainly what they meant.
        if related_id is None and query:
            related_id = query
            query = None
        return run_find(
            None, archive_root, fha_config,
            related_id=related_id, related_requested=True, date_filter=date,
        ).exit_code
    elif query:
        return run_find(query, archive_root, fha_config).exit_code
    else:
        print('Usage: fha find <ID>  |  fha find --text "phrase"  |  fha find --related <ID> [--date EDTF]',
              file=sys.stderr)
        return EXIT_FAILURE


def _sounds_like_command(args: argparse.Namespace, archive_root: Path, fha_config: dict,
                         name: str, extra: str | None) -> int:
    """`fha find --sounds-like NAME`: refuse the flags that mean nothing here,
    then run the engine and print.

    `--date` and `--kind` are refused (exit 2) rather than ignored, so a
    filter he asked for is never silently dropped. A second word typed
    without quotes (`--sounds-like Jan Kowalski`) arrives as the positional
    query, and is read as the rest of the name, which is what he meant."""
    if getattr(args, 'date', None) is not None:
        print('ERROR: --date does not work with --sounds-like. Run '
              f'`fha find --sounds-like "{name}"` on its own; to see who was active in a '
              'year, run `fha find --related --date 1900`.', file=sys.stderr)
        return EXIT_ERRORS
    if getattr(args, 'kind', None) is not None:
        print('ERROR: --kind does not work with --sounds-like, which only lists people. '
              f'Run `fha find --sounds-like "{name}"`, adding --json or --limit if you '
              'need them.', file=sys.stderr)
        return EXIT_ERRORS
    if extra:
        name = f'{name} {extra}'
    limit = getattr(args, 'limit', None)
    if limit is None:
        limit = _SOUNDS_LIKE_DEFAULT_LIMIT
    if limit < 1:
        print('ERROR: --limit must be 1 or more, for example --limit 100.', file=sys.stderr)
        return EXIT_ERRORS
    result = run_find_sounds_like(archive_root, fha_config, name, limit=limit)
    return _cmd_find_sounds_like(result, getattr(args, 'use_json', False), limit)


def _spelling_groups_command(args: argparse.Namespace, archive_root: Path) -> int:
    """`fha find --spelling-groups`: refuse the flags that mean nothing here
    (exit 2, so a filter he asked for is never silently dropped), then run
    the engine and print."""
    for flag, what in (('date', '--date'), ('kind', '--kind'), ('query', 'a name or ID')):
        if getattr(args, flag, None) is not None:
            print(f'ERROR: {what} does not work with --spelling-groups, which lists every '
                  'surname group in the archive. Run `fha find --spelling-groups` on its own, '
                  'adding --json or --limit if you need them; to look up one name, run '
                  '`fha find --sounds-like "Hartley"`.', file=sys.stderr)
            return EXIT_ERRORS
    limit = getattr(args, 'limit', None)
    if limit is None:
        limit = _SOUNDS_LIKE_DEFAULT_LIMIT
    if limit < 1:
        print('ERROR: --limit must be 1 or more, for example --limit 100.', file=sys.stderr)
        return EXIT_ERRORS
    result = run_find_spelling_groups(archive_root, limit=limit)
    return _cmd_find_spelling_groups(result, getattr(args, 'use_json', False), limit)


def _outside_pages_command(args: argparse.Namespace, archive_root: Path, since: str | None,
                           fha_config: dict) -> int:
    """`fha find --not-looked-at-since DATE`, or `--duplicate-pages` when
    `since` is None: refuse the flags that mean nothing here (exit 2, so a
    filter he asked for is never silently dropped), then run the engine and
    print."""
    mode = '--duplicate-pages' if since is None else '--not-looked-at-since'
    for flag, what in (('date', '--date'), ('kind', '--kind'), ('query', 'a name or ID')):
        if getattr(args, flag, None) is not None:
            print(f'ERROR: {what} does not work with {mode}. Give it '
                  f'{"" if since is None else "a date, and "}--site, --json or --limit if you '
                  'need them.', file=sys.stderr)
            return EXIT_ERRORS
    limit = getattr(args, 'limit', None)
    if limit is None:
        limit = _SOUNDS_LIKE_DEFAULT_LIMIT
    if limit < 1:
        print('ERROR: --limit must be 1 or more, for example --limit 100.', file=sys.stderr)
        return EXIT_ERRORS
    site, as_json = getattr(args, 'site', None), getattr(args, 'use_json', False)
    if since is not None:
        return _cmd_find_not_looked_at(run_find_not_looked_at(archive_root, since, site),
                                       since, site, as_json, limit)
    site_config = fha_config.get('site')
    tree = site_config.get('ancestry_tree') if isinstance(site_config, dict) else None
    return _cmd_find_duplicate_pages(
        run_find_duplicate_pages(archive_root, site, str(tree).strip() if tree else None),
        site, as_json, limit)


def _run_search(args: argparse.Namespace) -> int:
    """argparse → run_find bridge for `fha search <words>` (= `fha find --text`).

    The positional phrase arrives as a list of words (nargs='+'); joining with
    spaces lets `fha search rose hartley` work unquoted while `fha search "1880
    census"` still passes a single token. Root resolution goes through the same
    shared chokepoint as `fha find`, and a closed pipe ends the same way (a
    text search is the longest report this file prints, so `| head` is if
    anything more likely here).
    """
    try:
        return _search_command(args)
    except BrokenPipeError:
        return _reader_went_away()


def _search_command(args: argparse.Namespace) -> int:
    """The search dispatch itself - see `_run_search`, which wraps it."""
    archive_root = resolve_root_arg(args, command='fha search')
    if archive_root is None:
        return EXIT_FAILURE

    try:
        fha_config = load_fha_yaml(archive_root, strict=True)
    except FhaConfigError as e:
        print(f'ERROR: {e}', file=sys.stderr)
        return EXIT_FAILURE

    phrase = ' '.join(getattr(args, 'phrase', []) or [])
    return run_find(phrase, archive_root, fha_config, text_mode=True).exit_code


def _standalone_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog='fha find',
        description=_CLI_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument('--root', metavar='PATH', help='Archive root')

    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--text', metavar='PHRASE')
    mode.add_argument('--related', nargs='?', default=_NO_RELATED, const=None, metavar='ID')
    mode.add_argument('--sounds-like', metavar='NAME', dest='sounds_like')
    mode.add_argument('--spelling-groups', action='store_true', dest='spelling_groups')
    mode.add_argument('--not-looked-at-since', metavar='DATE', dest='not_looked_at_since')
    mode.add_argument('--duplicate-pages', action='store_true', dest='duplicate_pages')
    parser.add_argument('--site', metavar='SITE')

    parser.add_argument(
        '--date', metavar='EDTF',
        help='Time-slice filter for --related (alone, or combined with an ID).',
    )

    parser.add_argument('--json', action='store_true', dest='use_json')
    parser.add_argument('--kind', metavar='KIND[,KIND...]')
    parser.add_argument('--limit', type=int, default=None, metavar='N')

    parser.add_argument('query', nargs='?', metavar='ID_OR_TEXT')
    args = parser.parse_args(argv)
    return _run_find(args)


if __name__ == '__main__':
    sys.exit(_standalone_main())
